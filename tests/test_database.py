"""Unit tests for SQLite database initialization, preferences, and recent files."""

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

    defaults = db.load_preferences()
    assert defaults.theme == "light"
    assert defaults.view_mode == "list"

    updated = AppPreferences(
        theme="dark",
        view_mode="grid",
        last_directory="C:\\Users\\tester\\Documents",
        show_hidden=True,
        sort_by="modified",
        sort_ascending=False,
        window_geometry="1200x800",
    )
    db.save_preferences(updated)

    reloaded = db.load_preferences()
    assert reloaded == updated

    # Invalid stored values fall back safely
    db.set_preference("theme", "neon")
    db.set_preference("view_mode", "invalid")
    sanitized = db.load_preferences()
    assert sanitized.theme == "light"
    assert sanitized.view_mode == "list"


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
