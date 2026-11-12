STATUS_OK: int
STATUS_WIN32_ERROR: int
STATUS_PARTIAL_WRITE: int
STATUS_TIMEOUT: int
STATUS_REMOTE_NULL: int

def inject_dll(
    pid: int,
    dll_path: str,
    timeout_ms: int = 15000,
) -> tuple[int, int, int, str]: ...
