"""Usage real-name resolution (nd_names), full-day productivity timeline (nd_daytimeline), the agent's activity +
screen-capture feature, and the upgraded fixer_summary pattern engine. Rakesh, 11 Dec."""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_names as N          # noqa: E402
import nd_daytimeline as DT    # noqa: E402
import nd_endpoint as EP       # noqa: E402


class NameResolution(unittest.TestCase):
    def test_vague_vs_real(self):
        self.assertTrue(N.is_vague("CDN (various)", "a23.akamai.net"))
        self.assertTrue(N.is_vague("Google (shared address)", ""))
        self.assertTrue(N.is_vague("", "103.5.6.7"))
        self.assertFalse(N.is_vague("Acronis Cloud Backup", "acronis.com"))
        self.assertFalse(N.is_vague("YouTube", "youtube.com"))

    def test_history_resolves_cdn_to_real_site(self):
        now = time.time()
        hist = [{"url": "https://www.flipkart.com/cart", "title": "Cart - Flipkart.com - Google Chrome",
                 "visits": 5, "last": now - 20}]
        r = N.resolve_from_history(hist, now)
        self.assertIsNotNone(r)
        self.assertEqual(r["site"], "flipkart.com")
        self.assertEqual(r["source"], "history")

    def test_screen_name_from_window_title(self):
        r = N.name_from_window_title("Flipkart.com: Online Shopping - Google Chrome")
        self.assertEqual(r["site"], "flipkart.com")
        self.assertEqual(r["source"], "screen")

    def test_capture_only_when_history_cannot_resolve(self):
        now = time.time()
        self.assertTrue(N.needs_screen_capture("CDN (various)", "", [], now))      # nothing to resolve from
        hist = [{"url": "https://flipkart.com/", "last": now - 10, "visits": 3}]
        self.assertFalse(N.needs_screen_capture("CDN (various)", "", hist, now))    # history resolves it
        self.assertFalse(N.needs_screen_capture("YouTube", "youtube.com", [], now)) # already real

    def test_chrome_microsecond_time(self):
        # Chrome stores microseconds since 1601; _visit_epoch must convert to epoch seconds
        self.assertAlmostEqual(N._visit_epoch(13300000000000000), 1655526400.0, delta=1)


class DayTimeline(unittest.TestCase):
    def _day(self):
        base = int(time.time()) // 86400 * 86400 + 9 * 3600
        rows = ["epoch,state,idle_s,app,title"]
        for i in range(30):   # 30 min Tally (work)
            rows.append(f"{base+i*60},active,0,tally,Tally.ERP 9 - Sun Home")
        for i in range(15):   # 15 min Flipkart (personal)
            rows.append(f"{base+1800+i*60},active,0,chrome,Flipkart.com Online Shopping - Google Chrome")
        for i in range(30):   # 30 min idle with Excel open
            rows.append(f"{base+2700+i*60},idle,600,excel,Book1 - Excel")
        return "\n".join(rows)

    def test_totals_and_productivity(self):
        rep = DT.build(self._day())
        self.assertEqual(rep["active_min"], 45)
        self.assertEqual(rep["idle_min"], 30)
        self.assertEqual(rep["working_pct"], 60)
        self.assertEqual(rep["productivity"]["work_pct"], 67)
        self.assertEqual(rep["productivity"]["personal_pct"], 33)

    def test_browser_shows_real_site(self):
        rep = DT.build(self._day())
        apps = {a["app"]: a for a in rep["apps"]}
        self.assertIn("Flipkart", apps)
        self.assertEqual(apps["Flipkart"]["site"], "flipkart.com")

    def test_open_once_then_idle_verdict(self):
        rep = DT.build(self._day())
        excel = next(a for a in rep["apps"] if a["app"] == "Excel")
        # Excel was only ever on screen while idle -> "left open in background" (never actively used)
        self.assertEqual(excel["verdict"], "left open in background")
        self.assertEqual(excel["active_min"], 0)
        self.assertGreaterEqual(excel["idle_min"], 20)

    def test_empty_is_safe(self):
        rep = DT.build("")
        self.assertEqual(rep["samples"], 0)
        self.assertEqual(rep["apps"], [])

    def test_screenshots_show_even_with_no_activity_file(self):
        # Rakesh, 14 Dec: screenshots were not showing because build() returned early (no activity rows) and
        # dropped the shots. With no activity CSV but screenshots present, the shots must still come through.
        shots = [{"epoch": 1797228000, "app": "Chrome", "title": "Google Sheets",
                  "shot": "shot-GOVIND-20261214-101500.jpg"}]
        rep = DT.build("", screenshots=shots)
        self.assertEqual(rep["samples"], 0)
        self.assertEqual(len(rep["shots"]), 1)
        self.assertEqual(rep["shots"][0]["at"], "10:15")        # time from the file name, not the epoch
        self.assertEqual(rep["shots"][0]["label"], "Google Sheets")


class AgentActivityAndScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import nd_agent
        cls.A = nd_agent.FILES["networkdoctor-agent.ps1"]

    def test_agent_samples_activity_and_can_capture(self):
        self.assertIn("function Sample-Activity", self.A)
        self.assertIn("function Capture-Screen", self.A)
        self.assertIn("function Get-ForegroundApp", self.A)
        self.assertIn("CopyFromScreen", self.A)
        self.assertIn("activity-", self.A)             # the daily timeline log name
        self.assertIn("screennames-", self.A)          # the confused-name -> screen name log

    def test_screen_capture_is_gated_not_a_stream(self):
        # capture only on the slow cadence or on demand, and only when someone is at the PC
        self.assertIn('Want "screen-now"', self.A)
        self.assertIn("Sample-Activity", self.A)

    def test_screenshots_and_activity_go_to_it_pc_only(self):
        # Rakesh, 11 Dec: the user must not be able to see or delete the screenshots / monitoring logs - they live
        # on the IT PC only, never on the user's own machine.
        cap = self.A[self.A.index("function Capture-Screen"):self.A.index("function Write-SelfReport")]
        start = self.A.index('if ($Mode -eq "shot")')
        shot = self.A[start:self.A.index("\n}\n", start)]
        # 2.9.0: taken in the user's session (a SYSTEM service only sees a blank screen), encoded in memory there,
        # passed over a local pipe, and sent to the IT PC over the LAN port (or the share) - never saved locally
        self.assertIn("MemoryStream", shot)
        self.assertIn("NamedPipeClientStream", shot)
        for bad in ("WriteAllBytes", "Out-File", "Set-Content", "Join-Path"):
            self.assertNotIn(bad, shot)
        self.assertIn("NamedPipeServerStream", cap)
        self.assertIn("Post-Private", cap)
        self.assertIn("Join-Path $Central", cap)
        self.assertNotIn("foreach ($d in (Dirs))", cap)    # must NOT fan out to $local
        self.assertNotIn("Join-Path $local", cap)
        self.assertIn("function Append-Central", self.A)
        # the per-minute activity timeline uses the IT-PC-only writer, which keeps rows in memory, never on disk
        samp = self.A[self.A.index("function Sample-Activity"):self.A.index("function Capture-Screen")]
        self.assertIn("Append-Private", samp)
        self.assertNotIn("Append $logName", samp)
        ap = self.A[self.A.index("function Append-Private"):self.A.index("function Post-Private")]
        self.assertNotIn("$local", ap)
        self.assertNotIn("Set-Content", ap)


