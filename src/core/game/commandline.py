# commandline.py - GTA V commandline.txt management, -nobattleye toggle, and in-place UAC elevation.

import ctypes
import logging
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable, Sequence
from ctypes import wintypes
from dataclasses import dataclass

from core.paths import is_compiled, strip_nuitka_env
from core.win32.api import (
    SEE_MASK_NOCLOSEPROCESS,
    SHELLEXECUTEINFOW,
    WAIT_TIMEOUT,
    get_last_win32_error,
    kernel32,
    shell32,
)
from core.win32.handles import WinHandle

logger = logging.getLogger(__name__)

_commandline_lock = threading.RLock()

ELEVATED_WRITE_FLAG = "--elevated-commandline-write"
ELEVATED_DELETE_FLAG = "--elevated-commandline-delete"
_COMMANDLINE_FILENAME = "commandline.txt"
_MAX_ELEVATED_SOURCE_BYTES = 1024 * 1024


@dataclass(frozen=True, slots=True)
class _ElevationTask:
    path: str
    content: str | None
    encoding: str = "utf-8"


def _detect_encoding(path: str) -> str:
    """Detects if file uses UTF-16 BOM, otherwise defaults to utf-8-sig."""
    try:
        with open(path, "rb") as f:
            raw = f.read(2)
            if raw == b"\xfe\xff":
                return "utf-16-be"
            if raw == b"\xff\xfe":
                return "utf-16"
    except OSError:
        pass
    return "utf-8-sig"


def _remove_nobattleye_token(content: str) -> str:
    """Removes the -nobattleye token from commandline.txt content while strictly
    preserving other arguments, spacing (including tabs and spaces inside quotes),
    and line endings (CRLF or LF)."""
    lines = content.splitlines(keepends=True)
    new_lines = []
    for line in lines:
        ending = (
            "\r\n" if line.endswith("\r\n") else ("\n" if line.endswith("\n") else "")
        )
        body = line[: -len(ending)] if ending else line
        if body.strip().lower() == "-nobattleye":
            continue
        new_body = re.sub(r"(?i)(?<!\S)-nobattleye(?=\s|$)\s*", "", body)
        new_lines.append(new_body + ending)

    result = "".join(new_lines)
    return "" if not result.strip() else result


def is_nobattleye_enabled(gta_dir: str | None) -> bool:
    """Checks whether -nobattleye is set in commandline.txt inside gta_dir."""
    if not gta_dir or not os.path.isdir(gta_dir):
        return False
    path = os.path.join(gta_dir, "commandline.txt")
    with _commandline_lock:
        if not os.path.isfile(path):
            return False
        enc = _detect_encoding(path)
        try:
            with open(path, encoding=enc, errors="surrogateescape") as f:
                content = f.read()
            return bool(re.search(r"(?i)(?:^|\s)-nobattleye(?:\s|$)", content))
        except OSError:
            return False


def _validate_elevated_target(target: str) -> str | None:
    """Validate that an elevated CLI file target strictly points to commandline.txt."""
    if not target or "\x00" in target:
        return None
    abs_target = os.path.abspath(target)
    if os.path.basename(abs_target).lower() != _COMMANDLINE_FILENAME:
        return None
    if os.path.islink(abs_target) or os.path.isdir(abs_target):
        return None
    parent = os.path.dirname(abs_target)
    if not parent or not os.path.isdir(parent) or os.path.islink(parent):
        return None
    return abs_target


def _parse_elevated_cli_args(
    args: Sequence[str], *, require_source: bool
) -> tuple[str, str | None] | None:
    """Parse strict `--target` and optional `--source` CLI flags without stderr output."""
    target: str | None = None
    source: str | None = None
    idx = 0
    while idx < len(args):
        flag = args[idx]
        if idx + 1 >= len(args):
            return None
        value = args[idx + 1]
        if not value or "\x00" in value:
            return None
        if flag == "--target" and target is None:
            target = value
        elif flag == "--source" and require_source and source is None:
            source = value
        else:
            return None
        idx += 2

    if target is None or (require_source and source is None):
        return None
    return (target, source)


