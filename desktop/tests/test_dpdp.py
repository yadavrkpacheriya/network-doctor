# 9.166 tests - DPDP module. Covers all four pillars + the roll-up dashboard.
import json
import os
import re
import tempfile
import time
import unittest

import nd_dpdp as D


def _good_pc():
    return {"pc": "FINANCE-01", "health": {
        "updates_pending": 0, "av_running": True, "firewall_on": True,
        "bitlocker": "on", "local_admins": 2, "usb_blocked": True,
        "audit_days": 60, "screen_lock_mins": 10}}


def _bad_pc():
    return {"pc": "SHOPFLOOR-OLD", "health": {
        "updates_pending": 14, "av_running": False, "firewall_on": False,
        "bitlocker": "off", "local_admins": 7, "usb_blocked": False, "leakwatch_on": False,
        "audit_days": 3, "screen_lock_mins": 999}}


class SafeguardsScoreCheck(unittest.TestCase):

    def test_weights_sum_to_a_hundred(self):
        self.assertEqual(100, sum(w for _, w, _, _ in D.SAFEGUARD_CHECKS))

    def test_a_fully_hardened_pc_scores_a_hundred(self):
        self.assertEqual(100, D.safeguards_score(_good_pc())["score"])

    def test_an_unhardened_pc_scores_zero(self):
        self.assertEqual(0, D.safeguards_score(_bad_pc())["score"])

    def test_an_empty_report_scores_zero_safely(self):
        self.assertEqual(0, D.safeguards_score({})["score"])
        self.assertEqual(0, D.safeguards_score(None)["score"])

    def test_a_single_missing_check_only_drops_that_checks_weight(self):
        pc = _good_pc()
        pc["health"]["bitlocker"] = "off"
        self.assertEqual(80, D.safeguards_score(pc)["score"])

    def test_the_band_is_good_fair_or_poor_by_score(self):
        pc = _good_pc()
        self.assertEqual("good", D.safeguards_score(pc)["band"])
        pc["health"]["patches"] = False
        pc["health"]["bitlocker"] = "off"      # drop 20
        self.assertEqual("fair", D.safeguards_score(pc)["band"])

    def test_the_fleet_summary_averages_and_counts_bands(self):
        fleet = D.fleet_safeguards([_good_pc(), _bad_pc()])
        self.assertEqual(2, fleet["count"])
        self.assertEqual(50.0, fleet["avg"])
        self.assertEqual(1, fleet["bands"]["good"])
        self.assertEqual(1, fleet["bands"]["poor"])

    def test_the_fleet_summary_reports_the_single_most_failed_check(self):
        # Make 'firewall' fail on both PCs so it's the worst
        g = _good_pc(); g["health"]["firewall_on"] = False
        b = _bad_pc(); b["health"]["firewall_on"] = False
        fleet = D.fleet_safeguards([g, b])
        self.assertEqual("firewall", fleet["worst_check"])


class PersonalDataDiscoveryCheck(unittest.TestCase):

    def test_pan_pattern_matches_a_canonical_pan(self):
        self.assertTrue(re.search(D.PATTERNS["pan"], "His PAN is ABCDE1234F thanks"))

    def test_pan_pattern_does_not_match_a_stray_word(self):
        self.assertIsNone(re.search(D.PATTERNS["pan"], "ABCDE12345X"))   # one extra digit

    def test_aadhaar_pattern_matches_with_spaces(self):
        self.assertTrue(re.search(D.PATTERNS["aadhaar"], "Aadhaar 4532 1234 5678"))

    def test_mobile_pattern_matches_indian_mobile(self):
        self.assertTrue(re.search(D.PATTERNS["mobile"], "call me on +91 9876543210"))

    def test_an_empty_scan_summarises_without_crashing(self):
        s = D.summarise_pd_scan({})
        self.assertEqual(0, s["total_files"])

    def test_a_scan_counts_per_pattern(self):
        scan = {"files": [
            {"path": "c:/a.pdf", "pattern": "pan", "mtime": time.time(), "size": 1000},
            {"path": "c:/b.pdf", "pattern": "pan", "mtime": time.time(), "size": 500},
            {"path": "c:/c.pdf", "pattern": "aadhaar", "mtime": time.time(), "size": 300},
        ]}
        s = D.summarise_pd_scan(scan)
        self.assertEqual(3, s["total_files"])
        self.assertEqual(2, s["by_pattern"]["pan"])
        self.assertEqual(1, s["by_pattern"]["aadhaar"])

    def test_fleet_discovery_rolls_up_across_pcs(self):
        now = time.time()
        scans = {
            "PC1": {"files": [{"path": "x", "pattern": "pan", "mtime": now, "size": 100}]},
            "PC2": {"files": []},
        }
        f = D.fleet_discovery(scans)
        self.assertEqual(2, f["pcs_scanned"])
        self.assertEqual(1, f["pcs_with_finds"])
        self.assertEqual(1, f["total_files"])


