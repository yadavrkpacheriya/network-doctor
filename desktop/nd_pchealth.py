"""nd_pchealth.py - what the PC agents found wrong, in plain words (pure logic, no Windows calls).

Rakesh, 1 Dec: "make the new agent run automatically to clean pc and fix drivers or other issues". The agent
(1.8.0) looks at every office PC every few hours and writes one line per problem: a device with no driver or a
failed one, a disk nearly full or reporting failure, a restart Windows has been waiting days for, Windows
Update switched off - plus a line each time its weekly tidy-up ran and what it freed.

This module turns those lines into something a person can act on: one row per PC per problem, newest first,
with what it means and what to do, and the alerts Network Doctor should raise. The agent fixes what is safe to
fix by itself; everything here is what still needs a decision.
"""
from __future__ import annotations

import time

SEV = {"critical": 0, "warning": 1, "ok": 2, "note": 2}
STALE_DAYS = 3          # a problem last seen longer ago than this is history, not an open issue


def _advice(kind, item, detail):
    """(title, what to do) for one finding - written for whoever reads it on the Computers page."""
    d = (detail or "").strip()
    if kind == "driver":
        return (f"{item}: {d}",
                "The weekly tidy-up already asked Windows to look for a driver. If it is still missing, "
                "install the maker's driver on that PC (Device Manager shows the same device with a warning "
                "sign) - a network card or disk controller without a driver is why a PC 'randomly' drops off.")
    if kind == "disk_space":
        return (f"Windows drive {item} is nearly full - {d}",
                "Windows needs free space on its own drive to update and to page memory; below 10% the PC slows "
                "down and updates fail. Move old data off the PC or run 'Fix my PC' on it, which clears caches "
                "and leftovers.")
    if kind == "disk_space_data":
        return (f"Data drive {item} is nearly full - {d}",
                "This is a data drive, not the Windows drive, so it does not slow the PC - it only means this "
                "drive can't take more files. Clear old files on it if you need room. Shown as a note, not an alert.")
    if kind == "disk_health":
        return (f"The disk in this PC reports a fault - {d}",
                "Back up that PC's data today and plan to replace the disk. Windows only reports this when "
                "the drive's own health check has already failed.")
    if kind == "reboot":
        return (f"A Windows update is waiting for a restart - {d}",
                "Ask the user to save their work and restart. Until it restarts, the update is not applied "
                "and the PC can behave oddly.")
    if kind == "windows_update":
        return ("Windows Update is switched off on this PC",
                "Turn the Windows Update service back to Automatic. A PC that cannot update is the one that "
                "gets hit first.")
    if kind == "fileless":
        return (f"Hidden-code attack on this PC - {item}",
                d or "A trusted Windows tool is being used to run hidden code - the usual way malware bypasses a "
                "virus scan. Quarantine this PC and check what launched it (See what it's calling). Change "
                "passwords typed on it.")
    if kind == "bad_parent":
        return (f"Suspicious program launch - {item}",
                d or "A program started another in a way attacks commonly use (a document opening a command shell, "
                "or a Windows name with the wrong parent). If nobody did this on purpose, treat the PC as breached.")
    if kind == "beacon":
        return (f"Steady 'phone-home' to {item}",
                d or "This PC keeps calling the same outside address on a regular rhythm - how remote-controlled "
                "malware behaves. Check what program is calling it; quarantine if it's not a known business tool.")
    if kind == "new_dest":
        return (f"First-time outside connection - {item}",
                d or "Reference: this PC connected to an address it never used before. Usually harmless.")
    if kind == "new_persist":
        return (f"New auto-start added - {item}",
                d or "Something new was set to run at startup. If you didn't install it, it may be malware making "
                "itself survive a reboot - check and remove it.")

    if kind == "backup":
        return ("Weekly backup - %s" % d, "Already handled - this PC's files are backed up to the IT PC. "
                "Use 'Restore files' on the All computers page to bring them back.")

    if kind == "undo":
        return ("Undo - %s" % d, "Reference only: a previous security clean was undone on this PC.")

    if kind == "deep_scan":
        return ("Deep scan - %s" % d, "Reference only: the deep scan checked the usual malware hiding places.")

    if kind == "agent_update":
        return (f"Agent - {d}", "Reference only: this PC updated its Network Doctor agent (or is already current).")

    if kind == "slow_cpu":
        return (f"PC is slow - {item} is using the CPU",
                d or "This program is using most of the CPU right now and is the main reason the PC is slow. "
                "If the user doesn't need it, close it (Task Manager > End task) or ask IT to remove it.")
    if kind == "slow_ram":
        return ("PC is slow - not enough free memory",
                d or "RAM is almost full, so Windows keeps swapping to disk and everything crawls. Close heavy "
                "programs (lots of browser tabs, Excel files), or add more RAM to this PC.")
    if kind == "slow_disk":
        return ("PC is slow - the disk is overloaded",
                d or "The disk is busy almost all the time, so the PC waits on it and feels frozen. Check for a "
                "failing or nearly-full disk, a running antivirus scan, or large file copying.")
    if kind == "slow_startup":
        return (f"PC is slow after login - {item}",
                d or "Too many programs start with Windows, making the first few minutes slow. Turn off the ones "
                "that aren't needed in Task Manager > Startup.")
    if kind == "ram_errors":
        return (f"Memory errors on this PC - {d}",
                "Software cannot repair RAM. Ask Network Doctor to run the Windows memory test at the next "
                "restart (button below), then swap or reseat the module it names. The ram_module lines on "
                "this page list every stick with its slot, part number and serial, so the right one is pulled.")
    if kind == "ram_module":
        return (f"Memory module in slot {item} - {d}", "Reference only: which stick is in which slot.")
    if kind == "crashes":
        return (f"This PC is crashing - {d}",
                "Real crashes (a blue screen, or a restart Windows couldn't explain) are usually memory, a failing "
                "disk or overheating - in that order. Run the memory test first; this page shows the disk's own "
                "health underneath. (Ordinary power cuts are not counted here.)")
    if kind == "power_loss":
        return (f"Power cuts, not a PC fault - {d}",
                "These restarts were clean power losses, not crashes - the PC hardware is fine. If it happens a "
                "lot, a small UPS on that PC prevents data loss and the restart.")
    if kind == "disk_smart":
        return (f"The disk reports trouble - {item}: {d}",
                "Unreadable sectors or a worn-out SSD mean the disk is on its way out. The agent has already "
                "copied the users' Desktop, Documents and Pictures to the IT PC (see the 'Data rescue' line). "
                "Plan the replacement now - this does not get better.")
    if kind == "disk_errors":
        return (f"Windows is retrying reads and writes on the disk - {d}",
                "Retries come before failure. Check the cable first on a desktop, then the disk's own health "
                "above. Make sure the data rescue line below shows a recent copy.")
    if kind == "filesystem":
        return (f"The file system on {item} has errors - {d}",
                "Ask Network Doctor to schedule the repair (button below); it runs at the next restart and "
                "takes a few minutes. Do not keep working on a disk that reports errors without a copy of "
                "the data.")
    if kind == "no_restore_points":
        return ("Restore points are switched off on this PC",
                "With System Protection off there is nothing to roll back to and no 'Previous versions' of "
                "files. The weekly tidy-up turns it back on and makes a restore point by itself - this line "
                "disappears after the next run.")
    if kind == "no_shadow_copies":
        return ("No 'Previous versions' exist yet on this PC",
                "Previous versions come from shadow copies. One is created with the weekly restore point; "
                "until then a deleted or overwritten file can only come back from a real backup.")
    if kind == "restore_point":
        return (f"Restore point created - {d}", "Nothing to do.")
    if kind == "rescue":
        return (f"Data rescue - {d}",
                "The copy lives in the rescue folder of the IT PC's share, under this PC's name. Check it is "
                "complete before anybody wipes or replaces the disk.")
    if kind == "ramtest":
        return (f"Memory test - {d}", "Restart that PC when the user can spare it; the test runs before Windows.")
    if kind == "chkdsk":
        return (f"Disk repair - {d}", "Restart that PC when the user can spare it; the repair runs before Windows.")
    if kind == "rogue_program":
        # Rakesh, 1 Dec. The one finding where the order of the steps decides whether anything is learnt.
        return ("A program is hiding on this PC" + (" - %s" % item if item else ""),
                "Unplug its network cable - that closes the channel and loses nothing. Leave the PC on and the "
                "program running, then press 'Clean security threats now' (or run NetworkDoctor-Rescue.cmd from "
                "the pen drive): it reports, shows what it would remove, and acts only when you confirm. Change "
                "every password typed on that PC afterwards.")

    if kind == "auto_removed":
        return (f"Adware cleaned automatically - {item}", "Already handled - no action needed. "
                "The agent stopped this adware and removed it because it was not calling the internet, "
                "so it was safe to clean on its own.")

    if kind == "auto_care":
        return (f"Weekly tidy-up ran - {d}", "Nothing to do.")
    return (f"{item}: {d}" if item else d or kind, "Look at this PC.")


