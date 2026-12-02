"""Safe filesystem listing and manipulation operations using pathlib, shutil, and Send2Trash."""

from __future__ import annotations

import errno
import hashlib
import os
import shutil
import stat
import tempfile
from collections.abc import Sequence
from datetime import datetime
from pathlib import Path

from send2trash import send2trash

from omnifile.core.locations import get_standard_locations
from omnifile.core.models import DirectoryListing, FileEntry, OperationResult

_INVALID_WIN_CHARS = frozenset('<>:"/\\|?*')
_WINDOWS_RESERVED_NAMES = frozenset(
    {
        "CON",
        "PRN",
        "AUX",
        "NUL",
        *(f"COM{i}" for i in range(1, 10)),
        *(f"LPT{i}" for i in range(1, 10)),
    }
)


def _normalize_path(path: Path | str) -> Path:
    """Convert a string or Path into a Path without resolving away broken symlinks."""
    return path if isinstance(path, Path) else Path(path)


def _safe_resolve(path: Path) -> Path:
    """Resolve a path to its canonical form safely."""
    try:
        return path.resolve(strict=False)
    except OSError:
        return Path(os.path.abspath(str(path)))


def _is_same_target(first: Path, second: Path) -> bool:
    """Return True if two paths refer to the exact same filesystem object."""
    try:
        return os.path.samefile(first, second)
    except OSError:
        return os.path.normcase(str(_safe_resolve(first))) == os.path.normcase(
            str(_safe_resolve(second))
        )


def _is_hidden_entry(name: str, stat_result: os.stat_result | None) -> bool:
    """Detect whether an item is hidden on Windows or dot-prefixed."""
    if stat_result is not None:
        attrs = getattr(stat_result, "st_file_attributes", 0)
        if attrs & getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0):
            return True
    return name.startswith(".")


def _is_readonly_entry(stat_result: os.stat_result | None) -> bool:
    """Detect whether an item is marked read-only."""
    if stat_result is None:
        return False
    attrs = getattr(stat_result, "st_file_attributes", 0)
    if attrs & getattr(stat, "FILE_ATTRIBUTE_READONLY", 0):
        return True
    return not bool(stat_result.st_mode & stat.S_IWUSR)


def build_file_entry(dir_entry: os.DirEntry[str]) -> FileEntry:
    """Construct a FileEntry from an os.DirEntry while handling metadata errors safely."""
    entry_path = Path(dir_entry.path)
    try:
        is_symlink = dir_entry.is_symlink()
    except OSError:
        is_symlink = False

    is_junction = False
    is_junction_fn = getattr(dir_entry, "is_junction", None)
    try:
        if callable(is_junction_fn):
            is_junction = bool(is_junction_fn())
        elif hasattr(os.path, "isjunction"):
            is_junction = os.path.isjunction(dir_entry.path)
    except OSError:
        is_junction = False

    try:
        is_dir = dir_entry.is_dir(follow_symlinks=False)
    except OSError:
        is_dir = False

    stat_result: os.stat_result | None = None
    metadata_error: str | None = None
    try:
        stat_result = dir_entry.stat(follow_symlinks=False)
    except (PermissionError, OSError) as exc:
        metadata_error = str(exc) or "Metadata unavailable"

    reparse_attr = False
    if stat_result is not None:
        attrs = getattr(stat_result, "st_file_attributes", 0)
        reparse_attr = bool(attrs & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0))
    is_reparse_point = is_symlink or is_junction or reparse_attr

    size_bytes = None
    modified_at = None
    created_at = None
    if stat_result is not None:
        if not is_dir:
            size_bytes = stat_result.st_size
        try:
            modified_at = datetime.fromtimestamp(stat_result.st_mtime)
        except (OSError, OverflowError, ValueError):
            modified_at = None
        try:
            created_at = datetime.fromtimestamp(stat_result.st_ctime)
        except (OSError, OverflowError, ValueError):
            created_at = None

    extension = "" if is_dir else entry_path.suffix.lower()

    return FileEntry(
        name=dir_entry.name,
        path=entry_path,
        is_dir=is_dir,
        extension=extension,
        size_bytes=size_bytes,
        modified_at=modified_at,
        created_at=created_at,
        is_hidden=_is_hidden_entry(dir_entry.name, stat_result),
        is_readonly=_is_readonly_entry(stat_result),
        is_symlink=is_symlink,
        is_junction=is_junction,
        is_reparse_point=is_reparse_point,
        metadata_error=metadata_error,
    )


