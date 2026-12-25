#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Network Doctor - scan engine (nd_core)
=========================================================
A separate desktop app. It does not need WinBox, router logins or any other tool.

How it stays accurate where ordinary IP scanners get confused:
  * Live ARP sweep (every device must answer ARP, even with ping blocked).
  * Repeated ARP rounds with a cleared cache (run as administrator) so TWO
    devices answering for ONE IP are caught = real IP-conflict detection.
  * Reads each PC's CURRENT name from the PC itself (NetBIOS), plus UPnP
    device descriptions, web-page titles and open services to identify it.
  * Remembers every device by MAC in its own database (first seen, last seen,
    old IPs, your labels) so old records never mix with live ones.
  * Explains repeated names (randomized Wi-Fi MAC, cable + Wi-Fi, cloned PC).
  * Loop / storm checks: broadcast rate, gateway packet loss and latency,
    duplicate ping replies, optional echo test.
  * Rogue DHCP check: asks every DHCP server on the LAN to answer.

Runs on plain Python 3.9+ (Tkinter is included with Python on Windows).
Optional: Scapy + Npcap unlock extra packet-level tests automatically.
"""

import csv
import ctypes
import datetime as dt
import html
import ipaddress
import json
import os
import random
import re
import shlex
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor

import nd_linux
import nd_ranges as NR

APP = "Network Doctor"
VERSION = "3.18.0"
IS_WIN = os.name == "nt"


def _quiet_subprocesses():
    """8.20 (Rakesh, 11 Dec: "Pop up are also flickering till now"): the app has no console of its own, so every
    console tool it runs (arp, netsh, ping, icacls, powershell...) briefly flashed a black window unless that one
    call remembered CREATE_NO_WINDOW - about 30 calls did not. Make it the default for every call; a call that
    sets its own creationflags is left exactly as it is."""
    if not IS_WIN or getattr(subprocess.Popen, "_nd_quiet", False):
        return
    base = subprocess.Popen

    class QuietPopen(base):
        _nd_quiet = True

        def __init__(self, *a, **kw):
            if not kw.get("creationflags") and len(a) < 13:
                kw["creationflags"] = 0x08000000      # CREATE_NO_WINDOW
            super().__init__(*a, **kw)

    subprocess.Popen = QuietPopen


_quiet_subprocesses()
IS_MAC = sys.platform == "darwin"
IS_LINUX = not IS_WIN and not IS_MAC  # covers Linux and other Unix-likes - this app ships a Linux build only
# Installed from the Microsoft Store (MSIX): Windows keeps it under ...\WindowsApps\ and the Store updates it
IS_STORE = IS_WIN and "\\windowsapps\\" in (getattr(sys, "executable", "") or "").lower()
if getattr(sys, "frozen", False):
    HERE = os.path.dirname(sys.executable)
else:
    HERE = os.path.dirname(os.path.abspath(__file__))
if IS_WIN:
    DATA_DIR = os.path.join(os.environ.get("APPDATA", HERE), "NetworkDoctor")
elif IS_MAC:  # never inside the .app bundle (read-only / moved by macOS)
    DATA_DIR = os.path.join(os.path.expanduser("~"), "Library", "Application Support", "NetworkDoctor")
else:
    DATA_DIR = os.path.join(os.path.expanduser("~"), ".local", "share", "NetworkDoctor")
DB_PATH = os.path.join(DATA_DIR, "devices_db.json")
OUI_PATH = os.path.join(DATA_DIR, "oui_cache.json")
REPORT_DIR = os.path.join(os.path.expanduser("~"), "Documents", "NetworkDoctor Reports")

# Linux "start at login" (Setup > "Start at login" - see NetworkDoctor.py's toggle_autostart()): every
# desktop environment (GNOME, KDE, XFCE, Cinnamon, ...) honours a .desktop file dropped in
# ~/.config/autostart - no systemd unit, service, or root needed, unlike the Scheduled Task (Windows) or
# LaunchAgent plist (Mac) used for the same checkbox on those platforms.
LINUX_AUTOSTART_DIR = os.path.join(os.path.expanduser("~"), ".config", "autostart")
LINUX_AUTOSTART_FILE = os.path.join(LINUX_AUTOSTART_DIR, "networkdoctor.desktop")


def linux_autostart_entry(cmd_args):
    """The .desktop file content that starts Network Doctor minimised at login by running `cmd_args`
    (e.g. ["/opt/networkdoctor/NetworkDoctor", "--minimized"]) - shell-quoted so a path with spaces still
    works."""
    exec_line = " ".join(shlex.quote(a) for a in cmd_args)
    return ("[Desktop Entry]\n"
            "Type=Application\n"
            "Name=Network Doctor\n"
            f"Exec={exec_line}\n"
            "Terminal=false\n"
            "Hidden=false\n"
            "NoDisplay=false\n"
            "X-GNOME-Autostart-enabled=true\n")

# Advanced ("Pro") features (auto-defense, remote access, packet capture, security check, exposure, users &
# audit) ship INSIDE this one public app but stay locked. They unlock only when a licence signed with the
# owner's private key is installed (Setup > Pro / Activate). No other user - and no internal tester - can
# unlock them, because only the owner holds the signing key; the same licence mechanism issues paid
# licences later. Verification is in nd_license (pure-Python Ed25519, no extra dependencies).
def _pro_enabled():
    # Developer / CI override: honoured ONLY when running from source, never in a shipped (frozen) build,
    # so setting an env var can never bypass the licence on an installed app.
    if not getattr(sys, "frozen", False) and os.environ.get("ND_EDITION", "").lower() == "pro":
        return True
    try:
        import nd_license
        ok, _info = nd_license.is_licensed(DATA_DIR)
        if ok:
            return True
        # Free trial: Pro features work for the first TRIAL_DAYS so a buyer can evaluate the full app before
        # paying, then it reverts to free until they paste a licence (Rakesh, 14 Dec: sell Pro).
        active, _days = nd_license.trial_status(DATA_DIR)
        if active:
            return True
    except Exception:
        pass
    try:   # owner activation: the app owner unlocked Pro on his own build by signing in with his email
        import nd_owner
        ok2, _p = nd_owner.is_owner_activated(DATA_DIR)
        return bool(ok2)
    except Exception:
        return False


def pro_info():
    """The verified licence payload (email, plan, exp) when Pro is unlocked, else None."""
    if not getattr(sys, "frozen", False) and os.environ.get("ND_EDITION", "").lower() == "pro":
        return {"email": "dev@localhost", "plan": "pro", "exp": 0}
    try:
        import nd_license
        ok, info = nd_license.is_licensed(DATA_DIR)
        if ok:
            return info
    except Exception:
        pass
    try:
        import nd_owner
        ok2, p = nd_owner.is_owner_activated(DATA_DIR)
        if ok2:
            return p
    except Exception:
        pass
    return None


IS_PRO = _pro_enabled()


def refresh_pro():
    """Re-evaluate the licence (after one is installed or removed). Returns the new IS_PRO."""
    global IS_PRO
    IS_PRO = _pro_enabled()
    return IS_PRO


# ==========================================================================
# helpers
# ==========================================================================
# --------------------------------------------------------------------------
# Name lookups that still work when this PC's own DNS server does not answer (a wrong DNS from a second router,
# the website firewall stopped while the PC points to itself, ISP DNS down). Only used after a normal lookup fails.
PUBLIC_DNS = ("1.1.1.1", "8.8.8.8", "9.9.9.9", "208.67.222.222")
_orig_getaddrinfo = socket.getaddrinfo
_dns_cache = {}
_dns_state = {"fallback_used": 0, "last_host": ""}


def _skip_name(msg, off):
    while True:
        ln = msg[off]
        if ln == 0:
            return off + 1
        if ln & 0xC0 == 0xC0:
            return off + 2
        off += ln + 1


def public_resolve(host, timeout=2.0):
    """IPv4 addresses of host asked directly from public DNS servers, or []."""
    host = host.strip(".").lower()
    hit = _dns_cache.get(host)
    if hit and time.time() - hit[0] < 600:
        return hit[1]
    q = b"".join(bytes([len(p)]) + p.encode("idna") for p in host.split(".")) + b"\x00"
    for server in PUBLIC_DNS:
        qid = random.randint(1, 0xFFFF)
        pkt = struct.pack("!HHHHHH", qid, 0x0100, 1, 0, 0, 0) + q + struct.pack("!HH", 1, 1)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.settimeout(timeout)
            s.sendto(pkt, server if isinstance(server, tuple) else (server, 53))
            data, _ = s.recvfrom(4096)
            if struct.unpack("!H", data[:2])[0] != qid:
                continue
            an = struct.unpack("!H", data[6:8])[0]
            off = _skip_name(data, 12) + 4
            ips = []
            for _ in range(an):
                off = _skip_name(data, off)
                typ, _cls, _ttl, rdlen = struct.unpack("!HHIH", data[off:off + 10])
                off += 10
                if typ == 1 and rdlen == 4:
                    ips.append(socket.inet_ntoa(data[off:off + 4]))
                off += rdlen
            if ips:
                _dns_cache[host] = (time.time(), ips)
                return ips
        except (OSError, struct.error, IndexError):
            continue
        finally:
            s.close()
    return []


def _getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    try:
        return _orig_getaddrinfo(host, port, family, type, proto, flags)
    except socket.gaierror:
        h = host.decode() if isinstance(host, bytes) else (host or "")
        if ("." not in h or re.fullmatch(r"[\d.]+|[0-9a-fA-F:]+", h) or
                h.lower().endswith((".local", ".lan", ".home", ".internal", ".localdomain"))):
            raise
        ips = public_resolve(h)
        if not ips:
            raise
        _dns_state["fallback_used"] += 1
        _dns_state["last_host"] = h
        out = []
        for ip in ips:
            out += _orig_getaddrinfo(ip, port, socket.AF_INET, type, proto, flags)
        return out


socket.getaddrinfo = _getaddrinfo


def run(cmd, timeout=10):
    kw = {"creationflags": 0x08000000} if IS_WIN else {}
    try:
        r = subprocess.run(cmd, capture_output=True, stdin=subprocess.DEVNULL, text=True, timeout=timeout,
                           errors="replace", **kw)
        return r.stdout or ""
    except Exception:
        return ""


def norm_mac(m):
    if not m:
        return ""
    if isinstance(m, (bytes, bytearray)):
        m = bytes(m).hex()
    parts = re.split(r"[:\-]", str(m).strip())
    if len(parts) == 6 and all(re.fullmatch(r"[0-9A-Fa-f]{1,2}", x) for x in parts):
        m = "".join(x.zfill(2) for x in parts)
    h = re.sub(r"[^0-9A-Fa-f]", "", str(m)).upper()
    return ":".join(h[i:i + 2] for i in range(0, 12, 2)) if len(h) == 12 else ""


def is_random_mac(mac):
    return bool(mac) and (int(mac[1], 16) & 2) != 0


def is_bad_mac(mac):
    return (not mac) or mac in ("00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF") or bool(int(mac[0:2], 16) & 1)


def ip_key(ip):
    try:
        return int(ipaddress.IPv4Address(ip))
    except Exception:
        return 1 << 40


def _linux_has_net_caps():
    """True when this process holds CAP_NET_RAW and CAP_NET_ADMIN - what the .deb's postinst grants via
    setcap (see linux/build_deb.sh) instead of full root, specifically so the app never needs sudo to run.
    is_admin() below used to miss this entirely (a plain euid==0 check), so every Linux .deb install showed
    "need administrator" and skipped the extra IP-conflict ARP rounds even though it already had everything
    those rounds need."""
    try:
        with open("/proc/self/status", encoding="ascii", errors="replace") as f:
            for line in f:
                if line.startswith("CapEff:"):
                    eff = int(line.split()[1], 16)
                    CAP_NET_ADMIN, CAP_NET_RAW = 1 << 12, 1 << 13
                    return bool(eff & CAP_NET_ADMIN) and bool(eff & CAP_NET_RAW)
    except Exception:
        pass
    return False


def is_admin():
    if not IS_WIN:
        if hasattr(os, "geteuid") and os.geteuid() == 0:
            return True
        return IS_LINUX and _linux_has_net_caps()
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def now_s():
    return dt.datetime.now().strftime("%Y-%m-%d %H:%M")


# ==========================================================================
# network discovery primitives
# ==========================================================================
def detect_network():
    gw = lip = None
    if IS_WIN:
        out = run(["route", "print", "-4", "0.0.0.0"], 10)
        active = out.split("Persistent Routes")[0]
        routes = re.findall(r"^\s*0\.0\.0\.0\s+0\.0\.0\.0\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+\.\d+\.\d+\.\d+)\s+(\d+)",
                            active, re.M)
        if routes:
            gw, lip, _ = min(routes, key=lambda r: int(r[2]))  # lowest metric = the route Windows really uses
    elif IS_MAC:
        m = re.search(r"gateway:\s*(\d+\.\d+\.\d+\.\d+)", run(["route", "-n", "get", "default"], 5))
        if m:
            gw = m.group(1)
    else:
        m = re.search(r"default via (\S+)", run(["ip", "route", "show", "default"], 5))
        gw = m.group(1) if m else nd_linux.default_gateway()[0]
    if not lip:
        try:
            s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            s.connect((gw or "8.8.8.8", 80))
            lip = s.getsockname()[0]
            s.close()
        except Exception:
            lip = "127.0.0.1"
    return gw, lip


def local_mac(lip):
    if IS_WIN:
        out = run(["ipconfig", "/all"], 10)
        for block in re.split(r"\r?\n(?=\S)", out):
            if re.search(r"\b" + re.escape(lip) + r"\b", block):
                m = re.search(r"Physical Address[ .]*:\s*([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})\b", block) or \
                    re.search(r"([0-9A-Fa-f]{2}(?:-[0-9A-Fa-f]{2}){5})(?!-)", block)
                if m:
                    return norm_mac(m.group(1))
    if IS_MAC:
        for block in re.split(r"\n(?=\S)", run(["ifconfig"], 10)):
            if re.search(r"inet " + re.escape(lip) + r"\b", block):
                m = re.search(r"ether\s+([0-9a-fA-F:]{11,17})", block)
                if m:
                    return norm_mac(m.group(1))
    if not IS_WIN and not IS_MAC:
        name = nd_linux.iface_of(lip)
        if name and norm_mac(nd_linux.mac_of(name)):
            return norm_mac(nd_linux.mac_of(name))
    n = uuid.getnode()
    return norm_mac("%012X" % n)


_SENDARP = None


def win_sendarp(ip):
    global _SENDARP
    try:
        if _SENDARP is None:
            fn = ctypes.windll.iphlpapi.SendARP
            fn.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.POINTER(ctypes.c_ulong)]
            fn.restype = ctypes.c_uint32
            _SENDARP = fn
        dest = struct.unpack("<I", socket.inet_aton(ip))[0]
        buf = ctypes.create_string_buffer(8)
        size = ctypes.c_ulong(6)
        if _SENDARP(dest, 0, buf, ctypes.byref(size)) == 0 and size.value == 6:
            mac = norm_mac(buf.raw[:6])
            return None if is_bad_mac(mac) else mac
    except Exception:
        pass
    return None


def scapy_active_arp(ip, wait=0.6):
    """Linux/Mac equivalent of win_sendarp(): a single ARP request for one IP, used for the 'second chance'
    retry below. Needs scapy_ok() to have already returned True; swallows its own failures (e.g. no
    CAP_NET_RAW) the same way win_sendarp does, so a missing capability just means no retry, not a crash."""
    try:
        from scapy.all import ARP, Ether, srp, conf
        conf.verb = 0
        ans, _ = srp(Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=ip), timeout=wait, retry=0)
        for _, r in ans:
            mac = norm_mac(r.hwsrc)
            if not is_bad_mac(mac):
                return mac
    except Exception:
        pass
    return None


def flush_arp_cache():
    if IS_WIN:
        run(["netsh", "interface", "ip", "delete", "arpcache"], 10)
    elif IS_MAC:
        run(["arp", "-d", "-a"], 10)
    else:
        run(["ip", "neigh", "flush", "all"], 10)


def ping_cmd(ip, wait_ms=1000):
    if IS_WIN:
        return ["ping", "-n", "1", "-w", str(wait_ms), ip]
    if IS_MAC:  # macOS: -W is in milliseconds, -t is the overall timeout in seconds
        return ["ping", "-c", "1", "-W", str(wait_ms), "-t", "2", ip]
    return ["ping", "-c", "1", "-W", str(max(1, wait_ms // 1000)), ip]


def ping(ip, wait_ms=800):
    cmd = ping_cmd(ip, wait_ms)
    m = re.search(r"ttl[=:]\s*(\d+)", run(cmd, 5), re.I)
    return int(m.group(1)) if m else None


def os_arp_table():
    res = {}
    for m in re.finditer(r"(\d+\.\d+\.\d+\.\d+)\)?\s+(?:at\s+)?([0-9a-fA-F]{1,2}(?:[-:][0-9a-fA-F]{1,2}){5})", run(["arp", "-a"], 15)):
        mac = norm_mac(m.group(2))
        if not is_bad_mac(mac):
            res[m.group(1)] = mac
    if not IS_WIN and not IS_MAC:  # `arp` is often not installed on Linux; the kernel table always is
        for ip, mac in nd_linux.arp_table().items():
            if not is_bad_mac(norm_mac(mac)):
                res.setdefault(ip, norm_mac(mac))
    return res


PORTS = {
    21: "FTP", 22: "SSH", 23: "Telnet", 53: "DNS", 80: "Web", 135: "Windows RPC", 139: "NetBIOS",
    443: "Web (https)", 445: "File sharing", 515: "LPD print", 548: "Apple share", 554: "RTSP video",
    631: "IPP print", 1883: "MQTT IoT", 3389: "Remote Desktop", 4370: "Biometric (ZK/eSSL)",
    5000: "Web/NAS", 5900: "VNC", 7547: "TR-069 router", 8000: "Hikvision/Web", 8080: "Web-alt",
    8291: "MikroTik WinBox", 8443: "Web-alt (https)", 8728: "MikroTik API", 9100: "RAW print",
    34567: "XMeye DVR", 37777: "Dahua DVR", 62078: "iPhone/iPad",
}


def tcp_open(ip, port, timeout=0.6):
    try:
        with socket.create_connection((ip, port), timeout=timeout):
            return True
    except Exception:
        return False


def http_info(ip, port):
    try:
        s = socket.create_connection((ip, port), timeout=2)
        if port in (443, 8443):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
            s = ctx.wrap_socket(s)
        s.settimeout(2)
        s.sendall(f"GET / HTTP/1.0\r\nHost: {ip}\r\nUser-Agent: NetworkDoctor\r\n\r\n".encode())
        data = b""
        while len(data) < 20000:
            try:
                c = s.recv(4096)
            except Exception:
                break
            if not c:
                break
            data += c
        s.close()
    except Exception:
        return None
    t = data.decode("latin-1", "replace")
    out = {"port": port}
    for key, rx in (("server", r"^Server:\s*(.+?)\r?$"), ("title", r"<title[^>]*>(.*?)</title>"),
                    ("realm", r'WWW-Authenticate:.*?realm="([^"]*)"')):
        m = re.search(rx, t, re.I | re.M | re.S)
        if m:
            out[key] = re.sub(r"\s+", " ", m.group(1)).strip()[:80]
    out["blob"] = t[:5000].lower()
    return out


def netbios_query(ip, timeout=1.2):
    tid = random.randint(0, 0xFFFF)
    enc = b"".join(bytes([0x41 + (c >> 4), 0x41 + (c & 0x0F)]) for c in b"*" + b"\x00" * 15)
    pkt = struct.pack(">HHHHHH", tid, 0, 1, 0, 0, 0) + b"\x20" + enc + b"\x00" + struct.pack(">HH", 0x21, 1)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(pkt, (ip, 137))
        data, _ = s.recvfrom(4096)
    except Exception:
        return None
    finally:
        s.close()
    try:
        off = 12
        if data[off] & 0xC0 == 0xC0:
            off += 2
        else:
            while data[off] != 0:
                off += data[off] + 1
            off += 1
        off += 10
        n = data[off]
        off += 1
        host = group = None
        for i in range(n):
            e = data[off + i * 18: off + i * 18 + 18]
            if len(e) < 18:
                break
            nm = e[:15].decode("ascii", "replace").strip()
            suf, fl = e[15], struct.unpack(">H", e[16:18])[0]
            if suf == 0 and not fl & 0x8000 and not host:
                host = nm
            if suf == 0 and fl & 0x8000 and not group:
                group = nm
        mo = off + n * 18
        mac = norm_mac(data[mo:mo + 6]) if len(data) >= mo + 6 else ""
        if host:
            return {"name": host, "group": group or "", "mac": "" if is_bad_mac(mac) else mac}
    except Exception:
        pass
    return None


def reverse_dns(ip):
    try:
        n = socket.gethostbyaddr(ip)[0]
        return "" if n == ip else n
    except Exception:
        return ""


def ssdp_discover(lip, wait=4):
    """UPnP discovery: routers, cameras, NVRs, printers, TVs describe themselves."""
    found = {}
    msg = ('M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: "ssdp:discover"\r\n'
           'MX: 2\r\nST: ssdp:all\r\n\r\n').encode()
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
        s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 2)
        try:
            s.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton(lip))
        except Exception:
            pass
        s.bind((lip, 0))
        s.settimeout(0.5)
        for _ in range(2):
            s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + wait
        while time.time() < end:
            try:
                data, addr = s.recvfrom(4096)
            except socket.timeout:
                continue
            except Exception:
                break
            t = data.decode("latin-1", "replace")
            d = found.setdefault(addr[0], {"st": set(), "server": "", "location": ""})
            for k, rx in (("server", r"^SERVER:\s*(.+?)\r?$"), ("location", r"^LOCATION:\s*(.+?)\r?$")):
                m = re.search(rx, t, re.I | re.M)
                if m and not d[k]:
                    d[k] = m.group(1).strip()
            m = re.search(r"^ST:\s*(.+?)\r?$", t, re.I | re.M)
            if m:
                d["st"].add(m.group(1).strip())
        s.close()
    except Exception:
        return found

    def describe(ip):
        d = found[ip]
        if not d["location"]:
            return
        try:
            req = urllib.request.Request(d["location"], headers={"User-Agent": "NetworkDoctor"})
            x = urllib.request.urlopen(req, timeout=3).read(60000).decode("utf-8", "replace")
            for tag in ("friendlyName", "manufacturer", "modelName", "modelDescription", "deviceType"):
                m = re.search(rf"<{tag}>(.*?)</{tag}>", x, re.S)
                if m:
                    d[tag] = html.unescape(m.group(1).strip())[:80]
        except Exception:
            pass

    with ThreadPoolExecutor(16) as ex:
        list(ex.map(describe, list(found)))
    for d in found.values():
        d["st"] = sorted(d["st"])
    return found


def nonunicast_rx():
    """Broadcast + multicast packets received (netstat -e 'Non-unicast'). Fallback only: see bcast_mcast_rx."""
    if not IS_WIN:
        return None
    m = re.search(r"Non-unicast packets\s+(\d+)\s+(\d+)", run(["netstat", "-e"], 10))
    return int(m.group(1)) if m else None


# Broadcast and multicast counted separately. netstat's 'Non-unicast' adds them together, but multicast (CCTV / NVR
# streams, mDNS, SSDP, IPv6, IPTV) is not a loop sign: on offices with cameras it alone passes the storm limit, and
# the "unplug cables to find the loop" advice then never makes the warning go away.
NU_PS = ("$b=0;$m=0;foreach($s in (Get-NetAdapterStatistics -ErrorAction SilentlyContinue)){"
         "$b+=[uint64]$s.ReceivedBroadcastPackets;$m+=[uint64]$s.ReceivedMulticastPackets};\"$b $m\"")


def bcast_mcast_rx():
    """(broadcast, multicast) packets received on all adapters, or None when Windows cannot split them."""
    if not IS_WIN:
        return None
    m = re.search(r"(\d+)\s+(\d+)", run(["powershell", "-NoProfile", "-NonInteractive", "-Command", NU_PS], 20))
    if not m or (m.group(1) == "0" and m.group(2) == "0"):  # some drivers do not fill these counters
        return None
    return int(m.group(1)), int(m.group(2))


def nu_snapshot():
    """('split', broadcast, multicast) or ('sum', broadcast+multicast, None) or None."""
    bm = bcast_mcast_rx()
    if bm:
        return ("split",) + bm
    n = nonunicast_rx()
    return ("sum", n, None) if n is not None else None


def nu_rates(tests, s0, s1, secs):
    """Fills tests['bcast_pps'] (+ 'mcast_pps', or 'bcast_mixed' when only the total was available)."""
    if not s0 or not s1 or s0[0] != s1[0] or s1[1] < s0[1]:
        return
    secs = max(secs, 1)
    tests["bcast_pps"] = round((s1[1] - s0[1]) / secs, 1)
    if s0[0] == "split":
        tests["mcast_pps"] = round(max(0, s1[2] - s0[2]) / secs, 1)
    else:
        tests["bcast_mixed"] = True


class NuCounter:
    """One hidden PowerShell that prints the broadcast / multicast counters every second (for the live monitor,
    where starting PowerShell every 2 s would cost too much CPU)."""

    def __init__(self):
        self.val, self.t, self.p = None, 0.0, None

    def start(self):
        if not IS_WIN:
            return
        try:
            self.p = subprocess.Popen(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "while($true){" + NU_PS + ";[Console]::Out.Flush();Start-Sleep -Seconds 1}"],
                stdout=subprocess.PIPE, stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, text=True,
                creationflags=0x08000000)
        except Exception:
            self.p = None
            return
        threading.Thread(target=self._read, daemon=True, name="nu-counter").start()

    def _read(self):
        try:
            for line in self.p.stdout:
                m = re.match(r"\s*(\d+)\s+(\d+)", line)
                if m and (m.group(1) != "0" or m.group(2) != "0"):
                    self.val, self.t = (int(m.group(1)), int(m.group(2))), time.time()
        except Exception:
            pass

    def read(self):
        return self.val if self.val and time.time() - self.t < 5 else None

    def stop(self):
        try:
            if self.p:
                self.p.kill()
        except Exception:
            pass


def gateway_monitor(gw, count, result):
    """Pings the gateway once a second during the scan: loss / spikes point to loops or bad cabling."""
    if IS_WIN:
        out = run(["ping", "-n", str(count), "-w", "1000", gw], count * 2 + 10)
        m = re.search(r"\((\d+)%", out)
        t = re.search(r"Minimum = (\d+)ms, Maximum = (\d+)ms, Average = (\d+)ms", out)
        result["loss"] = int(m.group(1)) if m else None
        if t:
            result.update(min=int(t.group(1)), max=int(t.group(2)), avg=int(t.group(3)))
    else:
        cmd = ["ping", "-c", str(count), "-i", "1"] + (["-W", "1000"] if IS_MAC else []) + [gw]
        out = run(cmd, count * 2 + 10)
        m = re.search(r"([\d.]+)% packet loss", out)
        t = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)", out)
        result["loss"] = float(m.group(1)) if m else None
        if t:
            result.update(min=float(t.group(1)), avg=float(t.group(2)), max=float(t.group(3)))
    result["count"] = count


def _cksum(b):
    if len(b) % 2:
        b += b"\x00"
    s = sum(struct.unpack("!%dH" % (len(b) // 2), b))
    s = (s >> 16) + (s & 0xFFFF)
    s += s >> 16
    return ~s & 0xFFFF


def icmp_duplicate_test(target, lip, count=20):
    """Raw ICMP (admin): one request should get exactly one reply. Duplicates = loop or IP conflict."""
    s = socket.socket(socket.AF_INET, socket.SOCK_RAW, socket.IPPROTO_ICMP)
    s.bind((lip, 0))
    s.settimeout(0.1)
    ident = random.randint(1, 0xFFFF)
    replies = Counter()
    payload = b"NetworkDoctorDup" * 2
    for seq in range(count):
        hdr = struct.pack("!BBHHH", 8, 0, 0, ident, seq)
        s.sendto(struct.pack("!BBHHH", 8, 0, _cksum(hdr + payload), ident, seq) + payload, (target, 0))
        end = time.time() + (0.3 if seq < count - 1 else 1.5)
        while time.time() < end:
            try:
                data, addr = s.recvfrom(2048)
            except socket.timeout:
                continue
            ihl = (data[0] & 0x0F) * 4
            if len(data) < ihl + 8:
                continue
            t, _, _, i, sq = struct.unpack("!BBHHH", data[ihl:ihl + 8])
            if t == 0 and i == ident:
                replies[sq] += 1
    s.close()
    return {"sent": count, "answered": len(replies), "dups": sum(v - 1 for v in replies.values() if v > 1)}


def dhcp_probe_udp(mac, wait=5):
    """DHCP DISCOVER with this PC's own MAC; lists every server that offers (rogue DHCP check)."""
    xid = random.getrandbits(32)
    pkt = (struct.pack("!BBBBIHHIIII", 1, 1, 6, 0, xid, 0, 0x8000, 0, 0, 0, 0) +
           bytes.fromhex(mac.replace(":", "")) + b"\x00" * 10 + b"\x00" * 192 +
           b"\x63\x82\x53\x63" + b"\x35\x01\x01" + b"\x37\x03\x01\x03\x06" + b"\xff")
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    s.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    s.bind(("", 68))
    s.settimeout(0.5)
    s.sendto(pkt, ("255.255.255.255", 67))
    servers = {}
    end = time.time() + wait
    while time.time() < end:
        try:
            data, addr = s.recvfrom(4096)
        except socket.timeout:
            continue
        if len(data) < 240 or data[0] != 2 or struct.unpack("!I", data[4:8])[0] != xid:
            continue
        opts, i = {}, 240
        while i < len(data) and data[i] != 255:
            if data[i] == 0:
                i += 1
                continue
            code, ln = data[i], data[i + 1]
            opts[code] = data[i + 2:i + 2 + ln]
            i += 2 + ln
        sid = socket.inet_ntoa(opts[54][:4]) if 54 in opts else addr[0]
        servers[sid] = {"offered": socket.inet_ntoa(data[16:20]),
                        "gateway": socket.inet_ntoa(opts[3][:4]) if 3 in opts else "",
                        "lease": struct.unpack("!I", opts[51][:4])[0] if 51 in opts and len(opts[51]) >= 4 else None,
                        "mac": ""}
    s.close()
    return servers


