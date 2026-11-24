"""spine_app.actions: the Runner runs `spine` as a child process (here tests/app_fake_spine.py in
its place), one job at a time, into a buffer and a log file. None of it needs Flask."""
import json
import logging
import os
import signal
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import pytest

from spine.config import load_config
from spine.messages import MESSAGE_LINE, MESSAGES_ENV, Message, parse_line
from spine.runlog import RunLog
from spine_app import actions, winjob
from spine_app.actions import (BUFFER_LINES, LOG_KEEP, ActionError, Busy, Held,
                               NoSource, Progress, Runner, StepProgress, next_progress, one_step,
                               redo_plan, redo_steps, run_spine, update_command, update_plan_for,
                               update_progress)
from tests.app_fake_kernel32 import JOB, WINERROR, fake_windows, limit_flags
from tests.app_helpers import FAKE, TIMEOUT, wait_until



def _finished(job):
    assert job.wait(TIMEOUT), "the job did not end in time"
    return job


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


def _value(job, prefix: str) -> str:
    """The rest of the first buffer line that starts with `prefix`."""
    return next(line[len(prefix):] for line in job.tail(10**6) if line.startswith(prefix))


def _steps(*argvs):
    """A plan that runs the given steps one after the other."""
    pending = list(argvs)
    return lambda job: pending.pop(0) if pending else None


@pytest.fixture
def instance(tmp_path):
    """A spine.toml with db = "spine.db" in tmp_path/inst, and its logs/ folder."""
    home = tmp_path / "inst"
    home.mkdir()
    cfg = home / "spine.toml"
    cfg.write_text('db = "spine.db"\n', encoding="utf-8")
    return cfg


@pytest.fixture
def make_runner(instance):
    """make_runner(scenario, **kw): a Runner on the fake with fake.json = scenario; every runner
    is shut down when the test ends."""
    runners = []

    def make(scenario=None, *, command=(sys.executable, str(FAKE)), config=None):
        if scenario is not None:
            (instance.parent / "fake.json").write_text(json.dumps(scenario), encoding="utf-8")
        runner = Runner(config or instance, instance.parent / "logs", command=command)
        runners.append(runner)
        return runner

    yield make
    for runner in runners:
        runner.shutdown()


def test_child_runs_in_the_config_folder_with_utf8(make_runner, instance):
    job = _finished(make_runner().start("t", _steps(["ingest"])))
    assert _value(job, "cwd ") == str(instance.parent)
    assert _value(job, "PYTHONUTF8=") == "1"
    assert json.loads(_value(job, "argv "))[-3:] == ["ingest", "--config", str(instance)]


def test_output_reaches_buffer_and_log(make_runner, instance):
    job = _finished(make_runner([{"lines": ["hello", "wörld"], "rc": 3}])
                    .start("t", _steps(["run", "--enrich"])))
    assert job.state == "done" and job.rc == 3
    assert [s.rc for s in job.steps] == [3]
    assert job.steps[0].argv == ("run", "--enrich")
    assert {"hello", "wörld"} <= set(job.tail(100))
    assert job.log_path.parent == instance.parent / "logs"
    assert job.log_path.name.startswith("run-") and job.log_path.name.endswith(f"-{job.id}.log")
    log = job.log_path.read_text(encoding="utf-8").splitlines()
    assert log[0] == "$ spine run --enrich"
    assert "hello" in log and "wörld" in log
    assert log[-1] == "rc=3"
    assert job.started_at.endswith("+00:00") and job.finished_at.endswith("+00:00")


def test_one_job_at_a_time(make_runner, instance):
    runner = make_runner([{"wait_for": "go"}])
    job = runner.start("first", _steps(["run"]))
    wait_until(lambda: "waiting" in job.tail(100))
    with pytest.raises(Busy):
        runner.start("second", _steps(["run"]))
    assert runner.current() is job
    (instance.parent / "go").touch()
    _finished(job)
    second = _finished(runner.start("second", _steps(["ingest"])))
    assert runner.current() is second and second.id == job.id + 1


def test_a_hold_refuses_job_starts_and_other_holds_until_it_ends(make_runner):
    runner = make_runner()
    with runner.hold("backup"):
        with pytest.raises(Held, match="backup"):
            runner.start("t", _steps(["run"]))
        with pytest.raises(Held, match="backup"):
            with runner.hold("summary"):
                pass
        # A hold is no job: the run panel and the quit page show none.
        assert not runner.busy and runner.current() is None
    _finished(runner.start("t", _steps(["ingest"])))


def test_a_hold_ends_with_an_exception_too(make_runner):
    runner = make_runner()
    with pytest.raises(RuntimeError):
        with runner.hold("backup"):
            raise RuntimeError("the action failed")
    with runner.hold("again"):
        pass
    _finished(runner.start("t", _steps(["ingest"])))


def test_a_running_job_refuses_a_hold(make_runner, instance):
    runner = make_runner([{"wait_for": "go"}])
    job = runner.start("first", _steps(["run"]))
    wait_until(lambda: "waiting" in job.tail(100))
    with pytest.raises(Busy, match="a job is running: first") as refused:
        with runner.hold("backup"):
            pytest.fail("the hold's block ran beside a job")
    assert not isinstance(refused.value, Held)
    (instance.parent / "go").touch()
    _finished(job)
    with runner.hold("backup"):     # the refused hold left nothing behind
        pass


def test_plan_runs_steps_until_none(make_runner):
    seen = []

    def plan(job):
        seen.append(len(job.steps))
        return ["run", "--limit", str(len(job.steps))] if len(job.steps) < 3 else None

    job = _finished(make_runner([{"rc": 0}, {"rc": 1}, {"rc": 0}]).start("t", plan))
    assert seen == [0, 1, 2, 3]
    assert [s.argv for s in job.steps] == [("run", "--limit", "0"), ("run", "--limit", "1"),
                                          ("run", "--limit", "2")]
    assert [s.rc for s in job.steps] == [0, 1, 0]
    assert job.state == "done" and job.rc == 1


