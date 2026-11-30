r"""nd_passkey.py - who is asking for your passkeys / security keys (pure logic, no Windows calls).

Rakesh, 30 Nov: a "Sign in with a passkey - Passkey for google.com" box kept appearing on his PC. The Windows
WebAuthN log showed the requests came from a program, not from a web page he had opened: nine from the Claude
desktop app (every ~4 h) and one from UltraViewer, all cancelled. Nothing was signed in, but his point stands:
"we are not sure is it breach or genuine ... make things more better for all systems so that this type of
things can find and solve by Network Doctor automatically".

So Network Doctor now reads that log on this PC and on every PC running the agent, and says in plain words
WHICH PROGRAM asked for WHICH site's passkey, when, how often and whether it succeeded. A request from an
ordinary browser the user drove is normal. A request from a remote-control tool, a background service or any
program at a fixed interval is not, and is raised as an alert until the user marks that program as expected.

This module only parses and judges; reading the log and showing the result is done by the app and the agent.
"""
from __future__ import annotations

import re
import time

# The events the Windows "Microsoft-Windows-WebAuthN/Operational" log writes for one request.
E_REQUEST = (1103, 1003)          # a request started (1103 carries RpId = the site)
E_PROPERTY = 2106                 # a property of the calling program (ImageName / Application / package)
E_RESULT = (2253, 2302, 1006)     # how it ended

# What the result codes mean, in words a person can act on.
ERRORS = {
    "0x0": ("ok", "completed - a passkey WAS used"),
    "0x80090035": ("cancelled", "no security key was present (nobody plugged one in)"),
    "0x800704c7": ("cancelled", "cancelled by the user"),
    "0x8009002d": ("failed", "the request was refused by Windows"),
    "0x80090036": ("cancelled", "the user did not finish it"),
    "0x1": ("failed", "the request failed"),
    "0x8010001d": ("cancelled", "no security-key reader was available"),
    "0x80090029": ("failed", "Windows does not support that kind of key here"),
    "0x80090027": ("cancelled", "the request was closed before it finished"),
}
# Programs it is normal to see here: the user is in front of them and chose to sign in.
BROWSERS = ("chrome.exe", "msedge.exe", "firefox.exe", "brave.exe", "opera.exe", "vivaldi.exe", "iexplore.exe",
            "safari.exe", "chromium.exe", "arc.exe", "yandex.exe")
# Programs that have no business asking for a web passkey at all - these are raised straight away.
REMOTE_TOOLS = ("ultraviewer", "anydesk", "teamviewer", "rustdesk", "ammyy", "supremo", "aeroadmin", "radmin",
                "quickassist", "vnc", "splashtop", "gotomypc", "dameware", "screenconnect", "atera", "syncro")
REPEAT_MIN = 3                    # this many requests from one program in a day is a pattern, not a one-off


def _data(block):
    """The <Data Name='x'>v</Data> pairs of one event."""
    return {m.group(1): m.group(2).strip() for m in
            re.finditer(r"<Data Name=['\"]([^'\"]+)['\"]>(.*?)</Data>", block, re.S)}


def _epoch(text):
    """'2026-11-30T08:20:51.4297971Z' -> seconds (UTC), keeping the fraction: several events of one request
    share the same second, and their ORDER is what ties a program to its request."""
    text = str(text or "")
    try:
        whole = time.mktime(time.strptime(text[:19], "%Y-%m-%dT%H:%M:%S")) - time.timezone
    except Exception:  # noqa: BLE001
        return 0.0
    m = re.match(r"\.(\d+)", text[19:])
    return whole + (float("0." + m.group(1)) if m else 0.0)


def parse_log(xml):
    """The WebAuthN operational log (wevtutil ... /f:xml output, any order) -> one row per REQUEST:
    {t, when, site, program, app, result, verdict, detail}. Events are tied together by their TransactionId,
    and the calling program is the ImageName/Application property Windows records for that request."""
    events = []
    for block in re.findall(r"<Event[ >].*?</Event>", str(xml or ""), re.S):
        m = re.search(r"<EventID[^>]*>(\d+)<", block)
        tm = re.search(r"SystemTime=['\"]([^'\"]+)['\"]", block)
        if not m or not tm:
            continue
        events.append((_epoch(tm.group(1)), int(m.group(1)), _data(block)))
    events.sort(key=lambda e: e[0])
    reqs, order = {}, []

    def req(tid, t):
        if tid not in reqs:
            reqs[tid] = {"t": t, "site": "", "program": "", "app": "", "result": "", "code": ""}
            order.append(tid)
        return reqs[tid]

    # Windows writes the calling program's properties (2106) WITHOUT a transaction id, and a credential
    # enumeration can run in between with an id of its own - so the properties are attached to the last
    # SIGN-IN request (the one that carried the site), not simply to the last event seen.
    last, last_site = None, None
    for t, eid, d in events:
        tid = d.get("TransactionId") or (last_site if eid == E_PROPERTY else last) or f"t{int(t)}"
        if eid in E_REQUEST or eid in E_RESULT:
            last = tid
        r = req(tid, t)
        if eid in E_REQUEST and d.get("RpId"):
            r["site"] = d["RpId"].lower()
            r["t"] = r["t"] or t
            last_site = tid
        elif eid == E_PROPERTY:
            name, value = d.get("Name", ""), d.get("Value", "")
            if name == "ImageName" and value:
                r["program"] = value
            elif name in ("Application", "WIN://SYSAPPID") and value and not r["app"]:
                r["app"] = value
        elif eid in E_RESULT:
            code = (d.get("Win32Error") or d.get("Error") or "").lower()
            if code:                     # several codes can be written; a known one wins over an unknown one
                if code in ERRORS or not r["code"] or r["code"] not in ERRORS:
                    r["code"] = code
    out = []
    for tid in order:
        r = reqs[tid]
        if not r["site"] and not r["program"]:
            continue                                  # noise: an event that belongs to no real request
        kind, detail = ERRORS.get(r["code"], ("unknown", f"ended with {r['code'] or 'no result'}"))
        out.append({"t": r["t"], "when": time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(r["t"])),
                    "site": r["site"] or "(not stated)", "program": r["program"],
                    "app": r["app"] or exe_of(r["program"]), "result": kind, "detail": detail})
    out.sort(key=lambda r: -r["t"])
    return out


