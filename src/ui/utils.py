# utils.py - UI helper functions, icon management, and application lifecycle.
import logging
import os
import subprocess
import sys
from collections.abc import Generator
from contextlib import contextmanager
from functools import lru_cache

from PySide6.QtCore import QEvent, QObject, QRectF, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QColor,
    QDesktopServices,
    QFocusEvent,
    QGuiApplication,
    QIcon,
    QKeyEvent,
    QPainter,
    QPixmap,
)
from PySide6.QtSvg import QSvgRenderer
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QComboBox,
    QLineEdit,
    QMainWindow,
    QTextEdit,
    QWidget,
)
from shiboken6 import Shiboken

from core.paths import icon, is_compiled
from core.paths import strip_nuitka_env as _strip_nuitka_env

logger = logging.getLogger(__name__)

IS_WINDOWS = sys.platform == "win32"

ICON_LIGHT_PATH = icon("logo_light.ico")
ICON_DARK_PATH = icon("logo_dark.ico")
ICON_SVG_PATH = icon("ymu.svg")

_DEFAULT_ICON_DPRS: tuple[float, ...] = (1.0, 1.25, 1.5, 1.75, 2.0)

_KEYBOARD_NAV_KEYS = frozenset(
    {
        Qt.Key.Key_Tab,
        Qt.Key.Key_Backtab,
        Qt.Key.Key_Up,
        Qt.Key.Key_Down,
        Qt.Key.Key_Left,
        Qt.Key.Key_Right,
        Qt.Key.Key_Return,
        Qt.Key.Key_Enter,
        Qt.Key.Key_Space,
    }
)


def prefers_reduced_motion() -> bool:
    """Returns True when accessibility hints request reduced motion (Qt 6.12+)."""
    try:
        style_hints = QGuiApplication.styleHints()
        if style_hints is None:
            return False
        accessibility = style_hints.accessibility()
        if accessibility is None:
            return False
        return accessibility.motionPreference() == Qt.MotionPreference.ReducedMotion
    except (AttributeError, RuntimeError):
        return False


def open_external_url(url: str) -> bool:
    """Opens an http(s) URL via QDesktopServices and logs failures."""
    qurl = QUrl(url)
    if not qurl.isValid() or qurl.scheme().lower() not in ("http", "https"):
        logger.warning("Refused to open invalid or unsupported URL: %s", url)
        return False
    opened = QDesktopServices.openUrl(qurl)
    if not opened:
        logger.warning("QDesktopServices.openUrl returned False for URL: %s", url)
    return opened


def is_windows_dark_theme() -> bool:
    """Detects whether the Windows system theme (Taskbar/Shell) is dark.

    On Windows 10/11, 'SystemUsesLightTheme' in HKCU\\Software\\Microsoft\\Windows\\CurrentVersion\\Themes\\Personalize
    governs the taskbar, start menu, and shell appearance (0 = Dark, 1 = Light).
    If unavailable or on non-Windows platforms, falls back to QApplication.styleHints().colorScheme().
    """
    if IS_WINDOWS:
        try:
            import winreg

            key_path = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key_path) as key:
                system_light, _ = winreg.QueryValueEx(key, "SystemUsesLightTheme")
                return int(system_light) == 0
        except (OSError, AttributeError, TypeError, ValueError):
            pass

    app = QApplication.instance()
    if isinstance(app, QApplication):
        style_hints = app.styleHints()
        if style_hints is not None:
            return style_hints.colorScheme() != Qt.ColorScheme.Light
    return True


@lru_cache(maxsize=8)
def _build_app_icons(
    taskbar_icon_path: str, titlebar_icon_path: str
) -> tuple[QIcon, QIcon]:
    """Loads and composes taskbar and combined window icons once per theme pair."""
    taskbar_icon = (
        QIcon(taskbar_icon_path) if os.path.exists(taskbar_icon_path) else QIcon()
    )
    titlebar_icon = (
        QIcon(titlebar_icon_path)
        if os.path.exists(titlebar_icon_path)
        else taskbar_icon
    )

    combined_icon = QIcon()
    for sz in (16, 20, 24):
        pix = titlebar_icon.pixmap(sz, sz)
        if not pix.isNull():
            combined_icon.addPixmap(pix)
    for sz in (32, 48, 64, 128, 256):
        pix = taskbar_icon.pixmap(sz, sz)
        if not pix.isNull():
            combined_icon.addPixmap(pix)

    final_window_icon = combined_icon if not combined_icon.isNull() else taskbar_icon
    return taskbar_icon, final_window_icon


