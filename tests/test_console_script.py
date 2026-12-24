"""The console script of claude.ai (spine_app/web/static/claude_chat_export.js), run in Node with
a claude.ai of its own: which chats it fetches for its KNOWN, and what it downloads."""
import json
import re
import shutil
import subprocess
from fnmatch import fnmatchcase
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "spine_app/web/static/claude_chat_export.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

# The browser around the script: `orgs` as {uuid: {chat uuid: {listed, status}}}, null for one that
# cannot be listed; `account` what /api/account answers (null: 404). Prints the chats fetched, the
# files downloaded with their names, and the console's lines. No localStorage: a script that
# touched it would fail.
BROWSER = """
const { orgs, account } = JSON.parse(process.argv[2]);
const fetched = [], downloads = [], names = [], said = [];
const answer = (status, body) => ({ status, headers: { get: () => null }, json: async () => body });
globalThis.window = {};
globalThis.setTimeout = (done) => { queueMicrotask(done); };
globalThis.fetch = async (path) => {
  if (path === "/api/account") return account ? answer(200, account) : answer(404, {});
  if (path === "/api/organizations") return answer(200, Object.keys(orgs).map((uuid) => ({ uuid, name: uuid })));
  const [, org, , uuid] = path.match(/organizations\\/([^/]+)\\/chat_conversations(\\/([^?]+))?/);
  if (!orgs[org]) return answer(403, {});
  if (!uuid) return answer(200, Object.entries(orgs[org]).map(([uuid, c]) => ({ uuid, updated_at: c.listed })));
  fetched.push(uuid);
  return answer(orgs[org][uuid].status || 200, { uuid, updated_at: "of the single fetch", chat_messages: [] });
};
globalThis.Blob = class { constructor(parts) { this.text = parts.join(""); } };
globalThis.URL = { createObjectURL: (blob) => { downloads.push(JSON.parse(blob.text)); return ""; } };
globalThis.document = { createElement: () => ({ click() { names.push(this.download); }, remove() {} }), body: { appendChild() {} } };
for (const name of ["log", "warn", "error"]) console[name] = (...parts) => { said.push(parts.join(" ")); };
process.on("exit", () => process.stdout.write(JSON.stringify({ fetched, downloads, names, said })));
"""
ONE, TWO = "2026-12-01T10:00:00.123456Z", "2026-12-02T10:00:00.123456Z"


def _run(tmp_path, chats: dict | None = None, *, orgs: dict | None = None, known: dict | None = None,
         all_: bool = False, account: dict | None = None) -> dict:
    script = SCRIPT.read_text(encoding="utf-8")
    for name, value in (("KNOWN", known or {}), ("ALL", all_)):
        script, n = re.subn(rf"(?m)^  const {name} = .*;$",
                            lambda _, n=name, v=value: f"  const {n} = {json.dumps(v)};", script)
        assert n == 1
    file = tmp_path / "run.js"
    file.write_text(BROWSER + script, encoding="utf-8")
    world = {"orgs": {"org": chats} if orgs is None else orgs, "account": account}
    done = subprocess.run([NODE, str(file), json.dumps(world)], capture_output=True, text=True,
                          check=True, timeout=60)
    return json.loads(done.stdout)


def _downloaded(ran: dict) -> list[str]:
    [chats] = ran["downloads"]
    return [chat["uuid"] for chat in chats]


def test_it_fetches_what_is_unknown_or_changed(tmp_path):
    chats = {"same": {"listed": ONE}, "changed": {"listed": TWO}, "new": {"listed": ONE}}
    ran = _run(tmp_path, chats, known={"same": ONE, "changed": ONE, "gone": ONE})
    assert ran["fetched"] == ["changed", "new"] == _downloaded(ran)


def test_all_fetches_every_chat(tmp_path):
    ran = _run(tmp_path, {"same": {"listed": ONE}}, known={"same": ONE}, all_=True)
    assert _downloaded(ran) == ["same"]


def test_nothing_new_downloads_nothing(tmp_path):
    ran = _run(tmp_path, {"same": {"listed": ONE}}, known={"same": ONE})
    assert (ran["fetched"], ran["downloads"]) == ([], [])


def test_each_chat_carries_the_state_of_the_list_and_where_it_is_from(tmp_path):
    # The list's updated_at, not the single fetch's: a chat that changes in between is fetched
    # once more next time, never missed.
    ran = _run(tmp_path, {"a": {"listed": ONE}}, account={"uuid": "acc", "email_address": "x@y"})
    [[chat]] = ran["downloads"]
    assert chat["spine"] == {"version": ONE, "account": "acc", "organization": "org"}
    assert "x@y" not in json.dumps(ran)


def test_without_an_account_it_warns_and_goes_on(tmp_path):
    ran = _run(tmp_path, {"a": {"listed": ONE}})
    [[chat]] = ran["downloads"]
    assert chat["spine"] == {"version": ONE, "account": None, "organization": "org"}
    assert any("account" in line for line in ran["said"])


def test_every_organization_is_fetched_and_one_that_cannot_be_listed_is_named(tmp_path):
    ran = _run(tmp_path, orgs={"team": {"a": {"listed": ONE}}, "closed": None,
                               "own": {"b": {"listed": ONE}}})
    assert _downloaded(ran) == ["a", "b"]
    assert [chat["spine"]["organization"] for chat in ran["downloads"][0]] == ["team", "own"]
    assert any("closed" in line and "403" in line for line in ran["said"])


def test_a_failed_chat_does_not_hold_up_the_others(tmp_path):
    ran = _run(tmp_path, {"a": {"listed": ONE, "status": 403}, "b": {"listed": ONE}})
    assert _downloaded(ran) == ["b"]
    assert any("1 chat" in line and "next time" in line for line in ran["said"])


def test_three_failures_in_a_row_end_the_run_and_keep_what_was_fetched(tmp_path):
    chats = {"ok": {"listed": ONE}, **{f"bad{i}": {"listed": ONE, "status": 403} for i in range(4)},
             "later": {"listed": ONE}}
    ran = _run(tmp_path, chats)
    assert ran["fetched"] == ["ok", "bad0", "bad1", "bad2"]
    assert _downloaded(ran) == ["ok"]


def test_a_chat_deleted_meanwhile_is_no_failure(tmp_path):
    chats = {**{f"gone{i}": {"listed": ONE, "status": 404} for i in range(4)}, "b": {"listed": ONE}}
    assert _downloaded(_run(tmp_path, chats)) == ["b"]


def test_the_file_has_a_name_the_source_takes(tmp_path):
    [name] = _run(tmp_path, {"a": {"listed": ONE}})["names"]
    assert re.fullmatch(r"claude-export-\d{4}-\d\d-\d\d\.json", name)
    assert fnmatchcase(name, "claude-export*.json")
