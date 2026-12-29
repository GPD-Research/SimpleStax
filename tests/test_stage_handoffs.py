"""Tests for Plan -> Import and Import -> Calibrate stage handoffs."""

from __future__ import annotations

import os
from datetime import datetime

from PySide6.QtCore import QSettings

from simplestax.frames import FrameKind
from simplestax.library import Library, Profile
from simplestax.settings import Preferences
from simplestax.stages import Stage
from simplestax.ui.main_window import MainWindow


def _prefs(tmp_path) -> Preferences:
    prefs = Preferences(QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat))
    prefs.library_root = tmp_path / "lib"
    return prefs


def test_plan_target_and_lens_transfer_to_import_and_stay_editable(qapp, tmp_path):
    win = MainWindow(_prefs(tmp_path))
    win.subject_box.setCurrentIndex(win.subject_box.findData("galaxy"))

    # Typing Target and lens settings in Plan transfers to Import
    win.plan_page.focal.setValue(500.0)
    win.plan_page.f_number.setValue(6.3)
    win.plan_page.target.setText("M31")
    assert win.import_page.focal.value() == 500.0
    assert win.import_page.f_number.value() == 6.3
    assert win.import_page.subject_name.currentText() == "M31"

    # Editing Target again updates Import while it still matches the Plan target
    win.plan_page.target.setText("M42")
    assert win.import_page.subject_name.currentText() == "M42"

    # Manually editing Subject in Import is preserved even if Plan's Target changes later
    win.import_page.subject_name.setCurrentText("Orion Wide")
    win.plan_page.target.setText("M45")
    assert win.import_page.subject_name.currentText() == "Orion Wide"
    win.close()


def test_import_subject_and_gear_inform_calibrate_page(qapp, tmp_path):
    prefs = _prefs(tmp_path)
    prefs.camera_model = "Sony ILCE-7RM3A"
    lib = Library(prefs.library_root)

    # Seed two subjects and two lens profiles under M42 so alphabetical order != imported subject
    f1, f2, f3 = tmp_path / "a.arw", tmp_path / "b.arw", tmp_path / "c.arw"
    for f in (f1, f2, f3):
        f.write_bytes(b"raw")
    night_old = datetime(2026, 12, 20, 22, 0)
    night_new = datetime(2026, 12, 29, 22, 0)
    p85 = Profile(85.0, 1.8, 2.0, 1600)
    p500 = Profile(500.0, 6.3, 20.0, 640)

    t_old = night_old.timestamp()
    t_new = night_new.timestamp()
    os.utime(f1, (t_old, t_old))
    os.utime(f2, (t_new, t_new))
    os.utime(f3, (t_old, t_old))

    lib.import_frames(lib.plan_import([f1], FrameKind.LIGHT, p85, subject="Andromeda"), p85)
    lib.import_frames(lib.plan_import([f2], FrameKind.LIGHT, p85, subject="M42"), p85)
    lib.import_frames(lib.plan_import([f3], FrameKind.LIGHT, p500, subject="M42"), p500)

    win = MainWindow(prefs)
    win.subject_box.setCurrentIndex(win.subject_box.findData("nebula"))
    win.import_page.focal.setValue(500.0)
    win.import_page.f_number.setValue(6.3)
    win.import_page.exposure.setCurrentText("20s")
    win.import_page.iso.setValue(640)
    win.import_page.subject_name.setCurrentText("M42")

    win.show_stage(Stage.CALIBRATE)

    # Calibrate defaults to Import's subject ("M42", not alphabetical first "Andromeda")
    assert win.calibrate_page.subject_name.currentText() == "M42"
    # Active camera + lens context is shown on Calibrate
    assert "Sony ILCE-7RM3A" in win.calibrate_page.context_label.text()
    assert "500 mm f/6.3" in win.calibrate_page.context_label.text()
    # The 500 mm f/6.3 session is pre-ticked instead of the newer 85 mm session
    checked = win.calibrate_page.checked_sessions()
    assert len(checked) == 1
    assert checked[0].profile == p500
    win.close()


def test_camera_seen_does_not_overwrite_import_lens(qapp, tmp_path):
    prefs = _prefs(tmp_path)
    win = MainWindow(prefs)
    win.subject_box.setCurrentIndex(win.subject_box.findData("lunar_hdr"))
    win.plan_page.focal.setValue(50.0)
    win.plan_page.f_number.setValue(1.8)

    # Simulate EXIF from imported Moon HDR lights setting Import's lens, then emitting camera_seen
    win.import_page.focal.setValue(500.0)
    win.import_page.f_number.setValue(6.3)
    win.import_page.camera_seen.emit("ILCE-6000")

    assert win.import_page.focal.value() == 500.0
    assert win.import_page.f_number.value() == 6.3
    win.close()


def test_switching_to_moon_hdr_does_not_inherit_galaxy_target(qapp, tmp_path):
    prefs = _prefs(tmp_path)
    win = MainWindow(prefs)
    win.subject_box.setCurrentIndex(win.subject_box.findData("galaxy"))
    win.plan_page.target.setText("M31")
    assert win.import_page.subject_name.currentText() == "M31"

    win.subject_box.setCurrentIndex(win.subject_box.findData("lunar_hdr"))
    assert win.import_page.subject_name.currentText() == "Moon HDR"

    # Switching back to Galaxy restores the Plan target
    win.subject_box.setCurrentIndex(win.subject_box.findData("galaxy"))
    assert win.import_page.subject_name.currentText() == "M31"
    win.close()


def test_calibrate_subject_handoff_matches_case_insensitively(qapp, tmp_path):
    prefs = _prefs(tmp_path)
    lib = Library(prefs.library_root)
    f1, f2 = tmp_path / "a.arw", tmp_path / "b.arw"
    f1.write_bytes(b"raw")
    f2.write_bytes(b"raw")
    p500 = Profile(500.0, 6.3, 20.0, 640)
    lib.import_frames(lib.plan_import([f1], FrameKind.LIGHT, p500, subject="Andromeda"), p500)
    lib.import_frames(lib.plan_import([f2], FrameKind.LIGHT, p500, subject="M42"), p500)

    win = MainWindow(prefs)
    win.subject_box.setCurrentIndex(win.subject_box.findData("nebula"))
    win.import_page.subject_name.setCurrentText("m42")

    win.show_stage(Stage.CALIBRATE)

    assert win.calibrate_page.subject_name.currentText() == "M42"
    win.close()
