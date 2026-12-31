import json

import numpy as np
import pytest

from simplestax.engines import finish as engine
from simplestax.finish import (
    FinishSettings,
    auto_settings,
    finish,
    measure,
    sample,
)
from simplestax.output import read_fits, write_fits
from simplestax.stacking import engine_command

STAR_COLOUR = np.array([1.0, 1.25, 0.8])


def synthetic_stack(seed=0, h=300, w=450, green_cast=0.0):
    """Linear sky with uneven noise per channel and coloured stars."""
    rng = np.random.default_rng(seed)
    sky = np.array([100.0, 120.0, 90.0])[:, None, None]
    noise = np.array([6.0, 4.0, 5.0])[:, None, None]
    rgb = sky + noise * rng.standard_normal((3, h, w))
    yy, xx = np.mgrid[:h, :w]
    for y, x in rng.uniform([10, 10], [h - 10, w - 10], (40, 2)):
        star = 3000 * np.exp(-((yy - y) ** 2 + (xx - x) ** 2) / (2 * 1.8**2))
        rgb += STAR_COLOUR[:, None, None] * star
    rgb[1] += green_cast * (rgb[0] + rgb[2]) / 2
    return rgb.astype(np.float32)


def test_sky_lands_neutral_at_the_target():
    rgb = synthetic_stack()
    m = measure(rgb)
    out = finish(rgb, FinishSettings(chroma_nr=0, saturation=1), m)
    sky = np.median(out.reshape(3, -1), axis=1)
    assert np.ptp(sky) < 0.02
    assert abs(sky.mean() - 0.25) < 0.04


def test_colour_balance_whitens_stars():
    rgb = synthetic_stack()
    m = measure(rgb)
    assert m.star_gains[1] < 1 < m.star_gains[2]
    bright = (rgb - np.median(rgb.reshape(3, -1), axis=1)[:, None, None]).min(axis=0) > 300
    balanced = finish(rgb, FinishSettings(chroma_nr=0, saturation=1, colour_balance=1), m)
    raw = finish(rgb, FinishSettings(chroma_nr=0, saturation=1, colour_balance=0), m)

    def spread(img):
        stars = img[:, bright].mean(axis=1)
        return np.ptp(stars) / stars.mean()

    assert spread(balanced) < spread(raw) / 2


def test_scnr_is_chosen_from_the_image_and_removes_green():
    clean = synthetic_stack()
    assert auto_settings(clean, measure(clean), "galaxy").scnr == 0
    green = synthetic_stack(green_cast=0.15)
    m = measure(green)
    m.star_gains = [1.0, 1.0, 1.0]  # keep the cast: balance alone would hide it
    settings = auto_settings(green, m, "galaxy")
    assert settings.scnr > 0.5
    settings.colour_balance = 0
    out = finish(green, settings, m)
    assert np.all(out[1] <= (out[0] + out[2]) / 2 + 1e-4 + (1 - settings.scnr))
    full = finish(green, FinishSettings(scnr=1, colour_balance=0), m)
    assert np.all(full[1] <= (full[0] + full[2]) / 2 + 1e-5)


def test_presets_follow_the_subject():
    rgb = synthetic_stack()
    m = measure(rgb)
    assert (
        auto_settings(rgb, m, "nebula").saturation > auto_settings(rgb, m, "starfield").saturation
    )


def test_preview_sample_matches_full_size():
    rgb = synthetic_stack(h=600, w=900)
    m = measure(rgb)
    small, step = sample(rgb, 60_000)
    assert step > 1
    settings = FinishSettings(chroma_nr=0)
    full_sky = np.median(finish(rgb, settings, m).reshape(3, -1), axis=1)
    small_sky = np.median(finish(small, settings, m, scale=step).reshape(3, -1), axis=1)
    assert np.allclose(full_sky, small_sky, atol=0.01)


def test_settings_round_trip_ignores_unknown_keys():
    settings = FinishSettings(scnr=0.4)
    data = settings.to_dict() | {"future_control": 3}
    assert FinishSettings.from_dict(data) == settings


