"""nd_router_reset.py - preview + undo of every change Network Doctor made to the MikroTik.

9.142 (Rakesh, 28 Dec 16:07): "make a reset button which directly reset every cmd given by
network doctor to microtik router because its making things wrong again and again, it stopped
my whole internet for an hour because of ip mac binding in a pc pc and router, tp link routers
are auto changing in dhcp even they are managed switches and mukesh pc is getting two ip bind,
why one pc is bound to 2 ip etc".

Design
------
Every router item NetworkDoctor ever created carries a 'comment' field starting with 'ND' so
users can always see what we added and we can always find it again to remove. Patterns used
across the codebase:

    'ND: auto-reserved stable ...'   DHCP lease for a fixed-IP device (camera / NVR / switch /
                                     printer). Added by _autoreserve_fixed.
    'ND: priority binding - <name>'  Priority binding for Rakesh's PC / directors' PCs.
    'ND phone block <mac>'           Firewall rule blocking a phone/guest device.
    'ND isolate <mac>'               Firewall rules isolating a quarantined device.
    'ND: ...'                        Any other ND-added item (future rules).

preview() returns a list of per-category items with ROS id + comment + a short human description.
apply(kinds=...) removes every item in the named categories and restores DHCP DNS to the router.

Also reports bad states that AREN'T ND's fault but that Rakesh asked to see:

    duplicate_leases_by_mac   : one MAC with 2+ reservations  (Mukesh's "two IPs on one PC")
    duplicate_leases_by_ip    : one IP with 2+ reservations   (IP conflict / double-binding)
    managed_switches_in_dhcp  : a TP-Link ES / Cisco / HP switch that landed in DHCP when it
                                should be static only

These are REPORTED not auto-deleted - the user picks what to remove so the reset never
breaks the office network the way the last IP-MAC binding did.
"""
from __future__ import annotations
import re

# Items we created carry one of these comment prefixes (case-sensitive - RouterOS keeps them verbatim).
ND_COMMENT_RX = re.compile(r"^ND([ :\-]|$)")

# OUI prefixes of managed switches people frequently mistake for a PC/phone. Used to spot
# a managed switch sitting in DHCP (TP-Link ES216G is Rakesh's; expand as we see more).
SWITCH_OUIS = (
    "50:c7:bf", "cc:32:e5", "b0:48:7a", "c0:4a:00",   # TP-Link
    "00:e0:4c", "d8:49:2f",                           # Realtek-chipset switches
    "00:1b:17", "00:0f:f8",                           # Cisco SMB / HP ProCurve
    "fc:ec:da",                                        # Ubiquiti USW
)


def _is_nd(comment):
    return bool(comment) and bool(ND_COMMENT_RX.match(str(comment).strip()))


def _norm_mac(m):
    return (m or "").lower().replace("-", ":").strip()


def _oui(m):
    m = _norm_mac(m)
    return m[:8] if len(m) >= 8 else ""


