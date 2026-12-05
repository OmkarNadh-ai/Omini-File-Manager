"""Reusable high-DPI themed vector icon helper rendered via QPainter."""

from __future__ import annotations

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QPainter, QPainterPath, QPen, QPixmap

from omnifile.config import get_resource_path
from omnifile.ui.theme import parse_color

_FALLBACK_ICON_NAME = "__fallback__"
_ICON_CACHE: dict[tuple[str, str, int, int], QIcon] = {}
_APP_ICON_CACHE: dict[str, QIcon] = {}
APP_ICON_PATHS = (
    "assets/icons/OmniFileManager.ico",
    "assets/icons/OmniFileManager.png",
)


def _resolve_dpr(dpr: float | None) -> float:
    if dpr is not None and dpr > 0.0:
        return max(1.0, float(dpr))
    try:
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            screen = app.primaryScreen()
            if screen is not None:
                return max(1.0, float(screen.devicePixelRatio()))
    except RuntimeError:
        pass
    return 1.0


def _draw_back(p: QPainter, _s: float) -> None:
    p.drawLine(QPointF(19, 12), QPointF(5, 12))
    p.drawPolyline([QPointF(11, 6), QPointF(5, 12), QPointF(11, 18)])


def _draw_forward(p: QPainter, _s: float) -> None:
    p.drawLine(QPointF(5, 12), QPointF(19, 12))
    p.drawPolyline([QPointF(13, 6), QPointF(19, 12), QPointF(13, 18)])


def _draw_up(p: QPainter, _s: float) -> None:
    p.drawLine(QPointF(12, 19), QPointF(12, 5))
    p.drawPolyline([QPointF(6, 11), QPointF(12, 5), QPointF(18, 11)])


def _draw_downloads(p: QPainter, _s: float) -> None:
    p.drawLine(QPointF(12, 4.5), QPointF(12, 15.5))
    p.drawPolyline([QPointF(7.5, 11.5), QPointF(12, 16.0), QPointF(16.5, 11.5)])
    p.drawPolyline([QPointF(5.0, 17.5), QPointF(5.0, 19.5), QPointF(19.0, 19.5), QPointF(19.0, 17.5)])


def _draw_refresh(p: QPainter, _s: float) -> None:
    rect = QRectF(4.5, 4.5, 15.0, 15.0)
    p.drawArc(rect, 35 * 16, 285 * 16)
    p.drawPolyline([QPointF(16.0, 4.5), QPointF(19.5, 6.2), QPointF(17.5, 9.5)])


def _draw_search(p: QPainter, _s: float) -> None:
    p.drawEllipse(QPointF(10.5, 10.5), 5.5, 5.5)
    p.drawLine(QPointF(14.7, 14.7), QPointF(19.5, 19.5))


def _draw_clear(p: QPainter, _s: float) -> None:
    p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
    p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))


def _draw_edit_path(p: QPainter, _s: float) -> None:
    path = QPainterPath()
    path.moveTo(4.5, 19.5)
    path.lineTo(8.5, 18.5)
    path.lineTo(18.5, 8.5)
    path.lineTo(15.5, 5.5)
    path.lineTo(5.5, 15.5)
    path.closeSubpath()
    p.drawPath(path)


def _draw_list_view(p: QPainter, _s: float) -> None:
    for y in (6.5, 12.0, 17.5):
        p.drawLine(QPointF(4.5, y), QPointF(5.5, y))
        p.drawLine(QPointF(8.5, y), QPointF(19.5, y))


def _draw_grid_view(p: QPainter, _s: float) -> None:
    for x in (4.5, 13.5):
        for y in (4.5, 13.5):
            p.drawRoundedRect(QRectF(x, y, 6.0, 6.0), 1.2, 1.2)


def _draw_sun(p: QPainter, _s: float) -> None:
    p.drawEllipse(QPointF(12.0, 12.0), 4.0, 4.0)
    # Cardinal rays
    p.drawLine(QPointF(12.0, 3.5), QPointF(12.0, 5.5))
    p.drawLine(QPointF(12.0, 18.5), QPointF(12.0, 20.5))
    p.drawLine(QPointF(3.5, 12.0), QPointF(5.5, 12.0))
    p.drawLine(QPointF(18.5, 12.0), QPointF(20.5, 12.0))
    # Diagonal rays
    p.drawLine(QPointF(6.0, 6.0), QPointF(7.5, 7.5))
    p.drawLine(QPointF(18.0, 6.0), QPointF(16.5, 7.5))
    p.drawLine(QPointF(6.0, 18.0), QPointF(7.5, 16.5))
    p.drawLine(QPointF(18.0, 18.0), QPointF(16.5, 16.5))


