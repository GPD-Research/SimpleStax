# SimpleStax

Guided calibration and stacking for astrophotography on Linux. SimpleStax walks a night's work
in order (**Plan → Shoot → Import → Calibrate → Stack → Finish**) and picks a workflow for the
subject: planetary & lunar, nebulae, galaxies, star fields or the Milky Way. The result is a linear
TIFF/FITS to finish in a full editor; SimpleStax does not try to be one.

The guided steps (Plan, Shoot) can be skipped at any time and switched off per subject; the
subject's own processing pipeline still applies when they are.

## Linear pre-processing & external-editor checklist

Every stack exports both ready-to-view finished files (`finished.tif`, `finished.png`) and raw
linear master files (`stack.tif`, `stack.fits`) for full editors such as Darktable, GIMP, Siril,
or PixInsight. Because raw linear astro stacks require a specific sequence of operations before
general photo editors behave well, Finish offers two optional helpers:

- **Edit linear files…**: opens a 5-step astro pre-processing dialog in order —
  (1) **Stack-edge crop**, (2) **Background neutralization**, (3) **Star colour calibration**,
  (4) **Green-cast removal (SCNR)**, and (5) **Gentle Asinh pre-stretch** (`0` keeps pure linear
  data) — with a live zoomable preview and non-blocking stay-open **`i`** guide cards (`×` to
  close). Saving writes `prepped.tif` (16-bit) and `prepped.fits` (32-bit float) with one-click
  external-editor launch links.
- **Launch checklist**: spawns an independent, floating **Post-Processing Checklist** window
  (`simplestax --checklist`) that stays open even after you close SimpleStax, includes an
  **Always on top** toggle, and lists subject-specific steps in order (Deep Sky, Lunar/Planetary,
  or Moon HDR) with stay-open **`i`** guides. Launching from Finish includes the 5 linear prep
  steps at the top; launching after **Edit linear files…** omits them so only the remaining
  external-editor steps appear.

## Engines

Stacking is not reimplemented where a proven engine exists. Each engine runs as its own process,
so its dependencies stay out of the app:

| Subject | Engine | Notes |
| --- | --- | --- |
| Planetary & lunar | [PlanetarySystemStacker](https://github.com/Rolf-Hempel/PlanetarySystemStacker) (GPL-3) | Run headless (`PlanetarySystemStacker <frames> …`) from its own venv; it pins PyQt5. |
| Deep sky | SimpleStax's own Python pipeline (rawpy, astropy/ccdproc, astroalign, sep) | Planned for 0.3. |
| Plate solving | [ASTAP](https://www.hnsky.org/astap.htm) CLI (MPL-2.0) | Planned. |

The PSS engine is found at `$SIMPLESTAX_PSS`, then `~/.local/share/simplestax/pss-venv/bin/`,
then `PATH`. To set it up by hand:

```bash
# or press Install PSS on the Stack step, which runs the same commands
python3 -m venv ~/.local/share/simplestax/pss-venv
~/.local/share/simplestax/pss-venv/bin/pip install --no-deps planetary-system-stacker
~/.local/share/simplestax/pss-venv/bin/pip install numpy scipy astropy scikit-image \
  opencv-python-headless matplotlib psutil PyQt5
```

(PSS 0.9.8 declares `numpy<1.23`, which has no wheels for current Python; it runs on NumPy 2.)

## Development

```bash
pip install -e ".[dev]"
ruff check . && ruff format --check .
QT_QPA_PLATFORM=offscreen pytest -q
python -m simplestax
```

Versioning is automatic. Each PR carries exactly one label, checked in CI:

| Label | When |
| --- | --- |
| `semver:patch` | Single-component fixes, syntax corrections, UI polish, localised bug fixes. |
| `semver:minor` | A finished multi-stage change, a new tool pipeline, or a clear step up in processing capability. |
| `semver:major` | A long-term goal reached, or a structural rewrite that changes how the app works. |
| `semver:none` | Docs, CI or tests only; no release. |

PRs add their notes under **Unreleased** below. On merge, the Release workflow bumps
`__version__` (`scripts/bump_version.py`), turns Unreleased into the new version's section (or
uses the PR title if it is empty), tags `vX.Y.Z` and attaches `simplestax_X.Y.Z_amd64.deb` and
`simplestax_latest_amd64.deb` to the Release.

Install: `sudo apt install ./simplestax_latest_amd64.deb`

## Frame library

Import files frames into a library folder (default `~/SimpleStax`), one folder per night, indexed
in `library.sqlite`. A night runs noon to noon, so frames shot after midnight stay with their
evening.

```
<night>/lights/<focal>_<f>_<exposure>_<ISO>/<subject>/<name>_<subject>_<night>.ARW
<night>/darks/<exposure>_<ISO>/     match lights by exposure, ISO and night (sensor temperature)
<night>/flats/<focal>_<f>/          match by lens, aperture and night (dust, focus)
<night>/bias/<ISO>/                 match by ISO from any night
```

Several nights of one subject can be stacked together, each calibrated with its own masters, so a
summer and a winter session never share darks.

## Unreleased

- **Planetary / Lunar video & Finish fixes**:
  - **Finish**: allowed **Sky brightness** down to `0.00` (linear, no MTF stretch) and set
    planetary/lunar auto-finish to `background=0.0` and `white=100.0` so small bright planets on
    a dark sky are no longer blown out to pure white with boosted chromatic halos.
  - **Video**: fixed case-sensitive Linux file filters so uppercase camera videos (`.MP4`, `.MOV`,
    `.MTS`, `.SER`) appear without choosing "All files", and added **Target**, **Lens**, and
    **Save to (Library…)** controls directly on the Video page.
  - **Import**: clarified that the frame picker folder browser lists both RAW stills and video
    clips.

## Version 1.0.0-rc.8 (December 2026)

- **Shoot**: renamed the frame-count column to **Minimum Frames** and added a tip below the table
  recommending 10–15% extra frames to leave headroom for sharpness ranking and rejection.

## Version 1.0.0-rc.7 (December 2026)

- Workflow polish & continuous quality feedback:
  - **Plan & Import**: focal length fields now display tenths (`500.0 mm`) instead of hundredths.
  - **Shoot**: numbered steps (`1. Flat Frames`, `2. Light Frames`, `3. Dark Frames`, `4. Bias Frames`),
    reordered columns (`Done | Step | When | Frames | How to shoot`), and larger standalone frame counts.
  - **Import**: added a 4-box color-coded frame counter (Lights, Darks, Flats, Bias) with large
    scaling numerators over `/ recommended` from Shoot (green ≥90%, yellow 75–<90%, red <75%), plus
    a temperature-match warning with an explicit override when importing darks dated on a different
    night than the active lights.
  - **Stack**: added `25%`, `50%`, `75%` scale markers under the **Keep sharpest** slider and a
    live top-right indicator comparing kept frames against Shoot's recommended count (green ≥100%,
    yellow 90–<100%, red <90%).
  - **Finish**: added a compact bottom-right summary showing the actual frame counts used to build
    the finished stack.