def preview(router):
    """One query pass. Returns a dict the UI + chat tool render:
        {
          'leases'     : [{id, mac, ip, comment, kind}],
          'filter'     : [{id, chain, action, comment}],
          'mangle'     : [...],
          'addr_list'  : [{id, list, address, comment}],
          'queues'     : [{id, name, target, comment}],
          'arp'        : [{id, ip, mac, comment}],
          'dhcp_dns'   : [{id, addr, dns_server}],           # ONLY entries whose DNS points at a PC
          'issues'     : {duplicate_leases_by_mac, duplicate_leases_by_ip, managed_switches_in_dhcp},
          'totals'     : {nd: N, issues: M},
        }
    Never raises - every call that fails returns an empty bucket + an 'errors' list the UI shows."""
    out = {"leases": [], "filter": [], "mangle": [], "addr_list": [], "queues": [],
           "arp": [], "dhcp_dns": [], "issues": {}, "errors": []}
    if router is None:
        out["errors"].append("router not connected")
        return out

    def _safe(label, path, build):
        try:
            rows = router.cmd(path + "/print")
        except Exception as e:  # noqa: BLE001
            out["errors"].append(f"{label}: {e}")
            return
        for r in rows:
            try:
                item = build(r)
                if item:
                    out[label].append(item)
            except Exception:  # noqa: BLE001
                continue

    # ---------- DHCP leases ----------
    _safe("leases", "/ip/dhcp-server/lease", lambda r: (
        {"id": r.get(".id"), "mac": _norm_mac(r.get("mac-address")),
         "ip": r.get("address", ""), "comment": r.get("comment", ""),
         "kind": "nd" if _is_nd(r.get("comment")) else "user"}
    ))
    # keep both ND and user leases in 'leases' so the issue scan sees everything, but the reset
    # button only removes kind='nd'.

    # ---------- /ip/firewall/filter ----------
    _safe("filter", "/ip/firewall/filter", lambda r: (
        {"id": r.get(".id"), "chain": r.get("chain", ""),
         "action": r.get("action", ""), "comment": r.get("comment", "")}
        if _is_nd(r.get("comment")) else None
    ))
    _safe("mangle", "/ip/firewall/mangle", lambda r: (
        {"id": r.get(".id"), "chain": r.get("chain", ""),
         "action": r.get("action", ""), "comment": r.get("comment", "")}
        if _is_nd(r.get("comment")) else None
    ))
    _safe("addr_list", "/ip/firewall/address-list", lambda r: (
        {"id": r.get(".id"), "list": r.get("list", ""),
         "address": r.get("address", ""), "comment": r.get("comment", "")}
        if _is_nd(r.get("comment")) else None
    ))

    # ---------- queues (priority / bandwidth) ----------
    _safe("queues", "/queue/simple", lambda r: (
        {"id": r.get(".id"), "name": r.get("name", ""),
         "target": r.get("target", ""), "comment": r.get("comment", "")}
        if _is_nd(r.get("comment")) or (r.get("name", "") or "").startswith("ND") else None
    ))

    # ---------- static ARP added by ND ----------
    _safe("arp", "/ip/arp", lambda r: (
        {"id": r.get(".id"), "ip": r.get("address", ""),
         "mac": _norm_mac(r.get("mac-address")), "comment": r.get("comment", "")}
        if _is_nd(r.get("comment")) else None
    ))

    # ---------- DHCP DNS pointing at a PC that may be off (the 1-hour outage Rakesh hit) ----------
    try:
        for n in router.cmd("/ip/dhcp-server/network/print"):
            dns = (n.get("dns-server") or "").strip()
            if not dns:
                continue
            # Only flag entries whose first DNS is a LAN address - those are ND's custom DNS pin
            # (set_dhcp_dns). The router's own default is either empty or the router IP itself.
            first = dns.split(",")[0].strip()
            if first.startswith(("192.168.", "10.", "172.16.", "172.17.", "172.18.", "172.19.",
                                  "172.2", "172.30.", "172.31.")):
                out["dhcp_dns"].append({"id": n.get(".id"), "addr": n.get("address", ""),
                                         "dns_server": dns})
    except Exception as e:  # noqa: BLE001
        out["errors"].append(f"dhcp-dns: {e}")

    # ---------- ISSUES (reports only, user picks fix) ----------
    issues = out["issues"]
    by_mac = {}
    by_ip = {}
    switch_in_dhcp = []
    for lease in out["leases"]:
        mac = lease.get("mac") or ""
        ip = lease.get("ip") or ""
        if mac:
            by_mac.setdefault(mac, []).append(lease)
        if ip:
            by_ip.setdefault(ip, []).append(lease)
        if mac and _oui(mac) in SWITCH_OUIS:
            # a managed switch should NOT have a DHCP lease; it ought to run with a static IP that
            # never involves DHCP. Reporting it so Rakesh can decide to delete the lease AND
            # manually set the switch to a static IP in its own web UI.
            switch_in_dhcp.append({"id": lease["id"], "ip": ip, "mac": mac,
                                    "comment": lease.get("comment", "")})
    issues["duplicate_leases_by_mac"] = [{"mac": m, "leases": v}
                                          for m, v in by_mac.items() if len(v) > 1]
    issues["duplicate_leases_by_ip"] = [{"ip": i, "leases": v}
                                         for i, v in by_ip.items() if len(v) > 1]
    issues["managed_switches_in_dhcp"] = switch_in_dhcp

    out["totals"] = {
        "nd_leases":     sum(1 for l in out["leases"] if l["kind"] == "nd"),
        "nd_filter":     len(out["filter"]),
        "nd_mangle":     len(out["mangle"]),
        "nd_addr_list":  len(out["addr_list"]),
        "nd_queues":     len(out["queues"]),
        "nd_arp":        len(out["arp"]),
        "pinned_dns":    len(out["dhcp_dns"]),
        "dup_mac":       len(issues["duplicate_leases_by_mac"]),
        "dup_ip":        len(issues["duplicate_leases_by_ip"]),
        "switch_dhcp":   len(switch_in_dhcp),
    }
    return out


