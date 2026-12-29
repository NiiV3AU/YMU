"""Shared Qt bootstrap for the test suite.

Mirrors the startup order of ``src/main.py`` so that widget tests measure the
geometry, padding, icon size and font metrics that actually ship:

1. offscreen QApplication
2. the bundled Rubik face registered with QFontDatabase
3. the theme QSS installed on the application

Skipping step 2 leaves the QSS ``font-family`` (``"Rubik", "Segoe UI", ...``)
unresolvable and makes Qt fall back to a system font, which shifts every
font-driven ``sizeHint()``. Skipping step 3 means no QSS at all, so widgets
render with the default PySide6 palette and borderless, unpadded controls.
Either omission silently invalidates assertions about sizes and spacing, so
both steps are mandatory for any test that inspects a widget.
"""

import atexit
import os
import shutil
import socket
import sys
import tempfile
import time
from contextlib import contextmanager

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

# Hermetic test sandboxing: redirect APPDATA and LOCALAPPDATA to an isolated temp directory
# so tests never touch, rewrite, or append to the developer's real %APPDATA%\YMU profile.
_custom_sandbox = os.environ.get("YMU_SANDBOX_DIR")
_sandbox_dir = _custom_sandbox or tempfile.mkdtemp(prefix="ymu_test_sandbox_")

os.environ["YMU_TEST_SANDBOX"] = _sandbox_dir
os.environ["YMU_SANDBOX_DIR"] = _sandbox_dir
os.environ["APPDATA"] = os.path.join(_sandbox_dir, "Roaming")
os.environ["LOCALAPPDATA"] = os.path.join(_sandbox_dir, "Local")
os.environ["YMU_APPDATA_DIR"] = os.path.join(os.environ["APPDATA"], "YMU")
os.environ["YMU_LOCAL_DIR"] = os.path.join(os.environ["LOCALAPPDATA"], "YMU")
os.makedirs(os.environ["YMU_APPDATA_DIR"], exist_ok=True)
os.makedirs(os.environ["YMU_LOCAL_DIR"], exist_ok=True)


def _cleanup_sandbox() -> None:
    shutil.rmtree(_sandbox_dir, ignore_errors=True)


atexit.register(_cleanup_sandbox)

# Sweep orphaned sandboxes older than 1 day from %TEMP%
try:
    _temp_root = tempfile.gettempdir()
    _now = time.time()
    for _entry in os.listdir(_temp_root):
        if _entry.startswith("ymu_test_sandbox_"):
            _entry_path = os.path.join(_temp_root, _entry)
            try:
                if os.path.isdir(_entry_path) and (
                    _now - os.path.getmtime(_entry_path) > 86400
                ):
                    shutil.rmtree(_entry_path, ignore_errors=True)
            except OSError:
                pass
except Exception:
    pass


def assert_sandboxed() -> None:
    """Assert that APPDATA is safely isolated within the system temp directory."""
    temp_root = os.path.abspath(tempfile.gettempdir()).lower()
    appdata = os.path.abspath(os.environ.get("APPDATA", "")).lower()
    if not appdata.startswith(temp_root):
        raise AssertionError(
            f"Test isolation violated: APPDATA '{appdata}' not in TEMP '{temp_root}'"
        )


assert_sandboxed()


def _repair_paths() -> None:
    if "core.paths" not in sys.modules:
        return
    _cp = sys.modules["core.paths"]
    appdata = os.path.abspath(os.environ["APPDATA"])
    localappdata = os.path.abspath(os.environ["LOCALAPPDATA"])
    _cp.APPDATA_PATH = appdata
    _cp.LOCALAPPDATA_PATH = localappdata
    _cp.YMU_APPDATA_DIR = os.path.join(appdata, "YMU")
    _cp.YMU_LOCAL_DIR = os.path.join(localappdata, "YMU")
    _cp.YMU_DLL_DIR = os.path.join(_cp.YMU_LOCAL_DIR, "dll")
    _cp.YMU_LANG_DIR = os.path.join(_cp.YMU_APPDATA_DIR, "lang")
    _cp.YMU_LOG_FILE_PATH = os.path.join(_cp.YMU_APPDATA_DIR, "ymu.log")
    _cp.YMU_CONFIG_FILE_PATH = os.path.join(_cp.YMU_APPDATA_DIR, "config.json")
    _cp.YMU_CACHE_FILE_PATH = os.path.join(_cp.YMU_APPDATA_DIR, "cache.json")

    # 8 YimMenu & V2 constants
    _cp.YIMMENU_APPDATA_DIR = os.path.join(appdata, "YimMenu")
    _cp.YIMMENU_SCRIPTS_DIR = os.path.join(_cp.YIMMENU_APPDATA_DIR, "scripts")
    _cp.YIMMENU_DISABLED_SCRIPTS_DIR = os.path.join(_cp.YIMMENU_SCRIPTS_DIR, "disabled")
    _cp.YIMMENU_SETTINGS_FILE_PATH = os.path.join(
        _cp.YIMMENU_APPDATA_DIR, "settings.json"
    )

    _cp.YIMMENUV2_APPDATA_DIR = os.path.join(appdata, "YimMenuV2")
    _cp.YIMMENUV2_SCRIPTS_DIR = os.path.join(_cp.YIMMENUV2_APPDATA_DIR, "scripts")
    _cp.YIMMENUV2_DISABLED_SCRIPTS_DIR = os.path.join(
        _cp.YIMMENUV2_SCRIPTS_DIR, "disabled"
    )
    _cp.YIMMENUV2_SETTINGS_FILE_PATH = os.path.join(
        _cp.YIMMENUV2_APPDATA_DIR, "settings.json"
    )


_repair_paths()


