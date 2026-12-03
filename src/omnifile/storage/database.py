"""SQLite persistence for application preferences and recent files."""

from __future__ import annotations

import os
import sqlite3
import stat
from collections.abc import Iterator
from contextlib import closing, contextmanager
from datetime import UTC, datetime
from pathlib import Path

from omnifile.core.models import AppPreferences, RecentFileRecord

_SCHEMA_VERSION = "1"
_DEFAULT_THEME = "dark"
_VALID_THEMES = frozenset({"light", "dark"})
_VALID_VIEW_MODES = frozenset({"list", "grid"})
_VALID_SORT_FIELDS = frozenset({"name", "type", "size", "modified"})


class DatabaseError(Exception):
    """Base error raised when SQLite storage cannot be initialized or accessed safely."""


class DatabaseCorruptedError(DatabaseError):
    """Raised when an existing database file fails integrity checks or is not a valid DB."""


class DatabaseLockedError(DatabaseError):
    """Raised when the SQLite database remains locked past the configured timeout."""


class DatabaseAccessError(DatabaseError):
    """Raised when the database file or directory cannot be created, read, or written."""


def _translate_sqlite_error(exc: Exception, db_path: Path) -> DatabaseError:
    """Translate low-level OSError / sqlite3 exceptions into explicit DatabaseError subclasses."""
    if isinstance(exc, DatabaseError):
        return exc
    if isinstance(exc, PermissionError):
        return DatabaseAccessError(
            f"Permission denied accessing database at '{db_path}': {exc}"
        )
    if isinstance(exc, OSError) and not isinstance(exc, sqlite3.Error):
        return DatabaseAccessError(
            f"Cannot access database path '{db_path}': {exc}"
        )
    if isinstance(exc, sqlite3.OperationalError):
        msg = str(exc).lower()
        if "locked" in msg or "busy" in msg:
            return DatabaseLockedError(
                f"Database at '{db_path}' is locked by another process: {exc}"
            )
        if any(
            token in msg
            for token in ("readonly", "unable to open", "attempt to write", "permission")
        ):
            return DatabaseAccessError(
                f"Database at '{db_path}' is not writable or cannot be opened: {exc}"
            )
        if any(token in msg for token in ("malformed", "not a database", "corrupt")):
            return DatabaseCorruptedError(
                f"Database at '{db_path}' appears corrupted ({exc}). Existing file was preserved."
            )
        return DatabaseError(f"SQLite error for '{db_path}': {exc}")
    if isinstance(exc, sqlite3.DatabaseError):
        return DatabaseCorruptedError(
            f"Database at '{db_path}' is corrupted or invalid ({exc}). Existing file was preserved."
        )
    return DatabaseError(f"Unexpected database error for '{db_path}': {exc}")


def get_default_db_path() -> Path:
    """Return the default SQLite path under %LOCALAPPDATA%\\OmniFileManager\\omnifile.db."""
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        base_dir = Path(local_app_data)
    else:
        base_dir = Path.home() / "AppData" / "Local"
    return base_dir / "OmniFileManager" / "omnifile.db"


def _utc_now_iso() -> str:
    """Return the current UTC timestamp in ISO-8601 format."""
    return datetime.now(UTC).isoformat()


def _stat_if_exists(path: Path) -> os.stat_result | None:
    """Return `os.stat(path)` or `None` only when `FileNotFoundError` indicates absence."""
    try:
        return os.stat(path)
    except FileNotFoundError:
        return None