def test_a_note_of_the_plan_goes_between_the_steps(make_runner):
    # A line of the app itself, between two steps: in the buffer and in the log file in its
    # place, which the next step's lines do not write over.
    def plan(job):
        if len(job.steps) == 1:
            job.note("spine-app: wrote it")
        return ["run"] if len(job.steps) < 2 else None

    job = _finished(make_runner([{"lines": ["first"]}, {"lines": ["second"]}]).start("t", plan))
    expected = ["first", "rc=0", "spine-app: wrote it", "$ spine run", "argv"]
    log = job.log_path.read_text(encoding="utf-8").splitlines()
    for lines in (job.tail(100), log):
        start = lines.index("first")
        assert [line[:4] if line.startswith("argv") else line
                for line in lines[start:start + 5]] == expected
        assert lines[-1] == "rc=0" and "second" in lines


def test_job_names_the_running_step(make_runner, instance):
    runner = make_runner([{"wait_for": "go"}])
    job = runner.start("t", _steps(["run", "--enrich"]))
    wait_until(lambda: "waiting" in job.tail(100))
    assert job.step_argv == ("run", "--enrich")
    (instance.parent / "go").touch()
    _finished(job)
    assert job.step_argv is None


def test_cancel_terminates_the_child(make_runner):
    runner = make_runner([{"sleep": 60}])
    job = runner.start("t", _steps(["run"], ["run"]))
    wait_until(lambda: any(line.startswith("pid ") for line in job.tail(100)))
    pid = int(_value(job, "pid "))
    runner.cancel()
    _finished(job)
    assert not _alive(pid)
    assert job.state == "cancelled" and job.rc is None
    assert [s.rc for s in job.steps] == [None]           # no further step
    assert job.log_path.read_text(encoding="utf-8").splitlines()[-1] == "cancelled"


@pytest.mark.skipif(sys.platform == "win32", reason="process groups are POSIX")
def test_cancel_also_ends_grandchildren(make_runner):
    runner = make_runner([{"grandchild": True, "sleep": 60}])
    job = runner.start("t", _steps(["wiki", "init"]))
    wait_until(lambda: any(line.startswith("grandchild ") for line in job.tail(100)))
    grandchild = int(_value(job, "grandchild "))
    runner.cancel()
    _finished(job)
    wait_until(lambda: not _alive(grandchild))          # reaped by init once it is dead
    assert job.state == "cancelled"


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM is POSIX")
def test_cancel_kills_a_child_that_ignores_terminate(make_runner, monkeypatch):
    monkeypatch.setattr(actions, "STOP_GRACE", 0.2)
    runner = make_runner([{"ignore_term": True, "lines": ["ignoring"], "sleep": 60}])
    job = runner.start("t", _steps(["run"]))
    wait_until(lambda: "ignoring" in job.tail(100))
    runner.cancel()
    _finished(job)
    assert job.state == "cancelled" and job.steps[0].rc is None


@pytest.mark.skipif(sys.platform == "win32", reason="SIGTERM is POSIX")
def test_cancel_kills_a_child_that_ended_its_output_but_ignores_terminate(make_runner, instance,
                                                                          monkeypatch):
    # Its output has ended, yet it lives on, and the worker waits for it: it is killed as well.
    monkeypatch.setattr(actions, "STOP_GRACE", 0.2)
    runner = make_runner([{"ignore_term": True, "close_output": "closed", "sleep": 60}])
    job = runner.start("t", _steps(["run"]))
    wait_until(lambda: (instance.parent / "closed").exists())
    wait_until(lambda: any(line.startswith("pid ") for line in job.tail(100)))
    pid = int(_value(job, "pid "))
    try:
        # Deterministic: the worker has read the end of the output before the cancel.
        wait_until(lambda: job._exited is not None and job._exited.is_set())
        runner.cancel()
        assert job.wait(5), "the job did not end: the child was not killed"
        assert job.state == "cancelled" and job.steps[0].rc is None
        assert not _alive(pid)
    finally:
        if _alive(pid):
            os.kill(pid, signal.SIGKILL)


def test_cancel_leaves_a_restore_running(make_runner, instance):
    """A job started with cancellable=False (a restore: a child killed mid-swap could leave no
    database) is not signalled by cancel(): its child runs on and the job ends done."""
    runner = make_runner([{"wait_for": "go"}])
    job = runner.start("restore", _steps(["restore", "b.zip", "--yes"]), cancellable=False)
    assert not job.cancellable
    wait_until(lambda: "waiting" in job.tail(100))
    pid = int(_value(job, "pid "))
    runner.cancel()
    assert job.state == "running" and not job.wait(0.3) and _alive(pid)
    (instance.parent / "go").touch()
    _finished(job)
    assert job.state == "done" and job.rc == 0
    assert [s.rc for s in job.steps] == [0]


def test_shutdown_waits_for_a_restore_to_end(make_runner, monkeypatch):
    """At the app's end a job that cannot be cancelled (a restore, which ignores SIGTERM and
    takes seconds) is waited for without a time limit and never signalled: on Windows the
    Runner's Job Object would kill it mid-swap once the app's process ends."""
    signalled = []
    monkeypatch.setattr(actions, "_signal", lambda proc, *, kill: signalled.append(kill))
    # The time limit of a cancellable job's wait shrinks to 0.2 s, well below the child's sleep.
    monkeypatch.setattr(actions, "STOP_GRACE", -4.8)
    runner = make_runner([{"sleep": 1.5}])
    job = runner.start("restore", _steps(["restore", "b.zip", "--yes"]), cancellable=False)
    wait_until(lambda: any(line.startswith("pid ") for line in job.tail(100)))
    runner.shutdown()
    assert job.wait(0), "shutdown returned before the restore ended"
    assert job.state == "done" and job.rc == 0
    assert signalled == []


