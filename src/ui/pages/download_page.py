# download_page.py - Handles downloading and updating YimMenu DLLs.
import logging
import os
import threading
from typing import TYPE_CHECKING

import requests
from PySide6.QtCore import QObject, QSize, Qt, QTimer, Slot
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QFrame,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QVBoxLayout,
    QWidget,
)

from core import release_service
from core.config import get_config
from core.menu_modes import MODES, MenuMode
from core.models import (
    ContextualError,
    DownloadTaskResult,
    TaskContext,
    UpdateCheckResult,
)
from core.paths import YMU_DLL_DIR, icon
from ui.app_bus import get_app_bus
from ui.styles.tokens import DARK_PALETTE, LIGHT_PALETTE
from ui.utils import play_success_sound
from ui.widgets.buttons import AnimatedButton, StatefulButton
from ui.widgets.dialogs import InfoDialog

if TYPE_CHECKING:
    from core.worker_manager import WorkerManager
    from ui.app_bus import AppBus
    from ui.i18n.localization_manager import LocalizationManager
    from ui.styles.theme_manager import ThemeManager

logger = logging.getLogger(__name__)


class _DownloadProgressRelay(QObject):
    """Marshals queued int progress signals to DownloadPage with fixed mode_key affinity."""

    def __init__(self, page: "DownloadPage", mode_key: str) -> None:
        super().__init__(page)
        self._page = page
        self._mode_key = mode_key

    @Slot(int)
    def on_progress(self, percentage: int) -> None:
        self._page.update_download_progress(percentage, self._mode_key)


