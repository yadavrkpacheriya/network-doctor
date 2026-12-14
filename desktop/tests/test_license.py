"""Signed-licence unlock: the pure-Python Ed25519 verifier accepts a licence signed with the matching
private key, and rejects tampering, a wrong key, expiry, and garbage. Also checks the save/read/clear and
is_licensed() helpers against a temporary DATA_DIR."""
import base64
import json
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_license as L  # noqa: E402

try:
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey  # noqa: F401
    HAVE_CRYPTO = True
except Exception:
    HAVE_CRYPTO = False


def _b64u(b):
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def _sign(priv, email, exp=0, plan="pro"):
    payload = {"email": email, "plan": plan, "iat": int(time.time()), "exp": exp}
    body = _b64u(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
    sig = _b64u(priv.sign(body.encode()))
    return body + "." + sig


@unittest.skipUnless(HAVE_CRYPTO, "cryptography needed to sign test licences")
class Verify(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        cls.priv = Ed25519PrivateKey.generate()
        pub = cls.priv.public_key().public_bytes(serialization.Encoding.Raw,
                                                 serialization.PublicFormat.Raw)
        # point the module at this test key for the duration of the test
        cls._real_pub = L.PUBLIC_KEY_B64
        L.PUBLIC_KEY_B64 = base64.b64encode(pub).decode()
        # a second, unrelated key - its signatures must be rejected
        cls.other = Ed25519PrivateKey.generate()

    @classmethod
    def tearDownClass(cls):
        L.PUBLIC_KEY_B64 = cls._real_pub

    def test_valid(self):
        lic = _sign(self.priv, "owner@example.com")
        ok, info, reason = L.verify_license(lic)
        self.assertTrue(ok, reason)
        self.assertEqual(info["email"], "owner@example.com")

    def test_tampered_email_rejected(self):
        lic = _sign(self.priv, "owner@example.com")
        body, sig = lic.rsplit(".", 1)
        p = json.loads(base64.urlsafe_b64decode(body + "=="))
        p["email"] = "attacker@evil.com"
        nb = _b64u(json.dumps(p, separators=(",", ":"), sort_keys=True).encode())
        ok, _i, reason = L.verify_license(nb + "." + sig)
        self.assertFalse(ok)
        self.assertEqual(reason, "signature invalid")

    def test_wrong_key_rejected(self):
        lic = _sign(self.other, "owner@example.com")
        ok, _i, _r = L.verify_license(lic)
        self.assertFalse(ok)

    def test_expired_rejected(self):
        lic = _sign(self.priv, "owner@example.com", exp=int(time.time()) - 10)
        ok, _i, reason = L.verify_license(lic)
        self.assertFalse(ok)
        self.assertEqual(reason, "expired")

    def test_future_expiry_ok(self):
        lic = _sign(self.priv, "owner@example.com", exp=int(time.time()) + 3600)
        ok, _i, _r = L.verify_license(lic)
        self.assertTrue(ok)

    def test_garbage_rejected(self):
        for bad in ("", "not-a-licence", "a.b", "...", "x." + "y" * 10):
            ok, _i, _r = L.verify_license(bad)
            self.assertFalse(ok)

    def test_save_read_clear(self):
        d = tempfile.mkdtemp()
        lic = _sign(self.priv, "owner@example.com")
        self.assertFalse(L.is_licensed(d)[0])
        ok, info, _r = L.save_license(d, lic)
        self.assertTrue(ok)
        self.assertTrue(L.is_licensed(d)[0])
        self.assertEqual(L.is_licensed(d)[1]["email"], "owner@example.com")
        L.clear_license(d)
        self.assertFalse(L.is_licensed(d)[0])

    def test_save_refuses_invalid(self):
        d = tempfile.mkdtemp()
        ok, _i, _r = L.save_license(d, _sign(self.other, "owner@example.com"))
        self.assertFalse(ok)
        self.assertFalse(os.path.exists(L.license_path(d)))


@unittest.skipUnless(HAVE_CRYPTO, "cryptography needed to sign test licences")
class RealEmbeddedKey(unittest.TestCase):
    """With the real shipped public key, a licence signed by an unrelated key must never verify."""

    def test_foreign_signature_rejected(self):
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        lic = _sign(Ed25519PrivateKey.generate(), "owner@example.com")
        ok, _i, _r = L.verify_license(lic)
        self.assertFalse(ok)


class Trial(unittest.TestCase):
    """The free trial unlocks Pro for TRIAL_DAYS, then reverts; a licence always wins over the trial."""

    def test_fresh_trial_is_active_then_expires(self):
        d = tempfile.mkdtemp()
        active, days = L.trial_status(d)
        self.assertTrue(active)
        self.assertEqual(days, L.TRIAL_DAYS)
        self.assertEqual(L.pro_enabled(d), (True, "trial"))
        # fast-forward past the trial
        past = L.trial_start(d) + (L.TRIAL_DAYS + 1) * 86400
        self.assertEqual(L.trial_status(d, now=past), (False, 0))
        self.assertEqual(L.pro_enabled(d, now=past), (False, "none"))

    def test_obfuscation_roundtrips(self):
        t = 1734000000
        self.assertEqual(L._deobf(L._obf(t)), t)

    @unittest.skipUnless(HAVE_CRYPTO, "cryptography needed to sign test licences")
    def test_a_licence_overrides_the_trial(self):
        import base64 as _b64
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        priv = Ed25519PrivateKey.generate()
        pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        old = L.PUBLIC_KEY_B64
        L.PUBLIC_KEY_B64 = _b64.b64encode(pub).decode()
        try:
            d = tempfile.mkdtemp()
            lic = _sign(priv, "office@client.com")
            L.save_license(d, lic)
            # licensed -> trial is irrelevant (not active), and pro is 'licensed'
            self.assertEqual(L.trial_status(d), (False, 0))
            self.assertEqual(L.pro_enabled(d), (True, "licensed"))
        finally:
            L.PUBLIC_KEY_B64 = old


class Generator(unittest.TestCase):
    """The owner's make_license.py must sign licences the app's own verify_license() accepts (crypto interop)."""

    @unittest.skipUnless(HAVE_CRYPTO, "cryptography needed to sign test licences")
    def test_generator_format_verifies_in_app(self):
        import base64 as _b64
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
        from cryptography.hazmat.primitives import serialization
        priv = Ed25519PrivateKey.generate()
        pub = priv.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)
        # build exactly as tools/make_license.py does
        payload = {"email": "x@y.com", "plan": "pro", "iat": int(time.time()), "exp": 0}
        body = _b64u(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode())
        lic = body + "." + _b64u(priv.sign(body.encode()))
        old = L.PUBLIC_KEY_B64
        L.PUBLIC_KEY_B64 = _b64.b64encode(pub).decode()
        try:
            ok, pl, reason = L.verify_license(lic)
            self.assertTrue(ok, reason)
            self.assertEqual(pl["email"], "x@y.com")
        finally:
            L.PUBLIC_KEY_B64 = old


if __name__ == "__main__":
    unittest.main()
