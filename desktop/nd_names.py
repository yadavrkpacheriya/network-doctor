"""Real-name resolver for usage data (Rakesh, 11 Dec: all real site/app names must show in usage; when the app is
confused about a site name it should use the PC's browser history, and if still unsure capture the screen and get
the real name).

The live monitor only ever sees an IP and, at best, a DNS name - which for a CDN/cloud address is a vague bucket
("CDN (various)", "Amazon cloud (AWS)", an IP, a shared Google/Meta front door). The PC agent already collects each
browser's history (url + title + time). This module cross-references the two: a visit in the history at (almost)
the same time as the traffic tells us the REAL site the user was on behind that CDN/IP.

Pure and dependency-light (only nd_usage for the domain helpers): takes plain rows, returns plain values, never
raises. The agent-side screen capture that resolves what even history can't is a separate, opt-in step; this module
only DECIDES when it is needed (needs_screen_capture) and NAMES the result (name_from_window_title)."""
import re
import time

try:
    import nd_usage as _US
except Exception:  # noqa: BLE001 - keep importable in isolation / tests
    _US = None

# how close (seconds) a history visit must be to the traffic to count as "the same activity". A page load and its
# CDN/analytics/background traffic all happen within a few minutes of the click, so a 3-minute window is safe and
# does not bleed into the next site the user opened.
WINDOW_S = 180

# names we treat as "confused / vague" - worth resolving from history. Mirrors nd_usage.VAGUE_APPS plus the shared
# front doors and bare IPs; kept here so the module stands alone if nd_usage changes.
_VAGUE = {
    "cdn (various)", "microsoft (other)", "amazon cloud (aws)", "google (service not known)", "google (other)",
    "apple / icloud", "other / unknown", "other", "hosting / rented server", "isp (direct)", "unnamed",
    "meta (facebook / instagram / whatsapp - name not known)", "google (shared address)", "meta (shared address)",
    "amazon web services (cloud)", "amazon cloudfront cdn", "cloudflare cdn", "akamai cdn", "fastly cdn",
    "microsoft cloud", "google server (service not named)",
}
_CDN_HINT = re.compile(r"cdn|cloud|akamai|cloudfront|fastly|amazonaws|edge|server|hosting|unnamed|various|"
                       r"not known|not named|unknown|aws|azure")
_IPV4 = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
_BROWSERS = {"chrome", "msedge", "edge", "firefox", "brave", "iexplore", "opera", "vivaldi"}


def is_vague(app, site=""):
    """True when the name shown for a bit of traffic is a vague bucket/IP/CDN rather than a real site or app - the
    case worth resolving from history (Rakesh: 'if it is confused about any site name')."""
    a = (app or "").strip()
    al = a.lower()
    s = (site or "").strip().lower()
    if not a and not s:
        return True
    # A KNOWN real app (in the catalog) or a real product-domain site is never vague, even if its name contains a
    # word like "Cloud" or "Backup" (Acronis Cloud Backup / acronis.com must stay as-is).
    if _US is not None:
        try:
            # a shared front door ("Google (shared address)") IS vague - we want the real app from history
            if a in _US._SHARED_NAMES:
                return True
            if a in _US.APP_INFO and a not in _US.VAGUE_APPS:
                return False
        except Exception:  # noqa: BLE001
            pass
    if _real_domain(s):
        return False
    if al in _VAGUE:
        return True
    if _IPV4.match(s) or _IPV4.match(al):
        return True
    # a site field that is a CDN/owner server name, not a real product domain, is vague
    if s and _CDN_HINT.search(s):
        return True
    # an app label that is itself a CDN/owner bucket (not a catalogued app) is vague
    if al and _CDN_HINT.search(al) and al in _VAGUE:
        return True
    if not s and not _real_domain(al) and (al in _VAGUE or _CDN_HINT.search(al)):
        return True
    return False