class FixerPatternEngine(unittest.TestCase):
    @staticmethod
    def _at_local_hour(hour):
        """An epoch time that falls on a given LOCAL hour today, whatever the machine's timezone (the code buckets
        by localtime, so the test must build its times the same way - a fixed UTC offset made this flaky on CI)."""
        lt = list(time.localtime())
        lt[3], lt[4], lt[5] = hour, 0, 0
        lt[8] = -1
        return time.mktime(tuple(lt))

    def test_night_genuine_vs_office_mass_false(self):
        now = time.time()
        office = self._at_local_hour(11)     # 11:00 local = office hours
        night = self._at_local_hour(2)       # 02:00 local = after hours
        rows = []
        for pc in range(6):
            for i in range(3):
                rows.append({"pc": f"PC{pc}", "kind": "crashes", "item": "0 blue screen",
                             "severity": "warning", "detail": "5 unexpected restart and 0 blue screen",
                             "t": office + i * 60})
        for i in range(5):
            rows.append({"pc": "RAHUL", "kind": "rogue_program", "item": "find.exe", "severity": "critical",
                         "detail": "find.exe is calling an unknown address", "t": night + i * 120})
        r = EP.fixer_summary(rows, now=now)
        by = {s["kind"]: s for s in r["signals"]}
        self.assertEqual(by["crashes"]["verdict"], "likely_false")
        self.assertEqual(by["crashes"]["when_pattern"], "office hours")
        self.assertEqual(by["rogue_program"]["verdict"], "genuine")
        self.assertEqual(by["rogue_program"]["when_pattern"], "after hours / night")
        self.assertGreaterEqual(by["rogue_program"]["confidence"], 70)

    def test_signals_carry_trend_and_confidence(self):
        now = time.time()
        rows = [{"pc": "P", "kind": "disk_smart", "item": "d", "severity": "warning",
                 "detail": "10 unreadable", "t": now}]
        s = EP.fixer_summary(rows, now=now)["signals"][0]
        self.assertIn("trend", s)
        self.assertIn("confidence", s)
        self.assertIn("when_pattern", s)


class PrivateRecordsStayOnItPc(unittest.TestCase):
    """11 Dec (Rakesh: screenshots/monitoring records must be on my PC in a place the user cannot open or delete).
    They are swept into reports/private; readers still find them there."""
    def test_sweep_moves_only_private_records(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        for n in ("shot-PC1-20261211-100000.jpg", "activity-PC1-20261211.csv", "screennames-PC1.csv",
                  "histlog-PC1-202612.csv", "usage-PC1.json", "report-PC1.txt", "health-PC1.json"):
            with open(os.path.join(d, n), "w") as fh:
                fh.write("epoch,state\n1,active\n" if n.endswith(".csv") else "x")
        moved = EP.sweep_private(d)
        self.assertEqual(moved, 4)                                   # the 4 private records
        left = set(os.listdir(d))
        self.assertIn("usage-PC1.json", left)                        # normal reports stay browsable
        self.assertIn("report-PC1.txt", left)
        self.assertNotIn("shot-PC1-20261211-100000.jpg", left)       # screenshot gone from the share-visible dir
        priv = set(os.listdir(EP.private_dir(d)))
        self.assertIn("shot-PC1-20261211-100000.jpg", priv)
        self.assertIn("activity-PC1-20261211.csv", priv)

    def test_reader_finds_records_in_private(self):
        import tempfile, os
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, EP.PRIVATE_SUBDIR))
        with open(os.path.join(d, EP.PRIVATE_SUBDIR, "activity-HR-20261211.csv"), "w") as fh:
            fh.write("epoch,state,idle_s,app,title\n1,active,0,tally,Tally\n")
        self.assertIn("20261211", EP.list_activity_days(d, "HR"))

    def test_days_come_from_screenshots_too(self):
        # Rakesh, 14 Dec: a PC that delivered screenshots but no activity file listed no days, so no shots showed.
        import tempfile, os
        d = tempfile.mkdtemp()
        os.makedirs(os.path.join(d, EP.PRIVATE_SUBDIR))
        with open(os.path.join(d, EP.PRIVATE_SUBDIR, "screennames-STORE.csv"), "w") as fh:
            fh.write("epoch,app,title,shot\n1797228000,Chrome,Sheet,shot-STORE-20261214-101500.jpg\n")
        self.assertIn("20261214", EP.list_activity_days(d, "STORE"))   # day derived from the shot file name

    def test_is_private_record(self):
        self.assertTrue(EP.is_private_record("shot-PC1-x.jpg"))
        self.assertTrue(EP.is_private_record("activity-PC1-20261211.csv"))
        self.assertFalse(EP.is_private_record("usage-PC1.json"))
        self.assertFalse(EP.is_private_record("report-PC1.txt"))


