"""Stage 8 Step 1 unit and Qt tests for ThemeTokens, ThemeManager, win_backdrop, and icons."""

from __future__ import annotations

import dataclasses
import os
from types import SimpleNamespace

import pytest
from PySide6.QtCore import QSize, Qt, qInstallMessageHandler
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication, QWidget

from omnifile.ui.icons import (
    clear_icon_cache,
    get_icon,
    icon_cache_size,
    known_icon_names,
    make_icon_cache_key,
)
from omnifile.ui.theme import (
    DARK_GLASS_TOKENS,
    LIGHT_TOKENS,
    SUPPORTED_THEMES,
    ThemeManager,
    ThemeTokens,
    build_base_font,
    build_palette,
    build_stylesheet,
    get_theme_tokens,
    parse_color,
)
from omnifile.ui.win_backdrop import (
    DWMSBT_MAINWINDOW,
    DWMSBT_NONE,
    DWMSBT_TRANSIENTWINDOW,
    DWMWCP_ROUND,
    DWMWA_BORDER_COLOR,
    DWMWA_CAPTION_COLOR,
    DWMWA_SYSTEMBACKDROP_TYPE,
    DWMWA_TEXT_COLOR,
    DWMWA_USE_IMMERSIVE_DARK_MODE,
    DWMWA_WINDOW_CORNER_PREFERENCE,
    apply_window_backdrop,
    hex_to_colorref,
    is_dwm_available,
)


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def _relative_luminance(color: QColor) -> float:
    def _lin(channel: float) -> float:
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4

    r = _lin(color.redF())
    g = _lin(color.greenF())
    b = _lin(color.blueF())
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _composite_over(fg_str: str, bg: QColor) -> QColor:
    fg = parse_color(fg_str)
    if fg.alphaF() >= 0.999:
        return fg
    a = fg.alphaF()
    return QColor.fromRgbF(
        fg.redF() * a + bg.redF() * (1.0 - a),
        fg.greenF() * a + bg.greenF() * (1.0 - a),
        fg.blueF() * a + bg.blueF() * (1.0 - a),
    )


def _contrast_ratio(fg_str: str, bg_str: str, base_str: str | None = None) -> float:
    base = parse_color(base_str or bg_str)
    bg = _composite_over(bg_str, base)
    fg = _composite_over(fg_str, bg)
    l1 = _relative_luminance(fg)
    l2 = _relative_luminance(bg)
    hi, lo = max(l1, l2), min(l1, l2)
    return (hi + 0.05) / (lo + 0.05)


def test_theme_tokens_immutability_validity_and_contrast() -> None:
    assert SUPPORTED_THEMES == ("dark", "light")
    assert get_theme_tokens("dark") is DARK_GLASS_TOKENS
    assert get_theme_tokens("light") is LIGHT_TOKENS
    assert get_theme_tokens("unknown") is DARK_GLASS_TOKENS

    with pytest.raises(dataclasses.FrozenInstanceError):
        DARK_GLASS_TOKENS.text_primary = "#000000"  # type: ignore[misc]

    for tokens in (DARK_GLASS_TOKENS, LIGHT_TOKENS):
        assert isinstance(tokens, ThemeTokens)
        assert tokens.font_size_base > 0
        assert tokens.radius_panel >= tokens.radius_control >= tokens.radius_pill > 0
        assert tokens.spacing_lg > tokens.spacing_md > tokens.spacing_sm > tokens.spacing_xs > 0
        assert len(tokens.category_color_map()) >= 9

        for color_field in (
            tokens.canvas_base,
            tokens.canvas_elevated,
            tokens.surface_shell,
            tokens.surface_card,
            tokens.surface_well,
            tokens.border_subtle,
            tokens.border_strong,
            tokens.text_primary,
            tokens.text_secondary,
            tokens.text_muted,
            tokens.accent,
            tokens.warning_text,
            tokens.error_text,
            tokens.chart_label,
            tokens.chart_value,
        ):
            parsed = parse_color(color_field)
            assert parsed.isValid() is True, f"Invalid color {color_field}"

        # Verify readability contrast on main card/well surfaces
        assert _contrast_ratio(tokens.text_primary, tokens.surface_well, tokens.canvas_base) >= 7.0
        assert _contrast_ratio(tokens.text_primary, tokens.surface_card, tokens.canvas_base) >= 7.0
        assert _contrast_ratio(tokens.text_secondary, tokens.surface_shell, tokens.canvas_base) >= 4.5
        assert _contrast_ratio(tokens.text_muted, tokens.surface_well, tokens.canvas_base) >= 3.5
        assert _contrast_ratio(tokens.chart_label, tokens.surface_card, tokens.canvas_base) >= 7.0
        assert _contrast_ratio(tokens.warning_text, tokens.warning_bg, tokens.canvas_base) >= 4.5
        assert _contrast_ratio(tokens.error_text, tokens.error_bg, tokens.canvas_base) >= 4.5


