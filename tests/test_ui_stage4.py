"""Stage 4 GUI tests for Grid View, Live Search, and Details Panel."""

from __future__ import annotations

import os
import stat
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QItemSelectionModel, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from omnifile.core import file_ops
from omnifile.core.models import DriveInfo, FileEntry, LocationEntry
from omnifile.storage.database import DatabaseManager
from omnifile.ui import details_panel as details_panel_mod
from omnifile.ui.details_panel import DetailsPanel
from omnifile.ui.main_window import MainWindow


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _build_workspace(base: Path) -> tuple[Path, Path, list[LocationEntry], list[DriveInfo]]:
    docs = base / "Documents"
    reports = docs / "Reports"
    notes_dir = docs / "Notes"
    reports.mkdir(parents=True)
    notes_dir.mkdir()
    (reports / "q1.txt").write_text("q1", encoding="utf-8")
    (docs / "annual_report.pdf").write_bytes(b"%PDF-1.4\n" + b"x" * 2040)
    (docs / "todo.txt").write_text("buy milk", encoding="utf-8")

    home = base / "Home"
    home.mkdir()

    locations = [
        LocationEntry("Home", home, "home", exists=True),
        LocationEntry("Desktop", base / "Desktop", "desktop", exists=False),
        LocationEntry("Documents", docs, "documents", exists=True),
        LocationEntry("Downloads", base / "Downloads", "downloads", exists=False),
        LocationEntry("Pictures", base / "Pictures", "pictures", exists=False),
    ]
    drives = [
        DriveInfo("C:", Path("C:\\"), label="System", drive_type="fixed", is_accessible=True),
    ]
    return docs, reports, locations, drives


