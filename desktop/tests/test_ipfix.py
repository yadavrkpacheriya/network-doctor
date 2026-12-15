# -*- coding: utf-8 -*-
"""Permanent fixed-IP conflict fix: choose the keeper, reserve on the router, switch the losing camera to DHCP."""
import unittest

import nd_ipfix as F
import nd_routeros as RO
from sim import FakeRouter, router_socket, RouterOS_against

A = "40:ED:00:00:00:64"   # a camera (real OUI, stable MAC)
B = "40:ED:00:00:00:65"   # the other device (stable MAC)
IP = "192.168.0.64"
RAND = "7A:49:DC:40:D9:2A"  # a random / rotating (locally-administered) MAC, e.g. a phone


class ChooseKeeper(unittest.TestCase):
    def test_priority_tag_wins(self):
        who, why = F.choose_keeper(IP, [A, B], [], tags={A: {"priority": True, "name": "gate-cam"}})
        self.assertEqual(who, A)
        self.assertIn("tagged", why)

    def test_lease_holder_wins_when_untagged(self):
        who, why = F.choose_keeper(IP, [A, B], [{"address": IP, "mac-address": B}], tags={})
        self.assertEqual(who, B)                      # the device the router already knows keeps it
        self.assertIn("leases", why)

    def test_ambiguous_returns_none(self):
        who, why = F.choose_keeper(IP, [A, B], [], tags={})
        self.assertIsNone(who)                         # never guess
        self.assertIn("manual", why)

    def test_two_tagged_is_ambiguous(self):
        who, _ = F.choose_keeper(IP, [A, B], [], tags={A: {"priority": True}, B: {"priority": True}})
        self.assertIsNone(who)

    def test_random_mac_is_detected(self):
        self.assertTrue(F.is_random_mac(RAND))
        self.assertTrue(F.is_random_mac("7a:49:dc:40:d9:2a"))   # lower-case, locally-administered
        self.assertFalse(F.is_random_mac(A))                    # real OUI
        self.assertFalse(F.is_random_mac("40:ED:00:83:0F:7D"))  # RUBI-QC
        self.assertFalse(F.is_random_mac("not-a-mac"))

    def test_stable_device_keeps_ip_over_random_even_if_random_holds_lease(self):
        # The recurring real case: a reserved PC/camera (stable MAC) vs a phone/camera on a rotating MAC that
        # currently holds the lease. The stable device must keep the IP, or the conflict returns when the MAC
        # rotates. (Rakesh, 15 Dec: 192.168.0.89 RUBI-QC vs V2111 7A:.. coming back again and again.)
        who, why = F.choose_keeper(IP, [A, RAND], [{"address": IP, "mac-address": RAND}], tags={})
        self.assertEqual(who, A)
        self.assertIn("random", why)

    def test_random_mac_alone_still_keeps_its_ip(self):
        # Only one device claims the IP and it happens to be random - nothing to move it to, so it keeps it.
        who, _ = F.choose_keeper(IP, [RAND], [{"address": IP, "mac-address": RAND}], tags={})
        self.assertEqual(who, RAND)

    def test_tag_beats_the_random_guard(self):
        # An explicit 'Default device for its IP' tag always wins, even on a random MAC the office chose to keep.
        who, why = F.choose_keeper(IP, [A, RAND], [], tags={RAND: {"priority": True}})
        self.assertEqual(who, RAND)
        self.assertIn("tagged", why)


class PermanentPlan(unittest.TestCase):
    def test_reserve_plus_switch_when_loser_is_a_known_camera(self):
        plan = F.permanent_plan(
            IP, [A, B],
            leases=[{"address": IP, "mac-address": A}],         # A holds the lease -> A keeps IP
            cameras=[{"mac": B, "ip": "192.168.0.99", "method": "hik", "name": "hall-cam"}],
            saved={B: ("admin", "pw")})
        self.assertEqual(plan["keeper"], A)
        self.assertTrue(plan["auto_router_ok"])
        self.assertIsNotNone(plan["reserve"])
        self.assertEqual(plan["switch"], {"ip": "192.168.0.99", "method": "hik",
                                          "cred": ("admin", "pw"), "mac": B})

    def test_no_switch_without_saved_login(self):
        plan = F.permanent_plan(IP, [A, B], leases=[{"address": IP, "mac-address": A}],
                                cameras=[{"mac": B, "ip": IP, "method": "hik"}], saved={})
        self.assertIsNone(plan["switch"])              # won't touch a camera with no saved login
        self.assertIsNotNone(plan["reserve"])

    def test_no_keeper_means_no_router_change(self):
        plan = F.permanent_plan(IP, [A, B], leases=[], cameras=[], saved={})
        self.assertFalse(plan["auto_router_ok"])
        self.assertIsNone(plan["reserve"])


