# claude.ai Incremental Export Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make the weekly claude.ai bulk export incremental — fetch only changed/new conversations, ingest a folder of dated delta files idempotently.

**Architecture:** Two changes, no SSOT/schema/sink touch. (1) The browser-console snippet keeps a per-org `{uuid: updated_at}` manifest in `localStorage` and full-fetches only conversations whose `updated_at` changed, downloading a dated delta file. (2) The claude-chat normalizer's `files_glob` widens to `claude-export*.json` so a folder of weekly deltas ingests; turn-level content-hash idempotency makes re-sending a whole changed conversation lossless.

**Tech Stack:** Python 3 (stdlib-only core, pytest), browser JavaScript (DevTools console snippet).

**Spec:** `docs/superpowers/specs/2026-06-15-claude-chat-incremental-export-design.md`

---

### Task 1: Folder-of-deltas ingest (`files_glob`)

**Files:**
- Modify: `spine/normalizer/claude_chat.py:30`
- Test: `tests/test_ingest_claude_chat.py`

- [ ] **Step 1: Write the failing test**

Append to `tests/test_ingest_claude_chat.py`:

```python
# --- incremental export: a folder of dated delta files ingests idempotently ---

DOC_GROW = compute_document_id("claude-chat", "cccccccc-cccc-cccc-cccc-cccccccccccc")

_GROW_WEEK1 = """\
[{"uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc", "name": "Growing chat", "created_at": "2026-06-01T10:00:00.000Z", "project_uuid": null, "chat_messages": [
  {"uuid": "g1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-06-01T10:00:01.000Z", "text": "Week one question", "attachments": [], "files": []},
  {"uuid": "g2", "parent_message_uuid": "g1", "sender": "assistant", "index": 1, "created_at": "2026-06-01T10:00:02.000Z", "text": "Week one answer", "attachments": [], "files": []}
]}]
"""

_GROW_WEEK2 = """\
[{"uuid": "cccccccc-cccc-cccc-cccc-cccccccccccc", "name": "Growing chat", "created_at": "2026-06-01T10:00:00.000Z", "project_uuid": null, "chat_messages": [
  {"uuid": "g1", "parent_message_uuid": "00000000-0000-4000-8000-000000000000", "sender": "human", "index": 0, "created_at": "2026-06-01T10:00:01.000Z", "text": "Week one question", "attachments": [], "files": []},
  {"uuid": "g2", "parent_message_uuid": "g1", "sender": "assistant", "index": 1, "created_at": "2026-06-01T10:00:02.000Z", "text": "Week one answer", "attachments": [], "files": []},
  {"uuid": "g3", "parent_message_uuid": "g2", "sender": "human", "index": 2, "created_at": "2026-06-08T10:00:03.000Z", "text": "Week two question", "attachments": [], "files": []},
  {"uuid": "g4", "parent_message_uuid": "g3", "sender": "assistant", "index": 3, "created_at": "2026-06-08T10:00:04.000Z", "text": "Week two answer", "attachments": [], "files": []}
]}]
"""


def test_folder_of_delta_files_ingests_growth_idempotently(tmp_path):
    d = tmp_path / "claude-chat"
    d.mkdir()
    # legacy baseline filename + a dated weekly delta of the SAME conversation, grown
    (d / "claude-export.json").write_text(_GROW_WEEK1, encoding="utf-8")
    (d / "claude-export-2026-06-15.json").write_text(_GROW_WEEK2, encoding="utf-8")
    # a foreign sibling that must NOT be picked up by the glob
    (d / "notbulk.json").write_text('{"foo": 1}', encoding="utf-8")

    log = EventLog(tmp_path / "t.db")
    summary = ingest_path(d, source="claude-chat", log=log, now=ING)

    assert summary.n_files == 2          # both claude-export*.json, not notbulk.json
    assert summary.n_new == 4            # g1,g2 once + g3,g4 from the grown delta
    assert summary.n_duplicate == 2      # g1,g2 re-seen across the two files, deduped

    evs = log.events_for_document(DOC_GROW)
    assert [e.content for e in evs] == [
        "Week one question", "Week one answer", "Week two question", "Week two answer"]
    log.close()
```

- [ ] **Step 2: Run test to verify it fails**

Run: `python -m pytest tests/test_ingest_claude_chat.py::test_folder_of_delta_files_ingests_growth_idempotently -v`
Expected: FAIL — `assert summary.n_files == 2` gets `1`. (With the current exact glob `"claude-export.json"`, only the legacy-named file matches; the dated delta is invisible.)

