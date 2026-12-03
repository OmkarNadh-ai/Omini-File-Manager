"""List and Grid view widgets sharing a single Qt directory model."""

from __future__ import annotations

from PySide6.QtCore import QItemSelectionModel, QModelIndex, QPoint, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHeaderView,
    QLabel,
    QListView,
    QPushButton,
    QTableView,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.models import FileEntry
from omnifile.ui.file_model import FileSortProxyModel, FileTableModel
from omnifile.ui.icons import get_icon
from omnifile.ui.theme import ThemeTokens, get_active_tokens


def _selected_entries_from_view(
    selection_model: QItemSelectionModel | None,
    proxy_model: FileSortProxyModel,
) -> list[FileEntry]:
    """Resolve currently selected rows from a shared selection model across List and Grid views."""
    if selection_model is None:
        return []
    entries: list[FileEntry] = []
    seen_rows: set[int] = set()
    for index in selection_model.selectedIndexes():
        row = index.row()
        if row in seen_rows:
            continue
        seen_rows.add(row)
        entry = proxy_model.entry_at_proxy_index(proxy_model.index(row, 0))
        if entry is not None:
            entries.append(entry)
    return entries


class FileListView(QTableView):
    """QTableView-based details list view displaying Name, Type, Size, and Date Modified."""

    entry_activated = Signal(object)
    selection_changed_entries = Signal(list)
    context_menu_requested = Signal(object, bool)

    def __init__(
        self,
        table_model: FileTableModel,
        proxy_model: FileSortProxyModel,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._table_model = table_model
        self._proxy_model = proxy_model

        if self._proxy_model.sourceModel() is not self._table_model:
            self._proxy_model.setSourceModel(self._table_model)
        self.setModel(self._proxy_model)

        self.setObjectName("FileListView")
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setShowGrid(False)
        self.setAlternatingRowColors(False)
        self.setWordWrap(False)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setIconSize(QSize(20, 20))
        self.setSortingEnabled(True)
        self.sortByColumn(0, Qt.SortOrder.AscendingOrder)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)

        vertical_header = self.verticalHeader()
        vertical_header.setVisible(False)
        vertical_header.setDefaultSectionSize(28)

        header = self.horizontalHeader()
        header.setHighlightSections(False)
        header.setStretchLastSection(False)
        header.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        header.setSectionResizeMode(1, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Interactive)
        header.setSectionResizeMode(3, QHeaderView.ResizeMode.Interactive)

        self.setColumnWidth(1, 160)
        self.setColumnWidth(2, 100)
        self.setColumnWidth(3, 155)

        self.doubleClicked.connect(self._on_double_clicked)
        self.selectionModel().selectionChanged.connect(self._on_selection_changed)

    def selected_entries(self) -> list[FileEntry]:
        """Return the currently selected FileEntry items in display order."""
        return _selected_entries_from_view(self.selectionModel(), self._proxy_model)

    def _on_double_clicked(self, index: QModelIndex) -> None:
        entry = self._proxy_model.entry_at_proxy_index(index)
        if entry is not None:
            self.entry_activated.emit(entry)

    def _on_selection_changed(self) -> None:
        self.selection_changed_entries.emit(self.selected_entries())

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        index = self.indexAt(pos)
        has_item = index.isValid()
        if has_item:
            sel_model = self.selectionModel()
            if sel_model is not None and not sel_model.isSelected(index):
                sel_model.select(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect
                    | QItemSelectionModel.SelectionFlag.Rows,
                )
        self.context_menu_requested.emit(self.viewport().mapToGlobal(pos), has_item)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            selected = self.selected_entries()
            if len(selected) == 1:
                self.entry_activated.emit(selected[0])
                return
        super().keyPressEvent(event)


