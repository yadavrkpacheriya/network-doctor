r"""nd_agentdrop.py - receive the PC agents' report files over the app's own LAN port (pure logic, no sockets).

Why (Rakesh, 30 Nov: "i just installed the cmd in a pc but can't find it"). The agent runs as SYSTEM and wrote
its reports only to the shared folder \\<IT-PC>\LeakLog. On a workgroup network another PC's SYSTEM account is
an anonymous visitor to that share, and Windows 10/11 refuse anonymous visitors - so nothing ever arrived (his
C:\LeakLog was empty) and the PC never showed up. Opening the share to anonymous users would weaken the IT PC,
so instead the agent now ALSO posts the same files to the port the phone app already uses (8787, LAN only).

What is accepted - and nothing else:
  * only from the LAN, only with the report key written into the setup file;
  * only the report files the agent writes: pc-/usage-/prog-<PC>.json and conn-/leak-/auth-/key-/health-<PC>-<yyyymm>.csv;
  * a .json must be a JSON object and is replaced whole; a .csv only ever grows, in order (the sender states
    the offset it is continuing from - a repeated or out-of-order piece is refused and the sender is told the
    real size, so an interrupted upload resumes exactly where it stopped and never duplicates a line);
  * size caps per piece, per file and on the number of files, so a rogue sender cannot fill the disk.
The files land in the app's own data folder, which the existing readers (nd_endpoint) already read.
"""
from __future__ import annotations

import collections
import json
import os
import re
import threading
import time

NAME = re.compile(r"^(pc|usage|histlog|activity|screennames|events|prog|conn|leak|auth|key|health|heal|report|NetworkDoctor)-[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}\.(json|csv|txt)$")
# 8.20 (Rakesh, 11 Dec: "I can't see screenshot in my phone till now"): the agent's screenshots, its day timeline
# and the browsing log now arrive here too - before, they went only to the shared folder that has never worked in
# this office. They are monitoring records, so they are stored straight in the owner-only private subfolder.
SHOT = re.compile(r"^shot-[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}\.jpg$")
PRIVATE = ("histlog", "activity", "screennames", "events")
JSON_KINDS = ("pc", "usage", "prog")   # replaced whole; every other report kind only grows
MAX_SHOTS = 4000                    # a rolling store: the oldest screenshots go first beyond this
MAX_PIECE = 512 * 1024              # one request
MAX_JSON = 512 * 1024               # = one piece: usage-<PC>.json carries up to 500 history rows (agent 2.9.14+)
MAX_CSV = 64 * 1024 * 1024          # one month of one PC is a few MB; 64 MB is a runaway sender
MAX_FILES = 1500
_LOCK = threading.Lock()


def valid_name(name):
    if SHOT.match(str(name or "")) and ".." not in name:
        return True
    m = NAME.match(str(name or ""))
    if not m or ".." in name:
        return False
    if m.group(1) in ("activity", "screennames", "events") and m.group(2) != "csv":
        return False
    # The .json names are pc-*.json, usage-*.json and prog-*.json (full replace); everything else is a .csv/.txt
    # (append-only). prog-*.json (Fix my PC progress) was REFUSED here since 7.43 while the agent kept sending it:
    # the refusal carries no "size", so the agent's Sync-Http counted it as "the app is unreachable", abandoned the
    # whole pass at that file (report-/usage- after it were never sent) and backed off ~5 min every time - on every
    # PC that had run Fix my PC in the last 35 days (Rakesh, 14 Dec: "still many devices are showing stale").
    return (m.group(1) in JSON_KINDS) == (m.group(2) == "json")


def is_private(name):
    return bool(SHOT.match(name)) or name.split("-", 1)[0] in PRIVATE


def _private_folder(folder):
    d = os.path.join(folder, "private")
    if not os.path.isdir(d):
        os.makedirs(d, exist_ok=True)
        try:
            import nd_endpoint
            nd_endpoint.lock_dir(d)        # owner-only, as soon as it exists
        except Exception:  # noqa: BLE001
            pass
    return d


# The rolling screenshot store, kept in memory (14 Dec, lighter app). Every PC in use sends a screenshot a minute,
# and each one used to list the whole private folder and stat() every one of the ~4000 screenshots to find the
# oldest - holding the lock every agent upload waits on. The folder is now listed once (and again every
# _SHOT_RESCAN s, to see files removed by the 7-day clean-up or by hand); each new shot only appends to that list.
# The same screenshots are kept as before: the newest MAX_SHOTS, oldest removed first.
_SHOT_RESCAN = 600
_shot_index = {}                    # folder -> {"q": deque of names oldest first, "names": set, "t": listed at}


