"""A frame picker with fast date filtering and on-demand EXIF filtering."""

from __future__ import annotations

from collections.abc import Callable
from datetime import datetime
from pathlib import Path

from PySide6.QtCore import Qt, QThread, Signal
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
)

from simplestax.frames import FRAME_SUFFIXES, FrameInfo, FrameKind, read_info
from simplestax.library import BIAS_MAX_S, CHECKS, Check, Profile, fits
from simplestax.planning import shutter_label
from simplestax.ui.widgets import ProgressMeter

COLUMNS = ("File", "Exposure", "ISO", "Focal", "Aperture", "Taken")
CHECK_COLUMN = {Check.EXPOSURE: 1, Check.ISO: 2, Check.FOCAL: 3, Check.APERTURE: 4}
UNKNOWN = "—"
UNKNOWN_TIP = (
    "The file doesn't record this (common with manual or adapted lenses), so it isn't "
    "filtered on. Select it yourself if you know it belongs."
)
EXIF_BATCH_SIZE = 25


def raw_files(folder: Path) -> list[Path]:
    try:
        entries = list(folder.iterdir())
    except OSError:
        return []
    return sorted(
        (p for p in entries if p.is_file() and p.suffix.lower() in FRAME_SUFFIXES),
        key=lambda p: p.name.lower(),
    )


def _file_mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime)
    except OSError:
        return None


def check_label(kind: FrameKind, check: Check, profile: Profile) -> str:
    if check is Check.EXPOSURE:
        if kind is FrameKind.BIAS:
            return f"Exposure ≤ {shutter_label(BIAS_MAX_S)}"
        return f"Exposure {shutter_label(profile.exposure_s)}"
    if check is Check.ISO:
        return f"ISO {profile.iso}"
    if check is Check.FOCAL:
        return f"Focal {profile.focal_mm:g} mm"
    return f"Aperture f/{profile.f_number:g}"


def _cells(info: FrameInfo, fallback_mtime: datetime | None = None) -> list[str]:
    when = info.taken or fallback_mtime
    return [
        shutter_label(info.exposure_s) if info.exposure_s else UNKNOWN,
        str(info.iso) if info.iso else UNKNOWN,
        f"{info.focal_mm:g} mm" if info.focal_mm else UNKNOWN,
        f"f/{info.f_number:g}" if info.f_number else UNKNOWN,
        when.strftime("%Y-%m-%d %H:%M") if when else UNKNOWN,
    ]


class ExifReader(QThread):
    batch_read = Signal(list)  # list[tuple[Path, FrameInfo]]

    def __init__(self, paths: list[Path], reader: Callable[[Path], FrameInfo]) -> None:
        super().__init__()
        self.paths, self.reader = paths, reader

    def run(self) -> None:
        batch: list[tuple[Path, FrameInfo]] = []
        for path in self.paths:
            if self.isInterruptionRequested():
                return
            batch.append((path, self.reader(path)))
            if len(batch) >= EXIF_BATCH_SIZE:
                self.batch_read.emit(batch)
                batch = []
        if batch and not self.isInterruptionRequested():
            self.batch_read.emit(batch)


