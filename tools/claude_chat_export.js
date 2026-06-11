// tools/claude_chat_export.js
// Paste into the DevTools Console on a logged-in claude.ai tab. Pulls every conversation
// (full message tree) via the internal web-app API and downloads ONE combined
// claude-export.json (an array of conversation objects). Runs in the browser context, so
// it passes Cloudflare + auth + any corporate TLS proxy. No sessionKey, no extension.
//
// Rate-limiting is conservative ON PURPOSE: the API has rate limits + security monitoring,
// and bulk reads are not its intended use. A slower export is fine. Tune the constants if
// you must, but err slow. If you have more than one org, set window.CLAUDE_EXPORT_ORG to
// the right uuid (printed in the org list) before running.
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

  console.log("Listing conversations…");
  const list = await getJSON(`/api/organizations/${ORG}/chat_conversations`);
  const metas = Array.isArray(list) ? list : list.data || list.conversations || [];
  console.log(`conversations: ${metas.length}`);

  const out = [];
  for (let i = 0; i < metas.length; i++) {
    const c = metas[i];
    try {
      const conv = await getJSON(`/api/organizations/${ORG}/chat_conversations/${c.uuid}?tree=True&rendering_mode=raw`);
      if (c.project_uuid && conv && conv.project_uuid === undefined) conv.project_uuid = c.project_uuid;
      out.push(conv);
      console.log(`  [${i + 1}/${metas.length}] ${c.uuid} (${(conv.chat_messages || []).length} msgs)`);
    } catch (e) {
      console.error(`  [${i + 1}/${metas.length}] ${c.uuid} FAILED: ${e.message}`);
    }
    if (i < metas.length - 1) await sleep(pause());
  }

  const blob = new Blob([JSON.stringify(out, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "claude-export.json";
  document.body.appendChild(a);
  a.click();
  a.remove();
  console.log(`Done. Downloaded claude-export.json with ${out.length} conversations.`);
})();
