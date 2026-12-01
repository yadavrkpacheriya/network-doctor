"""nd_pcreport.py - the full report each PC's agent writes about itself (pure logic).

Rakesh, 1 Dec: "connect it with network doctor agent so everything runs and all data will scan with network
doctor regularly for future safety and i can download the file anytime through my pc or mobile".

The agent writes report-<PC>.txt beside its other reports, newest run first, and it reaches the IT PC the
same way everything else does - the share, or the app's own port when the share refuses. This finds them,
says how fresh each one is, and hands the text to whoever asks: the app's page, or the phone over HTTP.
"""
from __future__ import annotations

import os
import re
import time

NAME = re.compile(r"^report-([A-Za-z0-9][A-Za-z0-9_.\-]{0,62})\.txt$", re.I)
MAX = 2 << 20          # a report is text; anything past 2 MB is not one


def find(folders):
    """Every PC's latest report across the agent folders -> [{pc, path, when, size}], newest first.
    A PC reporting from two places keeps whichever copy is newer."""
    best = {}
    for folder in folders or ():
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            m = NAME.match(name)
            if not m:
                continue
            path = os.path.join(folder, name)
            try:
                st = os.stat(path)
            except OSError:
                continue
            pc = m.group(1).upper()
            if pc not in best or st.st_mtime > best[pc]["when"]:
                best[pc] = {"pc": pc, "path": path, "when": st.st_mtime, "size": st.st_size}
    return sorted(best.values(), key=lambda r: -r["when"])


def age_text(when, now=None):
    """How fresh it is, in words a person can act on."""
    secs = max(0, (now or time.time()) - (when or 0))
    if secs < 3600:
        return "%d min ago" % (secs / 60)
    if secs < 172800:
        return "%d hours ago" % (secs / 3600)
    return "%d days ago" % (secs / 86400)


def stale(rec, now=None, days=8):
    """A PC whose agent has stopped reporting. Worth seeing, because silence is not good news."""
    return ((now or time.time()) - (rec.get("when") or 0)) > days * 86400


def read(folders, pc, limit=MAX):
    """One PC's report text, or "" when there is none. Never raises, never returns a path."""
    for rec in find(folders):
        if rec["pc"] == str(pc).upper():
            try:
                with open(rec["path"], "r", encoding="utf-8", errors="replace") as f:
                    return f.read(limit)
            except OSError:
                return ""
    return ""


def verdict_of(text):
    """The one line that matters, lifted from the newest run in the file."""
    for line in (text or "").splitlines():
        s = line.strip()
        if s.startswith("nothing on this PC looks like a breach"):
            return "clean"
        if "look MALICIOUS" in s:
            return s
        if s.startswith("nothing malicious;"):
            return s
    return "no verdict in the file"


def summary(records, now=None):
    if not records:
        return "No PC has sent a full report yet - they are written a few times a day."
    old = [r for r in records if stale(r, now)]
    bits = "%d PC(s) reporting" % len(records)
    if old:
        bits += ", %d silent for over a week (%s)" % (len(old), ", ".join(r["pc"] for r in old[:4]))
    return bits
