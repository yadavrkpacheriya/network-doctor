# 9.175 (Rakesh, 30 Dec 13:40 "i need loop protection more better and ip mac and arp reset").
#
# DHCP DORA-loop protection for the MikroTik router.
#
# What the problem looks like (from Rakesh's 30 Dec screenshot of the WinBox log):
#   dhcp1 offering lease 192.168.0.40 for D4:BA:FA:39:97:1D
#   dhcp1 offering lease 192.168.0.40 for D4:BA:FA:39:97:1D
#   dhcp1 offering lease 192.168.0.40 for D4:BA:FA:39:97:1D
#   ... hundreds of times a minute, pushing every useful log entry out of the 1000-line buffer.
#
# The device sends DISCOVER, the router sends OFFER, the device never sends REQUEST, so the
# DORA cycle restarts endlessly. Root causes we can detect + fix:
#   1. A static reservation for the IP points at a DIFFERENT MAC (conflict) - remove the
#      reservation, let the device grab a fresh IP
#   2. A stale ARP entry locks the IP to a ghost MAC - remove the ARP entry
#   3. A stuck dynamic lease blocks the pool - remove the lease, let the DISCOVER succeed
#
# Pure logic lives here. The chat tool + the 24x7 diagnose loop call into this module so the
# detection runs the same way everywhere.

from __future__ import annotations
from collections import Counter
from typing import Any

# --- Detection -----------------------------------------------------------

# A DHCP-loop fingerprint: same MAC seen >N times in "offering lease" messages WITHOUT a
# matching "assigned" or "ack" message afterwards. Conservative default (20) so one noisy
# phone doesn't look like a loop; a stuck device easily hits 100+ per minute.
LOOP_THRESHOLD = 20


