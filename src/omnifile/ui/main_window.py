"""Main application window for OmniFile Manager."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QItemSelectionModel, QSignalBlocker, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QActionGroup, QKeyEvent, QKeySequence
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QStyle,
    QToolBar,
    QVBoxLayout,
    QWidget,
)

from omnifile.config import APP_NAME
from omnifile.core.file_ops import list_directory
from omnifile.core.formatting import format_size
from omnifile.core.locations import discover_drives, get_standard_locations
from omnifile.core.models import DriveInfo, FileEntry, LocationEntry
from omnifile.storage.database import DatabaseError, DatabaseManager
from omnifile.ui.breadcrumbs import BreadcrumbBar
from omnifile.ui.details_panel import DetailsPanel
from omnifile.ui.file_model import FileSortProxyModel, FileTableModel
from omnifile.ui.file_views import EmptyStateWidget, FileGridView, FileListView
from omnifile.ui.sidebar import SidebarWidget

_WINDOW_STYLESHEET = """
QMainWindow {
    background-color: #f8fafc;
}
QToolBar#NavigationToolBar {
    background-color: #ffffff;
    border-bottom: 1px solid #e2e8f0;
    padding: 6px 8px;
    spacing: 4px;
}
QToolBar#NavigationToolBar QToolButton {
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: 6px;
    padding: 5px;
}
QToolBar#NavigationToolBar QToolButton:hover:enabled {
    background-color: #f1f5f9;
    border-color: #cbd5e1;
}
QToolBar#NavigationToolBar QToolButton:pressed:enabled,
QToolBar#NavigationToolBar QToolButton:checked {
    background-color: #dbeafe;
    border-color: #93c5fd;
    color: #1e3a8a;
}
QWidget#BreadcrumbBar {
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
}
QScrollArea#BreadcrumbScroll {
    background-color: transparent;
}
QPushButton#BreadcrumbButton, QPushButton#BreadcrumbCurrentButton {
    border: none;
    border-radius: 4px;
    padding: 4px 7px;
    color: #334155;
    background-color: transparent;
}
QPushButton#BreadcrumbCurrentButton {
    font-weight: 600;
    color: #0f172a;
}
QPushButton#BreadcrumbButton:hover, QPushButton#BreadcrumbCurrentButton:hover {
    background-color: #e2e8f0;
}
QLabel#BreadcrumbSeparator {
    color: #94a3b8;
    padding: 0 2px;
}
QPushButton#EditPathButton {
    border: none;
    border-left: 1px solid #e2e8f0;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    background-color: transparent;
}
QPushButton#EditPathButton:hover {
    background-color: #e2e8f0;
}
QLineEdit#AddressLineEdit {
    border: none;
    padding: 4px 8px;
    background-color: #ffffff;
    color: #0f172a;
}
QFrame#SearchBarFrame {
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
}
QLineEdit#SearchLineEdit {
    border: none;
    background-color: transparent;
    padding: 4px 6px;
    color: #0f172a;
}
QPushButton#ClearSearchButton {
    border: none;
    border-left: 1px solid #e2e8f0;
    border-top-right-radius: 6px;
    border-bottom-right-radius: 6px;
    padding: 4px 8px;
    color: #475569;
    background-color: transparent;
}
QPushButton#ClearSearchButton:hover:enabled {
    background-color: #e2e8f0;
    color: #0f172a;
}
QPushButton#ClearSearchButton:disabled {
    color: #cbd5e1;
}
QTreeWidget#SidebarTree {
    background-color: #f1f5f9;
    border: none;
    border-right: 1px solid #e2e8f0;
    padding: 6px 4px;
    outline: none;
}
QTreeWidget#SidebarTree::item {
    padding: 5px 6px;
    border-radius: 5px;
    color: #1e293b;
}
QTreeWidget#SidebarTree::item:hover {
    background-color: #e2e8f0;
}
QTreeWidget#SidebarTree::item:selected {
    background-color: #dbeafe;
    color: #1e3a8a;
}
QTableView#FileListView, QListView#FileGridView {
    background-color: #ffffff;
    border: none;
    selection-background-color: #dbeafe;
    selection-color: #1e3a8a;
    color: #0f172a;
    outline: none;
}
QTableView#FileListView::item {
    padding: 4px 8px;
}
QListView#FileGridView::item {
    padding: 6px;
    border-radius: 6px;
}
QTableView#FileListView::item:hover, QListView#FileGridView::item:hover {
    background-color: #f8fafc;
}
QHeaderView::section {
    background-color: #ffffff;
    color: #475569;
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid #e2e8f0;
    border-right: 1px solid #f1f5f9;
}
QWidget#EmptyStateWidget {
    background-color: #ffffff;
}
QLabel#EmptyStateTitle {
    font-size: 15px;
    font-weight: 600;
    color: #1e293b;
}
QLabel#EmptyStateSubtitle {
    color: #64748b;
}
QPushButton#EmptyStateClearButton {
    background-color: #f1f5f9;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 5px 12px;
    color: #0f172a;
}
QPushButton#EmptyStateClearButton:hover {
    background-color: #e2e8f0;
}
QWidget#DetailsPanel {
    background-color: #f8fafc;
    border-left: 1px solid #e2e8f0;
}
QLabel#DetailsPanelHeader {
    background-color: #ffffff;
    border-bottom: 1px solid #e2e8f0;
    padding: 8px 14px;
    font-weight: 600;
    color: #334155;
}
QScrollArea#DetailsScrollArea {
    background-color: #f8fafc;
}
QLabel#DetailsPlaceholderTitle {
    font-size: 14px;
    font-weight: 600;
    color: #334155;
}
QLabel#DetailsPlaceholderHint {
    color: #64748b;
}
QLabel#DetailsItemName {
    font-size: 14px;
    font-weight: 600;
    color: #0f172a;
}
QLabel#DetailsFieldKey {
    color: #64748b;
    font-weight: 600;
}
QLabel#DetailsFieldValue {
    color: #1e293b;
}
QLabel#DetailsWarningLabel {
    background-color: #fef3c7;
    border: 1px solid #fcd34d;
    border-radius: 6px;
    padding: 6px 8px;
    color: #92400e;
}
QFrame#DetailsDivider {
    color: #e2e8f0;
}
QFrame#InlineNoticeBanner {
    background-color: #fef3c7;
    border-bottom: 1px solid #fcd34d;
    padding: 4px 8px;
}
QLabel#InlineNoticeLabel {
    color: #92400e;
}
QStatusBar {
    background-color: #ffffff;
    border-top: 1px solid #e2e8f0;
    color: #475569;
}
"""


def _norm_path(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


class _SearchLineEdit(QLineEdit):
    """Search input that clears or returns focus to the file area on Escape."""

    escape_pressed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            return
        super().keyPressEvent(event)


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
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._show_hidden = False
        self._view_mode = "list"
        self._history: list[Path] = []
        self._history_index: int = -1
        self._current_path: Path | None = None

        if self._db is not None:
            try:
                prefs = self._db.load_preferences()
                self._show_hidden = prefs.show_hidden
                self._view_mode = prefs.view_mode
            except DatabaseError:
                self._show_hidden = False
                self._view_mode = "list"

        self.setWindowTitle(APP_NAME)
        self.resize(1120, 700)
        self.setMinimumSize(860, 540)
        self.setStyleSheet(_WINDOW_STYLESHEET)

        self._table_model = FileTableModel(self)
        self._proxy_model = FileSortProxyModel(self)

        self._search_timer = QTimer(self)
        self._search_timer.setSingleShot(True)
        self._search_timer.setInterval(max(0, search_debounce_ms))
        self._search_timer.timeout.connect(self._apply_search_filter)

        self._build_toolbar()
        self._build_central_layout(locations_provider, drives_provider)
        self._build_status_bar()
        self._connect_signals()

        self.set_view_mode(self._view_mode, persist=False)
        self._load_initial_directory(initial_dir)

    def _build_toolbar(self) -> None:
        toolbar = QToolBar("Navigation", self)
        toolbar.setObjectName("NavigationToolBar")
        toolbar.setMovable(False)
        toolbar.setFloatable(False)
        toolbar.setIconSize(QSize(18, 18))

        style = self.style()

        self.back_action = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_ArrowBack),
            "Back",
            self,
        )
        self.back_action.setShortcut(QKeySequence("Alt+Left"))
        self.back_action.setToolTip("Back (Alt+Left)")

        self.forward_action = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_ArrowForward),
            "Forward",
            self,
        )
        self.forward_action.setShortcut(QKeySequence("Alt+Right"))
        self.forward_action.setToolTip("Forward (Alt+Right)")

        self.up_action = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_ArrowUp),
            "Up",
            self,
        )
        self.up_action.setShortcut(QKeySequence("Alt+Up"))
        self.up_action.setToolTip("Up to parent folder (Alt+Up)")

        self.refresh_action = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_BrowserReload),
            "Refresh",
            self,
        )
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

        self.list_view_action = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_FileDialogDetailedView),
            "List",
            self,
        )
        self.list_view_action.setCheckable(True)
        self.list_view_action.setToolTip("List View")

        self.grid_view_action = QAction(
            style.standardIcon(QStyle.StandardPixmap.SP_FileDialogListView),
            "Grid",
            self,
        )
        self.grid_view_action.setCheckable(True)
        self.grid_view_action.setToolTip("Grid View")

        view_group = QActionGroup(self)
        view_group.setExclusive(True)
        view_group.addAction(self.list_view_action)
        view_group.addAction(self.grid_view_action)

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
        toolbar.addSeparator()
        toolbar.addWidget(search_frame)
        self.addToolBar(Qt.ToolBarArea.TopToolBarArea, toolbar)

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

        self.view_stack = QStackedWidget(center_pane)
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

        center_layout.addWidget(self.notice_banner)
        center_layout.addWidget(self.view_stack, 1)

        self.details_panel = DetailsPanel(
            self.splitter,
            icon_lookup=self._table_model.icon_for_entry,
        )
        self.details_panel.setMinimumWidth(210)
        self.details_panel.setMaximumWidth(380)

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

        self.search_input.textChanged.connect(self._on_search_text_changed)
        self.search_input.returnPressed.connect(self._apply_search_filter)
        self.search_input.escape_pressed.connect(self._on_search_escape)
        self.clear_search_button.clicked.connect(lambda: self.clear_search(restore_focus=True))
        self.empty_state.clear_search_requested.connect(
            lambda: self.clear_search(restore_focus=True)
        )

        self.sidebar.location_selected.connect(self.navigate_to)
        self.breadcrumbs.path_selected.connect(self.navigate_to)
        self.file_view.entry_activated.connect(self._on_entry_activated)
        self.grid_view.entry_activated.connect(self._on_entry_activated)
        self.file_view.selection_changed_entries.connect(self._on_selection_changed)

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
        """Return the active directory currently displayed."""
        return self._current_path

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

    def set_view_mode(self, mode: str, *, persist: bool = True) -> None:
        """Switch between 'list' and 'grid' views without reloading the directory."""
        normalized = mode if mode in {"list", "grid"} else "list"
        self._view_mode = normalized
        self.list_view_action.setChecked(normalized == "list")
        self.grid_view_action.setChecked(normalized == "grid")

        if normalized == "list":
            self._ensure_full_row_selection()

        self._sync_view_stack()
        self._scroll_selection_into_view()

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
        if self._proxy_model.rowCount() == 0:
            query = self._proxy_model.raw_search_query()
            if query:
                self.empty_state.set_no_search_results(query)
            else:
                self.empty_state.set_empty_folder()
            self.view_stack.setCurrentWidget(self.empty_state)
            return

        self.view_stack.setCurrentWidget(
            self.grid_view if self._view_mode == "grid" else self.file_view
        )

    def _focus_search(self) -> None:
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

    def navigate_to(self, path: Path | str, *, record_history: bool = True) -> bool:
        """Navigate to `path`, returning True on success or False on access/validation error."""
        raw_path = path if isinstance(path, Path) else Path(path)
        target = Path(os.path.abspath(str(raw_path)))

        listing = list_directory(target, include_hidden=self._show_hidden)
        if listing.error is not None:
            error_msg = f"Cannot open '{target}': {listing.error}"
            self.show_notice(error_msg)
            self.statusBar().showMessage(error_msg, 5000)
            if self._current_path is not None:
                self.sidebar.highlight_path(self._current_path)
            self._update_nav_actions()
            return False

        changed_directory = (
            self._current_path is None
            or _norm_path(self._current_path) != _norm_path(target)
        )
        self._current_path = target

        if listing.skipped_count > 0:
            self.show_notice(
                f"{listing.skipped_count} item(s) in '{target.name or target}' "
                "could not be inspected due to permissions."
            )
        else:
            self.clear_notice()

        if record_history:
            if self._history_index == -1 or _norm_path(self._history[self._history_index]) != _norm_path(target):
                self._history = self._history[: self._history_index + 1]
                self._history.append(target)
                self._history_index = len(self._history) - 1

        if changed_directory:
            self._search_timer.stop()
            with QSignalBlocker(self.search_input):
                self.search_input.clear()
            self.clear_search_button.setEnabled(False)
            self._proxy_model.set_search_query("")

        self._table_model.set_entries(listing.entries)
        self.breadcrumbs.set_path(target)
        self.sidebar.highlight_path(target)
        self._update_nav_actions()
        self._sync_view_stack()
        self._refresh_selection_and_status()

        if self._db is not None:
            try:
                self._db.set_preference("last_directory", str(target))
            except DatabaseError:
                pass

        return True

    def go_back(self) -> bool:
        """Navigate back in folder history."""
        if self._history_index <= 0:
            return False
        previous_index = self._history_index
        self._history_index -= 1
        if self.navigate_to(self._history[self._history_index], record_history=False):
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
        if self.navigate_to(self._history[self._history_index], record_history=False):
            return True
        self._history_index = previous_index
        self._update_nav_actions()
        return False

    def go_up(self) -> bool:
        """Navigate to the parent directory of the current folder."""
        if self._current_path is None:
            return False
        parent = self._current_path.parent
        if _norm_path(parent) == _norm_path(self._current_path):
            return False
        return self.navigate_to(parent)

    def refresh(self) -> None:
        """Reload the current folder and refresh sidebar locations/drives."""
        self.sidebar.refresh_locations()
        if self._current_path is not None:
            self.navigate_to(self._current_path, record_history=False)

    def _on_entry_activated(self, entry: FileEntry) -> None:
        if entry.is_dir:
            self.navigate_to(entry.path)
        else:
            size_text = format_size(entry.size_bytes, is_dir=False)
            self.statusBar().showMessage(f"File: {entry.name} ({size_text})", 4000)

    def _on_selection_changed(self, selected: list[FileEntry]) -> None:
        self.details_panel.show_selection(selected)
        self._update_selection_status(selected)

    def _refresh_selection_and_status(self) -> None:
        selected = self.file_view.selected_entries()
        self.details_panel.show_selection(selected)
        self._update_selection_status(selected)

    def _update_nav_actions(self) -> None:
        self.back_action.setEnabled(self._history_index > 0)
        self.forward_action.setEnabled(
            0 <= self._history_index < len(self._history) - 1
        )
        can_go_up = (
            self._current_path is not None
            and _norm_path(self._current_path.parent) != _norm_path(self._current_path)
        )
        self.up_action.setEnabled(can_go_up)
        self.refresh_action.setEnabled(self._current_path is not None)

    def _update_directory_status(self, entries: list[FileEntry]) -> None:
        query = self._proxy_model.raw_search_query()
        if query:
            visible_count = self._proxy_model.rowCount()
            self.statusBar().showMessage(
                f"Showing {visible_count} of {len(entries)} items matching '{query}'"
            )
            return

        folder_count = sum(1 for item in entries if item.is_dir)
        file_count = len(entries) - folder_count
        self.statusBar().showMessage(
            f"{len(entries)} items ({folder_count} folders, {file_count} files)"
        )

    def _update_selection_status(self, selected: list[FileEntry]) -> None:
        if not selected:
            if self._current_path is not None:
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
