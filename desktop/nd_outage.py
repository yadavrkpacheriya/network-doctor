# -*- coding: utf-8 -*-
""""Is it down for everyone, or just us?" - for when Outlook/Teams/some site stops working and you need
to know in 10 seconds whether it's your network's problem or Microsoft's before you start troubleshooting
the wrong thing.

Two independent signals, shown together:
1. nd_net.web_check()'s staged DNS -> Connect -> TLS -> HTTP probe (already built for the "Web check"
   tool) - which stage it gets stuck on IS the diagnosis (see verdict()). No API key, no third party,
   works for any hostname.
2. For services that publish a public status page in the common Atlassian Statuspage format (no login
   needed), the official status too. Most big providers with ANY public status page use this exact JSON
   shape - GitHub, Cloudflare, Slack, Zoom, Dropbox, Atlassian, OpenAI, Discord... Microsoft 365/Outlook
   does NOT publish an unauthenticated one (their status page needs a work/school sign-in), so Microsoft
   services fall back to signal #1 alone plus a link to check manually - never a guessed/fabricated
   "Microsoft says..." line.
"""
import ipaddress
import json
import re
import socket
import time
from concurrent.futures import ThreadPoolExecutor

import nd_net as NT

STATUSPAGE_PRESETS = {
    # display name -> (hostname to probe, statuspage.io-format status JSON URL or None)
    "GitHub": ("github.com", "https://www.githubstatus.com/api/v2/status.json"),
    "Cloudflare": ("cloudflare.com", "https://www.cloudflarestatus.com/api/v2/status.json"),
    "Slack": ("slack.com", "https://status.slack.com/api/v2.0.0/current"),
    "Zoom": ("zoom.us", "https://status.zoom.us/api/v2/status.json"),
    "Dropbox": ("dropbox.com", "https://status.dropbox.com/api/v2/status.json"),
    "Atlassian (Jira/Confluence)": ("atlassian.com", "https://status.atlassian.com/api/v2/status.json"),
    "OpenAI": ("openai.com", "https://status.openai.com/api/v2/status.json"),
    "Discord": ("discord.com", "https://discordstatus.com/api/v2/status.json"),
    # No public, unauthenticated status API exists for these - Microsoft's requires a work/school sign-in.
    # Probed with signal #1 only; the manual link is shown instead of a status line.
    "Microsoft 365 / Outlook": ("outlook.office.com", None),
    "Google Workspace / Gmail": ("www.google.com", None),
    "WhatsApp": ("web.whatsapp.com", None),
}

MANUAL_STATUS_LINKS = {
    "Microsoft 365 / Outlook": "https://portal.office.com/servicestatus (sign in) or https://downdetector.com/status/microsoft365/",
    "Google Workspace / Gmail": "https://www.google.com/appsstatus/dashboard/ or https://downdetector.com/status/google/",
    "WhatsApp": "https://downdetector.com/status/whatsapp/",
}


def verdict(rows):
    """rows: the (label, value, sev) list nd_net.web_check() returns. Which STAGE it got stuck on is
    the diagnosis: the closer the connection got before failing, the more it points at the remote
    service rather than this network. Returns (level, message)."""
    by_label = {}
    for label, val, sev in rows:
        if label not in by_label:  # first occurrence of each stage
            by_label[label] = (val, sev)

    if by_label.get("DNS", ("", ""))[1] == "critical":
        return ("critical", "Could not even resolve the name to an address - this points at THIS "
                             "network (DNS server down, DNS filter blocking it, or no internet at all), "
                             "not at the service itself.")
    if by_label.get("Connect", ("", ""))[1] == "critical":
        return ("critical", "The name resolved fine, but nothing answered on that port - either this "
                             "network/firewall is blocking it, or the service's servers are completely "
                             "unreachable right now. Check the official status page below to tell which.")
    if by_label.get("TLS", ("", ""))[1] == "critical":
        return ("warn", "Got a network connection but the secure handshake failed outright - unusual; "
                        "often a proxy, antivirus, or DNS filter on this network intercepting the "
                        "connection, rather than the service being down.")
    http = by_label.get("HTTP")
    if http and http[1] == "critical":
        return ("critical", "Reached the server and completed the secure handshake, but it never "
                             "answered the actual request - this is the strongest local signal that the "
                             "SERVICE has a problem right now, not this network (a blocked/firewalled "
                             "site almost never gets this far).")
    if http and http[1] == "warning":
        import re
        m = re.search(r"\b(\d{3})\b", http[0])
        code = int(m.group(1)) if m else None
        if code and code >= 500:
            return ("critical", f"The server answered with an error (HTTP {code}) - it's reporting "
                                 f"trouble itself. This is the service's problem, not this network's.")
        return ("warn", f"Reached the server (HTTP {code or '?'}) but with an unusual response - worth "
                        f"a second look, though this network clearly isn't blocking it.")
    return ("ok", "Answered normally - no outage detected from here.")


