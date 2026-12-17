"""Remote desktop through the Network Doctor agent (Rakesh, 17 Dec).

A full view + control + file + command remote-desktop, like AnyDesk/UltraViewer, but built into the agent so there
is nothing extra to install and it auto-updates. This module is the SERVER-SIDE brain that runs inside the IT PC's
Network Doctor app. It holds, per target PC:

  - the latest screen frame the agent posted (so the IT app can draw it),
  - a queue of input events (mouse/keyboard) the IT app wants the agent to perform,
  - file-transfer staging (both ways),
  - a queue of commands (e.g. run "Fix my PC"),
  - a per-session token, an allow-list of controllable PCs, and an audit log.

SECURITY (the whole point - a control channel into company PCs is the most dangerous thing in the app):
  - A PC can be VIEWED only while IT has opened a session for it; it can be CONTROLLED only if it is ALSO on the
    allow-list AND control is explicitly enabled for that session. No PC is controllable by default.
  - Every session has a random token. The agent must present it (on top of the existing X-ND-Report key) to pull
    input/commands or post frames, so a stale agent can't be driven and frames can't be injected by anyone else.
  - Every session (view/control/file/command) is written to an audit log: which PC, who, when, how long, what was
    done. The controlled PC also shows a visible banner (driven by a flag the agent reads) so the user always knows.
  - A session auto-expires after idle, so a forgotten session can't be left open.

The actual screen capture and input injection happen in the PowerShell agent; this module never touches a screen.
Thread-safe: the HTTP server (agent posts) and the UI (IT app) both call in.
"""
import json
import os
import secrets
import threading
import time

import nd_core as core

_IDLE_TIMEOUT = 120        # a session with no agent contact and no IT activity for this long is closed
_FRAME_MAX = 4_000_000     # a single frame never exceeds this (safety cap)
_INPUT_MAX = 500           # most queued input events held for one pull
_AUDIT_MAX = 2000          # audit lines kept in memory / on disk


def _now():
    return time.time()


class Session:
    """One live remote-desktop session to one PC."""

    __slots__ = ("pc", "token", "control", "started", "last_frame_t", "last_input_t", "last_agent_t",
                 "frame", "frame_meta", "inputs", "commands", "who", "files_to_pc", "files_from_pc", "note")

    def __init__(self, pc, control, who=""):
        self.pc = pc
        self.token = secrets.token_urlsafe(18)
        self.control = bool(control)
        self.who = who or ""
        self.started = _now()
        self.last_frame_t = 0.0
        self.last_input_t = 0.0
        self.last_agent_t = 0.0
        self.frame = None            # bytes of the latest JPEG
        self.frame_meta = {}         # {w,h,app,title,t}
        self.inputs = []             # queued input events for the agent to perform
        self.commands = []           # queued commands (e.g. {"cmd":"fix"})
        self.files_to_pc = []        # [{name, bytes}] staged to push to the PC
        self.files_from_pc = {}      # {name: bytes} pulled from the PC
        self.note = ""

    def alive(self):
        last = max(self.started, self.last_frame_t, self.last_input_t, self.last_agent_t)
        return (_now() - last) < _IDLE_TIMEOUT

    def info(self):
        return {"pc": self.pc, "control": self.control, "started": self.started,
                "age": round(_now() - self.started), "has_frame": self.frame is not None,
                "last_frame_age": round(_now() - self.last_frame_t) if self.last_frame_t else None,
                "fps_ok": bool(self.last_frame_t and _now() - self.last_frame_t < 5)}


