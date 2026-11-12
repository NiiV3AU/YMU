# app_bus.py - Central application event bus for decoupled cross-component communication.
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal


class AppBus(QObject):
    """Central event coordinator. Eliminates direct window() and cross-page attribute coupling."""

    # Navigation: target page name e.g. "inject", "download", "risks", "settings"
    navigate_requested = Signal(str)

    # Toast notifications: (title, message, icon_type, duration_ms, action_text, action_callback, tag)
    notify_requested = Signal(str, str, str, int, object, object, object)

    # Mode change: active MenuMode
    mode_changed = Signal(object)

    # External change to GTA directory: notifies caches/cards to refresh paths
    gta_dir_changed = Signal()

    # Config persistence failure notification marshaled across threads: (key_path, error_msg)
    config_save_failed = Signal(str, str)

    def navigate(self, page_name: str) -> None:
        """Emits navigation request to the target page."""
        self.navigate_requested.emit(page_name)

    def notify(
        self,
        title: str,
        message: str,
        icon_type: str = "info",
        duration: int = 4000,
        action_text: str | None = None,
        action_callback: Callable[[], None] | None = None,
        tag: str | None = None,
    ) -> None:
        """Emits a request to display a notification."""
        self.notify_requested.emit(
            title, message, icon_type, duration, action_text, action_callback, tag
        )


_shared_app_bus: AppBus | None = None


def get_app_bus() -> AppBus:
    """Returns the shared application bus singleton."""
    global _shared_app_bus
    if _shared_app_bus is None:
        _shared_app_bus = AppBus()
    return _shared_app_bus


def reset_app_bus() -> None:
    """Resets the shared application bus singleton (used in test teardown)."""
    global _shared_app_bus
    _shared_app_bus = None
