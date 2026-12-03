"""Pure QPainter chart and capacity visualization widgets for Storage Analysis."""

from __future__ import annotations

from PySide6.QtCore import QRectF, QSize, Qt
from PySide6.QtGui import QBrush, QColor, QFontMetrics, QPainter, QPainterPath, QPaintEvent, QPen
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from omnifile.core.formatting import format_size
from omnifile.core.models import (
    DriveStorageSummary,
    RankedStorageItem,
    StorageAnalysisResult,
    StorageCategoryStat,
)
from omnifile.ui.theme import ThemeTokens, get_active_tokens, parse_color


def _category_color(
    category: str,
    index: int = 0,
    tokens: ThemeTokens | None = None,
) -> QColor:
    active = tokens if tokens is not None else get_active_tokens()
    palette = active.fallback_palette
    fallback_hex = palette[index % len(palette)] if palette else active.accent
    hex_color = active.category_color_map().get(category, fallback_hex)
    return parse_color(hex_color)


class StorageUsageBar(QWidget):
    """Horizontal stacked bar widget visualizing Used vs. Free drive capacity."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("StorageUsageBar")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumHeight(14)
        self.setMaximumHeight(18)

        self._tokens: ThemeTokens = get_active_tokens()
        self._usage_percent: float = 0.0
        self._is_accessible: bool = True
        self._has_capacity: bool = False
        self.setAccessibleName("Drive capacity bar")
        self.setAccessibleDescription("No capacity information available")

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update chart palette tokens and repaint."""
        self._tokens = tokens
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(180, 14)

    def minimumSizeHint(self) -> QSize:
        return QSize(48, 12)

    def usage_percent(self) -> float:
        """Return currently displayed clamped usage percentage."""
        return self._usage_percent

    def set_summary(self, summary: DriveStorageSummary) -> None:
        """Populate usage bar from a `DriveStorageSummary`."""
        self.set_usage(
            total_bytes=summary.total_bytes,
            used_bytes=summary.used_bytes,
            free_bytes=summary.free_bytes,
            usage_percent=summary.usage_percent,
            is_accessible=summary.is_accessible,
            label=summary.label or summary.letter,
            error=summary.error,
        )

    def set_usage(
        self,
        *,
        total_bytes: int | None,
        used_bytes: int | None,
        free_bytes: int | None,
        usage_percent: float | None,
        is_accessible: bool = True,
        label: str = "",
        error: str | None = None,
    ) -> None:
        """Update usage values and accessible description."""
        self._is_accessible = is_accessible
        if (
            not is_accessible
            or total_bytes is None
            or used_bytes is None
            or usage_percent is None
        ):
            self._usage_percent = 0.0
            self._has_capacity = False
            reason = error or "Unavailable"
            desc = f"{label}: {reason}" if label else reason
            self.setAccessibleDescription(desc)
            self.setToolTip(desc)
            self.update()
            return

        clamped = max(0.0, min(100.0, float(usage_percent)))
        self._usage_percent = clamped
        self._has_capacity = total_bytes > 0
        used_str = format_size(used_bytes)
        free_str = format_size(free_bytes)
        total_str = format_size(total_bytes)
        desc = (
            f"{label + ': ' if label else ''}"
            f"{used_str} used of {total_str} ({clamped:.1f}% used, {free_str} free)"
        )
        self.setAccessibleDescription(desc)
        self.setToolTip(desc)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        w = self.width()
        h = self.height()
        if w < 12 or h < 6:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        t = self._tokens

        bar_rect = QRectF(1.0, 1.0, float(w - 2), float(h - 2))
        radius = min(5.0, bar_rect.height() / 2.0)

        track_path = QPainterPath()
        track_path.addRoundedRect(bar_rect, radius, radius)

        if not self._is_accessible:
            painter.fillPath(track_path, QBrush(parse_color(t.chart_track_unavailable)))
            painter.setPen(QPen(parse_color(t.chart_border_unavailable), 1.0))
            painter.drawPath(track_path)
            return

        painter.fillPath(track_path, QBrush(parse_color(t.chart_track)))
        painter.setClipPath(track_path)

        if self._has_capacity and self._usage_percent > 0.0:
            fill_w = max(4.0, (bar_rect.width() * self._usage_percent) / 100.0)
            fill_w = min(fill_w, bar_rect.width())
            if self._usage_percent >= 92.0:
                fill_color = parse_color(t.chart_bar_critical)
            elif self._usage_percent >= 80.0:
                fill_color = parse_color(t.chart_bar_warning)
            else:
                fill_color = parse_color(t.chart_bar_normal)
            painter.fillRect(
                QRectF(bar_rect.left(), bar_rect.top(), fill_w, bar_rect.height()),
                fill_color,
            )


