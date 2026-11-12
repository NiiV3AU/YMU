# tokens.py - Standardized typed design tokens, theme palettes, and spacing constants.
from dataclasses import dataclass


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