def _draw_moon(p: QPainter, _s: float) -> None:
    outer = QPainterPath()
    outer.addEllipse(QPointF(12.0, 12.0), 7.5, 7.5)
    inner = QPainterPath()
    inner.addEllipse(QPointF(16.2, 8.2), 6.2, 6.2)
    p.drawPath(outer.subtracted(inner))


def _draw_recent(p: QPainter, _s: float) -> None:
    p.drawEllipse(QPointF(12.0, 12.0), 7.5, 7.5)
    p.drawPolyline([QPointF(12.0, 7.5), QPointF(12.0, 12.0), QPointF(15.5, 14.0)])


def _draw_storage(p: QPainter, _s: float) -> None:
    p.drawRoundedRect(QRectF(4.0, 4.5, 16.0, 15.0), 2.5, 2.5)
    p.drawLine(QPointF(4.5, 14.5), QPointF(19.5, 14.5))
    p.drawEllipse(QPointF(12.0, 9.5), 3.0, 3.0)
    p.drawPoint(QPointF(16.5, 17.0))


def _draw_folder(p: QPainter, _s: float) -> None:
    path = QPainterPath()
    path.moveTo(3.5, 6.5)
    path.lineTo(9.5, 6.5)
    path.lineTo(11.5, 8.5)
    path.lineTo(20.5, 8.5)
    path.lineTo(20.5, 18.0)
    path.lineTo(3.5, 18.0)
    path.closeSubpath()
    p.drawPath(path)


def _draw_new_folder(p: QPainter, _s: float) -> None:
    _draw_folder(p, _s)
    p.drawLine(QPointF(12.0, 11.2), QPointF(12.0, 15.8))
    p.drawLine(QPointF(9.7, 13.5), QPointF(14.3, 13.5))


def _draw_file(p: QPainter, _s: float) -> None:
    path = QPainterPath()
    path.moveTo(6.0, 3.5)
    path.lineTo(14.5, 3.5)
    path.lineTo(18.0, 7.0)
    path.lineTo(18.0, 20.5)
    path.lineTo(6.0, 20.5)
    path.closeSubpath()
    p.drawPath(path)
    p.drawPolyline([QPointF(14.5, 3.5), QPointF(14.5, 7.0), QPointF(18.0, 7.0)])


def _draw_home(p: QPainter, _s: float) -> None:
    p.drawPolyline([QPointF(3.5, 11.0), QPointF(12.0, 4.0), QPointF(20.5, 11.0)])
    p.drawPolyline([QPointF(6.0, 9.5), QPointF(6.0, 19.5), QPointF(18.0, 19.5), QPointF(18.0, 9.5)])


def _draw_drive(p: QPainter, _s: float) -> None:
    p.drawRoundedRect(QRectF(3.5, 6.5, 17.0, 11.0), 2.2, 2.2)
    p.drawLine(QPointF(6.5, 14.5), QPointF(13.5, 14.5))
    p.drawPoint(QPointF(17.0, 14.5))


def _draw_delete(p: QPainter, _s: float) -> None:
    p.drawLine(QPointF(4.5, 6.5), QPointF(19.5, 6.5))
    p.drawLine(QPointF(9.5, 4.0), QPointF(14.5, 4.0))
    p.drawRoundedRect(QRectF(6.5, 6.5, 11.0, 13.0), 1.5, 1.5)
    p.drawLine(QPointF(10.0, 10.0), QPointF(10.0, 16.5))
    p.drawLine(QPointF(14.0, 10.0), QPointF(14.0, 16.5))


def _draw_info(p: QPainter, _s: float) -> None:
    p.drawEllipse(QPointF(12.0, 12.0), 8.0, 8.0)
    p.drawPoint(QPointF(12.0, 8.2))
    p.drawLine(QPointF(12.0, 11.2), QPointF(12.0, 16.5))


def _draw_warning(p: QPainter, _s: float) -> None:
    path = QPainterPath()
    path.moveTo(12.0, 4.0)
    path.lineTo(20.5, 19.0)
    path.lineTo(3.5, 19.0)
    path.closeSubpath()
    p.drawPath(path)
    p.drawLine(QPointF(12.0, 9.5), QPointF(12.0, 13.8))
    p.drawPoint(QPointF(12.0, 16.5))


