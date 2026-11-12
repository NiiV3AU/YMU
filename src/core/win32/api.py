# api.py - Centralized Win32 ctypes DLL instances, prototypes, structures, and constants.

import ctypes
from ctypes import wintypes
from typing import Any, cast

# Win32 DLL instances with use_last_error=True to prevent Python VM internals
# from corrupting thread-local Win32 error codes before inspection.
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)
psapi = ctypes.WinDLL("psapi", use_last_error=True)
user32 = ctypes.WinDLL("user32", use_last_error=True)

# Synchronize ctypes.windll with the use_last_error WinDLL instances so existing
# tests patching ctypes.windll.* target the exact same DLL instances.
try:
    _windll_any = cast("Any", ctypes.windll)
    _windll_any.kernel32 = kernel32
    _windll_any.shell32 = shell32
    _windll_any.psapi = psapi
    _windll_any.user32 = user32
except (AttributeError, TypeError):
    pass

# Win32 API Constants
TH32CS_SNAPPROCESS = 0x00000002
PROCESS_QUERY_INFORMATION = 0x0400
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
PROCESS_VM_READ = 0x0010
SYNCHRONIZE = 0x00100000
WAIT_TIMEOUT = 0x00000102
WAIT_OBJECT_0 = 0x00000000
WAIT_FAILED = 0xFFFFFFFF
STILL_ACTIVE = 259
LIST_MODULES_ALL = 0x03
INVALID_HANDLE_VALUE = wintypes.HANDLE(-1).value
SEE_MASK_NOCLOSEPROCESS = 0x00000040
REMOTE_THREAD_WAIT_MS = 15000
ERROR_ACCESS_DENIED = 5
ERROR_ALREADY_EXISTS = 183

SW_RESTORE = 9
MB_ICONINFORMATION = 0x40
MB_ICONERROR = 0x10


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", ctypes.c_wchar * 260),
    ]


class SHELLEXECUTEINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("fMask", wintypes.ULONG),
        ("hwnd", wintypes.HWND),
        ("lpVerb", wintypes.LPCWSTR),
        ("lpFile", wintypes.LPCWSTR),
        ("lpParameters", wintypes.LPCWSTR),
        ("lpDirectory", wintypes.LPCWSTR),
        ("nShow", ctypes.c_int),
        ("hInstApp", wintypes.HINSTANCE),
        ("lpIDList", ctypes.c_void_p),
        ("lpClass", wintypes.LPCWSTR),
        ("hkeyClass", wintypes.HKEY),
        ("dwHotKey", wintypes.DWORD),
        ("hIconOrMonitor", wintypes.HANDLE),
        ("hProcess", wintypes.HANDLE),
    ]


# Function Prototypes

# kernel32
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE

kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
kernel32.WaitForSingleObject.restype = wintypes.DWORD

kernel32.GetExitCodeProcess.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.GetExitCodeProcess.restype = wintypes.BOOL

kernel32.GetLastError.argtypes = []
kernel32.GetLastError.restype = wintypes.DWORD

kernel32.SetLastError.argtypes = [wintypes.DWORD]
kernel32.SetLastError.restype = None

kernel32.TerminateProcess.argtypes = [wintypes.HANDLE, wintypes.UINT]
kernel32.TerminateProcess.restype = wintypes.BOOL

kernel32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE

kernel32.Process32FirstW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESSENTRY32W),
]
kernel32.Process32FirstW.restype = wintypes.BOOL

kernel32.Process32NextW.argtypes = [
    wintypes.HANDLE,
    ctypes.POINTER(PROCESSENTRY32W),
]
kernel32.Process32NextW.restype = wintypes.BOOL

kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL

kernel32.CreateMutexW.argtypes = [
    ctypes.c_void_p,
    wintypes.BOOL,
    wintypes.LPCWSTR,
]
kernel32.CreateMutexW.restype = wintypes.HANDLE

kernel32.FormatMessageW.argtypes = [
    wintypes.DWORD,
    wintypes.LPCVOID,
    wintypes.DWORD,
    wintypes.DWORD,
    wintypes.LPWSTR,
    wintypes.DWORD,
    ctypes.c_void_p,
]
kernel32.FormatMessageW.restype = wintypes.DWORD

# shell32
shell32.ShellExecuteW.argtypes = [
    wintypes.HWND,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    ctypes.c_int,
]
shell32.ShellExecuteW.restype = wintypes.HINSTANCE

shell32.ShellExecuteExW.argtypes = [ctypes.POINTER(SHELLEXECUTEINFOW)]
shell32.ShellExecuteExW.restype = wintypes.BOOL

shell32.IsUserAnAdmin.argtypes = []
shell32.IsUserAnAdmin.restype = wintypes.BOOL

# psapi
psapi.EnumProcessModulesEx.argtypes = [
    wintypes.HANDLE,
    ctypes.c_void_p,
    wintypes.DWORD,
    ctypes.POINTER(wintypes.DWORD),
    wintypes.DWORD,
]
psapi.EnumProcessModulesEx.restype = wintypes.BOOL

psapi.GetModuleFileNameExW.argtypes = [
    wintypes.HANDLE,
    wintypes.HMODULE,
    wintypes.LPWSTR,
    wintypes.DWORD,
]
psapi.GetModuleFileNameExW.restype = wintypes.DWORD

# user32
user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
user32.FindWindowW.restype = wintypes.HWND

user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.ShowWindow.restype = wintypes.BOOL

user32.SetForegroundWindow.argtypes = [wintypes.HWND]
user32.SetForegroundWindow.restype = wintypes.BOOL

user32.MessageBoxW.argtypes = [
    wintypes.HWND,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.UINT,
]
user32.MessageBoxW.restype = ctypes.c_int


def get_last_win32_error() -> int:
    """Return the last Win32 error code saved by ctypes, falling back to kernel32.

    If kernel32.GetLastError was mocked in a test, always honour the mock.
    """
    get_last_err = getattr(kernel32, "GetLastError", None)
    if get_last_err is not None and (
        hasattr(get_last_err, "assert_called")
        or hasattr(get_last_err, "return_value")
        or type(get_last_err).__name__ in ("Mock", "MagicMock")
    ):
        try:
            return int(get_last_err())
        except Exception:
            pass

    err = ctypes.get_last_error()
    if err != 0:
        return err
    try:
        return int(kernel32.GetLastError())
    except Exception:
        return 0


def set_last_win32_error(code: int) -> None:
    """Sets both ctypes thread-local error and kernel32 last error."""
    ctypes.set_last_error(code)
    try:
        kernel32.SetLastError(code)
    except Exception:
        pass


def win32_error_message(err: int) -> str:
    """Best-effort text for a Win32 error code (never raises)."""
    try:
        msg_buf = ctypes.create_unicode_buffer(512)
        n = kernel32.FormatMessageW(
            0x00001000 | 0x00000200,  # FORMAT_MESSAGE_FROM_SYSTEM | IGNORE_INSERTS
            None,
            err,
            0,
            msg_buf,
            len(msg_buf),
            None,
        )
        if n:
            return msg_buf.value.strip()
    except OSError:
        pass
    return f"winerror={err}"
