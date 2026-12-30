"""Tests for release_service and update_checker: version parsing, checksum extraction, and download verification."""

import hashlib
import http.server
import json
import threading
import time
from unittest.mock import MagicMock, mock_open, patch

import pytest
import requests

from core import release_service, update_checker
from core.release_service import (
    GitHubAPIProvider,
    ReleaseData,
    download_and_verify_release,
    extract_checksum_from_release,
)


def test_version_parsing_various_formats() -> None:
    """parse_version_tuple handles >3 segments, prefixes, build metadata, and pre-release ordering."""
    assert update_checker.parse_version_tuple("v1.2.0") == (
        (1, 2, 0),
        1,
        (),
    )
    assert update_checker.parse_version_tuple("release-1.2.0") == (
        (1, 2, 0),
        1,
        (),
    )
    assert update_checker.parse_version_tuple("YMU-v1.3.5") == (
        (1, 3, 5),
        1,
        (),
    )
    assert update_checker.parse_version_tuple("2.0") == (
        (2, 0, 0),
        1,
        (),
    )
    assert update_checker.parse_version_tuple("1.2.3.4") == (
        (1, 2, 3, 4),
        1,
        (),
    )
    assert update_checker.parse_version_tuple("1.2.3.0") == (
        (1, 2, 3),
        1,
        (),
    )
    assert update_checker.parse_version_tuple("nightly") == (
        (0, 0, 0),
        1,
        (),
    )
    assert update_checker.parse_version_tuple(
        "1.2.3.4"
    ) > update_checker.parse_version_tuple("1.2.3")
    assert update_checker.parse_version_tuple(
        "1.2.0-alpha.1"
    ) < update_checker.parse_version_tuple("1.2.0-beta")
    assert update_checker.parse_version_tuple(
        "1.2.0-beta"
    ) < update_checker.parse_version_tuple("1.2.0-rc.1")
    assert update_checker.parse_version_tuple(
        "1.2.0-rc.2"
    ) < update_checker.parse_version_tuple("1.2.0-rc.10")
    assert update_checker.parse_version_tuple(
        "1.2.0-rc.10"
    ) < update_checker.parse_version_tuple("1.2.0")
    assert update_checker.parse_version_tuple(
        "1.2.0+build.99"
    ) == update_checker.parse_version_tuple("1.2.0")


def test_check_for_updates_prerelease_and_four_segment_versions() -> None:
    """check_for_updates compares >3 segments and pre-release tags accurately."""
    with patch.object(update_checker, "LOCAL_VERSION", "v1.2.1"):
        update_checker._update_cache.clear()
        mock_rel_4 = MagicMock(version_tag="v1.2.1.1")
        with patch(
            "core.release_service.GitHubAPIProvider.get_latest_release",
            return_value=mock_rel_4,
        ):
            status, _ = update_checker.check_for_updates()
            assert status == update_checker.STATUS_UPDATE_AVAILABLE

        update_checker._update_cache.clear()
        mock_rel_pre = MagicMock(version_tag="v1.2.1-rc.1")
        with patch(
            "core.release_service.GitHubAPIProvider.get_latest_release",
            return_value=mock_rel_pre,
        ):
            status, _ = update_checker.check_for_updates()
            assert status == update_checker.STATUS_AHEAD


def test_check_for_updates_unparseable_tag_returns_error() -> None:
    """An unparseable tag like 'nightly' must return STATUS_ERROR, never STATUS_AHEAD."""
    update_checker._update_cache.clear()
    mock_release = MagicMock()
    mock_release.version_tag = "nightly"

    with patch(
        "core.release_service.GitHubAPIProvider.get_latest_release",
        return_value=mock_release,
    ):
        status, data = update_checker.check_for_updates()
        assert status == update_checker.STATUS_ERROR
        assert "Unrecognized version format" in str(data)


def test_check_for_updates_negative_caching() -> None:
    """Errors and rate limits must be cached with an expiry time to prevent API hammering."""
    update_checker._update_cache.clear()

    with patch(
        "core.release_service.GitHubAPIProvider.get_latest_release",
        side_effect=Exception("API Error"),
    ):
        status1, _ = update_checker.check_for_updates()
        assert status1 == update_checker.STATUS_ERROR
        assert update_checker.REPO in update_checker._update_cache

    with patch("core.release_service.GitHubAPIProvider.get_latest_release") as mock_get:
        status2, _ = update_checker.check_for_updates()
        assert status2 == update_checker.STATUS_ERROR
        mock_get.assert_not_called()


