"""Maps launch and injection exceptions to localized user-facing UI messages."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.win32.injector import InjectionError
    from ui.i18n.localization_manager import LocalizationManager


def map_launch_error(error: Exception, loc_manager: LocalizationManager) -> str | None:
    """Translates launch-specific semantic exceptions into localized messages."""
    tr = loc_manager.tr
    if isinstance(error, FileNotFoundError):
        args = error.args
        if args:
            code = args[0]
            if code == "no_exe_found":
                path = args[1] if len(args) > 1 else ""
                return tr(
                    "Inject.Error.NoExeFound", "Executable not found at '{0}'"
                ).format(path)
            if code == "no_rockstar_path":
                return tr(
                    "Inject.Error.NoRockstarPath",
                    "Could not find Rockstar Games installation path.",
                )
            if code == "custom_path_invalid":
                return tr(
                    "Inject.Error.CustomPathInvalid",
                    "The custom GTA V path is not set or no longer exists.\n"
                    "Set it again on the Settings page.",
                )
    if (
        isinstance(error, RuntimeError)
        and len(error.args) > 0
        and error.args[0] == "launch_failed"
    ):
        return tr(
            "Inject.Error.LaunchFailed",
            "Error launching game. See logs for details.",
        )
    return None


def map_injection_error(
    error: InjectionError, loc_manager: LocalizationManager
) -> tuple[str, str, int]:
    """Maps a classified injection failure to (title, message, duration_ms)."""
    tr = loc_manager.tr
    reason = getattr(error, "reason", "unknown")
    if reason == "module_not_found":
        return (
            tr("Inject.Error.ModuleNotFoundTitle", "Injection Failed"),
            tr(
                "Inject.Error.ModuleNotFound",
                "GTA V could not load the YimMenu DLL — it may be incomplete "
                "or missing a dependency.\n"
                "Re-download it on the Download page. If it keeps failing, "
                "install the latest Microsoft Visual C++ Redistributable (x64).",
            ),
            12000,
        )
    if reason == "dll_missing":
        return (
            tr("Inject.Error.DllMissingTitle", "DLL Not Found"),
            tr(
                "Inject.Error.DllMissing",
                "The menu DLL wasn't found on disk.\n"
                "Your antivirus may have quarantined it — YimMenu is often "
                "flagged. Add an exception for this file only, then "
                "re-download it on the Download page.",
            ),
            12000,
        )
    if reason == "not_a_dll":
        return (
            tr("Inject.Error.NotADllTitle", "Not a Valid DLL"),
            tr(
                "Inject.Error.NotADll",
                "The selected file isn't a valid Windows DLL.\n"
                "Pick the correct YimMenu DLL, or use YMU's built-in "
                "download to get the right one.",
            ),
            10000,
        )
    if reason == "bad_architecture":
        return (
            tr("Inject.Error.BadArchTitle", "Incompatible DLL"),
            tr(
                "Inject.Error.BadArch",
                "GTA V needs a 64-bit YimMenu DLL, but the selected DLL "
                "isn't compatible.\n"
                "Use the official DLL for your edition — both Legacy and "
                "Enhanced are 64-bit.",
            ),
            10000,
        )
    if reason == "process_gone":
        return (
            tr("Inject.Error.ProcessGoneTitle", "Game Closed"),
            tr(
                "Inject.Error.ProcessGone",
                "GTA V closed before injection finished.\n"
                "Start the game, wait for it to finish loading, then try again.",
            ),
            8000,
        )
    if reason in ("module_not_loaded", "verification_failed"):
        return (
            tr(
                "Inject.Error.VerificationFailedTitle",
                "Injection Unconfirmed",
            ),
            tr(
                "Inject.Error.VerificationFailed",
                "The DLL injection was triggered, but the module could not be verified in GTA V's memory.\n\n"
                "This usually happens when BattlEye is active, an antivirus blocked it, or the game crashed.",
            ),
            12000,
        )
    return (
        tr("Common.Error", "Injection Failed"),
        tr(
            "Inject.Error.Unknown",
            "Injection failed for an unexpected reason.\n"
            "See ymu.log for the full error.\n\nDetails: {0}",
        ).format(getattr(error, "detail", "") or str(error)),
        10000,
    )
