// spine_app/web/static/claude_chat_export.js
(async () => {
  // Only chats changed after this time are fetched. Spine fills in the time of the newest message
  // it has imported from this source. To download ALL chats, set it to null:
  //   const SINCE = null;
  const SINCE = null;
  // The source in Spine this script is for; the downloaded file carries its name. Add the file to
  // that source only: in another one its time would make later downloads leave out chats.
  const SOURCE = "";

  // Paste into the DevTools Console on a logged-in claude.ai tab. Downloads a dated file
  // claude-export-<SOURCE>-<YYYY-MM-DD>.json (an array of the fetched conversations). Runs in the
  // browser context, so it passes Cloudflare + auth + any corporate TLS proxy. No sessionKey, no
  // extension. It calls claude.ai's internal API; it does not scrape the page.
  //
  // Nothing is remembered in the browser: copy the script anew from Spine each time, once the
  // last download is imported. An older copy fetches more than needed, never less. A download
  // that never reached Spine is simply fetched again.
  //
  // Each conversation is fetched with rendering_mode=messages&render_all_tools=true: its messages
  // come with a `content` array of typed blocks (text, thinking, tool_use, tool_result), so the
  // pipeline takes the answer from the text blocks alone. The older rendering_mode=raw gave one
  // flat `text` per message with thinking and "not supported on your device" placeholders mixed
  // in; the claude-chat normalizer now rejects such files ("old console format").
  //
  // One source in Spine per account and organization, as SINCE is the source's. Multiple orgs:
  // set window.CLAUDE_EXPORT_ORG to the right uuid first.
  //
  // Rate-limiting is conservative ON PURPOSE: the API has rate limits + security monitoring, and
  // bulk reads are not its intended use. A slower export is fine. Err slow.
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
      throw Object.assign(new Error(`GET ${path} -> ${r.status}`), { status: r.status });
    }
  }

  console.log("Fetching organizations…");
  const orgs = await getJSON("/api/organizations");
  if (!Array.isArray(orgs) || !orgs.length) throw new Error("no organizations");
  const ORG = window.CLAUDE_EXPORT_ORG || orgs[0].uuid;
  console.log("orgs:", orgs.map((o) => `${o.name} (${o.uuid})`).join(", "), "-> using", ORG);

  const since = SINCE === null ? null : new Date(SINCE);
  if (since && isNaN(since)) throw new Error(`SINCE is no time: ${SINCE}`);
  console.log(since ? `fetching chats changed after ${SINCE}` : "fetching ALL chats (SINCE is null)");

  console.log("Listing conversations…");
  // Assumes this endpoint returns ALL conversations in one un-paginated response. If claude.ai
  // ever caps/pages it, conversations beyond the cap are never listed -> never fetched. Eyeball
  // the printed count on the first run (spec §7) and add pagination here if it looks truncated.
  const list = await getJSON(`/api/organizations/${ORG}/chat_conversations`);
  const metas = Array.isArray(list) ? list : list.data || list.conversations || [];
  console.log(`conversations: ${metas.length}`);

  // Oldest first, ending at the first failure: the next SINCE is the newest message of this file,
  // so nothing older than it may be missing.
  const changed = metas.filter((c) => !since || !(new Date(c.updated_at) <= since))
    .sort((a, b) => new Date(a.updated_at) - new Date(b.updated_at));
  const listedUntil = Math.max(...changed.map((c) => +new Date(c.updated_at)));
  console.log(`to fetch: ${changed.length}, unchanged: ${metas.length - changed.length}`);

  const out = [];
  let stopped = false;
  for (let i = 0; i < changed.length; i++) {
    const c = changed[i];
    if (i) await sleep(pause());
    let conv;
    try {
      conv = await getJSON(`/api/organizations/${ORG}/chat_conversations/${c.uuid}?tree=True&rendering_mode=messages&render_all_tools=true`);
    } catch (e) {
      if (e.status === 404) { console.warn(`  ${c.uuid} is gone (deleted meanwhile?), left out`); continue; }
      console.error(`  ${c.uuid} FAILED: ${e.message}`);
      stopped = true;
      break;
    }
    // A chat that went on since the listing waits for the next run: its new message would move
    // the next SINCE past other chats changed meanwhile. (1 s: updated_at lags a little.)
    if ((conv.chat_messages || []).some((m) => new Date(m.created_at) > listedUntil + 1000)) {
      console.log(`  ${c.uuid} has a message newer than the listing, left for the next run`);
      continue;
    }
    if (c.project_uuid && conv.project_uuid === undefined) conv.project_uuid = c.project_uuid;
    out.push(conv);
    console.log(`  [${i + 1}/${changed.length}] ${c.uuid} (${(conv.chat_messages || []).length} msgs)`);
  }

  if (stopped) console.error("STOPPED at the failed chat. Import what was downloaded, then copy the script anew from Spine to go on from there.");
  if (!out.length) { console.log("Nothing to download."); return; }

  const fname = `claude-export-${SOURCE && SOURCE + "-"}${new Date().toISOString().slice(0, 10)}.json`;
  const blob = new Blob([JSON.stringify(out, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = fname;
  document.body.appendChild(a);
  a.click();
  a.remove();
  console.log(`Done. Downloaded ${fname} with ${out.length} conversations.`);
})();
