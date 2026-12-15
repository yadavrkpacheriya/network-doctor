"""Alerts: priority, fixes, troubleshooting steps, history and export."""
import os
import sys
import tempfile
import unittest
import unittest as _ut

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_alerts as AL  # noqa: E402

REAL = {
    "dhcp,warning Detected conflict by ARP response for 192.168.0.70 from F8:75:A4:8D:B7:FA": ("dhcp_conflict", 2),
    "192.168.0.48: Torrent / peer-to-peer download (255.255.255.255 port 51413)": ("torrent", 2),
    "192.168.0.203: XMeye DVR is reachable from the internet - attackers constantly try its logins "
    "(45.79.125.182 port 34567)": ("exposed", 1),
    "New device(s) on the network: -  192.168.0.65  0A:B3:23:6F:12:70  Private / randomized MAC": ("new_device", 3),
    "IP conflict on 192.168.0.41 - 192.168.0.41 claimed by: 3C:52:82:01:02:04": ("ip_conflict", 1),
    "Broadcast storm on ether3 (12000/second)": ("loop", 1),
}


class Recipes(unittest.TestCase):
    def test_real_alerts(self):
        for text, (kind, prio) in REAL.items():
            r = AL.explain(text, "warning", "192.168.0.70", "192.168.0.1")
            self.assertEqual((r["kind"], r["prio"]), (kind, prio), text)
            self.assertTrue(r["steps"] and r["fix"] and r["why"])

    def test_dhcp_conflict_reserves_ip(self):
        r = AL.explain(next(iter(REAL)), "warning", "192.168.0.70")
        cmd = r["auto"][0]["cmd"]
        self.assertIn("address=192.168.0.70", cmd)
        self.assertIn("F8:75:A4:8D:B7:FA", cmd)
        self.assertIn("Network Doctor PC itself", r["why"])

    def test_exposed_closes_nat(self):
        r = AL.explain(list(REAL)[2])
        self.assertIn("to-addresses=192.168.0.203", r["auto"][0]["cmd"])

    def test_unknown_goes_to_root_cause(self):
        r = AL.explain("Something new", "critical")
        self.assertEqual(r["prio"], 1)
        self.assertEqual(r["app"][1], "rca")

    def test_loop_auto_fix_is_permanent_and_lan_only(self):
        # Rakesh, 14 Dec: fix loops permanently and without internet. The router auto-fix turns on loop-protect AND
        # RSTP, and it is a 'router' action (applied over the LAN, no internet).
        r = AL.explain("Network loop detected on ether2", "critical", "192.168.0.70", "192.168.0.1")
        self.assertEqual(r["kind"], "loop")
        auto = r["auto"][0]
        self.assertEqual(auto["where"], "router")
        self.assertIn("loop-protect=on", auto["cmd"])
        self.assertIn("protocol-mode=rstp", auto["cmd"])     # permanent spanning-tree protection
        self.assertIn("loop", AL.AUTO_SAFE)                   # so it auto-applies on sight


