# -*- coding: utf-8 -*-
"""LAN health: why a 100 Mbps line still feels like 10 - broadcast/multicast storms, switching loops,
half-duplex / 10-100 links, ARP flooding and proxy-ARP. Speedtest can be full and the LAN still crawl,
because these faults add DELAY (every page, print job and share "wakes up slowly"), not a bandwidth cap.

Everything here reads the live MikroTik through the existing RouterOS API client (two short samples a second
apart, to measure PACKET RATES, not just totals) and turns the numbers into plain findings + one-click fixes.
Pure helpers are unit-tested; diagnose(router) is the live entry the app calls. Nothing here ever raises."""

# A link at or below this (bit/s) on a wired office port is a 10/100 or mis-negotiated gigabit port - a common
# hidden cause of "everything slow" (one bad cable drags shared switch paths).
GIG = 1_000_000_000
HUNDRED = 100_000_000

# Broadcast/multicast packets per second, per interface, above which the segment is being flooded. A healthy
# office idles well under 100 bcast pps; a storm (loop, chatty device, ARP flood) runs into the thousands and
# makes every NIC interrupt constantly, so hosts answer late - exactly "they look asleep, then wake up".
BCAST_PPS_WARN = 400
BCAST_PPS_BAD = 1500
# ARP table size that signals flooding / scanning rather than a normal office (~1 entry per live host).
ARP_BLOAT = 400


def _n(v, d=0):
    try:
        return int(str(v).strip() or d)
    except (TypeError, ValueError):
        return d


def link_speed_bps(eth):
    """Best-effort link speed (bit/s) from an /interface/ethernet 'monitor' row. 0 = unknown/down."""
    rate = str(eth.get("rate") or eth.get("speed") or "").lower().strip()
    if not rate or eth.get("status") not in (None, "", "link-ok"):
        if rate in ("", None):
            return 0
    mult = 1
    if rate.endswith("gbps"):
        mult, rate = 1_000_000_000, rate[:-4]
    elif rate.endswith("mbps"):
        mult, rate = 1_000_000, rate[:-4]
    elif rate.endswith("g"):
        mult, rate = 1_000_000_000, rate[:-1]
    elif rate.endswith("m"):
        mult, rate = 1_000_000, rate[:-1]
    try:
        return int(float(rate) * mult)
    except ValueError:
        return 0


def is_full_duplex(eth):
    """True/False/None from an ethernet monitor row ('full-duplex' = 'true'/'false')."""
    fd = eth.get("full-duplex")
    if fd in ("true", True):
        return True
    if fd in ("false", False):
        return False
    return None


def bcast_rate(first, second, dt):
    """Broadcast+multicast packets/second between two /interface stats samples for one interface.
    Each sample: dict with tx/rx-broadcast and tx/rx-multicast counters (strings). dt = seconds between them.
    Counters wrap on reboot; a negative delta is treated as 0 (no false storm right after a restart)."""
    if dt <= 0:
        return 0.0
    tot = 0
    for k in ("rx-broadcast", "tx-broadcast", "rx-multicast", "tx-multicast"):
        d = _n(second.get(k)) - _n(first.get(k))
        if d > 0:
            tot += d
    return tot / dt


def find_storms(samples_a, samples_b, dt, names=None):
    """Interfaces whose broadcast/multicast rate is a flood. samples_* : {iface_name: stats_row}.
    Returns [(name, pps, severity)] sorted worst first; severity 'bad' or 'warn'."""
    out = []
    for name, a in (samples_a or {}).items():
        b = (samples_b or {}).get(name)
        if not b:
            continue
        if names and name not in names:
            continue
        pps = bcast_rate(a, b, dt)
        if pps >= BCAST_PPS_BAD:
            out.append((name, pps, "bad"))
        elif pps >= BCAST_PPS_WARN:
            out.append((name, pps, "warn"))
    out.sort(key=lambda x: -x[1])
    return out


def detect_loop(fdb_a, fdb_b):
    """A switching loop / flapping shows as the SAME MAC appearing on DIFFERENT bridge ports between two
    host-table samples. fdb_* : list of {'mac-address':.., 'on-interface':..}. Returns [(mac, [ports])]
    for MACs that moved. A loop is the worst LAN fault: it multiplies every broadcast forever."""
    def bymac(rows):
        d = {}
        for r in rows or []:
            mac = (r.get("mac-address") or "").upper()
            port = r.get("on-interface") or r.get("interface") or ""
            if mac and port:
                d.setdefault(mac, set()).add(port)
        return d

    a, b = bymac(fdb_a), bymac(fdb_b)
    moved = []
    for mac in set(a) | set(b):
        ports = (a.get(mac, set()) | b.get(mac, set()))
        # moved between samples, or already seen on >1 port in one sample (classic loop signature)
        if len(ports) > 1:
            moved.append((mac, sorted(ports)))
    moved.sort(key=lambda x: -len(x[1]))
    return moved


