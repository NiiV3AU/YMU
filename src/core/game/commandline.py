# commandline.py - GTA V commandline.txt management, -nobattleye toggle, and in-place UAC elevation.

import ctypes
import logging
import os
import re
import stat
import subprocess
import sys
import threading
import uuid
from collections.abc import Callable, Generator, Sequence
from contextlib import contextmanager, suppress
from ctypes import wintypes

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

ELEVATED_ENABLE_FLAG = "--elevated-nobattleye-enable"
ELEVATED_DISABLE_FLAG = "--elevated-nobattleye-disable"
_ELEVATED_FLAGS = {ELEVATED_ENABLE_FLAG: True, ELEVATED_DISABLE_FLAG: False}
_COMMANDLINE_FILENAME = "commandline.txt"
_MAX_COMMANDLINE_BYTES = 1024 * 1024

_NOBATTLEYE_RE = re.compile(r"(?i)(?:^|\s)-nobattleye(?:\s|$)")
_ELEVATED_WAIT_MS = 60_000


def _detect_encoding_from_bytes(raw: bytes) -> str:
    """Detects UTF-16 BOM from leading file bytes, defaulting to utf-8-sig."""
    if raw.startswith(b"\xfe\xff"):
        return "utf-16-be"
    if raw.startswith(b"\xff\xfe"):
        return "utf-16"
    return "utf-8-sig"


def _detect_encoding(path: str) -> str:
    """Detects if file uses UTF-16 BOM, otherwise defaults to utf-8-sig."""
    try:
        with open(path, "rb") as f:
            return _detect_encoding_from_bytes(f.read(2))
    except OSError:
        pass
    return "utf-8-sig"


def _read_commandline_once(path: str) -> tuple[str, str]:
    """Read commandline.txt in a single open and return (detected_encoding, text)."""
    with open(path, "rb") as f:
        raw = f.read()
    enc = _detect_encoding_from_bytes(raw)
    content = raw.decode(enc, errors="surrogateescape")
    if enc == "utf-16-be":
        content = content.lstrip("\ufeff")
    return enc, content


def _format_commandline_for_write(content: str, write_enc: str) -> str:
    """Ensure UTF-16 BE files retain their leading BOM when written back."""
    if write_enc == "utf-16-be" and not content.startswith("\ufeff"):
        return f"\ufeff{content}"
    return content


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
        try:
            _, content = _read_commandline_once(path)
            return bool(_NOBATTLEYE_RE.search(content))
        except (OSError, UnicodeError) as e:
            logger.warning(f"Could not read commandline.txt: {e}")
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


def _execute_elevated_nobattleye_cli(target: str, *, enable: bool) -> int:
    """Toggle -nobattleye in commandline.txt inside an elevated child.

    The child derives the new content itself, so an unelevated program can never
    supply text that ends up in a protected directory.
    """
    path = _validate_elevated_target(target)
    if path is None:
        return 2
    try:
        if os.path.isfile(path) and os.path.getsize(path) > _MAX_COMMANDLINE_BYTES:
            return 2
        return 0 if _apply_nobattleye(path, enable=enable) else 1
    except OSError:
        return 1


def run_elevated_commandline_cli(argv: Sequence[str]) -> int | None:
    """Execute elevated commandline.txt subcommand if requested; otherwise return None."""
    if not argv or argv[0] not in _ELEVATED_FLAGS:
        return None
    if len(argv) != 3 or argv[1] != "--target":
        return 2
    return _execute_elevated_nobattleye_cli(argv[2], enable=_ELEVATED_FLAGS[argv[0]])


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
        wait_res = kernel32.WaitForSingleObject(sei.hProcess, _ELEVATED_WAIT_MS)
        if wait_res == WAIT_TIMEOUT:
            # This is the onefile bootstrap. Ending it would not stop its child,
            # which does the write.
            logger.warning(f"Elevated {action_desc} for {path} is still running.")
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


