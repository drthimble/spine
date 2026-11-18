"""Acting: every action is a command of the core's CLI, run as a child process
(`python -m spine <argv…> --config <spine.toml>`); the app never writes the SSOT itself.

A Runner runs one job at a time. A job is a sequence of steps, each one child process; which step
comes next a plan decides, from the steps so far and the run records they wrote (read read-only
from the run log). A worker thread starts the children and reads their output line by line into a
bounded buffer, which the web layer polls, and into a log file below the instance's logs/. Each
child gets SPINE_MESSAGES=json: the lines of the core's coded messages (spine.messages) go into the
job's `messages` instead, never into the buffer, the progress or the log file. On
Windows each child goes into the Runner's Job Object (winjob), so that it ends with the app. A
command of a moment whose answer a page shows at once (`spine wiki edit`) runs without a job, waited
for in the request (run_spine). No Flask here."""
from __future__ import annotations

import logging
import os
import re
import shlex
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO

from spine.errtext import os_reason
from spine.messages import MESSAGES_ENV, Message, parse_line
from spine.runlog import RunLog, RunRecord
from spine_app import winjob
from spine_app.queries.ssot import (DB_ERRORS, ConfigUnusable, checked_ssot, load_checked,
                                    missing_table, read_only)

SPINE = (sys.executable, "-m", "spine")
BUFFER_LINES = 2000          # lines kept in memory per job
LOG_KEEP = 50                # run-*.log files kept in logs/
STOP_GRACE = 10.0            # seconds between terminate and kill

_LOG_NAME = re.compile(r"run-(\d{8}-\d{6})-(\d+)\.log")
_RECENT_RUNS = 50            # run records looked at to find the one a step wrote
_JOB_OBJECT = sys.platform == "win32"   # each child into the Runner's Job Object (_tie_to_app)
# What a child gets in its environment: UTF-8 on every platform, and the core's coded messages
# as lines of their own (spine.messages), which the app takes apart from the output.
_CHILD_ENV = {"PYTHONUTF8": "1", MESSAGES_ENV: "json"}

log = logging.getLogger(__name__)


class Busy(Exception):
    """A job is running; the runner starts no second one and grants no hold (Runner.hold)."""


class Held(Busy):
    """A short action holds the runner (Runner.hold): no job starts and no second hold is
    granted until it ends."""


class ActionError(Exception):
    """The action cannot start; the message is for the page."""


class NoSource(ActionError):
    """The spine.toml has no [[knowledge]] source yet."""


@dataclass(frozen=True)
class Step:
    argv: tuple[str, ...]    # without --config
    rc: int | None           # None: cancelled
    run: RunRecord | None    # the run record this step wrote, if any


Plan = Callable[["Job"], Sequence[str] | None]   # the next step's argv, or None: done


@dataclass(frozen=True)
class StepProgress:
    """How far the running step got, from its own output: the last section line (`section`, its
    text between the dashes without the spaces around it) and the last counter line after it
    (`done` of `total`). None before the first such line; a section line clears the counter."""
    section: str | None = None
    done: int | None = None
    total: int | None = None


_SECTION_LINE = re.compile(r"^--- (.+?) ---$")
_COUNTER_LINE = re.compile(r"^\[(\d{1,9})/(\d{1,9})\] ")


def next_progress(progress: StepProgress, line: str) -> StepProgress:
    """`progress` after one more line of the step's output. The core prints the section lines
    (`--- enrich ---`, `--- sync ---`, and `--- sink: <name> ---` with more than one sink: _cmd_run
    and _cmd_sync of spine/cli.py) and a counter line per chat in a section (`[i/n] <document_id>
    -> …`: _enrich_progress, and _cmd_sync's _progress). A section line is the whole line, with a
    text that is not blank; a counter has numbers of at most nine digits (int() refuses a very
    long one, and this runs for every line of the child), and one with n = 0 counts as none. Any
    other line changes nothing: should the core change a form, the page only shows no number,
    never an error."""
    section = _SECTION_LINE.match(line)
    if section and (text := section[1].strip()):
        return StepProgress(text)
    counter = _COUNTER_LINE.match(line)
    if counter and int(counter[2]) > 0:
        return replace(progress, done=int(counter[1]), total=int(counter[2]))
    return progress


