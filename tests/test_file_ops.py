"""Unit tests for safe filesystem operations."""

import errno
import os
import shutil
from pathlib import Path

import pytest

from omnifile.core import file_ops


def test_list_directory_immediate_only_and_permission_handling(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "alpha.txt").write_text("hello", encoding="utf-8")
    sub = tmp_path / "docs"
    sub.mkdir()
    (sub / "nested.txt").write_text("nested", encoding="utf-8")
    (tmp_path / ".hidden_file").write_text("secret", encoding="utf-8")

    listing = file_ops.list_directory(tmp_path)
    assert listing.error is None
    names = [e.name for e in listing.entries]
    assert names == ["docs", "alpha.txt"]

    listing_with_hidden = file_ops.list_directory(tmp_path, include_hidden=True)
    assert [e.name for e in listing_with_hidden.entries] == ["docs", ".hidden_file", "alpha.txt"]

    def raise_perm(_path):
        raise PermissionError("Access denied")

    monkeypatch.setattr(file_ops.os, "scandir", raise_perm)
    denied = file_ops.list_directory(tmp_path)
    assert denied.entries == []
    assert denied.error is not None and "Permission denied" in denied.error


def test_create_folder_and_validation(tmp_path: Path) -> None:
    res = file_ops.create_folder(tmp_path, "Projects")
    assert res.success is True
    assert (tmp_path / "Projects").is_dir()

    dup = file_ops.create_folder(tmp_path, "Projects")
    assert dup.success is False
    assert dup.error_code == "already_exists"

    bad_chars = file_ops.create_folder(tmp_path, "bad:name")
    assert bad_chars.success is False
    assert bad_chars.error_code == "invalid_name"

    reserved = file_ops.create_folder(tmp_path, "CON")
    assert reserved.success is False
    assert reserved.error_code == "invalid_name"


def test_rename_item_and_case_only_rename(tmp_path: Path) -> None:
    src = tmp_path / "notes.txt"
    src.write_text("abc", encoding="utf-8")
    other = tmp_path / "existing.txt"
    other.write_text("xyz", encoding="utf-8")

    # Collision without overwrite
    blocked = file_ops.rename_item(src, "existing.txt")
    assert blocked.success is False
    assert blocked.error_code == "already_exists"
    assert src.exists()

    # Case-only rename on Windows NTFS should succeed without collision error
    case_res = file_ops.rename_item(src, "Notes.txt")
    assert case_res.success is True
    assert (tmp_path / "Notes.txt").read_text(encoding="utf-8") == "abc"

    # Explicit overwrite of file
    overwrite_res = file_ops.rename_item(tmp_path / "Notes.txt", "existing.txt", overwrite=True)
    assert overwrite_res.success is True
    assert other.read_text(encoding="utf-8") == "abc"


def test_copy_and_move_safety(tmp_path: Path) -> None:
    src_dir = tmp_path / "source"
    sub_dir = src_dir / "nested"
    dst_dir = tmp_path / "dest"
    sub_dir.mkdir(parents=True)
    dst_dir.mkdir()

    file_a = src_dir / "report.txt"
    file_a.write_text("v1", encoding="utf-8")
    (sub_dir / "child.txt").write_text("child", encoding="utf-8")

    # Copy file
    copy_res = file_ops.copy_item(file_a, dst_dir)
    assert copy_res.success is True
    assert (dst_dir / "report.txt").read_text(encoding="utf-8") == "v1"

    # Prevent silent overwrite on copy
    file_a.write_text("v2", encoding="utf-8")
    no_overwrite = file_ops.copy_item(file_a, dst_dir, overwrite=False)
    assert no_overwrite.success is False
    assert no_overwrite.error_code == "already_exists"
    assert (dst_dir / "report.txt").read_text(encoding="utf-8") == "v1"

    # Explicit overwrite on copy
    yes_overwrite = file_ops.copy_item(file_a, dst_dir, overwrite=True)
    assert yes_overwrite.success is True
    assert (dst_dir / "report.txt").read_text(encoding="utf-8") == "v2"

    # Prevent copying or moving folder into itself/descendant
    self_copy = file_ops.copy_item(src_dir, sub_dir)
    assert self_copy.success is False
    assert self_copy.error_code == "invalid_operation"

    # Move file into new subfolder
    move_target = tmp_path / "moved_here"
    move_target.mkdir()
    move_res = file_ops.move_item(file_a, move_target)
    assert move_res.success is True
    assert not file_a.exists()
    assert (move_target / "report.txt").read_text(encoding="utf-8") == "v2"


