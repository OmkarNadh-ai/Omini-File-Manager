"""Stage 7 Step 1 unit and safety stress tests for core.storage_analysis."""

from __future__ import annotations

import os
import sqlite3
import stat
import threading
import types
from contextlib import AbstractContextManager
from pathlib import Path

import pytest

from omnifile.core.models import DriveInfo, StorageProgress
from omnifile.core.storage_analysis import (
    MAX_TOP_N,
    _HybridWorkStack,
    _WorkFrame,
    analyze_folder,
    classify_storage_category,
    get_drive_storage_summaries,
)


def test_drive_storage_summaries_calculations_and_unavailable_drives() -> None:
    sample_drives = [
        DriveInfo(
            letter="C:",
            path=Path("C:\\"),
            label="System",
            drive_type="fixed",
            total_bytes=1000,
            free_bytes=250,
            is_accessible=True,
        ),
        DriveInfo(
            letter="D:",
            path=Path("D:\\"),
            label="EmptyDisk",
            drive_type="fixed",
            total_bytes=0,
            free_bytes=0,
            is_accessible=True,
        ),
        DriveInfo(
            letter="Z:",
            path=Path("Z:\\"),
            label="",
            drive_type="network",
            total_bytes=None,
            free_bytes=None,
            is_accessible=False,
            error="Network path offline",
        ),
    ]

    summaries = get_drive_storage_summaries(drives_provider=lambda: sample_drives)
    assert len(summaries) == 3

    assert summaries[0].used_bytes == 750
    assert summaries[0].usage_percent == 75.0
    assert summaries[0].is_accessible is True

    assert summaries[1].used_bytes == 0
    assert summaries[1].usage_percent == 0.0

    assert summaries[2].is_accessible is False
    assert summaries[2].used_bytes is None
    assert summaries[2].usage_percent is None
    assert summaries[2].error == "Network path offline"


def test_classify_storage_category_covers_known_unknown_and_extensionless() -> None:
    assert classify_storage_category(".PNG") == "Images"
    assert classify_storage_category("mp4") == "Videos"
    assert classify_storage_category(".flac") == "Audio"
    assert classify_storage_category(".pdf") == "Documents"
    assert classify_storage_category(".zip") == "Archives"
    assert classify_storage_category(".py") == "Code & Config"
    assert classify_storage_category(".exe") == "Applications & System"
    assert classify_storage_category(".sqlite3") == "Databases"
    assert classify_storage_category(".xyz_unknown") == "Other / Unknown"
    assert classify_storage_category("") == "Other / Unknown"


def test_analyze_folder_argument_and_root_validation(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    valid_dir = tmp_path / "NormalDir"
    valid_dir.mkdir()
    missing_dir = tmp_path / "DoesNotExist"
    regular_file = tmp_path / "file.txt"
    regular_file.write_text("hello", encoding="utf-8")

    with pytest.raises(ValueError):
        analyze_folder(valid_dir, top_n=0)
    with pytest.raises(ValueError):
        analyze_folder(valid_dir, top_n=MAX_TOP_N + 1)
    with pytest.raises(ValueError):
        analyze_folder(valid_dir, progress_interval_s=0)

    assert analyze_folder(valid_dir).root_error is None
    assert analyze_folder(missing_dir).root_error is not None
    assert analyze_folder(regular_file).root_error is not None

    # Symbolic link, junction, reparse point, permission denied, and FIFO root rejections.
    orig_lstat = os.lstat
    orig_isjunction = os.path.isjunction

    symlink_root = tmp_path / "SymlinkRoot"
    junction_root = tmp_path / "JunctionRoot"
    reparse_root = tmp_path / "ReparseRoot"
    denied_root = tmp_path / "DeniedRoot"
    fifo_root = tmp_path / "FifoRoot"
    for p in (symlink_root, junction_root, reparse_root, denied_root, fifo_root):
        p.mkdir()

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)

    def _fake_lstat(path: object, *args: object, **kwargs: object) -> object:
        s = str(path)
        if s.endswith("SymlinkRoot"):
            return types.SimpleNamespace(
                st_mode=stat.S_IFLNK | 0o777,
                st_size=0,
                st_dev=1,
                st_ino=101,
                st_file_attributes=0,
            )
        if s.endswith("ReparseRoot"):
            return types.SimpleNamespace(
                st_mode=stat.S_IFDIR | 0o755,
                st_size=0,
                st_dev=1,
                st_ino=102,
                st_file_attributes=reparse_flag,
            )
        if s.endswith("DeniedRoot"):
            raise PermissionError("Access is denied")
        if s.endswith("FifoRoot"):
            return types.SimpleNamespace(
                st_mode=stat.S_IFIFO | 0o600,
                st_size=0,
                st_dev=1,
                st_ino=103,
                st_file_attributes=0,
            )
        return orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    def _fake_isjunction(path: object) -> bool:
        if str(path).endswith("JunctionRoot"):
            return True
        return orig_isjunction(path)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "lstat", _fake_lstat)
    monkeypatch.setattr(os.path, "isjunction", _fake_isjunction)

    for bad_root in (symlink_root, junction_root, reparse_root, denied_root, fifo_root):
        res = analyze_folder(bad_root)
        assert res.root_error is not None
        assert res.partial is True
        assert res.total_files == 0


