# models.py - Standardized typed domain models and worker result dataclasses.

import threading
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from core.release_service import ReleaseData


@dataclass(slots=True, frozen=True)
class TaskContext:
    """Carries contextual metadata and cancellation tokens across thread boundaries."""

    mode_key: str | None = None
    seq: int | None = None
    cancel_event: threading.Event | None = None


@dataclass(slots=True, frozen=True)
class ProcessScanResult:
    """Result of an asynchronous game process and injection scan."""

    mode_key: str
    pid: int | None
    is_injected: bool | None
    scan_serial: int

    def __iter__(self):
        yield self.mode_key
        yield self.pid
        yield self.is_injected
        yield self.scan_serial

    def __len__(self) -> int:
        return 4

    def __getitem__(self, index: int) -> Any:
        return (self.mode_key, self.pid, self.is_injected, self.scan_serial)[index]


@dataclass(slots=True, frozen=True)
class UpdateCheckResult:
    """Result of an asynchronous remote release update check."""

    mode_key: str
    status: str
    release_data: "ReleaseData | None" = None
    seq: int = 0
    error: Exception | None = None

    def __iter__(self):
        yield self.mode_key
        yield self.status
        yield self.release_data
        yield self.seq

    def __len__(self) -> int:
        return 4

    def __getitem__(self, index: int) -> Any:
        return (self.mode_key, self.status, self.release_data, self.seq)[index]


@dataclass(slots=True, frozen=True)
class DownloadTaskResult:
    """Result of an asynchronous release download and verification task."""

    mode_key: str
    success: bool
    is_verified: bool
    error: Exception | None = None

    def __iter__(self):
        yield self.mode_key
        yield self.success
        yield self.is_verified

    def __len__(self) -> int:
        return 3

    def __getitem__(self, index: int) -> Any:
        return (self.mode_key, self.success, self.is_verified)[index]


class ContextualError(Exception):
    """Wraps an exception with contextual metadata without dynamic attribute monkey-patching."""

    def __init__(
        self,
        cause: Exception,
        mode_key: str | None = None,
        seq: int | None = None,
    ) -> None:
        super().__init__(str(cause))
        self.cause = cause
        self.mode_key = mode_key
        self.seq = seq


class GameLaunchError(RuntimeError):
    """Raised when game launch execution fails for a specific edition mode."""

    def __init__(self, message: str, mode_key: str | None = None) -> None:
        super().__init__(message)
        self.mode_key = mode_key
