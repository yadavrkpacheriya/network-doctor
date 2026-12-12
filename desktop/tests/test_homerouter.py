"""Phase A consumer-router support (Rakesh, 12 Dec): read-only identity + WAN IP + CGNAT for a plain home/fiber
router (BSNL, Sharp, TP-Link...) with no manageable API, using UPnP only. Logic is tested offline here; the live
UPnP/SOAP calls are exercised against the real router on the user's machine."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_homerouter as HR  # noqa: E402


class Identify(unittest.TestCase):
    def test_pulls_brand_model_firmware_from_ssdp(self):
        ssdp = {"192.168.1.1": {"manufacturer": "Sharp", "modelName": "AN-FTTH Fiber",
                                "friendlyName": "Sharp WiFi Router",
                                "server": "Linux/3.4 UPnP/1.0 Sharp/2.1",
                                "location": "http://192.168.1.1:5000/rootDesc.xml", "st": []}}
        info = HR.identify_from_ssdp(ssdp, "192.168.1.1")
        self.assertEqual(info["brand"], "Sharp")
        self.assertEqual(info["model"], "AN-FTTH Fiber")
        self.assertEqual(info["firmware"], "Sharp/2.1")

    def test_gateway_without_upnp_returns_empty(self):
        self.assertEqual(HR.identify_from_ssdp({"192.168.1.1": {}}, "192.168.0.9"), {})


class Cgnat(unittest.TestCase):
    def test_shared_cgnat_space_is_cgnat(self):
        self.assertTrue(HR.is_cgnat("100.70.1.2", "49.36.1.1"))      # 100.64/10 carrier-grade NAT
        self.assertTrue(HR.is_cgnat("10.12.0.3", ""))               # private WAN = behind NAT
        self.assertTrue(HR.is_cgnat("192.168.100.2", ""))

    def test_router_wan_differs_from_public_is_cgnat(self):
        self.assertTrue(HR.is_cgnat("49.36.1.1", "49.36.9.9"))      # router vs world disagree -> NAT between

    def test_matching_public_ip_is_not_cgnat(self):
        self.assertFalse(HR.is_cgnat("49.36.1.1", "49.36.1.1"))

    def test_unknown_when_no_router_wan(self):
        self.assertIsNone(HR.is_cgnat("", "49.36.1.1"))


class Report(unittest.TestCase):
    def test_report_shape_without_location(self):
        ssdp = {"192.168.1.1": {"manufacturer": "Sharp", "modelName": "AN-FTTH", "friendlyName": "",
                                "server": "", "location": "", "st": []}}
        r = HR.router_report(ssdp, "192.168.1.1", public_ip="49.36.1.1")
        self.assertEqual(r["brand"], "Sharp")
        self.assertEqual(r["gateway"], "192.168.1.1")
        self.assertEqual(r["router_wan_ip"], "")        # no UPnP location -> no WAN query
        self.assertIsNone(r["cgnat"])                   # can't tell without the router's WAN IP


if __name__ == "__main__":
    unittest.main()
