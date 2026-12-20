# -*- coding: utf-8 -*-
"""Assemble the phone-agent reports into one list for the mobile admin app's "Phone details" menu.

The phone agent (phone-agent/, package com.pacheriya.nd_agent) posts the SAME report files the PC agent does,
to the same key-authenticated /api/agent, but marked kind="phone":
  pc-<dev>.json     - registration + last location (lat/lon/site/battery/owner/dept)
  usage-<dev>.json  - per-app foreground seconds + data bytes (the WhatsApp/Instagram/... list)
  conn-<dev>.json   - call + SMS METADATA only (numbers, direction, time, duration/count; never content)
  activity-<dev>.csv- the day's location trail

This module reads those for one device id each and hands the mobile app a compact dict. It is pure parsing so
it is unit-tested; the app only wires it into the /api/state snapshot. Nothing here invents data - a phone
that never sent usage simply has no apps list.
"""
import csv as _csv
import glob
import io
import json
import os


def _files(folder, pattern):
    return glob.glob(os.path.join(folder or "", pattern))


def is_phone_report(data):
    return isinstance(data, dict) and str(data.get("kind") or "").lower() == "phone"


def _load(path):
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            d = json.load(fh)
        return d if isinstance(d, dict) else None
    except Exception:  # noqa: BLE001
        return None


def _dev_of(path, prefix):
    base = os.path.basename(path)
    stem = base[len(prefix):] if base.startswith(prefix) else base
    for ext in (".json", ".csv"):
        if stem.endswith(ext):
            stem = stem[: -len(ext)]
    return stem


def _trail_tail(path, rows=200):
    """The last <rows> lines of a trail csv as dicts, newest last. Never raises."""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            text = fh.read()
        r = list(_csv.DictReader(io.StringIO(text)))
        return r[-rows:]
    except Exception:  # noqa: BLE001
        return []


def phones(folder):
    """One entry per phone device, newest-seen first:
      {id, name, owner, dept, model, battery, site, lat, lon, last_seen, agent,
       apps:[{name,package,seconds,rx_bytes,tx_bytes}], calls:{summary...}, trail_points:n}
    """
    out = []
    for path in _files(folder, "pc-*.json"):
        data = _load(path)
        if not is_phone_report(data):
            continue
        dev = data.get("pc") or _dev_of(path, "pc-")
        usage = _load(os.path.join(folder, "usage-%s.json" % dev)) or {}
        conn = _load(os.path.join(folder, "conn-%s.json" % dev)) or {}
        trail_path = os.path.join(folder, "activity-%s.csv" % dev)
        trail = _trail_tail(trail_path) if os.path.exists(trail_path) else []
        events_path = os.path.join(folder, "events-%s.csv" % dev)
        events = _trail_tail(events_path, rows=60) if os.path.exists(events_path) else []
        apps = usage.get("apps") if isinstance(usage.get("apps"), list) else []
        # recent map points come from the pc report (compact, last ~20); fall back to the trail csv tail
        pts = data.get("trail") if isinstance(data.get("trail"), list) else []
        out.append({
            "id": dev,
            "name": data.get("pc") or dev,
            "owner": data.get("owner", ""),
            "dept": data.get("dept", ""),
            "model": data.get("model", ""),
            "os": data.get("os", ""),
            "battery": data.get("battery", -1),
            "site": data.get("site", ""),
            "lat": data.get("lat"),
            "lon": data.get("lon"),
            "last_seen": data.get("time", ""),
            "fix_time": data.get("fix_time", ""),
            "agent": data.get("agent", ""),
            "apps": apps,
            "calls": conn.get("summary", {}) if isinstance(conn.get("summary"), dict) else {},
            "calls_detail": conn.get("calls", []) if isinstance(conn.get("calls"), list) else [],
            "sms_detail": conn.get("sms", []) if isinstance(conn.get("sms"), list) else [],
            "content": conn.get("content", ""),       # "metadata-only" marker, shown in the app
            "trail_points": len(trail),
            "trail": pts,                               # recent lat/lon points for the admin map
            "events": list(reversed(events)),           # activity log newest-first: app opens, blocks, arrive/leave
            "mtime": os.path.getmtime(path) if os.path.exists(path) else 0,
        })
    out.sort(key=lambda p: p.get("mtime", 0), reverse=True)
    for p in out:
        p.pop("mtime", None)
    return out


def summary_line(ph):
    """One plain line for a phone row in the list."""
    where = ("at " + ph["site"]) if ph.get("site") else "away from office sites"
    batt = ("%d%%" % ph["battery"]) if isinstance(ph.get("battery"), int) and ph["battery"] >= 0 else "?"
    c = ph.get("calls") or {}
    calls = (c.get("calls_in", 0) or 0) + (c.get("calls_out", 0) or 0)
    return "%s - %s, battery %s, %d app(s), %d call(s) logged" % (
        ph.get("name", "?"), where, batt, len(ph.get("apps") or []), calls)
