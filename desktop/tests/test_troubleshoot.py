# -*- coding: utf-8 -*-
"""Troubleshoot works end to end (Rakesh, 14 Dec: "troubleshoot is also not working").

- A PC agent's finding ("HR-PC: Drive C: is nearly full ...") is filed by explain() as the generic "pc_health" /
  "slow_pc", so the repair lookup by that kind found nothing: no fix button on the phone or the PC app. Now the
  agent's own kind is read back from the text and the one-press repair is offered for THAT PC only.
- The phone's actions answer clearly over HTTP (a gone alert says so instead of a silent "Alert updated").
- The pop-up's Troubleshoot opens the alert it showed, and never silently does nothing.
- A Troubleshoot window that fails to build says so instead of staying blank."""
import json
import os
import sys
import tempfile
import time
import types
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_alerts as AL  # noqa: E402
import nd_pchealth as PH  # noqa: E402


def _nd():
    try:
        import NetworkDoctor as ND
    except ImportError as e:        # no Tk on this machine
        raise unittest.SkipTest(str(e))
    return ND


def _pc_alert(kind, item="", detail="", pc="HR-PC"):
    """The alert text exactly as the app raises a PC agent finding (nd_pchealth.alerts_for)."""
    title, _ = PH._advice(kind, item, detail)
    return f"{pc}: {title} at 12 Dec 10:00"


class PcRepairForAlerts(unittest.TestCase):
    def setUp(self):
        self.fix = _nd().App._ISSUE_FIX

    def test_pc_health_findings_get_their_repair(self):
        want = {("disk_space", "C:", "8% free"): "fix-disk",
                ("filesystem", "C:", "errors"): "fix-disk",
                ("driver", "Realtek GbE", "code 43"): "fix-slow",
                ("windows_update", "", ""): "fix-security",
                ("slow_cpu", "chrome.exe", "95%"): "fix-cpuram",
                ("slow_ram", "", "92%"): "fix-cpuram",
                ("slow_disk", "", "100%"): "fix-disk",
                ("slow_startup", "Teams", "45 s"): "fix-slow",
                ("bad_parent", "winword.exe > cmd.exe", ""): "fix-security"}
        for (kind, item, detail), job in want.items():
            text = _pc_alert(kind, item, detail)
            r = AL.explain(text, "warning")
            rep = AL.pc_repair(text, r["kind"], self.fix)
            self.assertIsNotNone(rep, f"{kind}: {text} (explain kind {r['kind']}) got no repair")
            self.assertEqual(rep["job"], job, text)
            self.assertEqual(rep["pc"], "HR-PC")
            self.assertTrue(rep["label"])

    def test_no_software_fix_means_no_button(self):
        for kind in ("ram_errors", "reboot"):
            text = _pc_alert(kind, "", "3 memory error(s)" if kind == "ram_errors" else "3 days")
            self.assertIsNone(AL.pc_repair(text, AL.explain(text)["kind"], self.fix), text)

    def test_never_runs_on_all_or_an_unknown_name(self):
        text = "PC is slow - not enough free memory"                    # no PC named
        self.assertIsNone(AL.pc_repair(text, "slow_pc", self.fix))
        self.assertIsNone(AL.pc_repair("ALL: PC is slow - the disk is overloaded", "slow_pc", self.fix))
        self.assertIsNone(AL.pc_repair("192.168.0.9: PC is slow - the disk is overloaded", "slow_pc", self.fix))
        self.assertIsNone(AL.pc_repair("Possible breach: x.exe (score 2) is calling out", "rogue_program",
                                       self.fix))
        # "Beacon: ..." is not a PC: with the reporting PCs known, it gets no button
        self.assertIsNone(AL.pc_repair("Beacon: keeps connecting to the same outside address", "beacon",
                                       self.fix, known_pcs=["HR-PC", "ACCOUNTS"]))
        rep = AL.pc_repair(_pc_alert("disk_space", "C:", "8% free", pc="hr-pc"), "pc_health", self.fix,
                           known_pcs=["HR-PC", "ACCOUNTS"])
        self.assertEqual(rep["pc"], "HR-PC")                           # the agent's own spelling

    def test_app_helper_uses_reporting_pcs(self):
        ND = _nd()
        fake = types.SimpleNamespace(lip="192.168.0.2", gw="192.168.0.1", net="192.168.0.0/24",
                                     _ISSUE_FIX=ND.App._ISSUE_FIX, _livepcs_rows={"HR-PC": {"pc": "HR-PC"}})
        x = {"text": _pc_alert("disk_space", "C:", "8% free"), "sev": "warning"}
        self.assertEqual(ND.App._alert_pc_repair(fake, x)["job"], "fix-disk")
        x2 = {"text": _pc_alert("disk_space", "C:", "8% free", pc="OLD-PC"), "sev": "warning"}
        self.assertIsNone(ND.App._alert_pc_repair(fake, x2))
        self.assertIsNone(ND.App._alert_pc_repair(fake, {"text": None}))   # odd alert: no button, no crash


