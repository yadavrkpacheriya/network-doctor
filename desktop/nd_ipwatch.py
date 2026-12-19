# -*- coding: utf-8 -*-
"""Camera / recorder IP watchdog - notice the moment one moves, and say exactly what it broke. Pure logic.

Rakesh, 19 Dec: "it is random IP change so I am not sure which will change the IP and how many days - today only
one NVR .13 changed its IP to .11 automatically." Locking the address inside each camera (nd_camlock) stops it
happening, but it cannot be done to a camera with no saved login, and a camera that is replaced or factory-reset
starts asking the router again. So the app also WATCHES: every scan it compares what each camera holds now with
the address it is supposed to hold, and reports the difference by itself instead of waiting to be noticed.

What it can tell apart:
  * moved   - the same physical device now answers on a different address (its recorder channel is now blind);
  * taken   - the address a known camera should hold is answered by a DIFFERENT device (the classic effect of a
              randomised MAC: the router hands the lease to whoever asked first after a power cut).

A camera that is simply off is NOT reported here - "stopped answering" already covers that, and reporting it
twice is how a list fills up with noise.

Identity: a camera here cannot be followed by MAC (these boards invent a new one on most boots), so each watched
address remembers the most durable thing the device carries - its stable id, then its serial, then its name.
"""

import time

import nd_core as core

STORE = "cam_ips"            # db[STORE] = {"<ip>": {"id","name","mac","serial","since","locked"}}


def identity(d):
    """The most durable handle this camera carries, for following it across an address change."""
    for key in ("serial", "stable_id"):
        v = str(d.get(key) or "").strip()
        if v and v != "ip:unknown":
            return key[0] + ":" + v.lower()
    # A name the USER gave is durable. A name the app invented is not: auto_name() builds it from the address
    # ("XMeye Camera .12"), so it changes with the very move we are trying to follow.
    name = str(d.get("name") or "").strip().lower()
    if name and not d.get("auto_name"):
        return "n:" + name
    mac = str(d.get("mac") or "").strip().upper()
    return ("m:" + mac) if mac else ""


def _watchable(d):
    return (d.get("category") == core.CAT_CAM and d.get("online") and d.get("ip")
            and identity(d))


def channel_of(nvr_map, ip):
    """(recorder ip, channel number) this address is recorded on, or (None, None)."""
    for nvr_ip, rec in (nvr_map or {}).items():
        for c in rec.get("channels") or []:
            if c.get("ip") == ip:
                return nvr_ip, c.get("chan")
    return None, None


STALE_DAYS = 14          # a camera not seen for this long is forgotten rather than reported against


def _untrusted(rec):
    """True when the only handle this record has is a made-up MAC - such a device cannot be followed between
    boots at all, so a mismatch on its old address proves nothing and must not be reported."""
    ident = str(rec.get("id") or "")
    if not ident.startswith("m:"):
        return False
    try:
        return bool(int(ident[2:].split(":")[0], 16) & 0x02)
    except (ValueError, IndexError):
        return True


