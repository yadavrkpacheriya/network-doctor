# -*- coding: utf-8 -*-
"""Standby-brain pack: write/read, heartbeat, deterministic election, offline token validation, safe-action gate.
Rakesh, 10 Dec: the phone must keep working if his main office PC is off - this is the data contract behind that."""
import os
import tempfile
import time
import unittest

import nd_brainpack as BP


class BrainPackWriteRead(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.now = time.time()

    def test_write_then_read_roundtrips_the_snapshot(self):
        BP.write_pack(self.d, {"livepcs": [1, 2], "alerts": []}, ["tok-A"], "rk", "192.168.0.5", now=self.now)
        p = BP.read_pack(self.d)
        self.assertEqual(p["snap"].get("livepcs"), [1, 2])
        self.assertTrue(p["snap"].get("_standby"))           # phone sees the standby flag -> shows the banner
        self.assertEqual(int(p["snap"]["_standby_saved"]), int(self.now))

    def test_missing_pack_is_empty_not_an_error(self):
        p = BP.read_pack(tempfile.mkdtemp())
        self.assertEqual(p["meta"], {})
        self.assertEqual(p["snap"], {})

    def test_heartbeat_alive_then_stale(self):
        BP.write_pack(self.d, {}, ["t"], "rk", "192.168.0.5", now=self.now)
        p = BP.read_pack(self.d)
        self.assertTrue(BP.app_is_alive(p, now=self.now + 10))
        self.assertFalse(BP.app_is_alive(p, now=self.now + BP.HEARTBEAT_GRACE + 1))


class Election(unittest.TestCase):
    def test_lowest_ip_wins_deterministically(self):
        c = ["192.168.0.27", "192.168.0.5", "192.168.0.70", "192.168.0.9"]
        self.assertEqual(BP.elect_standby(c), "192.168.0.5")
        # order must not matter
        self.assertEqual(BP.elect_standby(list(reversed(c))), "192.168.0.5")

    def test_junk_ips_ignored(self):
        self.assertEqual(BP.elect_standby(["", "notanip", "10.0.0.2"]), "10.0.0.2")
        self.assertEqual(BP.elect_standby([]), "")

    def test_is_elected(self):
        c = ["192.168.0.5", "192.168.0.27"]
        self.assertTrue(BP.is_elected("192.168.0.5", c))
        self.assertFalse(BP.is_elected("192.168.0.27", c))


class TokenValidation(unittest.TestCase):
    def test_token_ok_only_for_published_tokens(self):
        BP.write_pack(tempfile.mkdtemp(), {}, ["good1", "good2"], "rk", "192.168.0.5")
        meta = BP.build_meta(["good1", "good2"], "rk", "192.168.0.5")
        self.assertTrue(BP.token_ok(meta, "good1"))
        self.assertTrue(BP.token_ok(meta, "good2"))
        self.assertFalse(BP.token_ok(meta, "evil"))
        self.assertFalse(BP.token_ok(meta, ""))

    def test_raw_token_is_never_in_the_pack(self):
        meta = BP.build_meta(["super-secret-token"], "report-key", "192.168.0.5")
        blob = str(meta)
        self.assertNotIn("super-secret-token", blob)       # only hashes are stored
        self.assertNotIn("report-key", blob)


class SafeActions(unittest.TestCase):
    def test_scan_and_quarantine_allowed_router_refused(self):
        self.assertEqual(BP.standby_action_want("fullscan"), (True, "deep-scan"))
        self.assertEqual(BP.standby_action_want("uncontain"), (True, "netshield-off"))
        self.assertEqual(BP.standby_action_want("router_cmd"), (False, None))
        self.assertEqual(BP.standby_action_want("fix-disk"), (False, None))


if __name__ == "__main__":
    unittest.main()
