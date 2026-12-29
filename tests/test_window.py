from simplestax.stages import Stage
from simplestax.ui.main_window import MainWindow


def test_streamlined_default_workflows_and_advanced_toggle(qapp, preferences):
    window = MainWindow(preferences)
    # Default subject is Planets (planetary): simplified 2-step Video -> Finish flow.
    assert window.visible_stages() == [Stage.VIDEO, Stage.FINISH]
    assert window.current_stage() is Stage.VIDEO
    assert window.import_page.subject_name.currentText() == "Planets"

    window.subject_box.setCurrentIndex(window.subject_box.findData("lunar"))
    assert window.visible_stages() == [Stage.VIDEO, Stage.FINISH]
    assert window.import_page.subject_name.currentText() == "Moon"

    # Moon HDR defaults to lights-only Import -> Stack -> Finish (no Calibrate).
    window.subject_box.setCurrentIndex(window.subject_box.findData("lunar_hdr"))
    assert window.visible_stages() == [Stage.IMPORT, Stage.STACK, Stage.FINISH]
    assert window.import_page.subject_name.currentText() == "Moon HDR"

    # Turning on Advanced restores full Import / Calibrate / Stack / Finish controls.
    window.advanced_box.setChecked(True)
    assert Stage.CALIBRATE in window.visible_stages()


def test_guided_steps_follow_the_per_subject_switch(qapp, preferences):
    preferences.last_subject = "galaxy"
    window = MainWindow(preferences)
    deep_sky_stages = [s for s in Stage if s is not Stage.VIDEO]
    assert window.visible_stages() == deep_sky_stages
    assert window.current_stage() is Stage.PLAN

    window.guided_box.setChecked(False)
    assert Stage.PLAN not in window.visible_stages()
    assert window.current_stage() is Stage.IMPORT
    assert preferences.wizard_enabled(window.subject.key) is False

    window.subject_box.setCurrentIndex(window.subject_box.findData("nebula"))
    assert window.guided and Stage.PLAN in window.visible_stages()

    window.subject_box.setCurrentIndex(window.subject_box.findData("galaxy"))
    assert not window.guided


def test_skip_to_import(qapp, preferences):
    preferences.last_subject = "nebula"
    window = MainWindow(preferences)
    window.plan_page.skip_requested.emit()
    assert window.current_stage() is Stage.IMPORT


def test_wizard_off_on_start(qapp, preferences):
    preferences.last_subject = "nebula"
    preferences.wizard_on_start = False
    assert MainWindow(preferences).current_stage() is Stage.IMPORT


def test_video_page_preview_and_keep_percent(qapp, preferences, tmp_path):
    window = MainWindow(preferences)
    clip = tmp_path / "moon.MTS"
    clip.write_bytes(b"mts")
    window.video_page.set_video(clip)
    assert window.video_page.extract_button.isEnabled()
    assert not window.video_page.stack_button.isEnabled()

    thumb = tmp_path / "rank_01.png"
    from PySide6.QtGui import QImage

    img = QImage(32, 32, QImage.Format.Format_RGB888)
    img.fill(0xFFFFFF)
    img.save(str(thumb))
    window.video_page._mode = "extract"
    window.video_page._handle_result(
        {
            "frames_dir": str(tmp_path),
            "video": "moon.MTS",
            "extracted": 42,
            "skipped": [],
            "thumbnails": [{"path": str(thumb), "frame": "frame_00001.tif", "score": 123.4}],
            "direct": False,
        }
    )
    assert "42" in window.video_page.status.text()
    assert window.video_page.thumb_layout.count() == 1
    window.video_page.keep_percent.setValue(20)
    assert window.video_page.keep_percent.value() == 20


