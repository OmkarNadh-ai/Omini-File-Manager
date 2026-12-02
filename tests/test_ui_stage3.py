"""Stage 3 GUI unit and widget integration tests."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QModelIndex, Qt
from PySide6.QtWidgets import QApplication, QPushButton

from omnifile.core import file_ops
from omnifile.core.models import DriveInfo, FileEntry, LocationEntry
from omnifile.main import create_database_manager, resolve_startup_directory
from omnifile.storage.database import DatabaseCorruptedError, DatabaseManager
from omnifile.ui.breadcrumbs import BreadcrumbBar
from omnifile.ui.file_model import ENTRY_ROLE, FileSortProxyModel, FileTableModel
from omnifile.ui.main_window import MainWindow
from omnifile.ui.sidebar import SidebarWidget


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _make_sample_locations(base: Path) -> tuple[list[LocationEntry], list[DriveInfo]]:
    home = base / "Home"
    desktop = base / "Desktop"
    docs = base / "Documents"
    downloads = base / "Downloads"
    pictures = base / "Pictures"
    for folder in (home, desktop, docs, downloads):
        folder.mkdir(parents=True, exist_ok=True)
    # Leave pictures missing to test unavailable location handling
    locations = [
        LocationEntry("Home", home, "home", exists=True),
        LocationEntry("Desktop", desktop, "desktop", exists=True),
        LocationEntry("Documents", docs, "documents", exists=True),
        LocationEntry("Downloads", downloads, "downloads", exists=True),
        LocationEntry("Pictures", pictures, "pictures", exists=False),
    ]
    drives = [
        DriveInfo("C:", Path("C:\\"), label="System", drive_type="fixed", total_bytes=1000, free_bytes=400, is_accessible=True),
        DriveInfo("Z:", Path("Z:\\"), label="", drive_type="network", is_accessible=False, error="Network offline"),
    ]
    return locations, drives


def test_file_table_model_and_sorting(qapp: QApplication, tmp_path: Path) -> None:  # noqa: ARG001
    model = FileTableModel()
    proxy = FileSortProxyModel()
    proxy.setSourceModel(model)

    entries = [
        FileEntry(
            name="zeta.txt",
            path=tmp_path / "zeta.txt",
            is_dir=False,
            extension=".txt",
            size_bytes=2048,
            modified_at=datetime(2026, 5, 1, 10, 30),
        ),
        FileEntry(
            name="AlphaFolder",
            path=tmp_path / "AlphaFolder",
            is_dir=True,
            modified_at=datetime(2026, 5, 2, 12, 0),
        ),
        FileEntry(
            name="broken_meta.bin",
            path=tmp_path / "broken_meta.bin",
            is_dir=False,
            extension=".bin",
            size_bytes=None,
            modified_at=None,
        ),
    ]
    model.set_entries(entries)

    assert model.rowCount() == 3
    assert model.columnCount() == 4
    assert [
        model.headerData(col, Qt.Orientation.Horizontal) for col in range(4)
    ] == ["Name", "Type", "Size", "Date Modified"]

    proxy.sort(0, Qt.SortOrder.AscendingOrder)
    sorted_names = [
        proxy.data(proxy.index(row, 0), Qt.ItemDataRole.DisplayRole)
        for row in range(proxy.rowCount())
    ]
    assert sorted_names == ["AlphaFolder", "broken_meta.bin", "zeta.txt"]

    # Check formatted columns for zeta.txt (row 2 after sort)
    assert proxy.data(proxy.index(2, 1)) == "Text Document"
    assert proxy.data(proxy.index(2, 2)) == "2.0 KB"
    assert proxy.data(proxy.index(2, 3)) == "2026-05-01 10:30"

    # Check unavailable metadata fallback for broken_meta.bin (row 1)
    assert proxy.data(proxy.index(1, 2)) == "--"
    assert proxy.data(proxy.index(1, 3)) == "--"
    assert isinstance(proxy.data(proxy.index(0, 0), ENTRY_ROLE), FileEntry)


def test_sidebar_population_and_highlight(qapp: QApplication, tmp_path: Path) -> None:  # noqa: ARG001
    locations, drives = _make_sample_locations(tmp_path)
    sidebar = SidebarWidget(
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
    )
    assert sidebar.item_count() == 7  # 5 locations + 2 drives

    clicked: list[Path] = []
    sidebar.location_selected.connect(clicked.append)

    docs_path = locations[2].path
    sidebar.highlight_path(docs_path)
    current = sidebar._tree.currentItem()  # noqa: SLF001
    assert current is not None
    assert current.text(0) == "Documents"
    assert clicked == []  # highlight_path must not emit navigation signal

    # Unavailable location is still safely displayed
    pics_item = sidebar._tree.topLevelItem(0).child(4)  # noqa: SLF001
    assert "Unavailable" in pics_item.text(0)

    drive_z = sidebar._tree.topLevelItem(1).child(1)  # noqa: SLF001
    assert "Unavailable" in drive_z.text(0)
    sidebar.close()


def test_breadcrumb_updates_and_parent_navigation(qapp: QApplication, tmp_path: Path) -> None:  # noqa: ARG001
    target = tmp_path / "projects" / "omnifile"
    target.mkdir(parents=True)

    bar = BreadcrumbBar()
    bar.set_path(target)

    segments = bar.segments()
    assert segments[-1] == ("omnifile", target)
    assert segments[-2] == ("projects", tmp_path / "projects")

    selected: list[Path] = []
    bar.path_selected.connect(selected.append)

    buttons = bar._trail_container.findChildren(QPushButton)  # noqa: SLF001
    projects_btn = next(btn for btn in buttons if btn.text() == "projects")
    projects_btn.click()

    assert selected == [tmp_path / "projects"]
    bar.close()


def test_main_window_navigation_history_and_errors(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch  # noqa: ARG001
) -> None:
    locations, drives = _make_sample_locations(tmp_path)
    home = locations[0].path
    docs = locations[2].path
    sub = docs / "Reports"
    sub.mkdir()
    (sub / "summary.txt").write_text("hello", encoding="utf-8")
    (docs / "readme.md").write_text("# Doc", encoding="utf-8")

    db = DatabaseManager(tmp_path / "state" / "omnifile.db")
    window = MainWindow(
        db=db,
        initial_dir=docs,
        locations_provider=lambda: locations,
        drives_provider=lambda: drives,
    )
    window.show()
    qapp.processEvents()

    assert window.windowTitle() == "OmniFile Manager"
    assert window.current_path == docs
    assert window.back_action.isEnabled() is False
    assert window.forward_action.isEnabled() is False
    assert window.up_action.isEnabled() is True
    assert window.table_model.rowCount() == 2

    # Open subfolder via list view double-click handler
    reports_index = window._proxy_model.index(0, 0)  # noqa: SLF001
    window.file_view.doubleClicked.emit(reports_index)
    assert window.current_path == sub
    assert window.back_action.isEnabled() is True
    assert window.breadcrumbs.current_path() == sub
    assert window.table_model.rowCount() == 1

    # Go back
    assert window.go_back() is True
    assert window.current_path == docs
    assert window.forward_action.isEnabled() is True

    # Go forward
    assert window.go_forward() is True
    assert window.current_path == sub

    # Go up to parent
    assert window.go_up() is True
    assert window.current_path == docs

    # Invalid path shows inline banner and preserves current directory
    missing = tmp_path / "does_not_exist"
    assert window.navigate_to(missing) is False
    assert window.current_path == docs
    assert window.notice_banner.isVisible() is True
    assert "Cannot open" in window.notice_label.text()

    # PermissionError on folder listing handled gracefully
    real_scandir = file_ops.os.scandir

    def deny_sub(path):
        if Path(path) == sub:
            raise PermissionError("Access denied")
        return real_scandir(path)

    monkeypatch.setattr(file_ops.os, "scandir", deny_sub)
    assert window.navigate_to(sub) is False
    assert window.current_path == docs
    assert "Permission denied" in window.notice_label.text()

    window.refresh()
    assert window.current_path == docs

    # Breadcrumb click navigates to parent directory
    buttons = window.breadcrumbs._trail_container.findChildren(QPushButton)  # noqa: SLF001
    home_parent_btn = next(btn for btn in buttons if btn.text() == tmp_path.name)
    home_parent_btn.click()
    assert window.current_path == tmp_path

    # Sidebar signal navigates to Home
    window.sidebar.location_selected.emit(home)
    assert window.current_path == home
    assert window.sidebar._tree.currentItem().text(0) == "Home"  # noqa: SLF001
    window.close()


def test_startup_helpers_handle_db_errors_and_missing_last_dir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db = DatabaseManager(tmp_path / "app.db")
    db.set_preference("last_directory", str(tmp_path / "deleted_folder"))
    assert resolve_startup_directory(db) == Path.home()

    valid_dir = tmp_path / "valid_start"
    valid_dir.mkdir()
    db.set_preference("last_directory", str(valid_dir))
    assert resolve_startup_directory(db) == valid_dir

    def raise_corrupt():
        raise DatabaseCorruptedError("corrupt db")

    monkeypatch.setattr("omnifile.main.DatabaseManager", raise_corrupt)
    mgr, warning = create_database_manager()
    assert mgr is None
    assert warning is not None and "corrupt db" in warning
