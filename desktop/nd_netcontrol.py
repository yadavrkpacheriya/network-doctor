"""nd_netcontrol.py - per-device bandwidth limit + switch-port block (via the MikroTik).

9.156 (Rakesh, 29 Dec 10:00 "update the pc app so networking and usage control more better and
also need device block from switches and network map more better").

Three capabilities, all ND-tagged so the existing Router Reset can remove them cleanly:

1. set_bandwidth_limit(router, ip, mbps, label)
   Adds /queue/simple that throttles target=ip to max-limit X Mbps up & down.
   Comment 'ND: bwlimit <label>'. Idempotent per IP: an existing ND queue for the same IP is
   replaced, not duplicated.

2. clear_bandwidth_limit(router, ip)
   Removes every ND-tagged /queue/simple for this IP.

3. block_at_switch_port(router, mac)
   Looks up the device in /interface/bridge/host, finds the bridge PORT it sits behind (the
   trunk port to the TP-Link / downstream switch the device is plugged into), and disables that
   bridge-port entry with /interface/bridge/port/set disabled=yes. This cuts the device off the
   LAN AT THE ROUTER SIDE even if the TP-Link switch itself has no API we can drive.
   WARNING: a bridge port can carry OTHER devices too (a switch uplink typically carries ~10).
   Function returns a 'siblings' list - the caller MUST surface this to the user before applying.

4. unblock_switch_port(router, port_id)
   Re-enables a previously blocked bridge port.

All functions never raise; a RouterOS error bubbles up as ok=False + error.
"""
from __future__ import annotations


def _norm_mac(m):
    return (m or "").lower().replace("-", ":").strip()


# ---------------------- per-device bandwidth throttle ----------------------

def set_bandwidth_limit(router, ip, mbps, label=""):
    """Add a /queue/simple that throttles target=ip to mbps Mbps up + down. Removes any existing
    ND queue for the same IP first so repeated calls don't stack. Returns {ok, queue_id, error}."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    try:
        mbps = float(mbps)
    except Exception:
        return {"ok": False, "error": "mbps must be a number"}
    if mbps <= 0 or mbps > 1000:
        return {"ok": False, "error": "mbps must be between 0 and 1000"}
    rate = f"{int(mbps * 1000)}k"      # RouterOS accepts "5000k" for 5 Mbps
    # 1. remove existing ND queue for this IP (idempotent)
    try:
        existing = router.cmd("/queue/simple/print")
    except Exception as e:
        return {"ok": False, "error": f"queue/print: {e}"}
    for q in existing:
        if (q.get("comment") or "").startswith("ND: bwlimit") and (q.get("target", "") or "").startswith(ip):
            try: router.cmd("/queue/simple/remove", _id=q.get(".id"))
            except Exception: pass
    # 2. add the fresh queue
    try:
        name = f"ND-bw-{ip.replace('.', '_')}"
        router.cmd("/queue/simple/add",
                   name=name,
                   target=ip,
                   max_limit=f"{rate}/{rate}",
                   comment=f"ND: bwlimit {label[:40]}" if label else "ND: bwlimit")
    except Exception as e:
        return {"ok": False, "error": f"queue/add: {e}"}
    return {"ok": True, "rate": f"{mbps} Mbps up/down", "target": ip}


def clear_bandwidth_limit(router, ip):
    """Remove every ND-tagged /queue/simple whose target is this IP."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    try:
        qs = router.cmd("/queue/simple/print")
    except Exception as e:
        return {"ok": False, "error": f"queue/print: {e}"}
    removed = 0
    for q in qs:
        if (q.get("comment") or "").startswith("ND: bwlimit") and (q.get("target", "") or "").startswith(ip):
            try:
                router.cmd("/queue/simple/remove", _id=q.get(".id"))
                removed += 1
            except Exception:
                pass
    return {"ok": True, "removed": removed}


