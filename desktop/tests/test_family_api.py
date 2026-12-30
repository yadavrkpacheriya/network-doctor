"""/api/family-* endpoints (9.183 for phone-agent 1.21.0)."""
import json
import os
import sys
import tempfile
import unittest
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_core           # noqa: E402  (patched)
import nd_share as SH    # noqa: E402
import nd_family as F    # noqa: E402


class FamilyApi(unittest.TestCase):
    def setUp(self):
        # Point nd_core.DATA_DIR at a tmp dir so the handlers' F.* calls land in isolation.
        self._old_data = nd_core.DATA_DIR
        self.d = tempfile.mkdtemp()
        nd_core.DATA_DIR = self.d
        self.pid = F.create(self.d, "Riya", 10)["id"]
        F.link_device(self.d, self.pid, "phone_id", "riya_pixel")

        self.store = {}
        self.srv = SH.ShareServer("ND", "9.9", lambda: {}, lambda n, a=None: {"ok": True},
                                    self.store, lambda: None)
        self.srv.port = 0
        try:
            self.srv.start()
        except Exception as e:
            self.skipTest(str(e))
        if not self.srv.httpd:
            self.skipTest("server did not start")
        self.base = f"http://127.0.0.1:{self.srv.httpd.server_address[1]}"

    def tearDown(self):
        try: self.srv.stop()
        except Exception: pass
        nd_core.DATA_DIR = self._old_data

    def post(self, path, body):
        req = urllib.request.Request(self.base + path, data=json.dumps(body).encode(),
                                      method="POST",
                                      headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())

    # ---- installed-apps ---------------------------------------------

    def test_installed_apps_updates_linked_profile(self):
        st, body = self.post("/api/family-installed-apps",
                              {"device_id": "riya_pixel",
                               "apps": ["com.whatsapp", "com.tiktok"]})
        self.assertEqual(200, st)
        self.assertTrue(body["ok"])
        self.assertIn("com.tiktok", body["new"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertIn("com.tiktok", p["installed_apps"])

    def test_installed_apps_unlinked_phone_is_ok(self):
        st, body = self.post("/api/family-installed-apps",
                              {"device_id": "stranger_phone", "apps": ["com.a"]})
        self.assertEqual(200, st)
        self.assertTrue(body.get("unlinked"))

    def test_installed_apps_missing_device_id_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as cm:
            self.post("/api/family-installed-apps", {"apps": []})
        self.assertEqual(400, cm.exception.code)

    # ---- unlock request ---------------------------------------------

    def test_unlock_request_lands_in_inbox(self):
        st, body = self.post("/api/family-unlock-request",
                              {"device_id": "riya_pixel", "blocked": "instagram.com",
                               "reason": "homework", "minutes": 20})
        self.assertEqual(200, st)
        self.assertTrue(body["ok"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(1, len(p["pending_unlock_requests"]))
        self.assertEqual("instagram.com", p["pending_unlock_requests"][0]["site"])

    def test_unlock_request_crazy_minutes_falls_back_to_30(self):
        self.post("/api/family-unlock-request",
                   {"device_id": "riya_pixel", "blocked": "a", "minutes": 99999})
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(30, p["pending_unlock_requests"][0]["minutes"])

    # ---- social alert -----------------------------------------------

    def test_social_alert_records(self):
        st, body = self.post("/api/family-social-alert",
                              {"device_id": "riya_pixel", "app": "WhatsApp",
                               "snippet": "sometimes i want to die",
                               "keywords": ["want to die"]})
        self.assertEqual(200, st)
        self.assertTrue(body["ok"])
        p = F.load(self.d)["profiles"][self.pid]
        self.assertEqual(1, len(p["social_alerts"]))

    def test_social_alert_server_side_keyword_match_when_empty(self):
        self.post("/api/family-social-alert",
                   {"device_id": "riya_pixel", "app": "Instagram",
                    "snippet": "i want to die", "keywords": []})
        p = F.load(self.d)["profiles"][self.pid]
        # Server should have re-matched the keyword even though the phone sent none.
        self.assertEqual(["want to die"], p["social_alerts"][0]["keywords"])


import urllib.error    # at bottom so earlier tests don't rely on it at import time


if __name__ == "__main__":
    unittest.main()