def _utc_now() -> str:
    """Now as ISO in UTC, to the microsecond like the core's run log: the overview compares a
    job's start with a run's (web.overview.runs_now), and a run of the same second must not pass
    for one of the job."""
    return datetime.now(timezone.utc).isoformat()


class Job:
    """One job of a Runner: its state, its steps, how far the running step got, the last
    BUFFER_LINES lines of its output, the core's distinct coded messages its steps printed
    (`messages`, in their order) and the app's own notes (`notes`, as note() got them). The
    runner's worker changes it under the runner's lock; tail() reads the buffer under it."""

    def __init__(self, job_id: int, title: str, log_path: Path, lock: threading.Lock,
                 log_file: TextIO) -> None:
        self.id = job_id
        self.title = title
        self.state = "running"              # "running" | "done" | "cancelled"
        self.started_at = _utc_now()        # ISO, UTC
        self.finished_at: str | None = None
        self.log_path = log_path
        self.steps: list[Step] = []
        self.step_argv: tuple[str, ...] | None = None   # the running step's argv, None between
        # How far the running step got (next_progress), afresh with each step. It follows every
        # line as it comes, not the buffer: a section of many chats pushes its section line out
        # of the buffer. Frozen and replaced whole, so it can be read without the lock.
        self.step_progress = StepProgress()
        self.stop_requested = False
        # The core's distinct coded messages, apart from the output (_emit), at most
        # BUFFER_LINES (the hints need each code once); only ever appended to, so a reader takes
        # list(...) of it without the lock.
        self.messages: list[Message] = []
        # The notes of the app's own lines (note), without their reasons: the run panel knows
        # them by these, never by the text of a line.
        self.notes: list[str] = []
        # The max of the steps' rc once done (0 without a step; at least 2 when the plan or the
        # worker failed); None while running or cancelled.
        self.rc: int | None = None
        self._lock = lock
        self._log_file = log_file           # the worker's open file at log_path
        self._buffer: deque[str] = deque(maxlen=BUFFER_LINES)
        self._ended = threading.Event()
        self._cancel_requested = False
        self._proc: subprocess.Popen | None = None      # the running step's child
        self._exited: threading.Event | None = None     # set once that child's output ended

    def tail(self, n: int) -> list[str]:
        """The last n lines of the buffer."""
        if n <= 0:
            return []
        with self._lock:
            lines = list(self._buffer)
        return lines[-n:]

    def wait(self, timeout: float | None = None) -> bool:
        """Wait until the job ended (done or cancelled); False when `timeout` passed first."""
        return self._ended.wait(timeout)

    def note(self, note: str, reason: str = "") -> None:
        """A line of the app itself, which the plan writes between two steps (what it did after
        the last one, say): `note` and the `reason` after it, into the buffer and at the end of
        the log file, as a step's lines; `note` alone into `notes`. Through the worker's own
        file: a second one opened on log_path would write at its own place, and the worker's
        next lines over this one."""
        with self._lock:
            self.notes.append(note)
        _emit(self, self._log_file, note + reason)