def _execute_elevated_write_cli(source: str, target: str) -> int:
    """Copy validated source temp file into commandline.txt inside an elevated child."""
    target_path = _validate_elevated_target(target)
    if target_path is None:
        return 2

    source_path = os.path.abspath(source)
    if (
        os.path.islink(source_path)
        or not os.path.isfile(source_path)
        or os.path.getsize(source_path) > _MAX_ELEVATED_SOURCE_BYTES
    ):
        return 2

    tmp_dst = f"{target_path}.ymu.tmp"
    try:
        with open(source_path, "rb") as src_f, open(tmp_dst, "wb") as dst_f:
            shutil.copyfileobj(src_f, dst_f)
            dst_f.flush()
            os.fsync(dst_f.fileno())
        os.replace(tmp_dst, target_path)
        return 0
    except OSError:
        if os.path.isfile(tmp_dst):
            try:
                os.remove(tmp_dst)
            except OSError:
                pass
        return 1


def _execute_elevated_delete_cli(target: str) -> int:
    """Delete commandline.txt inside an elevated child."""
    target_path = _validate_elevated_target(target)
    if target_path is None:
        return 2
    try:
        os.remove(target_path)
        return 0
    except FileNotFoundError:
        return 0
    except OSError:
        return 1


def run_elevated_commandline_cli(argv: Sequence[str]) -> int | None:
    """Execute elevated commandline.txt subcommand if requested; otherwise return None."""
    if not argv:
        return None
    cmd = argv[0]
    if cmd == ELEVATED_WRITE_FLAG:
        parsed = _parse_elevated_cli_args(argv[1:], require_source=True)
        if parsed is None or parsed[1] is None:
            return 2
        return _execute_elevated_write_cli(parsed[1], parsed[0])
    if cmd == ELEVATED_DELETE_FLAG:
        parsed = _parse_elevated_cli_args(argv[1:], require_source=False)
        if parsed is None:
            return 2
        return _execute_elevated_delete_cli(parsed[0])
    return None


def _resolve_self_elevation_launch(cli_args: Sequence[str]) -> tuple[str, str]:
    """Return `(executable, params)` for self-elevated YMU execution via ShellExecuteExW."""
    if is_compiled():
        executable = os.path.abspath(sys.argv[0])
        return executable, subprocess.list2cmdline(list(cli_args))

    main_py = os.path.abspath(
        os.path.join(os.path.dirname(__file__), "..", "..", "main.py")
    )
    script_path = main_py if os.path.isfile(main_py) else os.path.abspath(sys.argv[0])
    return sys.executable, subprocess.list2cmdline([script_path, *cli_args])


def _run_elevated_self_command(
    cli_args: Sequence[str], *, action_desc: str, path: str
) -> bool:
    """Run an elevated self-CLI command via UAC (`runas`) without spawning PowerShell."""
    executable, params = _resolve_self_elevation_launch(cli_args)

    sei = SHELLEXECUTEINFOW()
    sei.cbSize = ctypes.sizeof(SHELLEXECUTEINFOW)
    sei.fMask = SEE_MASK_NOCLOSEPROCESS
    sei.hwnd = None
    sei.lpVerb = "runas"
    sei.lpFile = executable
    sei.lpParameters = params
    sei.nShow = 0  # SW_HIDE

    removed_env = strip_nuitka_env()
    try:
        launched = bool(shell32.ShellExecuteExW(ctypes.byref(sei)))
    finally:
        if removed_env:
            os.environ.update(removed_env)

    if not launched:
        logger.warning(f"Elevated {action_desc} for {path} cancelled or failed.")
        return False

    if not sei.hProcess:
        return False

    with WinHandle(sei.hProcess):
        wait_res = kernel32.WaitForSingleObject(sei.hProcess, 10000)
        if wait_res == WAIT_TIMEOUT:
            logger.warning(
                f"Elevated {action_desc} for {path} timed out; terminating process."
            )
            kernel32.TerminateProcess(sei.hProcess, 1)
            kernel32.WaitForSingleObject(sei.hProcess, 1000)
            return False

        exit_code = wintypes.DWORD(0xFFFFFFFF)
        if not kernel32.GetExitCodeProcess(sei.hProcess, ctypes.byref(exit_code)):
            err = get_last_win32_error()
            logger.error(
                f"GetExitCodeProcess failed for elevated {action_desc} of {path}: winerror={err}"
            )
            return False
        if exit_code.value != 0:
            logger.error(
                f"Elevated {action_desc} process exited with non-zero code: {exit_code.value}"
            )
            return False
        return True


