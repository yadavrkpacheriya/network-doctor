# -*- coding: utf-8 -*-
"""DHCP-full fix, router side (Rakesh, 27 + 30 Nov). The router only gets two plain commands (drop unbound
left-over leases, keep the lease short). Widening the pool is measured and done by the app itself (nd_dhcp, see
test_dhcp.py) - the old router script counted only dynamic leases, never saw reservations, and widened nothing."""
import unittest
import nd_alerts as AL
import nd_bandwidth as B


class RouterSide(unittest.TestCase):
    def test_dhcp_full_fix_is_two_safe_commands(self):
        r = AL.explain("The DHCP pool is almost full - new devices may get no address",
                       "warning", "192.168.0.70", "192.168.0.1")
        self.assertEqual(r["kind"], "dhcp_full")
        self.assertIn("dhcp_full", AL.AUTO_SAFE)
        fix = next(a for a in r["auto"] if a["where"] == "router")
        cmd = fix["cmd"]
        self.assertIn("lease remove [find where dynamic=yes and status!=bound]", cmd)   # clear left-overs first
        self.assertIn("lease-time=30m", cmd)                                            # short lease for phones
        # it must NOT pin every device as a reservation any more, and must not carry the blind grow script
        self.assertNotIn("make-static", cmd)
        self.assertNotIn("/ip pool set", cmd)
        self.assertIn("lease-time=1d", fix["undo"])

    def test_blind_grow_script_is_gone(self):
        self.assertFalse(hasattr(AL, "DHCP_GROW"))
        self.assertFalse(hasattr(AL, "DHCP_CURE"))

    def test_bandwidth_builder_still_guards_subnet(self):
        self.assertTrue(B.grow_pool_script("192.168.0.0/24"))
        self.assertEqual(B.grow_pool_script("192.168.0.0/25"), "")   # not a /24 -> no script


if __name__ == "__main__":
    unittest.main()