# ---- optional Scapy + Npcap tests -----------------------------------------
_SCAPY = None


def scapy_ok():
    """Imports Scapy once (slow) and remembers the answer."""
    global _SCAPY
    if _SCAPY is None:
        try:
            import scapy.all  # noqa
            _SCAPY = True
        except Exception:
            _SCAPY = False
    return _SCAPY


def _scapy_iface(gw):
    from scapy.all import conf
    try:
        conf.iface = conf.route.route(gw)[0]
    except Exception:
        pass
    return conf.iface


def scapy_arp_all_replies(network, gw, rounds=2):
    from scapy.all import ARP, Ether, srp, conf
    conf.verb = 0
    _scapy_iface(gw)
    rep = defaultdict(set)
    for _ in range(rounds):
        ans, _ = srp(Ether(dst="ff:ff:ff:ff:ff:ff") / ARP(pdst=str(network)), timeout=3, multi=True, retry=0)
        for _, r in ans:
            mac = norm_mac(r.hwsrc)
            if not is_bad_mac(mac):
                rep[r.psrc].add(mac)
    return rep


def scapy_dhcp_probe(gw, wait=6):
    from scapy.all import Ether, IP, UDP, BOOTP, DHCP, srp, get_if_hwaddr, conf
    conf.verb = 0
    conf.checkIPaddr = False
    iface = _scapy_iface(gw)
    mac = get_if_hwaddr(iface)
    xid = random.getrandbits(32)
    pkt = (Ether(dst="ff:ff:ff:ff:ff:ff", src=mac) / IP(src="0.0.0.0", dst="255.255.255.255") /
           UDP(sport=68, dport=67) /
           BOOTP(chaddr=bytes.fromhex(mac.replace(":", "")) + b"\x00" * 10, xid=xid, flags=0x8000) /
           DHCP(options=[("message-type", "discover"), "end"]))
    ans, _ = srp(pkt, timeout=wait, multi=True)
    out = {}
    for _, r in ans:
        if r.haslayer(BOOTP) and r[BOOTP].xid == xid:
            sid, rt, lease = r[IP].src, "", None
            for o in r[DHCP].options:
                if isinstance(o, tuple) and o[0] == "lease_time":
                    lease = o[1]
                if isinstance(o, tuple) and o[0] == "server_id":
                    sid = o[1]
                if isinstance(o, tuple) and o[0] == "router":
                    rt = o[1]
            out[sid] = {"mac": norm_mac(r[Ether].src), "offered": r[BOOTP].yiaddr, "gateway": rt, "lease": lease}
    return out


def scapy_loop_echo(gw, listen=4):
    from scapy.all import Ether, Raw, sendp, AsyncSniffer, get_if_hwaddr, conf
    conf.verb = 0
    iface = _scapy_iface(gw)
    token = ("NDLOOP%08x" % random.getrandbits(32)).encode()
    sn = AsyncSniffer(iface=iface, filter="ether proto 0x88b5", store=True)
    sn.start()
    time.sleep(0.5)
    sendp(Ether(dst="ff:ff:ff:ff:ff:ff", src=get_if_hwaddr(iface), type=0x88B5) / Raw(load=token * 4),
          iface=iface, count=3, inter=0.2)
    time.sleep(listen)
    pkts = sn.stop() or []
    return {"sent": 3, "seen": sum(1 for p in pkts if token in bytes(p))}


# ==========================================================================
# vendor database
# ==========================================================================
_ONLINE = {"t": 0.0, "ok": False}


def online(timeout=1.2, connect=None, probes=(("1.1.1.1", 53), ("8.8.8.8", 53), ("github.com", 443))):
    """Fast check for real internet (cached ~20s). Lets offline background tasks skip long download attempts
    instead of waiting 30-80s to time out. `connect` is injectable for tests."""
    now = time.time()
    if now - _ONLINE["t"] < 20:
        return _ONLINE["ok"]

    def _c(host, port):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.settimeout(timeout)
        try:
            return s.connect_ex((host, port)) == 0
        finally:
            s.close()
    connect = connect or _c
    ok = False
    for host, port in probes:
        try:
            if connect(host, port):
                ok = True
                break
        except Exception:  # noqa: BLE001
            pass
    _ONLINE.update(t=now, ok=ok)
    return ok


