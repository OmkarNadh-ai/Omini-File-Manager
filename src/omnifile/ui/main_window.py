"""Main application window for OmniFile Manager."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSize, Qt
from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QPushButton,
    QSplitter,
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
from omnifile.ui.file_model import FileSortProxyModel, FileTableModel
from omnifile.ui.file_views import FileListView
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
QToolBar#NavigationToolBar QToolButton:pressed:enabled {
    background-color: #e2e8f0;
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
QTableView#FileListView {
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
QTableView#FileListView::item:hover {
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


class MainWindow(QMainWindow):
    """Primary desktop window hosting navigation toolbar, sidebar, breadcrumbs, and list view."""

    def __init__(
        self,
        *,
        db: DatabaseManager | None = None,
        initial_dir: Path | None = None,
        locations_provider: Callable[[], list[LocationEntry]] = get_standard_locations,
        drives_provider: Callable[[], list[DriveInfo]] = discover_drives,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._db = db
        self._show_hidden = False
        self._history: list[Path] = []
        self._history_index: int = -1
        self._current_path: Path | None = None

        if self._db is not None:
            try:
                self._show_hidden = self._db.load_preferences().show_hidden
            except DatabaseError:
                self._show_hidden = False

        self.setWindowTitle(APP_NAME)
        self.resize(1120, 700)
        self.setMinimumSize(820, 520)
        self.setStyleSheet(_WINDOW_STYLESHEET)

        self._table_model = FileTableModel(self)
        self._proxy_model = FileSortProxyModel(self)

        self._build_toolbar()
        self._build_central_layout(locations_provider, drives_provider)
        self._build_status_bar()
        self._connect_signals()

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

        self.breadcrumbs = BreadcrumbBar(self)

        toolbar.addAction(self.back_action)
        toolbar.addAction(self.forward_action)
        toolbar.addAction(self.up_action)
        toolbar.addAction(self.refresh_action)
        toolbar.addSeparator()
        toolbar.addWidget(self.breadcrumbs)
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
        self.sidebar.setMaximumWidth(360)

        right_pane = QWidget(self.splitter)
        right_layout = QVBoxLayout(right_pane)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(0)

        self.notice_banner = QFrame(right_pane)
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

        self.file_view = FileListView(self._table_model, self._proxy_model, right_pane)

        right_layout.addWidget(self.notice_banner)
        right_layout.addWidget(self.file_view, 1)

        self.splitter.addWidget(self.sidebar)
        self.splitter.addWidget(right_pane)
        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([230, 890])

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

        self.sidebar.location_selected.connect(self.navigate_to)
        self.breadcrumbs.path_selected.connect(self.navigate_to)
        self.file_view.entry_activated.connect(self._on_entry_activated)
        self.file_view.selection_changed_entries.connect(self._update_selection_status)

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

        self._table_model.set_entries(listing.entries)
        self.breadcrumbs.set_path(target)
        self.sidebar.highlight_path(target)
        self._update_nav_actions()
        self._update_directory_status(listing.entries)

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
