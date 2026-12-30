# main.py - Application entry point and runtime initialization.
import io
import logging
import os
import platform
import sys
from logging.handlers import RotatingFileHandler
from types import TracebackType
from typing import Any


def _strip_loader_env() -> None:
    """Removes variables that make Qt or OpenSSL load code before importing them."""
    from core.paths import strip_loader_env

    strip_loader_env()


def _maybe_run_elevated_cli() -> None:
    """Executes elevated commandline.txt CLI subcommands before importing Qt."""
    from core.game.commandline import run_elevated_commandline_cli

    cli_exit = run_elevated_commandline_cli(sys.argv[1:])
    if cli_exit is not None:
        sys.exit(cli_exit)


if __name__ == "__main__":
    _maybe_run_elevated_cli()
    _strip_loader_env()

from PySide6.QtCore import QAbstractNativeEventFilter, Qt, QTimer
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QApplication

from core import process_manager
from core.paths import (
    LOCAL_VERSION,
    WINDOW_TITLE,
    YMU_APPDATA_DIR,
    YMU_LOG_FILE_PATH,
    cleanup_old_runtime_dirs,
    ensure_runtime_directories,
    is_compiled,
    migrate_legacy_dll_dir,
    resource_path,
)
from core.worker_manager import WorkerManager
from ui.app_bus import get_app_bus
from ui.i18n.localization_manager import LocalizationManager
from ui.main_window import MainWindow
from ui.styles.theme_manager import ThemeManager
from ui.utils import (
    FocusStealingFilter,
    create_colored_icon,
    restart_application,
    restart_as_admin,
    update_app_icon,
)

IS_WINDOWS = sys.platform == "win32"

# Re-exports for backward compatibility
__all__ = [
    "FocusStealingFilter",
    "MainWindow",
    "cleanup_updater",
    "create_colored_icon",
    "main",
    "restart_application",
    "restart_as_admin",
    "setup_logging",
    "update_app_icon",
]

logger = logging.getLogger(__name__)


def _log_unhandled_exception(
    exc_type: type[BaseException],
    exc: BaseException,
    traceback: TracebackType | None,
) -> None:
    """Records exceptions, including those PySide reports from slots, in the log file.
    The release build has no console, so the default hook would lose them.
    """
    if issubclass(exc_type, KeyboardInterrupt):
        sys.__excepthook__(exc_type, exc, traceback)
        return
    logger.critical("Unhandled exception", exc_info=(exc_type, exc, traceback))


def setup_logging() -> None:
    """Configures application root logger with console and rotating file handlers
    and routes unhandled exceptions to it.
    Safe to call multiple times (idempotent). Does not run at module import time.
    """
    root_logger = logging.getLogger()
    if any(isinstance(h, RotatingFileHandler) for h in root_logger.handlers):
        return

    log_formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)-8s] [%(name)-28s] %(message)s",
        datefmt="%H:%M:%S",
    )

    stream_handler = logging.StreamHandler()
    # The file handler is utf-8; make the console handler tolerate non-ASCII too
    # (e.g. a Cyrillic user name in a logged path) instead of raising on a cp1252
    # console. Guarded because the release build has no console (stream is None).
    if isinstance(stream_handler.stream, io.TextIOWrapper):
        stream_handler.stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    stream_handler.setFormatter(log_formatter)

    file_handler = None
    try:
        os.makedirs(os.path.dirname(YMU_LOG_FILE_PATH), exist_ok=True)
        file_handler = RotatingFileHandler(
            filename=YMU_LOG_FILE_PATH,
            maxBytes=1024 * 1024,
            backupCount=5,
            encoding="utf-8",
        )
        file_handler.setFormatter(log_formatter)
    except OSError:
        pass

    root_logger.setLevel(logging.DEBUG)
    root_logger.addHandler(stream_handler)
    if file_handler:
        root_logger.addHandler(file_handler)
    else:
        logger.warning(
            "Could not initialize file log handler; running with console logging only."
        )
    sys.excepthook = _log_unhandled_exception


def _acquire_single_instance() -> Any:
    """Ensures only a single instance of YMU runs.
    If another instance is active, raises existing window to foreground and exits.
    If restarting, synchronously waits for the previous process to exit first.
    Returns the mutex handle (or None on non-Windows) to keep the lock held.
    """
    if not IS_WINDOWS:
        return None
    from core.win32.process import acquire_single_instance_mutex

    return acquire_single_instance_mutex(WINDOW_TITLE)


def _log_startup_info():
    system_info = {
        "YMU Version": LOCAL_VERSION,
        "Operating System": f"{platform.system()} {platform.release()}",
        "Architecture": platform.architecture()[0],
        "Administrator": process_manager.is_admin(),
        "Working Directory": os.getcwd(),
    }

    logger.info("--- Initializing YMU ---")
    for key, value in system_info.items():
        logger.info(f"{key}: {value}")
    logger.info("--------------------------")


def cleanup_updater():
    updater_path = os.path.join(YMU_APPDATA_DIR, "ymu_self_updater.exe")
    if os.path.exists(updater_path):
        try:
            os.remove(updater_path)
            logger.info(f"Removed old updater: {updater_path}")
        except OSError as e:
            logger.debug(f"Could not remove old updater {updater_path}: {e}")