class Log(unittest.TestCase):
    def test_fixed_alert_has_a_grace_period(self):
        # Rakesh, 14-15 Dec: fixed issues kept re-appearing because the agent re-reports the same condition right
        # after a fix (before the fix takes effect). A fixed alert must stay fixed during a short grace window.
        import time
        d = tempfile.mkdtemp()
        log = AL.AlertLog(os.path.join(d, "alerts.json"))
        now = time.time()
        txt = "192.168.0.156: Torrent / peer-to-peer download (1.2.3.4 port 51413)"
        e = log.add("warning", txt, now=now)
        log.set_status({e["id"]}, "fixed", "auto")           # stamps fixed_t = real now
        # the test's set_status stamps real time, so drive the grace window off that
        log.items[0]["fixed_t"] = now
        e2 = log.add("warning", txt, now=now + 120)           # echo 2 min later
        self.assertEqual(e2["status"], "fixed")              # stays fixed during grace
        self.assertEqual(len(log.items), 1)
        e3 = log.add("warning", txt, now=now + 2500)          # ~42 min later - fix did not hold
        self.assertEqual(e3["status"], "open")               # re-opens (same row, recent)

    def test_dedupe_resolve_save_export(self):
        d = tempfile.mkdtemp()
        p = os.path.join(d, "alerts.json")
        log = AL.AlertLog(p)
        t = list(REAL)[1]
        log.add("warning", t, "Live monitor", now=1000)
        log.add("warning", t, "Live monitor", now=1300)   # within an hour: counted
        log.add("warning", t, "Live monitor", now=6000)   # later but still open: same line (4.97), not a 2nd row
        self.assertEqual(len(log.items), 1)
        self.assertEqual(log.items[0]["count"], 3)
        log.set_status({log.items[0]["id"]}, "fixed", "test")
        log.add("warning", t, "Live monitor", now=20000)  # fixed long ago and back again: a new line
        self.assertEqual(len(log.items), 2)
        log.add("critical", "IP conflict on 192.168.0.41 - x", "Quick check", now=6100)
        self.assertEqual(log.resolve("IP conflict on 192.168.0.41"), 1)
        log.save()
        self.assertEqual(len(AL.AlertLog(p).items), 3)
        csvp, htmlp = os.path.join(d, "a.csv"), os.path.join(d, "a.html")
        AL.export_csv(csvp, log.recent(), {"192.168.0.48": "ACCOUNTS-PC"})
        AL.export_html(htmlp, log.recent())
        with open(csvp, encoding="utf-8-sig") as f:
            body = f.read()
        self.assertIn("P2 - fix today", body)
        self.assertIn("ACCOUNTS-PC", body)
        with open(htmlp, encoding="utf-8") as f:
            self.assertIn("<ol>", f.read())

    def test_acknowledged_alert_is_not_reopened(self):
        # 11 Dec (Rakesh: the disk-wear alert kept coming back after chkdsk/DISM, which cannot cure physical wear).
        # An ACKNOWLEDGED alert (a worn disk being replaced) must stay acknowledged when the agent re-detects it -
        # never reopened - and must drop out of the open list so it stops nagging.
        log = AL.AlertLog(os.path.join(tempfile.mkdtemp(), "alerts.json"))
        t = "STORE: SSD life used 85%"
        log.add("critical", t, "PC health", now=1000)
        aid = log.items[0]["id"]
        log.set_status({aid}, "acknowledged", "you")
        log.add("critical", t, "PC health", now=5000)      # agent re-detects the same wear
        self.assertEqual(log.get(aid)["status"], "acknowledged")   # NOT reopened
        self.assertEqual(log.get(aid)["count"], 2)                 # still counted
        self.assertEqual(len([x for x in log.recent() if x["status"] == "open"]), 0)

    def test_forget_pc_clears_only_that_pcs_alerts(self):
        # Rakesh, 12 Dec: reset + renamed RAHUL, but its old BoltDownloader alerts kept showing 359x. Forgetting a
        # PC must wipe its OLD alert history, and must not catch a different PC whose name is a prefix.
        log = AL.AlertLog(os.path.join(tempfile.mkdtemp(), "alerts.json"))
        log.add("critical", "RAHUL-ACCOUNTS: A program is hiding on this PC - BoltDownloader.exe", "PC health", now=1000)
        log.add("critical", "RAHUL-ACCOUNTS: calling out to an unknown address", "PC health", now=1100)
        log.add("warning", "RAHUL: something else entirely", "PC health", now=1200)   # a DIFFERENT PC
        log.add("warning", "STORE: SSD life used 85%", "PC health", now=1300)
        n = log.forget_pc("RAHUL-ACCOUNTS")
        self.assertEqual(n, 2)                                   # both RAHUL-ACCOUNTS alerts gone
        texts = [x["text"] for x in log.items]
        self.assertTrue(any("RAHUL: something else" in t for t in texts))   # the other RAHUL survives
        self.assertTrue(any("STORE:" in t for t in texts))                  # unrelated PC untouched
        self.assertFalse(any("RAHUL-ACCOUNTS" in t for t in texts))
        # it persists: reloading from disk shows them really gone
        self.assertEqual(len(AL.AlertLog(log.path).items), 2)

    def test_same_problem_shifting_detail_is_one_row(self):
        # Rakesh, 12 Dec: the HR SSD error showed 5 times (10 / 35 / 278 unreadable sectors). The same problem on
        # the same PC must be ONE row that counts up, even when the detail differs between reports.
        log = AL.AlertLog(tempfile.mkdtemp() + "/a.json")
        log.add("critical", "HR: The disk reports trouble - Speed Star: 10 unreadable sector(s)", "PC health", now=1000)
        log.add("critical", "HR: The disk reports trouble - Speed Star: 35 unreadable sector(s); SMART: Caution", "PC health", now=1100)
        log.add("critical", "HR: The disk reports trouble - Speed Star: 278 unreadable sector(s)", "PC health", now=1200)
        self.assertEqual(len(log.items), 1)
        self.assertEqual(log.items[0]["count"], 3)
        self.assertIn("278", log.items[0]["text"])          # row shows the latest wording

    def test_different_programs_stay_separate_rows(self):
        # the executable name is the identity: two different programs "hiding" must NOT merge into one row.
        log = AL.AlertLog(tempfile.mkdtemp() + "/a.json")
        log.add("critical", "RAHUL-ACCOUNTS: A program is hiding on this PC - BoltDownloader.exe (C:\\ProgramData\\x)", "PC health", now=1000)
        log.add("critical", "RAHUL-ACCOUNTS: A program is hiding on this PC - find.exe (C:\\ProgramData\\y)", "PC health", now=1100)
        self.assertEqual(len(log.items), 2)

    def test_same_problem_different_pc_stays_separate(self):
        # the same problem on a DIFFERENT PC is a different row (the PC is part of the key).
        log = AL.AlertLog(tempfile.mkdtemp() + "/a.json")
        log.add("critical", "HR: The disk reports trouble - Speed Star: 10 unreadable sector(s)", "PC health", now=1000)
        log.add("critical", "STORE: The disk reports trouble - WD Blue: 4 unreadable sector(s)", "PC health", now=1100)
        self.assertEqual(len(log.items), 2)

    def test_collapse_open_merges_preexisting_duplicates(self):
        # a backlog of separate rows for the same problem (raised before this fix) merges on load/refresh.
        d = tempfile.mkdtemp()
        p = os.path.join(d, "a.json")
        import json
        rows = [{"id": str(i), "t": 1000 + i, "last": 1000 + i, "sev": "critical", "status": "open", "count": 1,
                 "text": "HR: The disk reports trouble - Speed Star: %d unreadable sector(s)" % n,
                 "prio": 1, "kind": "disk_smart", "fix": "", "ip": ""} for i, n in enumerate([10, 35, 27, 11, 278])]
        json.dump(rows, open(p, "w"))
        log = AL.AlertLog(p)        # __init__ runs collapse_open()
        self.assertEqual(len([x for x in log.items if x["status"] == "open"]), 1)
        self.assertEqual(log.items[0]["count"], 5)

    def test_forget_pc_no_name_is_safe(self):
        log = AL.AlertLog(os.path.join(tempfile.mkdtemp(), "alerts.json"))
        log.add("warning", "STORE: SSD life used 85%", "PC health", now=1000)
        self.assertEqual(log.forget_pc(""), 0)
        self.assertEqual(len(log.items), 1)

    def test_ids_unique_within_same_millisecond(self):
        # two different alerts created at the same instant must still get distinct ids, or the
        # alerts table (which uses the id as the row id) crashes with "Item ... already exists".
        log = AL.AlertLog(os.path.join(tempfile.mkdtemp(), "alerts.json"))
        a = log.add("warning", "Loop detected on ether2", "Live monitor", now=1700.5)
        b = log.add("critical", "IP conflict on 192.168.0.41 - x", "Live monitor", now=1700.5)
        self.assertNotEqual(a["id"], b["id"])
        self.assertEqual(len({x["id"] for x in log.items}), len(log.items))