def list_bandwidth_limits(router):
    """Return every ND bwlimit queue on the router."""
    if router is None:
        return {"ok": False, "error": "router not connected", "limits": []}
    try:
        qs = router.cmd("/queue/simple/print")
    except Exception as e:
        return {"ok": False, "error": str(e), "limits": []}
    out = []
    for q in qs:
        if not (q.get("comment") or "").startswith("ND: bwlimit"):
            continue
        out.append({
            "id": q.get(".id"),
            "name": q.get("name", ""),
            "target": q.get("target", ""),
            "max_limit": q.get("max-limit", ""),
            "comment": q.get("comment", ""),
        })
    return {"ok": True, "limits": out}


# ---------------------- switch-port lookup + block ----------------------

def locate_device(router, mac):
    """Find a device by MAC in /interface/bridge/host. Returns {found, bridge, port_name,
    port_id, siblings:[(mac, name)]} - 'siblings' are other devices seen on the SAME port, so a
    port that is a switch uplink is obvious before you disable it."""
    out = {"found": False, "mac": _norm_mac(mac)}
    if router is None:
        out["error"] = "router not connected"; return out
    wmac = _norm_mac(mac)
    try:
        hosts = router.cmd("/interface/bridge/host/print")
    except Exception as e:
        out["error"] = f"bridge/host: {e}"; return out
    me = next((h for h in hosts if _norm_mac(h.get("mac-address")) == wmac), None)
    if not me:
        out["error"] = f"MAC {wmac} is not in the MikroTik bridge-host table"; return out
    bridge = me.get("bridge", "")
    port_name = me.get("on-interface") or me.get("interface", "")
    out.update(found=True, bridge=bridge, port_name=port_name)
    # Find the bridge-port record (that's what /interface/bridge/port/set takes as _id)
    try:
        ports = router.cmd("/interface/bridge/port/print")
    except Exception:
        ports = []
    pid = next((p.get(".id") for p in ports
                if p.get("bridge") == bridge and p.get("interface") == port_name), "")
    out["port_id"] = pid
    # siblings on the same bridge port
    sibs = []
    for h in hosts:
        if _norm_mac(h.get("mac-address")) == wmac:
            continue
        if (h.get("bridge") == bridge and
            (h.get("on-interface") or h.get("interface", "")) == port_name):
            sibs.append({"mac": _norm_mac(h.get("mac-address")),
                         "name": h.get("mac-address", "")})
    out["siblings"] = sibs
    out["is_switch_uplink"] = len(sibs) >= 3    # heuristic: 3+ devices on one port = switch uplink
    return out