@pytest.mark.parametrize(
    ("rate_limited", "answer_from_yesterday"),
    [(False, False), (False, True), (True, True)],
)
def test_update_check_asks_again_once_github_answers(
    tmp_path_factory: pytest.TempPathFactory,
    monkeypatch: pytest.MonkeyPatch,
    rate_limited: bool,
    answer_from_yesterday: bool,
) -> None:
    """Neither the network error nor an old answer from cache.json may be kept."""
    cache_file = tmp_path_factory.mktemp("cache") / "cache.json"
    monkeypatch.setattr(release_service, "YMU_CACHE_FILE_PATH", str(cache_file))
    if answer_from_yesterday:
        release_url = f"https://github.com/{update_checker.REPO}/releases/tag/x"
        with patch("core.release_service.time.time", return_value=time.time() - 86400):
            release_service.save_cached_release(
                update_checker.REPO,
                ReleaseData(update_checker.LOCAL_VERSION, release_url, "x"),
            )
    online = MagicMock(status_code=200, headers={})
    online.json.return_value = {
        "tag_name": "v99.0.0",
        "html_url": f"https://github.com/{update_checker.REPO}/releases/tag/v99.0.0",
    }

    no_answer = (
        MagicMock(status_code=429, headers={})
        if rate_limited
        else requests.ConnectionError("offline")
    )

    with patch(
        "core.release_service.http_get", side_effect=[no_answer, online]
    ) as mock_get:
        first_status, _ = update_checker.check_for_updates()
        assert update_checker.check_for_updates() == (
            update_checker.STATUS_UPDATE_AVAILABLE,
            "v99.0.0",
        )
        # The new answer is fresh, so a third click does not ask GitHub again.
        assert update_checker.check_for_updates()[1] == "v99.0.0"
        assert mock_get.call_count == 2

    assert first_status == (
        update_checker.STATUS_UP_TO_DATE
        if answer_from_yesterday
        else update_checker.STATUS_ERROR
    )


def test_extract_checksum_ignores_bare_hex_git_shas() -> None:
    """Checksum extraction requires explicit keywords or format; bare 64-hex commit hashes are ignored."""
    bare_hash = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    notes_with_commit_sha = f"Update submodule repo to commit {bare_hash} for testing."
    assert extract_checksum_from_release(notes_with_commit_sha) is None

    notes_with_explicit_sha = f"SHA-256: {bare_hash}"
    assert extract_checksum_from_release(notes_with_explicit_sha) == bare_hash.lower()

    notes_with_sum_format = f"{bare_hash} *YimMenu.dll"
    assert extract_checksum_from_release(notes_with_sum_format) == bare_hash.lower()

    notes_with_colon_format = f"YimMenu.dll: {bare_hash}"
    assert extract_checksum_from_release(notes_with_colon_format) == bare_hash.lower()


@pytest.mark.parametrize(
    "text",
    [
        "**SHA-256:** `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`",
        "**SHA256**: `E3B0C44298FC1C149AFBF4C8996FB92427AE41E4649B934CA495991B7852B855`",
        "Checksum: **e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855**",
        "`e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`  `YimMenu.dll`",
        "`YimMenu.dll`: `e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855`",
    ],
)
def test_extract_checksum_markdown_formatting(text: str) -> None:
    """CORR-01: extract_checksum_from_release handles GitHub Markdown bold and backticks."""
    expected = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
    assert extract_checksum_from_release(text) == expected


