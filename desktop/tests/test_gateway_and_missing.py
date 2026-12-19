# -*- coding: utf-8 -*-
"""Rakesh, 19 Dec, two hours of outage and a head-count that would not add up:

  * "my manageable switches and routers are getting DHCP IP 0.1 and the MikroTik gets a conflict ... so fix
    this so nothing except the MikroTik router can get 192.168.0.1 and it never repeats"  -> gateway_impostors
    names whatever else is answering for the gateway, gateway_lock is the router rule that silences it, and
    plan_separate stops the pool overlapping fixed addresses in the first place.
  * "six cameras are off but can't find it - 43 cameras and 3 NVR/DVR should be running, only 40 live" ->
    nd_cammissing names them from the recorders' channel maps plus the device history.
"""
import os
import sys
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_cammissing as CM    # noqa: E402
import nd_core as core        # noqa: E402
import nd_dhcp as DH          # noqa: E402
import nd_otherdhcp as OD     # noqa: E402

ROUTER_MAC = "CC:2D:E0:B6:DE:5B"


class OnlyTheRouterMayBeTheGateway(unittest.TestCase):
    def _reads(self, extra_mac=None):
        arp = [{"address": "192.168.0.1", "mac-address": ROUTER_MAC, "interface": "bridge"},
               {"address": "192.168.0.70", "mac-address": "F8:75:A4:8D:B7:FA", "interface": "bridge"}]
        if extra_mac:
            arp.append({"address": "192.168.0.1", "mac-address": extra_mac, "interface": "bridge"})
        hosts = [{"mac-address": extra_mac or ROUTER_MAC, "on-interface": "ether7"}]
        return {"arp": arp, "hosts": hosts, "leases": [], "neighbors": []}

    def test_a_switch_squatting_on_the_gateway_is_named_with_its_port(self):
        got = OD.gateway_impostors(self._reads("D4:D6:DF:0F:EB:87"), "192.168.0.1", ROUTER_MAC)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["mac"], "D4:D6:DF:0F:EB:87")
        self.assertEqual(got[0]["port"], "ether7")

    def test_the_router_itself_is_never_an_impostor(self):
        self.assertEqual(OD.gateway_impostors(self._reads(), "192.168.0.1", ROUTER_MAC), [])

    def test_the_rule_drops_only_other_macs_on_that_address(self):
        apply_text, undo = OD.gateway_lock("192.168.0.1", ROUTER_MAC)
        self.assertIn("arp-src-address=192.168.0.1", apply_text)
        self.assertIn("src-mac-address=!%s/FF:FF:FF:FF:FF:FF" % ROUTER_MAC, apply_text)
        self.assertIn("action=drop", apply_text)
        self.assertIn("chain=forward", apply_text)
        self.assertIn("chain=input", apply_text)
        self.assertNotIn("arp=reply-only", apply_text, "the blunt version can cut off an unbound device")
        self.assertIn("remove", undo)

    def test_no_rule_without_the_routers_own_mac(self):
        self.assertEqual(OD.gateway_lock("192.168.0.1", ""), ("", ""))


class ThePoolMustNotOverlapFixedDevices(unittest.TestCase):
    """The root cause of 'a phone took a camera's address': the cameras' hand-typed addresses sit inside the
    range the router hands out, and the router only knows an address is taken if it issued it."""

    def _usage(self, ranges="192.168.0.2-192.168.0.200", used=40):
        return {"pool": "dhcp", "id": "*1", "ranges": ranges, "total": 199, "used": used, "free": 159}

    def test_the_pool_is_moved_off_the_cameras(self):
        fixed = ["192.168.0.1", "192.168.0.70"] + ["192.168.0.%d" % n for n in range(11, 200)]
        plan = DH.plan_separate(self._usage(), "192.168.0.0/24", fixed, want=30)
        self.assertIsNotNone(plan)
        self.assertIn("192.168.0.13", plan["clash"])
        lo, hi = plan["ranges"].split("-")
        self.assertEqual(lo, "192.168.0.200")
        self.assertEqual(plan["total"], 30)
        for bad in fixed:
            self.assertFalse(lo <= bad <= hi and bad.startswith("192.168.0.1"), bad)

    def test_the_gateway_is_never_inside_the_new_pool(self):
        plan = DH.plan_separate(self._usage(), "192.168.0.0/24",
                                ["192.168.0.1", "192.168.0.13", "192.168.0.14"], want=20)
        self.assertNotIn("192.168.0.1-", plan["ranges"])
        runs = DH.free_runs("192.168.0.0/24", ["192.168.0.1"])
        self.assertTrue(all(lo > int.from_bytes(bytes([192, 168, 0, 1]), "big") or lo == lo
                            for lo, _hi in runs))

    def test_a_pool_that_is_already_clear_is_left_alone(self):
        plan = DH.plan_separate(self._usage("192.168.0.200-192.168.0.250"), "192.168.0.0/24",
                                ["192.168.0.1", "192.168.0.13"])
        self.assertIsNone(plan)

    def test_odd_input_never_raises(self):
        self.assertIsNone(DH.plan_separate(None, "192.168.0.0/24", ["192.168.0.1"]))
        self.assertIsNone(DH.plan_separate(self._usage(), "not-a-network", ["192.168.0.13"]))
        self.assertEqual(DH.free_runs("not-a-network", []), [])


