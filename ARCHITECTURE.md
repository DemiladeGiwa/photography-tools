# Photography Tools: System Architecture (v4.6.0)

A Windows-first desktop app (Python 3.12 + Tkinter) for culling, grouping, organising and exporting photo shoots. One window, one analysis pass per photo, one shared model of decisions. This file is the map for anyone (human or Claude) improving it. Read `CLAUDE.md` first for the rules.

## 1. Product in one paragraph

The user opens a folder. Every photo is analysed once in the background (sharpness, exposure, perceptual signatures, thumbnail) and cached. All screens then read the same `Library` object: Cull (grid, loupe, compare), Edit (non-destructive develop: sliders, Auto tone/WB, crop; RAW developed from sensor data), Groups (bursts/duplicates with a best frame), Auto-Cull (preset-driven flag setting), Insights (charts), Organise (folder/rename templates), Export (copy/move picks, XMP, share-ready JPEGs, Save as JPG, contact sheet, delete exported originals), Import (memory card), History (undo any file operation).

## 2. Layers

```
Entry points   Photography Tools.pyw / .bat, python -m photo_sorter (CLI + GUI), legacy launchers
   │
GUI            photo_sorter/gui/   Tkinter. No analysis logic. Talks to core only through Library + core modules.
   │
Core           photo_sorter/core/  Pure Python engine. No tkinter imports. Fully unit-tested.
   │
Storage        per-folder .photo_sorter_cache/  +  ~/.photo_sorter/   (never inside the exe)
```

Hard rule: **core must never import gui.** GUI calls long work through `App.run_task`.

## 3. Core modules (`photo_sorter/core/`)

