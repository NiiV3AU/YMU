"""Tests for LocalizationManager schema validation, OTA sync, .bak rotation, and re-entrant locking."""

import json
import logging
import os
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from core import config
from core.worker_manager import WorkerManager
from ui.i18n import localization_manager
from ui.i18n.localization_manager import (
    LocalizationManager,
    get_localization_manager,
)


def _locale(name: str = "Test") -> dict:
    return {"meta": {"name": name, "direction": "ltr"}, "Common": {"Yes": "Yes"}}


@pytest.mark.parametrize(
    "code",
    [
        "en_US",
        "de_DE",
        "pt_BR",
        "ar_SA",
        "nl_NL",
        "ko_KR",
        "zh_TW",
        "zh_Hans",
        "zh_Hant",
    ],
)
def test_supported_locale_patterns_accepted(code: str) -> None:
    assert LocalizationManager._validate_translation_payload({code: _locale()}) is True


@pytest.mark.parametrize(
    "code",
    [
        "EN_us",
        "not-a-locale",
        "en_USA",
        "en_",
        "_US",
        "zh_hans",
        "en",
        "en-US",
        "123",
        "invalid_locale",
    ],
)
def test_malformed_locale_codes_rejected(code: str) -> None:
    assert LocalizationManager._validate_translation_payload({code: _locale()}) is False


@pytest.mark.parametrize(
    "code",
    ["it_IT", "es_ES", "fr_FR", "ru_RU", "xx_YY"],
)
def test_valid_new_posix_locales_accepted(code: str) -> None:
    assert LocalizationManager._validate_translation_payload({code: _locale()}) is True


def test_payload_structure_validation() -> None:
    assert LocalizationManager._validate_translation_payload([]) is False  # type: ignore[arg-type]
    assert LocalizationManager._validate_translation_payload("x") is False  # type: ignore[arg-type]
    assert LocalizationManager._validate_translation_payload(None) is False  # type: ignore[arg-type]
    assert LocalizationManager._validate_translation_payload({"en_US": "nope"}) is False
    assert (
        LocalizationManager._validate_translation_payload({"en_US": {"Common": {}}})
        is False
    )
    assert (
        LocalizationManager._validate_translation_payload(
            {"en_US": {"meta": {"name": 7}}}
        )
        is False
    )
    assert (
        LocalizationManager._validate_translation_payload(
            {
                "en_US": {
                    "meta": {"name": "   ", "direction": "ltr"},
                    "Common": {"Yes": "Yes"},
                }
            }
        )
        is False
    )
    assert (
        LocalizationManager._validate_translation_payload(
            {
                "en_US": {
                    "meta": {"name": "English", "direction": "up"},
                    "Common": {"Yes": "Yes"},
                }
            }
        )
        is False
    )
    assert (
        LocalizationManager._validate_translation_payload(
            {
                "en_US": {
                    "meta": {"name": "English", "direction": "ltr"},
                    "Common": {"Number": 42},
                }
            }
        )
        is False
    )
    assert (
        LocalizationManager._validate_translation_payload(
            {
                "en_US": {
                    "meta": {"name": "English", "direction": "ltr"},
                    "Common": {"Empty": {}},
                }
            }
        )
        is False
    )
    assert (
        LocalizationManager._validate_translation_payload({"en_US": _locale("English")})
        is True
    )


@pytest.mark.parametrize(
    ("text", "accepted"),
    [
        ("Plain & <b>bold</b><br>text", True),
        ('<img src="//host/share/x.png">', False),
        ("<<b>img src=x>", False),
        ('<b style="x">bold</b>', False),
    ],
)
def test_only_plain_formatting_tags_accepted(text: str, accepted: bool) -> None:
    """Remote translations must not embed images or other active rich text."""
    payload = {"en_US": _locale()}
    payload["en_US"]["Common"]["Yes"] = text
    assert LocalizationManager._validate_translation_payload(payload) is accepted


def test_repo_translations_pass_validation() -> None:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), os.pardir))
    with open(os.path.join(root, "translations.json"), encoding="utf-8-sig") as fh:
        payload = json.load(fh)
    assert LocalizationManager._validate_translation_payload(payload) is True


def test_load_local_file_accepts_good_and_quarantines_bad(tmp_path: Path) -> None:
    tmp_file = str(tmp_path / "translations.json")
    bak_file = tmp_file + ".bak"
    tmp_write = tmp_file + ".tmp"

    with (
        patch("ui.i18n.localization_manager.LOCAL_FILE_PATH", tmp_file),
        patch("ui.i18n.localization_manager.LOCAL_FILE_BAK_PATH", bak_file),
        patch("ui.i18n.localization_manager.LOCAL_FILE_TMP_PATH", tmp_write),
    ):
        with open(tmp_file, "w", encoding="utf-8") as fh:
            json.dump({"zh_Hans": _locale("简体中文")}, fh, ensure_ascii=False)
        lm = LocalizationManager()
        lm.load_local_file()
        assert "zh_Hans" in lm.data
        assert not os.path.exists(bak_file)

        with open(tmp_file, "w", encoding="utf-8") as fh:
            json.dump({"broken": {"meta": {"name": "x"}}}, fh)
        lm2 = LocalizationManager()
        lm2.load_local_file()
        assert os.path.exists(bak_file)


