# tokens.py - Standardized typed design tokens, theme palettes, and spacing constants.
import re
from dataclasses import dataclass

# --- Shared Font Stacks ---
FONT_FAMILY_LTR = (
    '"Rubik", "Segoe UI", "Segoe UI Arabic", "Yu Gothic UI", '
    '"Microsoft YaHei UI", "Microsoft JhengHei UI", "Malgun Gothic", '
    '"Nirmala UI", "Leelawadee UI", "Meiryo UI", "Meiryo", sans-serif'
)
FONT_FAMILY_RTL = '"Rubik", "Segoe UI Arabic", "Segoe UI", "Tahoma", sans-serif'
FONT_FAMILY_MONO = "Consolas, 'Courier New', monospace"

_TOKEN_PLACEHOLDER_RE = re.compile(r"\{([A-Z0-9_]+)\}")


@dataclass(slots=True, frozen=True)
class ThemePalette:
    """Semantic color palette tokens for a specific application theme."""

    bg_primary: str
    bg_card: str
    text_primary: str
    text_muted: str
    accent: str
    accent_hover: str
    danger: str
    warning: str
    border: str
    bg_panel: str
    bg_panel_alt: str
    bg_input: str
    bg_viewer: str
    bg_tooltip: str
    bg_disabled: str
    bg_hover_subtle: str
    bg_header_action_hover: str
    bg_theme_btn: str
    bg_theme_btn_hover: str
    bg_theme_btn_checked: str
    fg_theme_btn_checked: str
    bg_action_btn: str
    fg_action_btn: str
    bg_indicator: str
    bg_badge: str
    fg_badge: str
    border_badge: str
    text_emphasis: str
    text_disabled: str
    text_btn_disabled: str
    text_header_disabled: str
    text_mode_inactive: str
    text_toggle_focused: str
    text_theme_hover: str
    text_footer: str
    text_footer_hover: str
    text_lua_label: str
    text_dialog: str
    text_md_body: str
    text_md_heading: str
    text_md_quote: str
    text_md_code: str
    accent_focus: str
    accent_link: str
    accent_detected: str
    danger_text: str
    toggle_focus_ring: str
    border_hover: str
    border_popup: str
    border_tooltip: str
    border_theme_btn: str
    border_action_btn: str
    border_about_card: str
    scrollbar_track: str
    scrollbar_handle: str
    scrollbar_handle_hover: str
    viewer_scrollbar_handle: str
    viewer_scrollbar_hover: str
    tab_focus_bg: str
    lua_item_hover_bg: str
    shimmer_edge_alpha: int
    shimmer_center_alpha: int


DARK_PALETTE = ThemePalette(
    bg_primary="#121212",
    bg_card="#1E1E1E",
    text_primary="#E0E0E0",
    text_muted="#8B8B8B",
    accent="#28A745",
    accent_hover="#2ebf4f",
    danger="#DC3545",
    warning="#E6A23C",
    border="#333333",
    bg_panel="#2C2C2C",
    bg_panel_alt="#383838",
    bg_input="#262626",
    bg_viewer="#242424",
    bg_tooltip="#262626",
    bg_disabled="#333333",
    bg_hover_subtle="#333333",
    bg_header_action_hover="#2C2C2C",
    bg_theme_btn="#333333",
    bg_theme_btn_hover="#444444",
    bg_theme_btn_checked="#E0E0E0",
    fg_theme_btn_checked="#121212",
    bg_action_btn="#333333",
    fg_action_btn="#FFFFFF",
    bg_indicator="#333333",
    bg_badge="#383838",
    fg_badge="#9E9E9E",
    border_badge="#484848",
    text_emphasis="#FFFFFF",
    text_disabled="#666666",
    text_btn_disabled="#8B8B8B",
    text_header_disabled="#555555",
    text_mode_inactive="#777777",
    text_toggle_focused="#FFFFFF",
    text_theme_hover="#CCCCCC",
    text_footer="#666666",
    text_footer_hover="#8B8B8B",
    text_lua_label="#E0E0E0",
    text_dialog="#E0E0E0",
    text_md_body="#D0D0D0",
    text_md_heading="#FFFFFF",
    text_md_quote="#9E9E9E",
    text_md_code="#28A745",
    accent_focus="#28A745",
    accent_link="#28A745",
    accent_detected="#4CAF50",
    danger_text="#e84555",
    toggle_focus_ring="#38D65B",
    border_hover="#555555",
    border_popup="#333333",
    border_tooltip="#444444",
    border_theme_btn="#555555",
    border_action_btn="#555555",
    border_about_card="#3A3A3A",
    scrollbar_track="#2C2C2C",
    scrollbar_handle="#555555",
    scrollbar_handle_hover="#6E6E6E",
    viewer_scrollbar_handle="#444444",
    viewer_scrollbar_hover="#555555",
    tab_focus_bg="rgba(40, 167, 69, 0.15)",
    lua_item_hover_bg="rgba(255, 255, 255, 0.12)",
    shimmer_edge_alpha=25,
    shimmer_center_alpha=50,
)

