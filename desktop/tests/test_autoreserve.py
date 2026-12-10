# -*- coding: utf-8 -*-
"""Auto-reserve permanent devices to fixed IPs (Rakesh, 10 Dec: make cameras/NVR/switches static so IP conflicts
and the daily 'likely DHCP' churn stop, without changing any device's current IP)."""
import unittest
import nd_monitor as M
import nd_core as core


class ReservedLabel(unittest.TestCase):
    def test_reserved_device_reads_as_fixed_not_likely_dhcp(self):
        db = {"bindings": {"00:11:22:33:44:55": {"ip": "192.168.0.31", "time": 0}}, "devices": {}}
        d = {"mac": "00:11:22:33:44:55", "ip": "192.168.0.31", "online": True, "category": core.CAT_CAM}
        typ, why = M.ip_type(d, None, db, {})
        self.assertEqual(typ, "Reserved (fixed)")
        self.assertIn("router", why.lower())

    def test_case_insensitive_mac_match(self):
        db = {"bindings": {"AA:BB:CC:DD:EE:FF": {"ip": "192.168.0.11", "time": 0}}, "devices": {}}
        d = {"mac": "aa:bb:cc:dd:ee:ff", "ip": "192.168.0.11", "online": True, "category": core.CAT_CAM}
        self.assertEqual(M.ip_type(d, None, db, {})[0], "Reserved (fixed)")

    def test_a_different_ip_is_not_shown_reserved(self):
        # device moved to a new IP the binding doesn't cover -> not labelled reserved
        db = {"bindings": {"00:11:22:33:44:55": {"ip": "192.168.0.31", "time": 0}}, "devices": {}}
        d = {"mac": "00:11:22:33:44:55", "ip": "192.168.0.99", "online": True, "category": core.CAT_CAM}
        self.assertNotEqual(M.ip_type(d, None, db, {})[0], "Reserved (fixed)")


if __name__ == "__main__":
    unittest.main()
