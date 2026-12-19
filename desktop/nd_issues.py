# -*- coding: utf-8 -*-
"""Recurring-issue tracker - pure, no I/O.

Groups the alert log into real *problems* (same kind on the same device), counts how often each comes back,
and separates the ones the app keeps fixing from the ones it can't. The ones it can't fix on its own are the
list worth a permanent root-cause fix - with Claude's help when needed. Everything here is plain data
transforms over the alert items AlertLog already stores (kind, ip, title, fix, count, status, t, last).
"""

import time


def signature(item):
    """What makes two alerts 'the same problem': its kind plus the device it's about (IP). Falls back to the
    title when there's no IP, so e.g. a router-wide issue still groups."""
    kind = item.get("kind") or "other"
    dev = item.get("ip") or item.get("title") or ""
    return kind + "|" + dev


def group(items, now=None, days=1):
    """Collapse the alert items into one row per problem within the last `days` days. Each row:
    {sig, kind, title, ip, fix, count (total times seen), hits (distinct log entries), first, last,
     open (still unresolved), status}. Sorted most-frequent first."""
    now = now or time.time()
    cutoff = now - days * 86400
    by = {}
    for x in items:
        if (x.get("last") or x.get("t") or 0) < cutoff:
            continue
        sig = signature(x)
        g = by.get(sig)
        if g is None:
            g = by[sig] = {"sig": sig, "kind": x.get("kind", "other"), "title": x.get("title", ""),
                           "ip": x.get("ip", ""), "fix": x.get("fix", ""), "count": 0, "hits": 0,
                           "first": x.get("t", now), "last": x.get("last", now), "open": False,
                           "item": x.get("item", ""), "detail": x.get("detail", "") or x.get("text", "")}
        g["count"] += x.get("count", 1)
        g["hits"] += 1
        g["first"] = min(g["first"], x.get("t", now))
        # keep the NEWEST occurrence's detail so a verdict reflects the current state, not the first time
        if (x.get("last") or x.get("t") or 0) >= g["last"]:
            g["detail"] = x.get("detail", "") or x.get("text", "") or g["detail"]
            g["item"] = x.get("item", "") or g["item"]
        g["last"] = max(g["last"], x.get("last", now))
        # "Still open" means it STILL WANTS THE USER - open, or needs_you (a real condition only a person can
        # settle). An alert that was closed as acknowledged / contained / fixed is handled and must not keep the
        # "keeps coming back - needs a permanent fix" banner alive: Rakesh, 19 Dec got that banner for two
        # problems whose every log entry already read [acknowledged].
        if x.get("status", "open") in ("open", "needs_you", ""):
            g["open"] = True
    rows = sorted(by.values(), key=lambda r: r["count"], reverse=True)
    for r in rows:
        r["status"] = "still open" if r["open"] else "auto-fixed"
    return rows


# Kinds that are OBSERVATIONS, not faults the app can fix - they must never enter the recurring / "needs a
# permanent fix" / Send-to-Claude pipeline (Rakesh, 19 Nov: 10 of 12 "recurring issues" were just phones/PCs
# using Facebook/Instagram/Google - normal usage the app can't and shouldn't "fix", so they piled up as open).
# These still show in the Usage view; they just aren't treated as unsolved problems.
INFORMATIONAL_KINDS = {"other", "bandwidth_hog", "usage", "heavy_usage", "top_talker", "device_spike", "big_user"}


def _is_fixable(row):
    """A row the app could actually act on - excludes pure usage/bandwidth observations. A usage alert can be
    tagged fixable by the recipe (row['actionable'] True) if it ever maps to a real fix; by default it is not."""
    if row.get("actionable"):
        return True
    return (row.get("kind") or "other") not in INFORMATIONAL_KINDS


