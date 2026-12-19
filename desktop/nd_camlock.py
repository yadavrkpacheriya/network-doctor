# -*- coding: utf-8 -*-
"""Why a camera's IP keeps moving, and which cameras to lock down. Pure logic - no I/O, no device calls.

Rakesh, 19 Dec: "many cameras are still changing their IP randomly ... it can't be, cameras need a fixed IP for
the NVR/DVR setup". A DHCP reservation on the router cannot hold these cameras, and that is why the usual fix
keeps failing:

  * a reservation is keyed by MAC, and the cheap CCTV boards on this network invent a NEW locally-administered
    (randomised) MAC on almost every boot - 5A:5A:02:..., 02:..., 06:..., 0A:..., 0E:... - so after a power cut
    the router sees "a brand-new device" and hands it whatever address is free;
  * others ship with a cloned / all-zero OUI (A0:00:00:..., 00:00:00:...) that several cameras share, so only
    one of them can ever hold the reservation and the rest shuffle between the leftovers.

The permanent fix is the other way round: write the address INSIDE the camera (DHCP off), so it never asks the
router for an address again. Then the NVR/DVR channel that points at that address keeps working through power
cuts, router reboots and lease expiry. This module decides WHICH cameras need that and WHY; the app does the
writing one camera at a time (nd_dvrip.set_static_ip) and verifies each one before moving on.
"""

import nd_core as core

# A MAC with the "locally administered" bit set in its first octet (second hex digit 2, 6, A or E) was made up
# by the device itself - it is not a real, burned-in, manufacturer address, so it can (and on these cameras
# does) change on the next boot.
_LOCAL_BIT_DIGITS = set("26ae")
# OUIs that are not real manufacturer prefixes - cheap CCTV boards ship cloned/blank ones.
_FAKE_OUI = ("A0:00:00", "00:00:00", "FF:FF:FF")


def mac_risk(mac):
    """Why this MAC cannot be relied on for a router reservation: "random", "cloned", "unknown" or ""."""
    m = (mac or "").strip().upper()
    if not m or len(m.split(":")) != 6:
        return "unknown"
    if m.startswith(_FAKE_OUI):
        return "cloned"
    first = m.split(":")[0]
    if len(first) == 2 and first[1].lower() in _LOCAL_BIT_DIGITS:
        return "random"
    return ""


def duplicate_macs(devices):
    """MACs claimed by more than one device in this scan - a reservation can hold only one of them."""
    seen, dupes = set(), set()
    for d in devices or []:
        m = (d.get("mac") or "").strip().upper()
        if not m:
            continue
        if m in seen:
            dupes.add(m)
        seen.add(m)
    return dupes


RISK_WHY = {
    "random": "makes up a new MAC address each time it starts, so a router reservation can never hold it",
    "cloned": "has a cloned / blank MAC address (not a real one), which several cameras share",
    "duplicate": "shares its MAC address with another device, so only one of them can hold the reservation",
    "unknown": "answers with no MAC address, so the router has nothing to reserve against",
    "": "can be held by a reservation, but a fixed IP inside the camera also survives a router reset",
}


def plan(devices, nvr_map=None, only_online=True, restore=None, bound=None):
    """Which cameras / recorders to give a fixed IP INSIDE the device, most important first.

    Returns rows: {"ip", "target", "name", "mac", "risk", "why", "on_nvr", "role", "order"}. "target" is the
    address to write into the device - normally the one it already holds, so nothing on the network moves. A
    recorder comes first (every channel points at it), then a camera that an NVR records (its channel breaks the
    moment it moves), then the rest; within each band the ones whose MAC cannot be reserved come first, then by IP.

    `restore`: {address it wandered to: address it should hold} from the IP watchdog (nd_ipwatch). Those rows
    come first of all and are written back to the address their recorder channel still points at.

    `bound`: {MAC: reserved address} from the router's reservations (db["bindings"]). This is the real intent -
    the address this camera is SUPPOSED to hold - so it beats whatever the camera happens to have grabbed. It is
    what settles a swap: when two cameras end up on each other's reserved addresses (Rakesh, 19 Dec: .13 and .14
    traded places), writing each one's reserved address inside it puts both right and keeps them there, with no
    tagging and no guessing. The one that has to GET OUT OF THE WAY is ordered first, so the address is free
    before the camera that owns it is moved in."""
    nvr_map = nvr_map or {}
    restore = restore or {}
    bound = {str(k).strip().upper(): v for k, v in (bound or {}).items() if v}
    channel_ips = {c.get("ip") for rec in nvr_map.values() for c in (rec.get("channels") or []) if c.get("ip")}
    dupes = duplicate_macs(devices)
    rows = []
    for d in devices or []:
        if d.get("category") != core.CAT_CAM:
            continue
        if only_online and not d.get("online"):
            continue
        ip = d.get("ip") or ""
        if not ip:
            continue
        mac = (d.get("mac") or "").strip().upper()
        risk = "duplicate" if mac and mac in dupes else mac_risk(mac)
        role = core.cctv_role(d)
        target = bound.get(mac) or restore.get(ip) or ip
        on_nvr = (target in channel_ips) or (ip in channel_ips)
        why = RISK_WHY.get(risk, RISK_WHY[""])
        if target != ip:
            why = (("the router reserves %s for this camera but it is sitting on %s - it will be written back "
                    "to %s" % (target, ip, target)) if bound.get(mac) else
                   ("moved here from %s by itself - it will be put back to %s, which is where its recorder "
                    "channel still points" % (target, target)))
        rows.append({"ip": ip, "target": target, "name": d.get("name") or ip, "mac": mac or "-", "risk": risk,
                     "why": why, "on_nvr": on_nvr, "role": role or "camera"})
    # Order: whoever is standing on an address somebody else owns moves FIRST, so it is free when its owner is
    # written in. Then the other corrections, then the recorders, their cameras, and the rest.
    wanted = {r["target"] for r in rows if r["target"] != r["ip"]}
    for r in rows:
        moving = r["target"] != r["ip"]
        vacating = moving and r["ip"] in wanted
        band = 0 if vacating else (1 if moving else
                                   (2 if (r["role"] == "nvr" or r["ip"] in nvr_map) else
                                    (3 if r["on_nvr"] else 4)))
        r["order"] = (band, 0 if r["risk"] else 1, core.ip_key(r["ip"]))
    rows.sort(key=lambda r: r["order"])
    return rows


def summary(rows):
    """One plain line about what the plan found."""
    if not rows:
        return "No cameras or recorders are online to lock."
    loose = [r for r in rows if r["risk"]]
    on_nvr = [r for r in rows if r["on_nvr"]]
    wrong = [r for r in rows if r["target"] != r["ip"]]
    bits = ["%d camera(s) / recorder(s) online" % len(rows)]
    if wrong:
        bits.append("%d is on the wrong address and will be put back where it belongs" % len(wrong)
                    if len(wrong) == 1 else
                    "%d are on the wrong address and will be put back where they belong" % len(wrong))
    if loose:
        bits.append("%d of them cannot be held by a router reservation (made-up, cloned or shared MAC) - those "
                    "are the ones whose IP keeps moving" % len(loose))
    if on_nvr:
        bits.append("%d are recorded on an NVR / DVR channel, which breaks when the camera moves" % len(on_nvr))
    return "; ".join(bits) + "."
