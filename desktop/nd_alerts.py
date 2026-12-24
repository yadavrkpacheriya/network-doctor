"""Alert history with priority, cause, fix and step-by-step troubleshooting (Network Doctor).

Every warning / problem the app raises is kept in alerts.json (last 3000), so nothing has to be
screenshotted: the Alerts tab lists them with time, priority and the fix, exports them to Excel / HTML,
and its Troubleshoot button fixes what can be fixed by commands (router or this PC) and gives numbered
steps for what needs hands on a cable, a switch or a device.
"""
import csv
import functools
import html
import ipaddress
import json
import os
import re
import threading
import time

import nd_reset as R

IP_RE = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
MAC_RE = re.compile(r"\b[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5}\b")
PRIO = {1: "P1 - fix now", 2: "P2 - fix today", 3: "P3 - this week", 4: "P4 - for information"}

# What each stored status MEANS to the user, in plain words (Rakesh, 15 Dec: "acknowledged" is unclear - say
# whether it's fixed or pending). The stored value never changes (so history and filters keep working); this is
# only how it is shown. "acknowledged" was the app's word for "we looked at it and it needs no action" - a false
# alarm, an environmental beacon, or a handled recurring lead - which is why it is shown as "Reviewed - no action".
STATUS_LABEL = {
    "open": "Needs action",            # pending - a real problem still waiting
    "fixed": "Fixed",                  # resolved by a fix
    "needs_you": "Needs you",          # a real condition software can't auto-fix (add RAM, replace disk) - stays visible
    "acknowledged": "Reviewed - no action",   # seen and closed as not needing a fix (false alarm / environmental)
    "contained": "Blocked (contained)",       # the device was quarantined / its internet cut
    "": "Needs action",
}

# Statuses that still want the user's attention (shown in "Real issues only").
NEEDS_ATTENTION = ("open", "needs_you")


def held_status(clear_everything):
    """What 'Fix all' must store for an alert it CANNOT fix by itself - a breach with real proof, a failing disk,
    a port forward only a person should close. Either way the row is CLOSED to a definite status, never left
    'open': an open row is re-counted by every later report, which is why the same rows sat on the list no matter
    how often Fix all was pressed (Rakesh, 19 Dec).
      plain Fix all           -> 'needs_you': still listed under "Real issues only" (you must act), but it stops
                                 re-opening and re-nagging.
      Fix & clear everything  -> 'acknowledged': off the alert list too, as that button promises; the condition
                                 itself is still shown on the Computers / Security pages with its verdict."""
    return "acknowledged" if clear_everything else "needs_you"


def status_label(status):
    """Plain-words version of a stored alert status string, for display only."""
    return STATUS_LABEL.get((status or "").lower(), str(status or "").title())


def status_text(x):
    """Plain-words status for one alert dict, using the CLOSE REASON to be honest about 'acknowledged':
      - a false alarm / environmental beacon -> 'Reviewed - false alarm' (truly nothing to do)
      - a real condition set aside to stop re-nagging (slow PC, worn disk, a PC-health finding) ->
        'Noted - needs you' (Fix all can't fix it automatically; you or hardware must act)
    This answers 'why didn't Fix all fix the acknowledged ones' - the false ones need no fix, and the real ones
    aren't an auto-fix: they're closed only so they stop nagging, and still need a person (Rakesh, 15 Dec)."""
    st = (x.get("status") or "").lower()
    if st == "needs_you":
        return "Needs you"
    if st != "acknowledged":
        return status_label(st)
    reason = (x.get("closed_reason") or "").lower()
    src = (x.get("source") or "").lower()
    false_words = ("false alarm", "environmental", "phone-home storm", "no proof", "unconfirmed", "likely_false")
    if any(w in reason for w in false_words) and "health" not in src:
        return "Reviewed - false alarm"
    # recurring real condition (PC health: slow/disk/RAM) acknowledged to stop nagging - still needs action
    return "Noted - needs you"
SEV_PRIO = {"critical": 1, "warning": 3, "info": 4}

# fixes Network Doctor may apply by itself (they only add a reservation or turn on a protection - nothing
# that can cut off a user or a camera, and nothing that loosens security). "mtu" was added once its fix
# (MSS clamping) got an Undo like the others: it only adds a passthrough firewall rule, never blocks or
# exposes anything. Kinds that block/expose a device (torrent, malware, exposed, rogue_dhcp, arp_spoof) or
# touch DNS/UPnP are deliberately NOT here - those can affect a real user or widen what reaches this
# network from outside, so they stay manual even with a clean track record.
AUTO_SAFE = {"dhcp_conflict", "multicast", "loop", "ip_conflict", "mtu", "dhcp_full", "dns", "smb_leak"}

# ---- DNS fix, hardened so it is safe to auto-apply ----
# Pointing the router at fast public DNS needs allow-remote-requests=yes (so LAN PCs can ask it). On a line
# with a public IP that could become an OPEN RESOLVER abusable from the internet. So this script ALSO blocks
# port 53 inbound on the WAN - and it FINDS the WAN by itself from the default route (works for PPPoE, VLAN or
# a plain ether WAN, so it is correct on any router, not just one). Both firewall rules are tagged "ND:" so
# Reset and the undo remove exactly them. If no WAN/default-route is found, it still blocks 53 on every
# non-bridge running interface as a safe fallback (LAN DNS keeps working; only outside-facing 53 is dropped).
DNS_FIX = (
    # Use the ISP's OWN DNS first (read from the PPPoE / DHCP-client link), then fast public DNS as a fallback.
    # Why ISP-first: some banking/UPI apps refuse to work ("Unsecured Network") when the Wi-Fi answers DNS from a
    # foreign server (1.1.1.1) that doesn't match a normal ISP path - they work on mobile data because that uses
    # the telecom's DNS. ISP-first removes that mismatch AND keeps the caching speed-up. If the ISP DNS can't be
    # read, fall back to public only (still faster than nothing). Rakesh, 27 Nov: app opens on mobile, not Wi-Fi.
    ':local isp ""\n'
    ':foreach p in=[/ip dhcp-client find where status=bound] do={ :set isp [/ip dhcp-client get $p dhcp-server] }\n'
    ':local pd [/ip dns get dynamic-servers]\n'
    ':if ([:len $pd] > 0) do={ :set isp $pd }\n'   # dynamic-servers = the ones the PPPoE/DHCP link pushed
    ':if ([:len $isp] > 0) do={ /ip dns set servers=($isp . ",1.1.1.1,8.8.8.8") allow-remote-requests=yes cache-size=4096KiB } '
    'else={ /ip dns set servers=1.1.1.1,8.8.8.8 allow-remote-requests=yes cache-size=4096KiB }\n'
    # make sure the PPPoE/DHCP link keeps handing us the ISP DNS (use-peer-dns) so ISP-first stays true
    ':do { /ip dhcp-client set [find] use-peer-dns=yes } on-error={}\n'
    ':do { /interface pppoe-client set [find] use-peer-dns=yes } on-error={}\n'
    ':do { /ip firewall filter remove [find where comment="ND: block DNS from WAN"] } on-error={}\n'
    ":local wan [/ip route get [find where dst-address=\"0.0.0.0/0\" and active=yes] interface]\n"
    ':if ([:len $wan] > 0) do={\n'
    '  /ip firewall filter add chain=input in-interface=$wan protocol=udp dst-port=53 action=drop '
    'comment="ND: block DNS from WAN"\n'
    '  /ip firewall filter add chain=input in-interface=$wan protocol=tcp dst-port=53 action=drop '
    'comment="ND: block DNS from WAN"\n'
    '} else={\n'
    '  /ip firewall filter add chain=input protocol=udp dst-port=53 src-address=!192.168.0.0/16 action=drop '
    'comment="ND: block DNS from WAN"\n'
    '  /ip firewall filter add chain=input protocol=tcp dst-port=53 src-address=!192.168.0.0/16 action=drop '
    'comment="ND: block DNS from WAN"\n'
    '}\n'
    "/ip dns cache flush\n"
)
# Undo removes only the two firewall rules this fix added (tagged ND). The DNS servers themselves are restored
# to the ISP value by the per-fix undo the app captures at apply-time (see _auto_fix dns path); removing the
# WAN block here never leaves the resolver exposed because allow-remote-requests is turned back with that.
DNS_UNDO = ':do { /ip firewall filter remove [find where comment="ND: block DNS from WAN"] } on-error={}\n'

# ---- SMB-to-internet block (safe to auto-apply) ----
# Windows file sharing (SMB 445, NetBIOS 137-139) must never leave the LAN. Outbound to the internet is always a
# data leak or malware (WannaCry/EternalBlue). This drops it on the WAN - found from the default route, so it
# works on PPPoE/VLAN/ether - and never touches PC-to-PC sharing inside the LAN. Tagged ND so Reset/undo remove it.
SMB_FIX = (
    ':do { /ip firewall filter remove [find where comment="ND: block SMB to internet"] } on-error={}\n'
    ":local wan [/ip route get [find where dst-address=\"0.0.0.0/0\" and active=yes] interface]\n"
    ':if ([:len $wan] > 0) do={\n'
    '  /ip firewall filter add chain=forward action=drop out-interface=$wan protocol=tcp dst-port=445,139 '
    'comment="ND: block SMB to internet"\n'
    '  /ip firewall filter add chain=forward action=drop out-interface=$wan protocol=udp dst-port=137,138 '
    'comment="ND: block SMB to internet"\n'
    '  /ip firewall filter add chain=input action=drop in-interface=$wan protocol=tcp dst-port=445,139 '
    'comment="ND: block SMB to internet"\n'
    '} else={\n'
    '  /ip firewall filter add chain=forward action=drop dst-address=!192.168.0.0/16 protocol=tcp '
    'dst-port=445,139 comment="ND: block SMB to internet"\n'
    '}\n'
)
SMB_UNDO = ':do { /ip firewall filter remove [find where comment="ND: block SMB to internet"] } on-error={}\n'

# What the one-click / automatic DHCP fix sends to the router: only two plain, safe commands - drop dynamic leases
# that are not bound (left-overs of phones that changed their private MAC) and keep the lease short so new
# left-overs clear in 30 minutes. WIDENING the pool is no longer done by a router script: the app measures the pool
# and sets the new range itself (nd_dhcp + NetworkDoctor._dhcp_heal), because the old script counted only dynamic
# leases, never saw the reserved ones, and so never widened anything in 88 runs (Rakesh, 30 Nov).
DHCP_RECLAIM = (
    ':do {/ip dhcp-server lease remove [find where dynamic=yes and status!=bound]} on-error={}\n'
    '/ip dhcp-server set [find] lease-time=30m\n'
)

# placed at the top of the forward chain (above FastTrack) - works on RouterOS 6 and 7
TOP = 'place-before=([/ip firewall filter find]->0)'


def _top_rule(rule):
    """A firewall rule at the top, or at the end when the list is empty (on-error)."""
    return f':do {{ /ip firewall filter add {rule} {TOP} }} on-error={{ /ip firewall filter add {rule} }}'


def _lan_cidr(net, lip):
    """The local network in CIDR form, so a block can keep LAN traffic. Uses the real network when known,
    otherwise a /24 around this PC's IP (true for almost every office / home network)."""
    if net and "/" in net:
        return net.strip()
    if lip:
        try:
            return str(ipaddress.ip_network(f"{lip}/24", strict=False))
        except Exception:
            pass
    return ""


