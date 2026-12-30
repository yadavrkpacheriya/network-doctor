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
    # 9.182: age_preset auto-suggested from age (none for 0/unset); category list starts empty.
    # pending_unlock_requests = inbox for kid-initiated unlock asks awaiting Rakesh's approval.
    # installed_apps = list reported by the phone-agent; diff triggers a "new app" alert.
    # social_alerts = recent flagged notification matches from phone-agent 1.22.0.
    from nd_family_filter import resolve_age_preset
    store["profiles"][pid] = {
        "id": pid, "name": name, "age": int(age or 0),
        "devices": [], "daily_cap_mins": 0, "blocked_hours": [],
        "blocked_sites": [], "blocked_apps": [], "sleep_days": [0,1,2,3,4],
        "weekend_hours": [], "usage_today": {"date": "", "mins": 0}, "unlocks": [],
        "age_preset": resolve_age_preset(age),
        "blocked_categories": [],
        "pending_unlock_requests": [],
        "installed_apps": [],
        "social_alerts": [],
        "last_seen": {"location": None, "foreground_app": None, "ts": 0},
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


# ---- 9.182 Bundle A additions ----------------------------------------

def apply_age_preset(data_dir, profile_id: str, preset: str) -> dict:
    """Set the profile's age_preset and replace blocked_categories with that preset's set."""
    import nd_family_filter as FF
    if preset not in FF.list_presets():
        return {"ok": False, "error": f"unknown preset '{preset}'",
                "valid": FF.list_presets()}
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    p["age_preset"] = preset
    p["blocked_categories"] = FF.preset_categories(preset)
    _save(data_dir, store)
    return {"ok": True, "preset": preset, "categories": p["blocked_categories"]}


def block_category(data_dir, profile_id: str, category: str) -> dict:
    import nd_family_filter as FF
    if category not in FF.list_categories():
        return {"ok": False, "error": f"unknown category '{category}'",
                "valid": FF.list_categories()}
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    cats = p.setdefault("blocked_categories", [])
    if category not in cats:
        cats.append(category); _save(data_dir, store)
    return {"ok": True, "categories": cats}


def unblock_category(data_dir, profile_id: str, category: str) -> bool:
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    cats = p.setdefault("blocked_categories", [])
    if category in cats:
        cats.remove(category); _save(data_dir, store); return True
    return False


def all_blocked_sites(profile: dict) -> list[str]:
    """Union of explicit blocked_sites + every site from the profile's blocked_categories.
    This is what the enforce loop pushes to the router."""
    import nd_family_filter as FF
    out = list(profile.get("blocked_sites") or [])
    seen = set(out)
    for d in FF.all_blocked_domains(profile.get("blocked_categories") or []):
        if d not in seen: seen.add(d); out.append(d)
    return out


# ---- Request-to-unlock (kid asks, parent approves) ---------------------

def request_unlock(data_dir, profile_id: str, reason: str = "", minutes: int = 30,
                    site: str = "*") -> dict:
    """The kid's phone-agent calls this when a blocked app/site is tapped. Adds to an inbox
    for Rakesh to approve from his admin app / chat; nothing is unblocked yet."""
    import time as _t
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    inbox = p.setdefault("pending_unlock_requests", [])
    req_id = f"rq{int(_t.time())}"
    inbox.append({"id": req_id, "ts": int(_t.time()),
                   "reason": (reason or "")[:200],
                   "minutes": int(minutes or 30),
                   "site": site or "*"})
    # keep newest 20
    p["pending_unlock_requests"] = inbox[-20:]
    _save(data_dir, store)
    return {"ok": True, "request_id": req_id}


def approve_unlock_request(data_dir, profile_id: str, request_id: str) -> dict:
    """Rakesh approves a specific pending request. Removes it from the inbox and
    grants the unlock with the minutes/site the request originally asked for."""
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    inbox = p.get("pending_unlock_requests") or []
    req = next((r for r in inbox if r.get("id") == request_id), None)
    if not req: return {"ok": False, "error": "request not found"}
    p["pending_unlock_requests"] = [r for r in inbox if r.get("id") != request_id]
    _save(data_dir, store)
    return grant_unlock(data_dir, profile_id, minutes=int(req.get("minutes", 30)),
                         site=req.get("site", "*"))


def deny_unlock_request(data_dir, profile_id: str, request_id: str) -> bool:
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    inbox = p.get("pending_unlock_requests") or []
    kept = [r for r in inbox if r.get("id") != request_id]
    if len(kept) != len(inbox):
        p["pending_unlock_requests"] = kept; _save(data_dir, store); return True
    return False


# ---- Live view (what is this child doing right now) --------------------

def live_view(profile: dict, extras: dict | None = None) -> dict:
    """Snapshot the admin app shows for a child: block state, usage so far today,
    current foreground app + location (as last reported by phone-agent), pending unlock
    requests, recent social alerts. `extras` optionally merges router/DNS stats."""
    block, reason = should_block_now(profile)
    ut = profile.get("usage_today") or {}
    ls = profile.get("last_seen") or {}
    return {
        "id": profile.get("id"), "name": profile.get("name"),
        "age": profile.get("age"), "age_preset": profile.get("age_preset", "none"),
        "blocked_now": block, "block_reason": reason,
        "used_minutes_today": int(ut.get("mins", 0)),
        "daily_cap_mins": int(profile.get("daily_cap_mins", 0)),
        "foreground_app": ls.get("foreground_app"),
        "location": ls.get("location"),
        "last_seen_ts": ls.get("ts", 0),
        "pending_unlock_requests": list(profile.get("pending_unlock_requests") or []),
        "recent_social_alerts": list(profile.get("social_alerts") or [])[-10:],
        "device_count": len(profile.get("devices") or []),
        "category_count": len(profile.get("blocked_categories") or []),
        **(extras or {}),
    }


# ---- Installed-apps tracking (phone-agent 1.21.0 posts this) ----------

def update_installed_apps(data_dir, profile_id: str, apps: list[str]) -> dict:
    """Phone-agent posts the current installed-apps list; diff against previous = new apps.
    Returns the newly-seen packages so the caller can alert on them."""
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return {"ok": False, "error": "profile not found"}
    prev = set(p.get("installed_apps") or [])
    now = set(apps or [])
    new = sorted(now - prev)
    removed = sorted(prev - now)
    p["installed_apps"] = sorted(now)
    _save(data_dir, store)
    return {"ok": True, "new": new, "removed": removed, "total": len(now)}


# ---- Social-message alert (phone-agent 1.22.0 posts flagged matches) --

def record_social_alert(data_dir, profile_id: str, app: str, snippet: str,
                         keywords: list[str]) -> bool:
    """Flagged notification snippet arrives from phone-agent. We keep a short rolling log;
    the caller is also responsible for push-notifying Rakesh. The snippet is stored as-is -
    it's already truncated by the phone-agent (max ~200 chars) to limit what sits on disk."""
    import time as _t
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    alerts = p.setdefault("social_alerts", [])
    alerts.append({"ts": int(_t.time()), "app": str(app or "")[:40],
                    "snippet": str(snippet or "")[:200],
                    "keywords": list(keywords or [])})
    p["social_alerts"] = alerts[-50:]       # keep last 50
    _save(data_dir, store)
    return True


def record_last_seen(data_dir, profile_id: str, foreground_app: str | None = None,
                      location: str | None = None) -> bool:
    import time as _t
    store = load(data_dir)
    p = store["profiles"].get(profile_id)
    if not p: return False
    ls = p.get("last_seen") or {}
    if foreground_app is not None: ls["foreground_app"] = str(foreground_app)[:60]
    if location is not None:       ls["location"]       = str(location)[:120]
    ls["ts"] = int(_t.time())
    p["last_seen"] = ls
    _save(data_dir, store)
    return True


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