def update_app_icon(
    app: QApplication,
    window: QWidget | None = None,
    theme: str | None = None,
) -> None:
    """Sets the application and window icons.

    The taskbar icon strictly follows the Windows system theme (Taskbar/Shell),
    as the taskbar is an OS component unaffected by the in-app Qt theme.
    The window titlebar icon (<=24px) reflects the active window/in-app theme when specified.
    """
    windows_is_dark = is_windows_dark_theme()
    taskbar_icon_path = ICON_DARK_PATH if windows_is_dark else ICON_LIGHT_PATH
    if not os.path.exists(taskbar_icon_path):
        taskbar_icon_path = icon("ymu.ico")

    if theme is not None:
        titlebar_is_dark = theme.lower() != "light"
        titlebar_icon_path = ICON_DARK_PATH if titlebar_is_dark else ICON_LIGHT_PATH
        if not os.path.exists(titlebar_icon_path):
            titlebar_icon_path = taskbar_icon_path
    else:
        titlebar_icon_path = taskbar_icon_path

    taskbar_icon, final_window_icon = _build_app_icons(
        taskbar_icon_path, titlebar_icon_path
    )

    if app.windowIcon().cacheKey() != taskbar_icon.cacheKey():
        logger.debug(
            "Applying %s taskbar icon (%s).",
            "dark" if windows_is_dark else "light",
            os.path.basename(taskbar_icon_path),
        )
        app.setWindowIcon(taskbar_icon)

    target_key = final_window_icon.cacheKey()
    if window is not None and window.windowIcon().cacheKey() != target_key:
        window.setWindowIcon(final_window_icon)
    for top_widget in app.topLevelWidgets():
        if (
            top_widget is not window
            and top_widget.windowIcon().cacheKey() != target_key
        ):
            top_widget.setWindowIcon(final_window_icon)


def _render_colored_pixmap(
    renderer: QSvgRenderer, base_size: QSize, color: QColor, dpr: float
) -> QPixmap:
    if base_size.isEmpty():
        return QPixmap()
    safe_dpr = float(dpr) if dpr > 0 else 1.0
    scaled_size = QSize(
        max(1, round(base_size.width() * safe_dpr)),
        max(1, round(base_size.height() * safe_dpr)),
    )
    pixmap = QPixmap(scaled_size)
    pixmap.fill(Qt.GlobalColor.transparent)
    if safe_dpr != 1.0:
        pixmap.setDevicePixelRatio(safe_dpr)

    with QPainter(pixmap) as painter:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        renderer.render(painter, QRectF(0, 0, base_size.width(), base_size.height()))
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceIn)
        painter.fillRect(QRectF(0, 0, base_size.width(), base_size.height()), color)

    return pixmap


@lru_cache(maxsize=128)
def _cached_colored_icon(
    icon_path: str,
    rgba: int,
    size_tuple: tuple[int, int] | None,
    dprs: tuple[float, ...] = _DEFAULT_ICON_DPRS,
) -> QIcon:
    renderer = QSvgRenderer(icon_path)
    if not renderer.isValid():
        return QIcon()

    base_size = (
        QSize(size_tuple[0], size_tuple[1])
        if size_tuple is not None
        else renderer.defaultSize()
    )
    if base_size.isEmpty():
        return QIcon()
    result_icon = QIcon()
    color = QColor.fromRgba(rgba)
    for dpr in dprs:
        pixmap = _render_colored_pixmap(renderer, base_size, color, dpr)
        if not pixmap.isNull():
            result_icon.addPixmap(pixmap)

    return result_icon


