"""A lighter app and agent (Rakesh, 14 Dec: "make app more light and better").

What was measured (synthetic office of 40 PCs) and is pinned down here:
  * read_health re-parsed every PC's health CSV on every call - 5.2 s of CPU per 30-second Computers refresh.
    Each file is now parsed once and afterwards only its new lines; the answer must stay exactly the same.
  * live_pcs read the health files twice per refresh (30 days, then 3 days).
  * newest_report_times listed the private folder (thousands of screenshots) 13 times per refresh.
  * every screenshot upload listed + stat()ed all ~4000 stored screenshots under the upload lock.
  * the agent wrote the same open connection every minute, ran ~6 schtasks/icacls a minute, and asked WMI for
    CPU/RAM every minute.
"""
import csv
import io
import os
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import nd_agentdrop as AD  # noqa: E402
import nd_endpoint as EP  # noqa: E402

AGENT = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
                     "endpoint", "networkdoctor-agent.ps1")
HEAD = "time,pc,kind,severity,item,detail\n"


def stamp(t):
    return time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(t))


def fresh_read_health(folder, since_days, now):
    """The pre-cache implementation, kept here as the reference answer."""
    cut = stamp(now - since_days * 86400)
    out = []
    for path in EP._files(folder, "health-*.csv"):
        try:
            for r in EP._recent_rows(path, cut):
                t = (r.get("time") or "").strip()
                if len(t) != 19 or t < cut or not (r.get("pc") or "").strip():
                    continue
                try:
                    secs = time.mktime(time.strptime(t, "%Y-%m-%d %H:%M:%S"))
                except ValueError:
                    continue
                out.append({"t": secs, "when": t, "pc": r.get("pc", "").strip(),
                            "kind": (r.get("kind") or "").strip(), "severity": (r.get("severity") or "").strip(),
                            "item": (r.get("item") or "").strip(), "detail": (r.get("detail") or "").strip()})
        except Exception:  # noqa: BLE001
            continue
    out.sort(key=lambda x: -x["t"])
    return out


def norm(rows):
    return sorted((r["when"], r["pc"], r["kind"], r["severity"], r["item"], r["detail"]) for r in rows)


