"""Right-side Details Panel displaying metadata for selected files and folders."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QFileInfo, Qt
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QFileIconProvider,
    QFormLayout,
    QFrame,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QStyle,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.formatting import classify_file_type, format_size, format_timestamp
from omnifile.core.models import FileEntry
from omnifile.ui.preview_widget import PreviewWidget
from omnifile.ui.preview_worker import PreviewLoader


def _norm_path(path: Path) -> str:
    return os.path.normcase(os.path.abspath(str(path)))


class DetailsPanel(QWidget):
    """Displays metadata and status for the active selection without recursive folder scans."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        icon_lookup: Callable[[FileEntry], QIcon] | None = None,
        preview_loader: PreviewLoader | None = None,
        shutdown_wait_ms: int = 1500,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("DetailsPanel")
        self._icon_lookup = icon_lookup
        self._icon_provider = QFileIconProvider()
        self._icon_cache: dict[tuple[bool, str], QIcon] = {}
        self._shutdown_wait_ms = max(10, shutdown_wait_ms)
        self._closing_in_progress = False
        self._active_preview_signature: tuple[str, int | None, float | None] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QLabel("Details", self)
        header.setObjectName("DetailsPanelHeader")
        outer.addWidget(header)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("DetailsPanelStack")

        # Page 0: Placeholder when nothing is selected
        placeholder_page = QWidget(self._stack)
        placeholder_layout = QVBoxLayout(placeholder_page)
        placeholder_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder_layout.setContentsMargins(20, 24, 20, 24)
        placeholder_layout.setSpacing(8)

        placeholder_icon = QLabel(placeholder_page)
        placeholder_icon.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder_icon.setPixmap(
            self.style()
            .standardIcon(QStyle.StandardPixmap.SP_MessageBoxInformation)
            .pixmap(36, 36)
        )

        self._placeholder_title = QLabel("No item selected", placeholder_page)
        self._placeholder_title.setObjectName("DetailsPlaceholderTitle")
        self._placeholder_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._placeholder_hint = QLabel(
            "Select a file or folder to inspect its name, type, size, modified date, and path.",
            placeholder_page,
        )
        self._placeholder_hint.setObjectName("DetailsPlaceholderHint")
        self._placeholder_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder_hint.setWordWrap(True)

        placeholder_layout.addWidget(placeholder_icon)
        placeholder_layout.addWidget(self._placeholder_title)
        placeholder_layout.addWidget(self._placeholder_hint)

        # Page 1: Scrollable details view for single or multi-selection
        scroll = QScrollArea(self._stack)
        scroll.setObjectName("DetailsScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(12)

        self._item_icon_label = QLabel(content)
        self._item_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._item_name_label = QLabel(content)
        self._item_name_label.setObjectName("DetailsItemName")
        self._item_name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._item_name_label.setWordWrap(True)
        self._item_name_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._warning_label = QLabel(content)
        self._warning_label.setObjectName("DetailsWarningLabel")
        self._warning_label.setWordWrap(True)
        self._warning_label.setVisible(False)

        divider = QFrame(content)
        divider.setObjectName("DetailsDivider")
        divider.setFrameShape(QFrame.Shape.HLine)

        form = QFormLayout()
        form.setContentsMargins(0, 4, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        self._type_value = self._make_value_label(content)
        self._size_value = self._make_value_label(content)
        self._modified_value = self._make_value_label(content)
        self._location_value = self._make_value_label(content)

        form.addRow(self._make_key_label("Type", content), self._type_value)
        form.addRow(self._make_key_label("Size", content), self._size_value)
        form.addRow(self._make_key_label("Modified", content), self._modified_value)
        form.addRow(self._make_key_label("Location", content), self._location_value)

        content_layout.addWidget(self._item_icon_label)
        content_layout.addWidget(self._item_name_label)
        content_layout.addWidget(self._warning_label)
        content_layout.addWidget(divider)
        content_layout.addLayout(form)

        self._preview_divider = QFrame(content)
        self._preview_divider.setObjectName("DetailsDivider")
        self._preview_divider.setFrameShape(QFrame.Shape.HLine)

        self._preview_header = QLabel("Preview", content)
        self._preview_header.setObjectName("DetailsSectionHeader")

        self._preview_widget = PreviewWidget(
            content,
            loader=preview_loader,
            shutdown_wait_ms=self._shutdown_wait_ms,
        )

        content_layout.addWidget(self._preview_divider)
        content_layout.addWidget(self._preview_header)
        content_layout.addWidget(self._preview_widget)
        content_layout.addStretch(1)

        scroll.setWidget(content)

        self._stack.addWidget(placeholder_page)
        self._stack.addWidget(scroll)
        outer.addWidget(self._stack, 1)

        self.show_placeholder()

    @staticmethod
    def _make_key_label(text: str, parent: QWidget) -> QLabel:
        label = QLabel(text, parent)
        label.setObjectName("DetailsFieldKey")
        return label

    @staticmethod
    def _make_value_label(parent: QWidget) -> QLabel:
        label = QLabel("--", parent)
        label.setObjectName("DetailsFieldValue")
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        return label

    def _icon_for_entry(self, entry: FileEntry) -> QIcon:
        if self._icon_lookup is not None:
            icon = self._icon_lookup(entry)
            if not icon.isNull():
                return icon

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

    @staticmethod
    def _check_availability(path: Path, *, is_symlink: bool = False) -> str | None:
        """Verify entry availability with a single lstat, checking targets only for symlinks."""
        try:
            st = os.lstat(path)
        except FileNotFoundError:
            return "This item is no longer available on disk."
        except PermissionError:
            return "Permission denied when checking item availability."
        except OSError as exc:
            return str(exc) or "Item is currently inaccessible."

        if is_symlink or stat.S_ISLNK(st.st_mode):
            try:
                os.stat(path)
            except FileNotFoundError:
                return "Symbolic link target is no longer available."
            except PermissionError:
                return "Permission denied when accessing symbolic link target."
            except OSError as exc:
                return str(exc) or "Symbolic link target is inaccessible."

        return None

    @property
    def preview_widget(self) -> PreviewWidget:
        """Return the embedded PreviewWidget."""
        return self._preview_widget

    def preview_state(self) -> str:
        """Return the current preview state name."""
        return self._preview_widget.current_state()

    def shutdown(self, *, timeout_ms: int = 3000) -> bool:
        """Cancel active preview work and safely wait for any background thread."""
        return self._preview_widget.shutdown(timeout_ms=timeout_ms)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Safely drain active preview loading before allowing widget destruction."""
        if self._closing_in_progress:
            event.ignore()
            return

        self._closing_in_progress = True
        try:
            if self.shutdown(timeout_ms=self._shutdown_wait_ms):
                self._reset_preview()
                super().closeEvent(event)
                return
            event.ignore()
        finally:
            self._closing_in_progress = False

    def _set_preview_visible(self, visible: bool) -> None:
        self._preview_divider.setVisible(visible)
        self._preview_header.setVisible(visible)
        self._preview_widget.setVisible(visible)

    def _reset_preview(self) -> None:
        self._active_preview_signature = None
        self._preview_widget.clear()
        self._set_preview_visible(False)

    @staticmethod
    def _entry_signature(entry: FileEntry) -> tuple[str, int | None, float | None]:
        mod_ts = entry.modified_at.timestamp() if entry.modified_at is not None else None
        return (_norm_path(entry.path), entry.size_bytes, mod_ts)

    def show_placeholder(self) -> None:
        """Show the empty-selection placeholder."""
        self._reset_preview()
        self._warning_label.setVisible(False)
        self._warning_label.clear()
        self._stack.setCurrentIndex(0)

    def show_selection(self, entries: list[FileEntry]) -> None:
        """Update the Details Panel to match the current selection."""
        if not entries:
            self.show_placeholder()
            return

        if len(entries) == 1:
            self.show_entry(entries[0])
            return

        self._show_multiple(entries)

    def show_entry(self, entry: FileEntry) -> None:
        """Display metadata for a single FileEntry without scanning subfolders."""
        self._stack.setCurrentIndex(1)
        self._item_icon_label.setPixmap(self._icon_for_entry(entry).pixmap(48, 48))
        self._item_name_label.setText(entry.name)

        type_label = classify_file_type(entry.extension, is_dir=entry.is_dir)
        self._type_value.setText(type_label)

        if entry.is_dir:
            self._size_value.setText("Folder (not calculated)")
        else:
            self._size_value.setText(format_size(entry.size_bytes, is_dir=False))

        self._modified_value.setText(format_timestamp(entry.modified_at))
        self._location_value.setText(str(entry.path))

        warning = entry.metadata_error or self._check_availability(
            entry.path, is_symlink=entry.is_symlink
        )
        if warning:
            self._warning_label.setText(f"Unavailable metadata: {warning}")
            self._warning_label.setVisible(True)
            self._reset_preview()
            return

        self._warning_label.setVisible(False)
        self._warning_label.clear()

        if entry.is_dir:
            self._reset_preview()
            return

        signature = self._entry_signature(entry)
        self._set_preview_visible(True)
        if (
            self._active_preview_signature == signature
            and self._preview_widget.current_state() != "empty"
        ):
            return

        self._active_preview_signature = signature
        self._preview_widget.request_preview(entry.path)

    def _show_multiple(self, entries: list[FileEntry]) -> None:
        """Display a non-recursive summary for multiple selected items."""
        self._reset_preview()
        self._stack.setCurrentIndex(1)
        self._item_icon_label.setPixmap(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon).pixmap(48, 48)
        )
        folder_count = sum(1 for item in entries if item.is_dir)
        file_count = len(entries) - folder_count

        self._item_name_label.setText(f"{len(entries)} items selected")
        self._type_value.setText(f"{folder_count} folders, {file_count} files")

        if file_count > 0:
            known_sizes = [
                item.size_bytes
                for item in entries
                if not item.is_dir and item.size_bytes is not None
            ]
            if known_sizes:
                size_summary = format_size(sum(known_sizes), is_dir=False)
                if folder_count > 0:
                    size_summary = f"{size_summary} (files only)"
            else:
                size_summary = "--"
        else:
            size_summary = "--"

        self._size_value.setText(size_summary)
        self._modified_value.setText("--")
        self._location_value.setText(str(entries[0].path.parent))
        self._warning_label.setVisible(False)
        self._warning_label.clear()

    def is_showing_placeholder(self) -> bool:
        """Return True when the empty-selection placeholder page is active."""
        return self._stack.currentIndex() == 0

    def displayed_fields(self) -> dict[str, str]:
        """Return the currently displayed text fields (useful for inspection and tests)."""
        return {
            "name": self._item_name_label.text(),
            "type": self._type_value.text(),
            "size": self._size_value.text(),
            "modified": self._modified_value.text(),
            "location": self._location_value.text(),
            "warning": self._warning_label.text() if not self._warning_label.isHidden() else "",
        }
