"""Unit tests for cooperative cancellation across WorkerManager, release_service, and win32.injector."""

import threading
from unittest.mock import MagicMock, patch

from pytestqt.qtbot import QtBot

from core.models import TaskContext
from core.release_service import (
    GitHubAPIProvider,
    ReleaseData,
    download_and_verify_release,
)
from core.win32.injector import is_dll_loaded_in_process
from core.worker_manager import WorkerManager


def test_worker_manager_shutdown_event_lifecycle(qtbot: QtBot) -> None:
    """WorkerManager initializes shutdown_event and sets it on cleanup."""
    wm = WorkerManager()
    assert not wm.shutdown_event.is_set()

    wm.cleanup()
    assert wm.shutdown_event.is_set()


def test_worker_receives_cancel_event_from_manager(qtbot: QtBot) -> None:
    """Worker receives WorkerManager.shutdown_event when pass_cancel_event=True."""
    wm = WorkerManager()
    received_event: threading.Event | None = None

    def sample_task(cancel_event: threading.Event | None = None) -> bool:
        nonlocal received_event
        received_event = cancel_event
        return True

    started = wm.run_task(sample_task, pass_cancel_event=True)
    assert started

    # Wait for pool to finish
    wm._pool.waitForDone(2000)
    assert received_event is wm.shutdown_event
    wm.cleanup()


def test_worker_receives_explicit_cancel_event_from_context(qtbot: QtBot) -> None:
    """Worker receives explicit cancel_event provided via TaskContext."""
    wm = WorkerManager()
    custom_cancel = threading.Event()
    received_event: threading.Event | None = None

    def sample_task(cancel_event: threading.Event | None = None) -> bool:
        nonlocal received_event
        received_event = cancel_event
        return True

    ctx = TaskContext(mode_key="legacy", cancel_event=custom_cancel)
    started = wm.run_task(sample_task, pass_cancel_event=True, context=ctx)
    assert started

    wm._pool.waitForDone(2000)
    assert received_event is custom_cancel
    wm.cleanup()


def test_download_and_verify_release_cancels_cooperatively(
    tmp_path, monkeypatch
) -> None:
    """download_and_verify_release halts iteration and returns (False, False) when cancel_event is set."""
    cancel_evt = threading.Event()
    monkeypatch.setattr("core.release_service.YMU_DLL_DIR", str(tmp_path))

    fake_release = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/test.dll",
        asset_name="test.dll",
        checksum=None,
    )

    # Chunk generator that triggers cancel_event after 1st chunk
    def chunk_generator():
        yield b"chunk_1"
        cancel_evt.set()
        yield b"chunk_2"
        yield b"chunk_3"

    mock_resp = MagicMock()
    mock_resp.headers = {"Content-Length": "1048576"}
    mock_resp.iter_content.return_value = chunk_generator()

    with patch("core.release_service.http_get", return_value=mock_resp):
        success, verified = download_and_verify_release(
            fake_release,
            cancel_event=cancel_evt,
        )

    assert not success
    assert not verified
    assert not (tmp_path / "test.dll").exists()
    assert not (tmp_path / "test.dll.tmp").exists()


def test_is_dll_loaded_in_process_cancels_cooperatively() -> None:
    """is_dll_loaded_in_process aborts polling when cancel_event is set."""
    cancel_evt = threading.Event()
    cancel_evt.set()

    with patch("core.win32.injector.pid_exists", return_value=True):
        result = is_dll_loaded_in_process(
            1234,
            "test.dll",
            timeout=5.0,
            cancel_event=cancel_evt,
        )

    assert result is False


def test_inject_dll_passes_cancel_event_to_verifier(tmp_path) -> None:
    """inject_dll forwards cancel_event to the verification function."""
    from core.win32.injector import inject_dll

    cancel_evt = threading.Event()
    received_event = None

    def mock_verify(pid, dll, timeout=2.5, cancel_event=None):
        nonlocal received_event
        received_event = cancel_event
        return True

    dll_file = tmp_path / "valid.dll"
    dll_file.write_bytes(b"MZ" + b"\x00" * 100)

    success = inject_dll(
        1234,
        str(dll_file),
        cancel_event=cancel_evt,
        verify_func=mock_verify,
        get_dll_machine_func=lambda p: 0x8664,
        pid_exists_func=lambda p: True,
        native_inject_func=lambda p, d: None,
    )
    assert success is True
    assert received_event is cancel_evt


