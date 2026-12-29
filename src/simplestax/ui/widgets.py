from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QProcess, Qt, QUrl, Signal
from PySide6.QtGui import (
    QDesktopServices,
    QFontDatabase,
    QImageReader,
    QMouseEvent,
    QPainter,
    QPixmap,
    QWheelEvent,
)
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QGraphicsPixmapItem,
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


def _system_env() -> dict[str, str]:
    """Environment for external apps, without PyInstaller's bundled library path."""
    env = os.environ.copy()
    if "LD_LIBRARY_PATH_ORIG" in env:
        orig = env.pop("LD_LIBRARY_PATH_ORIG")
        if orig:
            env["LD_LIBRARY_PATH"] = orig
        else:
            env.pop("LD_LIBRARY_PATH", None)
    elif getattr(sys, "frozen", False):
        env.pop("LD_LIBRARY_PATH", None)
    return env


@dataclass(frozen=True)
class ExternalEditor:
    name: str
    command: tuple[str, ...]
    formats: frozenset[str]
    file_forwarding: bool = False


_KNOWN_EDITORS: tuple[tuple[str, str, str | None, frozenset[str]], ...] = (
    ("Darktable", "darktable", "org.darktable.Darktable", frozenset({"tiff"})),
    ("Siril", "siril", "org.siril.Siril", frozenset({"fits", "tiff"})),
    ("GIMP", "gimp", "org.gimp.GIMP", frozenset({"fits", "tiff"})),
    ("RawTherapee", "rawtherapee", "com.rawtherapee.RawTherapee", frozenset({"tiff"})),
    ("ART", "ART", "us.pixls.art.ART", frozenset({"tiff"})),
    ("Krita", "krita", "org.kde.krita", frozenset({"tiff"})),
    ("ASTAP", "astap", None, frozenset({"fits"})),
)


def _format_for(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".fits", ".fit", ".fts"}:
        return "fits"
    if suffix in {".tif", ".tiff"}:
        return "tiff"
    return ""


def _flatpak_export(app_id: str) -> Path | None:
    for root in (
        Path("/var/lib/flatpak/exports/bin"),
        Path.home() / ".local/share/flatpak/exports/bin",
    ):
        candidate = root / app_id
        if candidate.is_file():
            return candidate
    return None


def detect_external_editors(path: Path) -> list[ExternalEditor]:
    """Return installed image/astro editors that can open [path]."""
    fmt = _format_for(Path(path))
    flatpak_bin = shutil.which("flatpak")
    found: list[ExternalEditor] = []
    for name, binary, flatpak_id, formats in _KNOWN_EDITORS:
        if fmt and fmt not in formats:
            continue
        exe = shutil.which(binary)
        if exe is not None:
            found.append(ExternalEditor(name, (exe,), formats))
            continue
        if flatpak_id is not None:
            exported = _flatpak_export(flatpak_id)
            if exported is not None:
                if flatpak_bin is not None:
                    found.append(
                        ExternalEditor(
                            name,
                            (flatpak_bin, "run", "--file-forwarding", flatpak_id),
                            formats,
                            file_forwarding=True,
                        )
                    )
                else:
                    found.append(ExternalEditor(name, (str(exported),), formats))
    return found


def open_in_external_editor(path: Path, editor: ExternalEditor | None = None) -> bool:
    """Launch [editor] (or the system default app) on [path], detached from SimpleStax."""
    target = Path(path).resolve()
    env = _system_env()
    if editor is not None:
        args = (
            [*editor.command, "@@", str(target), "@@"]
            if editor.file_forwarding
            else [*editor.command, str(target)]
        )
        try:
            subprocess.Popen(
                args,
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            return False
        return True
    xdg = shutil.which("xdg-open")
    if xdg is not None:
        try:
            subprocess.Popen(
                [xdg, str(target)],
                env=env,
                start_new_session=True,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass
        else:
            return True
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(target)))


MIN_ZOOM = 0.05
MAX_ZOOM = 32.0


