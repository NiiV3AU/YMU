# lua_card.py - Lua script manager card with auto-reload, script lists, and bulk actions.
import contextlib
import logging
import os
import webbrowser
from typing import TYPE_CHECKING

from PySide6.QtCore import QEvent, QMetaMethod, QObject, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QKeyEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QVBoxLayout,
    QWidget,
)

from core import lua_manager
from core import settings as settings_manager
from core.maintenance import bulk_toggle_scripts
from core.paths import resource_path
from ui.pages.settings.base_card import SettingsCard
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.widgets.buttons import AnimatedButton, StatefulButton
from ui.widgets.lua_item import LuaScriptItemWidget
from ui.widgets.toggle_switch import ToggleSwitch

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

LUA_ROW_HEIGHT = 30
LUA_LIST_FRAME_OVERHEAD = 6
LUA_LIST_MIN_ROWS = 3
LUA_LIST_MAX_ROWS = 7

logger = logging.getLogger(__name__)


class LuaManagerCard(SettingsCard):
    """Settings card managing Lua script loading, auto-reload, and enabled/disabled states."""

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
        self.auto_reload_toggle.focusChanged.connect(self._on_toggle_focus_changed)

        auto_reload_layout.addWidget(self.auto_reload_label, stretch=1)
        auto_reload_layout.addWidget(self.auto_reload_toggle)

        layout.addWidget(title)
        layout.addLayout(auto_reload_layout)

        self.lua_hint_label = QLabel("")
        self.lua_hint_label.setObjectName("RiskInfoLabel")
        self.lua_hint_label.setWordWrap(True)
        self.lua_hint_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.lua_hint_label.setVisible(False)
        layout.addWidget(self.lua_hint_label)

        # Lists container (Disabled column | Enabled column)
        lists_container_layout = QHBoxLayout()
        lists_container_layout.setSpacing(16)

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
            icon_path=resource_path(
                os.path.join("assets", "icons", "circle-check.svg")
            ),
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

        self.disabled_scripts_list = QListWidget()
        self.disabled_scripts_list.setFixedHeight(96)
        self.disabled_scripts_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.disabled_scripts_list.installEventFilter(self)
        self.disabled_scripts_list.itemDoubleClicked.connect(
            self._on_disabled_item_double_clicked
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
            icon_path=resource_path(os.path.join("assets", "icons", "x.svg")),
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

        self.enabled_scripts_list = QListWidget()
        self.enabled_scripts_list.setFixedHeight(96)
        self.enabled_scripts_list.setSelectionMode(
            QAbstractItemView.SelectionMode.ExtendedSelection
        )
        self.enabled_scripts_list.installEventFilter(self)
        self.enabled_scripts_list.itemDoubleClicked.connect(
            self._on_enabled_item_double_clicked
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
            icon_path=resource_path(os.path.join("assets", "icons", "folder-open.svg")),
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
            icon_path=resource_path(
                os.path.join("assets", "icons", "external-link.svg")
            ),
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
            icon_path=resource_path(os.path.join("assets", "icons", "refresh-cw.svg")),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        )
        self.btn_refresh_luas.setObjectName("RefreshButton")
        self.btn_refresh_luas.setIconSize(QSize(20, 20))
        self.btn_refresh_luas.setFixedSize(44, 44)
        self.btn_refresh_luas.setToolTip(
            self.loc_manager.tr("Settings.Lua.Tooltip.Refresh", "Refresh script lists")
        )
        self.btn_refresh_luas.clicked.connect(self._refresh_lua_lists)

        self._refresh_enable_timer = QTimer(self)
        self._refresh_enable_timer.setSingleShot(True)
        self._refresh_enable_timer.setInterval(500)
        self._refresh_enable_timer.timeout.connect(self._enable_btn_refresh_luas)

        footer_layout.addWidget(self.btn_open_scripts_folder)
        footer_layout.addStretch()
        footer_layout.addWidget(self.btn_refresh_luas)
        footer_layout.addStretch()
        footer_layout.addWidget(self.btn_discover_luas)

        layout.addSpacing(12)
        layout.addLayout(lists_container_layout)
        layout.addSpacing(10)
        layout.addLayout(footer_layout)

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
        if event.type() == QEvent.Type.LayoutDirectionChange:
            self._refresh_lua_lists()

    def on_mode_changed(self, mode: "MenuMode") -> None:
        self.sync_settings_from_disk()
        self._refresh_lua_lists()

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
        self.auto_reload_toggle.blockSignals(True)
        self.auto_reload_toggle.setChecked(bool(val))
        self.auto_reload_toggle.blockSignals(False)

    @Slot(bool)
    def _on_toggle_focus_changed(self, has_focus: bool) -> None:
        self.auto_reload_label.setProperty(
            "toggle_focused", "true" if has_focus else "false"
        )
        self.auto_reload_label.style().unpolish(self.auto_reload_label)
        self.auto_reload_label.style().polish(self.auto_reload_label)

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
        disabled_count = self.disabled_scripts_list.count()
        enabled_count = self.enabled_scripts_list.count()
        visible_rows = min(
            LUA_LIST_MAX_ROWS,
            max(LUA_LIST_MIN_ROWS, disabled_count, enabled_count),
        )
        target_height = (visible_rows * LUA_ROW_HEIGHT) + LUA_LIST_FRAME_OVERHEAD
        self.disabled_scripts_list.setFixedHeight(target_height)
        self.enabled_scripts_list.setFixedHeight(target_height)

    def _update_header_counts(self, available: bool) -> None:
        disabled_count = self.disabled_scripts_list.count()
        enabled_count = self.enabled_scripts_list.count()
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

    @Slot()
    def _refresh_lua_lists(self) -> None:
        self.btn_refresh_luas.start_animation(duration=500)
        self.btn_refresh_luas.setEnabled(False)

        try:
            for lst in (self.disabled_scripts_list, self.enabled_scripts_list):
                for i in range(lst.count()):
                    item = lst.item(i)
                    w = lst.itemWidget(item)
                    if isinstance(w, LuaScriptItemWidget):
                        with contextlib.suppress(RuntimeError, TypeError):
                            w.actionClicked.disconnect()
                        w.cleanup()
                    if w is not None:
                        lst.removeItemWidget(item)
                        w.deleteLater()
                lst.clear()

            mode = self.get_mode()
            available = lua_manager.scripts_available(mode.appdata_dir)
            if not available:
                fmt = self.loc_manager.tr(
                    "Settings.Lua.NoScriptsDir",
                    "No {0} folder found yet.\nInject and run it once to create it.",
                )
                self.lua_hint_label.setText(fmt.format(mode.display_name))
            self.lua_hint_label.setVisible(not available)
            self.disabled_scripts_list.setEnabled(available)
            self.enabled_scripts_list.setEnabled(available)

            scripts = (
                lua_manager.get_scripts(mode.scripts_dir, mode.disabled_scripts_dir)
                if available
                else {"enabled": [], "disabled": []}
            )

            is_rtl = (
                self.isRightToLeft()
                or getattr(self.theme_manager, "is_rtl", False)
                or (self.loc_manager is not None and self.loc_manager.is_rtl())
            )

            enable_tooltip = self.loc_manager.tr(
                "Settings.Lua.Tooltip.Enable", "Enable selected script(s)"
            )
            disable_tooltip = self.loc_manager.tr(
                "Settings.Lua.Tooltip.Disable", "Disable selected script(s)"
            )

            for script_name in scripts["disabled"]:
                self._add_script_row(
                    self.disabled_scripts_list,
                    script_name,
                    direction="enable",
                    tooltip=enable_tooltip,
                    is_rtl=is_rtl,
                )

            for script_name in scripts["enabled"]:
                self._add_script_row(
                    self.enabled_scripts_list,
                    script_name,
                    direction="disable",
                    tooltip=disable_tooltip,
                    is_rtl=is_rtl,
                )

            self._update_header_counts(available)
            self._update_list_heights()
        except Exception:
            logger.exception("Failed to refresh Lua script lists")
        finally:
            self._refresh_enable_timer.start()

    @Slot()
    def _enable_btn_refresh_luas(self) -> None:
        self.btn_refresh_luas.setEnabled(True)

    def _add_script_row(
        self,
        lst: QListWidget,
        script_name: str,
        direction: str,
        tooltip: str,
        is_rtl: bool,
        insert_sorted: bool = False,
    ) -> None:
        item = QListWidgetItem()
        item.setData(Qt.ItemDataRole.UserRole, script_name)
        item.setSizeHint(QSize(0, LUA_ROW_HEIGHT))
        widget = LuaScriptItemWidget(
            script_name=script_name,
            direction=direction,
            theme_manager=self.theme_manager,
            parent=lst,
            item=item,
            is_rtl=is_rtl,
            tooltip=tooltip,
        )
        if direction == "enable":
            widget.actionClicked.connect(self._enable_single_script)
        else:
            widget.actionClicked.connect(self._disable_single_script)

        if insert_sorted:
            target_idx = lst.count()
            target_name_lower = script_name.lower()
            for row in range(lst.count()):
                existing_item = lst.item(row)
                existing_name = self._get_item_script_name(existing_item)
                if target_name_lower < existing_name.lower():
                    target_idx = row
                    break
            lst.insertItem(target_idx, item)
        else:
            lst.addItem(item)
        lst.setItemWidget(item, widget)

    def _get_item_script_name(self, item: QListWidgetItem | None) -> str:
        if not item:
            return ""
        name = item.data(Qt.ItemDataRole.UserRole)
        return str(name) if name else ""

    @Slot(QListWidgetItem)
    def _on_disabled_item_double_clicked(self, item: QListWidgetItem) -> None:
        name = self._get_item_script_name(item)
        if name:
            self._enable_single_script(name)

    @Slot(QListWidgetItem)
    def _on_enabled_item_double_clicked(self, item: QListWidgetItem) -> None:
        name = self._get_item_script_name(item)
        if name:
            self._disable_single_script(name)

    def _transfer_script_between_lists(
        self,
        script_name: str,
        from_list: QListWidget,
        to_list: QListWidget,
        new_direction: str,
    ) -> bool:
        """Transfers an item incrementally between lists without full reconstruction."""
        for row in range(to_list.count()):
            existing = to_list.item(row)
            if self._get_item_script_name(existing).lower() == script_name.lower():
                return False

        found_row = -1
        for row in range(from_list.count()):
            it = from_list.item(row)
            if self._get_item_script_name(it) == script_name:
                found_row = row
                break

        if found_row < 0:
            return False

        item = from_list.item(found_row)
        old_widget = from_list.itemWidget(item)
        if isinstance(old_widget, LuaScriptItemWidget):
            action_sig = QMetaMethod.fromSignal(old_widget.actionClicked)
            if old_widget.isSignalConnected(action_sig):
                with contextlib.suppress(RuntimeError, TypeError):
                    old_widget.actionClicked.disconnect()
            old_widget.cleanup()
        if old_widget is not None:
            from_list.removeItemWidget(item)
            old_widget.deleteLater()
        from_list.takeItem(found_row)

        is_rtl = (
            self.isRightToLeft()
            or getattr(self.theme_manager, "is_rtl", False)
            or (self.loc_manager is not None and self.loc_manager.is_rtl())
        )
        tooltip = (
            self.loc_manager.tr(
                "Settings.Lua.Tooltip.Disable", "Disable selected script(s)"
            )
            if new_direction == "disable"
            else self.loc_manager.tr(
                "Settings.Lua.Tooltip.Enable", "Enable selected script(s)"
            )
        )

        self._add_script_row(
            to_list,
            script_name,
            new_direction,
            tooltip,
            is_rtl,
            insert_sorted=True,
        )
        mode = self.get_mode()
        available = lua_manager.scripts_available(mode.appdata_dir)
        self._update_header_counts(available)
        self._update_list_heights()
        return True

    @Slot(str)
    def _enable_single_script(self, script_name: str) -> None:
        if not script_name:
            return
        mode = self.get_mode()
        ok = lua_manager.enable_script(
            mode.scripts_dir, mode.disabled_scripts_dir, script_name
        )
        if ok:
            if not self._transfer_script_between_lists(
                script_name,
                self.disabled_scripts_list,
                self.enabled_scripts_list,
                "disable",
            ):
                self._refresh_lua_lists()
        else:
            self._refresh_lua_lists()

    @Slot(str)
    def _disable_single_script(self, script_name: str) -> None:
        if not script_name:
            return
        mode = self.get_mode()
        ok = lua_manager.disable_script(
            mode.scripts_dir, mode.disabled_scripts_dir, script_name
        )
        if ok:
            if not self._transfer_script_between_lists(
                script_name,
                self.enabled_scripts_list,
                self.disabled_scripts_list,
                "enable",
            ):
                self._refresh_lua_lists()
        else:
            self._refresh_lua_lists()

    @staticmethod
    def _run_bulk_toggle_scripts(
        mode_key: str, mode: "MenuMode", *, disable: bool
    ) -> tuple[str, bool, int]:
        moved = bulk_toggle_scripts(mode, disable=disable)
        return (mode_key, disable, moved)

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
            on_finished=self._on_bulk_toggle_finished,
            on_error=self._on_bulk_toggle_error,
        )
        if not started:
            self._refresh_lua_lists()

    @Slot(object)
    def _on_bulk_toggle_finished(self, result: tuple[str, bool, int]) -> None:
        mode_key, disable, moved = result
        if mode_key == self.get_mode().key:
            self._refresh_lua_lists()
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

    @Slot(Exception)
    def _on_bulk_toggle_error(self, error: Exception) -> None:
        self._refresh_lua_lists()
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

    def _enable_selected_scripts(self) -> None:
        selected_items = self.disabled_scripts_list.selectedItems()
        if not selected_items and self.disabled_scripts_list.currentItem():
            selected_items = [self.disabled_scripts_list.currentItem()]
        if not selected_items:
            return

        mode = self.get_mode()
        names = [
            self._get_item_script_name(it)
            for it in selected_items
            if self._get_item_script_name(it)
        ]
        for name in names:
            lua_manager.enable_script(mode.scripts_dir, mode.disabled_scripts_dir, name)
        self._refresh_lua_lists()

    def _disable_selected_scripts(self) -> None:
        selected_items = self.enabled_scripts_list.selectedItems()
        if not selected_items and self.enabled_scripts_list.currentItem():
            selected_items = [self.enabled_scripts_list.currentItem()]
        if not selected_items:
            return

        mode = self.get_mode()
        names = [
            self._get_item_script_name(it)
            for it in selected_items
            if self._get_item_script_name(it)
        ]
        for name in names:
            lua_manager.disable_script(
                mode.scripts_dir, mode.disabled_scripts_dir, name
            )
        self._refresh_lua_lists()

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        if (
            event.type() == QEvent.Type.KeyPress
            and isinstance(event, QKeyEvent)
            and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space)
        ):
            if watched == self.disabled_scripts_list:
                self._enable_selected_scripts()
                return True
            if watched == self.enabled_scripts_list:
                self._disable_selected_scripts()
                return True
        return super().eventFilter(watched, event)

    @Slot()
    def _on_open_scripts_folder_clicked(self) -> None:
        mode = self.get_mode()
        target = mode.scripts_dir
        if not os.path.exists(target):
            target = mode.appdata_dir
        if os.path.isdir(target):
            try:
                os.startfile(target)
            except OSError as e:
                self.notify(
                    self.loc_manager.tr("Common.Error", "Error"),
                    self.loc_manager.tr(
                        "Settings.Notify.OpenFolderFailed",
                        "Could not open folder:\n{0}",
                    ).format(e),
                    icon_type="error",
                )
        else:
            self.notify(
                self.loc_manager.tr("Common.Info", "Information"),
                self.loc_manager.tr(
                    "Settings.Notify.FolderMissing",
                    "Folder does not exist yet:\n{0}",
                ).format(target),
            )

    @Slot()
    def _on_discover_luas_clicked(self) -> None:
        webbrowser.open("https://github.com/orgs/YimMenu-Lua/repositories")
