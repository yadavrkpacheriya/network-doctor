# -*- coding: utf-8 -*-
"""Find the device that is giving out a SECOND IP range on the office network. Pure parsing - no I/O.

Rakesh, 19 Dec: his Pixel, set to DHCP on FANAIR_OFFICE, came up with 172.16.0.2 / 255.255.0.0 while the office
is 192.168.0.0/24. The office router cannot give out an address like that, so another device answered the
phone's DHCP request first - an access point left in "router" mode with its own DHCP server is the usual cause.

Nothing on the phone shows which device did it, and a scan of 192.168.0.x can never see 172.16.x either. The
router can: whatever carries that traffic has to pass its bridge, so the foreign address shows up in the
router's ARP table with the MAC behind it, and the bridge host table says which physical PORT that MAC is on.
This module turns those three RouterOS listings into a plain answer: which device, which port, what to change.

Keeping it pure means the whole chain is tested against real RouterOS output instead of a live router.
"""

import ipaddress
import re

# What to ask the router for, as API paths (no script permission needed, works on RouterOS 6 and 7) with the
# equivalent terminal command as a fallback. Read-only: nothing here changes a setting.
READS = (
    ("arp", "/ip/arp/print", "/ip arp print detail without-paging"),
    ("hosts", "/interface/bridge/host/print", "/interface bridge host print detail without-paging"),
    ("leases", "/ip/dhcp-server/lease/print", "/ip dhcp-server lease print detail without-paging"),
    ("neighbors", "/ip/neighbor/print", "/ip neighbor print detail without-paging"),
)

_MAC = re.compile(r"((?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2})")
_IP = re.compile(r"\b((?:\d{1,3}\.){3}\d{1,3})\b")
_FIELD = re.compile(r'([a-z-]+)=("[^"]*"|\S+)')


def _entries(text):
    """RouterOS listings -> a list of {field: value}.

    Takes either what the API hands back (already a list of dicts - this is the path the app uses, because the
    API needs no script permission and no :execute, which is where the terminal route fails on RouterOS 6) or
    the text of a 'print detail' command, for a router read by hand or pasted in."""
    if isinstance(text, (list, tuple)):
        return [{str(k): ("" if v is None else str(v)) for k, v in (e or {}).items()}
                for e in text if isinstance(e, dict)]
    out, cur = [], None
    for raw in (text or "").splitlines():
        line = raw.strip()
        if not line:
            continue
        if re.match(r"^\d+\s", line) or re.match(r"^\d+$", line):
            if cur:
                out.append(cur)
            cur = {}
            line = re.sub(r"^\d+\s*", "", line)
        if cur is None:
            continue
        for k, v in _FIELD.findall(line):
            cur.setdefault(k, v.strip('"'))
    if cur:
        out.append(cur)
    return out


def _outside(ip, office_net):
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private and a not in ipaddress.ip_network(office_net, strict=False)
    except ValueError:
        return False


def find(reads, office_net, devices=None):
    """reads: {"arp": <text>, "hosts": <text>, "leases": <text>, "neighbors": <text>} straight from the router.

    Returns {"foreign": [...], "culprits": [...], "ranges": [...], "summary": str}:
      foreign  - every address seen that is private but NOT on the office network, with its MAC and interface
      culprits - the device(s) most likely running the second DHCP server: the MAC that the foreign addresses
                 sit behind, named from the scan where we know it, with the bridge PORT it is plugged into
    """
    office_net = office_net or "192.168.0.0/24"
    by_mac_name = {}
    for d in (devices or []):
        m = (d.get("mac") or "").upper()
        if m:
            by_mac_name[m] = d.get("name") or d.get("ip") or ""
    foreign, macs = [], {}
    for e in _entries(reads.get("arp", "")):
        ip, mac = e.get("address", ""), (e.get("mac-address", "") or "").upper()
        if ip and _outside(ip, office_net):
            foreign.append({"ip": ip, "mac": mac, "where": e.get("interface", "")})
            if mac:
                macs[mac] = macs.get(mac, 0) + 1
    for e in _entries(reads.get("leases", "")):
        ip, mac = e.get("address", ""), (e.get("mac-address", "") or "").upper()
        if ip and _outside(ip, office_net):
            foreign.append({"ip": ip, "mac": mac, "where": "a DHCP lease on the router"})
    # which physical port each suspect MAC is on
    port = {}
    for e in _entries(reads.get("hosts", "")):
        mac = (e.get("mac-address", "") or "").upper()
        if mac and e.get("on-interface"):
            port.setdefault(mac, e["on-interface"])
    # Who is the SERVER, not just a victim: the device holding the first address of that range (x.x.x.1 - a
    # DHCP server is nearly always the gateway it hands out) comes first, then whoever is seen most. Without
    # this the phone that was GIVEN 172.16.0.2 could be named instead of the box that gave it out.
    culprits = []
    for mac, n in macs.items():
        ips = sorted({f["ip"] for f in foreign if f["mac"] == mac})
        gateway = any(ip.endswith(".1") for ip in ips)
        culprits.append({"mac": mac, "seen": n, "port": port.get(mac, ""), "gateway": gateway,
                         "name": by_mac_name.get(mac, ""), "ips": ips})
    culprits.sort(key=lambda c: (0 if c["gateway"] else 1, -c["seen"], c["mac"]))
    ranges = sorted({str(ipaddress.ip_network(f["ip"] + "/16", strict=False)) for f in foreign
                     if _IP.fullmatch(f["ip"])})
    if not foreign:
        summary = ("Nothing on another IP range is reaching the router right now. If a phone still shows an "
                   "address outside %s, connect it to that Wi-Fi and run this again while it is connected - the "
                   "address only appears here while the device is on." % office_net)
    else:
        who = culprits[0] if culprits else {}
        summary = ("%d address(es) outside your office network (%s) are on the network: %s. They sit behind %s%s%s. "
                   "That device is answering DHCP requests with a range of its own - switch it to Access Point / "
                   "Bridge mode and turn its own DHCP server OFF, so every device gets its address from the "
                   "office router."
                   % (len(foreign), office_net, ", ".join(sorted({f["ip"] for f in foreign})[:6]),
                      who.get("name") or who.get("mac") or "an unknown device",
                      " (%s)" % who["mac"] if who.get("name") and who.get("mac") else "",
                      " on switch port %s" % who["port"] if who.get("port") else ""))
    return {"foreign": foreign, "culprits": culprits, "ranges": ranges, "summary": summary}


