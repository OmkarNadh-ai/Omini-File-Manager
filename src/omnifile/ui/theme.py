"""Centralized Dark Liquid Glass and Light theme tokens, palettes, and QSS generation."""

from __future__ import annotations

import re
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QColor, QFont, QPalette
from PySide6.QtWidgets import QApplication, QWidget

_THEME_MARKER_START = "/* OMNIFILE_THEME_START */"
_THEME_MARKER_END = "/* OMNIFILE_THEME_END */"
_THEME_BLOCK_RE = re.compile(
    r"/\* OMNIFILE_THEME_START \*/.*?/\* OMNIFILE_THEME_END \*/",
    re.DOTALL,
)
_RGBA_RE = re.compile(
    r"^rgba\(\s*([+-]?\d+)\s*,\s*([+-]?\d+)\s*,\s*([+-]?\d+)\s*,\s*([+-]?(?:\d+(?:\.\d*)?|\.\d+))\s*\)$",
    re.IGNORECASE,
)

SUPPORTED_THEMES: tuple[str, ...] = ("dark", "light")


def parse_color(value: str) -> QColor:
    """Parse hex (`#RRGGBB`/`#AARRGGBB`) or CSS `rgba(r, g, b, a)` strings into a `QColor`."""
    if not isinstance(value, str):
        return QColor()
    cleaned = value.strip()
    if not cleaned:
        return QColor()
    match = _RGBA_RE.match(cleaned)
    if match is not None:
        r = int(match.group(1))
        g = int(match.group(2))
        b = int(match.group(3))
        if not (0 <= r <= 255 and 0 <= g <= 255 and 0 <= b <= 255):
            return QColor()

        alpha_raw = match.group(4)
        if "." in alpha_raw:
            alpha_float = float(alpha_raw)
            if not (0.0 <= alpha_float <= 1.0):
                return QColor()
            a = round(alpha_float * 255)
        else:
            num = int(alpha_raw)
            if not (0 <= num <= 255):
                return QColor()
            # In CSS `rgba(r, g, b, 1)` means 100% opaque, while 2..255 supports Qt QSS byte alpha.
            a = 255 if num == 1 else num
        return QColor(r, g, b, a)
    if cleaned.lower().startswith("rgba("):
        return QColor()
    return QColor(cleaned)


@dataclass(frozen=True, slots=True)
class ThemeTokens:
    """Immutable design tokens governing OmniFile Manager surfaces, text, borders, and charts."""

    name: str
    is_dark: bool

    # Ambient canvas & DWM frame colors (`ambient_glow_*` consumed by glass canvas paintEvent;
    # `titlebar_hex` and `window_border_hex` consumed by `win_backdrop.apply_window_backdrop()`).
    canvas_base: str
    canvas_elevated: str
    ambient_glow_top: str
    ambient_glow_bottom: str
    titlebar_hex: str
    window_border_hex: str

    # Translucent / glass surface tiers (Qt QSS compatible RGBA / Hex)
    surface_shell: str
    surface_card: str
    surface_card_alt: str
    surface_well: str
    surface_header: str
    surface_hover: str
    surface_pressed: str
    surface_selected: str
    surface_overlay: str

    # Hairline borders & specular highlights (`highlight_top` consumed by glass card top-edge paintEvent).
    border_subtle: str
    border_strong: str
    border_focus: str
    border_selected: str
    highlight_top: str

    # Typography foreground colors
    text_primary: str
    text_secondary: str
    text_muted: str
    text_disabled: str
    text_selected: str
    text_on_accent: str

    # Interactive accent & semantic states (`success*` reserved for Stage 8 status/health badges).
    accent: str
    accent_hover: str
    accent_pressed: str
    accent_border: str
    success: str
    success_bg: str
    success_border: str
    warning: str
    warning_bg: str
    warning_border: str
    warning_text: str
    error: str
    error_bg: str
    error_border: str
    error_text: str

    # Typography & geometry metrics (`spacing_*` consumed by widget/card layout margins in Steps 2-4).
    font_family: str
    font_size_base: int
    font_size_sm: int
    font_size_xs: int
    font_size_section: int
    font_size_title: int
    font_size_metric: int
    radius_panel: int
    radius_control: int
    radius_pill: int
    spacing_xs: int
    spacing_sm: int
    spacing_md: int
    spacing_lg: int

    # Chart-specific tokens (consumed by `storage_charts.py` & `StorageAnalysisView` in Step 3+).
    chart_track: str
    chart_track_unavailable: str
    chart_border_unavailable: str
    chart_label: str
    chart_value: str
    chart_empty: str
    chart_bar_normal: str
    chart_bar_warning: str
    chart_bar_critical: str
    category_colors: tuple[tuple[str, str], ...]
    fallback_palette: tuple[str, ...]

    # Scrollbar tokens
    scrollbar_handle: str
    scrollbar_hover: str

    def category_color_map(self) -> dict[str, str]:
        """Return category-to-hex mapping for storage charts."""
        return dict(self.category_colors)