class _HandlePopen(subprocess.Popen):
    """Popen with the attribute that Popen has on Windows only, _handle (the process handle):
    here a number made from the pid, so that a test can tell the children apart."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._handle = 50_000 + self.pid


@pytest.fixture
def windows_job(monkeypatch, caplog):
    """windows_job(fail=…, handles=True): the Runner's Windows path for the Job Object on any
    system, on a FakeKernel32 whose functions named in `fail` fail, and (with `handles`)
    children whose Popen has a _handle; the fake, to look at its calls. The children start as
    on POSIX."""
    caplog.set_level(logging.WARNING, logger="spine_app.actions")

    def make(fail=(), handles=True):
        kernel32 = fake_windows(monkeypatch, fail)
        monkeypatch.setattr(actions, "_JOB_OBJECT", True)
        if handles:
            monkeypatch.setattr(actions.subprocess, "Popen", _HandlePopen)
        return kernel32

    return make


def _pids(job) -> list[int]:
    """The pids the fake children printed, in order."""
    return [int(line.removeprefix("pid ")) for line in job.tail(10**6) if line.startswith("pid ")]


def _warnings(caplog) -> list[str]:
    return [r.getMessage() for r in caplog.records
            if r.name == "spine_app.actions" and r.levelno >= logging.WARNING]


def test_on_windows_every_child_goes_into_the_runners_job_object(make_runner, windows_job,
                                                                 caplog):
    # The job dies with the app however the app ends (--quit, the Task Manager): Windows closes
    # the job's handle with the app, and KILL_ON_JOB_CLOSE ends every process in it.
    kernel32 = windows_job()
    runner = make_runner([{"rc": 0}, {"rc": 1}, {"rc": 0}])
    job = _finished(runner.start("t", _steps(["run"], ["ingest"])))
    assert job.state == "done" and job.rc == 1
    assert kernel32.names()[:2] == ["CreateJobObjectW", "SetInformationJobObject"]
    [set_information] = kernel32.args("SetInformationJobObject")
    assert limit_flags(set_information) == 0x2000
    second = _finished(runner.start("t", _steps(["run"])))
    pids = _pids(job) + _pids(second)
    assert len(pids) == 3
    # One job per Runner, kept open across its jobs; each child in it with its own handle.
    assert kernel32.names().count("CreateJobObjectW") == 1
    assert kernel32.args("AssignProcessToJobObject") == [(JOB, 50_000 + pid) for pid in pids]
    assert "CloseHandle" not in kernel32.names()
    assert _warnings(caplog) == []


@pytest.mark.parametrize("fail", ["CreateJobObjectW", "SetInformationJobObject",
                                  "AssignProcessToJobObject"])
def test_on_windows_a_failing_job_object_is_a_warning_and_the_run_goes_on(make_runner,
                                                                          windows_job, caplog,
                                                                          fail):
    kernel32 = windows_job(fail=(fail,))
    job = _finished(make_runner([{"lines": ["hello"], "rc": 0}])
                    .start("t", _steps(["run"], ["run"])))
    assert job.state == "done" and job.rc == 0 and [s.rc for s in job.steps] == [0, 0]
    assert "hello" in job.tail(100)
    warnings = _warnings(caplog)
    assert warnings and all(f"{fail} failed (winerror {WINERROR})" in w for w in warnings)
    # A job that cannot be made is not tried again; a child that cannot join it is told each.
    assert kernel32.names().count("CreateJobObjectW") == 1
    assert len(warnings) == (2 if fail == "AssignProcessToJobObject" else 1)


@pytest.mark.parametrize("broken", ["no kernel32", "no process handle"])
def test_on_windows_any_other_error_of_the_job_object_is_a_warning(make_runner, windows_job,
                                                                   monkeypatch, caplog, broken):
    windows_job(handles=broken != "no process handle")
    if broken == "no kernel32":
        def missing():
            raise AttributeError("function 'CreateJobObjectW' not found")

        monkeypatch.setattr(winjob, "_kernel32", missing)
    job = _finished(make_runner([{"rc": 3}]).start("t", _steps(["run"])))
    assert job.state == "done" and job.rc == 3
    [warning] = _warnings(caplog)
    assert ("CreateJobObjectW" if broken == "no kernel32" else "_handle") in warning


@pytest.mark.skipif(sys.platform == "win32", reason="the POSIX path")
def test_on_posix_no_job_object_is_made(make_runner, monkeypatch, caplog):
    assert actions._JOB_OBJECT is False
    made = []
    monkeypatch.setattr(winjob, "KillOnCloseJob", lambda: made.append("job"))
    monkeypatch.setattr(winjob, "_kernel32", lambda: made.append("kernel32"))
    job = _finished(make_runner().start("t", _steps(["run"])))
    assert job.state == "done" and job.rc == 0
    assert made == []
    assert _warnings(caplog) == []


def test_a_relative_config_path_is_resolved(make_runner, instance, monkeypatch):
    # The child runs in the config's folder, so a relative --config would point below it.
    monkeypatch.chdir(instance.parent.parent)
    relative = Path(instance.parent.name) / instance.name
    job = _finished(make_runner(config=relative).start("t", _steps(["ingest"])))
    assert _value(job, "cwd ") == str(instance.parent)
    assert json.loads(_value(job, "argv "))[-3:] == ["ingest", "--config", str(instance)]


def _start_update(runner: Runner, config: Path, batch: int):
    """"Jetzt aktualisieren" as the overview starts it."""
    return runner.start("Update now", update_plan_for(config, batch))

def test_update_plan_for_names_a_relative_config_by_its_full_path(make_runner, instance,
                                                                  monkeypatch):
    monkeypatch.chdir(instance.parent.parent)
    instance.write_bytes(b'db = "\xc4.db"\n')
    with pytest.raises(ActionError) as exc:
        _start_update(make_runner(), Path(instance.parent.name) / instance.name, 25)
    assert str(exc.value) == f"{instance} is not UTF-8 text"


def test_cancel_without_a_job_does_nothing(make_runner):
    runner = make_runner()
    runner.cancel()
    assert runner.current() is None
    runner.shutdown()


def test_step_gets_its_run_record(make_runner, instance):
    db = instance.parent / "spine.db"
    scenario = [{"run": {"command": "ingest", "details": {"n_new": 1}}},
                {"run": {"command": "run", "details": {"enrich": {"n_left": 0}}}}]
    job = _finished(make_runner(scenario).start("t", _steps(["ingest"], ["run", "--enrich"])))
    assert [s.run.command for s in job.steps] == ["ingest", "run"]
    assert job.steps[0].run.details == {"n_new": 1}
    assert job.steps[1].run.details == {"enrich": {"n_left": 0}}
    assert job.steps[1].run.run_id > job.steps[0].run.run_id
    # A later job does not take an older record: no new run, no record.
    (instance.parent / "fake.json").write_text(json.dumps([{}]), encoding="utf-8")
    (instance.parent / "fake.count").unlink()
    job = _finished(make_runner().start("t", _steps(["run"])))
    assert job.steps[0].run is None
    # A run of another command is not the step's.
    (instance.parent / "fake.json").write_text(json.dumps([{"run": {"command": "sync"}}]),
                                               encoding="utf-8")
    (instance.parent / "fake.count").unlink()
    job = _finished(make_runner().start("t", _steps(["run"])))
    assert job.steps[0].run is None
    with closing(RunLog(db, readonly=True)) as runs:
        assert runs.last(1)[0].command == "sync"


def test_step_without_ssot_has_no_run_record(make_runner, instance):
    job = _finished(make_runner().start("t", _steps(["run"])))
    assert job.state == "done" and job.steps[0].run is None
    assert not (instance.parent / "spine.db").exists()      # the runner never creates it


def test_step_with_a_db_without_runs_table_or_a_broken_config(make_runner, instance):
    import sqlite3
    with closing(sqlite3.connect(instance.parent / "spine.db")) as con:
        con.execute("CREATE TABLE other (x)")
    job = _finished(make_runner().start("t", _steps(["run"])))
    assert job.state == "done" and job.steps[0].run is None
    instance.write_text("db = [broken\n", encoding="utf-8")
    job = _finished(make_runner([{"rc": 0}]).start("t", _steps(["run"])))
    assert job.state == "done" and job.steps[0].run is None


def test_undecodable_and_long_output(make_runner):
    job = _finished(make_runner([{"raw_hex": "fffe0a", "repeat": 5000}])
                    .start("t", _steps(["run"])))
    assert job.state == "done" and job.rc == 0
    assert len(job.tail(10**6)) == BUFFER_LINES
    assert job.tail(1) == ["rc=0"]
    log = job.log_path.read_text(encoding="utf-8").splitlines()
    assert "��" in log
    assert [line for line in log if line.startswith("line ")] == \
        [f"line {i}" for i in range(5000)]


def test_missing_program_is_a_failed_step(make_runner):
    job = _finished(make_runner(command=("/nonexistent",)).start("t", lambda job: ["run"]))
    assert job.state == "done" and job.rc == 2
    assert [(s.argv, s.rc, s.run) for s in job.steps] == [(("run",), 2, None)]
    assert any("/nonexistent" in line for line in job.tail(100))


# --- run_spine: one short command, waited for in the request ---

def _run_fake(instance, scenario, argv=("wiki", "edit", "x"), config=None, **kw):
    """run_spine on the fake with fake.json = scenario, for `config` (default: `instance`)."""
    (instance.parent / "fake.json").write_text(json.dumps(scenario), encoding="utf-8")
    return run_spine(config or instance, argv, command=(sys.executable, str(FAKE)), **kw)


def test_run_spine_gives_rc_and_output_of_the_child(instance):
    rc, output, messages = _run_fake(instance, [{"lines": ["wiki edit: x written"], "rc": 3}])
    assert rc == 3 and messages == []
    lines = output.splitlines()
    assert json.loads(lines[0].removeprefix("argv "))[-5:] == [
        "wiki", "edit", "x", "--config", str(instance)]
    assert f"cwd {instance.parent}" in lines and "PYTHONUTF8=1" in lines
    assert "wiki edit: x written" in lines


def _stdin(output: str) -> str:
    """What the fake (echo_stdin) read from its stdin, byte for byte."""
    [line] = [line for line in output.splitlines() if line.startswith("stdin ")]
    return json.loads(line.removeprefix("stdin "))


def test_run_spine_gives_the_child_its_stdin_as_utf8(instance):
    rc, output, _ = _run_fake(instance, [{"echo_stdin": True}],
                              stdin="Grüße: äöü ß\nzweite Zeile")
    assert rc == 0
    assert _stdin(output) == "Grüße: äöü ß\nzweite Zeile"


def test_run_spine_gives_the_child_crlf_as_lf(instance):
    # A browser sends a field's text with CRLF; on Windows the text pipe would make each of
    # them CR CR LF, two line ends for the child.
    rc, output, _ = _run_fake(instance, [{"echo_stdin": True}],
                              stdin="eins\r\nzwei\r\n\r\ndrei")
    assert rc == 0
    assert _stdin(output) == "eins\nzwei\n\ndrei"


def test_run_spine_names_a_relative_config_by_its_full_path(instance, monkeypatch):
    # The child runs in the config's folder, so a relative --config would point below it.
    monkeypatch.chdir(instance.parent.parent)
    rc, output, _ = _run_fake(instance, [{}], argv=("check",),
                              config=Path(instance.parent.name) / instance.name)
    assert rc == 0
    assert f"cwd {instance.parent}" in output.splitlines()
    assert json.loads(output.splitlines()[0].removeprefix("argv "))[-2:] == [
        "--config", str(instance)]


def test_run_spine_that_takes_too_long_is_rc_2(instance):
    started = time.monotonic()
    assert _run_fake(instance, [{"sleep": 10}], timeout=0.5) == (
        2, "spine did not answer within 0.5 s", [])
    assert time.monotonic() - started < 5


def test_run_spine_without_its_program_is_rc_2(instance):
    rc, output, messages = run_spine(instance, ("check",), command=("/nonexistent",))
    assert rc == 2 and output.startswith("cannot start /nonexistent: ") and messages == []


def test_run_spine_gives_the_messages_apart(instance):
    # The child gets SPINE_MESSAGES=json; its message lines are messages, not output. A line
    # with a line separator in its JSON (ensure_ascii=False) stays one line; a broken one is
    # output.
    odd = Message("wiki.no_working_copy", {"path": "/w\u2028x"})
    rc, output, messages = _run_fake(instance, [{
        "env": MESSAGES_ENV,
        "lines": [*CUT_LINES, odd.json_line(), "after", MESSAGE_LINE + "{"]}])
    assert rc == 0 and messages == [CUT, odd]
    lines = output.split("\n")
    assert f"{MESSAGES_ENV}=json" in lines
    assert lines[-4:] == [CUT_LINES[1], "after", MESSAGE_LINE + "{", ""]


def test_a_failing_plan_ends_the_job(make_runner):
    def plan(job):
        raise RuntimeError("boom")

    job = _finished(make_runner().start("t", plan))
    assert job.state == "done" and job.rc == 2 and job.steps == []
    assert any("boom" in line for line in job.tail(100))


def test_old_logs_are_pruned(make_runner, instance):
    logs = instance.parent / "logs"
    logs.mkdir()
    old = [logs / f"run-20260101-0000{i:02d}-1.log" for i in range(LOG_KEEP + 5)]
    for path in old:
        path.write_text("old\n", encoding="utf-8")
    other = logs / "app.log"
    other.write_text("kept\n", encoding="utf-8")
    job = _finished(make_runner().start("t", _steps(["run"])))
    kept = sorted(logs.glob("run-*.log"))
    assert len(kept) == LOG_KEEP
    assert job.log_path in kept
    assert set(kept) - {job.log_path} == set(old[-(LOG_KEEP - 1):])
    assert other.exists()


def test_tail(make_runner):
    job = _finished(make_runner([{"lines": ["a", "b", "c"]}]).start("t", _steps(["run"])))
    assert job.tail(2) == ["c", "rc=0"]
    assert job.tail(0) == []


# --- the running step's progress: its last section line and the last counter after it ---

def test_next_progress_follows_sections_and_counters():
    p = StepProgress()
    p = next_progress(p, "--- enrich ---")
    assert p == StepProgress("enrich", None, None)
    p = next_progress(p, "[12/100] doc-a -> enriched parts=1 repairs=0 in=1 out=1 s=0")
    assert p == StepProgress("enrich", 12, 100)
    p = next_progress(p, "[13/100] doc-b -> FAILED: HTTP 500")
    assert p == StepProgress("enrich", 13, 100)
    p = next_progress(p, "total=100 enriched=99 skipped=0 failed=1 left=0")
    assert p == StepProgress("enrich", 13, 100)          # other lines change nothing
    p = next_progress(p, "--- sink: my_wiki ---")
    assert p == StepProgress("sink: my_wiki", None, None)  # a section clears the counter
    p = next_progress(p, "[1/200] doc-a -> 3 items")
    assert p == StepProgress("sink: my_wiki", 1, 200)
    p = next_progress(p, "---  enrich  ---")
    assert p == StepProgress("enrich", None, None)       # the text without spaces around it


def test_next_progress_ignores_lines_that_only_look_like_counters():
    p = StepProgress("sync", 3, 7)
    for line in ("  [claude-code] /x/y.jsonl: new=1 skipped=0",
                 'argv ["run", "--config", "/x/spine.toml"]',
                 "[0/0] doc-a -> 0 items",
                 "[1/" + "9" * 5000 + "] doc-a -> 1 items",   # more digits than int() reads
                 "  --- not a section ---",
                 "--- ---",
                 "---   ---"):                  # a blank text is no section
        assert next_progress(p, line) == p


def test_a_job_tracks_its_running_step(make_runner, instance):
    runner = make_runner([{"lines": ["--- sync ---", "[2/5] a -> 1 items"], "wait_for": "go"}])
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    assert job.step_progress == StepProgress("sync", 2, 5)
    (instance.parent / "go").touch()
    _finished(job)


def test_a_new_step_starts_its_progress_afresh(make_runner, instance):
    runner = make_runner([{"lines": ["--- enrich ---", "[25/25] a -> enriched x"]},
                          {"wait_for": "go"}])
    job = runner.start("t", lambda job: None if len(job.steps) >= 2 else ["run"])
    wait_until(lambda: "waiting" in job.tail(100))      # only the second step waits
    assert len(job.steps) == 1
    assert job.step_progress == StepProgress()
    (instance.parent / "go").touch()
    _finished(job)


def test_progress_survives_lines_the_buffer_dropped(make_runner, instance):
    # A section of many chats pushes its section line out of the buffer: the progress follows
    # each line as it comes, not the buffer afterwards.
    runner = make_runner([{"lines": ["--- sink: wiki ---", "[1/3] a -> 1 items"],
                           "repeat": BUFFER_LINES + 100, "wait_for": "go"}])
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    tail = job.tail(BUFFER_LINES)
    assert "--- sink: wiki ---" not in tail and "[1/3] a -> 1 items" not in tail
    assert job.step_progress == StepProgress("sink: wiki", 1, 3)
    (instance.parent / "go").touch()
    _finished(job)


# --- the core's coded messages: apart from the output (spine.messages) ---

CUT = Message("enrich.answer_cut", {"limit": " (8192)"})
NO_COPY = Message("wiki.no_working_copy", {"path": "/w"})
CUT_LINES = [CUT.json_line(), "[2/3] a -> FAILED: " + CUT.text]


def _no_message_line(lines) -> bool:
    return not any(MESSAGE_LINE in line for line in lines)


def test_the_child_gets_messages_as_json(make_runner):
    job = _finished(make_runner([{"env": MESSAGES_ENV}]).start("t", _steps(["run"])))
    assert _value(job, f"{MESSAGES_ENV}=") == "json"


def test_message_lines_go_to_the_jobs_messages(make_runner):
    job = _finished(make_runner([{"lines": ["before", *CUT_LINES, NO_COPY.json_line(),
                                            "sink 'w': " + NO_COPY.text, CUT.json_line()]}])
                    .start("t", _steps(["run"])))
    assert job.messages == [CUT, NO_COPY]                # the second CUT is the same one
    assert job.tail(4) == ["before", CUT_LINES[1], "sink 'w': " + NO_COPY.text, "rc=0"]


@pytest.mark.parametrize("end", ["done", "cancel"])
def test_message_line_never_shown(make_runner, instance, end):
    # Not in the buffer the panel shows, nor in the log file: also when the job is cancelled
    # after them.
    runner = make_runner([{"lines": CUT_LINES, "wait_for": "go"}])
    job = runner.start("t", lambda job: ["run"] if len(job.steps) < 2 else None)
    wait_until(lambda: "waiting" in job.tail(100))
    if end == "cancel":
        runner.cancel()
    else:
        (instance.parent / "go").touch()
    _finished(job)
    assert CUT in job.messages
    assert _no_message_line(job.tail(BUFFER_LINES))
    assert _no_message_line(job.log_path.read_text(encoding="utf-8").splitlines())
    assert CUT_LINES[1] in job.tail(BUFFER_LINES)


def test_broken_message_line_is_shown_as_text(make_runner):
    broken = [MESSAGE_LINE + "{", MESSAGE_LINE + '{"code": 1, "params": {}}', MESSAGE_LINE]
    job = _finished(make_runner([{"lines": broken}]).start("t", _steps(["run"])))
    assert job.messages == []
    assert job.tail(4) == [*broken, "rc=0"]
    assert job.log_path.read_text(encoding="utf-8").splitlines()[-4:] == [*broken, "rc=0"]


def test_progress_ignores_message_lines(make_runner, instance, monkeypatch):
    # A message line never reaches the progress (next_progress sees only output lines), so no
    # form of the core's lines can ever reset or move the counter; a broken one is output.
    seen = []

    def progress(state, line):
        seen.append(line)
        return next_progress(state, line)

    monkeypatch.setattr(actions, "next_progress", progress)
    runner = make_runner([{"lines": ["--- enrich ---", "[1/3] a -> enriched x", *CUT_LINES,
                                     CUT.json_line(), MESSAGE_LINE + "{"],
                           "wait_for": "go"}])
    job = runner.start("t", one_step(("run",)))
    wait_until(lambda: "waiting" in job.tail(100))
    assert job.step_progress == StepProgress("enrich", 2, 3)
    assert MESSAGE_LINE + "{" in seen and not [line for line in seen if parse_line(line)]
    (instance.parent / "go").touch()
    _finished(job)


def test_a_message_is_kept_once(make_runner):
    # The hints need each message once: a run of a thousand cut-off chats keeps one.
    job = _finished(make_runner([{"lines": [CUT.json_line(), NO_COPY.json_line()] * 50}])
                    .start("t", _steps(["run"])))
    assert job.messages == [CUT, NO_COPY]


def test_messages_are_capped(make_runner, monkeypatch):
    monkeypatch.setattr(actions, "BUFFER_LINES", 3)
    lines = [Message("wiki.no_working_copy", {"path": f"/w{i}"}).json_line() for i in range(5)]
    job = _finished(make_runner([{"lines": lines}]).start("t", _steps(["run"])))
    assert [message.params["path"] for message in job.messages] == ["/w0", "/w1", "/w2"]


def test_a_note_is_kept_by_its_name(make_runner):
    # The app's own lines (Job.note): the run panel's hints know them by the note, not by text.
    def plan(job):
        if job.steps:
            job.note("spine-app: could not: ", "a reason")
            job.note("spine-app: done")
            return None
        return ["run"]

    job = _finished(make_runner([{}]).start("t", plan))
    assert job.notes == ["spine-app: could not: ", "spine-app: done"]
    assert job.tail(2) == ["spine-app: could not: a reason", "spine-app: done"]


# --- "Jetzt aktualisieren": one run --enrich --limit N per click ---

PORTION = ("run", "--enrich", "--limit", "25")


def _update_config(cfg: Path, *, enrich: bool = True, sinks: bool = True,
                   knowledge: bool = True) -> Path:
    """Write a spine.toml with db = "spine.db" and, as asked, a [[knowledge]] source, a
    [[sink]] and [enrich]."""
    text = 'db = "spine.db"\n'
    if knowledge:
        text += '[[knowledge]]\npath = "knowledge/claude-chat"\nformat = "claude-chat"\n'
    if sinks:
        text += ('[[sink]]\nname = "h"\nprovider = "hindsight"\n'
                 'base_url = "http://h:1"\nbank = "b"\n')
    if enrich:
        text += '[enrich]\nbase_url = "http://x"\nmodel = "m"\nareas = "areas.txt"\n'
    cfg.write_text(text, encoding="utf-8")
    return cfg


def _portion(n_enriched: int, n_left: int, failed=(), **entry) -> dict:
    """A fake call that writes a `run` record whose enrich summary has these counts and these
    failed chats (as the core records them: [document_id, reason])."""
    enrich = {"n_enriched": n_enriched, "n_left": n_left,
              "failed": [[document_id, "HTTP 500"] for document_id in failed]}
    return {"run": {"command": "run", "details": {"enrich": enrich}}, **entry}


def test_update_runs_one_portion_however_many_chats_are_left(make_runner, instance):
    # One click, one portion: the chats past --limit wait for the next click, whose approvals
    # the user paces that way.
    runner = make_runner([_portion(25, 50, failed=["A"]), _portion(25, 25)])
    job = _finished(_start_update(runner, _update_config(instance), 25))
    assert job.title == "Update now"
    assert job.state == "done" and job.rc == 0
    assert [s.argv for s in job.steps] == [PORTION]
    assert json.loads(_value(job, "argv "))[:5] == [*PORTION, "--config"]   # no --skip
    assert update_progress(job) == Progress(enriched=25, left=50, failed=1, batch=25,
                                            failures=(("A", "HTTP 500"),))


def test_update_with_failures_is_one_portion_too(make_runner, instance):
    runner = make_runner([_portion(24, 1, failed=["A"], rc=2), _portion(1, 0)])
    job = _finished(_start_update(runner, _update_config(instance), 25))
    assert [(s.argv, s.rc) for s in job.steps] == [(PORTION, 2)]
    assert job.state == "done" and job.rc == 2
    assert update_progress(job) == Progress(enriched=24, left=1, failed=1, batch=25,
                                            failures=(("A", "HTTP 500"),))


def test_update_that_failed_before_enriching_has_no_progress(make_runner, instance):
    runner = make_runner([{"run": {"command": "run", "details": {}}, "rc": 2}, _portion(25, 0)])
    job = _finished(_start_update(runner, _update_config(instance), 25))
    assert [s.argv for s in job.steps] == [PORTION]
    assert job.steps[0].run.details == {}
    assert job.state == "done" and job.rc == 2
    assert update_progress(job) is None


def test_update_without_enrich_is_one_run(make_runner, instance):
    runner = make_runner([{"run": {"command": "run", "details": {}}}, _portion(25, 0)])
    job = _finished(_start_update(runner, _update_config(instance, enrich=False), 25))
    assert [s.argv for s in job.steps] == [("run",)]
    assert job.state == "done" and job.rc == 0
    assert update_progress(job) is None


def test_update_without_sinks_is_ingest(make_runner, instance):
    runner = make_runner([{"run": {"command": "ingest", "details": {}}}, _portion(25, 0)])
    job = _finished(_start_update(runner, _update_config(instance, sinks=False), 25))
    assert [s.argv for s in job.steps] == [("ingest",)]
    assert json.loads(_value(job, "argv ")) == ["ingest", "--config", str(instance)]
    assert job.state == "done" and job.rc == 0


def test_progress_total_counts_the_failed_chats():
    """y of "x von y Chats zusammengefasst, …": enriched + left + failed."""
    assert Progress(enriched=0, left=0, failed=1).total == 1
    assert Progress(enriched=72, left=3, failed=2).total == 77


def test_update_progress_reads_the_first_step_only():
    """The step of "Jetzt aktualisieren"; a job whose first step is no `run` (a check, a
    restore) has none."""
    def step(argv, details):
        return actions.Step(argv=argv, rc=0, run=type("R", (), {"details": details})())

    summary = {"enrich": {"n_enriched": 2, "n_left": 1, "failed": [["B", "q"], ["B", "r"]]}}
    job = type("J", (), {"steps": [step(PORTION, summary)]})()
    assert update_progress(job) == Progress(enriched=2, left=1, failed=1, batch=25,
                                            failures=(("B", "r"),))      # B once, its last reason
    # Without --limit (or a value that is no number) the step names no batch.
    plain = type("J", (), {"steps": [step(("run", "--enrich"), summary)]})()
    assert update_progress(plain).batch is None
    odd = type("J", (), {"steps": [step(("run", "--enrich", "--limit", "x"), summary)]})()
    assert update_progress(odd).batch is None
    check = type("J", (), {"steps": [step(("check", "--enrich"), summary)]})()
    assert update_progress(check) is None
    assert update_progress(type("J", (), {"steps": []})()) is None


@pytest.mark.parametrize("enrich", [
    {"n_enriched": "5", "n_left": "3", "failed": "AB"},
    {"n_enriched": True, "n_left": True, "failed": [["A"], 5, None, [["x"], "r"], [1, "r"]]},
    {"n_enriched": 2.5, "n_left": None, "failed": {"A": "r"}},
    {"n_enriched": [1], "n_left": {"a": 1}, "failed": [("A", "r", "extra")]},
])
def test_malformed_enrich_summaries_count_as_absent(enrich):
    """A run record is read from the SSOT: values the core never writes are absent, never an
    error (the page reads them on every load)."""
    record = type("R", (), {"details": {"enrich": enrich}})()
    job = type("J", (), {"steps": [actions.Step(argv=PORTION, rc=0, run=record)]})()
    progress = update_progress(job)
    assert progress == Progress(enriched=0, left=0, failed=0, batch=25)
    assert progress.failures == () and progress.failed == 0


def test_update_progress_gives_a_failure_its_codes_back():
    """A reason the run kept with its codes (details["messages"], recorded_text) comes back as
    a CodedText, which the panel shows in the page's language."""
    from spine.messages import CodedText
    messages = {"boom": [{"code": "enrich.answer_cut", "params": {}}]}
    details = {"enrich": {"n_enriched": 0, "n_left": 0, "failed": [["A", "boom"]]},
               "messages": messages}
    record = type("R", (), {"details": details})()
    job = type("J", (), {"steps": [actions.Step(argv=PORTION, rc=2, run=record)]})()
    (doc, reason), = update_progress(job).failures
    assert doc == "A" and reason == "boom" and isinstance(reason, CodedText)