if __name__ == "__main__":
    unittest.main()


class LanPreservingBlock(unittest.TestCase):
    """Blocking a device's internet must keep the local network (dst-address=!LAN), so a printer still
    prints on the LAN while being cut off from the internet, and an exposed camera is dropped only from
    the internet side."""

    NET = "192.168.0.0/24"

    def _auto(self, text, ip="192.168.0.97"):
        r = AL.explain(text, "warning", "192.168.0.5", "192.168.0.1", self.NET)
        return r["auto"]

    def test_torrent_block_keeps_lan(self):
        a = self._auto("192.168.0.97: Torrent / peer-to-peer download (255.255.255.255 port 51413)")
        blk = [x for x in a if "internet" in x["label"].lower() and x["where"] == "router"]
        self.assertTrue(blk, "no per-device internet block offered")
        cmd = blk[0]["cmd"]
        self.assertIn("dst-address=!192.168.0.0/24", cmd)   # keeps the LAN
        self.assertIn("src-address=192.168.0.97", cmd)
        self.assertIn("action=drop", cmd)

    def test_exposed_camera_blocks_inbound_only_keeps_lan(self):
        a = self._auto("192.168.0.203: XMeye DVR is reachable from the internet (45.79.125.182 port 34567)",
                       ip="192.168.0.203")
        close = [x for x in a if "internet access" in x["label"].lower()][0]["cmd"]
        self.assertIn("/ip upnp set enabled=no", close)
        self.assertIn("dst-address=192.168.0.203", close)    # drop traffic reaching the camera...
        self.assertIn("src-address=!192.168.0.0/24", close)  # ...only from outside the LAN

    def test_fallback_without_net_still_blocks(self):
        r = AL.explain("192.168.0.97: Torrent / peer-to-peer download (255.255.255.255 port 51413)",
                       "warning", "", "")  # no lip, no net
        blk = [x for x in r["auto"] if "internet" in x["label"].lower() and x["where"] == "router"]
        self.assertIn("action=drop", blk[0]["cmd"])


class MtuFix(_ut.TestCase):
    def test_mss_clamp_offered(self):
        import nd_alerts as AL
        r = AL.explain("Large packets do not pass (MTU 1480)", "warning", "192.168.0.5", "192.168.0.1")
        self.assertEqual(r["kind"], "mtu")
        cmd = [x for x in r["auto"] if x["where"] == "router"][0]["cmd"]
        self.assertIn("action=change-mss", cmd)
        self.assertIn("clamp-to-pmtu", cmd)


class ResolveMatchingTests(unittest.TestCase):
    def test_resolve_matching_closes_only_both_substrings(self):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "alerts.json")
        log = AL.AlertLog(p)
        log.add("warning", "1 camera/network device(s) stopped answering since the last scan "
                "(1 Printers): - 192.168.0.58 7C:57:58:B1:57:F0 HP Inc.", "Full scan", now=1000)
        log.add("critical", "Critical device not answering: Gate No 2 (192.168.0.151)", "Device watch", now=1100)
        # printer .58 is back -> its stopped-answering alert closes, the .151 one stays open
        self.assertEqual(log.resolve_matching("stopped answering", "192.168.0.58"), 1)
        self.assertEqual(log.resolve_matching("stopped answering", "192.168.0.151"), 0)  # not a stopped-answering line
        self.assertEqual(log.resolve_matching("answering", "192.168.0.151"), 1)          # the watch line closes
        open_now = [x for x in log.items if x["status"] == "open"]
        self.assertEqual(open_now, [])

    def test_resolve_matching_is_case_insensitive_on_mac(self):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "alerts.json")
        log = AL.AlertLog(p)
        log.add("warning", "device stopped answering 7C:57:58:B1:57:F0", "Full scan", now=1)
        self.assertEqual(log.resolve_matching("answering", "7c:57:58:b1:57:f0"), 1)  # lowercased MAC still matches


