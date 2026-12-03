"""Safe, bounded-memory drive overview and folder storage analysis services."""

from __future__ import annotations

import heapq
import os
import sqlite3
import stat
import sys
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from omnifile.core.locations import discover_drives
from omnifile.core.models import (
    DriveInfo,
    DriveStorageSummary,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageCategoryStat,
    StorageProgress,
)

DEFAULT_WORK_CHUNK_SIZE: int = 512
MAX_ERROR_LOG_ENTRIES: int = 50
MAX_TOP_N: int = 1000
_DIRECT_CHILDREN_MIN_CAP: int = 100

_KIND_ENTER: int = 0
_KIND_EXIT: int = 1

_CATEGORY_ORDER: tuple[str, ...] = (
    "Images",
    "Videos",
    "Audio",
    "Documents",
    "Archives",
    "Code & Config",
    "Applications & System",
    "Databases",
    "Other / Unknown",
)

_EXT_CATEGORIES: dict[str, str] = {
    # Images
    ".png": "Images",
    ".jpg": "Images",
    ".jpeg": "Images",
    ".bmp": "Images",
    ".gif": "Images",
    ".webp": "Images",
    ".svg": "Images",
    ".ico": "Images",
    ".tif": "Images",
    ".tiff": "Images",
    ".heic": "Images",
    ".raw": "Images",
    # Videos
    ".mp4": "Videos",
    ".mkv": "Videos",
    ".avi": "Videos",
    ".mov": "Videos",
    ".webm": "Videos",
    ".wmv": "Videos",
    ".flv": "Videos",
    ".m4v": "Videos",
    # Audio
    ".mp3": "Audio",
    ".wav": "Audio",
    ".flac": "Audio",
    ".aac": "Audio",
    ".ogg": "Audio",
    ".m4a": "Audio",
    ".wma": "Audio",
    ".opus": "Audio",
    # Documents
    ".txt": "Documents",
    ".md": "Documents",
    ".rtf": "Documents",
    ".pdf": "Documents",
    ".doc": "Documents",
    ".docx": "Documents",
    ".xls": "Documents",
    ".xlsx": "Documents",
    ".csv": "Documents",
    ".ppt": "Documents",
    ".pptx": "Documents",
    ".odt": "Documents",
    ".ods": "Documents",
    ".odp": "Documents",
    ".epub": "Documents",
    ".log": "Documents",
    # Archives
    ".zip": "Archives",
    ".rar": "Archives",
    ".7z": "Archives",
    ".tar": "Archives",
    ".gz": "Archives",
    ".bz2": "Archives",
    ".xz": "Archives",
    ".iso": "Archives",
    ".cab": "Archives",
    # Code & Config
    ".py": "Code & Config",
    ".pyw": "Code & Config",
    ".js": "Code & Config",
    ".ts": "Code & Config",
    ".tsx": "Code & Config",
    ".jsx": "Code & Config",
    ".html": "Code & Config",
    ".htm": "Code & Config",
    ".css": "Code & Config",
    ".scss": "Code & Config",
    ".json": "Code & Config",
    ".xml": "Code & Config",
    ".yaml": "Code & Config",
    ".yml": "Code & Config",
    ".toml": "Code & Config",
    ".ini": "Code & Config",
    ".cfg": "Code & Config",
    ".conf": "Code & Config",
    ".ps1": "Code & Config",
    ".bat": "Code & Config",
    ".cmd": "Code & Config",
    ".sh": "Code & Config",
    ".c": "Code & Config",
    ".cpp": "Code & Config",
    ".h": "Code & Config",
    ".rs": "Code & Config",
    ".go": "Code & Config",
    ".java": "Code & Config",
    # Applications & System
    ".exe": "Applications & System",
    ".msi": "Applications & System",
    ".msix": "Applications & System",
    ".dll": "Applications & System",
    ".sys": "Applications & System",
    ".drv": "Applications & System",
    ".lnk": "Applications & System",
    ".appx": "Applications & System",
    # Databases
    ".db": "Databases",
    ".sqlite": "Databases",
    ".sqlite3": "Databases",
    ".mdb": "Databases",
    ".accdb": "Databases",
    ".sql": "Databases",
    ".parquet": "Databases",
}


