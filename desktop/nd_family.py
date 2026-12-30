# 9.181 (Rakesh, 31 Dec 03:37 "Home" - parental controls after seeing qustodio.com).
#
# Family profiles: per-child grouping of devices (PCs + phone agents) with schedule-based
# network access control. Replaces per-device management with per-CHILD management: "my daughter
# gets 2 h of YouTube a day, no internet after 10 PM, phone games blocked on school nights."
#
# Pure logic lives here. The chat tools, the 24x7 enforce loop, the UI tab, and the mobile
# request-to-unlock all call into this module so the rules stay consistent.
#
# Storage: %APPDATA%\NetworkDoctor\nd_family.json. Atomic writes. Up to 20 children per family.

from __future__ import annotations
import json
import os
import time
from typing import Any

MAX_PROFILES = 20
CACHE_FILENAME = "nd_family.json"

# ---- Schema -------------------------------------------------------------

# One profile:
# {
#   "id": "ch1",
#   "name": "Riya",
#   "age": 12,
#   "devices": [{"kind":"mac","value":"AA:BB:..."}, {"kind":"phone_id","value":"abc123"}],
#   "daily_cap_mins": 180,                     # 3 h of internet a day; 0 = unlimited
#   "blocked_hours": [{"from":"22:00","to":"07:00"}],   # multiple windows allowed
#   "blocked_sites": ["youtube.com","instagram.com"],
#   "blocked_apps":  ["com.whatsapp","com.instagram.android"],
#   "sleep_days":    [0,1,2,3,4],              # Mon-Fri; 5-6 = Sat-Sun with different hours below
#   "weekend_hours": [{"from":"23:00","to":"08:00"}],   # Sat-Sun schedule, optional
#   "usage_today":   {"date":"2026-12-31","mins":45},  # internal, updated by _tick
#   "unlocks":       [{"until":"23:40","site":"youtube.com","by":"parent"}],  # temporary overrides
# }


def _path(data_dir): return os.path.join(data_dir, CACHE_FILENAME)


def load(data_dir) -> dict:
    try:
        with open(_path(data_dir), "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {"profiles": {}}


def _save(data_dir, store):
    try:
        os.makedirs(data_dir, exist_ok=True)
        p = _path(data_dir)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(store, fh, indent=1)
        os.replace(tmp, p)
    except Exception:
        pass


# ---- Profile CRUD -------------------------------------------------------

def create(data_dir, name: str, age: int = 0) -> dict:
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "name required"}
    store = load(data_dir)
    if len(store["profiles"]) >= MAX_PROFILES:
        return {"ok": False, "error": f"max {MAX_PROFILES} profiles"}
    # unique id
    base = name.lower().replace(" ", "")[:12] or "child"
    pid, n = base, 1
    while pid in store["profiles"]:
        n += 1; pid = f"{base}{n}"
    store["profiles"][pid] = {
        "id": pid, "name": name, "age": int(age or 0),
        "devices": [], "daily_cap_mins": 0, "blocked_hours": [],
        "blocked_sites": [], "blocked_apps": [], "sleep_days": [0,1,2,3,4],
        "weekend_hours": [], "usage_today": {"date": "", "mins": 0}, "unlocks": [],
    }
    _save(data_dir, store)
    return {"ok": True, "id": pid}


def delete(data_dir, profile_id: str) -> bool:
    store = load(data_dir)
    if profile_id in store["profiles"]:
        del store["profiles"][profile_id]
        _save(data_dir, store)
        return True
    return False


def link_device(data_dir, profile_id: str, kind: str, value: str) -> dict:
    """kind = 'mac' (PC on LAN) or 'phone_id' (nd phone-agent device id)."""
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    if kind not in ("mac", "phone_id"):
        return {"ok": False, "error": "kind must be 'mac' or 'phone_id'"}
    v = (value or "").strip()
    if not v: return {"ok": False, "error": "value required"}
    if any(d.get("kind") == kind and d.get("value") == v for d in p["devices"]):
        return {"ok": True, "action": "already linked"}
    p["devices"].append({"kind": kind, "value": v})
    _save(data_dir, store)
    return {"ok": True}


def unlink_device(data_dir, profile_id: str, value: str) -> bool:
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    before = len(p["devices"])
    p["devices"] = [d for d in p["devices"] if d.get("value") != value]
    if len(p["devices"]) != before:
        _save(data_dir, store); return True
    return False


def set_schedule(data_dir, profile_id: str, daily_cap_mins: int | None = None,
                  blocked_hours: list | None = None, weekend_hours: list | None = None) -> bool:
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    if daily_cap_mins is not None: p["daily_cap_mins"] = int(daily_cap_mins)
    if blocked_hours is not None:  p["blocked_hours"]  = list(blocked_hours)
    if weekend_hours is not None:  p["weekend_hours"]  = list(weekend_hours)
    _save(data_dir, store); return True