class FileGridView(QListView):
    """QListView-based icon grid view sharing the active FileSortProxyModel."""

    entry_activated = Signal(object)
    context_menu_requested = Signal(object, bool)

    def __init__(
        self,
        proxy_model: FileSortProxyModel,
        selection_model: QItemSelectionModel | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._proxy_model = proxy_model

        self.setObjectName("FileGridView")
        self.setModel(self._proxy_model)
        if selection_model is not None:
            self.setSelectionModel(selection_model)

        self.setViewMode(QListView.ViewMode.IconMode)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setMovement(QListView.Movement.Static)
        self.setWrapping(True)
        self.setWordWrap(True)
        self.setTextElideMode(Qt.TextElideMode.ElideRight)
        self.setIconSize(QSize(48, 48))
        self.setGridSize(QSize(116, 104))
        self.setSpacing(8)
        self.setUniformItemSizes(True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)

        self.doubleClicked.connect(self._on_double_clicked)
        self.customContextMenuRequested.connect(self._on_context_menu_requested)

    def selected_entries(self) -> list[FileEntry]:
        """Return the currently selected FileEntry items in display order."""
        return _selected_entries_from_view(self.selectionModel(), self._proxy_model)

    def _on_double_clicked(self, index: QModelIndex) -> None:
        entry = self._proxy_model.entry_at_proxy_index(index)
        if entry is not None:
            self.entry_activated.emit(entry)

    def _on_context_menu_requested(self, pos: QPoint) -> None:
        index = self.indexAt(pos)
        has_item = index.isValid()
        if has_item:
            sel_model = self.selectionModel()
            if sel_model is not None and not sel_model.isSelected(index):
                sel_model.select(
                    index,
                    QItemSelectionModel.SelectionFlag.ClearAndSelect,
                )
        self.context_menu_requested.emit(self.viewport().mapToGlobal(pos), has_item)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            selected = self.selected_entries()
            if len(selected) == 1:
                self.entry_activated.emit(selected[0])
                return
        super().keyPressEvent(event)


class EmptyStateWidget(QWidget):
    """Centered empty-folder or no-search-results placeholder."""

    clear_search_requested = Signal()
    context_menu_requested = Signal(object, bool)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("EmptyStateWidget")
        self._tokens: ThemeTokens = get_active_tokens()
        self._current_icon_name: str = "folder"
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(
            lambda pos: self.context_menu_requested.emit(self.mapToGlobal(pos), False)
        )

        layout = QVBoxLayout(self)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        layout.setSpacing(8)
        layout.setContentsMargins(24, 24, 24, 24)

        self._icon_label = QLabel(self)
        self._icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._update_icon()

        self._title_label = QLabel("This folder is empty", self)
        self._title_label.setObjectName("EmptyStateTitle")
        self._title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._subtitle_label = QLabel("", self)
        self._subtitle_label.setObjectName("EmptyStateSubtitle")
        self._subtitle_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._subtitle_label.setWordWrap(True)

        self._clear_button = QPushButton("Clear search", self)
        self._clear_button.setObjectName("EmptyStateClearButton")
        self._clear_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self._clear_button.clicked.connect(self.clear_search_requested.emit)
        self._clear_button.setVisible(False)

        layout.addWidget(self._icon_label)
        layout.addWidget(self._title_label)
        layout.addWidget(self._subtitle_label)
        layout.addWidget(self._clear_button, 0, Qt.AlignmentFlag.AlignCenter)

    def _update_icon(self) -> None:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        self._icon_label.setPixmap(
            get_icon(self._current_icon_name, color=self._tokens.text_muted, size=40, dpr=dpr).pixmap(
                QSize(40, 40), dpr
            )
        )

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Refresh empty-state placeholder icon to match `tokens`."""
        self._tokens = tokens
        self._update_icon()

    def set_empty_folder(self) -> None:
        """Display the empty-directory state."""
        self._current_icon_name = "folder"
        self._update_icon()
        self._title_label.setText("This folder is empty")
        self._subtitle_label.setText("There are no visible items in this directory.")
        self._clear_button.setVisible(False)

    def set_empty_recent(self) -> None:
        """Display the empty Recent Files history state."""
        self._current_icon_name = "recent"
        self._update_icon()
        self._title_label.setText("No recent files")
        self._subtitle_label.setText("Files you open will appear here for quick access.")
        self._clear_button.setVisible(False)

    def set_no_search_results(self, query: str) -> None:
        """Display the no-search-matches state with a quick clear button."""
        self._current_icon_name = "search"
        self._update_icon()
        self._title_label.setText("No matching items found")
        self._subtitle_label.setText(f'No files or folders match "{query}".')
        self._clear_button.setVisible(True)
