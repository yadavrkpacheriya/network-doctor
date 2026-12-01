"""nd_rogue.py - catch a program hiding on a PC, automatically (pure logic).

Rakesh, 1 Dec, after find.exe sat on RAHUL's PC for three hours unnoticed: "make sure breach will not happen
again to any device again on network".

It cannot be promised. What can be done is to make THIS shape impossible to miss, and to say plainly what is
still not covered. Every rule below is drawn from what that program actually did:

    name      find.exe          - a Windows tool's name, but not running from System32
    place     C:\\ProgramData\\VirtuContainer-<guid>\\  - where no real program installs itself
    file      deleted from disk while still running    - nothing honest does this
    work      23,351 CPU seconds, then nothing         - busy when nobody watched, idle when watched
    talk      a TLS session held open to a rented server in Amsterdam, with no DNS name behind it

One of these alone is weak evidence: an installer runs from Temp, a portable tool lives in AppData. Together
they are not ambiguous, so the score is what raises the alarm, not any single rule.

What this does NOT cover, said here so the screen can say it too: a phone, a camera or a TV on the same
network runs nothing of ours, so nothing here sees inside it. For those, the only signals are the router's -
which device talked to what, and for how long.
"""
from __future__ import annotations

# Names that belong to Windows. Anywhere other than System32/SysWOW64, one of these is a disguise.
SYSTEM_NAMES = {
    "find.exe", "svchost.exe", "csrss.exe", "lsass.exe", "winlogon.exe", "services.exe", "explorer.exe",
    "taskhost.exe", "taskhostw.exe", "spoolsv.exe", "dwm.exe", "conhost.exe", "rundll32.exe",
    "smss.exe", "wininit.exe", "dllhost.exe", "sihost.exe", "ctfmon.exe", "audiodg.exe", "lsm.exe",
    "msdtc.exe", "wuauclt.exe", "searchindexer.exe", "fontdrvhost.exe", "runtimebroker.exe",
}
# A few of those names do NOT live in System32 - Explorer sits directly in C:\Windows. Without this the
# genuine Windows Explorer was flagged on every PC, every hour (Rakesh, 1 Dec: a "warning" on all 9).
OWN_HOME = {
    "explorer.exe": ("\\windows\\explorer.exe",),
}

# Addresses IT has confirmed. A connection to one of these never counts towards a score, and reports name it
# instead of calling it unknown. Rakesh, 1 Dec: 103.155.204.191:9853 is the hosted Tally server that
# RAHUL-ACCOUNTS, BRIJESH, Raj Kapoor and SANDEEP all reach with Remote Desktop.
KNOWN_IPS = {
    "103.155.204.191": "Tally remote desktop server (confirmed by IT, 1 Dec 2026)",
}

# Folders a program may legitimately run from. Anything else is worth a point.
GOOD_PLACES = ("\\windows\\", "\\program files\\", "\\program files (x86)\\")
ODD_PLACES = ("\\programdata\\", "\\appdata\\", "\\temp\\", "\\users\\public\\", "\\$recycle.bin\\",
              "\\perflogs\\")

# What each finding is worth. 5 or more is raised as critical, 3-4 as a warning.
POINTS = {
    "gone": 4,          # the file is not on disk any more, but the program is still running
    "disguise": 3,      # a Windows tool's name somewhere Windows does not keep it
    "odd_place": 2,     # ProgramData / AppData / Temp / Public
    "guid_folder": 2,   # a folder named like Something-c4567f6c-5bd7-...
    "unsigned": 1,      # no Authenticode signature
    "busy": 2,          # holding a core or more for a long time
    "bare_ip": 2,       # an outside connection with no DNS name behind it
    "odd_port": 1,      # mining pool ports
}
POOL_PORTS = {3333, 4444, 5555, 7777, 8888, 9999, 14433, 45700}
CRITICAL, WARNING = 5, 3


