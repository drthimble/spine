"""The console script of claude.ai (spine_app/web/static/claude_chat_export.js), run in Node with
a claude.ai of its own: which chats it fetches for its SINCE, and what it downloads."""
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parent.parent / "spine_app/web/static/claude_chat_export.js"
NODE = shutil.which("node")
pytestmark = pytest.mark.skipif(NODE is None, reason="needs node")

# The browser around the script: `chats` as {uuid: {listed, message, status}}; prints what was
# fetched and what was downloaded. No localStorage: a script that touched it would fail.
BROWSER = """
const chats = JSON.parse(process.argv[2]);
const fetched = [], downloads = [];
const answer = (status, body) => ({ status, headers: { get: () => null }, json: async () => body });
globalThis.window = {};
globalThis.setTimeout = (done) => { queueMicrotask(done); };
globalThis.fetch = async (path) => {
  if (path === "/api/organizations") return answer(200, [{ uuid: "org", name: "Org" }]);
  const uuid = path.match(/chat_conversations\\/([^?]+)/)?.[1];
  if (!uuid) return answer(200, Object.entries(chats).map(([uuid, c]) => ({ uuid, updated_at: c.listed })));
  fetched.push(uuid);
  const c = chats[uuid];
  return answer(c.status || 200, { uuid, chat_messages: [{ created_at: c.message || c.listed }] });
};
globalThis.Blob = class { constructor(parts) { this.text = parts.join(""); } };
globalThis.URL = { createObjectURL: (blob) => { downloads.push(JSON.parse(blob.text).map((c) => c.uuid)); return ""; } };
globalThis.document = { createElement: () => ({ click() {}, remove() {} }), body: { appendChild() {} } };
for (const name of ["log", "warn", "error"]) console[name] = () => {};
process.on("exit", () => process.stdout.write(JSON.stringify({ fetched, downloads })));
"""


def _run(tmp_path, chats: dict, since: str | None = None) -> dict:
    script, n = re.subn(r"(?m)^  const SINCE = null;$", f"  const SINCE = {json.dumps(since)};",
                        SCRIPT.read_text(encoding="utf-8"))
    assert n == 1
    file = tmp_path / "run.js"
    file.write_text(BROWSER + script, encoding="utf-8")
    done = subprocess.run([NODE, str(file), json.dumps(chats)], capture_output=True, text=True,
                          check=True, timeout=60)
    return json.loads(done.stdout)


OLD, MID, NEW = (f"2026-12-0{day}T10:00:00.123456Z" for day in (1, 2, 3))


def test_without_since_it_fetches_every_chat_oldest_first(tmp_path):
    ran = _run(tmp_path, {"new": {"listed": NEW}, "old": {"listed": OLD}, "mid": {"listed": MID}})
    assert ran == {"fetched": ["old", "mid", "new"], "downloads": [["old", "mid", "new"]]}


def test_since_leaves_out_what_did_not_change_after_it(tmp_path):
    ran = _run(tmp_path, {"new": {"listed": NEW}, "old": {"listed": OLD}, "mid": {"listed": MID}},
               since=MID)
    assert ran == {"fetched": ["new"], "downloads": [["new"]]}


def test_nothing_new_downloads_nothing(tmp_path):
    assert _run(tmp_path, {"old": {"listed": OLD}}, since=NEW) == {"fetched": [], "downloads": []}


def test_a_failed_chat_ends_the_run_and_keeps_what_was_fetched(tmp_path):
    # A newer chat in the file would move the next SINCE past the failed one.
    ran = _run(tmp_path, {"old": {"listed": OLD}, "mid": {"listed": MID, "status": 403},
                          "new": {"listed": NEW}})
    assert ran == {"fetched": ["old", "mid"], "downloads": [["old"]]}


def test_a_chat_deleted_meanwhile_does_not_end_the_run(tmp_path):
    ran = _run(tmp_path, {"old": {"listed": OLD, "status": 404}, "new": {"listed": NEW}})
    assert ran["downloads"] == [["new"]]


def test_a_chat_that_goes_on_meanwhile_waits_for_the_next_run(tmp_path):
    # Its new message would move the next SINCE past chats changed after the listing.
    ran = _run(tmp_path, {"old": {"listed": OLD, "message": "2026-12-03T10:05:00Z"},
                          "new": {"listed": NEW}})
    assert ran["downloads"] == [["new"]]