def set_blocks(data_dir, profile_id: str, sites: list | None = None,
                apps: list | None = None) -> bool:
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    if sites is not None: p["blocked_sites"] = list(sites)
    if apps  is not None: p["blocked_apps"]  = list(apps)
    _save(data_dir, store); return True


def list_profiles(data_dir) -> list[dict]:
    store = load(data_dir)
    return list(store["profiles"].values())


# ---- Schedule check -----------------------------------------------------

def _minute_of_day(hhmm: str) -> int:
    try:
        h, m = hhmm.split(":")
        return int(h) * 60 + int(m)
    except Exception:
        return -1


def in_blocked_hours(profile: dict, now: float | None = None) -> bool:
    """True if this profile's schedule has NO internet right now."""
    now = now if now is not None else time.time()
    lt = time.localtime(now)
    weekday = lt.tm_wday     # Mon=0 .. Sun=6
    cur_m = lt.tm_hour * 60 + lt.tm_min
    # Pick the day's blocked windows
    is_weekend = weekday not in (profile.get("sleep_days") or [0,1,2,3,4])
    windows = profile.get("weekend_hours" if is_weekend else "blocked_hours") or []
    if not windows and is_weekend:
        # If weekend has no bespoke schedule, fall back to weekday schedule
        windows = profile.get("blocked_hours") or []
    for w in windows:
        a = _minute_of_day(w.get("from", ""))
        b = _minute_of_day(w.get("to", ""))
        if a < 0 or b < 0: continue
        if a <= b:                 # same-day window, e.g. 14:00-16:00
            if a <= cur_m < b: return True
        else:                      # wrap-around, e.g. 22:00-07:00
            if cur_m >= a or cur_m < b: return True
    return False


def over_daily_cap(profile: dict, now: float | None = None) -> bool:
    """True if the profile has used all its daily minutes."""
    cap = int(profile.get("daily_cap_mins") or 0)
    if cap <= 0: return False
    now = now if now is not None else time.time()
    today = time.strftime("%Y-%m-%d", time.localtime(now))
    ut = profile.get("usage_today") or {}
    if ut.get("date") != today: return False       # new day = reset
    return int(ut.get("mins", 0)) >= cap


def is_unlocked(profile: dict, site: str = "", now: float | None = None) -> bool:
    """True if a temporary unlock covers this site right now."""
    now = now if now is not None else time.time()
    lt = time.localtime(now)
    cur_m = lt.tm_hour * 60 + lt.tm_min
    for u in (profile.get("unlocks") or []):
        until = _minute_of_day(u.get("until", ""))
        if until < 0: continue
        if cur_m < until and (not site or u.get("site", "") in ("*", site)):
            return True
    return False


def should_block_now(profile: dict, now: float | None = None) -> tuple[bool, str]:
    """Combined decision: should this child's devices be blocked right now?
    Returns (block, reason)."""
    if is_unlocked(profile, "*", now):
        return False, "temporary unlock in effect"
    if in_blocked_hours(profile, now):
        return True, "blocked-hours schedule"
    if over_daily_cap(profile, now):
        return True, f"daily cap reached ({profile.get('daily_cap_mins')} min)"
    return False, ""


# ---- Unlock requests ----------------------------------------------------

def grant_unlock(data_dir, profile_id: str, minutes: int = 30, site: str = "*") -> dict:
    """Parent-approved temporary unlock. Adds an 'unlocks' entry ending in `minutes`."""
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    now = time.time()
    end_m = (int(time.strftime("%H", time.localtime(now))) * 60
             + int(time.strftime("%M", time.localtime(now))) + int(minutes))
    end_m %= (24 * 60)
    until = f"{end_m // 60:02d}:{end_m % 60:02d}"
    p.setdefault("unlocks", []).append({"until": until, "site": site, "by": "parent",
                                         "granted_at": int(now)})
    # Keep only the 10 most recent
    p["unlocks"] = p["unlocks"][-10:]
    _save(data_dir, store)
    return {"ok": True, "until": until, "minutes": minutes}


def record_usage(data_dir, profile_id: str, minutes_used: int) -> bool:
    """Accumulate internet-active minutes for today. Called by the enforce loop every minute."""
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    today = time.strftime("%Y-%m-%d")
    ut = p.get("usage_today") or {}
    if ut.get("date") != today: ut = {"date": today, "mins": 0}
    ut["mins"] = int(ut.get("mins", 0)) + int(minutes_used)
    p["usage_today"] = ut
    _save(data_dir, store)
    return True
