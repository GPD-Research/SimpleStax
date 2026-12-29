"""About dialog with version info, open-source credits, and pipeline flowcharts."""

from __future__ import annotations

from dataclasses import dataclass

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QDialog,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from simplestax import __version__


@dataclass(frozen=True)
class FlowStep:
    title: str
    detail: str
    owner: str  # "input" | "simplestax" | "external"


@dataclass(frozen=True)
class PipelineFlow:
    name: str
    steps: tuple[FlowStep, ...]


PIPELINE_FLOWS: tuple[PipelineFlow, ...] = (
    PipelineFlow(
        "Lunar & Planetary (Video & RAW Bursts)",
        (
            FlowStep(
                "Input",
                "Video (.MP4, .MTS, .MOV, .AVI, .MKV, .SER) or RAW burst",
                "input",
            ),
            FlowStep(
                "SimpleStax Preprocess\n(engines/planetary.py)",
                "FFmpeg extraction & AVCHD deinterlacing; bright-object centring & cropping; "
                "Laplacian sharpness ranking; CFA calibration for RAW bursts",
                "simplestax",
            ),
            FlowStep(
                "PlanetarySystemStacker\n(External GPL-3 Engine)",
                "Multipoint alignment and lucky-imaging stacking of the sharpest N% frames",
                "external",
            ),
            FlowStep(
                "SimpleStax Finish\n(finish.py)",
                "Neutral balance, linear tone stretch & unsharp sharpening → "
                "stack.fits, stack.tif, finished.tif, finished.png",
                "simplestax",
            ),
        ),
    ),
    PipelineFlow(
        "Moon HDR (Bracketed RAW Stills)",
        (
            FlowStep(
                "Input",
                "Exposure-bracketed RAW stills (±1–2 EV)",
                "input",
            ),
            FlowStep(
                "SimpleStax Moon HDR\n(engines/lunar_hdr.py)",
                "LibRaw (rawpy) decode, CFA calibration, bright-disc centring & phase alignment, "
                "EXIF exposure scaling & highlight-weighted 32-bit HDR merge",
                "simplestax",
            ),
            FlowStep(
                "SimpleStax Finish\n(finish.py)",
                "Tone stretch, neutral Moon colour balance & sharpening → "
                "stack.fits, stack.tif, finished.tif, finished.png",
                "simplestax",
            ),
        ),
    ),
    PipelineFlow(
        "Deep Sky (Nebulae, Galaxies, Star Fields, Milky Way)",
        (
            FlowStep(
                "Input",
                "RAW lights (+ optional darks, flats & bias)",
                "input",
            ),
            FlowStep(
                "SimpleStax Calibrate & Align\n(engines/deepsky.py)",
                "CFA-grid master dark/flat/bias calibration, LibRaw (rawpy) demosaic & camera "
                "colour matrix, star alignment via astroalign, sharpness ranking & keep-% cutoff",
                "simplestax",
            ),
            FlowStep(
                "SimpleStax Stack & Gradient\n(engines/deepsky.py)",
                "Leave-one-out κ-σ outlier clipping (satellites & hot pixels) and polynomial "
                "light-pollution gradient subtraction",
                "simplestax",
            ),
            FlowStep(
                "SimpleStax Finish\n(finish.py)",
                "Sky/star measurement, MTF stretch, star colour balance, chroma NR & SCNR green "
                "removal → stack.fits, stack.tif, finished.tif, finished.png",
                "simplestax",
            ),
        ),
    ),
)

_CARD_STYLES = {
    "input": (
        "QFrame { background-color: #161b26; border: 1px solid #39465e; border-radius: 8px; }"
    ),
    "simplestax": (
        "QFrame { background-color: #142038; border: 1.5px solid #4f8cff; border-radius: 8px; }"
    ),
    "external": (
        "QFrame { background-color: #261f14; border: 1.5px solid #d4943a; border-radius: 8px; }"
    ),
}

_BADGE_LABELS = {
    "input": "Input",
    "simplestax": "SimpleStax",
    "external": "External Engine",
}

_BADGE_COLORS = {
    "input": "#9aa8c2",
    "simplestax": "#7ab0ff",
    "external": "#f0b45a",
}


