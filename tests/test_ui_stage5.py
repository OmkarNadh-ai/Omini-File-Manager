"""Stage 5 GUI tests for file operations, dialogs, context menus, and shortcuts."""

from __future__ import annotations

import errno
import os
import threading
import time
from pathlib import Path

import pytest
from PySide6.QtCore import QItemSelectionModel, QPoint, QTimer, Qt
from PySide6.QtGui import QBrush
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QDialog, QDialogButtonBox, QLineEdit

from omnifile.core import file_ops
from omnifile.core.models import DriveInfo, FileEntry, LocationEntry
from omnifile.storage.database import DatabaseManager
from omnifile.ui.dialogs import _NameInputDialog
from omnifile.ui.file_actions import FileActionController
from omnifile.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _setup_dirs(base: Path) -> tuple[Path, Path, list[LocationEntry], list[DriveInfo]]:
    workspace = base / "Workspace"
    dest = base / "Destination"
    sub = workspace / "SubFolder"
    workspace.mkdir(parents=True)
    dest.mkdir()
    sub.mkdir()

    (workspace / "alpha.txt").write_text("alpha-body", encoding="utf-8")
    (workspace / "beta.md").write_text("beta-body", encoding="utf-8")
    (sub / "nested.txt").write_text("nested-body", encoding="utf-8")

    locations = [
        LocationEntry("Home", workspace, "home", exists=True),
        LocationEntry("Desktop", base / "Desktop", "desktop", exists=False),
        LocationEntry("Documents", dest, "documents", exists=True),
        LocationEntry("Downloads", base / "Downloads", "downloads", exists=False),
        LocationEntry("Pictures", base / "Pictures", "pictures", exists=False),
    ]
    drives = [
        DriveInfo("C:", Path("C:\\"), label="System", drive_type="fixed", is_accessible=True),
    ]
    return workspace, dest, locations, drives


def _select_by_name(window: MainWindow, names: list[str]) -> None:
    wanted = set(names)
    sel_model = window.file_view.selectionModel()
    assert sel_model is not None
    sel_model.clearSelection()
    flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
    for row in range(window._proxy_model.rowCount()):  # noqa: SLF001
        idx = window._proxy_model.index(row, 0)  # noqa: SLF001
        entry = window._proxy_model.entry_at_proxy_index(idx)  # noqa: SLF001
        if entry is not None and entry.name in wanted:
            sel_model.select(idx, flags)


