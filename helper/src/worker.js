// Fanair / Network Doctor helper chatbot. One HTML page + a tiny JSON API, served from one Cloudflare Worker.
//
// Cost design (why this gets cheaper the more you use it):
//   1. Every question is embedded via Workers AI (~free: 100k embeddings/day).
//   2. We search the cache (D1 table `qa`) for a semantically similar past question.
//   3. If similar enough (>=0.86 cosine), we RETURN the cached answer - ZERO Anthropic API calls.
//   4. Only on a cache miss do we call Claude - defaulting to the cheapest model (Haiku), escalating to
//      Sonnet/Opus only for hard questions.
//   5. Every new Q&A is embedded and stored, so repeat questions are permanently free from then on.
// Context about Rakesh's projects (Network Doctor, FanAir ERP, DPDP work, etc.) is pulled from the
// `knowledge` table and included as system context - he can add facts/notes/fixes via the UI; those
// become part of the bot's knowledge for every future question.

const MODEL_HAIKU  = "claude-haiku-5-5";
const MODEL_SONNET = "claude-sonnet-5-6";
const MODEL_OPUS   = "claude-opus-5-6";
const CACHE_THRESHOLD = 0.86; // cosine similarity above which we trust a cached answer

let _schema = false;
async function ensureSchema(env) {
  if (_schema || !env.DB) return;
  try {
    await env.DB.exec("CREATE TABLE IF NOT EXISTS qa (id INTEGER PRIMARY KEY AUTOINCREMENT, q TEXT, a TEXT, embedding BLOB, model TEXT, ts INTEGER, hits INTEGER DEFAULT 0)");
    await env.DB.exec("CREATE TABLE IF NOT EXISTS knowledge (id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT, body TEXT, embedding BLOB, ts INTEGER)");
    await env.DB.exec("CREATE TABLE IF NOT EXISTS messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, role TEXT, content TEXT, ts INTEGER)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session)");
    _schema = true;
  } catch (e) {}
}

function json(x, status = 200) {
  return new Response(JSON.stringify(x), { status, headers: { "content-type": "application/json" } });
}

function unauthorized() { return json({ error: "sign in first" }, 401); }

// Convert a Float32 embedding to Uint8 bytes for D1 BLOB storage
function floatsToBytes(arr) { return new Uint8Array(new Float32Array(arr).buffer); }
function bytesToFloats(buf) {
  if (!buf) return null;
  const a = buf instanceof ArrayBuffer ? new Uint8Array(buf) : new Uint8Array(buf);
  return Array.from(new Float32Array(a.buffer, a.byteOffset, a.byteLength / 4));
}
function cosine(a, b) {
  if (!a || !b || a.length !== b.length) return 0;
  let dot = 0, na = 0, nb = 0;
  for (let i = 0; i < a.length; i++) { dot += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i]; }
  const d = Math.sqrt(na) * Math.sqrt(nb);
  return d === 0 ? 0 : dot / d;
}

async function embed(env, text) {
  try {
    const r = await env.AI.run("@cf/baai/bge-base-en-v1.5", { text: [text] });
    return r.data && r.data[0] ? r.data[0] : null;
  } catch (e) { return null; }
}

// Decide which Anthropic model to use. Heuristic by length + keywords - cheap for simple things, big only
// when the question actually needs reasoning (code, debug, long explanation). Owner can override in UI.
function pickModel(q) {
  const s = (q || "").toLowerCase();
  if (s.length > 400 || /debug|why.*(error|fail|crash|bug)|explain|refactor|optimi[sz]e|design/.test(s)) return MODEL_SONNET;
  if (/write .*code|implement|build me|architect|plan .*project/.test(s)) return MODEL_OPUS;
  return MODEL_HAIKU;
}