def load_oui(log=lambda m: None):
    if os.path.exists(OUI_PATH):
        try:
            with open(OUI_PATH, encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            pass
    db = {}
    if not online():          # offline first run: don't wait 80s on two downloads that can't succeed
        return db
    for url, kind in (("https://standards-oui.ieee.org/oui/oui.csv", "csv"),
                      ("https://www.wireshark.org/download/automated/data/manuf", "manuf")):
        try:
            log("Downloading MAC vendor list (first run only)...")
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 NetworkDoctor"})
            data = urllib.request.urlopen(req, timeout=40).read().decode("utf-8", "replace")
            if kind == "csv":
                for row in csv.reader(data.splitlines()):
                    if len(row) >= 3 and re.fullmatch(r"[0-9A-Fa-f]{6}", row[1]):
                        db[row[1].upper()] = row[2].strip()
            else:
                for line in data.splitlines():
                    p = line.split("\t")
                    if len(p) >= 2 and re.fullmatch(r"[0-9A-Fa-f:]{8}", p[0]):
                        db[p[0].replace(":", "").upper()] = (p[2] if len(p) > 2 else p[1]).strip()
            if len(db) > 1000:
                os.makedirs(DATA_DIR, exist_ok=True)
                with open(OUI_PATH, "w", encoding="utf-8") as f:
                    json.dump(db, f)
                return db
        except Exception:
            continue
    return db


def vendor_of(mac, oui):
    if not mac:
        return ""
    if is_random_mac(mac):
        return "Private / randomized MAC"
    return oui.get(mac.replace(":", "")[:6], "")


# ==========================================================================
# categories
# ==========================================================================
CAT_ROUTER = "Router / Gateway"
CAT_NET = "Network equipment (router / switch / AP)"
CAT_PC = "Computers / laptops"
CAT_CAM = "CCTV cameras / DVR / NVR"
CAT_PRN = "Printers / scanners"
CAT_BIO = "Biometric / attendance"
CAT_PHONE = "Phones / tablets"
CAT_IOT = "Smart TV / IoT"
CAT_UNK = "Unknown devices"
CAT_OFF = "Not online now (seen before)"
CAT_ORDER = [CAT_ROUTER, CAT_NET, CAT_PC, CAT_CAM, CAT_PRN, CAT_BIO, CAT_PHONE, CAT_IOT, CAT_UNK, CAT_OFF]


# The groups the user wants to SEE devices bucketed into - cameras and recorders (DVR/NVR) as two separate
# groups, network gear in its own group, etc. (Rakesh, 2 Dec: DVR/NVR all together, cameras all together).
# display_group() is the one function every list, menu and export uses so the grouping is identical
# everywhere. It is a view over the stored category; it does not change how a device is stored or fixed.
GROUP_ROUTER = "Router / Gateway"
GROUP_NET = "Switches & access points"
GROUP_NVR = "DVR / NVR recorders"
GROUP_CAM = "CCTV cameras"
GROUP_PC = "Computers / laptops"
GROUP_PRN = "Printers / scanners"
GROUP_BIO = "Biometric / attendance"
GROUP_PHONE = "Phones / tablets"
GROUP_IOT = "Smart TV / IoT"
GROUP_UNK = "Unknown devices"
GROUP_ORDER = [GROUP_ROUTER, GROUP_NET, GROUP_NVR, GROUP_CAM, GROUP_PC, GROUP_PRN,
               GROUP_BIO, GROUP_PHONE, GROUP_IOT, GROUP_UNK]


def display_group(d):
    """The one grouping every device list uses. Splits the CCTV family into recorders vs cameras, and renames
    the router/switch family so a plain switch is not labelled 'router'. Returns one of GROUP_ORDER."""
    cat = d.get("category", "")
    if cat == CAT_ROUTER:
        return GROUP_ROUTER
    if cat == CAT_NET:
        return GROUP_NET
    if cat == CAT_CAM:
        return GROUP_NVR if cctv_role(d) == "nvr" else GROUP_CAM
    return {CAT_PC: GROUP_PC, CAT_PRN: GROUP_PRN, CAT_BIO: GROUP_BIO,
            CAT_PHONE: GROUP_PHONE, CAT_IOT: GROUP_IOT}.get(cat, GROUP_UNK)


def short_category(cat):
    """Short label for a category string ('CCTV cameras / DVR / NVR' -> 'CCTV cameras') - the same shortening
    the device counts elsewhere use, so a count change (e.g. in a new/missing-device summary) names cameras
    plainly instead of their full category description."""
    return (cat or "").split(" (")[0].split(" /")[0]


def category_counts(devices):
    """{short category: count}, most common first. CCTV is split into cameras vs 'DVR / NVR' exactly like the
    top summary bar, so the Home card and the top bar never disagree (Rakesh, 24 Nov: camera count differed)."""
    from collections import Counter
    c = Counter()
    for d in devices:
        c[display_group(d)] += 1               # the same grouping every list uses (cameras vs DVR/NVR split)
    # keep GROUP_ORDER where counts tie, else most common first
    return dict(sorted(c.items(), key=lambda x: (-x[1], GROUP_ORDER.index(x[0]) if x[0] in GROUP_ORDER else 99)))


def breakdown_text(devices):
    """'6 CCTV cameras, 2 Phones' from a list of devices - used to break a bare "8 new devices" style count
    down by category, so "yesterday 32 cameras, today 40" is explained instead of left for someone to notice
    and then hunt through the device list for."""
    return ", ".join(f"{n} {k.split(' /')[0]}" for k, n in category_counts(devices).items() if k)

V_CAM = ["hikvision", "dahua", "uniview", "aditya infotech", "cp plus", "xiongmai", "tvt digital", "axis communications",
         "hanwha", "vivotek", "tiandy", "ezviz", "imou", "prama", "milesight", "godrej security"]
V_PRN = ["canon", "epson", "brother", "kyocera", "ricoh", "xerox", "konica", "lexmark", "toshiba tec", "zebra",
         "tvs electronics", "pantum", "sharp corp"]
V_BIO = ["zkteco", "essl", "suprema", "anviz", "realtime biometrics", "matrix comsec"]
V_NET = ["mikrotik", "routerboard", "tp-link", "tenda", "d-link", "netgear", "ubiquiti", "cisco", "ruckus", "aruba",
         "juniper", "h3c", "ruijie", "cambium", "mercusys", "digisol", "netis", "totolink", "fortinet", "sophos",
         "sonicwall", "zyxel", "linksys", "edimax", "syrotech", "jio", "airtel"]
V_PC = ["dell", "lenovo", "liteon", "lite-on", "intel corp", "realtek", "asustek", "giga-byte", "gigabyte",
        "micro-star", "lcfc", "azurewave", "hon hai", "foxconn", "quanta", "wistron", "compal", "pegatron",
        "hewlett packard", "hp inc", "acer", "chicony", "universal global scien", "microsoft", "rivet networks"]
V_PHONE = ["apple", "samsung", "xiaomi", "oppo", "vivo mobile", "oneplus", "realme", "motorola", "huawei device",
           "honor device", "google", "nokia", "transsion", "infinix", "tecno"]
V_IOT = ["espressif", "tuya", "shelly", "itead", "broadlink", "amazon technologies", "sonos", "roku", "lg electronics",
         "tcl", "hisense", "skyworth"]


def _has(t, words):
    t = (t or "").lower()
    return any(w in t for w in words)


PHONE_NAMES = (r"(android|iphone|ipad|galaxy|redmi|oppo|vivo|realme|oneplus|poco|pixel|moto[ -g]|motorola|nokia|"
               r"infinix|tecno|itel|iqoo|nord|xiaomi|samsung|\bsm-[a-z]\d|huawei|honor|narzo|lava|nothing-phone|"
               r"\bmi-|\bmi \d|apple-watch|watch|"
               # Phone-model number prefixes (Rakesh, 25 Dec 13:49: V2059 was a Vivo phone shown in
               # the CCTV camera list because its MAC is randomized and the fresh name 'V2059' did
               # not match any of the keywords above - 'vivo' doesn't appear in the model code).
               # Vivo: V2xxx-V2xxx (V2050=Y21, V2059=Y53s, V2203=X80, ...). Oppo: CPHxxxx.
               # OnePlus: BExxxx. Realme: RMXxxxx. Samsung: SM-xxxx (already above).
               r"\bv2\d{3}\b|\bv3\d{3}\b|\bcph\d{4}\b|\bbe\d{4}\b|\brmx\d{4}\b|\bv1\d{3}\b)")


# device kinds whose locally-administered MAC is FIXED (not privacy-random) - so a camera/recorder/printer/switch
# is safe to reserve even when its MAC has the locally-administered bit set
FIXED_MAC_CATS = (CAT_CAM, CAT_NET, CAT_ROUTER, CAT_PRN, CAT_BIO)

# Device categories that matter if they drop off: cameras/NVR, router, network gear, printers, biometric, servers.
# A phone or random IoT going offline is normal and never listed here (Rakesh, 12 Dec: show important disconnects).
IMPORTANT_CATS = (CAT_CAM, CAT_NET, CAT_ROUTER, CAT_PRN, CAT_BIO)


def disconnected_important(devices):
    """Important devices that are currently OFFLINE but were seen before, so the user can spot and reconnect
    something that matters (a camera, the router, a switch, a printer, a biometric) instead of it quietly staying
    down (Rakesh, 12 Dec). A phone / random-MAC device is never included - those go offline all the time. Returns
    [{name, ip, mac, kind, last_seen}], most-recently-seen first. Pure/read-only; never raises."""
    out = []
    for d in devices or []:
        try:
            if d.get("online"):
                continue
            mac = d.get("mac") or ""
            # the category remembered from when it was last online (prev_cat), falling back to its current label.
            # A CAT_OFF device keeps its real kind in prev_cat / in a "was: <kind>" note, so read that too (Rakesh,
            # 12 Dec: camerae1a1 showed "OFFLINE 2+ days; was: CCTV cameras / DVR / NVR" but wasn't in the list).
            cat = str(d.get("prev_cat") or d.get("category") or "")
            note_blob = " ".join(str(n) for n in (d.get("notes") or [])) + " " + str(d.get("status") or "")
            was_important = any(c in cat for c in IMPORTANT_CATS) or any(c in note_blob for c in IMPORTANT_CATS)
            if not was_important:
                continue
            # Key off the REMEMBERED category, not the MAC: real cameras/NVRs here often use randomized MACs
            # (shown as "Private / randomized MAC - safe to reserve"), so excluding random MACs wrongly hid them.
            # Only skip a random-MAC device that was a PHONE (those go offline all the time and aren't infrastructure).
            if is_random_mac(mac) and (CAT_PHONE in cat or CAT_PHONE in note_blob) and not any(c in cat for c in IMPORTANT_CATS):
                continue
            kind = cat
            if not any(c in kind for c in IMPORTANT_CATS):     # pull the real kind out of the "was: <kind>" note
                for c in IMPORTANT_CATS:
                    if c in note_blob:
                        kind = c
                        break
            out.append({"name": d.get("name") or d.get("ip") or mac, "ip": d.get("ip") or "",
                        "mac": mac, "kind": kind, "last_seen": d.get("last_seen") or d.get("status") or ""})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda r: r.get("last_seen") or "", reverse=True)
    return out


def recently_appeared_important(devices):
    """Important devices (camera/NVR/router/switch/printer/biometric) that are ONLINE now and are NEW this week
    (first seen recently - carries a 'recent' mark), so when the count goes up the user can see WHICH camera is new
    instead of counting manually (Rakesh, 12 Dec: "43 cameras again, where is the new one"). Returns
    [{name, ip, mac, kind, since}], newest first. Pure/read-only; never raises."""
    out = []
    for d in devices or []:
        try:
            if not d.get("online"):
                continue
            recent = str(d.get("recent") or "")
            if not recent:                       # only devices flagged new this week
                continue
            cat = str(d.get("category") or d.get("prev_cat") or "")
            if not any(c in cat for c in IMPORTANT_CATS):
                continue
            out.append({"name": d.get("name") or d.get("ip") or (d.get("mac") or ""), "ip": d.get("ip") or "",
                        "mac": d.get("mac") or "", "kind": cat, "since": recent})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda r: r.get("since") or "", reverse=True)
    return out


def resolve_ips(ips, router_arp, ping):
    """A device can show two IPs after a DHCP change: the live one AND an old one the router still holds in its
    ARP / lease table. Returns (live_ips_set, stale_ips_sorted_list). A stale IP is one ONLY the router knows
    (in router_arp) that did not answer this PC's scan (not in ping) - but only when the device still has at least
    one live IP left; a fully-asleep device (every IP router-only) keeps all its IPs so it never disappears."""
    ips = set(ips)
    stale = {ip for ip in ips if ip in router_arp and ip not in ping}
    live = ips - stale
    if live and stale:
        return live, sorted(stale, key=ip_key)
    return ips, []


def problem_key(title):
    """A stable id for a problem, independent of the count in it, so 'marked as known' sticks across scans:
    '4 device(s) ... no IP ...' and '6 device(s) ... no IP ...' map to the same key."""
    import re
    s = (title or "").lower()
    s = re.sub(r"\(\s*\d+\s*\)", "", s)      # drop a trailing "(4)"
    s = re.sub(r"\b\d+\b", "", s)            # drop any standalone numbers
    s = re.sub(r"[^a-z]+", " ", s).strip()   # keep letters/words only
    return s


def free_ips(net, used, gw=""):
    """Every host address in the subnet that NO known device is using - so you can pick a safe IP for a device you
    set by hand. used: all IPs any device currently has (online or seen before); gw is always excluded."""
    import ipaddress
    try:
        nw = ipaddress.ip_network(net, strict=False)
    except ValueError:
        return []
    taken = set(used or ())
    if gw:
        taken.add(gw)
    return [str(h) for h in nw.hosts() if str(h) not in taken]


def collapse_ranges(ips):
    """Fold a long list of IPs into compact ranges for display: ['..2','..3','..5'] -> ['..2 - ..3', '..5']."""
    import ipaddress
    nums = sorted({int(ipaddress.IPv4Address(i)) for i in ips})
    if not nums:
        return []
    out, start, prev = [], nums[0], nums[0]
    for n in nums[1:]:
        if n == prev + 1:
            prev = n
            continue
        out.append((start, prev))
        start = prev = n
    out.append((start, prev))
    res = []
    for a, b in out:
        sa, sb = str(ipaddress.IPv4Address(a)), str(ipaddress.IPv4Address(b))
        res.append(sa if a == b else f"{sa} - {sb}")
    return res