def cleanup_legacy_ymu_dir():
    """Removes the legacy './ymu' directory left by older versions.
    Requires an ownership sentinel (.ymu-marker); any other folder of that name
    belongs to the user and stays untouched.
    Never executes in dev mode (uncompiled)."""
    if not is_compiled():
        return

    try:
        script_dir = os.path.dirname(os.path.abspath(sys.argv[0]))
        old_ymu_path = os.path.join(script_dir, "ymu")
        if os.path.isdir(old_ymu_path):
            sentinel = os.path.join(old_ymu_path, ".ymu-marker")
            if os.path.isfile(sentinel):
                import shutil

                shutil.rmtree(old_ymu_path)
                logger.info("Legacy folder with ownership marker successfully removed.")
    except OSError as e:
        logger.error(f"Failed to clean up legacy './ymu' folder: {e}")


class _WindowsThemeChangeFilter(QAbstractNativeEventFilter):
    """Forwards OS WM_SETTINGCHANGE ('ImmersiveColorSet') to MainWindow even when colorScheme is set."""

    _WM_SETTINGCHANGE = 0x001A

    def __init__(self, window: MainWindow) -> None:
        super().__init__()
        self._window = window

    def nativeEventFilter(self, eventType: Any, message: Any) -> tuple[bool, int]:
        if IS_WINDOWS and eventType == b"windows_generic_MSG" and message is not None:
            import ctypes.wintypes

            try:
                msg = ctypes.wintypes.MSG.from_address(int(message))
                if (
                    msg.message == self._WM_SETTINGCHANGE
                    and msg.wParam == 0
                    and msg.lParam > 0xFFFF
                    and ctypes.wstring_at(msg.lParam) == "ImmersiveColorSet"
                ):
                    QTimer.singleShot(
                        0, self._window, self._window.on_system_color_scheme_changed
                    )
            except (OSError, ValueError, TypeError):
                pass
        return (False, 0)


def main():
    if __name__ != "__main__":
        _maybe_run_elevated_cli()

    ensure_runtime_directories()
    setup_logging()
    _single_instance_mutex = _acquire_single_instance()
    _log_startup_info()
    migrate_legacy_dll_dir()
    cleanup_old_runtime_dirs()
    cleanup_legacy_ymu_dir()

    app = QApplication(sys.argv)
    app.setOrganizationName("YMU")
    app.setApplicationName("YimMenuUpdater")
    app.setApplicationVersion(LOCAL_VERSION)
    app.setEffectEnabled(Qt.UIEffect.UI_AnimateCombo, False)
    cleanup_updater()
    worker_manager = WorkerManager(app)
    app_bus = get_app_bus(app)
    focus_filter = FocusStealingFilter(app)
    app.installEventFilter(focus_filter)
    font_dir = resource_path(os.path.join("assets", "fonts"))
    if os.path.exists(font_dir):
        for font_file in os.listdir(font_dir):
            if font_file.lower().endswith((".ttf", ".otf", ".ttc")):
                font_path = os.path.join(font_dir, font_file)
                font_id = QFontDatabase.addApplicationFont(font_path)
                if font_id == -1:
                    logger.warning(f"Failed to load application font: {font_file}")
                else:
                    families = QFontDatabase.applicationFontFamilies(font_id)
                    logger.info(f"Loaded application font '{font_file}': {families}")
        if "Rubik" not in QFontDatabase.families():
            logger.warning(
                "Bundled font 'Rubik' could not be loaded; falling back to system default."
            )
    else:
        logger.warning(f"Application font directory not found: {font_dir}")
    asset_path = resource_path(os.path.join("assets", "icons")).replace("\\", "/")
    loc_manager = LocalizationManager(worker_manager=worker_manager)
    app.setLayoutDirection(loc_manager.get_layout_direction())
    theme_manager = ThemeManager(
        app, asset_path=asset_path, is_rtl=loc_manager.is_rtl()
    )
    theme_manager.apply_current_theme()
    window = MainWindow(
        theme_manager=theme_manager,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        app_bus=app_bus,
    )
    app_bus.close_requested.connect(window.close)
    app.styleHints().colorSchemeChanged.connect(window.on_system_color_scheme_changed)
    native_theme_filter = _WindowsThemeChangeFilter(window) if IS_WINDOWS else None
    if native_theme_filter is not None:
        app.installNativeEventFilter(native_theme_filter)
    window.show()
    QTimer.singleShot(0, window, window.finalize_startup_ui)
    exit_code = 0
    try:
        exit_code = app.exec()
    finally:
        if native_theme_filter is not None:
            app.removeNativeEventFilter(native_theme_filter)
        app.removeEventFilter(focus_filter)
        if not worker_manager.cleanup():
            logger.warning(
                "WorkerManager did not finish all background tasks before process exit."
            )
        try:
            from core.http import close_session

            close_session()
        except Exception as e:
            logger.debug(f"Error closing HTTP session: {e}")
        if isinstance(_single_instance_mutex, int) and _single_instance_mutex:
            try:
                from core.win32.handles import WinHandle

                WinHandle(_single_instance_mutex).close()
            except Exception as e:
                logger.debug(f"Error closing single-instance mutex handle: {e}")
        _single_instance_mutex = None
    sys.exit(exit_code)


if __name__ == "__main__":
    main()
