# paths_card.py - GTA V install folder, custom DLL, -nobattleye, and FSL integration card.
from __future__ import annotations

import os
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, QSize, Qt, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QFileDialog,
    QHBoxLayout,
    QLabel,
    QVBoxLayout,
)

from core import process_manager
from core.config import get_config
from core.game.launcher import get_gta_directory, invalidate_gta_dir_cache
from core.maintenance import FslStatus, get_fsl_status
from core.menu_modes import MODES
from core.models import ContextualError, TaskContext
from core.paths import icon
from ui.pages.settings.base_card import SettingsCard
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.utils import create_colored_pixmap, restart_as_admin
from ui.widgets.buttons import StatefulButton
from ui.widgets.path_line_edit import PathLineEdit
from ui.widgets.toggle_switch import ToggleSwitch

if TYPE_CHECKING:
    from collections.abc import Callable

    from PySide6.QtWidgets import (
        QWidget,
    )

    from core.menu_modes import MenuMode
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

_GTA_EXECUTABLES = ("playgtav.exe", "gta5.exe", "gta5_enhanced.exe")


class PathsCard(SettingsCard):
    """Card managing custom GTA V directory, custom DLL, and BattlEye / FSL status."""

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
        self._nobattleye_toggle_ctx: dict[str, bool] = {}
        self._active_nobattleye_toggles: set[str] = set()
        self._nobattleye_writes = 0

        config = get_config()
        link_button_colors = {
            "color_normal": (DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            "color_hover": (DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        }

        layout = QVBoxLayout(self)

        title = QLabel(self.loc_manager.tr("Settings.Header.Paths", "Custom Paths"))
        title.setObjectName("SettingsTitle")
        layout.addWidget(title)

        # --- GTA V install directory row ---
        gta_label = QLabel(
            self.loc_manager.tr("Settings.Paths.GtaDir", "GTA V install folder")
        )
        self.gta_dir_edit = PathLineEdit(
            theme_manager=self.theme_manager,
            loc_manager=self.loc_manager,
        )
        self.gta_dir_edit.setPlaceholderText(
            self.loc_manager.tr("Settings.Paths.AutoDetect", "Auto-detected")
        )
        self.gta_dir_edit.setText(config.get_gta_dir() or "")
        self.gta_dir_edit.editingFinished.connect(self._on_gta_dir_editing_finished)

        self.btn_browse_gta = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Paths.Browse', 'Browse')}",
            theme_manager=self.theme_manager,
            icon_path=icon("folder-search.svg"),
            **link_button_colors,
        )
        self.btn_browse_gta.setObjectName("LinkButton")
        self.btn_clear_gta = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Paths.Clear', 'Clear')}",
            theme_manager=self.theme_manager,
            icon_path=icon("eraser.svg"),
            **link_button_colors,
        )
        self.btn_clear_gta.setObjectName("LinkButton")
        self.btn_browse_gta.clicked.connect(self._browse_gta_dir)
        self.btn_clear_gta.clicked.connect(self._on_clear_gta_clicked)

        gta_row = QHBoxLayout()
        gta_row.addWidget(self.gta_dir_edit, stretch=1)
        gta_row.addWidget(self.btn_browse_gta)
        gta_row.addWidget(self.btn_clear_gta)

        layout.addWidget(gta_label)
        layout.addLayout(gta_row)

        # --- Custom DLL row ---
        dll_label = QLabel(
            self.loc_manager.tr("Settings.Paths.CustomDll", "Custom menu DLL")
        )
        self.custom_dll_edit = PathLineEdit(
            theme_manager=self.theme_manager,
            loc_manager=self.loc_manager,
            browse_icon="file-search.svg",
        )
        self.custom_dll_edit.setPlaceholderText(
            self.loc_manager.tr("Settings.Paths.DefaultDll", "Use downloaded DLL")
        )
        self.custom_dll_edit.setText(config.get_custom_dll() or "")
        self.custom_dll_edit.editingFinished.connect(
            self._on_custom_dll_editing_finished
        )

        self.btn_browse_dll = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Paths.Browse', 'Browse')}",
            theme_manager=self.theme_manager,
            icon_path=icon("file-search.svg"),
            **link_button_colors,
        )
        self.btn_browse_dll.setObjectName("LinkButton")
        self.btn_clear_dll = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Paths.Clear', 'Clear')}",
            theme_manager=self.theme_manager,
            icon_path=icon("eraser.svg"),
            **link_button_colors,
        )
        self.btn_clear_dll.setObjectName("LinkButton")
        self.btn_browse_dll.clicked.connect(self._browse_custom_dll)
        self.btn_clear_dll.clicked.connect(self._on_clear_dll_clicked)

        dll_row = QHBoxLayout()
        dll_row.addWidget(self.custom_dll_edit, stretch=1)
        dll_row.addWidget(self.btn_browse_dll)
        dll_row.addWidget(self.btn_clear_dll)

        layout.addSpacing(10)
        layout.addWidget(dll_label)
        layout.addLayout(dll_row)

        # --- BattlEye commandline.txt row ---
        nobattleye_row = QHBoxLayout()
        self.nobattleye_label = QLabel(
            self.loc_manager.tr(
                "Settings.Paths.NoBattlEye", "Disable BattlEye (commandline.txt)"
            )
        )
        self.nobattleye_label.setWordWrap(True)
        self.nobattleye_toggle = ToggleSwitch(theme_manager=self.theme_manager)
        self.nobattleye_toggle.setToolTip(
            self.loc_manager.tr(
                "Settings.Paths.Tooltip.NoBattlEye",
                "Adds or removes -nobattleye in commandline.txt inside your GTA V directory to run without BattlEye",
            )
        )
        self.nobattleye_toggle.toggled.connect(self._on_nobattleye_toggled)
        self._bind_toggle_focus_label(self.nobattleye_toggle, self.nobattleye_label)

        nobattleye_row.addWidget(self.nobattleye_label, stretch=1)
        nobattleye_row.addWidget(self.nobattleye_toggle)

        # --- FSL (WINMM.dll) status row ---
        fsl_status_row = QHBoxLayout()
        fsl_status_row.setSpacing(6)
        self.fsl_status_icon = QLabel()
        self.fsl_status_icon.setFixedSize(16, 16)
        self.fsl_status_icon.hide()
        self.fsl_status_label = QLabel()
        self.fsl_status_label.setObjectName("FslStatusLabel")
        self.fsl_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.fsl_status_label.setWordWrap(True)

        is_rtl = getattr(self.theme_manager, "is_rtl", False) or (
            self.loc_manager is not None and self.loc_manager.is_rtl()
        )
        fsl_icon = "arrow-left.svg" if is_rtl else "arrow-right.svg"
        self.btn_fsl_help = StatefulButton(
            f"  {self.loc_manager.tr('Settings.Paths.FslHelp', 'FSL Info')}",
            theme_manager=self.theme_manager,
            icon_path=icon(fsl_icon),
            **link_button_colors,
        )
        self.btn_fsl_help.setObjectName("LinkButton")
        self.btn_fsl_help.setIconSize(QSize(20, 20))
        self.btn_fsl_help.setToolTip(
            self.loc_manager.tr(
                "Settings.Paths.Tooltip.Fsl",
                "View important FSL information and download link on the Risks page",
            )
        )
        self.btn_fsl_help.clicked.connect(self._open_risks_page)
        fsl_status_row.addWidget(
            self.fsl_status_icon, alignment=Qt.AlignmentFlag.AlignVCenter
        )
        fsl_status_row.addWidget(
            self.fsl_status_label,
            stretch=1,
            alignment=Qt.AlignmentFlag.AlignVCenter,
        )

        layout.addSpacing(10)
        layout.addLayout(nobattleye_row)
        layout.addSpacing(8)
        layout.addLayout(fsl_status_row)
        layout.addSpacing(4)
        layout.addWidget(self.btn_fsl_help, alignment=Qt.AlignmentFlag.AlignLeading)

        self.loc_manager.layout_direction_changed.connect(self._update_fsl_arrow_icon)
        self.app_bus.gta_dir_changed.connect(self._on_external_gta_dir_changed)

    @Slot(Qt.LayoutDirection)
    def _update_fsl_arrow_icon(self, direction: Qt.LayoutDirection) -> None:
        is_rtl = direction == Qt.LayoutDirection.RightToLeft
        self.btn_fsl_help.setIconPath(
            icon("arrow-left.svg" if is_rtl else "arrow-right.svg")
        )

    def focusable_widgets(self) -> list[QWidget]:
        return [
            self.gta_dir_edit,
            self.btn_browse_gta,
            self.btn_clear_gta,
            self.custom_dll_edit,
            self.btn_browse_dll,
            self.btn_clear_dll,
            self.nobattleye_toggle,
            self.btn_fsl_help,
        ]

    @Slot(object)
    def on_mode_changed(self, mode: MenuMode) -> None:
        self.nobattleye_toggle.setInteractive(
            mode.key not in self._active_nobattleye_toggles
        )
        self._update_nobattleye_toggle_state()

    @Slot()
    def _on_external_gta_dir_changed(self) -> None:
        invalidate_gta_dir_cache()
        self._update_nobattleye_toggle_state()

    def _apply_gta_dir(self, directory: str) -> bool:
        clean_dir = os.path.normpath(directory.strip().strip('"').strip("'"))
        if (
            os.path.isfile(clean_dir)
            and os.path.basename(clean_dir).lower() in _GTA_EXECUTABLES
        ):
            clean_dir = os.path.dirname(clean_dir)
        if not os.path.isdir(clean_dir):
            self._path_error(
                self.loc_manager.tr(
                    "Settings.Paths.ErrorNotFound", "Path does not exist."
                )
            )
            return False
        try:
            with os.scandir(clean_dir) as entries:
                has_exe = any(
                    entry.name.lower() in _GTA_EXECUTABLES and entry.is_file()
                    for entry in entries
                )
        except OSError as e:
            self._path_error(
                self.loc_manager.tr(
                    "Settings.Paths.ErrorAccess", "Cannot access folder: {0}"
                ).format(e)
            )
            return False
        if not has_exe:
            self._path_error(
                self.loc_manager.tr(
                    "Settings.Paths.ErrorNoGta",
                    "No GTA V executable found in this folder.",
                )
            )
            return False
        if not get_config().set("paths.gta_dir", clean_dir):
            return False
        invalidate_gta_dir_cache()
        self.gta_dir_edit.setText(clean_dir)
        self._update_nobattleye_toggle_state()
        self.app_bus.gta_dir_changed.emit()
        return True

    def _apply_custom_dll(self, file_path: str) -> bool:
        clean_path = os.path.normpath(file_path.strip().strip('"').strip("'"))
        if not os.path.isfile(clean_path):
            self._path_error(
                self.loc_manager.tr(
                    "Settings.Paths.ErrorNotFound", "Path does not exist."
                )
            )
            return False
        if not clean_path.lower().endswith(".dll"):
            self._path_error(
                self.loc_manager.tr(
                    "Settings.Paths.ErrorNotDll", "Please select a .dll file."
                )
            )
            return False
        if not get_config().set("paths.custom_dll", clean_path):
            return False
        self.custom_dll_edit.setText(clean_path)
        return True

    @Slot()
    def _on_gta_dir_editing_finished(self) -> None:
        text = self.gta_dir_edit.text().strip().strip('"').strip("'")
        current = get_config().get_gta_dir() or ""
        if text == current:
            if self.gta_dir_edit.text() != current:
                self.gta_dir_edit.setText(current)
            return
        if not text:
            self._clear_path("paths.gta_dir")
            return
        if not self._apply_gta_dir(text):
            self.gta_dir_edit.setText(current)

    @Slot()
    def _on_custom_dll_editing_finished(self) -> None:
        text = self.custom_dll_edit.text().strip().strip('"').strip("'")
        current = get_config().get_custom_dll() or ""
        if text == current:
            if self.custom_dll_edit.text() != current:
                self.custom_dll_edit.setText(current)
            return
        if not text:
            self._clear_path("paths.custom_dll")
            return
        if not self._apply_custom_dll(text):
            self.custom_dll_edit.setText(current)

    @Slot()
    def _browse_gta_dir(self) -> None:
        start_dir = get_config().get_gta_dir() or self.gta_dir_edit.text().strip() or ""
        directory = QFileDialog.getExistingDirectory(
            self,
            self.loc_manager.tr("Settings.Paths.GtaDir", "GTA V install folder"),
            start_dir,
        )
        if not directory:
            return
        self._apply_gta_dir(directory)

    @Slot()
    def _browse_custom_dll(self) -> None:
        current_dll = (
            get_config().get_custom_dll() or self.custom_dll_edit.text().strip()
        )
        start_dir = os.path.dirname(current_dll) if current_dll else ""
        file_path, _ = QFileDialog.getOpenFileName(
            self,
            self.loc_manager.tr("Settings.Paths.CustomDll", "Custom menu DLL"),
            start_dir,
            "DLL files (*.dll)",
        )
        if not file_path:
            return
        self._apply_custom_dll(file_path)

    @Slot()
    def _on_clear_gta_clicked(self) -> None:
        self._clear_path("paths.gta_dir")

    @Slot()
    def _on_clear_dll_clicked(self) -> None:
        self._clear_path("paths.custom_dll")

    def _clear_path(self, key: str) -> None:
        config = get_config()
        if not config.set(key, None):
            self.gta_dir_edit.setText(config.get_gta_dir() or "")
            self.custom_dll_edit.setText(config.get_custom_dll() or "")
            return
        if key == "paths.gta_dir":
            invalidate_gta_dir_cache()
            self.gta_dir_edit.clear()
            self._update_nobattleye_toggle_state()
            self.app_bus.gta_dir_changed.emit()
        elif key == "paths.custom_dll":
            self.custom_dll_edit.clear()

    def _path_error(self, message: str) -> None:
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            message,
            icon_type="error",
        )

    @Slot()
    def _open_risks_page(self) -> None:
        self.app_bus.navigate("risks")

    @staticmethod
    def _run_nobattleye_toggle(
        mode_key: str,
        mode_val: MenuMode,
        checked: bool,
    ) -> tuple[str, bool, str | None, bool, bool]:
        gta_dir = get_gta_directory(mode_val)
        if not gta_dir or not os.path.isdir(gta_dir):
            return (mode_key, checked, None, False, False)
        success = process_manager.set_nobattleye_enabled(gta_dir, checked)
        disk_state = (
            checked if success else process_manager.is_nobattleye_enabled(gta_dir)
        )
        return (mode_key, checked, gta_dir, success, disk_state)

    @Slot(bool)
    def _on_nobattleye_toggled(self, checked: bool) -> None:
        mode_val = self.get_mode()
        mode_key = getattr(mode_val, "key", str(mode_val))

        self._active_nobattleye_toggles.add(mode_key)
        self._nobattleye_toggle_ctx[mode_key] = checked
        self.nobattleye_toggle.setInteractive(False)

        started = self.worker_manager.run_exclusive(
            f"nobattleye_toggle_{mode_key}",
            self._run_nobattleye_toggle,
            mode_key,
            mode_val,
            checked,
            context=TaskContext(mode_key=mode_key),
            on_finished=self._on_nobattleye_toggle_finished,
            on_error=self._on_nobattleye_toggle_error,
        )
        if not started:
            self._active_nobattleye_toggles.discard(mode_key)
            self._nobattleye_toggle_ctx.pop(mode_key, None)
            self.nobattleye_toggle.setInteractive(True)

    @Slot(object)
    def _on_nobattleye_toggle_finished(
        self, result: tuple[str, bool, str | None, bool, bool]
    ) -> None:
        mode_key, checked, gta_dir, success, current_state = result
        self._active_nobattleye_toggles.discard(mode_key)
        self._nobattleye_toggle_ctx.pop(mode_key, None)
        curr_mode = self.get_mode()
        curr_key = getattr(curr_mode, "key", str(curr_mode))
        self.nobattleye_toggle.setInteractive(
            curr_key not in self._active_nobattleye_toggles
        )
        self._recheck_after_nobattleye_write()
        is_current = curr_key == mode_key
        edition = "" if is_current else MODES[mode_key].display_name
        if not gta_dir:
            if is_current:
                with QSignalBlocker(self.nobattleye_toggle):
                    self.nobattleye_toggle.setChecked(False)
            self.notify(
                edition or self.loc_manager.tr("Common.Error", "Error"),
                self.loc_manager.tr(
                    "Settings.Notify.NoGtaDirFound",
                    "Could not find your GTA V directory. Please browse and select your GTA V install folder first.",
                ),
                icon_type="error",
                duration=6000,
            )
            return
        if success:
            if checked:
                self.notify(
                    edition
                    or self.loc_manager.tr(
                        "Settings.Notify.BattlEyeDisabledTitle",
                        "BattlEye Disabled",
                    ),
                    self.loc_manager.tr(
                        "Settings.Notify.BattlEyeDisabledMsg",
                        "Added -nobattleye to commandline.txt in your GTA V directory.",
                    ),
                    icon_type="success",
                )
            else:
                self.notify(
                    edition
                    or self.loc_manager.tr(
                        "Settings.Notify.BattlEyeRestoredTitle",
                        "BattlEye Restored",
                    ),
                    self.loc_manager.tr(
                        "Settings.Notify.BattlEyeRestoredMsg",
                        "Removed -nobattleye from commandline.txt.",
                    ),
                    icon_type="info",
                )
        else:
            if is_current:
                with QSignalBlocker(self.nobattleye_toggle):
                    self.nobattleye_toggle.setChecked(current_state)
            action_text = None
            action_cb = None
            if is_current and not process_manager.is_admin():
                action_text = self.loc_manager.tr(
                    "Common.RestartAdmin", "Restart as Admin"
                )
                action_cb = restart_as_admin

            self.notify(
                edition or self.loc_manager.tr("Common.Error", "Error"),
                self.loc_manager.tr(
                    "Settings.Paths.ErrorWriteCommandline",
                    "Could not modify commandline.txt. Please check file permissions or run as Administrator.",
                ),
                icon_type="error",
                duration=8000 if action_text else 5000,
                action_text=action_text,
                action_callback=action_cb,
            )

    @Slot(Exception)
    def _on_nobattleye_toggle_error(self, exc: Exception) -> None:
        actual_error = exc.cause if isinstance(exc, ContextualError) else exc
        mode_key = getattr(exc, "mode_key", None)
        if not mode_key and len(self._nobattleye_toggle_ctx) == 1:
            mode_key = next(iter(self._nobattleye_toggle_ctx))
        if mode_key:
            self._active_nobattleye_toggles.discard(mode_key)
            self._nobattleye_toggle_ctx.pop(mode_key, None)
        curr_mode = self.get_mode()
        curr_key = getattr(curr_mode, "key", str(curr_mode))
        self.nobattleye_toggle.setInteractive(
            curr_key not in self._active_nobattleye_toggles
        )
        self._recheck_after_nobattleye_write()
        title = self.loc_manager.tr("Common.Error", "Error")
        if mode_key and curr_key != mode_key:
            title = MODES[mode_key].display_name
        self.notify(
            title,
            str(actual_error),
            icon_type="error",
        )

    @staticmethod
    def _fetch_nobattleye_state(
        mode_key: str, mode_val: MenuMode, custom_dir: str | None, writes: int
    ) -> tuple[str, str | None, bool, FslStatus, int]:
        gta_dir = get_gta_directory(mode_val)
        is_enabled = (
            process_manager.is_nobattleye_enabled(gta_dir) if gta_dir else False
        )
        status = get_fsl_status(gta_dir)
        return mode_key, custom_dir, is_enabled, status, writes

    def _recheck_after_nobattleye_write(self) -> None:
        """Reads the file again: a check that ran during the write was ignored or
        saw the old content, and the edition or folder may have changed."""
        self._nobattleye_writes += 1
        self._update_nobattleye_toggle_state()

    def _update_nobattleye_toggle_state(self) -> None:
        mode_val = self.get_mode()
        mode_key = getattr(mode_val, "key", str(mode_val))
        custom_dir = get_config().get_gta_dir()

        # The folder and the write count are part of the key: a slow check of the
        # previous folder or content must not swallow the new check.
        self.worker_manager.run_exclusive(
            f"nobattleye_check_{mode_key}_{custom_dir}_{self._nobattleye_writes}",
            self._fetch_nobattleye_state,
            mode_key,
            mode_val,
            custom_dir,
            self._nobattleye_writes,
            context=TaskContext(mode_key=mode_key),
            on_finished=self._on_nobattleye_check_finished,
            on_error=self._on_task_error,
        )

    @Slot(object)
    def _on_nobattleye_check_finished(
        self, result: tuple[str, str | None, bool, FslStatus, int]
    ) -> None:
        mode_key, custom_dir, is_enabled, status, writes = result
        if writes != self._nobattleye_writes:
            return
        curr_mode = self.get_mode()
        curr_key = getattr(curr_mode, "key", str(curr_mode))
        if curr_key == mode_key and custom_dir == get_config().get_gta_dir():
            if mode_key not in self._active_nobattleye_toggles:
                with QSignalBlocker(self.nobattleye_toggle):
                    self.nobattleye_toggle.setChecked(is_enabled)
            self._apply_fsl_status(status)

    def _apply_fsl_status(self, status: FslStatus) -> None:
        if not hasattr(self, "fsl_status_label"):
            return
        dpr = max(1.0, float(self.devicePixelRatio()))
        if status == FslStatus.DETECTED:
            pixmap = create_colored_pixmap(
                icon("circle-check.svg"),
                QColor("#4CAF50"),
                QSize(16, 16),
                dpr=dpr,
            )
            self.fsl_status_icon.setPixmap(pixmap)
            self.fsl_status_icon.setVisible(True)
            self.fsl_status_icon.setToolTip("")
            self.fsl_status_label.setText(
                self.loc_manager.tr(
                    "Settings.Paths.FslDetected", "FSL (WINMM.dll): Detected"
                )
            )
            self.fsl_status_label.setToolTip("")
            status_prop = "detected"
        elif status == FslStatus.DEPRECATED:
            pixmap = create_colored_pixmap(
                icon("triangle-alert.svg"),
                QColor("#E6A23C"),
                QSize(16, 16),
                dpr=dpr,
            )
            deprecated_tooltip = self.loc_manager.tr(
                "Settings.Paths.Tooltip.FslDeprecated",
                "Outdated version.dll found! This legacy file causes game crashes. Please delete it and install WINMM.dll from the FSL thread.",
            )
            self.fsl_status_icon.setPixmap(pixmap)
            self.fsl_status_icon.setVisible(True)
            self.fsl_status_icon.setToolTip(deprecated_tooltip)
            self.fsl_status_label.setText(
                self.loc_manager.tr(
                    "Settings.Paths.FslDeprecated",
                    "FSL (version.dll): Outdated (Crash risk)",
                )
            )
            self.fsl_status_label.setToolTip(deprecated_tooltip)
            status_prop = "deprecated"
        else:
            self.fsl_status_icon.clear()
            self.fsl_status_icon.setVisible(False)
            self.fsl_status_icon.setToolTip("")
            self.fsl_status_label.setText(
                self.loc_manager.tr(
                    "Settings.Paths.FslMissing",
                    "FSL (WINMM.dll): Not found (Recommended for online)",
                )
            )
            self.fsl_status_label.setToolTip("")
            status_prop = "missing"

        self._refresh_dynamic_property(self.fsl_status_label, "status", status_prop)

    @Slot(Exception)
    def _on_task_error(self, error: Exception) -> None:
        self.notify(
            self.loc_manager.tr("Common.Error", "Error"),
            str(error),
            icon_type="error",
        )