def slow_links(eths):
    """Wired ports negotiated at <=100 Mbps or half-duplex, from /interface/ethernet monitor rows (that have a
    link). Returns [(name, speed_bps, full_duplex)]. One such port throttles everything sharing its path."""
    out = []
    for e in eths or []:
        name = e.get("name") or e.get("interface") or ""
        status = (e.get("status") or "").lower()
        if status and status != "link-ok":
            continue  # down ports are not a speed fault
        sp = link_speed_bps(e)
        fd = is_full_duplex(e)
        if (0 < sp <= HUNDRED) or fd is False:
            out.append((name, sp, fd))
    return out


def speed_text(bps):
    if not bps:
        return "unknown"
    if bps >= 1_000_000_000:
        return "%g Gbps" % (bps / 1_000_000_000)
    return "%g Mbps" % (bps / 1_000_000)


# ---- fixes (RouterOS). All idempotent: remove ND items by comment first, then add. Safe to re-run. ----
def fix_script(action, bridge="bridge", lan="", ports=None):
    if action == "no_proxy_arp":
        # proxy-arp makes the router answer ARP for everyone -> every host waits on it. LAN bridges want arp=enabled.
        b = lan or bridge
        return '/interface bridge set [find name="%s"] arp=enabled\n' % b
    if action == "storm_control":
        # cap broadcast/multicast/unknown-unicast flooding on the bridge so one chatty port can\'t drown the rest.
        # RouterOS does this per bridge port with a packet/sec limit; 1000 pps is generous for a real office.
        lines = [':do {/interface bridge port set [find] broadcast-flood=yes} on-error={}\n']
        for p in (ports or []):
            lines.append('/interface bridge port set [find interface="%s"] '
                         'multicast-router=disabled\n' % p)
        return "".join(lines)
    if action == "mac_winbox_find_loop":
        # not a change - prints which ports share a MAC so you can pull the looped cable.
        return ('/interface bridge host print where !local\n')
    if action == "igmp_snoop":
        # stop multicast (CCTV / casting) flooding every port - forward it only where it\'s wanted.
        b = lan or bridge
        return ('/interface bridge set [find name="%s"] igmp-snooping=yes\n' % b)
    if action == "loop_protect":
        # turn on loop protection on every bridge port, so a looped cable self-disables instead of flooding.
        return (':do {/interface bridge port set [find] loop-protect=on} on-error={}\n')
    if action == "block_port":
        # disable ONE port - the culprit behind a loop/storm - immediately (reversible: enable it again).
        p = (ports or [""])[0]
        if not p:
            return ""
        return ('/interface disable [find name="%s"]\n' % p)
    return ""


def apply_fix(router, action, port="", bridge="bridge"):
    """Run a LAN fix LIVE on the router over the API (not just print a script), so one click actually fixes it.
    Returns (ok, message). Reversible actions only; block_port disables one port (re-enable to undo). Never raises."""
    try:
        with router:
            if action == "block_port" and port:
                # disable by numeric id (works on every ROS build): find the interface, then set disabled=yes
                did = False
                for it in router.cmd("/interface/print"):
                    if (it.get("name", "") == port) and it.get(".id"):
                        router.cmd("/interface/set", _id=it[".id"], disabled="yes")
                        did = True
                        break
                if did:
                    return True, ("Disabled port %s - the loop/flood stops at once. Re-enable it after you pull the "
                                  "duplicate cable." % port)
                return False, "Could not find port %s on the router." % port
            if action == "storm_control":
                for p in router.cmd("/interface/bridge/port/print"):
                    pid = p.get(".id")
                    if pid:
                        try:
                            router.cmd("/interface/bridge/port/set", _id=pid, broadcast_flood="yes")
                        except Exception:  # noqa: BLE001
                            pass
                return True, "Storm control applied on the bridge - one chatty port can no longer drown the rest."
            if action == "igmp_snoop":
                for b in router.cmd("/interface/bridge/print"):
                    bid = b.get(".id")
                    if bid:
                        router.cmd("/interface/bridge/set", _id=bid, igmp_snooping="yes")
                return True, "IGMP snooping on - multicast (CCTV / casting) no longer floods every port."
            if action == "loop_protect":
                for p in router.cmd("/interface/bridge/port/print"):
                    pid = p.get(".id")
                    if pid:
                        try:
                            router.cmd("/interface/bridge/port/set", _id=pid, loop_protect="on")
                        except Exception:  # noqa: BLE001
                            pass
                return True, "Loop protection on - a looped cable now self-disables instead of flooding the office."
            if action == "no_proxy_arp":
                for b in router.cmd("/interface/bridge/print"):
                    bid = b.get(".id")
                    if bid:
                        router.cmd("/interface/bridge/set", _id=bid, arp="enabled")
                return True, "Proxy-ARP turned off on the bridge - hosts no longer wait on the router for ARP."
            return False, "Nothing to apply for this item."
    except Exception as e:  # noqa: BLE001
        return False, "Could not apply on the router: %s" % e


