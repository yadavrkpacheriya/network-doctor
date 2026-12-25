"""Reads the CSV logs written by the LeakWatch endpoint agent (endpoint/leakwatch-agent.ps1, running on each
office PC) so Network Doctor can show what the office network cannot see on its own: a USB pen drive / phone /
disk plugged in, and a file copied onto it (a file leaving by USB).

The agent writes, per PC per month, a file leak-<PC>-<YYYYMM>.csv with the header
    time,pc,user,event,detail,drive,size_kb
into a shared folder on the IT PC. This module only reads that folder. It never runs the agent and holds no
state of its own - everything comes from the files, so it is safe to call again any time."""
import csv
import fnmatch
import io
import glob
import os
import re

import shutil
import threading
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


# The monitoring records that must be readable by the IT-PC owner ONLY (Rakesh, 11 Dec): screenshots, the day
# timeline, the clear-proof browsing log, and the screen-name log. They are swept into reports_dir/private, whose
# ACL grants only the owner + SYSTEM/Administrators.
_PRIVATE_PREFIXES = ("shot-", "screennames-", "activity-", "histlog-", "events-")
PRIVATE_SUBDIR = "private"


def private_dir(configured=""):
    """The owner-only subfolder of the reports dir where screenshots and monitoring logs are kept."""
    return os.path.join(reports_dir(configured), PRIVATE_SUBDIR)


def is_private_record(name):
    n = (name or "").lower()
    return any(n.startswith(p) for p in _PRIVATE_PREFIXES)


def shot_status(folder, now=None):
    """Per-PC screenshot delivery status, so 'I can't see screenshots' becomes a concrete cause (Rakesh, 14 Dec).
    For each PC that has EITHER a screenshot file or a screennames log on the IT PC, returns
        {pc, shots: <#shot files>, rows: <#screennames rows>, newest: <epoch of newest shot>, newest_when: '<HH:MM>'}
    newest-first. A PC with rows but 0 shots means the log arrived but the pictures didn't; a PC absent entirely
    means its agent delivered nothing. Read-only; never raises."""
    import re as _re
    now = float(now if now is not None else time.time())
    by = {}
    for d in _dirs(folder):
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            low = name.lower()
            m = _re.match(r"shot-(.+?)-(\d{8})-(\d{6})(?:-full)?\.jpg(?:\.enc)?$", low)
            if m:
                pc = m.group(1).upper()
                g = by.setdefault(pc, {"pc": pc, "shots": 0, "rows": 0, "newest": 0})
                g["shots"] += 1
                try:
                    ep = time.mktime(time.strptime(m.group(2) + m.group(3), "%Y%m%d%H%M%S"))
                    if ep > g["newest"]:
                        g["newest"] = ep
                except ValueError:
                    pass
                continue
            # strip the trailing -YYYYMM month so 'screennames-TESTPC-202612.csv' -> PC 'TESTPC' (not 'TESTPC-202612').
            # A PC name itself can contain '-' (RAHUL-ACCOUNTS), so only the final 6-digit month group is removed.
            m = _re.match(r"screennames-(.+?)(?:-\d{6})?\.csv$", low)
            if m:
                pc = m.group(1).upper()
                g = by.setdefault(pc, {"pc": pc, "shots": 0, "rows": 0, "newest": 0})
                try:
                    with open(os.path.join(d, name), encoding="utf-8-sig", errors="replace") as fh:
                        g["rows"] += sum(1 for ln in fh if ln.strip() and not ln.lower().startswith("epoch,"))
                except OSError:
                    pass
    out = list(by.values())
    for g in out:
        g["newest_when"] = time.strftime("%d-%b %H:%M", time.localtime(g["newest"])) if g["newest"] else ""
    out.sort(key=lambda g: -g["newest"])
    return out


def read_user_events(folder, pc=None, days=7, now=None, limit=5000):
    """The agent's event-driven activity log: every new app/window, new process and download the user did, captured
    the moment it happened (events-<PC>-<yyyymmdd>.csv, columns epoch,kind,what,detail). Newest first. Optional pc
    filter (case-insensitive). Read-only, tolerant of a half-written trailing line, never raises. Rakesh, 16 Dec:
    "whenever a new app or site is opened or download something, everything should be on screenshot and in log"."""
    import csv as _csv
    now = float(now if now is not None else time.time())
    cut = now - days * 86400
    want = (pc or "").strip().upper() or None
    out = []
    for path in _files(folder, "events-*.csv"):
        base = os.path.basename(path)
        # events-<PC>-<yyyymmdd>.csv  -> the PC name is everything between "events-" and the final -<date>.csv
        m = re.match(r"events-(.+)-(\d{8})\.csv$", base, re.I)
        if not m:
            continue
        rpc = m.group(1).upper()
        if want and rpc != want:
            continue
        try:
            with open(path, "r", encoding="utf-8", errors="replace", newline="") as fh:
                rd = _csv.DictReader(fh)
                for r in rd:
                    try:
                        ep = int(r.get("epoch") or 0)
                    except (TypeError, ValueError):
                        continue
                    if ep < cut:
                        continue
                    out.append({"pc": rpc, "epoch": ep, "kind": (r.get("kind") or "").strip(),
                                "what": (r.get("what") or "").strip(), "detail": (r.get("detail") or "").strip()})
        except OSError:
            continue
    out.sort(key=lambda x: x["epoch"], reverse=True)
    return out[:limit]


