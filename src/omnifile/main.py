"""Application entry point for OmniFile Manager."""

from __future__ import annotations

import ctypes
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from omnifile.config import APP_NAME, APP_ORG, APP_USER_MODEL_ID, APP_VERSION
from omnifile.core.models import AppPreferences
from omnifile.storage.database import DatabaseError, DatabaseManager
from omnifile.ui.icons import get_app_icon
from omnifile.ui.main_window import MainWindow
from omnifile.ui.theme import ThemeManager, normalize_theme_name


def load_startup_preferences(db: DatabaseManager | None) -> AppPreferences:
    """Load persisted preferences safely for startup, returning session defaults on error."""
    if db is not None:
        try:
            return db.load_preferences()
        except DatabaseError:
            pass
    return AppPreferences()


def resolve_startup_directory(
    db: DatabaseManager | None,
    *,
    prefs: AppPreferences | None = None,
) -> Path:
    """Choose a safe initial folder without scanning drives or directories."""
    active_prefs = prefs if prefs is not None else load_startup_preferences(db)
    if active_prefs.last_directory:
        try:
            candidate = Path(active_prefs.last_directory)
            if candidate.is_dir():
                return candidate
        except OSError:
            pass
    return Path.home()


def resolve_startup_theme(
    db: DatabaseManager | None,
    *,
    prefs: AppPreferences | None = None,
) -> str:
    """Resolve the startup theme preset from SQLite preferences without mutating user settings."""
    active_prefs = prefs if prefs is not None else load_startup_preferences(db)
    return normalize_theme_name(active_prefs.theme, default="dark")


def initialize_startup_theme(app: QApplication, theme_name: str) -> ThemeManager | None:
    """Initialize and apply `ThemeManager` to `QApplication` atomically with dark fallback."""
    prev_palette = app.palette()
    prev_font = app.font()
    prev_stylesheet = app.styleSheet()
    target_theme = normalize_theme_name(theme_name, default="dark")
    candidates = (target_theme,) if target_theme == "dark" else (target_theme, "dark")
    for candidate in candidates:
        manager: ThemeManager | None = None
        try:
            manager = ThemeManager(initial_theme=candidate)
            manager.apply_to_application(app)
            manager.setParent(app)
            setattr(app, "_theme_manager", manager)
            return manager
        except Exception:  # noqa: BLE001 - startup must never fail due to theming
            manager = None
            try:
                app.setStyleSheet(prev_stylesheet)
                app.setPalette(prev_palette)
                app.setFont(prev_font)
            except Exception:  # noqa: BLE001
                pass
    return None


def create_database_manager() -> tuple[DatabaseManager | None, str | None]:
    """Initialize SQLite storage safely, returning any startup warning without deleting data."""
    try:
        return DatabaseManager(), None
    except DatabaseError as exc:
        return None, str(exc)


def _configure_windows_app_id(app_id: str = APP_USER_MODEL_ID) -> None:
    """Set a stable Windows AppUserModelID for taskbar grouping and icon binding."""
    if sys.platform != "win32":
        return
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)
    except (AttributeError, OSError):
        pass


def main(argv: list[str] | None = None) -> int:
    """Initialize QApplication and launch OmniFile Manager."""
    _configure_windows_app_id()
    app = QApplication.instance()
    if app is None:
        app = QApplication(argv if argv is not None else sys.argv)

    app.setApplicationName(APP_NAME)
    app.setOrganizationName(APP_ORG)
    app.setApplicationVersion(APP_VERSION)
    app.setStyle("Fusion")
    app_icon = get_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    db, db_warning = create_database_manager()
    startup_prefs = load_startup_preferences(db)
    initial_dir = resolve_startup_directory(db, prefs=startup_prefs)
    initial_theme = resolve_startup_theme(db, prefs=startup_prefs)
    _theme_manager = initialize_startup_theme(app, initial_theme)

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
