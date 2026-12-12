"""Automatic login check after a scan: findings -> alerts, results -> inventory."""
import unittest

import nd_alerts as AL
import nd_core as core
import nd_sweep as S
import nd_tools as T

CAM, NVR, PC = "AA:00:00:00:00:64", "AA:00:00:00:01:41", "AA:00:00:00:00:30"


def dev(ip, mac, cat=core.CAT_CAM, online=True, name="", ports=(80, 554)):
    return {"ip": ip, "mac": mac, "online": online, "category": cat if online else core.CAT_OFF, "name": name,
            "ports": list(ports), "notes": [] if online else [f"was: {cat}"], "vendor": "", "names": {}}


def result(mac, ip, status, tried_saved=True, name="Gate cam", detail=""):
    return {"mac": mac, "ip": ip, "name": name, "category": core.CAT_CAM, "method": "onvif", "status": status,
            "data": {}, "detail": detail, "missing": [], "tried": [(S.SAVED, status)] if tried_saved else [(1, status)]}


class Targets(unittest.TestCase):
    def test_only_devices_with_a_remembered_login_are_asked(self):
        devs = [dev("192.168.0.64", CAM), dev("192.168.0.65", "AA:00:00:00:00:65")]
        t = S.auto_targets(devs, {CAM: ("admin", "x")})
        self.assertEqual([x["dev"]["mac"] for x in t], [CAM])
        self.assertEqual(S.auto_targets(devs, {}), [])


class Findings(unittest.TestCase):
    def test_refused_remembered_login_is_a_password_change(self):
        f = S.auto_findings([result(CAM, "192.168.0.64", S.AUTH)], [dev("192.168.0.64", CAM)], {CAM})
        self.assertEqual(len(f), 1)
        self.assertEqual(f[0][0], "critical")
        self.assertEqual(AL.explain(f[0][1], f[0][0])["kind"], "password_changed")
        self.assertIn("192.168.0.64", f[0][1])

    def test_online_but_login_service_silent(self):
        f = S.auto_findings([result(CAM, "192.168.0.64", S.UNREACH, detail="timed out")],
                            [dev("192.168.0.64", CAM)], {CAM})
        self.assertEqual(AL.explain(f[0][1], f[0][0])["kind"], "device_down")

    def test_busy_camera_one_timeout_does_not_alert(self):
        # a single web-login timeout on a busy camera must NOT raise device_down (Rakesh, 19 Nov: it flapped
        # fixed->open->fixed). With a streaks dict it only warns after LOGIN_FAIL_STREAK misses in a row.
        streaks, res = {}, [result(CAM, "192.168.0.64", S.UNREACH, detail="timed out")]
        devs = [dev("192.168.0.64", CAM)]
        self.assertEqual(S.auto_findings(res, devs, {CAM}, streaks=streaks), [])   # 1st miss - silent
        self.assertEqual(S.auto_findings(res, devs, {CAM}, streaks=streaks), [])   # 2nd miss - still silent
        f = S.auto_findings(res, devs, {CAM}, streaks=streaks)                     # 3rd in a row - now it alerts
        self.assertEqual(AL.explain(f[0][1], f[0][0])["kind"], "device_down")

    def test_streak_resets_when_camera_answers(self):
        streaks = {}
        devs = [dev("192.168.0.64", CAM)]
        S.auto_findings([result(CAM, "192.168.0.64", S.UNREACH)], devs, {CAM}, streaks=streaks)   # 1 miss
        S.auto_findings([result(CAM, "192.168.0.64", S.OK)], devs, {CAM}, streaks=streaks)        # answered -> reset
        self.assertEqual(S.auto_findings([result(CAM, "192.168.0.64", S.UNREACH)], devs, {CAM}, streaks=streaks), [])

    def test_camera_gone_from_the_network(self):
        devs = [dev("192.168.0.64", CAM, online=False, name="Gate cam"), dev("192.168.0.30", PC, core.CAT_PC, False)]
        f = S.auto_findings([], devs, {CAM, PC})
        self.assertEqual(len(f), 1)                      # the switched-off PC is not a camera alarm
        self.assertIn("Gate cam (192.168.0.64)", f[0][1])
        r = AL.explain(f[0][1], f[0][0])
        self.assertEqual((r["kind"], r["prio"]), ("device_down", 1))

    def test_all_fine_or_a_typed_login_refused_raises_nothing(self):
        devs = [dev("192.168.0.64", CAM)]
        self.assertEqual(S.auto_findings([result(CAM, "192.168.0.64", S.OK)], devs, {CAM}), [])
        self.assertEqual(S.auto_findings([result(CAM, "192.168.0.64", S.AUTH, tried_saved=False)], devs, set()), [])

    def test_new_kinds_are_never_auto_fixed(self):
        self.assertFalse({"password_changed", "device_down"} & AL.AUTO_SAFE)


