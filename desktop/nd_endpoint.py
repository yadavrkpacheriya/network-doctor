"""Reads the CSV logs written by the LeakWatch endpoint agent (endpoint/leakwatch-agent.ps1, running on each
office PC) so Network Doctor can show what the office network cannot see on its own: a USB pen drive / phone /
disk plugged in, and a file copied onto it (a file leaving by USB).

The agent writes, per PC per month, a file leak-<PC>-<YYYYMM>.csv with the header
    time,pc,user,event,detail,drive,size_kb
into a shared folder on the IT PC. This module only reads that folder. It never runs the agent and holds no
state of its own - everything comes from the files, so it is safe to call again any time."""
import csv
import io
import glob
import os

import shutil
import time

EVENTS = {"USB_IN": "USB drive connected", "USB_OUT": "USB drive removed",
          "USB_PRESENT": "USB drive already connected", "COPY_TO_USB": "File copied to USB",
          "AGENT_START": "LeakWatch started"}
COPY = "COPY_TO_USB"


def agent_local_dir():
    """Where the PC agent writes on THIS PC (so the Network Doctor PC reads its own agent with no share set up)."""
    base = os.environ.get("ProgramData") or r"C:\ProgramData"
    import nd_core as core
    return os.path.join(base, "NetworkDoctor", "agent") if core.IS_WIN else os.path.join(core.DATA_DIR, "agent")


def reports_dir(configured=""):
    """The ONE folder every agent report lands in and is read from. Rakesh, 1 Dec: "all reports should be
    shared in folder just created in downloads folder. No leak or anything else folder." So the default is a
    plain, visible Downloads\\NetworkDoctor - not a hidden AppData folder and not the share, which has never
    worked here. `configured` (Settings) still wins when it is set."""
    if configured:
        return configured
    import nd_core as core
    if core.IS_WIN:
        home = os.path.expanduser("~")
        if home and home != "~":
            return os.path.join(home, "Downloads", "NetworkDoctor")
    return os.path.join(core.DATA_DIR, "agent")


def _is_report(name):
    """Exactly the names an agent delivers - the same rule the receiver uses, so the two can never drift."""
    try:
        import nd_agentdrop
        return nd_agentdrop.valid_name(name)
    except Exception:  # noqa: BLE001
        return False


def adopt_into(dest, sources=()):
    """Move report files the app already holds into `dest`, so there is one folder and not four. Never
    overwrites a newer copy already there, never raises, returns how many it moved."""
    moved = 0
    try:
        os.makedirs(dest, exist_ok=True)
    except OSError:
        return 0
    for src in sources:
        try:
            if not src or os.path.normcase(os.path.abspath(src)) == os.path.normcase(os.path.abspath(dest)):
                continue
            if not os.path.isdir(src):
                continue
            for name in os.listdir(src):
                if not _is_report(name):
                    continue
                a, b = os.path.join(src, name), os.path.join(dest, name)
                try:
                    if os.path.exists(b) and os.path.getmtime(b) >= os.path.getmtime(a):
                        continue
                    shutil.move(a, b)
                    moved += 1
                except OSError:
                    continue
        except OSError:
            continue
    return moved


def default_dirs(configured=""):
    """Every folder to read agent logs from: the shared folder set in Settings (configured), this PC's own
    agent folder, and the old leakwatch folder. De-duplicated, existing or not (a reader skips a missing one)."""
    import nd_core as core
    out, seen = [], set()
    for d in (configured, reports_dir(configured), agent_local_dir(),
              os.path.join(core.DATA_DIR, "leakwatch"), os.path.join(core.DATA_DIR, "agent")):
        key = os.path.normcase(os.path.abspath(d)) if d else ""
        if d and key not in seen:
            seen.add(key)
            out.append(d)
    return out


def default_dir():
    return agent_local_dir()


def _dirs(folder):
    """A reader's `folder` may be one path or a list of paths."""
    if isinstance(folder, (list, tuple)):
        return [f for f in folder if f]
    return [folder] if folder else []


