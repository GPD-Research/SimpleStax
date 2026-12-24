"""
Lunar HDR engine: align exposure-bracketed RAW frames on the Moon, scale each frame by its EXIF
exposure, and merge unsaturated pixels into a single 32-bit linear HDR stack for Finish.

Runs as its own process (`simplestax --engine lunar_hdr job.json`) and reports JSON progress lines
on stdout, the same protocol as `deepsky` and `planetary`.
"""

from __future__ import annotations

import json
import sys
import traceback
from collections.abc import Callable
from pathlib import Path

import numpy as np
from scipy import ndimage

from simplestax.cfa import UnsupportedSensor, demosaic, read_cfa
from simplestax.engines.deepsky import Reader, build_masters, calibrate
from simplestax.frames import RAW_SUFFIXES, FrameInfo, read_info
from simplestax.output import write_fits, write_png, write_tiff16
from simplestax.stacking import StackJob

Emit = Callable[[dict], None]
InfoReader = Callable[[Path], FrameInfo]

PREVIEW_WIDTH = 1600
CLIP_LOW = 0.80  # start rolling off highlight weight before sensor saturation
CLIP_HIGH = 0.92  # zero weight above this fraction of sensor headroom
FINE_PATCH = 512  # full-resolution patch side for sub-pixel phase correlation


class EngineError(RuntimeError):
    pass


def _phase_shift(ref: np.ndarray, mov: np.ndarray) -> tuple[float, float]:
    """Sub-pixel shift (dy, dx) that moves `mov` onto `ref` via FFT phase correlation."""
    fa = np.fft.rfft2(ref - float(ref.mean()))
    fb = np.fft.rfft2(mov - float(mov.mean()))
    cross = fa * np.conj(fb)
    corr = np.fft.irfft2(cross / np.maximum(np.abs(cross), 1e-12), s=ref.shape)
    py, px = np.unravel_index(int(np.argmax(corr)), corr.shape)
    h, w = corr.shape

    def refine(idx: int, size: int, prev_v: float, curr_v: float, next_v: float) -> float:
        denom = prev_v - 2.0 * curr_v + next_v
        delta = 0.5 * (prev_v - next_v) / denom if abs(denom) > 1e-12 else 0.0
        pos = idx + float(np.clip(delta, -0.5, 0.5))
        return pos - size if pos > size / 2 else pos

    dy = refine(
        py, h, float(corr[(py - 1) % h, px]), float(corr[py, px]), float(corr[(py + 1) % h, px])
    )
    dx = refine(
        px, w, float(corr[py, (px - 1) % w]), float(corr[py, px]), float(corr[py, (px + 1) % w])
    )
    return dy, dx


def _log_luma(rgb: np.ndarray) -> np.ndarray:
    return np.log1p(np.clip(rgb.mean(axis=0), 0.0, None) * 50.0).astype(np.float32)


