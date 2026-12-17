"""IP intelligence + source verdict (Rakesh, 17 Dec).

When the router logs "login failure for user admin from <some IP> via web", Rakesh wants to be sure at a glance
whether that IP is:
  - his own LAN / a device he knows,
  - this very PC (Network Doctor itself),
  - his ISP / the router's own gateway, or
  - a stranger on the internet trying to break in.

This module gives two things:
  verdict(ip, ctx)  -> a plain label (lan / this_pc / known_device / gateway / outside) with a reason.
  lookup(ip)        -> ISP, org, country, city, ASN, and whether it is a data-centre / hosting / proxy IP, plus an
                       abuse hint. Uses ip-api.com first (richest, free, no key), then RDAP as a fallback; both with
                       a short timeout and an on-disk cache so it is fast and works the same offline (cached only).

Nothing here changes anything on the network - it only reads and looks up. Safe on a background thread.
"""
import ipaddress
import json
import os
import re
import threading
import time
import urllib.request

import nd_core as core

_CACHE_PATH = os.path.join(core.DATA_DIR, "ipintel_cache.json")
_CACHE_TTL = 7 * 24 * 3600          # a public IP's owner rarely changes; refresh weekly
_LOCK = threading.Lock()
_CACHE = None                       # lazy-loaded {ip: {...record..., "_t": epoch}}

# Words in an org / ASN name that mean "data centre / hosting / VPS", not a home or office line. A login attempt from
# one of these is almost never a real user - it is a rented server running an attack (e.g. a hosting company such
# as "Tcloudnet, Inc - Data Center/Web Hosting").
_DC_WORDS = ("hosting", "host", "data center", "datacenter", "data centre", "cloud", "vps", "server", "colocation",
             "colo", "dedicated", "ovh", "digitalocean", "linode", "vultr", "hetzner", "scaleway", "leaseweb",
             "amazon", "aws", "google cloud", "gcp", "azure", "microsoft", "alibaba", "tencent", "oracle cloud",
             "contabo", "choopa", "m247", "clouvider", "tcloudnet", "cloudinnovation", "3xk", "cogent", "nforex",
             "limited", "ltd", "llc", "inc", "b.v.", "gmbh")   # the last few are weak - only used with other signals


def _load():
    global _CACHE
    if _CACHE is not None:
        return _CACHE
    try:
        with open(_CACHE_PATH, encoding="utf-8") as f:
            _CACHE = json.load(f)
    except Exception:  # noqa: BLE001
        _CACHE = {}
    return _CACHE


def _save():
    try:
        os.makedirs(core.DATA_DIR, exist_ok=True)
        with open(_CACHE_PATH + ".tmp", "w", encoding="utf-8") as f:
            json.dump(_CACHE, f)
        os.replace(_CACHE_PATH + ".tmp", _CACHE_PATH)
    except Exception:  # noqa: BLE001
        pass


def is_public(ip):
    try:
        a = ipaddress.IPv4Address(ip)
        return not (a.is_private or a.is_loopback or a.is_link_local or a.is_multicast or a.is_reserved
                    or a.is_unspecified)
    except Exception:  # noqa: BLE001
        return False


def looks_datacenter(org, asname=""):
    """Heuristic fallback when the lookup API didn't set a 'hosting' flag: does the owner name read like a hosting /
    data-centre company? The strong words decide on their own; the weak company suffixes (ltd/inc/gmbh) only count
    when a stronger word is also present, so an ordinary ISP named '... Ltd' isn't wrongly flagged."""
    s = (str(org) + " " + str(asname)).lower()
    strong = [w for w in _DC_WORDS[:-6] if w in s]
    return bool(strong)


def _from_ipapi(ip, timeout):
    # ip-api.com: free, no key, rich flags (hosting / proxy / mobile). http is fine (no secrets in the query).
    url = ("http://ip-api.com/json/" + ip +
           "?fields=status,message,country,countryCode,city,isp,org,as,asname,hosting,proxy,mobile,query")
    req = urllib.request.Request(url, headers={"User-Agent": "NetworkDoctor"})
    j = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace"))
    if j.get("status") != "success":
        return None
    asn = ""
    m = re.match(r"\s*(AS\d+)", str(j.get("as") or ""))
    if m:
        asn = m.group(1)
    org = j.get("org") or j.get("isp") or j.get("asname") or ""
    hosting = bool(j.get("hosting")) or looks_datacenter(org, j.get("asname") or j.get("as") or "")
    return {
        "ip": ip, "isp": j.get("isp") or "", "org": org, "asn": asn, "asname": j.get("asname") or "",
        "country": j.get("country") or "", "country_code": j.get("countryCode") or "", "city": j.get("city") or "",
        "hosting": hosting, "proxy": bool(j.get("proxy")), "mobile": bool(j.get("mobile")), "source": "ip-api",
    }