def test_parse_color_rgba_hex_edge_cases_and_custom_palette() -> None:
    # Valid hex formats (preserving alpha)
    solid_hex = parse_color("#0b0e14")
    assert solid_hex.isValid() and solid_hex.alpha() == 255
    argb_hex = parse_color("#803b82f6")
    assert argb_hex.isValid()
    assert (argb_hex.red(), argb_hex.green(), argb_hex.blue(), argb_hex.alpha()) == (59, 130, 246, 128)

    # CSS integer alpha 0 and 1 (1 must be fully opaque, not 1/255)
    alpha_zero = parse_color("rgba(255, 255, 255, 0)")
    assert alpha_zero.isValid() and alpha_zero.alpha() == 0
    alpha_one_int = parse_color("rgba(255, 255, 255, 1)")
    assert alpha_one_int.isValid() and alpha_one_int.alpha() == 255
    alpha_one_float = parse_color("rgba(255, 255, 255, 1.0)")
    assert alpha_one_float.isValid() and alpha_one_float.alpha() == 255

    # Fractional CSS alpha and Qt 0..255 integer alpha
    frac_half = parse_color("rgba(16, 32, 48, 0.5)")
    assert frac_half.isValid()
    assert (frac_half.red(), frac_half.green(), frac_half.blue(), frac_half.alpha()) == (16, 32, 48, 128)
    frac_leading_dot = parse_color("rgba(16, 32, 48, .25)")
    assert frac_leading_dot.isValid() and frac_leading_dot.alpha() == 64
    qss_alpha = parse_color("rgba(21, 26, 37, 212)")
    assert qss_alpha.isValid() and qss_alpha.alpha() == 212

    # Invalid hex, out-of-range channels/alpha, and malformed strings must be rejected (not clamped)
    for bad in (
        "",
        "   ",
        "bad",
        "#gggggg",
        "#12345",
        "rgba(300, 0, 0, 0.5)",
        "rgba(0, 999, 0, 1.0)",
        "rgba(-1, 0, 0, 0.5)",
        "rgba(10, 20, 30, 1.5)",
        "rgba(10, 20, 30, 256)",
        "rgba(10, 20, 30)",
    ):
        assert parse_color(bad).isValid() is False, f"Expected invalid color for {bad!r}"

    # Custom ThemeTokens variant drives every QPalette role without falling back to hardcoded dark/light hexes
    custom = dataclasses.replace(
        DARK_GLASS_TOKENS,
        is_dark=True,
        canvas_base="#221133",
        canvas_elevated="#2d1942",
        surface_card="#3b2354",
        surface_card_alt="#311c47",
        surface_overlay="#442961",
        surface_pressed="#5b3482",
        border_subtle="#6a498f",
        border_strong="#805cab",
        accent="#ff00aa",
        accent_hover="#ff66cc",
        accent_pressed="#cc0088",
        font_family="Consolas, monospace",
        font_size_base=14,
        scrollbar_handle="#805cab",
        scrollbar_hover="#9973c7",
    )
    custom_palette = build_palette(custom)
    assert custom_palette.color(QPalette.ColorRole.Window) == QColor("#221133")
    assert custom_palette.color(QPalette.ColorRole.Base) == QColor("#2d1942")
    assert custom_palette.color(QPalette.ColorRole.Button) == QColor("#3b2354")
    assert custom_palette.color(QPalette.ColorRole.AlternateBase) == QColor("#311c47")
    assert custom_palette.color(QPalette.ColorRole.ToolTipBase) == QColor("#442961")
    assert custom_palette.color(QPalette.ColorRole.Highlight) == QColor("#ff00aa")
    assert custom_palette.color(QPalette.ColorRole.Link) == QColor("#ff66cc")
    assert custom_palette.color(QPalette.ColorRole.LinkVisited) == QColor("#cc0088")
    assert custom_palette.color(QPalette.ColorRole.Mid) == QColor("#805cab")
    assert custom_palette.color(QPalette.ColorRole.Shadow) == QColor("#221133").darker(150)

    custom_font = build_base_font(custom)
    assert custom_font.pixelSize() == 14
    assert "Consolas" in custom_font.families()

    custom_qss = build_stylesheet(custom)
    assert custom.surface_pressed in custom_qss
    assert custom.scrollbar_handle in custom_qss
    assert custom.scrollbar_hover in custom_qss
    assert "QWidget {\n    font-family:" not in custom_qss