class HealthCache(unittest.TestCase):
    def setUp(self):
        EP.health_cache_clear()
        self.d = tempfile.mkdtemp()
        self.now = time.time()
        self.addCleanup(shutil.rmtree, self.d, True)

    def write(self, name, rows, mode="w", head=True):
        with open(os.path.join(self.d, name), mode, encoding="utf-8", newline="") as f:
            if head:
                f.write(HEAD)
            for t, pc, kind, sev, item, detail in rows:
                w = io.StringIO()
                csv.writer(w, lineterminator="\r\n").writerow([stamp(t), pc, kind, sev, item, detail])
                f.write(w.getvalue())

    def rows(self, pc, n, start_days_ago, step=3600):
        t0 = self.now - start_days_ago * 86400
        return [(t0 + i * step, pc, "disk_space", "warning", "C:", "only %d GB free" % i) for i in range(n)]

    def test_same_answer_as_a_fresh_read(self):
        self.write("health-A-202612.csv", self.rows("A", 900, 35))
        self.write("health-B-202612.csv", self.rows("B", 50, 2))
        for days in (3, 14, 30, 31):
            self.assertEqual(norm(EP.read_health(self.d, since_days=days, now=self.now)),
                             norm(fresh_read_health(self.d, days, self.now)), days)
        # a second, cached read answers the same
        self.assertEqual(norm(EP.read_health(self.d, since_days=14, now=self.now)),
                         norm(fresh_read_health(self.d, 14, self.now)))

    def test_new_lines_are_picked_up_and_only_the_tail_is_parsed(self):
        self.write("health-A-202612.csv", self.rows("A", 100, 5))
        EP.read_health(self.d, since_days=14, now=self.now)
        self.write("health-A-202612.csv", [(self.now - 10, "A", "slow_cpu", "warning", "CPU", "pegged")],
                   mode="a", head=False)
        calls = []
        real = EP._health_parse

        def spy(path, cut, start=None, names=None):
            calls.append(start)
            return real(path, cut, start=start, names=names)
        with mock.patch.object(EP, "_health_parse", spy):
            got = EP.read_health(self.d, since_days=14, now=self.now)
        self.assertIn("pegged", [r["detail"] for r in got])
        self.assertEqual(len(calls), 1)
        self.assertIsNotNone(calls[0], "a grown file must be read from where the last read stopped")
        self.assertEqual(norm(got), norm(fresh_read_health(self.d, 14, self.now)))

    def test_an_unchanged_file_is_not_read_again(self):
        self.write("health-A-202612.csv", self.rows("A", 100, 5))
        EP.read_health(self.d, since_days=14, now=self.now)
        with mock.patch.object(EP, "_health_parse", side_effect=AssertionError("re-read")):
            self.assertEqual(len(EP.read_health(self.d, since_days=14, now=self.now)), 100)

    def test_a_replaced_or_shorter_file_is_read_whole_again(self):
        p = os.path.join(self.d, "health-A-202612.csv")
        self.write("health-A-202612.csv", self.rows("A", 100, 5))
        EP.read_health(self.d, since_days=14, now=self.now)
        self.write("health-A-202612.csv", self.rows("A", 3, 1))          # shorter: replaced
        os.utime(p, None)
        self.assertEqual(norm(EP.read_health(self.d, since_days=14, now=self.now)),
                         norm(fresh_read_health(self.d, 14, self.now)))
        # replaced with LONGER, different content: the already-read part changed, so it is not trusted
        self.write("health-A-202612.csv", [(t, "A", "driver", "warning", "NIC", "x" * 40)
                                           for t, *_ in self.rows("A", 200, 6)])
        self.assertEqual(norm(EP.read_health(self.d, since_days=14, now=self.now)),
                         norm(fresh_read_health(self.d, 14, self.now)))

    def test_a_half_written_last_line_is_answered_and_completed_later(self):
        p = os.path.join(self.d, "health-A-202612.csv")
        self.write("health-A-202612.csv", self.rows("A", 5, 1))
        with open(p, "a", encoding="utf-8") as f:
            f.write("%s,A,reboot,note,Windows,waiting" % stamp(self.now - 5))   # no line end yet
        self.assertIn("waiting", [r["detail"] for r in EP.read_health(self.d, since_days=14, now=self.now)])
        with open(p, "a", encoding="utf-8") as f:
            f.write(" for a restart\r\n")
        got = [r["detail"] for r in EP.read_health(self.d, since_days=14, now=self.now)]
        self.assertIn("waiting for a restart", got)
        self.assertNotIn("waiting", got)
        self.assertEqual(norm(EP.read_health(self.d, since_days=14, now=self.now)),
                         norm(fresh_read_health(self.d, 14, self.now)))

    def test_rows_older_than_the_window_leave_memory(self):
        p = os.path.join(self.d, "health-A-202611.csv")
        self.write("health-A-202611.csv", self.rows("A", 10, 30.9, step=60))   # just inside the 31-day window
        EP.read_health(self.d, since_days=14, now=self.now)
        self.assertEqual(len(EP._health_cache[p]["rows"]), 10)
        with mock.patch.object(EP, "HEALTH_CACHE_DAYS", 30):                    # the window moves past them
            self.assertEqual(EP.read_health(self.d, since_days=14, now=self.now), [])
        self.assertEqual(EP._health_cache[p]["rows"], [])                       # and they are not kept

    def test_a_corrupt_file_never_blanks_the_others(self):
        with open(os.path.join(self.d, "health-BAD-202612.csv"), "wb") as f:
            f.write(b"\x00\xff not,a,valid\x00\n\xfe")
        self.write("health-GOOD-202612.csv", self.rows("GOOD", 3, 1))
        self.assertTrue(any(r["pc"] == "GOOD" for r in EP.read_health(self.d, since_days=14, now=self.now)))

    def test_a_long_window_still_works_without_the_cache(self):
        self.write("health-A-202612.csv", self.rows("A", 30, 200, step=86400))
        self.assertEqual(norm(EP.read_health(self.d, since_days=3650, now=self.now)),
                         norm(fresh_read_health(self.d, 3650, self.now)))

    def test_rows_are_fresh_dicts_each_call(self):
        self.write("health-A-202612.csv", self.rows("A", 3, 1))
        a = EP.read_health(self.d, since_days=14, now=self.now)
        a[0]["detail"] = "changed by a caller"
        self.assertNotIn("changed by a caller",
                         [r["detail"] for r in EP.read_health(self.d, since_days=14, now=self.now)])


