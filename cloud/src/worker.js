// Network Doctor - Cloud backend (Cloudflare Worker). "No PC at all" (Rakesh, 20 Dec).
//
// The phone agent posts the SAME report files it posts to the PC app, to the SAME paths, so the agent needs NO
// code change - only its "office address" set to this Worker's URL (e.g. https://nd.pacheriya.com). The admin
// mobile app reads from here after signing in with the owner's Google account (no PC-app email/secret).
//
// Auth:
//   - Agent  -> header  X-ND-Report: <REPORT_KEY secret>   (the same key the agent was set up with)
//   - Admin  -> header  Authorization: Bearer <Google ID token>  (or X-ND-User: <id token>)
//              verified against Google + must be the owner email (OWNER_EMAIL secret) and the app's
//              OAuth client (GOOGLE_CLIENT_ID secret).
//
// Storage:  D1 (reports, policies, commands)  +  R2 (screen checks, one object per shot).
// Nothing here uses a PC. Data lives only in this Cloudflare account; back it up with the 3-day job (README).

const JSON_HEADERS = { "Content-Type": "application/json", "Cache-Control": "no-store" };

function json(obj, status = 200, extra = {}) {
  return new Response(JSON.stringify(obj), { status, headers: { ...JSON_HEADERS, ...extra } });
}

function timingSafeEqual(a, b) {
  a = String(a || ""); b = String(b || "");
  if (a.length !== b.length) return false;
  let out = 0;
  for (let i = 0; i < a.length; i++) out |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return out === 0;
}

function agentOk(req, env) {
  return env.REPORT_KEY && timingSafeEqual(req.headers.get("X-ND-Report") || "", env.REPORT_KEY);
}

// Verify a Google ID token and require it to be the owner. Uses Google's tokeninfo endpoint (no crypto libs).
async function adminOk(req, env) {
  let tok = req.headers.get("X-ND-User") || "";
  const auth = req.headers.get("Authorization") || "";
  if (!tok && auth.toLowerCase().startsWith("bearer ")) tok = auth.slice(7).trim();
  if (!tok) return false;
  try {
    const r = await fetch("https://oauth2.googleapis.com/tokeninfo?id_token=" + encodeURIComponent(tok));
    if (!r.ok) return false;
    const info = await r.json();
    const emailOk = info.email && env.OWNER_EMAIL &&
      info.email.toLowerCase() === env.OWNER_EMAIL.toLowerCase() &&
      (info.email_verified === true || info.email_verified === "true");
    // aud must match our OAuth client (accept a comma-separated list for android/web variants)
    const auds = (env.GOOGLE_CLIENT_ID || "").split(",").map((s) => s.trim()).filter(Boolean);
    const audOk = auds.length === 0 || auds.includes(info.aud);
    return !!(emailOk && audOk);
  } catch (_) {
    return false;
  }
}

const KINDS = ["pc", "usage", "conn", "activity", "events", "screennames", "prog", "leak", "auth", "key",
  "health", "heal", "report", "histlog"];

function parseName(name) {
  // names look like pc-<dev>.json, usage-<dev>.json, conn-<dev>.json, activity-<dev>.csv, events-<dev>.csv
  const m = String(name || "").match(/^([a-zA-Z]+)-(.+)\.(json|csv|txt)$/);
  if (!m) return { kind: "", dev: "", ok: false };
  return { kind: m[1], dev: m[2], ok: KINDS.includes(m[1]) };
}

function devParam(url) {
  return (url.searchParams.get("dev") || "").trim();
}

function parseCsv(text) {
  const lines = String(text || "").split(/\r?\n/).filter((l) => l.length);
  if (lines.length < 2) return [];
  const head = lines[0].split(",");
  const out = [];
  for (let i = 1; i < lines.length; i++) {
    const cells = lines[i].split(",");
    const row = {};
    head.forEach((h, j) => (row[h] = (cells[j] || "").replace(/^"|"$/g, "")));
    out.push(row);
  }
  return out;
}

async function readReport(env, dev, name) {
  const row = await env.DB.prepare("SELECT body FROM reports WHERE device=? AND name=?").bind(dev, name).first();
  return row ? row.body : null;
}

function jsonParse(s) { try { return JSON.parse(s); } catch (_) { return null; } }