def _no_internet(lan, comment, ip="", mac="", out=True, inp=False):
    """Router script that blocks a device's INTERNET traffic while keeping the local network working:
    it drops only packets whose other end is outside the LAN (dst-address=!LAN for outbound, src-address
    =!LAN for inbound). out=block the device reaching the internet; inp=block the internet reaching it
    (used for an exposed camera, so local viewing still works). Falls back to a plain forward drop when
    the LAN is unknown (intra-LAN traffic is bridged, so local use usually still works)."""
    sel = f"src-address={ip}" if ip else f"src-mac-address={mac}"
    rules = []
    if out:
        rules.append(f'chain=forward {sel} dst-address=!{lan} action=drop comment="{comment}"' if lan
                     else f'chain=forward {sel} action=drop comment="{comment}"')
    if inp and ip:
        rules.append(f'chain=forward dst-address={ip} src-address=!{lan} action=drop comment="{comment}"' if lan
                     else f'chain=forward dst-address={ip} action=drop comment="{comment}"')
    return "\n".join(_top_rule(r) for r in rules)


def _ip_of(text, skip=("255.255.255.255", "0.0.0.0")):
    for ip in IP_RE.findall(text or ""):
        if ip not in skip and not ip.startswith(("224.", "239.")):
            return ip
    return ""


_MONTHS = r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*"
_DATE_RES = (re.compile(r"\b\d{1,2}[ -]%s\b" % _MONTHS), re.compile(r"\b%s[ -]\d{1,2}\b" % _MONTHS))
# a number's unit goes with the number: "950 MB" / "3.2 GB", "1 day" / "3 days" are the same wording
_UNIT_RE = re.compile(r"(\d)\s*(?:[kmgt]i?b|bytes?|ms|secs?|seconds?|mins?|minutes?|hrs?|hours?|days?|weeks?"
                      r"|times|x)\b")
# a device named with its IP: "HR-PC (192.168.1.5)", "Hitesh - Accounts (192.168.0.57)" (usage names add the dept)
_DEV_RE = re.compile(r"([^\s:();,'\"]+(?:\s+-\s+[^\s():;,'\"\-][^():;,'\"]{0,30}?)?)\s*\((?:\d{1,3}\.){3}\d{1,3}\)")
_BF_KEY_RE = re.compile(r"\d+ failed logins? on (\S+?): account '([^']*)' from (\S+)")
# PC-health titles written "<problem> - <item>": the item (program, disk, kind of overload) IS the problem, so
# "PC is slow - chrome is using the CPU" and "PC is slow - not enough free memory" are two rows, not one
_ITEM_HEADS = ("pc is slow", "pc is slow after login", "the disk reports trouble", "hidden-code attack on this pc",
               "suspicious program launch", "new auto-start added")


@functools.lru_cache(maxsize=8192)
def dedup_key(text):
    """A stable fingerprint for "the same problem on the same PC", so one problem is ONE row even when its detail
    varies between agent reports (Rakesh, 12 Dec: the HR SSD error showed 5 times - 10 / 35 / 278 unreadable
    sectors, a wear %, a timestamp - each counted as a different alert). Keeps the PC name and the problem phrase,
    drops everything that changes report to report: digits, times, dates, (paths), trailing "score N", and the
    detail after the first ':' or ' - '. Two alerts with the same key are the same problem and are merged.

    14 Dec (Rakesh: "many alerts are not merging if they are same and for same pc"), the key also:
      - drops a whole date ("at 30 Nov 10:30" vs "at 01 Dec 09:00") and a number's unit ("950 MB" / "3.2 GB"),
        which kept the same PC problem in two rows after a month or unit change;
      - keeps WHICH device a mid-text "NAME (ip)" names (the old cut at the first ':' / ' - ' threw the name
        away, so every 'Critical device not answering: X' was one row, and 'Hitesh - Accounts (ip)' became just
        'hitesh'), WHICH account/source a failed-login alert is about, the item after a PC-health head ('PC is
        slow - <program / memory / disk>', 'The disk reports trouble - <disk>'), and digits inside a name (PC-01
        vs PC-02) - so genuinely different problems stay separate rows."""
    t = (text or "").strip().lower()
    # keep "<PC>:" prefix, then cut the volatile detail after the first ':' that follows a PC name, or after ' - '
    pc = ""
    m = re.match(r"\s*([a-z0-9][a-z0-9_.\-]{1,40}):\s*(.*)$", t)
    if m:
        pc, t = m.group(1), m.group(2)
    # failed logins: the PC + account + source IS the problem (the app's own fingerprint); the count, the time
    # and the wording after it change on every scan
    bm = _BF_KEY_RE.search(t)
    if bm:
        return "%s|failed logins|%s|%s" % (bm.group(1), bm.group(2), bm.group(3).rstrip(".,;"))
    # The executable name IS the identity for a program/breach alert: BoltDownloader.exe and find.exe are two
    # different problems and must stay two rows, even though both say "a program is hiding". Keep the first .exe
    # name (if any) and append it, so same-program alerts merge but different programs don't.
    exe = ""
    em = re.search(r"([a-z0-9_.\-]+\.exe)", t)
    if em:
        exe = em.group(1).rsplit("\\", 1)[-1].rsplit("/", 1)[-1]
    # one device named with its IP is that alert's device - kept by NAME (its IP can change). Only the device the
    # alert is ABOUT: named in the problem phrase or right after its first ':' / ' - '. A device further on in
    # the varying detail, or a list of several, is left as it was.
    dev = ""
    dm = _DEV_RE.search(t)
    if dm and len({re.sub(r"\s+", " ", d) for d in _DEV_RE.findall(t)}) == 1:
        head = re.split(r"\s+-\s+|:\s", t[:dm.start()], maxsplit=1)
        if len(head) == 1 or not head[1].strip():
            dev = re.sub(r"\s+", " ", dm.group(1))
            t = t[:dm.start()] + " " + t[dm.end():]
        if IP_RE.fullmatch(dev):
            dev = ""                                # "192.168.1.5 (192.168.1.5)": no name known yet - see same_problem
    for rx in _DATE_RES:
        t = rx.sub(" ", t)
    t = _UNIT_RE.sub(r"\1", t)
    parts = re.split(r"\s+-\s+|:\s", t, maxsplit=1)
    t = parts[0]                                    # the core problem phrase, before the varying detail
    item = ""

    def _norm(x):
        x = re.sub(r"\(.*?\)", "", x)                  # drop any (path / parenthetical)
        x = re.sub(r"\bscore\s+\d+\b", "", x)           # drop "score 13"
        x = re.sub(r"(?<![a-z0-9_]-)\b\d[\d.,:/%-]*\b", "", x)  # numbers, times, dates, % (not PC-01's 01)
        return re.sub(r"\s+", " ", x).strip(" -|,.")
    t = _norm(t)
    if t in _ITEM_HEADS and len(parts) > 1:
        item = _norm(re.split(r"\s+-\s+|:\s", parts[1], maxsplit=1)[0])
    core = t + ("|" + item if item else "") + ("|" + exe if exe else "") + ("|@" + dev if dev else "")
    return (pc + "|" + core) if core else (pc + "|" + (text or "").strip().lower()[:60])


def _base_key(key):
    """A dedup_key without its "|@<device name>" part."""
    i = key.find("|@")
    return key if i < 0 else key[:i]


def _row_ip(x):
    return x.get("ip") or _ip_of(x.get("text", ""))


def same_problem(a, b):
    """Two alert rows ({"text", "ip"}) are the same problem on the same device. Same dedup_key - or the same
    problem where one alert names the device ("HR-PC (192.168.1.5)") and the other only knows its IP
    ("192.168.1.5"), the name not being resolved yet: those were two rows for one PC (Rakesh, 14 Dec)."""
    ka, kb = dedup_key(a.get("text", "")), dedup_key(b.get("text", ""))
    if ka == kb:
        return True
    if (("|@" in ka) == ("|@" in kb)) or _base_key(ka) != _base_key(kb):
        return False
    ia = _row_ip(a)
    return bool(ia) and ia == _row_ip(b)


def _fix(prio, kind, title, why, fix, steps, auto=(), app=None):
    """auto: (label, where, command) or (label, where, command, undo_command) - where is "router"
    (RouterOS script) or "pc" (runs on this PC). The 4th, optional item is what reverts the command
    (used by the Alerts tab's Undo button and by the auto-fix's own regression check); leave it out
    when there is nothing sensible to undo.
    app: (label, action) - opens the right place in Network Doctor."""
    return {"prio": prio, "kind": kind, "title": title, "why": why, "fix": fix, "steps": list(steps),
            "auto": [{"label": a[0], "where": a[1], "cmd": a[2], "undo": a[3] if len(a) > 3 else ""}
                     for a in auto if a],
            "app": app}


