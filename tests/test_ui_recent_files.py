"""Stage 6 Step 5 GUI tests for Recent Files virtual location and history operations."""

from __future__ import annotations

import os
import stat
import types
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage
from PySide6.QtWidgets import QApplication, QPushButton

from omnifile.core.models import DriveInfo, LocationEntry
from omnifile.storage.database import DatabaseError, DatabaseManager, RecentFileRecord
from omnifile.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_window(
    tmp_path: Path,
    *,
    db_name: str = "recent.db",
    open_file_fn: Callable[[str], None] | None = None,
    confirm_clear_recent_fn: Callable[[object], bool] | None = None,
) -> tuple[MainWindow, DatabaseManager, Path, Path]:
    dir_a = tmp_path / "FolderA"
    dir_b = tmp_path / "FolderB"
    dir_desktop = tmp_path / "Desktop"
    dir_downloads = tmp_path / "Downloads"
    dir_pictures = tmp_path / "Pictures"
    dir_drive_c = tmp_path / "DriveC"
    for d in (dir_a, dir_b, dir_desktop, dir_downloads, dir_pictures, dir_drive_c):
        d.mkdir(exist_ok=True)

    db = DatabaseManager(tmp_path / db_name)
    locations = [
        LocationEntry("Desktop", dir_desktop, "desktop"),
        LocationEntry("Documents", dir_b, "documents"),
        LocationEntry("Downloads", dir_downloads, "downloads"),
        LocationEntry("Home", dir_a, "home"),
        LocationEntry("Pictures", dir_pictures, "pictures"),
    ]
    drives = [
        DriveInfo(letter="C:", path=dir_drive_c, label="System (C:)", total_bytes=1000, free_bytes=500),
        DriveInfo(letter="D:", path=tmp_path / "DriveD", label="Data (D:)", total_bytes=2000, free_bytes=1000),
    ]
    (tmp_path / "DriveD").mkdir(exist_ok=True)

    kwargs: dict[str, object] = {
        "db": db,
        "initial_dir": dir_a,
        "locations_provider": lambda: locations,
        "drives_provider": lambda: drives,
        "search_debounce_ms": 0,
    }
    if open_file_fn is not None:
        kwargs["open_file_fn"] = open_file_fn
    if confirm_clear_recent_fn is not None:
        kwargs["confirm_clear_recent_fn"] = confirm_clear_recent_fn

    window = MainWindow(**kwargs)  # type: ignore[arg-type]
    window.show()
    return window, db, dir_a, dir_b


def _insert_recent(
    db: DatabaseManager,
    path: Path | str,
    accessed_at: str,
    *,
    is_dir: bool = False,
) -> None:
    target = Path(path)
    with db._connection() as conn:
        conn.execute(
            """
            INSERT INTO recent_files (path, name, is_dir, accessed_at)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(path) DO UPDATE SET
                name = excluded.name,
                is_dir = excluded.is_dir,
                accessed_at = excluded.accessed_at
            """,
            (str(target), target.name or str(target), int(is_dir), accessed_at),
        )


def _wait_for_preview(window: MainWindow, qapp: QApplication) -> None:
    import time

    deadline = time.monotonic() + 4.0
    while window.details_panel.preview_widget.is_busy() and time.monotonic() < deadline:
        time.sleep(0.02)
        qapp.processEvents()
    qapp.processEvents()
    assert window.details_panel.preview_widget.is_busy() is False


def _proxy_names(window: MainWindow) -> list[str]:
    proxy = window.file_view.model()
    assert proxy is not None
    return [
        entry.name
        for row in range(proxy.rowCount())
        if (entry := window._proxy_model.entry_at_proxy_index(window._proxy_model.index(row, 0)))
        is not None
    ]


def _select_proxy_row(window: MainWindow, row: int) -> None:
    window._select_paths(
        [
            entry.path
            for idx in [window._proxy_model.index(row, 0)]
            if (entry := window._proxy_model.entry_at_proxy_index(idx)) is not None
        ]
    )


