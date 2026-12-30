# -*- coding: utf-8 -*-
"""
Network Doctor - phone link (PC viewer).

The PC app offers a small JSON API on the office LAN so the Network Doctor phone app can show the
PC's devices, problems, live monitor, top bandwidth users and root-cause findings.

  * Off by default; switched on in the Setup tab.
  * LAN only: requests from internet (public) addresses are refused.
  * Pairing: the phone sends the 6-digit code shown on the PC and receives a long random token.
    5 wrong codes lock pairing for 5 minutes. Paired phones can be removed in the Setup tab.
  * Discovery: the phone broadcasts "NETWORK-DOCTOR-DISCOVER" on UDP 8788; the PC answers.

Endpoints (port 8787):
  GET  /api/hello                  -> app name, version, PC name (no token needed)
  POST /api/pair   {"code","phone"}-> {"token"}
  GET  /api/state                  -> full snapshot           (header X-ND-Token)
  POST /api/scan                   -> starts a scan on the PC (header X-ND-Token)
  POST /api/action {"action","args"} -> runs an action on the PC (tag, bind, block, fix an alert, ping, slow-site
                                     check, router command...) and answers {"ok","message"} or {"job": id}
                                     (poll with action "job"; header X-ND-Token)
  POST /api/report                 -> a PC fix script reports its name / MACs (header X-ND-Report)
  POST /api/agent?name=&offset=&replace= -> a PC agent delivers one piece of one of its report files (LAN only,
                                     header X-ND-Report; rules in nd_agentdrop.py). Answers {"size"}.
  POST /api/telemetry {"install_id","kind","version","platform","counts","crashes"} -> an opted-in install
                                     (desktop or phone, anywhere - this is the only endpoint a remote,
                                     off-LAN caller can reach without first pairing or signing in) reports
                                     anonymous feature-use counts and sanitised crash details. No sign-in
                                     needed, but still only reachable when this PC has Remote access turned
                                     on (same gate as everything else off-LAN); 1 report/minute per source,
                                     16 KB max, newest 2000 kept (nd_telemetry.py is the sending side).
"""

import hmac
import ipaddress
import json
import secrets
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HTTP_PORT = 8787
DISCOVERY_PORT = 8788
DISCOVER_MSG = b"NETWORK-DOCTOR-DISCOVER"
API_VERSION = 3  # 3: accounts (sign-in), audit, auto-defense, remote


def _lan_only(ip):
    try:
        a = ipaddress.ip_address(ip)
        return a.is_private or a.is_loopback or a.is_link_local
    except ValueError:
        return False


def foreign_lan(ip, office_net):
    """True when a phone/PC reaching us over the LAN is on a DIFFERENT private network than the office.

    Rakesh, 19 Dec: his phone on the office Wi-Fi had 172.16.0.2 / 255.255.0.0 while the office is
    192.168.0.0/24. A device cannot get that from the office router - something else on the Wi-Fi is handing out
    addresses of its own (an access point left in "router" mode is the usual cause, a spare/4G router the other).
    Nothing on the phone shows this, and a scan of the office range can never see it either, so the one place it
    becomes visible is here: the address a LAN client actually arrives from."""
    try:
        a = ipaddress.ip_address(ip)
        if a.is_loopback or a.is_link_local or not a.is_private:
            return False
        return a not in ipaddress.ip_network(office_net, strict=False)
    except ValueError:
        return False


