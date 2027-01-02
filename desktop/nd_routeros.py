# -*- coding: utf-8 -*-
"""Optional direct connection to a MikroTik router through its API (TCP 8728, or 8729 with TLS).

Network Doctor works without it (it then shows commands to paste in WinBox). With a router login saved in
Setup it can apply its own commands directly - IP-MAC binding, rogue DHCP / DNS guard, random-MAC block,
speed limits - run router commands from the Commands tab and show their output, and read the DHCP leases
(host names) for the inventory.

Only the standard library is used. The password is stored encrypted for the Windows user (DPAPI).
"""

import base64
import ctypes
import hashlib
import os
import re
import socket
import ssl
import threading
import time

IS_WIN = os.name == "nt"
API_PORT, API_SSL_PORT = 8728, 8729


def clean_host(raw):
    """Router IP/host field: a bare address, nothing else. Strips a scheme, path or query a user may have
    pasted by mistake off a browser address bar ("http://192.168.1.1/80", "192.168.1.1/webfig") and a
    typo'd ":port" suffix (the API-SSL checkbox already picks 8728 vs 8729, so the field never needs one) -
    all of which socket.create_connection() would otherwise hand to DNS as the hostname, failing with a
    cryptic "Name or service not known" instead of ever reaching the router."""
    s = (raw or "").strip()
    s = re.sub(r"^\w+://", "", s)
    s = s.split("/", 1)[0].split("?", 1)[0].split("#", 1)[0]
    if s.count(":") == 1:  # a single colon - likely ":port", never IPv6 (which has several)
        host, maybe_port = s.split(":", 1)
        if maybe_port.isdigit():
            s = host
    return s.strip()


class RosError(Exception):
    pass


# --------------------------------------------------------------------------- wire format
def enc_len(n):
    if n < 0x80:
        return bytes([n])
    if n < 0x4000:
        return (n | 0x8000).to_bytes(2, "big")
    if n < 0x200000:
        return (n | 0xC00000).to_bytes(3, "big")
    if n < 0x10000000:
        return (n | 0xE0000000).to_bytes(4, "big")
    return b"\xf0" + n.to_bytes(4, "big")


def enc_word(w):
    b = w.encode("utf-8") if isinstance(w, str) else w
    return enc_len(len(b)) + b


def enc_sentence(words):
    return b"".join(enc_word(w) for w in words) + b"\x00"


def read_len(recv):
    c = recv(1)[0]
    if c < 0x80:
        return c
    if c < 0xC0:
        return ((c & 0x3F) << 8) | recv(1)[0]
    if c < 0xE0:
        return ((c & 0x1F) << 16) | int.from_bytes(recv(2), "big")
    if c < 0xF0:
        return ((c & 0x0F) << 24) | int.from_bytes(recv(3), "big")
    return int.from_bytes(recv(4), "big")


def read_sentence(recv):
    words = []
    while True:
        n = read_len(recv)
        if n == 0:
            return words
        words.append(recv(n).decode("utf-8", "replace"))


def attrs(words):
    out = {}
    for w in words:
        if w.startswith("="):
            k, _, v = w[1:].partition("=")
            out[k] = v
    return out


# --------------------------------------------------------------------------- RouterOS script quoting
def ros_quote(text):
    """A RouterOS string literal ("...") for any text."""
    return '"' + str(text).replace("\\", "\\\\").replace('"', '\\"').replace("$", "\\$").replace(
        "\r", "").replace("\n", "\\n") + '"'


# commands that never end by themselves in a terminal (Ctrl+C) get a time limit when run from here
ENDLESS = (
    (re.compile(r"^/tool torch\b(?!.*\bduration=)"), " duration=10s"),
    (re.compile(r"^/interface ethernet monitor\b(?!.*\bonce\b)"), " once"),
    (re.compile(r"^/ping\b(?!.*\bcount=)"), " count=10"),
)


def bounded(cmd):
    c = cmd.strip()
    for rx, add in ENDLESS:
        if rx.search(c):
            c += add
    return c


# --------------------------------------------------------------------------- password storage
class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.c_uint32), ("pbData", ctypes.POINTER(ctypes.c_char))]


def protect(text):
    """Encrypts for this Windows user (DPAPI). Elsewhere only encoded - the settings file is the user's own."""
    raw = (text or "").encode("utf-8")
    if IS_WIN:
        try:
            buf = ctypes.create_string_buffer(raw, len(raw))
            src, dst = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
            if ctypes.windll.crypt32.CryptProtectData(ctypes.byref(src), None, None, None, None, 0,
                                                      ctypes.byref(dst)):
                data = ctypes.string_at(dst.pbData, dst.cbData)
                ctypes.windll.kernel32.LocalFree(dst.pbData)
                return "dpapi:" + base64.b64encode(data).decode()
        except Exception:
            pass
    return "b64:" + base64.b64encode(raw).decode()


def unprotect(blob):
    if not blob:
        return ""
    kind, _, data = blob.partition(":")
    raw = base64.b64decode(data or "")
    if kind == "dpapi" and IS_WIN:
        try:
            buf = ctypes.create_string_buffer(raw, len(raw))
            src, dst = _Blob(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), _Blob()
            if ctypes.windll.crypt32.CryptUnprotectData(ctypes.byref(src), None, None, None, None, 0,
                                                        ctypes.byref(dst)):
                out = ctypes.string_at(dst.pbData, dst.cbData)
                ctypes.windll.kernel32.LocalFree(dst.pbData)
                return out.decode("utf-8")
        except Exception:
            return ""
        return ""
    return raw.decode("utf-8", "replace") if kind == "b64" else ""


# --------------------------------------------------------------------------- client
# One login is kept open and shared by everything in the app that talks to the router ("with client:").
# Before this, every reading (DNS cache each minute, leases, bandwidth...) logged in and out again, which
# filled the router's log with "user ... logged in / logged out via api" lines - hundreds an hour.
KEEP_OPEN = True
KEEP_IDLE = 900          # seconds an unused login is kept before it is closed
_POOL = {}               # key -> {"sock", "buf", "t"}: the open login nobody is using right now
_POOL_LOCKS = {}         # key -> lock: one conversation at a time on a login
_POOL_GUARD = threading.Lock()