class Runner:
    """Runs `command <argv…> --config <config_path>` in the config's folder, one job at a time.
    `command` is the core's CLI by default (SPINE). A relative `config_path` is resolved against
    the current folder once, here: the child runs in the config's folder."""

    def __init__(self, config_path: Path, logs_dir: Path, *,
                 command: Sequence[str] = SPINE) -> None:
        self._config_path = Path(config_path).resolve()
        self._logs_dir = Path(logs_dir)
        self._command = tuple(command)
        self._lock = threading.Lock()
        self._job: Job | None = None
        self._thread: threading.Thread | None = None
        self._next_id = 1
        # What holds the runner (Runner.hold), None without a hold.
        self._hold: str | None = None
        # Windows: the Job Object of the children (_tie_to_app); None before the first child,
        # False once it could not be made.
        self._app_job: winjob.KillOnCloseJob | None | bool = None

    def start(self, title: str, plan: Plan) -> Job:
        """Start a job whose steps `plan` gives, in a worker thread; Busy while a job runs, Held
        while a short action holds the runner (hold). The job's log file is created here (an
        OSError goes on), and the oldest run-*.log files beyond the newest LOG_KEEP are
        deleted."""
        with self._lock:
            self._refuse_if_taken()
            self._logs_dir.mkdir(parents=True, exist_ok=True)
            job_id = self._next_id
            log_path = self._logs_dir / f"run-{time.strftime('%Y%m%d-%H%M%S')}-{job_id}.log"
            log = open(log_path, "w", encoding="utf-8", buffering=1)
            self._next_id += 1
            job = Job(job_id, title, log_path, self._lock, log)
            self._job = job
            self._thread = threading.Thread(target=self._work, args=(job, plan, log),
                                            name=f"spine-job-{job_id}", daemon=True)
            self._thread.start()
        self._prune_logs()
        return job

    @contextmanager
    def hold(self, what: str, *, beside_job: bool = False) -> Iterator[None]:
        """Hold the runner while a short action runs in a request beside it (a backup, a preview,
        saving a summary): Busy while a job runs, Held while another hold is active (`what`
        names it in the message); else, until the block ends (by an exception too), start()
        raises Held and no other hold is granted. The check and the action are one step: no job
        starts from another tab between them. A hold is not a job: `busy` and current() do not
        see it, so no page shows a run that is none. `beside_job` is granted while a job runs,
        for an action that touches nothing a job does but what another short action may (a
        refused restore confirmation removing its upload): only Held refuses it."""
        with self._lock:
            if beside_job:
                self._refuse_if_held()
            else:
                self._refuse_if_taken()
            self._hold = what
        try:
            yield
        finally:
            with self._lock:
                self._hold = None

    def _refuse_if_taken(self) -> None:
        """Busy while a job runs, Held while a hold is active; called under the lock."""
        if self._job is not None and self._job.state == "running":
            raise Busy(f"a job is running: {self._job.title}")
        self._refuse_if_held()

    def _refuse_if_held(self) -> None:
        """Held while a hold is active; called under the lock."""
        if self._hold is not None:
            raise Held(f"the runner is held: {self._hold}")

    def current(self) -> Job | None:
        """The running job, else the last one (None before the first)."""
        return self._job

    @property
    def busy(self) -> bool:
        """Whether a job runs: start() would raise Busy. A hold (hold) does not count: it is no
        job to show or cancel, and the short action that holds it checks for itself."""
        job = self._job
        return job is not None and job.state == "running"

    def stop(self) -> None:
        """No further step: the running one ends regularly."""
        with self._lock:
            if self._job is not None and self._job.state == "running":
                self._job.stop_requested = True

    def cancel(self) -> None:
        """End the running step's child with its own children now (terminate, kill after
        STOP_GRACE); no further step. Its run stays unfinished in the run log."""
        with self._lock:
            job = self._job
            if job is None or job.state != "running" or job._cancel_requested:
                return
            job._cancel_requested = True
            if job._proc is not None:
                _abort(job._proc, job._exited)

    def shutdown(self) -> None:
        """Cancel the running job and wait for the worker (at the app's end)."""
        self.cancel()
        thread = self._thread
        if thread is not None:
            thread.join(STOP_GRACE + 5)

    # --- the worker ---

    def _work(self, job: Job, plan: Plan, log: TextIO) -> None:
        cancelled = False
        failed = False
        try:
            with log:
                cancelled, failed = self._run_steps(job, plan, log)
        except Exception as exc:        # never leave a job "running" for good
            failed = True
            _emit(job, None, f"internal error: {exc!r}")
        finally:
            with self._lock:
                job.finished_at = _utc_now()
                if cancelled:
                    job.state = "cancelled"
                else:
                    job.state = "done"
                    rcs = [step.rc for step in job.steps if step.rc is not None]
                    job.rc = max(rcs + ([2] if failed else []), default=0)
                job._proc = job._exited = None
                job.step_argv = None
            job._ended.set()

    def _run_steps(self, job: Job, plan: Plan, log: TextIO) -> tuple[bool, bool]:
        """Run the plan's steps; (cancelled, failed)."""
        while True:
            with self._lock:
                if job._cancel_requested:
                    return True, False
                if job.stop_requested:
                    return False, False
            try:
                argv = plan(job)
            except Exception as exc:
                _emit(job, log, f"internal error in the plan: {exc!r}")
                return False, True
            if argv is None:
                return False, False
            argv = tuple(argv)
            before = self._last_run_id()
            with self._lock:
                # The reset first: a reader without the lock that reads the argv first
                # (web.run_panel.run_bar) and sees the new one sees the new step's progress too,
                # never the last step's.
                job.step_progress = StepProgress()
                job.step_argv = argv
            _emit(job, log, f"$ spine {shlex.join(argv)}")
            rc, started = self._run_child(job, argv, log)
            _emit(job, log, "cancelled" if rc is None else f"rc={rc}")
            run = self._run_record(argv, before) if started and before is not None else None
            with self._lock:
                job.steps.append(Step(argv=argv, rc=rc, run=run))
                job.step_argv = None
            if rc is None:
                return True, False
            if not started:
                return False, False

    def _run_child(self, job: Job, argv: tuple[str, ...],
                   log: TextIO) -> tuple[int | None, bool]:
        """Run one step's child: (its rc, None when cancelled; whether it started). A child that
        cannot start (OSError) is rc 2 and a line in the output."""
        with self._lock:
            if job._cancel_requested:
                return None, False
        env = dict(os.environ, **_CHILD_ENV, PYTHONUNBUFFERED="1")
        kwargs: dict = {}
        if sys.platform == "win32":
            kwargs["creationflags"] = (subprocess.CREATE_NO_WINDOW
                                       | subprocess.CREATE_NEW_PROCESS_GROUP)
        else:
            kwargs["start_new_session"] = True      # cancel ends its children too
        try:
            proc = subprocess.Popen(
                [*self._command, *argv, "--config", str(self._config_path)],
                cwd=self._config_path.parent, env=env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                text=True, encoding="utf-8", errors="replace", **kwargs)
        except OSError as exc:
            _emit(job, log, f"cannot start {self._command[0]}: {os_reason(exc)}")
            return 2, False
        exited = threading.Event()
        with proc:
            if _JOB_OBJECT:
                self._tie_to_app(proc)
            with self._lock:
                job._proc, job._exited = proc, exited
                if job._cancel_requested:           # cancel() came while it was starting
                    _abort(proc, exited)
            try:
                for line in proc.stdout:
                    _emit(job, log, line.rstrip("\n"))
            except BaseException:
                _signal(proc, kill=True)
                raise
            finally:
                exited.set()
        with self._lock:
            job._proc = job._exited = None
            return (None if job._cancel_requested else proc.returncode), True

    def _tie_to_app(self, proc: subprocess.Popen) -> None:
        """Windows: put the step's child into the Runner's Job Object (winjob.KillOnCloseJob),
        made with the first child and kept open for the rest of the process. When the app ends
        without its cleanup (spine-app --quit and the Task Manager terminate it, a crash), Windows
        closes the job's handle, which ends the child with the processes it started. Any failure
        (a call of kernel32, a Popen without its handle) is a warning in the app's log, and the
        run goes on as without the job; a job that cannot be made is not tried again. Called by
        the worker only."""
        if self._app_job is False:
            return
        try:
            if self._app_job is None:
                self._app_job = False                   # until it is made
                self._app_job = winjob.KillOnCloseJob()
            self._app_job.assign(int(proc._handle))
        except Exception as exc:        # never the run's failure: it only loses the tie
            log.warning("cannot put the command into the app's Windows Job Object (%s): should "
                        "the app be terminated, the command goes on without it", exc)

    # --- the run log, read-only ---

    def _last_runs(self, n: int) -> list[RunRecord]:
        """The last `n` records of the run log of the spine.toml, read-only; [] when the
        spine.toml is rejected, or without SSOT file or runs table. One of DB_ERRORS when it
        cannot be read."""
        try:
            ssot = checked_ssot(self._config_path)
        except ConfigUnusable:
            return []
        if not ssot.exists:
            return []
        try:
            with read_only(RunLog, ssot.path) as runlog:
                return runlog.last(n)
        except DB_ERRORS as exc:
            if missing_table(exc, "runs"):
                return []
            raise

    def _last_run_id(self) -> int | None:
        """The highest run_id in the run log; 0 without SSOT file or runs table (a step may create
        them), None when it cannot be read."""
        try:
            last = self._last_runs(1)
        except DB_ERRORS:
            return None
        return last[0].run_id if last else 0

    def _run_record(self, argv: tuple[str, ...], before: int) -> RunRecord | None:
        """The first run record after `before` of the step's command, None without one or when
        the run log cannot be read."""
        try:
            recent = self._last_runs(_RECENT_RUNS)
        except DB_ERRORS:
            return None
        mine = [run for run in recent if run.run_id > before and argv and run.command == argv[0]]
        return min(mine, key=lambda run: run.run_id) if mine else None

    def _prune_logs(self) -> None:
        """Keep the newest LOG_KEEP run-*.log files (by the time and job id in the name)."""
        logs = []
        for path in self._logs_dir.glob("run-*.log"):
            match = _LOG_NAME.fullmatch(path.name)
            if match:
                logs.append((match[1], int(match[2]), path))
        logs.sort()
        for *_, path in logs[:-LOG_KEEP]:
            try:
                path.unlink()
            except OSError:
                pass


