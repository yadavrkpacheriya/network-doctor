# -*- coding: utf-8 -*-
"""Rakesh, 19 Dec: "it is random IP change so I am not sure which will change the IP and how many days - today
only one NVR .13 changed the ip to 0.11 automatically" and "read backup file and get all cameras and pc tagged
names again".

  * nd_ipwatch - every scan compares each camera/recorder with the address it held before, so a move is reported
    by the app instead of being noticed by eye days later.
  * the tag mirror - what makes names survive a reinstall. It was reading db["devices"] (the scan's per-MAC
    history) instead of db["tags"] (where nd_tools.set_tag actually puts what the user typed), so a reinstall
    still lost every name, department and type.
  * nd_tagrestore - pull those names back out of a backup zip/folder, whatever shape it happens to carry.
"""
import json
import os
import sys
import tempfile
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_camlock as CLK      # noqa: E402
import nd_core as core        # noqa: E402
import nd_ipwatch as IPW      # noqa: E402
import nd_tagrestore as TR    # noqa: E402
import nd_tools as T          # noqa: E402


def cam(ip, name, mac="", sid="", online=True, serial=""):
    return {"category": core.CAT_CAM, "ip": ip, "ips": {ip}, "name": name, "mac": mac, "online": online,
            "stable_id": sid or ("mac:" + mac.lower() if mac else ""), "serial": serial,
            "kind": "", "http": {}, "upnp": {}, "notes": []}


class IpWatchdog(unittest.TestCase):
    def test_it_catches_the_nvr_that_moved_by_itself(self):
        """The real event: .13 answered on .11 the next morning."""
        before = [cam("192.168.0.13", "XMeye .13", "00:12:43:43:1B:13")]
        expect, events = IPW.check({}, before)
        self.assertEqual(events, [], "the first scan only learns; it must not cry wolf")
        after = [cam("192.168.0.11", "XMeye .13", "00:12:43:43:1B:13")]
        expect2, events = IPW.check(expect, after)
        self.assertEqual(len(events), 1)
        e = events[0]
        self.assertEqual((e["kind"], e["old_ip"], e["new_ip"]), ("moved", "192.168.0.13", "192.168.0.11"))
        self.assertIn("192.168.0.11", IPW.alert_lines(events)[0])
        self.assertIn("192.168.0.11", expect2)
        self.assertNotIn("192.168.0.13", expect2)

    def test_it_names_the_recorder_channel_the_move_blinded(self):
        nvr_map = {"192.168.0.74": {"name": "FAN-AIR", "channels": [{"chan": 7, "ip": "192.168.0.126"}]}}
        expect, _ = IPW.check({}, [cam("192.168.0.126", "Camera .126", "5A:5A:02:8C:D5:F2")], nvr_map)
        _, events = IPW.check(expect, [cam("192.168.0.127", "Camera .126", "5A:5A:02:8C:D5:F2")], nvr_map)
        self.assertEqual(events[0]["nvr"], "192.168.0.74")
        self.assertEqual(events[0]["chan"], 7)
        rows = IPW.issues(events)
        self.assertEqual(rows[0]["sev"], "warning")
        self.assertIn("channel 7", rows[0]["items"][0])

    def test_a_camera_that_is_simply_off_is_not_reported(self):
        """'Stopped answering' already covers that - reporting it twice is how a list fills with noise."""
        expect, _ = IPW.check({}, [cam("192.168.0.31", "Camera .31", "00:12:31:84:0C:57")])
        _, events = IPW.check(expect, [])
        self.assertEqual(events, [])

    def test_someone_else_took_the_address(self):
        expect, _ = IPW.check({}, [cam("192.168.0.31", "Camera .31", "00:12:31:84:0C:57")])
        other = cam("192.168.0.31", "Camera .99", "00:48:D5:B4:D0:AB")
        _, events = IPW.check(expect, [other])
        self.assertEqual(events[0]["kind"], "taken")
        self.assertIn("Camera .99", events[0]["detail"])

    def test_a_moved_camera_is_offered_back_to_its_old_address(self):
        nvr_map = {"192.168.0.74": {"name": "FAN-AIR", "channels": [{"chan": 7, "ip": "192.168.0.126"}]}}
        moved = {"192.168.0.127": "192.168.0.126"}
        rows = CLK.plan([cam("192.168.0.127", "Camera .126", "5A:5A:02:8C:D5:F2")], nvr_map, restore=moved)
        self.assertEqual(rows[0]["ip"], "192.168.0.127")
        self.assertEqual(rows[0]["target"], "192.168.0.126", "it must be written back to what the NVR expects")
        self.assertTrue(rows[0]["on_nvr"])
        self.assertIn("put back", rows[0]["why"])

    def test_locking_is_remembered(self):
        expect, _ = IPW.check({}, [cam("192.168.0.31", "Camera .31", "00:12:31:84:0C:57")])
        self.assertFalse(expect["192.168.0.31"]["locked"])
        expect = IPW.mark_locked(expect, "192.168.0.31")
        self.assertTrue(expect["192.168.0.31"]["locked"])
        # and it survives the next scan
        expect2, _ = IPW.check(expect, [cam("192.168.0.31", "Camera .31", "00:12:31:84:0C:57")])
        self.assertTrue(expect2["192.168.0.31"]["locked"])