## Version 1.0.0-rc.6 (December 2026)

- Shoot checklist: redesigned the **Shoot** stage as a spaced, checkable table ordered
  **Flats (twilight) → Lights (dark sky) → Darks (right after lights at matching temp/ISO/shutter)
  → Bias**, with live completion count and a **Reset checklist** button.

## Version 1.0.0-rc.5 (December 2026)

- Workflow handoffs: **Plan → Import** now transfers Target to Subject (remaining editable) and
  carries lens focal length / aperture even for lunar and planetary plans; **Import → Calibrate**
  now defaults Calibrate's subject selector to the imported subject, shows the active camera/lens
  context, and pre-ticks the matching lens/exposure session.

## Version 1.0.0-rc.4 (December 2026)

- Finish & linear workflow: added an optional **Edit linear files…** pre-processing dialog with
  five ordered astro-specific tools (stack-edge crop, background neutralization, star colour
  calibration, SCNR green removal, gentle Asinh pre-stretch) that saves `prepped.tif` and
  `prepped.fits` for external editors, plus a detached **Launch checklist** floating window
  (subject-specific ordered checkboxes, **Always on top** toggle, and non-blocking stay-open **`i`**
  guide cards with `×` close buttons that automatically include or omit the 5 linear steps).

## Version 1.0.0-rc.3 (December 2026)

- UI theme: added a modern dark observatory theme (`Fusion` + `QPalette` + QSS) with rounded
  buttons and inputs, sleek gradient sliders, pill-style sidebar navigation, dark preview frames,
  and translucent dropdown menus and popups.

## Version 1.0.0-rc.2 (December 2026)

- Finish: after export, all four output files (`finished.tif`, `finished.png`, linear `stack.tif`,
  and linear `stack.fits`) now have individual **Show in file manager** links, and the linear
  outputs offer one-click launch in installed external editors (Darktable, Siril, GIMP, RawTherapee,
  ART, Krita, ASTAP, or the system default app).

## Version 1.0.0-rc.1 (December 2026)

- Manual release

## Version 0.16.0 (December 2026)

