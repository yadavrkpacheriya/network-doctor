"""The learning brain behind Network Doctor's problem-naming and fixes.

It gets better from what it sees, with NO external ML library (nothing to install, stays tiny and fully
offline): a Naive-Bayes text model learns which words go with which kind of problem, and an ensemble - a small
"forest" of weak signals (the keyword rule, the learned text model, and the per-situation success history) -
votes on the final answer and a confidence. Deeper than a single success rate: it learns per context (the same
fix can be trusted for cameras but not for PCs, inside the network but not from the internet) and tracks how
often a problem keeps coming back, so a recurring issue is escalated to a permanent fix instead of patched again
and again.

State is a plain dict (JSON-safe), so it rides along in the app's settings and syncs to the phone like anything
else. Everything here is pure functions on that dict."""
import math
import re
import time

_TOKEN = re.compile(r"[a-z][a-z0-9]+")
# words that carry no signal about WHICH problem it is
_STOP = frozenset("the a an and or of to in on is are was for with that this it its from by be has have not now "
                  "you your at as if no but all can will one two more than then via over out up".split())


def tokens(text):
    """The meaningful words of an alert, lower-cased, stop-words and bare numbers dropped."""
    return [t for t in _TOKEN.findall((text or "").lower()) if len(t) > 2 and t not in _STOP]


def blank():
    """A fresh brain."""
    return {"v": 1, "nb": {}, "kinds": {}, "ctx": {}, "recur": {}}
    #  nb:    token -> {kind: count}         (Naive-Bayes word counts)
    #  kinds: kind  -> count                 (how often each kind has been seen)
    #  ctx:   "kind|cat|src" -> {ok, bad}    (per-situation success history)
    #  recur: signature -> [timestamps]      (how often a problem keeps coming back)


def _migrate(kb):
    """Accept an old or empty blob and return a valid brain (never raises on bad stored data)."""
    if not isinstance(kb, dict):
        return blank()
    for k, default in (("nb", {}), ("kinds", {}), ("ctx", {}), ("recur", {})):
        if not isinstance(kb.get(k), dict):
            kb[k] = default
    kb["v"] = 1
    return kb


def learn_text(kb, text, kind):
    """Teach the text model that this wording means this kind of problem."""
    if not kind:
        return
    kb["kinds"][kind] = kb["kinds"].get(kind, 0) + 1
    for t in set(tokens(text)):
        kb["nb"].setdefault(t, {})
        kb["nb"][t][kind] = kb["nb"][t].get(kind, 0) + 1


def nb_scores(kb, text):
    """Log-probability per kind for this text (higher = better fit). {} until the model has learned anything."""
    kinds = kb.get("kinds") or {}
    if not kinds:
        return {}
    total = sum(kinds.values())
    vocab = len(kb.get("nb") or {}) or 1
    toks = set(tokens(text))
    out = {}
    for k, kc in kinds.items():
        lp = math.log(kc / total)
        for t in toks:
            c = (kb["nb"].get(t) or {}).get(k, 0)
            lp += math.log((c + 1) / (kc + vocab))     # Laplace-smoothed
        out[k] = lp
    return out


def _ctx_key(kind, cat, src):
    return f"{kind}|{(cat or '-').lower()[:16]}|{'ext' if src == 'external' else 'int'}"


def ctx_conf(kb, kind, cat, src):
    """Success rate (0..1) this fix-kind has had in THIS situation before, or None when it is new here."""
    s = (kb.get("ctx") or {}).get(_ctx_key(kind, cat, src))
    if not s:
        return None
    n = s.get("ok", 0) + s.get("bad", 0)
    return s.get("ok", 0) / n if n else None


def learn_outcome(kb, text, kind, cat="", src="", ok=True):
    """Record how a fix turned out, and teach the text model the wording->kind link at the same time."""
    learn_text(kb, text, kind)
    s = kb.setdefault("ctx", {}).setdefault(_ctx_key(kind, cat, src), {"ok": 0, "bad": 0})
    s["ok" if ok else "bad"] += 1


