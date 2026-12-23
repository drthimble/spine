"""A stand-in for `python -m spine` in the tests of spine_app.actions: run as
`python app_fake_spine.py <argv…> --config <spine.toml>`.

It prints its argv (as JSON), its cwd, PYTHONUTF8 and its pid, then follows the scenario file
fake.json next to the spine.toml: a list with one entry per call (call i takes entry i, the last
one again once the list is used up; the count is kept in fake.count). An entry may hold

- "run": {"command": …, "details": {…}, "rc": …}: a row in the run log of the spine.toml's `db`,
  started before anything else of the entry and finished at its end (RunLog.start/finish);
- "grandchild": true: start `sleep 30` and print "grandchild <pid>";
- "ignore_term": true: ignore SIGTERM;
- "env": a variable's name: print "<name>=<its value, or None>";
- "lines": [...]: lines to print; "repeat": n prints "line <i>" for i in range(n);
- "echo_stdin": true: read stdin's bytes to their end and print "stdin <them as UTF-8, as a JSON
  string>" (the CRLF a text pipe makes of LF on Windows as LF, any other CR as \\r);
- "raw_hex": bytes (as hex) written to stdout as they are;
- "wait_for": a file name (relative to the cwd): print "waiting", then wait until it exists;
- "close_output": a file name (relative to the cwd): point stdout and stderr at the null device,
  which ends the output the parent reads, then create that file;
- "sleep": seconds to sleep;
- "rc": the exit code (default 0).
"""
import json
import os
import signal
import subprocess
import sys
import time
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))   # spine, without an install

from spine.config import load_config
from spine.runlog import RunLog

_children = []      # the grandchild, referenced until the end


def _now() -> str:
    return datetime.now(UTC).isoformat()


def main(argv: list[str]) -> int:
    config = Path(argv[argv.index("--config") + 1])
    print("argv " + json.dumps(argv))
    print(f"cwd {os.getcwd()}")
    print(f"PYTHONUTF8={os.environ.get('PYTHONUTF8')}")
    print(f"pid {os.getpid()}", flush=True)
    scenario_path = config.parent / "fake.json"
    entries = json.loads(scenario_path.read_text(encoding="utf-8")) if scenario_path.exists() \
        else [{}]
    count_path = config.parent / "fake.count"
    call = int(count_path.read_text()) if count_path.exists() else 0
    count_path.write_text(str(call + 1))
    entry = entries[min(call, len(entries) - 1)]

    runlog = run_id = None
    if "run" in entry:
        runlog = RunLog(load_config(config).db)
        run_id = runlog.start(entry["run"]["command"], _now())
    if entry.get("ignore_term"):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
    if entry.get("grandchild"):
        child = subprocess.Popen(["sleep", "30"])
        _children.append(child)
        print(f"grandchild {child.pid}", flush=True)
    if "env" in entry:
        print(f"{entry['env']}={os.environ.get(entry['env'])}")
    for line in entry.get("lines", []):
        print(line)
    for i in range(entry.get("repeat", 0)):
        print(f"line {i}")
    if entry.get("echo_stdin"):
        text = sys.stdin.buffer.read().decode("utf-8").replace(os.linesep, "\n")
        print("stdin " + json.dumps(text, ensure_ascii=False))
    sys.stdout.flush()
    if "raw_hex" in entry:
        sys.stdout.buffer.write(bytes.fromhex(entry["raw_hex"]))
        sys.stdout.buffer.flush()
    if "wait_for" in entry:
        print("waiting", flush=True)
        target = Path(entry["wait_for"])
        deadline = time.monotonic() + 30
        while not target.exists() and time.monotonic() < deadline:
            time.sleep(0.01)
    if "close_output" in entry:
        sys.stdout.flush()
        null = os.open(os.devnull, os.O_WRONLY)
        os.dup2(null, 1)
        os.dup2(null, 2)
        Path(entry["close_output"]).touch()
    time.sleep(entry.get("sleep", 0))
    rc = entry.get("rc", 0)
    if runlog is not None:
        runlog.finish(run_id, _now(), entry["run"].get("rc", rc), entry["run"].get("details", {}))
        runlog.close()
    return rc


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
