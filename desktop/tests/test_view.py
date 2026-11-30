# -*- coding: utf-8 -*-
"""Table / list view for every table, per tab or for the whole app (Rakesh, 30 Nov: "add list and table mode
for each menus and tabs ... option for change in single current tab or full app")."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import nd_view as V  # noqa: E402


class Line(unittest.TestCase):
    def test_a_record_becomes_one_readable_line(self):
        line = V.line_for("ACCOUNTS-PC", ["1", "Online", "192.168.0.48", "", "-", "Dell"],
                          ["Sr", "Status", "IP", "Department", "Location", "Maker"])
        self.assertTrue(line.startswith("ACCOUNTS-PC"))
        self.assertIn("Status: Online", line)
        self.assertIn("IP: 192.168.0.48", line)
        self.assertNotIn("Department", line)        # empty fields are left out
        self.assertNotIn("Location", line)          # a bare "-" is nothing to show
        self.assertEqual(line.count(V.SEP), 4)

    def test_edges(self):
        self.assertEqual(V.line_for("Just a group header", [], []), "Just a group header")
        self.assertEqual(V.line_for("", ["x"], ["Col"]), "Col: x")
        self.assertEqual(V.line_for("", [], []), "")
        self.assertIn("B: 2", V.line_for("n", ["1", "2"], ["A", "B"]))
        self.assertEqual(V.line_for("n", ["1", "2", "3"], ["A"]), "n" + V.SEP + "A: 1")   # extra values ignored


class Choice(unittest.TestCase):
    def setUp(self):
        V._mode.clear()
        V._mode["__all__"] = V.TABLE

    def test_one_tab_or_the_whole_app(self):
        V.set_mode(V.LIST, "devices")
        self.assertEqual(V.mode_for("devices"), V.LIST)
        self.assertEqual(V.mode_for("alerts"), V.TABLE)        # other tabs untouched
        V.set_mode(V.LIST)                                     # whole app
        self.assertEqual(V.mode_for("alerts"), V.LIST)
        self.assertEqual(V.mode_for("anything-new"), V.LIST)
        V.set_mode(V.TABLE, "alerts")
        self.assertEqual(V.mode_for("alerts"), V.TABLE)
        self.assertEqual(V.mode_for("devices"), V.LIST)
        V.set_mode("nonsense", "devices")                      # ignored, nothing changes
        self.assertEqual(V.mode_for("devices"), V.LIST)

    def test_saved_and_loaded(self):
        V.set_mode(V.LIST, "cameras")
        saved = V.modes()
        V._mode.clear()
        V._mode["__all__"] = V.TABLE
        V.load(saved)
        self.assertEqual(V.mode_for("cameras"), V.LIST)
        V.load({"x": "silly", 7: "list", "ok": "list"})        # rubbish in settings is skipped
        self.assertEqual(V.mode_for("x"), V.TABLE)
        self.assertEqual(V.mode_for("ok"), V.LIST)
        V.load("not a dict")
        self.assertIn("__all__", V.modes())


class OnARealTree(unittest.TestCase):
    def setUp(self):
        try:
            import tkinter as tk
            from tkinter import ttk
            self.root = tk.Tk()
        except Exception as e:                  # no Tk or no display on this machine
            raise unittest.SkipTest(str(e))
        self.tv = ttk.Treeview(self.root, columns=("ip", "status"), show="tree headings")
        self.tv.heading("#0", text="Name")
        for c, h in (("ip", "IP"), ("status", "Status")):
            self.tv.heading(c, text=h)
        V.register(self.tv, ["IP", "Status"], "Name")
        self.g = self.tv.insert("", "end", text="Computers")
        self.a = self.tv.insert(self.g, "end", text="PC-1", values=("192.168.0.5", "Online"))
        V._mode.clear()
        V._mode["__all__"] = V.TABLE

    def tearDown(self):
        self.root.destroy()

    def test_switching_back_and_forth_keeps_the_data(self):
        V.apply_to(self.tv, V.LIST)
        self.assertEqual(self.tv.item(self.a, "text"), "PC-1" + V.SEP + "IP: 192.168.0.5" + V.SEP + "Status: Online")
        self.assertEqual(self.tv.item(self.g, "text"), "Computers")       # a group header stays as it is
        self.assertEqual(tuple(self.tv.cget("displaycolumns")), ())       # no columns while in list view
        self.assertEqual(self.tv.set(self.a, "ip"), "192.168.0.5")        # the values are still there
        V.apply_to(self.tv, V.TABLE)
        self.assertEqual(self.tv.item(self.a, "text"), "PC-1")
        self.assertEqual(tuple(self.tv.cget("displaycolumns")), ("ip", "status"))
        self.assertEqual(self.tv.heading("#0", "text"), "Name")

    def test_rows_added_while_in_list_view_are_written_as_lines(self):
        V.apply_to(self.tv, V.LIST)
        b = self.tv.insert("", "end", text="PC-2", values=("192.168.0.6", "Offline"))
        self.assertIn("IP: 192.168.0.6", self.tv.item(b, "text"))
        V.apply_to(self.tv, V.TABLE)
        self.assertEqual(self.tv.item(b, "text"), "PC-2")

    def test_a_refresh_that_clears_and_refills_does_not_leak(self):
        V.apply_to(self.tv, V.LIST)
        self.tv.delete(self.g)
        self.assertEqual(self.tv._view_text, {})
        row = self.tv.insert("", "end", text="PC-3", values=("192.168.0.7", "Online"))
        self.assertIn("PC-3", self.tv.item(row, "text"))
        V.apply_to(self.tv, V.TABLE)
        self.assertEqual(self.tv.item(row, "text"), "PC-3")

    def test_refresh_puts_every_table_in_its_pages_mode(self):
        V.set_mode(V.LIST, "devices")
        V.refresh(lambda tv: "devices")
        self.assertIn("IP: 192.168.0.5", self.tv.item(self.a, "text"))
        V.refresh(lambda tv: "alerts")              # a page still on table view
        self.assertEqual(self.tv.item(self.a, "text"), "PC-1")
        self.root.destroy()
        V.refresh(lambda tv: "devices")             # a destroyed table is dropped, not an error
        self.assertNotIn(self.tv, V._trees)
        import tkinter as tk
        self.root = tk.Tk()                         # tearDown needs something to destroy


if __name__ == "__main__":
    unittest.main()
