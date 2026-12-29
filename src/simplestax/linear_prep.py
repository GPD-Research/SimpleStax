"""Optional astro-specific pre-processing for linear stacks and post-processing checklists.

The five linear pre-processing steps prepare a raw linear stack (`stack.fits`) for a full external
editor (Darktable, GIMP, Siril, PixInsight) without turning SimpleStax into a full image editor.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, fields

import numpy as np

from simplestax.finish import LUMA, Measurements, measure, white_level


@dataclass(frozen=True)
class ChecklistStep:
    key: str
    title: str
    summary: str
    detail: str


@dataclass
class LinearPrepSettings:
    border_crop: float = 0.0  # % trimmed from each edge (0..15)
    background_neutralize: float = 1.0  # 0..1 align per-channel sky medians linearly
    colour_balance: float = 1.0  # 0..1 apply star-based white balance gains
    scnr: float = 0.0  # 0..1 green-cast removal
    asinh_stretch: float = 0.0  # 0 = pure linear; >0 = gentle colour-preserving asinh pre-stretch

    def to_dict(self) -> dict[str, float]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> LinearPrepSettings:
        names = {f.name for f in fields(cls)}
        return cls(**{k: float(v) for k, v in data.items() if k in names})


LINEAR_PREP_STEPS: tuple[ChecklistStep, ...] = (
    ChecklistStep(
        key="border_crop",
        title="1. Stack-edge crop",
        summary="Trim low-SNR drift borders before setting levels.",
        detail=(
            "Untracked or dithered frames shift slightly from shot to shot, leaving thin "
            "stair-step edges with fewer stacked frames and higher noise. Increase the crop "
            "percentage just enough to cut off any dark or noisy border band so your editor's "
            "histogram and auto-exposure tools measure only clean, fully overlapped sky."
        ),
    ),
    ChecklistStep(
        key="background_neutralize",
        title="2. Background neutralization",
        summary="Align R, G, and B sky levels to remove raw sensor tint.",
        detail=(
            "Linear camera stacks almost always have a strong purple, green, or brown sky cast "
            "because the sensor channels sit at different offsets. Raising this slider aligns the "
            "median sky level across red, green, and blue in linear space—look for the background "
            "sky to turn neutral dark grey without clipping faint nebulosity to pure black."
        ),
    ),
    ChecklistStep(
        key="colour_balance",
        title="3. Star colour calibration",
        summary="Balance channel gains so average unsaturated stars are white.",
        detail=(
            "This scales red, green, and blue linearly using SimpleStax's measured unsaturated "
            "star cores so the overall stellar population averages neutral white. Watch bright "
            "stars and the subject's core as you adjust: at 1.0 stars should show natural "
            "blue-white and warm-gold tints rather than a single global colour cast."
        ),
    ),
    ChecklistStep(
        key="scnr",
        title="4. Green-cast removal (SCNR)",
        summary="Suppress excess Bayer green noise in the sky and faint halos.",
        detail=(
            "Camera Bayer arrays have twice as many green pixels as red or blue, which often "
            "leaves a subtle green speckle in deep-sky backgrounds that general photo editors "
            "lack a tool to fix. Increase gradually until the sky looks cleanly neutral; for "
            "emission nebulae with teal OIII gas, keep it moderate (around 0.3–0.6) so you don't "
            "flatten the teal."
        ),
    ),
    ChecklistStep(
        key="asinh_stretch",
        title="5. Gentle Asinh pre-stretch",
        summary="Lift faint signal out of the bottom 1% while preserving star colour.",
        detail=(
            "In a pure linear file, 99% of deep-sky signal sits in the darkest 1% of the "
            "histogram, which makes general editors like Darktable or GIMP awkward to stretch. "
            "Leave at 0 for pure linear data (best for Siril or PixInsight), or nudge upward "
            "until faint galaxy arms or nebula wisps just become visible while bright star cores "
            "stay coloured and unclipped."
        ),
    ),
)

DEEP_SKY_REMAINING_STEPS: tuple[ChecklistStep, ...] = (
    ChecklistStep(
        key="ds_curves",
        title="Fine black-point & tone curves",
        summary="Set sky darkness and shape midtone contrast gently.",
        detail=(
            "Use your editor's Tone Curve or Levels to pull the dark sky down to a deep charcoal "
            "(around 10–15% brightness, never clipped flat black) while lifting the midtones where "
            "faint nebula or galaxy structure lives. Watch the left side of the histogram so the "
            "sky peak stays cleanly separated from zero."
        ),
    ),
    ChecklistStep(
        key="ds_denoise",
        title="Shadow & chroma noise reduction",
        summary="Smooth background speckle before boosting local contrast.",
        detail=(
            "Apply mild luminance and colour noise reduction—ideally masked to the darker sky "
            "background—before any sharpening or contrast boost. Zoom to 200% on the dark sky and "
            "stop as soon as blotchy colour mottling settles so you don't turn faint stars plastic."
        ),
    ),
    ChecklistStep(
        key="ds_contrast",
        title="Local contrast & nebulosity stretch",
        summary="Bring out dust lanes and faint outer arms without blowing cores.",
        detail=(
            "Use gentle local contrast, clarity, or a highlight-protected S-curve to separate dust "
            "lanes and outer galaxy halos from the sky. Keep an eye on bright cores (like M42's "
            "Trapezium or M31's nucleus) so they retain smooth roll-off instead of turning flat "
            "white."
        ),
    ),
    ChecklistStep(
        key="ds_defringe",
        title="Chromatic aberration & star defringe",
        summary="Clean violet or green halos around bright stars.",
        detail=(
            "Telephoto lenses often leave magenta or violet rings around bright stars. Use your "
            "editor's Defringe or Chromatic Aberrations module zoomed in on a bright star, "
            "narrowing the hue range so it removes only the halo without desaturating pink "
            "hydrogen-alpha nebulosity."
        ),
    ),
    ChecklistStep(
        key="ds_colour",
        title="Subtle colour & vibrance",
        summary="Restore natural star and nebula saturation last.",
        detail=(
            "Adjust vibrance or saturation near the end of your edit once contrast and noise are "
            "settled, because stretching earlier washes out colour. Aim for restrained, natural "
            "blues and golds in stars while checking that the dark sky background stays neutral "
            "and free of rainbow blotches."
        ),
    ),
    ChecklistStep(
        key="ds_export",
        title="Final crop & export",
        summary="Frame the subject cleanly and save master + web copies.",
        detail=(
            "Apply any final composition crop and export a 16-bit TIFF master for archiving "
            "alongside an sRGB PNG or high-quality JPEG for sharing. Inspect at 100% once after "
            "export to confirm no banding or clipped highlights crept in."
        ),
    ),
)

LUNAR_PLANETARY_REMAINING_STEPS: tuple[ChecklistStep, ...] = (
    ChecklistStep(
        key="lp_sharpen",
        title="Wavelet or fine-radius sharpening",
        summary="Recover crater rims and cloud bands from atmospheric blur.",
        detail=(
            "Lucky-imaging stacks are naturally soft before sharpening. Apply small-radius "
            "wavelets, Richardson–Lucy deconvolution, or a fine unsharp mask (radius 1–2 px) while "
            "zoomed to 200%, stopping just before bright crater rims develop dark ringing halos or "
            "grain starts to pop in smooth maria."
        ),
    ),
    ChecklistStep(
        key="lp_contrast",
        title="Local crater & band contrast",
        summary="Deepen terminator shadows and planetary belts.",
        detail=(
            "Add gentle medium-scale local contrast or a mild S-curve to give craters along the "
            "lunar terminator or Jupiter's cloud belts crisp three-dimensional depth. Check the "
            "brightest crater peaks so they stay textured rather than clipping to solid white."
        ),
    ),
    ChecklistStep(
        key="lp_denoise",
        title="Light high-frequency denoise",
        summary="Tame fine sharpening grain without softening detail.",
        detail=(
            "If sharpening brought up fine high-frequency grit in smooth lunar plains or the dark "
            "space around a planet, apply a very light luminance denoise pass. Toggle before/after "
            "at 200% to verify fine rilles and craterlets stay sharp."
        ),
    ),
    ChecklistStep(
        key="lp_colour",
        title="Neutral balance or mineral-moon colour",
        summary="Keep the Moon neutral grey or gently boost subtle mineral hues.",
        detail=(
            "For a classic look, keep the lunar surface neutral grey with a clean black sky. If "
            "you want a 'mineral Moon', raise saturation slowly in small passes while smoothing "
            "colour noise so blue titanium-rich maria and warm rust highlands emerge cleanly."
        ),
    ),
    ChecklistStep(
        key="lp_export",
        title="Final framing & export",
        summary="Crop cleanly and export 16-bit archive + web PNG.",
        detail=(
            "Frame the disc with comfortable black margin around the limb, verify the dark space "
            "background is clean without hard clipping rings on the limb, and export your 16-bit "
            "master TIFF plus an sRGB PNG for sharing."
        ),
    ),
)

MOON_HDR_REMAINING_STEPS: tuple[ChecklistStep, ...] = (
    ChecklistStep(
        key="hdr_tonemap",
        title="Highlight & earthshine tone mapping",
        summary="Compress dynamic range so sunlit craters and dark limb both show.",
        detail=(
            "A 32-bit Moon HDR merge holds huge dynamic range between sunlit craters and faint "
            "earthshine on the unlit side. Use your editor's Filmic / Tone Equalizer or shadow "
            "lift + highlight recovery to pull both ends into view smoothly without creating a "
            "bright halo around the Moon's limb."
        ),
    ),
    ChecklistStep(
        key="hdr_contrast",
        title="Terminator micro-contrast",
        summary="Restore crispness along the sunlit/shadow boundary.",
        detail=(
            "Compressing HDR dynamic range can make midtones look slightly flat. Apply subtle "
            "local contrast focused on the sunlit hemisphere and terminator so crater walls regain "
            "bite while keeping the faint earthshine side smooth and low-noise."
        ),
    ),
    ChecklistStep(
        key="hdr_sharpen",
        title="Gentle sharpening & earthshine denoise",
        summary="Sharpen sunlit craters while keeping the shadow side clean.",
        detail=(
            "Apply mild fine-radius sharpening to sunlit detail and light shadow denoise to the "
            "earthshine half so noise in the dark limb isn't amplified. Inspect the terminator "
            "at 200% to ensure there is no harsh seam between bright and dark regions."
        ),
    ),
    ChecklistStep(
        key="hdr_export",
        title="Neutral colour check & export",
        summary="Verify natural lunar colour and save final files.",
        detail=(
            "Confirm the sunlit limb and earthshine side share a consistent neutral or gently "
            "warm/cool balance without green or magenta casts, then export a 16-bit TIFF master "
            "and sRGB PNG."
        ),
    ),
)

SUBJECT_TITLES = {
    "galaxy": "Galaxy",
    "nebula": "Nebula",
    "starfield": "Star Field",
    "milkyway": "Milky Way",
    "lunar": "Moon (Video / Burst)",
    "planetary": "Planetary",
    "lunar_hdr": "Moon HDR",
}


def auto_linear_settings(subject_key: str) -> LinearPrepSettings:
    """Subject-appropriate starting values for optional linear pre-processing."""
    if subject_key in {"lunar", "planetary", "lunar_hdr"}:
        return LinearPrepSettings(
            border_crop=0.0,
            background_neutralize=0.5,
            colour_balance=0.5,
            scnr=0.0,
            asinh_stretch=0.0,
        )
    scnr = 0.35 if subject_key == "nebula" else 0.5
    return LinearPrepSettings(
        border_crop=0.0,
        background_neutralize=1.0,
        colour_balance=1.0,
        scnr=scnr,
        asinh_stretch=6.0,
    )


def checklist_steps(subject_key: str, *, prepped: bool) -> list[ChecklistStep]:
    """Ordered external-editor steps; prepends the 5 linear prep steps when [prepped] is False."""
    if subject_key == "lunar_hdr":
        remaining = MOON_HDR_REMAINING_STEPS
    elif subject_key in {"lunar", "planetary"}:
        remaining = LUNAR_PLANETARY_REMAINING_STEPS
    else:
        remaining = DEEP_SKY_REMAINING_STEPS
    prefix = () if prepped else LINEAR_PREP_STEPS
    return [*prefix, *remaining]


def apply_linear_prep(
    rgb: np.ndarray,
    s: LinearPrepSettings,
    m: Measurements,
    progress=None,
) -> np.ndarray:
    """Apply the 5 ordered astro linear prep steps, returning (3, H, W) float32 in 0..1."""

    def step(fraction: float, message: str) -> None:
        if progress:
            progress(fraction, message)

    step(0.05, "cropping stack edges")
    out = np.nan_to_num(np.asarray(rgb, np.float32))
    _, h, w = out.shape
    crop_frac = max(0.0, min(float(s.border_crop), 25.0)) / 100.0
    if crop_frac > 0:
        dy = min(int(round(h * crop_frac)), max(0, (h - 16) // 2))
        dx = min(int(round(w * crop_frac)), max(0, (w - 16) // 2))
        if dy > 0 or dx > 0:
            out = np.ascontiguousarray(out[:, dy : h - dy, dx : w - dx], np.float32)
            m = measure(out)

    step(0.25, "neutralising sky background")
    median = np.array(m.median, np.float32)
    target_median = float(np.min(median))
    neutral_strength = max(0.0, min(float(s.background_neutralize), 1.0))
    shift = (median - target_median) * neutral_strength
    out = np.maximum(out - shift[:, None, None], 0.0)

    step(0.45, "calibrating star colour")
    gains = 1.0 + max(0.0, min(float(s.colour_balance), 1.0)) * (
        np.array(m.star_gains, np.float32) - 1.0
    )
    out = out * gains[:, None, None]

    step(0.65, "normalising linear range")
    post_median = np.maximum(median - shift, 0.0) * gains
    base_luma = float(LUMA @ post_median)
    scale = base_luma + white_level(m, 99.99) * float(LUMA @ gains)
    if scale <= 0:
        scale = float(np.max(out))
    if scale > 0:
        out = out / np.float32(scale)
    out = np.clip(out, 0.0, 1.0)

    step(0.80, "removing green cast (SCNR)")
    scnr = max(0.0, min(float(s.scnr), 1.0))
    if scnr > 0:
        avg_rb = 0.5 * (out[0] + out[2])
        excess = np.maximum(out[1] - avg_rb, 0.0)
        out[1] = out[1] - np.float32(scnr) * excess

    step(0.92, "applying gentle asinh pre-stretch")
    k = max(0.0, float(s.asinh_stretch))
    if k > 0:
        luma = (LUMA @ out.reshape(3, -1)).reshape(out.shape[1:])
        denom = np.float32(np.arcsinh(k))
        stretched = np.arcsinh(np.float32(k) * luma) / denom
        ratio = np.where(luma > 1e-7, stretched / np.maximum(luma, 1e-7), 0.0).astype(np.float32)
        peak = np.max(out, axis=0)
        max_ratio = np.where(peak > 1e-7, 1.0 / np.maximum(peak, 1e-7), 0.0).astype(np.float32)
        ratio = np.minimum(ratio, max_ratio)
        out = np.clip(out * ratio[None, :, :], 0.0, 1.0)

    step(1.0, "done")
    return out.astype(np.float32, copy=False)