class ScreenshotPasswordVault(unittest.TestCase):
    """11 Dec (Rakesh: put a password on the screenshots). nd_vault encrypts with a password set in the app; only a
    salted verifier is stored, never the password. Pure stdlib so it works in the frozen build. (Tests use a dummy
    password - the real one is only ever typed into the running app, never written anywhere.)"""
    PW = "test-pass-123"

    def test_roundtrip_and_wrong_password(self):
        import nd_vault as V
        data = b"\xff\xd8\xff\xe0 pretend jpeg " * 40
        blob = V.encrypt(data, self.PW)
        self.assertNotEqual(blob[-len(data):], data)
        self.assertEqual(V.decrypt(blob, self.PW), data)
        with self.assertRaises(ValueError):
            V.decrypt(blob, "wrong")

    def test_tamper_detected(self):
        import nd_vault as V
        blob = bytearray(V.encrypt(b"hello world", self.PW))
        blob[-1] ^= 1
        with self.assertRaises(ValueError):
            V.decrypt(bytes(blob), self.PW)

    def test_verifier_checks_password_without_storing_it(self):
        import nd_vault as V
        ver = V.make_verifier(self.PW)
        self.assertNotIn(self.PW, repr(ver))
        self.assertTrue(V.verify(self.PW, ver))
        self.assertFalse(V.verify("nope", ver))

    def test_encrypt_file_removes_plaintext(self):
        import tempfile, os, nd_vault as V
        d = tempfile.mkdtemp()
        p = os.path.join(d, "shot-PC1-x.jpg")
        with open(p, "wb") as fh:
            fh.write(b"\xff\xd8 image bytes")
        out = V.encrypt_file(p, self.PW)
        self.assertTrue(out.endswith(".jpg.enc"))
        self.assertFalse(os.path.exists(p))
        self.assertTrue(V.is_encrypted(out))
        dest = os.path.join(d, "view.jpg")
        V.decrypt_to(out, self.PW, dest)
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), b"\xff\xd8 image bytes")


class CgnatDetection(unittest.TestCase):
    """11 Dec (Rakesh: remote access without Tailscale failed many times). cgnat_status tells the app, BEFORE it
    sets up a port-forward, whether the office is reachable from the internet - so a CGNAT office is steered to
    Tailscale instead of a forward that silently does nothing."""
    def setUp(self):
        import nd_net as NET
        self.NET = NET
        self._pub, self._second, self._vpn = NET.public_ip_info, NET.second_opinion_ip, NET.vpn_tunnel_active

    def tearDown(self):
        self.NET.public_ip_info, self.NET.second_opinion_ip, self.NET.vpn_tunnel_active = self._pub, self._second, self._vpn

    def _set(self, seen, isp="ISP", second="", vpn=False):
        self.NET.public_ip_info = lambda: {"ip": seen, "isp": isp}
        self.NET.second_opinion_ip = lambda: second
        self.NET.vpn_tunnel_active = lambda: vpn

    def test_real_public_ip_is_reachable(self):
        self._set("49.36.1.1")
        self.assertEqual(self.NET.cgnat_status("49.36.1.1")["verdict"], "reachable")

    def test_cgnat_wan_is_flagged(self):
        self._set("49.36.1.1")
        self.assertEqual(self.NET.cgnat_status("100.90.1.2")["verdict"], "cgnat")

    def test_internet_sees_cgnat_is_flagged(self):
        self._set("100.80.1.1", isp="Jio")
        self.assertEqual(self.NET.cgnat_status("100.80.1.1")["verdict"], "cgnat")

    def test_router_private_but_public_differs_is_cgnat(self):
        self._set("49.36.1.1")
        self.assertEqual(self.NET.cgnat_status("192.168.100.2")["verdict"], "cgnat")

    def test_active_vpn_is_inconclusive(self):
        self._set("49.36.1.1", vpn=True)
        self.assertEqual(self.NET.cgnat_status("49.36.1.1")["verdict"], "unknown")


