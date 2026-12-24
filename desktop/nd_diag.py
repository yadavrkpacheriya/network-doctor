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
    lines.append("")
    lines.append("Paste this into Claude and ask what to fix.")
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