def test_read_fits_round_trips_the_writer(tmp_path):
    rgb = synthetic_stack(h=20, w=30)
    write_fits(tmp_path / "s.fits", rgb, {"OBJECT": "m31", "NCOMBINE": 10})
    assert np.array_equal(read_fits(tmp_path / "s.fits"), rgb)
    (tmp_path / "bad.fits").write_bytes(b"x" * 100)
    with pytest.raises(ValueError):
        read_fits(tmp_path / "bad.fits")


def test_finish_engine_writes_tiff_and_png(tmp_path):
    rgb = synthetic_stack(h=60, w=90)
    write_fits(tmp_path / "stack.fits", rgb)
    job = {
        "fits": str(tmp_path / "stack.fits"),
        "output": str(tmp_path),
        "settings": FinishSettings().to_dict(),
        "measurements": measure(rgb).to_dict(),
    }
    messages = []
    result = engine.run(job, messages.append)
    fractions = [m["progress"] for m in messages]
    assert fractions == sorted(fractions) and fractions[-1] == 1
    import tifffile

    assert tifffile.imread(result["tiff"]).shape == (60, 90, 3)
    assert open(result["png"], "rb").read(8) == b"\x89PNG\r\n\x1a\n"
    assert json.loads((tmp_path / "finished.json").read_text())["settings"]["scnr"] == 0


def test_engine_command_names_the_engine(tmp_path):
    assert engine_command(tmp_path / "j.json", "finish")[-2:] == [
        "finish",
        str(tmp_path / "j.json"),
    ]


def test_finish_page_loads_tweaks_and_resets(qapp, tmp_path):
    from simplestax.ui.finish_page import FinishPage

    write_fits(tmp_path / "stack.fits", synthetic_stack())
    page = FinishPage()
    assert not page.export_button.isEnabled()
    page.set_stack({"fits": str(tmp_path / "stack.fits")}, "galaxy")
    assert page.auto is not None
    assert not page.preview.pixmap().isNull()
    assert page.export_button.isEnabled() and page.export_button.property("nextStep")
    assert page.settings().background == pytest.approx(page.auto.background, abs=0.01)
    page.sliders["saturation"].setValue(0)
    assert page.settings().saturation == 0
    page.reset()
    assert page.settings().saturation == pytest.approx(page.auto.saturation, abs=0.05)
    page.handle_line(json.dumps({"result": {"tiff": "/x/finished.tif", "png": "/x/finished.png"}}))
    assert "finished.tif" in page.status.text()


