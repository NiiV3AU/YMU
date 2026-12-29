# appearance_card.py - Theme selection, language options, and translation updates card.
from __future__ import annotations

from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QListView,
    QVBoxLayout,
)

from core.paths import icon
from ui.pages.settings.base_card import SettingsCard
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.utils import adjust_combobox_to_contents, restart_application
from ui.widgets.buttons import AnimatedButton, StatefulButton
from ui.widgets.theme_crossfade import ThemeCrossfade

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtGui import QHideEvent
    from PySide6.QtWidgets import (
        QWidget,
    )

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

_THEME_DARK_ID = 0
_THEME_LIGHT_ID = 1


class AppearanceCard(SettingsCard):
    """Settings card managing theme switching and language localization."""

    def __init__(
        self,
        theme_manager: ThemeManager,
        worker_manager: WorkerManager,
        loc_manager: LocalizationManager,
        get_mode: Callable[[], MenuMode],
        app_bus: AppBus | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(
            theme_manager=theme_manager,
            worker_manager=worker_manager,
            loc_manager=loc_manager,
            get_mode=get_mode,
            app_bus=app_bus,
            parent=parent,
        )
        layout = QVBoxLayout(self)

        title = QLabel(self.loc_manager.tr("Settings.Header.Appearance", "Appearance"))
        title.setObjectName("SettingsTitle")

        theme_button_layout = QHBoxLayout()
        self.theme_group = QButtonGroup(self)
        self.theme_group.setExclusive(True)

        self.btn_dark_theme = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Theme.Dark', 'Dark')}",
            theme_manager=self.theme_manager,
            icon_path=icon("moon.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
            color_checked=(DARK_PALETTE.bg_primary, LIGHT_PALETTE.bg_card),
        )
        self.btn_dark_theme.setObjectName("ThemeButton")
        self.btn_dark_theme.setCheckable(True)

        self.btn_light_theme = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Theme.Light', 'Light')}",
            theme_manager=self.theme_manager,
            icon_path=icon("sun.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
            color_checked=(DARK_PALETTE.bg_primary, LIGHT_PALETTE.bg_card),
        )
        self.btn_light_theme.setObjectName("ThemeButton")
        self.btn_light_theme.setCheckable(True)

        self.theme_group.addButton(self.btn_dark_theme, _THEME_DARK_ID)
        self.theme_group.addButton(self.btn_light_theme, _THEME_LIGHT_ID)
        self._sync_theme_buttons()

        self.theme_group.idClicked.connect(self._on_theme_id_clicked)

        theme_button_layout.addWidget(self.btn_dark_theme)
        theme_button_layout.addWidget(self.btn_light_theme)

        lang_layout = QHBoxLayout()
        lang_label = QLabel(self.loc_manager.tr("Settings.Label.Language", "Language"))

        self.lang_combo = QComboBox()
        self.lang_combo.setCursor(Qt.CursorShape.PointingHandCursor)
        self.lang_combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.lang_combo.view().setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        if isinstance(lang_view := self.lang_combo.view(), QListView):
            lang_view.setUniformItemSizes(True)
        self.lang_combo.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.Language",
                "Select application language (requires restart)",
            )
        )

        self._saved_locale = (
            self.loc_manager.config.get_locale() or self.loc_manager.active_locale
        )
        for code in self.loc_manager.get_available_locales():
            display_name = self.loc_manager.get_language_name(code)
            self.lang_combo.addItem(display_name, code)
            if code == self._saved_locale:
                self.lang_combo.setCurrentIndex(self.lang_combo.count() - 1)

        adjust_combobox_to_contents(self.lang_combo, min_width=160)

        self._lang_debounce_timer = QTimer(self)
        self._lang_debounce_timer.setSingleShot(True)
        self._lang_debounce_timer.setInterval(250)
        self._lang_debounce_timer.timeout.connect(self._commit_language_change)

        self.btn_update_lang = AnimatedButton(
            "",
            theme_manager=self.theme_manager,
            icon_path=icon("cloud-download.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        )
        self.btn_update_lang.setObjectName("RefreshButton")
        self.btn_update_lang.setFixedSize(44, 44)
        self.btn_update_lang.setIconSize(QSize(20, 20))
        self.btn_update_lang.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.UpdateLang", "Check for translation updates"
            )
        )

        self.btn_update_lang.clicked.connect(self._on_fetch_lang_clicked)
        self.loc_manager.update_finished.connect(self._on_lang_fetch_finished)
        self.lang_combo.currentIndexChanged.connect(self._on_language_index_changed)

        lang_layout.addWidget(lang_label)
        lang_layout.addStretch()
        lang_layout.addWidget(self.btn_update_lang)
        lang_layout.addSpacing(10)
        lang_layout.addWidget(self.lang_combo)

        layout.addWidget(title)
        layout.addLayout(theme_button_layout)
        layout.addSpacing(10)
        layout.addLayout(lang_layout)

    def focusable_widgets(self) -> list[QWidget]:
        return [
            self.btn_dark_theme,
            self.btn_light_theme,
            self.btn_update_lang,
            self.lang_combo,
        ]

    def _sync_theme_buttons(self) -> None:
        is_light = self.theme_manager.current_theme.lower() == "light"
        with (
            QSignalBlocker(self.btn_dark_theme),
            QSignalBlocker(self.btn_light_theme),
        ):
            self.btn_light_theme.setChecked(is_light)
            self.btn_dark_theme.setChecked(not is_light)

    @Slot(int)
    def _on_theme_id_clicked(self, button_id: int) -> None:
        target = "light" if button_id == _THEME_LIGHT_ID else "dark"
        if target != self.theme_manager.current_theme:
            crossfade = ThemeCrossfade.cover(self.window())
        else:
            crossfade = None
        if not self.theme_manager.apply_theme(target):
            self._sync_theme_buttons()
        if crossfade is not None:
            crossfade.fade_out()
        QTimer.singleShot(0, self, self._update_theme_buttons_icons)

    @Slot()
    def _update_theme_buttons_icons(self) -> None:
        for b in self.theme_group.buttons():
            if isinstance(b, StatefulButton):
                b.updateIcon()

    @Slot()
    def _on_fetch_lang_clicked(self) -> None:
        """Start manual translation download and feedback animation."""
        self.btn_update_lang.setEnabled(False)
        self.btn_update_lang.start_animation(duration=500)
        self.loc_manager.fetch_updates()

    @Slot(bool, str, bool)
    def _on_lang_fetch_finished(
        self, success: bool, message: str, restart_needed: bool
    ) -> None:
        """Callback from LocalizationManager when translation fetch completes."""
        self.btn_update_lang.stop_animation()
        self.btn_update_lang.setEnabled(True)
        if success:
            title = self.loc_manager.tr("Common.Info", "Information")
            if restart_needed:
                msg = self.loc_manager.tr(
                    "Settings.Notify.LangUpdated",
                    "Translations were successfully downloaded.\nRestart YMU to see the updated Language List in Settings.",
                )
                action_text = self.loc_manager.tr("Common.Restart", "Restart Now")
                self.notify(
                    title,
                    msg,
                    icon_type="success",
                    duration=10000,
                    action_text=action_text,
                    action_callback=restart_application,
                )
            else:
                self.notify(title, message, icon_type="success")
        else:
            self.notify(
                self.loc_manager.tr("Common.Error", "Error"), message, icon_type="error"
            )

    @Slot(int)
    def _on_language_index_changed(self, _index: int) -> None:
        self._lang_debounce_timer.start()

    def flush_pending_language_change(self, *, notify: bool = True) -> None:
        """Commits any queued language selection immediately if the debounce timer is running."""
        if self._lang_debounce_timer.isActive():
            self._lang_debounce_timer.stop()
            self._commit_language_change(notify=notify)

    def hideEvent(self, event: QHideEvent) -> None:
        self.flush_pending_language_change(notify=True)
        super().hideEvent(event)

    @Slot()
    def _commit_language_change(self, *, notify: bool = True) -> None:
        index = self.lang_combo.currentIndex()
        if index < 0:
            return
        new_locale_code = str(self.lang_combo.itemData(index) or "")
        if not new_locale_code or new_locale_code == self._saved_locale:
            return

        # Persist target locale for the next startup without half-flipping live RTL direction
        # while UI text remains in the startup language.
        if not self.loc_manager.config.set("locale", new_locale_code):
            prev_idx = self.lang_combo.findData(self._saved_locale)
            if prev_idx >= 0:
                with QSignalBlocker(self.lang_combo):
                    self.lang_combo.setCurrentIndex(prev_idx)
            if notify:
                self.notify(
                    self.loc_manager.tr("Common.Error", "Error"),
                    self.loc_manager.tr(
                        "Settings.Notify.SettingWriteFailed",
                        "Failed to save setting to settings.json.",
                    ),
                    icon_type="error",
                )
            return

        self._saved_locale = new_locale_code
        if not notify:
            return

        msg = self.loc_manager.tr(
            "Settings.Notify.RestartRequired",
            "Please restart YMU to apply the new language.",
        )
        title = self.loc_manager.tr("Settings.Notify.LangTitle", "Language Changed")
        action = self.loc_manager.tr("Common.Restart", "Restart Now")
        self.notify(
            title,
            msg,
            icon_type="info",
            duration=10000,
            action_text=action,
            action_callback=restart_application,
        )