class TagMirror(unittest.TestCase):
    def test_what_the_user_typed_is_what_gets_mirrored(self):
        """The bug: set_tag writes db["tags"], the mirror read db["devices"] - so nothing came back."""
        with tempfile.TemporaryDirectory() as tmp:
            db = {"labels": {}, "tags": {}, "devices": {}}
            T.set_tag(db, "00:12:43:43:1B:13", name="NVR Gate", kind="DVR / NVR", dept="Security")
            T.set_tag(db, "5A:5A:02:8C:D5:F2", name="Camera Canteen", kind="Camera")
            core.set_tag_mirror_dir(tmp)
            try:
                core._write_tag_mirror(db)
                with open(os.path.join(tmp, "device-tags.json"), encoding="utf-8") as f:
                    slim = json.load(f)
                self.assertEqual(slim["tags"]["00:12:43:43:1B:13"]["name"], "NVR Gate")
                self.assertEqual(slim["tags"]["00:12:43:43:1B:13"]["kind"], "DVR / NVR")
                self.assertEqual(slim["tags"]["00:12:43:43:1B:13"]["dept"], "Security")
                # a wiped PC reads it back into the store the device list actually uses
                fresh = {"labels": {}, "tags": {}, "devices": {}}
                core.merge_tags(fresh, slim)
                self.assertEqual(T.tags_of(fresh)["5A:5A:02:8C:D5:F2"]["name"], "Camera Canteen")
                self.assertEqual(fresh["labels"]["5A:5A:02:8C:D5:F2"], "Camera Canteen")
            finally:
                core.set_tag_mirror_dir("")

    def test_a_name_set_here_is_never_overwritten_by_an_older_backup(self):
        db = {"labels": {}, "tags": {"AA:BB:CC:DD:EE:FF": {"name": "New name"}}}
        core.merge_tags(db, {"labels": {}, "tags": {"AA:BB:CC:DD:EE:FF": {"name": "Old name", "dept": "QC"}}})
        self.assertEqual(db["tags"]["AA:BB:CC:DD:EE:FF"]["name"], "New name")
        self.assertEqual(db["tags"]["AA:BB:CC:DD:EE:FF"]["dept"], "QC", "a gap is still filled")