def test_theme_manager_switching_signals_qss_parsing_and_no_accumulation(
    qapp: QApplication,
) -> None:
    qt_warnings: list[str] = []
    prev_handler = qInstallMessageHandler(
        lambda _mode, _ctx, msg: qt_warnings.append(str(msg))
    )
    try:
        manager = ThemeManager(initial_theme="dark")
        assert manager.theme_name() == "dark"
        assert manager.tokens() is DARK_GLASS_TOKENS

        emitted: list[ThemeTokens] = []
        manager.theme_changed.connect(emitted.append)

        # Setting identical theme must not re-emit
        assert manager.set_theme("dark") is False
        assert emitted == []

        # Palette and stylesheet contain valid theme properties
        dark_palette = build_palette(DARK_GLASS_TOKENS)
        assert dark_palette.color(QPalette.ColorRole.Window) == QColor(
            DARK_GLASS_TOKENS.canvas_base
        )
        dark_qss = build_stylesheet(DARK_GLASS_TOKENS)
        assert "QMainWindow" in dark_qss
        assert "QWidget#StorageAnalysisView" in dark_qss
        assert "QMenu" in dark_qss

        # Apply repeatedly to a widget with custom pre-existing rule without accumulation
        probe_widget = QWidget()
        probe_widget.setStyleSheet("QLabel#CustomTag { padding: 2px; }")
        manager.apply_to_widget(probe_widget)
        first_qss = probe_widget.styleSheet()
        assert "QLabel#CustomTag" in first_qss
        manager.apply_to_widget(probe_widget)
        manager.apply_to_widget(probe_widget)
        assert probe_widget.styleSheet() == first_qss
        assert probe_widget.styleSheet().count("/* OMNIFILE_THEME_START */") == 1

        assert probe_widget.font().pixelSize() == DARK_GLASS_TOKENS.font_size_base
        assert "Segoe UI Variable" in probe_widget.font().families()
        assert DARK_GLASS_TOKENS.surface_pressed in first_qss
        assert DARK_GLASS_TOKENS.scrollbar_handle in first_qss
        assert DARK_GLASS_TOKENS.scrollbar_hover in first_qss

        # Switch to light and back to dark (round-trip) verifying signals & non-duplication
        assert manager.set_theme("light") is True
        assert manager.theme_name() == "light"
        assert manager.tokens() is LIGHT_TOKENS
        assert emitted == [LIGHT_TOKENS]

        manager.apply_to_widget(probe_widget)
        light_qss = probe_widget.styleSheet()
        assert light_qss != first_qss
        assert LIGHT_TOKENS.canvas_base in light_qss
        assert LIGHT_TOKENS.scrollbar_handle in light_qss
        assert light_qss.count("/* OMNIFILE_THEME_START */") == 1
        assert "QLabel#CustomTag" in light_qss

        assert manager.set_theme("dark") is True
        assert manager.theme_name() == "dark"
        assert manager.tokens() is DARK_GLASS_TOKENS
        assert emitted == [LIGHT_TOKENS, DARK_GLASS_TOKENS]
        manager.apply_to_widget(probe_widget)
        assert probe_widget.styleSheet() == first_qss

        # Repeated application & dark/light/dark round-trip on QApplication (restore after)
        orig_app_qss = qapp.styleSheet()
        orig_app_palette = qapp.palette()
        orig_app_font = qapp.font()
        try:
            manager.apply_to_application(qapp)
            dark_app_qss = qapp.styleSheet()
            assert qapp.font().pixelSize() == DARK_GLASS_TOKENS.font_size_base
            manager.apply_to_application(qapp)
            assert qapp.styleSheet() == dark_app_qss
            assert qapp.styleSheet().count("/* OMNIFILE_THEME_START */") == 1

            manager.set_theme("light")
            manager.apply_to_application(qapp)
            light_app_qss = qapp.styleSheet()
            assert light_app_qss != dark_app_qss
            assert qapp.font().pixelSize() == LIGHT_TOKENS.font_size_base
            assert light_app_qss.count("/* OMNIFILE_THEME_START */") == 1

            manager.set_theme("dark")
            manager.apply_to_application(qapp)
            assert qapp.styleSheet() == dark_app_qss
            assert qapp.font().pixelSize() == DARK_GLASS_TOKENS.font_size_base
        finally:
            qapp.setStyleSheet(orig_app_qss)
            qapp.setPalette(orig_app_palette)
            qapp.setFont(orig_app_font)
            probe_widget.close()
    finally:
        qInstallMessageHandler(prev_handler)

    qss_parse_warnings = [w for w in qt_warnings if "parse stylesheet" in w.lower()]
    assert qss_parse_warnings == []


