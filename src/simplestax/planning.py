"""Exposure and frame-count estimates for planning a shoot."""

from __future__ import annotations

import math
from dataclasses import dataclass

from simplestax.subjects import Engine, Subject


def pixel_pitch_um(sensor_width_mm: float, image_width_px: int) -> float:
    return sensor_width_mm * 1000.0 / image_width_px


MOON_DIAMETER_DEG = 0.52  # mean apparent size; 0.49–0.56 between apogee and perigee


def moon_pixels(focal_mm: float, pitch_um: float) -> float:
    """How many pixels across the Moon is at [focal_mm] on a sensor with [pitch_um] pixels."""
    return focal_mm * 1000.0 * math.tan(math.radians(MOON_DIAMETER_DEG)) / pitch_um


def crop_factor(sensor_width_mm: float, sensor_height_mm: float) -> float:
    return math.hypot(36.0, 24.0) / math.hypot(sensor_width_mm, sensor_height_mm)


def rule_500(focal_mm: float, crop: float = 1.0) -> float:
    """Longest untracked exposure in seconds by the old 500 rule. Too generous on modern sensors."""
    return 500.0 / (focal_mm * crop)


def npf_exposure(
    focal_mm: float, f_number: float, pixel_pitch: float, declination_deg: float = 0.0
) -> float:
    """
    Longest untracked exposure in seconds before stars visibly trail, by the simplified NPF rule
    (Michaud): (35·N + 30·p) / f. Stars near a celestial pole move slower, so the limit is
    divided by cos(declination).
    """
    limit = (35.0 * f_number + 30.0 * pixel_pitch) / focal_mm
    cos_dec = math.cos(math.radians(min(abs(declination_deg), 89.0)))
    return limit / cos_dec


# Standard 1/3-stop shutter speeds from 1/4 s to 30 s, as cameras label them.
SHUTTER_STEPS_S = (
    0.25, 0.3, 0.4, 0.5, 0.6, 0.8, 1.0, 1.3, 1.6, 2.0, 2.5, 3.2,
    4.0, 5.0, 6.0, 8.0, 10.0, 13.0, 15.0, 20.0, 25.0, 30.0,
)  # fmt: skip


def shutter_at_most(limit_s: float) -> float:
    """The longest standard shutter speed not over [limit_s] (the shortest listed if none)."""
    fitting = [step for step in SHUTTER_STEPS_S if step <= limit_s + 1e-9]
    return fitting[-1] if fitting else SHUTTER_STEPS_S[0]


def shutter_label(seconds: float) -> str:
    return f"1/{round(1 / seconds)}" if seconds < 0.3 else f"{seconds:g}\u2033"


def master_noise_factor(lights: int, masters: int) -> float:
    """
    How much a master calibration frame raises the stacked noise. The master's own noise is
    subtracted from every light alike, so stacking does not average it away: the result has
    variance σ²/N + σ²/M, i.e. √(1 + N/M) times the ideal. Dithering between lights spreads this
    out and makes the penalty smaller than shown.
    """
    if masters <= 0:
        return 1.0
    return math.sqrt(1.0 + lights / masters)


@dataclass(frozen=True)
class CalibrationPlan:
    lights: int
    darks: int
    flats: int
    bias: int

    @property
    def total(self) -> int:
        return self.lights + self.darks + self.flats + self.bias


# Diminishing returns: beyond ~50 darks/flats or ~100 bias, extra frames cost shooting time for
# negligible reduction in √(1 + N/M) master noise. Below ~8–12 frames, median rejection is noisy.
DARK_RANGE = (8, 50)
FLAT_RANGE = (8, 50)
BIAS_RANGE = (12, 100)
PLANETARY_FLATS = 30


def _clamp(value: int, bounds: tuple[int, int]) -> int:
    return max(bounds[0], min(bounds[1], value))


def recommend_calibration(
    subject: Subject, lights: int, *, advanced: bool = False
) -> CalibrationPlan:
    """Calibration frames to pair with [lights] light frames of [subject]."""
    if lights < 1:
        raise ValueError("lights must be at least 1")
    if subject.engine in (Engine.PLANETARY, Engine.LUNAR_HDR):
        # Fast lunar/planetary exposures have negligible dark current; lights-only is the default.
        # In Advanced mode, flats help remove dust shadows on full-frame stills or SER clips.
        flats = 0
        if advanced and subject.flats:
            flats = _clamp(lights, (10, PLANETARY_FLATS))
        return CalibrationPlan(lights, darks=0, flats=flats, bias=0)
    return CalibrationPlan(
        lights,
        darks=_clamp(lights, DARK_RANGE) if subject.darks else 0,
        flats=_clamp(lights, FLAT_RANGE) if subject.flats else 0,
        bias=_clamp(round(lights * 1.5), BIAS_RANGE) if subject.bias else 0,
    )


def calibration_recommendation_note(subject: Subject, lights: int) -> str:
    """Short, lights-count-aware guidance shown even in the simplified workflow."""
    n = max(lights, 1)
    if subject.engine is Engine.PLANETARY:
        return (
            "Recommended: lights-only is all you need for lunar/planetary video or short bursts "
            "(fast shutters have negligible dark current, and cropped video doesn't use flats). "
            "Turn on Advanced only if you want to stack RAW bursts or apply flats for dust spots."
        )
    if subject.engine is Engine.LUNAR_HDR:
        return (
            "Recommended: lights-only is plenty for exposure-bracketed Moon HDR (fast shutters "
            "need no darks or bias). Turn on Advanced if you see dust spots and want to add "
            f"~{_clamp(n, (8, 20))} flats."
        )
    plan = recommend_calibration(subject, n, advanced=True)
    penalty = (master_noise_factor(n, plan.darks) - 1.0) * 100.0 if plan.darks else 0.0
    parts = [f"With {n} light(s)"]
    recs = []
    if plan.darks:
        recs.append(f"~{plan.darks} darks")
    if plan.flats:
        recs.append(f"~{plan.flats} flats")
    if plan.bias:
        recs.append(f"~{plan.bias} bias")
    return (
        f"Recommended ({', '.join(parts)}): {', '.join(recs)} capture most of the noise and "
        f"vignetting benefit (~{penalty:.0f}% master-noise overhead; diminishing returns past "
        "that). Lights-only still works for a quick test."
    )
