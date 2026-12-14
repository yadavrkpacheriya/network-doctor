#!/usr/bin/env python3
r"""make_license.py - issue a signed Network Doctor Pro licence to a paying customer.

This is the OWNER's tool. It holds the Ed25519 PRIVATE key (which never ships in the app) and signs a small
payload the app's nd_license.verify_license() will accept. Run it on your own machine only.

FIRST TIME - make your key pair (run once, keep the private key secret and SAFE - losing it means no new
licences; leaking it lets anyone mint licences):

    python3 tools/make_license.py --newkey

It prints a PUBLIC key (put it in desktop/nd_license.py PUBLIC_KEY_B64 and the mobile app) and writes the
PRIVATE key to  tools/.license_key  (git-ignored). Back that file up somewhere safe and offline.

ISSUE A LICENCE for a customer (after they pay / you invoice them):

    python3 tools/make_license.py --email office@client.com --plan pro --days 365
    python3 tools/make_license.py --email office@client.com --plan pro --perpetual

It prints the licence string. Send it to the customer; they paste it into Network Doctor > Activate Pro.

The licence is  <base64url(json)>.<base64url(ed25519 sig)>  exactly as the app expects. Payload fields:
  email  (who it's for - shown in the app),  plan,  iat (issued),  exp (0 = perpetual).

Needs the 'cryptography' package:  pip install cryptography
"""
import argparse
import base64
import json
import os
import sys
import time

KEY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".license_key")


def _b64u(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode("ascii").rstrip("=")


def _load_priv():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    if not os.path.exists(KEY_FILE):
        sys.exit("No private key yet. Run:  python3 tools/make_license.py --newkey")
    with open(KEY_FILE, "rb") as f:
        raw = f.read().strip()
    seed = base64.b64decode(raw)
    return Ed25519PrivateKey.from_private_bytes(seed)


def new_key():
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
    from cryptography.hazmat.primitives import serialization
    if os.path.exists(KEY_FILE):
        sys.exit("A private key already exists at %s - refusing to overwrite it (that would invalidate every "
                 "licence already issued). Delete it by hand only if you are sure." % KEY_FILE)
    priv = Ed25519PrivateKey.generate()
    seed = priv.private_bytes(serialization.Encoding.Raw, serialization.PrivateFormat.Raw,
                              serialization.NoEncryption())
    with open(KEY_FILE, "wb") as f:
        f.write(base64.b64encode(seed))
    try:
        os.chmod(KEY_FILE, 0o600)
    except Exception:
        pass
    pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
    print("Private key written to: %s  (keep it SECRET and backed up)" % KEY_FILE)
    print()
    print("PUBLIC key (paste into desktop/nd_license.py PUBLIC_KEY_B64 and the mobile app):")
    print("    PUBLIC_KEY_B64 = \"%s\"" % base64.b64encode(pub).decode("ascii"))
    print()
    print("After updating the public key, re-issue any licences you had signed with an older key.")


def issue(email, plan, days, perpetual):
    priv = _load_priv()
    now = int(time.time())
    exp = 0 if perpetual else now + int(days) * 86400
    payload = {"email": email, "plan": plan, "iat": now, "exp": exp}
    body = _b64u(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("ascii"))
    sig = priv.sign(body.encode("ascii"))
    lic = body + "." + _b64u(sig)
    print(lic)
    import datetime
    when = "perpetual" if perpetual else datetime.datetime.utcfromtimestamp(exp).strftime("%Y-%m-%d")
    print("\n(for %s, plan=%s, valid until %s - send the line above to the customer)" % (email, plan, when),
          file=sys.stderr)


def main():
    ap = argparse.ArgumentParser(description="Issue a Network Doctor Pro licence.")
    ap.add_argument("--newkey", action="store_true", help="create a new signing key pair (run once)")
    ap.add_argument("--email", help="the customer's email / site identifier (shown in the app)")
    ap.add_argument("--plan", default="pro", help="plan name (default: pro)")
    ap.add_argument("--days", type=int, default=365, help="licence length in days (default: 365)")
    ap.add_argument("--perpetual", action="store_true", help="never-expiring licence (exp=0)")
    a = ap.parse_args()
    if a.newkey:
        new_key()
        return
    if not a.email:
        ap.error("give --email, or --newkey to create your key first")
    issue(a.email, a.plan, a.days, a.perpetual)


if __name__ == "__main__":
    main()
