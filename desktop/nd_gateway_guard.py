"""nd_gateway_guard.py - detect + mitigate the "switch stole the router's IP" outage.

9.144 (Rakesh, 28 Dec 16:26): "today is the second time tp link switches ip changed to 0.1
automatically and my whole internet goes down... i need a proper protection from that, i
need to fully reset microtik today because of that".

Failure mode
------------
Rakesh's TP-Link ES216G ships with a DEFAULT management IP of 192.168.0.1. When its config
gets wiped (power cut without saving, reset button nudge, firmware glitch, factory
default on reboot), it comes back on 192.168.0.1 - the MikroTik's own gateway IP. Both
boxes answer ARP for .1. Every PC's ARP cache then starts resolving the gateway to
whichever one replied last; traffic going to the switch is a dead end (no route to the
internet) and the whole office loses internet for an hour until Rakesh resets the
MikroTik + walks over to the switch and re-sets its IP in its own web UI.

What this module does
---------------------
1. Learn the router's REAL MAC once from RouterOS (/interface/ethernet/print or
   /ip/address/print).
2. Every 30 s, read the admin PC's ARP cache. If the gateway IP resolves to a MAC that
   is NOT the router's real MAC, raise a P1 alert naming the imposter MAC + its OUI
   vendor.
3. Pin a STATIC ARP entry on the admin PC (netsh) so even during the conflict the admin
   PC itself can still talk to the real router. This is what keeps the admin app working
   long enough for Rakesh to see the alert and recover.

The agent side (every PC) is handled by the PC agent in a separate commit; this module
is admin-only so the first-line defence ships right now.
"""
from __future__ import annotations
import re
import subprocess
import threading
import time


def _norm_mac(m):
    return (m or "").lower().replace("-", ":").strip()


def router_mac(router, router_ip="192.168.0.1"):
    """Read the MikroTik's REAL MAC. Tries /ip/address (lists the gateway address with its
    interface) then /interface/ethernet/print. Returns the MAC string ("aa:bb:cc:dd:ee:ff")
    or "" when no match. Never raises."""
    if router is None:
        return ""
    try:
        addrs = router.cmd("/ip/address/print")
    except Exception:
        addrs = []
    iface = ""
    for a in addrs:
        if (a.get("address") or "").split("/")[0] == router_ip:
            iface = a.get("interface", "")
            break
    try:
        ifs = router.cmd("/interface/ethernet/print")
    except Exception:
        ifs = []
    if iface:
        for i in ifs:
            if i.get("name") == iface:
                return _norm_mac(i.get("mac-address"))
    # fall back: first LAN-bridge ether MAC
    for i in ifs:
        if _norm_mac(i.get("mac-address")):
            return _norm_mac(i.get("mac-address"))
    return ""


def admin_pc_arp_for(gw_ip):
    """Read the admin PC's ARP cache for one IP. Returns the MAC string or ""."""
    try:
        out = subprocess.run(["arp", "-a", gw_ip], capture_output=True, text=True,
                             timeout=5,
                             creationflags=0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0).stdout or ""
    except Exception:
        out = ""
    m = re.search(r"\d+\.\d+\.\d+\.\d+\s+([0-9a-fA-F]{2}([-:][0-9a-fA-F]{2}){5})", out)
    return _norm_mac(m.group(1)) if m else ""


def pin_admin_arp(gw_ip, gw_mac, iface_name=""):
    """Pin a STATIC ARP entry on the admin PC: even if a switch claims .1, the admin PC
    still reaches the real router by MAC. Windows: `netsh interface ip add neighbors
    "<adapter>" <ip> <mac-dash-separated>`. Idempotent (adds then deletes-then-adds on
    'already exists'). Returns True on success, False on any failure.

    iface_name is optional - if blank, we try `route print` to find the default-gateway
    adapter. Still works without it on a one-adapter PC."""
    if not gw_ip or not gw_mac:
        return False
    # netsh wants dash-separated MAC
    mac_n = gw_mac.replace(":", "-").lower()
    # Figure out the adapter if not given.
    if not iface_name:
        try:
            out = subprocess.run(["route", "print", "-4"], capture_output=True, text=True,
                                 timeout=6,
                                 creationflags=0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0).stdout or ""
        except Exception:
            out = ""
        # line like "0.0.0.0 0.0.0.0 192.168.0.1 192.168.0.70  25"
        m = re.search(r"\s0\.0\.0\.0\s+0\.0\.0\.0\s+" + re.escape(gw_ip) + r"\s+(\S+)\s", out)
        local_ip = m.group(1) if m else ""
        # Now map local_ip -> adapter name via `netsh interface ip show config`
        if local_ip:
            try:
                cfg = subprocess.run(["netsh", "interface", "ip", "show", "config"],
                                     capture_output=True, text=True, timeout=6,
                                     creationflags=0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0).stdout or ""
            except Exception:
                cfg = ""
            cur = ""
            for line in cfg.splitlines():
                mline = re.match(r'Configuration for interface "(.+)"', line)
                if mline:
                    cur = mline.group(1); continue
                if local_ip in line and cur:
                    iface_name = cur; break
    if not iface_name:
        iface_name = "Ethernet"       # last-resort guess; failure is survivable
    def _run(args):
        try:
            return subprocess.run(args, capture_output=True, text=True, timeout=6,
                                   creationflags=0x08000000 if hasattr(subprocess, "CREATE_NO_WINDOW") else 0)
        except Exception:
            return None
    # delete any stale entry, then add the right one
    _run(["netsh", "interface", "ip", "delete", "neighbors", iface_name, gw_ip])
    r = _run(["netsh", "interface", "ip", "add", "neighbors", iface_name, gw_ip, mac_n])
    return bool(r and r.returncode == 0)