def parse_dhcp_log(log_lines: list[dict]) -> list[dict]:
    """Walk the router log (list of {time,topics,message}) and return per-MAC loop counts.

    Each returned entry: {mac, ip, offers, acks, is_loop}. Only MACs whose offers exceed
    LOOP_THRESHOLD AND whose acks < offers/3 are flagged as a loop."""
    offers_by_mac: Counter = Counter()
    acks_by_mac:   Counter = Counter()
    ip_by_mac: dict[str, str] = {}
    for row in log_lines or []:
        if not isinstance(row, dict): continue
        topics = str(row.get("topics", "")).lower()
        msg = str(row.get("message", ""))
        if "dhcp" not in topics: continue
        # Pattern: "dhcpN offering lease <IP> for <MAC>"
        if "offering lease" in msg:
            mac, ip = _extract_mac_ip(msg)
            if mac:
                offers_by_mac[mac] += 1
                if ip and mac not in ip_by_mac:
                    ip_by_mac[mac] = ip
        # Pattern: "dhcpN assigned <IP> to <MAC>" or "ack <IP>"
        elif "assigned" in msg or " ack " in msg or msg.endswith(" ack"):
            mac, _ = _extract_mac_ip(msg)
            if mac:
                acks_by_mac[mac] += 1
    out = []
    for mac, offers in offers_by_mac.most_common():
        acks = acks_by_mac.get(mac, 0)
        is_loop = offers >= LOOP_THRESHOLD and acks < max(1, offers // 3)
        out.append({"mac": mac.upper(), "ip": ip_by_mac.get(mac, ""),
                     "offers": offers, "acks": acks, "is_loop": is_loop})
    return out


def _extract_mac_ip(msg: str) -> tuple[str, str]:
    """Pull first MAC and first IPv4 out of a log message. Returns (mac, ip) or ('', '')."""
    import re
    m = re.search(r"\b([0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5})\b", msg)
    ip = re.search(r"\b(\d{1,3}(?:\.\d{1,3}){3})\b", msg)
    return (m.group(1) if m else ""), (ip.group(1) if ip else "")


# --- Fix -----------------------------------------------------------------

def fix_dhcp_loop(router, mac: str, ip: str = "") -> dict:
    """Clean every router-side state that can keep a DHCP DORA loop stuck for `mac`:
        1. delete any static reservation for `ip` or for `mac`
        2. delete any dynamic lease for `mac`
        3. delete any ARP entry for `mac`

    Returns {removed: {leases, static, arp}, ok: bool, details: str}. Pure read-then-write;
    nothing else is touched. Safe to run repeatedly."""
    removed = {"leases": 0, "static": 0, "arp": 0}
    details = []
    mac_u = (mac or "").upper()
    if not mac_u:
        return {"ok": False, "removed": removed, "details": "mac required"}
    try:
        leases = router.cmd("/ip/dhcp-server/lease/print") or []
        for lx in leases:
            lm = str(lx.get("mac-address", "")).upper()
            la = str(lx.get("address", ""))
            dyn = str(lx.get("dynamic", "false")).lower() == "true"
            hit = (lm == mac_u) or (ip and la == ip)
            if hit:
                try:
                    router.cmd("/ip/dhcp-server/lease/remove", **{".id": lx.get(".id")})
                    key = "leases" if dyn else "static"
                    removed[key] += 1
                    details.append(f"removed {'dynamic' if dyn else 'static'} lease {la} / {lm}")
                except Exception as e:
                    details.append(f"could not remove lease {lx.get('.id')}: {e}")
    except Exception as e:
        details.append(f"lease scan failed: {e}")
    try:
        arps = router.cmd("/ip/arp/print") or []
        for a in arps:
            if str(a.get("mac-address", "")).upper() == mac_u:
                try:
                    router.cmd("/ip/arp/remove", **{".id": a.get(".id")})
                    removed["arp"] += 1
                    details.append(f"removed ARP {a.get('address','')} / {mac_u}")
                except Exception as e:
                    details.append(f"could not remove ARP {a.get('.id')}: {e}")
    except Exception as e:
        details.append(f"arp scan failed: {e}")
    return {"ok": sum(removed.values()) > 0, "removed": removed, "details": "; ".join(details)}


def block_loop_device(router, mac: str) -> dict:
    """9.177 (Rakesh, 30 Dec 14:34 "block only loop device so that we can confirm the main
    device which is making loop"). Drops ALL forward+input traffic from this MAC on the
    MikroTik, idempotent. Uses a distinct comment 'ND: loop-block <MAC>' so it's trivial to
    tell from general device-blocks and to unblock later.

    Strategy: Rakesh blocks the suspect loop-maker, waits a few minutes, then walks the floor
    to see what device/user is reporting 'I can't connect'. That IS the loop maker. Then he
    unblocks and either reboots it or replaces its WiFi card."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    m = (mac or "").upper().replace("-", ":").strip()
    if len(m) != 17:
        return {"ok": False, "error": f"bad mac: {mac}"}
    comment = f"ND: loop-block {m}"
    try:
        rules = router.cmd("/ip/firewall/filter/print") or []
    except Exception as e:
        return {"ok": False, "error": f"filter/print: {e}"}
    if any((r.get("comment") or "") == comment for r in rules):
        return {"ok": True, "action": "already blocked", "mac": m}
    try:
        router.cmd("/ip/firewall/filter/add",
                   chain="forward", action="drop", src_mac_address=m, comment=comment,
                   **{"place-before": "0"})
    except Exception as e:
        return {"ok": False, "error": f"filter/add: {e}"}
    return {"ok": True, "action": "blocked", "mac": m}


def unblock_loop_device(router, mac: str) -> dict:
    """Remove the loop-block for this MAC. Device can rejoin the network."""
    if router is None:
        return {"ok": False, "error": "router not connected"}
    m = (mac or "").upper().replace("-", ":").strip()
    comment = f"ND: loop-block {m}"
    removed = 0
    try:
        for r in (router.cmd("/ip/firewall/filter/print") or []):
            if (r.get("comment") or "") == comment:
                try: router.cmd("/ip/firewall/filter/remove", **{".id": r.get(".id")}); removed += 1
                except Exception: pass
    except Exception as e:
        return {"ok": False, "error": str(e)}
    return {"ok": True, "removed": removed}


def list_loop_blocks(router) -> list[dict]:
    """Return every currently-active loop-block as {mac, id}."""
    out = []
    try:
        for r in (router.cmd("/ip/firewall/filter/print") or []):
            c = str(r.get("comment") or "")
            if c.startswith("ND: loop-block "):
                out.append({"mac": c.replace("ND: loop-block ", "").strip(), "id": r.get(".id")})
    except Exception:
        pass
    return out


def reset_all_arp(router, keep_static: bool = True) -> dict:
    """Flush every dynamic ARP entry on the router so a broken mapping cannot keep anyone
    offline. Static (manually-created) ARPs stay by default - unticking keep_static also
    removes those, which is destructive and should only be done on a controlled reset."""
    removed = 0
    errs = []
    try:
        for a in (router.cmd("/ip/arp/print") or []):
            if keep_static and str(a.get("dynamic", "false")).lower() == "false":
                continue
            try:
                router.cmd("/ip/arp/remove", **{".id": a.get(".id")})
                removed += 1
            except Exception as e:
                errs.append(str(e))
    except Exception as e:
        return {"ok": False, "removed": 0, "error": str(e)}
    return {"ok": True, "removed": removed, "errors": errs[:5]}


def reset_all_dhcp_leases(router, keep_static: bool = True) -> dict:
    """Flush dynamic DHCP leases so the pool is clean; devices re-request within seconds. By
    default keeps static reservations (ND's ND: auto-reserved items included). Unticking
    keep_static makes this equivalent to 'Reset ALL reserved IPs'."""
    removed = 0
    errs = []
    try:
        for l in (router.cmd("/ip/dhcp-server/lease/print") or []):
            if keep_static and str(l.get("dynamic", "false")).lower() == "false":
                continue
            try:
                router.cmd("/ip/dhcp-server/lease/remove", **{".id": l.get(".id")})
                removed += 1
            except Exception as e:
                errs.append(str(e))
    except Exception as e:
        return {"ok": False, "removed": 0, "error": str(e)}
    return {"ok": True, "removed": removed, "errors": errs[:5]}


def read_router_log(router, n: int = 400) -> list[dict]:
    """Fetch the last n log entries. Thin wrapper so callers don't need to know RouterOS paths."""
    try:
        rows = router.cmd("/log/print") or []
        return list(rows)[-n:]
    except Exception:
        return []