def official_status(name):
    """For the presets with a public statuspage.io-format JSON endpoint: {"available": True,
    "indicator": "none"/"minor"/"major"/"critical", "description": "..."}. For the rest (no public,
    unauthenticated status API exists - e.g. Microsoft 365), {"available": False, "manual_link": "..."}.
    Never fabricates a status for a service that doesn't publish one."""
    preset = STATUSPAGE_PRESETS.get(name)
    if not preset:
        return {"available": False, "manual_link": ""}
    _, url = preset
    if not url:
        return {"available": False, "manual_link": MANUAL_STATUS_LINKS.get(name, "")}
    try:
        j = json.loads(NT._get(url, timeout=6))
        st = j.get("status", {})
        return {"available": True, "indicator": st.get("indicator", "unknown"),
                "description": st.get("description", "")}
    except Exception as e:
        return {"available": False, "manual_link": MANUAL_STATUS_LINKS.get(name, ""), "error": str(e)}


def check(name_or_host):
    """One call for the UI: resolves a preset name to its host if it is one, runs web_check()+verdict(),
    and attaches official_status() when a preset matches. Works for any arbitrary hostname too -
    official_status() is just skipped for those."""
    preset = STATUSPAGE_PRESETS.get(name_or_host)
    host = preset[0] if preset else name_or_host
    rows = NT.web_check(host)
    level, msg = verdict(rows)
    out = {"host": host, "rows": rows, "level": level, "message": msg}
    if preset:
        out["official"] = official_status(name_or_host)
    return out


# ==========================================================================
# Background outage watch (Rakesh, 14 Dec: "whatsapp outage today but it did not notify at morning").
# Everything above only ran when someone opened Tools > Web check and pressed the button - nothing watched
# the big services on its own, so an outage was never raised as an alert or pushed to the phone. This is the
# light periodic watch the app now runs (NetworkDoctor._svc_watch_tick): a handful of tiny reachability
# probes per service every few minutes, compared ACROSS services so "our internet is down" (everything
# fails) is never reported as "WhatsApp is down" (only that one fails while the rest work).
# ==========================================================================

# name -> its real endpoints, as (host, mode). mode: "http" = full staged web_check (a 5xx or no answer after
# the handshake counts as a failure), "tls" = DNS + connect + secure handshake only (servers that are not web
# pages), "tcp" = DNS + connect only (WhatsApp's chat server speaks its own protocol on 443, not TLS). Three
# per service; a service is DOWN only when most of them fail, so one flaky edge server never raises an alarm.
WATCH_SERVICES = {
    "WhatsApp": [("g.whatsapp.net", "tcp"), ("mmg.whatsapp.net", "tls"), ("web.whatsapp.com", "http")],
    "Google / Gmail": [("mail.google.com", "http"), ("www.google.com", "http"), ("accounts.google.com", "http")],
    "YouTube": [("www.youtube.com", "http"), ("i.ytimg.com", "tls"), ("youtubei.googleapis.com", "tls")],
    "Microsoft 365 / Teams / Outlook": [("outlook.office.com", "http"), ("teams.microsoft.com", "http"),
                                        ("login.microsoftonline.com", "http")],
    "Cloudflare": [("www.cloudflare.com", "http"), ("one.one.one.one", "http"), ("cdnjs.cloudflare.com", "tls")],
    "Instagram / Facebook": [("www.instagram.com", "http"), ("www.facebook.com", "http"),
                             ("static.xx.fbcdn.net", "tls")],
}
WATCH_INTERVAL = 180        # seconds between rounds when all is well (~18 tiny requests per round)
WATCH_RECHECK = 60          # sooner while a failure is waiting to be confirmed, so the alert is not delayed
CONFIRM_ROUNDS = 2          # consecutive failed rounds before "down" is raised (no alarm on one blip)
PROBE_TIMEOUT = 5