def recipe(text, sev="warning", lip="", gw="", net=""):
    """What an alert means, how urgent it is and how to fix it."""
    t = text or ""
    low = t.lower()
    ip = _ip_of(t)
    macs = MAC_RE.findall(t)
    mac = macs[0].upper() if macs else ""
    lan = _lan_cidr(net, lip)

    # Someone or something asked Windows for a website passkey / security key (nd_passkey.py raises these).
    if "passkey" in low and ("asked for" in low or "asking for" in low or "was really used" in low):
        used = "was really used" in low
        remote = "remote-control software" in low
        return _fix(1 if (used or remote) else 2, "passkey_prompt",
                    "A program asked for a passkey (a sign-in key for a website)",
                    "Windows shows a 'Sign in with a passkey' box when a program asks to use the key for a "
                    "website account. A browser you are typing in is normal. A background program, a "
                    "remote-control tool or a program that asks again and again is not: it means a sign-in "
                    "page is being driven on this PC, and approving it would hand over the account."
                    + (" This one COMPLETED - the account it belongs to must be checked now." if used else ""),
                    "Never approve a passkey box you did not start. Find the program named in the alert and "
                    "close it or sign in inside it once." + (" Then check that account for a new sign-in."
                                                             if used else ""),
                    ["Cancel the box on the PC - do not insert any key and do not touch a fingerprint reader.",
                     "Security > Passkey prompts: the program, the website, how often and how each one ended.",
                     "A remote-control tool (UltraViewer, AnyDesk, TeamViewer...): check whether somebody is "
                     "connected to that PC right now, then close the tool.",
                     "The account's own security page (for a Google account: Recent security activity) shows "
                     "whether any sign-in actually happened.",
                     "If the program is yours and the box is expected, mark it as expected in Security > "
                     "Passkey prompts and it stops alerting."],
                    app=("Open Passkey prompts", "t_passkey"))

    if "saved login refused" in low:
        return _fix(1, "password_changed", "A device's password was changed",
                    "The login Network Doctor remembered for this device worked before and is refused now: someone "
                    "changed the password on the device, or the account got locked after wrong attempts.",
                    "Find out who changed it; then run the Login sweep once with the new password.",
                    ["Ask your team first: was this password changed on purpose?",
                     "Nobody changed it: treat it as a break-in. Check the device's own log / user list, and "
                     "whether it is reachable from the internet (Security > Internet exposure).",
                     "Network Tools > Login sweep: type the new login and Start scan - it is remembered again.",
                     "A camera with a new password also needs that password typed on the NVR / DVR channel."],
                    app=("Open Login sweep", "sweep"))

    # Password-guessing on a PC (Windows Event 4625). This MUST be matched before the "from the internet"
    # exposure branch below, because the brute-force text itself says "from the internet!" and "close Remote
    # Desktop to the internet" - which otherwise sent this alert to the wrong (port-forward/UPnP) fix and a
    # title that was not even in the list (Rakesh, 2 Dec: "it opened another issue not in the list"). The fix
    # here is to lock the account down and stop the guessing, not to close a port forward.
    if "failed logins on" in low or "trying to guess" in low or "event id 4625" in low:
        ext = "from the internet" in low
        rdp = "remote desktop" in low
        physical = "physically" in low or "at this pc's keyboard" in low or "at the keyboard" in low
        remote = ext or rdp
        # Say plainly HOW they are trying: physically at the PC, remotely over the internet/RDP, or from another
        # device on the LAN - each needs a different response (Rakesh, 2 Dec).
        if physical:
            why = ("Windows logged repeated failed sign-ins on this PC (Event 4625) made PHYSICALLY at this PC's "
                   "keyboard - someone is standing at the machine trying passwords by hand, not over the network.")
            fix = "Check who is at this PC right now, then change that account's password."
            steps = ["Go to the PC in the alert and see who is using it - this is a person at the keyboard, not a "
                     "remote attacker.",
                     "If it is not someone who should be there, lock the PC (Win+L) and change that account's "
                     "password.",
                     "Turn on a lock-after-wrong-tries policy and auto-lock on idle so a walk-up guesser is stopped.",
                     "Check that account for any sign-in that actually SUCCEEDED (Event 4624).",
                     "Re-check: the failed-login alert should stop."]
        elif remote:
            why = ("Windows logged repeated failed sign-ins on this PC (Event 4625) coming REMOTELY "
                   + ("over Remote Desktop from the internet" if (rdp and ext) else
                      "over Remote Desktop" if rdp else "over the network from the internet")
                   + " - this is how these PCs get broken into within days.")
            fix = "Stop Remote Desktop being reachable from the internet and change that account's password now."
            steps = ["On the router: close the Remote Desktop port forward (TCP 3389) and turn off UPnP, so this "
                     "PC can no longer be reached from the internet (Firewall / port-forward list).",
                     "On the PC in the alert: change that account's password to a long one, and lock the account "
                     "after a few wrong tries (Account Lockout Policy).",
                     "If Remote Desktop is needed from outside, use a VPN - never a direct port forward.",
                     "Check that account on the PC for any sign-in that actually SUCCEEDED (Event 4624).",
                     "Re-check: the failed-login alert should stop."]
        else:
            why = ("Windows logged repeated failed sign-ins on this PC (Event 4625) coming from ANOTHER DEVICE on "
                   "your own network - over a network / file share, not from the internet.")
            fix = "Find the device on your network that is trying these logins, and change the account's password."
            steps = ["Find the device trying the logins (the source in the alert) - Inventory shows its name/user.",
                     "On the PC in the alert: change that account's password and lock the account after a few "
                     "wrong tries.",
                     "If it is a service or scheduled task using an old password, fix the stored password there.",
                     "Re-check: the failed-login alert should stop."]
        return _fix(1 if remote else 2, "bruteforce", "Someone is guessing a PC's password",
                    why, fix, steps,
                    auto=[("Block this PC's internet from outside (keeps the office LAN)", "router",
                           _no_internet(lan, f"ND: no-inbound {ip}", ip=ip, out=False, inp=True),
                           f'/do {{/ip firewall filter remove [find where comment="ND: no-inbound {ip}"]}} '
                           f'on-error={{}}') if ip and remote else None])

    if "stopped responding" in low and ("login service" in low or "saved login" in low):
        return _fix(1 if "camera(s) / recorder(s)" in low else 2, "device_down",
                    "A camera / recorder stopped responding",
                    "A device that Network Doctor could log in to before does not answer now: no power, a pulled or "
                    "damaged cable, a dead PoE port, or the device has hung.",
                    "Check its power and cable; restart it if it still has link.",
                    ["Find it in Devices (the IP is in the alert) and look at its switch port: link light on?",
                     "No link: check the PoE switch / adapter and the cable; try another port.",
                     "Link but no answer: power it off and on.",
                     "Several at once: they share a switch or a power supply - check that first.",
                     "Back online: the next scan clears this by itself."],
                    app=("Open Login sweep", "sweep"))

    m = re.search(r"conflict by arp response for ((?:\d{1,3}\.){3}\d{1,3}) from ([0-9a-f:]{17})", low)
    if m:
        cip, cmac = m.group(1), m.group(2).upper()
        own = cip == lip
        return _fix(2, "dhcp_conflict", f"IP {cip} is typed by hand on {cmac} inside the router's DHCP range",
                    f"The router wanted to give {cip} to a device, but {cmac} already uses it with a manually typed "
                    "(static) IP. The router skips it now, but when that device is off the router can hand the same "
                    "IP to a phone - then both lose the network." + (" This is the Network Doctor PC itself." if own
                                                                      else ""),
                    f"Reserve {cip} for {cmac} on the router (the button below) - or switch the device to "
                    "automatic IP.",
                    [f"Press 'Reserve {cip} for this device' below: the router keeps {cip} only for {cmac}.",
                     "Or, if the device does not need a fixed IP: on that device set the IP to automatic "
                     "(Windows: Settings > Network > Ethernet > IP assignment > Automatic (DHCP)).",
                     "Run 'Re-check' after a few minutes: the conflict message should not come back."],
                    auto=[(f"Reserve {cip} for this device", "router",
                           f':local l [/ip dhcp-server lease find where mac-address={cmac}]\n'
                           f':if ([:len $l] > 0) do={{ :do {{ /ip dhcp-server lease make-static $l }} on-error={{}}; '
                           f'/ip dhcp-server lease set $l address={cip} comment="ND: fixed IP (typed by hand)" }} '
                           f'else={{ /ip dhcp-server lease add address={cip} mac-address={cmac} '
                           f'comment="ND: fixed IP (typed by hand)" }}',
                           f':do {{/ip dhcp-server lease remove [find where mac-address={cmac} and '
                           f'comment~"^ND: fixed IP"]}} on-error={{}}')])

    # DHCP offer loop: the router keeps offering a lease but the device never accepts it (MikroTik:
    # "offering lease X for MAC without success"). Floods the log; the real fix is to pin that MAC to an IP.
    md = re.search(r"offering lease ((?:\d{1,3}\.){3}\d{1,3}) for ([0-9a-f:]{17}) without success", low)
    if md or (("dhcp" in low or "lease" in low) and ("without success" in low or "offering lease" in low
              or "lease fail" in low or "dhcp fail" in low or "never takes" in low or "not accept" in low)):
        oip = (md.group(1) if md else ip)
        omac = (md.group(2).upper() if md else mac)
        auto = ()
        if oip and omac:
            auto = [(f"Reserve {oip} for this device", "router",
                     f':local l [/ip dhcp-server lease find where mac-address={omac}]\n'
                     f':if ([:len $l] > 0) do={{ :do {{ /ip dhcp-server lease make-static $l }} on-error={{}}; '
                     f'/ip dhcp-server lease set $l address={oip} comment="ND: fixed IP (dhcp loop)" }} '
                     f'else={{ /ip dhcp-server lease add address={oip} mac-address={omac} '
                     f'comment="ND: fixed IP (dhcp loop)" }}',
                     f':do {{/ip dhcp-server lease remove [find where mac-address={omac} and '
                     f'comment~"^ND: fixed IP"]}} on-error={{}}')]
        return _fix(3, "dhcp_fail",
                    "A device keeps asking for an IP but never takes it" + (f" ({omac})" if omac else ""),
                    "The router offers " + (oip or "an address") + " to " + (omac or "a device")
                    + " again and again, but the device never says yes, so the router logs it every few seconds. "
                    "Usual causes: a half-connected cable or weak Wi-Fi (the handshake starts but a packet is "
                    "lost), a device set to a hand-typed IP that still boots DHCP, or the offered IP is already "
                    "taken. It rarely breaks anything, but it fills the log.",
                    "Reserve that IP for the device (button below) so the offer always completes - or fix its "
                    "cable / Wi-Fi, or set it to automatic IP.",
                    ["Find the device from its MAC " + (omac or "(in the alert)") + " in Inventory / Devices "
                     "(the vendor usually shows who it is).",
                     "If it should have a fixed IP: press 'Reserve " + (oip or "its IP") + " for this device' - "
                     "the router keeps that IP only for it and the loop stops.",
                     "If it is on weak Wi-Fi or a loose cable: fix the link - a half-up connection makes the "
                     "DHCP handshake fail midway.",
                     "If it is set to a static IP by hand but still asks: set it to automatic, or reserve it.",
                     "Re-check after a few minutes: the repeated line should stop."],
                    auto=auto)

    # DHCP pool filling up. NOTE: this is checked BEFORE the 'new device' rule because this text contains the
    # words "new devices may get no address" - otherwise it was misclassified as new_device.
    if "pool is almost full" in low or "pool almost full" in low or ("dhcp" in low and "almost full" in low):
        return _fix(2, "dhcp_full", "The DHCP pool is filling up - usually phones with private/rotating MACs",
                    "Phones set to a 'private / random Wi-Fi address' change their MAC every so often. The router "
                    "treats each new MAC as a brand-new device and hands out a fresh lease, while the old leases "
                    "sit unused until they expire - so the pool slowly fills with ghost leases of the SAME phones. "
                    "Widening the range only delays it; the real fix is to make leases expire quickly so the "
                    "ghosts free up, and to keep fixed gear out of the dynamic pool.",
                    "Shorten the DHCP lease time so ghost leases free up fast (button below); reserve cameras, PCs "
                    "and printers as static IPs (Cameras > Restart & fix camera IPs); ideally put phones on their "
                    "own Wi-Fi/pool.",
                    ["Press 'Shorten DHCP lease to 30m' - rotated-MAC ghosts then expire in 30 min, not a day.",
                     "Reserve your fixed devices (cameras/NVR/PCs/printers) so the pool is only used by phones.",
                     "Widen the phone pool once in WinBox (IP > Pool): set the range to the full .20-.250 so there "
                     "is always headroom (check your current range first; keep reserved IPs outside it).",
                     "If phones keep churning, give them a separate SSID with its own larger pool.",
                     "On managed office phones, turn off 'Private Wi-Fi address' for the office network."],
                    auto=[("Free unused leases + 30-minute lease (the app then widens the pool itself)", "router",
                           DHCP_RECLAIM,
                           "/ip dhcp-server set [find] lease-time=1d")])

    if "ip conflict" in low or "conflict on" in low or "used by another device" in low:
        return _fix(1, "ip_conflict", f"Two devices use the same IP {ip}",
                    "Two devices answer for one IP. Both get cut off at random; printers and ERP sessions drop.",
                    "Give each device its own IP: switch the one with the hand-typed IP to automatic, or bind each "
                    "MAC to its IP (IP-MAC binding). To make this fix itself next time: in the Devices tab, tag the "
                    "ONE device that should keep this IP as 'Default device for its IP' - then Network Doctor binds "
                    "that one and moves the other automatically, and clears the alert on its own (no 'Mark fixed' "
                    "click). It never guesses which device to keep, so without that tag it stays a manual fix.",
                    [f"Note the two MAC addresses in the alert ({', '.join(macs[:2]) or 'see the alert'}).",
                     "In the Devices tab, tag the device that should KEEP this IP as 'Default device for its IP' - "
                     "this one line lets the auto-fix handle every future repeat for you.",
                     "Open IP-MAC binding (button below): it shows which device the IP belongs to.",
                     "On the other device set the IP to automatic, or change it to a free IP outside the DHCP range.",
                     "Restart that device's network (unplug the cable 10 seconds, or ipconfig /renew).",
                     "Re-check: the conflict line disappears."],
                    auto=[("Clear this PC's ARP / DNS cache", "pc", "arp -d * & ipconfig /flushdns")],
                    app=("Open IP-MAC binding", "binding"))

    if "torrent" in low or "peer-to-peer" in low:
        return _fix(2, "torrent", f"Torrent download on {ip or 'a device'}",
                    "A torrent program (uTorrent, BitTorrent, qBittorrent, Transmission...) downloads and uploads "
                    "to hundreds of strangers. It fills the internet line for everyone, brings malware and pirated "
                    "files, and port 51413 / 6881 traffic is what ISPs and copyright notices look for. "
                    "What the file is (a movie, a video, a large document) CANNOT be seen - torrent traffic is "
                    "encrypted, so no monitor can read the file name; the How-much line below shows the size so you "
                    "can judge how big the download is.",
                    "Block torrents on the router (button below) and remove the torrent program from that PC.",
                    ["Press 'Block torrents on the router': torrent traffic and torrent websites are blocked for "
                     "every device (Undo is in Security > Network guard).",
                     f"Go to the PC at {ip or 'the IP in the alert'} (Inventory shows its name and user).",
                     "Control Panel > Programs > uninstall uTorrent / BitTorrent / qBittorrent / Transmission / "
                     "BitComet; also close it in the taskbar tray.",
                     "Run a Windows Defender quick scan on that PC (torrent downloads often carry malware).",
                     "Tell the user it is not allowed on the office network."],
                    auto=[("Block torrents on the router", "router", "@torrent_guard"),
                          ("Block only this device's internet (keeps local network)", "router",
                           _no_internet(lan, f"ND: no-internet {ip}", ip=ip))
                          if ip else None])

    if "from the internet" in low or "exposed" in low or "port forward" in low:
        return _fix(1, "exposed", f"{ip or 'A device'} can be opened from the internet",
                    "A port forward or UPnP on the router lets anyone on the internet reach this device. DVRs, "
                    "cameras and remote desktop get hacked within days (password guessing, known firmware bugs).",
                    "Close the port forward / UPnP (button below); watch the cameras through the maker's app or a "
                    "VPN instead.",
                    ["Press 'Close internet access to this device': the router's port forwards to it are disabled "
                     "and UPnP is turned off.",
                     "Log in to the DVR / device and change the admin password (long, not the default).",
                     "Update the DVR / camera firmware from the maker's website.",
                     "For viewing from outside use the maker's mobile app (cloud / P2P ID) or a VPN - not a port "
                     "forward.",
                     "Re-check: the alert should not return."],
                    auto=[("Close internet access to this device", "router",
                           "/ip upnp set enabled=no\n"
                           + R._ros_off("/ip firewall nat", f"action=dst-nat and to-addresses={ip} and disabled=no") + "\n"
                           # also drop any traffic reaching it from the internet, so it is no longer exposed even
                           # if a port-forward is re-created; local viewing on the LAN keeps working.
                           + _no_internet(lan, f"ND: no-inbound {ip}", ip=ip, out=False, inp=True),
                           "/ip upnp set enabled=yes\n" + R._ros_on("/ip firewall nat", extra=f" and to-addresses={ip}")
                           + f'\n:do {{/ip firewall filter remove [find where comment="ND: no-inbound {ip}"]}} '
                             f'on-error={{}}') if ip
                          else ("Turn off UPnP", "router", "/ip upnp set enabled=no")])

    if "rogue" in low or "second dhcp" in low or "another dhcp" in low or "extra router" in low or \
            "not the router" in low:
        return _fix(1, "rogue_dhcp", "A second router gives out IP addresses",
                    "A home Wi-Fi router or a wrong cable makes a second DHCP server. PCs get its IP and lose the "
                    "office network / internet at random.",
                    "Find and unplug it (or set it up as an access point); block it on the router.",
                    [f"The device in the alert ({mac or ip or 'see the alert'}) is the second router.",
                     "Find it: Devices tab > its switch port, or look for a small Wi-Fi router under a desk.",
                     "Unplug it, or log in to it and turn its DHCP server OFF and plug the office cable in a LAN "
                     "port (not WAN/Internet) - then it is a plain access point.",
                     "Press 'Block rogue DHCP on the router' so it cannot happen again.",
                     "On affected PCs: ipconfig /release then ipconfig /renew."],
                    auto=[("Block rogue DHCP on the router", "router", "@dhcp_guard")])

    if "storm" in low or "loop" in low or "mac flap" in low or "mac_flap" in low or "duplicate replies" in low or \
            "spanning-tree" in low:
        return _fix(1, "loop", "Network loop / broadcast storm",
                    "A cable connects two ports of the same switch (or two switches twice). Packets go round in "
                    "circles: the whole network slows down or stops.",
                    "Find the cable that makes the loop and remove it; turn on loop protection.",
                    ["Press 'Turn on loop protection' (router ports shut down a looping port by themselves).",
                     "Look at each switch: a short cable with both ends in the same switch is the usual cause.",
                     "Still there? Unplug the switch uplinks one by one; when the storm stops the last cable "
                     "unplugged leads to the loop.",
                     "Check under desks for an extra small switch with two cables back to the wall.",
                     "Plug back in one cable at a time; managed switches: enable loop detection / BPDU guard "
                     "(Commands tab > your switch brand)."],
                    # PERMANENT loop protection, applied by the router itself over the LAN (no internet): turn on
                    # loop-protect on every port AND switch the bridge to RSTP, so a looping port is shut down on
                    # sight and stays contained even across managed switches (Rakesh, 14 Dec). Undo restores both.
                    auto=[("Turn on loop protection (permanent)", "router",
                           "/interface ethernet set [find] loop-protect=on; "
                           ":do {/interface bridge set [find] protocol-mode=rstp} on-error={}",
                           "/interface ethernet set [find] loop-protect=off")])

    if "multicast" in low or "broadcast" in low:
        return _fix(3, "multicast", "A lot of multicast / broadcast traffic",
                    "Cameras, IPTV or discovery traffic sent to every port. Not an outage, but slows Wi-Fi.",
                    "Turn on IGMP snooping so multicast only goes where it is wanted.",
                    ["Press 'Turn on IGMP snooping'.",
                     "If it goes on: Live monitor > the device sending most broadcasts; check that camera / NVR.",
                     "Managed switches: enable IGMP snooping and storm control too."],
                    auto=[("Turn on IGMP snooping", "router", "/interface bridge set [find] igmp-snooping=yes",
                           "/interface bridge set [find] igmp-snooping=no")])

    if "arp spoof" in low or "arp_spoof" in low or "netcut" in low or "gateway mac changed" in low:
        return _fix(1, "arp_spoof", "Someone pretends to be the router (ARP spoofing)",
                    "A program like NetCut / a hacked PC answers for the router's IP. It can cut people off or read "
                    "their traffic.",
                    "Unplug the device with that MAC; lock the router's MAC on the PCs.",
                    [f"The MAC in the alert ({mac or 'see the alert'}) is the attacker. Inventory / Devices shows "
                     "its name and port.",
                     "Unplug it or block it (button below), then check that PC for NetCut / malware.",
                     "Commands tab > PC fix script > 'Lock the router's MAC' on all PCs.",
                     "Enable ARP 'reply-only' on the router LAN only if every device has a static lease."],
                    auto=[("Block this MAC on the router", "router",
                           _top_rule(f'chain=forward src-mac-address={mac} action=drop comment="ND: blocked {mac}"'))
                          if mac else None])

    # Keywords cover every public block-list label nd_monitor.FEEDS actually uses ("Hijacked criminal
    # network (Spamhaus DROP)", "Known attacker (FireHOL level 1)", "Compromised / attacking host..."
    # none of which contain the word "malware" itself) - without these the real-world alert fell through
    # to the generic/root-cause handling with no specific fix, no undo, and no way to find the offending
    # program (3.24.1's real-world bug: a Spamhaus hit showed no "find the app" guidance at all).
    # A device talking out on a crypto-mining pool port, a hacking-tool port or Tor: same handling as a
    # malware hit - the device is doing something it should not, so it gets a real fix and an auto-block
    # (these used to fall through to the generic "other" recipe with NO fix at all).
    # Telnet out to the internet from an office device is the classic infected-IoT sign (Mirai and friends
    # log in over Telnet and spread). Without this it had no recipe at all.
    if "telnet to the internet" in low:
        return _fix(1, "malware", f"{ip or 'A device'} is using Telnet out to the internet",
                    "Telnet sends everything in clear text and is how worms spread between cameras, DVRs and "
                    "routers. An office device opening Telnet to the internet is either infected or "
                    "misconfigured; nothing normal uses it.",
                    "Cut that device's internet now, then power-cycle it and change its password.",
                    [f"Press 'Block this device's internet' (the device keeps working on the local network).",
                     f"Find what it is in Scan & Devices ({ip or 'the address in the alert'}) - usually a "
                     "camera, DVR or router.",
                     "Power it off for 30 seconds: most IoT worms live only in memory and die with the reboot.",
                     "Change its password (Login sweep remembers the new one) and update its firmware.",
                     "Make sure it is not reachable from the internet: Security > Internet exposure."],
                    auto=[("Block this device's internet (keeps local network)", "router",
                           _no_internet(lan, f"ND: no-internet {ip}", ip=ip)) if ip else None])

    # What a PC agent found on an office PC (nd_pchealth): a device with no driver, a disk nearly full or
    # failing, a restart Windows has been waiting days for, Windows Update switched off.
    if "memory errors on this pc" in low or "memory error(s)" in low:
        return _fix(1, "pc_health", "An office PC is reporting memory errors",
                    "Windows logged errors coming from the RAM. Memory errors corrupt whatever the PC was "
                    "working on - saved files included - and they never fix themselves. No software can "
                    "repair RAM; the faulty module has to be found and replaced.",
                    "Run the Windows memory test on that PC, then replace the module it names.",
                    ["Computers > PC health: press 'Test the memory at next restart' for that PC, then ask "
                     "the user to restart it. The test runs before Windows and takes 10-20 minutes.",
                     "The page lists every module with its slot, part number and serial - pull the one the "
                     "test names.",
                     "If the test is clean, suspect the disk next: the same page shows its health.",
                     "Until it is fixed, do not trust that PC with the only copy of anything."],
                    app=("Open this PC", "livepcs"))
    if "disk reports trouble" in low or "unreadable sector" in low or "ssd life used" in low:
        return _fix(1, "pc_health", "A disk is wearing out or has unreadable sectors",
                    "The drive's own counters report sectors it could not read, or an SSD near the end of "
                    "its write life. This is the stage before a disk stops answering altogether.",
                    "Replace that disk. The agent has already copied the user's files to the IT PC.",
                    ["Check the 'Data rescue' line for that PC on this page - it says what was copied and "
                     "how much.",
                     "Order the replacement now; copy the rescue folder back after the new disk is in.",
                     "Do not run long repair tools on a disk with unreadable sectors - that is when they die."],
                    app=("Open this PC", "livepcs"))
    if "file system on" in low and "errors" in low:
        return _fix(2, "pc_health", "The file system on an office PC has errors",
                    "Windows' own scan found damage in the file system. Left alone it grows, and files start "
                    "disappearing or opening corrupted.",
                    "Schedule the repair and restart that PC.",
                    ["Computers > PC health: 'Repair the disk at next restart' for that PC.",
                     "Ask the user to restart when convenient; the repair runs before Windows.",
                     "If it comes back again after the repair, the disk itself is failing - replace it."],
                    app=("Open this PC", "livepcs"))
    if "restore points are switched off" in low:
        return _fix(3, "pc_health", "An office PC has no restore points",
                    "With System Protection off there is nothing to roll back to and no 'Previous versions' "
                    "of files, so an overwritten or ransomware-encrypted file cannot be recovered locally.",
                    "The weekly tidy-up turns it back on by itself - no action unless it keeps reappearing.",
                    ["If this line keeps coming back, something is turning System Protection off: check "
                     "group policy and any 'PC optimiser' installed on that PC."],
                    app=("Open this PC", "livepcs"))
    if "keeps restarting by itself" in low:
        return _fix(2, "pc_health", "An office PC keeps restarting or blue-screening",
                    "Repeated unexpected restarts are, in order of likelihood: memory, a failing disk, "
                    "overheating, or a bad driver.",
                    "Test the memory on that PC first, then look at the disk's health.",
                    ["Computers > PC health: 'Test the memory at next restart'.",
                     "Check the same page for disk lines on that PC.",
                     "Clean the fans and vents if the PC is more than two years old."],
                    app=("Open this PC", "livepcs"))

    if "no driver installed" in low or "cannot start (code" in low or "code 43" in low or "code 31" in low:
        return _fix(2, "pc_health", "A device on an office PC has no working driver",
                    "Windows reports the device as not working. A network card, disk controller or printer "
                    "without a driver is the usual reason a PC 'randomly' drops off the network or runs slowly.",
                    "Install the maker's driver on that PC.",
                    ["The agent already asked Windows to look for one by itself (weekly driver scan).",
                     "On that PC: Device Manager - the same device has a warning sign; 'Update driver' first.",
                     "If Windows finds nothing, download the driver from the PC maker's support page using "
                     "the PC's model/serial (Computers tab shows both).",
                     "Computers > PC health lists every PC with the same problem."],
                    app=("Open this PC", "livepcs"))
    if "nearly full" in low and "drive" in low:
        return _fix(2 if "%" in low and "critical" not in low else 1, "pc_health",
                    "An office PC is running out of disk space",
                    "Windows needs free space to install updates and to page memory. Below about 10% the PC "
                    "slows down, updates fail and programs start to crash.",
                    "Free space on that PC.",
                    ["Run 'Fix my PC' on that PC (Computers tab) - it clears caches, update leftovers and "
                     "temporary files first.",
                     "Then move old data (Downloads, Desktop, old backups) off the PC.",
                     "If it fills up again within weeks, the disk is too small for how that PC is used."],
                    app=("Open this PC", "livepcs"))
    if "disk" in low and "reports a fault" in low:
        return _fix(1, "pc_health", "A disk is reporting a fault", 
                    "The drive's own health check has failed. Windows only says this when the disk has "
                    "already recorded errors it could not correct.",
                    "Back up that PC today and plan to replace the disk.",
                    ["Copy that PC's working files to the server or another PC now, before anything else.",
                     "Order a replacement disk; a drive that reports a fault usually fails within weeks.",
                     "Do not run long repairs on it first - that is when failing disks die."],
                    app=("Open this PC", "livepcs"))
    if "waiting for a restart" in low:
        return _fix(3, "pc_health", "An office PC has an update waiting for a restart",
                    "The update is downloaded but not applied until Windows restarts. Until then the PC is "
                    "unpatched and can behave oddly.",
                    "Ask the user to save their work and restart that PC.",
                    ["Tell the user; a restart takes a few minutes.",
                     "If it keeps coming back, the update is failing - run 'Fix my PC' on it, which repairs "
                     "Windows itself."],
                    app=("Open this PC", "livepcs"))
    if "windows update is switched off" in low:
        return _fix(2, "pc_health", "Windows Update is switched off on an office PC",
                    "A PC that cannot update keeps every security hole it already has. This is almost always "
                    "something a person turned off to stop restarts.",
                    "Set the Windows Update service back to Automatic on that PC.",
                    ["On that PC: Services > Windows Update > Startup type: Automatic, then Start.",
                     "If restarts are the problem, set active hours instead of disabling updates."],
                    app=("Open this PC", "livepcs"))

    if "mining" in low or "hacking tool" in low or "remote-control (hacking)" in low:
        return _fix(1, "malware", f"Crypto-mining / hacking-tool traffic from {ip or 'a device'}",
                    "This device is talking to a mining pool or a remote-control (hacking) tool port. Either "
                    "somebody installed a miner on it, or it is infected and mining for someone else. It "
                    "burns electricity and CPU, and the same program usually opens a back door.",
                    "Cut its internet now, then find and remove the program on that PC.",
                    ["Press 'Block this device's internet' (Undo: remove the ND rule in IP > Firewall).",
                     f"On that PC ({ip or 'see the alert'}): Task Manager > Details, sort by CPU - a miner "
                     "usually sits at the top under an odd name; note it, then end it.",
                     "Windows Security > Virus scan > Microsoft Defender Offline scan.",
                     "Check Task Scheduler and the Startup tab: miners re-install themselves from there.",
                     "Unblock and watch the Live monitor for a day."],
                    auto=[("Block this device's internet (keeps local network)", "router",
                           _no_internet(lan, f"ND: no-internet {ip}", ip=ip)) if ip else None,
                          ("Defender quick scan on this PC", "pc",
                           'powershell -NoProfile -Command "Update-MpSignature; Start-MpScan -ScanType QuickScan"')])

    if ("malware" in low or "threat" in low or "botnet" in low or "c&c" in low or "criminal" in low
            or "attacker" in low or "attacking" in low or "compromised" in low or "malicious" in low):
        ips_in_text = [x for x in IP_RE.findall(t) if x not in ("255.255.255.255", "0.0.0.0")]
        remote_ip = next((x for x in ips_in_text if x != ip), "")
        return _fix(1, "malware", f"Possible malware on {ip or 'a device'}",
                    "The device talks to an address on a malware / botnet list.",
                    "Cut its internet now, then clean the PC.",
                    ["Press 'Block this device's internet' (Undo: remove the ND rule in IP > Firewall).",
                     f"Find WHICH program did it, on that PC ({ip or 'see the alert'}): open Task Manager > "
                     "Performance tab > 'Open Resource Monitor' > Network tab, sort by 'Remote Address' and look "
                     f"for a process talking to {remote_ip or 'the remote address in the alert'} - or run "
                     f"'netstat -ano | findstr {remote_ip or '<the remote IP>'}' in Command Prompt to get its PID, "
                     "then find that PID in Task Manager's Details tab to see the program's name.",
                     "On the PC: Windows Security > Virus scan > Microsoft Defender Offline scan.",
                     "Uninstall unknown programs and browser extensions found this way; update Windows.",
                     "Change the passwords used on that PC (email, banking, ERP) from another PC.",
                     "Unblock and watch the Live monitor for a day."],
                    auto=[("Block this device's internet (keeps local network)", "router",
                           _no_internet(lan, f"ND: no-internet {ip}", ip=ip))
                          if ip else None,
                          ("Defender quick scan on this PC", "pc",
                           'powershell -NoProfile -Command "Update-MpSignature; Start-MpScan -ScanType QuickScan"')])

    if "login fail" in low or "login failure" in low or "password" in low and "router" in low:
        return _fix(2, "login_fail", "Wrong-password logins on the router",
                    "Someone (or a bot on the internet) is guessing the router's password.",
                    "Allow router logins only from the office LAN and use a strong password.",
                    ["WinBox > IP > Services: for winbox, ssh, www, api, telnet and ftp set 'Available From' to the "
                     "office LAN only (e.g. 192.168.0.0/24); disable telnet and ftp.",
                     "WinBox > System > Users: change the admin password; remove unused users.",
                     "If the attempts come from outside: make sure no port forward points to the router itself."])

    if "fake / cloned mac" in low or "cloned mac" in low or "fake mac" in low or "same mac address on" in low:
        return _fix(1, "bogus_mac", "Cameras with a fake or duplicate MAC address",
                    "Cheap CCTV cameras are sold with cloned, non-real MAC addresses (A0:00:00:xx and the like). "
                    "When several are on the same switch as the PCs, their near-identical addresses confuse the ARP "
                    "tables and the router drops for a few seconds at a time. This is also why IP-MAC binding kept "
                    "knocking devices offline - the router cannot tell duplicated MACs apart.",
                    "Give every camera a unique fixed IP so no two ever clash; ideally move cameras to their own "
                    "switch.",
                    ["1) Devices > 'Line up cameras' / give each a fixed IP (e.g. 192.168.0.71-150), so no two "
                     "cameras ever hold the same address. This removes the clash that flaps the gateway.",
                     "2) Where a camera's own web page allows it, set a unique MAC address there too.",
                     "3) Do NOT IP-MAC bind these cameras while their MACs are duplicated - that is what cut devices "
                     "off before. The PC router-MAC shield (the agent) already protects the PCs meanwhile.",
                     "4) Best permanent fix on a flat network: put all CCTV on a separate switch (or a small managed "
                     "switch with a camera VLAN), so camera ARP noise never reaches the office PCs or the router."],
                    app=("Line up cameras / fixed IP", "binding"))

    if "keeps dropping" in low or ("router" in low and "few seconds" in low) or "gw_flap" in low:
        return _fix(1, "gw_flap", "Router keeps dropping for a few seconds",
                    "The router is not fully down - it vanishes for 5-10 seconds again and again. That is an ARP "
                    "problem (a device answers for the router's IP, or a loop / storm flaps the router's address), "
                    "not an internet or cable fault.",
                    "Shield the PCs now (no binding needed), find and unplug the offender, and only later make it "
                    "permanent on the router.",
                    ["1) Shield every PC NOW - this needs no IP/MAC binding and cannot cut anyone off: lock the "
                     "router's MAC on each PC so it ignores fake ARP. The 'Fix my PC' agent does this "
                     "automatically on each click; or Commands > PC fix script > 'Lock the router's MAC'; or run "
                     "as admin 'netsh interface ipv4 set neighbors <adapter> <gateway-IP> <gateway-MAC>'. A reboot "
                     "undoes it.",
                     "2) Find the offender: the alert lists the MAC(s). Network Tools > MAC lookup > 'Find it on the "
                     "network' shows the router port; unplug that device or block it, and check it for NetCut / "
                     "malware or a second router plugged in by its LAN port.",
                     "3) If the cause is a loop (two switch ports joined / a cable in two sockets), the storm alert "
                     "names the port - remove the extra cable.",
                     "4) Permanent, LATER (when you can bind devices): Devices > bind every device to its IP, then "
                     "Security > Network guard > 'only the router answers ARP' (reply-only). Do this only after "
                     "binding, or a device without a reservation loses the network - which is why the quick PC "
                     "shield above comes first."],
                    app=("Lock devices to their IP (binding)", "binding"))

    if ("gateway" in low or "router" in low) and "not answer" in low or "internet is down" in low or \
            "no internet" in low or "wan down" in low or "gateway" in low and " down" in low:
        return _fix(1, "internet_down", "Router or internet not answering",
                    "The router or the internet line stopped answering.",
                    "Check power and cables first, then the internet provider.",
                    ["Look at the router: power light on? If not, check the adapter / UPS and restart it.",
                     "Check the internet cable (from the ISP box / ONT) is in the router's WAN port (ether1) and "
                     "its light blinks.",
                     "Look at the ISP's fibre box (ONT): a red LOS light = fibre problem, call the ISP.",
                     "Press 'Test from this PC' below to see where it stops.",
                     "Still down after 5 minutes: restart the ONT, wait 2 minutes, then the router."],
                    auto=[("Test from this PC", "pc", f"ping -n 4 {gw or '192.168.0.1'} & ping -n 4 8.8.8.8 & "
                                                      "nslookup google.com & tracert -d -h 8 8.8.8.8")])

    if "link down" in low or "port down" in low or "link_down" in low or "flapping" in low:
        return _fix(2, "link_down", "A cable / port went down",
                    "A port lost its link: unplugged, a bad cable, a switch losing power, or a PC going to sleep.",
                    "Check the cable and the device on that port.",
                    ["Find the port in the alert (e.g. ether3) and follow its cable.",
                     "Check both ends are clicked in; try another patch cable.",
                     "Check the switch / device at the other end has power (UPS?).",
                     "Port going up and down many times = replace the cable or try another port.",
                     "If it is a PC going to sleep at night, it is normal."])

    if "unstable" in low:
        return _fix(2, "unstable", "The connection to the router drops now and then",
                    "Pings to the router get lost: a loose or damaged cable, a weak Wi-Fi signal, an overloaded "
                    "switch or a loop starting.",
                    "Check the cable / Wi-Fi of this PC and the switch between it and the router.",
                    ["On cable: re-seat both ends of the PC cable, then try another patch cable and switch port.",
                     "On Wi-Fi: move closer to the access point or use a cable; check the 5 GHz signal.",
                     "Feel the switches: a very hot or old switch drops packets - restart it, replace if it repeats.",
                     "Press 'Ping the router for 1 minute' and watch for 'Request timed out'.",
                     "Look at the Live monitor for a loop / broadcast alert at the same time."],
                    auto=[("Ping the router for 1 minute", "pc", f"ping -n 60 {gw or '192.168.0.1'}")])

    if "instead of" in low and "bound" in low:
        return _fix(3, "binding", "A bound device came back with another IP",
                    "The device has an IP-MAC binding but now uses a different IP (typed by hand, or DHCP gave a new "
                    "one).",
                    "Set the binding again or switch the device to automatic IP.",
                    ["Open IP-MAC binding (button below) and press 'Apply on router' for this device.",
                     "On the device set the IP to automatic, then ipconfig /release and /renew."],
                    app=("Open IP-MAC binding", "binding"))

    if "voltage" in low or "power" in low and "router" in low:
        return _fix(2, "power", "Power problem at the router",
                    "The router reported a low / unstable supply voltage or restarted after a power cut.",
                    "Put the router, switches and ONT on a UPS; check the adapter.",
                    ["Check the router's power adapter and its plug; replace a hot or loose adapter.",
                     "Put the router, main switch and the ISP box on a UPS.",
                     "WinBox > System > Health shows the voltage; it should be steady."])

    # Wi-Fi 802.11 is ALWAYS half-duplex by protocol - the alert 'Half-duplex cable link ... Wi-Fi'
    # was a false positive that kept telling Rakesh to replace a non-existent patch cable (Rakesh,
    # 24 Dec). Skip this rule entirely when the text mentions Wi-Fi / wireless - 'half duplex at
    # 150 Mbps' on a Wi-Fi link is normal behaviour, not a fault. (Wired Ethernet links can still
    # be flagged; those are the only ones where half-duplex actually signals a cable/port fault.)
    is_wireless = "wi-fi" in low or "wifi" in low or "wireless" in low or "802.11" in low
    if not is_wireless and ("half duplex" in low or "half-duplex" in low or "100 mbps" in low or
                             "cable errors" in low or "crc" in low):
        return _fix(3, "cable", "Bad cable or port (slow / errors)",
                    "Gigabit needs all 8 wires. Half duplex, 100 Mbps or errors mean a damaged cable, a bad crimp "
                    "or an old switch.",
                    "Replace the patch cable; try another switch port.",
                    ["Replace the patch cable between the PC and the wall / switch.",
                     "Try another switch port.",
                     "Set the PC network card and the switch port both to Auto-negotiation.",
                     "Still 100 Mbps: the wall cable or its jack needs re-crimping / testing with a cable tester."])

    if "cpu" in low and ("router" in low or "high" in low):
        return _fix(2, "router_cpu", "The router's CPU is very busy",
                    "A busy router slows everyone down: often one device with heavy traffic, many firewall rules, "
                    "or an attack.",
                    "Find who loads it and turn on FastTrack.",
                    ["Live monitor: who uses the most bandwidth right now?",
                     "WinBox > Tools > Profile shows what uses the CPU.",
                     "Make sure FastTrack is on (IP > Firewall: 'fasttrack connection' rule)."],
                    auto=[("Show the router's CPU and load", "router_read", "/system resource print")])

    if ("file sharing" in low or "smb" in low or " 445" in low) and \
            ("internet" in low or "worm" in low or "ransomware" in low or "leak" in low):
        return _fix(1, "smb_leak", "Windows file sharing is leaving the office (SMB to the internet)",
                    "A PC is sending Windows file-sharing (SMB / port 445) out to the internet. That is never "
                    "normal - it is either data being copied out of the office or a worm (WannaCry/EternalBlue) "
                    "trying to spread. File sharing between office PCs stays on the LAN and is not affected.",
                    "Block SMB / NetBIOS from leaving on the internet port.",
                    ["Press 'Fix this on the router' to drop outbound 445/139 on the internet port (safe, "
                     "LAN sharing keeps working).",
                     "Then find the PC: Internet & Usage > find the device sending port 445 out, and scan it for malware."],
                    auto=[("Block SMB to the internet on the router", "router", SMB_FIX, SMB_UNDO)])

    if "dns" in low and ("slow" in low or "fail" in low or "not answer" in low):
        return _fix(2, "dns", "Website names are slow / failing (DNS)",
                    "Every website starts with a DNS question; a slow or failing DNS server makes everything feel "
                    "slow.",
                    "Use a fast public DNS on the router.",
                    ["Press 'Use fast public DNS on the router'.",
                     "On this PC: ipconfig /flushdns."],
                    auto=[("Use fast public DNS on the router (LAN only, internet blocked)", "router", DNS_FIX, DNS_UNDO),
                          ("Clear this PC's DNS cache", "pc", "ipconfig /flushdns")])

    if ("mtu" in low or "large packets" in low or "largest packet" in low or "mss" in low) and "storm" not in low:
        return _fix(2, "mtu", "Large packets do not pass (MTU / MSS)",
                    "The internet line carries smaller packets than normal Ethernet (common on PPPoE and some fibre "
                    "lines). Without MSS clamping, some sites - Google, banks, government portals - hang or load very "
                    "slowly while small pages work fine.",
                    "Add MSS clamping on the router (one safe rule, changes nothing on the devices).",
                    ["Press 'Add MSS clamp on the router': TCP connections then use a packet size that fits the line.",
                     "No device settings change and nothing is blocked.",
                     "Re-check after a minute: the big sites should load normally."],
                    auto=[("Add MSS clamp on the router", "router",
                           ':do {/ip firewall mangle remove [find where comment="ND: MSS clamp"]} on-error={}\n'
                           '/ip firewall mangle add chain=forward protocol=tcp tcp-flags=syn '
                           'action=change-mss new-mss=clamp-to-pmtu passthrough=yes comment="ND: MSS clamp"\n'
                           '/ip firewall mangle add chain=forward protocol=tcp tcp-flags=syn '
                           'tcp-mss=!0-1440 action=change-mss new-mss=1440 passthrough=yes comment="ND: MSS clamp"',
                           ':do {/ip firewall mangle remove [find where comment="ND: MSS clamp"]} on-error={}')])

    if "router configuration changed" in low or "router config changed" in low:
        return _fix(3, "config_changed", "Router configuration changed",
                    "Someone (or something) changed a setting directly on the router - outside this app - since "
                    "the last backup. This is just a record of that; it is not necessarily wrong.",
                    "Review what changed; keep it if it was intentional, undo it in Winbox if it was not.",
                    ["Open Setup > Config backup & diff and press 'Show diff' to see exactly what changed.",
                     "If you made this change on purpose, nothing else to do - it's now the new baseline.",
                     "If nobody on your team meant to change this, check who else has router access and "
                     "consider changing the router password."],
                    app=("Open Config backup", "t_backup"))

    if (("new device" in low and "pool" not in low and "almost full" not in low)
            or "randomized" in low or "random mac" in low):
        return _fix(3, "new_device", "New device(s) joined the network",
                    "Phones with a 'private / randomized' MAC show as new devices every time, so their history and "
                    "names get lost.",
                    "Tag the device; ask phone users to turn off 'private address' for the office Wi-Fi.",
                    ["Open Inventory / Devices and tag the new device (name, department).",
                     "Unknown device? Block it (Devices > right-click > Commands > Block a device).",
                     "Phones: Wi-Fi > office network > Privacy / MAC address type > 'Phone MAC' (Android) or turn "
                     "off 'Private Wi-Fi Address' (iPhone).",
                     "To force it: Security > Network guard > block randomized MACs."],
                    app=("Open Inventory", "inventory"))

    # ---- PC-health alerts (from the agents): these ALREADY have a real fix and a genuine/false verdict in the
    # Computers tab, where each issue has its own 'Fix this now' button. Route them THERE, not to the empty Root
    # cause tab (Rakesh, 10 Dec: 'fix only goes to root cause but no fix there'). Give each a plain, useful fix.
    if "a program is hiding on this pc" in low or "hidden-code attack" in low:
        return _fix(2, "rogue_program", t[:80],
                    "A program on this PC looks out of place. Most are normal signed apps (OneDrive, Tally, WPS) - "
                    "the app marks those 'likely false'. A real one calls an unknown outside address.",
                    "Open Computers, pick this PC, and use its 'Fix this now' button for this item (or Quarantine "
                    "if it is calling out). Signed business software is safe to ignore.",
                    ["Open Computers > this PC > see the finding with its verdict (REAL / likely FALSE) and fix.",
                     "If it says 'calling an unknown address', use Quarantine; otherwise it is almost certainly a "
                     "normal app and can be ignored."],
                    app=("Open this PC", "livepcs"))
    if "ransomware signs" in low or "ransom note" in low:
        return _fix(1, "ransomware", t[:80],
                    "This PC shows ransomware activity - a ransom note and/or files being encrypted right now. This is "
                    "the most urgent kind of breach: every minute it keeps running, more files (and the shared folder) "
                    "are locked.",
                    "Quarantine this PC immediately (cut its network) from Computers > this PC, then restore its files "
                    "from backup. Do not pay. The agent has been copying users' files to the IT PC.",
                    ["Computers > this PC > Quarantine / cut internet NOW so it can't reach the share or spread.",
                     "Check which files are hit; restore from the IT PC backup (Restore files).",
                     "Only bring it back online after a clean reinstall or a confirmed-clean restore."],
                    app=("Open this PC", "livepcs"))
    if ("risky" in low and "download" in low) or "disguised with a fake double extension" in low \
            or ("downloaded this and it looks risky" in low):
        return _fix(1, "risky_download", t[:80],
                    "A file in this PC's Downloads looks dangerous (a known-bad name, an unsigned script, or a fake "
                    "double extension). Auto/silent downloads with nobody at the PC are quarantined on their own; a "
                    "file the user chose is flagged so you can decide with them.",
                    "Open Computers > this PC. Check with the user whether they meant to download it: keep it "
                    "(Approve) or remove it. If in doubt, remove it - it goes to quarantine and can be undone.",
                    ["Ask the user if they downloaded this on purpose and trust the source.",
                     "Trusted: Approve (it won't be flagged again). Not sure / not wanted: Remove (quarantined)."],
                    app=("Open this PC", "livepcs"))
    # A PC hanging at 100% CPU / RAM / disk (agent's slow_cpu/slow_ram/slow_disk). Route to the matching fix so it
    # appears in the list AND has a working fix button (Rakesh, 12 Dec: 100% hangs weren't in the list or fixable).
    if ("cpu" in low and ("pegged" in low or "100%" in low or "using about" in low and "cpu" in low)) \
            or "slowing the pc" in low:
        return _fix(2, "slow_cpu", t[:80],
                    "This PC's CPU is maxed out, so it hangs. Usually one runaway program (or a rogue) is eating it.",
                    "Use 'Free CPU/RAM' on this PC to end the runaway programs. If it comes back often, the same "
                    "program is the cause - limit or remove it (a rogue is cleaned by the security fix).",
                    ["Open Computers > this PC > Free CPU/RAM.",
                     "If it recurs daily, see which program tops CPU here and limit/remove it."],
                    app=("Open this PC", "livepcs"))
    if ("ram is" in low or "ram has been" in low) and "full" in low:
        return _fix(2, "slow_ram", t[:80],
                    "This PC's memory is almost full, so it crawls from constant disk swapping.",
                    "Use 'Free CPU/RAM' on this PC to clear it. If it fills up every day, this PC needs more RAM or "
                    "the heavy program limited.",
                    ["Open Computers > this PC > Free CPU/RAM.",
                     "Recurring daily: plan a RAM upgrade, or limit the program using the most memory."],
                    app=("Open this PC", "livepcs"))
    if ("disk is busy" in low or "disk has been busy" in low or "waiting on the disk" in low):
        return _fix(2, "slow_disk", t[:80],
                    "This PC's disk is busy near 100%, so the whole PC feels frozen. A failing or full disk, a stuck "
                    "update, or an antivirus scan is the usual cause.",
                    "Use 'Free & check disk' on this PC. If it stays at 100%, check the disk's health (it may be "
                    "failing) and free space.",
                    ["Open Computers > this PC > Free & check disk.",
                     "Still 100%: check Disk health - a failing disk runs at 100% and must be replaced."],
                    app=("Open this PC", "livepcs"))
    if "this pc is crashing" in low or "blue screen" in low:
        return _fix(2, "crashes", t[:80],
                    "Unexpected restarts. If they were power cuts (common here - the router isn't on a UPS) the PC "
                    "is fine; only real blue-screens point to a memory/disk/heat fault.",
                    "Open Computers > this PC to see whether these were power cuts (ignore) or real crashes (run "
                    "the memory test from there).",
                    ["Open Computers > this PC > Crashes finding - it says power cuts vs real crashes.",
                     "Real crashes: run the memory test and check the disk from the same screen.",
                     "Power cuts: a UPS on the PC/router stops them - nothing to fix on the PC."],
                    app=("Open this PC", "livepcs"))
    if "the disk reports" in low or "unreadable sector" in low or "ssd life used" in low or "wearing out" in low:
        return _fix(1, "disk_smart", t[:80],
                    "The disk's own reliability counters. Unreadable sectors or high wear are real and the data "
                    "should be rescued; a warm-but-clean SSD is a false alarm.",
                    "Open Computers > this PC to see the verdict and, if it is genuine, rescue the files and plan a "
                    "disk replacement from there.",
                    ["Open Computers > this PC > disk finding (REAL / likely FALSE).",
                     "If REAL: back up / rescue the user's files now and replace the disk.",
                     "If likely FALSE (just a temperature): nothing to do."],
                    app=("Open this PC", "livepcs"))
    if "keeps connecting to the same outside address" in low or "phone-home" in low or low.startswith(("beacon",)):
        return _fix(2, "beacon", t[:80],
                    "A device keeps talking to one outside address. Major cloud/DNS addresses (Google, Microsoft, "
                    "AWS...) are normal and marked 'likely false'; an obscure address is worth checking.",
                    "Open Computers > this PC, check what program is calling it, and Quarantine if it is unknown.",
                    ["Open Computers > this PC > beacon finding with its verdict.",
                     "Well-known cloud/DNS address: ignore. Obscure address: find the program and Quarantine it."],
                    app=("Open this PC", "livepcs"))

    # "Possible breach: <program> (score N) is calling out / was found" - the agent's scored rogue finding. This
    # IS a real, actionable security item with a fix on the PC, so route it to Computers (its 'Fix this now' /
    # Quarantine), NOT the empty Root cause tab (Rakesh, 11 Dec: "root cause do not have fix option"). A high score
    # or "calling out" is genuine; a low-score signed app is a likely-false match the Computers screen marks.
    if "possible breach" in low or ("score" in low and ("calling" in low or "breach" in low or ".exe" in low)):
        return _fix(1 if ("calling" in low or "score 1" in low or "score 2" in low or "high" in low) else 2,
                    "rogue_program", t[:80],
                    "A scored security finding on this PC. A high score or one calling an unknown outside address is "
                    "a real threat; a low-score signed business app (Office, WPS, Tally) is a false match.",
                    "Open Computers, pick this PC, and use 'Fix this now' (or Quarantine if it is calling out) on "
                    "this finding. Press 'Fix all alerts' to clear every false match in one go.",
                    ["Open Computers > this PC > the finding shows its verdict (REAL / likely FALSE) and its fix.",
                     "Calling an unknown address or high score: use Quarantine, then change passwords typed on it.",
                     "Low score + signed business app: it is a false match - safe to ignore / close."],
                    app=("Open this PC", "livepcs"))
    if " is slow" in low or "pc is slow" in low or "running slow" in low or "high cpu" in low or "high memory" in low:
        return _fix(2, "slow_pc", t[:80],
                    "This PC is running slow - usually one heavy program, low free disk, or too many startup apps. "
                    "Rarely, a hidden program eating CPU points at the same breach the security findings would show.",
                    "Open Computers > this PC to see what is using the CPU/RAM and the top startup apps, and end or "
                    "disable the heavy one from there. Also check its security findings for anything calling out.",
                    ["Open Computers > this PC > see top CPU/RAM users and startup apps.",
                     "End or uninstall the heavy program; disable unneeded startup apps.",
                     "Check this PC's security findings too - a hidden miner can show up only as 'slow'."],
                    app=("Open this PC", "livepcs"))

    prio = SEV_PRIO.get(sev, 3)
    return _fix(prio, "other", t[:80], "See the root-cause analysis for the details.",
                "Open Root cause for the most likely cause and its fix.",
                ["Press 'Open Root cause' below - Network Doctor checks everything and lists the most likely cause "
                 "first.",
                 "Follow the fix shown there; then press Re-check here."],
                app=("Open Root cause", "rca"))