- Stack, Finish & Video previews: replaced static previews on **Stack** and **Finish** with a live
  zoom-and-pan viewer (up to **3200%** zoom, `Fit` / `100%` / `400%` / `Zoom +/−`, scroll to zoom,
  drag to pan, double-click to toggle Fit/100%, preserving zoom & pan while adjusting Finish
  sliders) and made **Video** sharpest-frame thumbnails clickable to inspect at full resolution.

## Version 0.15.0 (December 2026)

- Plan: added a built-in offline declination catalogue of the top 53 Messier astrophotography
  targets (accepting `M42`, `M 42`, `Messier 42`, or common names like `Orion Nebula` and
  `Andromeda`) as the default lookup, with SIMBAD TAP fallback (and normalized catalog spacing) for
  unlisted targets.

## Version 0.14.0 (December 2026)
- Stack & Video: replaced the capped planetary keep-% box with a synchronized **Keep sharpest**
  slider and numeric input (`1–100%`) on both the **Video** and **Stack** pages, defaulting to
  **10%** for lunar/planetary lucky imaging and **100%** for deep sky (wired into both PSS and the
  deep-sky engine so you can compare renders at any percentage).

## Version 0.13.0 (December 2026)

- Finish: after exporting, clickable links and a **Show in file manager** button highlight
  `finished.tif` directly in your file browser, and a **View full size** button opens a built-in
  zoom-and-pan viewer (scroll to zoom, drag to pan, Fit / 100%).
- Import frame picker: EXIF filters now default to **off** (no EXIF scan when opening large folders),
  a fast **Date** filter narrows frames by file date before any EXIF read, and EXIF updates are
  batched so 1,000+ image folders open without freezing.

## Version 0.12.0 (December 2026)

- Streamlined **Moon** / **Planets** video workflow (**Video → Finish**): direct video file picker
  (`.mp4`, `.mts`, `.m2ts`, `.mov`, `.avi`, `.mkv`, `.ser`), `ffmpeg` frame extraction and
  centring with a sharpest-frame thumbnail preview and configurable **Keep sharpest %** control
  before stacking in PSS — no folder-picker confusion or flats prompt.
- Simplified default paths with an **Advanced** toggle: **Moon HDR** defaults to a lights-only
  **Import → Stack → Finish** path and auto-fills the target name (`Moon` / `Moon HDR` / `Planets`)
  so you don't retype it; turning on **Advanced** exposes full planning, RAW bursts and optional
  calibration (darks/flats/bias).
- Lights-count-aware calibration recommendations showing diminishing returns by subject and light
  count, visible even in the simplified workflow.

## Version 0.11.1 (December 2026)

- Fix `ffprobe`/`ffmpeg`/PSS failing inside the `.deb` PyInstaller bundle when `LD_LIBRARY_PATH`
  pointed system binaries at SimpleStax's bundled `libstdc++.so.6`.
- Import & planetary/lunar stacking now accept Sony AVCHD `.MTS` / `.m2ts` and `.mkv` videos
  (pre-extracted with `ffmpeg` and cropped per frame before PSS, same as `.mp4`/`.mov`/`.avi`).

## Version 0.11.0 (December 2026)

- Planetary & lunar videos (`.mp4`, `.mov`, `.avi`) are pre-extracted with `ffmpeg` and cropped
  around the planet or Moon per frame before PlanetarySystemStacker, removing untracked drift and
  handling camera codecs that PSS's OpenCV cannot decode; `.ser` files still go straight to PSS.
  Temporary TIFFs are deleted afterwards.

## Version 0.10.0 (December 2026)

- Moon HDR workflow. A separate **Moon HDR** subject aligns exposure-bracketed RAW stills
  (e.g. ±1 to ±2 EV) on the Moon, scales each frame by its EXIF exposure, and merges unsaturated
  highlights into a 32-bit linear HDR stack for Finish (no PSS required).

## Version 0.9.0 (December 2026)

- Plan: a Target field looks the object up in SIMBAD (Enter or Look up) and fills the declination,
  which stays editable; unknown names and offline lookups leave your number alone.
- Plan: Camera maker / Sensor format selectors fill sensor width and height from a table (Sony,
  Canon, Nikon, Fujifilm, Pentax, OM System, Panasonic, Leica, Hasselblad, ZWO); Custom keeps
  manual values. Importing frames reads the EXIF camera model and selects the matching format,
  remembered for the next launch.

## Version 0.8.0 (October 2026)

- Moon workflow. A separate **Moon** subject (Planets is now its own entry) has PSS align
  on surface detail instead of the disc, crops bursts to the frame when the Moon overflows it,
  balances the disc to neutral grey and sharpens harder. Plan shows how many pixels the Moon
  spans at your focal length and whether it fits. Saturation stays on its slider for "mineral moon"
  colours.

## Version 0.7.0 (October 2026)