def data_feeds_status(folder, now=None):
    """A one-line health check per DATA FEED (screenshots, website history, usage, PC health, connections, logins,
    self-heal, activity timeline, file events) so a blank page is explained: it says how many PCs delivered that feed
    and how fresh it is, across every reports folder. Read-only; never raises (Rakesh, 17 Dec: find all the blanks at
    once instead of one by one). Returns [{feed, pcs, files, newest_age_min, note}]."""
    now = float(now if now is not None else time.time())
    # feed label -> file glob (the same files the real readers use)
    feeds = [
        ("Screenshots", "shot-*.jpg"),
        ("Website history", "histlog-*.csv"),
        ("Apps & usage", "usage-*.json"),
        ("PC health", "health-*.csv"),
        ("Network connections", "conn-*.csv"),
        ("Logins / auth", "auth-*.csv"),
        ("Self-heal", "heal-*.csv"),
        ("Activity timeline", "activity-*.csv"),
        ("File events", "events-*.csv"),
        ("Data-copy (leak)", "leak-*.csv"),
    ]
    out = []
    for label, glob in feeds:
        files = []
        for d in _dirs(folder):
            files += _files(d, glob)
        pcs = set()
        newest = 0.0
        for p in files:
            base = os.path.basename(p)
            # PC name = between the prefix and the first -date / .ext; good enough for a count
            stem = base.split("-", 1)[1] if "-" in base else base
            stem = re.split(r"-\d{6,8}|\.", stem)[0]
            if stem:
                pcs.add(stem.upper())
            try:
                mt = os.path.getmtime(p)
                if mt > newest:
                    newest = mt
            except OSError:
                pass
        age_min = int((now - newest) / 60) if newest else None
        if not files:
            note = "No PC has sent this yet"
        elif age_min is not None and age_min > 120:
            note = "Last received %dh ago - check if agents are reporting" % (age_min // 60)
        else:
            note = "OK"
        out.append({"feed": label, "pcs": len(pcs), "files": len(files),
                    "newest_age_min": age_min, "note": note})
    return out


def fleet_diagnostics(folder, now=None, latest_agent=None, stale_s=3600):
    """One diagnosis per agent PC, so every PC's issues are seen at once (Rakesh, 14 Dec: a diagnostics menu for
    all agents to find all issues at once). Merges live_pcs (agent version, freshness, health, open findings), the
    last scan result, and screenshot delivery. Returns [{pc, ip, agent, reporting, stale, agent_old, worst,
    findings_n, last_scan, shots, shot_rows, problems:[...]}], worst PCs first. `problems` is a short list of the
    concrete things wrong on this PC, ready to show. Read-only; never raises."""
    now = float(now if now is not None else time.time())
    try:
        pcs = live_pcs(folder, now=now)
    except Exception:  # noqa: BLE001
        return []
    try:
        shots = {g["pc"]: g for g in shot_status(folder, now=now)}
    except Exception:  # noqa: BLE001
        shots = {}
    def _ver_tuple(v):
        try:
            return tuple(int(x) for x in str(v).split("."))
        except Exception:  # noqa: BLE001
            return (0,)
    newest_ver = _ver_tuple(latest_agent) if latest_agent else None
    out = []
    for r in pcs:
        pc = (r.get("pc") or "").upper()
        age = r.get("age_s")
        reporting = age is not None and age <= stale_s
        agent_old = bool(newest_ver and _ver_tuple(r.get("agent")) < newest_ver)
        worst = r.get("worst", "ok")
        findings = [f for f in (r.get("findings") or []) if f]
        sc = {}
        try:
            sc = last_scan(folder, pc, now=now) or {}
        except Exception:  # noqa: BLE001
            sc = {}
        sh = shots.get(pc, {})
        problems = []
        if not reporting:
            mins = int((age or 0) / 60) if age is not None else None
            problems.append("Not reporting" + (" (last seen %d min ago)" % mins if mins is not None else " (never seen)"))
        if agent_old:
            problems.append("Agent is old (%s) - needs update to %s" % (r.get("agent") or "?", latest_agent))
        if worst == "critical":
            problems.append("Critical finding open")
        elif worst == "warning":
            problems.append("Warning open")
        if reporting and sh.get("shots", 0) == 0:
            problems.append("No screenshots arriving" + (" (log is, pictures aren't)" if sh.get("rows") else ""))
        out.append({"pc": r.get("pc") or pc, "ip": r.get("ip", ""), "agent": r.get("agent", ""),
                    "reporting": reporting, "stale": not reporting, "agent_old": agent_old,
                    "worst": worst, "findings_n": len(findings),
                    "last_scan": (sc.get("kind", "") + ": " + sc.get("status", "")) if sc else "",
                    "shots": sh.get("shots", 0), "shot_rows": sh.get("rows", 0),
                    "shot_when": sh.get("newest_when", ""), "last": r.get("last", ""),
                    "problems": problems})
    rank = {"critical": 0, "warning": 1, "note": 2, "ok": 3}
    out.sort(key=lambda g: (not g["problems"], g["reporting"], rank.get(g["worst"], 3)))
    return out


_LOCKED = set()


def lock_dir(d):
    """Lock one folder so only THIS Windows user (plus SYSTEM/Administrators) can read it. Runs icacls ONCE per
    folder per app run and without a console window (8.20: before, four icacls ran every 5 minutes and could
    flash a black window - part of "app is itself making pc slow", Rakesh 11 Dec). No-op off Windows."""
    if d in _LOCKED:
        return
    _LOCKED.add(d)
    try:
        import nd_core as core
        if not core.IS_WIN:
            return
    except Exception:  # noqa: BLE001
        return
    try:
        import getpass
        import subprocess
        user = os.environ.get("USERNAME") or getpass.getuser()
        quiet = {"capture_output": True, "timeout": 15, "creationflags": 0x08000000}   # CREATE_NO_WINDOW
        # /inheritance:r removes inherited (Users/Everyone) access; then grant only the owner + SYSTEM + Admins.
        subprocess.run(["icacls", d, "/inheritance:r"], **quiet)
        for who in (user, "SYSTEM", "Administrators"):
            subprocess.run(["icacls", d, "/grant:r", "%s:(OI)(CI)F" % who], **quiet)
    except Exception:  # noqa: BLE001 - if icacls is unavailable the folder still exists; records are no worse off
        pass


def secure_private_dir(configured=""):
    """Create reports_dir/private and lock it so only THIS Windows user (plus SYSTEM/Administrators) can read it -
    an ordinary employee, even one who can reach the share, cannot open or delete what is inside (Rakesh, 11 Dec).
    Safe to call repeatedly; a no-op off Windows. Returns the folder path."""
    d = private_dir(configured)
    try:
        os.makedirs(d, exist_ok=True)
    except OSError:
        return d
    lock_dir(d)
    return d


def sweep_private(configured=""):
    """Move any screenshot / monitoring record sitting in the (share-visible) reports dir into the locked private
    subfolder. Run on the IT PC with full local rights, so the folder ACL never blocks the move. Returns count."""
    src = reports_dir(configured)
    dst = secure_private_dir(configured)
    moved = 0
    try:
        names = os.listdir(src)
    except OSError:
        return 0
    for name in names:
        if not is_private_record(name):
            continue
        a = os.path.join(src, name)
        if not os.path.isfile(a):
            continue
        b = os.path.join(dst, name)
        try:
            if os.path.exists(b):
                # append-only logs: merge the new tail, then drop the share-visible copy
                if name.lower().endswith(".csv"):
                    try:
                        with open(a, encoding="utf-8-sig", errors="replace") as fa:
                            lines = fa.read().splitlines()
                        with open(b, encoding="utf-8-sig", errors="replace") as fb:
                            have = set(fb.read().splitlines())
                        add = [ln for ln in lines if ln and ln not in have and not ln.lower().startswith(("epoch,", "time,"))]
                        if add:
                            with open(b, "a", encoding="utf-8") as fb:
                                fb.write("\n".join(add) + "\n")
                    except OSError:
                        pass
                    try:
                        os.remove(a)
                    except OSError:
                        pass
                else:
                    try:
                        os.replace(a, b)
                    except OSError:
                        pass
            else:
                shutil.move(a, b)
            moved += 1
        except OSError:
            continue
    return moved


_SHOT_KEEP_FILE = "shot-keep.txt"


def _keep_path(configured=""):
    return os.path.join(private_dir(configured), _SHOT_KEEP_FILE)


def load_shot_keep(configured=""):
    """The set of screenshot basenames the owner marked 'Keep' - these are never auto-deleted. Full-resolution
    on-demand shots (shot-...-full.jpg) are kept by default too, so a deliberate capture is never swept."""
    keep = set()
    try:
        with open(_keep_path(configured), encoding="utf-8", errors="replace") as f:
            for ln in f:
                ln = ln.strip()
                if ln:
                    keep.add(ln)
    except OSError:
        pass
    return keep


def set_shot_keep(name, keep, configured=""):
    """Mark one screenshot kept (keep=True) or let it expire again (keep=False). `name` is the bare shot-....jpg
    (without any .enc). Returns True on success."""
    base = os.path.basename(name or "")
    if base.endswith(".enc"):
        base = base[:-4]
    if not base.startswith("shot-"):
        return False
    have = load_shot_keep(configured)
    if keep:
        have.add(base)
    else:
        have.discard(base)
    try:
        d = private_dir(configured)
        os.makedirs(d, exist_ok=True)
        tmp = _keep_path(configured) + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write("\n".join(sorted(have)) + ("\n" if have else ""))
        os.replace(tmp, _keep_path(configured))
        return True
    except OSError:
        return False


def prune_shots(configured="", days=7):
    """Auto-delete screenshots older than `days` (default 7) UNLESS the owner marked them Keep (Rakesh, 12 Dec:
    'if i did not save specifically then it should auto delete in 7 days'). On-demand full-resolution shots
    (shot-...-full.jpg) are treated as kept. Routine per-minute shots are small and expire on their own. Runs on
    the IT PC over its own files; returns the number deleted."""
    import time
    d = private_dir(configured)
    keep = load_shot_keep(configured)
    cutoff = time.time() - days * 86400
    removed = 0
    alive_keep = set()
    try:
        names = os.listdir(d)
    except OSError:
        return 0
    for name in names:
        low = name.lower()
        if not low.startswith("shot-"):
            continue
        base = name[:-4] if name.endswith(".enc") else name
        if not low.endswith((".jpg", ".jpg.enc")):
            continue
        if base in keep or "-full." in low:        # explicitly kept, or a deliberate full-res capture
            alive_keep.add(base)
            continue
        p = os.path.join(d, name)
        try:
            if os.path.getmtime(p) < cutoff:
                os.remove(p)
                removed += 1
        except OSError:
            pass
    # tidy the keep-list: drop entries whose file is gone, so it can't grow forever
    if keep and keep != alive_keep:
        try:
            still = set()
            cur = set(os.listdir(d))
            for b in keep:
                if b in cur or (b + ".enc") in cur:
                    still.add(b)
            if still != keep:
                tmp = _keep_path(configured) + ".tmp"
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write("\n".join(sorted(still)) + ("\n" if still else ""))
                os.replace(tmp, _keep_path(configured))
        except OSError:
            pass
    return removed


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


def forget_pc(folder, pc):
    """Delete every report file for ONE PC name from the share, so a renamed / reset / retired PC stops showing as
    a stale row in the Live PCs list (Rakesh, 11 Dec: reset RAHUL's PC and renamed it, but the OLD name still
    shows). The agent re-registers under the NEW name after a restart + agent reinstall; this clears the stale OLD
    one. Matched by file name (<kind>-<PCNAME>-<...>), case-insensitive, with the full name + a '-'/'.' boundary so
    RAHUL-ACCOUNTS is never confused with a different RAHUL. Also removes the owner-only private records (shots /
    activity) for that PC. Returns the number of files removed. Never raises."""
    want = str(pc or "").strip().upper()
    if not want:
        return 0
    removed = 0
    seen = set()
    for d in _dirs(folder):
        try:
            entries = os.listdir(d)
        except OSError:
            continue
        for name in entries:
            low = name.lower()
            base = low.split("-", 1)[1] if "-" in low else low        # drop the <kind>- prefix
            wl = want.lower()
            if not (base.startswith(wl + "-") or base.startswith(wl + ".")):
                continue
            path = os.path.join(d, name)
            key = os.path.normcase(os.path.abspath(path))
            if key in seen:
                continue
            seen.add(key)
            try:
                if os.path.isfile(path):
                    os.remove(path)
                    removed += 1
            except OSError:
                pass
    return removed


def _dirs(folder):
    """A reader's `folder` may be one path or a list of paths. Each path also implies its owner-only 'private'
    subfolder, so readers find the screenshots / monitoring logs whether they are still in the reports dir or have
    already been swept into private (Rakesh, 11 Dec)."""
    base = folder if isinstance(folder, (list, tuple)) else ([folder] if folder else [])
    out = []
    for f in base:
        if not f:
            continue
        out.append(f)
        out.append(os.path.join(f, PRIVATE_SUBDIR))
    return out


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
        except Exception:  # noqa: BLE001 - a half-written/corrupt report must not blank the whole Live PCs list
            continue
        if not isinstance(data, dict):
            continue
        if str(data.get("kind") or "").lower() == "phone":
            continue              # phone-agent reports are shown on the Phone details screen, not the PC list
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


def disk_health(folder):
    """Every PC's disk health in one list, worst first, for the fleet "Disks to replace" view (Rakesh, 11 Dec:
    show every PC's real disk health % so worn disks can be replaced in one batch). One row per physical disk:
    {pc, name, media, size_gb, health_pct, wear, read_errors, smart, verdict (Good/Watch/Replace)}. Read from each
    PC's hw.disks in its pc-*.json (agent 2.8.7+); a PC on an older agent that hasn't sent disks yet is skipped.
    Also returns a short counts summary."""
    rows = []
    for d in read_reports(folder):
        pc = d.get("hostname") or d.get("ip") or "?"
        hw = d.get("hw") if isinstance(d.get("hw"), dict) else {}
        disks = hw.get("disks")
        if not isinstance(disks, list):
            continue
        for k in disks:
            if not isinstance(k, dict):
                continue
            try:
                hp = int(k.get("health_pct")) if k.get("health_pct") is not None else None
            except (TypeError, ValueError):
                hp = None
            rows.append({"pc": pc, "name": str(k.get("name") or "")[:60], "media": str(k.get("media") or ""),
                         "size_gb": k.get("size_gb"), "health_pct": hp, "wear": k.get("wear"),
                         "read_errors": k.get("read_errors"), "smart": str(k.get("smart") or ""),
                         "serial": str(k.get("serial") or "")[:40],
                         "verdict": str(k.get("verdict") or "")})
    # worst first: Replace, then Watch, then Good; within that, lowest health % first
    order = {"Replace": 0, "Watch": 1, "Good": 2, "": 3}
    rows.sort(key=lambda r: (order.get(r["verdict"], 3), r["health_pct"] if r["health_pct"] is not None else 101))
    summary = {"replace": sum(1 for r in rows if r["verdict"] == "Replace"),
               "watch": sum(1 for r in rows if r["verdict"] == "Watch"),
               "good": sum(1 for r in rows if r["verdict"] == "Good"),
               "total": len(rows)}
    return {"rows": rows, "summary": summary}


def read_usage(folder, days=30):
    """The usage-<PC>.json files the agent writes (2.5.0): per-PC app table (CPU/RAM/time) + browser history
    (full URLs + times). Rakesh, 9 Dec: full history for root-cause (hang/CPU/RAM) and productivity. Keeps only
    the last `days` of history (default 30) and tags each site with its real domain + a work/non-work guess for
    the productivity view. Returns [{pc, user, at, apps:[...], history:[{url,title,visits,last,domain,bucket}]}].
    Newest file per PC."""
    import datetime as _dt
    cutoff = (_dt.datetime.now() - _dt.timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    out, seen = [], set()
    for path in sorted(_files(folder, "usage-*.json"), key=lambda p: os.path.getmtime(p), reverse=True):
        try:
            with open(path, encoding="utf-8-sig", errors="replace") as fh:
                data = _json.load(fh)
        except Exception:  # noqa: BLE001 - skip a corrupt usage file, never blank the view
            continue
        if not isinstance(data, dict):
            continue
        pc = (data.get("pc") or "").lower()
        if pc and pc in seen:
            continue
        seen.add(pc)
        hist = []
        for h in (data.get("history") or []):
            if not isinstance(h, dict):
                continue
            if str(h.get("last") or "") < cutoff:        # prune anything older than the retention window
                continue
            h["domain"] = _domain_of(h.get("url") or "")
            # Bucket on the FULL url/host, not the reduced domain, so mail.google.com (work) and
            # google.com search (other) aren't lumped together.
            h["bucket"] = _work_bucket(h.get("url") or "", h.get("title") or "")
            hist.append(h)
        # Merge the APPEND-ONLY history log (histlog-<PC>-<yyyymm>.csv) - the clear-proof record the agent keeps on
        # the IT PC. This is what survives a user clearing their browser (Rakesh, 9 Dec): the JSON above is only
        # the browser's current history, the CSV is everything that ever reached us. Dedup by url+time.
        pcname = data.get("pc") or ""
        seen_h = {(h.get("url"), h.get("last")) for h in hist}
        for lp in _files(folder, "histlog-%s-*.csv" % pcname) if pcname else []:
            try:
                with open(lp, encoding="utf-8-sig", errors="replace") as fh:
                    rdr = csv.DictReader(fh)
                    for row in rdr:
                        if str(row.get("time") or "") < cutoff:
                            continue
                        key = (row.get("url"), row.get("time"))
                        if key in seen_h:
                            continue
                        seen_h.add(key)
                        dom = row.get("domain") or _domain_of(row.get("url") or "")
                        hist.append({"url": row.get("url", ""), "title": row.get("title", ""),
                                     "visits": row.get("visits", ""), "last": row.get("time", ""),
                                     "user": row.get("user", ""), "browser": row.get("browser", ""),
                                     "domain": dom, "bucket": _work_bucket(row.get("url") or "", row.get("title") or "")})
            except Exception:  # noqa: BLE001 - skip a corrupt histlog file
                continue
        hist.sort(key=lambda h: h.get("last", ""), reverse=True)
        data["history"] = hist
        out.append(data)
    return out


def list_activity_days(folder, pc):
    """The dates (YYYYMMDD) for which this PC has ANYTHING to show on the Day timeline - an activity file, OR
    screenshots (Rakesh, 14 Dec: screenshots were not showing in the app). Screenshots can arrive with no
    activity file (activity needs agent 2.8.0+ and someone at the keyboard), and the viewer was keyed ONLY off
    activity files, so a PC that delivered shot-*.jpg but no activity-*.csv showed an empty day list and not one
    screenshot. Days now come from both, newest first, so a screenshot always has a day to appear under."""
    import re as _re
    days = set()
    for p in _files(folder, "activity-%s-*.csv" % pc):
        m = _re.search(r"activity-.+-(\d{8})\.csv$", os.path.basename(p))
        if m:
            days.add(m.group(1))
    # the days the agent actually captured screenshots - read from the shot file names in screennames-<PC>.csv
    # (shot-<PC>-<YYYYMMDD>-<HHMMSS>...jpg), so a day with shots but no activity file still lists.
    for p in _files(folder, "screennames-%s.csv" % pc):
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                for sm in _re.finditer(r"shot-.+?-(\d{8})-\d{6}", fh.read()):
                    days.add(sm.group(1))
        except Exception:  # noqa: BLE001
            continue
    return sorted(days, reverse=True)


def read_day_timeline(folder, pc, date=None):
    """Build the full-day productivity timeline for one PC on one day (default: the latest day on file).
    Reads activity-<PC>-<YYYYMMDD>.csv (idle/active + foreground app, one row/min), that day's history (from
    read_usage), and the screenshots the agent logged (screennames-<PC>.csv). Returns the nd_daytimeline dict,
    plus 'date' and 'pc'. Never raises - returns an empty report if there is nothing yet."""
    import nd_daytimeline as _DT
    days = list_activity_days(folder, pc)
    date = date or (days[0] if days else None)
    if not date:
        return {"pc": pc, "date": "", "samples": 0, "active_min": 0, "idle_min": 0, "off_min": 0,
                "working_pct": 0, "apps": [], "productivity": {}, "timeline": [], "shots": [], "days": days}
    csv_text = ""
    for p in _files(folder, "activity-%s-%s.csv" % (pc, date)):
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                csv_text += fh.read() + "\n"
        except Exception:  # noqa: BLE001
            continue
    # that day's history, for resolving browser sites in the timeline
    hist = []
    try:
        for d in read_usage(folder, days=60):
            if (d.get("pc") or "").lower() == pc.lower():
                hist = d.get("history") or []
                break
    except Exception:  # noqa: BLE001
        hist = []
    # screenshots logged that day
    shots = []
    for p in _files(folder, "screennames-%s.csv" % pc):
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as fh:
                shots += _DT.parse_screennames(fh.read())
        except Exception:  # noqa: BLE001
            continue
    import time as _t
    day0 = _t.mktime(_t.strptime(date, "%Y%m%d"))
    shots = [s for s in shots if day0 <= s.get("epoch", 0) < day0 + 86400]
    rep = _DT.build(csv_text, history=hist, screenshots=shots)
    rep["pc"] = pc
    rep["date"] = date
    rep["days"] = days
    return rep


_NONWORK = ("youtube.", "facebook.", "instagram.", "tiktok.", "netflix.", "primevideo.", "hotstar.",
            "x.com", "twitter.", "reddit.", "whatsapp.", "snapchat.", "pinterest.", "twitch.",
            "9gag.", "dailymotion.", "spotify.", "gaana.", "jiosaavn.")
_WORK = ("mail.google.", "outlook.", "office.", "sharepoint.", "docs.google.", "sheets.google.",
         "drive.google.", "github.", "stackoverflow.", "atlassian.", "jira.", "slack.", "zoom.",
         "teams.microsoft.", "tally", "sap.", "erp", "fanair.")


def _domain_of(url):
    """The registrable-ish domain from a URL, for grouping ('https://m.youtube.com/watch' -> 'youtube.com')."""
    try:
        from urllib.parse import urlparse
        host = (urlparse(url).hostname or "").lower()
        host = host[4:] if host.startswith("www.") else host
        parts = host.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else host
    except Exception:  # noqa: BLE001
        return ""


def _work_bucket(url, title):
    """'work', 'non-work' or 'other' - a simple productivity guess from the full URL (editable later)."""
    u = (url or "").lower()
    if any(w in u for w in _NONWORK):
        return "non-work"
    if any(w in u for w in _WORK):
        return "work"
    return "other"


def _first(*vals):
    """First value that is not None/empty-string."""
    for v in vals:
        if v not in (None, ""):
            return v
    return ""


def _blank(v):
    """Round a numeric metric to a whole number for display; pass through blanks/strings."""
    if v in (None, ""):
        return ""
    try:
        return int(round(float(v)))
    except (TypeError, ValueError):
        return v


def _pct(free, total):
    """free/total as a 0-100 percent, or '' if either is missing/zero."""
    try:
        free = float(free); total = float(total)
        if total <= 0:
            return ""
        return max(0.0, min(100.0, 100.0 * free / total))
    except (TypeError, ValueError):
        return ""


def _uptime_days(last_boot):
    """Days since a WMI last_boot string (yyyymmddHHMMSS...). '' if unparseable."""
    if not last_boot:
        return ""
    import time as _t
    try:
        s = str(last_boot)[:14]
        bt = _t.mktime(_t.strptime(s, "%Y%m%d%H%M%S"))
        return round((_t.time() - bt) / 86400.0, 1)
    except (ValueError, OverflowError):
        return ""


# Every file an agent delivers that proves it is ALIVE, for the Live PCs freshness. Rakesh, 14 Dec: "still many
# devices are showing stale". Since agent 2.9.0 the details file (pc-*.json) is rewritten only every ~600 loop
# ticks - nominally 30 min, but each tick also does real work, so in practice it drifts past the 1 h STALE line;
# conn-*.csv grows only while the PC has an internet connection open (a contained / LAN-only PC writes none) and
# health-*.csv only when there is a problem. The one file every running agent sends EVERY MINUTE, straight to the
# IT PC over HTTP, is its day timeline (activity-<PC>-<yyyymmdd>.csv, stored in private/) - it was not in this
# list, so a perfectly healthy reporting PC went STALE. It is now, together with the screenshots' sibling logs
# and the text reports. The file times are the IT PC's own receive times, so a wrong clock on a PC never matters.
FRESHNESS_PATTERNS = ("pc-*.json", "conn-*.csv", "health-*.csv", "heal-*.csv", "usage-*.json", "leak-*.csv",
                      "auth-*.csv", "key-*.csv", "prog-*.json", "histlog-*.csv", "activity-*.csv",
                      "screennames-*.csv", "events-*.csv", "report-*.txt", "NetworkDoctor-*.txt")


_FRESH_RE = re.compile("|".join(fnmatch.translate(p) for p in FRESHNESS_PATTERNS), re.I if os.name == "nt" else 0)


def newest_report_times(folder, names):
    """{PC NAME: newest mtime} over EVERY copy of every report file of each known PC name, in every reports folder
    (and its private/ subfolder). Unlike _files (one copy per name, the LARGEST .csv), this takes the newest copy:
    a big old copy in the shared folder must not hide the fresh one delivered over HTTP. Report file names are
    <kind>-<PCNAME>[-...].ext and PC names can contain '-', so each file is matched against the known names,
    longest first (RAHUL-ACCOUNTS wins over RAHUL). Never raises."""
    names_by_len = sorted({str(n).upper() for n in names if n}, key=len, reverse=True)
    newest = {}
    if not names_by_len:
        return newest
    for d in _dirs(folder):
        # ONE directory listing per folder, not one glob per pattern: the private folder holds thousands of
        # screenshots, and 13 globs listed it 13 times on every 30-second Computers refresh (14 Dec, lighter app).
        # os.scandir also hands back each file's time without another disk call on Windows.
        try:
            with os.scandir(d) as it:
                entries = [(e.name, e) for e in it if _FRESH_RE.match(e.name)]
        except OSError:
            continue
        for base, ent in entries:
            after = base.split("-", 1)[1].upper() if "-" in base else base.upper()
            pc = next((nm for nm in names_by_len if after.startswith(nm + "-") or after.startswith(nm + ".")),
                      None)
            if not pc:
                continue
            try:
                m = ent.stat().st_mtime
            except OSError:
                continue
            if pc not in newest or m > newest[pc]:
                newest[pc] = m
    return newest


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
        hw = d.get("hw") if isinstance(d.get("hw"), dict) else {}
        # CPU busy %, RAM FREE % (agent reports mem_used_pct), Disk FREE % (from disk_free_gb/disk_gb).
        cpu = _first(d.get("cpu_pct"), d.get("cpu_load"), hw.get("cpu_load"))
        mem_used = _first(d.get("mem_used_pct"), hw.get("mem_used_pct"))
        ram = d.get("ram_free_pct")
        if ram in (None, "") and mem_used not in (None, ""):
            try:
                ram = max(0, 100 - int(round(float(mem_used))))
            except (TypeError, ValueError):
                ram = ""
        disk = _first(d.get("disk_free_pct"), _pct(hw.get("disk_free_gb"), hw.get("disk_gb")))
        uptime = _first(d.get("uptime"), _uptime_days(hw.get("last_boot")))
        # Ethernet/link status for the inventory column (Rakesh, 12 Dec: show ethernet port at a glance). Prefer a
        # wired adapter that is Up; fall back to any Up adapter, else "down".
        eth = ""
        try:
            ads = [a for a in (d.get("adapters") or []) if isinstance(a, dict)]
            up = [a for a in ads if str(a.get("status", "")).lower() == "up"]
            wired_up = [a for a in up if not a.get("wifi")]
            pick = (wired_up or up or ads)
            if pick:
                a0 = pick[0]
                link = str(a0.get("speed") or "").replace(" ", "")
                eth = ("Wi-Fi " if a0.get("wifi") else "") + (str(a0.get("status") or "")
                        + (" " + link if link and up else "")).strip()
        except Exception:  # noqa: BLE001
            eth = ""
        # Disk status word from the per-disk health the agent reports (Good/Watch/Replace): the worst verdict wins.
        disk_status = ""
        try:
            verds = [str(k.get("verdict") or "") for k in (hw.get("disks") or []) if isinstance(k, dict)]
            disk_status = ("Replace" if "Replace" in verds else "Watch" if "Watch" in verds
                           else "Good" if verds else "")
        except Exception:  # noqa: BLE001
            disk_status = ""
        # The signed-in Windows user (Rakesh, 16 Dec: his PC is RAKESH-IT, user IT - show BOTH, so tracking and
        # rename detection are clearer). The agent reports the real console user in 'user'; hw.logged_on is the
        # DOMAIN\user form as a fallback. Strip any DOMAIN\ prefix so it reads just "IT".
        _usr = str(d.get("user") or hw.get("logged_on") or "").strip()
        if "\\" in _usr:
            _usr = _usr.split("\\")[-1]
        rows[pc] = {"pc": d.get("hostname") or pc, "ip": d.get("ip", ""),
                    "user": _usr,
                    "agent": str(d.get("agent") or d.get("version") or ""),
                    "os": str(d.get("os") or d.get("windows") or hw.get("os_name") or "")[:40],
                    "cpu": _blank(cpu), "ram": _blank(ram), "disk": _blank(disk),
                    "eth": eth, "disk_status": disk_status,
                    "uptime": _blank(uptime),
                    # Full specs + usage (Rakesh, 9 Dec: show TOTAL and USED, not just free %). The agent already
                    # reports these in hw.*; surface them so the detail pane can show "12.4 of 16 GB used" etc.
                    "cpu_name": str(hw.get("cpu") or "")[:60],
                    "ram_gb": hw.get("ram_gb"), "mem_used_pct": _blank(mem_used),
                    "disk_gb": hw.get("disk_gb"), "disk_free_gb": hw.get("disk_free_gb"),
                    "os_version": str(hw.get("os_version") or ""),
                    "model": (str(hw.get("maker") or "") + " " + str(hw.get("model") or "")).strip(),
                    "maker": str(hw.get("maker") or ""),
                    "serial": str(hw.get("serial") or ""),
                    "machine_id": str(d.get("machine_id") or hw.get("machine_id") or ""),
                    # the PC's own adapter MACs, upper-cased: used to spot a rename even when the OLD agent never
                    # reported a machine_id - the same physical PC keeps its network card, so a shared MAC links an
                    # old stale name to the live new one (Rakesh, 16 Dec: SUMIT-DESIGN/RAHUL-ACCOUNTS orphan rows).
                    "macs": sorted({str(a.get("mac") or "").upper() for a in ads if a.get("mac")}),
                    "last": "", "age_s": None, "worst": "ok", "contained": "", "findings": []}
    # Freshness from the NEWEST of all this PC's report files, not only pc-*.json. The details file (pc-*.json) is
    # rewritten only every ~30 min, but the agent sends connections/health/usage every ~60s - so a live PC was
    # wrongly shown STALE just because its details file was up to 30 min old while it was clearly reporting
    # (Rakesh, 10 Dec: "many PCs are live but showing stalled"). Use the most recent file so "live" means live.
    # Match each report file to a known PC name (names can contain hyphens, e.g. RAHUL-ACCOUNTS, so parsing the
    # filename is unreliable - test the known names instead, longest first so RAHUL-ACCOUNTS wins over RAHUL).
    newest = newest_report_times(folder, rows.keys())
    for pc, m in newest.items():
        rows[pc]["age_s"] = int(now - m)
        # Show the DATE too when the last report is not from today, so a report from yesterday 14:38 doesn't look
        # like it came in at 14:38 today (Rakesh, 10 Dec: HR 'last report 14:38' but STALE 26h - the time with no
        # date was misleading). Today -> "HH:MM"; older -> "dd MMM HH:MM".
        same_day = _t.strftime("%Y%m%d", _t.localtime(m)) == _t.strftime("%Y%m%d", _t.localtime(now))
        rows[pc]["last"] = _t.strftime("%H:%M" if same_day else "%d %b %H:%M", _t.localtime(m))
    # worst current health severity + collect the recent findings per PC
    order = {"ok": 0, "note": 1, "warning": 2, "critical": 3}
    # Routine Windows housekeeping is informational, not a reason to flag a PC red/amber: the agent now
    # auto-fixes what it safely can (Windows Update, restore points) and these items are capped to 'note' in
    # the live view so a PC only shows Warning/Critical for something that truly needs a person (a real
    # breach/containment, a failing disk, memory errors, filesystem damage). Older agents still send some of
    # these as 'warning'; capping them here fixes the display without waiting for the agent to update.
    HOUSEKEEPING = {"reboot", "windows_update", "no_restore_points", "no_shadow_copies",
                    "crashes", "disk_errors", "auto_removed", "auto_care", "agent_update", "slow_startup",
                    "deep_scan", "undo", "backup", "new_dest", "new_persist", "power_loss"}
    # Use the SAME "current problem" logic as the PC-health tab, so the two views never disagree (Rakesh, 9 Dec:
    # "if PC health has no issues, why does Live PCs show Critical?"). rows_to_issues collapses each problem to
    # its NEWEST row and marks whether it's still current - so a problem that was fixed, or an old one-off, no
    # longer keeps a PC red here either. The State column now reflects exactly what PC health lists.
    try:
        import nd_pchealth as _PH
        health30 = read_health(folder, since_days=30, now=now)
    except Exception:  # noqa: BLE001
        health30 = []
    try:
        issues = _PH.rows_to_issues(health30, now=now)
    except Exception:  # noqa: BLE001
        issues = []
    for g in issues:
        pc = (g.get("pc") or "").upper()
        if pc not in rows:
            continue
        if not g.get("current"):          # an old/resolved problem must not keep the PC flagged
            continue
        sev = (g.get("sev") or "").lower()
        kind = (g.get("kind") or "").lower()
        if kind in HOUSEKEEPING and order.get(sev, 0) > order["note"]:
            sev = "note"
        # A SECURITY finding the app judges a LIKELY-FALSE alarm (an environmental phone-home, a signed program, a
        # cloud address) must NOT keep a PC red in the fleet "need attention" count - that count should reflect only
        # real problems (Rakesh, 12 Dec: show only real issues). Downgrade only such security notes; a disk/memory/
        # hardware fault is NEVER downgraded here (a failing disk is real), nor is a genuine/check finding.
        _SECURITY = {"rogue_program", "rogue", "breach", "malware", "fileless", "bad_parent", "beacon",
                     "new_dest", "contained"}
        if sev in ("warning", "critical") and kind in _SECURITY:
            blob = (g.get("detail") or "") + " " + (g.get("title") or g.get("item") or "")
            try:
                verdict = _PH.judge_alert(kind, "", blob).get("verdict")
            except Exception:  # noqa: BLE001
                verdict = ""
            low = blob.lower()
            # A bare beacon/new_dest - a steady connection that names only an outside ADDRESS, with no program
            # (.exe) and no proof marker behind it - is environmental background traffic, not a breach. With the
            # 2.9.1 agent these are already notes; this also quietens the backlog raised by older agents so a PC
            # with nothing but phone-home noise reads OK in the "need attention" count. A beacon WITH a program or
            # a proof marker (score/confirmed/hidden/unsigned) keeps its severity, as does any genuine finding.
            bare_beacon = (kind in ("beacon", "new_dest") and ".exe" not in low
                           and not any(s in low for s in ("score", "confirmed", "known bad", "unsigned",
                                                           "hidden", "encoded", "not validly signed",
                                                           "could not be identified")))
            if verdict == "likely_false" or bare_beacon:
                sev = "note"
        if order.get(sev, 0) > order.get(rows[pc]["worst"], 0):
            rows[pc]["worst"] = sev
        if sev in ("warning", "critical") and len(rows[pc]["findings"]) < 6:
            rows[pc]["findings"].append({"when": g.get("when", ""), "sev": sev, "kind": kind,
                                         "item": g.get("item", ""), "detail": g.get("detail", ""),
                                         # the fix/advice for this exact issue, so the merged Computers view shows
                                         # issue AND its fix together (Rakesh, 10 Dec)
                                         "fix": g.get("what", ""), "title": g.get("title", ""),
                                         "verdict": g.get("verdict", ""), "verdict_reason": g.get("verdict_reason", "")})
    # Breach/containment rows are the most important findings and must ALWAYS show in Live PCs, even though
    # rows_to_issues (the health-problem list) doesn't treat them as ordinary health items. Add them directly so
    # a contained/breached PC still shows Critical with its reason (and matches why it's flagged).
    BREACH_KINDS = {"contained", "rogue_program", "breach", "rogue", "malware"}
    cut3 = now - 3 * 86400                  # the last 3 days of the same read (was a second full read of the files)
    for h in (h for h in health30 if h["t"] >= cut3):
        pc = (h.get("pc") or "").upper()
        if pc not in rows:
            continue
        kind = (h.get("kind") or "").lower()
        sev = (h.get("severity") or "").lower()
        if kind in BREACH_KINDS and sev in ("warning", "critical"):
            # A breach/rogue finding the app judges a FALSE match (a signed business app like OfficeClickToRun /
            # OneDrive / WPS calling out, a cloud address, a bare beacon) must NOT force the PC red here - that is
            # exactly why every PC read Critical with nothing real behind it (Rakesh, 14 Dec: "they show critical/
            # warning but I can't see anything"). Only a genuine or still-unconfirmed breach flags the PC.
            try:
                import nd_pchealth as _PH
                _blob = (h.get("detail") or "") + " " + (h.get("item") or "")
                _verdict = _PH.judge_alert(kind, h.get("item", ""), _blob).get("verdict")
            except Exception:  # noqa: BLE001
                _verdict = ""
            if _verdict == "likely_false":
                continue                      # a false match never flags the PC red/amber
            if order.get(sev, 0) > order.get(rows[pc]["worst"], 0):
                rows[pc]["worst"] = sev
            if len(rows[pc]["findings"]) < 6 and not any(
                    f.get("item") == h.get("item", "") for f in rows[pc]["findings"]):
                try:
                    _title, _fix = _PH._advice(kind, h.get("item", ""), h.get("detail", ""))
                except Exception:  # noqa: BLE001
                    _title, _fix = (h.get("item", ""), "")
                # carry kind + the fix so the per-PC window can show a single-fix button for a breach/rogue too
                rows[pc]["findings"].append({"when": h.get("when", ""), "sev": sev, "kind": kind,
                                             "item": h.get("item", ""), "detail": h.get("detail", ""),
                                             "title": _title, "fix": _fix})
    # MASS-SIGNAL DOWN-RANKING (Rakesh, 10 Dec: 160+ identical "Hidden-code attack: powershell.exe" P1 alerts on
    # every PC at once). A real breach does NOT land on many standalone PCs in the same window - identical behaviour
    # across the fleet means an environmental/software pattern (e.g. a management script, the agent itself, a pushed
    # update), i.e. almost certainly a false alarm. Count how many distinct PCs show the same (kind, item-signature);
    # when that's a large share of the fleet, mark those findings likely_false so they drop out of the P1 pile and
    # the Root cause view can explain the pattern instead of 15 duplicate "breaches".
    try:
        import nd_pchealth as _PH2
        total_pcs = max(1, len(rows))
        sig_pcs = {}
        for r in rows.values():
            seen = set()
            for f in r.get("findings", []):
                sig = _PH2.mass_signature(f.get("kind", ""), f.get("item", ""))
                if sig and sig not in seen:
                    seen.add(sig)
                    sig_pcs.setdefault(sig, set()).add(r["pc"])
        # "mass" = the same signal on at least 5 PCs AND at least 40% of the fleet
        mass = {sig for sig, pcs in sig_pcs.items() if len(pcs) >= 5 and len(pcs) >= 0.40 * total_pcs}
        if mass:
            for r in rows.values():
                had_mass = False
                for f in r.get("findings", []):
                    sig = _PH2.mass_signature(f.get("kind", ""), f.get("item", ""))
                    if sig in mass:
                        n = len(sig_pcs[sig])
                        f["verdict"] = "likely_false"
                        f["verdict_reason"] = ("the same signal is firing on %d PCs at once - a real breach does not "
                                               "hit many standalone PCs together, so this is almost certainly an "
                                               "environmental false alarm, not %d separate breaches." % (n, n))
                        f["mass"] = n
                        if order.get(f.get("sev"), 0) >= order["warning"]:
                            f["sev"] = "note"
                        had_mass = True
                # if a PC's only reason for being red was a mass false alarm, calm its worst back down
                if had_mass:
                    worst = "ok"
                    for f in r.get("findings", []):
                        if order.get(f.get("sev"), 0) > order.get(worst, 0):
                            worst = f.get("sev")
                    r["worst"] = worst
    except Exception:  # noqa: BLE001
        pass
    for c in contained_pcs(folder, now=now, rows=health30):
        pc = (c.get("pc") or "").upper()
        if pc in rows:
            rows[pc]["contained"] = c.get("state", "full")
    # Freshness, so Rakesh can trust the view is live and not stale: how long since the last report, a plain
    # "live / Xm ago / STALE" label, and whether the agent itself is too old to self-update.
    for r in rows.values():
        age = r.get("age_s")
        if age is None:
            r["fresh"] = "?"
        elif age <= 180:
            r["fresh"] = "live"
        elif age < 3600:
            r["fresh"] = "%dm ago" % (age // 60)
        else:
            hrs = age / 3600.0
            r["fresh"] = "STALE %.0fh" % hrs if hrs < 48 else "STALE %.0fd" % (hrs / 24.0)
        r["stale"] = age is not None and age > 3600
        r["agent_old"] = _ver_tuple(r.get("agent")) < SELF_UPDATE_FLOOR and r.get("agent") not in ("", None)
        # Alert counts for the inventory column (Rakesh, 12 Dec: show total + critical alerts per PC at a glance).
        # Count only REAL findings - a note / likely-false (environmental phone-home) is not an alert that needs you.
        real = [f for f in r.get("findings", [])
                if (f.get("sev") or "").lower() in ("warning", "critical") and f.get("verdict") != "likely_false"]
        r["nalerts"] = len(real)
        r["ncrit"] = sum(1 for f in real if (f.get("sev") or "").lower() == "critical")
    # RENAME DETECTION (Rakesh, 12 Dec: a reset+renamed PC left its OLD name in the list forever; "update agents"
    # and fixes went nowhere useful). Each agent reports a STABLE machine_id (Windows MachineGuid, or BIOS serial /
    # MAC as a fallback) that survives a rename but changes on a reimage. When two names share one machine_id, it is
    # the SAME physical PC under an old and a new name: the one reporting most recently is current, and an OTHER name
    # with the same id that is now STALE is the old name - flag it renamed_away so the app can auto-retire it. A PC
    # that is merely switched OFF keeps a machine_id no live row claims, so it is never touched.
    by_id = {}
    for r in rows.values():
        mid = r.get("machine_id") or ""
        if mid:
            by_id.setdefault(mid, []).append(r)
    for mid, group in by_id.items():
        if len(group) < 2:
            continue
        # the current name = the freshest reporter (smallest age); None-age (no file yet) counts as oldest
        current = min(group, key=lambda r: (r.get("age_s") if r.get("age_s") is not None else 1 << 62))
        for r in group:
            if r is current:
                continue
            age = r.get("age_s")
            if age is not None and age > 3600:   # same machine, different name, not reporting -> the old name
                r["renamed_away"] = True
                r["renamed_to"] = current.get("pc") or ""
    # RENAME DETECTION BY SHARED MAC (Rakesh, 16 Dec). The machine_id pass above only links rows the CURRENT agent
    # reported (older agents never sent a machine_id), so a PC renamed while on an old agent left an orphan old-name
    # row that never retired (SUMIT-DESIGN under SUMIT, RAHUL-ACCOUNTS under Rahul). A physical PC keeps its network
    # card, so the same adapter MAC on two names is the same PC. A STALE row that shares any MAC with a row that is
    # reporting much more recently is the old name -> retire it. Guards against false merges: only when the live row
    # is genuinely fresh (<1 h) AND clearly fresher than the stale one, and never touches a row already matched.
    fresh = [r for r in rows.values()
             if r.get("age_s") is not None and r["age_s"] <= 3600 and r.get("macs")]
    for r in rows.values():
        if r.get("renamed_away"):
            continue
        age = r.get("age_s")
        if age is None or age <= 3600 or not r.get("macs"):
            continue                              # a live, fresh, or MAC-less row is never retired here
        rmacs = set(r["macs"])
        for live in fresh:
            if live is r or live.get("pc") == r.get("pc"):
                continue
            if rmacs & set(live["macs"]) and (live.get("age_s") or 0) + 1800 < age:
                r["renamed_away"] = True          # shares a card with a much-fresher name -> same PC, old name
                r["renamed_to"] = live.get("pc") or ""
                break
    # Screenshot freshness per PC, so the live list can show a green/red dot: green = a shot arrived in the last
    # ~10 min, amber = within an hour, red = none or old (Rakesh, 17 Dec). Read once here, cheap.
    try:
        shots = {s["pc"].upper(): s for s in shot_status(folder, now=now)}
        for pc, r in rows.items():
            s = shots.get(pc.upper())
            newest = (s or {}).get("newest", 0)
            sh_age = (now - newest) if newest else None
            if sh_age is None:
                r["shot_dot"], r["shot_age_s"] = "red", None
            elif sh_age <= 600:
                r["shot_dot"], r["shot_age_s"] = "green", int(sh_age)
            elif sh_age <= 3600:
                r["shot_dot"], r["shot_age_s"] = "amber", int(sh_age)
            else:
                r["shot_dot"], r["shot_age_s"] = "red", int(sh_age)
    except Exception:  # noqa: BLE001
        pass
    return sorted(rows.values(), key=lambda r: (-order.get(r["worst"], 0), r["pc"]))


# Agents older than this were installed before HTTP self-update existed (added in 2.3.2, 1 Dec), so they can
# NEVER update themselves over the LAN. The app re-pushes to them ONCE over the admin share; from 2.3.2 on
# every PC self-updates in ~2 min with no visit. Rakesh, 2 Dec: "not going for a 4th time to install".
SELF_UPDATE_FLOOR = (2, 3, 2)


def _ver_tuple(s):
    """'2.3.6' -> (2,3,6); an already-built tuple passes through; junk -> (0,). Never raises."""
    if isinstance(s, tuple):
        return s
    try:
        return tuple(int(x) for x in str(s).strip().split(".") if x != "")
    except (TypeError, ValueError):
        return (0,)


def _agent_ips(data):
    """LAN IPs from a pc-*.json's adapters."""
    out = set()
    for a in (data.get("adapters") if isinstance(data, dict) else None) or []:
        for one in str((a or {}).get("ip") or "").split(","):
            one = one.strip()
            if one.startswith(("192.168.", "10.", "172.")):
                out.add(one)
    return out


def fleet_ipv6_set(folder, hours=48, now=None):
    """9.122 (Rakesh, 25 Dec 14:01 - 'fix it and find the root cause so in future nothing can repeat'):
    return every IPv6 address every fleet agent has reported in the last `hours`, lower-cased and %-trimmed.
    Used by _is_self_sourced_4625 to match a 4625 'from <fe80::>' source against a fleet-wide set - the
    only reliable path for Windows PRIVACY IPv6 addresses (RFC 4941), which don't embed the MAC, which the
    router's neighbor table may not see (SMB between two PCs on the same subnet is peer-to-peer and
    doesn't involve the router), and which EUI-64 reverse can't decode. Each agent 2.9.53+ includes its
    own IPv6 addresses in the pc-*.json 'ipv6' field."""
    import time as _t
    cutoff = (now or _t.time()) - hours * 3600
    ips = set()
    for path in _files(folder, "pc-*.json"):
        try:
            if os.path.getmtime(path) < cutoff:
                continue
            with open(path, "r", encoding="utf-8") as f:
                data = _json.load(f)
        except Exception:
            continue
        for one in (data.get("ipv6") if isinstance(data, dict) else None) or []:
            s = str(one or "").strip().lower().split("%", 1)[0]
            if s:
                ips.add(s)
    return ips


def recent_agent_ips(folder, hours=48, now=None, min_version=None):
    """IPs of PCs whose agent reported within the last `hours` (their pc-*.json file is fresh) AND, when
    min_version is given, whose agent is at least that version. Used by auto-deploy to skip PCs that already
    run a SELF-UPDATING agent, so it only (re-)installs on machines that have no agent or an agent too old to
    update itself. With min_version=None it keeps the old meaning (any fresh agent)."""
    import time as _t
    cutoff = (now or _t.time()) - hours * 3600
    floor = _ver_tuple(min_version) if min_version else None
    ips = set()
    for path in _files(folder, "pc-*.json"):
        try:
            if os.path.getmtime(path) < cutoff:
                continue
            with open(path, encoding="utf-8-sig", errors="replace") as fh:
                data = _json.load(fh)
        except (OSError, ValueError):
            continue
        if floor is not None:
            ver = _ver_tuple(data.get("agent") or data.get("version")) if isinstance(data, dict) else (0,)
            if ver < floor:
                continue   # too old to self-update: do NOT treat as covered
        ips |= _agent_ips(data)
    return ips


def stale_agent_ips(folder, hours=48, now=None):
    """IPs of PCs whose fresh agent is OLDER than the self-update floor (2.3.2) - i.e. agents that cannot update
    themselves and need one more push from the app. Lets auto-deploy fix the old 2.2.x/2.3.0 agents by itself."""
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
        if not isinstance(data, dict):
            continue
        if _ver_tuple(data.get("agent") or data.get("version")) < SELF_UPDATE_FLOOR:
            ips |= _agent_ips(data)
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


# ---- health rows, parsed once (Rakesh, 14 Dec: "make app more light and better") ----
# read_health is called by the Computers list (every 30 s, twice: 30 and 3 days), the PC-health alert check
# (every 2 min, 14 days), the false-alarm sweep (every 5 min) and the PC windows. Each call re-parsed every PC's
# health CSV from disk: with ~40 office PCs that was ~3 s of CPU per 30-day read (measured: 360k rows, 5.2 s per
# Computers refresh), all day long, competing with the window for the CPU. The files are append-only, so each one
# is now parsed ONCE and afterwards only its new tail; an unchanged file costs one stat(). The rows are kept as
# small tuples of shared strings (the same PC/kind/item repeat thousands of times), for at most HEALTH_CACHE_DAYS.
HEALTH_CACHE_DAYS = 31
_HEALTH_COLS = ("pc", "kind", "severity", "item", "detail")
_health_cache = {}                       # path -> entry dict (see _health_file_rows)
_health_lock = threading.Lock()
_HEALTH_CACHE_MAX = 400                  # files; more than that is not an office of agents, stop caching


def _health_tuple(r, cut, intern):
    """((t, when), (pc, kind, severity, item, detail)) for one CSV row dict, or None when it is not a usable row."""
    t = (r.get("time") or "").strip()
    pc = (r.get("pc") or "").strip()
    if len(t) != 19 or t < cut or not pc:
        return None
    tt = intern.times.get(t)                 # rows of one agent pass share their time: parse + store it once
    if tt is None:
        try:
            tt = intern.times[t] = (time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S")), t)
        except ValueError:
            return None
    # ((t, when), (pc, kind, severity, item, detail)): the same finding repeats every hour, so its five values are
    # one shared tuple too - a row costs ~64 bytes in memory, not a ~400-byte dict
    return (tt, intern(tuple(intern((r.get(k) or "").strip()) for k in _HEALTH_COLS)))


class _Pool(dict):
    """One shared string object per distinct value (the same PC / kind / item repeat thousands of times)."""

    def __init__(self):
        super().__init__()
        self.times = {}

    def __call__(self, v):
        return self.setdefault(v, v)


def _health_parse(path, cut, start=None, names=None):
    """Parse health rows >= cut. A full read (start None) finds the recent tail like _recent_rows; an incremental
    read starts at byte `start` with the known header `names`. Only whole lines are consumed, so a line the agent
    is still writing is read next time. Returns (names, rows, end_offset, fingerprint, partial_rows)."""
    intern = _Pool()
    with open(path, "rb") as fb:
        size = os.fstat(fb.fileno()).st_size
        if start is None:
            head = fb.readline()
            if not head:
                return [], [], 0, b"", []
            names = next(csv.reader([head.decode("utf-8-sig", "replace").strip()]), [])
            start = fb.tell()
            pos, step = size, 256 * 1024
            while size - start > step:          # same tail search as _recent_rows: skip months-old rows unread
                pos = max(start, pos - step)
                if pos == start:
                    break
                fb.seek(pos)
                fb.readline()
                here = fb.tell()
                first = fb.readline().decode("utf-8", "replace").lstrip('"')[:19]
                if len(first) == 19 and first < cut:
                    start = here
                    break
                step *= 2
        fb.seek(start)
        data = fb.read(max(0, size - start))
    cut_at = data.rfind(b"\n") + 1                # whole lines are consumed (and cached) ...
    end = start + cut_at

    def parse(chunk):
        out = []
        text = chunk.decode("utf-8", "replace")
        if text.strip():
            for r in csv.DictReader(io.StringIO(text, newline=""), fieldnames=names):
                row = _health_tuple(r, cut, intern)
                if row:
                    out.append(row)
        return out
    # ... and a last line with no line end yet (the agent writing it right now) is answered but not cached
    return names, parse(data[:cut_at]), end, data[:cut_at][-64:], parse(data[cut_at:])


def _health_file_rows(path, cut):
    """The cached health tuples of one file, rows >= cut, re-reading only what changed. Never raises past OSError."""
    st = os.stat(path)
    with _health_lock:
        e = _health_cache.get(path)
    if e is not None and e["ino"] == st.st_ino and cut >= e["cut"] and st.st_size >= e["end"]:
        if st.st_size == e["end"] and st.st_mtime_ns == e["mtime"]:
            if e["rows"] and e["rows"][0][0][1] < cut:   # unchanged, but its oldest rows aged out: let them go
                e = dict(e, rows=[r for r in e["rows"] if r[0][1] >= cut], cut=cut)
                with _health_lock:
                    _health_cache[path] = e
            return e["rows"]                    # unchanged: one stat(), no read (callers only iterate it)
        try:                                    # grown: was the part already read left as it was? then add the tail
            with open(path, "rb") as fb:
                fb.seek(max(0, e["end"] - len(e["fp"])))
                same = fb.read(len(e["fp"])) == e["fp"]
        except OSError:
            same = False
        if same:
            _n, add, end, fp, partial = _health_parse(path, e["cut"], start=e["end"], names=e["names"])
            rows = e["rows"] + add
            keep = e["cut"]
            if rows and rows[0][0][1] < cut:    # drop what has aged out of every window we serve
                rows = [r for r in rows if r[0][1] >= cut]
                keep = cut
            # a half-written last line keeps the file "changed" (mtime None) so it is looked at again next time
            e = dict(e, rows=rows, end=end, fp=fp or e["fp"], mtime=None if partial else st.st_mtime_ns, cut=keep)
            with _health_lock:
                _health_cache[path] = e
            return rows + partial
    names, rows, end, fp, partial = _health_parse(path, cut)
    e = {"ino": st.st_ino, "mtime": None if partial else st.st_mtime_ns, "end": end, "fp": fp, "names": names,
         "rows": rows, "cut": cut}
    with _health_lock:
        if len(_health_cache) < _HEALTH_CACHE_MAX or path in _health_cache:
            _health_cache[path] = e
    return rows + partial


def health_cache_clear():
    with _health_lock:
        _health_cache.clear()


def read_health(folder, since_days=14, now=None):
    """What the agents found wrong on each PC (health-*.csv, agent 1.8.0+): drivers, disk space and health, a
    pending restart, Windows Update switched off, and each weekly tidy-up. Rows as nd_pchealth expects.
    Each file is parsed once and then only its new lines (see _health_file_rows); the answer is the same as a
    fresh read of the files."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    # the cache holds HEALTH_CACHE_DAYS: ask it for at least that window so a 3-day and a 30-day caller share one
    # parse, then narrow to what this caller asked for
    wide = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - HEALTH_CACHE_DAYS * 86400))
    use_cache = since_days <= HEALTH_CACHE_DAYS and cut >= wide
    out = []
    for path in _files(folder, "health-*.csv"):
        try:
            if use_cache:
                tuples = [r for r in _health_file_rows(path, wide) if r[0][1] >= cut]
            else:
                p = _health_parse(path, cut)
                tuples = p[1] + p[4]
        except Exception:  # noqa: BLE001 - one corrupt/half-written file must never blank the whole health view
            continue
        for (t, when), (pc, kind, sev, item, detail) in tuples:
            out.append({"t": t, "when": when, "pc": pc, "kind": kind, "severity": sev, "item": item,
                        "detail": detail})
    out.sort(key=lambda x: -x["t"])
    return out


def read_pc_heals(folder, since_days=7, now=None):
    """What each PC fixed BY ITSELF (heal-*.csv, agent 2.9.41+): the agent's own self-healing - DNS/internet restored,
    agent task re-enabled, reporting reconnected, etc. Newest first. So the IT app and phone can show 'PCs that
    healed themselves' without the IT PC having done anything."""
    now = now or time.time()
    cut = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(now - since_days * 86400))
    out = []
    for path in _files(folder, "heal-*.csv"):
        try:
            for r in _recent_rows(path, cut):
                t = (r.get("time") or "").strip()
                if len(t) != 19 or t < cut:
                    continue
                out.append({"time": t, "pc": (r.get("pc") or "").strip(),
                            "what": (r.get("what") or "").strip(), "detail": (r.get("detail") or "").strip()})
        except OSError:
            continue
    out.sort(key=lambda e: e["time"], reverse=True)
    return out


def last_scan(folder, pc, now=None):
    """The most recent scan result for one PC, so the user can SEE a scan ran and what it found/fixed (Rakesh,
    12 Dec: "scanning results for fast and deep are not visible - did they find anything, what was fixed"). Reads
    the health log for this PC's quickscan / fullscan / deep_scan rows and the things removed around that time.
    Returns {when, kind, status, found:[...], fixed:[...]} or {} if no scan is on record. Read-only; never raises."""
    want = (pc or "").strip().upper()
    if not want:
        return {}
    rows = [r for r in read_health(folder, since_days=14, now=now) if (r.get("pc") or "").strip().upper() == want]
    if not rows:
        return {}
    SCAN = {"quickscan", "fullscan", "deep_scan"}
    scan_rows = [r for r in rows if (r.get("kind") or "") in SCAN]
    if not scan_rows:
        return {}
    latest = scan_rows[0]                                  # read_health is newest-first
    t0 = latest["t"]
    kind = latest.get("kind")
    label = {"quickscan": "Quick scan", "fullscan": "Deep scan", "deep_scan": "Deep scan"}.get(kind, kind)
    # things the scan removed/flagged within ~15 min around this scan (auto_removed = cleaned, rogue = found)
    fixed, found, deleted, quarantined = [], [], [], []
    for r in rows:
        if abs(r["t"] - t0) > 15 * 60:
            continue
        k = r.get("kind") or ""
        d = (r.get("item") or "") + (" - " + r.get("detail", "") if r.get("detail") else "")
        if k == "auto_removed":
            fixed.append(d.strip(" -"))
        elif k == "deleted":                                # drive scan hard-deleted a confirmed-malware file
            deleted.append(d.strip(" -"))
        elif k == "quarantined":                            # drive scan quarantined a suspicious / corrupted file
            quarantined.append(d.strip(" -"))
        elif k in ("rogue_program", "ransomware", "fileless", "bad_parent", "beacon"):
            found.append(d.strip(" -"))
    # the scan's own closing line (…"done - deep scan complete" / "no hidden rogue…found")
    status = latest.get("detail", "") or latest.get("item", "")
    return {"when": latest.get("when", ""), "kind": label, "status": status,
            "found": found[:12], "fixed": fixed[:12],
            "deleted": deleted[:20], "quarantined": quarantined[:20]}


def scan_actions(folder, since_days=14, now=None):
    """A COMPACT, PC-wise list of everything the deep scan deleted or quarantined across the whole fleet (Rakesh,
    14 Dec: "show me a list of all PCs and their files that were deleted and quarantined - pc wise, compact and
    easy to understand"). Returns [{pc, deleted:[{name, path, reason, when}], quarantined:[...]}], PCs with the
    most actions first, only PCs that had any. Read-only; never raises."""
    import re as _re
    rows = []
    try:
        rows = read_health(folder, since_days=since_days, now=now)
    except Exception:  # noqa: BLE001
        return []
    by_pc = {}
    for r in rows:
        k = r.get("kind") or ""
        if k not in ("deleted", "quarantined"):
            continue
        pc = (r.get("pc") or "").strip().upper()
        if not pc:
            continue
        item = (r.get("item") or "").strip()
        detail = (r.get("detail") or "").strip()
        # item is "<name>  (<full path>)"; split the two so the list can show a short name + a tidy path
        name, path = item, ""
        m = _re.match(r"^(.*?)\s*\((.+)\)\s*$", item)
        if m:
            name, path = m.group(1).strip(), m.group(2).strip()
        # trim the agent's parenthetical tail from the reason so the row stays short
        reason = _re.split(r"\s*\(a copy is in quarantine|\.\s*Keep or remove", detail)[0].strip(" -.")
        rec = {"name": name, "path": path, "reason": reason, "when": r.get("when", "")}
        g = by_pc.setdefault(pc, {"pc": pc, "deleted": [], "quarantined": []})
        g[k].append(rec)
    out = sorted(by_pc.values(), key=lambda g: -(len(g["deleted"]) + len(g["quarantined"])))
    return out


def contained_pcs(folder, since_days=3, now=None, rows=None):
    """PCs the agent has auto-contained (health kind 'contained'), newest row per PC. The agent writes this
    row with severity 'critical' when it quarantines, 'warning' for limited mode, and 'ok' when restored, so
    the newest row's severity IS the current state. Returns [{pc, state, when, detail}] for any PC whose
    latest containment row is still critical or warning - i.e. still contained - so the app/phone can show
    the Undo / Limited buttons (Rakesh, 2 Dec)."""
    latest = {}
    if rows is None:
        rows = read_health(folder, since_days=since_days, now=now)
    else:                                   # the caller already read a wider window (live_pcs): narrow it
        cut = (now or time.time()) - since_days * 86400
        rows = [r for r in rows if r["t"] >= cut]
    for r in rows:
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


def fixer_summary(health_rows, fix_history=None, fix_stats=None, now=None):
    """Build the Root-cause 'what the fixer did + appearance patterns' summary (Rakesh, 10 Dec: Root cause should
    list every issue, its fix, how many solved vs not, and the data/patterns of their appearance, so the fixer
    brain can learn better logic). Pure: takes the health rows (from read_health), the app's fix_history and
    fix_stats, and returns a plain dict the UI renders. Never raises.

    Returns:
      {"total_signals", "solved", "open", "false",
       "signals": [ per (kind,item-signature):
          {kind, item, pcs:[...], pc_count, count, first, last, span_min, burst (max same-minute across PCs),
           verdict ('likely_false'|'genuine'|'check'), sample_detail} ],
       "fixer": [ per kind: {kind, tries, ok, undone, confidence} ],
       "fixer_recent": [ last applied fixes: {at, kind, title, status} ] }"""
    import time as _t
    import nd_pchealth as _PH
    now = now or _t.time()
    health_rows = health_rows or []
    # group by fleet signature; machine-specific kinds (disk serial, low space) get their own per-(kind,item) group
    groups = {}
    for r in health_rows:
        kind = (r.get("kind") or "").lower()
        if kind in ("contained",) or (r.get("severity") or "").lower() not in ("warning", "critical"):
            # keep only the alert-worthy rows; notes/ok are not "issues"
            if (r.get("severity") or "").lower() not in ("warning", "critical"):
                continue
        sig = _PH.mass_signature(kind, r.get("item", "")) or (kind + "|" + (r.get("item", "") or "")[:40].lower())
        g = groups.setdefault(sig, {"kind": kind, "item": (r.get("item", "") or ""), "pcs": {}, "count": 0,
                                    "first": r.get("t"), "last": r.get("t"), "minutes": {},
                                    "hours": {}, "times": [], "sample_detail": r.get("detail", "")})
        g["count"] += 1
        pc = (r.get("pc") or "").upper()
        g["pcs"][pc] = g["pcs"].get(pc, 0) + 1
        t = r.get("t") or now
        g["first"] = min(g["first"] or t, t)
        g["last"] = max(g["last"] or t, t)
        # count how many distinct PCs hit in the same minute (clustering = environmental/false tell)
        minute = int(t // 60)
        g["minutes"].setdefault(minute, set()).add(pc)
        # hour-of-day histogram (office-hours vs night pattern) and the raw times (for the rising/falling trend)
        hr = _t.localtime(t).tm_hour
        g["hours"][hr] = g["hours"].get(hr, 0) + 1
        g["times"].append(t)

    total_pcs = len({(r.get("pc") or "").upper() for r in health_rows if r.get("pc")}) or 1
    signals = []
    for sig, g in groups.items():
        pc_count = len(g["pcs"])
        burst = max((len(s) for s in g["minutes"].values()), default=0)
        mass = pc_count >= 5 and pc_count >= 0.40 * total_pcs
        # verdict: reuse judge_alert, but a mass signal overrides to likely_false
        try:
            jv = _PH.judge_alert(g["kind"], g["item"], g["sample_detail"]).get("verdict", "check")
        except Exception:  # noqa: BLE001
            jv = "check"
        verdict = "likely_false" if mass else jv
        span_min = int(((g["last"] or 0) - (g["first"] or 0)) / 60)
        # WHEN pattern: office hours (09-18) vs after-hours vs spread. A security signal that fires ONLY at night,
        # when staff are gone, is more suspicious; a health one only in office hours is usage-driven.
        hrs = g["hours"]
        office = sum(v for h, v in hrs.items() if 9 <= h < 18)
        night = g["count"] - office
        if g["count"] >= 4 and office >= 0.8 * g["count"]:
            when_pat = "office hours"
        elif g["count"] >= 4 and night >= 0.8 * g["count"]:
            when_pat = "after hours / night"
        else:
            when_pat = "spread across the day"
        # TREND: is it getting worse? compare the count in the recent half of its lifespan vs the earlier half.
        times = sorted(g["times"])
        trend = "steady"
        if len(times) >= 4 and (times[-1] - times[0]) > 0:
            mid = (times[0] + times[-1]) / 2
            early = sum(1 for t in times if t < mid)
            late = len(times) - early
            if late >= early * 2:
                trend = "rising"
            elif early >= late * 2:
                trend = "fading"
        # CONFIDENCE in the verdict (0-100): how strongly the evidence agrees. Mass clustering, many PCs and a
        # repeated signal make a false-alarm verdict confident; a lone, one-off genuine signal is lower.
        if verdict == "likely_false":
            conf = 60 + min(35, pc_count * 5) + (5 if burst >= 3 else 0)
        elif verdict == "genuine":
            conf = 55 + min(30, g["count"] * 5) + (10 if when_pat == "after hours / night" else 0)
        else:
            conf = 40
        conf = max(0, min(100, conf))
        signals.append({"kind": g["kind"], "item": g["item"], "pcs": sorted(g["pcs"].keys()),
                        "pc_count": pc_count, "count": g["count"],
                        "first": _t.strftime("%d %b %H:%M", _t.localtime(g["first"])) if g["first"] else "",
                        "last": _t.strftime("%d %b %H:%M", _t.localtime(g["last"])) if g["last"] else "",
                        "span_min": span_min, "burst": burst, "mass": mass,
                        "when_pattern": when_pat, "trend": trend, "confidence": conf,
                        "verdict": verdict, "sample_detail": g["sample_detail"]})
    # worst first: genuine before check before likely_false, then by PC count
    vrank = {"genuine": 0, "check": 1, "likely_false": 2}
    signals.sort(key=lambda s: (vrank.get(s["verdict"], 1), -s["pc_count"], -s["count"]))

    solved = open_ = false = 0
    for s in signals:
        if s["verdict"] == "likely_false":
            false += 1
        else:
            open_ += 1

    fixer = []
    for row in (_fixer_stats_rows(fix_stats) if fix_stats else []):
        fixer.append(row)
    solved = sum(r.get("ok", 0) for r in fixer)

    recent = []
    for e in sorted(fix_history or [], key=lambda x: x.get("at", 0), reverse=True)[:15]:
        recent.append({"at": _t.strftime("%d %b %H:%M", _t.localtime(e.get("at", now))),
                       "kind": e.get("kind", ""), "title": e.get("title", ""), "status": e.get("status", "")})

    return {"total_signals": len(signals), "solved": solved, "open": open_, "false": false,
            "signals": signals, "fixer": fixer, "fixer_recent": recent, "total_pcs": total_pcs}


def _fixer_stats_rows(stats):
    """Per-kind fixer track record (mirror of nd_autofix.stats_summary without importing a circular dep)."""
    out = []
    for k, v in sorted((stats or {}).items()):
        tries = v.get("tries", 0) or 0
        undone = v.get("undone", 0) or 0
        conf = 100 if not tries else max(0, round(100 * (1 - undone / tries)))
        out.append({"kind": k, "tries": tries, "ok": v.get("ok", 0) or 0, "undone": undone, "confidence": conf})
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
                                "logon": (r.get("logon") or "").strip(), "fails": fails,
                                # newer agents (2.3.8+) add which program handled it + the source port; older
                                # CSVs simply leave these blank.
                                "process": (r.get("process") or "").strip(),
                                "src_port": (r.get("src_port") or "").strip(),
                                # 2.3.13+: WHY it failed (bad_password / no_such_user / account_locked / ...).
                                # This is the solid signal that tells a mistyping user from a real attacker.
                                "reason": (r.get("reason") or "").strip()})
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


def ip_identity(ip, rdns=True, timeout=1.0):
    """A short 'who is this IP' label for an external source in a brute-force alert, so Rakesh can tell a real
    attacker from a known server or his own apps. Order: a confirmed known IP (Tally etc.), then reverse DNS
    (the name the IP's owner publishes), else just 'unknown host'. Best-effort and fast - never raises, and the
    reverse lookup is given a short timeout so a slow DNS never stalls the alert. Returns '' for a blank/LAN IP."""
    s = (ip or "").strip()
    if not s or not _is_external(s):
        return ""
    try:
        import nd_rogue as _rg
        known = getattr(_rg, "KNOWN_IPS", {})
        if s in known:
            return known[s]
    except Exception:  # noqa: BLE001
        pass
    if rdns:
        import socket as _sock
        old = _sock.getdefaulttimeout()
        try:
            _sock.setdefaulttimeout(timeout)
            name = _sock.gethostbyaddr(s)[0]
            if name and name != s:
                return "resolves to " + name
        except Exception:  # noqa: BLE001 - no PTR record, timeout, or lookup blocked
            pass
        finally:
            try:
                _sock.setdefaulttimeout(old)
            except Exception:  # noqa: BLE001
                pass
    return "unknown host on the internet"


def auth_alerts(events, warn=10, crit=30):
    """Brute-force alerts, [(sev, title, text)], most-tries first. Thin wrapper over auth_alert_rows for
    callers/tests that only need the first three fields."""
    return [(sev, title, text) for (sev, title, text, _fp, _fails)
            in auth_alert_rows(events, warn=warn, crit=crit)]


def auth_alert_rows(events, warn=10, crit=30, self_ips=None):
    """Brute-force alerts from failed-logon rows, grouped by PC + account + source over the window:
    [(sev, title, text, fingerprint, fails)]. A login coming from the internet (a real IP, not a LAN address)
    or RDP is treated as worse. Returns most-tries first. The fingerprint (pc|account|source) is stable across
    scans so the app can remember a cleared alert and only re-raise it when `fails` rises - a NEW attempt - not
    every time the same ~24h-old CSV row is re-read.

    self_ips: IPs of the Network Doctor PC itself. Failed 'Administrator' logins FROM those IPs are the app's
    OWN agent-deploy attempts over the admin share (net use to the PC's C$ as Administrator), which fail on
    standalone/workgroup PCs - NOT an attack. We never raise a brute-force alert for the tool attacking itself;
    those are dropped here (the deploy side also stops retrying dead shares, so they stop happening)."""
    self_ips = set(self_ips or ())
    groups = {}
    src_accounts = {}   # (pc, source) -> set of distinct accounts tried (spray detection)
    for e in events:
        src = e.get("source", "")
        acct = (e.get("account") or "").strip().lower()
        if src in self_ips and acct in ("administrator", "admin"):
            continue   # the app's own failed deploy attempt - not a brute-force attack
        g = groups.setdefault((e["pc"], e["account"], e["source"]),
                              {"fails": 0, "logon": e["logon"], "last": "", "procs": set(), "port": "",
                               "burst": 0, "reasons": set()})
        g["fails"] += e["fails"]
        g["burst"] = max(g["burst"], int(e.get("fails") or 0))   # most failures in a single report window
        g["last"] = max(g["last"], e["time"])
        if e.get("process"):
            g["procs"].add(e["process"])
        if e.get("src_port") and not g["port"]:
            g["port"] = e["src_port"]
        if e.get("reason"):
            g["reasons"].add(e["reason"])
        src_accounts.setdefault((e["pc"], src), set()).add(acct)
    out = []
    for (pc, acct, src), g in sorted(groups.items(), key=lambda kv: -kv[1]["fails"]):
        ext = _is_external(src)
        logon = str(g["logon"] or "").strip()
        rdp = logon == "RDP"
        console = logon == "console"   # LogonType 2: at this PC's keyboard
        reasons = g.get("reasons") or set()
        # EVIDENCE-BASED DECISION (not just counts), so every alert that fires is real and Rakesh never learns
        # to ignore them (3 Dec). A user mistyping only ever produces "bad password" against THEIR OWN existing
        # account at the keyboard. An attacker leaves tells a user never does:
        #   - tries a username that DOESN'T EXIST (no_such_user) -> guessing accounts
        #   - trips the ACCOUNT LOCKOUT (account_locked) -> hammered past the limit
        #   - tries MANY DIFFERENT accounts from one source (credential spraying)
        # Any of those is a hard signal: alert even at a low count. Plain bad-password keeps the old thresholds
        # (remote at `warn`, console only on a real burst), so normal fumbles stay silent.
        hard_signal = bool(reasons & {"no_such_user", "account_locked"})
        many_accounts = len(src_accounts.get((pc, src), ())) >= 3   # one source trying 3+ accounts = spray
        attack_evidence = hard_signal or many_accounts
        if not attack_evidence:
            if console:
                # keyboard + only bad password + own account = the user mistyping; need a real burst
                if g.get("burst", 0) < 10:
                    continue
            elif g["fails"] < warn and not (ext and g["fails"] >= 5):
                continue
        # Hard evidence raises severity - these are real attacks regardless of count.
        sev = "critical" if (g["fails"] >= crit or ext or rdp or hard_signal or many_accounts) else "warning"
        # Name the hard evidence so the alert is self-justifying (Rakesh can trust why it fired).
        evidence = ""
        if "no_such_user" in reasons:
            evidence += " Someone is trying usernames that do NOT exist on this PC - that is guessing, not a typo."
        if "account_locked" in reasons:
            evidence += " The account was locked out by too many wrong tries."
        if many_accounts:
            n = len(src_accounts.get((pc, src), ()))
            evidence += " %d different accounts were tried from this source - this looks like password spraying." % n
        # How they are trying - so Rakesh can tell a remote attack from someone standing at the PC.
        if console:
            how = "physically at this PC's keyboard"
        elif rdp and ext:
            how = "over Remote Desktop, from the internet"
        elif rdp:
            how = "over Remote Desktop, from inside the network"
        elif ext:
            how = "over the network, from the internet"
        else:
            how = "over a network / file share, from inside the network"
        where = f"from {src}" + (" (from the internet!)" if ext else "") + (" over Remote Desktop" if rdp else "")
        # The first sentence of the body names the method in plain words; the title keeps its short form.
        if console:
            advice = ("Someone is at this PC trying passwords by hand - check who is using it right now and "
                      "change the '%s' password. " % acct)
        elif ext or rdp:
            advice = ("This is coming from OUTSIDE your network - close Remote Desktop to the internet and change "
                      "the '%s' password now. " % acct)
        else:
            advice = ("It is from another device inside the network - find that device and change the '%s' "
                      "password. " % acct)
        # For a REMOTE attempt, spell out exactly who/what, so Rakesh can confirm whether it is a real breach or
        # just one of his own apps / a known server (Rakesh, 2 Dec: "find the IP and app details... can't be sure
        # it is Network Doctor or another app"). The source IP, who it resolves to, the port, and which program
        # on the PC handled the attempt.
        detail = ""
        if ext:
            who = ip_identity(src)
            detail = "Source IP: %s" % src
            if g.get("port"):
                detail += ":%s" % g["port"]
            if who:
                detail += " (%s)" % who
            procs = sorted(p for p in g.get("procs", set()) if p)
            if procs:
                detail += ". Handled on the PC by: %s" % ", ".join(procs)
            detail += ". "
        fp = "%s|%s|%s" % (pc, acct, src)      # stable across scans - used to remember a cleared alert
        out.append((sev, f"{g['fails']} failed logins on {pc}: account '{acct}' {where}",
                    f"Last at {g['last']}. Someone is trying to guess the '{acct}' password, {how}. "
                    + detail
                    + evidence + (" " if evidence else "")
                    + advice
                    + "Seen by the agent reading Windows Event ID 4625.",
                    fp, g["fails"]))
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