class PhoneTroubleshootOverHttp(unittest.TestCase):
    """The phone's Troubleshoot buttons, through the real /api/action endpoint into the app's _remote_cmd."""

    def setUp(self):
        ND = _nd()
        import nd_share as SH
        d = tempfile.mkdtemp()
        self.log = AL.AlertLog(os.path.join(d, "alerts.json"))
        self.alert = self.log.add("warning", _pc_alert("disk_space", "C:", "8% free"), "PC health")
        self.queued = []

        class Fake:
            _remote_cmd = ND.App._remote_cmd
            _remote = ND.App._remote
            _router_job = ND.App._router_job
            _alert_pc_repair = ND.App._alert_pc_repair
            _ISSUE_FIX = ND.App._ISSUE_FIX
            _ALERT_GONE = ND.App._ALERT_GONE
            PRO_ACTIONS = ND.App.PRO_ACTIONS
            lip, gw, net = "192.168.0.2", "192.168.0.1", "192.168.0.0/24"
            _livepcs_rows = {"HR-PC": {"pc": "HR-PC"}}

            def router_client(self, ask=True):
                return None

            def _refresh_alerts(self):
                pass

        fake = Fake()
        fake.alert_log = self.log
        fake.queue_agent_want = lambda pc, what, on=True: self.queued.append((pc, what, on))
        self.fake = fake
        self.srv = SH.ShareServer("ND", "9.9", lambda: {"x": 1}, fake._remote_cmd, {}, lambda: None)
        self.srv.port = 0
        try:
            self.srv.start()
        except Exception as e:  # pragma: no cover - port in use
            self.skipTest(str(e))
        if not self.srv.httpd:
            self.skipTest("server did not start")
        self.base = f"http://127.0.0.1:{self.srv.httpd.server_address[1]}"
        req = urllib.request.Request(self.base + "/api/pair", method="POST",
                                     data=json.dumps({"code": self.srv.code, "phone": "t"}).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=5) as r:
            self.tok = json.loads(r.read())["token"]

    def tearDown(self):
        self.srv.stop()

    def act(self, action, args):
        req = urllib.request.Request(self.base + "/api/action", method="POST",
                                     data=json.dumps({"action": action, "args": args}).encode(),
                                     headers={"Content-Type": "application/json", "X-ND-Token": self.tok})
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read() or b"{}")

    def test_fix_on_the_pc_queues_for_that_pc_only(self):
        rep = self.fake._alert_pc_repair(self.alert)          # what the snapshot gives the phone
        code, r = self.act(rep["job"], {"pc": rep["pc"]})
        self.assertEqual(code, 200)
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.queued, [("HR-PC", "fix-disk", True)])

    def test_mark_fixed_and_acknowledge_work_and_a_gone_alert_says_so(self):
        code, r = self.act("alert_status", {"id": self.alert["id"], "status": "fixed"})
        self.assertTrue(r["ok"], r)
        self.assertEqual(self.log.get(self.alert["id"])["status"], "fixed")
        code, r = self.act("ack_alert", {"id": self.alert["id"]})
        self.assertTrue(r["ok"], r)
        for action, args in (("alert_status", {"id": "nope", "status": "fixed"}), ("ack_alert", {"id": "nope"}),
                             ("alert_fix", {"id": "nope", "n": 0})):
            code, r = self.act(action, args)
            self.assertEqual(code, 200)
            self.assertFalse(r["ok"], action)
            self.assertIn("no longer on the PC", r["message"])

    def test_router_fix_without_a_fix_or_login_explains(self):
        code, r = self.act("alert_fix", {"id": self.alert["id"], "n": 0})
        self.assertFalse(r["ok"])
        self.assertIn("no automatic router fix", r["message"])
        x = self.log.add("warning", "DHCP pool almost full", "Full scan")
        if [f for f in AL.explain(x["text"])["auto"] if f["where"] in ("router", "router_read")]:
            code, r = self.act("alert_fix", {"id": x["id"], "n": 0})
            self.assertFalse(r["ok"])
            self.assertIn("router login", r["message"].lower())