def beacon_fleet(items):
    """How many DISTINCT office PCs phone home to each outside destination (and each /24), read from the beacon
    alerts themselves. A destination shared by many PCs is a shared service, not malware - judge_alert uses this
    to clear the recurring beacons the static IP lists can't name (Rakesh, 14 Dec: the 72.154.7.x / 171.33.x
    phone-homes kept sitting on the Send-to-Claude banner). The alert text is 'PCNAME: Steady phone-home to <IP>'."""
    import re
    by_ip, by_net = {}, {}
    for x in items or []:
        if (x.get("kind") or "") != "beacon":
            continue
        t = x.get("text", "") or ""
        pcm = re.match(r"\s*([A-Za-z0-9][A-Za-z0-9_.\-]{1,40}):", t)
        pc = (pcm.group(1).lower() if pcm else (x.get("pc") or "")).strip().lower()
        ipm = re.search(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", (x.get("ip") or "") + " " + t)
        if not pc or not ipm:
            continue
        ip = ipm.group(1)
        by_ip.setdefault(ip, set()).add(pc)
        by_net.setdefault(ip.rsplit(".", 1)[0], set()).add(pc)
    return {"ip": {k: len(v) for k, v in by_ip.items()},
            "net": {k: len(v) for k, v in by_net.items()}}


def _is_bare_beacon(row):
    """A beacon that names ONLY an outside address - no program (.exe), no bad-score / named-bad marker. The app
    itself only ever calls this 'a lead, not a confirmed breach', and there is nothing to permanently FIX: no
    program to remove, no code to change. So it must not sit on the 'needs a permanent fix' / Send-to-Claude list
    (Rakesh, 14 Dec: these beacons keep showing there even after I asked to clear them). It still appears in the
    normal Alerts with its verdict, so nothing is hidden."""
    if (row.get("kind", "") or "") != "beacon":
        return False
    blob = ((row.get("text", "") or "") + " " + (row.get("detail", "") or "")).lower()
    if ".exe" in blob:
        return False
    if any(s in blob for s in ("confirmed", "known bad", "boltdownloader", "virtucontainer", "high risk",
                               "score 1", "score 2", "score 9", "hidden", "encoded", "unsigned", "rogue")):
        return False
    return True


def _is_false_alarm(row, fleet=None):
    """True when the app's own verdict says this recurring 'problem' is almost certainly a FALSE alarm - a clean
    power cut counted as a crash, a warm-but-healthy SSD, a fleet-wide shared-service beacon, etc. (Rakesh, 10 &
    14 Dec: the same false crash/disk/beacon items kept showing on the 'needs a permanent fix' banner even after
    the app learned they were false). We never put a likely-false item on the recurring / Send-to-Claude list; it
    still shows in the normal alerts with its 'Likely FALSE alarm' label, so nothing is hidden."""
    # A bare address-only beacon has no program/code to fix - never a Send-to-Claude item (whatever the fleet count).
    if _is_bare_beacon(row):
        return True
    try:
        import nd_pchealth as _PH
        # the beacon's destination IP lives in row['ip'] - give judge_alert the IP as the item so its fleet rule
        # (and its hosting/cloud lists) can see the address, and pass the fleet map so a shared destination clears.
        item = row.get("item", "")
        if (row.get("kind", "") == "beacon") and row.get("ip"):
            item = row["ip"]
        v = _PH.judge_alert(row.get("kind", ""), item, row.get("detail", ""), fleet=fleet)
        return (v or {}).get("verdict") == "likely_false"
    except Exception:  # noqa: BLE001
        return False


def recurring(items, now=None, days=1, min_count=3):
    """The FIXABLE problems that happened at least `min_count` times in the window - the ones worth fixing for
    good. Usage/bandwidth observations are excluded (they aren't faults the app can fix), and so are items the
    app has judged a likely false alarm (so a counted-wrong power cut, or a shared-service beacon, never nags as
    'needs a permanent fix')."""
    fleet = beacon_fleet(items)
    return [r for r in group(items, now, days)
            if r["count"] >= min_count and _is_fixable(r) and not _is_false_alarm(r, fleet)]


def top_issues(items, now=None, days=1, n=10):
    """Top N most-frequent problems in the window (for the 'top 10 daily issues' view)."""
    return group(items, now, days)[:n]


def needs_claude(row, fleet=None):
    """A recurring problem the app could NOT fix itself is the one to hand to Claude for a permanent fix:
    it recurs (>=3), is still open, AND is a real fixable fault - never a usage/bandwidth observation, and never a
    fleet-wide shared-service beacon (pass `fleet` from beacon_fleet(items) so those clear)."""
    return row["count"] >= 3 and row["open"] and _is_fixable(row) and not _is_false_alarm(row, fleet)


def _ago(seconds):
    m = int(seconds // 60)
    if m < 60:
        return "%d min" % m
    h = m // 60
    return "%d h" % h if h < 48 else "%d days" % (h // 24)


def claude_report(row, items, code="", brain_note="", now=None):
    """A complete hand-off for Claude: the problem, its history, the app's own reason/fix, and (optionally) the
    exact code that handles it - so Claude understands the whole issue and can design a permanent fix. Markdown.
    `items` is the full alert list (to pull this problem's own occurrences); `code` is the source of the recipe/
    function that raises or fixes it; `brain_note` is the app's learned reasoning."""
    now = now or time.time()
    mine = [x for x in items if signature(x) == row["sig"]]
    mine.sort(key=lambda x: x.get("t", 0), reverse=True)
    lines = []
    lines.append("# Network Doctor - recurring issue for Claude")
    lines.append("")
    lines.append("## The problem")
    lines.append("- Title: %s" % row["title"])
    lines.append("- Kind: `%s`" % row["kind"])
    lines.append("- Device: %s" % (row["ip"] or "(network-wide)"))
    lines.append("- Seen **%d times** in %d log entries; first %s ago, last %s ago."
                 % (row["count"], row["hits"], _ago(now - row["first"]), _ago(now - row["last"])))
    lines.append("- Status: %s (the app %s)."
                 % (row["status"], "could not fix it on its own" if row["open"] else "keeps auto-fixing it"))
    lines.append("")
    lines.append("## What the app already tried")
    lines.append("- Built-in fix: %s" % (row["fix"] or "(none)"))
    if brain_note:
        lines.append("- Brain's reasoning: %s" % brain_note)
    lines.append("")
    lines.append("## History (most recent first)")
    for x in mine[:12]:
        when = time.strftime("%Y-%m-%d %H:%M", time.localtime(x.get("t", now)))
        lines.append("- %s  x%d  [%s]  %s" % (when, x.get("count", 1), x.get("status", "open"),
                                              (x.get("text", "") or "")[:160]))
    lines.append("")
    lines.append("## Ask")
    lines.append("This issue recurs and the app can't fix it permanently. Using the code and history above, "
                 "find the ROOT CAUSE and give a permanent fix (code change or a network/router change), not "
                 "another patch.")
    if code:
        lines.append("")
        lines.append("## Relevant code")
        lines.append("```python")
        lines.append(code.strip()[:6000])
        lines.append("```")
    return "\n".join(lines)
