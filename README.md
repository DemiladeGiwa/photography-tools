# Photography Tools (v4.6)

**[Download the Windows installer (v4.6.0)](https://github.com/DemiladeGiwa/photography-tools/releases/download/v4.6.0/PhotographyTools-4.6.0-Setup.exe)** · no Python needed · [all releases](https://github.com/DemiladeGiwa/photography-tools/releases). Windows may warn that the app isn't code-signed: click **More info › Run anyway**.

A fast desktop app for getting through a shoot. You can cull it (with face and eye-focus checks), find bursts and duplicates, auto-pick the keepers, edit and crop (RAW files included, with Lightroom-style looks), sort everything into folders, deliver JPEGs or a client proofing gallery, or hand the result to Lightroom, all from one window.

Open a folder and it's analysed once in the background (about 50 ms a photo on a 4-core laptop). Every screen then works from that same analysis and the same decisions. The results are cached, so reopening a folder is instant.

![Cull screen: thumbnail grid with filters on the left and scores on the right](docs/screenshots/cull.jpg)

| | |
| --- | --- |
| ![Edit screen with the tone curve](docs/screenshots/curve.jpg) | ![Bursts and similar shots, best frame marked](docs/screenshots/groups.jpg) |
| ![Command palette (Ctrl+K)](docs/screenshots/palette.jpg) | ![Keywords and caption (Ctrl+T)](docs/screenshots/keywords.jpg) |

<sub>Sample photos are scikit-image's public-domain test images.</sub>

## What's new in 4.6

* **Command palette (Ctrl+K).** Type a few letters of any action, screen or setting and press Enter. Recent commands come first.
* **Keywords and captions (Ctrl+T).** Tag one photo or a whole selection, with suggestions from the keywords you already use. Search finds them, and they're written to XMP sidecars (`dc:subject`, `dc:description`) for Lightroom. Keywords already in a sidecar are read in when you open a folder.
* **Watch for new photos** (top bar). New files in the folder, from a tethered camera or a card copy, are added and analysed while you work.
* **Tone curve** in Edit. Click to add points, drag to shape, double-click to remove; arrow keys nudge the selected point. The curve keeps its shape smooth and never folds back on itself, and it's saved with looks.
* **Calmer interface.** Drawn icons replace emoji and symbol glyphs, buttons look disabled when there's nothing to act on, empty tables say what to do next, and charts are easier to read.
* **Fixes:** shutter speeds and apertures that some cameras store as fractions were shown wrong; the details panel's score bars were cut off at narrow widths; messages now appear at the bottom centre where they don't cover the panels.

## For people you give it to

Send them **`PhotographyTools-<version>-Setup.exe`** (an installer with Start menu and desktop shortcuts, plus an optional "Open in Photography Tools" folder right-click) or the portable **`PhotographyTools-<version>-win64.zip`**. Unzip it anywhere and run `PhotographyTools.exe`. Python is not needed.

Windows may show "Windows protected your PC" the first time, because the app isn't code-signed. Click **More info › Run anyway**.

## Building the installer (you)

Double-click **`build.bat`**. It sets up `.venv`, installs everything, runs the tests and builds:

* `dist\PhotographyTools\` – the portable app
* `dist\PhotographyTools-<version>-win64.zip` – ready to share
* `dist\PhotographyTools-<version>-Setup.exe` – only if [Inno Setup 6](https://jrsoftware.org/isdl.php) (free) is installed

GitHub Actions (`.github/workflows/ci.yml`) runs the linter and tests on every push and pull request, then builds the Windows app and installer. Download them from the run's **Artifacts** section. Pushing a tag such as `v4.6.0` also publishes a Release with the zip and installer attached.

To release a new version, bump `__version__` in `photo_sorter/__init__.py` (and `pyproject.toml`), add a line to `CHANGELOG.md` and run `build.bat`.

## Updating an existing install (keep your place)

Your settings, recent folders, analysis caches, decisions and edits are stored outside the program (`%USERPROFILE%\.photo_sorter` and a hidden `.photo_sorter_cache` in each photo folder), so an update never touches them.

* **Installed with Setup.exe:** run the new `PhotographyTools-<version>-Setup.exe`. It upgrades in place (same app ID) and keeps everything.
* **Portable folder / existing exe:** unzip `PhotographyTools-<version>-update.zip`, run `Update-PhotographyTools.bat` and give it the folder your current `PhotographyTools.exe` is in. Close the app first.
* **Finding out about updates:** Settings › *Check for updates* (also checked once a day on start; turn it off in Settings). It compares with the version on GitHub and, once that version's installer is published as a [release](https://github.com/DemiladeGiwa/photography-tools/releases), offers to install it. Copies older than 4.6 look in the `download/` folder instead, which stops at 4.3.0, so update those once by hand from the releases page.

Going from 4.3, 4.4 or 4.5 to 4.6 changes nothing you've saved, and 4.6 doesn't re-analyse anything. Going from 4.3 or 4.4 to 4.5 changes nothing you've saved. Edits are stored in the same decisions file as your picks and stars. The first time you open each folder after updating to 4.5 it's re-analysed once in the background (to find faces); your decisions and edits are kept.

* **One-click:** from 4.5 on, when an update is available the app offers **Update now**. It downloads the new installer, checks it's a complete Windows program, installs it quietly over your copy and starts it again.

Select photos and press **Ctrl+J** (or right-click > *Save as JPG*) to write JPEGs from RAW or any other format, with your edits. You choose the size, quality and folder.

## Running from source

Double-click **`Photography Tools.bat`** (uses `.venv`) or **`Photography Tools.pyw`**, or:

```bash
python -m photo_sorter                      # reopens your last folder
python -m photo_sorter "D:\Shoots\Wedding"  # open a specific folder
```

Install / update dependencies with `pip install -r requirements.txt` (inside `.venv`).

## The screens

| Screen | What it's for |
| --- | --- |
| **Import** | Copies a memory card (found automatically) into your library, sorted into dated folders. RAW+JPEG pairs stay together, and anything already imported is skipped, so re-inserting a card is safe. It checks free space first and verifies every copy. |
| **Cull** | A thumbnail grid that stays fast with thousands of photos. Filter by flag, stars, colour label, blur or groups, or search by name, camera, lens, keyword or caption. The inspector on the right shows the scores, *why* a photo scored that way, a histogram, EXIF and its group. Space opens the loupe (zoom, focus map, clipping warning); C compares 2-4 photos side by side with synced zoom. |
| **Edit** | Lightroom-style develop sliders: white balance, exposure, contrast, highlights, shadows, whites, blacks, clarity, dehaze, vibrance, saturation, sharpening, noise reduction, vignette, black & white, tone curve, colour mixer (HSL), colour grading and grain, plus crop, straighten (with auto **Level**), rotate and flip. **Looks**: ten built-in styles plus your own, previewed by hovering, applied to one photo or a whole selection. **Auto** sets the lighting in one click and **Auto WB** removes colour casts. RAW files (CR2, NEF, ARW, DNG…) are developed from the sensor data in 16-bit, so highlights can be recovered. Live histogram, before/after (`\`), clipping view (`K`), **100% zoom** rendered from the full-resolution file (click, `Z` or `Space`), undo/redo, copy/paste/sync settings. Nothing touches the originals: edits are applied when you save JPGs. |
| **Faces** | Not a screen, but everywhere: faces are found in every photo and the eyes' sharpness is measured, so portraits are judged on their eyes. Filters *Only with people* and *Focus missed the face*, a SOFT FACE badge, face boxes in the loupe's focus map (`H`), and Auto-Cull can reject photos where focus missed the face. |
| **Groups** | Bursts, similar shots and duplicates, each with its best frame marked. Click a group's header to select all of it. "Keep best of every group" picks the best frame and rejects the rest in one go. |
| **Auto-Cull** | Choose a genre preset, a strategy (best of each group, top N, top %, or above a score) and what to reject. You see the result count live before applying. Nothing moves: it only sets flags you can review. |
| **Insights** | Keeper rate, picks, blur count and average quality, with animated charts of when you shot, quality and sharpness spread, cameras, lenses, focal lengths, apertures, ISO and shutter speeds. Each chart shows what you kept against what you shot. |
| **Organise** | Sort into folders and rename from templates, e.g. `{YYYY}/{YYYY}-{MM}-{DD}`, `{date} Event {event}`, `{camera}`, `{flag}`, `{rating}`, `{group}`, with renames like `{YYYY}{MM}{DD}_{seq:4}`. Every change is previewed first. **Flatten subfolders** moves everything back up into one folder (this replaces the old PowerShell script). |
| **Export** | **Client proofing gallery**: a web page your client opens in any browser to heart favourites; import their list back as picks, a label or stars. Copy or move picks (with their RAW/JPEG partners and sidecars) and write XMP ratings for Lightroom / Capture One / Bridge. Move rejects to `_Rejected` or the Recycle Bin. Make an HTML contact sheet, a CSV, a file list, or copy the names for Lightroom's filter. |
| **History** | Every file operation is journaled, and you can undo any of them here. |

## Keyboard

`P` pick · `X`/`Delete` reject · `U` clear · `1`–`5` stars (`0` clears) · `6 7 8 9` red/yellow/green/blue label · arrows move · `Space`/`Enter` loupe · `Z` 100% · `H` focus map · `K` clipping · `F` filmstrip · `C` compare · `Tab` next photo in compare · `E` edit · `Esc` back · `Ctrl+Z` undo · `Ctrl+A` select all · `Ctrl+O` open folder · `Ctrl+K` all commands · `Ctrl+T` keywords and caption · `F5` analyse · `?` all shortcuts.

**Auto-advance** (top bar) moves to the next photo after each pick, reject or rating. The loupe has a filmstrip of neighbouring photos (click or scroll it; `F` hides it). Click the counts in the top bar to jump straight to your picks, rejects or what's left to review. Right-click any photo and choose **Find similar photos** to see every shot like it across the whole folder. `Ctrl+F` searches, `Ctrl+I` opens Import, `F11` goes full screen and `Ctrl+,` opens Settings (threads, auto-analyse, animations).

In **Edit**: `A` Auto · `W` Auto WB · `\` before/after · `Z`/`Space`/click fit ↔ 100% (drag to move) · `+`/`−` or scroll 50%–400% · `R` crop tool (`Enter` applies) · `V` black & white · `K` clipping · `←`/`→` previous/next photo · `Ctrl+Z`/`Ctrl+Y` undo/redo · `Ctrl+Shift+C`/`V` copy/paste edits. Double-click a slider to reset it, Shift-drag for fine control, or click its number to type a value. `P`, `X` and `1`–`5` still work.

Right-click a selection in Cull › **Edits** to Auto-tone, paste or remove edits for many photos at once.

## How editing works

* RAW files are demosaiced with LibRaw (rawpy) to 16-bit **linear** light with the camera's white balance and a baseline that roughly matches the camera JPEG. White balance and exposure are applied in linear light; highlights roll off softly instead of clipping, which is what lets Highlights pull detail back.
* Highlights and shadows use local brightness (a blurred guide image), so a bright sky is darkened without flattening the whole picture. Clarity is mid-tone local contrast, Dehaze removes a local veil of haze, Vibrance boosts muted colours more than strong ones.
* **Auto** measures the photo through the same pipeline: it sets exposure from the log-average brightness, then highlights/shadows from what's near the ends, whites/blacks so the ends just reach (but don't clip) pure white/black, and contrast from how flat the scene is.
* Big exports are processed in strips, so a full-size 30 MP RAW needs a few hundred MB of memory.
* At 100% the editor renders only the part you can see, from the full-resolution file, through the same pipeline as an export (local adjustments and the vignette still see the whole frame), so what you see zoomed in is pixel-for-pixel what you'll get.

## How face and eye focus work

* Faces are found with OpenCV's YuNet detector (a 230 KB model bundled with the app, MIT licence, ~30 ms per photo). It gives each face's box and eye positions.
* The band across both eyes is levelled and measured with the same edge-steepness sharpness as the whole photo. The main (largest) face's eye sharpness counts for 60% of a photo's sharpness (75% with the Portrait profile, 45% Action, not at all with Landscape).
* A face counts as "soft" below 45. Faces smaller than ~40 px between the eyes (at analysis size) are found but not judged.
* There is **no closed-eye detection**: reliable blink detection needs a trained model, and a heuristic that's often wrong would cost more time than it saves.

## How the analysis works

* **Sharpness** measures how *steep* edges are relative to their own contrast. That makes it independent of subject matter, brightness and noise; the old texture-based score swung 100x between scenes. It is measured on a 1600 px version, so missed focus shows up. Each frame is scored in a 5×5 grid (the focus map) and per edge direction, so motion blur is told apart from missed focus. Focus profiles judge it differently: Portrait looks at the subject, Landscape wants edge-to-edge sharpness, and Action penalises motion blur.
* **Exposure** looks at clipped highlights (broad areas vs. small specular glints), crushed shadows, midtone balance and contrast. It recognises intentional high-key, low-key and ETTR shots.
* **Grouping** blends perceptual hashes (with an exposure-robust variant, so brackets still group), a structural comparison and colour, with a burst-timing bonus. Clusters only merge if they are similar *on average*, which stops chains of near-matches from gluing unrelated scenes together. Duplicates are found across the whole shoot.
* **Best of group:** frames in a group share content, so their raw sharpness is directly comparable and counts heavily.

## Safety

* RAW+JPEG files with the same name are treated as **one photo**: one decision, and they always move together with their `.xmp` sidecars.
* Nothing is ever overwritten. Name clashes get ` (1)`, ` (2)` and so on.
* "Delete" means the Recycle Bin. If that isn't available, files go to `_Rejected` instead of being permanently deleted.
* XMP sidecars are **merged**: your Lightroom edits in an existing sidecar are kept, and only the rating, label, keywords and caption change. Rejects get Lightroom's "rejected" rating (−1). Sidecars use Lightroom's naming (`IMG_0001.xmp`).
* Decisions autosave to `.photo_sorter_cache/` inside the photo folder. They follow files when they're renamed or organised. Existing XMP ratings are imported the first time you open a folder.

## Command line

```bash
python -m photo_sorter analyze FOLDER --csv report.csv --html sheet.html
python -m photo_sorter cull FOLDER --preset "Sports & Action" --apply
python -m photo_sorter organize FOLDER --folders "{YYYY}/{date}" --rename "{date}_{seq:4}"   # preview
python -m photo_sorter organize FOLDER --folders "{flag}" --yes                               # do it
python -m photo_sorter flatten FOLDER --yes
python -m photo_sorter xmp FOLDER
python -m photo_sorter jpg FOLDER --picks --auto --size 2048       # JPEGs with edits (Auto tone first)
python -m photo_sorter undo FOLDER
```

Add `-r` to include subfolders.

## Tests

```bash
python -m pytest          # about 114 tests, 20 seconds; GUI tests need a display (xvfb-run on Linux)
ruff check photo_sorter   # lint
```

## Project layout

```
photo_sorter/
  core/        engine - no UI code, fully tested
    library.py        photos, RAW+JPEG pairing, decisions, scoring, groups
    analysis.py       one decode per photo -> every signal + thumbnail, cached
    blur_detector.py  edge-steepness sharpness, focus map, motion detection
    exposure.py       exposure scoring        scoring.py   combined quality
    develop.py        non-destructive editing: sliders, colour mixer, grading, grain, Auto tone/WB, Level, crop, RAW
    looks.py          edit presets (built-in + yours)     faces.py   face detection + eye focus (models/)
    proofing.py       client proofing gallery + importing the client's selection
    grouping.py       bursts / similar / duplicates      selection.py  auto-cull
    organizer.py      folder + rename templates, flatten
    export.py         copy/move, XMP, rejects, CSV        html_report.py  contact sheet
    file_operations.py journaled moves, undo, Recycle Bin, XMP merge
    cache.py          SQLite cache        metadata.py   EXIF      image_loader.py  decoding
    importer.py       card import         web_export.py share-ready JPEGs / Save as JPG   stats.py  insights
    updates.py        "check for updates" against GitHub
  gui/         the app: app.py (window), cull_view.py, thumbgrid.py (virtual grid),
               viewer.py (loupe/compare), edit_view.py + widgets.py (Edit screen, tone curve), jpg_dialog.py, inspector.py, groups_view / auto_view / organize_view / export_view / history_view (other screens), keys.py (shortcuts), images.py,
               welcome.py, import_view.py, insights_view.py, dialogs.py, theme.py (style + animation), icons.py (drawn icons),
               palette.py (Ctrl+K), keywords.py (Ctrl+T), watch.py (new-file watching), tasks.py / decisions.py / edits.py (app parts)
installer/   Inno Setup script         scripts/  build_standalone.py, make_icon.py
build.bat    one-click Windows build   .github/workflows/ci.yml  tests + Windows build on GitHub
  tests/
```

## Building a standalone .exe

```bash
python scripts/build_standalone.py            # dist/PhotographyTools/
python scripts/build_standalone.py --onefile  # dist/PhotographyTools.exe
```
