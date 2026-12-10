# -*- coding: utf-8 -*-
"""Passkey / security-key prompt watch (nd_passkey + the agent's key-*.csv). Rakesh, 30 Nov: a "Sign in with
a passkey" box kept appearing - "we are not sure is it breach or genuine ... make things more better for all
systems so that this type of things can find and solve by Network Doctor automatically"."""
import os
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_alerts as AL  # noqa: E402
import nd_endpoint as EP  # noqa: E402
import nd_passkey as PK  # noqa: E402

EV = ("<Event xmlns='x'><System><EventID>{id}</EventID>"
      "<TimeCreated SystemTime='{t}'/><Computer>RAKESH-IT</Computer></System>"
      "<EventData>{data}</EventData></Event>")


def _d(**kw):
    return "".join(f"<Data Name='{k}'>{v}</Data>" for k, v in kw.items())


def one_request(stamp, site="google.com", image=r"C:\Program Files\Claude\claude.exe", app="Claude",
                code="0x80090035", tid="A"):
    """The events Windows really writes for one request, in the order it writes them - including the credential
    enumeration that runs in between with a transaction id of its own, and the program properties that carry
    no transaction id at all."""
    return "".join([
        EV.format(id=1003, t=f"{stamp}.074Z", data=_d(TransactionId=tid)),
        EV.format(id=1103, t=f"{stamp}.078Z", data=_d(TransactionId=tid, RpId=site, CredentialCount=0)),
        EV.format(id=2100, t=f"{stamp}.080Z", data=_d(Command="GetAllPlatformCredentials", TransactionId="B")),
        EV.format(id=2100, t=f"{stamp}.081Z", data=_d(Command="WebAuthN", TransactionId=tid)),
        EV.format(id=2106, t=f"{stamp}.400Z", data=_d(Name="ImageName", Value=image)),
        EV.format(id=2106, t=f"{stamp}.401Z", data=_d(Name="Application", Value=app)),
        EV.format(id=2102, t=f"{stamp}.660Z", data=_d(Command="GetAllPlatformCredentials", TransactionId="B")),
        EV.format(id=2302, t=f"{stamp}.900Z", data=_d(TransactionId=tid, Error="0x8010001d")),
        EV.format(id=2253, t=f"{stamp}.901Z", data=_d(TransactionId=tid, Win32Error=code)),
    ])


class Parse(unittest.TestCase):
    def test_a_request_keeps_its_site_program_and_result(self):
        rows = PK.parse_log(one_request("2026-11-30T08:20:48"))
        self.assertEqual(len(rows), 1)                     # the credential enumeration is not a request
        r = rows[0]
        self.assertEqual(r["site"], "google.com")
        self.assertEqual(r["app"], "Claude")
        self.assertTrue(r["program"].endswith("claude.exe"))
        self.assertEqual(r["result"], "cancelled")
        self.assertIn("no security key", r["detail"])

    def test_newest_first_and_a_completed_one_is_marked(self):
        import time as _t
        xml = (one_request("2026-11-30T04:19:47", tid="A")
               + one_request("2026-11-30T08:20:48", tid="C", code="0x0"))
        rows = PK.parse_log(xml)
        # Windows event SystemTime is UTC; parse_log shows it in LOCAL time. Compute the expected local strings
        # from the same UTC inputs so this test passes in any timezone (it used to hardcode IST output and failed
        # everywhere else).
        def local_hhmmss(utc_iso):
            secs = _t.mktime(_t.strptime(utc_iso, "%Y-%m-%dT%H:%M:%S")) - _t.timezone
            return _t.strftime("%H:%M:%S", _t.localtime(secs))
        self.assertEqual([r["when"][-8:] for r in rows],
                         [local_hhmmss("2026-11-30T08:20:48"), local_hhmmss("2026-11-30T04:19:47")])
        self.assertEqual(rows[0]["result"], "ok")

    def test_rubbish_in_is_no_crash(self):
        for junk in ("", "<Event>", "not xml at all", "<Event><System></System></Event>"):
            self.assertEqual(PK.parse_log(junk), [])