def _step_card(step: FlowStep) -> QFrame:
    card = QFrame()
    card.setStyleSheet(_CARD_STYLES[step.owner])
    layout = QVBoxLayout(card)
    layout.setContentsMargins(10, 8, 10, 8)
    layout.setSpacing(4)

    badge = QLabel(_BADGE_LABELS[step.owner].upper())
    badge.setStyleSheet(
        f"color: {_BADGE_COLORS[step.owner]}; font-size: 10px; font-weight: 700; "
        "letter-spacing: 0.5px; background: transparent; border: none;"
    )
    title = QLabel(step.title)
    title.setWordWrap(True)
    title.setStyleSheet("color: #eef3fc; font-weight: 600; background: transparent; border: none;")
    detail = QLabel(step.detail)
    detail.setWordWrap(True)
    detail.setStyleSheet("color: #b7c2d6; font-size: 12px; background: transparent; border: none;")

    layout.addWidget(badge)
    layout.addWidget(title)
    layout.addWidget(detail)
    layout.addStretch()
    return card


def _flow_box(flow: PipelineFlow) -> QGroupBox:
    box = QGroupBox(flow.name)
    row = QHBoxLayout(box)
    row.setSpacing(6)
    for index, step in enumerate(flow.steps):
        if index > 0:
            arrow = QLabel("→")
            arrow.setAlignment(Qt.AlignmentFlag.AlignCenter)
            arrow.setStyleSheet("color: #6b7a96; font-size: 18px; font-weight: 700;")
            row.addWidget(arrow)
        row.addWidget(_step_card(step), 1)
    return box


class AboutDialog(QDialog):
    """Application metadata, pipeline architecture flowchart, and third-party credits."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(f"About SimpleStax {__version__}")
        self.resize(940, 680)

        header = QLabel(
            f"<h2>SimpleStax <span style='color:#7ab0ff;'>v{__version__}</span></h2>"
            "<p>Guided astrophotography calibration, stacking, and finishing for Linux.<br>"
            "By Gregory Phillip Dearth · GPD Research · Licensed under GPL-3.0-or-later · "
            '<a href="https://gpd-research.com/simplestax.html">Website</a> · '
            '<a href="https://github.com/GPD-Research/SimpleStax">GitHub</a></p>'
        )
        header.setWordWrap(True)
        header.setOpenExternalLinks(True)

        legend = QLabel(
            "<b>How each workflow processes your data</b> — "
            "<span style='color:#7ab0ff;'><b>Blue</b></span>: SimpleStax's own Python/NumPy "
            "preprocessing, stacking &amp; finishing scripts · "
            "<span style='color:#f0b45a;'><b>Amber</b></span>: external stacking engine"
        )
        legend.setWordWrap(True)

        content = QWidget()
        body = QVBoxLayout(content)
        body.setContentsMargins(4, 4, 8, 4)
        body.setSpacing(12)
        body.addWidget(legend)
        for flow in PIPELINE_FLOWS:
            body.addWidget(_flow_box(flow))

        credits_box = QGroupBox("Open-Source Credits & Key Libraries")
        credits_layout = QVBoxLayout(credits_box)
        credits_label = QLabel(
            "<ul>"
            "<li><b>PlanetarySystemStacker (PSS)</b> by Rolf Hempel (GPL-3) — planetary &amp; "
            "lunar lucky-imaging alignment and stacking (run as an isolated subprocess).</li>"
            "<li><b>FFmpeg</b> — video decoding, AVCHD (.MTS) deinterlacing, and frame "
            "extraction prior to PSS.</li>"
            "<li><b>LibRaw / rawpy</b> — camera RAW decoding and camera-to-sRGB colour "
            "matrices.</li>"
            "<li><b>astroalign</b> — triangle-matching star registration for deep-sky lights.</li>"
            "<li><b>Astropy, NumPy, SciPy, tifffile</b> — FITS/TIFF I/O and numerical "
            "calibration, clipping, and stretch math.</li>"
            "<li><b>PySide6 (Qt 6)</b> — native Linux desktop interface.</li>"
            "<li><b>CDS SIMBAD</b> — online target declination fallback for objects outside "
            "SimpleStax's built-in Messier catalogue.</li>"
            "</ul>"
        )
        credits_label.setWordWrap(True)
        credits_layout.addWidget(credits_label)
        body.addWidget(credits_box)
        body.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(content)

        close_btn = QPushButton("Close")
        close_btn.clicked.connect(self.accept)
        footer = QHBoxLayout()
        footer.addStretch()
        footer.addWidget(close_btn)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(10)
        layout.addWidget(header)
        layout.addWidget(scroll, 1)
        layout.addLayout(footer)
