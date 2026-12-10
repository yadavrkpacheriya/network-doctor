# -*- coding: utf-8 -*-
"""
Automatic GUEST list - pure logic, no I/O.

Rakesh (10 Dec): keep a guest list that fills itself (no tagging by hand); he only reviews it, and blocks or
unblocks a device in one click when he spots one that should not be there. A "guest" is a personal device
(phone / tablet / smart-TV-style IoT) that is NOT a recognised office device and NOT office infrastructure.

What counts as a guest, decided purely from what a scan already knows about each device:
  - category is a PHONE / tablet or Smart-TV / IoT  (office PCs, cameras, NVR/DVR, switches, printers, the
    router and biometric readers are infrastructure, never "guests"), AND
  - it is NOT a KNOWN device: the person has not tagged it with a name/department, i.e. its only name is one the
    app made up (auto_name). A device Rakesh has named once (a director's phone, say) is "known" and drops off
    the guest list for good, with no block.

Each guest row carries whether it is currently BLOCKED (a router firewall rule the app added), so the UI can show
one Block / Unblock button. Everything here is a plain transform over the device list + the tags dict + the set of
blocked MACs the caller reads from the router; no sockets, no tkinter, fully unit-tested.
"""

GUEST_CATS = ("Phones / tablets", "Smart TV / IoT")   # must match nd_core.CAT_PHONE / CAT_IOT


def _norm(mac):
    return (mac or "").upper().replace("-", ":").strip()


def is_known(mac, tags):
    """A device is KNOWN once the person has tagged it with a real name (tags[mac]['name']). Auto-generated names
    don't count - those are the app guessing, not Rakesh confirming who it is."""
    t = (tags or {}).get(mac) or (tags or {}).get(_norm(mac)) or {}
    return bool((t.get("name") or "").strip())


def is_guest_device(d, tags):
    """True if device dict `d` is an automatic guest: a personal phone/tablet/IoT that the person has not named.
    Infrastructure (PCs, cameras, NVR/DVR, switches, printers, router, biometric) is never a guest."""
    if not d or not d.get("mac"):
        return False
    if (d.get("category") or "") not in GUEST_CATS:
        return False
    if is_known(d.get("mac"), tags):
        return False
    return True


def guest_rows(devices, tags, blocked_macs=(), online_only=False):
    """Build the guest list. `blocked_macs` is the set of MACs currently blocked on the router (normalised or not).
    Returns one row per guest device, newest-first by first_seen, each:
      {mac, name, ip, vendor, category, first_seen, online, blocked, random}
    `name` is the best label we have (the person's tag if any - but a tagged device isn't a guest, so in practice
    this is the auto name / vendor), never blank. online_only drops offline guests from the list."""
    blocked = {_norm(m) for m in (blocked_macs or ())}
    rows = []
    for d in devices or []:
        if not is_guest_device(d, tags):
            continue
        if online_only and not d.get("online"):
            continue
        mac = d.get("mac")
        name = (d.get("name") or "").strip() or (d.get("vendor") or "").strip() or "guest device"
        rows.append({
            "mac": mac,
            "name": name,
            "ip": d.get("ip", ""),
            "vendor": d.get("vendor", ""),
            "category": d.get("category", ""),
            "first_seen": d.get("first_seen", ""),
            "online": bool(d.get("online")),
            "blocked": _norm(mac) in blocked,
            "random": bool(d.get("random")),
        })
    # online first, then most-recently-first-seen, so a brand-new guest is easy to spot at the top
    rows.sort(key=lambda r: (not r["online"], r.get("first_seen") or ""), reverse=False)
    rows.sort(key=lambda r: (r.get("first_seen") or ""), reverse=True)
    rows.sort(key=lambda r: not r["online"])     # online block on top, keeping the first-seen order within
    return rows


def summary(rows):
    """One-line counts for the tab header: how many guests, how many online now, how many blocked."""
    n = len(rows)
    online = sum(1 for r in rows if r["online"])
    blocked = sum(1 for r in rows if r["blocked"])
    return {"total": n, "online": online, "blocked": blocked}
