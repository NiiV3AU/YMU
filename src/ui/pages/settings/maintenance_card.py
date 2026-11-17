# maintenance_card.py - Cache reset, log viewer, debug console, and diagnostic links card.
import os
import webbrowser
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, QTimer, Slot
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from core import settings as settings_manager
from core import update_checker
from core.maintenance import clear_menu_caches
from core.paths import YMU_APPDATA_DIR, resource_path
from ui.pages.settings.base_card import SettingsCard
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.widgets.buttons import AnimatedButton, StatefulButton
from ui.widgets.dialogs import AboutDialog
from ui.widgets.toggle_switch import ToggleSwitch

if TYPE_CHECKING:
    from collections.abc import Callable

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager


class MaintenanceCard(SettingsCard):
    """Settings card managing pointer cache clearance, log inspection, and diagnostics."""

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
        layout.setSpacing(12)

        title = QLabel(
            self.loc_manager.tr("Settings.Header.Maintenance", "Maintenance")
        )
        title.setObjectName("SettingsTitle")
        layout.addWidget(title)

        link_button_colors = {
            "color_normal": (DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            "color_hover": (DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        }

        self.btn_reset_caches = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.ResetCaches', 'Clear Pointer Caches')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(
                os.path.join("assets", "icons", "database-zap.svg")
            ),
            **link_button_colors,
        )
        self.btn_reset_caches.setObjectName("LinkButton")
        self.btn_reset_caches.setIconSize(QSize(20, 20))
        self.btn_reset_caches.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.ResetCaches",
                "Deletes cached binary offsets. Recommended after game updates if the menu crashes on launch.",
            )
        )
        self.btn_reset_caches.clicked.connect(self._on_reset_caches_clicked)

        self.btn_open_log = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.OpenLog', 'Open YimMenu Log')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(os.path.join("assets", "icons", "file-text.svg")),
            **link_button_colors,
        )
        self.btn_open_log.setObjectName("LinkButton")
        self.btn_open_log.setIconSize(QSize(20, 20))
        self.btn_open_log.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.OpenLog",
                "Open the active edition's cout.log in your text editor",
            )
        )
        self.btn_open_log.clicked.connect(self._on_open_log_clicked)

        layout.addWidget(self.btn_reset_caches)
        layout.addWidget(self.btn_open_log)

        # Debug console toggle row
        debug_console_layout = QHBoxLayout()
        self.debug_console_label = QLabel(
            self.loc_manager.tr(
                "Settings.Other.DebugConsole", "Enable External Debug Console"
            )
        )
        self.debug_console_label.setWordWrap(True)
        self.debug_console_toggle = ToggleSwitch(theme_manager=self.theme_manager)
        self.debug_console_toggle.setToolTip(
            self.loc_manager.tr(
                "Settings.Other.Tooltip.Debug",
                "Show YimMenu's external console window for detailed logs and debugging",
            )
        )
        self.debug_console_toggle.toggled.connect(self._on_debug_console_toggled)
        self.debug_console_toggle.focusChanged.connect(self._on_toggle_focus_changed)
        debug_console_layout.addWidget(self.debug_console_label, stretch=1)
        debug_console_layout.addWidget(self.debug_console_toggle)
        layout.addLayout(debug_console_layout)

        # External links and folders grid
        other_buttons_grid = QGridLayout()
        other_buttons_grid.setHorizontalSpacing(10)
        other_buttons_grid.setVerticalSpacing(8)

        self.btn_open_folder = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.OpenYimFolder', 'Open YimMenu Folder')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(os.path.join("assets", "icons", "folder-open.svg")),
            **link_button_colors,
        )
        self.btn_open_folder.setObjectName("LinkButton")
        self.btn_open_folder.setIconSize(QSize(20, 20))
        self.btn_open_folder.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.OpenYimFolder",
                "Open YimMenu folder (%APPDATA%/YimMenu)",
            )
        )
        self.btn_open_folder.clicked.connect(self._on_open_appdata_clicked)

        self.btn_open_ymu_folder = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.OpenYmuFolder', 'Open YMU Folder')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(os.path.join("assets", "icons", "folder-open.svg")),
            **link_button_colors,
        )
        self.btn_open_ymu_folder.setObjectName("LinkButton")
        self.btn_open_ymu_folder.setIconSize(QSize(20, 20))
        self.btn_open_ymu_folder.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.OpenYmuFolder", "Open YMU folder (%APPDATA%/YMU)"
            )
        )
        self.btn_open_ymu_folder.clicked.connect(self._on_open_ymu_appdata_clicked)

        self.btn_report_bug = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.ReportBug', 'Report a Bug')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(
                os.path.join("assets", "icons", "external-link.svg")
            ),
            **link_button_colors,
        )
        self.btn_report_bug.setObjectName("LinkButton")
        self.btn_report_bug.setIconSize(QSize(20, 20))
        self.btn_report_bug.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.ReportBug",
                "Open the bug report page on GitHub in your browser",
            )
        )
        self.btn_report_bug.clicked.connect(self._on_report_bug_clicked)

        self.btn_request_feature = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Btn.RequestFeature', 'Request a Feature')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(
                os.path.join("assets", "icons", "external-link.svg")
            ),
            **link_button_colors,
        )
        self.btn_request_feature.setObjectName("LinkButton")
        self.btn_request_feature.setIconSize(QSize(20, 20))
        self.btn_request_feature.setToolTip(
            self.loc_manager.tr(
                "Settings.Tooltip.RequestFeature",
                "Open the feature request page on GitHub in your browser",
            )
        )
        self.btn_request_feature.clicked.connect(self._on_request_feature_clicked)

        other_buttons_grid.addWidget(self.btn_open_folder, 0, 0)
        other_buttons_grid.addWidget(self.btn_open_ymu_folder, 0, 1)
        other_buttons_grid.addWidget(self.btn_report_bug, 1, 0)
        other_buttons_grid.addWidget(self.btn_request_feature, 1, 1)
        layout.addLayout(other_buttons_grid)

        # Update and About buttons
        layout.addSpacing(4)
        self.btn_check_for_updates = AnimatedButton(
            self.loc_manager.tr("Settings.Btn.CheckUpdates", "Check for YMU Updates"),
            theme_manager=self.theme_manager,
        )
        self.btn_check_for_updates.clicked.connect(self._handle_check_for_updates)
        self.btn_check_updates = self.btn_check_for_updates

        self.btn_about = StatefulButton(
            f"  {self.loc_manager.tr('About.BtnLabel', 'About YMU')}",
            theme_manager=self.theme_manager,
            icon_path=resource_path(os.path.join("assets", "icons", "info.svg")),
            **link_button_colors,
        )
        self.btn_about.setObjectName("LinkButton")
        self.btn_about.setIconSize(QSize(20, 20))
        self.btn_about.setToolTip(
            self.loc_manager.tr(
                "About.Tooltip",
                "View project information, dependencies, and open-source licenses",
            )
        )
        self.btn_about.clicked.connect(self._show_about_dialog)

        layout.addWidget(
            self.btn_check_for_updates, alignment=Qt.AlignmentFlag.AlignCenter
        )
        layout.addWidget(self.btn_about, alignment=Qt.AlignmentFlag.AlignCenter)

        self._update_btn_reset_timer = QTimer(self)
        self._update_btn_reset_timer.setSingleShot(True)
        self._update_btn_reset_timer.setInterval(5000)
        self._update_btn_reset_timer.timeout.connect(self._reset_check_updates_btn_text)

    def focusable_widgets(self) -> list[QWidget]:
        return [
            self.btn_reset_caches,
            self.btn_open_log,
            self.debug_console_toggle,
            self.btn_open_folder,
            self.btn_open_ymu_folder,
            self.btn_report_bug,
            self.btn_request_feature,
            self.btn_check_for_updates,
            self.btn_about,
        ]

    def on_mode_changed(self, mode: "MenuMode") -> None:
        self.sync_settings_from_disk()

    def sync_settings_from_disk(self) -> None:
        """Reads console setting from active edition's settings.json and updates mode state."""
        mode = self.get_mode()
        is_legacy = mode.key == "legacy"
        base_text = self.loc_manager.tr(
            "Settings.Other.DebugConsole", "Enable External Debug Console"
        )
        active_tooltip = self.loc_manager.tr(
            "Settings.Other.Tooltip.Debug",
            "Show YimMenu's external console window for detailed logs and debugging",
        )
        self._apply_legacy_only_state(
            is_legacy,
            self.debug_console_label,
            self.debug_console_toggle,
            base_text,
            active_tooltip,
        )

        val = is_legacy and settings_manager.get_setting(
            "debug.external_console",
            default=False,
            settings_file=mode.settings_file,
        )
        self.debug_console_toggle.blockSignals(True)
        self.debug_console_toggle.setChecked(bool(val))
        self.debug_console_toggle.blockSignals(False)
        self._update_open_folder_button(mode)

    def _update_open_folder_button(self, mode: "MenuMode") -> None:
        """Updates text and tooltip of open folder and log buttons to match active edition."""
        if mode.key == "enhanced":
            text = self.loc_manager.tr(
                "Settings.Btn.OpenYimV2Folder", "Open YimMenuV2 Folder"
            )
            tooltip = self.loc_manager.tr(
                "Settings.Tooltip.OpenYimV2Folder",
                "Open YimMenuV2 folder (%APPDATA%/YimMenuV2)",
            )
            log_text = self.loc_manager.tr(
                "Settings.Btn.OpenV2Log", "Open YimMenuV2 Log"
            )
        else:
            text = self.loc_manager.tr(
                "Settings.Btn.OpenYimFolder", "Open YimMenu Folder"
            )
            tooltip = self.loc_manager.tr(
                "Settings.Tooltip.OpenYimFolder",
                "Open YimMenu folder (%APPDATA%/YimMenu)",
            )
            log_text = self.loc_manager.tr("Settings.Btn.OpenLog", "Open YimMenu Log")
        self.btn_open_folder.setText(f"  {text}")
        self.btn_open_folder.setToolTip(tooltip)
        self.btn_open_log.setText(f"  {log_text}")

    @Slot(bool)
    def _on_toggle_focus_changed(self, has_focus: bool) -> None:
        self.debug_console_label.setProperty(
            "toggle_focused", "true" if has_focus else "false"
        )
        self.debug_console_label.style().unpolish(self.debug_console_label)
        self.debug_console_label.style().polish(self.debug_console_label)

    @staticmethod
    def _run_clear_menu_caches(
        mode_key: str, mode: "MenuMode"
    ) -> tuple[str, int, list[str]]:
        count, total = clear_menu_caches(mode)
        return (mode_key, count, total)

    @Slot()
    def _on_reset_caches_clicked(self) -> None:
        mode = self.get_mode()
        mode_key = getattr(mode, "key", str(mode))

        self.worker_manager.run_exclusive(
            f"clear_menu_caches_{mode_key}",
            self._run_clear_menu_caches,
            mode_key,
            mode,
            on_finished=self._on_reset_caches_finished,
            on_error=self._on_cache_reset_error,
        )

    @Slot(Exception)
    def _on_cache_reset_error(self, error: Exception) -> None:
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            str(error),
            icon_type="error",
        )

    @Slot(object)
    def _on_reset_caches_finished(self, result: tuple[str, int, list[str]]) -> None:
        mode_key, count, _ = result
        curr_mode = self.get_mode()
        if getattr(curr_mode, "key", str(curr_mode)) != mode_key:
            return
        if count > 0:
            msg = self.loc_manager.tr(
                "Settings.Notify.CachesClearedMsg",
                "{0} cache file(s) cleared successfully.",
            ).format(count)
            self.notify(
                self.loc_manager.tr(
                    "Settings.Notify.CachesClearedTitle", "Caches Cleared"
                ),
                msg,
                icon_type="success",
            )
        else:
            self.notify(
                self.loc_manager.tr("Common.Info", "Information"),
                self.loc_manager.tr(
                    "Settings.Notify.NoCachesMsg", "No cache files found to clear."
                ),
                icon_type="info",
            )

    @Slot()
    def _on_open_log_clicked(self) -> None:
        mode = self.get_mode()
        log_path = os.path.join(mode.appdata_dir, "cout.log")
        if os.path.isfile(log_path):
            try:
                os.startfile(log_path)
            except OSError as e:
                self.notify(
                    self.loc_manager.tr("Common.Error", "Error"),
                    self.loc_manager.tr(
                        "Settings.Paths.OpenLogFailed",
                        "Could not open log file:\n{0}",
                    ).format(e),
                    icon_type="error",
                )
        else:
            fmt = self.loc_manager.tr(
                "Settings.Notify.FileMissing",
                "File does not exist yet:\n{0}",
            )
            self.notify(
                self.loc_manager.tr("Common.Info", "Information"),
                fmt.format(log_path),
            )

    @Slot(bool)
    def _on_debug_console_toggled(self, checked: bool) -> None:
        if self.get_mode().key != "legacy":
            return
        self._write_yim_setting(
            "debug.external_console",
            checked,
            toggle=self.debug_console_toggle,
        )

    @Slot()
    def _handle_check_for_updates(self) -> None:
        self._update_btn_reset_timer.stop()
        self.btn_check_for_updates.setEnabled(False)
        self.btn_check_for_updates.start_animation()

        started = self.worker_manager.run_exclusive(
            "ymu_update",
            update_checker.check_for_updates,
            pass_cancel_event=True,
            on_finished=self._on_update_check_finished,
            on_error=self._on_task_error,
        )
        if not started:
            self.btn_check_for_updates.setEnabled(True)
            self.btn_check_for_updates.stop_animation()

    @Slot(object)
    def _on_update_check_finished(self, result) -> None:
        self.btn_check_for_updates.stop_animation()
        self.btn_check_for_updates.setEnabled(True)

        status, data = result
        if status == update_checker.STATUS_UP_TO_DATE:
            self.notify(
                self.loc_manager.tr("Settings.Update.Title", "YMU Updater"),
                self.loc_manager.tr(
                    "Settings.Update.UpToDate", "Your YMU is already up-to-date."
                ),
                icon_type="success",
            )
            self.btn_check_for_updates.setText(
                self.loc_manager.tr("Settings.Btn.UpToDate", "YMU is up-to-date")
            )
            self._update_btn_reset_timer.start()
        elif status == update_checker.STATUS_UPDATE_AVAILABLE:
            title = self.loc_manager.tr(
                "Settings.Update.AvailableTitle", "Update Available"
            )
            msg = self.loc_manager.tr(
                "Settings.Update.AvailableMsg", "Update {0} is available!"
            ).format(data)
            prompt = self.loc_manager.tr(
                "Settings.Update.Prompt",
                "Do you want to open the download page in your browser?",
            )
            msg_box = QMessageBox(self)
            msg_box.setWindowTitle(title)
            msg_box.setText(f"{msg}\n\n{prompt}")
            msg_box.setIcon(QMessageBox.Icon.Question)
            btn_yes = msg_box.addButton(
                self.loc_manager.tr("Common.Yes", "Yes"), QMessageBox.ButtonRole.YesRole
            )
            msg_box.addButton(
                self.loc_manager.tr("Common.No", "No"), QMessageBox.ButtonRole.NoRole
            )
            msg_box.exec()
            if msg_box.clickedButton() == btn_yes:
                webbrowser.open(update_checker.RELEASES_URL)
        elif status == update_checker.STATUS_AHEAD:
            self.notify(
                self.loc_manager.tr("Settings.Update.CheckTitle", "YMU Update Check"),
                self.loc_manager.tr(
                    "Settings.Update.Ahead", "You are running a newer version..."
                ),
                icon_type="info",
            )
        else:
            self.notify(
                self.loc_manager.tr("Settings.Update.ErrorTitle", "Update Error"),
                f"{self.loc_manager.tr('Common.Error')}: {data}",
                icon_type="error",
            )

    @Slot()
    def _reset_check_updates_btn_text(self) -> None:
        self.btn_check_for_updates.setText(
            self.loc_manager.tr("Settings.Btn.CheckUpdates", "Check for YMU Updates")
        )

    @Slot()
    def _show_about_dialog(self) -> None:
        dialog = AboutDialog(
            theme_manager=self.theme_manager,
            loc_manager=self.loc_manager,
            parent=self.window(),
        )
        dialog.exec()

    @Slot()
    def _on_open_appdata_clicked(self) -> None:
        mode = self.get_mode()
        self._open_link(mode.appdata_dir)

    @Slot()
    def _on_open_ymu_appdata_clicked(self) -> None:
        self._open_link(YMU_APPDATA_DIR)

    @Slot()
    def _on_report_bug_clicked(self) -> None:
        self._open_link(
            "https://github.com/NiiV3AU/YMU/issues/new?template=bug_report.yaml"
        )

    @Slot()
    def _on_request_feature_clicked(self) -> None:
        self._open_link(
            "https://github.com/NiiV3AU/YMU/issues/new?template=feature_request.yaml"
        )

    def _open_link(self, path_or_url: str) -> None:
        if path_or_url.startswith(("http://", "https://")):
            webbrowser.open(path_or_url)
            return

        if os.path.isdir(path_or_url):
            try:
                os.startfile(path_or_url)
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
                ).format(path_or_url),
            )

    @Slot(Exception)
    def _on_task_error(self, error: Exception) -> None:
        self.btn_check_for_updates.stop_animation()
        self.btn_check_for_updates.setText(
            self.loc_manager.tr("Settings.Btn.CheckUpdates", "Check for YMU Updates")
        )
        self.btn_check_for_updates.setEnabled(True)
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            str(error),
            icon_type="error",
        )