class _SpillStorageError(RuntimeError):
    """Raised when overflow queue storage or containment isolation fails."""


def classify_storage_category(extension: str) -> str:
    """Classify a file extension into a storage category without disk reads."""
    cleaned = extension.strip().lower()
    if not cleaned:
        return "Other / Unknown"
    if not cleaned.startswith("."):
        cleaned = f".{cleaned}"
    return _EXT_CATEGORIES.get(cleaned, "Other / Unknown")


def get_drive_storage_summaries(
    *,
    drives_provider: Callable[[], list[DriveInfo]] = discover_drives,
) -> list[DriveStorageSummary]:
    """Build safe non-recursive capacity summaries from discovered logical drives."""
    summaries: list[DriveStorageSummary] = []
    for drive in drives_provider():
        if (
            not drive.is_accessible
            or drive.total_bytes is None
            or drive.free_bytes is None
        ):
            summaries.append(
                DriveStorageSummary(
                    letter=drive.letter,
                    path=drive.path,
                    label=drive.label,
                    drive_type=drive.drive_type,
                    total_bytes=None,
                    used_bytes=None,
                    free_bytes=None,
                    usage_percent=None,
                    is_accessible=False,
                    error=drive.error or "Drive is unavailable.",
                )
            )
            continue

        total = max(0, int(drive.total_bytes))
        free = max(0, min(int(drive.free_bytes), total)) if total > 0 else max(0, int(drive.free_bytes))
        used = max(0, total - free)
        usage_pct = round((used / total) * 100.0, 2) if total > 0 else 0.0
        summaries.append(
            DriveStorageSummary(
                letter=drive.letter,
                path=drive.path,
                label=drive.label,
                drive_type=drive.drive_type,
                total_bytes=total,
                used_bytes=used,
                free_bytes=free,
                usage_percent=usage_pct,
                is_accessible=True,
                error=None,
            )
        )
    return summaries


def _strip_extended_prefix(path_str: str) -> str:
    if path_str.startswith("\\\\?\\UNC\\"):
        return "\\\\" + path_str[8:]
    if path_str.startswith("\\\\?\\"):
        return path_str[4:]
    return path_str


def _to_os_probe_path(path: Path) -> str:
    """Apply Win32 extended-length prefix for long paths while leaving normal paths intact."""
    raw = str(path)
    if sys.platform != "win32" or raw.startswith("\\\\?\\"):
        return raw
    abs_str = os.path.abspath(raw)
    if len(abs_str) < 248:
        return raw
    if abs_str.startswith("\\\\"):
        return "\\\\?\\UNC\\" + abs_str.lstrip("\\")
    if len(abs_str) >= 2 and abs_str[1] == ":":
        return "\\\\?\\" + abs_str
    return raw


def _norm_win_path(path: Path | str) -> str:
    clean = _strip_extended_prefix(str(path))
    return os.path.normcase(os.path.abspath(clean))


def _norm_real_path(path: Path | str) -> str:
    clean = _strip_extended_prefix(str(path))
    resolved = os.path.realpath(clean)
    return os.path.normcase(os.path.abspath(_strip_extended_prefix(resolved)))


def _is_same_or_within(candidate_norm: str, base_norm: str) -> bool:
    """Check whether `candidate_norm` equals or sits inside `base_norm` by path components."""
    try:
        return os.path.commonpath([candidate_norm, base_norm]) == base_norm
    except ValueError:
        return False


def _is_junction_path(probe_path: str) -> bool:
    fn = getattr(os.path, "isjunction", None)
    if not callable(fn):
        return False
    try:
        return bool(fn(probe_path))
    except OSError:
        return False


def _is_reparse_stat(st: os.stat_result) -> bool:
    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    if not reparse_flag:
        return False
    return bool(getattr(st, "st_file_attributes", 0) & reparse_flag)


def _is_hidden_entry(name: str, st: os.stat_result) -> bool:
    hidden_flag = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0)
    if hidden_flag and (getattr(st, "st_file_attributes", 0) & hidden_flag):
        return True
    return name.startswith(".")


def _dir_identity(st: os.stat_result) -> tuple[int, int] | None:
    ino = getattr(st, "st_ino", 0)
    dev = getattr(st, "st_dev", 0)
    if ino:
        return (int(dev), int(ino))
    return None


