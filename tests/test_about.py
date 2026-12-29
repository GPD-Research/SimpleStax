from __future__ import annotations

from PySide6.QtWidgets import QLabel

from simplestax import __version__
from simplestax.ui.about_dialog import PIPELINE_FLOWS, AboutDialog
from simplestax.ui.main_window import MainWindow


def test_about_dialog_shows_version_flowcharts_and_credits(qapp):
    dialog = AboutDialog()
    assert __version__ in dialog.windowTitle()
    text = "\n".join(label.text() for label in dialog.findChildren(QLabel))
    assert f"v{__version__}" in text
    assert "PlanetarySystemStacker" in text
    assert "engines/planetary.py" in text
    assert "engines/lunar_hdr.py" in text
    assert "engines/deepsky.py" in text
    assert "finish.py" in text
    assert "FFmpeg" in text
    assert "astroalign" in text
    assert len(PIPELINE_FLOWS) == 3
    dialog.close()


def test_main_window_has_about_button_in_top_bar(qapp, tmp_path):
    from PySide6.QtCore import QSettings

    from simplestax.settings import Preferences

    prefs = Preferences(QSettings(str(tmp_path / "prefs.ini"), QSettings.Format.IniFormat))
    window = MainWindow(prefs)
    assert window.about_button.text() == "About"
    assert window.about_button.isEnabled()
    window.close()
