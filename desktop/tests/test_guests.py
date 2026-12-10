# -*- coding: utf-8 -*-
"""Auto guest list (Rakesh, 10 Dec: a self-filling list of personal devices that just connect; he reviews it and
blocks/unblocks in one click; naming a device removes it)."""
import unittest
import nd_guests as G


def dev(mac, cat, name="", online=True, first="2026-12-10 10:00", vendor="", ip="", random=False):
    return {"mac": mac, "category": cat, "name": name, "online": online, "first_seen": first,
            "vendor": vendor, "ip": ip, "random": random}


PHONE = "Phones / tablets"
IOT = "Smart TV / IoT"
PC = "Computers / laptops"
CAM = "CCTV cameras / DVR / NVR"


class GuestClassification(unittest.TestCase):
    def test_untagged_phone_is_a_guest(self):
        self.assertTrue(G.is_guest_device(dev("AA:00:00:00:00:01", PHONE, "POCO-M7"), {}))

    def test_named_phone_is_not_a_guest(self):
        tags = {"AA:00:00:00:00:02": {"name": "Director's iPhone"}}
        self.assertFalse(G.is_guest_device(dev("AA:00:00:00:00:02", PHONE, "iPhone"), tags))

    def test_office_infrastructure_is_never_a_guest(self):
        self.assertFalse(G.is_guest_device(dev("AA:00:00:00:00:03", PC, "RAKESH-IT"), {}))
        self.assertFalse(G.is_guest_device(dev("AA:00:00:00:00:04", CAM, "Office NVR"), {}))

    def test_iot_untagged_is_a_guest(self):
        self.assertTrue(G.is_guest_device(dev("AA:00:00:00:00:05", IOT, "Samsung TV"), {}))


class GuestRows(unittest.TestCase):
    def test_rows_mark_blocked_and_sort_online_first(self):
        devs = [
            dev("AA:00:00:00:00:01", PHONE, "POCO", online=True, first="2026-12-10 15:00", ip="192.168.0.30"),
            dev("AA:00:00:00:00:05", IOT, "TV", online=False, first="2026-12-09 10:00", ip="192.168.0.60"),
            dev("AA:00:00:00:00:02", PHONE, "iPhone", online=True, ip="192.168.0.40"),  # tagged -> excluded
            dev("AA:00:00:00:00:03", PC, "PC", online=True),                            # infra -> excluded
        ]
        tags = {"AA:00:00:00:00:02": {"name": "Director's iPhone"}}
        rows = G.guest_rows(devs, tags, blocked_macs={"aa:00:00:00:00:01"})
        self.assertEqual(len(rows), 2)
        self.assertTrue(rows[0]["online"])          # online guest sorts above the offline one
        self.assertTrue(rows[0]["blocked"])         # POCO is blocked
        s = G.summary(rows)
        self.assertEqual((s["total"], s["online"], s["blocked"]), (2, 1, 1))

    def test_online_only_filter(self):
        devs = [dev("AA:00:00:00:00:05", IOT, "TV", online=False)]
        self.assertEqual(G.guest_rows(devs, {}, online_only=True), [])
        self.assertEqual(len(G.guest_rows(devs, {}, online_only=False)), 1)


if __name__ == "__main__":
    unittest.main()