class _CategoryBarCanvas(QWidget):
    """Internal QPainter stacked proportional bar for storage categories."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumHeight(20)
        self.setMaximumHeight(24)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._tokens: ThemeTokens = get_active_tokens()
        self._segments: list[tuple[str, float, QColor]] = []

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update track color tokens and repaint."""
        self._tokens = tokens
        self.update()

    def sizeHint(self) -> QSize:
        return QSize(260, 22)

    def set_segments(self, segments: list[tuple[str, float, QColor]]) -> None:
        self._segments = list(segments)
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        w = self.width()
        h = self.height()
        if w < 12 or h < 8:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)

        rect = QRectF(1.0, 2.0, float(w - 2), float(h - 4))
        radius = min(5.0, rect.height() / 2.0)
        clip = QPainterPath()
        clip.addRoundedRect(rect, radius, radius)

        painter.fillPath(clip, QBrush(parse_color(self._tokens.chart_track)))
        if not self._segments:
            return

        painter.setClipPath(clip)
        total_w = rect.width()
        cursor = rect.left()
        last_idx = len(self._segments) - 1

        for idx, (_name, ratio, color) in enumerate(self._segments):
            if ratio <= 0.0:
                continue
            remaining = rect.right() - cursor
            if remaining <= 0.0:
                break
            if idx == last_idx:
                seg_w = remaining
            else:
                seg_w = min(remaining, max(2.0, total_w * ratio))
            painter.fillRect(QRectF(cursor, rect.top(), seg_w, rect.height()), color)
            cursor += seg_w