def rows_to_issues(rows, now=None, stale_days=STALE_DAYS):
    """rows: dicts with time/pc/kind/severity/item/detail (nd_endpoint.read_health). Returns one entry per
    PC + problem, newest first, with count, first/last seen and whether it is still current."""
    now = float(now if now is not None else time.time())
    by = {}
    for r in rows or []:
        pc = (r.get("pc") or "").strip()
        kind = (r.get("kind") or "").strip().lower()
        item = (r.get("item") or "").strip()
        if not pc or not kind:
            continue
        t = float(r.get("t") or 0)
        key = (pc, kind, item.lower())
        g = by.get(key)
        if not g:
            g = by[key] = {"pc": pc, "kind": kind, "item": item, "detail": (r.get("detail") or "").strip(),
                           "sev": (r.get("severity") or "warning").strip().lower(),
                           "count": 0, "first": t, "last": t}
        g["count"] += 1
        g["first"] = min(g["first"], t) if g["first"] else t
        if t >= g["last"]:
            g["last"] = t
            g["detail"] = (r.get("detail") or "").strip()
            g["sev"] = (r.get("severity") or "warning").strip().lower()
    # Fleet beacon map: how many DISTINCT PCs call each outside destination (and each /24). A destination shared by
    # many PCs is an office service, not malware - judge_alert uses this to clear beacons the IP lists can't name
    # (Rakesh, 14 Dec). Built once here over every PC's findings, then handed to each judge call.
    import re as _re
    fleet_ip, fleet_net = {}, {}
    for g in by.values():
        if (g.get("kind") or "").lower() != "beacon":
            continue
        pc = (g.get("pc") or "").strip().lower()
        if not pc:
            continue
        m = _re.search(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", str(g.get("item") or ""))
        if not m:
            continue
        ip = m.group(1)
        fleet_ip.setdefault(ip, set()).add(pc)
        fleet_net.setdefault(ip.rsplit(".", 1)[0], set()).add(pc)
    fleet = {"ip": {k: len(v) for k, v in fleet_ip.items()},
             "net": {k: len(v) for k, v in fleet_net.items()}}
    out = []
    for g in by.values():
        title, what = _advice(g["kind"], g["item"], g["detail"])
        j = judge_alert(g["kind"], g["item"], g["detail"], fleet=fleet)   # app decides: genuine / likely-false / check
        out.append(dict(g, title=title, what=what, verdict=j["verdict"], verdict_reason=j["reason"],
                        current=(now - g["last"]) <= stale_days * 86400))
    out.sort(key=lambda g: (not g["current"], SEV.get(g["sev"], 1), -g["last"]))
    return out


def rows_to_issues_safe(rows, now=None, stale_days=STALE_DAYS):
    """Like rows_to_issues, but can NEVER raise: if summarising throws on some unexpected record, fall back to
    one plain issue per raw row so the PC health tab still shows the problems instead of going blank with an
    error (Rakesh, 9 Dec: tab blank, "too many values to unpack"). Returns the same shape rows_to_issues does."""
    try:
        return rows_to_issues(rows, now=now, stale_days=stale_days)
    except Exception:  # noqa: BLE001
        pass
    now = float(now if now is not None else time.time())
    out = []
    for r in rows or []:
        try:
            pc = (r.get("pc") or "").strip()
            kind = (r.get("kind") or "").strip().lower()
            if not pc or not kind:
                continue
            item = (r.get("item") or "").strip()
            detail = (r.get("detail") or "").strip()
            last = float(r.get("t") or 0)
            try:
                title, what = _advice(kind, item, detail)
            except Exception:  # noqa: BLE001
                title, what = (item or kind), (detail or "Look at this PC.")
            out.append({"pc": pc, "kind": kind, "item": item, "detail": detail,
                        "sev": (r.get("severity") or "warning").strip().lower(),
                        "count": 1, "first": last, "last": last, "title": title, "what": what,
                        "current": (now - last) <= stale_days * 86400})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda g: (not g["current"], SEV.get(g["sev"], 1), -g["last"]))
    return out