- [ ] **Step 3: Widen the glob**

In `spine/normalizer/claude_chat.py`, change line 30 from:

```python
    files_glob = "claude-export.json"  # the combined file the export snippet downloads
```

to:

```python
    files_glob = "claude-export*.json"  # combined baseline + dated weekly deltas (claude-export-YYYY-MM-DD.json)
```

- [ ] **Step 4: Run test to verify it passes**

Run: `python -m pytest tests/test_ingest_claude_chat.py::test_folder_of_delta_files_ingests_growth_idempotently -v`
Expected: PASS.

- [ ] **Step 5: Run the full claude-chat suite (no regressions)**

Run: `python -m pytest tests/test_ingest_claude_chat.py tests/test_normalizer_claude_chat.py -v`
Expected: all PASS (the existing single-file `linear.json`/`forks.json` tests still match the widened glob, and the CLI/idempotency tests are unchanged).

- [ ] **Step 6: Commit**

```bash
git add spine/normalizer/claude_chat.py tests/test_ingest_claude_chat.py
git commit -m "feat(claude-chat): ingest a folder of dated delta exports (files_glob claude-export*.json)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 2: Incremental export snippet (`tools/claude_chat_export.js`)

**Files:**
- Modify: `tools/claude_chat_export.js` (full rewrite of the snippet body)

> No automated test: the project has no JS test harness and this snippet runs only in an authenticated browser behind Cloudflare. It is verified **manually** (Step 2) — that verification is also spec §7 ground-truth checks 1 (`updated_at` on the list meta) and 2 (`localStorage` persists).

- [ ] **Step 1: Replace the snippet with the incremental version**

Overwrite `tools/claude_chat_export.js` with exactly:

```javascript
// tools/claude_chat_export.js
// Paste into the DevTools Console on a logged-in claude.ai tab. INCREMENTAL: keeps a small
// {conversation_uuid: updated_at} manifest in localStorage (per org) and only full-fetches
// conversations that are NEW or whose updated_at changed since the last run. Downloads a dated
// delta file claude-export-<YYYY-MM-DD>.json (an array of the changed conversations). Runs in the
// browser context, so it passes Cloudflare + auth + any corporate TLS proxy. No sessionKey, no
// extension. It calls claude.ai's internal API; it does not scrape the page.
//
// State lives in localStorage, NOT in this pasted code — paste the SAME snippet every week, no
// date or other input to supply. Lost/cleared manifest -> automatic full baseline (idempotent
// ingest dedups, so never data loss). Force a full re-baseline: set window.CLAUDE_EXPORT_FULL =
// true before running. Multiple orgs: set window.CLAUDE_EXPORT_ORG to the right uuid first.
//
// Rate-limiting is conservative ON PURPOSE: the API has rate limits + security monitoring, and
// bulk reads are not its intended use. A slower export is fine. Err slow.
(async () => {
  const DELAY_MS = 3000;          // base pause between conversation fetches
  const JITTER_MS = 1500;         // + random 0..JITTER added to each pause
  const MAX_RETRIES = 6;          // retries on 429 / 5xx
  const BACKOFF_BASE_MS = 5000;   // exponential backoff base when no Retry-After

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pause = () => DELAY_MS + Math.floor(Math.random() * JITTER_MS);

  async function getJSON(path) {
    for (let attempt = 0; ; attempt++) {
      const r = await fetch(path, { headers: { accept: "application/json" }, credentials: "include" });
      if (r.status === 200) return r.json();
      if ((r.status === 429 || r.status >= 500) && attempt < MAX_RETRIES) {
        const ra = parseInt(r.headers.get("retry-after") || "0", 10);
        const wait = ra > 0 ? ra * 1000 : BACKOFF_BASE_MS * Math.pow(2, attempt);
        console.warn(`  ${r.status} on ${path} — backing off ${Math.round(wait / 1000)}s (attempt ${attempt + 1}/${MAX_RETRIES})`);
        await sleep(wait);
        continue;
      }
      throw new Error(`GET ${path} -> ${r.status}`);
    }
  }

  console.log("Fetching organizations…");
  const orgs = await getJSON("/api/organizations");
  if (!Array.isArray(orgs) || !orgs.length) throw new Error("no organizations");
  const ORG = window.CLAUDE_EXPORT_ORG || orgs[0].uuid;
  console.log("orgs:", orgs.map((o) => `${o.name} (${o.uuid})`).join(", "), "-> using", ORG);

  const MANIFEST_KEY = "claude_export_manifest_" + ORG;
  const FULL = window.CLAUDE_EXPORT_FULL === true;
  let manifest = {};
  if (!FULL) {
    try { manifest = JSON.parse(localStorage.getItem(MANIFEST_KEY) || "{}"); }
    catch (e) { console.warn("manifest unreadable — full baseline:", e.message); manifest = {}; }
  }
  console.log(FULL
    ? "FULL re-baseline (window.CLAUDE_EXPORT_FULL)"
    : `manifest: ${Object.keys(manifest).length} known conversations`);

  console.log("Listing conversations…");
  const list = await getJSON(`/api/organizations/${ORG}/chat_conversations`);
  const metas = Array.isArray(list) ? list : list.data || list.conversations || [];
  console.log(`conversations: ${metas.length}`);

  const out = [];
  const newManifest = {};
  let fetched = 0, skipped = 0;
  for (let i = 0; i < metas.length; i++) {
    const c = metas[i];
    const changed = FULL || !(c.uuid in manifest) || manifest[c.uuid] !== c.updated_at;
    if (!changed) {
      newManifest[c.uuid] = c.updated_at;            // carry forward unchanged
      skipped++;
      continue;
    }
    try {
      const conv = await getJSON(`/api/organizations/${ORG}/chat_conversations/${c.uuid}?tree=True&rendering_mode=raw`);
      if (c.project_uuid && conv && conv.project_uuid === undefined) conv.project_uuid = c.project_uuid;
      out.push(conv);
      newManifest[c.uuid] = c.updated_at;            // advance manifest only on success
      fetched++;
      console.log(`  [${fetched}] changed ${c.uuid} (${(conv.chat_messages || []).length} msgs)`);
    } catch (e) {
      if (c.uuid in manifest) newManifest[c.uuid] = manifest[c.uuid];  // keep old -> retry next run
      console.error(`  changed ${c.uuid} FAILED: ${e.message} (will retry next run)`);
    }
    if (i < metas.length - 1) await sleep(pause());
  }

  try { localStorage.setItem(MANIFEST_KEY, JSON.stringify(newManifest)); }
  catch (e) { console.warn("could not persist manifest:", e.message); }

  console.log(`fetched ${fetched} changed, skipped ${skipped} unchanged.`);
  if (!out.length) { console.log("No changes since last run — nothing to download."); return; }

  const fname = `claude-export-${new Date().toISOString().slice(0, 10)}.json`;
  const blob = new Blob([JSON.stringify(out, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  console.log(`Done. Downloaded ${fname} with ${out.length} conversations.`);
})();
```

- [ ] **Step 2: Manual verification on claude.ai**

On a logged-in https://claude.ai tab, DevTools → Console:

1. **Baseline:** paste the snippet, run. Confirm it logs the conversation count, fetches each, and downloads `claude-export-<today>.json` with all conversations. Then run in the console:
   `localStorage.getItem("claude_export_manifest_" + (window.CLAUDE_EXPORT_ORG || (await (await fetch("/api/organizations",{credentials:"include"})).json())[0].uuid))`
   Expected: a JSON string `{uuid: updated_at, …}` — confirms the meta carries `updated_at` (spec §7 check 1) and `localStorage` was written (check 2).
2. **No-change run:** immediately re-paste and run. Expected: `No changes since last run — nothing to download.` and **no** file downloaded.
3. **Delta run:** send a message in one existing chat (changing its `updated_at`), re-run. Expected: it fetches **only** that conversation and downloads a small `claude-export-<today>.json`.
4. **Re-baseline:** run `window.CLAUDE_EXPORT_FULL = true;` then the snippet. Expected: it re-fetches everything and downloads a full delta.

- [ ] **Step 3: Commit**

```bash
git add tools/claude_chat_export.js
git commit -m "feat(claude-chat): incremental export — localStorage manifest, only fetch changed convs, dated delta file

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 3: Docs + config for the incremental routine

**Files:**
- Modify: `docs/claude-chat-import.md`
- Modify: `spine.toml.example:13`, `spine.toml.example:28`

- [ ] **Step 1: Update the "what you get" bullet**

In `docs/claude-chat-import.md`, replace:

```markdown
- **One file, all chats.** The snippet downloads a single `claude-export.json` (a JSON array of
  full conversations, each with its complete message tree).
```

with:

```markdown
- **Incremental delta files.** The snippet downloads a dated `claude-export-<YYYY-MM-DD>.json` (a
  JSON array of conversations). The **first** run (or after `window.CLAUDE_EXPORT_FULL = true`)
  is a full baseline; later runs contain only conversations that changed since the last run. It
  remembers what it has seen in your browser's `localStorage` (per org) — you paste the **same**
  snippet every time, with no date or other input to supply.
```

- [ ] **Step 2: Update Step 1 (export) to describe the incremental behavior**

In `docs/claude-chat-import.md`, replace step item 5 under "Step 1":

```markdown
5. When it's done it downloads **`claude-export.json`** (typically to `~/Downloads`).
```

with:

```markdown
5. When it's done it downloads **`claude-export-<today>.json`** (typically to `~/Downloads`). If
   nothing changed since the last run it prints `No changes since last run — nothing to download.`
   and downloads nothing — that's expected. To force a full re-baseline (e.g. on a new browser,
   or after clearing site data), paste `window.CLAUDE_EXPORT_FULL = true;` first, then the snippet.
```

- [ ] **Step 3: Update Step 2 (move the file)**

In `docs/claude-chat-import.md`, replace:

```bash
mkdir -p knowledge/claude-chat
mv ~/Downloads/claude-export.json knowledge/claude-chat/
```

with:

```bash
mkdir -p knowledge/claude-chat
mv ~/Downloads/claude-export-*.json knowledge/claude-chat/   # keep the dated deltas alongside each other
```

- [ ] **Step 4: Replace the "Re-running later" section with the incremental routine**

In `docs/claude-chat-import.md`, replace the whole `## Re-running later` section:

```markdown
## Re-running later

Export and re-ingest whenever you like — it's **idempotent**. Re-importing the same chats is a
no-op; conversations that grew get only their new turns appended; edits/regenerations show up as
new branches. There's no incremental cursor to manage on the export side — just re-run the
snippet and re-ingest.
```

with:

```markdown
## The weekly routine

Suggested cadence: **the end of the week, in the afternoon** — so you start the next
week up to date.

1. Run the snippet (Step 1). A normal week fetches only the handful of changed conversations, so
   it's quick; it downloads a dated `claude-export-<date>.json`.
2. Move it into the folder alongside the previous deltas (Step 2) — the deltas accumulate there.
3. `python -m spine run` (ingest-all → sync), or `python -m spine ingest knowledge/claude-chat`.

The whole pipeline is **idempotent**: ingest reads every `claude-export*.json` in the folder,
dedups turns it has already stored, appends new ones, and records edits/regenerations as branches.
Re-sending a whole changed conversation in a delta is therefore lossless. State on the export side
lives in `localStorage`; if it's ever lost the snippet just does a full baseline next time (a
bigger run, never data loss).
```

- [ ] **Step 5: Update `spine.toml.example` glob comment + path comment**

In `spine.toml.example`, change line 13 from:

```
# chatgpt: conversations.json, claude-code: **/*.jsonl, claude-chat: claude-export.json).
```

to:

```
# chatgpt: conversations.json, claude-code: **/*.jsonl, claude-chat: claude-export*.json).
```

and change line 28 from:

```
path   = "knowledge/claude-chat"          # folder holding claude-export.json (browser-console export)
```

to:

```
path   = "knowledge/claude-chat"          # folder of claude-export*.json deltas (browser-console export)
```

- [ ] **Step 6: Commit**

```bash
git add docs/claude-chat-import.md spine.toml.example
git commit -m "docs(claude-chat): incremental export routine (dated deltas, weekly cadence, folder glob)

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

### Task 4: Record state in `docs/STATE.md`

**Files:**
- Modify: `docs/STATE.md`

- [ ] **Step 1: Add a completed-work block under "Wo wir stehen"**

In `docs/STATE.md`, immediately after the Claude-Chat-Normalizer block (the paragraph ending with the `project_claude_chat_acquisition` memory reference) and before the `**`knowledge/`-Ordner-Konvention`` block, insert:

```markdown
**claude.ai Incremental-Export (Delta + Folder-Ingest) — ✅ ABGESCHLOSSEN (2026-06-15):**
- ✅ **Snippet inkrementell** (`tools/claude_chat_export.js`): pro-Org-Manifest `{uuid: updated_at}`
  im `localStorage`, lädt nur veränderte/neue Konversationen voll, downloadet dated
  `claude-export-<date>.json`; `CLAUDE_EXPORT_FULL`-Re-Baseline; verlorenes Manifest ⇒ Voll-Export
  (idempotent, kein Verlust). Manuell verifiziert (kein JS-Testharness).
- ✅ **Ingest-Ordner** (`spine/normalizer/claude_chat.py`): `files_glob = "claude-export*.json"` ⇒
  ein Ordner Wochen-Deltas ingestiert; Wachstum/Forks idempotent (Turn-Content-Hash). **Einzige**
  Spine-Zeile; Schema/SSOT/Sink byte-gleich. Doku + `spine.toml.example` aktualisiert.
- Spec `docs/superpowers/specs/2026-06-15-claude-chat-incremental-export-design.md`, Plan
  `docs/superpowers/plans/2026-06-15-claude-chat-incremental-export.md`.
```

- [ ] **Step 2: Update the "Nächste Schritte" MCP-Write paragraph (write-MCP is spec'd + deferred)**

In `docs/STATE.md`, replace the `**MCP-Write / Live-Ingest …**` paragraph that begins
`**MCP-Write / Live-Ingest — Brainstorm festgehalten, VERTAGT** (2026-06-07):` with:

```markdown
**MCP-Write / Live-Ingest — DESIGN finalisiert, BAU VERTAGT hinter Bulk-Inkrementell** (2026-06-15):
Strategischer Pivot vom OAuth/Public-Design (`docs/superpowers/specs/2026-06-07-mcp-write-ingest-design.md`,
jetzt DEPRECATED) zu **local-first + Bearer + LAN/VPN** auf dem Mini — Spec
`docs/superpowers/specs/2026-06-15-write-mcp-design.md` (approved-pending-review). Erkenntnis dieser Session:
**Bulk ist der bessere Langzeit-Routinepfad für Quellen mit Export** (Fidelity, echte Zeitstempel,
kein Drift) → daher zuerst Bulk-inkrementell (oben, ✅), dann Write-MCP. Bleibende Nische des
Write-MCP = **export-lose Clients** (OpenWebUI etc.) + selektive Sofort-Saves. **Wiedereinstieg:**
`writing-plans` für die Write-MCP-Spec → §15-Ground-Truth-Checks (FastMCP Bearer/Header, Desktop
Developer-Config) → TDD-Bau.
```

- [ ] **Step 3: Commit**

```bash
git add docs/STATE.md
git commit -m "docs(state): incremental-export DONE; write-MCP design finalized + deferred behind it

Co-Authored-By: Claude Opus 4.8 <noreply@anthropic.com>"
```

---

## Self-Review

**1. Spec coverage:**
- §3.1 snippet incremental (manifest, delta, FULL re-baseline, failed-fetch retry, safe degradation) → Task 2 (full snippet code + manual verification).
- §3.2 `files_glob` folder ingest → Task 1.
- §4 conversation-level delta idempotency → Task 1 test (growth across two delta files of the same conversation).
- §5 routine, cadence, `spine.toml.example` folder path → Task 3.
- §6 tests (folder/growth idempotency in Python; snippet manual) → Task 1 Step 1, Task 2 Step 2.
- §7 ground-truth checks (`updated_at`, `localStorage`) → Task 2 Step 2 manual verification.
- No spec requirement is left without a task.

**2. Placeholder scan:** No "TBD"/"add error handling"/"similar to"; every code step shows complete code and exact commands.

**3. Type/identifier consistency:** `files_glob`, `ingest_path(path, *, source, log, now)`, `IngestSummary.{n_files,n_new,n_duplicate}`, `EventLog.events_for_document`, `compute_document_id` all match `spine/ingest.py`, `spine/log.py`, `spine/schema.py`. JS identifiers (`MANIFEST_KEY`, `manifest`, `newManifest`, `FULL`, `out`, `metas`) are internally consistent. The test reuses existing imports already at the top of `tests/test_ingest_claude_chat.py` (`compute_document_id`, `ingest_path`, `EventLog`).

---

## Execution Handoff

Two execution options:

1. **Subagent-Driven (recommended)** — a fresh subagent per task, with review between tasks.
2. **Inline Execution** — execute tasks in this session with checkpoints.