def explain(text, sev="warning", lip="", gw="", net=""):
    r = recipe(text, sev, lip, gw, net)
    r["prio_text"] = PRIO[r["prio"]]
    return r


# ---- the one-press PC repair for an alert (Troubleshoot on the PC app and the phone)
# A PC agent's finding arrives as "PCNAME: <title> at 12 Dec 10:00" (nd_pchealth.alerts_for), and explain() files
# most of those under the generic kind "pc_health" / "slow_pc". The repair table (the app's _ISSUE_FIX) is keyed by
# the agent's OWN kinds (disk_space, slow_cpu, filesystem, driver...), so the lookup by explain()'s kind found
# nothing and Troubleshoot offered no fix at all for a full disk, a slow PC, file-system errors or a missing
# driver - only a dead-end "Open Root cause" on the phone (Rakesh, 14 Dec: "troubleshoot is also not working").
# These phrases are the titles nd_pchealth._advice writes, so the alert maps back to the agent's kind.
_PC_KIND_TEXT = (
    ("slow_startup", ("pc is slow after login",)),
    ("slow_cpu", ("is using the cpu", "high cpu")),
    ("slow_ram", ("not enough free memory", "high memory")),
    ("slow_disk", ("the disk is overloaded",)),
    ("disk_space", ("is nearly full",)),
    ("filesystem", ("the file system on",)),
    ("disk_errors", ("retrying reads and writes", "unreadable sector", "disk reports trouble")),
    ("disk_health", ("reports a fault",)),
    ("driver", ("no driver installed", "cannot start (code", "code 43", "code 31")),
    ("windows_update", ("windows update is switched off",)),
    ("bad_parent", ("suspicious program launch",)),
    ("fileless", ("hidden-code attack",)),
    ("crashes", ("keeps restarting by itself", "this pc is crashing")),
    ("slow_startup", (" is slow", "running slow")),          # a plain "PC is slow" -> the general slow/hang fix
)
_IP_HEAD = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")