def test_real_windows_junction_rejected_as_root_and_subdir(tmp_path: Path) -> None:
    _winapi = pytest.importorskip("_winapi")
    create_junction = getattr(_winapi, "CreateJunction", None)
    if create_junction is None:
        pytest.skip("_winapi.CreateJunction unavailable")

    outside = tmp_path / "OutsideSecret"
    outside.mkdir()
    (outside / "secret.bin").write_bytes(b"X" * 4096)

    root = tmp_path / "ScanRoot"
    root.mkdir()
    (root / "local.txt").write_bytes(b"A" * 100)
    junction_sub = root / "LinkedOutside"
    try:
        create_junction(str(outside), str(junction_sub))
    except (PermissionError, OSError) as exc:
        pytest.skip(f"Real NTFS junction creation restricted in test environment: {exc}")

    # Junction as root must be rejected cleanly.
    root_res = analyze_folder(junction_sub)
    assert root_res.root_error is not None

    # Junction inside root must be skipped without entering `OutsideSecret`.
    scan_res = analyze_folder(root)
    assert scan_res.root_error is None
    assert scan_res.total_files == 1
    assert scan_res.total_bytes == 100
    assert scan_res.total_folders == 0


def test_mocked_windows_junction_and_reparse_subdir_skipped(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "ReparseContainerRoot"
    junc_dir = root / "JunctionSub"
    reparse_dir = root / "ReparseSub"
    normal_dir = root / "NormalSub"
    for d in (junc_dir, reparse_dir, normal_dir):
        d.mkdir(parents=True)
    (junc_dir / "ignored_junc.bin").write_bytes(b"X" * 900)
    (reparse_dir / "ignored_reparse.bin").write_bytes(b"Y" * 800)
    (normal_dir / "kept.txt").write_bytes(b"Z" * 120)

    reparse_flag = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    orig_isjunction = os.path.isjunction
    orig_lstat = os.lstat

    def _fake_isjunction(path: object) -> bool:
        if os.path.normcase(str(path)).endswith("junctionsub"):
            return True
        return orig_isjunction(path)  # type: ignore[arg-type]

    def _fake_lstat(path: object, *args: object, **kwargs: object) -> object:
        st = orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]
        if os.path.normcase(str(path)).endswith("reparsesub"):
            return types.SimpleNamespace(
                st_mode=st.st_mode,
                st_size=st.st_size,
                st_dev=getattr(st, "st_dev", 1),
                st_ino=getattr(st, "st_ino", 10),
                st_file_attributes=reparse_flag,
            )
        return st

    monkeypatch.setattr(os.path, "isjunction", _fake_isjunction)
    monkeypatch.setattr(os, "lstat", _fake_lstat)

    res = analyze_folder(root)
    assert res.root_error is None
    assert res.total_folders == 1
    assert res.total_files == 1
    assert res.total_bytes == 120


