r"""nd_agentdrop.py - receive the PC agents' report files over the app's own LAN port (pure logic, no sockets).

Why (Rakesh, 30 Nov: "i just installed the cmd in a pc but can't find it"). The agent runs as SYSTEM and wrote
its reports only to the shared folder \\<IT-PC>\LeakLog. On a workgroup network another PC's SYSTEM account is
an anonymous visitor to that share, and Windows 10/11 refuse anonymous visitors - so nothing ever arrived (his
C:\LeakLog was empty) and the PC never showed up. Opening the share to anonymous users would weaken the IT PC,
so instead the agent now ALSO posts the same files to the port the phone app already uses (8787, LAN only).

What is accepted - and nothing else:
  * only from the LAN, only with the report key written into the setup file;
  * only the report files the agent writes: pc-<PC>.json and conn-/leak-/auth-/key-/health-<PC>-<yyyymm>.csv;
  * a .json must be a JSON object and is replaced whole; a .csv only ever grows, in order (the sender states
    the offset it is continuing from - a repeated or out-of-order piece is refused and the sender is told the
    real size, so an interrupted upload resumes exactly where it stopped and never duplicates a line);
  * size caps per piece, per file and on the number of files, so a rogue sender cannot fill the disk.
The files land in the app's own data folder, which the existing readers (nd_endpoint) already read.
"""
from __future__ import annotations

import json
import os
import re
import threading

NAME = re.compile(r"^(pc|usage|histlog|prog|conn|leak|auth|key|health|report|NetworkDoctor)-[A-Za-z0-9][A-Za-z0-9_.\-]{0,62}\.(json|csv|txt)$")
MAX_PIECE = 512 * 1024              # one request
MAX_JSON = 256 * 1024
MAX_CSV = 64 * 1024 * 1024          # one month of one PC is a few MB; 64 MB is a runaway sender
MAX_FILES = 1500
_LOCK = threading.Lock()


def valid_name(name):
    m = NAME.match(str(name or ""))
    if not m or ".." in name:
        return False
    # The .json names are pc-*.json and usage-*.json (full replace); everything else is a .csv (append-only).
    return (m.group(1) in ("pc", "usage")) == (m.group(2) == "json")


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
    path = os.path.join(folder, name)
    with _LOCK:
        try:
            os.makedirs(folder, exist_ok=True)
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
                if not isinstance(data, dict) or not data.get("hostname"):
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