class ResolveDeleteAndIpChange(unittest.TestCase):
    def test_delete_removes_the_line_entirely(self):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "alerts.json")
        log = AL.AlertLog(p)
        log.add("warning", "device stopped answering 192.168.0.58 7C:57:58:B1:57:F0", "Full scan", now=1)
        self.assertEqual(len(log.items), 1)
        self.assertEqual(log.resolve_matching("stopped answering", "7C:57:58:B1:57:F0", delete=True), 1)
        self.assertEqual(len(log.items), 0)   # gone, not just marked fixed

    def test_ip_change_still_resolves_by_mac(self):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "alerts.json")
        log = AL.AlertLog(p)
        # alert raised with OLD ip .151; device returns at NEW ip .160 - MAC is the stable match
        log.add("critical", "Critical device not answering: Gate No 2 (192.168.0.151) AA:BB:CC:DD:EE:01",
                "Device watch", now=1)
        self.assertEqual(log.resolve_matching("answering", "192.168.0.160", delete=True), 0)  # new IP: no match
        self.assertEqual(log.resolve_matching("answering", "AA:BB:CC:DD:EE:01", delete=True), 1)  # MAC matches
        self.assertEqual(len(log.items), 0)

    def test_resolve_by_name_survives_ip_change(self):
        import tempfile, os
        p = os.path.join(tempfile.mkdtemp(), "alerts.json")
        log = AL.AlertLog(p)
        log.add("critical", "Critical device not answering: Gate No 2 (192.168.0.151)", "Device watch", now=1)
        self.assertEqual(log.resolve_matching("answering", "Gate No 2", delete=True), 1)  # name is stable


class BruteForceNotMisclassifiedAsExposed(unittest.TestCase):
    """Rakesh, 2 Dec: a failed-login alert's Troubleshoot opened a port-forward/UPnP issue that was not in the
    list. Cause: the brute-force text contains 'from the internet', which the exposure branch matched first.
    The brute-force alert must classify as 'bruteforce' with its own fix, and real exposure alerts must still
    be 'exposed'."""

    def _explain(self, text, sev="critical"):
        import nd_alerts as AL
        return AL.explain(text, sev, "192.168.0.70", "192.168.0.1", "192.168.0.0/24")

    def test_external_rdp_bruteforce_is_bruteforce(self):
        import nd_endpoint as EP
        rows = [{"pc": "3D-EXPERIENCES", "account": "lenovo", "source": "203.0.113.9",
                 "logon": "RDP", "fails": 7, "time": "2026-12-02 13:34:23"}]
        alerts = EP.auth_alerts(rows)
        self.assertTrue(alerts, "auth_alerts should raise for 7 external RDP fails")
        sev, title, text = alerts[0]
        r = self._explain(title + " " + text, sev)
        self.assertEqual(r["kind"], "bruteforce")
        self.assertIn("guessing", r["title"].lower())

    def test_internal_bruteforce_is_bruteforce(self):
        r = self._explain("15 failed logins on HR: account 'admin' from 192.168.0.44 - "
                          "trying to guess. from inside the network. Event ID 4625", "warning")
        self.assertEqual(r["kind"], "bruteforce")
        self.assertEqual(r["prio"], 2)   # internal is lower priority than external

    def test_genuine_exposure_still_exposed(self):
        r = self._explain("192.168.0.201 can be opened from the internet - a port forward exposes this DVR")
        self.assertEqual(r["kind"], "exposed")


class AlertSaysHowTheyAreTrying(unittest.TestCase):
    """Rakesh, 2 Dec: the alert should say whether the login attempt is remote, over the LAN, or physically at
    the keyboard - and the Troubleshoot advice must match the method."""

    def _rows(self, logon, source):
        return [{"pc": "X", "account": "admin", "source": source, "logon": logon,
                 "fails": 15, "time": "2026-12-02 13:00:00"}]

    def test_text_names_the_method(self):
        import nd_endpoint as EP
        cases = {
            ("RDP", "203.0.113.9"): "over Remote Desktop, from the internet",
            ("console", "this PC / console"): "physically at this PC's keyboard",
            ("network", "192.168.0.44"): "over a network / file share, from inside the network",
        }
        for (logon, src), phrase in cases.items():
            _, _, text = EP.auth_alerts(self._rows(logon, src))[0]
            self.assertIn(phrase, text, f"{logon} should say: {phrase}")

    def test_physical_fix_is_not_close_rdp(self):
        import nd_endpoint as EP, nd_alerts as AL
        _, title, text = EP.auth_alerts(self._rows("console", "this PC / console"))[0]
        r = AL.explain(title + " " + text, "warning", "192.168.0.70", "192.168.0.1", "192.168.0.0/24")
        self.assertEqual(r["kind"], "bruteforce")
        self.assertIn("at this PC", r["fix"])
        self.assertNotIn("Remote Desktop", r["fix"])

    def test_remote_fix_closes_rdp(self):
        import nd_endpoint as EP, nd_alerts as AL
        _, title, text = EP.auth_alerts(self._rows("RDP", "203.0.113.9"))[0]
        r = AL.explain(title + " " + text, "critical", "192.168.0.70", "192.168.0.1", "192.168.0.0/24")
        self.assertIn("Remote Desktop", r["fix"])