class DatabaseManager:
    """Manages SQLite initialization, preferences, and recent file history."""

    def __init__(
        self,
        db_path: Path | str | None = None,
        *,
        connect_timeout: float = 10.0,
    ) -> None:
        self.db_path = Path(db_path) if db_path is not None else get_default_db_path()
        self.connect_timeout = connect_timeout
        self.initialize()

    @staticmethod
    def _ensure_parent_directory(parent: Path) -> None:
        """Ensure `parent` exists and is a directory without silent mkdir/exists suppression."""
        parent_stat = _stat_if_exists(parent)
        if parent_stat is None:
            parent.mkdir(parents=True, exist_ok=True)
            return
        if not stat.S_ISDIR(parent_stat.st_mode):
            raise DatabaseAccessError(
                f"Database parent path '{parent}' points to a file, not a directory."
            )

    @contextmanager
    def _connection(self) -> Iterator[sqlite3.Connection]:
        """Open a SQLite connection with safe transaction handling and error translation."""
        try:
            self._ensure_parent_directory(self.db_path.parent)
            db_stat = _stat_if_exists(self.db_path)
            if db_stat is not None and stat.S_ISDIR(db_stat.st_mode):
                raise DatabaseAccessError(
                    f"Database path '{self.db_path}' points to a directory, not a file."
                )
            conn = sqlite3.connect(self.db_path, timeout=self.connect_timeout)
        except (OSError, sqlite3.Error) as exc:
            raise _translate_sqlite_error(exc, self.db_path) from exc

        conn.row_factory = sqlite3.Row
        try:
            with closing(conn):
                with conn:
                    yield conn
        except DatabaseError:
            raise
        except (OSError, sqlite3.Error) as exc:
            raise _translate_sqlite_error(exc, self.db_path) from exc

    def initialize(self) -> None:
        """Verify existing DB integrity without overwriting data and ensure schema exists."""
        with self._connection() as conn:
            db_stat = _stat_if_exists(self.db_path)
            if db_stat is not None and db_stat.st_size > 0:
                check_row = conn.execute("PRAGMA quick_check(1)").fetchone()
                status = str(check_row[0]).lower() if check_row is not None else ""
                if status != "ok":
                    detail = check_row[0] if check_row is not None else "unknown error"
                    raise DatabaseCorruptedError(
                        f"Database integrity check failed for '{self.db_path}' ({detail}). "
                        "Existing file was preserved."
                    )

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS preferences (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS recent_files (
                    path TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    is_dir INTEGER NOT NULL DEFAULT 0,
                    accessed_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_recent_files_accessed_at
                ON recent_files (accessed_at DESC)
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO schema_meta (key, value)
                VALUES ('schema_version', ?)
                """,
                (_SCHEMA_VERSION,),
            )

            # Seed the default Dark Liquid Glass theme only for genuinely fresh installations
            # (empty preferences and recent_files). Existing databases keep their saved state untouched.
            has_preferences = conn.execute("SELECT 1 FROM preferences LIMIT 1").fetchone() is not None
            has_recent = conn.execute("SELECT 1 FROM recent_files LIMIT 1").fetchone() is not None
            if not has_preferences and not has_recent:
                conn.execute(
                    """
                    INSERT OR IGNORE INTO preferences (key, value, updated_at)
                    VALUES ('theme', ?, ?)
                    """,
                    (_DEFAULT_THEME, _utc_now_iso()),
                )

    def get_preference(self, key: str, default: str | None = None) -> str | None:
        """Fetch a raw preference value by key."""
        with self._connection() as conn:
            row = conn.execute(
                "SELECT value FROM preferences WHERE key = ?",
                (key,),
            ).fetchone()
        return row["value"] if row is not None else default

    def set_preference(self, key: str, value: str) -> None:
        """Insert or update a raw preference key-value pair."""
        now = _utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO preferences (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                (key, value, now),
            )

    @staticmethod
    def _sanitize_theme(raw_value: str | None) -> str:
        """Resolve stored theme value to a supported preset, falling back to dark."""
        if isinstance(raw_value, str):
            normalized = raw_value.strip().lower()
            if normalized in _VALID_THEMES:
                return normalized
        return _DEFAULT_THEME

    def load_preferences(self) -> AppPreferences:
        """Load typed application preferences with safe defaults.

        Migration & fallback rule:
        - Explicitly saved `light` or `dark` preferences are preserved.
        - Missing or invalid `theme` values fall back to `dark` in memory without
          overwriting existing database rows.
        """
        with self._connection() as conn:
            rows = conn.execute("SELECT key, value FROM preferences").fetchall()
        raw = {row["key"]: row["value"] for row in rows}

        theme = self._sanitize_theme(raw.get("theme"))

        view_mode = raw.get("view_mode", "list")
        if view_mode not in _VALID_VIEW_MODES:
            view_mode = "list"

        sort_by = raw.get("sort_by", "name")
        if sort_by not in _VALID_SORT_FIELDS:
            sort_by = "name"

        return AppPreferences(
            theme=theme,
            view_mode=view_mode,
            last_directory=raw.get("last_directory") or None,
            show_hidden=raw.get("show_hidden", "false").lower() == "true",
            sort_by=sort_by,
            sort_ascending=raw.get("sort_ascending", "true").lower() != "false",
            window_geometry=raw.get("window_geometry") or None,
        )

    def save_preferences(self, prefs: AppPreferences) -> None:
        """Persist all fields of AppPreferences atomically."""
        theme = self._sanitize_theme(prefs.theme)
        view_mode = prefs.view_mode if prefs.view_mode in _VALID_VIEW_MODES else "list"
        sort_by = prefs.sort_by if prefs.sort_by in _VALID_SORT_FIELDS else "name"

        items = [
            ("theme", theme),
            ("view_mode", view_mode),
            ("last_directory", prefs.last_directory or ""),
            ("show_hidden", "true" if prefs.show_hidden else "false"),
            ("sort_by", sort_by),
            ("sort_ascending", "true" if prefs.sort_ascending else "false"),
            ("window_geometry", prefs.window_geometry or ""),
        ]
        now = _utc_now_iso()
        with self._connection() as conn:
            conn.executemany(
                """
                INSERT INTO preferences (key, value, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                [(k, v, now) for k, v in items],
            )

    def add_recent_file(
        self,
        path: Path | str,
        *,
        is_dir: bool = False,
        max_items: int = 50,
    ) -> None:
        """Record a recently opened file or folder and prune older entries."""
        target = Path(path)
        now = _utc_now_iso()
        with self._connection() as conn:
            conn.execute(
                """
                INSERT INTO recent_files (path, name, is_dir, accessed_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(path) DO UPDATE SET
                    name = excluded.name,
                    is_dir = excluded.is_dir,
                    accessed_at = excluded.accessed_at
                """,
                (str(target), target.name or str(target), int(is_dir), now),
            )
            if max_items > 0:
                conn.execute(
                    """
                    DELETE FROM recent_files
                    WHERE path NOT IN (
                        SELECT path FROM recent_files
                        ORDER BY accessed_at DESC, rowid DESC
                        LIMIT ?
                    )
                    """,
                    (max_items,),
                )

    def get_recent_files(self, limit: int = 20) -> list[RecentFileRecord]:
        """Return recent files ordered from most recently accessed to oldest."""
        if limit <= 0:
            return []
        with self._connection() as conn:
            rows = conn.execute(
                """
                SELECT path, name, is_dir, accessed_at
                FROM recent_files
                ORDER BY accessed_at DESC, rowid DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()

        return [
            RecentFileRecord(
                path=row["path"],
                name=row["name"],
                is_dir=bool(row["is_dir"]),
                accessed_at=row["accessed_at"],
            )
            for row in rows
        ]

    def remove_recent_file(self, path: Path | str) -> None:
        """Remove a single entry matching `path` from recent_files history."""
        target = Path(path)
        with self._connection() as conn:
            conn.execute(
                "DELETE FROM recent_files WHERE path = ?",
                (str(target),),
            )

    def clear_recent_files(self) -> None:
        """Remove all entries from recent_files history."""
        with self._connection() as conn:
            conn.execute("DELETE FROM recent_files")