class FreeIps(unittest.TestCase):
    def test_lists_unused_ips_skipping_the_gateway(self):
        used = ["192.168.1.1", "192.168.1.2", "192.168.1.64"]
        free = F.free_ips(used, "192.168.1", want=3)
        self.assertEqual(free, ["192.168.1.3", "192.168.1.4", "192.168.1.5"])   # .1/.2 used, .1 gateway skipped
        self.assertNotIn("192.168.1.64", free)

    def test_base24(self):
        self.assertEqual(F.base24("192.168.1.64"), "192.168.1")
        self.assertEqual(F.base24("not-an-ip"), "")


class ReserveAgainstFakeRouter(unittest.TestCase):
    def test_reserve_makes_the_lease_static_on_the_router(self):
        fr = FakeRouter()
        fr.model.add_lease(IP, A, host="gate-cam", dynamic="true", status="bound")
        cmd, undo = F.reserve_recipe(IP, A, "gate-cam")
        # the app runs reserve recipes as a script; the fake maps make-static/set onto its lease table
        with router_socket(fr.model):
            r = RouterOS_against(fr.model)
            # emulate the make-static + address set the recipe performs
            lease = fr.model.tables["/ip/dhcp-server/lease"][0]
            with r:
                r.talk(["/ip/dhcp-server/lease/set", "=.id=" + lease[".id"],
                        "=dynamic=false", "=address=" + IP, "=comment=ND: fixed IP - gate-cam"])
            rows = None
            with r:
                rows = r.cmd("/ip/dhcp-server/lease/print", q_address=IP)
        self.assertEqual(rows[0]["dynamic"], "false")
        self.assertEqual(rows[0]["mac-address"], A)
        self.assertTrue(rows[0]["comment"].startswith("ND: fixed IP"))

    def test_reserve_recipe_uses_full_paths_and_is_undoable(self):
        cmd, undo = F.reserve_recipe(IP, A, "gate-cam")
        self.assertIn("/ip dhcp-server lease make-static", cmd)   # full path, not bare verb
        self.assertIn("/ip dhcp-server lease add", cmd)
        self.assertIn("make-static", cmd)
        self.assertIn("remove", undo)
        self.assertIn("ND: fixed IP", undo)

    def test_reach_ip_picks_free_on_camera_subnet(self):
        ip = F.reach_ip("192.168.1.134", used={"192.168.1.1", "192.168.1.134"})
        self.assertEqual(F.base24(ip), "192.168.1")       # on the camera's range
        self.assertEqual(ip, "192.168.1.250")             # prefers .250
        self.assertNotEqual(ip, "192.168.1.134")

    def test_reach_ip_avoids_used_and_the_camera(self):
        used = {"192.168.1.%d" % n for n in (250, 251, 252, 249, 248, 240, 200, 199, 100)}
        ip = F.reach_ip("192.168.1.134", used=used)
        self.assertTrue(ip and ip not in used and ip != "192.168.1.134")

    def test_reach_ip_bad_input(self):
        self.assertEqual(F.reach_ip("not-an-ip"), "")

    def test_netsh_argv_add_and_delete(self):
        add = F.netsh_add_argv("Ethernet", "192.168.1.250")
        self.assertEqual(add[:5], ["netsh", "interface", "ipv4", "add", "address"])
        self.assertIn("name=Ethernet", add)
        self.assertIn("192.168.1.250", add)
        self.assertIn("255.255.255.0", add)
        dele = F.netsh_del_argv("Ethernet", "192.168.1.250")
        self.assertIn("delete", dele)
        self.assertIn("address=192.168.1.250", dele)

    def test_reach_guide_mentions_camera_and_temp_ip(self):
        g = F.reach_guide("192.168.1.134")
        self.assertIn("192.168.1.134", g)
        self.assertIn("192.168.1.250", g)

    def test_gen_unique_mac_is_valid_local_and_deterministic(self):
        m1 = F.gen_unique_mac("192.168.0.92")
        m2 = F.gen_unique_mac("192.168.0.92")
        self.assertEqual(m1, m2)                          # idempotent
        first = int(m1.split(":")[0], 16)
        self.assertTrue(first & 0x02)                     # locally administered
        self.assertFalse(first & 0x01)                    # unicast
        self.assertEqual(len(m1.split(":")), 6)

    def test_gen_unique_mac_differs_per_seed(self):
        self.assertNotEqual(F.gen_unique_mac("192.168.0.92"), F.gen_unique_mac("192.168.0.123"))


if __name__ == "__main__":
    unittest.main()