def _from_rdap(ip, timeout):
    # Fallback the app already reaches (rdap.org). Less detail: owner name + country, no hosting/proxy flags.
    req = urllib.request.Request("https://rdap.org/ip/" + ip,
                                 headers={"User-Agent": "NetworkDoctor", "Accept": "application/rdap+json"})
    j = json.loads(urllib.request.urlopen(req, timeout=timeout).read().decode("utf-8", "replace"))
    org = ""
    for ent in j.get("entities", []) or []:
        roles = ent.get("roles", []) or []
        if "registrant" in roles or "administrative" in roles or not roles:
            try:
                for item in ent["vcardArray"][1]:
                    if item[0] == "fn" and item[3]:
                        org = str(item[3])[:60]
                        break
            except Exception:  # noqa: BLE001
                pass
        if org:
            break
    org = org or j.get("name", "") or ""
    return {
        "ip": ip, "isp": org, "org": org, "asn": "", "asname": "",
        "country": j.get("country") or "", "country_code": j.get("country") or "", "city": "",
        "hosting": looks_datacenter(org), "proxy": False, "mobile": False, "source": "rdap",
    }


def lookup(ip, timeout=8, refresh=False):
    """Full details of a public IP: isp, org, asn, country, city, hosting?, proxy?, mobile?. Cached on disk for a
    week; offline it returns the cached record (or None). Never raises. Returns None for a private / LAN IP."""
    if not is_public(ip):
        return None
    cache = _load()
    rec = cache.get(ip)
    if rec and not refresh and (time.time() - rec.get("_t", 0) < _CACHE_TTL):
        return rec
    got = None
    if core.online():
        for fn in (_from_ipapi, _from_rdap):
            try:
                got = fn(ip, timeout)
                if got:
                    break
            except Exception:  # noqa: BLE001
                got = None
    if not got:
        return rec  # offline or both failed: hand back whatever we had (may be None)
    got["_t"] = time.time()
    with _LOCK:
        cache[ip] = got
        if len(cache) > 4000:
            for k in sorted(cache, key=lambda k: cache[k].get("_t", 0))[:1000]:
                cache.pop(k, None)
        _save()
    return got


def verdict(ip, ctx):
    """Decide where an IP seen in a log line (a login attempt, a connection) comes from, so Rakesh knows instantly
    whether to worry. ctx carries the local facts, all optional:
        lan_cidr   - the office network, e.g. '192.168.0.0/24'
        this_ip    - this PC's own IP (Network Doctor)
        gateway    - the router's LAN IP
        known_ips  - set/dict of IPs Network Doctor has on the network now (devices it knows)
        public_ip  - the office's own public IP (so the router's own WAN address isn't called an attacker)
    Returns (code, label, reason). code in: this_pc, gateway, lan, known_device, own_wan, outside, unknown."""
    ctx = ctx or {}
    this_ip = ctx.get("this_ip")
    gateway = ctx.get("gateway")
    lan_cidr = ctx.get("lan_cidr")
    known = ctx.get("known_ips") or ()
    public_ip = ctx.get("public_ip")

    if this_ip and ip == this_ip:
        return ("this_pc", "Network Doctor (this PC)", "this is the IT PC running Network Doctor")
    if gateway and ip == gateway:
        return ("gateway", "Your router", "this is your own router's address")
    if public_ip and ip == public_ip:
        return ("own_wan", "Your office (own public IP)", "this is your office's own internet address")
    if not is_public(ip):
        # a private address: is it inside the office LAN?
        in_lan = False
        if lan_cidr:
            try:
                in_lan = ipaddress.IPv4Address(ip) in ipaddress.IPv4Network(lan_cidr, strict=False)
            except Exception:  # noqa: BLE001
                in_lan = False
        if ip in known:
            return ("known_device", "A device you know", "a device Network Doctor sees on your network")
        if in_lan or ipaddress.IPv4Address(ip).is_private:
            return ("lan", "Inside your network", "a private address on your own network")
        return ("lan", "Inside your network", "a private address")
    # public and not your own: an outsider.
    return ("outside", "OUTSIDE / internet", "a public internet address, not your network")


def describe(ip, ctx=None, do_lookup=True, timeout=6):
    """One-stop: verdict + (for outside IPs) the full owner details, as a small dict ready to show.
    Returns {code,label,reason,ip,details(or None),summary}. summary is a human line Rakesh can read directly."""
    code, label, reason = verdict(ip, ctx)
    out = {"ip": ip, "code": code, "label": label, "reason": reason, "details": None, "summary": ""}
    if code == "outside" and do_lookup:
        d = None
        try:
            d = lookup(ip, timeout=timeout)
        except Exception:  # noqa: BLE001
            d = None
        out["details"] = d
        if d:
            bits = []
            who = d.get("isp") or d.get("org")
            if who:
                bits.append(who)
            loc = ", ".join([x for x in (d.get("city"), d.get("country")) if x])
            if loc:
                bits.append(loc)
            if d.get("asn"):
                bits.append(d["asn"])
            kind = []
            if d.get("hosting"):
                kind.append("data-centre / hosting IP (not a home or office line - usually a rented attack server)")
            if d.get("proxy"):
                kind.append("anonymising proxy / VPN")
            if d.get("mobile"):
                kind.append("mobile network")
            tail = ("  -  " + "; ".join(kind)) if kind else ""
            out["summary"] = "Outside attacker: " + "  |  ".join(bits) + tail
        else:
            out["summary"] = "Outside attacker (details not available - no internet to look it up right now)"
    else:
        out["summary"] = label + " - " + reason
    return out