class RemoteAttemptShowsIpAndApp(unittest.TestCase):
    """Rakesh, 2 Dec: for a remote attempt, show the source IP + who it resolves to + which app handled it, so
    he can tell a real breach from his own app or a known server (e.g. Tally)."""

    def test_known_ip_is_labelled(self):
        import nd_endpoint as EP
        rows = [{"pc": "X", "account": "lenovo", "source": "103.155.204.191", "logon": "RDP",
                 "process": "svchost.exe", "src_port": "51515", "fails": 7, "time": "2026-12-02 13:34:23"}]
        _, _, text = EP.auth_alerts(rows)[0]
        self.assertIn("Source IP: 103.155.204.191:51515", text)
        self.assertIn("Tally", text)                 # known IP named, not "unknown"
        self.assertIn("svchost.exe", text)           # which app handled it

    def test_unknown_ip_marked_unknown(self):
        import nd_endpoint as EP
        rows = [{"pc": "X", "account": "admin", "source": "45.148.10.9", "logon": "RDP",
                 "process": "svchost.exe", "src_port": "40001", "fails": 12, "time": "2026-12-02 13:00:00"}]
        _, _, text = EP.auth_alerts(rows)[0]
        self.assertIn("Source IP: 45.148.10.9", text)
        self.assertIn("unknown host", text)

    def test_internal_attempt_has_no_ip_identity_block(self):
        import nd_endpoint as EP
        rows = [{"pc": "X", "account": "user", "source": "192.168.0.44", "logon": "network",
                 "process": "System", "src_port": "", "fails": 14, "time": "2026-12-02 12:00:00"}]
        _, _, text = EP.auth_alerts(rows)[0]
        self.assertNotIn("Source IP:", text)         # LAN source isn't tagged as an internet host

    def test_ip_identity_blank_for_lan(self):
        import nd_endpoint as EP
        self.assertEqual(EP.ip_identity("192.168.0.44"), "")
        self.assertEqual(EP.ip_identity(""), "")

    def test_old_agent_rows_without_process_still_work(self):
        import nd_endpoint as EP
        rows = [{"pc": "X", "account": "lenovo", "source": "45.148.10.9", "logon": "RDP",
                 "fails": 9, "time": "2026-12-02 13:00:00"}]   # no process/src_port keys
        sev, title, text = EP.auth_alerts(rows)[0]
        self.assertIn("Source IP: 45.148.10.9", text)          # still shows the IP


class ClearedBruteForceDoesNotReRaise(unittest.TestCase):
    """Rakesh, 2 Dec: clearing a failed-login alert kept showing the SAME alert again with the SAME count and
    no new attempt. Cause: the alert is regenerated from the ~24h auth CSV every scan. auth_alert_rows must
    expose a stable fingerprint + count so the app can remember a cleared alert and only re-raise on a higher
    count (a genuinely new attempt)."""

    def _rows(self, fails):
        return [{"pc": "3D", "account": "lenovo", "source": "1.2.3.4", "logon": "RDP",
                 "process": "svchost.exe", "src_port": "515", "fails": fails, "time": "2026-12-02 13:34:23"}]

    def test_rows_expose_fingerprint_and_count(self):
        import nd_endpoint as EP
        sev, title, text, fp, fails = EP.auth_alert_rows(self._rows(7))[0]
        self.assertEqual(fp, "3D|lenovo|1.2.3.4")
        self.assertEqual(fails, 7)

    def test_fingerprint_is_stable_as_count_grows(self):
        import nd_endpoint as EP
        fp7 = EP.auth_alert_rows(self._rows(7))[0][3]
        fp9 = EP.auth_alert_rows(self._rows(9))[0][3]
        self.assertEqual(fp7, fp9)   # same attack, so the app can match a cleared one to a new count

    def test_auth_alerts_wrapper_still_three_tuple(self):
        import nd_endpoint as EP
        self.assertEqual(len(EP.auth_alerts(self._rows(7))[0]), 3)

    def test_clear_then_reraise_logic(self):
        # mirror the app's guard: suppressed at the cleared count, re-raised only when higher
        import nd_endpoint as EP
        cleared = {}
        def scan(fails):
            out = []
            for sev, title, text, fp, f in EP.auth_alert_rows(self._rows(fails)):
                if f <= cleared.get(fp, 0):
                    continue
                out.append(f)
            return out
        self.assertEqual(scan(7), [7])          # fresh -> fires
        for *_, fp, f in EP.auth_alert_rows(self._rows(7)):
            cleared[fp] = f                      # user clears at 7
        self.assertEqual(scan(7), [])           # same count -> suppressed
        self.assertEqual(scan(9), [9])          # new attempt -> fires


class AppDoesNotAlertOnItsOwnDeployAttempts(unittest.TestCase):
    """Rakesh, 3 Dec: a recurring 'bruteforce' alert fired for failed Administrator logins on SANDEEP FROM
    192.168.0.70 - which is the Network Doctor PC itself. Those are the app's own hourly agent-deploy attempts
    over the admin share (net use C$ as Administrator), which fail on standalone PCs. The tool was flagging
    itself as an attacker. auth_alert_rows must drop Administrator failures coming from the app's own IPs."""

    def test_own_admin_deploy_failures_are_suppressed(self):
        import nd_endpoint as EP
        auth = [{"pc": "SANDEEP-ACCOUNT", "account": "Administrator", "source": "192.168.0.70",
                 "logon": "network", "fails": 14, "time": "2026-12-02 17:22:03"}]
        self.assertEqual(len(EP.auth_alert_rows(auth, self_ips={"192.168.0.70"})), 0)
        self.assertEqual(len(EP.auth_alert_rows(auth)), 1)   # without self_ips, unchanged

    def test_real_attacker_to_administrator_still_alerts(self):
        import nd_endpoint as EP
        auth = [{"pc": "X", "account": "Administrator", "source": "192.168.0.99",
                 "logon": "network", "fails": 20, "time": "t"}]
        self.assertEqual(len(EP.auth_alert_rows(auth, self_ips={"192.168.0.70"})), 1)

    def test_non_admin_from_app_ip_still_alerts(self):
        import nd_endpoint as EP
        auth = [{"pc": "X", "account": "lenovo", "source": "192.168.0.70",
                 "logon": "network", "fails": 20, "time": "t"}]
        self.assertEqual(len(EP.auth_alert_rows(auth, self_ips={"192.168.0.70"})), 1)

    def test_auto_deploy_remembers_dead_shares(self):
        src = open("NetworkDoctor.py", encoding="utf-8").read()
        i = src.index("def _auto_deploy_permanent")
        block = src[i:i + 3500]
        self.assertIn("deploy_dead_share_ips", block)   # dead shares remembered + skipped
        self.assertIn("not in dead", block)