DARK_GLASS_TOKENS = ThemeTokens(
    name="dark",
    is_dark=True,
    canvas_base="#0b0e14",
    canvas_elevated="#121722",
    ambient_glow_top="rgba(59, 130, 246, 26)",
    ambient_glow_bottom="rgba(14, 165, 233, 18)",
    titlebar_hex="#0f141e",
    window_border_hex="#263145",
    surface_shell="rgba(21, 26, 37, 212)",
    surface_card="rgba(26, 33, 46, 224)",
    surface_card_alt="rgba(19, 24, 34, 216)",
    surface_well="rgba(12, 16, 24, 224)",
    surface_header="rgba(18, 23, 33, 235)",
    surface_hover="rgba(255, 255, 255, 18)",
    surface_pressed="rgba(59, 130, 246, 72)",
    surface_selected="rgba(59, 130, 246, 62)",
    surface_overlay="rgba(20, 25, 36, 242)",
    border_subtle="rgba(255, 255, 255, 22)",
    border_strong="rgba(255, 255, 255, 38)",
    border_focus="rgba(96, 165, 250, 150)",
    border_selected="rgba(96, 165, 250, 120)",
    highlight_top="rgba(255, 255, 255, 16)",
    text_primary="#f1f5f9",
    text_secondary="#cbd5e1",
    text_muted="#94a3b8",
    text_disabled="#64748b",
    text_selected="#eff6ff",
    text_on_accent="#ffffff",
    accent="#3b82f6",
    accent_hover="#60a5fa",
    accent_pressed="#2563eb",
    accent_border="#60a5fa",
    success="#10b981",
    success_bg="rgba(16, 185, 129, 36)",
    success_border="rgba(52, 211, 153, 96)",
    warning="#fbbf24",
    warning_bg="rgba(217, 119, 6, 42)",
    warning_border="rgba(251, 191, 36, 92)",
    warning_text="#fde68a",
    error="#f87171",
    error_bg="rgba(220, 38, 38, 42)",
    error_border="rgba(248, 113, 113, 98)",
    error_text="#fecaca",
    font_family="Segoe UI Variable, Segoe UI, sans-serif",
    font_size_base=13,
    font_size_sm=12,
    font_size_xs=11,
    font_size_section=14,
    font_size_title=18,
    font_size_metric=20,
    radius_panel=8,
    radius_control=6,
    radius_pill=5,
    spacing_xs=4,
    spacing_sm=8,
    spacing_md=12,
    spacing_lg=16,
    chart_track="#202838",
    chart_track_unavailable="#161c28",
    chart_border_unavailable="#334155",
    chart_label="#e2e8f0",
    chart_value="#94a3b8",
    chart_empty="#94a3b8",
    chart_bar_normal="#3b82f6",
    chart_bar_warning="#f59e0b",
    chart_bar_critical="#ef4444",
    category_colors=(
        ("Documents", "#60a5fa"),
        ("Images", "#22d3ee"),
        ("Videos", "#a78bfa"),
        ("Audio", "#f472b6"),
        ("Archives", "#fbbf24"),
        ("Code & Config", "#34d399"),
        ("Applications & System", "#94a3b8"),
        ("Databases", "#818cf8"),
        ("Other / Unknown", "#64748b"),
    ),
    fallback_palette=(
        "#60a5fa",
        "#22d3ee",
        "#a78bfa",
        "#34d399",
        "#fbbf24",
        "#f472b6",
        "#818cf8",
        "#94a3b8",
    ),
    scrollbar_handle="rgba(148, 163, 184, 72)",
    scrollbar_hover="rgba(148, 163, 184, 120)",
)

LIGHT_TOKENS = ThemeTokens(
    name="light",
    is_dark=False,
    canvas_base="#f8fafc",
    canvas_elevated="#ffffff",
    ambient_glow_top="rgba(37, 99, 235, 10)",
    ambient_glow_bottom="rgba(14, 165, 233, 8)",
    titlebar_hex="#ffffff",
    window_border_hex="#cbd5e1",
    surface_shell="#f8fafc",
    surface_card="#ffffff",
    surface_card_alt="#f8fafc",
    surface_well="#ffffff",
    surface_header="#ffffff",
    surface_hover="#e2e8f0",
    surface_pressed="#dbeafe",
    surface_selected="#dbeafe",
    surface_overlay="#ffffff",
    border_subtle="#e2e8f0",
    border_strong="#cbd5e1",
    border_focus="#3b82f6",
    border_selected="#93c5fd",
    highlight_top="#ffffff",
    text_primary="#0f172a",
    text_secondary="#334155",
    text_muted="#64748b",
    text_disabled="#94a3b8",
    text_selected="#1e3a8a",
    text_on_accent="#ffffff",
    accent="#2563eb",
    accent_hover="#1d4ed8",
    accent_pressed="#1e40af",
    accent_border="#1d4ed8",
    success="#059669",
    success_bg="#ecfdf5",
    success_border="#6ee7b7",
    warning="#d97706",
    warning_bg="#fef3c7",
    warning_border="#fcd34d",
    warning_text="#92400e",
    error="#dc2626",
    error_bg="#fef2f2",
    error_border="#fecaca",
    error_text="#991b1b",
    font_family="Segoe UI Variable, Segoe UI, sans-serif",
    font_size_base=13,
    font_size_sm=12,
    font_size_xs=11,
    font_size_section=14,
    font_size_title=18,
    font_size_metric=20,
    radius_panel=8,
    radius_control=6,
    radius_pill=5,
    spacing_xs=4,
    spacing_sm=8,
    spacing_md=12,
    spacing_lg=16,
    chart_track="#e2e8f0",
    chart_track_unavailable="#f1f5f9",
    chart_border_unavailable="#cbd5e1",
    chart_label="#1e293b",
    chart_value="#475569",
    chart_empty="#64748b",
    chart_bar_normal="#2563eb",
    chart_bar_warning="#d97706",
    chart_bar_critical="#dc2626",
    category_colors=(
        ("Documents", "#2563eb"),
        ("Images", "#0891b2"),
        ("Videos", "#7c3aed"),
        ("Audio", "#db2777"),
        ("Archives", "#d97706"),
        ("Code & Config", "#059669"),
        ("Applications & System", "#475569"),
        ("Databases", "#4f46e5"),
        ("Other / Unknown", "#94a3b8"),
    ),
    fallback_palette=(
        "#2563eb",
        "#0891b2",
        "#7c3aed",
        "#059669",
        "#d97706",
        "#db2777",
        "#4f46e5",
        "#64748b",
    ),
    scrollbar_handle="#cbd5e1",
    scrollbar_hover="#94a3b8",
)

