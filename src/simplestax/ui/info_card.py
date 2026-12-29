"""Reusable non-blocking 'i' info toggle button and stay-open closable explanation box."""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy


class InfoBox(QFrame):
    """Stay-open inline explanation panel with its own '×' close button.

    Placed below a slider or checklist item so it never covers or blocks controls while open.
    """

    def __init__(self, text: str, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("infoBox")
        self.setStyleSheet(
            "QFrame#infoBox {"
            "  background-color: #162238;"
            "  border: 1px solid #35588c;"
            "  border-radius: 8px;"
            "}"
        )
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Maximum)
        self.setVisible(False)

        self.label = QLabel(text)
        self.label.setWordWrap(True)
        self.label.setStyleSheet(
            "color: #dce7fa; font-size: 12px; background: transparent; border: none;"
        )

        self.close_button = QPushButton("×")
        self.close_button.setFixedSize(22, 22)
        self.close_button.setToolTip("Close explanation")
        self.close_button.setStyleSheet(
            "QPushButton {"
            "  padding: 0; border-radius: 11px; font-weight: 700; font-size: 13px;"
            "  background: rgba(255, 255, 255, 0.08); color: #dce7fa; border: none;"
            "}"
            "QPushButton:hover { background: rgba(255, 255, 255, 0.18); }"
        )
        self.close_button.clicked.connect(self.hide)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 8, 8, 8)
        layout.setSpacing(8)
        layout.addWidget(self.label, 1)
        layout.addWidget(self.close_button, 0, Qt.AlignmentFlag.AlignTop)


def make_info_toggle(box: InfoBox, title: str) -> QPushButton:
    """Create a compact 'i' button wired to toggle [box] open/closed."""
    button = QPushButton("i")
    button.setFixedSize(22, 22)
    button.setToolTip(f"Show explanation for {title}")
    button.setStyleSheet(
        "QPushButton {"
        "  padding: 0; border-radius: 11px; font-weight: 700; font-style: italic; font-size: 12px;"
        "  background: #1f2b40; color: #8ab6ff; border: 1px solid #3c5d91;"
        "}"
        "QPushButton:hover { background: #2b3d5c; border-color: #639bff; }"
    )
    button.clicked.connect(lambda: box.setVisible(box.isHidden()))
    return button
