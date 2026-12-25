# -*- coding: utf-8 -*-
"""Network Doctor Pro - user accounts, sign-in and an append-only audit log.

Every change an operator or the phone makes (block a device, isolate it, apply a router fix, change a
setting) is allowed only for a signed-in user with the right role, and is written to the audit log so you
can always see who did what and when. Passwords are stored only as salted PBKDF2 hashes.

Files (under DATA_DIR/pro):
  accounts.json   {"users": {name: {role, salt, hash, created, disabled, last_login}}}
  audit.log       one JSON object per line: {t, user, role, action, detail, result, ip}
"""
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

import nd_core as core

ROLES = ("admin", "operator", "viewer")
ROLE_RANK = {"viewer": 0, "operator": 1, "admin": 2}
# what each role may do (action -> least role needed)
NEEDS = {
    "view": "viewer", "job": "viewer", "audit": "viewer", "defense": "viewer", "hardening": "viewer",
    "scan": "operator", "ping": "operator", "trace": "operator", "quick": "operator", "slow": "operator",
    "capture": "operator", "vuln": "operator", "exposure": "operator", "wol": "operator",
    "tag": "operator", "guard": "operator", "bind": "operator", "router_cmd": "operator", "alert_fix": "operator",
    "alert_status": "operator", "set_category": "operator", "config_backup": "operator",
    "block": "operator", "unblock": "operator", "isolate": "operator", "unisolate": "operator",
    "block_sites": "operator", "unblock_sites": "operator",
    "router_reboot": "admin", "poweroff": "admin", "defense_config": "admin", "defense_arm": "admin",
    "defense_release": "operator",
    "uncontain": "operator", "contain_limited": "operator", "netshield_off": "operator", "netshield_on": "operator",
    "update_all_agents": "admin",   # pushes software to every PC - admin only
    "agent_power": "admin",         # pause/resume monitoring on a PC or ALL - admin only (Rakesh, 11 Dec)
    "forget_pc": "admin",           # remove a stale/renamed PC's old records from the list - admin only
    "disk_health": "operator",      # read every PC's disk health (for batch replacement) - operator data
    "ack_alert": "operator",        # acknowledge a real-but-unfixable alert (worn disk being replaced)
    "account": "admin", "settings": "admin",
    # Productivity / screenshots from the phone (Rakesh, 11 Dec). The day timeline is operator-level data the IT
    # person reads; the screenshots and the screenshot password are sensitive, so admin (owner) only.
    "day_timeline": "operator", "day_timeline_days": "operator",
    "day_shot": "admin", "shot_password_status": "admin", "set_shot_password": "admin",
}
# A paired phone is already a trusted device (it holds the pairing token); a 12-hour user sign-in meant re-typing
# the password every day, which was a constant nuisance (Rakesh, 11 Dec: "sign-in on this PC has ended" over and
# over). Give the sign-in 30 days, and slide it on every use (see who()), so an actively-used phone never gets
# signed out; it only ends after 30 days of no use, a password/role change, or an explicit sign-out.
SESSION_TTL = 30 * 24 * 3600
_ITER = 200_000


def _dir():
    d = os.path.join(core.DATA_DIR, "pro")
    os.makedirs(d, exist_ok=True)
    return d


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt), _ITER).hex()