def _validate_directory_target(
    path: Path,
    *,
    expected_id: tuple[int, int] | None = None,
) -> tuple[os.stat_result | None, str | None, str | None]:
    """Validate that `path` is a real, non-reparse directory matching `expected_id`."""
    probe_str = _to_os_probe_path(path)
    try:
        lst = os.lstat(probe_str)
    except FileNotFoundError:
        return None, "Folder does not exist.", "not_found"
    except PermissionError:
        return None, f"Permission denied: {path}", "permission_denied"
    except OSError as exc:
        return None, str(exc) or f"Cannot access folder: {path}", "io_error"

    if stat.S_ISLNK(lst.st_mode):
        return None, "Symbolic-link directories cannot be scanned.", "symlink"
    if _is_junction_path(probe_str):
        return None, "Windows directory junctions cannot be scanned.", "junction"
    if _is_reparse_stat(lst):
        return None, "Directory reparse points cannot be scanned.", "reparse_point"
    if not stat.S_ISDIR(lst.st_mode):
        return None, "Selected target is not a folder.", "not_directory"

    if expected_id is not None:
        actual_id = _dir_identity(lst)
        if actual_id is not None and actual_id != expected_id:
            return (
                None,
                f"Directory identity changed before traversal (skipped): {path}",
                "toctou_changed",
            )

    return lst, None, None


@dataclass(frozen=True, slots=True)
class _ExcludedDirIdentity:
    abs_norm: str
    real_norm: str
    dir_id: tuple[int, int] | None


@dataclass(frozen=True, slots=True)
class _WorkFrame:
    kind: int
    path: Path
    dev: int | None
    ino: int | None
    depth: int


@dataclass(slots=True)
class _FolderAccumulator:
    path: Path
    depth: int
    dir_id: tuple[int, int] | None
    own_bytes: int = 0
    own_files: int = 0
    child_bytes: int = 0
    child_files: int = 0
    direct_subdirs: int = 0
    descendant_subdirs: int = 0


def _resolve_isolated_queue_identity(
    temp_dir_path: Path,
    root_abs_norm: str,
    root_real_norm: str,
) -> _ExcludedDirIdentity:
    """Verify temporary queue directory identity and canonical containment state (fail-closed)."""
    probe_str = _to_os_probe_path(temp_dir_path)
    try:
        lst = os.lstat(probe_str)
        if (
            stat.S_ISLNK(lst.st_mode)
            or _is_junction_path(probe_str)
            or _is_reparse_stat(lst)
            or not stat.S_ISDIR(lst.st_mode)
        ):
            raise _SpillStorageError(
                "Temporary queue directory failed non-reparse directory validation."
            )
        abs_norm = _norm_win_path(temp_dir_path)
        real_norm = _norm_real_path(temp_dir_path)
        # Validate commonpath computation does not fail unexpectedly.
        _is_same_or_within(abs_norm, root_abs_norm)
        _is_same_or_within(real_norm, root_real_norm)
    except _SpillStorageError:
        raise
    except (OSError, ValueError) as exc:
        raise _SpillStorageError(
            f"Temporary queue containment could not be verified safely: {exc}"
        ) from exc

    return _ExcludedDirIdentity(
        abs_norm=abs_norm,
        real_norm=real_norm,
        dir_id=_dir_identity(lst),
    )


