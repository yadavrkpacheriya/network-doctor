# -*- coding: utf-8 -*-
"""
Network Doctor - website firewall (nd_dnsfilter)
=========================================================
A small DNS server that runs on this PC and blocks websites for every device that
uses it: ads and trackers, adult sites, gambling, social media, or your own list.
Point the router's DHCP "DNS server" at this PC (or set it on single devices) and
every phone, PC and TV on the network is filtered, with no software on them.

Blocked names get the answer 0.0.0.0, so the page simply does not open. Everything
else is passed to the normal DNS server. Safe search makes Google, Bing, YouTube and
DuckDuckGo hide adult results. Plain Python, no extra packages.
"""

import collections
import concurrent.futures as cf
import os
import queue
import random
import re
import select
import socket
import struct
import threading
import time
import urllib.request

import nd_core as core
import nd_net as NT

LIST_DIR = os.path.join(core.DATA_DIR, "blocklists")
SETTINGS = os.path.join(core.DATA_DIR, "website_firewall.json")
_HOSTS = "https://raw.githubusercontent.com/StevenBlack/hosts/master/"
CATEGORIES = {  # key: (label, list URL, a few names so the category works before the list is downloaded)
    "ads": ("Ads and trackers", _HOSTS + "hosts",
            ["doubleclick.net", "googlesyndication.com", "googleadservices.com", "adservice.google.com",
             "ads.yahoo.com", "adnxs.com", "taboola.com", "outbrain.com", "scorecardresearch.com", "criteo.com"]),
    "adult": ("Adult websites", _HOSTS + "alternates/porn-only/hosts",
              ["pornhub.com", "xvideos.com", "xnxx.com", "xhamster.com", "redtube.com", "youporn.com",
               "onlyfans.com", "chaturbate.com", "stripchat.com", "spankbang.com"]),
    "gambling": ("Gambling and betting", _HOSTS + "alternates/gambling-only/hosts",
                 ["bet365.com", "betway.com", "1xbet.com", "dream11.com", "pokerstars.com", "williamhill.com",
                  "888casino.com", "stake.com", "parimatch.com", "mpl.live"]),
    "social": ("Social media", _HOSTS + "alternates/social-only/hosts",
               ["facebook.com", "fbcdn.net", "instagram.com", "cdninstagram.com", "tiktok.com", "tiktokcdn.com",
                "twitter.com", "x.com", "snapchat.com", "reddit.com", "pinterest.com", "linkedin.com"]),
    "video": ("Video streaming (YouTube, Netflix...)", "",
              ["youtube.com", "googlevideo.com", "ytimg.com", "youtu.be", "netflix.com", "nflxvideo.net",
               "primevideo.com", "hotstar.com", "jiocinema.com", "twitch.tv", "sonyliv.com", "zee5.com"]),
    "torrent": ("Torrent and piracy sites", "",
                ["thepiratebay.org", "1337x.to", "1377x.to", "yts.mx", "yts.am", "rarbg.to", "torrentz2.eu",
                 "limetorrents.lol", "torlock.com", "torrentgalaxy.to", "eztv.re", "nyaa.si", "kickasstorrents.to",
                 "magnetdl.com", "tamilrockers.ws", "tamilblasters.com", "movierulz.com", "filmyzilla.com",
                 "filmywap.com", "9xmovies.com", "vegamovies.com", "katmoviehd.com", "ibomma.com", "isaimini.com",
                 "fitgirl-repacks.site", "igg-games.com", "utorrent.com", "bittorrent.com", "qbittorrent.org"]),
    "games": ("Online games", "",
              ["roblox.com", "epicgames.com", "fortnite.com", "steampowered.com", "steamcommunity.com",
               "pubg.com", "battle.net", "ea.com", "minecraft.net", "garena.com", "freefiremobile.com"]),
}
SAFE_SEARCH = {  # name -> the provider's own "safe" address
    "www.google.com": "forcesafesearch.google.com", "google.com": "forcesafesearch.google.com",
    "www.google.co.in": "forcesafesearch.google.com", "google.co.in": "forcesafesearch.google.com",
    "www.bing.com": "strict.bing.com", "bing.com": "strict.bing.com",
    "www.youtube.com": "restrictmoderate.youtube.com", "m.youtube.com": "restrictmoderate.youtube.com",
    "youtube.com": "restrictmoderate.youtube.com", "youtubei.googleapis.com": "restrictmoderate.youtube.com",
    "duckduckgo.com": "safe.duckduckgo.com", "www.duckduckgo.com": "safe.duckduckgo.com",
}
A, AAAA = 1, 28