def test_empty_nested_aggregation_duplicates_and_categories(tmp_path: Path) -> None:
    empty_root = tmp_path / "EmptyRoot"
    empty_root.mkdir()
    empty_res = analyze_folder(empty_root)
    assert empty_res.root_error is None
    assert empty_res.total_files == 0
    assert empty_res.total_folders == 0
    assert empty_res.total_bytes == 0
    assert empty_res.largest_files == []
    assert empty_res.largest_folders == []
    assert empty_res.categories == []

    root = tmp_path / "Workspace"
    sub_a = root / "Alpha"
    sub_b = root / "Beta"
    nested = sub_a / "Deep"
    sub_empty = root / "EmptyChild"
    for folder in (nested, sub_b, sub_empty):
        folder.mkdir(parents=True)

    # Same filename ("report.txt") in two folders must preserve both distinct entries.
    (root / "Makefile").write_bytes(b"X" * 50)
    (sub_a / "report.txt").write_bytes(b"1" * 200)
    (nested / "big.png").write_bytes(b"2" * 1000)
    (sub_b / "report.txt").write_bytes(b"3" * 400)
    (sub_b / "blob.weirdext").write_bytes(b"4" * 150)

    res = analyze_folder(root, top_n=3)
    assert res.root_error is None
    assert res.partial is False
    assert res.total_files == 5
    assert res.total_folders == 4
    assert res.total_bytes == 1800

    # Top-3 largest files
    assert [f.name for f in res.largest_files] == ["big.png", "report.txt", "report.txt"]
    assert [f.size_bytes for f in res.largest_files] == [1000, 400, 200]
    assert len({f.path for f in res.largest_files}) == 3

    # Top-3 largest folders (`Alpha` includes nested `Deep` = 1200)
    assert [(d.name, d.size_bytes, d.file_count, d.folder_count) for d in res.largest_folders] == [
        ("Alpha", 1200, 2, 1),
        ("Deep", 1000, 1, 0),
        ("Beta", 550, 2, 0),
    ]
    assert [d.name for d in res.direct_children] == ["Alpha", "Beta", "EmptyChild"]

    cat_map = {c.category: c for c in res.categories}
    assert cat_map["Images"].total_bytes == 1000
    assert cat_map["Documents"].total_bytes == 600
    assert cat_map["Other / Unknown"].total_bytes == 200
    assert cat_map["Other / Unknown"].file_count == 2


def test_permission_errors_special_files_broken_links_and_siblings(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "MixedRoot"
    good_dir = root / "Accessible"
    bad_dir = root / "Restricted"
    good_dir.mkdir(parents=True)
    bad_dir.mkdir()
    (good_dir / "keep.py").write_bytes(b"P" * 300)
    (good_dir / "special.fifo").write_bytes(b"ignored-special")
    (good_dir / "link.txt").write_bytes(b"ignored-symlink")

    orig_scandir = os.scandir

    class _FakeDirEntry:
        def __init__(self, real_entry: os.DirEntry[str]) -> None:
            self._real = real_entry
            self.name = real_entry.name
            self.path = real_entry.path

        def is_symlink(self) -> bool:
            if self.name == "link.txt":
                return True
            return self._real.is_symlink()

        def is_junction(self) -> bool:
            return False

        def stat(self, *, follow_symlinks: bool = True) -> object:
            st = self._real.stat(follow_symlinks=follow_symlinks)
            if self.name == "special.fifo":
                return types.SimpleNamespace(
                    st_mode=stat.S_IFIFO | 0o600,
                    st_size=999999,
                    st_dev=1,
                    st_ino=555,
                    st_file_attributes=0,
                )
            return st

    class _WrappingScanner:
        def __init__(self, target: str) -> None:
            self._inner = orig_scandir(target)

        def __enter__(self) -> object:
            entries = self._inner.__enter__()
            return [_FakeDirEntry(e) for e in entries]

        def __exit__(self, *args: object) -> None:
            self._inner.__exit__(*args)

    def _guarded_scandir(path: object = ".") -> object:
        if os.path.normcase(str(path)).endswith("restricted"):
            raise PermissionError("Access denied")
        if os.path.normcase(str(path)).endswith("accessible"):
            return _WrappingScanner(str(path))
        return orig_scandir(path)

    monkeypatch.setattr(os, "scandir", _guarded_scandir)

    res = analyze_folder(root)
    assert res.root_error is None
    assert res.partial is True
    assert res.skipped_dirs == 1
    assert res.total_files == 1
    assert res.total_bytes == 300
    assert any("Permission denied" in msg for msg in res.errors)


def test_toctou_identity_swap_and_cycle_detection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "ToctouRoot"
    sub = root / "SwappedDir"
    sibling = root / "SiblingSafe"
    sub.mkdir(parents=True)
    sibling.mkdir()
    (sub / "should_not_count.txt").write_bytes(b"X" * 500)
    (sibling / "safe.txt").write_bytes(b"Y" * 250)

    orig_lstat = os.lstat
    swapped_calls = 0

    def _swap_lstat(path: object, *args: object, **kwargs: object) -> object:
        nonlocal swapped_calls
        st = orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]
        if os.path.normcase(str(path)).endswith("swappeddir"):
            swapped_calls += 1
            if swapped_calls >= 2:
                # Simulate directory replacement between discovery lstat (#1) and pre-open check (#2).
                return types.SimpleNamespace(
                    st_mode=st.st_mode,
                    st_size=st.st_size,
                    st_dev=getattr(st, "st_dev", 1),
                    st_ino=(getattr(st, "st_ino", 10) or 10) + 999999,
                    st_file_attributes=getattr(st, "st_file_attributes", 0),
                )
        return st

    monkeypatch.setattr(os, "lstat", _swap_lstat)

    res = analyze_folder(root)
    assert res.root_error is None
    assert res.partial is True
    assert res.skipped_dirs == 1
    assert res.total_files == 1
    assert res.total_bytes == 250
    assert any("changed before traversal" in msg for msg in res.errors)

    # Verify cycle detection prevents descending into a child sharing root's (st_dev, st_ino).
    cycle_root = tmp_path / "CycleRoot"
    cycle_child = cycle_root / "LoopChild"
    cycle_child.mkdir(parents=True)
    (cycle_root / "ok.txt").write_bytes(b"R" * 40)
    (cycle_child / "unreachable.txt").write_bytes(b"U" * 80)

    root_st = orig_lstat(cycle_root)

    def _cycle_lstat(path: object, *args: object, **kwargs: object) -> object:
        if os.path.normcase(str(path)).endswith("loopchild"):
            return types.SimpleNamespace(
                st_mode=root_st.st_mode,
                st_size=0,
                st_dev=getattr(root_st, "st_dev", 1),
                st_ino=getattr(root_st, "st_ino", 777),
                st_file_attributes=0,
            )
        return orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "lstat", _cycle_lstat)
    cycle_res = analyze_folder(cycle_root)
    assert cycle_res.root_error is None
    assert cycle_res.partial is True
    assert cycle_res.skipped_dirs == 1
    assert cycle_res.total_bytes == 40
    assert any("Cycle detected" in msg for msg in cycle_res.errors)


