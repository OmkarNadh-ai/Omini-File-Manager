"""Unit tests for SQLite database initialization, preferences, and recent files."""

import os
import sqlite3
from pathlib import Path

import pytest

from omnifile.core.models import AppPreferences
from omnifile.storage.database import (
    DatabaseAccessError,
    DatabaseCorruptedError,
    DatabaseLockedError,
    DatabaseManager,
    get_default_db_path,
)


def test_default_db_path_uses_localappdata(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
    assert get_default_db_path() == tmp_path / "OmniFileManager" / "omnifile.db"


def test_database_initializes_directory_and_preferences(tmp_path: Path) -> None:
    db_file = tmp_path / "OmniFileManager" / "omnifile.db"
    db = DatabaseManager(db_file)
    assert db_file.exists()

    # Fresh installation resolves to and persists the dark default
    defaults = db.load_preferences()
    assert defaults.theme == "dark"
    assert db.get_preference("theme") == "dark"
    assert defaults.view_mode == "list"

    # Explicit light preference round-trips safely
    updated_light = AppPreferences(
        theme="light",
        view_mode="grid",
        last_directory="C:\\Users\\tester\\Documents",
        show_hidden=True,
        sort_by="modified",
        sort_ascending=False,
        window_geometry="1200x800",
    )
    db.save_preferences(updated_light)
    assert db.load_preferences() == updated_light

    # Explicit dark preference also round-trips safely
    updated_dark = AppPreferences(
        theme="dark",
        view_mode="grid",
        last_directory="C:\\Users\\tester\\Documents",
        show_hidden=True,
        sort_by="modified",
        sort_ascending=False,
        window_geometry="1200x800",
    )
    db.save_preferences(updated_dark)
    assert db.load_preferences() == updated_dark

    # Invalid stored values fall back safely to dark without wiping unrelated keys
    db.set_preference("theme", "neon")
    db.set_preference("view_mode", "invalid")
    sanitized = db.load_preferences()
    assert sanitized.theme == "dark"
    assert sanitized.view_mode == "list"
    assert sanitized.last_directory == "C:\\Users\\tester\\Documents"
    assert sanitized.show_hidden is True


def test_theme_preference_migration_preserves_existing_state(tmp_path: Path) -> None:
    # 1. Existing database with explicit light preference stays light across re-init
    light_db_file = tmp_path / "existing_light.db"
    light_db = DatabaseManager(light_db_file)
    light_db.save_preferences(
        AppPreferences(
            theme="light",
            view_mode="grid",
            last_directory=str(tmp_path),
            show_hidden=True,
            sort_by="size",
            sort_ascending=False,
        )
    )
    reopened_light = DatabaseManager(light_db_file)
    reloaded_light = reopened_light.load_preferences()
    assert reloaded_light.theme == "light"
    assert reopened_light.get_preference("theme") == "light"
    assert reloaded_light.view_mode == "grid"
    assert reloaded_light.last_directory == str(tmp_path)
    assert reloaded_light.show_hidden is True
    assert reloaded_light.sort_by == "size"
    assert reloaded_light.sort_ascending is False

    # 2. Existing database with explicit dark preference stays dark across re-init
    dark_db_file = tmp_path / "existing_dark.db"
    dark_db = DatabaseManager(dark_db_file)
    dark_db.set_preference("theme", "dark")
    reopened_dark = DatabaseManager(dark_db_file)
    assert reopened_dark.load_preferences().theme == "dark"

    # 3. Existing pre-theme database with unrelated preferences and no 'theme' row
    #    preserves all values and resolves to documented fallback ('dark') without writing 'theme'
    legacy_db_file = tmp_path / "legacy.db"
    with sqlite3.connect(legacy_db_file) as conn:
        conn.execute(
            "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE recent_files (path TEXT PRIMARY KEY, name TEXT NOT NULL, is_dir INTEGER NOT NULL DEFAULT 0, accessed_at TEXT NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO preferences (key, value, updated_at) VALUES (?, ?, '2026-01-01T00:00:00Z')",
            [
                ("view_mode", "grid"),
                ("last_directory", str(tmp_path)),
                ("show_hidden", "true"),
                ("sort_by", "size"),
                ("sort_ascending", "false"),
            ],
        )
    legacy_db = DatabaseManager(legacy_db_file)
    assert legacy_db.get_preference("theme") is None
    legacy_prefs = legacy_db.load_preferences()
    assert legacy_prefs.theme == "dark"
    assert legacy_prefs.view_mode == "grid"
    assert legacy_prefs.last_directory == str(tmp_path)
    assert legacy_prefs.show_hidden is True
    assert legacy_prefs.sort_by == "size"
    assert legacy_prefs.sort_ascending is False
    assert legacy_db.get_preference("theme") is None

    # 3b. Existing database with recent_files records only (no preferences rows)
    #     must preserve recent_files, avoid seeding 'theme', and resolve safely to 'dark'
    recent_only_db_file = tmp_path / "recent_only.db"
    sample_recent_path = str(tmp_path / "notes.txt")
    with sqlite3.connect(recent_only_db_file) as conn:
        conn.execute(
            "CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE recent_files (path TEXT PRIMARY KEY, name TEXT NOT NULL, is_dir INTEGER NOT NULL DEFAULT 0, accessed_at TEXT NOT NULL)"
        )
        conn.execute(
            "INSERT INTO recent_files (path, name, is_dir, accessed_at) VALUES (?, 'notes.txt', 0, '2026-01-01T00:00:00Z')",
            (sample_recent_path,),
        )
    recent_only_db = DatabaseManager(recent_only_db_file)
    assert recent_only_db.get_preference("theme") is None
    recent_records = recent_only_db.get_recent_files(limit=10)
    assert len(recent_records) == 1
    assert recent_records[0].path == sample_recent_path
    assert recent_records[0].name == "notes.txt"
    assert recent_only_db.load_preferences().theme == "dark"
    assert recent_only_db.get_preference("theme") is None

    # 4. Invalid stored theme value sanitizes to dark in memory without mutating raw DB row
    legacy_db.set_preference("theme", "broken-theme")
    assert legacy_db.load_preferences().theme == "dark"
    assert legacy_db.get_preference("theme") == "broken-theme"


def test_recent_files_upsert_ordering_and_pruning(tmp_path: Path) -> None:
    db = DatabaseManager(tmp_path / "omnifile.db")

    db.add_recent_file(tmp_path / "first.txt", max_items=2)
    db.add_recent_file(tmp_path / "second.txt", max_items=2)
    db.add_recent_file(tmp_path / "third.txt", max_items=2)

    recent = db.get_recent_files(limit=10)
    assert len(recent) == 2
    assert recent[0].name == "third.txt"
    assert recent[1].name == "second.txt"

    # Re-accessing an older item updates it to most recent
    db.add_recent_file(tmp_path / "second.txt", max_items=2)
    recent_after = db.get_recent_files(limit=10)
    assert recent_after[0].name == "second.txt"

    db.clear_recent_files()
    assert db.get_recent_files() == []


def test_remove_recent_file_normalization_idempotency_and_errors(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = DatabaseManager(tmp_path / "omnifile.db")

    first = tmp_path / "First.txt"
    second = tmp_path / "Second.txt"
    third = tmp_path / "Third.txt"
    db.add_recent_file(first)
    db.add_recent_file(second)
    db.add_recent_file(third)

    # Remove middle item using Path input; remaining order preserved
    db.remove_recent_file(second)
    remaining = db.get_recent_files(limit=10)
    assert [r.name for r in remaining] == ["Third.txt", "First.txt"]

    # Remove using string with forward slashes (normalized via Path identically to add_recent_file)
    db.remove_recent_file(first.as_posix())
    assert [r.name for r in db.get_recent_files(limit=10)] == ["Third.txt"]

    # Removing the same entry twice or a nonexistent entry is harmless
    db.remove_recent_file(first)
    db.remove_recent_file(tmp_path / "does_not_exist.txt")
    assert [r.name for r in db.get_recent_files(limit=10)] == ["Third.txt"]

    # Case-sensitivity matches existing add_recent_file primary-key semantics
    different_case = str(third).swapcase()
    db.remove_recent_file(different_case)
    assert [r.name for r in db.get_recent_files(limit=10)] == ["Third.txt"]

    # Database failure translates through the DatabaseError hierarchy
    def raise_perm(*_args, **_kwargs):
        raise PermissionError("Read-only database")

    monkeypatch.setattr(sqlite3, "connect", raise_perm)
    with pytest.raises(DatabaseAccessError):
        db.remove_recent_file(third)


def test_corrupted_database_raises_without_discarding_file(tmp_path: Path) -> None:
    db_file = tmp_path / "corrupt.db"
    corrupt_bytes = b"NOT A VALID SQLITE FILE - PRESERVE ME"
    db_file.write_bytes(corrupt_bytes)

    with pytest.raises(DatabaseCorruptedError):
        DatabaseManager(db_file)

    assert db_file.exists()
    assert db_file.read_bytes() == corrupt_bytes


def test_locked_database_raises_locked_error(tmp_path: Path) -> None:
    db_file = tmp_path / "locked.db"
    DatabaseManager(db_file)

    blocker = sqlite3.connect(db_file)
    try:
        blocker.execute("BEGIN EXCLUSIVE")
        with pytest.raises(DatabaseLockedError):
            DatabaseManager(db_file, connect_timeout=0.05)
    finally:
        blocker.rollback()
        blocker.close()


def test_unwritable_database_path_raises_access_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    blocker_file = tmp_path / "not_a_dir"
    blocker_file.write_text("file", encoding="utf-8")

    with pytest.raises(DatabaseAccessError):
        DatabaseManager(blocker_file / "omnifile.db")

    def raise_perm(*_args, **_kwargs):
        raise PermissionError("Read-only directory")

    monkeypatch.setattr(sqlite3, "connect", raise_perm)
    with pytest.raises(DatabaseAccessError):
        DatabaseManager(tmp_path / "denied.db")


def test_parent_mkdir_and_stat_permission_failures_preserve_winerror_and_skip_sqlite(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    connect_calls = 0
    real_connect = sqlite3.connect

    def _spy_connect(*args, **kwargs):
        nonlocal connect_calls
        connect_calls += 1
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", _spy_connect)

    # 1. Parent directory creation permission error preserves WinError 5 and skips sqlite3.connect
    missing_parent_db = tmp_path / "protected_parent" / "omnifile.db"

    def _deny_mkdir(self, *args, **kwargs) -> None:
        raise PermissionError(13, "Access is denied", str(self), 5)

    monkeypatch.setattr(Path, "mkdir", _deny_mkdir)
    with pytest.raises(DatabaseAccessError) as mkdir_exc:
        DatabaseManager(missing_parent_db)
    assert "Permission denied accessing database" in str(mkdir_exc.value)
    assert "WinError 5" in str(mkdir_exc.value)
    assert connect_calls == 0

    # 2. Existing parent directory skips mkdir completely across initialization and queries
    monkeypatch.undo()
    monkeypatch.setattr(sqlite3, "connect", _spy_connect)
    existing_dir = tmp_path / "existing_dir"
    existing_dir.mkdir()
    missing_db = existing_dir / "omnifile.db"
    mkdir_calls = 0

    def _forbid_mkdir(self, *args, **kwargs) -> None:
        nonlocal mkdir_calls
        mkdir_calls += 1
        raise AssertionError("mkdir should not be called when parent already exists")

    monkeypatch.setattr(Path, "mkdir", _forbid_mkdir)
    db = DatabaseManager(missing_db)
    assert missing_db.exists()
    assert db.load_preferences().theme == "dark"
    db.set_preference("theme", "light")
    assert db.load_preferences().theme == "light"
    assert mkdir_calls == 0
    assert connect_calls >= 3

    # 3. Database file os.stat PermissionError propagates instead of falling through to sqlite3.connect
    connect_calls = 0
    real_stat = os.stat

    def _deny_db_stat(path, *args, **kwargs):
        if Path(path) == missing_db:
            raise PermissionError(13, "Access is denied", None, 5)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", _deny_db_stat)
    with pytest.raises(DatabaseAccessError) as db_stat_exc:
        DatabaseManager(missing_db)
    assert "Permission denied accessing database" in str(db_stat_exc.value)
    assert "[WinError 5] Access is denied" in str(db_stat_exc.value)
    assert connect_calls == 0

    # 4. Parent directory os.stat PermissionError propagates before mkdir or sqlite3.connect
    connect_calls = 0

    def _deny_parent_stat(path, *args, **kwargs):
        if Path(path) == existing_dir:
            raise PermissionError(13, "Access is denied", str(path), 5)
        return real_stat(path, *args, **kwargs)

    monkeypatch.setattr(os, "stat", _deny_parent_stat)
    with pytest.raises(DatabaseAccessError) as parent_stat_exc:
        DatabaseManager(missing_db)
    assert "Permission denied accessing database" in str(parent_stat_exc.value)
    assert "WinError 5" in str(parent_stat_exc.value)
    assert connect_calls == 0

    # 5. Existing directory at db_path itself fails cleanly without sqlite3.connect
    monkeypatch.undo()
    monkeypatch.setattr(sqlite3, "connect", _spy_connect)
    dir_as_db = tmp_path / "db_is_dir"
    dir_as_db.mkdir()
    with pytest.raises(DatabaseAccessError) as dir_exc:
        DatabaseManager(dir_as_db)
    assert "points to a directory, not a file" in str(dir_exc.value)
    assert connect_calls == 0
