"""Finish: the automatic finish for the subject, every value on a slider, then export."""

from __future__ import annotations

import json
from dataclasses import dataclass
from html import escape
from pathlib import Path

import numpy as np
from PySide6.QtCore import QProcess, Qt, QTimer
from PySide6.QtGui import QCursor, QImage, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from simplestax.finish import FinishSettings, Measurements, auto_settings, finish, measure, sample
from simplestax.output import read_fits
from simplestax.stacking import engine_command, parse_engine_line
from simplestax.stages import Stage
from simplestax.ui.checklist_window import launch_checklist_process
from simplestax.ui.widgets import (
    ExternalEditor,
    ImageViewerDialog,
    ProgressMeter,
    ZoomablePreview,
    detect_external_editors,
    mark_next_step,
    open_in_external_editor,
    reveal_in_file_manager,
)

PREVIEW_PIXELS = 1_200_000
PREVIEW_WIDTH = 720


@dataclass(frozen=True)
class Control:
    name: str
    label: str
    low: float
    high: float
    step: float
    tip: str


# In the order the chain applies them.
CONTROLS = (
    Control(
        "black_sigmas",
        "Black point",
        0.5,
        6.0,
        0.1,
        "How far below the sky the black point sits, in units of sky noise. Lower clips more of "
        "the background noise to black; higher keeps faint detail at the cost of a greyer sky.",
    ),
    Control(
        "white",
        "White point",
        99.0,
        100.0,
        0.01,
        "Brightness percentile that becomes pure white. Lower brightens the subject and lets more "
        "star cores saturate; 100 keeps every star core.",
    ),
    Control(
        "colour_balance",
        "Star colour balance",
        0.0,
        1.0,
        0.05,
        "Balances the colour so stars average out white. 0 keeps the camera's white balance.",
    ),
    Control(
        "background",
        "Sky brightness",
        0.0,
        0.5,
        0.01,
        "Where the stretch puts the sky background on the display scale. 0.00 keeps tones linear "
        "(best for bright planets and the Moon); higher stretches faint deep-sky detail.",
    ),
    Control(
        "chroma_nr",
        "Colour noise reduction",
        0.0,
        8.0,
        0.1,
        "Smooths colour speckle, keeping brightness detail sharp. The value is a blur radius in "
        "pixels of the full-size image.",
    ),
    Control(
        "saturation",
        "Saturation",
        0.0,
        2.5,
        0.05,
        "Colour strength after the stretch. 1 leaves it as it is.",
    ),
    Control(
        "scnr",
        "Green removal (SCNR)",
        0.0,
        1.0,
        0.05,
        "Pulls green down to the average of red and blue wherever it sticks out. Almost nothing "
        "in deep sky is green, so a green tint is a cast. Automatic strength comes from how much "
        "green the image shows.",
    ),
    Control(
        "sharpen",
        "Sharpening",
        0.0,
        4.0,
        0.1,
        "Brings out fine detail by boosting the difference between each pixel and its "
        "surroundings. Planets are sharpened automatically; deep sky starts at 0 because it "
        "would sharpen the noise.",
    ),
)


def to_qimage(display: np.ndarray) -> QImage:
    pixels = (np.clip(display, 0, 1) * 255 + 0.5).astype(np.uint8).transpose(1, 2, 0)
    pixels = np.ascontiguousarray(pixels)
    h, w, _ = pixels.shape
    return QImage(pixels.data, w, h, 3 * w, QImage.Format.Format_RGB888).copy()


