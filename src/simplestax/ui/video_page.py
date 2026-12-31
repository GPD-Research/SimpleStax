"""Streamlined video workflow for Moon & Planets: pick a clip, preview sharpest frames, stack."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path

from PySide6.QtCore import QProcess, QSize, Qt, Signal
from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QDoubleSpinBox,
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from simplestax.engines import pss
from simplestax.frames import VIDEO_SUFFIXES
from simplestax.planning import calibration_recommendation_note
from simplestax.settings import Preferences
from simplestax.stacking import (
    FrameGroup,
    StackJob,
    engine_command,
    output_folder,
    parse_engine_line,
)
from simplestax.stages import Stage
from simplestax.subjects import Subject
from simplestax.ui.widgets import (
    ImageViewerDialog,
    KeepPercentControl,
    ProgressMeter,
    mark_next_step,
)


class VideoPage(QWidget):
    """Direct video picker -> ffmpeg extraction & sharpness preview -> PSS stack -> Finish."""

    stacked = Signal(dict)
    finish_requested = Signal()

    def __init__(self, preferences: Preferences) -> None:
        super().__init__()
        self.preferences = preferences
        self._subject: Subject | None = None
        self._process: QProcess | None = None
        self._mode = ""  # "extract" | "stack" | "install"
        self._buffer = b""
        self._error = ""
        self._extracted: dict | None = None
        self._preview_dir: Path | None = None
        self._pss: str | None = pss.find_executable()
        self.result: dict | None = None

        heading = QLabel(f"<h2>{Stage.VIDEO.title}</h2><p>{Stage.VIDEO.blurb}</p>")
        heading.setWordWrap(True)

        self.video_path = QLineEdit(readOnly=True)
        self.video_path.setPlaceholderText(
            "Choose a Moon or planet video (.mp4, .mts, .mov, .avi, .ser)…"
        )
        self.video_path.setToolTip("The video file to extract frames from and stack.")
        self.browse_button = QPushButton("Choose video…")
        self.browse_button.setToolTip("Pick a video file directly from disk.")
        self.browse_button.clicked.connect(self._pick_video)
        pick_row = QHBoxLayout()
        pick_row.addWidget(self.video_path, 1)
        pick_row.addWidget(self.browse_button)

        self.target = QLineEdit()
        self.target.setPlaceholderText("e.g. Saturn, Jupiter, Moon")
        self.target.setToolTip(
            "Optional target name used for the output stack folder and FITS header."
        )
        self.focal = QDoubleSpinBox(minimum=1, maximum=5000, value=500, suffix=" mm")
        self.focal.setDecimals(1)
        self.focal.setToolTip("Lens or telescope focal length used for this clip (optional).")
        self.aperture = QDoubleSpinBox(minimum=0.7, maximum=64, value=6.3, prefix="f/")
        self.aperture.setDecimals(1)
        self.aperture.setToolTip("Lens or telescope aperture used for this clip (optional).")
        self.library_path = QLineEdit(str(self.preferences.library_root), readOnly=True)
        self.library_path.setToolTip(
            "Library folder where stacked outputs (stacks/<Target>/...) are saved."
        )
        self.library_button = QPushButton("Library…")
        self.library_button.setToolTip("Choose the top-level library folder for saving stacks.")
        self.library_button.clicked.connect(self._pick_library)

        meta_row = QHBoxLayout()
        meta_row.addWidget(QLabel("Target"))
        meta_row.addWidget(self.target, 1)
        meta_row.addWidget(QLabel("Lens"))
        meta_row.addWidget(self.focal)
        meta_row.addWidget(self.aperture)
        meta_row.addWidget(QLabel("Save to"))
        meta_row.addWidget(self.library_path, 2)
        meta_row.addWidget(self.library_button)

        self.keep_percent = KeepPercentControl(default=pss.STACK_PERCENT)
        self.keep_percent.setToolTip(
            "Percentage of the sharpest extracted frames that PSS keeps and stacks (1–100%). "
            "Recommended: 10–25% for turbulent seeing; raise up to 100% on very steady nights."
        )
        self.extract_button = QPushButton("Extract & Preview")
        self.extract_button.setToolTip(
            "Extract and centre frames with ffmpeg, rank sharpness, and preview the best frames."
        )
        self.extract_button.clicked.connect(self.start_extract)
        self.install_button = QPushButton("Install PSS")
        self.install_button.setToolTip(
            "Install PlanetarySystemStacker in its own folder (~300 MB) so video stacking can run."
        )
        self.install_button.clicked.connect(self.install_pss)
        self.stack_button = QPushButton("Stack best frames")
        self.stack_button.setToolTip("Stack the extracted sharpest frames in PSS.")
        self.stack_button.clicked.connect(self.start_stack)
        self.cancel_button = QPushButton("Cancel")
        self.cancel_button.setToolTip("Stop the current extraction or stacking run.")
        self.cancel_button.clicked.connect(self.cancel)
        self.finish_button = QPushButton("Continue to Finish")
        self.finish_button.setToolTip("Open the stacked image on the Finish step.")
        self.finish_button.clicked.connect(self.finish_requested.emit)

        action_row = QHBoxLayout()
        action_row.addWidget(self.extract_button)
        action_row.addWidget(QLabel("Keep sharpest"))
        action_row.addWidget(self.keep_percent)
        action_row.addWidget(self.install_button)
        action_row.addWidget(self.stack_button)
        action_row.addWidget(self.cancel_button)
        action_row.addWidget(self.finish_button)
        action_row.addStretch()

        self.meter = ProgressMeter()
        self.status = QLabel(wordWrap=True)
        self.recommendation = QLabel(wordWrap=True)

        self.thumb_container = QWidget()
        self.thumb_layout = QHBoxLayout(self.thumb_container)
        self.thumb_layout.setAlignment(Qt.AlignmentFlag.AlignLeft)
        self.thumbs = QScrollArea()
        self.thumbs.setWidgetResizable(True)
        self.thumbs.setWidget(self.thumb_container)
        self.thumbs.setMinimumHeight(180)

        layout = QVBoxLayout(self)
        layout.addWidget(heading)
        layout.addLayout(pick_row)
        layout.addLayout(meta_row)
        layout.addLayout(action_row)
        layout.addWidget(self.meter)
        layout.addWidget(self.status)
        layout.addWidget(self.thumbs, 1)
        layout.addWidget(self.recommendation)
        self._update_buttons()

    def set_subject(self, current: Subject) -> None:
        self._subject = current
        self._pss = pss.find_executable()
        self.library_path.setText(str(self.preferences.library_root))
        self.recommendation.setText(calibration_recommendation_note(current, 100))
        self._update_buttons()

    def _pick_library(self) -> None:
        chosen = QFileDialog.getExistingDirectory(
            self, "Choose output library folder", str(self.preferences.library_root)
        )
        if chosen:
            self.preferences.library_root = Path(chosen)
            self.library_path.setText(chosen)

    def cleanup(self) -> None:
        if self._preview_dir is not None:
            shutil.rmtree(self._preview_dir, ignore_errors=True)
            self._preview_dir = None

    def set_video(self, path: Path) -> None:
        self.cleanup()
        self.video_path.setText(str(path))
        self._extracted = None
        self.result = None
        self._clear_thumbs()
        self.status.setText(f"Ready to extract frames from {path.name}.")
        self._update_buttons()

    def video_file_filter(self) -> str:
        patterns = " ".join(f"*{ext} *{ext.upper()}" for ext in VIDEO_SUFFIXES)
        return f"Astrophotography videos ({patterns});;All files (*)"

    def _pick_video(self) -> None:
        current = self.video_path.text()
        start = str(Path(current).parent) if current else str(Path.home())
        chosen, _ = QFileDialog.getOpenFileName(
            self, "Choose video", start, self.video_file_filter()
        )
        if chosen:
            self.set_video(Path(chosen))

    def _clear_thumbs(self) -> None:
        while self.thumb_layout.count():
            item = self.thumb_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()

    def _update_buttons(self) -> None:
        running = self._process is not None
        has_video = bool(self.video_path.text())
        has_extracted = self._extracted is not None
        missing_pss = self._pss is None
        self.browse_button.setEnabled(not running)
        self.extract_button.setEnabled(has_video and not running)
        self.keep_percent.setEnabled(not running)
        self.install_button.setVisible(missing_pss)
        self.install_button.setEnabled(missing_pss and not running)
        self.stack_button.setEnabled(has_extracted and not missing_pss and not running)
        self.cancel_button.setEnabled(running)
        self.finish_button.setEnabled(self.result is not None and not running)

        mark_next_step(self.browse_button, not has_video and not running)
        mark_next_step(self.extract_button, has_video and not has_extracted and not running)
        mark_next_step(self.install_button, has_extracted and missing_pss and not running)
        mark_next_step(
            self.stack_button,
            has_extracted and not missing_pss and self.result is None and not running,
        )
        mark_next_step(self.finish_button, self.result is not None and not running)

    def _start_process(self, mode: str, command: list[str], start_msg: str) -> None:
        self._mode = mode
        self._error = ""
        self._buffer = b""
        self.meter.set_fraction(0.0, start_msg)
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.ProcessChannelMode.SeparateChannels)
        process.readyReadStandardOutput.connect(self._read)
        process.finished.connect(self._finished)
        self._process = process
        self._update_buttons()
        process.start(command[0], command[1:])

    def start_extract(self) -> None:
        if not self.video_path.text() or self._process is not None:
            return
        video = Path(self.video_path.text())
        self.cleanup()
        root = Path(self.preferences.library_root)
        root.mkdir(parents=True, exist_ok=True)
        self._preview_dir = Path(tempfile.mkdtemp(prefix=".video-preview-", dir=root))
        self._extracted = None
        self.result = None
        self._clear_thumbs()
        base = engine_command(video, "planetary-extract")
        self._start_process("extract", [*base, str(self._preview_dir)], f"extracting {video.name}")

    def install_pss(self) -> None:
        if self._process is not None:
            return
        cmd = engine_command(Path("unused"), "pss-install")[:-1]
        self._start_process("install", cmd, "installing PSS")

    def _next_stack_folder(self, subject_name: str) -> Path:
        base = output_folder(self.preferences.library_root, subject_name)
        folder, n = base, 2
        while folder.exists():
            folder = base.with_name(f"{base.name}_{n}")
            n += 1
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def start_stack(self) -> None:
        if self._extracted is None or self._process is not None:
            return
        source = self._extracted["frames_dir"]
        workflow = self._subject.key if self._subject else "lunar"
        default_name = self._subject.name if self._subject else "Moon"
        target_name = self.target.text().strip() or default_name
        out = self._next_stack_folder(target_name)
        job = StackJob(
            groups=[FrameGroup("video", [source])],
            output=str(out),
            subject=target_name,
            workflow=workflow,
            stack_percent=self.keep_percent.value(),
        )
        job_path = out / "job.json"
        job_path.write_text(job.to_json())
        self.result = None
        self._start_process(
            "stack",
            engine_command(job_path, "planetary"),
            f"stacking sharpest {self.keep_percent.value()}%",
        )

    def cancel(self) -> None:
        if self._process is not None:
            self._process.kill()

    def _read(self) -> None:
        if self._process is None:
            return
        self._buffer += bytes(self._process.readAllStandardOutput())
        while b"\n" in self._buffer:
            line, self._buffer = self._buffer.split(b"\n", 1)
            message = parse_engine_line(line.decode(errors="replace"))
            if message is None:
                continue
            if "progress" in message:
                self.meter.set_fraction(message["progress"], message.get("message", ""))
            if "error" in message:
                self._error = message["error"]
            if "result" in message:
                self._handle_result(message["result"])

    def _handle_result(self, payload: dict) -> None:
        if self._mode == "extract":
            self._extracted = payload
            self._show_extracted(payload)
        elif self._mode == "install":
            self._pss = payload.get("pss") or pss.find_executable()
            self.status.setText("PSS is installed and ready to stack.")
        elif self._mode == "stack":
            self.result = payload
            self.status.setText(
                f"Stacked sharpest {payload.get('stack_percent', self.keep_percent.value())}% "
                f"of frames. Saved {Path(payload['fits']).name}."
            )
            self.stacked.emit(payload)

    def _show_extracted(self, payload: dict) -> None:
        self._clear_thumbs()
        if payload.get("direct"):
            self.status.setText(
                f"{payload['video']} is a SER file and goes straight to PSS — "
                "click Stack best frames."
            )
            return
        count = payload.get("extracted", 0)
        thumbs = payload.get("thumbnails", [])
        frames_dir = payload.get("frames_dir", "")
        self.status.setText(
            f"Extracted {count} centred frames from {payload['video']}. "
            f"Showing the top {len(thumbs)} sharpest — adjust Keep sharpest %, then click Stack."
        )
        for rank, item in enumerate(thumbs, start=1):
            card = QWidget()
            vbox = QVBoxLayout(card)
            vbox.setContentsMargins(4, 4, 4, 4)
            thumb_path = Path(item["path"])
            frame_name = item.get("frame", "")
            full_path = Path(frames_dir) / frame_name if frames_dir and frame_name else thumb_path
            inspect_path = full_path if full_path.exists() else thumb_path
            btn = QPushButton()
            btn.setFlat(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip("Click to inspect this extracted frame at full resolution.")
            pix = QPixmap(str(thumb_path))
            if not pix.isNull():
                scaled = pix.scaled(140, 140, Qt.AspectRatioMode.KeepAspectRatio)
                btn.setIcon(QIcon(scaled))
                btn.setIconSize(QSize(scaled.width(), scaled.height()))
                btn.setFixedSize(scaled.width() + 8, scaled.height() + 8)
            btn.clicked.connect(lambda _checked=False, p=inspect_path: self._inspect_frame(p))
            caption = QLabel(f"#{rank}  score {item['score']:g}")
            caption.setAlignment(Qt.AlignmentFlag.AlignCenter)
            vbox.addWidget(btn, alignment=Qt.AlignmentFlag.AlignCenter)
            vbox.addWidget(caption)
            self.thumb_layout.addWidget(card)

    def _inspect_frame(self, path: Path) -> None:
        dialog = ImageViewerDialog(path, parent=self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        dialog.exec()

    def _finished(self, code: int, _status) -> None:
        process = self._process
        self._process = None
        if code != 0 and not self._error and process is not None:
            stderr = bytes(process.readAllStandardError()).decode(errors="replace").strip()
            self._error = stderr[-300:] or f"Process exited with code {code}."
        if self._error:
            self.status.setText(self._error)
            self.meter.set_fraction(0.0, "failed")
        self._update_buttons()
