# -*- coding: utf-8 -*-
"""Background outage watch (Rakesh, 14 Dec: "whatsapp outage today but it did not notify at morning").
nd_outage only ran from Tools > Web check, so nothing watched WhatsApp & co. These cover the watch: probe
classification, "one service down" vs "our internet down", 2-round confirmation, one merged alert, the
"back up" message, state surviving a restart, blocked-on-purpose services, and the app wiring that raises the
alert and pushes it to the phone. Every network call is mocked."""
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_outage as O  # noqa: E402

try:
    import NetworkDoctor as ND
except Exception:                         # tkinter missing on the headless box - the Windows build has it
    ND = None

OK_HTTP = [("DNS", "web.whatsapp.com -> 157.240.1.53  (5 ms)", "ok"), ("Connect", "TCP 443 open", "ok"),
           ("TLS", "TLSv1.3 trusted certificate", "ok"), ("HTTP", "HTTP/1.1 200 OK  (first byte 40 ms)", "ok")]


def round_(down=(), blocked=()):
    """A check_services() result for the six watched services with `down` failing."""
    return {n: {"status": "blocked" if n in blocked else "down" if n in down else "ok",
                "detail": "g.whatsapp.net: no connection" if n in down else "", "failed": 0, "total": 3}
            for n in O.WATCH_SERVICES}


class Classify(unittest.TestCase):
    def test_normal_answer_is_ok(self):
        self.assertEqual(O.classify(OK_HTTP, "http")[0], "ok")

    def test_4xx_still_proves_the_service_answered(self):
        rows = OK_HTTP[:3] + [("HTTP", "HTTP/1.1 429 Too Many Requests  (first byte 9 ms)", "warning")]
        self.assertEqual(O.classify(rows, "http")[0], "ok")

    def test_5xx_and_no_answer_fail(self):
        self.assertEqual(O.classify(OK_HTTP[:3] + [("HTTP", "HTTP/1.1 503 Service Unavailable", "warning")])[0],
                         "fail")
        self.assertEqual(O.classify(OK_HTTP[:3] + [("HTTP", "no answer: timed out", "critical")])[0], "fail")

    def test_dns_and_connect_failures_fail(self):
        self.assertEqual(O.classify([("DNS", "'x' not found", "critical")], "tcp")[0], "fail")
        self.assertEqual(O.classify([OK_HTTP[0], ("Connect", "port 443 closed", "critical")], "tcp")[0], "fail")

    def test_tcp_and_tls_modes_ignore_later_stages(self):
        rows = OK_HTTP[:2] + [("TLS", "failed: handshake", "critical")]
        self.assertEqual(O.classify(rows, "tcp")[0], "ok")          # chat server is not TLS
        self.assertEqual(O.classify(rows, "tls")[0], "fail")
        rows = OK_HTTP[:3] + [("HTTP", "no answer: timed out", "critical")]
        self.assertEqual(O.classify(rows, "tls")[0], "ok")          # media server is not a web page

    def test_dns_sinkhole_is_blocked_not_down(self):
        rows = [("DNS", "www.facebook.com -> 0.0.0.0  (1 ms)", "ok"), ("Connect", "port 443 closed", "critical")]
        self.assertEqual(O.classify(rows, "http")[0], "blocked")

    def test_untrusted_cert_is_not_an_outage(self):
        rows = OK_HTTP[:2] + [("TLS", "certificate NOT trusted: ...", "warning"), OK_HTTP[3]]
        self.assertEqual(O.classify(rows, "http")[0], "ok")

    def test_probe_uses_web_check_and_never_raises(self):
        with mock.patch.object(O.NT, "web_check", return_value=OK_HTTP) as wc:
            self.assertEqual(O.probe("web.whatsapp.com", "http")[0], "ok")
            self.assertEqual(wc.call_args[0][0], "https://web.whatsapp.com")
        with mock.patch.object(O.NT, "web_check", side_effect=OSError("boom")):
            self.assertEqual(O.probe("web.whatsapp.com", "http")[0], "fail")

    def test_tcp_probe_connects_without_sending(self):
        sock = mock.MagicMock()
        with mock.patch.object(O.NT, "resolve", return_value="157.240.1.60"), \
                mock.patch.object(O.socket, "create_connection", return_value=sock) as cc:
            self.assertEqual(O.probe("g.whatsapp.net", "tcp")[0], "ok")
            cc.assert_called_once_with(("157.240.1.60", 443), timeout=O.PROBE_TIMEOUT)
            sock.close.assert_called_once()
            sock.sendall.assert_not_called()


