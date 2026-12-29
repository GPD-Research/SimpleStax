from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from simplestax import __version__
from simplestax.ui.checklist_window import ChecklistWindow
from simplestax.ui.main_window import MainWindow
from simplestax.ui.theme import apply_theme


def _parse_checklist_args(args: list[str]) -> tuple[str, bool]:
    subject = "galaxy"
    prepped = False
    i = 0
    while i < len(args):
        if args[i] == "--subject" and i + 1 < len(args):
            subject = args[i + 1]
            i += 2
        elif args[i] == "--prepped":
            prepped = True
            i += 1
        else:
            i += 1
    return subject, prepped


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv if argv is None else argv
    if "--version" in argv[1:]:
        print(f"simplestax {__version__}")
        return 0
    app = QApplication(argv)
    app.setApplicationName("SimpleStax")
    app.setOrganizationName("GPD-Research")
    app.setDesktopFileName("simplestax")
    apply_theme(app)
    if "--checklist" in argv[1:]:
        subject, prepped = _parse_checklist_args(argv[1:])
        window = ChecklistWindow(subject, prepped=prepped)
    else:
        window = MainWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