class _HybridWorkStack:
    """Bounded in-memory LIFO DFS work stack with lazy SQLite overflow spill in %TEMP%."""

    def __init__(
        self,
        *,
        root_abs_norm: str,
        root_real_norm: str,
        chunk_size: int = DEFAULT_WORK_CHUNK_SIZE,
        temp_dir_parent: Path | str | None = None,
        excluded_dir_override: Path | None = None,
    ) -> None:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be a positive integer.")
        self._chunk_size = chunk_size
        self._max_in_memory = 2 * chunk_size
        self._root_abs_norm = root_abs_norm
        self._root_real_norm = root_real_norm
        self._temp_dir_parent = (
            str(temp_dir_parent) if temp_dir_parent is not None else None
        )
        self._top_cache: list[_WorkFrame] = []
        self._temp_dir: tempfile.TemporaryDirectory[str] | None = None
        self._conn: sqlite3.Connection | None = None
        self._next_seq: int = 1
        self._spilled_count: int = 0
        self._excluded: list[_ExcludedDirIdentity] = []
        self.spill_events: int = 0
        self.reload_events: int = 0

        if excluded_dir_override is not None:
            self._excluded.append(
                _resolve_isolated_queue_identity(
                    excluded_dir_override,
                    root_abs_norm,
                    root_real_norm,
                )
            )

    @property
    def in_memory_count(self) -> int:
        return len(self._top_cache)

    @property
    def max_in_memory_limit(self) -> int:
        return self._max_in_memory

    @property
    def spilled_count(self) -> int:
        return self._spilled_count

    def temp_dir_path(self) -> Path | None:
        return Path(self._temp_dir.name) if self._temp_dir is not None else None

    def is_excluded_dir(
        self,
        candidate_path: Path,
        candidate_id: tuple[int, int] | None = None,
    ) -> bool:
        """Return True when `candidate_path` falls inside an excluded internal queue dir."""
        if not self._excluded:
            return False

        cand_abs = _norm_win_path(candidate_path)
        cand_real: str | None = None
        for excl in self._excluded:
            if (
                candidate_id is not None
                and excl.dir_id is not None
                and candidate_id == excl.dir_id
            ):
                return True
            if _is_same_or_within(cand_abs, excl.abs_norm):
                return True
            if cand_real is None:
                try:
                    cand_real = _norm_real_path(candidate_path)
                except OSError:
                    cand_real = cand_abs
            if _is_same_or_within(cand_real, excl.real_norm):
                return True
        return False

    def _ensure_spill_db(self) -> sqlite3.Connection:
        if self._conn is not None:
            return self._conn

        try:
            temp_dir = tempfile.TemporaryDirectory(
                prefix="omnifile_scan_",
                dir=self._temp_dir_parent,
            )
        except OSError as exc:
            raise _SpillStorageError(
                f"Could not create temporary queue directory: {exc}"
            ) from exc

        self._temp_dir = temp_dir
        temp_path = Path(temp_dir.name)
        identity = _resolve_isolated_queue_identity(
            temp_path,
            self._root_abs_norm,
            self._root_real_norm,
        )
        self._excluded.append(identity)

        db_path = temp_path / "queue.db"
        conn: sqlite3.Connection | None = None
        try:
            conn = sqlite3.connect(db_path, timeout=10.0)
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA temp_store=MEMORY")
            conn.execute(
                """
                CREATE TABLE queue_frames (
                    seq INTEGER PRIMARY KEY,
                    kind INTEGER NOT NULL,
                    path TEXT NOT NULL,
                    dev INTEGER,
                    ino INTEGER,
                    depth INTEGER NOT NULL
                )
                """
            )
            conn.commit()
        except (sqlite3.Error, OSError) as exc:
            if conn is not None:
                try:
                    conn.close()
                except sqlite3.Error:
                    pass
            raise _SpillStorageError(
                f"Could not initialize temporary queue database: {exc}"
            ) from exc

        self._conn = conn
        return conn

    def push(self, frame: _WorkFrame) -> None:
        """Push a frame onto the LIFO work stack, spilling the oldest chunk if full."""
        if len(self._top_cache) >= self._max_in_memory:
            self._spill_bottom_chunk()
        self._top_cache.append(frame)

    def pop(self) -> _WorkFrame | None:
        """Pop the newest frame from the LIFO work stack, reloading a chunk if needed."""
        if not self._top_cache:
            if self._spilled_count <= 0:
                return None
            self._reload_top_chunk()
        return self._top_cache.pop() if self._top_cache else None

    def _spill_bottom_chunk(self) -> None:
        conn = self._ensure_spill_db()
        chunk = self._top_cache[: self._chunk_size]
        rows: list[tuple[int, int, str, int | None, int | None, int]] = []
        seq = self._next_seq
        for frame in chunk:
            rows.append((seq, frame.kind, str(frame.path), frame.dev, frame.ino, frame.depth))
            seq += 1

        try:
            with conn:
                conn.executemany(
                    """
                    INSERT INTO queue_frames (seq, kind, path, dev, ino, depth)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    rows,
                )
        except (sqlite3.Error, OSError) as exc:
            raise _SpillStorageError(f"Failed spilling work queue to disk: {exc}") from exc

        del self._top_cache[: self._chunk_size]
        self._next_seq = seq
        self._spilled_count += len(chunk)
        self.spill_events += 1

    def _reload_top_chunk(self) -> None:
        if self._conn is None:
            raise _SpillStorageError("Temporary queue connection missing during reload.")

        try:
            with self._conn:
                rows = self._conn.execute(
                    """
                    SELECT seq, kind, path, dev, ino, depth
                    FROM queue_frames
                    ORDER BY seq DESC
                    LIMIT ?
                    """,
                    (self._chunk_size,),
                ).fetchall()
                if not rows:
                    self._spilled_count = 0
                    return
                min_seq = rows[-1][0]
                max_seq = rows[0][0]
                self._conn.execute(
                    "DELETE FROM queue_frames WHERE seq BETWEEN ? AND ?",
                    (min_seq, max_seq),
                )
        except (sqlite3.Error, OSError) as exc:
            raise _SpillStorageError(f"Failed reloading work queue from disk: {exc}") from exc

        # Reverse descending SQL rows so top of LIFO stays at end of _top_cache.
        loaded = [
            _WorkFrame(
                kind=int(kind),
                path=Path(path_str),
                dev=dev,
                ino=ino,
                depth=int(depth),
            )
            for _seq, kind, path_str, dev, ino, depth in reversed(rows)
        ]
        self._top_cache.extend(loaded)
        self._spilled_count = max(0, self._spilled_count - len(loaded))
        self.reload_events += 1

    def close(self) -> None:
        """Release memory, close SQLite connection, and remove temporary spill folder."""
        self._top_cache.clear()
        self._spilled_count = 0
        if self._conn is not None:
            try:
                self._conn.close()
            except sqlite3.Error:
                pass
            self._conn = None

        if self._temp_dir is not None:
            try:
                self._temp_dir.cleanup()
            except OSError:
                pass
            self._temp_dir = None


def _push_ranked_item(
    heap: list[tuple[int, int, RankedStorageItem]],
    seq: int,
    item: RankedStorageItem,
    limit: int,
) -> None:
    """Keep up to `limit` largest items in a bounded min-heap keyed by `(size_bytes, seq)`."""
    entry = (item.size_bytes, seq, item)
    if len(heap) < limit:
        heapq.heappush(heap, entry)
    elif limit > 0 and item.size_bytes > heap[0][0]:
        heapq.heapreplace(heap, entry)


def _finalize_ranked_heap(
    heap: list[tuple[int, int, RankedStorageItem]],
) -> list[RankedStorageItem]:
    items = [entry[2] for entry in heap]
    items.sort(key=lambda item: (-item.size_bytes, str(item.path).casefold()))
    return items


def _build_category_stats(
    totals: dict[str, tuple[int, int]],
    total_bytes: int,
) -> list[StorageCategoryStat]:
    stats: list[StorageCategoryStat] = []
    for category in _CATEGORY_ORDER:
        count, size_sum = totals.get(category, (0, 0))
        if count <= 0:
            continue
        pct = round((size_sum / total_bytes) * 100.0, 2) if total_bytes > 0 else 0.0
        stats.append(
            StorageCategoryStat(
                category=category,
                file_count=count,
                total_bytes=size_sum,
                share_percent=pct,
            )
        )
    stats.sort(key=lambda s: (-s.total_bytes, -s.file_count, s.category))
    return stats


def _append_capped_error(errors: list[str], message: str) -> None:
    if len(errors) < MAX_ERROR_LOG_ENTRIES:
        errors.append(message)


def analyze_folder(
    root_path: Path | str,
    *,
    request_id: int = 0,
    top_n: int = 100,
    include_hidden: bool = True,
    cancel_event: threading.Event | None = None,
    progress_cb: Callable[[StorageProgress], None] | None = None,
    progress_interval_s: float = 0.12,
    chunk_size: int = DEFAULT_WORK_CHUNK_SIZE,
    temp_dir_parent: Path | str | None = None,
    excluded_dir_override: Path | None = None,
) -> StorageAnalysisResult:
    """Safely analyze logical storage usage inside `root_path` with bounded memory and handles."""
    if top_n <= 0 or top_n > MAX_TOP_N:
        raise ValueError(f"top_n must be between 1 and {MAX_TOP_N}.")
    if progress_interval_s <= 0:
        raise ValueError("progress_interval_s must be positive.")

    raw_root = root_path if isinstance(root_path, Path) else Path(root_path)
    root = Path(_strip_extended_prefix(os.path.abspath(str(raw_root))))
    result = StorageAnalysisResult(request_id=request_id, root=root)

    if cancel_event is not None and cancel_event.is_set():
        result.cancelled = True
        result.partial = True
        return result

    root_stat, err_msg, _err_code = _validate_directory_target(root)
    if root_stat is None or err_msg is not None:
        result.root_error = err_msg or "Cannot access selected folder."
        result.partial = True
        return result

    try:
        root_abs_norm = _norm_win_path(root)
        root_real_norm = _norm_real_path(root)
    except OSError as exc:
        result.root_error = f"Cannot normalize selected folder: {exc}"
        result.partial = True
        return result

    try:
        work_stack = _HybridWorkStack(
            root_abs_norm=root_abs_norm,
            root_real_norm=root_real_norm,
            chunk_size=chunk_size,
            temp_dir_parent=temp_dir_parent,
            excluded_dir_override=excluded_dir_override,
        )
    except _SpillStorageError as exc:
        result.root_error = str(exc)
        result.partial = True
        return result

    root_id = _dir_identity(root_stat)
    if work_stack.is_excluded_dir(root, root_id):
        work_stack.close()
        return result

    parent_stack: list[_FolderAccumulator] = []
    active_dir_ids: set[tuple[int, int]] = set()
    largest_files_heap: list[tuple[int, int, RankedStorageItem]] = []
    largest_folders_heap: list[tuple[int, int, RankedStorageItem]] = []
    direct_children_heap: list[tuple[int, int, RankedStorageItem]] = []
    direct_children_cap = max(top_n, _DIRECT_CHILDREN_MIN_CAP)
    category_totals: dict[str, tuple[int, int]] = {}

    total_files_scanned = 0
    total_folders_scanned = 0
    total_bytes_scanned = 0
    heap_seq = 0
    last_progress_time = time.monotonic()

    def _emit_progress(current_dir: Path, *, force: bool = False) -> None:
        nonlocal last_progress_time
        if progress_cb is None:
            return
        if cancel_event is not None and cancel_event.is_set():
            return
        now = time.monotonic()
        if not force and (now - last_progress_time) < progress_interval_s:
            return
        last_progress_time = now
        progress_cb(
            StorageProgress(
                request_id=request_id,
                current_dir=str(current_dir),
                files_scanned=total_files_scanned,
                folders_scanned=total_folders_scanned,
                total_bytes=total_bytes_scanned,
                skipped_items=result.skipped_dirs + result.skipped_files,
            )
        )

    def _finalize_accumulator(acc: _FolderAccumulator) -> tuple[int, int, int]:
        if acc.dir_id is not None:
            active_dir_ids.discard(acc.dir_id)
        subtree_bytes = acc.own_bytes + acc.child_bytes
        subtree_files = acc.own_files + acc.child_files
        subtree_subdirs = acc.direct_subdirs + acc.descendant_subdirs

        nonlocal heap_seq
        if acc.depth >= 1:
            folder_item = RankedStorageItem(
                name=acc.path.name or str(acc.path),
                path=acc.path,
                is_dir=True,
                size_bytes=subtree_bytes,
                extension="",
                category="Folder",
                file_count=subtree_files,
                folder_count=subtree_subdirs,
            )
            heap_seq += 1
            _push_ranked_item(largest_folders_heap, heap_seq, folder_item, top_n)
            if acc.depth == 1:
                heap_seq += 1
                _push_ranked_item(direct_children_heap, heap_seq, folder_item, direct_children_cap)

        if parent_stack:
            parent_acc = parent_stack[-1]
            parent_acc.child_bytes += subtree_bytes
            parent_acc.child_files += subtree_files
            parent_acc.direct_subdirs += 1
            parent_acc.descendant_subdirs += subtree_subdirs

        return subtree_bytes, subtree_files, subtree_subdirs

    try:
        work_stack.push(
            _WorkFrame(
                kind=_KIND_ENTER,
                path=root,
                dev=root_id[0] if root_id is not None else None,
                ino=root_id[1] if root_id is not None else None,
                depth=0,
            )
        )

        while (frame := work_stack.pop()) is not None:
            if cancel_event is not None and cancel_event.is_set():
                result.cancelled = True
                result.partial = True
                break

            if frame.kind == _KIND_EXIT:
                if parent_stack:
                    acc = parent_stack.pop()
                    _finalize_accumulator(acc)
                continue

            dir_path = frame.path
            expected_id = (
                (frame.dev, frame.ino)
                if frame.dev is not None and frame.ino is not None
                else None
            )

            if work_stack.is_excluded_dir(dir_path, expected_id):
                continue

            if expected_id is not None and expected_id in active_dir_ids:
                result.skipped_dirs += 1
                result.partial = True
                _append_capped_error(
                    result.errors,
                    f"Cycle detected via filesystem identity (skipped): {dir_path}",
                )
                continue

            dir_stat, val_err, _val_code = _validate_directory_target(
                dir_path, expected_id=expected_id
            )
            if dir_stat is None or val_err is not None:
                if frame.depth == 0:
                    result.root_error = val_err
                    result.partial = True
                    break
                result.skipped_dirs += 1
                result.partial = True
                _append_capped_error(result.errors, val_err or f"Skipped: {dir_path}")
                continue

            actual_id = _dir_identity(dir_stat)
            if actual_id is not None and actual_id in active_dir_ids:
                result.skipped_dirs += 1
                result.partial = True
                _append_capped_error(
                    result.errors,
                    f"Cycle detected via filesystem identity (skipped): {dir_path}",
                )
                continue

            probe_dir = _to_os_probe_path(dir_path)
            try:
                scanner_ctx = os.scandir(probe_dir)
            except PermissionError:
                msg = f"Permission denied: {dir_path}"
                if frame.depth == 0:
                    result.root_error = msg
                    result.partial = True
                    break
                result.skipped_dirs += 1
                result.partial = True
                _append_capped_error(result.errors, msg)
                continue
            except OSError as exc:
                msg = f"Cannot read folder '{dir_path}': {exc}"
                if frame.depth == 0:
                    result.root_error = msg
                    result.partial = True
                    break
                result.skipped_dirs += 1
                result.partial = True
                _append_capped_error(result.errors, msg)
                # Detect mid-scan root disappearance/drive disconnection promptly.
                _, root_check_err, _ = _validate_directory_target(root)
                if root_check_err is not None:
                    result.root_error = f"Root folder became unavailable during scan: {root_check_err}"
                    break
                continue

            if frame.depth >= 1:
                total_folders_scanned += 1

            acc = _FolderAccumulator(path=dir_path, depth=frame.depth, dir_id=actual_id)
            work_stack.push(
                _WorkFrame(
                    kind=_KIND_EXIT,
                    path=dir_path,
                    dev=actual_id[0] if actual_id is not None else None,
                    ino=actual_id[1] if actual_id is not None else None,
                    depth=frame.depth,
                )
            )
            parent_stack.append(acc)
            if actual_id is not None:
                active_dir_ids.add(actual_id)

            try:
                with scanner_ctx as scanner:
                    for item in scanner:
                        if cancel_event is not None and cancel_event.is_set():
                            result.cancelled = True
                            result.partial = True
                            break

                        item_name = item.name
                        entry_path = dir_path / item_name
                        entry_probe = _to_os_probe_path(entry_path)

                        try:
                            item_stat = item.stat(follow_symlinks=False)
                        except (PermissionError, OSError) as exc:
                            result.skipped_files += 1
                            result.partial = True
                            _append_capped_error(
                                result.errors,
                                f"Cannot inspect '{entry_path}': {exc}",
                            )
                            continue

                        if not include_hidden and _is_hidden_entry(item_name, item_stat):
                            continue

                        try:
                            is_symlink = item.is_symlink() or stat.S_ISLNK(item_stat.st_mode)
                        except OSError:
                            is_symlink = stat.S_ISLNK(item_stat.st_mode)

                        is_dir = stat.S_ISDIR(item_stat.st_mode)
                        if is_dir:
                            try:
                                item_junction = bool(
                                    callable(getattr(item, "is_junction", None))
                                    and item.is_junction()
                                )
                            except OSError:
                                item_junction = False

                            if (
                                is_symlink
                                or item_junction
                                or _is_junction_path(entry_probe)
                                or _is_reparse_stat(item_stat)
                            ):
                                continue

                            child_id = _dir_identity(item_stat)
                            if child_id is None:
                                try:
                                    child_lst = os.lstat(entry_probe)
                                    if (
                                        stat.S_ISLNK(child_lst.st_mode)
                                        or _is_junction_path(entry_probe)
                                        or _is_reparse_stat(child_lst)
                                        or not stat.S_ISDIR(child_lst.st_mode)
                                    ):
                                        continue
                                    child_id = _dir_identity(child_lst)
                                except (PermissionError, OSError):
                                    child_id = None
                            if work_stack.is_excluded_dir(entry_path, child_id):
                                continue

                            work_stack.push(
                                _WorkFrame(
                                    kind=_KIND_ENTER,
                                    path=entry_path,
                                    dev=child_id[0] if child_id is not None else None,
                                    ino=child_id[1] if child_id is not None else None,
                                    depth=frame.depth + 1,
                                )
                            )
                            continue

                        if is_symlink or not stat.S_ISREG(item_stat.st_mode):
                            continue

                        if cancel_event is not None and cancel_event.is_set():
                            result.cancelled = True
                            result.partial = True
                            break

                        file_size = max(0, int(item_stat.st_size))
                        ext = entry_path.suffix.lower()
                        category = classify_storage_category(ext)

                        acc.own_bytes += file_size
                        acc.own_files += 1
                        total_files_scanned += 1
                        total_bytes_scanned += file_size

                        prev_count, prev_bytes = category_totals.get(category, (0, 0))
                        category_totals[category] = (prev_count + 1, prev_bytes + file_size)

                        heap_seq += 1
                        file_item = RankedStorageItem(
                            name=item_name,
                            path=entry_path,
                            is_dir=False,
                            size_bytes=file_size,
                            extension=ext,
                            category=category,
                            file_count=1,
                            folder_count=0,
                        )
                        _push_ranked_item(largest_files_heap, heap_seq, file_item, top_n)
                        _emit_progress(dir_path)
            except (PermissionError, OSError) as exc:
                result.skipped_dirs += 1
                result.partial = True
                _append_capped_error(
                    result.errors,
                    f"Interrupted reading '{dir_path}': {exc}",
                )

            if result.cancelled or result.root_error is not None:
                break

            _emit_progress(dir_path)
    except _SpillStorageError as exc:
        result.partial = True
        result.root_error = str(exc)
        _append_capped_error(result.errors, str(exc))
    finally:
        # Unwind any still-open accumulators so totals match scanned bytes/files cleanly.
        while parent_stack:
            acc = parent_stack.pop()
            subtree_bytes, subtree_files, subtree_subdirs = _finalize_accumulator(acc)
            if not parent_stack:
                result.total_bytes = subtree_bytes
                result.total_files = subtree_files
                result.total_folders = subtree_subdirs

        if result.total_bytes == 0 and total_bytes_scanned > 0:
            result.total_bytes = total_bytes_scanned
        if result.total_files == 0 and total_files_scanned > 0:
            result.total_files = total_files_scanned
        if result.total_folders == 0 and total_folders_scanned > 0:
            result.total_folders = total_folders_scanned

        work_stack.close()

    if result.skipped_dirs > 0 or result.skipped_files > 0 or result.root_error is not None:
        result.partial = True

    result.largest_files = _finalize_ranked_heap(largest_files_heap)
    result.largest_folders = _finalize_ranked_heap(largest_folders_heap)
    result.direct_children = _finalize_ranked_heap(direct_children_heap)
    result.categories = _build_category_stats(category_totals, result.total_bytes)
    _emit_progress(root, force=True)
    return result