def _blocked_ip(ip):
    """A DNS block (router static entry / filter) answers with 0.0.0.0, 127.x or a LAN address - that is the
    office blocking the site on purpose, not the service being down."""
    try:
        a = ipaddress.ip_address(ip)
        return a.is_unspecified or a.is_loopback or a.is_private or a.is_link_local
    except ValueError:
        return False


def classify(rows, mode="http"):
    """web_check() rows -> "ok" / "fail" / "blocked" plus a short reason. Only the stages `mode` needs count:
    a 4xx/redirect still proves the service answered; an untrusted certificate (sev warning) is an
    interceptor on this side, not an outage."""
    by = {}
    for label, val, sev in rows:
        by.setdefault(label, (val, sev))
    dns = by.get("DNS")
    if not dns or dns[1] == "critical":
        return "fail", "name not found (DNS)"
    m = re.search(r"->\s*(\S+)", dns[0] or "")
    if m and _blocked_ip(m.group(1)):
        return "blocked", "blocked by this office's DNS"
    if by.get("Connect", ("", ""))[1] == "critical":
        return "fail", "no connection"
    if mode == "tcp":
        return "ok", ""
    if by.get("TLS", ("", ""))[1] == "critical":
        return "fail", "secure handshake failed"
    if mode == "tls":
        return "ok", ""
    http = by.get("HTTP")
    if not http:
        return "fail", "no answer"
    if http[1] == "critical":
        return "fail", "no answer after connecting"
    m = re.search(r"HTTP/\S+\s+(\d{3})", http[0] or "")
    if m and int(m.group(1)) >= 500:
        return "fail", f"server error HTTP {m.group(1)}"
    return "ok", ""


def _tcp_rows(host, timeout):
    """Connect-only probe (no data sent) in web_check()'s row format, for servers that are not HTTPS."""
    try:
        ip = NT.resolve(host)
    except Exception as e:  # noqa: BLE001
        return [("DNS", f"'{host}' not found: {e}", "critical")]
    rows = [("DNS", f"{host} -> {ip}", "ok")]
    try:
        socket.create_connection((ip, 443), timeout=timeout).close()
        rows.append(("Connect", "TCP 443 open", "ok"))
    except Exception as e:  # noqa: BLE001
        rows.append(("Connect", f"port 443 closed / blocked: {e}", "critical"))
    return rows


def probe(host, mode="http", timeout=PROBE_TIMEOUT):
    """One endpoint: ("ok"|"fail"|"blocked", reason). Never raises."""
    try:
        rows = _tcp_rows(host, timeout) if mode == "tcp" else NT.web_check("https://" + host, timeout=timeout)
    except Exception as e:  # noqa: BLE001
        return "fail", str(e)[:80]
    return classify(rows, mode)


def _skipped(host, skip_domains):
    h = host.lower()
    return any(h == d or h.endswith("." + d) for d in (skip_domains or ()))


def check_services(services=None, probe_fn=None, skip_domains=(), workers=4):
    """One round over every watched service. Returns {name: {"status": "ok"|"down"|"blocked", "detail": str,
    "failed": n, "total": n}}. A service the office blocks on purpose (its domain is in the router's block list,
    or DNS answers with a local address) is "blocked" and never alerted. Few parallel workers, short timeouts."""
    services = WATCH_SERVICES if services is None else services
    probe_fn = probe_fn or probe
    jobs = [(name, host, mode) for name, eps in services.items() for host, mode in eps
            if not _skipped(host, skip_domains)]
    with ThreadPoolExecutor(max_workers=max(1, workers)) as ex:
        got = list(ex.map(lambda j: (j, probe_fn(j[1], j[2])), jobs))
    out = {}
    for name, eps in services.items():
        mine = [(j[1], r) for j, r in got if j[0] == name]
        if len(mine) < len(eps) or any(r[0] == "blocked" for _h, r in mine):
            out[name] = {"status": "blocked", "detail": "blocked in this office", "failed": 0, "total": len(eps)}
            continue
        bad = [(h, r[1]) for h, r in mine if r[0] == "fail"]
        down = len(bad) * 2 > len(mine)          # most of its endpoints fail
        out[name] = {"status": "down" if down else "ok", "failed": len(bad), "total": len(mine),
                     "detail": "; ".join(f"{h}: {why}" for h, why in bad)}
    return out


