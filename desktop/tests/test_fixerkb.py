import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_core as core  # noqa: E402
core.DATA_DIR = tempfile.mkdtemp()
import nd_fixerkb as KB  # noqa: E402


class Ask(unittest.TestCase):
    def one(self, q):
        r = KB.ask(q)
        return r[0]["id"] if r else None

    def test_dns(self):
        self.assertEqual(self.one("dns not working names not resolving"), "dns_fail")

    def test_brute_force(self):
        self.assertEqual(self.one("someone guessing password failed logins"), "brute_force")

    def test_camera(self):
        self.assertEqual(self.one("camera offline no video"), "cam_offline")

    def test_driver_code(self):
        self.assertEqual(self.one("code 43 device not working"), "driver_fail")

    def test_disk(self):
        self.assertEqual(self.one("c drive full low disk space"), "disk_full")

    def test_update_hex(self):
        self.assertEqual(self.one("windows update 0x8024 error"), "update_stuck")

    def test_no_match_empty(self):
        self.assertEqual(KB.ask(""), [])

    def test_gibberish_low(self):
        # unrelated words should match nothing
        self.assertEqual(KB.ask("banana helicopter zzz"), [])


class Status(unittest.TestCase):
    def test_verdict_all_up(self):
        rows = [{"name": "Internet (Cloudflare)", "state": "up", "ms": 50},
                {"name": "Google", "state": "up", "ms": 80}]
        self.assertIn("all up", KB.verdict(rows))

    def test_verdict_line_down(self):
        rows = [{"name": "Internet (Cloudflare)", "state": "down", "ms": None}]
        self.assertIn("your connection", KB.verdict(rows))

    def test_verdict_service_outage(self):
        rows = [{"name": "Internet (Cloudflare)", "state": "up", "ms": 50},
                {"name": "Microsoft 365", "state": "down", "ms": None}]
        v = KB.verdict(rows)
        self.assertIn("them, not you", v)

    def test_verdict_offline(self):
        rows = [{"name": "Internet (Cloudflare)", "state": "offline", "ms": None}]
        self.assertIn("no internet", KB.verdict(rows))


class History(unittest.TestCase):
    def test_log_and_read(self):
        KB.log_outage("internet", "test event")
        self.assertTrue(any(h["detail"] == "test event" for h in KB.read_outages()))


if __name__ == "__main__":
    unittest.main()
