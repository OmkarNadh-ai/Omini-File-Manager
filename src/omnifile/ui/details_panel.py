"""Right-side Details Panel displaying metadata for selected files and folders."""

from __future__ import annotations

import os
import stat
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QFileInfo, QSize, Qt
from PySide6.QtGui import QCloseEvent, QIcon
from PySide6.QtWidgets import (
    QFileIconProvider,
    QFormLayout,
    QFrame,
    QLabel,
    QScrollArea,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.formatting import classify_file_type, format_size, format_timestamp
from omnifile.core.models import FileEntry
from omnifile.ui.animations import (
    DURATION_DETAILS_MS,
    animate_fade_slide,
    animate_opacity,
    stop_widget_animations,
)
from omnifile.ui.icons import get_icon
from omnifile.ui.preview_widget import PreviewWidget
from omnifile.ui.preview_worker import PreviewLoader
from omnifile.ui.theme import ThemeTokens, get_active_tokens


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
        self._tokens: ThemeTokens = get_active_tokens()
        self._shutdown_wait_ms = max(10, shutdown_wait_ms)
        self._closing_in_progress = False
        self._initialized = False
        self._active_preview_signature: tuple[str, int | None, float | None] | None = None
        self._active_selection_signature: tuple[object, ...] | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        header = QLabel("Details", self)
        header.setObjectName("DetailsPanelHeader")
        outer.addWidget(header)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("DetailsPanelStack")

        # Page 0: Placeholder when nothing is selected
        self._placeholder_page = QWidget(self._stack)
        self._placeholder_page.setObjectName("DetailsPlaceholderPage")
        placeholder_layout = QVBoxLayout(self._placeholder_page)
        placeholder_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        placeholder_layout.setContentsMargins(20, 24, 20, 24)
        placeholder_layout.setSpacing(8)

        self._placeholder_icon_label = QLabel(self._placeholder_page)
        self._placeholder_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._update_placeholder_icon()

        self._placeholder_title = QLabel("No item selected", self._placeholder_page)
        self._placeholder_title.setObjectName("DetailsPlaceholderTitle")
        self._placeholder_title.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._placeholder_hint = QLabel(
            "Select a file or folder to inspect its name, type, size, modified date, and path.",
            self._placeholder_page,
        )
        self._placeholder_hint.setObjectName("DetailsPlaceholderHint")
        self._placeholder_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._placeholder_hint.setWordWrap(True)

        placeholder_layout.addWidget(self._placeholder_icon_label)
        placeholder_layout.addWidget(self._placeholder_title)
        placeholder_layout.addWidget(self._placeholder_hint)

        # Page 1: Scrollable details view for single or multi-selection
        scroll = QScrollArea(self._stack)
        scroll.setObjectName("DetailsScrollArea")
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)

        content = QWidget()
        content.setObjectName("DetailsContentWidget")
        content_layout = QVBoxLayout(content)
        content_layout.setContentsMargins(16, 16, 16, 16)
        content_layout.setSpacing(12)

        # Separate metadata container so animating it never applies a competing
        # QGraphicsOpacityEffect on an ancestor of _preview_widget.
        self._metadata_container = QWidget(content)
        self._metadata_container.setObjectName("DetailsMetadataContainer")
        metadata_layout = QVBoxLayout(self._metadata_container)
        metadata_layout.setContentsMargins(0, 0, 0, 0)
        metadata_layout.setSpacing(12)

        self._item_icon_label = QLabel(self._metadata_container)
        self._item_icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._item_name_label = QLabel(self._metadata_container)
        self._item_name_label.setObjectName("DetailsItemName")
        self._item_name_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._item_name_label.setWordWrap(True)
        self._item_name_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )

        self._warning_label = QLabel(self._metadata_container)
        self._warning_label.setObjectName("DetailsWarningLabel")
        self._warning_label.setWordWrap(True)
        self._warning_label.setVisible(False)

        divider = QFrame(self._metadata_container)
        divider.setObjectName("DetailsDivider")
        divider.setFrameShape(QFrame.Shape.HLine)

        form = QFormLayout()
        form.setContentsMargins(0, 4, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)

        self._type_value = self._make_value_label(self._metadata_container)
        self._size_value = self._make_value_label(self._metadata_container)
        self._modified_value = self._make_value_label(self._metadata_container)
        self._location_value = self._make_value_label(self._metadata_container)

        form.addRow(self._make_key_label("Type", self._metadata_container), self._type_value)
        form.addRow(self._make_key_label("Size", self._metadata_container), self._size_value)
        form.addRow(self._make_key_label("Modified", self._metadata_container), self._modified_value)
        form.addRow(self._make_key_label("Location", self._metadata_container), self._location_value)

        metadata_layout.addWidget(self._item_icon_label)
        metadata_layout.addWidget(self._item_name_label)
        metadata_layout.addWidget(self._warning_label)
        metadata_layout.addWidget(divider)
        metadata_layout.addLayout(form)

        content_layout.addWidget(self._metadata_container)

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

        self._stack.addWidget(self._placeholder_page)
        self._stack.addWidget(scroll)
        outer.addWidget(self._stack, 1)

        self.show_placeholder()
        self._initialized = True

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

    def _update_placeholder_icon(self) -> None:
        dpr = max(1.0, float(self.devicePixelRatioF()))
        self._placeholder_icon_label.setPixmap(
            get_icon("info", color=self._tokens.text_muted, size=36, dpr=dpr).pixmap(
                QSize(36, 36), dpr
            )
        )

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Refresh non-OS themed icons inside DetailsPanel to match `tokens`."""
        self._tokens = tokens
        self._update_placeholder_icon()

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

    def _stop_panel_animations(self) -> None:
        stop_widget_animations(self._placeholder_page, restore=True)
        stop_widget_animations(self._metadata_container, restore=True)

    def stop_animations(self) -> None:
        """Stop active animations on DetailsPanel and its embedded PreviewWidget."""
        self._stop_panel_animations()
        self._preview_widget.stop_animations()

    def _animate_metadata_change(self, signature: tuple[object, ...]) -> None:
        if self._active_selection_signature == signature:
            return
        self._active_selection_signature = signature
        stop_widget_animations(self._placeholder_page, restore=True)
        if not self._initialized:
            return
        parent_widget = self._metadata_container.parentWidget()
        if parent_widget is not None and parent_widget.layout() is not None:
            parent_widget.layout().activate()
        animate_fade_slide(
            self._metadata_container,
            start_opacity=0.25,
            end_opacity=1.0,
            start_offset=(0, 6),
            duration_ms=DURATION_DETAILS_MS,
        )

    def closeEvent(self, event: QCloseEvent) -> None:
        """Safely drain active preview loading before allowing widget destruction."""
        if self._closing_in_progress:
            event.ignore()
            return

        self._closing_in_progress = True
        try:
            self.stop_animations()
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
        previous_index = self._stack.currentIndex()
        sig: tuple[object, ...] = ("placeholder",)
        self._reset_preview()
        self._warning_label.setVisible(False)
        self._warning_label.clear()
        stop_widget_animations(self._metadata_container, restore=True)
        self._stack.setCurrentIndex(0)
        if (
            self._initialized
            and previous_index != 0
            and self._active_selection_signature != sig
        ):
            animate_opacity(
                self._placeholder_page,
                start_opacity=0.25,
                end_opacity=1.0,
                duration_ms=DURATION_DETAILS_MS,
            )
        self._active_selection_signature = sig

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
        selection_sig: tuple[object, ...] = ("entry", self._entry_signature(entry), warning)
        if warning:
            self._warning_label.setText(f"Unavailable metadata: {warning}")
            self._warning_label.setVisible(True)
            self._reset_preview()
            self._animate_metadata_change(selection_sig)
            return

        self._warning_label.setVisible(False)
        self._warning_label.clear()

        if entry.is_dir:
            self._reset_preview()
            self._animate_metadata_change(selection_sig)
            return

        signature = self._entry_signature(entry)
        self._set_preview_visible(True)
        if (
            self._active_preview_signature == signature
            and self._preview_widget.current_state() != "empty"
        ):
            self._animate_metadata_change(selection_sig)
            return

        self._active_preview_signature = signature
        self._preview_widget.request_preview(entry.path)
        self._animate_metadata_change(selection_sig)

    def _show_multiple(self, entries: list[FileEntry]) -> None:
        """Display a non-recursive summary for multiple selected items."""
        self._reset_preview()
        self._stack.setCurrentIndex(1)
        self._item_icon_label.setPixmap(
            self._icon_provider.icon(QFileIconProvider.IconType.Folder).pixmap(48, 48)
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
        selection_sig: tuple[object, ...] = (
            "multi",
            tuple(_norm_path(item.path) for item in entries),
        )
        self._animate_metadata_change(selection_sig)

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