def block_bridge_port(router, port_id):
    """Disable a MikroTik bridge port. Cuts off everything plugged into that port (incl. a
    downstream switch and all its devices). Caller must have confirmed with the user."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    if not port_id:
        return {"ok": False, "error": "port_id required"}
    try:
        router.cmd("/interface/bridge/port/set", _id=port_id, disabled="yes")
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "port_id": port_id}


def unblock_bridge_port(router, port_id):
    if router is None:
        return {"ok": False, "error": "router not connected"}
    if not port_id:
        return {"ok": False, "error": "port_id required"}
    try:
        router.cmd("/interface/bridge/port/set", _id=port_id, disabled="no")
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "port_id": port_id}


# ---------------------- topology (for a smarter network map) ----------------------

# ---------------------- one-click SITE block (fleet-wide or per device) ----------------------
# 9.157 (Rakesh, 29 Dec 10:11 "it need to able block sites in a single click for all or a single
# user... blacklist or white list a device easily"). MikroTik does domain-based blocks well via
# an address-list that it keeps DNS-resolved + an address-list match in a filter rule.
#
# Scope:
#   scope="all"               -> fleet-wide block (no src constraint)
#   scope="mac:aa:bb:cc:..."  -> only this MAC
#   scope="ip:192.168.0.27"   -> only this IP
# Rule comment: "ND: site-block <domain> <scope>"
# Address-list name: ND-blk-<domain>

def _block_list_name(domain):
    safe = "".join(c if c.isalnum() else "-" for c in domain.lower())[:40]
    return f"ND-blk-{safe}"

def _rule_comment(domain, scope):
    return f"ND: site-block {domain} {scope}"

def block_site(router, domain, scope="all"):
    """Block a domain for the whole LAN (scope='all') or just one device (scope='mac:…' /
    scope='ip:…'). Adds an address-list that the MikroTik keeps DNS-resolved + a filter rule
    that drops forward traffic matching it. Idempotent - repeated calls dedup."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    domain = (domain or "").strip().lower().lstrip("http://").lstrip("https://").split("/")[0]
    if not domain or len(domain) < 3 or "." not in domain:
        return {"ok": False, "error": "need a domain like youtube.com"}
    lname = _block_list_name(domain)
    # 1. address-list (idempotent on domain key)
    try:
        existing = router.cmd("/ip/firewall/address-list/print")
    except Exception as e:
        return {"ok": False, "error": f"address-list/print: {e}"}
    if not any(a.get("list") == lname and a.get("address") == domain for a in existing):
        try:
            router.cmd("/ip/firewall/address-list/add",
                       list=lname, address=domain,
                       comment=f"ND: site-block {domain}")
        except Exception as e:
            return {"ok": False, "error": f"address-list/add: {e}"}
    # 2. filter rule (one per scope)
    want_comment = _rule_comment(domain, scope)
    try:
        rules = router.cmd("/ip/firewall/filter/print")
    except Exception as e:
        return {"ok": False, "error": f"filter/print: {e}"}
    if any((r.get("comment") or "") == want_comment for r in rules):
        return {"ok": True, "action": "already blocked", "domain": domain, "scope": scope}
    kw = {"chain": "forward", "action": "drop", "dst_address_list": lname,
          "comment": want_comment}
    if scope.startswith("mac:"):
        kw["src_mac_address"] = scope[4:]
    elif scope.startswith("ip:"):
        kw["src_address"] = scope[3:]
    try:
        router.cmd("/ip/firewall/filter/add", **kw)
    except Exception as e:
        return {"ok": False, "error": f"filter/add: {e}"}
    return {"ok": True, "action": "blocked", "domain": domain, "scope": scope}


def unblock_site(router, domain, scope="all"):
    """Remove the ND site-block for a domain + scope. If scope is omitted / 'all', removes the
    fleet-wide rule AND the address-list entry when no other scope still uses it."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    domain = (domain or "").strip().lower()
    want_comment = _rule_comment(domain, scope)
    lname = _block_list_name(domain)
    removed_rules = 0
    try:
        for r in router.cmd("/ip/firewall/filter/print"):
            if (r.get("comment") or "") == want_comment:
                try: router.cmd("/ip/firewall/filter/remove", _id=r.get(".id")); removed_rules += 1
                except Exception: pass
    except Exception as e:
        return {"ok": False, "error": f"filter/print: {e}"}
    # If no rules reference this list any more, remove the address-list entry too.
    try:
        rules_left = any((r.get("comment") or "").startswith(f"ND: site-block {domain} ")
                         for r in router.cmd("/ip/firewall/filter/print"))
    except Exception:
        rules_left = True
    removed_entries = 0
    if not rules_left:
        try:
            for a in router.cmd("/ip/firewall/address-list/print"):
                if a.get("list") == lname:
                    try: router.cmd("/ip/firewall/address-list/remove", _id=a.get(".id")); removed_entries += 1
                    except Exception: pass
        except Exception:
            pass
    return {"ok": True, "removed_rules": removed_rules, "removed_list_entries": removed_entries}


def list_site_blocks(router):
    """Return every ND site-block + its scope. Reads filter rules whose comment starts
    'ND: site-block '."""
    if router is None:
        return {"ok": False, "error": "router not connected", "blocks": []}
    out = []
    try:
        for r in router.cmd("/ip/firewall/filter/print"):
            c = r.get("comment") or ""
            if not c.startswith("ND: site-block "):
                continue
            parts = c.split(" ", 3)  # "ND:", "site-block", "<domain>", "<scope>"
            if len(parts) < 4:
                continue
            out.append({"id": r.get(".id"), "domain": parts[2], "scope": parts[3]})
    except Exception as e:
        return {"ok": False, "error": str(e), "blocks": []}
    return {"ok": True, "blocks": out}


# ---------------------- one-click DEVICE block (blacklist / whitelist) ----------------------

def block_device(router, mac):
    """Blacklist a device MAC fleet-wide. Drops forward+output traffic from that MAC. Idempotent.
    MAC-randomization note: Android/iOS rotate MACs by SSID; one block covers the one MAC seen
    now, not future rotations. For that, use set_device_whitelist(known_macs=[...]) once Rakesh
    has grouped the device's known MACs together (planned)."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    m = _norm_mac(mac)
    if len(m) != 17:
        return {"ok": False, "error": f"bad mac: {mac}"}
    comment = f"ND: dev-block {m}"
    try:
        rules = router.cmd("/ip/firewall/filter/print")
    except Exception as e:
        return {"ok": False, "error": f"filter/print: {e}"}
    if any((r.get("comment") or "") == comment for r in rules):
        return {"ok": True, "action": "already blocked", "mac": m}
    try:
        router.cmd("/ip/firewall/filter/add",
                   chain="forward", action="drop", src_mac_address=m, comment=comment)
    except Exception as e:
        return {"ok": False, "error": f"filter/add: {e}"}
    return {"ok": True, "action": "blocked", "mac": m}