def recurrence(kb, signature, now=None, window=7 * 86400, keep=30):
    """Note that a problem with this signature happened now; return how many times it has happened within the
    window. A rising count is how the brain knows a patch keeps failing and a permanent fix is needed."""
    now = now or time.time()
    lst = [t for t in (kb.setdefault("recur", {}).get(signature) or []) if now - t < window]
    lst.append(now)
    kb["recur"][signature] = lst[-keep:]
    return len(lst)


def recur_count(kb, signature, now=None, window=7 * 86400):
    """How many times `signature` has happened within the window - WITHOUT recording a new one. Counts only
    recent hits, so old timestamps never keep a long-solved problem looking 'recurring'."""
    now = now or time.time()
    return sum(1 for t in (kb.get("recur") or {}).get(signature, []) if now - t < window)


def decide(kb, text, recipe_kind=None, cat="", src="", sev="warning", now=None):
    """The forest vote. Combines the keyword rule (a strong prior), the learned text model, and the per-
    situation success history into one answer.

    Returns {"kind", "confidence" (0..1), "why" [human reasons], "recurring" (bool), "auto_ok" (bool)}.
    auto_ok is only true when confidence is high AND the kind is one that is safe to apply without asking."""
    kb = _migrate(kb)
    why = []
    votes = {}
    if recipe_kind:
        votes[recipe_kind] = votes.get(recipe_kind, 0) + 2.0        # the rule is trusted most
        why.append(f"rule recognised '{recipe_kind}'")
    nb = nb_scores(kb, text)
    nb_best = None
    if nb:
        nb_best = max(nb, key=nb.get)
        order = sorted(nb.values(), reverse=True)
        margin = (order[0] - order[1]) if len(order) > 1 else 2.0
        weight = 1.0 if margin > 1.0 else 0.4                       # weak when the model is unsure
        votes[nb_best] = votes.get(nb_best, 0) + weight
        if nb_best != recipe_kind:
            why.append(f"learned wording looks like '{nb_best}'")
    kind = max(votes, key=votes.get) if votes else (recipe_kind or nb_best)

    conf = 0.6 if kind == recipe_kind else 0.4
    if recipe_kind and nb_best == recipe_kind:
        conf += 0.15                                               # rule and learning agree -> surer
        why.append("rule and learning agree")
    ch = ctx_conf(kb, kind, cat, src)
    if ch is not None:
        conf = 0.4 * conf + 0.6 * ch
        why.append(f"worked {round(ch * 100)}% of the time in this situation before")
    if src == "external" or sev == "critical":
        conf *= 0.9                                                # a little more careful on the riskiest
    conf = max(0.0, min(1.0, conf))

    recurring = False
    if kind:
        n = recur_count(kb, f"{kind}|{cat}", now)
        recurring = n >= 3
        if recurring:
            if is_advisory(kind):
                # Honest: the app cannot end this in software on an unmanaged LAN, so don't claim a permanent fix.
                why.append(f"this keeps coming back ({n}x) - but it needs a physical change on the network "
                           f"(a person), the app cannot fix it in software")
            else:
                why.append(f"this keeps coming back ({n}x) - a permanent fix is better than patching again")

    rec = RECIPES.get(kind)
    auto_ok = conf >= 0.8 and kind in AUTO_SAFE and src != "external"
    # A recipe the master brain marks PERMANENT + auto is meant to end a recurring issue for good. For such a
    # recipe, recurrence is the REASON to act, not a reason to wait: once it keeps coming back (and this exact
    # situation has not previously needed an Undo, i.e. confidence hasn't collapsed), apply it now. This is what
    # lets the brain actually self-heal dhcp_full etc. instead of only re-logging it (Rakesh, 24 Nov).
    apply_now = bool(rec and rec.get("auto") and rec.get("permanent") and kind in AUTO_SAFE
                     and src != "external" and recurring and conf >= 0.5)
    out = {"kind": kind, "confidence": round(conf, 3), "why": why, "recurring": recurring,
           "auto_ok": auto_ok, "apply_now": apply_now}
    if rec:
        out["recipe"] = dict(rec)           # the master brain's known fix for this kind, for the handler to run
    if apply_now:
        why.append("permanent self-healing fix for a recurring issue - applying now")
    return out


