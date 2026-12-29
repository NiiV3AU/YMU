"""Tests for DownloadPage: showEvent re-triggering, sequence counter stale guards, and cache locking."""

import os
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from _harness import drain
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import QApplication
from pytestqt.qtbot import QtBot

from core.menu_modes import get_mode
from core.paths import YMU_DLL_DIR
from core.worker_manager import WorkerManager
from ui.i18n.localization_manager import LocalizationManager
from ui.pages.download_page import DownloadPage
from ui.styles.theme_manager import ThemeManager


@pytest.fixture
def download_page(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> DownloadPage:
    os.makedirs(YMU_DLL_DIR, exist_ok=True)
    dll_path = os.path.join(YMU_DLL_DIR, get_mode("legacy").dll_name)
    if os.path.isfile(dll_path):
        os.remove(dll_path)

    page = DownloadPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: get_mode("legacy"),
        auto_check=False,
    )
    qtbot.addWidget(page)
    yield page
    if os.path.isfile(dll_path):
        os.remove(dll_path)


def test_missing_dll_retriggers_check(download_page: DownloadPage) -> None:
    """Disabled button + missing DLL must call trigger_update_check, not crash."""
    download_page.download_button.setEnabled(False)
    with patch.object(download_page, "trigger_update_check") as mock_check:
        download_page.showEvent(QShowEvent())
        mock_check.assert_called_once()


def test_present_dll_does_not_retrigger(download_page: DownloadPage) -> None:
    """Disabled button + existing DLL must not start a new check."""
    dll_path = os.path.join(YMU_DLL_DIR, get_mode("legacy").dll_name)
    download_page.download_button.setEnabled(False)
    with open(dll_path, "w", encoding="utf-8") as f:
        f.write("x")
    with patch.object(download_page, "trigger_update_check") as mock_check:
        download_page.showEvent(QShowEvent())
        mock_check.assert_not_called()


def test_enabled_button_does_not_retrigger(download_page: DownloadPage) -> None:
    """Enabled button + missing DLL must not start a new check."""
    download_page.download_button.setEnabled(True)
    with patch.object(download_page, "trigger_update_check") as mock_check:
        download_page.showEvent(QShowEvent())
        mock_check.assert_not_called()


def test_out_of_order_sequence_discarded(download_page: DownloadPage) -> None:
    """Stale check sequence results are discarded while fresh results update latest_release_data."""
    mode_key = download_page.get_mode().key
    download_page._check_seq[mode_key] = 5
    download_page.latest_release_data = None

    mock_release = SimpleNamespace(tag_name="v1.0.0", checksum="abc")
    stale_result = (
        mode_key,
        download_page.STATUS_UPDATE,
        mock_release,
        4,
    )
    download_page._handle_update_check_result(stale_result)
    assert download_page.latest_release_data is None

    fresh_result = (
        mode_key,
        download_page.STATUS_UPDATE,
        mock_release,
        5,
    )
    download_page._handle_update_check_result(fresh_result)
    assert download_page.latest_release_data == mock_release


def test_duplicate_update_check_preserves_inflight_seq(
    download_page: DownloadPage,
) -> None:
    """When run_exclusive skips a duplicate trigger, _check_seq[mode] stays aligned with the in-flight worker."""
    mode_key = download_page.get_mode().key
    with patch.object(download_page.worker_manager, "run_exclusive", return_value=True):
        download_page.trigger_update_check()
    inflight_seq = download_page._check_seq[mode_key]

    with patch.object(
        download_page.worker_manager, "run_exclusive", return_value=False
    ):
        download_page.trigger_update_check()

    assert download_page._check_seq[mode_key] == inflight_seq

    mock_release = SimpleNamespace(tag_name="v2.0.0", checksum="abc")
    download_page._handle_update_check_result(
        (
            mode_key,
            download_page.STATUS_UPDATE,
            mock_release,
            inflight_seq,
        )
    )
    assert download_page.latest_release_data == mock_release


def test_download_page_auto_check_false_does_not_call_network(
    qtbot: QtBot,
    app: QApplication,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Passing auto_check=False avoids triggering update check on __init__."""
    with (
        patch.object(DownloadPage, "trigger_update_check") as mock_check,
        patch("requests.Session.get") as mock_get,
    ):
        page = DownloadPage(
            theme_manager=dark_theme,
            worker_manager=worker_manager,
            loc_manager=loc_manager,
            get_mode=lambda: get_mode("legacy"),
            auto_check=False,
        )
        qtbot.addWidget(page)
        drain(app)
        mock_check.assert_not_called()
        mock_get.assert_not_called()


def test_download_progress_edition_isolation_duplicate_guard_and_error_reset(
    qtbot: QtBot,
    app: QApplication,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Download progress is isolated per edition, duplicates are blocked, and errors reset progress."""
    from core.release_service import ReleaseData

    active_mode = [get_mode("legacy")]
    page = DownloadPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: active_mode[0],
        auto_check=False,
    )
    qtbot.addWidget(page)
    page.latest_release_data = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/YimMenu.dll",
        asset_name="YimMenu.dll",
        checksum="abc123",
    )
    page.is_download_ready = True

    started_keys: list[str] = []
    with patch.object(
        worker_manager,
        "run_exclusive",
        side_effect=lambda key, *a, **kw: started_keys.append(key) or True,
    ):
        page.start_download()
        page.start_download()

    assert started_keys == ["download_legacy"]
    assert "legacy" in page._active_downloads
    relay = page._progress_relays["legacy"]
    relay.on_progress(42)
    qtbot.waitUntil(
        lambda: page.download_button.progress == pytest.approx(0.42), timeout=1500
    )

    active_mode[0] = get_mode("enhanced")
    with patch.object(page, "trigger_update_check") as mock_check:
        page.on_mode_changed(active_mode[0])
        mock_check.assert_called_once()
    assert page.download_button.progress == 0.0

    relay.on_progress(75)
    drain(app)
    assert page.download_button.progress == 0.0
    assert page._active_downloads["legacy"] == ("YimMenu.dll", 75)

    active_mode[0] = get_mode("legacy")
    page.on_mode_changed(active_mode[0])
    assert page.download_button.isEnabled() is False
    assert "YimMenu.dll" in page.status_label.text()
    qtbot.waitUntil(
        lambda: page.download_button.progress == pytest.approx(0.75), timeout=1500
    )

    from core.models import ContextualError

    page._handle_worker_error(
        ContextualError(RuntimeError("network down"), mode_key="legacy")
    )
    assert "legacy" not in page._active_downloads
    assert page.download_button.progress == 0.0


