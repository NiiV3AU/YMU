# lua_manager.py - Handles enabling and disabling of Lua scripts by moving files.
# All functions take explicit directories so the caller decides which edition
# (Legacy or Enhanced, see menu_modes.py) is being managed.
import logging
import os
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.menu_modes import MenuMode

logger = logging.getLogger(__name__)


def _is_safe_filename(filename: str) -> bool:
    """Checks if the script filename is safe and contains no traversal attempts."""
    if not filename or not isinstance(filename, str):
        return False
    if os.path.basename(filename) != filename:
        return False
    return not any(sep in filename for sep in ("/", "\\", ".."))


def _get_lua_files(directory: str) -> list[str]:
    """Helper function to find all .lua files in a directory."""
    if not os.path.isdir(directory):
        return []

    try:
        entries = os.listdir(directory)
    except OSError as e:
        logger.warning("Could not list Lua script directory %s: %s", directory, e)
        return []

    return [
        f
        for f in entries
        if f.lower().endswith(".lua") and os.path.isfile(os.path.join(directory, f))
    ]


def scripts_available(appdata_dir: str) -> bool:
    """True if the edition's AppData directory exists (i.e. it is installed)."""
    return os.path.isdir(appdata_dir)


def get_scripts(scripts_dir: str, disabled_dir: str) -> dict[str, list[str]]:
    """
    Returns a dictionary with lists of enabled and disabled lua scripts,
    with the '.lua' suffix removed for display.
    """
    enabled_scripts_full = _get_lua_files(scripts_dir)
    disabled_scripts_full = _get_lua_files(disabled_dir)

    def _strip_lua_ext(name: str) -> str:
        return name[:-4] if name.lower().endswith(".lua") else name

    # Same order as LuaScriptListModel.add_script: display names without case.
    enabled_display = sorted(map(_strip_lua_ext, enabled_scripts_full), key=str.lower)
    disabled_display = sorted(map(_strip_lua_ext, disabled_scripts_full), key=str.lower)

    logger.debug(f"Found enabled scripts: {enabled_display}")
    logger.debug(f"Found disabled scripts: {disabled_display}")

    return {"enabled": enabled_display, "disabled": disabled_display}


def _move_script(src: str, dest: str) -> None:
    """Moves a script and raises FileExistsError if `dest` is already taken.

    shutil.move() is not an option: when the rename is refused it copies instead,
    which replaces another script of the same name, and it leaves a second copy
    behind if the source is open in another program.
    """
    os.rename(src, dest)


def enable_script(scripts_dir: str, disabled_dir: str, filename: str) -> bool:
    """Moves a script from the 'disabled' folder to the 'scripts' folder."""
    if not _is_safe_filename(filename):
        logger.error(f"Cannot enable script with unsafe name: '{filename}'")
        return False

    actual_filename = f"{filename}.lua"

    src = os.path.join(disabled_dir, actual_filename)
    dest = os.path.join(scripts_dir, actual_filename)

    if not os.path.exists(src):
        logger.error(
            f"Cannot enable script '{actual_filename}', it does not exist in the disabled folder."
        )
        return False

    try:
        os.makedirs(scripts_dir, exist_ok=True)
        _move_script(src, dest)
        logger.info(f"Enabled script: {actual_filename}")
        return True
    except OSError:
        logger.exception(f"Error enabling script {actual_filename}")
        return False


def disable_script(scripts_dir: str, disabled_dir: str, filename: str) -> bool:
    """Moves a script from the 'scripts' folder to the 'disabled' folder."""
    if not _is_safe_filename(filename):
        logger.error(f"Cannot disable script with unsafe name: '{filename}'")
        return False

    actual_filename = f"{filename}.lua"

    src = os.path.join(scripts_dir, actual_filename)
    dest = os.path.join(disabled_dir, actual_filename)

    if not os.path.exists(src):
        logger.error(
            f"Cannot disable script '{actual_filename}', it does not exist in the scripts folder."
        )
        return False

    try:
        os.makedirs(disabled_dir, exist_ok=True)
        _move_script(src, dest)
        logger.info(f"Disabled script: {actual_filename}")
        return True
    except OSError:
        logger.exception(f"Error disabling script {actual_filename}")
        return False


def bulk_toggle_scripts(mode: "MenuMode", disable: bool) -> tuple[int, list[str]]:
    """Moves all Lua scripts to the disabled/ directory (disable=True) or back (disable=False).

    Returns:
        tuple of (number of moved scripts, display names of scripts that stayed).
    Raises OSError if the folders cannot be read or created.
    """
    src_dir = mode.scripts_dir if disable else mode.disabled_scripts_dir
    dst_dir = mode.disabled_scripts_dir if disable else mode.scripts_dir

    if not os.path.isdir(src_dir):
        return 0, []

    os.makedirs(dst_dir, exist_ok=True)

    moved_count = 0
    failed: list[str] = []

    for item in os.listdir(src_dir):
        if item.lower().endswith(".lua"):
            src_file = os.path.join(src_dir, item)
            dst_file = os.path.join(dst_dir, item)
            if os.path.isfile(src_file):
                try:
                    _move_script(src_file, dst_file)
                    moved_count += 1
                    logger.info(
                        "%s script: %s -> %s",
                        "Disabled" if disable else "Enabled",
                        src_file,
                        dst_file,
                    )
                except OSError as e:
                    logger.warning("Failed to move script %s: %s", src_file, e)
                    failed.append(item[:-4])

    return moved_count, failed
