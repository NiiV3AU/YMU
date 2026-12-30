import logging
import re
import threading
import time

import requests

from core import release_service
from core.paths import LOCAL_VERSION

logger = logging.getLogger(__name__)

REPO = "NiiV3AU/YMU"
# YMU updates passively: the version check below tells the user an update
# exists, and the UI opens this page so they can download the new build.
RELEASES_URL = f"https://github.com/{REPO}/releases/latest"

_update_cache: dict[str, tuple[tuple[str, str], float]] = {}
_update_cache_lock = threading.Lock()
ERROR_CACHE_DURATION_SECONDS = 60

# --- STATUS CONSTANTS ---
STATUS_ERROR = "ERROR"
STATUS_UPDATE_AVAILABLE = "UPDATE_AVAILABLE"
STATUS_UP_TO_DATE = "UP_TO_DATE"
STATUS_AHEAD = "AHEAD"


def _set_cached(result: tuple[str, str], ttl: float, current_time: float) -> None:
    with _update_cache_lock:
        _update_cache[REPO] = (result, current_time + ttl)


_VERSION_RE = re.compile(
    r"(\d+(?:\.\d+)*)(?:-([0-9A-Za-z.-]+)|([A-Za-z][0-9A-Za-z.-]*))?(?:\+[0-9A-Za-z.-]+)?"
)

VersionChunk = tuple[int, int, str]
VersionKey = tuple[
    tuple[int, ...],
    int,
    tuple[tuple[VersionChunk, ...], ...],
]


def _parse_prerelease(tag: str) -> tuple[tuple[VersionChunk, ...], ...]:
    parts: list[tuple[VersionChunk, ...]] = []
    for ident in tag.split("."):
        if not ident:
            continue
        if ident.isdigit():
            parts.append(((0, int(ident), ""),))
            continue
        chunks = tuple(
            (0, int(tok), "") if tok.isdigit() else (1, 0, tok.lower())
            for tok in re.findall(r"\d+|[A-Za-z]+|[^A-Za-z0-9]+", ident)
        )
        parts.append(chunks)
    return tuple(parts)


def parse_version_tuple(v: str) -> VersionKey:
    """Parse a semantic or tagged version string into a comparable tuple supporting >3 segments and pre-releases."""
    match = _VERSION_RE.search(v.strip())
    if not match:
        return ((0, 0, 0), 1, ())
    nums = [int(n) for n in match.group(1).split(".")]
    while len(nums) > 3 and nums[-1] == 0:
        nums.pop()
    while len(nums) < 3:
        nums.append(0)
    pre_tag = match.group(2) or match.group(3)
    if pre_tag:
        return (tuple(nums), 0, _parse_prerelease(pre_tag))
    return (tuple(nums), 1, ())


def check_for_updates(
    cancel_event: threading.Event | None = None,
) -> tuple[str, str]:
    """
    Returns tuple: (STATUS_CODE, DATA)
    DATA is either the remote version string or the error message/object.
    """
    if cancel_event is not None and cancel_event.is_set():
        return (STATUS_ERROR, "Cancelled")

    current_time = time.monotonic()

    with _update_cache_lock:
        if REPO in _update_cache:
            cached_data, expire_at = _update_cache[REPO]
            if current_time < expire_at:
                return cached_data

    logger.info("Checking for YMU updates...")
    try:
        provider = release_service.GitHubAPIProvider(
            repository=REPO, asset_extension=""
        )
        latest_release = provider.get_latest_release(cancel_event=cancel_event)

        if cancel_event is not None and cancel_event.is_set():
            return (STATUS_ERROR, "Cancelled")

        if not latest_release:
            err_res = (STATUS_ERROR, "Could not fetch release info")
            _set_cached(err_res, ERROR_CACHE_DURATION_SECONDS, current_time)
            return err_res

        remote_version = latest_release.version_tag

        if not _VERSION_RE.search(remote_version.strip()):
            err_res = (STATUS_ERROR, f"Unrecognized version format: {remote_version}")
            _set_cached(err_res, ERROR_CACHE_DURATION_SECONDS, current_time)
            return err_res

        local = parse_version_tuple(LOCAL_VERSION)
        remote = parse_version_tuple(remote_version)

        # Not kept here: cache.json already holds a fresh answer for five minutes, and
        # without a connection this may be an old one that the next click should replace.
        if remote > local:
            return (STATUS_UPDATE_AVAILABLE, remote_version)
        if remote == local:
            return (STATUS_UP_TO_DATE, remote_version)
        return (STATUS_AHEAD, remote_version)

    except release_service.RateLimitException as e:
        logger.warning(f"Rate limit during YMU update check: {e}")
        wait_m = getattr(e, "wait_minutes", None)
        ttl = (
            min(3600, wait_m * 60)
            if wait_m is not None
            else ERROR_CACHE_DURATION_SECONDS
        )
        err_res = (STATUS_ERROR, str(e))
        _set_cached(err_res, ttl, current_time)
        return err_res
    except Exception as e:
        if cancel_event is not None and cancel_event.is_set():
            return (STATUS_ERROR, "Cancelled")
        logger.exception("Update check failed")
        err_res = (STATUS_ERROR, str(e))
        # Without a connection GitHub was not asked, so the next click may try again.
        if not isinstance(e, (requests.ConnectionError, requests.Timeout)):
            _set_cached(err_res, ERROR_CACHE_DURATION_SECONDS, current_time)
        return err_res