def exe_of(path):
    return (str(path or "").replace("/", "\\").rsplit("\\", 1)[-1] or "").lower()


def is_browser(program):
    return exe_of(program) in BROWSERS


def is_remote_tool(program):
    low = str(program or "").lower()
    return any(w in low for w in REMOTE_TOOLS)


def judge(rows, allowed=(), now=None, repeat_min=REPEAT_MIN):
    """Group the requests by program and say what to do about each.
    allowed: programs (exe names or full paths) the user has marked as expected.
    Returns rows of {program, app, exe, site(s), count, first, last, level, title, why, what}
    level: 'critical' (a passkey really was used by a non-browser, or a remote-control tool asked),
           'warning' (a non-browser keeps asking), 'note' (a browser, or something already allowed)."""
    now = float(now if now is not None else time.time())
    ok = {exe_of(a) or str(a).lower() for a in allowed or ()}
    by = {}
    for r in rows:
        key = exe_of(r["program"]) or (r.get("app") or "").lower() or "(unknown program)"
        g = by.setdefault(key, {"exe": key, "program": r["program"], "app": r.get("app") or key,
                                "sites": set(), "count": 0, "first": r["t"], "last": r["t"], "used": False})
        if r["site"] and r["site"] != "(not stated)":
            g["sites"].add(r["site"])
        g["count"] += 1
        g["first"] = min(g["first"], r["t"])
        g["last"] = max(g["last"], r["t"])
        g["used"] = g["used"] or r["result"] == "ok"
        g["program"] = g["program"] or r["program"]
    out = []
    for g in by.values():
        sites = ", ".join(sorted(s for s in g["sites"] if s)) or "(not stated)"
        day = now - 86400
        recent = g["last"] >= day
        allowed_here = g["exe"] in ok or str(g["program"]).lower() in ok
        name = g["app"] or g["exe"]
        if g["used"] and not is_browser(g["program"]):
            level = "critical"
            title = f"A passkey for {sites} was really used by {name}"
            why = ("A program that is not a web browser completed a passkey sign-in on this PC. If that was "
                   "not you, the account it belongs to should be checked now.")
            what = f"Check the account at {sites} for a new sign-in, then stop {name} from running."
        elif is_remote_tool(g["program"]):
            level = "critical"
            title = f"Remote-control software {name} asked for your {sites} passkey"
            why = ("Remote-control tools have no reason to ask for a website passkey. Someone connected to "
                   "this PC, or the tool is showing a sign-in page.")
            what = (f"Cancel the box, check whether {name} has a session connected right now, and close it. "
                    f"Never approve a passkey you did not start yourself.")
        elif allowed_here:
            level = "note"
            title = f"{name} asked for a {sites} passkey ({g['count']}x) - you marked this one as expected"
            why = "You told Network Doctor this program is allowed to ask."
            what = "Nothing to do."
        elif not is_browser(g["program"]) and g["count"] >= repeat_min:
            level = "warning"
            title = f"{name} keeps asking for your {sites} passkey ({g['count']}x)"
            why = ("A program that is not a web browser asks again and again, which usually means it is "
                   "holding a sign-in page open in the background.")
            what = (f"Open {name}, sign in there once (or sign out of it), and the box stops. If you do not "
                    f"know this program, mark it as 'not mine' and close it.")
        elif not is_browser(g["program"]):
            level = "warning"
            title = f"{name} asked for your {sites} passkey"
            why = "A program that is not a web browser asked Windows for a website passkey."
            what = f"If you did not start it yourself, cancel the box and check what {name} is."
        else:
            level = "note"
            title = f"{name} asked for a {sites} passkey ({g['count']}x)"
            why = "A web browser asking is normal - it happens when a sign-in page offers a passkey."
            what = "Nothing to do."
        out.append({"exe": g["exe"], "program": g["program"], "app": name, "sites": sites, "count": g["count"],
                    "first": g["first"], "last": g["last"], "recent": recent, "used": g["used"],
                    "level": level, "title": title, "why": why, "what": what, "allowed": allowed_here})
    order = {"critical": 0, "warning": 1, "note": 2}
    out.sort(key=lambda g: (order[g["level"]], -g["last"]))
    return out


def alerts_for(groups, pc=""):
    """The alert lines Network Doctor should raise (one per program that needs attention)."""
    out = []
    where = f" on {pc}" if pc else ""
    for g in groups:
        if g["level"] == "note" or not g["recent"]:
            continue
        out.append({"sev": "critical" if g["level"] == "critical" else "warning",
                    "text": g["title"] + where, "fix": g["what"], "kind": "passkey_prompt", "exe": g["exe"]})
    return out


def summary(groups):
    """One line for the page header."""
    if not groups:
        return "No program has asked for a passkey on this PC in the period read."
    bad = [g for g in groups if g["level"] != "note"]
    n = sum(g["count"] for g in groups)
    if not bad:
        return f"{n} passkey request(s), all from web browsers you used - nothing unusual."
    return (f"{n} passkey request(s); {len(bad)} program(s) need a look - "
            + ", ".join(g["app"] for g in bad[:4]))