class FramePicker(QDialog):
    """Multi-select list of a folder's frames with fast date filtering and on-demand EXIF checks.

    EXIF filters default to off so large folders (1,000+ frames) open instantly without scanning
    every file. Ticking an EXIF filter scans only the currently date-filtered frames.
    """

    def __init__(
        self,
        kind: FrameKind,
        profile: Profile,
        folder: Path,
        parent=None,
        reader: Callable[[Path], FrameInfo] = read_info,
    ) -> None:
        super().__init__(parent)
        self.kind, self.profile, self.reader = kind, profile, reader
        self.infos: dict[Path, FrameInfo] = {}
        self._all_paths: list[Path] = []
        self._mtimes: dict[Path, datetime | None] = {}
        self._paths: list[Path] = []
        self._worker: ExifReader | None = None
        self._scan_total = 0
        self._scan_done = 0
        self.setWindowTitle(f"Select {kind.value}")
        self.resize(840, 560)

        self.folder = QLineEdit(readOnly=True)
        self.folder.setToolTip(
            "The folder whose RAW frames and video clips (.MP4, .MOV, .MTS, .SER) are listed below."
        )
        browse = QPushButton("Folder…")
        browse.setToolTip(
            "Pick a folder containing RAW frames or video clips (e.g. the camera's CLIP folder)."
        )
        browse.clicked.connect(self._browse)
        folder_row = QHBoxLayout()
        folder_row.addWidget(self.folder, 1)
        folder_row.addWidget(browse)

        self.date_filter = QComboBox()
        self.date_filter.setToolTip(
            "Show only frames from one date (uses fast file timestamps — no EXIF scan)."
        )
        self.date_filter.currentIndexChanged.connect(self._apply_date_filter)

        self.checks: dict[Check, QCheckBox] = {}
        filter_row = QHBoxLayout()
        filter_row.addWidget(QLabel("Date:"))
        filter_row.addWidget(self.date_filter)
        filter_row.addSpacing(12)
        filter_row.addWidget(QLabel("Filter by EXIF:"))
        for check in CHECKS[kind]:
            box = QCheckBox(check_label(kind, check, profile), checked=False)
            box.setToolTip(
                f"Scan EXIF and dim frames whose {check.value} doesn't match. "
                "Leave off to open large folders instantly without reading EXIF."
            )
            box.toggled.connect(self._exif_filter_toggled)
            self.checks[check] = box
            filter_row.addWidget(box)
        filter_row.addStretch()

        self.table = QTableWidget(0, len(COLUMNS))
        self.table.setHorizontalHeaderLabels(COLUMNS)
        header = self.table.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.table.verticalHeader().hide()
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setToolTip(
            "Click, Shift-click or Ctrl-click to pick frames. Dimmed frames don't match the "
            "profile but can still be picked."
        )
        self.table.itemSelectionChanged.connect(self._update_summary)

        select_matching = QPushButton("Select matching")
        select_matching.setToolTip("Pick every frame that isn't dimmed.")
        select_matching.clicked.connect(self.select_matching)
        self.summary = QLabel()
        self.meter = ProgressMeter()

        self.buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel
        )
        self.ok = self.buttons.button(QDialogButtonBox.StandardButton.Ok)
        self.ok.setText(f"Import {kind.value}")
        self.ok.setToolTip("File the picked frames into the library.")
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)

        bottom = QHBoxLayout()
        bottom.addWidget(select_matching)
        bottom.addWidget(self.summary, 1)
        bottom.addWidget(self.buttons)

        layout = QVBoxLayout(self)
        layout.addLayout(folder_row)
        layout.addLayout(filter_row)
        layout.addWidget(self.table, 1)
        layout.addWidget(self.meter)
        layout.addLayout(bottom)
        self.load(Path(folder))

    def _any_exif_checked(self) -> bool:
        return any(box.isChecked() for box in self.checks.values())

    def load(self, folder: Path) -> None:
        self._stop()
        self.folder.setText(str(folder))
        self.infos.clear()
        self._all_paths = raw_files(folder)
        self._mtimes = {path: _file_mtime(path) for path in self._all_paths}

        dates = sorted(
            {dt.strftime("%Y-%m-%d") for dt in self._mtimes.values() if dt is not None},
            reverse=True,
        )
        self.date_filter.blockSignals(True)
        self.date_filter.clear()
        self.date_filter.addItem("All dates", "")
        for day in dates:
            self.date_filter.addItem(day, day)
        self.date_filter.setCurrentIndex(0)
        self.date_filter.blockSignals(False)

        self._apply_date_filter()

    def _apply_date_filter(self) -> None:
        self._stop()
        selected_day = self.date_filter.currentData() or ""
        if selected_day:
            self._paths = [
                p
                for p in self._all_paths
                if self._mtimes.get(p) is not None
                and self._mtimes[p].strftime("%Y-%m-%d") == selected_day
            ]
        else:
            self._paths = list(self._all_paths)
        self._populate_table()
        if self._any_exif_checked():
            self._start_exif_scan()
        else:
            self.meter.finish()

    def _populate_table(self) -> None:
        self.table.setUpdatesEnabled(False)
        self.table.setSortingEnabled(False)
        self.table.clearSelection()
        self.table.setRowCount(len(self._paths))
        for row, path in enumerate(self._paths):
            name = QTableWidgetItem(path.name)
            name.setData(Qt.ItemDataRole.UserRole, str(path))
            self.table.setItem(row, 0, name)
            info = self.infos.get(path)
            if info is not None:
                cells = _cells(info, self._mtimes.get(path))
            else:
                when = self._mtimes.get(path)
                taken = when.strftime("%Y-%m-%d %H:%M") if when else UNKNOWN
                cells = [UNKNOWN, UNKNOWN, UNKNOWN, UNKNOWN, taken]
            for column, text in enumerate(cells, start=1):
                self.table.setItem(row, column, QTableWidgetItem(text))
            self._restyle(row)
        self.table.setSortingEnabled(True)
        self.table.setUpdatesEnabled(True)
        self._update_summary()

    def _start_exif_scan(self) -> None:
        missing = [p for p in self._paths if p not in self.infos]
        if not missing:
            self.meter.finish()
            return
        self._stop()
        self.table.setSortingEnabled(False)
        self._scan_total = len(missing)
        self._scan_done = 0
        self.meter.set_fraction(0.0, f"Reading EXIF 0/{self._scan_total}")
        self._worker = ExifReader(missing, self.reader)
        self._worker.batch_read.connect(self._batch_read)
        self._worker.finished.connect(self._read_done)
        self._worker.start()

    def _exif_filter_toggled(self) -> None:
        if self._any_exif_checked():
            self._start_exif_scan()
        else:
            self._stop()
            self.meter.finish()
        self._restyle_all()

    def wait_for_exif(self) -> None:
        if self._worker:
            self._worker.wait()
        QApplication.processEvents()

    def _row_index(self) -> dict[Path, int]:
        return {self._path(row): row for row in range(self.table.rowCount())}

    def _batch_read(self, batch: list[tuple[Path, FrameInfo]]) -> None:
        if self.sender() is not self._worker:
            return
        rows = self._row_index()
        self.table.setUpdatesEnabled(False)
        for path, info in batch:
            self.infos[path] = info
            row = rows.get(path)
            if row is not None:
                for column, text in enumerate(_cells(info, self._mtimes.get(path)), start=1):
                    self.table.item(row, column).setText(text)
                self._restyle(row)
        self.table.setUpdatesEnabled(True)
        self._scan_done += len(batch)
        total = max(self._scan_total, 1)
        self.meter.set_fraction(
            min(self._scan_done / total, 1.0), f"Reading EXIF {self._scan_done}/{total}"
        )
        self._update_summary()

    def _read_done(self) -> None:
        if self.sender() is self._worker:
            self.meter.finish()
            self.table.setSortingEnabled(True)

    def _path(self, row: int) -> Path:
        return Path(self.table.item(row, 0).data(Qt.ItemDataRole.UserRole))

    def problems(self, path: Path) -> list[Check] | None:
        """Enabled checks the frame fails; None while its EXIF hasn't been read yet."""
        if not self._any_exif_checked():
            return []
        info = self.infos.get(path)
        if info is None:
            return None
        return [
            check
            for check, box in self.checks.items()
            if box.isChecked() and fits(self.kind, check, info, self.profile) is False
        ]

    def matches(self, path: Path) -> bool:
        return self.problems(path) == []

    def _restyle(self, row: int) -> None:
        path = self._path(row)
        failed = self.problems(path) or []
        palette = self.table.palette()
        group = QPalette.ColorGroup.Disabled if failed else QPalette.ColorGroup.Active
        brush = palette.brush(group, QPalette.ColorRole.Text)
        info = self.infos.get(path)
        for column in range(len(COLUMNS)):
            item = self.table.item(row, column)
            item.setForeground(brush)
            tip = ""
            if failed:
                tip = "Doesn't match the profile: " + ", ".join(c.value for c in failed) + "."
            if info is not None and column in CHECK_COLUMN.values() and item.text() == UNKNOWN:
                tip = UNKNOWN_TIP
            item.setToolTip(tip)

    def _restyle_all(self) -> None:
        self.table.setUpdatesEnabled(False)
        for row in range(self.table.rowCount()):
            self._restyle(row)
        self.table.setUpdatesEnabled(True)
        self._update_summary()

    def is_dimmed(self, path: Path) -> bool:
        return bool(self.problems(path))

    def select_matching(self) -> None:
        self.table.clearSelection()
        mode = self.table.selectionMode()
        self.table.setSelectionMode(QAbstractItemView.SelectionMode.MultiSelection)
        for row in range(self.table.rowCount()):
            if self.matches(self._path(row)):
                self.table.selectRow(row)
        self.table.setSelectionMode(mode)

    def selected_paths(self) -> list[Path]:
        rows = sorted(index.row() for index in self.table.selectionModel().selectedRows())
        return [self._path(row) for row in rows]

    def _update_summary(self) -> None:
        total = len(self._paths)
        matching = sum(self.matches(path) for path in self._paths)
        picked = len(self.table.selectionModel().selectedRows())
        if not total:
            self.summary.setText("No raw frames in this folder.")
        else:
            self.summary.setText(f"{matching} of {total} match · {picked} picked")
        self.ok.setEnabled(picked > 0)

    def _browse(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Folder with frames", self.folder.text())
        if folder:
            self.load(Path(folder))

    def _stop(self) -> None:
        if self._worker:
            self._worker.requestInterruption()
            self._worker.wait()
            self._worker = None

    def done(self, result: int) -> None:
        self._stop()
        super().done(result)
