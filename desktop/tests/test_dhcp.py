# -*- coding: utf-8 -*-
"""nd_dhcp: honest pool accounting + the widen plan, on the shapes the office router really returned
(pool 192.168.0.2-192.168.0.100, ~107 devices, reservations made by the old 'permanent fix')."""
import sys
import types
import unittest
import nd_dhcp as DH


def _office():
    pools = [{".id": "*1", "name": "dhcp_pool0", "ranges": "192.168.0.2-192.168.0.100"}]
    servers = [{".id": "*1", "name": "dhcp1", "address-pool": "dhcp_pool0", "lease-time": "30m", "disabled": "false"}]
    leases = []
    for i in range(2, 62):          # 60 fixed devices the old fix made static, some switched off right now
        leases.append({".id": f"*{i:X}", "address": f"192.168.0.{i}", "dynamic": "false",
                       "status": "bound" if i % 5 else "waiting", "comment": DH.ND_COMMENT, "last-seen": "3h"})
    for i in range(62, 96):         # 34 phones / laptops on dynamic leases
        leases.append({".id": f"*{i:X}", "address": f"192.168.0.{i}", "dynamic": "true", "status": "bound"})
    return pools, leases, servers


def test_usage_counts_reservations_the_old_script_ignored():
    pools, leases, servers = _office()
    u = DH.usage(pools, leases, servers)
    assert u["total"] == 99 and u["static"] == 60 and u["dynamic"] == 34
    assert u["used"] == 94 and u["free"] == 5            # the old grow script saw 99 - 34 = 65 "free" here
    assert u["pool"] == "dhcp_pool0" and u["id"] == "*1" and u["lease_time"] == "30m"


def test_plan_widens_by_twenty_above_the_range():
    pools, leases, servers = _office()
    plan = DH.plan_grow(DH.usage(pools, leases, servers), "192.168.0.0/24", avoid={"192.168.0.1"})
    assert plan["ranges"] == "192.168.0.2-192.168.0.120" and plan["added"] == 20
    assert plan["old"] == "192.168.0.2-192.168.0.100" and plan["pool"] == "dhcp_pool0"


def test_plan_steps_around_devices_on_fixed_addresses():
    pools, leases, servers = _office()
    u = DH.usage(pools, leases, servers)
    plan = DH.plan_grow(u, "192.168.0.0/24", avoid={"192.168.0.1", "192.168.0.105", "192.168.0.110"})
    got = DH.parse_ranges(plan["ranges"])
    ips = {a for lo, hi in got for a in range(lo, hi + 1)}
    assert DH._ip("192.168.0.105") not in ips and DH._ip("192.168.0.110") not in ips
    assert plan["added"] == 20 and len(ips) == 119


def test_no_plan_when_there_is_room():
    u = DH.usage([{".id": "*1", "name": "p", "ranges": "192.168.0.2-192.168.0.200"}],
                 [{"address": "192.168.0.5", "dynamic": "true", "status": "bound"}])
    assert u["free"] == 198 and DH.plan_grow(u, "192.168.0.0/24") is None


def test_plan_reports_exhausted_instead_of_guessing():
    pools = [{".id": "*1", "name": "p", "ranges": "192.168.0.2-192.168.0.254"}]
    leases = [{"address": f"192.168.0.{i}", "dynamic": "true", "status": "bound"} for i in range(2, 250)]
    plan = DH.plan_grow(DH.usage(pools, leases), "192.168.0.0/24", avoid={"192.168.0.1"})
    assert plan["exhausted"] is True and "ranges" not in plan


def test_plan_grows_downwards_when_the_top_is_reached():
    pools = [{".id": "*1", "name": "p", "ranges": "192.168.0.102-192.168.0.254"}]
    leases = [{"address": f"192.168.0.{i}", "dynamic": "true", "status": "bound"} for i in range(102, 250)]
    plan = DH.plan_grow(DH.usage(pools, leases), "192.168.0.0/24", avoid={"192.168.0.1"})
    assert plan["ranges"] == "192.168.0.82-192.168.0.254" and plan["added"] == 20


def test_plan_refuses_odd_networks_and_bad_input():
    u = {"free": 0, "ranges": "10.0.0.2-10.0.0.50", "pool": "p", "id": "*1"}
    assert DH.plan_grow(u, "10.0.0.0/8") is None            # never widen a pool across a huge network
    assert DH.plan_grow(u, "not a network") is None
    assert DH.plan_grow(None, "192.168.0.0/24") is None


def test_reclaim_only_unbound_and_long_gone_app_reservations():
    leases = [
        {".id": "*A", "address": "192.168.0.10", "dynamic": "true", "status": "waiting"},      # left-over -> go
        {".id": "*B", "address": "192.168.0.11", "dynamic": "true", "status": "bound"},        # in use -> stay
        {".id": "*C", "address": "192.168.0.12", "dynamic": "false", "status": "waiting",
         "comment": DH.ND_COMMENT, "last-seen": "3w2d"},                                       # visitor, gone -> go
        {".id": "*D", "address": "192.168.0.13", "dynamic": "false", "status": "waiting",
         "comment": DH.ND_COMMENT, "last-seen": "never"},                                      # unknown -> stay
        {".id": "*E", "address": "192.168.0.14", "dynamic": "false", "status": "waiting",
         "comment": "Rakesh PC", "last-seen": "5w"},                                           # not ours -> stay
        {".id": "*F", "address": "192.168.0.15", "dynamic": "false", "status": "bound",
         "comment": DH.ND_COMMENT, "last-seen": "4w"},                                         # online -> stay
    ]
    assert DH.reclaimable(leases) == ["*A", "*C"]


