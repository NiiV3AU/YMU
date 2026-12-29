# theme_manager.py - Handles loading, applying, and saving UI themes.
import logging
import os

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from core.config import get_config
from core.paths import resource_path
from ui.styles.tokens import (
    PALETTES,
    ThemePalette,
    build_qss_tokens,
    get_theme_palette,
    render_qss_template,
)
from ui.utils import paused_focus_filter, update_app_icon

logger = logging.getLogger(__name__)


def _load_qss(name: str, *, required: bool = True) -> str:
    """Finds and reads the QSS file for the specified stylesheet template name."""
    candidates = [
        os.path.join(os.path.dirname(__file__), f"{name}.qss"),
        resource_path(os.path.join("ui", "styles", f"{name}.qss")),
        resource_path(os.path.join("src", "ui", "styles", f"{name}.qss")),
        os.path.join(os.path.dirname(__file__), "ui", "styles", f"{name}.qss"),
        os.path.join(os.path.dirname(__file__), "styles", f"{name}.qss"),
    ]
    for path in candidates:
        if os.path.exists(path):
            try:
                with open(path, encoding="utf-8") as f:
                    return f.read()
            except OSError as e:
                logger.error(f"Failed to read stylesheet at {path}: {e}")
    if required:
        logger.error(f"Stylesheet template '{name}' could not be found.")
    return ""


class ThemeManager(QObject):
    themeChanged = Signal(str)

    def __init__(
        self,
        app: QApplication,
        asset_path: str = "",
        dark_stylesheet: str | None = None,
        light_stylesheet: str | None = None,
        rtl_stylesheet: str | None = None,
        is_rtl: bool = False,
    ):
        super().__init__()
        self.app = app
        self.asset_path = asset_path or resource_path(
            os.path.join("assets", "icons")
        ).replace("\\", "/")
        self.is_rtl = is_rtl

        base_raw = (
            _load_qss("base")
            if (dark_stylesheet is None or light_stylesheet is None)
            else ""
        )
        self.rtl_raw = (
            rtl_stylesheet if rtl_stylesheet is not None else _load_qss("rtl")
        )

        # Hydrate shared base QSS from typed ThemePalette tokens (plus any custom overrides)
        self.themes: dict[str, str] = {}
        custom_map = {"dark": dark_stylesheet, "light": light_stylesheet}
        for theme_name in PALETTES:
            override = custom_map.get(theme_name)
            tokens = build_qss_tokens(theme_name, self.asset_path)
            raw_template = override if override is not None else base_raw
            self.themes[theme_name] = render_qss_template(raw_template, tokens)

        self.config = get_config()
        theme_val = self.config.get_theme().lower()
        if theme_val not in self.themes:
            logger.warning(
                f"Unknown theme '{theme_val}' in config; falling back to 'dark'."
            )
            theme_val = "dark"
            self.config.set("theme", "dark")
        self.current_theme = theme_val

    @property
    def palette_tokens(self) -> ThemePalette:
        """Returns the typed ThemePalette for the currently active theme."""
        return get_theme_palette(self.current_theme)

    def get_stylesheet(self, theme: str) -> str:
        """Returns the full stylesheet for the given theme, appending RTL overrides if active."""
        base_style = self.themes.get(theme, "")
        if not self.is_rtl or not self.rtl_raw:
            return base_style

        tokens = build_qss_tokens(theme, self.asset_path)
        rtl_overrides = render_qss_template(self.rtl_raw, tokens)
        return f"{base_style}\n\n/* --- RTL Overrides --- */\n{rtl_overrides}"

    def set_rtl(self, is_rtl: bool) -> None:
        """Sets the RTL state and updates the active stylesheet if changed."""
        if self.is_rtl != is_rtl:
            self.is_rtl = is_rtl
            if self.current_theme in self.themes:
                self.app.setStyleSheet(self.get_stylesheet(self.current_theme))

    def apply_theme(self, theme: str, *, save: bool = True) -> bool:
        """Applies a theme and persists the selection when changed.

        Returns False and leaves the active theme untouched if persisting fails.
        """
        normalized = theme.lower()
        if normalized not in self.themes:
            logger.warning(
                f"Attempted to apply unknown theme '{theme}'; falling back to 'dark'."
            )
            normalized = "dark"
        prev_theme = self.current_theme
        if (
            save
            and (
                normalized != prev_theme
                or self.config.get_theme().lower() != normalized
            )
            and not self.config.set("theme", normalized)
        ):
            return False

        self.current_theme = normalized
        is_dark = normalized == "dark"

        target_qss = self.get_stylesheet(normalized)
        if self.app.styleSheet() != target_qss:
            with paused_focus_filter(self.app):
                self.app.setStyleSheet(target_qss)

        style_hints = self.app.styleHints()
        if hasattr(style_hints, "setColorScheme"):
            with QSignalBlocker(style_hints):
                style_hints.setColorScheme(
                    Qt.ColorScheme.Dark if is_dark else Qt.ColorScheme.Light
                )

        link_qcolor = QColor(get_theme_palette(normalized).accent_link)
        app_pal = self.app.palette()
        if (
            app_pal.color(QPalette.ColorRole.Link) != link_qcolor
            or app_pal.color(QPalette.ColorRole.LinkVisited) != link_qcolor
        ):
            app_pal.setColor(QPalette.ColorRole.Link, link_qcolor)
            app_pal.setColor(QPalette.ColorRole.LinkVisited, link_qcolor)
            self.app.setPalette(app_pal)

        if isinstance(self.app, QApplication):
            update_app_icon(self.app, theme=normalized)
        self.themeChanged.emit(normalized)
        return True

    def apply_current_theme(self) -> None:
        """Applies the currently loaded theme without rewriting config on startup."""
        self.apply_theme(self.current_theme, save=False)