def test_finish_page_planetary_small_disc_stays_linear_without_purple_halo(qapp, tmp_path):
    """A small planet on a dark sky must not clamp Sky brightness to 0.01 or clip at 99.98%."""
    from simplestax.ui.finish_page import FinishPage

    h, w = 200, 200
    yy, xx = np.mgrid[0:h, 0:w]
    r = np.hypot(yy - h / 2, xx - w / 2)
    rng = np.random.default_rng(7)
    rgb = np.full((3, h, w), 100.0, np.float32) + rng.normal(0, 1.0, (3, h, w)).astype(np.float32)
    # Faint purple chromatic fringe at ~0.5% of planet brightness
    fringe = (r >= 6) & (r < 12)
    rgb[0, fringe] += 250.0
    rgb[2, fringe] += 300.0
    # Warm golden Saturn-sized disc (~110 pixels = 0.28% of frame)
    disc = r < 6
    rgb[0, disc] += 45000.0
    rgb[1, disc] += 38000.0
    rgb[2, disc] += 24000.0
    # One brighter highlight pixel at centre
    rgb[:, h // 2, w // 2] += np.array([10000.0, 9000.0, 6000.0], np.float32)

    write_fits(tmp_path / "saturn.fits", rgb)
    page = FinishPage()
    page.set_stack({"fits": str(tmp_path / "saturn.fits")}, "planetary")

    assert page.auto is not None
    assert page.settings().background == 0.0
    assert page.settings().white == 100.0

    out = finish(rgb, page.settings(), page.measurements)
    # Faint purple fringe must stay dark (not stretched to a neon halo)
    assert float(out[:, fringe].max()) < 0.08
    # Planet keeps its warm R > G > B colour instead of clipping all channels to 1.0
    pr, pg, pb = out[:, h // 2, w // 2 + 2]
    assert pr > pg > pb and pb < 0.85


def test_finish_page_reports_an_unreadable_stack(qapp, tmp_path):
    from simplestax.ui.finish_page import FinishPage

    (tmp_path / "stack.fits").write_bytes(b"nope")
    page = FinishPage()
    page.set_stack({"fits": str(tmp_path / "stack.fits")}, "galaxy")
    assert page.stack is None and "Couldn't open" in page.status.text()
    assert not page.export_button.isEnabled()


def test_finish_page_viewer_and_reveal_links(qapp, tmp_path, monkeypatch):
    from PySide6.QtGui import QImage

    from simplestax.ui.finish_page import FinishPage
    from simplestax.ui.widgets import ExternalEditor, ImageViewerDialog

    tiff = tmp_path / "finished.tif"
    png = tmp_path / "finished.png"
    stack_tif = tmp_path / "stack.tif"
    stack_fits = tmp_path / "stack.fits"
    tiff.write_bytes(b"tif")
    stack_tif.write_bytes(b"lin-tif")
    write_fits(stack_fits, synthetic_stack())
    img = QImage(40, 30, QImage.Format.Format_RGB888)
    img.fill(0x808080)
    img.save(str(png))

    darktable = ExternalEditor("Darktable", ("/usr/bin/darktable",), frozenset({"tiff"}))
    siril = ExternalEditor("Siril", ("/usr/bin/siril",), frozenset({"fits", "tiff"}))

    def fake_detect(path):
        return [darktable] if path.suffix == ".tif" else [siril]

    monkeypatch.setattr("simplestax.ui.finish_page.detect_external_editors", fake_detect)

    page = FinishPage()
    page.set_stack({"fits": str(stack_fits), "tiff": str(stack_tif)}, "galaxy")
    page.handle_line(json.dumps({"result": {"tiff": str(tiff), "png": str(png)}}))
    page._update_buttons()
    assert page.view_button.isEnabled() and page.open_button.isEnabled()
    html = page.status.text()
    for target in (
        'href="reveal:finished_tif"',
        'href="reveal:finished_png"',
        'href="reveal:stack_tif"',
        'href="reveal:stack_fits"',
        'href="view"',
        'href="edit:stack_tif:0"',
        'href="edit:stack_fits:0"',
    ):
        assert target in html
    assert "Open in Darktable" in html and "Open in Siril" in html

    revealed = []
    monkeypatch.setattr("simplestax.ui.finish_page.reveal_in_file_manager", revealed.append)
    for key in ("finished_tif", "finished_png", "stack_tif", "stack_fits"):
        page._link_clicked(f"reveal:{key}")
    assert revealed == [tiff, png, stack_tif, stack_fits]

    opened = []
    monkeypatch.setattr(
        "simplestax.ui.finish_page.open_in_external_editor",
        lambda path, editor=None: opened.append((path, editor)) or True,
    )
    page._link_clicked("edit:stack_tif:0")
    page._link_clicked("edit:stack_fits:0")
    assert opened == [(stack_tif, darktable), (stack_fits, siril)]

    viewer = ImageViewerDialog(png, reveal_path=tiff)
    viewer.view.zoom_by(2.0)
    assert viewer.view._zoom > 0
    viewer.view.set_zoom(32.0)
    assert viewer.view._zoom == pytest.approx(32.0)
    assert viewer.zoom_label.text() == "3200%"
    viewer.view.reset_100()
    assert viewer.view._zoom == pytest.approx(1.0)
    viewer.close()


def test_finish_page_external_editor_fallback_when_none_detected(qapp, tmp_path, monkeypatch):
    from simplestax.ui.finish_page import FinishPage

    stack_fits = tmp_path / "stack.fits"
    stack_tif = tmp_path / "stack.tif"
    write_fits(stack_fits, synthetic_stack())
    stack_tif.write_bytes(b"lin")
    monkeypatch.setattr("simplestax.ui.finish_page.detect_external_editors", lambda _p: [])

    page = FinishPage()
    page.set_stack({"fits": str(stack_fits), "tiff": str(stack_tif)}, "galaxy")
    page.handle_line(
        json.dumps(
            {
                "result": {
                    "tiff": str(tmp_path / "finished.tif"),
                    "png": str(tmp_path / "finished.png"),
                }
            }
        )
    )
    html = page.status.text()
    assert 'href="edit:stack_tif:default"' in html
    assert 'href="edit:stack_fits:default"' in html

    opened = []
    monkeypatch.setattr(
        "simplestax.ui.finish_page.open_in_external_editor",
        lambda path, editor=None: opened.append((path, editor)) or True,
    )
    page._link_clicked("edit:stack_tif:default")
    page._link_clicked("edit:stack_fits:default")
    assert opened == [(stack_tif, None), (stack_fits, None)]


def test_detect_external_editors_filters_by_format(monkeypatch, tmp_path):
    from simplestax.ui.widgets import detect_external_editors

    installed = {"darktable": "/usr/bin/darktable", "siril": "/usr/bin/siril"}
    monkeypatch.setattr("simplestax.ui.widgets.shutil.which", lambda name: installed.get(name))
    monkeypatch.setattr("simplestax.ui.widgets._flatpak_export", lambda _app_id: None)

    tiff_names = [ed.name for ed in detect_external_editors(tmp_path / "stack.tif")]
    fits_names = [ed.name for ed in detect_external_editors(tmp_path / "stack.fits")]
    assert tiff_names == ["Darktable", "Siril"]
    assert fits_names == ["Siril"]


def test_detect_and_launch_flatpak_editors_use_file_forwarding(monkeypatch, tmp_path):
    from pathlib import Path

    from simplestax.ui.widgets import detect_external_editors, open_in_external_editor

    stack_tif = tmp_path / "stack.tif"
    stack_tif.write_bytes(b"tif")
    monkeypatch.setattr(
        "simplestax.ui.widgets.shutil.which",
        lambda name: "/usr/bin/flatpak" if name == "flatpak" else None,
    )
    exports = {
        "com.rawtherapee.RawTherapee": Path(
            "/var/lib/flatpak/exports/bin/com.rawtherapee.RawTherapee"
        ),
        "us.pixls.art.ART": Path("/var/lib/flatpak/exports/bin/us.pixls.art.ART"),
    }
    monkeypatch.setattr("simplestax.ui.widgets._flatpak_export", lambda app_id: exports.get(app_id))

    editors = detect_external_editors(stack_tif)
    assert [ed.name for ed in editors] == ["RawTherapee", "ART"]
    assert all(ed.file_forwarding for ed in editors)

    launched = []
    monkeypatch.setattr(
        "simplestax.ui.widgets.subprocess.Popen",
        lambda args, **_kwargs: launched.append(args),
    )
    assert open_in_external_editor(stack_tif, editors[0])
    assert launched == [
        [
            "/usr/bin/flatpak",
            "run",
            "--file-forwarding",
            "com.rawtherapee.RawTherapee",
            "@@",
            str(stack_tif.resolve()),
            "@@",
        ]
    ]


def test_finish_preview_deep_zoom_preserves_zoom_on_rerender(qapp, tmp_path):
    from simplestax.ui.finish_page import FinishPage

    write_fits(tmp_path / "stack.fits", synthetic_stack())
    page = FinishPage()
    page.set_stack({"fits": str(tmp_path / "stack.fits")}, "galaxy")
    page.preview.view.set_zoom(16.0)
    assert page.preview.view._zoom == pytest.approx(16.0)
    assert page.preview.zoom_label.text() == "1600%"
    page.sliders["sharpen"].setValue(10)
    page.render()
    assert page.preview.view._zoom == pytest.approx(16.0)
    page.close()