class CategoryDistributionWidget(QWidget):
    """Proportional bar + accessible legend widget displaying file-type distribution."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setObjectName("CategoryDistributionWidget")
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(140)
        self.setAccessibleName("File type distribution chart")

        self._tokens: ThemeTokens = get_active_tokens()
        self._categories: list[StorageCategoryStat] = []
        self._total_bytes: int = 0
        self._legend_rows: list[QWidget] = []

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(8)

        self._summary_label = QLabel("No storage scan data available.", self)
        self._summary_label.setObjectName("StorageChartSummary")
        self._summary_label.setWordWrap(True)

        self._bar_canvas = _CategoryBarCanvas(self)

        self._legend_container = QWidget(self)
        self._legend_layout = QVBoxLayout(self._legend_container)
        self._legend_layout.setContentsMargins(0, 0, 0, 0)
        self._legend_layout.setSpacing(4)

        layout.addWidget(self._summary_label)
        layout.addWidget(self._bar_canvas)
        layout.addWidget(self._legend_container)

        self.clear()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update chart palette tokens and re-render category bars and swatches."""
        self._tokens = tokens
        self._bar_canvas.apply_theme(tokens)
        if self._categories:
            self.set_categories(self._categories, self._total_bytes)

    def clear(self) -> None:
        """Reset chart and legend to empty state."""
        self.set_categories([], 0)

    def categories(self) -> list[StorageCategoryStat]:
        """Return currently displayed category statistics."""
        return list(self._categories)

    def summary_text(self) -> str:
        """Return the textual summary shown alongside the chart."""
        return self._summary_label.text()

    def set_analysis_result(self, result: StorageAnalysisResult) -> None:
        """Update chart directly from a `StorageAnalysisResult`."""
        self.set_categories(result.categories, result.total_bytes)

    def set_categories(
        self,
        categories: list[StorageCategoryStat],
        total_bytes: int,
    ) -> None:
        """Populate chart segments and accessible legend entries."""
        self._categories = list(categories)
        self._total_bytes = max(0, int(total_bytes))
        self._clear_legend()

        if not self._categories:
            self._bar_canvas.set_segments([])
            msg = "No categorized files to display."
            self._summary_label.setText(msg)
            self.setAccessibleDescription(msg)
            self.setToolTip(msg)
            return

        total_files = sum(max(0, c.file_count) for c in self._categories)
        use_byte_weights = self._total_bytes > 0
        denominator = float(self._total_bytes if use_byte_weights else max(1, total_files))

        segments: list[tuple[str, float, QColor]] = []
        accessible_parts: list[str] = []

        for idx, stat_item in enumerate(self._categories):
            color = _category_color(stat_item.category, idx, self._tokens)
            numerator = float(stat_item.total_bytes if use_byte_weights else max(0, stat_item.file_count))
            ratio = (numerator / denominator) if denominator > 0 else 0.0
            if ratio > 0.0:
                segments.append((stat_item.category, ratio, color))

            pct_display = stat_item.share_percent if use_byte_weights else (ratio * 100.0)
            size_text = format_size(stat_item.total_bytes)
            accessible_parts.append(
                f"{stat_item.category}: {size_text} ({stat_item.file_count} files, {pct_display:.1f}%)"
            )
            self._add_legend_row(stat_item, color, pct_display)

        self._bar_canvas.set_segments(segments)
        if use_byte_weights:
            summary = (
                f"{len(self._categories)} categories • {format_size(self._total_bytes)} "
                f"logical size across {total_files:,} files"
            )
        else:
            summary = (
                f"0 B total across {total_files:,} files — showing distribution by file count"
            )
        self._summary_label.setText(summary)
        full_desc = f"{summary}. " + "; ".join(accessible_parts)
        self.setAccessibleDescription(full_desc)
        self.setToolTip("\n".join(accessible_parts))

    def _clear_legend(self) -> None:
        while self._legend_layout.count():
            item = self._legend_layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.hide()
                widget.deleteLater()
        self._legend_rows.clear()

    def _add_legend_row(
        self,
        stat_item: StorageCategoryStat,
        color: QColor,
        pct_display: float,
    ) -> None:
        row = QWidget(self._legend_container)
        row_layout = QHBoxLayout(row)
        row_layout.setContentsMargins(0, 1, 0, 1)
        row_layout.setSpacing(6)

        swatch = QFrame(row)
        swatch.setFixedSize(10, 10)
        swatch.setStyleSheet(
            f"background-color: {color.name()}; border-radius: 2px; border: none;"
        )

        name_label = _ElidedLabel(stat_item.category, row)
        name_label.setObjectName("StorageLegendName")
        name_label.setToolTip(stat_item.category)

        metrics_label = QLabel(
            f"{format_size(stat_item.total_bytes)} ({pct_display:.1f}%, {stat_item.file_count:,})",
            row,
        )
        metrics_label.setObjectName("StorageLegendValue")
        metrics_label.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        row_layout.addWidget(swatch)
        row_layout.addWidget(name_label, 1)
        row_layout.addWidget(metrics_label)
        self._legend_layout.addWidget(row)
        self._legend_rows.append(row)


class _ElidedLabel(QLabel):
    """Single-line label that elides overly long category names cleanly on narrow widths."""

    def __init__(self, text: str = "", parent: QWidget | None = None) -> None:
        super().__init__(text, parent)
        self._full_text = text
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)

    def full_text(self) -> str:
        return self._full_text

    def setText(self, text: str) -> None:
        self._full_text = text
        self._update_elided()

    def resizeEvent(self, event) -> None:  # type: ignore[override]
        super().resizeEvent(event)
        self._update_elided()

    def _update_elided(self) -> None:
        avail = max(24, self.width())
        elided = QFontMetrics(self.font()).elidedText(
            self._full_text, Qt.TextElideMode.ElideRight, avail
        )
        super().setText(elided)