def categorize(d, gw):
    p = set(d["ports"])
    v = (d["vendor"] or "").lower()
    name = (d["name"] or "").lower()
    up = d.get("upnp") or {}
    uptxt = " ".join([up.get("deviceType", ""), up.get("manufacturer", ""), up.get("modelName", ""),
                      up.get("modelDescription", ""), up.get("friendlyName", ""), up.get("server", ""),
                      " ".join(up.get("st", []))]).lower()
    web = " ".join([d["http"].get("title", ""), d["http"].get("server", ""), d["http"].get("realm", ""),
                    d["http"].get("blob", "")[:3000]]).lower()
    nb = bool(d["names"].get("netbios") or d["names"].get("smb"))
    if d["ip"] == gw:
        return CAT_ROUTER, "default gateway of this network"
    if d.get("self"):
        return CAT_PC, "this computer (running the scan)"

    # ---- CROSS-CHECK LAYER (Rakesh, 17 Dec: "cross check every detail - mac brand, type etc - so this won't
    # repeat"). Before the per-port rules below, settle the cases where a device's network-card MAKER is a strong,
    # single-purpose brand that should outrank ONE stray conflicting port. A maker only makes one kind of thing:
    # a phone-brand MAC is a phone, a camera-brand MAC is a camera, etc. The ONLY things allowed to overrule a
    # brand are hard, type-specific signals the brand's own devices can't fake:
    #   * a real router API port (MikroTik Winbox/API 8291/8728) or a UPnP router type -> genuine network gear;
    #   * a type's OWN protocol port (a camera's 34567/37777, a printer's 9100/515/631, biometric 4370) -> that type.
    # This means a lone management/web port (7547 TR-069, 80/443, 8080) can never flip a known phone/camera/printer
    # into the wrong box again. Weak/ambiguous vendors (Intel, Realtek - used in many device kinds) are left to the
    # detailed rules below, which weigh ports + name + TTL together.
    _router_hard = bool(p & {8291, 8728}) or "internetgatewaydevice" in uptxt or "wandevice" in uptxt
    if not _router_hard:
        # phone brand -> phone, unless a camera/printer/biometric OWN-port says otherwise (a phone never opens those)
        if (_has(v, V_PHONE) or re.search(PHONE_NAMES, name)) and not (p & {34567, 37777, 9100, 515, 631, 4370}):
            if 62078 in p:
                return CAT_PHONE, "Apple device port"
            extra = "; a management/web port is open but the maker is a phone brand" if (p & {7547, 80, 443, 8080}) else ""
            return CAT_PHONE, "phone brand (" + (d["vendor"] or "known phone maker") + ")" + extra
        # camera brand -> camera, unless strong Windows file-sharing says it's really a PC with camera software
        if _has(v, V_CAM) and not (p & {135, 139, 445, 3389} or d["names"].get("netbios") or d["names"].get("smb")):
            return CAT_CAM, "camera brand (" + (d["vendor"] or "known camera maker") + ")"
        # printer brand -> printer, unless Windows file-sharing (printer MACs don't run SMB/RDP)
        if _has(v, V_PRN) and not (p & {445, 3389}):
            return CAT_PRN, "printer brand (" + (d["vendor"] or "known printer maker") + ")"
        # biometric brand -> biometric
        if _has(v, V_BIO):
            return CAT_BIO, "biometric brand (" + (d["vendor"] or "known biometric maker") + ")"

    cam_ports = p & {554, 37777, 34567}
    # A real PC is never a camera. A Windows box that happens to answer on 554 (media/streaming software, or a
    # leftover service) was being mis-filed as a camera just because RTSP was open. So FIRST settle strong
    # Windows evidence: SMB/RPC/RDP file-sharing ports, OR a NetBIOS/SMB computer name, OR a desktop-style name.
    # These signals a camera/NVR does NOT produce (cameras don't run SMB file sharing or answer with a Windows
    # computer name). If present, it's a PC regardless of 554 - unless the device is clearly a camera by brand,
    # a camera-only port (34567/37777), or a camera web page/UPnP (those outrank a stray SMB guess).
    win_strong = bool(p & {135, 139, 445, 3389}) or nb
    cam_strong = bool(p & {37777, 34567}) or _has(v, V_CAM) \
        or _has(uptxt, ["camera", "nvr", "dvr", "hikvision", "dahua"]) \
        or re.search(r"\b(dvr|nvr|ipc|ip ?camera|netsurveillance)\b", web) \
        or _has(web, ["hikvision", "dahua", "doc/page/login"])
    if win_strong and not cam_strong:
        why = []
        if p & {135, 139, 445, 3389}:
            why.append("Windows services (" + ", ".join(PORTS[x] for x in sorted(p & {135, 139, 445, 3389})) + ")")
        if nb:
            why.append("answers with a Windows computer name")
        if cam_ports:
            why.append("(port 554 is open but this is a Windows PC, not a camera)")
        return CAT_PC, "; ".join(why) or "computer-style name"
    if cam_ports or cam_strong or re.search(r"\b(dvr|nvr|cctv|cam)\b", name):
        why = []
        if cam_ports:
            why.append("video ports " + ", ".join(map(str, sorted(cam_ports))))
        if _has(v, V_CAM):
            why.append("camera brand")
        if up.get("modelName") and _has(uptxt, ["camera", "nvr", "dvr"]):
            why.append("UPnP: " + up.get("modelName"))
        return CAT_CAM, "; ".join(why) or "camera web page / name"
    if p & {9100, 515, 631} or _has(uptxt, ["printer"]) or (_has(v, V_PRN) and not p & {445, 3389}) \
            or re.match(r"^(npi|brw|epson|hp[0-9a-f]{6})", name):
        return CAT_PRN, "printing ports" if p & {9100, 515, 631} else "printer brand / UPnP / name"
    if 4370 in p or _has(v, V_BIO):
        return CAT_BIO, "attendance port 4370" if 4370 in p else "biometric brand"
    if p & {135, 139, 445, 3389} or nb or re.match(r"^(desktop|laptop|pc|win)-", name):
        why = []
        if p & {135, 139, 445, 3389}:
            why.append("Windows services (" + ", ".join(PORTS[x] for x in sorted(p & {135, 139, 445, 3389})) + ")")
        if nb:
            why.append("answers with computer name")
        return CAT_PC, "; ".join(why) or "computer-style name"
    if "internetgatewaydevice" in uptxt or "wandevice" in uptxt:
        return CAT_NET, "UPnP router (" + (up.get("modelName") or up.get("manufacturer") or "gateway") + ")"
    # A PHONE whose network-card maker is a phone brand (Google/Apple/Samsung/Xiaomi...) is a phone even if a
    # management-ish port looks open. Rakesh, 17 Dec: his Pixel (Google MAC E8:D5:2B) was filed as "Network
    # equipment - router management port" only because TR-069 (7547) appeared open. TR-069 by itself is NOT proof of
    # a router - a phone can briefly answer on it, and a VPN/tether/management profile can too. So a phone-brand MAC
    # (or a phone-style host name) outranks the TR-069/management-port guess. It does NOT outrank a real router's
    # own API ports (MikroTik 8291/8728) or a UPnP router type, which a phone never exposes - those were already
    # settled just above, or are kept below. Apple's 62078 still names an Apple device.
    phone_vendor = _has(v, V_PHONE) or bool(re.search(PHONE_NAMES, name))
    router_api = bool(p & {8291, 8728})           # MikroTik Winbox / API - real networking gear, never a phone
    if phone_vendor and not router_api:
        if 62078 in p:
            return CAT_PHONE, "Apple device port"
        return CAT_PHONE, ("phone brand (" + (d["vendor"] or "known phone maker") + ")"
                           + ("; a management port is open but the maker is a phone brand" if 7547 in p else ""))
    if p & {8291, 8728, 7547} or (_has(v, V_NET) and not d["random"]):
        return CAT_NET, "router management port" if p & {8291, 8728, 7547} else "network-equipment brand"
    if 62078 in p or _has(v, V_PHONE) or re.search(PHONE_NAMES, name):
        return CAT_PHONE, "Apple device port" if 62078 in p else "phone brand / name"
    if 1883 in p or _has(v, V_IOT) or _has(uptxt, ["mediarenderer", "tv", "dial"]):
        return CAT_IOT, "smart TV / IoT (" + (up.get("modelName") or up.get("manufacturer") or d["vendor"] or "UPnP") + ")"
    if _has(v, V_PC):
        return CAT_PC, "PC network-card brand"
    if d["random"] and not (p - {5353, 5355, 1900, 62078, 49152, 49153}):
        # a randomized MAC with no server-style ports (only phone-typical mDNS/UPnP/Bonjour chatter) is a phone -
        # Android/iOS rotate their MAC and rarely expose real services. This catches phones that briefly open a
        # discovery port and used to fall through to Unknown (Rakesh, 27 Nov: mobiles not categorized).
        return CAT_PHONE, "randomized MAC, only phone-style chatter (typical Android / iPhone)"
    ttl = d.get("ttl")
    if ttl and ttl > 128:
        return CAT_NET, f"TTL {ttl} (typical of network equipment)"
    if ttl and 64 < ttl <= 128:
        return CAT_PC, f"TTL {ttl} (typical of Windows)"
    # last clues, weaker than the ones above - the reason says "likely" so a wrong guess is easy to spot and
    # correct (right-click > Set label / category), instead of the device sitting under "Unknown"
    if p & {22, 23, 161}:
        return CAT_NET, "likely managed equipment (answers on " + ", ".join(
            PORTS.get(x, str(x)) for x in sorted(p & {22, 23, 161})) + ")"
    if p & {80, 443, 8080, 8443}:
        return CAT_IOT, "likely an appliance with its own web page (open it to see what it is)"
    if ttl and not p:
        return CAT_PHONE, f"likely a phone / tablet (TTL {ttl}, no services open - answers like Android / iOS)"
    return CAT_UNK, "no clues - right-click > Set label to name it"