def test_open_folder_file_and_missing_file(
    qapp: QApplication, tmp_path: Path
) -> None:
    workspace, _dest, locations, drives = _setup_dirs(tmp_path)
    db = DatabaseManager(tmp_path / "state" / "omnifile.db")
    opened_paths: list[str] = []
    errors: list[tuple[str, str]] = []

    def fake_open(path_str: str) -> None:
        opened_paths.append(path_str)

    controller_box: dict[str, FileActionController] = {}

    window = MainWindow(
        db=db,
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.actions_controller._open_file_fn = fake_open  # noqa: SLF001
    window.actions_controller._show_error = lambda _p, t, m: errors.append((t, m))  # noqa: SLF001
    controller_box["c"] = window.actions_controller
    window.show()
    qapp.processEvents()

    # Double-clicking folder navigates into it
    sub_idx = window._proxy_model.index(0, 0)  # noqa: SLF001
    window.file_view.doubleClicked.emit(sub_idx)
    assert window.current_path == workspace / "SubFolder"

    # Double-clicking file opens via default handler and records recent file
    nested_idx = window._proxy_model.index(0, 0)  # noqa: SLF001
    window.file_view.doubleClicked.emit(nested_idx)
    assert opened_paths == [str(workspace / "SubFolder" / "nested.txt")]
    assert "Opened 'nested.txt'" in window.statusBar().currentMessage()
    recent = db.get_recent_files(limit=5)
    assert recent and recent[0].name == "nested.txt"

    # Missing file handled gracefully
    ghost = FileEntry(name="ghost.txt", path=tmp_path / "ghost.txt", is_dir=False)
    assert window.actions_controller.open_entry(ghost, navigate_cb=window.navigate_to) is False
    assert errors and "no longer exists" in errors[0][1]
    window.close()


def test_new_folder_creation_validation_and_selection(
    qapp: QApplication, tmp_path: Path
) -> None:
    workspace, _dest, locations, drives = _setup_dirs(tmp_path)
    errors: list[str] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.actions_controller._show_error = lambda _p, _t, m: errors.append(m)  # noqa: SLF001
    window.show()
    qapp.processEvents()

    # Dialog validation rejects invalid characters and existing names
    dlg = _NameInputDialog(
        window,
        title="New Folder",
        prompt="Name:",
        initial_text="SubFolder",
        existing_names={"SubFolder", "alpha.txt"},
    )
    ok_btn = dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)  # noqa: SLF001
    assert ok_btn is not None
    assert ok_btn.isEnabled() is False  # Existing name blocked
    dlg._input.setText("bad:name")  # noqa: SLF001
    assert ok_btn.isEnabled() is False
    dlg._input.setText("ValidNewFolder")  # noqa: SLF001
    assert ok_btn.isEnabled() is True
    dlg.close()

    # Create folder and confirm newly created folder is selected
    window.actions_controller._prompt_new_folder = lambda _p, _d: "Projects"  # noqa: SLF001
    window.create_new_folder()
    qapp.processEvents()

    assert (workspace / "Projects").is_dir()
    assert [e.name for e in window.file_view.selected_entries()] == ["Projects"]

    # Existing folder name is refused and never overwritten
    window.actions_controller._prompt_new_folder = lambda _p, _d: "Projects"  # noqa: SLF001
    res_dup = window.actions_controller.create_new_folder(workspace)
    assert res_dup is not None and res_dup.success is False
    assert res_dup.error_code == "already_exists"
    assert errors
    window.close()


def test_copy_and_paste_single_multi_folder_conflicts_and_self_guard(
    qapp: QApplication, tmp_path: Path
) -> None:
    workspace, dest, locations, drives = _setup_dirs(tmp_path)
    summaries: list[tuple[str, list[str]]] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._use_worker_for_large_ops = False  # noqa: SLF001
    ctrl._show_summary = lambda _p, _t, s, f: summaries.append((s, f))  # noqa: SLF001
    window.show()
    qapp.processEvents()

    # 1. Single-file copy & paste
    _select_by_name(window, ["alpha.txt"])
    window.copy_selected()
    assert ctrl.clipboard.mode == "copy"
    assert window.navigate_to(dest) is True
    window.paste_here()
    assert (dest / "alpha.txt").read_text(encoding="utf-8") == "alpha-body"
    assert (workspace / "alpha.txt").exists()

    # 2. Conflict handling: skip preserves existing destination content
    (dest / "alpha.txt").write_text("keep-existing", encoding="utf-8")
    ctrl._confirm_overwrite = lambda *_a, **_kw: "skip"  # noqa: SLF001
    window.paste_here()
    assert (dest / "alpha.txt").read_text(encoding="utf-8") == "keep-existing"

    # Explicit overwrite replaces destination
    ctrl._confirm_overwrite = lambda *_a, **_kw: "overwrite"  # noqa: SLF001
    window.paste_here()
    assert (dest / "alpha.txt").read_text(encoding="utf-8") == "alpha-body"

    # 3. Multiple-item & folder copy (including worker thread execution)
    assert window.navigate_to(workspace) is True
    _select_by_name(window, ["beta.md", "SubFolder"])
    window.copy_selected()

    ctrl._use_worker_for_large_ops = True  # noqa: SLF001
    assert window.navigate_to(dest) is True
    window.paste_here()
    deadline = 0
    while ctrl.is_paste_busy() and deadline < 50:
        QTest.qWait(30)
        qapp.processEvents()
        deadline += 1

    assert ctrl.is_paste_busy() is False
    assert (dest / "beta.md").read_text(encoding="utf-8") == "beta-body"
    assert (dest / "SubFolder" / "nested.txt").read_text(encoding="utf-8") == "nested-body"
    assert (workspace / "SubFolder" / "nested.txt").exists()

    # 4. Copying folder into itself / descendant is rejected
    assert window.navigate_to(workspace) is True
    _select_by_name(window, ["SubFolder"])
    window.copy_selected()
    assert window.navigate_to(workspace / "SubFolder") is True
    assert ctrl.paste_into(workspace / "SubFolder") is False
    assert summaries and "itself or a subfolder" in summaries[-1][1][0]
    window.close()


