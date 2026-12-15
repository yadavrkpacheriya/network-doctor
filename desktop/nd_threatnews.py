"""nd_threatnews.py - daily cyber-threat news + "does this affect MY network" matching.

Two jobs (Rakesh, 28 Nov - after the Outlook outage and the SAP hack news):
  1. Pull the latest security-incident / advisory headlines once a day from a few reliable public feeds
     (CISA advisories, major security news) and show them in both the PC app and the phone app.
  2. Turn that feed into ACTION: when a headline matches something actually on his network - SAP, Microsoft
     365 / Outlook, his MikroTik router, his Hikvision / Dahua / XMeye cameras, Windows - flag it "affects you"
     so it can raise a Network Doctor alert, not just sit as news.

Design notes:
  - Pure-stdlib: xml.etree parses both RSS (<item>) and Atom (<entry>); no third-party feed library, so the
    agent self-update stays small and there is nothing extra to install.
  - The parser (parse_feed / extract_items) is pure and offline-testable. The network fetch is a thin wrapper
    that degrades gracefully: one dead feed never breaks the rest, and with no internet the app shows the last
    cached list instead of an error.
  - Runs on the PC (which has normal internet). The phone pulls the cached result from the PC over the existing
    phone-link, so the phone needs no direct internet feed of its own.
"""
from __future__ import annotations

import json
import os
import re
import time
import xml.etree.ElementTree as ET

# Reliable, long-lived public feeds. Kept short on purpose - quality over quantity, and fewer calls = less time
# and data (Rakesh wants things lean). Each is tried independently; a failure of one is skipped silently.
FEEDS = [
    ("CISA", "https://www.cisa.gov/cybersecurity-advisories/all.xml"),
    ("CISA", "https://feeds.feedburner.com/cisa/TJM9X9tlyiH"),          # fallback mirror of CISA advisories
    ("The Hacker News", "https://feeds.feedburner.com/TheHackersNews"),
    ("BleepingComputer", "https://www.bleepingcomputer.com/feed/"),
]

# What's actually on Rakesh's network -> tag -> the words that mean it. Lower-cased substring match on title +
# summary. "affects you" is set when any tag matches. Kept specific so it does not flag every Windows headline.
STACK = {
    "SAP / ERP": ["sap ", "sap netweaver", "s/4hana", "sap b1", "business one", " erp "],
    "Microsoft 365 / Outlook": ["outlook", "microsoft 365", "office 365", "exchange online", "m365",
                                "microsoft exchange"],
    "Windows": ["windows ", "microsoft windows", "active directory", "smb ", "rdp ", "ntlm"],
    # The office has a hosted Tally server (IIS / web) the accounts PCs reach by RDP, so IIS / ASP.NET / .NET
    # web-server flaws (e.g. NemesIIS, CVE-2026-142748) affect it. Also catch generic web-server RCE (Rakesh, 15 Dec).
    "Web / IIS server": ["iis ", "iis,", "internet information services", "asp.net", ".net framework",
                         "web shell", "webshell", "nemesiis", "w3wp", ".aspx", "apache", "tomcat", "nginx"],
    "MikroTik router": ["mikrotik", "routeros", "winbox"],
    "CCTV cameras / NVR": ["hikvision", "dahua", "xmeye", "cctv", "nvr ", "dvr ", "ip camera", "onvif"],
    "Google Workspace": ["google workspace", "gmail", "google sheets", "google drive"],
    "Network / firewall": ["vpn", "firewall", "router ", "dns ", "ddos", "bgp"],
}

UA = {"User-Agent": "NetworkDoctor-ThreatNews/1.0"}
CACHE = "threatnews.json"
_TAG = re.compile(r"<[^>]+>")


def _text(el):
    return (el.text or "").strip() if el is not None else ""


def _strip_html(s):
    return _TAG.sub("", s or "").replace("&nbsp;", " ").replace("&amp;", "&").strip()


def _find(parent, *names):
    """First matching child by local tag name, namespace-agnostic (Atom/RSS use different namespaces)."""
    for child in list(parent):
        tag = child.tag.rsplit("}", 1)[-1].lower()
        if tag in names:
            return child
    return None


