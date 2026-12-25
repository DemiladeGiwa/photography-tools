# Changelog

## Unreleased
- **Update check finds release installers.** GitHub's release downloads refuse the quick check 4.6.0 used, so 4.6.0 copies only link to the releases page for the next version (install that one by hand). The check now asks for the file's first bytes instead.

## 4.6.0
- **Command palette (Ctrl+K).** Every action, screen and setting in one searchable list. Type a few letters and press Enter; recent commands come first.
- **Keywords and captions (Ctrl+T)** for one photo or a whole selection, with suggestions from keywords you already use. Search finds them, they're written to XMP sidecars for Lightroom (`dc:subject`, `dc:description`), and keywords already in a sidecar are read in when you open a folder.
- **Watch for new photos** (top bar): new files in the folder are added and analysed while you work, for tethered shooting or a card that's still copying.
- **Tone curve** in Edit, with a histogram behind it. Smooth and monotone, saved with your edits and looks, and undoable.
- **Interface:** drawn icons instead of emoji and symbols, sentence-case labels, disabled buttons that look disabled, empty states on Import, readable chart colours on Insights.
- **Faster analysis:** the exposure check reads its percentiles from the histogram it already has, which halves its time. 300 photos analyse in about 16 s on 4 cores (was 17 s); reopening is instant as before.
- **Fixes:** Shutter speeds and apertures that some cameras store as fractions were shown wrong (e.g. "(1, 250)"). Score bars in the details panel were cut off at narrow widths. Messages appear at the bottom centre so they don't cover the panels. The loupe's info line had a stray gap.
- **Downloads move to GitHub releases.** The installer for 4.6.0 and later is on the releases page, and *Check for updates* looks there. Copies of 4.5 can't find it on their own, so install 4.6.0 once by hand.
- **For developers:** `App` split into mixins (`tasks.py`, `decisions.py`, `edits.py`), ruff config in `pyproject.toml`, tests and Windows build on GitHub Actions.

