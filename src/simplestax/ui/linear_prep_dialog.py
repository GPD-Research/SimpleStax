"""Optional linear pre-processing dialog: 5 ordered astro tools with stay-open 'i' guides."""

from __future__ import annotations

import json
from dataclasses import dataclass
from html import escape
from pathlib import Path

import numpy as np
from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QCursor, QPixmap
from PySide6.QtWidgets import (
    QDialog,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from simplestax.finish import Measurements, sample
from simplestax.linear_prep import (
    LINEAR_PREP_STEPS,
    LinearPrepSettings,
    apply_linear_prep,
    auto_linear_settings,
)
from simplestax.output import read_fits
from simplestax.stacking import engine_command, parse_engine_line
from simplestax.ui.checklist_window import launch_checklist_process
from simplestax.ui.finish_page import to_qimage
from simplestax.ui.info_card import InfoBox, make_info_toggle
from simplestax.ui.widgets import (
    ExternalEditor,
    ProgressMeter,
    ZoomablePreview,
    detect_external_editors,
    mark_next_step,
    open_in_external_editor,
    reveal_in_file_manager,
)

PREVIEW_PIXELS = 900_000


@dataclass(frozen=True)
class LinearControl:
    name: str
    low: float
    high: float
    step: float
    suffix: str = ""


LINEAR_CONTROLS: tuple[LinearControl, ...] = (
    LinearControl("border_crop", 0.0, 15.0, 0.5, "%"),
    LinearControl("background_neutralize", 0.0, 1.0, 0.05),
    LinearControl("colour_balance", 0.0, 1.0, 0.05),
    LinearControl("scnr", 0.0, 1.0, 0.05),
    LinearControl("asinh_stretch", 0.0, 25.0, 0.5),
)


class LinearPrepDialog(QDialog):
    """Prepare `stack.fits` with 5 ordered astro tools before opening an external editor."""

    def __init__(
        self,
        fits_path: Path,
        subject_key: str,
        measurements: Measurements,
        small_rgb: np.ndarray | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.fits_path = Path(fits_path)
        self.subject_key = subject_key or "galaxy"
        self.measurements = measurements
        self.auto = auto_linear_settings(self.subject_key)
        self.result: dict | None = None
        self._output_files: dict[str, Path] = {}
        self._editors: dict[str, list[ExternalEditor]] = {}
        self._process: QProcess | None = None
        self._buffer = b""
        self._error = ""

        if small_rgb is not None:
            self._small = small_rgb
        else:
            self._small, _ = sample(read_fits(self.fits_path), PREVIEW_PIXELS)

        self.setWindowTitle("SimpleStax — Edit Linear Files")
        self.resize(1120, 720)

        heading = QLabel(
            "<h3>Optional Linear Pre-Processing (for External Editors)</h3>"
            "<p>Run these five astro-specific steps in order before opening your stack in "
            "Darktable, GIMP, or Siril. Click <b>i</b> on any step to keep its guide open while "
            "you adjust.</p>"
        )
        heading.setWordWrap(True)

        self.preview = ZoomablePreview()
        self.preview.setMinimumWidth(520)

        self.sliders: dict[str, QSlider] = {}
        self.values: dict[str, QLabel] = {}
        self.info_boxes: dict[str, InfoBox] = {}
        self.info_buttons: dict[str, QPushButton] = {}

        steps_by_key = {step.key: step for step in LINEAR_PREP_STEPS}
        controls_widget = QWidget()
        controls_list = QVBoxLayout(controls_widget)
        controls_list.setSpacing(12)

        for control in LINEAR_CONTROLS:
            step = steps_by_key[control.name]
            box = InfoBox(step.detail)
            info_btn = make_info_toggle(box, step.title)

            title_row = QHBoxLayout()
            title_row.setContentsMargins(0, 0, 0, 0)
            title = QLabel(f"<b>{step.title}</b>")
            title_row.addWidget(title, 1)
            title_row.addWidget(info_btn)

            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, round((control.high - control.low) / control.step))
            slider.valueChanged.connect(self._changed)
            value = QLabel()
            value.setMinimumWidth(54)
            value.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

            slider_row = QHBoxLayout()
            slider_row.setContentsMargins(0, 0, 0, 0)
            slider_row.addWidget(slider, 1)
            slider_row.addWidget(value)

            caption = QLabel(step.summary)
            caption.setWordWrap(True)
            caption.setStyleSheet("color: #9aa7bd; font-size: 12px;")

            block = QVBoxLayout()
            block.setSpacing(4)
            block.addLayout(title_row)
            block.addLayout(slider_row)
            block.addWidget(caption)
            block.addWidget(box)
            controls_list.addLayout(block)

            self.sliders[control.name] = slider
            self.values[control.name] = value
            self.info_boxes[control.name] = box
            self.info_buttons[control.name] = info_btn

        controls_list.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(controls_widget)

        self.reset_button = QPushButton("Reset")
        self.reset_button.clicked.connect(self.reset)
        self.save_button = QPushButton("Save prepped files")
        self.save_button.setToolTip(
            "Apply these steps to the full-size stack and save prepped.tif (16-bit) and "
            "prepped.fits (32-bit) beside stack.fits."
        )
        self.save_button.clicked.connect(self.save_prepped)
        self.checklist_button = QPushButton("Launch checklist")
        self.checklist_button.setToolTip(
            "Open the floating post-processing checklist with the remaining external-editor steps."
        )
        self.checklist_button.clicked.connect(self.launch_checklist)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.accept)

        self.meter = ProgressMeter()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.status.linkActivated.connect(self._link_clicked)

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(80)
        self._render_timer.timeout.connect(self.render)

        action_row = QHBoxLayout()
        action_row.addWidget(self.reset_button)
        action_row.addWidget(self.save_button)
        action_row.addWidget(self.checklist_button)
        action_row.addStretch()
        action_row.addWidget(self.close_button)

        right = QVBoxLayout()
        right.addWidget(scroll, 1)
        right.addLayout(action_row)
        right.addWidget(self.meter)
        right.addWidget(self.status)

        body = QHBoxLayout()
        body.addWidget(self.preview, 3)
        body.addLayout(right, 2)

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addLayout(body, 1)

        self.reset()

    def settings(self) -> LinearPrepSettings:
        values = {}
        for control in LINEAR_CONTROLS:
            values[control.name] = control.low + self.sliders[control.name].value() * control.step
        return LinearPrepSettings(**values)

    def apply(self, settings: LinearPrepSettings) -> None:
        for control in LINEAR_CONTROLS:
            slider = self.sliders[control.name]
            slider.blockSignals(True)
            value = min(max(getattr(settings, control.name), control.low), control.high)
            slider.setValue(round((value - control.low) / control.step))
            slider.blockSignals(False)
        self._show_values()

    def reset(self) -> None:
        self.apply(self.auto)
        self.render()
        self._update_buttons()

    def _show_values(self) -> None:
        settings = self.settings()
        for control in LINEAR_CONTROLS:
            digits = 2 if control.step < 0.1 else 1
            val = getattr(settings, control.name)
            self.values[control.name].setText(f"{val:.{digits}f}{control.suffix}")

    def _changed(self, *_args) -> None:
        self._show_values()
        self._render_timer.start()

    def render(self) -> None:
        display = apply_linear_prep(self._small, self.settings(), self.measurements)
        pixmap = QPixmap.fromImage(to_qimage(display))
        self.preview.setPixmap(pixmap, preserve_view=True)

    def _update_buttons(self) -> None:
        idle = self._process is None
        self.save_button.setEnabled(idle)
        self.reset_button.setEnabled(idle)
        self.close_button.setEnabled(idle)
        for slider in self.sliders.values():
            slider.setEnabled(idle)
        mark_next_step(self.save_button, idle and self.result is None)
        mark_next_step(self.checklist_button, self.result is not None)

    def reject(self) -> None:
        if self._process is not None:
            return
        super().reject()

    def closeEvent(self, event) -> None:  # noqa: N802
        if self._process is not None:
            event.ignore()
            return
        super().closeEvent(event)

    def save_prepped(self) -> None:
        if self._process is not None:
            return
        folder = self.fits_path.parent
        job_path = folder / "linear_prep_job.json"
        job = {
            "fits": str(self.fits_path),
            "output": str(folder),
            "settings": self.settings().to_dict(),
            "measurements": self.measurements.to_dict(),
        }
        job_path.write_text(json.dumps(job, indent=2))
        self.result, self._error, self._buffer = None, "", b""
        self._output_files, self._editors = {}, {}
        self.meter.set_fraction(0.0, "starting")
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        command = engine_command(job_path, "linear-prep")
        self._process = process
        self._update_buttons()
        process.start(command[0], command[1:])

    def _read(self) -> None:
        if self._process is None:
            return
        self._buffer += bytes(self._process.readAllStandardOutput())
        *lines, self._buffer = self._buffer.split(b"\n")
        for line in lines:
            self.handle_line(line.decode(errors="replace"))

    def handle_line(self, line: str) -> None:
        message = parse_engine_line(line)
        if message is None:
            return
        if "progress" in message:
            self.meter.set_fraction(float(message["progress"]), message.get("message", ""))
        elif "error" in message:
            self._error = str(message["error"])
        elif "result" in message:
            self.result = message["result"]
            tiff = Path(self.result["tiff"])
            fits = Path(self.result["fits"])
            self._output_files = {"prepped_tif": tiff, "prepped_fits": fits}
            self._editors = {
                key: detect_external_editors(path) for key, path in self._output_files.items()
            }
            self.status.setText(self._format_links())

    def _editor_links(self, key: str) -> str:
        editors = self._editors.get(key, [])
        if not editors:
            return f'<a href="edit:{key}:default">Open in external editor</a>'
        first = escape(editors[0].name)
        return (
            f'<a href="edit:{key}:0">Open in {first}</a> · <a href="edit:{key}:menu">Open in…</a>'
        )

    def _format_links(self) -> str:
        lines = ["Saved prepped linear outputs:"]
        for key, label in (
            ("prepped_tif", "16-bit prepped TIFF"),
            ("prepped_fits", "32-bit prepped FITS"),
        ):
            path = self._output_files.get(key)
            if path is not None:
                lines.append(
                    f"• <b>{escape(path.name)}</b> ({label}) — "
                    f'<a href="reveal:{key}">Show in file manager</a> · '
                    f"{self._editor_links(key)}"
                )
        return "<br>".join(lines)

    def _finished(self, *_args) -> None:
        self._read()
        if self._buffer:
            self.handle_line(self._buffer.decode(errors="replace"))
            self._buffer = b""
        self.meter.finish()
        if self.result is None:
            self.status.setText(self._error or "Linear pre-processing stopped without a result.")
        self._process = None
        self._update_buttons()

    def _link_clicked(self, target: str) -> None:
        if target.startswith("reveal:"):
            path = self._output_files.get(target.split(":", 1)[1])
            if path is not None:
                reveal_in_file_manager(path)
        elif target.startswith("edit:"):
            parts = target.split(":")
            if len(parts) != 3:
                return
            _, key, choice = parts
            path = self._output_files.get(key)
            if path is None:
                return
            if choice == "default":
                open_in_external_editor(path, None)
            elif choice == "menu":
                self._open_editor_menu(key, path)
            elif choice.isdigit():
                editors = self._editors.get(key, [])
                index = int(choice)
                if 0 <= index < len(editors):
                    open_in_external_editor(path, editors[index])

    def _open_editor_menu(self, key: str, path: Path) -> None:
        menu = QMenu(self)
        for editor in self._editors.get(key, []):
            action = menu.addAction(f"Open in {editor.name}")
            action.triggered.connect(
                lambda _checked=False, p=path, ed=editor: open_in_external_editor(p, ed)
            )
        if self._editors.get(key):
            menu.addSeparator()
        default_action = menu.addAction("System default app")
        default_action.triggered.connect(
            lambda _checked=False, p=path: open_in_external_editor(p, None)
        )
        menu.exec(QCursor.pos())

    def launch_checklist(self) -> None:
        launch_checklist_process(self.subject_key, prepped=True)
