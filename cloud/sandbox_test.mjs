// Sandbox test of the real cloud worker: simulates the phone agent posting a report and the admin app
// reading it back, against the ACTUAL worker.js (imported, not copied), with an in-memory D1 and a mocked
// Google tokeninfo. Proves the end-to-end report chain that was failing.
const worker = (await import(new URL('./src/worker.js', import.meta.url))).default;

// ---- in-memory D1 mock (only the queries worker.js actually runs) ----
const store = new Map();
function stmt(sql) {
  let b = [];
  return {
    bind(...a) { b = a; return this; },
    async run() {
      if (/INSERT INTO reports/.test(sql)) {
        if (/'_meta','agent_last_post'/.test(sql)) {
          // the diagnostic row uses literal device/name/kind in the SQL; only body+updated are bound
          store.set('_meta|agent_last_post', { device: '_meta', name: 'agent_last_post', kind: 'meta', body: b[0], updated: b[1] });
        } else {
          const [device, name, kind, body, updated] = b;
          store.set(device + '|' + name, { device, name, kind, body, updated });
        }
      }
      return { success: true };
    },
    async first() {
      if (/WHERE device=\? AND name=\?/.test(sql)) { const r = store.get(b[0] + '|' + b[1]); return r ? { body: r.body } : null; }
      if (/agent_last_post/.test(sql)) { const r = store.get('_meta|agent_last_post'); return r ? { body: r.body } : null; }
      return null;
    },
    async all() {
      let rows = [...store.values()];
      if (/kind='pc'/.test(sql)) rows = rows.filter(r => r.kind === 'pc');
      else if (/device != '_meta'/.test(sql)) rows = rows.filter(r => r.device !== '_meta');
      return { results: rows };
    },
  };
}
// Dummy values for the test only — the real key is a GitHub secret and must never live in the repo.
// The test just needs env.REPORT_KEY and the POST header to be equal, so any value works.
const KEY = 'test-report-key';
const WEB = 'test-web-client-id.apps.googleusercontent.com';
const env = { DB: { prepare: stmt }, REPORT_KEY: KEY, OWNER_EMAIL: 'yadavrkpacheriya@gmail.com', GOOGLE_CLIENT_ID: WEB + ',android' };

// mock Google tokeninfo so adminOk passes for the owner token
const real = globalThis.fetch;
globalThis.fetch = async (u, o) => String(u).includes('tokeninfo')
  ? new Response(JSON.stringify({ email: 'yadavrkpacheriya@gmail.com', email_verified: true, aud: WEB }), { status: 200 })
  : real(u, o);

let pass = 0, fail = 0;
const ok = (c, m) => { if (c) { pass++; console.log('  PASS ' + m); } else { fail++; console.log('  FAIL ' + m); } };

// the exact report the phone agent 1.14.5 produces: pc-<dev>.json, body kind:'phone'
const dev = 'Phone-A9SCX';
const body = JSON.stringify({ pc: dev, kind: 'phone', owner: '', dept: '', battery: 74, site: '', lat: 28.131, lon: 75.933, time: new Date().toISOString(), agent: '1.14.5', trail: [] });

// 1) agent posts with the correct key
let r = await worker.fetch(new Request('https://nd/api/agent?name=pc-' + dev + '.json&replace=1', { method: 'POST', headers: { 'X-ND-Report': KEY, 'Content-Type': 'application/json' }, body }), env);
ok(r.status === 200, 'agent report with correct key accepted (200), got ' + r.status);

// 2) wrong key rejected
let rw = await worker.fetch(new Request('https://nd/api/agent?name=pc-x.json', { method: 'POST', headers: { 'X-ND-Report': 'WRONG' }, body }), env);
ok(rw.status === 403, 'wrong key rejected (403), got ' + rw.status);

// 3) debug: report stored + agent_last_post recorded
let rd = await (await worker.fetch(new Request('https://nd/api/debug', { method: 'GET' }), env)).json();
ok(rd.total_reports === 1, 'debug total_reports=1, got ' + rd.total_reports);
ok(rd.pc_rows_body_kind_phone === 1, 'debug counts the phone pc-row, got ' + rd.pc_rows_body_kind_phone);
ok(rd.agent_last_post && typeof rd.agent_last_post.authOk === 'boolean', 'agent_last_post records that a report reached /api/agent');

// 4) admin /api/state returns the phone
let rs = await worker.fetch(new Request('https://nd/api/state', { method: 'GET', headers: { 'X-ND-User': 'faketoken' } }), env);
let sj = await rs.json();
ok(rs.status === 200, 'admin /api/state ok (200), got ' + rs.status);
const ph = (sj.phones || []).find(p => p.id === dev);
ok(!!ph, 'phone ' + dev + ' appears in the admin phones list');
ok(ph && ph.lat === 28.131 && ph.battery === 74, 'phone carries its location + battery');

// 5) admin with NO token is rejected
let rn = await worker.fetch(new Request('https://nd/api/state', { method: 'GET' }), env);
ok(rn.status === 403, 'admin /api/state without token rejected (403), got ' + rn.status);

console.log('\nRESULT: ' + pass + ' passed, ' + fail + ' failed');
process.exit(fail ? 1 : 0);
