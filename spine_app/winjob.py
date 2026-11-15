"""Windows only: a Job Object that ends the app's children with the app.

On Windows the app can end without its own cleanup: `spine-app --quit` and the Task Manager
terminate its process (TerminateProcess), and a crash ends it as well. The child of a running
job, in a process group of its own, would live on without it (and keep files of the
environment in use, which an update must replace). A Job Object with
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE ends every process in it once its last handle is closed, and
Windows closes the handles of a process when it ends, however it ends. So the Runner makes one
job, puts each child into it right after starting it (the processes the child starts join it
by themselves), and keeps its handle open for the rest of the process: nothing closes it on
purpose. The handle is not inheritable (no security attributes), so no child holds one.

A child is put into the job only once it runs: what it starts in its first moments, before
that, is not in the job (the core starts nothing that early). Putting a process into a second
job, when it is in one already, needs Windows 8 or later.

Standard library only (ctypes). The prototypes and the structure follow winnt.h and are correct
for 64-bit Windows (handles as pointers, DWORD as 4 bytes, SIZE_T and ULONG_PTR as wide as a
pointer). This module is verified only by tests with a stand-in for kernel32
(tests/test_app_winjob.py) until a run on Windows."""
from __future__ import annotations

import ctypes

JobObjectExtendedLimitInformation = 9           # JOBOBJECTINFOCLASS
JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x2000


class JOBOBJECT_BASIC_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),    # LARGE_INTEGER
        ("PerJobUserTimeLimit", ctypes.c_int64),        # LARGE_INTEGER
        ("LimitFlags", ctypes.c_uint32),                # DWORD
        ("MinimumWorkingSetSize", ctypes.c_size_t),     # SIZE_T
        ("MaximumWorkingSetSize", ctypes.c_size_t),     # SIZE_T
        ("ActiveProcessLimit", ctypes.c_uint32),        # DWORD
        ("Affinity", ctypes.c_size_t),                  # ULONG_PTR
        ("PriorityClass", ctypes.c_uint32),             # DWORD
        ("SchedulingClass", ctypes.c_uint32),           # DWORD
    ]


class IO_COUNTERS(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint64) for name in (    # ULONGLONG
        "ReadOperationCount", "WriteOperationCount", "OtherOperationCount",
        "ReadTransferCount", "WriteTransferCount", "OtherTransferCount")]


class JOBOBJECT_EXTENDED_LIMIT_INFORMATION(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", JOBOBJECT_BASIC_LIMIT_INFORMATION),
        ("IoInfo", IO_COUNTERS),
        ("ProcessMemoryLimit", ctypes.c_size_t),        # SIZE_T
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


class KillOnCloseJob:
    """A Job Object with JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE. Its handle is never closed here:
    closing it would end every process in it. A call of kernel32 that fails is an OSError that
    names the call and the Windows error code."""

    def __init__(self) -> None:
        self._kernel32 = kernel32 = _kernel32()
        handle = kernel32.CreateJobObjectW(None, None)
        if not handle:
            raise _error("CreateJobObjectW")
        info = JOBOBJECT_EXTENDED_LIMIT_INFORMATION()
        info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        if not kernel32.SetInformationJobObject(handle, JobObjectExtendedLimitInformation,
                                                ctypes.byref(info), ctypes.sizeof(info)):
            error = _error("SetInformationJobObject")
            kernel32.CloseHandle(handle)            # empty yet: a job without the limit is no use
            raise error
        self.handle = handle

    def assign(self, process_handle: int) -> None:
        """Put the process of `process_handle` (Popen's _handle on Windows) into the job."""
        if not self._kernel32.AssignProcessToJobObject(self.handle, process_handle):
            raise _error("AssignProcessToJobObject")


def _declare(kernel32):
    """`kernel32` with the prototypes of the calls used here: without them ctypes would pass
    and return a C int, which cuts a 64-bit handle to 32 bits."""
    handle, dword, bool_ = ctypes.c_void_p, ctypes.c_uint32, ctypes.c_int
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = handle
    kernel32.SetInformationJobObject.argtypes = [handle, ctypes.c_int, ctypes.c_void_p, dword]
    kernel32.SetInformationJobObject.restype = bool_
    kernel32.AssignProcessToJobObject.argtypes = [handle, handle]
    kernel32.AssignProcessToJobObject.restype = bool_
    kernel32.CloseHandle.argtypes = [handle]
    kernel32.CloseHandle.restype = bool_
    return kernel32


def _kernel32():
    """kernel32, declared (Windows only: ctypes has no WinDLL elsewhere). A WinDLL of its own:
    the prototypes leave those of ctypes.windll.kernel32, which other code may use, alone."""
    return _declare(ctypes.WinDLL("kernel32", use_last_error=True))


def _last_error() -> int:
    """The Windows error code of the last failed call (Windows only)."""
    return ctypes.get_last_error()


def _error(call: str) -> OSError:
    return OSError(f"{call} failed (winerror {_last_error()})")
