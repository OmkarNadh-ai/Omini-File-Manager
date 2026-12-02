"""Windows user location resolution and safe drive discovery."""

from __future__ import annotations

import ctypes
import os
import shutil
import sys
import uuid
from collections.abc import Mapping
from pathlib import Path

from omnifile.core.models import DriveInfo, LocationEntry

# Official Windows Known Folder GUIDs (ShlObj / KnownFolders.h)
_KNOWN_FOLDER_GUIDS: dict[str, str] = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
}

_STANDARD_FOLDER_ORDER: tuple[tuple[str, str, str], ...] = (
    ("home", "Home", ""),
    ("desktop", "Desktop", "Desktop"),
    ("documents", "Documents", "Documents"),
    ("downloads", "Downloads", "Downloads"),
    ("pictures", "Pictures", "Pictures"),
)

_ONEDRIVE_REDIRECTABLE: frozenset[str] = frozenset({"desktop", "documents", "pictures"})

_DRIVE_TYPE_LABELS: dict[int, str] = {
    2: "removable",
    3: "fixed",
    4: "network",
    5: "cdrom",
    6: "ramdisk",
}

_SEM_FAILCRITICALERRORS = 0x0001


def _safe_is_dir(path: Path) -> bool:
    """Return True if path exists and is a directory without raising OS errors."""
    try:
        return path.is_dir()
    except OSError:
        return False


def _query_windows_known_folder(guid_str: str) -> Path | None:
    """Query Windows SHGetKnownFolderPath for a Known Folder GUID."""
    if sys.platform != "win32":
        return None

    try:
        shell32 = ctypes.windll.shell32
        ole32 = ctypes.windll.ole32
    except AttributeError:
        return None

    guid_bytes = uuid.UUID(guid_str).bytes_le
    guid_buffer = (ctypes.c_ubyte * 16).from_buffer_copy(guid_bytes)
    pwstr = ctypes.c_wchar_p()

    try:
        hresult = shell32.SHGetKnownFolderPath(
            ctypes.byref(guid_buffer),
            0,
            None,
            ctypes.byref(pwstr),
        )
        if hresult != 0 or not pwstr.value:
            return None
        return Path(pwstr.value)
    except OSError:
        return None
    finally:
        if pwstr:
            try:
                ole32.CoTaskMemFree(pwstr)
            except OSError:
                pass


def _resolve_known_folder_fallback(
    kind: str,
    folder_name: str,
    home: Path,
    env: Mapping[str, str],
) -> Path:
    """Resolve standard folders via OneDrive variables or Home directory fallback."""
    if kind in _ONEDRIVE_REDIRECTABLE:
        for env_key in ("OneDrive", "OneDriveCommercial", "OneDriveConsumer"):
            onedrive_root = env.get(env_key)
            if onedrive_root:
                candidate = Path(onedrive_root) / folder_name
                if _safe_is_dir(candidate):
                    return candidate

    return home / folder_name


def get_standard_locations(
    *,
    home_dir: Path | None = None,
    env: Mapping[str, str] | None = None,
    known_folder_resolver=_query_windows_known_folder,
) -> list[LocationEntry]:
    """Return standard Windows user locations (Home, Desktop, Documents, Downloads, Pictures).

    Handles redirected folders such as OneDrive Desktop without scanning the filesystem.
    """
    resolved_home = home_dir or Path.home()
    resolved_env = env if env is not None else os.environ
    locations: list[LocationEntry] = []

    for kind, display_name, default_subfolder in _STANDARD_FOLDER_ORDER:
        if kind == "home":
            path = resolved_home
        else:
            guid = _KNOWN_FOLDER_GUIDS[kind]
            path = known_folder_resolver(guid) if known_folder_resolver else None
            if path is None or not _safe_is_dir(path):
                path = _resolve_known_folder_fallback(
                    kind, default_subfolder, resolved_home, resolved_env
                )

        locations.append(
            LocationEntry(
                name=display_name,
                path=path,
                kind=kind,
                exists=_safe_is_dir(path),
            )
        )

    return locations