def test_update_command():
    """The step of "Jetzt aktualisieren": what the page names for the terminal."""
    assert update_command(enrich=False, sinks=False, batch=5) == ["ingest"]
    assert update_command(enrich=True, sinks=False, batch=5) == ["ingest"]
    assert update_command(enrich=False, sinks=True, batch=5) == ["run"]
    assert update_command(enrich=True, sinks=True, batch=5) == ["run", "--enrich", "--limit", "5"]


def test_update_refuses_a_second_job_while_it_runs(make_runner, instance):
    runner = make_runner([_portion(25, 50, wait_for="go")])
    job = _start_update(runner, _update_config(instance), 25)
    wait_until(lambda: "waiting" in job.tail(100))
    with pytest.raises(Busy):
        _start_update(runner, instance, 25)
    (instance.parent / "go").touch()
    _finished(job)
    assert [(s.argv, s.rc) for s in job.steps] == [(PORTION, 0)]


def test_update_plan_for_refuses_a_broken_config_and_no_source(make_runner, instance):
    runner = make_runner()
    instance.write_text("db = [broken\n", encoding="utf-8")
    with pytest.raises(ActionError, match=r"^invalid TOML in "):
        _start_update(runner, instance, 25)
    instance.write_bytes(b'db = "\xc4.db"\n')
    with pytest.raises(ActionError) as exc:
        _start_update(runner, instance, 25)
    assert str(exc.value) == f"{instance} is not UTF-8 text"
    with pytest.raises(ActionError, match=r"^config file not found: "):
        _start_update(runner, instance.parent / "nope.toml", 25)
    _update_config(instance, knowledge=False)
    with pytest.raises(NoSource) as exc:
        _start_update(runner, instance, 25)
    assert str(exc.value) == "spine.toml has no [[knowledge]] source yet"
    assert runner.current() is None


