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


class Log(unittest.TestCase):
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