def _emit(job: Job, log: TextIO | None, line: str) -> None:
    """A line into the job's buffer and its step's progress (next_progress; the app's own lines
    never match there) and, given one, its log file; a line of a coded message (parse_line)
    into the job's messages alone: once each, and none beyond BUFFER_LINES of them. A line that
    only starts like one (broken JSON) is output."""
    message = parse_line(line)
    with job._lock:
        if message is not None:
            if message not in job.messages and len(job.messages) < BUFFER_LINES:
                job.messages.append(message)
            return
        job._buffer.append(line)
        job.step_progress = next_progress(job.step_progress, line)
    if log is not None and not log.closed:
        log.write(line + "\n")


def _signal(proc: subprocess.Popen, *, kill: bool) -> None:
    """Terminate (or kill) `proc` with the process group it leads (POSIX); on Windows the process
    alone. A group that is gone already is no error."""
    try:
        if sys.platform == "win32":
            proc.kill() if kill else proc.terminate()
        else:
            os.killpg(proc.pid, signal.SIGKILL if kill else signal.SIGTERM)
    except OSError:     # ProcessLookupError; EPERM on macOS for a group of zombies
        pass


def _abort(proc: subprocess.Popen, exited: threading.Event | None) -> None:
    """Terminate `proc` with its group now and kill it after STOP_GRACE unless by then its output
    ended and it exited. (A child that closed its output but ignores the terminate would
    otherwise keep the worker waiting for it for good.)"""
    _signal(proc, kill=False)

    def kill_later() -> None:
        output_ended = exited is not None and exited.wait(STOP_GRACE)
        if not output_ended or proc.poll() is None:
            _signal(proc, kill=True)

    threading.Thread(target=kill_later, name="spine-job-kill", daemon=True).start()


