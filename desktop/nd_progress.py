"""nd_progress.py - live progress and a real time-left for "Fix my PC" (pure logic).

Rakesh, 1 Dec: "update the agent so it show live process of pc cleaning and how much time needed more for
finish everything". Before this the status file said only which step was running, so a long step looked like
a hang and nobody knew whether to wait or give up.

The time left is honest, in this order of preference:
  1. how long each step took ON THIS PC last time (the agent saves them), because a 10-year-old office PC and
     a new one are not comparable;
  2. failing that, TYPICAL below - measured, not invented;
  3. and the step that can genuinely take half an hour (a Windows repair) is NEVER hidden behind an average:
     it is named, with its own range.
"""
from __future__ import annotations

import json

# label -> typical seconds on an office PC. The order is the order the agent runs them in.
TYPICAL = [
    ("starting", 2),
    ("Temporary files", 45),
    ("Internet cache", 25),
    ("Crash dumps", 5),
    ("Chrome cache", 30),
    ("Edge cache", 20),
    ("Windows temp", 40),
    ("Windows Update leftovers", 60),
    ("Prefetch", 5),
    ("Windows disk cleanup", 120),
    ("Checking Windows health", 90),
    ("Repairing Windows (this can take 15-30 min)", 1200),
    ("Emptying Recycle Bin", 15),
    ("Flushing DNS", 2),
    ("Updating details", 20),
]
ORDER = [k for k, _ in TYPICAL]
SECONDS = dict(TYPICAL)
LONG = {"Repairing Windows (this can take 15-30 min)"}


def step_of(label):
    """1-based position of this step, and how many there are. 0 when the label is not one of ours."""
    try:
        return ORDER.index(label) + 1, len(ORDER)
    except ValueError:
        return 0, len(ORDER)


def seconds_left(label, in_step=0, history=None):
    """How much longer the whole run needs, from the step it is on now. `in_step` is the seconds already
    spent inside that step, `history` the per-step seconds measured on this PC last time."""
    hist = {str(k): float(v) for k, v in (history or {}).items() if _num(v)}
    n, _ = step_of(label)
    if not n:
        return None
    left = 0.0
    for i, key in enumerate(ORDER, start=1):
        if i < n:
            continue
        typ = hist.get(key, SECONDS[key])
        left += max(0.0, typ - in_step) if i == n else typ
    return int(left)


def _num(v):
    try:
        float(v)
        return True
    except (TypeError, ValueError):
        return False


def human(secs):
    """A time a person can act on. Deliberately rounded: a false 'about 1 minute' is worse than 'a few'."""
    if secs is None:
        return ""
    if secs < 45:
        return "less than a minute left"
    if secs < 90:
        return "about a minute left"
    if secs < 3600:
        return "about %d min left" % round(secs / 60.0)
    return "about %.1f hours left" % (secs / 3600.0)


def line(label, in_step=0, history=None):
    """The one line shown on the PC and in the app."""
    n, total = step_of(label)
    if not n:
        return label
    left = seconds_left(label, in_step, history)
    tail = " - this one can take 15-30 minutes on its own" if label in LONG else ""
    return f"step {n} of {total}: {label} ({human(left)}){tail}"


def parse(text):
    """The agent's prog-<PC>.json. Returns {} for anything unexpected - a half-written file must never
    break the page reading it."""
    try:
        d = json.loads(text)
    except (ValueError, TypeError):
        return {}
    if not isinstance(d, dict):
        return {}
    out = {}
    for k in ("pc", "state", "label", "note"):
        if isinstance(d.get(k), str):
            out[k] = d[k][:200]
    for k in ("step", "total", "in_step", "left", "started", "updated"):
        if _num(d.get(k)):
            out[k] = float(d[k])
    hist = d.get("history")
    if isinstance(hist, dict):
        out["history"] = {str(k): float(v) for k, v in hist.items() if _num(v)}
    return out


def stale(prog, now, after=180):
    """A run whose agent stopped writing. Without this a PC that was switched off mid-clean would show
    'step 9 of 15' for ever, which is worse than saying nothing."""
    up = prog.get("updated")
    return bool(up) and (now - up) > after


def summary(prog, now):
    """One line for the app. '' when there is nothing worth showing."""
    if not prog:
        return ""
    state = prog.get("state") or ""
    pc = prog.get("pc") or "this PC"
    if state == "DONE":
        return f"{pc}: cleaning finished{(' - ' + prog['note']) if prog.get('note') else ''}"
    if state == "FAILED":
        return f"{pc}: cleaning stopped - {prog.get('note') or 'no reason given'}"
    if state != "RUNNING":
        return ""
    if stale(prog, now):
        mins = int((now - prog["updated"]) / 60)
        return f"{pc}: no word from the cleaner for {mins} min - it may have been switched off"
    return f"{pc}: " + line(prog.get("label", ""), prog.get("in_step", 0) or 0, prog.get("history"))


def read_all(folders, now, keep=3600):
    """Every PC's prog-<PC>.json across the agent folders, newest first. A finished or failed run is kept
    for an hour so the result is still on screen when somebody looks up a minute later."""
    import os
    out, seen = [], set()
    for folder in folders or ():
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for name in names:
            if not (name.startswith("prog-") and name.endswith(".json")):
                continue
            path = os.path.join(folder, name)
            try:
                with open(path, "r", encoding="utf-8", errors="replace") as f:
                    p = parse(f.read())
            except OSError:
                continue
            pc = (p.get("pc") or name[5:-5]).upper()
            if not p or pc in seen:
                continue
            if p.get("state") != "RUNNING" and p.get("updated") and now - p["updated"] > keep:
                continue
            seen.add(pc)
            p["pc"] = pc
            out.append(p)
    out.sort(key=lambda p: -(p.get("updated") or 0))
    return out