def _shot_list(d, now):
    ix = _shot_index.get(d)
    if ix is None or now - ix["t"] > _SHOT_RESCAN:
        shots = []
        with os.scandir(d) as it:
            for e in it:
                if SHOT.match(e.name):
                    try:
                        shots.append((e.stat().st_mtime, e.name))
                    except OSError:
                        continue
        shots.sort()
        ix = _shot_index[d] = {"q": collections.deque(n for _, n in shots), "names": {n for _, n in shots},
                               "t": now}
    return ix


def _prune_shots(d, now=None):
    """Make room for one more screenshot: remove the oldest while MAX_SHOTS or more are stored."""
    now = time.time() if now is None else now
    try:
        ix = _shot_list(d, now)
        q, names = ix["q"], ix["names"]
        while len(q) >= MAX_SHOTS:
            n = q.popleft()
            names.discard(n)
            try:
                os.remove(os.path.join(d, n))
            except FileNotFoundError:
                pass                        # already gone (7-day clean-up): the slot is free anyway
    except OSError:
        _shot_index.pop(d, None)            # list it again next time


def _shot_added(d, name):
    ix = _shot_index.get(d)
    if ix is not None and name not in ix["names"]:
        ix["q"].append(name)
        ix["names"].add(name)


def accept(folder, name, offset, replace, body):
    """Store one piece. Returns (http_status, answer_dict). The answer always carries the file's real "size"
    when the name was valid, so the sender can line itself up again after any refusal."""
    if not valid_name(name):
        return 400, {"error": "name not accepted"}
    body = bytes(body or b"")
    if len(body) > MAX_PIECE:
        return 413, {"error": "piece too large"}
    try:
        offset = int(offset or 0)
    except (TypeError, ValueError):
        return 400, {"error": "bad offset"}
    with _LOCK:
        try:
            os.makedirs(folder, exist_ok=True)
            if is_private(name):
                folder = _private_folder(folder)
            path = os.path.join(folder, name)
            if SHOT.match(name):
                # a whole JPEG in one piece, never appended to
                if not replace or offset != 0 or body[:2] != b"\xff\xd8":
                    return 400, {"error": "not a screenshot", "size": 0}
                fresh = not os.path.isfile(path)
                if fresh:
                    _prune_shots(folder)
                tmp = path + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(body)
                os.replace(tmp, path)
                if fresh:
                    _shot_added(folder, name)
                return 200, {"size": len(body)}
            exists = os.path.isfile(path)
            size = os.path.getsize(path) if exists else 0
            if not exists and len([n for n in os.listdir(folder) if NAME.match(n)]) >= MAX_FILES:
                return 507, {"error": "too many report files", "size": 0}
            if name.endswith(".json"):
                if len(body) > MAX_JSON:
                    return 413, {"error": "report too large", "size": size}
                try:
                    data = json.loads(body.decode("utf-8-sig"))
                except (ValueError, UnicodeDecodeError):
                    return 400, {"error": "not a report", "size": size}
                # pc-*.json names its PC as "hostname"; usage-/prog-*.json as "pc" (the agent has always written
                # them so) - requiring "hostname" of those silently threw every usage file away.
                kind = name.split("-", 1)[0]
                if not isinstance(data, dict) or not (data.get("hostname") or (kind != "pc" and data.get("pc"))):
                    return 400, {"error": "not a report", "size": size}
                tmp = path + ".tmp"
                with open(tmp, "wb") as f:
                    f.write(body)
                os.replace(tmp, path)
                return 200, {"size": len(body)}
            if replace:
                if offset != 0:
                    return 400, {"error": "replace starts at 0", "size": size}
                with open(path, "wb") as f:
                    f.write(body)
                return 200, {"size": len(body)}
            if offset != size:
                return 409, {"error": "out of step", "size": size}   # the sender continues from "size"
            if size + len(body) > MAX_CSV:
                return 413, {"error": "file full", "size": size}
            with open(path, "ab") as f:
                f.write(body)
            return 200, {"size": size + len(body)}
        except OSError as e:
            return 500, {"error": "could not store: " + str(e)[:80]}
