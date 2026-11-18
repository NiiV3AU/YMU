/*
 * _ymu_inject.c - Native Win32 DLL injection CPython extension for YMU.
 *
 * Isolates cross-process memory allocation and remote thread creation in a
 * standalone compiled .pyd so those Win32 API references do not live inside
 * YMU's compiled Python modules.
 */

#define PY_SSIZE_T_CLEAN
#define WIN32_LEAN_AND_MEAN

#include <Python.h>
#include <windows.h>
#include <stdint.h>
#include <string.h>
#include <wchar.h>

#ifndef _WIN64
#error "core.win32._ymu_inject requires 64-bit Windows (AMD64)"
#endif

enum {
    YMU_INJECT_OK = 0,
    YMU_INJECT_WIN32_ERROR = 1,
    YMU_INJECT_PARTIAL_WRITE = 2,
    YMU_INJECT_TIMEOUT = 3,
    YMU_INJECT_REMOTE_NULL = 4
};

static volatile PVOID g_loadlibraryw_addr = NULL;

static FARPROC ymu_resolve_loadlibraryw(DWORD *out_err, const char **out_stage) {
    PVOID cached = InterlockedCompareExchangePointer(&g_loadlibraryw_addr, NULL, NULL);
    if (cached != NULL) {
        return (FARPROC)cached;
    }

    HMODULE h_kernel32 = GetModuleHandleW(L"kernel32.dll");
    if (h_kernel32 == NULL) {
        *out_err = GetLastError();
        *out_stage = "GetModuleHandleW(kernel32)";
        return NULL;
    }

    FARPROC proc = GetProcAddress(h_kernel32, "LoadLibraryW");
    if (proc == NULL) {
        *out_err = GetLastError();
        *out_stage = "GetProcAddress(LoadLibraryW)";
        return NULL;
    }

    InterlockedCompareExchangePointer(&g_loadlibraryw_addr, (PVOID)proc, NULL);
    return proc;
}

static PyObject *ymu_inject_dll(PyObject *self, PyObject *args) {
    long long pid_ll = 0;
    PyObject *path_obj = NULL;
    long long timeout_ll = 15000;
    Py_ssize_t path_chars = 0;
    wchar_t *wide_path = NULL;
    size_t byte_size = 0;

    int status = YMU_INJECT_WIN32_ERROR;
    DWORD win32_err = 0;
    unsigned long long result_val = 0;
    const char *stage = "unknown";

    (void)self;

    if (!PyArg_ParseTuple(args, "LO|L:inject_dll", &pid_ll, &path_obj, &timeout_ll)) {
        return NULL;
    }

    if (pid_ll <= 0 || pid_ll > 0xFFFFFFFFLL) {
        PyErr_SetString(PyExc_ValueError, "pid must be a positive 32-bit process ID");
        return NULL;
    }

    if (timeout_ll < 0 || timeout_ll > 0xFFFFFFFFLL) {
        PyErr_SetString(
            PyExc_ValueError,
            "timeout_ms must be a non-negative 32-bit integer"
        );
        return NULL;
    }

    if (!PyUnicode_Check(path_obj)) {
        PyErr_SetString(PyExc_TypeError, "dll_path must be a str");
        return NULL;
    }

    wide_path = PyUnicode_AsWideCharString(path_obj, &path_chars);
    if (wide_path == NULL) {
        return NULL;
    }

    if (path_chars <= 0 || (size_t)path_chars > 32767) {
        PyMem_Free(wide_path);
        PyErr_SetString(
            PyExc_ValueError,
            "dll_path must be non-empty and at most 32767 characters"
        );
        return NULL;
    }

    if (wcslen(wide_path) != (size_t)path_chars) {
        PyMem_Free(wide_path);
        PyErr_SetString(
            PyExc_ValueError,
            "dll_path must not contain embedded null characters"
        );
        return NULL;
    }

    byte_size = ((size_t)path_chars + 1) * sizeof(wchar_t);

    Py_BEGIN_ALLOW_THREADS
    DWORD target_pid = (DWORD)pid_ll;
    DWORD timeout_ms = (DWORD)timeout_ll;
    HANDLE h_proc = NULL;
    HANDLE h_thread = NULL;
    LPVOID remote_mem = NULL;
    int can_free_remote = 1;
    DWORD resolve_err = 0;
    const char *resolve_stage = "LoadLibraryW";
    FARPROC loadlib = ymu_resolve_loadlibraryw(&resolve_err, &resolve_stage);
    LPTHREAD_START_ROUTINE start_routine = NULL;
    SIZE_T written = 0;
    DWORD thread_id = 0;
    DWORD wait_res = 0;
    DWORD exit_code = 0;

    if (loadlib == NULL) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = resolve_err;
        stage = resolve_stage;
        goto cleanup;
    }

    h_proc = OpenProcess(
        PROCESS_CREATE_THREAD
            | PROCESS_QUERY_INFORMATION
            | PROCESS_VM_OPERATION
            | PROCESS_VM_WRITE,
        FALSE,
        target_pid
    );
    if (h_proc == NULL) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = GetLastError();
        stage = "OpenProcess";
        goto cleanup;
    }

    remote_mem = VirtualAllocEx(
        h_proc,
        NULL,
        byte_size,
        MEM_COMMIT | MEM_RESERVE,
        PAGE_READWRITE
    );
    if (remote_mem == NULL) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = GetLastError();
        stage = "VirtualAllocEx";
        goto cleanup;
    }

    if (!WriteProcessMemory(h_proc, remote_mem, wide_path, byte_size, &written)) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = GetLastError();
        stage = "WriteProcessMemory";
        goto cleanup;
    }

    if (written != byte_size) {
        status = YMU_INJECT_PARTIAL_WRITE;
        result_val = (unsigned long long)written;
        win32_err = (DWORD)byte_size;
        stage = "WriteProcessMemory";
        goto cleanup;
    }

    memcpy(&start_routine, &loadlib, sizeof(start_routine));
    h_thread = CreateRemoteThread(
        h_proc,
        NULL,
        0,
        start_routine,
        remote_mem,
        0,
        &thread_id
    );
    if (h_thread == NULL) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = GetLastError();
        stage = "CreateRemoteThread";
        goto cleanup;
    }
    can_free_remote = 0;

    wait_res = WaitForSingleObject(h_thread, timeout_ms);
    if (wait_res == WAIT_TIMEOUT) {
        status = YMU_INJECT_TIMEOUT;
        result_val = (unsigned long long)thread_id;
        stage = "WaitForSingleObject";
        goto cleanup;
    }
    if (wait_res == WAIT_FAILED) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = GetLastError();
        stage = "WaitForSingleObject";
        goto cleanup;
    }
    if (wait_res != WAIT_OBJECT_0) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = wait_res;
        stage = "WaitForSingleObject";
        goto cleanup;
    }

    if (!GetExitCodeThread(h_thread, &exit_code)) {
        status = YMU_INJECT_WIN32_ERROR;
        win32_err = GetLastError();
        stage = "GetExitCodeThread";
        goto cleanup;
    }

    if (exit_code == STILL_ACTIVE) {
        status = YMU_INJECT_TIMEOUT;
        result_val = (unsigned long long)thread_id;
        stage = "GetExitCodeThread";
        goto cleanup;
    }

    can_free_remote = 1;

    if (exit_code == 0) {
        status = YMU_INJECT_REMOTE_NULL;
        result_val = 0;
        stage = "LoadLibraryW";
        goto cleanup;
    }

    status = YMU_INJECT_OK;
    result_val = (unsigned long long)exit_code;
    stage = "ok";

