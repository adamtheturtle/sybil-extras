"""Process-tree operations for timed Windows commands."""

import sys

# This guard surrounds the platform bindings and their consumers.
if sys.platform == "win32":  # pragma: no cover  # pylint: disable=too-complex
    import ctypes
    import ctypes.wintypes
    from collections.abc import Generator
    from contextlib import AbstractContextManager, contextmanager

    _kernel32 = ctypes.WinDLL(name="kernel32", use_last_error=True)
    _ntdll = ctypes.WinDLL(name="ntdll")
    _handle = ctypes.wintypes.HANDLE
    _dword = ctypes.wintypes.DWORD
    _bool = ctypes.wintypes.BOOL

    _kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    _kernel32.CreateJobObjectW.restype = _handle
    _kernel32.OpenProcess.argtypes = [_dword, _bool, _dword]
    _kernel32.OpenProcess.restype = _handle
    _kernel32.AssignProcessToJobObject.argtypes = [_handle, _handle]
    _kernel32.AssignProcessToJobObject.restype = _bool
    _kernel32.TerminateJobObject.argtypes = [_handle, ctypes.c_uint]
    _kernel32.TerminateJobObject.restype = _bool
    _kernel32.CloseHandle.argtypes = [_handle]
    _kernel32.CloseHandle.restype = _bool
    _ntdll.NtResumeProcess.argtypes = [_handle]
    _ntdll.NtResumeProcess.restype = ctypes.c_long

    CREATE_SUSPENDED = 0x00000004

    @contextmanager
    def _managed_handle(*, handle: object) -> Generator[int]:
        """Check and close a handle returned by the Windows API."""
        if not isinstance(handle, int):
            raise ctypes.WinError(code=ctypes.get_last_error())
        try:
            yield handle
        finally:
            if not _kernel32.CloseHandle(handle):
                raise ctypes.WinError(code=ctypes.get_last_error())

    def job_object() -> AbstractContextManager[int]:
        """Keep the job handle open even if the direct child exits."""
        job: object = _kernel32.CreateJobObjectW(None, None)
        return _managed_handle(handle=job)

    def start_in_job(*, job: int, pid: int) -> None:
        """Assign a suspended command to the job before it can spawn."""
        # PROCESS_SET_QUOTA | PROCESS_TERMINATE | PROCESS_SUSPEND_RESUME
        process: object = _kernel32.OpenProcess(0x0901, 0, pid)
        with _managed_handle(handle=process) as handle:
            if not _kernel32.AssignProcessToJobObject(job, handle):
                raise ctypes.WinError(code=ctypes.get_last_error())
            # `Popen` closes the initial thread handle.
            status: object = _ntdll.NtResumeProcess(handle)
            if not isinstance(status, int) or status < 0:
                msg = f"Could not resume command (NTSTATUS {status})."
                raise OSError(msg)

    def terminate_job(*, job: int) -> None:
        """Terminate all job members, even after the leader exits."""
        if not _kernel32.TerminateJobObject(job, 1):
            raise ctypes.WinError(code=ctypes.get_last_error())
