"""Tests for replacing files in one step, also in folders that refuse new files."""

from __future__ import annotations

import builtins
import os
from typing import TYPE_CHECKING, Any

import pytest

from core import release_service, settings
from core.atomic_file import atomic_write, create_temp_file
from core.config import YmuConfig

if TYPE_CHECKING:
    from collections.abc import Callable
    from pathlib import Path


@pytest.fixture
def refuse_new_files(monkeypatch: pytest.MonkeyPatch) -> Callable[[Path], None]:
    """Makes creating files in a folder fail like a missing permission does.

    Covers open() and os.open(). A caller that keeps trying ends the test instead of
    blocking it: tempfile would go on for 2**31 names.
    """
    attempts = 0
    real_open, real_os_open = builtins.open, os.open

    def check(path: Any, folder: Path, creates: bool) -> None:
        nonlocal attempts
        if creates and os.path.dirname(os.path.abspath(path)) == str(folder):
            attempts += 1
            if attempts > 5:
                pytest.fail("endless retry after a denied access")
            raise PermissionError(13, "Permission denied", str(path))

    def apply(folder: Path) -> None:
        def fake_open(file: Any, mode: str = "r", *args: Any, **kwargs: Any) -> Any:
            if not isinstance(file, int):
                check(file, folder, mode[0] in "wxa")
            return real_open(file, mode, *args, **kwargs)

        def fake_os_open(path: Any, flags: int, *args: Any, **kwargs: Any) -> int:
            check(path, folder, bool(flags & os.O_CREAT))
            return real_os_open(path, flags, *args, **kwargs)

        monkeypatch.setattr(builtins, "open", fake_open)
        monkeypatch.setattr(os, "open", fake_os_open)

    return apply


def test_atomic_write_replaces_target_and_leaves_no_temp_file(tmp_path: Path) -> None:
    target = tmp_path / "sub" / "data.json"
    with atomic_write(str(target)) as f:
        f.write("one")
    with atomic_write(str(target)) as f:
        f.write("two")
        assert target.read_text(encoding="utf-8") == "one"
    assert target.read_text(encoding="utf-8") == "two"
    assert os.listdir(target.parent) == ["data.json"]


@pytest.mark.parametrize("failing", ["block", "fsync", "replace"])
def test_atomic_write_keeps_target_when_a_step_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failing: str
) -> None:
    target = tmp_path / "data.json"
    target.write_text("old", encoding="utf-8")

    def fail(*_args: Any) -> None:
        raise OSError("disk full")

    if failing != "block":
        monkeypatch.setattr(os, failing, fail)

    def write() -> None:
        with atomic_write(str(target)) as f:
            f.write("new")
            if failing == "block":
                fail()

    with pytest.raises(OSError, match="disk full"):
        write()
    assert target.read_text(encoding="utf-8") == "old"
    assert os.listdir(tmp_path) == ["data.json"]


def test_denied_access_is_reported_at_once(
    tmp_path: Path, refuse_new_files: Callable[[Path], None]
) -> None:
    refuse_new_files(tmp_path)

    with pytest.raises(PermissionError):
        create_temp_file(str(tmp_path / "x.dll"), binary=True)

    config = YmuConfig(str(tmp_path / "config.json"))
    assert config.get_theme() == "dark"
    assert not config.set("theme", "light")
    assert not settings.set_setting("a.b", True, str(tmp_path / "settings.json"))


def test_download_fails_cleanly_when_the_folder_refuses_files(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    refuse_new_files: Callable[[Path], None],
) -> None:
    class Response:
        def __init__(self) -> None:
            self.headers = {"Content-Length": "4"}

        def raise_for_status(self) -> None: ...

        def iter_content(self, chunk_size: int) -> list[bytes]:
            return [b"data"]

        def close(self) -> None: ...

    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    monkeypatch.setattr(release_service, "_open_download", lambda *_a, **_k: Response())
    refuse_new_files(tmp_path)

    release = release_service.ReleaseData("1", "https://example.com/a.dll", "a.dll")
    assert release_service.download_and_verify_release(release) == (False, False)
