from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QMainWindow,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from simplestax import __version__
from simplestax.settings import Preferences
from simplestax.stages import Stage, visible_stages
from simplestax.subjects import SUBJECTS, Subject, subject
from simplestax.ui.finish_page import FinishPage
from simplestax.ui.import_page import ImportPage
from simplestax.ui.pages import PlanPage, ShootPage, StagePage
from simplestax.ui.stack_pages import CalibratePage, StackPage, StackSelection
from simplestax.ui.video_page import VideoPage


class MainWindow(QMainWindow):
    """Subject picker on top, the steps down the left, the current step on the right."""

    def __init__(self, preferences: Preferences | None = None) -> None:
        super().__init__()
        self.preferences = preferences or Preferences()
        self.setWindowTitle(f"SimpleStax {__version__}")
        self.resize(960, 640)
        self._syncing_camera = False

        self.subject_box = QComboBox()
        for item in SUBJECTS:
            self.subject_box.addItem(item.name, item.key)
        self.subject_box.setToolTip(
            "What you're photographing. Each subject has its own recommended pipeline."
        )
        self.advanced_box = QCheckBox("Advanced")
        self.advanced_box.setToolTip(
            "Show full planning, calibration (darks/flats/bias), RAW bursts and advanced options."
        )
        self.guided_box = QCheckBox("Guided planning for this subject")
        self.guided_box.setToolTip(
            "Show the Plan and Shoot steps for this subject. Turn off to go straight to Import."
        )

        self.steps = QListWidget()
        self.steps.setObjectName("stageNav")
        self.steps.setFixedWidth(188)
        self.steps.setToolTip("The steps from planning to a stacked image. Click one to open it.")
        self.pages = QStackedWidget()
        self.video_page = VideoPage(self.preferences)
        self.plan_page = PlanPage()
        self.shoot_page = ShootPage()
        self.import_page = ImportPage(self.preferences)
        self.calibrate_page = CalibratePage(self.preferences)
        self.stack_page = StackPage()
        self.finish_page = FinishPage()
        self.page_for: dict[Stage, QWidget] = {
            Stage.VIDEO: self.video_page,
            Stage.PLAN: self.plan_page,
            Stage.SHOOT: self.shoot_page,
            Stage.IMPORT: self.import_page,
            Stage.CALIBRATE: self.calibrate_page,
            Stage.STACK: self.stack_page,
            Stage.FINISH: self.finish_page,
        }
        for stage in Stage:
            self.page_for.setdefault(stage, StagePage(stage))
            self.pages.addWidget(self.page_for[stage])

        top_bar = QWidget()
        top_bar.setObjectName("topBar")
        top = QHBoxLayout(top_bar)
        top.setContentsMargins(12, 8, 12, 8)
        top.setSpacing(10)
        top.addWidget(QLabel("Subject"))
        top.addWidget(self.subject_box)
        top.addStretch()
        top.addWidget(self.advanced_box)
        top.addWidget(self.guided_box)
        body = QHBoxLayout()
        body.setSpacing(12)
        body.addWidget(self.steps)
        body.addWidget(self.pages, 1)
        root = QWidget()
        layout = QVBoxLayout(root)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(12)
        layout.addWidget(top_bar)
        layout.addLayout(body, 1)
        self.setCentralWidget(root)

        self.plan_page.plan_changed.connect(self.shoot_page.set_plan)
        self.plan_page.plan_changed.connect(self.import_page.set_plan)
        self.plan_page.plan_changed.connect(self.stack_page.set_plan)
        self.plan_page.plan_changed.connect(self._plan_to_import)
        self.plan_page.target_changed.connect(self.import_page.apply_target)
        self.plan_page.target_changed.connect(self.shoot_page.set_target)
        self.plan_page.skip_requested.connect(lambda: self.show_stage(Stage.IMPORT))
        self.import_page.camera_seen.connect(self._camera_seen)
        self.import_page.continue_to_stack.connect(self._import_to_stack)
        if self.preferences.camera_model:
            self.plan_page.apply_camera(self.preferences.camera_model)
        self.video_page.stacked.connect(self._stacked)
        self.video_page.finish_requested.connect(lambda: self.show_stage(Stage.FINISH))
        self.calibrate_page.selection_ready.connect(self._to_stack)
        self.stack_page.stacked.connect(self._stacked)
        self.stack_page.finish_requested.connect(lambda: self.show_stage(Stage.FINISH))
        self.steps.currentItemChanged.connect(self._step_selected)
        self.subject_box.currentIndexChanged.connect(self._subject_changed)
        self.advanced_box.toggled.connect(self._advanced_toggled)
        self.guided_box.toggled.connect(self._guided_toggled)

        last = self.preferences.last_subject
        index = self.subject_box.findData(last) if last else 0
        self.subject_box.setCurrentIndex(max(index, 0))
        self._subject_changed()
        if not self.preferences.wizard_on_start:
            self.show_stage(Stage.IMPORT)

    @property
    def subject(self) -> Subject:
        return subject(self.subject_box.currentData())

    @property
    def guided(self) -> bool:
        return self.guided_box.isChecked()

    @property
    def advanced(self) -> bool:
        return self.advanced_box.isChecked()

    def visible_stages(self) -> list[Stage]:
        return [
            self.steps.item(row).data(Qt.ItemDataRole.UserRole) for row in range(self.steps.count())
        ]

    def current_stage(self) -> Stage | None:
        item = self.steps.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def show_stage(self, stage: Stage) -> None:
        for row in range(self.steps.count()):
            if self.steps.item(row).data(Qt.ItemDataRole.UserRole) is stage:
                self.steps.setCurrentRow(row)
                return

    def _subject_changed(self) -> None:
        current = self.subject
        self.preferences.last_subject = current.key
        self.video_page.set_subject(current)
        self.import_page.set_subject(current)
        self.calibrate_page.set_subject(current)
        self.stack_page.set_subject(current)
        self.shoot_page.set_subject(current)
        self.plan_page.set_subject(current)
        self.guided_box.blockSignals(True)
        self.guided_box.setChecked(self.preferences.wizard_enabled(current.key))
        self.guided_box.blockSignals(False)
        self._rebuild_steps()

    def _advanced_toggled(self, enabled: bool) -> None:
        self.import_page.set_advanced(enabled)
        self._rebuild_steps()

    def _import_to_stack(self, subject_name: str) -> None:
        sessions = self.import_page.library.sessions(subject_name) if subject_name else []
        if not sessions:
            return
        profile = self.import_page.profile()
        matching = [s for s in sessions if profile is not None and s.profile == profile]
        chosen = matching[0] if matching else sessions[0]
        self._to_stack(StackSelection(self.import_page.library, subject_name, [chosen], set()))

    def _to_stack(self, selection) -> None:
        self.stack_page.set_selection(selection)
        self.show_stage(Stage.STACK)

    def _stacked(self, result: dict) -> None:
        self.finish_page.set_stack(result, self.subject.key)

    def _camera_seen(self, model: str) -> None:
        self.preferences.camera_model = model
        self._syncing_camera = True
        try:
            self.plan_page.apply_camera(model)
        finally:
            self._syncing_camera = False

    def _plan_to_import(self, _plan=None) -> None:
        if self._syncing_camera:
            return
        page = self.plan_page
        self.import_page.apply_plan(
            page.focal.value(),
            page.f_number.value(),
            page.exposure_s,
            target=page.target.text().strip(),
        )

    def _sync_import_to_calibrate(self) -> None:
        camera = self.preferences.camera_model or self.plan_page.camera_label()
        self.calibrate_page.set_import_context(
            self.import_page.subject_name.currentText().strip(),
            self.import_page.profile(),
            camera_label=camera,
        )

    def _guided_toggled(self, enabled: bool) -> None:
        self.preferences.set_wizard_enabled(self.subject.key, enabled)
        self._rebuild_steps()

    def _rebuild_steps(self) -> None:
        previous = self.current_stage()
        self.steps.blockSignals(True)
        self.steps.clear()
        stages_to_show = visible_stages(self.guided, self.subject.engine, self.advanced)
        self.guided_box.setVisible(Stage.VIDEO not in stages_to_show)
        for number, stage in enumerate(stages_to_show, start=1):
            item = QListWidgetItem(f"{number}. {stage.title}")
            item.setData(Qt.ItemDataRole.UserRole, stage)
            self.steps.addItem(item)
        self.steps.blockSignals(False)
        stages = self.visible_stages()
        self.show_stage(previous if previous in stages else stages[0])
        self._step_selected(self.steps.currentItem())

    def _step_selected(self, item: QListWidgetItem | None, _previous=None) -> None:
        if item is not None:
            stage = item.data(Qt.ItemDataRole.UserRole)
            if stage is Stage.CALIBRATE:
                self._sync_import_to_calibrate()
                self.calibrate_page.refresh()
            self.pages.setCurrentWidget(self.page_for[stage])

    def closeEvent(self, event) -> None:  # noqa: N802 - Qt override
        self.video_page.cleanup()
        super().closeEvent(event)
