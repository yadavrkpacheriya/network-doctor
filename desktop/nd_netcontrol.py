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