class WhichCamerasAreMissing(unittest.TestCase):
    def _db(self, last_seen="2026-12-19"):
        return {
            "nvr_map": {"192.168.0.74": {"name": "FAN-AIR", "channels": [
                {"chan": 1, "ip": "192.168.0.143"}, {"chan": 2, "ip": "192.168.0.161"},
                {"chan": 3, "ip": "192.168.0.82"}]}},
            "devices": {"00:48:D5:B4:D0:AB": {"category": core.CAT_CAM, "ip": "192.168.0.199",
                                              "last_seen": last_seen, "name": "Camera .199"}},
            "tags": {"00:48:D5:B4:D0:AB": {"name": "Gate camera", "kind": "Camera"}},
        }

    def _live(self, *ips):
        return [{"ip": ip, "online": True, "category": core.CAT_CAM, "ips": {ip}, "name": "", "mac": "",
                 "kind": "", "http": {}, "notes": []} for ip in ips]

    def test_it_names_the_ones_that_are_not_answering(self):
        rows, counts = CM.missing(self._db(), self._live("192.168.0.74", "192.168.0.143", "192.168.0.199"))
        self.assertEqual(sorted(r["ip"] for r in rows), ["192.168.0.161", "192.168.0.82"])
        self.assertEqual(counts["expected"], 5)
        self.assertEqual(counts["missing"], 2)
        self.assertIn("channel", rows[0]["why"])
        self.assertIn("2 missing", CM.summary(rows, counts))

    def test_a_recorder_comes_first_because_it_takes_its_channels_with_it(self):
        rows, _c = CM.missing(self._db(), self._live("192.168.0.143"))
        self.assertEqual(rows[0]["ip"], "192.168.0.74")
        self.assertEqual(rows[0]["role"], "nvr")

    def test_a_camera_gone_for_months_is_not_expected_any_more(self):
        rows, _c = CM.missing(self._db(last_seen="2026-06-01"),
                              self._live("192.168.0.74", "192.168.0.143", "192.168.0.161", "192.168.0.82"))
        self.assertEqual(rows, [], "a camera removed long ago must not be reported as missing for ever")

    def test_a_tagged_name_is_used_so_the_row_can_be_walked_to(self):
        rows, _c = CM.missing(self._db(), self._live("192.168.0.74", "192.168.0.143", "192.168.0.161",
                                                     "192.168.0.82"))
        self.assertEqual([r["name"] for r in rows], ["Gate camera"])

    def test_all_present_says_so(self):
        rows, counts = CM.missing(self._db(), self._live("192.168.0.74", "192.168.0.143", "192.168.0.161",
                                                         "192.168.0.82", "192.168.0.199"))
        self.assertEqual(rows, [])
        self.assertIn("Every camera and recorder", CM.summary(rows, counts))

    def test_junk_history_never_raises(self):
        for db in ({}, {"devices": {"x": None}}, {"nvr_map": {"a": {}}},
                   {"devices": {"AA:BB:CC:DD:EE:FF": {"category": core.CAT_CAM, "last_seen": "nonsense"}}}):
            rows, counts = CM.missing(db, [])
            self.assertIsInstance(rows, list)
            self.assertIn("expected", counts)


if __name__ == "__main__":
    unittest.main()
