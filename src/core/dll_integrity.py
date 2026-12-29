# dll_integrity.py - Detects menu DLLs that changed between download and injection.

import logging
import os

from core import release_service
from core.menu_modes import MenuMode
from core.paths import YMU_DLL_DIR
from core.win32.injector import InjectionError

logger = logging.getLogger(__name__)


def ensure_dll_unchanged(
    mode: MenuMode, dll_path: str, accepted_sha256: str | None = None
) -> None:
    """Raise InjectionError("dll_changed") if YMU's own copy of the DLL was altered.

    The error's `detail` carries the current SHA-256. Passing it back as
    `accepted_sha256` confirms exactly that file, not whatever lies there later.

    Custom DLLs are exempt: users pick them on purpose and often rebuild them, so
    a warning after every build would only teach them to click it away. A DLL
    without a remembered hash is trusted once and remembered from then on.
    """
    managed_path = os.path.join(YMU_DLL_DIR, mode.dll_name)
    if os.path.normcase(os.path.abspath(dll_path)) != os.path.normcase(
        os.path.abspath(managed_path)
    ):
        return

    current = release_service.get_local_sha256(dll_path)
    if current is None:
        return
    remembered = release_service.get_remembered_dll_hash(mode.dll_name)
    if current == remembered:
        return

    release, _etag, _is_fresh = release_service.get_cached_release(mode.repo)
    matches_github = (
        release is not None
        and release.checksum is not None
        and release.checksum.lower() == current
    )
    if remembered is not None and not matches_github and current != accepted_sha256:
        logger.warning(
            "%s changed since it was downloaded: expected %s, found %s",
            dll_path,
            remembered,
            current,
        )
        raise InjectionError("dll_changed", current, mode_key=mode.key)
    release_service.remember_dll_hash(mode.dll_name, current)
