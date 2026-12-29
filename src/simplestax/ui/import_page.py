from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QEventLoop, Qt, QThread, Signal
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from simplestax.frames import FrameInfo, FrameKind, parse_number, read_info
from simplestax.library import ImportItem, ImportResult, Library, Profile
from simplestax.planning import (
    SHUTTER_STEPS_S,
    CalibrationPlan,
    calibration_recommendation_note,
    shutter_label,
)
from simplestax.settings import Preferences
from simplestax.stages import Stage
from simplestax.subjects import SUBJECTS, Engine, Subject
from simplestax.ui.frame_picker import FramePicker
from simplestax.ui.widgets import ProgressMeter, mark_next_step

KIND_TIPS = {
    FrameKind.LIGHT: "Pick the photos of the target. They are renamed with the subject and the "
    "night, and filed under this lens and exposure.",
    FrameKind.DARK: "Pick the lens-cap-on frames shot at the same exposure and ISO as the "
    "lights, on the same night (the sensor's temperature has to match).",
    FrameKind.FLAT: "Pick the evenly lit frames shot with the same lens, aperture and focus as "
    "the lights. They map vignetting and dust.",
    FrameKind.BIAS: "Pick the lens-cap-on frames at the fastest shutter speed and the lights' "
    "ISO. They can be reused for months.",
}


def parse_exposure(text: str) -> float | None:
    return parse_number(text.replace("″", "").replace('"', "").removesuffix("s").strip())


COUNT_GREEN = "#4ade80"
COUNT_YELLOW = "#facc15"
COUNT_RED = "#f87171"
COUNT_MUTED = "#64748b"


def import_count_color(actual: int, recommended: int) -> str:
    """Traffic-light color for imported frame count vs. Shoot recommendation."""
    if recommended <= 0:
        return COUNT_GREEN if actual > 0 else COUNT_MUTED
    ratio = actual / recommended
    if ratio >= 0.90:
        return COUNT_GREEN
    if ratio >= 0.75:
        return COUNT_YELLOW
    return COUNT_RED


class FrameCountCard(QFrame):
    """Large scaling numerator over small inset /recommended denominator for one frame kind."""

    def __init__(self, title: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("importCountCard")
        self.setMinimumHeight(96)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setStyleSheet(
            "QFrame#importCountCard {"
            "  background-color: #141a24;"
            "  border: 1px solid #283244;"
            "  border-radius: 10px;"
            "}"
        )
        self._color = COUNT_MUTED
        self.title_label = QLabel(title.upper())
        self.title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.title_label.setStyleSheet(
            "color: #8b9bb4; font-size: 11px; font-weight: 600; letter-spacing: 0.8px;"
        )
        self.count_label = QLabel("0")
        self.count_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignBottom)
        self.rec_label = QLabel("/ 0")
        self.rec_label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignBottom)
        self.rec_label.setStyleSheet("color: #8b9bb4; font-size: 13px; font-weight: 600;")

        numbers = QHBoxLayout()
        numbers.setContentsMargins(0, 0, 0, 0)
        numbers.setSpacing(4)
        numbers.addStretch(1)
        numbers.addWidget(self.count_label, 0, Qt.AlignmentFlag.AlignBottom)
        numbers.addWidget(self.rec_label, 0, Qt.AlignmentFlag.AlignBottom)
        numbers.addStretch(1)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(4)
        layout.addWidget(self.title_label)
        layout.addLayout(numbers, 1)
        self._apply_font_scale()

    def set_counts(self, actual: int, recommended: int) -> None:
        self._color = import_count_color(actual, recommended)
        self.count_label.setText(str(actual))
        self.rec_label.setText(f"/ {recommended}" if recommended > 0 else "/ —")
        self._apply_font_scale()

    def current_color(self) -> str:
        return self._color

    def _apply_font_scale(self) -> None:
        px = max(26, min(58, int(min(self.width() * 0.28, max(self.height() - 32, 48) * 0.62))))
        self.count_label.setStyleSheet(
            f"color: {self._color}; font-size: {px}px; font-weight: 700; line-height: 1.0;"
        )

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        self._apply_font_scale()