class RouterDnsAutoPointing(unittest.TestCase):
    """Rakesh, 3 Dec: gave the app the router login so it sets DHCP DNS itself (for accurate usage names),
    instead of editing DNS by hand. set_dhcp_dns must point each DHCP network at the app, idempotently."""

    def _router(self, networks):
        import nd_routeros as RO

        class FakeRouter(RO.RouterOS):
            def __init__(self, nets):
                self._nets = nets
                self.sets = []

            def cmd(self, path, **kw):
                if path.endswith("/network/print"):
                    return self._nets
                if path.endswith("/network/set"):
                    self.sets.append(kw)
                    return []
                return []

        return FakeRouter(networks)

    def test_sets_dns_on_networks_missing_it(self):
        # 9 Dec: DHCP DNS is now set to "app,8.8.8.8" so the office falls straight back to 8.8.8.8 when the app
        # PC is off (Rakesh: names when my PC is on, 8.8.8.8 when off).
        r = self._router([{".id": "*1", "address": "192.168.0.0/24", "dns-server": ""}])
        out = r.set_dhcp_dns("192.168.0.70")
        self.assertEqual(out["changed"], ["192.168.0.0/24"])
        self.assertEqual(r.sets[0]["dns_server"], "192.168.0.70,8.8.8.8")
        self.assertEqual(r.sets[0]["_id"], "*1")

    def test_skips_networks_already_pointing_at_app(self):
        r = self._router([{".id": "*1", "address": "192.168.0.0/24", "dns-server": "192.168.0.70,8.8.8.8"}])
        out = r.set_dhcp_dns("192.168.0.70")
        self.assertEqual(out["changed"], [])
        self.assertEqual(out["already"], 1)
        self.assertEqual(r.sets, [])

    def test_replaces_a_messy_dns_list_with_app_then_public(self):
        # The exact mess on Rakesh's PC: .20, .70, 8.8.8.8 - stale, dead-first. It must become app,8.8.8.8.
        r = self._router([{".id": "*1", "address": "192.168.0.0/24", "dns-server": "192.168.0.20,192.168.0.70,8.8.8.8"}])
        r.set_dhcp_dns("192.168.0.70")
        self.assertEqual(r.sets[0]["dns_server"], "192.168.0.70,8.8.8.8")

    def test_fallback_can_be_turned_off(self):
        r = self._router([{".id": "*1", "address": "192.168.0.0/24", "dns-server": ""}])
        r.set_dhcp_dns("192.168.0.70", fallback="")
        self.assertEqual(r.sets[0]["dns_server"], "192.168.0.70")


class ConsoleMistypesAreNotBruteForce(unittest.TestCase):
    """Rakesh, 3 Dec: recurring 'someone is guessing' alerts on ANKIT/SUMIT for the PC's OWN account at the
    keyboard, with no real attacker - it's the legit user mistyping their lock-screen password a couple of
    times. Console (LogonType 2) failures must need a real BURST in one window, not a slow sum over days."""

    def test_user_mistypes_do_not_alert(self):
        import nd_endpoint as EP
        # ANKIT-like: many small console failures (max 5 in any one window) summing high over 2 days
        ev = [{"pc": "ANKIT", "account": "PC", "source": "ANKIT", "logon": "console",
               "fails": n, "time": "2026-12-0%d 10:00:00" % (1 + i % 2)}
              for i, n in enumerate([2, 3, 4, 3, 4, 5, 1, 2, 1, 2, 2, 1, 1, 1, 2])]
        self.assertEqual(len(EP.auth_alert_rows(ev)), 0)

    def test_real_walkup_burst_still_alerts(self):
        import nd_endpoint as EP
        ev = [{"pc": "X", "account": "PC", "source": "X", "logon": "console", "fails": 15, "time": "t"}]
        self.assertEqual(len(EP.auth_alert_rows(ev)), 1)

    def test_network_bruteforce_unaffected(self):
        import nd_endpoint as EP
        ev = [{"pc": "X", "account": "lenovo", "source": "192.168.0.44", "logon": "network",
               "fails": 29, "time": "t"}]
        self.assertEqual(len(EP.auth_alert_rows(ev)), 1)


