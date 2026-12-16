"""One identity for a device across name / IP / MAC-rotation changes (nd_identity)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_identity as ID  # noqa: E402


def dev(mac="", dhcp="", netbios="", ip="192.168.0.55", first_seen="2026-12-01 10:00", name=""):
    names = {}
    if dhcp:
        names["dhcp"] = dhcp
    if netbios:
        names["netbios"] = netbios
    return {"mac": mac, "ip": ip, "ips": {ip}, "names": names, "first_seen": first_seen, "name": name or netbios}


class StableId(unittest.TestCase):
    def test_hostname_wins_over_mac(self):
        self.assertEqual(ID.stable_id(dev(mac="aa:bb:cc:dd:ee:ff", dhcp="Rakeshs-iPhone")),
                         "name:rakeshs-iphone")

    def test_fixed_mac_when_no_name(self):
        self.assertEqual(ID.stable_id(dev(mac="F8:75:A4:00:00:01")), "mac:f8:75:a4:00:00:01")

    def test_ip_last_resort(self):
        self.assertEqual(ID.stable_id(dev(mac="", ip="192.168.0.9")), "ip:192.168.0.9")


class Resolve(unittest.TestCase):
    def test_mac_rotation_keeps_one_identity(self):
        db = {}
        # first scan: phone with MAC #1 and a hostname
        ID.resolve([dev(mac="aa:aa:aa:aa:aa:01", dhcp="Rakeshs-iPhone", first_seen="2026-11-01 09:00")], db)
        # later scan: SAME phone, randomized to MAC #2, same hostname
        d2 = dev(mac="be:ef:00:00:00:02", dhcp="Rakeshs-iPhone", first_seen="2026-12-16 11:00")
        ID.resolve([d2], db)
        self.assertEqual(d2["stable_id"], "name:rakeshs-iphone")
        self.assertEqual(d2["same_as_mac"], "aa:aa:aa:aa:aa:01")      # linked to the old MAC, not a new device
        self.assertEqual(d2["first_seen"], "2026-11-01 09:00")        # keeps its true age
        self.assertEqual(db["identity"]["name:rakeshs-iphone"]["macs"],
                         ["aa:aa:aa:aa:aa:01", "be:ef:00:00:00:02"])

    def test_ip_change_same_mac_is_same_identity(self):
        db = {}
        ID.resolve([dev(mac="F8:75:A4:00:00:09", ip="192.168.0.50")], db)
        d2 = dev(mac="F8:75:A4:00:00:09", ip="192.168.0.120")        # new IP, same card
        ID.resolve([d2], db)
        self.assertEqual(d2["stable_id"], "mac:f8:75:a4:00:00:09")
        self.assertNotIn("same_as_mac", d2)                          # no MAC change -> no "new MAC" note

    def test_name_change_same_mac_keeps_identity(self):
        db = {}
        ID.resolve([dev(mac="F8:75:A4:00:00:07", netbios="OLDNAME", dhcp="")], db)
        d2 = dev(mac="F8:75:A4:00:00:07", netbios="NEWNAME", dhcp="")
        ID.resolve([d2], db)
        # keyed by the fixed MAC, so the rename does not split it
        self.assertEqual(d2["stable_id"], "mac:f8:75:a4:00:00:07")
        self.assertEqual(db["identity"]["mac:f8:75:a4:00:00:07"]["last_name"], "newname")

    def test_macs_list_is_capped(self):
        db = {}
        for i in range(12):
            # random (locally-administered: first octet 0x02 bit set) MACs, same phone hostname
            ID.resolve([dev(mac="02:00:00:00:00:%02x" % i, dhcp="phone-x")], db)
        self.assertLessEqual(len(db["identity"]["name:phone-x"]["macs"]), 8)


class Prune(unittest.TestCase):
    def test_old_records_dropped(self):
        import time
        db = {"identity": {
            "name:old": {"macs": [], "last_seen": "2026-01-01 10:00"},
            "name:new": {"macs": [], "last_seen": "2026-12-15 10:00"},
            "name:nodate": {"macs": []},
        }}
        now = time.mktime(time.strptime("2026-12-16 10:00", "%Y-%m-%d %H:%M"))
        ID.prune_identity(db, keep_days=90, now=now)
        self.assertNotIn("name:old", db["identity"])
        self.assertIn("name:new", db["identity"])
        self.assertIn("name:nodate", db["identity"])    # no date -> kept


if __name__ == "__main__":
    unittest.main()
