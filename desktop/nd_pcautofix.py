# -*- coding: utf-8 -*-
"""Automatic PC repairs for problems the app used to only report (Rakesh, 11 Dec: "fix many issues which are
showing but not auto fixing like SSD errors, malware found").

Pure logic, no Tk and no network, so it is unit-tested. NetworkDoctor calls plan() from its 5-minute sweep and
queues each returned job for the PC's agent, and match_results() to read back what the agent did.

Only two repairs run on their own, because both are Windows' own protective repairs that remove nothing of the
user's:
  * a disk / file-system / SSD error  -> "fix-disk-auto": an online spot-fix now, and a file-system check
    (chkdsk) at the PC's next restart. Unlike the manual "Free & check disk" it deletes NO temp files, and if
    the disk itself is wearing out it only warns (a deep check would stress a dying disk).
  * malware / a rogue program / a breach -> "fix-security": firewall and Defender real-time on, Windows Update
    allowed, and a Defender quick scan. Anything Defender removes goes to its own quarantine, which can be
    restored from Windows Security > Protection history.
Blue-screen repair (SFC+DISM, minutes of heavy disk work), "fix slow" (restarts Explorer/services) and "free
CPU/RAM" stay one-press buttons: they can interrupt someone's work, so a person chooses the moment.
Each PC gets each repair at most once a day, and every queued repair is written to a log.
"""
import json
import os
import time

# manual job (from the app's issue->fix map) -> the job the app may queue automatically, with a plain label
AUTO_JOBS = {
    "fix-disk": ("fix-disk-auto", "Disk repair"),
    "fix-security": ("fix-security", "Security clean"),
}
# the agent's health-row kind that carries each automatic job's result
RESULT_KIND = {"fix-disk-auto": "fix_disk", "fix-security": "fix_security"}
COOLDOWN = 24 * 3600          # one automatic run of a job per PC per day
TRYING = "trying: "
DONE = "done: "


def pc_of(alert):
    """The PC an alert is about: its own 'pc' field, or the 'PCNAME: ...' head of its text (as the phone does)."""
    pc = (alert.get("pc") or "").strip()
    if pc:
        return pc
    text = alert.get("text") or ""
    if ":" in text:
        head = text.split(":", 1)[0].strip()
        if head and len(head) <= 40 and " " not in head.strip("- "):
            return head
    return ""


def plan(alerts, kind_of, verdict_of, issue_fix, history, now=None, cooldown=COOLDOWN):
    """Which automatic repairs to queue now.

    alerts      open alerts (dicts with id, text, status, optional pc / autofix)
    kind_of     alert -> its kind ('disk_errors', 'malware', ...)
    verdict_of  alert -> 'genuine' / 'likely_false' / 'check'
    issue_fix   the app's kind -> (manual job, label) map
    history     {"PC|job": last queued epoch} - persisted by the caller
    Returns [{"pc", "job", "label", "ids", "kinds"}], one per PC and job, with the alerts it covers."""
    now = now or time.time()
    out = {}
    for a in alerts:
        if a.get("status") != "open":
            continue
        if str(a.get("autofix") or "").startswith(TRYING):
            continue                                   # already being repaired
        try:
            kind = kind_of(a) or ""
        except Exception:  # noqa: BLE001 - one odd alert must not stop the rest
            continue
        manual = (issue_fix.get(kind) or (None, None))[0]
        if manual not in AUTO_JOBS:
            continue
        pc = pc_of(a)
        if not pc:
            continue                                   # nothing to send the repair to
        try:
            if verdict_of(a) == "likely_false":
                continue                               # the false-alarm sweep closes those instead
        except Exception:  # noqa: BLE001
            pass
        job, label = AUTO_JOBS[manual]
        key = "%s|%s" % (pc.upper(), job)
        last = history.get(key)
        if last and now - float(last) < cooldown:
            continue
        g = out.setdefault(key, {"pc": pc, "job": job, "label": label, "ids": [], "kinds": []})
        g["ids"].append(a["id"])
        if kind not in g["kinds"]:
            g["kinds"].append(kind)
    return list(out.values())


def autofix_state(af):
    """The plain handling-state word the phone understands ('trying' / 'done') for a stored autofix value."""
    af = str(af or "")
    for word in ("trying", "done"):
        if af == word or af.startswith(word + ": "):
            return word
    return af


def trying_note(item, now=None):
    return "%s%s queued on %s at %s (automatic)" % (
        TRYING, item["label"], item["pc"], time.strftime("%d %b %H:%M", time.localtime(now or time.time())))


def match_results(pending, health_rows):
    """Read back what the agents did. pending = {alert_id: {"pc", "job", "t"}}; health_rows = the agents' rows
    (pc, kind, severity, detail, t), any order. Returns {alert_id: (ok, detail)} for every pending repair whose
    result row is newer than when it was queued. ok is False when the agent still warns (e.g. a wearing disk)."""
    best = {}
    for r in health_rows:
        k = ((r.get("pc") or "").upper(), r.get("kind") or "")
        if k not in best or r.get("t", 0) > best[k].get("t", 0):
            best[k] = r
    out = {}
    for aid, p in pending.items():
        r = best.get(((p.get("pc") or "").upper(), RESULT_KIND.get(p.get("job"), "")))
        if r and r.get("t", 0) >= p.get("t", 0) - 60:   # small allowance for the PC's clock
            ok = (r.get("severity") or "").lower() in ("ok", "info", "")
            out[aid] = (ok, r.get("detail") or "")
    return out


def closes_alert(job, ok, detail):
    """Whether a finished automatic repair may close its alert. Only a disk repair the agent says is finished NOW
    (repaired online, or the file system is already healthy) closes it. A repair waiting for a restart, a wearing
    disk, and every security clean leave the alert open with the result written on it: a confirmed breach or virus
    stays for a person to decide (quarantine/clean), as the app's own rule says (Rakesh, 11 Dec)."""
    if not ok or job != "fix-disk-auto":
        return False
    d = (detail or "").lower()
    return ("done now" in d or "already healthy" in d) and "next restart" not in d


def log_line(path, item, now=None):
    """Append one queued repair to the auto-fix log (JSON lines). Never raises."""
    try:
        with open(path, "a", encoding="utf-8") as f:
            f.write(json.dumps({"t": int(now or time.time()), "pc": item["pc"], "job": item["job"],
                                "label": item["label"], "kinds": item["kinds"], "alerts": item["ids"],
                                "by": "auto"}) + "\n")
        import nd_core
        nd_core.cap_log(path)           # read_log reads the whole file: older lines move to the archive file
    except Exception:  # noqa: BLE001
        pass


def read_log(path, n=200):
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.readlines()[-n:]
    except Exception:  # noqa: BLE001
        return []
    out = []
    for ln in lines:
        try:
            out.append(json.loads(ln))
        except ValueError:
            continue
    return out


def default_log_path(data_dir):
    return os.path.join(data_dir, "pc-autofix-log.jsonl")
