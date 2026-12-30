# app_bus.py - Central application event bus for decoupled cross-component communication.
import threading
from collections.abc import Callable

from PySide6.QtCore import QObject, Signal, Slot
from shiboken6 import Shiboken


class AppBus(QObject):
    """Central event coordinator. Eliminates direct window() and cross-page attribute coupling."""

    # Navigation: target page name e.g. "inject", "download", "risks", "settings",
    # or "battleye" for the -nobattleye switch on the settings page
    navigate_requested = Signal(str)

    # Toast notifications: (title, message, icon_type, duration_ms, action_text, action_callback, tag)
    notify_requested = Signal(str, str, str, int, object, object, object)

    # Mode change: active MenuMode
    mode_changed = Signal(object)

    # External change to GTA directory: notifies caches/cards to refresh paths
    gta_dir_changed = Signal()

    # A menu DLL of either edition was downloaded
    dll_downloaded = Signal()

    # Config persistence failure notification marshaled across threads: (key_path, error_msg)
    config_save_failed = Signal(str, str)

    # Request main window close (e.g. auto-close after injection)
    close_requested = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)

    @Slot(str)
    def navigate(self, page_name: str) -> None:
        """Emits navigation request to the target page."""
        self.navigate_requested.emit(page_name)

    @Slot()
    def request_close(self) -> None:
        """Emits a request to close the main window."""
        self.close_requested.emit()

    @Slot(str, str)
    @Slot(str, str, str, int, object, object, object)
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


_bus_lock = threading.Lock()
_shared_app_bus: AppBus | None = None


def get_app_bus(parent: QObject | None = None) -> AppBus:
    """Returns the shared application bus singleton."""
    global _shared_app_bus
    with _bus_lock:
        if _shared_app_bus is None or not Shiboken.isValid(_shared_app_bus):
            _shared_app_bus = AppBus(parent=parent)
        elif (
            parent is not None
            and _shared_app_bus.parent() is None
            and _shared_app_bus.thread() == parent.thread()
        ):
            _shared_app_bus.setParent(parent)
        return _shared_app_bus


def reset_app_bus() -> None:
    """Resets the shared application bus singleton (used in test teardown)."""
    global _shared_app_bus
    with _bus_lock:
        bus = _shared_app_bus
        _shared_app_bus = None
    if bus is not None and Shiboken.isValid(bus):
        bus.setParent(None)
        bus.deleteLater()
