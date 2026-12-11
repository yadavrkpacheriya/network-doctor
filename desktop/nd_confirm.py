"""Confirmation rules: an alert fires only when a problem is seen more than once (Rakesh, 11 Dec: "Network Doctor
is making alerts without solid check").

Each check below used to raise its alert on ONE sample - one ARP packet, one traffic snapshot, one pair of camera
frames, one log line. A single sample is often a blip (a router's second MAC, an NVR pulling its cameras, a camera
that caches its snapshot for a few seconds). These helpers hold an alert back until the same sign is seen again
over a short time, so only confirmed problems reach the Alerts tab, the pop-up and the phone. They are pure (no
network, no Tk) so they are tested on their own.
"""
import re

# ---- ARP spoofing: a MAC claiming the router's IP ----
ARP_SPOOF_NEED = 5      # claims from the same MAC ...
ARP_SPOOF_SPAN = 10     # ... spread over at least this many seconds (one gratuitous ARP burst is not an attack)


def arp_spoof_step(rec, now, need=ARP_SPOOF_NEED, span=ARP_SPOOF_SPAN):
    """Count one more claim by a MAC. rec is that MAC's record (a dict, updated in place).
    Returns "confirmed" the first time the claims pass both bars, "again" once more at 10x the bar (it is still
    going on), otherwise None."""
    rec["n"] = rec.get("n", 0) + 1
    rec.setdefault("first", now)
    if not rec.get("fired"):
        if rec["n"] >= need and now - rec["first"] >= span:
            rec["fired"] = True
            return "confirmed"
        return None
    if rec["n"] == need * 10:
        return "again"
    return None


# ---- LAN scan / spreading: one device suddenly talking to many internal hosts ----
SCAN_NEED = 20          # distinct internal hosts
SCAN_JUMP = 8           # rise over the previous sample that starts a "spike"
SCAN_HOLD = 60          # seconds the spike must last before it is believed


def scan_step(rec, n, now, need=SCAN_NEED, jump=SCAN_JUMP, hold=SCAN_HOLD):
    """One traffic sample for one device: n = distinct internal hosts it talks to now. rec (dict, updated in
    place) remembers the previous count and when the spike began. Returns "port_scan" / "lateral" once when the
    spike has lasted `hold` seconds, else None. Dropping back under `need` ends the spike (and re-arms it)."""
    first = "prev" not in rec              # no earlier sample: nothing to rise from (a busy server is not a spike)
    prev = rec.get("prev", 0)
    rec["prev"] = n
    if n < need:
        rec.pop("since", None)
        rec.pop("fired", None)
        return None
    if "since" not in rec:
        if not first and n > prev + jump:
            rec["since"] = now
        return None
    if rec.get("fired") or now - rec["since"] < hold:
        return None
    rec["fired"] = True
    return "port_scan" if n >= 40 else "lateral"


def scan_hosts(src_category, hosts, category_of):
    """The hosts that count for a scan. A recorder (NVR/DVR) or camera pulling video from the office cameras is
    normal, not a scan, so camera-to-camera traffic is not counted for a camera-category source."""
    if src_category != "CCTV cameras / DVR / NVR":
        return set(hosts)
    return {h for h in hosts if category_of(h) != "CCTV cameras / DVR / NVR"}


# ---- router log lines that mean a real switching loop ----
# The old test also matched the bare word "loop" anywhere in a router log line (a script, a scheduler entry, a
# "foreach loop" error...) and raised a CRITICAL loop alert for it. Only the phrases routers really log for a loop.
_LOOP_RX = re.compile(
    r"own address as source|loop ?detected|loopback detected|loop[- ]?protect.*(?:disabl|detect)|probably a loop|looped packet"
    r"|loop found|bridge loop|loop guard",
    re.I)


def is_loop_log(text):
    return bool(_LOOP_RX.search(text or ""))


# ---- breach push to the phone ----
def breach_push_ok(verdict):
    """An URGENT "breach" phone push only for a finding the app itself judges genuine. A likely-false or
    unconfirmed ("check") finding stays in the Alerts list with its verdict but does not buzz the phone."""
    return verdict == "genuine"


# ---- camera picture (frozen / dark) ----
def camera_baseline_key(hour):
    """Day and night pictures differ a lot in size (night IR frames are grey and compress small), so each camera
    keeps a separate normal size for night (19:00-06:59) - a dark night frame is not 'covered'."""
    return "base_n" if (hour >= 19 or hour < 7) else "base"
