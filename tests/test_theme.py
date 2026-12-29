from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMenu

from simplestax.ui.theme import STYLESHEET, apply_theme, dark_palette


def test_apply_theme_sets_fusion_palette_qss_and_translucent_menus(qapp):
    apply_theme(qapp)
    first_filter = qapp.property("_simplestax_popup_filter")
    assert first_filter is not None
    # Idempotent: calling apply_theme twice reuses the same popup filter.
    apply_theme(qapp)
    assert qapp.property("_simplestax_popup_filter") is first_filter

    assert qapp.styleSheet() == STYLESHEET
    assert qapp.palette().window().color() == dark_palette().window().color()

    menu = QMenu()
    menu.ensurePolished()
    assert menu.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
    menu.close()
