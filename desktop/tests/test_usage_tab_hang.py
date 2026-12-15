# -*- coding: utf-8 -*-
"""Rakesh, 14 Dec: "whenever i try to open usage tab application got hang".

Opening the Usage tab ran the whole history read (summary + the advisor's insights(), which pulled every raw row
of three weeks into Python) on the Tk thread. With every PC now reporting, that is hundreds of thousands of rows
and the window froze. These tests pin the fix:
  - the tab's refresh() returns at once and reads the history in a worker thread (result via app.q "call");
  - insights() reads small aggregates only, never one Python tuple per stored row;
  - old hourly detail is rolled up (totals unchanged, logged, never redone) so usage.db stays bounded;
  - cached() reuses an answer but never across a category change.
"""

import datetime as dt
import os
import queue
import random
import shutil
import sqlite3
import sys
import tempfile
import threading
import time
import unittest

HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)

import nd_usage as NU  # noqa: E402

TODAY = dt.date.today()


def seed(store, devs=40, days=30, hours=range(9, 19), combos=12, seed_no=7, same_apps=False):
    """An office's worth of history: `devs` PCs x `days` days x office hours x a few apps/sites per hour.
    same_apps: each PC uses the same apps every hour of the day (like a real office PC)."""
    rnd = random.Random(seed_no)
    apps = [(f"App{i}", f"site{i}.com", rnd.choice([NU.WORK, NU.NEUTRAL, NU.PERSONAL])) for i in range(60)]
    use, act, vis = [], [], []
    for d in range(days):
        day = (TODAY - dt.timedelta(days=d)).isoformat()
        for v in range(devs):
            dev = f"aa:bb:cc:00:00:{v:02x}"
            mine = rnd.sample(apps, combos)
            for h in hours:
                for app, site, cat in (mine if same_apps else rnd.sample(apps, combos)):
                    use.append((day, h, dev, app, site, cat, rnd.randint(1, 10**6), rnd.randint(1, 10**7), 3))
                    act.append((day, h, dev, app, cat, 5))
                    vis.append((day, h, dev, site, 2))
    with store._db() as db:
        db.executemany("INSERT OR IGNORE INTO usage VALUES (?,?,?,?,?,?,?,?,?)", use)
        db.executemany("INSERT OR IGNORE INTO active VALUES (?,?,?,?,?,?)", act)
        db.executemany("INSERT OR IGNORE INTO visits VALUES (?,?,?,?,?)", vis)
        db.executemany("INSERT OR IGNORE INTO devices VALUES (?,?,?,?,?)",
                       [(f"aa:bb:cc:00:00:{v:02x}", f"PC{v}", f"192.168.0.{v + 10}", "Accounts", "")
                        for v in range(devs)])
    return len(use)


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.store = NU.UsageStore(os.path.join(self.dir, "usage.db"), os.path.join(self.dir, "usage-settings.json"))

    def tearDown(self):
        shutil.rmtree(self.dir, ignore_errors=True)

    def q(self, sql, args=()):
        db = sqlite3.connect(self.store.path)
        try:
            return db.execute(sql, args).fetchall()
        finally:
            db.close()


class InsightsStayBounded(Base):
    def test_insights_never_loads_one_tuple_per_stored_row(self):
        n = seed(self.store, devs=40, days=21, combos=8)
        self.assertGreater(n, 60000)
        biggest = []
        real = self.store._rows

        def spy(sql, args=(), flush=True):
            r = real(sql, args, flush)
            biggest.append(len(r))
            return r
        self.store._rows = spy
        t = time.time()
        ins = self.store.insights()
        took = time.time() - t
        self.assertTrue(ins)
        # every read is an aggregate: bounded by devices x apps (40 x 60) or days x 3 busy hours x apps
        # (21 x 3 x 60), never by the stored row count
        self.assertLessEqual(max(biggest), 21 * 3 * 60 + 100, biggest)
        self.assertLess(max(biggest), n / 10)
        self.assertLess(took, 20)   # generous: seconds of SQL at most, never a frozen window

    def test_insights_findings_still_work_on_aggregates(self):
        # one device dominating, mostly a personal app at the busy hours, over 8 days
        with self.store._db() as db:
            for d in range(8):
                day = (TODAY - dt.timedelta(days=d)).isoformat()
                for h in (11, 12, 15):
                    db.execute("INSERT INTO usage VALUES (?,?,?,?,?,?,?,?,?)",
                               (day, h, "pc1", "YouTube", "youtube.com", NU.PERSONAL, 0, 9 * 10**8, 1))
                    db.execute("INSERT INTO usage VALUES (?,?,?,?,?,?,?,?,?)",
                               (day, h, "pc2", "Tally", "tally.com", NU.WORK, 0, 10**8, 1))
                    db.execute("INSERT INTO usage VALUES (?,?,?,?,?,?,?,?,?)",
                               (day, h, "pc3", "Gmail", "mail.google.com", NU.WORK, 0, 10**8, 1))
        titles = [i["title"] for i in self.store.insights()]
        self.assertTrue(any(t.startswith("Busiest hours") for t in titles), titles)
        self.assertTrue(any("is not work" in t for t in titles), titles)
        self.assertTrue(any("alone uses" in t for t in titles), titles)
        busy = next(i for i in self.store.insights() if i["title"].startswith("Busiest hours"))
        self.assertIn("YouTube", busy["text"])
        self.assertEqual(busy["sev"], "warning")       # YouTube's main category (by traffic) is personal

    def test_empty_history_still_says_learning(self):
        self.assertEqual(self.store.insights()[0]["title"], "Still learning")