class LivePcsReadsOnce(unittest.TestCase):
    def test_live_pcs_reads_the_health_files_once(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        with open(os.path.join(d, "pc-A.json"), "w") as f:
            f.write('{"hostname": "A", "agent": "2.9.16"}')
        now = time.time()
        with open(os.path.join(d, "health-A-202612.csv"), "w") as f:
            f.write(HEAD + "%s,A,contained,critical,Auto-containment,quarantined\n" % stamp(now - 60))
        real = EP.read_health
        with mock.patch.object(EP, "read_health", side_effect=real) as rh:
            rows = EP.live_pcs(d, now=now)
        self.assertEqual(rh.call_count, 1)
        self.assertEqual(rows[0]["worst"], "critical")     # the 3-day breach pass still sees the row


class Freshness(unittest.TestCase):
    def test_one_listing_per_folder_and_the_same_answer(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, "private"))
        for i in range(300):
            open(os.path.join(d, "private", "shot-RAHUL-ACCOUNTS-20261214-%06d.jpg" % i), "wb").close()
        files = {"pc-RAHUL.json": 100, "conn-RAHUL-ACCOUNTS-202612.csv": 500, "private/activity-RAHUL-20261214.csv": 900,
                 "settings.json": 9999, "health-RAHUL-202612.csv": 300}
        for n, m in files.items():
            p = os.path.join(d, n)
            open(p, "w").close()
            os.utime(p, (m, m))
        real = os.scandir
        with mock.patch.object(EP.os, "scandir", side_effect=real) as sd, \
                mock.patch.object(EP.glob, "glob", side_effect=AssertionError("glob per pattern")):
            got = EP.newest_report_times(d, ["RAHUL", "RAHUL-ACCOUNTS"])
        self.assertEqual(sd.call_count, 2)                  # the folder and its private/ subfolder, once each
        self.assertEqual(got["RAHUL"], 900)
        self.assertEqual(got["RAHUL-ACCOUNTS"], 500)       # the screenshots are not report files


class ShotStore(unittest.TestCase):
    def setUp(self):
        AD._shot_index.clear()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        os.makedirs(os.path.join(self.d, "private"))
        self.priv = os.path.join(self.d, "private")

    def test_keeps_the_newest_and_does_not_list_the_folder_per_shot(self):
        for i in range(10):
            p = os.path.join(self.priv, "shot-A-20261214-%06d.jpg" % i)
            open(p, "wb").close()
            os.utime(p, (1000 + i, 1000 + i))
        jpg = b"\xff\xd8" + b"x" * 10
        with mock.patch.object(AD, "MAX_SHOTS", 10):
            real = os.scandir
            with mock.patch.object(AD.os, "scandir", side_effect=real) as sd:
                for i in range(5):
                    self.assertEqual(AD.accept(self.d, "shot-B-20261214-%06d.jpg" % i, 0, True, jpg)[0], 200)
            self.assertEqual(sd.call_count, 1)              # listed once, not once per screenshot
        left = sorted(n for n in os.listdir(self.priv) if n.startswith("shot-"))
        self.assertEqual(len(left), 10)
        self.assertNotIn("shot-A-20261214-000000.jpg", left)   # the oldest went first
        self.assertIn("shot-A-20261214-000009.jpg", left)
        self.assertIn("shot-B-20261214-000004.jpg", left)

    def test_resending_the_same_shot_removes_nothing(self):
        jpg = b"\xff\xd8" + b"x"
        with mock.patch.object(AD, "MAX_SHOTS", 2):
            AD.accept(self.d, "shot-A-1.jpg", 0, True, jpg)
            AD.accept(self.d, "shot-A-2.jpg", 0, True, jpg)
            AD.accept(self.d, "shot-A-2.jpg", 0, True, jpg)
        self.assertEqual(sorted(os.listdir(self.priv)), ["shot-A-1.jpg", "shot-A-2.jpg"])

    def test_files_removed_by_the_7_day_clean_up_are_not_a_problem(self):
        jpg = b"\xff\xd8" + b"x"
        with mock.patch.object(AD, "MAX_SHOTS", 2):
            AD.accept(self.d, "shot-A-1.jpg", 0, True, jpg)
            AD.accept(self.d, "shot-A-2.jpg", 0, True, jpg)
            os.remove(os.path.join(self.priv, "shot-A-1.jpg"))
            self.assertEqual(AD.accept(self.d, "shot-A-3.jpg", 0, True, jpg)[0], 200)
        self.assertEqual(sorted(os.listdir(self.priv)), ["shot-A-2.jpg", "shot-A-3.jpg"])


