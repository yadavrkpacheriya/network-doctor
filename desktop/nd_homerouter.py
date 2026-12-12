# -*- coding: utf-8 -*-
"""Phase A consumer-router support (Rakesh, 12 Dec): read-only facts about a plain Wi-Fi / fiber router that has
NO manageable API (home BSNL ONT, TP-Link, Sharp, etc.), using only open standards that need no brand-specific code
and no login:

  * identify the router  - brand / model / firmware, from its UPnP device description (already gathered by the LAN
    scan's SSDP) keyed to the gateway IP;
  * the router's OWN WAN/public IP - asked straight to the router over UPnP-IGD (WANIPConnection / WANPPPConnection
    GetExternalIPAddress). This is the ROUTER's view of its public IP, so comparing it with the internet-service
    reading tells CGNAT (they differ) apart from a real public IP (they match) - useful for "can I reach this from
    outside".

Standards only, standard library only, read-only. Control of a locked ISP router is NOT attempted here - that is
brand/model specific and usually blocked by the ISP firmware; it is added per model only after the user confirms the
exact router. Everything here is best-effort and never raises.
"""

import re
import socket
import urllib.request
from urllib.parse import urljoin, urlsplit


def _http_get(url, timeout=3):
    req = urllib.request.Request(url, headers={"User-Agent": "NetworkDoctor"})
    return urllib.request.urlopen(req, timeout=timeout).read(60000).decode("utf-8", "replace")


def identify_from_ssdp(ssdp, gateway_ip):
    """Pull the router's brand/model/firmware out of the SSDP/UPnP data the LAN scan already collected
    (nd_core.ssdp_describe returns {ip: {manufacturer, modelName, friendlyName, server, location, ...}}).
    Returns {brand, model, friendly, firmware, location} for the gateway, or {} if it didn't answer UPnP."""
    d = (ssdp or {}).get(gateway_ip) or {}
    if not d:
        return {}
    # the SERVER header often carries the firmware/OS string, e.g. "... UPnP/1.0 Nokia/1.0" or a build number
    server = d.get("server", "") or ""
    fw = ""
    m = re.search(r"([A-Za-z0-9._-]+/[0-9][0-9A-Za-z._-]*)\s*$", server)
    if m:
        fw = m.group(1)
    return {"brand": d.get("manufacturer", "") or "", "model": d.get("modelName", "") or "",
            "friendly": d.get("friendlyName", "") or "", "firmware": fw, "location": d.get("location", "")}


def _igd_services(location):
    """Find the WAN connection control URL(s) in the router's UPnP device description (its LOCATION from SSDP).
    Returns a list of absolute control URLs for WANIPConnection / WANPPPConnection, best first."""
    out = []
    try:
        xml = _http_get(location)
    except Exception:  # noqa: BLE001
        return out
    base = location
    mb = re.search(r"<(?:URLBase)>(.*?)</(?:URLBase)>", xml, re.S)
    if mb and mb.group(1).strip():
        base = mb.group(1).strip()
    # each <service> block: match the WAN connection types and grab their <controlURL>
    for svc in re.findall(r"<service>(.*?)</service>", xml, re.S):
        if re.search(r"WAN(?:IP|PPP)Connection", svc):
            mc = re.search(r"<controlURL>(.*?)</controlURL>", svc, re.S)
            mt = re.search(r"<serviceType>(.*?)</serviceType>", svc, re.S)
            if mc and mt:
                out.append((urljoin(base, mc.group(1).strip()), mt.group(1).strip()))
    return out


def router_wan_ip(location):
    """Ask the router itself for its external (WAN) IP over UPnP-IGD. No login. "" if the router doesn't expose it
    (many locked ISP ONTs don't). This is the ROUTER's own view of its public IP."""
    for ctrl, svctype in _igd_services(location):
        body = (
            '<?xml version="1.0"?>'
            '<s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/">'
            '<s:Body><u:GetExternalIPAddress xmlns:u="%s"></u:GetExternalIPAddress>'
            '</s:Body></s:Envelope>' % svctype
        )
        try:
            req = urllib.request.Request(
                ctrl, data=body.encode("utf-8"),
                headers={"Content-Type": 'text/xml; charset="utf-8"',
                         "SOAPAction": '"%s#GetExternalIPAddress"' % svctype,
                         "User-Agent": "NetworkDoctor"})
            resp = urllib.request.urlopen(req, timeout=4).read(8000).decode("utf-8", "replace")
            m = re.search(r"<NewExternalIPAddress>(.*?)</NewExternalIPAddress>", resp, re.S)
            if m and m.group(1).strip():
                ip = m.group(1).strip()
                if re.match(r"^\d{1,3}(\.\d{1,3}){3}$", ip) and ip != "0.0.0.0":
                    return ip
        except Exception:  # noqa: BLE001
            continue
    return ""


def is_cgnat(router_wan, public_ip):
    """A home BSNL fiber line is often behind CGNAT: the router's own WAN IP is a private/shared-space address
    (100.64.0.0/10, 10/8, 192.168/16, 172.16/12), or it differs from the public IP the internet sees. Returns
    True (CGNAT - can't be reached directly from outside), False (real public IP), or None (can't tell)."""
    if not router_wan:
        return None
    try:
        a, b = (int(x) for x in router_wan.split(".")[:2])
    except (ValueError, IndexError):
        return None
    if a == 10 or (a == 192 and b == 168) or (a == 172 and 16 <= b <= 31) or (a == 100 and 64 <= b <= 127):
        return True
    if public_ip and router_wan != public_ip:
        return True   # router thinks it has one address, the world sees another -> NAT in between (CGNAT)
    return False


def router_report(ssdp, gateway_ip, public_ip=""):
    """One read-only summary of a plain home/office router, for the app to show. Reuses the SSDP data the scan
    already has; only the WAN-IP query makes a fresh (local, no-login) request. Never raises."""
    info = identify_from_ssdp(ssdp, gateway_ip)
    wan = ""
    if info.get("location"):
        try:
            wan = router_wan_ip(info["location"])
        except Exception:  # noqa: BLE001
            wan = ""
    cg = is_cgnat(wan, public_ip)
    name = (info.get("friendly") or (info.get("brand") + " " + info.get("model")).strip() or "").strip()
    return {"gateway": gateway_ip, "name": name, "brand": info.get("brand", ""),
            "model": info.get("model", ""), "firmware": info.get("firmware", ""),
            "router_wan_ip": wan, "public_ip": public_ip, "cgnat": cg,
            "reachable_from_outside": (cg is False)}
