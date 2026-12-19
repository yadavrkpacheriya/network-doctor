"""nd_dhcp.py - honest DHCP pool accounting and a safe plan to widen the pool (pure logic, no router I/O).

Why this exists (Rakesh, 30 Nov: "dhcp pool is still making issues"). The real data from his router and from the
app's own history showed a loop that could never end:

  * The office pool was 192.168.0.2-192.168.0.100 = 99 addresses for ~107 devices: it really was too small.
  * The "permanent fix" made every fixed device's lease static. The old grow script then counted ONLY dynamic
    leases as used, saw plenty of "free" addresses, and never widened the pool (it ran 88 times and changed
    nothing).
  * The detector counted EVERY lease row (and treated any offline reservation, status "waiting", as trouble), so
    it raised "pool almost full" again every hour.

So here the pool is measured the way the router actually behaves: an address inside the pool range is taken when
a lease is bound/offered on it OR when it is reserved (static) for some device - online or not. And the grow plan
is worked out in Python from the live pool/lease rows and applied as one literal `/ip pool set ... ranges=...`
command, instead of string-slicing IP addresses inside a RouterOS script that cannot be tested.
"""
from __future__ import annotations

import ipaddress
import re

MIN_FREE = 20           # heal (reclaim, then widen) when fewer than this many pool addresses are free
STEP = 20               # addresses added per widening ("add 20 more")
WARN_FREE = 5           # only alert when the pool is still this tight after healing
ND_COMMENT = "ND: reserved fixed device"     # reservations the app itself created
STALE_DAYS = 14         # an app-made reservation not seen for this long is released


def _ip(text):
    try:
        if isinstance(text, int) and not isinstance(text, bool):
            return int(ipaddress.IPv4Address(text))       # already an address as a number
        return int(ipaddress.IPv4Address(str(text).strip()))
    except Exception:  # noqa: BLE001
        return None


def _s(n):
    return str(ipaddress.IPv4Address(n))


def _true(v):
    return str(v).strip().lower() in ("true", "yes", "1")


def merge(ranges):
    """Sort and join touching/overlapping (lo, hi) ranges."""
    out = []
    for lo, hi in sorted(ranges):
        if out and lo <= out[-1][1] + 1:
            out[-1] = (out[-1][0], max(out[-1][1], hi))
        else:
            out.append((lo, hi))
    return out


def parse_ranges(text):
    """'192.168.0.2-192.168.0.100,192.168.0.120' -> [(lo, hi), ...] as integers, merged and sorted."""
    out = []
    for part in str(text or "").split(","):
        part = part.strip()
        if not part:
            continue
        lo, sep, hi = part.partition("-")
        a = _ip(lo)
        b = _ip(hi) if sep else a
        if a is None or b is None or b < a:
            continue
        out.append((a, b))
    return merge(out)


def fmt_ranges(ranges):
    return ",".join(_s(lo) if lo == hi else f"{_s(lo)}-{_s(hi)}" for lo, hi in ranges)


def size(ranges):
    return sum(hi - lo + 1 for lo, hi in ranges)


def lease_holds_address(lease):
    """Does this lease row keep its address away from other devices right now?
    A static reservation always does (the server never hands a reserved address to anyone else, even while the
    device is switched off - RouterOS shows those as status 'waiting'). A dynamic lease does while it is bound or
    being offered; a dynamic row that is waiting/expired is about to disappear and holds nothing."""
    if _true(lease.get("disabled")):
        return False
    if not _true(lease.get("dynamic")):
        return True
    return str(lease.get("status", "")).strip().lower() not in ("", "waiting", "expired")


def pick_pool(pools, servers=None):
    """The pool the DHCP server really hands out from: the enabled server's address-pool, else the first pool."""
    names = [str(s.get("address-pool", "")) for s in servers or []
             if not _true(s.get("disabled")) and s.get("address-pool") not in (None, "", "static-only")]
    for n in names:
        for p in pools or []:
            if p.get("name") == n:
                return p
    return (pools or [None])[0]


