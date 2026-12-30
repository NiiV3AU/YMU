"""Unit tests for the centralized HTTP client (core.http)."""

import http.server
import threading
import time
from unittest.mock import MagicMock, patch

import pytest
import requests
from requests.adapters import HTTPAdapter

from core.http import close_session, get_session, http_get


@pytest.fixture(autouse=True)
def cleanup_session():
    """Ensure HTTP session is closed cleanly after each test."""
    yield
    close_session()


def _allow_plain_http() -> None:
    """Let the shared session reach a local test server without TLS."""
    session = get_session()
    session.mount("http://", session.adapters["https://"])


def test_get_session_singleton_and_pool_config() -> None:
    """Session is created once, cached, and has pool size 4 with YMU User-Agent."""
    session1 = get_session()
    session2 = get_session()
    assert session1 is session2

    # Check User-Agent
    assert "User-Agent" in session1.headers
    assert session1.headers["User-Agent"].startswith("YMU/")

    # Check HTTPAdapter pool configuration
    adapter_https = session1.adapters.get("https://")
    assert isinstance(adapter_https, HTTPAdapter)
    assert adapter_https._pool_connections == 4
    assert adapter_https._pool_maxsize == 4


def test_session_refuses_plain_http_and_redirects_to_it() -> None:
    """Neither a direct URL nor a redirect may leave HTTPS."""
    with pytest.raises(requests.exceptions.InvalidSchema):
        http_get("http://example.com/YimMenu.dll")

    session = get_session()
    redirect = requests.Response()
    redirect.status_code = 302
    redirect.headers["Location"] = "http://example.com/YimMenu.dll"
    redirect.url = "https://example.com/YimMenu.dll"
    redirect.raw = MagicMock()

    def send(request: requests.PreparedRequest, **_kwargs: object) -> requests.Response:
        redirect.request = request
        return redirect

    with (
        patch.object(session.adapters["https://"], "send", side_effect=send),
        pytest.raises(requests.exceptions.InvalidSchema),
    ):
        http_get("https://example.com/YimMenu.dll")


def test_close_session() -> None:
    """close_session resets the shared singleton."""
    session1 = get_session()
    close_session()
    session2 = get_session()
    assert session1 is not session2


def test_http_get_pre_request_cancellation() -> None:
    """http_get immediately raises RuntimeError when cancel_event is already set."""
    cancel_evt = threading.Event()
    cancel_evt.set()

    with pytest.raises(RuntimeError, match="Operation cancelled"):
        http_get("https://example.com/test", cancel_event=cancel_evt)


def test_http_get_delegates_to_session() -> None:
    """http_get calls the shared session.get."""
    session = get_session()
    fake_response = MagicMock(spec=requests.Response)
    fake_response.status_code = 200

    with patch.object(session, "get", return_value=fake_response) as mock_get:
        resp = http_get("https://example.com/data", timeout=15)
        assert resp is fake_response
        mock_get.assert_called_once_with("https://example.com/data", timeout=15)


def test_http_get_cancels_during_retry_backoff() -> None:
    """Retry backoff sleep aborts promptly when cancel_event is set."""

    class Retry503Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(503)
            self.send_header("Retry-After", "5")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Retry503Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    _allow_plain_http()
    cancel_evt = threading.Event()
    timer = threading.Timer(0.05, cancel_evt.set)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(RuntimeError, match="Operation cancelled"):
            http_get(
                f"http://127.0.0.1:{port}/retry",
                timeout=5,
                proxies={"http": None, "https": None},
                cancel_event=cancel_evt,
            )
        elapsed = time.monotonic() - start
        assert elapsed < 1.5
    finally:
        timer.cancel()
        server.shutdown()
        server.server_close()


def test_http_get_cancels_when_close_session_called_during_backoff() -> None:
    """Calling close_session() aborts an active retry backoff wait promptly."""

    class Retry503Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            self.send_response(503)
            self.send_header("Retry-After", "5")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), Retry503Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    _allow_plain_http()
    timer = threading.Timer(0.05, close_session)
    timer.start()
    start = time.monotonic()
    try:
        with pytest.raises(RuntimeError, match="Operation cancelled"):
            http_get(
                f"http://127.0.0.1:{port}/retry",
                timeout=5,
                proxies={"http": None, "https": None},
            )
        elapsed = time.monotonic() - start
        assert elapsed < 1.5
    finally:
        timer.cancel()
        server.shutdown()
        server.server_close()


def test_http_get_caps_streaming_chunk_timeout_when_cancellable() -> None:
    """Cancellable stream requests bound scalar read timeouts so chunks do not stall for 30s."""
    session = get_session()
    fake_response = MagicMock(spec=requests.Response)
    fake_response.status_code = 200
    cancel_evt = threading.Event()

    with patch.object(session, "get", return_value=fake_response) as mock_get:
        http_get(
            "https://example.com/file.dll",
            stream=True,
            timeout=30,
            cancel_event=cancel_evt,
        )
    passed_timeout = mock_get.call_args.kwargs["timeout"]
    assert isinstance(passed_timeout, tuple)
    assert passed_timeout[0] <= 10.0
    assert passed_timeout[1] <= 5.0


def test_http_get_reports_429_without_waiting_for_retry_after() -> None:
    """A rate limit reaches the caller at once instead of being retried."""
    hits: list[str] = []

    class RateLimitHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            hits.append(self.path)
            self.send_response(429)
            self.send_header("Retry-After", "5")
            self.send_header("Content-Length", "0")
            self.end_headers()

        def log_message(self, *args: object) -> None:
            return

    server = http.server.HTTPServer(("127.0.0.1", 0), RateLimitHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    _allow_plain_http()
    start = time.monotonic()
    try:
        response = http_get(
            f"http://127.0.0.1:{server.server_address[1]}/limited",
            timeout=5,
            proxies={"http": None, "https": None},
        )
    finally:
        server.shutdown()
        server.server_close()
    assert response.status_code == 429
    assert response.headers["Retry-After"] == "5"
    assert len(hits) == 1
    assert time.monotonic() - start < 3


def test_silent_github_api_is_asked_twice_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A dead connection must not hold the update check for four timeouts."""
    count = 0
    release = threading.Event()

    class SilentHandler(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            nonlocal count
            count += 1
            release.wait(10)

        def log_message(self, *args: object) -> None:
            return

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), SilentHandler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setenv("NO_PROXY", "127.0.0.1")
    session = get_session()
    session.mount("http://", session.get_adapter("https://api.github.com/repos/"))
    try:
        with pytest.raises(requests.exceptions.ConnectionError):
            http_get(f"http://127.0.0.1:{server.server_address[1]}/", timeout=0.2)
    finally:
        release.set()
        server.shutdown()
        server.server_close()
    assert count == 2
