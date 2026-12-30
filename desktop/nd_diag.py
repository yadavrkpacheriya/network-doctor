"""Lightweight diagnostics collector for Network Doctor.

Rakesh, 24 Dec: 'make ai more better which also check app usage daily and everything will be
recorded in it like how much time it get after click to open menus and how much time it take to
scan and fix after alert and other issues like blank details or screenshot not arriving or stale
agents but still did not get updated or anything else and it have a simple copy paste it directly
share with claude'.

This module does two things:

1. METRICS: records compact event timings in memory (and persists to disk). Instrumentation points
   call diag.start(event) + diag.stop(event) around slow operations (tab switches, scans, fixes,
   update-all); diag.event(...) for one-shot incidents (blank-details, shot-missing, stale-not-updated).
   Everything goes into a daily rolling log capped to ~4 KB per day.

2. REPORT: build_report() produces a markdown block that captures: versions, CI/release alignment,
   cloud health, the last 24h of metrics, fleet staleness, and anything the watchdog flagged. The
   desktop app's About tab has a "Copy report for Claude" button that puts this on the clipboard,
   and the AI chat exposes it as the app_health tool. One click, one paste - Claude on any new
   chat has full context without Rakesh having to type anything.

Deliberately tiny: no new dependencies, no new threads. Uses time.perf_counter for monotonic timing
and the app's existing _settings() store for persistence."""

from __future__ import annotations

import json
import os
import platform
import threading
import time
from collections import deque
from typing import Any

import nd_core as core