- Planetary RAW bursts. RAW stills imported as planetary lights are calibrated on the sensor grid
  with that night's darks, flats and bias, cropped around the planet or Moon (which also takes out
  drift between frames), and passed to PlanetarySystemStacker as 16-bit TIFFs. Each night's burst is
  one stack. The temporary TIFFs are deleted afterwards.

## Version 0.6.0 (October 2026)

- Planetary stacking. Import planetary videos (`.avi`, `.mp4`, `.mov`, `.ser`) as lights, and
  Stack runs each one through PlanetarySystemStacker, keeping the sharpest 10% of frames. If PSS
  isn't set up, an Install PSS button installs it in its own folder. The stack opens in Finish with
  a planetary preset: linear tones, the planet's own colour, and a new Sharpening slider.

## Version 0.5.0 (October 2026)

- New Finish step after Stack. It measures the linear stack and picks settings for the subject:
  a black point just below the sky, a white point, star colour balance, a stretch that puts the
  sky at the subject's target brightness, colour-noise reduction, saturation and SCNR green
  removal (strength set from how much green is left). Every value is a slider with a live
  preview and a reset to the automatic choice. Export writes `finished.tif` (16-bit) and
  `finished.png` next to the stack, in its own process with a progress meter.

## Version 0.4.0 (October 2026)

- Stack removes the light-pollution gradient by default. It fits a smooth surface to each colour's
  sky background, leaving out stars and bright subjects, and subtracts it. The sky ends up flat and
  neutral grey. Untick "Remove light-pollution gradient" to keep the raw background.
- Stacks are converted from the camera's own colour to linear sRGB with the camera's colour
  matrix (from LibRaw), so colours match what a raw editor shows instead of looking green.

## Version 0.3.0 (October 2026)

- Calibrate and Stack: deep-sky stacking for nebulae, galaxies, star fields and the Milky Way.
  Calibrate lists the nights a subject has lights for. Tick one or more, and choose whether to use
  the darks, flats and bias found for them; each choice says what it fixes or what happens
  without it. Lights-only works: untracked frames drift across the sensor, so outlier rejection
  removes hot pixels. Stack runs in its own process with a progress meter. It calibrates on the
  raw Bayer grid (master darks, flats and bias are medians), demosaics, registers on stars
  (astroalign), rejects outliers per pixel (leave-one-out kappa-sigma, so memory doesn't grow
  with the frame count) and averages. It writes a linear 32-bit FITS, a 16-bit TIFF and a
  stretched preview to `<library>/stacks/<subject>/<date_time>/`.

## Version 0.2.1 (October 2026)

- Import: the Select buttons open SimpleStax's own frame picker. It lists a folder's RAWs with
  their exposure, ISO, focal length, aperture and date, read in the background with a progress
  meter, and dims frames whose EXIF doesn't match the shot profile (one checkbox per setting).
  Frames that don't record a value (manual or adapted lenses) aren't dimmed for it, every frame
  stays selectable, and Select matching picks the bright ones.

## Version 0.2.0 (October 2026)

- Import: a shot profile (focal length, aperture, exposure, ISO) and a subject, then Select
  lights / darks / flats / bias buttons that copy or move the picked frames into the frame
  library. Lights are renamed with the subject and night; the subject list is kept for later
  filtering. Date, exposure, ISO and lens are read from EXIF, and frames that don't match the
  profile are flagged before filing. Copying shows a progress meter.
- A red outline marks the next control that needs input (exposure, subject, or the next missing
  frame kind for the subject), and every control has a tooltip.

## Version 0.1.2 (October 2026)

- Plan rounds the NPF limit down to a shutter speed the camera can actually set (1/3-stop
  steps, e.g. 3.6 s → 3.2″).

## Version 0.1.1 (October 2026)

- PSS is only offered when its launcher is actually executable.
- Releases build from the merged PR's own commit and push the version tag only after the .deb
  builds; a failed upload can be republished from an existing tag without another bump.

## Version 0.1.0 (October 2026)

- Qt (PySide6) window: subject picker, the six steps down the side, and a per-subject
  "Guided planning" switch that hides Plan and Shoot; Plan has Skip to import.
- Plan estimates pixel pitch, crop factor and the longest untracked exposure (NPF rule, with the
  500 rule for comparison), and recommends dark, flat and bias counts for the number of lights,
  with the noise a master dark adds without dithering. Shoot turns that into a checklist.
- PSS adapter: command line, job validation and progress from its stage lines.
- Text progress meters (`[########------------]  40%`) for the processing steps to use.
- CI (ruff, pytest) and a tag-triggered `.deb` release.

## Licence

GPL-3.0-or-later. See [LICENSE](LICENSE).
