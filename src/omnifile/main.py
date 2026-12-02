"""Application entry point for OmniFile Manager."""

from __future__ import annotations

import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from omnifile.config import APP_NAME, APP_ORG, APP_VERSION
from omnifile.storage.database import DatabaseError, DatabaseManager
from omnifile.ui.main_window import MainWindow


def resolve_startup_directory(db: DatabaseManager | None) -> Path:
    """Choose a safe initial folder without scanning drives or directories."""
    if db is not None:
        try:
            prefs = db.load_preferences()
            if prefs.last_directory:
                candidate = Path(prefs.last_directory)
                if candidate.is_dir():
                    return candidate
        except (DatabaseError, OSError):
            pass
    return Path.home()


def create_database_manager() -> tuple[DatabaseManager | None, str | None]:
    """Initialize SQLite storage safely, returning any startup warning without deleting data."""
    try:
        return DatabaseManager(), None
    except DatabaseError as exc:
        return None, str(exc)


def main(argv: list[str] | None = None) -> int:
    """Initialize QApplication and launch OmniFile Manager."""
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv if argv is not None else sys.argv)

    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORG)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")

    db, db_warning = create_database_manager()
    initial_dir = resolve_startup_directory(db)

    try:
        window = MainWindow(db=db, initial_dir=initial_dir)
        if db_warning:
            window.show_notice(
                f"Preferences database unavailable ({db_warning}). Running with session defaults."
            )
        window.show()
    except Exception as exc:  # noqa: BLE001 - top-level GUI startup guard
        QMessageBox.critical(
            None,
            f"{APP_NAME} — Startup Error",
            f"OmniFile Manager failed to start:\n\n{exc}",
        )
        return 1

    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
