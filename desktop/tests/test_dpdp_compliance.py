"""DPDP compliance support: fleet snapshot + breach register (nd_dpdp_compliance)."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_dpdp_compliance as DC  # noqa: E402


def _assess(verdict, checks):
    return {"verdict": verdict, "checks": checks, "reasons": [], "fixes": []}


class FleetSnapshot(unittest.TestCase):
    def test_counts_verdicts_and_controls(self):
        assessments = [
            ("PC-OK", _assess("OK", {"encrypted": "pass", "firewall": "pass", "antivirus": "pass",
                                     "screen_lock": "pass", "os_supported": "pass"})),
            ("PC-FIX", _assess("FIX", {"encrypted": "fail", "firewall": "pass", "antivirus": "pass",
                                       "screen_lock": "fail", "os_supported": "pass"})),
            ("PC-OLD", _assess("REPLACE", {"encrypted": "unknown", "firewall": "unknown", "antivirus": "unknown",
                                           "screen_lock": "unknown", "os_supported": "fail"})),
        ]
        s = DC.fleet_snapshot(assessments)
        self.assertEqual(s["total"], 3)
        self.assertEqual(s["verdicts"], {"OK": 1, "FIX": 1, "UPGRADE": 0, "REPLACE": 1})
        self.assertEqual(s["compliant"], 1)
        self.assertEqual(s["compliant_pct"], 33)
        enc = next(c for c in s["controls"] if c["key"] == "encrypted")
        self.assertEqual((enc["pass"], enc["fail"], enc["unknown"]), (1, 1, 1))
        self.assertEqual(sorted(s["needs_action"]), ["PC-FIX", "PC-OLD"])

    def test_empty_is_safe(self):
        s = DC.fleet_snapshot([])
        self.assertEqual(s["total"], 0)
        self.assertEqual(s["compliant_pct"], 0)
        self.assertEqual(DC.readiness_lines(s, []), ["No PC reports yet - run the agents, then this fills in."])


class BreachRegister(unittest.TestCase):
    def test_only_real_incidents_included_newest_first(self):
        now = time.time()
        alerts = [
            {"kind": "breach", "sev": "critical", "status": "fixed", "t": now - 100,
             "text": "RAHUL-ACCOUNTS: Possible breach: find.exe loader beaconing out"},
            {"kind": "slow_cpu", "sev": "warning", "status": "open", "t": now - 50,
             "text": "HR: PC is slow"},                       # not a breach -> excluded
            {"kind": "", "sev": "critical", "status": "contained", "t": now - 10,
             "text": "SUMIT: treat this PC as breached - ransom note found"},   # hard-proof phrase -> included
        ]
        reg = DC.breach_register(alerts, now=now)
        self.assertEqual(len(reg), 2)
        self.assertEqual(reg[0]["pc"], "SUMIT")              # newest first
        self.assertEqual(reg[1]["pc"], "RAHUL-ACCOUNTS")
        self.assertEqual(reg[1]["action"], "Remediated")     # status fixed -> Remediated
        self.assertTrue(all("slow" not in r["summary"].lower() for r in reg))

    def test_72h_window(self):
        now = time.time()
        reg = [
            {"when_ep": int(now - 3600), "pc": "A"},          # 1h ago
            {"when_ep": int(now - 80 * 3600), "pc": "B"},     # 80h ago (outside 72h)
        ]
        recent, n = DC.register_within_hours(reg, 72, now=now)
        self.assertEqual(n, 1)
        self.assertEqual(recent[0]["pc"], "A")

    def test_csv_rows_have_controls_and_register(self):
        s = DC.fleet_snapshot([("PC-OK", _assess("OK", {"encrypted": "pass", "firewall": "pass",
                                                         "antivirus": "pass", "screen_lock": "pass",
                                                         "os_supported": "pass"}))])
        reg = [{"when": "2026-12-16 10:00", "when_ep": 1, "pc": "X", "severity": "Critical",
                "action": "Remediated", "summary": "malware removed"}]
        header, rows = DC.csv_rows(s, reg)
        self.assertEqual(header[0], "Section")
        self.assertTrue(any(r[0] == "Safeguard control" for r in rows))
        self.assertTrue(any(r[0] == "Breach register" for r in rows))


if __name__ == "__main__":
    unittest.main()
