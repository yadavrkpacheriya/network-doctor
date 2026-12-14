# Network Doctor — phone licence maker

Make Pro licences for customers **from your phone**. No server, no internet needed. One HTML file.

## What's here
- `license-maker.html` — open this in your phone's browser. It generates and signs licences entirely on the
  phone (offline). `nacl.min.js` is bundled inside it, so the single file is all you need.
- `nacl.min.js` — the signing library (TweetNaCl, MIT), already inlined into the HTML. Kept here for reference.

## Security — read once
Your **private key** is the master key to every Pro sale. Anyone who has it can make unlimited free licences and
your paid product stops being worth anything.
- Keep the private key **only** on your phone and in your **private Google Drive**.
- **Never** put the private key on GitHub — not even a private repo. (This folder's HTML is safe to put on GitHub;
  the key is NOT stored in the file — it lives in your phone's browser storage and your Drive backup.)
- The **public** key is safe to share and to commit — it only *checks* licences, it can't make them.

## First-time setup (do once)
1. Put `license-maker.html` somewhere you can open it on your phone — e.g. upload it to Google Drive and open it
   in Chrome, or save it to the phone and open with the browser.
2. Tap **"Create a brand-new key"**. This makes your key pair.
3. Tap **"Show my private key"**, copy it, and **save it in a private Google Drive note** — this is your backup.
4. Copy the **public key** shown on the page. Put it into the app so the app trusts your licences:
   - Desktop: `desktop/nd_license.py` → `PUBLIC_KEY_B64 = "<your public key>"`
   - (Mobile Activate-Pro screen uses the same public key when that screen is built.)
   Commit that public-key change and let the app rebuild. **Do this before selling** — otherwise the shipped app
   still trusts the old key and your new licences won't unlock it.

## Issue a licence (every sale)
1. Open `license-maker.html` on your phone.
2. Type the customer's **email / site name**, pick the **length** (1 year, etc.).
3. Tap **"Make licence"**, then **"Copy licence"**.
4. Send that line to the customer. They paste it into **Network Doctor → Setup → Pro / Activate**.

## New phone
1. Open `license-maker.html` on the new phone (from Google Drive).
2. Paste your saved **private key** into the "restore" box and tap **"Use this key"**.
3. You can issue licences again. Nothing else to move.

## How it ties to the app
A licence is `<base64url(json)>.<base64url(ed25519-signature)>` — exactly what `nd_license.verify_license()`
accepts. The JSON is `{"email","plan","iat","exp"}`, `exp` 0 = never expires. The desktop tool
`tools/make_license.py` makes the identical format from a computer, if you ever prefer that.