def _files(folder, pattern):
    """Every matching file in the folder(s), ONE per file name. The same PC can deliver the same file twice -
    into the shared folder and over the app's own port (nd_agentdrop) - and reading both would count every
    line twice."""
    best = {}
    for d in _dirs(folder):
        for p in glob.glob(os.path.join(d, pattern)):
            key = os.path.basename(p).lower()
            try:                    # a .json is replaced whole (newest wins); a .csv only grows (largest wins)
                size = os.path.getmtime(p) if key.endswith(".json") else os.path.getsize(p)
            except OSError:
                continue
            if key not in best or size > best[key][0]:
                best[key] = (size, p)
    return [p for _, p in best.values()]


def _recent_rows(path, cut):
    """Rows of an append-only agent CSV whose first column (time, 'YYYY-MM-DD HH:MM:SS') is >= cut, WITHOUT
    parsing the whole file. The agent appends in time order, so only the tail can be recent: step back from the
    end in growing chunks until a line older than `cut` is found, then parse from there. A month of connection
    rows is ~50 MB; parsing all of it every 5 minutes took 8-20 s of CPU and froze the window (Rakesh, 30 Nov:
    CPU 100%). Yields dict rows like csv.DictReader. Raises OSError when the file cannot be read."""
    with open(path, "rb") as fb:
        head = fb.readline()
        if not head:
            return
        names = next(csv.reader([head.decode("utf-8-sig", "replace").strip()]), [])
        start, size = fb.tell(), os.fstat(fb.fileno()).st_size
        pos, step = size, 256 * 1024
        while size - start > step:
            pos = max(start, pos - step)
            if pos == start:
                break
            fb.seek(pos)
            fb.readline()                                   # drop the partial line we landed in
            here = fb.tell()
            first = fb.readline().decode("utf-8", "replace").lstrip('"')[:19]
            if len(first) == 19 and first < cut:            # this line is already too old: start here
                start = here
                break
            step *= 2
        fb.seek(start)
        text = io.TextIOWrapper(fb, encoding="utf-8", errors="replace", newline="")
        for r in csv.DictReader(text, fieldnames=names):
            yield r