def estimate_shift(ref: np.ndarray, mov: np.ndarray) -> tuple[float, float]:
    """Sub-pixel shift (dy, dx) that aligns `mov` onto `ref`, invariant to exposure scaling."""
    _, h, w = ref.shape
    step = max(1, max(h, w) // 1024)
    ref_small = _log_luma(ref[:, ::step, ::step])
    mov_small = _log_luma(mov[:, ::step, ::step])
    dy, dx = _phase_shift(ref_small, mov_small)
    if step == 1:
        return dy, dx

    cy0, cx0 = int(round(dy * step)), int(round(dx * step))
    # Refine at full resolution on a patch centred on the brightest region of `ref`.
    py, px = np.unravel_index(int(np.argmax(ndimage.uniform_filter(ref_small, 9))), ref_small.shape)
    cy, cx = int(py * step), int(px * step)
    ph, pw = min(FINE_PATCH, h), min(FINE_PATCH, w)
    top = int(np.clip(cy - ph // 2, 0, h - ph))
    left = int(np.clip(cx - pw // 2, 0, w - pw))
    # Keep the corresponding patch in `mov` strictly inside the frame.
    m_top = int(np.clip(top - cy0, 0, h - ph))
    m_left = int(np.clip(left - cx0, 0, w - pw))
    actual_dy, actual_dx = top - m_top, left - m_left
    ref_patch = _log_luma(ref[:, top : top + ph, left : left + pw])
    mov_patch = _log_luma(mov[:, m_top : m_top + ph, m_left : m_left + pw])
    ry, rx = _phase_shift(ref_patch, mov_patch)
    return actual_dy + ry, actual_dx + rx


def _shift_rgb(rgb: np.ndarray, dy: float, dx: float) -> tuple[np.ndarray, np.ndarray]:
    shifted = np.stack(
        [ndimage.shift(rgb[c], (dy, dx), order=1, mode="constant", cval=0.0) for c in range(3)]
    ).astype(np.float32)
    mask = ndimage.shift(
        np.ones(rgb.shape[1:], np.float32), (dy, dx), order=0, mode="constant", cval=0.0
    )
    return shifted, mask


def _relative_scale(info: FrameInfo, ref_info: FrameInfo) -> float | None:
    if info.exposure_s is None or ref_info.exposure_s is None:
        return None
    iso_ratio = (info.iso / ref_info.iso) if (info.iso and ref_info.iso) else 1.0
    return float((info.exposure_s / ref_info.exposure_s) * iso_ratio)


def _estimate_scale_from_pixels(ref: np.ndarray, mov: np.ndarray, mask: np.ndarray) -> float:
    ref_l = ref.mean(axis=0)
    mov_l = mov.mean(axis=0)
    good = (mask > 0.5) & (ref_l > 0.05) & (ref_l < 0.7) & (mov_l > 0.05) & (mov_l < 0.7)
    if int(good.sum()) < 100:
        return 1.0
    ratio = float(np.median(mov_l[good] / ref_l[good]))
    return ratio if ratio > 0 else 1.0


def merge_hdr(
    frames: list[np.ndarray],
    scales: list[float],
    masks: list[np.ndarray] | None = None,
    ceilings: list[np.ndarray] | None = None,
) -> np.ndarray:
    """Merge aligned linear RGB frames with relative exposures `scales` into linear HDR."""
    if not frames:
        raise ValueError("need at least one frame to merge")
    shape = frames[0].shape
    num = np.zeros(shape, np.float64)
    den = np.zeros(shape[1:], np.float64)
    shortest_idx = int(np.argmin(scales))
    fallback = frames[shortest_idx].astype(np.float64) / max(scales[shortest_idx], 1e-6)
    for i, (rgb, scale) in enumerate(zip(frames, scales, strict=True)):
        ceiling = ceilings[i][:, None, None] if ceilings is not None else 1.0
        peak = np.max(rgb / np.maximum(ceiling, 1e-6), axis=0)
        unsat = np.clip((CLIP_HIGH - peak) / (CLIP_HIGH - CLIP_LOW), 0.0, 1.0)
        valid = masks[i] if masks is not None else 1.0
        weight = (unsat * valid * (scale**2)).astype(np.float64)
        num += (rgb.astype(np.float64) / scale) * weight[None]
        den += weight
    hdr = np.where(den[None] > 1e-12, num / np.maximum(den[None], 1e-12), fallback)
    return np.clip(hdr, 0.0, None).astype(np.float32)


def save(out: Path, rgb: np.ndarray, subject: str) -> dict:
    fits, tiff, preview = out / "stack.fits", out / "stack.tif", out / "stack_preview.png"
    write_fits(
        fits, rgb, {"OBJECT": subject or "unknown", "CREATOR": "SimpleStax lunar HDR engine"}
    )
    write_tiff16(tiff, rgb, 1.0)
    step = max(1, -(-rgb.shape[2] // PREVIEW_WIDTH))
    small = rgb[:, ::step, ::step]
    # Gentle log tone map for the Stack page preview so both earthshine and sunlit craters show.
    toned = np.log1p(np.clip(small, 0.0, 1.0) * 15.0) / np.log1p(15.0)
    write_png(preview, np.clip(toned, 0.0, 1.0))
    return {"fits": str(fits), "tiff": str(tiff), "preview": str(preview)}


def run(
    job: StackJob,
    emit: Emit,
    reader: Reader = read_cfa,
    info_reader: InfoReader = read_info,
) -> dict:
    out = Path(job.output)
    out.mkdir(parents=True, exist_ok=True)
    raw_items: list[tuple[object, Path]] = []
    skipped: list[list[str]] = []
    for group in job.groups:
        lights = [Path(p) for p in group.lights]
        raws = [p for p in lights if p.suffix.lower() in RAW_SUFFIXES]
        for other in lights:
            if other not in raws:
                skipped.append([other.name, "Moon HDR needs RAW stills, not video"])
        if raws:
            raw_items.append((group, raws))
    total_lights = sum(len(raws) for _, raws in raw_items)
    if total_lights < 2:
        raise EngineError("Moon HDR needs at least two RAW frames shot at different exposures.")

    def progress(fraction: float, message: str) -> None:
        emit({"progress": round(float(np.clip(fraction, 0.0, 1.0)), 4), "message": message})

    # Step 1: calibrate and demosaic each RAW frame on the CFA grid.
    decoded: list[tuple[Path, np.ndarray, FrameInfo, np.ndarray, np.ndarray]] = []
    done = 0
    shape: tuple[int, int, int] | None = None
    for group, raws in raw_items:
        masters = build_masters(
            group, reader, out, lambda msg, d=done: progress(d / max(total_lights, 1) * 0.4, msg)
        )
        for path in raws:
            progress(0.4 * done / total_lights, f"calibrating {path.name}")
            done += 1
            try:
                frame = reader(path)
                headroom = max(frame.white - float(frame.black.mean()), 1.0)
                rgb = np.clip(
                    demosaic(calibrate(frame, masters), frame.pattern) / headroom, 0.0, None
                )
                if shape is None:
                    shape = rgb.shape
                elif rgb.shape != shape:
                    raise ValueError(f"it is {rgb.shape[1:]}, the first frame is {shape[1:]}")
                info = info_reader(path)
                decoded.append(
                    (path, rgb.astype(np.float32), info, frame.colour, frame.wb.astype(np.float32))
                )
            except (UnsupportedSensor, OSError, ValueError) as error:
                skipped.append([path.name, str(error)])

    if len(decoded) < 2:
        raise EngineError("Moon HDR needs at least two readable RAW frames of the same size.")

    # Pick the middle exposure as reference so it overlaps cleanly with both ends of the bracket.
    decoded.sort(
        key=lambda item: (
            item[2].exposure_s if item[2].exposure_s is not None else float(item[1].mean())
        )
    )
    ref_idx = len(decoded) // 2
    ref_path, ref_rgb, ref_info, ref_colour, _ref_wb = decoded[ref_idx]

    # Step 2: align every frame onto the reference and resolve its relative exposure scale.
    aligned: list[np.ndarray] = []
    masks: list[np.ndarray] = []
    scales: list[float] = []
    ceilings: list[np.ndarray] = []
    for i, (path, rgb, info, _colour, wb) in enumerate(decoded):
        progress(0.4 + 0.4 * i / len(decoded), f"aligning {path.name} to {ref_path.name}")
        if i == ref_idx:
            shifted, mask = rgb, np.ones(rgb.shape[1:], np.float32)
            scale = 1.0
        else:
            dy, dx = estimate_shift(ref_rgb, rgb)
            shifted, mask = _shift_rgb(rgb, dy, dx)
            scale = _relative_scale(info, ref_info)
            if scale is None:
                scale = _estimate_scale_from_pixels(ref_rgb, shifted, mask)
        aligned.append(shifted)
        masks.append(mask)
        scales.append(scale)
        ceilings.append(wb)

    # Step 3: HDR merge, camera-to-sRGB colour matrix, normalise to [0, 1], save.
    progress(0.85, "merging HDR exposures")
    hdr = merge_hdr(aligned, scales, masks, ceilings)
    hdr = np.einsum("ij,jhw->ihw", ref_colour, hdr, dtype=np.float32)
    np.clip(hdr, 0.0, None, out=hdr)
    peak = float(hdr.max())
    if peak > 0:
        hdr /= peak

    progress(0.95, "saving HDR stack")
    ev_span = float(np.log2(max(scales) / max(min(scales), 1e-6)))
    files = save(out, hdr, job.subject)
    progress(1.0, "done")
    return {
        **files,
        "engine": "lunar_hdr",
        "stacked": len(aligned),
        "ev_span": round(ev_span, 1),
        "skipped": skipped,
    }


def main(argv: list[str]) -> int:
    def emit(message: dict) -> None:
        print(json.dumps(message), flush=True)

    if len(argv) != 1:
        print("usage: simplestax --engine lunar_hdr JOB.json", file=sys.stderr)
        return 2
    try:
        emit({"result": run(StackJob.from_json(Path(argv[0]).read_text()), emit)})
    except EngineError as error:
        emit({"error": str(error)})
        return 1
    except Exception as error:
        traceback.print_exc()
        emit({"error": f"{type(error).__name__}: {error}"})
        return 1
    return 0
