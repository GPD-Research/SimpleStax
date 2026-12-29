"""Calibrate (which nights and calibration frames) and Stack (run the engine, show the result)."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from simplestax.engines import pss
from simplestax.frames import FrameKind
from simplestax.library import Library, Profile, Session
from simplestax.planning import CalibrationPlan, calibration_recommendation_note, shutter_label
from simplestax.settings import Preferences
from simplestax.stacking import (
    CALIBRATION_KINDS,
    DEFAULT_KAPPA,
    StackJob,
    calibration_advice,
    engine_command,
    output_folder,
    parse_engine_line,
    plan_job,
)
from simplestax.stages import Stage
from simplestax.subjects import Engine, Subject
from simplestax.ui.widgets import (
    KeepPercentControl,
    ProgressMeter,
    ZoomablePreview,
    mark_next_step,
)

KIND_USE_TIPS = {
    FrameKind.DARK: "Subtract the master dark: hot pixels, amp glow and the zero level.",
    FrameKind.FLAT: "Divide by the master flat: vignetting and dust shadows.",
    FrameKind.BIAS: "Use the master bias as the zero level for flats (and lights without darks).",
}


def _heading(stage: Stage) -> QLabel:
    label = QLabel(f"<h2>{stage.title}</h2><p>{stage.blurb}</p>")
    label.setWordWrap(True)
    return label


def session_label(session: Session, counts: dict[FrameKind, int]) -> str:
    p = session.profile
    kinds = ", ".join(f"{counts[k]} {k.value}" for k in CALIBRATION_KINDS)
    return (
        f"{session.night}   {p.focal_mm:g} mm f/{p.f_number:g}  {shutter_label(p.exposure_s)}  "
        f"ISO {p.iso}   {session.lights} lights; {kinds}"
    )


@dataclass
class StackSelection:
    library: Library
    subject: str
    sessions: list[Session]
    use: set[FrameKind]


class CalibratePage(QWidget):
    selection_ready = Signal(object)

    def __init__(self, preferences: Preferences) -> None:
        super().__init__()
        self.preferences = preferences
        self.library = Library(preferences.library_root)
        self._subject: Subject | None = None
        self._counts: dict[str, dict[FrameKind, int]] = {}
        self._preferred_subject = ""
        self._preferred_profile: Profile | None = None
        self._camera_label = ""

        self.context_label = QLabel()
        self.context_label.setWordWrap(True)
        self.context_label.setStyleSheet("color: #9aa7bd;")
        self.context_label.hide()

        self.subject_name = QComboBox()
        self.subject_name.setToolTip("The subject whose lights you want to stack.")
        self.sessions = QListWidget()
        self.sessions.setToolTip(
            "Nights with lights of this subject. Tick one or more; each night is calibrated "
            "with its own frames before they are stacked together."
        )
        self.use: dict[FrameKind, QCheckBox] = {}
        use_row = QHBoxLayout()
        for kind in CALIBRATION_KINDS:
            box = QCheckBox(f"Use {kind.value}")
            box.setToolTip(KIND_USE_TIPS[kind])
            box.setChecked(True)
            box.toggled.connect(self._refresh_advice)
            self.use[kind] = box
            use_row.addWidget(box)
        use_row.addStretch()
        self.advice = QLabel()
        self.advice.setWordWrap(True)
        self.next_button = QPushButton("Continue to Stack")
        self.next_button.setToolTip("Take the ticked nights and calibration choices to Stack.")
        self.next_button.clicked.connect(self._continue)

        form = QFormLayout()
        form.addRow("Subject", self.subject_name)
        layout = QVBoxLayout(self)
        layout.addWidget(_heading(Stage.CALIBRATE))
        layout.addWidget(self.context_label)
        layout.addLayout(form)
        layout.addWidget(self.sessions, 1)
        layout.addLayout(use_row)
        layout.addWidget(self.advice)
        layout.addWidget(self.next_button)

        self.subject_name.currentTextChanged.connect(self._load_sessions)
        self.sessions.itemChanged.connect(self._refresh_advice)
        self.refresh()

    def set_subject(self, current: Subject) -> None:
        self._subject = current
        self._refresh_advice()

    def set_import_context(
        self,
        subject_name: str,
        profile: Profile | None = None,
        camera_label: str = "",
    ) -> None:
        """Carry subject, lens/exposure profile, and camera model from Import into Calibrate."""
        self._preferred_subject = subject_name.strip()
        self._preferred_profile = profile
        self._camera_label = camera_label.strip()
        parts = []
        if self._camera_label:
            parts.append(self._camera_label)
        if profile is not None:
            parts.append(f"{profile.focal_mm:g} mm f/{profile.f_number:g}")
        if parts:
            self.context_label.setText(f"Active gear: {' · '.join(parts)}")
            self.context_label.show()
        else:
            self.context_label.hide()

    def showEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.refresh()
        super().showEvent(event)

    def refresh(self) -> None:
        self.library = Library(self.preferences.library_root)
        current = self.subject_name.currentText()
        self.subject_name.blockSignals(True)
        self.subject_name.clear()
        self.subject_name.addItems(self.library.subjects())
        preferred = self._preferred_subject
        index = (
            self.subject_name.findText(preferred, Qt.MatchFlag.MatchFixedString)
            if preferred
            else -1
        )
        if index >= 0:
            self._preferred_subject = ""
        else:
            index = self.subject_name.findText(current, Qt.MatchFlag.MatchFixedString)
        self.subject_name.setCurrentIndex(max(index, 0))
        self.subject_name.blockSignals(False)
        self._load_sessions()

    def _matching_indices(self, sessions: list[Session]) -> set[int]:
        pref = self._preferred_profile
        if pref is None or not sessions:
            return {0} if sessions else set()
        exact = {i for i, s in enumerate(sessions) if s.profile == pref}
        if exact:
            return exact
        lens = {
            i
            for i, s in enumerate(sessions)
            if abs(s.profile.focal_mm - pref.focal_mm) < 0.5
            and abs(s.profile.f_number - pref.f_number) < 0.05
        }
        return lens if lens else {0}

    def _load_sessions(self) -> None:
        subject = self.subject_name.currentText()
        self.sessions.blockSignals(True)
        self.sessions.clear()
        self._counts = {}
        sessions = self.library.sessions(subject) if subject else []
        checked = self._matching_indices(sessions)
        for number, session in enumerate(sessions):
            counts = self.library.counts(session.night, subject, session.profile)
            item = QListWidgetItem(session_label(session, counts))
            item.setData(Qt.ItemDataRole.UserRole, session)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                Qt.CheckState.Checked if number in checked else Qt.CheckState.Unchecked
            )
            self._counts[item.text()] = counts
            self.sessions.addItem(item)
        self.sessions.blockSignals(False)
        self._refresh_advice()

    def checked_sessions(self) -> list[Session]:
        items = [self.sessions.item(row) for row in range(self.sessions.count())]
        return [
            item.data(Qt.ItemDataRole.UserRole)
            for item in items
            if item.checkState() == Qt.CheckState.Checked
        ]

    def available(self) -> dict[FrameKind, int]:
        totals = dict.fromkeys(FrameKind, 0)
        for row in range(self.sessions.count()):
            item = self.sessions.item(row)
            if item.checkState() == Qt.CheckState.Checked:
                for kind, n in self._counts[item.text()].items():
                    totals[kind] += n
        return totals

    def chosen_use(self) -> set[FrameKind]:
        available = self.available()
        return {k for k, box in self.use.items() if box.isChecked() and available[k]}

    def _refresh_advice(self, *_args) -> None:
        available = self.available()
        for kind, box in self.use.items():
            box.setEnabled(available[kind] > 0)
        sessions = self.checked_sessions()
        if not sessions:
            self.advice.setText("Import lights with a subject name first, then tick a night.")
        else:
            lines = calibration_advice(available, self.chosen_use())
            if self._subject is not None:
                lights = sum(s.lights for s in sessions)
                lines.append(calibration_recommendation_note(self._subject, lights))
            self.advice.setText("<br>".join(lines))
        self.next_button.setEnabled(bool(sessions))
        mark_next_step(self.next_button, bool(sessions))

    def _continue(self) -> None:
        sessions = self.checked_sessions()
        if sessions:
            subject = self.subject_name.currentText()
            self.selection_ready.emit(
                StackSelection(self.library, subject, sessions, self.chosen_use())
            )


STACK_GREEN = "#4ade80"
STACK_YELLOW = "#facc15"
STACK_RED = "#f87171"
STACK_MUTED = "#9aa7bd"


def stack_kept_color(kept: int, recommended: int) -> str:
    """Traffic-light color comparing kept light frames against Shoot's recommendation."""
    if recommended <= 0:
        return STACK_MUTED
    if kept >= recommended:
        return STACK_GREEN
    if kept >= 0.90 * recommended:
        return STACK_YELLOW
    return STACK_RED


