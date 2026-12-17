import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_ipintel as IP  # noqa: E402


class Verdict(unittest.TestCase):
    CTX = {"lan_cidr": "192.168.0.0/24", "this_ip": "192.168.0.70", "gateway": "192.168.0.1",
           "known_ips": {"192.168.0.28"}, "public_ip": "103.185.100.36"}

    def code(self, ip):
        return IP.verdict(ip, self.CTX)[0]

    def test_outside_attacker(self):
        self.assertEqual(self.code("154.82.93.249"), "outside")

    def test_this_pc(self):
        self.assertEqual(self.code("192.168.0.70"), "this_pc")

    def test_router(self):
        self.assertEqual(self.code("192.168.0.1"), "gateway")

    def test_known_device(self):
        self.assertEqual(self.code("192.168.0.28"), "known_device")

    def test_unknown_lan(self):
        self.assertEqual(self.code("192.168.0.55"), "lan")

    def test_own_wan_not_attacker(self):
        self.assertEqual(self.code("103.185.100.36"), "own_wan")

    def test_other_public_is_outside(self):
        self.assertEqual(self.code("8.8.8.8"), "outside")


class DataCentre(unittest.TestCase):
    def test_hosting_company_flagged(self):
        self.assertTrue(IP.looks_datacenter("Tcloudnet, Inc"))
        self.assertTrue(IP.looks_datacenter("OVH SAS"))
        self.assertTrue(IP.looks_datacenter("DigitalOcean, LLC"))

    def test_real_isp_not_flagged(self):
        self.assertFalse(IP.looks_datacenter("Bharti Airtel Ltd"))
        self.assertFalse(IP.looks_datacenter("Reliance Jio Infocomm"))


class PublicCheck(unittest.TestCase):
    def test_private_is_not_public(self):
        self.assertFalse(IP.is_public("192.168.0.5"))
        self.assertFalse(IP.is_public("10.0.0.1"))
        self.assertFalse(IP.is_public("127.0.0.1"))

    def test_public_is_public(self):
        self.assertTrue(IP.is_public("154.82.93.249"))

    def test_lookup_private_returns_none(self):
        self.assertIsNone(IP.lookup("192.168.0.5"))


if __name__ == "__main__":
    unittest.main()
