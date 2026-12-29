from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from simplestax import simbad
from simplestax.planning import (
    CalibrationPlan,
    crop_factor,
    master_noise_factor,
    moon_pixels,
    npf_exposure,
    pixel_pitch_um,
    recommend_calibration,
    rule_500,
    shutter_at_most,
    shutter_label,
)
from simplestax.sensors import SENSOR_FORMATS, guess_format, sensor_size
from simplestax.stages import Stage
from simplestax.subjects import Engine, Subject
from simplestax.ui.widgets import ProgressMeter


def _heading(stage: Stage) -> QLabel:
    label = QLabel(f"<h2>{stage.title}</h2><p>{stage.blurb}</p>")
    label.setWordWrap(True)
    return label


CUSTOM = "Custom"


class TargetLookup(QThread):
    """Asks SIMBAD for a target off the GUI thread; `found` carries the Target or None."""

    found = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, name: str, resolve: Callable[[str], simbad.Target | None]) -> None:
        super().__init__()
        self.name = name
        self._resolve = resolve

    def run(self) -> None:
        try:
            self.found.emit(self.name, self._resolve(self.name))
        except simbad.LookupError as error:
            self.failed.emit(self.name, str(error))


class PlanPage(QWidget):
    """Lens and sensor in, exposure limit and frame counts out, updated as the fields change."""

    plan_changed = Signal(object)
    target_changed = Signal(str)
    skip_requested = Signal()

    def __init__(self, resolve: Callable[[str], simbad.Target | None] = simbad.resolve) -> None:
        super().__init__()
        self._subject: Subject | None = None
        self._resolve = resolve
        self._lookup: TargetLookup | None = None
        self.target = QLineEdit()
        self.target.setPlaceholderText("M42, NGC 7000, Vega…")
        self.lookup_button = QPushButton("Look up")
        self.target_status = QLabel()
        self.target_status.setWordWrap(True)
        self.manufacturer = QComboBox()
        self.manufacturer.addItems([CUSTOM, *SENSOR_FORMATS])
        self.sensor_format = QComboBox()
        self.focal = self._double(14, 2000, 55, " mm")
        self.focal.setDecimals(1)
        self.f_number = self._double(0.95, 32, 1.8, "", step=0.1)
        self.sensor_width = self._double(4, 60, 23.5, " mm", step=0.1)
        self.sensor_height = self._double(3, 45, 15.6, " mm", step=0.1)
        self.image_width = QSpinBox(minimum=640, maximum=20000, value=6000, suffix=" px")
        self.declination = self._double(-90, 90, 0, "°")
        self.lights = QSpinBox(minimum=1, maximum=20000, value=60)
        self.exposure_s: float | None = None
        for field, tip in (
            (self.focal, "Focal length of the lens you'll shoot with."),
            (self.f_number, "Aperture you'll shoot at; wide open gathers the most light."),
            (self.sensor_width, "Sensor width: 23.5 mm for Sony APS-C, 35.9 mm for full frame."),
            (self.sensor_height, "Sensor height: 15.6 mm for Sony APS-C, 24 mm for full frame."),
            (self.image_width, "Width of a full-size image in pixels, e.g. 6000 on the a6000."),
            (
                self.target,
                "Name of what you're shooting. Press Enter or Look up to fill the declination "
                "from SIMBAD; you can still type over it.",
            ),
            (
                self.declination,
                "How far the target is from the celestial equator. Stars near the pole move "
                "slower, so longer exposures stay sharp.",
            ),
            (
                self.lookup_button,
                "Look up the target's declination (built-in Messier catalogue, "
                "with SIMBAD fallback).",
            ),
            (self.manufacturer, "Camera maker; pick one to fill the sensor size from a table."),
            (self.sensor_format, "Sensor format for that maker; Custom keeps your own numbers."),
            (self.lights, "How many light frames you plan to shoot. More frames, less noise."),
        ):
            field.setToolTip(tip)

        inputs = QGroupBox("Lens and sensor")
        form = QFormLayout(inputs)
        form.addRow("Focal length", self.focal)
        form.addRow("Aperture f/", self.f_number)
        form.addRow("Camera maker", self.manufacturer)
        form.addRow("Sensor format", self.sensor_format)
        form.addRow("Sensor width", self.sensor_width)
        form.addRow("Sensor height", self.sensor_height)
        form.addRow("Image width", self.image_width)
        target_row = QHBoxLayout()
        target_row.addWidget(self.target, 1)
        target_row.addWidget(self.lookup_button)
        form.addRow("Target", target_row)
        form.addRow("", self.target_status)
        form.addRow("Target declination", self.declination)
        form.addRow("Light frames", self.lights)

        self.result = QLabel()
        self.result.setWordWrap(True)
        skip = QPushButton("Skip to import")
        skip.setToolTip("Already have the frames? Go straight to importing them.")
        skip.clicked.connect(self.skip_requested)

        layout = QVBoxLayout(self)
        layout.addWidget(_heading(Stage.PLAN))
        layout.addWidget(inputs)
        layout.addWidget(self.result)
        layout.addStretch()
        layout.addWidget(skip)

        for field in (
            self.focal,
            self.f_number,
            self.sensor_width,
            self.sensor_height,
            self.image_width,
            self.declination,
            self.lights,
        ):
            field.valueChanged.connect(self.refresh)
        self.target.textChanged.connect(lambda text: self.target_changed.emit(text.strip()))
        self.target.returnPressed.connect(self.look_up_target)
        self.lookup_button.clicked.connect(self.look_up_target)
        self.manufacturer.currentTextChanged.connect(self._maker_changed)
        self.sensor_format.currentTextChanged.connect(self._format_changed)
        self._maker_changed(CUSTOM)

    def _maker_changed(self, maker: str) -> None:
        self.sensor_format.blockSignals(True)
        self.sensor_format.clear()
        self.sensor_format.addItems(list(SENSOR_FORMATS.get(maker, {})) or [CUSTOM])
        self.sensor_format.blockSignals(False)
        self.sensor_format.setEnabled(maker != CUSTOM)
        self._format_changed(self.sensor_format.currentText())

    def _format_changed(self, sensor_format: str) -> None:
        size = sensor_size(self.manufacturer.currentText(), sensor_format)
        if size is None:
            return
        self.sensor_width.setValue(size.width_mm)
        self.sensor_height.setValue(size.height_mm)

    def camera_label(self) -> str:
        maker = self.manufacturer.currentText()
        if not maker or maker == CUSTOM:
            return ""
        sensor_format = self.sensor_format.currentText()
        return f"{maker} {sensor_format}".strip()

    def apply_camera(self, model: str) -> bool:
        """Pick the maker and format for an EXIF model string; False when the camera is unknown."""
        guess = guess_format(model)
        if guess is None:
            return False
        maker, sensor_format = guess
        self.manufacturer.setCurrentText(maker)
        self.sensor_format.setCurrentText(sensor_format)
        return True

    def look_up_target(self) -> None:
        name = " ".join(self.target.text().split())
        if not name or (self._lookup and self._lookup.isRunning()):
            return
        self.target_status.setText(f"Looking up {name}…")
        self.lookup_button.setEnabled(False)
        self._lookup = TargetLookup(name, self._resolve)
        self._lookup.found.connect(self._target_found)
        self._lookup.failed.connect(self._target_failed)
        self._lookup.start()

    def wait_for_lookup(self) -> None:
        if self._lookup:
            self._lookup.wait()

    def _target_found(self, name: str, target: simbad.Target | None) -> None:
        self.lookup_button.setEnabled(True)
        if target is None:
            self.target_status.setText(
                f"Catalogue/SIMBAD doesn't know “{name}”; enter the declination."
            )
            return
        self.declination.setValue(target.dec_deg)
        self.target_status.setText(
            f"{target.name}: RA {target.ra_deg:.3f}°, Dec {target.dec_deg:+.2f}° ({target.source})."
        )

    def _target_failed(self, name: str, reason: str) -> None:
        self.lookup_button.setEnabled(True)
        self.target_status.setText(f"Couldn't reach SIMBAD for {name}; enter the declination.")

    @staticmethod
    def _double(low: float, high: float, value: float, suffix: str, step: float = 1.0):
        box = QDoubleSpinBox(minimum=low, maximum=high, value=value, suffix=suffix)
        box.setSingleStep(step)
        return box

    def set_subject(self, subject: Subject) -> None:
        self._subject = subject
        low, high = subject.lights
        self.lights.setValue(max(low, min(high, self.lights.value())))
        self.refresh()

    def plan(self) -> CalibrationPlan | None:
        if self._subject is None:
            return None
        return recommend_calibration(self._subject, self.lights.value())

    def refresh(self) -> None:
        subject = self._subject
        if subject is None:
            return
        pitch = pixel_pitch_um(self.sensor_width.value(), self.image_width.value())
        crop = crop_factor(self.sensor_width.value(), self.sensor_height.value())
        npf = npf_exposure(
            self.focal.value(), self.f_number.value(), pitch, self.declination.value()
        )
        plan = self.plan()
        lines = [
            f"<b>{subject.name}</b>: {subject.summary}",
            f"Pixel pitch {pitch:.2f} µm, crop factor {crop:.2f}.",
        ]
        self.exposure_s = None if subject.engine is not Engine.DEEP_SKY else shutter_at_most(npf)
        if subject.key == "lunar_hdr":
            across = moon_pixels(self.focal.value(), pitch)
            fits = across * 1.1 < self.image_width.value() / 1.5  # the short side of 3:2
            lines.append(
                "Shoot 3–5 exposure-bracketed RAWs spaced by ±1 to ±2 EV at ISO 100 "
                "(continuous drive, focus locked). "
                f"The Moon is about <b>{across:.0f} px</b> across here, "
                + (
                    "so the whole disc fits."
                    if fits
                    else "bigger than the frame: frame along the terminator or limb."
                )
            )
        elif subject.key == "lunar":
            across = moon_pixels(self.focal.value(), pitch)
            fits = across * 1.1 < self.image_width.value() / 1.5  # the short side of 3:2
            lines.append(
                "Shoot video or bursts at about 1/250–1/1000 s, ISO 100–400; the Moon is bright. "
                f"It is about <b>{across:.0f} px</b> across here, "
                + (
                    "so the whole disc fits."
                    if fits
                    else "bigger than the frame: shoot close-ups along the terminator, where "
                    "the craters cast shadows."
                )
            )
        elif subject.engine is Engine.PLANETARY:
            lines.append(
                "Shoot video or a fast burst; exposure is set by the planet's brightness, "
                "as short as the histogram allows."
            )
        else:
            lines.append(
                f"Longest untracked exposure: {npf:.1f} s (NPF rule), so set "
                f"<b>{shutter_label(shutter_at_most(npf))}</b>; the 500 rule "
                f"would allow {rule_500(self.focal.value(), crop):.1f} s."
            )
        lines.append(
            f"Frames: {plan.lights} lights, {plan.darks} darks, {plan.flats} flats, "
            f"{plan.bias} bias ({plan.total} in all)."
        )
        if plan.darks:
            factor = master_noise_factor(plan.lights, plan.darks)
            extra = 100 * (factor - 1)
            lines.append(f"Without dithering, the master dark adds {extra:.0f}% noise.")
        self.result.setText("<br>".join(lines))
        self.plan_changed.emit(plan)


class ShootPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self._plan: CalibrationPlan | None = None
        self._subject_key = ""
        self._target_name = ""
        self._done: dict[str, bool] = {}
        self.checkboxes: dict[str, QCheckBox] = {}
        self.step_order: list[str] = []
        self._row_labels: dict[str, list[QLabel]] = {}

        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color: #9aa7bd;")

        self.reset_button = QPushButton("Reset checklist")
        self.reset_button.setToolTip("Clear all checkmarks to start a fresh shooting session.")
        self.reset_button.clicked.connect(self.reset)

        top_row = QHBoxLayout()
        top_row.addWidget(self.summary, 1)
        top_row.addWidget(self.reset_button)

        self.table_card = QFrame()
        self.table_card.setObjectName("shootChecklistCard")
        self.table_card.setStyleSheet(
            "QFrame#shootChecklistCard {"
            "  background-color: #141a24;"
            "  border: 1px solid #283244;"
            "  border-radius: 10px;"
            "}"
        )
        self.table_layout = QGridLayout(self.table_card)
        self.table_layout.setContentsMargins(18, 16, 18, 16)
        self.table_layout.setHorizontalSpacing(20)
        self.table_layout.setVerticalSpacing(14)
        self.table_layout.setColumnStretch(0, 0)
        self.table_layout.setColumnStretch(1, 0)
        self.table_layout.setColumnStretch(2, 2)
        self.table_layout.setColumnStretch(3, 0)
        self.table_layout.setColumnStretch(4, 3)

        self.buffer_note = QLabel(
            "Tip: Shooting 10–15% more frames than the minimum counts above leaves headroom "
            "for a stronger stack after sharpness ranking and rejection filter out weaker frames."
        )
        self.buffer_note.setWordWrap(True)
        self.buffer_note.setStyleSheet("color: #9aa7bd; font-size: 12px;")

        layout = QVBoxLayout(self)
        layout.setSpacing(12)
        layout.addWidget(_heading(Stage.SHOOT))
        layout.addLayout(top_row)
        layout.addWidget(self.table_card)
        layout.addWidget(self.buffer_note)
        layout.addStretch()

    def _clear_table(self) -> None:
        while self.table_layout.count():
            item = self.table_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self.checkboxes.clear()
        self.step_order.clear()
        self._row_labels.clear()

    def set_plan(self, plan: CalibrationPlan | None) -> None:
        if plan is None:
            return
        self._plan = plan
        rows: list[tuple[str, str, str, str, str]] = []
        if plan.flats:
            rows.append(
                (
                    "flats",
                    "Flat Frames",
                    "First — at twilight (dusk sky or flat panel)",
                    str(plan.flats),
                    "Same focus and aperture as your lights, even light source, "
                    "histogram in the middle third, nothing clipped.",
                )
            )
        rows.append(
            (
                "lights",
                "Light Frames",
                "Once dark — dial in best ISO & shutter",
                str(plan.lights),
                "Point at the target, lock focus and aperture, and verify sharp "
                "stars or crater detail before running the sequence.",
            )
        )
        if plan.darks:
            rows.append(
                (
                    "darks",
                    "Dark Frames",
                    "Right after lights (same sensor temp)",
                    str(plan.darks),
                    "Lens cap on, exact same shutter speed, ISO, and ambient "
                    "temperature you settled on for the lights.",
                )
            )
        if plan.bias:
            rows.append(
                (
                    "bias",
                    "Bias Frames",
                    "Anytime (right after darks is easy)",
                    str(plan.bias),
                    "Lens cap on, fastest shutter speed your camera allows, same ISO.",
                )
            )

        self._clear_table()
        headers = ("Done", "Step", "When", "Minimum Frames", "How to shoot")
        for col, text in enumerate(headers):
            label = QLabel(text)
            label.setStyleSheet(
                "color: #8b9bb4; font-weight: 600; font-size: 12px; letter-spacing: 0.4px;"
            )
            if col == 3:
                label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.table_layout.addWidget(label, 0, col)

        grid_row = 1
        for step_num, (key, title, when_text, count_text, how_text) in enumerate(rows, start=1):
            divider = QFrame()
            divider.setFrameShape(QFrame.Shape.HLine)
            divider.setStyleSheet("background-color: #242e40; max-height: 1px; border: none;")
            self.table_layout.addWidget(divider, grid_row, 0, 1, 5)
            grid_row += 1

            box = QCheckBox()
            box.setToolTip(f"Mark {title} complete.")
            checked = self._done.get(key, False)
            box.setChecked(checked)
            box.toggled.connect(lambda state, step_key=key: self._toggled(step_key, state))

            title_label = QLabel(f"<b>{step_num}. {title}</b>")
            when_label = QLabel(when_text)
            when_label.setWordWrap(True)
            count_label = QLabel(count_text)
            count_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            how_label = QLabel(how_text)
            how_label.setWordWrap(True)

            labels = [title_label, when_label, count_label, how_label]
            self._row_labels[key] = labels
            self.checkboxes[key] = box
            self.step_order.append(key)

            self.table_layout.addWidget(box, grid_row, 0, Qt.AlignmentFlag.AlignTop)
            self.table_layout.addWidget(title_label, grid_row, 1, Qt.AlignmentFlag.AlignTop)
            self.table_layout.addWidget(when_label, grid_row, 2, Qt.AlignmentFlag.AlignTop)
            self.table_layout.addWidget(count_label, grid_row, 3, Qt.AlignmentFlag.AlignTop)
            self.table_layout.addWidget(how_label, grid_row, 4, Qt.AlignmentFlag.AlignTop)
            self._style_row(key, checked)
            grid_row += 1

        self._update_summary()

    def _toggled(self, key: str, checked: bool) -> None:
        self._done[key] = checked
        self._style_row(key, checked)
        self._update_summary()

    def _style_row(self, key: str, checked: bool) -> None:
        labels = self._row_labels.get(key, [])
        if checked:
            for index, label in enumerate(labels):
                size = "font-size: 20px; font-weight: 700; " if index == 2 else ""
                label.setStyleSheet(f"{size}color: #64748b; text-decoration: line-through;")
        else:
            for index, label in enumerate(labels):
                if index == 0:
                    label.setStyleSheet("color: #e6edf7;")
                elif index == 1:
                    label.setStyleSheet("color: #cbd5e1;")
                elif index == 2:
                    label.setStyleSheet("color: #93c5fd; font-size: 20px; font-weight: 700;")
                else:
                    label.setStyleSheet("color: #9aa7bd;")

    def set_subject(self, subject: Subject) -> None:
        if subject.key != self._subject_key:
            self._subject_key = subject.key
            self.reset()

    def set_target(self, target: str) -> None:
        clean = target.strip()
        if clean != self._target_name:
            self._target_name = clean
            self.reset()

    def reset(self) -> None:
        self._done.clear()
        for box in self.checkboxes.values():
            box.setChecked(False)
        self._update_summary()

    def _update_summary(self) -> None:
        if self._plan is None:
            self.summary.setText("")
            return
        done = sum(1 for key in self.step_order if self.checkboxes[key].isChecked())
        total_steps = len(self.step_order)
        self.summary.setText(
            f"{done} of {total_steps} steps done · "
            f"{self._plan.lights} lights, {self._plan.darks} darks, "
            f"{self._plan.flats} flats, {self._plan.bias} bias ({self._plan.total} frames total)."
        )

    def checklist_text(self) -> str:
        """Plain-text summary of all visible checklist rows (useful for tests)."""
        parts: list[str] = []
        for key in self.step_order:
            parts.append(" ".join(label.text() for label in self._row_labels.get(key, [])))
        return "\n".join(parts)


class StagePage(QWidget):
    """A step whose processing lands in a later release; it already owns its progress meter."""

    def __init__(self, stage: Stage) -> None:
        super().__init__()
        self.stage = stage
        self.meter = ProgressMeter()
        layout = QVBoxLayout(self)
        layout.addWidget(_heading(stage))
        pending = QLabel("Not built yet.")
        pending.setEnabled(False)
        layout.addWidget(pending)
        layout.addWidget(self.meter)
        layout.addStretch()
