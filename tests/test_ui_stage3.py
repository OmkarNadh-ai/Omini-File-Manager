"""Stage 3 GUI unit and widget integration tests."""

from __future__ import annotations

import gc
import os
import sqlite3
import weakref
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QModelIndex, Qt, qInstallMessageHandler
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QPushButton

from omnifile.core import file_ops
from omnifile.core.models import AppPreferences, DriveInfo, FileEntry, LocationEntry
from omnifile.main import (
    create_database_manager,
    initialize_startup_theme,
    load_startup_preferences,
    main as app_main,
    resolve_startup_directory,
    resolve_startup_theme,
)
from omnifile.storage.database import DatabaseCorruptedError, DatabaseManager
from omnifile.ui.theme import DARK_GLASS_TOKENS, LIGHT_TOKENS, ThemeManager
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


def test_startup_applies_saved_theme_before_show_and_handles_theme_failure(
    qapp: QApplication, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    locations, drives = _make_sample_locations(tmp_path)
    docs = locations[2].path

    # Helper to execute app_main safely in offscreen test harness without blocking event loop
    def _run_startup(db_path: Path, *, inject_theme_failure: bool = False) -> dict[str, object]:
        db_instances = 0
        real_db_cls = DatabaseManager

        class _SingleDbManager(real_db_cls):  # type: ignore[misc]
            def __init__(self, *_args, **_kwargs) -> None:
                nonlocal db_instances
                db_instances += 1
                super().__init__(db_path)

        events: list[str] = []
        observed: dict[str, object] = {}

        class _ProbeMainWindow(MainWindow):
            def __init__(self, db=None, initial_dir=None, **_kwargs) -> None:
                observed["style_class_at_init"] = qapp.style().metaObject().className()
                observed["qss_before_window"] = qapp.styleSheet()
                observed["palette_window_before_window"] = qapp.palette().window().color().name()
                events.append("window_init")
                super().__init__(
                    db=db,
                    initial_dir=initial_dir,
                    locations_provider=lambda: locations,
                    drives_provider=lambda: drives,
                )

            def show(self) -> None:
                events.append("window_show")
                observed["window"] = self
                super().show()

        orig_qss = qapp.styleSheet()
        orig_palette = qapp.palette()
        orig_font = qapp.font()
        orig_prop = getattr(qapp, "_theme_manager", None)
        real_set_style = qapp.setStyle
        style_calls: list[str] = []

        def _spy_set_style(style_arg):
            style_calls.append(str(style_arg))
            events.append(f"setStyle:{style_arg}")
            return real_set_style(style_arg)

        qt_warnings: list[str] = []
        prev_handler = qInstallMessageHandler(lambda _m, _c, msg: qt_warnings.append(str(msg)))
        try:
            monkeypatch.setattr("omnifile.main.DatabaseManager", _SingleDbManager)
            monkeypatch.setattr("omnifile.main.MainWindow", _ProbeMainWindow)
            monkeypatch.setattr(qapp, "setStyle", _spy_set_style)
            monkeypatch.setattr(qapp, "exec", lambda: 0)

            if inject_theme_failure:
                def _boom(*_args, **_kwargs):
                    raise RuntimeError("theme subsystem boom")

                monkeypatch.setattr("omnifile.main.ThemeManager", _boom)

            rc = app_main([])
            observed["rc"] = rc
            observed["db_instances"] = db_instances
            observed["style_calls"] = style_calls
            observed["events"] = events
            tm = getattr(qapp, "_theme_manager", None)
            observed["theme_name_after_main"] = tm.theme_name() if isinstance(tm, ThemeManager) else None
            observed["theme_parent_is_app"] = (tm.parent() is qapp) if isinstance(tm, ThemeManager) else False
            tm_ref = weakref.ref(tm) if tm is not None else None
            del tm
            gc.collect()
            observed["theme_alive_after_gc"] = tm_ref() is not None if tm_ref is not None else False
            observed["qt_warnings"] = qt_warnings

            win = observed.get("window")
            if isinstance(win, MainWindow):
                win.close()
                win.deleteLater()
                qapp.processEvents()
        finally:
            qInstallMessageHandler(prev_handler)
            qapp.setStyleSheet(orig_qss)
            qapp.setPalette(orig_palette)
            qapp.setFont(orig_font)
            if orig_prop is None and hasattr(qapp, "_theme_manager"):
                delattr(qapp, "_theme_manager")
            elif orig_prop is not None:
                setattr(qapp, "_theme_manager", orig_prop)

        return observed

    # 1. Fresh DB resolves to dark, applies DARK_GLASS_TOKENS before show, keeps ThemeManager alive
    fresh_db_path = tmp_path / "fresh_startup.db"
    fresh_obs = _run_startup(fresh_db_path)
    assert fresh_obs["rc"] == 0
    assert fresh_obs["db_instances"] == 1
    assert fresh_obs["style_calls"] == ["Fusion"]
    assert DARK_GLASS_TOKENS.canvas_base in str(fresh_obs["qss_before_window"])
    assert fresh_obs["palette_window_before_window"] == DARK_GLASS_TOKENS.canvas_base
    assert fresh_obs["events"] == ["setStyle:Fusion", "window_init", "window_show"]
    qss_warnings = [w for w in fresh_obs["qt_warnings"] if "stylesheet" in w.lower()]  # type: ignore[union-attr]
    assert qss_warnings == []
    assert fresh_obs["theme_name_after_main"] == "dark"
    assert fresh_obs["theme_parent_is_app"] is True
    assert fresh_obs["theme_alive_after_gc"] is True

    # 2. Existing saved 'light' preference stays light and renders LIGHT_TOKENS before window show
    light_db_path = tmp_path / "light_startup.db"
    light_db = DatabaseManager(light_db_path)
    light_db.save_preferences(
        AppPreferences(theme="light", last_directory=str(docs), view_mode="grid")
    )
    light_obs = _run_startup(light_db_path)
    assert light_obs["rc"] == 0
    assert light_obs["db_instances"] == 1
    assert LIGHT_TOKENS.canvas_base in str(light_obs["qss_before_window"])
    assert light_obs["palette_window_before_window"] == LIGHT_TOKENS.canvas_base
    assert light_obs["theme_name_after_main"] == "light"
    assert DatabaseManager(light_db_path).load_preferences().theme == "light"
    assert DatabaseManager(light_db_path).load_preferences().view_mode == "grid"

    # 3. Existing DB with unrelated preferences + recent_files and NO theme row launches dark
    #    without silently inserting a theme row or touching unrelated rows
    legacy_db_path = tmp_path / "legacy_startup.db"
    sample_recent_file = str(docs / "summary.txt")
    (docs / "summary.txt").write_text("ok", encoding="utf-8")
    with sqlite3.connect(legacy_db_path) as conn:
        conn.execute("CREATE TABLE schema_meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        conn.execute(
            "CREATE TABLE preferences (key TEXT PRIMARY KEY, value TEXT NOT NULL, updated_at TEXT NOT NULL)"
        )
        conn.execute(
            "CREATE TABLE recent_files (path TEXT PRIMARY KEY, name TEXT NOT NULL, is_dir INTEGER NOT NULL DEFAULT 0, accessed_at TEXT NOT NULL)"
        )
        conn.executemany(
            "INSERT INTO preferences (key, value, updated_at) VALUES (?, ?, '2026-01-01T00:00:00Z')",
            [("view_mode", "grid"), ("show_hidden", "true"), ("sort_by", "size")],
        )
        conn.execute(
            "INSERT INTO recent_files (path, name, is_dir, accessed_at) VALUES (?, 'summary.txt', 0, '2026-01-01T00:00:00Z')",
            (sample_recent_file,),
        )
    legacy_obs = _run_startup(legacy_db_path)
    assert legacy_obs["rc"] == 0
    assert DARK_GLASS_TOKENS.canvas_base in str(legacy_obs["qss_before_window"])
    assert legacy_obs["palette_window_before_window"] == DARK_GLASS_TOKENS.canvas_base
    legacy_db_after = DatabaseManager(legacy_db_path)
    assert legacy_db_after.get_preference("theme") is None
    assert legacy_db_after.load_preferences().view_mode == "grid"
    assert legacy_db_after.load_preferences().show_hidden is True
    assert [r.path for r in legacy_db_after.get_recent_files(limit=10)] == [sample_recent_file]

    # 4. Existing DB with invalid stored theme starts safely in dark without overwriting raw DB value
    invalid_db_path = tmp_path / "invalid_startup.db"
    invalid_db = DatabaseManager(invalid_db_path)
    invalid_db.set_preference("view_mode", "grid")
    invalid_db.set_preference("theme", "neon-broken")
    invalid_obs = _run_startup(invalid_db_path)
    assert invalid_obs["rc"] == 0
    assert DARK_GLASS_TOKENS.canvas_base in str(invalid_obs["qss_before_window"])
    assert invalid_obs["palette_window_before_window"] == DARK_GLASS_TOKENS.canvas_base
    assert DatabaseManager(invalid_db_path).get_preference("theme") == "neon-broken"
    assert DatabaseManager(invalid_db_path).load_preferences().view_mode == "grid"

    # 5. Theme initialization failure never blocks application launch and attaches zero ThemeManagers
    fallback_obs = _run_startup(tmp_path / "fallback_startup.db", inject_theme_failure=True)
    assert fallback_obs["rc"] == 0
    assert fallback_obs["events"] == ["setStyle:Fusion", "window_init", "window_show"]
    assert fallback_obs["theme_name_after_main"] is None

    # 6. Helper safety when DB is None or invalid
    assert resolve_startup_theme(None) == "dark"
    assert load_startup_preferences(None).theme == "dark"


def test_initialize_startup_theme_atomic_rollback_and_fallback(
    qapp: QApplication, monkeypatch: pytest.MonkeyPatch
) -> None:
    orig_qss = qapp.styleSheet()
    orig_palette = qapp.palette()
    orig_font = qapp.font()
    orig_prop = getattr(qapp, "_theme_manager", None)
    existing_tm_children = set(qapp.findChildren(ThemeManager))

    try:
        # Clean slate for verifying _theme_manager & ThemeManager children
        if hasattr(qapp, "_theme_manager"):
            delattr(qapp, "_theme_manager")

        # Baseline sentinel state on QApplication
        sentinel_palette = QPalette(orig_palette)
        sentinel_palette.setColor(QPalette.ColorRole.Window, QColor("#123456"))
        sentinel_font = QFont(orig_font)
        sentinel_font.setPixelSize(17)
        sentinel_qss = "/* baseline-qss */"
        qapp.setStyleSheet(sentinel_qss)
        qapp.setPalette(sentinel_palette)
        qapp.setFont(sentinel_font)

        # Case A: Primary ('light') mutates palette/QSS then fails; dark fallback succeeds cleanly
        created: list[ThemeManager] = []
        attempts: list[str] = []

        class _PartialFailThenDarkThemeManager(ThemeManager):
            def __init__(self, initial_theme: str = "dark", parent=None) -> None:
                super().__init__(initial_theme=initial_theme, parent=parent)
                created.append(self)

            def apply_to_application(self, app: QApplication) -> None:
                attempts.append(self.theme_name())
                if self.theme_name() == "light":
                    app.setPalette(self.palette())
                    app.setStyleSheet("/* partial-light-broken */")
                    raise RuntimeError("light qss failed after palette mutation")
                super().apply_to_application(app)

        monkeypatch.setattr("omnifile.main.ThemeManager", _PartialFailThenDarkThemeManager)
        fallback_mgr = initialize_startup_theme(qapp, "light")
        assert attempts == ["light", "dark"]
        assert len(created) == 2
        failed_light_mgr, succeeded_dark_mgr = created
        assert fallback_mgr is succeeded_dark_mgr
        assert succeeded_dark_mgr.theme_name() == "dark"
        assert succeeded_dark_mgr.parent() is qapp
        assert failed_light_mgr.parent() is None
        assert getattr(qapp, "_theme_manager", None) is succeeded_dark_mgr
        assert DARK_GLASS_TOKENS.canvas_base in qapp.styleSheet()
        assert "/* partial-light-broken */" not in qapp.styleSheet()
        assert qapp.palette().window().color().name() == DARK_GLASS_TOKENS.canvas_base
        new_tm_children = set(qapp.findChildren(ThemeManager)) - existing_tm_children
        assert new_tm_children == {succeeded_dark_mgr}

        # Clean Case A child & reset to sentinel baseline before testing full failure
        succeeded_dark_mgr.setParent(None)
        delattr(qapp, "_theme_manager")
        qapp.setStyleSheet(sentinel_qss)
        qapp.setPalette(sentinel_palette)
        qapp.setFont(sentinel_font)

        # Case B: Both primary and dark fallback fail after partial mutation -> full rollback
        created_b: list[ThemeManager] = []
        attempts_b: list[str] = []

        class _AlwaysFailAfterMutateThemeManager(ThemeManager):
            def __init__(self, initial_theme: str = "dark", parent=None) -> None:
                super().__init__(initial_theme=initial_theme, parent=parent)
                created_b.append(self)

            def apply_to_application(self, app: QApplication) -> None:
                attempts_b.append(self.theme_name())
                mutated_font = QFont(app.font())
                mutated_font.setPixelSize(21)
                app.setFont(mutated_font)
                app.setPalette(self.palette())
                app.setStyleSheet(f"/* broken-{self.theme_name()} */")
                raise RuntimeError(f"{self.theme_name()} failed mid-apply")

        monkeypatch.setattr("omnifile.main.ThemeManager", _AlwaysFailAfterMutateThemeManager)
        none_mgr = initialize_startup_theme(qapp, "light")
        assert none_mgr is None
        assert attempts_b == ["light", "dark"]
        assert len(created_b) == 2
        assert all(m.parent() is None for m in created_b)
        assert not hasattr(qapp, "_theme_manager")
        assert qapp.styleSheet() == sentinel_qss
        assert qapp.palette().window().color().name() == "#123456"
        assert qapp.font().pixelSize() == 17
        assert (set(qapp.findChildren(ThemeManager)) - existing_tm_children) == set()
    finally:
        for child in set(qapp.findChildren(ThemeManager)) - existing_tm_children:
            child.setParent(None)
        qapp.setStyleSheet(orig_qss)
        qapp.setPalette(orig_palette)
        qapp.setFont(orig_font)
        if orig_prop is None and hasattr(qapp, "_theme_manager"):
            delattr(qapp, "_theme_manager")
        elif orig_prop is not None:
            setattr(qapp, "_theme_manager", orig_prop)
