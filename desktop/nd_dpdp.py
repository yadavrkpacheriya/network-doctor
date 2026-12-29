# 9.166 (Rakesh, 29 Dec 12:57 "how we can do that through network doctor").
#
# DPDP Act 2023 compliance module - covers the four pieces ND can genuinely deliver:
#
#   1. Safeguards scorecard   - per-PC score 0-100 for DPDP §8(5) "reasonable security safeguards"
#      (patches / AV / firewall / disk encryption / audit-log retention / admin accounts).
#      Rolls up to one fleet-wide percentage the auditor asks to see first.
#
#   2. Personal-data discovery - scans the agent-reported pd-scan.json files that list where
#      PAN / Aadhaar / phone-number patterns were found on each PC. File paths ONLY, never the
#      file contents, so this itself cannot leak personal data.
#
#   3. Breach-notification 72h timer - DPDP §8(6) requires notifying the Data Protection Board
#      within 72 hours of a "personal data breach". When admin tags an alert as such, start a
#      countdown; dashboard shows time remaining and flags red at <24 h.
#
#   4. Retention tracker - flags files from the pd-scan that are older than the data-retention
#      policy (default 2555 days / 7 years). DPDP §8(7) requires not keeping personal data
#      beyond its stated purpose.
#
# Pure logic lives here. The UI tab, the agent scanner, the admin HTTP endpoint and the Chat
# tools all call into this module - so the rules stay consistent across surfaces and get tested
# once.

from __future__ import annotations
import json
import os
import re
import time
from typing import Dict, List, Optional, Any


# ---------------------------------------------------------------------------
# 1. SAFEGUARDS SCORE (DPDP §8(5))
# ---------------------------------------------------------------------------

# Each dict below is one check contributing to the per-PC score. "weight" sums to 100 across
# all checks; "test" is a callable that receives the pc report dict and returns True on pass.
# Keep the tests simple and defensive - a missing field counts as a FAIL (safe default).

def _get(d, path, default=None):
    cur = d
    for p in path.split("."):
        if not isinstance(cur, dict): return default
        cur = cur.get(p)
        if cur is None: return default
    return cur


SAFEGUARD_CHECKS = [
    # name, weight (sum 100), description, test_fn
    ("patches",   20, "Windows is up to date (no critical updates pending)",
     lambda p: _get(p, "health.updates_pending") == 0),
    ("av_running", 15, "Antivirus is running and current",
     lambda p: bool(_get(p, "health.av_running", False))),
    ("firewall",  10, "Windows firewall is enabled on all profiles",
     lambda p: bool(_get(p, "health.firewall_on", False))),
    ("encryption", 20, "Disk encryption (BitLocker) is on for the system drive",
     lambda p: _get(p, "health.bitlocker") in ("on", "encrypted", True)),
    ("admin_scope", 10, "Non-standard admin accounts are kept to a minimum",
     lambda p: int(_get(p, "health.local_admins", 5) or 5) <= 3),
    ("usb_lock",  10, "USB mass-storage is blocked OR the LeakWatch agent is logging copies",
     lambda p: bool(_get(p, "health.usb_blocked", False)) or bool(_get(p, "health.leakwatch_on", False))),
    ("audit_log", 10, "ND agent is reporting a security audit log (health.csv for 30+ days)",
     lambda p: int(_get(p, "health.audit_days", 0) or 0) >= 30),
    ("screen_lock", 5, "Screen-lock timeout is set to 15 minutes or less",
     lambda p: int(_get(p, "health.screen_lock_mins", 999) or 999) <= 15),
]

assert sum(w for _, w, _, _ in SAFEGUARD_CHECKS) == 100, "SAFEGUARD_CHECKS weights must sum to 100"


def safeguards_score(pc_report: Dict[str, Any]) -> Dict[str, Any]:
    """Score one PC's report against the DPDP §8(5) safeguards.

    Returns {score: 0-100, passed: [names], failed: [names], band: 'good'|'fair'|'poor'}.
    A failed check contributes zero to the score; score == sum of weights of passed checks.
    """
    if not isinstance(pc_report, dict):
        pc_report = {}
    score = 0
    passed = []
    failed = []
    for name, weight, _desc, test in SAFEGUARD_CHECKS:
        try:
            ok = bool(test(pc_report))
        except Exception:
            ok = False
        if ok:
            score += weight
            passed.append(name)
        else:
            failed.append(name)
    band = "good" if score >= 85 else "fair" if score >= 65 else "poor"
    return {"score": score, "passed": passed, "failed": failed, "band": band}


