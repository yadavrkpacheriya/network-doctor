# -*- coding: utf-8 -*-
"""'dns is making internet slow for all' (Rakesh, 14 Dec): the website firewall's DNS server must answer fast,
from a cache, in parallel, with a quick fallback when an upstream is dead, and never go silent; the router
commands the app pushes must not pile up DNS logging or break look-ups. Run from desktop/:
python3 -m unittest discover -s tests"""

import os
import socket
import struct
import sys
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_dnsfilter as F  # noqa: E402
import nd_net as NT  # noqa: E402
import nd_tools as T  # noqa: E402


def _ttl_answer(query, qtype, end, ip, ttl):
    rep = bytearray(F.answer(query, qtype, end, [ip]))
    struct.pack_into("!I", rep, end + 6, ttl)   # the one record: name ptr(2) type(2) class(2) -> ttl
    return bytes(rep)


class Upstream:
    """A fake internet DNS server: answers A questions with 93.184.216.34 after `delay` seconds, each question
    on its own thread (like a real server). silent=True never answers."""

    def __init__(self, delay=0.0, silent=False, ttl=300, rcode=0):
        self.delay, self.silent, self.ttl, self.rcode = delay, silent, ttl, rcode
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.addr = self.sock.getsockname()
        self.asked = []
        threading.Thread(target=self._serve, daemon=True).start()

    def _serve(self):
        while True:
            try:
                data, client = self.sock.recvfrom(4096)
            except OSError:
                return
            self.asked.append(F.parse_query(data)[2])
            if not self.silent:
                threading.Thread(target=self._reply, args=(data, client), daemon=True).start()

    def _reply(self, data, client):
        time.sleep(self.delay)
        _, _, _name, qtype, end = F.parse_query(data)
        rep = (F.answer(data, qtype, end, (), rcode=self.rcode) if self.rcode
               else _ttl_answer(data, qtype, end, "93.184.216.34", self.ttl))
        try:
            self.sock.sendto(rep, client)
        except OSError:
            pass

    def close(self):
        self.sock.close()


def raw_ask(addr, name, qid=4242, timeout=3):
    _, q = NT.build_query(name, 1, qid=qid)
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    s.settimeout(timeout)
    try:
        s.sendto(q, addr)
        return s.recvfrom(4096)[0]
    finally:
        s.close()


def ips(reply):
    return [x["data"] for x in NT.parse_response(reply)["records"] if x["section"] == "answer"]


class Base(unittest.TestCase):
    ups = ()

    def make(self, *ups, timeout=None):
        self.ups = ups
        f = F.DnsFilter([u.addr for u in ups], host="127.0.0.1", port=0, keep_awake=False)
        if timeout:
            f.timeout = timeout
        self.f = f.start()
        return self.f

    def tearDown(self):
        if getattr(self, "f", None):
            self.f.stop()
        for u in self.ups:
            u.close()


class Concurrent(Base):
    def test_slow_upstream_does_not_queue_other_lookups(self):
        f = self.make(Upstream(delay=0.4))
        out, t0 = {}, time.time()

        def one(i):
            out[i] = ips(raw_ask(f.addr, f"site{i}.example", qid=i + 1))
        th = [threading.Thread(target=one, args=(i,)) for i in range(25)]
        [t.start() for t in th]
        [t.join() for t in th]
        self.assertLess(time.time() - t0, 2.0)            # in parallel, not 25 x 0.4 s
        self.assertEqual(len([v for v in out.values() if v == ["93.184.216.34"]]), 25)

    def test_slow_usage_history_never_delays_answers(self):
        f = self.make(Upstream())
        f.on_answer = lambda *a: time.sleep(1.0)           # a busy usage store
        t0 = time.time()
        for i in range(8):
            self.assertEqual(ips(raw_ask(f.addr, f"n{i}.example", qid=i + 1)), ["93.184.216.34"])
        self.assertLess(time.time() - t0, 1.5)

    def test_tcp_question_is_answered(self):
        f = self.make(Upstream())
        if not f.tsock:
            self.skipTest("TCP port not available")
        r = NT.dns_query("tcp.example", "A", "127.0.0.1", timeout=2, port=f.addr[1])
        self.assertIn("records", r)
        _, q = NT.build_query("tcp.example", 1, qid=77)
        with socket.create_connection(f.addr, timeout=3) as c:
            c.sendall(struct.pack("!H", len(q)) + q)
            ln = struct.unpack("!H", F._recv_exact(c, 2))[0]
            rep = F._recv_exact(c, ln)
        self.assertEqual((struct.unpack("!H", rep[:2])[0], ips(rep)), (77, ["93.184.216.34"]))