@lru_cache(maxsize=256)
def _cached_colored_pixmap(
    icon_path: str, rgba: int, size_tuple: tuple[int, int] | None, dpr: float
) -> QPixmap:
    renderer = QSvgRenderer(icon_path)
    if not renderer.isValid():
        return QPixmap()

    base_size = (
        QSize(size_tuple[0], size_tuple[1])
        if size_tuple is not None
        else renderer.defaultSize()
    )
    return _render_colored_pixmap(renderer, base_size, QColor.fromRgba(rgba), dpr)


def _active_icon_dprs(dpr: float | None = None) -> tuple[float, ...]:
    if dpr is not None:
        safe = round(max(1.0, float(dpr)), 4)
        return (1.0,) if safe == 1.0 else tuple(sorted({1.0, safe}))
    dprs = set(_DEFAULT_ICON_DPRS)
    if QGuiApplication.instance() is not None:
        for screen in QGuiApplication.screens():
            sdpr = round(screen.devicePixelRatio(), 4)
            if sdpr >= 1.0:
                dprs.add(sdpr)
    return tuple(sorted(dprs))


def create_colored_icon(
    icon_path: str,
    color: QColor,
    target_size: QSize | None = None,
    dpr: float | None = None,
) -> QIcon:
    """Loads an SVG file, recolors it with antialiasing and DPR awareness, and returns it as a QIcon.
    Cached via LRU cache for performance."""
    if not icon_path:
        return QIcon()
    size_tuple = (
        (target_size.width(), target_size.height()) if target_size is not None else None
    )
    rgba = color.rgba() if isinstance(color, QColor) else QColor(color).rgba()
    cached = _cached_colored_icon(icon_path, rgba, size_tuple, _active_icon_dprs(dpr))
    return QIcon(cached)


def create_colored_pixmap(
    icon_path: str, color: QColor, target_size: QSize | None = None, dpr: float = 1.0
) -> QPixmap:
    """Loads an SVG file, recolors it with the specified color, and returns it as a QPixmap.
    Cached via LRU cache for performance."""
    if not icon_path:
        return QPixmap()
    size_tuple = (
        (target_size.width(), target_size.height()) if target_size is not None else None
    )
    rgba = color.rgba() if isinstance(color, QColor) else QColor(color).rgba()
    cached = _cached_colored_pixmap(icon_path, rgba, size_tuple, float(dpr))
    return QPixmap(cached)


def clear_icon_cache() -> None:
    """Clears the LRU caches for SVG icons, pixmaps, and composed app icons."""
    _cached_colored_icon.cache_clear()
    _cached_colored_pixmap.cache_clear()
    _build_app_icons.cache_clear()


def adjust_combobox_to_contents(
    combo: QComboBox,
    min_width: int = 150,
    max_width: int = 340,
    padding: int = 58,
) -> int:
    """Dynamically sizes a QComboBox to snugly fit its current items without clipping."""
    combo.ensurePolished()
    fm = combo.fontMetrics()
    max_text_width = max(
        (fm.horizontalAdvance(combo.itemText(i)) for i in range(combo.count())),
        default=0,
    )
    target_width = max(min_width, min(max_width, max_text_width + padding))
    combo.setFixedWidth(target_width)
    return target_width


def _get_main_window() -> QWidget | None:
    """Finds and returns the application's main window if present."""
    for widget in QApplication.topLevelWidgets():
        if isinstance(widget, QMainWindow) or widget.__class__.__name__ == "MainWindow":
            return widget
    for widget in QApplication.topLevelWidgets():
        if widget.isWindow() and not widget.parent():
            return widget
    return None


def _quit_application_cleanly() -> None:
    """Closes top-level windows and requests a clean Qt event-loop exit."""
    for widget in list(QApplication.topLevelWidgets()):
        if Shiboken.isValid(widget):
            widget.close()
    app = QApplication.instance()
    if app is not None:
        app.quit()