def check_watched_switches(router, watched, gw_ip):
    """9.149 (Rakesh, 28 Dec 17:11 "done but make sure it will stay like that"):
    After Rakesh presses Save Configuration on the TP-Link ES216G at a safe IP (say .3), we
    want to verify every 30 s that it is STILL at that IP and has NOT reverted to .1 (the
    default that caused both outages).

    Args
    ----
    router  : connected RouterOS instance (read-only; we ask it for its ARP table because
              RouterOS sees the whole LAN not just the admin PC's cache).
    watched : list of dicts {mac, expected_ip, label} from settings['watched_switches'].
    gw_ip   : the gateway IP string (so we flag a watched-switch MAC that moved to gateway).

    Returns a list of findings, each {label, mac, expected_ip, seen_ip, state} where state
    is one of 'ok' / 'moved' / 'at-gateway' / 'missing'. Never raises."""
    if not router or not watched:
        return []
    try:
        arp = router.cmd("/ip/arp/print")
    except Exception:
        return []
    by_mac = {}
    for a in arp:
        m = _norm_mac(a.get("mac-address"))
        ip = (a.get("address") or "").strip()
        if m and ip:
            by_mac.setdefault(m, []).append(ip)
    out = []
    for w in watched:
        wm = _norm_mac(w.get("mac"))
        wip = (w.get("expected_ip") or "").strip()
        label = w.get("label") or "switch"
        if not wm:
            continue
        seen = by_mac.get(wm) or []
        if not seen:
            out.append({"label": label, "mac": wm, "expected_ip": wip,
                        "seen_ip": "", "state": "missing"}); continue
        if gw_ip and gw_ip in seen:
            out.append({"label": label, "mac": wm, "expected_ip": wip,
                        "seen_ip": gw_ip, "state": "at-gateway"}); continue
        if wip and wip not in seen:
            out.append({"label": label, "mac": wm, "expected_ip": wip,
                        "seen_ip": seen[0], "state": "moved"}); continue
        out.append({"label": label, "mac": wm, "expected_ip": wip,
                    "seen_ip": seen[0], "state": "ok"})
    return out