LIGHT_PALETTE = ThemePalette(
    bg_primary="#F2F3F5",
    bg_card="#FFFFFF",
    text_primary="#1A1D21",
    text_muted="#5B6169",
    accent="#28A745",
    accent_hover="#2ebf4f",
    danger="#DC3545",
    warning="#E6A23C",
    border="#E3E6EA",
    bg_panel="#ECEEF1",
    bg_panel_alt="#E2E5EA",
    bg_input="#F8F9FA",
    bg_viewer="#F8F9FA",
    bg_tooltip="#FFFFFF",
    bg_disabled="#ECEEF1",
    bg_hover_subtle="#ECEEF1",
    bg_header_action_hover="#ECEEF1",
    bg_theme_btn="#ECEEF1",
    bg_theme_btn_hover="#E2E5EA",
    bg_theme_btn_checked="#1A1D21",
    fg_theme_btn_checked="#FFFFFF",
    bg_action_btn="#E9ECEF",
    fg_action_btn="#1A1D21",
    bg_indicator="#E2E5EA",
    bg_badge="#E6E8EB",
    fg_badge="#5B6169",
    border_badge="#D0D4DC",
    text_emphasis="#1A1D21",
    text_disabled="#A6ACB4",
    text_btn_disabled="#A6ACB4",
    text_header_disabled="#A6ACB4",
    text_mode_inactive="#A6ACB4",
    text_toggle_focused="#000000",
    text_theme_hover="#1A1D21",
    text_footer="#A6ACB4",
    text_footer_hover="#5B6169",
    text_lua_label="#121212",
    text_dialog="#121212",
    text_md_body="#24292F",
    text_md_heading="#121212",
    text_md_quote="#57606A",
    text_md_code="#0969DA",
    accent_focus="#218838",
    accent_link="#1A7F37",
    accent_detected="#4CAF50",
    danger_text="#e84555",
    toggle_focus_ring="#1E7E34",
    border_hover="#C4C9D0",
    border_popup="#CED4DA",
    border_tooltip="#CED4DA",
    border_theme_btn="#E3E6EA",
    border_action_btn="#CED4DA",
    border_about_card="#E0E3E8",
    scrollbar_track="#F2F3F5",
    scrollbar_handle="#C4C9D0",
    scrollbar_handle_hover="#AEB4BC",
    viewer_scrollbar_handle="#D0D4DC",
    viewer_scrollbar_hover="#B0B6C0",
    tab_focus_bg="rgba(33, 136, 56, 0.12)",
    lua_item_hover_bg="rgba(0, 0, 0, 0.08)",
    shimmer_edge_alpha=30,
    shimmer_center_alpha=60,
)

PALETTES: dict[str, ThemePalette] = {
    "dark": DARK_PALETTE,
    "light": LIGHT_PALETTE,
}


def get_theme_palette(theme: str) -> ThemePalette:
    """Returns the ThemePalette instance for the given theme name (defaulting to dark)."""
    return PALETTES.get(theme.lower(), DARK_PALETTE)


# --- Layout Spacing Constants ---
SPACE_XS = 4
SPACE_SM = 8
SPACE_MD = 16
SPACE_LG = 24
SPACE_XL = 32

# --- Corner Radius Constants ---
RADIUS_SM = 6
RADIUS_MD = 10
RADIUS_LG = 14