def list_directory(
    directory: Path | str,
    *,
    include_hidden: bool = False,
) -> DirectoryListing:
    """List only the immediate contents of a directory with graceful error handling."""
    target = _normalize_path(directory)
    try:
        if not target.exists():
            return DirectoryListing(path=target, error="Folder does not exist.")
        if not target.is_dir():
            return DirectoryListing(path=target, error="Path is not a folder.")
    except (PermissionError, OSError) as exc:
        return DirectoryListing(path=target, error=str(exc) or "Cannot access folder.")

    entries: list[FileEntry] = []
    skipped = 0
    try:
        with os.scandir(target) as scanner:
            for item in scanner:
                try:
                    entry = build_file_entry(item)
                except (PermissionError, OSError):
                    skipped += 1
                    continue
                if not include_hidden and entry.is_hidden:
                    continue
                entries.append(entry)
    except PermissionError:
        return DirectoryListing(
            path=target,
            error="Permission denied: you do not have access to this folder.",
        )
    except OSError as exc:
        return DirectoryListing(path=target, error=str(exc) or "Unable to read folder.")

    entries.sort(key=lambda item: (not item.is_dir, item.name.casefold()))
    return DirectoryListing(path=target, entries=entries, skipped_count=skipped)


def validate_entry_name(name: str) -> OperationResult | None:
    """Validate a single file or folder name for Windows safety.

    Returns None when valid, or an OperationResult describing the validation failure.
    """
    if not name or not name.strip():
        return OperationResult(
            success=False,
            message="Name cannot be empty or whitespace.",
            error_code="invalid_name",
        )
    if name in {".", ".."}:
        return OperationResult(
            success=False,
            message="Name cannot be '.' or '..'.",
            error_code="invalid_name",
        )
    if any(ch in _INVALID_WIN_CHARS or ord(ch) < 32 for ch in name):
        return OperationResult(
            success=False,
            message='Name contains invalid characters (< > : " / \\ | ? * or control characters).',
            error_code="invalid_name",
        )
    if name.endswith((" ", ".")):
        return OperationResult(
            success=False,
            message="Windows file and folder names cannot end with a space or period.",
            error_code="invalid_name",
        )

    stem = name.split(".", 1)[0].upper()
    if stem in _WINDOWS_RESERVED_NAMES:
        return OperationResult(
            success=False,
            message=f"'{name}' is a reserved Windows device name.",
            error_code="invalid_name",
        )
    return None


def _normalize_for_compare(path: Path) -> Path:
    """Normalize lexical path components without dereferencing symlinks."""
    return Path(os.path.abspath(str(path)))


def _get_protected_roots(
    known_paths: Sequence[Path] | None = None,
) -> tuple[set[str], list[Path]]:
    """Return exact-match protected user roots and subtree-protected system roots."""
    home = Path.home()
    exact_roots: list[Path] = [home, home / "AppData"]
    if home.parent != home:
        exact_roots.append(home.parent)

    if known_paths is not None:
        exact_roots.extend(known_paths)
    else:
        exact_roots.extend(loc.path for loc in get_standard_locations())

    for env_var in (
        "OneDrive",
        "OneDriveCommercial",
        "OneDriveConsumer",
        "LOCALAPPDATA",
        "APPDATA",
    ):
        val = os.environ.get(env_var)
        if val:
            exact_roots.append(Path(val))

    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        exact_roots.append(Path(local_app_data) / "OmniFileManager")

    system_tree_roots: list[Path] = []
    for env_var in ("SystemRoot", "WINDIR", "ProgramFiles", "ProgramFiles(x86)", "ProgramData"):
        val = os.environ.get(env_var)
        if val:
            system_tree_roots.append(Path(val))

    sys_root = os.environ.get("SystemRoot") or os.environ.get("WINDIR")
    if sys_root:
        system_tree_roots.extend(
            [
                Path(sys_root) / "System32",
                Path(sys_root) / "SysWOW64",
            ]
        )

    exact_set = {
        os.path.normcase(str(norm))
        for p in exact_roots
        for norm in (_normalize_for_compare(p), _safe_resolve(p))
    }
    resolved_trees = [_safe_resolve(p) for p in system_tree_roots]
    return exact_set, resolved_trees