def _elevated_write_file(path: str, content: str, encoding: str) -> bool:
    """Writes content to commandline.txt via an elevated YMU child process (triggers Windows UAC)."""
    temp_fd, temp_path = tempfile.mkstemp(prefix="ymu_cmd_", suffix=".txt")
    try:
        with os.fdopen(
            temp_fd, "w", encoding=encoding, errors="surrogateescape", newline=""
        ) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())

        if not _run_elevated_self_command(
            [ELEVATED_WRITE_FLAG, "--source", temp_path, "--target", path],
            action_desc="write",
            path=path,
        ):
            return False
        return os.path.isfile(path)
    except OSError as e:
        logger.error(f"Error during elevated write: {e}")
        return False
    finally:
        if os.path.isfile(temp_path):
            try:
                os.remove(temp_path)
            except OSError:
                pass


def _elevated_delete_file(path: str) -> bool:
    """Deletes commandline.txt via an elevated YMU child process (triggers Windows UAC)."""
    try:
        if not _run_elevated_self_command(
            [ELEVATED_DELETE_FLAG, "--target", path],
            action_desc="delete",
            path=path,
        ):
            return False
        return not os.path.isfile(path)
    except OSError as e:
        logger.error(f"Error during elevated delete: {e}")
        return False


def _resolve_elevated_write(
    func: Callable[[str, str, str], bool] | None = None,
) -> Callable[[str, str, str], bool]:
    if func is not None:
        return func
    pm = sys.modules.get("core.process_manager")
    if pm is not None:
        pm_func = getattr(pm, "_elevated_write_file", None)
        if pm_func is not None and (
            hasattr(pm_func, "assert_called")
            or hasattr(pm_func, "return_value")
            or type(pm_func).__name__ in ("Mock", "MagicMock")
        ):
            return pm_func
    return _elevated_write_file


def _resolve_elevated_delete(
    func: Callable[[str], bool] | None = None,
) -> Callable[[str], bool]:
    if func is not None:
        return func
    pm = sys.modules.get("core.process_manager")
    if pm is not None:
        pm_func = getattr(pm, "_elevated_delete_file", None)
        if pm_func is not None and (
            hasattr(pm_func, "assert_called")
            or hasattr(pm_func, "return_value")
            or type(pm_func).__name__ in ("Mock", "MagicMock")
        ):
            return pm_func
    return _elevated_delete_file


def _cleanup_temp_file(temp_path: str) -> None:
    if os.path.isfile(temp_path):
        try:
            os.remove(temp_path)
        except OSError:
            pass


def _write_temp_and_replace(path: str, content: str, encoding: str) -> None:
    temp_path = f"{path}.tmp"
    try:
        with open(
            temp_path,
            "w",
            encoding=encoding,
            errors="surrogateescape",
            newline="",
        ) as f:
            f.write(content)
            f.flush()
            os.fsync(f.fileno())
        os.replace(temp_path, path)
    except Exception:
        _cleanup_temp_file(temp_path)
        raise