class EvidenceBasedBruteForce(unittest.TestCase):
    """Rakesh, 3 Dec: alerts must be trustworthy so he never learns to ignore them. Detection now judges on
    WHY logons failed (4625 SubStatus), not just counts: a mistyping user (bad password, own account) stays
    silent; an attacker's tells (no_such_user, account_locked, many accounts = spray) alert even at low counts."""

    def _rows(self, evs):
        import nd_endpoint as EP
        return EP.auth_alert_rows(evs)

    def test_mistyping_user_stays_silent(self):
        evs = [{"pc": "ANKIT", "account": "PC", "source": "ANKIT", "logon": "console",
                "reason": "bad_password", "fails": n, "time": "t%d" % i}
               for i, n in enumerate([2, 3, 4, 3, 5, 1, 2])]
        self.assertEqual(len(self._rows(evs)), 0)

    def test_no_such_user_alerts_at_low_count(self):
        evs = [{"pc": "X", "account": "admin", "source": "192.168.0.44", "logon": "network",
                "reason": "no_such_user", "fails": 3, "time": "t"}]
        out = self._rows(evs)
        self.assertEqual(len(out), 1)
        self.assertIn("do NOT exist", out[0][2])
        self.assertEqual(out[0][0], "critical")

    def test_credential_spray_alerts(self):
        evs = [{"pc": "X", "account": a, "source": "192.168.0.99", "logon": "network",
                "reason": "bad_password", "fails": 2, "time": "t"}
               for a in ["admin", "root", "user", "test"]]
        out = self._rows(evs)
        self.assertTrue(out)
        self.assertIn("spraying", out[0][2])

    def test_account_locked_alerts(self):
        evs = [{"pc": "X", "account": "rajani", "source": "ANKIT", "logon": "console",
                "reason": "account_locked", "fails": 5, "time": "t"}]
        self.assertEqual(len(self._rows(evs)), 1)

    def test_remote_bad_password_burst_still_alerts(self):
        evs = [{"pc": "X", "account": "lenovo", "source": "192.168.0.44", "logon": "network",
                "reason": "bad_password", "fails": 29, "time": "t"}]
        self.assertEqual(len(self._rows(evs)), 1)

    def test_old_agent_without_reason_still_works(self):
        # no 'reason' field (pre-2.3.13): falls back to count thresholds
        evs = [{"pc": "X", "account": "lenovo", "source": "192.168.0.44", "logon": "network",
                "fails": 29, "time": "t"}]
        self.assertEqual(len(self._rows(evs)), 1)


class ReserveIpPinsAPcToAFixedAddress(unittest.TestCase):
    """9 Dec: Rakesh's PC drifted off .70 (to .118) because nothing on the router reserved it. reserve_ip must
    add/update a static DHCP lease MAC->IP so the PC always gets the same address."""

    def _router(self, leases):
        import nd_routeros as RO

        class FakeRouter(RO.RouterOS):
            def __init__(self, ls):
                self._ls = ls
                self.calls = []

            def cmd(self, path, **kw):
                self.calls.append((path, kw))
                if path.endswith("/lease/print"):
                    return self._ls
                return []

        return FakeRouter(leases)

    def test_adds_a_new_reservation_when_the_mac_is_unknown(self):
        r = self._router([])
        out = r.reserve_ip("F8:75:A4:8D:B7:FA", "192.168.0.70", "Rakesh IT PC")
        self.assertTrue(out["ok"])
        self.assertEqual(out["action"], "added")
        add = [c for c in r.calls if c[0].endswith("/lease/add")][0][1]
        self.assertEqual(add["address"], "192.168.0.70")
        self.assertEqual(add["mac-address"], "F8:75:A4:8D:B7:FA")

    def test_updates_and_makes_static_an_existing_lease(self):
        r = self._router([{".id": "*7", "mac-address": "F8:75:A4:8D:B7:FA", "address": "192.168.0.118"}])
        out = r.reserve_ip("f8:75:a4:8d:b7:fa", "192.168.0.70")   # lower-case MAC still matches
        self.assertTrue(out["ok"])
        self.assertEqual(out["action"], "updated")
        paths = [c[0] for c in r.calls]
        self.assertTrue(any(p.endswith("/lease/set") for p in paths))
        self.assertTrue(any(p.endswith("/lease/make-static") for p in paths))

    def test_needs_a_mac_and_ip(self):
        r = self._router([])
        self.assertFalse(r.reserve_ip("", "192.168.0.70")["ok"])


class L2tpVpnSetupIsSafeAndReversible(unittest.TestCase):
    """9 Dec: phone connects to the office over the fixed public IP via L2TP/IPsec VPN - no Tailscale, no PC.
    The setup must be hacker-safe (encrypted VPN only, needs PSK+password) and fully reversible by comment."""

    def _router(self):
        import nd_routeros as RO

        class FakeRouter(RO.RouterOS):
            def __init__(self):
                self.scripts = []
                self._addrs = [{"interface": "pppoe-out1", "address": "103.42.10.5/32"},
                               {"interface": "bridge", "address": "192.168.0.1/24"}]

            def run_script(self, source, name="netdoctor-run"):
                self.scripts.append(source)
                return ""   # success

            def cmd(self, path, **kw):
                if path.endswith("/address/print"):
                    return self._addrs
                return []

        return FakeRouter()

    def test_setup_builds_a_safe_l2tp_ipsec_script(self):
        r = self._router()
        err = r.setup_l2tp_vpn("ndphone", "pw-secret", "psk-secret")
        self.assertEqual(err, "")
        s = r.scripts[0]
        self.assertIn("l2tp-server server set enabled=yes", s)
        self.assertIn("use-ipsec=required", s)          # encryption required - not plain L2TP
        self.assertIn("ipsec-secret=", s)               # needs the pre-shared key
        self.assertIn("ND VPN", s)                      # tagged -> reversible + excluded from config-change watch
        self.assertIn("dst-port=500,4500,1701", s)      # only the VPN ports opened on input
        self.assertNotIn("api", s.lower())              # never opens the raw API/admin

    def test_undo_removes_everything_by_comment(self):
        r = self._router()
        r.undo_l2tp_vpn()
        s = r.scripts[0]
        self.assertIn("l2tp-server server set enabled=no", s)
        self.assertIn('find comment=$cmt', s)           # removes exactly the app's own VPN objects
        self.assertIn("ND VPN", s)

    def test_public_ip_prefers_the_pppoe_wan_address(self):
        r = self._router()
        self.assertEqual(r.public_ip(), "103.42.10.5")   # the public PPPoE address, not the LAN 192.168.0.1