class DesktopTroubleshoot(unittest.TestCase):
    def setUp(self):
        _nd()
        import nd_tabs
        self.T = nd_tabs
        self.msgs = []
        self._orig = (nd_tabs.messagebox.showinfo, nd_tabs.messagebox.showerror)
        nd_tabs.messagebox.showinfo = lambda *a, **k: self.msgs.append(("info",) + a)
        nd_tabs.messagebox.showerror = lambda *a, **k: self.msgs.append(("error",) + a)
        d = tempfile.mkdtemp()
        self.log = AL.AlertLog(os.path.join(d, "alerts.json"))
        self.queued = []
        test = self
        # The window is a real Toplevel, so on a machine with real Tk (the Windows CI) its parent must be a real
        # widget; a plain object only works with the headless tkinter stub.
        import tkinter as tk
        real = "tkstub" not in (getattr(tk, "__file__", "") or "")
        self.root = None
        if real:
            self.root = tk.Tk()
            self.root.withdraw()
        base = tk.Frame if real else object

        class App(base):
            lip, gw, net, devices = "192.168.0.2", "192.168.0.1", "192.168.0.0/24", []
            alert_log = self.log

            def _alert_pc_repair(self, x, kind=None):
                return AL.pc_repair(x.get("text", ""), kind, {"disk_space": ("fix-disk", "Free & check disk")})

            def _troubleshoot_pc_repair(self, rep):
                test.queued.append(rep)
                return True

            def __getattr__(self, n):
                if n.startswith("__"):
                    raise AttributeError(n)
                return lambda *a, **k: None
        self.app = App(self.root) if real else App()

    def tearDown(self):
        self.T.messagebox.showinfo, self.T.messagebox.showerror = self._orig
        if self.root is not None:
            try:
                self.root.destroy()
            except Exception:  # noqa: BLE001
                pass

    def test_window_offers_and_runs_the_pc_repair(self):
        x = self.log.add("warning", _pc_alert("disk_space", "C:", "8% free"), "PC health")
        w = self.T.open_troubleshoot(self.app, x)
        self.assertIsNotNone(w)
        self.assertEqual(w.pc_rep["job"], "fix-disk")
        w.run_pc_repair()
        self.assertEqual(self.queued, [{"pc": "HR-PC", "job": "fix-disk", "label": "Free & check disk"}])

    def test_a_window_that_cannot_build_says_so(self):
        bad = {"id": "1", "text": "x", "t": "not a time"}               # time.localtime() fails on this
        self.assertIsNone(self.T.open_troubleshoot(self.app, bad))
        self.assertTrue(self.msgs and self.msgs[-1][0] == "error", self.msgs)
        self.assertIn("could not open", self.msgs[-1][2])

    def test_alert_missing_fields_still_opens(self):
        self.assertIsNotNone(self.T.open_troubleshoot(self.app, {"id": "1", "text": "DHCP pool almost full"}))

    def test_popup_troubleshoot_opens_the_alert_it_showed(self):
        tab = self.T.AlertsTab.__new__(self.T.AlertsTab)
        tab.app = self.app
        opened = []
        tab.troubleshoot = lambda x=None: opened.append(x)
        a = self.log.add("warning", "HR-PC: Drive C: is nearly full - 8% free", "PC health")
        self.log.add("warning", "DHCP pool almost full", "Full scan")       # newer, unrelated
        tab.open_latest(a["text"])
        self.assertIs(opened[-1], a)
        # the pop-up's alert was already fixed (and no other is open): it still opens it (shows the fix result)
        self.log.set_status({x["id"] for x in self.log.items}, "fixed")
        tab.open_latest(a["text"])
        self.assertIs(opened[-1], a)
        # a pop-up-only line that never reached the log is explained on the spot, not ignored
        tab.open_latest("Router CPU high 95%", "critical")
        self.assertEqual(opened[-1]["text"], "Router CPU high 95%")
        # nothing at all: a clear message instead of a dead button
        n = len(opened)
        tab.open_latest(None)
        self.assertEqual(len(opened), n)
        self.assertEqual(self.msgs[-1][0], "info")


if __name__ == "__main__":
    unittest.main()