def start_guard(app, gw_ip_fn, settings_fn, alert_fn, interval=30):
    """Start the background guard loop in a daemon thread. Called by the admin app once
    at startup.

    Args
    ----
    app         : the admin instance (used only for after() to marshal back to the UI).
    gw_ip_fn    : callable returning the current gateway IP ("192.168.0.1").
    settings_fn : callable returning the app settings dict (so router login + safe-mode
                  + the pinned MAC are read fresh each tick).
    alert_fn    : callable(sev, title, body) - the admin app's own alert raiser.
    interval    : seconds between checks (default 30 s = ARP cache is fresh enough to
                  catch the conflict within a minute of the switch stealing the IP).

    The real router MAC is learned once per hour from RouterOS; between learns we trust
    the cached value so transient RouterOS unreachability doesn't disarm the guard.
    """
    def loop():
        learned_mac = ""
        learned_at = 0.0
        last_alert_mac = ""
        last_pinned_mac = ""
        last_pinned_at = 0.0
        prev_gw_alive = True
        last_switch_state = {}      # mac -> last reported state (dedup alerts across ticks)
        while True:
            try:
                gw = gw_ip_fn() or "192.168.0.1"
                # 9.147 (Rakesh, 28 Dec 16:58 "double check everything all interconnected and
                # related functions are parts which can make things worse or good both"):
                # Invalidate the cached router MAC after any gateway-down ride, because the router
                # may have come back up with different hardware or a swapped interface. Trusting a
                # stale MAC + pinning it to the admin PC would strand the admin PC permanently.
                gw_alive_now = admin_pc_arp_for(gw) != ""
                if prev_gw_alive and not gw_alive_now:
                    prev_gw_alive = False
                elif gw_alive_now and not prev_gw_alive:
                    prev_gw_alive = True
                    learned_mac = ""; learned_at = 0.0  # force a re-learn of the real MAC
                # learn or refresh the router MAC roughly once per hour (and immediately
                # when we don't have one yet). We also use the same RouterOS session to
                # check each watched switch, so this call pulls double duty.
                s = settings_fn() or {}
                watched = s.get("watched_switches") or []
                need_mac_refresh = (not learned_mac or (time.time() - learned_at) > 3600)
                if need_mac_refresh or watched:
                    try:
                        import nd_routeros as RO
                        rt = RO.RouterOS(RO.clean_host(s.get("router_host") or gw),
                                         s.get("router_user") or "fanair",
                                         s.get("router_pw") or "",
                                         timeout=8)
                        rt.connect()
                        try:
                            if need_mac_refresh:
                                m = router_mac(rt, gw)
                                if m:
                                    learned_mac = m; learned_at = time.time()
                            # 9.149: verify every watched switch is still at its expected IP
                            if watched:
                                findings = check_watched_switches(rt, watched, gw)
                                for f in findings:
                                    key = f["mac"]
                                    prev = last_switch_state.get(key, "")
                                    state = f["state"]
                                    if state != prev:
                                        last_switch_state[key] = state
                                        if state == "at-gateway":
                                            body = (f"{f['label']} (MAC {f['mac']}) is NOW answering "
                                                    f"the gateway IP {gw} - it has reverted to its "
                                                    "default IP. This is the condition that killed "
                                                    "office internet twice. Open the switch web UI "
                                                    f"(it was at {f['expected_ip']}), set it back to "
                                                    f"{f['expected_ip']} and press SAVE CONFIGURATION.")
                                            try: alert_fn("P1", f"Watched switch reverted to the gateway IP", body)
                                            except Exception: pass
                                        elif state == "moved":
                                            body = (f"{f['label']} (MAC {f['mac']}) moved from "
                                                    f"{f['expected_ip']} to {f['seen_ip']}. If this "
                                                    "was intentional, update the watched-switch "
                                                    "entry in Setup. If not, check that nobody has "
                                                    "pressed reset on the switch.")
                                            try: alert_fn("P2", f"Watched switch IP changed", body)
                                            except Exception: pass
                                        elif state == "missing":
                                            body = (f"{f['label']} (MAC {f['mac']}) is not answering "
                                                    "ARP on the LAN. Switch may be powered off, "
                                                    "unplugged or dead.")
                                            try: alert_fn("P2", f"Watched switch is offline", body)
                                            except Exception: pass
                        finally:
                            try: rt.close()
                            except Exception: pass
                    except Exception:
                        pass
                if not learned_mac:
                    # Nothing to compare against yet; let the next loop retry.
                    time.sleep(interval); continue
                seen = admin_pc_arp_for(gw)
                if seen and seen != learned_mac:
                    # IMPOSTER. Pin ourselves to the real MAC first (keep the admin app
                    # working), then alert.
                    try:
                        pin_admin_arp(gw, learned_mac)
                        last_pinned_mac = learned_mac; last_pinned_at = time.time()
                    except Exception: pass
                    if seen != last_alert_mac:
                        last_alert_mac = seen
                        try:
                            vendor = _vendor_from_oui(seen)
                        except Exception:
                            vendor = ""
                        body = (f"The gateway {gw} is now answering from MAC {seen}"
                                + (f" ({vendor})" if vendor else "")
                                + f", but the real MikroTik MAC is {learned_mac}. "
                                "A device on the LAN has taken the router's IP - this is "
                                "how the office internet drops. The admin PC has been "
                                "pinned to the real router MAC so this app keeps working; "
                                "every other PC on the LAN may already be routing to the "
                                "imposter. Find the device with the imposter MAC and change "
                                "its IP back in its own web UI (TP-Link ES216G defaults to "
                                ".1 after a config wipe - that is usually the cause).")
                        try:
                            alert_fn("P1", f"Gateway IP conflict: {gw} answered by a second device", body)
                        except Exception:
                            pass
                elif seen and seen == learned_mac and last_alert_mac:
                    # Recovered: clear the one-shot flag so the next event alerts again.
                    last_alert_mac = ""
                # 9.147: auto-clear a stale static-ARP pin after 24 h of no conflict. The pin was
                # a safety measure during an outage; keeping it forever means a replaced router
                # with a new MAC can never be reached by the admin PC. One day without trouble is
                # plenty.
                if last_pinned_mac and (time.time() - last_pinned_at) > 86400:
                    try:
                        import subprocess as _sp, os as _os
                        _sp.run(["netsh", "interface", "ip", "delete", "neighbors",
                                 "Ethernet", gw],
                                capture_output=True, timeout=6,
                                creationflags=0x08000000 if _os.name == "nt" else 0)
                    except Exception:
                        pass
                    last_pinned_mac = ""; last_pinned_at = 0.0
            except Exception:
                pass
            time.sleep(interval)
    t = threading.Thread(target=loop, daemon=True, name="nd-gateway-guard")
    t.start()
    return t


# ---- tiny OUI -> vendor hint, only for names that show up on Rakesh's LAN ----------
_OUI_HINTS = {
    "50:c7:bf": "TP-Link", "cc:32:e5": "TP-Link", "b0:48:7a": "TP-Link",
    "c0:4a:00": "TP-Link",
    "00:e0:4c": "Realtek-chipset switch", "d8:49:2f": "Realtek-chipset switch",
    "00:1b:17": "Cisco SMB", "00:0f:f8": "HP ProCurve", "fc:ec:da": "Ubiquiti",
}


def _vendor_from_oui(mac):
    m = _norm_mac(mac)
    return _OUI_HINTS.get(m[:8], "")
