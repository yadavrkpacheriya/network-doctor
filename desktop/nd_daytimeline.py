"""Full-day productivity timeline for one PC (Rakesh, 11 Dec: make a full-day history - how much the PC was idle vs
working, which site/app ran and for how long, which was opened once then left idle vs used regularly, a productivity
split, with screenshots).

Pure: takes the activity rows the agent appends once a minute (activity-<PC>-<YYYYMMDD>.csv: epoch,state,idle_s,app,
title) plus the browser-history rows for the same day, and returns a plain dict the UI renders. Never raises.

Each row is one ~60-second sample, so a row ~= one minute of that state/app. We turn the samples into:
  - totals: active / idle / off minutes, first-seen and last-seen, a working% (active of the time the PC was on)
  - per app: active minutes, idle minutes, sessions (how many separate times it was in front), and a verdict
    "used regularly" vs "opened once then idle" vs "background"
  - productivity: work / personal / neutral minutes (via nd_usage categories, resolving the real site where a
    browser was in front using that day's history)
  - a compact hour-by-hour band for the timeline view
  - the screenshots taken that day (from the screennames/shot logs), each tied to its minute."""
import re
import time

try:
    import nd_usage as _US
except Exception:  # noqa: BLE001
    _US = None
try:
    import nd_names as _N
except Exception:  # noqa: BLE001
    _N = None

SAMPLE_MIN = 1.0            # one activity row ~= one minute
IDLE_GAP_MIN = 5           # >= this many idle minutes ends an app "session"

# process names that are background/system, never the user's focus - excluded from "which app was used"
_BG_APPS = {"", "idle", "system", "svchost", "dwm", "csrss", "wininit", "winlogon", "services", "lsass", "smss",
            "fontdrvhost", "sihost", "ctfmon", "runtimebroker", "searchhost", "searchapp", "startmenuexperiencehost",
            "shellexperiencehost", "textinputhost", "lockapp", "networkdoctor-agent", "conhost", "taskhostw",
            "applicationframehost", "dllhost", "backgroundtaskhost"}
_BROWSERS = {"chrome", "msedge", "edge", "firefox", "brave", "iexplore", "opera", "vivaldi", "chromium"}