def pc_issue_kind(text):
    """The PC agent's own issue kind named by an alert's text ('disk_space', 'slow_cpu', ...), or ''."""
    low = (text or "").lower()
    for kind, phrases in _PC_KIND_TEXT:
        if any(p in low for p in phrases):
            return kind
    return ""


def alert_pc(text, pc=""):
    """The office PC an alert is about: its own 'pc' field, else the 'PCNAME: ...' head of its text. An IP or a
    phrase ('Possible breach: ...') is not a PC name."""
    pc = (pc or "").strip()
    if pc:
        return pc
    t = text or ""
    if ":" not in t:
        return ""
    head = t.split(":", 1)[0].strip()
    if not head or len(head) > 40 or " " in head.strip("- ") or _IP_HEAD.match(head):
        return ""
    return head


def pc_repair(text, kind, issue_fix, pc="", known_pcs=None):
    """The one-press repair Troubleshoot offers for an alert: {'pc', 'job', 'label'} or None.
    kind: explain()'s kind; issue_fix: the app's {agent kind: (job, label)}; known_pcs: names of the PCs that
    report (any case) - when given, a 'PC' that is not one of them gets no button, so a repair is never queued
    for a name that no agent answers to. Never answers 'ALL': one alert's fix runs on that one PC only."""
    job, label = (issue_fix.get(kind) or (None, None))
    if not job:
        job, label = (issue_fix.get(pc_issue_kind(text)) or (None, None))
    if not job:
        return None
    who = alert_pc(text, pc)
    if not who or who.upper() == "ALL":
        return None
    if known_pcs:
        match = next((k for k in known_pcs if str(k).upper() == who.upper()), None)
        if not match:
            return None
        who = match
    return {"pc": who, "job": job, "label": label}


