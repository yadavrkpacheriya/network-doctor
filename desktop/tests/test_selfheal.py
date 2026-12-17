import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_selfheal as SH  # noqa: E402


class _Sig:
    share_on = True
    monitor_running = True
    share_running = True
    reports_enabled = True
    router_configured = True
    feeds_age = 10
    data_dir_ok = True
    dns_broken = False
    gateway_set = True
    gateway_down = False
    ip_conflicts = 0
    stale_agents = 0
    outdated_agents = 0


class _Act:
    def __init__(self, ok=True):
        self.calls = []
        self._ok = ok

    def __getattr__(self, n):
        def f():
            self.calls.append(n)
            return self._ok
        return f


class Heal(unittest.TestCase):
    def setUp(self):
        self.eng = SH.HealEngine(SH.build_rules())

    def test_healthy_does_nothing(self):
        a = _Act()
        r = self.eng.run_once(_Sig(), a)
        self.assertFalse(r["fixed"])
        self.assertFalse(a.calls)

    def test_monitor_down_autofixed(self):
        s = _Sig(); s.monitor_running = False
        a = _Act()
        r = self.eng.run_once(s, a, now=1000)
        self.assertTrue(any(x["name"] == "monitor_down" for x in r["fixed"]))
        self.assertIn("restart_monitor", a.calls)

    def test_cooldown(self):
        s = _Sig(); s.monitor_running = False
        self.eng.run_once(s, _Act(), now=1000)
        a2 = _Act()
        r = self.eng.run_once(s, a2, now=1010)
        self.assertFalse(r["fixed"])

    def test_dangerous_fix_is_suggest_only(self):
        s = _Sig(); s.ip_conflicts = 1
        a = _Act()
        r = self.eng.run_once(s, a, now=2000)
        self.assertTrue(any(x["name"] == "ip_conflict" for x in r["suggested"]))
        self.assertNotIn("resolve_ip_conflict", a.calls)

    def test_repeated_failure_pauses(self):
        s = _Sig(); s.monitor_running = False
        a = _Act(ok=False)
        for i in range(5):
            self.eng.run_once(s, a, now=1000 + i * 1000)
        self.assertTrue(self.eng.state["monitor_down"]["paused"])

    def test_dry_run_suggests_only(self):
        s = _Sig(); s.dns_broken = True
        a = _Act()
        r = self.eng.run_once(s, a, now=5000, auto=False)
        self.assertTrue(any(x["name"] == "dns_broken" for x in r["suggested"]))
        self.assertFalse(a.calls)

    def test_clearing_unpauses(self):
        s = _Sig(); s.monitor_running = False
        a = _Act(ok=False)
        for i in range(5):
            self.eng.run_once(s, a, now=1000 + i * 1000)
        self.assertTrue(self.eng.state["monitor_down"]["paused"])
        self.eng.run_once(_Sig(), _Act(), now=99999)      # healthy pass
        self.assertFalse(self.eng.state["monitor_down"]["paused"])

    def test_feeds_stale_detected(self):
        s = _Sig(); s.feeds_age = 3600
        a = _Act()
        r = self.eng.run_once(s, a, now=7000)
        self.assertTrue(any(x["name"] == "feeds_stale" for x in r["fixed"]))
        self.assertIn("rearm_feeds", a.calls)


if __name__ == "__main__":
    unittest.main()
