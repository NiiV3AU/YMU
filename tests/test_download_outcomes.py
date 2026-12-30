"""DownloadPage outcomes, driven by button clicks through the real worker manager."""

import json
import threading
from collections.abc import Generator
from dataclasses import dataclass, field
from hashlib import sha256
from pathlib import Path
from unittest.mock import MagicMock

import pytest
import requests
from _harness import drain
from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from pytestqt.qtbot import QtBot

from core import release_service
from core.menu_modes import ENHANCED, LEGACY, MenuMode
from core.models import ContextualError
from core.release_service import FileLockedException, ReleaseData
from core.worker_manager import WorkerManager
from ui.app_bus import AppBus
from ui.i18n.localization_manager import LocalizationManager
from ui.pages.download_page import DownloadPage
from ui.styles.theme_manager import ThemeManager

SUCCESS_TIMER_MS = 400


@dataclass
class Toast:
    title: str
    message: str
    icon_type: str


@dataclass
class PageDriver:
    page: DownloadPage
    qtbot: QtBot
    dll_dir: Path
    modes: list[MenuMode]
    toasts: list[Toast] = field(default_factory=list)

    def click(self) -> None:
        self.qtbot.mouseClick(self.page.download_button, Qt.MouseButton.LeftButton)

    def select(self, mode: MenuMode) -> None:
        self.modes[0] = mode
        self.page.on_mode_changed(mode)

    def wait_until_clickable(self) -> None:
        self.qtbot.waitUntil(self.page.download_button.isEnabled, timeout=3000)

    def check(self) -> None:
        self.page.trigger_update_check()
        self.wait_until_clickable()
        assert self.page.is_download_ready


@pytest.fixture
def driver(
    qtbot: QtBot,
    dark_theme: ThemeManager,
    worker_manager: WorkerManager,
    loc_manager: LocalizationManager,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> PageDriver:
    dll_dir = tmp_path / "dll"
    dll_dir.mkdir()
    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(dll_dir))
    monkeypatch.setattr("ui.pages.download_page.YMU_DLL_DIR", str(dll_dir))
    monkeypatch.setattr(
        release_service, "YMU_CACHE_FILE_PATH", str(tmp_path / "cache.json")
    )
    monkeypatch.setattr("ui.pages.download_page.play_success_sound", lambda: None)

    bus = AppBus()
    modes = [LEGACY]
    page = DownloadPage(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: modes[0],
        auto_check=False,
        app_bus=bus,
    )
    qtbot.addWidget(page)
    result = PageDriver(page, qtbot, dll_dir, modes)
    bus.notify_requested.connect(
        lambda title, message, icon_type, *_: result.toasts.append(
            Toast(title, message, icon_type)
        )
    )
    return result


class FakeGitHub:
    """Serves the release API and the DLL below `release_service.http_get`."""

    def __init__(self) -> None:
        self.api_calls = 0
        self.download_error: Exception | None = None
        self.publish(b"MZ first build")

    def publish(self, payload: bytes) -> None:
        self.payload = payload

    def get(self, url: str, **_kwargs: object) -> MagicMock:
        response = MagicMock(status_code=200, headers={})
        if url.startswith("https://api.github.com/"):
            self.api_calls += 1
            response.json.return_value = {
                "tag_name": "nightly",
                "body": "",
                "assets": [
                    {
                        "name": LEGACY.dll_name,
                        "browser_download_url": _release_url(LEGACY),
                        "digest": f"sha256:{sha256(self.payload).hexdigest()}",
                    }
                ],
            }
            return response
        if self.download_error is not None:
            raise self.download_error
        response.headers = {"Content-Length": str(len(self.payload))}
        response.iter_content.return_value = [self.payload]
        return response


def _release_url(mode: MenuMode) -> str:
    return f"https://github.com/{mode.repo}/releases/download/nightly/{mode.dll_name}"


