"""Qt item model and sort proxy for directory listings."""

from __future__ import annotations

import os
from datetime import datetime
from typing import Any

from PySide6.QtCore import QAbstractTableModel, QFileInfo, QModelIndex, QObject, QSortFilterProxyModel, Qt
from PySide6.QtGui import QBrush, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QFileIconProvider

from omnifile.core.formatting import classify_file_type, format_size, format_timestamp
from omnifile.core.models import FileEntry
from omnifile.ui.theme import ThemeTokens, get_active_tokens, parse_color

ENTRY_ROLE = Qt.ItemDataRole.UserRole + 1
SORT_ROLE = Qt.ItemDataRole.UserRole + 2

_COLUMNS: tuple[str, ...] = ("Name", "Type", "Size", "Date Modified")


def _format_entry_tooltip(
    entry: FileEntry,
    *,
    last_opened: datetime | None = None,
) -> str:
    """Build a concise tooltip string from existing FileEntry metadata."""
    type_label = classify_file_type(entry.extension, is_dir=entry.is_dir)
    modified_label = format_timestamp(entry.modified_at)
    lines = [entry.name, f"Type: {type_label}"]
    if not entry.is_dir:
        lines.append(f"Size: {format_size(entry.size_bytes, is_dir=False)}")
    if last_opened is not None:
        lines.append(f"Last Opened: {format_timestamp(last_opened)}")
    else:
        lines.append(f"Modified: {modified_label}")
    if entry.metadata_error:
        lines.append(f"Status: Unavailable ({entry.metadata_error})")
    lines.append(str(entry.path))
    return "\n".join(lines)