def test_edition_switch_roundtrip_does_not_deadlock_check_seq(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
) -> None:
    """Switching Legacy -> Enhanced -> Legacy while Legacy check is in flight keeps per-mode seq intact."""
    active_mode = [get_mode("legacy")]
    page = DownloadPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: active_mode[0],
        auto_check=False,
    )
    qtbot.addWidget(page)

    inflight_keys: set[str] = set()

    def fake_run_exclusive(key: str, *_args, **_kwargs) -> bool:
        if key in inflight_keys:
            return False
        inflight_keys.add(key)
        return True

    with patch.object(worker_manager, "run_exclusive", side_effect=fake_run_exclusive):
        page.trigger_update_check()
        assert page._check_seq["legacy"] == 1

        active_mode[0] = get_mode("enhanced")
        page.on_mode_changed(active_mode[0])
        assert page._check_seq["enhanced"] == 1

        active_mode[0] = get_mode("legacy")
        page.on_mode_changed(active_mode[0])
        assert page._check_seq["legacy"] == 1

    mock_release = SimpleNamespace(tag_name="v3.0.0", checksum="abc")
    page._handle_update_check_result(("legacy", page.STATUS_UPDATE, mock_release, 1))
    assert page.latest_release_data == mock_release
    assert page.is_download_ready is True
    assert page.download_button.isEnabled() is True


def test_download_labels_plaintext_and_unattributed_error_cleanup(
    download_page: DownloadPage,
) -> None:
    """Labels enforce PlainText and worker errors without mode_key still clear active download state."""
    from PySide6.QtCore import Qt

    assert download_page.channel_label.textFormat() == Qt.TextFormat.PlainText
    assert download_page.status_label.textFormat() == Qt.TextFormat.PlainText

    from core.release_service import ReleaseData

    download_page.latest_release_data = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/YimMenu.dll",
        asset_name="YimMenu.dll",
        checksum="abc123",
    )
    download_page.is_download_ready = True
    with patch.object(download_page.worker_manager, "run_exclusive", return_value=True):
        download_page.start_download()

    assert "legacy" in download_page._active_downloads
    assert "legacy" in download_page._progress_relays

    download_page._handle_worker_error(
        RuntimeError("unexpected failure without mode_key")
    )
    assert "legacy" not in download_page._active_downloads
    assert "legacy" not in download_page._progress_relays
    assert download_page.download_button.isEnabled() is True


def test_download_error_mapping_for_phase1_exceptions(
    download_page: DownloadPage,
) -> None:
    """RateLimitException (with/without wait), SecurityException, RequestException, ValueError, and FileLockedException map cleanly."""
    import requests

    from core.models import ContextualError
    from core.release_service import (
        FileLockedException,
        RateLimitException,
        SecurityException,
    )

    notifications: list[str] = []
    with patch.object(
        download_page,
        "_notify",
        side_effect=lambda _t, msg, **_kw: notifications.append(msg),
    ):
        download_page._handle_worker_error(
            ContextualError(
                RateLimitException("rate", reset_timestamp=9999999999),
                mode_key="legacy",
            )
        )
        assert "minutes" in notifications[-1]

        rl_no_wait = RateLimitException("rate", reset_timestamp=None)
        download_page._handle_worker_error(
            ContextualError(rl_no_wait, mode_key="legacy")
        )
        assert "try again later" in notifications[-1].lower()

        download_page._handle_worker_error(
            ContextualError(SecurityException("non-HTTPS URL"), mode_key="legacy")
        )
        assert "non-HTTPS URL" in notifications[-1]

        download_page._handle_worker_error(
            ContextualError(
                requests.exceptions.Timeout("connect timed out"), mode_key="legacy"
            )
        )
        assert "internet connection" in notifications[-1].lower()

        download_page._handle_worker_error(
            ContextualError(ValueError("bad json"), mode_key="legacy")
        )
        assert "invalid response" in notifications[-1].lower()

        download_page._handle_worker_error(
            ContextualError(FileLockedException("locked"), mode_key="legacy")
        )
        assert "in use by gta v" in notifications[-1].lower()


def test_show_event_rechecks_when_uptodate_dll_was_altered(
    download_page: DownloadPage, tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The re-download action must not lead to a page stuck on 'Up-to-date'."""
    from hashlib import sha256

    monkeypatch.setattr("ui.pages.download_page.YMU_DLL_DIR", str(tmp_path))
    dll = tmp_path / download_page.get_mode().dll_name
    dll.write_bytes(b"MZ official")
    download_page.latest_release_data = SimpleNamespace(
        checksum=sha256(b"MZ official").hexdigest()
    )
    download_page.download_button.setEnabled(False)

    with patch.object(download_page, "trigger_update_check") as check:
        download_page.showEvent(QShowEvent())
        check.assert_not_called()
        dll.write_bytes(b"MZ altered")
        download_page.showEvent(QShowEvent())
        check.assert_called_once()