class FinishPage(QWidget):
    def __init__(self) -> None:
        super().__init__()
        self.stack: dict | None = None
        self.subject_key = ""
        self.measurements: Measurements | None = None
        self.auto: FinishSettings | None = None
        self.result: dict | None = None
        self._output_files: dict[str, Path] = {}
        self._editors: dict[str, list[ExternalEditor]] = {}
        self._small: np.ndarray | None = None
        self._scale = 1
        self._process: QProcess | None = None
        self._buffer = b""
        self._error = ""

        heading = QLabel(f"<h2>{Stage.FINISH.title}</h2><p>{Stage.FINISH.blurb}</p>")
        heading.setWordWrap(True)
        self.summary = QLabel("Stack an image first; it opens here with an automatic finish.")
        self.summary.setWordWrap(True)
        self.preview = ZoomablePreview()
        self.preview.setMinimumWidth(PREVIEW_WIDTH)

        form = QFormLayout()
        self.sliders: dict[str, QSlider] = {}
        self.values: dict[str, QLabel] = {}
        for control in CONTROLS:
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(0, round((control.high - control.low) / control.step))
            slider.setToolTip(control.tip)
            slider.valueChanged.connect(self._changed)
            value = QLabel()
            value.setMinimumWidth(48)
            row = QHBoxLayout()
            row.addWidget(slider, 1)
            row.addWidget(value)
            label = QLabel(control.label)
            label.setToolTip(control.tip)
            form.addRow(label, row)
            self.sliders[control.name], self.values[control.name] = slider, value

        self.reset_button = QPushButton("Reset to automatic")
        self.reset_button.setToolTip("Put every slider back to the value chosen for this image.")
        self.reset_button.clicked.connect(self.reset)
        self.export_button = QPushButton("Export")
        self.export_button.setToolTip(
            "Run the finish on the full-size stack and save finished.tif (16-bit) and "
            "finished.png next to it."
        )
        self.export_button.clicked.connect(self.export)
        self.view_button = QPushButton("View full size")
        self.view_button.setToolTip(
            "Open the finished image in a zoomable viewer (scroll to zoom, drag to pan)."
        )
        self.view_button.clicked.connect(self.open_viewer)
        self.open_button = QPushButton("Show in file manager")
        self.open_button.setToolTip("Open the file browser with finished.tif highlighted.")
        self.open_button.clicked.connect(self._open_folder)
        self.linear_prep_button = QPushButton("Edit linear files…")
        self.linear_prep_button.setToolTip(
            "Optional 5-step astro pre-processing for the linear stack before opening an external "
            "editor."
        )
        self.linear_prep_button.clicked.connect(self.open_linear_prep)
        self.checklist_button = QPushButton("Launch checklist")
        self.checklist_button.setToolTip(
            "Open a floating post-processing checklist window (stays open even if you close "
            "SimpleStax)."
        )
        self.checklist_button.clicked.connect(self.launch_checklist)
        self.meter = ProgressMeter()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.status.linkActivated.connect(self._link_clicked)

        self.frame_summary = QLabel()
        self.frame_summary.setWordWrap(True)
        self.frame_summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
            | Qt.TextInteractionFlag.TextSelectableByKeyboard
        )
        self.frame_summary.setToolTip(
            "Actual frame counts used to create this stack (selectable to copy)."
        )
        self.frame_summary.setObjectName("finishFrameSummary")
        self.frame_summary.setStyleSheet(
            "QLabel#finishFrameSummary {"
            "  background-color: #141a24;"
            "  border: 1px solid #283244;"
            "  border-radius: 8px;"
            "  padding: 8px 12px;"
            "  color: #9aa7bd;"
            "  font-size: 12px;"
            "}"
        )
        self.frame_summary.hide()

        self._render_timer = QTimer(self)
        self._render_timer.setSingleShot(True)
        self._render_timer.setInterval(80)
        self._render_timer.timeout.connect(self.render)

        controls = QVBoxLayout()
        controls.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addWidget(self.reset_button)
        buttons.addStretch()
        buttons.addWidget(self.export_button)
        buttons.addWidget(self.view_button)
        buttons.addWidget(self.open_button)
        controls.addLayout(buttons)
        linear_buttons = QHBoxLayout()
        linear_buttons.addWidget(self.linear_prep_button)
        linear_buttons.addWidget(self.checklist_button)
        linear_buttons.addStretch()
        controls.addLayout(linear_buttons)
        controls.addWidget(self.meter)
        controls.addWidget(self.status)
        controls.addStretch()
        controls.addWidget(self.frame_summary)
        body = QHBoxLayout()
        body.addWidget(self.preview, 3)
        body.addLayout(controls, 2)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(self.summary)
        layout.addLayout(body, 1)
        self._update_buttons()

    def set_stack(self, result: dict, subject_key: str) -> None:
        """Open a stack's linear FITS and choose the automatic settings for it."""
        self.stack, self.subject_key, self.result = result, subject_key, None
        self._output_files, self._editors = {}, {}
        self.status.setText("")
        self.meter.set_fraction(0.1, "reading the stack")
        QApplication.processEvents()
        try:
            rgb = read_fits(Path(result["fits"]))
            self._small, self._scale = sample(rgb, PREVIEW_PIXELS)
            self.meter.set_fraction(0.5, "measuring sky, stars and colour")
            QApplication.processEvents()
            self.measurements = measure(rgb)
            self.auto = auto_settings(rgb, self.measurements, subject_key)
        except (OSError, ValueError) as error:
            self.stack = self._small = self.measurements = self.auto = None
            self.frame_summary.hide()
            self.status.setText(f"Couldn't open the stack: {error}")
            self.meter.finish()
            self._update_buttons()
            return
        self.meter.finish()
        self.preview.clear()
        self.summary.setText(f"Finishing <b>{Path(result['fits']).parent}</b>.")
        self._update_frame_summary(result)
        self.reset()

    def _update_frame_summary(self, result: dict) -> None:
        counts = result.get("frame_counts")
        if isinstance(counts, dict):
            used = int(counts.get("lights_used", 0))
            total = int(counts.get("lights_total", used))
            darks = int(counts.get("darks", 0))
            flats = int(counts.get("flats", 0))
            bias = int(counts.get("bias", 0))
            lights_str = (
                f"{used} of {total} lights" if total and used != total else f"{used} lights"
            )
            pct = counts.get("stack_percent")
            if pct is not None:
                lights_str += f" ({pct}% kept)"
            parts = [lights_str, f"{darks} darks", f"{flats} flats", f"{bias} bias"]
            self.frame_summary.setText(", ".join(parts) + ".")
            self.frame_summary.show()
            return
        if "stacked" in result:
            if result.get("engine") == "planetary":
                pct = result.get("stack_percent")
                pct_str = f" (sharpest {pct}% kept)" if pct is not None else ""
                self.frame_summary.setText(f"{result['stacked']} video(s){pct_str}.")
            else:
                skipped = len(result.get("skipped", []))
                total = int(result["stacked"]) + skipped
                lights_str = (
                    f"{result['stacked']} of {total} lights"
                    if skipped
                    else f"{result['stacked']} lights"
                )
                self.frame_summary.setText(f"{lights_str}.")
            self.frame_summary.show()
            return
        self.frame_summary.hide()

    def settings(self) -> FinishSettings:
        values = {}
        for control in CONTROLS:
            values[control.name] = control.low + self.sliders[control.name].value() * control.step
        return FinishSettings(**values)

    def apply(self, settings: FinishSettings) -> None:
        for control in CONTROLS:
            slider = self.sliders[control.name]
            slider.blockSignals(True)
            value = min(max(getattr(settings, control.name), control.low), control.high)
            slider.setValue(round((value - control.low) / control.step))
            slider.blockSignals(False)
        self._show_values()

    def reset(self) -> None:
        if self.auto is not None:
            self.apply(self.auto)
            self.render()
        self._update_buttons()

    def _show_values(self) -> None:
        settings = self.settings()
        for control in CONTROLS:
            digits = 2 if control.step < 0.1 else 1
            self.values[control.name].setText(f"{getattr(settings, control.name):.{digits}f}")

    def _changed(self, *_args) -> None:
        self._show_values()
        self._render_timer.start()

    def render(self) -> None:
        if self._small is None or self.measurements is None:
            return
        display = finish(self._small, self.settings(), self.measurements, scale=self._scale)
        pixmap = QPixmap.fromImage(to_qimage(display))
        self.preview.setPixmap(pixmap, preserve_view=True)

    def _update_buttons(self) -> None:
        loaded = self.stack is not None and self._process is None
        self.export_button.setEnabled(loaded)
        self.reset_button.setEnabled(loaded)
        for slider in self.sliders.values():
            slider.setEnabled(loaded)
        self.view_button.setEnabled(self.result is not None)
        self.open_button.setEnabled(self.result is not None)
        self.linear_prep_button.setEnabled(loaded)
        self.checklist_button.setEnabled(loaded)
        mark_next_step(self.export_button, loaded and self.result is None)
        mark_next_step(self.view_button, self.result is not None)

    def export(self) -> None:
        if self.stack is None or self.measurements is None or self._process is not None:
            return
        folder = Path(self.stack["fits"]).parent
        job_path = folder / "finish_job.json"
        job = {
            "fits": self.stack["fits"],
            "output": str(folder),
            "settings": self.settings().to_dict(),
            "measurements": self.measurements.to_dict(),
        }
        job_path.write_text(json.dumps(job, indent=2))
        self.result, self._error, self._buffer = None, "", b""
        self._output_files, self._editors = {}, {}
        self.meter.set_fraction(0, "starting")
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        command = engine_command(job_path, "finish")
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
            self._output_files = self._collect_output_files()
            self._editors = {
                key: detect_external_editors(path)
                for key, path in self._output_files.items()
                if key in {"stack_tif", "stack_fits"}
            }
            self.status.setText(self._format_output_links())

    def _collect_output_files(self) -> dict[str, Path]:
        if not self.result:
            return {}
        tiff = Path(self.result["tiff"])
        png = Path(self.result["png"])
        files: dict[str, Path] = {"finished_tif": tiff, "finished_png": png}
        stack_fits: Path | None = None
        stack_tif: Path | None = None
        if self.stack:
            if "fits" in self.stack:
                stack_fits = Path(self.stack["fits"])
            if "tiff" in self.stack:
                stack_tif = Path(self.stack["tiff"])
            elif stack_fits is not None:
                candidate = stack_fits.with_name("stack.tif")
                if candidate.exists():
                    stack_tif = candidate
        else:
            for key, name in (("stack_tif", "stack.tif"), ("stack_fits", "stack.fits")):
                candidate = tiff.with_name(name)
                if candidate.exists():
                    if key == "stack_tif":
                        stack_tif = candidate
                    else:
                        stack_fits = candidate
        if stack_tif is not None:
            files["stack_tif"] = stack_tif
        if stack_fits is not None:
            files["stack_fits"] = stack_fits
        return files

    def _editor_links(self, key: str) -> str:
        editors = self._editors.get(key, [])
        if not editors:
            return f'<a href="edit:{key}:default">Open in external editor</a>'
        first = escape(editors[0].name)
        return (
            f'<a href="edit:{key}:0">Open in {first}</a> · <a href="edit:{key}:menu">Open in…</a>'
        )

    def _format_output_links(self) -> str:
        lines = ["Saved outputs:"]
        finished_tif = self._output_files.get("finished_tif")
        finished_png = self._output_files.get("finished_png")
        if finished_tif is not None:
            lines.append(
                f"• <b>{escape(finished_tif.name)}</b> (16-bit finished) — "
                '<a href="reveal:finished_tif">Show in file manager</a>'
            )
        if finished_png is not None:
            lines.append(
                f"• <b>{escape(finished_png.name)}</b> (8-bit finished) — "
                '<a href="reveal:finished_png">Show in file manager</a> · '
                '<a href="view">View full size</a>'
            )
        stack_tif = self._output_files.get("stack_tif")
        if stack_tif is not None:
            lines.append(
                f"• <b>{escape(stack_tif.name)}</b> (16-bit linear) — "
                '<a href="reveal:stack_tif">Show in file manager</a> · '
                f"{self._editor_links('stack_tif')}"
            )
        stack_fits = self._output_files.get("stack_fits")
        if stack_fits is not None:
            lines.append(
                f"• <b>{escape(stack_fits.name)}</b> (32-bit linear) — "
                '<a href="reveal:stack_fits">Show in file manager</a> · '
                f"{self._editor_links('stack_fits')}"
            )
        if stack_fits is not None or stack_tif is not None:
            lines.append(
                '• Linear workflow helpers — <a href="linear_prep">Edit linear files…</a> · '
                '<a href="checklist">Launch checklist window</a>'
            )
        return "<br>".join(lines)

    def _finished(self, *_args) -> None:
        self._read()
        if self._buffer:
            self.handle_line(self._buffer.decode(errors="replace"))
            self._buffer = b""
        self.meter.finish()
        if self.result is None:
            self.status.setText(self._error or "The finish engine stopped without a result.")
        self._process = None
        self._update_buttons()

    def _link_clicked(self, target: str) -> None:
        if target == "view":
            self.open_viewer()
        elif target == "reveal":
            self._open_folder()
        elif target == "linear_prep":
            self.open_linear_prep()
        elif target == "checklist":
            self.launch_checklist()
        elif target.startswith("reveal:"):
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

    def open_viewer(self) -> None:
        if not self.result:
            return
        png = Path(self.result["png"])
        tiff = Path(self.result["tiff"])
        dialog = ImageViewerDialog(png if png.exists() else tiff, reveal_path=tiff, parent=self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.exec()

    def open_linear_prep(self) -> None:
        if self.stack is None or self.measurements is None:
            return
        from simplestax.ui.linear_prep_dialog import LinearPrepDialog

        dialog = LinearPrepDialog(
            Path(self.stack["fits"]),
            self.subject_key,
            self.measurements,
            small_rgb=self._small,
            parent=self,
        )
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.exec()

    def launch_checklist(self) -> None:
        launch_checklist_process(self.subject_key, prepped=False)

    def _open_folder(self) -> None:
        if self.result:
            reveal_in_file_manager(Path(self.result["tiff"]))
