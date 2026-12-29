"""Modern dark observatory theme (Fusion + QPalette + QSS) for SimpleStax."""

from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QMenu, QWidget

STYLESHEET = """
QWidget {
    background-color: #12151c;
    color: #e6ebf5;
    font-size: 13px;
    selection-background-color: #4f8cff;
    selection-color: #ffffff;
}

QMainWindow, QDialog {
    background-color: #12151c;
}

QWidget#topBar {
    background-color: #181d27;
    border: 1px solid #263042;
    border-radius: 10px;
}

QWidget#topBar QLabel {
    background-color: transparent;
    color: #aeb9ce;
    font-weight: 600;
}

QLabel {
    background-color: transparent;
    color: #e6ebf5;
}

QLabel a {
    color: #7ab0ff;
}

QListWidget#stageNav {
    background-color: #181d27;
    border: 1px solid #263042;
    border-radius: 10px;
    padding: 6px;
    outline: 0;
}

QListWidget#stageNav::item {
    color: #b7c2d6;
    padding: 10px 12px;
    margin: 2px 0;
    border-radius: 8px;
    border-left: 3px solid transparent;
}

QListWidget#stageNav::item:hover {
    background-color: rgba(255, 255, 255, 0.06);
    color: #ffffff;
}

QListWidget#stageNav::item:selected {
    background-color: rgba(79, 140, 255, 0.22);
    border-left: 3px solid #4f8cff;
    color: #ffffff;
    font-weight: 600;
}

QPushButton {
    background-color: #212938;
    color: #eef3fc;
    border: 1px solid #334057;
    border-radius: 8px;
    padding: 6px 14px;
    font-weight: 500;
}

QPushButton:hover {
    background-color: #2a3447;
    border-color: #5b93ff;
}

QPushButton:pressed {
    background-color: #1a212e;
    border-color: #3f7ae8;
}

QPushButton:disabled {
    background-color: #171b24;
    color: #5a657b;
    border-color: #232a38;
}

QPushButton[nextStep="true"] {
    background-color: #2b1d22;
    border: 2px solid #e05a4f;
    color: #ffffff;
    font-weight: 600;
}

QPushButton[nextStep="true"]:hover {
    background-color: #392329;
    border-color: #f06c61;
}

QLineEdit, QSpinBox, QDoubleSpinBox, QComboBox {
    background-color: #0f131a;
    color: #eef3fc;
    border: 1px solid #2c364a;
    border-radius: 8px;
    padding: 5px 10px;
    min-height: 20px;
}

QLineEdit:hover, QSpinBox:hover, QDoubleSpinBox:hover, QComboBox:hover {
    border-color: #445575;
}

QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus, QComboBox:focus {
    border: 1.5px solid #4f8cff;
    background-color: #121722;
}

QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled, QComboBox:disabled {
    background-color: #161a23;
    color: #5d687e;
    border-color: #232a38;
}

QComboBox QAbstractItemView {
    background-color: rgba(22, 27, 38, 232);
    color: #eef3fc;
    border: 1px solid rgba(110, 145, 210, 110);
    border-radius: 10px;
    padding: 5px;
    outline: 0;
}

QComboBox QAbstractItemView::item {
    padding: 6px 10px;
    border-radius: 6px;
    min-height: 22px;
}

QComboBox QAbstractItemView::item:hover,
QComboBox QAbstractItemView::item:selected {
    background-color: rgba(79, 140, 255, 85);
    color: #ffffff;
}

QMenu {
    background-color: rgba(22, 27, 38, 232);
    color: #eef3fc;
    border: 1px solid rgba(110, 145, 210, 110);
    border-radius: 10px;
    padding: 6px;
}

QMenu::item {
    background-color: transparent;
    padding: 7px 16px;
    border-radius: 6px;
}

QMenu::item:selected {
    background-color: rgba(79, 140, 255, 85);
    color: #ffffff;
}

QMenu::separator {
    height: 1px;
    background-color: rgba(110, 145, 210, 60);
    margin: 5px 8px;
}

QSlider::groove:horizontal {
    height: 6px;
    border-radius: 3px;
    background-color: #252f42;
}

QSlider::sub-page:horizontal {
    height: 6px;
    border-radius: 3px;
    background: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #3a75e8, stop:1 #6da5ff);
}

QSlider::add-page:horizontal {
    height: 6px;
    border-radius: 3px;
    background-color: #252f42;
}

QSlider::handle:horizontal {
    background-color: #eef3fc;
    border: 2px solid #4f8cff;
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 9px;
}

QSlider::handle:horizontal:hover {
    background-color: #ffffff;
    border-color: #7eb0ff;
}

QSlider::handle:horizontal:pressed {
    background-color: #cfe0ff;
    border-color: #3a75e8;
}

QSlider::sub-page:horizontal:disabled {
    background-color: #343e52;
}

QSlider::handle:horizontal:disabled {
    background-color: #4f596e;
    border-color: #384154;
}

QCheckBox, QRadioButton {
    background-color: transparent;
    spacing: 8px;
    color: #dfe6f5;
}

QCheckBox::indicator {
    width: 16px;
    height: 16px;
    border-radius: 5px;
    border: 1.5px solid #3c4a66;
    background-color: #0f131a;
}

QCheckBox::indicator:hover {
    border-color: #5b93ff;
}

QCheckBox::indicator:checked {
    background-color: #4f8cff;
    border-color: #4f8cff;
}

QCheckBox::indicator:disabled {
    background-color: #171b24;
    border-color: #2a3140;
}

QGroupBox {
    background-color: #161b25;
    border: 1px solid #263042;
    border-radius: 10px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 12px;
    padding: 0 6px;
    color: #a9b8d4;
}

QGraphicsView {
    background-color: #0a0c10;
    border: 1px solid #252f42;
    border-radius: 10px;
}

QListWidget, QTableWidget, QTreeView, QPlainTextEdit, QTextEdit {
    background-color: #0f131a;
    color: #e6ebf5;
    border: 1px solid #263042;
    border-radius: 8px;
    alternate-background-color: #151a24;
}

QHeaderView::section {
    background-color: #181d27;
    color: #aeb9ce;
    border: none;
    border-bottom: 1px solid #263042;
    border-right: 1px solid #202838;
    padding: 6px 8px;
    font-weight: 600;
}

QScrollArea {
    background-color: transparent;
    border: none;
}

QScrollBar:vertical {
    background-color: transparent;
    width: 10px;
    margin: 2px;
}

QScrollBar::handle:vertical {
    background-color: #323e54;
    border-radius: 4px;
    min-height: 28px;
}

QScrollBar::handle:vertical:hover {
    background-color: #495a7a;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {
    background: none;
    border: none;
    height: 0px;
}

QScrollBar:horizontal {
    background-color: transparent;
    height: 10px;
    margin: 2px;
}

QScrollBar::handle:horizontal {
    background-color: #323e54;
    border-radius: 4px;
    min-width: 28px;
}

QScrollBar::handle:horizontal:hover {
    background-color: #495a7a;
}

QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {
    background: none;
    border: none;
    width: 0px;
}

QToolTip {
    background-color: rgba(20, 25, 36, 238);
    color: #eef3fc;
    border: 1px solid rgba(110, 145, 210, 110);
    border-radius: 8px;
    padding: 6px 10px;
}

QSplitter::handle {
    background-color: #222b3b;
}
"""