| Module | Responsibility |
| --- | --- |
| `constants.py` | Extensions (RAW/STD/sidecar), cache names, `ANALYSIS_VERSION`, decode sizes, skip-folder names, colour labels |
| `library.py` | **Central model.** `Library` (scan, analyse, score, group, decisions, state save/restore, `find_similar`, `migrate_keys`), `Photo` (one logical photo = display file + optional RAW partner), `PhotoFilter`, `ScoringSettings` |
| `analysis.py` | Single decode per photo → every signal + thumbnail. `analyze_many` runs a thread pool (`DEFAULT_WORKERS`/`MAX_WORKERS`) |
| `blur_detector.py` | Edge-steepness sharpness (relative to local contrast, noise-aware `contrast_floor`), 5×5 focus map, per-direction motion-blur detection |
| `exposure.py` | Clipping, crushed shadows, midtones, contrast; recognises high-key/low-key/ETTR |
| `scoring.py` | Combines sharpness + exposure into quality; focus profiles (Portrait/Landscape/Action) |
| `hashing.py`, `similarity.py`, `grouping.py` | Perceptual hashes (incl. exposure-robust), structural + colour similarity, average-linkage clustering, burst-time bonus, best-of-group |
| `selection.py` | Auto-cull strategies (best of group, top N, top %, above score) |
| `presets.py` | Genre presets, user presets in `~/.photo_sorter/presets.json` |
| `organizer.py` | Folder/rename templates (`{YYYY}`, `{date}`, `{camera}`, `{flag}`, `{seq:4}`…), plan/apply, flatten |
| `export.py` | `ExportOptions`, copy/move picks with RAW partners + sidecars, XMP writing, reject handling, `find_exported`, `delete_originals`, CSV/list |
| `web_export.py` | `WebExportOptions`, resize/sharpen/watermark/EXIF, `export_web`; **`save_as_jpg`** = full-size, q95 wrapper |
| `importer.py` | Memory-card import with dedupe, free-space check, copy verification |
| `file_operations.py` | `Transaction` + `Journal` (every move/copy is journaled and undoable), `undo_journal`, `send_to_trash`, XMP read/merge-write, sidecar handling |
| `cache.py` | SQLite `SignatureCache` keyed `name|size|mtime` |
| `metadata.py`, `image_loader.py` | EXIF (exifread/Pillow), RAW/HEIC/standard decoding (`load_bgr`, `bgr_to_pil`, `encode_jpeg`) |
| `stats.py`, `html_report.py` | Insights numbers; HTML contact sheet |
| `develop.py` | Non-destructive editing. `EditSettings` (slider values + crop/rotate/straighten; `to_json` stores only non-defaults; `from_json` tolerates unknown keys and clamps), `SLIDERS` (drives the UI), `Source` (compact uint8 sRGB or uint16 linear RAW + gain), `load_photo_source` (RAW via rawpy 16-bit linear, half size when enough; falls back to the companion JPEG), `develop(region=, oriented=)` (a `region` renders just part of the output, identical to the same pixels of a whole render: guide maps are sampled per block with `cv2.remap`; geometry → WB/exposure in linear → local highlights/shadows from low-res guide maps → perceptual + soft shoulder for RAW → whites/blacks/contrast → NR → clarity/dehaze → vibrance/saturation/B&W → vignette → sharpening; processed in horizontal strips), `output_size`, `render_photo`, `auto_tone`, `auto_white_balance`, `merge` (paste only some keys) |
| `faces.py` | YuNet face detection (`models/face_detection_yunet_2023mar.onnx`, MIT, thread-local `cv2.FaceDetectorYN`) on the 1024 px analysis image; eye-band focus via `blur_detector.patch_sharpness` on the 1600 px grey. Stored as `data["faces"]` (box/eyes as fractions, score, focus). `available()` false → no `faces` key, everything works as before. `main_face`, `face_focus`, `describe` |
| `looks.py` | Edit presets: `BUILTIN_LOOKS`, user looks in `~/.photo_sorter/edit_presets.json`, `apply_look` (resets `CREATIVE_KEYS` = B&W, vignette, grain, colour mixer, grading; never geometry) |
| `proofing.py` | Client gallery: `make_gallery` (export_web into images/ + thumbs/ + a self-contained index.html with hearts in localStorage, lightbox, copy/download/mailto of the list; optional zip), `parse_selection` (file names, camera names, bare frame numbers), `match_selection`, `apply_selection` |
| `updates.py` | Reads `__version__` from `main` on GitHub, HEADs the matching installer on the `v<version>` GitHub release (4.5 and older looked in `download/`, which stops at 4.3.0). `download_installer` (streams to %TEMP%, checks length + `MZ` header) and `run_installer` (detached, `/SILENT /SP- /NOCANCEL /NORESTART /CLOSEAPPLICATIONS`); the .iss starts the app again after a silent install (`Check: WizardSilent`) |

## 4. GUI modules (`photo_sorter/gui/`)

