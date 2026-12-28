"""
Planetary engine: each video, and each night's RAW burst, is stacked by PlanetarySystemStacker,
then saved the same way as a deep-sky stack so Finish can pick it up. Container videos (.avi,
.mov, .mp4) are decoded with ffmpeg and cropped around the object per frame to remove drift;
RAW bursts are calibrated on the CFA grid and cropped the same way. .ser videos go straight to PSS.

PSS runs as its own process from its own virtual environment (see `pss.py`); this module only
reads and writes images. `simplestax --engine planetary job.json` runs a stack and
`simplestax --engine pss-install` sets PSS up.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable
from pathlib import Path

import numpy as np
import tifffile
from scipy import ndimage

from simplestax.cfa import UnsupportedSensor, demosaic, read_cfa
from simplestax.engines import pss
from simplestax.engines.deepsky import Reader, build_masters, calibrate
from simplestax.frames import RAW_SUFFIXES, VIDEO_SUFFIXES
from simplestax.output import read_fits, write_fits, write_png, write_tiff16
from simplestax.stacking import StackJob

Emit = Callable[[dict], None]
VideoExtractor = Callable[[Path, Path, Callable[[float, str], None]], list[list[str]]]
EXTRACT_VIDEO_SUFFIXES = tuple(s for s in VIDEO_SUFFIXES if s != ".ser")
PREVIEW_WIDTH = 720
CROP_MARGIN = 1.6  # crop side as a multiple of the planet's or Moon's size
MIN_CROP = 128
PSS_DEPENDENCIES = (
    "numpy",
    "scipy",
    "astropy",
    "scikit-image",
    "opencv-python-headless",
    "matplotlib",
    "psutil",
    "PyQt5",
)


class EngineError(RuntimeError):
    pass


def _system_env() -> dict[str, str]:
    """Environment for external binaries, without PyInstaller's bundled library path."""
    env = os.environ.copy()
    if "LD_LIBRARY_PATH_ORIG" in env:
        orig = env.pop("LD_LIBRARY_PATH_ORIG")
        if orig:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    elif getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
    return env


def flat_for(job: StackJob) -> Path | None:
    """PSS takes one flat, as a video or a single image; RAW flats can't be passed to it."""
    for group in job.groups:
        for flat in group.flats:
            if Path(flat).suffix.lower() in (
                ".avi",
                ".mov",
                ".mp4",
                ".ser",
                ".tif",
                ".tiff",
                ".png",
            ):
                return Path(flat)
    return None


