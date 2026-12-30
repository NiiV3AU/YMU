# main_window.py - Primary application window coordinating sidebar, pages, and lifecycle.
from __future__ import annotations

import logging
import warnings
from typing import TYPE_CHECKING

from PySide6.QtCore import QSignalBlocker, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QGuiApplication
from PySide6.QtWidgets import (
    QAbstractButton,
    QAbstractItemView,
    QApplication,
    QButtonGroup,
    QFrame,
    QGraphicsDropShadowEffect,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from core import menu_modes, update_checker
from core.config import get_config
from core.menu_modes import get_mode
from core.paths import WINDOW_TITLE, icon
from ui.app_bus import get_app_bus
from ui.pages.download_page import DownloadPage
from ui.pages.inject_page import InjectPage
from ui.pages.risk_page import RiskPage
from ui.pages.settings.base_card import SettingsCard
from ui.pages.settings_page import SettingsPage
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.utils import update_app_icon
from ui.widgets import (
    AboutDialog,
    AnimatedButton,
    AnimatedStackedWidget,
    NotificationManager,
    SidebarIndicator,
    StatefulButton,
    ToggleSwitch,
)

if TYPE_CHECKING:
    from PySide6.QtGui import QCloseEvent

    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

logger = logging.getLogger(__name__)

_DEFAULT_WINDOW_WIDTH = 860
_DEFAULT_WINDOW_HEIGHT = 520

_PAGE_RISKS = 0
_PAGE_DOWNLOAD = 1
_PAGE_INJECT = 2
_PAGE_SETTINGS = 3


class MainWindow(QMainWindow):
    """Primary desktop window hosting navigation, active edition mode, and pages."""

    def __init__(
        self,
        theme_manager: ThemeManager,
        worker_manager: WorkerManager,
        loc_manager: LocalizationManager,
        auto_check: bool = True,
        app_bus: AppBus | None = None,
    ) -> None:
        super().__init__()
        self.theme_manager = theme_manager
        self.worker_manager = worker_manager
        self.loc_manager = loc_manager
        self.app_bus = app_bus or get_app_bus()
        self.config = get_config()
        self.config.save_failed.connect(self.app_bus.config_save_failed.emit)
        self.app_bus.config_save_failed.connect(self._on_config_save_failed)
        self.current_mode = get_mode(self.config.get_mode_key())

        self._user_toggled_mode = False
        self._startup_finalized = False
        self._autodetect_message: str | None = None
        should_autodetect = not self.config.get_mode_user_set()
        self._autodetect_deferred_auto_check = auto_check and should_autodetect

        self.notification_manager = NotificationManager(self, self.theme_manager)

        self.btn_risks: StatefulButton | None = None
        self.btn_download: StatefulButton | None = None
        self.btn_inject: StatefulButton | None = None
        self.btn_settings: StatefulButton | None = None

        self.app_bus.navigate_requested.connect(self._on_bus_navigate)
        self.app_bus.notify_requested.connect(self.notification_manager.show)
        self.app_bus.close_requested.connect(
            self.close, Qt.ConnectionType.UniqueConnection
        )

        self.setWindowTitle(WINDOW_TITLE)
        self._apply_clamped_window_size()

        self.main_widget = QWidget()
        main_layout = QHBoxLayout(self.main_widget)
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(0)

        self.sidebar_widget = QWidget()
        self.sidebar_widget.setObjectName("Sidebar")
        sidebar_layout = QVBoxLayout(self.sidebar_widget)
        sidebar_layout.setContentsMargins(4, 9, 4, 9)
        self.sidebar_widget.setFixedWidth(200)

        self.content_stack = AnimatedStackedWidget(
            duration=240, orientation=Qt.Orientation.Vertical
        )

        main_layout.addWidget(self.sidebar_widget)
        main_layout.addWidget(self.content_stack, stretch=1)
        self.setCentralWidget(self.main_widget)

        self.risk_page = RiskPage(
            theme_manager=self.theme_manager, loc_manager=self.loc_manager
        )
        self.download_page = DownloadPage(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_active_mode,
            auto_check=auto_check and not should_autodetect,
            app_bus=self.app_bus,
        )
        self.inject_page = InjectPage(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_active_mode,
            app_bus=self.app_bus,
        )
        self.settings_page = SettingsPage(
            theme_manager=self.theme_manager,
            worker_manager=self.worker_manager,
            loc_manager=self.loc_manager,
            get_mode=self.get_active_mode,
            app_bus=self.app_bus,
        )

        self.app_bus.mode_changed.connect(self.download_page.on_mode_changed)
        self.app_bus.mode_changed.connect(self.inject_page.on_mode_changed)
        self.app_bus.mode_changed.connect(self.settings_page.on_mode_changed)

        self.content_stack.addWidget(self.risk_page)
        self.content_stack.addWidget(self.download_page)
        self.content_stack.addWidget(self.inject_page)
        self.content_stack.addWidget(self.settings_page)

        self.setup_sidebar(sidebar_layout)
        self.inject_page.injection_active_changed.connect(
            self._on_injection_active_changed
        )

        self.theme_manager.themeChanged.connect(self._apply_card_shadows)
        self._apply_card_shadows(self.theme_manager.current_theme)
        self.on_system_color_scheme_changed()

        self.loc_manager.layout_direction_changed.connect(
            self._on_layout_direction_changed
        )

        if should_autodetect:
            self._maybe_autodetect_edition()

    def _apply_clamped_window_size(self) -> None:
        """Sizes the window to 860x520 clamped against the active screen geometry."""
        screen = self.screen() or QGuiApplication.primaryScreen()
        target_w = _DEFAULT_WINDOW_WIDTH
        target_h = _DEFAULT_WINDOW_HEIGHT
        if screen is not None:
            avail = screen.availableGeometry()
            if avail.width() > 0:
                target_w = min(target_w, avail.width())
            if avail.height() > 0:
                target_h = min(target_h, avail.height())
        self.setFixedSize(QSize(target_w, target_h))

    @Slot(Qt.LayoutDirection)
    def _on_layout_direction_changed(self, new_direction: Qt.LayoutDirection) -> None:
        """Synchronizes global layout direction and theme overrides on language changes."""
        if QApplication.layoutDirection() != new_direction:
            QApplication.setLayoutDirection(new_direction)
        if self.layoutDirection() != new_direction:
            self.setLayoutDirection(new_direction)
        is_rtl = new_direction == Qt.LayoutDirection.RightToLeft
        self.theme_manager.set_rtl(is_rtl)
        self.notification_manager.reposition_notifications()
        self._update_mode_labels()
        if hasattr(self, "sidebar_indicator"):
            self.sidebar_indicator.sync_to_current()
            self.sidebar_indicator.update()

    @staticmethod
    def _card_supports_drop_shadow(card: QFrame) -> bool:
        """Exclude scrolling cards or cards with animated widgets/lists from expensive shadows."""
        parent = card.parentWidget()
        while parent is not None:
            if parent.objectName() == "ScrollContainer" or isinstance(
                parent, QScrollArea
            ):
                return False
            parent = parent.parentWidget()
        return not (
            card.findChildren(AnimatedButton)
            or card.findChildren(QAbstractItemView)
            or card.findChildren(ToggleSwitch)
        )

    @Slot(str)
    def _apply_card_shadows(self, theme: str) -> None:
        """Applies light-theme elevation only to static standalone CardFrames."""
        enable_light = theme == "light"
        for card in self.findChildren(QFrame):
            if card.objectName() != "CardFrame":
                continue
            existing = card.graphicsEffect()
            if not self._card_supports_drop_shadow(card):
                if isinstance(existing, QGraphicsDropShadowEffect):
                    existing.setEnabled(False)
                continue
            if not isinstance(existing, QGraphicsDropShadowEffect):
                existing = QGraphicsDropShadowEffect(card)
                existing.setBlurRadius(24)
                existing.setOffset(0, 4)
                existing.setColor(QColor(60, 70, 90, 40))
                card.setGraphicsEffect(existing)
            existing.setEnabled(enable_light)

    @Slot()
    def finalize_startup_ui(self) -> None:
        """Synchronizes post-show indicator geometry and flushes deferred startup toasts."""
        self._startup_finalized = True
        focused = QApplication.focusWidget()
        if focused is not None:
            focused.clearFocus()
        if hasattr(self, "sidebar_indicator"):
            self.sidebar_indicator.sync_to_current()
            self.sidebar_indicator.show()
            self.sidebar_indicator.lower()
        self.update()

        if self._autodetect_message:
            self._show_autodetect_toast(self._autodetect_message)
            self._autodetect_message = None

    def _show_autodetect_toast(self, message: str) -> None:
        self.notification_manager.show(
            self.loc_manager.tr("Common.Info", "Information"),
            message,
            icon_type="info",
            duration=8000,
        )

    def setup_sidebar(self, layout: QVBoxLayout) -> None:
        self.button_group = QButtonGroup(self)
        self.button_group.setExclusive(True)
        self.button_group.idClicked.connect(self._on_sidebar_button_clicked)

        sidebar_parent = layout.parentWidget()
        if sidebar_parent is not None:
            self.sidebar_indicator = SidebarIndicator(
                sidebar_parent, self.theme_manager
            )
            self.sidebar_indicator.lower()

        sidebar_colors = {
            "color_normal": (DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            "color_hover": (DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
            "color_checked": (DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        }

        btn_risks = StatefulButton(
            f"  {self.loc_manager.tr('Sidebar.Risks')}",
            theme_manager=self.theme_manager,
            icon_path=icon("triangle-alert.svg"),
            **sidebar_colors,
        )
        btn_risks.setCheckable(True)
        btn_risks.setObjectName("SidebarButton")
        btn_risks.setToolTip(
            self.loc_manager.tr(
                "Sidebar.Tooltip.Risks", "Show important warnings and information"
            )
        )
        self.btn_risks = btn_risks

        btn_download = StatefulButton(
            f"  {self.loc_manager.tr('Sidebar.Download')}",
            theme_manager=self.theme_manager,
            icon_path=icon("download.svg"),
            **sidebar_colors,
        )
        btn_download.setCheckable(True)
        btn_download.setObjectName("SidebarButton")
        self.btn_download = btn_download

        btn_inject = StatefulButton(
            f"  {self.loc_manager.tr('Sidebar.Inject')}",
            theme_manager=self.theme_manager,
            icon_path=icon("syringe.svg"),
            **sidebar_colors,
        )
        btn_inject.setCheckable(True)
        btn_inject.setObjectName("SidebarButton")
        self.btn_inject = btn_inject

        btn_settings = StatefulButton(
            f"  {self.loc_manager.tr('Sidebar.Settings')}",
            theme_manager=self.theme_manager,
            icon_path=icon("settings.svg"),
            **sidebar_colors,
        )
        btn_settings.setCheckable(True)
        btn_settings.setObjectName("SidebarButton")
        self.btn_settings = btn_settings

        for btn, page_id in (
            (btn_risks, _PAGE_RISKS),
            (btn_download, _PAGE_DOWNLOAD),
            (btn_inject, _PAGE_INJECT),
            (btn_settings, _PAGE_SETTINGS),
        ):
            layout.addWidget(btn)
            self.button_group.addButton(btn, page_id)
        layout.addStretch()

        self._setup_mode_switch(layout)

        self.footer_button = StatefulButton(
            f"YMU {update_checker.LOCAL_VERSION}\n© NiiV3AU",
            theme_manager=self.theme_manager,
        )
        self.footer_button.setObjectName("SidebarFooter")
        self.footer_button.clicked.connect(self.show_about_dialog)
        self.footer_button.setToolTip(
            self.loc_manager.tr(
                "About.Tooltip",
                "View project information, dependencies, and open-source licenses",
            )
        )

        layout.addWidget(self.footer_button)

        self.setTabOrder(btn_risks, btn_download)
        self.setTabOrder(btn_download, btn_inject)
        self.setTabOrder(btn_inject, btn_settings)
        self.setTabOrder(btn_settings, self.mode_toggle)
        self.setTabOrder(self.mode_toggle, self.footer_button)

        btn_risks.setChecked(True)
        if hasattr(self, "sidebar_indicator"):
            self.sidebar_indicator.move_to_button(btn_risks, animate=False)

        btn_risks.clicked.connect(self._show_risk_page)
        btn_download.clicked.connect(self._show_download_page)
        btn_inject.clicked.connect(self._show_inject_page)
        btn_settings.clicked.connect(self._show_settings_page)

    @Slot()
    def show_about_dialog(self) -> None:
        """Displays the modal About and Open Source Licenses dialog."""
        dialog = AboutDialog(
            theme_manager=self.theme_manager,
            loc_manager=self.loc_manager,
            parent=self,
        )
        dialog.exec()
        dialog.deleteLater()

    @Slot()
    def show_download_page(self) -> None:
        if self.btn_download is not None:
            self.btn_download.click()

    @Slot()
    def show_risks_page(self) -> None:
        if self.btn_risks is not None:
            self.btn_risks.click()

    @Slot()
    def show_inject_page(self) -> None:
        if self.btn_inject is not None:
            self.btn_inject.click()

    @Slot()
    def show_settings_page(self) -> None:
        if self.btn_settings is not None:
            self.btn_settings.click()

    @Slot(str)
    def _on_bus_navigate(self, page_name: str) -> None:
        """Handles decoupled navigation requests from AppBus."""
        target = page_name.lower().strip()
        if target in ("inject", "home"):
            self.show_inject_page()
        elif target in ("download", "downloads"):
            self.show_download_page()
        elif target in ("risks", "risk"):
            self.show_risks_page()
        elif target in ("settings", "preferences"):
            self.show_settings_page()
        elif target == "battleye":
            self.show_settings_page()
            self.settings_page.scroll_to_battleye_switch()

    def _setup_mode_switch(self, layout: QVBoxLayout) -> None:
        """Builds the Legacy/Enhanced edition switch at the bottom of the sidebar."""
        mode_frame = QFrame()
        mode_layout = QHBoxLayout(mode_frame)
        mode_layout.setContentsMargins(10, 4, 10, 4)

        self.mode_legacy_label = QLabel(
            self.loc_manager.tr("Sidebar.Mode.Legacy", "Legacy")
        )
        self.mode_legacy_label.setObjectName("ModeLegacyLabel")
        self.mode_enhanced_label = QLabel(
            self.loc_manager.tr("Sidebar.Mode.Enhanced", "E&E")
        )
        self.mode_enhanced_label.setObjectName("ModeEnhancedLabel")

        self.mode_toggle = ToggleSwitch(
            variant="sidebar", theme_manager=self.theme_manager
        )
        self.mode_toggle.setToolTip(
            self.loc_manager.tr(
                "Sidebar.Mode.Tooltip",
                "Switch between YimMenu (Legacy) and YimMenuV2 (Enhanced)",
            )
        )

        mode_layout.addWidget(self.mode_legacy_label)
        mode_layout.addStretch()
        mode_layout.addWidget(self.mode_toggle)
        mode_layout.addStretch()
        mode_layout.addWidget(self.mode_enhanced_label)

        layout.addWidget(mode_frame)

        with QSignalBlocker(self.mode_toggle):
            self.mode_toggle.setChecked(self.current_mode.key == "enhanced")
        self._update_mode_labels()

        self.mode_toggle.toggled.connect(self._on_mode_toggled)
        self.theme_manager.themeChanged.connect(
            self._on_theme_changed_update_mode_labels
        )

    @Slot(str)
    def _on_theme_changed_update_mode_labels(self, _theme: str | None = None) -> None:
        self._update_mode_labels()

    def _update_mode_labels(self) -> None:
        """Highlights the active edition using dynamic property selectors."""
        is_enhanced = self.current_mode.key == "enhanced"
        for label, active in (
            (self.mode_legacy_label, not is_enhanced),
            (self.mode_enhanced_label, is_enhanced),
        ):
            SettingsCard._refresh_dynamic_property(
                label, "active", "true" if active else "false"
            )

    @Slot(bool)
    def _on_injection_active_changed(self, active: bool) -> None:
        """Locks the edition switch while an injection is in flight."""
        self.mode_toggle.setEnabled(not active)

    @Slot(bool)
    def _on_mode_toggled(self, checked: bool) -> None:
        """Persists the new mode with rollback on write failure and notifies pages."""
        key = "enhanced" if checked else "legacy"
        if self.inject_page.is_injecting():
            logger.warning("Blocked edition switch while an injection is running.")
            with QSignalBlocker(self.mode_toggle):
                self.mode_toggle.setChecked(self.current_mode.key == "enhanced")
            return

        self._user_toggled_mode = True
        if not self.config.get_mode_user_set():
            self.config.set("mode_user_set", True)
        if key == self.current_mode.key:
            return

        if not self.config.set("mode", key):
            with QSignalBlocker(self.mode_toggle):
                self.mode_toggle.setChecked(self.current_mode.key == "enhanced")
            return

        self.current_mode = get_mode(key)
        self._update_mode_labels()
        logger.info(f"Mode switched to: {self.current_mode.display_name}")
        self.app_bus.mode_changed.emit(self.current_mode)

    @staticmethod
    def _detect_installed_modes_worker() -> list[str]:
        try:
            return menu_modes.detect_installed_modes()
        except OSError as e:
            logger.warning(f"Edition auto-detection failed: {e}")
            return []

    def _maybe_autodetect_edition(self) -> None:
        """Runs first-run edition detection asynchronously without blocking UI startup."""
        if self.config.get_mode_user_set():
            return
        started = self.worker_manager.run_exclusive(
            "autodetect_edition",
            self._detect_installed_modes_worker,
            on_finished=self._on_autodetect_finished,
            on_error=self._on_autodetect_error,
        )
        if not started and self._autodetect_deferred_auto_check:
            self._autodetect_deferred_auto_check = False
            self.download_page.trigger_update_check()

    @Slot(object)
    def _on_autodetect_finished(self, detected: object) -> None:
        trigger_check = self._autodetect_deferred_auto_check
        self._autodetect_deferred_auto_check = False

        if (
            not self._user_toggled_mode
            and not self.config.get_mode_user_set()
            and not self.inject_page.is_injecting()
            and isinstance(detected, (list, tuple))
        ):
            if len(detected) == 1 and isinstance(detected[0], str):
                detected_key = detected[0]
                if detected_key != self.current_mode.key and self.config.set(
                    "mode", detected_key
                ):
                    new_mode = get_mode(detected_key)
                    logger.info(
                        f"Auto-detected {new_mode.display_name}; selecting it automatically."
                    )
                    self.current_mode = new_mode
                    with QSignalBlocker(self.mode_toggle):
                        self.mode_toggle.setChecked(self.current_mode.key == "enhanced")
                    self._update_mode_labels()
                    self.app_bus.mode_changed.emit(self.current_mode)

                    msg = self.loc_manager.tr(
                        "Sidebar.Mode.AutoDetected",
                        "Detected {0} — selected it automatically.\n"
                        "Use the sidebar switch to change it.",
                    ).format(new_mode.display_name)
                    if self._startup_finalized:
                        self._show_autodetect_toast(msg)
                    else:
                        self._autodetect_message = msg
            elif len(detected) > 1:
                logger.info("Both GTA V editions detected; keeping the saved mode.")

        if trigger_check:
            self.download_page.trigger_update_check()

    @Slot(Exception)
    def _on_autodetect_error(self, error: Exception) -> None:
        logger.warning(f"Edition auto-detection worker failed: {error}")
        if self._autodetect_deferred_auto_check:
            self._autodetect_deferred_auto_check = False
            self.download_page.trigger_update_check()

    @Slot(str, str)
    def _on_config_save_failed(self, key_path: str, error_msg: str) -> None:
        logger.error(f"Failed to persist config key '{key_path}' to disk: {error_msg}")
        self.notification_manager.show(
            self.loc_manager.tr("Common.Error", "Error"),
            self.loc_manager.tr(
                "Common.Notify.ConfigSaveFailed",
                "Failed to save setting to disk.",
            ),
            icon_type="error",
        )

    def get_active_mode(self) -> menu_modes.MenuMode:
        return self.current_mode

    @Slot(int)
    def _on_sidebar_button_clicked(self, button_id: int) -> None:
        QTimer.singleShot(0, self, self._update_sidebar_icons)
        btn = self.button_group.button(button_id)
        if hasattr(self, "sidebar_indicator") and isinstance(btn, QAbstractButton):
            self.sidebar_indicator.move_to_button(btn, animate=True)

    @Slot()
    def _update_sidebar_icons(self) -> None:
        for b in self.button_group.buttons():
            if isinstance(b, StatefulButton):
                b.updateIcon()

    @Slot()
    def _show_risk_page(self) -> None:
        self.content_stack.setCurrentWidget(self.risk_page)

    @Slot()
    def _show_download_page(self) -> None:
        self.content_stack.setCurrentWidget(self.download_page)

    @Slot()
    def _show_inject_page(self) -> None:
        self.content_stack.setCurrentWidget(self.inject_page)

    @Slot()
    def _show_settings_page(self) -> None:
        self.content_stack.setCurrentWidget(self.settings_page)

    @Slot()
    def on_system_color_scheme_changed(self) -> None:
        app = QApplication.instance()
        if isinstance(app, QApplication):
            update_app_icon(app, self, theme=self.theme_manager.current_theme)

    def closeEvent(self, event: QCloseEvent) -> None:
        """Cleanly handle application window closing."""
        logger.info("MainWindow closeEvent received; shutting down background workers.")
        self.settings_page.appearance_card.flush_pending_language_change(notify=False)
        self.settings_page.lua_card.cleanup()

        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)
            try:
                self.config.save_failed.disconnect(self.app_bus.config_save_failed.emit)
            except (RuntimeError, TypeError):
                pass
            for sig, slot in (
                (self.app_bus.config_save_failed, self._on_config_save_failed),
                (self.app_bus.navigate_requested, self._on_bus_navigate),
                (self.app_bus.notify_requested, self.notification_manager.show),
                (self.app_bus.close_requested, self.close),
                (self.app_bus.mode_changed, self.download_page.on_mode_changed),
                (self.app_bus.mode_changed, self.inject_page.on_mode_changed),
                (self.app_bus.mode_changed, self.settings_page.on_mode_changed),
            ):
                try:
                    sig.disconnect(slot)
                except (RuntimeError, TypeError):
                    pass

        # A second start recognizes a closing YMU by its hidden window.
        self.hide()
        if not self.worker_manager.cleanup(timeout_ms=1000):
            logger.warning(
                "WorkerManager did not finish all background tasks within closeEvent budget."
            )
        event.accept()