def test_delete_to_recycle_bin_safety(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    sample = tmp_path / "trash_me.txt"
    sample.write_text("keep safe unless confirmed", encoding="utf-8")

    called_with: list[str] = []

    def fake_send2trash(path) -> None:
        if isinstance(path, str):
            called_with.append(path)
        else:
            called_with.extend(list(path))

    monkeypatch.setattr(file_ops, "send2trash", fake_send2trash)

    # Must reject unconfirmed delete
    unconfirmed = file_ops.delete_to_recycle_bin(sample, confirmed=False)
    assert unconfirmed.success is False
    assert unconfirmed.error_code == "confirmation_required"
    assert called_with == []
    assert sample.exists()

    # Must reject protected paths even if confirmed
    protected = file_ops.delete_to_recycle_bin(Path("C:\\"), confirmed=True)
    assert protected.success is False
    assert protected.error_code == "protected_path"
    assert called_with == []

    # Confirmed delete delegates to Send2Trash
    confirmed_res = file_ops.delete_to_recycle_bin(sample, confirmed=True)
    assert confirmed_res.success is True
    assert called_with == [str(sample)]

    # Never fall back to permanent deletion if Send2Trash fails
    def broken_send2trash(_paths) -> None:
        raise OSError("Recycle Bin unavailable")

    monkeypatch.setattr(file_ops, "send2trash", broken_send2trash)
    failed_res = file_ops.delete_to_recycle_bin(sample, confirmed=True)
    assert failed_res.success is False
    assert failed_res.error_code == "trash_failed"
    assert sample.exists()


def test_is_protected_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    fake_win = tmp_path / "FakeWindows"
    fake_pf = tmp_path / "FakeProgramFiles"
    fake_desktop = tmp_path / "FakeDesktop"
    (fake_win / "System32").mkdir(parents=True)
    fake_pf.mkdir()
    fake_desktop.mkdir()

    monkeypatch.setenv("SystemRoot", str(fake_win))
    monkeypatch.setenv("WINDIR", str(fake_win))
    monkeypatch.setenv("ProgramFiles", str(fake_pf))

    assert file_ops.is_protected_path(Path("C:\\")) is True
    assert file_ops.is_protected_path(Path.home()) is True
    assert file_ops.is_protected_path(Path.home().parent) is True
    assert file_ops.is_protected_path(fake_win) is True
    assert file_ops.is_protected_path(fake_win / "System32" / "notepad.exe") is True
    assert file_ops.is_protected_path(fake_pf / "App") is True
    assert file_ops.is_protected_path(fake_desktop, known_paths=[fake_desktop]) is True
    assert file_ops.is_protected_path(tmp_path / "safe_file.txt", known_paths=[fake_desktop]) is False


def test_move_item_overwrite_case_self_and_protected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_dir = tmp_path / "src_dir"
    nested_dir = src_dir / "nested"
    dst_dir = tmp_path / "dst_dir"
    nested_dir.mkdir(parents=True)
    dst_dir.mkdir()

    src_file = src_dir / "alpha.txt"
    src_file.write_text("new-content", encoding="utf-8")
    existing = dst_dir / "alpha.txt"
    existing.write_text("old-content", encoding="utf-8")

    # overwrite=False blocks collision and preserves destination
    blocked = file_ops.move_item(src_file, dst_dir, overwrite=False)
    assert blocked.success is False
    assert blocked.error_code == "already_exists"
    assert existing.read_text(encoding="utf-8") == "old-content"
    assert src_file.exists()

    # Self-move guards
    same_dir_same_name = file_ops.move_item(src_file, src_dir)
    assert same_dir_same_name.success is False
    assert same_dir_same_name.error_code == "already_exists"

    into_descendant = file_ops.move_item(src_dir, nested_dir)
    assert into_descendant.success is False
    assert into_descendant.error_code == "invalid_operation"

    # Case-only move in same directory succeeds without overwrite
    case_move = file_ops.move_item(src_file, src_dir, new_name="Alpha.txt", overwrite=False)
    assert case_move.success is True
    moved_src = src_dir / "Alpha.txt"
    assert moved_src.read_text(encoding="utf-8") == "new-content"

    # overwrite=True replaces existing file cleanly
    replaced = file_ops.move_item(moved_src, dst_dir, new_name="alpha.txt", overwrite=True)
    assert replaced.success is True
    assert not moved_src.exists()
    assert existing.read_text(encoding="utf-8") == "new-content"

    # Cannot overwrite directory when moving
    folder_a = tmp_path / "folder_a"
    folder_b = tmp_path / "folder_b" / "folder_a"
    folder_a.mkdir()
    folder_b.mkdir(parents=True)
    dir_overwrite = file_ops.move_item(folder_a, tmp_path / "folder_b", overwrite=True)
    assert dir_overwrite.success is False
    assert dir_overwrite.error_code == "invalid_operation"

    # Protected-path rejection for move and rename
    fake_win = tmp_path / "WinRoot"
    fake_win.mkdir()
    monkeypatch.setenv("SystemRoot", str(fake_win))
    monkeypatch.setenv("WINDIR", str(fake_win))
    assert file_ops.move_item(fake_win, dst_dir).error_code == "protected_path"
    assert file_ops.rename_item(fake_win, "Other").error_code == "protected_path"


def test_cross_drive_overwrite_refused_without_staging(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_dir = tmp_path / "drive_c"
    dst_dir = tmp_path / "drive_d"
    src_dir.mkdir()
    dst_dir.mkdir()

    src_file = src_dir / "doc.txt"
    src_file.write_text("fresh-data", encoding="utf-8")
    dst_file = dst_dir / "doc.txt"
    dst_file.write_text("important-existing-data", encoding="utf-8")

    real_replace = os.replace

    def exdev_on_cross_drive(src, dst):
        if Path(src).parent == src_dir and Path(dst).parent == dst_dir:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_replace(src, dst)

    def fail_if_called(*_args, **_kwargs):
        raise AssertionError("Staging, copying, or trashing must not start on cross-drive overwrite")

    monkeypatch.setattr(file_ops.os, "replace", exdev_on_cross_drive)
    monkeypatch.setattr(file_ops.tempfile, "mkstemp", fail_if_called)
    monkeypatch.setattr(file_ops.shutil, "copy2", fail_if_called)
    monkeypatch.setattr(file_ops, "send2trash", fail_if_called)

    res = file_ops.move_item(src_file, dst_dir, overwrite=True)
    assert res.success is False
    assert res.error_code == "cross_drive_overwrite_unsupported"
    assert src_file.read_text(encoding="utf-8") == "fresh-data"
    assert dst_file.read_text(encoding="utf-8") == "important-existing-data"
    assert [p.name for p in dst_dir.iterdir()] == ["doc.txt"]

    # Direct helper guard also refuses existing target before staging
    direct_res = file_ops._cross_drive_move_file(src_file, dst_file)
    assert direct_res.success is False
    assert direct_res.error_code == "cross_drive_overwrite_unsupported"


def test_cross_drive_file_move_new_destination_and_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_dir = tmp_path / "drive_c"
    dst_dir = tmp_path / "drive_d"
    src_dir.mkdir()
    dst_dir.mkdir()

    src_file = src_dir / "report.txt"
    src_file.write_text("verified-payload", encoding="utf-8")

    real_rename = os.rename
    real_copy2 = shutil.copy2
    real_verify = file_ops._verify_copied_file

    def exdev_src_rename(src, dst):
        if Path(src) == src_file and Path(dst).parent == dst_dir:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(src, dst)

    monkeypatch.setattr(file_ops.os, "rename", exdev_src_rename)

    # 1. Copy failure cleans temp staging and preserves source
    def failing_copy2(_src, _dst):
        raise OSError("Simulated disk full")

    monkeypatch.setattr(file_ops.shutil, "copy2", failing_copy2)
    trashed_calls: list[str] = []
    monkeypatch.setattr(file_ops, "send2trash", lambda p: trashed_calls.append(str(p)))

    copy_fail = file_ops.move_item(src_file, dst_dir, overwrite=False)
    assert copy_fail.success is False
    assert copy_fail.error_code == "os_error"
    assert src_file.read_text(encoding="utf-8") == "verified-payload"
    assert list(dst_dir.iterdir()) == []
    assert trashed_calls == []

    # 2. Verification failure cleans temp staging and preserves source
    monkeypatch.setattr(file_ops.shutil, "copy2", real_copy2)
    monkeypatch.setattr(file_ops, "_verify_copied_file", lambda _s, _d: False)
    verify_fail = file_ops.move_item(src_file, dst_dir, overwrite=False)
    assert verify_fail.success is False
    assert verify_fail.error_code == "verification_failed"
    assert src_file.exists()
    assert list(dst_dir.iterdir()) == []

    # 3. Destination rename failure after staging cleans temp staging and preserves source
    monkeypatch.setattr(file_ops, "_verify_copied_file", real_verify)

    def rename_fail_after_stage(src, dst):
        if Path(src) == src_file and Path(dst).parent == dst_dir:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        if Path(src).name.endswith(".omnifile_tmp"):
            raise PermissionError("Destination locked during rename")
        return real_rename(src, dst)

    monkeypatch.setattr(file_ops.os, "rename", rename_fail_after_stage)
    rename_fail = file_ops.move_item(src_file, dst_dir, overwrite=False)
    assert rename_fail.success is False
    assert rename_fail.error_code == "permission_denied"
    assert src_file.exists()
    assert list(dst_dir.iterdir()) == []
    assert trashed_calls == []

    # 4. Send2Trash failure leaves both verified copy and original source intact
    monkeypatch.setattr(file_ops.os, "rename", exdev_src_rename)

    def crashing_trash(_p):
        raise RuntimeError("Recycle Bin service crashed")

    monkeypatch.setattr(file_ops, "send2trash", crashing_trash)
    trash_fail = file_ops.move_item(src_file, dst_dir, overwrite=False)
    assert trash_fail.success is False
    assert trash_fail.error_code == "trash_failed"
    assert (dst_dir / "report.txt").read_text(encoding="utf-8") == "verified-payload"
    assert src_file.read_text(encoding="utf-8") == "verified-payload"
    assert [p.name for p in dst_dir.iterdir()] == ["report.txt"]

    # 5. Full success to new destination cleans staging and calls send2trash
    (dst_dir / "report.txt").unlink()
    trashed_calls.clear()
    monkeypatch.setattr(file_ops, "send2trash", lambda p: trashed_calls.append(str(p)))
    ok = file_ops.move_item(src_file, dst_dir, overwrite=False)
    assert ok.success is True
    assert (dst_dir / "report.txt").read_text(encoding="utf-8") == "verified-payload"
    assert trashed_calls == [str(src_file)]
    assert [p.name for p in dst_dir.iterdir()] == ["report.txt"]


def test_cross_drive_directory_move_new_destination_and_failures(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    src_dir = tmp_path / "drive_c"
    dst_dir = tmp_path / "drive_d"
    src_dir.mkdir()
    dst_dir.mkdir()

    src_folder = src_dir / "folder_move"
    src_folder.mkdir()
    (src_folder / "child.txt").write_text("nested", encoding="utf-8")

    real_rename = os.rename
    real_copytree = shutil.copytree
    real_count = file_ops._count_tree_entries

    def exdev_src_rename(src, dst):
        if Path(src) == src_folder and Path(dst).parent == dst_dir:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        return real_rename(src, dst)

    monkeypatch.setattr(file_ops.os, "rename", exdev_src_rename)
    trashed_calls: list[str] = []
    monkeypatch.setattr(file_ops, "send2trash", lambda p: trashed_calls.append(str(p)))

    # 1. Directory copy failure (e.g., locked file) cleans staging and preserves source
    def failing_copytree(_src, _dst, **_kwargs):
        raise shutil.Error([("child.txt", "staged/child.txt", "Locked file")])

    monkeypatch.setattr(file_ops.shutil, "copytree", failing_copytree)
    copy_fail = file_ops.move_item(src_folder, dst_dir, overwrite=False)
    assert copy_fail.success is False
    assert copy_fail.error_code == "os_error"
    assert (src_folder / "child.txt").read_text(encoding="utf-8") == "nested"
    assert list(dst_dir.iterdir()) == []
    assert trashed_calls == []

    # 2. Directory verification failure cleans staging and preserves source
    monkeypatch.setattr(file_ops.shutil, "copytree", real_copytree)
    monkeypatch.setattr(
        file_ops,
        "_count_tree_entries",
        lambda root: 1 if Path(root) == src_folder else 0,
    )
    verify_fail = file_ops.move_item(src_folder, dst_dir, overwrite=False)
    assert verify_fail.success is False
    assert verify_fail.error_code == "verification_failed"
    assert src_folder.exists()
    assert list(dst_dir.iterdir()) == []

    # 3. Destination rename failure after directory staging cleans staging
    monkeypatch.setattr(file_ops, "_count_tree_entries", real_count)

    def rename_fail_after_stage(src, dst):
        if Path(src) == src_folder and Path(dst).parent == dst_dir:
            raise OSError(errno.EXDEV, "Invalid cross-device link")
        if ".omnifile_move_" in str(Path(src).parent):
            raise PermissionError("Cannot rename staged folder")
        return real_rename(src, dst)

    monkeypatch.setattr(file_ops.os, "rename", rename_fail_after_stage)
    rename_fail = file_ops.move_item(src_folder, dst_dir, overwrite=False)
    assert rename_fail.success is False
    assert rename_fail.error_code == "permission_denied"
    assert src_folder.exists()
    assert list(dst_dir.iterdir()) == []
    assert trashed_calls == []

    # 4. Send2Trash failure during directory move leaves both copies intact
    monkeypatch.setattr(file_ops.os, "rename", exdev_src_rename)
    monkeypatch.setattr(
        file_ops,
        "send2trash",
        lambda _p: (_ for _ in ()).throw(OSError("Recycle Bin unavailable")),
    )
    trash_fail = file_ops.move_item(src_folder, dst_dir, overwrite=False)
    assert trash_fail.success is False
    assert trash_fail.error_code == "trash_failed"
    assert (dst_dir / "folder_move" / "child.txt").read_text(encoding="utf-8") == "nested"
    assert (src_folder / "child.txt").read_text(encoding="utf-8") == "nested"
    assert [p.name for p in dst_dir.iterdir()] == ["folder_move"]

    # 5. Full success cleans staging and trashes source folder
    shutil.rmtree(dst_dir / "folder_move")
    trashed_calls.clear()
    monkeypatch.setattr(file_ops, "send2trash", lambda p: trashed_calls.append(str(p)))
    ok = file_ops.move_item(src_folder, dst_dir, overwrite=False)
    assert ok.success is True
    assert (dst_dir / "folder_move" / "child.txt").read_text(encoding="utf-8") == "nested"
    assert trashed_calls == [str(src_folder)]
    assert [p.name for p in dst_dir.iterdir()] == ["folder_move"]


def test_delete_to_recycle_bin_partial_success_reporting(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    f1 = tmp_path / "one.txt"
    f2 = tmp_path / "two.txt"
    f3 = tmp_path / "three.txt"
    for path in (f1, f2, f3):
        path.write_text("data", encoding="utf-8")

    trashed: list[Path] = []

    def selective_trash(raw_path: str) -> None:
        path = Path(raw_path)
        if path == f2:
            raise PermissionError("Locked by another app")
        trashed.append(path)

    monkeypatch.setattr(file_ops, "send2trash", selective_trash)

    res = file_ops.delete_to_recycle_bin([f1, f2, f3], confirmed=True)
    assert res.success is False
    assert res.error_code == "partial_failure"
    assert res.succeeded_items == [f1, f3]
    assert len(res.failed_items) == 1
    assert res.failed_items[0][0] == f2
    assert "2 of 3" in res.message
    assert "two.txt" in res.message
