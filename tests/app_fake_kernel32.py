"""A stand-in for kernel32 in the tests of spine_app.winjob and of the Runner's Windows path, on
any system: its functions take the prototypes winjob declares (winjob._declare), convert each
argument with them as ctypes does on Windows (an argument the prototype refuses fails here),
record the call and return what kernel32 returns (a failing one: NULL or FALSE)."""
import ctypes

from spine_app import winjob

JOB = 0x7FF0_0000_1234      # the job handle it hands out: above 32 bits, as on 64-bit Windows
WINERROR = 5                # the last error of a failing call (ERROR_ACCESS_DENIED)


class FakeFunction:
    def __init__(self, name: str, calls: list, result) -> None:
        self.name = name
        self.calls = calls
        self.result = result
        self.argtypes = None
        self.restype = None

    def __call__(self, *args):
        assert self.argtypes is not None and self.restype is not None, \
            f"{self.name} is called without a prototype"
        assert len(args) == len(self.argtypes), f"{self.name}{args}"
        for argtype, arg in zip(self.argtypes, args):
            argtype.from_param(arg)
        self.calls.append((self.name, args))
        return self.result


class FakeKernel32:
    """The four functions of kernel32 that winjob calls; those named in `fail` fail."""

    def __init__(self, fail: tuple[str, ...] = ()) -> None:
        self.calls: list[tuple[str, tuple]] = []
        results = {"CreateJobObjectW": (JOB, None), "SetInformationJobObject": (1, 0),
                   "AssignProcessToJobObject": (1, 0), "CloseHandle": (1, 0)}
        for name, (ok, failed) in results.items():
            setattr(self, name, FakeFunction(name, self.calls, failed if name in fail else ok))

    def names(self) -> list[str]:
        return [name for name, _ in self.calls]

    def args(self, name: str) -> list[tuple]:
        return [args for called, args in self.calls if called == name]


def fake_windows(monkeypatch, fail: tuple[str, ...] = ()) -> FakeKernel32:
    """Have winjob use a FakeKernel32 (declared by winjob._declare, as the real one) and its
    last error; the fake, to look at its calls."""
    kernel32 = FakeKernel32(fail)
    monkeypatch.setattr(winjob, "_kernel32", lambda: winjob._declare(kernel32))
    monkeypatch.setattr(winjob, "_last_error", lambda: WINERROR)
    return kernel32


def limit_flags(set_information_args: tuple) -> int:
    """The LimitFlags of the JOBOBJECT_EXTENDED_LIMIT_INFORMATION a SetInformationJobObject call
    got by reference."""
    info = set_information_args[2]._obj
    assert isinstance(info, winjob.JOBOBJECT_EXTENDED_LIMIT_INFORMATION)
    assert set_information_args[3] == ctypes.sizeof(info)
    return info.BasicLimitInformation.LimitFlags