def test_bak_rotation_preserves_previous_backup(tmp_path: Path) -> None:
    local_file = str(tmp_path / "translations.json")
    bak_file = local_file + ".bak"

    with open(bak_file, "w", encoding="utf-8") as f:
        f.write("first backup")
    with open(local_file, "w", encoding="utf-8") as f:
        f.write("corrupted content")

    with (
        patch("ui.i18n.localization_manager.LOCAL_FILE_PATH", local_file),
        patch("ui.i18n.localization_manager.LOCAL_FILE_BAK_PATH", bak_file),
    ):
        LocalizationManager._quarantine_local_file(local_file)

    assert os.path.exists(bak_file)
    with open(bak_file, encoding="utf-8") as f:
        assert f.read() == "corrupted content"

    siblings = [
        f for f in os.listdir(tmp_path) if f.startswith("translations.json.bak-")
    ]
    assert len(siblings) == 1
    with open(os.path.join(tmp_path, siblings[0]), encoding="utf-8") as f:
        assert f.read() == "first backup"


def test_malformed_in_memory_data_resilience_and_remote_merge(
    loc_manager: LocalizationManager,
) -> None:
    loc_manager.data = {"en_US": "not-a-dict"}  # type: ignore[dict-item]
    assert loc_manager.is_rtl("en_US") is False
    assert loc_manager.get_language_name("en_US") == "en_US"

    loc_manager.data = {
        "en_US": {
            "meta": {"name": "English", "direction": "ltr"},
            "Bundled": {"OnlyKey": "BundledValue"},
        }
    }
    remote_update = {
        "en_US": {
            "meta": {"name": "English", "direction": "ltr"},
            "NewSection": {"NewKey": "NewVal"},
        }
    }
    merged = loc_manager._deep_merge(loc_manager.data, remote_update)
    assert merged["en_US"]["Bundled"]["OnlyKey"] == "BundledValue"
    assert merged["en_US"]["NewSection"]["NewKey"] == "NewVal"


def test_reentrant_lock_safety_set_locale(loc_manager: LocalizationManager) -> None:
    """set_locale does not hold self._lock when invoking config.set, allowing changed slot re-entry."""
    cfg = config.get_config()
    reentered: list[tuple[str, bool]] = []

    def on_config_changed(key: str, val: str) -> None:
        if key == "locale":
            lang_name = loc_manager.get_language_name(val)
            is_rtl = loc_manager.is_rtl(val)
            reentered.append((lang_name, is_rtl))

    cfg.changed.connect(on_config_changed)
    try:
        loc_manager.set_locale("ar_SA")
        assert len(reentered) > 0
        assert reentered[-1] == ("العربية", True)
    finally:
        cfg.changed.disconnect(on_config_changed)
        loc_manager.set_locale("en_US")


def test_fetch_updates_uses_worker_manager(worker_manager: WorkerManager) -> None:
    loc = LocalizationManager(worker_manager=worker_manager)
    with (
        patch.object(
            loc,
            "_update_from_remote_worker",
            return_value=(True, "Up to date", False),
        ),
        patch.object(
            worker_manager, "run_exclusive", wraps=worker_manager.run_exclusive
        ) as mock_rex,
    ):
        loc.fetch_updates()
        mock_rex.assert_called_once()
        args, _ = mock_rex.call_args
        assert args[0] == "lang_sync"
        worker_manager._pool.waitForDone(1000)


def test_get_localization_manager_singleton_and_unknown_locale_warning(
    caplog: pytest.LogCaptureFixture,
) -> None:
    mgr1 = get_localization_manager()
    mgr2 = get_localization_manager()
    assert mgr1 is mgr2

    loc = LocalizationManager()
    prev_locale = loc.active_locale
    with caplog.at_level(logging.WARNING, logger="ui.i18n.localization_manager"):
        loc.set_locale("totally_unknown_locale")
    assert loc.active_locale == prev_locale
    assert "unknown locale" in caplog.text.lower()


def test_dead_i18n_symbols_removed() -> None:
    """Dead SUPPORTED_LOCALES constant and _is_updating attribute must not exist."""
    from ui.i18n import localization_manager

    assert not hasattr(localization_manager, "SUPPORTED_LOCALES")
    assert not hasattr(LocalizationManager(), "_is_updating")


