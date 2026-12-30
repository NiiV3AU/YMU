# release_service.py

import abc
import contextlib
import copy
import hashlib
import json
import logging
import os
import re
import tempfile
import threading
import time
from collections.abc import Callable, Generator
from dataclasses import dataclass
from datetime import UTC
from email.utils import parsedate_to_datetime
from typing import Any, Protocol, runtime_checkable
from urllib.parse import unquote, urlparse

import requests

from core.http import http_get
from core.paths import USER_AGENT, YMU_CACHE_FILE_PATH, YMU_DLL_DIR

logger = logging.getLogger(__name__)


@runtime_checkable
class SupportsEmit(Protocol):
    """A Qt Signal (has .emit) or any object exposing an emit(int) method."""

    def emit(self, value: int, /) -> None: ...


# Progress can be reported either by a plain callback or a Qt Signal.
ProgressReporter = Callable[[int], None] | SupportsEmit


@dataclass(slots=True, frozen=True)
class ReleaseData:
    """Represents the standardized information for a single release."""

    version_tag: str
    download_url: str
    asset_name: str
    checksum: str | None = None
    release_notes: str | None = "No release notes available."


class SecurityException(Exception):
    """Raised when a security check fails (e.g., checksum mismatch)."""


class RateLimitException(Exception):
    """Raised when the GitHub API rate limit is exceeded."""

    def __init__(self, message: str, reset_timestamp: int | None = None):
        super().__init__(message)
        self.reset_timestamp = reset_timestamp
        if reset_timestamp is not None and reset_timestamp > 0:
            self.wait_minutes = max(1, int((reset_timestamp - time.time() + 59) // 60))
        else:
            self.wait_minutes = None


class FileLockedException(PermissionError):
    """Raised when the target DLL is locked by another process (e.g. GTA V)."""


_cache_lock = threading.Lock()
_in_memory_cache: dict | None = None
CACHE_TTL_SECONDS = 300.0  # 5 minutes


def _read_cache() -> dict:
    global _in_memory_cache
    if _in_memory_cache is not None:
        return copy.deepcopy(_in_memory_cache)

    if not os.path.exists(YMU_CACHE_FILE_PATH):
        _in_memory_cache = {}
        return {}
    try:
        with open(YMU_CACHE_FILE_PATH, encoding="utf-8") as f:
            data = json.load(f)
            _in_memory_cache = data if isinstance(data, dict) else {}
            return copy.deepcopy(_in_memory_cache)
    except (json.JSONDecodeError, OSError, UnicodeDecodeError) as e:
        logger.warning(f"Failed to read API cache: {e}")
        _in_memory_cache = {}
        return {}


def _write_cache(cache_data: dict) -> None:
    global _in_memory_cache
    cache_dir = os.path.dirname(os.path.abspath(YMU_CACHE_FILE_PATH))
    tmp_path: str | None = None
    try:
        os.makedirs(cache_dir, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=cache_dir,
            prefix=f".{os.path.basename(YMU_CACHE_FILE_PATH)}.",
            suffix=".tmp",
            delete=False,
        ) as f:
            tmp_path = f.name
            json.dump(cache_data, f, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, YMU_CACHE_FILE_PATH)
        tmp_path = None
        _in_memory_cache = copy.deepcopy(cache_data)
    except (OSError, TypeError, ValueError) as e:
        logger.warning(f"Failed to write API cache: {e}")
    finally:
        if tmp_path is not None:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


def clear_memory_cache() -> None:
    """Clears the in-memory release API cache."""
    global _in_memory_cache
    with _cache_lock:
        _in_memory_cache = None


def get_cached_release(
    repo: str, max_age: float = CACHE_TTL_SECONDS
) -> tuple[ReleaseData | None, str | None, bool]:
    """
    Returns (ReleaseData or None, etag or None, is_fresh: bool).

    The cache file is user-writable, so an entry only counts when its URL points
    to a release of `repo` and its timestamp does not lie in the future.
    """
    with _cache_lock:
        cache = _read_cache()
        entry = cache.get(repo)
        if not isinstance(entry, dict):
            return (None, None, False)

        etag = entry.get("etag")
        timestamp = entry.get("timestamp", 0)
        if not isinstance(timestamp, (int, float)):
            timestamp = 0
        rel_dict = entry.get("release_data")
        if not isinstance(rel_dict, dict):
            return (None, etag, False)

        try:
            rel_data = ReleaseData(
                version_tag=rel_dict["version_tag"],
                download_url=rel_dict["download_url"],
                asset_name=rel_dict["asset_name"],
                checksum=rel_dict.get("checksum"),
                release_notes=rel_dict.get("release_notes"),
            )
        except (KeyError, TypeError):
            return (None, etag, False)

        if not _is_github_release_url(rel_data.download_url, repo):
            logger.warning("Ignoring cached release with foreign URL for '%s'.", repo)
            return (None, None, False)

        is_fresh = 0 <= (time.time() - timestamp) < max_age
        return (rel_data, etag, is_fresh)


def save_cached_release(
    repo: str, release_data: ReleaseData, etag: str | None = None
) -> None:
    with _cache_lock:
        cache = _read_cache()
        entry = cache.get(repo, {})
        if not isinstance(entry, dict):
            entry = {}

        if etag:
            entry["etag"] = etag
        entry["timestamp"] = time.time()
        entry["release_data"] = {
            "version_tag": release_data.version_tag,
            "download_url": release_data.download_url,
            "asset_name": release_data.asset_name,
            "checksum": release_data.checksum,
            "release_notes": release_data.release_notes,
        }
        cache[repo] = entry
        _write_cache(cache)


def touch_cached_release(repo: str) -> None:
    with _cache_lock:
        cache = _read_cache()
        entry = cache.get(repo)
        if isinstance(entry, dict):
            entry["timestamp"] = time.time()
            cache[repo] = entry
            _write_cache(cache)


def forget_cached_release(download_url: str) -> None:
    """Drop cached release data that a finished download has proven outdated."""
    with _cache_lock:
        cache = _read_cache()
        outdated = [
            repo
            for repo, entry in cache.items()
            if isinstance(entry, dict)
            and isinstance(entry.get("release_data"), dict)
            and entry["release_data"].get("download_url") == download_url
        ]
        for repo in outdated:
            del cache[repo]
        if outdated:
            _write_cache(cache)


_DLL_HASHES_KEY = "dll_hashes"


def get_remembered_dll_hash(dll_name: str) -> str | None:
    """Return the SHA-256 a menu DLL had when YMU last accepted it."""
    with _cache_lock:
        hashes = _read_cache().get(_DLL_HASHES_KEY)
    value = hashes.get(dll_name.lower()) if isinstance(hashes, dict) else None
    return value if isinstance(value, str) else None


def remember_dll_hash(dll_name: str, sha256: str) -> None:
    """Store the SHA-256 that a menu DLL must still have at injection time."""
    with _cache_lock:
        cache = _read_cache()
        hashes = cache.get(_DLL_HASHES_KEY)
        if not isinstance(hashes, dict):
            hashes = {}
        hashes[dll_name.lower()] = sha256.lower()
        cache[_DLL_HASHES_KEY] = hashes
        _write_cache(cache)


class ReleaseProvider(abc.ABC):
    """Abstract base class for services that provide release information."""

    @abc.abstractmethod
    def get_latest_release(self) -> ReleaseData | None:
        """
        Fetches the data of the latest release from the source.
        Returns a ReleaseData object or None if no release was found.
        """
        raise NotImplementedError


def extract_checksum_from_release(text: str | None) -> str | None:
    """Extracts a SHA256 checksum from release notes text.

    Requires explicit keywords (e.g. SHA-256, checksum, hash) or
    a standard sha256sum format line (<hash> [*]<filename>).
    Arbitrary standalone 64-hex strings (such as Git commit hashes)
    are intentionally ignored to prevent false checksum mismatch errors.
    """
    if not text:
        return None

    # 1. Look for explicit keyword indicators: sha-256, sha256, checksum, hash
    match = re.search(
        r"(?i)(?:sha[-_]?256|checksum|hash)[\s:=*`]+([a-f0-9]{64})(?![a-f0-9])",
        text,
    )
    if match:
        return match.group(1).lower()

    # 2. Look for standard sha256sum line: <hash>  <filename> or <hash> *<filename>
    sum_match = re.search(
        r"(?m)^[*`]*([a-f0-9]{64})[*`]*\s+[*`]*\S+\.(?:dll|exe|zip|bin)[*`]*(?:\s|$)",
        text,
        re.IGNORECASE,
    )
    if sum_match:
        return sum_match.group(1).lower()

    # 3. Look for reverse format: <filename>[:= ]+<hash>
    rev_match = re.search(
        r"(?i)\b\S+\.(?:dll|exe|zip|bin)[*`]*[\s:=*`]+([a-f0-9]{64})(?![a-f0-9])",
        text,
    )
    if rev_match:
        return rev_match.group(1).lower()

    return None


def _is_https_url(url: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    parsed = urlparse(url.strip())
    return parsed.scheme.lower() == "https" and bool(parsed.netloc)


def _is_github_release_url(url: str, repo: str | None = None) -> bool:
    """True for HTTPS URLs below a GitHub releases page, optionally of one `repo`."""
    if not _is_https_url(url):
        return False
    parsed = urlparse(url.strip())
    path = unquote(parsed.path).lower()
    if parsed.netloc.lower() != "github.com" or ".." in path.split("/"):
        return False
    if repo is not None:
        return path.startswith(f"/{repo.lower()}/releases/")
    return re.match(r"/[^/]+/[^/]+/releases/", path) is not None


def _get_header_ci(headers: Any, name: str) -> str | None:
    if headers is None:
        return None
    val = headers.get(name)
    if isinstance(val, str):
        return val
    lower_name = name.lower()
    try:
        for k, v in headers.items():
            if isinstance(k, str) and k.lower() == lower_name and isinstance(v, str):
                return v
    except (AttributeError, TypeError):
        pass
    return None


def _parse_rate_limit_reset(headers: Any) -> int | None:
    reset_raw = _get_header_ci(headers, "X-RateLimit-Reset")
    if reset_raw and reset_raw.strip().isdigit():
        return int(reset_raw.strip())
    retry_after = _get_header_ci(headers, "Retry-After")
    if retry_after:
        stripped = retry_after.strip()
        try:
            seconds = float(stripped)
            if seconds >= 0:
                return int(time.time() + seconds)
        except ValueError:
            pass
        try:
            dt = parsedate_to_datetime(stripped)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=UTC)
            return int(dt.timestamp())
        except (TypeError, ValueError):
            pass
    return None


def extract_checksum_from_asset(asset: dict) -> str | None:
    """Extracts a SHA-256 checksum from a GitHub release asset's native `digest` field."""
    raw_digest = asset.get("digest")
    if not isinstance(raw_digest, str):
        return None
    match = re.fullmatch(r"sha256:([a-fA-F0-9]{64})", raw_digest.strip())
    return match.group(1).lower() if match else None


class GitHubAPIProvider(ReleaseProvider):
    """Implementation of the ReleaseProvider that uses the GitHub API with persistent ETag caching."""

    def __init__(
        self,
        repository: str,
        asset_extension: str = ".dll",
        *,
        asset_name: str | None = None,
    ):
        """
        Initializes the provider for a specific GitHub repository.
        :param repository: The repository name in the format "User/Repo".
        :param asset_extension: The file extension of the main asset (or "" for any).
        :param asset_name: The exact asset file name to accept, ignoring case.
        """
        self.repository = repository
        self.api_url = f"https://api.github.com/repos/{repository}/releases/latest"
        self.asset_extension = asset_extension
        self.asset_name = asset_name
        self.headers = {
            "Accept": "application/vnd.github.v3+json",
            "User-Agent": USER_AGENT,
        }

    def _accepts_asset(self, name: object) -> bool:
        if not isinstance(name, str):
            return False
        if self.asset_name is not None:
            return name.lower() == self.asset_name.lower()
        return name.lower().endswith(self.asset_extension.lower())

    def get_latest_release(
        self,
        force_refresh: bool = False,
        *,
        cancel_event: threading.Event | None = None,
    ) -> ReleaseData | None:
        """Fetches the latest release from the GitHub API and parses the data.
        Uses persistent disk caching and ETag conditional requests to avoid rate limits.
        If GitHub is unreachable or rate-limited, an expired cache entry is returned
        instead of an error unless `force_refresh` is set.

        :param force_refresh: If True, bypasses disk caching and ETag validation.
        :param cancel_event: Optional cooperative cancellation token.
        :return: A ReleaseData object or None if no release exists.
        :raises RateLimitException: If GitHub API returns HTTP 403/429 rate limit exceeded.
        :raises SecurityException: If GitHub API returns a download URL outside GitHub releases.
        :raises requests.RequestException: If network communication or HTTP status fails.
        :raises ValueError: If response JSON payload cannot be decoded or is invalid.
        """
        cached_data, cached_etag, is_fresh = get_cached_release(self.repository)
        if (
            cached_data is not None
            and self.asset_extension
            and not self._accepts_asset(cached_data.asset_name)
        ):
            cached_data = None

        if is_fresh and not force_refresh and cached_data is not None:
            logger.debug(f"Using fresh disk-cached release for {self.repository}.")
            return cached_data

        try:
            return self._fetch_latest_release(
                None if force_refresh else cached_data, cached_etag, cancel_event
            )
        except (RateLimitException, requests.exceptions.RequestException) as e:
            if force_refresh or cached_data is None:
                raise
            logger.warning(
                f"Release check for {self.repository} failed ({e}). Using cached data."
            )
            return cached_data

    def _fetch_latest_release(
        self,
        cached_data: ReleaseData | None,
        cached_etag: str | None,
        cancel_event: threading.Event | None,
    ) -> ReleaseData | None:
        """Queries the GitHub API, revalidating `cached_data` by its ETag if given."""
        req_headers = self.headers.copy()
        if cached_etag and cached_data is not None:
            req_headers["If-None-Match"] = cached_etag

        try:
            response = http_get(
                self.api_url,
                headers=req_headers,
                timeout=10,
                cancel_event=cancel_event,
            )
        except RuntimeError:
            if cancel_event is not None and cancel_event.is_set():
                logger.info(
                    f"Release check for {self.repository} cancelled cooperatively."
                )
                return None
            raise
        except requests.exceptions.RequestException as e:
            logger.error(f"A network error occurred: {e}")
            raise

        try:
            # 304 Not Modified: Cache is still valid! Doesn't count toward rate limits.
            if response.status_code == 304 and cached_data is not None:
                logger.info(
                    f"Release data for {self.repository} not modified (304). Cache touched."
                )
                touch_cached_release(self.repository)
                return cached_data

            # 429 Too Many Requests / 403 Forbidden rate limit check
            is_rate_limit = False
            if response.status_code == 429:
                is_rate_limit = True
            elif response.status_code == 403:
                remaining = _get_header_ci(response.headers, "X-RateLimit-Remaining")
                retry_after = _get_header_ci(response.headers, "Retry-After")
                body_text = response.text if isinstance(response.text, str) else ""
                if (
                    remaining == "0"
                    or retry_after is not None
                    or "rate limit" in body_text.lower()
                ):
                    is_rate_limit = True

            if is_rate_limit:
                reset_time = _parse_rate_limit_reset(response.headers)
                rate_exc = RateLimitException(
                    "GitHub API rate limit exceeded.",
                    reset_timestamp=reset_time,
                )
                if rate_exc.wait_minutes is not None:
                    raise RateLimitException(
                        f"GitHub API rate limit exceeded. Resets in {rate_exc.wait_minutes} min.",
                        reset_timestamp=reset_time,
                    )
                raise rate_exc

            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                raise ValueError("GitHub API returned non-object JSON payload.")

            version_tag = data.get("tag_name")
            release_notes = data.get("body", "No release notes available.")
            assets = data.get("assets", [])

            download_url = None
            asset_name = None
            asset_digest = None

            if self.asset_extension:
                for asset in assets:
                    if not isinstance(asset, dict):
                        continue
                    if self._accepts_asset(asset.get("name")):
                        download_url = asset.get("browser_download_url")
                        asset_name = asset.get("name")
                        asset_digest = extract_checksum_from_asset(asset)
                        break
            else:
                download_url = data.get("html_url", "")
                asset_name = version_tag or "release"

            if version_tag is None or (
                self.asset_extension and (download_url is None or asset_name is None)
            ):
                logger.error(
                    "Essential release information could not be found (URL, asset name, etc.)."
                )
                return None

            if (self.asset_extension or download_url) and not _is_github_release_url(
                str(download_url or "")
            ):
                raise SecurityException(
                    f"Rejected release URL outside GitHub: {download_url!r}"
                )

            notes_checksum = extract_checksum_from_release(release_notes)
            if asset_digest and notes_checksum and asset_digest != notes_checksum:
                logger.warning(
                    "GitHub asset digest differs from release notes checksum for '%s'; preferring asset digest.",
                    version_tag,
                )
            checksum = asset_digest or notes_checksum

            if checksum is None and self.asset_extension:
                logger.warning(
                    f"No SHA256 checksum found in the release notes or asset digest for "
                    f"'{version_tag}' ({self.api_url}). Integrity cannot be "
                    f"verified and up-to-date state cannot be confirmed."
                )

            release_obj = ReleaseData(
                version_tag=version_tag,
                download_url=download_url or "",
                checksum=checksum,
                release_notes=release_notes,
                asset_name=asset_name or "",
            )

            etag = _get_header_ci(response.headers, "ETag")
            save_cached_release(self.repository, release_obj, etag)
            return release_obj
        except (RateLimitException, SecurityException):
            raise
        except requests.exceptions.RequestException as e:
            logger.error(f"An HTTP error occurred while fetching release data: {e}")
            raise
        except (ValueError, TypeError) as e:
            logger.error(f"Failed to parse GitHub release payload: {e}")
            raise
        finally:
            response.close()


def get_local_sha256(dll_path: str) -> str | None:
    """
    Calculates the SHA256 checksum of the locally available DLL.
    :param dll_path: The path to the local DLL file.
    """
    if os.path.isfile(dll_path):
        try:
            with open(dll_path, "rb") as f:
                checksum = hashlib.file_digest(f, "sha256").hexdigest()
            logger.debug(f"Calculated local checksum for {dll_path}: {checksum}")
            return checksum
        except OSError as e:
            logger.warning(f"Could not read local DLL at {dll_path}: {e}")
            return None
    else:
        logger.warning(
            f"Local file not found at {dll_path}, cannot calculate checksum."
        )
        return None


_BROKEN_STREAM_ERRORS = (
    requests.exceptions.ConnectionError,
    requests.exceptions.Timeout,
    requests.exceptions.ChunkedEncodingError,
)
_DOWNLOAD_DEADLINE_SECONDS = 120
_MAX_FAILED_RESUMES = 5
_RESUME_WAIT_SECONDS = 2.0


def _open_download(
    url: str,
    cancel_event: threading.Event | None,
    range_header: dict[str, str] | None = None,
) -> requests.Response:
    return http_get(
        url,
        stream=True,
        timeout=30,
        headers={"User-Agent": USER_AGENT, **(range_header or {})},
        cancel_event=cancel_event,
    )


def _resume_download(
    url: str,
    offset: int,
    total_size: int,
    etag: str,
    cancel_event: threading.Event | None,
) -> requests.Response:
    """Request the rest of a file and confirm that it is still the same file.

    GitHub's storage ignores If-Range, so ETag and range are compared here.
    """
    response = _open_download(url, cancel_event, {"Range": f"bytes={offset}-"})
    try:
        response.raise_for_status()
        expected_range = f"bytes {offset}-{total_size - 1}/{total_size}"
        if (
            response.status_code != 206
            or _get_header_ci(response.headers, "Content-Range") != expected_range
            or _get_header_ci(response.headers, "ETag") != etag
        ):
            raise requests.exceptions.RequestException(
                "Server cannot resume the interrupted download"
            )
    except BaseException:
        response.close()
        raise
    return response


def _iter_resumable(
    response: requests.Response,
    url: str,
    resume_size: int,
    deadline: float,
    cancel_event: threading.Event | None,
) -> Generator[bytes, None, None]:
    """Yield the response body and reconnect where a stalled connection broke off.

    `http_get` keeps read timeouts short because a blocked read cannot be
    interrupted when YMU closes. Resuming keeps such a timeout from failing the
    download. A `resume_size` of 0 marks a body that cannot be resumed.
    """
    etag = _get_header_ci(response.headers, "ETag") or ""
    can_resume = resume_size > 0 and etag != "" and not etag.startswith("W/")
    current: requests.Response | None = response
    received = 0
    failures = 0
    try:
        while True:
            try:
                if current is None:
                    current = _resume_download(
                        url, received, resume_size, etag, cancel_event
                    )
                for chunk in current.iter_content(chunk_size=8192):
                    received += len(chunk)
                    failures = 0
                    yield chunk
                return
            except _BROKEN_STREAM_ERRORS as e:
                if current is not None:
                    current.close()
                    current = None
                failures += 1
                if (
                    not can_resume
                    or failures > _MAX_FAILED_RESUMES
                    or time.monotonic() >= deadline
                ):
                    raise
                logger.warning(
                    f"Download interrupted at {received} of {resume_size} bytes, resuming: {e}"
                )
            if failures > 1:
                (cancel_event or threading.Event()).wait(_RESUME_WAIT_SECONDS)
    finally:
        if current is not None:
            current.close()


def download_and_verify_release(
    release_data: ReleaseData,
    progress_signal: ProgressReporter | None = None,
    *,
    cancel_event: threading.Event | None = None,
) -> tuple[bool, bool]:
    """Downloads a release file to a temporary file, verifies its integrity,
    and moves it atomically to the final destination.

    :param cancel_event: Optional cooperative cancellation token.
    :return: A tuple of (success, is_verified).
             - (True, True): downloaded and SHA256 verified
             - (True, False): downloaded successfully, but unverified (no remote checksum)
             - (False, False): download or verification failed
    :raises FileLockedException: If the destination file is locked by a running process.
    """
    raw_name = release_data.asset_name
    if (
        not raw_name
        or "/" in raw_name
        or "\\" in raw_name
        or not re.match(r"^[A-Za-z0-9._-]+$", raw_name)
        or raw_name in (".", "..")
    ):
        logger.error(
            f"Unsafe or invalid asset name rejected: {release_data.asset_name!r}"
        )
        return (False, False)

    if not _is_https_url(release_data.download_url):
        logger.error(
            f"Unsafe or non-HTTPS download URL rejected: {release_data.download_url!r}"
        )
        return (False, False)

    safe_name = raw_name
    download_path = os.path.join(YMU_DLL_DIR, safe_name)
    download_dir = os.path.dirname(os.path.abspath(download_path))
    tmp_path: str | None = None

    try:
        response = _open_download(release_data.download_url, cancel_event)
        stream_hasher = hashlib.sha256()
        try:
            response.raise_for_status()

            cl_header = _get_header_ci(response.headers, "Content-Length")
            try:
                total_size = int(cl_header) if cl_header is not None else 0
            except (ValueError, TypeError):
                total_size = 0

            raw_encoding = _get_header_ci(response.headers, "Content-Encoding")
            content_encoding = raw_encoding.strip().lower() if raw_encoding else ""
            is_compressed = bool(content_encoding and content_encoding != "identity")

            downloaded_size = 0
            last_percentage = -1
            deadline = time.monotonic() + _DOWNLOAD_DEADLINE_SECONDS

            os.makedirs(download_dir, exist_ok=True)

            with (
                contextlib.closing(
                    _iter_resumable(
                        response,
                        release_data.download_url,
                        0 if is_compressed else total_size,
                        deadline,
                        cancel_event,
                    )
                ) as chunks,
                tempfile.NamedTemporaryFile(
                    mode="wb",
                    dir=download_dir,
                    prefix=f".{safe_name}.",
                    suffix=".tmp",
                    delete=False,
                ) as f,
            ):
                tmp_path = f.name
                for chunk in chunks:
                    if cancel_event and cancel_event.is_set():
                        logger.info(
                            f"Download of '{safe_name}' cancelled cooperatively."
                        )
                        return (False, False)
                    if time.monotonic() > deadline:
                        raise requests.exceptions.ReadTimeout(
                            f"Download exceeded {_DOWNLOAD_DEADLINE_SECONDS}s deadline"
                        )
                    if not chunk:
                        continue
                    f.write(chunk)
                    stream_hasher.update(chunk)
                    downloaded_size += len(chunk)
                    if total_size > 0 and progress_signal is not None:
                        percentage = min(
                            100, max(0, int((downloaded_size / total_size) * 100))
                        )
                        if percentage != last_percentage:
                            last_percentage = percentage
                            if isinstance(progress_signal, SupportsEmit):
                                try:
                                    progress_signal.emit(percentage)
                                except RuntimeError:
                                    pass
                            else:
                                progress_signal(percentage)

            if total_size > 0 and not is_compressed and downloaded_size != total_size:
                logger.error(
                    f"Download incomplete for '{safe_name}': received {downloaded_size} of {total_size} bytes."
                )
                return (False, False)

            if downloaded_size == 0 or (
                total_size <= 0
                and not release_data.checksum
                and downloaded_size < 512 * 1024
            ):
                logger.error(
                    f"Downloaded payload for '{safe_name}' is unexpectedly small ({downloaded_size} bytes) without Content-Length or checksum."
                )
                return (False, False)
        finally:
            response.close()

        logger.info(f"Download of '{safe_name}' complete.")

        is_verified = False
        if release_data.checksum:
            logger.info("Verifying file integrity...")
            calculated_checksum = stream_hasher.hexdigest()

            logger.debug(f"  Expected checksum: {release_data.checksum}")
            logger.debug(f"  Calculated checksum: {calculated_checksum}")

            if calculated_checksum.lower() == release_data.checksum.lower():
                logger.info("Integrity check successful!")
                is_verified = True
            else:
                raise SecurityException(
                    "Checksums do not match! The file might be corrupted or tampered with."
                )
        else:
            logger.warning("No remote checksum provided. Skipping integrity check.")

        assert tmp_path is not None
        try:
            os.replace(tmp_path, download_path)
            tmp_path = None
        except PermissionError as e:
            winerror = getattr(e, "winerror", None)
            if winerror in (5, 32):
                logger.error(
                    f"Target file '{download_path}' is locked by another process (winerror={winerror}): {e}"
                )
                raise FileLockedException(
                    f"Target file '{download_path}' is locked by another process (GTA V)."
                ) from e
            logger.error(
                f"Permission denied replacing '{download_path}' (winerror={winerror}): {e}"
            )
            raise
        remember_dll_hash(safe_name, stream_hasher.hexdigest())
        return (True, is_verified)

    except RuntimeError:
        if cancel_event is not None and cancel_event.is_set():
            logger.info(
                f"Download of '{safe_name}' cancelled cooperatively before request."
            )
            return (False, False)
        raise
    except requests.exceptions.RequestException as e:
        if cancel_event is not None and cancel_event.is_set():
            logger.info(f"Download of '{safe_name}' cancelled cooperatively.")
            return (False, False)
        logger.error(f"Error downloading the file: {e}")
        return (False, False)
    except FileLockedException:
        raise
    except OSError as e:
        logger.error(f"Error writing the file: {e}")
        return (False, False)
    except SecurityException as e:
        logger.critical(f"SECURITY WARNING: {e}")
        forget_cached_release(release_data.download_url)
        return (False, False)
    finally:
        if tmp_path is not None:
            try:
                os.remove(tmp_path)
            except OSError:
                pass


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.DEBUG,
        format="%(asctime)s [%(levelname)-8s] [%(name)-28s] %(message)s",
    )

    print("Searching for the latest YimMenu release...")
    provider = GitHubAPIProvider(repository="Mr-X-GTA/YimMenu")
    latest_release = provider.get_latest_release()

    if latest_release:
        print("-" * 30)
        print(f"Latest release found: {latest_release.version_tag}")
        print(f"Asset: {latest_release.asset_name}")
        print(f"Checksum: {latest_release.checksum}")
        print("-" * 30)

        success, verified = download_and_verify_release(latest_release)
        if success:
            dll_path = os.path.join(YMU_DLL_DIR, latest_release.asset_name)
            ver_text = "and verified" if verified else "(unverified)"
            print(f"\n'{dll_path}' was successfully downloaded {ver_text}.")
        else:
            print("\nDownload or verification FAILED. Check logs above.")
    else:
        print("Could not find a valid release.")