class BreachAndSlowRouteToFixNotRootCause(unittest.TestCase):
    """11 Dec (Rakesh: 'root cause do not have fix option till now'). A scored breach, a 'Possible breach' finding
    and a 'PC is slow' alert must open the right PC with its own Fix button (livepcs), not the empty Root cause tab."""

    def test_possible_breach_routes_to_livepcs(self):
        r = AL.recipe("RAHUL-ACCOUNTS: Possible breach find.exe score 13 is calling out to 46.8.127.244")
        self.assertEqual(r["app"][1], "livepcs")
        self.assertEqual(r["prio"], 1)            # calling out -> P1

    def test_scored_office_breach_routes_to_livepcs(self):
        r = AL.recipe("PLANT-HEAD: Possible breach OfficeClickToRun.exe score 6")
        self.assertEqual(r["app"][1], "livepcs")

    def test_pc_slow_routes_to_livepcs(self):
        r = AL.recipe("RAHUL-ACCOUNTS: PC is slow")
        self.assertEqual(r["app"][1], "livepcs")

    def test_no_breach_or_slow_alert_falls_to_rca_blindly(self):
        # a generic unknown still falls through to Root cause - but breach/slow no longer do.
        self.assertEqual(AL.recipe("Something nobody has a recipe for")["app"][1], "rca")


class HangsAreFixable(unittest.TestCase):
    """Rakesh, 12 Dec: 100% CPU/RAM/disk hangs must land in the list with a working fix (not kind 'other')."""
    def test_slow_alerts_classify_and_route(self):
        import nd_alerts as AL
        cases = {
            "GOVIND: CPU has been pegged near 100% for a few minutes - the PC hangs - most by chrome": "slow_cpu",
            "HR: RAM has been 95% full for a few minutes - the PC hangs - most by excel": "slow_ram",
            "STORE: the disk has been busy ~98% for a few minutes - the PC feels frozen": "slow_disk",
        }
        for text, kind in cases.items():
            r = AL.explain(text, "warning")
            self.assertEqual(r["kind"], kind, text)
            self.assertLessEqual(r["prio"], 2)        # a hang is a real problem, not a prio-3 note


class StatusLabel(_ut.TestCase):
    def test_plain_words_for_each_status(self):
        # Rakesh, 15 Dec: "acknowledged" is unclear - show whether it's fixed or pending.
        self.assertEqual(AL.status_label("open"), "Needs action")
        self.assertEqual(AL.status_label("fixed"), "Fixed")
        self.assertEqual(AL.status_label("acknowledged"), "Reviewed - no action")
        self.assertEqual(AL.status_label("contained"), "Blocked (contained)")
        self.assertEqual(AL.status_label(""), "Needs action")

    def test_unknown_status_is_title_cased_not_crashing(self):
        self.assertEqual(AL.status_label("snoozed"), "Snoozed")


class StatusTextHonesty(_ut.TestCase):
    def test_environmental_acknowledged_reads_as_false_alarm(self):
        x = {"status": "acknowledged", "source": "alerts",
             "closed_reason": "Fix all (fleet-wide phone-home storm - environmental)"}
        self.assertEqual(AL.status_text(x), "Reviewed - false alarm")

    def test_pc_health_acknowledged_reads_as_needs_you(self):
        # A slow-PC / disk finding set aside to stop nagging is NOT fixed - Fix all can't auto-fix it, a person must.
        x = {"status": "acknowledged", "source": "PC health",
             "closed_reason": "Fix all (no proof of a breach/virus - unconfirmed lead)"}
        self.assertEqual(AL.status_text(x), "Noted - needs you")

    def test_open_and_fixed_unchanged(self):
        self.assertEqual(AL.status_text({"status": "open"}), "Needs action")
        self.assertEqual(AL.status_text({"status": "fixed"}), "Fixed")

    def test_set_status_records_close_reason(self):
        import tempfile, os
        log = AL.AlertLog(os.path.join(tempfile.mkdtemp(), "a.json"))
        a = log.add("warning", "SOMEPC: PC is slow", "PC health", "", "")
        log.set_status([a["id"]], "acknowledged", by="Fix all (no proof - unconfirmed lead)")
        got = log.get(a["id"])
        self.assertEqual(got.get("closed_reason"), "Fix all (no proof - unconfirmed lead)")
        self.assertEqual(AL.status_text(got), "Noted - needs you")


class NeedsYouStaysVisible(_ut.TestCase):
    def test_needs_you_is_in_needs_attention_and_labeled(self):
        self.assertIn("needs_you", AL.NEEDS_ATTENTION)
        self.assertIn("open", AL.NEEDS_ATTENTION)
        self.assertEqual(AL.status_text({"status": "needs_you"}), "Needs you")

    def test_needs_you_does_not_respawn_as_a_new_open_row(self):
        import tempfile, os
        log = AL.AlertLog(os.path.join(tempfile.mkdtemp(), "a.json"))
        a = log.add("warning", "SLOWPC: PC is slow - low memory", "PC health", "", "")
        log.set_status([a["id"]], "needs_you", by="Fix all (no proof)")
        b = log.add("warning", "SLOWPC: PC is slow - low memory", "PC health", "", "")
        self.assertEqual(b["id"], a["id"])          # same row, not a new open one
        self.assertEqual(b["status"], "needs_you")  # stayed needs_you (no reopen nag)
        self.assertEqual(b["count"], 2)
