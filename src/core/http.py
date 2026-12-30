# http.py - Centralized HTTP client session with connection pooling and cancellation support.

import logging
import threading
import time
import weakref
from typing import Any, Self

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry

from core.paths import USER_AGENT

logger = logging.getLogger(__name__)

DEFAULT_REQUEST_TIMEOUT: tuple[float, float] = (5.0, 10.0)
MAX_STREAM_CONNECT_TIMEOUT = 10.0
MAX_STREAM_CHUNK_TIMEOUT = 5.0

_session_lock = threading.Lock()
_shared_session: requests.Session | None = None
_session_closed_event: threading.Event | None = None
_active_responses: weakref.WeakSet[requests.Response] = weakref.WeakSet()
_request_cancel_tls = threading.local()


class _CancellableRetry(Retry):
    """urllib3 Retry that aborts retries and backoff sleeps when cancelled or closed."""

    def __init__(
        self,
        *args: Any,
        session_closed_event: threading.Event | None = None,
        **kwargs: Any,
    ) -> None:
        super().__init__(*args, **kwargs)
        self._session_closed_event = session_closed_event

    def new(self, **kw: Any) -> Self:
        kw.setdefault("session_closed_event", self._session_closed_event)
        return super().new(**kw)

    def _is_cancelled(self) -> bool:
        cancel_event: threading.Event | None = getattr(
            _request_cancel_tls, "event", None
        )
        if cancel_event is not None and cancel_event.is_set():
            return True
        return (
            self._session_closed_event is not None
            and self._session_closed_event.is_set()
        )

    def _wait_cooperatively(self, seconds: float) -> None:
        if seconds <= 0:
            if self._is_cancelled():
                raise RuntimeError("Operation cancelled")
            return
        cancel_event: threading.Event | None = getattr(
            _request_cancel_tls, "event", None
        )
        deadline = time.monotonic() + seconds
        while True:
            if self._is_cancelled():
                raise RuntimeError("Operation cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            if cancel_event is not None and self._session_closed_event is None:
                if cancel_event.wait(timeout=remaining):
                    raise RuntimeError("Operation cancelled")
                return
            if cancel_event is None and self._session_closed_event is not None:
                if self._session_closed_event.wait(timeout=remaining):
                    raise RuntimeError("Operation cancelled")
                return
            if cancel_event is not None:
                if cancel_event.wait(timeout=min(remaining, 0.05)):
                    raise RuntimeError("Operation cancelled")
            else:
                time.sleep(min(remaining, 0.05))

    def sleep(self, response: Any = None) -> None:
        if self._is_cancelled():
            raise RuntimeError("Operation cancelled")
        backoff = self.get_backoff_time()
        if backoff > 0:
            self._wait_cooperatively(float(backoff))

    def increment(self, *args: Any, **kwargs: Any) -> Self:
        if self._is_cancelled():
            raise RuntimeError("Operation cancelled")
        return super().increment(*args, **kwargs)


def _get_session_and_close_event() -> tuple[requests.Session, threading.Event]:
    global _shared_session, _session_closed_event
    with _session_lock:
        if _shared_session is not None and _session_closed_event is not None:
            return _shared_session, _session_closed_event

        closed_evt = threading.Event()
        session = requests.Session()
        session.headers.update({"User-Agent": USER_AGENT})

        retries = _CancellableRetry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[500, 502, 503, 504],
            raise_on_status=False,
            # Otherwise urllib3 also retries 429 and waits out the server's delay,
            # which would hold back the rate-limit message for minutes.
            respect_retry_after_header=False,
            session_closed_event=closed_evt,
        )
        adapter = HTTPAdapter(
            pool_connections=4,
            pool_maxsize=4,
            max_retries=retries,
        )
        session.mount("https://", adapter)
        # A user waits for these answers. A dead connection must not cost four timeouts.
        session.mount(
            "https://api.github.com/",
            HTTPAdapter(max_retries=retries.new(connect=1, read=1)),
        )
        # Without this adapter requests refuses plain HTTP, including redirects to it.
        session.adapters.pop("http://", None)
        _shared_session = session
        _session_closed_event = closed_evt
        return session, closed_evt


def get_session() -> requests.Session:
    """Returns the shared requests.Session configured with connection pooling
    and moderate retry settings."""
    session, _ = _get_session_and_close_event()
    return session


def close_session() -> None:
    """Closes and releases the shared HTTP session and aborts active retry/stream waits."""
    global _shared_session, _session_closed_event
    with _session_lock:
        session = _shared_session
        closed_evt = _session_closed_event
        responses = list(_active_responses)
        _active_responses.clear()
        _shared_session = None
        _session_closed_event = None

    if closed_evt is not None:
        closed_evt.set()
    for resp in responses:
        try:
            resp.close()
        except Exception as e:
            logger.debug(f"Error closing active HTTP response: {e}")
    if session is not None:
        try:
            session.close()
        except Exception as e:
            logger.debug(f"Error closing shared HTTP session: {e}")


def http_get(
    url: str,
    *args: Any,
    cancel_event: threading.Event | None = None,
    **kwargs: Any,
) -> requests.Response:
    """Executes an HTTP GET request using the shared connection-pooled session."""
    if cancel_event is not None and cancel_event.is_set():
        raise RuntimeError("Operation cancelled")

    session, closed_evt = _get_session_and_close_event()
    if closed_evt.is_set():
        raise RuntimeError("Operation cancelled")

    req_kwargs = dict(kwargs)
    if "timeout" not in req_kwargs and not args:
        req_kwargs["timeout"] = DEFAULT_REQUEST_TIMEOUT
    elif (
        cancel_event is not None
        and req_kwargs.get("stream")
        and isinstance(req_kwargs.get("timeout"), (int, float))
    ):
        scalar_timeout = float(req_kwargs["timeout"])
        req_kwargs["timeout"] = (
            min(scalar_timeout, MAX_STREAM_CONNECT_TIMEOUT),
            min(scalar_timeout, MAX_STREAM_CHUNK_TIMEOUT),
        )

    prev_event = getattr(_request_cancel_tls, "event", None)
    _request_cancel_tls.event = cancel_event
    try:
        response = session.get(url, *args, **req_kwargs)
    finally:
        _request_cancel_tls.event = prev_event

    if (cancel_event is not None and cancel_event.is_set()) or closed_evt.is_set():
        try:
            response.close()
        except Exception:
            pass
        raise RuntimeError("Operation cancelled")

    if req_kwargs.get("stream"):
        with _session_lock:
            try:
                _active_responses.add(response)
            except TypeError:
                pass
    return response