def usage(pools, leases, servers=None):
    """Real headroom of the DHCP pool. Returns None when there is no pool to measure, else
    {pool, id, ranges, total, used, static, dynamic, free, lease_time, server_id}."""
    pool = pick_pool(pools, servers)
    if not pool:
        return None
    ranges = parse_ranges(pool.get("ranges"))
    total = size(ranges)
    if not total:
        return None
    taken, static = set(), 0
    for l in leases or []:
        a = _ip(l.get("address", ""))
        if a is None or a in taken or not any(lo <= a <= hi for lo, hi in ranges):
            continue
        if not lease_holds_address(l):
            continue
        taken.add(a)
        if not _true(l.get("dynamic")):
            static += 1
    srv = next((s for s in servers or [] if s.get("address-pool") == pool.get("name")), None) or {}
    return {"pool": pool.get("name", ""), "id": pool.get(".id", ""), "ranges": fmt_ranges(ranges),
            "total": total, "used": len(taken), "static": static, "dynamic": len(taken) - static,
            "free": total - len(taken), "lease_time": srv.get("lease-time", ""), "server_id": srv.get(".id", "")}


def ros_seconds(text):
    """RouterOS duration ('2w3d4h5m6s', '1d02:03:04', '00:10:00') -> seconds; None for 'never' / unreadable."""
    t = str(text or "").strip().lower()
    if not t or t == "never":
        return None
    total, found = 0, False
    m = re.search(r"(\d+):(\d+):(\d+)$", t)
    if m:
        total += int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3))
        t, found = t[:m.start()], True
    for num, unit in re.findall(r"(\d+)([wdhms])", t):
        total += int(num) * {"w": 604800, "d": 86400, "h": 3600, "m": 60, "s": 1}[unit]
        found = True
    return total if found else None


def reclaimable(leases, stale_days=STALE_DAYS):
    """Lease ids that hold nothing useful and can be removed BEFORE widening ("clear the old ones first"):
      * dynamic rows that are not bound (left-overs of phones that changed their private MAC), and
      * reservations the app itself made (comment marker) for a device not seen for `stale_days` - a visitor's
        laptop must not keep an address reserved forever.
    A reservation whose last-seen is unknown ('never', e.g. after a router restart) is kept: unknown is not old."""
    out = []
    for l in leases or []:
        lid = l.get(".id")
        if not lid:
            continue
        status = str(l.get("status", "")).strip().lower()
        if _true(l.get("dynamic")):
            if status in ("waiting", "expired"):
                out.append(lid)
            continue
        if str(l.get("comment", "")).strip() == ND_COMMENT and status == "waiting":
            seen = ros_seconds(l.get("last-seen"))
            if seen is not None and seen >= stale_days * 86400:
                out.append(lid)
    return out


def plan_grow(u, net, avoid=(), step=STEP, min_free=MIN_FREE):
    """How to widen the pool, or None when it has enough room.
    u: usage() result. net: the LAN as CIDR ('192.168.0.0/24'). avoid: addresses that must never be handed out
    (the router itself, devices that use a fixed address without any lease).
    Returns {"ranges", "old", "added", "pool", "id"} or {"exhausted": True, ...} when the network has no
    addresses left to add. Addresses just above the current range are taken first, then just below it."""
    if not u or u.get("free", 0) >= min_free:
        return None
    try:
        network = ipaddress.ip_network(str(net), strict=False)
    except Exception:  # noqa: BLE001
        return None
    if network.version != 4 or network.prefixlen < 20 or network.prefixlen > 29:
        return None                              # only ordinary office subnets; never guess on anything else
    lo_host, hi_host = int(network.network_address) + 1, int(network.broadcast_address) - 1
    cur = parse_ranges(u.get("ranges"))
    if not cur:
        return None
    banned = {a for a in (_ip(x) for x in avoid or ()) if a is not None}
    top, bottom = cur[-1][1], cur[0][0]
    inside = lambda a: any(lo <= a <= hi for lo, hi in cur)        # noqa: E731
    picked = []
    for a in list(range(top + 1, hi_host + 1)) + list(range(bottom - 1, lo_host - 1, -1)):
        if len(picked) >= step:
            break
        if a in banned or inside(a):
            continue
        picked.append(a)
    new = merge(cur + [(a, a) for a in picked])
    # a lone address stranded between two avoided ones is not worth a range of its own
    new = [r for r in new if r[1] > r[0] or r in cur]
    added = size(new) - size(cur)
    base = {"pool": u.get("pool", ""), "id": u.get("id", ""), "old": u.get("ranges", "")}
    if added <= 0:
        return dict(base, exhausted=True, total=size(cur), hosts=hi_host - lo_host + 1)
    return dict(base, ranges=fmt_ranges(new), added=added)