class StackPage(QWidget):
    """Runs the deep-sky engine in its own process and shows its progress and result."""

    stacked = Signal(dict)
    finish_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.selection: StackSelection | None = None
        self.result: dict | None = None
        self._process: QProcess | None = None
        self._buffer = b""
        self._error = ""

        self.summary = QLabel("Pick the nights to stack on the Calibrate step.")
        self.summary.setWordWrap(True)
        self.keep_percent = KeepPercentControl(default=100)
        self.keep_percent.setToolTip(
            "Percentage of the sharpest frames to stack (1–100%). Deep-sky defaults to 100%; "
            "lunar/planetary lucky imaging defaults to 10%. Raise or lower to compare test renders."
        )
        self.kappa = QDoubleSpinBox(minimum=1.5, maximum=6.0, value=DEFAULT_KAPPA, singleStep=0.5)
        self.kappa.setToolTip(
            "Outlier rejection: a pixel is dropped from one frame when it is this many standard "
            "deviations away from the other frames (satellites, planes, hot pixels). Lower "
            "rejects more."
        )
        self.flatten = QCheckBox("Remove light-pollution gradient")
        self.flatten.setChecked(True)
        self.flatten.setToolTip(
            "Fit a smooth surface to the sky background of each colour, with stars and the "
            "subject left out, and subtract it. Takes out skyglow brightening toward the horizon "
            "and leaves the background neutral grey."
        )
        self.run_button = QPushButton("Stack")
        self.run_button.setToolTip("Calibrate, register and stack the lights.")
        self.run_button.clicked.connect(self.start)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Stop the stack that is running.")
        self.cancel_button.clicked.connect(self.cancel)
        self.cancel_button.setEnabled(False)
        self.open_button = QPushButton("Open folder")
        self.open_button.setToolTip("Show the stacked FITS and TIFF in the file manager.")
        self.open_button.clicked.connect(self._open_folder)
        self.open_button.setEnabled(False)
        self.finish_button = QPushButton("Continue to Finish")
        self.finish_button.setToolTip(
            "Open the stack in Finish for the automatic finish and export."
        )
        self.finish_button.clicked.connect(self.finish_requested)
        self.install_button = QPushButton("Install PSS")
        self.install_button.setToolTip(
            "Download PlanetarySystemStacker, the planetary stacking engine, into its own Python "
            "environment under ~/.local/share/simplestax. Needs an internet connection; "
            "about 300 MB."
        )
        self.install_button.clicked.connect(self.install_pss)
        self.install_button.setVisible(False)
        self.meter = ProgressMeter()
        self.status = QLabel()
        self.status.setWordWrap(True)
        self.preview = ZoomablePreview()

        form = self.form = QFormLayout()
        form.addRow("Keep sharpest", self.keep_percent)
        form.addRow("Rejection (sigma)", self.kappa)
        form.addRow("", self.flatten)
        buttons = QHBoxLayout()
        buttons.addWidget(self.run_button)
        buttons.addWidget(self.cancel_button)
        buttons.addWidget(self.install_button)
        buttons.addStretch()
        buttons.addWidget(self.open_button)
        buttons.addWidget(self.finish_button)
        self._last_job: StackJob | None = None
        self._recommended_lights = 0
        self._keep_color = STACK_MUTED
        self.plan_badge = QLabel()
        self.plan_badge.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        self.plan_badge.setStyleSheet(
            "background-color: #141a24; border: 1px solid #283244; "
            "border-radius: 8px; padding: 6px 12px; color: #9aa7bd;"
        )
        self.plan_badge.hide()

        header_row = QHBoxLayout()
        header_row.addWidget(_heading(Stage.STACK), 1)
        header_row.addWidget(self.plan_badge, 0, Qt.AlignmentFlag.AlignTop)

        layout = QVBoxLayout(self)
        layout.addLayout(header_row)
        layout.addWidget(self.summary)
        layout.addLayout(form)
        layout.addLayout(buttons)
        layout.addWidget(self.meter)
        layout.addWidget(self.status)
        layout.addWidget(self.preview, 1)
        self._engine: Engine = Engine.DEEP_SKY
        self._workflow = ""
        self._pss: str | None = None
        self._installing = False
        self.keep_percent.valueChanged.connect(self._update_keep_quality)
        self._update_buttons()
        self._update_keep_quality()

    def set_subject(self, subject: Subject) -> None:
        self._engine = subject.engine
        self._workflow = subject.key
        self.form.setRowVisible(0, self._engine in (Engine.DEEP_SKY, Engine.PLANETARY))
        for row in range(1, self.form.rowCount()):
            self.form.setRowVisible(row, self._engine is Engine.DEEP_SKY)
        if self._engine is Engine.PLANETARY:
            self.keep_percent.setValue(pss.STACK_PERCENT)
        elif self._engine is Engine.DEEP_SKY:
            self.keep_percent.setValue(100)
        if self._engine is Engine.PLANETARY:
            tip = (
                "Stack each video with PlanetarySystemStacker: rank the frames, keep the sharpest "
                "percentage and align them patch by patch."
            )
        elif self._engine is Engine.LUNAR_HDR:
            tip = (
                "Align the exposure-bracketed RAWs on the Moon, scale by EXIF exposure and merge "
                "unsaturated highlights into a 32-bit linear HDR stack."
            )
        else:
            tip = "Calibrate, register and stack the lights."
        self.run_button.setToolTip(tip)
        self._pss = pss.find_executable() if self._engine is Engine.PLANETARY else None
        if self._engine is Engine.PLANETARY and self._pss is None and self._process is None:
            self.status.setText(
                "Planetary stacking runs on PlanetarySystemStacker (PSS), which isn't installed "
                "yet. Install PSS sets it up in its own folder; it doesn't touch the rest of "
                "the system."
            )
        elif self._process is None and self.result is None:
            self.status.setText("")
        self._update_buttons()
        self._update_keep_quality()

    def set_plan(self, plan: CalibrationPlan | None) -> None:
        self._recommended_lights = plan.lights if plan is not None else 0
        self._update_keep_quality()

    def kept_light_count(self) -> int:
        if self.selection is None:
            return 0
        total = sum(s.lights for s in self.selection.sessions)
        if total <= 0:
            return 0
        return max(1, round(total * self.keep_percent.value() / 100))

    def keep_quality_color(self) -> str:
        return self._keep_color

    def _update_keep_quality(self) -> None:
        rec = self._recommended_lights
        if rec <= 0:
            self._keep_color = STACK_MUTED
            self.plan_badge.hide()
            return
        if self.selection is not None and self._engine is Engine.DEEP_SKY:
            total = sum(s.lights for s in self.selection.sessions)
            kept = self.kept_light_count()
            color = stack_kept_color(kept, rec)
            self._keep_color = color
            self.plan_badge.setText(
                f"Keeping <b style='color:{color};'>{kept}</b> of {total} lights "
                f"· Shoot rec: <b>{rec}</b>"
            )
            self.plan_badge.setStyleSheet(
                f"background-color: #141a24; border: 1px solid {color}; "
                "border-radius: 8px; padding: 6px 12px; color: #cbd5e1;"
            )
        else:
            self._keep_color = STACK_MUTED
            self.plan_badge.setText(f"Shoot rec: <b>{rec}</b> lights")
            self.plan_badge.setStyleSheet(
                "background-color: #141a24; border: 1px solid #283244; "
                "border-radius: 8px; padding: 6px 12px; color: #9aa7bd;"
            )
        self.plan_badge.show()

    def set_selection(self, selection: StackSelection) -> None:
        self.selection = selection
        lights = sum(s.lights for s in selection.sessions)
        nights = ", ".join(s.night for s in selection.sessions)
        used = ", ".join(k.value for k in CALIBRATION_KINDS if k in selection.use) or "none"
        self.summary.setText(
            f"<b>{selection.subject}</b>: {lights} lights from {nights}. Calibration: {used}."
        )
        self._update_buttons()
        self._update_keep_quality()

    def _update_buttons(self) -> None:
        running = self._process is not None
        missing = self._engine is Engine.PLANETARY and self._pss is None
        ready = self.selection is not None and not missing and not running
        self.run_button.setEnabled(ready)
        self.install_button.setVisible(missing)
        self.install_button.setEnabled(missing and not running)
        mark_next_step(self.install_button, missing and not running)
        self.cancel_button.setEnabled(running)
        mark_next_step(self.run_button, ready and self.result is None)
        self.finish_button.setEnabled(self.result is not None and not running)
        mark_next_step(self.finish_button, self.result is not None and not running)

    def start(self) -> None:
        selection = self.selection
        if selection is None or self._process is not None:
            return
        out = output_folder(selection.library.root, selection.subject)
        job = plan_job(
            selection.library,
            selection.subject,
            selection.sessions,
            selection.use,
            out,
            self.kappa.value(),
            self.flatten.isChecked(),
            stack_percent=self.keep_percent.value(),
        )
        job.workflow = self._workflow
        self._last_job = job
        out.mkdir(parents=True, exist_ok=True)
        job_path = out / "job.json"
        job_path.write_text(job.to_json())
        self.result, self._error, self._buffer = None, "", b""
        self.preview.clear()
        self.status.setText("")
        self.meter.set_fraction(0, "starting")
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        engine_name = {
            Engine.PLANETARY: "planetary",
            Engine.LUNAR_HDR: "lunar_hdr",
            Engine.DEEP_SKY: "deepsky",
        }[self._engine]
        command = engine_command(job_path, engine_name)
        self._process = process
        self._update_buttons()
        process.start(command[0], command[1:])

    def install_pss(self) -> None:
        if self._process is not None:
            return
        self._installing, self._error, self._buffer = True, "", b""
        self.status.setText("")
        self.meter.set_fraction(0, "starting")
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        command = engine_command(Path("-"), "pss-install")[:-1]
        self._process = process
        self._update_buttons()
        process.start(command[0], command[1:])

    def cancel(self) -> None:
        if self._process is not None:
            self._error = "Cancelled."
            self._process.kill()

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
        elif "result" in message and self._installing:
            self._pss = message["result"].get("pss")
            self.status.setText("PSS is installed. Stack the videos next.")
        elif "result" in message:
            self.show_result(message["result"])

    def show_result(self, result: dict) -> None:
        if (
            "frame_counts" not in result
            and self._last_job is not None
            and result.get("engine") != "planetary"
        ):
            job = self._last_job
            total_lights = job.light_count
            used_lights = int(result.get("stacked", total_lights))
            actual_pct = (
                round(100 * used_lights / total_lights)
                if total_lights > 0 and used_lights != total_lights
                else None
            )
            result = {
                **result,
                "frame_counts": {
                    "lights_used": used_lights,
                    "lights_total": total_lights,
                    "darks": sum(len(g.darks) for g in job.groups),
                    "flats": sum(len(g.flats) for g in job.groups),
                    "bias": sum(len(g.bias) for g in job.groups),
                    "stack_percent": actual_pct,
                },
            }
        self.result = result
        if result.get("engine") == "planetary":
            lines = [
                f"Stacked {result['stacked']} video(s) with PSS, keeping the sharpest "
                f"{result['stack_percent']}% of frames.",
                f"Saved {result['fits']} and {Path(result['tiff']).name}.",
            ]
        elif result.get("engine") == "lunar_hdr":
            lines = [
                f"Merged {result['stacked']} bracketed frame(s) ({result['ev_span']:g} EV span) "
                "into a linear HDR stack.",
                f"Saved {result['fits']} and {Path(result['tiff']).name}.",
            ]
        else:
            pct = result.get("stack_percent")
            keep_note = f" (sharpest {pct}%)" if pct is not None and pct < 100 else ""
            lines = [
                f"Stacked {result['stacked']} lights{keep_note}; {result['rejected_percent']}% "
                "of samples rejected as outliers.",
                f"Saved {result['fits']} and {Path(result['tiff']).name}.",
            ]
        skipped = result.get("skipped", [])
        cutoff = [item for item in skipped if "below sharpest " in item[1]]
        other = [item for item in skipped if "below sharpest " not in item[1]]
        if cutoff:
            lines.append(f"Dropped {len(cutoff)} frame(s) {cutoff[0][1]}.")
        for name, why in other[:5]:
            lines.append(f"Skipped {name}: {why}")
        if len(other) > 5:
            lines.append(f"… and {len(other) - 5} more skipped.")
        self.status.setText("<br>".join(lines))
        pixmap = QPixmap(result["preview"])
        if not pixmap.isNull():
            self.preview.setPixmap(pixmap)
        self.open_button.setEnabled(True)
        self._update_buttons()
        self.stacked.emit(result)

    def _finished(self, *_args) -> None:
        self._read()
        if self._buffer:
            self.handle_line(self._buffer.decode(errors="replace"))
            self._buffer = b""
        self.meter.finish()
        if self._installing:
            if self._pss is None:
                self.status.setText(self._error or "Installing PSS stopped without finishing.")
        elif self.result is None:
            self.status.setText(self._error or "The stacking engine stopped without a result.")
        self._process, self._installing = None, False
        self._update_buttons()

    def _open_folder(self) -> None:
        if self.result:
            QDesktopServices.openUrl(QUrl.fromLocalFile(str(Path(self.result["fits"]).parent)))
