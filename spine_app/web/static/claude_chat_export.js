// spine_app/web/static/claude_chat_export.js
// Paste into the DevTools Console on a logged-in claude.ai tab. INCREMENTAL: keeps a small
// {conversation_uuid: updated_at} manifest in localStorage (per org) and only full-fetches
// conversations that are NEW or whose updated_at changed since the last run. Downloads a dated
// delta file claude-export-<YYYY-MM-DD>.json (an array of the changed conversations). Runs in the
// browser context, so it passes Cloudflare + auth + any corporate TLS proxy. No sessionKey, no
// extension. It calls claude.ai's internal API; it does not scrape the page.
//
// Each conversation is fetched with rendering_mode=messages&render_all_tools=true: its messages
// come with a `content` array of typed blocks (text, thinking, tool_use, tool_result), so the
// pipeline takes the answer from the text blocks alone. The older rendering_mode=raw gave one
// flat `text` per message with thinking and "not supported on your device" placeholders mixed
// in; the claude-chat normalizer now rejects such files ("old console format").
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

  // The _v2 key belongs to the content-block fetch: a browser that ran the old raw fetch has
  // no entry under it, so the first run here fetches every conversation again. The old key is
  // left as it is.
  const MANIFEST_KEY = "claude_export_manifest_v2_" + ORG;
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
  // Assumes this endpoint returns ALL conversations in one un-paginated response. If claude.ai
  // ever caps/pages it, conversations beyond the cap are never listed -> never fetched. Eyeball
  // the printed count on the first run (spec §7) and add pagination here if it looks truncated.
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
      const conv = await getJSON(`/api/organizations/${ORG}/chat_conversations/${c.uuid}?tree=True&rendering_mode=messages&render_all_tools=true`);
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
  catch (e) { console.warn("could not persist manifest (next run will re-fetch everything):", e.message); }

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