def gateway_impostors(reads, gw, gw_mac=""):
    """Anything other than the router answering for the router's own address.

    Rakesh, 19 Dec: "my manageable switches and routers are getting DHCP IP 0.1 and the MikroTik gets a conflict
    - two hours wasted". A managed switch that is reset, or that fails to get a lease, falls back to its factory
    address, and on TP-Link / Tenda gear that factory address IS 192.168.0.1 - the router's. Two devices then
    answer for the gateway and the whole office drops in and out until one is unplugged.

    Returns [{mac, port, where}] - every MAC seen holding the gateway address that is not the router's."""
    want = (gw or "").strip()
    mine = (gw_mac or "").strip().upper()
    if not want:
        return []
    port = {}
    for e in _entries(reads.get("hosts", "")):
        mac = (e.get("mac-address", "") or "").upper()
        if mac and e.get("on-interface"):
            port.setdefault(mac, e["on-interface"])
    out, seen = [], set()
    for key in ("arp", "leases", "neighbors"):
        for e in _entries(reads.get(key, "")):
            if e.get("address", "") != want:
                continue
            mac = (e.get("mac-address", "") or "").upper()
            if not mac or mac == mine or mac in seen:
                continue
            seen.add(mac)
            out.append({"mac": mac, "port": port.get(mac, ""), "where": key})
    return out


def gateway_lock(gw, gw_mac, bridge="bridge"):
    """RouterOS commands so ONLY the router may answer for the gateway address, and the undo for them.

    This is the surgical version of gateway protection: it drops ARP that claims the gateway's address from any
    MAC except the router's, on the bridge. Unlike turning the whole bridge to arp=reply-only, it needs no
    reservations and cannot cut off a device that has none - it only silences whatever is pretending to be the
    router. A switch that fell back to the factory 192.168.0.1 stops breaking the office the moment this is on;
    give it an address of its own afterwards and it comes back as a normal device."""
    if not gw or not gw_mac:
        return "", ""
    mac = gw_mac.strip().upper()
    tag = "ND guard: only the router may be %s" % gw
    clean = ':do {/interface bridge filter remove [find where comment="%s"]} on-error={}' % tag
    apply_text = "\n".join([
        "# Only the router may answer for %s. Anything else claiming it (a managed switch that fell back to its" % gw,
        "# factory address, a spare router) is dropped at the bridge, so the office stops flapping.",
        clean,
        '/interface bridge filter add chain=forward mac-protocol=arp arp-src-address=%s '
        'src-mac-address=!%s/FF:FF:FF:FF:FF:FF action=drop comment="%s"' % (gw, mac, tag),
        '/interface bridge filter add chain=input mac-protocol=arp arp-src-address=%s '
        'src-mac-address=!%s/FF:FF:FF:FF:FF:FF action=drop comment="%s"' % (gw, mac, tag),
    ])
    return apply_text, "\n".join(["# Undo: let any device answer for %s again" % gw, clean])


def reservations(leases_text, office_net="", devices=None):
    """Every fixed (static) reservation the router holds: {ip, mac, name, comment, live_name, mismatch}.

    `mismatch` is True when the device currently answering on that address is NOT the one the reservation is
    for - exactly the case that swapped .13 and .14, and the case where a reservation kept for a phone ("Admin"
    on .11) is being used by a camera."""
    live = {}
    for d in (devices or []):
        if d.get("ip"):
            live[d["ip"]] = {"name": d.get("name") or "", "mac": (d.get("mac") or "").upper()}
    out = []
    for e in _entries(leases_text or ""):
        if (e.get("dynamic") or "").lower() == "true":
            continue
        ip, mac = e.get("address", ""), (e.get("mac-address", "") or "").upper()
        if not ip:
            continue
        now = live.get(ip) or {}
        out.append({"ip": ip, "mac": mac, "comment": e.get("comment", ""), "id": e.get(".id", ""),
                    "live_name": now.get("name", ""), "live_mac": now.get("mac", ""),
                    "mismatch": bool(now.get("mac") and mac and now["mac"] != mac)})
    out.sort(key=lambda r: [int(x) for x in r["ip"].split(".")] if _IP.fullmatch(r["ip"]) else [999])
    return out