class AlertLog:
    """alerts.json: time, level, priority, device, alert, fix, status (open / fixed)."""

    def __init__(self, path, keep=3000):
        self.path, self.keep = path, keep
        self.lock = threading.Lock()
        self.items = []
        self.on_close = None          # app hook: called with each alert the user closes or clears (8.20)
        try:
            with open(path, encoding="utf-8") as f:
                self.items = [x for x in json.load(f) if isinstance(x, dict)][-keep:]
        except Exception:
            self.items = []
        self.collapse_open()

    def collapse_open(self):
        """One row per problem that is still open. The same alert coming back hours later used to add a NEW open
        row each time (13 identical 'DHCP pool almost full' rows - Rakesh, 30 Nov), so the list looked like many
        problems. Identical open alerts are merged into the newest one: counts added up, first / last time kept.
        Returns how many rows were merged away."""
        with self.lock:
            newest, drop = {}, set()
            named, by_ip = {}, {}       # (problem, IP) -> key of the open row naming / IP-only
            for x in reversed(self.items):
                if x.get("status") != "open" or not x.get("text"):
                    continue
                # Merge by a normalised key, so the SAME problem on the same PC is one row even when its detail
                # (counts, times, score) differs between reports (Rakesh, 12 Dec: HR SSD error shown 5 times).
                k = dedup_key(x["text"])
                # one alert names the device ("HR-PC (ip)"), another only its IP: the same row (see same_problem)
                ip = _row_ip(x)
                link = (_base_key(k), ip) if ip else None
                if link and "|@" not in k and link in named:
                    k = named[link]
                keep = newest.get(k)
                if keep is None and link and "|@" in k and link in by_ip:
                    keep = newest[k] = newest.pop(by_ip.pop(link))
                    named.setdefault(link, k)
                if keep is None:
                    newest[k] = x
                    if link:
                        (named if "|@" in k else by_ip).setdefault(link, k)
                    continue
                keep["count"] = keep.get("count", 1) + x.get("count", 1)
                keep["t"] = min(keep.get("t", 0) or x.get("t", 0), x.get("t", 0) or keep.get("t", 0))
                keep["last"] = max(keep.get("last", 0), x.get("last", 0))
                drop.add(id(x))
            if drop:
                self.items = [x for x in self.items if id(x) not in drop]
        return len(drop)

    def clear(self):
        """Remove every alert at once (the 'reset all alerts' action)."""
        with self.lock:
            n = len(self.items)
            gone = self.items
            self.items = []
        self._closed(gone)
        self.save()
        return n

    def forget_pc(self, pc):
        """Drop every alert that names one PC, so a renamed / reset / retired PC's OLD alert history goes away
        with its report files instead of lingering and re-counting (Rakesh, 12 Dec: reset + renamed RAHUL, but its
        old BoltDownloader alerts kept showing 359x). A PC agent names itself at the START of the alert text
        ('RAHUL-ACCOUNTS: ...') and in 'device'; match the full name on a word/':'/'-'/'.' boundary so
        RAHUL-ACCOUNTS never catches a different RAHUL. Returns how many were removed."""
        want = str(pc or "").strip().lower()
        if not want:
            return 0

        def names_pc(x):
            dev = str(x.get("device") or "").strip().lower()
            if dev == want:
                return True
            txt = str(x.get("text") or "").lower()
            if txt.startswith(want):
                nxt = txt[len(want):len(want) + 1]
                if nxt in ("", ":", " ", "-", ".", ")"):
                    return True
            return False

        with self.lock:
            gone = [x for x in self.items if names_pc(x)]
            if gone:
                drop = {id(x) for x in gone}
                self.items = [x for x in self.items if id(x) not in drop]
        if gone:
            self._closed(gone)
            self.save()
        return len(gone)

    def _closed(self, xs):
        if self.on_close:
            for x in xs:
                try:
                    self.on_close(x)
                except Exception:  # noqa: BLE001 - a hook must never break clearing
                    pass

    def save(self):
        try:
            os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
            tmp = self.path + ".tmp"
            with self.lock:
                data = list(self.items)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(data, f, indent=0)
            os.replace(tmp, self.path)
        except Exception:
            pass

    def add(self, sev, text, source="", lip="", gw="", now=None):
        """Adds an alert. The same text while its row is still open (or within an hour) only counts up, so a
        recurring problem is ONE row with a count, not a new row every hour. Returns the entry."""
        now = time.time() if now is None else now
        r = explain(text, sev, lip, gw)
        key = dedup_key(text)
        with self.lock:
            # The WHOLE log, not just the newest 400 rows: a long-running open (or acknowledged) problem - a
            # failing disk, a hidden program - sinks below 400 newer rows within days, and the next report then
            # started a SECOND row for the same PC problem (an acknowledged one even re-nagged as a fresh open row;
            # Rakesh, 14 Dec). dedup_key is cached, so this stays cheap at the 3000-row cap.
            for x in reversed(self.items):
                # the same problem again: count it on the existing row while that row is still OPEN (however
                # long ago it started), or when it came back within the hour after being marked fixed. "The same
                # problem" is matched by a NORMALISED key, not the exact text, so the SAME issue on a PC whose
                # detail shifts between reports (10 / 35 / 278 unreadable sectors) stays ONE row, not five
                # (Rakesh, 12 Dec). The displayed text is refreshed to the latest so the count sits on current wording.
                same = (x.get("text") == text) or (dedup_key(x.get("text", "")) == key) or \
                    ("|@" in key) != ("|@" in dedup_key(x.get("text", ""))) and same_problem(x, {"text": text})
                if not same:
                    continue
                # EXCEPTION: an ACKNOWLEDGED alert stays acknowledged and is NEVER reopened - this is for a real
                # but unfixable-by-software problem the user has accepted and is acting on themselves, above all a
                # worn-out SSD / failing disk (chkdsk/DISM can't cure physical wear - the disk must be replaced).
                # 'acknowledged' (accepted/false) and 'needs_you' (a real condition awaiting a person - add RAM,
                # replace a disk) both stay as they are and never reopen: the agent re-reporting the same thing
                # every scan just counts up on the one row, instead of spawning a new 'open' row each time (the
                # "Times: 385" nag). 'needs_you' still SHOWS in "Real issues only" so you don't lose it.
                if x.get("status") in ("acknowledged", "needs_you"):
                    x["last"], x["count"] = now, x.get("count", 1) + 1
                    return x
                # A FIXED alert gets a GRACE PERIOD after the fix: a fix (especially an auto-fix on the router, like
                # blocking a torrent or binding a conflicting IP) takes a little while to take effect, and the agent
                # often re-reports the same condition once or twice in the meantime. Re-opening on that immediate
                # echo made fixed issues look like they came straight back (Rakesh, 14-15 Dec). So within 30 min of
                # being fixed, we keep it fixed and just bump the count; only a recurrence AFTER the grace period
                # means the fix did not hold, and then it re-opens.
                if x.get("status") == "fixed":
                    fixed_t = x.get("fixed_t") or x.get("last") or 0
                    if 0 <= now - fixed_t < 1800:   # still settling - leave it fixed, just count the echo
                        x["last"], x["count"] = now, x.get("count", 1) + 1
                        return x
                    # Past the grace window: if the problem recurs SOON after (within the hour) the fix did not hold,
                    # so re-open the same row. A recurrence long after is a fresh incident - fall through to a new row.
                    if now - x["last"] < 3600:
                        x["last"], x["count"] = now, x.get("count", 1) + 1
                        x["text"], x["status"] = text[:600], "open"
                        return x
                    continue
                if x.get("status") == "open" or now - x["last"] < 3600:
                    x["last"], x["count"] = now, x.get("count", 1) + 1
                    x["text"] = text[:600]      # keep the row on the most recent wording of the same problem
                    return x
            # unique id: the ms timestamp, nudged up if two alerts land in the same millisecond
            base = int(now * 1000)
            used = {x["id"] for x in self.items}
            while str(base) in used:
                base += 1
            e = {"id": str(base), "t": now, "last": now, "sev": sev, "text": text[:600],
                 "source": source, "prio": r["prio"], "kind": r["kind"], "title": r["title"][:160],
                 "fix": r["fix"][:300], "ip": _ip_of(text), "count": 1, "status": "open"}
            self.items.append(e)
            self.items = self.items[-self.keep:]
        return e

    def resolve(self, text_part, now=None):
        """A check found the problem gone: mark matching open alerts fixed."""
        now = time.time() if now is None else now
        n = 0
        with self.lock:
            for x in self.items:
                if x.get("status") == "open" and text_part and text_part in x["text"]:
                    x["status"], x["fixed_t"], x["fixed_by"] = "fixed", now, "found fixed by a check"
                    n += 1
        return n

    def resolve_matching(self, must_contain, also_contain, now=None, delete=False):
        """Close any OPEN alert whose text contains BOTH strings (case-insensitive on the second, usually a MAC,
        IP or name). Used to auto-clear a 'stopped answering' / 'not answering' alert when that device is back.
        delete=True removes the alert line entirely (Rakesh wants connect/disconnect noise gone, not just
        marked fixed); otherwise it is marked 'fixed' and kept for history."""
        now = time.time() if now is None else now
        a, b = (must_contain or "").lower(), (also_contain or "").lower()
        if not a or not b:
            return 0
        n = 0
        with self.lock:
            keep = []
            for x in self.items:
                t = (x.get("text") or "").lower()
                hit = x.get("status") == "open" and a in t and b in t
                if hit:
                    n += 1
                    if delete:
                        continue           # drop the line
                    x["status"], x["fixed_t"], x["fixed_by"] = "fixed", now, "device came back online"
                keep.append(x)
            if delete and n:
                self.items = keep
        return n

    def set_status(self, ids, status, by="you"):
        done = []
        with self.lock:
            for x in self.items:
                if x["id"] in ids:
                    x["status"] = status
                    x["fixed_t"] = time.time() if status == "fixed" else None
                    x["fixed_by"] = by if status == "fixed" else ""
                    # Keep the CLOSE REASON for any non-open status too, so the UI can tell an acknowledged false
                    # alarm ("environmental", "false alarm") apart from a real condition that was only set aside to
                    # stop it re-nagging (a slow PC, a worn disk) - the user asked why "Fix all" doesn't re-fix
                    # these (Rakesh, 15 Dec). Fix all only touches OPEN alerts; a closed one is out of its scope.
                    if status != "open":
                        x["closed_reason"] = by
                        x["closed_t"] = time.time()
                        done.append(x)
        self._closed(done)

    def get(self, aid):
        return next((x for x in self.items if x["id"] == aid), None)

    def recent(self, n=200, only_open=False):
        with self.lock:
            xs = [x for x in self.items if not only_open or x.get("status") == "open"]
        return xs[-n:][::-1]


