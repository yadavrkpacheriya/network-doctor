"""nd_agent_audit.py - "which agents are stale, which are old, which are missing data".

9.150 (Rakesh, 28 Dec 17:17 "check all agents which are stale or many things are missing from
them. they are still not sending many data so check and upgrade them more better so that
everything can work").

Produces a plain audit of every PC Network Doctor has ever heard from and a verdict for each,
so the one-click repair knows what to do per PC:

    'stale'       : no report in >1 h              -> push update-now; if pre-2.3.2, push the
                                                      Setup enabler to the PC's Startup folder.
    'old_agent'   : agent version < current        -> push update-now (self-update does the rest).
    'missing'     : fields the admin UI needs are  -> depends on the field - usually a stale/old
                    empty (hw.cpu, hw.ram_gb,         agent that doesn't collect it yet. Push update.
                    hw.disk_gb, user, encrypted,
                    firewall, screen_lock, ipv6)
    'ok'          : fresh + current + fields filled.

The audit returns a dict the UI + chat render; apply() queues the fixes without blocking.
"""
from __future__ import annotations

# Fields the admin UI expects on a modern pc-*.json. If any is empty, the agent is missing data.
# Keep the list short: these are the ones that make downstream features work.
REQUIRED_FIELDS = (
    ("agent",     lambda d: bool(d.get("agent") or d.get("version"))),
    ("ip",        lambda d: bool(d.get("ip"))),
    ("user",      lambda d: bool(d.get("user"))),
    ("cpu",       lambda d: bool(d.get("hw", {}).get("cpu"))),
    ("ram_gb",    lambda d: bool(d.get("hw", {}).get("ram_gb"))),
    ("disk_gb",   lambda d: bool(d.get("hw", {}).get("disk_gb"))),
    ("os_name",   lambda d: bool(d.get("os") or d.get("windows") or d.get("hw", {}).get("os_name"))),
    ("serial",    lambda d: bool(d.get("hw", {}).get("serial"))),
    ("model",     lambda d: bool(d.get("hw", {}).get("model") or d.get("hw", {}).get("maker"))),
    ("ipv6",      lambda d: bool(d.get("ipv6"))),                                   # 2.9.53+
    ("encrypted", lambda d: d.get("hw", {}).get("encrypted") is not None),         # 2.9.23+
    ("firewall",  lambda d: d.get("hw", {}).get("firewall") is not None),          # 2.9.23+
)

# Rough version comparator (tolerates "2.3.0" / "2.9.60" and odd strings). Returns -1/0/1.
def _cmp(a, b):
    try:
        ta = tuple(int(x) for x in str(a).split("."))
        tb = tuple(int(x) for x in str(b).split("."))
        return (ta > tb) - (ta < tb)
    except Exception:
        return 0 if str(a) == str(b) else -1


def audit(folder, current_version, now=None):
    """Read every pc-*.json under folder (via EP.read_reports) and return per-PC rows plus a
    summary. Never raises; a corrupt report is skipped silently."""
    import time as _t
    import nd_endpoint as EP
    now = now or _t.time()
    rows = []
    try:
        reports = EP.read_reports(folder) or []
    except Exception:
        reports = []
    newest = {}
    try:
        for pc, m in EP.newest_report_times(folder,
                                             [str(d.get("hostname") or "").upper()
                                              for d in reports]).items():
            newest[pc.upper()] = m
    except Exception:
        pass
    for d in reports:
        pc = str(d.get("hostname") or "").upper()
        if not pc:
            continue
        ver = str(d.get("agent") or d.get("version") or "").strip()
        age_s = int(now - newest.get(pc, 0)) if newest.get(pc) else 999_999
        missing = [name for name, chk in REQUIRED_FIELDS if not chk(d)]
        is_stale = age_s > 3600                              # no report in >1 h
        is_old = bool(ver) and _cmp(ver, current_version) < 0
        # 2.9.61 self_check surfaces agent-side trouble admin otherwise can't see.
        sc = d.get("self_check") if isinstance(d.get("self_check"), dict) else {}
        agent_issues = []
        if sc:
            if sc.get("send_ok") is False:
                agent_issues.append("http-send-fail")
            if sc.get("task_keep_ok") is False:
                agent_issues.append("task-keepalive-missing")
            if sc.get("task_boot_ok") is False:
                agent_issues.append("task-boot-missing")
            if sc.get("task_watch_ok") is False:
                agent_issues.append("task-watchdog-missing")
            if sc.get("wmi_ok") is False:
                agent_issues.append("wmi-broken")
            if sc.get("is_system") is False:
                agent_issues.append("not-running-as-SYSTEM")
            if sc.get("rep_urls", 1) == 0:
                agent_issues.append("no-report-url")
        if is_stale:
            verdict = "stale"
        elif is_old:
            verdict = "old_agent"
        elif missing:
            verdict = "missing"
        elif agent_issues:
            verdict = "self_check_fail"
        else:
            verdict = "ok"
        rows.append({
            "pc": pc,
            "agent": ver,
            "ip": d.get("ip", ""),
            "age_min": age_s // 60,
            "missing": missing,
            "agent_issues": agent_issues,
            "agent_up_s": sc.get("agent_up_s") if sc else None,
            "verdict": verdict,
        })
    summary = {
        "total":            len(rows),
        "ok":               sum(1 for r in rows if r["verdict"] == "ok"),
        "stale":            sum(1 for r in rows if r["verdict"] == "stale"),
        "old_agent":        sum(1 for r in rows if r["verdict"] == "old_agent"),
        "missing":          sum(1 for r in rows if r["verdict"] == "missing"),
        "self_check_fail":  sum(1 for r in rows if r["verdict"] == "self_check_fail"),
        "current_version":  current_version,
    }
    rows.sort(key=lambda r: (0 if r["verdict"] == "stale" else
                             1 if r["verdict"] == "old_agent" else
                             2 if r["verdict"] == "self_check_fail" else
                             3 if r["verdict"] == "missing" else 4,
                             -r["age_min"]))
    return {"rows": rows, "summary": summary}


def apply_fixes(app, audit_result):
    """Queue the right fix for each per-PC verdict and return what was queued. Never raises."""
    pushed = {"update_now": [], "enabler": [], "self_heal": [], "skipped": []}
    rows = audit_result.get("rows") or []
    for r in rows:
        pc = r["pc"]
        v = r["verdict"]
        if v == "ok":
            pushed["skipped"].append(pc); continue
        # 2.9.61 self_check_fail: agent is reachable + current but a task went missing. Queue
        # 'self-heal' want so the agent repairs its own tasks on the next poll.
        if v == "self_check_fail":
            try:
                app.queue_agent_want(pc, "self-heal")
                pushed["self_heal"].append(pc)
            except Exception:
                pass
            continue
        # Queue update-now on the LAN agent-want channel for every non-ok PC. Agents on 2.3.2+
        # self-update from it; older ones ignore it harmlessly.
        try:
            app.queue_agent_want(pc, "update-now")
            pushed["update_now"].append(pc)
        except Exception:
            pass
        # Very old (2.3.0 / 2.3.1) agents can't self-update - push the Setup enabler to their
        # Startup folder via SMB so the current agent installs itself at next login.
        try:
            if r.get("agent") and _cmp(r["agent"], "2.3.2") < 0:
                fn = getattr(app, "_push_enabler_one", None) or getattr(app, "push_enabler_to_startup", None)
                if fn:
                    try:
                        fn(pc)
                        pushed["enabler"].append(pc)
                    except Exception:
                        pass
        except Exception:
            pass
    return pushed
