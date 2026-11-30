# -*- coding: utf-8 -*-
"""Rakesh, 30 Nov: the Live monitor showed CRITICAL "Windows file sharing to the internet - worm / ransomware
sign" lines, but no alert, no pop-up and no fix - and the destinations were not even the internet."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_alerts as AL  # noqa: E402
import nd_monitor as M  # noqa: E402


class PrivatePeer(unittest.TestCase):
    def test_other_private_subnets_and_tunnels_are_not_the_internet(self):
        for ip in ("192.168.1.50",            # the camera subnet next door
                   "100.86.91.20",            # carrier-grade NAT / Tailscale peer
                   "10.8.0.3", "172.16.4.9", "169.254.3.4", "127.0.0.1", "0.0.0.0", "224.0.0.251"):
            self.assertTrue(M.private_peer(ip), ip)
        for ip in ("8.8.8.8", "45.9.1.2", "100.63.255.255", "100.128.0.1", "1.1.1.1"):
            self.assertFalse(M.private_peer(ip), ip)
        self.assertFalse(M.private_peer("not an ip"))

    def test_smb_to_another_private_subnet_is_not_a_ransomware_sign(self):
        store = M.TrafficStore("192.168.0.0/24", _NoThreat(), {}, _Events())
        for ip in ("192.168.0.27", "192.168.0.48", "192.168.0.90"):
            store._d(ip)                                                   # the device has been seen
        store._check("192.168.0.27", "192.168.1.50", 445, 6, False)       # file sharing, other LAN
        store._check("192.168.0.48", "100.86.91.20", 445, 6, False)       # file sharing over the tunnel
        texts = [e[2] for e in store.on_event.sent]
        self.assertEqual(texts, [])                                        # nothing critical was raised
        store._check("192.168.0.90", "45.9.1.2", 445, 6, False)            # a REAL public address
        self.assertEqual(len(store.on_event.sent), 1)
        sev, _src, text, kind, _d = store.on_event.sent[0]
        self.assertEqual(sev, "critical")
        self.assertIn("worm / ransomware sign", text)
        self.assertEqual(kind, "risk")

    def test_telnet_to_the_internet_still_fires(self):
        store = M.TrafficStore("192.168.0.0/24", _NoThreat(), {}, _Events())
        store._d("192.168.0.60")
        store._check("192.168.0.60", "45.9.1.2", 23, 6, False)
        self.assertEqual(store.on_event.sent[0][0], "critical")


class Reaches(unittest.TestCase):
    def test_a_risk_event_is_allowed_to_alert(self):
        """It was the missing kind: the event was raised but _event_alert dropped it, so there was no alert
        row, no notification and nothing for the fixer to act on."""
        import importlib.util
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "NetworkDoctor.py")
        with open(path, encoding="utf-8") as f:
            src = f.read()
        block = src[src.index("ALERT_KINDS = {"):src.index("TASK_NAME =")]
        self.assertIn('"risk"', block)
        self.assertIn('"threat"', block)

    def test_every_critical_traffic_finding_has_a_fix(self):
        for port, (sev, text) in M.RISK_PORTS.items():
            if sev != "critical":
                continue
            r = AL.explain(f"192.168.0.27: {text} (45.9.1.2 port {port})", "critical", lip="192.168.0.70",
                           gw="192.168.0.1")
            self.assertEqual(r["prio"], 1, text)
            self.assertNotEqual(r["kind"], "other", f"no recipe for: {text}")
            self.assertTrue(r["steps"], text)
            self.assertTrue(r["auto"], f"nothing to press for: {text}")

    def test_the_mining_recipe_blocks_the_device_and_can_be_undone(self):
        r = AL.explain("192.168.0.27: Crypto-mining pool port (45.9.1.2 port 3333)", "critical",
                       lip="192.168.0.70", gw="192.168.0.1")
        self.assertEqual(r["kind"], "malware")
        auto = r["auto"][0]
        self.assertIn("192.168.0.27", auto["cmd"])
        self.assertIn("dst-address=!192.168.0.0/24", auto["cmd"])      # the local network keeps working


class _NoThreat:
    def check(self, ip):
        return None


class _Events:
    def __init__(self):
        self.sent = []

    def __call__(self, sev, src, text, kind=None, data=None):
        self.sent.append((sev, src, text, kind, data))


if __name__ == "__main__":
    unittest.main()
