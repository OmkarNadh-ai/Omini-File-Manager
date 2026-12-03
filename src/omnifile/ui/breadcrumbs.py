"""Clickable breadcrumb navigation bar with optional direct path editing."""

from __future__ import annotations

import os
from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QStackedWidget,
    QWidget,
)

from omnifile.ui.animations import (
    DURATION_DETAILS_MS,
    animate_opacity,
    stop_widget_animations,
)
from omnifile.ui.icons import get_icon
from omnifile.ui.theme import ThemeTokens, get_active_tokens


class _AddressLineEdit(QLineEdit):
    """Line edit that cancels back to breadcrumbs on Escape."""

    escape_pressed = Signal()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.escape_pressed.emit()
            return
        super().keyPressEvent(event)


class BreadcrumbBar(QWidget):
    """Displays the current folder as clickable path segments."""

    path_selected = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("BreadcrumbBar")

        self._current_path: Path | None = None
        self._trail_key: str | None = None
        self._segments: list[tuple[str, Path]] = []

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(4)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("BreadcrumbStack")

        # Page 0: clickable segment trail
        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("BreadcrumbScroll")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFixedHeight(32)

        self._trail_container = QWidget()
        self._trail_layout = QHBoxLayout(self._trail_container)
        self._trail_layout.setContentsMargins(6, 2, 6, 2)
        self._trail_layout.setSpacing(2)
        self._trail_layout.addStretch(1)
        self._scroll.setWidget(self._trail_container)

        # Page 1: editable path input
        self._path_edit = _AddressLineEdit(self)
        self._path_edit.setObjectName("AddressLineEdit")
        self._path_edit.setFixedHeight(32)
        self._path_edit.setPlaceholderText("Enter folder path...")
        self._path_edit.returnPressed.connect(self._on_address_submitted)
        self._path_edit.escape_pressed.connect(self._exit_edit_mode)

        self._stack.addWidget(self._scroll)
        self._stack.addWidget(self._path_edit)

        self._edit_button = QPushButton(self)
        self._edit_button.setObjectName("EditPathButton")
        self._edit_button.setToolTip("Edit path (Ctrl+L)")
        self._edit_button.setFixedSize(30, 32)
        self._edit_button.clicked.connect(self.activate_path_editor)

        outer.addWidget(self._stack, 1)
        outer.addWidget(self._edit_button)
        self.apply_theme(get_active_tokens())

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Refresh themed icons to match `tokens`."""
        self._edit_button.setIcon(get_icon("edit_path", color=tokens.text_muted, size=15))

    def current_path(self) -> Path | None:
        """Return the currently displayed path."""
        return self._current_path

    def segments(self) -> list[tuple[str, Path]]:
        """Return the current list of (label, target_path) breadcrumb segments."""
        return list(self._segments)

    def trail_container(self) -> QWidget:
        """Return the clickable breadcrumb trail container widget."""
        return self._trail_container

    def set_path(self, path: Path) -> None:
        """Rebuild clickable breadcrumb segments for `path`."""
        normalized = Path(os.path.abspath(str(path)))
        new_key = f"dir:{os.path.normcase(str(normalized))}"
        changed = self._trail_key is not None and self._trail_key != new_key
        self._trail_key = new_key
        self._current_path = normalized
        self._segments = self._build_segments(normalized)
        self._rebuild_trail()
        self._path_edit.setText(str(normalized))
        self._stack.setCurrentIndex(0)
        if changed:
            animate_opacity(
                self._trail_container,
                start_opacity=0.35,
                end_opacity=1.0,
                duration_ms=DURATION_DETAILS_MS,
            )

    def set_virtual_location(self, title: str, *, tooltip: str = "") -> None:
        """Display a non-filesystem location label while keeping Ctrl+L path entry active."""
        new_key = f"virtual:{title}"
        changed = self._trail_key is not None and self._trail_key != new_key
        self._trail_key = new_key
        self._current_path = None
        self._segments = []
        self._clear_trail_widgets()

        label_btn = QPushButton(title, self._trail_container)
        label_btn.setObjectName("BreadcrumbCurrentButton")
        label_btn.setFlat(True)
        label_btn.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        if tooltip:
            label_btn.setToolTip(tooltip)
        self._trail_layout.addWidget(label_btn)
        self._trail_layout.addStretch(1)

        self._path_edit.clear()
        self._stack.setCurrentIndex(0)
        if changed:
            animate_opacity(
                self._trail_container,
                start_opacity=0.35,
                end_opacity=1.0,
                duration_ms=DURATION_DETAILS_MS,
            )

    def activate_path_editor(self) -> None:
        """Switch to the editable path input and focus it."""
        stop_widget_animations(self._trail_container, restore=True)
        if self._current_path is not None:
            self._path_edit.setText(str(self._current_path))
        self._stack.setCurrentIndex(1)
        self._path_edit.setFocus()
        self._path_edit.selectAll()

    def _exit_edit_mode(self) -> None:
        self._stack.setCurrentIndex(0)

    def _on_address_submitted(self) -> None:
        raw = self._path_edit.text().strip()
        self._stack.setCurrentIndex(0)
        if raw:
            self.path_selected.emit(Path(raw))

    @staticmethod
    def _build_segments(path: Path) -> list[tuple[str, Path]]:
        parts = path.parts
        if not parts:
            return [(str(path), path)]

        segments: list[tuple[str, Path]] = []
        acc = Path(parts[0])
        segments.append((parts[0], acc))
        for part in parts[1:]:
            acc = acc / part
            segments.append((part, acc))
        return segments

    def _clear_trail_widgets(self) -> None:
        while self._trail_layout.count():
            item = self._trail_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()

    def _rebuild_trail(self) -> None:
        self._clear_trail_widgets()

        last_index = len(self._segments) - 1
        for idx, (label, target) in enumerate(self._segments):
            if idx > 0:
                sep = QLabel(">", self._trail_container)
                sep.setObjectName("BreadcrumbSeparator")
                self._trail_layout.addWidget(sep)

            btn = QPushButton(label, self._trail_container)
            btn.setObjectName(
                "BreadcrumbCurrentButton" if idx == last_index else "BreadcrumbButton"
            )
            btn.setFlat(True)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.setToolTip(str(target))
            btn.clicked.connect(lambda _checked=False, p=target: self.path_selected.emit(p))
            self._trail_layout.addWidget(btn)

        self._trail_layout.addStretch(1)
        bar = self._scroll.horizontalScrollBar()
        bar.setValue(bar.maximum())