// System prompt baked with Rakesh's context. Grows (via `knowledge` table) as he saves notes/fixes.
async function systemContext(env) {
  const rows = await env.DB.prepare("SELECT topic,body FROM knowledge ORDER BY ts DESC LIMIT 40").all();
  const k = (rows.results || []).map(r => `# ${r.topic}\n${r.body}`).join("\n\n---\n\n");
  return [
    "You are Rakesh's personal technical assistant. Rakesh is an IT & ERP executive at Sun Home Appliances (brand: Fanair), Ghiloth, Alwar, Rajasthan.",
    "He runs several projects you help with: Network Doctor (office-network app + child/phone monitoring), FanAir ERP (Google-Sheets-backed web ERP), AutoTrader/Paisa (NSE/Angel One trading bot), Doc Studio (file analyser), his own business Pacheriya Digital.",
    "His stack: Google Workspace Business Starter 43 users, Chrome Enterprise Core, Sophos XDR 25 users, MikroTik router, Realme/Pixel phones, Windows PCs on the Ghiloth LAN.",
    "He prefers: short compact replies with section headers + bold, end with ONE single high-value next step, be honest and verify facts, use Indian digit grouping for rupees (lakh/crore commas), never invent data.",
    "He is on the Claude Pro weekly limit so brevity matters.",
    "Below is the project knowledge base that he has built up over time - treat it as authoritative facts about his world:",
    "",
    k || "(no notes saved yet)",
  ].join("\n");
}

async function callClaude(env, model, system, history, userMsg) {
  const r = await fetch("https://api.anthropic.com/v1/messages", {
    method: "POST",
    headers: {
      "x-api-key": env.ANTHROPIC_API_KEY,
      "anthropic-version": "2023-06-01",
      "content-type": "application/json",
    },
    body: JSON.stringify({
      model, max_tokens: 1500, system,
      messages: [...history, { role: "user", content: userMsg }],
    }),
  });
  if (!r.ok) {
    const txt = await r.text();
    return { error: `Claude API ${r.status}: ${txt.slice(0, 200)}` };
  }
  const j = await r.json();
  const text = (j.content || []).map(b => b.text || "").join("");
  return { text, model, usage: j.usage || {} };
}

function auth(req, env) {
  const h = req.headers.get("x-helper-pass") || "";
  return env.HELPER_PASSWORD && h && h === env.HELPER_PASSWORD;
}

async function handleChat(req, env) {
  if (!auth(req, env)) return unauthorized();
  if (!env.ANTHROPIC_API_KEY) return json({ error: "ANTHROPIC_API_KEY not set on the Worker - run `wrangler secret put ANTHROPIC_API_KEY`" }, 500);
  const b = await req.json().catch(() => ({}));
  const session = String(b.session || "default").slice(0, 60);
  const userMsg = String(b.message || "").trim();
  const forceModel = String(b.model || "").trim();
  const noCache = b.noCache === true;
  if (!userMsg) return json({ error: "empty message" }, 400);

  // 1) semantic cache lookup
  const emb = await embed(env, userMsg);
  let cacheHit = null;
  if (emb && !noCache) {
    const rows = await env.DB.prepare("SELECT id,q,a,embedding,model,hits FROM qa ORDER BY id DESC LIMIT 200").all();
    let best = { score: 0, row: null };
    for (const r of rows.results || []) {
      const e = bytesToFloats(r.embedding);
      const score = cosine(emb, e);
      if (score > best.score) best = { score, row: r };
    }
    if (best.row && best.score >= CACHE_THRESHOLD) cacheHit = { ...best.row, score: best.score };
  }

  // log the user message
  await env.DB.prepare("INSERT INTO messages (session,role,content,ts) VALUES (?,?,?,?)")
    .bind(session, "user", userMsg, Date.now()).run();

  if (cacheHit) {
    await env.DB.prepare("UPDATE qa SET hits = hits + 1 WHERE id = ?").bind(cacheHit.id).run();
    await env.DB.prepare("INSERT INTO messages (session,role,content,ts) VALUES (?,?,?,?)")
      .bind(session, "assistant", cacheHit.a, Date.now()).run();
    return json({ text: cacheHit.a, model: "cache", cached: true, similarity: cacheHit.score, saved_call: true });
  }

  // 2) real Claude call
  const histRows = await env.DB.prepare("SELECT role,content FROM messages WHERE session=? ORDER BY id DESC LIMIT 20").bind(session).all();
  const history = (histRows.results || []).reverse().slice(-10).map(r => ({ role: r.role, content: r.content }));
  const system = await systemContext(env);
  const model = forceModel || pickModel(userMsg);
  const out = await callClaude(env, model, system, history, userMsg);
  if (out.error) return json({ error: out.error }, 502);

  await env.DB.prepare("INSERT INTO messages (session,role,content,ts) VALUES (?,?,?,?)")
    .bind(session, "assistant", out.text, Date.now()).run();
  // 3) cache the new Q&A
  if (emb) {
    await env.DB.prepare("INSERT INTO qa (q,a,embedding,model,ts,hits) VALUES (?,?,?,?,?,0)")
      .bind(userMsg, out.text, floatsToBytes(emb), out.model, Date.now()).run();
  }
  return json({ text: out.text, model: out.model, cached: false, usage: out.usage });
}