def _release(mode: MenuMode) -> ReleaseData:
    return ReleaseData(
        version_tag="nightly",
        download_url=_release_url(mode),
        asset_name=mode.dll_name,
        checksum="ab" * 32,
    )


@pytest.fixture
def github(monkeypatch: pytest.MonkeyPatch) -> FakeGitHub:
    fake = FakeGitHub()
    monkeypatch.setattr(release_service, "http_get", fake.get)
    return fake


class ControlledDownload:
    """Replaces the download; it ends with `outcome` once `finish` is set."""

    def __init__(self) -> None:
        self.requested: list[str] = []
        self.finish = threading.Event()
        self.outcome: tuple[bool, bool] | Exception = (False, False)

    def __call__(
        self, release: ReleaseData, *_args: object, **_kwargs: object
    ) -> tuple[bool, bool]:
        self.requested.append(release.asset_name)
        self.finish.wait(5)
        if isinstance(self.outcome, Exception):
            raise self.outcome
        return self.outcome


@pytest.fixture
def download(
    monkeypatch: pytest.MonkeyPatch,
) -> Generator[ControlledDownload, None, None]:
    fake = ControlledDownload()
    monkeypatch.setattr(release_service, "download_and_verify_release", fake)
    releases = {mode.repo: _release(mode) for mode in (LEGACY, ENHANCED)}
    monkeypatch.setattr(
        release_service.GitHubAPIProvider,
        "get_latest_release",
        lambda self, **_kwargs: releases[self.repository],
    )
    yield fake
    fake.finish.set()


def test_retry_after_outdated_checksum_fetches_the_new_release(
    driver: PageDriver, github: FakeGitHub
) -> None:
    """A release replaced after the check must not end in a loop of failed downloads."""
    driver.check()
    github.publish(b"MZ second build")

    driver.click()
    driver.wait_until_clickable()
    assert driver.toasts[-1].icon_type == "error"

    driver.click()
    driver.wait_until_clickable()
    assert github.api_calls == 2

    driver.click()
    dll = driver.dll_dir / LEGACY.dll_name
    driver.qtbot.waitUntil(dll.is_file, timeout=3000)
    assert dll.read_bytes() == b"MZ second build"


def test_only_a_checksum_mismatch_drops_the_cached_release(
    driver: PageDriver, github: FakeGitHub
) -> None:
    """After an outage the cached release must survive, a rate-limited user depends on it."""
    release_service.save_cached_release(ENHANCED.repo, _release(ENHANCED))
    release_service.remember_dll_hash(LEGACY.dll_name, "cd" * 32)
    release = release_service.GitHubAPIProvider(
        LEGACY.repo, asset_name=LEGACY.dll_name
    ).get_latest_release()
    assert release is not None

    github.download_error = requests.ConnectionError("offline")
    assert release_service.download_and_verify_release(release) == (False, False)
    assert release_service.get_cached_release(LEGACY.repo)[0] == release

    github.download_error = None
    github.publish(b"MZ second build")
    assert release_service.download_and_verify_release(release) == (False, False)
    assert release_service.get_cached_release(LEGACY.repo)[0] is None
    assert release_service.get_cached_release(ENHANCED.repo)[0] == _release(ENHANCED)
    assert release_service.get_remembered_dll_hash(LEGACY.dll_name) == "cd" * 32


def test_retry_never_downloads_the_other_edition(
    driver: PageDriver, download: ControlledDownload
) -> None:
    """The release of the edition checked in between must not be used for the retry."""
    driver.check()
    driver.click()
    driver.qtbot.waitUntil(lambda: len(download.requested) == 1, timeout=3000)

    driver.select(ENHANCED)
    driver.wait_until_clickable()
    driver.select(LEGACY)
    assert not driver.page.download_button.isEnabled()

    download.finish.set()
    driver.wait_until_clickable()
    driver.click()
    driver.wait_until_clickable()
    if len(download.requested) == 1:
        driver.click()
        driver.qtbot.waitUntil(lambda: len(download.requested) == 2, timeout=3000)

    assert download.requested == [LEGACY.dll_name, LEGACY.dll_name]


