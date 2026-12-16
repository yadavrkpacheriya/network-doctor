# -*- coding: utf-8 -*-
"""nd_identity.py - keep ONE identity for a device across name / IP / MAC changes.

Rakesh, 16 Dec: "if any name or ip changed or mac randomized changed it should auto update with same devices instead
of stale or last seen like issues". The device list is keyed by MAC, so three things make one physical device look
like a new/stale/duplicate entry:
  * IP changed      - already fine (same MAC), handled in nd_core.
  * name changed    - already fine-ish (same MAC), handled by the rename logic.
  * MAC randomized  - a phone rotating its Wi-Fi MAC gets a brand-new key, so it appears as a NEW device and the old
                      one goes stale. THIS is the real gap.

A rotating-MAC phone keeps one thing: the hostname it gives the router (its DHCP name, e.g. "Rakeshs-iPhone"), and
usually its vendor OUI family. This module computes a STABLE ID for each device from the most durable signal
available, and links a device seen under a new MAC back to the same stable id - so its tags, first-seen date and
history carry forward and the old MAC's entry is marked as the same device, not a separate stale one.

Pure logic, no I/O. Never raises on bad input.
"""


def _norm_name(s):
    return (s or "").strip().lower()


def _is_random_mac(mac):
    """A locally-administered (randomized/rotating) MAC has bit 0x02 set in its first octet. Pure; False on junk."""
    try:
        first = int((mac or "").replace("-", ":").split(":")[0], 16)
        return bool(first & 0x02)
    except (ValueError, IndexError):
        return False


def stable_id(dev):
    """A durable identity for a device, chosen from the most reliable signal it carries:
      1. a FIXED (non-random) MAC - a real network card is the most stable id there is, and it does NOT change when
         the device is renamed, so a PC rename never splits it;
      2. else (the MAC is random/rotating, or absent) a hostname the device announces (DHCP name, NetBIOS/SMB
         computer name) - this is what survives a phone's MAC rotation, so the phone keeps one identity;
      3. else the random MAC itself, then the IP - best effort when there is nothing durable.
    Returns 'mac:aa:bb:..' or 'name:rakeshs-iphone' or 'ip:192.168.0.55'. Never raises."""
    try:
        mac = (dev.get("mac") or "").lower()
        if mac and not _is_random_mac(mac):
            return "mac:" + mac                      # fixed card: stable across rename AND IP change
        nm = dev.get("names") or {}
        host = _norm_name(nm.get("dhcp") or nm.get("netbios") or nm.get("smb"))
        if host:
            return "name:" + host                    # rotating/absent MAC but a stable hostname (phones)
        if mac:
            return "mac:" + mac                       # random MAC, no name - best we can do
        ip = dev.get("ip") or (sorted(dev.get("ips") or [""])[0] if dev.get("ips") else "")
        return "ip:" + (ip or "unknown")
    except Exception:  # noqa: BLE001
        return "ip:unknown"


def resolve(devices, db, now=None):
    """Assign each device a stable id and carry forward its stored identity (tags, first_seen, prior names) from the
    db's identity store, keyed by stable id instead of raw MAC. Mutates each device dict in place, adding:
      d['stable_id']      - the durable id computed above;
      d['same_as_mac']    - (optional) a previous MAC this device was last seen under, when it changed - so the UI
                            can show "same device, new MAC" instead of a new row + a stale old row.
    Also updates db['identity'] = {stable_id: {macs:[...], first_seen, last_name, last_seen}} so a future scan links
    back. `db` is the app's persistent store; this reads/writes db['identity'] only. Returns the devices list.
    Never raises; a failure for one device leaves it with at least a stable_id."""
    ident = db.setdefault("identity", {})
    for d in devices or []:
        try:
            sid = stable_id(d)
            d["stable_id"] = sid
            rec = ident.get(sid)
            mac = (d.get("mac") or "").lower()
            name = _norm_name((d.get("names") or {}).get("netbios") or d.get("name"))
            if rec is None:
                ident[sid] = {"macs": [mac] if mac else [], "first_seen": d.get("first_seen", ""),
                              "last_name": name, "last_seen": d.get("last_seen", "")}
            else:
                macs = rec.setdefault("macs", [])
                # a NEW MAC under the same stable id = the device rotated its MAC. Record it and tell the UI.
                if mac and mac not in macs:
                    if macs:
                        d["same_as_mac"] = macs[-1]        # the MAC it was last seen under
                    macs.append(mac)
                    # keep the list short so it never grows without bound on a fast-rotating phone
                    if len(macs) > 8:
                        del macs[:-8]
                # carry forward the earliest first_seen so the device keeps its true age
                if rec.get("first_seen") and (not d.get("first_seen") or rec["first_seen"] < d["first_seen"]):
                    d["first_seen"] = rec["first_seen"]
                if name:
                    rec["last_name"] = name
                rec["last_seen"] = d.get("last_seen", rec.get("last_seen", ""))
        except Exception:  # noqa: BLE001
            d.setdefault("stable_id", "ip:unknown")
    return devices


def prune_identity(db, keep_days=90, now=None):
    """Drop identity records not seen in keep_days, so the store never grows forever. Best-effort; never raises.
    last_seen is a 'YYYY-MM-DD HH:MM' string (the app's format); records without one are kept."""
    import time
    import datetime as _dt
    ident = db.get("identity")
    if not isinstance(ident, dict):
        return
    now = now or time.time()
    cutoff = _dt.datetime.fromtimestamp(now) - _dt.timedelta(days=keep_days)
    for sid in list(ident.keys()):
        ls = (ident[sid] or {}).get("last_seen", "")
        if not ls:
            continue
        try:
            when = _dt.datetime.strptime(ls, "%Y-%m-%d %H:%M")
        except (ValueError, TypeError):
            continue
        if when < cutoff:
            del ident[sid]