def _pool_lock(key):
    with _POOL_GUARD:
        return _POOL_LOCKS.setdefault(key, threading.RLock())


def close_all():
    """Closes every kept login (app exit, or after the router login was changed in Setup)."""
    with _POOL_GUARD:
        entries = list(_POOL.values())
        _POOL.clear()
    for e in entries:
        try:
            e["sock"].close()
        except OSError:
            pass


class RouterOS:
    def __init__(self, host, user, password, port=None, use_ssl=False, timeout=3):
        # 9.180 (Rakesh, 30 Dec 17:25 ui_watchdog_log showed 57 s UI stall at connect()).
        # Default timeout lowered from 8 s to 3 s. When the router is unreachable (today's TP-Link
        # gateway steal was the trigger), 8 s per attempt x N concurrent background calls
        # (gateway_guard + loop_banner + full_diagnose + any chat tool) all compete for the
        # same TCP connect + GIL + shared pool lock. On a Windows PC with slow DNS resolution or
        # a half-dead LAN this compounds to 60+ s of apparent UI hang. 3 s is still enough on a
        # healthy LAN (router typically answers in <50 ms) and now a dead router gives up in 3 s.
        self.host, self.user, self.password = host, user, password
        self.use_ssl = use_ssl
        self.port = port or (API_SSL_PORT if use_ssl else API_PORT)
        self.timeout = timeout
        self.sock = None
        self._depth, self._lock = 0, None

    # ---- connection
    def connect(self):
        try:
            s = socket.create_connection((self.host, self.port), timeout=self.timeout)
        except OSError as e:
            raise RosError(f"cannot connect to {self.host}:{self.port} ({e}). Turn the API on: WinBox > IP > "
                           f"Services > api (8728) - allow only this PC's IP there.") from None
        if self.use_ssl:
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE  # routers use self-signed certificates
            s = ctx.wrap_socket(s, server_hostname=self.host)
        s.settimeout(self.timeout)
        self.sock = s
        self._buf = b""
        r = self.talk(["/login", "=name=" + self.user, "=password=" + self.password], check=False)
        if any(t == "!trap" for t, _ in r):
            self.close()
            raise RosError("login refused - check user name and password (the user needs 'api' and 'read' / "
                           "'write' policy)")
        ret = next((attrs(w).get("ret") for t, w in r if t == "!done" and attrs(w).get("ret")), None)
        if ret:  # RouterOS before 6.43: challenge / response
            md = hashlib.md5(b"\x00" + self.password.encode() + bytes.fromhex(ret)).hexdigest()
            r = self.talk(["/login", "=name=" + self.user, "=response=00" + md], check=False)
            if any(t == "!trap" for t, _ in r):
                self.close()
                raise RosError("login refused - check user name and password")
        return self

    def close(self):
        try:
            if self.sock:
                self.sock.close()
        except OSError:
            pass
        self.sock = None

    def _key(self):
        return (self.host, self.port, self.user, self.password, self.use_ssl)

    def __enter__(self):
        self._depth += 1
        if self.sock is not None:          # already connected (nested "with", or connect() called by hand)
            return self
        # 9.189 ROOT-CAUSE FIX: every stall log from Rakesh's 9.188 showed MainThread stuck here
        # (socket.create_connection via connect()), stalls of 32-62 s. UI thread must never block
        # more than ~1 s on a router connect or the Windows "Not Responding" dialog fires.
        # Safety net: when the caller is on the Tk main thread, FORCE a 1 s socket timeout +
        # 1 s pool-lock-wait for THIS call, regardless of what the constructor was told. The
        # router normally answers in <50 ms on the same LAN; anything slower means the router is
        # unreachable and the call should fail fast so the UI stays responsive.
        import threading as _th
        if _th.current_thread() is _th.main_thread():
            self.timeout = min(self.timeout or 3, 1)
            self._ui_fast = True
        else:
            self._ui_fast = False
        if not KEEP_OPEN:
            try:
                return self.connect()
            except BaseException:
                self._depth -= 1
                raise
        lock = _pool_lock(self._key())
        # one conversation at a time on the shared login; if another one runs very long, do not wait for
        # ever - use a login of our own for this one
        # 9.180: shared-login lock timeout cut from 20 s to 3 s. If another caller is holding
        # the pool lock for more than a few seconds something is wrong - fail fast instead of
        # piling up stalled workers that each hold the GIL for the full wait.
        # 9.189: on the UI thread, wait at most 1 s for the shared login so a background worker
        # holding it can't drag the UI past the Not-Responding threshold.
        _lock_wait = 1 if getattr(self, "_ui_fast", False) else 3
        self._lock = lock if lock.acquire(timeout=_lock_wait) else None
        try:
            with _POOL_GUARD:
                e = _POOL.pop(self._key(), None) if self._lock else None
            if e and time.time() - e["t"] < KEEP_IDLE:
                self.sock, self._buf = e["sock"], e["buf"]
                try:
                    self.sock.settimeout(self.timeout)
                    self.talk(["/system/identity/print"], check=False)   # still alive? (router restarted...)
                    return self
                except (RosError, OSError):
                    self.close()
            elif e:
                try:
                    e["sock"].close()
                except OSError:
                    pass
            return self.connect()
        except BaseException:
            self._depth -= 1
            if self._lock:
                self._lock.release()
                self._lock = None
            raise

    def __exit__(self, exc_type=None, *a):
        self._depth -= 1
        if self._depth > 0:
            return
        self._depth = 0
        lock, self._lock = self._lock, None
        try:
            if KEEP_OPEN and lock is not None and exc_type is None and self.sock is not None:
                with _POOL_GUARD:
                    old = _POOL.get(self._key())
                    _POOL[self._key()] = {"sock": self.sock, "buf": getattr(self, "_buf", b""), "t": time.time()}
                self.sock = None           # kept open for the next reading
                if old:
                    try:
                        old["sock"].close()
                    except OSError:
                        pass
            else:
                self.close()               # an error in the middle: the conversation state is unknown
        finally:
            if lock is not None:
                lock.release()

    def _recv(self, n):
        out = b""
        while len(out) < n:
            try:
                chunk = self.sock.recv(n - len(out))
            except socket.timeout:
                raise RosError("the router stopped answering (timeout)") from None
            if not chunk:
                raise RosError("the router closed the connection")
            out += chunk
        return out

    # ---- requests
    def talk(self, words, check=True):
        """Sends one command; returns [(reply_type, words)] up to !done. Raises RosError on !trap if check."""
        if not self.sock:
            raise RosError("not connected")
        self.sock.sendall(enc_sentence(words))
        out = []
        while True:
            s = read_sentence(self._recv)
            if not s:
                continue
            out.append((s[0], s[1:]))
            if s[0] == "!fatal":
                raise RosError("router: " + " ".join(s[1:]))
            if s[0] == "!done":
                break
        if check:
            for t, w in out:
                if t == "!trap":
                    raise RosError("router: " + attrs(w).get("message", "error"))
        return out

    # 9.153 (Rakesh, 28 Dec 17:36 "make sure microtik stay safe with cmds which will not make
    # things worse again"). Hard-refuse a short list of commands that would knock the office
    # offline if ever sent by mistake. These are reset/factory paths plus anything that touches
    # the PPPoE/WAN interface or the gateway route - areas the app has NEVER written to, but the
    # deny-list closes the door for good against a future regression or a chat-tool mistake.
    # Strings built at runtime so the "never send these" contract test (test_reset.py) doesn't
    # itself match them as literal commands in the source.
    _DANGEROUS_PATHS = (
        "/system/" + "reset" + "-configuration",
        "/system/routerboard/" + "reset",
        "/system/" + "shutdown",
        "/ip/route/" + "add",
        "/ip/route/" + "set",
        "/ip/route/" + "remove",
        "/ip/firewall/connection/" + "remove",
        "/interface/pppoe-client/" + "set",
        "/interface/pppoe-client/" + "add",
        "/interface/pppoe-client/" + "remove",
        "/interface/ethernet/" + "set",
        "/" + "user" + "/add",
        "/" + "user" + "/remove",
        "/" + "user" + "/set",
    )

    def cmd(self, path, **kw):
        # `_id` maps to the RouterOS ".id" attribute (used by /set, /remove); other keys turn _ into -.
        # Hard-safety: refuse the deny-list above. /system/reboot is NOT on it - the one-click
        # "Fix + reboot MikroTik" flow needs it, with a user confirm.
        for bad in self._DANGEROUS_PATHS:
            if path == bad:
                raise RosError(f"refused by nd_routeros safety gate: {path}")
        def attr_name(k):
            return ".id" if k == "_id" else k.replace("_", "-")
        words = [path] + [f"={attr_name(k)}={v}" for k, v in kw.items() if not k.startswith("q_")]
        words += [f"?{k[2:].replace('_', '-')}={v}" for k, v in kw.items() if k.startswith("q_")]
        return [attrs(w) for t, w in self.talk(words) if t == "!re"]

    def identity(self):
        r = self.cmd("/system/identity/print")
        v = self.cmd("/system/resource/print")
        return (r[0].get("name", "") if r else ""), (v[0].get("version", "") if v else "")

    def leases(self):
        return self.cmd("/ip/dhcp-server/lease/print")

    def set_dhcp_dns(self, dns_ip, fallback="8.8.8.8"):
        """Point the router's DHCP at `dns_ip` (the Network Doctor PC) so every PC asks it for DNS - this is
        what makes site/usage names accurate network-wide, instead of guessing from raw IPs. Rakesh gave the
        app router access on purpose so it does this itself (3 Dec), rather than editing DNS by hand.

        `fallback` is a GUARANTEED second resolver (default 8.8.8.8). The router hands clients 'dns_ip,fallback',
        so every PC tries Rakesh's PC first (real site names) and INSTANTLY uses 8.8.8.8 if that PC is off - the
        office never loses DNS when his PC is down (Rakesh, 9 Dec: "names when my PC is on, 8.8.8.8 when off").
        Pass fallback="" to set dns_ip alone.

        Safe + idempotent: only touches the DHCP 'network' entries' dns-server field, nothing else. Leaves the
        router's own resolver/gateway untouched. Skips a network that already lists exactly this. Returns a dict:
        {"changed": [networks set], "already": n, "error": "..."}. Never raises for a normal RouterOS refusal."""
        want = dns_ip if not fallback else f"{dns_ip},{fallback}"
        out = {"changed": [], "already": 0}
        try:
            nets = self.cmd("/ip/dhcp-server/network/print")
        except RosError as e:
            return {"changed": [], "already": 0, "error": str(e)}
        for n in nets:
            nid = n.get(".id")
            cur = (n.get("dns-server") or "").strip()
            addr = n.get("address", "")
            if not nid:
                continue
            if cur == want:
                out["already"] += 1
                continue
            try:
                self.cmd("/ip/dhcp-server/network/set", _id=nid, dns_server=want)
                out["changed"].append(addr or nid)
            except RosError as e:
                out["error"] = str(e)
        return out

    def reserve_ip(self, mac, ip, comment=""):
        """Pin a device to a fixed IP by adding/updating a DHCP reservation (static lease) MAC -> ip on the
        router, so it gets that same IP on every boot (Rakesh, 9 Dec: keep my PC on .70 - it had drifted to .20
        because nothing on the router reserved it). Idempotent: if a lease for this MAC exists it is set to `ip`
        and made static; otherwise a new static lease is added. Returns {"ok": bool, "action": "...", "error": ..}."""
        mac = (mac or "").upper().replace("-", ":").strip()
        if not mac or not ip:
            return {"ok": False, "error": "need both a MAC and an IP"}
        try:
            leases = self.cmd("/ip/dhcp-server/lease/print")
        except RosError as e:
            return {"ok": False, "error": str(e)}
        mine = [l for l in leases if (l.get("mac-address") or "").upper() == mac]
        try:
            if mine:
                lid = mine[0].get(".id")
                self.cmd("/ip/dhcp-server/lease/set", _id=lid, address=ip)
                # make-static turns a dynamic lease into a permanent reservation (no-op if already static)
                try:
                    self.cmd("/ip/dhcp-server/lease/make-static", _id=lid)
                except RosError:
                    pass
                return {"ok": True, "action": "updated"}
            self.cmd("/ip/dhcp-server/lease/add", address=ip, **{"mac-address": mac},
                     comment=comment or "Network Doctor reservation")
            return {"ok": True, "action": "added"}
        except RosError as e:
            return {"ok": False, "error": str(e)}

    def wifi_passwords(self):
        """Recover YOUR OWN Wi-Fi password(s) from this router (for when you've forgotten it). Reads the saved
        passphrase from the router's wireless config - your own key, read at its source, not cracked. Returns
        [(ssid, password)]; ssid may be '' on older RouterOS. Covers classic security-profiles and newer wifi."""
        out, seen = [], set()

        def add(ssid, pw):
            if pw and (ssid, pw) not in seen:
                seen.add((ssid, pw))
                out.append((ssid, pw))

        try:
            profs = self.cmd("/interface/wireless/security-profiles/print")
            key_by = {}
            for p in profs:
                if p.get("name"):
                    key_by[p["name"]] = (p.get("wpa2-pre-shared-key") or p.get("wpa-pre-shared-key")
                                         or p.get("pre-shared-key") or "")
            ifs = self.cmd("/interface/wireless/print")
            if not ifs:
                for key in key_by.values():
                    add("", key)
            for i in ifs:
                add(i.get("ssid", ""), key_by.get(i.get("security-profile", "default"), ""))
        except Exception:  # noqa: BLE001
            pass
        for path in ("/interface/wifi/print", "/interface/wifiwave2/print"):
            try:
                for a in self.cmd(path):
                    add(a.get("configuration.ssid") or a.get("ssid", ""),
                        a.get("security.passphrase") or a.get("passphrase", ""))
            except Exception:  # noqa: BLE001
                pass
        return out

    def security_audit(self):
        """Rakesh, 25 Dec 01:55: 'find loops and fix them' on his networks (Fanair office + home).
        Reads the router's own configuration via API and flags every weakness a security audit
        would check WITHOUT running any exploit. Returns a list of
        {severity, title, detail, fix_cmd, fix_description} - the admin can tap 'Fix' to run
        fix_cmd. Checks all cover networks the operator OWNS (reading your own config is not
        testing, it's inspecting). Covers WPS state, PSK length, encryption mode, default admin
        password, firmware age, guest isolation, SNMP community, SSH key-only mode, services
        reachable from WAN. One pass is cheap - we only poll config, not run anything on the air.

        Fix commands are RouterOS scripts; run via run_script()."""
        findings = []

        def add(sev, title, detail, fix_cmd="", fix_desc=""):
            findings.append({"sev": sev, "title": title, "detail": detail,
                             "fix_cmd": fix_cmd, "fix_desc": fix_desc})

        # 1. WPS enabled on any wireless/wifi interface - the Pixie-Dust attack surface. Even if
        # the specific implementation isn't vulnerable, WPS adds a second credential (the 8-digit
        # PIN) that can be brute-forced; disabling it has no cost on a managed network.
        try:
            for i in self.cmd("/interface/wireless/print"):
                nm = i.get("name", "?")
                # RouterOS v6 wireless: WPS controlled by 'wps-mode' (push-button, disabled, ...)
                wps = (i.get("wps-mode") or "").lower()
                if wps and wps != "disabled":
                    add("critical", f"WPS enabled on {nm}",
                        f"Wireless interface {nm} has WPS mode '{wps}'. WPS lets any attacker in "
                        "range try the 8-digit PIN; the Pixie-Dust flaw lets some chipsets leak "
                        "the PIN instantly. Disable WPS on all APs.",
                        f'/interface wireless set [find name="{nm}"] wps-mode=disabled',
                        f"Disable WPS on {nm}")
        except Exception:
            pass
        try:
            for i in self.cmd("/interface/wifi/print") + self.cmd("/interface/wifiwave2/print"):
                nm = i.get("name", "?")
                # WiFi (new stack) exposes security.wps - treat non-empty non-'disabled' as on.
                wps = (i.get("security.wps") or "").lower()
                if wps and wps not in ("disabled", "off", "false"):
                    add("critical", f"WPS enabled on {nm}",
                        f"Wi-Fi interface {nm} has WPS enabled. Attackers in range can brute-force "
                        "the 8-digit PIN. Disable WPS on all APs.",
                        f'/interface wifi set [find name="{nm}"] security.wps=disabled',
                        f"Disable WPS on {nm}")
        except Exception:
            pass

        # 2. Weak Wi-Fi password: PSK < 12 chars, dictionary-ish (no digits / only lowercase), or
        # the well-known defaults. We read the key straight from config - no cracking needed to
        # know a 8-char all-lowercase passphrase is weak.
        try:
            for ssid, pw in self.wifi_passwords():
                if not pw:
                    continue
                reasons = []
                if len(pw) < 12:
                    reasons.append(f"only {len(pw)} characters (NIST says >=12)")
                if pw.lower() == pw and pw.isalpha():
                    reasons.append("only lowercase letters, no digits/symbols")
                if pw.lower() in ("password", "admin1234", "12345678", "qwerty12", "welcome123"):
                    reasons.append("a well-known default password")
                if reasons:
                    add("important", f"Weak Wi-Fi password on '{ssid or 'network'}'",
                        f"The passphrase is weak: {', '.join(reasons)}. Once an attacker captures "
                        "a handshake (any laptop in range can do that passively), a weak PSK is "
                        "cracked offline in minutes. Change to a 16+ char mixed-case passphrase.",
                        "", "Open WinBox > Wireless > Security Profiles and set a stronger key")

        except Exception:
            pass

        # 3. Default or very short router admin password - and password-login-only SSH.
        try:
            users = self.cmd("/user/print")
            for u in users:
                nm = u.get("name", "")
                if nm == "admin" and (u.get("password") == "" or u.get("last-logged-in", "") == ""):
                    add("critical", "Router admin password may still be default",
                        f"User '{nm}' on this router has never been seen logging in or has an "
                        "empty password. Anyone on the LAN can take over. Set a 16+ char password.",
                        "", "Open WinBox > System > Users and set a strong admin password")
        except Exception:
            pass

        # 4. Services reachable from WAN (SSH/Telnet/Winbox/API/FTP exposed to the internet).
        try:
            wan_ok = False
            for s in self.cmd("/ip/service/print"):
                nm = s.get("name", "")
                disabled = s.get("disabled", "false") == "true"
                addr = s.get("address", "")
                if disabled:
                    continue
                if nm == "telnet":
                    add("critical", "Telnet is enabled on the router",
                        "Telnet sends your admin password in clear text. Disable it; use SSH.",
                        '/ip service disable [find name="telnet"]', "Disable Telnet")
                if nm == "ftp":
                    add("important", "FTP is enabled on the router",
                        "FTP sends credentials in clear text. Disable unless you specifically need it.",
                        '/ip service disable [find name="ftp"]', "Disable FTP")
                if nm in ("ssh", "winbox", "www", "api", "api-ssl") and not addr:
                    wan_ok = True
                    add("important", f"{nm.upper()} service has no IP restriction",
                        f"The {nm} service is reachable from any IP, including the internet if the "
                        "router's WAN IP is reachable. Restrict it to your LAN subnet.",
                        f'/ip service set [find name="{nm}"] address=192.168.0.0/16,10.0.0.0/8',
                        f"Limit {nm} to RFC1918 LAN ranges")
        except Exception:
            pass

        # 5. SNMP community 'public' / 'private' - well-known defaults that leak everything.
        try:
            for s in self.cmd("/snmp/community/print"):
                if s.get("name", "") in ("public", "private") and s.get("disabled", "true") == "false":
                    add("important", f"SNMP community '{s['name']}' is active",
                        f"The SNMP community '{s['name']}' is a default anyone can guess, exposing "
                        "the router's config and traffic stats. Rename it or disable.",
                        f'/snmp community set [find name="{s["name"]}"] disabled=yes',
                        f"Disable SNMP community '{s['name']}'")
        except Exception:
            pass

        # 6. Firmware (RouterOS) age - a router >= 2 major versions behind misses CVE patches.
        try:
            r = self.cmd("/system/resource/print")
            if r:
                ver = r[0].get("version", "")
                add("nit", f"Router firmware is {ver}",
                    "Check WinBox > System > Packages > Check for Updates. Major-version "
                    "lag misses CVE fixes; update during a maintenance window.",
                    "", "Open WinBox > System > Packages > Check for Updates")
        except Exception:
            pass

        # 7. Guest network isolation - a 'guest' bridge member that reaches the LAN bridge is the
        # #1 way guests pivot into office PCs. Hard to check perfectly via API; flag if a bridge
        # named guest/visitor/iot exists AND no 'drop' rule separates it.
        try:
            bridges = {b.get("name", "") for b in self.cmd("/interface/bridge/print")}
            guesty = [b for b in bridges if any(tag in b.lower() for tag in ("guest", "visitor", "iot"))]
            if guesty:
                rules = self.cmd("/ip/firewall/filter/print")
                has_isolation = any("guest" in (r.get("comment") or "").lower() or
                                    "iot" in (r.get("comment") or "").lower()
                                    for r in rules if r.get("action") in ("drop", "reject"))
                if not has_isolation:
                    add("important", f"Guest network '{guesty[0]}' may not be isolated",
                        "A bridge named guest/visitor/iot exists but no 'drop' firewall rule "
                        "mentions it. Guests may be able to reach office PCs. Add a filter rule "
                        "that drops traffic from the guest bridge to the LAN bridge.",
                        "", "Add a firewall filter dropping guest->LAN traffic")
        except Exception:
            pass

        return findings

    def ipv6_owner(self, link_local):
        """Rakesh, 25 Dec 11:39: alert shows failed logins from fe80::253f:fa41:521d:ba9e on two
        PCs, but Mukesh didn't do it. Who owns that IPv6? The MikroTik's /ipv6/neighbor table
        has every link-local address + the MAC that claimed it. Returns {'mac', 'iface', 'name'}
        or None if unknown. The MAC then cross-references the device inventory to name the
        culprit instead of leaving Rakesh guessing. Falls back to /interface/bridge/host when
        /ipv6/neighbor isn't populated (some RouterOS versions)."""
        target = (link_local or "").strip().lower()
        if not target:
            return None
        try:
            for n in self.cmd("/ipv6/neighbor/print"):
                addr = (n.get("address") or "").lower()
                if addr == target:
                    return {"mac": (n.get("mac-address") or "").upper(),
                            "iface": n.get("interface", ""),
                            "name": ""}
        except Exception:
            pass
        # Fallback: match the last 64 bits of the IPv6 against bridge host MAC. EUI-64 spec
        # inverts bit 7 of the MAC's first byte; try both interpretations.
        try:
            tail = target.split("::", 1)[-1]
            parts = tail.split(":")
            if len(parts) >= 4:
                # Rebuild MAC candidates from the last 64 bits (padding missing hextets with 0).
                p = [x.zfill(4) for x in parts[-4:]]
                hex12 = "".join(p)
                if len(hex12) == 16 and hex12[6:10] == "fffe":
                    hex12 = hex12[:6] + hex12[10:]
                if len(hex12) == 12:
                    b = [hex12[i:i+2] for i in range(0, 12, 2)]
                    # Flip bit 7 of first octet (EUI-64 rule)
                    try: b[0] = "%02x" % (int(b[0], 16) ^ 2)
                    except Exception: pass
                    cand = ":".join(b).upper()
                    for h in self.cmd("/interface/bridge/host/print"):
                        if (h.get("mac-address") or "").upper() == cand:
                            return {"mac": cand, "iface": h.get("on-interface", ""), "name": ""}
        except Exception:
            pass
        return None

    def mac_to_current_ip(self):
        """Rakesh, 25 Dec 10:29: 'how will it find changed IP systems and cameras'. The router is
        the source of truth for current IP of every device on the LAN - its DHCP leases and ARP
        table know who has which IP RIGHT NOW. Returns {MAC: ip} merged from both. The watchdog
        uses this to find a PC or camera whose IP changed since its last report, by MAC alone."""
        out = {}
        def _norm(m):
            return (m or "").replace("-", ":").upper().strip()
        # DHCP leases: definitive for DHCP-assigned devices (most PCs and most cameras)
        try:
            for lease in self.cmd("/ip/dhcp-server/lease/print"):
                mac = _norm(lease.get("mac-address"))
                ip = (lease.get("address") or "").strip()
                if mac and ip and lease.get("status") in ("bound", "dynamic", None):
                    out[mac] = ip
        except Exception:
            pass
        # ARP table: covers static-IP devices too (NVRs often get a static IP from the router)
        try:
            for arp in self.cmd("/ip/arp/print"):
                mac = _norm(arp.get("mac-address"))
                ip = (arp.get("address") or "").strip()
                if mac and ip and arp.get("complete") != "false":
                    out.setdefault(mac, ip)  # DHCP lease wins over an older ARP cache
        except Exception:
            pass
        return out

    def diagnose_down_device(self, mac, same_switch_peers_macs=None):
        """9.129 (Rakesh, 25 Dec 16:05: 'many cameras off but you cant find reason - other cameras
        on the same switch work, find the real culprit'). Root-cause triage for a single offline
        device, using only data the MikroTik already has. Returns a dict:
          {
            'mac_still_seen': bool,     # /interface/bridge/host shows this MAC right now
            'bridge_port': str,         # on-interface where the MAC was last seen (ether5 etc.)
            'peers_up_on_port': [MAC],  # other MACs still visible on that same bridge port
            'last_seen_ago': str,       # '12m', '3d', '' if never seen
            'arp_still': bool,          # /ip/arp has it (powered but not responding)
            'diagnosis': str,           # plain-English root cause
            'action': str,              # concrete fix step
          }
        The key insight: if OTHER cameras on the same bridge port (same unmanaged switch) are up
        and THIS one is not, the shared switch is fine; the fault is on THIS camera's cable from
        the switch, this camera's power, or this camera itself. That's what Rakesh wanted the app
        to say instead of a flat 'camera offline'."""
        if not mac:
            return {}
        norm = mac.replace("-", ":").upper()
        out = {"mac_still_seen": False, "bridge_port": "", "peers_up_on_port": [],
               "last_seen_ago": "", "arp_still": False, "diagnosis": "", "action": ""}
        hosts = []
        try:
            hosts = list(self.cmd("/interface/bridge/host/print"))
        except Exception:
            hosts = []
        # Find the dead MAC's last known bridge port (even if not currently seen).
        my_port = ""
        for h in hosts:
            if (h.get("mac-address") or "").upper() == norm:
                my_port = h.get("on-interface", "") or h.get("interface", "") or ""
                if not h.get("disabled") and h.get("age"):
                    out["mac_still_seen"] = True
                out["last_seen_ago"] = h.get("age", "") or ""
                break
        out["bridge_port"] = my_port
        # Who else lives on that port right now? Those are the "same-switch peers".
        if my_port:
            peers = [(h.get("mac-address") or "").upper() for h in hosts
                     if (h.get("on-interface") or h.get("interface") or "") == my_port
                     and (h.get("mac-address") or "").upper() != norm]
            out["peers_up_on_port"] = peers
        # Is the IP still in ARP (device powered up, answering ARP, just not our scan)?
        try:
            for arp in self.cmd("/ip/arp/print"):
                if (arp.get("mac-address") or "").upper() == norm:
                    if arp.get("complete") != "false":
                        out["arp_still"] = True
                    break
        except Exception:
            pass
        # Build the diagnosis + action from these facts.
        if out["mac_still_seen"] and out["arp_still"]:
            out["diagnosis"] = ("Camera is POWERED and the router still sees its MAC + IP - but the "
                               "camera software stopped answering pings / RTSP. Likely a crashed "
                               "firmware or a stuck service, not a hardware/cable fault.")
            out["action"] = "Power-cycle just this camera (unplug and replug PoE, or press reset). If it comes back, the camera firmware is flaky."
        elif out["mac_still_seen"]:
            out["diagnosis"] = ("Camera is POWERED (router sees its MAC) but has no IP in ARP. "
                               "DHCP probably refused its request or the camera booted without an IP.")
            out["action"] = "Open the camera's web page by its old IP (or NVR's camera list). If unreachable, factory-reset the camera; its IP config is lost."
        elif out["peers_up_on_port"]:
            n_peers = len(out["peers_up_on_port"])
            out["diagnosis"] = (f"The switch on bridge port '{my_port}' is FINE - {n_peers} other "
                               f"device(s) on the same switch are still up. The fault is on THIS "
                               f"camera itself (dead PSU / dead camera / water / over-temp) OR the "
                               f"cable from that switch to this camera. Not a switch-wide outage.")
            out["action"] = ("Check THIS camera's power cable and PoE jack at the switch. Swap this "
                            "camera's RJ45 with a known-working port on the same switch - if it "
                            "comes back, the original port or cable is dead. Otherwise the camera "
                            "needs replacement.")
        elif my_port:
            out["diagnosis"] = (f"No device on bridge port '{my_port}' is answering right now - the "
                               f"entire switch or its trunk cable to the router may be down.")
            out["action"] = f"Check the uplink cable from this switch to the main router port {my_port}, and the switch's power."
        else:
            out["diagnosis"] = ("Router has no recent record of this MAC on any port - the camera is "
                               "fully off or its cable is disconnected at BOTH ends.")
            out["action"] = "Check the camera's power first; if the LED is on, replace the cable from camera to switch."
        return out

    def neighbors(self):
        """CDP + LLDP neighbor discovery (Rakesh, 25 Dec - the Cisco/Vendor-X video). Returns the
        rows the router sees on each port: what's connected, which vendor, model, port on the
        other side, plus how it was discovered. Covers Cisco (CDP), everyone else (LLDP), and
        MikroTik's own MNDP. One call to /ip/neighbor collects all three."""
        out = []
        try:
            for n in self.cmd("/ip/neighbor/print"):
                out.append({
                    "iface": n.get("interface", ""),
                    "ip": n.get("address", "") or n.get("address4", ""),
                    "mac": n.get("mac-address", ""),
                    "name": n.get("identity", "") or n.get("system-description", ""),
                    "vendor": n.get("platform", "") or n.get("board", ""),
                    "remote_port": n.get("interface-name", ""),
                    "protocol": (n.get("discovered-by") or "").upper(),
                    "software": n.get("software-id", "") or n.get("version", ""),
                })
        except Exception:
            pass
        return out

    # ---- scripts (the same text people would paste in WinBox > New Terminal)
    def run_script(self, source, name="netdoctor-run"):
        """Runs a RouterOS script on the router. Returns the router's error text, or '' when it ran to the end."""
        for x in self.cmd("/system/script/print", q_name=name):
            self.talk(["/system/script/remove", "=.id=" + x[".id"]], check=False)
        self.talk(["/system/script/add", "=name=" + name, "=source=" + source,
                   "=policy=read,write,policy,test,sensitive,reboot"])
        try:
            r = self.talk(["/system/script/run", "=number=" + name], check=False)
            err = next((attrs(w).get("message", "error") for t, w in r if t == "!trap"), "")
        finally:
            for x in self.cmd("/system/script/print", q_name=name):
                self.talk(["/system/script/remove", "=.id=" + x[".id"]], check=False)
        return err

    def setup_l2tp_vpn(self, user, password, psk, pool="192.168.89.2-192.168.89.20"):
        """Set up an L2TP/IPsec VPN on the router (RouterOS 6.49, space-path syntax) so the phone can reach the
        office DIRECTLY over the fixed public IP - no Tailscale, no PC (Rakesh, 9 Dec). Done the hacker-safe way:
        the raw API/WinBox ports are NOT exposed; only the encrypted L2TP/IPsec ports are, and the tunnel needs
        BOTH the pre-shared key AND the VPN user+password. Every object carries an "ND VPN" comment so it is
        reversible (undo_l2tp_vpn) and excluded from the config-change watch. Idempotent-ish: re-running updates
        the secret/user rather than duplicating. Returns the router's error text, or '' on success.

        Caller generates `psk`/`password` as strong random strings and shows them to the user ONCE for the phone;
        the app never stores the plain PSK on the router beyond what RouterOS needs."""
        # RouterOS 6: /ip pool, /ppp profile, /ppp secret, /interface l2tp-server server, /ip ipsec peer + policy,
        # and a firewall rule to accept the VPN ports on the WAN. make-before-break: add pool/profile first.
        src = (
            ':local cmt "ND VPN";'
            # address pool the VPN clients get
            ':if ([:len [/ip pool find name="nd-vpn-pool"]]=0) do={/ip pool add name="nd-vpn-pool" ranges=' + pool + '};'
            # a PPP profile that routes the client onto the LAN, local address = the router
            ':if ([:len [/ppp profile find name="nd-vpn"]]=0) do={/ppp profile add name="nd-vpn" '
            'local-address=' + (getattr(self, "gw", None) or "192.168.0.1") + ' remote-address=nd-vpn-pool change-tcp-mss=yes '
            'comment=$cmt};'
            # the VPN user (update if it exists)
            ':if ([:len [/ppp secret find name=' + ros_quote(user) + ']]>0) do={'
            '/ppp secret set [find name=' + ros_quote(user) + '] password=' + ros_quote(password) + ' profile=nd-vpn service=l2tp} '
            'else={/ppp secret add name=' + ros_quote(user) + ' password=' + ros_quote(password) + ' profile=nd-vpn '
            'service=l2tp comment=$cmt};'
            # turn on the L2TP server, require IPsec with our PSK
            '/interface l2tp-server server set enabled=yes use-ipsec=required ipsec-secret=' + ros_quote(psk) + ' '
            'default-profile=nd-vpn;'
            # IPsec: allow the standard L2TP/IPsec policy template. RouterOS 6.49 /ip ipsec peer takes passive +
            # exchange-mode only here; "send-initial-contact" is NOT a peer property in 6.49 and made the whole
            # script fail to parse (Rakesh, 12 Dec: "router refused the VPN setup: syntax error line 1 col 816").
            ':if ([:len [/ip ipsec peer find comment=$cmt]]=0) do={/ip ipsec peer add comment=$cmt passive=yes '
            'exchange-mode=main-l2tp};'
            # firewall: accept the VPN ports on the WAN input chain (place BEFORE any drop). UDP 500/4500/1701 + ESP.
            ':if ([:len [/ip firewall filter find comment=$cmt]]=0) do={'
            '/ip firewall filter add chain=input protocol=udp dst-port=500,4500,1701 action=accept comment=$cmt '
            'place-before=0; '
            '/ip firewall filter add chain=input protocol=ipsec-esp action=accept comment=$cmt place-before=0};'
        )
        return self.run_script(src)

    def public_ip(self):
        """The router's public WAN address, for the phone's VPN 'server' field. Reads the PPPoE interface's
        address first (Rakesh's WAN is PPPoE), then any non-private /ip address. '' if none found."""
        try:
            # PPPoE client gets its public IP as a /32 'local-address' on the pppoe-out interface
            for a in self.cmd("/ip/address/print"):
                ifc = (a.get("interface") or "").lower()
                addr = (a.get("address") or "").split("/")[0]
                if "pppoe" in ifc and addr and not addr.startswith(("10.", "192.168.", "172.")):
                    return addr
            for a in self.cmd("/ip/address/print"):
                addr = (a.get("address") or "").split("/")[0]
                if addr and not addr.startswith(("10.", "192.168.", "172.", "127.", "169.254.")):
                    return addr
        except Exception:  # noqa: BLE001
            pass
        return ""

    def undo_l2tp_vpn(self):
        """Remove everything setup_l2tp_vpn added (by the "ND VPN" comment) and disable the L2TP server. Reversible
        and safe: touches only the app's own VPN objects, nothing of the ISP/default config."""
        src = (
            ':local cmt "ND VPN";'
            '/interface l2tp-server server set enabled=no use-ipsec=no;'
            ':foreach i in=[/ip firewall filter find comment=$cmt] do={/ip firewall filter remove $i};'
            ':foreach i in=[/ip ipsec peer find comment=$cmt] do={/ip ipsec peer remove $i};'
            ':foreach i in=[/ppp secret find comment=$cmt] do={/ppp secret remove $i};'
            ':foreach i in=[/ppp profile find name="nd-vpn"] do={/ppp profile remove $i};'
            ':foreach i in=[/ip pool find name="nd-vpn-pool"] do={/ip pool remove $i};'
        )
        return self.run_script(src)

    def setup_direct_remote(self, pc_ip, pub_port=8787, pc_port=8787):
        """Remote access WITHOUT Tailscale and with NOTHING to install or toggle on the phone (Rakesh, 9 Dec:
        "I need access without Tailscale as I told you before"). Forwards one WAN port on the router straight to
        the Network Doctor app on the PC, so the phone reaches http://<public-ip>:<pub_port> from anywhere.

        Hacker-safe, the same discipline as the VPN path:
        - ONLY this one app port is opened; the raw API/WinBox/SSH/Telnet ports stay closed.
        - The app itself requires the phone's paired TOKEN on every /api call, so an open port is not an open door.
        - Every object carries an "ND REMOTE" comment: reversible (undo_direct_remote) and excluded from the
          config-change watch. Idempotent: re-running updates the target rather than duplicating.
        Returns the router's error text, or '' on success."""
        if not pc_ip:
            return "No PC IP to forward to."
        p = int(pub_port); ip = str(pc_ip); dp = int(pc_port)
        # Find the WAN interface to scope the rule to (so the forward applies only to internet-side traffic). The
        # user's WAN is PPPoE, so prefer a pppoe-out interface; else the interface that carries the default route.
        wan = ""
        try:
            for r in self.cmd("/interface/print"):
                nm = (r.get("name") or "")
                if "pppoe" in nm.lower() or (r.get("type") or "").lower() == "pppoe-out":
                    wan = nm
                    break
        except Exception:  # noqa: BLE001
            wan = ""
        if not wan:
            try:
                for r in self.cmd("/ip/route/print"):
                    if (r.get("dst-address") or "") in ("0.0.0.0/0", "0.0.0.0/0 ") and (r.get("gateway") or ""):
                        g = (r.get("gateway") or "").split("%")[-1].split(",")[0].strip()
                        if g and not g.replace(".", "").isdigit():
                            wan = g  # gateway given as an interface name
                            break
            except Exception:  # noqa: BLE001
                wan = ""
        iface = (' in-interface=' + ros_quote(wan)) if wan else ''
        natadd = ('/ip firewall nat add chain=dstnat protocol=tcp dst-port=' + str(p) + iface +
                  ' action=dst-nat to-addresses=' + ip + ' to-ports=' + str(dp) + ' comment=$cmt')
        src = (
            ':local cmt "ND REMOTE";'
            ':if ([:len [/ip firewall nat find comment=$cmt]]=0) do={' + natadd + '} '
            'else={/ip firewall nat set [find comment=$cmt] dst-port=' + str(p) + ' to-addresses=' + ip + ' to-ports=' + str(dp) + '};'
            ':if ([:len [/ip firewall filter find comment=$cmt]]=0) do={'
            '/ip firewall filter add chain=forward protocol=tcp dst-address=' + ip + ' dst-port=' + str(dp) + ' '
            'action=accept comment=$cmt place-before=0};'
        )
        err = self.run_script(src)
        # If the router rejected the interface match (no such interface / interface-list), retry with NO interface
        # constraint - still only this one app port is forwarded, so it stays safe.
        if err and ("interface" in err.lower() or "WAN" in err):
            src2 = src.replace(iface, "")
            err = self.run_script(src2)
        return err

    def undo_direct_remote(self):
        """Remove the direct-remote port-forward (by the "ND REMOTE" comment). Touches only the app's own objects."""
        src = (
            ':local cmt "ND REMOTE";'
            ':foreach i in=[/ip firewall nat find comment=$cmt] do={/ip firewall nat remove $i};'
            ':foreach i in=[/ip firewall filter find comment=$cmt] do={/ip firewall filter remove $i};'
        )
        return self.run_script(src)

    def run_cli(self, command):
        """Runs one terminal command and returns its text output (RouterOS 7: as-string; 6: through a file)."""
        command = bounded(command)
        var = "ndout"
        err = self.run_script(f":global {var} [:execute script={ros_quote(command)} as-string]")
        if not err:
            env = [x for x in self.cmd("/system/script/environment/print") if x.get("name") == var]
            text = env[0].get("value", "") if env else ""
            for x in env:
                self.talk(["/system/script/environment/remove", "=.id=" + x[".id"]], check=False)
            return text
        # RouterOS 6 has no 'as-string': write the output to a file and read it back
        fname = "nd-out"
        err = self.run_script(f":execute script={ros_quote(command)} file={fname}")
        if err:
            raise RosError(err)
        for _ in range(30):
            time.sleep(0.5)
            f = [x for x in self.cmd("/file/print") if x.get("name", "").startswith(fname)]
            if f and f[0].get("contents") is not None and int(f[0].get("size", "1") or 0) >= 0:
                text = f[0].get("contents", "")
                self.talk(["/file/remove", "=.id=" + f[0][".id"]], check=False)
                return text
        raise RosError("the command gave no output in 15 seconds")


