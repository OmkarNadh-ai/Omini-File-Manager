"""Main application window for OmniFile Manager."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from datetime import datetime
from pathlib import Path
from typing import Literal

from PySide6.QtCore import (
    QEvent,
    QItemSelectionModel,
    QObject,
    QPoint,
    QSignalBlocker,
    QSize,
    Qt,
    QTimer,
    Signal,
    Slot,
)
from PySide6.QtGui import (
    QAction,
    QActionGroup,
    QCloseEvent,
    QKeyEvent,
    QKeySequence,
    QShowEvent,
)
from PySide6.QtWidgets import (
    QAbstractItemView,
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from omnifile.config import APP_NAME
from omnifile.core.file_ops import list_directory
from omnifile.core.formatting import format_size
from omnifile.core.locations import discover_drives, get_standard_locations
from omnifile.core.models import DriveInfo, FileEntry, LocationEntry
from omnifile.core.storage_analysis import get_drive_storage_summaries
from omnifile.storage.database import DatabaseError, DatabaseManager
from omnifile.ui import dialogs
from omnifile.ui.animations import (
    DURATION_FOLDER_NAV_MS,
    DURATION_VIEW_SWITCH_MS,
    animate_fade_slide,
    animate_opacity,
    stop_widget_animations,
)
from omnifile.ui.breadcrumbs import BreadcrumbBar
from omnifile.ui.details_panel import DetailsPanel
from omnifile.ui.file_actions import FileActionController
from omnifile.ui.file_model import FileSortProxyModel, FileTableModel
from omnifile.ui.file_views import EmptyStateWidget, FileGridView, FileListView
from omnifile.ui.icons import get_app_icon, get_icon
from omnifile.ui.sidebar import SidebarWidget
from omnifile.ui.storage_view import StorageAnalysisView
from omnifile.ui.storage_worker import StorageScanLoader
from omnifile.ui.theme import (
    ThemeManager,
    ThemeTokens,
    get_active_theme_manager,
    get_active_tokens,
    normalize_theme_name,
)
from omnifile.ui.win_backdrop import (
    DWMSBT_MAINWINDOW,
    DWMWCP_ROUND,
    BackdropResult,
    apply_window_backdrop,
)


def _norm_path(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


def _is_strict_ancestor(ancestor: Path, descendant: Path) -> bool:
    """Return True if `ancestor` sits strictly above `descendant` in the directory tree."""
    try:
        anc_parts = Path(_norm_path(ancestor)).parts
        desc_parts = Path(_norm_path(descendant)).parts
    except OSError:
        return False
    return len(anc_parts) < len(desc_parts) and desc_parts[: len(anc_parts)] == anc_parts


def _confirm_clear_recent(parent: QWidget | None) -> bool:
    return (
        QMessageBox.question(
            parent,
            "Clear Recent History",
            "Clear all recent file history? Files on disk will not be deleted.",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        == QMessageBox.StandardButton.Yes
    )


def _parse_iso_timestamp(raw: str) -> datetime | None:
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


class _SearchLineEdit(QLineEdit):
    """Search input that clears or returns focus to the file area on Escape."""

    escape_pressed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            return
        super().keyPressEvent(event)


class _LineEditShortcutGuard(QObject):
    """Prevents window file-operation shortcuts from stealing text-edit keys in QLineEdits."""

    _PROTECTED_CTRL_KEYS = frozenset(
        {
            Qt.Key.Key_C,
            Qt.Key.Key_X,
            Qt.Key.Key_V,
            Qt.Key.Key_A,
            Qt.Key.Key_Z,
            Qt.Key.Key_Y,
            Qt.Key.Key_N,
        }
    )
    _PROTECTED_PLAIN_KEYS = frozenset(
        {
            Qt.Key.Key_Delete,
            Qt.Key.Key_Backspace,
            Qt.Key.Key_Return,
            Qt.Key.Key_Enter,
            Qt.Key.Key_Escape,
            Qt.Key.Key_F2,
        }
    )

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.ShortcutOverride
            and isinstance(watched, QLineEdit)
            and isinstance(event, QKeyEvent)
        ):
            mods = event.modifiers()
            key = event.key()
            if key in self._PROTECTED_PLAIN_KEYS:
                event.accept()
                return True
            if (mods & Qt.KeyboardModifier.ControlModifier) and key in self._PROTECTED_CTRL_KEYS:
                event.accept()
                return True
        return super().eventFilter(watched, event)


class MainWindow(QMainWindow):
    """Primary desktop window hosting navigation, sidebar, file views, search, and details."""

    def __init__(
        self,
        *,
        db: DatabaseManager | None = None,
        initial_dir: Path | None = None,
        locations_provider: Callable[[], list[LocationEntry]] = get_standard_locations,
        drives_provider: Callable[[], list[DriveInfo]] = discover_drives,
        search_debounce_ms: int = 150,
        action_controller: FileActionController | None = None,
        open_file_fn: Callable[[str], None] | None = None,
        confirm_shutdown_fn: Callable[[QWidget | None], bool] = dialogs.confirm_cancel_transfer_on_close,
        confirm_clear_recent_fn: Callable[[QWidget | None], bool] = _confirm_clear_recent,
        storage_loader: StorageScanLoader | None = None,
        shutdown_wait_ms: int = 5000,
        theme_manager: ThemeManager | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._show_hidden = False
        self._view_mode = "list"
        self._location_mode: Literal["directory", "recent", "storage"] = "directory"
        self._history: list[tuple[Literal["directory", "recent", "storage"], Path | None]] = []
        self._history_index: int = -1
        self._current_path: Path | None = None
        self._saved_dir_sort_column: int = 0
        self._saved_dir_sort_order: Qt.SortOrder = Qt.SortOrder.AscendingOrder
        self._confirm_shutdown = confirm_shutdown_fn
        self._confirm_clear_recent = confirm_clear_recent_fn
        self._shutdown_wait_ms = shutdown_wait_ms
        self._closing_in_progress = False
        self._initialized = False
        self._navigation_generation = 0
        self._last_transition_direction: Literal["forward", "back"] | None = None
        self._last_backdrop_result: BackdropResult | None = None
        self._applied_backdrop_signature: tuple[object, ...] | None = None
        self._storage_loader_arg = storage_loader
        self._theme_manager = (
            theme_manager if theme_manager is not None else get_active_theme_manager()
        )
        self._tokens: ThemeTokens = (
            self._theme_manager.tokens()
            if self._theme_manager is not None
            else get_active_tokens()
        )

        if self._db is not None:
            try:
                prefs = self._db.load_preferences()
                self._show_hidden = prefs.show_hidden
                self._view_mode = prefs.view_mode
            except DatabaseError:
                self._show_hidden = False
                self._view_mode = "list"

        self.setWindowTitle(APP_NAME)
        app_icon = get_app_icon()
        if not app_icon.isNull():
            self.setWindowIcon(app_icon)
        self.resize(1120, 700)
        self.setMinimumSize(860, 540)

        self._table_model = FileTableModel(self)
        self._proxy_model = FileSortProxyModel(self)
        self._shortcut_guard = _LineEditShortcutGuard(self)

        self.actions_controller = action_controller or FileActionController(
            self,
            db=self._db,
            open_file_fn=open_file_fn,
        )

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(max(0, search_debounce_ms))
        self._search_timer.timeout.connect(self._apply_search_filter)

        self._build_toolbar()
        self._build_command_toolbar()
        self._build_central_layout(locations_provider, drives_provider)
        self._build_status_bar()
        self._install_shortcut_guards()
        self._connect_signals()
        self.apply_theme(self._tokens)
        if self._theme_manager is not None:
            self._theme_manager.theme_changed.connect(self.apply_theme)

        self.set_view_mode(self._view_mode, persist=False)
        self._load_initial_directory(initial_dir)
        self._initialized = True

    def _apply_action_icons(self, tokens: ThemeTokens) -> None:
        nav_color = tokens.text_primary
        self.back_action.setIcon(get_icon("back", color=nav_color, size=18))
        self.forward_action.setIcon(get_icon("forward", color=nav_color, size=18))
        self.up_action.setIcon(get_icon("up", color=nav_color, size=18))
        self.refresh_action.setIcon(get_icon("refresh", color=nav_color, size=18))
        self.list_view_action.setIcon(get_icon("list_view", color=nav_color, size=18))
        self.grid_view_action.setIcon(get_icon("grid_view", color=nav_color, size=18))
        theme_icon = "sun" if tokens.is_dark else "moon"
        theme_label = "Switch to Light Theme" if tokens.is_dark else "Switch to Dark Theme"
        self.theme_toggle_action.setIcon(get_icon(theme_icon, color=nav_color, size=18))
        self.theme_toggle_action.setText(theme_label)
        self.theme_toggle_action.setToolTip(theme_label)
        self.new_folder_action.setIcon(get_icon("new_folder", color=nav_color, size=16))
        self.open_action.setIcon(get_icon("open", color=nav_color, size=16))
        self.delete_action.setIcon(get_icon("delete", color=nav_color, size=16))

    @Slot(object)
    def apply_theme(self, tokens: object) -> None:
        """Apply updated `ThemeTokens` across window actions and child widgets."""
        if not isinstance(tokens, ThemeTokens):
            return
        self._tokens = tokens
        self._apply_action_icons(tokens)
        self.breadcrumbs.apply_theme(tokens)
        self.sidebar.apply_theme(tokens)
        self._table_model.apply_theme(tokens)
        self.empty_state.apply_theme(tokens)
        self.details_panel.apply_theme(tokens)
        self.storage_view.apply_theme(tokens)
        self._sync_window_backdrop()

    def set_theme(self, theme_name: str, *, persist: bool = True) -> bool:
        """Switch the active application theme cleanly and optionally persist it."""
        target = normalize_theme_name(theme_name, default=self._tokens.name)
        manager = self._theme_manager
        if manager is None:
            active_manager = get_active_theme_manager()
            if active_manager is not None:
                manager = active_manager
                self._theme_manager = manager
                manager.theme_changed.connect(self.apply_theme)

        app = QApplication.instance()
        if manager is None:
            if target == self._tokens.name:
                return False
            manager = ThemeManager(initial_theme=self._tokens.name, parent=self)
            self._theme_manager = manager
            manager.theme_changed.connect(self.apply_theme)

        changed = manager.set_theme(target)
        if not changed and self._tokens.name == target:
            return False

        if isinstance(app, QApplication):
            manager.apply_to_application(app)
        if not changed:
            self.apply_theme(manager.tokens())

        if persist and self._db is not None:
            try:
                self._db.set_preference("theme", target)
            except DatabaseError as exc:
                self.show_notice(
                    f"Theme switched to {target.title()} for this session, "
                    f"but preference could not be saved ({exc})."
                )
        return True

    def toggle_theme(self) -> bool:
        """Toggle between Dark Liquid Glass and Light themes."""
        target = "light" if self._tokens.is_dark else "dark"
        return self.set_theme(target)

    def _sync_window_backdrop(self) -> BackdropResult | None:
        """Apply Windows native backdrop/titlebar attrs once a live native HWND exists."""
        if self._closing_in_progress:
            return None
        try:
            hwnd = int(self.internalWinId() or 0)
        except (RuntimeError, TypeError, ValueError):
            return None
        if hwnd <= 0:
            return None

        signature = (
            hwnd,
            bool(self._tokens.is_dark),
            DWMWCP_ROUND,
            DWMSBT_MAINWINDOW,
            self._tokens.titlebar_hex,
            self._tokens.window_border_hex,
            self._tokens.text_primary,
        )
        if signature == self._applied_backdrop_signature:
            return self._last_backdrop_result

        try:
            result = apply_window_backdrop(
                self,
                dark_mode=self._tokens.is_dark,
                round_corners=True,
                corner_preference=DWMWCP_ROUND,
                backdrop_type=DWMSBT_MAINWINDOW,
                caption_hex=self._tokens.titlebar_hex,
                border_hex=self._tokens.window_border_hex,
                text_hex=self._tokens.text_primary,
            )
        except Exception:  # noqa: BLE001 - DWM errors must never disrupt UI or startup
            result = BackdropResult(False, "unexpected_error", hwnd=hwnd)

        self._last_backdrop_result = result
        if result.reason != "invalid_window_handle":
            self._applied_backdrop_signature = signature
        return result

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        self._sync_window_backdrop()

    def event(self, event: QEvent) -> bool:
        handled = super().event(event)
        if event.type() == QEvent.Type.WinIdChange:
            self._applied_backdrop_signature = None
            if not self._closing_in_progress:
                try:
                    if int(self.internalWinId() or 0) > 0:
                        self._sync_window_backdrop()
                except (RuntimeError, TypeError, ValueError):
                    pass
        return handled

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Navigation", self)
        toolbar.setObjectName("NavigationToolBar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(18, 18))

        self.back_action = QAction("Back", self)
        self.back_action.setShortcut(QKeySequence("Alt+Left"))
        self.back_action.setToolTip("Back (Alt+Left)")

        self.forward_action = QAction("Forward", self)
        self.forward_action.setShortcut(QKeySequence("Alt+Right"))
        self.forward_action.setToolTip("Forward (Alt+Right)")

        self.up_action = QAction("Up", self)
        self.up_action.setShortcut(QKeySequence("Alt+Up"))
        self.up_action.setToolTip("Up to parent folder (Alt+Up)")

        self.refresh_action = QAction("Refresh", self)
        self.refresh_action.setShortcut(QKeySequence("F5"))
        self.refresh_action.setToolTip("Refresh (F5)")

        self.focus_path_action = QAction("Edit Path", self)
        self.focus_path_action.setShortcut(QKeySequence("Ctrl+L"))
        self.addAction(self.focus_path_action)

        self.focus_search_action = QAction("Search Folder", self)
        self.focus_search_action.setShortcut(QKeySequence("Ctrl+F"))
        self.addAction(self.focus_search_action)

        self.breadcrumbs = BreadcrumbBar(self)
        self.breadcrumbs.setSizePolicy(
            QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed
        )

        self.list_view_action = QAction("List", self)
        self.list_view_action.setCheckable(True)
        self.list_view_action.setToolTip("List View")

        self.grid_view_action = QAction("Grid", self)
        self.grid_view_action.setCheckable(True)
        self.grid_view_action.setToolTip("Grid View")

        view_group = QActionGroup(self)
        view_group.setExclusive(True)
        view_group.addAction(self.list_view_action)
        view_group.addAction(self.grid_view_action)

        self.theme_toggle_action = QAction("Switch to Light Theme", self)
        self.theme_toggle_action.setToolTip("Switch to Light Theme")

        search_frame = QFrame(self)
        search_frame.setObjectName("SearchBarFrame")
        search_frame.setFixedHeight(32)
        search_frame.setFixedWidth(230)
        search_layout = QHBoxLayout(search_frame)
        search_layout.setContentsMargins(0, 0, 0, 0)
        search_layout.setSpacing(0)

        self.search_input = _SearchLineEdit(search_frame)
        self.search_input.setObjectName("SearchLineEdit")
        self.search_input.setPlaceholderText("Search current folder...")

        self.clear_search_button = QPushButton("Clear", search_frame)
        self.clear_search_button.setObjectName("ClearSearchButton")
        self.clear_search_button.setToolTip("Clear search")
        self.clear_search_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.clear_search_button.setEnabled(False)

        search_layout.addWidget(self.search_input, 1)
        search_layout.addWidget(self.clear_search_button)

        toolbar.addAction(self.back_action)
        toolbar.addAction(self.forward_action)
        toolbar.addAction(self.up_action)
        toolbar.addAction(self.refresh_action)
        toolbar.addSeparator()
        toolbar.addWidget(self.breadcrumbs)
        toolbar.addSeparator()
        toolbar.addAction(self.list_view_action)
        toolbar.addAction(self.grid_view_action)
        toolbar.addAction(self.theme_toggle_action)
        theme_button = toolbar.widgetForAction(self.theme_toggle_action)
        if theme_button is not None:
            theme_button.setObjectName("ThemeToggleButton")
            theme_button.setCursor(Qt.CursorShape.PointingHandCursor)
        toolbar.addSeparator()
        toolbar.addWidget(search_frame)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

    def _build_command_toolbar(self) -> None:
        self.addToolBarBreak(Qt.ToolBarArea.TopToolBarArea)
        cmd_bar = QToolBar("File Operations", self)
        cmd_bar.setObjectName("CommandToolBar")
        cmd_bar.setMovable(False)
        cmd_bar.setFloatable(False)
        cmd_bar.setIconSize(QSize(16, 16))
        cmd_bar.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)

        self.new_folder_action = QAction("New Folder", self)
        self.new_folder_action.setShortcut(QKeySequence("Ctrl+Shift+N"))
        self.new_folder_action.setToolTip("Create new folder (Ctrl+Shift+N)")

        self.open_action = QAction("Open", self)
        self.open_action.setToolTip("Open selected item (Enter)")

        self.cut_action = QAction("Cut", self)
        self.cut_action.setShortcut(QKeySequence("Ctrl+X"))
        self.cut_action.setToolTip("Cut (Ctrl+X)")

        self.copy_action = QAction("Copy", self)
        self.copy_action.setShortcut(QKeySequence("Ctrl+C"))
        self.copy_action.setToolTip("Copy (Ctrl+C)")

        self.paste_action = QAction("Paste", self)
        self.paste_action.setShortcut(QKeySequence("Ctrl+V"))
        self.paste_action.setToolTip("Paste (Ctrl+V)")

        self.rename_action = QAction("Rename", self)
        self.rename_action.setShortcut(QKeySequence("F2"))
        self.rename_action.setToolTip("Rename (F2)")

        self.delete_action = QAction("Delete", self)
        self.delete_action.setShortcut(QKeySequence(QKeySequence.StandardKey.Delete))
        self.delete_action.setToolTip("Move to Recycle Bin (Delete)")

        self.properties_action = QAction("Properties / Details", self)
        self.properties_action.setToolTip("Inspect item details")

        self.open_location_action = QAction("Open File Location", self)
        self.open_location_action.setToolTip("Open containing folder")

        self.remove_recent_action = QAction("Remove from Recent", self)
        self.remove_recent_action.setToolTip("Remove selected item(s) from recent history")

        self.clear_recent_action = QAction("Clear Recent History", self)
        self.clear_recent_action.setToolTip("Clear recent file history")

        cmd_bar.addAction(self.new_folder_action)
        cmd_bar.addSeparator()
        cmd_bar.addAction(self.cut_action)
        cmd_bar.addAction(self.copy_action)
        cmd_bar.addAction(self.paste_action)
        cmd_bar.addSeparator()
        cmd_bar.addAction(self.rename_action)
        cmd_bar.addAction(self.delete_action)

        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, cmd_bar)

    def _install_shortcut_guards(self) -> None:
        self.search_input.installEventFilter(self._shortcut_guard)
        for line_edit in self.breadcrumbs.findChildren(QLineEdit):
            line_edit.installEventFilter(self._shortcut_guard)

    def _build_central_layout(
        self,
        locations_provider: Callable[[], list[LocationEntry]],
        drives_provider: Callable[[], list[DriveInfo]],
    ) -> None:
        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setObjectName("MainSplitter")
        self.splitter.setChildrenCollapsible(False)

        self.sidebar = SidebarWidget(
            self.splitter,
            locations_provider=locations_provider,
            drives_provider=drives_provider,
        )
        self.sidebar.setMinimumWidth(180)
        self.sidebar.setMaximumWidth(340)

        center_pane = QWidget(self.splitter)
        center_pane.setObjectName("MainCenterPane")
        center_layout = QVBoxLayout(center_pane)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.setSpacing(0)

        self.notice_banner = QFrame(center_pane)
        self.notice_banner.setObjectName("InlineNoticeBanner")
        banner_layout = QHBoxLayout(self.notice_banner)
        banner_layout.setContentsMargins(10, 4, 10, 4)
        banner_layout.setSpacing(8)

        self.notice_label = QLabel(self.notice_banner)
        self.notice_label.setObjectName("InlineNoticeLabel")
        self.notice_label.setWordWrap(True)

        dismiss_btn = QPushButton("Dismiss", self.notice_banner)
        dismiss_btn.setFlat(True)
        dismiss_btn.clicked.connect(self.clear_notice)

        banner_layout.addWidget(self.notice_label, 1)
        banner_layout.addWidget(dismiss_btn)
        self.notice_banner.setVisible(False)

        self.recent_banner = QFrame(center_pane)
        self.recent_banner.setObjectName("RecentFilesBanner")
        recent_banner_layout = QHBoxLayout(self.recent_banner)
        recent_banner_layout.setContentsMargins(10, 4, 10, 4)
        recent_banner_layout.setSpacing(8)

        recent_label = QLabel(
            "Recent Files — History reflects previously opened files",
            self.recent_banner,
        )
        recent_label.setObjectName("RecentFilesBannerLabel")

        self.recent_remove_button = QPushButton("Remove Selected", self.recent_banner)
        self.recent_remove_button.setObjectName("RecentBannerButton")
        self.recent_remove_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_remove_button.setEnabled(False)
        self.recent_remove_button.clicked.connect(self.remove_recent_selected)

        self.recent_clear_button = QPushButton("Clear History", self.recent_banner)
        self.recent_clear_button.setObjectName("RecentBannerButton")
        self.recent_clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_clear_button.setEnabled(False)
        self.recent_clear_button.clicked.connect(self.clear_recent_history)

        recent_banner_layout.addWidget(recent_label, 1)
        recent_banner_layout.addWidget(self.recent_remove_button)
        recent_banner_layout.addWidget(self.recent_clear_button)
        self.recent_banner.setVisible(False)

        self._main_stack = QStackedWidget(center_pane)
        self._main_stack.setObjectName("MainContentStack")

        self._browser_page = QWidget(self._main_stack)
        self._browser_page.setObjectName("MainBrowserPage")
        browser_layout = QVBoxLayout(self._browser_page)
        browser_layout.setContentsMargins(0, 0, 0, 0)
        browser_layout.setSpacing(0)

        self.view_stack = QStackedWidget(self._browser_page)
        self.view_stack.setObjectName("FileViewStack")

        self.file_view = FileListView(self._table_model, self._proxy_model, self.view_stack)
        self.grid_view = FileGridView(
            self._proxy_model,
            selection_model=self.file_view.selectionModel(),
            parent=self.view_stack,
        )
        self.empty_state = EmptyStateWidget(self.view_stack)

        self.view_stack.addWidget(self.file_view)
        self.view_stack.addWidget(self.grid_view)
        self.view_stack.addWidget(self.empty_state)

        browser_layout.addWidget(self.recent_banner)
        browser_layout.addWidget(self.view_stack, 1)

        self.storage_view = StorageAnalysisView(
            self._main_stack,
            loader=self._storage_loader_arg,
            drives_provider=lambda: get_drive_storage_summaries(
                drives_provider=drives_provider
            ),
            shutdown_wait_ms=self._shutdown_wait_ms,
        )

        self._main_stack.addWidget(self._browser_page)
        self._main_stack.addWidget(self.storage_view)
        self._main_stack.setCurrentWidget(self._browser_page)

        center_layout.addWidget(self.notice_banner)
        center_layout.addWidget(self._main_stack, 1)

        self.details_panel = DetailsPanel(
            self.splitter,
            icon_lookup=self._table_model.icon_for_entry,
            shutdown_wait_ms=self._shutdown_wait_ms,
        )
        self.details_panel.setMinimumWidth(210)
        self.details_panel.setMaximumWidth(460)

        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(center_pane)
        self.splitter.addWidget(self.details_panel)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setStretchFactor(2, 0)
        self.splitter.setSizes([210, 650, 260])

        self.setCentralWidget(self.splitter)

    def _build_status_bar(self) -> None:
        status = QStatusBar(self)
        status.setObjectName("MainStatusBar")
        self.setStatusBar(status)

    def _connect_signals(self) -> None:
        self.back_action.triggered.connect(self.go_back)
        self.forward_action.triggered.connect(self.go_forward)
        self.up_action.triggered.connect(self.go_up)
        self.refresh_action.triggered.connect(self.refresh)
        self.focus_path_action.triggered.connect(self.breadcrumbs.activate_path_editor)
        self.focus_search_action.triggered.connect(self._focus_search)

        self.list_view_action.triggered.connect(lambda: self.set_view_mode("list"))
        self.grid_view_action.triggered.connect(lambda: self.set_view_mode("grid"))
        self.theme_toggle_action.triggered.connect(self.toggle_theme)

        self.new_folder_action.triggered.connect(self.create_new_folder)
        self.open_action.triggered.connect(self.open_selected)
        self.cut_action.triggered.connect(self.cut_selected)
        self.copy_action.triggered.connect(self.copy_selected)
        self.paste_action.triggered.connect(self.paste_here)
        self.rename_action.triggered.connect(self.rename_selected)
        self.delete_action.triggered.connect(self.delete_selected)
        self.properties_action.triggered.connect(self.show_selected_properties)
        self.open_location_action.triggered.connect(self.open_recent_containing_folder)
        self.remove_recent_action.triggered.connect(self.remove_recent_selected)
        self.clear_recent_action.triggered.connect(self.clear_recent_history)

        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_input.returnPressed.connect(self._apply_search_filter)
        self.search_input.escape_pressed.connect(self._on_search_escape)
        self.clear_search_button.clicked.connect(lambda: self.clear_search(restore_focus=True))
        self.empty_state.clear_search_requested.connect(
            lambda: self.clear_search(restore_focus=True)
        )

        self.sidebar.location_selected.connect(self.navigate_to)
        self.sidebar.recent_files_requested.connect(self.show_recent_files)
        self.sidebar.storage_analysis_requested.connect(self.show_storage_analysis)
        self.breadcrumbs.path_selected.connect(self._on_breadcrumb_path_selected)
        self.file_view.entry_activated.connect(self._on_entry_activated)
        self.grid_view.entry_activated.connect(self._on_entry_activated)
        self.file_view.selection_changed_entries.connect(self._on_selection_changed)

        self.file_view.context_menu_requested.connect(self._on_context_menu_requested)
        self.grid_view.context_menu_requested.connect(self._on_context_menu_requested)
        self.empty_state.context_menu_requested.connect(self._on_context_menu_requested)

        self.actions_controller.refresh_requested.connect(self._on_operation_refresh)
        self.actions_controller.recent_files_changed.connect(self._on_recent_files_changed)
        self.actions_controller.cut_paths_changed.connect(self._table_model.set_cut_paths)
        self.actions_controller.clipboard_changed.connect(self._update_operation_actions)
        self.actions_controller.status_message.connect(self.statusBar().showMessage)
        self.actions_controller.notice_message.connect(self.show_notice)

    def _load_initial_directory(self, initial_dir: Path | None) -> None:
        candidate = initial_dir or Path.home()
        if self.navigate_to(candidate):
            return

        fallback = Path.home()
        warning = self.notice_label.text()
        if _norm_path(candidate) != _norm_path(fallback):
            if self.navigate_to(fallback):
                self.show_notice(f"{warning} Showing Home instead.")
                return

        self._update_nav_actions()

    @property
    def current_path(self) -> Path | None:
        """Return the active directory currently displayed, or None in virtual views."""
        return self._current_path

    @property
    def location_mode(self) -> Literal["directory", "recent", "storage"]:
        """Return the active location mode ('directory', 'recent', or 'storage')."""
        return self._location_mode

    @property
    def table_model(self) -> FileTableModel:
        """Return the underlying FileTableModel."""
        return self._table_model

    @property
    def view_mode(self) -> str:
        """Return the active view mode ('list' or 'grid')."""
        return self._view_mode

    def active_view(self) -> FileListView | FileGridView:
        """Return the currently configured file view widget."""
        return self.grid_view if self._view_mode == "grid" else self.file_view

    def _stop_content_animations(self) -> None:
        for widget in (
            self.file_view,
            self.grid_view,
            self.empty_state,
            self.storage_view,
        ):
            stop_widget_animations(widget, restore=True)

    def _resolve_navigation_direction(
        self,
        target: Path | None,
        requested: Literal["auto", "forward", "back"],
    ) -> Literal["forward", "back"]:
        if requested != "auto":
            return requested
        if (
            target is not None
            and self._location_mode == "directory"
            and self._current_path is not None
            and _is_strict_ancestor(target, self._current_path)
        ):
            return "back"
        return "forward"

    def _animate_content_entry(
        self,
        target_widget: QWidget | None,
        *,
        direction: Literal["forward", "back"],
    ) -> None:
        for widget in (
            self.file_view,
            self.grid_view,
            self.empty_state,
            self.storage_view,
        ):
            if widget is not target_widget:
                stop_widget_animations(widget, restore=True)
        self._last_transition_direction = direction
        if target_widget is None:
            return
        offset = (14, 0) if direction == "forward" else (-14, 0)
        animate_fade_slide(
            target_widget,
            start_opacity=0.3,
            end_opacity=1.0,
            start_offset=offset,
            duration_ms=DURATION_FOLDER_NAV_MS,
        )

    def _on_breadcrumb_path_selected(self, target: Path) -> bool:
        direction: Literal["forward", "back"] = (
            "back"
            if (
                self._location_mode == "directory"
                and self._current_path is not None
                and _is_strict_ancestor(target, self._current_path)
            )
            else "forward"
        )
        return self.navigate_to(target, transition_direction=direction)

    def set_view_mode(self, mode: str, *, persist: bool = True) -> None:
        """Switch between 'list' and 'grid' views without reloading the directory."""
        prev_mode = self._view_mode
        prev_widget = self.view_stack.currentWidget()
        prev_view = self.grid_view if prev_mode == "grid" else self.file_view
        anchor_index = None
        if (
            prev_mode != (mode if mode in {"list", "grid"} else "list")
            and self._location_mode != "storage"
            and prev_view.verticalScrollBar().value() > 0
        ):
            anchor_index = prev_view.indexAt(QPoint(12, 12))

        normalized = mode if mode in {"list", "grid"} else "list"
        self._view_mode = normalized
        self.list_view_action.setChecked(normalized == "list")
        self.grid_view_action.setChecked(normalized == "grid")

        if normalized == "list":
            self._ensure_full_row_selection()

        if self._location_mode != "storage":
            if prev_mode != normalized:
                stop_widget_animations(prev_widget, restore=True)
            self._sync_view_stack()
            self._scroll_selection_into_view()
            selection_model = self.file_view.selectionModel()
            has_selection = selection_model is not None and bool(selection_model.selectedIndexes())
            if not has_selection and anchor_index is not None and anchor_index.isValid():
                self.active_view().scrollTo(anchor_index, QAbstractItemView.ScrollHint.PositionAtTop)
            incoming = self.view_stack.currentWidget()
            if (
                self._initialized
                and prev_mode != normalized
                and incoming is not None
                and incoming is not prev_widget
            ):
                animate_opacity(
                    incoming,
                    start_opacity=0.25,
                    end_opacity=1.0,
                    duration_ms=DURATION_VIEW_SWITCH_MS,
                )

        if persist and self._db is not None:
            try:
                self._db.set_preference("view_mode", normalized)
            except DatabaseError:
                pass

    def _scroll_selection_into_view(self) -> None:
        """Ensure the current selection remains visible after switching views."""
        if self._proxy_model.rowCount() == 0:
            return
        selection_model = self.file_view.selectionModel()
        if selection_model is None:
            return
        selected = selection_model.selectedIndexes()
        if not selected:
            return
        target_index = self._proxy_model.index(selected[0].row(), 0)
        if target_index.isValid():
            self.active_view().scrollTo(
                target_index, QAbstractItemView.ScrollHint.EnsureVisible
            )

    def _ensure_full_row_selection(self) -> None:
        """Expand single-column grid selections to full rows for QTableView."""
        selection_model = self.file_view.selectionModel()
        if selection_model is None:
            return
        rows = sorted({idx.row() for idx in selection_model.selectedIndexes() if idx.isValid()})
        if not rows:
            return
        flags = QItemSelectionModel.SelectionFlag.Select | QItemSelectionModel.SelectionFlag.Rows
        with QSignalBlocker(selection_model):
            for row in rows:
                selection_model.select(self._proxy_model.index(row, 0), flags)

    def _sync_view_stack(self) -> None:
        """Display the active view or an empty/no-matches state based on applied filter."""
        if self._location_mode == "storage":
            return
        if self._proxy_model.rowCount() == 0:
            query = self._proxy_model.raw_search_query()
            if query:
                self.empty_state.set_no_search_results(query)
            elif self._location_mode == "recent":
                self.empty_state.set_empty_recent()
            else:
                self.empty_state.set_empty_folder()
            self.view_stack.setCurrentWidget(self.empty_state)
            return

        self.view_stack.setCurrentWidget(
            self.grid_view if self._view_mode == "grid" else self.file_view
        )

    def _focus_search(self) -> None:
        if self._location_mode == "storage":
            return
        self.search_input.setFocus()
        self.search_input.selectAll()

    def _on_search_text_changed(self, text: str) -> None:
        self.clear_search_button.setEnabled(bool(text))
        if self._search_timer.interval() == 0:
            self._apply_search_filter()
        else:
            self._search_timer.start()

    def _on_search_escape(self) -> None:
        if self.search_input.text():
            self.clear_search(restore_focus=True)
        else:
            self.active_view().setFocus()

    def clear_search(self, *, restore_focus: bool = False) -> None:
        """Clear the live search filter and restore the full directory listing."""
        self._search_timer.stop()
        with QSignalBlocker(self.search_input):
            self.search_input.clear()
        self.clear_search_button.setEnabled(False)
        self._proxy_model.set_search_query("")
        self._sync_view_stack()
        self._refresh_selection_and_status()
        if restore_focus:
            self.active_view().setFocus()

    def _apply_search_filter(self) -> None:
        self._search_timer.stop()
        query = self.search_input.text()
        self._proxy_model.set_search_query(query)
        self._sync_view_stack()
        self._refresh_selection_and_status()

    def show_notice(self, message: str) -> None:
        """Display a non-blocking inline notice banner above the file list."""
        self.notice_label.setText(message)
        self.notice_banner.setVisible(True)

    def clear_notice(self) -> None:
        """Hide the inline notice banner."""
        self.notice_banner.setVisible(False)
        self.notice_label.clear()

    def navigate_to(
        self,
        path: Path | str,
        *,
        record_history: bool = True,
        transition_direction: Literal["auto", "forward", "back"] = "auto",
    ) -> bool:
        """Navigate to `path`, returning True on success or False on access/validation error."""
        raw_path = path if isinstance(path, Path) else Path(path)
        target = Path(os.path.abspath(str(raw_path)))

        listing = list_directory(target, include_hidden=self._show_hidden)
        if listing.error is not None:
            error_msg = f"Cannot open '{target}': {listing.error}"
            self.show_notice(error_msg)
            self.statusBar().showMessage(error_msg, 5000)
            if self._location_mode == "recent":
                self.sidebar.highlight_recent()
            elif self._location_mode == "storage":
                self.sidebar.highlight_storage_analysis()
            elif self._current_path is not None:
                self.sidebar.highlight_path(self._current_path)
            self._update_nav_actions()
            return False

        was_recent = self._location_mode != "directory"
        changed_directory = (
            was_recent
            or self._current_path is None
            or _norm_path(self._current_path) != _norm_path(target)
        )
        resolved_direction = self._resolve_navigation_direction(target, transition_direction)
        if self._initialized and changed_directory:
            self._stop_content_animations()

        self._location_mode = "directory"
        self._current_path = target
        self._main_stack.setCurrentWidget(self._browser_page)
        self.details_panel.setVisible(True)
        self.recent_banner.setVisible(False)
        self.search_input.setPlaceholderText("Search current folder...")

        if listing.skipped_count > 0:
            self.show_notice(
                f"{listing.skipped_count} item(s) in '{target.name or target}' "
                "could not be inspected due to permissions."
            )
        else:
            self.clear_notice()

        if record_history:
            current_hist = self._history[self._history_index] if self._history_index >= 0 else None
            if (
                current_hist is None
                or current_hist[0] != "directory"
                or current_hist[1] is None
                or _norm_path(current_hist[1]) != _norm_path(target)
            ):
                self._history = self._history[: self._history_index + 1]
                self._history.append(("directory", target))
                self._history_index = len(self._history) - 1

        if changed_directory:
            self._search_timer.stop()
            with QSignalBlocker(self.search_input):
                self.search_input.clear()
            self.clear_search_button.setEnabled(False)
            self._proxy_model.set_search_query("")

        self._table_model.set_entries(listing.entries)
        if was_recent:
            restore_col = self._saved_dir_sort_column if self._saved_dir_sort_column >= 0 else 0
            self.file_view.sortByColumn(restore_col, self._saved_dir_sort_order)
        self.breadcrumbs.set_path(target)
        self.sidebar.highlight_path(target)
        self._update_nav_actions()
        self._sync_view_stack()
        self._refresh_selection_and_status()

        if self._initialized and changed_directory:
            self._navigation_generation += 1
            self._animate_content_entry(
                self.view_stack.currentWidget(),
                direction=resolved_direction,
            )

        if self._db is not None:
            try:
                self._db.set_preference("last_directory", str(target))
            except DatabaseError:
                pass

        return True

    def _build_recent_entries(self) -> tuple[list[FileEntry], list[datetime | None], str | None]:
        """Load up to 50 SQLite recent file records with bounded per-path stat metadata."""
        if self._db is None:
            return [], [], "Recent files history is unavailable without a database."

        try:
            records = self._db.get_recent_files(limit=100)
        except DatabaseError as exc:
            return [], [], f"Could not load recent files history: {exc}"

        entries: list[FileEntry] = []
        accessed_times: list[datetime | None] = []
        seen_paths: set[str] = set()
        hidden_flag = getattr(stat, "FILE_ATTRIBUTE_HIDDEN", 0)

        for record in records:
            if record.is_dir:
                continue
            entry_path = Path(os.path.abspath(record.path))
            norm = _norm_path(entry_path)
            if norm in seen_paths:
                continue
            seen_paths.add(norm)

            accessed_at = _parse_iso_timestamp(record.accessed_at)
            name = entry_path.name or record.name or str(entry_path)
            ext = entry_path.suffix.lower()
            is_symlink = False

            try:
                lst = os.lstat(entry_path)
                is_symlink = stat.S_ISLNK(lst.st_mode)
                target_st = os.stat(entry_path) if is_symlink else lst
                is_dir = stat.S_ISDIR(target_st.st_mode)
                attrs = getattr(target_st, "st_file_attributes", 0)
                is_hidden = name.startswith(".") or bool(attrs & hidden_flag)
                try:
                    modified_at: datetime | None = datetime.fromtimestamp(target_st.st_mtime)
                except (OSError, OverflowError, ValueError):
                    modified_at = None
                entries.append(
                    FileEntry(
                        path=entry_path,
                        name=name,
                        is_dir=is_dir,
                        is_symlink=is_symlink,
                        is_hidden=is_hidden,
                        size_bytes=None if is_dir else target_st.st_size,
                        modified_at=modified_at,
                        extension="" if is_dir else ext,
                        metadata_error="Target is now a folder" if is_dir else None,
                    )
                )
            except FileNotFoundError:
                entries.append(
                    FileEntry(
                        path=entry_path,
                        name=name,
                        is_dir=False,
                        is_symlink=is_symlink,
                        is_hidden=name.startswith("."),
                        size_bytes=None,
                        modified_at=None,
                        extension=ext,
                        metadata_error="File not found (moved or deleted)",
                    )
                )
            except PermissionError:
                entries.append(
                    FileEntry(
                        path=entry_path,
                        name=name,
                        is_dir=False,
                        is_symlink=is_symlink,
                        is_hidden=name.startswith("."),
                        size_bytes=None,
                        modified_at=None,
                        extension=ext,
                        metadata_error="Permission denied",
                    )
                )
            except OSError as exc:
                entries.append(
                    FileEntry(
                        path=entry_path,
                        name=name,
                        is_dir=False,
                        is_symlink=is_symlink,
                        is_hidden=name.startswith("."),
                        size_bytes=None,
                        modified_at=None,
                        extension=ext,
                        metadata_error=str(exc) or "Location unavailable",
                    )
                )

            accessed_times.append(accessed_at)
            if len(entries) >= 50:
                break

        return entries, accessed_times, None

    def _save_directory_sort_state(self) -> None:
        header = self.file_view.horizontalHeader()
        sort_col = header.sortIndicatorSection()
        self._saved_dir_sort_column = sort_col if sort_col >= 0 else 0
        self._saved_dir_sort_order = header.sortIndicatorOrder()

    def show_recent_files(
        self,
        *,
        record_history: bool = True,
        transition_direction: Literal["auto", "forward", "back"] = "forward",
    ) -> bool:
        """Switch the main pane to the virtual Recent Files view."""
        if self._location_mode == "directory":
            self._save_directory_sort_state()

        entries, accessed_times, error_msg = self._build_recent_entries()
        mode_changed = self._location_mode != "recent"
        if self._initialized and mode_changed:
            self._stop_content_animations()
        self._location_mode = "recent"
        self._current_path = None
        self._main_stack.setCurrentWidget(self._browser_page)
        self.details_panel.setVisible(True)
        self.recent_banner.setVisible(True)
        self.search_input.setPlaceholderText("Search recent files...")

        if error_msg is not None:
            self.show_notice(error_msg)
            self.statusBar().showMessage(error_msg, 5000)
        else:
            self.clear_notice()

        if record_history:
            current_hist = self._history[self._history_index] if self._history_index >= 0 else None
            if current_hist is None or current_hist[0] != "recent":
                self._history = self._history[: self._history_index + 1]
                self._history.append(("recent", None))
                self._history_index = len(self._history) - 1

        if mode_changed:
            self._search_timer.stop()
            with QSignalBlocker(self.search_input):
                self.search_input.clear()
            self.clear_search_button.setEnabled(False)
            self._proxy_model.set_search_query("")

        self._table_model.set_recent_entries(entries, accessed_times)
        self.file_view.horizontalHeader().setSortIndicator(-1, Qt.SortOrder.AscendingOrder)
        self._proxy_model.sort(-1)

        self.breadcrumbs.set_virtual_location("Recent Files", tooltip="Recently opened files")
        self.sidebar.highlight_recent()
        self._update_nav_actions()
        self._sync_view_stack()
        self._refresh_selection_and_status()
        if self._initialized and mode_changed:
            resolved_dir: Literal["forward", "back"] = (
                "back" if transition_direction == "back" else "forward"
            )
            self._navigation_generation += 1
            self._animate_content_entry(
                self.view_stack.currentWidget(),
                direction=resolved_dir,
            )
        if error_msg is not None:
            self.statusBar().showMessage(error_msg, 5000)
        return True

    def show_storage_analysis(
        self,
        *,
        record_history: bool = True,
        transition_direction: Literal["auto", "forward", "back"] = "forward",
    ) -> bool:
        """Switch the main content pane to the reusable Storage Analysis page."""
        if self._location_mode == "directory":
            self._save_directory_sort_state()

        mode_changed = self._location_mode != "storage"
        if self._initialized and mode_changed:
            self._stop_content_animations()
        self._location_mode = "storage"
        self._current_path = None
        self._search_timer.stop()
        self.recent_banner.setVisible(False)
        self.clear_notice()
        self.details_panel.setVisible(False)
        self._main_stack.setCurrentWidget(self.storage_view)

        if record_history:
            current_hist = self._history[self._history_index] if self._history_index >= 0 else None
            if current_hist is None or current_hist[0] != "storage":
                self._history = self._history[: self._history_index + 1]
                self._history.append(("storage", None))
                self._history_index = len(self._history) - 1

        self.breadcrumbs.set_virtual_location(
            "Storage Analysis",
            tooltip="Inspect drive capacity and analyze folder storage usage",
        )
        self.sidebar.highlight_storage_analysis()
        self._update_nav_actions()
        if self._initialized and mode_changed:
            resolved_dir: Literal["forward", "back"] = (
                "back" if transition_direction == "back" else "forward"
            )
            self._navigation_generation += 1
            self._animate_content_entry(self.storage_view, direction=resolved_dir)
        self.statusBar().showMessage(
            self.storage_view.status_message() or "Storage Analysis"
        )
        return True

    def open_recent_containing_folder(self) -> bool:
        """Navigate to the containing folder of the selected recent file and select it."""
        selected = self.file_view.selected_entries()
        if len(selected) != 1:
            return False
        target_entry = selected[0]
        if not self.navigate_to(target_entry.path.parent):
            return False
        self._select_paths([target_entry.path])
        return True

    def remove_recent_selected(self) -> int:
        """Remove selected entries from Recent Files SQLite history without deleting files."""
        selected = self.file_view.selected_entries()
        if self._db is None or not selected:
            return 0

        wanted_norm = {_norm_path(entry.path) for entry in selected}
        removed = 0
        try:
            records = self._db.get_recent_files(limit=200)
            seen_raw: set[str] = set()
            for record in records:
                if _norm_path(Path(os.path.abspath(record.path))) in wanted_norm:
                    if record.path not in seen_raw:
                        seen_raw.add(record.path)
                        self._db.remove_recent_file(record.path)
                        removed += 1
            for entry in selected:
                raw = str(entry.path)
                if raw not in seen_raw:
                    seen_raw.add(raw)
                    self._db.remove_recent_file(raw)
        except DatabaseError as exc:
            msg = f"Could not remove recent item(s): {exc}"
            self.show_notice(msg)
            self.statusBar().showMessage(msg, 5000)
            return 0

        if self._location_mode == "recent":
            self.show_recent_files(record_history=False)
        self.statusBar().showMessage(f"Removed {len(selected)} item(s) from Recent Files.", 4000)
        return removed

    def clear_recent_history(self) -> bool:
        """Clear SQLite recent file history after explicit user confirmation."""
        if self._db is None:
            return False
        if not self._confirm_clear_recent(self):
            return False

        try:
            self._db.clear_recent_files()
        except DatabaseError as exc:
            msg = f"Could not clear recent history: {exc}"
            self.show_notice(msg)
            self.statusBar().showMessage(msg, 5000)
            return False

        if self._location_mode == "recent":
            self.show_recent_files(record_history=False)
        self.statusBar().showMessage("Cleared recent file history.", 4000)
        return True

    def _on_recent_files_changed(self) -> None:
        if self._location_mode == "recent":
            self.show_recent_files(record_history=False)

    def _activate_history_item(
        self,
        item: tuple[Literal["directory", "recent", "storage"], Path | None],
        *,
        transition_direction: Literal["auto", "forward", "back"] = "auto",
    ) -> bool:
        mode, target = item
        if mode == "recent":
            return self.show_recent_files(
                record_history=False,
                transition_direction=transition_direction,
            )
        if mode == "storage":
            return self.show_storage_analysis(
                record_history=False,
                transition_direction=transition_direction,
            )
        if target is None:
            return False
        return self.navigate_to(
            target,
            record_history=False,
            transition_direction=transition_direction,
        )

    def go_back(self) -> bool:
        """Navigate back in folder history."""
        if self._history_index <= 0:
            return False
        previous_index = self._history_index
        self._history_index -= 1
        if self._activate_history_item(
            self._history[self._history_index],
            transition_direction="back",
        ):
            return True
        self._history_index = previous_index
        self._update_nav_actions()
        return False

    def go_forward(self) -> bool:
        """Navigate forward in folder history."""
        if self._history_index < 0 or self._history_index >= len(self._history) - 1:
            return False
        previous_index = self._history_index
        self._history_index += 1
        if self._activate_history_item(
            self._history[self._history_index],
            transition_direction="forward",
        ):
            return True
        self._history_index = previous_index
        self._update_nav_actions()
        return False

    def go_up(self) -> bool:
        """Navigate to the parent directory of the current folder."""
        if self._location_mode != "directory" or self._current_path is None:
            return False
        parent = self._current_path.parent
        if _norm_path(parent) == _norm_path(self._current_path):
            return False
        return self.navigate_to(parent, transition_direction="back")

    def refresh(self) -> None:
        """Reload the active directory, recent files, or drive storage overview cleanly."""
        self.sidebar.refresh_locations()
        if self._location_mode == "recent":
            self.show_recent_files(record_history=False)
        elif self._location_mode == "storage":
            self.storage_view.refresh_drives()
            self.statusBar().showMessage(
                self.storage_view.status_message() or "Storage Analysis"
            )
        elif self._current_path is not None:
            self.navigate_to(self._current_path, record_history=False)

    def _on_entry_activated(self, entry: FileEntry) -> None:
        if self._location_mode == "storage":
            return
        self.actions_controller.open_entry(entry, navigate_cb=self.navigate_to)

    def create_new_folder(self) -> None:
        """Create a new folder inside the active directory."""
        if self._location_mode != "directory":
            return
        self.actions_controller.create_new_folder(self._current_path)

    def open_selected(self) -> None:
        """Open the single selected file or folder."""
        if self._location_mode == "storage":
            return
        selected = self.file_view.selected_entries()
        if len(selected) == 1:
            self._on_entry_activated(selected[0])

    def copy_selected(self) -> None:
        """Copy selected files and folders to the internal clipboard."""
        if self._location_mode == "storage":
            return
        self.actions_controller.copy_items(
            self.file_view.selected_entries(),
            self._current_path,
        )

    def cut_selected(self) -> None:
        """Cut selected files and folders for moving."""
        if self._location_mode != "directory":
            return
        self.actions_controller.cut_items(
            self.file_view.selected_entries(),
            self._current_path,
        )

    def paste_here(self) -> None:
        """Paste clipboard items into the active directory."""
        if self._location_mode != "directory":
            return
        self.actions_controller.paste_into(self._current_path)

    def rename_selected(self) -> None:
        """Rename the single selected file or folder."""
        if self._location_mode != "directory":
            return
        selected = self.file_view.selected_entries()
        if len(selected) == 1:
            self.actions_controller.rename_entry(selected[0])

    def delete_selected(self) -> None:
        """Move selected items to the Windows Recycle Bin after confirmation."""
        if self._location_mode != "directory":
            return
        self.actions_controller.delete_entries(self.file_view.selected_entries())

    def show_selected_properties(self) -> None:
        """Ensure the Details Panel reflects the current selection and focus it."""
        if self._location_mode == "storage":
            return
        selected = self.file_view.selected_entries()
        self.details_panel.show_selection(selected)
        self.details_panel.setFocus()

    def build_context_menu(self, has_item: bool) -> QMenu:
        """Build the context menu for an item click (`has_item=True`) or empty space."""
        self._update_operation_actions()
        menu = QMenu(self)
        if self._location_mode == "recent":
            if has_item:
                menu.addAction(self.open_action)
                menu.addAction(self.open_location_action)
                menu.addSeparator()
                menu.addAction(self.copy_action)
                menu.addAction(self.remove_recent_action)
                menu.addAction(self.clear_recent_action)
                menu.addSeparator()
                menu.addAction(self.properties_action)
            else:
                menu.addAction(self.refresh_action)
                menu.addSeparator()
                menu.addAction(self.clear_recent_action)
            return menu

        if has_item:
            menu.addAction(self.open_action)
            menu.addSeparator()
            menu.addAction(self.cut_action)
            menu.addAction(self.copy_action)
            menu.addAction(self.rename_action)
            menu.addAction(self.delete_action)
            menu.addSeparator()
            menu.addAction(self.properties_action)
        else:
            menu.addAction(self.new_folder_action)
            menu.addAction(self.paste_action)
            menu.addSeparator()
            menu.addAction(self.refresh_action)
        return menu

    def _on_context_menu_requested(self, global_pos: QPoint, has_item: bool) -> None:
        menu = self.build_context_menu(has_item)
        menu.exec(global_pos)
        menu.deleteLater()

    def _on_operation_refresh(
        self,
        target_dir: Path | None,
        select_paths: list[Path],
    ) -> None:
        if target_dir is not None and (
            self._current_path is None
            or _norm_path(self._current_path) != _norm_path(target_dir)
        ):
            self._update_operation_actions()
            return

        self.refresh()
        if select_paths:
            self._select_paths(select_paths)
        self._update_operation_actions()

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel and wait safely for active background transfers and previews before closing."""
        if self._closing_in_progress:
            event.ignore()
            return

        self._closing_in_progress = True
        try:
            if self.actions_controller.is_paste_busy():
                if not self._confirm_shutdown(self):
                    event.ignore()
                    return

                if not self.actions_controller.cancel_and_wait(timeout_ms=self._shutdown_wait_ms):
                    self.show_notice(
                        "A file operation is still finishing; please wait before closing the window."
                    )
                    event.ignore()
                    return

            if not self.details_panel.shutdown(timeout_ms=self._shutdown_wait_ms):
                self.show_notice(
                    "A file preview is still finishing; please wait before closing the window."
                )
                event.ignore()
                return

            if not self.storage_view.shutdown(timeout_ms=self._shutdown_wait_ms):
                self.show_notice(
                    "A storage analysis scan is still finishing; please wait before closing the window."
                )
                event.ignore()
                return

            self.actions_controller.mark_shutting_down()
            self._stop_content_animations()
            stop_widget_animations(self.breadcrumbs.trail_container(), restore=True)
            self.details_panel.stop_animations()
            super().closeEvent(event)
        finally:
            self._closing_in_progress = False

    def _select_paths(self, target_paths: list[Path]) -> None:
        """Select matching items by path in the active view after an operation."""
        wanted = {_norm_path(p) for p in target_paths}
        matching_rows: list[int] = []
        for proxy_row in range(self._proxy_model.rowCount()):
            entry = self._proxy_model.entry_at_proxy_index(
                self._proxy_model.index(proxy_row, 0)
            )
            if entry is not None and _norm_path(entry.path) in wanted:
                matching_rows.append(proxy_row)

        if not matching_rows and self._proxy_model.search_query():
            self.clear_search(restore_focus=False)
            for proxy_row in range(self._proxy_model.rowCount()):
                entry = self._proxy_model.entry_at_proxy_index(
                    self._proxy_model.index(proxy_row, 0)
                )
                if entry is not None and _norm_path(entry.path) in wanted:
                    matching_rows.append(proxy_row)

        selection_model = self.file_view.selectionModel()
        if selection_model is None or not matching_rows:
            return

        flags = QItemSelectionModel.SelectionFlag.Select
        if self._view_mode == "list":
            flags |= QItemSelectionModel.SelectionFlag.Rows

        selection_model.clearSelection()
        for row in matching_rows:
            idx = self._proxy_model.index(row, 0)
            selection_model.select(idx, flags)

        first_idx = self._proxy_model.index(matching_rows[0], 0)
        selection_model.setCurrentIndex(first_idx, QItemSelectionModel.SelectionFlag.NoUpdate)
        self.active_view().scrollTo(first_idx, QAbstractItemView.ScrollHint.EnsureVisible)

    def _on_selection_changed(self, selected: list[FileEntry]) -> None:
        self.details_panel.show_selection(selected)
        self._update_selection_status(selected)
        self._update_operation_actions()

    def _refresh_selection_and_status(self) -> None:
        selected = self.file_view.selected_entries()
        self.details_panel.show_selection(selected)
        self._update_selection_status(selected)
        self._update_operation_actions()

    def _update_operation_actions(self) -> None:
        in_storage = self._location_mode == "storage"
        in_recent = self._location_mode == "recent"
        has_dir = (self._location_mode == "directory") and (self._current_path is not None)
        selected = [] if in_storage else self.file_view.selected_entries()
        count = len(selected)
        has_clipboard = self.actions_controller.clipboard.has_items
        busy = self.actions_controller.is_paste_busy()
        has_recent_rows = in_recent and self._table_model.rowCount() > 0

        self.new_folder_action.setEnabled(has_dir)
        self.open_action.setEnabled(not in_storage and count == 1)
        self.cut_action.setEnabled(has_dir and count >= 1)
        self.copy_action.setEnabled(
            (not in_storage)
            and count >= 1
            and (not in_recent or all(e.metadata_error is None for e in selected))
        )
        self.paste_action.setEnabled(has_dir and has_clipboard and not busy)
        self.rename_action.setEnabled(has_dir and count == 1)
        self.delete_action.setEnabled(has_dir and count >= 1)
        self.properties_action.setEnabled(not in_storage and count >= 1)

        self.open_location_action.setEnabled(in_recent and count == 1)
        self.remove_recent_action.setEnabled(in_recent and count >= 1 and self._db is not None)
        self.clear_recent_action.setEnabled(has_recent_rows and self._db is not None)
        self.recent_remove_button.setEnabled(in_recent and count >= 1 and self._db is not None)
        self.recent_clear_button.setEnabled(has_recent_rows and self._db is not None)

    def _update_nav_actions(self) -> None:
        in_storage = self._location_mode == "storage"
        in_recent = self._location_mode == "recent"
        self.back_action.setEnabled(self._history_index > 0)
        self.forward_action.setEnabled(
            0 <= self._history_index < len(self._history) - 1
        )
        can_go_up = (
            self._location_mode == "directory"
            and self._current_path is not None
            and _norm_path(self._current_path.parent) != _norm_path(self._current_path)
        )
        self.up_action.setEnabled(can_go_up)
        self.refresh_action.setEnabled(in_recent or in_storage or self._current_path is not None)
        self.list_view_action.setEnabled(not in_storage)
        self.grid_view_action.setEnabled(not in_storage)
        self.search_input.setEnabled(not in_storage)
        self.clear_search_button.setEnabled(not in_storage and bool(self.search_input.text()))
        self._update_operation_actions()

    def _update_directory_status(self, entries: list[FileEntry]) -> None:
        query = self._proxy_model.raw_search_query()
        if query:
            visible_count = self._proxy_model.rowCount()
            prefix = "recent files" if self._location_mode == "recent" else "items"
            self.statusBar().showMessage(
                f"Showing {visible_count} of {len(entries)} {prefix} matching '{query}'"
            )
            return

        if self._location_mode == "recent":
            unavailable_count = sum(1 for item in entries if item.metadata_error is not None)
            if unavailable_count:
                self.statusBar().showMessage(
                    f"Recent Files: {len(entries)} item(s) ({unavailable_count} unavailable)"
                )
            else:
                self.statusBar().showMessage(f"Recent Files: {len(entries)} item(s)")
            return

        folder_count = sum(1 for item in entries if item.is_dir)
        file_count = len(entries) - folder_count
        self.statusBar().showMessage(
            f"{len(entries)} items ({folder_count} folders, {file_count} files)"
        )

    def _update_selection_status(self, selected: list[FileEntry]) -> None:
        if not selected:
            if self._current_path is not None or self._location_mode == "recent":
                entries = [
                    entry
                    for row in range(self._table_model.rowCount())
                    if (entry := self._table_model.entry_at(row)) is not None
                ]
                self._update_directory_status(entries)
            return

        if len(selected) == 1:
            entry = selected[0]
            if entry.is_dir:
                self.statusBar().showMessage(f"Selected folder: {entry.name}")
            else:
                self.statusBar().showMessage(
                    f"Selected: {entry.name} ({format_size(entry.size_bytes)})"
                )
            return

        total_bytes = sum(
            entry.size_bytes for entry in selected if not entry.is_dir and entry.size_bytes is not None
        )
        file_count = sum(1 for entry in selected if not entry.is_dir)
        if file_count > 0:
            self.statusBar().showMessage(
                f"{len(selected)} items selected ({format_size(total_bytes)})"
            )
        else:
            self.statusBar().showMessage(f"{len(selected)} folders selected")
