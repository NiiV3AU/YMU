# launcher.py - GTA V launcher execution, store dispatch, and directory resolution.

import logging
import os
import threading
from enum import StrEnum
from typing import TYPE_CHECKING

from core import menu_modes
from core.config import get_config
from core.win32.process import (
    _get_process_image_path,
    find_gta_pid,
    is_admin,
    open_via_shell,
)

if TYPE_CHECKING:
    from core.menu_modes import MenuMode

logger = logging.getLogger(__name__)


class LauncherKind(StrEnum):
    STEAM = "steam"
    EPIC = "epic"
    ROCKSTAR = "rockstar"
    CUSTOM = "custom"


_dir_cache_lock = threading.Lock()
_gta_dir_cache: dict[str, str | None] = {}


def invalidate_gta_dir_cache() -> None:
    """Clears the cached GTA V install directory resolutions."""
    with _dir_cache_lock:
        _gta_dir_cache.clear()


def _is_other_edition(path: str, mode: "MenuMode") -> bool:
    """True if `path` holds the game of another edition, but not the one of `mode`.

    A folder without any known game executable, e.g. only PlayGTAV.exe, counts
    as usable, because nothing proves which edition it is.
    """

    def has_game(candidate: "MenuMode") -> bool:
        return any(
            os.path.isfile(os.path.join(path, exe))
            for exe in candidate.target_executables
        )

    return not has_game(mode) and any(
        has_game(other) for other in menu_modes.MODES.values() if other.key != mode.key
    )


def get_gta_directory(mode: "MenuMode | None" = None) -> str | None:
    """Resolves the GTA V install directory for the specified or active edition.

    Resolution precedence:
    1. User-configured custom directory in config ('paths.gta_dir') if it exists
       and does not hold the other edition.
    2. Process image path of the currently running GTA V process.
    3. Directory found by an earlier call, e.g. from a game that has since closed.
    4. Rockstar registry install directory for the edition.
    """
    if mode is None:
        mode = menu_modes.get_mode(get_config().get_mode_key())

    custom_dir = get_config().get_gta_dir()
    if (
        custom_dir
        and isinstance(custom_dir, str)
        and os.path.isdir(custom_dir)
        and not _is_other_edition(custom_dir, mode)
    ):
        return custom_dir

    pid = find_gta_pid(mode.target_executables)
    if pid:
        exe_path = _get_process_image_path(pid)
        if exe_path and os.path.isfile(exe_path):
            resolved = os.path.dirname(exe_path)
            with _dir_cache_lock:
                _gta_dir_cache[mode.key] = resolved
            return resolved

    with _dir_cache_lock:
        cached = _gta_dir_cache.get(mode.key)
        if cached and os.path.isdir(cached):
            return cached

    reg_dir = menu_modes.get_install_dir(mode)
    if reg_dir and os.path.isdir(reg_dir):
        with _dir_cache_lock:
            _gta_dir_cache[mode.key] = reg_dir
        return reg_dir

    return None


def _open_target(target: str) -> None:
    """Start an executable or open a store URI without passing on elevated rights."""
    if is_admin():
        open_via_shell(target)
    else:
        os.startfile(target)


def start_game_from_dir(path: str, mode: "MenuMode") -> str:
    """Finds the edition's launch executable inside `path` and starts it.

    PlayGTAV.exe is the standard launcher shim; the direct edition executable
    is the fallback for custom/exotic installs. The game never inherits
    administrator rights from an elevated YMU.
    """
    if _is_other_edition(path, mode):
        logger.error(f"'{path}' does not hold {mode.display_name}")
        raise FileNotFoundError("no_exe_found", path)
    executable_path = next(
        (
            os.path.join(path, exe)
            for exe in mode.launch_executables
            if os.path.exists(os.path.join(path, exe))
        ),
        None,
    )
    if not executable_path:
        logger.error(f"Executable not found at '{path}'")
        raise FileNotFoundError("no_exe_found", path)
    try:
        _open_target(executable_path)
        return "Success"
    except OSError as e:
        logger.exception(f"Failed to start {executable_path}")
        raise RuntimeError("launch_failed") from e


def launch_game(
    launcher: LauncherKind | str,
    mode: "MenuMode",
    custom_dir: str | None = None,
) -> str:
    """Dispatches game launch to the chosen launcher mechanism or store URI."""
    launcher_key = str(launcher).lower()
    logger.info(
        f"Attempting to launch {mode.display_name} via '{launcher_key}' launcher."
    )

    if launcher_key == LauncherKind.STEAM:
        uri = mode.steam_uri
    elif launcher_key == LauncherKind.EPIC:
        uri = mode.epic_uri
    else:
        uri = None

    if uri:
        try:
            _open_target(uri)
        except OSError as e:
            logger.exception(f"Failed to open URI for {launcher_key}")
            raise RuntimeError("launch_failed") from e
        logger.info(f"Successfully sent launch command to '{launcher_key}'.")
        return f"Launch command sent to {launcher_key}."

    if launcher_key == LauncherKind.ROCKSTAR:
        path = menu_modes.get_install_dir(mode)
        if not path:
            logger.error("Could not find Rockstar Games installation path.")
            raise FileNotFoundError("no_rockstar_path")
        return start_game_from_dir(path, mode)

    if launcher_key == LauncherKind.CUSTOM:
        if not custom_dir or not os.path.isdir(custom_dir):
            logger.error("The custom GTA V path is not set or no longer exists.")
            raise FileNotFoundError("custom_path_invalid")
        return start_game_from_dir(custom_dir, mode)

    logger.error(
        f"Logic Error: Attempted to launch with unhandled launcher: {launcher_key}"
    )
    raise ValueError(f"Internal Error: Unhandled launcher {launcher_key}")