class RestoreFromBackup(unittest.TestCase):
    def _zip(self, tmp, files):
        p = os.path.join(tmp, "backup.zip")
        with zipfile.ZipFile(p, "w") as z:
            for name, body in files.items():
                z.writestr(name, body)
        return p

    def test_it_reads_the_tag_mirror_out_of_a_backup_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            mirror = json.dumps({"labels": {"00:12:43:43:1B:13": "NVR Gate"},
                                 "tags": {"00:12:43:43:1B:13": {"name": "NVR Gate", "kind": "DVR / NVR"}}})
            p = self._zip(tmp, {"LeakLog/device-tags.json": mirror, "LeakLog/shot-PC1.jpg": "not a tag file"})
            found, notes = TR.read_backup(p)
            self.assertEqual(found["tags"]["00:12:43:43:1B:13"]["kind"], "DVR / NVR")
            self.assertEqual(found["labels"]["00:12:43:43:1B:13"], "NVR Gate")
            self.assertTrue(any("device-tags.json" in n for n in notes))

    def test_it_reads_a_whole_database_and_an_exported_sheet(self):
        with tempfile.TemporaryDirectory() as tmp:
            db = json.dumps({"tags": {"5A:5A:02:8C:D5:F2": {"name": "Camera Canteen", "dept": "Canteen"}},
                             "labels": {"5A:5A:02:8C:D5:F2": "Camera Canteen"}})
            sheet = ("MAC,Name,Department,Location,Type\r\n"
                     "F8:75:A4:8D:B7:FA,RAKESH-IT,IT,Office,PC\r\n"
                     ",no mac here,,,\r\n")
            p = self._zip(tmp, {"devices_db.json": db, "network-doctor-tags.csv": sheet})
            found, _ = TR.read_backup(p)
            self.assertEqual(found["tags"]["5A:5A:02:8C:D5:F2"]["dept"], "Canteen")
            self.assertEqual(found["tags"]["F8:75:A4:8D:B7:FA"]["kind"], "PC")
            self.assertEqual(len(found["tags"]), 2, "a row without a MAC is skipped, not guessed")

    def test_it_falls_back_to_the_saved_last_scan(self):
        with tempfile.TemporaryDirectory() as tmp:
            scan = json.dumps({"devices": [
                {"mac": "00:48:D5:B4:D0:AB", "name": "Camera .199", "dept": "Plant"},
                {"mac": "00:48:D5:B4:D0:AC", "name": "XMeye Camera .12", "auto_name": True},  # app-invented
            ]})
            p = self._zip(tmp, {"last_scan.json": scan})
            found, _ = TR.read_backup(p)
            self.assertIn("00:48:D5:B4:D0:AB", found["tags"])
            self.assertNotIn("00:48:D5:B4:D0:AC", found["tags"], "an auto-made name is not a name the user typed")

    def test_a_backup_with_nothing_useful_says_so(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = self._zip(tmp, {"LeakLog/usage-PC1.json": "{}", "LeakLog/health-PC1.csv": "a,b\n1,2\n"})
            found, notes = TR.read_backup(p)
            self.assertEqual(found["tags"], {})
            self.assertEqual(notes, [])
            self.assertIn("No device names", TR.summary(found))

    def test_a_folder_works_as_well_as_a_zip(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "device-tags.json"), "w", encoding="utf-8") as f:
                json.dump({"labels": {"AA:BB:CC:DD:EE:01": "Camera Gate"}, "tags": {}}, f)
            found, notes = TR.read_backup(tmp)
            self.assertEqual(found["tags"]["AA:BB:CC:DD:EE:01"]["name"], "Camera Gate")
            self.assertTrue(notes)


if __name__ == "__main__":
    unittest.main()


class WhyThePhoneCannotConnect(unittest.TestCase):
    """nd_remotecheck - name the ONE step that is blocking outside access, in order."""

    def test_an_empty_user_list_is_named_first(self):
        import nd_remotecheck as RC
        rows, verdict = RC.check(pro=True, users=0, remote_on=True, remote_addr="https://x.trycloudflare.com",
                                 tunnel_running=True, fetch=lambda u: '{"app":"Network Doctor"}')
        self.assertIn("sign in", verdict)
        bad = [r for r in rows if r["state"] == "fail"]
        self.assertEqual(len(bad), 1)
        self.assertIn("Add user", bad[0]["fix"])

    def test_pro_off_is_named_before_anything_else(self):
        import nd_remotecheck as RC
        _rows, verdict = RC.check(pro=False, users=0, remote_on=False)
        self.assertIn("pro is on", verdict.lower())

    def test_a_quick_tunnel_is_flagged_even_when_it_works(self):
        import nd_remotecheck as RC
        rows, verdict = RC.check(pro=True, users=1, remote_on=True, tunnel_running=True,
                                 remote_addr="https://abc-def.trycloudflare.com",
                                 fetch=lambda u: '{"app":"Network Doctor","remote_on":true}')
        self.assertFalse([r for r in rows if r["state"] == "fail"])
        self.assertTrue([r for r in rows if r["state"] == "warn"])
        self.assertIn("changes on every restart", verdict)

    def test_a_dead_address_is_reported_not_raised(self):
        import nd_remotecheck as RC

        def boom(url):
            raise OSError("timed out")
        rows, verdict = RC.check(pro=True, users=1, remote_on=True, tunnel_running=True,
                                 remote_addr="https://nd.example.com", fetch=boom)
        last = rows[-1]
        self.assertEqual(last["state"], "fail")
        self.assertIn("timed out", last["detail"])
        self.assertIn("cannot work yet", verdict)

    def test_all_green(self):
        import nd_remotecheck as RC
        rows, verdict = RC.check(pro=True, users=2, remote_on=True, tunnel_running=True,
                                 remote_addr="https://nd.pacheriya.com",
                                 fetch=lambda u: '{"app":"Network Doctor"}')
        self.assertEqual([r["state"] for r in rows], ["ok"] * len(rows))
        self.assertIn("in place", verdict)