def check(expect, devices, nvr_map=None, now=None, stale_days=STALE_DAYS):
    """Compare the watched addresses with what the scan found.

    `expect`: the stored {ip: record} (db[STORE]); it is NOT modified - an updated copy is returned.
    Returns (new_expect, events). Each event:
        {"kind": "moved"|"taken", "name", "old_ip", "new_ip", "mac", "locked", "nvr", "chan", "detail"}
    """
    now = now or time.time()
    cutoff = now - stale_days * 86400
    expect = {ip: r for ip, r in (expect or {}).items()
              if not r.get("seen") or r.get("seen") >= cutoff}
    live = [d for d in (devices or []) if _watchable(d)]
    by_id = {}
    for d in live:
        by_id.setdefault(identity(d), d)
    holder = {d["ip"]: d for d in live}
    events, moved_from = [], set()

    for ip, rec in sorted(expect.items(), key=lambda kv: core.ip_key(kv[0])):
        ident = rec.get("id") or ""
        cur = by_id.get(ident)
        nvr_ip, chan = channel_of(nvr_map, ip)
        if cur and cur.get("ip") != ip:
            events.append({"kind": "moved", "name": rec.get("name") or cur.get("name") or ip,
                           "old_ip": ip, "new_ip": cur.get("ip"), "mac": cur.get("mac") or "",
                           "locked": bool(rec.get("locked")), "nvr": nvr_ip, "chan": chan,
                           "detail": "it is answering on %s now" % cur.get("ip")})
            moved_from.add(ip)
            continue
        if cur is None and ip in holder and not _untrusted(rec):
            other = holder[ip]
            events.append({"kind": "taken", "name": rec.get("name") or ip, "old_ip": ip, "new_ip": "",
                           "mac": other.get("mac") or "", "locked": bool(rec.get("locked")),
                           "nvr": nvr_ip, "chan": chan,
                           "detail": "%s is answering on this address now" % (other.get("name") or "another device")})

    # the new picture: every live camera keeps/starts a record at the address it holds right now
    for ip in moved_from:
        expect.pop(ip, None)
    for d in live:
        ip, ident = d["ip"], identity(d)
        old = next((r for r in expect.values() if r.get("id") == ident), None)
        expect[ip] = {"id": ident, "name": d.get("name") or ip, "mac": (d.get("mac") or "").upper(),
                      "serial": str(d.get("serial") or ""), "since": (old or {}).get("since") or now,
                      "locked": bool((old or {}).get("locked")), "seen": now}
    # drop a record whose address is now held by a different camera's record
    for ip in list(expect):
        if ip in holder and expect[ip].get("id") != identity(holder[ip]):
            expect.pop(ip, None)
    return expect, events


def mark_locked(expect, ip, locked=True):
    """Remember that this address was written INSIDE the device, so a later move is a real fault, not a lease."""
    rec = dict((expect or {}).get(ip) or {})
    if not rec:
        return expect
    rec["locked"] = bool(locked)
    out = dict(expect)
    out[ip] = rec
    return out


def issues(events):
    """The scan-issue rows (same shape as nd_core.analyse) for the Problems list."""
    out = []
    moved = [e for e in events if e["kind"] == "moved"]
    taken = [e for e in events if e["kind"] == "taken"]
    if moved:
        items = []
        for e in moved:
            where = (" - recorded on NVR %s channel %s, which is blind until it is pointed at the new address"
                     % (e["nvr"], e["chan"])) if e.get("nvr") else ""
            items.append("%s moved from %s to %s%s" % (e["name"], e["old_ip"], e["new_ip"], where))
        out.append({"sev": "warning" if any(e.get("nvr") or e.get("locked") for e in moved) else "info",
                    "title": "%d camera/recorder changed its IP by itself" % len(moved),
                    "detail": "These devices are answering on a different address than the one they held before. "
                              "A camera that moves breaks the recorder channel pointing at it, and the address it "
                              "left can be handed to something else. The usual cause here is a made-up or cloned "
                              "MAC that no DHCP reservation can hold.",
                    "fix": "Cameras & DVR / NVR > 'Stop cameras changing their IP' writes the address inside the "
                           "camera so the router can never move it again. Put a moved camera back from the same "
                           "screen, then re-point its recorder channel if it has one.",
                    "items": items})
    if taken:
        out.append({"sev": "warning",
                    "title": "%d camera address was taken by another device" % len(taken),
                    "detail": "An address a camera is supposed to hold is answered by something else now - what "
                              "happens when a camera with a randomised MAC asks for a lease after a power cut and "
                              "the router gives its old address away.",
                    "fix": "Lock the camera's address inside the camera (Cameras & DVR / NVR > 'Stop cameras "
                           "changing their IP'), and give the other device a different address.",
                    "items": ["%s should hold %s - %s" % (e["name"], e["old_ip"], e["detail"]) for e in taken]})
    return out


def alert_lines(events):
    """One short alert line per event, for the Alerts log."""
    out = []
    for e in events:
        tail = (" (NVR %s channel %s records it)" % (e["nvr"], e["chan"])) if e.get("nvr") else ""
        if e["kind"] == "moved":
            out.append("%s changed its IP by itself: %s -> %s%s" % (e["name"], e["old_ip"], e["new_ip"], tail))
        else:
            out.append("%s should be on %s but %s%s" % (e["name"], e["old_ip"], e["detail"], tail))
    return out