def test_download_and_verify_release_pre_cancelled_skips_network(
    tmp_path, monkeypatch
) -> None:
    """download_and_verify_release forwards cancel_event to http_get so pre-cancelled calls never hit the network."""
    cancel_evt = threading.Event()
    cancel_evt.set()
    monkeypatch.setattr("core.release_service.YMU_DLL_DIR", str(tmp_path))

    fake_release = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/test.dll",
        asset_name="test.dll",
        checksum=None,
    )

    with patch("requests.Session.get") as mock_requests_get:
        success, verified = download_and_verify_release(
            fake_release,
            cancel_event=cancel_evt,
        )

    assert (success, verified) == (False, False)
    mock_requests_get.assert_not_called()


def test_github_provider_get_latest_release_forwards_cancel_event(
    monkeypatch,
) -> None:
    """GitHubAPIProvider.get_latest_release forwards cancel_event to http_get."""
    cancel_evt = threading.Event()
    cancel_evt.set()
    provider = GitHubAPIProvider("User/Repo")

    with (
        patch(
            "core.release_service.get_cached_release", return_value=(None, None, False)
        ),
        patch("requests.Session.get") as mock_requests_get,
    ):
        result = provider.get_latest_release(
            force_refresh=True,
            cancel_event=cancel_evt,
        )

    assert result is None
    mock_requests_get.assert_not_called()


def test_check_for_updates_cancelled_skips_negative_cache() -> None:
    """Cancelled update check returns STATUS_ERROR without poisoning _update_cache."""
    from core import update_checker

    cancel_evt = threading.Event()
    cancel_evt.set()
    update_checker._update_cache.clear()

    with patch("requests.Session.get") as mock_get:
        status, _ = update_checker.check_for_updates(cancel_event=cancel_evt)

    assert status == update_checker.STATUS_ERROR
    assert update_checker._update_cache == {}
    mock_get.assert_not_called()


def test_check_for_updates_cancelled_mid_request_skips_negative_cache() -> None:
    """Cancellation occurring mid-request inside get_latest_release must not poison _update_cache."""
    from core import update_checker

    cancel_evt = threading.Event()
    update_checker._update_cache.clear()

    def cancel_during_fetch(*_a, **_kw) -> None:
        cancel_evt.set()
        raise RuntimeError("Operation cancelled")

    with patch(
        "core.release_service.GitHubAPIProvider.get_latest_release",
        side_effect=cancel_during_fetch,
    ):
        status, data = update_checker.check_for_updates(cancel_event=cancel_evt)

    assert status == update_checker.STATUS_ERROR
    assert data == "Cancelled"
    assert update_checker._update_cache == {}


def test_localization_update_worker_skips_restart_prompt_when_unchanged(
    tmp_path, monkeypatch
) -> None:
    """_update_from_remote_worker reports changed=False when merged translations equal loaded data."""
    import copy

    from ui.i18n import localization_manager
    from ui.i18n.localization_manager import LocalizationManager

    monkeypatch.setattr(
        localization_manager, "LOCAL_FILE_PATH", str(tmp_path / "translations.json")
    )
    monkeypatch.setattr(
        localization_manager,
        "LOCAL_FILE_TMP_PATH",
        str(tmp_path / "translations.json.tmp"),
    )

    lm = LocalizationManager()
    payload = copy.deepcopy(lm.data)
    fake_resp = MagicMock()
    fake_resp.status_code = 200
    fake_resp.json.return_value = payload
    fake_resp.__enter__.return_value = fake_resp
    fake_resp.__exit__.return_value = False

    with patch("ui.i18n.localization_manager.http_get", return_value=fake_resp):
        ok, _msg, changed = lm._update_from_remote_worker()

    assert ok is True
    assert changed is False
