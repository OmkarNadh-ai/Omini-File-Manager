"""Formatting and classification helpers for file sizes, dates, and types."""

from __future__ import annotations

from datetime import datetime

_SIZE_UNITS = ("B", "KB", "MB", "GB", "TB", "PB")

_EXTENSION_TYPES: dict[str, str] = {
    "txt": "Text Document",
    "md": "Markdown Document",
    "rtf": "Rich Text Document",
    "pdf": "PDF Document",
    "doc": "Word Document",
    "docx": "Word Document",
    "xls": "Excel Spreadsheet",
    "xlsx": "Excel Spreadsheet",
    "csv": "CSV File",
    "ppt": "PowerPoint Presentation",
    "pptx": "PowerPoint Presentation",
    "png": "PNG Image",
    "jpg": "JPEG Image",
    "jpeg": "JPEG Image",
    "gif": "GIF Image",
    "bmp": "Bitmap Image",
    "webp": "WebP Image",
    "svg": "SVG Vector Image",
    "ico": "Icon File",
    "tif": "TIFF Image",
    "tiff": "TIFF Image",
    "mp3": "MP3 Audio",
    "wav": "WAV Audio",
    "flac": "FLAC Audio",
    "aac": "AAC Audio",
    "ogg": "OGG Audio",
    "mp4": "MP4 Video",
    "mkv": "MKV Video",
    "avi": "AVI Video",
    "mov": "QuickTime Video",
    "webm": "WebM Video",
    "zip": "ZIP Archive",
    "rar": "RAR Archive",
    "7z": "7-Zip Archive",
    "tar": "TAR Archive",
    "gz": "GZip Archive",
    "py": "Python Source",
    "pyw": "Python GUI Source",
    "js": "JavaScript File",
    "ts": "TypeScript File",
    "html": "HTML Document",
    "htm": "HTML Document",
    "css": "CSS Stylesheet",
    "json": "JSON File",
    "xml": "XML File",
    "yaml": "YAML File",
    "yml": "YAML File",
    "toml": "TOML File",
    "ini": "Configuration File",
    "cfg": "Configuration File",
    "sql": "SQL Script",
    "ps1": "PowerShell Script",
    "bat": "Batch Script",
    "cmd": "Command Script",
    "exe": "Application",
    "msi": "Windows Installer",
    "dll": "Application Extension",
    "lnk": "Shortcut",
    "log": "Log File",
    "db": "SQLite Database",
    "sqlite": "SQLite Database",
    "sqlite3": "SQLite Database",
}


def format_size(size_bytes: int | None, *, is_dir: bool = False) -> str:
    """Format a byte count into a human-readable string (B, KB, MB, GB, ...)."""
    if is_dir:
        return ""
    if size_bytes is None or size_bytes < 0:
        return "--"
    if size_bytes < 1024:
        return f"{size_bytes} B"

    value = float(size_bytes)
    for unit in _SIZE_UNITS[1:]:
        value /= 1024.0
        if value < 1024.0 or unit == _SIZE_UNITS[-1]:
            return f"{value:.1f} {unit}"
    return f"{size_bytes} B"


def format_timestamp(
    timestamp: datetime | float | int | None,
    *,
    fmt: str = "%Y-%m-%d %H:%M",
) -> str:
    """Format a datetime or POSIX timestamp into a human-readable local string."""
    if timestamp is None:
        return "--"

    try:
        if isinstance(timestamp, (int, float)):
            dt = datetime.fromtimestamp(timestamp)
        elif isinstance(timestamp, datetime):
            dt = timestamp.astimezone() if timestamp.tzinfo is not None else timestamp
        else:
            return "--"
        return dt.strftime(fmt)
    except (OSError, OverflowError, ValueError):
        return "--"


def classify_file_type(extension: str, *, is_dir: bool = False) -> str:
    """Return a user-friendly type description for a file or folder."""
    if is_dir:
        return "Folder"

    normalized = extension.strip().lower().lstrip(".")
    if not normalized:
        return "File"
    if normalized in _EXTENSION_TYPES:
        return _EXTENSION_TYPES[normalized]
    return f"{normalized.upper()} File"