def read_events(folder, since_days=7, now=None):
    """Every event in the folder's CSV files from the last `since_days`, newest first. Rows that cannot be
    parsed are skipped, so a half-written line (the agent appending at the same moment) never breaks reading."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    out = []
    for path in _files(folder, "leak-*.csv"):
        try:
            for r in _recent_rows(path, cut):
                if True:
                    t = (r.get("time") or "").strip()
                    if len(t) != 19 or t < cut:
                        continue
                    try:
                        kb = int(r.get("size_kb") or 0)
                    except ValueError:
                        kb = 0
                    out.append({"time": t, "pc": (r.get("pc") or "").strip(), "user": (r.get("user") or "").strip(),
                                "event": (r.get("event") or "").strip(), "detail": (r.get("detail") or "").strip(),
                                "drive": (r.get("drive") or "").strip(), "kb": kb})
        except OSError:
            continue
    out.sort(key=lambda e: e["time"], reverse=True)
    return out


def summarize(events):
    """A short status per PC for the dashboard / a page: how many USB plug-ins and how much was copied out."""
    by_pc = {}
    for e in events:
        p = by_pc.setdefault(e["pc"] or "?", {"pc": e["pc"] or "?", "users": set(), "usb_in": 0,
                                              "copies": 0, "copy_kb": 0, "last": ""})
        if e["user"]:
            p["users"].add(e["user"])
        if e["event"] == "USB_IN":
            p["usb_in"] += 1
        elif e["event"] == COPY:
            p["copies"] += 1
            p["copy_kb"] += e["kb"]
        p["last"] = max(p["last"], e["time"])
    for p in by_pc.values():
        p["users"] = sorted(p["users"])
    return sorted(by_pc.values(), key=lambda p: -p["copy_kb"])


def leak_alerts(events, min_copy_mb=20, who=lambda pc, user: f"{user} on {pc}"):
    """Alerts for files copied to USB in this window, grouped by PC+user: [(sev, title, text)].
    Everything on a USB copy is reported (the network can see none of it); a large total is 'critical'."""
    groups = {}
    for e in events:
        if e["event"] != COPY:
            continue
        g = groups.setdefault((e["pc"], e["user"]), {"n": 0, "kb": 0, "files": [], "last": ""})
        g["n"] += 1
        g["kb"] += e["kb"]
        g["last"] = max(g["last"], e["time"])
        if len(g["files"]) < 6:
            g["files"].append(os.path.basename(e["detail"]) or e["detail"])
    out = []
    for (pc, user), g in sorted(groups.items(), key=lambda kv: -kv[1]["kb"]):
        mb = g["kb"] / 1024
        sev = "critical" if mb >= min_copy_mb else "warning"
        more = f" and {g['n'] - len(g['files'])} more" if g["n"] > len(g["files"]) else ""
        out.append((sev, f"{who(pc, user)} copied {g['n']} file(s) to USB ({mb:.0f} MB)",
                    "Files: " + ", ".join(g["files"]) + more + f". Last at {g['last']}. "
                    "Seen by the LeakWatch agent on the PC; the network cannot see USB copies."))
    return out


import json as _json

# native apps that OWN their traffic: when such a process is talking to an address, that address is really that
# app, better than any DNS guess. Browsers are left out on purpose - for a browser the website name (from DNS)
# says more than "chrome.exe", so browser traffic keeps its DNS-based name.
PROC_APP = {
    "whatsapp": "WhatsApp", "telegram": "Telegram", "signal": "Signal", "discord": "Discord", "slack": "Slack",
    "outlook": "Outlook / Exchange", "hxoutlook": "Outlook / Exchange", "thunderbird": "Email (other)",
    "onedrive": "OneDrive / SharePoint", "dropbox": "Dropbox", "googledrivefs": "Google Drive / Docs",
    "anydesk": "AnyDesk", "teamviewer": "TeamViewer", "tv_w32": "TeamViewer", "tv_x64": "TeamViewer",
    "ms-teams": "Microsoft Teams", "teams": "Microsoft Teams", "zoom": "Zoom",
    "acronis": "Acronis Cloud Backup", "trueimage": "Acronis Cloud Backup", "acronisagent": "Acronis Cloud Backup", "arsm": "Acronis Cloud Backup",
    "steam": "Steam", "steamwebhelper": "Steam", "epicgameslauncher": "Epic Games / Fortnite",
    "spotify": "Spotify", "tally": "Tally", "winword": "Microsoft 365 (Office)", "excel": "Microsoft 365 (Office)",
    "code": "Dev tools (GitHub...)", "git": "Dev tools (GitHub...)", "github": "Dev tools (GitHub...)",
    "qbittorrent": "BitTorrent", "utorrent": "BitTorrent", "bittorrent": "BitTorrent", "transmission": "BitTorrent",
}


def proc_app(process):
    """Friendly app for a Windows process name, or None for a browser / unknown (keep the DNS name then)."""
    p = (process or "").strip().lower()
    if p.endswith(".exe"):
        p = p[:-4]
    if p in ("chrome", "msedge", "firefox", "iexplore", "opera", "brave", "safari", "vivaldi"):
        return None
    if p in PROC_APP:
        return PROC_APP[p]
    for key, app in PROC_APP.items():
        if key in p:
            return app
    return None


def read_reports(folder):
    """The pc-<NAME>.json files the agent wrote (one per PC): the report dicts Network Doctor's _apply_report
    takes, each with the PC's first LAN IPv4 added as 'ip'. Newest file first."""
    out = []
    for path in sorted(_files(folder, "pc-*.json"),
                       key=lambda p: os.path.getmtime(p), reverse=True):
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as fh:
                data = _json.load(fh)
        except (OSError, ValueError):
            continue
        if not isinstance(data, dict):
            continue
        ip = ""
        for a in data.get("adapters") or []:
            for one in str((a or {}).get("ip") or "").split(","):
                one = one.strip()
                if one.startswith(("192.168.", "10.", "172.")):
                    ip = ip or one
        data["ip"] = ip
        out.append(data)
    seen, uniq = set(), []
    for d in out:                  # newest first already; keep one report per PC
        h = (d.get("hostname") or d.get("ip") or "").lower()
        if h and h in seen:
            continue
        seen.add(h)
        uniq.append(d)
    return uniq