class AgentIsLighter(unittest.TestCase):
    """Source checks (no PowerShell here): the per-minute work every office PC does."""

    @classmethod
    def setUpClass(cls):
        with open(AGENT, encoding="utf-8") as f:
            cls.s = f.read()

    def fn(self, name):
        a = self.s.index("function %s" % name)
        b = self.s.find("\nfunction ", a + 10)
        return self.s[a:b if b > 0 else None]

    def test_an_open_connection_is_not_written_every_minute(self):
        body = self.fn("Send-Connections")
        self.assertIn("$ConnRepeatMin", body)
        self.assertIn("-lt $repeat) { continue }", body)
        self.assertIn("$script:ConnSeen[$k] = $nowU", body)
        self.assertEqual(body.count("Append "), 1, "one write per pass, not one per connection")
        self.assertIn("$script:ConnSeen.Remove($k)", body)        # the memory is bounded

    def test_overload_watch_uses_kept_counters_with_a_wmi_fallback(self):
        load = self.fn("Load-Sample")
        self.assertIn('PerformanceCounter("Processor", "% Processor Time", "_Total")', load)
        self.assertIn("Win32_Processor", load)                    # fallback when the counter cannot open
        self.assertNotIn("Add-Type -Namespace", load)             # nothing is compiled (no csc, no flicker)
        watch = self.fn("Watch-Overload")
        self.assertIn("Load-Sample", watch)
        self.assertNotIn("Get-CimInstance", watch)

    def test_self_heal_is_not_every_minute_and_acl_only_when_needed(self):
        self.assertIn("elseif ($tick -eq 20 -or $tick % 200 -eq 0) { Self-Heal }", self.s)
        heal = self.fn("Self-Heal")
        self.assertIn("AreAccessRulesProtected", heal)
        self.assertLess(heal.index("$aclDue"), heal.index("icacls $DST /inheritance:r"))

    def test_routine_screenshot_waits_while_the_pc_is_overloaded(self):
        self.assertIn("-and -not $loadHigh) -or ($tick % 200 -eq 0) -or $wantNow", self.s)

    def test_sync_marks_are_kept_in_memory(self):
        sync = self.fn("Sync-Http")
        self.assertIn("$script:SyncMark.ContainsKey($mark)", sync)
        # every mark written to disk is also remembered (+1: the value first read from disk)
        self.assertEqual(sync.count("Set-Content -LiteralPath $mark") + 1, sync.count("$script:SyncMark[$mark] = "))

    def test_powershell5_safe(self):
        for name in ("Send-Connections", "Load-Sample", "Watch-Overload", "Self-Heal", "Sync-Http"):
            body = self.fn(name)
            for bad in ("??", "?.", " -Parallel", "ForEach-Object -Parallel", "&&", "||"):
                self.assertNotIn(bad, body.replace("'||'", ""), (name, bad))

    def test_bundle_matches_the_agent(self):
        import nd_agent
        self.assertEqual(nd_agent.FILES["networkdoctor-agent.ps1"], self.s)