# --- "Alles neu zusammenfassen": enrich --all [--fresh], wiki rewrite --since T, sync ---

T = "2026-11-24T10:00:00.123456+00:00"      # the click's time
HOME = '[[sink]]\nname = "home"\nprovider = "wiki"\nrepo = "wikis/home"\nhome = true\n'


def _redo_config(cfg: Path, *, enrich: bool = True, home: bool = True,
                 bank: bool = True) -> Path:
    """Write a spine.toml with a source and, as asked, [enrich], the home wiki and a Hindsight
    bank."""
    _update_config(cfg, enrich=enrich, sinks=bank)
    if home:
        cfg.write_text(cfg.read_text(encoding="utf-8") + HOME, encoding="utf-8")
    return cfg


def test_redo_steps(instance):
    everything = load_config(_redo_config(instance))
    assert redo_steps(everything, since=T, fresh=False) == [
        ("enrich", "--all"), ("wiki", "rewrite", "--since", T), ("sync",)]
    assert redo_steps(everything, since=T, fresh=True) == [
        ("enrich", "--all", "--fresh"), ("wiki", "rewrite", "--since", T), ("sync",)]
    # Without a home wiki no chat file to rewrite; the bank still takes the new summaries.
    assert redo_steps(load_config(_redo_config(instance, home=False)), since=T, fresh=False) \
        == [("enrich", "--all"), ("sync",)]
    # The home wiki alone is a sink too: the sync finishes it as every run does.
    assert redo_steps(load_config(_redo_config(instance, bank=False)), since=T, fresh=False) \
        == [("enrich", "--all"), ("wiki", "rewrite", "--since", T), ("sync",)]
    assert redo_steps(load_config(_redo_config(instance, home=False, bank=False)), since=T,
                      fresh=True) == [("enrich", "--all", "--fresh")]