def internet_problem(results):
    """True when half or more of the watched services fail at once: that is THIS office's internet/DNS, not
    the services - the existing internet-down alerts cover it, and per-service alerts would be false."""
    judged = [r for r in results.values() if r["status"] in ("ok", "down")]
    if not judged:
        return False
    down = sum(1 for r in judged if r["status"] == "down")
    return len(judged) >= 2 and down * 2 >= len(judged)


class ServiceWatch:
    """Turns rounds of check_services() into events: a service is DOWN after CONFIRM_ROUNDS failed rounds in a
    row, raised once (not every round), and BACK UP the first round it answers again. The down set is saved
    (to_dict/from_dict) so the hourly self-update restart neither repeats an alert nor loses the "back up"."""

    def __init__(self, confirm=CONFIRM_ROUNDS, state=None):
        self.confirm = confirm
        self.streak = {}
        self.down = {}            # name -> since (epoch)
        self.local = False
        if state:
            self.from_dict(state)

    def to_dict(self):
        return {"down": dict(self.down), "streak": dict(self.streak)}

    def from_dict(self, d, now=None):
        now = time.time() if now is None else now
        self.down = {k: float(v) for k, v in (d.get("down") or {}).items()
                     if isinstance(v, (int, float)) and now - float(v) < 2 * 86400}
        self.streak = {k: int(v) for k, v in (d.get("streak") or {}).items() if isinstance(v, int)}

    def update(self, results, now=None):
        """Feed one round. Returns {"new_down": [names], "recovered": [(name, since)], "down": [names],
        "local": bool}."""
        now = time.time() if now is None else now
        ev = {"new_down": [], "recovered": [], "down": [], "local": False}
        if internet_problem(results):
            # Our side is broken: this round says nothing about the services - keep every count as it was.
            self.local = ev["local"] = True
            ev["down"] = sorted(self.down)
            return ev
        self.local = False
        for name, r in results.items():
            st = r.get("status")
            if st == "down":
                self.streak[name] = self.streak.get(name, 0) + 1
                if self.streak[name] >= self.confirm and name not in self.down:
                    self.down[name] = now
                    ev["new_down"].append(name)
            else:
                self.streak.pop(name, None)
                if name in self.down:                # answering again (or now blocked on purpose)
                    ev["recovered"].append((name, self.down.pop(name)))
        ev["down"] = sorted(self.down)
        return ev

    def next_interval(self):
        return WATCH_RECHECK if (self.local or any(v > 0 for v in self.streak.values())) else WATCH_INTERVAL


def _ago(secs):
    m = int(max(0, secs) // 60)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def down_alert(ev, results):
    """(push title, alert text) for newly-down services - ONE merged message listing everything down now."""
    names = ev["down"]
    title = (names[0] + " is down") if len(names) == 1 else ("%d services down: %s" % (len(names), ", ".join(names)))
    detail = "; ".join(f"{n} ({results[n]['detail']})" for n in names if n in results and results[n].get("detail"))
    text = ("Service outage: %s not reachable from the office while other internet services work - an outage on "
            "the service's side, not this network%s" % (", ".join(names), (". " + detail) if detail else ""))
    return title, text


def up_message(ev, now=None):
    """(push title, text) for services that answer again."""
    now = time.time() if now is None else now
    parts = [f"{n} (down {_ago(now - since)})" for n, since in ev["recovered"]]
    names = [n for n, _s in ev["recovered"]]
    title = (names[0] + " is back up") if len(names) == 1 else ("Back up: " + ", ".join(names))
    return title, "Back up: " + ", ".join(parts) + " - reachable from the office again."


def blocked_domains(blocked_sites):
    """The domains the office blocks on the router on purpose (settings "blocked_sites", as saved by Tools >
    Block websites / the phone), so a blocked service is never reported as down. () when nothing is blocked."""
    bs = blocked_sites or {}
    if not (bs.get("groups") or bs.get("apps") or bs.get("sites")):
        return ()
    try:
        import nd_tools as T
        return tuple(T.site_plan(bs.get("groups") or [], list(bs.get("sites") or []),
                                 keep_whatsapp=bs.get("keep_whatsapp"), apps=bs.get("apps") or [])["all"])
    except Exception:  # noqa: BLE001 - an odd saved value must not stop the watch
        return ()