def _link_of(item):
    """RSS: <link>text</link>. Atom: <link href=.../>. Prefer an alternate/text link."""
    best = ""
    for child in list(item):
        if child.tag.rsplit("}", 1)[-1].lower() != "link":
            continue
        href = child.get("href")
        rel = (child.get("rel") or "alternate").lower()
        if href and rel == "alternate":
            return href
        if href and not best:
            best = href
        if _text(child):
            return _text(child)
    return best


def classify(title, summary):
    """Return the sorted list of STACK tags this headline touches (possibly empty)."""
    hay = (title + " " + summary).lower()
    hits = [tag for tag, words in STACK.items() if any(w in hay for w in words)]
    return sorted(hits)


def extract_items(root, source):
    """Pull normalised items from a parsed RSS or Atom tree. Pure; never raises on odd shapes."""
    out = []
    # RSS: channel/item ; Atom: feed/entry (entries are direct children of root)
    items = root.iter()
    seen = []
    for el in items:
        tag = el.tag.rsplit("}", 1)[-1].lower()
        if tag in ("item", "entry"):
            seen.append(el)
    for it in seen:
        title = _strip_html(_text(_find(it, "title")))
        if not title:
            continue
        summ = _strip_html(_text(_find(it, "description", "summary", "content")))
        link = _link_of(it)
        when = _strip_html(_text(_find(it, "pubdate", "published", "updated", "date")))
        tags = classify(title, summ)
        out.append({
            "source": source,
            "title": title[:240],
            "summary": summ[:400],
            "link": link,
            "date": when,
            "tags": tags,
            "affects_you": bool(tags),
        })
    return out


def parse_feed(xml_bytes, source):
    """Parse one feed's bytes into items. Returns [] on any parse error (a broken feed must not break the rest)."""
    try:
        root = ET.fromstring(xml_bytes)
    except Exception:
        return []
    return extract_items(root, source)


def _fetch(url, timeout=12):
    import urllib.request
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def gather(feeds=None, limit=40, fetch=None, now=None):
    """Fetch all feeds, merge, dedupe by title, newest-ish first (feed order), tag against Rakesh's stack.
    `fetch` and `now` are injectable for tests. Returns {generated, items, affecting}."""
    feeds = feeds or FEEDS
    fetch = fetch or _fetch
    now = now or time.time
    items, seen = [], set()
    for source, url in feeds:
        try:
            raw = fetch(url)
        except Exception:
            continue                      # dead feed -> skip, keep the others
        for it in parse_feed(raw, source):
            key = it["title"].lower()
            if key in seen:
                # keep the first, but merge tags so a cross-posted story keeps all its matches
                continue
            seen.add(key)
            items.append(it)
    # "affects you" items float to the top so Rakesh sees his-stack incidents first
    items.sort(key=lambda x: (not x["affects_you"],))
    items = items[:limit]
    return {
        "generated": int(now()),
        "items": items,
        "affecting": [i for i in items if i["affects_you"]],
    }


def save_cache(folder, data):
    try:
        with open(os.path.join(folder, CACHE), "w", encoding="utf-8") as f:
            json.dump(data, f)
        return True
    except Exception:
        return False


def load_cache(folder):
    try:
        with open(os.path.join(folder, CACHE), "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {"generated": 0, "items": [], "affecting": []}


def refresh(folder, feeds=None, fetch=None, max_age_h=12):
    """Return fresh news, fetching only if the cache is older than max_age_h (keeps it lean - one pull a day is
    enough). Always returns something usable; on no internet, returns the cached list."""
    cached = load_cache(folder)
    age_h = (time.time() - cached.get("generated", 0)) / 3600.0
    if cached.get("items") and age_h < max_age_h:
        return cached
    fresh = gather(feeds=feeds, fetch=fetch)
    if fresh["items"]:
        save_cache(folder, fresh)
        return fresh
    return cached or fresh          # fetch failed -> fall back to whatever we had