class Judge(unittest.TestCase):
    def rows(self, n, image, app="X", code="0x80090035", site="google.com", start=None):
        start = start or time.time() - 3600
        out = []
        for i in range(n):
            out.append({"t": start + i * 60, "when": "", "site": site, "program": image, "app": app,
                        "result": "ok" if code == "0x0" else "cancelled", "detail": ""})
        return out

    def test_a_browser_is_normal(self):
        g = PK.judge(self.rows(5, r"C:\Program Files\Google\Chrome\Application\chrome.exe", "Chrome"))[0]
        self.assertEqual(g["level"], "note")
        self.assertEqual(PK.alerts_for([g]), [])

    def test_a_background_program_asking_again_and_again_is_a_warning(self):
        g = PK.judge(self.rows(9, r"C:\Program Files\WindowsApps\Claude\claude.exe", "Claude"))[0]
        self.assertEqual(g["level"], "warning")
        self.assertIn("keeps asking", g["title"])
        self.assertIn("google.com", g["title"])
        a = PK.alerts_for([g], "RAKESH-IT")[0]
        self.assertEqual(a["sev"], "warning")
        self.assertIn("on RAKESH-IT", a["text"])
        self.assertEqual(a["kind"], "passkey_prompt")

    def test_remote_control_software_is_critical(self):
        for exe, name in ((r"C:\x\UltraViewer_Desktop.exe", "UltraViewer"), (r"C:\y\AnyDesk.exe", "AnyDesk"),
                          (r"C:\z\TeamViewer.exe", "TeamViewer")):
            g = PK.judge(self.rows(1, exe, name))[0]
            self.assertEqual(g["level"], "critical", exe)
            self.assertIn("Remote-control", g["title"])
            self.assertEqual(PK.alerts_for([g])[0]["sev"], "critical")

    def test_a_passkey_actually_used_by_a_non_browser_is_critical(self):
        g = PK.judge(self.rows(1, r"C:\x\something.exe", "Something", code="0x0"))[0]
        self.assertEqual(g["level"], "critical")
        self.assertIn("was really used", g["title"])
        self.assertTrue(g["used"])

    def test_marking_a_program_as_expected_silences_it(self):
        rows = self.rows(9, r"C:\Program Files\WindowsApps\Claude\claude.exe", "Claude")
        self.assertEqual(PK.judge(rows)[0]["level"], "warning")
        g = PK.judge(rows, allowed=["claude.exe"])[0]
        self.assertEqual(g["level"], "note")
        self.assertTrue(g["allowed"])
        self.assertEqual(PK.alerts_for([g]), [])
        self.assertEqual(PK.judge(rows, allowed=[r"C:\Program Files\WindowsApps\Claude\claude.exe"])[0]["level"],
                         "note")

    def test_old_requests_do_not_alert_but_are_still_listed(self):
        rows = self.rows(4, r"C:\x\odd.exe", "Odd", start=time.time() - 9 * 86400)
        g = PK.judge(rows)[0]
        self.assertEqual(g["level"], "warning")
        self.assertFalse(g["recent"])
        self.assertEqual(PK.alerts_for([g]), [])          # a week-old prompt is history, not an alarm

    def test_summary_lines(self):
        self.assertIn("No program", PK.summary([]))
        ok = PK.judge(self.rows(2, r"C:\c\chrome.exe", "Chrome"))
        self.assertIn("nothing unusual", PK.summary(ok))
        bad = PK.judge(self.rows(3, r"C:\x\UltraViewer_Desktop.exe", "UltraViewer"))
        self.assertIn("need a look", PK.summary(bad))


class FromTheAgents(unittest.TestCase):
    def test_a_pcs_report_is_read_and_judged_the_same_way(self):
        d = tempfile.mkdtemp()
        now = time.strftime("%Y-%m-%d %H:%M:%S")
        with open(os.path.join(d, "key-ACCOUNTS-PC-202611.csv"), "w", encoding="utf-8") as f:
            f.write("time,pc,site,program,app,code\n")
            f.write(f'{now},ACCOUNTS-PC,"google.com","C:\\x\\AnyDesk.exe","AnyDesk","0x80090035"\n')
            f.write(f'{now},ACCOUNTS-PC,"bank.example","C:\\c\\chrome.exe","Chrome","0x0"\n')
            f.write("2020-01-01 00:00:00,ACCOUNTS-PC,old,x,x,0x0\n")       # older than the window: skipped
        by_pc = EP.read_passkey(d, since_days=2)
        self.assertEqual(list(by_pc), ["ACCOUNTS-PC"])
        self.assertEqual(len(by_pc["ACCOUNTS-PC"]), 2)
        levels = {g["app"]: g["level"] for g in PK.judge(by_pc["ACCOUNTS-PC"])}
        self.assertEqual(levels["AnyDesk"], "critical")
        self.assertEqual(levels["Chrome"], "note")                          # a browser, even when it succeeded
        self.assertEqual(EP.read_passkey(tempfile.mkdtemp()), {})

    def test_the_receiver_accepts_the_new_file_name(self):
        import nd_agentdrop as AD
        self.assertTrue(AD.valid_name("key-ACCOUNTS-PC-202611.csv"))
        self.assertFalse(AD.valid_name("key-ACCOUNTS-PC.json"))

    def test_the_agent_script_collects_and_sends_it(self):
        import nd_agent
        ps1 = nd_agent.FILES["networkdoctor-agent.ps1"]
        self.assertIn("function Send-Passkey", ps1)
        self.assertIn("Microsoft-Windows-WebAuthN/Operational", ps1)
        self.assertIn("key-$pc-$month.csv", ps1)
        self.assertIn("(conn|leak|auth|key|health)", ps1)                          # delivered over the app's port too
        self.assertIn("Send-Passkey 6", ps1)                                # and kept up to date every ~5 min


class AlertText(unittest.TestCase):
    def test_every_alert_this_raises_has_a_real_recipe(self):
        rows = [{"t": time.time(), "when": "", "site": "google.com", "program": p, "app": n,
                 "result": "ok" if used else "cancelled", "detail": ""}
                for p, n, used in ((r"C:\x\UltraViewer_Desktop.exe", "UltraViewer", False),
                                   (r"C:\y\thing.exe", "Thing", True))]
        for g in PK.judge(rows):
            for a in PK.alerts_for([g], "RAKESH-IT"):
                r = AL.explain(a["text"], a["sev"])
                self.assertEqual(r["kind"], "passkey_prompt", a["text"])
                self.assertEqual(r["prio"], 1)
                self.assertTrue(r["steps"] and r["app"] == ("Open Passkey prompts", "t_passkey"))
        g = PK.judge([{"t": time.time(), "when": "", "site": "google.com", "program": r"C:\a\claude.exe",
                       "app": "Claude", "result": "cancelled", "detail": ""}] * 3)[0]
        r = AL.explain(PK.alerts_for([g])[0]["text"], "warning")
        self.assertEqual((r["kind"], r["prio"]), ("passkey_prompt", 2))


if __name__ == "__main__":
    unittest.main()
