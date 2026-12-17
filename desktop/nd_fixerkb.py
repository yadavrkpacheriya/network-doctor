"""Fixer AI knowledge base + outage checks (Rakesh, 17 Dec) - fully inbuilt, NO external AI, NO API key.

Two things that make the Fixer AI feel like it "knows things" without any AI service:

1) A built-in KNOWLEDGE BASE: a library of known problems -> plain-English cause -> exact fix. Rakesh types a
   problem (an error code, a symptom, a message) into an "Ask" box and the app answers instantly, offline, by
   matching his words against this library. This is answers without an AI - the knowledge is shipped in the app and
   grows over time (and auto-updates with the app).

2) OUTAGE / "is it down" checks the app does ITSELF when it is online: it reaches a few public status endpoints and
   its own internet line, so it can say "Gmail is up - the problem is your line" or "Microsoft 365 is having an
   outage - it's them, not you". It also keeps the app's OWN outage history (when YOUR network/app had trouble).

Nothing here calls an AI. The outage checks are plain HTTPS reachability/latency probes to well-known hosts; if the
PC is offline they simply report "can't check right now". The knowledge base is pure local text matching.
"""
import json
import os
import re
import time

import nd_core as core

# -------------------------------------------------------------------------------------------------
# KNOWLEDGE BASE: list of entries. Each: keywords (what the user might type / an error code), a title, the likely
# cause, and the fix. Matching is forgiving (any strong keyword hit ranks it). Add freely over time.
# -------------------------------------------------------------------------------------------------
KB = [
    # ---- network ----
    {"id": "dns_fail", "k": "dns not working names not resolving can't reach websites err_name_not_resolved "
     "dns_probe_finished site won't open by name but ip works",
     "title": "DNS is not resolving (names don't open, IPs do)",
     "cause": "This PC can reach the internet but can't turn names into addresses - usually a bad or dead DNS server, "
     "a stale DNS cache, or the router handing out a DNS server that's down.",
     "fix": "Flush DNS (ipconfig /flushdns), set this PC's DNS to 8.8.8.8 / 1.1.1.1 to test, and check the router's "
     "DHCP DNS setting. Network Doctor's self-healing flushes DNS automatically."},
    {"id": "gw_down", "k": "no internet gateway not reachable router not responding can't ping router "
     "default gateway unreachable",
     "title": "The router (gateway) isn't responding",
     "cause": "This PC lost its link to the router - a bad cable/Wi-Fi, a stale DHCP lease, or the router rebooting.",
     "fix": "Renew the address (ipconfig /renew), check the cable/Wi-Fi, and confirm the router is powered. "
     "Self-healing renews the lease automatically."},
    {"id": "ip_conflict", "k": "ip conflict duplicate ip two devices same ip address already in use",
     "title": "Two devices are using the same IP",
     "cause": "A device was given (or hand-set) an IP another device already uses - they knock each other off.",
     "fix": "Bind each device to its own IP on the router (IP-MAC binding), or set static IPs outside the DHCP pool. "
     "Network Doctor shows the conflict and the fix on the IP-MAC binding page."},
    {"id": "slow_net", "k": "network slow internet slow sheets slow gmail slow lag high latency buffering",
     "title": "The network or a site is slow",
     "cause": "Could be the internet line, one device hogging bandwidth, a Wi-Fi problem, or the site itself.",
     "fix": "Run the Speed test and 'A website is slow for someone' in Network Doctor - it separates your line from "
     "the site, and Live monitor shows which device is using the bandwidth."},
    {"id": "loop", "k": "network loop broadcast storm everything slow switch loop stp",
     "title": "A network loop / broadcast storm",
     "cause": "Two switch ports are cabled together (a loop), flooding the network with broadcasts.",
     "fix": "Network Doctor's Live monitor and 'Find the cause' detect the loop and the port; remove the duplicate "
     "cable or enable loop protection (STP) on the switch."},
    # ---- camera / cctv ----
    {"id": "cam_offline", "k": "camera offline cctv not showing nvr no video camera disconnected",
     "title": "A camera / NVR is offline",
     "cause": "Lost power (PoE), a bad cable, a changed IP, or the camera rebooting.",
     "fix": "Check PoE/power and the cable, and look for the camera at a new IP (cameras sometimes move). "
     "Network Doctor's Camera health and 'Cameras NOT recorded' pages find moved/offline cameras."},
    # ---- agent / PC ----
    {"id": "stale_agent", "k": "pc not showing agent not reporting pc stale no usage data pc missing from list",
     "title": "A PC isn't showing / its agent stopped reporting",
     "cause": "The agent stopped (PC asleep, a reboot, or the service was killed), or it's on an old version.",
     "fix": "The PC's agent self-updates and restarts; Network Doctor's self-healing asks stale PCs to restart. "
     "You can also run the one-line agent command on that PC."},
    {"id": "disk_full", "k": "disk full low disk space c drive full no space windows slow disk almost full",
     "title": "A PC's disk is almost full",
     "cause": "Temp files, Windows Update leftovers, and old data fill the drive; Windows slows and apps fail.",
     "fix": "The agent's weekly auto-care clears temp/update leftovers safely. For more, empty the Recycle Bin and "
     "move large files off the C: drive."},
    {"id": "driver_fail", "k": "driver problem device not working yellow mark device manager code 28 code 43",
     "title": "A device has a driver problem",
     "cause": "A missing or failed driver (Device Manager shows a warning / code 28 / code 43).",
     "fix": "The agent re-scans for drivers in its weekly care. For a specific device, the maker's driver page "
     "(Dell/HP/Lenovo by service tag) has the right driver - Network Doctor links it in Inventory."},
    {"id": "update_stuck", "k": "windows update stuck not updating update failed 0x8024 update error",
     "title": "Windows Update is stuck or failing",
     "cause": "A corrupt update cache or a stopped update service.",
     "fix": "The agent's care clears the update cache; if it persists, run the Windows Update troubleshooter and "
     "restart the 'Windows Update' service."},
    # ---- login / security ----
    {"id": "brute_force", "k": "someone guessing password failed logins many login failures brute force "
     "login failure admin attack being hacked",
     "title": "Someone is guessing a password (failed logins)",
     "cause": "Repeated failed logins - from the internet (an attacker), the network, or a user mistyping. The logon "
     "type says which: RDP = remote, network = a share, console = at the keyboard.",
     "fix": "Network Doctor's Login attempts page shows who and how, and looks up outside IPs. For the router, lock "
     "IP > Services to your LAN and rename the admin user. For a PC, restrict RDP and use a strong password."},
    # ---- app itself ----
    {"id": "no_feeds", "k": "no router log no bandwidth data feeds not arriving monitor not working router data not coming",
     "title": "Router feeds (log / bandwidth) aren't arriving",
     "cause": "The router isn't sending its log/flow to this PC, a firewall is blocking the ports, or the monitor "
     "stopped.",
     "fix": "Check Setup > router syslog/flow is pointed at this PC's IP, allow the UDP ports in Windows Firewall, "
     "and let self-healing restart the monitor. 'What is missing' lists anything not set up."},
    {"id": "app_slow", "k": "app slow network doctor slow not responding hanging freezing lag",
     "title": "Network Doctor itself is slow",
     "cause": "Too many devices/records being redrawn, or a heavy read on the UI thread.",
     "fix": "Recent versions moved heavy work off the UI thread. Keep the app updated; if it persists, 'Forget "
     "offline devices' trims the list."},
]