class FolderSizeBarChart(QWidget):
    """QPainter horizontal bar chart comparing sizes of top folders."""

    def __init__(self, parent: QWidget | None = None, *, max_bars: int = 8) -> None:
        super().__init__(parent)
        self.setObjectName("FolderSizeBarChart")
        self._tokens: ThemeTokens = get_active_tokens()
        self._max_bars = max(1, max_bars)
        self._folders: list[RankedStorageItem] = []
        self._total_bytes: int = 0
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.setMinimumSize(140, 80)
        self.setAccessibleName("Folder size comparison chart")
        self.clear()

    def apply_theme(self, tokens: ThemeTokens) -> None:
        """Update chart typography and bar palette tokens and repaint."""
        self._tokens = tokens
        self.update()

    def sizeHint(self) -> QSize:
        rows = max(2, len(self._folders))
        return QSize(320, max(88, rows * 28 + 16))

    def clear(self) -> None:
        """Reset folder breakdown chart."""
        self.set_folders([], 0)

    def folders(self) -> list[RankedStorageItem]:
        """Return displayed folder items."""
        return list(self._folders)

    def set_analysis_result(self, result: StorageAnalysisResult) -> None:
        """Populate bars from direct children (or largest folders if flat)."""
        source = result.direct_children if result.direct_children else result.largest_folders
        self.set_folders(source, result.total_bytes)

    def set_folders(self, folders: list[RankedStorageItem], total_bytes: int) -> None:
        """Update displayed folder bars cleanly."""
        self._folders = list(folders[: self._max_bars])
        self._total_bytes = max(0, int(total_bytes))
        self.updateGeometry()

        if not self._folders:
            msg = "No subfolders to display."
            self.setAccessibleDescription(msg)
            self.setToolTip(msg)
        else:
            lines = [
                f"{f.name}: {format_size(f.size_bytes)} ({f.file_count:,} files)"
                for f in self._folders
            ]
            self.setAccessibleDescription("; ".join(lines))
            self.setToolTip("\n".join(lines))
        self.update()

    def paintEvent(self, _event: QPaintEvent) -> None:
        w = self.width()
        h = self.height()
        if w < 40 or h < 28:
            return

        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        fm = QFontMetrics(self.font())
        t = self._tokens

        if not self._folders:
            painter.setPen(parse_color(t.chart_empty))
            empty_msg = fm.elidedText(
                "No subfolder size breakdown available.",
                Qt.TextElideMode.ElideRight,
                max(20, w - 16),
            )
            painter.drawText(QRectF(8.0, 0.0, float(w - 16), float(h)), Qt.AlignmentFlag.AlignCenter, empty_msg)
            return

        pad_x = 8.0
        pad_y = 6.0
        row_h = min(28.0, max(18.0, (h - 2 * pad_y) / max(1, len(self._folders))))
        show_size_col = w >= 210
        label_w = min(130.0, max(54.0, w * 0.34))
        size_w = 88.0 if show_size_col else 0.0
        gap = 8.0
        bar_x = pad_x + label_w + gap
        bar_w = max(16.0, w - bar_x - pad_x - (size_w + gap if show_size_col else 0.0))

        ref_max = max((f.size_bytes for f in self._folders), default=0)
        denom = max(1, self._total_bytes, ref_max)
        label_pen = parse_color(t.chart_label)
        value_pen = parse_color(t.chart_value)
        track_brush = QBrush(parse_color(t.chart_track))
        bar_palette = t.fallback_palette

        y = pad_y
        for idx, item in enumerate(self._folders):
            if y + 14.0 > h - 2.0:
                break
            row_rect = QRectF(pad_x, y, label_w, row_h)
            elided_name = fm.elidedText(item.name, Qt.TextElideMode.ElideRight, int(label_w))
            painter.setPen(label_pen)
            painter.drawText(row_rect, Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, elided_name)

            track_h = min(12.0, row_h - 6.0)
            track_y = y + (row_h - track_h) / 2.0
            track_rect = QRectF(bar_x, track_y, bar_w, track_h)
            track_path = QPainterPath()
            track_path.addRoundedRect(track_rect, 4.0, 4.0)
            painter.fillPath(track_path, track_brush)

            if item.size_bytes > 0:
                ratio = min(1.0, item.size_bytes / denom)
                fill_w = min(bar_w, max(3.0, bar_w * ratio))
                painter.save()
                painter.setClipPath(track_path)
                bar_hex = bar_palette[idx % len(bar_palette)] if bar_palette else t.accent
                painter.fillRect(QRectF(bar_x, track_y, fill_w, track_h), parse_color(bar_hex))
                painter.restore()

            if show_size_col:
                pct = (item.size_bytes / self._total_bytes) * 100.0 if self._total_bytes > 0 else 0.0
                size_label = fm.elidedText(
                    f"{format_size(item.size_bytes)} ({pct:.0f}%)",
                    Qt.TextElideMode.ElideRight,
                    int(size_w),
                )
                painter.setPen(value_pen)
                painter.drawText(
                    QRectF(bar_x + bar_w + gap, y, size_w, row_h),
                    Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
                    size_label,
                )

            y += row_h