def teach(kb, examples):
    """Teach the brain from reviewed examples: [(text, kind, ok)] - ok True means 'this wording IS this kind and
    the fix works', ok False means 'this fix did NOT work here'. This is how guidance shared back (from the daily
    report) makes the brain handle look-alike issues next time. Returns how many it learned."""
    n = 0
    for ex in examples or []:
        text, kind = ex[0], ex[1]
        ok = ex[2] if len(ex) > 2 else True
        if text and kind:
            learn_outcome(kb, text, kind, ok=ok)
            n += 1
    return n


_TEACH = re.compile(r"teach\s+kind\s*=\s*([a-z_][a-z0-9_]*)\s*:\s*(.+?)\s*$", re.I)


def parse_teach(text):
    """Pull 'TEACH kind=<kind>: <example words>' lines out of pasted guidance -> [(words, kind, True)].
    Anyone (or Claude, in a reply to the shared report) can write these; the brain then recognises look-alikes."""
    out = []
    for line in (text or "").splitlines():
        m = _TEACH.search(line)
        if m:
            out.append((m.group(2).strip(), m.group(1).lower(), True))
    return out


# the kinds safe to apply automatically at high confidence - never ones that block or expose a device, touch
# DNS, or face the internet (those always stay a reviewed, one-click action)
# Kinds the app may self-heal without asking. loop/multicast were removed (3 Dec): on an unmanaged LAN the app
# has no port control to apply them, so "auto-fixing" them did nothing but re-log - they are advisory now.
AUTO_SAFE = frozenset({"dhcp_conflict", "ip_conflict", "mtu", "config_changed", "dhcp_full"})