def _real_domain(s):
    """A plain product domain like 'acronis.com' (not an infra/CDN host, not a bare IP)."""
    s = (s or "")
    if not s or _IPV4.match(s) or s.replace(".", "").isdigit():
        return False
    if not re.search(r"[a-z]", s.lower()):
        return False
    if not _US:
        return bool(re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", s.lower()))
    try:
        return bool(_US._DOMAIN.fullmatch(s.lower())) and not _US._INFRA_SITE.search(s.lower())
    except Exception:  # noqa: BLE001
        return False


def _host_of(url):
    """'https://www.flipkart.com/cart?x=1' -> 'www.flipkart.com'."""
    u = (url or "").strip()
    m = re.match(r"[a-z]+://([^/\s:]+)", u, re.I)
    if m:
        return m.group(1).lower()
    # a bare host or host/path
    return re.split(r"[/\s:?]", u, 1)[0].lower()


def _site(host):
    if _US:
        try:
            return _US.site_of(host) or host
        except Exception:  # noqa: BLE001
            return host
    p = (host or "").split(".")
    return ".".join(p[-2:]) if len(p) >= 2 else host


def _app_of(host):
    if _US:
        try:
            return _US.app_of_name(host)
        except Exception:  # noqa: BLE001
            return None
    return None


def resolve_from_history(history, when, lan_ip=None, max_window=WINDOW_S):
    """Find the REAL site the user was on at time `when`, from this PC's browser history.

    history: iterable of rows with 'url' (or 'site'/'host'), optional 'title', and a visit time in 'last' (epoch
             seconds; the agent also sends Chrome's microsecond value, handled here), optional 'user'.
    when:    the traffic's epoch time to match around.
    Returns {"app", "site", "title", "source": "history", "confidence": 0..100} or None when nothing matches.

    The match is the history visit closest in time to `when`, within `max_window` seconds. Confidence is higher the
    closer the visit and the more times that site was visited (a one-off stray tab scores lower than the page the
    user sat on)."""
    if not history or not when:
        return None
    best = None
    best_dt = max_window + 1
    for r in history:
        try:
            t = _visit_epoch(r.get("last") or r.get("t") or r.get("time"))
        except Exception:  # noqa: BLE001
            t = 0
        if not t:
            continue
        dt = abs(t - when)
        if dt > max_window:
            continue
        host = _host_of(r.get("url") or r.get("site") or r.get("host") or "")
        if not host or _IPV4.match(host):
            continue
        # prefer the closest visit; break ties by visit count
        visits = int(r.get("visits") or 1)
        score = dt - min(visits, 10)        # more visits -> effectively closer
        if score < best_dt:
            best_dt = score
            best = (host, r.get("title") or "", dt, visits)
    if not best:
        return None
    host, title, dt, visits = best
    app = _app_of(host) or _site(host)
    conf = max(40, 100 - int(dt / max_window * 50) - (0 if visits > 2 else 15))
    return {"app": app, "site": _site(host), "title": _clean_title(title), "source": "history",
            "confidence": min(100, conf)}


def _visit_epoch(v):
    """Accept epoch seconds, ms, or Chrome's microseconds-since-1601 and return epoch seconds."""
    try:
        x = float(v)
    except (TypeError, ValueError):
        return 0
    if x <= 0:
        return 0
    # Chrome/WebKit time: microseconds since 1601-01-01 (11644473600 s before 1970). ~1.3e16 today.
    if x > 1e15:
        return (x / 1_000_000) - 11644473600
    if x > 1e12:          # milliseconds since 1970
        return x / 1000
    return x              # already epoch seconds


def _clean_title(title):
    """A browser tab title like 'Cart (3) - Flipkart.com - Google Chrome' -> 'Cart (3) - Flipkart.com'."""
    t = (title or "").strip()
    for tail in (" - Google Chrome", " - Microsoft\u200b Edge", " - Microsoft Edge", " and 1 more page - Personal",
                 " - Brave", " — Mozilla Firefox", " - Mozilla Firefox", " - Opera"):
        if t.endswith(tail):
            t = t[: -len(tail)]
    return t.strip(" -—")


def name_from_window_title(title):
    """Pull the real site/app out of a browser's FOREGROUND WINDOW TITLE (the screen-capture fallback: when history
    can't place the traffic, the agent sends the active tab's title and we read the site from it).

    'Flipkart.com: Online Shopping ... - Google Chrome' -> {"app": "Flipkart", "site": "flipkart.com"}.
    Returns {"app","site","title","source":"screen","confidence"} or None."""
    t = _clean_title(title)
    if not t:
        return None
    # a domain written in the title is the strongest tell
    m = re.search(r"\b([a-z0-9][a-z0-9-]*(?:\.[a-z0-9-]+)+)\b", t.lower())
    if m and _plausible_domain(m.group(1)):
        host = m.group(1)
        app = _app_of(host) or _site(host).split(".")[0].title()
        return {"app": app, "site": _site(host), "title": t, "source": "screen", "confidence": 80}
    # otherwise the leading words are usually the brand ("Flipkart: Online Shopping", "WhatsApp")
    head = re.split(r"[\|\-–—:·]", t, 1)[0].strip()
    if head and 2 <= len(head) <= 40:
        return {"app": head, "site": "", "title": t, "source": "screen", "confidence": 55}
    return None


def _plausible_domain(d):
    if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", d or ""):
        return False
    tld = d.rsplit(".", 1)[-1]
    return 2 <= len(tld) <= 8 and not tld.isdigit()


def needs_screen_capture(app, site, history, when, lan_ip=None):
    """Decide whether the app should ask the PC agent to capture the active tab's name. True only when:
      - the current name is vague (confused), AND
      - browser history did NOT resolve it (no visit near this time), AND
      - this looks like interactive browser traffic (so a screen name exists to read).
    Keeps the screen capture RARE and purposeful (never for background/system traffic). (Rakesh, 11 Dec.)"""
    if not is_vague(app, site):
        return False
    if resolve_from_history(history or [], when, lan_ip):
        return False
    return True


def best_name(app, site, history=None, when=None, lan_ip=None, window_title=None):
    """One call the UI/store uses: return the best (app, site, source) for a bit of traffic.
    Order: a name that is already real wins; else history; else the foreground window title (screen); else the
    original vague name unchanged. Never raises, never invents."""
    if not is_vague(app, site):
        return {"app": app, "site": site, "source": "known", "confidence": 100}
    if history is not None and when:
        r = resolve_from_history(history, when, lan_ip)
        if r:
            return r
    if window_title:
        r = name_from_window_title(window_title)
        if r:
            return r
    return {"app": app, "site": site, "source": "vague", "confidence": 0}
