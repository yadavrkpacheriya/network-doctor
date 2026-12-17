"""Full IP map of the office range (Rakesh, 17 Dec): one row for EVERY address in the subnet - used and free, side
by side - with everything known about it, so he can see at a glance which IPs are taken (by which device, type, where,
which router port) and which are free to assign.

build_rows(app) returns a list of dicts, one per host address in the range, sorted by IP:
    ip, last_octet, status, status_label, name, mac, vendor, type, dept, location, port, last_seen, note
status is one of: this_pc, gateway, used, reserved, free.
Destinations ("where it connects to") are added at render time by the app, which already has the flow/name helpers;
this module stays light and fully testable with no network or GUI.
"""
import ipaddress

import nd_core as core

try:
    import nd_tools as T
except Exception:  # noqa: BLE001
    T = None


def _net(app):
    gw = getattr(app, "gw", None) or "192.168.0.1"
    try:
        return str(ipaddress.ip_network((getattr(app, "net", None) or (gw + "/24")), strict=False))
    except ValueError:
        try:
            return str(ipaddress.ip_network(gw + "/24", strict=False))
        except ValueError:
            return "192.168.0.0/24"


def _device_by_ip(app):
    """Map every IP a known device holds (current, extra and stale) to that device, so a used IP finds its owner even
    if the device moved. Current IP wins over a stale one for the same address."""
    cur, stale = {}, {}
    for d in (getattr(app, "devices", None) or []):
        ips_now = [d.get("ip")] + list(d.get("ips") or [])
        for ip in ips_now:
            if ip:
                cur[ip] = d
        for ip in (d.get("stale_ips") or []):
            if ip and ip not in cur:
                stale[ip] = d
    merged = dict(stale)
    merged.update(cur)   # current beats stale
    return merged, set(cur), set(stale)


def _tag_fields(app, mac):
    if not (T and mac):
        return {}
    try:
        return (T.tags_of(app.db) or {}).get(mac, {}) or {}
    except Exception:  # noqa: BLE001
        return {}


def build_rows(app):
    net = _net(app)
    gw = getattr(app, "gw", None)
    this_ip = getattr(app, "lip", None)
    try:
        nw = ipaddress.ip_network(net, strict=False)
    except ValueError:
        return [], net
    by_ip, cur_ips, stale_ips = _device_by_ip(app)
    # reserved IPs (DHCP bindings the user made on the router)
    reserved = set()
    try:
        b = app.db.get("bindings")
        if isinstance(b, dict):
            reserved = {v.get("ip") for v in b.values() if isinstance(v, dict) and v.get("ip")}
    except Exception:  # noqa: BLE001
        reserved = set()

    rows = []
    for host in nw.hosts():
        ip = str(host)
        d = by_ip.get(ip)
        if ip == this_ip:
            status, label = "this_pc", "This PC (Network Doctor)"
        elif gw and ip == gw:
            status, label = "gateway", "Router (gateway)"
        elif d is not None:
            if ip in stale_ips and ip not in cur_ips:
                status, label = "used", "Used (last seen here)"
            else:
                status, label = "used", "Used"
        elif ip in reserved:
            status, label = "reserved", "Reserved (no device now)"
        else:
            status, label = "free", "Free"
        mac = (d or {}).get("mac", "") if d else ""
        tag = _tag_fields(app, mac)
        name = (d or {}).get("name") or (this_ip == ip and "RAKESH-IT") or ""
        rows.append({
            "ip": ip,
            "last_octet": int(str(host).split(".")[-1]),
            "status": status,
            "status_label": label,
            "name": name or ("-" if status in ("free", "reserved") else ""),
            "mac": mac or "",
            "vendor": (d or {}).get("vendor", "") if d else "",
            "type": tag.get("kind") or ((d or {}).get("category", "") if d else ""),
            "dept": tag.get("dept", ""),
            "location": tag.get("location", ""),
            "port": tag.get("router_port", ""),
            "last_seen": (d or {}).get("last_seen", "") if d else "",
            "note": "",
            "_dev": d,   # kept for the app to pull live destinations; not exported
        })
    return rows, net


def summary(rows):
    """Counts for the header line."""
    used = sum(1 for r in rows if r["status"] in ("used", "this_pc", "gateway"))
    free = sum(1 for r in rows if r["status"] == "free")
    reserved = sum(1 for r in rows if r["status"] == "reserved")
    return {"total": len(rows), "used": used, "free": free, "reserved": reserved}


def free_ranges(rows):
    """Compact free ranges for the header, e.g. '.2 - .40, .60'."""
    free = [r["ip"] for r in rows if r["status"] == "free"]
    try:
        return core.collapse_ranges(free)
    except Exception:  # noqa: BLE001
        return free


# columns for the on-screen table and the Excel export (key, heading, width)
COLUMNS = [
    ("ip", "IP address", 120),
    ("status_label", "Status", 150),
    ("name", "Device name", 190),
    ("type", "Type", 120),
    ("mac", "MAC", 150),
    ("vendor", "Maker", 150),
    ("dept", "Department", 120),
    ("location", "Location", 130),
    ("port", "Router port", 100),
    ("last_seen", "Last seen", 150),
    ("dest", "Connects to (top)", 260),
]


def export_rows_for_excel(rows):
    """Plain list-of-dicts (no private keys) ready for the xlsx writer. 'dest' is filled by the app if it has flow
    data; left blank otherwise."""
    out = []
    for r in rows:
        out.append({k: r.get(k, "") for k, _h, _w in COLUMNS})
    return out