class LogCap(unittest.TestCase):
    def test_old_lines_move_to_the_archive_and_nothing_is_lost(self):
        import nd_core
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        p = os.path.join(d, "audit.log")
        with open(p, "w", encoding="utf-8") as f:
            f.writelines("line %d\n" % i for i in range(1000))
        self.assertEqual(nd_core.cap_log(p, max_bytes=10 ** 9), 0)          # under the limit: untouched
        self.assertEqual(nd_core.cap_log(p, max_bytes=100, keep_lines=300), 700)
        with open(p, encoding="utf-8") as f:
            kept = f.read().splitlines()
        with open(os.path.join(d, "audit-archive.log"), encoding="utf-8") as f:
            archived = f.read().splitlines()
        self.assertEqual(kept, ["line %d" % i for i in range(700, 1000)])    # the newest stay
        self.assertEqual(archived + kept, ["line %d" % i for i in range(1000)])

    def test_audit_log_stays_small(self):
        import nd_auth
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        a = nd_auth.AuditLog.__new__(nd_auth.AuditLog)
        a.path, a.lock = os.path.join(d, "audit.log"), __import__("threading").Lock()
        with mock.patch("nd_core.cap_log") as cap:
            a.add("rakesh", "owner", "login")
        cap.assert_called_once_with(a.path)


class WindowWorkOnlyWhenSeen(unittest.TestCase):
    """NetworkDoctor.py needs tkinter to import; check the tick's source instead."""

    @classmethod
    def setUpClass(cls):
        with open(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "NetworkDoctor.py"),
                  encoding="utf-8") as f:
            cls.s = f.read()

    def body(self, name):
        a = self.s.index("    def %s(" % name)
        b = self.s.index("\n    def ", a + 10)
        return self.s[a:b]

    def test_graph_and_tables_are_drawn_only_on_their_page(self):
        t = self.body("_tick_once")
        # 9.164: a 'skip identical frame' guard now sits between the page check and _graph(),
        # so the two no longer sit on adjacent lines - assert both pieces are present in order.
        self.assertIn('if self._page_shown("monitor"):', t)
        self.assertIn('self._graph()', t)
        self.assertLess(t.index('if self._page_shown("monitor"):'), t.index('self._graph()'))
        self.assertIn('else 15', t)   # the phone's app/site cache still fills off-page at 15 s cadence
        self.assertIn('self._page_shown("devices")', t)

    def test_page_shown_counts_a_minimised_window_as_hidden(self):
        b = self.s[self.s.index("    def _page_shown("):]
        b = b[:b.index("\n\n")]
        ns = {}
        exec("import time\n" + "\n".join(ln[4:] for ln in b.splitlines()), ns)   # noqa: S102 - our own source

        class Fake:
            def __init__(self, cur, st):
                self.nav = mock.Mock(current=lambda: cur)
                self.state = lambda: st
        self.assertTrue(ns["_page_shown"](Fake("monitor", "normal"), "monitor"))
        self.assertFalse(ns["_page_shown"](Fake("home", "normal"), "monitor"))
        self.assertFalse(ns["_page_shown"](Fake("monitor", "iconic"), "monitor"))

    def test_computers_list_refreshes_slowly_when_hidden_and_at_once_when_opened(self):
        auto = self.body("_livepcs_autorefresh")
        self.assertIn('self._page_shown("livepcs") or time.monotonic() - getattr(self, "_livepcs_read_at", 0) > 300',
                      auto)
        tab = self.body("_tab_changed")
        self.assertIn('if cur == "livepcs":', tab)

    def test_ui_thread_work_is_throttled_each_tick(self):
        # Rakesh, 14 Dec: "Not Responding" -> make the app lighter. The per-tick UI-thread work is throttled.
        t = self.body("_tick")
        self.assertIn('getattr(self, "_home_ref_t", 0) > 6', t)       # Home rebuilt every ~6 s, not every 2 s
        self.assertIn('getattr(self, "_label_t", 0) > 5', t)         # status labels every ~5 s
        self.assertIn("threading.Thread(target=self._checklist_build", t)  # checklist off the UI thread

    def test_usage_flush_is_throttled(self):
        u = self.body("_usage_tick")
        self.assertIn('getattr(self, "_usage_flush_t", 0) > 20', u)   # SQLite flush every ~20 s, not every tick


if __name__ == "__main__":
    unittest.main()