def is_protected_path(
    path: Path | str,
    *,
    known_paths: Sequence[Path] | None = None,
) -> bool:
    """Return True if path is a drive root, protected user root, or inside a Windows system root."""
    raw_path = _normalize_path(path)
    lexical = _normalize_for_compare(raw_path)
    resolved = _safe_resolve(raw_path)

    if lexical.parent == lexical or resolved.parent == resolved:
        return True

    exact_set, tree_roots = _get_protected_roots(known_paths=known_paths)
    if (
        os.path.normcase(str(lexical)) in exact_set
        or os.path.normcase(str(resolved)) in exact_set
    ):
        return True

    for sys_root in tree_roots:
        for candidate in (lexical, resolved):
            if _is_same_target(candidate, sys_root):
                return True
            try:
                candidate.relative_to(sys_root)
                return True
            except ValueError:
                continue
    return False


def _is_same_or_descendant(source: Path, candidate_dir: Path) -> bool:
    """Return True if candidate_dir is inside source or equal to source."""
    src_resolved = _safe_resolve(source)
    dst_resolved = _safe_resolve(candidate_dir)
    if _is_same_target(src_resolved, dst_resolved):
        return True
    try:
        dst_resolved.relative_to(src_resolved)
        return True
    except ValueError:
        return False


def create_folder(parent: Path | str, name: str) -> OperationResult:
    """Create a new folder inside parent without overwriting existing entries."""
    parent_path = _normalize_path(parent)
    name_error = validate_entry_name(name)
    if name_error is not None:
        return name_error

    try:
        if not parent_path.exists() or not parent_path.is_dir():
            return OperationResult(
                success=False,
                message="Parent directory does not exist.",
                source=parent_path,
                error_code="not_found",
            )
    except (PermissionError, OSError) as exc:
        return OperationResult(
            success=False,
            message=str(exc) or "Cannot access parent directory.",
            source=parent_path,
            error_code="permission_denied",
        )

    target = parent_path / name
    try:
        if target.exists() or target.is_symlink():
            return OperationResult(
                success=False,
                message=f"An item named '{name}' already exists.",
                destination=target,
                error_code="already_exists",
            )
        target.mkdir(parents=False, exist_ok=False)
        return OperationResult(
            success=True,
            message=f"Created folder '{name}'.",
            destination=target,
        )
    except FileExistsError:
        return OperationResult(
            success=False,
            message=f"An item named '{name}' already exists.",
            destination=target,
            error_code="already_exists",
        )
    except PermissionError:
        return OperationResult(
            success=False,
            message="Permission denied while creating folder.",
            destination=target,
            error_code="permission_denied",
        )
    except OSError as exc:
        return OperationResult(
            success=False,
            message=str(exc) or "Failed to create folder.",
            destination=target,
            error_code="os_error",
        )


