from pathlib import Path

import numpy as np
import pytest

from simplestax.cfa import CfaFrame
from simplestax.engines import lunar_hdr
from simplestax.finish import auto_settings, finish, measure
from simplestax.frames import FrameInfo
from simplestax.output import read_fits
from simplestax.stacking import FrameGroup, StackJob
from simplestax.subjects import Engine, subject

PATTERN = np.array([[0, 1], [1, 2]], np.int8)  # RGGB


def _moon_scene(h: int = 200, w: int = 240, dy: float = 0.0, dx: float = 0.0) -> np.ndarray:
    """True linear radiance (0..1): bright sunlit crescent + dim earthshine disc."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    cy, cx = h / 2 + dy, w / 2 + dx
    r = np.hypot(yy - cy, xx - cx)
    disc = r < 45
    crescent = disc & (xx > cx + 5)
    craters = 0.85 + 0.15 * np.sin((xx - cx) / 3.5) * np.cos((yy - cy) / 3.5)
    img = np.zeros((h, w), np.float32)
    img[disc] = 0.04 * craters[disc]  # faint earthshine
    img[crescent] = 0.95 * craters[crescent]  # blazing sunlit limb
    return img


def _bracket_raw(exposure_s: float, dy: float = 0.0, dx: float = 0.0) -> CfaFrame:
    """Simulate a 14-bit CFA RAW at `exposure_s` (reference = 1/250 s = 0.004 s)."""
    scale = exposure_s / 0.004
    scene = _moon_scene(dy=dy, dx=dx)
    # 1.0 radiance at reference exposure maps to 45% headroom, so +2 EV clips the crescent.
    headroom = 16383.0 - 512.0
    dn = np.clip(512.0 + scene * scale * 0.45 * headroom, 0.0, 16383.0)
    return CfaFrame(
        dn.astype(np.float32),
        PATTERN,
        np.full((2, 2), 512.0, np.float32),
        16383.0,
        np.ones(3, np.float32),
    )


def test_estimate_shift_recovers_subpixel_drift_across_exposures():
    ref = np.repeat(_moon_scene()[None], 3, axis=0)
    mov = np.clip(np.repeat(_moon_scene(dy=11.4, dx=-7.6)[None], 3, axis=0) * 4.0, 0.0, 1.0)
    dy, dx = lunar_hdr.estimate_shift(ref, mov)
    assert abs(dy - (-11.4)) < 0.35 and abs(dx - 7.6) < 0.35


def test_run_merges_three_frame_bracket_preserving_highlights_and_earthshine(tmp_path):
    exposures = {
        "short.ARW": (0.001, -4.0, 3.0),  # -2 EV
        "mid.ARW": (0.004, 0.0, 0.0),  # 0 EV (reference)
        "long.ARW": (0.016, 5.0, -4.0),  # +2 EV (clips sunlit crescent, reveals earthshine)
    }
    frames = {name: _bracket_raw(exp, dy, dx) for name, (exp, dy, dx) in exposures.items()}
    infos = {name: FrameInfo(exposure_s=exp, iso=100) for name, (exp, _, _) in exposures.items()}
    lights = []
    for name in exposures:
        p = tmp_path / name
        p.write_bytes(b"raw")
        lights.append(str(p))

    job = StackJob([FrameGroup("2026-12-24", lights)], str(tmp_path / "out"), subject="moon")
    messages: list[dict] = []
    result = lunar_hdr.run(
        job,
        messages.append,
        reader=lambda p: frames[p.name],
        info_reader=lambda p: infos[p.name],
    )
    assert result["engine"] == "lunar_hdr"
    assert result["stacked"] == 3
    assert result["ev_span"] == 4.0
    for key in ("fits", "tiff", "preview"):
        assert Path(result[key]).exists()

    hdr = read_fits(Path(result["fits"]))
    # Sunlit crescent (right of centre) is bright and unclipped; earthshine (left) stays ~4% of it.
    sunlit = float(hdr[:, 100, 145].mean())
    earthshine = float(hdr[:, 100, 95].mean())
    sky = float(hdr[:, 10, 10].mean())
    assert sunlit > 0.7 and sky < 0.005
    ratio = earthshine / sunlit
    assert 0.025 < ratio < 0.065

    progress = [m["progress"] for m in messages]
    assert progress == sorted(progress) and progress[-1] == 1.0


def test_lunar_hdr_subject_and_finish_preset(qapp, preferences):
    from simplestax.ui.main_window import MainWindow

    s = subject("lunar_hdr")
    assert s.engine is Engine.LUNAR_HDR and s.lights == (3, 9)

    window = MainWindow(preferences)
    window.subject_box.setCurrentIndex(window.subject_box.findData("lunar_hdr"))
    assert "±1 to ±2 EV" in window.plan_page.result.text()
    assert not window.stack_page.install_button.isVisible()

    rgb = np.repeat(_moon_scene()[None], 3, axis=0)
    m = measure(rgb)
    settings = auto_settings(rgb, m, "lunar_hdr")
    assert settings.colour_balance == 1.0 and settings.sharpen > 0 and settings.scnr == 0.0
    out = finish(rgb, settings, m)
    assert float(out[:, 100, 95].mean()) > float(out[:, 10, 10].mean())
    assert (
        float(out[:, 100, 95].mean()) < 0.25
    )  # earthshine isn't blown out to white by sky stretch


def test_run_handles_camera_wb_missing_exif_and_video_skip(tmp_path):
    wb = np.array([2.2, 1.0, 1.6], np.float32)
    headroom = 16383.0 - 512.0

    def wb_raw(exposure_s: float) -> CfaFrame:
        scale = exposure_s / 0.004
        scene = _moon_scene()
        # Neutral grey Moon divides by wb on the sensor, so calibrate() restores R=G=B.
        site_gain = np.tile(1.0 / wb[PATTERN], (scene.shape[0] // 2, scene.shape[1] // 2))
        dn = np.clip(512.0 + scene * site_gain * scale * 0.45 * headroom, 0.0, 16383.0)
        return CfaFrame(
            dn.astype(np.float32), PATTERN, np.full((2, 2), 512.0, np.float32), 16383.0, wb
        )

    frames = {"a.ARW": wb_raw(0.002), "b.ARW": wb_raw(0.008)}
    lights = []
    for name in ("a.ARW", "b.ARW", "clip.mp4"):
        p = tmp_path / name
        p.write_bytes(b"data")
        lights.append(str(p))

    job = StackJob([FrameGroup("2026-12-24", lights)], str(tmp_path / "out"), subject="moon")
    result = lunar_hdr.run(
        job,
        lambda _m: None,
        reader=lambda p: frames[p.name],
        info_reader=lambda _p: FrameInfo(),  # missing EXIF -> pixel-ratio fallback
    )
    assert result["stacked"] == 2
    assert any(name == "clip.mp4" for name, _ in result["skipped"])
    hdr = read_fits(Path(result["fits"]))
    # Sunlit crescent stays neutral white (R ≈ G ≈ B), not colour-cast by wb[R]=2.2.
    pixel = hdr[:, 100, 145]
    assert np.allclose(pixel, pixel.mean(), rtol=0.05)


def test_run_requires_at_least_two_raws(tmp_path):
    p = tmp_path / "only.ARW"
    p.write_bytes(b"raw")
    job = StackJob([FrameGroup("2026-12-24", [str(p)])], str(tmp_path / "out"), subject="moon")
    with pytest.raises(lunar_hdr.EngineError, match="at least two RAW"):
        lunar_hdr.run(job, lambda _m: None)


def test_flat_correction_does_not_hide_sensor_clipping(tmp_path):
    # A bright-centre flat (>1.0 at the Moon, <1.0 at the corners) divides the Moon down after
    # calibration; pre-flat saturation detection must still reject the clipped long exposure.
    h, w = 200, 240
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    flat_profile = np.clip(1.6 - 0.9 * (np.hypot(yy - h / 2, xx - w / 2) / 140.0) ** 2, 0.5, 1.6)
    flat_dn = 512.0 + flat_profile * 5000.0
    flat_frame = CfaFrame(
        flat_dn.astype(np.float32),
        PATTERN,
        np.full((2, 2), 512.0, np.float32),
        16383.0,
        np.ones(3, np.float32),
    )
    frames = {
        "short.ARW": _bracket_raw(0.001),
        "long.ARW": _bracket_raw(0.016),  # clips sunlit crescent at 16383 DN before flat division
        "flat.ARW": flat_frame,
    }
    infos = {
        "short.ARW": FrameInfo(exposure_s=0.001, iso=100),
        "long.ARW": FrameInfo(exposure_s=0.016, iso=100),
    }
    for name in frames:
        (tmp_path / name).write_bytes(b"raw")
    group = FrameGroup(
        "2026-12-24",
        [str(tmp_path / "short.ARW"), str(tmp_path / "long.ARW")],
        flats=[str(tmp_path / "flat.ARW")],
    )
    job = StackJob([group], str(tmp_path / "out"), subject="moon")
    result = lunar_hdr.run(
        job,
        lambda _m: None,
        reader=lambda p: frames[p.name],
        info_reader=lambda p: infos[p.name],
    )
    hdr = read_fits(Path(result["fits"]))
    # Sunlit crescent keeps its true ~24:1 ratio over earthshine (not compressed by clipped long).
    sunlit = float(hdr[:, 100, 145].mean())
    earthshine = float(hdr[:, 100, 95].mean())
    assert 0.025 < earthshine / sunlit < 0.065


def test_missing_exif_scale_uses_unsaturated_earthshine(tmp_path):
    # Long exposure clips the sunlit crescent completely; missing-EXIF scale must still recover
    # the 4× ratio from unsaturated earthshine rather than underestimating from clipped pixels.
    frames = {"mid.ARW": _bracket_raw(0.004), "long.ARW": _bracket_raw(0.016)}
    lights = []
    for name in frames:
        p = tmp_path / name
        p.write_bytes(b"raw")
        lights.append(str(p))
    job = StackJob([FrameGroup("2026-12-24", lights)], str(tmp_path / "out"), subject="moon")
    result = lunar_hdr.run(
        job,
        lambda _m: None,
        reader=lambda p: frames[p.name],
        info_reader=lambda _p: FrameInfo(),
    )
    assert result["ev_span"] == pytest.approx(2.0, abs=0.2)
    hdr = read_fits(Path(result["fits"]))
    sunlit = float(hdr[:, 100, 145].mean())
    earthshine = float(hdr[:, 100, 95].mean())
    assert 0.025 < earthshine / sunlit < 0.065