# ==========================================================================
# device memory (own database, no router needed)
# ==========================================================================
def _read_db_file(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else None
    except Exception:
        return None


def load_db():
    # Recover from the .bak backup before falling back to an empty DB - an empty DB would silently drop every
    # saved label/tag and all device history (the same "state wiped itself" class fixed for settings.json).
    db = _read_db_file(DB_PATH)
    if db is None:
        db = _read_db_file(DB_PATH + ".bak") or {}
    db.setdefault("labels", {})
    db.setdefault("devices", {})
    db.setdefault("ip_owner", {})
    db.setdefault("scans", 0)
    # Fresh install / wiped DB: bring the tags back from the shared mirror so cameras/NVR/DVR keep their names
    # without re-tagging (Rakesh, 17 Dec). Only fills what's missing locally.
    if not (db.get("tags") or db.get("labels")) or not any(
            isinstance(d, dict) and (d.get("tag") or d.get("name")) for d in db.get("devices", {}).values()):
        db = _restore_tags_from_mirror(db)
    return db


DB_LOCK = threading.RLock()

# Where to ALSO keep a copy of the device tags/labels so they survive a reinstall or a PC wipe (Rakesh, 17 Dec:
# re-tagging every camera/NVR/DVR after a clean install is painful). The app sets this to the shared report folder
# (\\RAKESH-IT\LeakLog). On a fresh install with an empty local DB, load_db() restores tags from here automatically.
TAG_MIRROR_DIR = ""


def set_tag_mirror_dir(path):
    """Point the tag mirror at the shared folder so tags persist across reinstalls (called by the app at startup)."""
    global TAG_MIRROR_DIR
    TAG_MIRROR_DIR = path or ""


def _tag_mirror_path():
    return os.path.join(TAG_MIRROR_DIR, "device-tags.json") if TAG_MIRROR_DIR else ""


# What a user actually types on a device and must never have to type twice. Kept here (not imported from
# nd_tools) so nd_core has no dependency on it.
MIRRORED_TAG_FIELDS = ("name", "dept", "location", "kind", "owner", "notes", "parent", "router_port",
                       "switch_port", "serial", "purchase_date", "warranty_until", "watch", "priority",
                       "machine_id", "tag", "user")


def _write_tag_mirror(db):
    """Save ONLY the durable identity of each device - everything the user typed about it - to the shared folder,
    so a fresh install can bring them back. Never raises; a missing/offline share just skips the mirror.

    Rakesh, 19 Dec ("get all cameras and PC tagged names again"): this used to read db["devices"], which holds
    the SCAN's per-MAC history - the user's tags live in db["tags"] (nd_tools.set_tag writes there). So the
    mirror saved almost nothing and a reinstall still lost every name, department and type. It now mirrors the
    real tag store, and still carries the old devices-shaped entries for anything written by an older build."""
    p = _tag_mirror_path()
    if not p:
        return
    try:
        tags = {}
        for mac, t in (db.get("devices", {}) or {}).items():      # older builds wrote here
            if isinstance(t, dict):
                kept = {k: t[k] for k in MIRRORED_TAG_FIELDS if t.get(k)}
                if kept:
                    tags[mac] = kept
        for mac, t in (db.get("tags", {}) or {}).items():         # the real tag store wins
            if isinstance(t, dict):
                kept = {k: t[k] for k in MIRRORED_TAG_FIELDS if t.get(k)}
                if kept:
                    tags.setdefault(mac, {}).update(kept)
        slim = {"labels": db.get("labels", {}), "tags": tags}
        os.makedirs(TAG_MIRROR_DIR, exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(slim, f, indent=1)
        os.replace(tmp, p)
    except Exception:  # noqa: BLE001 - the share may be offline; tags still save locally
        pass


def merge_tags(db, slim, overwrite=False):
    """Fold a saved {labels, tags} set (the shared mirror, or one read out of a backup) back into the db. Tags
    land in db["tags"], which is what the device list actually reads, and in db["labels"], which is what names a
    device during a scan. Gap-filling by default: a tag already set locally wins. Returns the db."""
    for mac, name in (slim.get("labels", {}) or {}).items():
        if not name:
            continue
        if overwrite or not db.setdefault("labels", {}).get(mac):
            db.setdefault("labels", {})[mac] = name
    tags = db.setdefault("tags", {})
    for mac, t in (slim.get("tags", {}) or {}).items():
        if not isinstance(t, dict):
            continue
        cur = tags.setdefault(mac, {})
        for key, val in t.items():
            if val and (overwrite or not cur.get(key)):
                cur[key] = val
        if cur.get("name") and (overwrite or not db.setdefault("labels", {}).get(mac)):
            db.setdefault("labels", {})[mac] = cur["name"]
    return db


def _restore_tags_from_mirror(db):
    """On a fresh/empty local DB, fold the shared tag mirror back in so cameras/NVR/DVR keep their names after a
    reinstall without any re-tagging. Only fills gaps - a tag already set locally always wins."""
    p = _tag_mirror_path()
    if not p or not os.path.exists(p):
        return db
    try:
        with open(p, encoding="utf-8") as f:
            slim = json.load(f)
        db.update(merge_tags(db, slim))
    except Exception:  # noqa: BLE001
        pass
    return db


def save_db(db):
    try:
        with DB_LOCK:
            text = json.dumps(db, indent=1)
        os.makedirs(DATA_DIR, exist_ok=True)
        tmp = DB_PATH + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        if os.path.exists(DB_PATH):
            try:
                os.replace(DB_PATH, DB_PATH + ".bak")  # keep the last good copy for load_db() recovery
            except Exception:
                pass
        os.replace(tmp, DB_PATH)
        _write_tag_mirror(db)      # keep the shared copy of tags current, so a reinstall never loses them
    except Exception:
        pass


# ==========================================================================
# scan engine
# ==========================================================================
class Stopped(Exception):
    pass


def parse_nets(text):
    """'192.168.0.0/24, 192.168.1.0/24' -> [IPv4Network, ...]. Raises ValueError. Up to 4096 addresses in all."""
    nets = []
    for part in re.split(r"[,;\s]+", str(text or "").strip()):
        if part:
            n = ipaddress.ip_network(part, strict=False)
            if n.version != 4:
                raise ValueError("only IPv4 networks")
            if n not in nets:
                nets.append(n)
    if not nets:
        raise ValueError("no network")
    if sum(n.num_addresses for n in nets) > 4096:
        raise ValueError("too many addresses (at most 4096 in all, for example four /24 networks)")
    return nets


def in_net(ip, net):
    try:
        return ipaddress.IPv4Address(ip) in net
    except Exception:
        return False


def is_private_ip(ip):
    try:
        return ipaddress.IPv4Address(ip).is_private
    except Exception:
        return False


ARP_OID = "1.3.6.1.2.1.4.22.1.2"  # ipNetToMediaPhysAddress: index ifIndex.a.b.c.d -> MAC


def router_arp_table(gw, community=None, timeout=1.2, port=161):
    """{ip: mac} from the router's ARP table over SNMP, and the community that worked; ({}, '') if not allowed."""
    import nd_snmp
    for comm in [c for c in (community, "netdoctor", "public") if c]:
        try:
            rows = nd_snmp.Snmp(gw, comm, "2c", port=port, timeout=timeout, retries=0).table(ARP_OID)
        except Exception:
            continue
        out = {}
        for idx, v in rows.items():
            parts = idx.split(".")
            if len(parts) >= 5:
                ip = ".".join(parts[-4:])
                mac = norm_mac(nd_snmp.mac_of(v))
                if mac and not is_bad_mac(mac):
                    out[ip] = mac
        if out:
            return out, comm
    return {}, ""


# Common default subnets cameras/NVRs ship on - ARP-swept on a direct link (offline mode) so an off-subnet
# camera on one switch is found by MAC whatever IP it kept.
L2_SUBNETS = ("192.168.0.0/24", "192.168.1.0/24", "192.168.2.0/24", "192.168.8.0/24",
              "10.0.0.0/24", "172.16.0.0/24")


def scan(subnet, opts, progress, stop):
    """Returns raw results. progress(pct, text). stop = threading.Event."""
    def chk():
        if stop.is_set():
            raise Stopped()

    gw, lip = detect_network()
    nets = parse_nets(subnet)
    net = next((n for n in nets if in_net(lip, n)), nets[0])  # this PC's own network (ARP works only there)
    local = in_net(lip, net)
    local_nets = [net] if local else []
    auto = {"added": [], "skipped": []}
    got = None  # the router's tables, read once (also used further down)
    if opts.get("auto_ranges", True):
        # Devices on another IP series (a camera still on 192.168.1.x, a VLAN) are invisible to a sweep of only this PC's
        # own range: add this PC's other adapters and every range the router knows about.
        progress(1, "Looking for other IP ranges (this PC's adapters, the router's tables)...")
        fetch = opts.get("router_fetch")
        if fetch and gw:
            try:
                got = fetch() or {}
            except Exception as e:
                got = {"error": str(e)}
        mine = NR.local_networks(run, IS_WIN, IS_MAC)
        seen = list((got or {}).get("arp") or {})
        seen += [x.get("ip", "") for x in ((got or {}).get("leases") or {}).values()]
        seen += list(NR.neighbor_ips((got or {}).get("neighbors")))
        cands = [(n, "another network adapter of this PC") for n in mine]
        cands += NR.router_candidates((got or {}).get("addresses"), (got or {}).get("dhcp_networks"))
        auto = NR.plan_extra_nets(nets, cands, seen)
        for n, _ in auto["added"]:
            nets.append(n)
            if any(n.subnet_of(m) for m in mine):
                local_nets.append(n)  # attached to this PC: ARP works there too
    hosts = sorted({str(h) for n in nets for h in n.hosts()}, key=ip_key)
    admin = is_admin()

    def is_local(ip):
        return any(in_net(ip, n) for n in local_nets)
    raw = {"meta": {"started": now_s(), "gateway": gw, "local_ip": lip, "subnet": ", ".join(map(str, nets)),
                    "admin": admin, "scapy": False, "tests": {}, "local_subnet": local,
                    "self_dhcp": local_dhcp_enabled(lip), "self_lease": local_lease_seconds(lip)},
           "arp": defaultdict(set), "ping": {}, "ports": {}, "http": {}, "nbns": {}, "dns": {}, "upnp": {},
           "self_mac": local_mac(lip),
           "auto_ranges": [{"net": str(n), "why": w} for n, w in auto["added"]],
           "ranges_skipped": [{"net": str(n), "why": w} for n, w in auto["skipped"]]}
    tests = raw["meta"]["tests"]
    use_scapy = opts.get("deep") and scapy_ok()
    raw["meta"]["scapy"] = use_scapy

    t_start, timing = time.time(), {}
    # 1. quiet-network baseline: broadcast rate + start gateway monitor
    progress(2, "Measuring broadcast traffic (storm / loop check)...")
    mon = {}
    mon_t = None
    if gw:
        mon_t = threading.Thread(target=gateway_monitor, args=(gw, 30, mon), daemon=True)
        mon_t.start()
    b0, t0 = nu_snapshot(), time.time()
    for _ in range(10):
        chk()
        time.sleep(0.5)
    nu_rates(tests, b0, nu_snapshot(), time.time() - t0)

    # 2. live sweep
    progress(8, f"Finding live devices in {raw['meta']['subnet']} (ARP + ping)...")
    done = [0]

    def probe(ip):
        if stop.is_set():
            return ip, None, None
        mac = win_sendarp(ip) if (IS_WIN and is_local(ip) and ip != lip) else None
        ttl = ping(ip)
        if ttl is None and mac:
            ttl = ping(ip)
        done[0] += 1
        if done[0] % 16 == 0:
            progress(8 + 27 * done[0] / len(hosts), f"Sweeping... {done[0]}/{len(hosts)}")
        return ip, mac, ttl

    with ThreadPoolExecutor(min(128, max(32, len(hosts)))) as ex:
        for ip, mac, ttl in ex.map(probe, hosts):
            if mac:
                raw["arp"][ip].add(mac)
            if ttl is not None:
                raw["ping"][ip] = ttl
    chk()
    # Second chance for phones / cameras in Wi-Fi power-save, which often miss the first ARP request. Used
    # to be Windows-only (win_sendarp); Linux/Mac now get the same retry via scapy_active_arp, so an
    # unknown device no longer stays MAC-less on those platforms just because it slept through round one.
    if local:
        missed = [ip for ip in hosts if is_local(ip) and ip != lip and ip not in raw["arp"]]
        resolver = win_sendarp if IS_WIN else (scapy_active_arp if scapy_ok() else None)
        if missed and resolver:
            progress(34, f"Second ARP round for {len(missed)} addresses (sleeping phones / cameras)...")
            with ThreadPoolExecutor(min(128, max(32, len(missed)))) as ex:
                for ip, mac in zip(missed, ex.map(resolver, missed)):
                    if mac:
                        raw["arp"][ip].add(mac)
    chk()
    if local:  # what the operating system learned on its own (all systems, Windows included)
        hostset = set(hosts)
        for ip, mac in os_arp_table().items():
            if ip in hostset and ip != lip and not raw["arp"].get(ip):
                raw["arp"][ip].add(mac)
    # Direct-link (offline) discovery: on an isolated switch there is no router and a camera may sit on another
    # IP range. ARP is a Layer-2 BROADCAST, so it crosses subnets on one switch - sweep the common camera
    # ranges to find every device by its MAC, whatever IP it kept. Needs scapy/Npcap; off-subnet hits go
    # straight into raw["arp"] so build_devices lists them like any other device.
    if opts.get("l2_discover") and scapy_ok():
        progress(34, "Direct link: finding devices on any IP range by MAC (ARP)...")
        for cnet in L2_SUBNETS:
            chk()
            try:
                for ip, macs in scapy_arp_all_replies(cnet, gw, rounds=1).items():
                    if ip == lip:
                        continue
                    for mac in macs:
                        raw["arp"][ip].add(mac)
            except Exception:  # noqa: BLE001
                continue
    # Broadcast discovery - works with NO Npcap: ask cameras to announce themselves (ONVIF multicast, XMeye /
    # Hikvision SADP / Dahua broadcast). These replies cross subnets on one switch, so a camera on any IP
    # range answers. We list it by its real IP (and MAC when the reply carries one) even without a route to it.
    if opts.get("l2_discover"):
        progress(34, "Direct link: asking cameras to announce themselves (ONVIF / XMeye / SADP)...")
        try:
            import nd_poecheck as _PC
            for cam in _PC.discover(timeout=3.0):
                cip = cam.get("ip")
                if not cip or cip == lip:
                    continue
                mac = (cam.get("mac") or "").upper()
                if mac:
                    raw["arp"][cip].add(mac)
                raw["ping"].setdefault(cip, 1)       # ensure it is listed even when the reply gave no MAC
        except Exception:  # noqa: BLE001
            pass
    # The router knows every device that talked in the last minutes, on every network it routes - including
    # phones that sleep and cameras on another range. Read its ARP table over SNMP when it allows it.
    if gw:
        progress(35, "Asking the router which devices it knows...")
        ra, who = {}, ""
        fetch = opts.get("router_fetch")  # router login (API): ARP table + DHCP leases with device names
        if fetch:
            if got is None:
                try:
                    got = fetch() or {}
                except Exception as e:
                    got = {"error": str(e)}
            if got.get("error"):
                tests["router_api_err"] = str(got["error"])[:200]
            ra, who = dict(got.get("arp") or {}), "router login (API)" if got.get("arp") else ""
            raw["leases"] = got.get("leases") or {}
            raw["router_hosts"] = got.get("hosts") or []
            for nip, nmac in NR.neighbor_ips(got.get("neighbors")).items():  # neighbours say their own IP
                if nip not in ra:
                    ra[nip] = nmac
                    who = who or "router login (API)"
        if not ra:
            ra, who = router_arp_table(gw, opts.get("router_snmp"))
        if ra:
            hostset = set(hosts)
            tests["router_arp"] = {"community": who, "entries": len(ra)}
            raw["router_arp"] = {}
            for ip, mac in ra.items():
                if ip in hostset and ip != lip:
                    raw["router_arp"][ip] = mac
                    if not raw["arp"].get(ip):
                        raw["arp"][ip].add(mac)
            raw["other_nets"] = sorted({str(ipaddress.ip_network(ip + "/24", strict=False)) for ip in ra
                                        if ip not in hostset and is_private_ip(ip)})
    alive = sorted(set(raw["arp"]) | set(raw["ping"]) | {lip}, key=ip_key)
    first = list(alive)          # what the sweep found: everything below starts from these, at the same time
    timing["find"] = round(time.time() - t_start, 1)
    t_block = time.time()

    # 3 + 4 + 5. From here on nothing has to wait for anything else, so it all runs side by side instead of
    # one step after the other (each step mostly waits for devices that never answer):
    #   - IP-conflict rounds (clear the ARP cache, ask again)          - one thread
    #   - packet tests, one after another so only one listener is open - one thread
    #     (all-replies ARP sweep, rogue-DHCP listen, loop echo)
    #   - duplicate-reply test on the gateway                          - one thread
    #   - computer names, UPnP, reverse DNS, file-sharing names        - one thread each
    #   - open services, then device web pages                         - here
    # Every thread only RETURNS what it found; it is merged below, so no two threads write the same table.
    side = {}

    def bg(key, fn):
        def run_it():
            try:
                side[key] = fn()
            except Exception as e:  # noqa: BLE001 - one failed question must not lose the scan
                side[key + "_err"] = (str(e) or type(e).__name__)[:150]
        t = threading.Thread(target=run_it, daemon=True, name=key)
        t.start()
        return t

    def conflict_rounds():
        seen = defaultdict(set)
        asked = [ip for ip in first if ip != lip]
        if IS_WIN:
            rounds = 4
            for _ in range(rounds):
                if stop.is_set():
                    break
                flush_arp_cache()
                with ThreadPoolExecutor(96) as ex:
                    for ip, mac in zip(asked, ex.map(lambda x: win_sendarp(x) if is_local(x) else None, asked)):
                        if mac:
                            seen[ip].add(mac)
                time.sleep(0.7)
        else:
            rounds = 3
            for _ in range(rounds):
                if stop.is_set():
                    break
                flush_arp_cache()
                with ThreadPoolExecutor(64) as ex:
                    list(ex.map(lambda ip: ping(ip, 600), asked))
                for ip, mac in os_arp_table().items():
                    if ip in asked:
                        seen[ip].add(mac)
        return {"rounds": rounds, "macs": seen}

    def packet_tests():
        out = {}
        if use_scapy and local:
            try:
                out["arp"] = scapy_arp_all_replies(net, gw)
            except Exception as e:  # noqa: BLE001
                out["arp_err"] = str(e)[:150]
        try:
            out["dhcp"] = scapy_dhcp_probe(gw) if use_scapy else dhcp_probe_udp(raw["self_mac"])
        except Exception as e:  # noqa: BLE001
            out["dhcp_err"] = (str(e) or type(e).__name__)[:150]
        if use_scapy and gw and not stop.is_set():
            try:
                out["echo"] = scapy_loop_echo(gw)
            except Exception as e:  # noqa: BLE001
                out["echo_err"] = str(e)[:150]
        return out

    def names_of(ips):
        with ThreadPoolExecutor(64) as ex:
            return {ip: r for ip, r in zip(ips, ex.map(netbios_query, ips)) if r}

    def all_rdns():
        with ThreadPoolExecutor(64) as ex:
            return {ip: n for ip, n in zip(first, ex.map(reverse_dns, first)) if n}

    def ports_of(ips):
        with ThreadPoolExecutor(200) as ex:
            jobs = {(ip, p): ex.submit(tcp_open, ip, p) for ip in ips for p in PORTS}
            for (ip, p), f in jobs.items():
                if f.result():
                    raw["ports"].setdefault(ip, []).append(p)

    def webs_of(ips):
        webj = []
        for ip in ips:
            for p in (80, 8080, 8000, 443, 8443):
                if p in raw["ports"].get(ip, []):
                    webj.append((ip, p))
                    break
        with ThreadPoolExecutor(48) as ex:
            for (ip, p), r in zip(webj, ex.map(lambda a: http_info(*a), webj)):
                if r:
                    raw["http"][ip] = r

    waiting = [bg("packets", packet_tests), bg("nbns", lambda: names_of(first)),
               bg("upnp", lambda: ssdp_discover(lip))]
    if gw and admin:
        waiting.append(bg("icmp_dup", lambda: icmp_duplicate_test(gw, lip)))
    if not opts.get("fast"):
        waiting.append(bg("dns", all_rdns))

    progress(40, f"Identifying {len(first)} devices (services, names, conflict and packet tests together)...")
    ports_of(first)
    chk()
    # the conflict rounds empty this PC's ARP cache several times; they start only now, after the short
    # (0.6 s) service probes, so an address being asked again at that moment cannot hide an open service
    if admin and local and len(first) > 1:
        waiting.append(bg("conflict", conflict_rounds))
    # Windows PCs that ignore NetBIOS still tell their name in the first step of a file-sharing login (SMB)
    # (asked of every PC with file sharing: also gives the exact Windows version and the domain / workgroup)
    smb_ips = [ip for ip in first if 445 in raw["ports"].get(ip, []) and ip != lip]

    def all_smb():
        import nd_smbinfo
        with ThreadPoolExecutor(32) as ex:
            return {ip: r for ip, r in zip(smb_ips, ex.map(nd_smbinfo.smb_info, smb_ips)) if r}

    if smb_ips:
        waiting.append(bg("smb", all_smb))
    progress(60, "Reading device web pages...")
    webs_of(first)
    chk()
    progress(80, "Waiting for the last answers (conflict rounds, packet tests, names)...")
    # Overall deadline so one hung background question can never freeze the whole scan.
    # Normal finish is well under a minute; after FINAL_WAIT_MAX we move on with whatever
    # arrived. The leftover threads are daemon, so they die with the process - never a hang.
    FINAL_WAIT_MAX = 75.0
    deadline = time.time() + FINAL_WAIT_MAX
    for t in waiting:
        while t.is_alive() and time.time() < deadline:
            t.join(0.3)
            chk()
    slow = [getattr(t, "name", "?") for t in waiting if t.is_alive()]
    if slow:
        tests["final_wait_timeout"] = slow

    # merge what the threads found
    for ip, macs in ((side.get("conflict") or {}).get("macs") or {}).items():
        raw["arp"][ip] |= macs
    if "conflict" in side:
        tests["conflict_rounds"] = side["conflict"]["rounds"]
    pk = side.get("packets") or {}
    for ip, macs in (pk.get("arp") or {}).items():
        raw["arp"][ip] |= macs
    if "arp" in pk:
        tests["scapy_arp"] = True
    for k_from, k_to in (("arp_err", "scapy_arp_err"), ("dhcp", "dhcp"), ("dhcp_err", "dhcp_err"),
                         ("echo", "echo"), ("echo_err", "echo_err")):
        if k_from in pk:
            tests[k_to] = pk[k_from]
    if "packets_err" in side:
        tests["dhcp_err"] = side["packets_err"]
    for k in ("icmp_dup", "icmp_dup_err"):
        if k in side:
            tests[k] = side[k]
    raw["nbns"].update(side.get("nbns") or {})
    raw["upnp"] = side.get("upnp") or {}
    raw["dns"].update(side.get("dns") or {})
    if side.get("smb"):
        raw.setdefault("smb", {}).update(side["smb"])

    # devices only the conflict rounds / the packet sweep saw (they slept through the first sweep): the same
    # questions, just for them
    alive = sorted(set(raw["arp"]) | set(raw["ping"]) | {lip}, key=ip_key)
    late = [ip for ip in alive if ip not in set(first)]
    if late:
        progress(90, f"Identifying {len(late)} device(s) that answered late...")
        ports_of(late)
        raw["nbns"].update(names_of(late))
        webs_of(late)
    chk()
    timing["identify_and_tests"] = round(time.time() - t_block, 1)
    timing["total"] = round(time.time() - t_start, 1)
    raw["meta"]["timing"] = timing
    progress(96, "Finishing gateway stability test...")
    if mon_t:
        mon_t.join(timeout=45)
        tests["gw_ping"] = mon
    raw["meta"]["finished"] = now_s()
    raw["arp"] = {k: sorted(v) for k, v in raw["arp"].items()}
    return raw


RECENT_DAYS = 7


def _when(text):
    try:
        return dt.datetime.strptime(text, "%Y-%m-%d %H:%M")
    except (TypeError, ValueError):
        return None


def recent_mark(first_seen, cat_changed, baseline, now, days=RECENT_DAYS):
    """Why a device counts as new / changed this week, or "" - shown beside its name for a week (the old
    "(new)" mark only compared with the scan just before, so it was gone after the next hourly scan).
    baseline: the oldest first-seen time in the history - devices found by the very first scans of this
    install are not "new", they were simply all found at once."""
    now_t, base_t, first_t = _when(now), _when(baseline), _when(first_seen)
    if not now_t:
        return ""
    if first_t and base_t and first_t - base_t > dt.timedelta(hours=1) \
            and now_t - first_t <= dt.timedelta(days=days):
        return "new since " + first_t.strftime("%d-%b %H:%M")
    # (A category change is NOT reported as "moved" any more: cameras with a randomized/placeholder MAC get
    #  re-classified between scans, which flagged nearly every camera as "moved" - pure noise.)
    return ""


# ==========================================================================
# analysis
# ==========================================================================
def build_devices(raw, oui, db):
    m = raw["meta"]
    gw, lip = m["gateway"], m["local_ip"]
    baseline = min((h.get("first_seen") or "9999" for h in (db.get("devices") or {}).values()),
                   default=m["started"])
    devs = {}

    def dev(mac, ip):
        key = mac or f"IP-{ip}"
        d = devs.get(key)
        if d is None:
            d = devs[key] = {"mac": mac, "ips": set(), "names": {}, "ports": [], "http": {}, "upnp": {},
                             "ttl": None, "notes": [], "online": True}
        d["ips"].add(ip)
        return d

    for ip, macs in raw["arp"].items():
        for mac in macs:
            dev(mac, ip)
    me = dev(raw.get("self_mac") or None, lip)
    me["self"] = True
    me["names"]["netbios"] = socket.gethostname().upper()
    me["notes"].append("This PC")
    by_ip = defaultdict(list)
    for d in devs.values():
        for ip in d["ips"]:
            by_ip[ip].append(d)
    for ip, ttl in raw["ping"].items():
        if ip not in by_ip:
            by_ip[ip].append(dev(None, ip))
        for d in by_ip[ip]:
            d["ttl"] = ttl
    for ip, ports in raw["ports"].items():
        for d in by_ip.get(ip, []):
            d["ports"] = sorted(set(d["ports"]) | set(ports))
    for ip, h in raw["http"].items():
        for d in by_ip.get(ip, []):
            d["http"] = h
    for ip, u in raw["upnp"].items():
        for d in by_ip.get(ip, []):
            d["upnp"] = u
    for ip, nb in raw["nbns"].items():
        for d in by_ip.get(ip, []):
            if len(by_ip[ip]) == 1 or not nb.get("mac") or nb["mac"] == d["mac"]:
                d["names"]["netbios"] = nb["name"]
                d["workgroup"] = nb.get("group", "")
                if nb.get("mac") and d["mac"] and nb["mac"] != d["mac"]:
                    d["notes"].append(f"PC reports adapter {nb['mac']}")
    for ip, n in raw["dns"].items():
        for d in by_ip.get(ip, []):
            d["names"]["dns"] = n
    for ip, r in (raw.get("smb") or {}).items():
        for d in by_ip.get(ip, []):
            d["names"]["smb"] = r.get("name", "")
            if r.get("domain") and not d.get("workgroup"):
                d["workgroup"] = r["domain"]
            if r.get("os"):
                d["os"] = r["os"]
                d["notes"].append(r["os"])
    for mac, ls in (raw.get("leases") or {}).items():  # names devices give the router (phones, TVs, laptops)
        d = devs.get(mac)
        if d is None and ls.get("ip") in by_ip and len(by_ip[ls["ip"]]) == 1 and not by_ip[ls["ip"]][0]["mac"]:
            d = by_ip[ls["ip"]][0]
        if d is not None and ls.get("host"):
            d["names"]["dhcp"] = ls["host"]

    out = []
    for d in devs.values():
        mac = d["mac"] or ""
        d["random"] = is_random_mac(mac)
        d["vendor"] = vendor_of(mac, oui)
        # A device often shows TWO IPs after a DHCP change: the new, live one AND an old one the router still holds
        # in its ARP / lease table. Keep the live IP(s) as the device's real address and move any router-only
        # (stale) IP to a note, so the list shows ONE current IP instead of a confusing double entry.
        live, stale = resolve_ips(d["ips"], raw.get("router_arp") or {}, raw.get("ping") or set())
        if stale:
            d["stale_ips"] = stale
            d["ips"] = live
            d["notes"].append("old IP still on the router: " + ", ".join(stale)
                              + " - clear that lease so it stops showing twice")
        d["ip"] = sorted(d["ips"], key=ip_key)[0]
        if mac and db["labels"].get(mac):
            d["names"]["label"] = db["labels"][mac]
        up = d["upnp"] or {}
        nm = d["names"]
        d["name"] = (nm.get("label") or nm.get("netbios") or nm.get("smb") or nm.get("dhcp") or up.get("friendlyName") or
                     nm.get("dns", "").split(".")[0] or "")
        if d["random"]:
            d["notes"].append("Randomized MAC")
        if d["ip"] in (raw.get("router_arp") or {}) and d["ip"] not in raw["ping"]:
            d["notes"].append("seen by the router (does not answer this PC - sleeping phone or firewall)")
        h = db["devices"].get(mac) if mac else None
        d["first_seen"] = h["first_seen"] if h else m["started"]
        if h and h.get("names") and nm.get("netbios") and h["names"][-1] != nm["netbios"]:
            d["notes"].append(f"Renamed (was {h['names'][-1]})")
        d["category"], d["reason"] = categorize(d, gw)
        if d["category"] == CAT_UNK:
            was = (h or {}).get("category", "")
            if was and was not in (CAT_UNK, CAT_OFF):
                # it showed what it is in an earlier scan (ports open then, asleep now): it is still that
                d["category"], d["reason"] = was, "recognised in an earlier scan (gives no clues right now)"
            elif d["ip"] in (raw.get("router_arp") or {}) and d["ip"] not in raw["ping"]:
                d["category"], d["reason"] = CAT_PHONE, ("likely a phone / tablet (only the router sees it - "
                                                         "asleep or firewalled)")
        # A camera / recorder / printer / switch does NOT rotate its MAC the way a phone does: a locally-
        # administered MAC on one of these (e.g. a camera's 5A:5A:... or A0:00:... MAC) is its own FIXED MAC, not
        # a privacy-random one - so it is safe to reserve / bind. Only phones, laptops and unknown devices really
        # randomize. Un-flag the false "randomized" so these can be given a fixed IP.
        if d["random"] and d["category"] in FIXED_MAC_CATS:
            d["random"] = False
            d["notes"] = [n for n in d["notes"] if n != "Randomized MAC"]
            d["notes"].append("locally-administered MAC (its own fixed MAC) - safe to reserve")
        if not d["name"]:
            d["name"], d["auto_name"] = auto_name(d), True
        d["status"] = "Online"
        ch = (h or {}).get("cat_changed")
        if h and h.get("category") and h["category"] not in (d["category"], CAT_OFF):
            ch = {"from": h["category"], "time": m["started"]}      # the type changed in THIS scan
        d["recent"] = recent_mark(d["first_seen"], ch, baseline, m["started"])
        out.append(d)

    online_macs = {d["mac"] for d in out if d["mac"]}
    # MACs the router's switch table sees that no scan source gave an IP for (wrong IP series, no DHCP, sleeping ...)
    known_ip_macs = set(online_macs) | {mac for mac in (raw.get("leases") or {})}
    only = NR.mac_only_hosts(raw.get("router_hosts"), known_ip_macs)
    for x in only:
        x["vendor"] = vendor_of(x["mac"], oui)
        x["name"] = (db.get("labels", {}).get(x["mac"]) or
                     ((db.get("tags") or {}).get(x["mac"]) or {}).get("name") or "")
    raw["mac_only"] = only
    for mac, h in db["devices"].items():
        if mac in online_macs:
            continue
        try:
            gone_h = (dt.datetime.now() - dt.datetime.strptime(h["last_seen"], "%Y-%m-%d %H:%M")).total_seconds() / 3600
        except Exception:
            gone_h = 0
        age = gone_h / 24
        if age > 60:
            continue
        name = db["labels"].get(mac) or (h.get("names") or [""])[-1]
        prev_cat = h.get("category", "")
        # A randomized-MAC PHONE never comes back with the same MAC (Android/iOS make a new one each time it
        # joins Wi-Fi), so an offline randomized-MAC phone is a ghost - keeping it for weeks just piles up dozens
        # of dead "Unknown" rows for what are really a few phones (Rakesh, 9 Dec: "why unknown devices till now").
        # Drop it after ~2 days offline UNLESS the user labelled it (a label means they care). Scoped to phones /
        # unknown-with-phone-name only, so a camera or PC that happens to have a locally-administered MAC and is
        # offline (which must still be flagged as a dead device) is never dropped.
        _pc = h.get("category", "")
        _nm = (db["labels"].get(mac) or (h.get("names") or [""])[-1] or "").lower()
        _looks_phone = _pc == CAT_PHONE or (_pc in ("", CAT_UNK, CAT_OFF)
                                            and (re.search(PHONE_NAMES, _nm) or (is_random_mac(mac) and _nm))) \
            or (is_random_mac(mac) and _pc in ("", CAT_UNK))
        # A phone that isn't here right now is just noise on the list (Rakesh, 9 Dec: a phone offline >4h should
        # not be shown). Drop an unlabelled phone once it's been gone more than 4 hours - it's roamed off. A
        # labelled phone (the user named it) is kept so they can still see "my phone, last seen ...".
        if _looks_phone and gone_h >= 4 and not db["labels"].get(mac):
            continue
        notes = [f"was: {prev_cat}"]
        # a camera / PC / recorder / printer / network box gone for 2+ days is a real problem (dead, unplugged
        # or removed), not just asleep - flag it so it can be surfaced at the top of the lists and in alerts.
        # EXCEPTION: a PC/laptop that has been known for weeks and comes and goes (a director's or visitor's
        # laptop that's only in the office some days) is NOT "dead" at 2 days - give these a longer grace period
        # so they aren't wrongly flagged every time they're away (Rakesh, 28 Nov: Ankit/Punjak directors' PCs).
        grace_h = 48
        if prev_cat == CAT_PC:
            try:
                known_days = (dt.datetime.now()
                              - dt.datetime.strptime(h.get("first_seen", h["last_seen"]),
                                                     "%Y-%m-%d %H:%M")).days
            except Exception:  # noqa: BLE001
                known_days = 0
            if known_days >= 14:         # a long-known PC that visits occasionally: allow a week away
                grace_h = 24 * 8
        stale = gone_h >= grace_h and prev_cat in FIXED_MAC_CATS + (CAT_PC,)
        if stale:
            notes.insert(0, "OFFLINE 2+ days")
        # Group an offline device under what it actually IS, not "Unknown". Prefer its remembered category; if
        # that was Unknown/blank, recover it from the name (POCO/vivo/realme... are obviously phones) so a known
        # phone never sits in the Unknown pile just because it's asleep right now (Rakesh, 9 Dec).
        off_cat = prev_cat if prev_cat and prev_cat not in (CAT_UNK, CAT_OFF) else ""
        # 9.121 (Rakesh, 25 Dec 13:49: 'why is V2059 phone in camera list for .31 IP'): a stuck
        # prev_cat can keep a randomized-MAC phone pinned to Camera when its NAME clearly identifies
        # it as a phone (V2059 = Vivo Y53s, CPH2xxx = Oppo, SM-xxxx = Samsung...). When the current
        # name matches the phone-name regex AND the MAC is randomized (phones randomize; cameras do
        # not), override the sticky category - the device is a phone, not a camera.
        nml = (name or "").lower()
        if off_cat and off_cat != CAT_PHONE and is_random_mac(mac) and nml and re.search(PHONE_NAMES, nml):
            off_cat = CAT_PHONE
            notes.insert(0, "re-classified: phone name on a randomized MAC")
        if not off_cat:
            if re.search(PHONE_NAMES, nml) or (is_random_mac(mac) and nml):
                off_cat = CAT_PHONE
        off_cat = off_cat or CAT_OFF
        out.append({"mac": mac, "ips": {h.get("ip", "")}, "ip": h.get("ip", ""), "names": {"label": name},
                    "name": name, "ports": [], "http": {}, "upnp": {}, "ttl": None, "random": is_random_mac(mac),
                    "vendor": vendor_of(mac, oui), "notes": notes, "online": False,
                    "status": f"Last seen {h['last_seen']}", "category": off_cat, "prev_cat": prev_cat,
                    "gone_hours": round(gone_h, 1), "stale_gone": stale,
                    "reason": "not answering now (off, asleep or left)", "first_seen": h.get("first_seen", "")})
    out.sort(key=lambda d: (CAT_ORDER.index(d["category"]), ip_key(d["ip"])))
    return out


AUTO_KIND = {CAT_NET: "Switch / AP", CAT_PC: "PC", CAT_CAM: "Camera", CAT_PRN: "Printer", CAT_BIO: "Biometric",
             CAT_PHONE: "Phone", CAT_IOT: "IoT", CAT_UNK: "Device", CAT_ROUTER: "Router"}


def drop_relocated_ghosts(devices):
    """Remove an OFFLINE device that is the SAME physical device as one now ONLINE under a new IP/MAC, so a relocated
    camera / recorder / PC shows once (its live row) instead of twice (live + a stale offline ghost). Rakesh, 16 Dec:
    cameras whose old IP (.28/.133) no longer answers but are live at a new address were listed twice. An offline
    device is dropped only when an ONLINE device in the list has the SAME name or the SAME stable_id - that is the
    same device relocated. A genuinely dead device (no live twin) is always kept, so a real outage is never hidden.
    Pure; returns a new list; never raises."""
    try:
        online_names = {(d.get("name") or "").strip().lower()
                        for d in devices if d.get("online") and (d.get("name") or "").strip()}
        online_sids = {d.get("stable_id") for d in devices if d.get("online") and d.get("stable_id")}
        out = []
        for d in devices:
            if not d.get("online"):
                nm = (d.get("name") or "").strip().lower()
                if (nm and nm in online_names) or (d.get("stable_id") and d.get("stable_id") in online_sids):
                    continue
            out.append(d)
        return out
    except Exception:  # noqa: BLE001
        return list(devices or [])


def pc_confidence(d, has_agent=False):
    """Cross-check whether a device filed as a PC really IS a PC (Rakesh, 16 Dec: "it can also cross check if any
    device is pc or not"). A category is otherwise a best-guess from name / vendor / ports / TTL, so this grades how
    sure we are and says why. Returns (level, reason):
      'confirmed'  - an agent reported real Windows hardware from it, OR it is this very PC. Definitive.
      'strong'     - Windows file-sharing ports (135/139/445/3389) or a Windows computer name - a camera/printer
                     never shows these, so it is almost certainly a PC, just without the agent yet.
      'weak'       - filed as a PC only on a soft signal (a computer-style name, a PC NIC brand, a Windows-like TTL).
                     It MIGHT be a non-PC mislabelled, or a real PC missing the agent - worth a look.
      'not_pc'     - not categorised as a PC at all.
    Pure; never raises."""
    try:
        cat = d.get("category", "")
        if cat != CAT_PC:
            return "not_pc", "not filed as a computer"
        if has_agent:
            return "confirmed", "the Network Doctor agent reported Windows hardware from it"
        if d.get("self"):
            return "confirmed", "this is the PC running Network Doctor"
        ports = set(d.get("ports") or [])
        nb = bool((d.get("names") or {}).get("netbios") or (d.get("names") or {}).get("smb"))
        winports = ports & {135, 139, 445, 3389}
        if winports or nb:
            why = []
            if winports:
                why.append("Windows file-sharing ports (" + ", ".join(str(x) for x in sorted(winports)) + ")")
            if nb:
                why.append("answers with a Windows computer name")
            return "strong", "; ".join(why)
        return "weak", (d.get("reason") or "a soft signal (name / NIC brand / TTL) - no Windows ports, no agent")
    except Exception:  # noqa: BLE001
        return "weak", "could not cross-check"
CAM_BRANDS = (("hikvision", "Hikvision"), ("dahua", "Dahua"), ("xmeye", "XMeye"), ("netsurveillance", "XMeye"),
              ("cp plus", "CP Plus"), ("uniview", "Uniview"), ("tp-link", "TP-Link"), ("ezviz", "EZVIZ"),
              ("godrej", "Godrej"), ("honeywell", "Honeywell"))


_NVR_RE = re.compile(r"\b(nvr|dvr|xvr|hvr|recorder)\b")

# Recorders the app has PROVED are recorders, rather than guessed from wording. An IP that has a saved channel
# map (db["nvr_map"], filled by the NVR read and by the built-in seeds) IS a recorder - cameras are plugged into
# its channels - and every camera IP sitting ON one of those channels is a plain camera. nd_core keeps no db of
# its own, so the app hands these over with set_recorders() / set_recorders_from_db() after any db change.
# Rakesh, 19 Dec: 46 cameras and 2 recorders all sat in one "CCTV cameras" group, because a recorder that serves
# no readable web page (XMeye/DVRIP binary only) and is named/tagged like a camera was never told apart.
RECORDER_IPS = set()
RECORDER_MACS = set()
CHANNEL_IPS = set()


def set_recorders(recorder_ips=(), recorder_macs=(), channel_ips=()):
    """Remember which addresses are known recorders, and which are cameras on a recorder's channel."""
    RECORDER_IPS.clear()
    RECORDER_IPS.update(str(x).strip() for x in recorder_ips if str(x or "").strip())
    RECORDER_MACS.clear()
    RECORDER_MACS.update(str(x).strip().upper() for x in recorder_macs if str(x or "").strip())
    CHANNEL_IPS.clear()
    CHANNEL_IPS.update(str(x).strip() for x in channel_ips if str(x or "").strip())


def set_recorders_from_db(db, devices=None):
    """Read the proven recorder / channel-camera addresses out of db["nvr_map"] (and, when the scanned devices
    are given, the MAC of each recorder so it stays a recorder after its IP changes). Safe to call often."""
    nvr_map = (db or {}).get("nvr_map") or {}
    ips = [ip for ip in nvr_map if ip]
    chans = [c.get("ip") for rec in nvr_map.values() for c in (rec.get("channels") or []) if c.get("ip")]
    macs = [d.get("mac") for d in (devices or []) if d.get("mac") and d.get("ip") in nvr_map]
    macs += list(RECORDER_MACS)          # a recorder seen earlier keeps its MAC even if it is offline now
    set_recorders(ips, macs, chans)
    return len(ips)


def cctv_role(d):
    """Within the CCTV family, tell a RECORDER (NVR / DVR) apart from a plain camera - automatically, so the user
    does not have to tag each one. '' for non-CCTV devices.

    Order, strongest evidence first: a 'DVR / NVR' tag the user set; then PROOF from the saved channel maps (a
    device with its own channel list is a recorder; a device sitting on someone's channel is a camera) - proof
    outranks a plain 'Camera' tag or auto-name, which is what used to hide every recorder among its own cameras;
    then a 'Camera' tag the user set; then the device's own web page / name / model wording."""
    if d.get("category") != CAT_CAM:
        return ""
    k = (d.get("kind") or "").lower()
    if _NVR_RE.search(k):
        return "nvr"
    ips = {x for x in ({d.get("ip") or ""} | set(d.get("ips") or ())) if x}
    mac = (d.get("mac") or "").upper()
    if (ips & RECORDER_IPS) or (mac and mac in RECORDER_MACS):
        return "nvr"
    if ips & CHANNEL_IPS:
        return "camera"                  # it is a camera ON a recorder's channel, whatever it is called
    if k == "camera":
        return "camera"
    http = d.get("http") or {}
    txt = " ".join(str(x) for x in (d.get("name", ""), http.get("title", ""), http.get("server", ""),
                                    http.get("realm", ""), str(http.get("blob", ""))[:2000],
                                    (d.get("upnp") or {}).get("modelName", ""), d.get("model", ""),
                                    d.get("reason", ""), " ".join(d.get("notes") or []))).lower()
    if _NVR_RE.search(txt):
        return "nvr"
    return "camera"


def auto_name(d):
    """A readable name for a device that tells none (e.g. 'Hikvision Camera .105', 'HP PC .57', 'Phone .101').
    Shown until you tag it; never stored as its real name."""
    kind = AUTO_KIND.get(d.get("category"), "Device")
    if d.get("category") == CAT_CAM and cctv_role(d) == "nvr":
        kind = "DVR / NVR"
    http = d.get("http") or {}
    txt = " ".join(str(x) for x in (http.get("title", ""), http.get("server", ""), http.get("realm", ""),
                                    str(http.get("blob", ""))[:2000], (d.get("upnp") or {}).get("modelName", ""),
                                    " ".join(d.get("notes") or []))).lower()
    brand = ""
    if d.get("category") == CAT_CAM:
        if 34567 in (d.get("ports") or []):
            brand = "XMeye"
        brand = next((b for k, b in CAM_BRANDS if k in txt), brand)
    if not brand and not d.get("random"):
        v = (d.get("vendor") or "").replace(",", " ").split()
        brand = v[0] if v else ""
        brand = {"hewlett": "HP", "lcfc(hefei)": "Lenovo", "liteon": "LiteON", "routerboard.com": "MikroTik",
                 "shenzhen": "", "private": ""}.get(brand.lower(), brand)[:14]
    last = (d.get("ip") or "").rsplit(".", 1)[-1]
    return " ".join(x for x in (brand, kind, "." + last if last else "") if x)


def label_of(d):
    bits = [d["name"]] if d["name"] else []
    bits += [d["ip"], (d["mac"] or "no MAC") + (" (randomized)" if d["random"] else "")]
    if d["vendor"] and not d["random"]:
        bits.append(d["vendor"])
    return " / ".join(b for b in bits if b)


def analyse(raw, devices, db):
    m = raw["meta"]
    t = m["tests"]
    gw = m["gateway"]
    issues, checks = [], []
    online = [d for d in devices if d["online"]]
    by_mac = {d["mac"]: d for d in online if d["mac"]}
    gw_mac = next((d["mac"] for d in online if d["ip"] == gw), None)

    def add(sev, title, detail, fix, items=()):
        issues.append({"sev": sev, "title": title, "detail": detail, "fix": fix, "items": list(items)})

    # ---- IP conflicts
    conflicts = {ip: macs for ip, macs in raw["arp"].items()
                 if len([x for x in macs if not (x == gw_mac and ip != gw)]) > 1}
    for ip, macs in sorted(conflicts.items(), key=lambda x: ip_key(x[0])):
        add("critical", f"IP conflict on {ip}",
            f"{len(macs)} different devices answered for {ip}. Both will lose network randomly, and scanners will "
            "show this IP with a changing name/MAC.",
            "One of them has a manually typed IP. Change it to automatic (DHCP), or give it an IP outside the "
            "router's DHCP range. Then reserve that IP for it on the router.",
            [f"{ip} claimed by: " + (label_of(by_mac[x]) if x in by_mac else x) for x in macs])
    tested = []
    if t.get("conflict_rounds"):
        tested.append(f"{t['conflict_rounds']} cleared-cache ARP rounds")
    if t.get("scapy_arp"):
        tested.append("packet-level all-reply sweep")
    if tested:
        checks.append(("IP conflicts", "fail" if conflicts else "pass", " + ".join(tested)))
    else:
        checks.append(("IP conflicts", "warn" if conflicts else "skip",
                       "Run as Administrator for the full conflict test (single ARP pass only)"))

    # IP owner changed since last scan (history)
    flips = []
    for d in online:
        if not d["mac"]:
            continue
        prev = db["ip_owner"].get(d["ip"])
        # A phone that changes its private (randomized) MAC is the same phone, not another device taking the IP.
        if prev and prev["mac"] != d["mac"] and not is_random_mac(prev["mac"]):
            prev_now = by_mac.get(prev["mac"])
            if prev_now is None or prev_now["ip"] == d["ip"]:
                flips.append(f"{d['ip']}: was {prev['mac']} ({prev.get('name', '')}) on {prev['time']}, now {label_of(d)}")
    if flips:
        add("info", f"{len(flips)} IP address(es) now used by a different device",
            "Compared with the previous scan. Normal when a device's DHCP lease expires; if the old device is "
            "still on the network with a manual IP, it is a conflict waiting to happen.",
            "If it keeps changing, reserve fixed IPs on the router for important devices.", flips)

    # ---- duplicate names
    groups = defaultdict(list)
    for d in online:
        n = (d["names"].get("netbios") or d["names"].get("smb") or "").strip().lower()
        if n and d["mac"]:
            groups[n].append(d)
    dupn = 0
    for n, ds in sorted(groups.items()):
        if len(ds) < 2:
            continue
        dupn += 1
        if any(d["random"] for d in ds):
            sev, why = "info", ("One entry uses a randomized (private) Wi-Fi MAC - it is the SAME computer, shown "
                                "twice because Windows 'Random hardware addresses' is ON.")
            fix = "On that PC: Settings > Network > Wi-Fi > this network > Random hardware addresses = Off."
        else:
            sev, why = "warning", ("Two real network cards answer with the same computer name: either one PC is "
                                   "connected by cable AND Wi-Fi at the same time, or two PCs have the same name.")
            fix = ("One PC on two connections: switch Wi-Fi off when the cable is in. Two PCs: rename one "
                   "(Settings > System > About > Rename this PC); duplicate names break file sharing.")
        shown_name = ds[0]["names"].get("netbios") or ds[0]["names"].get("smb") or n
        add(sev, f"'{shown_name}' appears {len(ds)} times", why, fix, [label_of(d) for d in ds])
    checks.append(("Duplicate computer names", "warn" if dupn else "pass", f"{dupn} group(s), each explained"))

    # ---- multi-IP devices
    for d in online:
        if len(d["ips"]) > 1 and not any(ip in conflicts for ip in d["ips"]):
            add("info", f"One device answers on {len(d['ips'])} IPs",
                "A PC with several IPs, a virtual-machine host, or a device that recently changed IP.",
                "Usually harmless.", [label_of(d) + " : " + ", ".join(sorted(d["ips"], key=ip_key))])

    # ---- rogue DHCP / extra routers
    dhcp = t.get("dhcp")
    if dhcp:
        rogue = {s: v for s, v in dhcp.items() if s != gw}
        items = [f"DHCP server {s} offered {v['offered']} with gateway {v.get('gateway') or '?'}" for s, v in rogue.items()]
        if rogue and len(dhcp) >= 2:
            add("critical", f"Rogue DHCP server ({len(rogue)}) found",
                f"{len(dhcp)} different DHCP servers answered. Computers take whichever answers first, so some get "
                "the wrong gateway, lose internet, or clash with other devices.",
                "It is usually a Wi-Fi router plugged in through its LAN port with DHCP on. Unplug it, or turn its "
                "DHCP off and use it only as an access point.", items)
        elif rogue:
            add("warning", "DHCP is given by a device that is not the router",
                "Only one DHCP server answered, but it is not the default gateway. That is fine if it is your official "
                "DHCP server (e.g. a Windows server); otherwise it is a rogue DHCP server.",
                "If you do not recognise it, find it and switch its DHCP off.", items)
        checks.append(("Rogue DHCP servers", "fail" if (rogue and len(dhcp) >= 2) else "warn" if rogue else "pass",
                       f"{len(dhcp)} server(s) answered: {', '.join(dhcp)}"))
    elif dhcp is not None:
        checks.append(("Rogue DHCP servers", "skip", "no DHCP reply could be received on this PC (Windows keeps them) "
                       "- install Npcap + Scapy and tick Deep tests for this check"))
    else:
        checks.append(("Rogue DHCP servers", "skip", "could not listen for DHCP offers (" + t.get("dhcp_err", "?") +
                       ") - install Npcap + Scapy and tick Deep tests"))
    extra = [d for d in online if d["ip"] != gw and d["category"] == CAT_NET and
             ("internetgatewaydevice" in " ".join((d.get("upnp") or {}).get("st", [])).lower() or 53 in d["ports"])]
    if extra:
        add("warning", f"{len(extra)} extra router(s) on the LAN",
            "These devices behave like routers (UPnP internet gateway or DNS server). If their DHCP is on, they "
            "cause rogue DHCP and IP clashes.",
            "Set them to Access Point / bridge mode with DHCP OFF.", [label_of(d) for d in extra])

    # ---- loops / storms / stability
    loop = False
    bp = t.get("bcast_pps")
    mixed = bool(t.get("bcast_mixed"))
    if bp is not None and mixed:
        # Only the total of broadcast + multicast was available: a high value may be cameras, not a loop.
        bad = bp > 300
        if bad:
            loop = loop or bp > 3000
            add("critical" if bp > 3000 else "warning", f"Very high broadcast / multicast traffic ({bp}/second)",
                "This PC receives hundreds of broadcast or multicast packets per second (Windows could not tell the two "
                "apart here). Broadcasts point to a network loop; multicast usually comes from CCTV cameras / NVRs "
                "streaming in multicast or from IPTV, copied to every port by switches without IGMP snooping.",
                "1) Turn on IGMP snooping (MikroTik: /interface bridge set [find] igmp-snooping=yes) and set cameras / "
                "NVR to unicast streaming, then re-scan. 2) If the number stays high, unplug switch-to-switch cables "
                "one by one; when it drops, you found the loop.")
        checks.append(("Broadcast level", "fail" if bad else "pass", f"{bp} broadcast + multicast per second"))
    elif bp is not None:
        bad = bp > 300
        if bad:
            loop = loop or bp > 1000
            add("critical" if bp > 1000 else "warning", f"Very high broadcast traffic ({bp}/second)",
                "Normal office LAN: under 50/s. Hundreds or thousands per second means a network loop (a cable "
                "connecting a switch back to itself or two switches linked twice) or a faulty device.",
                "Unplug switch-to-switch cables one by one and re-scan; when the number drops, you found the loop. "
                "Use switches with loop protection / STP.")
        checks.append(("Broadcast level", "fail" if bad else "pass", f"{bp} broadcasts per second received"))
    mp = t.get("mcast_pps")
    if mp is not None:
        bad = mp > 1000
        if bad:
            add("warning", f"Very high multicast traffic ({mp}/second)",
                "Not a loop. Multicast this high usually comes from CCTV cameras / an NVR streaming in multicast, or "
                "IPTV. Switches without IGMP snooping copy it to every port, which slows Wi-Fi, old PCs and printers.",
                "Set the cameras / NVR to unicast streaming (or turn multicast off). Turn on IGMP snooping: MikroTik "
                "/interface bridge set [find] igmp-snooping=yes, and on managed switches. Then re-scan.")
        checks.append(("Multicast level", "warn" if bad else "pass", f"{mp} per second received (cameras, mDNS, IPv6)"))
    g = t.get("gw_ping") or {}
    if g.get("loss") is not None:
        bad = g["loss"] >= 5 or (g.get("avg") or 0) > 30 or (g.get("max") or 0) > 300
        if bad:
            add("warning", "Connection to the router is unstable",
                f"{g['loss']}% packets lost, latency avg {g.get('avg', '?')} ms / max {g.get('max', '?')} ms over "
                f"{g.get('count')} pings (a healthy wired LAN: 0% loss, 1-5 ms).",
                "If this PC is on Wi-Fi, test on cable. On cable: check patch cord, switch port, switch power. "
                "Together with high broadcast traffic this points to a loop.")
        checks.append(("Gateway stability", "warn" if bad else "pass",
                       f"loss {g['loss']}%, avg {g.get('avg', '?')} ms, max {g.get('max', '?')} ms"))
    dup = t.get("icmp_dup")
    if dup:
        if dup["dups"] > 0:
            loop = True
            add("critical", "Duplicate replies from the router",
                f"{dup['dups']} extra replies to {dup['sent']} pings. Each ping must get exactly one answer: "
                "duplicates mean the packets are circling (loop) or two devices share the router's IP.",
                "Look for a loop between switches; check nobody set a device to the router's IP.")
        checks.append(("Duplicate-reply test", "fail" if dup["dups"] else "pass",
                       f"{dup['sent']} sent, {dup['answered']} answered, {dup['dups']} duplicates"))
    elif not m["admin"]:
        checks.append(("Duplicate-reply test", "skip", "needs Run as Administrator"))
    echo = t.get("echo")
    if echo:
        bad = echo["seen"] > echo["sent"] + 1
        loop = loop or bad
        if bad:
            add("critical", "Loop confirmed by echo test",
                f"3 test frames were sent and {echo['seen']} copies came back.",
                "Unplug switch uplinks one at a time; when the echo stops, the last cable removed was the loop.")
        checks.append(("Loop echo test", "fail" if bad else "pass", f"sent {echo['sent']}, came back {echo['seen']}"))
    checks.append(("Loop overall", "fail" if loop else "pass", "based on the tests above"))

    # ---- ranges added automatically, and devices that have no IP in any scanned range
    auto = raw.get("auto_ranges") or []
    if auto:
        checks.append(("Other IP ranges", "pass", f"{len(auto)} extra range(s) scanned: " +
                       ", ".join(a["net"] for a in auto[:6])))
    for sk in (raw.get("ranges_skipped") or [])[:3]:
        add("info", f"Range {sk['net']} was not scanned", sk["why"],
            "Type it in the network box at the top and scan again, or remove another range to make room.")
    only = raw.get("mac_only") or []
    if only:
        add("warning", f"{len(only)} device(s) are connected but have no IP in any scanned range",
            "The router's switch table sees these devices on a cable / Wi-Fi port, but no scan source (this PC, the "
            "router's ARP table, DHCP leases or neighbour list) knows an IP for them. Usually a camera / PC with a hand-"
            "typed address from another series (192.168.1.x, 10.x), a device with a wrong subnet mask, or one that "
            "never asked DHCP.",
            "Find the port in the list, look at the device's own IP settings (or unplug it to see which one it is) and "
            "set it to automatic (DHCP), or to a free IP of the office range.",
            [f"{x['mac']}  {x.get('vendor') or 'unknown maker'}  port {x['port'] or '?'}"
             + (f" VLAN {x['vlan']}" if x.get("vlan") else "") + (f"  ({x['name']})" if x.get("name") else "")
             for x in only[:60]])

    # ---- networks / devices this PC could not reach itself
    other = raw.get("other_nets") or []
    if other:
        add("info", f"The router also knows devices on {len(other)} other network(s)",
            "Its ARP table lists devices outside the networks you scanned - cameras / NVRs often sit on their own "
            "range (Hikvision 192.168.1.x, Dahua 192.168.1.108).",
            "Add them to the network box at the top, separated by commas (for example "
            f"'{raw['meta'].get('subnet', '')}, {other[0]}'), and scan again.", other[:10])
    ra = t.get("router_arp")
    if ra:
        via = ra["community"] if "API" in ra["community"] else f"SNMP community '{ra['community']}'"
        checks.append(("Router device list", "pass", f"{ra['entries']} entries read through {via}"))
    elif not raw["meta"].get("quick"):
        err = t.get("router_api_err")
        checks.append(("Router device list", "skip", (f"router login failed ({err}) - " if err else "") +
                       "the router's device list could not be read - sleeping phones, phone names and other networks "
                       "may be missed. Save the router login in Setup (or Setup > Copy router commands turns on SNMP)"))
    leases = raw.get("leases") or {}
    if leases:
        named = sum(1 for x in leases.values() if x.get("host"))
        checks.append(("Device names from the router", "pass", f"{named} of {len(leases)} DHCP leases carry a "
                       "device name (phones, TVs, laptops)"))

    # ---- info
    # (Randomized MACs are no longer reported: every modern phone uses a private Wi-Fi MAC by design - it is
    #  normal, nothing to fix, and it only filled the Problems list every scan.)
    unk = [d for d in online if d["category"] == CAT_UNK]
    if unk:
        add("info", f"{len(unk)} device(s) could not be identified", "No name, no known brand, no open services.",
            "Select the device > Tag... The tag is remembered by MAC for every future scan.",
            [label_of(d) for d in unk])
    newd = [d for d in online if d["mac"] and d["mac"] not in db["devices"]] if db["scans"] else []
    if newd:
        by = breakdown_text(newd)
        add("info", f"{len(newd)} new device(s) since the last scan" + (f" ({by})" if by else ""),
            "Never seen before by this app. Usually a new phone, laptop or visitor - but an unknown device can also be "
            "someone plugging a personal router / switch into the office network (loops, rogue DHCP).",
            "Check that you recognise them and tag the ones you know. Unknown ones: find their port (Commands > "
            "'Which router port is a device on?') and the switch on the Network map.", [label_of(d) for d in newd])
    # the other half of "new since last scan": answered last time, not now - without this a camera/NVR that
    # drops off the network is silent until someone notices the total device count is lower.
    online_macs_now = {d["mac"] for d in online if d["mac"]}
    missing_macs = (set(db.get("last_online_macs") or []) - online_macs_now) if db["scans"] else set()
    # Only infrastructure that should NOT just vanish counts here (cameras, NVR/DVR, network gear, router,
    # printers, biometric). Phones roam off Wi-Fi and PCs/TVs sleep all the time - flagging those every scan
    # was pure noise, so they are left out and this stops repeating for normal churn.
    infra_missing = {mac for mac in missing_macs
                     if (db["devices"].get(mac) or {}).get("category") in FIXED_MAC_CATS}
    missingd = [d for d in devices if d.get("mac") in infra_missing]
    if missingd:
        # the offline stub build_devices() makes for these carries category CAT_OFF ("not online now"), not
        # what the device actually was - look that up from its history so "2 missing" says "2 CCTV cameras",
        # not "2 Not online now".
        by = breakdown_text([{"category": (db["devices"].get(mac) or {}).get("category", "")} for mac in infra_missing])
        add("warning", f"{len(missingd)} camera/network device(s) stopped answering since the last scan"
            + (f" ({by})" if by else ""),
            "A camera, recorder, switch, router or printer that answered in the previous scan is silent now - "
            "powered off, unplugged, or a real fault (a camera/NVR losing power is common). Phones and PCs are "
            "not listed here because they normally sleep or leave Wi-Fi.",
            "Check its power and cable. The 'Devices' tab filter 'Stopped answering since last scan' lists these.",
            [label_of(d) for d in missingd])
    # devices that matter and have been OFFLINE for 2+ days - likely dead, unplugged or removed, not just asleep
    stale = [d for d in devices if d.get("stale_gone")]
    if stale:
        def _days(d):
            return max(1, int((d.get("gone_hours") or 48) // 24))
        by = breakdown_text([{"category": d.get("prev_cat", "")} for d in stale])
        add("warning", f"{len(stale)} device(s) offline for 2+ days" + (f" ({by})" if by else ""),
            "These answered before but have been silent for over 2 days - usually a dead or unplugged camera, "
            "a PC that was moved or decommissioned, or a fault. Not normal sleep/roaming.",
            "Check each one's power and cable; if it was removed on purpose, use 'Forget offline devices'.",
            [f"{d.get('name') or d.get('ip')} ({d.get('ip')}) - gone {_days(d)}d" for d in stale])
    order = {"critical": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda i: order[i["sev"]])
    return issues, checks


def update_db(db, raw, devices):
    with DB_LOCK:
        _update_db(db, raw, devices)
    save_db(db)


def _update_db(db, raw, devices):
    ts = raw["meta"]["started"]
    # A device that is ONLINE but whose MAC this scan couldn't read (ARP miss on a flat network, or it just
    # changed IP) must still count as "seen", or its MAC-keyed history goes stale and it is wrongly reported as
    # "offline 2+ days" while it is actually running (Rakesh, 23 Nov). So first, for every online device without a
    # MAC, find its history entry by the IP it is answering on now, or by a matching name, and refresh last_seen.
    online_macs_now = {d["mac"] for d in devices if d["online"] and d["mac"]}
    for d in devices:
        if not d["online"] or d["mac"]:
            continue
        ip, nm = d.get("ip", ""), (d.get("name") or "").strip().lower()
        for mac, h in db["devices"].items():
            if mac in online_macs_now:
                continue
            same_ip = ip and (h.get("ip") == ip or ip in (h.get("ips") or []))
            same_nm = nm and nm in [(x or "").strip().lower() for x in (h.get("names") or [])]
            if same_ip or same_nm:
                h["last_seen"] = ts            # the same physical device is alive, just MAC-less this scan
                if ip and ip not in (h.get("ips") or []):
                    h["ips"] = ((h.get("ips") or []) + [ip])[-5:]
                break
    # A device that MOVED (same machine, new IP and even a new MAC/NIC) must not stay on the "offline 2+ days"
    # list while it is actually online under a new address. So before stamping online devices, retire any STALE
    # history entry (a different MAC) that is clearly the SAME machine now online: same hostname/NetBIOS name, or
    # the exact IP it now answers on. We mark that old entry seen now so the brain auto-clears its stale alert
    # (Rakesh, 28 Nov: RAKESH-IT moved .88 -> .70 but still showed offline; directors' PCs flagged as gone).
    online_now = [d for d in devices if d["online"] and d["mac"]]
    online_names = {}
    for d in online_now:
        for nm in (d["names"].get("netbios"), d["names"].get("smb"), d.get("name")):
            nm = (nm or "").strip().lower()
            if nm:
                online_names.setdefault(nm, d)
    online_ips_now = {d["ip"] for d in online_now}
    for mac, h in db["devices"].items():
        if mac in online_macs_now:
            continue
        hnames = [(x or "").strip().lower() for x in (h.get("names") or [])]
        moved = (any(nm in online_names for nm in hnames) or
                 (h.get("ip") in online_ips_now) or
                 any(ip in online_ips_now for ip in (h.get("ips") or [])))
        if moved:
            h["last_seen"] = ts            # same physical machine, now online under a new IP/MAC - not "gone"

    for d in devices:
        if not d["online"] or not d["mac"]:
            continue
        h = db["devices"].setdefault(d["mac"], {"first_seen": ts, "names": [], "ips": []})
        h["last_seen"] = ts
        h["ip"] = d["ip"]
        if h.get("category") and h["category"] != d["category"]:
            h["cat_changed"] = {"from": h["category"], "time": ts}   # kept, so the list can say so for a week
        h["category"] = d["category"]
        h["vendor"] = d["vendor"]
        n = (d["names"].get("netbios") or d["names"].get("smb") or (d.get("upnp") or {}).get("friendlyName") or
             d["names"].get("dhcp") or "")
        if n and (not h["names"] or h["names"][-1] != n):
            h["names"] = (h["names"] + [n])[-5:]
        if d["ip"] not in h["ips"]:
            h["ips"] = (h["ips"] + [d["ip"]])[-5:]
        # If this IP just changed hands to a DIFFERENT real device (not a phone rotating its private MAC), flag it
        # so the live monitor drops the old owner's cached usage/rate at once - the new device starts from zero
        # instead of inheriting the previous device's data (Rakesh, 20 Nov).
        prev_owner = db["ip_owner"].get(d["ip"])
        if (prev_owner and d["mac"] and prev_owner.get("mac") and prev_owner["mac"] != d["mac"]
                and not is_random_mac(prev_owner["mac"])):
            db.setdefault("ip_flipped", [])
            if d["ip"] not in db["ip_flipped"]:
                db["ip_flipped"].append(d["ip"])
        db["ip_owner"][d["ip"]] = {"mac": d["mac"], "time": ts, "name": d["name"]}
    # snapshot of who answered THIS scan, for the next scan to diff against (new_macs/missing_macs in
    # NetworkDoctor.py's _worker) - taken before db["scans"] below so callers compare against the previous
    # scan's set, never the one just finished.
    db["last_online_macs"] = sorted({d["mac"] for d in devices if d.get("online") and d.get("mac")})
    db["scans"] += 1

    # Power / UPS log: record which FIXED devices are up vs down this scan, so nd_power can spot a power cut
    # (many drop together), show which rode it out on UPS, and chart downtime (Rakesh, 23 Nov). Fixed devices
    # only - phones/random-MAC come and go on their own. Kept ~45 days, pruned here so the db stays small.
    try:
        import time as _t
        epoch = int(_t.time())
        up, down = [], []
        present = {d["mac"]: d for d in devices if d.get("mac")}
        # devices currently classified as fixed and online
        for d in devices:
            if d.get("mac") and d.get("category") in (FIXED_MAC_CATS + (CAT_PC,)) and not is_random_mac(d["mac"]):
                (up if d.get("online") else down).append(d["mac"])
        # fixed devices known from history but absent from this scan entirely = down
        for mac, h in db["devices"].items():
            if (mac not in present and not is_random_mac(mac)
                    and h.get("category") in (FIXED_MAC_CATS + (CAT_PC,))):
                down.append(mac)
        plog = db.setdefault("power_log", [])
        plog.append({"ts": epoch, "up": sorted(set(up)), "down": sorted(set(down))})
        cutoff = epoch - 45 * 86400
        db["power_log"] = [s for s in plog if s.get("ts", 0) >= cutoff][-20000:]
    except Exception:  # noqa: BLE001
        pass


# ==========================================================================
# exports
# ==========================================================================
REPORT_CSS = """:root{--bg:#f5f6f8;--card:#fff;--ink:#1c2230;--mute:#667085;--line:#e3e6eb;--crit:#c4281c;--critbg:#fdecea;
--warn:#a15c00;--warnbg:#fff4e0;--info:#0b6bcb;--infobg:#e8f1fb;--ok:#1f7a3d;--chip:#eef0f3}
@media (prefers-color-scheme:dark){:root{--bg:#11151c;--card:#1a1f29;--ink:#e6e9ef;--mute:#98a2b3;--line:#2b3240;
--crit:#ff7b6e;--critbg:#3a1d1b;--warn:#ffb648;--warnbg:#372a14;--info:#7cb8ff;--infobg:#172a40;--ok:#6fd08f;--chip:#242a36}}
body{margin:0;background:var(--bg);color:var(--ink);font:14px/1.45 "Segoe UI",system-ui,sans-serif}
.w{max-width:1250px;margin:0 auto;padding:20px 16px 50px}h1{font-size:22px;margin:0}h2{font-size:17px;margin:26px 0 10px}
.sub{color:var(--mute)}.i{background:var(--card);border:1px solid var(--line);border-left:5px solid var(--info);
border-radius:8px;padding:10px 14px;margin:8px 0}.i.critical{border-left-color:var(--crit)}.i.warning{border-left-color:var(--warn)}
.s{font-size:11px;font-weight:700;text-transform:uppercase;padding:2px 7px;border-radius:4px;margin-right:8px}
.s.critical{background:var(--critbg);color:var(--crit)}.s.warning{background:var(--warnbg);color:var(--warn)}
.s.info{background:var(--infobg);color:var(--info)}.fix{color:var(--ok)}ul{font-family:Consolas,monospace;font-size:12.5px}
.c{background:var(--card);border:1px solid var(--line);border-radius:10px;margin:12px 0;overflow-x:auto}
.c h3{margin:0;padding:10px 14px;font-size:15px}table{border-collapse:collapse;width:100%;min-width:900px}
th,td{text-align:left;padding:6px 10px;border-top:1px solid var(--line);vertical-align:top}
th{font-size:12px;color:var(--mute);background:var(--chip)}td.m{font-family:Consolas,monospace;font-size:12.5px}"""


def export_html(path, raw, devices, issues, checks):
    m = raw["meta"]
    e = lambda x: html.escape(str(x if x is not None else ""))
    h = [f"<!doctype html><html><head><meta charset=utf-8><meta name=viewport content='width=device-width,initial-scale=1'>"
         f"<title>Network Report</title><style>{REPORT_CSS}</style></head><body><div class=w>",
         f"<h1>Network report - {e(m['subnet'])}</h1><div class=sub>{e(m['started'])} &middot; from {e(m['local_ip'])} "
         f"&middot; gateway {e(m['gateway'])} &middot; {sum(1 for d in devices if d['online'])} devices online</div>",
         "<h2>Problems</h2>"]
    for i in issues:
        h.append(f"<div class='i {i['sev']}'><span class='s {i['sev']}'>{i['sev']}</span><b>{e(i['title'])}</b>"
                 f"<p>{e(i['detail'])}</p><p class=fix><b>Fix:</b> {e(i['fix'])}</p>")
        if i["items"]:
            h.append("<ul>" + "".join(f"<li>{e(x)}</li>" for x in i["items"]) + "</ul>")
        h.append("</div>")
    if not issues:
        h.append("<div class=i>No problems found.</div>")
    h.append("<h2>Health checks</h2><div class=c><table><tr><th>Check</th><th>Result</th><th>Details</th></tr>")
    for n, s, d in checks:
        h.append(f"<tr><td>{e(n)}</td><td><b>{e(s.upper())}</b></td><td>{e(d)}</td></tr>")
    h.append("</table></div><h2>Devices</h2>")
    for c in CAT_ORDER:
        ds = [d for d in devices if d["category"] == c]
        if not ds:
            continue
        h.append(f"<div class=c><h3>{e(c)} ({len(ds)})</h3><table><tr><th>Name</th><th>IP</th><th>MAC</th><th>Vendor</th>"
                 "<th>Services</th><th>Why</th><th>Status / notes</th></tr>")
        for d in ds:
            h.append(f"<tr><td><b>{e(d['name'] or '-')}</b></td><td class=m>{e(', '.join(sorted(d['ips'], key=ip_key)))}</td>"
                     f"<td class=m>{e(d['mac'])}</td><td>{e(d['vendor'])}</td><td>{e(', '.join(PORTS.get(p, str(p)) for p in d['ports']))}</td>"
                     f"<td>{e(d['reason'])}</td><td>{e(d['status'])}{(' - ' + e('; '.join(d['notes']))) if d['notes'] else ''}</td></tr>")
        h.append("</table></div>")
    h.append(f"<p class=sub>{APP} v{VERSION}</p></div></body></html>")
    with open(path, "w", encoding="utf-8") as f:
        f.write("".join(h))


def export_csv(path, devices):
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Category", "Status", "Name", "IP", "All IPs", "MAC", "Randomized", "Vendor", "Services",
                    "Why category", "Computer name", "First seen", "Notes"])
        for d in devices:
            w.writerow([d["category"], d["status"], d["name"], d["ip"], " ".join(sorted(d["ips"], key=ip_key)),
                        d["mac"], "yes" if d["random"] else "", d["vendor"],
                        ", ".join(PORTS.get(p, str(p)) for p in d["ports"]), d["reason"],
                        d["names"].get("netbios", ""), d.get("first_seen", ""), "; ".join(d["notes"])])




def local_dhcp_enabled(lip):
    """True/False for this PC's own adapter (from netsh), None if unknown."""
    if not IS_WIN:
        return None
    out = run(["netsh", "interface", "ip", "show", "config"], 10)
    for block in re.split(r"\r?\n\s*\r?\n(?=Configuration for interface)", out):
        if re.search(r"\b" + re.escape(lip) + r"\b", block):
            m = re.search(r"DHCP enabled:\s*(\w+)", block)
            if m:
                return m.group(1).lower() in ("yes", "ja", "oui", "si", "sí")
    return None


def local_lease_seconds(lip):
    """DHCP lease length of this PC (from ipconfig /all), used to judge DHCP vs static of others."""
    if not IS_WIN:
        return None
    out = run(["ipconfig", "/all"], 10)
    for block in re.split(r"\r?\n(?=\S)", out):
        if not re.search(r"\b" + re.escape(lip) + r"\b", block):
            continue
        a = re.search(r"Lease Obtained[ .]*:\s*(.+)", block)
        b = re.search(r"Lease Expires[ .]*:\s*(.+)", block)
        if a and b:
            for fmt in ("%A, %B %d, %Y %I:%M:%S %p", "%A, %d %B, %Y %I:%M:%S %p", "%d %B %Y %H:%M:%S",
                        "%A, %B %d, %Y %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
                try:
                    t1 = dt.datetime.strptime(a.group(1).strip(), fmt)
                    t2 = dt.datetime.strptime(b.group(1).strip(), fmt)
                    sec = (t2 - t1).total_seconds()
                    return sec if 0 < sec < 400 * 86400 else None
                except ValueError:
                    continue
    return None


# ==========================================================================
# quick health check (runs every few minutes between full scans)
# ==========================================================================
QUICK_TITLES = re.compile(r"conflict|rogue dhcp|dhcp is given|broadcast|multicast|loop|unstable|duplicate replies|extra router",
                          re.I)


def quick_check(subnet, known_ips, opts, stop=None):
    """Fast loop / conflict / rogue-DHCP / stability check on the devices found by the last full scan.
    Returns a raw dict in the same shape as scan(), so analyse() can judge it."""
    def chk():
        if stop is not None and stop.is_set():
            raise Stopped()

    gw, lip = detect_network()
    nets = parse_nets(subnet)
    net = next((n for n in nets if in_net(lip, n)), nets[0])
    admin = is_admin()
    local = in_net(lip, net)
    # quick_check doesn't probe for extra IP ranges itself (that's scan()'s job) - it just re-checks the
    # ranges already known, so there is nothing added/skipped here. (Was missing entirely - raised
    # NameError on every single quick check, silently logged as "check failed" in the health log.)
    auto = {"added": [], "skipped": []}
    raw = {"meta": {"started": now_s(), "gateway": gw, "local_ip": lip, "subnet": str(net), "admin": admin,
                    "scapy": False, "tests": {}, "local_subnet": local, "quick": True},
           "arp": defaultdict(set), "ping": {}, "ports": {}, "http": {}, "nbns": {}, "dns": {}, "upnp": {},
           "self_mac": local_mac(lip),
           "auto_ranges": [{"net": str(n), "why": w} for n, w in auto["added"]],
           "ranges_skipped": [{"net": str(n), "why": w} for n, w in auto["skipped"]]}
    tests = raw["meta"]["tests"]
    t_start = time.time()
    mon = {}
    mon_t = None
    if gw:
        mon_t = threading.Thread(target=gateway_monitor, args=(gw, 12, mon), daemon=True)
        mon_t.start()
    # broadcast level over 6 s (loop / storm)
    b0, t0 = nu_snapshot(), time.time()
    for _ in range(12):
        chk()
        time.sleep(0.5)
    nu_rates(tests, b0, nu_snapshot(), time.time() - t0)
    # IP conflicts on the known devices
    ips = [ip for ip in known_ips if ip and ip != lip]
    try:
        ips = [ip for ip in ips if ipaddress.IPv4Address(ip) in net][:1024]
    except Exception:
        pass
    if local and ips:
        rounds = 2 if admin else 1
        for _ in range(rounds):
            chk()
            if admin:
                flush_arp_cache()
            if IS_WIN:
                with ThreadPoolExecutor(96) as ex:
                    for ip, mac in zip(ips, ex.map(win_sendarp, ips)):
                        if mac:
                            raw["arp"][ip].add(mac)
            else:
                with ThreadPoolExecutor(64) as ex:
                    list(ex.map(lambda ip: ping(ip, 600), ips))
                for ip, mac in os_arp_table().items():
                    if ip in ips:
                        raw["arp"][ip].add(mac)
        if admin:
            tests["conflict_rounds"] = rounds
    use_scapy = opts.get("deep") and scapy_ok()
    raw["meta"]["scapy"] = bool(use_scapy)
    if use_scapy and local:
        try:
            for ip, macs in scapy_arp_all_replies(net, gw, rounds=1).items():
                raw["arp"][ip] |= macs
            tests["scapy_arp"] = True
        except Exception as e:
            tests["scapy_arp_err"] = str(e)[:150]
    chk()
    # rogue DHCP (not every time: each probe appears as a line in the router's DHCP log)
    if opts.get("dhcp", True):
        try:
            tests["dhcp"] = scapy_dhcp_probe(gw, wait=4) if use_scapy else dhcp_probe_udp(raw["self_mac"], wait=4)
        except Exception as e:
            tests["dhcp_err"] = (str(e) or type(e).__name__)[:150]
    chk()
    # duplicate replies (loop / router IP clash) and echo test
    if gw and admin:
        try:
            tests["icmp_dup"] = icmp_duplicate_test(gw, lip, count=10)
        except Exception as e:
            tests["icmp_dup_err"] = str(e)[:150]
    if use_scapy and gw:
        try:
            tests["echo"] = scapy_loop_echo(gw, listen=3)
        except Exception as e:
            tests["echo_err"] = str(e)[:150]
    if mon_t:
        mon_t.join(timeout=30)
        tests["gw_ping"] = mon
    raw["meta"]["finished"] = now_s()
    raw["meta"]["duration"] = int(time.time() - t_start)
    raw["arp"] = {k: sorted(v) for k, v in raw["arp"].items()}
    return raw


def analyse_quick(raw, devices, db):
    """Judges a quick check with the normal rules, keeping only loop / conflict / DHCP / stability results."""
    issues, checks = analyse(raw, [d for d in devices if d.get("online")], db)
    keep = [i for i in issues if QUICK_TITLES.search(i["title"])]
    checks = [c for c in checks if QUICK_TITLES.search(c[0]) or c[0] in ("IP conflicts", "Gateway stability",
                                                                          "Loop overall", "Loop echo test")]
    return keep, checks


# ---- keeping an append-only log small without losing it (14 Dec, lighter app) ----
_LOGCAP_LOCK = threading.Lock()


def cap_log(path, max_bytes=4 * 1024 * 1024, keep_lines=3000):
    """When the log at `path` passes max_bytes, keep its newest keep_lines lines in place and APPEND the older
    lines to <name>-archive<ext> next to it, so the file the app reads back stays small while no record is ever
    thrown away. One stat() when nothing is due. Returns how many lines moved to the archive; never raises."""
    try:
        if os.path.getsize(path) <= max_bytes:
            return 0
    except OSError:
        return 0
    with _LOGCAP_LOCK:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                lines = f.readlines()
            if len(lines) <= keep_lines:
                return 0
            old, new = lines[:-keep_lines], lines[-keep_lines:]
            base, ext = os.path.splitext(path)
            with open(base + "-archive" + ext, "a", encoding="utf-8") as f:
                f.writelines(old)
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                f.writelines(new)
            os.replace(tmp, path)
            return len(old)
        except OSError:
            return 0
