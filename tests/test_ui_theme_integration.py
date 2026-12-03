"""Stage 8 Step 3 integration tests for Dark Liquid Glass & Light UI theming."""

from __future__ import annotations

import os
from datetime import datetime
from pathlib import Path

import pytest
from PySide6.QtCore import QEvent, QModelIndex, QSize, Qt, qInstallMessageHandler
from PySide6.QtGui import QBrush, QColor
from PySide6.QtWidgets import QApplication, QMenu, QPushButton, QToolBar, QToolButton, QWidget

import omnifile.ui.main_window as main_window_mod
from omnifile.main import initialize_startup_theme, resolve_startup_theme
from omnifile.core.models import (
    DriveInfo,
    DriveStorageSummary,
    FileEntry,
    LocationEntry,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageCategoryStat,
)
from omnifile.storage.database import DatabaseAccessError, DatabaseManager
from omnifile.ui.dialogs import _NameInputDialog
from omnifile.ui.icons import get_icon
from omnifile.ui.main_window import MainWindow
from omnifile.ui.theme import (
    DARK_GLASS_TOKENS,
    LIGHT_TOKENS,
    ThemeManager,
    parse_color,
)
from omnifile.ui.win_backdrop import (
    DWMSBT_MAINWINDOW,
    DWMWCP_ROUND,
    BackdropResult,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_mainwindow_dark_theme_no_local_overrides_and_runtime_switching(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    home_dir = tmp_path / "Home"
    docs_dir = tmp_path / "Documents"
    missing_dir = tmp_path / "MissingPictures"
    empty_dir = tmp_path / "EmptyDir"
    drive_dir = tmp_path / "DriveC"
    for d in (home_dir, docs_dir, empty_dir, drive_dir):
        d.mkdir()
    sample_file = home_dir / "report.txt"
    sample_file.write_text("Dark Liquid Glass theme test content", encoding="utf-8")

    locations = [
        LocationEntry("Home", home_dir, "home", exists=True),
        LocationEntry("Documents", docs_dir, "documents", exists=True),
        LocationEntry("Pictures", missing_dir, "pictures", exists=False),
    ]
    drives = [
        DriveInfo(
            letter="C:",
            path=drive_dir,
            label="System",
            drive_type="fixed",
            total_bytes=100 * 1024**3,
            free_bytes=60 * 1024**3,
            is_accessible=True,
        ),
        DriveInfo(
            letter="Z:",
            path=Path("Z:\\"),
            label="Offline",
            drive_type="network",
            is_accessible=False,
            error="Disconnected",
        ),
    ]
    db = DatabaseManager(tmp_path / "theme_ui.db")

    orig_qss = qapp.styleSheet()
    orig_palette = qapp.palette()
    orig_font = qapp.font()
    orig_tm = getattr(qapp, "_theme_manager", None)
    qt_warnings: list[str] = []
    prev_handler = qInstallMessageHandler(lambda _m, _c, msg: qt_warnings.append(str(msg)))

    manager = ThemeManager(initial_theme="dark", parent=qapp)
    window: MainWindow | None = None
    try:
        setattr(qapp, "_theme_manager", manager)
        manager.apply_to_application(qapp)

        window = MainWindow(
            db=db,
            initial_dir=home_dir,
            locations_provider=lambda: locations,
            drives_provider=lambda: drives,
            search_debounce_ms=0,
            theme_manager=manager,
        )
        window.resize(1120, 720)
        window.show()
        qapp.processEvents()

        # 1. No hardcoded widget-level light stylesheets override shared theme,
        #    and DetailsPanel/MainWindow inner containers have transparent objectNames
        assert window.styleSheet() == ""
        assert window.storage_view.styleSheet() == ""
        assert window.details_panel.styleSheet() == ""
        assert window.sidebar.styleSheet() == ""
        assert window.breadcrumbs.styleSheet() == ""
        assert window.findChild(QWidget, "MainCenterPane") is not None
        assert window.findChild(QWidget, "MainBrowserPage") is not None
        details_content = window.details_panel.findChild(QWidget, "DetailsContentWidget")
        details_placeholder = window.details_panel.findChild(QWidget, "DetailsPlaceholderPage")
        assert details_content is not None and details_content.styleSheet() == ""
        assert details_placeholder is not None and details_placeholder.styleSheet() == ""
        assert DARK_GLASS_TOKENS.canvas_base in qapp.styleSheet()
        assert qapp.palette().window().color() == QColor(DARK_GLASS_TOKENS.canvas_base)
        assert qapp.font().pixelSize() == DARK_GLASS_TOKENS.font_size_base
        assert "Segoe UI Variable" in qapp.font().families()

        # 2. Navigation toolbar, sidebar, breadcrumb, and file views receive vector icons & dark tokens
        assert not window.back_action.icon().isNull()
        assert not window.refresh_action.icon().isNull()
        assert not window.new_folder_action.icon().isNull()
        assert not window.breadcrumbs._edit_button.icon().isNull()  # noqa: SLF001
        assert not window.sidebar.recent_button.icon().isNull()
        assert not window.sidebar.storage_button.icon().isNull()

        dark_back_key = window.back_action.icon().cacheKey()
        dark_edit_key = window.breadcrumbs._edit_button.icon().cacheKey()  # noqa: SLF001
        dark_sidebar_storage_key = window.sidebar.storage_button.icon().cacheKey()
        dark_empty_pix_key = window.empty_state._icon_label.pixmap().cacheKey()  # noqa: SLF001
        dark_details_pix_key = (
            window.details_panel._placeholder_icon_label.pixmap().cacheKey()  # noqa: SLF001
        )

        quick_header = window.sidebar._tree.topLevelItem(0)  # noqa: SLF001
        assert quick_header is not None
        assert quick_header.foreground(0).color() == parse_color(DARK_GLASS_TOKENS.text_muted)
        unavailable_loc = quick_header.child(2)
        assert unavailable_loc is not None
        assert unavailable_loc.foreground(0).color() == parse_color(DARK_GLASS_TOKENS.text_disabled)

        # 3. FileTableModel uses themed disabled foreground and preserves native OS icons
        idx_file = window._table_model.index(0, 0)  # noqa: SLF001
        os_icon = window._table_model.data(idx_file, Qt.ItemDataRole.DecorationRole)
        assert os_icon is not None and not os_icon.isNull()
        window._table_model.set_cut_paths([sample_file])  # noqa: SLF001
        cut_fg = window._table_model.data(idx_file, Qt.ItemDataRole.ForegroundRole)
        assert isinstance(cut_fg, QBrush)
        assert cut_fg.color() == parse_color(DARK_GLASS_TOKENS.text_disabled)

        # 4. Selection drives DetailsPanel + PreviewWidget cleanly; grid view switch works
        proxy_idx = window._proxy_model.index(0, 0)  # noqa: SLF001
        window.file_view.selectRow(proxy_idx.row())
        qapp.processEvents()
        assert window.details_panel.preview_state() != "empty"

        window.grid_view_action.trigger()
        qapp.processEvents()
        assert window.view_mode == "grid"
        assert window.grid_view.isVisibleTo(window) is True

        # Empty-folder state renders themed placeholder cleanly
        assert window.navigate_to(empty_dir) is True
        qapp.processEvents()
        assert window.view_stack.currentWidget() is window.empty_state
        dark_empty_pix_key = window.empty_state._icon_label.pixmap().cacheKey()  # noqa: SLF001

        # 5. Storage analysis view + charts adopt Dark Liquid Glass tokens without errors
        window.sidebar.storage_button.click()
        qapp.processEvents()
        assert window.location_mode == "storage"
        storage_result = StorageAnalysisResult(
            request_id=1,
            root=home_dir,
            total_bytes=4096,
            total_files=2,
            total_folders=1,
            largest_files=[
                RankedStorageItem(
                    name="report.txt",
                    path=sample_file,
                    is_dir=False,
                    size_bytes=4096,
                    extension=".txt",
                    category="Documents",
                )
            ],
            largest_folders=[
                RankedStorageItem(
                    name="Home",
                    path=home_dir,
                    is_dir=True,
                    size_bytes=4096,
                    file_count=2,
                    folder_count=1,
                )
            ],
            direct_children=[
                RankedStorageItem(
                    name="Home",
                    path=home_dir,
                    is_dir=True,
                    size_bytes=4096,
                    file_count=2,
                    folder_count=1,
                )
            ],
            categories=[
                StorageCategoryStat(
                    category="Documents",
                    file_count=2,
                    total_bytes=4096,
                    share_percent=100.0,
                )
            ],
        )
        window.storage_view._populate_results(storage_result)  # noqa: SLF001
        window.storage_view._results_stack.setCurrentWidget(  # noqa: SLF001
            window.storage_view._results_page  # noqa: SLF001
        )
        window.storage_view._category_chart.grab()  # noqa: SLF001
        window.storage_view._folder_chart.grab()  # noqa: SLF001
        assert (
            window.storage_view._folder_chart._tokens is DARK_GLASS_TOKENS  # noqa: SLF001
        )
        assert (
            window.storage_view._category_chart._tokens is DARK_GLASS_TOKENS  # noqa: SLF001
        )
        assert all(
            card._usage_bar._tokens is DARK_GLASS_TOKENS  # noqa: SLF001
            for card in window.storage_view._drive_card_widgets  # noqa: SLF001
        )

        dark_state_icon_keys = [
            (icon_name, label.pixmap().cacheKey())
            for label, icon_name, _sz in window.storage_view._state_icon_labels  # noqa: SLF001
        ]
        assert {name for name, _k in dark_state_icon_keys} >= {
            "storage",
            "folder",
            "refresh",
            "warning",
            "info",
        }
        assert all(key != 0 for _n, key in dark_state_icon_keys)

        # 6. Runtime switch to Light theme updates palette, QSS, font, icons, model, and charts
        data_changed_signals: list[tuple[QModelIndex, QModelIndex, list[int]]] = []
        window._table_model.dataChanged.connect(  # noqa: SLF001
            lambda top, bot, roles: data_changed_signals.append((top, bot, list(roles)))
        )

        # Navigate back to home_dir with populated rows before switching theme so FileTableModel
        # emits ForegroundRole dataChanged cleanly during live theme update
        assert window.navigate_to(home_dir) is True
        qapp.processEvents()
        window._table_model.set_cut_paths([sample_file])  # noqa: SLF001
        data_changed_signals.clear()

        assert manager.set_theme("light") is True
        manager.apply_to_application(qapp)
        qapp.processEvents()

        assert LIGHT_TOKENS.canvas_base in qapp.styleSheet()
        assert qapp.palette().window().color() == QColor(LIGHT_TOKENS.canvas_base)
        assert qapp.font().pixelSize() == LIGHT_TOKENS.font_size_base
        assert window.back_action.icon().cacheKey() != dark_back_key
        assert window.breadcrumbs._edit_button.icon().cacheKey() != dark_edit_key  # noqa: SLF001
        assert window.sidebar.storage_button.icon().cacheKey() != dark_sidebar_storage_key
        assert window.empty_state._icon_label.pixmap().cacheKey() != dark_empty_pix_key  # noqa: SLF001
        assert (
            window.details_panel._placeholder_icon_label.pixmap().cacheKey()  # noqa: SLF001
            != dark_details_pix_key
        )
        # All StorageAnalysisView state-card icons updated for Light theme
        light_state_icon_keys = [
            (icon_name, label.pixmap().cacheKey())
            for label, icon_name, _sz in window.storage_view._state_icon_labels  # noqa: SLF001
        ]
        for (name_d, key_d), (name_l, key_l) in zip(
            dark_state_icon_keys, light_state_icon_keys, strict=True
        ):
            assert name_d == name_l
            assert key_l != key_d

        # FileTableModel emitted dataChanged with ForegroundRole for live rows
        assert any(
            Qt.ItemDataRole.ForegroundRole in roles for _t, _b, roles in data_changed_signals
        )
        idx_file_light = window._table_model.index(0, 0)  # noqa: SLF001
        light_cut_fg = window._table_model.data(idx_file_light, Qt.ItemDataRole.ForegroundRole)  # noqa: SLF001
        assert isinstance(light_cut_fg, QBrush)
        assert light_cut_fg.color() == parse_color(LIGHT_TOKENS.text_disabled)

        assert quick_header.foreground(0).color() == parse_color(LIGHT_TOKENS.text_muted)
        assert unavailable_loc.foreground(0).color() == parse_color(LIGHT_TOKENS.text_disabled)
        assert window._table_model._dimmed_foreground == parse_color(LIGHT_TOKENS.text_disabled)  # noqa: SLF001
        assert window.storage_view._folder_chart._tokens is LIGHT_TOKENS  # noqa: SLF001
        assert window.storage_view._category_chart._tokens is LIGHT_TOKENS  # noqa: SLF001
        assert all(
            card._usage_bar._tokens is LIGHT_TOKENS  # noqa: SLF001
            for card in window.storage_view._drive_card_widgets  # noqa: SLF001
        )
        window.storage_view._category_chart.grab()  # noqa: SLF001
        window.storage_view._folder_chart.grab()  # noqa: SLF001

        # Refresh drives while in Light theme: newly created cards must use LIGHT_TOKENS
        window.storage_view.refresh_drives()
        assert len(window.storage_view._drive_card_widgets) >= 1  # noqa: SLF001
        assert all(
            card._usage_bar._tokens is LIGHT_TOKENS  # noqa: SLF001
            for card in window.storage_view._drive_card_widgets  # noqa: SLF001
        )

        # InlineNoticeBanner + Dismiss button and QMenu context menu obey centralized QSS without overrides
        window.show_notice("Theme notice check")
        assert window.notice_banner.isVisibleTo(window) is True
        assert window.notice_banner.styleSheet() == ""
        dismiss_btn = window.notice_banner.findChild(QPushButton)
        assert dismiss_btn is not None and dismiss_btn.styleSheet() == ""
        dismiss_btn.click()
        assert window.notice_banner.isVisible() is False

        context_menu = window.build_context_menu(has_item=True)
        assert isinstance(context_menu, QMenu)
        assert context_menu.styleSheet() == ""
        assert len(context_menu.actions()) >= 4
        context_menu.close()
        context_menu.deleteLater()

        # 7. Validation dialog no longer carries hardcoded light inline stylesheet
        dlg = _NameInputDialog(
            window,
            title="New Folder",
            prompt="Enter folder name",
            initial_text="",
        )
        assert dlg._error_label.styleSheet() == ""  # noqa: SLF001
        dlg.close()
        dlg.deleteLater()

        # 8. Switch back to dark, refresh drives, verify state icons revert & navigation works
        assert manager.set_theme("dark") is True
        manager.apply_to_application(qapp)
        qapp.processEvents()
        window.storage_view.refresh_drives()
        assert all(
            card._usage_bar._tokens is DARK_GLASS_TOKENS  # noqa: SLF001
            for card in window.storage_view._drive_card_widgets  # noqa: SLF001
        )
        reverted_state_keys = [
            (icon_name, label.pixmap().cacheKey())
            for label, icon_name, _sz in window.storage_view._state_icon_labels  # noqa: SLF001
        ]
        assert reverted_state_keys == dark_state_icon_keys
        window.sidebar.storage_button.click()
        qapp.processEvents()
        assert window.location_mode == "storage"
        assert window.go_back() is True
        assert window.location_mode == "directory"
        assert window.navigate_to(docs_dir) is True
        assert window.location_mode == "directory"
        window.sidebar.recent_button.click()
        qapp.processEvents()
        assert window.location_mode == "recent"
        assert window.recent_banner.isVisibleTo(window) is True

        # Destroy window safely and verify late theme changes do not touch deleted window
        window.close()
        window.deleteLater()
        qapp.processEvents()
        window = None
        assert manager.set_theme("light") is True
        assert manager.set_theme("dark") is True
    finally:
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        qInstallMessageHandler(prev_handler)
        qapp.setStyleSheet(orig_qss)
        qapp.setPalette(orig_palette)
        qapp.setFont(orig_font)
        if orig_tm is None and hasattr(qapp, "_theme_manager"):
            delattr(qapp, "_theme_manager")
        elif orig_tm is not None:
            setattr(qapp, "_theme_manager", orig_tm)
        manager.setParent(None)

    qss_warnings = [w for w in qt_warnings if "stylesheet" in w.lower()]
    assert qss_warnings == []


def test_main_window_backdrop_sync_dedup_winid_change_and_resilience(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[dict[str, object]] = []
    should_raise = False

    def _fake_apply(window, **kwargs) -> BackdropResult:
        if should_raise:
            raise OSError("Simulated DWM failure")
        calls.append({"window": window, **kwargs})
        return BackdropResult(applied=True, reason="ok", hwnd=int(window.winId()))

    monkeypatch.setattr(main_window_mod, "apply_window_backdrop", _fake_apply)

    manager = ThemeManager(initial_theme="dark")
    window: MainWindow | None = MainWindow(
        initial_dir=tmp_path,
        locations_provider=lambda: [],
        drives_provider=lambda: [],
        theme_manager=manager,
        confirm_shutdown_fn=lambda _parent: True,
    )
    try:
        # __init__ must not create a native HWND prematurely or invoke DWM before show()
        assert int(window.internalWinId() or 0) == 0
        assert calls == []
        assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is False

        # First show creates HWND and applies dark liquid glass DWM attributes once
        window.show()
        qapp.processEvents()
        assert len(calls) == 1
        assert calls[-1]["dark_mode"] is True
        assert calls[-1]["round_corners"] is True
        assert calls[-1]["corner_preference"] == DWMWCP_ROUND
        assert calls[-1]["backdrop_type"] == DWMSBT_MAINWINDOW
        assert calls[-1]["caption_hex"] == DARK_GLASS_TOKENS.titlebar_hex
        assert calls[-1]["border_hex"] == DARK_GLASS_TOKENS.window_border_hex
        assert calls[-1]["text_hex"] == DARK_GLASS_TOKENS.text_primary
        assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is False

        # Duplicate theme application with unchanged HWND and tokens must not repeat DWM calls
        window.apply_theme(DARK_GLASS_TOKENS)
        assert len(calls) == 1

        # Switching dark -> light -> dark synchronizes DWM colors and dark flag
        assert manager.set_theme("light") is True
        qapp.processEvents()
        assert len(calls) == 2
        assert calls[-1]["dark_mode"] is False
        assert calls[-1]["caption_hex"] == LIGHT_TOKENS.titlebar_hex
        assert calls[-1]["border_hex"] == LIGHT_TOKENS.window_border_hex
        assert calls[-1]["text_hex"] == LIGHT_TOKENS.text_primary

        assert manager.set_theme("dark") is True
        qapp.processEvents()
        assert len(calls) == 3
        assert calls[-1]["dark_mode"] is True
        assert calls[-1]["caption_hex"] == DARK_GLASS_TOKENS.titlebar_hex

        # Native handle recreation (WinIdChange) clears cached signature and re-applies cleanly
        QApplication.sendEvent(window, QEvent(QEvent.Type.WinIdChange))
        assert len(calls) == 4
        assert calls[-1]["dark_mode"] is True

        # Simulated unexpected DWM error during theme switch must never break UI
        should_raise = True
        assert manager.set_theme("light") is True
        qapp.processEvents()
        assert window._last_backdrop_result is not None  # noqa: SLF001
        assert window._last_backdrop_result.applied is False  # noqa: SLF001
        assert window._last_backdrop_result.reason == "unexpected_error"  # noqa: SLF001
        assert window.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is False
    finally:
        if window is not None:
            window.close()
            window.deleteLater()
            qapp.processEvents()
        manager.setParent(None)


def test_toolbar_theme_toggle_switching_persistence_restart_and_db_failure(
    qapp: QApplication,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    orig_qss = qapp.styleSheet()
    orig_palette = qapp.palette()
    orig_font = qapp.font()
    orig_tm = getattr(qapp, "_theme_manager", None)
    existing_tm_children = set(qapp.findChildren(ThemeManager))

    db_path = tmp_path / "prefs" / "omnifile.db"
    db = DatabaseManager(db_path)

    backdrop_calls: list[bool] = []
    monkeypatch.setattr(
        main_window_mod,
        "apply_window_backdrop",
        lambda window, **kwargs: (
            backdrop_calls.append(bool(kwargs.get("dark_mode"))),
            BackdropResult(applied=True, reason="ok", hwnd=int(window.winId())),
        )[1],
    )

    windows_to_close: list[MainWindow] = []
    managers_to_detach: list[ThemeManager] = []
    try:
        if hasattr(qapp, "_theme_manager"):
            delattr(qapp, "_theme_manager")

        # 1. Startup initializes single ThemeManager in dark mode
        startup_theme_1 = resolve_startup_theme(db)
        assert startup_theme_1 == "dark"
        tm1 = initialize_startup_theme(qapp, startup_theme_1)
        assert tm1 is not None
        managers_to_detach.append(tm1)

        w1 = MainWindow(
            db=db,
            initial_dir=tmp_path,
            locations_provider=lambda: [],
            drives_provider=lambda: [],
            confirm_shutdown_fn=lambda _parent: True,
        )
        windows_to_close.append(w1)
        w1.show()
        qapp.processEvents()

        # Verify toolbar placement beside List/Grid and icon-only styling
        nav_bar = w1.findChild(QToolBar, "NavigationToolBar")
        assert nav_bar is not None
        actions = nav_bar.actions()
        grid_idx = actions.index(w1.grid_view_action)
        assert actions[grid_idx + 1] is w1.theme_toggle_action
        assert w1.theme_toggle_action.isCheckable() is False

        theme_btn = nav_bar.widgetForAction(w1.theme_toggle_action)
        assert isinstance(theme_btn, QToolButton)
        assert theme_btn.objectName() == "ThemeToggleButton"
        assert theme_btn.toolButtonStyle() == Qt.ToolButtonStyle.ToolButtonIconOnly

        # Dark mode shows Sun icon and "Switch to Light Theme" tooltip
        assert w1.theme_toggle_action.toolTip() == "Switch to Light Theme"
        assert w1.theme_toggle_action.icon().cacheKey() == get_icon(
            "sun", color=DARK_GLASS_TOKENS.text_primary, size=18
        ).cacheKey()
        dark_edit_key = w1.breadcrumbs._edit_button.icon().cacheKey()  # noqa: SLF001
        dark_storage_btn_key = w1.sidebar.storage_button.icon().cacheKey()
        dark_details_key = w1.details_panel._placeholder_icon_label.pixmap().cacheKey()  # noqa: SLF001
        dark_empty_key = w1.empty_state._icon_label.pixmap().cacheKey()  # noqa: SLF001
        assert w1._theme_manager is tm1  # noqa: SLF001
        assert backdrop_calls == [True]

        # 2. Click toggles Dark -> Light, propagates across UI, avoids duplicate ThemeManager/QSS
        theme_btn.click()
        qapp.processEvents()
        assert tm1.theme_name() == "light"
        assert (set(qapp.findChildren(ThemeManager)) - existing_tm_children) == {tm1}
        assert w1.theme_toggle_action.toolTip() == "Switch to Dark Theme"
        assert w1.theme_toggle_action.icon().cacheKey() == get_icon(
            "moon", color=LIGHT_TOKENS.text_primary, size=18
        ).cacheKey()
        assert LIGHT_TOKENS.canvas_base in qapp.styleSheet()
        assert qapp.palette().color(qapp.palette().ColorRole.Window) == QColor(
            LIGHT_TOKENS.canvas_base
        )
        assert w1.breadcrumbs._edit_button.icon().cacheKey() != dark_edit_key  # noqa: SLF001
        assert w1.sidebar.storage_button.icon().cacheKey() != dark_storage_btn_key
        assert (
            w1.details_panel._placeholder_icon_label.pixmap().cacheKey() != dark_details_key  # noqa: SLF001
        )
        assert w1.empty_state._icon_label.pixmap().cacheKey() != dark_empty_key  # noqa: SLF001
        assert w1._tokens is LIGHT_TOKENS  # noqa: SLF001
        assert w1.storage_view._tokens is LIGHT_TOKENS  # noqa: SLF001
        assert w1.storage_view._folder_chart._tokens is LIGHT_TOKENS  # noqa: SLF001
        assert w1.storage_view._category_chart._tokens is LIGHT_TOKENS  # noqa: SLF001
        assert backdrop_calls[-1] is False
        assert db.load_preferences().theme == "light"

        # Repeating set_theme with the active theme must not re-apply stylesheet
        set_qss_calls = 0
        orig_set_ss = qapp.setStyleSheet

        def _spy_set_ss(css: str) -> None:
            nonlocal set_qss_calls
            set_qss_calls += 1
            orig_set_ss(css)

        monkeypatch.setattr(qapp, "setStyleSheet", _spy_set_ss)
        assert w1.set_theme("light") is False
        assert set_qss_calls == 0
        monkeypatch.undo()
        monkeypatch.setattr(
            main_window_mod,
            "apply_window_backdrop",
            lambda window, **kwargs: (
                backdrop_calls.append(bool(kwargs.get("dark_mode"))),
                BackdropResult(applied=True, reason="ok", hwnd=int(window.winId())),
            )[1],
        )

        # 3. Simulated application restart restores Light theme
        w1.close()
        w1.deleteLater()
        qapp.processEvents()
        tm1.setParent(None)
        delattr(qapp, "_theme_manager")

        restarted_theme_1 = resolve_startup_theme(DatabaseManager(db_path))
        assert restarted_theme_1 == "light"
        tm2 = initialize_startup_theme(qapp, restarted_theme_1)
        assert tm2 is not None
        managers_to_detach.append(tm2)

        w2 = MainWindow(
            db=db,
            initial_dir=tmp_path,
            locations_provider=lambda: [],
            drives_provider=lambda: [],
            confirm_shutdown_fn=lambda _parent: True,
        )
        windows_to_close.append(w2)
        w2.show()
        qapp.processEvents()
        assert w2.theme_toggle_action.toolTip() == "Switch to Dark Theme"
        assert w2.theme_toggle_action.icon().cacheKey() == get_icon(
            "moon", color=LIGHT_TOKENS.text_primary, size=18
        ).cacheKey()
        assert w2.storage_view._tokens is LIGHT_TOKENS  # noqa: SLF001

        # 4. Click toggles Light -> Dark, persists, and restores on subsequent restart
        btn2 = w2.findChild(QToolButton, "ThemeToggleButton")
        assert btn2 is not None
        btn2.click()
        qapp.processEvents()
        assert tm2.theme_name() == "dark"
        assert w2.theme_toggle_action.toolTip() == "Switch to Light Theme"
        assert w2.theme_toggle_action.icon().cacheKey() == get_icon(
            "sun", color=DARK_GLASS_TOKENS.text_primary, size=18
        ).cacheKey()
        assert DARK_GLASS_TOKENS.canvas_base in qapp.styleSheet()
        assert w2.storage_view._tokens is DARK_GLASS_TOKENS  # noqa: SLF001
        assert db.load_preferences().theme == "dark"
        assert resolve_startup_theme(DatabaseManager(db_path)) == "dark"

        # 5. DatabaseError during persistence keeps session theme active and shows feedback without crashing
        def _fail_set_pref(key: str, value: str) -> None:
            raise DatabaseAccessError("Disk read-only")

        monkeypatch.setattr(db, "set_preference", _fail_set_pref)
        btn2.click()
        qapp.processEvents()
        assert tm2.theme_name() == "light"
        assert w2.theme_toggle_action.toolTip() == "Switch to Dark Theme"
        assert w2.notice_banner.isVisibleTo(w2) is True
        assert "could not be saved" in w2.notice_label.text()
        assert db.load_preferences().theme == "dark"
    finally:
        for win in windows_to_close:
            try:
                win.close()
                win.deleteLater()
            except RuntimeError:
                pass
        qapp.processEvents()
        for tm in managers_to_detach:
            tm.setParent(None)
        for child in set(qapp.findChildren(ThemeManager)) - existing_tm_children:
            child.setParent(None)
        qapp.setStyleSheet(orig_qss)
        qapp.setPalette(orig_palette)
        qapp.setFont(orig_font)
        if orig_tm is None and hasattr(qapp, "_theme_manager"):
            delattr(qapp, "_theme_manager")
        elif orig_tm is not None:
            setattr(qapp, "_theme_manager", orig_tm)


def test_sidebar_selection_pill_geometry_and_rendering_across_themes(
    qapp: QApplication,
    tmp_path: Path,
) -> None:
    from omnifile.ui.sidebar import SidebarWidget

    orig_qss = qapp.styleSheet()
    orig_palette = qapp.palette()
    orig_font = qapp.font()
    home_dir = tmp_path / "home"
    desktop_dir = tmp_path / "desktop"
    home_dir.mkdir()
    desktop_dir.mkdir()

    manager = ThemeManager(initial_theme="light")
    sidebar: SidebarWidget | None = None
    try:
        manager.apply_to_application(qapp)
        sidebar = SidebarWidget(
            locations_provider=lambda: [
                LocationEntry("Home", home_dir, "home", True),
                LocationEntry("Desktop", desktop_dir, "desktop", True),
            ],
            drives_provider=lambda: [],
        )
        sidebar.resize(220, 260)
        sidebar.highlight_path(home_dir)
        sidebar.show()
        qapp.processEvents()

        tree = sidebar._tree  # noqa: SLF001
        assert tree.indentation() == 0
        assert tree.viewport().pos().x() == 6

        home_item = tree.currentItem()
        assert home_item is not None
        item_rect = tree.visualItemRect(home_item)
        assert item_rect.x() == 0
        assert item_rect.width() == tree.viewport().width()

        # Light theme: selected Home row renders a continuous pill from x=6 without a split 10px branch fragment
        light_img = sidebar.grab().toImage()
        mid_y = tree.pos().y() + tree.viewport().pos().y() + item_rect.center().y()
        top_y = tree.pos().y() + tree.viewport().pos().y() + item_rect.top()
        assert light_img.pixelColor(2, mid_y) == QColor(LIGHT_TOKENS.canvas_base)
        assert light_img.pixelColor(6, mid_y) == QColor(LIGHT_TOKENS.surface_selected)
        assert light_img.pixelColor(16, mid_y) == QColor(LIGHT_TOKENS.surface_selected)
        # Top-left rounded corner (x=6, top_y) retains canvas backdrop while inner top edge (x=16, top_y) is selected
        assert light_img.pixelColor(6, top_y) == QColor(LIGHT_TOKENS.canvas_base)
        assert light_img.pixelColor(16, top_y) == QColor(LIGHT_TOKENS.surface_selected)

        # Dark theme keeps matching unbroken geometry and dark selection styling
        assert manager.set_theme("dark") is True
        manager.apply_to_application(qapp)
        sidebar.apply_theme(DARK_GLASS_TOKENS)
        qapp.processEvents()

        dark_img = sidebar.grab().toImage()
        dark_bg = dark_img.pixelColor(2, top_y - 2)
        assert dark_img.pixelColor(2, mid_y) == dark_bg
        assert dark_img.pixelColor(6, mid_y) != dark_bg
        assert dark_img.pixelColor(16, mid_y) == dark_img.pixelColor(6, mid_y)
        assert dark_img.pixelColor(6, top_y) == dark_bg
        assert dark_img.pixelColor(16, top_y) == dark_img.pixelColor(6, mid_y)
    finally:
        if sidebar is not None:
            sidebar.close()
            sidebar.deleteLater()
            qapp.processEvents()
        qapp.setStyleSheet(orig_qss)
        qapp.setPalette(orig_palette)
        qapp.setFont(orig_font)
        manager.setParent(None)