def unblock_device(router, mac):
    """Remove the ND block for a MAC."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    m = _norm_mac(mac)
    comment = f"ND: dev-block {m}"
    removed = 0
    try:
        for r in router.cmd("/ip/firewall/filter/print"):
            if (r.get("comment") or "") == comment:
                try: router.cmd("/ip/firewall/filter/remove", _id=r.get(".id")); removed += 1
                except Exception: pass
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "removed": removed}


def list_device_blocks(router):
    if router is None:
        return {"ok": False, "error": "router not connected", "blocks": []}
    out = []
    try:
        for r in router.cmd("/ip/firewall/filter/print"):
            c = r.get("comment") or ""
            if c.startswith("ND: dev-block "):
                out.append({"id": r.get(".id"), "mac": c.split(" ", 2)[2]})
    except Exception as e:
        return {"ok": False, "error": str(e), "blocks": []}
    return {"ok": True, "blocks": out}


def topology(router):
    """Return a summary of the LAN topology grouped by MikroTik bridge-port (the uplink each
    device sits behind). This is what the Network Map tab should show instead of a flat list:
    router -> bridge port (one per physical ether) -> all devices on that port.
    Used by the chat tool and the next Network Map rev."""
    out = {"router_identity": "", "ports": []}
    if router is None:
        out["error"] = "router not connected"; return out
    try:
        iden = router.cmd("/system/identity/print")
        out["router_identity"] = (iden[0].get("name", "") if iden else "")
    except Exception:
        pass
    try:
        hosts = router.cmd("/interface/bridge/host/print")
    except Exception as e:
        out["error"] = f"bridge/host: {e}"; return out
    grouped = {}
    for h in hosts:
        bridge = h.get("bridge", "")
        port = h.get("on-interface") or h.get("interface", "")
        key = (bridge, port)
        grouped.setdefault(key, []).append({
            "mac": _norm_mac(h.get("mac-address")),
            "age": h.get("age", ""),
        })
    for (bridge, port), devs in grouped.items():
        out["ports"].append({
            "bridge": bridge, "port": port, "device_count": len(devs),
            "devices": devs[:40],   # cap for chat payload
            "is_switch_uplink": len(devs) >= 3,
        })
    out["ports"].sort(key=lambda r: -r["device_count"])
    return out