def build_qss_tokens(theme: str, asset_path: str) -> dict[str, str]:
    """Returns the complete token substitution table for rendering QSS templates."""
    pal = get_theme_palette(theme)
    return {
        "ASSET_PATH": asset_path,
        "FONT_FAMILY_LTR": FONT_FAMILY_LTR,
        "FONT_FAMILY_RTL": FONT_FAMILY_RTL,
        "FONT_FAMILY_MONO": FONT_FAMILY_MONO,
        "RADIUS_SM": str(RADIUS_SM),
        "RADIUS_MD": str(RADIUS_MD),
        "RADIUS_LG": str(RADIUS_LG),
        "BG_PRIMARY": pal.bg_primary,
        "BG_CARD": pal.bg_card,
        "TEXT_PRIMARY": pal.text_primary,
        "TEXT_MUTED": pal.text_muted,
        "ACCENT": pal.accent,
        "ACCENT_HOVER": pal.accent_hover,
        "DANGER": pal.danger,
        "WARNING": pal.warning,
        "BORDER": pal.border,
        "BORDER_COLOR": pal.border,
        "BG_PANEL": pal.bg_panel,
        "BG_PANEL_ALT": pal.bg_panel_alt,
        "BG_INPUT": pal.bg_input,
        "BG_VIEWER": pal.bg_viewer,
        "BG_TOOLTIP": pal.bg_tooltip,
        "BG_DISABLED": pal.bg_disabled,
        "BG_HOVER_SUBTLE": pal.bg_hover_subtle,
        "BG_HEADER_ACTION_HOVER": pal.bg_header_action_hover,
        "BG_THEME_BTN": pal.bg_theme_btn,
        "BG_THEME_BTN_HOVER": pal.bg_theme_btn_hover,
        "BG_THEME_BTN_CHECKED": pal.bg_theme_btn_checked,
        "FG_THEME_BTN_CHECKED": pal.fg_theme_btn_checked,
        "BG_ACTION_BTN": pal.bg_action_btn,
        "FG_ACTION_BTN": pal.fg_action_btn,
        "BG_BADGE": pal.bg_badge,
        "FG_BADGE": pal.fg_badge,
        "BORDER_BADGE": pal.border_badge,
        "TEXT_EMPHASIS": pal.text_emphasis,
        "TEXT_DISABLED": pal.text_disabled,
        "TEXT_BTN_DISABLED": pal.text_btn_disabled,
        "TEXT_HEADER_DISABLED": pal.text_header_disabled,
        "TEXT_MODE_INACTIVE": pal.text_mode_inactive,
        "TEXT_TOGGLE_FOCUSED": pal.text_toggle_focused,
        "TEXT_THEME_HOVER": pal.text_theme_hover,
        "TEXT_FOOTER": pal.text_footer,
        "TEXT_FOOTER_HOVER": pal.text_footer_hover,
        "TEXT_LUA_LABEL": pal.text_lua_label,
        "TEXT_DIALOG": pal.text_dialog,
        "ACCENT_FOCUS": pal.accent_focus,
        "ACCENT_LINK": pal.accent_link,
        "ACCENT_DETECTED": pal.accent_detected,
        "DANGER_TEXT": pal.danger_text,
        "BORDER_HOVER": pal.border_hover,
        "BORDER_POPUP": pal.border_popup,
        "BORDER_TOOLTIP": pal.border_tooltip,
        "BORDER_THEME_BTN": pal.border_theme_btn,
        "BORDER_ACTION_BTN": pal.border_action_btn,
        "SCROLLBAR_TRACK": pal.scrollbar_track,
        "SCROLLBAR_HANDLE": pal.scrollbar_handle,
        "SCROLLBAR_HANDLE_HOVER": pal.scrollbar_handle_hover,
        "VIEWER_SCROLLBAR_HANDLE": pal.viewer_scrollbar_handle,
        "VIEWER_SCROLLBAR_HOVER": pal.viewer_scrollbar_hover,
        "TAB_FOCUS_BG": pal.tab_focus_bg,
        "LUA_ITEM_HOVER_BG": pal.lua_item_hover_bg,
    }


def render_qss_template(template: str, tokens: dict[str, str]) -> str:
    """Replaces {TOKEN_NAME} placeholders in a QSS template in a single pass."""
    return _TOKEN_PLACEHOLDER_RE.sub(
        lambda m: tokens.get(m.group(1), m.group(0)), template
    )