_THEME_REGISTRY: dict[str, ThemeTokens] = {
    "dark": DARK_GLASS_TOKENS,
    "light": LIGHT_TOKENS,
}


def normalize_theme_name(name: str | None, *, default: str = "dark") -> str:
    """Normalize a theme name to a supported preset key."""
    if isinstance(name, str):
        cleaned = name.strip().lower()
        if cleaned in _THEME_REGISTRY:
            return cleaned
    return default if default in _THEME_REGISTRY else "dark"


def get_theme_tokens(name: str | None = "dark") -> ThemeTokens:
    """Return the immutable `ThemeTokens` matching `name`."""
    return _THEME_REGISTRY[normalize_theme_name(name)]


def get_active_theme_manager(app: QApplication | None = None) -> ThemeManager | None:
    """Return the active `ThemeManager` attached to `QApplication`, if present."""
    target_app = app if app is not None else QApplication.instance()
    if target_app is None:
        return None
    manager = getattr(target_app, "_theme_manager", None)
    return manager if isinstance(manager, ThemeManager) else None


def get_active_tokens(app: QApplication | None = None) -> ThemeTokens:
    """Return active `ThemeTokens` from `QApplication`, defaulting to Dark Liquid Glass."""
    manager = get_active_theme_manager(app)
    if manager is not None:
        return manager.tokens()
    return DARK_GLASS_TOKENS


def _composite_over_backdrop(value: str, backdrop: QColor) -> QColor:
    """Resolve translucent token colors over an opaque backdrop for solid QPalette roles."""
    fg = parse_color(value)
    if not fg.isValid() or not backdrop.isValid():
        return fg
    if fg.alpha() >= 255:
        return fg
    a = fg.alphaF()
    return QColor.fromRgbF(
        fg.redF() * a + backdrop.redF() * (1.0 - a),
        fg.greenF() * a + backdrop.greenF() * (1.0 - a),
        fg.blueF() * a + backdrop.blueF() * (1.0 - a),
    )


def build_palette(tokens: ThemeTokens) -> QPalette:
    """Build a `QPalette` synchronized with `tokens` for native Qt controls and dialogs."""
    palette = QPalette()
    window = parse_color(tokens.canvas_base)
    base = parse_color(tokens.canvas_elevated)
    alternate_base = _composite_over_backdrop(tokens.surface_card_alt, window)
    tooltip_base = _composite_over_backdrop(tokens.surface_overlay, window)
    button = _composite_over_backdrop(tokens.surface_card, window)
    text = parse_color(tokens.text_primary)
    muted = parse_color(tokens.text_muted)
    disabled = parse_color(tokens.text_disabled)
    highlight = parse_color(tokens.accent)
    highlighted_text = parse_color(tokens.text_on_accent)
    link = parse_color(tokens.accent_hover)
    link_visited = parse_color(tokens.accent_pressed)
    midlight = _composite_over_backdrop(tokens.border_subtle, window)
    mid = _composite_over_backdrop(tokens.border_strong, window)
    dark = _composite_over_backdrop(tokens.surface_well, window).darker(120)
    shadow = window.darker(150)

    palette.setColor(QPalette.ColorRole.Window, window)
    palette.setColor(QPalette.ColorRole.WindowText, text)
    palette.setColor(QPalette.ColorRole.Base, base)
    palette.setColor(QPalette.ColorRole.AlternateBase, alternate_base)
    palette.setColor(QPalette.ColorRole.ToolTipBase, tooltip_base)
    palette.setColor(QPalette.ColorRole.ToolTipText, text)
    palette.setColor(QPalette.ColorRole.Text, text)
    palette.setColor(QPalette.ColorRole.PlaceholderText, muted)
    palette.setColor(QPalette.ColorRole.Button, button)
    palette.setColor(QPalette.ColorRole.ButtonText, text)
    palette.setColor(QPalette.ColorRole.BrightText, highlighted_text)
    palette.setColor(QPalette.ColorRole.Link, link)
    palette.setColor(QPalette.ColorRole.LinkVisited, link_visited)
    palette.setColor(QPalette.ColorRole.Highlight, highlight)
    palette.setColor(QPalette.ColorRole.HighlightedText, highlighted_text)
    palette.setColor(QPalette.ColorRole.Midlight, midlight)
    palette.setColor(QPalette.ColorRole.Mid, mid)
    palette.setColor(QPalette.ColorRole.Dark, dark)
    palette.setColor(QPalette.ColorRole.Shadow, shadow)

    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.WindowText, disabled)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.Text, disabled)
    palette.setColor(QPalette.ColorGroup.Disabled, QPalette.ColorRole.ButtonText, disabled)
    return palette