def test_connection_loss_is_not_reported_as_failed_verification(
    driver: PageDriver, github: FakeGitHub
) -> None:
    driver.check()
    github.download_error = requests.ConnectionError("offline")

    driver.click()
    driver.wait_until_clickable()

    assert driver.toasts[-1] == Toast(
        "Download Failed", "Download failed. Check logs.", "error"
    )


@pytest.mark.parametrize(
    ("outcome", "message", "icon_type"),
    [
        ((True, True), "Download successful and verified!", "success"),
        ((True, False), "Download successful (unverified)!", "success"),
        ((False, False), "Download failed. Check logs.", "error"),
        (FileLockedException("locked"), "in use by GTA V", "error"),
    ],
)
def test_download_end_is_announced_while_other_edition_is_selected(
    driver: PageDriver,
    download: ControlledDownload,
    outcome: tuple[bool, bool] | Exception,
    message: str,
    icon_type: str,
) -> None:
    driver.check()
    driver.click()
    driver.select(ENHANCED)
    driver.wait_until_clickable()
    driver.toasts.clear()
    shown = driver.page.status_label.text(), driver.page.download_button.text()

    download.outcome = outcome
    download.finish.set()
    driver.qtbot.waitUntil(lambda: len(driver.toasts) > 0, timeout=3000)
    drain()

    (toast,) = driver.toasts
    assert toast.title == LEGACY.display_name
    assert message in toast.message
    assert toast.icon_type == icon_type
    assert shown == (
        driver.page.status_label.text(),
        driver.page.download_button.text(),
    )
    assert driver.page.is_download_ready


def test_failed_check_of_the_other_edition_stays_silent(driver: PageDriver) -> None:
    """Nobody waits for that check any more, unlike for a download."""
    driver.page._check_seq[ENHANCED.key] = 1
    driver.page._handle_worker_error(
        ContextualError(
            requests.ConnectionError("offline"), mode_key=ENHANCED.key, seq=1
        )
    )
    assert driver.toasts == []


@pytest.mark.parametrize(
    ("error", "expected"),
    [
        (requests.HTTPError("502 Bad Gateway"), "invalid response"),
        (requests.JSONDecodeError("no JSON", "<html>", 0), "invalid response"),
        (json.JSONDecodeError("no JSON", "<html>", 0), "invalid response"),
        (requests.ConnectionError("offline"), "internet connection"),
        (requests.exceptions.InvalidSchema("SOCKS"), "internet connection"),
    ],
)
def test_check_error_names_the_connection_only_without_an_answer(
    driver: PageDriver, error: Exception, expected: str
) -> None:
    driver.page._handle_worker_error(ContextualError(error, mode_key=LEGACY.key))
    assert expected in driver.toasts[-1].message


def test_success_timer_does_not_overwrite_a_newer_check(
    driver: PageDriver, github: FakeGitHub
) -> None:
    """An antivirus may remove the DLL before the delayed 'Up-to-date' state is set."""
    driver.check()
    driver.click()
    driver.qtbot.waitUntil(
        lambda: driver.toasts[-1].icon_type == "success", timeout=3000
    )
    (driver.dll_dir / LEGACY.dll_name).unlink()

    driver.page.showEvent(QShowEvent())
    driver.wait_until_clickable()
    driver.qtbot.wait(SUCCESS_TIMER_MS + 100)

    assert driver.page.download_button.isEnabled()
    assert driver.page.download_button.text() == "Download"
    assert driver.page.download_button.progress == 0.0


def test_success_ends_in_the_uptodate_state(
    driver: PageDriver, github: FakeGitHub
) -> None:
    driver.check()
    driver.click()
    driver.qtbot.waitUntil(
        lambda: driver.page.download_button.text() == "Up-to-date", timeout=3000
    )
    assert not driver.page.download_button.isEnabled()
    assert driver.page.download_button.progress == 0.0
