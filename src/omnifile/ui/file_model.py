"""Qt item model and sort proxy for directory listings."""

from __future__ import annotations

from typing import Any

from PySide6.QtCore import QAbstractTableModel, QFileInfo, QModelIndex, QObject, QSortFilterProxyModel, Qt
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QFileIconProvider

from omnifile.core.formatting import classify_file_type, format_size, format_timestamp
from omnifile.core.models import FileEntry

ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1
SORT_ROLE = Qt.ItemDataRole.UserRole + 2

_COLUMNS: tuple[str, ...] = ("Name", "Type", "Size", "Date Modified")


class FileTableModel(QAbstractTableModel):
    """Table model displaying Name, Type, Size, and Date Modified for FileEntry items."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._entries: list[FileEntry] = []
        self._icon_provider = QFileIconProvider()
        self._icon_cache: dict[tuple[bool, str], QIcon] = {}

    def rowCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(self._entries)

    def columnCount(self, parent: QModelIndex = QModelIndex()) -> int:
        if parent.isValid():
            return 0
        return len(_COLUMNS)

    def headerData(
        self,
        section: int,
        orientation: Qt.Orientation,
        role: int = Qt.ItemDataRole.DisplayRole,
    ) -> Any:
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.DisplayRole:
            if 0 <= section < len(_COLUMNS):
                return _COLUMNS[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            if section == 2:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def set_entries(self, entries: list[FileEntry]) -> None:
        """Replace the model contents with a new directory listing."""
        self.beginResetModel()
        self._entries = list(entries)
        self.endResetModel()

    def clear(self) -> None:
        """Remove all entries from the model."""
        self.beginResetModel()
        self._entries = []
        self.endResetModel()

    def entry_at(self, row: int) -> FileEntry | None:
        """Return the FileEntry at the given source row index."""
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def _icon_for_entry(self, entry: FileEntry) -> QIcon:
        """Return a cached native icon without probing locked or slow target files."""
        key = (entry.is_dir, "" if entry.is_dir else entry.extension)
        cached = self._icon_cache.get(key)
        if cached is not None:
            return cached

        if entry.is_dir:
            icon = self._icon_provider.icon(QFileIconProvider.IconType.Folder)
        elif entry.extension:
            icon = self._icon_provider.icon(QFileInfo(f"item{entry.extension}"))
            if icon.isNull():
                icon = self._icon_provider.icon(QFileIconProvider.IconType.File)
        else:
            icon = self._icon_provider.icon(QFileIconProvider.IconType.File)

        self._icon_cache[key] = icon
        return icon

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None

        row = index.row()
        col = index.column()
        if not (0 <= row < len(self._entries)) or not (0 <= col < len(_COLUMNS)):
            return None

        entry = self._entries[row]

        if role == ENTRY_ROLE:
            return entry

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return entry.name
            if col == 1:
                return classify_file_type(entry.extension, is_dir=entry.is_dir)
            if col == 2:
                return format_size(entry.size_bytes, is_dir=entry.is_dir)
            if col == 3:
                return format_timestamp(entry.modified_at)

        if role == SORT_ROLE:
            if col == 0:
                return entry.name.casefold()
            if col == 1:
                return classify_file_type(entry.extension, is_dir=entry.is_dir).casefold()
            if col == 2:
                return -1 if entry.is_dir or entry.size_bytes is None else entry.size_bytes
            if col == 3:
                return entry.modified_at.timestamp() if entry.modified_at is not None else 0.0

        if role == Qt.ItemDataRole.DecorationRole and col == 0:
            return self._icon_for_entry(entry)

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col == 2:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.ToolTipRole:
            return str(entry.path)

        return None


class FileSortProxyModel(QSortFilterProxyModel):
    """Sort proxy that keeps folders grouped before files and compares typed sort keys."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def lessThan(self, source_left: QModelIndex, source_right: QModelIndex) -> bool:
        left_entry = source_left.data(ENTRY_ROLE)
        right_entry = source_right.data(ENTRY_ROLE)

        if isinstance(left_entry, FileEntry) and isinstance(right_entry, FileEntry):
            if left_entry.is_dir != right_entry.is_dir:
                ascending = self.sortOrder() == Qt.SortOrder.AscendingOrder
                return left_entry.is_dir if ascending else not left_entry.is_dir

        left_val = source_left.data(SORT_ROLE)
        right_val = source_right.data(SORT_ROLE)

        if left_val is not None and right_val is not None and left_val != right_val:
            return bool(left_val < right_val)

        if isinstance(left_entry, FileEntry) and isinstance(right_entry, FileEntry):
            return left_entry.name.casefold() < right_entry.name.casefold()
        return super().lessThan(source_left, source_right)

    def entry_at_proxy_index(self, proxy_index: QModelIndex) -> FileEntry | None:
        """Resolve a proxy index back to its FileEntry."""
        if not proxy_index.isValid():
            return None
        source_index = self.mapToSource(proxy_index)
        model = self.sourceModel()
        if isinstance(model, FileTableModel):
            return model.entry_at(source_index.row())
        return None