def build_base_font(tokens: ThemeTokens) -> QFont:
    """Build the base `QFont` from `tokens` for `QApplication.setFont()` without QSS wildcard rules."""
    families = [
        part.strip().strip('"').strip("'")
        for part in tokens.font_family.split(",")
        if part.strip()
    ]
    font = QFont()
    if families:
        if hasattr(font, "setFamilies"):
            font.setFamilies(families)
        else:
            font.setFamily(families[0])
    font.setPixelSize(max(1, int(tokens.font_size_base)))
    return font


def build_stylesheet(tokens: ThemeTokens) -> str:
    """Render the centralized Qt stylesheet matching `tokens` without duplicate overrides."""
    t = tokens
    sidebar_bg = (
        f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t.surface_shell}, stop:1 {t.surface_card_alt})"
        if t.is_dark
        else t.surface_shell
    )
    toolbar_bg = (
        f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t.surface_header}, stop:1 {t.surface_shell})"
        if t.is_dark
        else t.surface_header
    )
    card_bg = (
        f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t.surface_card}, stop:1 {t.surface_card_alt})"
        if t.is_dark
        else t.surface_card
    )

    main_bg = (
        f"qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {t.canvas_base}, stop:1 {t.canvas_elevated})"
        if t.is_dark
        else t.canvas_base
    )

    raw = f"""
QMainWindow {{
    background-color: {main_bg};
    color: {t.text_primary};
}}
QDialog, QMessageBox {{
    background-color: {t.canvas_elevated};
    color: {t.text_primary};
}}
QDialog QLabel, QMessageBox QLabel {{
    color: {t.text_primary};
}}
QLineEdit {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
    padding: 5px 8px;
    color: {t.text_primary};
    selection-background-color: {t.accent};
    selection-color: {t.text_on_accent};
}}
QLineEdit:focus {{
    border-color: {t.border_focus};
}}
QDialogButtonBox QPushButton, QMessageBox QPushButton {{
    background-color: {t.surface_card};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
    padding: 5px 14px;
    color: {t.text_primary};
}}
QDialogButtonBox QPushButton:hover:enabled, QMessageBox QPushButton:hover:enabled {{
    background-color: {t.surface_hover};
}}
QDialogButtonBox QPushButton:pressed:enabled, QMessageBox QPushButton:pressed:enabled {{
    background-color: {t.surface_pressed};
    border-color: {t.border_selected};
}}
QDialogButtonBox QPushButton:disabled, QMessageBox QPushButton:disabled {{
    color: {t.text_disabled};
    border-color: {t.border_subtle};
}}
QLabel#DialogValidationError {{
    color: {t.error};
}}
QToolTip {{
    background-color: {t.surface_overlay};
    color: {t.text_primary};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_pill}px;
    padding: 4px 8px;
}}
QMenu {{
    background-color: {t.surface_overlay};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_panel}px;
    padding: 5px;
    color: {t.text_primary};
}}
QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: {t.radius_pill}px;
}}
QMenu::item:selected {{
    background-color: {t.surface_selected};
    color: {t.text_selected};
}}
QMenu::item:disabled {{
    color: {t.text_disabled};
}}
QMenu::separator {{
    height: 1px;
    background-color: {t.border_subtle};
    margin: 4px 8px;
}}
QSplitter#MainSplitter::handle {{
    background-color: {t.border_subtle};
    width: 1px;
}}
QSplitter#MainSplitter::handle:hover {{
    background-color: {t.border_strong};
}}
QWidget#MainCenterPane, QWidget#MainBrowserPage,
QWidget#MainContentStack, QWidget#FileViewStack, QWidget#DetailsPanelStack {{
    background-color: transparent;
}}
QScrollArea {{
    background-color: transparent;
    border: none;
}}
QScrollArea#DetailsScrollArea > QWidget > QWidget,
QWidget#DetailsContentWidget,
QWidget#DetailsPlaceholderPage {{
    background-color: transparent;
}}
QToolBar#NavigationToolBar, QToolBar#CommandToolBar {{
    background-color: {toolbar_bg};
    border: none;
    border-bottom: 1px solid {t.border_subtle};
    padding: 5px 8px;
    spacing: 4px;
}}
QToolBar#NavigationToolBar::separator, QToolBar#CommandToolBar::separator {{
    background-color: {t.border_subtle};
    width: 1px;
    margin: 5px 6px;
}}
QToolBar#CommandToolBar {{
    background-color: {t.surface_shell};
    padding: 4px 8px;
}}
QToolBar#NavigationToolBar QToolButton,
QToolBar#CommandToolBar QToolButton {{
    background-color: transparent;
    border: 1px solid transparent;
    border-radius: {t.radius_control}px;
    padding: 4px 7px;
    color: {t.text_primary};
}}
QToolBar#NavigationToolBar QToolButton:hover:enabled,
QToolBar#CommandToolBar QToolButton:hover:enabled {{
    background-color: {t.surface_hover};
    border-color: {t.border_subtle};
}}
QToolBar#NavigationToolBar QToolButton:pressed:enabled,
QToolBar#NavigationToolBar QToolButton:checked,
QToolBar#CommandToolBar QToolButton:pressed:enabled {{
    background-color: {t.surface_selected};
    border-color: {t.border_selected};
    color: {t.text_selected};
}}
QToolBar#NavigationToolBar QToolButton:disabled,
QToolBar#CommandToolBar QToolButton:disabled {{
    color: {t.text_disabled};
}}
QWidget#BreadcrumbBar {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
}}
QScrollArea#BreadcrumbScroll {{
    background-color: transparent;
}}
QPushButton#BreadcrumbButton, QPushButton#BreadcrumbCurrentButton {{
    border: none;
    border-radius: 4px;
    padding: 4px 7px;
    color: {t.text_secondary};
    background-color: transparent;
}}
QPushButton#BreadcrumbCurrentButton {{
    font-weight: 600;
    color: {t.text_primary};
}}
QPushButton#BreadcrumbButton:hover, QPushButton#BreadcrumbCurrentButton:hover {{
    background-color: {t.surface_hover};
}}
QPushButton#BreadcrumbButton:pressed, QPushButton#BreadcrumbCurrentButton:pressed {{
    background-color: {t.surface_pressed};
}}
QLabel#BreadcrumbSeparator {{
    color: {t.text_disabled};
    padding: 0 2px;
}}
QPushButton#EditPathButton {{
    border: none;
    border-left: 1px solid {t.border_subtle};
    border-top-right-radius: {t.radius_control}px;
    border-bottom-right-radius: {t.radius_control}px;
    background-color: transparent;
}}
QPushButton#EditPathButton:hover {{
    background-color: {t.surface_hover};
}}
QPushButton#EditPathButton:pressed {{
    background-color: {t.surface_pressed};
}}
QLineEdit#AddressLineEdit {{
    border: none;
    padding: 4px 8px;
    background-color: {t.surface_well};
    color: {t.text_primary};
}}
QFrame#SearchBarFrame {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
}}
QLineEdit#SearchLineEdit {{
    border: none;
    background-color: transparent;
    padding: 4px 6px;
    color: {t.text_primary};
}}
QPushButton#ClearSearchButton {{
    border: none;
    border-left: 1px solid {t.border_subtle};
    border-top-right-radius: {t.radius_control}px;
    border-bottom-right-radius: {t.radius_control}px;
    padding: 4px 8px;
    color: {t.text_muted};
    background-color: transparent;
}}
QPushButton#ClearSearchButton:hover:enabled {{
    background-color: {t.surface_hover};
    color: {t.text_primary};
}}
QPushButton#ClearSearchButton:pressed:enabled {{
    background-color: {t.surface_pressed};
    color: {t.text_selected};
}}
QPushButton#ClearSearchButton:disabled {{
    color: {t.text_disabled};
}}
QWidget#SidebarWidget {{
    background-color: {sidebar_bg};
    border-right: 1px solid {t.border_subtle};
}}
QTreeWidget#SidebarTree {{
    background-color: transparent;
    border: none;
    padding: 6px 6px;
    outline: none;
    color: {t.text_primary};
}}
QTreeWidget#SidebarTree::item {{
    padding: 5px 8px;
    border-radius: {t.radius_pill}px;
    color: {t.text_secondary};
}}
QTreeWidget#SidebarTree::item:hover {{
    background-color: {t.surface_hover};
    color: {t.text_primary};
}}
QTreeWidget#SidebarTree::item:selected {{
    background-color: {t.surface_selected};
    color: {t.text_selected};
}}
QPushButton#SidebarRecentButton, QPushButton#SidebarStorageButton {{
    text-align: left;
    background-color: {t.surface_card};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_control}px;
    padding: 7px 10px;
    margin: 2px 6px;
    font-weight: 600;
    color: {t.text_secondary};
}}
QPushButton#SidebarRecentButton:hover, QPushButton#SidebarStorageButton:hover {{
    background-color: {t.surface_hover};
    border-color: {t.border_strong};
    color: {t.text_primary};
}}
QPushButton#SidebarRecentButton:pressed, QPushButton#SidebarStorageButton:pressed {{
    background-color: {t.surface_pressed};
    border-color: {t.border_selected};
    color: {t.text_selected};
}}
QPushButton#SidebarRecentButton:checked, QPushButton#SidebarStorageButton:checked {{
    background-color: {t.surface_selected};
    border-color: {t.border_selected};
    color: {t.text_selected};
}}
QTableView#FileListView, QListView#FileGridView {{
    background-color: {t.surface_well};
    alternate-background-color: {t.surface_card_alt};
    border: none;
    selection-background-color: {t.surface_selected};
    selection-color: {t.text_selected};
    color: {t.text_primary};
    outline: none;
}}
QTableView#FileListView::item {{
    padding: 4px 8px;
}}
QTableView#FileListView::item:selected {{
    background-color: {t.surface_selected};
    color: {t.text_selected};
}}
QListView#FileGridView::item {{
    padding: 6px;
    border-radius: {t.radius_control}px;
    border: 1px solid transparent;
}}
QListView#FileGridView::item:selected {{
    background-color: {t.surface_selected};
    border: 1px solid {t.border_selected};
    color: {t.text_selected};
}}
QTableView#FileListView::item:hover, QListView#FileGridView::item:hover {{
    background-color: {t.surface_hover};
}}
QHeaderView::section, QTableCornerButton::section {{
    background-color: {t.surface_header};
    color: {t.text_muted};
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid {t.border_subtle};
    border-right: 1px solid {t.border_subtle};
}}
QWidget#EmptyStateWidget {{
    background-color: {t.surface_well};
}}
QLabel#EmptyStateTitle {{
    font-size: 15px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#EmptyStateSubtitle {{
    color: {t.text_muted};
}}
QPushButton#EmptyStateClearButton {{
    background-color: {t.surface_card};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
    padding: 5px 12px;
    color: {t.text_primary};
}}
QPushButton#EmptyStateClearButton:hover {{
    background-color: {t.surface_hover};
}}
QPushButton#EmptyStateClearButton:pressed {{
    background-color: {t.surface_pressed};
    border-color: {t.border_selected};
}}
QPushButton#EmptyStateClearButton:disabled {{
    color: {t.text_disabled};
    background-color: {t.surface_card_alt};
    border-color: {t.border_subtle};
}}
QWidget#DetailsPanel {{
    background-color: {t.surface_shell};
    border-left: 1px solid {t.border_subtle};
}}
QLabel#DetailsPanelHeader {{
    background-color: {t.surface_header};
    border-bottom: 1px solid {t.border_subtle};
    padding: 8px 14px;
    font-weight: 600;
    color: {t.text_secondary};
}}
QScrollArea#DetailsScrollArea {{
    background-color: transparent;
}}
QLabel#DetailsPlaceholderTitle {{
    font-size: 14px;
    font-weight: 600;
    color: {t.text_secondary};
}}
QLabel#DetailsPlaceholderHint {{
    color: {t.text_muted};
}}
QLabel#DetailsItemName {{
    font-size: 14px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#DetailsFieldKey {{
    color: {t.text_muted};
    font-weight: 600;
}}
QLabel#DetailsFieldValue {{
    color: {t.text_secondary};
}}
QLabel#DetailsWarningLabel {{
    background-color: {t.warning_bg};
    border: 1px solid {t.warning_border};
    border-radius: {t.radius_control}px;
    padding: 6px 8px;
    color: {t.warning_text};
}}
QFrame#DetailsDivider {{
    background-color: {t.border_subtle};
    color: {t.border_subtle};
    border: none;
    max-height: 1px;
}}
QLabel#DetailsSectionHeader {{
    color: {t.text_muted};
    font-size: {t.font_size_sm}px;
    font-weight: 600;
}}
QLabel#PreviewImageLabel, QLabel#PreviewPdfLabel {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_control}px;
    padding: 4px;
}}
QPlainTextEdit#PreviewTextEdit {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_control}px;
    color: {t.text_primary};
    padding: 6px;
}}
QLabel#PreviewNoticeLabel {{
    background-color: {t.warning_bg};
    border: 1px solid {t.warning_border};
    border-radius: 4px;
    padding: 4px 6px;
    color: {t.warning_text};
    font-size: {t.font_size_xs}px;
}}
QLabel#PreviewMetaLabel, QLabel#PreviewStatusLabel, QLabel#PreviewUnsupportedLabel, QLabel#PreviewPdfPageLabel {{
    color: {t.text_muted};
}}
QLabel#PreviewErrorLabel {{
    background-color: {t.error_bg};
    border: 1px solid {t.error_border};
    border-radius: {t.radius_control}px;
    padding: 8px;
    color: {t.error_text};
}}
QPushButton#PreviewPdfPrevButton, QPushButton#PreviewPdfNextButton {{
    background-color: {t.surface_card};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_pill}px;
    padding: 4px 10px;
    color: {t.text_primary};
}}
QPushButton#PreviewPdfPrevButton:hover:enabled, QPushButton#PreviewPdfNextButton:hover:enabled {{
    background-color: {t.surface_hover};
}}
QPushButton#PreviewPdfPrevButton:pressed:enabled, QPushButton#PreviewPdfNextButton:pressed:enabled {{
    background-color: {t.surface_pressed};
    border-color: {t.border_selected};
}}
QPushButton#PreviewPdfPrevButton:disabled, QPushButton#PreviewPdfNextButton:disabled {{
    color: {t.text_disabled};
    background-color: {t.surface_card_alt};
}}
QFrame#InlineNoticeBanner {{
    background-color: {t.warning_bg};
    border-bottom: 1px solid {t.warning_border};
    padding: 4px 8px;
}}
QLabel#InlineNoticeLabel {{
    color: {t.warning_text};
}}
QFrame#InlineNoticeBanner QPushButton {{
    background-color: transparent;
    border: 1px solid {t.warning_border};
    border-radius: {t.radius_pill}px;
    padding: 2px 10px;
    color: {t.warning_text};
}}
QFrame#InlineNoticeBanner QPushButton:hover {{
    background-color: {t.surface_hover};
}}
QFrame#InlineNoticeBanner QPushButton:pressed {{
    background-color: {t.surface_pressed};
}}
QFrame#RecentFilesBanner {{
    background-color: {t.surface_shell};
    border-bottom: 1px solid {t.border_subtle};
    padding: 4px 8px;
}}
QLabel#RecentFilesBannerLabel {{
    color: {t.text_secondary};
    font-weight: 500;
}}
QPushButton#RecentBannerButton {{
    background-color: {t.surface_card};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_pill}px;
    padding: 3px 10px;
    color: {t.text_primary};
}}
QPushButton#RecentBannerButton:hover:enabled {{
    background-color: {t.surface_hover};
}}
QPushButton#RecentBannerButton:pressed:enabled {{
    background-color: {t.surface_pressed};
    border-color: {t.border_selected};
}}
QPushButton#RecentBannerButton:disabled {{
    color: {t.text_disabled};
    background-color: {t.surface_card_alt};
}}
QWidget#StorageAnalysisView {{
    background-color: transparent;
    color: {t.text_primary};
}}
QScrollArea#StorageScrollArea, QWidget#StorageContentWidget {{
    background-color: transparent;
    border: none;
}}
QLabel#StoragePageTitle {{
    font-size: {t.font_size_title}px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#StoragePageSubtitle {{
    font-size: {t.font_size_sm}px;
    color: {t.text_muted};
}}
QFrame#StorageSectionCard, QFrame#StorageStateCard, QFrame#StorageMetricCard {{
    background-color: {card_bg};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_panel}px;
}}
QFrame#StorageDriveCard {{
    background-color: {t.surface_card_alt};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_control}px;
}}
QLabel#StorageSectionTitle {{
    font-size: {t.font_size_section}px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#StorageSectionSubtitle, QLabel#StorageChartSummary, QLabel#StorageLegendValue {{
    font-size: {t.font_size_sm}px;
    color: {t.text_muted};
}}
QLabel#StorageLegendName {{
    font-size: {t.font_size_sm}px;
    color: {t.text_secondary};
}}
QLabel#StorageDriveTitle {{
    font-size: {t.font_size_base}px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#StorageDriveTypeBadge {{
    background-color: {t.surface_hover};
    color: {t.text_secondary};
    border: 1px solid {t.border_subtle};
    border-radius: 4px;
    padding: 2px 6px;
    font-size: {t.font_size_xs}px;
    font-weight: 600;
}}
QLabel#StorageDriveMeta {{
    font-size: {t.font_size_sm}px;
    color: {t.text_muted};
}}
QLabel#StorageDriveUnavailable {{
    font-size: {t.font_size_sm}px;
    color: {t.warning};
}}
QFrame#StorageSelectedPathFrame {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
    padding: 4px 10px;
}}
QLabel#StorageSelectedPathLabel {{
    color: {t.text_primary};
    font-size: {t.font_size_sm}px;
}}
QPushButton#StoragePrimaryButton {{
    background-color: {t.accent};
    border: 1px solid {t.accent_border};
    border-radius: {t.radius_control}px;
    padding: 6px 14px;
    color: {t.text_on_accent};
    font-weight: 600;
}}
QPushButton#StoragePrimaryButton:hover:enabled {{
    background-color: {t.accent_hover};
}}
QPushButton#StoragePrimaryButton:pressed:enabled {{
    background-color: {t.accent_pressed};
}}
QPushButton#StoragePrimaryButton:disabled {{
    background-color: {t.surface_card_alt};
    border-color: {t.border_subtle};
    color: {t.text_disabled};
}}
QPushButton#StorageSecondaryButton {{
    background-color: {t.surface_card};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
    padding: 6px 12px;
    color: {t.text_primary};
    font-weight: 500;
}}
QPushButton#StorageSecondaryButton:hover:enabled {{
    background-color: {t.surface_hover};
}}
QPushButton#StorageSecondaryButton:pressed:enabled {{
    background-color: {t.surface_pressed};
    border-color: {t.border_selected};
}}
QPushButton#StorageSecondaryButton:disabled {{
    background-color: {t.surface_card_alt};
    color: {t.text_disabled};
}}
QPushButton#StorageCancelButton {{
    background-color: {t.surface_card};
    border: 1px solid {t.border_strong};
    border-radius: {t.radius_control}px;
    padding: 6px 12px;
    color: {t.error};
    font-weight: 500;
}}
QPushButton#StorageCancelButton:hover:enabled {{
    background-color: {t.error_bg};
    border-color: {t.error_border};
}}
QPushButton#StorageCancelButton:pressed:enabled {{
    background-color: {t.error_bg};
    border-color: {t.error};
    color: {t.error_text};
}}
QPushButton#StorageCancelButton:disabled {{
    background-color: {t.surface_card_alt};
    border-color: {t.border_subtle};
    color: {t.text_disabled};
}}
QProgressBar#StorageProgressBar {{
    background-color: {t.chart_track};
    border: none;
    border-radius: 3px;
    min-height: 6px;
    max-height: 6px;
}}
QProgressBar#StorageProgressBar::chunk {{
    background-color: {t.accent};
    border-radius: 3px;
}}
QLabel#StorageStatusLabel {{
    color: {t.text_muted};
    font-size: {t.font_size_sm}px;
}}
QFrame#StorageNoticeBanner[severity="warning"] {{
    background-color: {t.warning_bg};
    border: 1px solid {t.warning_border};
    border-radius: {t.radius_control}px;
    padding: 6px 10px;
}}
QLabel#StorageNoticeLabel[severity="warning"] {{
    color: {t.warning_text};
    font-size: {t.font_size_sm}px;
}}
QFrame#StorageNoticeBanner[severity="error"] {{
    background-color: {t.error_bg};
    border: 1px solid {t.error_border};
    border-radius: {t.radius_control}px;
    padding: 6px 10px;
}}
QLabel#StorageNoticeLabel[severity="error"] {{
    color: {t.error_text};
    font-size: {t.font_size_sm}px;
}}
QLabel#StorageStateTitle {{
    font-size: 15px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#StorageStateBody, QLabel#StorageMetricTitle {{
    font-size: {t.font_size_sm}px;
    color: {t.text_muted};
}}
QLabel#StorageMetricTitle {{
    font-weight: 600;
}}
QLabel#StorageMetricValue {{
    font-size: {t.font_size_metric}px;
    font-weight: 600;
    color: {t.text_primary};
}}
QLabel#StorageMetricCaption {{
    font-size: {t.font_size_xs}px;
    color: {t.text_muted};
}}
QTableWidget#StorageRankedTable {{
    background-color: {t.surface_well};
    border: 1px solid {t.border_subtle};
    border-radius: {t.radius_control}px;
    gridline-color: {t.border_subtle};
    selection-background-color: {t.surface_selected};
    selection-color: {t.text_selected};
    color: {t.text_primary};
    outline: none;
}}
QTableWidget#StorageRankedTable::item:hover {{
    background-color: {t.surface_hover};
}}
QTableWidget#StorageRankedTable::item:selected {{
    background-color: {t.surface_selected};
    color: {t.text_selected};
}}
QTableWidget#StorageRankedTable QHeaderView::section {{
    background-color: {t.surface_header};
    color: {t.text_muted};
    font-weight: 600;
    padding: 6px 8px;
    border: none;
    border-bottom: 1px solid {t.border_subtle};
    border-right: 1px solid {t.border_subtle};
}}
QStatusBar#MainStatusBar, QStatusBar {{
    background-color: {t.surface_header};
    border-top: 1px solid {t.border_subtle};
    color: {t.text_muted};
}}
QScrollBar:vertical {{
    background-color: transparent;
    width: 10px;
    margin: 2px;
}}
QScrollBar::handle:vertical {{
    background-color: {t.scrollbar_handle};
    border-radius: 4px;
    min-height: 24px;
}}
QScrollBar::handle:vertical:hover {{
    background-color: {t.scrollbar_hover};
}}
QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical,
QScrollBar::add-page:vertical, QScrollBar::sub-page:vertical {{
    background: transparent;
    height: 0px;
}}
QScrollBar:horizontal {{
    background-color: transparent;
    height: 10px;
    margin: 2px;
}}
QScrollBar::handle:horizontal {{
    background-color: {t.scrollbar_handle};
    border-radius: 4px;
    min-width: 24px;
}}
QScrollBar::handle:horizontal:hover {{
    background-color: {t.scrollbar_hover};
}}
QScrollBar::add-line:horizontal, QScrollBar::sub-line:horizontal,
QScrollBar::add-page:horizontal, QScrollBar::sub-page:horizontal {{
    background: transparent;
    width: 0px;
}}
"""
    return f"{_THEME_MARKER_START}\n{raw.strip()}\n{_THEME_MARKER_END}"