def test_win_backdrop_offscreen_platform_and_dwm_guards(qapp: QApplication) -> None:
    assert hex_to_colorref("#0f141e") == 0x001E140F
    assert hex_to_colorref("bad") is None

    widget = QWidget()

    # Offscreen test environment must cleanly no-op without setting WA_TranslucentBackground
    assert is_dwm_available() is False
    offscreen_res = apply_window_backdrop(widget)
    assert offscreen_res.applied is False
    assert offscreen_res.reason == "offscreen_platform"
    assert widget.testAttribute(Qt.WidgetAttribute.WA_TranslucentBackground) is False

    # Missing window / non-Windows / unsupported old Windows build
    assert apply_window_backdrop(None).applied is False
    assert (
        apply_window_backdrop(
            widget, platform_override="linux", qt_platform_override="xcb"
        ).reason
        == "non_windows"
    )
    assert (
        apply_window_backdrop(
            widget,
            platform_override="win32",
            qt_platform_override="windows",
            winver_override=(10, 0, 14393),
        ).reason
        == "unsupported_windows_version"
    )

    # Child widget must be rejected before touching winId()
    parent_widget = QWidget()
    child_widget = QWidget(parent_widget)
    assert child_widget.isWindow() is False

    winid_calls = 0

    def _spy_winid() -> int:
        nonlocal winid_calls
        winid_calls += 1
        return 99999

    child_mock = SimpleNamespace(isWindow=lambda: False, winId=_spy_winid)
    child_res = apply_window_backdrop(
        child_mock,  # type: ignore[arg-type]
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26300),
        dwmapi_override=SimpleNamespace(DwmSetWindowAttribute=lambda *_a: 0),
    )
    assert child_res.applied is False
    assert child_res.reason == "not_top_level_window"
    assert winid_calls == 0

    real_child_res = apply_window_backdrop(
        child_widget,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26300),
        dwmapi_override=SimpleNamespace(DwmSetWindowAttribute=lambda *_a: 0),
    )
    assert real_child_res.applied is False
    assert real_child_res.reason == "not_top_level_window"

    # Invalid handle handling on simulated interactive Win11
    bad_handle_widget = SimpleNamespace(isWindow=lambda: True, winId=lambda: 0)
    assert (
        apply_window_backdrop(
            bad_handle_widget,  # type: ignore[arg-type]
            platform_override="win32",
            qt_platform_override="windows",
            winver_override=(10, 0, 26300),
            dwmapi_override=SimpleNamespace(DwmSetWindowAttribute=lambda *_a: 0),
        ).reason
        == "invalid_window_handle"
    )

    def _raising_winid() -> int:
        raise RuntimeError("C++ widget deleted")

    assert (
        apply_window_backdrop(
            SimpleNamespace(isWindow=lambda: True, winId=_raising_winid),  # type: ignore[arg-type]
            platform_override="win32",
            qt_platform_override="windows",
            winver_override=(10, 0, 26300),
            dwmapi_override=SimpleNamespace(DwmSetWindowAttribute=lambda *_a: 0),
        ).reason
        == "invalid_window_handle"
    )

    # Successful Win11 mocked DWM application
    dwm_calls: list[tuple[int, int]] = []

    class _FakeDwmapiSuccess:
        def DwmSetWindowAttribute(self, _hwnd, attr, ptr, _size) -> int:
            val = int.from_bytes(bytes(ptr._obj), byteorder="little", signed=True)
            dwm_calls.append((int(attr.value), val))
            return 0

    good_widget = SimpleNamespace(isWindow=lambda: True, winId=lambda: 12345)
    ok_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=True,
        round_corners=True,
        corner_preference=DWMWCP_ROUND,
        caption_hex=DARK_GLASS_TOKENS.titlebar_hex,
        border_hex=DARK_GLASS_TOKENS.window_border_hex,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26300),
        dwmapi_override=_FakeDwmapiSuccess(),
    )
    assert ok_res.applied is True
    assert ok_res.reason == "ok"
    assert (20, 1) in dwm_calls
    assert (33, DWMWCP_ROUND) in dwm_calls
    assert (35, hex_to_colorref(DARK_GLASS_TOKENS.titlebar_hex)) in dwm_calls
    assert (34, hex_to_colorref(DARK_GLASS_TOKENS.window_border_hex)) in dwm_calls

    # dark_mode=False and malformed caption/border hex strings skip invalid color attrs safely
    dwm_calls.clear()
    light_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=False,
        round_corners=True,
        caption_hex="#zzzzzz",
        border_hex="bad",
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26300),
        dwmapi_override=_FakeDwmapiSuccess(),
    )
    assert light_res.applied is True
    assert (20, 0) in dwm_calls
    assert (33, DWMWCP_ROUND) in dwm_calls
    assert all(attr not in (34, 35) for attr, _ in dwm_calls)

    # Windows 10 build 18362 supports dark mode fallback (attr 20 non-zero HRESULT -> attr 19) and skips Win11 attrs
    win10_calls: list[tuple[int, int]] = []

    class _FakeDwmapiWin10Fallback:
        def DwmSetWindowAttribute(self, _hwnd, attr, ptr, _size) -> int:
            attr_id = int(attr.value)
            val = int.from_bytes(bytes(ptr._obj), byteorder="little", signed=True)
            win10_calls.append((attr_id, val))
            if attr_id == 20:
                return -2147024809  # E_INVALIDARG (non-zero HRESULT)
            return 0

    win10_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=True,
        round_corners=True,
        caption_hex=DARK_GLASS_TOKENS.titlebar_hex,
        border_hex=DARK_GLASS_TOKENS.window_border_hex,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 18362),
        dwmapi_override=_FakeDwmapiWin10Fallback(),
    )
    assert win10_res.applied is True
    assert (20, 1) in win10_calls
    assert (19, 1) in win10_calls
    assert all(attr not in (33, 34, 35) for attr, _ in win10_calls)

    # Non-zero HRESULT on every attribute returns dwm_call_failed cleanly
    class _FakeDwmapiNonZeroHr:
        def DwmSetWindowAttribute(self, *_args) -> int:
            return 1

    hr_fail_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        round_corners=False,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26300),
        dwmapi_override=_FakeDwmapiNonZeroHr(),
    )
    assert hr_fail_res.applied is False
    assert hr_fail_res.reason == "dwm_call_failed"

    # Failing DWM calls never raise
    class _FakeDwmapiFail:
        def DwmSetWindowAttribute(self, *_args) -> int:
            raise OSError("DWM unavailable")

    fail_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26300),
        dwmapi_override=_FakeDwmapiFail(),
    )
    assert fail_res.applied is False
    assert fail_res.reason == "dwm_call_failed"
    parent_widget.close()
    widget.close()


