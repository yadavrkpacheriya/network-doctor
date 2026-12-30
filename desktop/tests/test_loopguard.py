import unittest
import nd_loopguard as LG


def _offer(mac="D4:BA:FA:39:97:1D", ip="192.168.0.40"):
    return {"topics": "dhcp,warning", "message": f"dhcp1 offering lease {ip} for {mac}"}


def _ack(mac="D4:BA:FA:39:97:1D", ip="192.168.0.40"):
    return {"topics": "dhcp,info", "message": f"dhcp1 assigned {ip} to {mac}"}


class FakeRouter:
    """Minimal RouterOS double: tracks /ip/dhcp-server/lease/* and /ip/arp/* state."""
    def __init__(self, leases=None, arps=None):
        self.leases = list(leases or [])
        self.arps = list(arps or [])
        self.calls = []

    def cmd(self, path, **kw):
        self.calls.append((path, kw))
        if path == "/ip/dhcp-server/lease/print": return list(self.leases)
        if path == "/ip/dhcp-server/lease/remove":
            self.leases = [l for l in self.leases if l.get(".id") != kw.get(".id")]
            return []
        if path == "/ip/arp/print": return list(self.arps)
        if path == "/ip/arp/remove":
            self.arps = [a for a in self.arps if a.get(".id") != kw.get(".id")]
            return []
        if path == "/log/print": return []
        return []


class DetectCheck(unittest.TestCase):

    def test_a_single_offer_is_not_a_loop(self):
        res = LG.parse_dhcp_log([_offer(), _ack()])
        self.assertEqual(1, len(res))
        self.assertFalse(res[0]["is_loop"])

    def test_many_offers_with_no_acks_is_a_loop(self):
        log = [_offer() for _ in range(LG.LOOP_THRESHOLD + 5)]
        res = LG.parse_dhcp_log(log)
        self.assertTrue(res[0]["is_loop"])
        self.assertEqual("D4:BA:FA:39:97:1D", res[0]["mac"])
        self.assertEqual("192.168.0.40", res[0]["ip"])

    def test_many_offers_WITH_matching_acks_is_not_a_loop(self):
        log = [_offer() for _ in range(LG.LOOP_THRESHOLD + 5)] + [_ack() for _ in range(LG.LOOP_THRESHOLD + 5)]
        res = LG.parse_dhcp_log(log)
        self.assertFalse(res[0]["is_loop"])

    def test_non_dhcp_lines_are_ignored(self):
        log = [{"topics": "info", "message": "dhcp1 offering lease 10.0.0.1 for aa:bb:cc:dd:ee:ff"} for _ in range(50)]
        self.assertEqual([], LG.parse_dhcp_log(log))

    def test_multiple_devices_are_reported_separately(self):
        log = []
        for _ in range(LG.LOOP_THRESHOLD + 2):
            log.append(_offer(mac="AA:BB:CC:00:00:01", ip="192.168.0.5"))
        for _ in range(5):
            log.append(_offer(mac="AA:BB:CC:00:00:02", ip="192.168.0.6"))
        res = LG.parse_dhcp_log(log)
        self.assertEqual(2, len(res))
        looped = [r for r in res if r["is_loop"]]
        self.assertEqual(1, len(looped))
        self.assertEqual("AA:BB:CC:00:00:01", looped[0]["mac"])


class FixCheck(unittest.TestCase):

    def test_fix_removes_static_reservation_and_arp_for_the_mac(self):
        r = FakeRouter(
            leases=[{".id": "L1", "mac-address": "D4:BA:FA:39:97:1D", "address": "192.168.0.40",
                     "dynamic": "false", "comment": "ND: auto-reserved"}],
            arps=[{".id": "A1", "mac-address": "D4:BA:FA:39:97:1D", "address": "192.168.0.40"}],
        )
        out = LG.fix_dhcp_loop(r, "D4:BA:FA:39:97:1D", "192.168.0.40")
        self.assertTrue(out["ok"])
        self.assertEqual(1, out["removed"]["static"])
        self.assertEqual(1, out["removed"]["arp"])
        self.assertEqual([], r.leases)
        self.assertEqual([], r.arps)

    def test_fix_removes_dynamic_lease_for_the_mac(self):
        r = FakeRouter(
            leases=[{".id": "L1", "mac-address": "D4:BA:FA:39:97:1D", "address": "192.168.0.40",
                     "dynamic": "true"}],
            arps=[],
        )
        out = LG.fix_dhcp_loop(r, "D4:BA:FA:39:97:1D")
        self.assertEqual(1, out["removed"]["leases"])
        self.assertEqual(0, out["removed"]["static"])

    def test_fix_does_nothing_for_an_unrelated_mac(self):
        r = FakeRouter(
            leases=[{".id": "L1", "mac-address": "11:22:33:44:55:66", "address": "192.168.0.99",
                     "dynamic": "true"}],
            arps=[{".id": "A1", "mac-address": "11:22:33:44:55:66", "address": "192.168.0.99"}],
        )
        out = LG.fix_dhcp_loop(r, "D4:BA:FA:39:97:1D")
        self.assertFalse(out["ok"])
        self.assertEqual(1, len(r.leases))
        self.assertEqual(1, len(r.arps))

    def test_fix_requires_a_mac(self):
        r = FakeRouter()
        self.assertFalse(LG.fix_dhcp_loop(r, "")["ok"])


