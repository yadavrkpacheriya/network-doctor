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
        if x.get("status") != "fixed":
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


def _is_false_alarm(row):
    """True when the app's own verdict says this recurring 'problem' is almost certainly a FALSE alarm - a clean
    power cut counted as a crash, a warm-but-healthy SSD, etc. (Rakesh, 10 Dec: the same false crash/disk items
    kept showing on the 'needs a permanent fix' banner even after the app learned they were false). We never put
    a likely-false item on the recurring / Send-to-Claude list; it still shows in the normal alerts with its
    'Likely FALSE alarm' label, so nothing is hidden."""
    try:
        import nd_pchealth as _PH
        v = _PH.judge_alert(row.get("kind", ""), row.get("item", ""), row.get("detail", ""))
        return (v or {}).get("verdict") == "likely_false"
    except Exception:  # noqa: BLE001
        return False


def recurring(items, now=None, days=1, min_count=3):
    """The FIXABLE problems that happened at least `min_count` times in the window - the ones worth fixing for
    good. Usage/bandwidth observations are excluded (they aren't faults the app can fix), and so are items the
    app has judged a likely false alarm (so a counted-wrong power cut never nags as 'needs a permanent fix')."""
    return [r for r in group(items, now, days)
            if r["count"] >= min_count and _is_fixable(r) and not _is_false_alarm(r)]


def top_issues(items, now=None, days=1, n=10):
    """Top N most-frequent problems in the window (for the 'top 10 daily issues' view)."""
    return group(items, now, days)[:n]


def needs_claude(row):
    """A recurring problem the app could NOT fix itself is the one to hand to Claude for a permanent fix:
    it recurs (>=3), is still open, AND is a real fixable fault - never a usage/bandwidth observation, which the
    app can't fix and which should never land on the Send-to-Claude list."""
    return row["count"] >= 3 and row["open"] and _is_fixable(row) and not _is_false_alarm(row)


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
