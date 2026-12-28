from __future__ import annotations

import shutil
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QUrl
from PySide6.QtGui import (
    QDesktopServices,
    QFontDatabase,
    QImageReader,
    QPainter,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGraphicsScene,
    QGraphicsView,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from simplestax.progress import ascii_bar, bounce_bar


def reveal_in_file_manager(path: Path) -> bool:
    """Open the system file manager highlighting [path] (falls back to opening its folder)."""
    target = Path(path).resolve()
    folder = target.parent if target.is_file() or not target.exists() else target
    dbus = shutil.which("dbus-send")
    if dbus is not None and target.exists():
        proc = QProcess()
        proc.setParent(QApplication.instance())

        handled = False

        def _done(exit_code: int, _status: QProcess.ExitStatus) -> None:
            nonlocal handled
            if handled:
                return
            handled = True
            if exit_code != 0:
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))
            proc.deleteLater()

        proc.finished.connect(_done)
        proc.errorOccurred.connect(lambda _err: _done(1, QProcess.ExitStatus.CrashExit))
        proc.start(
            dbus,
            [
                "--session",
                "--print-reply",
                "--reply-timeout=2000",
                "--dest=org.freedesktop.FileManager1",
                "--type=method_call",
                "/org/freedesktop/FileManager1",
                "org.freedesktop.FileManager1.ShowItems",
                f"array:string:{target.as_uri()}",
                "string:",
            ],
        )
        return True
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(folder)))


class _ZoomView(QGraphicsView):
    def __init__(self, scene: QGraphicsScene) -> None:
        super().__init__(scene)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._zoom = 1.0

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        factor = 1.25 if event.angleDelta().y() > 0 else 0.8
        self.zoom_by(factor)

    def zoom_by(self, factor: float) -> None:
        new_zoom = self._zoom * factor
        if 0.05 <= new_zoom <= 20.0:
            self._zoom = new_zoom
            self.scale(factor, factor)

    def reset_100(self) -> None:
        self.resetTransform()
        self._zoom = 1.0

    def fit_image(self) -> None:
        rect = self.scene().itemsBoundingRect()
        if not rect.isEmpty():
            self.resetTransform()
            self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom = self.transform().m11()


class ImageViewerDialog(QDialog):
    """Simple zoom-and-pan viewer for inspecting a finished image at full resolution."""

    def __init__(self, image_path: Path, reveal_path: Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self.image_path = Path(image_path)
        self.reveal_path = Path(reveal_path) if reveal_path is not None else self.image_path
        self.setWindowTitle(f"{self.image_path.name} — SimpleStax")
        self.resize(900, 700)

        scene = QGraphicsScene(self)
        previous_limit = QImageReader.allocationLimit()
        QImageReader.setAllocationLimit(0)
        try:
            reader = QImageReader(str(self.image_path))
            image = reader.read()
        finally:
            QImageReader.setAllocationLimit(previous_limit)
        pixmap = QPixmap.fromImage(image) if not image.isNull() else QPixmap()
        if not pixmap.isNull():
            scene.addPixmap(pixmap)
        else:
            reason = reader.errorString() or "unreadable image"
            scene.addText(f"Couldn't load {self.image_path.name}: {reason}")
        self.view = _ZoomView(scene)
        self.view.setToolTip("Scroll to zoom; click and drag to pan.")

        fit_btn = QPushButton("Fit")
        fit_btn.setToolTip("Fit the whole image inside the window.")
        fit_btn.clicked.connect(self.view.fit_image)
        actual_btn = QPushButton("100%")
        actual_btn.setToolTip("Show at 1:1 native pixels.")
        actual_btn.clicked.connect(self.view.reset_100)
        zoom_in = QPushButton("Zoom +")
        zoom_in.setToolTip("Zoom in.")
        zoom_in.clicked.connect(lambda: self.view.zoom_by(1.25))
        zoom_out = QPushButton("Zoom −")
        zoom_out.setToolTip("Zoom out.")
        zoom_out.clicked.connect(lambda: self.view.zoom_by(0.8))
        reveal_btn = QPushButton("Show in file manager")
        reveal_btn.setToolTip("Open the file browser with the finished file selected.")
        reveal_btn.clicked.connect(lambda: reveal_in_file_manager(self.reveal_path))

        bar = QHBoxLayout()
        for btn in (fit_btn, actual_btn, zoom_in, zoom_out):
            bar.addWidget(btn)
        bar.addStretch()
        bar.addWidget(reveal_btn)

        layout = QVBoxLayout(self)
        layout.addLayout(bar)
        layout.addWidget(self.view, 1)
        self.view.fit_image()


class ProgressMeter(QLabel):
    """A monospaced text meter: filling when the total is known, bouncing when it is not."""

    def __init__(self) -> None:
        super().__init__()
        self.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self._tick = 0
        self.hide()

    def set_fraction(self, fraction: float, message: str = "") -> None:
        self.setText(f"{ascii_bar(fraction)}  {message}".rstrip())
        self.show()

    def pulse(self, message: str = "") -> None:
        self._tick += 1
        self.setText(f"{bounce_bar(self._tick)}  {message}".rstrip())
        self.show()

    def finish(self) -> None:
        self._tick = 0
        self.hide()


NEXT_STEP_STYLE = "border: 2px solid #d32f2f; border-radius: 4px; padding: 3px;"


def mark_next_step(widget: QWidget, on: bool) -> None:
    """Outline the control the user has to act on before the pipeline can continue."""
    widget.setProperty("nextStep", on)
    widget.setStyleSheet(NEXT_STEP_STYLE if on else "")


class KeepPercentControl(QWidget):
    """Synchronized 1–100% slider and spinbox for choosing how many sharpest frames to keep."""

    def __init__(self, default: int = 100, parent=None) -> None:
        super().__init__(parent)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, 100)
        self.slider.setValue(default)
        self.slider.setMinimumWidth(120)
        self.spin = QSpinBox(minimum=1, maximum=100, value=default, suffix="%")
        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.slider, 1)
        layout.addWidget(self.spin)

    def value(self) -> int:
        return self.spin.value()

    def setValue(self, value: int) -> None:  # noqa: N802 - Qt naming convention
        self.spin.setValue(value)

    def setToolTip(self, tip: str) -> None:  # noqa: N802 - Qt override
        super().setToolTip(tip)
        self.slider.setToolTip(tip)
        self.spin.setToolTip(tip)