def _merge_tagged_stylesheet(existing: str, theme_block: str) -> str:
    if not existing:
        return theme_block
    if _THEME_BLOCK_RE.search(existing):
        return _THEME_BLOCK_RE.sub(lambda _m: theme_block, existing, count=1)
    return f"{existing.rstrip()}\n\n{theme_block}"


class ThemeManager(QObject):
    """Coordinates active theme tokens, QPalette, and QSS without accumulating styles."""

    theme_changed = Signal(object)

    def __init__(
        self,
        initial_theme: str = "dark",
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        self._theme_name: str = normalize_theme_name(initial_theme)
        self._tokens: ThemeTokens = get_theme_tokens(self._theme_name)
        self._palette_cache: dict[str, QPalette] = {}
        self._stylesheet_cache: dict[str, str] = {}
        self._font_cache: dict[str, QFont] = {}

    def theme_name(self) -> str:
        """Return active preset name ('dark' or 'light')."""
        return self._theme_name

    def tokens(self) -> ThemeTokens:
        """Return active immutable `ThemeTokens`."""
        return self._tokens

    def font(self) -> QFont:
        """Return cached base `QFont` for the current theme."""
        cached = self._font_cache.get(self._theme_name)
        if cached is None:
            cached = build_base_font(self._tokens)
            self._font_cache[self._theme_name] = cached
        return cached

    def palette(self) -> QPalette:
        """Return cached `QPalette` for the current theme."""
        cached = self._palette_cache.get(self._theme_name)
        if cached is None:
            cached = build_palette(self._tokens)
            self._palette_cache[self._theme_name] = cached
        return cached

    def stylesheet(self) -> str:
        """Return cached tagged QSS stylesheet for the current theme."""
        cached = self._stylesheet_cache.get(self._theme_name)
        if cached is None:
            cached = build_stylesheet(self._tokens)
            self._stylesheet_cache[self._theme_name] = cached
        return cached

    def set_theme(self, theme_name: str) -> bool:
        """Switch the active preset and emit `theme_changed` if the theme changed."""
        normalized = normalize_theme_name(theme_name, default=self._theme_name)
        if normalized == self._theme_name:
            return False
        self._theme_name = normalized
        self._tokens = get_theme_tokens(normalized)
        self.theme_changed.emit(self._tokens)
        return True

    def apply_to_application(self, app: QApplication) -> None:
        """Apply current font, palette, and tagged QSS cleanly to `QApplication` without accumulation."""
        target_font = self.font()
        if app.font() != target_font:
            app.setFont(target_font)
        target_palette = self.palette()
        if app.palette() != target_palette:
            app.setPalette(target_palette)
        updated = _merge_tagged_stylesheet(app.styleSheet(), self.stylesheet())
        if app.styleSheet() != updated:
            app.setStyleSheet(updated)

    def apply_to_widget(self, widget: QWidget) -> None:
        """Apply current font, palette, and tagged QSS cleanly to a standalone `QWidget`."""
        target_font = self.font()
        if widget.font() != target_font:
            widget.setFont(target_font)
        target_palette = self.palette()
        if widget.palette() != target_palette:
            widget.setPalette(target_palette)
        updated = _merge_tagged_stylesheet(widget.styleSheet(), self.stylesheet())
        if widget.styleSheet() != updated:
            widget.setStyleSheet(updated)