def run_spine(config_path: Path, argv: Sequence[str], *, stdin: str = "", timeout: float = 60,
              command: Sequence[str] = SPINE) -> tuple[int, str, list[Message]]:
    """Run `command <argv…> --config <config_path>` in the config's folder and wait for it, with
    `stdin` as its input: (its rc, its output, stdout then stderr, the core's coded messages in
    it). For a command of a moment whose answer the page shows at once (`spine wiki edit`, say),
    not a job: no runner, no log file, no Job Object. The child gets PYTHONUTF8=1, so it reads
    its input and writes its output as UTF-8 also on Windows, and SPINE_MESSAGES=json: the lines
    of its coded messages (parse_line) are taken out of the output into the list
    (_split_messages). Each CRLF of `stdin` is made LF first: a browser sends a field's text with
    CRLF, and the text pipe writes each LF as os.linesep, so on Windows a CRLF would arrive as
    CR CR LF, which the child reads as two line ends. A child that does not end within
    `timeout` seconds is killed, and one that cannot start (OSError) is rc 2 as well; the output
    then says why (and there is no message). A relative `config_path` is resolved against the
    current folder."""
    config_path = Path(config_path).resolve()
    kwargs: dict = {}
    if sys.platform == "win32":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
    try:
        done = subprocess.run(
            [*command, *argv, "--config", str(config_path)], cwd=config_path.parent,
            env=dict(os.environ, **_CHILD_ENV), input=stdin.replace("\r\n", "\n"),
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout,
            **kwargs)
    except subprocess.TimeoutExpired:
        return 2, f"spine did not answer within {timeout:g} s", []
    except OSError as exc:
        return 2, f"cannot start {command[0]}: {os_reason(exc)}", []
    return done.returncode, *_split_messages(done.stdout + done.stderr)