def test_deep_directory_single_open_handle_and_windows_long_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # Build a nested directory tree > 80 levels AND > 320 characters total path length.
    root = tmp_path / "LongPathRoot"
    cur = root
    for depth_idx in range(60):
        cur = cur / f"nested_level_{depth_idx:03d}"
    probe_cur = Path(f"\\\\?\\{os.path.abspath(str(cur))}") if os.name == "nt" else cur
    os.makedirs(probe_cur, exist_ok=True)
    deep_file = probe_cur / "deep_payload.bin"
    deep_file.write_bytes(b"D" * 512)
    assert len(str(cur / "deep_payload.bin")) > 260

    open_handles = 0
    max_open_handles = 0
    orig_scandir = os.scandir

    class _TrackedScandir(AbstractContextManager[object]):
        def __init__(self, target: object) -> None:
            self._inner = orig_scandir(target)

        def __enter__(self) -> object:
            nonlocal open_handles, max_open_handles
            open_handles += 1
            max_open_handles = max(max_open_handles, open_handles)
            return self._inner.__enter__()

        def __exit__(self, *args: object) -> None:
            nonlocal open_handles
            open_handles -= 1
            self._inner.__exit__(*args)

    monkeypatch.setattr(os, "scandir", lambda p=".": _TrackedScandir(p))

    res = analyze_folder(root)
    assert open_handles == 0
    assert max_open_handles == 1
    assert res.root_error is None
    assert res.total_folders == 60
    assert res.total_files == 1
    assert res.total_bytes == 512
    # Clean display path without \\?\ extended prefix leak.
    assert not str(res.largest_files[0].path).startswith("\\\\?\\")