# ==========================================================================
# lists
# ==========================================================================
_NAME = re.compile(r"^[a-z0-9_.-]+\.[a-z0-9-]+$")


def parse_list(text):
    """Domains from a hosts file ("0.0.0.0 name") or a plain list (one name per line, # comments)."""
    out = set()
    for line in text.splitlines():
        line = line.split("#", 1)[0].strip().lower()
        if not line:
            continue
        parts = line.split()
        name = parts[1] if len(parts) >= 2 and re.match(r"^[0-9.:]+$", parts[0]) else parts[0]
        name = name.strip(".")
        if name.startswith("*."):
            name = name[2:]
        if _NAME.match(name) and name not in ("localhost", "localhost.localdomain", "local", "broadcasthost"):
            out.add(name)
    return out


def load_category(key, download=True, max_age=7 * 86400, fetch=None):
    """Names for one category: the cached list (downloaded weekly) plus the built-in names."""
    label, url, seed = CATEGORIES[key]
    names = set(seed)
    path = os.path.join(LIST_DIR, key + ".txt")
    fresh = os.path.exists(path) and time.time() - os.path.getmtime(path) < max_age
    if url and download and not fresh:
        try:
            text = (fetch or _fetch)(url)
            got = parse_list(text)
            if len(got) > 20:
                os.makedirs(LIST_DIR, exist_ok=True)
                with open(path, "w", encoding="utf-8") as f:
                    f.write("\n".join(sorted(got)))
        except Exception:
            pass  # offline: keep the old copy / the built-in names
    try:
        with open(path, encoding="utf-8") as f:
            names |= parse_list(f.read())
    except OSError:
        pass
    return names


def _fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": "NetworkDoctor"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def matches(name, names):
    """True when name or any parent domain is in names (blocking facebook.com blocks m.facebook.com too)."""
    p = name.lower().strip(".").split(".")
    return any(".".join(p[i:]) in names for i in range(len(p) - 1))


# ==========================================================================
# DNS messages
# ==========================================================================
def parse_query(msg):
    """(id, flags, name, qtype, end of question) of a DNS query; raises ValueError on garbage."""
    if len(msg) < 17:
        raise ValueError("short")
    qid, flags, qd = struct.unpack("!HHH", msg[:6])
    if flags & 0x8000 or qd != 1:
        raise ValueError("not a single query")
    name, off = NT._read_name(msg, 12)
    qtype, _ = struct.unpack("!HH", msg[off:off + 4])
    return qid, flags, name, qtype, off + 4


def answer(query, qtype, end, ips=(), rcode=0):
    """A reply to query with A / AAAA records for ips (TTL 60 s)."""
    qid, flags = struct.unpack("!HH", query[:4])
    recs = b""
    n = 0
    for ip in ips:
        if qtype == A and ":" not in ip:
            rdata = socket.inet_aton(ip)
        elif qtype == AAAA and ":" in ip:
            rdata = socket.inet_pton(socket.AF_INET6, ip)
        else:
            continue
        recs += b"\xc0\x0c" + struct.pack("!HHIH", qtype, 1, 60, len(rdata)) + rdata
        n += 1
    hdr = struct.pack("!HHHHHH", qid, 0x8180 | (flags & 0x0100) | rcode, 1, n, 0, 0)
    return hdr + query[12:end] + recs


def blocked_reply(query, qtype, end):
    return answer(query, qtype, end, ["0.0.0.0", "::"])


# ==========================================================================
# the server
# ==========================================================================
def answer_ips(msg):
    """IPv4 addresses in the answer section of a DNS reply."""
    try:
        qd, an = struct.unpack("!HH", msg[4:8])
        off = 12
        for _ in range(qd):
            off = _skip(msg, off) + 4
        out = []
        for _ in range(an):
            off = _skip(msg, off)
            typ, _c, _t, ln = struct.unpack("!HHIH", msg[off:off + 10])
            off += 10
            if typ == 1 and ln == 4:
                out.append(socket.inet_ntoa(msg[off:off + 4]))
            off += ln
        return out
    except (struct.error, IndexError, OSError):
        return []


