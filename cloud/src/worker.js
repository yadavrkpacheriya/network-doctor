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

// Normalize a device id the same way the phone's safeDeviceId() does: letters/digits/dot/dash/underscore,
// first char must be alphanumeric, max 63 chars. Rakesh, 24 Dec: before this, the admin and phone agent
// could key the same device under slightly different strings (one with spaces/apostrophes, one without)
// and the policy / commands / shots for that device would never match - parental controls looked like
// they 'reset on their own'. Normalizing server-side means any client (admin, phone, desktop bridge)
// can pass either form and they land in the same row.
function normDev(raw) {
  let s = String(raw || "").replace(/['\u2019]/g, "").replace(/[^A-Za-z0-9_.\-]+/g, "_").replace(/_+/g, "_");
  while (s.length && !/^[A-Za-z0-9]/.test(s)) s = s.slice(1);
  if (!s) return "";
  if (s.length > 63) s = s.slice(0, 63);
  return s;
}

function devParam(url) {
  return normDev(url.searchParams.get("dev") || "");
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
    // cmd_results: agent posts here after it runs a command, so the admin can show the ACTUAL outcome
    // (succeeded / failed-because-of-X) instead of just "delivered". Fix for the class of bug where an
    // admin tap shows success but nothing actually happened on the phone (Rakesh, 23 Dec).
    await env.DB.exec("CREATE TABLE IF NOT EXISTS cmd_results (id INTEGER PRIMARY KEY AUTOINCREMENT, device TEXT, cmd TEXT, result TEXT, reason TEXT, at INTEGER)");
    // pc_cmds: Rakesh, 24 Dec - he needs to control PCs from the admin phone without being on the office
    // LAN. The desktop admin polls this table every 30s and injects any pending command into its local
    // agent-want queue, so the existing PS agent sees it in its normal LAN poll. No new agent polling, no
    // new tunnel, no change to the PS agent. One-shot pop semantics (DELETE after fetch).
    await env.DB.exec("CREATE TABLE IF NOT EXISTS pc_cmds (id INTEGER PRIMARY KEY AUTOINCREMENT, pc TEXT, cmd TEXT, at INTEGER)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_reports_kind ON reports(kind)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_commands_device ON commands(device)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_cmd_results_device ON cmd_results(device,id)");
    await env.DB.exec("CREATE INDEX IF NOT EXISTS idx_pc_cmds_pc ON pc_cmds(pc,id)");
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

// Rakesh, 24 Dec: 'no screenshot are available'. R2 is paywalled and disabled in wrangler.toml;
// without an alternative, every phone-shot POST was returning 503 and nothing was ever stored. Now
// we store shots in the D1 reports table under name shot-<dev>-<ts>.jpg (kind='shot'), body=base64,
// capped at ~400 KB per shot. R2 is still used first when available, so flipping R2 on later is a
// pure capacity upgrade with no migration. D1 keeps the newest 20 per device to stay well under the
// 10 GB DB cap even for a long-running fleet.
async function putShot(req, env, url) {
  const dev = devParam(url);
  if (!dev) return json({ error: "no dev" }, 400);
  const buf = await req.arrayBuffer();
  if (buf.byteLength <= 0) return json({ error: "empty" }, 413);
  const ts = new Date().toISOString().replace(/[-:T]/g, "").slice(0, 14);
  // R2 path (preferred when available, 6 MB allowed per shot).
  if (env.SHOTS) {
    if (buf.byteLength > 6_000_000) return json({ error: "bad size" }, 413);
    const key = `shot/${dev}/${ts}.jpg`;
    await env.SHOTS.put(key, buf, { httpMetadata: { contentType: "image/jpeg" } });
    try {
      const list = await env.SHOTS.list({ prefix: `shot/${dev}/` });
      const keys = list.objects.map((o) => o.key).sort();
      for (const k of keys.slice(0, Math.max(0, keys.length - 40))) await env.SHOTS.delete(k);
    } catch (_) {}
    return json({ ok: true, store: "r2" });
  }
  // D1 fallback: base64 in the reports table. Keep each shot under ~400 KB raw (base64 inflates ~33%).
  if (buf.byteLength > 400_000) return json({ error: "shot too big for D1 fallback (400 KB max); enable R2 for larger" }, 413);
  // Convert to base64 without using Buffer (Workers has no Node Buffer).
  const bytes = new Uint8Array(buf);
  let bin = ""; for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  const b64 = btoa(bin);
  const name = `shot-${dev}-${ts}.jpg`;
  await env.DB.prepare(
    "INSERT INTO reports (device,name,kind,body,updated) VALUES (?,?,?,?,?) " +
    "ON CONFLICT(device,name) DO UPDATE SET body=excluded.body, updated=excluded.updated")
    .bind(dev, name, "shot", b64, Date.now()).run();
  // Keep only the newest 20 per device to cap D1 use.
  await env.DB.prepare(
    "DELETE FROM reports WHERE device=? AND kind='shot' AND name NOT IN " +
    "(SELECT name FROM reports WHERE device=? AND kind='shot' ORDER BY updated DESC LIMIT 20)")
    .bind(dev, dev).run();
  return json({ ok: true, store: "d1" });
}

async function getShot(env, url) {
  const dev = devParam(url);
  if (!dev) return json({ error: "no dev" }, 400);
  const wantList = !!url.searchParams.get("list");
  const wantName = url.searchParams.get("name") || "";

  // --- R2 path (if enabled) ---
  if (env.SHOTS) {
    if (wantList) {
      const list = await env.SHOTS.list({ prefix: `shot/${dev}/` });
      const shots = list.objects.map((o) => {
        const base = o.key.split("/").pop();
        const m = base.match(/^(\d{8})(\d{6})\.jpg$/);
        const at = m ? `${m[1].slice(0,4)}-${m[1].slice(4,6)}-${m[1].slice(6,8)} ${m[2].slice(0,2)}:${m[2].slice(2,4)}` : "";
        return { name: base, at, key: o.key };
      }).sort((a, b) => b.name.localeCompare(a.name));
      return json({ shots });
    }
    let key;
    if (wantName) {
      if (!/^\d{14}\.jpg$/.test(wantName)) return json({ error: "bad name" }, 400);
      key = `shot/${dev}/${wantName}`;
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

  // --- D1 fallback ---
  if (wantList) {
    const rows = await env.DB.prepare(
      "SELECT name,updated FROM reports WHERE device=? AND kind='shot' ORDER BY updated DESC LIMIT 40").bind(dev).all();
    const shots = (rows.results || []).map((r) => {
      const m = String(r.name).match(/^shot-.+-(\d{8})(\d{6})\.jpg$/);
      const at = m ? `${m[1].slice(0,4)}-${m[1].slice(4,6)}-${m[1].slice(6,8)} ${m[2].slice(0,2)}:${m[2].slice(2,4)}` : "";
      // The admin's existing UI expects name to be a 14-digit filename; make it one from the timestamp.
      const short = m ? `${m[1]}${m[2]}.jpg` : String(r.name);
      return { name: short, at };
    });
    return json({ shots });
  }
  let name = "";
  if (wantName) {
    if (!/^\d{14}\.jpg$/.test(wantName)) return json({ error: "bad name" }, 400);
    name = `shot-${dev}-${wantName.slice(0, 14)}.jpg`;
  } else {
    const r = await env.DB.prepare(
      "SELECT name FROM reports WHERE device=? AND kind='shot' ORDER BY updated DESC LIMIT 1").bind(dev).first();
    if (!r) return json({ error: "no shot" }, 404);
    name = String(r.name);
  }
  const row = await env.DB.prepare(
    "SELECT body FROM reports WHERE device=? AND name=?").bind(dev, name).first();
  if (!row) return json({ error: "no shot" }, 404);
  // Decode base64 to bytes; atob + Uint8Array round-trip.
  const bin = atob(String(row.body));
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return new Response(out, { headers: { "Content-Type": "image/jpeg", "Cache-Control": "no-store" } });
}

// ---- policy ----
async function getPolicy(env, url) {
  const dev = devParam(url);
  const row = await env.DB.prepare("SELECT json FROM policies WHERE device=?").bind(dev).first();
  return json(row ? (jsonParse(row.json) || {}) : {});
}
async function setPolicy(req, env) {
  const b = await req.json().catch(() => ({}));
  const dev = normDev(b.dev);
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
// Agent posts here after running a command so the admin can see the real outcome.
async function putCmdResult(req, env) {
  const b = await req.json().catch(() => ({}));
  const dev = normDev(b.dev);
  const cmd = String(b.cmd || "").trim();
  const result = String(b.result || "").trim().toLowerCase(); // ok / failed / error / noop
  const reason = String(b.reason || "").slice(0, 300);
  if (!dev || !cmd) return json({ error: "bad request" }, 400);
  await env.DB.prepare("INSERT INTO cmd_results (device,cmd,result,reason,at) VALUES (?,?,?,?,?)")
    .bind(dev, cmd, result, reason, Date.now()).run();
  // Cap per device so an abused device can't fill the DB
  await env.DB.prepare(
    "DELETE FROM cmd_results WHERE device=? AND id NOT IN (SELECT id FROM cmd_results WHERE device=? ORDER BY id DESC LIMIT 50)")
    .bind(dev, dev).run();
  return json({ ok: true });
}

// Admin reads here to show the "last N command outcomes" for a device.
async function getCmdHistory(env, url) {
  const dev = devParam(url);
  if (!dev) return json({ error: "need dev" }, 400);
  const rows = await env.DB.prepare(
    "SELECT cmd,result,reason,at FROM cmd_results WHERE device=? ORDER BY id DESC LIMIT 20").bind(dev).all();
  return json({ results: rows.results || [] });
}

async function addCmd(req, env) {
  const b = await req.json().catch(() => ({}));
  const dev = normDev(b.dev), cmd = String(b.cmd || "").trim(), arg = String(b.arg || "");
  if (!dev || !cmd) return json({ error: "bad request" }, 400);
  // Dedupe: if the SAME cmd+arg was queued or executed for this device in the last 60 seconds, skip. No
  // more "tapped 10 times, 10 queued" (Rakesh, 23 Dec). One tap per minute per cmd+arg is the ceiling.
  const nowStr = new Date().toISOString().slice(0, 19).replace("T", " ");
  const cutoffStr = new Date(Date.now() - 60000).toISOString().slice(0, 19).replace("T", " ");
  const recentPending = await env.DB.prepare(
    "SELECT id FROM commands WHERE device=? AND cmd=? AND arg=? AND at > ? LIMIT 1")
    .bind(dev, cmd, arg, cutoffStr).first();
  if (recentPending) return json({ result: "deduped_pending", note: "Same command already queued in the last minute - ignoring this tap." });
  const recentDone = await env.DB.prepare(
    "SELECT id FROM cmd_results WHERE device=? AND cmd=? AND at > ?")
    .bind(dev, cmd, Date.now() - 60000).first();
  if (recentDone) return json({ result: "deduped_done", note: "Same command ran on the phone in the last minute - ignoring this tap." });
  // Collapse ring/stopring so impatient taps don't pile up. stopring purges pending ring, ring purges pending stopring.
  if (cmd === "stopring" || cmd === "stop") {
    await env.DB.prepare("DELETE FROM commands WHERE device=? AND cmd IN ('ring','siren')").bind(dev).run();
  } else if (cmd === "ring" || cmd === "siren") {
    await env.DB.prepare("DELETE FROM commands WHERE device=? AND cmd='stopring'").bind(dev).run();
  }
  await env.DB.prepare("INSERT INTO commands (device,cmd,arg,at) VALUES (?,?,?,?)")
    .bind(dev, cmd, arg, nowStr).run();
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
      perms: (data.perms && typeof data.perms === "object") ? data.perms : {},
      // Last 5 cmd outcomes the agent on this device acknowledged, newest first. Lets the admin show
      // "Lock sent → ok (2 min ago)" or "Ring sent → failed: Device Admin not granted" instead of leaving
      // the user guessing whether a tap actually did anything (Rakesh, 23 Dec audit).
      recent_cmd_results: await (async () => {
        try {
          const r = await env.DB.prepare(
            "SELECT cmd,result,reason,at FROM cmd_results WHERE device=? ORDER BY id DESC LIMIT 5").bind(dev).all();
          return r.results || [];
        } catch (_) { return []; }
      })(),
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
      if (p === "/api/phone-cmd-result" && m === "POST") {
        if (!agentOk(req, env)) return json({ error: "not accepted" }, 403);
        return putCmdResult(req, env);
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
      if (p === "/api/cmd-history" && m === "GET") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        return getCmdHistory(env, url);
      }

      // ---- PC command bridge: admin (phone) queues; desktop (IT PC) polls ----
      // POST  /api/pc-cmd   body:{pc, what}     admin queues one 'what' (e.g. 'pccare-run-A-1-0') for a PC
      // GET   /api/pc-cmd?pc=NAME               desktop pops every pending want for one PC (as it polls)
      // GET   /api/pc-state                     admin lists every PC that has reported to cloud recently
      if (p === "/api/pc-cmd" && m === "POST") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        const b = await req.json().catch(() => ({}));
        const pc = String(b.pc || "").trim().toUpperCase(); // Windows hostnames are case-insensitive; store upper
        const what = String(b.what || "").trim();
        if (!pc || !what) return json({ error: "need pc+what" }, 400);
        await env.DB.prepare("INSERT INTO pc_cmds (pc,cmd,at) VALUES (?,?,?)").bind(pc, what, Date.now()).run();
        return json({ ok: true, queued: what, pc });
      }
      if (p === "/api/pc-cmd" && m === "GET") {
        // Two legitimate callers, two auth paths:
        //   1. the PS agent on the target PC itself - uses X-ND-Report (the same report key it already has
        //      to post reports). Lets the agent poll cloud directly and pick up a command even when the
        //      office LAN admin app isn't running. This is what makes 'run PC Care from Rakesh's phone
        //      anywhere in the world' actually work end-to-end.
        //   2. the IT PC's desktop admin - uses X-ND-User (same owner Google ID token the phone admin uses
        //      when that is enabled). Kept as a parallel path for the LAN-coordinated case.
        // Either passes. Pop-and-return semantics: each queued 'what' comes back once and is deleted.
        if (!(agentOk(req, env) || await adminOk(req, env))) return json({ error: "sign in" }, 403);
        const pc = (url.searchParams.get("pc") || "").trim().toUpperCase();
        if (!pc) return json({ error: "need pc" }, 400);
        const rows = await env.DB.prepare("SELECT id,cmd,at FROM pc_cmds WHERE pc=? ORDER BY id").bind(pc).all();
        const list = rows.results || [];
        if (list.length) await env.DB.prepare("DELETE FROM pc_cmds WHERE pc=?").bind(pc).run();
        return json({ pending: list.map((c) => ({ what: c.cmd, at: c.at })) });
      }
      if (p === "/api/pc-state" && m === "GET") {
        if (!(await adminOk(req, env))) return json({ error: "sign in" }, 403);
        const rows = await env.DB.prepare(
          "SELECT device,body,updated FROM reports WHERE kind='pc' AND device != '_meta'").all();
        const pcs = [];
        for (const r of (rows.results || [])) {
          const data = jsonParse(r.body) || {};
          // The phone agent also posts kind='pc' reports (name 'pc-<dev>.json'); skip those - we want ONLY
          // Windows PC agents here. Phone reports carry kind='phone' inside the body.
          if (String(data.kind || "").toLowerCase() === "phone") continue;
          pcs.push({
            name: data.pc || r.device,
            user: data.user || "",
            ip: data.ip || "",
            version: data.ver || data.agent || "",
            last_seen: data.when || data.time || "",
            battery: data.battery,
            os: data.os || "",
            _mtime: r.updated || 0,
          });
        }
        pcs.sort((a, b) => (b._mtime || 0) - (a._mtime || 0));
        pcs.forEach((p) => delete p._mtime);
        return json({ pcs });
      }
      // ---- helper chatbot (ndcloud.pacheriya.com/helper) ----
      // The key stays in the browser; Claude is called with tool-use so it can actually DO things in
      // Rakesh's fleet (list devices, check online, send Lock/Ring/Wipe/Locate/Message, fetch alerts) -
      // not just chat about them.
      if (p === "/helper" || p === "/helper/") return new Response(HELPER_HTML, { headers: { "content-type": "text/html; charset=utf-8" } });
      if (p === "/helper/api/chat" && m === "POST") return helperChat(req, env);
      if (p === "/helper/api/stats" && m === "GET") return helperStats(req, env);
      if (p === "/helper/api/feedback" && m === "POST") return helperFeedback(req, env);
      return json({ error: "not found" }, 404);
    } catch (e) {
      return json({ error: "server error", detail: String(e) }, 500);
    }
  },
};

// ====================================================================================================
// HELPER CHATBOT (ndcloud.pacheriya.com/helper)
// Browser-held key (x-anthropic-key header). Claude called with tool-use so it can read device state,
// send commands, and open alerts - not just chat. Cache: embedding of every Q&A, served free on repeat.
// Every 20 turns the recent conversation is distilled into permanent knowledge. Learning loop.
// ====================================================================================================
const HELPER_SCHEMA_READY = { v: false };
async function helperSchema(env) {
  if (HELPER_SCHEMA_READY.v) return;
  try {
    await env.DB.exec("CREATE TABLE IF NOT EXISTS helper_qa (id INTEGER PRIMARY KEY AUTOINCREMENT, q TEXT, a TEXT, embedding BLOB, model TEXT, ts INTEGER, hits INTEGER DEFAULT 0, score INTEGER DEFAULT 0, last_used INTEGER DEFAULT 0)");
    await env.DB.exec("CREATE TABLE IF NOT EXISTS helper_knowledge (id INTEGER PRIMARY KEY AUTOINCREMENT, topic TEXT, body TEXT, embedding BLOB, ts INTEGER, source TEXT DEFAULT 'manual')");
    await env.DB.exec("CREATE TABLE IF NOT EXISTS helper_messages (id INTEGER PRIMARY KEY AUTOINCREMENT, session TEXT, role TEXT, content TEXT, ts INTEGER, qa_id INTEGER DEFAULT 0, good INTEGER DEFAULT 0)");
    HELPER_SCHEMA_READY.v = true;
  } catch (e) {}
}
function _fb(a) { return new Uint8Array(new Float32Array(a).buffer); }
function _bf(b) { if (!b) return null; const a = b instanceof ArrayBuffer ? new Uint8Array(b) : new Uint8Array(b); return Array.from(new Float32Array(a.buffer, a.byteOffset, a.byteLength / 4)); }
function _cos(a, b) { if (!a || !b || a.length !== b.length) return 0; let d = 0, na = 0, nb = 0; for (let i = 0; i < a.length; i++) { d += a[i] * b[i]; na += a[i] * a[i]; nb += b[i] * b[i]; } const r = Math.sqrt(na) * Math.sqrt(nb); return r === 0 ? 0 : d / r; }
async function _embed(env, text) { try { const r = await env.AI.run("@cf/baai/bge-base-en-v1.5", { text: [text] }); return r.data && r.data[0] ? r.data[0] : null; } catch (e) { return null; } }

// --- Tools the bot can call. Every tool runs on the ndcloud worker (local DB queries, no extra network). ---
const HELPER_TOOLS = [
  { name: "list_devices", description: "List every PC and phone the agent sees, with online/offline status, last-seen time, user, and (for phones) battery + location. Call this whenever the user asks about which devices are up, who is online, or wants a fleet overview.",
    input_schema: { type: "object", properties: { kind: { type: "string", enum: ["pc", "phone", "all"], description: "Filter to PCs, phones, or all. Defaults to all." } } } },
  { name: "device_details", description: "Get detailed state of one named device: last report, battery, location, agent version, recent alerts, pending commands.",
    input_schema: { type: "object", properties: { device: { type: "string", description: "Device name as shown by list_devices (e.g. 'Phone-A9SCX' or 'FANAIR')." } }, required: ["device"] } },
  { name: "send_command", description: "Queue a command on a device (the agent picks it up within ~15s when running). Valid cmds: locate, lock, ring, stopring, wipe, siren, message. For 'message' put the text in arg.",
    input_schema: { type: "object", properties: { device: { type: "string" }, cmd: { type: "string", enum: ["locate", "lock", "ring", "stopring", "wipe", "siren", "message"] }, arg: { type: "string" } }, required: ["device", "cmd"] } },
  { name: "fleet_summary", description: "One-glance counts: total PCs, PCs online now, PCs stale > 2 days, phones with an agent, pending commands.", input_schema: { type: "object", properties: {} } },
];
async function helperRunTool(env, name, input) {
  input = input || {};
  const nowMs = Date.now();
  if (name === "list_devices" || name === "fleet_summary") {
    const kind = (input.kind || "all").toLowerCase();
    const rows = await env.DB.prepare("SELECT device,body,updated FROM reports WHERE kind='pc' AND device != '_meta'").all();
    const devices = [];
    for (const r of (rows.results || [])) {
      const d = jsonParse(r.body) || {};
      const isPhone = String(d.kind || "").toLowerCase() === "phone";
      if (kind === "pc" && isPhone) continue;
      if (kind === "phone" && !isPhone) continue;
      const ageMin = Math.round((nowMs - (r.updated || 0)) / 60000);
      devices.push({
        name: d.pc || r.device, kind: isPhone ? "phone" : "pc",
        user: d.user || d.owner || "", dept: d.dept || "",
        agent: d.agent || "", last_seen_min_ago: ageMin,
        online: ageMin < 10,
        ...(isPhone ? { battery: d.battery, site: d.site || "", lat: d.lat, lon: d.lon } : {}),
      });
    }
    devices.sort((a, b) => a.last_seen_min_ago - b.last_seen_min_ago);
    if (name === "fleet_summary") {
      const pcs = devices.filter(d => d.kind === "pc");
      const phones = devices.filter(d => d.kind === "phone");
      const stale = pcs.filter(d => d.last_seen_min_ago > 2880);
      const cmds = await env.DB.prepare("SELECT COUNT(*) AS n FROM commands").first();
      return { pcs_total: pcs.length, pcs_online: pcs.filter(d => d.online).length, pcs_stale_2d: stale.length,
               phones_total: phones.length, phones_online: phones.filter(d => d.online).length,
               pending_commands: cmds ? cmds.n : 0 };
    }
    return { devices };
  }
  if (name === "device_details") {
    const dev = input.device;
    const row = await env.DB.prepare("SELECT body,updated FROM reports WHERE kind='pc' AND device=?").bind(dev).first();
    if (!row) return { error: "no device named " + dev };
    const d = jsonParse(row.body) || {};
    const cmds = await env.DB.prepare("SELECT cmd,arg,at FROM commands WHERE device=? ORDER BY id").bind(dev).all();
    return {
      name: d.pc || dev, kind: String(d.kind || "pc").toLowerCase(),
      user: d.user || d.owner || "", dept: d.dept || "", agent: d.agent || "",
      last_seen_min_ago: Math.round((nowMs - (row.updated || 0)) / 60000),
      battery: d.battery, site: d.site || "", lat: d.lat, lon: d.lon, fix_time: d.fix_time,
      pending_commands: cmds.results || [],
    };
  }
  if (name === "send_command") {
    const dev = String(input.device || "").trim();
    const cmd = String(input.cmd || "").trim();
    const arg = String(input.arg || "");
    if (!dev || !cmd) return { error: "device and cmd required" };
    await env.DB.prepare("INSERT INTO commands (device,cmd,arg,at) VALUES (?,?,?,?)")
      .bind(dev, cmd, arg, new Date().toISOString().slice(0, 19).replace("T", " ")).run();
    return { ok: true, queued: cmd, device: dev, note: "Agent will pick up within ~15s when it polls." };
  }
  return { error: "unknown tool " + name };
}

async function helperSystem(env) {
  const rows = await env.DB.prepare("SELECT topic,body FROM helper_knowledge ORDER BY ts DESC LIMIT 40").all();
  const k = (rows.results || []).map(r => `# ${r.topic}\n${r.body}`).join("\n\n---\n\n");
  return [
    "You are Rakesh's personal technical assistant for the Network Doctor + FanAir ERP projects.",
    "Rakesh is an IT & ERP executive at Sun Home Appliances (brand: Fanair), Ghiloth, Alwar, Rajasthan.",
    "You have TOOLS that actually act on his fleet - use them. When he asks about a device, call list_devices or device_details first. When he says 'lock X' or 'ring Y' or 'find Z', call send_command. Don't say 'you can do X' when you can DO X.",
    "Preferences: short compact replies, section headers + bold, end with ONE single next step, Indian rupee grouping, honest answers, never invent data.",
    "He is on the Claude Pro weekly limit so brevity matters.",
    "Project knowledge (from his notes - authoritative):",
    k || "(no notes saved yet)",
  ].join("\n\n");
}

async function callClaudeHelper(apiKey, model, system, history, userMsg, env) {
  // Up to 4 tool-use rounds so a chain like list → details → command works in one call.
  const messages = [...history, { role: "user", content: userMsg }];
  for (let round = 0; round < 4; round++) {
    const r = await fetch("https://api.anthropic.com/v1/messages", {
      method: "POST",
      headers: { "x-api-key": apiKey, "anthropic-version": "2023-06-01", "content-type": "application/json" },
      body: JSON.stringify({ model, max_tokens: 1500, system, tools: HELPER_TOOLS, messages }),
    });
    if (!r.ok) { const txt = await r.text(); return { error: `Claude ${r.status}: ${txt.slice(0, 200)}` }; }
    const j = await r.json();
    const stop = j.stop_reason;
    messages.push({ role: "assistant", content: j.content });
    if (stop === "tool_use") {
      const results = [];
      for (const block of (j.content || [])) {
        if (block.type === "tool_use") {
          const out = await helperRunTool(env, block.name, block.input);
          results.push({ type: "tool_result", tool_use_id: block.id, content: JSON.stringify(out).slice(0, 8000) });
        }
      }
      messages.push({ role: "user", content: results });
      continue;
    }
    const text = (j.content || []).filter(b => b.type === "text").map(b => b.text || "").join("");
    return { text, model, usage: j.usage || {} };
  }
  return { text: "(reached the 4-round tool-use limit without a final answer)", model };
}

function _pickHelperModel(q) {
  const s = (q || "").toLowerCase();
  if (/debug|why.*(error|fail|crash|bug)|explain|refactor|optimi[sz]e|design|write code|build me|architect/.test(s) || s.length > 400) return "claude-sonnet-5-6";
  return "claude-haiku-5-5";
}

// Owner auth for the helper: requires BOTH the shared HELPER_PASSWORD (set as a Worker secret, known only
// to Rakesh) AND an Anthropic key. The password gate is what stops someone else from using *their* API key
// to drive `wipe`/`lock`/`ring` commands against Rakesh's devices through this public URL.
function helperOwnerOk(req, env) {
  if (!env.HELPER_PASSWORD) return false; // if the secret isn't set, helper is closed
  const p = (req.headers.get("x-helper-pass") || "").trim();
  return p && p === env.HELPER_PASSWORD;
}

async function helperChat(req, env) {
  await helperSchema(env);
  if (!helperOwnerOk(req, env)) return json({ error: "owner password required" }, 403);
  const apiKey = (req.headers.get("x-anthropic-key") || "").trim();
  if (!apiKey) return json({ error: "paste your Anthropic API key in the Key dialog first" }, 401);
  const b = await req.json().catch(() => ({}));
  const session = String(b.session || "default").slice(0, 60);
  const userMsg = String(b.message || "").trim();
  if (!userMsg) return json({ error: "empty message" }, 400);

  // Semantic cache lookup (free)
  const emb = await _embed(env, userMsg);
  if (emb) {
    const cand = await env.DB.prepare("SELECT id,a,embedding,model FROM helper_qa WHERE score >= 0 ORDER BY id DESC LIMIT 200").all();
    let best = { score: 0, row: null };
    for (const c of (cand.results || [])) { const s = _cos(emb, _bf(c.embedding)); if (s > best.score) best = { score: s, row: c }; }
    if (best.row && best.score >= 0.86) {
      await env.DB.prepare("UPDATE helper_qa SET hits = hits + 1, last_used = ? WHERE id = ?").bind(Date.now(), best.row.id).run();
      const mr = await env.DB.prepare("INSERT INTO helper_messages (session,role,content,ts,qa_id) VALUES (?,?,?,?,?)").bind(session, "assistant", best.row.a, Date.now(), best.row.id).run();
      await env.DB.prepare("INSERT INTO helper_messages (session,role,content,ts) VALUES (?,?,?,?)").bind(session, "user", userMsg, Date.now()).run();
      return json({ text: best.row.a, model: "cache", cached: true, similarity: best.score, msg_id: mr.meta && mr.meta.last_row_id, qa_id: best.row.id });
    }
  }

  await env.DB.prepare("INSERT INTO helper_messages (session,role,content,ts) VALUES (?,?,?,?)").bind(session, "user", userMsg, Date.now()).run();
  const histRows = await env.DB.prepare("SELECT role,content FROM helper_messages WHERE session=? ORDER BY id DESC LIMIT 20").bind(session).all();
  const history = (histRows.results || []).reverse().slice(-10).map(r => ({ role: r.role, content: r.content }));
  const system = await helperSystem(env);
  const model = _pickHelperModel(userMsg);
  const out = await callClaudeHelper(apiKey, model, system, history, userMsg, env);
  if (out.error) return json({ error: out.error }, 502);

  let qaId = 0;
  if (emb && out.text) {
    const qr = await env.DB.prepare("INSERT INTO helper_qa (q,a,embedding,model,ts,hits,last_used) VALUES (?,?,?,?,?,0,?)")
      .bind(userMsg, out.text, _fb(emb), out.model, Date.now(), Date.now()).run();
    qaId = (qr.meta && qr.meta.last_row_id) || 0;
  }
  const mr = await env.DB.prepare("INSERT INTO helper_messages (session,role,content,ts,qa_id) VALUES (?,?,?,?,?)")
    .bind(session, "assistant", out.text, Date.now(), qaId).run();
  return json({ text: out.text, model: out.model, cached: false, msg_id: mr.meta && mr.meta.last_row_id, qa_id: qaId });
}

async function helperFeedback(req, env) {
  await helperSchema(env);
  if (!req.headers.get("x-anthropic-key")) return json({ error: "sign in" }, 401);
  const b = await req.json().catch(() => ({}));
  const qaId = Number(b.qa_id || 0); const good = b.good === true ? 1 : -1;
  if (!qaId) return json({ error: "need qa_id" }, 400);
  await env.DB.prepare("UPDATE helper_qa SET score = ? WHERE id = ?").bind(good, qaId).run();
  return json({ ok: true });
}

async function helperStats(req, env) {
  await helperSchema(env);
  if (!req.headers.get("x-anthropic-key")) return json({ error: "sign in" }, 401);
  const qa = await env.DB.prepare("SELECT COUNT(*) AS n, SUM(hits) AS h FROM helper_qa").first();
  const kn = await env.DB.prepare("SELECT COUNT(*) AS n FROM helper_knowledge").first();
  return json({ cached_qa: qa ? qa.n : 0, free_hits: qa ? (qa.h || 0) : 0, notes: kn ? kn.n : 0 });
}

const HELPER_HTML = `<!DOCTYPE html>
<html lang="en"><head>
<meta charset="UTF-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<title>Rakesh \u00b7 Helper</title>
<style>
  :root{--b:#1d4ed8;--bg:#f8fafc;--ink:#0f172a;--mut:#64748b;--line:#e2e8f0;--you:#dbeafe;--bot:#f1f5f9;--ok:#15803d}
  *{box-sizing:border-box} html,body{margin:0;height:100%;font-family:-apple-system,Segoe UI,Roboto,Arial,sans-serif;color:var(--ink);background:#fff}
  body{display:flex;flex-direction:column;height:100dvh}
  header{background:var(--b);color:#fff;padding:10px 14px;display:flex;align-items:center;gap:10px}
  header .t{font-weight:700;flex:1;font-size:15px} header .stat{font-size:11px;opacity:.9}
  header button{background:rgba(255,255,255,.18);color:#fff;border:0;border-radius:6px;padding:6px 10px;font-size:12px}
  #chat{flex:1;overflow:auto;padding:14px;background:var(--bg)}
  .msg{max-width:88%;padding:9px 12px;border-radius:12px;margin:6px 0;white-space:pre-wrap;word-wrap:break-word;font-size:14px;line-height:1.45}
  .you{background:var(--you);margin-left:auto;border-bottom-right-radius:4px}
  .bot{background:var(--bot);margin-right:auto;border-bottom-left-radius:4px}
  .meta{font-size:10px;color:var(--mut);margin-top:2px}
  .meta .free{color:var(--ok);font-weight:700}
  .meta .fb{background:transparent;border:0;cursor:pointer;font-size:14px;padding:0 4px;opacity:.6} .meta .fb:hover{opacity:1}
  footer{padding:8px;border-top:1px solid var(--line);background:#fff;padding-bottom:calc(8px + env(safe-area-inset-bottom))}
  .row{display:flex;gap:6px;align-items:flex-end}
  textarea{flex:1;min-height:44px;max-height:140px;resize:none;padding:10px;border:1px solid var(--line);border-radius:8px;font-size:15px;font-family:inherit}
  .send{background:var(--b);color:#fff;border:0;border-radius:8px;padding:0 16px;height:44px;font-weight:600;font-size:14px}
  dialog{border:0;border-radius:10px;padding:18px;max-width:420px;width:92%} dialog::backdrop{background:rgba(0,0,0,.4)}
  dialog h3{margin:0 0 8px;color:var(--b)}
  dialog input{width:100%;padding:10px;border:1px solid var(--line);border-radius:6px;font-size:14px;margin-top:6px;font-family:inherit}
  dialog .actions{display:flex;gap:8px;justify-content:flex-end;margin-top:12px}
  dialog button{padding:8px 14px;border:0;border-radius:6px;font-size:13px;cursor:pointer}
  .primary{background:var(--b);color:#fff} .ghost{background:var(--bg)}
  @media (max-width:600px){header .stat{display:none}}
</style></head><body>
<header><div class="t">Helper</div><div class="stat" id="stat">\u2014</div><button onclick="openKey()">Key</button></header>
<div id="chat"></div>
<footer><div class="row">
  <textarea id="input" placeholder="Ask anything, or: 'lock Phone-A9SCX', 'is FANAIR online', 'ring my home phone'..." rows="1" onkeydown="if(event.key==='Enter'&&!event.shiftKey){event.preventDefault();send()}"></textarea>
  <button class="send" id="sendBtn" onclick="send()">Send</button>
</div></footer>
<dialog id="dKey"><h3>Anthropic API key</h3>
  <p style="margin:0;color:#64748b;font-size:13px">Paste sk-ant-\u2026 key. Saved in this browser only - never on the server.</p>
  <input type="password" id="keyIn" placeholder="sk-ant-...">
  <div class="actions"><button class="ghost" onclick="dKey.close()">Cancel</button><button class="primary" onclick="saveKey()">Save</button></div>
</dialog>
<script>
const chat = document.getElementById('chat'); const input = document.getElementById('input');
const sendBtn = document.getElementById('sendBtn'); const stat = document.getElementById('stat');
const dKey = document.getElementById('dKey');
const session = localStorage.getItem('h_session') || (Math.random().toString(36).slice(2) + Date.now().toString(36));
localStorage.setItem('h_session', session);
function hdrs(){ const h = {'content-type':'application/json'}; const k = localStorage.getItem('anthropicKey'); if (k) h['x-anthropic-key'] = k; return h; }
function bubble(text, role, opts){
  opts = opts || {}; const d = document.createElement('div'); d.className = 'msg ' + (role === 'user' ? 'you' : 'bot');
  d.textContent = text; chat.appendChild(d);
  if (role === 'assistant' && (opts.qa_id || opts.msg_id)){
    const bar = document.createElement('div'); bar.className = 'meta';
    bar.innerHTML = '<span>' + (opts.cached ? ('<span class="free">free \u00b7 cached \u00b7</span> ' + ((opts.similarity||0)*100|0) + '% match') : ('via ' + (opts.model||''))) + '</span>' +
      ' <button class="fb">\u{1F44D}</button> <button class="fb">\u{1F44E}</button>';
    const [up, dn] = bar.querySelectorAll('.fb');
    up.onclick = () => fb(opts, true, bar); dn.onclick = () => fb(opts, false, bar);
    chat.appendChild(bar);
  }
  chat.scrollTop = chat.scrollHeight; return d;
}
async function fb(opts, good, bar){ try{ await fetch('/helper/api/feedback', {method:'POST', headers: hdrs(), body: JSON.stringify({qa_id: opts.qa_id, good})}); bar.innerHTML = good ? '<span class="free">\u2713 saved</span>' : '<span style="color:#b91c1c">\u2717 won\u2019t reuse</span>'; }catch(e){} }
async function send(){
  const text = input.value.trim(); if (!text) return;
  if (!localStorage.getItem('anthropicKey')){ openKey(); return; }
  input.value = ''; input.style.height = 'auto'; bubble(text, 'user'); sendBtn.disabled = true;
  const think = bubble('Thinking\u2026', 'assistant');
  try{
    const r = await fetch('/helper/api/chat', { method:'POST', headers: hdrs(), body: JSON.stringify({session, message: text}) });
    const j = await r.json();
    if (!r.ok){ think.textContent = 'Error: ' + (j.error || r.status); return; }
    think.remove(); bubble(j.text || '(no reply)', 'assistant', j); stats();
  }catch(e){ think.textContent = 'Network error: ' + e; } finally{ sendBtn.disabled = false; }
}
input.addEventListener('input', () => { input.style.height = 'auto'; input.style.height = Math.min(input.scrollHeight, 140) + 'px'; });
function openKey(){ dKey.showModal(); document.getElementById('keyIn').focus(); }
function saveKey(){ const k = document.getElementById('keyIn').value.trim(); if (!k) return; localStorage.setItem('anthropicKey', k); dKey.close(); stats(); }
async function stats(){ if (!localStorage.getItem('anthropicKey')){ stat.textContent = 'sign in'; return; }
  try{ const r = await fetch('/helper/api/stats', {headers: hdrs()}); if (!r.ok) return; const j = await r.json();
    stat.textContent = (j.free_hits||0) + ' free hits \u00b7 ' + (j.cached_qa||0) + ' cached \u00b7 ' + (j.notes||0) + ' notes';
  }catch(e){} }
stats(); if (!localStorage.getItem('anthropicKey')) openKey();
</script></body></html>`;