class CheckServices(unittest.TestCase):
    def test_whatsapp_down_when_most_endpoints_fail(self):
        def fake(host, mode):
            return ("fail", "no connection") if "whatsapp" in host and host != "web.whatsapp.com" else ("ok", "")
        res = O.check_services(probe_fn=fake)
        self.assertEqual(res["WhatsApp"]["status"], "down")
        self.assertIn("g.whatsapp.net", res["WhatsApp"]["detail"])
        self.assertEqual(res["Google / Gmail"]["status"], "ok")

    def test_one_flaky_endpoint_is_not_down(self):
        res = O.check_services(probe_fn=lambda h, m: ("fail", "x") if h == "g.whatsapp.net" else ("ok", ""))
        self.assertEqual(res["WhatsApp"]["status"], "ok")

    def test_blocked_on_purpose_is_skipped_without_probing(self):
        seen = []
        res = O.check_services(probe_fn=lambda h, m: seen.append(h) or ("fail", "x"),
                               skip_domains=("facebook.com", "instagram.com", "fbcdn.net"))
        self.assertEqual(res["Instagram / Facebook"]["status"], "blocked")
        self.assertFalse(any("facebook" in h or "instagram" in h for h in seen))

    def test_blocked_domains_from_saved_setting_keeps_whatsapp(self):
        d = O.blocked_domains({"groups": ["social"], "keep_whatsapp": True})
        self.assertIn("facebook.com", d)
        self.assertNotIn("whatsapp.net", d)
        self.assertEqual(O.blocked_domains({}), ())

    def test_small_and_bounded(self):
        n = sum(len(v) for v in O.WATCH_SERVICES.values())
        self.assertLessEqual(n, 20)
        self.assertGreaterEqual(O.WATCH_INTERVAL, 120)
        self.assertLessEqual(O.PROBE_TIMEOUT, 6)


class Watch(unittest.TestCase):
    def test_needs_two_rounds_then_alerts_once(self):
        w = O.ServiceWatch()
        self.assertEqual(w.update(round_(["WhatsApp"]), now=100)["new_down"], [])
        self.assertEqual(w.next_interval(), O.WATCH_RECHECK)       # confirm quickly
        ev = w.update(round_(["WhatsApp"]), now=160)
        self.assertEqual(ev["new_down"], ["WhatsApp"])
        for t in (220, 400, 600):                                   # still down: never repeated
            self.assertEqual(w.update(round_(["WhatsApp"]), now=t)["new_down"], [])

    def test_a_single_blip_never_alerts(self):
        w = O.ServiceWatch()
        w.update(round_(["WhatsApp"]), now=100)
        w.update(round_(), now=160)
        self.assertEqual(w.update(round_(["WhatsApp"]), now=220)["new_down"], [])

    def test_our_internet_down_is_not_a_service_outage(self):
        w = O.ServiceWatch()
        everything = list(O.WATCH_SERVICES)
        for t in (100, 160, 220):
            ev = w.update(round_(everything), now=t)
            self.assertTrue(ev["local"])
            self.assertEqual(ev["new_down"], [])
        self.assertTrue(O.internet_problem(round_(everything[:3])))   # half failing = our side

    def test_meta_wide_outage_is_still_reported(self):
        w = O.ServiceWatch()
        both = ["WhatsApp", "Instagram / Facebook"]
        w.update(round_(both), now=100)
        ev = w.update(round_(both), now=160)
        self.assertEqual(sorted(ev["new_down"]), sorted(both))
        title, text = O.down_alert(ev, round_(both))
        self.assertIn("2 services down", title)
        self.assertIn("WhatsApp", text)
        self.assertIn("Instagram / Facebook", text)

    def test_back_up_message(self):
        w = O.ServiceWatch()
        w.update(round_(["WhatsApp"]), now=100)
        w.update(round_(["WhatsApp"]), now=160)
        ev = w.update(round_(), now=160 + 45 * 60)
        self.assertEqual([n for n, _ in ev["recovered"]], ["WhatsApp"])
        title, text = O.up_message(ev, now=160 + 45 * 60)
        self.assertEqual(title, "WhatsApp is back up")
        self.assertIn("45 min", text)
        self.assertEqual(w.next_interval(), O.WATCH_INTERVAL)

    def test_state_survives_restart_no_repeat_and_still_says_back_up(self):
        w = O.ServiceWatch()
        w.update(round_(["WhatsApp"]), now=1000)
        w.update(round_(["WhatsApp"]), now=1060)
        w2 = O.ServiceWatch()
        w2.from_dict(w.to_dict(), now=2000)
        self.assertEqual(w2.update(round_(["WhatsApp"]), now=2000)["new_down"], [])
        self.assertEqual([n for n, _ in w2.update(round_(), now=2100)["recovered"]], ["WhatsApp"])

    def test_internet_drop_during_outage_keeps_it_down(self):
        w = O.ServiceWatch()
        w.update(round_(["WhatsApp"]), now=100)
        w.update(round_(["WhatsApp"]), now=160)
        ev = w.update(round_(list(O.WATCH_SERVICES)), now=220)
        self.assertEqual(ev["recovered"], [])
        self.assertEqual(ev["down"], ["WhatsApp"])