async function handleKnowledge(req, env) {
  if (!auth(req, env)) return unauthorized();
  if (req.method === "GET") {
    const r = await env.DB.prepare("SELECT id,topic,body,ts FROM knowledge ORDER BY id DESC").all();
    return json({ items: r.results || [] });
  }
  if (req.method === "POST") {
    const b = await req.json().catch(() => ({}));
    const topic = String(b.topic || "").trim().slice(0, 120);
    const body = String(b.body || "").trim().slice(0, 8000);
    if (!topic || !body) return json({ error: "need topic + body" }, 400);
    const emb = await embed(env, `${topic}\n${body}`);
    await env.DB.prepare("INSERT INTO knowledge (topic,body,embedding,ts) VALUES (?,?,?,?)")
      .bind(topic, body, emb ? floatsToBytes(emb) : null, Date.now()).run();
    return json({ ok: true });
  }
  if (req.method === "DELETE") {
    const b = await req.json().catch(() => ({}));
    await env.DB.prepare("DELETE FROM knowledge WHERE id = ?").bind(Number(b.id)).run();
    return json({ ok: true });
  }
  return json({ error: "method" }, 405);
}

async function handleStats(req, env) {
  if (!auth(req, env)) return unauthorized();
  const qa = await env.DB.prepare("SELECT COUNT(*) AS n, SUM(hits) AS h FROM qa").first();
  const kn = await env.DB.prepare("SELECT COUNT(*) AS n FROM knowledge").first();
  const ms = await env.DB.prepare("SELECT COUNT(*) AS n FROM messages").first();
  return json({
    cached_qa: qa ? qa.n : 0,
    cache_hits_served_free: qa ? (qa.h || 0) : 0,
    knowledge_notes: kn ? kn.n : 0,
    total_messages: ms ? ms.n : 0,
  });
}

async function handleHistory(req, env, url) {
  if (!auth(req, env)) return unauthorized();
  const session = url.searchParams.get("session") || "default";
  const rows = await env.DB.prepare("SELECT role,content,ts FROM messages WHERE session=? ORDER BY id DESC LIMIT 100").bind(session).all();
  return json({ messages: (rows.results || []).reverse() });
}

export default {
  async fetch(req, env) {
    await ensureSchema(env);
    const url = new URL(req.url);
    const p = url.pathname;
    try {
      if (p === "/" || p === "/index.html") return new Response(HTML, { headers: { "content-type": "text/html; charset=utf-8" } });
      if (p === "/api/chat" && req.method === "POST") return handleChat(req, env);
      if (p === "/api/knowledge") return handleKnowledge(req, env);
      if (p === "/api/stats") return handleStats(req, env);
      if (p === "/api/history") return handleHistory(req, env, url);
      return new Response("not found", { status: 404 });
    } catch (e) {
      return json({ error: "server error", detail: String(e) }, 500);
    }
  },
};