def live_pcs(folder, now=None):
    """One row per agent PC for the Live PCs menu: everything the agents reported, merged. Pulls the pc-*.json
    (version, OS, CPU/RAM, uptime), the freshest health severity, whether it is currently contained, and how
    long since its last file changed. Read-only; never raises. Rakesh, 2 Dec: one menu for every system's
    live data. Returns [{pc, ip, agent, os, cpu, ram, disk, uptime, last, age_s, worst, contained, findings}]."""
    import time as _t
    now = now or _t.time()
    rows = {}
    for d in read_reports(folder):
        pc = (d.get("hostname") or d.get("ip") or "").upper()
        if not pc:
            continue
        rows[pc] = {"pc": d.get("hostname") or pc, "ip": d.get("ip", ""),
                    "agent": str(d.get("agent") or d.get("version") or ""),
                    "os": str(d.get("os") or d.get("windows") or "")[:40],
                    "cpu": d.get("cpu_pct", d.get("cpu", "")), "ram": d.get("ram_free_pct", d.get("ram", "")),
                    "disk": d.get("disk_free_pct", d.get("disk", "")), "uptime": d.get("uptime", ""),
                    "last": "", "age_s": None, "worst": "ok", "contained": "", "findings": []}
    # freshness from the pc-*.json file mtime
    for path in _files(folder, "pc-*.json"):
        pc = os.path.basename(path)[3:-5].upper()
        if pc in rows:
            try:
                age = now - os.path.getmtime(path)
                rows[pc]["age_s"] = int(age)
                rows[pc]["last"] = _t.strftime("%H:%M", _t.localtime(os.path.getmtime(path)))
            except OSError:
                pass
    # worst current health severity + collect the recent findings per PC
    order = {"ok": 0, "note": 1, "warning": 2, "critical": 3}
    for h in read_health(folder, since_days=2, now=now):
        pc = (h.get("pc") or "").upper()
        if pc not in rows:
            continue
        sev = (h.get("severity") or "").lower()
        if order.get(sev, 0) > order.get(rows[pc]["worst"], 0):
            rows[pc]["worst"] = sev
        if sev in ("warning", "critical") and len(rows[pc]["findings"]) < 6:
            rows[pc]["findings"].append({"when": h.get("when"), "sev": sev,
                                         "item": h.get("item", ""), "detail": h.get("detail", "")})
    for c in contained_pcs(folder, now=now):
        pc = (c.get("pc") or "").upper()
        if pc in rows:
            rows[pc]["contained"] = c.get("state", "full")
    return sorted(rows.values(), key=lambda r: (-order.get(r["worst"], 0), r["pc"]))


def recent_agent_ips(folder, hours=48, now=None):
    """IPs of PCs whose agent reported within the last `hours` (their pc-*.json file is fresh). Used by auto-deploy
    to skip PCs that already run the agent (it self-updates), so it only installs on machines that still need it."""
    import time as _t
    cutoff = (now or _t.time()) - hours * 3600
    ips = set()
    for path in _files(folder, "pc-*.json"):
        try:
            if os.path.getmtime(path) < cutoff:
                continue
            with open(path, encoding="utf-8-sig", errors="replace") as fh:
                data = _json.load(fh)
        except (OSError, ValueError):
            continue
        for a in (data.get("adapters") if isinstance(data, dict) else None) or []:
            for one in str((a or {}).get("ip") or "").split(","):
                one = one.strip()
                if one.startswith(("192.168.", "10.", "172.")):
                    ips.add(one)
    return ips