class Cache(Base):
    def test_second_lookup_comes_from_cache_with_client_id_and_case(self):
        up = Upstream(ttl=300)
        f = self.make(up)
        ips(raw_ask(f.addr, "www.example.com", qid=1))
        rep = raw_ask(f.addr, "WwW.ExAmple.com", qid=999)
        self.assertEqual(up.asked, ["www.example.com"])    # the internet was asked once
        r = NT.parse_response(rep)
        self.assertEqual(r["id"], 999)
        self.assertIn(b"WwW", rep[:40])                     # the question as the client wrote it
        self.assertEqual(ips(rep), ["93.184.216.34"])
        self.assertLessEqual(r["records"][0]["ttl"], 300)
        self.assertEqual(f.snapshot()["cache_hits"], 1)

    def test_expired_answer_is_asked_again(self):
        up = Upstream(ttl=300)
        f = self.make(up)
        raw_ask(f.addr, "old.example")
        with f.cache_lock:
            for k, (t0, ttl, body, end) in list(f.cache.items()):
                f.cache[k] = (t0 - 1000, ttl, body, end)
        raw_ask(f.addr, "old.example")
        self.assertEqual(up.asked, ["old.example", "old.example"])

    def test_cache_ttl_rules(self):
        _, q = NT.build_query("x.example", 1)
        _, _, _, qt, end = F.parse_query(q)
        self.assertEqual(F.cache_ttl(_ttl_answer(q, qt, end, "1.2.3.4", 120)), 120)
        self.assertEqual(F.cache_ttl(_ttl_answer(q, qt, end, "1.2.3.4", 0)), F.MIN_TTL)
        self.assertEqual(F.cache_ttl(_ttl_answer(q, qt, end, "1.2.3.4", 10 ** 6)), F.MAX_TTL)
        self.assertEqual(F.cache_ttl(F.answer(q, qt, end, (), rcode=3)), F.NEG_TTL)   # NXDOMAIN, short
        self.assertEqual(F.cache_ttl(F.servfail(q, qt, end)), 0)                       # never cache a failure
        tc = bytearray(_ttl_answer(q, qt, end, "1.2.3.4", 60))
        tc[2] |= 0x02
        self.assertEqual(F.cache_ttl(bytes(tc)), 0)                                    # truncated: not cached
        self.assertEqual(F.cache_ttl(b"\x00" * 5), 0)


class Fallback(Base):
    def test_dead_first_upstream_costs_a_quarter_second_not_two(self):
        dead, good = Upstream(silent=True), Upstream()
        f = self.make(dead, good)
        t0 = time.time()
        self.assertEqual(ips(raw_ask(f.addr, "a.example", qid=1)), ["93.184.216.34"])
        self.assertLess(time.time() - t0, 1.0)
        # the dead one is now at the back of the line: the next name goes to the good one first
        self.assertEqual(f._ordered()[0], good.addr)

    def test_servfail_from_one_upstream_lets_the_next_answer(self):
        f = self.make(Upstream(rcode=2), Upstream())
        self.assertEqual(ips(raw_ask(f.addr, "b.example")), ["93.184.216.34"])

    def test_all_dead_answers_servfail_fast_instead_of_silence(self):
        f = self.make(Upstream(silent=True), Upstream(silent=True), timeout=0.6)
        t0 = time.time()
        rep = raw_ask(f.addr, "c.example", timeout=3)
        self.assertLess(time.time() - t0, 1.5)
        self.assertEqual(NT.parse_response(rep)["rcode"], F.SERVFAIL)   # client moves to its backup DNS now

    def test_stale_answer_when_internet_dns_is_down(self):
        up = Upstream()
        f = self.make(up, timeout=0.5)
        raw_ask(f.addr, "keep.example")
        up.silent = True
        with f.cache_lock:
            for k, (t0, ttl, body, end) in list(f.cache.items()):
                f.cache[k] = (t0 - ttl - 10, ttl, body, end)
        rep = raw_ask(f.addr, "keep.example", timeout=3)
        self.assertEqual(ips(rep), ["93.184.216.34"])
        self.assertEqual(f.snapshot()["stale"], 1)