def restart_application() -> None:
    """Restarts the application cleanly without bypassing the Qt shutdown lifecycle."""
    logger.info("Restart requested via UI. Relaunching...")
    old_pid = os.getpid()
    is_compiled_build = is_compiled()

    removed_env = _strip_nuitka_env()
    try:
        clean_env = os.environ.copy()
    finally:
        os.environ.update(removed_env)

    if is_compiled_build:
        executable = os.path.abspath(sys.argv[0])
        args = [executable, "--wait-for-pid", str(old_pid)]
    else:
        executable = sys.executable
        script_path = os.path.abspath(sys.argv[0])
        args = [sys.executable, script_path, "--wait-for-pid", str(old_pid)]

    try:
        if IS_WINDOWS:
            logger.info(
                f"Restarting executable at: {executable} (waiting for PID {old_pid})"
            )
            creationflags = (
                (subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.DETACHED_PROCESS)
                if is_compiled_build
                else subprocess.CREATE_NEW_PROCESS_GROUP
            )
            subprocess.Popen(args, creationflags=creationflags, env=clean_env)
        else:
            subprocess.Popen(args, env=clean_env)
    except OSError as e:
        logger.error(f"Failed to restart via subprocess.Popen: {e}")
        main_win = _get_main_window()
        if main_win:
            main_win.show()
            main_win.activateWindow()
            main_win.raise_()
            from PySide6.QtWidgets import QMessageBox

            from ui.i18n.localization_manager import get_localization_manager

            loc = getattr(main_win, "loc_manager", None) or get_localization_manager()
            title = loc.tr("Common.Notify.RestartFailedTitle", "Restart Failed")
            msg = loc.tr(
                "Common.Notify.RestartFailedMsg",
                "Failed to restart application:\n{0}",
            ).format(e)
            QMessageBox.warning(main_win, title, msg)
        return

    _quit_application_cleanly()


def restart_as_admin() -> None:
    """Relaunches YMU elevated via ShellExecute 'runas', then exits the event loop cleanly."""
    logger.info("Requesting restart with Admin privileges...")
    old_pid = os.getpid()

    main_window = _get_main_window()
    if main_window:
        main_window.hide()

    is_compiled_build = is_compiled()
    if is_compiled_build:
        executable = os.path.abspath(sys.argv[0])
        params = subprocess.list2cmdline(["--wait-for-pid", str(old_pid)])
    else:
        executable = sys.executable
        clean_script = os.path.abspath(sys.argv[0])
        params = subprocess.list2cmdline([clean_script, "--wait-for-pid", str(old_pid)])

    logger.info(f"Target executable for Admin restart: {executable}")
    removed_env = _strip_nuitka_env()
    try:
        from core.win32.api import shell32

        result = shell32.ShellExecuteW(None, "runas", executable, params, None, 1)
        res_code = int(result) if result else 0
        logger.info(f"ShellExecute returned code: {res_code}")
    except (OSError, AttributeError) as e:
        logger.error(f"Exception during restart_as_admin: {e}")
        res_code = 0
    finally:
        os.environ.update(removed_env)

    if res_code > 32:
        logger.info("UAC prompt triggered successfully. Exiting.")
        _quit_application_cleanly()
    else:
        logger.error(f"Failed to start as Admin. Error code: {res_code}")
        if main_window:
            main_window.show()
            main_window.activateWindow()
            main_window.raise_()


def refresh_dynamic_property(widget: QWidget, name: str, value: object) -> None:
    """Updates a dynamic QSS property and re-polishes the widget style once."""
    widget.setProperty(name, value)
    style = widget.style()
    style.unpolish(widget)
    style.polish(widget)


FOCUS_VISIBLE_PROPERTY = "focusVisible"
_FOCUS_VISIBLE_WIDGETS = (QAbstractItemView, QComboBox, QTextEdit)
_KEYBOARD_FOCUS_REASONS = frozenset(
    {
        Qt.FocusReason.TabFocusReason,
        Qt.FocusReason.BacktabFocusReason,
        Qt.FocusReason.ShortcutFocusReason,
    }
)
_TRANSIENT_FOCUS_REASONS = frozenset(
    {
        Qt.FocusReason.ActiveWindowFocusReason,
        Qt.FocusReason.PopupFocusReason,
        Qt.FocusReason.MenuBarFocusReason,
    }
)