def _num(v, d=0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return d


def parse_rows(csv_text):
    """activity CSV text -> list of {epoch,state,idle_s,app,title}, sorted by time. Tolerates a header line and
    stray/short lines."""
    out = []
    for ln in (csv_text or "").splitlines():
        ln = ln.strip()
        if not ln or ln.lower().startswith("epoch,"):
            continue
        parts = ln.split(",", 4)
        if len(parts) < 2:
            continue
        ep = _num(parts[0])
        if ep <= 0:
            continue
        out.append({"epoch": ep,
                    "state": (parts[1] if len(parts) > 1 else "").strip().lower() or "active",
                    "idle_s": int(_num(parts[2])) if len(parts) > 2 else 0,
                    "app": (parts[3] if len(parts) > 3 else "").strip(),
                    "title": (parts[4] if len(parts) > 4 else "").strip()})
    out.sort(key=lambda r: r["epoch"])
    return out


def _app_label(app, title, history, when):
    """What to show for this sample's foreground app. A browser in front is named by the REAL site (from its window
    title, else that day's history), not just 'chrome' - so the productivity split is by site, not by browser."""
    a = (app or "").strip()
    al = a.lower()
    if al in _BROWSERS:
        if _N is not None:
            r = _N.name_from_window_title(title) if title else None
            if not r and history is not None:
                r = _N.resolve_from_history(history, when)
            if r and r.get("app"):
                return r["app"], r.get("site", "")
        # fall back to a cleaned title head
        head = re.split(r"[\|\-–—:·]", (title or ""), 1)[0].strip()
        if head:
            return head, ""
        return a or "Browser", ""
    if al in _BG_APPS:
        return "", ""
    # a desktop app (tally, excel, winword...) - pretty-case the process name
    return _pretty_app(a), ""


def _pretty_app(name):
    n = (name or "").strip()
    known = {"tally": "Tally", "excel": "Excel", "winword": "Word", "powerpnt": "PowerPoint",
             "outlook": "Outlook", "wps": "WPS Office", "et": "WPS Spreadsheets", "wpp": "WPS Presentation",
             "notepad": "Notepad", "code": "VS Code", "mstsc": "Remote Desktop", "anydesk": "AnyDesk",
             "teamviewer": "TeamViewer", "ultraviewer": "UltraViewer", "explorer": "File Explorer"}
    return known.get(n.lower(), n[:1].upper() + n[1:] if n else n)


def _category(app, site):
    """work / personal / neutral for the productivity split, via nd_usage's catalog."""
    if _US is None:
        return "neutral"
    try:
        appname = (_US.app_of_name(site) if site else None) or app
        cat = _US.APP_INFO.get(appname)
        if cat:
            return (cat[0] or "neutral").lower()
        g = _US.classify(site or app) if hasattr(_US, "classify") else None
        return "neutral"
    except Exception:  # noqa: BLE001
        return "neutral"


def build(csv_text, history=None, screenshots=None, now=None):
    """The full-day report dict. screenshots: optional list of {epoch, app, title, shot}."""
    rows = parse_rows(csv_text)
    now = now or time.time()
    if not rows:
        return {"samples": 0, "active_min": 0, "idle_min": 0, "off_min": 0, "working_pct": 0,
                "first": "", "last": "", "apps": [], "productivity": {}, "timeline": [], "shots": []}

    active = idle = off = 0
    apps = {}            # label -> {"active":min,"idle":min,"site":s,"sessions":int,"last_gap":bool}
    prod = {"work": 0, "personal": 0, "neutral": 0}
    hourly = {}          # hour(0-23) -> {"active":min,"idle":min}
    last_app_label = None
    running_idle = 0

    for r in rows:
        st = r["state"]
        when = r["epoch"]
        hr = time.localtime(when).tm_hour
        hb = hourly.setdefault(hr, {"active": 0, "idle": 0})
        if st == "off":
            off += SAMPLE_MIN
            last_app_label = None
            running_idle = 0
            continue
        if st == "idle":
            idle += SAMPLE_MIN
            hb["idle"] += SAMPLE_MIN
            running_idle += SAMPLE_MIN
            # idle time is still attributed to the app left on screen (opened then left) - helps spot "open once"
            label, site = _app_label(r["app"], r["title"], history, when)
            if label:
                a = apps.setdefault(label, {"active": 0, "idle": 0, "site": site, "sessions": 0})
                a["idle"] += SAMPLE_MIN
                if site and not a["site"]:
                    a["site"] = site
            continue
        # active
        active += SAMPLE_MIN
        hb["active"] += SAMPLE_MIN
        label, site = _app_label(r["app"], r["title"], history, when)
        if label:
            a = apps.setdefault(label, {"active": 0, "idle": 0, "site": site, "sessions": 0})
            a["active"] += SAMPLE_MIN
            if site and not a["site"]:
                a["site"] = site
            # a new "session" of this app = focus returns after an idle gap or after being on another app
            if label != last_app_label or running_idle >= IDLE_GAP_MIN:
                a["sessions"] += 1
            prod[_category(label, site)] = prod.get(_category(label, site), 0) + SAMPLE_MIN
        last_app_label = label
        running_idle = 0

    on_min = active + idle
    working_pct = round(100 * active / on_min) if on_min else 0

    app_rows = []
    for label, a in apps.items():
        tot = a["active"] + a["idle"]
        if a["active"] >= 1:
            if a["sessions"] >= 3 and a["active"] >= 5:
                verdict = "used regularly"
            elif a["active"] <= 2 and a["idle"] >= 10:
                verdict = "opened once, then left idle"
            elif a["sessions"] <= 1:
                verdict = "opened once"
            else:
                verdict = "used"
        else:
            verdict = "left open in background"
        app_rows.append({"app": label, "site": a["site"], "active_min": int(a["active"]),
                         "idle_min": int(a["idle"]), "total_min": int(tot), "sessions": a["sessions"],
                         "verdict": verdict})
    app_rows.sort(key=lambda x: (-x["active_min"], -x["total_min"]))

    timeline = []
    for hr in range(min(hourly) if hourly else 0, (max(hourly) + 1) if hourly else 0):
        hb = hourly.get(hr, {"active": 0, "idle": 0})
        timeline.append({"hour": hr, "active_min": int(hb["active"]), "idle_min": int(hb["idle"])})

    shots = []
    for s in sorted(screenshots or [], key=lambda x: _num(x.get("epoch"))):
        ep = _num(s.get("epoch"))
        if ep <= 0:
            continue
        label, site = _app_label(s.get("app", ""), s.get("title", ""), history, ep)
        # Show the time FROM THE FILE NAME (shot-<PC>-YYYYMMDD-HHMMSS[-full].jpg), which is the PC's own local clock
        # at capture. The epoch column was written with Get-Date -UFormat %s, which is UTC on some PowerShell builds,
        # so the epoch-derived time was hours off the actual shot (Rakesh, 12 Dec: list said 11:41 but the file was
        # 06:23). The file name never lies, so prefer it; fall back to the epoch only if the name has no timestamp.
        at = time.strftime("%H:%M", time.localtime(ep))
        shot = s.get("shot", "")
        mt = re.search(r"-(\d{8})-(\d{6})", shot or "")
        if mt:
            hh, mm = mt.group(2)[0:2], mt.group(2)[2:4]
            at = "%s:%s" % (hh, mm)
        # Name the shot by what was on screen: the resolved site (e.g. docs.google.com -> Google Sheets) first, else
        # the app, else the window title - so a screenshot is findable later by the site/app it captured (Rakesh, 12 Dec).
        shot_name = site or label or s.get("app", "") or (s.get("title") or "").strip()
        shots.append({"at": at, "app": label or s.get("app", ""),
                      "site": site, "title": (s.get("title") or "").strip(),
                      "label": shot_name, "shot": shot})

    pw = round(100 * prod["work"] / active) if active else 0
    pp = round(100 * prod["personal"] / active) if active else 0
    pn = max(0, 100 - pw - pp)
    return {
        "samples": len(rows),
        "active_min": int(active), "idle_min": int(idle), "off_min": int(off),
        "on_min": int(on_min), "working_pct": working_pct,
        "first": time.strftime("%H:%M", time.localtime(rows[0]["epoch"])),
        "last": time.strftime("%H:%M", time.localtime(rows[-1]["epoch"])),
        "apps": app_rows,
        "productivity": {"work_min": int(prod["work"]), "personal_min": int(prod["personal"]),
                         "neutral_min": int(prod["neutral"]), "work_pct": pw, "personal_pct": pp, "neutral_pct": pn},
        "timeline": timeline,
        "shots": shots,
    }


def parse_screennames(csv_text):
    """screennames-<PC>.csv (epoch,app,title,shot) -> list of dicts, for build(screenshots=...)."""
    out = []
    for ln in (csv_text or "").splitlines():
        ln = ln.strip()
        if not ln or ln.lower().startswith("epoch,"):
            continue
        p = ln.split(",", 3)
        if len(p) < 4 or _num(p[0]) <= 0:
            continue
        out.append({"epoch": _num(p[0]), "app": p[1].strip(), "title": p[2].strip(), "shot": p[3].strip()})
    return out