def read_conns(folder, since_days=1, now=None):
    """The conn-*.csv rows (process <-> remote address) from the last `since_days`. Newest first."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    out = []
    for path in _files(folder, "conn-*.csv"):
        try:
            for r in _recent_rows(path, cut):
                if True:
                    t = (r.get("time") or "").strip()
                    if len(t) != 19 or t < cut:
                        continue
                    out.append({"time": t, "pc": (r.get("pc") or "").strip(),
                                "local_ip": (r.get("local_ip") or "").strip(),
                                "remote_ip": (r.get("remote_ip") or "").strip(),
                                "process": (r.get("process") or "").strip()})
        except OSError:
            continue
    out.sort(key=lambda e: e["time"], reverse=True)
    return out


def proc_name_map(conns):
    """{(local LAN ip, remote ip): app} for native apps only, newest row winning. Network Doctor feeds this to
    the usage history so a connection's own app (WhatsApp, Acronis, AnyDesk...) names its traffic exactly,
    instead of the router's address-owner guess. Browser traffic is left for DNS naming."""
    out = {}
    for c in sorted(conns, key=lambda e: e["time"]):   # oldest first so the newest overwrites
        app = proc_app(c["process"])
        if app and c["local_ip"] and c["remote_ip"]:
            out[(c["local_ip"], c["remote_ip"])] = app
    return out


def read_health(folder, since_days=14, now=None):
    """What the agents found wrong on each PC (health-*.csv, agent 1.8.0+): drivers, disk space and health, a
    pending restart, Windows Update switched off, and each weekly tidy-up. Rows as nd_pchealth expects."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    out = []
    for path in _files(folder, "health-*.csv"):
        try:
            for r in _recent_rows(path, cut):
                t = (r.get("time") or "").strip()
                if len(t) != 19 or t < cut or not (r.get("pc") or "").strip():
                    continue
                try:
                    secs = time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    continue
                out.append({"t": secs, "when": t, "pc": r.get("pc", "").strip(),
                            "kind": (r.get("kind") or "").strip(), "severity": (r.get("severity") or "").strip(),
                            "item": (r.get("item") or "").strip(), "detail": (r.get("detail") or "").strip()})
        except OSError:
            continue
    out.sort(key=lambda x: -x["t"])
    return out


def contained_pcs(folder, since_days=3, now=None):
    """PCs the agent has auto-contained (health kind 'contained'), newest row per PC. The agent writes this
    row with severity 'critical' when it quarantines, 'warning' for limited mode, and 'ok' when restored, so
    the newest row's severity IS the current state. Returns [{pc, state, when, detail}] for any PC whose
    latest containment row is still critical or warning - i.e. still contained - so the app/phone can show
    the Undo / Limited buttons (Rakesh, 2 Dec)."""
    latest = {}
    for r in read_health(folder, since_days=since_days, now=now):
        if r.get("kind") != "contained":
            continue
        pc = r.get("pc")
        if pc and pc not in latest:          # read_health is newest-first, so first seen = latest
            latest[pc] = r
    out = []
    for pc, r in latest.items():
        sev = (r.get("severity") or "").lower()
        if sev in ("critical", "warning"):
            out.append({"pc": pc, "state": "full" if sev == "critical" else "limited",
                        "when": r.get("when"), "detail": r.get("detail", "")})
    out.sort(key=lambda x: x["pc"])
    return out


def read_passkey(folder, since_days=2, now=None):
    """What the agents recorded about "sign in with a passkey" boxes on the office PCs (key-*.csv, agent
    1.6.0+). Returns {PC name: [rows as nd_passkey.parse_log makes them]}, newest first, so the app can judge
    every PC with the same rules it uses for its own (Rakesh, 30 Nov: find this everywhere, automatically)."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    import nd_passkey as _PK
    out = {}
    for path in _files(folder, "key-*.csv"):
        try:
            for r in _recent_rows(path, cut):
                t = (r.get("time") or "").strip()
                pc = (r.get("pc") or "").strip()
                if len(t) != 19 or t < cut or not pc:
                    continue
                code = (r.get("code") or "").strip().lower()
                kind, detail = _PK.ERRORS.get(code, ("unknown", f"ended with {code or 'no result'}"))
                try:
                    secs = time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    continue
                out.setdefault(pc, []).append({"t": secs, "when": t, "site": (r.get("site") or "").strip().lower()
                                               or "(not stated)", "program": (r.get("program") or "").strip(),
                                               "app": (r.get("app") or "").strip(), "result": kind,
                                               "detail": detail})
        except OSError:
            continue
    for rows in out.values():
        rows.sort(key=lambda x: -x["t"])
    return out


