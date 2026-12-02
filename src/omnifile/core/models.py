"""Domain data models for OmniFile Manager."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path


@dataclass(slots=True)
class FileEntry:
    """Represents a single file or folder in a directory listing."""

    name: str
    path: Path
    is_dir: bool
    extension: str = ""
    size_bytes: int | None = None
    modified_at: datetime | None = None
    created_at: datetime | None = None
    is_hidden: bool = False
    is_readonly: bool = False
    is_symlink: bool = False
    is_junction: bool = False
    is_reparse_point: bool = False
    metadata_error: str | None = None


@dataclass(slots=True)
class DirectoryListing:
    """Result of reading the immediate contents of a directory."""

    path: Path
    entries: list[FileEntry] = field(default_factory=list)
    error: str | None = None
    skipped_count: int = 0


@dataclass(slots=True)
class LocationEntry:
    """Represents a standard user location shown in the sidebar."""

    name: str
    path: Path
    kind: str
    exists: bool = True


@dataclass(slots=True)
class DriveInfo:
    """Represents a logical drive discovered on the system."""

    letter: str
    path: Path
    label: str = ""
    drive_type: str = "unknown"
    total_bytes: int | None = None
    free_bytes: int | None = None
    is_accessible: bool = True
    error: str | None = None


@dataclass(slots=True)
class OperationResult:
    """Structured outcome for filesystem operations."""

    success: bool
    message: str
    source: Path | None = None
    destination: Path | None = None
    error_code: str | None = None
    succeeded_items: list[Path] = field(default_factory=list)
    failed_items: list[tuple[Path, str]] = field(default_factory=list)


@dataclass(slots=True)
class SearchResult:
    """Result of searching a directory for matching filenames."""

    root: Path
    query: str
    recursive: bool
    matches: list[FileEntry] = field(default_factory=list)
    cancelled: bool = False
    skipped_dirs: int = 0
    errors: list[str] = field(default_factory=list)


@dataclass(slots=True)
class AppPreferences:
    """User preferences persisted in SQLite."""

    theme: str = "light"
    view_mode: str = "list"
    last_directory: str | None = None
    show_hidden: bool = False
    sort_by: str = "name"
    sort_ascending: bool = True
    window_geometry: str | None = None


@dataclass(slots=True)
class RecentFileRecord:
    """Represents a recently opened file or folder record."""

    path: str
    name: str
    accessed_at: str
    is_dir: bool = False
