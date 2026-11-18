# base_card.py - Base class for modular settings cards.
from __future__ import annotations

import os
from typing import TYPE_CHECKING, Any

from PySide6.QtCore import QSignalBlocker, Qt, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QFrame

from core import settings as settings_manager
from ui.app_bus import get_app_bus

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import QLabel, QWidget

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager
    from ui.widgets.toggle_switch import ToggleSwitch


class SettingsCard(QFrame):
    """Base class for all settings cards."""

    def __init__(
        self,
        theme_manager: ThemeManager,
        worker_manager: WorkerManager,
        loc_manager: LocalizationManager,
        get_mode: Callable[[], MenuMode],
        app_bus: AppBus | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("CardFrame")
        self.theme_manager = theme_manager
        self.worker_manager = worker_manager
        self.loc_manager = loc_manager
        self.get_mode = get_mode
        self.app_bus = app_bus or get_app_bus()
        self._focus_labels: dict[int, QLabel] = {}

    def focusable_widgets(self) -> list[QWidget]:
        """Returns the list of interactive widgets in reading order for tab chaining."""
        return []

    @Slot(object)
    def on_mode_changed(self, mode: MenuMode) -> None:
        """Invoked when the user toggles between Legacy and Enhanced editions."""

    @staticmethod
    def _refresh_dynamic_property(widget: QWidget, prop_name: str, value: str) -> None:
        """Updates a dynamic QSS property and re-polishes the widget style once."""
        widget.setProperty(prop_name, value)
        style = widget.style()
        style.unpolish(widget)
        style.polish(widget)

    def _bind_toggle_focus_label(self, toggle: ToggleSwitch, label: QLabel) -> None:
        """Highlights `label` via dynamic QSS property whenever `toggle` holds focus."""
        self._focus_labels[id(toggle)] = label
        toggle.focusChanged.connect(self._on_bound_toggle_focus_changed)

    @Slot(bool)
    def _on_bound_toggle_focus_changed(self, has_focus: bool) -> None:
        sender = self.sender()
        if sender is None:
            return
        label = self._focus_labels.get(id(sender))
        if label is not None:
            self._refresh_dynamic_property(
                label, "toggle_focused", "true" if has_focus else "false"
            )

    def _apply_legacy_only_state(
        self,
        is_legacy: bool,
        label: QLabel,
        toggle: ToggleSwitch,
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
            label.setCursor(Qt.CursorShape.ForbiddenCursor)
            toggle.setToolTip(legacy_tooltip)
            label.setToolTip(legacy_tooltip)
            unsupported_val = "true"
        else:
            label.setText(base_text)
            label.setCursor(Qt.CursorShape.ArrowCursor)
            toggle.setToolTip(active_tooltip)
            label.setToolTip(active_tooltip)
            unsupported_val = "false"

        self._refresh_dynamic_property(label, "unsupported", unsupported_val)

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
        """Publishes a notification through the decoupled AppBus."""
        self.app_bus.notify(
            title,
            message,
            icon_type=icon_type,
            duration=duration,
            action_text=action_text,
            action_callback=action_callback,
            tag=tag,
        )

    def _open_local_path(self, path: str, *, is_dir: bool = True) -> None:
        """Opens a local directory or file with QDesktopServices and reports missing/error states."""
        exists = os.path.isdir(path) if is_dir else os.path.isfile(path)
        if not exists:
            msg_key = (
                "Settings.Notify.FolderMissing"
                if is_dir
                else "Settings.Notify.FileMissing"
            )
            msg_default = (
                "Folder does not exist yet:\n{0}"
                if is_dir
                else "File does not exist yet:\n{0}"
            )
            self.notify(
                self.loc_manager.tr("Common.Info", "Information"),
                self.loc_manager.tr(msg_key, msg_default).format(path),
            )
            return

        if not QDesktopServices.openUrl(QUrl.fromLocalFile(path)):
            err_key = (
                "Settings.Notify.OpenFolderFailed"
                if is_dir
                else "Settings.Paths.OpenLogFailed"
            )
            err_default = (
                "Could not open folder:\n{0}"
                if is_dir
                else "Could not open log file:\n{0}"
            )
            self.notify(
                self.loc_manager.tr("Common.Error", "Error"),
                self.loc_manager.tr(err_key, err_default).format(path),
                icon_type="error",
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
            if toggle is not None and hasattr(toggle, "setChecked"):
                with QSignalBlocker(toggle):
                    toggle.setChecked(not value)

            if mode.key != "legacy":
                msg = self.loc_manager.tr(
                    "Settings.Notify.V2FileMissing",
                    "YimMenuV2 has no settings.json yet.\nInject and run it once, then try again.",
                )
                self.notify(
                    self.loc_manager.tr("Common.Info", "Information"),
                    msg,
                    icon_type="info",
                )
            else:
                msg = self.loc_manager.tr(
                    "Settings.Notify.SettingWriteFailed",
                    "Failed to save setting to settings.json.",
                )
                self.notify(
                    self.loc_manager.tr("Common.Error", "Error"),
                    msg,
                    icon_type="error",
                )
        return ok