def rename_item(
    source: Path | str,
    new_name: str,
    *,
    overwrite: bool = False,
) -> OperationResult:
    """Rename a file or folder safely with protected-path and collision checks."""
    src_path = _normalize_path(source)
    name_error = validate_entry_name(new_name)
    if name_error is not None:
        return name_error

    try:
        if not src_path.exists() and not src_path.is_symlink():
            return OperationResult(
                success=False,
                message="Source item does not exist.",
                source=src_path,
                error_code="not_found",
            )
    except (PermissionError, OSError) as exc:
        return OperationResult(
            success=False,
            message=str(exc) or "Cannot access source item.",
            source=src_path,
            error_code="permission_denied",
        )

    if is_protected_path(src_path):
        return OperationResult(
            success=False,
            message="Cannot rename a protected system or root folder.",
            source=src_path,
            error_code="protected_path",
        )

    target = src_path.with_name(new_name)
    if src_path.name == new_name:
        return OperationResult(
            success=True,
            message="Name is unchanged.",
            source=src_path,
            destination=target,
        )

    try:
        target_exists = target.exists() or target.is_symlink()
        same_item = target_exists and _is_same_target(src_path, target)

        if target_exists and not same_item:
            if not overwrite:
                return OperationResult(
                    success=False,
                    message=f"An item named '{new_name}' already exists.",
                    source=src_path,
                    destination=target,
                    error_code="already_exists",
                )
            if src_path.is_dir() or target.is_dir():
                return OperationResult(
                    success=False,
                    message="Cannot overwrite a folder when renaming.",
                    source=src_path,
                    destination=target,
                    error_code="invalid_operation",
                )
            os.replace(src_path, target)
        else:
            src_path.rename(target)

        return OperationResult(
            success=True,
            message=f"Renamed '{src_path.name}' to '{new_name}'.",
            source=src_path,
            destination=target,
        )
    except PermissionError:
        return OperationResult(
            success=False,
            message="Permission denied while renaming item.",
            source=src_path,
            destination=target,
            error_code="permission_denied",
        )
    except OSError as exc:
        return OperationResult(
            success=False,
            message=str(exc) or "Failed to rename item.",
            source=src_path,
            destination=target,
            error_code="os_error",
        )


def _prepare_transfer_target(
    src_path: Path,
    dst_dir: Path,
    new_name: str | None,
) -> tuple[Path | None, OperationResult | None]:
    """Validate source and destination directory for copy/move operations."""
    target_name = new_name if new_name is not None else src_path.name
    name_error = validate_entry_name(target_name)
    if name_error is not None:
        return None, name_error

    try:
        if not src_path.exists():
            return None, OperationResult(
                success=False,
                message="Source item does not exist.",
                source=src_path,
                error_code="not_found",
            )
        if not dst_dir.exists() or not dst_dir.is_dir():
            return None, OperationResult(
                success=False,
                message="Destination folder does not exist.",
                source=src_path,
                destination=dst_dir,
                error_code="not_found",
            )
    except (PermissionError, OSError) as exc:
        return None, OperationResult(
            success=False,
            message=str(exc) or "Cannot access source or destination.",
            source=src_path,
            destination=dst_dir,
            error_code="permission_denied",
        )

    if src_path.is_dir() and _is_same_or_descendant(src_path, dst_dir):
        return None, OperationResult(
            success=False,
            message="Cannot copy or move a folder into itself or one of its subfolders.",
            source=src_path,
            destination=dst_dir,
            error_code="invalid_operation",
        )

    return dst_dir / target_name, None


def copy_item(
    source: Path | str,
    destination_dir: Path | str,
    *,
    new_name: str | None = None,
    overwrite: bool = False,
) -> OperationResult:
    """Copy a file or folder into destination_dir without overwriting unless permitted."""
    src_path = _normalize_path(source)
    dst_dir = _normalize_path(destination_dir)
    target, error = _prepare_transfer_target(src_path, dst_dir, new_name)
    if error is not None or target is None:
        return error  # type: ignore[return-value]

    try:
        target_exists = target.exists() or target.is_symlink()
        if target_exists:
            if _is_same_target(src_path, target):
                return OperationResult(
                    success=False,
                    message="Source and destination refer to the same item.",
                    source=src_path,
                    destination=target,
                    error_code="already_exists",
                )
            if not overwrite:
                return OperationResult(
                    success=False,
                    message=f"'{target.name}' already exists in destination.",
                    source=src_path,
                    destination=target,
                    error_code="already_exists",
                )
            if target.is_symlink():
                return OperationResult(
                    success=False,
                    message="Cannot overwrite a symbolic link directly.",
                    source=src_path,
                    destination=target,
                    error_code="invalid_operation",
                )
            if src_path.is_dir() != target.is_dir():
                return OperationResult(
                    success=False,
                    message="Cannot overwrite a folder with a file or a file with a folder.",
                    source=src_path,
                    destination=target,
                    error_code="invalid_operation",
                )

        if src_path.is_dir():
            shutil.copytree(src_path, target, dirs_exist_ok=overwrite, symlinks=True)
        else:
            shutil.copy2(src_path, target)

        return OperationResult(
            success=True,
            message=f"Copied '{src_path.name}' to '{dst_dir}'.",
            source=src_path,
            destination=target,
        )
    except PermissionError:
        return OperationResult(
            success=False,
            message="Permission denied while copying item.",
            source=src_path,
            destination=target,
            error_code="permission_denied",
        )
    except OSError as exc:
        return OperationResult(
            success=False,
            message=str(exc) or "Failed to copy item.",
            source=src_path,
            destination=target,
            error_code="os_error",
        )


