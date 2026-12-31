"""Tests for cross-stage workflow polish: tenths, 4-box Import counter, darks night override,
Stack slider scale + quality indicator, and Finish frame summary."""

from __future__ import annotations

from datetime import datetime

import numpy as np
from PySide6.QtCore import QSettings, Qt

from simplestax.frames import FrameInfo, FrameKind
from simplestax.library import Library, Profile, Session
from simplestax.output import write_fits
from simplestax.planning import CalibrationPlan
from simplestax.settings import Preferences
from simplestax.stacking import FrameGroup, StackJob
from simplestax.ui.import_page import COUNT_GREEN, COUNT_RED, COUNT_YELLOW, import_count_color
from simplestax.ui.main_window import MainWindow
from simplestax.ui.stack_pages import (
    STACK_GREEN,
    STACK_RED,
    STACK_YELLOW,
    StackSelection,
    stack_kept_color,
)


def _prefs(tmp_path) -> Preferences:
    prefs = Preferences(QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat))
    prefs.library_root = tmp_path / "lib"
    return prefs


def test_focal_length_uses_tenths(qapp, tmp_path):
    win = MainWindow(_prefs(tmp_path))
    assert win.plan_page.focal.decimals() == 1
    assert win.import_page.focal.decimals() == 1
    win.close()


def test_import_count_color_thresholds():
    assert import_count_color(45, 50) == COUNT_GREEN  # 90%
    assert import_count_color(50, 50) == COUNT_GREEN  # 100%
    assert import_count_color(44, 50) == COUNT_YELLOW  # 88%
    assert import_count_color(38, 50) == COUNT_YELLOW  # 76%
    assert import_count_color(37, 50) == COUNT_RED  # 74%
    assert import_count_color(0, 50) == COUNT_RED


def test_import_four_box_counter_and_dark_night_override(qapp, tmp_path, monkeypatch):
    prefs = _prefs(tmp_path)
    win = MainWindow(prefs)
    win.subject_box.setCurrentIndex(win.subject_box.findData("galaxy"))
    win.plan_page.lights.setValue(10)
    win.import_page.focal.setValue(500.0)
    win.import_page.f_number.setValue(6.3)
    win.import_page.exposure.setCurrentText("20s")
    win.import_page.iso.setValue(640)
    win.import_page.subject_name.setCurrentText("M31")

    # Seed 9 lights on Dec 29 (90% of 10 -> green)
    dt_lights = datetime(2026, 12, 29, 22, 0)
    light_files = []
    light_infos = {}
    for i in range(9):
        p = tmp_path / f"L{i}.arw"
        p.write_bytes(b"raw")
        light_files.append(p)
        light_infos[p] = FrameInfo(
            taken=dt_lights, exposure_s=20.0, iso=640, focal_mm=500.0, f_number=6.3
        )

    win.import_page.import_paths(FrameKind.LIGHT, light_files, light_infos)
    win.import_page.wait_for_import()

    assert win.import_page.count_cards[FrameKind.LIGHT].count_label.text() == "9"
    assert win.import_page.count_cards[FrameKind.LIGHT].rec_label.text() == "/ 10"
    assert win.import_page.count_cards[FrameKind.LIGHT].current_color() == COUNT_GREEN

    # Import darks dated on an earlier night (Dec 20) with temperature-match override accepted
    dt_darks = datetime(2026, 12, 20, 22, 0)
    dark_files = []
    dark_infos = {}
    for i in range(5):
        p = tmp_path / f"D{i}.arw"
        p.write_bytes(b"raw")
        dark_files.append(p)
        dark_infos[p] = FrameInfo(taken=dt_darks, exposure_s=20.0, iso=640)

    prompted = []

    def _fake_confirm_dark_night(items, lights_night):
        prompted.append((len(items), lights_night))
        return "override"

    monkeypatch.setattr(win.import_page, "confirm_dark_night", _fake_confirm_dark_night)
    win.import_page.import_paths(FrameKind.DARK, dark_files, dark_infos)
    win.import_page.wait_for_import()

    assert prompted == [(5, "2026-12-29")]
    assert win.import_page.count_cards[FrameKind.DARK].count_label.text() == "5"
    win.close()