class _ZoomView(QGraphicsView):
    zoom_changed = Signal(float)

    def __init__(self, scene: QGraphicsScene) -> None:
        super().__init__(scene)
        self.setRenderHints(
            QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform
        )
        self.setDragMode(QGraphicsView.DragMode.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.ViewportAnchor.AnchorUnderMouse)
        self._zoom = 1.0
        self._fitted = True

    def _sync_render_hint(self) -> None:
        self.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, self._zoom < 4.0)

    def wheelEvent(self, event: QWheelEvent) -> None:  # noqa: N802 - Qt override
        dy = event.angleDelta().y()
        if dy == 0:
            super().wheelEvent(event)
            return
        self.zoom_by(1.25 if dy > 0 else 0.8)

    def mouseDoubleClickEvent(self, event: QMouseEvent) -> None:  # noqa: N802 - Qt override
        if self._fitted:
            self.reset_100()
        else:
            self.fit_image()
        event.accept()

    def zoom_by(self, factor: float) -> None:
        self.set_zoom(self._zoom * factor)

    def set_zoom(self, level: float) -> None:
        clamped = max(MIN_ZOOM, min(MAX_ZOOM, level))
        if clamped == self._zoom and not self._fitted:
            return
        scale_by = clamped / self._zoom if self._zoom > 0 else clamped
        self._zoom = clamped
        self._fitted = False
        self.scale(scale_by, scale_by)
        self._sync_render_hint()
        self.zoom_changed.emit(self._zoom)

    def reset_100(self) -> None:
        self.resetTransform()
        self._zoom = 1.0
        self._fitted = False
        self._sync_render_hint()
        self.zoom_changed.emit(self._zoom)

    def fit_image(self) -> None:
        rect = self.scene().itemsBoundingRect()
        if not rect.isEmpty():
            self.resetTransform()
            self.fitInView(rect, Qt.AspectRatioMode.KeepAspectRatio)
            self._zoom = self.transform().m11() or 1.0
            self._fitted = True
            self._sync_render_hint()
            self.zoom_changed.emit(self._zoom)


def _zoom_toolbar(view: _ZoomView) -> tuple[QHBoxLayout, QLabel]:
    fit_btn = QPushButton("Fit")
    fit_btn.setToolTip("Fit the whole image inside the preview.")
    fit_btn.clicked.connect(view.fit_image)
    actual_btn = QPushButton("100%")
    actual_btn.setToolTip("Show at 1:1 native pixels.")
    actual_btn.clicked.connect(view.reset_100)
    deep_btn = QPushButton("400%")
    deep_btn.setToolTip("Zoom in to 400% to inspect fine detail (scroll for up to 3200%).")
    deep_btn.clicked.connect(lambda: view.set_zoom(4.0))
    zoom_in = QPushButton("Zoom +")
    zoom_in.setToolTip("Zoom in (up to 3200%).")
    zoom_in.clicked.connect(lambda: view.zoom_by(1.25))
    zoom_out = QPushButton("Zoom −")
    zoom_out.setToolTip("Zoom out.")
    zoom_out.clicked.connect(lambda: view.zoom_by(0.8))
    readout = QLabel("100%")
    readout.setMinimumWidth(48)
    readout.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
    view.zoom_changed.connect(lambda z: readout.setText(f"{round(z * 100)}%"))

    bar = QHBoxLayout()
    bar.setContentsMargins(0, 0, 0, 0)
    for btn in (fit_btn, actual_btn, deep_btn, zoom_in, zoom_out):
        bar.addWidget(btn)
    bar.addWidget(readout)
    return bar, readout