class WhyBrowserHistoryIsBlank(unittest.TestCase):
    """Rakesh, 19 Dec: "browser history etc are still not getting". An agent older than the WAL fix ALWAYS reads
    0 visits for recent browsing, so the page must name the old agent instead of saying nobody browsed."""

    def _msg(self, me):
        try:
            import NetworkDoctor as ND
        except Exception:  # noqa: BLE001 - no tkinter on the test machine: this class skips
            self.skipTest("tkinter not available")
        return ND._hist_blank_msg(me)

    def test_an_old_agent_is_named_not_the_user(self):
        m = self._msg({"agent": "2.9.44", "hist_diag": {"profiles": 6, "copied": 6, "rows": 0, "copyfail": 0}})
        self.assertIn("2.9.44", m)
        self.assertIn("2.9.46+", m)
        self.assertNotIn("private/incognito", m)

    def test_a_current_agent_gets_the_ordinary_explanation(self):
        m = self._msg({"agent": "2.9.47", "hist_diag": {"profiles": 6, "copied": 6, "rows": 0, "copyfail": 0}})
        self.assertIn("no visits in the last 7 days", m)
        self.assertNotIn("write-ahead", m)

    def test_a_locked_file_still_wins_over_the_version_note(self):
        m = self._msg({"agent": "2.9.44", "hist_diag": {"profiles": 2, "copied": 0, "rows": 0, "copyfail": 2}})
        self.assertIn("locked", m)

    def test_no_browser_at_all(self):
        m = self._msg({"agent": "2.9.47", "hist_diag": {"profiles": 0, "copied": 0, "rows": 0, "copyfail": 0}})
        self.assertIn("No Chrome/Edge/Brave profile", m)

    def test_an_unreadable_version_never_breaks_the_page(self):
        for bad in ({"agent": "", "hist_diag": {"profiles": 1, "copied": 1, "rows": 0}},
                    {"agent": "beta", "hist_diag": {"profiles": 1, "copied": 1, "rows": 0}},
                    {"hist_diag": {"profiles": 1, "copied": 1, "rows": 0}}):
            self.assertTrue(self._msg(bad))


class WatchdogStaysQuietWhenItCannotBeSure(unittest.TestCase):
    """A watchdog that cries wolf is worse than none - these are the cases it must NOT report."""

    def test_a_made_up_mac_is_not_enough_to_accuse_anyone(self):
        """A camera known only by a randomised MAC cannot be followed between boots, so 'someone took its
        address' proves nothing."""
        first = [cam("192.168.0.31", "XMeye Camera .31", "5A:5A:02:8C:D5:F2", sid="")]
        first[0]["stable_id"] = ""
        first[0]["auto_name"] = True          # the app invented the name FROM the address
        expect, _ = IPW.check({}, first)
        self.assertTrue(IPW._untrusted(expect["192.168.0.31"]))
        other = cam("192.168.0.31", "Camera .99", "00:48:D5:B4:D0:AB")
        _, events = IPW.check(expect, [other])
        self.assertEqual(events, [])

    def test_an_app_invented_name_is_not_an_identity(self):
        """auto_name() builds the name from the address, so it changes with the move we want to follow."""
        d = cam("192.168.0.12", "XMeye Camera .12", "5A:5A:02:8C:D5:F2")
        d["stable_id"] = ""
        d["auto_name"] = True
        self.assertTrue(IPW.identity(d).startswith("m:"))
        d["auto_name"] = False
        self.assertTrue(IPW.identity(d).startswith("n:"))

    def test_a_real_burned_in_mac_is_trusted(self):
        first = [cam("192.168.0.31", "Camera .31", "00:12:31:84:0C:57")]
        first[0]["stable_id"] = ""
        first[0]["auto_name"] = True
        expect, _ = IPW.check({}, first)
        self.assertFalse(IPW._untrusted(expect["192.168.0.31"]))

    def test_a_camera_gone_for_weeks_is_forgotten_not_reported(self):
        import time as _t
        old = _t.time() - 30 * 86400
        expect = {"192.168.0.31": {"id": "s:n:cam31", "name": "Camera .31", "seen": old}}
        new_expect, events = IPW.check(expect, [cam("192.168.0.31", "Something else", "00:48:D5:B4:D0:AB")])
        self.assertEqual(events, [], "a month-old expectation is stale, not evidence")
        self.assertIn("192.168.0.31", new_expect)


