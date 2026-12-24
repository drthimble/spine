// spine_app/web/static/claude_chat_export.js
(async () => {
  // To download ALL chats, set this to true.
  const ALL = false;
  // The chats Spine has fetched, each with its state at claude.ai then. Filled in by Spine.
  const KNOWN = {};

  // Paste into the DevTools Console on a logged-in claude.ai tab. Fetches the chats that are new
  // or changed since Spine imported them, from every organization of the account, and downloads
  // them as claude-export-<YYYY-MM-DD>.json (several files for very many; your browser may ask
  // whether to allow that). Runs in the browser context, so it passes
  // Cloudflare + auth + any corporate TLS proxy. No sessionKey, no extension. It calls claude.ai's
  // internal API with GET requests only; it does not scrape the page.
  //
  // Nothing is remembered in the browser: copy the script anew from Spine each time, once the
  // last download is imported. An older copy fetches more than needed, never less. A download
  // that never reached Spine is simply fetched again. One script serves any number of accounts.
  //
  // Each conversation is fetched with rendering_mode=messages&render_all_tools=true: its messages
  // come with a `content` array of typed blocks (text, thinking, tool_use, tool_result), so the
  // pipeline takes the answer from the text blocks alone. The older rendering_mode=raw gave one
  // flat `text` per message with thinking and "not supported on your device" placeholders mixed
  // in; the claude-chat normalizer now rejects such files ("old console format").
  //
  // Rate-limiting is conservative ON PURPOSE: the API has rate limits + security monitoring, and
  // bulk reads are not its intended use. A slower export is fine. Err slow.
  const DELAY_MS = 3000;          // base pause between conversation fetches
  const JITTER_MS = 1500;         // + random 0..JITTER added to each pause
  const MAX_RETRIES = 6;          // retries on 429 / 5xx
  const BACKOFF_BASE_MS = 5000;   // exponential backoff base when no Retry-After
  const MAX_FAILED = 3;           // chats failing in a row before it asks whether claude.ai blocks
  const MAX_IN_A_ROW = 10;        // chats failing in a row that end the run in any case
  const PER_FILE = 500;           // chats per file: a browser cannot build a text of thousands

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const pause = () => DELAY_MS + Math.floor(Math.random() * JITTER_MS);

  async function getJSON(path, retries = MAX_RETRIES) {
    for (let attempt = 0; ; attempt++) {
      const r = await fetch(path, { headers: { accept: "application/json" }, credentials: "include" });
      if (r.status === 200) return r.json();
      if ((r.status === 429 || r.status >= 500) && attempt < retries) {
        const ra = parseInt(r.headers.get("retry-after") || "0", 10);
        const wait = ra > 0 ? ra * 1000 : BACKOFF_BASE_MS * Math.pow(2, attempt);
        console.warn(`  ${r.status} on ${path} — backing off ${Math.round(wait / 1000)}s (attempt ${attempt + 1}/${retries})`);
        await sleep(wait);
        continue;
      }
      throw Object.assign(new Error(`GET ${path} -> ${r.status}`), { status: r.status });
    }
  }

  // Spine notes the account with each chat, the same id claude.ai's official export carries.
  let account = null;
  try { account = (await getJSON("/api/account", 1)).uuid || null; } catch (e) { console.warn(e.message); }
  if (!account) console.warn("claude.ai did not name the account; the chats go without it.");

  const orgs = await getJSON("/api/organizations");
  if (!Array.isArray(orgs) || !orgs.length) throw new Error("no organizations");

  // Assumes this endpoint returns ALL conversations in one un-paginated response. If claude.ai
  // ever caps/pages it, conversations beyond the cap are never listed -> never fetched. Eyeball
  // the printed count on the first run and add pagination here if it looks truncated.
  async function listChats(org, retries) {
    const list = await getJSON(`/api/organizations/${org}/chat_conversations`, retries);
    const metas = Array.isArray(list) ? list : list.data || list.conversations;
    if (!Array.isArray(metas)) throw new Error("claude.ai's list has a new form");
    if (list.has_more) console.error("claude.ai did not list all chats: this script needs an update.");
    return metas;
  }

  const changed = [];
  let listed = 0;
  for (const org of orgs) {
    try {
      const metas = await listChats(org.uuid);
      const wanted = metas.filter((c) => ALL || !c.updated_at || KNOWN[c.uuid] !== c.updated_at);
      listed += metas.length;
      changed.push(...wanted.map((c) => ({ ...c, org: org.uuid })));
      console.log(`${org.name}: ${metas.length} chats, to fetch: ${wanted.length}`);
    } catch (e) {
      console.warn(`${org.name}: its chats cannot be listed, left out (${e.message})`);
    }
  }
  console.log(`to fetch: ${changed.length}, unchanged: ${listed - changed.length}`);

  let out = [], saved = 0;
  function save() {
    if (!out.length) return;
    const fname = `claude-export-${new Date().toISOString().slice(0, 10)}.json`;
    const blob = new Blob([JSON.stringify(out)], { type: "application/json" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = fname;
    document.body.appendChild(a);
    a.click();
    a.remove();
    saved += out.length;
    console.log(`Downloaded ${fname} with ${out.length} conversations.`);
    out = [];
  }

  let failed = 0, inARow = 0, stopped = false;
  for (let i = 0; i < changed.length && !stopped; i++) {
    const c = changed[i];
    if (i) await sleep(pause());
    try {
      const conv = await getJSON(`/api/organizations/${c.org}/chat_conversations/${c.uuid}?tree=True&rendering_mode=messages&render_all_tools=true`);
      if (!Array.isArray(conv.chat_messages)) throw new Error("the answer has no messages");
      if (c.project_uuid && conv.project_uuid === undefined) conv.project_uuid = c.project_uuid;
      // What Spine keeps for the next KNOWN: the state as LISTED. A chat that changes between
      // the listing and this fetch is then fetched once more next time, never missed.
      conv.spine = { version: c.updated_at, account, organization: c.org };
      out.push(conv);
      inARow = 0;
      console.log(`  [${i + 1}/${changed.length}] ${c.uuid} (${conv.chat_messages.length} msgs)`);
      if (out.length >= PER_FILE) save();
    } catch (e) {
      if (e.status === 404) { console.warn(`  ${c.uuid} is gone (deleted meanwhile?), left out`); continue; }
      failed++;
      inARow++;
      console.error(`  ${c.uuid} FAILED: ${e.message}`);
      // Does claude.ai block, or is it these chats? While it still lists, those behind them go on.
      if (inARow === MAX_FAILED) await listChats(c.org, 0).catch(() => { stopped = true; });
      if (inARow >= MAX_IN_A_ROW) stopped = true;
    }
  }
  save();
  if (stopped) console.error(`STOPPED: ${inARow} chats in a row failed. Import what was downloaded, then try again later with the script copied anew from Spine.`);
  else if (failed) console.warn(`${failed} chat${failed === 1 ? "" : "s"} failed and will be fetched next time.`);
  console.log(saved ? `Done: ${saved} conversations.` : "Nothing to download.");
})();