class _TranslucentPopupFilter(QObject):
    """Enable translucent window backgrounds on menus and combo-box popups."""

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:  # noqa: N802 - Qt override
        if event.type() == QEvent.Type.Polish and isinstance(watched, QWidget):
            if isinstance(watched, QMenu) or watched.metaObject().className() == (
                "QComboBoxPrivateContainer"
            ):
                watched.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
                watched.setWindowFlag(Qt.WindowType.NoDropShadowWindowHint, True)
        return False


def dark_palette() -> QPalette:
    palette = QPalette()
    palette.setColor(QPalette.ColorRole.Window, QColor("#12151c"))
    palette.setColor(QPalette.ColorRole.WindowText, QColor("#e6ebf5"))
    palette.setColor(QPalette.ColorRole.Base, QColor("#0f131a"))
    palette.setColor(QPalette.ColorRole.AlternateBase, QColor("#161b25"))
    palette.setColor(QPalette.ColorRole.ToolTipBase, QColor("#141924"))
    palette.setColor(QPalette.ColorRole.ToolTipText, QColor("#eef3fc"))
    palette.setColor(QPalette.ColorRole.Text, QColor("#e6ebf5"))
    palette.setColor(QPalette.ColorRole.Button, QColor("#212938"))
    palette.setColor(QPalette.ColorRole.ButtonText, QColor("#eef3fc"))
    palette.setColor(QPalette.ColorRole.BrightText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorRole.Link, QColor("#7ab0ff"))
    palette.setColor(QPalette.ColorRole.LinkVisited, QColor("#a58bff"))
    palette.setColor(QPalette.ColorRole.Highlight, QColor("#4f8cff"))
    palette.setColor(QPalette.ColorRole.HighlightedText, QColor("#ffffff"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, QColor("#5d687e"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, QColor("#5d687e"))
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, QColor("#5a657b"))
    return palette


def apply_theme(app: QApplication) -> None:
    """Apply SimpleStax's modern dark Fusion theme globally to [app]."""
    app.setStyle("Fusion")
    app.setPalette(dark_palette())
    app.setStyleSheet(STYLESHEET)
    if not app.property("_simplestax_popup_filter"):
        popup_filter = _TranslucentPopupFilter(app)
        app.installEventFilter(popup_filter)
        app.setProperty("_simplestax_popup_filter", popup_filter)