def _ts(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t)) if t else ""


def _day(t):
    return time.strftime("%Y-%m-%d", time.localtime(t)) if t else ""


def trend_by_day(items, days=30, now=None):
    """Alert history has always been kept (AlertLog.items) - this just rolls it up by day so an IT
    manager can see the trend (more/fewer alerts over time) without reading 3000 raw rows. Returns a
    list of {day, total, by_kind: {kind: n}} for the last `days` days, oldest first, including empty days."""
    now = now if now is not None else time.time()
    cutoff = now - days * 86400
    buckets = {}
    for x in items:
        t = x.get("t", 0)
        if t < cutoff:
            continue
        d = _day(t)
        b = buckets.setdefault(d, {"day": d, "total": 0, "by_kind": {}})
        b["total"] += 1
        b["by_kind"][x.get("kind", "other")] = b["by_kind"].get(x.get("kind", "other"), 0) + 1
    out = []
    for i in range(days - 1, -1, -1):
        d = time.strftime("%Y-%m-%d", time.localtime(now - i * 86400))
        out.append(buckets.get(d) or {"day": d, "total": 0, "by_kind": {}})
    return out


def top_kind(day_row):
    """The busiest alert kind for one trend_by_day() row, or '' if that day had none."""
    bk = day_row.get("by_kind") or {}
    return max(bk, key=bk.get) if bk else ""


