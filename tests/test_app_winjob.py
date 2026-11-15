"""spine_app.winjob, checked without Windows: the structure's layout on 64-bit Windows, the
prototypes, and the calls against a stand-in for kernel32 (tests/app_fake_kernel32.py). The real
calls run only on Windows, in the Windows check of the app."""
import ctypes

import pytest

from spine_app import winjob
from tests.app_fake_kernel32 import JOB, WINERROR, FakeKernel32, fake_windows, limit_flags

needs_64_bit = pytest.mark.skipif(ctypes.sizeof(ctypes.c_void_p) != 8,
                                  reason="the layout of 64-bit Windows needs 64-bit pointers")


def test_constants_are_those_of_the_windows_sdk():
    assert winjob.JobObjectExtendedLimitInformation == 9
    assert winjob.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE == 0x2000


@needs_64_bit
def test_extended_limit_information_has_the_layout_of_64_bit_windows():
    # The sizes and offsets of winnt.h for x64: the DWORDs are 4 bytes on every system (not
    # c_ulong, which is 8 on macOS and Linux), SIZE_T and ULONG_PTR as wide as a pointer.
    basic = winjob.JOBOBJECT_BASIC_LIMIT_INFORMATION
    extended = winjob.JOBOBJECT_EXTENDED_LIMIT_INFORMATION
    assert [(name, getattr(basic, name).offset) for name, _ in basic._fields_] == [
        ("PerProcessUserTimeLimit", 0), ("PerJobUserTimeLimit", 8), ("LimitFlags", 16),
        ("MinimumWorkingSetSize", 24), ("MaximumWorkingSetSize", 32), ("ActiveProcessLimit", 40),
        ("Affinity", 48), ("PriorityClass", 56), ("SchedulingClass", 60)]
    assert ctypes.sizeof(basic) == 64
    assert ctypes.sizeof(winjob.IO_COUNTERS) == 48
    assert [(name, getattr(extended, name).offset) for name, _ in extended._fields_] == [
        ("BasicLimitInformation", 0), ("IoInfo", 64), ("ProcessMemoryLimit", 112),
        ("JobMemoryLimit", 120), ("PeakProcessMemoryUsed", 128), ("PeakJobMemoryUsed", 136)]
    assert ctypes.sizeof(extended) == 144


def test_prototypes_pass_handles_as_pointers():
    # Without a restype ctypes takes an int, which would cut a 64-bit handle to 32 bits.
    kernel32 = winjob._declare(FakeKernel32())
    handle, dword = ctypes.c_void_p, ctypes.c_uint32
    assert kernel32.CreateJobObjectW.argtypes == [ctypes.c_void_p, ctypes.c_wchar_p]
    assert kernel32.CreateJobObjectW.restype is handle
    assert kernel32.SetInformationJobObject.argtypes == [handle, ctypes.c_int, ctypes.c_void_p,
                                                         dword]
    assert kernel32.AssignProcessToJobObject.argtypes == [handle, handle]
    assert kernel32.CloseHandle.argtypes == [handle]
    for name in ("SetInformationJobObject", "AssignProcessToJobObject", "CloseHandle"):
        assert getattr(kernel32, name).restype is ctypes.c_int, name     # BOOL


def test_a_job_kills_on_close_and_takes_processes(monkeypatch):
    kernel32 = fake_windows(monkeypatch)
    job = winjob.KillOnCloseJob()
    assert job.handle == JOB
    assert kernel32.calls[0] == ("CreateJobObjectW", (None, None))   # unnamed, not inheritable
    [set_information] = kernel32.args("SetInformationJobObject")
    assert set_information[:2] == (JOB, 9)
    assert limit_flags(set_information) == 0x2000
    job.assign(4242)
    job.assign(4343)
    assert kernel32.args("AssignProcessToJobObject") == [(JOB, 4242), (JOB, 4343)]
    assert "CloseHandle" not in kernel32.names()     # the handle stays open: closing it kills


def test_a_job_that_cannot_be_created_is_an_oserror(monkeypatch):
    kernel32 = fake_windows(monkeypatch, fail=("CreateJobObjectW",))
    with pytest.raises(OSError, match=rf"^CreateJobObjectW failed \(winerror {WINERROR}\)$"):
        winjob.KillOnCloseJob()
    assert kernel32.names() == ["CreateJobObjectW"]


def test_a_job_without_its_limit_is_closed_and_an_oserror(monkeypatch):
    kernel32 = fake_windows(monkeypatch, fail=("SetInformationJobObject",))
    with pytest.raises(OSError,
                       match=rf"^SetInformationJobObject failed \(winerror {WINERROR}\)$"):
        winjob.KillOnCloseJob()
    assert kernel32.names() == ["CreateJobObjectW", "SetInformationJobObject", "CloseHandle"]
    assert kernel32.args("CloseHandle") == [(JOB,)]


def test_a_process_that_cannot_be_assigned_is_an_oserror_and_the_job_stays(monkeypatch):
    kernel32 = fake_windows(monkeypatch, fail=("AssignProcessToJobObject",))
    job = winjob.KillOnCloseJob()
    with pytest.raises(OSError,
                       match=rf"^AssignProcessToJobObject failed \(winerror {WINERROR}\)$"):
        job.assign(4242)
    assert "CloseHandle" not in kernel32.names()