class FocusStealingFilter(QObject):
    """Manages keyboard vs mouse focus without breaking input cursor positioning or Qt state sync."""

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._keyboard_nav_active = False
        self._focus_epoch = 0

    def _clear_stale_active_focus(self, widget: QWidget, epoch: int) -> None:
        if (
            not Shiboken.isValid(self)
            or not Shiboken.isValid(widget)
            or self._keyboard_nav_active
            or self._focus_epoch != epoch
        ):
            return
        if widget.hasFocus():
            widget.clearFocus()

    def _update_focus_visible(self, widget: QWidget, reason: Qt.FocusReason) -> None:
        """Mirrors CSS :focus-visible for widgets that keep their focus after a click."""
        if (
            not isinstance(widget, _FOCUS_VISIBLE_WIDGETS)
            or widget.window().windowType() == Qt.WindowType.Popup
        ):
            return
        current = widget.property(FOCUS_VISIBLE_PROPERTY)
        if reason in _KEYBOARD_FOCUS_REASONS:
            visible = True
        elif reason == Qt.FocusReason.MouseFocusReason:
            visible = False
        elif reason in _TRANSIENT_FOCUS_REASONS and current is not None:
            return
        else:
            visible = self._keyboard_nav_active
        self._set_focus_visible(widget, visible)

    @staticmethod
    def _set_focus_visible(widget: QWidget, visible: bool) -> None:
        if bool(widget.property(FOCUS_VISIBLE_PROPERTY)) != visible:
            refresh_dynamic_property(widget, FOCUS_VISIBLE_PROPERTY, visible)
        else:
            widget.setProperty(FOCUS_VISIBLE_PROPERTY, visible)

    def _on_mouse_press(self, watched: QWidget) -> None:
        focused = QApplication.focusWidget()
        if focused is None or not Shiboken.isValid(focused):
            return
        if (
            isinstance(focused, QAbstractButton)
            or focused.focusPolicy() == Qt.FocusPolicy.TabFocus
        ):
            focused.clearFocus()
        elif focused is watched or focused.isAncestorOf(watched):
            self._focus_epoch += 1
            if isinstance(focused, _FOCUS_VISIBLE_WIDGETS):
                self._set_focus_visible(focused, False)
        elif watched.window() is focused.window() and (
            # A text field ends its input for another control only: a right click in
            # the field reaches its parents as well, and must keep the selection.
            not isinstance(focused, QLineEdit)
            or watched.focusPolicy() != Qt.FocusPolicy.NoFocus
        ):
            focused.clearFocus()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        try:
            etype = event.type()
            if etype == QEvent.Type.KeyPress and isinstance(event, QKeyEvent):
                if event.key() in _KEYBOARD_NAV_KEYS:
                    self._keyboard_nav_active = True
                    self._focus_epoch += 1
            elif etype == QEvent.Type.MouseButtonPress:
                self._keyboard_nav_active = False
                if isinstance(watched, QWidget):
                    self._on_mouse_press(watched)
            elif (
                etype == QEvent.Type.FocusIn
                and isinstance(watched, QWidget)
                and isinstance(event, QFocusEvent)
            ):
                self._update_focus_visible(watched, event.reason())
                if (
                    event.reason() == Qt.FocusReason.ActiveWindowFocusReason
                    and not self._keyboard_nav_active
                ):
                    epoch = self._focus_epoch
                    QTimer.singleShot(
                        0,
                        watched,
                        lambda w=watched, ep=epoch: self._clear_stale_active_focus(
                            w, ep
                        ),
                    )
                elif event.reason() != Qt.FocusReason.ActiveWindowFocusReason:
                    self._focus_epoch += 1

            return super().eventFilter(watched, event)
        except RuntimeError:
            return False


@contextmanager
def paused_focus_filter(app: QApplication) -> Generator[None]:
    """Detaches the application-wide focus filter during bulk restyling.

    A stylesheet switch sends thousands of events, and passing each one through
    Python adds about 40 % to its duration.
    """
    focus_filter = app.findChild(FocusStealingFilter)
    if focus_filter is None:
        yield
        return
    app.removeEventFilter(focus_filter)
    try:
        yield
    finally:
        app.installEventFilter(focus_filter)


def play_success_sound():
    """Plays an audible confirmation chime if running on Windows."""
    if not IS_WINDOWS:
        return
    try:
        import winsound

        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except (RuntimeError, OSError) as e:
        logger.debug(f"Could not play success sound: {e}")