def free_runs(net, taken):
    """Every stretch of the subnet that holds none of `taken`, biggest first: [(lo_int, hi_int), ...]."""
    try:
        network = ipaddress.ip_network(str(net), strict=False)
    except Exception:  # noqa: BLE001
        return []
    if network.version != 4 or network.prefixlen < 20 or network.prefixlen > 29:
        return []
    lo_host, hi_host = int(network.network_address) + 1, int(network.broadcast_address) - 1
    bad = sorted({a for a in (_ip(x) for x in taken or ()) if a is not None and lo_host <= a <= hi_host})
    runs, start = [], lo_host
    for a in bad + [hi_host + 1]:
        if a - 1 >= start:
            runs.append((start, a - 1))
        start = a + 1
    runs.sort(key=lambda r: (-(r[1] - r[0] + 1), r[0]))
    return runs


def plan_separate(u, net, fixed_ips, want=None, min_want=30):
    """Move the DHCP pool OFF the addresses that fixed devices use, so the router can never hand a camera's
    address to a phone.

    Rakesh, 19 Dec: 192.168.0.13 is a camera's address, and his phone (a rotating MAC, V2312) was given it by
    the router - because the cameras' hand-typed addresses sit INSIDE the pool the router hands out. The router
    only knows an address is taken when it issued the lease itself, so every hand-typed camera in the pool range
    is an accident waiting to happen. That is the whole "cameras change IP at random" story, and no amount of
    reservations or re-addressing fixes it while the ranges overlap.

    u: usage() result (the live pool). net: the LAN as CIDR. fixed_ips: every address a fixed device holds
    (cameras, recorders, switches, printers, the router, this PC). want: how many addresses the pool should
    keep for phones/laptops (default: what is in use now plus headroom, at least min_want).

    Returns None when the pool is already clear of every fixed address, else
    {"ranges", "old", "pool", "id", "clash": [addresses it would stop handing out], "total"}."""
    if not u:
        return None
    cur = parse_ranges(u.get("ranges"))
    if not cur:
        return None
    fixed = sorted({a for a in (_ip(x) for x in fixed_ips or ()) if a is not None})
    inside = [a for a in fixed if any(lo <= a <= hi for lo, hi in cur)]
    if not inside:
        return None                       # nothing of ours is in the pool: leave the router alone
    need = want or max(min_want, int(u.get("used", 0)) - len(inside) + 10)
    runs = free_runs(net, fixed)
    picked, got = [], 0
    for lo, hi in runs:
        if got >= need:
            break
        take = min(hi - lo + 1, need - got)
        picked.append((lo, lo + take - 1))
        got += take
    if not picked:
        return None
    picked.sort()
    return {"pool": u.get("pool", ""), "id": u.get("id", ""), "old": u.get("ranges", ""),
            "ranges": fmt_ranges(picked), "clash": [_s(a) for a in inside], "total": got}


def describe(u):
    """One plain line about the pool, for the alert / health log."""
    if not u:
        return "No DHCP pool found on the router."
    return (f"Pool {u['ranges']}: {u['used']} of {u['total']} addresses taken "
            f"({u['static']} reserved, {u['dynamic']} in use by phones/PCs), {u['free']} free.")