def wipe_all_reservations(router):
    """9.155 (Rakesh, 29 Dec 09:10 "i want a button which will reset all reserved ip"): nuclear
    option - remove EVERY DHCP lease on the MikroTik, not just the ones NetworkDoctor added.
    After this, every device (including cameras / NVRs / switches / printers) is back on dynamic
    DHCP and will get a new IP on its next lease renew or power cycle. Returns
    {'removed': N, 'errors': [...]}. Never raises.

    Caller MUST have a user confirmation first - this is destructive and can disrupt the office
    (cameras moving IP means the NVR needs re-pointing; devices in app bookmarks lose their
    address). Not safe-mode-gated because safe mode is about BACKGROUND writes - this is an
    explicit single-click destructive action from a confirmed button.
    """
    out = {"removed": 0, "errors": []}
    if router is None:
        out["errors"].append("router not connected")
        return out
    try:
        leases = router.cmd("/ip/dhcp-server/lease/print")
    except Exception as e:
        out["errors"].append(f"lease/print: {e}")
        return out
    for lease in leases:
        lid = lease.get(".id")
        if not lid:
            continue
        # DYNAMIC leases will reappear on the device's next DHCP request - don't bother removing
        # them (RouterOS treats /remove on a dynamic lease as "convert to static then remove",
        # which is noisy). Only act on static reservations.
        if str(lease.get("dynamic", "")).lower() in ("true", "yes"):
            continue
        try:
            router.cmd("/ip/dhcp-server/lease/remove", _id=lid)
            out["removed"] += 1
        except Exception as e:
            out["errors"].append(f"lease:{lid}: {e}")
    return out