_WORD = re.compile(r"[a-z0-9]+")


def _tokens(s):
    return set(_WORD.findall((s or "").lower()))


def ask(query, limit=3):
    """Answer a typed problem from the built-in knowledge base (offline). Returns up to `limit` best matches, each
    {title, cause, fix, score}. Matching: how many of the query's words appear in an entry's keywords/title, with an
    exact error-code hit (e.g. 'code 43', '0x8024') weighted heavily."""
    q = _tokens(query)
    if not q:
        return []
    out = []
    for e in KB:
        hay = _tokens(e["k"] + " " + e["title"])
        hits = len(q & hay)
        if hits == 0:
            continue
        score = hits
        # error-code / hex boosts
        for tok in q:
            if (tok.startswith("0x") or re.fullmatch(r"c0+[0-9a-f]+", tok) or tok.isdigit()) and tok in hay:
                score += 5
        out.append({"id": e["id"], "title": e["title"], "cause": e["cause"], "fix": e["fix"], "score": score})
    out.sort(key=lambda x: -x["score"])
    return out[:limit]


# -------------------------------------------------------------------------------------------------
# OUTAGE / STATUS checks the app does itself (plain reachability, NO AI). Each target is a well-known host; we time a
# tiny HTTPS request. "up" = answered quickly; "slow" = answered but slow; "down" = didn't answer. If the PC has no
# internet at all, everything reads "can't check (you're offline)".
# -------------------------------------------------------------------------------------------------
STATUS_TARGETS = [
    ("Internet (Cloudflare)", "https://cloudflare.com/cdn-cgi/trace"),
    ("Google", "https://www.google.com/generate_204"),
    ("Google Workspace / Gmail", "https://workspace.google.com/"),
    ("Microsoft 365", "https://portal.office.com/"),
    ("GitHub", "https://github.com/"),
]