def test_download_and_verify_permission_error_classification() -> None:
    """Only winerror 5 and 32 are classified as FileLockedException; others are regular errors."""
    rel_data = ReleaseData(
        version_tag="v1.0",
        download_url="https://fake.url/dll",
        asset_name="test.dll",
    )

    err_locked = PermissionError("Sharing violation")
    err_locked.winerror = 32

    err_generic = PermissionError("Read-only volume")
    err_generic.winerror = 13

    with (
        patch("requests.Session.get") as mock_req,
        patch("builtins.open", mock_open()),
        patch("os.path.exists", return_value=False),
    ):
        mock_req.return_value.status_code = 200
        mock_req.return_value.iter_content.return_value = [b"data"]
        mock_req.return_value.headers = {"content-length": "4"}

        with (
            patch("os.replace", side_effect=err_locked),
            pytest.raises(release_service.FileLockedException),
        ):
            download_and_verify_release(rel_data)

        with patch("os.replace", side_effect=err_generic):
            success, verified = download_and_verify_release(rel_data)
            assert success is False
            assert verified is False


@patch("requests.Session.get")
def test_download_rejects_unsafe_asset_name(mock_get: MagicMock) -> None:
    """Unsafe asset names with directory traversal or invalid characters are rejected before network requests."""
    for bad_name in ("../../../etc/evil.dll", "evil;calc.exe.dll"):
        unsafe_data = ReleaseData(
            version_tag="v1.0.0",
            download_url="https://example.com/evil.dll",
            asset_name=bad_name,
        )
        success, verified = download_and_verify_release(unsafe_data)
        assert success is False
        assert verified is False
        mock_get.assert_not_called()


@patch("requests.Session.get")
def test_download_rejects_truncated_payload(mock_get: MagicMock) -> None:
    """Download aborted midway (downloaded bytes < total size) fails with (False, False)."""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {"Content-Length": "1000"}
    mock_response.iter_content.return_value = [b"a" * 500]
    mock_get.return_value = mock_response

    release_data = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/valid.dll",
        asset_name="valid.dll",
    )

    success, verified = download_and_verify_release(release_data)
    assert success is False
    assert verified is False


@patch("requests.Session.get")
def test_download_rejects_unverified_missing_content_length_stub(
    mock_get: MagicMock,
) -> None:
    """CORR-03: Missing Content-Length and missing checksum must reject tiny/empty truncated stubs."""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {}
    mock_response.iter_content.return_value = [b"tiny stub"]
    mock_get.return_value = mock_response

    release_data = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/YimMenu.dll",
        asset_name="YimMenu.dll",
        checksum=None,
    )
    success, verified = download_and_verify_release(release_data)
    assert success is False
    assert verified is False


@patch("requests.Session.get")
def test_github_api_provider_case_insensitive_asset_extension(
    mock_get: MagicMock,
) -> None:
    """Asset extension matching is case-insensitive (.DLL matches .dll)."""
    mock_response = MagicMock()
    mock_response.status_code = 200
    mock_response.headers = {}
    mock_response.json.return_value = {
        "tag_name": "v1.2.0",
        "body": "Release notes",
        "assets": [
            {
                "name": "YimMenu.DLL",
                "browser_download_url": "https://github.com/YimMenu/YimMenu/releases/download/v1.2.0/YimMenu.DLL",
            }
        ],
    }
    mock_get.return_value = mock_response

    provider = GitHubAPIProvider("YimMenu/YimMenu", asset_extension=".dll")
    release = provider.get_latest_release(force_refresh=True)
    assert release is not None
    assert release.asset_name == "YimMenu.DLL"