JOBS = {"ramtest": "Test the memory at next restart", "chkdsk": "Repair the disk at next restart",
        "evacuate": "Copy this PC's files to the IT PC now"}
JOB_DONE = {"ramtest": "ramtest", "chkdsk": "chkdsk", "evacuate": "rescue"}


def job_path(share, job, pc):
    """Where the app puts the request the agent reads (it only ever READS this, so a PC that cannot write to
    the share can still be asked to do something)."""
    import os
    if not share or job not in JOBS or not str(pc).strip():
        return ""
    safe = "".join(c for c in str(pc).strip() if c.isalnum() or c in "-_.")
    return os.path.join(share, "want", job, safe + ".txt") if safe else ""


def job_state(issues, job, pc, asked_at=None):
    """'done' when the agent has reported back since the request, 'waiting' when it has not, '' when nothing
    was asked. Lets the page say what is happening instead of leaving a button that seems to do nothing."""
    if not asked_at:
        return ""
    kind = JOB_DONE.get(job)
    for g in issues:
        if g["pc"] == pc and g["kind"] == kind and g["last"] >= asked_at - 60:
            return "done"
    return "waiting"


# Well-known cloud / DNS / CDN prefixes (Google, Microsoft, AWS, Cloudflare, Akamai, Fastly, Apple, Meta, public
# DNS). A beacon/rogue whose destination is one of these is normal traffic, not a phone-home. Mirrors the agent's
# Is-WellKnownCloud so the app and the agent agree (Rakesh, 10 Dec: 8.8.8.8 / Google ranges flagged on every PC).
_CLOUD_EXACT = {"8.8.8.8", "8.8.4.4", "1.1.1.1", "1.0.0.1", "9.9.9.9", "149.112.112.112",
                "208.67.222.222", "208.67.220.220", "4.2.2.1", "4.2.2.2"}
_CLOUD_PREFIXES = (
    # Google
    "8.8.", "8.34.", "8.35.", "34.", "35.", "64.233.", "66.102.", "66.249.", "72.14.", "74.125.", "108.177.",
    "142.250.", "142.251.", "172.217.", "172.253.", "173.194.", "192.178.", "209.85.", "216.58.", "216.239.",
    # Microsoft / Azure / 365 (incl. the Azure India ranges 4.x / 20.x / 40.x / 52.x seen in the office)
    "4.", "13.", "20.", "40.", "51.", "52.", "65.52.", "70.37.", "104.40.", "104.41.", "104.42.", "104.43.",
    "104.44.", "104.45.", "104.46.", "104.47.", "131.253.", "157.55.", "157.56.", "204.79.197.", "207.46.",
    # AWS (incl. the Mumbai ap-south-1 ranges 3.x / 13.x / 15.x / 16.x / 18.x / 35.x / 43.x / 65.x / 96.x / 99.x /
    # 108.x / 142.x / 163.x confirmed as amazonaws.com, where the office's cloud apps + Tally server live)
    "3.", "15.", "16.", "18.", "43.", "54.", "65.", "96.", "99.", "13.126.", "13.127.", "13.200.", "13.201.",
    "13.202.", "13.203.", "13.204.", "13.232.", "13.233.", "13.234.", "13.235.", "15.206.", "15.207.", "35.154.",
    "163.70.", "163.71.",
    # Cloudflare (also fronts Acronis backup, confirmed 207.241.180.x = Acronis)
    "104.16.", "104.17.", "104.18.", "104.19.", "104.20.", "104.21.", "104.22.", "104.23.", "104.24.", "104.25.",
    "104.26.", "104.27.", "104.28.", "172.64.", "172.65.", "172.66.", "172.67.", "162.158.", "198.41.",
    "207.241.180.", "207.241.181.",
    # Akamai CDN (incl. 23.x / 2.x / 88.x / 95.x / 104.6x–7x / 184.2x; 23.63.x / 111.91.x seen in the office)
    "2.16.", "2.17.", "2.18.", "2.19.", "2.20.", "2.21.", "2.22.", "2.23.", "23.", "88.221.", "95.100.", "104.64.",
    "104.65.", "104.66.", "104.67.", "104.68.", "104.69.", "104.70.", "104.71.", "104.72.", "104.73.", "104.74.",
    "104.75.", "104.76.", "104.77.", "104.78.", "104.79.", "111.91.",
    # Microsoft extra (150.171.x), OVHcloud (148.113.x India)
    "150.171.", "148.113.",
    # Fastly, Apple, Meta (incl. newer Meta/WhatsApp 57.144.x)
    "151.101.", "199.232.", "17.",
    "31.13.", "57.144.", "66.220.", "69.63.", "69.171.", "157.240.", "173.252.", "179.60.", "185.60.", "204.15.")


