# injection_card.py - Auto-close and sound feedback preferences card.
from typing import TYPE_CHECKING

from PySide6.QtCore import Slot
from PySide6.QtWidgets import QHBoxLayout, QLabel, QVBoxLayout, QWidget

from core.config import get_config
from ui.pages.settings.base_card import SettingsCard
from ui.widgets.toggle_switch import ToggleSwitch

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


class InjectionCard(SettingsCard):
    """Settings card managing post-injection preferences like auto-close and sound feedback."""

    def __init__(
        self,
        theme_manager: "ThemeManager",
        worker_manager: "WorkerManager",
        loc_manager: "LocalizationManager",
        get_mode: "Callable[[], MenuMode]",
        app_bus: "AppBus | None" = None,
        parent: QWidget | None = None,
    ):
        super().__init__(
            theme_manager=theme_manager,
            worker_manager=worker_manager,
            loc_manager=loc_manager,
            get_mode=get_mode,
            app_bus=app_bus,
            parent=parent,
        )
        layout = QVBoxLayout(self)

        title = QLabel(self.loc_manager.tr("Settings.Header.Injection", "Injection"))
        title.setObjectName("SettingsTitle")

        auto_close_row = QHBoxLayout()
        self.auto_close_label = QLabel(
            self.loc_manager.tr(
                "Settings.Inject.AutoClose", "Auto-Close after Injection"
            )
        )
        self.auto_close_label.setWordWrap(True)
        self.auto_close_toggle = ToggleSwitch(theme_manager=self.theme_manager)
        self.auto_close_toggle.setToolTip(
            self.loc_manager.tr(
                "Settings.Inject.Tooltip.AutoClose",
                "Automatically close YMU once the DLL has been injected into the game",
            )
        )
        self.auto_close_toggle.setChecked(get_config().get_auto_close())
        self.auto_close_toggle.toggled.connect(self._on_auto_close_toggled)
        self.auto_close_toggle.focusChanged.connect(self._on_toggle_focus_changed)

        auto_close_row.addWidget(self.auto_close_label, stretch=1)
        auto_close_row.addWidget(self.auto_close_toggle)

        sound_feedback_row = QHBoxLayout()
        self.sound_feedback_label = QLabel(
            self.loc_manager.tr(
                "Settings.Inject.SoundFeedback", "Sound Feedback on Success"
            )
        )
        self.sound_feedback_label.setWordWrap(True)
        self.sound_feedback_toggle = ToggleSwitch(theme_manager=self.theme_manager)
        self.sound_feedback_toggle.setToolTip(
            self.loc_manager.tr(
                "Settings.Inject.Tooltip.SoundFeedback",
                "Play an audible confirmation chime when injection or download completes successfully",
            )
        )
        self.sound_feedback_toggle.setChecked(get_config().get_sound_feedback())
        self.sound_feedback_toggle.toggled.connect(self._on_sound_feedback_toggled)
        self.sound_feedback_toggle.focusChanged.connect(self._on_toggle_focus_changed)

        sound_feedback_row.addWidget(self.sound_feedback_label, stretch=1)
        sound_feedback_row.addWidget(self.sound_feedback_toggle)

        layout.addWidget(title)
        layout.addLayout(auto_close_row)
        layout.addLayout(sound_feedback_row)

    def focusable_widgets(self) -> list[QWidget]:
        return [
            self.auto_close_toggle,
            self.sound_feedback_toggle,
        ]

    @Slot(bool)
    def _on_toggle_focus_changed(self, has_focus: bool) -> None:
        sender = self.sender()
        label = (
            self.auto_close_label
            if sender is self.auto_close_toggle
            else self.sound_feedback_label
        )
        label.setProperty("toggle_focused", "true" if has_focus else "false")
        label.style().unpolish(label)
        label.style().polish(label)

    @Slot(bool)
    def _on_auto_close_toggled(self, checked: bool) -> None:
        get_config().set("inject.auto_close", checked)

    @Slot(bool)
    def _on_sound_feedback_toggled(self, checked: bool) -> None:
        get_config().set("inject.sound_feedback", checked)