def test_github_provider_returns_stale_cache_only_for_regular_checks(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Regular checks fall back to cached data on rate limits and network errors; forced ones raise."""
    stale = ReleaseData(
        version_tag="v1.0.0",
        download_url="https://example.com/old.dll",
        asset_name="old.dll",
        checksum="abc",
    )
    provider = GitHubAPIProvider("YimMenu/YimMenu", asset_extension=".dll")

    rate_resp = MagicMock()
    rate_resp.status_code = 403
    rate_resp.headers = {
        "X-RateLimit-Remaining": "0",
        "X-RateLimit-Reset": "9999999999",
    }

    with (
        patch(
            "core.release_service.get_cached_release", return_value=(stale, None, False)
        ),
        patch("requests.Session.get", return_value=rate_resp),
        pytest.raises(release_service.RateLimitException),
    ):
        provider.get_latest_release(force_refresh=True)

    with (
        patch(
            "core.release_service.get_cached_release", return_value=(stale, None, False)
        ),
        patch("requests.Session.get", side_effect=requests.ConnectionError("offline")),
        pytest.raises(requests.ConnectionError),
    ):
        provider.get_latest_release(force_refresh=True)

    for failure in (
        {"return_value": rate_resp},
        {"side_effect": requests.ConnectionError("offline")},
    ):
        with (
            patch(
                "core.release_service.get_cached_release",
                return_value=(stale, None, False),
            ),
            patch("requests.Session.get", **failure),
        ):
            assert provider.get_latest_release() is stale
        with (
            patch(
                "core.release_service.get_cached_release",
                return_value=(None, None, False),
            ),
            patch("requests.Session.get", **failure),
            pytest.raises(
                (requests.ConnectionError, release_service.RateLimitException)
            ),
        ):
            provider.get_latest_release()

    ymu_resp = MagicMock()
    ymu_resp.status_code = 200
    ymu_resp.headers = {}
    ymu_resp.json.return_value = {"tag_name": "v1.2.1", "body": "", "assets": []}
    caplog.clear()
    with (
        patch(
            "core.release_service.get_cached_release", return_value=(None, None, False)
        ),
        patch("requests.Session.get", return_value=ymu_resp),
    ):
        ymu_provider = GitHubAPIProvider("NiiV3AU/YMU", asset_extension=None)
        assert ymu_provider.get_latest_release(force_refresh=True) is not None
    assert "without SHA-256 checksum" not in caplog.text


def test_github_provider_handles_429_retry_after_and_propagates_http_json_errors() -> (
    None
):
    """HTTP 429 raises RateLimitException using Retry-After, while HTTP/JSON errors propagate."""
    provider = GitHubAPIProvider("YimMenu/YimMenu", asset_extension=".dll")

    resp_429 = MagicMock()
    resp_429.status_code = 429
    resp_429.headers = {"Retry-After": "120"}
    resp_429.text = "secondary rate limit"

    with (
        patch("requests.Session.get", return_value=resp_429),
        pytest.raises(release_service.RateLimitException) as exc_info,
    ):
        provider.get_latest_release(force_refresh=True)
    assert exc_info.value.wait_minutes is not None
    assert exc_info.value.wait_minutes >= 1

    resp_500 = MagicMock()
    resp_500.status_code = 500
    resp_500.headers = {}
    resp_500.raise_for_status.side_effect = requests.HTTPError("500 Server Error")
    with (
        patch("requests.Session.get", return_value=resp_500),
        pytest.raises(requests.HTTPError),
    ):
        provider.get_latest_release(force_refresh=True)

    resp_bad_json = MagicMock()
    resp_bad_json.status_code = 200
    resp_bad_json.headers = {}
    resp_bad_json.json.side_effect = ValueError("invalid json")
    with (
        patch("requests.Session.get", return_value=resp_bad_json),
        pytest.raises(ValueError, match="invalid json"),
    ):
        provider.get_latest_release(force_refresh=True)


def test_github_provider_reads_native_asset_digest_and_rejects_non_https() -> None:
    """Native GitHub asset digest ('sha256:...') is parsed and non-HTTPS download URLs are rejected."""
    digest_hex = "a" * 64
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.headers = {}
    resp_ok.json.return_value = {
        "tag_name": "v1.3.0",
        "body": "No checksum in notes.",
        "assets": [
            {
                "name": "YimMenu.dll",
                "browser_download_url": "https://github.com/YimMenu/YimMenu/releases/download/v1.3.0/YimMenu.dll",
                "digest": f"sha256:{digest_hex}",
            }
        ],
    }

    provider = GitHubAPIProvider("YimMenu/YimMenu", asset_extension=".dll")
    with patch("requests.Session.get", return_value=resp_ok):
        rel = provider.get_latest_release(force_refresh=True)
    assert rel is not None
    assert rel.checksum == digest_hex

    resp_http = MagicMock()
    resp_http.status_code = 200
    resp_http.headers = {}
    resp_http.json.return_value = {
        "tag_name": "v1.3.0",
        "body": "",
        "assets": [
            {
                "name": "YimMenu.dll",
                "browser_download_url": "http://insecure.example.com/YimMenu.dll",
            }
        ],
    }
    with (
        patch("requests.Session.get", return_value=resp_http),
        pytest.raises(release_service.SecurityException),
    ):
        provider.get_latest_release(force_refresh=True)


def _release_response(url: str, *names: str) -> MagicMock:
    response = MagicMock()
    response.status_code = 200
    response.headers = {}
    response.json.return_value = {
        "tag_name": "nightly",
        "body": "",
        "assets": [{"name": n, "browser_download_url": f"{url}{n}"} for n in names],
    }
    return response


def test_github_provider_accepts_only_the_named_asset() -> None:
    """A different DLL in the same release must never be offered as the menu."""
    base = "https://github.com/YimMenu/YimMenu/releases/download/nightly/"
    provider = GitHubAPIProvider("YimMenu/YimMenu", asset_name="YimMenu.dll")

    response = _release_response(base, "helper.dll", "yimmenu.DLL")
    with patch("requests.Session.get", return_value=response):
        release = provider.get_latest_release(force_refresh=True)
    assert release is not None
    assert release.asset_name == "yimmenu.DLL"

    response = _release_response(base, "helper.dll")
    with patch("requests.Session.get", return_value=response):
        assert provider.get_latest_release(force_refresh=True) is None


@pytest.mark.parametrize(
    "base",
    [
        "https://example.com/YimMenu/YimMenu/releases/download/nightly/",
        "https://github.com.example.com/a/b/releases/download/nightly/",
        "https://github.com@example.com/a/b/releases/download/nightly/",
        "https://github.com/a/b/raw/main/",
        "https://github.com/a/b/releases/%2e%2e/raw/main/",
    ],
)
def test_github_provider_rejects_urls_outside_github_releases(base: str) -> None:
    provider = GitHubAPIProvider("YimMenu/YimMenu")
    response = _release_response(base, "YimMenu.dll")
    with (
        patch("requests.Session.get", return_value=response),
        pytest.raises(release_service.SecurityException),
    ):
        provider.get_latest_release(force_refresh=True)


def test_cached_release_ignores_foreign_urls_and_future_timestamps(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A manipulated cache.json can neither redirect a download nor stay fresh forever."""
    cache_file = tmp_path / "cache.json"
    monkeypatch.setattr(release_service, "YMU_CACHE_FILE_PATH", str(cache_file))
    repo = "YimMenu/YimMenu"
    good = f"https://github.com/{repo.lower()}/releases/download/nightly/YimMenu.dll"

    def load(url: str, offset: float) -> tuple[ReleaseData | None, str | None, bool]:
        entry = {
            "etag": "abc",
            "timestamp": time.time() + offset,
            "release_data": {
                "version_tag": "nightly",
                "download_url": url,
                "asset_name": "YimMenu.dll",
            },
        }
        cache_file.write_text(json.dumps({repo: entry}), encoding="utf-8")
        release_service.clear_memory_cache()
        return release_service.get_cached_release(repo)

    release, etag, is_fresh = load(good, -10)
    assert release is not None
    assert (etag, is_fresh) == ("abc", True)
    assert load(good, 10_000)[2] is False
    assert load("https://github.com/evil/repo/releases/download/x/YimMenu.dll", 0) == (
        None,
        None,
        False,
    )


def test_download_rejects_non_https_and_exact_truncation_and_hashes_on_the_fly(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """download_and_verify_release enforces HTTPS, exact Content-Length, single-pass hashing, and RuntimeError-safe emit."""
    import hashlib

    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))

    # 1. Non-HTTPS URL rejected before network
    with patch("requests.Session.get") as mock_get:
        ok, ver = download_and_verify_release(
            ReleaseData("v1.0", "http://example.com/a.dll", "a.dll")
        )
        assert (ok, ver) == (False, False)
        mock_get.assert_not_called()

    # 2. 1-byte truncation (999/1000) rejected (closes 0.999 loophole)
    resp_trunc = MagicMock()
    resp_trunc.status_code = 200
    resp_trunc.headers = {"Content-Length": "1000"}
    resp_trunc.iter_content.return_value = [b"x" * 999]
    with patch("requests.Session.get", return_value=resp_trunc):
        ok, ver = download_and_verify_release(
            ReleaseData("v1.0", "https://example.com/a.dll", "a.dll")
        )
        assert (ok, ver) == (False, False)

    # 3. Valid download hashes on-the-fly without calling get_local_sha256, and guards progress_signal RuntimeError
    payload = b"MZ" + b"payload-data" * 10
    expected_sha = hashlib.sha256(payload).hexdigest()
    resp_ok = MagicMock()
    resp_ok.status_code = 200
    resp_ok.headers = {"Content-Length": str(len(payload))}
    resp_ok.iter_content.return_value = [payload[:10], payload[10:]]

    class BrokenSignal:
        def emit(self, _value: int) -> None:
            raise RuntimeError("Internal C++ object deleted")

    with (
        patch("requests.Session.get", return_value=resp_ok),
        patch(
            "core.release_service.get_local_sha256",
            side_effect=AssertionError("Must hash on the fly"),
        ),
    ):
        ok, ver = download_and_verify_release(
            ReleaseData(
                "v1.0", "https://example.com/a.dll", "a.dll", checksum=expected_sha
            ),
            progress_signal=BrokenSignal(),
        )
    assert (ok, ver) == (True, True)
    assert (tmp_path / "a.dll").read_bytes() == payload