| Module | Responsibility |
| --- | --- |
| `app.py` | `App` (root window, plus the mixins below): nav, `views` dict {welcome, import, cull, groups, auto, insights, organize, export, history}, `switch_view` (falls back to welcome), clickable top-bar counts (`show_flag_filter`), decisions (`decide_flag/rating/label`, undo stack), `run_task(label, work(progress, stop), on_done, on_error)`, toasts, settings, `save_selected_as_jpg`, `_targets()` (current view's selection) |
| `cull_view.py` | Filters (incl. *Only edited*), grid/loupe/compare modes, context menu (incl. Edits › Auto tone / Copy / Paste / Remove), `show_similar` |
| `edit_view.py` | Edit screen. `_Renderer` = one background thread (decode at `WORK_DIM` 1800 px, render latest request only; ~900 px proxy while dragging, full preview 260 ms after). Toolbar (before/after, crop, clipping, Save JPG), histogram, sliders, crop overlay + handles, filmstrip of the Cull grid order, undo/redo history per photo, copy/paste/sync (`PASTE_KEYS` = everything but geometry). 100% zoom: `set_zoom`/`_display_zoom` composite an enlarged stand-in from the screen render with the latest sharp render of the visible box (`_Renderer` zoom slot: loads and caches the full-resolution `Source` + rotated frame per photo, `develop(region=…)`, scaled by the zoom); navigator in the corner; full-res prefetch once zooming has been used. Each commit stores `photo.edit` via `Library.set_edit`; the final render becomes the grid thumbnail |
| `widgets.py` | `EditSlider` (drag, Shift = fine, double-click reset, click value to type, gradient tracks for temp/tint), `Histogram` (RGB + luminance, clip corners), `IconButton` (optional drawn icon that recolours on hover), `CurveEditor` (tone curve: click adds a point, drag keeps x between neighbours, double/right-click removes, arrows nudge; `on_change(points, final)`; ignores `set()` while dragging) |
| `icons.py` | Icons drawn with PIL at 4x and downsampled (`get(root, name, size, colour)`), cached per Tk root because Tk images belong to one interpreter. No emoji or font glyphs anywhere in the UI |
| `palette.py` | Command palette (Ctrl+K): fuzzy match over commands built from the nav, current view and settings; `settings["palette_recent"]` ranks recent ones first |
| `keywords.py` | Keywords and caption dialog (Ctrl+T) for the selection: chips for shared/partial keywords, suggestions from `Library.all_keywords`, one undo step |
| `watch.py` | `FolderWatcher`: polls the folder every `POLL_MS` (listing on a worker thread, results collected by `after()` on the Tk thread), then `App.bring_in_new_files` → `Library.add_new_files` + analysis of just those files |
| `tasks.py`, `decisions.py`, `edits.py` | Mixins split out of `App`: background tasks (`run_task`), flag/star/label/keyword decisions and undo, batch edit actions |
| `dialogs.py` | Settings (incl. artist/copyright for EXIF), About, `ImportSelectionDialog` (client's list → picks/label/stars, prefilled from the clipboard) |
| `jpg_dialog.py` | Save as JPG options (folder, size, quality, rename, apply edits, EXIF), remembered in `settings["jpg_opts"]` |
| `keys.py` | `SHORTCUTS` (the `?` list) and `handle_key` (global key handler) |
| `thumbgrid.py` | Virtual-canvas grid that stays fast with thousands of photos; selection model. Every cell's items are tagged `k<index>` so hover/selection/thumbnail/decision changes redraw single cells (`redraw_keys`); `redraw()` is the full redraw |
| `viewer.py` | `Loupe` (+ `Filmstrip`), `CompareView` (synced zoom), focus map, clipping overlay, cross-fade. Fit frames are cached; the grid thumbnail stands in while the preview decodes |
| `inspector.py` | Right panel: scores, explanation, histogram, EXIF, group. Built once, updated in place, and its height kept stable (any height change costs ~50 ms of Tk relayout on Windows) |
| `groups_view.py`, `auto_view.py`, `organize_view.py`, `export_view.py`, `history_view.py` | One module per secondary screen; `common.header` is shared |
| `welcome.py`, `import_view.py`, `insights_view.py`, `dialogs.py` | Self-explanatory |
| `theme.py` | Dark + amber style, `T.animate`, `T.count_up`, `T.Toast`, `T.ScrollFrame`, `T.Card`, `T.bind_wrap`, `px()` DPI scaling, settings load/save |
| `images.py` | `ImageService`: thumbnail/preview loading off the UI thread. Thumbnails use a `LifoPool` (newest request first, oldest dropped past 400). Edited photos: previews are keyed `(key, max_dim, edit_sig)` and rendered with `develop.render_photo`; thumbnails come from `.photo_sorter_cache/edits/<key-hash>_<settings-hash>.jpg` (rendered on demand if missing); `set_thumb` lets the editor push a fresh thumbnail; `invalidate` drops thumbs + previews |
| `assets/` | `icon.png`, `icon.ico` |

## 5. Key data flows

**Open folder:** `App.open_folder` → `Library.scan` (pair RAW+JPEG by stem, import existing XMP ratings first time, restore saved decisions) → `Library.analyze` in a background task (cache hit when `version == ANALYSIS_VERSION`) → `_score_one` → `compute_groups` (restored from `library_state.json` if the groups signature matches) → views refresh.

**Decision:** keypress → `App.decide_*` → `push_undo` snapshot → `Library.set_*` → `mark_dirty` → autosave → stamp animation/toast.

**File operation (organise, export move, rejects, JPG export):** build plan → `Transaction(lib.root, kind, label)` journals each op (`copy`/`move`) → `Library.migrate_keys(journal)` when files move so decisions follow → History view can `undo_journal`.

**Save as JPG:** `App.save_selected_as_jpg` (Ctrl+J, context menu, Export button, Edit toolbar) → `SaveJpgDialog` → `App.run_save_jpg` → `run_task` → `web_export.save_as_jpg(long_edge, quality, apply_edits, keep_exif, rename_template)` → `export_web` → `render_one` (edited photos go through `develop.render_photo`, others through `load_bgr` as before) → output `<dest>/<folder name> - JPG/`; journaled as "copy" so undo deletes the outputs. Full-size edited exports run 2 at a time.

**Edit:** `E`/context menu/inspector → `App.open_editor` (selects the photo in the Cull grid) → `EditView.on_show` → `open` → renderer loads `Source` → slider drag renders the proxy, release `commit()`s (`Library.set_edit`, undo step) and renders full → final render saved as the edited thumbnail. Batch: `App.auto_tone_photos` (run_task, 640 px proxies), `apply_edits_to` / `paste_edits` / `reset_edits` / `undo_edits`.

## 6. Persistence (what survives an update)

| Location | Contents |
| --- | --- |
| `<photo folder>/.photo_sorter_cache/signatures.sqlite3` | Analysis cache |
| `<photo folder>/.photo_sorter_cache/library_state.json` | Flags, stars, labels, groups, and edits (`decisions[key]["e"]` = `EditSettings.to_json()`, only when edited; older versions ignore it) |
| `<photo folder>/.photo_sorter_cache/edits/` | Thumbnails of edited photos (name includes a hash of the settings, so they never go stale; safe to delete) |
| `<photo folder>/.photo_sorter_cache/journals/` | Undo journals |
| `~/.photo_sorter/settings.json` | recent, geometry, zoomed, sort, thumb_size, auto_advance, recursive, reopen_last, auto_analyze, animations, threads, watermark, import_dest, import_template, jpg_dest, filmstrip, jpg_opts, check_updates, last_update_check, artist, copyright, gallery_email, selection_action |
| `~/.photo_sorter/presets.json`, `edit_presets.json`, `error.log` | Auto-Cull presets, your edit looks, crash log |

**Compatibility contract:** the user updates in place and expects to "continue where they left off". Never rename or reshape these files without a migration. Adding new settings keys with defaults is safe. Changing analysis output requires bumping `ANALYSIS_VERSION` (cache is recomputed, decisions are kept).

## 7. Concurrency model

Tk runs on the main thread only. `run_task` starts a worker thread and marshals progress/results back with a queue polled by `after()`. Analysis uses a thread pool inside the worker (OpenCV/NumPy release the GIL). Workers receive a `stop()` callable and must check it. Never touch widgets from a worker.

## 8. Build and release

* `build.bat` → creates `.venv`, installs `requirements.txt`, runs pytest, runs `scripts/build_standalone.py`.
* `scripts/build_standalone.py` → PyInstaller onedir to `dist/PhotographyTools/`, `PhotographyTools-<ver>-win64.zip`, `PhotographyTools-<ver>-update.zip` (contains `Update-PhotographyTools.bat`, which robocopies over an existing folder), and `…-Setup.exe` if Inno Setup 6 is installed.
* `installer/PhotographyTools.iss` → **`AppId` `{6C3E2B1A-4F5D-4C8E-9A61-2E7F0B9D4A10}` must never change**, so new installers upgrade the old install in place.
* Version lives in `photo_sorter/__init__.py` and `pyproject.toml` (and the `.iss` default). Bump all, add a CHANGELOG entry and README mentions.
* `.github/workflows/ci.yml`: ruff + pytest under xvfb on Ubuntu, then pytest + PyInstaller + Inno Setup on Windows, uploaded as the `PhotographyTools-windows` artifact. A Release is only made for a pushed `v*` tag.
* App is unsigned (SmartScreen warns on first run).

## 8b. Tests

`photo_sorter/tests/` (114 tests, `ruff check photo_sorter` for lint, run `python -m pytest`; on Linux `xvfb-run -a python -m pytest -q`). `conftest.py` provides `make_scene`, `write_jpeg`, and the `shoot` fixture (3-frame burst with one blur, 2-frame burst, a single; returns `(folder, truth)`). GUI smoke tests are in `test_cli_and_gui.py` (incl. the Edit screen). `test_develop.py` covers the edit engine (identity with no edits, slider directions, geometry, strips = single pass, region render = same pixels of the whole render, colour mixer/grading/grain, looks, Level, faces scoring/auto-cull, proofing round trip, update download checks (`test_v45.py`, `test_updates.py`), auto tone/WB, persistence + JPG export). `test_v46.py` covers EXIF rationals, keywords/captions (XMP round trip, merge, filter), `add_new_files` and the watcher, the palette, and the tone curve (engine + editor + undo).

## 9. Known weak spots and improvement backlog

Ordered roughly by value:

1. ~~No Windows CI~~ (4.6: `.github/workflows/ci.yml` builds the installer on every push).
2. **Not code-signed.** SmartScreen warning for every new user.
3. ~~`gui/app.py` too big~~ (4.6: task runner, decisions and batch edits moved to mixins; 1,085 to 744 lines).
4. ~~Save as JPG options~~ (done in 4.4).
5. **Updates are checked, not installed.** 4.4 checks GitHub and links to the installer; a silent download + run of the Setup.exe could follow.
5b. **Editing:** no local brushes/gradients, no per-channel (R/G/B) tone curves, no camera profiles (RAW uses one neutral rendering for every camera). Edits are not written to XMP for Lightroom (its sliders don't map 1:1).
6. **Group quality** is good on bursts but untested on large, varied real shoots; consider a labelled regression set and threshold tuning.
7. **Video, HEIC edge cases, very large (>20k) folders** are lightly tested.
8. **Settings dialog** lacks export defaults, thumbnail cache location, and theme options.
9. **Accessibility:** contrast and keyboard navigation of non-grid screens, High-DPI checks on Windows.
10. **Legacy launchers** (`PhotographyHub.py`, `RawSelector.py`, `PhotoGrouper.py`, `BlurryPicMarker.py`) are thin shims kept for old habits; remove when the user agrees.

## 10. Pitfalls already hit (don't repeat)

* Binding a label's `wraplength` to its own `<Configure>` froze the UI (infinite loop). Bind to the container with `T.bind_wrap`.
* Noise inflated sharpness; the `contrast_floor = min(60, max(18, 6*noise))` guard fixed it.
* RAW+JPEG pairs duplicated sidecars (`A (1).xmp`); `Transaction._fresh_sidecars` tracks handled sidecars.
* `render_folder` must drop `.` and `..` path parts.
* Organising into subfolders made photos vanish from a non-recursive view; reload with `recursive=True`.
* Files committed to the user's PC once silently did not land: always verify with md5.
* `clean_keywords` must skip non-strings (a `None` once became the keyword "None").
* Never call Tk (`after`, widgets) from a worker thread, even to schedule: without a running mainloop it stalls. Hand results back through a list/queue polled from the Tk thread.
* Defaults like `def f(ms=POLL_MS)` are bound at import; read module constants at call time so tests can shorten them.
* PIL's progressive+optimize JPEG writer fails on very noisy frames ("Suspension not allowed here"); `_write_one` retries as baseline.
* OpenCV 5's `HoughLinesP` returns (N, 4), OpenCV 4's (N, 1, 4): reshape(-1, 4). OpenCV 5 also ships no Haar cascades and no `CascadeClassifier`; YuNet (`FaceDetectorYN`) is used instead.
* Hand-made closed-eye measures (dark-blob height, valley width, contrast) didn't separate open/closed eyes on ~130 labelled real faces; don't ship blink detection without a trained model.
* LibRaw output saturates below 65535 on many cameras: `_load_raw` rescales by `white_level / camera_white_level` so clipped highlights land at the same place everywhere.