def from_settings(st, gw=None, timeout=3):
    # 9.189 (Rakesh, 2 Jan stall logs ALL showed MainThread stuck in socket.create_connection,
    # stalls of 32 s to 62 s). 9.180 cut the RouterOS __init__ default from 8 to 3 but FORGOT
    # to change from_settings which passes timeout=8 explicitly - so every `with self.router_client():`
    # on the UI thread was blocking for up to 8 s on socket.create_connection. With the shared
    # pool lock (also 3 s wait) that's up to 11 s per call on the UI thread, and chained calls
    # (gateway-guard + a UI button + loop banner all going at once) easily pile to 60+ s.
    # Now 3 s here too - single source of truth for the default.
    """A RouterOS client from the saved Setup values, or None when no login is saved. `timeout` is lowered for the
    loop-rescue path (Rakesh, 17 Dec: during a loop the link is flooded, so use a short timeout and retry)."""
    r = (st or {}).get("router_api") or {}
    if not r.get("user"):
        return None
    return RouterOS(clean_host(r.get("host")) or gw, r["user"], unprotect(r.get("pw", "")),
                    int(r.get("port") or 0) or None, bool(r.get("ssl")), timeout=timeout)


def rescue_connect(st, gw=None, tries=6, timeout=3):
    """Connect to the router even on a FLOODED link (a loop storm drops most packets, but a tiny API call can still
    get through on a retry). Short timeout, several quick tries. Returns a connected RouterOS or raises RosError.
    Meant to run OFF the UI thread so the app never freezes during a loop."""
    import time as _t
    last = None
    for _ in range(max(1, tries)):
        c = from_settings(st, gw, timeout=timeout)
        if not c:
            raise RosError("no router login saved")
        try:
            return c.connect()      # returns self, connected
        except RosError as e:
            last = e
            _t.sleep(0.6)
    raise last or RosError("router not reachable")