def test_vector_icons_rendering_high_dpi_unknown_fallback_and_caching(
    qapp: QApplication,
) -> None:
    clear_icon_cache()
    assert icon_cache_size() == 0

    names = known_icon_names()
    assert {
        "back",
        "forward",
        "up",
        "refresh",
        "storage",
        "recent",
        "search",
        "sun",
        "moon",
    }.issubset(names)

    for icon_name in names:
        icon = get_icon(icon_name, color="#f1f5f9", size=18, dpr=1.0)
        assert not icon.isNull()
        pm = icon.pixmap(QSize(18, 18))
        assert not pm.isNull()
        assert pm.width() == 18
        assert pm.height() == 18

    count_after_known = icon_cache_size()
    assert count_after_known == len(names)

    # Exact cache hit reuses cached entry without growing cache
    again = get_icon("storage", color="#F1F5F9", size=18, dpr=1.0)
    assert icon_cache_size() == count_after_known
    assert again.cacheKey() == get_icon("storage", color="#f1f5f9", size=18, dpr=1.0).cacheKey()

    # Different color, size, or DPR must generate distinct cache keys and pixmap resolution
    k1 = make_icon_cache_key("storage", color="#f1f5f9", size=18, dpr=1.0)
    k2 = make_icon_cache_key("storage", color="#3b82f6", size=18, dpr=1.0)
    k3 = make_icon_cache_key("storage", color="#f1f5f9", size=24, dpr=1.0)
    k4 = make_icon_cache_key("storage", color="#f1f5f9", size=18, dpr=2.0)
    assert len({k1, k2, k3, k4}) == 4

    hi_dpi_icon = get_icon("storage", color="#f1f5f9", size=18, dpr=2.0)
    hi_pm = hi_dpi_icon.pixmap(QSize(18, 18), 2.0)
    assert hi_pm.devicePixelRatio() == pytest.approx(2.0)
    assert hi_pm.width() == 36
    assert hi_pm.height() == 36

    # Fractional DPR (1.25 and 1.5) preserves exact pixel dimensions and DPR
    dpr_125_key = make_icon_cache_key("storage", color="#f1f5f9", size=20, dpr=1.25)
    dpr_150_key = make_icon_cache_key("storage", color="#f1f5f9", size=20, dpr=1.5)
    assert dpr_125_key != dpr_150_key
    assert dpr_125_key[3] == 1250
    assert dpr_150_key[3] == 1500

    icon_125 = get_icon("storage", color="#f1f5f9", size=20, dpr=1.25)
    pm_125 = icon_125.pixmap(QSize(20, 20), 1.25)
    assert pm_125.devicePixelRatio() == pytest.approx(1.25)
    assert pm_125.width() == 25
    assert pm_125.height() == 25

    icon_150 = get_icon("storage", color="#f1f5f9", size=20, dpr=1.5)
    pm_150 = icon_150.pixmap(QSize(20, 20), 1.5)
    assert pm_150.devicePixelRatio() == pytest.approx(1.5)
    assert pm_150.width() == 30
    assert pm_150.height() == 30

    # CSS rgba(...) translucent & opaque colors are preserved in icon cache keys
    rgba_half_key = make_icon_cache_key("storage", color="rgba(59, 130, 246, 0.5)", size=18, dpr=1.0)
    rgba_full_key = make_icon_cache_key("storage", color="rgba(59, 130, 246, 1)", size=18, dpr=1.0)
    assert rgba_half_key[1] == "#803b82f6"
    assert rgba_full_key[1] == "#ff3b82f6"
    assert rgba_half_key != rgba_full_key
    rgba_icon = get_icon("storage", color="rgba(59, 130, 246, 0.5)", size=18, dpr=1.0)
    assert not rgba_icon.isNull()

    # Unknown icon safely reuses one canonical __fallback__ cache entry (bounded cache)
    size_before_unknown = icon_cache_size()
    unknown_a = get_icon("does_not_exist_xyz", color="#cbd5e1", size=20, dpr=1.0)
    assert not unknown_a.isNull()
    unknown_pm = unknown_a.pixmap(QSize(20, 20))
    assert not unknown_pm.isNull()
    assert unknown_pm.width() == 20
    assert unknown_pm.height() == 20
    assert icon_cache_size() == size_before_unknown + 1

    unknown_b = get_icon("totally_different_unknown_name", color="#cbd5e1", size=20, dpr=1.0)
    assert icon_cache_size() == size_before_unknown + 1
    assert unknown_b.cacheKey() == unknown_a.cacheKey()
    assert make_icon_cache_key("a_unknown", color="#cbd5e1", size=20, dpr=1.0) == make_icon_cache_key(
        "b_unknown", color="#cbd5e1", size=20, dpr=1.0
    )

    # Fallback cache still differentiates by color, size, and DPR
    unknown_tinted = get_icon("another_unknown", color="#3b82f6", size=20, dpr=1.0)
    assert unknown_tinted.cacheKey() != unknown_a.cacheKey()
    assert icon_cache_size() == size_before_unknown + 2