class Inventory(unittest.TestCase):
    def test_sweep_details_and_login_state_reach_the_inventory(self):
        db = {"devices": {}, "pc_reports": {}, "tags": {}, "labels": {},
              "sweep": {CAM: {"data": {"model": "H42", "serial": "1D7F", "firmware": "V5.0", "name": "Gate cam"}}},
              "sweep_status": {CAM: {"status": S.OK, "time": "2026-11-13 23:50"},
                               NVR: {"status": S.AUTH, "time": "2026-11-13 23:50"}}}
        devs = [dev("192.168.0.64", CAM), dev("192.168.0.141", NVR)]
        rows = {r["mac"]: r for r in T.inventory_rows(devs, db)}
        cam = rows[CAM]
        self.assertEqual((cam["model"], cam["serial"], cam["firmware"], cam["device_name"]),
                         ("H42", "1D7F", "V5.0", "Gate cam"))
        self.assertTrue(cam["login_check"].startswith("OK"))
        self.assertIn("LOGIN REFUSED", rows[NVR]["login_check"])
        self.assertIn("login check: login refused", rows[NVR]["flag_text"])
        self.assertIn("Login check", [c[1] for c in T.INV_COLS])


class AutoCloseDoesNotLoop(unittest.TestCase):
    """Rakesh, 12 Dec: the fixer closed the 'program is hiding' alerts but they came straight back (Times: 385),
    because they were closed as 'fixed' and the next PC report reopened them within the hour. A recurring PC-health
    finding must be ACKNOWLEDGED (never reopens), not 'fixed'."""

    def test_recurring_findings_are_acknowledged_not_fixed(self):
        import os
        src = open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                                "NetworkDoctor.py"), encoding="utf-8").read()
        body = src[src.index("def _auto_close_false"):src.index("def _auto_sweep_and_fix")]
        self.assertIn("_RECUR_KINDS", body)
        self.assertIn("rogue_program", body)
        # a recurring finding or any PC-health alert -> acknowledged (never reopened), not plain fixed
        self.assertIn('x.get("source") == "PC health"', body)
        self.assertIn('"acknowledged" if (env_beacon or recurring) else "fixed"', body)

    def test_acknowledged_alert_never_reopens_on_rereport(self):
        # the mechanism the fix relies on: an acknowledged 'hiding' alert stays acknowledged when re-reported
        log = AL.AlertLog(__import__("tempfile").mkdtemp() + "/a.json")
        t = "HITESH-STORE: A program is hiding on this PC - wps.exe (C:\\Users\\leno\\...)"
        log.add("warning", t, "PC health", now=1000)
        log.set_status({log.items[0]["id"]}, "acknowledged", "auto-closed")
        log.add("warning", t, "PC health", now=5000)      # next PC report, same finding
        self.assertEqual(log.items[0]["status"], "acknowledged")           # NOT reopened
        self.assertEqual(len([x for x in log.recent() if x["status"] == "open"]), 0)


if __name__ == "__main__":
    unittest.main()
