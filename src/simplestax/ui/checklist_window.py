"""Independent floating post-processing checklist window for external editors."""

from __future__ import annotations

import sys

from PySide6.QtCore import QProcess, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from simplestax.linear_prep import SUBJECT_TITLES, ChecklistStep, checklist_steps
from simplestax.ui.info_card import InfoBox, make_info_toggle


def checklist_command(subject_key: str, *, prepped: bool) -> list[str]:
    """Command to launch the detached checklist window from source or frozen .deb."""
    args = ["--checklist", "--subject", subject_key or "galaxy"]
    if prepped:
        args.append("--prepped")
    if getattr(sys, "frozen", False):
        return [sys.executable, *args]
    return [sys.executable, "-m", "simplestax", *args]


def launch_checklist_process(subject_key: str, *, prepped: bool) -> bool:
    """Spawn the checklist window in its own detached process so it outlives SimpleStax."""
    cmd = checklist_command(subject_key, prepped=prepped)
    ok, _pid = QProcess.startDetached(cmd[0], cmd[1:])
    return ok


class ChecklistWindow(QWidget):
    """Compact floating checklist of ordered external-editor steps with stay-open 'i' guides."""

    def __init__(self, subject_key: str, *, prepped: bool = False, parent=None) -> None:
        super().__init__(parent)
        self.subject_key = subject_key or "galaxy"
        self.prepped = prepped
        self.steps: list[ChecklistStep] = checklist_steps(self.subject_key, prepped=prepped)
        self.checkboxes: list[QCheckBox] = []
        self.info_boxes: list[InfoBox] = []
        self.info_buttons: list[QPushButton] = []

        subject_name = SUBJECT_TITLES.get(self.subject_key, "Deep Sky")
        mode_note = (
            "Remaining external-editor steps (linear pre-processing already done in SimpleStax)."
            if prepped
            else "Full external-editor order, including the 5 linear pre-processing steps."
        )
        self.setWindowTitle(f"SimpleStax Checklist — {subject_name}")
        self.resize(440, 560)

        title = QLabel(f"<h3>Post-Processing Checklist — {subject_name}</h3>")
        subtitle = QLabel(mode_note)
        subtitle.setWordWrap(True)
        subtitle.setStyleSheet("color: #9aa7bd;")

        self.progress_label = QLabel()
        self.progress_label.setStyleSheet("color: #8ab6ff; font-weight: 600;")

        self.on_top_box = QCheckBox("Always on top")
        self.on_top_box.setToolTip("Keep this checklist floating above Darktable, GIMP, or Siril.")
        self.on_top_box.toggled.connect(self._set_always_on_top)

        top_bar = QHBoxLayout()
        top_bar.addWidget(self.progress_label)
        top_bar.addStretch()
        top_bar.addWidget(self.on_top_box)

        content = QWidget()
        items_layout = QVBoxLayout(content)
        items_layout.setSpacing(10)
        for index, step in enumerate(self.steps, start=1):
            # Strip leading "1. " on linear prep titles so numbering is always contiguous.
            clean_title = (
                step.title.split(". ", 1)[1]
                if len(step.title) > 3 and step.title[0].isdigit() and ". " in step.title[:4]
                else step.title
            )
            box = InfoBox(step.detail)
            info_btn = make_info_toggle(box, clean_title)
            cb = QCheckBox(f"{index}. {clean_title}")
            cb.setStyleSheet("font-weight: 600;")
            cb.toggled.connect(self._update_progress)

            row = QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.addWidget(cb, 1)
            row.addWidget(info_btn, 0, Qt.AlignmentFlag.AlignTop)

            summary = QLabel(step.summary)
            summary.setWordWrap(True)
            summary.setStyleSheet("color: #9aa7bd; font-size: 12px; margin-left: 24px;")

            step_col = QVBoxLayout()
            step_col.setSpacing(4)
            step_col.addLayout(row)
            step_col.addWidget(summary)
            step_col.addWidget(box)
            items_layout.addLayout(step_col)

            self.checkboxes.append(cb)
            self.info_boxes.append(box)
            self.info_buttons.append(info_btn)
        items_layout.addStretch()

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        scroll.setWidget(content)

        self.reset_button = QPushButton("Reset")
        self.reset_button.clicked.connect(self._reset)
        self.close_button = QPushButton("Close")
        self.close_button.clicked.connect(self.close)

        footer = QHBoxLayout()
        footer.addWidget(self.reset_button)
        footer.addStretch()
        footer.addWidget(self.close_button)

        layout = QVBoxLayout(self)
        layout.setSpacing(8)
        layout.addWidget(title)
        layout.addWidget(subtitle)
        layout.addLayout(top_bar)
        layout.addWidget(scroll, 1)
        layout.addLayout(footer)
        self._update_progress()

    def _update_progress(self, *_args) -> None:
        done = sum(1 for cb in self.checkboxes if cb.isChecked())
        self.progress_label.setText(f"{done} / {len(self.checkboxes)} steps done")

    def _reset(self) -> None:
        for cb in self.checkboxes:
            cb.setChecked(False)

    def _set_always_on_top(self, on_top: bool) -> None:
        was_visible = self.isVisible()
        self.setWindowFlag(Qt.WindowType.WindowStaysOnTopHint, on_top)
        if was_visible:
            self.show()