def _get_windows_drive_roots() -> list[str]:
    """Return active logical drive root strings (e.g., ['C:\\\\', 'D:\\\\']) via GetLogicalDrives."""
    if sys.platform != "win32":
        return []

    try:
        bitmask = ctypes.windll.kernel32.GetLogicalDrives()
    except (AttributeError, OSError):
        return []

    roots: list[str] = []
    for index in range(26):
        if bitmask & (1 << index):
            roots.append(f"{chr(65 + index)}:\\")
    return roots


def _get_windows_drive_type(root: str) -> str:
    """Return normalized Windows drive type string for a drive root."""
    if sys.platform != "win32":
        return "unknown"

    try:
        code = ctypes.windll.kernel32.GetDriveTypeW(ctypes.c_wchar_p(root))
        return _DRIVE_TYPE_LABELS.get(code, "unknown")
    except (AttributeError, OSError):
        return "unknown"


def _get_windows_volume_label(root: str) -> str:
    """Safely read a Windows volume label, returning empty string if unavailable."""
    if sys.platform != "win32":
        return ""

    label_buf = ctypes.create_unicode_buffer(261)
    try:
        ok = ctypes.windll.kernel32.GetVolumeInformationW(
            ctypes.c_wchar_p(root),
            label_buf,
            len(label_buf),
            None,
            None,
            None,
            None,
            0,
        )
        return label_buf.value.strip() if ok else ""
    except (AttributeError, OSError):
        return ""


def _probe_drive(
    root: str,
    *,
    drive_type_fn=_get_windows_drive_type,
    volume_label_fn=_get_windows_volume_label,
    disk_usage_fn=shutil.disk_usage,
) -> DriveInfo:
    """Inspect a single drive root safely, handling inaccessible or empty drives."""
    drive_path = Path(root)
    letter = root.rstrip("\\/")
    drive_type = drive_type_fn(root)

    try:
        label = volume_label_fn(root)
        usage = disk_usage_fn(drive_path)
        return DriveInfo(
            letter=letter,
            path=drive_path,
            label=label,
            drive_type=drive_type,
            total_bytes=usage.total,
            free_bytes=usage.free,
            is_accessible=True,
        )
    except (PermissionError, OSError) as exc:
        return DriveInfo(
            letter=letter,
            path=drive_path,
            label="",
            drive_type=drive_type,
            total_bytes=None,
            free_bytes=None,
            is_accessible=False,
            error=str(exc) or "Drive is not accessible",
        )


def discover_drives(
    *,
    drive_roots_fn=_get_windows_drive_roots,
    drive_type_fn=_get_windows_drive_type,
    volume_label_fn=_get_windows_volume_label,
    disk_usage_fn=shutil.disk_usage,
) -> list[DriveInfo]:
    """Discover available logical drives safely without triggering OS modal error popups."""
    roots = drive_roots_fn()
    if not roots:
        return []

    old_mode = ctypes.c_uint(0)
    changed_error_mode = False
    if sys.platform == "win32":
        try:
            kernel32 = ctypes.windll.kernel32
            changed_error_mode = bool(
                kernel32.SetThreadErrorMode(_SEM_FAILCRITICALERRORS, ctypes.byref(old_mode))
            )
        except (AttributeError, OSError):
            changed_error_mode = False

    try:
        return [
            _probe_drive(
                root,
                drive_type_fn=drive_type_fn,
                volume_label_fn=volume_label_fn,
                disk_usage_fn=disk_usage_fn,
            )
            for root in roots
        ]
    finally:
        if changed_error_mode and sys.platform == "win32":
            try:
                ctypes.windll.kernel32.SetThreadErrorMode(old_mode.value, None)
            except (AttributeError, OSError):
                pass
