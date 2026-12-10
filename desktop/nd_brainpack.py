# -*- coding: utf-8 -*-
"""
Network Doctor - the "standby brain" pack.

So Rakesh can check and control the office from his phone even if his main office PC (the one running the Network
Doctor desktop app) is OFF or broken (10 Dec: "I don't want to be reliant on my PC"), the desktop app publishes a
small "brain pack" to the shared reports folder, and ONE other agent PC - elected the standby brain - serves that
pack to the phone over the normal port when the app's heartbeat goes stale.

This module is PURE logic (no sockets, no tkinter, no file I/O beyond small JSON helpers that take explicit paths),
so it is fully unit-tested and identical on the app side and the agent side:

  * write_pack(folder, snapshot, phone_tokens, report_key, standby_ip, now) - the app writes it each tick.
  * read_pack(folder)                                                       - the standby reads it to serve.
  * app_is_alive(pack, now, grace)                                          - True while the main app heartbeats.
  * elect_standby(candidates)                                              - deterministic: lowest IPv4 wins.
  * token_ok(pack, token) / hash_token(token)                              - validate a phone token offline.

The pack NEVER contains a usable phone token or the raw report key - only salted SHA-256 hashes - so a leaked pack
on the share cannot be used to impersonate the phone. The standby serves read-only state plus a SAFE action subset
(scan / quarantine / release), which it performs by writing an agent-want to the share, exactly as the app does -
so the standby never touches the router or runs a destructive fix, and can never disrupt the office network.
"""

import hashlib
import hmac
import json
import os
import time

PACK_DIR = "brain"                 # subfolder of the reports share
STATE_FILE = "state.json"          # the phone snapshot
META_FILE = "meta.json"            # heartbeat, hashed tokens, elected standby, salt
HEARTBEAT_GRACE = 180              # seconds: app counts as alive if it wrote within this window

SCHEMA = 1


def _salt(meta):
    return str((meta or {}).get("salt") or "nd")


def hash_token(token, salt="nd"):
    """Salted SHA-256 of a phone token (or the report key). Stored instead of the raw secret so the pack is safe
    to leave on a shared folder."""
    if not token:
        return ""
    return hashlib.sha256((str(salt) + "|" + str(token)).encode("utf-8")).hexdigest()


def build_meta(phone_tokens, report_key, standby_ip, now=None, salt=None):
    """The non-snapshot half of the pack: heartbeat time, the elected standby's IP, and hashed secrets so a
    standby can authenticate the phone offline. `phone_tokens` is an iterable of the raw tokens the app holds."""
    now = now or time.time()
    salt = salt or "nd%d" % int(now // 86400)       # rotates daily; both halves of the pack carry it
    toks = sorted({hash_token(t, salt) for t in (phone_tokens or []) if t})
    return {"schema": SCHEMA, "alive": int(now), "standby": str(standby_ip or ""), "salt": salt,
            "phones": toks, "report_key": hash_token(report_key, salt)}


def write_pack(folder, snapshot, phone_tokens, report_key, standby_ip, now=None):
    """Write the brain pack into <folder>/brain/. Atomic per file (temp + replace). Returns the brain dir, or ''
    on failure (best-effort; never raises)."""
    try:
        if not folder:
            return ""
        d = os.path.join(folder, PACK_DIR)
        os.makedirs(d, exist_ok=True)
        meta = build_meta(phone_tokens, report_key, standby_ip, now=now)
        _atomic_json(os.path.join(d, META_FILE), meta)
        # The phone reads /api/state as the bare snapshot, so store the snapshot AS the body the standby will serve
        # verbatim, with a couple of standby markers added so the phone shows the "standby mode" banner. (We keep a
        # thin wrapper only in meta, never here, so the standby can relay this file byte-for-byte.)
        body = dict(snapshot or {})
        body["_standby"] = True
        body["_standby_saved"] = meta["alive"]
        _atomic_json(os.path.join(d, STATE_FILE), body)
        return d
    except Exception:  # noqa: BLE001
        return ""


def _atomic_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, separators=(",", ":"))
    os.replace(tmp, path)


def read_pack(folder):
    """Read <folder>/brain/. Returns {"meta":..., "state":..., "snap":...} with {} parts missing on any error."""
    out = {"meta": {}, "state": {}, "snap": {}}
    try:
        d = os.path.join(folder, PACK_DIR)
        out["meta"] = _load_json(os.path.join(d, META_FILE)) or {}
        st = _load_json(os.path.join(d, STATE_FILE)) or {}
        out["state"] = st
        out["snap"] = st          # state.json IS the bare phone snapshot (served to the phone verbatim)
    except Exception:  # noqa: BLE001
        pass
    return out


def _load_json(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except Exception:  # noqa: BLE001
        return None


def app_is_alive(pack_or_meta, now=None, grace=HEARTBEAT_GRACE):
    """True while the main desktop app is heartbeating (so the standby stays silent). Accepts either the whole
    pack from read_pack() or just its meta dict."""
    now = now or time.time()
    meta = pack_or_meta.get("meta", pack_or_meta) if isinstance(pack_or_meta, dict) else {}
    try:
        return (now - float(meta.get("alive", 0))) <= grace
    except (TypeError, ValueError):
        return False


def elect_standby(candidates):
    """Pick exactly ONE standby among the candidate PCs deterministically, so every agent reaches the same answer
    with no coordinator. Lowest IPv4 wins (stable, and easy for every agent to compute). `candidates` is an
    iterable of IPv4 strings; returns the chosen IP, or '' if none."""
    best = None
    best_key = None
    for ip in candidates or []:
        key = _ip_key(ip)
        if key is None:
            continue
        if best_key is None or key < best_key:
            best_key, best = key, ip
    return best or ""


def _ip_key(ip):
    try:
        parts = [int(x) for x in str(ip).strip().split(".")]
        if len(parts) == 4 and all(0 <= p <= 255 for p in parts):
            return tuple(parts)
    except (TypeError, ValueError):
        pass
    return None


def is_elected(my_ip, candidates):
    """True if THIS agent (my_ip) is the elected standby among candidates."""
    return bool(my_ip) and elect_standby(candidates) == my_ip


def token_ok(pack_or_meta, token):
    """Validate a phone token against the hashed list in the pack - offline, constant-ish time."""
    meta = pack_or_meta.get("meta", pack_or_meta) if isinstance(pack_or_meta, dict) else {}
    toks = meta.get("phones") or []
    if not token or not toks:
        return False
    h = hash_token(token, _salt(meta))
    ok = False
    for t in toks:                       # don't short-circuit on first match
        if hmac.compare_digest(str(t), h):
            ok = True
    return ok


# The actions a standby may perform. Everything here is served by writing an agent-want to the share (the agents
# already poll it), so the standby never touches the router and never runs a destructive fix. Read-only state is
# always allowed; these are the only state-CHANGING actions.
STANDBY_SAFE_ACTIONS = {
    "quickscan": "scan",             # action name -> the agent-want 'what' it queues
    "fullscan": "deep-scan",
    "contain": "netshield-arm",
    "contain_limited": "netshield-arm",
    "uncontain": "netshield-off",
    "netshield_off": "netshield-off",
    "quick": None,                   # a plain re-check: no want needed, the next report refreshes state
}


def standby_action_want(action):
    """Map a phone action to the agent-want the standby should queue, or None. Returns (ok, what):
    ok False => the standby must refuse this action (it is not safe without the full app)."""
    if action in STANDBY_SAFE_ACTIONS:
        return True, STANDBY_SAFE_ACTIONS[action]
    return False, None