class BreachTimerCheck(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.path = os.path.join(self.tmp, "breaches.json")

    def test_no_file_means_no_active_timers(self):
        self.assertEqual([], D.active_breach_timers(self.path))

    def test_opening_a_timer_makes_it_active(self):
        now = 1_735_000_000.0
        bid = D.open_breach_timer(self.path, "USB exfil at FINANCE-01", ["FINANCE-01"], now=now)
        self.assertTrue(bid.startswith("b"))
        active = D.active_breach_timers(self.path, now=now + 3600)    # 1h later
        self.assertEqual(1, len(active))
        self.assertAlmostEqual(71.0, active[0]["remaining_hours"], places=1)
        self.assertEqual("ok", active[0]["status"])

    def test_timer_turns_warn_then_red_then_overdue(self):
        now = 1_735_000_000.0
        D.open_breach_timer(self.path, "t", [], now=now)
        warn = D.active_breach_timers(self.path, now=now + 25 * 3600)  # 47 h left
        self.assertEqual("warn", warn[0]["status"])
        red = D.active_breach_timers(self.path, now=now + 50 * 3600)   # 22 h left
        self.assertEqual("red", red[0]["status"])
        over = D.active_breach_timers(self.path, now=now + 75 * 3600)  # -3 h
        self.assertEqual("overdue", over[0]["status"])

    def test_marking_notified_removes_from_active_list(self):
        bid = D.open_breach_timer(self.path, "t", [], now=1_735_000_000.0)
        self.assertEqual(1, len(D.active_breach_timers(self.path, now=1_735_000_000.0 + 10)))
        self.assertTrue(D.mark_breach_notified(self.path, bid, who="Rakesh", note="Form filed"))
        self.assertEqual(0, len(D.active_breach_timers(self.path, now=1_735_000_000.0 + 10)))

    def test_marking_an_unknown_id_returns_false(self):
        D.open_breach_timer(self.path, "t", [], now=1_735_000_000.0)
        self.assertFalse(D.mark_breach_notified(self.path, "nope"))


class RetentionCheck(unittest.TestCase):

    def test_a_recent_file_is_not_flagged(self):
        now = time.time()
        scans = {"PC1": {"files": [{"path": "new.pdf", "pattern": "pan", "mtime": now, "size": 100}]}}
        self.assertEqual([], D.retention_flags(scans, retention_days=30, now=now))

    def test_an_old_file_is_flagged(self):
        now = 1_735_000_000.0
        scans = {"PC1": {"files": [
            {"path": "old.pdf", "pattern": "pan", "mtime": now - 100 * 86400, "size": 500}]}}
        flags = D.retention_flags(scans, retention_days=30, now=now)
        self.assertEqual(1, len(flags))
        self.assertAlmostEqual(100.0, flags[0]["age_days"], places=1)

    def test_oldest_file_comes_first(self):
        now = 1_735_000_000.0
        scans = {"PC1": {"files": [
            {"path": "medium.pdf", "pattern": "pan", "mtime": now - 50 * 86400, "size": 1},
            {"path": "oldest.pdf", "pattern": "pan", "mtime": now - 500 * 86400, "size": 1},
            {"path": "old.pdf", "pattern": "pan", "mtime": now - 100 * 86400, "size": 1},
        ]}}
        flags = D.retention_flags(scans, retention_days=30, now=now)
        self.assertEqual("oldest.pdf", flags[0]["path"])


class DashboardSnapshotCheck(unittest.TestCase):

    def test_the_dashboard_rolls_up_all_four_pillars(self):
        tmp = tempfile.mkdtemp()
        path = os.path.join(tmp, "breaches.json")
        now = 1_735_000_000.0
        D.open_breach_timer(path, "test breach", ["PC1"], now=now - 10 * 3600)   # 62 h left
        snap = D.dashboard(
            pc_reports=[_good_pc(), _bad_pc()],
            scans_by_pc={"PC1": {"files": [
                {"path": "p.pdf", "pattern": "pan", "mtime": now, "size": 10}]}},
            breaches_json_path=path,
            now=now,
        )
        self.assertEqual(50.0, snap["safeguards"]["avg"])
        self.assertEqual(1, snap["discovery"]["total_files"])
        self.assertEqual(1, len(snap["breach_timers"]))
        self.assertIn("overall_ready", snap)
        # with a poor PC + 1 open breach the fleet is NOT DPDP-ready
        self.assertFalse(snap["overall_ready"])


if __name__ == "__main__":
    unittest.main()
