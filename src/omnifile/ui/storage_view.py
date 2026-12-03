"""Standalone Windows 11-style Storage Analysis view widget."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QMetaObject, QObject, QSize, Qt, Slot
from PySide6.QtGui import QCloseEvent, QFontMetrics, QResizeEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QStackedWidget,
    QStyle,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.formatting import format_size
from omnifile.core.models import (
    DriveStorageSummary,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageProgress,
)
from omnifile.core.storage_analysis import get_drive_storage_summaries
from omnifile.ui.storage_charts import (
    CategoryDistributionWidget,
    FolderSizeBarChart,
    StorageUsageBar,
)
from omnifile.ui.storage_worker import StorageScanLoader

_STORAGE_VIEW_STYLESHEET = """
QWidget#StorageAnalysisView {
    background-color: #f8fafc;
    color: #0f172a;
}
QScrollArea#StorageScrollArea {
    background-color: #f8fafc;
    border: none;
}
QWidget#StorageContentWidget {
    background-color: #f8fafc;
}
QLabel#StoragePageTitle {
    font-size: 18px;
    font-weight: 600;
    color: #0f172a;
}
QLabel#StoragePageSubtitle {
    font-size: 12px;
    color: #64748b;
}
QFrame#StorageSectionCard, QFrame#StorageStateCard {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
}
QFrame#StorageDriveCard {
    background-color: #f8fafc;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
}
QFrame#StorageMetricCard {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
}
QLabel#StorageSectionTitle {
    font-size: 14px;
    font-weight: 600;
    color: #1e293b;
}
QLabel#StorageSectionSubtitle {
    font-size: 12px;
    color: #64748b;
}
QLabel#StorageDriveTitle {
    font-size: 13px;
    font-weight: 600;
    color: #0f172a;
}
QLabel#StorageDriveTypeBadge {
    background-color: #e2e8f0;
    color: #334155;
    border-radius: 4px;
    padding: 2px 6px;
    font-size: 11px;
    font-weight: 600;
}
QLabel#StorageDriveMeta {
    font-size: 12px;
    color: #475569;
}
QLabel#StorageDriveUnavailable {
    font-size: 12px;
    color: #b45309;
}
QFrame#StorageSelectedPathFrame {
    background-color: #f8fafc;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 4px 10px;
}
QLabel#StorageSelectedPathLabel {
    color: #1e293b;
    font-size: 12px;
}
QPushButton#StoragePrimaryButton {
    background-color: #2563eb;
    border: 1px solid #1d4ed8;
    border-radius: 6px;
    padding: 6px 14px;
    color: #ffffff;
    font-weight: 600;
}
QPushButton#StoragePrimaryButton:hover:enabled {
    background-color: #1d4ed8;
}
QPushButton#StoragePrimaryButton:pressed:enabled {
    background-color: #1e40af;
}
QPushButton#StoragePrimaryButton:disabled {
    background-color: #cbd5e1;
    border-color: #cbd5e1;
    color: #64748b;
}
QPushButton#StorageSecondaryButton {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 12px;
    color: #1e293b;
    font-weight: 500;
}
QPushButton#StorageSecondaryButton:hover:enabled {
    background-color: #f1f5f9;
}
QPushButton#StorageSecondaryButton:disabled {
    background-color: #f8fafc;
    color: #94a3b8;
}
QPushButton#StorageCancelButton {
    background-color: #ffffff;
    border: 1px solid #cbd5e1;
    border-radius: 6px;
    padding: 6px 12px;
    color: #991b1b;
    font-weight: 500;
}
QPushButton#StorageCancelButton:hover:enabled {
    background-color: #fef2f2;
    border-color: #fecaca;
}
QPushButton#StorageCancelButton:disabled {
    background-color: #f8fafc;
    border-color: #e2e8f0;
    color: #94a3b8;
}
QProgressBar#StorageProgressBar {
    background-color: #e2e8f0;
    border: none;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
}
QProgressBar#StorageProgressBar::chunk {
    background-color: #2563eb;
    border-radius: 3px;
}
QLabel#StorageStatusLabel {
    color: #475569;
    font-size: 12px;
}
QFrame#StorageNoticeBanner[severity="warning"] {
    background-color: #fef3c7;
    border: 1px solid #fcd34d;
    border-radius: 6px;
    padding: 6px 10px;
}
QLabel#StorageNoticeLabel[severity="warning"] {
    color: #92400e;
    font-size: 12px;
}
QFrame#StorageNoticeBanner[severity="error"] {
    background-color: #fef2f2;
    border: 1px solid #fecaca;
    border-radius: 6px;
    padding: 6px 10px;
}
QLabel#StorageNoticeLabel[severity="error"] {
    color: #991b1b;
    font-size: 12px;
}
QLabel#StorageStateTitle {
    font-size: 15px;
    font-weight: 600;
    color: #1e293b;
}
QLabel#StorageStateBody {
    font-size: 12px;
    color: #64748b;
}
QLabel#StorageMetricTitle {
    font-size: 12px;
    font-weight: 600;
    color: #64748b;
}
QLabel#StorageMetricValue {
    font-size: 20px;
    font-weight: 600;
    color: #0f172a;
}
QLabel#StorageMetricCaption {
    font-size: 11px;
    color: #64748b;
}
QTableWidget#StorageRankedTable {
    background-color: #ffffff;
    border: 1px solid #e2e8f0;
    border-radius: 6px;
    gridline-color: #f1f5f9;
    selection-background-color: #dbeafe;
    selection-color: #1e3a8a;
    color: #0f172a;
    outline: none;
}
QTableWidget#StorageRankedTable QHeaderView::section {
    background-color: #f8fafc;
    color: #475569;
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid #e2e8f0;
    border-right: 1px solid #f1f5f9;
}
"""

_UNAVAILABLE_ERROR_PREFIXES = (
    "Folder does not exist",
    "Permission denied",
    "Cannot access",
    "Selected target is not a folder",
    "Symbolic-link",
    "Windows directory junctions",
    "Directory reparse points",
)


class _ElidedPathLabel(QLabel):
    """Single-line path label that elides middle segments smoothly on resize."""

    def __init__(self, initial_text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._full_text = initial_text
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(80)
        self._apply_elision()

    def full_text(self) -> str:
        """Return the untruncated path or status string."""
        return self._full_text

    def set_full_text(self, text: str) -> None:
        """Store untruncated text and re-apply elided rendering."""
        self._full_text = text
        self._apply_elision()

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._apply_elision()

    def _apply_elision(self) -> None:
        avail = max(40, self.width() - 4)
        elided = QFontMetrics(self.font()).elidedText(
            self._full_text, Qt.TextElideMode.ElideMiddle, avail
        )
        super().setText(elided)


class _DriveSummaryCard(QFrame):
    """Compact Windows 11-style card summarizing capacity for a single logical drive."""

    def __init__(self, summary: DriveStorageSummary, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StorageDriveCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._summary = summary

        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 10)
        layout.setSpacing(6)

        header_row = QHBoxLayout()
        header_row.setContentsMargins(0, 0, 0, 0)
        header_row.setSpacing(8)

        display_name = (
            f"{summary.letter} — {summary.label}"
            if summary.label
            else summary.letter or str(summary.path)
        )
        self._title_label = QLabel(display_name, self)
        self._title_label.setObjectName("StorageDriveTitle")
        self._title_label.setWordWrap(False)

        badge_text = summary.drive_type.replace("_", " ").title() if summary.drive_type else "Drive"
        self._badge_label = QLabel(badge_text, self)
        self._badge_label.setObjectName("StorageDriveTypeBadge")
        self._badge_label.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)

        header_row.addWidget(self._title_label, 1)
        header_row.addWidget(self._badge_label, 0, Qt.AlignmentFlag.AlignRight)

        self._usage_bar = StorageUsageBar(self)
        self._usage_bar.set_summary(summary)

        footer_row = QHBoxLayout()
        footer_row.setContentsMargins(0, 0, 0, 0)
        footer_row.setSpacing(8)

        if (
            summary.is_accessible
            and summary.total_bytes is not None
            and summary.used_bytes is not None
            and summary.free_bytes is not None
            and summary.usage_percent is not None
        ):
            used_text = format_size(summary.used_bytes, is_dir=False)
            total_text = format_size(summary.total_bytes, is_dir=False)
            free_text = format_size(summary.free_bytes, is_dir=False)
            self._left_meta = QLabel(f"{used_text} used of {total_text}", self)
            self._left_meta.setObjectName("StorageDriveMeta")
            self._right_meta = QLabel(
                f"{free_text} free ({summary.usage_percent:.1f}%)", self
            )
            self._right_meta.setObjectName("StorageDriveMeta")
            self._right_meta.setAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            footer_row.addWidget(self._left_meta, 1)
            footer_row.addWidget(self._right_meta, 0)
        else:
            err_msg = summary.error or "Drive is unavailable"
            self._left_meta = QLabel(err_msg, self)
            self._left_meta.setObjectName("StorageDriveUnavailable")
            self._left_meta.setWordWrap(True)
            self._right_meta = QLabel("Unavailable", self)
            self._right_meta.setObjectName("StorageDriveMeta")
            footer_row.addWidget(self._left_meta, 1)
            footer_row.addWidget(self._right_meta, 0)

        layout.addLayout(header_row)
        layout.addWidget(self._usage_bar)
        layout.addLayout(footer_row)

    def summary(self) -> DriveStorageSummary:
        """Return the drive summary bound to this card."""
        return self._summary


class _MetricCard(QFrame):
    """Single KPI metric tile for total logical size, file count, or folder count."""

    def __init__(self, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StorageMetricCard")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(4)

        self._title_label = QLabel(title, self)
        self._title_label.setObjectName("StorageMetricTitle")

        self._value_label = QLabel("--", self)
        self._value_label.setObjectName("StorageMetricValue")

        self._caption_label = QLabel("", self)
        self._caption_label.setObjectName("StorageMetricCaption")
        self._caption_label.setWordWrap(True)

        layout.addWidget(self._title_label)
        layout.addWidget(self._value_label)
        layout.addWidget(self._caption_label)

    def set_metric(self, value: str, caption: str = "") -> None:
        """Update displayed KPI value and caption."""
        self._value_label.setText(value)
        self._caption_label.setText(caption)
        self._caption_label.setVisible(bool(caption))


def _cancel_loader_for_view(
    owns_loader: bool,
    loader: StorageScanLoader,
    active_request_ref: list[int | None],
    scanning_ref: list[bool],
    *,
    include_owned_busy: bool = False,
) -> bool:
    """Cancel only the scan owned by this view, preserving external shared loaders."""
    req_id = active_request_ref[0]
    was_scanning = scanning_ref[0]
    active_request_ref[0] = None
    scanning_ref[0] = False

    if owns_loader:
        if was_scanning or (include_owned_busy and loader.is_busy()):
            loader.cancel()
            return True
        return False

    if req_id is not None and loader.current_request_id() == req_id:
        loader.cancel()
        return True
    return False


def _make_cleanup_callback(
    alive_ref: list[bool],
    owns_loader: bool,
    loader: StorageScanLoader,
    active_request_ref: list[int | None],
    scanning_ref: list[bool],
    connections: list[QMetaObject.Connection],
) -> Callable[[object], None]:
    """Build a non-blocking `destroyed` callback without retaining strong refs to `self`."""

    def _on_destroyed(_obj: object = None) -> None:
        alive_ref[0] = False
        for conn in connections:
            try:
                QObject.disconnect(conn)
            except (RuntimeError, TypeError):
                pass
        connections.clear()
        try:
            _cancel_loader_for_view(
                owns_loader,
                loader,
                active_request_ref,
                scanning_ref,
                include_owned_busy=True,
            )
        except RuntimeError:
            pass

    return _on_destroyed


def _classify_root_error_state(error_text: str) -> str:
    stripped = error_text.strip()
    if any(stripped.startswith(prefix) for prefix in _UNAVAILABLE_ERROR_PREFIXES):
        return "unavailable"
    return "failed"


class StorageAnalysisView(QWidget):
    """Standalone PySide6 view for drive overview and on-demand folder storage analysis."""

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        loader: StorageScanLoader | None = None,
        drives_provider: Callable[[], list[DriveStorageSummary]] = get_drive_storage_summaries,
        shutdown_wait_ms: int = 3000,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("StorageAnalysisView")
        self.setStyleSheet(_STORAGE_VIEW_STYLESHEET)

        self._owns_loader = loader is None
        self._loader = loader if loader is not None else StorageScanLoader(self)
        self._drives_provider = drives_provider
        self._shutdown_wait_ms = max(10, shutdown_wait_ms)

        self._alive_ref: list[bool] = [True]
        self._active_request_ref: list[int | None] = [None]
        self._scanning_ref: list[bool] = [False]
        self._starting_view_scan = False
        self._shutting_down = False

        self._selected_folder: Path | None = None
        self._last_result: StorageAnalysisResult | None = None
        self._current_state: str = "initial"

        self._drive_summaries: list[DriveStorageSummary] = []
        self._drive_card_widgets: list[_DriveSummaryCard] = []
        self._last_layout_tier: tuple[int, int, int] | None = None

        self._build_ui()
        self._connect_loader_signals()
        self.refresh_drives()
        self._show_initial_state()

    def _build_ui(self) -> None:
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        self._scroll = QScrollArea(self)
        self._scroll.setObjectName("StorageScrollArea")
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QFrame.Shape.NoFrame)

        self._content = QWidget(self._scroll)
        self._content.setObjectName("StorageContentWidget")
        content_layout = QVBoxLayout(self._content)
        content_layout.setContentsMargins(20, 18, 20, 20)
        content_layout.setSpacing(14)

        # Page header
        header_box = QVBoxLayout()
        header_box.setContentsMargins(0, 0, 0, 0)
        header_box.setSpacing(2)

        page_title = QLabel("Storage Analysis", self._content)
        page_title.setObjectName("StoragePageTitle")
        page_subtitle = QLabel(
            "Inspect drive capacity and analyze an explicitly selected folder in the background.",
            self._content,
        )
        page_subtitle.setObjectName("StoragePageSubtitle")
        page_subtitle.setWordWrap(True)
        header_box.addWidget(page_title)
        header_box.addWidget(page_subtitle)
        content_layout.addLayout(header_box)

        # 1. Drive Overview Section
        drives_card = QFrame(self._content)
        drives_card.setObjectName("StorageSectionCard")
        drives_card_layout = QVBoxLayout(drives_card)
        drives_card_layout.setContentsMargins(16, 14, 16, 14)
        drives_card_layout.setSpacing(10)

        drives_header = QHBoxLayout()
        drives_header.setContentsMargins(0, 0, 0, 0)
        drives_title = QLabel("Drive Overview", drives_card)
        drives_title.setObjectName("StorageSectionTitle")
        self._refresh_drives_btn = QPushButton("Refresh Drives", drives_card)
        self._refresh_drives_btn.setObjectName("StorageSecondaryButton")
        self._refresh_drives_btn.clicked.connect(self.refresh_drives)
        drives_header.addWidget(drives_title, 1)
        drives_header.addWidget(self._refresh_drives_btn, 0)
        drives_card_layout.addLayout(drives_header)

        self._drives_grid_host = QWidget(drives_card)
        self._drives_grid = QGridLayout(self._drives_grid_host)
        self._drives_grid.setContentsMargins(0, 0, 0, 0)
        self._drives_grid.setSpacing(10)
        drives_card_layout.addWidget(self._drives_grid_host)

        self._empty_drives_label = QLabel("No drives available.", drives_card)
        self._empty_drives_label.setObjectName("StorageStateBody")
        self._empty_drives_label.setVisible(False)
        drives_card_layout.addWidget(self._empty_drives_label)

        content_layout.addWidget(drives_card)

        # 2. Folder Selection & Scan Controls Card
        controls_card = QFrame(self._content)
        controls_card.setObjectName("StorageSectionCard")
        controls_layout = QVBoxLayout(controls_card)
        controls_layout.setContentsMargins(16, 14, 16, 14)
        controls_layout.setSpacing(10)

        controls_title = QLabel("Folder Storage Scan", controls_card)
        controls_title.setObjectName("StorageSectionTitle")
        controls_layout.addWidget(controls_title)

        action_row = QHBoxLayout()
        action_row.setContentsMargins(0, 0, 0, 0)
        action_row.setSpacing(8)

        path_frame = QFrame(controls_card)
        path_frame.setObjectName("StorageSelectedPathFrame")
        path_frame_layout = QHBoxLayout(path_frame)
        path_frame_layout.setContentsMargins(0, 0, 0, 0)
        path_frame_layout.setSpacing(6)

        folder_icon_label = QLabel(path_frame)
        folder_icon_label.setPixmap(
            self.style().standardIcon(QStyle.StandardPixmap.SP_DirIcon).pixmap(16, 16)
        )
        folder_icon_label.setFixedSize(16, 16)

        self._selected_path_label = _ElidedPathLabel("No folder selected", path_frame)
        self._selected_path_label.setObjectName("StorageSelectedPathLabel")
        self._selected_path_label.setToolTip("No folder selected")

        path_frame_layout.addWidget(folder_icon_label)
        path_frame_layout.addWidget(self._selected_path_label, 1)

        self._select_folder_btn = QPushButton("Select Folder...", controls_card)
        self._select_folder_btn.setObjectName("StorageSecondaryButton")
        self._select_folder_btn.clicked.connect(self._on_browse_folder)

        self._analyze_btn = QPushButton("Analyze Folder", controls_card)
        self._analyze_btn.setObjectName("StoragePrimaryButton")
        self._analyze_btn.setEnabled(False)
        self._analyze_btn.clicked.connect(self.start_analysis)

        self._cancel_btn = QPushButton("Cancel", controls_card)
        self._cancel_btn.setObjectName("StorageCancelButton")
        self._cancel_btn.setEnabled(False)
        self._cancel_btn.clicked.connect(self.cancel_analysis)

        action_row.addWidget(path_frame, 1)
        action_row.addWidget(self._select_folder_btn, 0)
        action_row.addWidget(self._analyze_btn, 0)
        action_row.addWidget(self._cancel_btn, 0)
        controls_layout.addLayout(action_row)

        self._progress_bar = QProgressBar(controls_card)
        self._progress_bar.setObjectName("StorageProgressBar")
        self._progress_bar.setTextVisible(False)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._progress_bar.setVisible(False)
        controls_layout.addWidget(self._progress_bar)

        self._status_label = QLabel(
            "Select a folder to inspect storage usage.", controls_card
        )
        self._status_label.setObjectName("StorageStatusLabel")
        self._status_label.setWordWrap(True)
        controls_layout.addWidget(self._status_label)

        self._notice_banner = QFrame(controls_card)
        self._notice_banner.setObjectName("StorageNoticeBanner")
        self._notice_banner.setProperty("severity", "warning")
        notice_layout = QHBoxLayout(self._notice_banner)
        notice_layout.setContentsMargins(0, 0, 0, 0)
        self._notice_label = QLabel("", self._notice_banner)
        self._notice_label.setObjectName("StorageNoticeLabel")
        self._notice_label.setProperty("severity", "warning")
        self._notice_label.setWordWrap(True)
        notice_layout.addWidget(self._notice_label)
        self._notice_banner.setVisible(False)
        controls_layout.addWidget(self._notice_banner)

        content_layout.addWidget(controls_card)

        # 3. Results & States Stack
        self._results_stack = QStackedWidget(self._content)
        self._results_stack.setObjectName("StorageResultsStack")

        # Page 0: Initial state
        self._results_stack.addWidget(
            self._build_state_card(
                title="No Folder Selected",
                body=(
                    "Use Select Folder... to choose a folder, then click Analyze Folder "
                    "to compute size, largest files, largest folders, and file-type distribution."
                ),
                icon_pixmap=QStyle.StandardPixmap.SP_DirOpenIcon,
            )
        )

        # Page 1: Folder selected, not scanned
        (
            self._selected_state_page,
            self._selected_state_title,
            self._selected_state_body,
        ) = self._build_dynamic_state_card(
            title="Ready to Analyze Folder",
            body="Click Analyze Folder to start scanning the selected directory.",
            icon_pixmap=QStyle.StandardPixmap.SP_DirIcon,
        )
        self._results_stack.addWidget(self._selected_state_page)

        # Page 2: Scanning in progress
        (
            self._scanning_state_page,
            self._scanning_state_title,
            self._scanning_state_body,
        ) = self._build_dynamic_state_card(
            title="Analyzing Folder...",
            body="Scanning directory tree in the background. You can cancel at any time.",
            icon_pixmap=QStyle.StandardPixmap.SP_BrowserReload,
        )
        self._results_stack.addWidget(self._scanning_state_page)

        # Page 3: Failed / Unavailable folder
        (
            self._error_state_page,
            self._error_state_title,
            self._error_state_body,
        ) = self._build_dynamic_state_card(
            title="Folder Unavailable",
            body="The selected folder could not be analyzed.",
            icon_pixmap=QStyle.StandardPixmap.SP_MessageBoxWarning,
        )
        self._results_stack.addWidget(self._error_state_page)

        # Page 4: Empty folder
        (
            self._empty_state_page,
            self._empty_state_title,
            self._empty_state_body,
        ) = self._build_dynamic_state_card(
            title="Folder Is Empty",
            body="No files or subfolders were found inside the selected directory (0 B).",
            icon_pixmap=QStyle.StandardPixmap.SP_MessageBoxInformation,
        )
        self._results_stack.addWidget(self._empty_state_page)

        # Page 5: Cancelled before collecting items
        (
            self._cancelled_empty_page,
            self._cancelled_empty_title,
            self._cancelled_empty_body,
        ) = self._build_dynamic_state_card(
            title="Scan Cancelled",
            body="The scan was cancelled before any files or subfolders were recorded.",
            icon_pixmap=QStyle.StandardPixmap.SP_MessageBoxInformation,
        )
        self._results_stack.addWidget(self._cancelled_empty_page)

        # Page 6: Full / Partial Results Dashboard
        self._results_page = QWidget(self._results_stack)
        results_layout = QVBoxLayout(self._results_page)
        results_layout.setContentsMargins(0, 0, 0, 0)
        results_layout.setSpacing(14)

        self._metrics_grid = QGridLayout()
        self._metrics_grid.setContentsMargins(0, 0, 0, 0)
        self._metrics_grid.setSpacing(10)
        self._metric_total_size = _MetricCard("Total Logical Size", self._results_page)
        self._metric_total_files = _MetricCard("Files", self._results_page)
        self._metric_total_folders = _MetricCard("Subfolders", self._results_page)
        self._metric_skipped = _MetricCard("Skipped Items", self._results_page)
        self._metric_cards = [
            self._metric_total_size,
            self._metric_total_files,
            self._metric_total_folders,
            self._metric_skipped,
        ]
        results_layout.addLayout(self._metrics_grid)

        self._charts_grid = QGridLayout()
        self._charts_grid.setContentsMargins(0, 0, 0, 0)
        self._charts_grid.setSpacing(12)

        self._category_card = QFrame(self._results_page)
        self._category_card.setObjectName("StorageSectionCard")
        cat_card_layout = QVBoxLayout(self._category_card)
        cat_card_layout.setContentsMargins(16, 14, 16, 14)
        cat_card_layout.setSpacing(8)
        cat_title = QLabel("File Type Distribution", self._category_card)
        cat_title.setObjectName("StorageSectionTitle")
        self._category_chart = CategoryDistributionWidget(self._category_card)
        cat_card_layout.addWidget(cat_title)
        cat_card_layout.addWidget(self._category_chart, 1)

        self._folder_chart_card = QFrame(self._results_page)
        self._folder_chart_card.setObjectName("StorageSectionCard")
        fc_layout = QVBoxLayout(self._folder_chart_card)
        fc_layout.setContentsMargins(16, 14, 16, 14)
        fc_layout.setSpacing(8)
        fc_title = QLabel("Folder Size Breakdown", self._folder_chart_card)
        fc_title.setObjectName("StorageSectionTitle")
        self._folder_chart = FolderSizeBarChart(self._folder_chart_card, max_bars=8)
        fc_layout.addWidget(fc_title)
        fc_layout.addWidget(self._folder_chart, 1)

        results_layout.addLayout(self._charts_grid)

        self._tables_grid = QGridLayout()
        self._tables_grid.setContentsMargins(0, 0, 0, 0)
        self._tables_grid.setSpacing(12)

        self._files_card, self._files_table, self._files_empty_label = self._build_ranked_table_card(
            "Largest Files",
            ["Name", "Category", "Size", "Location"],
            self._results_page,
        )
        self._folders_card, self._folders_table, self._folders_empty_label = (
            self._build_ranked_table_card(
                "Largest Folders",
                ["Folder", "Files", "Subfolders", "Size", "Location"],
                self._results_page,
            )
        )
        results_layout.addLayout(self._tables_grid)

        self._results_stack.addWidget(self._results_page)

        content_layout.addWidget(self._results_stack, 1)
        content_layout.addStretch(1)

        self._scroll.setWidget(self._content)
        outer.addWidget(self._scroll)
        self._update_responsive_layout(force=True)

    def _build_state_card(
        self,
        *,
        title: str,
        body: str,
        icon_pixmap: QStyle.StandardPixmap,
    ) -> QFrame:
        card, _, _ = self._build_dynamic_state_card(
            title=title, body=body, icon_pixmap=icon_pixmap
        )
        return card

    def _build_dynamic_state_card(
        self,
        *,
        title: str,
        body: str,
        icon_pixmap: QStyle.StandardPixmap,
    ) -> tuple[QFrame, QLabel, QLabel]:
        card = QFrame(self._results_stack)
        card.setObjectName("StorageStateCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(24, 32, 24, 32)
        layout.setSpacing(8)
        layout.setAlignment(Qt.AlignmentFlag.AlignCenter)

        icon_label = QLabel(card)
        icon_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(self.style().standardIcon(icon_pixmap).pixmap(36, 36))

        title_label = QLabel(title, card)
        title_label.setObjectName("StorageStateTitle")
        title_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        title_label.setWordWrap(True)

        body_label = QLabel(body, card)
        body_label.setObjectName("StorageStateBody")
        body_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        body_label.setWordWrap(True)

        layout.addWidget(icon_label)
        layout.addWidget(title_label)
        layout.addWidget(body_label)
        return card, title_label, body_label

    def _build_ranked_table_card(
        self,
        title: str,
        headers: list[str],
        parent: QWidget,
    ) -> tuple[QFrame, QTableWidget, QLabel]:
        card = QFrame(parent)
        card.setObjectName("StorageSectionCard")
        layout = QVBoxLayout(card)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setSpacing(8)

        title_label = QLabel(title, card)
        title_label.setObjectName("StorageSectionTitle")

        table = QTableWidget(0, len(headers), card)
        table.setObjectName("StorageRankedTable")
        table.setHorizontalHeaderLabels(headers)
        table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        table.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        table.setAlternatingRowColors(False)
        table.setShowGrid(False)
        table.setWordWrap(False)
        table.setTextElideMode(Qt.TextElideMode.ElideRight)
        table.verticalHeader().setVisible(False)
        table.verticalHeader().setDefaultSectionSize(28)
        table.setMinimumHeight(180)
        table.setMaximumHeight(300)

        hdr = table.horizontalHeader()
        hdr.setHighlightSections(False)
        hdr.setStretchLastSection(False)
        hdr.setMinimumSectionSize(48)
        last_col = len(headers) - 1
        for col in range(len(headers)):
            mode = (
                QHeaderView.ResizeMode.Stretch
                if col in (0, last_col)
                else QHeaderView.ResizeMode.ResizeToContents
            )
            hdr.setSectionResizeMode(col, mode)

        empty_label = QLabel(f"No {title.lower()} recorded.", card)
        empty_label.setObjectName("StorageStateBody")
        empty_label.setVisible(False)

        layout.addWidget(title_label)
        layout.addWidget(table)
        layout.addWidget(empty_label)
        return card, table, empty_label

    def _connect_loader_signals(self) -> None:
        connections: list[QMetaObject.Connection] = [
            self._loader.scan_started.connect(self._on_scan_started),
            self._loader.scan_progress.connect(self._on_scan_progress),
            self._loader.scan_finished.connect(self._on_scan_finished),
            self._loader.scan_cancelled.connect(self._on_scan_cancelled),
        ]
        self._loader_connections = connections
        cleanup = _make_cleanup_callback(
            self._alive_ref,
            self._owns_loader,
            self._loader,
            self._active_request_ref,
            self._scanning_ref,
            connections,
        )
        self.destroyed.connect(cleanup)

    def refresh_drives(self) -> None:
        """Refresh the non-recursive Drive Overview cards cleanly."""
        while self._drives_grid.count():
            item = self._drives_grid.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._drive_card_widgets.clear()

        try:
            self._drive_summaries = list(self._drives_provider())
        except Exception as exc:
            self._drive_summaries = []
            self._empty_drives_label.setText(f"Unable to read drive capacities: {exc}")
            self._empty_drives_label.setVisible(True)
            self._drives_grid_host.setVisible(False)
            return

        if not self._drive_summaries:
            self._empty_drives_label.setText("No drives detected.")
            self._empty_drives_label.setVisible(True)
            self._drives_grid_host.setVisible(False)
            return

        self._empty_drives_label.setVisible(False)
        self._drives_grid_host.setVisible(True)
        for summary in self._drive_summaries:
            card = _DriveSummaryCard(summary, self._drives_grid_host)
            self._drive_card_widgets.append(card)
        self._relayout_drive_cards()

    def drive_summaries(self) -> list[DriveStorageSummary]:
        """Return currently displayed drive summaries."""
        return list(self._drive_summaries)

    def selected_folder(self) -> Path | None:
        """Return currently selected folder path, or None if unselected."""
        return self._selected_folder

    def selected_folder_text(self) -> str:
        """Return full untruncated selected folder text shown in the path box."""
        return self._selected_path_label.full_text()

    def is_scanning(self) -> bool:
        """Return True while this view has an active storage scan in flight."""
        return self._scanning_ref[0]

    def current_state(self) -> str:
        """Return current UI state name."""
        return self._current_state

    def status_message(self) -> str:
        """Return current status strip text."""
        return self._status_label.text()

    def notice_message(self) -> str:
        """Return current inline banner message, or empty string when hidden."""
        return self._notice_label.text() if not self._notice_banner.isHidden() else ""

    def last_result(self) -> StorageAnalysisResult | None:
        """Return the last completed or partial analysis result applied to this view."""
        return self._last_result

    def select_folder(self, folder_path: Path | str) -> None:
        """Select a folder explicitly without automatically scanning it."""
        path = folder_path if isinstance(folder_path, Path) else Path(folder_path)
        self._selected_folder = path
        path_str = str(path)
        self._selected_path_label.set_full_text(path_str)
        self._selected_path_label.setToolTip(path_str)

        _cancel_loader_for_view(
            self._owns_loader,
            self._loader,
            self._active_request_ref,
            self._scanning_ref,
        )

        self._last_result = None
        self._clear_result_widgets()
        self._set_notice(None)
        self._progress_bar.setVisible(False)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._analyze_btn.setEnabled(not self._shutting_down)
        self._cancel_btn.setEnabled(False)
        self._status_label.setText(
            f"Selected '{path.name or path_str}'. Click Analyze Folder to begin."
        )
        self._selected_state_body.setText(
            f"Target: {path_str}\n\nClick Analyze Folder to start scanning in the background."
        )
        self._current_state = "selected"
        self._results_stack.setCurrentIndex(1)

    def clear_selection(self) -> None:
        """Clear selected folder and reset the results area to initial state."""
        _cancel_loader_for_view(
            self._owns_loader,
            self._loader,
            self._active_request_ref,
            self._scanning_ref,
        )
        self._selected_folder = None
        self._last_result = None
        self._clear_result_widgets()
        self._show_initial_state()

    @Slot()
    def _on_browse_folder(self) -> None:
        start_dir = str(self._selected_folder) if self._selected_folder is not None else ""
        chosen = QFileDialog.getExistingDirectory(
            self,
            "Select Folder to Analyze",
            start_dir,
        )
        if chosen:
            self.select_folder(chosen)

    @Slot()
    def start_analysis(self) -> int | None:
        """Start background storage analysis for the currently selected folder."""
        if self._shutting_down or self._selected_folder is None or self._scanning_ref[0]:
            return None

        self._last_result = None
        self._set_notice(None)
        self._starting_view_scan = True
        try:
            req_id = self._loader.request_scan(self._selected_folder)
        finally:
            self._starting_view_scan = False
        self._active_request_ref[0] = req_id
        return req_id

    @Slot()
    def cancel_analysis(self) -> None:
        """Request cooperative cancellation of the active scan owned by this view."""
        req_id = self._active_request_ref[0]
        if not self._scanning_ref[0] or req_id is None:
            return
        if not self._owns_loader and self._loader.current_request_id() != req_id:
            return
        self._cancel_btn.setEnabled(False)
        self._status_label.setText("Cancelling scan... waiting for current directory step.")
        self._loader.cancel()

    def shutdown(self, *, timeout_ms: int | None = None) -> bool:
        """Clean up this view safely without disrupting externally owned shared loaders."""
        self._shutting_down = True
        self._analyze_btn.setEnabled(False)
        self._cancel_btn.setEnabled(False)
        for conn in self._loader_connections:
            try:
                QObject.disconnect(conn)
            except (RuntimeError, TypeError):
                pass
        self._loader_connections.clear()

        if self._owns_loader:
            self._active_request_ref[0] = None
            self._scanning_ref[0] = False
            wait_ms = self._shutdown_wait_ms if timeout_ms is None else max(10, timeout_ms)
            return self._loader.shutdown(timeout_ms=wait_ms)

        _cancel_loader_for_view(
            False,
            self._loader,
            self._active_request_ref,
            self._scanning_ref,
        )
        self._progress_bar.setVisible(False)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        return True

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cancel active view-owned scan cleanly without blocking or altering external scans."""
        cancelled = _cancel_loader_for_view(
            self._owns_loader,
            self._loader,
            self._active_request_ref,
            self._scanning_ref,
            include_owned_busy=True,
        )
        if cancelled:
            self._progress_bar.setVisible(False)
            self._progress_bar.setRange(0, 100)
            self._progress_bar.setValue(0)
            self._cancel_btn.setEnabled(False)
            self._analyze_btn.setEnabled(
                self._selected_folder is not None and not self._shutting_down
            )
        super().closeEvent(event)

    def resizeEvent(self, event: QResizeEvent) -> None:
        super().resizeEvent(event)
        self._update_responsive_layout(force=False)

    def sizeHint(self) -> QSize:
        return QSize(920, 680)

    def _show_initial_state(self) -> None:
        self._selected_path_label.set_full_text("No folder selected")
        self._selected_path_label.setToolTip("No folder selected")
        self._analyze_btn.setEnabled(False)
        self._cancel_btn.setEnabled(False)
        self._progress_bar.setVisible(False)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._set_notice(None)
        self._status_label.setText("Select a folder to analyze storage usage.")
        self._current_state = "initial"
        self._results_stack.setCurrentIndex(0)

    def _set_notice(self, message: str | None, *, severity: str = "warning") -> None:
        if not message:
            self._notice_banner.setVisible(False)
            self._notice_label.clear()
            return
        self._notice_banner.setProperty("severity", severity)
        self._notice_label.setProperty("severity", severity)
        self._notice_label.setText(message)
        self._notice_banner.style().unpolish(self._notice_banner)
        self._notice_banner.style().polish(self._notice_banner)
        self._notice_label.style().unpolish(self._notice_label)
        self._notice_label.style().polish(self._notice_label)
        self._notice_banner.setVisible(True)

    @Slot(int, object)
    def _on_scan_started(self, request_id: int, root_obj: object) -> None:
        if not self._alive_ref[0] or self._shutting_down:
            return
        if not self._starting_view_scan:
            # An external caller started a request on a shared loader: relinquish any prior
            # view-owned request cleanly without adopting the unrelated scan.
            if self._active_request_ref[0] is not None or self._scanning_ref[0]:
                self._active_request_ref[0] = None
                self._scanning_ref[0] = False
                self._progress_bar.setVisible(False)
                self._progress_bar.setRange(0, 100)
                self._progress_bar.setValue(0)
                self._cancel_btn.setEnabled(False)
                self._analyze_btn.setEnabled(self._selected_folder is not None)
                self._status_label.setText(
                    "Scan superseded by another request on shared loader."
                )
                if self._selected_folder is not None:
                    self._current_state = "selected"
                    self._results_stack.setCurrentIndex(1)
                else:
                    self._current_state = "initial"
                    self._results_stack.setCurrentIndex(0)
            return

        self._active_request_ref[0] = request_id
        self._scanning_ref[0] = True
        self._analyze_btn.setEnabled(False)
        self._cancel_btn.setEnabled(True)
        self._progress_bar.setRange(0, 0)
        self._progress_bar.setVisible(True)
        self._set_notice(None)

        root_str = str(root_obj)
        self._status_label.setText(f"Starting scan of {root_str}...")
        self._scanning_state_title.setText("Analyzing Folder...")
        self._scanning_state_body.setText(
            f"Scanning: {root_str}\n\nTraversal runs in the background. Click Cancel to stop."
        )
        self._current_state = "scanning"
        self._results_stack.setCurrentIndex(2)

    @Slot(object)
    def _on_scan_progress(self, progress_obj: object) -> None:
        if not self._alive_ref[0] or self._shutting_down or not self._scanning_ref[0]:
            return
        if not isinstance(progress_obj, StorageProgress):
            return
        active_id = self._active_request_ref[0]
        if active_id is None or progress_obj.request_id != active_id:
            return

        size_str = format_size(progress_obj.total_bytes, is_dir=False)
        status_parts = [
            f"Scanning {progress_obj.current_dir}",
            f"{progress_obj.files_scanned:,} files",
            f"{progress_obj.folders_scanned:,} folders",
            size_str,
        ]
        if progress_obj.skipped_items > 0:
            status_parts.append(f"{progress_obj.skipped_items:,} skipped")
        self._status_label.setText(" — ".join(status_parts))
        self._scanning_state_body.setText(
            f"Current folder: {progress_obj.current_dir}\n"
            f"Files scanned: {progress_obj.files_scanned:,}   •   "
            f"Subfolders scanned: {progress_obj.folders_scanned:,}   •   "
            f"Size so far: {size_str}"
        )

    @Slot(int)
    def _on_scan_cancelled(self, request_id: int) -> None:
        if not self._alive_ref[0] or self._shutting_down:
            return
        active_id = self._active_request_ref[0]
        if active_id is None or request_id != active_id:
            return
        self._cancel_btn.setEnabled(False)
        self._status_label.setText("Cancelling scan... collecting partial summary.")

    @Slot(object)
    def _on_scan_finished(self, result_obj: object) -> None:
        if not self._alive_ref[0] or self._shutting_down:
            return
        if not isinstance(result_obj, StorageAnalysisResult):
            return
        active_id = self._active_request_ref[0]
        if active_id is None or result_obj.request_id != active_id:
            return

        self._scanning_ref[0] = False
        self._active_request_ref[0] = None
        self._last_result = result_obj

        self._progress_bar.setVisible(False)
        self._progress_bar.setRange(0, 100)
        self._progress_bar.setValue(0)
        self._analyze_btn.setEnabled(self._selected_folder is not None)
        self._cancel_btn.setEnabled(False)

        if result_obj.root_error:
            self._clear_result_widgets()
            err_state = _classify_root_error_state(result_obj.root_error)
            self._current_state = err_state
            self._error_state_title.setText(
                "Folder Unavailable" if err_state == "unavailable" else "Analysis Failed"
            )
            self._error_state_body.setText(
                f"{result_obj.root_error}\n\n"
                "Select another accessible folder or verify drive permissions."
            )
            self._status_label.setText(f"Analysis failed: {result_obj.root_error}")
            self._set_notice(result_obj.root_error, severity="error")
            self._results_stack.setCurrentIndex(3)
            return

        has_any_items = (
            result_obj.total_files > 0
            or result_obj.total_folders > 0
            or result_obj.total_bytes > 0
            or bool(result_obj.largest_files)
            or bool(result_obj.largest_folders)
        )

        if result_obj.cancelled and not has_any_items:
            self._clear_result_widgets()
            self._current_state = "cancelled_empty"
            self._status_label.setText("Scan cancelled before items were recorded.")
            self._set_notice(
                "Scan was cancelled before any files or subfolders were scanned.",
                severity="warning",
            )
            self._cancelled_empty_body.setText(
                f"Analysis of '{result_obj.root}' stopped before recording files or subfolders."
            )
            self._results_stack.setCurrentIndex(5)
            return

        if not result_obj.cancelled and not result_obj.partial and not has_any_items:
            self._clear_result_widgets()
            self._current_state = "empty"
            self._status_label.setText("Analysis complete: folder is empty (0 B).")
            self._set_notice(None)
            self._empty_state_body.setText(
                f"No files or subfolders were found inside '{result_obj.root}' (0 B total)."
            )
            self._results_stack.setCurrentIndex(4)
            return

        # Populate full or partial/cancelled results dashboard
        self._populate_results(result_obj)
        self._results_stack.setCurrentIndex(6)

        if result_obj.cancelled:
            self._current_state = "cancelled_partial"
            self._status_label.setText(
                f"Scan cancelled — partial results: "
                f"{result_obj.total_files:,} files, {result_obj.total_folders:,} subfolders "
                f"({format_size(result_obj.total_bytes, is_dir=False)})."
            )
            self._set_notice(
                "Scan cancelled. Showing partial results collected before cancellation.",
                severity="warning",
            )
        else:
            self._current_state = "completed"
            self._status_label.setText(
                f"Analysis complete: {result_obj.total_files:,} files, "
                f"{result_obj.total_folders:,} subfolders "
                f"({format_size(result_obj.total_bytes, is_dir=False)})."
            )
            if result_obj.partial or result_obj.skipped_dirs > 0 or result_obj.skipped_files > 0:
                detail = result_obj.errors[0] if result_obj.errors else ""
                summary = (
                    f"Partial results: skipped {result_obj.skipped_dirs:,} folders and "
                    f"{result_obj.skipped_files:,} files."
                )
                if detail:
                    summary = f"{summary} ({detail})"
                self._set_notice(summary, severity="warning")
            else:
                self._set_notice(None)

    def _clear_result_widgets(self) -> None:
        self._category_chart.clear()
        self._folder_chart.clear()
        self._files_table.setRowCount(0)
        self._folders_table.setRowCount(0)
        self._metric_total_size.set_metric("--", "")
        self._metric_total_files.set_metric("--", "")
        self._metric_total_folders.set_metric("--", "")
        self._metric_skipped.set_metric("0", "")

    def _populate_results(self, result: StorageAnalysisResult) -> None:
        size_text = format_size(result.total_bytes, is_dir=False)
        self._metric_total_size.set_metric(
            size_text, f"{result.total_bytes:,} bytes"
        )
        self._metric_total_files.set_metric(
            f"{result.total_files:,}", "Logical files scanned"
        )
        self._metric_total_folders.set_metric(
            f"{result.total_folders:,}", "Subfolders traversed"
        )
        skipped_total = result.skipped_dirs + result.skipped_files
        self._metric_skipped.set_metric(
            f"{skipped_total:,}",
            f"{result.skipped_dirs:,} dirs, {result.skipped_files:,} files"
            if skipped_total > 0
            else "No inaccessible items",
        )

        self._category_chart.set_analysis_result(result)
        self._folder_chart.set_analysis_result(result)

        self._populate_files_table(result.largest_files)
        self._populate_folders_table(result.largest_folders)

    def _populate_files_table(self, items: list[RankedStorageItem]) -> None:
        self._files_table.setRowCount(0)
        if not items:
            self._files_table.setVisible(False)
            self._files_empty_label.setVisible(True)
            return

        self._files_empty_label.setVisible(False)
        self._files_table.setVisible(True)
        self._files_table.setRowCount(len(items))
        for row, item in enumerate(items):
            name_cell = QTableWidgetItem(item.name)
            name_cell.setToolTip(str(item.path))
            cat_cell = QTableWidgetItem(item.category or "Other / Unknown")
            size_cell = QTableWidgetItem(format_size(item.size_bytes, is_dir=False))
            size_cell.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            loc_cell = QTableWidgetItem(str(item.path.parent))
            loc_cell.setToolTip(str(item.path))

            self._files_table.setItem(row, 0, name_cell)
            self._files_table.setItem(row, 1, cat_cell)
            self._files_table.setItem(row, 2, size_cell)
            self._files_table.setItem(row, 3, loc_cell)

    def _populate_folders_table(self, items: list[RankedStorageItem]) -> None:
        self._folders_table.setRowCount(0)
        if not items:
            self._folders_table.setVisible(False)
            self._folders_empty_label.setVisible(True)
            return

        self._folders_empty_label.setVisible(False)
        self._folders_table.setVisible(True)
        self._folders_table.setRowCount(len(items))
        for row, item in enumerate(items):
            name_cell = QTableWidgetItem(item.name)
            name_cell.setToolTip(str(item.path))
            files_cell = QTableWidgetItem(f"{item.file_count:,}")
            files_cell.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            folders_cell = QTableWidgetItem(f"{item.folder_count:,}")
            folders_cell.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            size_cell = QTableWidgetItem(format_size(item.size_bytes, is_dir=False))
            size_cell.setTextAlignment(
                Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
            )
            loc_cell = QTableWidgetItem(str(item.path.parent))
            loc_cell.setToolTip(str(item.path))

            self._folders_table.setItem(row, 0, name_cell)
            self._folders_table.setItem(row, 1, files_cell)
            self._folders_table.setItem(row, 2, folders_cell)
            self._folders_table.setItem(row, 3, size_cell)
            self._folders_table.setItem(row, 4, loc_cell)

    def _relayout_drive_cards(self) -> None:
        width = max(self.width(), self._scroll.viewport().width())
        cols = 3 if width >= 880 else (2 if width >= 520 else 1)
        while self._drives_grid.count():
            self._drives_grid.takeAt(0)
        for col in range(3):
            self._drives_grid.setColumnStretch(col, 1 if col < cols else 0)
        for idx, card in enumerate(self._drive_card_widgets):
            self._drives_grid.addWidget(card, idx // cols, idx % cols)

    def _update_responsive_layout(self, *, force: bool) -> None:
        width = max(self.width(), self._scroll.viewport().width())
        drive_cols = 3 if width >= 880 else (2 if width >= 520 else 1)
        metric_cols = 4 if width >= 720 else 2
        two_col_panels = 2 if width >= 780 else 1
        tier = (drive_cols, metric_cols, two_col_panels)
        if not force and tier == self._last_layout_tier:
            return
        self._last_layout_tier = tier

        if self._drive_card_widgets:
            self._relayout_drive_cards()

        while self._metrics_grid.count():
            self._metrics_grid.takeAt(0)
        for col in range(4):
            self._metrics_grid.setColumnStretch(col, 1 if col < metric_cols else 0)
        for idx, card in enumerate(self._metric_cards):
            self._metrics_grid.addWidget(card, idx // metric_cols, idx % metric_cols)

        while self._charts_grid.count():
            self._charts_grid.takeAt(0)
        if two_col_panels == 2:
            self._charts_grid.setColumnStretch(0, 1)
            self._charts_grid.setColumnStretch(1, 1)
            self._charts_grid.addWidget(self._category_card, 0, 0)
            self._charts_grid.addWidget(self._folder_chart_card, 0, 1)
        else:
            self._charts_grid.setColumnStretch(0, 1)
            self._charts_grid.setColumnStretch(1, 0)
            self._charts_grid.addWidget(self._category_card, 0, 0)
            self._charts_grid.addWidget(self._folder_chart_card, 1, 0)

        while self._tables_grid.count():
            self._tables_grid.takeAt(0)
        if two_col_panels == 2:
            self._tables_grid.setColumnStretch(0, 1)
            self._tables_grid.setColumnStretch(1, 1)
            self._tables_grid.addWidget(self._files_card, 0, 0)
            self._tables_grid.addWidget(self._folders_card, 0, 1)
        else:
            self._tables_grid.setColumnStretch(0, 1)
            self._tables_grid.setColumnStretch(1, 0)
            self._tables_grid.addWidget(self._files_card, 0, 0)
            self._tables_grid.addWidget(self._folders_card, 1, 0)