let _schemaReady = false;
// Self-heal the D1 schema: the live database was created with only the `reports` table, so every policy and
// command silently failed - parental controls "reset every minute" and Lock/Ring/Locate/Screen-check did
// nothing, while location (reports table) worked. Create the missing tables on first use; idempotent, so it is
// a no-op once they exist. (Rakesh, 23 Dec - full remote control from the admin phone.)
async function ensureSchema(env) {
  if (_schemaReady || !env.DB) return;
  try {
    await env.DB.exec("CREATE TABLE IF NOT EXISTS reports (device TEXT NOT NULL, name TEXT NOT NULL, kind TEXT, body TEXT, updated INTEGER, PRIMARY KEY (device, name))");
    await env.DB.exec("CREATE TABLE IF NOT EXISTS policies (device TEXT PRIMARY KEY, json TEXT, updated INTEGER)");
    await env.DB.exec("CREATE TABLE IF NOT EXISTS commands (id INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT, cmd TEXT, arg TEXT, at TEXT)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_reports_kind ON reports(kind)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_commands_device ON commands(device)");
    _schemaReady = true;
  } catch (e) { /* leave _schemaReady false so the next request retries */ }
}

// ---- agent ingest ----
async function putReport(req, env, url) {
  const name = url.searchParams.get("name") || "";
  const { kind, dev, ok } = parseName(name);
  if (!ok || !dev) return json({ error: "bad name" }, 400);
  const body = await req.text();
  if (body.length > 2_000_000) return json({ error: "too large" }, 413);
  await env.DB.prepare(
    "INSERT INTO reports (device,name,kind,body,updated) VALUES (?,?,?,?,?) " +
    "ON CONFLICT(device,name) DO UPDATE SET body=excluded.body, updated=excluded.updated")
    .bind(dev, name, kind, body, Date.now()).run();
  return json({ ok: true });
}

async function putShot(req, env, url) {
  if (!env.SHOTS) return json({ error: "screenshot storage (R2) not enabled" }, 503);
  const dev = devParam(url);
  if (!dev) return json({ error: "no dev" }, 400);
  const buf = await req.arrayBuffer();
  if (buf.byteLength <= 0 || buf.byteLength > 6_000_000) return json({ error: "bad size" }, 413);
  const ts = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14); // YYYYMMDDHHMMSS
  const key = `shot/${dev}/${ts}.jpg`;
  await env.SHOTS.put(key, buf, { httpMetadata: { contentType: "image/jpeg" } });
  // keep only the newest ~40 per device
  try {
    const list = await env.SHOTS.list({ prefix: `shot/${dev}/` });
    const keys = list.objects.map((o) => o.key).sort(); // ts in name => chronological
    for (const k of keys.slice(0, Math.max(0, keys.length - 40))) await env.SHOTS.delete(k);
  } catch (_) {}
  return json({ ok: true });
}

async function getShot(env, url) {
  if (!env.SHOTS) return json({ error: "screenshot storage (R2) not enabled", shots: [] }, 503);
  const dev = devParam(url);
  if (!dev) return json({ error: "no dev" }, 400);
  if (url.searchParams.get("list")) {
    const list = await env.SHOTS.list({ prefix: `shot/${dev}/` });
    const shots = list.objects.map((o) => {
      const base = o.key.split("/").pop();
      const m = base.match(/^(\d{8})(\d{6})\.jpg$/);
      const at = m ? `${m[1].slice(0,4)}-${m[1].slice(4,6)}-${m[1].slice(6,8)} ${m[2].slice(0,2)}:${m[2].slice(2,4)}` : "";
      return { name: base, at, key: o.key };
    }).sort((a, b) => b.name.localeCompare(a.name)); // newest first
    return json({ shots });
  }
  let key;
  const name = url.searchParams.get("name");
  if (name) {
    if (!/^\d{14}\.jpg$/.test(name)) return json({ error: "bad name" }, 400); // traversal-safe
    key = `shot/${dev}/${name}`;
  } else {
    const list = await env.SHOTS.list({ prefix: `shot/${dev}/` });
    const keys = list.objects.map((o) => o.key).sort();
    key = keys[keys.length - 1];
  }
  if (!key) return json({ error: "no shot" }, 404);
  const obj = await env.SHOTS.get(key);
  if (!obj) return json({ error: "no shot" }, 404);
  return new Response(obj.body, { headers: { "Content-Type": "image/jpeg", "Cache-Control": "no-store" } });
}

// ---- policy ----
async function getPolicy(env, url) {
  const dev = devParam(url);
  const row = await env.DB.prepare("SELECT json FROM policies WHERE device=?").bind(dev).first();
  return json(row ? (jsonParse(row.json) || {}) : {});
}
async function setPolicy(req, env) {
  const b = await req.json().catch(() => ({}));
  const dev = String(b.dev || "").trim();
  const pol = b.policy || b; // accept {dev, policy:{...}} or the policy fields alongside dev
  if (!dev) return json({ error: "no dev" }, 400);
  const clean = { ...pol }; delete clean.dev; delete clean.action;
  await env.DB.prepare(
    "INSERT INTO policies (device,json,updated) VALUES (?,?,?) " +
    "ON CONFLICT(device) DO UPDATE SET json=excluded.json, updated=excluded.updated")
    .bind(dev, JSON.stringify(clean), Date.now()).run();
  return json({ result: "saved" });
}

