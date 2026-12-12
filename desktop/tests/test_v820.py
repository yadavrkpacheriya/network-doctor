# -*- coding: utf-8 -*-
"""8.20 / agent 2.9.0 (Rakesh, 11 Dec): agent slowness, screenshots that never arrived, weak firewall/antivirus
checks, cleared failed-login alerts coming back, flickering pop-ups."""
import os
import sys
import tempfile
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import nd_agentdrop as AD  # noqa: E402
import nd_alerts as AL  # noqa: E402

try:
    import NetworkDoctor as ND
except Exception:                         # tkinter missing on the headless box - the Windows build has it
    ND = None
NEED_TK = unittest.skipIf(ND is None, "tkinter not available")

AGENT = open(os.path.join(os.path.dirname(os.path.dirname(HERE)), "endpoint", "networkdoctor-agent.ps1"),
             encoding="utf-8").read()


def _fn(name, nxt):
    return AGENT[AGENT.index("function " + name):AGENT.index("function " + nxt)]


class AgentIsLight(unittest.TestCase):
    def test_no_wmi_every_3_seconds_for_usb(self):
        rem = AGENT[AGENT.index("function Removable"):]
        rem = rem[:rem.index("\n}\n")]
        self.assertNotIn("Win32_LogicalDisk", rem)
        self.assertIn("DriveInfo", rem)

    def test_jobs_fetched_in_one_batch(self):
        self.assertIn("what=*", AGENT)
        self.assertIn("function Central-Up", AGENT)

    def test_signature_and_dns_are_cached(self):
        scan = _fn("Scan-Rogue", "Clean-Rogues")
        self.assertNotIn("Get-AuthenticodeSignature", scan)
        self.assertIn("Sig-Status", scan)
        self.assertIn("Ptr-Name", scan)

    def test_health_rows_are_valid_powershell(self):
        self.assertNotIn('Health-Row "driver" (if', AGENT)
        self.assertNotIn('Health-Row "disk_space" (if', AGENT)

    def test_screen_now_not_every_3_seconds(self):
        self.assertIn('($tick % 20 -eq 0) -and (Want "screen-now")', AGENT)


class AgentSecurity(unittest.TestCase):
    def test_posture_check(self):
        chk = _fn("Security-Check", "Fix-Security")
        for k in ("Get-MpComputerStatus", "Get-MpThreatDetection", "Get-NetFirewallProfile", "EnableSMB1Protocol",
                  "EnableLUA", "ExclusionPath", "PUAProtection", "AntivirusSignatureAge"):
            self.assertIn(k, chk, k)
        self.assertIn("try { $found += Security-Check } catch {}", AGENT)

    def test_fix_is_stronger_and_undoable(self):
        fix = _fn("Fix-Security", "Undo-Security")
        for k in ("$SecBefore", "Update-MpSignature", "Remove-MpThreat", "PUAProtection Enabled",
                  "DefaultInboundAction Block", "EnableLowCpuPriority"):
            self.assertIn(k, fix, k)
        self.assertNotIn("Remove-MpPreference", fix)       # exclusions are reported, never removed
        self.assertIn('if (Want "undo-security") { Undo-Security', AGENT)  # ...; $didFix (re-report after fix)

    def test_shot_task_removed_on_uninstall(self):
        self.assertIn("$FixName, $ShotName)", AGENT)