def _is_exdev_error(exc: OSError) -> bool:
    """Return True when an OS error indicates a cross-device/cross-drive link."""
    return exc.errno == errno.EXDEV or getattr(exc, "winerror", None) == 17


def _sha256_file(path: Path, *, chunk_size: int = 65536) -> str:
    """Compute SHA-256 hex digest of a file in chunks."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        while chunk := handle.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def _verify_copied_file(src_path: Path, staged_path: Path) -> bool:
    """Verify staged file size and SHA-256 digest match the original source."""
    if src_path.stat().st_size != staged_path.stat().st_size:
        return False
    return _sha256_file(src_path) == _sha256_file(staged_path)


def _count_tree_entries(root: Path) -> int:
    """Count files and directories inside a directory tree without following symlinks."""
    total = 0
    stack = [root]
    while stack:
        current = stack.pop()
        with os.scandir(current) as scanner:
            for item in scanner:
                total += 1
                is_link = item.is_symlink()
                is_junc = bool(getattr(item, "is_junction", lambda: False)())
                if not is_link and not is_junc and item.is_dir(follow_symlinks=False):
                    stack.append(Path(item.path))
    return total


def _send_single_to_recycle_bin(path: Path) -> tuple[bool, str | None, str | None]:
    """Move a single path to the Recycle Bin without permanent-deletion fallback."""
    try:
        send2trash(str(path))
        return True, None, None
    except PermissionError:
        return False, "permission_denied", "Permission denied while moving item to the Recycle Bin."
    except Exception as exc:  # noqa: BLE001 - Send2Trash raises platform-specific errors
        return False, "trash_failed", str(exc) or "Recycle Bin operation failed."


def _cross_drive_move_file(
    src_path: Path,
    target: Path,
) -> OperationResult:
    """Move a file across drives to a new destination via verified sibling staging."""
    if target.exists() or target.is_symlink():
        return OperationResult(
            success=False,
            message=(
                f"Cannot overwrite existing destination '{target.name}' across different drives; "
                "existing files were preserved."
            ),
            source=src_path,
            destination=target,
            error_code="cross_drive_overwrite_unsupported",
        )

    fd, tmp_name = tempfile.mkstemp(
        dir=target.parent,
        prefix=f".{target.name}.",
        suffix=".omnifile_tmp",
    )
    os.close(fd)
    staged_path = Path(tmp_name)

    try:
        shutil.copy2(src_path, staged_path)
        if not _verify_copied_file(src_path, staged_path):
            return OperationResult(
                success=False,
                message="Cross-drive transfer verification failed; existing files were preserved.",
                source=src_path,
                destination=target,
                error_code="verification_failed",
            )

        os.rename(staged_path, target)
    except PermissionError:
        return OperationResult(
            success=False,
            message="Permission denied during cross-drive file move; existing files were preserved.",
            source=src_path,
            destination=target,
            error_code="permission_denied",
        )
    except OSError as exc:
        return OperationResult(
            success=False,
            message=f"Cross-drive file move failed ({exc}); existing files were preserved.",
            source=src_path,
            destination=target,
            error_code="os_error",
        )
    finally:
        if staged_path.exists():
            try:
                staged_path.unlink(missing_ok=True)
            except OSError:
                pass

    trashed, trash_code, trash_err = _send_single_to_recycle_bin(src_path)
    if not trashed:
        return OperationResult(
            success=False,
            message=(
                f"Copied verified file to '{target}', but failed to move original "
                f"'{src_path}' to the Recycle Bin: {trash_err}"
            ),
            source=src_path,
            destination=target,
            error_code=trash_code or "trash_failed",
        )

    return OperationResult(
        success=True,
        message=f"Moved '{src_path.name}' to '{target.parent}'.",
        source=src_path,
        destination=target,
    )


def _cross_drive_move_directory(src_path: Path, target: Path) -> OperationResult:
    """Move a directory across drives to a new destination via sibling staging."""
    if target.exists() or target.is_symlink():
        return OperationResult(
            success=False,
            message=(
                f"Cannot overwrite existing destination '{target.name}' across different drives; "
                "existing files were preserved."
            ),
            source=src_path,
            destination=target,
            error_code="cross_drive_overwrite_unsupported",
        )

    staging_root = Path(tempfile.mkdtemp(dir=target.parent, prefix=".omnifile_move_"))
    staged_dir = staging_root / target.name

    try:
        shutil.copytree(src_path, staged_dir, symlinks=True)
        if _count_tree_entries(src_path) != _count_tree_entries(staged_dir):
            return OperationResult(
                success=False,
                message="Cross-drive folder verification failed; existing files were preserved.",
                source=src_path,
                destination=target,
                error_code="verification_failed",
            )
        os.rename(staged_dir, target)
    except PermissionError:
        return OperationResult(
            success=False,
            message="Permission denied during cross-drive folder move; existing files were preserved.",
            source=src_path,
            destination=target,
            error_code="permission_denied",
        )
    except OSError as exc:
        return OperationResult(
            success=False,
            message=f"Cross-drive folder move failed ({exc}); existing files were preserved.",
            source=src_path,
            destination=target,
            error_code="os_error",
        )
    finally:
        if staging_root.exists():
            shutil.rmtree(staging_root, ignore_errors=True)

    trashed, trash_code, trash_err = _send_single_to_recycle_bin(src_path)
    if not trashed:
        return OperationResult(
            success=False,
            message=(
                f"Copied verified folder to '{target}', but failed to move original "
                f"'{src_path}' to the Recycle Bin: {trash_err}"
            ),
            source=src_path,
            destination=target,
            error_code=trash_code or "trash_failed",
        )

    return OperationResult(
        success=True,
        message=f"Moved '{src_path.name}' to '{target.parent}'.",
        source=src_path,
        destination=target,
    )


def move_item(
    source: Path | str,
    destination_dir: Path | str,
    *,
    new_name: str | None = None,
    overwrite: bool = False,
) -> OperationResult:
    """Move a file or folder into destination_dir safely."""
    src_path = _normalize_path(source)
    dst_dir = _normalize_path(destination_dir)

    if is_protected_path(src_path):
        return OperationResult(
            success=False,
            message="Cannot move a protected system or root folder.",
            source=src_path,
            destination=dst_dir,
            error_code="protected_path",
        )

    target, error = _prepare_transfer_target(src_path, dst_dir, new_name)
    if error is not None or target is None:
        return error  # type: ignore[return-value]

    try:
        target_exists = target.exists() or target.is_symlink()
        same_item = target_exists and _is_same_target(src_path, target)

        if same_item:
            if src_path.name == target.name:
                return OperationResult(
                    success=False,
                    message="Source and destination are identical.",
                    source=src_path,
                    destination=target,
                    error_code="already_exists",
                )
            src_path.rename(target)
            return OperationResult(
                success=True,
                message=f"Moved '{src_path.name}' to '{dst_dir}'.",
                source=src_path,
                destination=target,
            )

        if target_exists:
            if not overwrite:
                return OperationResult(
                    success=False,
                    message=f"'{target.name}' already exists in destination.",
                    source=src_path,
                    destination=target,
                    error_code="already_exists",
                )
            if src_path.is_dir() or target.is_dir():
                return OperationResult(
                    success=False,
                    message="Cannot overwrite a folder when moving.",
                    source=src_path,
                    destination=target,
                    error_code="invalid_operation",
                )
            if target.is_symlink():
                return OperationResult(
                    success=False,
                    message="Cannot overwrite a symbolic link when moving.",
                    source=src_path,
                    destination=target,
                    error_code="invalid_operation",
                )

        try:
            if overwrite and target_exists:
                os.replace(src_path, target)
            else:
                os.rename(src_path, target)
        except OSError as exc:
            if not _is_exdev_error(exc):
                raise
            if target_exists:
                return OperationResult(
                    success=False,
                    message=(
                        f"Cannot overwrite existing destination '{target.name}' across "
                        "different drives; both source and destination were preserved."
                    ),
                    source=src_path,
                    destination=target,
                    error_code="cross_drive_overwrite_unsupported",
                )
            if src_path.is_dir():
                return _cross_drive_move_directory(src_path, target)
            return _cross_drive_move_file(src_path, target)

        return OperationResult(
            success=True,
            message=f"Moved '{src_path.name}' to '{dst_dir}'.",
            source=src_path,
            destination=target,
        )
    except PermissionError:
        return OperationResult(
            success=False,
            message="Permission denied while moving item.",
            source=src_path,
            destination=target,
            error_code="permission_denied",
        )
    except OSError as exc:
        return OperationResult(
            success=False,
            message=str(exc) or "Failed to move item.",
            source=src_path,
            destination=target,
            error_code="os_error",
        )


def delete_to_recycle_bin(
    targets: Path | str | Sequence[Path | str],
    *,
    confirmed: bool = False,
) -> OperationResult:
    """Move one or more files/folders to the Windows Recycle Bin via Send2Trash.

    Requires confirmed=True and never permanently deletes files or falls back to unlink/rmtree.
    Reports per-item results accurately if a multi-item batch partially succeeds.
    """
    if not confirmed:
        return OperationResult(
            success=False,
            message="Deletion aborted: explicit user confirmation is required.",
            error_code="confirmation_required",
        )

    raw_items = [targets] if isinstance(targets, (Path, str)) else list(targets)
    if not raw_items:
        return OperationResult(
            success=False,
            message="No items specified for deletion.",
            error_code="invalid_operation",
        )

    resolved_targets: list[Path] = []
    for item in raw_items:
        path = _normalize_path(item)
        try:
            if not path.exists() and not path.is_symlink():
                return OperationResult(
                    success=False,
                    message=f"Item does not exist: '{path}'.",
                    source=path,
                    error_code="not_found",
                )
        except (PermissionError, OSError) as exc:
            return OperationResult(
                success=False,
                message=str(exc) or f"Cannot access '{path}'.",
                source=path,
                error_code="permission_denied",
            )

        if is_protected_path(path):
            return OperationResult(
                success=False,
                message=f"Cannot delete protected path: '{path}'.",
                source=path,
                error_code="protected_path",
            )
        resolved_targets.append(path)

    trashed: list[Path] = []
    failed: list[tuple[Path, str]] = []
    last_error_code: str | None = None

    for path in resolved_targets:
        ok, err_code, err_msg = _send_single_to_recycle_bin(path)
        if ok:
            trashed.append(path)
        else:
            last_error_code = err_code
            failed.append((path, err_msg or "Recycle Bin operation failed."))

    total = len(resolved_targets)
    if not failed:
        summary = (
            f"Moved '{trashed[0].name}' to the Recycle Bin."
            if total == 1
            else f"Moved {total} items to the Recycle Bin."
        )
        return OperationResult(
            success=True,
            message=summary,
            source=trashed[0] if total == 1 else None,
            succeeded_items=trashed,
        )

    if trashed:
        failed_names = ", ".join(p.name for p, _ in failed)
        return OperationResult(
            success=False,
            message=(
                f"Moved {len(trashed)} of {total} items to the Recycle Bin; "
                f"failed for {len(failed)} item(s): {failed_names}."
            ),
            error_code="partial_failure",
            succeeded_items=trashed,
            failed_items=failed,
        )

    if total == 1:
        return OperationResult(
            success=False,
            message=f"Failed to move '{failed[0][0].name}' to the Recycle Bin: {failed[0][1]}",
            source=failed[0][0],
            error_code=last_error_code or "trash_failed",
            failed_items=failed,
        )

    return OperationResult(
        success=False,
        message=f"Failed to move {total} items to the Recycle Bin.",
        error_code=last_error_code or "trash_failed",
        failed_items=failed,
    )
