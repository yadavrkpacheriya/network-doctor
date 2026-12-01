# -*- coding: utf-8 -*-
"""The live monitor must never sit at "off" in silence (Rakesh, 1 Dec, right after the 5.3 -> 5.4 update:
"why live monitor off"). Tk swallows an exception thrown inside an `after` callback, so a failed start left
self.mon = None, the header showing the start-up text for ever, and no storm / malware / passkey detection -
with nothing written anywhere to say why."""
import os
import sys
import time
import types
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def _app():
    try:
        import NetworkDoctor as ND
    except ImportError as e:                      # no Tk on this machine
        raise unittest.SkipTest(str(e))
    logs, after, sets = [], [], []

    class Var:
        def __init__(self):
            self.v = ""

        def set(self, v):
            self.v = v
            sets.append(v)

        def get(self):
            return self.v

    app = types.SimpleNamespace(mon=None, mon_error="", mon_error_fatal=False, mon_user_stopped=False,
                                _mon_tries=0, _mon_retry_t=0.0, var_mon=Var(), started=[],
                                _health_log=lambda *a: logs.append(a),
                                after=lambda ms, fn: after.append((ms, fn)))
    app.ND = ND
    app.start_monitor = lambda: ND.App.start_monitor(app)      # the watchdog calls it through the instance
    app._monitor_failed = lambda e: ND.App._monitor_failed(app, e)
    app.logs, app.after_calls, app.sets = logs, after, sets
    return app


class StartFailure(unittest.TestCase):
    def test_the_reason_is_shown_logged_and_retried(self):
        app = _app()
        ND = app.ND
        app._start_monitor = lambda: (_ for _ in ()).throw(OSError("Npcap not installed"))
        ND.App.start_monitor(app)
        self.assertIn("Npcap not installed", app.var_mon.get())
        self.assertIn("not running", app.var_mon.get())
        self.assertEqual(app.logs[0][0], "Live monitor")
        self.assertIn("could not start", app.logs[0][2])
        self.assertEqual(len(app.after_calls), 1)                 # it will try again by itself
        self.assertEqual(app.after_calls[0][0], 5000)
        for expect in (15000, 45000, 135000, 300000, 300000):     # backing off, never slower than every 5 min
            ND.App.start_monitor(app)
            self.assertEqual(app.after_calls[-1][0], expect)
        self.assertEqual((len(app.after_calls), app._mon_tries), (6, 6))
        ND.App.start_monitor(app)                                 # from here the tick watchdog takes over
        self.assertEqual((len(app.after_calls), app._mon_tries), (6, 7))

    def test_a_good_start_clears_the_error(self):
        app = _app()
        ND = app.ND
        app._start_monitor = lambda: setattr(app, "mon", types.SimpleNamespace(running=True))
        ND.App.start_monitor(app)
        self.assertEqual(app.var_mon.get(), "")
        ND.App._monitor_watchdog(app)
        self.assertEqual((app.mon_error, app._mon_tries), ("", 0))


class Watchdog(unittest.TestCase):
    def test_it_brings_a_dead_monitor_back_but_not_more_than_once_a_minute(self):
        app = _app()
        ND = app.ND
        app._start_monitor = lambda: app.started.append(time.time())
        ND.App._monitor_watchdog(app)
        self.assertEqual(len(app.started), 1)
        ND.App._monitor_watchdog(app)
        self.assertEqual(len(app.started), 1)                     # not a restart loop
        app._mon_retry_t -= 61
        ND.App._monitor_watchdog(app)
        self.assertEqual(len(app.started), 2)

    def test_it_leaves_a_monitor_the_user_stopped_alone(self):
        app = _app()
        ND = app.ND
        app._start_monitor = lambda: app.started.append(1)
        app.mon_user_stopped = True
        ND.App._monitor_watchdog(app)
        self.assertEqual(app.started, [])
        app.mon_user_stopped, app.mon_error_fatal = False, True
        ND.App._monitor_watchdog(app)
        self.assertEqual(app.started, [])

    def test_a_monitor_that_stopped_on_its_own_is_restarted(self):
        app = _app()
        ND = app.ND
        app.mon = types.SimpleNamespace(running=False)
        app._start_monitor = lambda: app.started.append(1)
        ND.App._monitor_watchdog(app)
        self.assertEqual(len(app.started), 1)


class Silence(unittest.TestCase):
    def test_a_failed_ui_callback_is_written_down(self):
        import tempfile
        import nd_core as core
        ND = _app().ND
        old = core.DATA_DIR
        core.DATA_DIR = tempfile.mkdtemp()
        try:
            logs = []
            app = types.SimpleNamespace(_health_log=lambda *a: logs.append(a))
            try:
                raise ValueError("something in a button handler")
            except ValueError as e:
                ND.App._ui_error(app, type(e), e, e.__traceback__)
            self.assertEqual(logs[0][0], "App error")
            self.assertIn("something in a button handler", logs[0][2])
            with open(os.path.join(core.DATA_DIR, "errors.log"), encoding="utf-8") as f:
                body = f.read()
            self.assertIn("ValueError: something in a button handler", body)
            self.assertIn("Traceback", body)
        finally:
            core.DATA_DIR = old

    def test_it_never_throws_from_inside_the_error_handler(self):
        ND = _app().ND
        app = types.SimpleNamespace(_health_log=lambda *a: (_ for _ in ()).throw(RuntimeError("log is broken")))
        ND.App._ui_error(app, ValueError, ValueError("x"), None)       # must not raise


if __name__ == "__main__":
    unittest.main()