class PhoneProductivityAccess(unittest.TestCase):
    """11 Dec (Rakesh: I want the day timeline + screenshots + password on the phone). The phone reaches them via
    PC actions; the data path (read the day, decrypt a shot with the phone-supplied password) is tested here."""
    PW = "test-pass-123"

    def _make(self):
        import tempfile, os, nd_vault as V
        d = tempfile.mkdtemp()
        priv = os.path.join(d, EP.PRIVATE_SUBDIR)
        os.makedirs(priv)
        with open(os.path.join(priv, "activity-HR-20261211.csv"), "w") as fh:
            fh.write("epoch,state,idle_s,app,title\n1000,active,0,tally,Tally\n")
        img = b"\xff\xd8\xff\xe0 shot " * 10
        p = os.path.join(priv, "shot-HR-20261211-100000.jpg")
        with open(p, "wb") as fh:
            fh.write(img)
        V.encrypt_file(p, self.PW)
        return d, img

    def test_day_is_listed_and_readable_from_private(self):
        d, _ = self._make()
        self.assertIn("20261211", EP.list_activity_days(d, "HR"))
        rep = EP.read_day_timeline(d, "HR", "20261211")
        self.assertGreater(rep["samples"], 0)

    def test_encrypted_shot_needs_the_password(self):
        import os, nd_vault as V
        d, img = self._make()
        enc = os.path.join(EP.private_dir(d), "shot-HR-20261211-100000.jpg.enc")
        self.assertTrue(os.path.exists(enc))
        with self.assertRaises(ValueError):
            V.decrypt(open(enc, "rb").read(), "wrong")
        self.assertEqual(V.decrypt(open(enc, "rb").read(), self.PW), img)


class ShotTimeAndLabel(unittest.TestCase):
    """Rakesh, 12 Dec: the screenshot list time didn't match the file (list 11:41, file 06:23) and shots weren't
    named by what they captured. Time now comes from the file name; the label is the site/app on screen."""
    def test_time_comes_from_filename_not_epoch(self):
        csv = "epoch,state,idle_s,app,title\n1000,active,0,chrome,Google Sheets\n"
        shots = [{"epoch": 1000, "app": "chrome", "title": "Sheet1 - Google Sheets",
                  "shot": "shot-RAKESH-IT-20261212-062321.jpg"}]
        rep = DT.build(csv, history=None, screenshots=shots)
        self.assertEqual(rep["shots"][0]["at"], "06:23")          # from the file name, not the UTC-off epoch

    def test_shot_has_a_content_label(self):
        csv = "epoch,state,idle_s,app,title\n1000,active,0,chrome,Google Sheets\n"
        shots = [{"epoch": 1000, "app": "chrome", "title": "Sheet1 - Google Sheets",
                  "shot": "shot-PC-20261212-101500.jpg"}]
        rep = DT.build(csv, history=None, screenshots=shots)
        self.assertTrue(rep["shots"][0].get("label"))            # named by what it captured, for finding later

    def test_full_tag_time_still_parsed(self):
        csv = "epoch,state,idle_s,app,title\n1000,active,0,x,y\n"
        shots = [{"epoch": 1000, "app": "x", "title": "y", "shot": "shot-PC-20261212-143000-full.jpg"}]
        rep = DT.build(csv, history=None, screenshots=shots)
        self.assertEqual(rep["shots"][0]["at"], "14:30")