def _split_messages(output: str) -> tuple[str, list[Message]]:
    """`output` without the lines of the core's coded messages (parse_line), and those
    messages, in their order. Lines end at LF alone, as the runner's do: the JSON of a message
    keeps a line separator (U+2028) of its parameters as it is (str.splitlines would split
    there)."""
    kept, messages = [], []
    for line in output.split("\n"):
        message = parse_line(line)
        if message is None:
            kept.append(line)
        else:
            messages.append(message)
    return "\n".join(kept), messages


def one_step(argv: Sequence[str]) -> Plan:
    """The plan of a job of one step, `spine <argv…>`."""
    step = tuple(argv)
    return lambda job: None if job.steps else step


def restore_plan(path: Path) -> Plan:
    """The plan of "Restore": one step, `spine restore <path> --yes`, after which `path`
    (the uploaded backup, a full copy of an old SSOT) is removed, whatever the step's rc. A file
    that cannot be removed is a line of the job, not an error of it. A cancelled job never asks
    its plan again: its file stays until "Cancel" or the next upload, or the app starts anew."""
    def plan(job: Job) -> tuple[str, ...] | None:
        if not job.steps:
            return ("restore", str(path), "--yes")
        try:
            path.unlink(missing_ok=True)
        except OSError as exc:
            job.note(f"cannot remove {path}: {os_reason(exc)}")
        return None

    return plan


# --- "Update now" (the overview's button; web.overview titles its job with the button's text) ---


@dataclass(frozen=True)
class Progress:
    """How far "Jetzt aktualisieren" got: the page shows "x von y angereichert" with
    x = enriched and y = total, and the failed chats apart ("k gescheitert")."""
    enriched: int       # the chats the portions enriched
    left: int           # the chats the last portion left
    failed: int         # the distinct chats that failed in this job

    @property
    def total(self) -> int:
        """The chats of the update: enriched, left and failed (a failed chat is not left)."""
        return self.enriched + self.left + self.failed


def update_command(*, enrich: bool, sinks: bool, batch: int) -> list[str]:
    """The first step of "Jetzt aktualisieren" (update_plan): `run --enrich --limit <batch>`,
    without [enrich] `run`, without a [[sink]] `ingest`. The same argv of `spine` in a terminal
    does what the button does, but for the portions after the first."""
    if not sinks:
        return ["ingest"]
    return ["run", "--enrich", "--limit", str(batch)] if enrich else ["run"]