class PrivateRecordsArrive(unittest.TestCase):
    def test_names(self):
        for good in ("shot-RAHUL-20261211-101010.jpg", "activity-RAHUL-20261211.csv", "screennames-RAHUL.csv"):
            self.assertTrue(AD.valid_name(good), good)
        for bad in ("shot-../x.jpg", "activity-RAHUL.json", "shot-RAHUL.png", "screennames-RAHUL.txt"):
            self.assertFalse(AD.valid_name(bad), bad)

    def test_stored_in_private_folder(self):
        d = tempfile.mkdtemp()
        code, ans = AD.accept(d, "shot-PC1-1.jpg", 0, True, b"\xff\xd8abc")
        self.assertEqual((code, ans["size"]), (200, 5))
        self.assertTrue(os.path.isfile(os.path.join(d, "private", "shot-PC1-1.jpg")))
        self.assertFalse(os.path.exists(os.path.join(d, "shot-PC1-1.jpg")))
        self.assertEqual(AD.accept(d, "shot-PC1-2.jpg", 0, True, b"notjpeg")[0], 400)
        self.assertEqual(AD.accept(d, "shot-PC1-2.jpg", 0, False, b"\xff\xd8")[0], 400)
        code, ans = AD.accept(d, "activity-PC1-20261211.csv", 0, False, b"a,b\r\n")
        self.assertEqual(code, 200)
        self.assertEqual(AD.accept(d, "activity-PC1-20261211.csv", 0, False, b"")[1]["size"], 5)  # size probe
        self.assertTrue(os.path.isfile(os.path.join(d, "private", "activity-PC1-20261211.csv")))


@NEED_TK
class WantsBatch(unittest.TestCase):
    def test_all_jobs_in_one_answer(self):

        class Fake:
            _agent_want_token = ND.App._agent_want_token

            def __init__(self):
                self.jobs = {"PC1": {"fix-security": "200"}, "ALL": {"quickscan": "100", "fix-security": "150"}}

            def _agent_want_jobs(self):
                return self.jobs
        f = Fake()
        self.assertEqual(f._agent_want_token("pc1", "*"), {"fix-security": "200", "quickscan": "100"})
        self.assertEqual(f._agent_want_token("pc1", "quickscan"), "100")


class ClearedLoginAlertsStayCleared(unittest.TestCase):
    def test_every_close_reaches_the_hook(self):
        d = tempfile.mkdtemp()
        log = AL.AlertLog(os.path.join(d, "a.json"))
        seen = []
        log.on_close = seen.append
        log.add("warning", "5 failed logins on PC1: account 'admin' from 10.0.0.9 - x")
        aid = log.items[-1]["id"]
        log.set_status({aid}, "fixed")
        self.assertEqual(len(seen), 1)
        log.add("warning", "other")
        log.clear()
        self.assertEqual(len(seen), 3)

    @NEED_TK
    def test_remembered_across_restart(self):

        class Fake:
            _BF_RE = ND.App._BF_RE
            _bf_cleared = ND.App._bf_cleared
            _bf_remember = ND.App._bf_remember
            _alert_closed = ND.App._alert_closed

            def __init__(self, st):
                self.st, self.alerts_active = st, {}

            def _settings(self):
                return self.st

            def _save_settings(self):
                pass
        st = {}
        a = Fake(st)
        a._alert_closed({"text": "5 failed logins on PC1: account 'admin' from 10.0.0.9 - Last at ..."})
        b = Fake(st)                                     # a restarted app: same saved settings, empty memory
        self.assertEqual(b._bf_cleared(), {"PC1|admin|10.0.0.9": 5})
        st["bruteforce_cleared"]["OLD|x|y"] = [3, time.time() - 5 * 86400]
        self.assertNotIn("OLD|x|y", Fake(st)._bf_cleared())


@NEED_TK
class PopupsDoNotFlicker(unittest.TestCase):
    def test_coalesced_and_deduplicated(self):
        shows = []

        class Fake:
            _popup = ND.App._popup

            def __init__(self):
                self.alert_lines = []

            def after(self, ms, fn):
                self.pending = fn

            def _popup_show(self):
                self._popup_due = False
                shows.append(len(self.alert_lines))
        f = Fake()
        f._popup("warning", "12 failed logins on PC1")
        f._popup("warning", "13 failed logins on PC1")      # same alert, new count: no second pop
        f._popup("critical", "virus on PC2")
        f.pending()
        self.assertEqual(shows, [2])


if __name__ == "__main__":
    unittest.main()
