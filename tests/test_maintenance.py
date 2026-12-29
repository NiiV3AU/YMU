"""Tests for maintenance utilities and FSL status detection."""

from __future__ import annotations

import json
import os
from typing import TYPE_CHECKING

from core.maintenance import FslStatus, get_fsl_status
from ui.i18n.localization_manager import FALLBACK_DATA

if TYPE_CHECKING:
    from pathlib import Path


def test_missing_or_invalid_directory(tmp_path: Path) -> None:
    """None, empty, or non-existent paths return FslStatus.MISSING."""
    assert get_fsl_status(None) == FslStatus.MISSING
    assert get_fsl_status("") == FslStatus.MISSING
    assert get_fsl_status(str(tmp_path / "nonexistent")) == FslStatus.MISSING


def test_empty_directory(tmp_path: Path) -> None:
    """Directory without FSL DLLs returns FslStatus.MISSING."""
    assert get_fsl_status(str(tmp_path)) == FslStatus.MISSING


def test_unrelated_files_only(tmp_path: Path) -> None:
    """Directory with other files (e.g. GTA5.exe, dxgi.dll) returns FslStatus.MISSING."""
    for name in ("GTA5.exe", "commandline.txt", "d3d11.dll"):
        (tmp_path / name).write_text("test", encoding="utf-8")
    assert get_fsl_status(str(tmp_path)) == FslStatus.MISSING


def test_winmm_detected(tmp_path: Path) -> None:
    """WINMM.dll presence returns FslStatus.DETECTED."""
    (tmp_path / "WINMM.dll").write_text("mock binary", encoding="utf-8")
    assert get_fsl_status(str(tmp_path)) == FslStatus.DETECTED


def test_winmm_case_insensitive(tmp_path: Path) -> None:
    """winmm.dll in lowercase or mixed case returns FslStatus.DETECTED."""
    (tmp_path / "winmm.dll").write_text("mock binary", encoding="utf-8")
    assert get_fsl_status(str(tmp_path)) == FslStatus.DETECTED


def test_version_dll_deprecated(tmp_path: Path) -> None:
    """Legacy version.dll presence returns FslStatus.DEPRECATED."""
    (tmp_path / "version.dll").write_text("legacy binary", encoding="utf-8")
    assert get_fsl_status(str(tmp_path)) == FslStatus.DEPRECATED


def test_both_present_returns_deprecated(tmp_path: Path) -> None:
    """If legacy version.dll is present alongside WINMM.dll, warn as DEPRECATED to prevent crashes."""
    (tmp_path / "WINMM.dll").write_text("mock winmm", encoding="utf-8")
    (tmp_path / "version.dll").write_text("mock version", encoding="utf-8")
    assert get_fsl_status(str(tmp_path)) == FslStatus.DEPRECATED


def test_fallback_data_has_fsl_deprecated() -> None:
    """FALLBACK_DATA contains FslDeprecated string and tooltip."""
    settings = FALLBACK_DATA["en_US"].get("Settings", {})
    assert isinstance(settings, dict)
    paths = settings.get("Paths", {})
    assert isinstance(paths, dict)
    assert "FslDeprecated" in paths
    tooltip = paths.get("Tooltip")
    assert isinstance(tooltip, dict)
    assert "FslDeprecated" in tooltip


def test_translations_json_has_fsl_deprecated_all_locales() -> None:
    """All locales in translations.json have FslDeprecated and Tooltip.FslDeprecated."""
    root_dir = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    trans_file = os.path.join(root_dir, "translations.json")
    with open(trans_file, encoding="utf-8") as f:
        data = json.load(f)

    for locale_code, content in data.items():
        paths = content.get("Settings", {}).get("Paths", {})
        assert "FslDeprecated" in paths, (
            f"Locale '{locale_code}' is missing Settings.Paths.FslDeprecated"
        )
        assert "FslDeprecated" in paths.get("Tooltip", {}), (
            f"Locale '{locale_code}' is missing Settings.Paths.Tooltip.FslDeprecated"
        )


def test_maintenance_cache_reset_error_and_update_timer_stop(
    qtbot, dark_theme, worker_manager, loc_manager
) -> None:
    """Cache reset errors only notify without mutating the update button, and re-checking stops the reset timer."""
    from unittest.mock import patch

    from core import menu_modes
    from ui.app_bus import AppBus
    from ui.pages.settings.maintenance_card import MaintenanceCard

    bus = AppBus()
    notified: list[tuple[str, str, str]] = []
    bus.notify_requested.connect(
        lambda title, msg, icon_type="info", **_kw: notified.append(
            (title, msg, icon_type)
        )
    )
    card = MaintenanceCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
        app_bus=bus,
    )
    qtbot.addWidget(card)

    card.btn_check_for_updates.setText("YMU is up-to-date")
    card._update_btn_reset_timer.start()
    assert card._update_btn_reset_timer.isActive()

    card._on_cache_reset_error(OSError("cache locked"))
    assert notified
    assert notified[-1][2] == "error"
    assert card._update_btn_reset_timer.isActive()
    assert card.btn_check_for_updates.text() == "YMU is up-to-date"

    with patch.object(worker_manager, "run_exclusive", return_value=False):
        card._handle_check_for_updates()
    assert not card._update_btn_reset_timer.isActive()


def test_maintenance_update_dialog_defaults_no_and_validates_tuple(
    qtbot, dark_theme, worker_manager, loc_manager, monkeypatch
) -> None:
    """Malformed update check tuples notify error cleanly; update dialog defaults to No."""
    from PySide6.QtWidgets import QMessageBox

    from core import menu_modes, update_checker
    from ui.app_bus import AppBus
    from ui.pages.settings.maintenance_card import MaintenanceCard

    bus = AppBus()
    notified: list[str] = []
    bus.notify_requested.connect(
        lambda _title, _msg, icon_type="info", **_kw: notified.append(icon_type)
    )
    card = MaintenanceCard(
        theme_manager=dark_theme,
        worker_manager=worker_manager,
        loc_manager=loc_manager,
        get_mode=lambda: menu_modes.LEGACY,
        app_bus=bus,
    )
    qtbot.addWidget(card)

    # Malformed result must not raise ValueError/TypeError
    card._on_update_check_finished(("only_one",))
    assert notified == ["error"]

    captured: list[tuple[QMessageBox.StandardButtons, QMessageBox.StandardButton]] = []

    def fake_exec(msg_box: QMessageBox) -> int:
        default_btn = msg_box.defaultButton()
        std_default = (
            msg_box.standardButton(default_btn)
            if default_btn
            else QMessageBox.StandardButton.NoButton
        )
        captured.append((msg_box.standardButtons(), std_default))
        return int(QMessageBox.StandardButton.No)

    monkeypatch.setattr(QMessageBox, "exec", fake_exec)
    opened: list[str] = []
    monkeypatch.setattr(
        "ui.pages.settings.maintenance_card.open_external_url",
        lambda u: opened.append(u) or True,
    )

    card._on_update_check_finished((update_checker.STATUS_UPDATE_AVAILABLE, "9.9.9"))
    assert captured == [
        (
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
    ]
    assert opened == []