class RemoteDesktop:
    def __init__(self, data_dir=None):
        self.lock = threading.RLock()
        self.sessions = {}                       # pc -> Session
        self.dir = data_dir or core.DATA_DIR
        self.allow_path = os.path.join(self.dir, "rd_allowlist.json")
        self.audit_path = os.path.join(self.dir, "rd_audit.log")
        self.allow = self._load_allow()         # set of PC names allowed to be CONTROLLED

    # ---- allow-list (which PCs may be controlled) ----
    def _load_allow(self):
        try:
            with open(self.allow_path, encoding="utf-8") as f:
                return set(json.load(f))
        except Exception:  # noqa: BLE001
            return set()

    def _save_allow(self):
        try:
            os.makedirs(self.dir, exist_ok=True)
            with open(self.allow_path + ".tmp", "w", encoding="utf-8") as f:
                json.dump(sorted(self.allow), f)
            os.replace(self.allow_path + ".tmp", self.allow_path)
        except Exception:  # noqa: BLE001
            pass

    def set_allowed(self, pc, allowed):
        with self.lock:
            if allowed:
                self.allow.add(pc)
            else:
                self.allow.discard(pc)
                s = self.sessions.get(pc)
                if s:
                    s.control = False       # revoke control on a live session immediately
            self._save_allow()
            self._audit(pc, "allow " + ("on" if allowed else "off"), self._whoami())

    def is_allowed(self, pc):
        with self.lock:
            return pc in self.allow

    def allowed_list(self):
        with self.lock:
            return sorted(self.allow)

    # ---- audit ----
    def _whoami(self):
        return "IT"

    def _audit(self, pc, what, who=""):
        line = "%s\t%s\t%s\t%s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), pc, who or "IT", what)
        try:
            os.makedirs(self.dir, exist_ok=True)
            with open(self.audit_path, "a", encoding="utf-8") as f:
                f.write(line)
        except Exception:  # noqa: BLE001
            pass

    def audit_tail(self, n=200):
        try:
            with open(self.audit_path, encoding="utf-8") as f:
                return f.readlines()[-n:]
        except Exception:  # noqa: BLE001
            return []

    # ---- sessions (opened by the IT app) ----
    def open(self, pc, control=False, who=""):
        """Open a session to a PC. control=True is honoured only if the PC is on the allow-list."""
        with self.lock:
            if control and pc not in self.allow:
                control = False
            s = Session(pc, control, who)
            self.sessions[pc] = s
            self._audit(pc, "open " + ("control" if control else "view"), who)
            return {"pc": pc, "token": s.token, "control": s.control}

    def close(self, pc):
        with self.lock:
            s = self.sessions.pop(pc, None)
            if s:
                self._audit(pc, "close (%.0fs)" % (_now() - s.started), s.who)
                return True
            return False

    def set_control(self, pc, on):
        with self.lock:
            s = self.sessions.get(pc)
            if not s:
                return False
            if on and pc not in self.allow:
                return False
            s.control = bool(on)
            self._audit(pc, "control " + ("on" if on else "off"), s.who)
            return True

    def _get(self, pc, token):
        s = self.sessions.get(pc)
        if not s or token != s.token:
            return None
        return s

    def prune(self):
        with self.lock:
            dead = [pc for pc, s in self.sessions.items() if not s.alive()]
            for pc in dead:
                self.sessions.pop(pc, None)
                self._audit(pc, "closed (idle)")
            return dead

    def active(self):
        with self.lock:
            self.prune()
            return {pc: s.info() for pc, s in self.sessions.items()}

    def session_token(self, pc):
        with self.lock:
            s = self.sessions.get(pc)
            return s.token if s else None

    # ---- agent side: the PC agent polls what to do, and posts frames back ----
    def agent_poll(self, pc, token):
        """The agent asks: am I in a session, should I stream, am I being controlled, and what input/commands are
        queued? Returns a small dict the agent acts on. Clears the input/command queues it hands out."""
        with self.lock:
            s = self._get(pc, token)
            if not s:
                return {"active": False}
            s.last_agent_t = _now()
            inputs, s.inputs = s.inputs, []
            commands, s.commands = s.commands, []
            files, s.files_to_pc = s.files_to_pc, []
            return {"active": True, "stream": True, "control": s.control, "banner": True,
                    "inputs": inputs, "commands": commands,
                    "files": [{"name": f["name"], "b64": f["b64"]} for f in files],
                    "pull": s.note == "pull"}

    def agent_frame(self, pc, token, data, meta=None):
        with self.lock:
            s = self._get(pc, token)
            if not s or not data or len(data) > _FRAME_MAX:
                return False
            s.frame = data
            s.frame_meta = meta or {}
            s.frame_meta["t"] = _now()
            s.last_frame_t = _now()
            return True

    def agent_file_up(self, pc, token, name, data):
        """The agent uploads a file pulled FROM the PC."""
        with self.lock:
            s = self._get(pc, token)
            if not s:
                return False
            s.files_from_pc[name] = data
            self._audit(pc, "file from PC: %s (%d bytes)" % (name, len(data)), s.who)
            return True

    # ---- IT app side ----
    def latest_frame(self, pc):
        with self.lock:
            s = self.sessions.get(pc)
            if not s or s.frame is None:
                return None, {}
            return s.frame, dict(s.frame_meta)

    def queue_input(self, pc, events):
        """events: list of dicts like {"t":"move","x":..,"y":..}, {"t":"click","btn":"left","x","y"},
        {"t":"key","vk":..,"down":true}, {"t":"text","s":".."}, {"t":"scroll","dy":..}."""
        with self.lock:
            s = self.sessions.get(pc)
            if not s or not s.control:
                return False
            s.inputs.extend(events[:_INPUT_MAX])
            del s.inputs[:-_INPUT_MAX]
            s.last_input_t = _now()
            return True

    def queue_command(self, pc, cmd, args=None):
        with self.lock:
            s = self.sessions.get(pc)
            if not s or not s.control:
                return False
            s.commands.append({"cmd": cmd, "args": args or {}})
            self._audit(pc, "command: %s %s" % (cmd, json.dumps(args or {})), s.who)
            return True

    def push_file(self, pc, name, b64):
        """Stage a file (base64 text) to send TO the PC on the agent's next poll."""
        with self.lock:
            s = self.sessions.get(pc)
            if not s or not s.control:
                return False
            s.files_to_pc.append({"name": name, "b64": b64})
            self._audit(pc, "file to PC: %s" % name, s.who)
            return True

    def take_file_from_pc(self, pc, name):
        with self.lock:
            s = self.sessions.get(pc)
            if not s:
                return None
            return s.files_from_pc.pop(name, None)

    def request_pull(self, pc, note="pull"):
        with self.lock:
            s = self.sessions.get(pc)
            if not s or not s.control:
                return False
            s.note = note
            return True
