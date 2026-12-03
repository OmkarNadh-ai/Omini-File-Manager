"""Left navigation sidebar showing standard user locations and logical drives."""

from __future__ import annotations

import os
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Signal
from PySide6.QtGui import QBrush, QFont, QIcon
from PySide6.QtWidgets import (
    QPushButton,
    QTreeWidget,
    QTreeWidgetItem,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.formatting import format_size
from omnifile.core.locations import discover_drives, get_standard_locations
from omnifile.core.models import DriveInfo, LocationEntry
from omnifile.ui.icons import get_icon
from omnifile.ui.theme import ThemeTokens, get_active_tokens, parse_color

_PATH_ROLE = Qt.ItemDataRole.UserRole + 1
_ICON_ROLE = Qt.ItemDataRole.UserRole + 2
_STATE_ROLE = Qt.ItemDataRole.UserRole + 3


def _norm_path(path: Path) -> str:
    """Normalize a Path for case-insensitive Windows sidebar matching."""
    return os.path.normcase(os.path.abspath(str(path)))


class SidebarWidget(QWidget):
    """Sidebar displaying standard locations (Home, Desktop, etc.), Recent Files, Storage Analysis, and drives."""

    location_selected = Signal(object)
    recent_files_requested = Signal()
    storage_analysis_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        locations_provider: Callable[[], list[LocationEntry]] = get_standard_locations,
        drives_provider: Callable[[], list[DriveInfo]] = discover_drives,
    ) -> None:
        super().__init__(parent)
        self._locations_provider = locations_provider
        self._drives_provider = drives_provider
        self._tokens: ThemeTokens = get_active_tokens()
        self._path_items: dict[str, QTreeWidgetItem] = {}

        self.setObjectName("SidebarWidget")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        self.recent_button = QPushButton("Recent Files", self)
        self.recent_button.setObjectName("SidebarRecentButton")
        self.recent_button.setCheckable(True)
        self.recent_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.recent_button.setIconSize(QSize(18, 18))
        self.recent_button.clicked.connect(self._on_recent_clicked)

        self.storage_button = QPushButton("Storage Analysis", self)
        self.storage_button.setObjectName("SidebarStorageButton")
        self.storage_button.setCheckable(True)
        self.storage_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.storage_button.setIconSize(QSize(18, 18))
        self.storage_button.clicked.connect(self._on_storage_clicked)

        self._tree = QTreeWidget(self)
        self._tree.setObjectName("SidebarTree")
        self._tree.setHeaderHidden(True)
        self._tree.setRootIsDecorated(False)
        self._tree.setIndentation(0)
        self._tree.setIconSize(QSize(18, 18))
        self._tree.setUniformRowHeights(True)
        self._tree.setExpandsOnDoubleClick(False)
        self._tree.itemClicked.connect(self._on_item_clicked)

        layout.addWidget(self.recent_button)
        layout.addWidget(self.storage_button)
        layout.addWidget(self._tree, 1)
        self.refresh_locations()
        self._apply_button_icons()

    def _apply_button_icons(self) -> None:
        self.recent_button.setIcon(
            get_icon("recent", color=self._tokens.text_secondary, size=18)
        )
        self.storage_button.setIcon(
            get_icon("storage", color=self._tokens.text_secondary, size=18)
        )

    @staticmethod
    def _location_icon_name(kind: str) -> str:
        mapping = {
            "home": "home",
            "desktop": "desktop",
            "documents": "documents",
            "downloads": "downloads",
            "pictures": "pictures",
        }
        return mapping.get(kind, "folder")

    @staticmethod
    def _drive_icon_name(drive_type: str) -> str:
        mapping = {
            "cdrom": "optical_drive",
            "network": "network_drive",
        }
        return mapping.get(drive_type, "drive")

    def _themed_tree_icon(self, icon_name: str, *, available: bool) -> QIcon:
        color = self._tokens.text_secondary if available else self._tokens.text_disabled
        return get_icon(icon_name, color=color, size=18)

    def _make_section_header(self, title: str) -> QTreeWidgetItem:
        header = QTreeWidgetItem([title])
        header.setFlags(Qt.ItemFlag.ItemIsEnabled)
        font = QFont(header.font(0))
        font.setBold(True)
        font.setPointSize(max(8, font.pointSize() - 1))
        header.setFont(0, font)
        header.setData(0, _STATE_ROLE, "header")
        header.setForeground(0, QBrush(parse_color(self._tokens.text_muted)))
        return header

    def refresh_locations(self) -> None:
        """Populate Quick Access locations and mounted drives safely."""
        disabled_brush = QBrush(parse_color(self._tokens.text_disabled))
        with QSignalBlocker(self._tree):
            self._tree.clear()
            self._path_items.clear()

            quick_header = self._make_section_header("Quick Access")
            self._tree.addTopLevelItem(quick_header)

            for loc in self._locations_provider():
                label = loc.name if loc.exists else f"{loc.name} (Unavailable)"
                icon_name = self._location_icon_name(loc.kind)
                item = QTreeWidgetItem([label])
                item.setData(0, _PATH_ROLE, loc.path)
                item.setData(0, _ICON_ROLE, icon_name)
                item.setData(0, _STATE_ROLE, "normal" if loc.exists else "unavailable")
                item.setIcon(0, self._themed_tree_icon(icon_name, available=loc.exists))
                item.setToolTip(
                    0,
                    str(loc.path) if loc.exists else f"Unavailable: {loc.path}",
                )
                if not loc.exists:
                    item.setForeground(0, disabled_brush)
                quick_header.addChild(item)
                self._path_items.setdefault(_norm_path(loc.path), item)

            drives_header = self._make_section_header("This PC")
            self._tree.addTopLevelItem(drives_header)

            for drive in self._drives_provider():
                if drive.label:
                    text = f"{drive.label} ({drive.letter})"
                else:
                    text = f"Drive ({drive.letter})"
                if not drive.is_accessible:
                    text = f"{text} (Unavailable)"

                icon_name = self._drive_icon_name(drive.drive_type)
                item = QTreeWidgetItem([text])
                item.setData(0, _PATH_ROLE, drive.path)
                item.setData(0, _ICON_ROLE, icon_name)
                item.setData(0, _STATE_ROLE, "normal" if drive.is_accessible else "unavailable")
                item.setIcon(0, self._themed_tree_icon(icon_name, available=drive.is_accessible))

                if drive.is_accessible and drive.total_bytes is not None:
                    free_str = format_size(drive.free_bytes)
                    total_str = format_size(drive.total_bytes)
                    item.setToolTip(0, f"{drive.path} — {free_str} free of {total_str}")
                elif not drive.is_accessible:
                    item.setForeground(0, disabled_brush)
                    item.setToolTip(0, drive.error or f"Unavailable: {drive.path}")
                else:
                    item.setToolTip(0, str(drive.path))

                drives_header.addChild(item)
                self._path_items.setdefault(_norm_path(drive.path), item)

            quick_header.setExpanded(True)
            drives_header.setExpanded(True)

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update sidebar icons and section foreground colors for `tokens`."""
        self._tokens = tokens
        self._apply_button_icons()
        header_brush = QBrush(parse_color(tokens.text_muted))
        disabled_brush = QBrush(parse_color(tokens.text_disabled))
        normal_brush = QBrush()
        with QSignalBlocker(self._tree):
            for top_idx in range(self._tree.topLevelItemCount()):
                top_item = self._tree.topLevelItem(top_idx)
                if top_item is None:
                    continue
                top_item.setForeground(0, header_brush)
                for child_idx in range(top_item.childCount()):
                    child = top_item.child(child_idx)
                    if child is None:
                        continue
                    available = child.data(0, _STATE_ROLE) != "unavailable"
                    child.setForeground(0, normal_brush if available else disabled_brush)
                    icon_name = child.data(0, _ICON_ROLE)
                    if isinstance(icon_name, str):
                        child.setIcon(0, self._themed_tree_icon(icon_name, available=available))

    def highlight_path(self, path: Path) -> None:
        """Highlight the sidebar item matching `path`, or clear selection if none matches."""
        with QSignalBlocker(self.recent_button):
            self.recent_button.setChecked(False)
        with QSignalBlocker(self.storage_button):
            self.storage_button.setChecked(False)
        key = _norm_path(path)
        item = self._path_items.get(key)
        with QSignalBlocker(self._tree):
            if item is not None:
                self._tree.setCurrentItem(item)
            else:
                self._tree.clearSelection()
                self._tree.setCurrentItem(None)

    def highlight_recent(self) -> None:
        """Highlight the Recent Files navigation entry and clear folder selection."""
        with QSignalBlocker(self._tree):
            self._tree.clearSelection()
            self._tree.setCurrentItem(None)
        with QSignalBlocker(self.storage_button):
            self.storage_button.setChecked(False)
        with QSignalBlocker(self.recent_button):
            self.recent_button.setChecked(True)

    def highlight_storage_analysis(self) -> None:
        """Highlight the Storage Analysis navigation entry and clear folder selection."""
        with QSignalBlocker(self._tree):
            self._tree.clearSelection()
            self._tree.setCurrentItem(None)
        with QSignalBlocker(self.recent_button):
            self.recent_button.setChecked(False)
        with QSignalBlocker(self.storage_button):
            self.storage_button.setChecked(True)

    def _on_recent_clicked(self) -> None:
        self.highlight_recent()
        self.recent_files_requested.emit()

    def _on_storage_clicked(self) -> None:
        self.highlight_storage_analysis()
        self.storage_analysis_requested.emit()

    def _on_item_clicked(self, item: QTreeWidgetItem, _column: int) -> None:
        target = item.data(0, _PATH_ROLE)
        if isinstance(target, Path):
            self.location_selected.emit(target)

    def item_count(self) -> int:
        """Return total number of navigable location and drive items."""
        return len(self._path_items)
