# inject_page.py - Handles launcher selection, game startup, and DLL injection.
import logging
import os
import threading
import time
from enum import StrEnum
from typing import TYPE_CHECKING

from PySide6.QtCore import QSize, Qt, QTimer, Signal, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QListView,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from core import process_manager
from core.config import get_config
from core.menu_modes import MenuMode
from core.models import ProcessScanResult, TaskContext
from core.paths import YMU_DLL_DIR, resource_path
from ui.pages.inject_error_mapper import (
    map_injection_error,
    map_launch_error,
)
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.utils import (
    adjust_combobox_to_contents,
    play_success_sound,
    restart_as_admin,
)
from ui.widgets.buttons import AnimatedButton, StatefulButton
from ui.widgets.dialogs import InfoDialog
from ui.widgets.notifications import NotificationManager

if TYPE_CHECKING:
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

logger = logging.getLogger(__name__)


class InjectState(StrEnum):
    IDLE = "IDLE"
    LAUNCHING = "LAUNCHING"
    APP_RUNNING = "APP_RUNNING"
    INJECTING = "INJECTING"
    INJECTED = "INJECTED"


class InjectPage(QWidget):
    injection_active_changed = Signal(bool)

    STATE_IDLE = InjectState.IDLE
    STATE_LAUNCHING = InjectState.LAUNCHING
    STATE_APP_RUNNING = InjectState.APP_RUNNING
    STATE_INJECTING = InjectState.INJECTING
    STATE_INJECTED = InjectState.INJECTED

    # If GTA V never appears within this many seconds of launching (the user
    # closed it, or it crashed during load), stop waiting and re-enable the
    # Start button instead of spinning forever.
    LAUNCH_TIMEOUT_S = 60

    # Stable launcher keys, stored as combo item-data and in the config, so the
    # logic and the remembered selection never depend on the (translatable)
    # display text.
    LAUNCHER_STEAM = "steam"
    LAUNCHER_EPIC = "epic"
    LAUNCHER_ROCKSTAR = "rockstar"
    LAUNCHER_CUSTOM = "custom"

    def __init__(
        self,
        theme_manager: "ThemeManager",
        worker_manager: "WorkerManager",
        loc_manager: "LocalizationManager",
        get_mode,
        parent: QWidget | None = None,
        app_bus: "AppBus | None" = None,
    ):
        super().__init__(parent)
        self.theme_manager = theme_manager
        self.worker_manager = worker_manager
        self.loc_manager = loc_manager
        self.get_mode = get_mode
        self.app_bus = app_bus

        self.gta_pid = None
        self._state = self.STATE_IDLE
        self._launch_started_at = 0.0
        self.dll_to_inject = None
        # Invalidates in-flight process scans whenever their result could no
        # longer describe the current target (injection started, mode changed,
        # DLL selection changed).
        self._scan_serial = 0
        self._injected_dll_name: str | None = None

        self.info_button = StatefulButton(
            "",
            theme_manager=self.theme_manager,
            icon_path=resource_path(os.path.join("assets", "icons", "circle-help.svg")),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        )
        self.info_button.setObjectName("InfoButton")

        self.info_button.setToolTip(
            self.loc_manager.tr(
                "Inject.Tooltip.Help", "Show help for the injection process"
            )
        )
        self.info_button.setIconSize(QSize(20, 20))

        self.launcher_select = QComboBox()
        self.launcher_select.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToContents
        )
        self.launcher_select.view().setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        if isinstance(launcher_view := self.launcher_select.view(), QListView):
            launcher_view.setUniformItemSizes(True)
        self.launcher_select.setToolTip(
            self.loc_manager.tr(
                "Inject.Tooltip.Launcher", "Select the launcher you use to start GTA V"
            )
        )
        self.launcher_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self._rebuild_launcher_options()

        self.dll_select = QComboBox()
        self.dll_select.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToContents)
        self.dll_select.view().setVerticalScrollMode(
            QAbstractItemView.ScrollMode.ScrollPerPixel
        )
        if isinstance(dll_view := self.dll_select.view(), QListView):
            dll_view.setUniformItemSizes(True)
        self.dll_select.setToolTip(
            self.loc_manager.tr("Inject.Tooltip.Dll", "Select the DLL to inject")
        )
        self.dll_select.setCursor(Qt.CursorShape.PointingHandCursor)
        self.dll_select.setVisible(False)

        self.start_gta_button = AnimatedButton(
            self.loc_manager.tr("Inject.Btn.StartGta", "Start GTA V"),
            theme_manager=self.theme_manager,
        )
        self.start_gta_button.setEnabled(False)

        self.inject_button = AnimatedButton(
            self.loc_manager.tr("Inject.Btn.InjectBase", "Inject YimMenu"),
            theme_manager=self.theme_manager,
        )
        self.inject_button.setEnabled(False)

        header_layout = QHBoxLayout()
        header_layout.addStretch()
        header_layout.addWidget(self.info_button)

        self.controls_frame = QFrame()
        self.controls_frame.setObjectName("CardFrame")
        controls_layout = QVBoxLayout(self.controls_frame)
        controls_layout.setSpacing(16)
        controls_layout.addWidget(
            self.launcher_select, alignment=Qt.AlignmentFlag.AlignCenter
        )
        controls_layout.addWidget(
            self.dll_select, alignment=Qt.AlignmentFlag.AlignCenter
        )
        controls_layout.addWidget(
            self.start_gta_button, alignment=Qt.AlignmentFlag.AlignCenter
        )
        controls_layout.addWidget(
            self.inject_button, alignment=Qt.AlignmentFlag.AlignCenter
        )

        centering_controls_layout = QHBoxLayout()
        centering_controls_layout.addStretch()
        centering_controls_layout.addWidget(self.controls_frame)
        centering_controls_layout.addStretch()

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.addLayout(header_layout)
        main_layout.addStretch()
        main_layout.addLayout(centering_controls_layout)
        main_layout.addStretch()

        self.info_button.clicked.connect(self.show_inject_info_dialog)
        self.start_gta_button.clicked.connect(self.handle_start_gta_click)
        self.inject_button.clicked.connect(self.handle_inject_click)
        self.launcher_select.currentIndexChanged.connect(
            self._on_launcher_selection_changed
        )
        self.dll_select.currentIndexChanged.connect(self._on_dll_selection_changed)

        self.setTabOrder(self.launcher_select, self.dll_select)
        self.setTabOrder(self.dll_select, self.start_gta_button)
        self.setTabOrder(self.start_gta_button, self.inject_button)
        self.setTabOrder(self.inject_button, self.info_button)

        self.process_checker_timer = QTimer(self)
        self.process_checker_timer.setInterval(1000)
        self.process_checker_timer.timeout.connect(self._run_process_check)

        if self.app_bus is not None:
            self.app_bus.gta_dir_changed.connect(self._rebuild_launcher_options)

    def showEvent(self, event):
        """Called every time the page becomes visible."""
        super().showEvent(event)
        # Rebuild here so a custom path added on the Settings page shows up as a
        # launcher option, and a cleared one disappears.
        self._rebuild_launcher_options()
        self._update_dll_selector()
        self.process_checker_timer.start()
        self._scan_serial += 1
        self._run_process_check()
        logger.debug(
            "InjectPage shown, started process checker timer and immediate scan."
        )

    def _rebuild_launcher_options(self):
        """(Re)builds the launcher dropdown. 'Custom Path' is offered only when a
        custom GTA V install directory is configured. The last saved selection is
        restored when still valid; an invalid one (e.g. 'custom' after the path
        was cleared) is discarded and the placeholder is shown instead."""
        saved = get_config().get_launcher()
        combo = self.launcher_select

        combo.blockSignals(True)
        combo.clear()
        combo.addItem(
            self.loc_manager.tr("Inject.Launcher.Select", "Select Launcher"), ""
        )
        combo.addItem("Steam", self.LAUNCHER_STEAM)
        combo.addItem("Epic Games", self.LAUNCHER_EPIC)
        combo.addItem("Rockstar Games", self.LAUNCHER_ROCKSTAR)
        if get_config().get_gta_dir():
            combo.addItem(
                self.loc_manager.tr("Inject.Launcher.CustomPath", "Custom Path"),
                self.LAUNCHER_CUSTOM,
            )

        idx = combo.findData(saved) if saved else -1
        if saved and idx <= 0:
            # The saved launcher is no longer available — discard it for good.
            get_config().set("inject.launcher", None)
        combo.setCurrentIndex(max(0, idx))
        adjust_combobox_to_contents(combo, min_width=160)
        combo.blockSignals(False)

    def _notify(self, title: str, message: str, **kwargs):
        if self.app_bus is not None:
            self.app_bus.notify(title, message, **kwargs)
            return
        win = self.window()
        mgr = getattr(win, "notification_manager", None)
        if isinstance(mgr, NotificationManager):
            mgr.show(title, message, **kwargs)

    def hideEvent(self, event):
        """Called every time the page is hidden."""
        super().hideEvent(event)
        self.process_checker_timer.stop()
        logger.debug("InjectPage hidden, stopped process checker timer.")

    @Slot(object)
    def on_mode_changed(self, mode: MenuMode):
        """Slot: the sidebar switch changed the active edition.
        The old PID belongs to the other edition's executable, so reset."""
        self._mode = mode
        self.gta_pid = None
        self._scan_serial += 1
        self._set_state(self.STATE_IDLE)
        self._update_dll_selector()
        if self.isVisible():
            self._run_process_check()

    def is_injecting(self) -> bool:
        return self._state == self.STATE_INJECTING

    def _set_state(self, new_state):
        """The only function that should ever change the state."""
        logger.debug(f"State changed: {self._state} -> {new_state}")
        was_injecting = self._state == self.STATE_INJECTING
        if new_state != self.STATE_INJECTED:
            self._injected_dll_name = None
        self._state = new_state
        self._update_ui_for_state()
        if was_injecting != (new_state == self.STATE_INJECTING):
            self.injection_active_changed.emit(new_state == self.STATE_INJECTING)

    def _update_ui_for_state(self):
        """Updates the entire UI based on the current state."""
        is_launcher_selected = self.launcher_select.currentIndex() > 0
        has_dll = self.dll_to_inject is not None
        injection_locked = self._state == self.STATE_INJECTING
        self.launcher_select.setEnabled(not injection_locked)
        self.dll_select.setEnabled(not injection_locked)

        if self._state == self.STATE_IDLE:
            self.start_gta_button.setEnabled(is_launcher_selected)
            self.inject_button.setEnabled(False)
            self.start_gta_button.stop_animation()

        elif self._state == self.STATE_LAUNCHING:
            self.start_gta_button.setEnabled(False)
            self.inject_button.setEnabled(False)
            self.start_gta_button.start_animation()

        elif self._state == self.STATE_APP_RUNNING:
            self.start_gta_button.setEnabled(False)
            self.inject_button.setEnabled(has_dll)
            self.start_gta_button.stop_animation()

        elif self._state == self.STATE_INJECTING:
            self.start_gta_button.setEnabled(False)
            self.inject_button.setEnabled(False)
            self.inject_button.start_animation(duration=500)

        elif self._state == self.STATE_INJECTED:
            self.start_gta_button.setEnabled(False)
            self.inject_button.setEnabled(False)
            self.inject_button.stop_animation()

    def _update_dll_selector(self):
        """Builds the DLL choice for the active edition. The Legacy/Enhanced
        DLL follows the global sidebar toggle, so the only real choice is
        whether to use it or a user-configured custom DLL. The selector is
        therefore only shown when a custom DLL is present alongside the
        edition's DLL. dll_to_inject is an absolute path."""
        dll_dir = YMU_DLL_DIR
        os.makedirs(dll_dir, exist_ok=True)
        mode = self.get_mode()
        previous_dll = self.dll_to_inject

        self._dll_paths: dict[str, str] = {}
        self._edition_dll_name: str | None = None
        self._custom_dll_name: str | None = None

        # The DLL that matches the currently selected edition.
        mode_dll_path = os.path.join(dll_dir, mode.dll_name)
        if os.path.isfile(mode_dll_path):
            self._edition_dll_name = mode.dll_name.removesuffix(".dll")
            self._dll_paths[self._edition_dll_name] = mode_dll_path

        custom_dll = get_config().get_custom_dll()
        if custom_dll:
            if os.path.isfile(custom_dll):
                self._warned_missing_custom_dll = False
                label = "{} ({})".format(
                    os.path.basename(custom_dll).removesuffix(".dll"),
                    self.loc_manager.tr("Inject.Label.Custom", "custom"),
                )
                self._custom_dll_name = label
                self._dll_paths[label] = custom_dll
            elif not getattr(self, "_warned_missing_custom_dll", False):
                self._warned_missing_custom_dll = True
                self._notify(
                    self.loc_manager.tr("Common.Info", "Information"),
                    self.loc_manager.tr(
                        "Inject.Notify.CustomDllMissing",
                        "The configured custom DLL no longer exists:\n{0}",
                    ).format(custom_dll),
                    icon_type="info",
                )
        else:
            self._warned_missing_custom_dll = False

        names = list(self._dll_paths.keys())
        self.dll_select.blockSignals(True)
        self.dll_select.clear()

        if len(names) == 0:
            self.dll_select.setVisible(False)
            self.dll_to_inject = None
            self.inject_button.setText(
                self.loc_manager.tr("Inject.Btn.NoDll", "No DLL found")
            )
            self.inject_button.setToolTip(
                self.loc_manager.tr(
                    "Inject.Tooltip.NoDll",
                    "Download the {0} DLL on the Download page first.",
                ).format(mode.display_name)
            )
            self.inject_button.setEnabled(False)

        elif len(names) == 1:
            self.dll_select.setVisible(False)
            self.dll_to_inject = self._dll_paths[names[0]]
            self.inject_button.setToolTip("")
            fmt = self.loc_manager.tr("Inject.Btn.InjectFile", "Inject {0}")
            self.inject_button.setText(fmt.format(names[0]))

        else:
            self.dll_select.addItems(names)
            self.dll_select.setVisible(True)
            self.inject_button.setToolTip("")
            # Restore the saved choice (edition vs custom) when it is still
            # available; otherwise fall back to the edition DLL.
            saved_choice = get_config().get_dll_choice()
            if saved_choice == "custom" and self._custom_dll_name in self._dll_paths:
                self.dll_select.setCurrentText(self._custom_dll_name)
            elif self._edition_dll_name in self._dll_paths:
                self.dll_select.setCurrentText(self._edition_dll_name)
            current_name = self.dll_select.currentText()
            self.dll_to_inject = self._dll_paths[current_name]
            fmt = self.loc_manager.tr("Inject.Btn.InjectFile", "Inject {0}")
            self.inject_button.setText(fmt.format(current_name))
            adjust_combobox_to_contents(self.dll_select, min_width=160)

        self.dll_select.blockSignals(False)
        if self.dll_to_inject != previous_dll:
            # Invalidate scans that probed the previous selection.
            self._scan_serial += 1
            if self._state == self.STATE_INJECTED:
                # The injected module was the old selection; let the next scan
                # verify the new one instead of keeping the button disabled.
                self._set_state(
                    self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE
                )
        self._update_ui_for_state()

    @Slot(int)
    def _on_dll_selection_changed(self, index):
        """Updates the DLL to inject and remembers the choice (edition/custom)."""
        name = self.dll_select.currentText()
        previous_dll = self.dll_to_inject
        if index > -1 and name in getattr(self, "_dll_paths", {}):
            fmt = self.loc_manager.tr("Inject.Btn.InjectFile", "Inject {0}")
            self.inject_button.setText(fmt.format(name))
            self.dll_to_inject = self._dll_paths[name]
            choice = "custom" if name == self._custom_dll_name else "edition"
            get_config().set("inject.dll_choice", choice)
        if self.dll_to_inject != previous_dll:
            self._scan_serial += 1
            if self._state == self.STATE_INJECTED:
                self._set_state(
                    self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE
                )
        self._update_ui_for_state()

    @Slot()
    def _on_launcher_selection_changed(self):
        """Persists the choice and enables/disables the start button."""
        key = self.launcher_select.currentData()
        get_config().set("inject.launcher", key or None)
        self._update_ui_for_state()

    @Slot()
    def show_inject_info_dialog(self):
        start_gta_default = (
            "1. Select your launcher\n2. Press [Start GTA V]\n3. Read the next step ↗"
        )
        start_gta_text = self.loc_manager.tr(
            "Inject.Help.StartGtaSteps", start_gta_default
        )

        inject_default = (
            "1. Start GTA V (↖ Previous Step)\n"
            "2. Wait for the game's start screen/menu\n"
            "3. Click on [Inject YimMenu]\n"
            "4. Wait for YimMenu to finish loading\n"
            "5. Done!"
        )
        inject_text = self.loc_manager.tr("Inject.Help.InjectSteps", inject_default)

        content = {
            self.loc_manager.tr("Inject.Btn.StartGta", "Start GTA V"): start_gta_text,
            self.loc_manager.tr("Inject.Help.TabInject", "Inject DLL"): inject_text,
        }

        dialog = InfoDialog(
            title=self.loc_manager.tr("Inject.Help.Title", "Injection Info"),
            content=content,
            theme_manager=self.theme_manager,
            parent=self,
        )
        dialog.exec()

    @Slot()
    def handle_start_gta_click(self):
        if self._state != self.STATE_IDLE:
            return
        if process_manager.find_gta_pid(self.get_mode().target_executables) is not None:
            self._notify(
                self.loc_manager.tr("Common.Info", "Information"),
                self.loc_manager.tr(
                    "Inject.Notify.AlreadyRunning", "GTA V is already running!"
                ),
                icon_type="info",
            )
            return
        if self.launcher_select.currentIndex() == 0:
            self._notify(
                self.loc_manager.tr("Common.Error", "Error"),
                self.loc_manager.tr(
                    "Inject.Notify.SelectLauncher", "Please select a launcher first."
                ),
                icon_type="error",
            )
            return

        self._launch_started_at = time.monotonic()
        self._set_state(self.STATE_LAUNCHING)
        # Capture everything the worker needs on the GUI thread; it must not read
        # widgets or the live mode.
        launcher = self.launcher_select.currentData()
        mode = self.get_mode()
        custom_dir = get_config().get_gta_dir()
        self.worker_manager.run_task(
            self._launch_game_logic,
            launcher,
            mode,
            custom_dir,
            context=TaskContext(mode_key=mode.key),
            on_finished=self.on_launch_attempt_finished,
            on_error=self.on_task_error,
        )

    def _start_game_from_dir(self, path: str, mode: MenuMode) -> str:
        """Finds the edition's launch executable inside `path` and starts it."""
        from core.game.launcher import start_game_from_dir

        return start_game_from_dir(path, mode)

    def _launch_game_logic(self, launcher: str, mode: MenuMode, custom_dir: str | None):
        """Contains the actual logic for launching the game for a given
        edition. `launcher` is a stable key (see LAUNCHER_* constants)."""
        from core.game.launcher import launch_game

        return launch_game(launcher, mode, custom_dir)

    @Slot(str)
    def on_launch_attempt_finished(self, result: str):
        """Callback for when the game launch task finishes."""
        logger.info(f"Launch attempt finished with result: {result}")
        from core.game.launcher import invalidate_gta_dir_cache

        invalidate_gta_dir_cache()
        if self.app_bus is not None:
            self.app_bus.gta_dir_changed.emit()
        else:
            win = self.window()
            if win:
                settings_page = getattr(win, "settings_page", None)
                if settings_page:
                    cached_dirs = getattr(settings_page, "_cached_gta_dir", None)
                    if isinstance(cached_dirs, dict):
                        cached_dirs.clear()

    @Slot(Exception)
    def _on_process_scan_error(self, e: Exception) -> None:
        logger.debug("Process scan failed: %s", e)

    def _probe_dll_name(self, mode: MenuMode | None = None) -> str | None:
        """Returns the DLL basename the scan should verify: the explicit
        selection, or the edition DLL as fallback when nothing is selected."""
        if isinstance(self.dll_to_inject, str) and self.dll_to_inject:
            return os.path.basename(self.dll_to_inject)
        current_mode = mode or self.get_mode()
        mode_dll = getattr(current_mode, "dll_name", None)
        return mode_dll if isinstance(mode_dll, str) and mode_dll else None

    @Slot()
    def _run_process_check(self):
        if self._state == self.STATE_INJECTING:
            return
        current_mode = self.get_mode()
        current_mode_key = current_mode.key

        # Probe exactly the DLL the user selected. Falling back to the edition
        # DLL would report "already injected" for a custom DLL that is not
        # actually loaded.
        probe_dll = self._probe_dll_name(current_mode)
        candidate_dlls = (probe_dll,) if probe_dll else ()
        scan_serial = self._scan_serial

        # run_exclusive prevents a timer tick from starting a second scan while
        # one is still running (e.g. a slow process sweep under load).
        self.worker_manager.run_exclusive(
            f"gta_scan_{current_mode_key}",
            self._scan_process_for_mode,
            current_mode_key,
            current_mode.target_executables,
            candidate_dlls,
            scan_serial,
            context=TaskContext(mode_key=current_mode_key),
            on_finished=self.update_inject_button_status,
            on_error=self._on_process_scan_error,
        )

    def _scan_process_for_mode(
        self,
        mode_key: str,
        executables: tuple[str, ...],
        candidate_dlls: tuple[str, ...] = (),
        scan_serial: int = 0,
    ) -> ProcessScanResult:
        # Distinguish "no game running" from a failed process enumeration;
        # the worker error path leaves the UI state untouched.
        pid = process_manager.find_gta_pid(executables, raise_on_error=True)
        is_injected: bool | None = None
        if pid is not None and candidate_dlls:
            is_injected = False
            for dll_name in candidate_dlls:
                if not dll_name:
                    continue
                loaded = process_manager.is_dll_loaded_in_process(
                    pid, dll_name, timeout=0.0
                )
                if loaded is True:
                    is_injected = True
                    break
                if loaded is None:
                    # Unverifiable is not the same as confirmed absent.
                    is_injected = None
        return ProcessScanResult(mode_key, pid, is_injected, scan_serial)

    @Slot(object)
    def update_inject_button_status(self, result: object) -> None:
        if isinstance(result, ProcessScanResult):
            mode_key = result.mode_key
            raw_pid = result.pid
            raw_injected = result.is_injected
            raw_serial = result.scan_serial
        elif isinstance(result, tuple) and len(result) == 4:
            mode_key, raw_pid, raw_injected, raw_serial = result
        else:
            logger.warning("Ignoring malformed process scan result: %r", result)
            return
        if not isinstance(raw_serial, int) or isinstance(raw_serial, bool):
            logger.warning(
                "Ignoring process scan result without a valid serial: %r", result
            )
            return

        pid = (
            raw_pid
            if isinstance(raw_pid, int) and not isinstance(raw_pid, bool)
            else None
        )
        is_injected = raw_injected if isinstance(raw_injected, bool) else None

        if mode_key != self.get_mode().key:
            logger.debug(
                "Discarding stale gta_scan result for '%s'; active mode is '%s'.",
                mode_key,
                self.get_mode().key,
            )
            return
        if raw_serial != self._scan_serial:
            logger.debug(
                "Discarding stale gta_scan result (scan %s, current %s).",
                raw_serial,
                self._scan_serial,
            )
            return

        # A scan started just before an inject click can finish mid-injection;
        # applying its result would flip STATE_INJECTING back to APP_RUNNING.
        if self._state == self.STATE_INJECTING:
            return

        previous_pid = self.gta_pid
        self.gta_pid = pid
        probed_dll = self._probe_dll_name()

        if pid is not None:
            if is_injected is True:
                self._injected_dll_name = probed_dll
                if self._state != self.STATE_INJECTED:
                    self._set_state(self.STATE_INJECTED)
            elif is_injected is False:
                if (
                    self._state == self.STATE_INJECTED
                    and pid == previous_pid
                    and (
                        self._injected_dll_name is None
                        or probed_dll is None
                        or probed_dll == self._injected_dll_name
                    )
                ):
                    # A single failed enumeration is not proof that the DLL
                    # was unloaded; keep the confirmed injection state.
                    logger.debug(
                        "Module probe missed the injected DLL in PID %s; "
                        "keeping STATE_INJECTED.",
                        pid,
                    )
                    return
                if self._state != self.STATE_APP_RUNNING:
                    self._set_state(self.STATE_APP_RUNNING)
            elif self._state in (self.STATE_IDLE, self.STATE_LAUNCHING):
                # Verification is impossible (e.g. access denied), but the game
                # is running: let the user attempt the injection.
                self._set_state(self.STATE_APP_RUNNING)
        elif self._state == self.STATE_LAUNCHING:
            # Keep waiting through a normal (possibly slow) launch, but give up
            # if the game never appears — otherwise the Start button spins
            # forever when GTA is closed manually or crashes during load.
            if time.monotonic() - self._launch_started_at > self.LAUNCH_TIMEOUT_S:
                logger.info(
                    f"Launch timed out after {self.LAUNCH_TIMEOUT_S}s — GTA V did "
                    "not appear. Re-enabling the Start button."
                )
                self._set_state(self.STATE_IDLE)
                self._notify(
                    self.loc_manager.tr("Common.Info", "Information"),
                    self.loc_manager.tr(
                        "Inject.Notify.LaunchTimeout",
                        "GTA V didn't start (or was closed before it loaded).\n"
                        "You can try launching again.",
                    ),
                    icon_type="info",
                )
        elif self._state != self.STATE_IDLE:
            self._set_state(self.STATE_IDLE)

    @Slot()
    def handle_inject_click(self):
        if self._state != self.STATE_APP_RUNNING:
            return

        # YMU informs, it does not block: if BattlEye is running, warn clearly
        # about the ban risk but let the user decide to inject anyway.
        if process_manager.is_battleye_running():
            self.process_checker_timer.stop()
            try:
                override = self._confirm_battleye_override()
            finally:
                # "How to disable" navigates away; hideEvent already stopped
                # the timer and it must not be revived on a hidden page.
                if self.isVisible():
                    self.process_checker_timer.start()
            if not override:
                return

        # Re-resolve the PID after the modal dialog closes. The originally
        # cached PID could have exited and been reused by an unrelated process
        # while the user was deciding.
        current_mode = self.get_mode()
        target_pid = process_manager.find_gta_pid(current_mode.target_executables)
        if target_pid is None:
            self.gta_pid = None
            self._set_state(self.STATE_IDLE)
            err = process_manager.InjectionError(
                "process_gone", mode_key=current_mode.key
            )
            self.on_task_error(err)
            return
        self.gta_pid = target_pid
        target_dll = self.dll_to_inject if isinstance(self.dll_to_inject, str) else None

        # Invalidate scans that started before this click; their result could
        # otherwise override the injection state once the task completes.
        self._scan_serial += 1
        # Capture PID, DLL and active mode on the GUI thread; the worker must not read
        # mutable page state. run_exclusive guards against a double injection.
        target_mode_key = current_mode.key
        started = self.worker_manager.run_exclusive(
            "inject",
            self._inject_logic,
            target_pid,
            target_dll,
            target_mode_key,
            context=TaskContext(mode_key=target_mode_key),
            pass_cancel_event=True,
            on_finished=self.on_injection_complete,
            on_error=self.on_task_error,
        )
        if not started:
            logger.warning("Injection task could not be started (already running).")
            self._notify(
                self.loc_manager.tr("Common.Error", "Error"),
                self.loc_manager.tr(
                    "Inject.Error.InjectionFailed",
                    "Injection failed. See logs for details.",
                ),
                icon_type="error",
            )
            self._set_state(self.STATE_APP_RUNNING)
            return
        self._set_state(self.STATE_INJECTING)

    def _confirm_battleye_override(self) -> bool:
        """BattlEye is active. Warn about the ban risk and let the user choose —
        YMU never blocks a deliberate decision. Returns True to inject anyway.

        Offers a third 'How to disable' choice that opens the Risks page and
        does not inject. The safe option (Cancel) is the default.
        """
        tr = self.loc_manager.tr
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle(tr("Inject.BattlEye.Title", "BattlEye Is Running"))
        box.setText(
            tr(
                "Inject.BattlEye.Warn",
                "BattlEye is active. Injecting while it runs can get your "
                "account banned and will often fail outright.\n\n"
                "This is entirely your decision and at your own risk — "
                "disabling BattlEye in your launcher first is strongly "
                "recommended.",
            )
        )
        proceed = box.addButton(
            tr("Inject.BattlEye.Proceed", "Inject anyway"),
            QMessageBox.ButtonRole.AcceptRole,
        )
        learn = box.addButton(
            tr("Inject.BattlEye.Learn", "How to disable"),
            QMessageBox.ButtonRole.ActionRole,
        )
        cancel = box.addButton(
            tr("Common.Cancel", "Cancel"), QMessageBox.ButtonRole.RejectRole
        )
        box.setDefaultButton(cancel)
        box.exec()

        clicked = box.clickedButton()
        if clicked is learn:
            if self.app_bus is not None:
                self.app_bus.navigate("risks")
            else:
                win = self.window()
                from ui.main_window import MainWindow

                if isinstance(win, MainWindow):
                    win.show_risks_page()
            return False
        return clicked is proceed

    def _inject_logic(
        self,
        pid: int,
        dll_to_inject: str,
        mode_key: str,
        cancel_event: threading.Event | None = None,
    ) -> tuple[str, str]:
        """Contains the actual logic for injecting the DLL."""
        if pid is None or not process_manager.is_process_running(pid):
            raise process_manager.InjectionError("process_gone", mode_key=mode_key)

        if not dll_to_inject:
            raise process_manager.InjectionError("dll_missing", mode_key=mode_key)

        success = process_manager.inject_dll(
            pid, dll_to_inject, cancel_event=cancel_event
        )

        if success:
            return mode_key, dll_to_inject
        raise process_manager.InjectionError("unknown", mode_key=mode_key)

    @Slot(object)
    def on_injection_complete(self, result: object):
        """Callback for when the injection task finishes.

        The worker result carries its own (mode, DLL) identity, so a later
        click or selector change can never make this completion describe a
        different target.
        """
        if not (isinstance(result, tuple) and len(result) == 2):
            logger.warning("Ignoring malformed injection result: %r", result)
            if self._state == self.STATE_INJECTING:
                self._set_state(
                    self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE
                )
            return

        mode_key, injected_path = result
        if not (
            isinstance(mode_key, str)
            and isinstance(injected_path, str)
            and injected_path
        ):
            logger.warning("Ignoring malformed injection result: %r", result)
            if self._state == self.STATE_INJECTING:
                self._set_state(
                    self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE
                )
            return

        if mode_key != self.get_mode().key:
            logger.warning(
                f"Injection finished for mode '{mode_key}', but current mode is '{self.get_mode().key}'. Ignoring."
            )
            if self._state == self.STATE_INJECTING:
                self._set_state(
                    self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE
                )
            return

        if self.dll_to_inject != injected_path:
            logger.warning(
                "Injection finished for '%s', but the selected DLL is now '%s'; "
                "keeping the page ready for the new selection.",
                injected_path,
                self.dll_to_inject,
            )
            self._scan_serial += 1
            self._set_state(self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE)
            return

        self._injected_dll_name = os.path.basename(injected_path)
        self._set_state(self.STATE_INJECTED)
        logger.info(f"Injection finished for mode: {mode_key}")

        self._notify(
            self.loc_manager.tr("Inject.Notify.SuccessTitle", "Injection Successful"),
            self.loc_manager.tr(
                "Inject.Notify.SuccessMsg", "Successfully injected DLL!"
            ),
            icon_type="success",
        )

        if get_config().get_sound_feedback():
            play_success_sound()

        if get_config().get_auto_close():
            logger.info("Auto-close is enabled. Closing YMU in 1.5 seconds...")
            QTimer.singleShot(1500, self._auto_close_app)

    @Slot()
    def _auto_close_app(self):
        win = self.window()
        if win:
            win.close()

    def _launch_error_message(self, error: Exception) -> str | None:
        """Translates launch-specific semantic exceptions on the GUI thread."""
        return map_launch_error(error, self.loc_manager)

    @Slot(Exception)
    def on_task_error(self, error: Exception):
        actual_error = getattr(error, "cause", error)
        err_mode = getattr(error, "mode_key", None) or getattr(
            actual_error, "mode_key", None
        )
        if err_mode and err_mode != self.get_mode().key:
            logger.warning(
                f"Task failed for mode '{err_mode}', but active mode is '{self.get_mode().key}'. Discarding stale error state."
            )
            if self._state == self.STATE_INJECTING:
                self._set_state(
                    self.STATE_APP_RUNNING if self.gta_pid else self.STATE_IDLE
                )
            return

        logger.error(f"A task failed in the background: {actual_error}")
        if self.gta_pid:
            self._set_state(self.STATE_APP_RUNNING)
        else:
            self._set_state(self.STATE_IDLE)
        if isinstance(actual_error, process_manager.InjectionError):
            title, message, duration = self._injection_error_message(actual_error)
            win = self.window()
            action_text = None
            action_callback = None
            if actual_error.reason in ("dll_missing", "module_not_found", "not_a_dll"):
                # A fresh download fixes a missing/incomplete/wrong DLL.
                action_text = self.loc_manager.tr(
                    "Inject.Error.RedownloadAction", "Re-download DLL"
                )
                if self.app_bus is not None:
                    bus = self.app_bus

                    def action_callback() -> None:
                        bus.navigate("download")
                elif win and hasattr(win, "show_download_page"):
                    action_callback = win.show_download_page
            self._notify(
                title,
                message,
                icon_type="error",
                duration=duration,
                action_text=action_text,
                action_callback=action_callback,
            )
            return
        if isinstance(actual_error, PermissionError) or "Access Denied" in str(
            actual_error
        ):
            if process_manager.is_admin():
                # Already elevated — admin rights are not the problem, so a
                # "Restart as Admin" loop (issue #17) would never resolve it.
                # The usual culprit is BattlEye or an edition mismatch.
                msg = self.loc_manager.tr(
                    "Inject.Error.AccessDeniedAdmin",
                    "Injection was denied even with Administrator rights.\n"
                    "This is usually caused by BattlEye or a wrong game edition.\n"
                    "Disable BattlEye in your launcher (see Risks page) and make\n"
                    "sure the Legacy/Enhanced switch matches your game.",
                )
                self._notify(
                    self.loc_manager.tr("Common.Error", "Permission Error"),
                    msg,
                    icon_type="error",
                    duration=12000,
                )
                return
            msg = self.loc_manager.tr(
                "Inject.Error.AccessDenied",
                "Missing permissions to inject into GTA V.\nTry restarting YMU as Administrator.",
            )
            action_text = self.loc_manager.tr("Common.RestartAdmin", "Restart as Admin")
            self._notify(
                self.loc_manager.tr("Common.Error", "Permission Error"),
                msg,
                icon_type="error",
                duration=10000,
                action_text=action_text,
                action_callback=restart_as_admin,
            )
            return
        launch_msg = self._launch_error_message(actual_error)
        if launch_msg:
            self._notify(
                self.loc_manager.tr("Common.Error", "Launch Error"),
                launch_msg,
                icon_type="error",
            )
            return
        self._notify(
            self.loc_manager.tr("Common.Error", "An Error Occurred"),
            str(actual_error),
            icon_type="error",
        )

    def _injection_error_message(
        self, error: "process_manager.InjectionError"
    ) -> tuple[str, str, int]:
        """Maps a classified injection failure to (title, message, duration_ms)."""
        return map_injection_error(error, self.loc_manager)
