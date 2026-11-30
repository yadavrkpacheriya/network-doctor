"""nd_snapshot.py - keep the last scan's results on disk so the lists are full the moment the app opens.

Rakesh (30 Nov): "inventory should be saved and updated after restart the app so that we can check anytime".
After a restart (or an update) Scan & Devices, Cameras, Computers and Problems were EMPTY and the Inventory said
"online 0" until the first scan finished. Now the result of every finished scan is written here and shown again
at start, clearly labelled with its time; the next scan replaces it.

Pure logic, no Tk. Scan records hold sets and tuples, which JSON cannot carry - they are tagged on the way out
and rebuilt on the way in, so the tables get exactly what the scan produced.
"""
from __future__ import annotations

import json
import os
import time

VERSION = 1
MAX_AGE = 7 * 86400          # an older picture of the network would mislead more than it helps
MAX_BYTES = 40 * 1024 * 1024
_TAG = "__nd__"


def _enc(o):
    if isinstance(o, dict):
        if all(isinstance(k, str) for k in o) and _TAG not in o:
            return {k: _enc(v) for k, v in o.items()}
        return {_TAG: "dict", "v": [[_enc(k), _enc(v)] for k, v in o.items()]}
    if isinstance(o, list):
        return [_enc(v) for v in o]
    if isinstance(o, tuple):
        return {_TAG: "tuple", "v": [_enc(v) for v in o]}
    if isinstance(o, (set, frozenset)):
        try:
            items = sorted(o)
        except TypeError:
            items = list(o)
        return {_TAG: "set", "v": [_enc(v) for v in items]}
    if isinstance(o, (bytes, bytearray)):
        return {_TAG: "bytes", "v": bytes(o).hex()}
    if o is None or isinstance(o, (str, int, float, bool)):
        return o
    return str(o)                # anything exotic: its text is better than losing the whole snapshot


def _dec(o):
    if isinstance(o, list):
        return [_dec(v) for v in o]
    if isinstance(o, dict):
        kind = o.get(_TAG)
        if kind == "tuple":
            return tuple(_dec(v) for v in o.get("v") or [])
        if kind == "set":
            return set(_hashable(_dec(v)) for v in o.get("v") or [])
        if kind == "bytes":
            return bytes.fromhex(o.get("v") or "")
        if kind == "dict":
            return {_hashable(_dec(k)): _dec(v) for k, v in o.get("v") or []}
        return {k: _dec(v) for k, v in o.items()}
    return o


def _hashable(v):
    return tuple(v) if isinstance(v, list) else v


def dumps(devices, issues, checks, meta=None, now=None):
    """The snapshot as text. Called on the window thread (the records must not change underneath it); writing
    the file is left to a background thread."""
    return json.dumps({"v": VERSION, "saved": float(now if now is not None else time.time()),
                       "meta": _enc(dict(meta or {})), "devices": _enc(list(devices or [])),
                       "issues": _enc(list(issues or [])), "checks": _enc(list(checks or []))},
                      separators=(",", ":"))


def write(path, text):
    """Atomic: a crash or power cut mid-write leaves the previous snapshot intact."""
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
        return True
    except Exception:  # noqa: BLE001
        return False


def load(path, now=None, max_age=MAX_AGE):
    """{"saved", "meta", "devices", "issues", "checks"} or None (missing, damaged, wrong version, too old)."""
    try:
        if os.path.getsize(path) > MAX_BYTES:
            return None
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict) or raw.get("v") != VERSION:
            return None
        saved = float(raw.get("saved") or 0)
        now = float(now if now is not None else time.time())
        if saved <= 0 or now - saved > max_age or saved - now > 86400:
            return None
        devices = _dec(raw.get("devices") or [])
        if not isinstance(devices, list) or not all(isinstance(d, dict) for d in devices):
            return None
        devices = [d for d in devices if "ip" in d and "online" in d and "category" in d]
        issues = [i for i in _dec(raw.get("issues") or []) if isinstance(i, dict) and "sev" in i and "title" in i]
        checks = [c for c in _dec(raw.get("checks") or []) if isinstance(c, (tuple, list)) and c]
        return {"saved": saved, "meta": _dec(raw.get("meta") or {}), "devices": devices, "issues": issues,
                "checks": [tuple(c) for c in checks]}
    except Exception:  # noqa: BLE001
        return None


def age_text(saved, now=None):
    """'12 minutes ago' / '3 hours ago' / 'yesterday 18:05' for the status line."""
    now = float(now if now is not None else time.time())
    s = max(0, int(now - saved))
    if s < 90:
        return "a minute ago"
    if s < 3600:
        return f"{s // 60} minutes ago"
    if s < 2 * 3600:
        return "1 hour ago"
    if s < 86400:
        return f"{s // 3600} hours ago"
    return time.strftime("%d-%b %H:%M", time.localtime(saved))
