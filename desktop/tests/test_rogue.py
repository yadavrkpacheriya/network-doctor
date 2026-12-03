"""Catching a program that hides, before it has sat there for three hours.

Rakesh, 1 Dec: "make sure breach will not happen again to any device again on network". The honest version
of that is: this shape can no longer go unnoticed. These tests use the real case as the benchmark, and -
just as importantly - every legitimate program on his network as the control.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_rogue as R  # noqa: E402

AGENT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "endpoint", "networkdoctor-agent.ps1")

REAL = {"name": "find.exe",
        "path": r"C:\ProgramData\VirtuContainer-c4567f6c-5bd7-450e-8242-ba62e8d3c8a6\find.exe",
        "gone": True, "signed": False, "cpu_share": 0.0,
        "conns": [{"ip": "46.8.127.244", "port": 443, "name": ""}]}

INNOCENT = [
    ("Tally", {"name": "tally.exe", "path": r"C:\Program Files\TallyPrime\tally.exe", "gone": False,
               "signed": True, "cpu_share": 0.3,
               "conns": [{"ip": "103.1.2.3", "port": 9000, "name": "tally.in"}]}),
    ("UltraViewer", {"name": "UltraViewer_Service.exe",
                     "path": r"C:\Program Files (x86)\UltraViewer\UltraViewer_Service.exe", "gone": False,
                     "signed": True, "cpu_share": 0.01,
                     "conns": [{"ip": "1.2.3.4", "port": 443, "name": "ultraviewer.net"}]}),
    ("the real find.exe", {"name": "find.exe", "path": r"C:\Windows\System32\find.exe", "gone": False,
                           "signed": True, "cpu_share": 0.0, "conns": []}),
    ("Sophos", {"name": "SSPService.exe", "path": r"C:\Program Files\Sophos\Sophos UI\SSPService.exe",
                "gone": False, "signed": True, "cpu_share": 0.2, "conns": []}),
    ("our own agent", {"name": "powershell.exe",
                       "path": r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                       "gone": False, "signed": True, "cpu_share": 0.02, "conns": []}),
    ("Chrome", {"name": "chrome.exe", "path": r"C:\Program Files\Google\Chrome\Application\chrome.exe",
                "gone": False, "signed": True, "cpu_share": 0.4,
                "conns": [{"ip": "142.250.1.1", "port": 443, "name": "google.com"}]}),
]


class TheRealCase(unittest.TestCase):
    def test_it_is_raised_as_critical(self):
        score, why = R.judge(REAL)
        self.assertGreaterEqual(score, R.CRITICAL)
        self.assertEqual(R.severity(score), "critical")

    def test_every_reason_is_named_in_plain_words(self):
        _, why = R.judge(REAL)
        joined = " ".join(why).lower()
        for expect in ("deleted from disk", "name of a windows program", "folder where programs are not",
                       "random name", "no maker's signature", "no name behind that address"):
            self.assertIn(expect, joined)

    def test_the_deleted_file_alone_is_already_a_warning(self):
        only = {"name": "x.exe", "path": r"C:\Program Files\Thing\x.exe", "gone": True, "signed": True,
                "cpu_share": 0, "conns": []}
        self.assertEqual(R.severity(R.judge(only)[0]), "warning")


class NoFalseAlarms(unittest.TestCase):
    def test_nothing_legitimate_on_his_network_is_flagged(self):
        for label, proc in INNOCENT:
            score, why = R.judge(proc)
            self.assertEqual(R.severity(score), "", f"{label} was flagged: {why}")

    def test_an_installer_running_from_temp_is_not_enough_on_its_own(self):
        setup = {"name": "setup.exe", "path": r"C:\Users\x\AppData\Local\Temp\setup.exe", "gone": False,
                 "signed": True, "cpu_share": 0.5, "conns": []}
        self.assertEqual(R.severity(R.judge(setup)[0]), "")

    def test_a_portable_tool_in_appdata_is_not_enough_either(self):
        tool = {"name": "notepad++.exe", "path": r"C:\Users\x\AppData\Local\Programs\npp\notepad++.exe",
                "gone": False, "signed": True, "cpu_share": 0.1, "conns": []}
        self.assertEqual(R.severity(R.judge(tool)[0]), "")


class Reporting(unittest.TestCase):
    def test_worst_first_and_quiet_ones_dropped(self):
        rows = [dict(REAL, pc="rahul"), dict(INNOCENT[0][1], pc="rakesh")]
        found = R.rows_to_findings(rows)
        self.assertEqual(len(found), 1)
        self.assertEqual(found[0]["pc"], "RAHUL")

    def test_the_summary_says_which_pc(self):
        found = R.rows_to_findings([dict(REAL, pc="rahul")])
        self.assertIn("RAHUL", R.summary(found))
        self.assertIn("No program is hiding", R.summary([]))

    def test_the_advice_keeps_the_evidence(self):
        a = R.advice({}).lower()
        self.assertIn("unplug", a)
        self.assertLess(a.index("unplug"), a.index("rescue"))     # cable first, tool second
        self.assertIn("leave the pc", a)
        self.assertIn("password", a)

    def test_it_admits_what_it_cannot_see(self):
        self.assertIn("camera", R.__doc__.lower())
        self.assertIn("router", R.__doc__.lower())


class AgentScoresTheSameWay(unittest.TestCase):
    def setUp(self):
        with open(AGENT, encoding="utf-8", errors="replace") as f:
            self.s = f.read()

    def test_the_agent_runs_it_periodically_but_only_when_the_pc_is_not_busy(self):
        # 2.3.14 (Rakesh, 3 Dec: "all PCs slow and hang"): Scan-Rogue is heavy (full process table), so it no
        # longer runs unconditionally at startup or every 5 min - the periodic run is gated behind Pc-Is-Busy,
        # and a user can force a deep run on demand with the Full scan (Run-FullScan).
        self.assertIn("if ($tick % 100 -eq 0 -and -not (Pc-Is-Busy)) { [void](Scan-Rogue) }", self.s)
        self.assertIn("function Run-FullScan", self.s)
        self.assertIn("[void](Scan-Rogue)", self.s[self.s.index("function Run-FullScan"):])
        # and it is NOT run blindly on every logon/update any more (that fired 26 PCs at once after an update)
        self.assertNotIn("[void](Scan-Rogue)  # and: is something hiding on this PC", self.s)

    def test_the_agent_uses_the_same_points_and_thresholds(self):
        fn = self.s[self.s.index("function Scan-Rogue"):self.s.index("function Scan-FileSystem")]
        self.assertIn("$score += 4", fn)      # deleted file
        self.assertIn("$score += 3", fn)      # disguise
        self.assertIn("if ($score -ge 3)", fn)
        self.assertIn('if ($score -ge 5) { "critical" }', fn)

    def test_a_critical_find_is_sent_at_once(self):
        fn = self.s[self.s.index("function Scan-Rogue"):self.s.index("function Scan-FileSystem")]
        self.assertIn('if ($sev -eq "critical") { Sync-Http }', fn)

    def test_the_agent_skips_windows_own_folders(self):
        fn = self.s[self.s.index("function Scan-Rogue"):self.s.index("function Scan-FileSystem")]
        self.assertIn('$low -like "*\\system32\\*"', fn)
        self.assertIn("continue", fn)


def load_tests(loader, tests, pattern):
    s = unittest.TestSuite()
    for c in (TheRealCase, NoFalseAlarms, Reporting, AgentScoresTheSameWay):
        s.addTests(loader.loadTestsFromTestCase(c))
    return s


if __name__ == "__main__":
    unittest.main()


class TheRealExplorerIsNotRogue(unittest.TestCase):
    """Rakesh, 1 Dec: every one of the 9 PCs was raising a warning about explorer.exe. The genuine
    Windows Explorer lives in C:\\Windows, not System32, so the disguise rule fired on all of them."""

    def test_windows_own_explorer_scores_zero(self):
        for p in (r"C:\Windows\Explorer.EXE", r"C:\WINDOWS\explorer.exe", r"c:\windows\Explorer.exe"):
            score, why = R.judge({"name": "explorer.exe", "path": p, "signed": True})
            self.assertEqual(score, 0, f"{p} -> {why}")

    def test_an_explorer_somewhere_else_is_still_caught(self):
        score, _ = R.judge({"name": "explorer.exe", "gone": True,
                                   "path": r"C:\ProgramData\Xyz-1234\explorer.exe", "signed": False})
        self.assertGreaterEqual(score, 5)

    def test_a_fake_system32_name_in_windows_root_is_still_caught(self):
        score, _ = R.judge({"name": "svchost.exe", "path": r"C:\Windows\svchost.exe"})
        self.assertGreaterEqual(score, 3)


class AddressesItHasConfirmed(unittest.TestCase):
    """Rakesh, 1 Dec: 103.155.204.191:9853 is the hosted Tally server four accounts PCs connect to."""

    def test_the_tally_server_is_on_the_list(self):
        self.assertIn("103.155.204.191", R.KNOWN_IPS)

    def test_a_known_address_never_scores(self):
        score, why = R.judge({"name": "mstsc.exe", "path": r"C:\Windows\System32\mstsc.exe",
                              "signed": True,
                              "conns": [{"ip": "103.155.204.191", "port": 9853, "name": ""}]})
        self.assertEqual(score, 0, why)

    def test_an_unknown_bare_address_still_scores(self):
        score, _ = R.judge({"name": "mstsc.exe", "path": r"C:\Windows\System32\mstsc.exe",
                            "signed": True,
                            "conns": [{"ip": "46.8.127.244", "port": 443, "name": ""}]})
        self.assertGreaterEqual(score, 2)

    def test_a_known_address_does_not_excuse_the_program_itself(self):
        score, _ = R.judge({"name": "find.exe", "gone": True, "signed": False,
                            "path": r"C:\ProgramData\VirtuContainer-c4567f6c-5bd7-450e-8242-ba62e8d3c8a6\find.exe",
                            "conns": [{"ip": "103.155.204.191", "port": 9853, "name": ""}]})
        self.assertGreaterEqual(score, 5)


class TrustedSwitchIsNotArpSpoofing(unittest.TestCase):
    """Rakesh, 1 Dec: his TP-Link ES216G managed switch (.3) answers ARP for the router IP (normal for a
    managed switch) and was flagged as 'ARP spoofing / a hacking tool' on every scan."""

    def _monitor(self):
        import nd_monitor as M
        return M.Monitor("192.168.0.0/24", "192.168.0.1", "192.168.0.70", None, None, use_sniffer=False)

    def test_monitor_has_a_trusted_router_mac_set(self):
        m = self._monitor()
        self.assertTrue(hasattr(m, "trusted_router_macs"))
        self.assertEqual(m.trusted_router_macs, set())

    def test_the_spoof_check_skips_a_trusted_mac(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "nd_monitor.py"), encoding="utf-8").read()
        # the guard must be on the same line that decides a spoof
        self.assertIn("mac != self.gw_mac and mac not in self.trusted_router_macs", src)

    def test_app_builds_the_trusted_set_from_network_equipment(self):
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "NetworkDoctor.py"), encoding="utf-8").read()
        self.assertIn("def _refresh_trusted_router_macs", src)
        self.assertIn("network equipment", src.lower())
