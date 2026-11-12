# page.py - Container orchestrating modular SettingsCard components in a QScrollArea.
from itertools import pairwise
from typing import TYPE_CHECKING, cast

from PySide6.QtCore import Qt, Slot
from PySide6.QtWidgets import (
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core.menu_modes import MenuMode
from ui.app_bus import get_app_bus
from ui.pages.settings.appearance_card import AppearanceCard
from ui.pages.settings.base_card import SettingsCard
from ui.pages.settings.injection_card import InjectionCard
from ui.pages.settings.lua_card import LuaManagerCard
from ui.pages.settings.maintenance_card import MaintenanceCard
from ui.pages.settings.paths_card import PathsCard
from ui.styles.tokens import SPACE_MD

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


class SettingsPage(QWidget):
    """Orchestrates modular settings cards inside a single scrollable viewport."""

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
        self.theme_manager = theme_manager
        self.worker_manager = worker_manager
        self.loc_manager = loc_manager
        self.get_mode = get_mode
        self.app_bus = app_bus or get_app_bus()

        # Build cards
        self.appearance_card = AppearanceCard(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_mode,
            app_bus=self.app_bus,
            parent=self,
        )
        self.lua_card = LuaManagerCard(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_mode,
            app_bus=self.app_bus,
            parent=self,
        )
        self.paths_card = PathsCard(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_mode,
            app_bus=self.app_bus,
            parent=self,
        )
        self.injection_card = InjectionCard(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_mode,
            app_bus=self.app_bus,
            parent=self,
        )
        self.maintenance_card = MaintenanceCard(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_mode,
            app_bus=self.app_bus,
            parent=self,
        )

        self.cards: list[SettingsCard] = [
            self.appearance_card,
            self.lua_card,
            self.paths_card,
            self.injection_card,
            self.maintenance_card,
        ]

        # Layout container
        scroll_content_widget = QWidget()
        scroll_content_widget.setObjectName("ScrollContainer")
        content_layout = QVBoxLayout(scroll_content_widget)
        content_layout.setContentsMargins(SPACE_MD, 20, SPACE_MD, 20)
        content_layout.setSpacing(SPACE_MD)

        for card in self.cards:
            content_layout.addWidget(card)
        content_layout.addStretch()

        self.scroll_area = QScrollArea()
        self.scroll_area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.scroll_area.setHorizontalScrollBarPolicy(
            Qt.ScrollBarPolicy.ScrollBarAlwaysOff
        )
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setWidget(scroll_content_widget)

        page_layout = QVBoxLayout(self)
        page_layout.setContentsMargins(0, 0, 0, 0)
        page_layout.addWidget(self.scroll_area)

        # Connect focus chain automatically across all card boundaries
        tab_chain: list[QWidget] = []
        for card in self.cards:
            tab_chain.extend(card.focusable_widgets())
        for first, second in pairwise(tab_chain):
            self.setTabOrder(first, second)

        # Proxies for 100% backward compatibility with existing tests and callers
        self._setup_compatibility_proxies()

        # Initial load
        self.sync_all_from_disk()

    def _setup_compatibility_proxies(self) -> None:
        # Appearance proxies
        self.btn_dark_theme = self.appearance_card.btn_dark_theme
        self.btn_light_theme = self.appearance_card.btn_light_theme
        self.lang_combo = self.appearance_card.lang_combo
        self.btn_update_lang = self.appearance_card.btn_update_lang
        self.theme_group = self.appearance_card.theme_group

        # Paths proxies
        self.gta_dir_edit = self.paths_card.gta_dir_edit
        self.custom_dll_edit = self.paths_card.custom_dll_edit
        self.btn_browse_gta = self.paths_card.btn_browse_gta
        self.btn_clear_gta = self.paths_card.btn_clear_gta
        self.btn_browse_dll = self.paths_card.btn_browse_dll
        self.btn_clear_dll = self.paths_card.btn_clear_dll
        self.nobattleye_toggle = self.paths_card.nobattleye_toggle
        self.btn_fsl_help = self.paths_card.btn_fsl_help
        self.fsl_status_label = self.paths_card.fsl_status_label
        self.fsl_status_icon = self.paths_card.fsl_status_icon

        # Injection proxies
        self.auto_close_toggle = self.injection_card.auto_close_toggle
        self.sound_feedback_toggle = self.injection_card.sound_feedback_toggle

        # Maintenance proxies
        self.btn_reset_caches = self.maintenance_card.btn_reset_caches
        self.btn_open_log = self.maintenance_card.btn_open_log
        self.debug_console_toggle = self.maintenance_card.debug_console_toggle
        self.btn_open_folder = self.maintenance_card.btn_open_folder
        self.btn_open_ymu_folder = self.maintenance_card.btn_open_ymu_folder
        self.btn_report_bug = self.maintenance_card.btn_report_bug
        self.btn_request_feature = self.maintenance_card.btn_request_feature
        self.btn_check_for_updates = self.maintenance_card.btn_check_for_updates
        self.btn_check_updates = self.maintenance_card.btn_check_for_updates
        self.btn_about = self.maintenance_card.btn_about

        # Lua proxies
        self.auto_reload_toggle = self.lua_card.auto_reload_toggle
        self.btn_enable_all_scripts = self.lua_card.btn_enable_all_scripts
        self.btn_disable_all_scripts = self.lua_card.btn_disable_all_scripts
        self.disabled_scripts_list = self.lua_card.disabled_scripts_list
        self.enabled_scripts_list = self.lua_card.enabled_scripts_list
        self.btn_open_scripts_folder = self.lua_card.btn_open_scripts_folder
        self.btn_discover_luas = self.lua_card.btn_discover_luas
        self.btn_refresh_luas = self.lua_card.btn_refresh_luas

    @property
    def _cached_gta_dir(self) -> dict[str, str | None]:
        return self.paths_card._cached_gta_dir

    def _apply_gta_dir(self, directory: str) -> bool:
        return self.paths_card._apply_gta_dir(directory)

    def _apply_custom_dll(self, file_path: str) -> bool:
        return self.paths_card._apply_custom_dll(file_path)

    def _on_gta_dir_editing_finished(self) -> None:
        self.paths_card._on_gta_dir_editing_finished()

    def _on_custom_dll_editing_finished(self) -> None:
        self.paths_card._on_custom_dll_editing_finished()

    def _refresh_lua_lists(self) -> None:
        self.lua_card._refresh_lua_lists()

    def _write_yim_setting(self, key_path: str, value, toggle=None) -> bool:
        card = getattr(self, "lua_card", None)
        if card is not None and hasattr(card, "_write_yim_setting"):
            return card._write_yim_setting(key_path, value, toggle=toggle)
        return SettingsCard._write_yim_setting(
            cast("SettingsCard", self), key_path, value, toggle=toggle
        )

    def _notify(self, title: str, message: str, **kwargs) -> None:
        if self.app_bus is not None:
            self.app_bus.notify(
                title,
                message,
                icon_type=kwargs.get("icon_type", "info"),
                duration=kwargs.get("duration", 4000),
                action_text=kwargs.get("action_text"),
                action_callback=kwargs.get("action_callback"),
                tag=kwargs.get("tag"),
            )
            return
        win = self.window()
        mgr = getattr(win, "notification_manager", None)
        if mgr is not None and hasattr(mgr, "show"):
            mgr.show(title, message, **kwargs)

    def sync_all_from_disk(self) -> None:
        self.paths_card._update_nobattleye_toggle_state()
        self.maintenance_card.sync_settings_from_disk()
        self.lua_card.sync_settings_from_disk()
        self.lua_card._refresh_lua_lists()

    @Slot(object)
    def on_mode_changed(self, mode: MenuMode) -> None:
        for card in self.cards:
            card.on_mode_changed(mode)
