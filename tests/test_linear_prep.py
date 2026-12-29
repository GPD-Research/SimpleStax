"""Tests for optional linear pre-processing, engine subprocess, and floating checklist window."""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt

from simplestax.engines.linear_prep import run as run_linear_prep_engine
from simplestax.finish import measure
from simplestax.linear_prep import (
    LINEAR_PREP_STEPS,
    LinearPrepSettings,
    apply_linear_prep,
    auto_linear_settings,
    checklist_steps,
)
from simplestax.output import read_fits, write_fits
from simplestax.ui.checklist_window import ChecklistWindow, checklist_command
from simplestax.ui.finish_page import FinishPage
from simplestax.ui.linear_prep_dialog import LINEAR_CONTROLS, LinearPrepDialog


def _synthetic_stack(height: int = 80, width: int = 100) -> np.ndarray:
    rng = np.random.default_rng(7)
    # Tinted purple/green sky with bright white stars
    rgb = np.zeros((3, height, width), np.float32)
    rgb[0] = 0.08 + rng.normal(0, 0.002, (height, width))
    rgb[1] = 0.12 + rng.normal(0, 0.002, (height, width))
    rgb[2] = 0.06 + rng.normal(0, 0.002, (height, width))
    for y in range(10, height - 10, 14):
        for x in range(10, width - 10, 14):
            rgb[:, y - 1 : y + 2, x - 1 : x + 2] += np.array([0.35, 0.45, 0.30], np.float32)[
                :, None, None
            ]
    return np.clip(rgb, 0.0, 1.0)


def test_apply_linear_prep_crops_neutralizes_scnr_and_stretches():
    rgb = _synthetic_stack(80, 100)
    m = measure(rgb)
    # 10% border crop -> 64 x 80
    cropped = apply_linear_prep(
        rgb,
        LinearPrepSettings(
            border_crop=10.0,
            background_neutralize=1.0,
            colour_balance=1.0,
            scnr=1.0,
            asinh_stretch=0.0,
        ),
        m,
    )
    assert cropped.shape == (3, 64, 80)
    assert cropped.min() >= 0.0 and cropped.max() <= 1.0
    # SCNR = 1.0 guarantees green never exceeds average of red & blue
    assert np.all(cropped[1] <= 0.5 * (cropped[0] + cropped[2]) + 1e-5)

    # Gentle Asinh stretch lifts midtones above pure linear
    stretched = apply_linear_prep(
        rgb,
        LinearPrepSettings(
            border_crop=10.0,
            background_neutralize=1.0,
            colour_balance=1.0,
            scnr=1.0,
            asinh_stretch=10.0,
        ),
        m,
    )
    assert float(np.median(stretched)) > float(np.median(cropped))


def test_linear_prep_engine_writes_prepped_tiff_and_fits(tmp_path):
    rgb = _synthetic_stack(64, 64)
    fits_path = tmp_path / "stack.fits"
    write_fits(fits_path, rgb)
    m = measure(rgb)
    events: list[dict] = []
    result = run_linear_prep_engine(
        {
            "fits": str(fits_path),
            "output": str(tmp_path),
            "settings": auto_linear_settings("galaxy").to_dict(),
            "measurements": m.to_dict(),
        },
        events.append,
    )
    tiff_out = tmp_path / "prepped.tif"
    fits_out = tmp_path / "prepped.fits"
    assert result == {"tiff": str(tiff_out), "fits": str(fits_out)}
    assert tiff_out.exists() and fits_out.exists()
    assert read_fits(fits_out).shape == (3, 64, 64)
    assert events[-1]["progress"] == 1.0


def test_checklist_steps_include_or_omit_five_linear_steps():
    full_ds = checklist_steps("galaxy", prepped=False)
    rem_ds = checklist_steps("galaxy", prepped=True)
    assert len(full_ds) == len(rem_ds) + len(LINEAR_PREP_STEPS)
    assert [s.key for s in full_ds[:5]] == [s.key for s in LINEAR_PREP_STEPS]
    assert [s.key for s in rem_ds] == [s.key for s in full_ds[5:]]

    # Subject-specific checklists differ between deep-sky, lunar, and moon HDR
    assert checklist_steps("lunar", prepped=True)[0].key != rem_ds[0].key
    assert checklist_steps("lunar_hdr", prepped=True)[0].key != rem_ds[0].key


def test_checklist_window_info_boxes_stay_open_and_close_with_x(qapp):
    win = ChecklistWindow("nebula", prepped=False)
    win.show()
    assert len(win.checkboxes) == len(checklist_steps("nebula", prepped=False))
    assert win.progress_label.text().startswith("0 / ")

    # Clicking 'i' opens the non-blocking explanation box; clicking '×' closes it
    box = win.info_boxes[0]
    assert not box.isVisible()
    win.info_buttons[0].click()
    assert box.isVisible()
    # Checking the step does not close the open info box
    win.checkboxes[0].setChecked(True)
    assert box.isVisible()
    assert win.progress_label.text().startswith("1 / ")
    box.close_button.click()
    assert not box.isVisible()

    # Always-on-top toggle sets WindowStaysOnTopHint
    win.on_top_box.setChecked(True)
    assert bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    win.on_top_box.setChecked(False)
    assert not bool(win.windowFlags() & Qt.WindowType.WindowStaysOnTopHint)
    win.close()


def test_checklist_command_flags():
    cmd_full = checklist_command("galaxy", prepped=False)
    assert "--checklist" in cmd_full
    assert "--subject" in cmd_full and "galaxy" in cmd_full
    assert "--prepped" not in cmd_full

    cmd_prepped = checklist_command("lunar_hdr", prepped=True)
    assert "--prepped" in cmd_prepped
    assert "lunar_hdr" in cmd_prepped


def test_linear_prep_dialog_and_finish_page_wiring(qapp, tmp_path, monkeypatch):
    rgb = _synthetic_stack(64, 64)
    fits_path = tmp_path / "stack.fits"
    write_fits(fits_path, rgb)
    m = measure(rgb)

    dialog = LinearPrepDialog(fits_path, "galaxy", m, small_rgb=rgb)
    dialog.show()
    assert set(dialog.sliders) == {c.name for c in LINEAR_CONTROLS}
    # Info card opens on 'i', stays open while slider changes, closes on '×'
    box = dialog.info_boxes["asinh_stretch"]
    assert not box.isVisible()
    dialog.info_buttons["asinh_stretch"].click()
    assert box.isVisible()
    dialog.sliders["asinh_stretch"].setValue(10)
    assert box.isVisible()
    box.close_button.click()
    assert not box.isVisible()

    # Launching checklist from LinearPrepDialog passes prepped=True
    launched: list[tuple[str, bool]] = []
    monkeypatch.setattr(
        "simplestax.ui.linear_prep_dialog.launch_checklist_process",
        lambda subj, *, prepped: launched.append((subj, prepped)) or True,
    )
    dialog.launch_checklist()
    assert launched == [("galaxy", True)]
    dialog.close()

    # Launching checklist from FinishPage passes prepped=False
    launched.clear()
    monkeypatch.setattr(
        "simplestax.ui.finish_page.launch_checklist_process",
        lambda subj, *, prepped: launched.append((subj, prepped)) or True,
    )
    page = FinishPage()
    page.set_stack({"fits": str(fits_path)}, "galaxy")
    assert page.linear_prep_button.isEnabled()
    assert page.checklist_button.isEnabled()
    page.launch_checklist()
    assert launched == [("galaxy", False)]
    page.close()