def _elevated_set_nobattleye(path: str, enable: bool) -> bool:
    """Toggles -nobattleye via an elevated YMU child process (triggers Windows UAC)."""
    flag = ELEVATED_ENABLE_FLAG if enable else ELEVATED_DISABLE_FLAG
    try:
        if not _run_elevated_self_command(
            [flag, "--target", path],
            action_desc="update",
            path=path,
        ):
            return False
        return is_nobattleye_enabled(os.path.dirname(path)) is enable
    except OSError as e:
        logger.error(f"Error during elevated update: {e}")
        return False


def _cleanup_temp_file(temp_path: str) -> None:
    if os.path.isfile(temp_path):
        try:
            os.remove(temp_path)
        except OSError:
            pass


@contextmanager
def _read_only_lifted(path: str) -> Generator[None]:
    """Clears the read-only attribute for a change and restores it afterwards.

    The attribute also binds administrators, so elevation cannot replace this.
    """
    if not os.path.isfile(path) or os.stat(path).st_mode & stat.S_IWRITE:
        yield
        return
    os.chmod(path, stat.S_IWRITE)
    try:
        yield
    finally:
        with suppress(OSError):
            os.chmod(path, stat.S_IREAD)


def _write_temp_and_replace(path: str, content: str, encoding: str) -> None:
    temp_path = f"{path}.{os.getpid()}.{uuid.uuid4().hex}.tmp"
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
        with _read_only_lifted(path):
            os.replace(temp_path, path)
    except Exception:
        _cleanup_temp_file(temp_path)
        raise


def _apply_nobattleye(path: str, *, enable: bool) -> bool:
    """Update commandline.txt in this process.

    Raises PermissionError when writing requires administrator rights.
    """
    file_exists = os.path.isfile(path)
    existing = ""
    enc = "utf-8-sig"
    if file_exists:
        try:
            enc, existing = _read_commandline_once(path)
        except (OSError, UnicodeError) as e:
            logger.error(f"Could not read commandline.txt: {e}")
            return False

    write_enc = enc if enc in ("utf-16", "utf-16-be") else "utf-8"

    try:
        if enable:
            if _NOBATTLEYE_RE.search(existing):
                return True
            newline = "\r\n" if "\r\n" in existing else "\n"
            new_content = existing
            if new_content and not new_content.endswith(("\r\n", "\n")):
                new_content += newline
            new_content += f"-nobattleye{newline}"
            _write_temp_and_replace(
                path, _format_commandline_for_write(new_content, write_enc), write_enc
            )
            logger.info(f"Added -nobattleye to {path}")
            return True

        if not _NOBATTLEYE_RE.search(existing):
            return True
        cleaned_content = _remove_nobattleye_token(existing)
        if cleaned_content:
            _write_temp_and_replace(
                path,
                _format_commandline_for_write(cleaned_content, write_enc),
                write_enc,
            )
            logger.info(f"Removed -nobattleye from {path}")
        else:
            with _read_only_lifted(path):
                os.remove(path)
            logger.info(f"Removed empty commandline.txt at {path}")
        return True
    except PermissionError:
        raise
    except (OSError, UnicodeError) as e:
        logger.error(f"Could not update commandline.txt: {e}")
        return False


def set_nobattleye_enabled(
    gta_dir: str,
    enable: bool,
    *,
    elevated_func: Callable[[str, bool], bool] | None = None,
) -> bool:
    """Adds or removes -nobattleye in commandline.txt inside gta_dir.

    Preserves other existing commandline arguments. If -nobattleye was
    the only argument when disabling, deletes commandline.txt cleanly.
    Falls back to a Windows UAC prompt if admin rights are required.
    """
    if not gta_dir or not os.path.isdir(gta_dir):
        return False
    path = os.path.join(gta_dir, _COMMANDLINE_FILENAME)

    try:
        with _commandline_lock:
            return _apply_nobattleye(path, enable=enable)
    except PermissionError:
        logger.info(f"Permission denied for {path}; requesting UAC elevation...")

    run_elevated = (
        elevated_func if elevated_func is not None else _elevated_set_nobattleye
    )
    if run_elevated(path, enable):
        logger.info(f"Updated {path} via elevated prompt")
        return True
    logger.error("Could not update commandline.txt (elevation failed or denied)")
    return False
