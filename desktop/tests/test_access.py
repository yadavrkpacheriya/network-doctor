"""WiFi/LAN access guard: reply-only ARP detection, pool health, reversible fix, whitelist - no router needed."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_access as A  # noqa: E402


def test_find_blockers_only_lan_reply_only():
    ifaces = [{"name": "bridge", "type": "bridge", "arp": "reply-only", ".id": "*1"},
              {"name": "ether1-wan", "type": "ether", "arp": "reply-only", ".id": "*2"},  # still LAN-kind -> counts
              {"name": "wlan1", "type": "wlan", "arp": "enabled", ".id": "*3"},
              {"name": "pppoe-out1", "type": "pppoe-out", "arp": "reply-only", ".id": "*4"}]  # WAN -> ignored
    b = A.find_blockers(ifaces)
    names = {x["name"] for x in b}
    assert "bridge" in names and "pppoe-out1" not in names and "wlan1" not in names


def test_pool_health_counts_only_addresses_inside_the_pool():
    """Measured like the router behaves (30 Nov): bound leases + reservations INSIDE the pool range."""
    pool = [{"name": "p", "ranges": "192.168.0.100-192.168.0.149"}]                    # 50 addresses
    leases = [{"address": f"192.168.0.{100 + i}", "dynamic": "true", "status": "bound"} for i in range(46)] + \
             [{"address": "192.168.0.146", "dynamic": "false", "status": "waiting"},     # reserved, PC is off
              {"address": "192.168.0.147", "dynamic": "false", "status": "bound"}]
    h = A.pool_health(leases, pool)
    assert h["static"] == 2 and h["dynamic"] == 46 and h["free"] == 2 and h["tight"] is True
    ok = A.pool_health([{"address": "192.168.0.100", "dynamic": "true", "status": "bound"}],
                       [{"name": "p", "ranges": "192.168.0.100-192.168.0.200"}])
    assert ok["tight"] is False


def test_pool_health_offline_reservations_outside_the_pool_are_not_trouble():
    """The false alarm that fired every hour: cameras reserved OUTSIDE the pool and switched-off reserved PCs
    (status 'waiting') were counted as used / as 'devices waiting for an address'."""
    pool = [{"name": "p", "ranges": "192.168.0.102-192.168.0.251"}]                    # 150 addresses
    cams = [{"address": f"192.168.0.{26 + i}", "dynamic": "false", "status": "waiting"} for i in range(60)]
    phones = [{"address": f"192.168.0.{102 + i}", "dynamic": "true", "status": "bound"} for i in range(40)]
    h = A.pool_health(cams + phones, pool)
    assert h["used"] == 40 and h["free"] == 110 and h["tight"] is False


def test_assess_prefers_arp_block_then_pool():
    a = A.assess([{"name": "bridge", "id": "*1", "arp": "reply-only"}], {"tight": True})
    assert a["kind"] == "arp_block"
    a2 = A.assess([], {"tight": True, "used": 50, "waiting": 3})
    assert a2["kind"] == "dhcp_full"
    assert A.assess([], {"tight": False}) is None


class _Client:
    def __init__(self):
        self.calls = []
        self.ifaces = [{"name": "bridge", "type": "bridge", "arp": "reply-only", ".id": "*1"}]

    def cmd(self, path, **kw):
        if path == "/interface/print":
            return self.ifaces
        if path == "/ip/dhcp-server/lease/print":
            return [{"dynamic": "true", "status": "bound"}]
        if path == "/ip/pool/print":
            return [{"ranges": "192.168.0.100-192.168.0.200"}]
        return []

    def talk(self, words, check=True):
        self.calls.append(words)
        return []


def test_read_then_apply_then_undo_roundtrip():
    c = _Client()
    info, alert = A.read(c)
    assert alert and alert["kind"] == "arp_block" and info["blockers"][0]["name"] == "bridge"
    undo = A.apply_fix(c, info["blockers"])
    assert ["/interface/set", "=.id=*1", "=arp=enabled"] in c.calls
    assert undo == [{"id": "*1", "arp": "reply-only"}]
    A.undo_fix(c, undo)
    assert ["/interface/set", "=.id=*1", "=arp=reply-only"] in c.calls


def test_read_survives_router_without_sections():
    class Boom:
        def cmd(self, *a, **k):
            raise RuntimeError("no")
    info, alert = A.read(Boom())
    assert info["blockers"] == [] and alert is None


def test_whitelist_add_norm_remove():
    wl = A.add_to_whitelist([], "AA-BB-CC-DD-EE-FF", "Boss laptop")
    assert A.is_whitelisted(wl, "aa:bb:cc:dd:ee:ff")
    wl = A.add_to_whitelist(wl, "aa:bb:cc:dd:ee:ff")   # idempotent
    assert len(wl) == 1
    wl = A.remove_from_whitelist(wl, "AA:BB:CC:DD:EE:FF")
    assert not A.is_whitelisted(wl, "aa:bb:cc:dd:ee:ff")