def test_stack_slider_scale_and_kept_vs_recommended_colors(qapp, tmp_path):
    assert stack_kept_color(50, 50) == STACK_GREEN
    assert stack_kept_color(45, 50) == STACK_YELLOW  # 90%
    assert stack_kept_color(44, 50) == STACK_RED  # 88%

    prefs = _prefs(tmp_path)
    win = MainWindow(prefs)
    win.subject_box.setCurrentIndex(win.subject_box.findData("galaxy"))
    assert [lbl.text() for lbl in win.stack_page.keep_percent.scale_labels] == [
        "25%",
        "50%",
        "75%",
    ]

    # Case 1: Shoot recommends 50, user selected 50 lights
    win.stack_page.set_plan(CalibrationPlan(lights=50, darks=20, flats=20, bias=20))
    lib = Library(prefs.library_root)
    p500 = Profile(500.0, 6.3, 20.0, 640)
    win.stack_page.set_selection(
        StackSelection(lib, "M31", [Session("2026-12-29", p500, 50)], set())
    )
    win.stack_page.keep_percent.setValue(100)
    assert win.stack_page.keep_quality_color() == STACK_GREEN
    win.stack_page.keep_percent.setValue(92)
    assert win.stack_page.keep_quality_color() == STACK_YELLOW
    win.stack_page.keep_percent.setValue(80)
    assert win.stack_page.keep_quality_color() == STACK_RED

    # Case 2: Shoot recommends 50, user selected 100 lights -> green all the way down to 50%
    win.stack_page.set_selection(
        StackSelection(lib, "M31", [Session("2026-12-29", p500, 100)], set())
    )
    win.stack_page.keep_percent.setValue(50)
    assert win.stack_page.kept_light_count() == 50
    assert win.stack_page.keep_quality_color() == STACK_GREEN
    win.stack_page.keep_percent.setValue(46)
    assert win.stack_page.keep_quality_color() == STACK_YELLOW
    win.stack_page.keep_percent.setValue(40)
    assert win.stack_page.keep_quality_color() == STACK_RED
    win.close()


def test_finish_page_shows_actual_frame_count_summary(qapp, tmp_path):
    prefs = _prefs(tmp_path)
    win = MainWindow(prefs)
    fits_path = tmp_path / "stack.fits"
    rgb = np.full((3, 16, 16), 0.2, dtype=np.float32)
    write_fits(fits_path, rgb)

    win.stack_page._last_job = StackJob(
        groups=[
            FrameGroup(
                night="2026-12-29",
                lights=[f"L{i}.arw" for i in range(50)],
                darks=[f"D{i}.arw" for i in range(20)],
                flats=[f"F{i}.arw" for i in range(20)],
                bias=[f"B{i}.arw" for i in range(25)],
            )
        ],
        output=str(tmp_path),
        subject="M31",
    )
    win.stack_page.show_result(
        {
            "fits": str(fits_path),
            "tiff": str(tmp_path / "stack.tif"),
            "preview": str(tmp_path / "stack_preview.png"),
            "stacked": 45,
            "skipped": [],
            "stack_percent": 90,
            "rejected_percent": 0.5,
        }
    )
    text = win.finish_page.frame_summary.text()
    assert not win.finish_page.frame_summary.isHidden()
    assert text == "45 of 50 lights (90% kept), 20 darks, 20 flats, 25 bias."
    assert (
        win.finish_page.frame_summary.textInteractionFlags()
        & Qt.TextInteractionFlag.TextSelectableByMouse
    )
    win.close()


def test_video_page_uppercase_mp4_filter_and_target_output(qapp, preferences, tmp_path):
    win = MainWindow(preferences)
    win.subject_box.setCurrentIndex(win.subject_box.findData("planetary"))
    vp = win.video_page

    filt = vp.video_file_filter()
    assert "*.mp4" in filt and "*.MP4" in filt
    assert "*.mov" in filt and "*.MOV" in filt
    assert "*.ser" in filt and "*.SER" in filt

    assert vp.library_path.text() == str(preferences.library_root)
    vp.target.setText("Saturn")
    folder = vp._next_stack_folder(vp.target.text().strip())
    assert folder.parent.name == "Saturn"
    assert folder.parent.parent.name == "stacks"
    win.close()
