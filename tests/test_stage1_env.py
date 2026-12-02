"""Stage 1 smoke tests verifying dependencies and PySide6 initialization."""

import os
import sqlite3
import sys


def test_python_version() -> None:
    """Verify the project runs on Python 3.14+."""
    assert sys.version_info >= (3, 14)


def test_required_packages_importable() -> None:
    """Verify core runtime and packaging dependencies can be imported."""
    import PyInstaller  # noqa: F401
    import PySide6  # noqa: F401
    import send2trash  # noqa: F401

    assert sqlite3.sqlite_version


def test_pyside6_qapplication_initializes() -> None:
    """Verify PySide6 can initialize a Qt application cleanly."""
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel

    app = QApplication.instance() or QApplication([])
    label = QLabel("OmniFile Manager Stage 1 Smoke Check")
    assert label.text() == "OmniFile Manager Stage 1 Smoke Check"
    app.quit()
