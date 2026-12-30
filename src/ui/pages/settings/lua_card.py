# lua_card.py - Lua script manager card with auto-reload, Model/View lists, and bulk actions.
from __future__ import annotations

import logging
import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
)

from core import lua_manager
from core import settings as settings_manager
from core.maintenance import bulk_toggle_scripts
from core.models import ContextualError, TaskContext
from core.paths import icon
from ui.pages.settings.base_card import SettingsCard
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.utils import open_external_url
from ui.widgets.buttons import AnimatedButton, StatefulButton
from ui.widgets.lua_item import LuaScriptListView, calc_lua_list_height
from ui.widgets.toggle_switch import ToggleSwitch

if TYPE_CHECKING:
    from collections.abc import Callable, Sequence

    from PySide6.QtWidgets import (
        QWidget,
    )

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

logger = logging.getLogger(__name__)

# A toast taller than the window is closed before it becomes visible.
_MAX_NAMES_IN_TOAST = 8


class LuaManagerCard(SettingsCard):
    """Settings card managing Lua script loading, auto-reload, and enabled/disabled states."""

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
        self._refresh_seq = 0
        self._scripts_available = False
        self._refresh_anim_pending = False
        self._refresh_worker_pending = False

        layout = QVBoxLayout(self)

        title = QLabel(self.loc_manager.tr("Settings.Header.Lua", "Lua Settings"))
        title.setObjectName("SettingsTitle")

        auto_reload_layout = QHBoxLayout()
        self.auto_reload_label = QLabel(
            self.loc_manager.tr(
                "Settings.Lua.AutoReload", "Auto-reload changed scripts"
            )
        )
        self.auto_reload_label.setWordWrap(True)
        self.auto_reload_toggle = ToggleSwitch(theme_manager=self.theme_manager)
        tooltip_auto_reload = self.loc_manager.tr(
            "Settings.Lua.Tooltip.AutoReload",
            "Automatically re-apply changes when Lua script files are saved",
        )
        self.auto_reload_toggle.setToolTip(tooltip_auto_reload)
        self.auto_reload_label.setToolTip(tooltip_auto_reload)
        self.auto_reload_toggle.toggled.connect(self._on_auto_reload_toggled)
        self._bind_toggle_focus_label(self.auto_reload_toggle, self.auto_reload_label)

        auto_reload_layout.addWidget(self.auto_reload_label, stretch=1)
        auto_reload_layout.addWidget(self.auto_reload_toggle)

        layout.addWidget(title)
        layout.addLayout(auto_reload_layout)

        self.lua_hint_label = QLabel("")
        self.lua_hint_label.setObjectName("RiskInfoLabel")
        self.lua_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.lua_hint_label.setWordWrap(True)
        self.lua_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lua_hint_label.setVisible(False)
        layout.addWidget(self.lua_hint_label)

        # Lists container (Disabled column | Enabled column)
        lists_container_layout = QHBoxLayout()
        lists_container_layout.setSpacing(16)

        enable_tooltip = self.loc_manager.tr(
            "Settings.Lua.Tooltip.Enable", "Enable selected script(s)"
        )
        disable_tooltip = self.loc_manager.tr(
            "Settings.Lua.Tooltip.Disable", "Disable selected script(s)"
        )

        # 1. Disabled Scripts Column
        disabled_col_layout = QVBoxLayout()
        disabled_col_layout.setSpacing(8)

        disabled_header_layout = QHBoxLayout()
        disabled_header_layout.setContentsMargins(0, 0, 0, 0)
        self.disabled_header_label = QLabel(
            self.loc_manager.tr("Settings.Lua.ListDisabled", "Disabled")
        )
        self.disabled_header_label.setObjectName("DisabledListHeader")

        self.btn_enable_all_scripts = StatefulButton(
            "",
            theme_manager=self.theme_manager,
            icon_path=icon("circle-check.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.accent, LIGHT_PALETTE.accent),
        )
        self.btn_enable_all_scripts.setObjectName("LuaHeaderAction")
        self.btn_enable_all_scripts.setIconSize(QSize(14, 14))
        self.btn_enable_all_scripts.setFixedSize(26, 26)
        self.btn_enable_all_scripts.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.btn_enable_all_scripts.setToolTip(
            self.loc_manager.tr(
                "Settings.Lua.Tooltip.EnableAll",
                "Re-enable all disabled scripts",
            )
        )
        self.btn_enable_all_scripts.clicked.connect(self._on_enable_all_scripts_clicked)

        disabled_header_layout.addWidget(self.disabled_header_label)
        disabled_header_layout.addStretch()
        disabled_header_layout.addWidget(
            self.btn_enable_all_scripts, alignment=Qt.AlignmentFlag.AlignVCenter
        )

        self.disabled_scripts_list = LuaScriptListView(
            direction="enable",
            theme_manager=self.theme_manager,
            action_tooltip=enable_tooltip,
            parent=self,
        )
        self.disabled_scripts_list.actionTriggered.connect(self._enable_single_script)
        self.disabled_scripts_list.batchActionTriggered.connect(
            self._enable_selected_scripts_list
        )

        disabled_col_layout.addLayout(disabled_header_layout)
        disabled_col_layout.addWidget(self.disabled_scripts_list)

        # 2. Enabled Scripts Column
        enabled_col_layout = QVBoxLayout()
        enabled_col_layout.setSpacing(8)

        enabled_header_layout = QHBoxLayout()
        enabled_header_layout.setContentsMargins(0, 0, 0, 0)
        self.enabled_header_label = QLabel(
            self.loc_manager.tr("Settings.Lua.ListEnabled", "Enabled")
        )
        self.enabled_header_label.setObjectName("EnabledListHeader")

        self.btn_disable_all_scripts = StatefulButton(
            "",
            theme_manager=self.theme_manager,
            icon_path=icon("x.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.danger, LIGHT_PALETTE.danger),
        )
        self.btn_disable_all_scripts.setObjectName("LuaHeaderAction")
        self.btn_disable_all_scripts.setIconSize(QSize(14, 14))
        self.btn_disable_all_scripts.setFixedSize(26, 26)
        self.btn_disable_all_scripts.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.btn_disable_all_scripts.setToolTip(
            self.loc_manager.tr(
                "Settings.Lua.Tooltip.DisableAll",
                "Disable all scripts at once (Safe Mode)",
            )
        )
        self.btn_disable_all_scripts.clicked.connect(
            self._on_disable_all_scripts_clicked
        )

        enabled_header_layout.addWidget(self.enabled_header_label)
        enabled_header_layout.addStretch()
        enabled_header_layout.addWidget(
            self.btn_disable_all_scripts, alignment=Qt.AlignmentFlag.AlignVCenter
        )

        self.enabled_scripts_list = LuaScriptListView(
            direction="disable",
            theme_manager=self.theme_manager,
            action_tooltip=disable_tooltip,
            parent=self,
        )
        self.enabled_scripts_list.actionTriggered.connect(self._disable_single_script)
        self.enabled_scripts_list.batchActionTriggered.connect(
            self._disable_selected_scripts_list
        )

        enabled_col_layout.addLayout(enabled_header_layout)
        enabled_col_layout.addWidget(self.enabled_scripts_list)

        lists_container_layout.addLayout(disabled_col_layout, stretch=1)
        lists_container_layout.addLayout(enabled_col_layout, stretch=1)

        link_button_colors = {
            "color_normal": (DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            "color_hover": (DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        }
        footer_layout = QHBoxLayout()
        self.btn_open_scripts_folder = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.OpenScripts', 'Open Scripts Folder')}",
            theme_manager=self.theme_manager,
            icon_path=icon("folder-open.svg"),
            **link_button_colors,
        )
        self.btn_open_scripts_folder.setObjectName("LinkButton")
        self.btn_open_scripts_folder.setIconSize(QSize(20, 20))
        self.btn_open_scripts_folder.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.OpenScripts",
                "Open the folder where your Lua scripts are located",
            )
        )
        self.btn_open_scripts_folder.clicked.connect(
            self._on_open_scripts_folder_clicked
        )

        self.btn_discover_luas = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.DiscoverLua', 'Discover Luas')}",
            theme_manager=self.theme_manager,
            icon_path=icon("external-link.svg"),
            **link_button_colors,
        )
        self.btn_discover_luas.setObjectName("LinkButton")
        self.btn_discover_luas.setIconSize(QSize(20, 20))
        self.btn_discover_luas.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.DiscoverLua",
                "Open the official YimMenu-Lua GitHub organization to find new scripts",
            )
        )
        self.btn_discover_luas.clicked.connect(self._on_discover_luas_clicked)

        self.btn_refresh_luas = AnimatedButton(
            "",
            theme_manager=self.theme_manager,
            icon_path=icon("refresh-cw.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        )
        self.btn_refresh_luas.setObjectName("RefreshButton")
        self.btn_refresh_luas.setIconSize(QSize(20, 20))
        self.btn_refresh_luas.setFixedSize(44, 44)
        self.btn_refresh_luas.setToolTip(
            self.loc_manager.tr("Settings.Lua.Tooltip.Refresh", "Refresh script lists")
        )
        self.btn_refresh_luas.clicked.connect(self._on_refresh_button_clicked)

        self._refresh_enable_timer = QTimer(self)
        self._refresh_enable_timer.setSingleShot(True)
        self._refresh_enable_timer.setInterval(500)
        self._refresh_enable_timer.timeout.connect(self._on_refresh_anim_timeout)

        footer_layout.addWidget(self.btn_open_scripts_folder)
        footer_layout.addStretch()
        footer_layout.addWidget(self.btn_refresh_luas)
        footer_layout.addStretch()
        footer_layout.addWidget(self.btn_discover_luas)

        layout.addSpacing(12)
        layout.addLayout(lists_container_layout)
        layout.addSpacing(10)
        layout.addLayout(footer_layout)

        self._update_list_heights()
        self._update_header_counts(False)

    def focusable_widgets(self) -> list[QWidget]:
        return [
            self.auto_reload_toggle,
            self.btn_enable_all_scripts,
            self.disabled_scripts_list,
            self.btn_disable_all_scripts,
            self.enabled_scripts_list,
            self.btn_open_scripts_folder,
            self.btn_refresh_luas,
            self.btn_discover_luas,
        ]

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() in (
            QEvent.Type.LayoutDirectionChange,
            QEvent.Type.FontChange,
            QEvent.Type.ApplicationFontChange,
        ):
            self._update_list_heights()
            self.disabled_scripts_list.viewport().update()
            self.enabled_scripts_list.viewport().update()

    @Slot(object)
    def on_mode_changed(self, mode: MenuMode) -> None:
        self.sync_settings_from_disk()
        self._refresh_lua_lists(animate=False)

    def sync_settings_from_disk(self) -> None:
        mode = self.get_mode()
        is_legacy = mode.key == "legacy"
        base_text = self.loc_manager.tr(
            "Settings.Lua.AutoReload", "Auto-reload changed scripts"
        )
        active_tooltip = self.loc_manager.tr(
            "Settings.Lua.Tooltip.AutoReload",
            "Automatically re-apply changes when Lua script files are saved",
        )
        self._apply_legacy_only_state(
            is_legacy,
            self.auto_reload_label,
            self.auto_reload_toggle,
            base_text,
            active_tooltip,
        )

        val = is_legacy and settings_manager.get_setting(
            "lua.enable_auto_reload_changed_scripts",
            default=False,
            settings_file=mode.settings_file,
        )
        with QSignalBlocker(self.auto_reload_toggle):
            self.auto_reload_toggle.setChecked(bool(val))

    @Slot(bool)
    def _on_auto_reload_toggled(self, checked: bool) -> None:
        if self.get_mode().key != "legacy":
            return
        self._write_yim_setting(
            "lua.enable_auto_reload_changed_scripts",
            checked,
            toggle=self.auto_reload_toggle,
        )

    def _update_list_heights(self) -> None:
        disabled_count = self.disabled_scripts_list.script_model.rowCount()
        enabled_count = self.enabled_scripts_list.script_model.rowCount()
        row_h = max(
            self.disabled_scripts_list.row_height(),
            self.enabled_scripts_list.row_height(),
        )
        target_height = calc_lua_list_height(
            disabled_count, enabled_count, row_height=row_h
        )
        self.disabled_scripts_list.setFixedHeight(target_height)
        self.enabled_scripts_list.setFixedHeight(target_height)

    def _update_header_counts(self, available: bool) -> None:
        disabled_count = self.disabled_scripts_list.script_model.rowCount()
        enabled_count = self.enabled_scripts_list.script_model.rowCount()
        disabled_base = self.loc_manager.tr("Settings.Lua.ListDisabled", "Disabled")
        enabled_base = self.loc_manager.tr("Settings.Lua.ListEnabled", "Enabled")

        self.disabled_header_label.setText(
            f"{disabled_base} ({disabled_count})" if available else disabled_base
        )
        self.enabled_header_label.setText(
            f"{enabled_base} ({enabled_count})" if available else enabled_base
        )
        self.btn_disable_all_scripts.setEnabled(available and enabled_count > 0)
        self.btn_enable_all_scripts.setEnabled(available and disabled_count > 0)

    @staticmethod
    def _scan_lua_scripts_worker(
        mode_key: str,
        appdata_dir: str,
        scripts_dir: str,
        disabled_scripts_dir: str,
        seq: int,
    ) -> tuple[str, int, bool, list[str], list[str]]:
        available = lua_manager.scripts_available(appdata_dir)
        scripts = (
            lua_manager.get_scripts(scripts_dir, disabled_scripts_dir)
            if available
            else {"enabled": [], "disabled": []}
        )
        return (
            mode_key,
            seq,
            available,
            scripts["disabled"],
            scripts["enabled"],
        )

    @Slot()
    def _on_refresh_button_clicked(self) -> None:
        self._refresh_lua_lists(animate=True)

    @Slot()
    def _on_refresh_anim_timeout(self) -> None:
        self._refresh_anim_pending = False
        self._sync_refresh_button_enabled()

    def _sync_refresh_button_enabled(self) -> None:
        if not self._refresh_anim_pending and not self._refresh_worker_pending:
            self.btn_refresh_luas.setEnabled(True)

    def _refresh_lua_lists(self, *, animate: bool = True) -> None:
        mode = self.get_mode()
        self._refresh_seq += 1
        seq = self._refresh_seq
        self._refresh_worker_pending = True

        if animate:
            self._refresh_anim_pending = True
            self.btn_refresh_luas.start_animation(duration=500)
            self.btn_refresh_luas.setEnabled(False)
            self._refresh_enable_timer.start()

        # Not exclusive: a scan already running may predate the change that asks for
        # this one. The sequence number makes the newest scan win.
        started = self.worker_manager.run_task(
            self._scan_lua_scripts_worker,
            mode.key,
            mode.appdata_dir,
            mode.scripts_dir,
            mode.disabled_scripts_dir,
            seq,
            context=TaskContext(mode_key=mode.key, seq=seq),
            on_finished=self._on_lua_scan_finished,
            on_error=self._on_lua_scan_error,
        )
        if not started:
            self._refresh_worker_pending = False
            self._sync_refresh_button_enabled()

    @Slot(object)
    def _on_lua_scan_finished(
        self, result: tuple[str, int, bool, list[str], list[str]]
    ) -> None:
        mode_key, seq, available, disabled_scripts, enabled_scripts = result
        if seq != self._refresh_seq:
            return
        self._refresh_worker_pending = False
        self._sync_refresh_button_enabled()

        mode = self.get_mode()
        if mode_key != mode.key:
            return

        self._scripts_available = available
        if not available:
            fmt = self.loc_manager.tr(
                "Settings.Lua.NoScriptsDir",
                "The {0} folder hasn't been created yet.\nInject and run YimMenu once to generate it.",
            )
            self.lua_hint_label.setText(fmt.format(mode.display_name))
        self.lua_hint_label.setVisible(not available)
        self.disabled_scripts_list.setEnabled(available)
        self.enabled_scripts_list.setEnabled(available)

        self.disabled_scripts_list.set_scripts(disabled_scripts)
        self.enabled_scripts_list.set_scripts(enabled_scripts)
        self._update_header_counts(available)
        self._update_list_heights()

    @Slot(Exception)
    def _on_lua_scan_error(self, error: Exception) -> None:
        logger.error("Failed to refresh Lua script lists: %s", error)
        if isinstance(error, ContextualError) and error.seq != self._refresh_seq:
            return
        self._refresh_worker_pending = False
        self._sync_refresh_button_enabled()

    def _transfer_script_between_lists(
        self,
        script_name: str,
        from_list: LuaScriptListView,
        to_list: LuaScriptListView,
    ) -> bool:
        """Transfers an item incrementally between models without recreating rows."""
        if to_list.script_model.index_of(script_name) >= 0:
            return False
        if not from_list.script_model.remove_script(script_name):
            return False

        to_list.script_model.add_script(script_name)
        available = self._scripts_available or lua_manager.scripts_available(
            self.get_mode().appdata_dir
        )
        self._update_header_counts(available)
        self._update_list_heights()
        return True

    @staticmethod
    def _move_scripts_worker(
        mode_key: str,
        scripts_dir: str,
        disabled_scripts_dir: str,
        script_names: list[str],
        *,
        enable: bool,
    ) -> tuple[str, bool, list[str], list[str]]:
        move_fn = lua_manager.enable_script if enable else lua_manager.disable_script
        moved: list[str] = []
        failed: list[str] = []
        for name in script_names:
            if move_fn(scripts_dir, disabled_scripts_dir, name):
                moved.append(name)
            else:
                failed.append(name)
        return (mode_key, enable, moved, failed)

    def _start_move_scripts(self, names: Sequence[str], *, enable: bool) -> None:
        clean_names = [name for name in names if name]
        if not clean_names:
            return
        mode = self.get_mode()
        self.worker_manager.run_exclusive(
            f"lua_move_{mode.key}",
            self._move_scripts_worker,
            mode.key,
            mode.scripts_dir,
            mode.disabled_scripts_dir,
            clean_names,
            enable=enable,
            context=TaskContext(mode_key=mode.key),
            on_finished=self._on_move_scripts_finished,
            on_error=self._on_move_scripts_error,
        )

    @Slot(object)
    def _on_move_scripts_finished(
        self, result: tuple[str, bool, list[str], list[str]]
    ) -> None:
        mode_key, enable, moved, failed = result
        if mode_key == self.get_mode().key:
            from_list = (
                self.disabled_scripts_list if enable else self.enabled_scripts_list
            )
            to_list = (
                self.enabled_scripts_list if enable else self.disabled_scripts_list
            )
            # A scan that is still running may show the folders before this move.
            if not failed and len(moved) == 1 and not self._refresh_worker_pending:
                if not self._transfer_script_between_lists(
                    moved[0], from_list, to_list
                ):
                    self._refresh_lua_lists(animate=False)
            else:
                self._refresh_lua_lists(animate=False)

        if failed:
            self._notify_move_failed(failed)

    def _notify_move_failed(self, names: list[str]) -> None:
        shown = ", ".join(names[:_MAX_NAMES_IN_TOAST])
        hidden_count = len(names) - _MAX_NAMES_IN_TOAST
        if hidden_count > 0:
            shown += f" … (+{hidden_count})"
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            self.loc_manager.tr(
                "Settings.Notify.LuaMoveFailed",
                "Could not move script(s):\n{0}",
            ).format(shown),
            icon_type="error",
        )

    @Slot(Exception)
    def _on_move_scripts_error(self, error: Exception) -> None:
        self._refresh_lua_lists(animate=False)
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            str(error),
            icon_type="error",
        )

    @Slot(str)
    def _enable_single_script(self, script_name: str) -> None:
        self._start_move_scripts([script_name], enable=True)

    @Slot(str)
    def _disable_single_script(self, script_name: str) -> None:
        self._start_move_scripts([script_name], enable=False)

    @Slot(list)
    def _enable_selected_scripts_list(self, names: list[str]) -> None:
        self._start_move_scripts(names, enable=True)

    @Slot(list)
    def _disable_selected_scripts_list(self, names: list[str]) -> None:
        self._start_move_scripts(names, enable=False)

    @staticmethod
    def _run_bulk_toggle_scripts(
        mode_key: str, mode: MenuMode, *, disable: bool
    ) -> tuple[str, bool, int, list[str]]:
        moved, failed = bulk_toggle_scripts(mode, disable=disable)
        return (mode_key, disable, moved, failed)

    def _start_bulk_toggle(self, *, disable: bool) -> None:
        mode = self.get_mode()
        mode_key = mode.key
        self.btn_enable_all_scripts.setEnabled(False)
        self.btn_disable_all_scripts.setEnabled(False)
        started = self.worker_manager.run_exclusive(
            f"lua_bulk_{mode_key}",
            self._run_bulk_toggle_scripts,
            mode_key,
            mode,
            disable=disable,
            context=TaskContext(mode_key=mode_key),
            on_finished=self._on_bulk_toggle_finished,
            on_error=self._on_bulk_toggle_error,
        )
        if not started:
            self._refresh_lua_lists(animate=False)

    @Slot(object)
    def _on_bulk_toggle_finished(
        self, result: tuple[str, bool, int, list[str]]
    ) -> None:
        mode_key, disable, moved, failed = result
        if mode_key == self.get_mode().key:
            self._refresh_lua_lists(animate=False)
        if moved > 0:
            if disable:
                msg_key = "Settings.Notify.LuaSafeModeEnabled"
                msg_default = "{0} script(s) moved to disabled (Safe Mode)."
                icon_type = "info"
            else:
                msg_key = "Settings.Notify.LuaSafeModeDisabled"
                msg_default = "{0} script(s) re-enabled."
                icon_type = "success"
            self.notify(
                self.loc_manager.tr("Settings.Header.Lua", "Lua Settings"),
                self.loc_manager.tr(msg_key, msg_default).format(moved),
                icon_type=icon_type,
            )
        if failed:
            self._notify_move_failed(failed)

    @Slot(Exception)
    def _on_bulk_toggle_error(self, error: Exception) -> None:
        self._refresh_lua_lists(animate=False)
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            str(error),
            icon_type="error",
        )

    @Slot()
    def _on_enable_all_scripts_clicked(self) -> None:
        self._start_bulk_toggle(disable=False)

    @Slot()
    def _on_disable_all_scripts_clicked(self) -> None:
        self._start_bulk_toggle(disable=True)

    @Slot()
    def _on_open_scripts_folder_clicked(self) -> None:
        mode = self.get_mode()
        target = mode.scripts_dir
        if not os.path.exists(target):
            target = mode.appdata_dir
        self._open_local_path(target, is_dir=True)

    @Slot()
    def _on_discover_luas_clicked(self) -> None:
        open_external_url("https://github.com/orgs/YimMenu-Lua/repositories")

    def cleanup(self) -> None:
        self.disabled_scripts_list.cleanup()
        self.enabled_scripts_list.cleanup()