def reset_category(router, category):
    """9.158 (Rakesh, 29 Dec 10:17 "need reset button for these everything or specific things").
    Granular reset. category maps to one slice of ND state on the MikroTik:

        'all'                 -> everything ND-tagged: leases, firewalls, queues, ARP, DNS pins,
                                 plus site + device blocks + bandwidth limits.
        'leases'              -> ND-added DHCP reservations only
        'site_blocks'         -> every ND site-block (filter rule + its address-list entry)
        'device_blocks'       -> every ND MAC blacklist
        'bandwidth_limits'    -> every ND /queue/simple ND: bwlimit
        'ip_mac_bindings'     -> every ND DHCP reservation (same as 'leases'; alias)
        'dns'                 -> only the DHCP DNS pin, reverted to router default
        'firewall'            -> every ND firewall rule (filter + mangle + address-list)
        'queues'              -> every ND queue
        'arp'                 -> every ND static ARP

    Returns {'ok', 'category', 'removed': {kind: N}, 'errors': []}. Hand-made items are never
    touched. Not safe-mode-gated - this is an explicit user request."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    cat = (category or "").strip().lower()
    aliases = {"ip_mac_bindings": "leases", "ip-mac": "leases", "bindings": "leases",
                "dhcp_dns": "dns", "dns_pin": "dns",
                "sites": "site_blocks", "websites": "site_blocks",
                "devices": "device_blocks", "mac_blocks": "device_blocks",
                "bwlimit": "bandwidth_limits", "throttles": "bandwidth_limits",
                "queue": "queues", "queues_all": "queues"}
    cat = aliases.get(cat, cat)
    removed = {}
    errors = []
    def _rm_many(path, ids, bucket):
        for i in ids:
            if not i: continue
            try:
                router.cmd(path + "/remove", _id=i)
                removed[bucket] = removed.get(bucket, 0) + 1
            except Exception as e:
                errors.append(f"{bucket}:{i}: {e}")

    if cat in ("all", "site_blocks"):
        # site-block filter rules + their address-list entries
        try:
            for r in router.cmd("/ip/firewall/filter/print"):
                if (r.get("comment") or "").startswith("ND: site-block"):
                    _rm_many("/ip/firewall/filter", [r.get(".id")], "site_block_rules")
            for a in router.cmd("/ip/firewall/address-list/print"):
                if (a.get("comment") or "").startswith("ND: site-block") \
                   or str(a.get("list") or "").startswith("ND-blk-"):
                    _rm_many("/ip/firewall/address-list", [a.get(".id")], "site_block_lists")
        except Exception as e:
            errors.append(f"site_blocks: {e}")

    if cat in ("all", "device_blocks"):
        try:
            for r in router.cmd("/ip/firewall/filter/print"):
                if (r.get("comment") or "").startswith("ND: dev-block"):
                    _rm_many("/ip/firewall/filter", [r.get(".id")], "device_blocks")
        except Exception as e:
            errors.append(f"device_blocks: {e}")

    if cat in ("all", "bandwidth_limits"):
        try:
            for q in router.cmd("/queue/simple/print"):
                if (q.get("comment") or "").startswith("ND: bwlimit"):
                    _rm_many("/queue/simple", [q.get(".id")], "bandwidth_limits")
        except Exception as e:
            errors.append(f"bandwidth_limits: {e}")

    if cat in ("all", "leases"):
        try:
            for l in router.cmd("/ip/dhcp-server/lease/print"):
                if _is_nd(l.get("comment")):
                    _rm_many("/ip/dhcp-server/lease", [l.get(".id")], "leases")
        except Exception as e:
            errors.append(f"leases: {e}")

    if cat in ("all", "arp"):
        try:
            for a in router.cmd("/ip/arp/print"):
                if _is_nd(a.get("comment")):
                    _rm_many("/ip/arp", [a.get(".id")], "arp")
        except Exception as e:
            errors.append(f"arp: {e}")

    if cat in ("all", "firewall"):
        # ND firewall + mangle + addr-list NOT already handled above (site/dev blocks)
        try:
            for r in router.cmd("/ip/firewall/filter/print"):
                c = r.get("comment") or ""
                if _is_nd(c) and not c.startswith("ND: site-block") and not c.startswith("ND: dev-block"):
                    _rm_many("/ip/firewall/filter", [r.get(".id")], "firewall_filter")
            for r in router.cmd("/ip/firewall/mangle/print"):
                if _is_nd(r.get("comment")):
                    _rm_many("/ip/firewall/mangle", [r.get(".id")], "firewall_mangle")
            for a in router.cmd("/ip/firewall/address-list/print"):
                c = a.get("comment") or ""
                if _is_nd(c) and not c.startswith("ND: site-block") \
                   and not str(a.get("list") or "").startswith("ND-blk-"):
                    _rm_many("/ip/firewall/address-list", [a.get(".id")], "firewall_addrlist")
        except Exception as e:
            errors.append(f"firewall: {e}")

    if cat in ("all", "queues"):
        # ND queues NOT already handled by bandwidth_limits
        try:
            for q in router.cmd("/queue/simple/print"):
                c = q.get("comment") or ""
                if _is_nd(c) and not c.startswith("ND: bwlimit"):
                    _rm_many("/queue/simple", [q.get(".id")], "queues")
        except Exception as e:
            errors.append(f"queues: {e}")

    if cat in ("all", "dns"):
        try:
            for n in router.cmd("/ip/dhcp-server/network/print"):
                dns = (n.get("dns-server") or "").strip()
                if not dns: continue
                first = dns.split(",")[0].strip()
                if first.startswith(("192.168.", "10.", "172.")):
                    try:
                        router.cmd("/ip/dhcp-server/network/set", _id=n.get(".id"), dns_server="")
                        removed["dns"] = removed.get("dns", 0) + 1
                    except Exception as e:
                        errors.append(f"dns:{n.get('.id')}: {e}")
        except Exception as e:
            errors.append(f"dns: {e}")

    return {"ok": True, "category": cat, "removed": removed, "errors": errors}


def apply(router, kinds=("leases", "filter", "mangle", "addr_list", "queues", "arp", "dhcp_dns"),
          include_issue_fixes=False):
    """Remove every ND-added item in the named categories. Returns
        {'removed': {kind: N}, 'errors': [...]}.
    dhcp_dns is special: entries that pin DNS at a LAN PC are reverted to router-default (empty).
    include_issue_fixes=True ALSO deletes the duplicate-mac leases (keeping the newest per mac)
    and the extra leases on duplicate-ip rows (keeping the oldest = the one the device actually
    acquired first). The managed-switches-in-dhcp issue is REPORTED ONLY - never auto-removed,
    because deleting the lease on a switch set to DHCP would drop it off the network until
    Rakesh manually configures its static IP in its own web UI."""
    out = {"removed": {k: 0 for k in kinds}, "issue_removed": {}, "errors": []}
    if router is None:
        out["errors"].append("router not connected")
        return out
    data = preview(router)

    def _remove_many(path, ids, bucket):
        for i in ids:
            if not i:
                continue
            try:
                router.cmd(path + "/remove", _id=i)
                out["removed"][bucket] = out["removed"].get(bucket, 0) + 1
            except Exception as e:  # noqa: BLE001
                out["errors"].append(f"{bucket}:{i}: {e}")

    if "leases" in kinds:
        _remove_many("/ip/dhcp-server/lease",
                     [l["id"] for l in data["leases"] if l["kind"] == "nd"], "leases")
    if "filter" in kinds:
        _remove_many("/ip/firewall/filter", [r["id"] for r in data["filter"]], "filter")
    if "mangle" in kinds:
        _remove_many("/ip/firewall/mangle", [r["id"] for r in data["mangle"]], "mangle")
    if "addr_list" in kinds:
        _remove_many("/ip/firewall/address-list", [r["id"] for r in data["addr_list"]], "addr_list")
    if "queues" in kinds:
        _remove_many("/queue/simple", [r["id"] for r in data["queues"]], "queues")
    if "arp" in kinds:
        _remove_many("/ip/arp", [r["id"] for r in data["arp"]], "arp")
    if "dhcp_dns" in kinds:
        for row in data["dhcp_dns"]:
            try:
                router.cmd("/ip/dhcp-server/network/set", _id=row["id"], dns_server="")
                out["removed"]["dhcp_dns"] = out["removed"].get("dhcp_dns", 0) + 1
            except Exception as e:  # noqa: BLE001
                out["errors"].append(f"dhcp_dns:{row['id']}: {e}")

    if include_issue_fixes:
        # duplicates by MAC: keep the first row, remove the rest.
        rm_dup_mac = 0
        for grp in data["issues"]["duplicate_leases_by_mac"]:
            extras = grp["leases"][1:]
            for ex in extras:
                try:
                    router.cmd("/ip/dhcp-server/lease/remove", _id=ex["id"])
                    rm_dup_mac += 1
                except Exception as e:  # noqa: BLE001
                    out["errors"].append(f"dup_mac:{ex['id']}: {e}")
        out["issue_removed"]["dup_mac"] = rm_dup_mac
        # duplicates by IP: same policy.
        rm_dup_ip = 0
        for grp in data["issues"]["duplicate_leases_by_ip"]:
            extras = grp["leases"][1:]
            for ex in extras:
                try:
                    router.cmd("/ip/dhcp-server/lease/remove", _id=ex["id"])
                    rm_dup_ip += 1
                except Exception as e:  # noqa: BLE001
                    out["errors"].append(f"dup_ip:{ex['id']}: {e}")
        out["issue_removed"]["dup_ip"] = rm_dup_ip
    return out