# -- built-in networking curriculum ------------------------------------------------------------------------
# What the brain already knows before it sees anything on THIS network: the problem kinds it should recognise
# and how people (and Claude) tend to word them. Seeding this once gives the Naive-Bayes model a sensible prior,
# so a brand-new install already names "broadcast storm" or "camera tampering" correctly, then keeps learning
# the real wording of this office from there. Phrases are plain language on purpose - that is what alerts and
# pasted guidance look like. NOTE: several kinds here block, reboot, shape or quarantine a device; those are
# deliberately NOT in AUTO_SAFE above, so the brain names them but the action stays a reviewed one-click.
SEED_VERSION = 5   # bumped: added security curriculum (rogue/fileless/bad_parent/beacon/persistence) + recipes
KNOWLEDGE = {
    # Security / breach (Rakesh, 10 Dec: the brain should learn these and respond in all conditions)
    "rogue_program": ["a program is hiding on this pc using the name of a windows program from a random folder",
                      "unsigned exe in programdata appdata temp calling the internet, deleted while running",
                      "adware find.exe from a random bolt downloader folder holding a cpu core",
                      "hidden process no signature beaconing to an outside address"],
    "fileless": ["powershell running a hidden encoded command that downloads code from the internet",
                 "mshta rundll32 regsvr32 certutil pulling and running code from a url",
                 "a trusted windows tool used to run hidden script, window hidden, bypass",
                 "wscript cscript running a script from appdata temp with obfuscated code"],
    "bad_parent": ["word excel outlook started powershell or cmd, a macro launching a shell",
                   "a document or web page spawned a command shell",
                   "svchost or lsass started by the wrong parent, process hollowing",
                   "a windows system name launched by a program that is not services.exe"],
    "beacon": ["the pc keeps connecting to the same outside address on a steady rhythm",
               "regular phone-home heartbeat to a remote ip every few minutes",
               "repeated outbound connection pattern to one external address, command and control"],
    "new_persist": ["a new service scheduled task or wmi subscription was added to start at boot",
                    "something new set itself to run at startup since the last scan",
                    "malware persistence new autostart entry pointing into a temp folder"],
    "contained": ["the pc was auto-contained after a confirmed breach, internet blocked",
                  "quarantined pc calling an outside beacon, netshield blocked it"],
    "disk_smart": ["the disk reports trouble, failing ssd, unreadable sectors, worn out drive",
                   "smart failure disk health not healthy replace the disk"],
    # Access / joining the network
    "arp_block": ["devices cannot connect to wifi even though the password is right",
                  "unbound devices blocked after turning on mac binding",
                  "interface arp set to reply-only so only bound devices work",
                  "phones and new devices cannot get on the network after binding",
                  "some devices did not connect to wifi even after mac binding on"],
    "dhcp_full": ["dhcp pool is full no free address for new devices",
                  "new device gets no ip address, lease pool exhausted",
                  "too many static leases left no room in the pool",
                  "device stuck waiting for a dhcp address"],
    # Loop & switch health
    "broadcast_storm": ["broadcast storm flooding the network", "too many broadcast packets per second",
                        "network slow from a flood of broadcasts", "broadcast traffic spiking",
                        "broadcast spikes from an unmanaged switch loop", "mikrotik port packet rate suddenly high"],
    "mac_flapping": ["mac flapping between ports", "same mac address seen on two switch ports",
                     "mac address keeps moving ports", "duplicate mac bouncing",
                     "mac addresses rapidly switching between mikrotik ports from a loop behind an unmanaged switch"],
    "loop": ["network switching loop", "a port is looped back on itself", "loop between two switch ports",
             "cable plugged into two ports making a loop",
             "shut down or rate-limit the switch port the second a loop or storm begins"],
    "poe_overload": ["poe power budget exceeded on the switch", "too many cameras drawing poe power",
                     "switch running out of poe watts", "powered devices overloading the switch",
                     "power draw spike when all cameras switch to night-vision ir",
                     "forecast power spikes to prevent an unmanaged switch brownout"],
    # Internet & bandwidth
    "bandwidth_hog": ["one device using most of the internet", "a pc is hogging all the bandwidth",
                      "heavy download eating the whole line", "single ip saturating the internet",
                      "which pc phone or camera stream is saturating the isp link"],
    "qos": ["prioritise important traffic with qos", "shape bandwidth per device", "limit a heavy user's speed",
            "apply dynamic qos so nobody starves the line",
            "temporary mikrotik bandwidth queue to throttle heavy downloaders while protecting office pcs"],
    "app_traffic": ["classify which application is using the network", "identify app and website traffic",
                    "name the apps and sites behind the usage", "unknown traffic needs identifying",
                    "tell business traffic from mobile backups video streaming and torrents without manual ip lists"],
    # CCTV
    "camera_down": ["camera stream is dead no video", "cctv feed not live", "camera offline and not streaming",
                    "nvr shows the camera disconnected",
                    "camera feed frozen black or dropping frames even though it still answers ping"],
    "camera_tamper": ["camera tampering lens covered or moved", "cctv view blocked or spray-painted",
                      "someone turned the camera away", "camera image went black from tampering",
                      "camera lens covered blurred unplugged or physically shifted"],
    "camera_outage": ["several cameras went down together", "camera outage lines up with a switch or power loss",
                      "group of cameras offline at the same time", "whole cctv branch dropped at once",
                      "ten cameras died together because one shared unmanaged switch lost power"],
    "camera_reboot": ["reboot the frozen camera to recover it", "power cycle the cctv to bring the stream back",
                      "restart the hung camera", "bounce the camera that stopped responding",
                      "send an onvif reboot command or toggle a smart poe relay to restart a frozen camera"],
    # Employee tracking & data-leak
    "user_identity": ["map this ip to the employee using it", "which user is behind this device",
                      "identify the person on this pc", "put a name to the device on the network",
                      "link live ip and mac on the mikrotik dhcp lease table to employee names and devices"],
    "data_leak": ["large outbound upload leaving the network", "scan outbound data for a leak",
                  "possible data exfiltration out to the internet", "sensitive files being uploaded out",
                  "detect sensitive files source code or client lists leaving the office on mirrored traffic"],
    "after_hours_exfil": ["big data transfer after office hours", "upload at night when nobody is working",
                          "exfiltration outside working hours", "data leaving late at night",
                          "unusual bulk uploads or database downloads outside normal employee shift hours"],
    "quarantine": ["quarantine the device that is leaking data", "isolate the leaking pc from the network",
                   "cut off the machine that is exfiltrating", "block the offending device until checked",
                   "move a compromised or data-leaking pc or mobile into a restricted mikrotik vlan to stop it"],
    # Self-healing & reporting
    "root_cause": ["summarise the root cause of this problem", "explain why this keeps happening",
                   "give the real reason behind the issue", "root cause of the repeated fault",
                   "group dozens of raw alerts into one plain-english incident report"],
    "mikrotik_fix": ["recommend the mikrotik router fix for this", "which router config change fixes this",
                     "the routeros command that solves this", "fix this on the mikrotik",
                     "ready-to-run routeros cli commands to patch firewall gaps ip conflicts or routing bottlenecks"],
    # The small REGULAR issues the office hits again and again - the ones the fixer brain must name and (where
    # safe) solve on its own so nobody chases them by hand every day.
    "ip_conflict": ["two devices use the same ip", "ip conflict on the network", "duplicate ip address",
                    "same ip answered by two devices", "camera and pc fight over one ip every morning",
                    "ip address already in use by another device"],
    "dhcp_conflict": ["a device has a hand-typed static ip inside the router's dhcp range",
                      "static ip clashes with the dhcp pool", "manually set ip collides with dhcp",
                      "conflict by arp response for an ip the router also hands out"],
    "bogus_mac": ["cameras with a fake or cloned mac address", "duplicate non-real mac on cheap cctv",
                  "two devices show the same mac address", "cloned mac confuses the arp table",
                  "ip-mac binding knocks devices offline because of duplicated camera macs"],
    "random_mac": ["phone with a private randomized mac shows as a new device every time",
                   "randomized mac fills the lease table", "new unknown device every day from mac randomization",
                   "private wifi address keeps changing and loses the device history"],
}