@unittest.skipIf(ND is None, "tkinter not available")
class AppWiring(unittest.TestCase):
    def stub(self, settings=None):
        s = types.SimpleNamespace()
        s.st = {"push_topic": "nd-test"} if settings is None else settings
        s._settings = lambda: s.st
        s._save_settings = mock.MagicMock()
        s.alert_log = mock.MagicMock()
        s.alert_log.add.return_value = {"id": "42"}
        s.alert_log.resolve.return_value = 1
        s.lip, s.gw = "192.168.0.70", "192.168.0.1"
        s._log_event = mock.MagicMock()
        s._alerts_touched = mock.MagicMock()
        s._may_popup = lambda sev, fixing=False: sev == "critical"
        s._popup = mock.MagicMock()
        s.pushed = []
        s._svc_push = lambda title, text, prio, tag: s.pushed.append((title, prio))
        return s

    def apply(self, s, res, now):
        ND.App._svc_watch_apply(s, res, now=now)

    def test_whatsapp_outage_raises_one_alert_and_pushes_phone(self):
        s = self.stub()
        self.apply(s, round_(["WhatsApp"]), 100)
        s.alert_log.add.assert_not_called()                       # first failure: confirm before alerting
        self.apply(s, round_(["WhatsApp"]), 160)
        s.alert_log.add.assert_called_once()
        sev, text = s.alert_log.add.call_args[0][:2]
        self.assertEqual(sev, "critical")
        self.assertIn("WhatsApp", text)
        self.assertEqual(s._pushed_alert_id, "42")                # generic push won't buzz it a second time
        s._popup.assert_called_once()
        self.assertEqual(s.pushed, [("WhatsApp is down", "high")])
        self.assertIn("WhatsApp", s.st["svc_watch_state"]["down"])  # saved for the hourly restart
        self.apply(s, round_(["WhatsApp"]), 340)
        s.alert_log.add.assert_called_once()                      # not repeated
        self.apply(s, round_(), 520)
        s.alert_log.resolve.assert_called_once_with("Service outage:")
        self.assertEqual(s.pushed[-1], ("WhatsApp is back up", "default"))
        self.assertEqual(s.st["svc_watch_state"]["down"], {})

    def test_restart_mid_outage_does_not_repeat(self):
        s = self.stub({"push_topic": "t", "svc_watch_state": {"down": {"WhatsApp": 9.0e9}, "streak": {"WhatsApp": 2}}})
        self.apply(s, round_(["WhatsApp"]), 9.0e9 + 60)
        s.alert_log.add.assert_not_called()
        self.assertEqual(s.pushed, [])

    def test_tick_starts_probe_off_thread(self):
        s = self.stub()
        s.q = mock.MagicMock()
        with mock.patch.object(O, "check_services", return_value=round_()) as cs, \
                mock.patch.object(ND.threading, "Thread") as th:
            ND.App._svc_watch_tick(s)
            th.call_args.kwargs["target"]()                        # run the worker body inline
        cs.assert_called_once()
        s.q.put.assert_called_once()
        self.assertTrue(s._svcwatch_busy)

    def test_disabled_setting_skips(self):
        s = self.stub({"svc_watch": False})
        with mock.patch.object(ND.threading, "Thread") as th:
            ND.App._svc_watch_tick(s)
        th.assert_not_called()

    def test_svc_push_uses_ntfy_topic(self):
        s = types.SimpleNamespace(_settings=lambda: {"push_topic": "nd-x"})
        import nd_push
        with mock.patch.object(nd_push, "send") as send, mock.patch.object(ND.threading, "Thread") as th:
            ND.App._svc_push(s, "WhatsApp is down", "body", "high", "rotating_light")
            th.call_args.kwargs["target"]()
        send.assert_called_once_with("nd-x", "WhatsApp is down", "body", priority="high", tag="rotating_light")


if __name__ == "__main__":
    unittest.main()
