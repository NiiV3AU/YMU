# handles.py - RAII context manager for Win32 HANDLEs.

from core.win32.api import INVALID_HANDLE_VALUE, kernel32


class WinHandle:
    """RAII context manager for Win32 handles.

    Ensures CloseHandle is called reliably on scope exit, preventing resource
    and process handle leaks across early returns and unhandled exceptions.
    """

    __slots__ = ("_handle",)

    def __init__(self, handle: int | None) -> None:
        if handle and handle not in (-1, INVALID_HANDLE_VALUE):
            self._handle = handle
        else:
            self._handle = None

    def __enter__(self) -> int:
        if self._handle is None:
            raise OSError("Invalid Win32 handle")
        return self._handle

    def __exit__(self, exc_type: object, exc_val: object, exc_tb: object) -> None:
        self.close()

    def close(self) -> None:
        """Closes the underlying Win32 handle if open."""
        if self._handle is not None:
            kernel32.CloseHandle(self._handle)
            self._handle = None

    def detach(self) -> int | None:
        """Releases ownership of the handle without closing it."""
        h = self._handle
        self._handle = None
        return h

    @property
    def handle(self) -> int | None:
        """Returns the underlying handle value or None if closed/invalid."""
        return self._handle

    def __bool__(self) -> bool:
        return self._handle is not None
