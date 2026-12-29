"""Automated consistency, completeness, and placeholder parity checks for all 16 translations."""

import json
import os
import re

import pytest
from _harness import SRC_DIR

from ui.i18n.localization_manager import FALLBACK_DATA, LocalizationManager

_ROOT_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
_TRANS_FILE = os.path.join(_ROOT_DIR, "translations.json")


def _flatten_keys(data: dict, prefix: str = "") -> dict[str, str]:
    """Recursively flattens a nested dictionary to dot-separated key-value pairs."""
    result: dict[str, str] = {}
    for key, value in data.items():
        full_key = f"{prefix}.{key}" if prefix else key
        if isinstance(value, dict):
            result.update(_flatten_keys(value, full_key))
        else:
            result[full_key] = str(value)
    return result


@pytest.fixture(scope="module")
def translations() -> dict:
    with open(_TRANS_FILE, encoding="utf-8") as f:
        return json.load(f)


def test_all_locales_have_complete_keys(translations: dict) -> None:
    """Every single locale in translations.json must provide every key found in en_US."""
    en_map = _flatten_keys(translations["en_US"])
    en_keys = set(en_map.keys())

    for locale_code, content in translations.items():
        if locale_code == "en_US":
            continue
        loc_map = _flatten_keys(content)
        missing = en_keys - set(loc_map.keys())
        assert missing == set(), (
            f"Locale '{locale_code}' is missing {len(missing)} translation key(s): {sorted(missing)}"
        )


def test_placeholders_parity_across_all_locales(translations: dict) -> None:
    """Format placeholders like {0} or {1} must exactly match the en_US reference string."""
    en_map = _flatten_keys(translations["en_US"])
    placeholder_regex = re.compile(r"\{[0-9a-zA-Z_]+\}")

    for locale_code, content in translations.items():
        if locale_code == "en_US":
            continue
        loc_map = _flatten_keys(content)
        for key, en_text in en_map.items():
            en_placeholders = set(placeholder_regex.findall(en_text))
            if not en_placeholders:
                continue
            loc_text = loc_map.get(key, "")
            loc_placeholders = set(placeholder_regex.findall(loc_text))
            assert en_placeholders == loc_placeholders, (
                f"Placeholder mismatch in locale '{locale_code}' for key '{key}': "
                f"expected {en_placeholders}, got {loc_placeholders}"
            )


def test_fallback_data_has_all_en_keys(translations: dict) -> None:
    """FALLBACK_DATA in localization_manager.py must match en_US from translations.json."""
    en_map = _flatten_keys(translations["en_US"])
    fb_map = _flatten_keys(FALLBACK_DATA["en_US"])
    missing_in_fb = set(en_map.keys()) - set(fb_map.keys())
    assert missing_in_fb == set(), (
        f"FALLBACK_DATA is missing keys from translations.json: {sorted(missing_in_fb)}"
    )

    for locale_code, content in translations.items():
        loc_map = _flatten_keys(content)
        missing_from_fb = set(fb_map.keys()) - set(loc_map.keys())
        assert missing_from_fb == set(), (
            f"Locale {locale_code} missing FALLBACK_DATA keys: {sorted(missing_from_fb)}"
        )


def test_all_literal_tr_keys_exist_in_fallback(
    loc_manager: LocalizationManager,
) -> None:
    """Every literal tr('...') key in src/ must exist in FALLBACK_DATA."""
    fallback_data = loc_manager.data["en_US"]
    tr_pattern = re.compile(r'\btr\(\s*["\']([A-Za-z0-9_.]+)["\']')

    missing_keys: set[str] = set()
    scanned_count = 0

    for root, _, files in os.walk(SRC_DIR):
        for file in files:
            if file.endswith(".py"):
                filepath = os.path.join(root, file)
                with open(filepath, encoding="utf-8") as f:
                    content = f.read()
                for match in tr_pattern.finditer(content):
                    key = match.group(1)
                    scanned_count += 1
                    cur = fallback_data
                    found = True
                    for k in key.split("."):
                        if isinstance(cur, dict) and k in cur:
                            cur = cur[k]
                        else:
                            found = False
                            break
                    if not found or not isinstance(cur, str):
                        missing_keys.add(key)

    assert scanned_count > 100
    assert missing_keys == set(), f"Missing keys in FALLBACK_DATA: {missing_keys}"


def test_translations_json_has_inject_and_notify_keys_in_all_locales(
    translations: dict,
) -> None:
    required_inject_keys = [
        "ModuleNotFoundTitle",
        "ModuleNotFound",
        "DllMissingTitle",
        "DllMissing",
        "NotADllTitle",
        "NotADll",
        "BadArchTitle",
        "BadArch",
        "ProcessGoneTitle",
        "ProcessGone",
        "Unknown",
    ]

    for locale_code, loc_data in translations.items():
        for key in required_inject_keys:
            assert key in loc_data.get("Inject", {}).get("Error", {}), (
                f"Locale {locale_code} missing Inject.Error.{key}"
            )
        assert "ConfigSaveFailed" in loc_data.get("Common", {}).get("Notify", {}), (
            f"Locale {locale_code} missing Common.Notify.ConfigSaveFailed"
        )
        assert "SettingWriteFailed" in loc_data.get("Settings", {}).get("Notify", {}), (
            f"Locale {locale_code} missing Settings.Notify.SettingWriteFailed"
        )


def test_no_arrows_in_help_strings(translations: dict) -> None:
    """Directional arrows (↖/↗) must not appear in Inject.Help strings."""
    for loc, tree in translations.items():
        start_steps = tree.get("Inject", {}).get("Help", {}).get("StartGtaSteps", "")
        inject_steps = tree.get("Inject", {}).get("Help", {}).get("InjectSteps", "")
        assert "\u2196" not in start_steps, f"Arrow ↖ found in StartGtaSteps for {loc}"
        assert "\u2197" not in start_steps, f"Arrow ↗ found in StartGtaSteps for {loc}"
        assert "\u2196" not in inject_steps, f"Arrow ↖ found in InjectSteps for {loc}"
        assert "\u2197" not in inject_steps, f"Arrow ↗ found in InjectSteps for {loc}"


def test_rtl_detection_and_safe_mode_strings(
    loc_manager: LocalizationManager,
) -> None:
    """LocalizationManager identifies RTL locales and formats localized strings."""
    assert loc_manager.is_rtl("en_US") is False
    assert loc_manager.is_rtl("de_DE") is False
    assert loc_manager.is_rtl("ja_JP") is False
    assert loc_manager.is_rtl("ar_SA") is True

    loc_manager.set_locale("en_US")
    msg_en = loc_manager.tr(
        "Settings.Notify.LuaSafeModeEnabled",
        "{0} script(s) moved to disabled (Safe Mode).",
    ).format(3)
    assert msg_en == "3 script(s) moved to disabled (Safe Mode)."

    loc_manager.set_locale("de_DE")
    msg_de = loc_manager.tr(
        "Settings.Notify.LuaSafeModeDisabled",
        "{0} Skript(e) wieder aktiviert.",
    ).format(5)
    assert msg_de == "5 Skript(e) wieder aktiviert."
