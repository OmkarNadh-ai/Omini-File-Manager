"""Safe Windows 10/11 DWM backdrop and frame integration using stdlib `ctypes`."""

from __future__ import annotations

import ctypes
import sys
from dataclasses import dataclass
from typing import Any

from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QWidget

DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1 = 19
DWMWA_USE_IMMERSIVE_DARK_MODE = 20
DWMWA_WINDOW_CORNER_PREFERENCE = 33
DWMWA_BORDER_COLOR = 34
DWMWA_CAPTION_COLOR = 35
DWMWA_TEXT_COLOR = 36
DWMWA_SYSTEMBACKDROP_TYPE = 38

DWMWCP_DEFAULT = 0
DWMWCP_DONOTROUND = 1
DWMWCP_ROUND = 2
DWMWCP_ROUNDSMALL = 3

DWMSBT_AUTO = 0
DWMSBT_NONE = 1
DWMSBT_MAINWINDOW = 2
DWMSBT_TRANSIENTWINDOW = 3
DWMSBT_TABBEDWINDOW = 4

_VALID_CORNER_PREFERENCES = frozenset(
    {DWMWCP_DEFAULT, DWMWCP_DONOTROUND, DWMWCP_ROUND, DWMWCP_ROUNDSMALL}
)
_VALID_SYSTEM_BACKDROPS = frozenset(
    {
        DWMSBT_AUTO,
        DWMSBT_NONE,
        DWMSBT_MAINWINDOW,
        DWMSBT_TRANSIENTWINDOW,
        DWMSBT_TABBEDWINDOW,
    }
)

_MIN_WIN10_DARK_BUILD = 17763
_MIN_WIN11_BUILD = 22000
_MIN_WIN11_22H2_BUILD = 22621


@dataclass(frozen=True, slots=True)
class BackdropResult:
    """Outcome summary returned by `apply_window_backdrop()` without raising."""

    applied: bool
    reason: str
    applied_attributes: tuple[int, ...] = ()
    failed_attributes: tuple[int, ...] = ()
    hwnd: int | None = None


def hex_to_colorref(hex_color: str) -> int | None:
    """Convert `#RRGGBB` hex color string into Win32 `COLORREF` (`0x00BBGGRR`)."""
    cleaned = hex_color.strip().lstrip("#")
    if len(cleaned) != 6:
        return None
    try:
        r = int(cleaned[0:2], 16)
        g = int(cleaned[2:4], 16)
        b = int(cleaned[4:6], 16)
    except ValueError:
        return None
    return (b << 16) | (g << 8) | r


def _qt_platform_name() -> str:
    try:
        return QGuiApplication.platformName().strip().lower()
    except RuntimeError:
        return ""


def _windows_version_tuple(
    winver_override: tuple[int, int, int] | None = None,
) -> tuple[int, int, int]:
    if winver_override is not None:
        return winver_override
    getter = getattr(sys, "getwindowsversion", None)
    if callable(getter):
        ver = getter()
        return (int(ver.major), int(ver.minor), int(ver.build))
    return (0, 0, 0)


def _resolve_dwmapi(dwmapi_override: Any = None) -> Any | None:
    if dwmapi_override is not None:
        return dwmapi_override
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    try:
        dwmapi = getattr(windll, "dwmapi", None)
    except OSError:
        return None
    if dwmapi is None or not hasattr(dwmapi, "DwmSetWindowAttribute"):
        return None
    return dwmapi


def is_dwm_available(
    *,
    platform_override: str | None = None,
    qt_platform_override: str | None = None,
    winver_override: tuple[int, int, int] | None = None,
    dwmapi_override: Any = None,
) -> bool:
    """Return True when running interactively on a DWM-capable Windows host."""
    os_platform = platform_override if platform_override is not None else sys.platform
    if os_platform != "win32":
        return False

    qt_plat = qt_platform_override if qt_platform_override is not None else _qt_platform_name()
    if qt_plat == "offscreen":
        return False

    major, _minor, build = _windows_version_tuple(winver_override)
    if major < 10 or build < _MIN_WIN10_DARK_BUILD:
        return False

    return _resolve_dwmapi(dwmapi_override) is not None