# -- master brain: the fix recipe for each kind (what the "child" per-domain handlers run) -------------------
# The master brain knows not just WHAT a problem is but the proven way to end it. For the safe, regular issues
# this lets the app self-heal; the risky kinds (block / expose / reboot / quarantine / DNS) carry a recipe too
# but with auto=False, so they stay a reviewed one-click. `where` names the app action that applies it.
RECIPES = {
    "ip_conflict":   {"fix": "reserve the IP for whoever the router already leases it to (make-static); if the "
                             "other device is a camera we can log in to, switch it to automatic IP so it stops "
                             "claiming the address", "auto": True, "permanent": True, "where": "nd_ipfix.reserve"},
    "dhcp_conflict": {"fix": "make-static the hand-typed IP so the DHCP server reserves it and never hands it to "
                             "anyone else", "auto": True, "permanent": True, "where": "router.reserve"},
    "bogus_mac":     {"fix": "give every camera a unique fixed IP (reservation) so cloned MACs never share an "
                             "address; ideally move cameras onto their own switch", "auto": False,
                      "permanent": True, "where": "binding"},
    "random_mac":    {"fix": "block randomized/private MACs on the WiFi so phones present their real address, or "
                             "accept them as guests - a reviewed choice, not automatic", "auto": False,
                      "permanent": True, "where": "arpblock"},
    "loop":          {"fix": "rate-limit or shut the switch port the loop/storm is on", "auto": False,
                      "permanent": False, "where": "switchbw"},
    "dhcp_full":     {"fix": "reserve fixed gear (cameras/NVR/PCs/printers) OUT of the dynamic pool and set a "
                             "short 30m lease, so rotating phone MACs self-clear instead of filling the pool",
                      "auto": True, "permanent": True, "where": "router"},
    "camera_down":   {"fix": "restart the frozen camera (ONVIF reboot / PoE cycle) once it still answers ping",
                      "auto": False, "permanent": False, "where": "camline.reboot"},
    # Security kinds (Rakesh, 10 Dec: the fixer brain should learn these and respond in all conditions). The
    # response to each is known; a breach response is reviewed (auto=False) so the office is never cut on a false
    # alarm, while clear unsigned adware with no live call is the one the agent already auto-removes.
    "rogue_program": {"fix": "if it's unsigned, in a random ProgramData/AppData/Temp folder and NOT calling the "
                             "internet, the agent auto-removes it and clears its auto-start (reversible); if it IS "
                             "calling out, quarantine the PC then clean + reboot", "auto": False, "permanent": True,
                      "where": "fix-security"},
    "fileless":      {"fix": "a trusted Windows tool (PowerShell/mshta/rundll32...) is running hidden code - quarantine "
                             "the PC, see what it's calling, run Security clean, then change passwords typed on it",
                      "auto": False, "permanent": False, "where": "fix-security"},
    "bad_parent":    {"fix": "a document/web page launched a shell, or a Windows name has the wrong parent - if no "
                             "one ran a macro on purpose, treat as breached: quarantine, Security clean, reboot",
                      "auto": False, "permanent": False, "where": "fix-security"},
    "beacon":        {"fix": "the PC keeps calling one outside address on a steady rhythm - identify the program "
                             "(See what it's calling); quarantine if it isn't a known business tool", "auto": False,
                      "permanent": False, "where": "quarantine"},
    "contained":     {"fix": "the PC is auto-contained after a confirmed breach - clean it over the LAN, then Undo "
                             "(full internet) or keep Limited until it's clean", "auto": False, "permanent": False,
                      "where": "uncontain"},
    "new_persist":   {"fix": "something new set itself to start at boot - if it isn't a program you installed, remove "
                             "that service/task/startup entry (the deep scan clears a rogue's auto-start)",
                      "auto": False, "permanent": True, "where": "fix-security"},
    "disk_smart":    {"fix": "the disk is failing - it can't be fixed in software; rescue the files off it now and "
                             "plan a replacement", "auto": False, "permanent": False, "where": "evacuate"},
    "slow_cpu":      {"fix": "free CPU/RAM; if the hog is a rogue, clean it (Security)", "auto": True,
                      "permanent": False, "where": "fix-cpuram"},
}