def bright_object(rgb: np.ndarray) -> tuple[float, float, int] | None:
    """Centre (y, x) and size in pixels of the biggest bright object: the planet or the Moon."""
    step = max(1, max(rgb.shape[1:]) // 1000)
    luma = ndimage.uniform_filter(rgb[:, ::step, ::step].mean(axis=0), 3)
    flat = luma.ravel()
    # Not the median: a Moon can cover most of the frame, and its median is the surface.
    # 10th brightest sample skips a single saturated hot pixel's 3x3 box (9 samples) while still
    # landing inside a tiny planet (~10 px in 4K) or a thin crescent.
    k = min(10, flat.size)
    sky = float(np.percentile(flat, 1))
    peak = float(np.partition(flat, flat.size - k)[-k])
    if peak <= sky:
        return None
    labels, count = ndimage.label(luma > sky + 0.25 * (peak - sky))
    if count == 0:
        return None
    biggest = int(np.argmax(ndimage.sum_labels(np.ones_like(luma), labels, range(1, count + 1))))
    box = ndimage.find_objects(labels)[biggest]
    cy, cx = ndimage.center_of_mass(np.clip(luma - sky, 0, None), labels, biggest + 1)
    size = max(box[0].stop - box[0].start, box[1].stop - box[1].start)
    return cy * step, cx * step, size * step


def crop(rgb: np.ndarray, centre: tuple[float, float], size: tuple[int, int]) -> np.ndarray:
    """A window of [size] centred on the object, slid inside the frame at the edges."""
    _, h, w = rgb.shape
    top = int(np.clip(round(centre[0] - size[0] / 2), 0, h - size[0]))
    left = int(np.clip(round(centre[1] - size[1] / 2), 0, w - size[1]))
    return rgb[:, top : top + size[0], left : left + size[1]]


def crop_size(found_size: float, shape: tuple[int, int]) -> tuple[int, int]:
    """Square around the object, but never past the frame: a Moon bigger than the frame keeps
    the whole of that axis."""
    side = max(MIN_CROP, int(found_size * CROP_MARGIN) // 2 * 2)
    return min(side, shape[0] // 2 * 2), min(side, shape[1] // 2 * 2)


def stabilisation(job: StackJob) -> str:
    """PSS aligns planets on the disc; the Moon often fills the frame, so align on its detail."""
    return "Surface" if job.workflow == "lunar" else "Planet"


def prepare_burst(
    paths: list[Path],
    masters,
    reader: Reader,
    folder: Path,
    progress: Callable[[float, str], None],
) -> tuple[np.ndarray, list[list[str]]]:
    """Calibrate RAW frames on the CFA grid, crop around the object and write 16-bit TIFFs for
    PSS. Cropping on each frame's own centre also takes out drift between frames. Returns the
    camera-to-sRGB matrix, to apply to the stack, and the frames that were left out."""
    folder.mkdir(parents=True, exist_ok=True)
    side = scale = colour = None
    skipped: list[list[str]] = []
    for i, path in enumerate(paths):
        progress(i / len(paths), f"calibrating {path.name}")
        try:
            frame = reader(path)
            rgb = demosaic(calibrate(frame, masters), frame.pattern)
            found = bright_object(rgb)
            if found is None:
                raise ValueError("no planet or Moon found in it")
            if side is None:
                side = crop_size(found[2], rgb.shape[1:])
                scale = (frame.white - float(frame.black.mean())) * float(frame.wb.max())
                colour = frame.colour
                shape = rgb.shape
            elif rgb.shape != shape:
                raise ValueError(f"it is {rgb.shape[1:]}, the first frame is {shape[1:]}")
            window = crop(rgb, found[:2], side)
            data = np.clip(window / scale * 65535, 0, 65535).astype(np.uint16)
            tifffile.imwrite(folder / f"{i:05d}.tif", np.moveaxis(data, 0, -1), photometric="rgb")
        except (UnsupportedSensor, OSError, ValueError) as error:
            skipped.append([path.name, str(error)])
    if len(paths) - len(skipped) < 2:
        raise EngineError("a RAW burst needs at least two frames that show the planet or Moon")
    return colour, skipped


def _parse_rate(text: str) -> float | None:
    text = text.strip()
    if not text:
        return None
    try:
        if "/" in text:
            top, bottom = text.split("/", 1)
            value = float(top) / float(bottom)
        else:
            value = float(text)
    except (ValueError, ZeroDivisionError):
        return None
    return value if value > 0 else None


def _pick_video_stream(streams: list[dict]) -> dict:
    """Pick the default non-thumbnail video stream, falling back to the first video stream."""
    regular = [s for s in streams if not s.get("disposition", {}).get("attached_pic")]
    candidates = regular or streams
    for stream in candidates:
        if stream.get("disposition", {}).get("default"):
            return stream
    return candidates[0]


def probe_video(path: Path, ffprobe: str | None = None) -> tuple[int, int, int | None, int]:
    """Return (width, height, total_frames_or_None, stream_index) for the main video stream."""
    ffprobe = ffprobe or shutil.which("ffprobe")
    if ffprobe is None:
        raise EngineError("Pre-extracting video frames needs ffmpeg (sudo apt install ffmpeg).")
    done = subprocess.run(
        [
            ffprobe,
            "-v",
            "error",
            "-select_streams",
            "v",
            "-show_entries",
            "stream=index,width,height,nb_frames,avg_frame_rate,r_frame_rate,duration"
            ":stream_disposition=default,attached_pic",
            "-show_entries",
            "format=duration",
            "-of",
            "json",
            str(path),
        ],
        capture_output=True,
        text=True,
        env=_system_env(),
    )
    if done.returncode != 0:
        detail = (done.stderr or done.stdout).strip()[-300:]
        raise EngineError(f"ffprobe couldn't read {path.name}: {detail or 'unknown error'}")
    try:
        data = json.loads(done.stdout)
        stream = _pick_video_stream(data["streams"])
        width, height = int(stream["width"]), int(stream["height"])
        stream_index = int(stream["index"])
    except (ValueError, KeyError, IndexError, TypeError) as error:
        raise EngineError(f"ffprobe found no video stream in {path.name}") from error
    if width <= 0 or height <= 0:
        raise EngineError(f"ffprobe reported invalid dimensions for {path.name}")
    total: int | None = None
    raw_frames = stream.get("nb_frames")
    if raw_frames is not None and str(raw_frames).isdigit() and int(raw_frames) > 0:
        total = int(raw_frames)
    else:
        raw_dur = stream.get("duration") or data.get("format", {}).get("duration")
        fps = _parse_rate(str(stream.get("avg_frame_rate", ""))) or _parse_rate(
            str(stream.get("r_frame_rate", ""))
        )
        try:
            duration = float(raw_dur) if raw_dur is not None else 0.0
        except ValueError:
            duration = 0.0
        if duration > 0 and fps:
            total = max(1, round(duration * fps))
    return width, height, total, stream_index


def _read_exact(stream, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining > 0:
        chunk = stream.read(remaining)
        if not chunk:
            break
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def prepare_video(
    path: Path,
    folder: Path,
    progress: Callable[[float, str], None],
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
) -> list[list[str]]:
    """Decode a container video with ffmpeg, centre and crop each frame around the planet or Moon,
    and write 8-bit RGB TIFFs for PSS. Returns any skipped-frame notices."""
    ffmpeg = ffmpeg or shutil.which("ffmpeg")
    if ffmpeg is None:
        raise EngineError("Pre-extracting video frames needs ffmpeg (sudo apt install ffmpeg).")
    width, height, total, stream_index = probe_video(path, ffprobe)
    folder.mkdir(parents=True, exist_ok=True)
    frame_bytes = width * height * 3
    side: tuple[int, int] | None = None
    index = kept = blank = 0
    with tempfile.TemporaryFile() as err_file:
        process = subprocess.Popen(
            [
                ffmpeg,
                "-v",
                "error",
                "-noautorotate",
                "-i",
                str(path),
                "-map",
                f"0:{stream_index}",
                "-vf",
                "yadif=mode=0:parity=-1:deint=1",
                "-vsync",
                "0",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=err_file,
            env=_system_env(),
        )
        assert process.stdout is not None
        try:
            while True:
                raw = _read_exact(process.stdout, frame_bytes)
                if len(raw) < frame_bytes:
                    break
                if total:
                    progress(
                        min(index / total, 1.0),
                        f"{path.name}: extracting frame {index + 1}/{total}",
                    )
                else:
                    progress(
                        min(0.95, index / (index + 100)),
                        f"{path.name}: extracting frame {index + 1}",
                    )
                index += 1
                hwc = np.frombuffer(raw, np.uint8).reshape(height, width, 3)
                rgb = np.moveaxis(hwc, -1, 0)
                found = bright_object(rgb)
                if found is None:
                    blank += 1
                    continue
                if side is None:
                    side = crop_size(found[2], (height, width))
                window = crop(rgb, found[:2], side)
                tifffile.imwrite(
                    folder / f"{kept:05d}.tif",
                    np.ascontiguousarray(np.moveaxis(window, 0, -1)),
                    photometric="rgb",
                )
                kept += 1
        finally:
            process.stdout.close()
            returncode = process.wait()
            err_file.seek(0)
            stderr = err_file.read().decode(errors="replace").strip()
    if returncode != 0 and kept < 2:
        raise EngineError(f"ffmpeg couldn't decode {path.name}: {stderr[-300:] or 'unknown error'}")
    if kept < 2:
        raise EngineError(f"{path.name} needs at least two frames that show the planet or Moon")
    return [[path.name, f"{blank} frame(s) skipped (no planet or Moon found)"]] if blank else []


def read_stack(path: Path) -> np.ndarray:
    """A PSS 16-bit FITS as (3, H, W) float on 0..1."""
    return np.ascontiguousarray(read_fits(path), np.float32) / 65535.0


def save(out: Path, name: str, rgb: np.ndarray, subject: str) -> dict:
    fits, tiff, preview = out / f"{name}.fits", out / f"{name}.tif", out / f"{name}_preview.png"
    write_fits(
        fits, rgb, {"OBJECT": subject or "unknown", "CREATOR": "SimpleStax planetary engine"}
    )
    write_tiff16(tiff, rgb, 1.0)
    step = max(1, -(-rgb.shape[2] // PREVIEW_WIDTH))
    small = rgb[:, ::step, ::step]
    write_png(preview, np.clip(small / max(float(np.percentile(small, 99.9)), 1e-6), 0, 1))
    return {"fits": str(fits), "tiff": str(tiff), "preview": str(preview)}


def run(
    job: StackJob,
    emit: Emit,
    executable: str | None = None,
    reader: Reader = read_cfa,
    extract_video: VideoExtractor = prepare_video,
) -> dict:
    executable = executable or pss.find_executable()
    if executable is None:
        raise EngineError(
            "PlanetarySystemStacker isn't installed. Use Install PSS on the Stack step."
        )
    out = Path(job.output)
    out.mkdir(parents=True, exist_ok=True)
    flat = flat_for(job)
    # One PSS run per video, and one per night for RAW stills (a burst).
    units: list[tuple[str, object]] = []
    for group in job.groups:
        raws = [Path(p) for p in group.lights if Path(p).suffix.lower() in RAW_SUFFIXES]
        units += [(Path(p).name, Path(p)) for p in group.lights if Path(p) not in raws]
        if raws:
            units.append((f"RAW burst {group.night}", (group, raws)))
    if not units:
        raise EngineError("There are no videos or RAW frames to stack.")
    stacks, skipped = [], []
    for i, (label, unit) in enumerate(units):

        def progress(fraction: float, message: str, i: int = i) -> None:
            emit({"progress": round((i + fraction) / len(units), 4), "message": message})

        colour, work = None, None
        if isinstance(unit, Path) and unit.suffix.lower() in EXTRACT_VIDEO_SUFFIXES:
            work = out / f"pss-frames-{i}-{unit.stem}".replace(".", "-")
            share = 0.5
            try:
                skipped += extract_video(unit, work, lambda f, m: progress(0.5 * f, m))
            except EngineError as error:
                shutil.rmtree(work, ignore_errors=True)
                skipped.append([label, str(error)])
                continue
            source, pss_flat, move_stem = work, None, unit.stem
        elif isinstance(unit, Path):
            source = unit
            pss_flat = None if unit.is_dir() else flat
            share, move_stem = 0.0, unit.stem
        else:
            group, raws = unit
            work = out / f"pss-frames-{group.night}".replace(".", "-")
            share = 0.5

            def tick(message: str) -> None:
                progress(0.0, message)

            masters = build_masters(group, reader, out, tick)
            colour, left_out = prepare_burst(
                raws, masters, reader, work, lambda f, m: progress(0.5 * f, m)
            )
            skipped += left_out
            source, pss_flat, move_stem = work, None, work.stem  # calibrated already, on CFA grid
        progress(share, f"{label}: starting PSS")
        made = pss.output_path(source, "fits")
        made.unlink(missing_ok=True)
        stack_pct = max(
            1,
            min(
                100,
                int(job.stack_percent if job.stack_percent is not None else pss.STACK_PERCENT),
            ),
        )
        job_pss = pss.PssJob(
            [source],
            stabilisation=stabilisation(job),
            stack_percent=stack_pct,
            out_format="fits",
            flat=pss_flat,
        )
        process = subprocess.Popen(
            pss.command(job_pss, executable),
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            env={**_system_env(), "QT_QPA_PLATFORM": "offscreen"},
        )
        tail: list[str] = []
        for line in process.stdout:
            tail = (tail + [line.rstrip()])[-5:]
            stage = pss.stage_of(line)
            if stage is not None:
                fraction = share + (1 - share) * stage / len(pss.STAGES)
                progress(fraction, f"{label}: {pss.STAGES[stage]}")
        ok = process.wait() == 0 and made.exists()
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
        if not ok:
            skipped.append([label, " / ".join(t for t in tail if t) or "PSS failed"])
            continue
        rgb = read_stack(made)
        if colour is not None:
            rgb = np.einsum("ij,jhw->ihw", colour, rgb, dtype=np.float32)
        name = "stack" if not stacks else f"stack_{len(stacks) + 1}"
        stacks.append({"video": label, **save(out, name, rgb, job.subject)})
        shutil.move(made, out / f"{move_stem}_pss.fits")
        progress(1.0, f"{label}: saved")
    if not stacks:
        raise EngineError("PSS couldn't stack any of them: " + "; ".join(s[1] for s in skipped))
    return {
        **{k: stacks[0][k] for k in ("fits", "tiff", "preview")},
        "engine": "planetary",
        "stacked": len(stacks),
        "stacks": stacks,
        "skipped": skipped,
        "stack_percent": stack_pct,
    }


def install_steps(python: str, venv: Path = pss.DEFAULT_VENV) -> list[tuple[str, list[str]]]:
    pip = [str(venv / "bin" / "python"), "-m", "pip", "install", "--quiet"]
    return [
        ("creating PSS's own Python environment", [python, "-m", "venv", "--clear", str(venv)]),
        # PSS 0.9.8 pins numpy<1.23, which has no wheels for current Python; it runs on NumPy 2.
        ("downloading PlanetarySystemStacker", [*pip, "--no-deps", "planetary-system-stacker"]),
        ("downloading the libraries PSS needs", [*pip, *PSS_DEPENDENCIES]),
    ]


def install(emit: Emit) -> dict:
    python = shutil.which("python3")
    if python is None:
        raise EngineError("Installing PSS needs python3 (sudo apt install python3-venv).")
    steps = install_steps(python)
    for i, (message, command) in enumerate(steps):
        emit({"progress": round(i / len(steps), 4), "message": message})
        done = subprocess.run(command, capture_output=True, text=True, env=_system_env())
        if done.returncode != 0:
            raise EngineError(f"{message} failed: {(done.stderr or done.stdout).strip()[-400:]}")
    emit({"progress": 1.0, "message": "done"})
    found = pss.find_executable()
    if found is None:
        raise EngineError("PSS installed but its launcher wasn't found.")
    return {"pss": found}


def frame_sharpness(hwc: np.ndarray) -> float:
    """Fast Laplacian-variance sharpness score on downsampled luminance of an HWC RGB frame."""
    step = max(1, max(hwc.shape[:2]) // 512)
    luma = hwc[::step, ::step].mean(axis=2).astype(np.float32)
    return float(ndimage.laplace(luma).var())


def extract_preview(
    video: Path,
    out: Path,
    emit: Emit,
    top_n: int = 8,
    ffmpeg: str | None = None,
    ffprobe: str | None = None,
) -> dict:
    """Extract & centre video frames, rank them by sharpness, and save thumbnails of the best."""
    out.mkdir(parents=True, exist_ok=True)
    if video.suffix.lower() == ".ser":
        emit({"progress": 1.0, "message": f"{video.name}: SER goes straight to PSS"})
        return {
            "frames_dir": str(video),
            "video": video.name,
            "extracted": 0,
            "skipped": [],
            "thumbnails": [],
            "direct": True,
        }
    frames_dir = out / "extracted"
    if frames_dir.exists():
        shutil.rmtree(frames_dir, ignore_errors=True)
    skipped = prepare_video(
        video,
        frames_dir,
        lambda f, m: emit({"progress": round(0.8 * f, 4), "message": m}),
        ffmpeg=ffmpeg,
        ffprobe=ffprobe,
    )
    tiffs = sorted(frames_dir.glob("*.tif"))
    scored: list[tuple[float, Path]] = []
    for i, path in enumerate(tiffs):
        if i % 20 == 0:
            emit(
                {
                    "progress": round(0.8 + 0.15 * i / max(len(tiffs), 1), 4),
                    "message": f"ranking sharpness ({i + 1}/{len(tiffs)})",
                }
            )
        scored.append((frame_sharpness(tifffile.imread(path)), path))
    scored.sort(key=lambda item: item[0], reverse=True)
    thumb_dir = out / "preview_thumbs"
    if thumb_dir.exists():
        shutil.rmtree(thumb_dir, ignore_errors=True)
    thumb_dir.mkdir(parents=True, exist_ok=True)
    thumbnails: list[dict] = []
    for rank, (score, path) in enumerate(scored[:top_n], start=1):
        hwc = tifffile.imread(path)
        step = max(1, max(hwc.shape[:2]) // 240)
        small = np.moveaxis(hwc[::step, ::step], -1, 0).astype(np.float32) / 255.0
        thumb = thumb_dir / f"rank_{rank:02d}.png"
        write_png(thumb, np.clip(small, 0.0, 1.0))
        thumbnails.append({"path": str(thumb), "frame": path.name, "score": round(score, 1)})
    emit({"progress": 1.0, "message": f"extracted {len(tiffs)} frames"})
    return {
        "frames_dir": str(frames_dir),
        "video": video.name,
        "extracted": len(tiffs),
        "skipped": skipped,
        "thumbnails": thumbnails,
        "direct": False,
    }


def main_extract(argv: list[str]) -> int:
    def emit(message: dict) -> None:
        print(json.dumps(message), flush=True)

    if len(argv) != 2:
        print("usage: simplestax --engine planetary-extract VIDEO OUT_DIR", file=sys.stderr)
        return 2
    try:
        emit({"result": extract_preview(Path(argv[0]), Path(argv[1]), emit)})
    except EngineError as error:
        emit({"error": str(error)})
        return 1
    except Exception as error:
        traceback.print_exc()
        emit({"error": f"{type(error).__name__}: {error}"})
        return 1
    return 0


def main(argv: list[str], installing: bool = False) -> int:
    def emit(message: dict) -> None:
        print(json.dumps(message), flush=True)

    if not installing and len(argv) != 1:
        print("usage: simplestax --engine planetary JOB.json", file=sys.stderr)
        return 2
    try:
        if installing:
            emit({"result": install(emit)})
        else:
            emit({"result": run(StackJob.from_json(Path(argv[0]).read_text()), emit)})
    except EngineError as error:
        emit({"error": str(error)})
        return 1
    except Exception as error:  # report anything else instead of dying silently
        traceback.print_exc()
        emit({"error": f"{type(error).__name__}: {error}"})
        return 1
    return 0
