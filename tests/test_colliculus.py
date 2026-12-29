"""spine.colliculus: reading the answers of `colli corrections`. No test starts a program: its
output is handed in, or subprocess.run is replaced."""
import json
import subprocess
from pathlib import Path

import pytest

from spine import colliculus
from spine.colliculus import ColliculusError, read_answers, run_corrections
from spine.wiki.corrections import Answer

ENTRY = {"id": "q-7f3k", "wiki": "wiki", "repo": "/wikis/home",
         "topic": "home/workshop", "subject": "Heating", "sources": ["2026/a", "@home/shed.md"],
         "date": "2026-12-27T22:36:18+01:00", "text": "Not heated."}


def out(*entries, **more):
    return lambda: json.dumps({"version": 1, "corrections": list(entries), **more}).encode()


def test_answers_by_wiki_unknown_keys_ignored():
    found = read_answers(out({**ENTRY, "new": 1}, {**ENTRY, "wiki": "team", "text": None}, more=2))
    assert found["wiki"] == [Answer("q-7f3k", "home/workshop", "Heating",
                                    ("2026/a", "@home/shed.md"), "2026-12-27T22:36:18+01:00",
                                    "Not heated.", "/wikis/home")]
    assert found["team"][0].text is None
    assert read_answers(out()) == {}


@pytest.mark.parametrize("call, why", [
    (lambda: b"no json", "no JSON"),
    (lambda: b"\xff", "no JSON"),
    (lambda: b"[]", "version"),
    (out(version=True), "version"),
    (out(version=2), "update Spine"),
    (out(corrections=None), "corrections"),
    (out("x"), "corrections[0]"),
    (out({**ENTRY, "id": 7}), "corrections[0].id"),
    (out({**ENTRY, "repo": None}), "corrections[0].repo"),
    (out({key: value for key, value in ENTRY.items() if key != "repo"}), "corrections[0].repo"),
    (out({**ENTRY, "sources": [1]}), "corrections[0].sources"),
    (out({key: value for key, value in ENTRY.items() if key != "text"}), "corrections[0].text"),
])
def test_anything_else_is_one_error(call, why):
    with pytest.raises(ColliculusError) as exc:
        read_answers(call)
    assert why in str(exc.value)


def _runs(monkeypatch, result):
    seen = {}

    def fake(argv, **kwargs):
        seen.update(kwargs, argv=argv)
        if isinstance(result, Exception):
            raise result
        return subprocess.CompletedProcess(argv, *result)

    monkeypatch.setattr(colliculus, "find_program", lambda command: Path("/tools/colli"))
    monkeypatch.setattr(colliculus.subprocess, "run", fake)
    return seen


def test_the_call(monkeypatch):
    seen = _runs(monkeypatch, (0, b"{}", b""))
    assert run_corrections() == b"{}"
    assert seen["argv"] == [str(Path("/tools/colli")), "corrections"]
    assert (seen["stdin"], seen["timeout"]) == (subprocess.DEVNULL, 10.0)


@pytest.mark.parametrize("result, why", [
    ((2, b"", b"no such\ncommand"), "failed: no such command"),
    ((3, b"", b""), "failed: exit 3"),
    (subprocess.TimeoutExpired("colli", 10), "did not end within 10 s"),
    (PermissionError(13, "Permission denied"), "cannot start colli: Permission denied"),
])
def test_a_call_that_fails(monkeypatch, result, why):
    _runs(monkeypatch, result)
    with pytest.raises(ColliculusError) as exc:
        run_corrections()
    assert why in str(exc.value)


def test_not_installed(monkeypatch):
    monkeypatch.setattr(colliculus, "find_program", lambda command: None)
    with pytest.raises(ColliculusError, match="not installed"):
        run_corrections()
