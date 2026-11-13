# base_card.py - Base class for modular settings cards.
from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFrame, QLabel, QWidget

from core import settings as settings_manager

if TYPE_CHECKING:
    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager
    from ui.widgets.toggle_switch import ToggleSwitch


class SettingsCard(QFrame):
    """Base class for all settings cards.

    Sets objectName to 'CardFrame' so MainWindow._apply_card_shadows()
    automatically applies light-theme drop shadows.
    """

    def __init__(
        self,
        theme_manager: "ThemeManager",
        worker_manager: "WorkerManager",
        loc_manager: "LocalizationManager",
        get_mode: "Callable[[], MenuMode]",
        app_bus: "AppBus | None" = None,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("CardFrame")
        self.theme_manager = theme_manager
        self.worker_manager = worker_manager
        self.loc_manager = loc_manager
        self.get_mode = get_mode
        self.app_bus = app_bus

    def window(self) -> QWidget:
        curr = self.parentWidget()
        while curr is not None:
            if "window" in curr.__dict__:
                win_fn = curr.__dict__["window"]
                return win_fn() if callable(win_fn) else win_fn
            curr = curr.parentWidget()
        return super().window()

    def focusable_widgets(self) -> list[QWidget]:
        """Returns the list of interactive widgets in reading order for tab chaining."""
        return []

    def on_mode_changed(self, mode: "MenuMode") -> None:
        """Invoked when the user toggles between Legacy and Enhanced editions."""

    def _apply_legacy_only_state(
        self,
        is_legacy: bool,
        label: QLabel,
        toggle: "ToggleSwitch",
        base_text: str,
        active_tooltip: str,
    ) -> None:
        """Applies visual locking, ForbiddenCursor, and tooltip state for Legacy-only settings."""
        toggle.setInteractive(is_legacy)
        label.setEnabled(True)

        if not is_legacy:
            legacy_tooltip = self.loc_manager.tr(
                "Settings.Notice.LegacyOnly", "Only available in YimMenu Legacy"
            )
            legacy_badge = self.loc_manager.tr(
                "Settings.Badge.LegacyOnly", "Legacy only"
            )
            label.setText(f"{base_text} ({legacy_badge})")
            label.setProperty("unsupported", "true")
            label.setCursor(Qt.CursorShape.ForbiddenCursor)
            toggle.setToolTip(legacy_tooltip)
            label.setToolTip(legacy_tooltip)
        else:
            label.setText(base_text)
            label.setProperty("unsupported", "false")
            label.setCursor(Qt.CursorShape.ArrowCursor)
            toggle.setToolTip(active_tooltip)
            label.setToolTip(active_tooltip)

        label.style().unpolish(label)
        label.style().polish(label)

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
        """Sends a notification request via AppBus if available, or falls back to parent window."""
        if self.app_bus is not None:
            self.app_bus.notify(
                title,
                message,
                icon_type=icon_type,
                duration=duration,
                action_text=action_text,
                action_callback=action_callback,
                tag=tag,
            )
            return

        win = self.window()
        mgr = getattr(win, "notification_manager", None)
        if mgr is not None and hasattr(mgr, "show"):
            mgr.show(
                title,
                message,
                icon_type=icon_type,
                duration=duration,
                action_text=action_text,
                action_callback=action_callback,
                tag=tag,
            )

    def _write_yim_setting(self, key_path: str, value: Any, toggle: Any = None) -> bool:
        """Persists a setting into the active edition's settings.json file."""
        mode = self.get_mode()
        ok = settings_manager.set_setting(
            key_path,
            value,
            settings_file=mode.settings_file,
            create_if_missing=(mode.key == "legacy"),
        )
        if not ok:
            if (
                toggle is not None
                and hasattr(toggle, "blockSignals")
                and hasattr(toggle, "setChecked")
            ):
                toggle.blockSignals(True)
                toggle.setChecked(not value)
                toggle.blockSignals(False)

            notify_fn = getattr(self, "notify", None) or getattr(self, "_notify", None)
            if mode.key != "legacy":
                msg = self.loc_manager.tr(
                    "Settings.Notify.V2FileMissing",
                    "YimMenuV2 has no settings.json yet.\nInject and run it once, then try again.",
                )
                if notify_fn:
                    notify_fn(
                        self.loc_manager.tr("Common.Info", "Information"),
                        msg,
                        icon_type="info",
                    )
            else:
                msg = self.loc_manager.tr(
                    "Settings.Notify.SettingWriteFailed",
                    "Failed to save setting to settings.json.",
                )
                if notify_fn:
                    notify_fn(
                        self.loc_manager.tr("Common.Error", "Error"),
                        msg,
                        icon_type="error",
                    )
        return ok