class FileTableModel(QAbstractTableModel):
    """Table model displaying Name, Type, Size, and Date Modified / Last Opened."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._entries: list[FileEntry] = []
        self._last_opened: list[datetime | None] = []
        self._recent_mode: bool = False
        self._cut_paths: set[str] = set()
        self._icon_provider = QFileIconProvider()
        self._icon_cache: dict[tuple[bool, str], QIcon] = {}
        self._dimmed_icon_cache: dict[tuple[bool, str], QIcon] = {}
        self._dimmed_foreground: QColor = parse_color(get_active_tokens().text_disabled)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update model disabled/cut item brush colors to match `tokens`."""
        self._dimmed_foreground = parse_color(tokens.text_disabled)
        if self._entries:
            top_left = self.index(0, 0)
            bottom_right = self.index(len(self._entries) - 1, len(_COLUMNS) - 1)
            self.dataChanged.emit(top_left, bottom_right, [Qt.ItemDataRole.ForegroundRole])

    def is_recent_mode(self) -> bool:
        """Return True when displaying virtual Recent Files records."""
        return self._recent_mode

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
                if section == 3 and self._recent_mode:
                    return "Last Opened"
                return _COLUMNS[section]
        if orientation == Qt.Orientation.Horizontal and role == Qt.ItemDataRole.TextAlignmentRole:
            if section == 2:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
        return None

    def set_entries(self, entries: list[FileEntry]) -> None:
        """Replace the model contents with a new directory listing."""
        mode_changed = self._recent_mode
        self.beginResetModel()
        self._recent_mode = False
        self._last_opened = []
        self._entries = list(entries)
        self.endResetModel()
        if mode_changed:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 3, 3)

    def set_recent_entries(
        self,
        entries: list[FileEntry],
        accessed_times: list[datetime | None],
    ) -> None:
        """Replace model contents with virtual Recent Files records ordered newest-first."""
        mode_changed = not self._recent_mode
        self.beginResetModel()
        self._recent_mode = True
        self._entries = list(entries)
        self._last_opened = list(accessed_times)
        self.endResetModel()
        if mode_changed:
            self.headerDataChanged.emit(Qt.Orientation.Horizontal, 3, 3)

    def clear(self) -> None:
        """Remove all entries from the model."""
        self.beginResetModel()
        self._entries = []
        self._last_opened = []
        self.endResetModel()

    def set_cut_paths(self, paths: list[Any]) -> None:
        """Mark paths staged for cutting so both views render them dimmed."""
        normalized = {
            os.path.normcase(os.path.abspath(str(p)))
            for p in paths
        }
        if normalized == self._cut_paths:
            return
        self._cut_paths = normalized
        if self._entries:
            top_left = self.index(0, 0)
            bottom_right = self.index(len(self._entries) - 1, len(_COLUMNS) - 1)
            self.dataChanged.emit(
                top_left,
                bottom_right,
                [Qt.ItemDataRole.ForegroundRole, Qt.ItemDataRole.DecorationRole],
            )

    def is_cut_entry(self, entry: FileEntry) -> bool:
        """Return True if `entry` is currently marked for cutting."""
        if not self._cut_paths:
            return False
        return os.path.normcase(os.path.abspath(str(entry.path))) in self._cut_paths

    def entry_at(self, row: int) -> FileEntry | None:
        """Return the FileEntry at the given source row index."""
        if 0 <= row < len(self._entries):
            return self._entries[row]
        return None

    def icon_for_entry(self, entry: FileEntry, *, dimmed: bool = False) -> QIcon:
        """Return a cached native icon without probing locked or slow target files."""
        key = (entry.is_dir, "" if entry.is_dir else entry.extension)
        cached = self._icon_cache.get(key)
        if cached is None:
            if entry.is_dir:
                icon = self._icon_provider.icon(QFileIconProvider.IconType.Folder)
            elif entry.extension:
                icon = self._icon_provider.icon(QFileInfo(f"item{entry.extension}"))
                if icon.isNull():
                    icon = self._icon_provider.icon(QFileIconProvider.IconType.File)
            else:
                icon = self._icon_provider.icon(QFileIconProvider.IconType.File)
            self._icon_cache[key] = icon
            cached = icon

        if not dimmed:
            return cached

        dimmed_cached = self._dimmed_icon_cache.get(key)
        if dimmed_cached is not None:
            return dimmed_cached

        dimmed_icon = QIcon()
        for size in (20, 48):
            src_pix = cached.pixmap(size, size)
            if src_pix.isNull():
                continue
            target_pix = QPixmap(src_pix.size())
            target_pix.fill(Qt.GlobalColor.transparent)
            painter = QPainter(target_pix)
            painter.setOpacity(0.45)
            painter.drawPixmap(0, 0, src_pix)
            painter.end()
            dimmed_icon.addPixmap(target_pix)
        self._dimmed_icon_cache[key] = dimmed_icon
        return dimmed_icon

    def data(self, index: QModelIndex, role: int = Qt.ItemDataRole.DisplayRole) -> Any:
        if not index.isValid():
            return None

        row = index.row()
        col = index.column()
        if not (0 <= row < len(self._entries)) or not (0 <= col < len(_COLUMNS)):
            return None

        entry = self._entries[row]
        last_opened = (
            self._last_opened[row]
            if self._recent_mode and row < len(self._last_opened)
            else None
        )

        if role == ENTRY_ROLE:
            return entry

        if role == Qt.ItemDataRole.DisplayRole:
            if col == 0:
                return entry.name
            if col == 1:
                type_text = classify_file_type(entry.extension, is_dir=entry.is_dir)
                if self._recent_mode and entry.metadata_error:
                    return f"{type_text} (Unavailable)"
                return type_text
            if col == 2:
                return format_size(entry.size_bytes, is_dir=entry.is_dir)
            if col == 3:
                ts = last_opened if self._recent_mode else entry.modified_at
                return format_timestamp(ts)

        if role == SORT_ROLE:
            if col == 0:
                return entry.name.casefold()
            if col == 1:
                return classify_file_type(entry.extension, is_dir=entry.is_dir).casefold()
            if col == 2:
                return -1 if entry.is_dir or entry.size_bytes is None else entry.size_bytes
            if col == 3:
                ts = last_opened if self._recent_mode else entry.modified_at
                return ts.timestamp() if ts is not None else 0.0

        if role == Qt.ItemDataRole.DecorationRole and col == 0:
            dimmed = self.is_cut_entry(entry) or (self._recent_mode and bool(entry.metadata_error))
            return self.icon_for_entry(entry, dimmed=dimmed)

        if role == Qt.ItemDataRole.ForegroundRole:
            if self.is_cut_entry(entry) or (self._recent_mode and entry.metadata_error):
                return QBrush(self._dimmed_foreground)
            return None

        if role == Qt.ItemDataRole.TextAlignmentRole:
            if col == 2:
                return int(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
            return int(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)

        if role == Qt.ItemDataRole.ToolTipRole:
            return _format_entry_tooltip(
                entry,
                last_opened=last_opened if self._recent_mode else None,
            )

        return None


class FileSortProxyModel(QSortFilterProxyModel):
    """Sort and live-filter proxy sharing a single FileTableModel across List and Grid views."""

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._search_query = ""
        self._raw_search_query = ""
        self.setSortRole(SORT_ROLE)
        self.setDynamicSortFilter(True)

    def search_query(self) -> str:
        """Return the current normalized in-memory search query."""
        return self._search_query

    def raw_search_query(self) -> str:
        """Return the active trimmed search query currently applied by the proxy."""
        return self._raw_search_query

    def set_search_query(self, query: str) -> None:
        """Filter already-loaded entries case-insensitively by filename."""
        raw = query.strip()
        normalized = raw.casefold()
        if normalized == self._search_query and raw == self._raw_search_query:
            return
        if hasattr(self, "beginFilterChange") and hasattr(self, "endFilterChange"):
            self.beginFilterChange()
            self._search_query = normalized
            self._raw_search_query = raw
            self.endFilterChange(QSortFilterProxyModel.Direction.Rows)
        else:
            self._search_query = normalized
            self._raw_search_query = raw
            self.invalidateFilter()

    def filterAcceptsRow(
        self,
        source_row: int,
        source_parent: QModelIndex,  # noqa: ARG002
    ) -> bool:
        if not self._search_query:
            return True
        model = self.sourceModel()
        if isinstance(model, FileTableModel):
            entry = model.entry_at(source_row)
            if entry is not None:
                return self._search_query in entry.name.casefold()
        return True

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
