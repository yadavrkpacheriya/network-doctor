# Network Doctor Cloud (Cloudflare) — deploy guide

This runs the phone backend **in the cloud, with no office PC**. The phone agent reports here, and the admin
app reads here after you sign in with your Google account. It uses Cloudflare Workers + D1 (database) + R2
(screenshot storage) — all on free/cheap tiers.

You do these steps once. Nothing here is automatic on my side; it's your Cloudflare account.

## 0. One-time tools
```
npm install -g wrangler
wrangler login            # opens the browser, sign in to your Cloudflare account
```

## 1. Create the database and storage
```
cd cloud
wrangler d1 create nd-cloud
```
Copy the `database_id` it prints into `wrangler.toml` (replace `PUT_YOUR_D1_DATABASE_ID_HERE`).
```
wrangler r2 bucket create nd-shots
wrangler d1 execute nd-cloud --file=schema.sql --remote
```

## 2. Set the secrets
```
wrangler secret put REPORT_KEY          # type any long random string — this is the agent's key
wrangler secret put OWNER_EMAIL         # yadavrkpacheriya@gmail.com
wrangler secret put GOOGLE_CLIENT_ID    # from step 5 (you can deploy first and set this after)
```

## 3. Deploy
```
wrangler deploy
```

## 4. Put it on your domain
Cloudflare dashboard → Workers & Pages → **nd-cloud** → Settings → Domains & Routes → **Add custom domain** →
`nd.pacheriya.com`. (Wait for the certificate to go green.)

Test it: open `https://nd.pacheriya.com/api/hello` — it should return `{"ok":true,"service":"nd-cloud"}`.

## 5. Google sign-in credential (so only your account can read)
Google Cloud Console → APIs & Services → Credentials → **Create credentials → OAuth client ID**:
- **Android** client: package `com.pacheriya.network_doctor` (the admin app) + the app's signing SHA-1
  fingerprint. Get the SHA-1 from the release keystore the CI signs with (`keytool -list -v -keystore <key>`),
  or from Play Console if you publish there.
- Also create a **Web** client (no redirect needed) — its client id is what `tokeninfo` reports as `aud` for
  ID tokens; put **both** client ids (comma-separated) into `GOOGLE_CLIENT_ID` via `wrangler secret put`.
- OAuth consent screen: External, add `yadavrkpacheriya@gmail.com` as a test user (or publish).

## 6. Point the apps at the cloud
- **Phone agent** (no new build needed): open it → Office details → **Office address** = `https://nd.pacheriya.com`,
  **Report key** = the `REPORT_KEY` you set in step 2. It now reports to the cloud. (Leave the LAN address blank.)
- **Admin app**: Phones → it signs in with Google and reads from the cloud (admin app build that carries the
  cloud URL + Google sign-in).

## 7. Backups (nothing lost permanently)
Your data now lives in D1 + R2. Two ways to keep off-site copies on your Google Drive every 3 days:
- **Scheduled export** (recommended): a Cloudflare Cron Trigger or a small scheduled job calls the admin API and
  writes a dump to Drive. (Ask Claude to add the export script once the Worker is live and you've given it the
  Worker URL + a Google token.)
- Manual: `wrangler d1 export nd-cloud --remote --output backup.sql` and copy R2 with `wrangler r2 object get`.

## What runs where
- `src/worker.js` — the whole phone API (agent ingest + admin reads), same paths as the PC app.
- `schema.sql` — D1 tables (`reports`, `policies`, `commands`).
- Screenshots → R2 bucket `nd-shots`, one object per shot, newest 40 kept per phone.

## Security notes
- The agent authenticates with `REPORT_KEY`. The admin app authenticates with your **Google ID token**, and the
  Worker only accepts your `OWNER_EMAIL` and your OAuth client — nobody else can read.
- No PC is involved. If you leave your job, delete the Worker, the D1 database and the R2 bucket (or just rotate
  `REPORT_KEY` and remove the custom domain) and everything is gone.