// --- single-page chat UI (responsive, mobile + PC) ---
const HTML = `<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Rakesh · Helper</title>
<style>
  :root{--b:#1d4ed8;--bg:#f8fafc;--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--you:#dbeafe;--bot:#f1f5f9;--ok:#15803d;--warn:#b45309}
  *{box-sizing:border-box}
  html,body{margin:0;height:100%;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:var(--ink);background:#fff}
  body{display:flex;flex-direction:column;height:100dvh}
  header{background:var(--b);color:#fff;padding:10px 14px;display:flex;align-items:center;gap:10px}
  header .t{font-weight:700;flex:1;font-size:15px}
  header .stat{font-size:11px;opacity:.9}
  header button{background:rgba(255,255,255,.18);color:#fff;border:0;border-radius:6px;padding:6px 10px;font-size:12px}
  #chat{flex:1;overflow:auto;padding:14px;background:var(--bg)}
  .msg{max-width:88%;padding:9px 12px;border-radius:12px;margin:6px 0;white-space:pre-wrap;word-wrap:break-word;font-size:14px;line-height:1.45}
  .you{background:var(--you);margin-left:auto;border-bottom-right-radius:4px}
  .bot{background:var(--bot);margin-right:auto;border-bottom-left-radius:4px}
  .meta{font-size:10px;color:var(--mut);margin-top:2px}
  .meta .free{color:var(--ok);font-weight:700}
  footer{padding:8px;border-top:1px solid var(--line);background:#fff;padding-bottom:calc(8px + env(safe-area-inset-bottom))}
  .row{display:flex;gap:6px;align-items:flex-end}
  textarea{flex:1;min-height:44px;max-height:140px;resize:none;padding:10px;border:1px solid var(--line);border-radius:8px;font-size:15px;font-family:inherit}
  .send{background:var(--b);color:#fff;border:0;border-radius:8px;padding:0 16px;height:44px;font-weight:600;font-size:14px}
  .send:disabled{background:var(--mut)}
  dialog{border:0;border-radius:10px;padding:18px;max-width:420px;width:92%}
  dialog::backdrop{background:rgba(0,0,0,.4)}
  dialog h3{margin:0 0 8px;color:var(--b)}
  dialog input,dialog textarea{width:100%;padding:10px;border:1px solid var(--line);border-radius:6px;font-size:14px;margin-top:6px;font-family:inherit}
  dialog .actions{display:flex;gap:8px;justify-content:flex-end;margin-top:12px}
  dialog button{padding:8px 14px;border:0;border-radius:6px;font-size:13px;cursor:pointer}
  .primary{background:var(--b);color:#fff}
  .ghost{background:var(--bg)}
  .kb-item{border:1px solid var(--line);border-radius:6px;padding:8px;margin:6px 0;font-size:12px}
  .kb-topic{font-weight:700;color:var(--b)}
  @media (max-width:600px){header .stat{display:none}}
</style></head><body>

<header>
  <div class="t">Rakesh · Helper</div>
  <div class="stat" id="stat">—</div>
  <button onclick="openKB()">Notes</button>
  <button onclick="openPass()">Pass</button>
</header>

<div id="chat"></div>

<footer>
  <div class="row">
    <textarea id="input" placeholder="Ask anything about your projects..." rows="1" onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();send()}"></textarea>
    <button class="send" id="sendBtn" onclick="send()">Send</button>
  </div>
</footer>

<dialog id="dPass">
  <h3>Helper password</h3>
  <p style="margin:0;color:#64748b;font-size:13px">Enter the HELPER_PASSWORD you set on the Worker. Saved in this browser only.</p>
  <input type="password" id="passIn" placeholder="password">
  <div class="actions">
    <button class="ghost" onclick="dPass.close()">Cancel</button>
    <button class="primary" onclick="savePass()">Save</button>
  </div>
</dialog>

<dialog id="dKB">
  <h3>Project knowledge</h3>
  <p style="margin:0;color:#64748b;font-size:13px">Add facts, fixes, decisions. The bot uses these for every answer.</p>
  <input id="kbTopic" placeholder="Topic (e.g. 'Phone-A9SCX setup')">
  <textarea id="kbBody" rows="4" placeholder="What to remember..."></textarea>
  <div class="actions">
    <button class="ghost" onclick="dKB.close()">Close</button>
    <button class="primary" onclick="addKB()">Add note</button>
  </div>
  <div id="kbList" style="max-height:40vh;overflow:auto;margin-top:10px"></div>
</dialog>

<script>
const chat = document.getElementById('chat');
const input = document.getElementById('input');
const sendBtn = document.getElementById('sendBtn');
const stat = document.getElementById('stat');
const dPass = document.getElementById('dPass');
const dKB = document.getElementById('dKB');
const session = localStorage.getItem('session') || (Math.random().toString(36).slice(2) + Date.now().toString(36));
localStorage.setItem('session', session);

function headers(){
  const h = {'content-type':'application/json'};
  const p = localStorage.getItem('helperPass');
  if (p) h['x-helper-pass'] = p;
  return h;
}

function bubble(text, role, meta){
  const d = document.createElement('div');
  d.className = 'msg ' + (role === 'user' ? 'you' : 'bot');
  d.textContent = text;
  chat.appendChild(d);
  if (meta){
    const m = document.createElement('div');
    m.className = 'meta' + (role === 'user' ? '' : ' bot');
    m.style.marginLeft = role === 'user' ? 'auto' : '0';
    m.innerHTML = meta;
    chat.appendChild(m);
  }
  chat.scrollTop = chat.scrollHeight;
  return d;
}

async function send(){
  const text = input.value.trim();
  if (!text) return;
  if (!localStorage.getItem('helperPass')){ openPass(); return; }
  input.value = ''; input.style.height = 'auto';
  bubble(text, 'user');
  sendBtn.disabled = true; sendBtn.textContent = '...';
  const think = bubble('Thinking…', 'bot');
  try{
    const r = await fetch('/api/chat', { method:'POST', headers: headers(), body: JSON.stringify({ session, message: text }) });
    const j = await r.json();
    if (!r.ok){ think.textContent = 'Error: ' + (j.error || r.status); return; }
    think.textContent = j.text || '(no reply)';
    const metaDiv = document.createElement('div');
    metaDiv.className = 'meta';
    metaDiv.innerHTML = j.cached ? ('<span class="free">free · cached ·</span> similarity ' + (j.similarity*100).toFixed(0) + '%') : ('via ' + j.model);
    chat.appendChild(metaDiv);
    chat.scrollTop = chat.scrollHeight;
    refreshStats();
  }catch(e){ think.textContent = 'Network error: ' + e; }
  finally{ sendBtn.disabled = false; sendBtn.textContent = 'Send'; }
}

input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 140) + 'px'; });

function openPass(){ dPass.showModal(); document.getElementById('passIn').focus(); }
function savePass(){
  const p = document.getElementById('passIn').value.trim();
  if (!p) return;
  localStorage.setItem('helperPass', p);
  dPass.close();
  refreshStats(); loadHistory();
}

function openKB(){
  if (!localStorage.getItem('helperPass')){ openPass(); return; }
  dKB.showModal(); loadKB();
}
async function loadKB(){
  const r = await fetch('/api/knowledge', { headers: headers() });
  const j = await r.json();
  const list = document.getElementById('kbList');
  list.innerHTML = '';
  for (const it of (j.items || [])){
    const d = document.createElement('div'); d.className = 'kb-item';
    d.innerHTML = '<div class="kb-topic">' + escapeHtml(it.topic) + '</div><div>' + escapeHtml(it.body).replace(/\\n/g,'<br>') + '</div>';
    const del = document.createElement('button'); del.textContent='Remove'; del.className='ghost'; del.style.marginTop='4px';
    del.onclick = async () => { await fetch('/api/knowledge', { method:'DELETE', headers: headers(), body: JSON.stringify({ id: it.id }) }); loadKB(); };
    d.appendChild(del);
    list.appendChild(d);
  }
}
async function addKB(){
  const topic = document.getElementById('kbTopic').value.trim();
  const body = document.getElementById('kbBody').value.trim();
  if (!topic || !body) return;
  await fetch('/api/knowledge', { method:'POST', headers: headers(), body: JSON.stringify({ topic, body }) });
  document.getElementById('kbTopic').value=''; document.getElementById('kbBody').value='';
  loadKB();
}

function escapeHtml(s){ return s.replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c])); }

async function refreshStats(){
  if (!localStorage.getItem('helperPass')){ stat.textContent = 'sign in'; return; }
  try{
    const r = await fetch('/api/stats', { headers: headers() });
    if (!r.ok){ stat.textContent = ''; return; }
    const j = await r.json();
    stat.textContent = (j.cache_hits_served_free || 0) + ' free hits · ' + (j.cached_qa || 0) + ' cached · ' + (j.knowledge_notes || 0) + ' notes';
  }catch(e){ stat.textContent = ''; }
}

async function loadHistory(){
  if (!localStorage.getItem('helperPass')) return;
  const r = await fetch('/api/history?session=' + session, { headers: headers() });
  if (!r.ok) return;
  const j = await r.json();
  chat.innerHTML = '';
  for (const m of (j.messages || [])) bubble(m.content, m.role);
}

loadHistory();
refreshStats();
if (!localStorage.getItem('helperPass')) openPass();
</script>
</body></html>`;