def test_router_durations():
    assert DH.ros_seconds("2w3d4h5m6s") == 2 * 604800 + 3 * 86400 + 4 * 3600 + 5 * 60 + 6
    assert DH.ros_seconds("1d02:03:04") == 86400 + 2 * 3600 + 3 * 60 + 4
    assert DH.ros_seconds("00:10:00") == 600
    assert DH.ros_seconds("never") is None and DH.ros_seconds("") is None


def test_ranges_roundtrip_and_disabled_or_static_only_servers():
    assert DH.fmt_ranges(DH.parse_ranges("192.168.0.5,192.168.0.10-192.168.0.12,192.168.0.13-192.168.0.20")) == \
        "192.168.0.5,192.168.0.10-192.168.0.20"
    pools = [{"name": "old", "ranges": "10.0.0.2-10.0.0.9"}, {"name": "lan", "ranges": "192.168.0.2-192.168.0.100"}]
    servers = [{"address-pool": "old", "disabled": "true"}, {"address-pool": "lan", "disabled": "false"}]
    assert DH.pick_pool(pools, servers)["name"] == "lan"
    assert DH.pick_pool(pools, [{"address-pool": "static-only"}])["name"] == "old"


class _Router:
    """A stand-in for the RouterOS API client: answers the three prints and applies remove / pool set."""
    def __init__(self, pools, leases, servers):
        self.pools, self.leases, self.servers, self.sent = pools, leases, servers, []

    def cmd(self, path, **kw):
        return {"/ip/pool/print": self.pools, "/ip/dhcp-server/lease/print": self.leases,
                "/ip/dhcp-server/print": self.servers}[path]

    def talk(self, words, check=True):
        self.sent.append(words)
        if words[0] == "/ip/dhcp-server/lease/remove":
            lid = words[1].split("=", 2)[2]
            self.leases = [l for l in self.leases if l.get(".id") != lid]
        elif words[0] == "/ip/pool/set":
            for p in self.pools:
                if "=.id=" + p[".id"] in words:
                    p["ranges"] = next(w for w in words if w.startswith("=ranges="))[len("=ranges="):]


def _heal(router, change=True):
    """Run the app's own heal logic (NetworkDoctor.App._dhcp_heal) without a window, when Tk is available."""
    try:
        import NetworkDoctor as ND
    except ImportError as e:                # no Tk on this machine
        raise unittest.SkipTest(str(e))
    calls = []
    fake = types.SimpleNamespace(
        gw="192.168.0.1", devices=[{"ip": "192.168.0.105", "online": True}],
        q=types.SimpleNamespace(put=lambda item: calls.append(item)),
        _settings=lambda: {"reserved_ips": ["192.168.0.70"]},
        _lan_subnet=lambda: "192.168.0.0/24")
    fake._dhcp_avoid = lambda leases: ND.App._dhcp_avoid(fake, leases)
    return ND.App._dhcp_heal(fake, router, change), calls


def test_app_heal_widens_the_real_office_pool_and_skips_the_fixed_device():
    pools, leases, servers = _office()
    r = _Router(pools, leases, servers)
    u, calls = _heal(r)
    assert r.pools[0]["ranges"] == "192.168.0.2-192.168.0.104,192.168.0.106-192.168.0.121"   # .105 is a recorder
    assert u["free"] == 25 and u["grew"]["added"] == 20 and len(calls) == 1
    assert ["/ip/pool/set", "=.id=*1", "=ranges=192.168.0.2-192.168.0.104,192.168.0.106-192.168.0.121"] in r.sent


def test_app_heal_reclaims_first_and_then_does_not_widen():
    pools, leases, servers = _office()
    for l in leases[:25]:                       # 25 app-made reservations for devices gone 3 weeks
        l["status"], l["last-seen"] = "waiting", "3w"
    r = _Router(pools, leases, servers)
    u, calls = _heal(r)
    assert u["reclaimed"] == 25 and u["free"] == 30 and "grew" not in u
    assert r.pools[0]["ranges"] == "192.168.0.2-192.168.0.100" and not calls


def test_app_heal_changes_nothing_when_switched_off_or_roomy():
    pools, leases, servers = _office()
    r = _Router(pools, leases, servers)
    u, _ = _heal(r, change=False)
    assert u["free"] == 5 and r.sent == []
    roomy = _Router([{".id": "*1", "name": "p", "ranges": "192.168.0.2-192.168.0.200"}], leases, [])
    u, _ = _heal(roomy)
    assert u["free"] >= DH.MIN_FREE and roomy.sent == []


def load_tests(loader, tests, pattern):
    """The CI runs `unittest discover`, which ignores plain test functions - hand them over here."""
    mod = sys.modules[__name__]
    suite = unittest.TestSuite()
    for name in sorted(dir(mod)):
        if name.startswith("test_") and callable(getattr(mod, name)):
            suite.addTest(unittest.FunctionTestCase(getattr(mod, name), description=name))
    return suite