class CompactKeepsTotals(Base):
    def test_old_hourly_detail_is_rolled_up_with_the_same_totals(self):
        seed(self.store, devs=6, days=50, combos=6)
        per_day = "SELECT day, SUM(up), SUM(down), SUM(flows) FROM usage GROUP BY day ORDER BY day"
        before = self.q(per_day)
        act_b = self.q("SELECT day, dev, app, SUM(minutes) FROM active GROUP BY day, dev, app ORDER BY 1, 2, 3")
        vis_b = self.q("SELECT day, dev, site, SUM(n) FROM visits GROUP BY day, dev, site ORDER BY 1, 2, 3")
        site_b = self.q("SELECT day, dev, app, site, SUM(up+down) FROM usage GROUP BY 1, 2, 3, 4 ORDER BY 1, 2, 3, 4")
        rows_b = self.q("SELECT COUNT(*) FROM usage")[0][0]
        recent = (TODAY - dt.timedelta(days=10)).isoformat()
        recent_b = self.q("SELECT * FROM usage WHERE day >= ? ORDER BY 1, 2, 3, 4, 5", (recent,))
        today_b = self.store.summary(1)

        done = []
        while True:            # max_days per run: the app calls it hourly; here until nothing is left
            got = self.store.compact(detail_days=35)
            if not got:
                break
            self.assertLessEqual(len(got), 10)
            done += got
        self.assertEqual(len(done), 50 - 36)   # days 36..49 ago are older than 35 days

        self.assertEqual(self.q(per_day), before)                       # nothing lost, per day
        self.assertEqual(self.q("SELECT day, dev, app, SUM(minutes) FROM active GROUP BY day, dev, app "
                                "ORDER BY 1, 2, 3"), act_b)
        self.assertEqual(self.q("SELECT day, dev, site, SUM(n) FROM visits GROUP BY day, dev, site "
                                "ORDER BY 1, 2, 3"), vis_b)
        self.assertEqual(self.q("SELECT day, dev, app, site, SUM(up+down) FROM usage GROUP BY 1, 2, 3, 4 "
                                "ORDER BY 1, 2, 3, 4"), site_b)
        self.assertLess(self.q("SELECT COUNT(*) FROM usage")[0][0], rows_b)
        # an old day is one row per device + app + site now
        old = (TODAY - dt.timedelta(days=45)).isoformat()
        self.assertEqual(self.q("SELECT COUNT(*) FROM usage WHERE day=?", (old,))[0][0],
                         self.q("SELECT COUNT(*) FROM (SELECT DISTINCT dev, app, site FROM usage WHERE day=?)",
                                (old,))[0][0])
        # recent days keep every hour, and today's view is the same
        self.assertEqual(self.q("SELECT * FROM usage WHERE day >= ? ORDER BY 1, 2, 3, 4, 5", (recent,)), recent_b)
        self.assertEqual(self.store.summary(1), today_b)
        # logged, and never redone
        log = open(os.path.join(self.dir, "usage-compact.log"), encoding="utf-8").read()
        self.assertIn("rolled up", log)
        self.assertIn(old, log)
        self.assertEqual(self.store.compact(detail_days=35), [])

    def test_rows_on_disk_stay_bounded_as_days_go_by(self):
        seed(self.store, devs=4, days=45, combos=5, same_apps=True)
        old_q = ("SELECT COUNT(*) FROM usage WHERE day < ?", ((TODAY - dt.timedelta(days=35)).isoformat(),))
        old_before = self.q(*old_q)[0][0]
        while self.store.compact(detail_days=35):
            pass
        old_after = self.q(*old_q)[0][0]
        # a rolled-up day holds one row per device + app/site (4 x 5), not one per office hour as well
        self.assertEqual(old_after, 9 * 4 * 5)
        self.assertEqual(old_before, 10 * old_after)
        # and nothing older than KEEP_DAYS stays at all (the flush trims it), so the file stops growing
        self.assertEqual(NU.KEEP_DAYS, 120)
        self.assertLess(NU.DETAIL_DAYS, NU.KEEP_DAYS)


