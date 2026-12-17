import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_ipmap as IM  # noqa: E402


class FakeApp:
    net = "192.168.0.0/24"
    gw = "192.168.0.1"
    lip = "192.168.0.70"
    db = {"bindings": {"x": {"ip": "192.168.0.50"}}}
    devices = [
        {"ip": "192.168.0.28", "mac": "AA:BB:CC:00:00:28", "name": "CAM-GATE", "vendor": "CP Plus",
         "category": "Camera", "last_seen": "today"},
        {"ip": "192.168.0.70", "mac": "F8:75:A4:8D:B7:FA", "name": "RAKESH-IT", "vendor": "Dell",
         "category": "Computer"},
        {"ip": None, "stale_ips": ["192.168.0.133"], "mac": "DD:EE:FF:00:00:01", "name": "OLD-CAM",
         "category": "Camera"},
    ]


class BuildRows(unittest.TestCase):
    def setUp(self):
        self.rows, self.net = IM.build_rows(FakeApp())
        self.by_ip = {r["ip"]: r for r in self.rows}

    def test_full_range(self):
        self.assertEqual(self.net, "192.168.0.0/24")
        self.assertEqual(len(self.rows), 254)   # .1 .. .254

    def test_gateway_marked(self):
        self.assertEqual(self.by_ip["192.168.0.1"]["status"], "gateway")

    def test_this_pc_marked(self):
        self.assertEqual(self.by_ip["192.168.0.70"]["status"], "this_pc")
        self.assertEqual(self.by_ip["192.168.0.70"]["name"], "RAKESH-IT")

    def test_used_device(self):
        r = self.by_ip["192.168.0.28"]
        self.assertEqual(r["status"], "used")
        self.assertEqual(r["name"], "CAM-GATE")
        self.assertEqual(r["type"], "Camera")

    def test_reserved(self):
        self.assertEqual(self.by_ip["192.168.0.50"]["status"], "reserved")

    def test_stale_counts_as_used(self):
        self.assertEqual(self.by_ip["192.168.0.133"]["status"], "used")

    def test_free(self):
        self.assertEqual(self.by_ip["192.168.0.99"]["status"], "free")

    def test_summary(self):
        s = IM.summary(self.rows)
        self.assertEqual(s["total"], 254)
        self.assertEqual(s["used"], 4)      # gateway + this_pc + cam + stale-cam
        self.assertEqual(s["reserved"], 1)
        self.assertEqual(s["free"], 249)

    def test_export_has_all_columns(self):
        exp = IM.export_rows_for_excel(self.rows)
        self.assertEqual(len(exp), 254)
        for k, _h, _w in IM.COLUMNS:
            self.assertIn(k, exp[0])
        self.assertNotIn("_dev", exp[0])    # private key must not leak into the sheet


if __name__ == "__main__":
    unittest.main()
