"""Unit tests for scoped and cancellable directory search."""

import os
import stat
import threading
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from omnifile.core import file_ops, search


def test_search_immediate_vs_recursive(tmp_path: Path) -> None:
    (tmp_path / "budget_2026.xlsx").write_text("top", encoding="utf-8")
    sub = tmp_path / "archive"
    sub.mkdir()
    (sub / "budget_2025.xlsx").write_text("nested", encoding="utf-8")
    (sub / "notes.txt").write_text("other", encoding="utf-8")

    immediate = search.search_folder(tmp_path, "budget")
    assert immediate.recursive is False
    assert [m.name for m in immediate.matches] == ["budget_2026.xlsx"]

    recursive = search.search_folder(tmp_path, "budget", recursive=True)
    assert recursive.recursive is True
    assert sorted(m.name for m in recursive.matches) == [
        "budget_2025.xlsx",
        "budget_2026.xlsx",
    ]


def test_search_cancellation(tmp_path: Path) -> None:
    for idx in range(5):
        folder = tmp_path / f"dir_{idx}"
        folder.mkdir()
        (folder / f"item_{idx}.txt").write_text("data", encoding="utf-8")

    cancel_event = threading.Event()
    cancel_event.set()

    res = search.search_folder(
        tmp_path,
        "item",
        recursive=True,
        cancel_event=cancel_event,
    )
    assert res.cancelled is True
    assert res.matches == []


def test_search_handles_inaccessible_subfolder(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    good_dir = tmp_path / "readable"
    locked_dir = tmp_path / "locked"
    good_dir.mkdir()
    locked_dir.mkdir()
    (good_dir / "target.txt").write_text("ok", encoding="utf-8")

    real_scandir = search.os.scandir

    def guarded_scandir(path):
        if Path(path) == locked_dir:
            raise PermissionError("Access denied")
        return real_scandir(path)

    monkeypatch.setattr(search.os, "scandir", guarded_scandir)

    res = search.search_folder(tmp_path, "target", recursive=True)
    assert [m.name for m in res.matches] == ["target.txt"]
    assert res.skipped_dirs == 1
    assert any("Permission denied" in err for err in res.errors)


def test_search_mid_traversal_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    dir_a = tmp_path / "dir_a"
    dir_b = tmp_path / "dir_b"
    dir_a.mkdir()
    dir_b.mkdir()
    (dir_a / "match_a.txt").write_text("a", encoding="utf-8")
    (dir_b / "match_b.txt").write_text("b", encoding="utf-8")

    cancel_event = threading.Event()
    visited_dirs: list[Path] = []
    real_scandir = search.os.scandir

    @contextmanager
    def cancelling_scandir(path):
        current = Path(path)
        visited_dirs.append(current)
        with real_scandir(path) as scanner:
            yield scanner
        if current == dir_a:
            cancel_event.set()

    monkeypatch.setattr(search.os, "scandir", cancelling_scandir)

    res = search.search_folder(
        tmp_path,
        "match",
        recursive=True,
        cancel_event=cancel_event,
    )
    assert res.cancelled is True
    assert dir_a in visited_dirs
    assert dir_b not in visited_dirs


def test_search_skips_symlinks_junctions_and_reparse_points(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_sub = tmp_path / "real_sub"
    symlink_dir = tmp_path / "symlink_dir"
    junction_dir = tmp_path / "junction_dir"
    reparse_dir = tmp_path / "reparse_dir"
    for folder in (real_sub, symlink_dir, junction_dir, reparse_dir):
        folder.mkdir()
        (folder / "secret_match.txt").write_text("data", encoding="utf-8")

    class FakeDirEntry:
        def __init__(
            self,
            path: Path,
            *,
            symlink: bool = False,
            junction: bool = False,
            reparse: bool = False,
        ) -> None:
            self.name = path.name
            self.path = str(path)
            self._symlink = symlink
            self._junction = junction
            self._reparse = reparse

        def is_symlink(self) -> bool:
            return self._symlink

        def is_junction(self) -> bool:
            return self._junction

        def is_dir(self, *, follow_symlinks: bool = True) -> bool:  # noqa: ARG002
            return True

        def stat(self, *, follow_symlinks: bool = False):  # noqa: ARG002
            attrs = stat.FILE_ATTRIBUTE_REPARSE_POINT if self._reparse else 0
            return SimpleNamespace(
                st_size=0,
                st_mtime=1_700_000_000,
                st_ctime=1_700_000_000,
                st_mode=stat.S_IFDIR | stat.S_IWUSR,
                st_file_attributes=attrs,
            )

    visited_paths: list[Path] = []
    real_scandir = search.os.scandir

    @contextmanager
    def fake_scandir(path):
        current = Path(path)
        visited_paths.append(current)
        if current == tmp_path:
            yield iter(
                [
                    FakeDirEntry(real_sub),
                    FakeDirEntry(symlink_dir, symlink=True, reparse=True),
                    FakeDirEntry(junction_dir, junction=True, reparse=True),
                    FakeDirEntry(reparse_dir, reparse=True),
                ]
            )
            return
        with real_scandir(path) as scanner:
            yield scanner

    monkeypatch.setattr(search.os, "scandir", fake_scandir)

    junction_entry = file_ops.build_file_entry(
        FakeDirEntry(junction_dir, junction=True, reparse=True)  # type: ignore[arg-type]
    )
    assert junction_entry.is_junction is True
    assert junction_entry.is_reparse_point is True

    res = search.search_folder(tmp_path, "secret_match", recursive=True)
    assert [m.path for m in res.matches] == [real_sub / "secret_match.txt"]
    assert visited_paths == [tmp_path, real_sub]
    assert os.fspath(symlink_dir) not in [os.fspath(p) for p in visited_paths]
    assert os.fspath(junction_dir) not in [os.fspath(p) for p in visited_paths]
    assert os.fspath(reparse_dir) not in [os.fspath(p) for p in visited_paths]