def test_sidebar_recent_button_enters_virtual_location_without_persisting_last_dir(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        assert window.sidebar.item_count() == 7
        assert window.sidebar.recent_button.text() == "Recent Files"
        assert window.location_mode == "directory"
        assert window.current_path == dir_a

        window.sidebar.recent_button.click()
        qapp.processEvents()

        assert window.location_mode == "recent"
        assert window.current_path is None
        assert window.sidebar.recent_button.isChecked() is True
        assert window.recent_banner.isVisible() is True

        breadcrumb_texts = [
            btn.text()
            for btn in window.breadcrumbs._trail_container.findChildren(QPushButton)
            if btn.isVisible()
        ]
        assert breadcrumb_texts == ["Recent Files"]
        assert db.get_preference("last_directory") == str(dir_a)

        # Directory-only actions remain disabled; refresh stays enabled.
        assert window.new_folder_action.isEnabled() is False
        assert window.paste_action.isEnabled() is False
        assert window.up_action.isEnabled() is False
        assert window.cut_action.isEnabled() is False
        assert window.rename_action.isEnabled() is False
        assert window.delete_action.isEnabled() is False
        assert window.refresh_action.isEnabled() is True
        assert window.go_up() is False
    finally:
        window.close()
        qapp.processEvents()


def test_recent_files_newest_first_limit_50_dedup_and_column_header(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        created: list[Path] = []
        base_time = datetime(2026, 5, 1, 10, 0, tzinfo=timezone.utc)
        for i in range(55):
            fpath = dir_a / f"file_{i:02d}.txt"
            fpath.write_text(f"item {i}", encoding="utf-8")
            created.append(fpath)
            ts = (base_time + timedelta(minutes=i)).isoformat()
            _insert_recent(db, fpath, ts)

        assert window.show_recent_files() is True
        qapp.processEvents()

        # Header switched to Last Opened cleanly.
        assert (
            window.table_model.headerData(3, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
            == "Last Opened"
        )
        # Capped at 50 and ordered newest first.
        names = _proxy_names(window)
        assert len(names) == 50
        assert names[0] == "file_54.txt"
        assert names[-1] == "file_05.txt"

        # Insert Windows case-variant paths for existing files with newer timestamps;
        # deduplication still preserves a full 50-entry window from recent history.
        variant = Path(str(created[50]).upper())
        _insert_recent(db, variant, (base_time + timedelta(minutes=99)).isoformat())
        variant2 = Path(str(created[49]).upper())
        _insert_recent(db, variant2, (base_time + timedelta(minutes=98)).isoformat())
        window.refresh()
        qapp.processEvents()

        dedup_names = _proxy_names(window)
        assert len(dedup_names) == 50
        assert dedup_names[0].lower() == "file_50.txt"
        assert dedup_names[1].lower() == "file_49.txt"
        assert sum(1 for n in dedup_names if n.lower() == "file_50.txt") == 1
        assert dedup_names[2] == "file_54.txt"

        # Returning to a directory restores Date Modified header and sorting.
        assert window.navigate_to(dir_a) is True
        assert (
            window.table_model.headerData(3, Qt.Orientation.Horizontal, Qt.ItemDataRole.DisplayRole)
            == "Date Modified"
        )
    finally:
        window.close()
        qapp.processEvents()


def test_recent_files_uses_bounded_stat_never_calls_scandir(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        target = dir_a / "bounded.txt"
        target.write_text("hello", encoding="utf-8")
        db.add_recent_file(target)

        scandir_calls: list[object] = []

        def _fail_scandir(path: object = ".") -> object:
            scandir_calls.append(path)
            raise AssertionError("os.scandir must not be called when loading Recent Files")

        monkeypatch.setattr(os, "scandir", _fail_scandir)
        assert window.show_recent_files() is True
        window.refresh()
        assert scandir_calls == []
        assert _proxy_names(window) == ["bounded.txt"]
    finally:
        window.close()
        qapp.processEvents()


def test_empty_recent_files_displays_dedicated_empty_state(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, _dir_a, _dir_b = _make_window(tmp_path)
    try:
        assert window.show_recent_files() is True
        assert window.view_stack.currentWidget() is window.empty_state
        assert "No recent files" in window.empty_state._title_label.text()
        assert "Recent Files: 0" in window.statusBar().currentMessage()
    finally:
        window.close()
        qapp.processEvents()


def test_opening_recent_file_updates_timestamp_order_and_refresh(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    opened: list[str] = []
    window, db, dir_a, _dir_b = _make_window(tmp_path, open_file_fn=opened.append)
    try:
        older = dir_a / "older.txt"
        newer = dir_a / "newer.txt"
        older.write_text("old", encoding="utf-8")
        newer.write_text("new", encoding="utf-8")

        _insert_recent(db, older, "2026-01-01T10:00:00+00:00")
        _insert_recent(db, newer, "2026-01-02T10:00:00+00:00")

        assert window.show_recent_files() is True
        assert _proxy_names(window) == ["newer.txt", "older.txt"]

        # Select older.txt (row 1) and activate it.
        _select_proxy_row(window, 1)
        window.open_selected()
        qapp.processEvents()

        assert opened == [str(older)]
        assert _proxy_names(window) == ["older.txt", "newer.txt"]
    finally:
        window.close()
        qapp.processEvents()


def test_open_file_location_navigates_and_handles_missing_parent(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, dir_b = _make_window(tmp_path)
    try:
        item_b = dir_b / "located.txt"
        item_b.write_text("locate me", encoding="utf-8")
        missing_parent_item = tmp_path / "VanishedDir" / "ghost.txt"

        _insert_recent(db, item_b, "2026-02-02T10:00:00+00:00")
        _insert_recent(db, missing_parent_item, "2026-02-01T10:00:00+00:00")

        assert window.show_recent_files() is True

        # Row 0 is item_b -> Open File Location goes to dir_b and selects located.txt.
        _select_proxy_row(window, 0)
        assert window.open_recent_containing_folder() is True
        assert window.location_mode == "directory"
        assert window.current_path == dir_b
        assert [e.name for e in window.file_view.selected_entries()] == ["located.txt"]

        # Go back to Recent Files, select missing parent item -> fails gracefully.
        assert window.go_back() is True
        assert window.location_mode == "recent"
        _select_proxy_row(window, 1)
        assert window.open_recent_containing_folder() is False
        assert window.location_mode == "recent"
        assert window.notice_banner.isVisible() is True
    finally:
        window.close()
        qapp.processEvents()


def test_missing_broken_symlink_and_inaccessible_entries_remain_visible_without_auto_delete(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        missing_file = dir_a / "deleted_on_disk.txt"
        broken_link = dir_a / "broken_link.txt"
        denied_drive_file = Path("Z:/Inaccessible/secret.docx")
        unmounted_drive_file = Path("Y:/Offline/archive.zip")

        _insert_recent(db, missing_file, "2026-03-04T10:00:00+00:00")
        _insert_recent(db, broken_link, "2026-03-03T10:00:00+00:00")
        _insert_recent(db, denied_drive_file, "2026-03-02T10:00:00+00:00")
        _insert_recent(db, unmounted_drive_file, "2026-03-01T10:00:00+00:00")

        orig_lstat = os.lstat
        orig_stat = os.stat

        def _fake_lstat(path: object, *args: object, **kwargs: object) -> object:
            s = str(path)
            if s.endswith("broken_link.txt"):
                return types.SimpleNamespace(
                    st_mode=stat.S_IFLNK | 0o777,
                    st_size=0,
                    st_mtime=0.0,
                    st_file_attributes=0,
                )
            if "Inaccessible" in s:
                raise PermissionError("Access is denied")
            if "Offline" in s:
                raise OSError("The system cannot find the drive specified")
            return orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

        def _fake_stat(path: object, *args: object, **kwargs: object) -> object:
            if str(path).endswith("broken_link.txt"):
                raise FileNotFoundError("Broken symlink target missing")
            return orig_stat(path, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(os, "lstat", _fake_lstat)
        monkeypatch.setattr(os, "stat", _fake_stat)

        assert window.show_recent_files() is True
        qapp.processEvents()

        names = _proxy_names(window)
        assert names == ["deleted_on_disk.txt", "broken_link.txt", "secret.docx", "archive.zip"]
        # Entries must NOT be auto-deleted from SQLite.
        assert len(db.get_recent_files(limit=10)) == 4

        broken_entry = window._proxy_model.entry_at_proxy_index(window._proxy_model.index(1, 0))
        assert broken_entry is not None
        assert broken_entry.is_symlink is True
        assert broken_entry.metadata_error is not None

        # Unavailable styling and DetailsPanel handling.
        for row in range(4):
            idx = window._proxy_model.index(row, 1)
            assert "Unavailable" in str(idx.data(Qt.ItemDataRole.DisplayRole))
            fg = idx.data(Qt.ItemDataRole.ForegroundRole)
            assert fg is not None

        _select_proxy_row(window, 0)
        qapp.processEvents()
        assert window.details_panel.preview_widget.current_state() == "empty"
        assert window.details_panel.displayed_fields()["warning"] != ""
    finally:
        window.close()
        qapp.processEvents()


def test_remove_and_clear_recent_history_only_modify_sqlite_never_delete_disk_files(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    confirm_answers = [False, True]
    window, db, dir_a, _dir_b = _make_window(
        tmp_path,
        confirm_clear_recent_fn=lambda _parent: confirm_answers.pop(0),
    )
    try:
        keep_me = dir_a / "keep_a.txt"
        remove_me = dir_a / "remove_b.txt"
        keep_me.write_text("A", encoding="utf-8")
        remove_me.write_text("B", encoding="utf-8")

        _insert_recent(db, keep_me, "2026-04-01T10:00:00+00:00")
        _insert_recent(db, remove_me, "2026-04-02T10:00:00+00:00")
        assert window.show_recent_files() is True

        # Select remove_b.txt (row 0) and remove from Recent -> disk file untouched!
        _select_proxy_row(window, 0)
        removed = window.remove_recent_selected()
        assert removed >= 1
        assert remove_me.exists() is True
        assert _proxy_names(window) == ["keep_a.txt"]

        # Cancel clear -> keep_a.txt remains in history.
        assert window.clear_recent_history() is False
        assert _proxy_names(window) == ["keep_a.txt"]

        # Accept clear -> SQLite cleared, empty state shown, disk file still intact.
        assert window.clear_recent_history() is True
        assert keep_me.exists() is True
        assert db.get_recent_files(limit=10) == []
        assert window.view_stack.currentWidget() is window.empty_state
        assert "No recent files" in window.empty_state._title_label.text()
    finally:
        window.close()
        qapp.processEvents()


def test_recent_context_menu_excludes_destructive_filesystem_actions(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        sample = dir_a / "menu_item.txt"
        sample.write_text("menu", encoding="utf-8")
        db.add_recent_file(sample)
        assert window.show_recent_files() is True

        _select_proxy_row(window, 0)
        item_menu = window.build_context_menu(has_item=True)
        item_labels = [a.text() for a in item_menu.actions() if not a.isSeparator()]
        assert "Open" in item_labels
        assert "Open File Location" in item_labels
        assert "Remove from Recent" in item_labels
        assert "Clear Recent History" in item_labels
        assert "Copy" in item_labels
        assert "Properties / Details" in item_labels
        assert "Delete" not in item_labels
        assert "Cut" not in item_labels
        assert "Rename" not in item_labels
        assert "New Folder" not in item_labels
        assert "Paste" not in item_labels
        item_menu.deleteLater()

        empty_menu = window.build_context_menu(has_item=False)
        empty_labels = [a.text() for a in empty_menu.actions() if not a.isSeparator()]
        assert empty_labels == ["Refresh", "Clear Recent History"]
        empty_menu.deleteLater()
    finally:
        window.close()
        qapp.processEvents()


def test_back_forward_history_navigation_across_directories_and_recent(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, dir_b = _make_window(tmp_path)
    try:
        assert window.show_recent_files() is True
        assert window.navigate_to(dir_b) is True
        assert window.current_path == dir_b

        assert window.go_back() is True
        assert window.location_mode == "recent"
        assert window.current_path is None
        assert window.sidebar.recent_button.isChecked() is True

        assert window.go_back() is True
        assert window.location_mode == "directory"
        assert window.current_path == dir_a

        assert window.go_forward() is True
        assert window.location_mode == "recent"
        assert window.current_path is None

        assert window.go_forward() is True
        assert window.location_mode == "directory"
        assert window.current_path == dir_b

        # Repeated Recent Files clicks keep checked state and do not duplicate history entries.
        window.sidebar.recent_button.click()
        qapp.processEvents()
        assert window.sidebar.recent_button.isChecked() is True
        history_len_after_first = len(window._history)
        window.sidebar.recent_button.click()
        qapp.processEvents()
        assert window.sidebar.recent_button.isChecked() is True
        assert len(window._history) == history_len_after_first

        # Stepping back to dir_b and navigating to a new dir_c truncates forward history.
        assert window.go_back() is True
        assert window.current_path == dir_b
        assert window.forward_action.isEnabled() is True

        dir_c = tmp_path / "FolderC"
        dir_c.mkdir()
        assert window.navigate_to(dir_c) is True
        assert window.forward_action.isEnabled() is False
        assert window.go_forward() is False
        assert window.go_back() is True
        assert window.current_path == dir_b
    finally:
        window.close()
        qapp.processEvents()


def test_list_grid_search_sort_and_details_preview_in_recent_mode(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        alpha = dir_a / "alpha_notes.txt"
        beta_img = dir_a / "beta_photo.png"
        alpha.write_text("hello recent text preview", encoding="utf-8")

        img = QImage(160, 90, QImage.Format.Format_RGBA8888)
        img.fill(QColor("#16a34a"))
        assert img.save(str(beta_img), "PNG") is True

        _insert_recent(db, alpha, "2026-04-10T10:00:00+00:00")
        _insert_recent(db, beta_img, "2026-04-11T10:00:00+00:00")

        assert window.show_recent_files() is True
        assert _proxy_names(window) == ["beta_photo.png", "alpha_notes.txt"]

        # Select alpha_notes.txt in List view, switch to Grid -> selection stays intact;
        # live search works while Grid view is active; then switch back to List.
        _select_proxy_row(window, 1)
        window.set_view_mode("grid", persist=False)
        assert window.view_stack.currentWidget() is window.grid_view
        assert window.location_mode == "recent"
        assert [e.name for e in window.grid_view.selected_entries()] == ["alpha_notes.txt"]

        window.search_input.setText("alpha")
        qapp.processEvents()
        assert window.view_stack.currentWidget() is window.grid_view
        assert _proxy_names(window) == ["alpha_notes.txt"]
        assert [e.name for e in window.grid_view.selected_entries()] == ["alpha_notes.txt"]

        window.clear_search()
        assert _proxy_names(window) == ["beta_photo.png", "alpha_notes.txt"]

        window.set_view_mode("list", persist=False)
        assert window.view_stack.currentWidget() is window.file_view
        assert [e.name for e in window.file_view.selected_entries()] == ["alpha_notes.txt"]

        # Selected alpha_notes.txt -> DetailsPanel shows text preview.
        _select_proxy_row(window, 1)
        _wait_for_preview(window, qapp)
        assert window.details_panel.preview_widget.current_state() == "text"
        assert "hello recent text preview" in window.details_panel.preview_widget._text_edit.toPlainText()

        # In-memory live search filter & clear.
        window.search_input.setText("beta")
        qapp.processEvents()
        assert _proxy_names(window) == ["beta_photo.png"]

        window.search_input.setText("zzzz_missing")
        qapp.processEvents()
        assert window.view_stack.currentWidget() is window.empty_state

        window.clear_search()
        assert _proxy_names(window) == ["beta_photo.png", "alpha_notes.txt"]

        # Sorting by Name ascending reorders cleanly.
        window.file_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        assert _proxy_names(window) == ["alpha_notes.txt", "beta_photo.png"]
    finally:
        window.close()
        qapp.processEvents()


def test_recent_files_handles_database_errors_gracefully(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        sample = dir_a / "db_err.txt"
        sample.write_text("ok", encoding="utf-8")
        db.add_recent_file(sample)

        def _raise_get(*_args: object, **_kwargs: object) -> list[RecentFileRecord]:
            raise DatabaseError("simulated read failure")

        monkeypatch.setattr(db, "get_recent_files", _raise_get)
        assert window.show_recent_files() is True
        assert window.location_mode == "recent"
        assert window.notice_banner.isVisible() is True
        assert "simulated read failure" in window.notice_label.text()
    finally:
        window.close()
        qapp.processEvents()


def test_recent_files_handles_database_errors_on_remove_and_clear(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, db, dir_a, _dir_b = _make_window(
        tmp_path,
        confirm_clear_recent_fn=lambda _parent: True,
    )
    try:
        sample = dir_a / "db_rw_err.txt"
        sample.write_text("ok", encoding="utf-8")
        db.add_recent_file(sample)
        assert window.show_recent_files() is True

        def _raise_remove(_path: Path | str) -> None:
            raise DatabaseError("simulated remove failure")

        def _raise_clear() -> None:
            raise DatabaseError("simulated clear failure")

        monkeypatch.setattr(db, "remove_recent_file", _raise_remove)
        monkeypatch.setattr(db, "clear_recent_files", _raise_clear)

        _select_proxy_row(window, 0)
        assert window.remove_recent_selected() == 0
        assert window.notice_banner.isVisible() is True
        assert "simulated remove failure" in window.notice_label.text()

        assert window.clear_recent_history() is False
        assert window.notice_banner.isVisible() is True
        assert "simulated clear failure" in window.notice_label.text()
    finally:
        window.close()
        qapp.processEvents()


def test_directory_sort_restored_after_returning_from_recent_mode(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        small = dir_a / "a_small.txt"
        large = dir_a / "b_large.txt"
        small.write_text("tiny", encoding="utf-8")
        large.write_text("X" * 2048, encoding="utf-8")

        window.refresh()
        window.file_view.sortByColumn(2, Qt.SortOrder.DescendingOrder)
        assert _proxy_names(window) == ["b_large.txt", "a_small.txt"]

        _insert_recent(db, small, "2026-04-02T10:00:00+00:00")
        _insert_recent(db, large, "2026-04-01T10:00:00+00:00")

        assert window.show_recent_files() is True
        assert _proxy_names(window) == ["a_small.txt", "b_large.txt"]

        window.file_view.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        assert window.navigate_to(dir_a) is True

        header = window.file_view.horizontalHeader()
        assert header.sortIndicatorSection() == 2
        assert header.sortIndicatorOrder() == Qt.SortOrder.DescendingOrder
        assert _proxy_names(window) == ["b_large.txt", "a_small.txt"]
    finally:
        window.close()
        qapp.processEvents()


def test_direct_destructive_slot_calls_blocked_in_recent_mode(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        sample = dir_a / "guarded.txt"
        sample.write_text("keep", encoding="utf-8")
        db.add_recent_file(sample)
        assert window.show_recent_files() is True
        _select_proxy_row(window, 0)

        called: list[str] = []
        monkeypatch.setattr(
            window.actions_controller,
            "cut_items",
            lambda *_a, **_kw: called.append("cut"),
        )
        monkeypatch.setattr(
            window.actions_controller,
            "rename_entry",
            lambda *_a, **_kw: called.append("rename"),
        )
        monkeypatch.setattr(
            window.actions_controller,
            "delete_entries",
            lambda *_a, **_kw: called.append("delete"),
        )

        window.cut_selected()
        window.rename_selected()
        window.delete_selected()
        assert called == []
        assert sample.exists() is True
    finally:
        window.close()
        qapp.processEvents()


def test_invalid_mtime_timestamp_does_not_crash_recent_files_loading(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    window, db, dir_a, _dir_b = _make_window(tmp_path)
    try:
        bad_ts_file = dir_a / "extreme_mtime.txt"
        bad_ts_file.write_text("data", encoding="utf-8")
        db.add_recent_file(bad_ts_file)

        orig_lstat = os.lstat

        def _fake_lstat(path: object, *args: object, **kwargs: object) -> object:
            if str(path).endswith("extreme_mtime.txt"):
                return types.SimpleNamespace(
                    st_mode=stat.S_IFREG | 0o644,
                    st_size=4,
                    st_mtime=1e20,
                    st_file_attributes=0,
                )
            return orig_lstat(path, *args, **kwargs)  # type: ignore[arg-type]

        monkeypatch.setattr(os, "lstat", _fake_lstat)
        assert window.show_recent_files() is True
        assert _proxy_names(window) == ["extreme_mtime.txt"]

        entry = window._proxy_model.entry_at_proxy_index(window._proxy_model.index(0, 0))
        assert entry is not None
        assert entry.modified_at is None
        assert entry.metadata_error is None
    finally:
        window.close()
        qapp.processEvents()