def recipe(kind):
    """The master brain's known fix for a problem kind, or None. Child handlers call this to get the recipe to
    run (and whether it is safe to run without asking)."""
    r = RECIPES.get(kind)
    return dict(r) if r else None


# Issue kinds the app CANNOT fix by itself on an unmanaged office LAN (no managed switch, no per-port control,
# no authority over who plugs what in). On Rakesh's network - ~26 standalone PCs on one flat LAN behind a home
# router - the only cure for a cable loop, a broadcast/multicast storm, or the router/ISP dropping is a PHYSICAL
# action a person takes (unplug a cable, find a looped device, call the ISP). Repeatedly escalating these to
# "a permanent fix is better than patching again" is a promise the app can't keep, and it was the source of the
# recurring-issue noise Rakesh saw (3 Dec): the same storm raised 37x, each one claiming a fix exists. These
# are raised as ADVISORY - stated once, clearly, with the one physical thing to do - and never escalated as if
# the app could end them in software.
ADVISORY_KINDS = frozenset({"loop", "storm", "multicast", "mcast", "internet_down", "broadcast_storm"})

# The single physical action for each advisory kind - what to actually do, since the app can't.
ADVISORY_ACTION = {
    "loop":          "A network loop is almost always a cable plugged into two switch/wall ports at once, or a "
                     "small switch looped back on itself. Walk the switches and remove the doubled cable. A "
                     "managed switch with loop-protection (STP) would stop this for good - the app cannot, on "
                     "an unmanaged switch.",
    "storm":         "A broadcast storm is caused by a loop or a faulty device flooding the LAN. Unplug suspect "
                     "devices one at a time (cameras/NVR first) until the rate drops; the busiest-sender MAC in "
                     "the alert points at the culprit. This needs a managed switch to prevent permanently.",
    "broadcast_storm": "Same as a storm: find the looped cable or flooding device by the busiest-sender MAC and "
                     "unplug it. An unmanaged switch cannot be told to rate-limit it.",
    "multicast":     "High multicast is usually a camera, NVR or TV box streaming to every port. IGMP snooping "
                     "on a managed switch confines it - an unmanaged switch cannot, so either accept it as "
                     "normal camera traffic or move the cameras onto their own switch.",
    "mcast":         "High multicast is usually a camera/NVR streaming to every port; confining it needs IGMP "
                     "snooping on a managed switch. Treat it as normal unless it coincides with slowness.",
    "internet_down": "The router/gateway stopped answering. Check the router's power and the ISP line first. If "
                     "it coincides with a storm/loop above, fix that first - the flood knocks the router out, "
                     "the internet itself is fine. The app cannot restart your router or your ISP link.",
}