def test_cut_and_move_visual_state_clear_and_cross_drive_safety(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, dest, locations, drives = _setup_dirs(tmp_path)
    summaries: list[tuple[str, list[str]]] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._use_worker_for_large_ops = False  # noqa: SLF001
    ctrl._show_summary = lambda _p, _t, s, f: summaries.append((s, f))  # noqa: SLF001
    window.show()
    qapp.processEvents()

    # Cut visual indication in model (dimmed foreground)
    _select_by_name(window, ["alpha.txt", "beta.md"])
    window.cut_selected()
    assert ctrl.clipboard.mode == "cut"

    alpha_row = next(
        row
        for row in range(window.table_model.rowCount())
        if (e := window.table_model.entry_at(row)) and e.name == "alpha.txt"
    )
    fg = window.table_model.data(
        window.table_model.index(alpha_row, 0),
        Qt.ItemDataRole.ForegroundRole,
    )
    assert isinstance(fg, QBrush)

    # Multi-item cut & paste moves items and clears cut state
    assert window.navigate_to(dest) is True
    assert ctrl.paste_into(dest) is True
    assert (dest / "alpha.txt").read_text(encoding="utf-8") == "alpha-body"
    assert (dest / "beta.md").read_text(encoding="utf-8") == "beta-body"
    assert not (workspace / "alpha.txt").exists()
    assert not (workspace / "beta.md").exists()
    assert ctrl.clipboard.has_items is False
    assert window.table_model._cut_paths == set()  # noqa: SLF001

    # Self/descendant move rejected and original preserved
    assert window.navigate_to(workspace) is True
    _select_by_name(window, ["SubFolder"])
    window.cut_selected()
    assert ctrl.paste_into(workspace / "SubFolder") is False
    assert (workspace / "SubFolder" / "nested.txt").exists()

    # Simulated cross-drive Send2Trash failure preserves both copies and reports failure
    (workspace / "cross.txt").write_text("cross-data", encoding="utf-8")
    window.refresh()
    _select_by_name(window, ["cross.txt"])
    window.cut_selected()
    assert ctrl.clipboard.paths == [workspace / "cross.txt"]

    real_rename = os.rename

    def exdev_on_move(src, dst):
        if Path(src) == workspace / "cross.txt" and Path(dst).parent == dest:
            raise OSError(errno.EXDEV, "Cross-device link")
        return real_rename(src, dst)

    monkeypatch.setattr(file_ops.os, "rename", exdev_on_move)
    monkeypatch.setattr(
        file_ops,
        "send2trash",
        lambda _p: (_ for _ in ()).throw(OSError("Recycle Bin unavailable")),
    )
    assert ctrl.paste_into(dest) is False
    assert (dest / "cross.txt").read_text(encoding="utf-8") == "cross-data"
    assert (workspace / "cross.txt").read_text(encoding="utf-8") == "cross-data"
    assert summaries and "Recycle Bin" in summaries[-1][1][0]
    window.close()


def test_rename_extension_preservation_validation_and_selection(
    qapp: QApplication, tmp_path: Path
) -> None:
    workspace, _dest, locations, drives = _setup_dirs(tmp_path)
    errors: list[str] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._show_error = lambda _p, _t, m: errors.append(m)  # noqa: SLF001
    window.show()
    qapp.processEvents()

    # Verify rename dialog pre-selects only the stem, preserving .txt extension
    alpha_entry = FileEntry(
        name="alpha.txt",
        path=workspace / "alpha.txt",
        is_dir=False,
        extension=".txt",
    )
    rename_dlg = _NameInputDialog(
        window,
        title="Rename",
        prompt="Rename:",
        initial_text=alpha_entry.name,
        existing_names={"alpha.txt", "beta.md"},
        current_name=alpha_entry.name,
        select_stem_only=True,
        extension=".txt",
    )
    assert rename_dlg._input.selectedText() == "alpha"  # noqa: SLF001
    ok_btn = rename_dlg._buttons.button(QDialogButtonBox.StandardButton.Ok)  # noqa: SLF001
    assert ok_btn is not None
    rename_dlg._input.setText("beta.md")  # noqa: SLF001
    assert ok_btn.isEnabled() is False  # Existing destination conflict
    rename_dlg._input.setText("bad*name.txt")  # noqa: SLF001
    assert ok_btn.isEnabled() is False  # Invalid characters
    rename_dlg.close()

    # Perform rename, verify renamed item stays selected and Details Panel updates
    _select_by_name(window, ["alpha.txt"])
    ctrl._prompt_rename = lambda _p, _e: "gamma.txt"  # noqa: SLF001
    window.rename_selected()
    qapp.processEvents()

    assert not (workspace / "alpha.txt").exists()
    assert (workspace / "gamma.txt").read_text(encoding="utf-8") == "alpha-body"
    assert [e.name for e in window.file_view.selected_entries()] == ["gamma.txt"]
    assert window.details_panel.displayed_fields()["name"] == "gamma.txt"

    # Attempt conflicting rename via controller directly
    gamma_entry = window.file_view.selected_entries()[0]
    ctrl._prompt_rename = lambda _p, _e: "beta.md"  # noqa: SLF001
    conflict_res = ctrl.rename_entry(gamma_entry)
    assert conflict_res is not None and conflict_res.success is False
    assert conflict_res.error_code == "already_exists"
    assert errors
    window.close()


def test_delete_to_recycle_bin_confirmation_and_partial_failure(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, _dest, locations, drives = _setup_dirs(tmp_path)
    summaries: list[tuple[str, list[str]]] = []
    errors: list[str] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._show_summary = lambda _p, _t, s, f: summaries.append((s, f))  # noqa: SLF001
    ctrl._show_error = lambda _p, _t, m: errors.append(m)  # noqa: SLF001
    window.show()
    qapp.processEvents()

    trashed: list[Path] = []

    def fake_send2trash(raw: str) -> None:
        p = Path(raw)
        if p.name == "beta.md":
            raise PermissionError("Locked by another app")
        trashed.append(p)
        # Simulate OS removing trashed file in temp directory only in mock
        p.unlink()

    monkeypatch.setattr(file_ops, "send2trash", fake_send2trash)

    # 1. Cancelling confirmation leaves item untouched and never calls send2trash
    _select_by_name(window, ["alpha.txt"])
    ctrl._confirm_delete = lambda _p, _e: False  # noqa: SLF001
    window.delete_selected()
    assert trashed == []
    assert (workspace / "alpha.txt").exists()

    # 2. Multi-item delete reports partial failure and preserves failed item
    _select_by_name(window, ["alpha.txt", "beta.md"])
    ctrl._confirm_delete = lambda _p, _e: True  # noqa: SLF001
    res = ctrl.delete_entries(window.file_view.selected_entries())
    qapp.processEvents()

    assert res is not None and res.error_code == "partial_failure"
    assert trashed == [workspace / "alpha.txt"]
    assert not (workspace / "alpha.txt").exists()
    assert (workspace / "beta.md").exists()
    assert summaries and "beta.md" in summaries[0][1][0]

    # 3. Single-item Recycle Bin failure preserves original and never falls back to unlink
    _select_by_name(window, ["beta.md"])
    res_fail = ctrl.delete_entries(window.file_view.selected_entries())
    assert res_fail is not None and res_fail.success is False
    assert (workspace / "beta.md").exists()
    assert errors
    window.close()


def test_context_menus_enabled_states_and_search_shortcut_isolation(
    qapp: QApplication, tmp_path: Path
) -> None:
    workspace, _dest, locations, drives = _setup_dirs(tmp_path)
    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.show()
    qapp.processEvents()

    # Background context menu with empty clipboard
    bg_menu = window.build_context_menu(has_item=False)
    bg_labels = [a.text() for a in bg_menu.actions() if not a.isSeparator()]
    assert bg_labels == ["New Folder", "Paste", "Refresh"]
    assert window.new_folder_action.isEnabled() is True
    assert window.paste_action.isEnabled() is False
    assert window.refresh_action.isEnabled() is True

    # Item context menu on single selection in List View and Grid View
    _select_by_name(window, ["alpha.txt"])
    item_menu_list = window.build_context_menu(has_item=True)
    item_labels = [a.text() for a in item_menu_list.actions() if not a.isSeparator()]
    assert item_labels == [
        "Open",
        "Cut",
        "Copy",
        "Rename",
        "Delete",
        "Properties / Details",
    ]
    assert window.open_action.isEnabled() is True
    assert window.rename_action.isEnabled() is True
    assert window.copy_action.isEnabled() is True

    # Multi-selection disables Open and Rename in Grid View too
    window.set_view_mode("grid")
    _select_by_name(window, ["alpha.txt", "beta.md"])
    window.build_context_menu(has_item=True)
    assert window.open_action.isEnabled() is False
    assert window.rename_action.isEnabled() is False
    assert window.delete_action.isEnabled() is True

    # Copy shortcut in file view populates clipboard and enables Paste
    window.grid_view.setFocus()
    QTest.keyClick(window.grid_view, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert window.actions_controller.clipboard.mode == "copy"
    assert window.paste_action.isEnabled() is True

    # Search field focus protects Delete and Ctrl+C from triggering file operations
    window.search_input.setFocus()
    window.search_input.setText("alpha")
    window.search_input.selectAll()
    QTest.keyClick(window.search_input, Qt.Key.Key_C, Qt.KeyboardModifier.ControlModifier)
    qapp.processEvents()
    assert [p.name for p in window.actions_controller.clipboard.paths] == ["alpha.txt", "beta.md"]

    QTest.keyClick(window.search_input, Qt.Key.Key_Delete)
    qapp.processEvents()
    assert window.search_input.text() == ""
    assert (workspace / "alpha.txt").exists()
    assert (workspace / "beta.md").exists()

    # File operation shortcuts invoke handlers when view has focus
    called_ops: list[str] = []
    window.actions_controller._prompt_new_folder = lambda _p, _d: (called_ops.append("new_folder"), None)[1]  # noqa: SLF001
    window.actions_controller._prompt_rename = lambda _p, _e: (called_ops.append("rename"), None)[1]  # noqa: SLF001
    window.actions_controller._confirm_delete = lambda _p, _e: (called_ops.append("delete"), False)[1]  # noqa: SLF001

    window.grid_view.setFocus()
    _select_by_name(window, ["alpha.txt"])
    QTest.keyClick(window.grid_view, Qt.Key.Key_F2)
    QTest.keyClick(window.grid_view, Qt.Key.Key_Delete)
    QTest.keyClick(
        window.grid_view,
        Qt.Key.Key_N,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    qapp.processEvents()
    assert called_ops == ["rename", "delete", "new_folder"]
    window.close()


def _wait_for_paste(ctrl: FileActionController, qapp: QApplication) -> None:
    deadline = 0
    while ctrl.is_paste_busy() and deadline < 200:
        time.sleep(0.025)
        qapp.processEvents()
        deadline += 1
    assert not ctrl.is_paste_busy()


def test_worker_unexpected_exception_and_no_spurious_cancel_on_close(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, dest, locations, drives = _setup_dirs(tmp_path)
    summaries: list[tuple[str, list[str]]] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._use_worker_for_large_ops = True  # noqa: SLF001
    ctrl._show_summary = lambda _p, _t, s, f: summaries.append((s, f))  # noqa: SLF001
    window.show()
    qapp.processEvents()

    real_copy = file_ops.copy_item

    def glitch_on_alpha(src, dst_dir, **kwargs):
        if Path(src).name == "alpha.txt":
            raise RuntimeError("Unexpected copy glitch")
        return real_copy(src, dst_dir, **kwargs)

    monkeypatch.setattr(file_ops, "copy_item", glitch_on_alpha)

    _select_by_name(window, ["alpha.txt", "beta.md"])
    window.copy_selected()
    assert ctrl.paste_into(dest) is True
    _wait_for_paste(ctrl, qapp)

    assert ctrl.is_paste_busy() is False
    assert ctrl._active_thread is None  # noqa: SLF001
    assert ctrl._active_worker is None  # noqa: SLF001
    assert ctrl._active_progress is None  # noqa: SLF001
    assert (dest / "beta.md").read_text(encoding="utf-8") == "beta-body"
    assert summaries and "Unexpected error processing" in summaries[0][1][0]

    # Normal multi-file worker completion must not trigger spurious cancellation
    monkeypatch.setattr(file_ops, "copy_item", real_copy)
    (dest / "beta.md").unlink()
    cancel_calls = 0
    orig_cancel = ctrl._on_progress_canceled  # noqa: SLF001

    def spy_cancel() -> None:
        nonlocal cancel_calls
        cancel_calls += 1
        orig_cancel()

    monkeypatch.setattr(ctrl, "_on_progress_canceled", spy_cancel)
    summaries.clear()
    window.copy_selected()
    assert ctrl.paste_into(dest) is True
    _wait_for_paste(ctrl, qapp)

    assert cancel_calls == 0
    assert summaries == []
    assert "Cancelled" not in window.statusBar().currentMessage()
    assert (dest / "alpha.txt").exists() and (dest / "beta.md").exists()
    window.close()


def test_worker_cancellation_and_unrelated_directory_not_refreshed(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, dest, locations, drives = _setup_dirs(tmp_path)
    other_dir = tmp_path / "OtherDir"
    other_dir.mkdir()
    (other_dir / "unrelated.txt").write_text("stay", encoding="utf-8")

    summaries: list[tuple[str, list[str]]] = []
    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._use_worker_for_large_ops = True  # noqa: SLF001
    ctrl._show_summary = lambda _p, _t, s, f: summaries.append((s, f))  # noqa: SLF001
    window.show()
    qapp.processEvents()

    # 1. Cancel mid-worker before second item starts
    real_move = file_ops.move_item
    first_started = threading.Event()
    release_first = threading.Event()

    def gated_move(src, dst_dir, **kwargs):
        if Path(src).name == "alpha.txt":
            first_started.set()
            release_first.wait(timeout=2.0)
        return real_move(src, dst_dir, **kwargs)

    monkeypatch.setattr(file_ops, "move_item", gated_move)

    _select_by_name(window, ["alpha.txt", "beta.md"])
    window.cut_selected()
    assert ctrl.paste_into(dest) is True
    assert first_started.wait(timeout=2.0) is True
    ctrl._on_progress_canceled()  # noqa: SLF001
    release_first.set()
    _wait_for_paste(ctrl, qapp)

    assert (dest / "alpha.txt").exists()
    assert not (dest / "beta.md").exists()
    assert (workspace / "beta.md").exists()  # Remaining source preserved
    assert [p.name for p in ctrl.clipboard.paths] == ["beta.md"]

    # 2. Navigating to an unrelated folder before completion prevents refreshing unrelated folder
    real_copy = file_ops.copy_item
    copy_started = threading.Event()
    release_copy = threading.Event()

    def gated_copy(src, dst_dir, **kwargs):
        if Path(src).name == "beta.md":
            copy_started.set()
            release_copy.wait(timeout=2.0)
        return real_copy(src, dst_dir, **kwargs)

    monkeypatch.setattr(file_ops, "copy_item", gated_copy)
    window.navigate_to(workspace)
    _select_by_name(window, ["beta.md", "SubFolder"])
    window.copy_selected()
    assert ctrl.paste_into(dest) is True
    assert copy_started.wait(timeout=2.0) is True

    # User navigates to other_dir with active search while background copy is running
    assert window.navigate_to(other_dir) is True
    window.search_input.setText("unrelated")
    qapp.processEvents()

    release_copy.set()
    _wait_for_paste(ctrl, qapp)

    assert window.current_path == other_dir
    assert window.search_input.text() == "unrelated"
    assert (dest / "beta.md").exists()
    window.close()


def test_mainwindow_close_event_during_active_worker(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, dest, locations, drives = _setup_dirs(tmp_path)
    started = threading.Event()
    release = threading.Event()
    real_copy = file_ops.copy_item

    def blocking_copy(src, dst_dir, **kwargs):
        started.set()
        release.wait(timeout=3.0)
        return real_copy(src, dst_dir, **kwargs)

    monkeypatch.setattr(file_ops, "copy_item", blocking_copy)

    shutdown_choice = {"allow": False}
    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
        confirm_shutdown_fn=lambda _p: shutdown_choice["allow"],
        shutdown_wait_ms=60,
    )
    ctrl = window.actions_controller
    ctrl._use_worker_for_large_ops = True  # noqa: SLF001
    window.show()
    qapp.processEvents()

    _select_by_name(window, ["alpha.txt", "beta.md"])
    window.copy_selected()
    assert ctrl.paste_into(dest) is True
    assert started.wait(timeout=2.0) is True
    assert ctrl.is_paste_busy() is True

    # 1. User declines closing -> window stays open and transfer stays alive
    assert window.close() is False
    assert ctrl.is_paste_busy() is True

    # 2. User accepts closing, but thread hasn't finished within timeout -> refuses to destroy running QThread
    shutdown_choice["allow"] = True
    assert window.close() is False
    assert ctrl._active_thread is not None  # noqa: SLF001
    assert ctrl._active_thread.isRunning() is True  # noqa: SLF001

    # 3. Once active item releases, shutdown completes cleanly
    window._shutdown_wait_ms = 2000  # noqa: SLF001
    QTimer.singleShot(40, release.set)
    assert window.close() is True
    assert ctrl.is_paste_busy() is False
    assert ctrl._active_thread is None  # noqa: SLF001


def test_partial_move_cross_drive_and_folder_overwrite_refusal(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    workspace, dest, locations, drives = _setup_dirs(tmp_path)
    summaries: list[tuple[str, list[str]]] = []
    overwrite_prompts: list[Path] = []

    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    ctrl = window.actions_controller
    ctrl._use_worker_for_large_ops = False  # noqa: SLF001
    ctrl._show_summary = lambda _p, _t, s, f: summaries.append((s, f))  # noqa: SLF001
    ctrl._confirm_overwrite = lambda _p, src, _dst, **_kw: (overwrite_prompts.append(src), "overwrite")[1]  # noqa: SLF001
    window.show()
    qapp.processEvents()

    # 1. Partial batch move failure clears only succeeded cut item
    real_move = file_ops.move_item

    def fail_on_beta(src, dst_dir, **kwargs):
        if Path(src).name == "beta.md":
            return file_ops.OperationResult(
                success=False,
                message="Permission denied moving beta.md",
                source=Path(src),
                error_code="permission_denied",
            )
        return real_move(src, dst_dir, **kwargs)

    monkeypatch.setattr(file_ops, "move_item", fail_on_beta)
    _select_by_name(window, ["alpha.txt", "beta.md"])
    window.cut_selected()
    assert ctrl.paste_into(dest) is True
    assert (dest / "alpha.txt").exists()
    assert not (workspace / "alpha.txt").exists()
    assert (workspace / "beta.md").exists()
    assert [p.name for p in ctrl.clipboard.paths] == ["beta.md"]
    assert summaries and "Permission denied" in summaries[-1][1][0]

    # 2. Existing folder copy overwrite is refused without merging or touching destination files
    monkeypatch.setattr(file_ops, "move_item", real_move)
    existing_sub = dest / "SubFolder"
    existing_sub.mkdir()
    (existing_sub / "keep.txt").write_text("preserve-me", encoding="utf-8")

    window.navigate_to(workspace)
    _select_by_name(window, ["SubFolder"])
    window.copy_selected()
    summaries.clear()
    assert ctrl.paste_into(dest) is False
    assert overwrite_prompts == []
    assert (existing_sub / "keep.txt").read_text(encoding="utf-8") == "preserve-me"
    assert not (existing_sub / "nested.txt").exists()
    assert (workspace / "SubFolder" / "nested.txt").exists()
    assert summaries and "already exists" in summaries[0][1][0]

    # 3. Cross-drive overwrite is refused before any overwrite prompt or staging
    (workspace / "beta.md").write_text("new-beta", encoding="utf-8")
    (dest / "beta.md").write_text("old-beta", encoding="utf-8")
    real_splitdrive = os.path.splitdrive

    def fake_splitdrive(raw_path: str):
        p = Path(raw_path)
        if p == workspace or workspace in p.parents:
            return ("C:", raw_path[2:] if len(raw_path) > 2 else "")
        if p == dest or dest in p.parents:
            return ("D:", raw_path[2:] if len(raw_path) > 2 else "")
        return real_splitdrive(raw_path)

    monkeypatch.setattr(os.path, "splitdrive", fake_splitdrive)
    _select_by_name(window, ["beta.md"])
    window.cut_selected()
    summaries.clear()
    assert ctrl.paste_into(dest) is False
    assert overwrite_prompts == []
    assert (dest / "beta.md").read_text(encoding="utf-8") == "old-beta"
    assert (workspace / "beta.md").read_text(encoding="utf-8") == "new-beta"
    assert summaries and "Cross-drive overwrite is refused" in summaries[0][1][0]
    window.close()


def test_f2_and_ctrl_shift_n_protected_in_search_and_breadcrumb_inputs(
    qapp: QApplication, tmp_path: Path
) -> None:
    workspace, _dest, locations, drives = _setup_dirs(tmp_path)
    window = MainWindow(
        initial_dir=workspace,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.show()
    qapp.processEvents()

    triggered: list[str] = []
    window.actions_controller._prompt_new_folder = lambda _p, _d: (triggered.append("new_folder"), None)[1]  # noqa: SLF001
    window.actions_controller._prompt_rename = lambda _p, _e: (triggered.append("rename"), None)[1]  # noqa: SLF001
    window.actions_controller._confirm_delete = lambda _p, _e: (triggered.append("delete"), False)[1]  # noqa: SLF001

    _select_by_name(window, ["alpha.txt"])

    # Search input blocks F2 and Ctrl+Shift+N while allowing normal typing
    window.search_input.setFocus()
    QTest.keyClick(window.search_input, Qt.Key.Key_F2)
    QTest.keyClick(
        window.search_input,
        Qt.Key.Key_N,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    QTest.keyClicks(window.search_input, "alpha")
    qapp.processEvents()
    assert triggered == []
    assert window.search_input.text() == "alpha"

    # Breadcrumb path editor blocks F2, Ctrl+Shift+N, and Delete
    window.breadcrumbs.activate_path_editor()
    path_edit = window.breadcrumbs.findChild(QLineEdit)
    assert path_edit is not None
    QTest.keyClick(path_edit, Qt.Key.Key_F2)
    QTest.keyClick(
        path_edit,
        Qt.Key.Key_N,
        Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier,
    )
    QTest.keyClick(path_edit, Qt.Key.Key_Delete)
    qapp.processEvents()
    assert triggered == []
    assert (workspace / "alpha.txt").exists()
    window.close()
