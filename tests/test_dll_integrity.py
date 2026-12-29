"""Tests for the hash check between DLL download and injection."""

import hashlib
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import release_service
from core.dll_integrity import ensure_dll_unchanged
from core.menu_modes import LEGACY
from core.release_service import ReleaseData, download_and_verify_release
from core.win32.injector import InjectionError


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@pytest.fixture
def dll(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """YMU's own copy of the Legacy DLL, with an isolated cache file."""
    monkeypatch.setattr("core.dll_integrity.YMU_DLL_DIR", str(tmp_path))
    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    monkeypatch.setattr(
        release_service, "YMU_CACHE_FILE_PATH", str(tmp_path / "cache.json")
    )
    path = tmp_path / LEGACY.dll_name
    path.write_bytes(b"MZ original")
    return path


def test_download_remembers_hash_and_later_change_is_detected(dll: Path) -> None:
    payload = b"MZ" + b"x" * 1000
    response = MagicMock()
    response.headers = {"Content-Length": str(len(payload))}
    response.iter_content.return_value = [payload]
    release = ReleaseData(
        "v1", "https://example.com/YimMenu.dll", LEGACY.dll_name, _sha(payload)
    )
    with patch("core.release_service.http_get", return_value=response):
        assert download_and_verify_release(release) == (True, True)

    release_service.clear_memory_cache()
    assert release_service.get_remembered_dll_hash("yimmenu.DLL") == _sha(payload)
    ensure_dll_unchanged(LEGACY, str(dll))

    dll.write_bytes(payload + b"!")
    with pytest.raises(InjectionError) as ctx:
        ensure_dll_unchanged(LEGACY, str(dll))
    assert ctx.value.reason == "dll_changed"
    assert ctx.value.detail == _sha(payload + b"!")


def test_confirmation_covers_only_the_confirmed_file(dll: Path) -> None:
    release_service.remember_dll_hash(LEGACY.dll_name, "0" * 64)
    confirmed = _sha(dll.read_bytes())

    dll.write_bytes(b"MZ swapped after the dialog")
    with pytest.raises(InjectionError):
        ensure_dll_unchanged(LEGACY, str(dll), confirmed)

    dll.write_bytes(b"MZ original")
    ensure_dll_unchanged(LEGACY, str(dll), confirmed)
    ensure_dll_unchanged(LEGACY, str(dll))


def test_first_use_is_trusted_and_remembered(dll: Path) -> None:
    """DLLs from older YMU versions have no stored hash and must keep working."""
    ensure_dll_unchanged(LEGACY, str(dll))
    dll.write_bytes(b"MZ other")
    with pytest.raises(InjectionError):
        ensure_dll_unchanged(LEGACY, str(dll))


def test_manually_placed_official_release_is_accepted(dll: Path) -> None:
    release_service.remember_dll_hash(LEGACY.dll_name, "0" * 64)
    release_service.save_cached_release(
        LEGACY.repo,
        ReleaseData(
            "nightly",
            f"https://github.com/{LEGACY.repo}/releases/download/nightly/YimMenu.dll",
            LEGACY.dll_name,
            _sha(dll.read_bytes()).upper(),
        ),
    )
    ensure_dll_unchanged(LEGACY, str(dll))


def test_custom_dll_is_never_checked(dll: Path, tmp_path: Path) -> None:
    release_service.remember_dll_hash(LEGACY.dll_name, "0" * 64)
    custom = tmp_path / "custom" / LEGACY.dll_name
    custom.parent.mkdir()
    custom.write_bytes(b"MZ own build")
    with patch("core.release_service.get_local_sha256") as hashing:
        ensure_dll_unchanged(LEGACY, str(custom))
    hashing.assert_not_called()


def test_hash_survives_release_cache_updates(dll: Path) -> None:
    release_service.remember_dll_hash(LEGACY.dll_name, "a" * 64)
    release_service.save_cached_release(
        LEGACY.repo, ReleaseData("v", "https://github.com/x", LEGACY.dll_name)
    )
    assert release_service.get_remembered_dll_hash(LEGACY.dll_name) == "a" * 64
