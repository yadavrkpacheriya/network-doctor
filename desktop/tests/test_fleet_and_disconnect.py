"""Fleet threat response + disconnected-important-devices list (Rakesh, 12 Dec):
- a confirmed threat on 2+ PCs -> deep-clean every affected PC + blacklist network-wide;
- important devices (cameras/NVR/router/switch/printer/biometric) and dropped agent PCs shown in one list."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_core as C  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
APP = open(os.path.join(HERE, "..", "NetworkDoctor.py"), encoding="utf-8").read()


class DisconnectedImportant(unittest.TestCase):
    def d(self, name, mac, cat, online, **kw):
        r = {"name": name, "ip": kw.get("ip", "192.168.0.9"), "mac": mac, "online": online,
             "prev_cat": cat, "last_seen": kw.get("last_seen", "2026-12-12 09:00")}
        return r

    def test_important_offline_devices_are_listed(self):
        devs = [
            self.d("Gate Cam", "00:11:22:00:00:64", C.CAT_CAM, False, last_seen="2026-12-12 09:00"),
            self.d("Switch-1", "00:11:22:00:00:02", C.CAT_NET, False, last_seen="2026-12-12 10:00"),
        ]
        out = C.disconnected_important(devs)
        self.assertEqual(len(out), 2)
        self.assertEqual(out[0]["name"], "Switch-1")        # most recently seen first

    def test_phones_and_random_macs_are_ignored(self):
        devs = [self.d("Someone phone", "7A:11:22:33:44:55", C.CAT_PHONE, False),
                self.d("Random IoT", "6E:aa:bb:cc:dd:ee", C.CAT_IOT, False)]
        self.assertEqual(C.disconnected_important(devs), [])

    def test_online_important_device_is_not_listed(self):
        devs = [self.d("NVR", "00:11:22:00:01:41", C.CAT_CAM, True)]
        self.assertEqual(C.disconnected_important(devs), [])

    def test_offline_camera_with_randomized_mac_is_listed(self):
        # Rakesh, 12 Dec: a camera (camerae1a1) went offline but had a randomized MAC and was CAT_OFF with its real
        # kind only in a "was: ..." note - the old filter wrongly hid it. Real cameras here often use random MACs.
        devs = [{"name": "camerae1a1", "ip": "192.168.0.28", "mac": "5A:5A:02:8C:D5:F2", "online": False,
                 "category": C.CAT_OFF, "prev_cat": "", "notes": ["was: CCTV cameras / DVR / NVR"],
                 "status": "OFFLINE 2+ days"}]
        out = C.disconnected_important(devs)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["name"], "camerae1a1")
        self.assertIn("CCTV", out[0]["kind"])          # the real kind is pulled from the "was:" note

    def test_offline_phone_with_random_mac_still_ignored(self):
        devs = [{"name": "Phone", "ip": "192.168.0.90", "mac": "7A:11:22:33:44:55", "online": False,
                 "category": C.CAT_OFF, "prev_cat": C.CAT_PHONE, "notes": ["was: Phones / tablets"]}]
        self.assertEqual(C.disconnected_important(devs), [])


class FleetThreatResponse(unittest.TestCase):
    def test_app_cleans_all_affected_and_blacklists(self):
        fn = APP[APP.index("def _fleet_threat_sweep"):APP.index("def _brainpack_publish")]
        self.assertIn("len(pcs) < 2", fn)                       # only a SPREAD threat (2+ PCs) triggers it
        self.assertIn('queue_agent_want(pc, "fix-security"', fn)  # deep-clean every affected PC
        self.assertIn("write_shared_brain", fn)                 # blacklist network-wide
        self.assertIn("Fleet defense", fn)                      # one clear alert

    def test_fleet_sweep_is_scheduled(self):
        self.assertIn("self._fleet_threat_sweep", APP)
        self.assertIn('getattr(self, "_fleet_t"', APP)


class DisconnectedListIsShown(unittest.TestCase):
    def test_computers_tab_surfaces_disconnected(self):
        self.assertIn("def _update_disconnected", APP)
        self.assertIn("disconnected_important", APP)
        self.assertIn("not reporting", APP)                     # agent PCs that dropped off
        # a renamed PC is retired, not shown as "disconnected"
        fn = APP[APP.index("def _update_disconnected"):APP.index("def _livepcs_pick")]
        self.assertIn("not r.get(\"renamed_away\")", fn)


if __name__ == "__main__":
    unittest.main()


class MobileSnapshotCarriesNewFeatures(unittest.TestCase):
    """The phone snapshot must carry the new fields so the mobile app can show them (Rakesh, 12 Dec: update the
    mobile app with all new features)."""
    def test_snapshot_has_disconnected_and_download_choices(self):
        s = APP[APP.index("def _snapshot_build"):]
        self.assertIn('snap["disconnected"]', s)              # disconnected devices + PCs for the phone
        self.assertIn("disconnected_important", s)
        self.assertIn('"eth": r.get("eth"', s)                # inventory columns on the phone too
        self.assertIn('"nalerts": r.get("nalerts"', s)
        self.assertIn('if r.get("renamed_away"):', s)         # renamed PCs skipped on the phone
        self.assertIn('"pc_choices"', APP)                    # risky-download keep/remove choices

    def test_download_decision_jobs_accepted(self):
        self.assertIn('"approve-downloads", "remove-downloads"', APP)


class DisconnectedReason(unittest.TestCase):
    """Rakesh, 12 Dec: for a disconnected device, say WHY - did its IP change, or is it genuinely down?"""
    def test_reason_uses_arp_to_tell_ip_change_from_down(self):
        fn = APP[APP.index("def _disconnected_reason"):APP.index("def _update_disconnected")]
        self.assertIn("os_arp_table", fn)                       # looks the MAC up in the ARP table
        self.assertIn("changed IP", fn)                         # same MAC at a new IP -> moved
        self.assertIn("not found on the network", fn)           # MAC absent -> genuinely down
        self.assertIn('d["new_ip"]', fn)

    def test_reason_is_shown_and_sent_to_phone(self):
        self.assertIn("self._disconnected_reason(", APP)        # used by the PC banner
        self.assertIn('"reason": d.get("reason"', APP)          # and sent in the phone snapshot


class RecentlyAppeared(unittest.TestCase):
    """Rakesh, 12 Dec: "43 cameras again, where is the new one" - show which important device newly appeared."""
    def test_new_important_device_is_listed(self):
        devs = [
            {"name": "New Cam", "ip": "192.168.0.160", "mac": "00:11:22:00:00:AA", "online": True,
             "category": C.CAT_CAM, "recent": "new since 12-Dec 15:20"},
            {"name": "Old Cam", "ip": "192.168.0.161", "mac": "00:11:22:00:00:BB", "online": True,
             "category": C.CAT_CAM, "recent": ""},
        ]
        out = C.recently_appeared_important(devs)
        self.assertEqual(len(out), 1)
        self.assertEqual(out[0]["name"], "New Cam")
        self.assertIn("new since", out[0]["since"])

    def test_new_phone_is_not_listed(self):
        devs = [{"name": "New Phone", "ip": "192.168.0.90", "mac": "7A:11:22:33:44:55", "online": True,
                 "category": C.CAT_PHONE, "recent": "new since 12-Dec 15:21"}]
        self.assertEqual(C.recently_appeared_important(devs), [])

    def test_offline_new_device_is_not_listed_here(self):
        devs = [{"name": "New Cam", "ip": "192.168.0.160", "mac": "00:11:22:00:00:AA", "online": False,
                 "category": C.CAT_CAM, "recent": "new since 12-Dec 15:20"}]
        self.assertEqual(C.recently_appeared_important(devs), [])

    def test_appeared_shown_and_sent_to_phone(self):
        self.assertIn("recently_appeared_important", APP)
        self.assertIn('"appeared": appeared', APP)
        self.assertIn("new device(s) appeared", APP)


class StalePcReason(unittest.TestCase):
    """Rakesh, 12 Dec: PCs on but stale - the app must say WHY (agent stopped vs PC off), via an off-thread ping."""
    def test_stale_classify_present_and_off_thread(self):
        self.assertIn("def _classify_stale_pcs", APP)
        self.assertIn("def _queue_stale_classify", APP)
        self.assertIn("core.ping(", APP)
        fn = APP[APP.index("def _classify_stale_pcs"):APP.index("def _livepcs_pick")]
        self.assertIn("agent isn't reporting", fn)       # reachable -> agent stopped/blocked
        self.assertIn("off, asleep", fn)                 # not reachable -> off/asleep
        q = APP[APP.index("def _queue_stale_classify"):APP.index("def _classify_stale_pcs")]
        self.assertIn("threading.Thread", q)             # never pings on the UI thread