def test_update_worker_reads_json_inside_with_and_preserves_in_memory_data_until_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_update_from_remote_worker reads resp.json() before context exit and keeps self.data consistent until restart."""
    import copy

    from ui.i18n import localization_manager

    local_file = tmp_path / "translations.json"
    monkeypatch.setattr(localization_manager, "LOCAL_FILE_PATH", str(local_file))

    lm = LocalizationManager()
    remote_payload = copy.deepcopy(lm.data)
    remote_payload["xx_YY"] = _locale("Testia")

    class ContextBoundResponse:
        status_code = 200

        def __init__(self) -> None:
            self._open = False
            self._closed = False

        def __enter__(self):
            self._open = True
            return self

        def __exit__(self, *args) -> bool:
            self._open = False
            self._closed = True
            return False

        def json(self):
            if not self._open or self._closed:
                raise RuntimeError("Response.json() called outside 'with' context!")
            return remote_payload

    with patch(
        "ui.i18n.localization_manager.http_get",
        return_value=ContextBoundResponse(),
    ):
        ok, _msg, restart_needed = lm._update_from_remote_worker()

    assert ok is True
    assert restart_needed is True
    assert local_file.is_file()
    assert "xx_YY" in json.loads(local_file.read_text(encoding="utf-8"))
    # Running session's in-memory translations must remain consistent until restart
    assert "xx_YY" not in lm.data


def test_restart_is_offered_until_the_downloaded_languages_are_loaded(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A second click before the restart must not claim that everything is up to date."""
    lm, local_file = _start_with_language_file(
        {"en_US": _locale()}, tmp_path, monkeypatch
    )
    payload = {"en_US": _locale(), "de_DE": _locale("Deutsch")}
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.json.return_value = payload

    with patch.object(localization_manager, "http_get", return_value=response):
        first = lm._update_from_remote_worker()
        saved_at = local_file.stat().st_mtime_ns
        second = lm._update_from_remote_worker()
        after_restart = LocalizationManager()._update_from_remote_worker()

    assert first == second
    assert first[::2] == (True, True)
    assert local_file.stat().st_mtime_ns == saved_at
    assert after_restart[::2] == (True, False)
    assert after_restart[1] != first[1]


def test_get_localization_manager_thread_safe(monkeypatch: pytest.MonkeyPatch) -> None:
    """get_localization_manager safely initializes a single instance under concurrent access."""
    import threading

    from ui.i18n import localization_manager

    monkeypatch.setattr(localization_manager, "_instance", None)
    barrier = threading.Barrier(8)
    results: list[LocalizationManager] = []
    results_lock = threading.Lock()

    def worker() -> None:
        barrier.wait()
        inst = get_localization_manager()
        with results_lock:
            results.append(inst)

    threads = [threading.Thread(target=worker) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=5)

    assert len(results) == 8
    assert len({id(inst) for inst in results}) == 1


def test_load_local_file_protects_data_under_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """load_local_file acquires self._lock while updating self.data."""
    from ui.i18n import localization_manager

    local_file = tmp_path / "translations.json"
    local_file.write_text(json.dumps({"xx_YY": _locale("Locked")}), encoding="utf-8")
    monkeypatch.setattr(localization_manager, "LOCAL_FILE_PATH", str(local_file))

    lm = LocalizationManager()
    acquire_count = 0

    class TrackingRLock:
        def __init__(self, inner) -> None:
            self._inner = inner

        def __enter__(self):
            nonlocal acquire_count
            acquire_count += 1
            return self._inner.__enter__()

        def __exit__(self, *args):
            return self._inner.__exit__(*args)

    lm._lock = TrackingRLock(lm._lock)  # type: ignore[assignment]
    lm.load_local_file()
    assert acquire_count >= 1
    assert "xx_YY" in lm.data


def _start_with_language_file(
    payload: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> tuple[LocalizationManager, Path]:
    local_file = tmp_path / "translations.json"
    local_file.write_text(json.dumps(payload), encoding="utf-8")
    monkeypatch.setattr(localization_manager, "LOCAL_FILE_PATH", str(local_file))
    monkeypatch.setattr(
        localization_manager, "LOCAL_FILE_BAK_PATH", f"{local_file}.bak"
    )
    monkeypatch.setattr(
        localization_manager, "resource_path", lambda _p: str(tmp_path / "none")
    )
    return LocalizationManager(), local_file


def test_language_file_never_replaces_embedded_english(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"en_US": _locale(), "de_DE": _locale("Deutsch")}
    payload["en_US"]["Common"]["Yes"] = "Old English"
    payload["de_DE"]["Common"]["Yes"] = "Ja"
    lm, local_file = _start_with_language_file(payload, tmp_path, monkeypatch)
    lm.active_locale = "en_US"
    assert lm.tr("Common.Yes") == "Yes"
    lm.active_locale = "de_DE"
    assert lm.tr("Common.Yes") == "Ja"

    payload["en_US"]["Common"]["Yes"] = "New English"
    response = MagicMock(status_code=200)
    response.__enter__.return_value = response
    response.json.return_value = payload
    with patch.object(localization_manager, "http_get", return_value=response):
        success, _message, restart_needed = lm._update_from_remote_worker()
    assert success
    assert not restart_needed
    assert json.loads(local_file.read_text(encoding="utf-8")) == payload


def test_language_file_from_1_1_x_keeps_the_language(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    payload = {"de_DE": {"meta": {"name": "Deutsch"}, "Common": {"Yes": "Ja"}}}
    lm, local_file = _start_with_language_file(payload, tmp_path, monkeypatch)
    lm.active_locale = "de_DE"
    assert lm.tr("Common.Yes") == "Ja"
    assert lm.tr("Common.No") == "No"
    assert not lm.is_rtl("de_DE")
    assert local_file.exists()
