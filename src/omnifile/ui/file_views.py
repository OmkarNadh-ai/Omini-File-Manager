"""List view widget for browsing files and folders."""

from __future__ import annotations

from PySide6.QtCore import QModelIndex, QSize, Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import QAbstractItemView, QHeaderView, QTableView, QWidget

from omnifile.core.models import FileEntry
from omnifile.ui.file_model import FileSortProxyModel, FileTableModel


class FileListView(QTableView):
    """QTableView-based details list view displaying Name, Type, Size, and Date Modified."""

    entry_activated = Signal(object)
    selection_changed_entries = Signal(list)

    def __init__(
        self,
        table_model: FileTableModel,
        proxy_model: FileSortProxyModel,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._table_model = table_model
        self._proxy_model = proxy_model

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
        entries: list[FileEntry] = []
        for index in self.selectionModel().selectedRows():
            entry = self._proxy_model.entry_at_proxy_index(index)
            if entry is not None:
                entries.append(entry)
        return entries

    def _on_double_clicked(self, index: QModelIndex) -> None:
        entry = self._proxy_model.entry_at_proxy_index(index)
        if entry is not None:
            self.entry_activated.emit(entry)

    def _on_selection_changed(self) -> None:
        self.selection_changed_entries.emit(self.selected_entries())

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            selected = self.selected_entries()
            if len(selected) == 1:
                self.entry_activated.emit(selected[0])
                return
        super().keyPressEvent(event)