def _skip(msg, off):
    while True:
        ln = msg[off]
        if ln == 0:
            return off + 1
        if ln & 0xC0 == 0xC0:
            return off + 2
        off += ln + 1


# --------------------------------------------------------------------------------------------------------------
# Why "DNS is making internet slow for all" (Rakesh, 14 Dec), and what this server now does about it:
#  * The router's DHCP hands every office PC "IT PC first, 8.8.8.8 second". Windows asks the FIRST server, waits a
#    full second for it, and only then tries the second - so whenever this server is slow or silent, every new name
#    on every PC costs at least a second.
#  * On Windows a UDP socket reports an earlier "port unreachable" (a client that already gave up) as an error on
#    the NEXT recvfrom (WSAECONNRESET). The old receive loop treated any error as "socket closed" and returned:
#    the office's DNS server silently stopped answering while the app still showed it "on".
#  * Nothing was cached, so every look-up from every device went to the internet again.
#  * Upstream servers were tried one after another with 2 s each (up to 8 s for one name), and a failed name got
#    no answer at all, so clients waited for their own timeout instead of moving on.
#  * The usage-history callback ran on the same worker threads; when the usage store was busy (an import, a save)
#    the workers piled up behind it and new questions queued.
# Now: answers come from a TTL cache, upstreams are raced (the next one is asked 0.25 s later, the first good
# answer wins) and remembered when they fail, a failure is answered at once (stale cached answer if we have one,
# otherwise SERVFAIL so the client moves to its backup server immediately), the callback runs on its own thread,
# the receive loop never dies on a client's error, TCP is answered too, and Windows is asked not to send this PC
# to sleep while it is the office's DNS server (released when the filter stops).
SERVFAIL = 2
CACHE_MAX = 20000          # answers kept (a few MB at most)
MIN_TTL, MAX_TTL = 5, 3600
NEG_TTL = 60               # "no such name" / "no address" answers
STALE_FOR = 6 * 3600       # an expired answer may still be served this long when every upstream fails
UP_TIMEOUT = 2.5           # whole budget for one upstream look-up
UP_STAGGER = 0.25          # ask the next upstream if the first has not answered within this
BAD_FOR = 60               # an upstream that stopped answering goes to the back of the line this long

FW_RULE = "Network Doctor DNS (website firewall)"


def _rr_ttls(msg):
    """[(offset of the TTL field, ttl)] for every record of a DNS message except EDNS OPT; raises on garbage."""
    qd, an, ns, ar = struct.unpack("!HHHH", msg[4:12])
    off = 12
    for _ in range(qd):
        off = _skip(msg, off) + 4
    out = []
    for _ in range(an + ns + ar):
        off = _skip(msg, off)
        typ, _c, ttl, ln = struct.unpack("!HHIH", msg[off:off + 10])
        if typ != 41:
            out.append((off + 4, ttl))
        off += 10 + ln
    if off > len(msg):
        raise ValueError("short")
    return out


def cache_ttl(msg):
    """How long a reply may be cached, or 0 when it must not be (server failure, truncated, garbage)."""
    try:
        flags, an = struct.unpack("!H", msg[2:4])[0], struct.unpack("!H", msg[6:8])[0]
        ttls = [t for _o, t in _rr_ttls(msg)]
    except (struct.error, IndexError, ValueError):
        return 0
    rcode = flags & 0xF
    if flags & 0x0200 or rcode not in (0, 3):        # truncated, or SERVFAIL / REFUSED / ...
        return 0
    if rcode == 3 or not an:                           # no such name / no record of this type
        return max(MIN_TTL, min([NEG_TTL] + ttls))
    return max(MIN_TTL, min([MAX_TTL] + ttls))


def servfail(query, qtype, end):
    """'Server failure' - tells the client at once to try its next DNS server instead of waiting."""
    return answer(query, qtype, end, (), rcode=SERVFAIL)


def _addr(server):
    return server if isinstance(server, tuple) else (str(server), 53)