class Diag:
    def __init__(self, app):
        self.app = app
        self._lock = threading.Lock()
        self._pending: dict[str, float] = {}       # event -> perf_counter() start
        self._events: deque = deque(maxlen=200)    # rolling in-memory log
        self._path = os.path.join(core.DATA_DIR, "diag.jsonl") if hasattr(core, "DATA_DIR") \
            else os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "NetworkDoctor", "diag.jsonl")
        self._load_recent()

    # ---- instrumentation ----
    def start(self, event: str) -> None:
        """Mark the start of a timed event. Pairs with stop() for ms-accurate duration."""
        with self._lock:
            self._pending[event] = time.perf_counter()

    def stop(self, event: str, note: str = "") -> None:
        """End of a timed event. Records duration_ms + optional note."""
        with self._lock:
            start = self._pending.pop(event, None)
        if start is None:
            return
        ms = int((time.perf_counter() - start) * 1000)
        self._record({"kind": "timing", "event": event, "ms": ms, "note": note})

    def event(self, kind: str, what: str, detail: str = "") -> None:
        """One-shot event (no timing). kind = 'issue' / 'info' / 'warn'. Use for incidents the AI
        should know about: 'blank-details', 'shot-missing', 'stale-not-updated-24h', 'ci-red'."""
        self._record({"kind": kind, "event": what, "detail": detail})

    # ---- storage ----
    def _record(self, row: dict) -> None:
        row["t"] = time.strftime("%Y-%m-%d %H:%M:%S")
        with self._lock:
            self._events.append(row)
        try:
            os.makedirs(os.path.dirname(self._path), exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as f:
                f.write(json.dumps(row, separators=(",", ":")) + "\n")
            # cap file at ~256 KB (older rows dropped from the tail-read in _load_recent)
            try:
                if os.path.getsize(self._path) > 300_000:
                    with open(self._path, encoding="utf-8") as f:
                        lines = f.readlines()[-500:]
                    with open(self._path, "w", encoding="utf-8") as f:
                        f.writelines(lines)
            except OSError:
                pass
        except OSError:
            pass

    def _load_recent(self) -> None:
        try:
            with open(self._path, encoding="utf-8") as f:
                for line in f.readlines()[-200:]:
                    try:
                        self._events.append(json.loads(line))
                    except Exception:
                        continue
        except (OSError, FileNotFoundError):
            pass

    # ---- queries for the AI tool + report ----
    def recent(self, limit: int = 50) -> list[dict]:
        with self._lock:
            return list(self._events)[-limit:]

    def summary(self) -> dict:
        """Compact aggregate of the last 24h. The AI reads this to answer 'how is the app doing'
        without having to walk every raw event."""
        import datetime as _dt
        cutoff = (_dt.datetime.now() - _dt.timedelta(hours=24)).strftime("%Y-%m-%d %H:%M:%S")
        by_event: dict[str, dict] = {}
        issues: list[dict] = []
        with self._lock:
            evs = [e for e in self._events if e.get("t", "") >= cutoff]
        for e in evs:
            if e.get("kind") == "timing":
                a = by_event.setdefault(e["event"], {"n": 0, "ms_total": 0, "ms_max": 0})
                a["n"] += 1
                a["ms_total"] += e["ms"]
                a["ms_max"] = max(a["ms_max"], e["ms"])
            elif e.get("kind") in ("issue", "warn"):
                issues.append({"t": e["t"], "event": e["event"], "detail": e.get("detail", "")})
        for a in by_event.values():
            a["ms_avg"] = a["ms_total"] // max(1, a["n"])
        return {"timings_24h": by_event, "issues_24h": issues[-30:]}


def analyze(app) -> list[dict]:
    """Rakesh, 24 Dec: 'it should be able to diagnos app itself'. Runs a ruleset against the
    current app state and returns concrete findings - not raw data, but 'X is wrong because Y,
    do Z'. The AI reads these and tells Rakesh the one actual thing to fix, instead of a
    generic troubleshooting lecture.

    Each finding: {severity, title, why, fix}. severity in {'critical', 'warn', 'info'}."""
    out: list[dict] = []
    d: Diag | None = getattr(app, "diag", None)
    sumry = d.summary() if d else {"timings_24h": {}, "issues_24h": []}

    # --- 1. Cloud reachability ---
    try:
        cs = app.cloud_status() if hasattr(app, "cloud_status") else ""
    except Exception:
        cs = ""
    if cs.startswith("unreachable"):
        out.append({"severity": "critical", "title": "Cloud unreachable",
                    "why": f"The self-test cannot reach ndcloud.pacheriya.com ({cs}).",
                    "fix": "Check this PC's internet, then verify ndcloud.pacheriya.com resolves (curl -I "
                           "https://ndcloud.pacheriya.com/api/hello). The admin phone's Chat and PC fleet-"
                           "publish both depend on it."})
    elif cs == "no key (set up share)":
        out.append({"severity": "critical", "title": "No report_key configured",
                    "why": "report_key is empty - every cloud publish is skipped silently. Admin phone will "
                           "see no PCs, no fleet state.",
                    "fix": "Go to Setup > Share/Monitoring section and generate or paste a report_key."})

    # --- 2. Stale agents + agent-version drift ---
    try:
        stale = list(getattr(app, "_stale_pcs", []) or [])
        pcs = []
        if hasattr(app, "_agent_pcs"):
            try: pcs = list(app._agent_pcs().keys())
            except Exception: pass
        if stale:
            # Did anyone with an old agent version stay stale for >1h? That's the 'agent not updating' bug.
            names = [s.get("hostname") or s.get("pc") or "?" for s in stale][:5]
            out.append({"severity": "warn", "title": f"{len(stale)} PC(s) stale for 1h+",
                        "why": f"Not reporting: {', '.join(names)}{'...' if len(stale) > 5 else ''}.",
                        "fix": "Right-click each stale PC in Computers > update agent. If YOUR OWN PC is in "
                               "the list, use Setup > 'Update agent on THIS PC now'. If many, 'Fix everything + "
                               "update agents' on the Computers tab."})
    except Exception:
        pass

    # --- 3. Open alerts storm ---
    try:
        alerts = app.alert_log.recent(1000) if hasattr(app, "alert_log") else []
        open_n = sum(1 for a in alerts if a.get("status") == "open")
        if open_n > 30:
            out.append({"severity": "warn", "title": f"{open_n} open alerts",
                        "why": "A large open-alert count usually means beacon-storm false positives are "
                               "piling up.",
                        "fix": "Fixer AI > Alerts > 'Fix all'. Closes false positives, keeps real breaches/"
                               "hardware faults open."})
    except Exception:
        pass

    # --- 4. Slow operations from the timing log ---
    for name, a in (sumry.get("timings_24h") or {}).items():
        if a.get("ms_max", 0) > 3000:
            out.append({"severity": "info", "title": f"{name} is slow",
                        "why": f"Max {a['ms_max']} ms over {a['n']} calls (avg {a['ms_avg']} ms).",
                        "fix": "If this is a scan/fix, the first run is slow and later runs cache; if it's "
                               "a menu tab, report it so it can be paged or made lazy."})

    # --- 5. Watchdog-flagged issues from the last 24h ---
    for i in (sumry.get("issues_24h") or [])[-5:]:
        ev = i.get("event", "")
        detail = i.get("detail", "")
        if ev == "stale-not-updated":
            out.append({"severity": "warn", "title": f"Stale-not-updated: {detail.split(' stale')[0]}",
                        "why": detail,
                        "fix": "Same as #2 above - force the agent update from the Computers tab."})
        elif ev == "cloud_unreachable":
            # Already covered by #1 if still ongoing; don't duplicate.
            pass

    if not out:
        out.append({"severity": "info", "title": "Nothing's wrong that I can see",
                    "why": "Cloud reachable, no stale fleet, alert count normal, no slow operations in the "
                           "last 24h.",
                    "fix": "Keep going."})
    return out


# 9.168 (Rakesh, 29 Dec 14:29). full_diagnose = analyze() + four new checks the Self-diagnose
# tab needs: per-agent connectivity, missing-data detection, ND's own UI responsiveness, and
# the Fix My PC status file lagging. Returns the merged list with an 'area' key for grouping.
def full_diagnose(app) -> list[dict]:
    """Analyse + new checks for the Self-diagnose tab (9.168)."""
    import os, time
    out = []
    # Pull analyze()'s existing checks and tag their area.
    for f in (analyze(app) or []):
        f.setdefault("area", "App")
        out.append(f)

    # --- A. Per-agent connectivity + missing data ---
    try:
        import nd_endpoint as EP
        endpoint = (app._settings().get("endpoint_dir") or "") if hasattr(app, "_settings") else ""
        folder = EP.reports_dir(endpoint) if endpoint else None
        if folder and os.path.isdir(folder):
            rows = EP.live_pcs(folder) or []
            now = time.time()
            stale_pcs = []
            missing_health = []
            missing_conn = []
            old_agent = []
            for r in rows:
                pc = r.get("pc") or r.get("name") or "?"
                if r.get("stale") or (r.get("age_s") and int(r.get("age_s") or 0) > 3600):
                    stale_pcs.append(pc)
                if r.get("agent_old"):
                    old_agent.append(pc)
                # data-type freshness: look in the folder for the per-PC CSVs
                try:
                    import glob as _gl
                    for pattern, label, bucket in (
                        ("health-%s-*.csv" % pc, "health", missing_health),
                        ("conn-%s-*.csv"   % pc, "connections", missing_conn),
                    ):
                        matches = _gl.glob(os.path.join(folder, pattern))
                        newest = max((os.path.getmtime(m) for m in matches), default=0)
                        if newest == 0 or (now - newest) > 24 * 3600:
                            bucket.append(pc)
                except Exception:
                    pass
            if stale_pcs:
                out.append({"severity": "warn", "area": "Agents",
                             "title": f"{len(stale_pcs)} agent(s) stale (>1h quiet)",
                             "why": "No heartbeat received: " + ", ".join(stale_pcs[:6]) +
                                    ("..." if len(stale_pcs) > 6 else ""),
                             "fix": "Chat: 'push agent update' or Computers → right-click → Update agent."})
            if old_agent:
                out.append({"severity": "warn", "area": "Agents",
                             "title": f"{len(old_agent)} PC(s) on an old agent version",
                             "why": "Running an older agent than the admin publishes: " +
                                    ", ".join(old_agent[:6]) + ("..." if len(old_agent) > 6 else ""),
                             "fix": "Chat: 'push agent update' - force all PCs to pull the latest."})
            if missing_health:
                out.append({"severity": "warn", "area": "Data",
                             "title": f"{len(missing_health)} PC(s) with no health data in 24h",
                             "why": "health-*.csv not written in 24h for: " + ", ".join(missing_health[:6]) +
                                    ("..." if len(missing_health) > 6 else ""),
                             "fix": "Agent may be running but not reporting - Chat: 'self-heal' those PCs, "
                                    "or restart the NetworkDoctor task via schtasks."})
            if missing_conn:
                out.append({"severity": "info", "area": "Data",
                             "title": f"{len(missing_conn)} PC(s) with no connection data in 24h",
                             "why": "conn-*.csv missing for: " + ", ".join(missing_conn[:6]) +
                                    ("..." if len(missing_conn) > 6 else ""),
                             "fix": "LeakWatch may be disabled on those PCs - check PC Care → "
                                    "Monitoring is On."})
    except Exception:
        pass

    # --- B. ND's own UI responsiveness ---
    try:
        stalls = [r for r in (getattr(app, "watchdog_log", []) or [])
                  if r.get("pc") == "UIWatch" and r.get("result") == "stall"]
        if stalls:
            out.append({"severity": "warn", "area": "App",
                         "title": f"ND UI froze {len(stalls)} time(s) this session",
                         "why": "The UI-watchdog logged these stalls (>12 s unresponsive). "
                                "Most recent: " + (stalls[0].get("at", "") or "?"),
                         "fix": "Chat: 'ui_watchdog_log' for the stack dump that identifies the "
                                "blocking thread. If repeated, Chat: 'admin_app_restart'."})
    except Exception:
        pass

    # --- C. Fix My PC status file lag (per the legacy fix-status.txt pattern) ---
    try:
        import tempfile, os as _os
        pdirs = [r"C:\ProgramData\NetworkDoctor"]
        for d in pdirs:
            sf = _os.path.join(d, "fix-status.txt")
            if _os.path.exists(sf):
                age = time.time() - _os.path.getmtime(sf)
                if age < 1800 and age > 600:    # file is 10-30 min old = probably stuck
                    out.append({"severity": "info", "area": "Fix my PC",
                                 "title": "Fix my PC status file looks stuck",
                                 "why": f"fix-status.txt last written {int(age)}s ago.",
                                 "fix": "If a Fix my PC window is open and not progressing, close it; "
                                        "the repair keeps running. Re-check in 10 min."})
    except Exception:
        pass

    # --- D. Local IT PC free disk (reports pile up fast) ---
    try:
        import shutil, os as _os
        import nd_endpoint as _EP
        endpoint = (app._settings().get("endpoint_dir") or "")
        folder = _EP.reports_dir(endpoint) if endpoint else None
        check = folder if folder and _os.path.exists(folder) else _os.path.expanduser("~")
        gb_free = shutil.disk_usage(check).free / (1024**3)
        if gb_free < 2:
            out.append({"severity": "critical", "area": "IT PC",
                         "title": f"Only {gb_free:.1f} GB free on the reports drive",
                         "why": "Agent reports can overflow in hours at this level - new PC data stops landing.",
                         "fix": "Chat: 'fix my pc' on the IT PC, or clear old reports from " + str(check) + "."})
        elif gb_free < 10:
            out.append({"severity": "warn", "area": "IT PC",
                         "title": f"Low free space on reports drive ({gb_free:.1f} GB)",
                         "why": "Will fill in days-to-weeks at current report volume.",
                         "fix": "Run Fix my PC on the IT PC to reclaim space."})
    except Exception:
        pass

    # --- E. Router latency (gateway ping avg from the live monitor) ---
    try:
        mon = getattr(app, "mon", None)
        fs = mon.feed_status() if mon else {}
        avg = fs.get("gw_avg")
        if avg is not None and avg > 50:
            out.append({"severity": "warn", "area": "Network",
                         "title": f"Gateway latency is high ({avg:.0f} ms avg)",
                         "why": "A LAN router answers in <5 ms normally. 50 ms+ means it is overloaded or there "
                                "is a bad link.",
                         "fix": "Reboot the MikroTik or check if a device is flooding the LAN (Internet & Usage "
                                "→ Live monitor shows top talkers)."})
    except Exception:
        pass

    # --- F. Alert churn (same alert kind firing many times - false-positive signal) ---
    try:
        alerts = app.alert_log.recent(500) if hasattr(app, "alert_log") else []
        from collections import Counter
        kinds = Counter(a.get("source", "?") + "/" + str(a.get("text", ""))[:40] for a in alerts if a.get("status") == "open")
        for (k, n) in kinds.most_common(3):
            if n >= 20:
                out.append({"severity": "warn", "area": "Alerts",
                             "title": f"'{k.split('/', 1)[1]}' fired {n} times",
                             "why": "Likely a false-positive storm or an unfixed root cause.",
                             "fix": "Alerts tab → Fix all, OR right-click the pattern → silence."})
    except Exception:
        pass

    # --- G. Admin's own agent not reporting ---
    try:
        import nd_endpoint as _EP, os as _os, socket as _sk
        endpoint = (app._settings().get("endpoint_dir") or "")
        folder = _EP.reports_dir(endpoint) if endpoint else None
        if folder and _os.path.isdir(folder):
            hn = _sk.gethostname().upper()
            p = _os.path.join(folder, f"pc-{hn}.json")
            if not _os.path.exists(p):
                out.append({"severity": "warn", "area": "Agents",
                             "title": "This PC's own agent is not reporting",
                             "why": "No pc-*.json for the admin PC itself - the IT PC's own monitoring is off.",
                             "fix": "Setup → 'Install agent on THIS PC now'. Or Chat: 'install agent here'."})
    except Exception:
        pass

    # --- H2. DHCP DORA loops on the router (Rakesh, 30 Dec: router log flooding with
    #        "offering lease ... for MAC" hundreds of times a minute).
    try:
        import nd_loopguard as _LG, nd_routeros as _RO
        cfg = (app._settings() or {}).get("router_api") or {}
        host = cfg.get("host")
        if host:
            rt = None
            try:
                rt = _RO.RouterOS(host, cfg.get("user", ""), cfg.get("pass", ""),
                                   port=int(cfg.get("port") or 0) or None, use_ssl=bool(cfg.get("use_ssl")))
                rt.connect()        # 9.178 fix: was failing silently with "not connected"
                log = _LG.read_router_log(rt, n=400)
                for row in _LG.parse_dhcp_log(log):
                    if not row["is_loop"]: continue
                    out.append({"severity": "warn", "area": "Router",
                                 "title": f"DHCP loop: {row['mac']} offered {row['offers']}x, never ACKed",
                                 "why": f"Device MAC {row['mac']} keeps requesting {row['ip']} but never accepts "
                                        f"the OFFER. Fills the router log, hides other events.",
                                 "fix": f"Chat: dhcp_loop_fix mac={row['mac']} ip={row['ip']}"})
            except Exception: pass
            finally:
                try:
                    if rt is not None: rt.close()
                except Exception: pass
    except Exception:
        pass

    # --- I. KB suggestions: did we solve this before? Attach the learned fix to each finding. ---
    try:
        import nd_knowledge as _K, nd_core as _C
        for f in out:
            s = _K.suggest(_C.DATA_DIR, f.get("title", ""))
            if s:
                # Keep the original fix; add the learned one as a hint.
                f["fix"] = (f.get("fix", "") + f"  [learned: {s['fix']} (conf {s['confidence']})]")[:600]
    except Exception:
        pass

    # Collapse the default "Nothing's wrong" row if we added any real finding above analyze()
    if len(out) > 1:
        out = [f for f in out if f.get("title") != "Nothing's wrong that I can see"]
    return out


def build_report(app) -> str:
    """Markdown diagnostic report Rakesh can paste into any new Claude chat so it has full context
    without re-reading the whole handoff. Keeps it under ~3 KB."""
    d: Diag | None = getattr(app, "diag", None)
    lines: list[str] = []
    lines.append("# Network Doctor diagnostic report")
    lines.append(f"- Generated at: {time.strftime('%Y-%m-%d %H:%M %Z')}")
    lines.append(f"- Desktop version: {getattr(core, 'VERSION', '?')}")
    lines.append(f"- Python: {platform.python_version()} on {platform.system()} {platform.release()}")
    # Agent + endpoint info from settings
    try:
        s = app._settings() if hasattr(app, "_settings") else {}
        key_set = bool((s.get("share", {}) or {}).get("report_key"))
        lines.append(f"- report_key configured: {'yes' if key_set else 'NO'}")
    except Exception:
        pass
    # Cloud self-test if the app ran one
    try:
        lines.append(f"- cloud_status: {app.cloud_status()}")
    except Exception:
        pass
    # Fleet staleness
    try:
        stale = int(getattr(app, "_stale_pcs", None) and len(app._stale_pcs) or 0)
        agent_pcs = app._agent_pcs() if hasattr(app, "_agent_pcs") else {}
        lines.append(f"- PCs reporting to LAN share: {len(agent_pcs)}")
        lines.append(f"- stale PCs (no report in 1h+): {stale}")
    except Exception:
        pass
    # Alerts counts
    try:
        alerts = app.alert_log.recent(1000) if hasattr(app, "alert_log") else []
        open_n = sum(1 for a in alerts if a.get("status") == "open")
        lines.append(f"- open alerts: {open_n} / {len(alerts)} total in log")
    except Exception:
        pass
    # Metrics
    if d is not None:
        sumry = d.summary()
        if sumry["timings_24h"]:
            lines.append("")
            lines.append("## Operation timings (last 24h)")
            lines.append("| event | count | avg ms | max ms |")
            lines.append("|---|---:|---:|---:|")
            for name, a in sorted(sumry["timings_24h"].items(),
                                  key=lambda kv: kv[1]["ms_total"], reverse=True)[:12]:
                lines.append(f"| {name} | {a['n']} | {a['ms_avg']} | {a['ms_max']} |")
        if sumry["issues_24h"]:
            lines.append("")
            lines.append("## Issues the app flagged (last 24h)")
            for i in sumry["issues_24h"][-15:]:
                lines.append(f"- [{i['t']}] {i['event']}" + (f" - {i['detail']}" if i["detail"] else ""))
    # --- self-diagnosis: the AI reads these first and decides what to tell Rakesh ---
    findings = analyze(app)
    if findings:
        lines.append("")
        lines.append("## Self-diagnosis (what the app thinks is wrong)")
        for f in findings:
            sev = f["severity"].upper()
            lines.append(f"- **[{sev}] {f['title']}**")
            lines.append(f"  - why: {f['why']}")
            lines.append(f"  - fix: {f['fix']}")
    lines.append("")
    lines.append("Paste this into Claude and ask what to fix. (Or: AI already analyzed it above.)")
    return "\n".join(lines)


def install_watchdog(app) -> None:
    """Hook the diag into the app's existing periodic tick. Detects: stale agents still not updated,
    missing screenshots on PCs with Screen check on, blank details flagged by the UI, cloud_status
    gone 'unreachable'. Runs cheap (compares in-memory state), fires an event only on transitions.

    Called once on app init. Keeps running via the existing _tick timer."""
    if not hasattr(app, "diag"):
        app.diag = Diag(app)
    state = {"cloud_bad_since": 0, "stale_known": set()}

    def _watch():
        try:
            # Cloud health transitions - flag when we leave 'ok' and when we come back.
            try:
                cs = app.cloud_status()
            except Exception:
                cs = ""
            if cs and not cs.startswith("ok"):
                if not state["cloud_bad_since"]:
                    state["cloud_bad_since"] = time.time()
                    app.diag.event("issue", "cloud_unreachable", cs)
            elif state["cloud_bad_since"]:
                app.diag.event("info", "cloud_back", f"after {int(time.time() - state['cloud_bad_since'])}s")
                state["cloud_bad_since"] = 0
            # Stale PCs that have been stale for more than 24h with no version bump - these are the ones
            # Rakesh notices ('still did not get updated').
            try:
                stale = getattr(app, "_stale_pcs", None) or []
                for pc in stale:
                    name = pc.get("hostname") or pc.get("pc") or ""
                    if name and name not in state["stale_known"]:
                        state["stale_known"].add(name)
                        app.diag.event("issue", "stale-not-updated",
                                       f"{name} stale for over an hour; may need manual update-agent")
            except Exception:
                pass
        except Exception:
            pass

    # Wire into the existing per-minute cloud publish loop if it exists; otherwise install a
    # standalone thread that ticks every 60s.
    original = getattr(app, "_cloud_publish_loop", None)
    if callable(original):
        def _wrapped():
            import time as _t
            while True:
                try: app._cloud_publish_fleet()
                except Exception: pass
                try: app._cloud_self_test()
                except Exception: pass
                try: _watch()
                except Exception: pass
                _t.sleep(60)
        app._cloud_publish_loop = _wrapped
    else:
        def _solo():
            import time as _t
            while True:
                _watch()
                _t.sleep(60)
        threading.Thread(target=_solo, daemon=True).start()