def _set_dwm_dword(dwmapi: Any, hwnd: int, attribute: int, value: int) -> bool:
    dword = ctypes.c_int(int(value))
    try:
        hr = int(
            dwmapi.DwmSetWindowAttribute(
                ctypes.c_void_p(hwnd),
                ctypes.c_uint(attribute),
                ctypes.byref(dword),
                ctypes.sizeof(dword),
            )
        )
    except (OSError, AttributeError, ctypes.ArgumentError, TypeError, ValueError):
        return False
    return hr == 0


def apply_window_backdrop(
    window: QWidget | None,
    *,
    dark_mode: bool = True,
    round_corners: bool = True,
    corner_preference: int = DWMWCP_ROUND,
    backdrop_type: int | None = DWMSBT_MAINWINDOW,
    caption_hex: str | None = None,
    border_hex: str | None = None,
    text_hex: str | None = None,
    platform_override: str | None = None,
    qt_platform_override: str | None = None,
    winver_override: tuple[int, int, int] | None = None,
    dwmapi_override: Any = None,
) -> BackdropResult:
    """Safely apply Windows 10/11 dark title bar, corner rounding, frame colors, and Mica.

    Never forces `WA_TranslucentBackground`, never raises on unsupported systems,
    and performs a clean no-op under Qt's `offscreen` test platform.
    """
    if window is None:
        return BackdropResult(False, "missing_window")

    os_platform = platform_override if platform_override is not None else sys.platform
    if os_platform != "win32":
        return BackdropResult(False, "non_windows")

    qt_plat = qt_platform_override if qt_platform_override is not None else _qt_platform_name()
    if qt_plat == "offscreen":
        return BackdropResult(False, "offscreen_platform")

    major, _minor, build = _windows_version_tuple(winver_override)
    if major < 10 or build < _MIN_WIN10_DARK_BUILD:
        return BackdropResult(False, "unsupported_windows_version")

    dwmapi = _resolve_dwmapi(dwmapi_override)
    if dwmapi is None:
        return BackdropResult(False, "dwmapi_unavailable")

    is_window_fn = getattr(window, "isWindow", None)
    if not callable(is_window_fn):
        return BackdropResult(False, "not_top_level_window")
    try:
        if not bool(is_window_fn()):
            return BackdropResult(False, "not_top_level_window")
    except (RuntimeError, TypeError, ValueError):
        return BackdropResult(False, "invalid_window_handle")

    try:
        hwnd = int(window.winId())
    except (RuntimeError, TypeError, ValueError):
        return BackdropResult(False, "invalid_window_handle")
    if hwnd <= 0:
        return BackdropResult(False, "invalid_window_handle")

    applied_attrs: list[int] = []
    failed_attrs: list[int] = []

    def _try_attr(attribute: int, value: int) -> bool:
        if _set_dwm_dword(dwmapi, hwnd, attribute, value):
            applied_attrs.append(attribute)
            return True
        failed_attrs.append(attribute)
        return False

    dark_val = 1 if dark_mode else 0
    if not _try_attr(DWMWA_USE_IMMERSIVE_DARK_MODE, dark_val):
        _try_attr(DWMWA_USE_IMMERSIVE_DARK_MODE_BEFORE_20H1, dark_val)

    if build >= _MIN_WIN11_BUILD:
        if round_corners and corner_preference in _VALID_CORNER_PREFERENCES:
            _try_attr(DWMWA_WINDOW_CORNER_PREFERENCE, corner_preference)
        if caption_hex:
            cref = hex_to_colorref(caption_hex)
            if cref is not None:
                _try_attr(DWMWA_CAPTION_COLOR, cref)
        if border_hex:
            bref = hex_to_colorref(border_hex)
            if bref is not None:
                _try_attr(DWMWA_BORDER_COLOR, bref)
        if text_hex:
            tref = hex_to_colorref(text_hex)
            if tref is not None:
                _try_attr(DWMWA_TEXT_COLOR, tref)

    if (
        build >= _MIN_WIN11_22H2_BUILD
        and backdrop_type is not None
        and backdrop_type in _VALID_SYSTEM_BACKDROPS
    ):
        _try_attr(DWMWA_SYSTEMBACKDROP_TYPE, backdrop_type)

    return BackdropResult(
        applied=bool(applied_attrs),
        reason="ok" if applied_attrs else "dwm_call_failed",
        applied_attributes=tuple(applied_attrs),
        failed_attributes=tuple(failed_attrs),
        hwnd=hwnd,
    )