class FakeFirewallRouter(FakeRouter):
    def __init__(self):
        super().__init__()
        self.filters = []
        self.next_id = 1

    def cmd(self, path, **kw):
        if path == "/ip/firewall/filter/print": return list(self.filters)
        if path == "/ip/firewall/filter/add":
            rule = dict(kw); rule[".id"] = f"*{self.next_id}"; self.next_id += 1
            self.filters.append(rule); return [rule]
        if path == "/ip/firewall/filter/remove":
            rid = kw.get(".id")
            self.filters = [f for f in self.filters if f.get(".id") != rid]; return []
        return super().cmd(path, **kw)


class BlockLoopCheck(unittest.TestCase):

    def test_block_adds_a_firewall_drop_rule_with_the_right_comment(self):
        r = FakeFirewallRouter()
        out = LG.block_loop_device(r, "D4:BA:FA:39:97:1D")
        self.assertTrue(out["ok"])
        self.assertEqual(1, len(r.filters))
        self.assertEqual("drop", r.filters[0]["action"])
        self.assertEqual("D4:BA:FA:39:97:1D", r.filters[0]["src_mac_address"])
        self.assertTrue(r.filters[0]["comment"].startswith("ND: loop-block"))

    def test_block_is_idempotent(self):
        r = FakeFirewallRouter()
        LG.block_loop_device(r, "D4:BA:FA:39:97:1D")
        LG.block_loop_device(r, "d4-ba-fa-39-97-1d")  # same mac, different format
        self.assertEqual(1, len(r.filters))

    def test_bad_mac_is_rejected(self):
        r = FakeFirewallRouter()
        self.assertFalse(LG.block_loop_device(r, "not-a-mac")["ok"])
        self.assertFalse(LG.block_loop_device(r, "")["ok"])

    def test_unblock_removes_only_the_matching_rule(self):
        r = FakeFirewallRouter()
        LG.block_loop_device(r, "AA:BB:CC:00:00:01")
        LG.block_loop_device(r, "AA:BB:CC:00:00:02")
        self.assertEqual(2, len(r.filters))
        out = LG.unblock_loop_device(r, "AA:BB:CC:00:00:01")
        self.assertEqual(1, out["removed"])
        self.assertEqual(1, len(r.filters))
        self.assertEqual("AA:BB:CC:00:00:02", r.filters[0]["src_mac_address"])

    def test_list_returns_every_current_block(self):
        r = FakeFirewallRouter()
        LG.block_loop_device(r, "AA:BB:CC:00:00:01")
        LG.block_loop_device(r, "AA:BB:CC:00:00:02")
        blocks = LG.list_loop_blocks(r)
        self.assertEqual(2, len(blocks))
        macs = {b["mac"] for b in blocks}
        self.assertEqual({"AA:BB:CC:00:00:01", "AA:BB:CC:00:00:02"}, macs)


class ResetAllCheck(unittest.TestCase):

    def test_reset_all_arp_keeps_static_by_default(self):
        r = FakeRouter(arps=[
            {".id": "A1", "mac-address": "aa:...", "dynamic": "true"},
            {".id": "A2", "mac-address": "bb:...", "dynamic": "true"},
            {".id": "A3", "mac-address": "cc:...", "dynamic": "false"},
        ])
        out = LG.reset_all_arp(r)
        self.assertEqual(2, out["removed"])
        self.assertEqual(1, len(r.arps))
        self.assertEqual("A3", r.arps[0][".id"])

    def test_reset_all_arp_can_also_remove_static(self):
        r = FakeRouter(arps=[
            {".id": "A1", "mac-address": "aa:...", "dynamic": "true"},
            {".id": "A3", "mac-address": "cc:...", "dynamic": "false"},
        ])
        out = LG.reset_all_arp(r, keep_static=False)
        self.assertEqual(2, out["removed"])
        self.assertEqual(0, len(r.arps))

    def test_reset_all_leases_keeps_static(self):
        r = FakeRouter(leases=[
            {".id": "L1", "dynamic": "true"},
            {".id": "L2", "dynamic": "true"},
            {".id": "L3", "dynamic": "false", "comment": "ND: auto-reserved"},
        ])
        out = LG.reset_all_dhcp_leases(r)
        self.assertEqual(2, out["removed"])
        self.assertEqual(1, len(r.leases))


if __name__ == "__main__":
    unittest.main()