class ShareServer:
    """snapshot_fn() -> dict (built on demand); command_fn(name) -> str; store = dict persisted by save_fn()."""

    def __init__(self, app_name, version, snapshot_fn, command_fn, store, save_fn, report_fn=None, auth=None,
                 agent_fn=None, want_fn=None, rd=None, shot_fn=None, shot_latest_fn=None,
                 shot_list_fn=None, shot_byname_fn=None):
        self.agent_fn = agent_fn        # (name, offset, replace, body) -> (status, answer); None = not offered
        self.want_fn = want_fn          # (pc, what) -> token-or-None; queued agent jobs over the LAN port
        self.shot_fn = shot_fn          # (dev, jpeg_bytes) -> None; saves a phone screen check into the reports folder
        self.shot_latest_fn = shot_latest_fn  # (dev) -> absolute path of the newest shot, or None
        self.shot_list_fn = shot_list_fn      # (dev) -> [{name, at}] recent shots, newest first
        self.shot_byname_fn = shot_byname_fn  # (dev, name) -> absolute path of that shot, or None (traversal-safe)
        self.rd = rd                    # nd_remotedesktop.RemoteDesktop; None = remote desktop not offered
        self.app_name, self.version = app_name, version
        self.snapshot_fn, self.command_fn = snapshot_fn, command_fn
        self.auth = auth  # nd_auth.Accounts (Pro): sign-in + per-action roles. None = no accounts (old behaviour)
        self.store, self.save_fn = store, save_fn
        self.store.setdefault("phones", {})  # token -> {"name":..., "paired":...}
        if not self.store.get("report_key"):  # only lets the PC fix script report; it can read nothing
            self.store["report_key"] = secrets.token_urlsafe(18)
        self.report_fn = report_fn
        self.store.setdefault("telemetry_in", [])  # received usage/crash reports (nd_telemetry.py senders)
        self._telem_last = {}  # source ip -> time of its last accepted report (rate limit)
        self.pairing_enabled = True  # False when only PC reports are accepted (phone link switched off)
        self.code = self.new_code()
        self.fails = 0
        self.locked_until = 0
        self.lock = threading.Lock()
        self.httpd = None
        self.udp = None
        self.error = None
        self.last_client = None
        self._cache = (0, None)

    @staticmethod
    def new_code():
        return f"{secrets.randbelow(1000000):06d}"

    # ---- life cycle
    def start(self):
        self.error = None
        try:
            server = self

            class Handler(BaseHTTPRequestHandler):
                def log_message(self, *a):
                    pass

                def do_GET(self):
                    server._handle(self, "GET")

                def do_POST(self):
                    server._handle(self, "POST")

            self.httpd = ThreadingHTTPServer(("0.0.0.0", HTTP_PORT), Handler)
            self.httpd.daemon_threads = True
            threading.Thread(target=self.httpd.serve_forever, daemon=True, name="share-http").start()
        except Exception as e:
            self.httpd = None
            self.error = f"TCP {HTTP_PORT} is busy or blocked ({e})"
            return False
        try:
            self.udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            self.udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            self.udp.bind(("0.0.0.0", DISCOVERY_PORT))
            self.udp.settimeout(1)
            threading.Thread(target=self._discovery, daemon=True, name="share-udp").start()
        except Exception as e:
            self.udp = None
            self.error = f"discovery port UDP {DISCOVERY_PORT} unavailable ({e}) - phones can still connect by IP"
        return True

    def stop(self):
        if self.httpd:
            try:
                self.httpd.shutdown()
                self.httpd.server_close()
            except Exception:
                pass
            self.httpd = None
        if self.udp:
            try:
                self.udp.close()
            except Exception:
                pass
            self.udp = None

    @property
    def running(self):
        return self.httpd is not None

    def _discovery(self):
        sock = self.udp
        while sock is not None and self.udp is sock:
            try:
                data, addr = sock.recvfrom(512)
            except socket.timeout:
                continue
            except Exception:
                break
            if data.strip() == DISCOVER_MSG and _lan_only(addr[0]):
                reply = json.dumps({"app": "network-doctor", "name": socket.gethostname(), "port": HTTP_PORT,
                                    "version": self.version, "api": API_VERSION}).encode()
                try:
                    sock.sendto(reply, addr)
                except Exception:
                    pass

    def note_lan_client(self, ip):
        """Remember the addresses phones/PCs reach us on over the LAN, so the app can spot one that is not on the
        office network at all (see foreign_lan). Keeps the newest few; never raises."""
        try:
            seen = getattr(self, "lan_clients", None)
            if seen is None:
                seen = self.lan_clients = {}
            seen[str(ip)] = time.time()
            if len(seen) > 64:
                for old in sorted(seen, key=seen.get)[:32]:
                    seen.pop(old, None)
        except Exception:  # noqa: BLE001 - book-keeping must never break a request
            pass

    # ---- request handling
    @staticmethod
    def _drain(h, limit=1024 * 1024):
        """Read (and drop) an unread request body before refusing it. Closing a socket that still holds unread
        data makes Windows reset the connection, so the sender sees a connection error instead of the refusal
        (WinError 10053 in CI, 12 + 14 Dec). Bodies over `limit` are not read; those senders get the reset."""
        try:
            n = int(h.headers.get("Content-Length", "0") or 0)
        except (TypeError, ValueError):
            return
        if 0 < n <= limit:
            try:
                h.rfile.read(n)
            except Exception:  # noqa: BLE001
                pass

    def _send(self, h, code, obj, etag=None):
        body = json.dumps(obj, default=str).encode("utf-8")
        # 9.138 (Rakesh, 26 Dec 09:29: "add and test all those for network doctor app and agents" -
        # from the Make-it-fast reel: HTTP compression). Shrink /api/state and other big JSON by
        # ~80% when the client advertises Accept-Encoding: gzip (mobile app, agent, Chrome). ~10 KB
        # snapshot per poll * dozens of PCs * poll-every-5s = real bandwidth savings on a slow LAN.
        enc = (h.headers.get("Accept-Encoding") or "").lower()
        hdrs = []
        if "gzip" in enc and len(body) > 512:
            import gzip as _gz
            body = _gz.compress(body, compresslevel=6)
            hdrs.append(("Content-Encoding", "gzip"))
        h.send_response(code)
        h.send_header("Content-Type", "application/json; charset=utf-8")
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", "no-cache" if etag else "no-store")
        h.send_header("Vary", "Accept-Encoding")
        if etag:
            h.send_header("ETag", etag)
        for k, v in hdrs:
            h.send_header(k, v)
        h.end_headers()
        h.wfile.write(body)

    def _send_file(self, h, filename, text, ctype):
        """Stream `text` as a downloadable file (Content-Disposition attachment) - used for the setup .cmd."""
        body = text.encode("utf-8")
        h.send_response(200)
        h.send_header("Content-Type", ctype)
        h.send_header("Content-Disposition", 'attachment; filename="%s"' % filename)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        h.wfile.write(body)

    def _authorised(self, h):
        tok = h.headers.get("X-ND-Token", "")
        with self.lock:
            for known in list(self.store["phones"]):
                if tok and hmac.compare_digest(tok, known):
                    self.store["phones"][known]["last_seen"] = time.strftime("%Y-%m-%d %H:%M")
                    return True
        return False

    def _handle(self, h, method):
        client = h.client_address[0]
        path = h.path.split("?")[0]
        # Owner activation (/api/pro_login) is allowed BEFORE the remote-access gate - that's the whole point: the
        # owner signs in with his email + activation secret to TURN ON Pro (which enables remote access). It only
        # succeeds with the correct owner secret, so it's safe to accept pre-auth from anywhere.
        if path == "/api/pro_login" and method == "POST":
            try:
                n = int(h.headers.get("Content-Length", "0"))
                req = json.loads(h.rfile.read(min(n, 8192)).decode("utf-8") or "{}")
            except Exception:
                return self._send(h, 400, {"error": "bad request"})
            with self.lock:                 # reachable before any sign-in, so wrong guesses are slowed down
                now = time.time()
                if now < getattr(self, "_pro_lock", 0):
                    return self._send(h, 429, {"ok": False, "message": "Too many wrong tries - wait a minute."})
            res = self.command_fn("pro_login", {"email": str(req.get("email", "")),
                                                "secret": str(req.get("secret", "")), "_ip": client})
            with self.lock:
                if res.get("ok"):
                    self._pro_fails = 0
                else:
                    self._pro_fails = getattr(self, "_pro_fails", 0) + 1
                    if self._pro_fails >= 5:
                        self._pro_lock, self._pro_fails = time.time() + 60, 0
            return self._send(h, 200 if res.get("ok") else 403, res)
        # The LAN and loopback (a tunnel such as Cloudflare / Tailscale terminates on localhost) are always fine.
        # A real public client is accepted only when the owner turned on remote access AND accounts are set up,
        # so an outside connection can do nothing until it signs in.
        if not _lan_only(client):
            if not (getattr(self, "remote_enabled", False) and self.auth and self.auth.has_users()):
                return self._send(h, 403, {"error": "remote access is off on this PC"})
        else:
            self.note_lan_client(client)
        try:
            if path == "/api/hello" and method == "GET":
                # Include the PC's CURRENT remote address so a phone on the LAN refreshes it and keeps working from
                # outside even after the tunnel URL changed on a restart (Rakesh, 17 Dec: remote works on Wi-Fi, not
                # outside - the saved address had gone stale). remote_enabled tells the phone if remote is actually on.
                return self._send(h, 200, {"app": "network-doctor", "name": socket.gethostname(),
                                           "version": self.version, "api": API_VERSION,
                                           "remote": getattr(self, "remote_addr", "") or "",
                                           "remote_on": bool(getattr(self, "remote_enabled", False))})
            if path == "/api/pair" and method == "POST":
                if not self.pairing_enabled:
                    return self._send(h, 403, {"error": "the phone link is switched off on the PC"})
                return self._pair(h, client)
            if path == "/api/report" and method == "POST":
                return self._report(h, client)
            if path == "/api/agent" and method == "POST":
                return self._agent(h, client)
            if path == "/api/phone-policy" and method == "GET":
                return self._phone_policy_get(h)
            if path == "/api/phone-policy" and method == "POST":
                return self._phone_policy_set(h, client)
            if path == "/api/phone-shot" and method == "POST":
                return self._phone_shot_post(h, client)
            if path == "/api/phone-shot" and method == "GET":
                return self._phone_shot_get(h)
            if path == "/api/phone-cmd" and method == "GET":
                return self._phone_cmd_get(h)
            if path == "/api/phone-cmd" and method == "POST":
                return self._phone_cmd_post(h, client)
            if path == "/api/agent-dist" and method == "GET":
                return self._agent_dist(h, client)
            if path == "/api/agent-want" and method == "GET":
                return self._agent_want(h, client)
            if path == "/api/telemetry" and method == "POST":
                return self._telemetry(h, client)
            if path == "/api/phone/heartbeat" and method == "POST":
                # phone-agent 1.19.0 (Rakesh, 29 Dec 11:46): Kotlin-only heartbeat when Flutter is
                # killed by the OS. Carries device state + notification deltas. Routed to the same
                # phone_report handler so it lands in the existing report pipeline.
                return self._phone_heartbeat(h, client)
            if path == "/api/pd-scan" and method == "POST":
                # 9.166 (Rakesh, 29 Dec 12:57): agent uploads a pd-scan.json listing where PAN /
                # Aadhaar / phone-number patterns appear on this PC. File paths only, no contents.
                return self._pd_scan(h, client)
            # 9.183 (Rakesh, 31 Dec 04:06) phone-agent 1.21.0 Bundle A phone-side.
            if path == "/api/family-installed-apps" and method == "POST":
                return self._family_installed_apps(h, client)
            if path == "/api/family-unlock-request" and method == "POST":
                return self._family_unlock_request(h, client)
            if path == "/api/family-social-alert" and method == "POST":
                return self._family_social_alert(h, client)
            if path.startswith("/api/rd/") and self.rd is not None:
                return self._rd_agent(h, path, method, client)
            if path == "/api/setup-cmd" and method == "GET" and _lan_only(client):
                # Bootstrap: a fresh PC on the LAN (no agent yet, so not paired) must be able to pull the 1-file
                # agent setup to install itself. LAN-only. It installs the agent pointed at THIS app - it carries
                # no account secret a LAN device couldn't otherwise obtain, and standalone PCs (no domain/share)
                # have no other way in (Rakesh, 2 Dec: PCs are individual, not on a domain or workgroup).
                res = self.command_fn("setup_cmd", {"_auth": "", "_ip": client, "_lan": True})
                if not isinstance(res, dict) or not res.get("ok"):
                    return self._send(h, 500, res if isinstance(res, dict) else {"error": "build failed"})
                return self._send_file(h, res.get("filename", "Setup-NetworkDoctor.cmd"),
                                       res.get("text", ""), "application/octet-stream")
            if not self._authorised(h):
                return self._send(h, 401, {"error": "not paired"})
            self.last_client = (client, time.time())
            if path in ("/api/login", "/api/logout") and method == "POST":
                return self._auth_ep(h, path, client)
            # A remote (off-LAN) client must sign in before anything, even viewing. On the LAN a paired phone can
            # always view the network; individual actions are still role-checked in the command handler (may()),
            # so turning on Pro accounts no longer locks the phone out of viewing (it would 401 as "not paired").
            if not _lan_only(client) and self.auth and self.auth.has_users() \
                    and not self.auth.who(h.headers.get("X-ND-User", "")):
                return self._send(h, 401, {"error": "please sign in", "login": True})
            if path == "/api/state" and method == "GET":
                now = time.time()
                t, snap = self._cache
                if snap is None or now - t > 3:  # several phones refreshing share one snapshot
                    snap = self.snapshot_fn()
                    snap["api"] = API_VERSION
                    self._cache = (now, snap)
                # Advertise the PC's current remote address in every state reply, so a phone on the LAN keeps its saved
                # remote address current and still reaches the PC from outside after a tunnel-URL change (Rakesh, 17 Dec).
                snap["remote"] = getattr(self, "remote_addr", "") or ""
                snap["remote_on"] = bool(getattr(self, "remote_enabled", False))
                # 9.138 (Make-it-fast: browser caching): ETag on /api/state. Mobile polls every few
                # seconds; most polls show no change. 304 Not Modified sends zero body - saves ~95%
                # of the polling bandwidth and the client just keeps showing what it has.
                import hashlib as _hl
                body_preview = json.dumps(snap, default=str, sort_keys=True).encode("utf-8")
                etag = '"' + _hl.sha1(body_preview).hexdigest()[:16] + '"'
                inm = (h.headers.get("If-None-Match") or "").strip()
                if inm and inm == etag:
                    h.send_response(304); h.send_header("ETag", etag); h.end_headers(); return
                return self._send(h, 200, snap, etag=etag)
            # 9.122: helper to build args dict carrying the owner's Google ID token when present,
            # so EVERY auth-gated endpoint benefits from the one-Google-sign-in rule (not just /api/action).
            def _auth_args(extra=None):
                a = dict(extra or {})
                a["_auth"] = h.headers.get("X-ND-User", "")
                a["_ip"] = client
                g = h.headers.get("X-ND-Owner-Google", "")
                if g:
                    a["_google"] = g
                return a
            if path == "/api/threat-news" and method == "GET":
                res = self.command_fn("threat_news", _auth_args())
                return self._send(h, 200, res if isinstance(res, dict) else {"items": []})
            if path == "/api/pc-report" and method == "GET":
                # the phone asks for one PC's own report; the app reads it from the share (Rakesh, 1 Dec)
                from urllib.parse import parse_qs, urlsplit
                who = (parse_qs(urlsplit(h.path).query).get("pc") or [""])[0]
                res = self.command_fn("pc_full_report", _auth_args({"pc": who}))
                if not isinstance(res, dict) or not res.get("ok"):
                    return self._send(h, 404, res if isinstance(res, dict) else {"error": "no report"})
                return self._send_file(h, res.get("filename", "report.txt"), res.get("text", ""))
            if path == "/api/setup-cmd" and method == "GET":
                # Download the 1-file agent setup (Setup-NetworkDoctor.cmd) on demand from the phone or another PC.
                res = self.command_fn("setup_cmd", _auth_args())
                if not isinstance(res, dict) or not res.get("ok"):
                    return self._send(h, 500, res if isinstance(res, dict) else {"error": "build failed"})
                return self._send_file(h, res.get("filename", "Setup-NetworkDoctor.cmd"),
                                       res.get("text", ""), "application/octet-stream")
            if path == "/api/scan" and method == "POST":
                return self._send(h, 200, {"result": self.command_fn("scan")})
            if path == "/api/action" and method == "POST":
                try:
                    n = int(h.headers.get("Content-Length", "0"))
                    req = json.loads(h.rfile.read(min(n, 16384)).decode("utf-8") or "{}")
                    if not isinstance(req, dict):
                        raise ValueError
                except Exception:
                    return self._send(h, 400, {"error": "bad request"})
                args = req.get("args") or {}
                if isinstance(args, dict):  # carry the signed-in user token to the command (role check + audit)
                    args["_auth"] = h.headers.get("X-ND-User", "")
                    args["_ip"] = client
                    # 9.122 (Rakesh, 25 Dec 13:57): one Google sign-in on Phones tab should unlock the
                    # whole app. Carry the owner's Google ID token to the command so _remote_cmd can
                    # auto-mint an admin session on local-auth failure.
                    g = h.headers.get("X-ND-Owner-Google", "")
                    if g:
                        args["_google"] = g
                res = self.command_fn(str(req.get("action", "")), args)
                if not isinstance(res, dict):
                    res = {"ok": True, "message": str(res)}
                self._cache = (0, None)  # the next /api/state shows the change
                return self._send(h, 200, res)
            return self._send(h, 404, {"error": "unknown request"})
        except Exception as e:
            return self._send(h, 500, {"error": f"{type(e).__name__}: {e}"})

    def _auth_ep(self, h, path, client):
        """Sign in / out a user (Pro). The device must already be paired to reach here."""
        if not self.auth:
            return self._send(h, 404, {"error": "accounts are not enabled on this PC"})
        if path == "/api/logout":
            self.auth.logout(h.headers.get("X-ND-User", ""))
            return self._send(h, 200, {"ok": True})
        try:
            n = int(h.headers.get("Content-Length", "0"))
            req = json.loads(h.rfile.read(min(n, 4096)).decode("utf-8") or "{}")
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        with self.lock:
            now = time.time()
            if now < getattr(self, "_login_lock", 0):
                return self._send(h, 429, {"error": "too many wrong passwords - wait a minute"})
            sess = self.auth.login(str(req.get("user", "")), str(req.get("password", "")), client,
                                   str(req.get("device", "phone")))
            if not sess:
                self._login_fails = getattr(self, "_login_fails", 0) + 1
                if self._login_fails >= 5:
                    self._login_lock = now + 60
                    self._login_fails = 0
                return self._send(h, 403, {"error": "wrong user name or password"})
            self._login_fails = 0
        return self._send(h, 200, sess)

    def _pair(self, h, client):
        try:
            n = int(h.headers.get("Content-Length", "0"))
            req = json.loads(h.rfile.read(min(n, 4096)).decode("utf-8") or "{}")
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        with self.lock:
            now = time.time()
            if now < self.locked_until:
                return self._send(h, 429, {"error": f"too many wrong codes - try again in "
                                                    f"{int(self.locked_until - now) // 60 + 1} min"})
            code = str(req.get("code", "")).strip()
            if not hmac.compare_digest(code.encode(), self.code.encode()):
                self.fails += 1
                if self.fails >= 5:
                    self.locked_until = now + 300
                    self.fails = 0
                return self._send(h, 403, {"error": "wrong code"})
            self.fails = 0
            token = secrets.token_urlsafe(32)
            self.store["phones"][token] = {"name": str(req.get("phone", "phone"))[:40], "ip": client,
                                           "paired": time.strftime("%Y-%m-%d %H:%M")}
            self.code = self.new_code()  # a code works once
        self.save_fn()
        return self._send(h, 200, {"token": token, "name": socket.gethostname(), "version": self.version})

    def _report(self, h, client):
        key = h.headers.get("X-ND-Report", "")
        if not self.report_fn or not key or not hmac.compare_digest(key, self.store.get("report_key", "")):
            self._drain(h)
            return self._send(h, 403, {"error": "not accepted"})
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > 65536:
                self._drain(h)
                return self._send(h, 413, {"error": "too large"})
            body = h.rfile.read(n).decode("utf-8-sig", "replace")
            data = json.loads(body or "{}")
            if not isinstance(data, dict):
                raise ValueError
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        self.report_fn(client, data)
        return self._send(h, 200, {"result": "thanks"})

    def _phone_policy_get(self, h):
        """The phone agent fetches its own parental/screen-time policy here (report key auth, works over the
        tunnel). ?dev=<id>. Returns {} when none is set, which the agent reads as 'no controls'."""
        key = h.headers.get("X-ND-Report", "")
        if not key or not hmac.compare_digest(key, self.store.get("report_key", "")):
            self._drain(h)
            return self._send(h, 403, {"error": "not accepted"})
        dev = ""
        if "?" in h.path:
            from urllib.parse import parse_qs, urlparse
            dev = (parse_qs(urlparse(h.path).query).get("dev") or [""])[0]
        pol = (self.store.get("phone_policies") or {}).get(dev) or {}
        return self._send(h, 200, pol)

    def _phone_policy_set(self, h, client):
        """The admin app (signed-in user, over the tunnel) sets a phone's policy. Needs a signed-in session,
        the same auth every other change uses - so only the owner can set a child's / staff phone's controls."""
        ok, who = (self.auth.may(h.headers.get("X-ND-User", ""), "set") if self.auth else (False, "no auth"))
        if not ok:
            self._drain(h)
            return self._send(h, 403, {"error": who if isinstance(who, str) else "sign in"})
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > 65536:
                self._drain(h)
                return self._send(h, 413, {"error": "too large"})
            data = json.loads(h.rfile.read(n).decode("utf-8-sig", "replace") or "{}")
            dev = str(data.get("dev") or "").strip()
            pol = data.get("policy")
            if not dev or not isinstance(pol, dict):
                raise ValueError
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        self.store.setdefault("phone_policies", {})[dev] = pol
        self.save_fn()
        return self._send(h, 200, {"result": "saved"})

    def _phone_cmd_get(self, h):
        """The phone agent pops its pending remote actions here (report key). ?dev=<id>. Returns and CLEARS the
        queue, so each command runs once. A dropped connection just means it retries next poll."""
        key = h.headers.get("X-ND-Report", "")
        if not key or not hmac.compare_digest(key, self.store.get("report_key", "")):
            self._drain(h)
            return self._send(h, 403, {"error": "not accepted"})
        dev = ""
        if "?" in h.path:
            from urllib.parse import parse_qs, urlparse
            dev = (parse_qs(urlparse(h.path).query).get("dev") or [""])[0]
        q = self.store.get("phone_cmds") or {}
        cmds = q.get(dev) or []
        if cmds:
            q[dev] = []
            self.store["phone_cmds"] = q
            self.save_fn()
        return self._send(h, 200, {"commands": cmds})

    def _phone_cmd_post(self, h, client):
        """The admin app (signed-in user) queues a remote action for a phone. Needs the same signed-in session
        every other change uses, so only the owner can drive a managed phone."""
        ok, who = (self.auth.may(h.headers.get("X-ND-User", ""), "set") if self.auth else (False, "no auth"))
        if not ok:
            self._drain(h)
            return self._send(h, 403, {"error": who if isinstance(who, str) else "sign in"})
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > 65536:
                self._drain(h)
                return self._send(h, 413, {"error": "too large"})
            data = json.loads(h.rfile.read(n).decode("utf-8-sig", "replace") or "{}")
            dev = str(data.get("dev") or "").strip()
            cmd = str(data.get("cmd") or "").strip()
            arg = str(data.get("arg") or "")
            if not dev or not cmd:
                raise ValueError
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        q = self.store.setdefault("phone_cmds", {})
        lst = q.setdefault(dev, [])
        lst.append({"cmd": cmd, "arg": arg, "at": time.strftime("%Y-%m-%d %H:%M:%S")})
        if len(lst) > 20:  # never let a queue grow without bound (phone offline, commands piling up)
            del lst[:-20]
        self.save_fn()
        return self._send(h, 200, {"result": "queued"})

    def _phone_shot_post(self, h, client):
        """The phone agent uploads one screen check (raw JPEG, report key). ?dev=<id>. Stored in the reports
        folder; the admin app reads the newest one. Metadata only would be pointless here, so this is the one
        agent upload that carries an image - it exists only because the owner turned screen check on."""
        key = h.headers.get("X-ND-Report", "")
        if not self.shot_fn or not key or not hmac.compare_digest(key, self.store.get("report_key", "")):
            self._drain(h)
            return self._send(h, 403, {"error": "not accepted"})
        dev = ""
        if "?" in h.path:
            from urllib.parse import parse_qs, urlparse
            dev = (parse_qs(urlparse(h.path).query).get("dev") or [""])[0]
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n <= 0 or n > 6_000_000:
                self._drain(h)
                return self._send(h, 413, {"error": "bad size"})
            body = h.rfile.read(n)
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        try:
            self.shot_fn(dev, body)
        except Exception:
            return self._send(h, 500, {"error": "not saved"})
        return self._send(h, 200, {"result": "thanks"})

    def _phone_shot_get(self, h):
        """The admin app (signed-in user) fetches the newest screen check for a phone. Returns the JPEG bytes,
        or 404 when there is none."""
        ok, who = (self.auth.may(h.headers.get("X-ND-User", ""), "view") if self.auth else (True, "ok"))
        if not ok:
            self._drain(h)
            return self._send(h, 403, {"error": who if isinstance(who, str) else "sign in"})
        dev = want_list = name = ""
        if "?" in h.path:
            from urllib.parse import parse_qs, urlparse
            q = parse_qs(urlparse(h.path).query)
            dev = (q.get("dev") or [""])[0]
            want_list = (q.get("list") or [""])[0]
            name = (q.get("name") or [""])[0]
        # list recent screens so the admin can glance back over the last few (not an archive - these are the
        # transparent screen checks already taken, newest first)
        if want_list and self.shot_list_fn:
            return self._send(h, 200, {"shots": self.shot_list_fn(dev)})
        if name and self.shot_byname_fn:
            path = self.shot_byname_fn(dev, name)  # validated against path traversal inside the app
        else:
            path = self.shot_latest_fn(dev) if self.shot_latest_fn else None
        if not path:
            return self._send(h, 404, {"error": "no shot"})
        try:
            with open(path, "rb") as f:
                data = f.read()
        except Exception:
            return self._send(h, 404, {"error": "no shot"})
        h.send_response(200)
        h.send_header("Content-Type", "image/jpeg")
        h.send_header("Content-Length", str(len(data)))
        h.send_header("Cache-Control", "no-store")
        h.end_headers()
        try:
            h.wfile.write(data)
        except Exception:
            pass

    def _agent(self, h, client):
        """A PC agent delivering a piece of a report file. The report KEY is the authentication, so this accepts
        both LAN agents and REMOTE agents reporting over an HTTPS tunnel/public endpoint (Rakesh, 15 Dec: remote
        laptops must report from outside the office). A wrong/absent key is rejected whatever the source. The body
        is capped before reading. (Off-LAN is allowed ONLY here, with a valid key - every other endpoint keeps its
        own LAN/pairing rules.)"""
        key = h.headers.get("X-ND-Report", "")
        if not self.agent_fn or not key \
                or not hmac.compare_digest(key, self.store.get("report_key", "")):
            self._drain(h)
            return self._send(h, 403, {"error": "not accepted"})
        try:
            n = int(h.headers.get("Content-Length", "0"))
        except ValueError:
            return self._send(h, 400, {"error": "bad request"})
        if n < 0 or n > 512 * 1024:
            self._drain(h, 2 * 1024 * 1024)
            return self._send(h, 413, {"error": "piece too large"})
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(h.path).query)
        body = h.rfile.read(n) if n else b""
        if len(body) != n:
            return self._send(h, 400, {"error": "cut off"})
        code, ans = self.agent_fn((q.get("name") or [""])[0], (q.get("offset") or ["0"])[0],
                                  (q.get("replace") or ["0"])[0] == "1", body)
        return self._send(h, code, ans)

    def _rd_agent(self, h, path, method, client):
        """Remote-desktop routes the PC AGENT calls. Authenticated by the report key (so LAN and tunnel both work),
        plus the PC name (X-ND-PC) and the per-session token (X-ND-RD). The token is checked inside RemoteDesktop:
        a wrong token means 'no session', so a stale or rogue agent can neither be driven nor inject frames.
          POST /api/rd/poll           -> {active, stream, control, inputs, commands, files, token}
          POST /api/rd/frame?wh=WxH   -> accept one JPEG screen frame (body = image/jpeg)
          POST /api/rd/fileup?name=.. -> a file pulled FROM the PC (body = bytes)"""
        key = h.headers.get("X-ND-Report", "")
        if not key or not hmac.compare_digest(key, self.store.get("report_key", "")):
            self._drain(h)
            return self._send(h, 403, {"error": "not accepted"})
        pc = (h.headers.get("X-ND-PC", "") or "").strip()
        tok = h.headers.get("X-ND-RD", "") or ""
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(h.path).query)
        sub = path[len("/api/rd/"):]
        try:
            n = int(h.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n < 0 or n > 8 * 1024 * 1024:       # a frame or a file piece; capped
            self._drain(h, 16 * 1024 * 1024)
            return self._send(h, 413, {"error": "too large"})
        body = h.rfile.read(n) if n else b""
        if not pc:
            return self._send(h, 400, {"error": "no pc"})
        if sub == "poll":
            # the agent polls; if it has no token yet, hand it this PC's current session token (so a session opened
            # by IT reaches the agent). The token is this PC's session secret - only returned to a key-valid agent.
            if not tok:
                tok = self.rd.session_token(pc) or ""
            res = self.rd.agent_poll(pc, tok)
            if res.get("active") and tok:
                res["token"] = tok
            return self._send(h, 200, res)
        if sub == "frame":
            wh = (q.get("wh") or [""])[0]
            meta = {}
            if "x" in wh:
                try:
                    w, hh = wh.split("x"); meta = {"w": int(w), "h": int(hh)}
                except Exception:  # noqa: BLE001
                    meta = {}
            ok = self.rd.agent_frame(pc, tok, body, meta)
            return self._send(h, 200 if ok else 403, {"ok": ok})
        if sub == "fileup":
            name = (q.get("name") or ["file"])[0]
            ok = self.rd.agent_file_up(pc, tok, name, body)
            return self._send(h, 200 if ok else 403, {"ok": ok})
        return self._send(h, 404, {"error": "unknown rd route"})

    def _agent_dist(self, h, client):
        """Hand a PC agent the newest agent files over this same LAN port - the update route that does not
        need the Windows share. The share has never worked here: even on the IT PC itself
        \\\\RAKESH-IT\\LeakLog is unreachable, so no agent could ever see a new version (Rakesh, 1 Dec).
        Same gate as a report upload: the report key is the authentication, so LAN agents AND remote agents (over
        an HTTPS tunnel) can self-update - otherwise a remote laptop would be stuck on its installed version
        (Rakesh, 15 Dec). A wrong/absent key is rejected whatever the source. ?f= names one published file; with no
        ?f= it answers the version, so an agent asks one tiny question before downloading anything."""
        key = h.headers.get("X-ND-Report", "")
        if not key or not hmac.compare_digest(key, self.store.get("report_key", "")):
            return self._send(h, 403, {"error": "not accepted"})
        try:
            import nd_agent
        except Exception:  # noqa: BLE001 - never take the port down over this
            return self._send(h, 500, {"error": "no agent available"})
        from urllib.parse import parse_qs, urlsplit
        want = (parse_qs(urlsplit(h.path).query).get("f") or [""])[0]
        if not want:
            return self._send(h, 200, {"version": nd_agent.AGENT_VERSION,
                                       "files": sorted(nd_agent.FILES)})
        text = nd_agent.FILES.get(want)
        if text is None:
            return self._send(h, 404, {"error": "no such file"})
        # 9.138 (Make-it-fast: browser caching). ETag = sha1 of the file body + agent version. Agents
        # send If-None-Match on subsequent fetches; when the file is unchanged we answer 304 (zero
        # body). With 20+ PCs polling agent-dist, the saved bandwidth + server CPU is substantial.
        import hashlib as _hl
        etag = '"' + _hl.sha1((nd_agent.AGENT_VERSION + "|" + text).encode("utf-8")).hexdigest()[:16] + '"'
        inm = (h.headers.get("If-None-Match") or "").strip()
        if inm and inm == etag:
            h.send_response(304); h.send_header("ETag", etag); h.end_headers(); return
        body = text.encode("utf-8")
        h.send_response(200)
        h.send_header("Content-Type", "application/octet-stream")
        h.send_header("Content-Disposition", 'attachment; filename="%s"' % want)
        h.send_header("Content-Length", str(len(body)))
        h.send_header("ETag", etag)
        h.send_header("Cache-Control", "no-cache")  # must revalidate each time, not 'no-store'
        h.end_headers()
        h.wfile.write(body)

    def _agent_want(self, h, client):
        """A PC agent asks whether IT has queued a job for it (netshield on/off, uncontain, ...). LAN only +
        report key, same gate as a report upload. Answers {"when":"<token>"} when a job is pending for this PC,
        or {} when none. `want_fn(pc, what) -> token-or-None` is provided by the app. This is the reliable
        channel for auto-containment control, since the Windows share has never worked here."""
        key = h.headers.get("X-ND-Report", "")
        if not self.want_fn or not _lan_only(client) or not key \
                or not hmac.compare_digest(key, self.store.get("report_key", "")):
            return self._send(h, 403, {"error": "not accepted"})
        from urllib.parse import parse_qs, urlsplit
        q = parse_qs(urlsplit(h.path).query)
        pc = (q.get("pc") or [""])[0]
        what = (q.get("what") or [""])[0]
        token = None
        try:
            token = self.want_fn(pc, what)
        except Exception:  # noqa: BLE001
            token = None
        if what == "*":
            # All of this PC's jobs at once (agent 2.9.0+): {"wants": {"fix-security": "<token>", ...}}
            wants = token if isinstance(token, dict) else {}
            return self._send(h, 200, {"wants": {str(k): str(v) for k, v in wants.items() if v}})
        return self._send(h, 200, {"when": token} if token else {})

    def _phone_heartbeat(self, h, client):
        """phone-agent 1.19.0: Kotlin-only heartbeat received when Flutter is killed by the OS.
        Payload: {device_id, name, v, src, battery, charging, net, notifs:[...]}. Writes a tiny
        marker file the phone-list refresh reads so the agent shows as live and keeps its last-seen
        fresh, and appends notification deltas to the same notif-history.txt file the full agent
        pushes to. No pairing required - this is LAN-only by the outer gate and carries no secret
        a LAN device couldn't obtain; the device_id itself is what the admin keys on.
        Rakesh, 29 Dec 11:46 "agent presence minimum, data share best"."""
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > 64 * 1024:
                self._drain(h)
                return self._send(h, 413, {"error": "too large"})
            body = h.rfile.read(n).decode("utf-8-sig", "replace")
            data = json.loads(body or "{}")
            if not isinstance(data, dict):
                raise ValueError
            dev_id = str(data.get("device_id", "")).strip()[:64]
            if not dev_id:
                return self._send(h, 400, {"error": "device_id required"})
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        try:
            # Write into the same phones folder the full report path writes to.
            base = self.command_fn("phones_dir", {}) if self.command_fn else None
            folder = (base or {}).get("dir") if isinstance(base, dict) else None
            if not folder:
                import os as _os, tempfile as _tf
                folder = _os.path.join(_tf.gettempdir(), "nd-phones")
            import os as _os
            _os.makedirs(folder, exist_ok=True)
            # safe filename
            safe = "".join(c for c in dev_id if c.isalnum() or c in "-_") or "unknown"
            meta = {
                "device_id": dev_id,
                "name": str(data.get("name", ""))[:80],
                "v": str(data.get("v", ""))[:20],
                "src": "wake",
                "last_seen": time.strftime("%Y-%m-%d %H:%M:%S"),
                "battery": data.get("battery"),
                "charging": bool(data.get("charging")),
                "net": str(data.get("net", ""))[:16],
                "from_ip": client,
            }
            with open(_os.path.join(folder, f"phone-{safe}.heartbeat.json"), "w", encoding="utf-8") as f:
                json.dump(meta, f)
            # append notification deltas (metadata only - title + pkg + ts; no body text)
            notifs = data.get("notifs") or []
            if isinstance(notifs, list) and notifs:
                with open(_os.path.join(folder, f"phone-{safe}.notif.jsonl"), "a", encoding="utf-8") as f:
                    for entry in notifs[:500]:
                        if isinstance(entry, dict):
                            f.write(json.dumps({k: entry.get(k) for k in ("ts", "pkg", "title")}) + "\n")
        except Exception:
            pass
        return self._send(h, 200, {"ok": True})

    def _pd_scan(self, h, client):
        """9.166 DPDP personal-data discovery: agent posts {pc:'name', files:[{path, pattern,
        mtime, size}, ...]}. Stored at <endpoint_dir>/pd-scans/pc-<name>.json so the admin
        dashboard can roll it up. File PATHS only, never contents - no PII leaves the agent PC.
        LAN-only by the outer gate; carries no secret a LAN device couldn't obtain, and the file
        content is already something the agent's user can read."""
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > 1024 * 1024:               # 1 MB cap - a typical scan is <100 KB
                self._drain(h)
                return self._send(h, 413, {"error": "too large"})
            body = h.rfile.read(n).decode("utf-8-sig", "replace")
            data = json.loads(body or "{}")
            if not isinstance(data, dict):
                raise ValueError
            pc = str(data.get("pc", "")).strip()[:80]
            if not pc:
                return self._send(h, 400, {"error": "pc required"})
            files = data.get("files")
            if not isinstance(files, list):
                files = []
            # defensive: cap entries, drop malformed
            clean = []
            for f in files[:5000]:
                if not isinstance(f, dict): continue
                clean.append({"path": str(f.get("path", ""))[:400],
                               "pattern": str(f.get("pattern", ""))[:16].lower(),
                               "mtime": float(f.get("mtime") or 0),
                               "size": int(f.get("size") or 0)})
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        try:
            import os as _os
            base = self.command_fn("endpoint_dir", {}) if self.command_fn else None
            folder = (base or {}).get("dir") if isinstance(base, dict) else None
            if not folder:
                import tempfile as _tf
                folder = _os.path.join(_tf.gettempdir(), "nd-endpoint")
            pd_dir = _os.path.join(folder, "pd-scans")
            _os.makedirs(pd_dir, exist_ok=True)
            safe = "".join(c for c in pc if c.isalnum() or c in "-_") or "unknown"
            out_path = _os.path.join(pd_dir, f"pc-{safe}.json")
            payload = {"pc": pc, "generated_at": time.time(), "files": clean, "from_ip": client}
            tmp = out_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(payload, fh)
            _os.replace(tmp, out_path)
        except Exception:
            pass
        return self._send(h, 200, {"ok": True, "received": len(clean)})

    # ---- 9.183 (phone-agent 1.21.0) family controls, phone-side -------

    def _family_lookup_profile(self, device_id: str):
        """Find which family profile has device_id linked as a phone. Returns profile dict or None."""
        try:
            import nd_core, nd_family as F
            for p in F.list_profiles(nd_core.DATA_DIR):
                for d in (p.get("devices") or []):
                    if d.get("kind") == "phone_id" and d.get("value") == device_id:
                        return p
        except Exception:
            pass
        return None

    def _family_read_json(self, h, max_bytes: int = 256 * 1024):
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > max_bytes:
                self._drain(h)
                return None, (413, {"error": "too large"})
            body = h.rfile.read(n).decode("utf-8", "replace")
            data = json.loads(body or "{}")
            if not isinstance(data, dict): raise ValueError
            return data, None
        except Exception:
            return None, (400, {"error": "bad request"})

    def _family_installed_apps(self, h, client):
        """Phone-agent posts {device_id, apps[]}. We look up the linked family profile and diff."""
        data, err = self._family_read_json(h)
        if err: return self._send(h, err[0], err[1])
        dev = str(data.get("device_id", ""))[:80]
        apps = data.get("apps") or []
        if not dev:
            return self._send(h, 400, {"error": "device_id required"})
        if not isinstance(apps, list):
            return self._send(h, 400, {"error": "apps must be a list"})
        p = self._family_lookup_profile(dev)
        if not p:
            return self._send(h, 200, {"ok": True, "unlinked": True})   # phone not under any child
        try:
            import nd_core, nd_family as F
            r = F.update_installed_apps(nd_core.DATA_DIR, p["id"], [str(a)[:120] for a in apps[:1500]])
            return self._send(h, 200, r)
        except Exception as e:
            return self._send(h, 500, {"error": str(e)[:200]})

    def _family_unlock_request(self, h, client):
        """Kid tapped a blocked thing. Add to the pending-inbox for parent approval."""
        data, err = self._family_read_json(h, max_bytes=16 * 1024)
        if err: return self._send(h, err[0], err[1])
        dev = str(data.get("device_id", ""))[:80]
        blocked = str(data.get("blocked", ""))[:120]
        reason = str(data.get("reason", ""))[:200]
        try: minutes = int(data.get("minutes", 30))
        except Exception: minutes = 30
        if minutes <= 0 or minutes > 24 * 60: minutes = 30
        if not dev:
            return self._send(h, 400, {"error": "device_id required"})
        p = self._family_lookup_profile(dev)
        if not p:
            return self._send(h, 200, {"ok": True, "unlinked": True})
        try:
            import nd_core, nd_family as F
            r = F.request_unlock(nd_core.DATA_DIR, p["id"], reason=reason,
                                   minutes=minutes, site=blocked or "*")
            return self._send(h, 200, r)
        except Exception as e:
            return self._send(h, 500, {"error": str(e)[:200]})

    def _family_social_alert(self, h, client):
        """Phone-agent 1.22.0 (NotificationListener) posts a flagged notification snippet."""
        data, err = self._family_read_json(h, max_bytes=16 * 1024)
        if err: return self._send(h, err[0], err[1])
        dev = str(data.get("device_id", ""))[:80]
        app = str(data.get("app", ""))[:40]
        snippet = str(data.get("snippet", ""))[:200]
        kws = data.get("keywords") or []
        if not isinstance(kws, list): kws = []
        if not dev:
            return self._send(h, 400, {"error": "device_id required"})
        p = self._family_lookup_profile(dev)
        if not p:
            return self._send(h, 200, {"ok": True, "unlinked": True})
        try:
            import nd_core, nd_family as F, nd_family_filter as FF
            # Defensive: if the phone sent no keywords, run the matcher server-side.
            if not kws:
                kws = FF.match_keywords(snippet)
            ok = F.record_social_alert(nd_core.DATA_DIR, p["id"], app, snippet,
                                         [str(k)[:60] for k in kws[:10]])
            return self._send(h, 200, {"ok": ok, "keywords_matched": kws})
        except Exception as e:
            return self._send(h, 500, {"error": str(e)[:200]})

    def _telemetry(self, h, client):
        """An opted-in install (nd_telemetry.py) reporting anonymous feature-use counts and sanitised
        crash details. No sign-in / pairing needed - the outer _handle() gate already requires this PC's
        owner to have turned Remote access on before any off-LAN caller reaches here at all. Still kept
        cheap to abuse: 1 report/minute per source address, 16 KB max, only plain counters and short text
        kept, newest 2000 reports retained."""
        try:
            n = int(h.headers.get("Content-Length", "0"))
            if n > 16384:
                # Read (and drop) a moderately oversized body before answering: closing the socket with unread
                # data makes Windows reset the connection, so the sender never sees the 413 (CI, 12 Dec).
                self._drain(h)
                return self._send(h, 413, {"error": "too large"})
            body = h.rfile.read(n).decode("utf-8-sig", "replace")
            data = json.loads(body or "{}")
            if not isinstance(data, dict):
                raise ValueError
        except Exception:
            return self._send(h, 400, {"error": "bad request"})
        with self.lock:
            now = time.time()
            if now - self._telem_last.get(client, 0) < 60:
                return self._send(h, 429, {"error": "too soon - at most one report a minute"})
            self._telem_last[client] = now
            counts = data.get("counts") or {}
            crashes = data.get("crashes") or []
            entry = {"received_at": time.strftime("%Y-%m-%d %H:%M:%S"), "from_ip": client,
                     "install_id": str(data.get("install_id", ""))[:40],
                     "kind": str(data.get("kind", "?"))[:20], "version": str(data.get("version", ""))[:20],
                     "platform": str(data.get("platform", ""))[:120],
                     "counts": {str(k)[:60]: v for k, v in counts.items()
                                if isinstance(counts, dict) and isinstance(v, (int, float))
                                and not isinstance(v, bool)},
                     "crashes": [self._sanitize_crash(c) for c in crashes[:20]] if isinstance(crashes, list) else []}
            hist = self.store.setdefault("telemetry_in", [])
            hist.append(entry)
            del hist[:-2000]
        self.save_fn()
        return self._send(h, 200, {"result": "thanks"})

    @staticmethod
    def _sanitize_crash(c):
        if not isinstance(c, dict):
            return {}
        return {"context": str(c.get("context", ""))[:60], "type": str(c.get("type", ""))[:60],
               "message": str(c.get("message", ""))[:200], "where": str(c.get("where", ""))[:120]}

    def telemetry_reports(self):
        with self.lock:
            return list(self.store.get("telemetry_in", []))

    def clear_telemetry(self):
        with self.lock:
            self.store["telemetry_in"] = []
        self.save_fn()

    # ---- management from the PC window
    def phones(self):
        with self.lock:
            return [(tok, dict(v)) for tok, v in self.store["phones"].items()]

    def forget(self, token):
        with self.lock:
            self.store["phones"].pop(token, None)
        self.save_fn()