class ServeLoopSurvives(unittest.TestCase):
    def test_windows_connreset_does_not_stop_the_server(self):
        """The old loop returned on ANY recvfrom error - on Windows that is WSAECONNRESET after replying to a
        client that already gave up, and the office's DNS server went silent."""
        f = F.DnsFilter(["127.0.0.1"], host="127.0.0.1", port=0, keep_awake=False)
        _, q = NT.build_query("x.example", 1, qid=5)
        calls = []

        class Sock:
            def recvfrom(self, n):
                calls.append(1)
                if len(calls) == 1:
                    raise ConnectionResetError(10054, "connection reset")
                if len(calls) == 2:
                    return q, ("127.0.0.1", 9)
                f.sock = None
                raise OSError("closed")

            def sendto(self, *a):
                return 0
        f.decide = lambda name: "blocked"         # answered locally: no upstream needed
        sock = Sock()
        f.sock = sock
        f._serve(sock)
        f.pool.shutdown(wait=True)
        self.assertEqual(f.queries, 1)
        self.assertEqual(f.recv_errors, 1)


class RouterCommands(unittest.TestCase):
    def test_name_traffic_never_adds_a_second_dns_log_rule(self):
        apply_s, undo = T.name_traffic_commands()
        lines = apply_s.splitlines()
        rm = next(i for i, ln in enumerate(lines) if 'logging remove [find where comment="ND dns-log"]' in ln)
        add = next(i for i, ln in enumerate(lines) if "logging add topics=dns" in ln)
        self.assertLess(rm, add)                                 # old rule(s) removed first
        self.assertEqual(apply_s.count("logging add topics=dns"), 1)
        self.assertIn('find where action=netdoctor and topics~"dns"', lines[add])   # not twice with router setup
        self.assertIn('comment="ND dns-log"', undo)

    def test_force_dns_only_when_router_dns_answers_lan(self):
        apply_s, undo = T.force_dns_commands()
        line = next(ln for ln in apply_s.splitlines() if "action=redirect" in ln)
        self.assertTrue(line.startswith(":if ([/ip dns get allow-remote-requests]) do={"))
        self.assertEqual(apply_s.count("{"), apply_s.count("}"))
        self.assertIn("dst-port=853 action=reject reject-with=tcp-reset", apply_s)
        self.assertNotIn("add ", undo)

    def test_doh_block_resets_instead_of_hanging(self):
        apply_s, _ = T.block_doh_commands()
        self.assertIn("action=reject reject-with=tcp-reset", apply_s)
        self.assertNotIn("action=drop", apply_s)

    def test_dns_to_pc_has_hairpin_and_switches_off_while_pc_down(self):
        a, u = T.guard_commands({"dns": True, "dns_target": "pc"}, [], "192.168.0.70", "bridge")
        self.assertIn("chain=srcnat out-interface=bridge dst-address=192.168.0.70", a)
        self.assertIn("action=masquerade", a)
        nw = next(ln for ln in a.splitlines() if ln.startswith("/tool netwatch add"))
        self.assertIn("host=192.168.0.70", nw)
        self.assertIn("down-script=\"/ip firewall nat disable", nw)
        self.assertIn("up-script=\"/ip firewall nat enable", nw)
        self.assertLess(a.index("netwatch remove"), a.index("netwatch add"))   # re-apply replaces it
        self.assertIn("netwatch remove", u)
        self.assertEqual(a.count("{"), a.count("}"))
        # the router target needs none of this
        a2, _ = T.guard_commands({"dns": True, "dns_target": "router"}, [], "192.168.0.70", "bridge")
        self.assertNotIn("netwatch add", a2)
        self.assertNotIn("masquerade", a2)


class WindowsFirewallRule(unittest.TestCase):
    def test_rule_is_local_subnet_both_protocols_and_undoable(self):
        apply_c, undo_c = F.firewall_commands()
        adds = [c for c in apply_c if "add" in c]
        self.assertEqual(sorted(c[c.index("dir=in") + 2] for c in adds), ["protocol=TCP", "protocol=UDP"])
        for c in adds:
            self.assertIn("remoteip=localsubnet", c)
            self.assertIn("localport=53", c)
        self.assertEqual(apply_c[0][:5], ["netsh", "advfirewall", "firewall", "delete", "rule"])   # no duplicates
        self.assertEqual(undo_c, [apply_c[0]])
        ran = []
        self.assertTrue(F.open_firewall(run=lambda c, **kw: ran.append(c)))
        self.assertEqual(len(ran), 3)
        ran.clear()
        F.close_firewall(run=lambda c, **kw: ran.append(c))
        self.assertEqual(ran, undo_c)


if __name__ == "__main__":
    unittest.main()