def _draw_fallback(p: QPainter, _s: float) -> None:
    p.drawRoundedRect(QRectF(5.0, 5.0, 14.0, 14.0), 3.0, 3.0)
    p.drawPoint(QPointF(12.0, 12.0))


_ICON_DRAWERS: dict[str, Callable[[QPainter, float], None]] = {
    "back": _draw_back,
    "forward": _draw_forward,
    "up": _draw_up,
    "refresh": _draw_refresh,
    "search": _draw_search,
    "clear": _draw_clear,
    "edit_path": _draw_edit_path,
    "list_view": _draw_list_view,
    "grid_view": _draw_grid_view,
    "sun": _draw_sun,
    "moon": _draw_moon,
    "recent": _draw_recent,
    "storage": _draw_storage,
    "home": _draw_home,
    "desktop": _draw_drive,
    "documents": _draw_file,
    "downloads": _draw_downloads,
    "pictures": _draw_grid_view,
    "folder": _draw_folder,
    "new_folder": _draw_new_folder,
    "file": _draw_file,
    "open": _draw_folder,
    "drive": _draw_drive,
    "network_drive": _draw_drive,
    "optical_drive": _draw_storage,
    "delete": _draw_delete,
    "info": _draw_info,
    "warning": _draw_warning,
    "error": _draw_warning,
}


def known_icon_names() -> tuple[str, ...]:
    """Return all registered vector icon names."""
    return tuple(sorted(_ICON_DRAWERS.keys()))


def _canonical_icon_name(name: str) -> str:
    clean_name = name.strip().lower()
    return clean_name if clean_name in _ICON_DRAWERS else _FALLBACK_ICON_NAME


def make_icon_cache_key(
    name: str,
    *,
    color: QColor | str = "#f1f5f9",
    size: int = 18,
    dpr: float | None = None,
) -> tuple[str, str, int, int]:
    """Build deterministic `(name, color_hex, logical_size, dpr_millis)` cache key."""
    canonical_name = _canonical_icon_name(name)
    qcolor = color if isinstance(color, QColor) else parse_color(color)
    color_hex = qcolor.name(QColor.NameFormat.HexArgb) if qcolor.isValid() else "#fff1f5f9"
    logical_size = max(8, int(size))
    dpr_millis = round(_resolve_dpr(dpr) * 1000)
    return (canonical_name, color_hex, logical_size, dpr_millis)


def get_icon(
    name: str,
    *,
    color: QColor | str = "#f1f5f9",
    size: int = 18,
    dpr: float | None = None,
) -> QIcon:
    """Return a cached high-DPI vector `QIcon` tinted to `color` at `size` logical px."""
    key = make_icon_cache_key(name, color=color, size=size, dpr=dpr)
    cached = _ICON_CACHE.get(key)
    if cached is not None:
        return cached

    canonical_name, color_hex, logical_size, dpr_millis = key
    resolved_dpr = dpr_millis / 1000.0
    pixel_size = max(8, round(logical_size * resolved_dpr))

    pixmap = QPixmap(QSize(pixel_size, pixel_size))
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(resolved_dpr)

    drawer = _ICON_DRAWERS.get(canonical_name, _draw_fallback)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    # Draw cleanly in a canonical 24x24 viewBox scaled to logical size.
    scale = logical_size / 24.0
    painter.scale(scale, scale)

    pen = QPen(QColor(color_hex), 1.85, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    drawer(painter, 24.0)
    painter.end()

    icon = QIcon(pixmap)
    _ICON_CACHE[key] = icon
    return icon


def clear_icon_cache() -> None:
    """Clear all cached vector icons."""
    _ICON_CACHE.clear()
    _APP_ICON_CACHE.clear()


def icon_cache_size() -> int:
    """Return number of cached vector icon variants."""
    return len(_ICON_CACHE)


def get_app_icon() -> QIcon:
    """Return the centralized application icon resolved via `get_resource_path`."""
    for rel_path in APP_ICON_PATHS:
        candidate = get_resource_path(rel_path)
        cache_key = str(candidate)
        cached = _APP_ICON_CACHE.get(cache_key)
        if cached is not None:
            return cached
        try:
            if not candidate.is_file():
                continue
        except OSError:
            continue
        icon = QIcon(cache_key)
        if not icon.isNull():
            _APP_ICON_CACHE[cache_key] = icon
            return icon
    return QIcon()
