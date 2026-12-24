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

from simplestax.cfa import CfaFrame, UnsupportedSensor, demosaic, read_cfa, tiled
from simplestax.engines.deepsky import Reader, build_masters, calibrate
from simplestax.frames import RAW_SUFFIXES, FrameInfo, read_info
from simplestax.output import write_fits, write_png, write_tiff16
from simplestax.stacking import FrameGroup, StackJob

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


def _raw_saturation(frame: CfaFrame) -> np.ndarray:
    """(H, W) pre-calibration sensor saturation [0..1], dilated 3×3 to cover Bayer neighbours."""
    black = tiled(frame.black, frame.shape)
    headroom = max(frame.white - float(frame.black.mean()), 1.0)
    raw_sat = np.clip((frame.data - black) / headroom, 0.0, 1.0).astype(np.float32)
    return ndimage.maximum_filter(raw_sat, size=3)


def _shift_frame(
    rgb: np.ndarray, sat: np.ndarray, dy: float, dx: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    shifted_rgb = np.stack(
        [ndimage.shift(rgb[c], (dy, dx), order=1, mode="constant", cval=0.0) for c in range(3)]
    ).astype(np.float32)
    shifted_sat = ndimage.shift(sat, (dy, dx), order=1, mode="constant", cval=1.0).astype(
        np.float32
    )
    mask = ndimage.shift(
        np.ones(rgb.shape[1:], np.float32), (dy, dx), order=0, mode="constant", cval=0.0
    )
    return shifted_rgb, shifted_sat, mask


def _relative_scale(info: FrameInfo, ref_info: FrameInfo) -> float | None:
    if info.exposure_s is None or ref_info.exposure_s is None:
        return None
    iso_ratio = (info.iso / ref_info.iso) if (info.iso and ref_info.iso) else 1.0
    return float((info.exposure_s / ref_info.exposure_s) * iso_ratio)


def _estimate_scale_from_pixels(
    ref: np.ndarray,
    mov: np.ndarray,
    ref_sat: np.ndarray,
    mov_sat: np.ndarray,
    mask: np.ndarray,
) -> float:
    ref_l = ref.mean(axis=0)
    mov_l = mov.mean(axis=0)
    good = (
        (mask > 0.5) & (ref_l > 0.01) & (mov_l > 0.01) & (ref_sat < CLIP_LOW) & (mov_sat < CLIP_LOW)
    )
    if int(good.sum()) < 100:
        return 1.0
    ratio = float(np.median(mov_l[good] / ref_l[good]))
    return ratio if ratio > 0 else 1.0


def _accumulate(
    num: np.ndarray,
    den: np.ndarray,
    rgb: np.ndarray,
    sat: np.ndarray,
    scale: float,
    mask: np.ndarray | float = 1.0,
) -> None:
    unsat = np.clip((CLIP_HIGH - sat) / (CLIP_HIGH - CLIP_LOW), 0.0, 1.0)
    weight = (unsat * mask * (scale**2)).astype(np.float64)
    num += (rgb.astype(np.float64) / scale) * weight[None]
    den += weight


def merge_hdr(
    frames: list[np.ndarray],
    scales: list[float],
    masks: list[np.ndarray] | None = None,
    saturations: list[np.ndarray] | None = None,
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
        sat = saturations[i] if saturations is not None else np.max(rgb, axis=0)
        valid = masks[i] if masks is not None else 1.0
        _accumulate(num, den, rgb, sat, scale, valid)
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


def _decode_frame(path: Path, masters, reader: Reader) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    frame = reader(path)
    sat = _raw_saturation(frame)
    headroom = max(frame.white - float(frame.black.mean()), 1.0)
    rgb = np.clip(demosaic(calibrate(frame, masters), frame.pattern) / headroom, 0.0, None)
    return rgb.astype(np.float32), sat, frame.colour


def run(
    job: StackJob,
    emit: Emit,
    reader: Reader = read_cfa,
    info_reader: InfoReader = read_info,
) -> dict:
    out = Path(job.output)
    out.mkdir(parents=True, exist_ok=True)
    candidates: list[tuple[FrameGroup, Path, FrameInfo]] = []
    skipped: list[list[str]] = []
    for group in job.groups:
        for p_str in group.lights:
            path = Path(p_str)
            if path.suffix.lower() not in RAW_SUFFIXES:
                skipped.append([path.name, "Moon HDR needs RAW stills, not video"])
                continue
            candidates.append((group, path, info_reader(path)))
    total_lights = len(candidates)
    if total_lights < 2:
        raise EngineError("Moon HDR needs at least two RAW frames shot at different exposures.")

    def progress(fraction: float, message: str) -> None:
        emit({"progress": round(float(np.clip(fraction, 0.0, 1.0)), 4), "message": message})

    # Sort by EXIF exposure when available so the middle exposure is chosen as the reference.
    if all(info.exposure_s is not None for _, _, info in candidates):
        candidates.sort(key=lambda item: float(item[2].exposure_s or 0.0))

    masters_by_group: dict[int, object] = {}

    def group_masters(group: FrameGroup, frac: float):
        key = id(group)
        if key not in masters_by_group:
            masters_by_group[key] = build_masters(
                group, reader, out, lambda msg, f=frac: progress(f, msg)
            )
        return masters_by_group[key]

    # Decode the middle-exposure reference first so every other frame streams through O(1) RAM.
    ref_order = [len(candidates) // 2] + [
        i for i in range(len(candidates)) if i != len(candidates) // 2
    ]
    ref_idx: int | None = None
    ref_rgb: np.ndarray | None = None
    ref_sat: np.ndarray | None = None
    ref_colour: np.ndarray | None = None
    for idx in ref_order:
        group, path, _info = candidates[idx]
        progress(0.05, f"calibrating reference {path.name}")
        try:
            ref_rgb, ref_sat, ref_colour = _decode_frame(path, group_masters(group, 0.05), reader)
            ref_idx = idx
            break
        except (UnsupportedSensor, OSError, ValueError) as error:
            skipped.append([path.name, str(error)])

    if ref_idx is None or ref_rgb is None or ref_sat is None or ref_colour is None:
        raise EngineError("Moon HDR needs at least two readable RAW frames of the same size.")

    _ref_group, ref_path, ref_info = candidates[ref_idx]
    num = np.zeros(ref_rgb.shape, np.float64)
    den = np.zeros(ref_rgb.shape[1:], np.float64)
    _accumulate(num, den, ref_rgb, ref_sat, 1.0)
    shortest_scale = 1.0
    fallback = ref_rgb.copy()
    scales = [1.0]
    stacked = 1

    # Stream each remaining frame one at a time: calibrate, align, accumulate, then release.
    others = [i for i in range(len(candidates)) if i != ref_idx]
    for step_idx, idx in enumerate(others):
        group, path, info = candidates[idx]
        frac = 0.1 + 0.75 * step_idx / max(len(others), 1)
        progress(frac, f"aligning {path.name} to {ref_path.name}")
        try:
            rgb, sat, _colour = _decode_frame(path, group_masters(group, frac), reader)
            if rgb.shape != ref_rgb.shape:
                raise ValueError(f"it is {rgb.shape[1:]}, the reference is {ref_rgb.shape[1:]}")
        except (UnsupportedSensor, OSError, ValueError) as error:
            skipped.append([path.name, str(error)])
            continue

        dy, dx = estimate_shift(ref_rgb, rgb)
        shifted_rgb, shifted_sat, mask = _shift_frame(rgb, sat, dy, dx)
        scale = _relative_scale(info, ref_info)
        if scale is None:
            scale = _estimate_scale_from_pixels(ref_rgb, shifted_rgb, ref_sat, shifted_sat, mask)
        _accumulate(num, den, shifted_rgb, shifted_sat, scale, mask)
        if scale < shortest_scale:
            shortest_scale = scale
            fallback = (shifted_rgb / max(scale, 1e-6)).astype(np.float32)
        scales.append(scale)
        stacked += 1

    if stacked < 2:
        raise EngineError("Moon HDR needs at least two readable RAW frames of the same size.")

    # Finalise HDR, apply reference camera colour matrix, normalise to [0, 1], save.
    progress(0.88, "merging HDR exposures")
    hdr = np.where(den[None] > 1e-12, num / np.maximum(den[None], 1e-12), fallback)
    hdr = np.einsum("ij,jhw->ihw", ref_colour, np.clip(hdr, 0.0, None).astype(np.float32))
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
        "stacked": stacked,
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