class ImportWorker(QThread):
    progress = Signal(int, int, str)
    result_ready = Signal(object)

    def __init__(
        self, library: Library, items: list[ImportItem], profile: Profile, move: bool
    ) -> None:
        super().__init__()
        self.library, self.items, self.profile, self.move = library, items, profile, move

    def run(self) -> None:
        result = self.library.import_frames(self.items, self.profile, self.move, self.progress.emit)
        self.result_ready.emit(result)


class ImportPage(QWidget):
    """A shot profile, a subject, and one button per frame kind that files the picked frames."""

    camera_seen = Signal(str)
    continue_to_stack = Signal(str)  # emitted with target name in simplified lights-only mode

    def __init__(self, preferences: Preferences) -> None:
        super().__init__()
        self.preferences = preferences
        self.library = Library(preferences.library_root)
        self._subject: Subject | None = None
        self._plan: CalibrationPlan | None = None
        self._advanced = False
        self._worker: ImportWorker | None = None
        self._planning = False
        self._plan_target = ""

        self.root = QLineEdit(str(self.library.root), readOnly=True)
        self.root.setToolTip("The folder SimpleStax files frames into, one sub-folder per night.")
        choose = QPushButton("Choose…")
        choose.setToolTip("Pick a different library folder.")
        choose.clicked.connect(self._choose_root)
        root_row = QHBoxLayout()
        root_row.addWidget(self.root, 1)
        root_row.addWidget(choose)

        self.focal = QDoubleSpinBox(minimum=1, maximum=5000, value=55, suffix=" mm")
        self.focal.setDecimals(1)
        self.focal.setToolTip("Focal length the lights and flats were shot at.")
        self.f_number = QDoubleSpinBox(minimum=0.7, maximum=64, value=1.8, singleStep=0.1)
        self.f_number.setToolTip("Aperture the lights and flats were shot at.")
        self.exposure = QComboBox(editable=True)
        self.exposure.addItems([shutter_label(step) for step in SHUTTER_STEPS_S])
        self.exposure.setCurrentText(shutter_label(3.2))
        self.exposure.setToolTip(
            "Shutter speed of the lights (and darks). Pick a step or type one, e.g. 1/500 or 3.2."
        )
        self.iso = QSpinBox(minimum=50, maximum=409600, value=1600, singleStep=100)
        self.iso.setToolTip("ISO of the lights; darks and bias must match it.")
        self.subject_name = QComboBox(editable=True)
        self.subject_name.lineEdit().setPlaceholderText("m42, Andromeda…")
        self.subject_name.setToolTip(
            "What the lights show. Added to their file names, and used later to pick what to stack."
        )
        self.move = QCheckBox("Move files instead of copying")
        self.move.setToolTip("Off: the originals stay where they are. On: they are moved.")

        profile_box = QGroupBox("Shot profile")
        form = QFormLayout(profile_box)
        form.addRow("Library", root_row)
        form.addRow("Focal length", self.focal)
        form.addRow("Aperture f/", self.f_number)
        form.addRow("Exposure", self.exposure)
        form.addRow("ISO", self.iso)
        form.addRow("Subject", self.subject_name)
        form.addRow("", self.move)

        self.buttons: dict[FrameKind, QPushButton] = {}
        button_row = QHBoxLayout()
        for kind in FrameKind:
            button = QPushButton(f"Select {kind.value}…")
            button.setToolTip(KIND_TIPS[kind])
            button.clicked.connect(lambda _=False, k=kind: self._pick(k))
            self.buttons[kind] = button
            button_row.addWidget(button)

        self.status = QLabel(wordWrap=True)
        self.recommendation = QLabel(wordWrap=True)
        self.report = QLabel(wordWrap=True)
        self.continue_button = QPushButton("Continue to Stack")
        self.continue_button.setToolTip(
            "Go straight to Stack with the imported lights (no calibration needed in simple mode)."
        )
        self.continue_button.clicked.connect(
            lambda: self.continue_to_stack.emit(self.subject_name.currentText().strip())
        )
        self.continue_button.hide()
        self.meter = ProgressMeter()

        self.count_cards: dict[FrameKind, FrameCountCard] = {}
        cards_row = QHBoxLayout()
        cards_row.setSpacing(12)
        for kind, label in (
            (FrameKind.LIGHT, "Lights"),
            (FrameKind.DARK, "Darks"),
            (FrameKind.FLAT, "Flats"),
            (FrameKind.BIAS, "Bias"),
        ):
            card = FrameCountCard(label)
            card.setToolTip(f"Imported {label.lower()} vs. Shoot stage recommendation.")
            self.count_cards[kind] = card
            cards_row.addWidget(card, 1)

        heading = QLabel(f"<h2>{Stage.IMPORT.title}</h2><p>{Stage.IMPORT.blurb}</p>")
        heading.setWordWrap(True)
        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addWidget(profile_box)
        layout.addLayout(button_row)
        layout.addWidget(self.continue_button)
        layout.addWidget(self.meter)
        layout.addWidget(self.status)
        layout.addWidget(self.recommendation)
        layout.addWidget(self.report)
        layout.addLayout(cards_row, 1)

        for box in (self.focal, self.f_number, self.iso):
            box.valueChanged.connect(self.refresh)
        self.exposure.currentTextChanged.connect(self.refresh)
        self.subject_name.currentTextChanged.connect(self.refresh)
        self._load_subjects()

    def profile(self) -> Profile | None:
        exposure = parse_exposure(self.exposure.currentText())
        if exposure is None:
            return None
        return Profile(self.focal.value(), self.f_number.value(), exposure, self.iso.value())

    def set_subject(self, subject: Subject) -> None:
        self._subject = subject
        auto_names = {
            item.name for item in SUBJECTS if item.engine in (Engine.PLANETARY, Engine.LUNAR_HDR)
        }
        current = self.subject_name.currentText().strip()
        if subject.engine in (Engine.PLANETARY, Engine.LUNAR_HDR):
            if not current or current in auto_names or current == self._plan_target:
                self.subject_name.setCurrentText(subject.name)
        elif current in auto_names:
            self.subject_name.setCurrentText(self._plan_target)
        self.refresh()

    def set_plan(self, plan: CalibrationPlan | None) -> None:
        self._plan = plan
        self._update_count_cards()

    def set_advanced(self, advanced: bool) -> None:
        self._advanced = advanced
        self.refresh()

    def is_lights_only(self) -> bool:
        return (
            not self._advanced
            and self._subject is not None
            and self._subject.engine in (Engine.PLANETARY, Engine.LUNAR_HDR)
        )

    def apply_target(self, target: str) -> None:
        """Transfer Plan's Target to Import's Subject unless the user already edited it."""
        clean = target.strip()
        auto_names = {
            item.name for item in SUBJECTS if item.engine in (Engine.PLANETARY, Engine.LUNAR_HDR)
        }
        current = self.subject_name.currentText().strip()
        if not current or current == self._plan_target or current in auto_names:
            self.subject_name.setCurrentText(clean)
            self._plan_target = clean
        elif clean != self._plan_target:
            # User typed a custom subject in Import; leave it editable and untouched.
            self._plan_target = clean

    def apply_plan(
        self,
        focal_mm: float,
        f_number: float,
        exposure_s: float | None = None,
        target: str = "",
    ) -> None:
        self.focal.setValue(focal_mm)
        self.f_number.setValue(f_number)
        if exposure_s is not None:
            self.exposure.setCurrentText(shutter_label(exposure_s))
        if target and (self._subject is None or self._subject.engine is Engine.DEEP_SKY):
            self.apply_target(target)

    def needed_kinds(self) -> list[FrameKind]:
        if self.is_lights_only():
            return [FrameKind.LIGHT]
        subject = self._subject
        flags = {
            FrameKind.DARK: subject is None or subject.darks,
            FrameKind.FLAT: subject is None or subject.flats,
            FrameKind.BIAS: subject is None or subject.bias,
        }
        return [FrameKind.LIGHT] + [kind for kind, needed in flags.items() if needed]

    def next_step(self) -> QWidget | None:
        """The control that needs the user before stacking can go ahead, or None when ready."""
        profile = self.profile()
        if profile is None:
            return self.exposure
        name = self.subject_name.currentText().strip()
        if not name:
            return self.subject_name
        night = self.library.latest_night(name, profile)
        if night is None:
            return self.buttons[FrameKind.LIGHT]
        counts = self.library.counts(night, name, profile)
        for kind in self.needed_kinds():
            if not counts[kind]:
                return self.buttons[kind]
        return None

    def refresh(self) -> None:
        needed = set(self.needed_kinds())
        for kind, button in self.buttons.items():
            button.setVisible(kind in needed)
        target = self.next_step()
        for widget in (self.exposure, self.subject_name, *self.buttons.values()):
            mark_next_step(widget, widget is target)
        lights_ready = self.is_lights_only() and target is None
        self.continue_button.setVisible(self.is_lights_only())
        self.continue_button.setEnabled(lights_ready)
        mark_next_step(self.continue_button, lights_ready)
        self.status.setText(self._status_text(target))
        if self._subject is not None:
            lights = self._current_light_count()
            self.recommendation.setText(
                calibration_recommendation_note(self._subject, max(lights, 1))
            )
            self.recommendation.show()
        else:
            self.recommendation.hide()
        self._update_count_cards()

    def _current_counts(self) -> dict[FrameKind, int]:
        profile = self.profile()
        name = self.subject_name.currentText().strip()
        if profile is None or not name:
            return {kind: 0 for kind in FrameKind}
        night = self.library.latest_night(name, profile)
        if night is None:
            return {kind: 0 for kind in FrameKind}
        return self.library.counts(night, name, profile)

    def _update_count_cards(self) -> None:
        counts = self._current_counts()
        plan = self._plan
        recommended = {
            FrameKind.LIGHT: plan.lights if plan is not None else 0,
            FrameKind.DARK: plan.darks if plan is not None else 0,
            FrameKind.FLAT: plan.flats if plan is not None else 0,
            FrameKind.BIAS: plan.bias if plan is not None else 0,
        }
        for kind, card in self.count_cards.items():
            card.set_counts(counts[kind], recommended[kind])

    def _current_light_count(self) -> int:
        return self._current_counts()[FrameKind.LIGHT]

    def _status_text(self, target: QWidget | None) -> str:
        profile = self.profile()
        name = self.subject_name.currentText().strip()
        if profile is None:
            return "Exposure isn't a shutter speed; type one like 1/500 or 3.2."
        if not name:
            return "Type the subject first, so the lights can be named after it."
        night = self.library.latest_night(name, profile)
        if night is None:
            return f"No {name} lights with this profile yet. Select them first."
        counts = self.library.counts(night, name, profile)
        found = ", ".join(f"{counts[kind]} {kind.value}" for kind in self.needed_kinds())
        if target is None:
            step = "stack" if self.is_lights_only() else "calibrate"
            return f"Night of {night}, {name}: {found}. Ready to {step}."
        missing = next(kind for kind, button in self.buttons.items() if button is target)
        return f"Night of {night}, {name}: {found}. Next: select the {missing.value}."

    def _load_subjects(self) -> None:
        text = self.subject_name.currentText()
        self.subject_name.blockSignals(True)
        self.subject_name.clear()
        self.subject_name.addItems(self.library.subjects())
        self.subject_name.setCurrentText(text)
        self.subject_name.blockSignals(False)
        self.refresh()

    def _choose_root(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Library folder", str(self.library.root))
        if folder:
            self.set_root(folder)

    def set_root(self, folder) -> None:
        self.library = Library(folder)
        self.preferences.library_root = self.library.root
        self.root.setText(str(self.library.root))
        self._load_subjects()

    def _pick(self, kind: FrameKind) -> None:
        profile = self.profile()
        if profile is None:
            return
        picker = FramePicker(kind, profile, self.preferences.import_folder, self)
        if picker.exec() == FramePicker.DialogCode.Accepted:
            self.preferences.import_folder = Path(picker.folder.text())
            self.import_paths(kind, picker.selected_paths(), picker.infos)

    def import_paths(
        self, kind: FrameKind, paths, infos: dict[Path, FrameInfo] | None = None
    ) -> None:
        profile = self.profile()
        if profile is None or self._planning or (self._worker and self._worker.isRunning()):
            return
        library = self.library
        self._planning = True
        try:
            known = infos or {}
            path_list = [Path(p) for p in paths]
            total = len(path_list)
            checked = 0

            def _read_with_progress(path: Path) -> FrameInfo:
                nonlocal checked
                checked += 1
                info = known.get(path)
                if info is not None:
                    return info
                if total > 1 and (checked == 1 or checked % 10 == 0 or checked == total):
                    self.meter.set_fraction(
                        checked / total, f"Checking EXIF {checked}/{total} {path.name}"
                    )
                    QApplication.processEvents(QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents)
                return read_info(path)

            items = library.plan_import(
                path_list,
                kind,
                profile,
                self.subject_name.currentText(),
                reader=_read_with_progress,
            )
        except ValueError as error:
            self.meter.finish()
            self.report.setText(str(error))
            return
        finally:
            self._planning = False
        if kind is FrameKind.DARK and items:
            subject_text = self.subject_name.currentText().strip()
            lights_night = library.latest_night(subject_text, profile) if subject_text else None
            if lights_night and any(item.night != lights_night for item in items):
                choice = self.confirm_dark_night(items, lights_night)
                if choice == "cancel":
                    self.meter.finish()
                    return
                if choice == "override":
                    cached = {item.source: item.info for item in items}
                    items = library.plan_import(
                        path_list,
                        kind,
                        profile,
                        subject_text,
                        reader=lambda p: cached.get(p) or read_info(p),
                        night_override=lights_night,
                    )
        flagged = [item for item in items if item.problems]
        if flagged:
            choice = self.confirm(items, flagged)
            if choice == "cancel":
                self.meter.finish()
                return
            if choice == "matching":
                items = [item for item in items if not item.problems]
        if not items:
            self.meter.finish()
            self.report.setText("No frames were imported (all selected frames were skipped).")
            return
        for button in self.buttons.values():
            button.setEnabled(False)
        verb = "Moving" if self.move.isChecked() else "Copying"
        self._worker = ImportWorker(library, items, profile, self.move.isChecked())
        self._worker.progress.connect(
            lambda done, total, name: self.meter.set_fraction(
                done / total if total else 1.0, f"{verb} {done}/{total} {name}".rstrip()
            )
        )
        self._worker.result_ready.connect(self._finished)
        self._worker.start()

    def confirm(self, items: list[ImportItem], flagged: list[ImportItem]) -> str:
        """'all', 'matching' or 'cancel' for a batch where some frames don't fit the profile."""
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Some frames don't match")
        box.setText(f"{len(flagged)} of {len(items)} frames don't match the shot profile.")
        box.setDetailedText(
            "\n".join(f"{item.source.name}: {'; '.join(item.problems)}" for item in flagged)
        )
        everything = box.addButton("Import all", QMessageBox.ButtonRole.AcceptRole)
        matching = box.addButton("Skip those", QMessageBox.ButtonRole.AcceptRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        everything.setToolTip("File every frame anyway.")
        matching.setToolTip("Only file the frames that match the profile.")
        box.exec()
        clicked = box.clickedButton()
        return "all" if clicked is everything else "matching" if clicked is matching else "cancel"

    def confirm_dark_night(self, items: list[ImportItem], lights_night: str) -> str:
        """'override', 'keep', or 'cancel' when darks are dated differently from the lights."""
        dark_nights = ", ".join(sorted({item.night for item in items}))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Dark frames from a different night")
        box.setText(
            f"Your active lights are from {lights_night}, but these darks are dated "
            f"{dark_nights}.\n\n"
            "Darks are temperature-dependent and work best when shot on the same night. "
            "If you are confident the ambient/sensor temperature and camera settings match "
            f"(for example, from a dark library), you can override and attach them to the "
            f"{lights_night} session."
        )
        override = box.addButton(
            f"Use for {lights_night} session", QMessageBox.ButtonRole.AcceptRole
        )
        keep = box.addButton("Keep their own date", QMessageBox.ButtonRole.ActionRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        override.setToolTip(
            "File these darks under the active lights' night so Calibrate uses them."
        )
        keep.setToolTip(
            "File these darks under their EXIF date (they will not match the active lights)."
        )
        box.exec()
        clicked = box.clickedButton()
        return "override" if clicked is override else "keep" if clicked is keep else "cancel"

    def wait_for_import(self) -> None:
        if self._worker:
            self._worker.wait()
        QApplication.processEvents()

    def _finished(self, result: ImportResult) -> None:
        self.meter.finish()
        cameras = [item.info.camera for item in result.imported if item.info.camera]
        if cameras:
            self.camera_seen.emit(cameras[0])
        for button in self.buttons.values():
            button.setEnabled(True)
        lines = [f"Filed {len(result.imported)} frames."] if result.imported else []
        lines += [f"{item.source.name}: {error}" for item, error in result.failed]
        self.report.setText("<br>".join(lines))
        self._load_subjects()