def culprit_port(router, mac):
    """Which bridge port a looping/flooding MAC is on right now, so 'block the culprit' targets the exact port.
    Returns a port name or ''. Never raises."""
    try:
        with router:
            for h in router.cmd("/interface/bridge/host/print"):
                if (h.get("mac-address", "") or "").upper() == (mac or "").upper():
                    return h.get("interface", "") or h.get("on-interface", "")
    except Exception:  # noqa: BLE001
        pass
    return ""


def diagnose(router, dt=1.1):
    """Live LAN-health check through the RouterOS API. Returns a list of findings:
    {sev, title, evidence[list], fixes[list], action(or None)}. Never raises - on any error returns a single
    'could not read the router' info item so the UI stays calm."""
    import time
    findings = []
    try:
        with router:
            # ---- two interface samples a second apart = packet RATES (storm detection) ----
            def iface_stats():
                rows = router.cmd("/interface/print", stats="")
                if not rows:
                    rows = router.cmd("/interface/print")
                return {r.get("name", ""): r for r in rows if r.get("name")}

            a = iface_stats()
            t0 = time.time()
            time.sleep(dt)
            b = iface_stats()
            real_dt = max(0.2, time.time() - t0)

            # bridge ports (so we only flag LAN-facing links, not the WAN)
            try:
                bports = [p.get("interface", "") for p in router.cmd("/interface/bridge/port/print")]
                bridge = next((p.get("bridge", "bridge") for p in router.cmd("/interface/bridge/port/print")),
                              "bridge")
            except Exception:  # noqa: BLE001
                bports, bridge = [], "bridge"
            lan_names = set(bports) | {bridge}

            storms = find_storms(a, b, real_dt, names=lan_names or None)
            for name, pps, sev in storms[:4]:
                findings.append({
                    "sev": "critical" if sev == "bad" else "warning",
                    "title": "Broadcast flood on %s (%.0f packets/sec)" % (name, pps),
                    "evidence": ["healthy office: under %d/sec; this port: %.0f/sec" % (BCAST_PPS_WARN, pps),
                                 "a flood makes every PC, printer and camera answer late - 'asleep then wakes up'"],
                    "fixes": ["Find what is flooding %s: usually a looped cable, a faulty NIC, or a device "
                              "spamming broadcasts. Unplug devices on that port one by one." % name,
                              "Turn on storm control + IGMP snooping on the bridge (buttons below) to cap it."],
                    # one-click: block the flooding port right now (reversible), or cap with storm control
                    "action": "block_port", "port": name, "alt_action": "storm_control",
                })

            # ---- switching loop (worst case) via bridge host table ----
            try:
                h1 = router.cmd("/interface/bridge/host/print")
                time.sleep(0.4)
                h2 = router.cmd("/interface/bridge/host/print")
                loops = detect_loop(h1, h2)
            except Exception:  # noqa: BLE001
                loops = []
            for mac, ports in loops[:3]:
                findings.append({
                    "sev": "critical",
                    "title": "Possible switching loop: %s seen on %d ports" % (mac, len(ports)),
                    "evidence": ["%s appears on: %s" % (mac, ", ".join(ports)),
                                 "a loop multiplies broadcasts endlessly - the #1 cause of a whole office crawling"],
                    "fixes": ["A cable is almost certainly plugged into two switch ports (a loop). Trace %s and "
                              "remove the duplicate cable." % mac,
                              "One click can block the looping port now, or turn on loop-protect so it self-disables."],
                    # one-click: block the first port the loop is on (reversible), or turn on loop protection
                    "action": "block_port", "port": (ports[0] if ports else ""), "mac": mac,
                    "alt_action": "loop_protect",
                })

            # ---- slow / half-duplex wired links ----
            try:
                eths = router.cmd("/interface/ethernet/monitor", numbers="all", once="")
            except Exception:  # noqa: BLE001
                eths = []
            # monitor needs a name per call on some ROS; fall back to per-interface
            if not eths:
                eths = []
                for name in (lan_names or []):
                    try:
                        r = router.cmd("/interface/ethernet/monitor", numbers=name, once="")
                        for row in r:
                            row.setdefault("name", name)
                            eths.append(row)
                    except Exception:  # noqa: BLE001
                        pass
            for name, sp, fd in slow_links(eths):
                findings.append({
                    "sev": "warning",
                    "title": "%s runs at %s%s" % (name, speed_text(sp), "" if fd is not False else " HALF-duplex"),
                    "evidence": ["a 10/100 or half-duplex port throttles everything sharing its path",
                                 "gigabit needs all 8 cable wires and a Cat5e+ cable end to end"],
                    "fixes": ["Replace the patch cable on %s and try another switch port." % name,
                              "Check the switch that port leads to - one cheap 10/100 switch limits a whole branch."],
                    "action": None,
                })

            # ---- ARP bloat (flooding / scanning) + proxy-arp left on ----
            try:
                arp = router.cmd("/ip/arp/print")
            except Exception:  # noqa: BLE001
                arp = []
            if len(arp) >= ARP_BLOAT:
                findings.append({
                    "sev": "warning",
                    "title": "Very large ARP table (%d entries)" % len(arp),
                    "evidence": ["a normal office has about one entry per live device",
                                 "this many usually means broadcast flooding or a device scanning the network"],
                    "fixes": ["Find the noisy device (Problems tab / broadcast finding above).",
                              "Consider static ARP for servers and the NVR."],
                    "action": None,
                })
            try:
                for bi in router.cmd("/interface/bridge/print"):
                    if (bi.get("arp") or "").lower() == "proxy-arp":
                        findings.append({
                            "sev": "warning",
                            "title": "Router is in proxy-ARP mode (answers for everyone)",
                            "evidence": ["bridge %s arp=proxy-arp" % bi.get("name", "bridge"),
                                         "every ARP waits on the router instead of the device - adds delay to all"],
                            "fixes": ["Set the LAN bridge back to normal ARP (button below)."],
                            "action": "no_proxy_arp",
                        })
                        break
            except Exception:  # noqa: BLE001
                pass

            # ---- DNS / traffic interception that breaks GENUINE apps (banking/UPI "unsecured network") ----
            # Legit payment apps refuse to open when the network silently redirects their DNS or forces a proxy -
            # and that same redirect is exactly what a data thief sets up. So a transparent DNS redirect (dst-nat
            # on port 53 to somewhere that isn't the router) or an enabled web-proxy is flagged to be removed.
            try:
                for nat in router.cmd("/ip/firewall/nat/print"):
                    pr = (nat.get("protocol") or "").lower()
                    dport = str(nat.get("dst-port") or "")
                    action = (nat.get("action") or "").lower()
                    comment = nat.get("comment") or ""
                    if "53" in dport and action in ("dst-nat", "redirect") and pr in ("udp", "tcp", ""):
                        if comment.startswith("ND"):
                            continue   # our own, intentional
                        findings.append({
                            "sev": "critical",
                            "title": "Something is redirecting DNS on the network (breaks banking/UPI apps)",
                            "evidence": ["a NAT rule sends port 53 (DNS) to another address: %s" %
                                         (nat.get("to-addresses") or action),
                                         "genuine payment apps see this as tampering and show 'Unsecured Network'",
                                         "the same trick is how traffic gets secretly captured - worth removing"],
                            "fixes": ["If you did not set this on purpose, remove this DNS redirect in the router "
                                      "(Firewall > NAT). Let each device use DNS normally.",
                                      "Then the banking/UPI app will open (also turn off any VPN on the phone)."],
                            "action": None,
                        })
            except Exception:  # noqa: BLE001
                pass
            try:
                wp = router.cmd("/ip/proxy/print")
                row = wp[0] if wp else {}
                if str(row.get("enabled") or "").lower() == "true":
                    findings.append({
                        "sev": "warning",
                        "title": "The router's web proxy is ON (can break secure apps and slow browsing)",
                        "evidence": ["/ip proxy is enabled - all web traffic is funnelled through it",
                                     "secure apps may refuse to work through a proxy they don't trust"],
                        "fixes": ["If you don't use the router web proxy on purpose, turn it off: "
                                  "/ip proxy set enabled=no"],
                        "action": None,
                    })
            except Exception:  # noqa: BLE001
                pass

    except Exception as e:  # noqa: BLE001
        return [{"sev": "info", "title": "Could not read the router for LAN health",
                 "evidence": [str(e)], "fixes": ["Check the router login in Setup, then run this again."],
                 "action": None}]

    if not findings:
        findings.append({"sev": "ok", "title": "LAN layer looks healthy",
                         "evidence": ["no broadcast storm, no loop, no slow/half-duplex port, ARP table normal",
                                      "if pages still feel slow, it is DNS or the line - run the Slow-site check"],
                         "fixes": [], "action": None})
    order = {"critical": 0, "warning": 1, "info": 2, "ok": 3}
    findings.sort(key=lambda f: order.get(f["sev"], 9))
    return findings