cleanup:
    if (h_thread != NULL) {
        CloseHandle(h_thread);
    }
    if (h_proc != NULL && remote_mem != NULL && can_free_remote) {
        VirtualFreeEx(h_proc, remote_mem, 0, MEM_RELEASE);
    }
    if (h_proc != NULL) {
        CloseHandle(h_proc);
    }
    Py_END_ALLOW_THREADS

    PyMem_Free(wide_path);
    return Py_BuildValue("(ikKs)", status, win32_err, result_val, stage);
}

static PyMethodDef ymu_inject_methods[] = {
    {
        "inject_dll",
        ymu_inject_dll,
        METH_VARARGS,
        "Inject a UTF-16 DLL path into a target PID via native Win32 APIs."
    },
    {NULL, NULL, 0, NULL}
};

static struct PyModuleDef ymu_inject_module = {
    PyModuleDef_HEAD_INIT,
    "_ymu_inject",
    "Native Win32 DLL injection extension for YMU.",
    -1,
    ymu_inject_methods
};

PyMODINIT_FUNC PyInit__ymu_inject(void) {
    PyObject *mod = PyModule_Create(&ymu_inject_module);
    if (mod == NULL) {
        return NULL;
    }

    if (PyModule_AddIntConstant(mod, "STATUS_OK", YMU_INJECT_OK) < 0
        || PyModule_AddIntConstant(mod, "STATUS_WIN32_ERROR", YMU_INJECT_WIN32_ERROR) < 0
        || PyModule_AddIntConstant(mod, "STATUS_PARTIAL_WRITE", YMU_INJECT_PARTIAL_WRITE) < 0
        || PyModule_AddIntConstant(mod, "STATUS_TIMEOUT", YMU_INJECT_TIMEOUT) < 0
        || PyModule_AddIntConstant(mod, "STATUS_REMOTE_NULL", YMU_INJECT_REMOTE_NULL) < 0) {
        Py_DECREF(mod);
        return NULL;
    }

    return mod;
}
