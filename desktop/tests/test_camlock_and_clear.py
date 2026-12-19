# -*- coding: utf-8 -*-
"""Rakesh, 19 Dec - three real-world complaints, each pinned by a test here:

  1. "fix all / fix & clear everything ... they should be fixed and removed from the alerts list" - an alert the
     app cannot fix by itself was counted and then LEFT 'open', so it sat on the list for ever and every later
     report counted up on it. AL.held_status() is the rule both buttons now use.
  2. "nvr and dvr ... everything is showing in cameras list and not categorized" - a recorder that serves no
     readable web page and is named/tagged like a camera was grouped with the cameras it records.
  3. "many cameras are still changing their ip randomly ... need fixed ip for nvr dvr setup" - a router
     reservation cannot hold a camera that invents a new MAC each boot or shares a cloned one.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_alerts as AL          # noqa: E402
import nd_camlock as CLK        # noqa: E402
import nd_core as core          # noqa: E402


class HeldAlertStatus(unittest.TestCase):
    def test_fix_all_keeps_it_visible_but_closed(self):
        self.assertEqual(AL.held_status(False), "needs_you")
        self.assertIn("needs_you", AL.NEEDS_ATTENTION)          # still in "Real issues only"
        self.assertNotEqual(AL.held_status(False), "open")      # but no longer an open, re-counting row

    def test_clear_everything_takes_it_off_the_list(self):
        self.assertEqual(AL.held_status(True), "acknowledged")
        self.assertNotIn(AL.held_status(True), AL.NEEDS_ATTENTION)

    def test_a_held_alert_never_re_opens_or_duplicates(self):
        """The whole point: after Fix all, the same finding arriving again must count up on the ONE row, not
        start a fresh 'open' row - that regrowth is what kept the list full (Times: 7868)."""
        log = AL.AlertLog(os.path.join(os.path.dirname(os.path.abspath(__file__)), "_held_test.json"))
        log.items = []
        text = "BRIJESH: A program is hiding on this PC - setup.exe (score 9)"
        a = log.add("critical", text, source="PC health")
        for clear_everything in (False, True):
            log.set_status([a["id"]], AL.held_status(clear_everything), by="Fix all (test)")
            later = log.add("critical", text, source="PC health", now=time.time() + 7200)
            self.assertEqual(len(log.items), 1, "a held alert must not spawn a second row")
            self.assertEqual(later["id"], a["id"])
            self.assertEqual(later["status"], AL.held_status(clear_everything), "it must not re-open")
        self.assertNotIn(log.items[0], [x for x in log.items if x["status"] == "open"])
        try:
            os.remove(log.path)
        except OSError:
            pass


class RecorderVsCamera(unittest.TestCase):
    def setUp(self):
        core.set_recorders()            # start from nothing so one test cannot leak into another

    def tearDown(self):
        core.set_recorders()

    def _cam(self, ip, **kw):
        d = {"category": core.CAT_CAM, "ip": ip, "ips": {ip}, "mac": "", "name": "", "kind": "",
             "http": {}, "upnp": {}, "notes": [], "online": True}
        d.update(kw)
        return d

    def test_a_recorder_with_a_channel_map_is_not_a_camera(self):
        db = {"nvr_map": {"192.168.0.74": {"name": "FAN-AIR", "channels": [
            {"chan": 1, "ip": "192.168.0.143", "name": ""}, {"chan": 2, "ip": "192.168.0.161", "name": ""}]}}}
        core.set_recorders_from_db(db)
        nvr = self._cam("192.168.0.74", name="XMeye Camera .74", kind="Camera")   # named/tagged like a camera
        cam = self._cam("192.168.0.143", name="Camera .143")
        self.assertEqual(core.cctv_role(nvr), "nvr")
        self.assertEqual(core.cctv_role(cam), "camera")
        self.assertEqual(core.display_group(nvr), core.GROUP_NVR)
        self.assertEqual(core.display_group(cam), core.GROUP_CAM)

    def test_the_users_tag_still_wins(self):
        self.assertEqual(core.cctv_role(self._cam("192.168.0.9", kind="DVR / NVR")), "nvr")
        self.assertEqual(core.cctv_role(self._cam("192.168.0.9", kind="Camera")), "camera")

    def test_wording_is_still_read_when_nothing_is_proven(self):
        self.assertEqual(core.cctv_role(self._cam("192.168.0.9", name="Hikvision XVR 8ch")), "nvr")
        self.assertEqual(core.cctv_role(self._cam("192.168.0.9", name="IPCAM")), "camera")

    def test_not_a_cctv_device(self):
        self.assertEqual(core.cctv_role({"category": core.CAT_PC, "ip": "192.168.0.5"}), "")


class CameraIpKeepsMoving(unittest.TestCase):
    def test_which_macs_cannot_be_reserved(self):
        self.assertEqual(CLK.mac_risk("5A:5A:02:8C:D5:F2"), "random")    # locally administered - made up at boot
        self.assertEqual(CLK.mac_risk("02:11:22:33:44:55"), "random")
        self.assertEqual(CLK.mac_risk("A0:00:00:01:7F:EB"), "cloned")    # blank OUI shared by cheap boards
        self.assertEqual(CLK.mac_risk(""), "unknown")
        self.assertEqual(CLK.mac_risk("00:12:31:84:0C:57"), "")          # a real, burned-in address

    def test_plan_puts_the_recorder_and_its_cameras_first(self):
        core.set_recorders()
        nvr_map = {"192.168.0.74": {"name": "FAN-AIR", "channels": [{"chan": 1, "ip": "192.168.0.143"}]}}
        core.set_recorders_from_db({"nvr_map": nvr_map})
        devices = [
            {"category": core.CAT_CAM, "ip": "192.168.0.199", "ips": {"192.168.0.199"}, "online": True,
             "mac": "00:48:D5:B4:D0:AB", "name": "Camera .199", "kind": "", "http": {}, "notes": []},
            {"category": core.CAT_CAM, "ip": "192.168.0.143", "ips": {"192.168.0.143"}, "online": True,
             "mac": "5A:5A:02:8C:D5:F2", "name": "Camera .143", "kind": "", "http": {}, "notes": []},
            {"category": core.CAT_CAM, "ip": "192.168.0.74", "ips": {"192.168.0.74"}, "online": True,
             "mac": "A0:00:00:01:7F:EB", "name": "XMeye .74", "kind": "", "http": {}, "notes": []},
            {"category": core.CAT_PC, "ip": "192.168.0.70", "ips": {"192.168.0.70"}, "online": True,
             "mac": "F8:75:A4:8D:B7:FA", "name": "RAKESH-IT", "kind": "PC", "http": {}, "notes": []},
            {"category": core.CAT_CAM, "ip": "192.168.0.60", "ips": {"192.168.0.60"}, "online": False,
             "mac": "00:48:D5:B4:D0:00", "name": "Camera .60", "kind": "", "http": {}, "notes": []},
        ]
        rows = CLK.plan(devices, nvr_map)
        self.assertEqual([r["ip"] for r in rows],
                         ["192.168.0.74", "192.168.0.143", "192.168.0.199"])   # recorder, its camera, the rest
        self.assertTrue(rows[1]["on_nvr"])
        self.assertEqual(rows[1]["risk"], "random")
        self.assertIn("new MAC", rows[1]["why"])
        self.assertIn("cannot be held by a router reservation", CLK.summary(rows))
        core.set_recorders()

    def test_a_shared_mac_is_flagged_even_when_it_looks_real(self):
        devices = [
            {"category": core.CAT_CAM, "ip": "192.168.0.31", "ips": {"192.168.0.31"}, "online": True,
             "mac": "00:12:31:84:0C:57", "name": "A", "kind": "", "http": {}, "notes": []},
            {"category": core.CAT_CAM, "ip": "192.168.0.33", "ips": {"192.168.0.33"}, "online": True,
             "mac": "00:12:31:84:0C:57", "name": "B", "kind": "", "http": {}, "notes": []},
        ]
        rows = CLK.plan(devices, {})
        self.assertEqual({r["risk"] for r in rows}, {"duplicate"})


if __name__ == "__main__":
    unittest.main()