# Network Tripwire: prevent unit tests from making unmocked outbound network requests
class NetworkBlockError(RuntimeError):
    pass


_orig_socket_connect = socket.socket.connect
_network_allowed = False


def _blocked_socket_connect(self, address, *args, **kwargs):
    if not _network_allowed:
        host = (
            address[0] if isinstance(address, tuple) and len(address) > 0 else address
        )
        if host not in ("127.0.0.1", "localhost", "::1"):
            try:
                self.close()
            except Exception:
                pass
            raise NetworkBlockError(
                f"Test attempted outbound network connection to {address}. "
                "Unit tests must be offline or mocked. Use allow_network() if deliberately testing a network endpoint."
            )
    return _orig_socket_connect(self, address, *args, **kwargs)


socket.socket.connect = _blocked_socket_connect


@contextmanager
def allow_network():
    """Context manager to temporarily allow outbound network connections."""
    global _network_allowed
    old = _network_allowed
    _network_allowed = True
    try:
        yield
    finally:
        _network_allowed = old


TESTS_DIR = os.path.dirname(os.path.abspath(__file__))
if TESTS_DIR not in sys.path:
    sys.path.insert(0, TESTS_DIR)

SRC_DIR = os.path.abspath(os.path.join(TESTS_DIR, os.pardir, "src"))
if SRC_DIR not in sys.path:
    sys.path.insert(0, SRC_DIR)

from PySide6.QtGui import QFontDatabase  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from core.paths import resource_path  # noqa: E402
from ui.styles.theme_manager import ThemeManager  # noqa: E402

DEFAULT_THEME = "dark"

_app: QApplication | None = None
_font_ids: list[int] = []


def _register_bundled_fonts() -> list[int]:
    """Register every bundled .ttf, mirroring src/main.py."""
    font_dir = resource_path(os.path.join("assets", "fonts"))
    if not os.path.isdir(font_dir):
        raise RuntimeError(f"Bundled font directory missing: {font_dir}")

    ids = [
        QFontDatabase.addApplicationFont(os.path.join(font_dir, name))
        for name in sorted(os.listdir(font_dir))
        if name.lower().endswith(".ttf")
    ]
    if not ids:
        raise RuntimeError(f"No .ttf files found in {font_dir}")
    if any(font_id == -1 for font_id in ids):
        raise RuntimeError(f"Qt rejected a bundled font in {font_dir}")
    return ids


def qt_app() -> QApplication:
    """Return the process-wide QApplication, creating and font-priming it once."""
    global _app

    if _app is None:
        instance = QApplication.instance()
        _app = (
            instance
            if isinstance(instance, QApplication)
            else QApplication(["-platform", "offscreen"])
        )

    # QFontDatabase needs a live QGuiApplication, so fonts come second -
    # same order as src/main.py.
    if not _font_ids:
        _font_ids.extend(_register_bundled_fonts())
    return _app


def apply(manager: ThemeManager, theme: str = DEFAULT_THEME) -> ThemeManager:
    """Install the QSS for `theme` on the application.

    Equivalent to ``ThemeManager.apply_theme()`` minus the ``config.set()`` call:
    the stylesheet, ``current_theme`` and the ``themeChanged`` signal are all
    applied, but the choice is not persisted into the user's real config.json.
    """
    from PySide6.QtCore import QSignalBlocker, Qt
    from PySide6.QtGui import QColor, QPalette

    from ui.styles.tokens import get_theme_palette
    from ui.utils import update_app_icon

    normalized = theme if theme in manager.themes else DEFAULT_THEME
    manager.current_theme = normalized
    is_dark = normalized == "dark"
    style_hints = manager.app.styleHints()
    if hasattr(style_hints, "setColorScheme"):
        with QSignalBlocker(style_hints):
            style_hints.setColorScheme(
                Qt.ColorScheme.Dark if is_dark else Qt.ColorScheme.Light
            )
    link_qcolor = QColor(get_theme_palette(normalized).accent_link)
    app_pal = manager.app.palette()
    if (
        app_pal.color(QPalette.ColorRole.Link) != link_qcolor
        or app_pal.color(QPalette.ColorRole.LinkVisited) != link_qcolor
    ):
        app_pal.setColor(QPalette.ColorRole.Link, link_qcolor)
        app_pal.setColor(QPalette.ColorRole.LinkVisited, link_qcolor)
        manager.app.setPalette(app_pal)
    target_qss = manager.get_stylesheet(normalized)
    if manager.app.styleSheet() != target_qss:
        manager.app.setStyleSheet(target_qss)
    if isinstance(manager.app, QApplication):
        update_app_icon(manager.app, theme=normalized)
    manager.themeChanged.emit(normalized)
    return manager


def themed_manager(
    theme: str = DEFAULT_THEME,
    *,
    is_rtl: bool = False,
    asset_path: str = "",
) -> ThemeManager:
    """Return a ThemeManager whose QSS is actually applied to the app.

    Use this instead of a bare ``ThemeManager(app)``: the latter only caches
    the QSS text and never installs it, so the widgets under test are measured
    without a stylesheet.
    """
    manager = ThemeManager(qt_app(), asset_path=asset_path, is_rtl=is_rtl)
    return apply(manager, theme)


def apply_default_theme(theme: str = DEFAULT_THEME) -> None:
    """Install a theme for suites that never need a manager reference.

    Also serves as a reset: call it between tests to undo a theme switch.
    """
    apply(ThemeManager(qt_app()), theme)


def drain(app: QApplication | None = None, rounds: int = 3) -> None:
    """Drain pending Qt events across multiple rounds to settle asynchronous slot delivery."""
    target_app = app or qt_app()
    for _ in range(rounds):
        target_app.processEvents()
