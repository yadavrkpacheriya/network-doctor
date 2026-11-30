# -*- coding: utf-8 -*-
"""Last scan kept across restarts (nd_snapshot + NetworkDoctor._snapshot_restore). Rakesh, 30 Nov: after a
restart Devices / Cameras / Computers were empty and the Inventory said "online 0" until a scan finished."""
import os
import sys
import tempfile
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import nd_core as core  # noqa: E402
import nd_snapshot as SN  # noqa: E402


def _scan():
    """Records exactly as a scan produces them (build_devices + analyse), so the round trip is tested on the
    real shapes: sets of IPs, tuples of checks."""
    from test_warning_fixes import raw_with, fresh_db
    raw = raw_with({})
    raw["arp"].update({"192.168.0.156": {"3C:EF:8C:11:22:33"}, "192.168.0.48": {"00:E0:4C:68:00:48"}})
    raw["ping"].update({"192.168.0.156": 64, "192.168.0.48": 128})
    raw["ports"]["192.168.0.156"] = [554, 80]
    raw["nbns"]["192.168.0.48"] = {"name": "ACCOUNTS-PC", "group": "WORKGROUP"}
    db = fresh_db()
    devs = core.build_devices(raw, {}, db)
    issues, checks = core.analyse(raw, devs, db)
    return raw, devs, issues, checks


class RoundTrip(unittest.TestCase):
    def test_real_scan_records_come_back_identical(self):
        raw, devs, issues, checks = _scan()
        self.assertTrue(any(isinstance(v, set) for d in devs for v in d.values()))      # the hard part is present
        self.assertTrue(checks and isinstance(checks[0], tuple))
        d = tempfile.mkdtemp()
        p = os.path.join(d, "sub", "last_scan.json")
        self.assertTrue(SN.write(p, SN.dumps(devs, issues, checks, {"subnet": "192.168.0.0/24"})))
        snap = SN.load(p)
        self.assertEqual(snap["devices"], devs)
        self.assertEqual(snap["issues"], issues)
        self.assertEqual(snap["checks"], checks)
        self.assertEqual(snap["meta"]["subnet"], "192.168.0.0/24")
        self.assertFalse(os.path.exists(p + ".tmp"))

    def test_odd_values_survive_or_degrade_to_text(self):
        devs = [{"ip": "1.1.1.1", "online": True, "category": "x", "k": {1: "a", ("t", 2): {3}}, "b": b"\x00\xff",
                 "o": object, "__nd__": "a key that looks like the tag"}]
        back = SN._dec(__import__("json").loads(SN.dumps(devs, [], [])))["devices"][0]
        self.assertEqual(back["k"], {1: "a", ("t", 2): {3}})
        self.assertEqual(back["b"], b"\x00\xff")
        self.assertIsInstance(back["o"], str)
        self.assertEqual(back["__nd__"], "a key that looks like the tag")

    def test_old_damaged_or_foreign_files_are_ignored(self):
        raw, devs, issues, checks = _scan()
        d = tempfile.mkdtemp()
        p = os.path.join(d, "last_scan.json")
        self.assertIsNone(SN.load(p))                                            # no file
        SN.write(p, SN.dumps(devs, issues, checks, now=time.time() - 8 * 86400))
        self.assertIsNone(SN.load(p))                                            # older than a week
        SN.write(p, SN.dumps(devs, issues, checks, now=time.time() + 3 * 86400))
        self.assertIsNone(SN.load(p))                                            # clock was wrong when saved
        SN.write(p, SN.dumps(devs, issues, checks)[:200])
        self.assertIsNone(SN.load(p))                                            # cut off mid-write
        SN.write(p, '{"v": 99, "saved": %f, "devices": []}' % time.time())
        self.assertIsNone(SN.load(p))                                            # a future format
        SN.write(p, '{"v": 1, "saved": %f, "devices": [{"ip": "1.1.1.1"}, 7, "x"]}' % time.time())
        self.assertIsNone(SN.load(p))                                            # not device records

    def test_age_text(self):
        now = 1_800_000_000
        self.assertEqual(SN.age_text(now - 30, now), "a minute ago")
        self.assertEqual(SN.age_text(now - 12 * 60, now), "12 minutes ago")
        self.assertEqual(SN.age_text(now - 5 * 3600, now), "5 hours ago")


class AppRestore(unittest.TestCase):
    """The app's own restore, without a window."""
    def _app(self, d, net="192.168.0.0/24", devices=None, scanning=False):
        try:
            import NetworkDoctor as ND
        except ImportError as e:                # no Tk on this machine
            raise unittest.SkipTest(str(e))
        calls = []

        class V:
            def __init__(self, v=""):
                self.v = v

            def get(self):
                return self.v

            def set(self, v):
                self.v = v
        fake = types.SimpleNamespace(devices=devices or [], issues=[], checks=[], raw=None, db={"tags": {}},
                                     scanning=scanning, var_net=V(net), var_sum=V(), var_status=V("Ready."),
                                     fill_devices=lambda: calls.append("devices"),
                                     fill_problems=lambda: calls.append("problems"),
                                     fill_checks=lambda: calls.append("checks"),
                                     _tab_changed=lambda: calls.append("tab"),
                                     _snapshot_path=lambda: os.path.join(d, "last_scan.json"))
        fake._summary_text = lambda: ND.App._summary_text(fake)
        return ND, fake, calls

    def _save(self, d, net="192.168.0.0/24"):
        raw, devs, issues, checks = _scan()
        SN.write(os.path.join(d, "last_scan.json"), SN.dumps(devs, issues, checks, {"subnet": net}))
        return devs

    def test_lists_are_filled_from_the_last_scan_and_labelled(self):
        d = tempfile.mkdtemp()
        devs = self._save(d)
        ND, fake, calls = self._app(d)
        self.assertTrue(ND.App._snapshot_restore(fake))
        self.assertEqual(len(fake.devices), len(devs))
        self.assertEqual(calls, ["devices", "problems", "checks", "tab"])
        self.assertTrue(fake.var_sum.get().startswith("Last scan ("))
        self.assertIn("devices online", fake.var_sum.get())
        self.assertIn("last scan", fake.var_status.get())
        self.assertIsNone(fake.raw)                       # exports / reports still ask for a real scan

    def test_never_overwrites_live_results_or_another_network(self):
        d = tempfile.mkdtemp()
        self._save(d)
        ND, fake, calls = self._app(d, devices=[{"ip": "x"}])
        self.assertFalse(ND.App._snapshot_restore(fake))  # a scan already delivered
        ND, fake, calls = self._app(d, net="10.0.0.0/24")
        self.assertFalse(ND.App._snapshot_restore(fake))  # saved on a different network
        self.assertEqual(fake.devices, [])
        ND, fake, calls = self._app(tempfile.mkdtemp())
        self.assertFalse(ND.App._snapshot_restore(fake))  # first run: nothing saved yet

    def test_a_running_scan_keeps_its_own_progress_text(self):
        d = tempfile.mkdtemp()
        self._save(d)
        ND, fake, calls = self._app(d, scanning=True)
        fake.var_status.set("Finding devices...")
        self.assertTrue(ND.App._snapshot_restore(fake))
        self.assertEqual(fake.var_status.get(), "Finding devices...")


if __name__ == "__main__":
    unittest.main()