def check_status(targets=None, timeout=5):
    """Reach each target once and report up/slow/down + latency. Pure reachability, no AI. Offline -> all 'offline'."""
    import urllib.request
    targets = targets or STATUS_TARGETS
    online = core.online() if hasattr(core, "online") else True
    rows = []
    for name, url in targets:
        if not online:
            rows.append({"name": name, "state": "offline", "ms": None})
            continue
        t0 = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "NetworkDoctor"}, method="GET")
            urllib.request.urlopen(req, timeout=timeout).read(64)
            ms = int((time.time() - t0) * 1000)
            rows.append({"name": name, "state": "up" if ms < 1500 else "slow", "ms": ms})
        except Exception:  # noqa: BLE001
            # one retry (a single blip shouldn't read as an outage)
            try:
                urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "NetworkDoctor"}),
                                       timeout=timeout).read(64)
                ms = int((time.time() - t0) * 1000)
                rows.append({"name": name, "state": "up" if ms < 1500 else "slow", "ms": ms})
            except Exception:  # noqa: BLE001
                rows.append({"name": name, "state": "down", "ms": None})
    return rows


def verdict(rows):
    """Turn the status rows into one plain line: is it you or them?"""
    net = next((r for r in rows if r["name"].startswith("Internet")), None)
    if net and net["state"] == "offline":
        return "This PC has no internet right now - can't check outside services."
    if net and net["state"] == "down":
        return "Your internet line looks DOWN (even Cloudflare didn't answer) - it's your connection, not the services."
    downs = [r["name"] for r in rows if r["state"] == "down"]
    slows = [r["name"] for r in rows if r["state"] == "slow"]
    if not downs and not slows:
        return "Everything checks out - your line and the common services are all up."
    if downs:
        return "Looks like an outage at: " + ", ".join(downs) + " (your line is fine) - it's them, not you."
    return "A bit slow to: " + ", ".join(slows) + " - your line is up but these are sluggish."


# -------------------------------------------------------------------------------------------------
# App's OWN outage history: a small log of when YOUR network/app had trouble, so Rakesh can see a history.
# -------------------------------------------------------------------------------------------------
def _hist_path():
    return os.path.join(core.DATA_DIR, "outage_history.json")


def log_outage(kind, detail):
    """Record one outage event (self-heal or a failed status check). kind e.g. 'internet', 'service', 'app'."""
    try:
        hist = read_outages()
        hist.append({"t": time.time(), "kind": kind, "detail": detail[:200]})
        hist = hist[-500:]
        os.makedirs(core.DATA_DIR, exist_ok=True)
        with open(_hist_path() + ".tmp", "w", encoding="utf-8") as f:
            json.dump(hist, f)
        os.replace(_hist_path() + ".tmp", _hist_path())
    except Exception:  # noqa: BLE001
        pass


def read_outages(days=30):
    try:
        with open(_hist_path(), encoding="utf-8") as f:
            hist = json.load(f)
    except Exception:  # noqa: BLE001
        return []
    cut = time.time() - days * 86400
    return [h for h in hist if h.get("t", 0) >= cut]