// ---- commands ----
async function getCmds(env, url) {
  const dev = devParam(url);
  const rows = await env.DB.prepare("SELECT id,cmd,arg,at FROM commands WHERE device=? ORDER BY id").bind(dev).all();
  const list = rows.results || [];
  if (list.length) {
    await env.DB.prepare("DELETE FROM commands WHERE device=?").bind(dev).run(); // pop: each runs once
  }
  return json({ commands: list.map((c) => ({ cmd: c.cmd, arg: c.arg, at: c.at })) });
}
async function addCmd(req, env) {
  const b = await req.json().catch(() => ({}));
  const dev = String(b.dev || "").trim(), cmd = String(b.cmd || "").trim(), arg = String(b.arg || "");
  if (!dev || !cmd) return json({ error: "bad request" }, 400);
  await env.DB.prepare("INSERT INTO commands (device,cmd,arg,at) VALUES (?,?,?,?)")
    .bind(dev, cmd, arg, new Date().toISOString().slice(0, 19).replace("T", " ")).run();
  // cap the queue so an offline phone can't pile up commands forever
  await env.DB.prepare(
    "DELETE FROM commands WHERE device=? AND id NOT IN (SELECT id FROM commands WHERE device=? ORDER BY id DESC LIMIT 20)")
    .bind(dev, dev).run();
  return json({ result: "queued" });
}