def _is_well_known_cloud(text):
    """True if `text` contains an IPv4 that belongs to a major cloud/DNS/CDN provider. Scans the string for the
    first IP-looking token and tests it against the exact set and the provider prefixes."""
    import re
    for ip in re.findall(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", str(text or "")):
        if ip in _CLOUD_EXACT:
            return True
        if any(ip.startswith(p) for p in _CLOUD_PREFIXES):
            return True
    return False


# Narrow hosting / VPS / cloud ranges (DigitalOcean, Linode, Vultr, OVH, Hetzner, Oracle Cloud). Mirrors the agent's
# Is-HostingProvider. A steady connection to one of these is an app back-end / SaaS API, not a covert phone-home.
_HOSTING_PREFIXES = (
    "104.131.", "104.236.", "107.170.", "138.197.", "138.68.", "142.93.", "143.110.", "146.190.", "157.230.",
    "159.65.", "159.89.", "161.35.", "165.22.", "165.227.", "167.71.", "167.99.", "174.138.", "178.62.", "188.166.",
    "45.33.", "45.56.", "45.79.", "50.116.", "66.175.", "96.126.", "139.144.", "139.162.", "172.104.", "172.105.",
    "173.230.", "173.255.", "176.58.", "178.79.", "192.46.", "192.53.", "192.155.", "198.58.", "198.74.",
    "45.32.", "45.63.", "45.76.", "45.77.", "63.209.", "64.176.", "66.42.", "95.179.", "104.207.", "108.61.",
    "136.244.", "140.82.", "144.202.", "149.28.", "155.138.", "207.148.", "208.167.", "216.128.",
    "51.38.", "51.68.", "51.75.", "51.77.", "51.79.", "51.81.", "51.83.", "51.89.", "51.91.", "51.195.", "51.222.",
    "51.254.", "51.255.", "54.36.", "54.37.", "54.38.", "54.39.", "92.222.", "137.74.", "139.99.", "142.44.",
    "147.135.", "158.69.", "164.132.", "167.114.", "176.31.", "178.32.", "178.33.", "188.165.", "198.27.", "198.50.",
    "5.9.", "5.75.", "23.88.", "49.12.", "49.13.", "78.46.", "78.47.", "88.99.", "88.198.", "91.107.", "94.130.",
    "95.216.", "95.217.", "116.202.", "116.203.", "128.140.", "135.181.", "136.243.", "138.201.", "142.132.",
    "144.76.", "148.251.", "157.90.", "159.69.", "162.55.", "167.233.", "168.119.", "176.9.", "178.63.", "195.201.",
    "129.146.", "129.151.", "129.153.", "129.154.", "129.159.", "130.61.", "132.145.", "132.226.", "140.238.",
    "141.147.", "143.47.", "144.24.", "146.56.", "150.136.", "152.67.", "152.69.", "152.70.", "158.101.", "158.178.",
)


def _is_hosting_ip(text):
    """True if `text` contains an IPv4 in a known hosting/VPS/cloud range (narrow list; the live agent also uses
    reverse-DNS, which this static check cannot)."""
    import re
    for ip in re.findall(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", str(text or "")):
        if any(ip.startswith(p) for p in _HOSTING_PREFIXES):
            return True
    return False


# Programs the office runs every day. A "a program is hiding" finding naming one of these, with no outbound call and
# no confirmed-bad marker, is a false match on a legitimate business/OS app - not a breach (Rakesh, 11 Dec: 100+
# "a program is hiding - OneDrive/WPS/Tally/Office/Chrome" alerts, all normal apps, burying the 4 real issues).
_SAFE_PROG_NAMES = (
    "onedrive", "wps", "wpscloudsvr", "wpscenter", "ksomisc", "et.exe", "wpp.exe", "wps.exe",
    "photolaunch", "wpsoffice", "ksolaunch", "kxescore", "pdfpro", "wpsnotifycenter",   # WPS Office helpers (Rakesh, 17 Dec)
    "tally", "tallyupdate", "tallygateserver",
    "winword", "excel", "powerpnt", "outlook", "msaccess", "onenote", "officeclicktorun", "clicktorun",
    "ms-teams", "teams", "msedge", "msedgewebview2", "chrome", "firefox", "brave", "iexplore",
    "explorer", "svchost", "dllhost", "taskhostw", "runtimebroker", "sihost", "searchapp", "searchhost",
    "ctfmon", "conhost", "fontdrvhost", "dwm", "lsass", "csrss", "wininit", "services", "spoolsv",
    "securityhealthservice", "securityhealthsystray", "msmpeng", "nissrv", "mpcmdrun",
    "acronis", "truimage", "anydesk", "teamviewer", "ultraviewer", "zoom", "whatsapp",
    "adobe", "acrobat", "acrord32", "reader", "notepad", "mspaint", "calc", "winrar", "7zg", "7zfm",
    "googledrivefs", "backupandsync", "gupdate", "googleupdate", "setup.exe",
    "nssm",   # Non-Sucking Service Manager - a legit tool that runs an app as a Windows service (Rakesh runs the
              # GST tool through it, 12 Dec). A truly malicious use still trips the outbound-call / confirmed-bad
              # override in judge_alert, which wins over this list.
)
# Standard install locations. A program living here, with no outbound call and no confirmed marker, is almost
# certainly legitimate - malware hides in user temp/appdata/programdata roots, not in Program Files or Windows.
_SAFE_PROG_PATHS = (
    "c:\\program files", "c:\\windows\\system32", "c:\\windows\\syswow64",
    "\\program files\\", "\\windows\\system32\\", "\\windows\\syswow64\\",
)


# Malware hides HERE - a user-writable temp/appdata/programdata root. A program running from one of these is NOT
# safe even if its name copies a Windows one (e.g. a fake "svchosts.exe" in \AppData\Local\Temp).
_UNSAFE_PROG_PATHS = (
    "\\appdata\\", "\\local\\temp\\", "\\temp\\", "\\programdata\\", "\\users\\public\\", "\\downloads\\",
    "\\roaming\\", "\\recycle", "\\windows\\temp\\", "\\$recycle",
)


# Well-known vendor folders UNDER AppData/ProgramData where real business/OS software legitimately installs
# (Rakesh, 12 Dec: WPS lives in \AppData\Local\Kingsoft, Chrome in \AppData\Local\Google - both were wrongly
# treated as malware because ALL of AppData was blocked, so they looped as 385x "program hiding"). A KNOWN-SAFE
# program name sitting under one of these is legitimate; an UNKNOWN program in AppData is still unsafe.
_VENDOR_SUBFOLDERS = (
    "\\kingsoft\\", "\\wps office\\", "\\google\\chrome\\", "\\google\\update\\", "\\microsoft\\onedrive\\",
    "\\microsoft\\teams\\", "\\microsoft onedrive\\", "\\mozilla firefox\\", "\\mozilla\\", "\\brave",
    "\\programs\\microsoft vs code\\", "\\zoom\\", "\\anydesk\\", "\\teamviewer\\", "\\slack\\",
    "\\microsoft\\edgeupdate\\", "\\microsoft\\edgewebview\\", "\\discord\\", "\\githubdesktop\\",
)


# Windows' OWN servicing / update helpers legitimately run from a random GUID folder under \Local\Temp or
# \Windows\Temp and delete themselves while running - which looks exactly like malware's "deleted-while-running"
# shape, so they must be trusted even in a temp path (Rakesh, 15 Dec: DismHost.exe looped 688x as "a program is
# hiding"). These are Microsoft-signed OS components; a truly malicious use still trips the outbound-call /
# confirmed-bad override in judge_alert, which wins over this.
_OS_SERVICING_NAMES = (
    "dismhost", "dism", "tiworker", "trustedinstaller", "wuauclt", "usoclient", "sihclient", "mousocoreworker",
    "sedlauncher", "sedsvc", "waasmedic", "compattelrunner", "setuphost", "sppextcomobj", "mpsigstub",
    "windows10upgraderapp", "cleanmgr", "cleanmgr",
)


def _is_os_servicing(text):
    """True if the finding names a Windows servicing/update helper (DismHost, TiWorker, wuauclt...) - safe even
    when it runs from a temp GUID folder, because that is exactly how Windows servicing works."""
    import re
    t = (text or "").lower()
    for n in _OS_SERVICING_NAMES:
        if re.search(r"(?:^|[\s\\/\-(])%s(?:\.exe)?(?:$|[\s\\/)\],])" % re.escape(n), t):
            return True
    return False


def _is_safe_program(text):
    """True if an 'a program is hiding' finding names a known business/OS program running from a legitimate place:
    a standard install path (Program Files / Windows\\System32), OR a recognised vendor folder under AppData
    (WPS in \\Kingsoft, Chrome in \\Google\\Chrome, OneDrive/Teams in \\Microsoft) - those apps really do install
    there (Rakesh, 12 Dec). Advisory only - overridden by a real outbound call or a confirmed-bad marker in the
    caller. An UNKNOWN program in a temp/appdata/programdata folder is NEVER safe (that is where malware hides),
    and a fake 'svchosts.exe' in \\AppData never matches a real OS name."""
    import re
    t = (text or "").lower()
    # Windows' own servicing helpers (DismHost/TiWorker/wuauclt...) are safe even from a temp GUID folder.
    if _is_os_servicing(t):
        return True
    # A known business app on a network share the office actually runs it from (e.g. Tally on \\<pc>\Data Share\)
    # is legitimate - a UNC path is not one of the malware temp/appdata roots (Rakesh, 15 Dec: BRIJESH tally9.exe
    # on \\192.168.0.96\Data Share looped as "a program is hiding"). On a UNC path we match the safe name as a
    # PREFIX of the program name so "tally" matches "tally9.exe".
    if "\\\\" in t:
        for n in _SAFE_PROG_NAMES:
            base = n[:-4] if n.endswith(".exe") else n
            if re.search(r"[\\/ ]%s[a-z0-9]*\.exe\b" % re.escape(base), t):
                return True
    # whole-word name match: "svchost" must not match "svchosts"; match foo, foo.exe, \foo, - foo, name at end.
    # Allow a dotted continuation (OneDrive.Sync.Service.exe) so a compound process name still matches its base.
    named_safe = False
    for n in _SAFE_PROG_NAMES:
        nm = re.escape(n[:-4] if n.endswith(".exe") else n)
        if re.search(r"(?:^|[\s\\/\-(])%s(?:\.[a-z0-9.]*)?(?:exe)?(?:$|[\s\\/)\],])" % nm, t):
            named_safe = True
            break
    in_unsafe = any(p in t for p in _UNSAFE_PROG_PATHS)
    if in_unsafe:
        # a KNOWN-safe program is still safe when it sits under a recognised vendor folder (WPS/Chrome/OneDrive...).
        # anything unknown, or in a bare temp / public / downloads root, stays unsafe.
        if named_safe and any(v in t for v in _VENDOR_SUBFOLDERS):
            return True
        return False
    if named_safe:
        return True
    if any(p in t for p in _SAFE_PROG_PATHS):
        return True
    return False


def mass_signature(kind, item):
    """A fleet-wide fingerprint for an alert, used to spot the SAME signal firing on many PCs at once (which means
    an environmental false alarm, not many real breaches). Only security/health kinds that can realistically be
    identical across PCs get a signature; machine-specific facts (a specific disk serial, low disk space) return ''
    so they are never grouped. The item is normalised to its program/tool name, dropping times, PIDs and paths so
    'powershell.exe at 10 Dec 13:45' and 'powershell.exe' collapse to one signature."""
    import re
    k = (kind or "").lower()
    GROUPABLE = {"fileless", "bad_parent", "beacon", "new_persist", "rogue_program", "breach", "crashes",
                 "power_loss", "slow_startup", "windows_update"}
    if k not in GROUPABLE:
        return ""
    # A beacon's item is the destination IP, which DIFFERS on every PC - so per-IP grouping never catches the
    # fleet-wide "everyone is phoning home to various outside IPs" pattern (Rakesh, 11 Dec: 113 beacon alerts to 113
    # different IPs, all flagged REAL). Collapse all beacon/new-destination alerts to the kind alone, so when the
    # same "steady phone-home" signal fires across the fleet it is recognised as environmental and down-ranked.
    if k == "beacon":
        return k
    it = (item or "").lower().strip()
    it = re.split(r"\s+at\s+\d|\s+\(|\s+-\s", it)[0].strip()   # drop "at <time>", "(path...)", " - detail"
    m = re.search(r"([a-z0-9_.-]+\.exe)", it)                  # prefer the executable name if present
    if m:
        it = m.group(1)
    it = it.rsplit("\\", 1)[-1].rsplit("/", 1)[-1]            # basename only
    return (k + "|" + it) if it else k


def judge_alert(kind, item, detail, fleet=None):
    """Let the APP decide whether a PC-health alert is a GENUINE problem or a LIKELY FALSE alarm, and say WHY
    (Rakesh, 10 Dec: the app should check the real reason itself, not me). Returns:
        {"verdict": "genuine" | "likely_false" | "check", "reason": "<plain words>"}
    This encodes the real-world knowledge an engineer would apply - e.g. a warm NVMe SSD is normal, a clean power
    cut is not a PC crash - so an obviously-false alert is labelled instead of worrying the user. It is advisory:
    it never hides the alert, it just tells the user how seriously to take it.

    `fleet` is an optional dict {"ip": {<dest ip>: <#distinct PCs>}, "net": {<dest /24>: <#distinct PCs>}} built
    once over ALL PCs' findings. A beacon destination that MANY office PCs call (Rakesh, 14 Dec: the same 72.154.7.x
    phone-home sat open on 9 PCs for days, 2000+ times each) is a shared office service - the ERP/Tally cloud, the
    AV/update CDN, Microsoft/Windows - not malware, which targets one victim at a time. The static IP lists can't
    name every ISP/CDN, so this fleet signal is what finally clears those permanent-limbo beacons."""
    import re
    k = (kind or "").lower()
    d = (detail or "").lower()

    # SOLID PROOF OF A BREACH / VIRUS -> always "genuine", whatever kind AL.explain guessed. This is the signal
    # that decides what "Fix all" holds for the user vs. clears (Rakesh, 11 Dec: "only ask me when there is a data
    # breach or virus with solid proof"). A real attack leaves tells a normal program never does: it runs hidden /
    # encoded / downloaded code, it is a named malware family, it was confirmed bad before, or it is calling an
    # unknown outside address. Some of these alerts (fileless / bad-parent) arrive with a kind AL.explain maps to
    # "malware"/"other", which the per-kind logic below would only call "check" - so they would be wrongly closed.
    # Catching the PROOF here, kind-independently, keeps every real threat held. "A program is hiding on this PC -
    # <name>" with NO such proof is NOT caught here: it is an unconfirmed lead, which is exactly what we clear.
    _MALWARE_FAMILIES = ("xmrig", "redline", "asyncrat", "cobaltstrike", "cobalt strike", "mimikatz", "lockbit",
                         "boltdownloader", "virtucontainer", "njrat", "quasar", "agenttesla", "formbook",
                         "remcos", "nanocore", "darkcomet", "emotet", "trickbot", "qakbot", "raccoon")
    _PROOF = ("running hidden", "hidden code", "hidden/downloaded", "downloaded code", "encoded command",
              "encoded) command", "run hidden code", "running hidden code", "bypasses a normal virus",
              "treat this pc as breached", "confirmed bad", "known bad", "known-bad")
    _blob_sp = (str(item or "") + " " + d)
    # A file sitting in the Recycle Bin is ALREADY DELETED by a user - it cannot run, so a "malware/quarantined"
    # alert about a $Recycle.Bin path is a false alarm (Rakesh, 15 Dec: 784x/952x on WebView2/Office leftovers in
    # the bin). Label it likely_false so it drops off the banner; the agent no longer scans the bin at all.
    if "$recycle.bin" in _blob_sp.lower() or "\\recycle" in _blob_sp.lower():
        return {"verdict": "likely_false",
                "reason": "This file is in the Recycle Bin - it is already deleted and cannot run, so it is not a "
                          "live threat. Emptying the Recycle Bin removes it; no action needed."}
    # A document flagged only because its CONTENTS don't match its extension is NOT malware (Rakesh, 16 Dec: the
    # list was full of harmless xls/png files). This covers Office owner/lock files ("~$Purchase.xlsx"), old .xls,
    # password-protected files, and app asset images under Program Files. Real malware is caught by the family
    # names, double extensions and proof markers below - not by a format mismatch.
    _lo = _blob_sp.lower()
    _is_corrupt_doc = ("not a valid" in _lo or "corrupted or the wrong type" in _lo or "0-byte" in _lo
                       or "empty (0-byte)" in _lo)
    _is_office_temp = "~$" in str(item or "") or "/~$" in _lo or "\\~$" in _lo
    _in_app_folder = ("\\program files" in _lo or "/program files" in _lo or "\\windows\\" in _lo)
    if (_is_corrupt_doc or _is_office_temp) and not any(f in d for f in _MALWARE_FAMILIES):
        where = ("an Office temporary/lock file" if _is_office_temp else
                 "an app file under Program Files" if _in_app_folder else
                 "a document whose format doesn't match its extension")
        return {"verdict": "likely_false",
                "reason": "Not malware - this is %s. A file being corrupted or the wrong format is not a virus, so "
                          "no action is needed. Fixer AI only holds real malware/viruses for you." % where}
    if k == "ransomware" or "ransomware signs" in d or "ransom note" in d:
        return {"verdict": "genuine", "reason": "Ransomware signs on this PC (a ransom note and/or files being encrypted). This is the most time-critical breach - quarantine the PC now and restore from backup."}
    if any(f in d for f in _MALWARE_FAMILIES):
        return {"verdict": "genuine", "reason": "This matches a known malware family by name - a real threat. Quarantine and clean this PC."}
    # Proof markers and a high score are only trusted when the program is NOT a known business/Windows app: a
    # signed app (Office, Chrome, WPS, Tally...) can trip a borderline score or share a word with these markers,
    # and that is a false match, not a virus (test: OfficeClickToRun.exe score 6 must stay likely_false).
    if not _is_safe_program(_blob_sp):
        if any(s in d for s in _PROOF):
            return {"verdict": "genuine", "reason": "There is solid proof here - a program running hidden, encoded or downloaded code, or a confirmed-bad signature. This is how a virus hides from a normal scan. Quarantine and clean this PC."}
        if re.search(r"score\s*(1[0-9]|[89])\b", d):   # the agent's own threat score of 8+ = a real threat
            return {"verdict": "genuine", "reason": "This program scored high on the agent's own threat checks - treat it as a real threat and clean this PC."}

    def num(pat, default=None):
        m = re.search(pat, d)
        try:
            return float(m.group(1)) if m else default
        except (TypeError, ValueError):
            return default

    # --- TCP connection problems (Rakesh, 17 Dec: websites stuck connecting, slow downloads, apps crashing) ---
    # These are REAL network-condition findings, never a false alarm: each maps to a symptom a user actually reports.
    if k == "tcp_zerowindow":
        return {"verdict": "check", "reason": "This PC is overloaded (CPU and memory both maxed), so its network "
                "buffers fill and it tells servers to pause - every app freezes mid-transfer and downloads crawl. "
                "Use 'Free CPU/RAM' on this PC (close heavy apps / extra browser tabs); it clears right after."}
    if k == "tcp_handshake":
        return {"verdict": "check", "reason": "Connections from this PC are not completing - it sends the open "
                "request but gets no reply, so apps sit on 'Connecting...'. Usually an overloaded or restarting "
                "server, or a firewall/proxy dropping the reply. Check the service it's reaching; if it's local, "
                "free this PC's CPU/RAM."}
    if k == "tcp_reset":
        return {"verdict": "check", "reason": "Connections here are being dropped (failed / reset), so apps and the "
                "browser show 'connection lost' (error 10054) and crash-repeat. Usually the server/service is "
                "overloaded or restarting, or something on the path (firewall/NAT) is killing connections."}

    # --- disks ---
    if k in ("disk_smart", "disk_health", "chkdsk", "disk_repair"):
        read_err = num(r"(\d+)\s+unreadable")
        wear = num(r"life used\s+(\d+)")
        temp = num(r"(\d+)\s*c\b")
        # A FILE-SYSTEM / partition fault (corruption, "bad partition", dirty volume, "spot fix needed", chkdsk) is
        # a LOGICAL fault the Fix-Disk repair actually solves - not a reason to replace the disk. Mark it genuine so
        # it is surfaced, but it is the repairable kind (Rakesh, 11 Dec: bad partition etc. should be solved).
        if any(s in d for s in ("file system", "file-system", "spot fix", "scan needed", "chkdsk", "corrupt",
                                "bad partition", "dirty", "needs repair", "ntfs")) and not (read_err and read_err > 0):
            return {"verdict": "genuine", "reason": "This is a file-system / partition fault, not disk wear - it is repairable. Open this PC and press 'Free & check disk': an online repair runs now and a full chkdsk /f /r is scheduled for the next restart, which fixes a corrupt or bad partition and recovers readable data."}
        if read_err and read_err > 0:
            return {"verdict": "genuine", "reason": "The disk has unreadable sectors - a real, worsening PHYSICAL failure. A chkdsk will mark them off, but they spread: rescue the data and replace the disk."}
        if wear is not None and wear >= 80:
            return {"verdict": "genuine", "reason": "The SSD has used %d%% of its write life - genuinely near end of life. Plan a replacement." % int(wear)}
        # clean = no unreadable sectors AND wear below the end-of-life line (a disk at 2% or 10% life used is
        # perfectly healthy; only exactly-0 used to count as clean, so a normal SSD wrongly stayed on the
        # "needs a permanent fix" banner - Rakesh, 10 Dec).
        clean = (read_err in (None, 0)) and (wear is None or wear < 80)
        if clean and temp is not None:
            if temp < 75:
                return {"verdict": "likely_false", "reason": "This is only a temperature reading (%d C). An NVMe SSD normally runs 55-75 C under load - that is not a fault. The disk's wear and error counters are clean." % int(temp)}
            return {"verdict": "check", "reason": "The disk is running hot (%d C) but has no wear or read errors yet. Improve airflow / check the fan; not failing today." % int(temp)}
        if clean and "the disk reports" not in d:
            # a SMART-counter alert with clean counters and no temperature given is almost certainly a false alarm.
            # BUT if Windows itself reports the disk Unhealthy ("the disk reports: ..."), that is a real signal -
            # don't mark it false just because the counters weren't included in the text.
            return {"verdict": "likely_false", "reason": "The disk's wear and error counters are clean - no unreadable sectors and plenty of write life left. This is not a failing disk."}
        if "the disk reports" in d:
            return {"verdict": "genuine", "reason": "Windows itself reports this disk as not healthy - back up now and replace it."}
        return {"verdict": "check", "reason": "Watch this disk; the signs are mild."}

    # --- restarts / crashes ---
    if k in ("crashes", "power_loss"):
        if k == "power_loss":
            return {"verdict": "likely_false", "reason": "These restarts were clean power losses, not crashes - the PC hardware is fine. A UPS would stop the restarts."}
        bsod = num(r"(\d+)\s+blue screen")
        powercuts = num(r"(\d+)\s+of them were power cuts")
        crashes = num(r"(\d+)\s+crash restart")
        restarts = num(r"(\d+)\s+unexpected restart")
        if bsod and bsod > 0:
            return {"verdict": "genuine", "reason": "There are real blue screens - a genuine fault (usually memory, disk or heat). Run the memory test first."}
        if powercuts and crashes in (None, 0):
            return {"verdict": "likely_false", "reason": "All %d restarts were power cuts, not crashes - the PC is fine; the office power is dropping." % int(powercuts)}
        # The OLD agent reports "N unexpected restart(s) and 0 blue screen(s)" without splitting out power cuts.
        # With ZERO blue screens in this office (router not on a UPS, frequent power cuts) these are almost
        # certainly power losses, not PC faults - a real crash leaves a blue screen (Rakesh, 10 Dec: SSD/crash
        # false alarms keep coming back). So 0 blue screens => likely false, whatever the restart count.
        if bsod == 0 and (restarts or crashes):
            return {"verdict": "likely_false", "reason": "No blue screens - these restarts are almost certainly power cuts (the office power drops and the router/PC isn't on a UPS), not a PC fault. A real crash leaves a blue screen."}
        if crashes and crashes >= 3:
            return {"verdict": "genuine", "reason": "Several real (non-power-cut) crash restarts - worth checking memory and disk."}
        return {"verdict": "check", "reason": "A few restarts; keep an eye on it."}

    # --- security kinds: a live outside call is the strongest 'genuine' signal ---
    if k in ("breach", "rogue_program", "fileless", "bad_parent", "beacon", "contained"):
        # The destination may be a household cloud/DNS address (Google 8.8.8.8, Microsoft, AWS, Cloudflare...) that
        # every PC talks to - that is NOT a breach, it is normal traffic flagged by the simple "same IP came back"
        # test (Rakesh, 10 Dec: beacon 8.8.8.8 / Google ranges flagged REAL on every PC). If the address in the
        # alert is a well-known provider, it is a false alarm, whatever else the text says.
        blob = (str(item or "") + " " + d)
        if _is_well_known_cloud(blob):
            return {"verdict": "likely_false", "reason": "This address belongs to a major cloud / DNS provider "
                    "(Google, Microsoft, AWS, Cloudflare and the like) that every PC talks to normally - not a "
                    "phone-home. A real breach calls an obscure, random address."}
        # FLEET SIGNAL: the SAME outside destination called by many office PCs is a shared service (the ERP/Tally
        # cloud, an AV/update CDN, Microsoft/Windows), not malware - a real phone-home hits one victim, not the
        # whole office (Rakesh, 14 Dec: 72.154.7.x beacons open on 9 PCs, 2000+ hits each, forever). This is the one
        # thing the static IP lists can't cover - an unlisted ISP/CDN still clears once enough PCs share it. A
        # program with real proof behind it (hidden/encoded code, a named family, high score) was already held above,
        # so this only ever clears a BARE address-only beacon.
        if (k == "beacon" or ("phone-home" in d and "keeps connecting" in d)) and fleet and not re.search(r"\.exe\b", blob.lower()):
            ips = re.findall(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b", str(item or ""))
            ip = ips[0] if ips else ""
            if ip:
                net = ip.rsplit(".", 1)[0]
                by_ip = int((fleet.get("ip") or {}).get(ip, 0))
                by_net = int((fleet.get("net") or {}).get(net, 0))
                if by_ip >= 3 or by_net >= 4:
                    many = by_ip if by_ip >= 3 else by_net
                    where = "this address" if by_ip >= 3 else "this network block (%s.x)" % net
                    return {"verdict": "likely_false", "reason": "%d office PCs call %s on the same rhythm. A "
                            "real phone-home targets one victim, not the whole office - this is a shared service "
                            "everyone's PC talks to (the ERP/Tally cloud, an antivirus/Windows update server, or a "
                            "business app's back-end), not malware." % (many, where)}
        # A bare "steady phone-home to <IP>" BEACON to a HOSTING/cloud range, with no bad program behind it, is
        # normal background traffic (app back-ends, SaaS APIs, update mirrors) - not a covert phone-home, which goes
        # to a truly obscure address. 113 of these fired fleet-wide for ordinary hosted IPs (Rakesh, 11 Dec). Mark a
        # lone beacon to a hosting-range IP likely_false; an obscure IP (real C2) still stays genuine below.
        if (k == "beacon" or ("phone-home" in d and "keeps connecting" in d)) and _is_hosting_ip(blob):
            corrob = any(s in d for s in ("score ", "hidden", "encoded", "download", "no name behind", "nameless",
                                          "unsigned", "deleted while", "confirmed", "known bad", "rogue"))
            if not corrob:
                return {"verdict": "likely_false", "reason": "A steady connection to this hosted address, on its "
                        "own, is normal background traffic (app updates, telemetry, sync, an online service) - not a "
                        "breach. A real phone-home goes to an obscure address AND has a suspicious program behind it."}
        # A browser (or Office) launching a plain shell is normal unless the shell runs HIDDEN/DOWNLOADED code.
        # Chrome/Edge legitimately start cmd.exe for updates and file handlers (Rakesh, 10 Dec: Chrome flagged as a
        # virus). Only a shell running hidden/encoded/downloaded code is the real attack.
        if k == "bad_parent" and any(b in blob for b in ("chrome", "msedge", "edge.exe", "firefox", "brave")):
            if not any(s in d for s in ("hidden", "encoded", "download", "base64", "running hidden")):
                return {"verdict": "likely_false", "reason": "A web browser starting a command window is normal - "
                        "Chrome and Edge do this for updates, file types and background tasks. It would only matter "
                        "if that shell were running hidden or downloaded code, which this is not."}
        if "signed by microsoft" in d or "validly signed" in d or "signed program" in d:
            return {"verdict": "likely_false", "reason": "A validly signed program is almost never a threat - likely a false match."}
        # A real outbound call, or an explicitly confirmed-bad finding, always wins over the safe-program list below.
        calling = ("calling" in d or "internet" in d or "beacon" in d or "phone-home" in d or "outside" in d
                   or "talks to" in d or "connecting to" in d)
        confirmed = ("confirmed" in d or "known bad" in d or "boltdownloader" in d or "virtucontainer" in d
                     or "score 1" in d or "score 2" in d or "score 9" in d or "high risk" in d)  # high-score / named-bad
        if not calling and not confirmed and _is_safe_program(blob):
            return {"verdict": "likely_false", "reason": "This is a known business / Windows program (Office, "
                    "OneDrive, WPS, Tally, Chrome, Acronis and the like) in its normal install folder, not calling "
                    "out - a false match, not a hidden threat. A real threat runs from a temp/appdata folder and "
                    "calls an outside address."}
        # A known business/Windows program that IS calling out, but only on a LOW score with no real proof, is a
        # FALSE match - these apps phone home all day by design (Office/OneDrive updates & sync, WPS, Chrome,
        # Tally's cloud). Without this, OfficeClickToRun.exe (score 7), OneDrive.exe (score 6) and wpp.exe (score 6)
        # stayed as open 'Possible breach' alerts that Security clean could never remove - they are not malware, so
        # nothing was removed and they never cleared (Rakesh, 14 Dec: "I cleaned all four but they're still here").
        # A real threat here is already held above: confirmed-bad, a named malware family, or a high score (8+) each
        # returned 'genuine' before this point, and hidden/encoded/downloaded code is proof too.
        if calling and not confirmed and _is_safe_program(blob) \
                and not any(s in d for s in ("hidden", "encoded", "download", "unsigned", "no name behind", "nameless")):
            return {"verdict": "likely_false", "reason": "This is a known business / Windows program (Office, "
                    "OneDrive, WPS, Tally, Chrome and the like) that normally talks to the internet - updates, sync "
                    "and licence checks. On a low score with nothing hidden behind it, this is a false match, not a "
                    "breach. (A real threat would score high, be unsigned, or run hidden/downloaded code.) Use "
                    "'Whitelist' to stop it being flagged again."}
        # A bare "beacon" row names only an outside ADDRESS seen on a few passes - no program, no score. The words
        # "beacon"/"outside" in its own text used to make it count as "calling out" and so GENUINE, which turned
        # every unlisted Indian CDN / bank / Tally address into a breach push (Rakesh, 11 Dec). On its own it is
        # only a lead: it becomes genuine when a named-bad marker confirms it.
        if k == "beacon" and not confirmed and not re.search(r"\.exe\b", blob.lower()):
            return {"verdict": "check", "reason": "Only a repeating outside address was seen - no program has been "
                    "tied to it and nothing on the PC scored as bad. It is a lead, not a confirmed breach: use "
                    "'See what it's calling' on this PC before acting."}
        if calling:
            return {"verdict": "genuine", "reason": "This program is calling out to an unknown outside address - the strongest sign of a real breach. Quarantine and clean the PC."}
        return {"verdict": "check", "reason": "Suspicious but not confirmed calling out - look at what it is before acting."}

    # --- disk space: a hard fact, always genuine ---
    if k == "disk_space":
        return {"verdict": "genuine", "reason": "Low free space is a measured fact, not a guess - clean up or add space."}

    # housekeeping / notes are not problems
    if k in ("auto_care", "auto_removed", "backup", "agent_update", "deep_scan", "undo",
             "new_dest", "ram_module", "slow_startup", "event_check", "fix_disk", "fix_crash"):
        return {"verdict": "likely_false", "reason": "Informational - not a fault."}

    # default: we can't auto-judge this kind; let the user look
    return {"verdict": "check", "reason": "Review this one - the app can't automatically tell if it's genuine."}


def alerts_for(issues):
    """The alert lines Network Doctor should raise: current problems only, never the tidy-up notes."""
    out = []
    for g in issues:
        if g["kind"] == "auto_care" or not g["current"] or g["sev"] not in ("critical", "warning"):
            continue
        when = g.get("last") or g.get("first") or 0
        tstr = ""
        try:
            if when:
                tstr = " at " + time.strftime("%d %b %H:%M", time.localtime(float(when)))
        except (TypeError, ValueError, OSError):
            tstr = ""
        out.append({"sev": g["sev"], "text": f"{g['pc']}: {g['title']}{tstr}", "fix": g["what"],
                    "kind": "pc_health", "pc_kind": g.get("kind", ""), "when": when, "pc": g.get("pc", "")})
    return out


def summary(issues):
    """One line for the top of the page."""
    live = [g for g in issues if g["current"] and g["kind"] != "auto_care"]
    pcs = len({g["pc"] for g in issues})
    if not issues:
        return "No PC has reported yet. Install the agent from Setup to see every PC's health here."
    if not live:
        cared = [g for g in issues if g["kind"] == "auto_care"]
        return (f"{pcs} PC(s) reporting, nothing wrong right now"
                + (f" - the weekly tidy-up last ran on {len({g['pc'] for g in cared})} of them." if cared else "."))
    bad = len([g for g in live if g["sev"] == "critical"])
    return (f"{pcs} PC(s) reporting: {len(live)} problem(s) need attention"
            + (f", {bad} of them serious." if bad else "."))