def read_auth(folder, since_days=1, now=None):
    """Failed Windows logons (Event ID 4625) the agent reported, from the last `since_days`. Newest first.
    Each row: a PC, the account someone tried, where it came from (IP / computer), the logon kind, and how
    many tries in that agent window."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    out = []
    for path in _files(folder, "auth-*.csv"):
        try:
            for r in _recent_rows(path, cut):
                if True:
                    t = (r.get("time") or "").strip()
                    if len(t) != 19 or t < cut:
                        continue
                    try:
                        fails = int(r.get("fails") or 0)
                    except ValueError:
                        fails = 0
                    out.append({"time": t, "pc": (r.get("pc") or "").strip(),
                                "account": (r.get("account") or "").strip(),
                                "source": (r.get("source") or "").strip(),
                                "logon": (r.get("logon") or "").strip(), "fails": fails})
        except OSError:
            continue
    out.sort(key=lambda e: e["time"], reverse=True)
    return out


def _is_external(src):
    s = (src or "").strip()
    if not s or s[0].isalpha():          # a computer name, not an IP
        return False
    return not (s.startswith(("192.168.", "10.", "127.", "169.254.")) or s.startswith("172.")
                or s in ("this PC / console", "::1"))


def auth_alerts(events, warn=10, crit=30):
    """Brute-force alerts from failed-logon rows, grouped by PC + account + source over the window:
    [(sev, title, text)]. A login coming from the internet (a real IP, not a LAN address) or RDP is treated
    as worse. Returns most-tries first."""
    groups = {}
    for e in events:
        g = groups.setdefault((e["pc"], e["account"], e["source"]),
                              {"fails": 0, "logon": e["logon"], "last": ""})
        g["fails"] += e["fails"]
        g["last"] = max(g["last"], e["time"])
    out = []
    for (pc, acct, src), g in sorted(groups.items(), key=lambda kv: -kv[1]["fails"]):
        ext = _is_external(src)
        rdp = g["logon"] == "RDP"
        if g["fails"] < warn and not (ext and g["fails"] >= 5):
            continue
        sev = "critical" if (g["fails"] >= crit or ext or rdp) else "warning"
        where = f"from {src}" + (" (from the internet!)" if ext else "") + (" over Remote Desktop" if rdp else "")
        out.append((sev, f"{g['fails']} failed logins on {pc}: account '{acct}' {where}",
                    f"Last at {g['last']}. Someone is trying to guess the '{acct}' password. "
                    + ("This is coming from OUTSIDE your network - close Remote Desktop to the internet and change "
                       "the password now. " if ext or rdp else "It is from inside the network - find that device. ")
                    + "Seen by the agent reading Windows Event ID 4625."))
    return out


def auth_history(events, devices=None, now=None):
    """Failed-logon rows for the Login-attempts page, grouped by PC + account + source, newest first, with each
    source marked internal / external / local and (for internal) the device it belongs to. 'devices' is the
    scan's device list, used to name an internal IP and to tell a LAN address from an internet one."""
    by_ip = {}
    for d in devices or []:
        for ip in d.get("ips") or [d.get("ip")]:
            if ip:
                by_ip[ip] = d.get("name") or d.get("category") or ip
    groups = {}
    for e in events:
        key = (e["pc"], e["account"], e["source"], e["logon"])
        g = groups.setdefault(key, {"pc": e["pc"], "account": e["account"], "source": e["source"],
                                    "logon": e["logon"], "fails": 0, "last": "", "first": e["time"]})
        g["fails"] += e["fails"]
        g["last"] = max(g["last"], e["time"])
        g["first"] = min(g["first"], e["time"])
    out = []
    for g in groups.values():
        src = g["source"]
        if src in ("this PC / console", "", "::1", "127.0.0.1"):
            g["scope"], g["who"] = "local", "at the keyboard / this PC"
        elif _is_external(src):
            g["scope"], g["who"] = "external", "OUTSIDE your network (internet)"
        else:
            g["scope"], g["who"] = "internal", by_ip.get(src, "a device on your network")
        out.append(g)
    return sorted(out, key=lambda g: (g["scope"] == "external", g["last"]), reverse=True)