def _same_question(reply, query, end):
    return len(reply) >= end and reply[4:6] == b"\x00\x01" and reply[12:end].lower() == query[12:end].lower()


def _recv_exact(s, n):
    b = b""
    while len(b) < n:
        c = s.recv(n - len(b))
        if not c:
            raise OSError("closed")
        b += c
    return b


def firewall_commands():
    """(apply, undo) netsh commands that let the office reach this PC's DNS server (UDP+TCP 53, local subnet
    only). Without such a rule Windows Firewall can silently drop other PCs' questions, so each of them waits a
    second and falls back - the classic 'everything is slow' symptom. Removed again when the filter stops."""
    rm = ["netsh", "advfirewall", "firewall", "delete", "rule", f"name={FW_RULE}"]
    add = [["netsh", "advfirewall", "firewall", "add", "rule", f"name={FW_RULE}", "dir=in", "action=allow",
            f"protocol={p}", "localport=53", "remoteip=localsubnet"] for p in ("UDP", "TCP")]
    return [rm] + add, [rm]


def _netsh(cmds, run=None):
    if os.name != "nt" and run is None:
        return False
    import subprocess
    kw = dict(capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10)
    if os.name == "nt":
        kw["creationflags"] = 0x08000000
    ok = True
    for c in cmds:
        try:
            (run or subprocess.run)(c, **kw)
        except Exception:  # noqa: BLE001 - best effort; no admin rights just means no rule
            ok = False
    return ok


def open_firewall(run=None):
    return _netsh(firewall_commands()[0], run)


def close_firewall(run=None):
    return _netsh(firewall_commands()[1], run)