def test_list_and_grid_views_activation_and_selection_sync(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(os, "startfile", lambda _p: None, raising=False)
    docs, reports, locations, drives = _build_workspace(tmp_path)
    db = DatabaseManager(tmp_path / "state" / "omnifile.db")

    window = MainWindow(
        db=db,
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.show()
    qapp.processEvents()

    # Initial List View displays all 4 items (Notes, Reports, annual_report.pdf, todo.txt)
    assert window.view_mode == "list"
    assert window.view_stack.currentWidget() is window.file_view
    assert window.file_view.model().rowCount() == 4
    assert window.grid_view.model() is window.file_view.model()

    # Select row 2 (annual_report.pdf) in List View, switch to Grid View without disk rescan
    scandir_calls = 0
    real_scandir = file_ops.os.scandir

    def count_scandir(path):
        nonlocal scandir_calls
        scandir_calls += 1
        return real_scandir(path)

    monkeypatch.setattr(file_ops.os, "scandir", count_scandir)

    pdf_idx = window._proxy_model.index(2, 0)  # noqa: SLF001
    window.file_view.selectionModel().select(
        pdf_idx,
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    assert [e.name for e in window.file_view.selected_entries()] == ["annual_report.pdf"]

    window.grid_view_action.trigger()
    qapp.processEvents()
    assert window.view_mode == "grid"
    assert window.view_stack.currentWidget() is window.grid_view
    assert window.current_path == docs
    assert scandir_calls == 0
    assert window.grid_view.model().rowCount() == 4
    assert [e.name for e in window.grid_view.selected_entries()] == ["annual_report.pdf"]
    assert db.load_preferences().view_mode == "grid"

    # Double-clicking a file in Grid View keeps Stage 3 non-navigating behavior
    window.grid_view.doubleClicked.emit(pdf_idx)
    assert window.current_path == docs
    assert "annual_report.pdf" in window.statusBar().currentMessage()

    # Select Reports folder (row 1) in Grid View, switch to List View, verify selection sync
    reports_idx = window._proxy_model.index(1, 0)  # noqa: SLF001
    window.grid_view.selectionModel().select(
        reports_idx,
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    window.list_view_action.trigger()
    qapp.processEvents()
    assert window.view_stack.currentWidget() is window.file_view
    assert [e.name for e in window.file_view.selected_entries()] == ["Reports"]

    # Folder activation works in List View and Grid View
    window.file_view.doubleClicked.emit(reports_idx)
    assert window.current_path == reports
    assert window.go_back() is True
    assert window.current_path == docs

    window.set_view_mode("grid")
    reports_idx_again = window._proxy_model.index(1, 0)  # noqa: SLF001
    window.grid_view.doubleClicked.emit(reports_idx_again)
    assert window.current_path == reports
    window.close()


def test_live_search_filtering_in_both_views_and_directory_reset(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs, reports, locations, drives = _build_workspace(tmp_path)
    window = MainWindow(
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=40,
    )
    window.show()
    qapp.processEvents()

    # Spy on os.scandir to guarantee keystrokes never rescan the disk
    scandir_calls = 0
    real_scandir = file_ops.os.scandir

    def count_scandir(path):
        nonlocal scandir_calls
        scandir_calls += 1
        return real_scandir(path)

    monkeypatch.setattr(file_ops.os, "scandir", count_scandir)

    # Case-insensitive search matches both folder "Reports" and file "annual_report.pdf"
    window.search_input.setText("REPORT")
    QTest.qWait(90)
    qapp.processEvents()

    assert scandir_calls == 0
    assert window.clear_search_button.isEnabled() is True
    visible_names = [
        window._proxy_model.data(window._proxy_model.index(row, 0))  # noqa: SLF001
        for row in range(window._proxy_model.rowCount())  # noqa: SLF001
    ]
    assert visible_names == ["Reports", "annual_report.pdf"]
    assert window.view_stack.currentWidget() is window.file_view

    # Switching to Grid View preserves filtered results
    window.set_view_mode("grid")
    assert window.view_stack.currentWidget() is window.grid_view
    assert window.grid_view.model().rowCount() == 2

    # No-results shows empty state
    window.search_input.setText("nonexistent_xyz")
    window.search_input.returnPressed.emit()
    qapp.processEvents()
    assert window._proxy_model.rowCount() == 0  # noqa: SLF001
    assert window.view_stack.currentWidget() is window.empty_state

    # Clearing search restores all 4 items in the active Grid View
    window.clear_search_button.click()
    qapp.processEvents()
    assert window.search_input.text() == ""
    assert window.clear_search_button.isEnabled() is False
    assert window.grid_view.model().rowCount() == 4
    assert window.view_stack.currentWidget() is window.grid_view

    # Changing directories resets active search
    window.search_input.setText("todo")
    window.search_input.returnPressed.emit()
    assert window._proxy_model.rowCount() == 1  # noqa: SLF001

    assert window.navigate_to(reports) is True
    assert window.search_input.text() == ""
    assert window._proxy_model.search_query() == ""  # noqa: SLF001
    assert window._proxy_model.rowCount() == 1  # q1.txt in Reports  # noqa: SLF001
    window.close()


def test_details_panel_selection_folder_no_scan_and_unavailable_file(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    docs, reports, locations, drives = _build_workspace(tmp_path)
    window = MainWindow(
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.show()
    qapp.processEvents()

    # Initially nothing selected -> placeholder shown
    assert window.details_panel.is_showing_placeholder() is True

    # Select a file in List View
    pdf_idx = window._proxy_model.index(2, 0)  # noqa: SLF001
    window.file_view.selectionModel().select(
        pdf_idx,
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    qapp.processEvents()
    assert window.details_panel.is_showing_placeholder() is False
    fields = window.details_panel.displayed_fields()
    assert fields["name"] == "annual_report.pdf"
    assert fields["type"] == "PDF Document"
    assert fields["size"] == "2.0 KB"
    assert fields["modified"] != "--"
    assert str(docs / "annual_report.pdf") == fields["location"]
    assert fields["warning"] == ""

    # Switch to Grid View and select Reports folder without recursive scanning
    window.set_view_mode("grid")
    scandir_calls = 0
    real_scandir = file_ops.os.scandir

    def count_scandir(path):
        nonlocal scandir_calls
        scandir_calls += 1
        return real_scandir(path)

    monkeypatch.setattr(file_ops.os, "scandir", count_scandir)

    reports_idx = window._proxy_model.index(1, 0)  # noqa: SLF001
    window.grid_view.selectionModel().select(
        reports_idx,
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    qapp.processEvents()
    assert scandir_calls == 0
    folder_fields = window.details_panel.displayed_fields()
    assert folder_fields["name"] == "Reports"
    assert folder_fields["type"] == "Folder"
    assert "Folder" in folder_fields["size"]
    assert str(reports) == folder_fields["location"]

    # Clearing selection restores placeholder
    window.grid_view.selectionModel().clearSelection()
    qapp.processEvents()
    assert window.details_panel.is_showing_placeholder() is True
    window.close()

    # Standalone DetailsPanel handles missing / permission-denied files gracefully
    panel = DetailsPanel()
    panel.show()
    missing_entry = FileEntry(
        name="ghost.txt",
        path=tmp_path / "ghost.txt",
        is_dir=False,
        extension=".txt",
        size_bytes=None,
        modified_at=datetime(2026, 5, 1, 9, 0),
        metadata_error="Permission denied",
    )
    panel.show_selection([missing_entry])
    missing_fields = panel.displayed_fields()
    assert missing_fields["name"] == "ghost.txt"
    assert missing_fields["size"] == "--"
    assert "Permission denied" in missing_fields["warning"]

    deleted_entry = FileEntry(
        name="deleted.txt",
        path=tmp_path / "deleted.txt",
        is_dir=False,
        extension=".txt",
        size_bytes=128,
        modified_at=None,
    )
    panel.show_selection([deleted_entry])
    deleted_fields = panel.displayed_fields()
    assert "no longer available" in deleted_fields["warning"]
    panel.close()


def test_pending_search_empty_dir_and_empty_state_clear_button(
    qapp: QApplication, tmp_path: Path
) -> None:
    docs, _reports, locations, drives = _build_workspace(tmp_path)
    empty_dir = tmp_path / "EmptyFolder"
    empty_dir.mkdir()

    window = MainWindow(
        initial_dir=empty_dir,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=150,
    )
    window.show()
    qapp.processEvents()

    # Empty folder shows empty-directory placeholder
    assert window.view_stack.currentWidget() is window.empty_state
    assert window.empty_state._title_label.text() == "This folder is empty"  # noqa: SLF001
    assert window.empty_state._clear_button.isVisible() is False  # noqa: SLF001

    # Pending debounced text must NOT prematurely show "No matching items found"
    window.search_input.setText("nonexistent")
    window.set_view_mode("grid")
    qapp.processEvents()
    assert window._proxy_model.raw_search_query() == ""  # noqa: SLF001
    assert window.empty_state._title_label.text() == "This folder is empty"  # noqa: SLF001
    assert window.empty_state._clear_button.isVisible() is False  # noqa: SLF001

    # Once debounce fires, empty state updates to no-matching-results
    QTest.qWait(220)
    qapp.processEvents()
    assert window._proxy_model.raw_search_query() == "nonexistent"  # noqa: SLF001
    assert window.empty_state._title_label.text() == "No matching items found"  # noqa: SLF001
    assert window.empty_state._clear_button.isVisible() is True  # noqa: SLF001

    # In populated directory, clicking EmptyState's Clear Search button restores full listing
    assert window.navigate_to(docs) is True
    window.search_input.setText("no_match_zzz")
    window.search_input.returnPressed.emit()
    qapp.processEvents()
    assert window.view_stack.currentWidget() is window.empty_state
    assert window.empty_state._clear_button.isVisible() is True  # noqa: SLF001

    window.empty_state._clear_button.click()  # noqa: SLF001
    qapp.processEvents()
    assert window.search_input.text() == ""
    assert window.view_stack.currentWidget() is window.grid_view
    assert window.grid_view.model().rowCount() == 4
    window.close()


def test_view_switch_scrolls_selected_item_into_view_and_handles_no_selection(
    qapp: QApplication, tmp_path: Path
) -> None:
    _docs, _reports, locations, drives = _build_workspace(tmp_path)
    many_dir = tmp_path / "ManyFiles"
    many_dir.mkdir()
    for i in range(60):
        (many_dir / f"item_{i:02d}.txt").write_text("x", encoding="utf-8")

    window = MainWindow(
        initial_dir=many_dir,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
        search_debounce_ms=0,
    )
    window.resize(900, 420)
    window.show()
    qapp.processEvents()

    # No-selection switch stays safe
    window.set_view_mode("grid")
    window.set_view_mode("list")
    qapp.processEvents()
    assert window.details_panel.is_showing_placeholder() is True

    # Select last item (off-screen in List View), switch to Grid View -> scrolled into view
    last_idx = window._proxy_model.index(59, 0)  # noqa: SLF001
    window.file_view.selectionModel().select(
        last_idx,
        QItemSelectionModel.SelectionFlag.ClearAndSelect | QItemSelectionModel.SelectionFlag.Rows,
    )
    window.set_view_mode("grid")
    qapp.processEvents()
    grid_rect = window.grid_view.visualRect(last_idx)
    assert window.grid_view.viewport().rect().intersects(grid_rect) is True

    # Select first item (off-screen at top in Grid View), switch to List View -> scrolled into view
    first_idx = window._proxy_model.index(0, 0)  # noqa: SLF001
    window.grid_view.selectionModel().select(
        first_idx,
        QItemSelectionModel.SelectionFlag.ClearAndSelect,
    )
    window.set_view_mode("list")
    qapp.processEvents()
    list_rect = window.file_view.visualRect(first_idx)
    assert window.file_view.viewport().rect().intersects(list_rect) is True
    window.close()


def test_details_panel_broken_symlink_and_inaccessible_path(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: ARG001
) -> None:
    panel = DetailsPanel()
    panel.show()

    broken_link_path = tmp_path / "broken_link.txt"
    broken_entry = FileEntry(
        name="broken_link.txt",
        path=broken_link_path,
        is_dir=False,
        extension=".txt",
        is_symlink=True,
        is_reparse_point=True,
    )

    monkeypatch.setattr(
        details_panel_mod.os,
        "lstat",
        lambda _p: SimpleNamespace(st_mode=stat.S_IFLNK | 0o777),
    )

    def missing_target(_p):
        raise FileNotFoundError("Target missing")

    monkeypatch.setattr(details_panel_mod.os, "stat", missing_target)

    panel.show_selection([broken_entry])
    fields = panel.displayed_fields()
    assert fields["name"] == "broken_link.txt"
    assert "Symbolic link target" in fields["warning"]

    def denied_lstat(_p):
        raise PermissionError("Access denied")

    monkeypatch.setattr(details_panel_mod.os, "lstat", denied_lstat)
    denied_entry = FileEntry(
        name="locked.txt",
        path=tmp_path / "locked.txt",
        is_dir=False,
        extension=".txt",
    )
    panel.show_selection([denied_entry])
    denied_fields = panel.displayed_fields()
    assert "Permission denied" in denied_fields["warning"]
    panel.close()