class CacheRespectsChoices(Base):
    def test_cached_reuses_and_a_category_change_invalidates(self):
        calls = []

        def fn():
            calls.append(1)
            return len(calls)
        self.assertEqual(self.store.cached("k", fn), 1)
        self.assertEqual(self.store.cached("k", fn), 1)
        self.store.set_category("app", "YouTube", NU.WORK)
        self.assertEqual(self.store.cached("k", fn), 2)
        self.store.set_trusted("Acronis")
        self.assertEqual(self.store.cached("k", fn), 3)
        self.assertEqual(self.store.cached("k", fn, max_age=0), 4)


class _Var:
    def __init__(self, v=""):
        self.v = v

    def get(self):
        return self.v

    def set(self, v):
        self.v = v


class TabNeverReadsOnTheUiThread(Base):
    def test_refresh_returns_at_once_and_reads_in_a_worker(self):
        try:
            import nd_tabs
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"nd_tabs not importable here: {e}")
        seed(self.store, devs=5, days=3, combos=4)
        ui = threading.current_thread()
        seen = []
        real_summary, real_ins = self.store.summary, self.store.insights

        def slow_summary(*a, **k):
            seen.append(threading.current_thread())
            time.sleep(0.5)                  # a big office's history read
            return real_summary(*a, **k)

        def ins(*a, **k):
            seen.append(threading.current_thread())
            return real_ins(*a, **k)
        self.store.summary, self.store.insights = slow_summary, ins

        class App:
            pass
        app = App()
        app.usage, app.q = self.store, queue.Queue()
        tab = nd_tabs.UsageTab.__new__(nd_tabs.UsageTab)
        tab.app, tab.US, tab.last = app, NU, None
        tab.var_period, tab.var_dev, tab.var_kpi = _Var("Today"), _Var("All devices"), _Var("")
        applied = []
        tab._apply = lambda names, devkeys, s, ins_, big=None: applied.append((names, devkeys, s, ins_))

        t = time.time()
        tab.refresh()
        tab.refresh()                        # a second click while reading: merged, not a second thread now
        self.assertLess(time.time() - t, 0.3)
        self.assertEqual(tab.var_kpi.get(), "Loading usage...")
        kind, fn = app.q.get(timeout=20)
        self.assertEqual(kind, "call")
        self.assertTrue(seen and all(th is not ui for th in seen))
        fn()                                 # what the window's queue pump does, on the UI thread
        self.assertEqual(len(applied), 1)
        names, devkeys, s, ins_ = applied[0]
        self.assertIn("All devices", devkeys)
        self.assertEqual(len(s["devices"]), 5)
        self.assertTrue(ins_)
        # the merged click runs one more read (with the latest choice) after the first ends
        kind, fn = app.q.get(timeout=20)
        fn()
        self.assertEqual(len(applied), 2)
        self.assertTrue(app.q.empty())

    def test_a_failed_read_does_not_leave_the_tab_loading(self):
        try:
            import nd_tabs
        except Exception as e:  # noqa: BLE001
            self.skipTest(f"nd_tabs not importable here: {e}")

        def boom(*a, **k):
            raise sqlite3.OperationalError("database is locked")
        self.store.names = boom

        class App:
            pass
        app = App()
        app.usage, app.q = self.store, queue.Queue()
        tab = nd_tabs.UsageTab.__new__(nd_tabs.UsageTab)
        tab.app, tab.US, tab.last = app, NU, None
        tab.var_period, tab.var_dev, tab.var_kpi = _Var("Today"), _Var("All devices"), _Var("")
        tab.refresh()
        app.q.get(timeout=10)[1]()
        self.assertIn("Could not read the usage history", tab.var_kpi.get())
        self.assertFalse(tab._busy)


class UsageTabSource(unittest.TestCase):
    def test_no_history_read_left_on_the_ui_path(self):
        src = open(os.path.join(HERE, "nd_tabs.py"), encoding="utf-8").read()
        cls = src[src.index("class UsageTab:"):src.index("class AppListDialog")]
        ui_part = cls[cls.index("    def _apply("):]
        for call in ("store.summary(", "store.insights(", ".insights()", "usage.names()"):
            self.assertNotIn(call, ui_part, call)
        self.assertIn("threading.Thread(target=self._load", cls)
        nd = open(os.path.join(HERE, "NetworkDoctor.py"), encoding="utf-8").read()
        spike = nd[nd.index("    def _usage_spike_check(self):"):nd.index("    def _usage_spikes_raise(")]
        self.assertIn("threading.Thread(target=work", spike)
        self.assertIn("_usage_compact", nd)


if __name__ == "__main__":
    unittest.main()
