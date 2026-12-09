"""nd_threatbrain.py - the office-wide threat memory on the Network Doctor (IT) PC.

This complements nd_brain.py: nd_brain NAMES problems and picks fixes (a learning text model); this module is the
shared memory of CONFIRMED THREAT SIGNATURES across the office. Rakesh, 9 Dec: "the fixer's AI/ML brain will be
better and better with patterns and logs." Each PC's agent has a LOCAL learning baseline (what is normal there)
and writes a small brainlog-<PC>.csv every time it confirms and auto-cleans a real threat. This module reads
every PC's brainlog, builds one office-wide list of confirmed-bad signatures, and writes it back to the share so
every PC recognises a threat the moment ANY one PC has seen it - the whole office gets smarter from each catch.

Pure logic over files (no Windows calls, no network), so it is safe to call any time and easy to test.
Privacy: signatures are program identities (name + folder-kind) and SHA-256 hashes only - never file contents.

Files:
  reads : brainlog-<PC>.csv   (time,pc,key,sha,name,score,action) written by each agent
  writes: <share>/brain/brain-bad.txt   one confirmed-bad signature per line (agents pull this)
          <share>/brain/brain-ok.txt    signatures IT marked safe (never auto-flagged again)
"""
import csv
import glob
import os
import time

# A signature must be this confident before the brain teaches every PC to treat it as bad on sight.
MIN_SCORE = 5
# How long a learned-bad signature is remembered (days). Old one-offs age out so the list stays meaningful.
REMEMBER_DAYS = 120


def _dirs(folder):
    if isinstance(folder, (list, tuple)):
        return [f for f in folder if f]
    return [folder] if folder else []


def _brainlog_files(folder):
    """Every brainlog-*.csv across the agent folder(s), de-duplicated by name (largest wins - they only grow)."""
    best = {}
    for d in _dirs(folder):
        for p in glob.glob(os.path.join(d, "brainlog-*.csv")):
            key = os.path.basename(p).lower()
            try:
                size = os.path.getsize(p)
            except OSError:
                continue
            if key not in best or size > best[key][0]:
                best[key] = (size, p)
    return [p for _, p in best.values()]


def _rows(path):
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace", newline="") as f:
            for r in csv.DictReader(f):
                yield r
    except OSError:
        return


def learned_bad(folder, now=None, min_score=MIN_SCORE, remember_days=REMEMBER_DAYS):
    """The office-wide set of confirmed-bad signatures, newest activity first. Each entry:
    {sig, sha, name, pcs:set, hits, last}. A signature is any PC's brainlog 'key' (program identity) or its SHA."""
    now = now or time.time()
    cut = now - remember_days * 86400
    by = {}
    for path in _brainlog_files(folder):
        for r in _rows(path):
            try:
                key = (r.get("key") or "").strip().lower()
                sha = (r.get("sha") or "").strip().lower()
                sig = key or sha
                if not sig:
                    continue
                try:
                    score = int(float(r.get("score") or 0))
                except (TypeError, ValueError):
                    score = 0
                if score < min_score:
                    continue
                t = (r.get("time") or "").strip()
                try:
                    secs = time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    secs = now
                if secs < cut:
                    continue
                g = by.get(sig)
                if not g:
                    g = by[sig] = {"sig": sig, "sha": sha, "name": (r.get("name") or "").strip(),
                                   "pcs": set(), "hits": 0, "last": secs}
                pc = (r.get("pc") or "").strip().upper()
                if pc:
                    g["pcs"].add(pc)
                g["hits"] += 1
                g["last"] = max(g["last"], secs)
                if sha and not g["sha"]:
                    g["sha"] = sha
            except Exception:  # noqa: BLE001 - one bad row must never break the brain
                continue
    return sorted(by.values(), key=lambda g: -g["last"])


def _read_lines(path):
    try:
        with open(path, "r", encoding="utf-8-sig", errors="replace") as f:
            return [ln.strip().lower() for ln in f if ln.strip()]
    except OSError:
        return []


def write_shared_brain(folder, share, now=None):
    """Build brain-bad.txt from every PC's brainlog and write it (plus keep brain-ok.txt) into <share>/brain so
    the agents pull it. Signatures IT has marked safe (brain-ok.txt) are never written as bad. Returns the count
    of bad signatures published. Safe to call repeatedly; creates the brain folder if missing."""
    if not share:
        return 0
    bdir = os.path.join(share, "brain")
    try:
        os.makedirs(bdir, exist_ok=True)
    except OSError:
        return 0
    ok = set(_read_lines(os.path.join(bdir, "brain-ok.txt")))
    bad = []
    seen = set()
    for g in learned_bad(folder, now=now):
        for sig in (g["sig"], g["sha"]):
            s = (sig or "").strip().lower()
            if s and s not in ok and s not in seen:
                seen.add(s)
                bad.append(s)
    tmp = os.path.join(bdir, "brain-bad.txt.tmp")
    dst = os.path.join(bdir, "brain-bad.txt")
    try:
        with open(tmp, "w", encoding="ascii", errors="replace") as f:
            f.write("\n".join(bad) + ("\n" if bad else ""))
        os.replace(tmp, dst)
    except OSError:
        return 0
    return len(bad)


def mark_safe(share, sig):
    """IT dismissed a detection as a false alarm: remember it in brain-ok.txt so no PC flags it again. Also drops
    it from brain-bad.txt immediately. sig is a program key or a SHA-256 (lower-cased)."""
    sig = (sig or "").strip().lower()
    if not share or not sig:
        return False
    bdir = os.path.join(share, "brain")
    try:
        os.makedirs(bdir, exist_ok=True)
    except OSError:
        return False
    okp = os.path.join(bdir, "brain-ok.txt")
    ok = set(_read_lines(okp))
    if sig not in ok:
        try:
            with open(okp, "a", encoding="ascii", errors="replace") as f:
                f.write(sig + "\n")
        except OSError:
            return False
    badp = os.path.join(bdir, "brain-bad.txt")
    bad = [s for s in _read_lines(badp) if s != sig]
    try:
        with open(badp, "w", encoding="ascii", errors="replace") as f:
            f.write("\n".join(bad) + ("\n" if bad else ""))
    except OSError:
        pass
    return True


def summary(folder, now=None):
    """One plain line for the app: how much the threat memory has learned."""
    bad = learned_bad(folder, now=now)
    if not bad:
        return "No office-wide threats confirmed yet - each PC is still learning what is normal."
    pcs = len({p for g in bad for p in g["pcs"]})
    return ("Learned %d threat pattern(s) across %d PC(s); every PC now stops these the moment any one PC sees them."
            % (len(bad), pcs))