def test_write_cache_updates_memory_only_after_replace_and_deep_copies(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """_write_cache keeps _in_memory_cache untouched if os.replace fails, and deep-copies cache dicts."""
    cache_file = str(tmp_path / "cache.json")
    monkeypatch.setattr(release_service, "YMU_CACHE_FILE_PATH", cache_file)
    release_service.clear_memory_cache()

    sample = {
        "repo/a": {
            "timestamp": 123.0,
            "release_data": {
                "version_tag": "v1.0.0",
                "download_url": "https://example.com/a.dll",
                "asset_name": "a.dll",
            },
        }
    }
    with patch("os.replace", side_effect=OSError("disk full")):
        release_service._write_cache(sample)
    assert release_service._in_memory_cache is None

    release_service._write_cache(sample)
    read_back = release_service._read_cache()
    read_back["repo/a"]["release_data"]["version_tag"] = "MUTATED"
    assert (
        release_service._in_memory_cache["repo/a"]["release_data"]["version_tag"]
        == "v1.0.0"
    )


def test_download_allows_compressed_content_encoding_mismatch_when_checksum_matches(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """When Content-Encoding is gzip, decompressed size != wire Content-Length is allowed if SHA-256 matches."""
    import hashlib

    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    payload = b"MZ" + b"decompressed-dll" * 20
    expected_sha = hashlib.sha256(payload).hexdigest()

    resp_gzip = MagicMock()
    resp_gzip.status_code = 200
    resp_gzip.headers = {"Content-Length": "42", "Content-Encoding": "gzip"}
    resp_gzip.iter_content.return_value = [payload]

    with patch("requests.Session.get", return_value=resp_gzip):
        ok, ver = download_and_verify_release(
            ReleaseData(
                "v1.0",
                "https://example.com/gz.dll",
                "gz.dll",
                checksum=expected_sha,
            )
        )
    assert (ok, ver) == (True, True)
    assert release_service.get_local_sha256(str(tmp_path / "gz.dll")) == expected_sha


@pytest.mark.parametrize(("seconds", "expected"), [(1000, True), (1300, False)])
def test_download_limit_spares_slow_lines(
    tmp_path, monkeypatch: pytest.MonkeyPatch, seconds: int, expected: bool
) -> None:
    """A steady but slow download finishes; only a trickling server is cut off."""
    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    now = [0.0]
    monkeypatch.setattr(
        release_service, "time", MagicMock(monotonic=lambda: now[0], time=time.time)
    )
    payload = b"x" * 1000

    def slow_body(chunk_size: int):
        for i in range(10):
            now[0] += seconds / 10
            yield payload[i * 100 : (i + 1) * 100]

    response = MagicMock(headers={"Content-Length": str(len(payload))})
    response.iter_content.side_effect = slow_body
    with patch("core.release_service.http_get", return_value=response):
        result = download_and_verify_release(
            ReleaseData(
                "v1.0",
                "https://example.com/a.dll",
                "a.dll",
                checksum=hashlib.sha256(payload).hexdigest(),
            )
        )
    assert result == (expected, expected)
    assert (tmp_path / "a.dll").exists() is expected


@pytest.mark.parametrize("same_file", [True, False])
def test_download_resumes_after_stall_only_for_the_same_file(
    tmp_path, monkeypatch: pytest.MonkeyPatch, same_file: bool
) -> None:
    """A stalled body is continued by range request, but never mixed with a changed file."""
    from core import http as core_http

    payload = bytes(range(256)) * 200
    split = 8192 * 3
    ranges: list[str | None] = []
    release_stall = threading.Event()

    class StallingHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requested = self.headers.get("Range")
            ranges.append(requested)
            if requested is None:
                self.send_response(200)
                self.send_header("ETag", '"v1"')
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload[:split])
                self.wfile.flush()
                release_stall.wait(10)
                return
            offset = int(requested.removeprefix("bytes=").rstrip("-"))
            self.send_response(206)
            self.send_header("ETag", '"v1"' if same_file else '"v2"')
            self.send_header(
                "Content-Range", f"bytes {offset}-{len(payload) - 1}/{len(payload)}"
            )
            self.send_header("Content-Length", str(len(payload) - offset))
            self.end_headers()
            self.wfile.write(payload[offset:])

        def log_message(self, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), StallingHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    monkeypatch.setattr(release_service, "_is_https_url", lambda _url: True)
    monkeypatch.setattr(core_http, "MAX_STREAM_CHUNK_TIMEOUT", 0.3)
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    session = core_http.get_session()
    session.mount("http://", session.adapters["https://"])
    try:
        result = download_and_verify_release(
            ReleaseData(
                "v1.0",
                f"http://127.0.0.1:{server.server_address[1]}/a.dll",
                "a.dll",
                checksum=hashlib.sha256(payload).hexdigest(),
            ),
            cancel_event=threading.Event(),
        )
    finally:
        release_stall.set()
        core_http.close_session()
        server.shutdown()
        server.server_close()

    assert ranges == [None, f"bytes={split}-"]
    if same_file:
        assert result == (True, True)
        assert (tmp_path / "a.dll").read_bytes() == payload
    else:
        assert result == (False, False)
        assert list(tmp_path.iterdir()) == []


def test_download_gives_up_after_repeated_failed_resumes(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A connection that never recovers ends the download after a bounded number of attempts."""
    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    monkeypatch.setattr(release_service, "_RESUME_WAIT_SECONDS", 0)

    def broken_body(chunk_size: int):
        yield b"x" * 10
        raise requests.ConnectionError("read timed out")

    first = MagicMock()
    first.headers = {"Content-Length": "1000", "ETag": '"v1"'}
    first.iter_content.side_effect = broken_body
    offline = requests.ConnectionError("offline")
    with patch(
        "core.release_service.http_get", side_effect=[first, *[offline] * 10]
    ) as mock_get:
        result = download_and_verify_release(
            ReleaseData("v1.0", "https://example.com/a.dll", "a.dll")
        )
    assert result == (False, False)
    assert mock_get.call_count == 1 + release_service._MAX_FAILED_RESUMES
    first.close.assert_called()
    assert list(tmp_path.iterdir()) == []


def test_download_removes_partial_files_of_the_same_dll_only(
    tmp_path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A leftover of a killed download goes away, every other file stays."""
    monkeypatch.setattr(release_service, "YMU_DLL_DIR", str(tmp_path))
    kept = [".YimMenuV2.dll.abc.tmp", "YimMenuV2.dll", "notes.tmp"]
    for name in (".YimMenu.dll.abc.tmp", ".YimMenu.dll.in_use.tmp", *kept):
        (tmp_path / name).write_bytes(b"partial")

    payload = b"MZ" + b"dll" * 20
    response = MagicMock(status_code=200)
    response.headers = {"Content-Length": str(len(payload))}
    response.iter_content.return_value = [payload]
    release = ReleaseData(
        "v1.0",
        "https://example.com/YimMenu.dll",
        "YimMenu.dll",
        checksum=hashlib.sha256(payload).hexdigest(),
    )
    with (
        (tmp_path / ".YimMenu.dll.in_use.tmp").open("rb"),
        patch("requests.Session.get", return_value=response),
    ):
        assert download_and_verify_release(release) == (True, True)

    assert sorted(p.name for p in tmp_path.iterdir()) == sorted(
        [".YimMenu.dll.in_use.tmp", "YimMenu.dll", *kept]
    )