def export_trend_csv(path, rows):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Date", "Total alerts", "Busiest kind"])
        for r in rows:
            w.writerow([r["day"], r["total"], top_kind(r)])


def export_csv(path, items, names=None):
    names = names or {}
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["First seen", "Last seen", "Times", "Priority", "Level", "Device", "Alert", "What it means",
                    "Fix", "Steps", "Status", "Fixed at"])
        for x in items:
            r = explain(x["text"], x["sev"])
            w.writerow([_ts(x["t"]), _ts(x["last"]), x.get("count", 1), PRIO[x["prio"]], x["sev"],
                        names.get(x.get("ip"), "") + (f" ({x['ip']})" if x.get("ip") else ""), x["text"], r["why"],
                        r["fix"], " | ".join(f"{i}. {s}" for i, s in enumerate(r["steps"], 1)),
                        status_text(x), _ts(x.get("fixed_t"))])


def export_html(path, items, names=None, title="Network Doctor - alerts"):
    names = names or {}
    colors = {1: "#b42318", 2: "#c4320a", 3: "#2a78d6", 4: "#667085"}
    rows = []
    for x in items:
        r = explain(x["text"], x["sev"])
        dev = names.get(x.get("ip"), "") + (f" ({x['ip']})" if x.get("ip") else "")
        steps = "".join(f"<li>{html.escape(s)}</li>" for s in r["steps"])
        rows.append(
            f"<tr><td>{_ts(x['t'])}<br><small>last {_ts(x['last'])} · {x.get('count', 1)}×</small></td>"
            f"<td><b style='color:{colors[x['prio']]}'>{PRIO[x['prio']]}</b></td><td>{html.escape(dev)}</td>"
            f"<td><b>{html.escape(r['title'])}</b><br><small>{html.escape(x['text'])}</small>"
            f"<p>{html.escape(r['why'])}</p></td><td><b>{html.escape(r['fix'])}</b><ol>{steps}</ol></td>"
            f"<td>{html.escape(status_text(x))}<br><small>{_ts(x.get('fixed_t'))}</small></td></tr>")
    open_n = sum(1 for x in items if x.get("status") == "open")
    doc = f"""<!DOCTYPE html><html><head><meta charset="utf-8"><title>{html.escape(title)}</title>
<style>body{{font-family:Segoe UI,Arial,sans-serif;margin:24px;color:#101828}}table{{border-collapse:collapse;width:100%}}
td,th{{border:1px solid #d0d5dd;padding:6px 8px;vertical-align:top;font-size:13px}}th{{background:#f2f4f7;text-align:left}}
ol{{margin:4px 0 0 18px;padding:0}}p{{margin:4px 0;color:#475467}}</style></head><body>
<h1>{html.escape(title)}</h1><p>{len(items)} alerts, {open_n} still open. Made {_ts(time.time())}.</p>
<table><tr><th>Time</th><th>Priority</th><th>Device</th><th>Alert</th><th>Fix and steps</th><th>Status</th></tr>
{''.join(rows)}</table></body></html>"""
    with open(path, "w", encoding="utf-8") as f:
        f.write(doc)
