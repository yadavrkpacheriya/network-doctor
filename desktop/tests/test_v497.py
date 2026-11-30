# -*- coding: utf-8 -*-
"""4.97 regressions (Rakesh, 30 Nov): pages cut off by a scroll area inside a scroll area, the same alert listed
13 times, and an update that left the app closed."""
import os
import tempfile
import sys
import time
import unittest

import nd_alerts as AL
import nd_update as U


def test_recurring_open_alert_is_one_row_with_a_count():
    with tempfile.TemporaryDirectory() as d:
        log = AL.AlertLog(os.path.join(d, "alerts.json"))
        t0 = time.time() - 6 * 3600
        text = "The DHCP pool is almost full - new devices may get no address."
        for h in range(6):                                  # comes back every hour for six hours
            log.add("warning", text, "Access guard", now=t0 + h * 3600)
        rows = [x for x in log.items if x["text"] == text]
        assert len(rows) == 1 and rows[0]["count"] == 6 and rows[0]["status"] == "open"
        log.set_status({rows[0]["id"]}, "fixed", "test")
        log.add("warning", text, "Access guard", now=t0 + 9 * 3600)     # fixed long ago, then really back
        assert len([x for x in log.items if x["text"] == text]) == 2


def test_old_duplicate_open_rows_are_merged_when_the_log_is_loaded():
    import json
    with tempfile.TemporaryDirectory() as d:
        p = os.path.join(d, "alerts.json")
        rows = [{"id": str(i), "t": 100 + i, "last": 100 + i, "sev": "warning", "text": "same problem",
                 "prio": 2, "kind": "dhcp_full", "title": "x", "fix": "y", "ip": "", "count": 2, "status": "open"}
                for i in range(5)]
        rows.append(dict(rows[0], id="9", text="same problem", status="fixed"))
        rows.append(dict(rows[0], id="10", text="another problem"))
        json.dump(rows, open(p, "w"))
        log = AL.AlertLog(p)
        same = [x for x in log.items if x["text"] == "same problem" and x["status"] == "open"]
        assert len(same) == 1 and same[0]["count"] == 10 and same[0]["id"] == "4"
        assert same[0]["t"] == 100 and same[0]["last"] == 104
        assert len(log.items) == 3                           # the fixed one and the other problem are untouched


def test_failed_update_swap_reopens_the_old_version():
    """The helper script must start the app again when it cannot replace the program file - never leave it
    closed (the office PC app was gone for 16 minutes and the phone could not reach it)."""
    written = {}

    def fake_popen(cmd, **kw):
        with open(cmd[-1], encoding="ascii") as f:
            written["bat"] = f.read()
        os.remove(cmd[-1])
    real = U.subprocess.Popen
    U.subprocess.Popen = fake_popen
    try:
        U.apply_exe(os.path.join(tempfile.gettempdir(), "new.exe"), ["--updated-from", "4.96"])
    finally:
        U.subprocess.Popen = real
    bat = written["bat"]
    fail = bat[bat.index("could not replace"):bat.index(":done")]
    assert 'start ""' in fail and "--update-failed" in fail            # reopened after a failed swap
    assert "--updated-from 4.96" in bat[bat.index(":done"):]            # normal path unchanged


def _tk():
    if sys.platform == "darwin":            # the app's screens are tested on Windows and Linux
        raise unittest.SkipTest("Tk layout is checked on Windows/Linux")
    try:
        import tkinter as tk
        root = tk.Tk()
    except Exception:                       # no Tk or no display on this machine
        raise unittest.SkipTest("no display")
    root.geometry("900x600+0+0")
    return tk, root


def test_scroll_area_fills_the_page_and_reports_nesting():
    tk, root = _tk()
    try:
        import nd_tabs
        from tkinter import ttk
        nd_tabs.install_wheel_router(root)
        page = ttk.Frame(root)
        page.pack(fill="both", expand=True)
        inner = nd_tabs.scroll_area(page)
        box = tk.Text(inner, height=3)
        box.pack(fill="both", expand=True)                  # short content that wants to fill the page
        for _ in range(30):
            root.update()
            time.sleep(0.02)
        assert box.winfo_height() > 400                     # it fills the 600 px page (was 265 px when nested)
        assert nd_tabs.layout_problems(page) == []
        # the 4.89-4.96 bug: a second scroll area inside the first one collapses - the self-test must say so
        bad = ttk.Frame(root)
        outer = nd_tabs.scroll_area(bad)

        def old_style(parent):                              # what a nested page looked like before the fix
            cv = tk.Canvas(parent)
            sb = ttk.Scrollbar(parent, command=cv.yview)
            cv.configure(yscrollcommand=sb.set)
            cv.pack(side="left", fill="both", expand=True)
            return cv
        cv2 = old_style(outer)
        page.pack_forget()
        bad.pack(fill="both", expand=True)
        for _ in range(30):
            root.update()
            time.sleep(0.02)
        assert cv2.winfo_height() >= 400                    # the new scroll_area gives nested content full height
        assert nd_tabs.layout_problems(bad) == []
    finally:
        root.destroy()


def test_wheel_target_picks_the_page_unless_a_list_can_scroll():
    tk, root = _tk()
    try:
        import nd_tabs
        from tkinter import ttk
        page = ttk.Frame(root)
        page.pack(fill="both", expand=True)
        inner = nd_tabs.scroll_area(page)
        for i in range(60):
            ttk.Label(inner, text=f"row {i}").pack()
        small = ttk.Treeview(inner, height=3)
        small.pack()
        small.insert("", "end", text="only row")            # shows everything: nothing to scroll inside it
        big = ttk.Treeview(inner, height=3)
        big.pack()
        for i in range(50):
            big.insert("", "end", text=str(i))
        for _ in range(30):
            root.update()
            time.sleep(0.02)
        kind, w = nd_tabs.wheel_target(inner.winfo_children()[0])
        assert kind == "canvas" and w.winfo_class() == "Canvas"
        assert nd_tabs.wheel_target(small)[0] == "canvas"   # passes the wheel on to the page
        assert nd_tabs.wheel_target(big)[0] == "native"     # scrolls itself first
    finally:
        root.destroy()


def load_tests(loader, tests, pattern):
    """The CI runs `unittest discover`, which ignores plain test functions - hand them over here."""
    mod = sys.modules[__name__]
    suite = unittest.TestSuite()
    for name in sorted(dir(mod)):
        if name.startswith("test_") and callable(getattr(mod, name)):
            suite.addTest(unittest.FunctionTestCase(getattr(mod, name), description=name))
    return suite
