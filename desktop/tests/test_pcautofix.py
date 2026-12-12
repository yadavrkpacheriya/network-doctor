import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import nd_pcautofix as P  # noqa: E402

FIX = {"disk_errors": ("fix-disk", "Free & check disk"), "malware": ("fix-security", "Security clean"),
       "crashes": ("fix-crash", "Blue-screen repair"), "slow_cpu": ("fix-cpuram", "Free CPU/RAM")}


def A(i, text, kind, **kw):
    d = {"id": i, "text": text, "status": "open", "_kind": kind}
    d.update(kw)
    return d


def plan(alerts, hist=None, verdict="genuine", now=1000000):
    return P.plan(alerts, lambda a: a["_kind"], lambda a: verdict, FIX, hist or {}, now=now)


class PlanTest(unittest.TestCase):
    def test_disk_and_malware_queue_safe_jobs(self):
        got = plan([A(1, "RAHUL-PC: disk errors on C:", "disk_errors"), A(2, "RAHUL-PC: malware found", "malware")])
        jobs = sorted((g["pc"], g["job"]) for g in got)
        self.assertEqual(jobs, [("RAHUL-PC", "fix-disk-auto"), ("RAHUL-PC", "fix-security")])

    def test_disruptive_jobs_stay_manual(self):
        self.assertEqual(plan([A(1, "PC1: blue screen", "crashes"), A(2, "PC1: cpu high", "slow_cpu")]), [])

    def test_groups_alerts_per_pc_and_job(self):
        got = plan([A(1, "PC1: disk errors", "disk_errors"), A(2, "x", "disk_errors", pc="pc1"),
                    A(3, "PC2: disk errors", "disk_errors")])
        by = {g["pc"].upper(): g["ids"] for g in got}
        self.assertEqual(by["PC1"], [1, 2])
        self.assertEqual(by["PC2"], [3])

    def test_skips_false_alarms_closed_and_trying_and_no_pc(self):
        self.assertEqual(plan([A(1, "PC1: disk errors", "disk_errors")], verdict="likely_false"), [])
        self.assertEqual(plan([A(1, "PC1: disk errors", "disk_errors", status="fixed")]), [])
        self.assertEqual(plan([A(1, "PC1: disk errors", "disk_errors", autofix="trying: Disk repair")]), [])
        self.assertEqual(plan([A(1, "disk errors on some machine", "disk_errors")]), [])

    def test_once_a_day_per_pc_and_job(self):
        a = [A(1, "PC1: disk errors", "disk_errors")]
        self.assertEqual(plan(a, hist={"PC1|fix-disk-auto": 1000000 - 3600}), [])
        self.assertEqual(len(plan(a, hist={"PC1|fix-disk-auto": 1000000 - 25 * 3600})), 1)

    def test_odd_alert_does_not_stop_the_rest(self):
        def kind_of(a):
            if a["id"] == 1:
                raise ValueError("bad")
            return a["_kind"]
        got = P.plan([A(1, "PC1: ?", "x"), A(2, "PC2: malware", "malware")], kind_of, lambda a: "check", FIX, {},
                     now=5)
        self.assertEqual([g["pc"] for g in got], ["PC2"])


class ResultsTest(unittest.TestCase):
    def test_newer_result_row_closes_older_is_ignored(self):
        pending = {1: {"pc": "PC1", "job": "fix-disk-auto", "t": 1000}, 2: {"pc": "PC2", "job": "fix-security",
                                                                           "t": 1000}}
        rows = [{"pc": "pc1", "kind": "fix_disk", "severity": "ok", "detail": "repaired C:", "t": 1100},
                {"pc": "PC2", "kind": "fix_security", "severity": "ok", "detail": "old", "t": 100}]
        self.assertEqual(P.match_results(pending, rows), {1: (True, "repaired C:")})

    def test_warning_result_is_not_ok(self):
        pending = {1: {"pc": "PC1", "job": "fix-disk-auto", "t": 1000}}
        rows = [{"pc": "PC1", "kind": "fix_disk", "severity": "warning", "detail": "replace the disk", "t": 2000}]
        self.assertEqual(P.match_results(pending, rows), {1: (False, "replace the disk")})


class LogTest(unittest.TestCase):
    def test_log_round_trip(self):
        with tempfile.TemporaryDirectory() as d:
            path = P.default_log_path(d)
            P.log_line(path, {"pc": "PC1", "job": "fix-security", "label": "Security clean", "kinds": ["malware"],
                              "ids": [7]}, now=42)
            got = P.read_log(path)
            self.assertEqual(got[0]["pc"], "PC1")
            self.assertEqual(got[0]["alerts"], [7])
            self.assertEqual(got[0]["by"], "auto")
            self.assertIn("PC1", P.trying_note({"pc": "PC1", "label": "Security clean"}, now=42))


class CloseTest(unittest.TestCase):
    def test_only_finished_disk_repairs_close(self):
        self.assertTrue(P.closes_alert("fix-disk-auto", True, "repaired the file system on C: (online, done now)"))
        self.assertTrue(P.closes_alert("fix-disk-auto", True, "the file system is already healthy; SMART OK"))
        self.assertFalse(P.closes_alert("fix-disk-auto", True, "scheduled a file-system repair on D: for the next restart"))
        self.assertFalse(P.closes_alert("fix-disk-auto", False, "replace the disk"))
        self.assertFalse(P.closes_alert("fix-security", True, "firewall on; quick virus scan started"))


class StateTest(unittest.TestCase):
    def test_state_word_for_phone(self):
        self.assertEqual(P.autofix_state("trying: Disk repair queued"), "trying")
        self.assertEqual(P.autofix_state("done: repaired C:"), "done")
        self.assertEqual(P.autofix_state("trying"), "trying")
        self.assertEqual(P.autofix_state("failed: no pool"), "failed: no pool")
        self.assertEqual(P.autofix_state(""), "")


class AgentTest(unittest.TestCase):
    def test_agent_has_no_delete_repair_and_no_instant_dismount(self):
        p = os.path.join(os.path.dirname(__file__), "..", "..", "endpoint", "networkdoctor-agent.ps1")
        s = open(p, encoding="utf-8-sig").read()
        self.assertIn('if (Want "fix-disk-auto") { Fix-Disk -RepairOnly', s)  # ...; $didFix = $true (re-report after)
        self.assertNotIn('-ArgumentList "${dl}: /f /r /x"', s)
        self.assertNotIn('-ArgumentList "$($dl): /f /r /x"', s)
        self.assertIn("if (-not $RepairOnly) { try {", s)

    def test_requested_fixes_run_promptly_and_re_report(self):
        # 12 Dec (Rakesh: "says sent but PC never changes / runs but comes back"). IT-requested jobs must be picked
        # up every ~60s (not ~5 min), and after a single fix the agent must re-check + push a fresh report so the
        # cleared finding drops off the app at once.
        p = os.path.join(os.path.dirname(__file__), "..", "..", "endpoint", "networkdoctor-agent.ps1")
        s = open(p, encoding="utf-8-sig").read()
        self.assertIn("if ($tick % 20 -eq 0) { Do-Requests }", s)      # ~60s, was % 100 (~5 min)
        # a single fix sets $didFix and then re-reads health + re-scans + re-reports
        block = s[s.index("$didFix = $false"):s.index("function Fix-CpuRam")]
        self.assertIn("if ($didFix) {", block)
        self.assertIn("Get-PcHealth", block)
        self.assertIn("Write-SelfReport", block)
        self.assertIn("Sync-Http", block)


if __name__ == "__main__":
    unittest.main()