class SomethingElseIsHandingOutAddresses(unittest.TestCase):
    """Rakesh, 19 Dec: his phone on the office Wi-Fi showed 172.16.0.2 / 255.255.0.0 while the office is
    192.168.0.0/24 - proof of a second DHCP server. A scan of the office range can never see that; the address
    a LAN client arrives from can."""

    def test_a_client_from_another_private_network_is_spotted(self):
        import nd_share as SH
        self.assertTrue(SH.foreign_lan("172.16.0.2", "192.168.0.0/24"))
        self.assertTrue(SH.foreign_lan("10.0.0.5", "192.168.0.0/24"))

    def test_the_office_itself_is_not_flagged(self):
        import nd_share as SH
        for ip in ("192.168.0.70", "192.168.0.199", "127.0.0.1", "169.254.1.1"):
            self.assertFalse(SH.foreign_lan(ip, "192.168.0.0/24"), ip)

    def test_a_public_client_is_not_this_problem(self):
        import nd_share as SH
        self.assertFalse(SH.foreign_lan("103.185.100.36", "192.168.0.0/24"))

    def test_junk_never_raises(self):
        import nd_share as SH
        for bad in ("", "not-an-ip", None):
            self.assertFalse(SH.foreign_lan(bad, "192.168.0.0/24"))
        self.assertFalse(SH.foreign_lan("172.16.0.2", "not-a-network"))


class SignInMessageSaysWhy(unittest.TestCase):
    """After a clean install the phone kept saying "your sign-in has ended", which sounds like an expiry. It
    was not: the reinstall wiped the accounts, so the phone's token belonged to a user that no longer exists."""

    def setUp(self):
        import nd_auth
        self._real_dir = nd_auth._dir             # put it back in tearDown: another test file builds
        self._nd_auth = nd_auth                   # Accounts() too and must not inherit our temp folder

    def tearDown(self):
        self._nd_auth._dir = self._real_dir

    def _auth(self, tmp):
        self._nd_auth._dir = lambda _t=tmp: _t    # keep the test out of the real data folder
        return self._nd_auth.Accounts()

    def test_after_a_reinstall_it_says_to_sign_in_again(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self._auth(tmp)
            a.add_user("rakesh", "a-long-password", role="admin")
            ok, why = a.may("a-token-from-the-old-install", "scan")
            self.assertFalse(ok)
            self.assertIn("reinstalled or reset", why)

    def test_with_no_users_it_says_to_add_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            ok, why = self._auth(tmp).may("whatever", "scan")
            self.assertFalse(ok)
            self.assertIn("Add user", why)

    def test_a_signed_in_user_is_still_allowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self._auth(tmp)
            a.add_user("rakesh", "a-long-password", role="admin")
            got = a.login("rakesh", "a-long-password")
            ok, _s = a.may(got["token"], "scan")
            self.assertTrue(ok)

    def test_an_ordinary_expiry_still_reads_as_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = self._auth(tmp)
            a.add_user("rakesh", "a-long-password", role="admin")
            got = a.login("rakesh", "a-long-password")
            for s in a.sessions.values():
                s["exp"] = 1.0                    # long past
            ok, why = a.may(got["token"], "scan")
            self.assertFalse(ok)
            self.assertIn("has ended", why)