def test_hybrid_work_stack_strict_lifo_spill_and_wide_directory_stress(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # 1. Verify exact LIFO ordering across multiple SQLite spill/reload cycles.
    stack = _HybridWorkStack(
        root_abs_norm=str(tmp_path).lower(),
        root_real_norm=str(tmp_path).lower(),
        chunk_size=4,
    )
    pushed_ids = list(range(25))
    try:
        for i in pushed_ids:
            stack.push(_WorkFrame(kind=0, path=tmp_path / f"item_{i}", dev=1, ino=i + 1, depth=1))
            assert stack.in_memory_count <= stack.max_in_memory_limit
        assert stack.spill_events >= 2

        popped_names: list[str] = []
        while (item := stack.pop()) is not None:
            popped_names.append(item.path.name)
            assert stack.in_memory_count <= stack.max_in_memory_limit
        assert popped_names == [f"item_{i}" for i in reversed(pushed_ids)]
        assert stack.reload_events >= 2
        temp_dir = stack.temp_dir_path()
        assert temp_dir is not None and temp_dir.exists()
    finally:
        stack.close()
    assert temp_dir is not None and not temp_dir.exists()

    # 2. Wide directory stress test: 350 direct child directories with chunk_size=16 ->
    #    forces multiple spill/reload cycles while guaranteeing <=1 open handle & bounded RAM.
    wide_root = tmp_path / "WideRoot"
    wide_root.mkdir()
    for idx in range(350):
        sub = wide_root / f"child_{idx:03d}"
        sub.mkdir()
        (sub / "data.txt").write_bytes(b"B" * (idx + 1))

    open_handles = 0
    max_open_handles = 0
    max_in_mem_seen = 0
    orig_scandir = os.scandir
    orig_push = _HybridWorkStack.push

    class _HandleSpy(AbstractContextManager[object]):
        def __init__(self, target: object) -> None:
            self._inner = orig_scandir(target)

        def __enter__(self) -> object:
            nonlocal open_handles, max_open_handles
            open_handles += 1
            max_open_handles = max(max_open_handles, open_handles)
            return self._inner.__enter__()

        def __exit__(self, *args: object) -> None:
            nonlocal open_handles
            open_handles -= 1
            self._inner.__exit__(*args)

    def _spy_push(self: _HybridWorkStack, frame: _WorkFrame) -> None:
        nonlocal max_in_mem_seen
        orig_push(self, frame)
        max_in_mem_seen = max(max_in_mem_seen, self.in_memory_count)

    monkeypatch.setattr(os, "scandir", lambda p=".": _HandleSpy(p))
    monkeypatch.setattr(_HybridWorkStack, "push", _spy_push)

    res = analyze_folder(wide_root, top_n=10, chunk_size=16)
    expected_bytes = sum(idx + 1 for idx in range(350))
    assert max_open_handles == 1
    assert open_handles == 0
    assert max_in_mem_seen <= 32
    assert res.total_folders == 350
    assert res.total_files == 350
    assert res.total_bytes == expected_bytes
    assert len(res.largest_files) == 10
    assert res.largest_files[0].size_bytes == 350


def test_cancellation_mid_scan_and_mid_scan_drive_disconnection(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "CancelRoot"
    for i in range(60):
        d = root / f"dir_{i:02d}"
        d.mkdir(parents=True)
        (d / "f.dat").write_bytes(b"C" * 100)

    cancel_event = threading.Event()
    progress_seen: list[StorageProgress] = []

    def _on_progress(prog: StorageProgress) -> None:
        progress_seen.append(prog)
        if prog.files_scanned >= 5:
            cancel_event.set()

    cancelled_res = analyze_folder(
        root,
        chunk_size=4,
        cancel_event=cancel_event,
        progress_cb=_on_progress,
        progress_interval_s=0.0001,
    )
    assert cancelled_res.cancelled is True
    assert cancelled_res.partial is True
    assert cancelled_res.total_files < 60

    # Simulate drive disconnection mid-scan on sibling error making root disappear.
    orig_scandir = os.scandir
    orig_lstat = os.lstat
    disconnected = False

    def _disconnect_scandir(path: object = ".") -> object:
        nonlocal disconnected
        if os.path.normcase(str(path)).endswith("dir_05"):
            disconnected = True
            raise OSError("The device is not ready")
        return orig_scandir(path)

    def _disconnect_lstat(path: object, *args: object, **kwargs: object) -> object:
        if disconnected and os.path.normcase(str(path)) == os.path.normcase(str(root)):
            raise FileNotFoundError("Drive disconnected")
        return orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os, "scandir", _disconnect_scandir)
    monkeypatch.setattr(os, "lstat", _disconnect_lstat)

    disc_res = analyze_folder(root)
    assert disc_res.partial is True
    assert disc_res.root_error is not None
    assert "unavailable" in disc_res.root_error.lower()


@pytest.mark.parametrize("layout", ["direct", "nested", "parent_is_root", "root_is_temp"])
def test_temporary_queue_isolation_and_sidecar_exclusion(
    tmp_path: Path,
    layout: str,
) -> None:
    if layout == "direct":
        root = tmp_path / "RootDirect"
        temp_base = root
    elif layout == "nested":
        root = tmp_path / "RootNested"
        temp_base = root / "level1" / "level2" / "temp_area"
    elif layout == "parent_is_root":
        root = tmp_path / "Local"
        temp_base = root / "Temp"
    else:
        root = tmp_path / "WinTemp"
        temp_base = root

    root.mkdir(parents=True, exist_ok=True)
    temp_base.mkdir(parents=True, exist_ok=True)

    # Create unrelated similarly named sibling folders that MUST still be scanned.
    sibling_similar = temp_base / "omnifile_scan_user_backup"
    sibling_similar.mkdir()
    (sibling_similar / "user_keep.txt").write_bytes(b"U" * 123)

    for i in range(40):
        d = root / f"folder_{i:02d}"
        d.mkdir(exist_ok=True)
        (d / "item.log").write_bytes(b"L" * 10)

    before_entries = set(os.listdir(temp_base))
    res = analyze_folder(root, chunk_size=4, temp_dir_parent=temp_base)
    after_entries = set(os.listdir(temp_base))

    assert res.root_error is None
    assert res.partial is False
    assert after_entries == before_entries  # Temporary queue cleaned up completely.

    all_paths = [str(f.path).lower() for f in res.largest_files] + [
        str(d.path).lower() for d in res.largest_folders
    ]
    assert all("queue.db" not in p and "-wal" not in p and "-shm" not in p for p in all_paths)
    assert any("omnifile_scan_user_backup" in p for p in all_paths)
    assert res.total_bytes == (40 * 10) + 123


def test_excluded_root_override_and_sqlite_or_containment_failure_cleanup(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    root = tmp_path / "ExactTempDir"
    root.mkdir()
    (root / "file.txt").write_bytes(b"Z" * 50)

    direct_excluded = analyze_folder(root, excluded_dir_override=root)
    assert direct_excluded.total_files == 0
    assert direct_excluded.total_bytes == 0

    # Inject spill error after temp directory creation -> partial=True, root_error set, zero leftovers.
    spill_root = tmp_path / "SpillFailRoot"
    temp_parent = tmp_path / "SpillTemp"
    spill_root.mkdir()
    temp_parent.mkdir()
    for i in range(25):
        sub = spill_root / f"s_{i:02d}"
        sub.mkdir()
        (sub / "a.txt").write_bytes(b"Q" * 10)

    orig_ensure = _HybridWorkStack._ensure_spill_db

    class _BrokenConn:
        def __init__(self, real_conn: sqlite3.Connection) -> None:
            self._real = real_conn

        def __enter__(self) -> _BrokenConn:
            self._real.__enter__()
            return self

        def __exit__(self, *args: object) -> None:
            self._real.__exit__(*args)

        def executemany(self, *_args: object, **_kwargs: object) -> None:
            raise sqlite3.OperationalError("database or disk is full")

        def execute(self, *args: object, **kwargs: object) -> object:
            return self._real.execute(*args, **kwargs)

        def close(self) -> None:
            self._real.close()

    def _patched_ensure(self: _HybridWorkStack) -> object:
        real = orig_ensure(self)
        if not isinstance(real, _BrokenConn):
            wrapped = _BrokenConn(real)  # type: ignore[arg-type]
            self._conn = wrapped  # type: ignore[assignment]
            return wrapped
        return real

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(_HybridWorkStack, "_ensure_spill_db", _patched_ensure)
        fail_res = analyze_folder(spill_root, chunk_size=4, temp_dir_parent=temp_parent)

    assert fail_res.partial is True
    assert fail_res.root_error is not None
    assert "spilling work queue" in fail_res.root_error.lower()
    assert list(temp_parent.iterdir()) == []

    # Fail-closed containment check: OSError while resolving queue identity aborts safely & cleans up.
    orig_realpath = os.path.realpath

    def _fail_realpath(target: object, *args: object, **kwargs: object) -> object:
        if "omnifile_scan_" in str(target):
            raise OSError("cannot resolve queue directory")
        return orig_realpath(target, *args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(os.path, "realpath", _fail_realpath)
    containment_res = analyze_folder(spill_root, chunk_size=4, temp_dir_parent=temp_parent)
    assert containment_res.partial is True
    assert containment_res.root_error is not None
    assert "containment" in containment_res.root_error.lower()
    assert list(temp_parent.iterdir()) == []