def update_plan(*, enrich: bool, sinks: bool, batch: int) -> Plan:
    """The plan of "Jetzt aktualisieren". Without a [[sink]] it is `ingest` (a `run` would fail
    in its sync for a missing provider), without [enrich] `run`, each one step. Otherwise it is
    `run --enrich --limit <batch>` in portions: another portion follows while the last one wrote
    an enrich summary with chats enriched and chats left, and it skips (`--skip`) every chat
    that failed in an earlier portion, so a chat that keeps failing goes to the LLM once per
    update. A portion that enriched nothing (its candidates all failed, say), that failed
    before enriching or that was cancelled ends it, and so does one that left no fewer chats than
    the portion before: chats that grow while the update runs are stale again, and an active
    session must not keep it going for good."""
    first = update_command(enrich=enrich, sinks=sinks, batch=batch)
    if enrich and sinks:
        def portions(job: Job) -> list[str] | None:
            steps = list(job.steps)
            if not steps:
                return list(first)
            last = steps[-1]
            summary = _enrich_summary(last)
            if (last.rc is None or summary is None
                    or _count(summary, "n_left") <= 0 or _count(summary, "n_enriched") <= 0):
                return None
            earlier = [s for s in map(_enrich_summary, steps[:-1]) if s is not None]
            if earlier and _count(summary, "n_left") >= _count(earlier[-1], "n_left"):
                return None
            return first + [arg for document_id in _failed_ids(steps)
                            for arg in ("--skip", document_id)]

        return portions
    return lambda job: None if job.steps else list(first)


def update_progress(job: Job) -> Progress | None:
    """The Progress of a "Jetzt aktualisieren" job; None before a step wrote an enrich
    summary."""
    steps = list(job.steps)
    summaries = [summary for summary in map(_enrich_summary, steps) if summary is not None]
    if not summaries:
        return None
    return Progress(enriched=sum(_count(summary, "n_enriched") for summary in summaries),
                    left=_count(summaries[-1], "n_left"), failed=len(_failed_ids(steps)))


def update_plan_for(config_path: Path, batch: int) -> Plan:
    """The plan of "Jetzt aktualisieren" (update_plan) for the spine.toml at `config_path`,
    `batch` chats per portion, as the overview's job runs it. A spine.toml the core rejects
    or cannot read (load_checked's message), or one without a [[knowledge]] source (NoSource), is
    an ActionError. A relative `config_path` is resolved against the current folder."""
    config, error = load_checked(Path(config_path).resolve())
    if config is None:
        raise ActionError(error)
    if not config.knowledge:
        raise NoSource("spine.toml has no [[knowledge]] source yet")
    return update_plan(enrich=config.enrich is not None, sinks=bool(config.sinks), batch=batch)


# The run records come from the SSOT: a value the core never writes (a count that is no int, a
# failure that is no [document_id, reason]) counts as absent, never as an error, since the page
# reads them on every load.

def _enrich_summary(step: Step) -> dict | None:
    """The enrich summary in the run record of a `run` step, None without one."""
    if step.argv[:1] != ("run",) or step.run is None or not isinstance(step.run.details, dict):
        return None
    summary = step.run.details.get("enrich")
    return summary if isinstance(summary, dict) else None


def _count(summary: dict, key: str) -> int:
    """The count `key` of an enrich summary; 0 when it is absent or no int (a bool is none)."""
    value = summary.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _failed_ids(steps: Sequence[Step]) -> list[str]:
    """The chats that failed in these steps (an enrich summary's `failed`, a list of
    [document_id, reason]), once each, in the order they first failed."""
    ids: dict[str, None] = {}
    for summary in map(_enrich_summary, steps):
        failed = (summary or {}).get("failed")
        for failure in failed if isinstance(failed, list) else ():
            if (isinstance(failure, (list, tuple)) and len(failure) == 2
                    and isinstance(failure[0], str)):
                ids.setdefault(failure[0])
    return list(ids)
