# 9.169 (Rakesh, 29 Dec 14:38 "make AI more advance which can learn itself through this").
#
# Local knowledge base: every time Chat helps Rakesh solve an issue, the (problem signature ->
# working solution) pair is recorded here. The next time the same problem shows up on
# Self-diagnose - on this PC or any other in the fleet - the AI can suggest what worked last
# time instead of thinking it through from scratch. Fast, local, private.
#
# Persistence: %APPDATA%\NetworkDoctor\nd_knowledge.json. Written atomically. Capped at 500 entries;
# oldest-and-least-used are evicted first so the file never grows without bound.

from __future__ import annotations
import json
import os
import re
import time
from typing import Any

MAX_ENTRIES = 500          # hard cap on learned items
MIN_CONFIDENCE = 0.3       # suggestions below this are not surfaced


def _path(data_dir):
    return os.path.join(data_dir, "nd_knowledge.json")


def _norm(text: str) -> str:
    """Normalise a problem title for lookup: lower-case, collapse whitespace, strip PC-specific
    tokens (hostnames, IPs, timestamps) so the same issue on different PCs matches the same entry."""
    t = (text or "").lower()
    t = re.sub(r"\b([a-z]+-)?pc-?\d*\b", "<pc>", t)        # pc-xyz / rakesh-pc
    t = re.sub(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", "<ip>", t)   # IPv4
    t = re.sub(r"\b[0-9a-f]{2}(?:[:-][0-9a-f]{2}){5}\b", "<mac>", t)
    t = re.sub(r"\b\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?\b", "<date>", t)
    t = re.sub(r"\b\d+\b", "<n>", t)
    t = re.sub(r"\s+", " ", t).strip()
    return t[:200]


def load(data_dir) -> dict:
    """Return the full KB as {signature: entry_dict}. Empty dict if the file is missing/corrupt."""
    try:
        with open(_path(data_dir), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


def _save(data_dir, kb):
    try:
        os.makedirs(data_dir, exist_ok=True)
        p = _path(data_dir)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(kb, fh, indent=1)
        os.replace(tmp, p)
    except Exception:
        pass


def _evict_if_needed(kb):
    if len(kb) <= MAX_ENTRIES:
        return
    # Keep the highest (last_used, times_used) - drop the stalest + least-used.
    ranked = sorted(kb.items(), key=lambda kv: (kv[1].get("last_used", 0), kv[1].get("times_used", 0)))
    for k, _ in ranked[: len(kb) - MAX_ENTRIES]:
        del kb[k]


def learn(data_dir, title: str, fix_text: str, worked: bool = True, source: str = "chat") -> str:
    """Record that `fix_text` worked (or didn't) for a problem whose title normalises to a
    signature. Returns the signature that was recorded.

    worked=True increments times_used + confidence; worked=False only lowers confidence so a
    broken suggestion stops being surfaced but is not instantly forgotten (it may have been a
    one-off)."""
    sig = _norm(title)
    if not sig or not (fix_text or "").strip():
        return ""
    kb = load(data_dir)
    now = time.time()
    entry = kb.get(sig)
    if entry is None:
        entry = {"title": title[:200], "fix": fix_text[:600], "source": source,
                  "first_seen": now, "last_used": now, "times_used": 0, "times_failed": 0,
                  "confidence": 0.5}
        kb[sig] = entry
    if worked:
        entry["times_used"] = int(entry.get("times_used", 0)) + 1
        entry["last_used"] = now
        entry["confidence"] = min(1.0, float(entry.get("confidence", 0.5)) + 0.1)
        # If a newer fix proved itself, update the fix text too.
        if fix_text and fix_text != entry.get("fix"):
            entry["fix"] = fix_text[:600]
    else:
        entry["times_failed"] = int(entry.get("times_failed", 0)) + 1
        entry["confidence"] = max(0.0, float(entry.get("confidence", 0.5)) - 0.15)
    _evict_if_needed(kb)
    _save(data_dir, kb)
    return sig


def suggest(data_dir, title: str) -> dict | None:
    """Look up a learned fix for a given problem title. Returns None when there is no useful
    match, or the entry dict {title, fix, confidence, times_used, source} when there is."""
    sig = _norm(title)
    if not sig:
        return None
    kb = load(data_dir)
    entry = kb.get(sig)
    if not entry:
        return None
    if float(entry.get("confidence", 0)) < MIN_CONFIDENCE:
        return None
    return {"signature": sig, "title": entry.get("title", ""), "fix": entry.get("fix", ""),
             "confidence": round(float(entry.get("confidence", 0.5)), 2),
             "times_used": int(entry.get("times_used", 0)),
             "source": entry.get("source", "chat")}


def all_entries(data_dir, min_confidence: float = 0.0) -> list[dict]:
    """Return every learned entry sorted by most-recently-used, for review / export."""
    kb = load(data_dir)
    rows = []
    for sig, e in kb.items():
        if float(e.get("confidence", 0)) < min_confidence:
            continue
        rows.append({"signature": sig, **e})
    rows.sort(key=lambda r: -float(r.get("last_used", 0)))
    return rows


def forget(data_dir, signature: str) -> bool:
    """Admin-level delete of a single learned item (for when a fix is proven wrong)."""
    kb = load(data_dir)
    if signature in kb:
        del kb[signature]
        _save(data_dir, kb)
        return True
    return False
