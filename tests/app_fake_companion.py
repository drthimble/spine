"""A stand-in for a companion app (`thalamus app`, `colli app`) in the app's tests. A test copies it
into a folder of its own (fake_thalamus, fake_colliculus) next to a launcher that runs it
(tests/app_helpers.py, the fixtures of these names); it keeps its state next to itself, in that
folder:

- `app --include PATH --no-browser`: writes running.json ({"url", "pid", "argv"}), adds a line
  to starts.log, prints "started", then sleeps until a file `quit` appears (at most LIFETIME
  seconds, so that no fake outlives a test run), removes running.json and `quit` and ends;
  while one runs (running.json), it hands over as the apps do: adds a line to handovers.log,
  prints "handed over", exit 0, and starts no second one;
- `app --url`: prints the url of running.json, exit 0; exit 1 without running.json;
- `app --quit`: creates `quit` and waits until running.json is gone, exit 0.

The scenario file scenario.json (read on each call) may hold
- "fail_start": true: the start prints "<fake thalamus>: cannot start" (its folder's name) to stderr, exit 2;
- "hang_url": true: `app --url` sleeps LIFETIME seconds;
- "empty_url": true: `app --url` prints nothing, exit 0;
- "prints_url": text: `app --url` prints this, exit 0;
- "fail_quit": true: `app --quit` prints "<fake thalamus>: cannot quit" to stderr, exit 2;
- "silent_fail_quit": true: `app --quit` prints nothing, exit 3.
"""
import json
import os
import sys
import time
from pathlib import Path

HERE = Path(__file__).absolute().parent
NAME = HERE.name.replace("_", " ")
LIFETIME = 120.0


def main(argv: list[str]) -> int:
    scenario_path = HERE / "scenario.json"
    scenario = json.loads(scenario_path.read_text(encoding="utf-8")) \
        if scenario_path.exists() else {}
    running = HERE / "running.json"
    quit_file = HERE / "quit"
    if argv == ["app", "--url"]:
        if scenario.get("hang_url"):
            time.sleep(LIFETIME)
        if scenario.get("empty_url"):
            return 0
        if "prints_url" in scenario:
            print(scenario["prints_url"])
            return 0
        if not running.exists():
            return 1
        print(json.loads(running.read_text(encoding="utf-8"))["url"])
        return 0
    if argv == ["app", "--quit"]:
        if scenario.get("fail_quit"):
            print(f"{NAME}: cannot quit", file=sys.stderr)
            return 2
        if scenario.get("silent_fail_quit"):
            return 3
        quit_file.touch()
        deadline = time.monotonic() + 10
        while running.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        return 0
    if argv[:2] == ["app", "--include"] and argv[3:] == ["--no-browser"]:
        if scenario.get("fail_start"):
            print(f"{NAME}: cannot start", file=sys.stderr)
            return 2
        if running.exists():
            with (HERE / "handovers.log").open("a", encoding="utf-8") as handovers:
                handovers.write(json.dumps(argv) + "\n")
            print("handed over", flush=True)
            return 0
        with (HERE / "starts.log").open("a", encoding="utf-8") as starts:
            starts.write(json.dumps(argv) + "\n")
        state = {"url": f"http://127.0.0.1:47300/start#{os.getpid()}", "pid": os.getpid(),
                 "argv": argv}
        partial = HERE / "running.json.part"
        partial.write_text(json.dumps(state), encoding="utf-8")
        partial.replace(running)                    # whole, for a concurrent `app --url`
        print("started", flush=True)
        deadline = time.monotonic() + LIFETIME
        while not quit_file.exists() and time.monotonic() < deadline:
            time.sleep(0.05)
        running.unlink()
        quit_file.unlink(missing_ok=True)
        return 0
    print(f"{NAME}: unexpected arguments {argv}", file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