class ZoomablePreview(QWidget):
    """Inline zoom-and-pan preview (up to 3200%) that preserves zoom across live re-renders."""

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._scene = QGraphicsScene(self)
        self._item: QGraphicsPixmapItem | None = None
        self._pixmap = QPixmap()
        self.view = _ZoomView(self._scene)
        self.view.setToolTip(
            "Scroll to zoom (up to 3200%); click and drag to pan; double-click to toggle Fit/100%."
        )
        bar, self.zoom_label = _zoom_toolbar(self.view)
        bar.addStretch()

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(bar)
        layout.addWidget(self.view, 1)

    def setPixmap(self, pixmap: QPixmap, *, preserve_view: bool = False) -> None:  # noqa: N802
        same_size = (
            self._item is not None
            and not self._pixmap.isNull()
            and not pixmap.isNull()
            and self._pixmap.size() == pixmap.size()
        )
        self._pixmap = pixmap
        if preserve_view and same_size and self._item is not None:
            self._item.setPixmap(pixmap)
            return
        self._scene.clear()
        self._item = None
        if not pixmap.isNull():
            self._item = self._scene.addPixmap(pixmap)
            self._scene.setSceneRect(self._item.boundingRect())
            self.view.fit_image()

    def pixmap(self) -> QPixmap:
        return self._pixmap

    def clear(self) -> None:
        self._scene.clear()
        self._item = None
        self._pixmap = QPixmap()

    def resizeEvent(self, event) -> None:  # noqa: N802 - Qt override
        super().resizeEvent(event)
        if self.view._fitted and not self._pixmap.isNull():
            self.view.fit_image()


class ImageViewerDialog(QDialog):
    """Simple zoom-and-pan viewer for inspecting an image at up to 3200% zoom."""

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
        self.view.setToolTip(
            "Scroll to zoom (up to 3200%); click and drag to pan; double-click to toggle Fit/100%."
        )

        reveal_btn = QPushButton("Show in file manager")
        reveal_btn.setToolTip("Open the file browser with the file selected.")
        reveal_btn.clicked.connect(lambda: reveal_in_file_manager(self.reveal_path))

        bar, self.zoom_label = _zoom_toolbar(self.view)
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


NEXT_STEP_STYLE = "border: 2px solid #e05a4f; border-radius: 8px; padding: 5px 12px;"


def mark_next_step(widget: QWidget, on: bool) -> None:
    """Outline the control the user has to act on before the pipeline can continue."""
    widget.setProperty("nextStep", on)
    widget.setStyleSheet(NEXT_STEP_STYLE if on else "")


class KeepPercentControl(QWidget):
    """Synchronized 1–100% slider (with 25/50/75% scale) and spinbox for sharpest frames."""

    valueChanged = Signal(int)

    def __init__(self, default: int = 100, parent=None) -> None:
        super().__init__(parent)
        self.slider = QSlider(Qt.Orientation.Horizontal)
        self.slider.setRange(1, 100)
        self.slider.setValue(default)
        self.slider.setMinimumWidth(120)
        self.spin = QSpinBox(minimum=1, maximum=100, value=default, suffix="%")
        self.slider.valueChanged.connect(self.spin.setValue)
        self.spin.valueChanged.connect(self.slider.setValue)
        self.spin.valueChanged.connect(self.valueChanged.emit)

        scale_row = QHBoxLayout()
        scale_row.setContentsMargins(0, 0, 0, 0)
        scale_row.setSpacing(0)
        self.scale_labels: list[QLabel] = []
        scale_row.addStretch(1)
        for mark in ("25%", "50%", "75%"):
            label = QLabel(mark)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setStyleSheet("color: #64748b; font-size: 10px;")
            self.scale_labels.append(label)
            scale_row.addWidget(label)
            scale_row.addStretch(1)

        slider_col = QVBoxLayout()
        slider_col.setContentsMargins(0, 0, 0, 0)
        slider_col.setSpacing(2)
        slider_col.addWidget(self.slider)
        slider_col.addLayout(scale_row)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(slider_col, 1)
        layout.addWidget(self.spin, 0, Qt.AlignmentFlag.AlignTop)

    def value(self) -> int:
        return self.spin.value()

    def setValue(self, value: int) -> None:  # noqa: N802 - Qt naming convention
        self.spin.setValue(value)

    def setToolTip(self, tip: str) -> None:  # noqa: N802 - Qt override
        super().setToolTip(tip)
        self.slider.setToolTip(tip)
        self.spin.setToolTip(tip)