def test_plan_feeds_the_shoot_checklist(qapp, preferences):
    window = MainWindow(preferences)
    window.subject_box.setCurrentIndex(window.subject_box.findData("nebula"))
    window.plan_page.lights.setValue(120)
    text = window.shoot_page.checklist_text()
    assert "1. Flat Frames" in text
    assert "2. Light Frames" in text and "120" in text
    assert "3. Dark Frames" in text
    assert "4. Bias Frames" in text
    assert window.shoot_page.step_order == ["flats", "lights", "darks", "bias"]
    assert "0 of 4 steps done" in window.shoot_page.summary.text()
    assert window.shoot_page.table_layout.itemAtPosition(0, 3).widget().text() == "Minimum Frames"
    assert "10–15%" in window.shoot_page.buffer_note.text()

    # Ticking off flats updates summary and survives plan count adjustments
    window.shoot_page.checkboxes["flats"].setChecked(True)
    assert "1 of 4 steps done" in window.shoot_page.summary.text()
    window.plan_page.lights.setValue(100)
    assert window.shoot_page.checkboxes["flats"].isChecked()
    assert "1 of 4 steps done" in window.shoot_page.summary.text()

    window.shoot_page.reset_button.click()
    assert not window.shoot_page.checkboxes["flats"].isChecked()
    assert "0 of 4 steps done" in window.shoot_page.summary.text()

    assert "NPF" in window.plan_page.result.text()

    # Switching subject or target clears old checkmarks for the new shoot
    window.shoot_page.checkboxes["lights"].setChecked(True)
    window.plan_page.target.setText("M42")
    assert not window.shoot_page.checkboxes["lights"].isChecked()
    window.shoot_page.checkboxes["lights"].setChecked(True)
    window.subject_box.setCurrentIndex(window.subject_box.findData("lunar_hdr"))
    assert not window.shoot_page.checkboxes["lights"].isChecked()


def test_every_control_has_a_tooltip(qapp, preferences, tmp_path):
    from PySide6.QtWidgets import QAbstractButton, QAbstractSpinBox, QComboBox, QLineEdit

    preferences.library_root = tmp_path / "lib"
    window = MainWindow(preferences)
    controls = window.findChildren(QAbstractButton) + window.findChildren(QAbstractSpinBox)
    controls += window.findChildren(QComboBox)
    controls += [
        edit
        for edit in window.findChildren(QLineEdit)
        if not isinstance(edit.parent(), (QComboBox, QAbstractSpinBox))
    ]
    missing = [f"{type(c).__name__} {c.objectName()}" for c in controls if not c.toolTip()]
    assert not missing


def test_plan_exposure_feeds_import(qapp, preferences, tmp_path):
    preferences.library_root = tmp_path / "lib"
    window = MainWindow(preferences)
    window.subject_box.setCurrentIndex(window.subject_box.findData("nebula"))
    window.plan_page.focal.setValue(50)
    assert window.import_page.focal.value() == 50
    assert window.import_page.exposure.currentText() == "3.2″"


def test_import_to_stack_picks_session_matching_current_profile(qapp, preferences, tmp_path):
    from datetime import datetime

    from simplestax.frames import FrameInfo, FrameKind
    from simplestax.library import Library, Profile

    preferences.library_root = tmp_path / "lib"
    lib = Library(preferences.library_root)
    old_profile = Profile(50.0, 2.0, 1.0, 800)
    new_profile = Profile(350.0, 8.0, 1 / 500, 100)
    card = tmp_path / "card"
    card.mkdir()
    # Put a different profile on a newer night and the active profile on an older night.
    for day, prof in ((25, old_profile), (24, new_profile)):
        src = card / f"L{day}.ARW"
        src.write_bytes(b"raw")
        info = FrameInfo(
            taken=datetime(2026, 12, day, 22, 0),
            focal_mm=prof.focal_mm,
            f_number=prof.f_number,
            exposure_s=prof.exposure_s,
            iso=prof.iso,
        )
        items = lib.plan_import(
            [src], FrameKind.LIGHT, prof, subject="Moon HDR", reader=lambda _p, i=info: i
        )
        lib.import_frames(items, prof)

    window = MainWindow(preferences)
    window.subject_box.setCurrentIndex(window.subject_box.findData("lunar_hdr"))
    window.import_page.focal.setValue(350.0)
    window.import_page.f_number.setValue(8.0)
    window.import_page.exposure.setCurrentText("1/500")
    window.import_page.iso.setValue(100)
    window._import_to_stack("Moon HDR")
    assert window.current_stage() is Stage.STACK
    assert window.stack_page.selection.sessions[0].profile == new_profile


def test_video_page_cleans_preview_and_uses_unique_stack_folders(qapp, preferences, tmp_path):
    preferences.library_root = tmp_path / "lib"
    window = MainWindow(preferences)
    preview = tmp_path / "preview_dir"
    preview.mkdir()
    (preview / "frame.tif").write_bytes(b"tif")
    window.video_page._preview_dir = preview

    first = window.video_page._next_stack_folder("Moon")
    second = window.video_page._next_stack_folder("Moon")
    assert first != second and first.exists() and second.exists()

    window.close()
    assert not preview.exists()