def test_redo_plan_runs_on_after_a_failed_step(make_runner, instance):
    # A chat whose summary failed is left by `wiki rewrite --since T`; the others are written.
    runner = make_runner([{"rc": 2}, {}, {}])
    job = _finished(runner.start("t", redo_plan(_redo_config(instance), since=T, fresh=False)))
    assert [(s.argv, s.rc) for s in job.steps] == [
        (("enrich", "--all"), 2), (("wiki", "rewrite", "--since", T), 0), (("sync",), 0)]
    assert job.state == "done" and job.rc == 2


def test_redo_progress_lists_the_chats_that_failed(make_runner, instance):
    # The run panel's "k Chats nicht zusammengefasst" with the reasons: from the record of the
    # `enrich --all` step (no --limit, nothing left: no batch).
    enrich = {"run": {"command": "enrich",
                      "details": {"enrich": {"n_enriched": 2, "n_left": 0,
                                             "failed": [["A", "HTTP 500"]]}}}, "rc": 2}
    runner = make_runner([enrich, {}, {}])
    job = _finished(runner.start("t", redo_plan(_redo_config(instance), since=T, fresh=False)))
    assert update_progress(job) == Progress(enriched=2, left=0, failed=1, batch=None,
                                            failures=(("A", "HTTP 500"),))


def test_redo_plan_refuses_a_broken_config_and_no_enrich(instance):
    instance.write_text("db = [broken\n", encoding="utf-8")
    with pytest.raises(ActionError, match=r"^invalid TOML in "):
        redo_plan(instance, since=T, fresh=False)
    with pytest.raises(ActionError) as exc:
        redo_plan(_redo_config(instance, enrich=False), since=T, fresh=False)
    assert str(exc.value) == "spine.toml has no [enrich]: there is nothing to summarize"
