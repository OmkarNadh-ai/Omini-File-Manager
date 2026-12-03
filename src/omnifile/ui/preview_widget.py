"""Reusable PreviewWidget displaying image, text, PDF, unsupported, and error states."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Slot
from PySide6.QtGui import QCloseEvent, QFontDatabase, QPixmap, QResizeEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.preview import PreviewKind
from omnifile.ui.animations import (
    DURATION_PREVIEW_MS,
    animate_opacity,
    stop_widget_animations,
)
from omnifile.ui.preview_worker import DEFAULT_PREVIEW_MAX_SIZE, PreviewLoader, PreviewResult


class PreviewWidget(QWidget):
    """Displays bounded file previews with async loading, cancellation, and safe fallbacks."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        loader: PreviewLoader | None = None,
        shutdown_wait_ms: int = 1500,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("PreviewWidget")
        self._loader = loader or PreviewLoader(self)
        self._shutdown_wait_ms = max(10, shutdown_wait_ms)
        self._closing_in_progress = False
        self._initialized = False
        self._current_path: Path | None = None
        self._current_state: str = "empty"
        self._current_page: int = 0
        self._page_count: int = 0
        self._source_image_pixmap: QPixmap | None = None
        self._source_pdf_pixmap: QPixmap | None = None

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(6)

        self._stack = QStackedWidget(self)
        self._stack.setObjectName("PreviewStack")

        # Page 0: Empty
        self._empty_page = QWidget(self._stack)
        self._stack.addWidget(self._empty_page)

        # Page 1: Loading
        self._loading_page = QWidget(self._stack)
        loading_layout = QVBoxLayout(self._loading_page)
        loading_layout.setContentsMargins(12, 20, 12, 20)
        loading_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_label = QLabel("Loading preview...", self._loading_page)
        self._loading_label.setObjectName("PreviewStatusLabel")
        self._loading_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._loading_label.setWordWrap(True)
        loading_layout.addWidget(self._loading_label)
        self._stack.addWidget(self._loading_page)

        # Page 2: Image preview
        self._image_page = QWidget(self._stack)
        image_layout = QVBoxLayout(self._image_page)
        image_layout.setContentsMargins(4, 4, 4, 4)
        image_layout.setSpacing(6)

        self._image_label = QLabel(self._image_page)
        self._image_label.setObjectName("PreviewImageLabel")
        self._image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_label.setMinimumHeight(140)
        self._image_label.setMaximumHeight(240)
        self._image_label.setFrameShape(QFrame.Shape.StyledPanel)

        self._image_meta_label = QLabel("", self._image_page)
        self._image_meta_label.setObjectName("PreviewMetaLabel")
        self._image_meta_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._image_meta_label.setWordWrap(True)

        image_layout.addWidget(self._image_label)
        image_layout.addWidget(self._image_meta_label)
        self._stack.addWidget(self._image_page)

        # Page 3: Text preview
        self._text_page = QWidget(self._stack)
        text_layout = QVBoxLayout(self._text_page)
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(4)

        self._text_truncation_label = QLabel("", self._text_page)
        self._text_truncation_label.setObjectName("PreviewNoticeLabel")
        self._text_truncation_label.setWordWrap(True)
        self._text_truncation_label.setVisible(False)

        self._text_edit = QPlainTextEdit(self._text_page)
        self._text_edit.setObjectName("PreviewTextEdit")
        self._text_edit.setReadOnly(True)
        self._text_edit.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self._text_edit.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self._text_edit.setMinimumHeight(160)
        self._text_edit.setMaximumHeight(240)

        self._text_meta_label = QLabel("", self._text_page)
        self._text_meta_label.setObjectName("PreviewMetaLabel")
        self._text_meta_label.setWordWrap(True)

        text_layout.addWidget(self._text_truncation_label)
        text_layout.addWidget(self._text_edit)
        text_layout.addWidget(self._text_meta_label)
        self._stack.addWidget(self._text_page)

        # Page 4: PDF preview
        self._pdf_page = QWidget(self._stack)
        pdf_layout = QVBoxLayout(self._pdf_page)
        pdf_layout.setContentsMargins(4, 4, 4, 4)
        pdf_layout.setSpacing(6)

        self._pdf_image_label = QLabel(self._pdf_page)
        self._pdf_image_label.setObjectName("PreviewPdfLabel")
        self._pdf_image_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._pdf_image_label.setMinimumHeight(160)
        self._pdf_image_label.setMaximumHeight(240)
        self._pdf_image_label.setFrameShape(QFrame.Shape.StyledPanel)

        controls_row = QHBoxLayout()
        controls_row.setContentsMargins(0, 0, 0, 0)
        controls_row.setSpacing(6)

        self._pdf_prev_btn = QPushButton("Previous", self._pdf_page)
        self._pdf_prev_btn.setObjectName("PreviewPdfPrevButton")
        self._pdf_prev_btn.clicked.connect(self._on_pdf_prev)

        self._pdf_page_label = QLabel("Page 1 of 1", self._pdf_page)
        self._pdf_page_label.setObjectName("PreviewPdfPageLabel")
        self._pdf_page_label.setAlignment(Qt.AlignmentFlag.AlignCenter)

        self._pdf_next_btn = QPushButton("Next", self._pdf_page)
        self._pdf_next_btn.setObjectName("PreviewPdfNextButton")
        self._pdf_next_btn.clicked.connect(self._on_pdf_next)

        controls_row.addWidget(self._pdf_prev_btn)
        controls_row.addWidget(self._pdf_page_label, 1)
        controls_row.addWidget(self._pdf_next_btn)

        pdf_layout.addWidget(self._pdf_image_label)
        pdf_layout.addLayout(controls_row)
        self._stack.addWidget(self._pdf_page)

        # Page 5: Unsupported
        self._unsupported_page = QWidget(self._stack)
        unsupported_layout = QVBoxLayout(self._unsupported_page)
        unsupported_layout.setContentsMargins(12, 16, 12, 16)
        unsupported_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._unsupported_label = QLabel(
            "Preview is not available for this file type.", self._unsupported_page
        )
        self._unsupported_label.setObjectName("PreviewUnsupportedLabel")
        self._unsupported_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._unsupported_label.setWordWrap(True)
        unsupported_layout.addWidget(self._unsupported_label)
        self._stack.addWidget(self._unsupported_page)

        # Page 6: Error
        self._error_page = QWidget(self._stack)
        error_layout = QVBoxLayout(self._error_page)
        error_layout.setContentsMargins(12, 16, 12, 16)
        error_layout.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error_label = QLabel("", self._error_page)
        self._error_label.setObjectName("PreviewErrorLabel")
        self._error_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._error_label.setWordWrap(True)
        error_layout.addWidget(self._error_label)
        self._stack.addWidget(self._error_page)

        self._pages: tuple[QWidget, ...] = (
            self._empty_page,
            self._loading_page,
            self._image_page,
            self._text_page,
            self._pdf_page,
            self._unsupported_page,
            self._error_page,
        )

        outer.addWidget(self._stack)

        self._loader.preview_ready.connect(self._on_preview_ready)
        self.clear()
        self._initialized = True

    @property
    def loader(self) -> PreviewLoader:
        """Return the underlying PreviewLoader."""
        return self._loader

    def current_state(self) -> str:
        """Return the active preview state name."""
        return self._current_state

    def is_busy(self) -> bool:
        """Return True while a preview load is active."""
        return self._loader.is_busy()

    def _stop_page_animations(self) -> None:
        for page in self._pages:
            stop_widget_animations(page, restore=True)

    def stop_animations(self) -> None:
        """Stop any active preview page animations and restore rest state."""
        self._stop_page_animations()

    def _show_loaded_page(self, page: QWidget, state: str) -> None:
        self._stop_page_animations()
        self._current_state = state
        self._stack.setCurrentWidget(page)
        if self._initialized:
            animate_opacity(
                page,
                start_opacity=0.0,
                end_opacity=1.0,
                duration_ms=DURATION_PREVIEW_MS,
            )

    def request_preview(
        self,
        path: Path | str,
        *,
        page_index: int = 0,
        max_size: QSize = DEFAULT_PREVIEW_MAX_SIZE,
    ) -> int:
        """Cancel any active preview and start loading `path` asynchronously."""
        self._stop_page_animations()
        target = path if isinstance(path, Path) else Path(path)
        self._current_path = target
        self._current_page = page_index
        self._source_image_pixmap = None
        self._source_pdf_pixmap = None
        self._current_state = "loading"
        self._loading_label.setText(f"Loading preview for {target.name}...")
        self._stack.setCurrentWidget(self._loading_page)
        return self._loader.request_preview(target, page_index=page_index, max_size=max_size)

    def clear(self) -> None:
        """Cancel any pending preview and reset to the empty state."""
        self._stop_page_animations()
        self._loader.cancel()
        self._current_path = None
        self._current_page = 0
        self._page_count = 0
        self._source_image_pixmap = None
        self._source_pdf_pixmap = None
        self._image_label.clear()
        self._image_meta_label.clear()
        self._text_edit.clear()
        self._text_truncation_label.clear()
        self._text_truncation_label.setVisible(False)
        self._text_meta_label.clear()
        self._pdf_image_label.clear()
        self._pdf_page_label.setText("Page 0 of 0")
        self._pdf_prev_btn.setEnabled(False)
        self._pdf_next_btn.setEnabled(False)
        self._unsupported_label.clear()
        self._error_label.clear()
        self._current_state = "empty"
        self._stack.setCurrentWidget(self._empty_page)

    def shutdown(self, *, timeout_ms: int = 3000) -> bool:
        """Cancel and safely wait for any running preview thread."""
        return self._loader.shutdown(timeout_ms=timeout_ms)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel and drain active preview threads before allowing widget destruction."""
        if self._closing_in_progress:
            event.ignore()
            return

        self._closing_in_progress = True
        try:
            self._stop_page_animations()
            if self.shutdown(timeout_ms=self._shutdown_wait_ms):
                self.clear()
                super().closeEvent(event)
                return
            event.ignore()
        finally:
            self._closing_in_progress = False

    def _apply_scaled_pixmap(self, label: QLabel, source: QPixmap | None) -> None:
        if source is None or source.isNull():
            label.clear()
            return
        avail = label.size()
        target_w = max(120, avail.width() - 8)
        target_h = max(120, avail.height() - 8)
        if source.width() <= target_w and source.height() <= target_h:
            label.setPixmap(source)
            return
        scaled = source.scaled(
            target_w,
            target_h,
            Qt.AspectRatioMode.KeepAspectRatio,
            Qt.TransformationMode.SmoothTransformation,
        )
        label.setPixmap(scaled)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        if self._current_state == "image" and self._source_image_pixmap is not None:
            self._apply_scaled_pixmap(self._image_label, self._source_image_pixmap)
        elif self._current_state == "pdf" and self._source_pdf_pixmap is not None:
            self._apply_scaled_pixmap(self._pdf_image_label, self._source_pdf_pixmap)

    @Slot(object)
    def _on_preview_ready(self, result: object) -> None:
        if not isinstance(result, PreviewResult):
            return
        if result.cancelled or result.request_id != self._loader.current_request_id():
            return

        if result.kind == PreviewKind.IMAGE and result.image is not None and not result.image.isNull():
            self._source_image_pixmap = QPixmap.fromImage(result.image)
            self._apply_scaled_pixmap(self._image_label, self._source_image_pixmap)
            meta_parts: list[str] = []
            if result.image_format:
                meta_parts.append(result.image_format)
            if result.image_dimensions is not None:
                w, h = result.image_dimensions
                meta_parts.append(f"{w} × {h} px")
            self._image_meta_label.setText(" • ".join(meta_parts))
            self._show_loaded_page(self._image_page, "image")
            return

        if result.kind == PreviewKind.TEXT and result.text_result is not None and result.text_result.is_success:
            tr = result.text_result
            self._text_edit.setPlainText(tr.text)
            if tr.truncated and tr.truncation_reason:
                self._text_truncation_label.setText(tr.truncation_reason)
                self._text_truncation_label.setVisible(True)
            else:
                self._text_truncation_label.clear()
                self._text_truncation_label.setVisible(False)
            encoding_part = tr.encoding or "utf-8"
            self._text_meta_label.setText(
                f"{encoding_part} • {tr.line_count} lines • {tr.char_count:,} chars"
            )
            self._show_loaded_page(self._text_page, "text")
            return

        if result.kind == PreviewKind.PDF and result.image is not None and not result.image.isNull():
            self._current_page = result.page_index
            self._page_count = result.page_count
            self._source_pdf_pixmap = QPixmap.fromImage(result.image)
            self._apply_scaled_pixmap(self._pdf_image_label, self._source_pdf_pixmap)
            self._pdf_page_label.setText(f"Page {result.page_index + 1} of {result.page_count}")
            self._pdf_prev_btn.setEnabled(result.page_index > 0)
            self._pdf_next_btn.setEnabled(result.page_index + 1 < result.page_count)
            self._show_loaded_page(self._pdf_page, "pdf")
            return

        if result.kind == PreviewKind.UNSUPPORTED:
            self._unsupported_label.setText(
                result.message or "Preview is not available for this file format."
            )
            self._show_loaded_page(self._unsupported_page, "unsupported")
            return

        self._error_label.setText(result.message or "Unable to load preview for this file.")
        self._show_loaded_page(self._error_page, "error")

    def _on_pdf_prev(self) -> None:
        if self._current_path is None or self._current_page <= 0:
            return
        self.request_preview(self._current_path, page_index=self._current_page - 1)

    def _on_pdf_next(self) -> None:
        if self._current_path is None or self._current_page + 1 >= self._page_count:
            return
        self.request_preview(self._current_path, page_index=self._current_page + 1)

    def displayed_message(self) -> str:
        """Return the currently displayed notice, unsupported, or error text."""
        if self._current_state == "loading":
            return self._loading_label.text()
        if self._current_state == "unsupported":
            return self._unsupported_label.text()
        if self._current_state == "error":
            return self._error_label.text()
        if self._current_state == "text" and not self._text_truncation_label.isHidden():
            return self._text_truncation_label.text()
        return ""
