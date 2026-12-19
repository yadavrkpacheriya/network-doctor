# -*- coding: utf-8 -*-
"""Exactly WHICH cameras are missing right now, and where to look for each one. Pure logic - no I/O.

Rakesh, 19 Dec: "six cameras are off but can't find it - total 43 cameras and 3 NVR/DVR should be running but
only 40 live now". The count is easy; naming the six is the work, and doing it by eye across 46 rows is how an
afternoon disappears.

The app already holds everything needed to answer it, in three places that have never been put together:
  * the recorders' channel maps  - every camera IP a recorder expects, and on which channel;
  * the device history           - every camera seen on this network before, with the day it was last seen;
  * this scan                    - what answered just now.
Anything in the first two that is not in the third is missing, and each one is reported with its name, its
channel, how long it has been gone and the switch port it was last seen on, so it can be walked to.
"""

import time

import nd_core as core


def _day_age(stamp, now=None):
    """Days since 'YYYY-MM-DD ...' (or '') - None when it cannot be read."""
    txt = str(stamp or "").strip()[:10]
    if not txt:
        return None
    try:
        then = time.mktime(time.strptime(txt, "%Y-%m-%d"))
    except (ValueError, OverflowError):
        return None
    return max(0, int(((now or time.time()) - then) // 86400))


def expected(db, devices=None, seen_within_days=30, now=None):
    """Every camera / recorder this network should have: {ip: {"ip","name","nvr","chan","last_seen","port"}}.

    Built from the recorders' channel maps (a camera a recorder records is expected even if the app has never
    scanned it) and from the device history (any CCTV device seen in the last `seen_within_days`)."""
    out = {}
    for nvr_ip, rec in ((db or {}).get("nvr_map") or {}).items():
        out.setdefault(nvr_ip, {"ip": nvr_ip, "name": rec.get("name") or nvr_ip, "nvr": "", "chan": None,
                                "last_seen": "", "port": "", "role": "nvr"})
        for c in rec.get("channels") or []:
            ip = c.get("ip")
            if not ip:
                continue
            e = out.setdefault(ip, {"ip": ip, "name": c.get("name") or "", "nvr": "", "chan": None,
                                    "last_seen": "", "port": "", "role": "camera"})
            e["nvr"], e["chan"] = nvr_ip, c.get("chan")
    hist = (db or {}).get("devices") or {}
    tags = (db or {}).get("tags") or {}
    for mac, h in hist.items():
        if not isinstance(h, dict):
            continue
        cat = h.get("category") or h.get("prev_cat") or ""
        kind = str((tags.get(mac) or {}).get("kind") or "").lower()
        if cat != core.CAT_CAM and "camera" not in kind and "dvr" not in kind and "nvr" not in kind:
            continue
        age = _day_age(h.get("last_seen"), now)
        if age is None or age > seen_within_days:
            continue
        ip = h.get("ip") or h.get("last_ip") or ""
        if not ip:
            continue
        e = out.setdefault(ip, {"ip": ip, "name": "", "nvr": "", "chan": None, "last_seen": "", "port": "",
                                "role": "nvr" if ("dvr" in kind or "nvr" in kind) else "camera"})
        e["last_seen"] = e["last_seen"] or h.get("last_seen", "")
        e["name"] = e["name"] or (tags.get(mac) or {}).get("name") or h.get("name") or ""
        e["mac"] = mac
    for d in (devices or []):
        ip = d.get("ip")
        if ip in out and d.get("name"):
            out[ip]["name"] = out[ip]["name"] or d["name"]
    return out


def missing(db, devices, seen_within_days=30, now=None):
    """The cameras / recorders that should be here and are not, worst first.

    Returns (rows, counts). rows: [{ip, name, role, nvr, chan, last_seen, days, port, why}].
    counts: {"expected", "live", "missing", "cameras_live", "nvr_live"}."""
    live_ips = {d.get("ip") for d in (devices or []) if d.get("online") and d.get("ip")}
    want = expected(db, devices, seen_within_days, now)
    rows = []
    for ip, e in want.items():
        if ip in live_ips:
            continue
        days = _day_age(e.get("last_seen"), now)
        why = []
        if e.get("nvr"):
            why.append("recorded on %s channel %s - that channel is blind" % (e["nvr"], e.get("chan")))
        if days is not None:
            why.append("last seen %s (%d day(s) ago)" % (e.get("last_seen", "")[:10], days))
        elif not e.get("nvr"):
            why.append("has not answered this scan")
        rows.append(dict(e, days=days if days is not None else 0,
                         why="; ".join(why) or "has not answered this scan"))
    # a recorder first (every one of its channels goes with it), then the ones gone longest, then by address
    rows.sort(key=lambda r: (0 if r.get("role") == "nvr" else 1, -(r.get("days") or 0), core.ip_key(r["ip"])))
    live_cams = [d for d in (devices or []) if d.get("online") and d.get("category") == core.CAT_CAM]
    nvr_live = sum(1 for d in live_cams if core.cctv_role(d) == "nvr")
    counts = {"expected": len(want), "live": len(want) - len(rows), "missing": len(rows),
              "cameras_live": len(live_cams) - nvr_live, "nvr_live": nvr_live}
    return rows, counts


def summary(rows, counts):
    """One plain line naming the gap."""
    if not rows:
        return ("Every camera and recorder this network knows about is answering: %d live (%d camera(s), %d "
                "recorder(s))." % (counts.get("live", 0), counts.get("cameras_live", 0),
                                   counts.get("nvr_live", 0)))
    never = [r for r in rows if not r.get("last_seen")]
    bit = (" %d of them have never been scanned by this PC - they are known only from a recorder's channel "
           "list, so they may have been off since before Network Doctor was installed." % len(never)) if never \
        else ""
    return ("%d missing: %d of the %d cameras and recorders this network expects are not answering.%s"
            % (len(rows), len(rows), counts.get("expected", 0), bit))