## 4.5.0
- **Faces and eye focus.** Every photo is checked for faces (OpenCV's YuNet detector, bundled - no internet needed), and the sharpness of the eyes is measured. Portraits are scored on their eyes: a shallow depth-of-field shot with sharp eyes counts as sharp, and one with a crisp background but soft eyes doesn't. Best of group prefers the frame with the sharpest eyes.
  - New filters: *Only with people* and *Focus missed the face*. A **SOFT FACE** badge in the grid, a *Faces* line in the details panel and an *Eye focus* sort.
  - The loupe's focus map (**H**) boxes each face with its eye sharpness.
  - Auto-Cull can reject photos where the focus missed the face.
  - Each folder is re-analysed once in the background the first time you open it after updating, to find the faces. Picks, rejects, stars, labels and edits are kept.
- **Looks (edit presets).** Ten built-in looks (Vivid, Soft & bright, Warm portrait, Matte film, Teal & orange, Moody, Landscape pop, Black & white, B&W high contrast, Clean & sharp). Hover over one to preview it on your photo, click to apply. Save your own looks, and apply any look to a whole selection from Cull (right-click › Edits › Apply look). Looks never change a crop, and switching looks doesn't stack them.
- **Colour mixer (HSL)**: hue, saturation and luminance for eight colour ranges. In black & white the luminance sliders set how light each colour becomes.
- **Colour grading** (tint shadows and highlights separately, with a balance control) and **film grain** that looks the same at any export size.
- **Level** (auto-straighten): finds the horizon or the verticals and straightens the photo. It does nothing when there's no clear line, instead of guessing.
- **Client proofing gallery** (Export): a web page your client opens in any browser - from a zip, a USB stick or any web host - to heart their favourites, with a full-screen viewer that works on phones. *Send my selection* copies, downloads or e-mails the list. **Import client selection** reads that list (or any e-mail or chat message with file names or frame numbers) and marks those photos as picks, a purple label or 5 stars.
- **Your name and copyright in every JPG** you save, export or put in a gallery (Settings › Your name on exported photos).
- **One-click updates**: when a new version is out, *Update now* downloads the installer, checks it, installs it quietly and restarts the app. Your settings, decisions and edits are kept.
- **Faster:** full-size exports with edits use less memory and render about 30% faster.
- **Fixes:** "1 photos" in the top bar. OpenCV 5 compatibility for straight-line detection.

## 4.4.0
- **New Edit screen** (press **E**, or the ◐ Edit button). Lightroom-style sliders for white balance (temperature, tint), light (exposure, contrast, highlights, shadows, whites, blacks), presence (clarity, dehaze, vibrance, saturation), detail (sharpening, noise reduction, colour noise), vignette, and black & white. There's a live RGB histogram with clipping warnings, a before/after view (**\\**) and a clipping overlay (**K**).
- **Auto** (**A**) sets the lighting for you, like Lightroom's Auto: exposure, contrast, highlights, shadows, whites and blacks, plus a little vibrance. **Auto WB** (**W**) removes colour casts.
- **RAW files (CR2, NEF, ARW, DNG…) are edited from the sensor data**, in 16-bit linear light, so blown-looking skies can be pulled back with Highlights and white balance works properly. RAW+JPEG pairs are edited from the RAW.
- **100% zoom in Edit** (click the photo, **Z** or **Space**; scroll or **+**/**−** for 50%–400%). The zoomed area is developed from the full-resolution file with all your edits, exactly as it will export, so you can judge sharpening and noise. Drag to move around, or use the navigator in the corner. Slider changes update the zoomed area in about 0.15 s, and Before/After compares the same spot.
- **Crop and straighten** with aspect presets (1:1, 4:5, 2:3, 16:9…), rotate and flip. Drag corners/edges, drag inside to move, Enter to apply (**R** opens the crop tool).
- **Edits are applied when you save JPGs** and never change your originals. They're stored with your decisions, so they survive renames, organising and updates. Undo/redo with Ctrl+Z / Ctrl+Y.
- **Edit many photos at once:** right-click a selection › Edits › *Auto tone*, *Copy / Paste edits* (Ctrl+Shift+C / V) or *Remove edits*. In Edit, *Sync to selected* and *Previous* reuse settings. Copy/paste leaves each photo's crop alone.
- Edited photos show their edits in the grid, loupe, filmstrip and compare, with an **EDITED** badge, an *Only edited* filter and a summary in the details panel.
- **Save as JPG now asks first**: folder, size (full size or a long edge), quality, rename template, apply edits, keep EXIF. Your choices are remembered. Share-ready JPEGs (Export) apply edits too.
- **Check for updates** (Settings or About, and once a day on start - can be turned off). It only offers a link; installing a new version keeps all your settings, decisions and edits.
- Command line: `python -m photo_sorter jpg FOLDER [--picks] [--auto] [--size 2048]`.
- **Fixes:** very detailed or noisy photos could fail to save as JPG ("Suspension not allowed here"). Saved JPGs from RAW-only photos now keep the camera's EXIF. The shortcuts window is two columns so it fits on smaller screens. The sidebar's Settings and shortcuts buttons stay visible at the smallest window size. Full-size exports with edits are about 30% faster.

## 4.3.0
- **Much faster culling.** Moving through photos with the arrow keys now takes a few milliseconds instead of a quarter to half a second, and a pick or reject about 60 ms instead of 650 ms. The details panel updates in place and keeps its layout, and the grid only redraws what changed.
- **Faster loupe.** Stepping between photos is about 6x quicker (roughly 70 ms instead of 450 ms). The photo appears at once from its thumbnail while the sharp version loads, and holding an arrow key no longer queues a decode for every photo you pass.
- **Filmstrip in the loupe.** Neighbouring photos with their pick, reject and star marks. Click or scroll it to move. Press F to show or hide it.
- **Faster analysis.** About a third faster for JPEGs. Each folder is re-measured once in the background the first time you open it after updating. Your picks, rejects, stars and labels are kept, and thumbnails show straight away.
- **Faster Save as JPG and share-ready JPEGs.** Several photos are converted at once.
- **Smoother scrolling** with precision touchpads, and only the thumbnails on screen load first after a big scroll.
- **Counts next to each filter** (All, Picks, Rejects…). The counts in the top bar are clickable and jump to that filter. Clearer message when filters hide every photo.
- **Fixes:**
  - Save as JPG and 100% zoom on RAW-only photos used the camera's small embedded preview on some cameras (older Sony, Olympus), not the full-resolution image.
  - "Remove from group" was not saved, so the photo returned to its group after reopening.
  - Organise could apply an old preview after you changed the template, mode or scope. It now asks you to preview again.
  - Writing XMP sidecars no longer freezes the window on big folders, and it can be stopped.
  - The decisions file is always written safely (temp file + rename) after moving files.

## 4.2.0
- **Save selected as JPG.** Select photos in Cull or Groups, then press Ctrl+J, right-click > "Save N as JPG…", or use the button on the Export screen. RAW, HEIC and PNG files become full-size, high-quality (95) JPEGs with their EXIF kept. Originals are never touched, and it appears in History so it can be undone.
- **Updates keep your place.** Settings, recent folders, analysis caches and decisions live outside the program, so installing 4.2 over an existing copy changes nothing of yours. Added `Update-PhotographyTools.bat` (in the update zip) for portable copies.

## 4.1.0
- **Import from memory card.** Cards are detected automatically. Photos are sorted into dated folders, RAW+JPEG pairs and sidecars stay together, and photos already imported are skipped. Free space is checked first and every copy is verified.
- **Insights screen.** Keeper rate, quality and sharpness spread, a shooting timeline, and breakdowns by camera, lens, focal length, aperture, ISO and shutter speed.
- **Share-ready JPEGs.** Resize (Instagram, web, Full HD, 4K or full size), sharpen for screens and add an optional watermark, with a live preview.
- **Find similar photos** (right-click any photo).
- **Delete originals after exporting.** Only photos with a verified copy are removed, and they go to the Recycle Bin.
- **Welcome screen** with your recent folders. Settings and About windows.
- **Animations:** sliding nav indicator, pop-up stamps when you pick, reject or rate, a confirmation flash in the loupe, a cross-fade between photos, toasts that slide in (with Undo), a smoothed progress bar, numbers that count up and charts that grow in. Animations can be turned off in Settings.
- **Packaging:** app icon, one-click `build.bat`, Windows version info, an Inno Setup installer (Start menu, desktop shortcut, folder right-click), and a GitHub Actions build.
- Shortcuts: Ctrl+F search, Ctrl+I import, F11 full screen, Ctrl+, settings.

## 4.0.0
- Rebuilt as one app: Cull, Groups, Auto-Cull, Organise, Export and History in a single window, sharing one analysis pass.
- New sharpness measure based on edge steepness, independent of subject matter, with a focus map and motion-blur detection.
- Better grouping (exposure-robust, chain-resistant), duplicates found across the whole shoot.
- XMP sidecars are Lightroom-compatible and merged, never overwritten. No permanent deletes, and every file operation can be undone.