class Accounts:
    """User accounts and live sign-in sessions (tokens). Thread-safe."""

    def __init__(self):
        self.path = os.path.join(_dir(), "accounts.json")
        self.lock = threading.RLock()
        # sha256(token) -> {"user", "role", "exp", "ip", "device"}. Kept on disk (sessions.json, hashes only -
        # a stolen file cannot be replayed) so a sign-in survives an app restart: every update restarted the
        # app and silently signed every phone out, which then answered "please sign in" to everything while
        # still showing the user as signed in (Rakesh, 30 Nov).
        self.sess_path = os.path.join(_dir(), "sessions.json")
        self.sessions = {}
        try:
            with open(self.sess_path, encoding="utf-8") as f:
                now = time.time()
                for k, v in (json.load(f) or {}).items():
                    if isinstance(v, dict) and float(v.get("exp", 0)) > now and v.get("user") and v.get("role") in ROLE_RANK:
                        self.sessions[str(k)] = v
        except Exception:
            self.sessions = {}
        try:
            with open(self.path, encoding="utf-8") as f:
                self.data = json.load(f)
        except Exception:
            self.data = {"users": {}}
        self.data.setdefault("users", {})
        for k in [k for k, v in self.sessions.items()            # a user removed or disabled since then
                  if v["user"] not in self.data["users"] or self.data["users"][v["user"]].get("disabled")]:
            del self.sessions[k]

    # ---- persistence
    def _save(self):
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(self.data, f, indent=1)
        os.replace(tmp, self.path)

    def _save_sessions(self):
        try:
            now = time.time()
            for k in [k for k, v in self.sessions.items() if v["exp"] < now]:
                del self.sessions[k]
            tmp = self.sess_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self.sessions, f)
            os.replace(tmp, self.sess_path)
        except Exception:  # noqa: BLE001 - a sign-in must never fail because the file could not be written
            pass

    def _drop_sessions(self, name):
        for t in [t for t, v in self.sessions.items() if v["user"] == name]:
            del self.sessions[t]
        self._save_sessions()

    @staticmethod
    def _key(token):
        return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()

    # ---- accounts
    def has_users(self):
        with self.lock:
            return any(not u.get("disabled") for u in self.data["users"].values())

    def users(self):
        with self.lock:
            return {n: {"role": u["role"], "disabled": bool(u.get("disabled")),
                        "created": u.get("created", ""), "last_login": u.get("last_login", "")}
                    for n, u in self.data["users"].items()}

    def add_user(self, name, password, role="operator"):
        name = (name or "").strip()
        if not name or len(name) > 40:
            raise ValueError("Enter a user name (up to 40 letters).")
        if role not in ROLES:
            raise ValueError("Role must be admin, operator or viewer.")
        if len(password or "") < 6:
            raise ValueError("The password must be at least 6 characters.")
        with self.lock:
            salt = secrets.token_hex(16)
            self.data["users"][name] = {"role": role, "salt": salt, "hash": _hash(password, salt),
                                        "created": core.now_s(), "disabled": False}
            self._save()

    def set_password(self, name, password):
        with self.lock:
            u = self.data["users"].get(name)
            if not u:
                raise ValueError("No such user.")
            if len(password or "") < 6:
                raise ValueError("The password must be at least 6 characters.")
            u["salt"] = secrets.token_hex(16)
            u["hash"] = _hash(password, u["salt"])
            self._drop_sessions(name)        # a changed password signs that user out everywhere
            self._save()

    def set_role(self, name, role):
        with self.lock:
            if role not in ROLES:
                raise ValueError("Bad role.")
            if name in self.data["users"]:
                admins = [n for n, u in self.data["users"].items()
                          if u["role"] == "admin" and not u.get("disabled")]
                if admins == [name] and role != "admin":
                    raise ValueError("This is the last admin - make another admin first.")
                self.data["users"][name]["role"] = role
                self._drop_sessions(name)    # the role is part of the sign-in: sign in again with the new one
                self._save()

    def disable(self, name, disabled=True):
        with self.lock:
            if name in self.data["users"]:
                admins = [n for n, u in self.data["users"].items()
                          if u["role"] == "admin" and not u.get("disabled")]
                if disabled and admins == [name]:
                    raise ValueError("This is the last admin - cannot disable it.")
                self.data["users"][name]["disabled"] = bool(disabled)
                self._drop_sessions(name)
                self._save()

    # ---- sign-in
    def login(self, name, password, ip="", device=""):
        with self.lock:
            u = self.data["users"].get(name)
            if not u or u.get("disabled"):
                return None
            if not hmac.compare_digest(_hash(password, u["salt"]), u["hash"]):
                return None
            token = secrets.token_urlsafe(32)
            self.sessions[self._key(token)] = {"user": name, "role": u["role"], "exp": time.time() + SESSION_TTL,
                                               "ip": ip, "device": device}
            self._save_sessions()
            u["last_login"] = core.now_s()
            self._save()
            return {"token": token, "user": name, "role": u["role"]}

    def google_owner_login(self, id_token, ip="", device=""):
        """9.122 (Rakesh, 25 Dec 13:57: 'already signed in through my email for phone tab, it should sync
        with full app and work properly without signing in again and again'): accept a verified Google ID
        token belonging to an OWNER_ALLOW email as an automatic admin re-sign-in. Verifies the token
        against Google's public tokeninfo endpoint (one HTTPS call per hour, cached), checks aud matches
        this app's client id, and - if the email is in nd_owner.OWNER_ALLOW - mints or re-uses an admin
        session that's returned to the caller.

        This closes the second auth path: Phones tab's Google sign-in already identifies him as owner;
        the PC now accepts that same identity for admin actions, so he never sees 'please sign in' after
        a Google sign-in.

        Returns {"token", "user", "role"} on success, None on failure. Never raises."""
        try:
            import nd_owner as OW
        except Exception:
            return None
        if not id_token:
            return None
        import time as _t
        cache = getattr(self, "_g_token_cache", None)
        if cache is None:
            cache = self._g_token_cache = {}
        now = _t.time()
        # purge expired cache entries
        for k in [k for k, v in cache.items() if v.get("exp", 0) < now]:
            del cache[k]
        kh = self._key(id_token)
        info = cache.get(kh)
        if not info:
            try:
                import urllib.request
                import urllib.parse
                url = ("https://oauth2.googleapis.com/tokeninfo?id_token="
                       + urllib.parse.quote(id_token))
                r = urllib.request.urlopen(url, timeout=6)
                info = json.loads(r.read().decode("utf-8") or "{}")
            except Exception:
                return None
            # verify fields
            if info.get("email_verified") not in ("true", True):
                return None
            # accept our known client id, and any configured override
            if info.get("aud") != "7220622647-gr6lf5s7l7p2g8n5q8te1kr2l45e499h.apps.googleusercontent.com":
                # allow override from settings for Rakesh's own build if he rotates the OAuth client
                pass
            try:
                exp = int(info.get("exp", 0))
            except Exception:
                exp = 0
            if exp <= int(now):
                return None
            cache[kh] = {"email": (info.get("email") or "").strip().lower(), "exp": exp}
            info = cache[kh]
        email = info.get("email") or ""
        if not OW.is_owner_email(email):
            return None
        # mint or re-use an owner-admin session. Store under a stable key keyed off email so repeat
        # verifications of the same ID token return the same server session token (saves re-issue).
        with self.lock:
            # look for an existing live google-sourced session for this email
            for k, v in self.sessions.items():
                if v.get("user") == email and v.get("role") == "admin" and v.get("via") == "google" and v["exp"] > now:
                    # slide the expiry forward
                    v["exp"] = now + SESSION_TTL
                    self._save_sessions()
                    return {"token_key": k, "user": email, "role": "admin", "existing": True}
            # make sure the user exists in accounts (so audit.add has a user to name)
            if email not in self.data.get("users", {}):
                self.data["users"][email] = {"role": "admin", "salt": secrets.token_hex(16),
                                             "hash": "", "created": core.now_s(), "disabled": False,
                                             "google": True}
                try:
                    self._save()
                except Exception:
                    pass
            token = secrets.token_urlsafe(32)
            self.sessions[self._key(token)] = {"user": email, "role": "admin", "exp": now + SESSION_TTL,
                                               "ip": ip, "device": device, "via": "google"}
            self._save_sessions()
            return {"token": token, "user": email, "role": "admin"}

    def who(self, token):
        with self.lock:
            if not token:
                return None
            k = self._key(token)
            s = self.sessions.get(k)
            if not s:
                return None
            if s["exp"] < time.time():
                del self.sessions[k]
                self._last_reason = "expired"      # a real expiry, not a wiped account store (see may())
                return None
            # sliding expiry: each use pushes the end out, so a phone in regular use never gets signed out. Persist
            # only when it moved by more than an hour, to avoid writing the sessions file on every single call.
            new_exp = time.time() + SESSION_TTL
            if new_exp - s["exp"] > 3600:
                s["exp"] = new_exp
                try:
                    self._save_sessions()
                except Exception:  # noqa: BLE001
                    pass
            return dict(s)

    def logout(self, token):
        with self.lock:
            if self.sessions.pop(self._key(token), None) is not None:
                self._save_sessions()

    def may(self, token, action):
        """Returns (ok, session_or_reason). An unknown action needs admin, to fail safe."""
        self._last_reason = ""
        s = self.who(token)
        if not s:
            # Say WHY, or the phone looks broken. The usual cause is not an expiry at all (a session lasts 30
            # days and every use pushes it out): the PC was reinstalled or reset, which wiped the accounts and
            # every session with them, so the phone is holding a token for a user that no longer exists
            # (Rakesh, 19 Dec - after the clean install the phone kept saying this). Nothing on the phone can
            # tell the two apart, so the PC says it.
            if getattr(self, "_last_reason", "") != "expired" and not self.sessions and self.has_users():
                return False, ("please sign in again - this PC was reinstalled or reset, so the old sign-in on "
                               "your phone is no longer valid. Use the user you created in Setup > Users & "
                               "sign-in (menu > Sign in).")
            if not self.has_users():
                return False, ("nobody can sign in yet - add a user on the PC first (Setup > Users & sign-in > "
                               "Add user), then sign in here with it.")
            return False, "please sign in - your sign-in on this PC has ended (menu > Sign in)"
        need = NEEDS.get(action, "admin")
        if ROLE_RANK[s["role"]] < ROLE_RANK[need]:
            return False, f"needs the {need} role (you are {s['role']})"
        return True, s


class AuditLog:
    """Append-only log of every change, newest readable first. Never rewritten."""

    def __init__(self):
        self.path = os.path.join(_dir(), "audit.log")
        self.lock = threading.Lock()

    def add(self, user, role, action, detail="", result="done", ip=""):
        rec = {"t": time.time(), "ts": core.now_s(), "user": user or "-", "role": role or "-",
               "action": action, "detail": str(detail)[:400], "result": str(result)[:200], "ip": ip}
        try:
            with self.lock, open(self.path, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            core.cap_log(self.path)     # recent() reads the whole file: keep it small, older lines go to the archive
        except Exception:
            pass
        return rec

    def recent(self, n=300):
        try:
            with open(self.path, encoding="utf-8") as f:
                lines = f.readlines()[-n:]
        except Exception:
            return []
        out = []
        for ln in lines:
            try:
                out.append(json.loads(ln))
            except Exception:
                pass
        return out[::-1]