def _low(s):
    return (s or "").replace("/", "\\").lower()


def guid_folder(path):
    """A folder like VirtuContainer-c4567f6c-5bd7-450e-8242-ba62e8d3c8a6: a name no human chose."""
    import re
    return bool(re.search(r"\\[A-Za-z][A-Za-z0-9]*-[0-9a-f]{8}-[0-9a-f]{4}-", _low(path)))


def judge(proc):
    """One running program -> (score, [reasons]). `proc`: name, path, gone, signed, cpu_share (0-1 of one
    core, averaged), conns [{"ip","port","name"}]."""
    name = (proc.get("name") or "").lower()
    path = _low(proc.get("path"))
    hits = []

    if proc.get("gone"):
        hits.append(("gone", "its file has been deleted from disk while it is still running"))
    at_home = any(path.endswith(h) for h in OWN_HOME.get(name, ()))
    if name in SYSTEM_NAMES and path and not at_home \
            and not ("\\system32\\" in path or "\\syswow64\\" in path):
        hits.append(("disguise", f"it uses the name of a Windows program ({name}) but does not run from "
                                 f"Windows' own folder"))
    if path and any(p in path for p in ODD_PLACES) and not any(g in path for g in GOOD_PLACES):
        hits.append(("odd_place", "it runs from a folder where programs are not installed"))
    if guid_folder(path):
        hits.append(("guid_folder", "its folder has a random name, not a product's name"))
    if proc.get("signed") is False and path and not any(g in path for g in GOOD_PLACES):
        hits.append(("unsigned", "it carries no maker's signature"))
    try:
        if float(proc.get("cpu_share") or 0) >= 0.8:
            hits.append(("busy", "it has been holding a processor core or more"))
    except (TypeError, ValueError):
        pass
    for c in proc.get("conns") or ():
        if str(c.get("ip") or "") in KNOWN_IPS:
            continue
        if not (c.get("name") or "").strip():
            hits.append(("bare_ip", f"it talks to {c.get('ip')} with no name behind that address"))
            break
    for c in proc.get("conns") or ():
        if str(c.get("ip") or "") in KNOWN_IPS:
            continue
        if int(c.get("port") or 0) in POOL_PORTS:
            hits.append(("odd_port", f"it talks on port {c.get('port')}, used by mining pools"))
            break

    score = sum(POINTS.get(k, 0) for k, _ in hits)
    return score, [why for _, why in hits]


def severity(score):
    if score >= CRITICAL:
        return "critical"
    if score >= WARNING:
        return "warning"
    return ""


def rows_to_findings(rows):
    """Agent rows -> what to show, worst first, one line per program."""
    out = []
    for r in rows or ():
        score, why = judge(r)
        sev = severity(score)
        if not sev:
            continue
        out.append({"sev": sev, "pc": (r.get("pc") or "").upper(), "name": r.get("name") or "?",
                    "path": r.get("path") or "", "score": score, "why": why,
                    "conns": r.get("conns") or [], "seen": r.get("seen")})
    out.sort(key=lambda f: (-f["score"], f["pc"]))
    return out


def advice(f):
    """What to do about it, in the order that keeps the evidence."""
    return ("Unplug that PC's network cable - that closes the channel without losing anything. Leave the PC "
            "switched on and the program running, then run NetworkDoctor-Rescue.cmd from the pen drive: it "
            "writes a report, shows what it would remove, and only acts when you type YES. Change every "
            "password typed on that PC afterwards.")


def summary(findings):
    if not findings:
        return "No program is hiding on any PC that reports in."
    crit = sum(1 for f in findings if f["sev"] == "critical")
    warn = len(findings) - crit
    bits = []
    if crit:
        bits.append(f"{crit} program(s) that should not be running")
    if warn:
        bits.append(f"{warn} worth a look")
    return ", ".join(bits) + f" - worst: {findings[0]['name']} on {findings[0]['pc']}"