def is_advisory(kind):
    """True when the app cannot fix this kind in software on an unmanaged LAN - it can only advise a person."""
    return kind in ADVISORY_KINDS


def recurring_report(kb, now=None, window=7 * 86400, min_count=3):
    """Pattern-finder: the problem signatures that keep coming back within the window, worst first, each with
    the master brain's permanent recipe when there is one. This is what escalates a patched-again-and-again
    issue to a permanent fix. Returns [{signature, kind, count, recipe, advisory, action}].

    advisory=True (loop/storm/multicast/internet_down on this unmanaged LAN) means the app has NO software fix:
    the item carries a single plain physical action instead of a recipe, and it is NOT presented as 'a permanent
    fix is better than patching again' - stating that about something the app can't fix is what made the
    recurring-issue list noise (Rakesh, 3 Dec). Fixable kinds (ip/dhcp/arp/bruteforce handling) are unchanged."""
    now = now or time.time()
    out = []
    for sig, stamps in (kb.get("recur") or {}).items():
        n = sum(1 for t in stamps if now - t < window)
        if n >= min_count:
            kind = sig.split("|", 1)[0]
            adv = is_advisory(kind)
            out.append({"signature": sig, "kind": kind, "count": n,
                        "recipe": None if adv else recipe(kind),
                        "advisory": adv,
                        "action": ADVISORY_ACTION.get(kind, "") if adv else ""})
    # Fixable issues first (the app can act on them); advisory ones after (they need a person), each group worst-first.
    out.sort(key=lambda x: (x["advisory"], -x["count"]))
    return out


def seed(kb, force=False):
    """Load the built-in networking curriculum into the brain, once (idempotent, versioned). Returns how many
    phrases were taught (0 when it was already seeded at this version). Called from the app at start-up."""
    kb = _migrate(kb)
    if not force and kb.get("seeded") == SEED_VERSION:
        return 0
    n = 0
    for kind, phrases in KNOWLEDGE.items():
        for p in phrases:
            learn_text(kb, p, kind)
            n += 1
    kb["seeded"] = SEED_VERSION
    return n
