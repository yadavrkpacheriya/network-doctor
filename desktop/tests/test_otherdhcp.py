# -*- coding: utf-8 -*-
"""Rakesh, 19 Dec: his Pixel, set to DHCP on FANAIR_OFFICE, came up with 172.16.0.2 / 255.255.0.0 while the
office is 192.168.0.0/24 - and asked "why is my phone getting this IP in wifi". The office router cannot hand
that out, so another device answered first. These tests pin the chain that names it from the router's own
listings, and the reservation check that catches a fixed IP being used by the wrong device.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_otherdhcp as OD    # noqa: E402

ARP = """ 0 D address=192.168.0.70 mac-address=F8:75:A4:8D:B7:FA interface=bridge published=no invalid=no
 1 D address=192.168.0.13 mac-address=00:12:42:69:DB:CA interface=bridge published=no invalid=no
 2 D address=172.16.0.2 mac-address=E8:D5:2B:2D:45:1A interface=bridge published=no invalid=no
 3 D address=172.16.0.1 mac-address=E8:65:D4:67:20:58 interface=bridge published=no invalid=no
"""

HOSTS = """ 0 D mac-address=E8:D5:2B:2D:45:1A on-interface=ether5 bridge=bridge age=1s
 1 D mac-address=E8:65:D4:67:20:58 on-interface=ether5 bridge=bridge age=2s
 2 D mac-address=F8:75:A4:8D:B7:FA on-interface=ether2 bridge=bridge age=1s
"""

LEASES = """ 0 D address=192.168.0.29 mac-address=34:17:EB:E2:1E:CA host-name="HR" dynamic=true status=bound
 1   address=192.168.0.13 mac-address=00:12:43:43:1B:13 comment="XMeye Camera .14" dynamic=false status=bound
 2   address=192.168.0.11 mac-address=E8:D5:2B:2D:45:1A comment="Admin" dynamic=false status=waiting
"""


class FindTheOtherDhcpServer(unittest.TestCase):
    def test_it_names_the_device_and_the_port(self):
        r = OD.find({"arp": ARP, "hosts": HOSTS, "leases": LEASES}, "192.168.0.0/24",
                    devices=[{"mac": "E8:65:D4:67:20:58", "name": "Tenda", "ip": "192.168.0.10"}])
        self.assertEqual(sorted(f["ip"] for f in r["foreign"]), ["172.16.0.1", "172.16.0.2"])
        self.assertIn("ether5", r["summary"])
        self.assertIn("Switch it to Access Point / Bridge mode".lower(), r["summary"].lower())
        macs = [c["mac"] for c in r["culprits"]]
        self.assertIn("E8:D5:2B:2D:45:1A", macs)
        # The SERVER is named, not its victim: 172.16.0.1 is the gateway of that range, and the phone that was
        # merely GIVEN 172.16.0.2 must not be blamed for handing it out.
        self.assertEqual(macs[0], "E8:65:D4:67:20:58")
        self.assertTrue(r["culprits"][0]["gateway"])
        self.assertIn("Tenda", r["summary"])

    def test_office_addresses_are_never_called_foreign(self):
        r = OD.find({"arp": ARP.replace("172.16.0.2", "192.168.0.99").replace("172.16.0.1", "192.168.0.98"),
                     "hosts": HOSTS, "leases": ""}, "192.168.0.0/24")
        self.assertEqual(r["foreign"], [])
        self.assertIn("Nothing on another IP range", r["summary"])

    def test_a_public_address_is_not_a_second_dhcp_server(self):
        arp = " 0 D address=103.185.100.36 mac-address=CC:2D:E0:B6:DE:5B interface=ether1\n"
        self.assertEqual(OD.find({"arp": arp}, "192.168.0.0/24")["foreign"], [])

    def test_empty_or_odd_router_output_never_raises(self):
        for reads in ({}, {"arp": ""}, {"arp": "no such item"}, {"arp": None}):
            self.assertIn("summary", OD.find(reads, "192.168.0.0/24"))


class ReservationsThatNoLongerMatch(unittest.TestCase):
    def test_a_reservation_used_by_the_wrong_device_is_flagged(self):
        """.13 is reserved for XMeye Camera .14's MAC but a different camera is answering there."""
        rows = OD.reservations(LEASES, devices=[
            {"ip": "192.168.0.13", "mac": "00:12:42:69:DB:CA", "name": "XMeye Camera .13"}])
        by_ip = {r["ip"]: r for r in rows}
        self.assertTrue(by_ip["192.168.0.13"]["mismatch"])
        self.assertEqual(by_ip["192.168.0.13"]["live_name"], "XMeye Camera .13")
        self.assertEqual(by_ip["192.168.0.13"]["comment"], "XMeye Camera .14")

    def test_the_phones_own_reservation_is_listed_with_its_name(self):
        rows = OD.reservations(LEASES, devices=[])
        admin = [r for r in rows if r["ip"] == "192.168.0.11"][0]
        self.assertEqual(admin["comment"], "Admin")
        self.assertEqual(admin["mac"], "E8:D5:2B:2D:45:1A")
        self.assertFalse(admin["mismatch"], "nothing is answering there, so nothing is wrong yet")

    def test_dynamic_leases_are_not_reservations(self):
        self.assertNotIn("192.168.0.29", [r["ip"] for r in OD.reservations(LEASES)])

    def test_sorted_by_address(self):
        self.assertEqual([r["ip"] for r in OD.reservations(LEASES)],
                         ["192.168.0.11", "192.168.0.13"])


if __name__ == "__main__":
    unittest.main()