def test_win_backdrop_win11_22h2_mica_text_color_and_fallbacks() -> None:
    calls: list[tuple[int, int]] = []

    class _FakeDwmapi22H2:
        def DwmSetWindowAttribute(self, _hwnd, attr, ptr, _size) -> int:
            attr_id = int(attr.value)
            val = int.from_bytes(bytes(ptr._obj), byteorder="little", signed=True)
            calls.append((attr_id, val))
            return 0

    good_widget = SimpleNamespace(isWindow=lambda: True, winId=lambda: 77777)

    # Win11 22H2+ (build 22621+) enables dark mode, rounded corners, colors, text color, and Mica (38)
    mica_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=True,
        round_corners=True,
        corner_preference=DWMWCP_ROUND,
        backdrop_type=DWMSBT_MAINWINDOW,
        caption_hex=DARK_GLASS_TOKENS.titlebar_hex,
        border_hex=DARK_GLASS_TOKENS.window_border_hex,
        text_hex=DARK_GLASS_TOKENS.text_primary,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 22621),
        dwmapi_override=_FakeDwmapi22H2(),
    )
    assert mica_res.applied is True
    assert mica_res.reason == "ok"
    assert mica_res.hwnd == 77777
    assert (DWMWA_USE_IMMERSIVE_DARK_MODE, 1) in calls
    assert (DWMWA_WINDOW_CORNER_PREFERENCE, DWMWCP_ROUND) in calls
    assert (DWMWA_CAPTION_COLOR, hex_to_colorref(DARK_GLASS_TOKENS.titlebar_hex)) in calls
    assert (DWMWA_BORDER_COLOR, hex_to_colorref(DARK_GLASS_TOKENS.window_border_hex)) in calls
    assert (DWMWA_TEXT_COLOR, hex_to_colorref(DARK_GLASS_TOKENS.text_primary)) in calls
    assert (DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_MAINWINDOW) in calls
    assert DWMWA_SYSTEMBACKDROP_TYPE in mica_res.applied_attributes
    assert mica_res.failed_attributes == ()

    # Win11 21H2 (22000 <= build < 22621) skips DWMWA_SYSTEMBACKDROP_TYPE cleanly
    calls.clear()
    win11_21h2_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=False,
        round_corners=True,
        backdrop_type=DWMSBT_MAINWINDOW,
        caption_hex=LIGHT_TOKENS.titlebar_hex,
        border_hex=LIGHT_TOKENS.window_border_hex,
        text_hex=LIGHT_TOKENS.text_primary,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 22000),
        dwmapi_override=_FakeDwmapi22H2(),
    )
    assert win11_21h2_res.applied is True
    assert (DWMWA_USE_IMMERSIVE_DARK_MODE, 0) in calls
    assert (DWMWA_TEXT_COLOR, hex_to_colorref(LIGHT_TOKENS.text_primary)) in calls
    assert all(attr != DWMWA_SYSTEMBACKDROP_TYPE for attr, _ in calls)

    # Rejection of DWMWA_SYSTEMBACKDROP_TYPE degrades gracefully while keeping titlebar/corners applied
    backdrop_rejected_calls: list[tuple[int, int]] = []

    class _FakeDwmapiBackdropUnsupported:
        def DwmSetWindowAttribute(self, _hwnd, attr, ptr, _size) -> int:
            attr_id = int(attr.value)
            val = int.from_bytes(bytes(ptr._obj), byteorder="little", signed=True)
            backdrop_rejected_calls.append((attr_id, val))
            if attr_id == DWMWA_SYSTEMBACKDROP_TYPE:
                return -2147024809
            return 0

    fallback_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=True,
        backdrop_type=DWMSBT_TRANSIENTWINDOW,
        caption_hex=DARK_GLASS_TOKENS.titlebar_hex,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26100),
        dwmapi_override=_FakeDwmapiBackdropUnsupported(),
    )
    assert fallback_res.applied is True
    assert fallback_res.reason == "ok"
    assert DWMWA_USE_IMMERSIVE_DARK_MODE in fallback_res.applied_attributes
    assert DWMWA_SYSTEMBACKDROP_TYPE in fallback_res.failed_attributes

    # Invalid corner/backdrop enums are ignored without calling DWM with unsupported values
    calls.clear()
    invalid_enum_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        dark_mode=True,
        round_corners=True,
        corner_preference=999,
        backdrop_type=999,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26100),
        dwmapi_override=_FakeDwmapi22H2(),
    )
    assert invalid_enum_res.applied is True
    assert (DWMWA_USE_IMMERSIVE_DARK_MODE, 1) in calls
    assert all(
        attr not in (DWMWA_WINDOW_CORNER_PREFERENCE, DWMWA_SYSTEMBACKDROP_TYPE)
        for attr, _ in calls
    )

    # DWMSBT_NONE is accepted explicitly when caller disables backdrop on 22H2+
    calls.clear()
    none_backdrop_res = apply_window_backdrop(
        good_widget,  # type: ignore[arg-type]
        backdrop_type=DWMSBT_NONE,
        platform_override="win32",
        qt_platform_override="windows",
        winver_override=(10, 0, 26100),
        dwmapi_override=_FakeDwmapi22H2(),
    )
    assert none_backdrop_res.applied is True
    assert (DWMWA_SYSTEMBACKDROP_TYPE, DWMSBT_NONE) in calls