def _apply_nobattleye_direct(
    gta_dir: str, path: str, *, enable: bool
) -> tuple[bool, _ElevationTask | None]:
    """Attempt in-process commandline.txt update under lock.

    Returns `(done_result, None)` when resolved directly, or
    `(False, _ElevationTask)` when PermissionError requires UAC outside the lock.
    """
    enc = _detect_encoding(path) if os.path.isfile(path) else "utf-8"
    write_enc = enc if enc in ("utf-16", "utf-16-be") else "utf-8"

    if enable:
        if is_nobattleye_enabled(gta_dir):
            return (True, None)
        existing = ""
        if os.path.isfile(path):
            try:
                with open(
                    path,
                    encoding=enc,
                    errors="surrogateescape",
                    newline="",
                ) as f:
                    existing = f.read()
            except OSError as e:
                logger.error(f"Could not read existing commandline.txt: {e}")
                return (False, None)

        newline = "\r\n" if "\r\n" in existing else "\n"
        new_content = existing
        if new_content and not new_content.endswith(("\r\n", "\n")):
            new_content += newline
        new_content += f"-nobattleye{newline}"

        try:
            _write_temp_and_replace(path, new_content, write_enc)
            logger.info(f"Added -nobattleye to {path}")
            return (True, None)
        except PermissionError:
            return (
                False,
                _ElevationTask(path=path, content=new_content, encoding=write_enc),
            )
        except (OSError, UnicodeError) as e:
            logger.error(f"Could not write to commandline.txt: {e}")
            return (False, None)

    if not os.path.isfile(path):
        return (True, None)
    try:
        with open(path, encoding=enc, errors="surrogateescape", newline="") as f:
            content = f.read()
    except OSError as e:
        logger.error(f"Could not read commandline.txt: {e}")
        return (False, None)

    cleaned_content = _remove_nobattleye_token(content)
    try:
        if cleaned_content:
            _write_temp_and_replace(path, cleaned_content, write_enc)
            logger.info(f"Removed -nobattleye from {path}")
        else:
            os.remove(path)
            logger.info(f"Removed empty commandline.txt at {path}")
        return (True, None)
    except PermissionError:
        return (
            False,
            _ElevationTask(
                path=path,
                content=cleaned_content or None,
                encoding=write_enc,
            ),
        )
    except (OSError, UnicodeError) as e:
        logger.error(f"Could not update/delete commandline.txt: {e}")
        return (False, None)


def set_nobattleye_enabled(
    gta_dir: str,
    enable: bool,
    *,
    elevated_write_func: Callable[[str, str, str], bool] | None = None,
    elevated_delete_func: Callable[[str], bool] | None = None,
) -> bool:
    """Adds or removes -nobattleye in commandline.txt inside gta_dir.

    Preserves other existing commandline arguments. If -nobattleye was
    the only argument when disabling, deletes commandline.txt cleanly.
    Falls back to a Windows UAC prompt if admin rights are required.
    """
    if not gta_dir or not os.path.isdir(gta_dir):
        return False
    path = os.path.join(gta_dir, _COMMANDLINE_FILENAME)

    do_elevated_write = _resolve_elevated_write(elevated_write_func)
    do_elevated_delete = _resolve_elevated_delete(elevated_delete_func)

    with _commandline_lock:
        direct_ok, elevation_task = _apply_nobattleye_direct(
            gta_dir, path, enable=enable
        )

    if elevation_task is None:
        return direct_ok

    action = "writing" if enable else "modifying"
    logger.info(f"Permission denied {action} {path}; requesting UAC elevation...")
    if elevation_task.content is not None:
        if do_elevated_write(
            elevation_task.path, elevation_task.content, elevation_task.encoding
        ):
            verb = "Added -nobattleye to" if enable else "Removed -nobattleye from"
            logger.info(f"{verb} {path} via elevated prompt")
            return True
    elif do_elevated_delete(elevation_task.path):
        logger.info(f"Deleted empty commandline.txt at {path} via elevated prompt")
        return True

    fail_verb = "write to" if enable else "modify/delete"
    logger.error(f"Could not {fail_verb} commandline.txt (elevation failed or denied)")
    return False