class DnsFilter:
    def __init__(self, upstream=None, blocked=(), allowed=(), safe_search=False, host="0.0.0.0", port=53,
                 keep_awake=True):
        # Build the set of addresses that ARE this PC, so we never forward a query to ourselves. This is the bug
        # behind "DNS request timed out, Server 192.168.0.20" (Rakesh, 9 Dec): once the router's DHCP DNS points
        # clients (and this PC) at the app's own IP, system_dns_servers() reports that same IP as an "upstream".
        explicit = [u for u in (upstream or []) if u]
        if explicit:
            # The caller named the upstream on purpose (incl. the tests' local mock) - trust it as given.
            self.upstream = explicit
        else:
            # Auto-discovered upstream: exclude every address that is this PC - the bind host AND all local LAN
            # IPs - then always append the public resolvers so names still resolve even if every discovered
            # server was 'self'.
            self_ips = {host, "0.0.0.0", "127.0.0.1", "::1", "localhost"}
            try:
                import nd_poecheck as _PC
                self_ips.update(_PC.local_ipv4s() or [])
            except Exception:  # noqa: BLE001
                pass
            ups = []
            for d in [d for d in NT.system_dns_servers() if str(d) not in self_ips] + ["1.1.1.1", "8.8.8.8"]:
                if d not in ups:
                    ups.append(d)
            self.upstream = ups
        self.blocked, self.allowed = set(blocked), set(allowed)
        self.safe_search = safe_search
        self.addr = (host, port)
        self.sock = None
        self.tsock = None
        self.keep_awake = keep_awake
        self.timeout, self.stagger = UP_TIMEOUT, UP_STAGGER
        self.pool = cf.ThreadPoolExecutor(64)
        self.lock = threading.Lock()
        self.queries = self.blocks = 0
        self.cache_hits = self.stale_served = self.failed = self.recv_errors = self.notes_dropped = 0
        self.by_client = collections.Counter()
        self.blocked_by_client = collections.Counter()
        self.top_blocked = collections.Counter()
        self.recent = collections.deque(maxlen=300)  # (time, client, name, "blocked" / "safe" / "ok")
        self.cache = collections.OrderedDict()     # key -> (stored at, ttl, reply, question end)
        self.cache_lock = threading.Lock()
        self._health = {}                          # (host, port) -> {"bad_until": t, "ms": average answer time}
        self._ms = collections.deque(maxlen=500)   # recent upstream answer times
        self._safe_ips = {}
        self._notes = queue.Queue(maxsize=10000)
        self._tcp_slots = threading.BoundedSemaphore(16)
        self.on_answer = None  # on_answer(client_ip, name, [ipv4...]) after each allowed look-up (usage history)

    # ------------------------------------------------------------------ start / stop
    def start(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(self.addr)
        self.sock.settimeout(1.0)                  # so the loop notices stop() on every OS
        self.addr = self.sock.getsockname()
        threading.Thread(target=self._serve, args=(self.sock,), daemon=True, name="nd-dns-udp").start()
        threading.Thread(target=self._notify_loop, daemon=True, name="nd-dns-notes").start()
        try:  # TCP: clients retry here when an answer is too big for UDP. Best effort - UDP is what matters.
            t = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            if os.name != "nt":
                t.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            t.bind(self.addr)
            t.listen(32)
            t.settimeout(1.0)
            self.tsock = t
            threading.Thread(target=self._serve_tcp, args=(t,), daemon=True, name="nd-dns-tcp").start()
        except OSError:
            self.tsock = None
        return self

    def stop(self):
        for attr in ("sock", "tsock"):
            s = getattr(self, attr)
            setattr(self, attr, None)
            if s:
                try:
                    s.close()
                except OSError:
                    pass
        try:
            self._notes.put_nowait(None)
        except queue.Full:
            pass
        self.pool.shutdown(wait=False)

    def alive(self):
        return self.sock is not None

    def _awake(self, on):
        """Windows: don't let this PC fall asleep while the office asks it for names (lifted on stop/exit)."""
        if not self.keep_awake or os.name != "nt":
            return
        try:
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)
        except Exception:  # noqa: BLE001
            pass

    # ------------------------------------------------------------------ serving
    def _serve(self, sock):
        self._awake(True)
        try:
            while self.sock is sock:
                try:
                    data, client = sock.recvfrom(4096)
                except socket.timeout:
                    continue
                except OSError:
                    if self.sock is not sock:
                        return
                    # Windows WSAECONNRESET from an earlier reply to a client that already left: NOT fatal.
                    self.recv_errors += 1
                    time.sleep(0.005)
                    continue
                try:
                    self.pool.submit(self._udp, data, client)
                except RuntimeError:  # pool shut down
                    return
        finally:
            self._awake(False)

    def _udp(self, data, client):
        reply = self.resolve(data, client[0])
        s = self.sock
        if reply and s:
            try:
                s.sendto(reply, client)
            except OSError:
                pass

    def _serve_tcp(self, ls):
        while self.tsock is ls:
            try:
                c, addr = ls.accept()
            except socket.timeout:
                continue
            except OSError:
                if self.tsock is not ls:
                    return
                time.sleep(0.05)
                continue
            if not self._tcp_slots.acquire(blocking=False):
                c.close()
                continue
            threading.Thread(target=self._tcp_client, args=(c, addr), daemon=True).start()

    def _tcp_client(self, c, addr):
        try:
            c.settimeout(5)
            for _ in range(50):
                ln = struct.unpack("!H", _recv_exact(c, 2))[0]
                reply = self.resolve(_recv_exact(c, ln), addr[0], tcp=True)
                if not reply:
                    return
                c.sendall(struct.pack("!H", len(reply)) + reply)
        except (OSError, struct.error):
            pass
        finally:
            self._tcp_slots.release()
            try:
                c.close()
            except OSError:
                pass

    def _notify_loop(self):
        while True:
            item = self._notes.get()
            if item is None:
                return
            cb = self.on_answer
            if cb:
                try:
                    cb(*item)
                except Exception:  # noqa: BLE001
                    pass

    def decide(self, name):
        """"ok", "blocked" or "safe" (answered with the safe-search address)."""
        n = name.lower().strip(".")
        if matches(n, self.allowed):
            return "ok"
        if self.safe_search and n in SAFE_SEARCH:
            return "safe"
        return "blocked" if matches(n, self.blocked) else "ok"

    def resolve(self, data, ip="", tcp=False):
        """The reply for one DNS question from client ip (or None for garbage). Never blocks on usage history."""
        try:
            qid, flags, name, qtype, end = parse_query(data)
        except (ValueError, struct.error, IndexError):
            return None
        what = self.decide(name)
        with self.lock:
            self.queries += 1
            self.by_client[ip] += 1
            if what == "blocked":
                self.blocks += 1
                self.blocked_by_client[ip] += 1
                self.top_blocked[name.lower()] += 1
            self.recent.append((time.time(), ip, name.lower(), what))
        reply = None
        if what == "blocked":
            reply = blocked_reply(data, qtype, end)
        elif what == "safe" and qtype in (A, AAAA):
            ips = self._safe(SAFE_SEARCH[name.lower().strip(".")], qtype)
            if ips:
                reply = answer(data, qtype, end, ips)
        if reply is None:  # allowed, or the safe address could not be found (better unfiltered search than none)
            reply = self.lookup(data, name, qtype, end, tcp)
        if self.on_answer and what == "ok":
            try:
                self._notes.put_nowait((ip, name, answer_ips(reply) if reply else []))
            except queue.Full:
                self.notes_dropped += 1
        return reply

    # kept for callers of the old name
    def _handle(self, data, client):
        self._udp(data, client)

    # ------------------------------------------------------------------ cache
    def _key(self, data, name, qtype, end, tcp):
        qclass = struct.unpack("!H", data[end - 2:end])[0]
        edns = struct.unpack("!H", data[10:12])[0] > 0
        cd = bool(struct.unpack("!H", data[2:4])[0] & 0x0010)
        return (name.lower().strip("."), qtype, qclass, edns, cd, tcp)

    def _from_cache(self, entry, data, end, now, stale=False):
        t0, ttl, body, qend = entry
        if qend != end:
            return None
        b = bytearray(body)
        b[0:2] = data[0:2]                         # the client's own id
        b[12:end] = data[12:end]                   # and its question exactly as written (0x20 letter case)
        fl = struct.unpack("!H", b[2:4])[0]
        struct.pack_into("!H", b, 2, (fl & ~0x0100) | (struct.unpack("!H", data[2:4])[0] & 0x0100))
        age = int(now - t0)
        try:
            for off, t in _rr_ttls(body):
                struct.pack_into("!I", b, off, 30 if stale else max(0, t - age))
        except (struct.error, ValueError, IndexError):
            return None
        return bytes(b)

    def _cache_get(self, key):
        with self.cache_lock:
            e = self.cache.get(key)
            if e:
                self.cache.move_to_end(key)
            return e

    def _cache_put(self, key, reply, end, now):
        ttl = cache_ttl(reply)
        if not ttl:
            return
        with self.cache_lock:
            self.cache[key] = (now, ttl, reply, end)
            self.cache.move_to_end(key)
            while len(self.cache) > CACHE_MAX:
                self.cache.popitem(last=False)

    def lookup(self, data, name, qtype, end, tcp=False):
        """Cached answer, else the fastest upstream, else a stale answer, else SERVFAIL - never silence."""
        now = time.time()
        try:
            key = self._key(data, name, qtype, end, tcp)
        except struct.error:
            key = None
        e = self._cache_get(key) if key else None
        if e and now - e[0] < e[1]:
            r = self._from_cache(e, data, end, now)
            if r:
                with self.lock:
                    self.cache_hits += 1
                return r
        reply = self.forward(data)               # UDP, raced (fast) - also for a client that asked over TCP
        if tcp and reply and reply[2] & 0x02:      # too big for UDP: that client needs the full answer
            reply = self.forward_tcp(data)
        bad = None
        if reply and _same_question(reply, data, end):
            if reply[3] & 0xF not in (2, 5):           # a real answer (incl. "no such name")
                if key:
                    self._cache_put(key, reply, end, time.time())
                return reply
            bad = reply                                 # the upstreams' own SERVFAIL: prefer a stale answer
        if e and now - e[0] < e[1] + STALE_FOR:
            r = self._from_cache(e, data, end, now, stale=True)
            if r:
                with self.lock:
                    self.stale_served += 1
                return r
        with self.lock:
            self.failed += 1
        return bad or servfail(data, qtype, end)

    # ------------------------------------------------------------------ upstream
    def _ordered(self):
        now = time.time()
        ups = [_addr(u) for u in self.upstream]
        return sorted(ups, key=lambda a: (self._health.get(a, {}).get("bad_until", 0) > now, ups.index(a)))

    def _good(self, server, ms):
        h = self._health.setdefault(server, {})
        h["bad_until"] = 0
        h["ms"] = ms if "ms" not in h else h["ms"] * 0.8 + ms * 0.2
        self._ms.append(ms)

    def _bad(self, server):
        self._health.setdefault(server, {})["bad_until"] = time.time() + BAD_FOR

    def forward(self, data, timeout=None):
        """Ask the upstreams over UDP: the first now, the next one UP_STAGGER later if no answer yet, and so on;
        the first valid answer wins. Returns the reply (with the client's id) or None."""
        servers = self._ordered()
        if not servers or len(data) < 12:
            return None
        qid = random.randint(0, 0xFFFF)
        pkt = struct.pack("!H", qid) + data[2:]
        t0 = time.time()
        deadline = t0 + (timeout or self.timeout)
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        asked = {}
        try:
            s.setblocking(False)
            i, next_send = 0, t0
            while True:
                now = time.time()
                if now >= deadline:
                    break
                if i < len(servers) and now >= next_send:
                    srv = servers[i]
                    i += 1
                    try:
                        s.sendto(pkt, srv)
                        asked[srv] = now
                        next_send = now + self.stagger
                    except OSError:
                        self._bad(srv)
                        next_send = now          # unreachable: ask the next one straight away
                    continue
                until = deadline if i >= len(servers) else min(deadline, next_send)
                try:
                    ready, _, _ = select.select([s], [], [], max(0.0, until - now))
                except (OSError, ValueError):
                    break
                if not ready:
                    continue
                try:
                    reply, src = s.recvfrom(4096)
                except OSError:   # Windows: ICMP 'port unreachable' from a dead upstream
                    continue
                src = (src[0], src[1])
                if src not in asked or len(reply) < 12 or reply[:2] != pkt[:2] or not reply[2] & 0x80:
                    continue
                rcode = reply[3] & 0xF
                if rcode in (2, 5) and i < len(servers):   # that server failed: let another one try
                    self._bad(src)
                    next_send = time.time()
                    continue
                self._good(src, (time.time() - asked[src]) * 1000)
                for srv, t in asked.items():          # asked earlier and still silent: back of the line
                    if srv != src and t < asked[src]:
                        self._bad(srv)
                return data[:2] + reply[2:]
        finally:
            s.close()
        for srv in asked:
            self._bad(srv)
        return None

    def forward_tcp(self, data, timeout=2.0):
        qid = random.randint(0, 0xFFFF)
        pkt = struct.pack("!H", qid) + data[2:]
        for srv in self._ordered():
            t0 = time.time()
            try:
                with socket.create_connection(srv, timeout=timeout) as c:
                    c.settimeout(timeout)
                    c.sendall(struct.pack("!H", len(pkt)) + pkt)
                    ln = struct.unpack("!H", _recv_exact(c, 2))[0]
                    reply = _recv_exact(c, ln)
                if reply[:2] == pkt[:2]:
                    self._good(srv, (time.time() - t0) * 1000)
                    return data[:2] + reply[2:]
            except (OSError, struct.error):
                self._bad(srv)
        return None

    def _safe(self, target, qtype):
        key = (target, qtype)
        hit = self._safe_ips.get(key)
        if hit and time.time() - hit[0] < 3600:
            return hit[1]
        ips = []
        try:
            _, q = NT.build_query(target, qtype)
            _, _, name, qt, end = parse_query(q)
            r = self.lookup(q, name, qt, end)
            res = NT.parse_response(r) if r else {"records": []}
            ips = [x["data"] for x in res.get("records", [])
                   if x["section"] == "answer" and x["type"] in ("A", "AAAA")]
        except Exception:  # noqa: BLE001
            ips = []
        if not ips:
            return hit[1] if hit else []
        self._safe_ips[key] = (time.time(), ips)
        return ips

    def snapshot(self):
        with self.lock:
            ms = sorted(self._ms)
            return {"queries": self.queries, "blocked": self.blocks, "clients": dict(self.by_client),
                    "blocked_clients": dict(self.blocked_by_client), "top": self.top_blocked.most_common(15),
                    "recent": list(self.recent), "cache_hits": self.cache_hits, "cached": len(self.cache),
                    "stale": self.stale_served, "failed": self.failed, "recv_errors": self.recv_errors,
                    "upstream_ms": round(ms[len(ms) // 2], 1) if ms else None,
                    "tcp": self.tsock is not None}