// ---- state (the mobile Phones screen) : replicates desktop nd_phones exactly ----
async function getState(env) {
  const rows = await env.DB.prepare("SELECT device,name,kind,body,updated FROM reports WHERE kind='pc'").all();
  const phones = [];
  for (const r of (rows.results || [])) {
    const data = jsonParse(r.body);
    if (!data || String(data.kind || "").toLowerCase() !== "phone") continue;
    const dev = data.pc || r.device;
    const usage = jsonParse(await readReport(env, dev, `usage-${dev}.json`)) || {};
    const conn = jsonParse(await readReport(env, dev, `conn-${dev}.json`)) || {};
    const trailCsv = parseCsv(await readReport(env, dev, `activity-${dev}.csv`) || "");
    const eventsCsv = parseCsv(await readReport(env, dev, `events-${dev}.csv`) || "").slice(-60);
    phones.push({
      id: dev,
      name: data.pc || dev,
      owner: data.owner || "",
      dept: data.dept || "",
      model: data.model || "",
      os: data.os || "",
      battery: data.battery === undefined ? -1 : data.battery,
      site: data.site || "",
      lat: data.lat, lon: data.lon,
      last_seen: data.time || "",
      fix_time: data.fix_time || "",
      agent: data.agent || "",
      apps: Array.isArray(usage.apps) ? usage.apps : [],
      calls: (conn.summary && typeof conn.summary === "object") ? conn.summary : {},
      calls_detail: Array.isArray(conn.calls) ? conn.calls : [],
      sms_detail: Array.isArray(conn.sms) ? conn.sms : [],
      content: conn.content || "",
      trail_points: trailCsv.length,
      trail: Array.isArray(data.trail) ? data.trail : [],
      events: eventsCsv.reverse(), // newest-first
      _mtime: r.updated || 0,
    });
  }
  phones.sort((a, b) => (b._mtime || 0) - (a._mtime || 0));
  phones.forEach((p) => delete p._mtime);
  return json({ pro: true, cloud: true, phones });
}

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const p = url.pathname;
    const m = req.method;
    try {
      await ensureSchema(env); // create policies/commands tables if the live DB is missing them
      if (p === "/api/hello" || p === "/" ) return json({ ok: true, service: "nd-cloud" });

      // ---- temporary diagnostic: COUNTS ONLY (no device names, no locations, no bodies). ----
      if (p === "/api/debug" && m === "GET") {
        const all = await env.DB.prepare("SELECT kind, body FROM reports WHERE device != '_meta'").all();
        const rs = all.results || [];
        let agentLastPost = null;
        try {
          const mr = await env.DB.prepare("SELECT body FROM reports WHERE device='_meta' AND name='agent_last_post'").first();
          if (mr) agentLastPost = JSON.parse(mr.body);
        } catch (e) {}
        const pc = rs.filter((r) => r.kind === "pc");
        let bodyKindPhone = 0;
        for (const r of pc) {
          try { if (String((JSON.parse(r.body) || {}).kind || "").toLowerCase() === "phone") bodyKindPhone++; } catch (_) {}
        }
        let keySha = null;
        if (env.REPORT_KEY) {
          const h = await crypto.subtle.digest("SHA-256", new TextEncoder().encode(env.REPORT_KEY));
          keySha = [...new Uint8Array(h)].slice(0, 8).map((x) => x.toString(16).padStart(2, "0")).join("");
        }
        let policiesCount = null, commandsCount = null, policyForDev = null;
        try { const pr = await env.DB.prepare("SELECT COUNT(*) AS c FROM policies").first(); policiesCount = pr ? pr.c : 0; } catch (e) { policiesCount = "NO TABLE"; }
        try { const cr = await env.DB.prepare("SELECT COUNT(*) AS c FROM commands").first(); commandsCount = cr ? cr.c : 0; } catch (e) { commandsCount = "NO TABLE"; }
        const dbgDev = url.searchParams.get("dev");
        let devAgent = null, devLastReport = null, devLastSeen = null, devPendingCmds = null;
        if (dbgDev) {
          try { const p2 = await env.DB.prepare("SELECT json FROM policies WHERE device=?").bind(dbgDev).first(); policyForDev = p2 ? "present" : "none"; } catch (e) { policyForDev = "NO TABLE"; }
          try {
            const r2 = await env.DB.prepare("SELECT body,updated FROM reports WHERE device=? AND name=?").bind(dbgDev, `pc-${dbgDev}.json`).first();
            if (r2) {
              const b = JSON.parse(r2.body) || {};
              devAgent = b.agent || null;
              devLastReport = b.time || null;
              devLastSeen = r2.updated; // ms
            }
          } catch (e) {}
          try { const cc = await env.DB.prepare("SELECT COUNT(*) AS c FROM commands WHERE device=?").bind(dbgDev).first(); devPendingCmds = cc ? cc.c : 0; } catch (e) {}
        }
        return json({
          total_reports: rs.length,
          pc_kind_rows: pc.length,
          pc_rows_body_kind_phone: bodyKindPhone,
          owner_email_set: !!env.OWNER_EMAIL,
          report_key_set: !!env.REPORT_KEY,
          report_key_sha16: keySha, // compare to the agent's key hash to spot a mismatch
          client_id_count: (env.GOOGLE_CLIENT_ID || "").split(",").filter(Boolean).length,
          agent_last_post: agentLastPost, // null = no agent report ever reached /api/agent
          policies_count: policiesCount, // "NO TABLE" = schema was missing (now self-healed)
          commands_count: commandsCount,
          policy_for_dev: policyForDev, // ?dev=Phone-XXXX -> present/none
          dev_agent_version: devAgent, // ?dev=... -> what version the phone last reported running
          dev_report_time: devLastReport, // ISO time from the phone's clock
          dev_last_seen_ms: devLastSeen, // our clock, ms
          dev_pending_cmds: devPendingCmds,
        });
      }

      // ---- agent endpoints (report key) ----
      if (p === "/api/agent" && m === "POST") {
        const ok = agentOk(req, env);
        // diagnostic: record that an agent report reached this endpoint at all (even if auth failed)
        try {
          await env.DB.prepare(
            "INSERT INTO reports (device,name,kind,body,updated) VALUES ('_meta','agent_last_post','meta',?,?) " +
            "ON CONFLICT(device,name) DO UPDATE SET body=excluded.body, updated=excluded.updated")
            .bind(JSON.stringify({ at: Date.now(), name: url.searchParams.get("name") || "", authOk: ok }), Date.now()).run();
        } catch (e) {}
        if (!ok) return json({ error: "not accepted" }, 403);
        return putReport(req, env, url);
      }
      if (p === "/api/phone-shot" && m === "POST") {
        if (!agentOk(req, env)) return json({ error: "not accepted" }, 403);
        return putShot(req, env, url);
      }
      if (p === "/api/phone-policy" && m === "GET") {
        if (!agentOk(req, env)) return json({ error: "not accepted" }, 403);
        return getPolicy(env, url);
      }
      if (p === "/api/phone-cmd" && m === "GET") {
        if (!agentOk(req, env)) return json({ error: "not accepted" }, 403);
        return getCmds(env, url);
      }

      // ---- admin endpoints (owner Google sign-in) ----
      if (p === "/api/state" && m === "GET") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        return getState(env);
      }
      if (p === "/api/phone-shot" && m === "GET") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        return getShot(env, url);
      }
      if (p === "/api/phone-policy" && m === "POST") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        return setPolicy(req, env);
      }
      if (p === "/api/phone-cmd" && m === "POST") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        return addCmd(req, env);
      }
      return json({ error: "not found" }, 404);
    } catch (e) {
      return json({ error: "server error", detail: String(e) }, 500);
    }
  },
};