class DownloadPage(QWidget):
    STATUS_UPTODATE = "STATUS_UPTODATE"
    STATUS_DOWNLOAD = "STATUS_DOWNLOAD"
    STATUS_UPDATE = "STATUS_UPDATE"

    def __init__(
        self,
        theme_manager: "ThemeManager",
        worker_manager: "WorkerManager",
        loc_manager: "LocalizationManager",
        get_mode,
        parent: QWidget | None = None,
        auto_check: bool = True,
        app_bus: "AppBus | None" = None,
    ):
        super().__init__(parent)
        self.theme_manager = theme_manager
        self.worker_manager = worker_manager
        self.loc_manager = loc_manager
        self.get_mode = get_mode
        self.app_bus = app_bus or get_app_bus()

        # latest_release_data is set only on the GUI thread from the last matching check.
        self.latest_release_data = None
        self._check_seq: dict[str, int] = {}
        self._active_downloads: dict[str, tuple[str, int]] = {}
        self._progress_relays: dict[str, _DownloadProgressRelay] = {}

        self.is_download_ready = False

        self.info_button = StatefulButton(
            "",
            theme_manager=self.theme_manager,
            icon_path=icon("circle-help.svg"),
            color_normal=(DARK_PALETTE.text_muted, LIGHT_PALETTE.text_muted),
            color_hover=(DARK_PALETTE.text_primary, LIGHT_PALETTE.text_primary),
        )
        self.info_button.setObjectName("InfoButton")
        self.info_button.setToolTip(
            self.loc_manager.tr(
                "Download.Tooltip.Help", "Show help for DLL and FSL installation"
            )
        )
        self.info_button.setIconSize(QSize(20, 20))

        self.channel_label = QLabel(self.get_mode().display_name)
        self.channel_label.setTextFormat(Qt.TextFormat.PlainText)
        self.channel_label.setObjectName("SettingsTitle")
        self.channel_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.channel_label.setToolTip(
            self.loc_manager.tr(
                "Download.Tooltip.ActiveChannel",
                "Active edition — change it with the Legacy/Enhanced switch in the sidebar",
            )
        )
        self.status_label = QLabel(
            self.loc_manager.tr(
                "Download.Status.Initial", "Select a channel to check for updates."
            )
        )
        self.status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.status_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.status_label.setWordWrap(True)
        self.status_label.setMaximumWidth(580)

        self.download_button = AnimatedButton(
            self.loc_manager.tr("Download.Btn.Check", "Check for Updates"),
            theme_manager=self.theme_manager,
        )
        self.download_button.setMinimumWidth(160)
        self.download_button.setMinimumHeight(44)
        self.download_button.setEnabled(True)

        header_layout = QHBoxLayout()
        header_layout.addStretch()
        header_layout.addWidget(self.info_button)

        self.card_frame = QFrame()
        self.card_frame.setObjectName("CardFrame")
        card_layout = QVBoxLayout(self.card_frame)
        card_layout.setSpacing(16)
        card_layout.addWidget(self.channel_label)
        card_layout.addWidget(self.status_label)
        card_layout.addWidget(
            self.download_button, alignment=Qt.AlignmentFlag.AlignCenter
        )

        centering_layout = QHBoxLayout()
        centering_layout.addStretch()
        centering_layout.addWidget(self.card_frame)
        centering_layout.addStretch()

        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(10, 10, 10, 10)
        main_layout.addLayout(header_layout)
        main_layout.addStretch()
        main_layout.addLayout(centering_layout)
        main_layout.addStretch()

        self.info_button.clicked.connect(self.show_download_info_dialog)
        self.download_button.clicked.connect(self._on_download_button_clicked)

        self.setTabOrder(self.download_button, self.info_button)

        if auto_check:
            self.trigger_update_check()

    def showEvent(self, event: QShowEvent) -> None:
        """Refresh update status if the local DLL was deleted or altered while away."""
        super().showEvent(event)
        mode = self.get_mode()
        if mode.key in self._active_downloads:
            return
        dll_path = os.path.join(YMU_DLL_DIR, mode.dll_name)
        if not self.download_button.isEnabled() and not self._is_dll_current(dll_path):
            logger.info(
                f"DownloadPage shown: local DLL '{dll_path}' missing or altered; re-checking."
            )
            self.trigger_update_check()

    def _is_dll_current(self, dll_path: str) -> bool:
        if not os.path.isfile(dll_path):
            return False
        release = self.latest_release_data
        if release is None or not release.checksum:
            return True
        return release_service.get_local_sha256(dll_path) == release.checksum

    @Slot(object)
    def on_mode_changed(self, mode: MenuMode):
        """Slot: the sidebar switch changed the active edition."""
        self.channel_label.setText(mode.display_name)
        self.download_button.reset_progress()
        if mode.key in self._active_downloads:
            asset_name, pct = self._active_downloads[mode.key]
            self.is_download_ready = False
            self.status_label.setText(
                f"{self.loc_manager.tr('Download.Status.Downloading', 'Downloading')} {asset_name}..."
            )
            self.download_button.setEnabled(False)
            self.download_button.setText(
                self.loc_manager.tr("Download.Btn.Downloading", "Downloading...")
            )
            self.download_button.stop_animation()
            self.download_button.set_progress(pct / 100.0)
            return
        self.trigger_update_check()

    @Slot()
    def _on_download_button_clicked(self):
        """This handler decides what happens when you click."""
        if self.is_download_ready:
            self.start_download()
        else:
            self.trigger_update_check()

    def trigger_update_check(self):
        """Starts the update check for the currently selected channel."""
        mode = self.get_mode()
        mode_key = mode.key
        if mode_key in self._active_downloads:
            logger.info(
                f"Download in progress for '{mode_key}'; skipping update check."
            )
            return

        self.is_download_ready = False
        self._pending_uptodate_mode_key = None
        self.download_button.reset_progress()

        self.status_label.setText(
            self.loc_manager.tr("Download.Status.Checking", "Checking for updates...")
        )
        self.download_button.setEnabled(False)
        self.download_button.setText(
            self.loc_manager.tr("Download.Btn.Checking", "Checking...")
        )

        provider = release_service.GitHubAPIProvider(
            repository=mode.repo, asset_name=mode.dll_name
        )
        local_dll_path = os.path.join(YMU_DLL_DIR, mode.dll_name)
        prev_seq = self._check_seq.get(mode_key, 0)
        seq = prev_seq + 1
        self._check_seq[mode_key] = seq

        started = self.worker_manager.run_exclusive(
            f"update_check_{mode_key}",
            self._update_check_logic,
            provider,
            mode.repo,
            local_dll_path,
            mode_key,
            seq,
            context=TaskContext(mode_key=mode_key, seq=seq),
            pass_cancel_event=True,
            on_finished=self._handle_update_check_result,
            on_error=self._handle_worker_error,
        )
        if not started:
            self._check_seq[mode_key] = prev_seq
            logger.info(
                f"Update check for '{mode_key}' already in progress; skipping duplicate."
            )

    def _notify(self, title: str, message: str, **kwargs):
        self.app_bus.notify(title, message, **kwargs)

    @Slot(int)
    @Slot(int, str)
    def update_download_progress(
        self, percentage: int, mode_key: str | None = None
    ) -> None:
        if mode_key is not None:
            if mode_key in self._active_downloads:
                asset_name, _ = self._active_downloads[mode_key]
                self._active_downloads[mode_key] = (asset_name, percentage)
            if mode_key != self.get_mode().key:
                return
        self.download_button.set_progress(percentage / 100.0)

    @Slot()
    def show_download_info_dialog(self):
        """Creates and displays the info dialog for the download page."""

        dll_info_default = (
            "1. Click on [Download]\n"
            "2. Wait for the download to finish\n"
            "3. The file is in the '%LOCALAPPDATA%/YMU/dll' folder\n\n"
            "If your antivirus removes the file, add an exception\n"
            "for this file only. Keep your antivirus enabled."
        )
        dll_info_text = self.loc_manager.tr("Download.Help.DllSteps", dll_info_default)

        fsl_info_default = (
            "1. Download FSL (link provided in the Risks tab)\n"
            "2. Open your GTA V directory\n"
            "3. Drop the WINMM.dll in the folder\n"
            "   (filename MUST be exactly 'WINMM.dll')\n"
            "4. Disable BattlEye in the Rockstar Games Launcher\n"
            "5. Done!"
        )
        fsl_info_text = self.loc_manager.tr("Download.Help.FslSteps", fsl_info_default)

        content = {"DLL": dll_info_text, "FSL": fsl_info_text}

        dialog = InfoDialog(
            title=self.loc_manager.tr("Download.Help.Title", "DLL & FSL Info"),
            content=content,
            theme_manager=self.theme_manager,
            parent=self,
        )
        dialog.exec()

    def _update_check_logic(
        self,
        provider,
        repo_path: str,
        local_dll_path: str,
        mode_key: str,
        seq: int,
        cancel_event: threading.Event | None = None,
    ) -> UpdateCheckResult:
        """Fetches the latest release data in a background worker task.
        Relies on the release_service SSoT cache (in-memory + disk ETag).
        Returns UpdateCheckResult carrying mode identity and sequence number.
        """
        try:
            logger.info(f"Checking latest release for {repo_path}.")
            release_data = provider.get_latest_release(cancel_event=cancel_event)

            if not release_data:
                raise RuntimeError("Failed to fetch release data from GitHub.")

            status = self._compare_checksums(release_data, local_dll_path)
            return UpdateCheckResult(
                mode_key=mode_key,
                status=status,
                release_data=release_data,
                seq=seq,
            )
        except Exception as e:
            raise ContextualError(e, mode_key=mode_key, seq=seq) from e

    def _compare_checksums(self, release_data, local_dll_path: str):
        """Pure helper: map the release checksum vs the local DLL to a status.

        No local DLL means "download". "Up-to-date" is reported only when the
        local file matches a real remote checksum. Anything else (a mismatch,
        or a release whose notes carry no SHA256) counts as "update available",
        which avoids a ``None == None`` false "up-to-date" that would strand a
        fresh user with the download button disabled."""
        local_checksum = release_service.get_local_sha256(local_dll_path)

        if local_checksum is None:
            return self.STATUS_DOWNLOAD
        if release_data.checksum and local_checksum == release_data.checksum:
            return self.STATUS_UPTODATE
        if not release_data.checksum:
            logger.warning(
                "Remote release has no SHA256; cannot confirm the local DLL is "
                "current, so offering an update instead of 'up-to-date'."
            )
        return self.STATUS_UPDATE

    @Slot(object)
    def _handle_update_check_result(self, result):
        if isinstance(result, UpdateCheckResult):
            mode_key, status, release_data, seq = (
                result.mode_key,
                result.status,
                result.release_data,
                result.seq,
            )
        else:
            mode_key, status, release_data, seq = result

        current_seq = self._check_seq.get(mode_key, 0)
        if seq != current_seq:
            logger.info(
                f"Discarding stale check result for '{mode_key}' with sequence {seq}; current sequence is {current_seq}."
            )
            return
        # Discard a check whose edition is no longer selected (the user toggled
        # the sidebar switch while it was in flight); a fresh check for the
        # current edition is already running.
        if mode_key != self.get_mode().key:
            logger.info(f"Discarding stale update-check result for '{mode_key}'.")
            return
        self.latest_release_data = release_data
        if status == self.STATUS_UPTODATE:
            self.is_download_ready = False
            self.status_label.setText(
                self.loc_manager.tr(
                    "Download.Status.UpToDate", "YimMenu is up-to-date."
                )
            )
            self.download_button.setText(
                self.loc_manager.tr("Download.Btn.UpToDate", "Up-to-date")
            )
            self.download_button.setEnabled(False)

        elif status in [self.STATUS_DOWNLOAD, self.STATUS_UPDATE]:
            self.is_download_ready = True
            self.status_label.setText(
                self.loc_manager.tr(
                    "Download.Status.NewVersion", "A new version is available!"
                )
            )

            btn_key = (
                "Download.Btn.Update"
                if status == self.STATUS_UPDATE
                else "Download.Btn.Download"
            )
            self.download_button.setText(self.loc_manager.tr(btn_key))
            self.download_button.setEnabled(True)

            title_fmt = self.loc_manager.tr("Download.Notify.UpdateTitle", "{0} Update")
            self._notify(
                title_fmt.format(self.get_mode().display_name),
                self.loc_manager.tr(
                    "Download.Notify.NewVersion", "A new version is ready."
                ),
                icon_type="info",
            )

    def _clear_download_tracking(self, mode_key: str | None) -> None:
        if not mode_key:
            return
        self._active_downloads.pop(mode_key, None)
        relay = self._progress_relays.pop(mode_key, None)
        if relay is not None:
            relay.deleteLater()

    @Slot(Exception)
    def _handle_worker_error(self, error: Exception):
        """Callback for any error originating from the worker."""
        actual_error = error.cause if isinstance(error, ContextualError) else error
        err_seq = getattr(error, "seq", None)
        err_mode_key = getattr(error, "mode_key", None)
        if err_seq is None:
            self._clear_download_tracking(err_mode_key or self.get_mode().key)
        seq_mode_key = err_mode_key or self.get_mode().key
        current_seq = self._check_seq.get(seq_mode_key, 0)
        if err_seq is not None and err_seq != current_seq:
            logger.info(
                f"Discarding stale download error for '{seq_mode_key}' with sequence {err_seq}; "
                f"current sequence is {current_seq}."
            )
            return
        if err_mode_key and err_mode_key != self.get_mode().key:
            logger.info(
                f"Discarding stale download error for '{err_mode_key}'; "
                f"active mode is '{self.get_mode().key}'."
            )
            if err_seq is None:
                self._notify(
                    MODES[err_mode_key].display_name,
                    self._error_text(actual_error),
                    icon_type="error",
                )
            return

        self.is_download_ready = False
        self.download_button.reset_progress()
        self.status_label.setText(
            self.loc_manager.tr(
                "Download.Status.Error", "An error occurred. Please try again."
            )
        )
        self.download_button.setText(
            self.loc_manager.tr("Download.Btn.Retry", "Retry Check")
        )
        self.download_button.setEnabled(True)

        self._notify(
            self.loc_manager.tr("Common.Error", "Error"),
            self._error_text(actual_error),
            icon_type="error",
        )

    def _error_text(self, actual_error: Exception) -> str:
        if isinstance(actual_error, release_service.RateLimitException):
            if actual_error.wait_minutes:
                err_msg = self.loc_manager.tr(
                    "Download.Error.RateLimited",
                    "GitHub API rate limit reached. Please try again in {0} minutes.",
                ).format(actual_error.wait_minutes)
            else:
                err_msg = self.loc_manager.tr(
                    "Download.Error.RateLimitedGeneric",
                    "GitHub API rate limit reached. Please try again later.",
                )
        elif isinstance(actual_error, release_service.FileLockedException):
            err_msg = self.loc_manager.tr(
                "Download.Error.FileLocked",
                "YimMenu.dll is currently in use by GTA V or another process. Please close GTA V and try again.",
            )
        elif isinstance(actual_error, release_service.SecurityException):
            err_msg = self.loc_manager.tr(
                "Download.Error.SecurityError",
                "Security verification failed: {0}",
            ).format(actual_error)
        elif isinstance(actual_error, requests.RequestException) and not isinstance(
            actual_error, (requests.HTTPError, requests.JSONDecodeError)
        ):
            err_msg = self.loc_manager.tr(
                "Download.Error.NetworkError",
                "Network error while contacting GitHub. Please check your internet connection and try again.",
            )
        elif isinstance(actual_error, (requests.RequestException, ValueError)):
            err_msg = self.loc_manager.tr(
                "Download.Error.InvalidResponse",
                "Received an invalid response from GitHub. Please try again later.",
            )
        else:
            err_msg = f"{self.loc_manager.tr('Download.Notify.CheckFailed', 'Failed to check for updates')}: {actual_error}"
        return err_msg

    def start_download(self):
        """Starts the download process."""
        mode_key = self.get_mode().key
        if mode_key in self._active_downloads:
            logger.info(
                f"Download already active for '{mode_key}'; skipping duplicate."
            )
            return

        if not self.latest_release_data:
            self._handle_worker_error(
                RuntimeError("No release information to start download.")
            )
            return

        release_data = self.latest_release_data

        if not release_data.checksum:
            tr = self.loc_manager.tr
            box = QMessageBox(self)
            box.setIcon(QMessageBox.Icon.Warning)
            box.setWindowTitle(
                tr("Download.Dialog.UnverifiedTitle", "Unverified DLL Download")
            )
            box.setText(
                tr(
                    "Download.Dialog.UnverifiedPrompt",
                    "No SHA256 checksum was provided with this release.\n\n"
                    "YMU cannot verify the integrity or authenticity of the file.\n\n"
                    "Do you want to download it anyway?",
                )
            )
            proceed = box.addButton(
                tr("Download.Dialog.DownloadAnyway", "Download anyway"),
                QMessageBox.ButtonRole.AcceptRole,
            )
            cancel = box.addButton(
                tr("Common.Cancel", "Cancel"), QMessageBox.ButtonRole.RejectRole
            )
            box.setDefaultButton(cancel)
            box.exec()
            if box.clickedButton() is not proceed:
                return

        self.is_download_ready = False
        self.status_label.setText(
            f"{self.loc_manager.tr('Download.Status.Downloading', 'Downloading')} {release_data.asset_name}..."
        )
        self.download_button.setEnabled(False)
        self.download_button.setText(
            self.loc_manager.tr("Download.Btn.Downloading", "Downloading...")
        )
        self.download_button.stop_animation()
        self.download_button.update()

        # Capture the release and current mode on the GUI thread so a later mode
        # switch cannot swap it out from under the running download.
        self._active_downloads[mode_key] = (release_data.asset_name, 0)
        relay = _DownloadProgressRelay(self, mode_key)
        self._progress_relays[mode_key] = relay
        try:
            started = self.worker_manager.run_exclusive(
                f"download_{mode_key}",
                self._download_logic,
                release_data,
                mode_key,
                context=TaskContext(mode_key=mode_key),
                pass_progress=True,
                pass_cancel_event=True,
                on_finished=self._handle_download_result,
                on_error=self._handle_worker_error,
                on_progress=relay.on_progress,
            )
        except Exception:
            self._clear_download_tracking(mode_key)
            self.download_button.reset_progress()
            self.download_button.setEnabled(True)
            self.is_download_ready = True
            self.download_button.setText(
                self.loc_manager.tr("Download.Btn.Update", "Update")
            )
            raise
        if not started:
            self._clear_download_tracking(mode_key)
            self.download_button.reset_progress()
            self.download_button.setEnabled(True)
            self.is_download_ready = True
            self.download_button.setText(
                self.loc_manager.tr("Download.Btn.Update", "Update")
            )
            logger.info(
                f"Download for '{mode_key}' could not start or is already running."
            )

    def _download_logic(
        self,
        release_data,
        mode_key: str,
        progress_signal=None,
        cancel_event: threading.Event | None = None,
    ) -> DownloadTaskResult:
        """Runs in the background and executes the download."""
        try:
            success, is_verified = release_service.download_and_verify_release(
                release_data, progress_signal, cancel_event=cancel_event
            )
            return DownloadTaskResult(mode_key, success, is_verified)
        except Exception as e:
            raise ContextualError(e, mode_key=mode_key) from e

    @Slot(object)
    def _handle_download_result(self, result: object):
        if isinstance(result, DownloadTaskResult):
            mode_key = result.mode_key
            success = result.success
            is_verified = result.is_verified
        elif isinstance(result, tuple) and len(result) == 3:
            raw_key, success, is_verified = result
            if not isinstance(raw_key, str):
                self._clear_download_tracking(self.get_mode().key)
                return
            mode_key = raw_key
        else:
            self._clear_download_tracking(self.get_mode().key)
            return

        self._clear_download_tracking(mode_key)
        if success:
            self.app_bus.dll_downloaded.emit()

        if mode_key != self.get_mode().key:
            self._notify_other_edition(mode_key, bool(success), bool(is_verified))
            return

        if success:
            if get_config().get_sound_feedback():
                play_success_sound()
            self.download_button.set_progress(1.0)
            status_text = (
                self.loc_manager.tr(
                    "Download.Status.Success", "Download successful and verified!"
                )
                if is_verified
                else self.loc_manager.tr(
                    "Download.Status.SuccessUnverified",
                    "Download successful (unverified)!",
                )
            )
            self.status_label.setText(status_text)

            msg_text = (
                self.loc_manager.tr(
                    "Download.Notify.SuccessMsg",
                    "DLL downloaded. Its checksum matches the one on GitHub.",
                )
                if is_verified
                else self.loc_manager.tr(
                    "Download.Notify.SuccessMsgUnverified",
                    "DLL downloaded successfully, but could not be verified (no remote checksum).",
                )
            )
            self._notify(
                self.loc_manager.tr(
                    "Download.Notify.SuccessTitle", "Download Complete"
                ),
                msg_text,
                icon_type="success",
            )

            self._pending_uptodate_mode_key = mode_key
            QTimer.singleShot(400, self, self._on_download_success_timer)
        else:
            self.download_button.reset_progress()
            self._notify(
                self.loc_manager.tr("Download.Notify.FailedTitle", "Download Failed"),
                self.loc_manager.tr(
                    "Download.Status.Failed", "Download failed. Check logs."
                ),
                icon_type="error",
            )
            self.status_label.setText(
                self.loc_manager.tr(
                    "Download.Status.Failed", "Download failed. Check logs."
                )
            )
            self.download_button.setEnabled(True)
            self.download_button.setText(
                self.loc_manager.tr("Download.Btn.Retry", "Retry Check")
            )
            self.is_download_ready = False

    def _notify_other_edition(
        self, mode_key: str, success: bool, is_verified: bool
    ) -> None:
        """The page shows the selected edition, so the other one only gets a toast."""
        if not success:
            text = self.loc_manager.tr("Download.Status.Failed")
        elif is_verified:
            text = self.loc_manager.tr("Download.Status.Success")
        else:
            text = self.loc_manager.tr("Download.Status.SuccessUnverified")
        self._notify(
            MODES[mode_key].display_name,
            text,
            icon_type="success" if success else "error",
        )

    @Slot()
    def _on_download_success_timer(self) -> None:
        self._set_to_uptodate_state(getattr(self, "_pending_uptodate_mode_key", None))

    def _set_to_uptodate_state(self, mode_key: str | None = None):
        """Helper method to set the final UI state."""
        if mode_key != self.get_mode().key:
            logger.info(
                f"Discarding stale up-to-date timer for '{mode_key}'; "
                f"active mode is '{self.get_mode().key}'."
            )
            return

        self.download_button.reset_progress()
        self.download_button.setText(
            self.loc_manager.tr("Download.Btn.UpToDate", "Up-to-date")
        )
        self.download_button.setEnabled(False)
        self.is_download_ready = False