def fleet_safeguards(pc_reports: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate across every PC: average score, count per band, the single weakest check."""
    if not pc_reports:
        return {"count": 0, "avg": 0, "bands": {"good": 0, "fair": 0, "poor": 0},
                "worst_check": None, "per_pc": []}
    per_pc = []
    bands = {"good": 0, "fair": 0, "poor": 0}
    fail_count: Dict[str, int] = {}
    total = 0
    for rep in pc_reports:
        sc = safeguards_score(rep)
        per_pc.append({"pc": rep.get("pc") or rep.get("name") or "?",
                       "score": sc["score"], "band": sc["band"],
                       "failed": sc["failed"]})
        bands[sc["band"]] += 1
        total += sc["score"]
        for f in sc["failed"]:
            fail_count[f] = fail_count.get(f, 0) + 1
    worst = max(fail_count.items(), key=lambda x: x[1])[0] if fail_count else None
    return {"count": len(pc_reports), "avg": round(total / len(pc_reports), 1),
            "bands": bands, "worst_check": worst, "per_pc": per_pc,
            "fail_counts": fail_count}


# ---------------------------------------------------------------------------
# 2. PERSONAL-DATA DISCOVERY
# ---------------------------------------------------------------------------

# Regex patterns for the three personal-data identifiers that occur most often on employee PCs
# at an Indian manufacturing company: PAN, Aadhaar, Indian mobile. The patterns are also used
# by the PowerShell agent (ported literally there), so keep them simple ASCII regex.

PATTERNS = {
    # PAN: 5 upper letters, 4 digits, 1 upper letter
    "pan":     r"\b[A-Z]{5}[0-9]{4}[A-Z]\b",
    # Aadhaar: 12 digits, either space-separated 4-4-4 or solid
    "aadhaar": r"\b[2-9][0-9]{3}[\s-]?[0-9]{4}[\s-]?[0-9]{4}\b",
    # Indian mobile: optional +91 / 0, then 10 digits starting 6-9
    "mobile":  r"(?:\+?91[\s-]?|0)?[6-9][0-9]{9}\b",
}


def summarise_pd_scan(scan: Dict[str, Any]) -> Dict[str, Any]:
    """Convert a raw pd-scan.json from an agent (list of {path, pattern, mtime, size}) into
    the admin summary: totals per pattern, oldest find, biggest find."""
    files = scan.get("files") if isinstance(scan, dict) else None
    if not isinstance(files, list):
        files = []
    totals = {k: 0 for k in PATTERNS}
    now = time.time()
    oldest_mtime = now
    oldest_path = None
    biggest_size = 0
    biggest_path = None
    for f in files:
        if not isinstance(f, dict): continue
        p = (f.get("pattern") or "").lower()
        if p in totals:
            totals[p] += 1
        try:
            mt = float(f.get("mtime") or now)
            if mt < oldest_mtime:
                oldest_mtime = mt
                oldest_path = f.get("path")
        except Exception:
            pass
        try:
            sz = int(f.get("size") or 0)
            if sz > biggest_size:
                biggest_size = sz
                biggest_path = f.get("path")
        except Exception:
            pass
    return {"total_files": len(files), "by_pattern": totals,
            "oldest_path": oldest_path, "oldest_age_days": round((now - oldest_mtime) / 86400, 1),
            "biggest_path": biggest_path, "biggest_bytes": biggest_size}


def fleet_discovery(scans_by_pc: Dict[str, Dict[str, Any]]) -> Dict[str, Any]:
    """Aggregate pd-scan summaries across every PC that has reported one."""
    out = {"pcs_scanned": 0, "pcs_with_finds": 0, "total_files": 0,
           "by_pattern": {k: 0 for k in PATTERNS}, "per_pc": []}
    for pc, scan in sorted(scans_by_pc.items()):
        s = summarise_pd_scan(scan)
        out["pcs_scanned"] += 1
        if s["total_files"] > 0:
            out["pcs_with_finds"] += 1
        out["total_files"] += s["total_files"]
        for k, v in s["by_pattern"].items():
            out["by_pattern"][k] += v
        out["per_pc"].append({"pc": pc, **s})
    return out


# ---------------------------------------------------------------------------
# 3. 72-HOUR BREACH NOTIFICATION TIMER (DPDP §8(6))
# ---------------------------------------------------------------------------

BREACH_WINDOW_HOURS = 72
BREACH_RED_HOURS = 24          # red flag when under this many hours remain

def active_breach_timers(breaches_json_path: str, now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Read the breaches.json store and return the list of OPEN timers with time-remaining,
    status (ok/warn/red/overdue), and the alert text. Does no file writes."""
    now = now if now is not None else time.time()
    if not os.path.exists(breaches_json_path):
        return []
    try:
        with open(breaches_json_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception:
        return []
    if not isinstance(data, list):
        return []
    out = []
    for b in data:
        if not isinstance(b, dict): continue
        if b.get("notified_at"):     # closed timer - admin has reported to DPB
            continue
        started = float(b.get("started_at") or 0)
        if started <= 0: continue
        deadline = started + BREACH_WINDOW_HOURS * 3600
        remaining = deadline - now
        hours = remaining / 3600
        if remaining <= 0: status = "overdue"
        elif hours < BREACH_RED_HOURS: status = "red"
        elif hours < 48: status = "warn"
        else: status = "ok"
        out.append({"id": b.get("id"), "text": b.get("text", ""),
                    "started_at": started, "deadline": deadline,
                    "remaining_hours": round(hours, 1), "status": status,
                    "affected_pcs": b.get("affected_pcs") or []})
    out.sort(key=lambda x: x["remaining_hours"])
    return out


def open_breach_timer(breaches_json_path: str, text: str, affected_pcs: Optional[List[str]] = None,
                      now: Optional[float] = None) -> str:
    """Start a new 72-hour timer and return its id. Appends to the json store."""
    now = now if now is not None else time.time()
    try:
        with open(breaches_json_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list): data = []
    except Exception:
        data = []
    bid = f"b{int(now)}-{len(data) + 1}"
    data.append({"id": bid, "text": str(text)[:400], "started_at": now,
                 "affected_pcs": list(affected_pcs or [])[:50], "notified_at": None})
    _atomic_write_json(breaches_json_path, data)
    return bid


def mark_breach_notified(breaches_json_path: str, breach_id: str,
                         who: str = "", note: str = "", now: Optional[float] = None) -> bool:
    """Admin tells us they've notified the DPB. Stops the timer. Returns True on success."""
    now = now if now is not None else time.time()
    try:
        with open(breaches_json_path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, list): return False
    except Exception:
        return False
    hit = False
    for b in data:
        if isinstance(b, dict) and b.get("id") == breach_id and not b.get("notified_at"):
            b["notified_at"] = now
            b["notified_by"] = str(who)[:64]
            b["notified_note"] = str(note)[:400]
            hit = True
            break
    if hit:
        _atomic_write_json(breaches_json_path, data)
    return hit


def _atomic_write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, indent=2)
    os.replace(tmp, path)


# ---------------------------------------------------------------------------
# 4. RETENTION TRACKER (DPDP §8(7))
# ---------------------------------------------------------------------------

DEFAULT_RETENTION_DAYS = 2555    # ~7 years - default for HR, finance, tax records in India


def retention_flags(scans_by_pc: Dict[str, Dict[str, Any]],
                    retention_days: int = DEFAULT_RETENTION_DAYS,
                    now: Optional[float] = None) -> List[Dict[str, Any]]:
    """Files from the pd-scan whose age exceeds the retention policy. Sorted oldest first.
    Returns max 500 entries to keep the dashboard responsive."""
    now = now if now is not None else time.time()
    cutoff = now - (retention_days * 86400)
    out = []
    for pc, scan in scans_by_pc.items():
        files = scan.get("files") if isinstance(scan, dict) else None
        if not isinstance(files, list): continue
        for f in files:
            if not isinstance(f, dict): continue
            try:
                mt = float(f.get("mtime") or now)
            except Exception:
                continue
            if mt < cutoff:
                out.append({"pc": pc, "path": f.get("path"),
                            "pattern": f.get("pattern"),
                            "age_days": round((now - mt) / 86400, 1),
                            "size": int(f.get("size") or 0)})
    out.sort(key=lambda x: -x["age_days"])
    return out[:500]


# ---------------------------------------------------------------------------
# Full dashboard snapshot used by the UI tab and the chat tool
# ---------------------------------------------------------------------------

def dashboard(pc_reports: List[Dict[str, Any]],
              scans_by_pc: Dict[str, Dict[str, Any]],
              breaches_json_path: str,
              retention_days: int = DEFAULT_RETENTION_DAYS,
              now: Optional[float] = None) -> Dict[str, Any]:
    """One snapshot covering all four DPDP pillars, built atomically. Nothing writes to disk."""
    now = now if now is not None else time.time()
    sf = fleet_safeguards(pc_reports)
    dsc = fleet_discovery(scans_by_pc)
    timers = active_breach_timers(breaches_json_path, now=now)
    retention = retention_flags(scans_by_pc, retention_days=retention_days, now=now)
    return {
        "generated_at": now,
        "generated_at_str": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now)),
        "safeguards": sf,
        "discovery": dsc,
        "breach_timers": timers,
        "retention": {"days": retention_days, "flagged": len(retention), "items": retention[:50]},
        "overall_ready": (sf.get("avg", 0) >= 80 and
                         not any(t["status"] in ("red", "overdue") for t in timers) and
                         len(retention) < 100),
    }
