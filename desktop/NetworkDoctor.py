#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Network Doctor - standalone network scanner, live monitor and root-cause tool for Windows, Mac and Linux.

Files: NetworkDoctor.py (this window), nd_core.py (scan engine), nd_monitor.py (monitor / traffic / RCA),
nd_tools.py + nd_tabs.py (tags, map, IP-MAC binding, commands), nd_net.py + nd_toolstab.py (engineer tools).
Build a single exe with Build_NetworkDoctor_EXE.bat.
"""

import csv
import ctypes
import datetime as dt
import html
import ipaddress
import json
import os
import queue
import re
import socket
import subprocess
import sys
import threading
import time
import webbrowser
from collections import Counter, deque

import nd_chat
import nd_core as core
import nd_diag
import nd_snapshot
import nd_theme
import nd_view
import nd_passkey as PK
import nd_pchealth as PH
import nd_confirm as CF
import nd_threatbrain as TBRAIN
import nd_monitor as M
import nd_update as U
import nd_share as SH
import nd_alerts as AL
import nd_auth as AU
import nd_defense as DF
import nd_arpblock as AB
import nd_autofix as AF
import nd_pcautofix as PAF
import nd_brain as BR
import nd_brainpack as BP
import nd_ipfix as IPFIX
import nd_deploy as DP
import nd_threatnews as TN
import nd_sweep as SW
import nd_agent
import nd_protab
import nd_tabs
import nd_tools as T
import nd_net as NT
import nd_toolstab
import nd_routeros as RO
import nd_usage as US
import nd_collect as CL
import nd_endpoint as EP
import nd_home
import nd_bwtab
import nd_sweeptab
import nd_pccare
import nd_telemetry as TL

import tkinter as tk
import tkinter.font as tkfont
from tkinter import ttk, messagebox, filedialog

# a windowed exe has no console: give libraries somewhere harmless to print
if sys.stdout is None:
    sys.stdout = open(os.devnull, "w")
if sys.stderr is None:
    sys.stderr = open(os.devnull, "w")
# sharp text on high-DPI laptop screens (must happen before the first window is created)
if core.IS_WIN:
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass

APP = "Network Doctor"
VERSION = "9.114"
core.VERSION = VERSION  # single source of truth: exported HTML reports (nd_core.export_html) show the real version
SEV_ORDER = {"critical": 0, "warning": 1, "info": 2, "debug": 3}


def warranty_url(maker, serial):
    """The manufacturer's warranty-check page for this PC, with the serial pre-filled where the maker's site
    supports it in the URL (Dell, Lenovo). For makers whose page needs the serial typed/pasted, we return the
    lookup page and the app copies the serial to the clipboard so it's one paste (Rakesh, 15 Dec)."""
    m = (maker or "").lower()
    s = (serial or "").strip()
    import urllib.parse as _u
    q = _u.quote(s)
    if "dell" in m:
        return "https://www.dell.com/support/home/en-in/product-support/servicetag/%s/warranty" % q
    if "lenovo" in m:
        return "https://pcsupport.lenovo.com/in/en/warrantylookup?serialNumber=%s" % q
    if "hp" in m or "hewlett" in m:
        return "https://support.hp.com/in-en/checkwarranty"
    if "asus" in m:
        return "https://www.asus.com/support/warranty-status-inquiry/"
    if "acer" in m:
        return "https://www.acer.com/in-en/support/warranty-info"
    if "msi" in m:
        return "https://account.msi.com/login?redirect=/service/warranty"
    if "microsoft" in m or "surface" in m:
        return "https://account.microsoft.com/devices"
    # unknown maker: a web search for "<maker> warranty check <serial>"
    return "https://www.google.com/search?q=%s" % _u.quote(("%s warranty check %s" % (maker or "", s)).strip())


class _StopDirect(Exception):
    """Internal: stop direct-remote setup early when the office is behind CGNAT (a port-forward can't be reached)."""


def setup_tags(tv):
    tv.tag_configure("cat", font=("Segoe UI", 10, "bold"), background="#eef2f7")
    tv.tag_configure("critical", foreground="#b42318", background="#fdecea")
    tv.tag_configure("warning", foreground="#8a4b00", background="#fff4e0")
    tv.tag_configure("info", foreground="#0b5cad")
    tv.tag_configure("off", foreground="#98a2b3")
    tv.tag_configure("new", foreground="#1f7a3d", background="#e9f9ef")
    tv.tag_configure("unchecked", foreground="#0b5cad", background="#e6f0fb")
    tv.tag_configure("pass", foreground="#1f7a3d")
    tv.tag_configure("fail", foreground="#b42318", background="#fdecea")
    tv.tag_configure("warn", foreground="#8a4b00")
    tv.tag_configure("skip", foreground="#98a2b3")
    tv.tag_configure("hot", foreground="#5b21b6", background="#f3ecff")


def tree_sort(tv, col, heads):
    """Click-a-column-header sort, shared by every list in the app. Ascending on the first click of a column,
    descending on a second click of the same one; only ever reorders the rows currently attached (a
    filtered-out row stays filtered out), and shows a small arrow on the active column so sorted-by is never
    a guess."""
    rev = not tv._sort["rev"] if tv._sort["col"] == col else False
    tv._sort["col"], tv._sort["rev"] = col, rev
    tree_resort(tv)
    for c, base in heads.items():
        tv.heading(c, text=base + ((" ▼" if rev else " ▲") if c == col else ""))


def tree_resort(tv):
    """Put the rows back in the order of the column last clicked (nothing when no column was). A grouped list
    (All devices: a heading row per category with the devices under it) keeps its groups and sorts the rows
    INSIDE each group - sorting only the headings left the devices where they were. Called again after a
    list is redrawn, so a chosen order survives the next scan / refresh."""
    col, rev = tv._sort["col"], tv._sort["rev"]
    if col is None:
        return
    cell = (lambda iid: tv.item(iid, "text")) if col == "#0" else (lambda iid: tv.set(iid, col))
    top = list(tv.get_children(""))
    grouped = any(tv.get_children(i) for i in top)
    for parent in (top if grouped else [""]):
        kids = list(tv.get_children(parent))
        for i, iid in enumerate(T.sorted_order([(iid, cell(iid)) for iid in kids], reverse=rev)):
            tv.move(iid, parent, i)


def tree_filter(tv, query):
    """Free-text "Find" box, shared by every list that opts into search=True in make_tree(): a row is shown
    only while every typed word matches somewhere in it (across every column). Clearing the box shows every
    row again, in the order it was first added - sort order is not remembered across a filter, the same
    simplification nd_sweeptab.py's own Show: filter already makes."""
    cols = tv["columns"]
    rows = [(iid, [tv.item(iid, "text")] + [tv.set(iid, c) for c in cols]) for iid in tv._all_rows if tv.exists(iid)]
    want = T.filtered_rows(rows, query)
    for iid in tv.get_children(""):
        tv.detach(iid)
    for i, iid in enumerate(want):
        tv.reattach(iid, "", i)


def _wire_search(tv):
    """Tracks every row a list ever held (tv._all_rows), even while a filter has hidden some of them, by
    wrapping insert/delete on this one Treeview - so the list's own "clear everything, then redraw" refresh
    (the pattern every page already uses) still clears rows a filter is currently hiding instead of leaking
    them, and a cleared filter can bring every row back."""
    tv._all_rows = []
    real_insert, real_delete = tv.insert, tv.delete

    def _insert(parent="", index="end", **kw):
        iid = real_insert(parent, index, **kw)
        tv._all_rows.append(iid)
        return iid

    def _delete(*iids):
        ids = set(iids)
        if ids == set(tv.get_children("")):
            ids = set(tv._all_rows)  # a filter may be hiding rows "get_children()" can't see - drop those too
        real_delete(*ids)
        tv._all_rows = [i for i in tv._all_rows if i not in ids]

    tv.insert, tv.delete = _insert, _delete


def _dpdp_assessments(reports):
    """Build the DPDP per-PC assessments keyed by STABLE machine_id, not name, so one physical machine keeps a single
    DPDP row across a RENAME or a REPLACEMENT (Rakesh, 17 Dec: PCs get swapped/renamed for DPDP - it must stay smooth).
    The newest report for each machine wins (current name/OS after a rename); a PC with no machine_id (very old agent)
    falls back to its hostname. Returns [(hostname, assess_result)]."""
    import nd_dpdp
    by_id, order = {}, []
    for d in reports:
        host = (d.get("hostname") or "").strip()
        if not host:
            continue
        mid = str(d.get("machine_id") or (d.get("hw") or {}).get("machine_id") or "").strip().lower()
        key = mid or ("name:" + host.upper())
        prev = by_id.get(key)
        if prev is None:
            order.append(key)
        if prev is None or (d.get("at") or "") >= (prev.get("at") or ""):
            by_id[key] = d
    seen, out = set(), []
    for key in order:
        d = by_id[key]
        host = (d.get("hostname") or "").strip()
        if not host or host.upper() in seen:
            continue
        seen.add(host.upper())
        hw = d.get("hw") if isinstance(d.get("hw"), dict) else {}
        out.append((host, nd_dpdp.assess(hw)))
    return out


# The agent build that first folded Chrome's write-ahead log into the copied History DB. Before it, TODAY's
# visits sit only in History-wal and the read returns nothing - which reads exactly like "the user didn't
# browse", so an old agent must be named rather than letting the message blame the user (Rakesh, 19 Dec:
# "browser history etc are still not getting").
HIST_WAL_AGENT = (2, 9, 46)


def _agent_too_old_for_history(me):
    """('2.9.44', True) when this PC's agent predates the WAL fix; ('', False) when it is new enough/unknown."""
    try:
        ver = str((me or {}).get("agent") or (me or {}).get("version") or "").strip()
        if not ver:
            return "", False
        return ver, tuple(int(x) for x in (ver.split(".") + ["0", "0"])[:3]) < HIST_WAL_AGENT
    except Exception:  # noqa: BLE001 - an odd version string must never break the page
        return "", False


def _hist_blank_msg(me):
    """Why a PC's browser history is blank, from the agent's own diagnostic (agent 2.9.44+). Turns a bare 'nothing
    here' into a concrete cause so a fleet-wide blank is debuggable (Rakesh, 17 Dec)."""
    d = (me or {}).get("hist_diag") or {}
    ver, old = _agent_too_old_for_history(me)
    too_old = ("This PC's agent is %s. Today's browsing lives in Chrome's write-ahead log, which only agent "
               "%s+ folds in - until this PC updates, its history reads as empty however much the user browses. "
               "Right-click the PC > Update agent (or Fixer AI > Fix everything + update agents)."
               % (ver, ".".join(str(x) for x in HIST_WAL_AGENT)))
    if not d:
        return too_old if old else (
            "No browsing history yet - update this PC's agent to 2.9.44+ (right-click the PC > Update agent), "
            "then it reports Chrome/Edge history on the next cycle.")
    prof, copied, rows, fail = (d.get("profiles", 0), d.get("copied", 0), d.get("rows", 0), d.get("copyfail", 0))
    if prof == 0:
        return "No Chrome/Edge/Brave profile found on this PC (no supported browser installed, or no one signed in yet)."
    if copied == 0 and fail:
        return ("Found %d browser profile(s) but couldn't read the History file (browser had it locked). It retries "
                "every cycle - this usually clears on its own." % prof)
    if rows == 0:
        # The honest answer first: an agent older than the WAL fix ALWAYS reads 0 rows for recent browsing, so
        # saying "nobody browsed" here would be wrong and has wasted days (Rakesh, 19 Dec).
        if old:
            return "Found %d profile(s) and read the History DB, but 0 visits came back. %s" % (prof, too_old)
        return ("Found %d profile(s) and read the History DB, but no visits in the last 7 days. If the user browses "
                "in a different browser or in private/incognito, it won't appear." % prof)
    return "No browsing history in the window yet - it fills in on the next agent cycle."


def make_tree(parent, cols, heads, widths, first, height=None, selectmode="browse", search=False, sr=False):
    if sr:   # a serial-number column that numbers rows per group automatically (devices / sites lists)
        cols = ("sr",) + tuple(cols)
        heads = ("Sr",) + tuple(heads)
        widths = (44,) + tuple(widths)
    if search:
        bar = ttk.Frame(parent)
        bar.pack(fill="x")
        ttk.Label(bar, text="Find:").pack(side="left")
        var_q = tk.StringVar()
        ttk.Entry(bar, textvariable=var_q, width=28).pack(side="left", padx=(4, 0))
    fr = ttk.Frame(parent)
    fr.pack(fill="both", expand=True)
    kw = {"height": height} if height else {}
    tv = ttk.Treeview(fr, columns=cols, show="tree headings" if first else "headings", selectmode=selectmode, **kw)
    tv._sort = {"col": None, "rev": False}
    head_text = {}
    if first:
        tv.heading("#0", text=first[0])
        tv.column("#0", width=first[1], stretch=False)
        head_text["#0"] = first[0]
    for c, h, w in zip(cols, heads, widths):
        tv.heading(c, text=h)
        tv.column(c, width=w, stretch=(c == cols[-1]))
        head_text[c] = h
    for c in head_text:
        tv.heading(c, command=lambda c=c: tree_sort(tv, c, head_text))
    ys = ttk.Scrollbar(fr, orient="vertical", command=tv.yview)
    xs = ttk.Scrollbar(fr, orient="horizontal", command=tv.xview)
    tv.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
    tv.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    xs.grid(row=1, column=0, sticky="ew")
    fr.rowconfigure(0, weight=1)
    fr.columnconfigure(0, weight=1)
    setup_tags(tv)
    if sr:
        # auto-number leaf rows per parent; group headers (inserted without values) get a blank Sr and reset
        # nothing. The counters clear whenever the list is cleared (delete), so every refill starts at 1.
        tv._sr = {}
        _ins, _del = tv.insert, tv.delete

        def _ins_sr(parent, index="end", *args, **kw):
            vals = kw.get("values")
            if vals:
                n = tv._sr.get(parent, 0) + 1
                tv._sr[parent] = n
                kw["values"] = (n,) + tuple(vals)
            else:
                kw["values"] = ("",) + tuple(vals or ())
            return _ins(parent, index, *args, **kw)

        def _del_sr(*items):
            tv._sr.clear()
            return _del(*items)

        tv.insert, tv.delete = _ins_sr, _del_sr
    if search:
        _wire_search(tv)
        var_q.trace_add("write", lambda *_a: tree_filter(tv, var_q.get()))
    # Table or list view, per page or for the whole app (nd_view.py). Registering here gives EVERY table in
    # the app both views without touching the pages themselves.
    nd_view.register(tv, list(heads), first[0] if first else "")
    nd_view.apply_to(tv, nd_view.mode_for(_page_of_widget(tv)))
    # EMPTY-STATE overlay (Rakesh, 17 Dec: "no blank white space anywhere"): a centred label shown whenever the
    # table has zero rows, hidden the moment rows appear. Wired once here so EVERY table in the app gets it for free,
    # no per-page code. The label floats over the tree area (place), so it never disturbs layout.
    try:
        empty = tk.Label(fr, text="Nothing to show yet.", fg="#98a2b3", bg="#ffffff", font=("Segoe UI", 10))

        def _toggle_empty():
            try:
                if tv.get_children():
                    empty.place_forget()
                else:
                    empty.place(relx=0.5, rely=0.45, anchor="center")
            except Exception:  # noqa: BLE001
                pass

        _real_ins, _real_del = tv.insert, tv.delete

        def _ins_e(*a, **k):
            r = _real_ins(*a, **k)
            empty.place_forget()
            return r

        def _del_e(*a, **k):
            r = _real_del(*a, **k)
            tv.after(1, _toggle_empty)
            return r

        tv.insert, tv.delete = _ins_e, _del_e
        tv.set_empty_text = lambda s: empty.configure(text=s)
        tv.after(80, _toggle_empty)   # show it at first paint if nothing was inserted
    except Exception:  # noqa: BLE001
        pass
    return tv


def _page_of_widget(w):
    """Which page (nav key) a widget sits on - walk up until a frame the SectionNav created."""
    app = w.winfo_toplevel()
    nav = getattr(app, "nav", None)
    if nav is None:
        return ""
    by_id = {str(f): k for k, f in nav.pages.items()}
    cur = w
    for _ in range(40):
        name = str(cur)
        if name in by_id:
            return by_id[name]
        parent = cur.winfo_parent()
        if not parent or parent == ".":
            return ""
        cur = cur.nametowidget(parent)
    return ""


def text_box(parent, **kw):
    fr = ttk.Frame(parent)
    fr.pack(fill="both", expand=True)
    t = tk.Text(fr, wrap="word", font=("Segoe UI", 10), padx=12, pady=10, relief="flat", **kw)
    ys = ttk.Scrollbar(fr, orient="vertical", command=t.yview)
    t.configure(yscrollcommand=ys.set)
    t.grid(row=0, column=0, sticky="nsew")
    ys.grid(row=0, column=1, sticky="ns")
    fr.rowconfigure(0, weight=1)
    fr.columnconfigure(0, weight=1)
    t.tag_configure("h1", font=("Segoe UI", 14, "bold"))
    t.tag_configure("h", font=("Segoe UI", 11, "bold"))
    t.tag_configure("crit", foreground="#b42318", font=("Segoe UI", 10, "bold"))
    t.tag_configure("warn", foreground="#8a4b00", font=("Segoe UI", 10, "bold"))
    t.tag_configure("ok", foreground="#1f7a3d")
    t.tag_configure("mute", foreground="#667085")
    t.tag_configure("mono", font=("Consolas", 10))
    return t


nd_tabs.UI.update(make_tree=make_tree, text_box=text_box, page_of=_page_of_widget)


# ==========================================================================
# Ping window with live graph
# ==========================================================================
class PingWindow(tk.Toplevel):
    def __init__(self, master, ip, name):
        super().__init__(master)
        self.title(f"Ping {name or ''} {ip}")
        self.geometry("720x380")
        self.ip = ip
        self.q = queue.Queue()
        self.res = []
        self.alive = True
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        self.var = tk.StringVar(value="starting...")
        ttk.Label(top, textvariable=self.var, font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Button(top, text="Open in browser", command=lambda: webbrowser.open(f"http://{ip}")).pack(side="right")
        self.cv = tk.Canvas(self, bg="white", height=260, highlightthickness=0)
        self.cv.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        threading.Thread(target=self._run, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.after(300, self._poll)

    def _run(self):
        while self.alive:
            t0 = time.time()
            cmd = core.ping_cmd(self.ip, 1000)
            out = core.run(cmd, 4)
            m = re.search(r"time[=<]\s*([\d.]+)", out)
            self.q.put(float(m.group(1)) if (m and re.search("ttl", out, re.I)) else None)
            time.sleep(max(0.1, 1 - (time.time() - t0)))

    def _poll(self):
        if not self.alive:
            return
        while not self.q.empty():
            self.res.append(self.q.get())
        self.res = self.res[-300:]
        ok = [x for x in self.res if x is not None]
        n = len(self.res)
        if n:
            loss = 100 * (n - len(ok)) / n
            jit = (sum(abs(a - b) for a, b in zip(ok, ok[1:])) / (len(ok) - 1)) if len(ok) > 1 else 0
            self.var.set(f"Sent {n}  Lost {n - len(ok)} ({loss:.0f}%)   " +
                         (f"min {min(ok):.0f} / avg {sum(ok) / len(ok):.1f} / max {max(ok):.0f} ms   jitter {jit:.1f} ms"
                          if ok else "no replies (device off, or its firewall blocks ping)"))
            self._draw()
        self.after(500, self._poll)

    def _draw(self):
        c = self.cv
        c.delete("all")
        w, h = max(c.winfo_width(), 300), max(c.winfo_height(), 150)
        data = self.res[-120:]
        mx = max([x for x in data if x is not None] + [10])
        c.create_text(6, 6, anchor="nw", text=f"{mx:.0f} ms", fill="#667085")
        c.create_line(40, h - 20, w - 8, h - 20, fill="#d0d5dd")
        step = (w - 50) / max(len(data), 1)
        for i, v in enumerate(data):
            x = 42 + i * step
            if v is None:
                c.create_line(x, 20, x, h - 20, fill="#f04438", width=max(1, step - 1))
            else:
                y = h - 20 - (h - 40) * v / mx
                c.create_rectangle(x, y, x + max(1, step - 1), h - 20, fill="#2e90fa", outline="")
        c.create_text(6, h - 16, anchor="nw", text="red = lost", fill="#f04438")

    def _close(self):
        self.alive = False
        try:
            if self.usage:
                self.usage.flush(force=True)
        except Exception:
            pass
        self.destroy()


class CommandWindow(tk.Toplevel):
    """Runs tracert (or any command) and streams the output."""
    def __init__(self, master, title, cmd):
        super().__init__(master)
        self.title(title)
        self.geometry("720x420")
        self.t = text_box(self)
        self.t.configure(font=("Consolas", 10))
        self.q = queue.Queue()
        self.p = None
        self.closed = False
        threading.Thread(target=self._run, args=(cmd,), daemon=True).start()
        self.after(200, self._poll)
        self.protocol("WM_DELETE_WINDOW", self._close)

    def _run(self, cmd):
        try:
            kw = {"creationflags": 0x08000000} if core.IS_WIN else {}
            self.p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace", **kw)
            for line in self.p.stdout:
                self.q.put(line)
            self.q.put("\n[finished]\n")
        except Exception as e:
            self.q.put(f"error: {e}\n")

    def _poll(self):
        if self.closed:
            return
        try:
            while True:
                self.t.insert("end", self.q.get_nowait())
                self.t.see("end")
        except queue.Empty:
            pass
        self.after(200, self._poll)

    def _close(self):
        self.closed = True
        try:
            if self.p and self.p.poll() is None:
                self.p.kill()
        except Exception:
            pass
        self.destroy()


# ==========================================================================
# Device analysis (root cause for one device)
# ==========================================================================
class DeviceWindow(tk.Toplevel):
    def __init__(self, app, d):
        super().__init__(app)
        self.app, self.d = app, d
        self.title(f"Analyse {d['name'] or d['ip']} - {d['ip']}")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(1150, sw - 60)}x{min(760, sh - 100)}+40+30")
        bar = ttk.Frame(self, padding=8)
        bar.pack(fill="x")
        ip = d["ip"]
        ttk.Button(bar, text="Ping (live graph)", command=lambda: PingWindow(app, ip, d["name"])).pack(side="left")
        ttk.Button(bar, text="Open in browser", command=lambda: app.open_web(d)).pack(side="left", padx=4)
        ttk.Button(bar, text="Traceroute", command=lambda: app.trace(d)).pack(side="left")
        if core.IS_WIN:
            ttk.Button(bar, text="Shared folders", command=lambda: subprocess.Popen(["explorer", f"\\\\{ip}"])).pack(side="left", padx=4)
            ttk.Button(bar, text="Remote Desktop", command=lambda: subprocess.Popen(["mstsc", f"/v:{ip}"])).pack(side="left")
        ttk.Button(bar, text="Refresh", command=self.refresh).pack(side="right")
        pw = ttk.PanedWindow(self, orient="vertical")
        pw.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        a, b = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(a, weight=3)
        pw.add(b, weight=2)
        self.t = text_box(a)
        ttk.Label(b, text="Internet destinations of this device (from traffic data)", padding=(0, 4),
                  font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.tv = make_tree(b, ("port", "app", "org", "down", "up", "conns", "risk"),
                            ("Port", "App / service", "Organisation / name", "Download", "Upload", "Conns", "Risk"),
                            (60, 220, 260, 90, 90, 60, 300), first=("Remote address", 140))
        self.ping = None
        threading.Thread(target=self._quick_ping, daemon=True).start()
        self.local_apps = None
        if d.get("self"):
            threading.Thread(target=self._apps, daemon=True).start()
        self.refresh()
        self.after(4000, self._auto)

    def _auto(self):
        if self.winfo_exists():
            self.refresh()
            self.after(8000, self._auto)

    def _quick_ping(self):
        res = []
        for _ in range(10):
            res.append(core.ping(self.d["ip"], 1000))
        self.ping = res

    def _apps(self):
        self.local_apps = M.local_pc_apps()

    def refresh(self):
        d, app = self.d, self.app
        mon = app.mon
        a = M.analyse_device(d, mon, app.orgs)
        typ, ev = M.ip_type(d, mon, app.db, app.raw)
        t = self.t
        y = t.yview()[0]
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", f"{d['name'] or '(no name)'}\n", "h1")
        t.insert("end", f"{d['ip']}   {d.get('mac') or ''}   {d.get('vendor') or ''}\n", "mono")
        t.insert("end", f"Category: {d['category']}  -  {d.get('reason', '')}\n")
        t.insert("end", f"IP address type: ", "h")
        t.insert("end", f"{typ}", "warn" if "tatic" in typ else "ok" if "DHCP" in typ else "mute")
        t.insert("end", f"   ({ev})\n")
        if d.get("ports"):
            t.insert("end", "Open services: " + ", ".join(core.PORTS.get(p, str(p)) for p in d["ports"]) + "\n")
        risky_open = [p for p in d.get("ports", []) if p in (23, 21, 5900)]
        if risky_open:
            t.insert("end", "Insecure services open on the device: " + ", ".join(core.PORTS[p] for p in risky_open) +
                     " - disable them or change default passwords.\n", "warn")
        if self.ping is not None:
            ok = [x for x in self.ping if x is not None]
            t.insert("end", "Ping test (10): ", "h")
            if ok:
                t.insert("end", f"{10 - len(ok)} lost, avg {sum(ok) / len(ok):.1f} ms, max {max(ok):.0f} ms\n",
                         "warn" if len(ok) < 10 or max(ok) > 50 else "ok")
            else:
                t.insert("end", "no replies (device off or blocks ping)\n", "mute")
        t.insert("end", "\nBandwidth\n", "h")
        if not mon or not mon.last_flow:
            t.insert("end", "No traffic data yet. Bandwidth, apps and sites need the router to send traffic data to "
                            "this PC (Setup tab, one time). Until then only the local checks above are available.\n", "mute")
        elif not a["rate"]:
            t.insert("end", "No internet traffic from this device since the monitor started.\n", "ok")
        else:
            r = a["rate"]
            u10, d10 = a.get("last10", (0, 0))
            t.insert("end", f"Now (2 min avg): {M.fmt_rate(r['down_bps'])} download, {M.fmt_rate(r['up_bps'])} upload   "
                            f"-   rank {a['rank'][0]} of {a['rank'][1]} devices\n")
            t.insert("end", f"Last 10 min: {M.fmt_bytes(d10)} down, {M.fmt_bytes(u10)} up   -   since monitor start: "
                            f"{M.fmt_bytes(r['down_total'])} down, {M.fmt_bytes(r['up_total'])} up\n")
        if a["has_flows"]:
            t.insert("end", "\nWhy it uses bandwidth\n", "h")
            for x in a["reasons"]:
                t.insert("end", "  - " + x + "\n")
            t.insert("end", "\nTop apps / services\n", "h")
            tot = sum(b for _, b in a["apps"]) or 1
            for name, b in a["apps"][:8]:
                t.insert("end", f"  {name:<45} {M.fmt_bytes(b):>10}  {b / tot * 100:4.0f}%\n", "mono")
            t.insert("end", "\nSafety check\n", "h")
            if a["risks"]:
                for sev, msg in a["risks"][:12]:
                    t.insert("end", ("  DANGER  " if sev == "critical" else "  CHECK   ") + msg + "\n",
                             "crit" if sev == "critical" else "warn")
            else:
                t.insert("end", f"  No dangerous destinations among {a['distinct']} internet addresses "
                                f"(checked against {app.threat.status}).\n", "ok")
            t.insert("end", "\nNote: HTTPS hides exact web pages; names come from the address owner, its DNS name "
                            "and the port used.\n", "mute")
            if not (app.usage and (app.usage.ip_name or app.usage.dev_ip_name)):
                t.insert("end", "Generic names (Akamai CDN, Google services...) instead of the real site? Website "
                                "names are not being learned yet - turn on Setup > 'Always learn website names' "
                                "(and point the router's DHCP DNS at this PC) to see the real ones.\n", "warn")
        if self.local_apps is not None:
            t.insert("end", "\nPrograms on this PC with internet connections now\n", "h")
            for name, n, ips in self.local_apps[:15]:
                t.insert("end", f"  {name:<35} {n:>3} connection(s)  {', '.join(ips[:3])}\n", "mono")
        t.configure(state="disabled")
        t.yview_moveto(y)
        tv = self.tv
        tv.delete(*tv.get_children())
        for x in a["dests"][:150]:
            tag = (x["risk"][0],) if x["risk"] and x["risk"][0] in ("critical", "warning") else ()
            tv.insert("", "end", text=x["remote"], tags=tag,
                      values=(x["port"], x["app"], x["org"] or x["ptr"], M.fmt_bytes(x["down"]), M.fmt_bytes(x["up"]),
                              x["conns"], x["risk"][1] if x["risk"] else ""))


# ==========================================================================
# main window
# ==========================================================================
PAUSED_REASON = "monitoring paused by IT (open the PC and press Resume monitoring)"


def stale_reasons(down_rows, ping_reasons, is_paused):
    """WHY each stale PC is silent, for the "not reporting" line. A PC whose monitoring IT paused stops reporting
    on purpose, so it says so instead of "agent isn't reporting (restart it)" / "off"; every other PC keeps the
    off-thread ping verdict (agent stopped vs PC off). Pure: is_paused(pc) -> bool. Never raises."""
    out = {}
    for r in down_rows or []:
        pc = r.get("pc")
        if not pc:
            continue
        try:
            paused = bool(is_paused(pc))
        except Exception:  # noqa: BLE001
            paused = False
        if paused:
            out[pc] = PAUSED_REASON
        elif (ping_reasons or {}).get(pc):
            out[pc] = ping_reasons[pc]
    return out


class App(tk.Tk):
    def __init__(self):
        super().__init__()
        self.title(f"{APP} {VERSION}")
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        self.geometry(f"{min(1360, sw - 40)}x{min(820, sh - 80)}+10+10")
        # A sensible floor so the window can't be shrunk small enough to push content and buttons out of reach
        # with no scrollbar (Rakesh, 15 Dec). Kept below small-laptop width so it still fits a 1366x768 screen.
        try:
            self.minsize(min(1040, sw - 40), min(620, sh - 80))
        except Exception:  # noqa: BLE001
            pass
        if core.IS_WIN:
            if sw < 1400:
                try:
                    self.state("zoomed")
                except Exception:
                    pass
        if core.IS_WIN and getattr(sys, "frozen", False):
            try:  # the window and taskbar use the exe's own icon (the same logo as the phone app)
                self.iconbitmap(default=sys.executable)
            except Exception:
                pass
        self.ui_font = nd_theme.apply(self)      # fonts, colours, spacing for the whole app (nd_theme.py)
        self.q = queue.Queue()
        self.stop_ev = threading.Event()
        # Mirror device tags (camera/NVR/DVR names, departments) to the shared folder so a reinstall or PC wipe never
        # loses them - they restore automatically on the next clean install (Rakesh, 17 Dec). Set BEFORE load_db so a
        # fresh/empty DB can pull them back.
        try:
            core.set_tag_mirror_dir(EP.reports_dir(self._settings().get("endpoint_dir") or ""))
        except Exception:  # noqa: BLE001
            pass
        self.db = core.load_db()
        try:
            import nd_nvrseed
            nd_nvrseed.apply(self.db)        # built-in channel maps for recorders whose web API is encrypted
            core.set_recorders_from_db(self.db)   # so recorders list apart from cameras from the first draw
        except Exception:  # noqa: BLE001
            pass
        self.oui = {}
        self.raw = None
        try:
            self.usage = US.UsageStore(os.path.join(core.DATA_DIR, "usage.db"))
        except Exception:
            self.usage = None
        try:   # recorders: which seconds the app itself received, so a recorder's copy is never counted twice
            self.cov = CL.Coverage(self.usage.path) if self.usage else None
        except Exception:
            self.cov = None
        self._rec_importer = None
        self._rec_busy = False
        self._rec_t = 0
        self._rec_last = {}
        self._dns_poll_t = 0
        self.devices, self.issues, self.checks = [], [], []
        # Detecting the real network runs "route print" (a subprocess that can take seconds when the PC is busy),
        # which used to block BEFORE the window drew - the app showed a blank white screen and felt like it would
        # not open (Rakesh, 15 Dec). Start with safe defaults so the UI paints instantly; _detect_network_bg()
        # fills in the real gateway/IP a moment later and updates the Scan box.
        self.gw, self.lip = None, "192.168.0.1"
        self.net = "192.168.0.0/24"
        self.threat = M.ThreatIntel()
        self.orgs = M.OrgLookup()
        self.mon = None
        self.mon_error = ""
        self.mon_error_fatal = False
        self.mon_user_stopped = False
        self._mon_tries = 0
        self._mon_retry_t = 0.0
        self.ev_seen = 0
        self.rca_cache = None
        self.selected_device = None
        self.tabs = {}
        self._nb_count = 0
        self._auto_init()
        self.watch_state = {}
        self._mass_cool = 0.0   # time.time() of the last "mass disconnect" alert (15 min cooldown while it persists)
        self.watch_wake = threading.Event()
        self.alive = True
        self.report_callback_exception = self._ui_error
        self._build()
        try:
            self.update_idletasks()      # paint the real UI immediately instead of a blank white window
        except Exception:  # noqa: BLE001
            pass
        self.after(10, self._detect_network_bg)   # find the real gateway/IP off the first paint
        self.after(100, self._poll)
        self.after(2000, self._tick)
        self.after(30000, self._auto_backup_check)  # 3-day auto-backup (checks shortly after start, then every 6h)
        threading.Thread(target=self._bg_load, daemon=True).start()
        self.last_scan_t = 0
        self.after(800, self.start_monitor)
        self.snapshot_t = 0
        self.after(300, self._snapshot_restore)   # the last scan's lists at once; the scan below refreshes them
        self.after(2500, self.start_scan)
        U.cleanup_leftovers()
        self.share = None
        self.rd = None            # nd_remotedesktop.RemoteDesktop, created when the share server starts
        if self.var_share.get() or self._settings().get("reports_enabled"):
            self.after(1200, self._ensure_share)
        if self._settings().get("dnsfilter_always_on"):
            self.after(1500, lambda: self.dns_filter_start(announce=False))
        self._self_inv_t = time.time() - 86400 + 45  # this PC's own inventory 45 s after start, then daily
        self.after(20000, self._daily_update)  # checks now only if today's 15:00 check was missed
        self.after(3000, self._after_update_note)
        threading.Thread(target=self._watch_loop, daemon=True).start()
        self.protocol("WM_DELETE_WINDOW", self._on_close_button)
        if "--minimized" in sys.argv:  # started automatically at login
            self.after(600, self.iconify)

    def _detect_network_bg(self):
        """Find the real gateway / local IP off the main thread (route print can take seconds when the PC is
        busy) and update the Scan box once known, so the window opens instantly instead of waiting on it."""
        def work():
            try:
                gw, lip = core.detect_network()
                net = NT.scan_network_for(lip, NT.local_prefix(lip))
            except Exception:  # noqa: BLE001
                try:
                    net = str(ipaddress.ip_network(f"{lip}/24", strict=False))
                except Exception:  # noqa: BLE001
                    gw, lip, net = None, "192.168.0.1", "192.168.0.0/24"
            self.q.put(("netdetect", (gw, lip, net)))
        threading.Thread(target=work, daemon=True).start()

    def _run_bg(self, work, done=None, busy="Working...", status_var=None):
        """Run a slow action OFF the UI thread so the window never freezes (Rakesh, 15 Dec: 'Allow in Firewall'
        froze the whole app for ~2 min). work() runs in a worker and returns a result; done(result) (optional)
        then runs back on the UI thread to show the outcome. While it runs, a short busy line is shown. The user
        can keep scrolling, switch menus and use everything else meanwhile."""
        sv = status_var or getattr(self, "var_status", None)
        if sv is not None and busy:                  # empty busy => silent (e.g. the repeating fix-progress poll)
            try:
                sv.set(busy)
            except Exception:  # noqa: BLE001
                pass

        def runner():
            err = None
            res = None
            try:
                res = work()
            except Exception as e:  # noqa: BLE001
                err = e

            def finish():
                if err is not None:
                    if sv is not None and busy:          # stay silent for background polls (busy="")
                        try:
                            sv.set("Could not finish: %s" % err)
                        except Exception:  # noqa: BLE001
                            pass
                    return
                if done:
                    try:
                        done(res)
                    except Exception:  # noqa: BLE001
                        pass
            self.q.put(("call", finish))
        threading.Thread(target=runner, daemon=True).start()

    def _apply_netdetect(self, data):
        gw, lip, net = data
        self.gw, self.lip, self.net = gw, lip, net
        try:
            if not (self._settings().get("scan_nets") or "").strip():
                self.var_net.set(net)
            self.var_status.set(f"This PC {lip}, gateway {gw}. Press Scan.")
        except Exception:  # noqa: BLE001
            pass

    def _ui_error(self, exc, val, tb):
        """Tk prints a failed button/timer callback to stderr - which goes nowhere in a windowed program, so a
        broken feature just looked "off" (the live monitor, 1 Dec). Everything lands in the health log and in
        errors.log now, with the last frames, so the next one can actually be found."""
        try:
            import traceback
            text = "".join(traceback.format_exception(exc, val, tb))
            where = text.strip().splitlines()[-3:]
            self._health_log("App error", "warning", " | ".join(x.strip() for x in where)[:300])
            with open(os.path.join(core.DATA_DIR, "errors.log"), "a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + " " + VERSION + "\n" + text + "\n")
        except Exception:  # noqa: BLE001
            pass

    def _bg_load(self):
        self.q.put(("scapy", core.scapy_ok()))
        self.oui = core.load_oui(lambda m: self.q.put(("status", m)))
        self.reload_threats(False)

    def reload_threats(self, force):
        self.threat.load(force=force)
        mon = self.mon
        if mon:
            mon.traffic.recheck_all()
        self.q.put(("threat",))

    # ---------------------------------------------------------------- layout
    def _build(self):
        # The scan toolbar + progress + summary live on one white card, so the window has a clear top band
        # instead of controls floating on grey (Rakesh, 30 Nov: "make the app look more better").
        head = tk.Frame(self, bg=nd_theme.CARD, highlightthickness=0)
        head.pack(fill="x")
        self._head = head        # the scan toolbar + progress + summary band; shown on Home only (Rakesh, 17 Dec)
        tk.Frame(head, bg=nd_theme.LINE, height=1).pack(fill="x", side="bottom")
        top = ttk.Frame(head, padding=(12, 10, 12, 6), style="Card.TFrame")
        top.pack(fill="x")
        ttk.Label(top, text="Network", style="CardMuted.TLabel").pack(side="left", padx=(0, 6))
        self.var_net = tk.StringVar(value=self._settings().get("scan_nets") or self.net)
        ttk.Entry(top, textvariable=self.var_net, width=34).pack(side="left", padx=(4, 8))
        self.btn_scan = ttk.Button(top, text="Scan", style="Big.TButton", command=self.start_scan)
        self.btn_scan.pack(side="left")
        self.btn_stop = ttk.Button(top, text="Stop", command=self.stop_scan, state="disabled")
        self.btn_stop.pack(side="left", padx=6)
        self.var_deep = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Deep packet tests", variable=self.var_deep,
                        style="Card.TCheckbutton").pack(side="left", padx=10)
        self.var_fast = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Fast", variable=self.var_fast, style="Card.TCheckbutton").pack(side="left")
        self.var_allranges = tk.BooleanVar(value=self._settings().get("scan_all_ranges", True))
        ttk.Checkbutton(top, text="All IP ranges", variable=self.var_allranges, command=self._save_allranges,
                        style="Card.TCheckbutton").pack(side="left", padx=10)
        self.var_autoinfo = tk.StringVar(value="Auto checks: starting...")
        ttk.Label(top, textvariable=self.var_autoinfo, style="CardMuted.TLabel").pack(side="left", padx=12)
        if core.IS_WIN and not core.is_admin():
            ttk.Button(top, text="Restart as Administrator (full tests)", command=self.elevate).pack(side="right")
        elif core.is_admin():
            ttk.Label(top, text="Admin: full tests", style="Card.TLabel",
                      foreground=nd_theme.OK).pack(side="right")
        else:
            ttk.Label(top, text="Standard tests (IP-conflict rounds need administrator)",
                      style="Card.TLabel", foreground=nd_theme.WARN).pack(side="right")
        self.btn_update = ttk.Button(top, text=f"Update  v{VERSION}", command=self.update_now)
        self.btn_update.pack(side="right", padx=6)
        self.var_mon = tk.StringVar(value="Live monitor: off")
        ttk.Label(top, textvariable=self.var_mon, style="CardMuted.TLabel").pack(side="right", padx=12)

        bar = ttk.Frame(head, padding=(12, 0, 12, 4), style="Card.TFrame")
        bar.pack(fill="x")
        self.pb = ttk.Progressbar(bar, maximum=100)
        self.pb.pack(fill="x", side="left", expand=True)
        self.var_status = tk.StringVar(value="Finding your network..." if self.gw is None
                                        else f"This PC {self.lip}, gateway {self.gw}. Press Scan.")
        ttk.Label(bar, textvariable=self.var_status, width=60, style="CardMuted.TLabel").pack(side="left", padx=12)
        self.var_sum = tk.StringVar(value="")
        ttk.Label(head, textvariable=self.var_sum, padding=(12, 2, 12, 10), style="CardHead.TLabel").pack(fill="x")

        bot = ttk.Frame(self, padding=(12, 6, 12, 10))
        bot.pack(fill="x", side="bottom")
        ttk.Button(bot, text="Export report (HTML)", command=self.exp_html).pack(side="left")
        ttk.Button(bot, text="Export devices (Excel CSV)", command=self.exp_csv).pack(side="left", padx=6)
        ttk.Button(bot, text="Forget offline devices", command=self.forget_offline).pack(side="left")

        self.nav = nd_tabs.SectionNav(self, on_change=self._tab_changed,
                                      mode=self._settings().get("net_mode", "auto"), on_mode=self._net_mode_changed,
                                      simple=bool(self._settings().get("simple_mode", False)))
        nd_tabs.install_wheel_router(self)      # one mouse-wheel handler for every scrolling page in the app
        nd_view.load(self._settings().get("view_modes"))
        self.nav.on_view = self._view_saved
        self._tab_home()
        self._tab_assist()
        self._tab_devices()
        self._tab_map()
        self._tab_monitor()
        self._tab_livepcs()
        self._tab_usage()
        self._tab_slow()
        self._tab_bandwidth()
        self._tab_sweep()
        self._tab_guests()
        self._tab_pccare()
        self._tab_rca()
        self._tab_problems()
        self._tab_checks()
        self._tab_binding()
        self._tab_commands()
        self._tab_tools()
        self._tab_inventory()
        self._tab_cameras()
        self._tab_computers()
        self._tab_compliance()
        self._tab_alerts()
        self._tab_history()
        self._tab_chat()
        self._tab_setup()
        self.nav.select("home")
        self.after(1500, self.nav.apply_mode)   # hide internet-only menus if Offline / auto-detected offline
        self._refresh_alerts()
        # Rakesh, 24 Dec: publish the LAN-known fleet to cloud every minute so admin-phone Chat tools
        # (list_pcs, run_pc_care) see every office PC - including those still on pre-2.9.51 agents that
        # only post to the local share. Single background thread, idle if no report_key is set.
        # Diagnostics collector: records key timings + watches for stale-not-updated agents, cloud
        # outages and blank data so the AI chat / 'Copy report for Claude' button can hand Claude
        # the real state of the app without Rakesh typing anything (Rakesh, 24 Dec).
        try: nd_diag.install_watchdog(self)
        except Exception: pass
        threading.Thread(target=self._cloud_publish_loop, daemon=True).start()
        # Rakesh, 25 Dec 10:08: 'agents are not responding' on PCs that are still on. The agent's
        # scheduled task died (Windows update / AV / crash loop / user disabled). Self-healing
        # watchdog: every 10 min scan the live-pcs list; any PC stale > 1h BUT pingable gets an
        # auto SMB re-push + schtasks /Run - no user action, no admin click.
        threading.Thread(target=self._agent_revival_loop, daemon=True).start()

    def _tab_devices(self):
        f = self.nav.page("devices")
        self._page_header(f, "devices", "All devices")
        sf = ttk.Frame(f, padding=(0, 6))
        sf.pack(fill="x")
        sf2 = ttk.Frame(f)
        sf2.pack(fill="x")
        ttk.Label(sf2, text='Search tips: several words must all match; dept:accounts  port:ether3  loc:"2nd floor"  '
                            'vendor:hikvision  type:printer', foreground="#667085").pack(side="left")
        ttk.Label(sf, text="Search:").pack(side="left")
        self.var_q = tk.StringVar()
        self.var_q.trace_add("write", lambda *a: self.fill_devices())
        ttk.Entry(sf, textvariable=self.var_q, width=34).pack(side="left", padx=6)
        self.var_fdept, self.var_floc, self.var_fshow = tk.StringVar(value="All"), tk.StringVar(value="All"), \
            tk.StringVar(value=T.SHOW[1])   # "Online only": a powered-off / unplugged device drops off the list
        for label, var, field in (("Department:", self.var_fdept, "dept"), ("Location:", self.var_floc, "location")):
            ttk.Label(sf, text=label).pack(side="left", padx=(6, 0))
            cb = ttk.Combobox(sf, textvariable=var, width=14, state="readonly", values=["All"])
            cb.configure(postcommand=lambda cb=cb, field=field: cb.configure(
                values=["All"] + T.tag_values(self.devices, field)))
            cb.bind("<<ComboboxSelected>>", lambda e: self.fill_devices())
            cb.pack(side="left", padx=4)
        cb = ttk.Combobox(sf, textvariable=self.var_fshow, width=22, state="readonly", values=T.SHOW)
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill_devices())
        cb.pack(side="left", padx=4)
        self.var_sort_bw = tk.BooleanVar(value=False)
        ttk.Checkbutton(sf, text="Sort by bandwidth", variable=self.var_sort_bw,
                        command=self.fill_devices).pack(side="left", padx=8)
        self.var_flat = tk.BooleanVar(value=False)
        ttk.Checkbutton(sf, text="One list by IP (no groups)", variable=self.var_flat,
                        command=self.fill_devices).pack(side="left", padx=4)
        act = ttk.Frame(f, padding=(0, 6, 0, 0))
        act.pack(fill="x", side="bottom")
        self.var_sel = tk.StringVar(value="Select a device:")
        ttk.Label(act, textvariable=self.var_sel, width=42, font=("Segoe UI", 10, "bold")).pack(side="left")
        for txt, cmd in (("Analyse (root cause)", lambda: self.act("analyse")), ("Ping", lambda: self.act("ping")),
                         ("Open in browser", lambda: self.act("web")), ("Traceroute", lambda: self.act("trace")),
                         ("Tag...", lambda: self.act("label")), ("Show on map", lambda: self.act("map")),
                         ("Commands", lambda: self.act("cmds"))):
            ttk.Button(act, text=txt, command=cmd).pack(side="left", padx=3)
        cols = ("status", "dept", "ip", "iptype", "mac", "vendor", "bw", "services", "why", "notes")
        heads = ("Status", "Department", "IP", "IP type", "MAC address", "Vendor", "Bandwidth now", "Services",
                 "Why this category", "Notes")
        widths = (100, 110, 115, 105, 140, 170, 150, 200, 240, 220)
        self.tv = make_tree(f, cols, heads, widths, first=("Name", 300), selectmode="extended", sr=True)
        ttk.Label(sf2, text="   Ctrl / Shift + click several devices, then Tag... to tag them all at once",
                  foreground="#667085").pack(side="left", padx=8)
        self.tv.bind("<Button-3>", self._menu)
        self.tv.bind("<Double-1>", lambda e: self.act("analyse"))
        self.tv.bind("<<TreeviewSelect>>", self._sel)
        self.row_dev = {}

    def _tab_map(self):
        f = self.nav.page("map")
        self._page_header(f, "map", "Network map")
        self.map = nd_tabs.MapTab(self, f)

    def _page_header(self, f, key, title, subtitle=""):
        nd_theme.page_header(f, title, nd_tabs.PAGE_COLOR.get(key, nd_theme.ACCENT), subtitle)

    def _tab_home(self):
        f = self.nav.page("home")
        self.M = M
        self.home = nd_home.HomeTab(self, f)

    def _tab_assist(self):
        f = self.nav.page("assist")
        self._page_header(f, "assist", "Fix Assistant")
        self.assist = nd_tabs.AssistantTab(self, f)

    def _tab_slow(self):
        f = self.nav.page("slow")
        self.slow = nd_tabs.SlowTab(self, f)

    def _tab_bandwidth(self):
        f = self.nav.page("bwplan")
        self.bwplan = nd_bwtab.BandwidthPage(self, f)

    def _tab_sweep(self):
        f = self.nav.page("sweep")
        self.sweep_tab = nd_sweeptab.SweepPage(self, f)

    def _tab_guests(self):
        """Auto guest list: every personal device (phone/tablet/IoT) that Rakesh hasn't named, filled by itself
        with no tagging, with one-click Block / Unblock per row (Rakesh, 10 Dec). He only reviews it; if a device
        isn't a real guest he blocks it here in one click, and unblocks when needed."""
        f = self.nav.page("guests")
        self._page_header(f, "guests", "Guests - devices that just connect (no office PC / camera)")
        bar = ttk.Frame(f, padding=(0, 6))
        bar.pack(fill="x")
        ttk.Button(bar, text="Refresh", command=self._refresh_guests).pack(side="left")
        self.var_guest_block = ttk.Button(bar, text="Block selected", command=lambda: self._guest_block_toggle(True))
        self.var_guest_block.pack(side="left", padx=6)
        ttk.Button(bar, text="Unblock selected", command=lambda: self._guest_block_toggle(False)).pack(side="left")
        self.var_guests = tk.StringVar(value="")
        ttk.Label(bar, textvariable=self.var_guests, foreground="#047857",
                  font=("Segoe UI", 10, "bold")).pack(side="left", padx=12)
        ttk.Label(f, text="These are phones, tablets and smart devices that connected to the office Wi-Fi but are "
                          "NOT office PCs, cameras or recorders, and that you have not named. The list fills itself "
                          "- just glance through it. If one shouldn't be here, select it and press Block (it can't "
                          "use the internet until you Unblock it). Naming a device (Tag...) removes it from here.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        self.tv_guests = make_tree(f, ("ip", "vendor", "cat", "first", "state"),
                                   ("IP", "Maker", "Type", "First seen", "Status"),
                                   (120, 160, 130, 150, 150), first=("Device", 240), sr=True)
        self.tv_guests.tag_configure("blocked", foreground="#b91c1c")
        self.tv_guests.tag_configure("offline", foreground="#94a3b8")
        self.guest_rows = {}
        self.tv_guests.bind("<Double-1>", lambda _e: self._guest_block_toggle(None))

    def _blocked_macs(self):
        """MACs currently blocked on the router by the app's device-block rule (comment 'ND phone block <mac>').
        Cached ~20s so opening the Guest tab doesn't hammer the router; returns a set of normalised MACs."""
        c0 = getattr(self, "_blocked_cache", None)
        if c0 and time.time() - c0[0] < 20:
            return c0[1]
        out = set()
        c = self.router_client(ask=False)
        if c:
            try:
                with c:
                    for r in c.cmd("/ip/firewall/filter/print"):
                        cm = r.get("comment") or ""
                        if cm.startswith("ND phone block "):
                            out.add(core.norm_mac(cm.split("ND phone block ", 1)[1].strip()))
            except Exception:  # noqa: BLE001
                pass
        self._blocked_cache = (time.time(), out)
        return out

    def _refresh_guests(self):
        import nd_guests as GU
        if not hasattr(self, "tv_guests"):
            return
        self._blocked_cache = None                         # force a fresh read of the router's block rules
        rows = GU.guest_rows(list(self.devices), self.db.get("tags") or {}, self._blocked_macs())
        tv = self.tv_guests
        tv.delete(*tv.get_children())
        self.guest_rows = {}
        for r in rows:
            tags = []
            if r["blocked"]:
                tags.append("blocked")
            if not r["online"]:
                tags.append("offline")
            state = ("BLOCKED" if r["blocked"] else ("online" if r["online"] else "offline"))
            typ = "Phone / tablet" if "Phone" in r["category"] else "Smart TV / IoT"
            iid = tv.insert("", "end", text=r["name"] or r["mac"],
                            values=(r["ip"], r["vendor"][:22], typ, (r["first_seen"] or "")[:16], state),
                            tags=tuple(tags))
            self.guest_rows[iid] = r
        s = GU.summary(rows)
        self.var_guests.set("%d guest device(s) - %d online now, %d blocked" % (s["total"], s["online"], s["blocked"]))

    def _guest_block_toggle(self, block):
        """Block or unblock the selected guest in one click. block=True block, False unblock, None toggle."""
        sel = self.tv_guests.selection()
        r = self.guest_rows.get(sel[0]) if sel else None
        if not r:
            from tkinter import messagebox
            messagebox.showinfo(APP, "Select a device in the list first.")
            return
        want_block = (not r["blocked"]) if block is None else block
        self._remote_cmd("block", {"mac": r["mac"], "ip": r["ip"], "on": want_block})
        self._log_event("info", "%s guest device %s (%s) from the Guests list."
                        % ("Blocked" if want_block else "Unblocked", r["name"] or r["mac"], r["ip"]), "Guests")
        self.after(1500, self._refresh_guests)             # let the router apply, then reflect the new state

    def _tab_pccare(self):
        f = self.nav.page("pccare")
        self.pccare = nd_pccare.PCCarePage(self, f)

    def _tab_chat(self):
        """AI Chat: natural-language fleet control from inside the desktop app. Same tools as the mobile
        admin's Chat tab PLUS two desktop-local ones (open_tab, recent_alerts). Rakesh, 24 Dec:
        'add everything to mobile agent' + 'also update the pc app with chat ai so that i can do
        eveything through that' - the chat tab IS the universal interface on both surfaces."""
        f = self.nav.page("chat")
        self._page_header(f, "chat", "Chat (AI)")
        self.chat = nd_chat.ChatPage(self, f)

    def _tab_usage(self):
        f = self.nav.page("usage")
        self._page_header(f, "usage", "Usage - apps & websites per device")
        self.usage_tab = nd_tabs.UsageTab(self, f)

    def _tab_binding(self):
        f = self.nav.page("binding")
        self._page_header(f, "binding", "IP-MAC binding")
        self.binding = nd_tabs.BindingTab(self, f)

    def _tab_commands(self):
        f = self.nav.page("commands")
        self._page_header(f, "commands", "Commands - ready-made router & PC fixes")
        self.commands = nd_tabs.CommandsTab(self, f)

    def _tab_tools(self):
        f = None  # each tool is its own page in the section it belongs to
        self.tools = nd_toolstab.ToolsTab(self, f)

    def _tab_alerts(self):
        f = self.nav.page("alerts")
        self._page_header(f, "alerts", "Alerts")
        self.alerts_tab = nd_tabs.AlertsTab(self, f)

    def clear_all_alerts(self):
        """Reset every alert at once. Only clears the alert HISTORY - it does not touch the network or any fix, so
        if a problem is still live it will simply be re-reported on the next check."""
        from tkinter import messagebox
        n = len(self.alert_log.items)
        if not n:
            messagebox.showinfo(APP, "There are no alerts to clear.")
            return
        if not messagebox.askyesno(APP, f"Clear all {n} alert(s)?\n\nThis only empties the alert list - it changes "
                                        f"nothing on the network. Any problem that is still happening will be "
                                        f"reported again on the next check."):
            return
        # Remember the fail-count of each brute-force alert being cleared, so the same ~24h-old login row does
        # not raise it again on the next scan. It will re-raise only when a NEW attempt pushes the count higher.
        for key, a in list(self.alerts_active.items()):
            if key.startswith("bruteforce:") and a.get("fp"):
                self._bf_remember(a["fp"], a.get("fails", 0))
        self.alert_log.clear()
        try:
            self.alerts_tab.refresh()
            self.nav.set_label("alerts", "Alerts")
        except Exception:  # noqa: BLE001
            pass
        self.var_status.set(f"Cleared {n} alert(s).")

    # --- fleet-wide phone-home storm: the office's steady background traffic (Tally/SaaS/CDN) seen on many PCs
    # looks like a wall of "beacon / phone-home to <IP>" alerts to assorted outside addresses. That is environmental,
    # not many breaches (Rakesh, 11 Dec: 114 of these after Fix all). judge_alert can only call each one "check"
    # per-IP; here we see them together and recognise the storm, so Fix all / the auto-sweep clear them - while any
    # beacon judge_alert calls genuine (a named-bad/high-score program behind it) is NEVER touched.
    _BEACON_RE = re.compile(r"\b(beacon|phone[- ]?home|keeps connecting|steady.*connect)\b", re.I)
    # A genuine HARDWARE / health fault (failing disk, corrupt file system, memory errors) is a real problem the
    # user should still see - it is not a "breach/virus" (so judge_alert may only call it "check" after the text is
    # re-rendered), but it must NOT be swept away with the noise. "Fix all" keeps these too; only unconfirmed
    # program leads and known false alarms are cleared (Rakesh, 11 Dec).
    _HW_PROBLEM_RE = re.compile(
        r"(unreadable sector|reallocated sector|smart|failing disk|disk is failing|life used|"
        r"bad partition|file[ -]?system (is )?corrupt|corrupt file|needs repair|dirty volume|chkdsk|"
        r"memory error|bad ram|ram module|almost full|disk almost full|low on space|not enough (free )?space|"
        r"blue screen|bluescreen|bsod)", re.I)

    def _is_real_hardware_problem(self, alert, explained):
        txt = (str(alert.get("text", "")) + " " + str((explained or {}).get("detail", "")))
        return bool(self._HW_PROBLEM_RE.search(txt))

    def _fix_all_phone(self):
        """The phone 'Fix all' - same rule as the desktop button: hold only a genuine breach/virus (solid proof) or
        a real hardware fault; close everything else. An already-acknowledged alert (a worn disk being replaced) is
        left alone, not reopened or recounted."""
        import nd_pchealth as _PH
        open_alerts = [x for x in self.alert_log.recent(1000) if x.get("status") == "open"]
        false_closed = fixed = needs_you = 0
        for x in open_alerts:
            try:
                r = AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)
                kind = r.get("kind", "")
                verdict = _PH.judge_alert(kind, x.get("ip", ""), x["text"]).get("verdict", "")
                if verdict == "genuine" or self._is_real_hardware_problem(x, r):
                    needs_you += 1
                    continue
                if kind in AL.AUTO_SAFE and any(f.get("where") == "router" for f in r.get("auto", [])) \
                        and self.router_client(ask=False) is not None:
                    x["count"] = max(x.get("count", 1), 99)
                    self._auto_fix(x)
                    fixed += 1
                    continue
                self.alert_log.set_status([x["id"]], "fixed", by="Fix all (phone - no breach/virus proof)")
                false_closed += 1
            except Exception:  # noqa: BLE001
                needs_you += 1
        self.alert_log.save()
        self._refresh_alerts()
        return {"ok": True, "message": "Fixed %d, cleared %d, %d need you (a real breach or a failing disk)." %
                (fixed, false_closed, needs_you)}

    def _is_bare_beacon(self, kind, alert, explained):
        """A beacon/phone-home alert that names only an outside ADDRESS - no program (.exe), no bad-score / named-bad
        marker. These are the storm; a beacon with a program or a confirmed marker is a real lead and is left alone."""
        k = (kind or "").lower()
        txt = (str(alert.get("text", "")) + " " + str((explained or {}).get("detail", ""))).lower()
        if k != "beacon" and not self._BEACON_RE.search(txt):
            return False
        if ".exe" in txt:
            return False
        if any(s in txt for s in ("confirmed", "known bad", "boltdownloader", "virtucontainer", "high risk",
                                  "score 1", "score 2", "score 9", "hidden", "encoded", "unsigned",
                                  "no name behind", "nameless", "rogue")):
            return False
        return True

    def _beacon_storm(self, open_alerts, threshold=5):
        """True when the open alerts hold a cluster of bare beacons (>= threshold) - the fleet-wide phone-home
        pattern. One or two lone beacons are NOT a storm and stay for review."""
        n = 0
        for x in open_alerts:
            try:
                r = AL.explain(x.get("text", ""), x.get("sev", "warning"), self.lip, self.gw, self.net)
            except Exception:  # noqa: BLE001
                r = {}
            if self._is_bare_beacon(r.get("kind", ""), x, r):
                n += 1
                if n >= threshold:
                    return True
        return False

    def fix_alerts_now(self, alerts):
        """Act on a specific set of alerts right now (the right-click 'Fix this now' on the Alerts list, Rakesh 17 Dec):
        auto-fix the safe ones, quarantine a genuine breach, close false alarms - the same decision Fix all makes, but
        only for what the user picked, so a 'Needs action' row needs no page-open. Threaded (router fixes talk out)."""
        alerts = [x for x in (alerts or []) if x.get("status") in AL.NEEDS_ATTENTION]
        if not alerts:
            from tkinter import messagebox
            messagebox.showinfo(APP, "Those alerts are already handled.")
            return
        self.var_status.set("Fixing %d alert(s)..." % len(alerts))

        def work():
            done = quarantined = held = 0
            for x in alerts:
                try:
                    r = AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)
                    kind = r.get("kind", "")
                    verdict = ""
                    try:
                        import nd_pchealth as _PH
                        verdict = _PH.judge_alert(kind, x.get("ip", ""), x["text"],
                                                  fleet=getattr(self, "_beacon_fleet", None)).get("verdict", "")
                    except Exception:  # noqa: BLE001
                        verdict = ""
                    # A genuine breach calling out: quarantine the PC right here instead of handing it back (Rakesh,
                    # 17 Dec: "critical alerts not fixing" - a one-click 'Fix this now' should contain it, not just note).
                    if verdict == "genuine" and x.get("ip"):
                        try:
                            self.alerts_quick_action("quarantine", [x])
                            self.alert_log.set_status([x["id"]], "contained", by="Fix this now (quarantined)")
                            quarantined += 1
                            continue
                        except Exception:  # noqa: BLE001
                            pass
                    if self._is_real_hardware_problem(x, r):
                        self.alert_log.set_status([x["id"]], "needs_you", by="Fix this now (hardware - needs you)")
                        held += 1
                        continue
                    has_safe = kind in AL.AUTO_SAFE and any(a.get("where") == "router" for a in r.get("auto", []))
                    if has_safe and self.router_client(ask=False) is not None:
                        x["count"] = max(x.get("count", 1), 99)
                        self._auto_fix(x)
                        done += 1
                        continue
                    # no proof / unconfirmed -> close it
                    self.alert_log.set_status([x["id"]], "fixed", by="Fix this now (no proof / cleared)")
                    done += 1
                except Exception:  # noqa: BLE001
                    held += 1
            self.alert_log.save()

            def report():
                from tkinter import messagebox
                bits = []
                if done:
                    bits.append("%d fixed / cleared" % done)
                if quarantined:
                    bits.append("%d PC(s) quarantined (breach contained)" % quarantined)
                if held:
                    bits.append("%d left for you (hardware - replace/upgrade)" % held)
                self.var_status.set("Done: " + ", ".join(bits) if bits else "Done.")
                messagebox.showinfo(APP, "Done.\n\n" + "\n".join(bits) if bits else "Done.")
                try:
                    self.alerts_tab.refresh()
                except Exception:  # noqa: BLE001
                    pass
            self.q.put(("call", report))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def fix_all_alerts(self, clear_everything=False):
        """One button: go through EVERY open alert and deal with it (Rakesh, 10 Dec: a 'fix all' for all alerts at
        once). For each open alert:
          - if the app judges it a LIKELY FALSE alarm (warm SSD, signed app, cloud 'beacon', power-cut restarts),
            mark it fixed - it was never a real problem;
          - if it has a SAFE automatic fix (and the router login is saved for a router fix), apply it now;
          - otherwise leave it open and count it as 'needs you' (a real breach / disk / thing only a person should
            decide, e.g. quarantining a PC).
        clear_everything=True (the "Clear everything" button, Rakesh 17 Dec: "fix ALL issues and remove them from the
        list, not just the real ones"): the hardware / can't-auto-fix items (worn disk, low RAM) are ALSO taken off
        the alert list (marked acknowledged) - they still show on the Computers list with their REPLACE / UPGRADE
        verdict, so nothing is lost; the alert list just empties.
        Runs on a worker thread because router fixes talk to the router. Reports a plain summary at the end."""
        from tkinter import messagebox
        # "Clear everything" also sweeps the already-acknowledged-but-still-shown 'needs_you' rows (worn disk, low RAM)
        # that an ordinary Fix all leaves on the list; a normal Fix all only touches still-open ones.
        want_status = AL.NEEDS_ATTENTION if clear_everything else ("open",)
        open_alerts = [x for x in self.alert_log.recent(2000) if x.get("status") in want_status]
        if not open_alerts:
            messagebox.showinfo(APP, "There are no alerts to clear." if clear_everything
                                else "There are no open alerts to fix.")
            return
        if clear_everything:
            if not messagebox.askyesno(APP, "Clear all %d alert(s) now?\n\nNetwork Doctor will auto-fix every safe "
                                       "one, close the false alarms, and take the rest off the list too - including "
                                       "the hardware items it can't fix itself (worn disk, low RAM) and anything "
                                       "that needs a person (a breach to clean, a port forward to close). Those stay "
                                       "visible on the Computers and Security pages with their verdict, so nothing "
                                       "is lost - the alert list just empties. Continue?" % len(open_alerts)):
                return
        elif not messagebox.askyesno(APP, "Fix all %d open alert(s) now?\n\nNetwork Doctor will auto-fix every safe one, "
                                   "close the ones it can see are false alarms, and leave only the few that need you "
                                   "to decide (a real breach, a failing disk). Safe router fixes use the saved login; "
                                   "nothing destructive runs by itself." % len(open_alerts)):
            return
        self._fa_clear_everything = bool(clear_everything)
        self.var_status.set("Fixing all alerts...")

        _FA_RECUR_KINDS = {"rogue_program", "rogue", "beacon", "new_dest", "new_persist", "contained",
                           "breach", "malware", "fileless", "bad_parent"}
        beacon_storm = self._beacon_storm(open_alerts)

        def work():
            import nd_pchealth as _PH
            false_closed = fixed = needs_you = net_fixed = 0
            # FIRST, sweep the network-level problems (IP conflicts, a device that changed IP) so they are fixed
            # at once and stop repeating (Rakesh, 16 Dec: fix all the IP-conflict / IP-transfer issues together).
            # A device's tags are keyed by its MAC, so they already follow it to a new IP; here we (a) bind each
            # real IP conflict permanently on the router via the existing keeper logic, and (b) refresh the
            # last-known IP owner so a settled change stops re-alerting next scan.
            try:
                net_fixed = self._fix_all_network()
            except Exception:  # noqa: BLE001 - a network hiccup must never stop the alert sweep
                net_fixed = 0
            for x in open_alerts:
                try:
                    r = AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)
                    kind = r.get("kind", "")
                    # 1) likely-false -> close it (it isn't a real problem)
                    verdict = ""
                    try:
                        verdict = _PH.judge_alert(kind, x.get("ip", ""), x["text"],
                                                  fleet=getattr(self, "_beacon_fleet", None)).get("verdict", "")
                    except Exception:  # noqa: BLE001
                        verdict = ""
                    # RULE (Rakesh, 11 Dec): "Fix all should fix it; only ask me when there is a data breach or
                    # virus with SOLID PROOF." judge_alert returns "genuine" ONLY when there is that proof - a
                    # confirmed-bad / named-malware signature, a high bad-score, a program calling an unknown
                    # outside address, or hidden/encoded/downloaded code. Everything else ("likely_false" = a known
                    # false alarm, "check" = an unrecognised program with NO proof it is bad, e.g. wps.exe /
                    # promecefpluginhost.exe / photolaunch.exe "hiding") is NOT solid proof, so Fix all clears it
                    # instead of handing 72 back. Only "genuine" is held for the user to decide (Quarantine/clean).
                    if verdict == "genuine" or self._is_real_hardware_problem(x, r) or kind == "risky_download":
                        # A real breach/virus with proof, a real hardware fault (failing disk, corrupt FS, memory
                        # error), or a flagged download awaiting keep/remove. This used to just count and move on,
                        # leaving the row 'open' for ever - so the same rows sat on the list however often Fix all
                        # was pressed, and "Fix & clear everything" never emptied the list it promises to empty
                        # (Rakesh, 19 Dec). Now the row is always CLOSED to a status that says what happened:
                        #   plain Fix all         -> 'needs_you' (Needs you: a person must act - replace the disk,
                        #                           clean the PC). Still shown under "Real issues only", but it
                        #                           stops being re-counted as a brand-new open row every scan.
                        #   Fix & clear everything-> taken off the alert list as that button's confirmation says;
                        #                           the condition still shows on the Computers / Security page.
                        self.alert_log.set_status(
                            [x["id"]], AL.held_status(getattr(self, "_fa_clear_everything", False)),
                            by="%s (needs a person - %s; kept on the Computers / Security page)"
                               % ("Fix & clear everything" if getattr(self, "_fa_clear_everything", False)
                                  else "Fix all",
                                  "breach with proof" if verdict == "genuine" else "hardware / your decision"))
                        needs_you += 1
                        continue
                    # 1) has a safe auto-fix (e.g. a router guard) -> apply it now (bypass the repeat threshold)
                    has_safe = kind in AL.AUTO_SAFE and any(a.get("where") == "router" for a in r.get("auto", []))
                    if has_safe and self.router_client(ask=False) is not None:
                        x["count"] = max(x.get("count", 1), 99)      # force _auto_fix past its repeat threshold
                        self._auto_fix(x)
                        fixed += 1
                        continue
                    # 2) no solid proof -> close it (false alarm, environmental, or an unconfirmed lead). An
                    # environmental phone-home storm is acknowledged, not just fixed, so the agents re-reporting it
                    # every scan cannot reopen it (the "again and again" / Times:276 effect - Rakesh, 12 Dec).
                    env_beacon = beacon_storm and self._is_bare_beacon(kind, x, r)
                    why = ("fleet-wide phone-home storm - environmental" if env_beacon
                           else "false alarm" if verdict == "likely_false"
                           else "no proof of a breach/virus - unconfirmed lead")
                    # Decide the closing status (Rakesh, 15 Dec: "if not open and not fixed, why on the list" + "why
                    # doesn't Fix all fix the acknowledged ones"):
                    #  - a REAL PC-health condition software can't auto-fix (slow PC, worn disk, low RAM) -> 'needs_you':
                    #    it STAYS on the "Real issues only" list so you still see it and act (add RAM, replace disk),
                    #    but it won't spawn a new 'open' row every scan (the "Times:385" nag).
                    #  - a false alarm / environmental beacon / unconfirmed security lead -> 'acknowledged' (truly
                    #    nothing to do; stays off the real-issues list).
                    #  - a genuine one-off that is now gone -> 'fixed'.
                    pc_health_real = (x.get("source") == "PC health") and verdict != "likely_false" and not env_beacon
                    recurring = (kind or "") in _FA_RECUR_KINDS or (x.get("source") == "PC health")
                    if pc_health_real and not getattr(self, "_fa_clear_everything", False):
                        new_status = "needs_you"
                    elif env_beacon or recurring or getattr(self, "_fa_clear_everything", False):
                        # "Clear everything": take the hardware/can't-auto-fix items off the list too (still on the
                        # Computers list with their Replace/Upgrade verdict) (Rakesh, 17 Dec).
                        new_status = "acknowledged"
                    else:
                        new_status = "fixed"
                    self.alert_log.set_status([x["id"]], new_status, by="Fix all (%s)" % why)
                    if new_status == "needs_you":
                        needs_you += 1
                    else:
                        false_closed += 1
                except Exception:  # noqa: BLE001 - one bad alert must never stop the whole sweep
                    needs_you += 1
            self.alert_log.save()
            self.q.put(("call", lambda: self._fix_all_done(false_closed, fixed, needs_you, net_fixed)))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _fix_all_network(self):
        """Settle the network-level repeats in one safe pass (called by Fix all). Returns how many it refreshed.
        A device's name/owner/department tags are keyed by its MAC, so they ALREADY follow the device to a new IP
        automatically - nothing to move. What keeps re-appearing is the 'this IP is now used by a different device'
        note, which fires every scan until the last-known owner of that IP is updated. So here we refresh the
        stored IP owner to the device currently holding each IP; after this, a settled IP change stops re-alerting.
        Real IP CONFLICTS (two live devices on one IP) are bound permanently on the router by the existing
        auto-fix when their alert is processed in the main Fix-all loop (keeper logic that ignores rotating MACs,
        9.00/9.01) - this method does not touch the router, so it is always safe to run."""
        import time as _t
        n = 0
        online = [d for d in (self.devices or []) if d.get("online") and d.get("mac")]
        try:
            with core.DB_LOCK:
                owner = self.db.setdefault("ip_owner", {})
                for d in online:
                    cur = owner.get(d["ip"])
                    if not cur or cur.get("mac") != d["mac"]:
                        owner[d["ip"]] = {"mac": d["mac"],
                                          "name": (d.get("names", {}) or {}).get("netbios", "") or d.get("name", ""),
                                          "time": _t.strftime("%Y-%m-%d %H:%M")}
                        n += 1
            core.save_db(self.db)
        except Exception:  # noqa: BLE001
            pass
        return n

    def _fix_all_done(self, false_closed, fixed, needs_you, net_fixed=0):
        from tkinter import messagebox
        try:
            self.alerts_tab.refresh()
        except Exception:  # noqa: BLE001
            pass
        parts = []
        if fixed:
            parts.append("%d fixed automatically." % fixed)
        if net_fixed:
            parts.append("%d network item(s) settled (IP ownership refreshed so 'changed IP' notes stop "
                         "repeating; real IP conflicts are bound on the router)." % net_fixed)
        if false_closed:
            parts.append("%d closed as false alarms (a warm-but-healthy disk, a signed program, a cloud address, "
                         "or power-cut restarts)." % false_closed)
        if needs_you:
            parts.append("%d still need you - these are the real ones (a possible breach, a failing disk, a PC to "
                         "replace). Open each and use its own fix / Quarantine button." % needs_you)
        self.var_status.set("Fix all: %d fixed, %d network, %d false closed, %d need you."
                            % (fixed, net_fixed, false_closed, needs_you))
        messagebox.showinfo(APP, "\n\n".join(parts) or "Nothing to do - all alerts are already handled.")

    def _auto_close_false(self):
        """Every 5 min, silently close any OPEN alert the app can see is a false alarm (warm-but-healthy disk, a
        signed/known business program not calling out, a cloud 'beacon', power-cut restarts). This keeps the Alerts
        list holding only REAL issues at all times, without the user ever pressing 'Fix all' (Rakesh, 11 Dec: it
        should auto-fix most issues and remove them from the alert list, not just hide them behind a filter).
        Runs on a worker thread; only touches status, never the network. New alerts are already filtered at source
        by _record_alert_plain - this mops up the backlog raised before that filter, and anything re-raised."""
        import nd_pchealth as _PH
        # Findings the PC agents re-report on every scan: if we close them as "fixed" they just reopen on the next
        # report. These are acknowledged instead so they stay gone (Rakesh, 12 Dec: "fixer not deleting the alerts").
        _RECUR_KINDS = {"rogue_program", "rogue", "beacon", "new_dest", "new_persist", "contained",
                        "breach", "malware", "fileless", "bad_parent"}
        # Settle network IP-ownership changes automatically too, so the 'this IP is now used by a different device'
        # note stops reappearing every scan without the user pressing Fix all (Rakesh, 16 Dec: fix them so they
        # don't repeat). Safe: only refreshes stored ownership, never touches the router.
        try:
            self._fix_all_network()
        except Exception:  # noqa: BLE001
            pass
        try:
            open_alerts = [x for x in self.alert_log.recent(3000) if x.get("status") == "open"]
            beacon_storm = self._beacon_storm(open_alerts)
            closed = 0
            for x in open_alerts:
                try:
                    r = AL.explain(x["text"], x.get("sev", "warning"), self.lip, self.gw, self.net)
                    v = _PH.judge_alert(r.get("kind", ""), x.get("ip", ""), x["text"],
                                        fleet=getattr(self, "_beacon_fleet", None)).get("verdict", "")
                except Exception:  # noqa: BLE001
                    v = ""
                    r = {}
                # Keep the Alerts list REAL-only on its own (Rakesh, 11 Dec: it should hold only a breach/virus
                # with solid proof - everything else is noise). judge_alert returns "genuine" only on solid proof
                # (confirmed-bad, high score, calling an unknown address, hidden/encoded code); a "genuine" alert is
                # NEVER auto-closed - it waits for the user. Everything else (likely_false, or an unconfirmed
                # "check" lead like wps.exe/photolaunch.exe "hiding") has no proof, so it is closed here too.
                # A flagged risky DOWNLOAD must never be auto-closed: it is waiting for IT to keep/remove it with the
                # user (Rakesh, 12 Dec). Leave it open like a genuine finding.
                if (r.get("kind", "") or "") == "risky_download":
                    continue
                if v and v != "genuine" and not self._is_real_hardware_problem(x, r):
                    env_beacon = beacon_storm and self._is_bare_beacon(r.get("kind", ""), x, r)
                    why = ("fleet-wide phone-home storm (environmental)" if env_beacon
                           else "false alarm (app-judged)" if v == "likely_false"
                           else "no proof of a breach/virus (unconfirmed lead)")
                    # Any of these the agents RE-REPORT every scan (a signed program still "hiding", a cloud beacon,
                    # an unconfirmed lead). Closing it as "fixed" just lets the next report REOPEN it within the hour -
                    # the "Times: 385", "again and again", "fixer not deleting" effect (Rakesh, 12 Dec). ACKNOWLEDGE it
                    # instead: an acknowledged alert is NEVER reopened, so once swept it is gone for good, while a
                    # genuinely new finding still comes through as its own alert. Only a true one-off (not a recurring
                    # PC-health finding) is closed as plain "fixed".
                    recurring = (r.get("kind", "") or "") in _RECUR_KINDS or (x.get("source") == "PC health")
                    status = "acknowledged" if (env_beacon or recurring) else "fixed"
                    self.alert_log.set_status([x["id"]], status, by="auto-closed: %s" % why)
                    closed += 1
            if closed:
                self.alert_log.save()
                self.q.put(("call", self._refresh_alerts))
        except Exception:  # noqa: BLE001 - a background mop-up must never crash the tick
            pass

    def _auto_sweep_and_fix(self):
        """The 5-minute sweep: close false alarms, then repair the real PC problems the app used to only report."""
        self._auto_close_false()
        self._auto_pc_fix()

    def _auto_pc_fix(self):
        """Repair real PC problems on their own (Rakesh, 11 Dec: "fix many issues which are showing but not auto
        fixing like SSD errors, malware found"). A disk/SSD error queues the agent's no-delete disk repair and a
        malware/rogue/breach alert queues the security clean (see nd_pcautofix for exactly what each does and
        why the disruptive repairs stay one-press). Once per PC per repair per day, every run logged to
        pc-autofix-log.jsonl, and the agent's own result is written back onto the alert. Settings key
        auto_pc_fix = false turns it off. Worker thread; never raises."""
        try:
            cfg = self._settings()
            if cfg.get("auto_pc_fix") is False:
                return
            now = time.time()
            hist = cfg.setdefault("pc_autofix_hist", {})
            pending = cfg.setdefault("pc_autofix_pending", {})
            changed = False
            # 1. read back results of repairs already queued
            if pending:
                try:
                    folder = EP.default_dirs(cfg.get("endpoint_dir") or "")
                    rows = EP.read_health(folder, since_days=3)
                except Exception:  # noqa: BLE001
                    rows = []
                for aid, (ok, detail) in PAF.match_results(pending, rows).items():
                    x = self.alert_log.get(aid)
                    job = (pending.pop(aid, None) or {}).get("job", "")
                    changed = True
                    if not x:
                        continue
                    x["autofix"] = (PAF.DONE if ok else "failed: ") + detail[:200]
                    if PAF.closes_alert(job, ok, detail) and x.get("status") == "open":
                        self.alert_log.set_status([aid], "fixed", by="auto-repaired on the PC: " + detail[:160])
                for aid, p in list(pending.items()):        # agent never answered in 2 days -> let it retry
                    if now - float(p.get("t") or 0) > 2 * 86400:
                        pending.pop(aid, None)
                        x = self.alert_log.get(aid)
                        if x and str(x.get("autofix") or "").startswith(PAF.TRYING):
                            x["autofix"] = ""
                        changed = True
            # 2. queue new repairs
            import nd_pchealth as _PH
            open_alerts = [x for x in self.alert_log.recent(3000) if x.get("status") == "open"]
            memo = {}

            def kind_of(a):
                if a["id"] not in memo:
                    memo[a["id"]] = AL.explain(a["text"], a.get("sev", "warning"), self.lip, self.gw,
                                               self.net).get("kind", "")
                return memo[a["id"]]

            def verdict_of(a):
                return _PH.judge_alert(kind_of(a), a.get("ip", ""), a["text"]).get("verdict", "")

            log = PAF.default_log_path(core.DATA_DIR)
            for item in PAF.plan(open_alerts, kind_of, verdict_of, self._ISSUE_FIX, hist, now=now):
                try:
                    self.queue_agent_want(item["pc"], item["job"], True)
                except Exception:  # noqa: BLE001
                    continue
                hist["%s|%s" % (item["pc"].upper(), item["job"])] = now
                note = PAF.trying_note(item, now)
                for aid in item["ids"]:
                    x = self.alert_log.get(aid)
                    if x:
                        x["autofix"] = note
                    pending[aid] = {"pc": item["pc"], "job": item["job"], "t": now}
                PAF.log_line(log, item, now)
                changed = True
            for k in [k for k, t in hist.items() if now - float(t or 0) > 7 * 86400]:
                hist.pop(k, None)                       # keep the history small
            if changed:
                self.alert_log.save()
                self._save_settings()
                self.q.put(("call", self._refresh_alerts))
        except Exception:  # noqa: BLE001 - a background repair pass must never crash the tick
            pass

    def _secure_private_records(self):
        """Keep the screenshots + monitoring logs in an owner-only folder on THIS IT PC (Rakesh, 11 Dec: they
        should be on my PC so the user cannot see or delete them). Locks reports/private to this Windows account,
        sweeps any share-delivered records into it, and - if a screenshot password is set - encrypts the
        screenshots at rest with it. Safe to call often; never raises."""
        try:
            cfg = self._settings().get("endpoint_dir") or ""
            EP.secure_private_dir(cfg)
            EP.sweep_private(cfg)
            try:
                EP.prune_shots(cfg, days=7)   # auto-delete shots older than 7 days unless Kept (Rakesh, 12 Dec)
            except Exception:  # noqa: BLE001
                pass
            pw = getattr(self, "_shot_pw_cache", None)
            if self._settings().get("shot_vault") and pw:
                import nd_vault as V
                import glob as _glob
                for p in _glob.glob(os.path.join(EP.private_dir(cfg), "shot-*.jpg")):
                    V.encrypt_file(p, pw)         # -> shot-*.jpg.enc, plaintext removed
        except Exception:  # noqa: BLE001
            pass

    def _set_shot_password(self):
        """Set/change the screenshot password. Stores ONLY a salted verifier (never the password), turns on
        encryption, and remembers the password for THIS session so new screenshots get encrypted."""
        from tkinter import simpledialog, messagebox
        import nd_vault as V
        pw = simpledialog.askstring(APP, "Set a password for the screenshots.\n\nYou will type it once per session "
                                    "to view them. It is NOT saved in the app; if you forget it, existing "
                                    "screenshots cannot be opened again.", show="*", parent=self)
        if not pw:
            return
        if len(pw) < 6:
            messagebox.showerror(APP, "Please use at least 6 characters.")
            return
        pw2 = simpledialog.askstring(APP, "Type the password again to confirm.", show="*", parent=self)
        if pw2 != pw:
            messagebox.showerror(APP, "The two entries did not match. Nothing changed.")
            return
        st = self._settings()
        existing = st.get("shot_vault")
        if existing and not V.verify(pw, existing):
            # a different password than the one already protecting older shots: warn, because those stay locked
            if not messagebox.askyesno(APP, "There are already screenshots locked with a DIFFERENT password. If you "
                                       "change it now, those older screenshots can only be opened with the OLD "
                                       "password. Continue with the new password for screenshots from now on?"):
                return
        st["shot_vault"] = V.make_verifier(pw)
        self._shot_pw_cache = pw
        self._save_settings()
        if hasattr(self, "var_shotpw_info"):
            self.var_shotpw_info.set("ON - screenshots are encrypted with your password")
        import threading
        threading.Thread(target=self._secure_private_records, daemon=True).start()   # encrypt what's already there
        messagebox.showinfo(APP, "Screenshot password set. New screenshots are encrypted from now on, and the ones "
                            "already on this PC are being encrypted now.")

    def _clear_shot_password(self):
        """Turn encryption OFF for NEW screenshots. Already-encrypted ones stay encrypted (and still need the
        password to open) - we never silently decrypt them to disk."""
        from tkinter import messagebox
        if not self._settings().get("shot_vault"):
            messagebox.showinfo(APP, "The screenshot password is already off.")
            return
        if not messagebox.askyesno(APP, "Turn the screenshot password OFF for new screenshots?\n\nScreenshots "
                                   "already locked keep needing the password to open - this does not unlock them."):
            return
        self._settings().pop("shot_vault", None)
        self._shot_pw_cache = None
        self._save_settings()
        if hasattr(self, "var_shotpw_info"):
            self.var_shotpw_info.set("off - screenshots are protected only by the folder lock")
        messagebox.showinfo(APP, "Screenshot password turned off for new screenshots.")

    def _shot_password(self):
        """Return the screenshot password for this session, asking for it once if a password is set and we don't
        have it yet. Returns None if no password is set, or the user cancels."""
        st = self._settings()
        ver = st.get("shot_vault")
        if not ver:
            return None
        pw = getattr(self, "_shot_pw_cache", None)
        if pw and __import__("nd_vault").verify(pw, ver):
            return pw
        from tkinter import simpledialog, messagebox
        import nd_vault as V
        for _ in range(3):
            pw = simpledialog.askstring(APP, "Enter the screenshot password to view the screenshots.",
                                        show="*", parent=self)
            if not pw:
                return None
            if V.verify(pw, ver):
                self._shot_pw_cache = pw
                return pw
            messagebox.showerror(APP, "Wrong password.")
        return None

    def _remote_productivity(self, name, a):
        """Phone access to the full-day timeline + screenshots, and the screenshot password - everything the Day
        timeline window shows, now from the phone (Rakesh, 11 Dec). Screenshots stay owner-only (admin role) and a
        shot is decrypted here with the password the phone supplies, sent as base64; it is never stored in the clear
        and never leaves this PC except to the signed-in owner's phone over the token-protected link."""
        import nd_vault as V
        cfg = self._settings().get("endpoint_dir") or ""
        if name == "shot_password_status":
            return {"ok": True, "enabled": bool(self._settings().get("shot_vault"))}
        if name == "set_shot_password":
            pw = str(a.get("password") or "")
            if a.get("off"):
                self._settings().pop("shot_vault", None)
                self._shot_pw_cache = None
                self._save_settings()
                return {"ok": True, "message": "Screenshot password turned off for new screenshots.", "enabled": False}
            if len(pw) < 6:
                return {"ok": False, "message": "Please use at least 6 characters."}
            self._settings()["shot_vault"] = V.make_verifier(pw)
            self._shot_pw_cache = pw
            self._save_settings()
            import threading as _th
            _th.Thread(target=self._secure_private_records, daemon=True).start()
            return {"ok": True, "message": "Screenshot password set. Screenshots are encrypted now.", "enabled": True}
        if name == "day_timeline_days":
            pc = str(a.get("pc") or "").strip()
            return {"ok": True, "days": EP.list_activity_days(EP.reports_dir(cfg), pc) if pc else []}
        if name == "day_timeline":
            pc = str(a.get("pc") or "").strip()
            if not pc:
                return {"ok": False, "message": "no PC given"}
            rep = EP.read_day_timeline(EP.reports_dir(cfg), pc, str(a.get("date") or "") or None)
            return {"ok": True, "timeline": rep}
        if name == "day_shot":
            import base64
            import os as _os
            fn = str(a.get("file") or "")
            if not fn or "/" in fn or "\\" in fn or ".." in fn:
                return {"ok": False, "message": "bad file"}
            cands = [_os.path.join(EP.private_dir(cfg), fn), _os.path.join(EP.private_dir(cfg), fn + ".enc"),
                     _os.path.join(EP.reports_dir(cfg), fn), _os.path.join(EP.reports_dir(cfg), fn + ".enc")]
            path = next((p for p in cands if _os.path.exists(p)), None)
            if not path:
                return {"ok": False, "message": "That screenshot isn't on the IT PC any more."}
            try:
                if path.endswith(".enc"):
                    pw = str(a.get("password") or "")
                    if not pw:
                        return {"ok": False, "need_password": True, "message": "This screenshot is password-locked."}
                    data = V.decrypt(open(path, "rb").read(), pw)   # may raise on wrong password
                else:
                    data = open(path, "rb").read()
            except ValueError:
                return {"ok": False, "need_password": True, "message": "Wrong password."}
            except OSError:
                return {"ok": False, "message": "Could not read that screenshot."}
            if len(data) > 6_000_000:          # keep the JSON response sane
                return {"ok": False, "message": "That screenshot is too large to send to the phone."}
            return {"ok": True, "jpeg_b64": base64.b64encode(data).decode("ascii")}
        return {"ok": False, "message": "unknown"}

    def _tab_inventory(self):
        f = self.nav.page("inventory")
        self.tools._build_inventory(f)

    def open_inventory_filtered(self, text=""):
        """Open Inventory and pre-type `text` into its own search box, so a Home search like 'connected phones' lands
        straight on the phones list (Rakesh, 17 Dec). The inventory search already matches the category column, so
        'phone' / 'camera' / 'printer' filter to that device type."""
        self.show_tab("inventory")
        try:
            t = self.tools
            if text and getattr(t, "var_inv_q", None) is not None:
                t.var_inv_q.set(text)
                t.var_inv_show.set("All devices")
                t._inv_fill()
        except Exception:  # noqa: BLE001
            pass

    def _tab_history(self):
        f = self.nav.page("history")
        self._page_header(f, "history", "History & trends")
        self.history_tab = nd_tabs.HistoryTab(self, f)

    def _tab_compliance(self):
        """The Compliance page: DPDP + IT-compliance in one simple, compact view with cards (the headline numbers)
        and a list (per-PC status), plus the breach register and an Excel export (Rakesh, 16 Dec). Fills on open."""
        f = self.nav.page("compliance")
        self._page_header(f, "compliance", "DPDP & IT compliance")
        import tkinter as tk
        from tkinter import ttk
        # A plain frame, NOT a scroll_area: the per-PC table inside scrolls itself (make_tree sr=True), and nesting a
        # treeview in a vertical scroll canvas collapses it to zero height - that was the big empty band under the
        # cards (Rakesh, 16 Dec: "it's just showing [cards], I can't open the list"). The cards are compact, so the
        # page fits without an outer scroll.
        ttk.Button(f, text="Refresh", command=self._fill_compliance).pack(anchor="w", padx=12, pady=(8, 0))
        self._compliance_inner = tk.Frame(f)
        self._compliance_inner.pack(fill="both", expand=True)
        # fill it the first time it is shown (reading reports is a little heavy, so not at startup)
        self._compliance_filled = False

    def _fill_compliance(self):
        import tkinter as tk
        from tkinter import ttk, filedialog, messagebox
        import nd_dpdp
        import nd_dpdp_compliance as DC
        inner = getattr(self, "_compliance_inner", None)
        if inner is None:
            return
        for w in inner.winfo_children():
            w.destroy()
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            reports = EP.read_reports(folder)
        except Exception as e:  # noqa: BLE001
            tk.Label(inner, text="Could not read PC reports: %s" % e, fg="#b42318").pack(padx=12, pady=12)
            return
        assessments = _dpdp_assessments(reports)
        snap = DC.fleet_snapshot(assessments)
        try:
            alerts = self.alert_log.recent(5000) if getattr(self, "alert_log", None) else []
        except Exception:  # noqa: BLE001
            alerts = []
        register = DC.breach_register(alerts)

        # --- CARDS: the headline numbers, compact ---
        cards = tk.Frame(inner)
        cards.pack(fill="x", padx=10, pady=(8, 4))
        v = snap["verdicts"]
        _, n72 = DC.register_within_hours(register, 72)

        def card(parent, big, label, color):
            c = tk.Frame(parent, bg=color, bd=0)
            c.pack(side="left", padx=6, ipadx=14, ipady=8)
            tk.Label(c, text=str(big), bg=color, fg="#ffffff", font=("", 20, "bold")).pack()
            tk.Label(c, text=label, bg=color, fg="#ffffff", font=("", 9)).pack()

        # Each verdict card is CLICKABLE and filters the per-PC list below to just those PCs (Rakesh, 16 Dec: "I
        # can't open the list or PC which need to replace"). A filter value of None shows all.
        self._compliance_assess = assessments   # kept so the filter + per-PC list can read them
        self._compliance_filter = tk.StringVar(value="")

        def card(parent, big, label, color, verdict=None):
            c = tk.Frame(parent, bg=color, bd=0, cursor=("hand2" if verdict is not None else ""))
            c.pack(side="left", padx=6, ipadx=14, ipady=8)
            l1 = tk.Label(c, text=str(big), bg=color, fg="#ffffff", font=("", 20, "bold"))
            l1.pack()
            l2 = tk.Label(c, text=label, bg=color, fg="#ffffff", font=("", 9))
            l2.pack()
            if verdict is not None:
                for widget in (c, l1, l2):
                    widget.bind("<Button-1>", lambda _e, v=verdict: self._compliance_show(v))

        card(cards, "%d%%" % snap["compliant_pct"], "Fully compliant", "#047857", "OK")
        card(cards, v.get("FIX", 0), "Need a fix", "#b45309", "FIX")
        card(cards, v.get("UPGRADE", 0), "Need upgrade", "#9a3412", "UPGRADE")
        card(cards, v.get("REPLACE", 0), "Must replace", "#b42318", "REPLACE")
        card(cards, len(register), "Incidents logged", "#7c3aed")
        card(cards, n72, "In last 72h", "#be123c")

        tk.Label(inner, text="Click a card above to list those PCs.  (OK / Need a fix / Need upgrade / Must replace)",
                 anchor="w", fg="#6b7280", padx=14).pack(fill="x", pady=(4, 0))
        for ln in DC.readiness_lines(snap, register):
            tk.Label(inner, text="• " + ln, justify="left", anchor="w", wraplength=940,
                     padx=14).pack(fill="x")

        # --- PER-PC LIST (always visible; filters when a card is clicked) ---
        hdr = tk.Frame(inner)
        hdr.pack(fill="x", padx=12, pady=(10, 2))
        self._compliance_list_title = tk.Label(hdr, text="All PCs - compliance verdict", anchor="w",
                                                font=("", 10, "bold"))
        self._compliance_list_title.pack(side="left")
        ttk.Button(hdr, text="Show all", command=lambda: self._compliance_show(None)).pack(side="right")
        self._compliance_pctv = make_tree(inner, ("verdict", "os", "win11", "reason"),
                                          ("Verdict", "Windows", "Win11 CPU", "What to do / why"),
                                          (90, 150, 90, 420), first=("PC", 150), height=12)
        self._compliance_pctv.tag_configure("REPLACE", background="#fde8e8", foreground="#b42318")
        self._compliance_pctv.tag_configure("UPGRADE", background="#ffedd5", foreground="#9a3412")
        self._compliance_pctv.tag_configure("FIX", background="#fef3c7")
        self._compliance_pctv.tag_configure("OK", background="#e9f9ef", foreground="#047857")
        # NOTE: make_tree already places the tree inside its own frame with grid AND packs that frame. Do NOT call
        # .pack() on the tree here - it is grid-managed, so packing it raises and can leave the list unmapped (blank
        # with a count on the card). That was the real reason the compliance list showed nothing (Rakesh, 17 Dec).
        # double-click a PC row -> open its full window
        self._compliance_pctv.bind("<Double-1>", self._compliance_open_pc)
        self._compliance_show(None)     # fill with all PCs

        # --- LIST 2: breach register ---
        tk.Label(inner, text="Breach register (keep for the 72-hour reporting duty)", anchor="w",
                 font=("", 10, "bold"), padx=12, pady=(10, 2)).pack(fill="x")
        btv = make_tree(inner, ("pc", "sev", "action", "summary"), ("PC", "Severity", "Action", "What happened"),
                        (130, 80, 150, 380), first=("When", 130), height=8)
        if register:
            for r in register:
                btv.insert("", "end", text=r["when"], values=(r["pc"], r["severity"], r["action"], r["summary"]))
        else:
            btv.insert("", "end", text="", values=("", "", "", "No security incidents on record."))
        btv.pack(fill="x", padx=12, pady=(0, 8))   # fixed height (height=8), the per-PC list above is the expanding one

        def _export():
            import nd_xlsx
            p = filedialog.asksaveasfilename(parent=self, defaultextension=".xlsx",
                                             initialfile="DPDP-compliance-%s.xlsx" % time.strftime("%Y%m%d"),
                                             filetypes=[("Excel", "*.xlsx")])
            if not p:
                return
            try:
                header, rows = DC.csv_rows(snap, register)
                nd_xlsx.write(p, header, rows, sheet="DPDP compliance")
                messagebox.showinfo(APP, "Saved: %s" % p)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(APP, "Could not save: %s" % e)

        bar = tk.Frame(inner)
        bar.pack(fill="x", padx=12, pady=(0, 12))
        ttk.Button(bar, text="Export to Excel (for records / management)...", command=_export).pack(side="left")
        ttk.Button(bar, text="Per-PC device check...", command=self._dpdp_check).pack(side="left", padx=6)
        self._compliance_filled = True

    def _compliance_show(self, verdict):
        """Fill the per-PC compliance list, optionally filtered to one verdict (OK/FIX/UPGRADE/REPLACE). Called when
        a card is clicked or 'Show all' is pressed (Rakesh, 16 Dec: be able to open the list of PCs that need
        replacing etc)."""
        tv = getattr(self, "_compliance_pctv", None)
        if tv is None or not tv.winfo_exists():
            return
        tv.delete(*tv.get_children())
        label = {"OK": "Fully compliant", "FIX": "Need a fix", "UPGRADE": "Need upgrade",
                 "REPLACE": "Must replace"}.get(verdict, "All PCs")
        try:
            self._compliance_list_title.configure(
                text="%s - compliance verdict   (double-click a PC to open it)" % label)
        except Exception:  # noqa: BLE001
            pass
        order = {"REPLACE": 0, "UPGRADE": 1, "FIX": 2, "OK": 3}
        src = getattr(self, "_compliance_assess", []) or []
        # Be tolerant of either shape: a list of (host, assess) pairs, or of assess dicts carrying their own name.
        norm = []
        for it in src:
            if isinstance(it, (list, tuple)) and len(it) == 2:
                host, a = it
            elif isinstance(it, dict):
                a = it
                host = it.get("pc") or it.get("host") or it.get("hostname") or ""
            else:
                continue
            if isinstance(a, dict):
                norm.append((host, a))
        rows = sorted(norm, key=lambda it: (order.get(it[1].get("verdict"), 4), it[0]))
        shown = 0
        for host, a in rows:
            vd = a.get("verdict", "")
            if verdict and vd != verdict:
                continue
            reason = "; ".join(a.get("fixes", [])) or ("Compliant - no action needed" if vd == "OK" else "")
            tv.insert("", "end", text=host, tags=(vd,),
                      values=(vd, a.get("os_text", "") or a.get("os", ""),
                              a.get("cpu_win11_text", "") or a.get("win11", ""), reason[:200]))
            shown += 1
        if shown == 0:
            # Never leave a blank panel: say why there's nothing to list (Rakesh, 17 Dec: card has a number but the
            # list is blank). If the whole source is empty, the reports haven't loaded; press Refresh.
            msg = ("No PC reports loaded yet - press Refresh above." if not norm
                   else "No PC currently has this verdict." if verdict
                   else "No PCs to show.")
            tv.insert("", "end", text="", values=("", "", "", msg))

    def _compliance_open_pc(self, _event=None):
        """Double-click a PC in the compliance list -> open its full details window (same as the Computers page)."""
        tv = getattr(self, "_compliance_pctv", None)
        if tv is None:
            return
        sel = tv.selection()
        if not sel:
            return
        pc = tv.item(sel[0], "text")
        if pc:
            try:
                self._livepcs_open_window_for(pc)
            except Exception:  # noqa: BLE001
                pass

    def show_tab(self, name):
        """Opens a page by its key ('devices', 'usage', 't_guard'...); 'tools' opens the Security section."""
        tgt = {"tools": "t_guard"}.get(name, name)
        try: self.diag.start(f"open_tab:{tgt}")
        except Exception: pass
        self.nav.select(tgt)
        try: self.after(50, lambda: self.diag.stop(f"open_tab:{tgt}"))
        except Exception: pass

    def _net_mode_changed(self, mode):
        self._settings()["net_mode"] = mode
        self._save_settings()
        if self._offline_mode():
            # entering Offline: the remembered office devices are meant to be unreachable now - close the
            # "not answering / stopped responding" alerts they raised so Offline is actually quiet.
            for key in [k for k in self.alerts_active if k.startswith(("watch:", "login_check:"))]:
                self.alerts_active.pop(key, None)
            try:
                for pat in ("not answering", "stopped responding", "have stopped responding", "went offline"):
                    self.alert_log.resolve(pat)
                self._refresh_alerts()
            except Exception:  # noqa: BLE001
                pass

    def _offline_mode(self):
        """True when the user is working offline on purpose (Offline mode, or Auto with no internet). Used to
        silence alerts about remembered devices being unreachable - expected when disconnected from the office."""
        m = self._settings().get("net_mode", "auto")
        if m == "offline":
            return True
        if m == "online":
            return False
        try:
            return not core.online()
        except Exception:  # noqa: BLE001
            return False

    def _view_saved(self):
        """The user switched a page (or the whole app) between table and list: redraw and remember it."""
        nd_view.refresh(_page_of_widget)
        self._settings()["view_modes"] = nd_view.modes()
        self._save_settings()

    def _tab_changed(self, _=None):
        cur = self.nav.current()
        # Scan toolbar + progress + summary band shows ONLY on Home; every other tab gets that whole strip back for
        # its own data (Rakesh, 17 Dec: "i don't need to see scan status from everywhere; other tabs can use full
        # tab"). The scan still runs in the background and its status is on Home.
        try:
            head = getattr(self, "_head", None)
            if head is not None:
                if cur == "home":
                    if not head.winfo_ismapped():
                        # Put the scan band back at the TOP (Rakesh, 17 Dec: "scan data in upper side"). SectionNav is
                        # a plain class, not a widget, so 'before=self.nav' is invalid and used to drop the band to the
                        # bottom; anchor on its first real widget, the modebar, which IS a child of this window.
                        anchor = getattr(self.nav, "modebar", None)
                        try:
                            if anchor is not None:
                                head.pack(fill="x", before=anchor)
                            else:
                                head.pack(fill="x", side="top")
                        except Exception:  # noqa: BLE001
                            head.pack(fill="x", side="top")
                elif head.winfo_ismapped():
                    head.pack_forget()
        except Exception:  # noqa: BLE001
            pass
        try:
            if cur == "livepcs":
                # the 30-s refresh pauses while the page is hidden: catch up at once when it comes back
                if getattr(self, "livepcs_tv", None) and \
                        time.monotonic() - getattr(self, "_livepcs_read_at", 0) > 25:
                    self._livepcs_refresh()
                # Re-pack the toolbar buttons now the page has a real width, so the wrapping bar collapses to the
                # rows it actually needs instead of leaving a tall empty band above the list (Rakesh, 16 Dec: "white
                # space still between menu and list"). The bar's own <Configure> sometimes fires before the page is
                # visible (width 1), leaving its grid at the initial tall height until a manual resize.
                bar = getattr(self, "_livepcs_bar", None)
                if bar is not None:
                    self.after(30, lambda: bar._reflow(force=True))
            elif cur == "monitor":
                if self.mon:
                    self._graph()
                    self._talkers()
            elif cur == "map":
                self.map.redraw()
            elif cur == "binding":
                self.binding.refresh()
            elif cur == "usage":
                self.usage_tab.refresh()
            elif cur == "home":
                self.home.refresh()
            elif cur == "slow":
                self.slow.refresh()
            elif cur == "compliance":
                # fill the first time, then on every reopen so the numbers stay current (reading reports is quick)
                self._fill_compliance()
            elif cur == "rca":
                # Auto-run so the page is never blank when opened (Rakesh, 14 Dec: "root cause still showing blank").
                self.run_rca()
            elif cur == "bwplan":
                self.bwplan.refresh()
            elif cur == "sweep":
                pass
            elif cur == "pccare":
                self.pccare.refresh()
            elif cur == "commands":
                self.commands.refresh()
            elif cur == "alerts":
                self.alerts_tab.refresh()
            elif cur == "history":
                self.history_tab.refresh()
            elif cur == "inventory":
                self.tools._inv_done(None, "")
            elif cur and cur.startswith("t_"):
                self.tools.show(cur[2:])
            elif cur in nd_protab.ALWAYS_PAGES or (core.IS_PRO and cur in nd_protab.PRO_PAGES):
                factory = nd_protab.ALWAYS_PAGES.get(cur) or nd_protab.PRO_PAGES[cur]
                if cur not in self._pro_built:
                    self._pro_built[cur] = factory(self, self.nav.page(cur))
                else:
                    pg = self._pro_built[cur]
                    for m in ("load", "refresh"):
                        if hasattr(pg, m):
                            getattr(pg, m)()
                            break
        except Exception:
            pass

    def after_tags_changed(self):
        T.apply_tags(self.devices, self.db, self.mon.neighbors_copy() if self.mon else {})
        self._usage_devices()
        self.fill_devices()
        self._tab_changed()

    def open_device(self, d):
        DeviceWindow(self, d)

    def ping_device(self, d):
        PingWindow(self, d["ip"], d.get("name"))

    def ip_type_of(self, d):
        typ, _ = M.ip_type(d, self.mon, self.db, self.raw) if d.get("online") else ("", "")
        return "Not known yet" if typ == "Unknown" else typ

    def open_folder(self, path):
        try:
            if core.IS_WIN:
                os.startfile(path)
            else:
                subprocess.Popen(["open" if core.IS_MAC else "xdg-open", path])
        except Exception:
            pass

    def _tab_monitor(self):
        f = self.nav.page("monitor")
        self._page_header(f, "monitor", "Live monitor")
        top = ttk.Frame(f, padding=(0, 6))
        top.pack(fill="x")
        self.btn_mon = ttk.Button(top, text="Stop monitor", command=self.toggle_monitor)
        self.btn_mon.pack(side="left")
        self.mon_labels = {}
        g = ttk.Frame(top)
        g.pack(side="left", padx=14)
        for i, (k, lab) in enumerate((("flows", "Traffic data (bandwidth):"), ("syslog", "Router log (ether2 etc):"),
                                      ("sniffer", "Packet sniffer:"), ("health", "Right now:"))):
            ttk.Label(g, text=lab, font=("Segoe UI", 9, "bold")).grid(row=i // 2, column=(i % 2) * 2, sticky="w", padx=(0, 4))
            v = tk.StringVar(value="-")
            ttk.Label(g, textvariable=v, width=48).grid(row=i // 2, column=(i % 2) * 2 + 1, sticky="w")
            self.mon_labels[k] = v
        # graph on top, the two tables below - every divider can be dragged (graph height, and table widths)
        pv = ttk.PanedWindow(f, orient="vertical")
        pv.pack(fill="both", expand=True)
        gf = ttk.Frame(pv)
        pv.add(gf, weight=1)
        self.cv = tk.Canvas(gf, bg="white", height=130, highlightthickness=1, highlightbackground="#d0d5dd")
        self.cv.pack(fill="both", expand=True, pady=(2, 2))
        self.cv.bind("<Configure>", lambda e: self.mon and self._graph())
        pw = ttk.PanedWindow(pv, orient="horizontal")
        pv.add(pw, weight=4)
        a, b = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(a, weight=1)
        pw.add(b, weight=1)
        ttk.Label(a, text="Top bandwidth users (double-click to analyse)", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.tt = make_tree(a, ("ip", "down", "up", "ten", "app", "site", "risk"),
                            ("IP", "Download", "Upload", "Last 10 min", "Main app", "Main website", "Risk"),
                            (105, 80, 80, 85, 150, 170, 150), first=("Device", 150), sr=True)
        self.tt.bind("<Double-1>", self._talker_open)
        ttk.Label(b, text="Events timeline (newest first)", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.te = make_tree(b, ("sev", "src", "ev"), ("Level", "Source", "Event"), (70, 110, 520), first=("Time", 80))

    def _livepcs_selected_name(self):
        """The PC name selected in the Computers list, or None (then the remote-desktop window asks which PC)."""
        try:
            sel = self.livepcs_tv.selection()
            if sel:
                r = self._livepcs_rows.get(sel[0])
                if r:
                    return r.get("pc")
        except Exception:  # noqa: BLE001
            pass
        return None

    def _tab_livepcs(self):
        """One menu for every agent PC's live data (Rakesh, 2 Dec): a colour-coded row per PC - last report,
        agent version, CPU/RAM/disk, health, and whether it is contained - with a detail pane below showing
        that PC's recent findings and, if it is quarantined, the Undo / Limited / Turn-off buttons."""
        f = self.nav.page("livepcs")
        self._page_header(f, "livepcs", "All computers - live status, full details, issues and fixes")
        # Toolbar: one PRIMARY action + tidy grouped secondaries, instead of 9 equal buttons in a row that was hard
        # to scan (Rakesh, 12 Dec: compact, categorized, glanceable). Rare actions move into a "More" menu.
        top = tk.Frame(f, bg=nd_theme.PANEL)
        top.pack(fill="x", pady=(2, 0))
        top.pack_propagate(True)        # shrink to the toolbar's real height - no reserved band under it
        # When the page first becomes visible the button bar hasn't measured its width yet and reserves space for a
        # wrapped 2nd row, leaving a grey band between the toolbar and the list (Rakesh, 17 Dec: "white space still
        # between menu and list"). Reflow it once the page is actually mapped and sized, so the bar is exactly 1 row.
        f.bind("<Map>", lambda e: (getattr(self, "_livepcs_bar", None)
                                   and self.after(40, lambda: self._livepcs_bar._reflow(force=True))), add="+")
        # The "N PCs reporting | M stale ..." line used to sit up here and took more height than the submenu
        # (Rakesh, 17 Dec). It now lives in a thin strip at the BOTTOM of the page (packed further down), so the
        # toolbar + list get the top space. Only the small refresh button stays on the right here.
        self.livepcs_count = tk.StringVar(value="")
        ttk.Button(top, text="↻", width=3, command=lambda: self._livepcs_refresh(clicked=True)).pack(side="right")
        # the action buttons sit on the left in a WRAPPING bar, so none is clipped on a narrow window ("Disk health"
        # was showing as "Disl") - they drop to a second row instead (Rakesh, 15 Dec).
        barwrap = tk.Frame(top, bg=nd_theme.PANEL)
        barwrap.pack(side="left", fill="x", expand=True)
        bar = nd_tabs.ButtonBar(barwrap, pady=(0, 0))
        self._livepcs_bar = bar     # kept so _tab_changed can force a reflow when the page becomes visible
        bar.add("Fix everything + update agents", self._livepcs_fix_everything, style="Big.TButton")
        bar.add("Remote desktop", lambda: self.open_remote_desktop(self._livepcs_selected_name()))
        bar.add("Quick scan", lambda: self._livepcs_scan_all("quickscan"))
        bar.add("Deep scan + clean", lambda: self._livepcs_scan_all("fullscan"))
        bar.add("Deleted / quarantined", self._scan_actions_window)
        bar.add("Diagnose all agents", self._fleet_diag_window)
        # Rakesh, 25 Dec 01:55: 'find loops and fix them'. Security audit reads the router's own
        # config (WPS, PSK length, default admin, open services, SNMP defaults, firmware, guest
        # isolation) and shows one-click fixes. Works on the Fanair MikroTik and his home MikroTik.
        bar.add("Security audit", self._security_audit_window)
        bar.add("Switch neighbors (CDP/LLDP)", self._neighbors_window)
        bar.add("Disk health", self._disk_health_window)
        # everything else (less frequent) in a compact menu
        mb = ttk.Menubutton(bar.frame, text="More")   # ttk adds its own arrow indicator; don't put one in the text too
        mm = tk.Menu(mb, tearoff=0)
        mm.add_command(label="Loop rescue (network very slow / internet dropped)...", command=self.loop_rescue)
        mm.add_command(label="Update agents only", command=self._livepcs_update_all)
        mm.add_command(label="Fix stale / old-agent PCs (one-click command)...", command=self._stale_fix_command)
        mm.add_command(label="Back up all PCs now", command=self._backup_all)
        mm.add_command(label="Restore files", command=self._restore_rescued)
        mm.add_separator()
        mm.add_command(label="Export full fleet details + DPDP (office + remote PCs, Excel .xlsx)...",
                       command=self._export_device_details)
        mm.add_command(label="DPDP compliance check (which PCs are safe / need fixing / replace)...",
                       command=self._dpdp_check)
        mm.add_command(label="DPDP dashboard + breach register (whole office, for records)...",
                       command=self._dpdp_dashboard)
        mm.add_separator()
        mm.add_command(label="Auto-quarantine breaches (on/off)", command=self._toggle_auto_quarantine)
        mb["menu"] = mm
        bar._btns.append(mb)        # include the More menu in the wrap flow
        # Fix-progress bar (like the scan bar on Home): when a fix is queued for one or more PCs, show a live
        # bar + "X of N done, Y pending, ~Z min left" so the user can see it working instead of clicking again
        # and again with no feedback (Rakesh, 15 Dec). Hidden until a fix is in flight.
        self._fixprog = tk.Frame(f, bg=nd_theme.PANEL)
        self.fix_pb = ttk.Progressbar(self._fixprog, maximum=100, mode="determinate")
        self.fix_pb.pack(side="left", fill="x", expand=True, padx=(0, 10))
        self.fix_prog_var = tk.StringVar(value="")
        tk.Label(self._fixprog, textvariable=self.fix_prog_var, bg=nd_theme.PANEL, fg=nd_theme.INK,
                 font=(nd_theme.FAMILY, 9)).pack(side="left")
        self._fix_hide_btn = ttk.Button(self._fixprog, text="Hide", width=6,
                                        command=lambda: self._fixprog.pack_forget())
        self._fix_hide_btn.pack(side="right")
        self._fix_watch = {}        # PC name -> (queued_epoch, label); a PC clears when it re-reports after that
        self._fix_watch_started = 0.0
        # FULL-HEIGHT inventory table - the whole system picture in one view, no half-hidden panel below (Rakesh,
        # 12 Dec). Click a PC name to open its full window (issues, fixes, usage charts); the list stays full-screen
        # and scrolls smoothly. Columns: live load (CPU/RAM/Disk), total RAM & disk, disk health, ethernet, agent,
        # alerts, state.
        # Disconnected important devices + agent PCs that dropped off (Rakesh, 12 Dec: show what's disconnected so
        # nothing important stays down unnoticed). A compact amber line above the list; blank when all is connected.
        self.livepcs_disc = tk.StringVar(value="")
        self._disc_lbl = tk.Label(f, textvariable=self.livepcs_disc, anchor="w", justify="left",
                                  fg="#92400e", bg="#fef3c7", wraplength=1400, padx=8, pady=4)
        # packed above the table only when there is something disconnected (see _update_disconnected)
        # The table fills ALL remaining space directly under the toolbar - no top padding, so there is no empty band
        # between the buttons and the list (Rakesh, 14 Dec: unwanted space between the submenu and the list).
        a = ttk.Frame(f)
        a.pack(fill="both", expand=True, pady=(0, 0))
        self.livepcs_tv = make_tree(
            a, ("ip", "cpu", "ram", "ramgb", "disk", "diskgb", "dstatus", "eth",
                "agent", "live", "shot", "alerts", "dpdp", "state", "fix"),
            ("IP", "CPU %", "RAM free", "RAM", "Disk free", "Disk", "Disk health", "Ethernet",
             "Agent", "Live", "Shot", "Alerts", "DPDP", "State", "Fix"),
            (105, 58, 70, 62, 70, 62, 82, 95, 78, 70, 48, 58, 86, 120, 90), first=("PC", 150), sr=True)
        # Distinct bands so the eye never confuses the four states (Rakesh, 17 Dec: "critical, stale and OK look the
        # same colour"): critical = clear red, warning = amber, stale/not-reporting = a solid blue-grey with muted
        # grey text (plainly "this is dimmed/asleep", not an OK white row and not a red problem), contained = indigo.
        for tag, col in (("critical", "#fdd8d8"), ("warning", "#fdecb8")):
            self.livepcs_tv.tag_configure(tag, background=col, foreground="#7a271a" if tag == "critical" else "#7a4a00")
        self.livepcs_tv.tag_configure("contained", background="#dfe3ff", foreground="#312e81")
        self.livepcs_tv.tag_configure("stale", background="#d6dde6", foreground="#64748b")
        # A renamed PC is shown in violet with "(was OLD)" until you decide whether to keep its old tag details
        # or edit them - right-click the row for the two choices (Rakesh, 15 Dec).
        self.livepcs_tv.tag_configure("renamed", background="#efe6ff", foreground="#5b21b6")
        # single click on a row opens that PC's full window (its name is the obvious thing to click); Enter does too
        def _click_open(e):
            row = self.livepcs_tv.identify_row(e.y)
            if not row:                               # header / empty space
                return
            # Clicking the "⚡ Fix" cell fixes JUST that PC through the agent, instead of opening its window (Rakesh,
            # 17 Dec: a Fixer button on each PC so I fix them one by one). Any other cell opens the PC's full window.
            try:
                col = self.livepcs_tv.identify_column(e.x)      # "#N" - the Fix column is the last one, #15
                if col == "#15" and (self.livepcs_tv.set(row, "fix") or "").strip().startswith("⚡"):
                    from tkinter import messagebox
                    if messagebox.askyesno(APP, "Fix %s now?\n\nNetwork Doctor will tell this PC's agent to free "
                                           "CPU/RAM, clean and check the disk, repair slow/hang and run a security "
                                           "clean - whatever it needs. Safe; nothing destructive." % row):
                        self._livepcs_fix_one(row, "fix-all", "Fix everything")
                    return
            except Exception:  # noqa: BLE001
                pass
            self.after(1, self._livepcs_open_window)
        self.livepcs_tv.bind("<ButtonRelease-1>", _click_open)
        self.livepcs_tv.bind("<Return>", self._livepcs_open_window)
        self.livepcs_tv.bind("<Button-3>", self._livepcs_right_click)
        self.livepcs_tv.bind("<Double-1>", self._livepcs_open_window)
        # smooth mouse-wheel scrolling over the list
        def _wheel(e):
            self.livepcs_tv.yview_scroll(int(-1 * (e.delta / 120)) if e.delta else (1 if e.num == 5 else -1), "units")
            return "break"
        self.livepcs_tv.bind("<MouseWheel>", _wheel)
        self.livepcs_tv.bind("<Button-4>", _wheel)
        self.livepcs_tv.bind("<Button-5>", _wheel)
        # bottom strip: the "click a PC" hint on the left and the fleet count line on the right, in one compact row
        botline = tk.Frame(f, bg=nd_theme.PANEL)
        botline.pack(fill="x", pady=(2, 0))
        ttk.Label(botline, text="Click a PC to open its full details, issues, fixes and usage in a new window.",
                  style="CardMuted.TLabel").pack(side="left")
        ttk.Label(botline, textvariable=self.livepcs_count, style="CardMuted.TLabel").pack(side="right", padx=(10, 2))
        # The old below-the-list detail panel and action strip are gone - each PC opens in its own window now, so
        # the list is full-height and nothing is half-hidden (Rakesh, 12 Dec). Keep the attribute names other code
        # reads as harmless no-op placeholders.
        self.livepcs_actions = None
        self.livepcs_detail = None
        self._livepcs_rows = {}
        self._livepcs_refresh()
        if not getattr(self, "_livepcs_auto_on", False):
            self._livepcs_auto_on = True
            self._livepcs_autorefresh()

    def _livepcs_autorefresh(self):
        """Keep the Live PCs list current on its own so updates (new agent versions, freshness) show without the
        user clicking Refresh - this is why updated PCs looked stuck on 2.3.0 (Rakesh, 3 Dec). Reschedules itself
        every 30s while the tab's tree still exists; stops quietly once it's gone."""
        try:
            tv = getattr(self, "livepcs_tv", None)
            if tv and tv.winfo_exists():
                # every 30 s while the Computers page is on screen, every 5 min behind other pages (14 Dec, lighter
                # app: it re-read every PC's reports every 30 s all day unseen). The slow pass still retires renamed
                # PCs on its own; opening the page refreshes it at once (_tab_changed).
                if self._page_shown("livepcs") or time.monotonic() - getattr(self, "_livepcs_read_at", 0) > 300:
                    self._livepcs_refresh()
                self.after(30000, self._livepcs_autorefresh)
            else:
                self._livepcs_auto_on = False   # tab closed - let a reopen start a fresh loop
        except Exception:  # noqa: BLE001
            self._livepcs_auto_on = False

    def _livepcs_refresh(self, clicked=False):
        # Read the report folder OFF the UI thread - it scans every pc-*.json and health CSV, which with many
        # PCs took long enough to freeze the window (Rakesh, 3 Dec: "not responding 8 of 10 times"). The heavy
        # read runs in a worker; the table is rendered back on the UI thread via the queue. Guarded so only one
        # refresh runs at a time (the 30s auto-refresh could otherwise stack up).
        import time as _t
        # Self-healing guard: if a previous read's render callback was dropped (tab closed mid-read, queue lost),
        # the flag could stay True forever and then EVERY ↻ click did nothing (Rakesh, 12 Dec). Clear it if the
        # last read started more than 20 s ago - a real read never takes that long.
        if getattr(self, "_livepcs_reading", False):
            if _t.monotonic() - getattr(self, "_livepcs_read_at", 0) < 20:
                return
            self._livepcs_reading = False
        tv = getattr(self, "livepcs_tv", None)
        if not tv:
            return
        self._livepcs_reading = True
        self._livepcs_read_at = _t.monotonic()
        if clicked:
            # a manual click always gets visible feedback, even when the data turns out unchanged
            try:
                self.livepcs_count.set("Refreshing...")
            except Exception:  # noqa: BLE001
                pass

        endpoint_dir = self._settings().get("endpoint_dir") or ""

        def work():
            try:
                rows = EP.live_pcs(EP.reports_dir(endpoint_dir))
            except Exception:  # noqa: BLE001
                rows = []
            self.q.put(("call", lambda: self._livepcs_render(rows)))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _livepcs_render(self, rows):
        self._livepcs_reading = False
        tv = getattr(self, "livepcs_tv", None)
        if not tv or not tv.winfo_exists():
            return
        tv.delete(*tv.get_children())
        # AUTO-RETIRE a renamed PC's OLD name (Rakesh, 12 Dec). live_pcs flags a row renamed_away when another name
        # reports the SAME machine_id and this one has gone stale - i.e. the same physical PC under its new name is
        # live. Clear the old name's files + alerts so it drops off on its own, within a few minutes of the rename,
        # and fixes stop being aimed at a name that no longer exists. A PC that is only OFF is never flagged.
        retired = [r for r in rows if r.get("renamed_away")]
        if retired:
            done = getattr(self, "_renamed_done", None)
            if done is None:
                done = self._renamed_done = set()
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            for r in retired:
                oldpc = r.get("pc") or ""
                if not oldpc or oldpc in done:
                    continue
                done.add(oldpc)
                try:
                    EP.forget_pc(folder, oldpc)
                    if getattr(self, "alert_log", None):
                        self.alert_log.forget_pc(oldpc)
                except Exception:  # noqa: BLE001
                    pass
            rows = [r for r in rows if not r.get("renamed_away")]
        self._livepcs_rows = {}
        self._livepcs_last = rows        # kept for the per-PC double-click window to reuse
        # If office-wide auto-quarantine is on, make sure every PC (incl. ones that just joined) is armed.
        if self._settings().get("auto_quarantine_all"):
            armed = self._settings().setdefault("_armed_pcs", {})
            for r in rows:
                pc = r.get("pc")
                if pc and pc not in armed:
                    try:
                        self.queue_agent_want(pc, "netshield-arm")
                        armed[pc] = True
                    except Exception:  # noqa: BLE001
                        pass
        # Pending renames by the new name (what the PC reports as now), so the matching row shows "(was OLD)".
        renames_by_new = {}
        for mid, info in (self.db.get("pc_renames") or {}).items():
            nm = (info.get("new") or "").upper()
            if nm:
                renames_by_new[nm] = info
        self._livepcs_renames_by_new = renames_by_new
        bad = 0
        for r in rows:
            self._livepcs_rows[r["pc"]] = r
            rename = renames_by_new.get(str(r.get("pc", "")).upper())
            # Colour PRIORITY (Rakesh, 17 Dec): a PC that isn't reporting is coloured STALE, not critical/warning -
            # its health reading is old, so it must not sit red among live problem PCs. Only a renamed row (needs a
            # decision) and a contained row (IT quarantined it on purpose) outrank stale.
            tag = ""
            if rename:
                tag = "renamed"
            elif r.get("contained"):
                tag = "contained"
            elif r.get("stale"):
                tag = "stale"
            elif r["worst"] == "critical":
                tag = "critical"
            elif r["worst"] == "warning":
                tag = "warning"
            if r["worst"] in ("critical", "warning") or r.get("contained"):
                bad += 1
            state = ("QUARANTINED" if r.get("contained") == "full"
                     else "Limited block" if r.get("contained") == "limited"
                     else r["worst"].title() if r["worst"] != "ok" else "OK")
            # A PC that is stale but still reachable on the LAN has a STOPPED agent (so no usage, no self-update,
            # no reports) - make that actionable right in the State column instead of a bland "OK" (Rakesh, 15 Dec:
            # MAYANK used daily but no data and not updating). An off/asleep PC keeps its normal state.
            if r.get("stale"):
                reason = (getattr(self, "_stale_reason", {}) or {}).get(r.get("pc"), "")
                if "agent isn't reporting" in reason or "restart the agent" in reason:
                    state = "Agent stopped - right-click to fix"
            def pct(v):
                return (str(v) + "%") if v not in ("", None) else "-"
            def gb(v):
                return ("%g GB" % v) if v not in ("", None) else "-"
            def _pctnum(v):
                try:
                    return float(v)
                except (TypeError, ValueError):
                    return 0.0
            agent = r.get("agent", "") or "?"
            if r.get("agent_old"):
                agent += " (old)"
            fresh = r.get("fresh", "?")
            if r.get("stale"):
                try:
                    if self._agent_paused(r["pc"]):
                        fresh += " (paused by IT)"   # silent on purpose - not a dead agent or a PC that's off
                except Exception:  # noqa: BLE001
                    pass
            na, nc = r.get("nalerts", 0), r.get("ncrit", 0)
            alerts = ("%d (%d crit)" % (na, nc)) if nc else (str(na) if na else "-")
            # Disk health is only reported by the current agent. A blank one on an OLD-agent PC isn't a bug - that
            # PC just hasn't the newer agent yet; say so instead of a bare "-" (Rakesh, 14 Dec: "many PCs have no
            # disk health"). A current agent that still shows blank means the disk genuinely didn't report SMART.
            dh = r.get("disk_status") or ("update agent" if (r.get("agent_old") or r.get("stale")) else "-")
            # DPDP verdict per PC (OK / FIX / UPGRADE / REPLACE) right in the list, so you can see at a glance which
            # PCs need a fix, an OS upgrade, or a hardware replacement (Rakesh, 15 Dec: final result in the list).
            dpdp = self._dpdp_verdict_for(r.get("pc", ""))
            # Screenshot dot: green = a shot in the last ~10 min, amber = within the hour, red = none/old. A plain
            # coloured ball + a word so it reads on any theme (Tk can't tint one cell) (Rakesh, 17 Dec).
            shot = {"green": "🟢 live", "amber": "🟡 slow", "red": "🔴 none"}.get(r.get("shot_dot", "red"), "🔴 none")
            label = r["pc"]
            if rename:
                label = "%s  (was %s - right-click)" % (r["pc"], rename.get("old", ""))
            # Per-PC Fix cell (Rakesh, 17 Dec): show "⚡ Fix" only when the agent can actually DO something about this
            # PC right now - it must be REPORTING (a stale/off PC can't be fixed from here) and have a real problem the
            # agent fixes (a warning/critical finding, or heavy CPU/RAM/disk it can clear). Click the cell to run it on
            # that one PC. Quarantined / renamed rows show "-" (those are decisions, handled by right-click).
            fixable = (not r.get("stale") and not r.get("contained") and not rename
                       and (r.get("worst") in ("warning", "critical")
                            or _pctnum(r.get("cpu")) >= 85 or _pctnum(r.get("ram")) >= 90
                            or _pctnum(r.get("disk")) >= 90))
            fixcell = "⚡ Fix" if fixable else "-"
            tv.insert("", "end", iid=r["pc"], text=label,
                      values=(r.get("ip", ""), pct(r.get("cpu")), pct(r.get("ram")), gb(r.get("ram_gb")),
                              pct(r.get("disk")), gb(r.get("disk_gb")), dh,
                              r.get("eth") or "-", agent, fresh, shot, alerts, dpdp, state, fixcell),
                      tags=(tag,) if tag else ())
        stale_n = sum(1 for r in rows if r.get("stale"))
        old_n = sum(1 for r in rows if r.get("agent_old"))
        # Auto-push the update: when any PC is on an older agent, queue "update-now" to ALL so every PC pulls the new
        # agent on its next ~45s poll - no clicking "Update all agents" (Rakesh, 17 Dec: make upgrades faster). The
        # want is a one-time token; PCs already current ignore it. Fires only when the old count changed, so it isn't
        # re-queued every refresh. Truly ancient agents that can't self-update still need the one-time command.
        try:
            if old_n and old_n != getattr(self, "_last_old_n", -1):
                self.queue_agent_want("ALL", "update-now")
            self._last_old_n = old_n
        except Exception:  # noqa: BLE001
            pass
        extra = []
        if stale_n:
            extra.append("%d stale (no report in 1h+)" % stale_n)
        if old_n:
            # Honest wording: a very old agent CANNOT self-update and the admin-share push fails on workgroup PCs,
            # so each needs the one-time command once - right-click the PC or use More > "Fix stale / old-agent PCs"
            # (Rakesh, 15 Dec: old agents still stuck).
            extra.append("%d on an old agent - right-click to update (needs a one-time command each)" % old_n)
        # If problems that Network Doctor could fix BY ITSELF on the router keep coming back only because no router
        # login is saved, say so here - once, plainly - so the one setting that turns on self-healing is obvious
        # (Rakesh, 15 Dec: fix it automatically so the same conflict doesn't repeat). With a login saved, these
        # already auto-fix on sight and never return.
        try:
            if self._autofix_blocked_on_router_login():
                extra.append("auto-fix is waiting for your router login - add it once in Setup > Router login and "
                             "repeat conflicts fix themselves")
        except Exception:  # noqa: BLE001
            pass
        tail = ("   |   " + ", ".join(extra)) if extra else ""
        import time as _t
        when = _t.strftime("%H:%M:%S")
        self.livepcs_count.set("%d PC(s) reporting - %d need attention%s   (updated %s)" % (len(rows), bad, tail, when))
        # Keep the user's chosen column sort after the 30-s auto-refresh rebuilds the list, so a filter/sort stays
        # put instead of snapping back to the default every half-minute (Rakesh, 16 Dec: "filter automatically
        # changed... did not stay filtered"). tree_resort is a no-op when no column was clicked.
        try:
            nd_tabs.tree_resort(tv)
        except Exception:  # noqa: BLE001
            pass
        self._update_disconnected(rows)

    def _autofix_blocked_on_router_login(self):
        """True when there are OPEN alerts Network Doctor could fix by itself on the router (IP conflict, DHCP,
        DNS and the other AUTO_SAFE kinds) but no router login is saved - the single thing stopping self-healing.
        Cheap: checks the saved login first and only scans alerts if it's missing."""
        if self.router_client(ask=False) is not None:
            return False                       # login is saved -> self-healing is already on
        for e in self.alert_log.recent(200):
            if e.get("status") == "fixed":
                continue
            try:
                r = AL.explain(e.get("text", ""), e.get("sev", "warning"), self.lip, self.gw, self.net)
            except Exception:  # noqa: BLE001
                continue
            kind = r.get("kind", "")
            if kind in ("ip_conflict", "dns", "dhcp_full") or (
                    kind in AL.AUTO_SAFE and any(a.get("where") == "router" for a in r.get("auto", []))):
                return True
        return False

    def _disconnected_reason(self, dev):
        """For each offline important device, say WHY it's gone (Rakesh, 12 Dec: "check if IP changed or something
        else"): if its MAC is in the router/OS ARP table at a DIFFERENT IP, it just CHANGED IP (still reachable);
        otherwise its MAC isn't anywhere, so it is genuinely not responding. Adds 'reason' and 'new_ip' to each."""
        arp = {}
        try:
            arp = {(m or "").upper(): ip for ip, m in core.os_arp_table().items() if m}
        except Exception:  # noqa: BLE001
            arp = {}
        for d in dev:
            mac = (d.get("mac") or "").upper()
            old_ip = d.get("ip") or ""
            new_ip = arp.get(mac, "") if mac else ""
            if new_ip and new_ip != old_ip:
                d["reason"] = "changed IP -> now at %s" % new_ip
                d["new_ip"] = new_ip
            else:
                d["reason"] = "not found on the network (powered off, cable/PoE, or truly down)"
                d["new_ip"] = ""
        return dev

    def _update_disconnected(self, rows):
        """Show, above the PC list, the IMPORTANT things that have disconnected: cameras / NVR / router / switches /
        printers / biometric that went offline, plus any agent PC that was reporting and has now dropped off (not a
        renamed one). Blank when nothing important is down (Rakesh, 12 Dec)."""
        try:
            parts = []
            try:
                dev = self._disconnected_reason(core.disconnected_important(list(self.devices)))
            except Exception:  # noqa: BLE001
                dev = []
            if dev:
                names = ", ".join(("%s (%s)" % (d.get("name") or d.get("ip") or "?", d.get("reason", "")))
                                  for d in dev[:10])
                parts.append("%d important device(s) offline: %s" % (len(dev), names))
            # NEW important devices that appeared this week, so a rising count is explained (Rakesh, 12 Dec: "43
            # cameras again, where is the new one"). Shows which camera/NVR/etc. is newly on the network.
            try:
                newdev = core.recently_appeared_important(list(self.devices))
            except Exception:  # noqa: BLE001
                newdev = []
            if newdev:
                nnames = ", ".join(("%s (%s)" % (d.get("name") or d.get("ip") or "?", d.get("since", "")))
                                   for d in newdev[:10])
                parts.append("%d new device(s) appeared: %s" % (len(newdev), nnames))
            # agent PCs that have gone stale (dropped off) - a renamed one is retired, not "disconnected".
            # Classify each with a reachability reason worked out off-thread (see _classify_stale_pcs), so a stale
            # PC says WHY it's stale (Rakesh, 12 Dec: PCs on but stale): reachable on the LAN -> its agent is
            # stopped/blocked (needs a restart/firewall check); not reachable -> it's off or asleep.
            down_pcs = [r for r in rows if r.get("stale") and not r.get("renamed_away")]
            if down_pcs:
                reasons = stale_reasons(down_pcs, getattr(self, "_stale_reason", {}) or {}, self._agent_paused)
                pnames = ", ".join(("%s%s" % (r.get("pc") or "?",
                                              (" - " + reasons[r.get("pc")]) if reasons.get(r.get("pc")) else ""))
                                   for r in down_pcs[:10])
                parts.append("%d PC(s) not reporting: %s" % (len(down_pcs), pnames))
                # refresh the reachability classification in the background for next time (never on the UI thread).
                # A PC IT paused is not pinged: its silence is expected and its reason is already known.
                self._queue_stale_classify([(r.get("pc"), r.get("ip")) for r in down_pcs
                                            if r.get("ip") and reasons.get(r.get("pc")) != PAUSED_REASON])
            lbl = getattr(self, "_disc_lbl", None)
            if not lbl:
                return
            if parts:
                self.livepcs_disc.set("Disconnected - check & reconnect:   " + "      ".join(parts))
                if not lbl.winfo_ismapped():
                    # place it directly above the PC table (the last child packed into the tab frame)
                    tbl = getattr(self, "livepcs_tv", None)
                    anchor = tbl.master if tbl is not None else None
                    try:
                        lbl.pack(fill="x", before=anchor) if anchor is not None else lbl.pack(fill="x")
                    except Exception:  # noqa: BLE001
                        lbl.pack(fill="x")
            else:
                self.livepcs_disc.set("")
                lbl.pack_forget()
        except Exception:  # noqa: BLE001
            pass

    def _queue_stale_classify(self, pcs):
        """Kick off a background ping of each stale PC to work out WHY it isn't reporting, at most once a minute so
        it never piles up. Results land in self._stale_reason for the next banner refresh."""
        import time as _t
        if _t.monotonic() - getattr(self, "_stale_classify_t", 0) < 60:
            return
        self._stale_classify_t = _t.monotonic()
        import threading
        threading.Thread(target=self._classify_stale_pcs, args=(list(pcs),), daemon=True).start()

    def _classify_stale_pcs(self, pcs):
        """Ping each stale PC (off the UI thread). Reachable on the LAN but not reporting => its agent is stopped or
        blocked (restart it / check its firewall). Not reachable => it's off or asleep. Stores a short reason per PC."""
        out = {}
        for pc, ip in pcs:
            if not pc or not ip:
                continue
            try:
                alive = core.ping(ip)
            except Exception:  # noqa: BLE001
                alive = False
            out[pc] = ("on the network but its agent isn't reporting (restart the agent / check its firewall)"
                       if alive else "off, asleep, or off the network")
        self._stale_reason = out
        try:
            self.q.put(("call", self._refresh_alerts))   # harmless nudge so the banner re-renders with reasons
        except Exception:  # noqa: BLE001
            pass

    def _livepcs_pick(self, _=None):
        # The below-the-list detail panel was removed (each PC opens in its own window now, Rakesh 12 Dec). This is
        # kept only so any older caller is harmless.
        if getattr(self, "livepcs_actions", None) is None or getattr(self, "livepcs_detail", None) is None:
            return
        tv = self.livepcs_tv
        sel = tv.selection()
        for w in self.livepcs_actions.winfo_children():
            w.destroy()
        d = self.livepcs_detail
        d.configure(state="normal")
        d.delete("1.0", "end")
        if not sel:
            d.configure(state="disabled")
            return
        r = self._livepcs_rows.get(sel[0])
        if not r:
            d.configure(state="disabled")
            return
        lines = ["%s  (%s)   agent %s   %s" % (r["pc"], r.get("ip", "?"), r.get("agent", "?"), r.get("os", "")),
                 "Last report: %s    Uptime: %s" % (r.get("last", "-") or "-", r.get("uptime", "-") or "-"), ""]
        # System info with TOTALS and USAGE, not just free % (Rakesh, 9 Dec).
        def _gb(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None
        sys_lines = []
        if r.get("model") or r.get("cpu_name"):
            sys_lines.append("System: %s   %s" % (r.get("model", ""), r.get("cpu_name", "")))
        rg, mu = _gb(r.get("ram_gb")), r.get("mem_used_pct")
        if rg:
            used = (" - %d%% used (%.1f of %.1f GB)" % (int(float(mu)), rg * float(mu) / 100, rg)) if str(mu).replace(".", "").isdigit() else ""
            sys_lines.append("RAM: %.1f GB total%s" % (rg, used))
        dg, df = _gb(r.get("disk_gb")), _gb(r.get("disk_free_gb"))
        if dg:
            if df is not None:
                sys_lines.append("Disk C:  %.0f GB total - %.0f GB used, %.0f GB free (%d%% free)"
                                 % (dg, dg - df, df, round(100 * df / dg) if dg else 0))
            else:
                sys_lines.append("Disk C:  %.0f GB total" % dg)
        if str(r.get("cpu", "")).replace(".", "").isdigit():
            sys_lines.append("CPU load now: %s%%" % r.get("cpu"))
        if r.get("os_version"):
            sys_lines.append("Windows: %s (%s)" % (r.get("os", ""), r.get("os_version", "")))
        if r.get("serial"):
            sys_lines.append("Serial: %s" % r.get("serial"))
        if sys_lines:
            lines += sys_lines + [""]
        if r.get("contained"):
            lines.append("** This PC is auto-contained (%s). Use the buttons below. **"
                         % ("internet blocked" if r["contained"] == "full" else "only the bad address blocked"))
            lines.append("")
        if r.get("findings"):
            lines.append("Issues on this PC and how to fix each one:")
            for x in r["findings"]:
                head = x.get("title") or x.get("item", "")
                lines.append("  [%s] %s - %s" % (x.get("sev", ""), head, x.get("detail", "")))
                if x.get("fix"):
                    lines.append("        Fix: %s" % x["fix"])
        else:
            lines.append("No warnings or critical findings. This PC looks healthy.")
        d.insert("1.0", "\n".join(lines))
        d.configure(state="disabled")
        pc = r["pc"]
        # Every per-PC button goes into the one scrollable action strip (self.livepcs_actions, inside the horizontal
        # canvas) in a SINGLE row, so none of them is ever pushed off the bottom and the row scrolls sideways if it
        # is wider than the pane (Rakesh, 11 Dec: options below the PC list were cut off with no scrolling). The
        # strip's own "Fix this PC:" label is drawn once above it, so it is not repeated here.
        a = self.livepcs_actions
        ttk.Button(a, text="Quick scan",
                   command=lambda p=pc: self._livepcs_scan_one(p, "quickscan")).pack(side="left", padx=(0, 4))
        ttk.Button(a, text="Full scan",
                   command=lambda p=pc: self._livepcs_scan_one(p, "fullscan")).pack(side="left", padx=(0, 10))
        for label, job in (("Free CPU/RAM", "fix-cpuram"), ("Free & check disk", "fix-disk"),
                           ("Fix slow/hang", "fix-slow"), ("Security", "fix-security"),
                           ("Blue-screen repair", "fix-crash")):
            ttk.Button(a, text=label,
                       command=lambda p=pc, j=job, l=label: self._livepcs_fix_one(p, j, l)).pack(side="left", padx=(0, 4))
        ttk.Button(a, text="Fix everything on this PC",
                   command=lambda p=pc: self._livepcs_fix_one(p, "fix-all", "Fix everything")).pack(side="left", padx=(8, 4))
        ttk.Button(a, text="History & usage",
                   command=lambda p=pc: self._livepcs_usage(p)).pack(side="left", padx=(0, 4))
        # Stop / resume monitoring on this PC (Rakesh, 11 Dec: stop the agent, one PC or all).
        if self._agent_paused(pc):
            ttk.Button(a, text="Resume monitoring",
                       command=lambda p=pc: self._livepcs_act("agent_power", p, on=False)).pack(side="left", padx=(8, 4))
        else:
            ttk.Button(a, text="Stop monitoring",
                       command=lambda p=pc: self._livepcs_act("agent_power", p, on=True)).pack(side="left", padx=(8, 4))
        # Remove a stale (renamed / reset / retired) PC from the list.
        if r.get("stale"):
            ttk.Button(a, text="Remove from list",
                       command=lambda p=pc: self._livepcs_forget(p)).pack(side="left", padx=(8, 4))
        if r.get("contained"):
            ttk.Button(a, text="Undo - full internet",
                       command=lambda p=pc: self._livepcs_act("uncontain", p)).pack(side="left", padx=(10, 4))
            ttk.Button(a, text="Limited - block only the bad address",
                       command=lambda p=pc: self._livepcs_act("contain_limited", p)).pack(side="left", padx=4)
            ttk.Button(a, text="Turn off auto-protect here",
                       command=lambda p=pc: self._livepcs_act("netshield_off", p)).pack(side="left", padx=4)

    # Map an issue's kind to the one fix command that resolves it, so each issue can carry its own single-fix
    # button in the per-PC window (Rakesh, 10 Dec: "single fix and all-fix at once, clickable").
    _ISSUE_FIX = {
        "slow_cpu": ("fix-cpuram", "Free CPU/RAM"), "slow_ram": ("fix-cpuram", "Free CPU/RAM"),
        "slow_disk": ("fix-disk", "Free & check disk"), "slow_startup": ("fix-slow", "Fix slow/hang"),
        "disk_space": ("fix-disk", "Free & check disk"), "disk_errors": ("fix-disk", "Free & check disk"),
        "filesystem": ("fix-disk", "Free & check disk"), "crashes": ("fix-crash", "Blue-screen repair"),
        "disk_smart": ("fix-disk", "Free & check disk"), "disk_health": ("fix-disk", "Free & check disk"),
        "chkdsk": ("fix-disk", "Free & check disk"),
        "rogue_program": ("fix-security", "Security clean"), "contained": ("fix-security", "Security clean"),
        "breach": ("fix-security", "Security clean"), "rogue": ("fix-security", "Security clean"),
        "malware": ("fix-security", "Security clean"), "fileless": ("fix-security", "Security clean"),
        "bad_parent": ("fix-security", "Security clean"), "beacon": ("fix-security", "Security clean"),
        "ransomware": ("fix-security", "Security clean"),
        "windows_update": ("fix-security", "Security clean"), "security": ("fix-security", "Security clean"),
        "driver": ("fix-slow", "Fix slow/hang"),
        "auto_removed": (None, None), "auto_care": (None, None), "ram_module": (None, None),
    }
    # Issues the agent can't "fix" with a one-shot command but that DO have real disk actions (a dying/erroring
    # disk): repair at next restart, and rescue the files off it now. Shown as their own buttons.
    _DISK_KINDS = {"disk_smart", "disk_errors", "filesystem", "disk_space", "disk_health"}

    def _alert_pc_repair(self, x, kind=None):
        """The one-press PC repair Troubleshoot offers for an alert, on the PC app and the phone: {'pc', 'job',
        'label'} or None. Looked up by explain()'s kind AND by the agent's own kind the text names (a full disk, a
        slow PC, file-system errors were filed as "pc_health" and got no fix - Rakesh, 14 Dec), only for a PC that
        reports when that list is known, and never 'ALL' - one alert's fix runs on that one PC."""
        try:
            if kind is None:
                kind = AL.explain(x.get("text", ""), x.get("sev", "warning"), self.lip, self.gw,
                                  self.net).get("kind", "")
            known = list((getattr(self, "_livepcs_rows", None) or {}).keys())
            return AL.pc_repair(x.get("text", ""), kind, self._ISSUE_FIX, x.get("pc", ""), known or None)
        except Exception:  # noqa: BLE001 - an odd alert just gets no button
            return None

    def alerts_quick_action(self, action, alerts):
        """One-click Delete / Quarantine / Whitelist from the Alerts list, per PC (Rakesh, 14 Dec: merge a PC's
        findings and act on all of them fast). 'alerts' is the real alerts behind the selected rows (a grouped PC
        row expands to all its members). Groups by PC, confirms, queues the right agent job once per PC, and
        resolves the handled alerts so the list clears."""
        from tkinter import messagebox
        import re as _re
        by_pc = {}
        for x in alerts:
            try:
                pc = AL.alert_pc(x.get("text") or "", x.get("pc") or "")
            except Exception:  # noqa: BLE001
                pc = ""
            by_pc.setdefault(pc or "", []).append(x)
        pcs = [p for p in by_pc if p]
        if not pcs:
            messagebox.showinfo(APP, "These alerts aren't tied to a specific PC, so Delete/Quarantine/Whitelist "
                                "don't apply. Use Troubleshoot instead.")
            return
        share = self._settings().get("endpoint_dir") or ""
        done = 0
        if action == "delete":
            # Split the selection: a signed business app (Office/OneDrive/WPS...) that the app judges a FALSE match
            # has nothing to remove - Security clean would do nothing and it would come straight back (Rakesh, 14 Dec:
            # "I cleaned all four but they're still here"). Clear those as false alarms; only queue a real clean for
            # findings the app judges genuine.
            import nd_pchealth as _PH
            false_ids, real_pcs = set(), {}
            for pc in pcs:
                for a in by_pc[pc]:
                    try:
                        r = AL.explain(a.get("text", ""), a.get("sev", "warning"), self.lip, self.gw, self.net)
                        v = _PH.judge_alert(r.get("kind", ""), a.get("ip", ""), a.get("text", ""),
                                            fleet=getattr(self, "_beacon_fleet", None)).get("verdict")
                    except Exception:  # noqa: BLE001
                        v = "check"
                    if v == "likely_false":
                        false_ids.add(a["id"])
                    else:
                        real_pcs.setdefault(pc, []).append(a)
            real = sorted(real_pcs)
            prompt = []
            if real:
                prompt.append("Clean %d PC(s): %s - the agent removes confirmed malware (undoable) and quarantines "
                              "anything suspicious." % (len(real), ", ".join(real)))
            if false_ids:
                prompt.append("%d finding(s) are signed business programs (Office, OneDrive, WPS and the like) that "
                              "only look suspicious - there's nothing to remove, so they'll just be cleared. Use "
                              "'Whitelist' if you don't want them flagged again." % len(false_ids))
            if not messagebox.askyesno(APP, "\n\n".join(prompt) + "\n\nGo ahead?"):
                return
            for pc in real:
                if self._livepcs_fix_one(pc, "fix-security", "Security clean"):
                    done += 1
                    self.alert_log.set_status({a["id"] for a in real_pcs[pc]}, "acknowledged")
            if false_ids:
                self.alert_log.set_status(false_ids, "acknowledged")
            self.alert_log.save()
            self._alerts_touched()
            messagebox.showinfo(APP, "Done. Cleaned %d PC(s); cleared %d false match(es). Real removals will show "
                                "in 'Deleted / quarantined' as the agents report." % (done, len(false_ids)))
        elif action == "quarantine":
            if not messagebox.askyesno(APP, "Quarantine %d PC(s) at the router now?\n\n%s\n\nThis cuts their internet "
                                       "(local network still works so you can clean them). Undo any time from "
                                       "Security. Continue?" % (len(pcs), ", ".join(pcs))):
                return
            for pc in pcs:
                self._livepcs_quarantine(pc)
                done += 1
            # quarantine is a containment action, not a fix - leave the alerts open until the PC is cleaned
        elif action == "whitelist":
            # Whitelist the specific program(s) named in the selected alerts, so no PC flags them again.
            import nd_threatbrain as TBRAIN
            sigs = set()
            for x in alerts:
                m = _re.search(r"([A-Za-z0-9_.\-]+\.exe)", x.get("text") or "")
                if m:
                    sigs.add(m.group(1).lower())
            if not sigs:
                messagebox.showinfo(APP, "Could not tell which program to whitelist from these alerts (no program "
                                    "name in them). Open one in Troubleshoot to mark it safe.")
                return
            if not messagebox.askyesno(APP, "Whitelist %d program(s) so they're never flagged again?\n\n%s\n\nOnly do "
                                       "this for programs you know are safe." % (len(sigs), ", ".join(sorted(sigs)))):
                return
            for sig in sigs:
                if TBRAIN.mark_safe(share, sig):
                    done += 1
            # clear every selected alert that names a whitelisted program
            ids = {a["id"] for a in alerts if any(s in (a.get("text") or "").lower() for s in sigs)}
            self.alert_log.set_status(ids, "acknowledged")
            self.alert_log.save()
            self._alerts_touched()
            messagebox.showinfo(APP, "Whitelisted %d program(s). The office brain is updated and every agent picks "
                                "it up, so they won't be flagged again." % done)

    def _troubleshoot_pc_repair(self, rep):
        """Troubleshoot's 'Fix on <PC>' button: queue that agent repair for that one PC (same path, warnings and
        feedback as Computers > 'Fix this now') and write it to the activity log."""
        if not self._livepcs_fix_one(rep["pc"], rep["job"], rep["label"]):
            return False
        try:
            self._log_event("info", "Troubleshoot: %s queued for %s" % (rep["label"], rep["pc"]), "Troubleshoot")
        except Exception:  # noqa: BLE001
            pass
        return True

    def _livepcs_right_click(self, e):
        """Right-click a PC row. For a renamed PC, offer the two choices (keep old tag details, or edit them).
        For any PC, offer Edit details... (Tag) so the user name/owner can be changed right from the list."""
        row = self.livepcs_tv.identify_row(e.y)
        if not row:
            return
        self.livepcs_tv.selection_set(row)
        pc = row
        rename = getattr(self, "_livepcs_renames_by_new", {}).get(str(pc).upper())
        menu = tk.Menu(self, tearoff=0)
        if rename:
            old, new = rename.get("old", ""), rename.get("new", pc)
            menu.add_command(label="This PC was renamed:  %s  →  %s" % (old, new), state="disabled")
            menu.add_separator()
            menu.add_command(label="Keep the old details, use the new name",
                             command=lambda m=rename: self._rename_keep(m))
            menu.add_command(label="Edit details (name, user, owner, dept)...",
                             command=lambda m=rename: self._rename_edit(m))
            menu.add_separator()
        # A stale PC can't report a new name, so renaming in Windows won't show here until it reports again. Make
        # the manual rename obvious and explain why (Rakesh, 15 Dec: renamed RAHUL-ACCOUNTS to RAHUL but it still
        # shows the old name because that PC has been stale for days).
        row_stale = (self._livepcs_rows or {}).get(pc) or {}
        tag_label = ("Rename / edit details here (this PC is stale - it can't report its new name)..."
                     if row_stale.get("stale") else "Edit details (Tag: name, user, owner, dept)...")
        # Fixer AI on just this PC (Rakesh, 17 Dec) - only when it's reporting; a stale/off PC can't be fixed from here.
        if not row_stale.get("stale"):
            menu.add_command(label="⚡  Fixer AI - fix this PC now (free CPU/RAM, disk, slow, security)",
                             command=lambda p=pc: self._livepcs_fix_one(p, "fix-all", "Fix everything"))
            menu.add_separator()
        menu.add_command(label="🖥  Remote desktop - connect to this PC now",
                         command=lambda p=pc: self.open_remote_desktop(p))
        menu.add_separator()
        menu.add_command(label=tag_label, command=lambda p=pc: self._livepcs_tag(p))
        menu.add_command(label="Check warranty online (copies serial)",
                         command=lambda p=pc: self._check_warranty(p))
        menu.add_command(label="See downloaded files (movies / big / risky)",
                         command=lambda p=pc: self._show_downloads(p))
        menu.add_separator()
        # Update THIS PC's agent automatically (direct push, else drop the setup into its Startup folder so it
        # installs itself at next login) - no command to run on the PC (Rakesh, 15 Dec: no manual cmds).
        # If the agent is stopped/stale, re-installing it also RESTARTS it (so usage + reports come back) - say so.
        row_now = (self._livepcs_rows or {}).get(pc) or {}
        upd_label = ("Fix / restart this PC's agent now (brings back usage & reports)"
                     if row_now.get("stale") else "Update this PC's agent now")
        menu.add_command(label=upd_label, command=lambda p=pc: self._update_pc_agent(p))
        menu.add_command(label="Open full details window", command=self._livepcs_open_window)
        try:
            menu.tk_popup(e.x_root, e.y_root)
        finally:
            menu.grab_release()

    def _update_pc_agent(self, pc):
        """Push the newest agent to ONE named PC over its admin share, retrying even if it was marked dead before
        (Rakesh, 15 Dec: update ANKIT / PJ directly). On success it clears that PC from the dead-share list so the
        fleet update stops skipping it. If the share truly can't be reached, it says so and falls back to queueing
        the LAN self-update + the one-time command."""
        from tkinter import messagebox
        creds = DP.admin_creds(self._settings().get("admin_logins") or [])
        if not creds:
            messagebox.showinfo(APP, "Add one admin login first: Setup > 'Deploy the PC agent' > type an admin user "
                                "and password > Save login. Then try again.")
            return
        row = (self._livepcs_rows or {}).get(pc) or {}
        ip = row.get("ip", "")
        if not ip:
            dev = next((d for d in (getattr(self, "devices", []) or [])
                        if str(d.get("name", "")).upper() == str(pc).upper()), None)
            ip = (dev or {}).get("ip", "")
        if not ip:
            messagebox.showinfo(APP, "%s has no IP on record right now - run a scan so it shows online, then try "
                                "again." % pc)
            return
        central = self._settings().get("endpoint_dir") or ""
        try:
            nd_agent.publish(central)      # make sure the newest agent is in the share for the self-update path too
        except Exception:  # noqa: BLE001
            pass
        import tempfile
        src = tempfile.mkdtemp(prefix="nd-agent-one-")
        try:
            for name, text in nd_agent.FILES.items():
                with open(os.path.join(src, name), "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not prepare the agent files: %s" % e)
            return
        user, pw = creds[0].get("user", ""), creds[0].get("pw", "")

        def work():
            return DP.deploy_one(ip, user, pw, central, src)

        def done(res):
            res = res or {}
            if res.get("ok"):
                dead = set(self._settings().get("deploy_dead_share_ips") or [])
                if ip in dead:
                    dead.discard(ip)
                    self._settings()["deploy_dead_share_ips"] = sorted(dead)
                    self._save_settings()
                messagebox.showinfo(APP, "Updated %s to agent %s. It self-updates by itself from now on."
                                    % (pc, nd_agent.AGENT_VERSION))
                self._livepcs_refresh()
            else:
                # Direct install refused (workgroup PC / remote UAC). Fall back AUTOMATICALLY to dropping the
                # one-file setup into this PC's Startup folder - that only needs WRITE access, not the UAC token,
                # so it reaches these PCs. It installs the current agent by itself at the PC's next login/reboot,
                # with no command to run on it (Rakesh, 15 Dec: "I don't need manual cmds more").
                try:
                    self.queue_agent_want(pc, "update-now")
                except Exception:  # noqa: BLE001
                    pass
                self._push_enabler_one(pc, ip, creds)

        self.var_status.set("Updating %s's agent..." % pc)
        self._run_bg(work, done=done, busy="Updating %s's agent... (you can keep using the app)" % pc)

    def _push_enabler_one(self, pc, ip, creds):
        """Drop the one-file setup into ONE PC's Startup folder so it installs the agent by itself at next login
        (no command on that PC). Used as the automatic fallback when a direct push can't install."""
        from tkinter import messagebox
        central = self._settings().get("endpoint_dir") or ""
        try:
            enabler = DP.single_file_enabler(central, nd_agent.FILES["networkdoctor-agent.ps1"],
                                             nd_agent.FILES.get("fix-launch.cmd", ""), self._agent_secret(),
                                             *self._agent_report_route(), agent_version=nd_agent.AGENT_VERSION)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not build the setup for %s: %s" % (pc, e))
            return

        def work():
            return DP.push_enabler_to_startup([{"ip": ip, "name": pc}], creds, enabler)

        def done(results):
            r = (results or [{}])[0]
            if r.get("ok"):
                messagebox.showinfo(APP, "%s can't take a direct update (workgroup PC), so the setup was placed in "
                                    "its Startup folder. It installs and STARTS agent %s by itself at its next login "
                                    "or reboot - nothing to run on that PC. After that it self-updates and reports "
                                    "usage again.\n\nThis PC stays logged in, so to bring it back now just ask the "
                                    "user to restart it (or sign out and back in) once - then it starts reporting "
                                    "within ~2 minutes." % (pc, nd_agent.AGENT_VERSION))
            else:
                messagebox.showwarning(APP, "%s could not be updated remotely: %s\n\nThis PC has Windows File & "
                                       "Printer Sharing fully off, so nothing can reach it over the network. It will "
                                       "self-update once it is on a newer agent; until then it needs the one-time "
                                       "setup copied to it by USB or AnyDesk once." % (pc, r.get("detail", "no access")))
            self._livepcs_refresh()
        self.var_status.set("Placing setup in %s's Startup folder..." % pc)
        self._run_bg(work, done=done, busy="Setting up %s to update itself... (you can keep using the app)" % pc)

    def _push_enabler_many(self, targets, creds):
        """Fleet version of _push_enabler_one: drop the one-file setup into every given PC's Startup folder so each
        installs the agent by itself at next login. Quiet (no per-PC dialog) - used as the automatic fallback in
        the fleet update. Runs off the UI thread."""
        if not targets or not creds:
            return
        central = self._settings().get("endpoint_dir") or ""
        try:
            enabler = DP.single_file_enabler(central, nd_agent.FILES["networkdoctor-agent.ps1"],
                                             nd_agent.FILES.get("fix-launch.cmd", ""), self._agent_secret(),
                                             *self._agent_report_route(), agent_version=nd_agent.AGENT_VERSION)
        except Exception:  # noqa: BLE001
            return

        def work():
            res = DP.push_enabler_to_startup(targets, creds, enabler)
            okn = sum(1 for r in res if r.get("ok"))
            self._log_event("info", "Queued one-time setup in Startup for %d of %d old PC(s); they install at next "
                            "login." % (okn, len(res)), "Agent")
            return None
        self._run_bg(work, busy="Setting up old PCs to update themselves at next login...")

    def _rename_keep(self, rename):
        """Apply a pending rename keeping all old tag details (owner/dept/serial...)."""
        mid = None
        for k, info in (self.db.get("pc_renames") or {}).items():
            if info is rename or (info.get("new") == rename.get("new") and info.get("old") == rename.get("old")):
                mid = k
                break
        if not mid:
            return
        new = T.apply_pc_rename(self.db, mid, keep_details=True)
        core.save_db(self.db)
        self.after_tags_changed()
        self._livepcs_refresh()
        self.var_status.set("Renamed to %s - kept all its details." % new)

    def _rename_edit(self, rename):
        """Apply the new name (keeping details) then open the Tag dialog so the user can change name/user/owner."""
        self._rename_keep(rename)
        pc = rename.get("new", "")
        self.after(150, lambda: self._livepcs_tag(pc))

    def _livepcs_tag(self, pc):
        """Open the Tag dialog for a PC by name - edits name, user, owner, dept directly from the Computers list."""
        mac = ""
        row = (self.db.get("labels") or {})
        # find a MAC whose tag name matches this PC (labels maps mac->name)
        for m, nm in row.items():
            if str(nm).upper() == str(pc).upper():
                mac = m
                break
        if not mac:
            # fall back to the PC's reported adapter MAC from its last report
            rep = (self.db.get("pc_reports") or {}).get(pc) or {}
            macs = rep.get("macs") or []
            mac = macs[0] if macs else ""
        if not mac:
            from tkinter import messagebox
            messagebox.showinfo(APP, "No network card is on record for %s yet - open its full window once so it "
                                "reports, then you can edit its details." % pc)
            return
        dev = {"mac": mac, "name": pc, "ip": ((self.db.get("pc_reports") or {}).get(pc) or {}).get("ip", ""),
               "tag": dict((self.db.get("tags") or {}).get(mac, {}))}
        nd_tabs.TagDialog(self, [dev])

    def _dpdp_verdict_for(self, pc):
        """The one-word DPDP verdict (OK / FIX / UPGRADE / REPLACE) for a PC, for the Computers list. Blank if the
        PC hasn't reported enough yet (old agent)."""
        rep = (self.db.get("pc_reports") or {}).get(pc) or {}
        hw = rep.get("hw") if isinstance(rep.get("hw"), dict) else {}
        if not hw:
            return "-"
        try:
            import nd_dpdp
            return nd_dpdp.assess(hw).get("verdict", "-")
        except Exception:  # noqa: BLE001
            return "-"

    def _pc_hw_field(self, pc, field):
        """One hardware field (serial, maker...) for a PC from its latest report."""
        rep = (self.db.get("pc_reports") or {}).get(pc) or {}
        hw = rep.get("hw") if isinstance(rep.get("hw"), dict) else {}
        if hw.get(field):
            return str(hw.get(field))
        # fall back to the live row (has maker/serial too)
        r = (self._livepcs_rows or {}).get(pc) or {}
        return str(r.get(field, "") or "")

    def _check_warranty(self, pc):
        """Copy the PC's serial to the clipboard and open its manufacturer's warranty-check page (serial pre-filled
        where the maker supports it), so IT can read the warranty start/end and then tag them (Rakesh, 15 Dec)."""
        from tkinter import messagebox
        serial = self._pc_hw_field(pc, "serial")
        maker = self._pc_hw_field(pc, "maker")
        if not serial:
            messagebox.showinfo(APP, "%s hasn't reported a serial number yet (open it once so its agent reports, "
                                "then try again). You can still set the warranty dates by hand with 'Set warranty "
                                "dates'." % pc)
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(serial)
        except Exception:  # noqa: BLE001
            pass
        import webbrowser
        webbrowser.open(warranty_url(maker, serial))
        self.var_status.set("Opened the %s warranty page - serial %s copied, paste it if the page asks."
                            % (maker or "manufacturer", serial))

    def _pc_downloads(self, pc):
        """The recent-downloads list the agent reported for this PC (newest first). Empty if its agent is old
        (pre-2.9.25) or nobody downloaded anything in the last 30 days."""
        rep = (self.db.get("pc_reports") or {}).get(pc) or {}
        hw = rep.get("hw") if isinstance(rep.get("hw"), dict) else {}
        dl = hw.get("downloads")
        return dl if isinstance(dl, list) else []

    def _show_downloads(self, pc):
        """Show every file downloaded on this PC in the last 30 days - user, name, category (video/audio/
        archive/installer/document/other), size and when - so IT can spot movies or big/risky files (Rakesh,
        15 Dec). Names and sizes only; never file contents. Includes an Excel export."""
        from tkinter import messagebox
        rows = self._pc_downloads(pc)
        if not rows:
            rep = (self.db.get("pc_reports") or {}).get(pc) or {}
            has_rep = bool(rep)
            if has_rep and "downloads" not in (rep.get("hw") or {}):
                messagebox.showinfo(APP, "%s is still on an older agent that doesn't report downloads yet. It will "
                                    "self-update within a few minutes (or right-click > 'Update this PC's agent "
                                    "now'); then open this again." % pc)
            else:
                messagebox.showinfo(APP, "No downloads in the last 30 days on %s - nothing in anyone's Downloads "
                                    "folder, or the PC hasn't reported since its agent updated." % pc)
            return
        win = tk.Toplevel(self)
        win.title("Downloads on %s - last 30 days" % pc)
        win.configure(bg=nd_theme.TH.BG)
        win.minsize(760, 420)
        top = tk.Frame(win, bg=nd_theme.TH.BG); top.pack(fill="x", padx=12, pady=(10, 4))
        vids = sum(1 for r in rows if r.get("cat") == "video")
        tk.Label(top, bg=nd_theme.TH.BG, fg=nd_theme.TH.FG, font=("Segoe UI", 11, "bold"),
                 text="%d downloaded file%s  -  %d video%s"
                      % (len(rows), "" if len(rows) == 1 else "s", vids, "" if vids == 1 else "s")).pack(side="left")
        cols = ("when", "user", "cat", "mb", "name")
        heads = {"when": "When", "user": "User", "cat": "Type", "mb": "Size MB", "name": "File name"}
        wrap = tk.Frame(win, bg=nd_theme.TH.BG); wrap.pack(fill="both", expand=True, padx=12, pady=6)
        tv = ttk.Treeview(wrap, columns=cols, show="headings", height=16)
        for c in cols:
            tv.heading(c, text=heads[c])
            tv.column(c, width={"when": 130, "user": 110, "cat": 80, "mb": 80, "name": 360}.get(c, 120),
                      anchor=("e" if c == "mb" else "w"))
        tv.tag_configure("video", foreground="#c0392b")      # movies stand out
        tv.tag_configure("installer", foreground="#b9770e")
        tv.tag_configure("archive", foreground="#b9770e")
        for r in rows:
            cat = str(r.get("cat", ""))
            tv.insert("", "end", values=(r.get("when", ""), r.get("user", ""), cat, r.get("mb", ""),
                                         r.get("name", "")), tags=(cat,))
        sb = ttk.Scrollbar(wrap, orient="vertical", command=tv.yview); tv.configure(yscrollcommand=sb.set)
        tv.pack(side="left", fill="both", expand=True); sb.pack(side="right", fill="y")
        bar = nd_tabs.ButtonBar(win, pad=3, pady=(4, 10))
        bar.pack(fill="x", padx=12)
        bar.add("Export to Excel", lambda: self._export_downloads(pc, rows))
        bar.add("Close", win.destroy)

    def _export_downloads(self, pc, rows):
        from tkinter import messagebox
        import os, nd_xlsx
        path = os.path.join(os.path.expanduser("~"), "Downloads", "downloads-%s.xlsx" % pc)
        header = ["When", "User", "Type", "Size MB", "File name"]
        data = [[r.get("when", ""), r.get("user", ""), r.get("cat", ""), r.get("mb", ""), r.get("name", "")]
                for r in rows]

        def work():
            nd_xlsx.write(path, header, data, widths=[18, 16, 12, 10, 50], sheet="Downloads")
            return path

        def done(p):
            messagebox.showinfo(APP, "Saved %d rows to %s" % (len(rows), p))
        self._run_bg(work, done=done, busy="Saving downloads list...")

    def _copy_serial(self, pc):
        from tkinter import messagebox
        serial = self._pc_hw_field(pc, "serial")
        if not serial:
            messagebox.showinfo(APP, "%s hasn't reported a serial number yet." % pc)
            return
        try:
            self.clipboard_clear()
            self.clipboard_append(serial)
            self.var_status.set("Copied serial %s for %s" % (serial, pc))
        except Exception:  # noqa: BLE001
            pass

    def _livepcs_open_window_for(self, pc):
        """Open a PC's full-details window by NAME (used by the Compliance list's double-click)."""
        if pc:
            self._livepcs_open_window(pc_name=pc)

    def _livepcs_open_window(self, _=None, pc_name=None):
        """Double-click a PC -> a dedicated window with EVERYTHING about it in one place: full details, every issue
        with its own single-fix button, all-at-once fix buttons, scans and history (Rakesh, 10 Dec). pc_name opens a
        named PC directly (from the Compliance list); otherwise the Computers-tree selection is used."""
        if pc_name:
            pc = pc_name
        else:
            sel = self.livepcs_tv.selection()
            if not sel:
                return
            r = self._livepcs_rows.get(sel[0])
            if not r:
                return
            pc = r["pc"]
        # If this PC's window is already open, just raise it - don't spawn a second one (single-click can fire more
        # than once, Rakesh 12 Dec: click opens the PC in a window).
        self._pcwin = getattr(self, "_pcwin", {})
        existing = self._pcwin.get(pc)
        if existing is not None:
            try:
                if existing.winfo_exists():
                    existing.deiconify(); existing.lift(); existing.focus_set()
                    return
            except Exception:  # noqa: BLE001
                pass
        win = tk.Toplevel(self)
        win.title("%s - full details, issues & fixes" % pc)
        # Open large (most of the screen) and let it be resized/maximised so nothing is cut off (Rakesh, 10 Dec).
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            win.geometry("%dx%d+%d+%d" % (min(1200, sw - 80), min(820, sh - 120), 40, 30))
            win.minsize(760, 480)
        except Exception:  # noqa: BLE001
            win.geometry("1100x800")
        try:
            win.configure(background="#ffffff")
            # a Maximize/Full-screen toggle (F11 or the button), and Esc to restore
            def _toggle_full(_=None):
                try:
                    win.state("zoomed" if win.state() != "zoomed" else "normal")
                except Exception:  # noqa: BLE001
                    win.attributes("-fullscreen", not win.attributes("-fullscreen"))
            win.bind("<F11>", _toggle_full)
            win.bind("<Escape>", lambda _=None: win.state("normal"))
            tk.Button(win, text="⤢ Full screen (F11)", command=_toggle_full, relief="groove",
                      bg="#e2e8f0", bd=1).pack(anchor="ne", padx=6, pady=4)
        except Exception:  # noqa: BLE001
            pass
        self._pcwin = getattr(self, "_pcwin", {})
        self._pcwin[pc] = win
        out = nd_tabs.scroll_area(win)
        self._pcwin_sig = getattr(self, "_pcwin_sig", {})
        self._pcwin_sig[pc] = self._livepcs_fill_window(out, pc)
        # Live refresh, but ONLY rebuild when the PC's data actually changed - otherwise rebuilding every tick made
        # the window flicker and lose scroll position (Rakesh, 10 Dec). A static window now never flickers.
        def tick():
            if not win.winfo_exists():
                self._pcwin.pop(pc, None)
                self._pcwin_sig.pop(pc, None)
                return
            try:
                row = next((x for x in getattr(self, "_livepcs_last", []) if x.get("pc") == pc), None)
                sig = self._pc_signature(row) if row else None
                if sig is not None and sig != self._pcwin_sig.get(pc):
                    for w in out.winfo_children():
                        w.destroy()
                    self._pcwin_sig[pc] = self._livepcs_fill_window(out, pc)
            except Exception:  # noqa: BLE001
                pass
            win.after(6000, tick)
        win.after(6000, tick)

    def _pc_signature(self, r):
        """A small fingerprint of what the window shows for a PC, so we only rebuild when something changed."""
        if not r:
            return None
        return (r.get("fresh"), r.get("agent"), r.get("worst"), r.get("contained"), r.get("cpu"),
                r.get("mem_used_pct"), r.get("disk_free_gb"),
                tuple((f.get("sev"), f.get("item"), f.get("detail")) for f in (r.get("findings") or [])))

    def _livepcs_fill_window(self, out, pc):
        """Build the per-PC window body for `pc` from the latest Live PCs read. Called on open and on each refresh."""
        row = next((x for x in getattr(self, "_livepcs_last", []) if x.get("pc") == pc), None)
        if row is None:
            try:
                row = next((x for x in EP.live_pcs(EP.reports_dir(self._settings().get("endpoint_dir") or ""))
                            if x.get("pc") == pc), None)
            except Exception:  # noqa: BLE001
                row = None
        r = row or {"pc": pc}

        def _gb(v):
            try:
                return float(v)
            except (TypeError, ValueError):
                return None

        # ---- Header: stat tiles (glanceable) + one details line ----
        hdr = nd_tabs.section_card(out, "%s   (%s)" % (pc, r.get("ip", "?")), "#0f766e")
        rg, mu = _gb(r.get("ram_gb")), r.get("mem_used_pct")
        dg, df = _gb(r.get("disk_gb")), _gb(r.get("disk_free_gb"))
        na, nc = r.get("nalerts", 0), r.get("ncrit", 0)

        def _num(v):
            return str(v) if str(v).replace(".", "").isdigit() else None
        OK, WARN, BAD, BLU = "#059669", "#b45309", "#b42318", "#0f766e"
        cpu_v = _num(r.get("cpu"))
        ram_v = _num(r.get("ram"))
        dsk_v = _num(r.get("disk"))
        tiles = [
            ("CPU load", (cpu_v + "%") if cpu_v else "-", r.get("cpu_name", "")[:22],
             BAD if cpu_v and int(float(cpu_v)) >= 85 else BLU),
            ("RAM free", (ram_v + "%") if ram_v else "-",
             ("%.0f GB total" % rg) if rg else "", BAD if ram_v and int(float(ram_v)) <= 10 else OK),
            ("Disk free", (dsk_v + "%") if dsk_v else "-",
             ("%.0f of %.0f GB" % (df, dg)) if (dg and df is not None) else (("%.0f GB" % dg) if dg else ""),
             BAD if dsk_v and int(float(dsk_v)) <= 10 else OK),
            ("Disk health", r.get("disk_status") or "-", "",
             BAD if r.get("disk_status") == "Replace" else WARN if r.get("disk_status") == "Watch" else OK),
            ("Alerts", ("%d" % na) if na else "0", ("%d critical" % nc) if nc else "none need you",
             BAD if nc else (WARN if na else OK)),
            ("Agent", r.get("agent", "?") or "?", ("stale" if r.get("stale") else r.get("fresh", "")),
             WARN if (r.get("agent_old") or r.get("stale")) else OK),
        ]
        nd_tabs.stat_tiles(hdr, tiles)
        line = []
        if r.get("model"):
            line.append(r.get("model"))
        if r.get("os_version"):
            line.append("Windows %s" % r.get("os_version"))
        line.append("Uptime: %s" % (r.get("uptime", "-") or "-"))
        line.append("Last report: %s" % (r.get("last", "-") or "-"))
        if r.get("serial"):
            line.append("Serial: %s" % r.get("serial"))
        if r.get("eth"):
            line.append("Ethernet: %s" % r.get("eth"))
        ttk.Label(hdr, text="   ·   ".join(str(x) for x in line), justify="left",
                  foreground="#64748b").pack(anchor="w", pady=(4, 0))

        # ---- Warranty: open the maker's warranty page (serial copied) + set/edit the dates (Rakesh, 15 Dec) ----
        wtag = (self.db.get("tags") or {}).get(
            next((m for m, nm in (self.db.get("labels") or {}).items() if str(nm).upper() == str(pc).upper()), ""), {})
        wstart, wend = wtag.get("purchase_date", ""), wtag.get("warranty_until", "")
        wrow = ttk.Frame(hdr)
        wrow.pack(anchor="w", pady=(6, 0))
        wtxt = ("Warranty: %s to %s" % (wstart or "?", wend or "?")) if (wstart or wend) else "Warranty: not set yet"
        ttk.Label(wrow, text=wtxt, foreground="#0f766e").pack(side="left", padx=(0, 10))
        if r.get("serial"):
            ttk.Button(wrow, text="Check warranty online", command=lambda p=pc: self._check_warranty(p)).pack(side="left", padx=3)
            ttk.Button(wrow, text="Copy serial", command=lambda p=pc: self._copy_serial(p)).pack(side="left", padx=3)
        ttk.Button(wrow, text="Set warranty dates...", command=lambda p=pc: self._livepcs_tag(p)).pack(side="left", padx=3)

        # ---- DPDP / Windows 11 readiness: the SAME verdict the Computers list shows (OK/FIX/UPGRADE/REPLACE), with
        # the REASONS behind it, right on the PC's own page (Rakesh, 15 Dec: list says REPLACE but the PC page gave
        # no detail). Explains WHY - e.g. a 7th-gen CPU can't run Windows 11.
        try:
            import nd_dpdp
            hw_full = ((self.db.get("pc_reports") or {}).get(pc) or {}).get("hw") or {}
            if hw_full:
                a = nd_dpdp.assess(hw_full)
                vcolor = {"OK": "#047857", "FIX": "#b45309", "UPGRADE": "#9a3412", "REPLACE": "#b42318"}
                vword = {"OK": "OK - compliant", "FIX": "FIX - turn on safeguards",
                         "UPGRADE": "UPGRADE - to Windows 11 (keep the PC)",
                         "REPLACE": "REPLACE - cannot run Windows 11"}
                dc = nd_tabs.section_card(out, "DPDP & Windows 11 readiness", vcolor.get(a["verdict"], "#475569"))
                tk.Label(dc, text=vword.get(a["verdict"], a["verdict"]), bg=nd_theme.CARD,
                         fg=vcolor.get(a["verdict"], "#111827"), font=(nd_theme.FAMILY, 11, "bold"),
                         anchor="w").pack(anchor="w")
                c = a["checks"]

                def _mk(v):
                    return {"pass": "yes", "fail": "NO", "unknown": "not reported"}.get(v, str(v))
                checkline = ("Windows: %s   ·   Win11 CPU: %s   ·   DDR4/DDR5: %s   ·   RAM 16GB+: %s   ·   SSD: %s"
                             "   ·   TPM 2.0: %s   ·   Secure Boot: %s"
                             % (a.get("os_text", "?"), _mk(c.get("cpu_win11", "unknown")),
                                _mk(c.get("ddr4_plus", "unknown")), _mk(c.get("ram_ok", "unknown")),
                                _mk(c.get("ssd_ok", "unknown")), _mk(c.get("tpm", "unknown")),
                                _mk(c.get("secure_boot", "unknown"))))
                tk.Label(dc, text=checkline, bg=nd_theme.CARD, fg="#475467", anchor="w",
                         wraplength=1050, justify="left").pack(anchor="w", pady=(4, 0))
                if a.get("cpu_win11_text"):
                    tk.Label(dc, text="CPU: " + a["cpu_win11_text"], bg=nd_theme.CARD, fg="#475467",
                             anchor="w").pack(anchor="w")
                for fx in a.get("fixes", []):
                    tk.Label(dc, text="• " + fx, bg=nd_theme.CARD, fg="#111827", anchor="w",
                             wraplength=1050, justify="left").pack(anchor="w")
                tk.Label(dc, text="Checks the PC reports; '?' means an older agent hasn't sent that detail yet. "
                         "Internal aid, not legal advice.", bg=nd_theme.CARD, fg="#98a2b3", anchor="w",
                         wraplength=1050, justify="left").pack(anchor="w", pady=(4, 0))
        except Exception:  # noqa: BLE001 - the DPDP card must never break the whole PC window
            pass

        # ---- Last scan result (Rakesh, 12 Dec: show whether a scan ran and what it found/fixed) ----
        try:
            scan = EP.last_scan(EP.default_dirs(self._settings().get("endpoint_dir") or ""), pc)
        except Exception:  # noqa: BLE001
            scan = {}
        if scan:
            sc = nd_tabs.section_card(out, "Last scan", "#475569")
            head = "%s on %s" % (scan.get("kind", "Scan"), scan.get("when", ""))
            if scan.get("status"):
                head += "  -  " + scan["status"]
            ttk.Label(sc, text=head, justify="left", foreground="#334155").pack(anchor="w")
            if scan.get("fixed"):
                ttk.Label(sc, text="Cleaned (%d): %s" % (len(scan["fixed"]), "; ".join(scan["fixed"])),
                          justify="left", foreground="#047857", wraplength=820).pack(anchor="w", pady=(2, 0))
            if scan.get("found"):
                ttk.Label(sc, text="Found, needs you (%d): %s" % (len(scan["found"]), "; ".join(scan["found"])),
                          justify="left", foreground="#b42318", wraplength=820).pack(anchor="w", pady=(2, 0))
            if not scan.get("fixed") and not scan.get("found"):
                ttk.Label(sc, text="Nothing harmful found.", foreground="#047857").pack(anchor="w", pady=(2, 0))
        else:
            sc = nd_tabs.section_card(out, "Last scan", "#475569")
            ttk.Label(sc, text="No scan has run on this PC yet (or its results haven't arrived). Use Quick scan or "
                              "Deep scan below; results appear here once the agent reports.",
                      foreground="#64748b", wraplength=820, justify="left").pack(anchor="w")

        # ---- Each issue with its own single fix button ----
        issues = r.get("findings") or []
        if r.get("contained"):
            ic = nd_tabs.section_card(out, "Security: this PC is auto-contained", "#b91c1c")
            ttk.Label(ic, text=("Internet blocked" if r["contained"] == "full" else "Only the bad address is blocked")
                      + " - use the buttons to change it.", foreground="#334155").pack(anchor="w")
            bb = ttk.Frame(ic); bb.pack(anchor="w", pady=(4, 0))
            ttk.Button(bb, text="Undo - full internet", command=lambda p=pc: self._livepcs_act("uncontain", p)).pack(side="left", padx=(0, 6))
            ttk.Button(bb, text="Limited - block only bad address", command=lambda p=pc: self._livepcs_act("contain_limited", p)).pack(side="left", padx=6)
            ttk.Button(bb, text="Turn off auto-protect here", command=lambda p=pc: self._livepcs_act("netshield_off", p)).pack(side="left", padx=6)

        # Split the findings so nothing is shown twice (Rakesh, 12 Dec: sections repeat themselves). Security
        # findings (breach/rogue/beacon/fileless) go ONLY in the Security section below; everything else (disk,
        # slow, memory...) goes here. And a likely-false / note-level finding (the environmental phone-home) is
        # NOT a problem to fix - it is folded into a single quiet summary line instead of filling the list.
        BREACH = {"rogue_program", "contained", "breach", "rogue", "malware", "fileless", "bad_parent", "beacon",
                  "ransomware"}

        def _is_noise(x):
            return (x.get("verdict") == "likely_false") or (x.get("sev") or "").lower() == "note"
        real_issues = [x for x in issues if not _is_noise(x)]
        noise = [x for x in issues if _is_noise(x)]
        non_security = [x for x in real_issues if (x.get("kind") or "").lower() not in BREACH]

        ic = nd_tabs.section_card(out, "Issues on this PC (%d) - fix each one, or all at once" % len(non_security),
                                  "#c2410c" if non_security else "#059669")
        if noise:
            ttk.Label(ic, text="(%d routine note(s) hidden - normal background traffic / known-safe, nothing to do)"
                      % len(noise), foreground="#94a3b8").pack(anchor="w", pady=(0, 2))
        if not non_security:
            ttk.Label(ic, text="No warnings or critical issues. This PC looks healthy.",
                      foreground="#059669").pack(anchor="w")
        else:
            for x in non_security:
                box = ttk.Frame(ic); box.pack(fill="x", pady=3)
                sev = (x.get("sev") or "").upper()
                head = x.get("title") or x.get("item", "")
                col = "#b91c1c" if sev == "CRITICAL" else "#b45309"
                ttk.Label(box, text="[%s] %s" % (sev, head), foreground=col,
                          font=("Segoe UI", 10, "bold")).pack(anchor="w")
                # The app's own verdict: is this genuine or a likely false alarm, and why (Rakesh, 10 Dec).
                verdict = (x.get("verdict") or "")
                if verdict:
                    vlabel = {"genuine": "✔ GENUINE problem", "likely_false": "⚠ Likely FALSE alarm",
                              "check": "• Worth checking"}.get(verdict, "")
                    vcol = {"genuine": "#b91c1c", "likely_false": "#64748b", "check": "#b45309"}.get(verdict, "#334155")
                    if vlabel:
                        ttk.Label(box, text="%s - %s" % (vlabel, x.get("verdict_reason", "")), foreground=vcol,
                                  wraplength=760, justify="left").pack(anchor="w", padx=(12, 0))
                if x.get("detail"):
                    ttk.Label(box, text=x["detail"], foreground="#334155", wraplength=760, justify="left").pack(anchor="w", padx=(12, 0))
                if x.get("fix"):
                    ttk.Label(box, text="Fix: " + x["fix"], foreground="#0f766e", wraplength=760, justify="left").pack(anchor="w", padx=(12, 0))
                kind = (x.get("kind") or "").lower()
                job, jlabel = self._ISSUE_FIX.get(kind, (None, None))
                br = ttk.Frame(box); br.pack(anchor="w", padx=(12, 0), pady=(2, 0))
                if job:
                    ttk.Button(br, text="Fix this now (%s)" % jlabel,
                               command=lambda p=pc, j=job, l=head: self._livepcs_fix_one(p, j, l)).pack(side="left", padx=(0, 4))
                if kind in self._DISK_KINDS:
                    # a failing/erroring disk: can't be "fixed" in software, but these ARE the real actions
                    ttk.Button(br, text="Repair disk at next restart",
                               command=lambda p=pc: self._livepcs_disk_job(p, "chkdsk")).pack(side="left", padx=(0, 4))
                    ttk.Button(br, text="Rescue data off it now",
                               command=lambda p=pc: self._livepcs_disk_job(p, "evacuate")).pack(side="left", padx=(0, 4))
                if kind == "ram_errors":
                    ttk.Button(br, text="Test memory at next restart",
                               command=lambda p=pc: self._livepcs_disk_job(p, "ramtest")).pack(side="left", padx=(0, 4))
                if not job and kind not in self._DISK_KINDS and kind != "ram_errors":
                    # every remaining issue still gets an action, so no issue is a dead end (Rakesh, 10 Dec)
                    ttk.Button(br, text="Fix everything on this PC",
                               command=lambda p=pc: self._livepcs_fix_one(p, "fix-all", "Fix everything")).pack(side="left", padx=(0, 4))

        # ---- Security & breach ---- (only REAL security findings; the environmental phone-home notes are folded
        # into the quiet summary above, not repeated here - Rakesh, 12 Dec)
        breaches = [x for x in real_issues if (x.get("kind") or "").lower() in BREACH]
        title = ("Security - BREACH on this PC (%d)" % len(breaches)) if breaches else "Security & breach check"
        sc = nd_tabs.section_card(out, title, "#b91c1c" if breaches else "#0f766e")
        if breaches:
            for x in breaches:
                v = x.get("verdict") or ""
                tag = {"genuine": "  [GENUINE - act now]", "check": "  [worth checking]"}.get(v, "")
                ttk.Label(sc, text="⚠ %s - %s%s" % (x.get("title") or x.get("item", ""), x.get("detail", ""), tag),
                          foreground="#b91c1c", wraplength=760, justify="left").pack(anchor="w")
        else:
            ttk.Label(sc, text="No active breach detected on this PC. The agent watches for rogue/adware programs "
                      "and outside connections and reports any here. Use the buttons to inspect or protect this PC.",
                      foreground="#334155", wraplength=760, justify="left").pack(anchor="w")
        sb = ttk.Frame(sc); sb.pack(anchor="w", pady=(4, 0))
        ttk.Button(sb, text="See what it's calling (connections)",
                   command=lambda p=pc: self._livepcs_breach_conns(p)).pack(side="left", padx=(0, 6))
        ttk.Button(sb, text="Full history & usage",
                   command=lambda p=pc: self._livepcs_usage(p)).pack(side="left", padx=(0, 6))
        ttk.Button(sb, text="Clean security threats now",
                   command=lambda p=pc: self._livepcs_fix_one(p, "fix-security", "Security clean")).pack(side="left", padx=(0, 6))
        # Undo: put back the last removed item if a clean broke something a user needs (Rakesh, 10 Dec).
        ttk.Button(sb, text="↶ Undo last clean on this PC",
                   command=lambda p=pc: self._livepcs_undo_clean(p)).pack(side="left", padx=(0, 6))
        if r.get("contained"):
            ttk.Button(sb, text="Undo - restore internet",
                       command=lambda p=pc: self._livepcs_act("uncontain", p)).pack(side="left", padx=(0, 6))
            ttk.Button(sb, text="Limited - block only bad address",
                       command=lambda p=pc: self._livepcs_act("contain_limited", p)).pack(side="left", padx=(0, 6))
            ttk.Button(sb, text="Turn off auto-protect",
                       command=lambda p=pc: self._livepcs_act("netshield_off", p)).pack(side="left", padx=(0, 6))
        else:
            ttk.Button(sb, text="Quarantine this PC now (block internet)",
                       command=lambda p=pc: self._livepcs_quarantine(p)).pack(side="left", padx=(0, 6))
            ttk.Button(sb, text="Arm auto-protect (auto-block a breach)",
                       command=lambda p=pc: self._livepcs_act("netshield_on", p)).pack(side="left", padx=(0, 6))

        # ---- Usage (today) + screenshots, as a card with charts ----
        self._pcwin_usage_card(out, pc)

        # ---- Fixes, CATEGORISED so each is easy to find and click (Rakesh, 12 Dec) ----
        fx = nd_tabs.section_card(out, "Fix / scan this PC", "#334155")
        top = ttk.Frame(fx); top.pack(anchor="w", pady=(0, 6))
        ttk.Button(top, text="Fix EVERYTHING on this PC", style="Big.TButton",
                   command=lambda p=pc: self._livepcs_fix_one(p, "fix-all", "Fix everything")).pack(side="left")

        def _group(title, items):
            g = ttk.Frame(fx); g.pack(anchor="w", fill="x", pady=(2, 2))
            ttk.Label(g, text=title, width=12, foreground="#64748b",
                      font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 8))
            for label, job in items:
                ttk.Button(g, text=label,
                           command=lambda p=pc, j=job, l=label: self._livepcs_fix_one(p, j, l)).pack(side="left", padx=(0, 4))

        _group("Performance", (("Free CPU/RAM", "fix-cpuram"), ("Fix slow/hang", "fix-slow"),
                               ("Blue-screen repair", "fix-crash")))
        _group("Disk", (("Free & check disk", "fix-disk"),))
        _group("Security", (("Clean threats", "fix-security"), ("Undo security", "undo-security")))
        _group("Downloads", (("Approve flagged downloads", "approve-downloads"),
                             ("Remove flagged downloads", "remove-downloads")))
        sg = ttk.Frame(fx); sg.pack(anchor="w", fill="x", pady=(2, 2))
        ttk.Label(sg, text="Scan", width=12, foreground="#64748b",
                  font=("Segoe UI", 9, "bold")).pack(side="left", padx=(0, 8))
        ttk.Button(sg, text="Quick scan", command=lambda p=pc: self._livepcs_scan_one(p, "quickscan")).pack(side="left", padx=(0, 4))
        ttk.Button(sg, text="Full scan", command=lambda p=pc: self._livepcs_scan_one(p, "fullscan")).pack(side="left", padx=(0, 4))
        ttk.Button(sg, text="History & usage", command=lambda p=pc: self._livepcs_usage(p)).pack(side="left", padx=(0, 4))
        return self._pc_signature(r)

    def _pcwin_usage_card(self, out, pc):
        """Today's usage for this PC as a card with simple charts (active vs idle, top apps) plus a button to the
        full day timeline & screenshots - so usage is right here, not something to hunt for (Rakesh, 12 Dec)."""
        uc = nd_tabs.section_card(out, "Usage today & screenshots", "#7c3aed")
        try:
            folder = EP.reports_dir(self._settings().get("endpoint_dir") or "")
            rep = EP.read_day_timeline(folder, pc, None)
        except Exception:  # noqa: BLE001
            rep = None
        if not rep or not rep.get("samples"):
            ttk.Label(uc, text="No usage recorded today yet (the agent samples activity every minute once it is on "
                      "2.8.0+).", foreground="#64748b").pack(anchor="w")
        else:
            act, idle, off = rep.get("active_min", 0), rep.get("idle_min", 0), rep.get("off_min", 0)
            nd_tabs.stat_tiles(uc, [
                ("Working", "%d min" % act, "active at the PC", "#059669"),
                ("Idle", "%d min" % idle, "on, not used", "#b45309"),
                ("Productivity", "%d%%" % rep.get("working_pct", 0), "of time on", "#0f766e"),
            ])
            apps = rep.get("apps", [])[:6]
            if apps:
                ttk.Label(uc, text="Top apps today (minutes)", foreground="#334155",
                          font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(6, 2))
                nd_tabs.bars(uc, [(a.get("app", a.get("name", "?")),
                                   a.get("active_min", a.get("minutes", 0)), "#1d4ed8")
                                  for a in apps], unit="m")
        br = ttk.Frame(uc); br.pack(anchor="w", pady=(6, 0))
        ttk.Button(br, text="Open full day timeline & screenshots",
                   command=lambda p=pc: self._livepcs_usage(p)).pack(side="left")

    def _livepcs_breach_conns(self, pc):
        """Show this PC's recent OUTBOUND connections (process -> outside address) - the breach evidence. Reads
        conn-*.csv, which the agent sends every ~60s, so it works even when the 30-min usage data isn't ready yet
        (Rakesh, 10 Dec: 'Check breach' said no data). Public (non-LAN) destinations are listed first."""
        from tkinter import messagebox
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            conns = [c for c in EP.read_conns(folder, since_days=2) if (c.get("pc") or "").upper() == pc.upper()]
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not read connections: %s" % e)
            return
        if not conns:
            messagebox.showinfo(APP, "No connection records for %s in the last 2 days yet.\n\nThe agent sends "
                                "these every ~60 seconds - try again shortly, or run a Quick scan on this PC." % pc)
            return

        def is_public(ip):
            return bool(ip) and not ip.startswith(("10.", "192.168.", "172.1", "172.2", "172.3", "127.",
                                                   "169.254", "::1", "fe80"))
        pub = [c for c in conns if is_public(c.get("remote_ip", ""))]
        other = [c for c in conns if not is_public(c.get("remote_ip", ""))]
        lines = ["Outbound connections from %s (newest first). Addresses outside the office are the ones that "
                 "matter for a breach.\n" % pc]
        if pub:
            lines.append("── Calling OUTSIDE the office (%d) ──" % len(pub))
            for c in pub[:40]:
                lines.append("  %s   %s  ->  %s" % (c["time"][11:], c.get("process", "?"), c.get("remote_ip", "")))
        else:
            lines.append("No connections to outside addresses in the records - nothing is phoning out right now.")
        if other:
            lines.append("\n── Inside the office/LAN (%d, normal) ──" % len(other))
            for c in other[:15]:
                lines.append("  %s   %s  ->  %s" % (c["time"][11:], c.get("process", "?"), c.get("remote_ip", "")))
        win = tk.Toplevel(self)
        win.title("%s - what it's calling" % pc)
        win.geometry("760x560")
        t = tk.Text(win, wrap="none", font=("Consolas", 9))
        t.pack(fill="both", expand=True)
        t.insert("1.0", "\n".join(lines))
        t.configure(state="disabled")

    def _toggle_auto_quarantine(self):
        """One office-wide switch (Rakesh, 10 Dec: quarantine a breached PC in time). When ON, every PC's agent
        auto-blocks its own internet the moment it confirms a breach (score>=6 + a live outside beacon - never on
        one weak signal), keeping the LAN so you can still reach it to clean it. Off by default, because a wrong
        auto-cut could disrupt the office - so turning it on is a deliberate, reviewed choice."""
        from tkinter import messagebox
        st = self._settings()
        on_now = bool(st.get("auto_quarantine_all"))
        rows = getattr(self, "_livepcs_last", []) or []
        pcs = [r.get("pc") for r in rows if r.get("pc")]
        if not on_now:
            if not messagebox.askyesno(APP, "Turn ON auto-quarantine for ALL PCs?\n\nEvery PC will cut its OWN "
                                       "internet by itself the moment it confirms a real breach (a hidden program "
                                       "scoring high AND calling out) - stopping the breach in seconds, even at "
                                       "night when you're away. The office LAN is kept, so you can still reach the "
                                       "PC to clean it, and you get a phone alert with a one-tap Undo.\n\nIt only "
                                       "fires on a high-confidence breach, never a weak signal - but it is still an "
                                       "automatic network action. Turn it on?"):
                return
            for pc in pcs:
                try:
                    self.queue_agent_want(pc, "netshield-arm")
                    self.queue_agent_want(pc, "netshield-off", on=False)
                except Exception:  # noqa: BLE001
                    pass
            st["auto_quarantine_all"] = True
            self._save_settings()
            messagebox.showinfo(APP, "Auto-quarantine is ON for all %d PC(s). A confirmed breach now gets blocked "
                                "automatically and buzzes your phone. New PCs that join are armed too." % len(pcs))
        else:
            for pc in pcs:
                try:
                    self.queue_agent_want(pc, "netshield-off")
                    self.queue_agent_want(pc, "netshield-arm", on=False)
                except Exception:  # noqa: BLE001
                    pass
            st["auto_quarantine_all"] = False
            self._save_settings()
            messagebox.showinfo(APP, "Auto-quarantine is OFF. PCs will report a breach and buzz your phone, but "
                                "won't cut internet on their own - you quarantine from the app or phone.")

    def _backup_all(self):
        """Ask every online PC to back its files up to the IT PC now (Rakesh, 10 Dec: all PCs should have this).
        Normally runs by itself weekly at night; this is the on-demand 'do it now'. Each PC does it at idle/low
        priority and keeps the last 3 weekly snapshots, so a breach can't overwrite the clean ones."""
        from tkinter import messagebox
        rows = getattr(self, "_livepcs_last", []) or []
        pcs = [r.get("pc") for r in rows if r.get("pc") and not r.get("stale")]
        if not pcs:
            messagebox.showinfo(APP, "No live PCs to back up right now. Run a scan first.")
            return
        if not messagebox.askyesno(APP, "Back up all %d live PC(s) now?\n\nEach PC copies its users' files "
                                   "(Desktop, Documents, Pictures, Downloads, Videos, Music, Outlook mail and other "
                                   "drives) to this PC's shared folder. It runs at low priority so it won't disturb "
                                   "anyone. Large first-time backups can take a while." % len(pcs)):
            return
        n = 0
        for pc in pcs:
            try:
                self.queue_agent_want(pc, "backup-now")
                n += 1
            except Exception:  # noqa: BLE001
                pass
        messagebox.showinfo(APP, "Asked %d PC(s) to back up now. They appear under 'backup' in the shared folder, "
                            "and you can bring them back any time with 'Restore files'." % n)

    def _restore_rescued(self):
        """Restore files the data-rescue copied off a failing disk (Rakesh, 10 Dec: where is the backup and how to
        restore after changing the hard disk). Lists the rescued PCs in <share>\\rescue, lets you pick one and a
        destination folder (a new PC, a USB disk, anywhere), and copies the files back. Plain copy - safe."""
        from tkinter import messagebox, filedialog
        share = self._settings().get("endpoint_dir") or ""
        # Look in BOTH the weekly backup folder and the disk-failure rescue folder, so one button restores either.
        sources = {}
        for sub in ("backup", "rescue"):
            d = os.path.join(share, sub) if share else ""
            if d and os.path.isdir(d):
                for pcn in sorted(os.listdir(d)):
                    p = os.path.join(d, pcn)
                    if os.path.isdir(p):
                        # prefer the live mirror of a weekly backup if present
                        cur = os.path.join(p, "current")
                        sources.setdefault("%s  [%s]" % (pcn, sub), cur if os.path.isdir(cur) else p)
        if not sources:
            messagebox.showinfo(APP, "No backups yet.\n\nEvery PC backs up its files to the shared folder weekly "
                                "(under 'backup'), and a PC with a failing disk is copied to 'rescue'. They'll "
                                "appear here once a backup or rescue has run. You can start one now with 'Back up "
                                "all PCs now'.")
            return
        pcs = list(sources.keys())
        win = tk.Toplevel(self)
        win.title("Restore rescued files")
        win.geometry("560x520")
        ttk.Label(win, text="Pick the PC whose rescued files you want to restore:", padding=8).pack(anchor="w")
        lb = tk.Listbox(win, height=14)
        lb.pack(fill="both", expand=True, padx=8)
        info = {}
        for d in pcs:
            p = sources[d]
            try:
                gb = sum(os.path.getsize(os.path.join(r, f)) for r, _, fs in os.walk(p) for f in fs) / 1e9
            except OSError:
                gb = 0
            label = "%s   (~%.1f GB)" % (d, gb)
            lb.insert("end", label)
            info[label] = (p, d.split("  [")[0])
        ttk.Label(win, text="The files copy to a folder you choose - a new PC's user folder, a USB disk, anywhere.",
                  foreground="#64748b", padding=8).pack(anchor="w")

        def do_restore():
            sel = lb.curselection()
            if not sel:
                messagebox.showinfo(APP, "Pick a PC from the list first.")
                return
            src, pcname = info[lb.get(sel[0])]
            dest = filedialog.askdirectory(title="Where should the files be restored to?")
            if not dest:
                return
            out = os.path.join(dest, "Restored-" + pcname)
            win.destroy()
            self.livepcs_count.set("Restoring %s ... this can take a while for large data." % pcname)

            def work():
                import shutil
                msg = ""
                try:
                    shutil.copytree(src, out, dirs_exist_ok=True)
                    msg = "Restored %s to:\n\n%s\n\nCopy these folders into the user's profile on the new PC " \
                          "(C:\\Users\\<name>\\)." % (pcname, out)
                except Exception as e:  # noqa: BLE001
                    msg = "Could not restore everything: %s\n\n(Some files may be partially copied in %s.)" % (e, out)
                self.q.put(("call", lambda: (messagebox.showinfo(APP, msg),
                                             self.livepcs_count.set("Restore finished."))))
            import threading
            threading.Thread(target=work, daemon=True).start()

        bb = ttk.Frame(win); bb.pack(fill="x", pady=8)
        ttk.Button(bb, text="Restore selected PC's files...", command=do_restore).pack(side="left", padx=8)
        backups_dir = os.path.join(share, "backup") if share else ""
        ttk.Button(bb, text="Open the backups folder",
                   command=lambda: (os.startfile(backups_dir) if (backups_dir and os.path.isdir(backups_dir)
                                    and hasattr(os, "startfile")) else None)).pack(side="left")
        ttk.Button(bb, text="Close", command=win.destroy).pack(side="right", padx=8)

    def _livepcs_undo_clean(self, pc):
        """Undo the last security clean on a PC: the agent put everything it removed into a quarantine backup
        (files + registry exports + startup + tasks), so this restores it (Rakesh, 10 Dec: an undo button)."""
        from tkinter import messagebox
        if not messagebox.askyesno(APP, "Undo the last security clean on %s?\n\nThis puts back the files and the "
                                   "registry/startup entries the agent last removed on this PC. Use it only if "
                                   "something a user needs stopped working after a clean - the removed item may be "
                                   "real adware." % pc):
            return
        try:
            self.queue_agent_want(pc, "undo-clean")
            messagebox.showinfo(APP, "Asked %s to undo its last clean - it restores within about a minute. "
                                "Then reboot that PC if a program still doesn't start." % pc)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not request the undo: %s" % e)

    def _livepcs_disk_job(self, pc, job):
        """Queue a disk/memory job (chkdsk, evacuate, ramtest) over the LAN want channel - the agent picks it up
        within ~1 min. Used for a failing disk (repair at restart / rescue the files) and bad RAM (memory test)."""
        from tkinter import messagebox
        ask = {"chkdsk": "Schedule a disk repair on %s at its next restart?\n\nIt runs before Windows and can take "
                         "a while on a damaged disk. Nothing is deleted." % pc,
               "evacuate": "Copy %s's Desktop, Documents and Pictures to this PC now?\n\nCopy only - nothing on %s "
                           "is moved or deleted. Do this before a failing disk gets worse." % (pc, pc),
               "ramtest": "Run Windows' memory test on %s at its next restart?\n\nIt runs before Windows and takes "
                          "10-20 minutes; the user can't use the PC while it runs." % pc}.get(job, "Proceed?")
        if not messagebox.askyesno(APP, ask):
            return
        try:
            self.queue_agent_want(pc, job)
            messagebox.showinfo(APP, "Asked %s to do it - its agent picks the job up within a few minutes." % pc)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not queue that: %s" % e)

    def _livepcs_quarantine(self, pc):
        """Cut this PC's internet now via the router (a breach response). Confirmed first - it blocks internet.
        Needs a MikroTik login saved; the agent has no 'contain now' of its own, so this is the router route."""
        from tkinter import messagebox
        r = next((x for x in getattr(self, "_livepcs_last", []) if x.get("pc") == pc), None) or {}
        ip, mac = r.get("ip", ""), r.get("mac", "")
        if not (ip or mac):
            messagebox.showwarning(APP, "Can't quarantine %s - its IP/MAC isn't known yet. Run a scan first." % pc)
            return
        if not messagebox.askyesno(APP, "Quarantine %s now?\n\nThis cuts its internet at the router (the local "
                                   "network still works, so you can reach it to clean it). Undo any time from the "
                                   "Security section. Continue?" % pc):
            return

        def work():
            try:
                res = self._remote("block", {"ip": ip, "mac": mac})
                msg = (res or {}).get("message") if isinstance(res, dict) else None
            except Exception as e:  # noqa: BLE001
                msg = "Could not quarantine: %s" % e
            self.q.put(("call", lambda: messagebox.showinfo(APP, msg or "Quarantine requested for %s." % pc)))
            self.after(1500, self._livepcs_refresh)
        import threading
        threading.Thread(target=work, daemon=True).start()

    def _livepcs_act(self, action, pc, **extra):
        from tkinter import messagebox
        if action == "agent_power" and extra.get("on"):
            if not messagebox.askyesno(APP, "Stop Network Doctor on %s?\n\nScanning, screen capture and reporting "
                                       "stop, but the agent stays installed and the user still cannot delete it. "
                                       "You can resume it anytime." % pc):
                return
        try:
            res = self._remote(action, dict(extra, pc=pc))
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not do that: %s" % e)
            return
        messagebox.showinfo(APP, (res or {}).get("message", "Done.") if isinstance(res, dict) else "Done.")
        self.after(1200, self._livepcs_refresh)

    def _stale_fix_command(self):
        """A single copy-paste command that gets a STALE or OLD-AGENT PC current in one go (Rakesh, 14 Dec). Those
        PCs can't self-update because they're stale/too old, and the admin-share push fails on standalone PCs - so a
        person has to run ONE thing on each. This command pulls the full 1-file agent setup from THIS IT PC over the
        LAN (the same /api/setup-cmd the app already serves) and runs it, which installs the current agent pointed at
        this PC. No internet, no USB, no browsing to a share. Shows the command with this IT PC's address filled in."""
        import tkinter as tk
        from tkinter import ttk
        ip = getattr(self, "lip", "") or "192.168.0.70"
        # Make sure the LAN report port is actually listening, so the command can reach /api/setup-cmd.
        try:
            self._agent_report_route()
        except Exception:  # noqa: BLE001
            pass
        url = "http://%s:8787/api/setup-cmd" % ip
        # Run as Administrator. curl ships with Windows 10 1803+; the PowerShell line is the fallback for anything
        # older or where curl is missing. Both download the setup to a temp file and run it.
        cmd_curl = 'curl -s -o "%TEMP%\\nd-setup.cmd" ' + url + ' && "%TEMP%\\nd-setup.cmd"'
        cmd_ps = ('powershell -NoProfile -Command "Invoke-WebRequest %s -OutFile $env:TEMP\\nd-setup.cmd; '
                  'Start-Process $env:TEMP\\nd-setup.cmd -Verb RunAs"') % url
        w = tk.Toplevel(self)
        w.title("%s - Fix stale / old-agent PCs" % APP)
        w.geometry("760x460")
        ttk.Label(w, padding=(12, 10), justify="left", wraplength=730,
                  text="Some PCs are stale or on an old agent and can't update themselves. Run ONE of the commands "
                       "below on each of those PCs, in an Administrator Command Prompt (or PowerShell). It pulls the "
                       "current agent straight from this IT PC over the office network - no internet, no USB. After it "
                       "runs once, that PC updates itself from then on.\n\nHow to open it on the other PC: Start > type "
                       "cmd > right-click 'Command Prompt' > Run as administrator > paste > Enter.").pack(anchor="w")
        def _block(label, text):
            ttk.Label(w, text=label, padding=(12, 6, 12, 0),
                      foreground="#5b21b6", font=("Segoe UI", 10, "bold")).pack(anchor="w")
            box = tk.Text(w, height=3, wrap="word", font=("Consolas", 9), padx=8, pady=6,
                          relief="solid", borderwidth=1)
            box.pack(fill="x", padx=12)
            box.insert("1.0", text)
            box.configure(state="disabled")
            def copy():
                self.clipboard_clear()
                self.clipboard_append(text)
                self.var_status.set("Copied the stale-PC fix command.")
            ttk.Button(w, text="Copy this command", command=copy).pack(anchor="w", padx=12, pady=(4, 8))
        _block("Command Prompt (recommended - Windows 10/11):", cmd_curl)
        _block("PowerShell (fallback for older PCs):", cmd_ps)
        ttk.Label(w, padding=(12, 2), foreground="#64748b", wraplength=730,
                  text="Stale PCs right now are the ones shown STALE or '(old)' in the Agent column of this list. "
                       "If a PC can't reach this one, check they're on the same office network and this app is open.").pack(anchor="w")
        ttk.Button(w, text="Close", command=w.destroy).pack(side="right", padx=12, pady=8)

    def _fleet_diag_window(self):
        """Diagnose EVERY agent at once (Rakesh, 14 Dec: a diagnostics menu for all agents to find all issues in one
        place). One row per PC with its agent version, whether it is reporting, its worst finding, last scan and
        whether screenshots are arriving - problem PCs first, each with a plain list of what's wrong. Read-only."""
        import tkinter as tk
        from tkinter import ttk
        folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")

        w = tk.Toplevel(self)
        w.title("%s - Diagnose all agents" % APP)
        w.geometry("1020x640")
        ttk.Label(w, padding=(10, 8), foreground="#5b21b6",
                  text="Every PC's agent at a glance - problems first. Red = critical, amber = needs attention, "
                       "grey = not reporting. Pick a PC and use the buttons to fix or scan it.").pack(anchor="w")
        # DATA FEEDS self-check (Rakesh, 17 Dec: "everything else showing blank") - one line per feed so a blank page
        # is explained: how many PCs delivered it and whether it's fresh. A feed at 0 PCs is why that page is empty.
        feedwrap = tk.Frame(w)
        feedwrap.pack(fill="x", padx=10, pady=(0, 6))
        tk.Label(feedwrap, text="Data feeds received (what the tabs read):", anchor="w",
                 font=("", 10, "bold")).pack(anchor="w")
        ftv = ttk.Treeview(feedwrap, columns=("pcs", "files", "fresh", "note"), show="tree headings", height=6)
        ftv.heading("#0", text="Feed"); ftv.column("#0", width=170)
        for c, h, wd in (("pcs", "PCs", 60), ("files", "Files", 60), ("fresh", "Newest", 110), ("note", "Status", 420)):
            ftv.heading(c, text=h); ftv.column(c, width=wd)
        ftv.tag_configure("empty", foreground="#b91c1c")
        ftv.tag_configure("stale", foreground="#b45309")
        try:
            for fd in EP.data_feeds_status(folder):
                am = fd.get("newest_age_min")
                fresh = "-" if am is None else ("%dm ago" % am if am < 90 else "%dh ago" % (am // 60))
                tag = "empty" if fd["pcs"] == 0 else ("stale" if (am is not None and am > 120) else "")
                ftv.insert("", "end", text=fd["feed"], tags=(tag,) if tag else (),
                           values=(fd["pcs"], fd["files"], fresh, fd["note"]))
        except Exception as e:  # noqa: BLE001
            ftv.insert("", "end", text="(error)", values=("", "", "", str(e)))
        ftv.pack(fill="x")
        cols = ("agent", "reporting", "worst", "findings", "shots", "scan", "problems")
        tv = ttk.Treeview(w, columns=cols, show="tree headings", height=22)
        tv.heading("#0", text="PC")
        tv.column("#0", width=150)
        for c, h, wd in (("agent", "Agent", 70), ("reporting", "Reporting", 90), ("worst", "Health", 80),
                         ("findings", "Open", 50), ("shots", "Shots", 60), ("scan", "Last scan", 150),
                         ("problems", "What's wrong", 330)):
            tv.heading(c, text=h)
            tv.column(c, width=wd)
        tv.tag_configure("crit", foreground="#b91c1c")
        tv.tag_configure("warn", foreground="#b45309")
        tv.tag_configure("stale", foreground="#64748b")
        self._fleet_diag_rows = {}

        def fill():
            tv.delete(*tv.get_children())
            self._fleet_diag_rows = {}
            try:
                data = EP.fleet_diagnostics(folder, latest_agent=nd_agent.AGENT_VERSION)
            except Exception as e:  # noqa: BLE001
                tv.insert("", "end", text="(error)", values=("", "", "", "", "", "", str(e)))
                return
            n_prob = 0
            for g in data:
                tag = "crit" if g["worst"] == "critical" else ("stale" if g["stale"] else
                                                               ("warn" if (g["problems"]) else ""))
                if g["problems"]:
                    n_prob += 1
                iid = tv.insert("", "end", text=g["pc"], tags=(tag,) if tag else (),
                                values=(g["agent"] or "?",
                                        "yes" if g["reporting"] else "NO",
                                        g["worst"], g["findings_n"],
                                        ("%d" % g["shots"]) + (" (none!)" if g["reporting"] and g["shots"] == 0 else ""),
                                        g["last_scan"][:40] or "-",
                                        "; ".join(g["problems"]) or "all good"))
                self._fleet_diag_rows[iid] = g
            summ.set("%d PC(s) - %d need attention. Agent latest: %s." % (len(data), n_prob, nd_agent.AGENT_VERSION))

        summ = tk.StringVar(value="Reading every agent...")
        ttk.Label(w, textvariable=summ, foreground="#475569", padding=(10, 0)).pack(anchor="w")
        tv.pack(fill="both", expand=True, padx=10, pady=(4, 6))
        bar = ttk.Frame(w, padding=(10, 0, 10, 10))
        bar.pack(fill="x")

        def _sel_pc():
            s = tv.selection()
            g = self._fleet_diag_rows.get(s[0]) if s else None
            return g["pc"] if g else None

        ttk.Button(bar, text="Deep scan + clean this PC",
                   command=lambda: (self._livepcs_scan_one(_sel_pc(), "fullscan") if _sel_pc() else None)).pack(side="left")
        ttk.Button(bar, text="Security clean this PC",
                   command=lambda: (self._livepcs_fix_one(_sel_pc(), "fix-security", "Security clean") if _sel_pc() else None)).pack(side="left", padx=6)
        ttk.Button(bar, text="Fix everything + update agents",
                   command=self._livepcs_fix_everything).pack(side="left", padx=6)
        # Rakesh, 24 Dec: Diagnose showed 15+ PCs 'not reporting' for days/weeks - Fix+Update can't
        # reach them because they're offline. New button fires a WoL packet at each stale PC's last
        # known MAC, then queues an update so when they wake they pull 2.9.52 at once.
        ttk.Button(bar, text="Wake stale PCs (WoL) + queue update",
                   command=self._wake_stale_and_update).pack(side="left", padx=6)
        # Rakesh, 25 Dec 09:19 quality pass: 'stale and non-responsive agents are worst'. Promote
        # the one-line installer right here, next to the stale list - the actual fix for PCs that
        # WoL can't wake (laptops at home, powered off, no WoL support on the NIC).
        ttk.Button(bar, text="Install line for stuck PCs",
                   command=self._stale_fix_command).pack(side="left", padx=6)
        # Rakesh, 25 Dec 09:46: 'all PC agents after 2.3.0 should be fully auto-updated TODAY'
        # AND 25 Dec 09:58: 'no manual cmds'. One button that does BOTH paths with no user input:
        #   1. Queue update-now for every 2.3.2+ reporting agent (they poll and self-update)
        #   2. For PCs that are stale or on 2.3.0/2.3.1: SMB push from this IT PC to the target's
        #      \\PC\C$\ProgramData\NetworkDoctor\agent\ and schedule a one-shot task that runs
        #      -Mode update, all from HERE - no one walks to the PC, no one pastes a cmd.
        ttk.Button(bar, text="Auto-update ALL (push + queue)",
                   command=self._auto_update_fleet, style="Big.TButton").pack(side="left", padx=6)
        ttk.Button(bar, text="Watchdog log",
                   command=self._watchdog_log_window).pack(side="left", padx=6)
        ttk.Button(bar, text="Refresh", command=fill).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")
        fill()

    def _scan_actions_window(self):
        """A compact, PC-wise list of everything the deep scan deleted or quarantined across the fleet (Rakesh,
        14 Dec: "show me all PCs and their files deleted/quarantined, pc wise, compact"). One top row per PC, its
        files underneath. Quarantined files can be restored; deleted ones kept a quarantine backup, so 'Undo on PC'
        restores the most recent on that PC. Read-only list + a per-PC undo button."""
        import tkinter as tk
        from tkinter import ttk, messagebox
        folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
        try:
            data = EP.scan_actions(folder)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not read the scan results: %s" % e)
            return
        w = tk.Toplevel(self)
        w.title("%s - Deleted & quarantined files (by PC)" % APP)
        w.geometry("980x620")
        ttk.Label(w, padding=(10, 8), foreground="#5b21b6",
                  text="What the deep scan removed on each PC. Deleted = confirmed malware (a backup is kept, so it "
                       "can be undone). Quarantined = suspicious or corrupted, moved aside and recoverable.").pack(anchor="w")
        if not data:
            ttk.Label(w, padding=(10, 20), text="Nothing has been deleted or quarantined yet. Run 'Deep scan + "
                      "clean' on a PC (or all PCs) and the results will appear here.").pack(anchor="w")
            return
        cols = ("what", "file", "path", "reason", "when")
        tv = ttk.Treeview(w, columns=cols, show="tree headings", height=22)
        tv.heading("#0", text="PC")
        tv.column("#0", width=170)
        for c, h, wd in (("what", "Action", 90), ("file", "File", 160), ("path", "Location", 300),
                         ("reason", "Why", 240), ("when", "When", 90)):
            tv.heading(c, text=h)
            tv.column(c, width=wd)
        tv.tag_configure("del", foreground="#b91c1c")
        tv.tag_configure("quar", foreground="#b45309")
        tv.tag_configure("pc", background="#f1f5f9")
        for g in data:
            nd = len(g["deleted"])
            nq = len(g["quarantined"])
            parent = tv.insert("", "end", text=g["pc"], open=True,
                               values=("%d deleted, %d quarantined" % (nd, nq), "", "", "", ""), tags=("pc",))
            for r in g["deleted"]:
                tv.insert(parent, "end", text="", tags=("del",),
                          values=("Deleted", r["name"], r["path"], r["reason"], r["when"]))
            for r in g["quarantined"]:
                tv.insert(parent, "end", text="", tags=("quar",),
                          values=("Quarantined", r["name"], r["path"], r["reason"], r["when"]))
        tv.pack(fill="both", expand=True, padx=10, pady=(0, 6))
        bar = ttk.Frame(w, padding=(10, 0, 10, 10))
        bar.pack(fill="x")

        def undo_pc():
            sel = tv.selection()
            if not sel:
                messagebox.showinfo(APP, "Select a PC row first.")
                return
            node = sel[0]
            pc = tv.item(node, "text") or tv.item(tv.parent(node), "text")
            if not pc:
                return
            if not messagebox.askyesno(APP, "Restore the most recent removed file on %s?\n\nThis puts the last "
                                       "quarantined/deleted file back where it was. Run it again to restore the "
                                       "one before that." % pc):
                return
            if self._livepcs_fix_one(pc, "undo-clean", "Undo last clean"):
                messagebox.showinfo(APP, "Undo queued on %s - it restores the last removed file within ~1 min." % pc)
        ttk.Button(bar, text="Undo last on this PC", command=undo_pc).pack(side="left")
        ttk.Button(bar, text="Refresh", command=lambda: (w.destroy(), self._scan_actions_window())).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")

    def _security_audit_window(self):
        """Rakesh, 25 Dec 01:55: 'make the app find security loops and fix them'. Reads this LAN's
        router config via RouterOS API and surfaces every weakness with a one-click fix. Covers WPS,
        weak PSK, default admin, exposed services, SNMP defaults, firmware, guest isolation. No
        exploit code runs - we just read the router's own view of its configuration."""
        import tkinter as tk
        from tkinter import ttk, messagebox
        w = tk.Toplevel(self)
        w.title("%s - Security audit (loops & fixes)" % APP)
        w.geometry("1100x600")
        ttk.Label(w, padding=(10, 8), foreground="#5b21b6",
                  text="Reads YOUR OWN router's configuration and flags weaknesses a security "
                       "audit would check. Click Fix to apply the router command.").pack(anchor="w")
        bar = ttk.Frame(w); bar.pack(fill="x", padx=10)
        txt = tk.Text(w, wrap="none", font=("Segoe UI", 10)); txt.pack(fill="both", expand=True, padx=10, pady=8)
        fixes_by_line = {}

        def paint(findings):
            txt.configure(state="normal"); txt.delete("1.0", "end")
            txt.tag_configure("critical", foreground="#b91c1c", font=("Segoe UI", 10, "bold"))
            txt.tag_configure("important", foreground="#c2410c", font=("Segoe UI", 10, "bold"))
            txt.tag_configure("nit", foreground="#4b5563")
            txt.tag_configure("detail", foreground="#374151")
            txt.tag_configure("fixlink", foreground="#2563eb", underline=True)
            if not findings:
                txt.insert("end", "No security weaknesses detected. Check back after any router change.\n", "nit")
                txt.configure(state="disabled")
                return
            crit = len([f for f in findings if f["sev"] == "critical"])
            imp = len([f for f in findings if f["sev"] == "important"])
            txt.insert("end", f"{crit} critical, {imp} to fix, {len(findings) - crit - imp} notes.\n\n", "detail")
            for i, f in enumerate(findings):
                line = txt.index("end")
                tag = f["sev"]
                prefix = {"critical": "[CRITICAL] ", "important": "[FIX] ", "nit": "[NOTE] "}.get(tag, "")
                txt.insert("end", f"{prefix}{f['title']}\n", tag)
                txt.insert("end", f"  {f['detail']}\n", "detail")
                if f.get("fix_cmd"):
                    fix_line = txt.index("end")
                    txt.insert("end", f"  [Fix on router: {f['fix_desc']}]\n", "fixlink")
                    fixes_by_line[fix_line.split(".")[0]] = f
                txt.insert("end", "\n")
            txt.configure(state="disabled")

        def on_click(event):
            idx = txt.index("@%d,%d" % (event.x, event.y))
            line = idx.split(".")[0]
            f = fixes_by_line.get(line)
            if not f:
                return
            if not messagebox.askyesno(APP, f"Run on the router?\n\n{f['fix_cmd']}"):
                return
            try:
                err = self.router.run_script(f["fix_cmd"]) if hasattr(self, "router") else "No router connected."
                messagebox.showinfo(APP, err or "Applied. Re-run the audit to confirm.")
            except Exception as e:
                messagebox.showerror(APP, str(e))

        txt.bind("<Button-1>", on_click)

        def run_audit():
            self.var_status.set("Running security audit on the router...")
            def work():
                try:
                    return self.router.security_audit() if hasattr(self, "router") else []
                except Exception as e:
                    return [{"sev": "nit", "title": "Audit failed to connect",
                             "detail": f"Could not reach the router: {e}", "fix_cmd": "", "fix_desc": ""}]
            self._run_bg(work, done=paint)

        ttk.Button(bar, text="Run audit now", command=run_audit).pack(side="left")
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")
        run_audit()

    def _neighbors_window(self):
        """Rakesh, 25 Dec 01:51: the CDP/LLDP video. Shows what the router sees on each of its
        ports via /ip/neighbor (CDP, LLDP and MNDP merged). Answers: which switch / PC / AP is on
        which port, and what vendor it is. Useful for 'which port is that PC in' walks."""
        import tkinter as tk
        from tkinter import ttk
        w = tk.Toplevel(self); w.title("%s - Switch neighbors (CDP / LLDP)" % APP); w.geometry("1100x520")
        ttk.Label(w, padding=(10, 8), foreground="#5b21b6",
                  text="What this router sees on each of its ports - from CDP (Cisco), LLDP "
                       "(every other vendor) and MNDP (MikroTik). Helps answer 'which port is "
                       "that PC in' without walking to the rack.").pack(anchor="w")
        bar = ttk.Frame(w); bar.pack(fill="x", padx=10)
        cols = ("iface", "ip", "mac", "name", "vendor", "remote_port", "protocol")
        tv = ttk.Treeview(w, columns=cols, show="headings")
        for c, (h, width) in zip(cols, [("Local port", 120), ("Neighbor IP", 140), ("Neighbor MAC", 150),
                                         ("Name / identity", 220), ("Vendor / model", 180),
                                         ("Remote port", 120), ("Discovered by", 100)]):
            tv.heading(c, text=h); tv.column(c, width=width)
        tv.pack(fill="both", expand=True, padx=10, pady=8)

        def refresh():
            for c in tv.get_children():
                tv.delete(c)
            self.var_status.set("Reading neighbors from the router...")
            def work():
                try:
                    return self.router.neighbors() if hasattr(self, "router") else []
                except Exception:
                    return []
            def done(rows):
                for r in rows:
                    tv.insert("", "end", values=tuple(r.get(c, "") for c in cols))
                self.var_status.set(f"{len(rows)} neighbor(s) found.")
            self._run_bg(work, done=done)

        ttk.Button(bar, text="Refresh", command=refresh).pack(side="left")
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")
        refresh()

    def _disk_health_window(self):
        """Every PC's disk health in one table, worst first, so worn disks can be replaced in one batch
        (Rakesh, 11 Dec). SSD health % = 100 - life used; physical wear is NOT software-fixable - a Replace row
        means back up and swap the disk. Read-only."""
        import tkinter as tk
        from tkinter import ttk
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            rep = EP.disk_health(folder)
        except Exception as e:  # noqa: BLE001
            from tkinter import messagebox
            messagebox.showerror(APP, "Could not read disk health: %s" % e)
            return
        rows, s = rep.get("rows", []), rep.get("summary", {})
        w = tk.Toplevel(self)
        w.title("Disk health - all PCs")
        w.geometry("820x480")
        head = ("%d disk(s): %d to REPLACE, %d to watch, %d good. "
                "Physical SSD wear cannot be fixed by software - a 'Replace' disk must be swapped (back up first). "
                "PCs on an older agent appear once they update to 2.8.7+.") % (
                s.get("total", 0), s.get("replace", 0), s.get("watch", 0), s.get("good", 0))
        ttk.Label(w, text=head, wraplength=790, foreground="#334155").pack(anchor="w", padx=10, pady=(10, 6))
        cols = ("pc", "disk", "media", "size", "health", "detail", "verdict")
        tv = ttk.Treeview(w, columns=cols, show="headings", height=16)
        for c, t, wd in (("pc", "PC", 130), ("disk", "Disk", 180), ("media", "Type", 60),
                         ("size", "Size", 70), ("health", "Health", 70), ("detail", "Detail", 200),
                         ("verdict", "Action", 80)):
            tv.heading(c, text=t); tv.column(c, width=wd, anchor="w")
        for tag, col in (("Replace", "#fee2e2"), ("Watch", "#fef9c3"), ("Good", "#dcfce7")):
            tv.tag_configure(tag, background=col)
        for r in rows:
            hp = r.get("health_pct")
            detail = []
            if r.get("wear") not in (None, ""):
                detail.append("life used %s%%" % r.get("wear"))
            if r.get("read_errors") not in (None, "", 0):
                detail.append("%s unreadable sector(s)" % r.get("read_errors"))
            if r.get("smart") and r.get("smart") != "Healthy":
                detail.append("SMART: %s" % r.get("smart"))
            tv.insert("", "end", values=(r.get("pc", ""), r.get("name", ""), r.get("media", ""),
                      ("%s GB" % r.get("size_gb")) if r.get("size_gb") else "",
                      ("%s%%" % hp) if hp is not None else "-", ", ".join(detail) or "healthy",
                      r.get("verdict", "")), tags=(r.get("verdict", ""),))
        tv.pack(fill="both", expand=True, padx=10, pady=(0, 10))
        if not rows:
            ttk.Label(w, text="No disk health reported yet. PCs send it once they are on agent 2.8.7 or newer "
                              "(press 'Update agents only').", foreground="#64748b", wraplength=790).pack(padx=10, pady=4)

    def _livepcs_forget(self, pc):
        """Remove a stale (renamed / reset / retired) PC's old records from the list. Confirms first (it deletes
        the old report files), and re-reads so the row disappears. The PC itself is untouched; a live agent simply
        re-appears on its next report."""
        from tkinter import messagebox
        if not messagebox.askyesno(APP, "Remove %s from the list?\n\nThis clears its OLD report records - use it "
                                   "for a PC that was renamed, reset or retired. It does NOT touch the PC. If its "
                                   "agent is still alive, it will re-appear on its next report." % pc):
            return
        try:
            res = self._remote("forget_pc", {"pc": pc, "force": 1})
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not remove it: %s" % e)
            return
        messagebox.showinfo(APP, (res or {}).get("message", "Done.") if isinstance(res, dict) else "Done.")
        self.after(600, self._livepcs_refresh)

    def _livepcs_scan_one(self, pc, what):
        from tkinter import messagebox
        label = "Quick scan" if what == "quickscan" else "Full scan"
        if what == "fullscan":
            what = self._ask_scan_depth(pc)
            if not what:
                return
        try:
            self.queue_agent_want(pc, what, True)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not queue the scan: %s" % e)
            return
        messagebox.showinfo(APP, "%s queued for %s. It runs within ~5 minutes; results appear here." % (label, pc))

    def _ask_scan_depth(self, who):
        """Ask Smart vs Every-file for a deep scan (Rakesh, 14 Dec: let me pick depth per PC). Returns the agent job
        name ('fullscan' = smart, 'fullscan-deep' = every file) or '' if cancelled."""
        import tkinter as tk
        from tkinter import ttk
        dlg = tk.Toplevel(self)
        dlg.title("%s - Deep scan + clean" % APP)
        dlg.transient(self)
        dlg.grab_set()
        ttk.Label(dlg, padding=(14, 12), justify="left",
                  text="Deep scan + clean on %s\n\nIt deletes confirmed malware (with an undoable backup) and "
                       "quarantines anything suspicious or corrupted. Runs at lowest priority so the user isn't "
                       "slowed.\n\nChoose how deep to scan:" % who).pack(anchor="w")
        choice = {"v": ""}

        def pick(v):
            choice["v"] = v
            dlg.destroy()
        bf = ttk.Frame(dlg, padding=(14, 0, 14, 12))
        bf.pack(fill="x")
        ttk.Button(bf, text="Smart deep scan (recommended)\nprograms, scripts + corruption check - minutes",
                   command=lambda: pick("fullscan")).pack(fill="x", pady=3)
        ttk.Button(bf, text="Every file, full contents\nreads every file on every drive - can take long",
                   command=lambda: pick("fullscan-deep")).pack(fill="x", pady=3)
        ttk.Button(bf, text="Cancel", command=dlg.destroy).pack(fill="x", pady=(8, 0))
        self.wait_window(dlg)
        return choice["v"]

    # The fix buttons (2.4.0). Each queues a safe repair job the agent runs as SYSTEM, per PC or for ALL.
    _FIX_WARN = {
        "fix-crash": "Blue-screen repair runs Windows' own file repair (SFC + DISM) and can take several "
                     "minutes. It only restores Windows files - nothing of the user's is touched. The PC may "
                     "ask to restart afterwards.",
        "fix-all":   "Fix everything runs every safe fix in order (free CPU/RAM, clean & check disk, fix "
                     "slow/hang, security hardening, blue-screen repair). It can take a few minutes and may ask "
                     "to restart afterwards.",
    }

    def _livepcs_usage(self, pc):
        """Show this PC's app usage (CPU/RAM/time) + browser history (full URLs) with a work/non-work split, read
        from the usage-<PC>.json the agent writes (2.5.0). Read off the UI thread; rendered in a window."""
        import tkinter as tk
        from tkinter import ttk, messagebox

        def work():
            try:
                rows = EP.read_usage(EP.reports_dir(self._settings().get("endpoint_dir") or ""), days=30)
            except Exception:  # noqa: BLE001
                rows = []
            me = next((r for r in rows if (r.get("pc") or "").lower() == pc.lower()), None)
            self.q.put(("call", lambda: render(me)))

        def render(me):
            if not me:
                messagebox.showinfo(APP, "No usage data for %s yet.\n\nThe agent writes the usage report about a "
                                    "minute after it starts, then refreshes it every ~10 minutes. A PC that just "
                                    "updated or restarted may not have written its first one yet - try again in a "
                                    "minute, or run a Quick scan on this PC to pull it now." % pc)
                return
            w = tk.Toplevel(self)
            w.title("History & usage - %s" % pc)
            w.geometry("900x600")
            nb = ttk.Notebook(w)
            nb.pack(fill="both", expand=True, padx=8, pady=8)
            # --- Apps (CPU/RAM/time) ---
            fa = ttk.Frame(nb); nb.add(fa, text="Apps (CPU / RAM / time)")
            ta = ttk.Treeview(fa, columns=("app", "ram", "cpu", "cpu_pct", "mins"), show="headings")
            for c, t, wi in (("app", "App", 220), ("ram", "RAM (MB)", 90), ("cpu", "CPU (s)", 90),
                             ("cpu_pct", "CPU %", 80), ("mins", "Running (min)", 110)):
                ta.heading(c, text=t); ta.column(c, width=wi, anchor="w")
            apps_list = sorted(me.get("apps") or [], key=lambda x: x.get("ram_mb", 0), reverse=True)
            for a in apps_list:
                ta.insert("", "end", values=(a.get("app", ""), a.get("ram_mb", ""), a.get("cpu_s", ""),
                                             a.get("cpu_pct", ""), a.get("mins", "")))
            if not apps_list:
                ta.insert("", "end", values=("No app usage collected yet for this PC.", "", "", "", ""))
            ta.pack(fill="both", expand=True)
            # --- Sites by time/visits + work split ---
            fs = ttk.Frame(nb); nb.add(fs, text="Websites (history)")
            hist = me.get("history") or []
            # top domains by visits
            from collections import Counter
            dom = Counter()
            for h in hist:
                dom[(h.get("domain") or "?", h.get("bucket") or "other")] += int(h.get("visits") or 1)
            work = sum(v for (d, b), v in dom.items() if b == "work")
            non = sum(v for (d, b), v in dom.items() if b == "non-work")
            oth = sum(v for (d, b), v in dom.items() if b == "other")
            ttk.Label(fs, text="Productivity split (by visits):  work %d   |   non-work %d   |   other %d"
                      % (work, non, oth), font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(0, 4))
            ts = ttk.Treeview(fs, columns=("site", "bucket", "visits"), show="headings")
            for c, t, wi in (("site", "Website", 360), ("bucket", "Type", 100), ("visits", "Visits", 80)):
                ts.heading(c, text=t); ts.column(c, width=wi, anchor="w")
            for (d, b), v in dom.most_common(200):
                ts.insert("", "end", values=(d, b, v))
            if not dom:
                ts.insert("", "end", values=(_hist_blank_msg(me), "", ""))
            ts.pack(fill="both", expand=True)
            # --- Full history timeline (URLs + times) ---
            ft = ttk.Frame(nb); nb.add(ft, text="Full history (URLs + time)")
            tt = ttk.Treeview(ft, columns=("when", "user", "title", "url"), show="headings")
            for c, t, wi in (("when", "When", 140), ("user", "User", 80), ("title", "Title", 220), ("url", "URL", 440)):
                tt.heading(c, text=t); tt.column(c, width=wi, anchor="w")
            for h in sorted(hist, key=lambda x: x.get("last", ""), reverse=True)[:500]:
                tt.insert("", "end", values=(h.get("last", ""), h.get("user", ""), h.get("title", ""), h.get("url", "")))
            if not hist:
                tt.insert("", "end", values=("", "", "No browsing history collected yet", _hist_blank_msg(me)))
            tt.pack(fill="both", expand=True)
            # --- Day timeline (productivity): idle vs working, per-app run-time, screenshots ---
            fd = ttk.Frame(nb); nb.add(fd, text="Day timeline (productivity)")
            self._build_day_timeline(fd, pc)

            ttk.Label(w, text="Collected by the agent on %s. History kept 30 days. Employees have been informed "
                      "of monitoring." % me.get("at", ""), foreground="#667085").pack(anchor="w", padx=8, pady=(0, 6))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _build_day_timeline(self, parent, pc):
        """The full-day productivity view for one PC: a day picker, the idle/working summary, each app's run-time
        with 'used regularly / opened once then idle' verdict, an hour-by-hour band, and the screenshots taken that
        day (Rakesh, 11 Dec). Reads activity-<PC>-<date>.csv via EP.read_day_timeline, off the UI thread."""
        import tkinter as tk
        from tkinter import ttk
        top = ttk.Frame(parent); top.pack(fill="x", pady=(2, 4))
        ttk.Label(top, text="Day:").pack(side="left")
        daysel = ttk.Combobox(top, state="readonly", width=12); daysel.pack(side="left", padx=(4, 8))
        summ = tk.StringVar(value="Loading the day timeline...")
        ttk.Label(parent, textvariable=summ, font=("Segoe UI", 10, "bold"), wraplength=840,
                  justify="left").pack(anchor="w", pady=(0, 4))
        cols = ("app", "site", "active", "idle", "sessions", "verdict")
        tv = ttk.Treeview(parent, columns=cols, show="headings", height=12)
        for c, t, wi in (("app", "App / site", 200), ("site", "Site", 160), ("active", "Active (min)", 90),
                         ("idle", "Idle (min)", 80), ("sessions", "Times opened", 95), ("verdict", "Pattern", 170)):
            tv.heading(c, text=t); tv.column(c, width=wi, anchor="w")
        tv.pack(fill="both", expand=True)
        ttk.Label(parent, text="Screenshots (stored on THIS IT PC only - the user cannot see or delete them):",
                  foreground="#334155", font=("Segoe UI", 9, "bold")).pack(anchor="w", pady=(6, 0))
        shots_lb = tk.Listbox(parent, height=5)
        shots_lb.pack(fill="x")
        shots_btns = ttk.Frame(parent)
        shots_btns.pack(anchor="w", pady=(2, 0))
        shots_var = tk.StringVar(value="")
        ttk.Label(parent, textvariable=shots_var, foreground="#475569", wraplength=840,
                  justify="left").pack(anchor="w", pady=(2, 0))
        self._daytl_shots = []

        def open_shot(_=None):
            sel = shots_lb.curselection()
            if not sel or sel[0] >= len(self._daytl_shots):
                return
            fn = self._daytl_shots[sel[0]].get("shot", "")
            if not fn:
                return
            import os as _os
            from tkinter import messagebox
            cfg = self._settings().get("endpoint_dir") or ""
            # screenshots live in the owner-only 'private' folder, possibly encrypted (.enc). Find the real file.
            cands = [_os.path.join(EP.private_dir(cfg), fn), _os.path.join(EP.private_dir(cfg), fn + ".enc"),
                     _os.path.join(EP.reports_dir(cfg), fn), _os.path.join(EP.reports_dir(cfg), fn + ".enc")]
            path = next((p for p in cands if _os.path.exists(p)), None)
            if not path:
                messagebox.showinfo(APP, "That screenshot isn't on this IT PC (it may have been pruned, or the "
                                    "PC's share was down when it was taken).")
                return
            open_path = path
            if path.endswith(".enc"):
                import nd_vault as V
                pw = self._shot_password()
                if not pw:
                    return
                try:
                    import tempfile
                    tmp = _os.path.join(tempfile.gettempdir(), "ndshot_" + fn)
                    open_path = V.decrypt_to(path, pw, tmp)   # decrypt to a temp file just to view
                except Exception:  # noqa: BLE001
                    messagebox.showerror(APP, "Could not open that screenshot - the password may be wrong, or the "
                                         "file is damaged.")
                    return
            try:    # open with the default image viewer on the IT PC
                _os.startfile(open_path)  # noqa: S606 - Windows, IT PC only
            except Exception:  # noqa: BLE001
                import subprocess
                subprocess.Popen(["xdg-open", open_path])
        shots_lb.bind("<Double-1>", open_shot)

        def _shot_base(i):
            fn = self._daytl_shots[i].get("shot", "") if 0 <= i < len(self._daytl_shots) else ""
            return os.path.basename(fn) if fn else ""   # module-level os - _os was never in scope here (crash fix)

        def toggle_keep():
            import os as _os  # noqa: F811
            sel = shots_lb.curselection()
            if not sel:
                return
            i = sel[0]
            base = _shot_base(i)
            if not base:
                return
            cfg = self._settings().get("endpoint_dir") or ""
            kept = base in EP.load_shot_keep(cfg)
            EP.set_shot_keep(base, not kept, cfg)   # flip: keep forever <-> let it expire in 7 days
            refresh_shot_list()

        ttk.Button(shots_btns, text="Open", command=open_shot).pack(side="left")
        ttk.Button(shots_btns, text="Keep / unkeep", command=toggle_keep).pack(side="left", padx=(6, 0))

        def refresh_shot_list():
            import os as _os  # noqa: F811
            cfg = self._settings().get("endpoint_dir") or ""
            try:
                kept = EP.load_shot_keep(cfg)
            except Exception:  # noqa: BLE001
                kept = set()
            shots_lb.delete(0, "end")
            for s in self._daytl_shots:
                base = _os.path.basename(s.get("shot", "") or "")
                star = "★ " if base in kept else ""
                full = "  [full]" if "-full." in base.lower() else ""
                # name each shot by what it captured (site, e.g. Google Sheets; else app), then the window title,
                # so a screenshot is findable later by its content (Rakesh, 12 Dec).
                what = s.get("label") or s.get("app") or "-"
                title = (s.get("title", "") or "")
                extra = ("  -  " + title[:50]) if title and title.lower() not in str(what).lower() else ""
                shots_lb.insert("end", "%s%s   %s%s%s" % (star, s.get("at", ""), what, extra, full))

        self._refresh_shot_list = refresh_shot_list

        def load(date=None):
            folder = EP.reports_dir(self._settings().get("endpoint_dir") or "")

            def work():
                try:
                    rep = EP.read_day_timeline(folder, pc, date)
                except Exception as e:  # noqa: BLE001
                    rep = {"error": str(e), "apps": [], "days": []}
                self.q.put(("call", lambda: show(rep)))
            import threading
            threading.Thread(target=work, daemon=True).start()

        def show(rep):
            days = rep.get("days") or []
            if days and not daysel["values"]:
                daysel["values"] = ["%s-%s-%s" % (d[:4], d[4:6], d[6:]) for d in days]
                if days:
                    daysel.current(0)
            tv.delete(*tv.get_children())
            shots_now = rep.get("shots", [])
            if rep.get("error") or not rep.get("samples"):
                # There may be NO activity timeline yet (needs someone at the keyboard + agent 2.8.0+) but STILL
                # have screenshots - show them instead of a blank panel (Rakesh, 14 Dec: screenshots not showing).
                summ.set("No activity timeline for %s yet (it records while someone is at the PC). "
                         "%d screenshot(s) on file for this day." % (pc, len(shots_now)))
                self._daytl_shots = shots_now
                refresh_shot_list()
                shots_var.set("%d screenshot(s) that day. Double-click one to open it (★ = kept)." % len(shots_now))
                return
            p = rep.get("productivity", {})
            summ.set("%s on %s:  working %d min, idle %d min, off %d min  (working %d%% of the time it was on; "
                     "first seen %s, last %s).\nProductivity: work %d%% | personal %d%% | neutral %d%%."
                     % (pc, rep.get("date", ""), rep.get("active_min", 0), rep.get("idle_min", 0),
                        rep.get("off_min", 0), rep.get("working_pct", 0), rep.get("first", ""), rep.get("last", ""),
                        p.get("work_pct", 0), p.get("personal_pct", 0), p.get("neutral_pct", 0)))
            for a in rep.get("apps", []):
                tv.insert("", "end", values=(a.get("app", ""), a.get("site", ""), a.get("active_min", 0),
                                             a.get("idle_min", 0), a.get("sessions", 0), a.get("verdict", "")))
            shots = rep.get("shots", [])
            self._daytl_shots = shots
            refresh_shot_list()
            shots_var.set("%d screenshot(s) that day. Double-click one to open it (★ = kept). Capture is every ~1 min "
                          "while someone is active, plus on demand (the on-demand one is full resolution). Routine "
                          "shots are small and auto-delete after 7 days unless you press \"Keep\". They are stored "
                          "only on this IT PC - never left on the user's machine." % len(shots))

        daysel.bind("<<ComboboxSelected>>", lambda e: load(daysel.get().replace("-", "")))
        load()

    def _fix_track(self, pcs, label):
        """Start (or add to) the fix-progress bar: watch each PC until it re-reports after now, meaning its agent
        has applied the fix and sent fresh findings. Shows a live bar instead of a dead one-line message."""
        import time as _t
        now = _t.time()
        pcs = [str(p).upper() for p in pcs if p and str(p).upper() != "ALL"]
        if not pcs:
            # "ALL" fix: watch every PC that is currently reporting.
            try:
                rows = getattr(self, "_livepcs_last", []) or []
                pcs = [str(r.get("pc")).upper() for r in rows if r.get("agent") and not r.get("agent_old")]
            except Exception:  # noqa: BLE001
                pcs = []
        if not pcs:
            return
        if not getattr(self, "_fix_watch", None):
            self._fix_watch = {}
        for pc in pcs:
            self._fix_watch[pc] = (now, label)
        self._fix_watch_started = now
        self._fix_total = len(self._fix_watch)
        try:
            self._fixprog.pack(fill="x", pady=(6, 2))
        except Exception:  # noqa: BLE001
            pass
        self._fix_tick()

    def _fix_tick(self):
        """Update the fix-progress bar. The disk read (newest_report_times scans every report file, which with
        many PCs + thousands of screenshots is slow) runs OFF the UI thread so the window never freezes while a
        fix is in progress (Rakesh, 15 Dec: progress bar shows but app is Not Responding). The UI is only touched
        in the callback _fix_apply()."""
        watch = getattr(self, "_fix_watch", None)
        if not watch:
            return
        keys = list(watch.keys())

        def work():
            try:
                folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
                return EP.newest_report_times(folder, keys)
            except Exception:  # noqa: BLE001
                return {}
        self._run_bg(work, done=self._fix_apply, busy="")   # silent: the progress bar already shows state

    def _fix_apply(self, newest):
        """Runs on the UI thread with the freshly-read report times - fast, no disk work here."""
        import time as _t
        watch = getattr(self, "_fix_watch", None)
        if not watch:
            return
        newest = newest or {}
        now = _t.time()
        done, pending, stuck = 0, [], []
        for pc, (queued, _label) in list(watch.items()):
            rep = newest.get(pc, 0)
            if rep and rep >= queued - 2:           # re-reported after we queued the fix => applied
                done += 1
            elif now - queued > 360:                # ~6 min with no fresh report => likely slow / needs a look
                stuck.append(pc)
            else:
                pending.append(pc)
        total = max(1, getattr(self, "_fix_total", len(watch)))
        try:
            self.fix_pb["value"] = int(100 * done / total)
        except Exception:  # noqa: BLE001
            pass
        elapsed = now - getattr(self, "_fix_watch_started", now)
        if pending:
            eta = max(1, int((2 * 60 - min(elapsed, 110)) / 60) + 1)
            self.fix_prog_var.set("Fixing %d PCs:  %d done, %d in progress%s  -  about %d min left"
                                  % (total, done, len(pending),
                                     (", %d need a closer look" % len(stuck)) if stuck else "", eta))
            self.after(5000, self._fix_tick)        # schedule the NEXT off-thread read; UI stays free meanwhile
        elif stuck and done + len(stuck) >= total:
            self.fix_pb["value"] = 100
            self.fix_prog_var.set("Fixed %d of %d. %d did not report back (may be off, slow, or need a restart): %s"
                                  % (done, total, len(stuck), ", ".join(sorted(stuck)[:6])))
            self._fix_watch = {}
        else:
            self.fix_pb["value"] = 100
            self.fix_prog_var.set("Done - fixed %d PC(s). The list refreshes as each re-checks itself." % done)
            self._fix_watch = {}
            self.after(8000, lambda: self._fixprog.pack_forget())
        # _livepcs_refresh already does its heavy read off the UI thread and is self-guarded, so it is safe here.
        try:
            self._livepcs_refresh()
        except Exception:  # noqa: BLE001
            pass

    def _livepcs_fix_one(self, pc, job, label):
        from tkinter import messagebox
        warn = self._FIX_WARN.get(job)
        if warn and not messagebox.askyesno(APP, "%s on %s?\n\n%s\n\nContinue?" % (label, pc, warn)):
            return False
        try:
            self.queue_agent_want(pc, job, True)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not queue the fix: %s" % e)
            return False
        try:
            self._fix_track([pc], label)       # show the live progress bar instead of a dead one-line message
        except Exception:  # noqa: BLE001 - the Computers page may not be built (Troubleshoot calls this too)
            pass
        return True

    def _livepcs_scan_all(self, what):
        """Queue a Quick or Full scan for every reporting PC (Rakesh, 3 Dec). Quick = light event-viewer /
        health / usage read, finishes in seconds. Full = deep every-file + hidden-process + image-check scan,
        several minutes, and the only time the heavy work runs - it never runs on its own any more, which is
        what froze the PCs. Each agent picks the job up over the LAN within ~5 min and runs it once."""
        from tkinter import messagebox
        label = "Quick scan" if what == "quickscan" else "Full scan"
        if what == "fullscan":
            what = self._ask_scan_depth("every PC")
            if not what:
                return
        n = 0
        try:
            for pc in list(self._livepcs_rows.keys()):
                self.queue_agent_want(pc, what, True)
                n += 1
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not queue the scan: %s" % e)
            return
        if n == 0:
            self.queue_agent_want("ALL", what, True)
        pcs = list(self._livepcs_rows.keys())
        if pcs:
            self._scan_progress(pcs, "Deep scan + clean" if "fullscan" in what else label)
        else:
            messagebox.showinfo(APP, "%s queued for all PCs. Each runs it within ~5 minutes and the results "
                                "appear here and in the phone app." % label)

    def _scan_progress(self, pcs, label, per_pc_s=300):
        """A progress bar with an approximate time for a fleet scan/fix (Rakesh, 14 Dec). Agents pick the job up and
        report within ~5 min, so we poll each PC's last scan time and count how many have a FRESH result since we
        started. Shows 'X of N done' + a bar + an ETA, and closes itself when all are in or the time runs out."""
        import tkinter as tk
        from tkinter import ttk
        folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
        pcs = [p for p in pcs if p]
        total = len(pcs)
        started = time.time()
        budget = max(per_pc_s, 330)                       # give the slowest agent its ~5 min pickup window
        w = tk.Toplevel(self)
        w.title("%s - %s" % (APP, label))
        w.geometry("460x170")
        w.transient(self)
        ttk.Label(w, padding=(14, 12), justify="left",
                  text="%s is running on %d PC(s).\nEach agent picks it up and reports within about 5 minutes."
                       % (label, total)).pack(anchor="w")
        pbar = ttk.Progressbar(w, mode="determinate", maximum=total, length=420)
        pbar.pack(padx=14, pady=(0, 6))
        msg = tk.StringVar(value="Waiting for the first PC to finish...")
        ttk.Label(w, textvariable=msg, foreground="#475569", padding=(14, 0)).pack(anchor="w")
        bf = ttk.Frame(w, padding=(14, 8))
        bf.pack(fill="x")
        state = {"stop": False}
        ttk.Button(bf, text="Run in background", command=lambda: (state.__setitem__("stop", True), w.destroy())).pack(side="right")

        def poll():
            if state["stop"]:
                return
            done = 0
            for pc in pcs:
                try:
                    sc = EP.last_scan(folder, pc)
                except Exception:  # noqa: BLE001
                    sc = {}
                # a scan counts as done when its latest scan row says 'done'
                if sc and "done" in (sc.get("status", "") or "").lower():
                    done += 1
            pbar["value"] = done
            elapsed = time.time() - started
            left = max(0, budget - elapsed)
            if done >= total:
                msg.set("Done - all %d PC(s) finished. Open 'Deleted / quarantined' to see what was removed." % total)
                try:
                    if core.IS_WIN:
                        import winsound
                        winsound.MessageBeep(winsound.MB_OK)
                except Exception:  # noqa: BLE001
                    pass
                self.after(2500, w.destroy)
                return
            if elapsed >= budget:
                msg.set("%d of %d finished so far. The rest will report as their agents run - "
                        "check 'Deleted / quarantined' shortly." % (done, total))
                self.after(4000, w.destroy)
                return
            msg.set("%d of %d finished   ·   about %d min left" % (done, total, int(left / 60) + 1))
            self.after(5000, poll)
        self.after(1500, poll)

    def _livepcs_fix_everything(self):
        """One button that does the two things Rakesh asked for (2 Dec): (1) tell EVERY reporting PC to run its
        safe self-fixes now (System Protection back on + restore point, agent self-heal, Windows Update back on)
        by queueing a 'fix-now' job for ALL, which every agent picks up over the LAN within ~2 minutes; and
        (2) push the newest agent to every PC so the old ones that can't self-update get current (which also
        clears the old agent's false-positive warnings). The fixes reach even PCs the admin share can't, because
        they travel over the same LAN channel the agents already use to report."""
        from tkinter import messagebox
        # Read the PC list OFF the UI thread (live_pcs scans every report file - slow with many PCs + screenshots,
        # and used to freeze the app before the confirm dialog). Everything heavy here runs in the background;
        # the UI stays usable throughout (Rakesh, 15 Dec: app Not Responding while fixing).
        def work():
            try:
                return EP.live_pcs(EP.default_dirs(self._settings().get("endpoint_dir") or ""))
            except Exception:  # noqa: BLE001
                return []

        def after_read(rows):
            old = [r for r in (rows or []) if r.get("agent_old")]
            modern = [r for r in (rows or []) if not r.get("agent_old") and r.get("agent")]
            msg = ("Fix everything + update agents\n\n"
                   "%d PC(s) on the current agent will run EVERY safe fix within ~2 minutes "
                   "(free CPU/RAM, clean & check disk, fix slow/hang, security hardening, blue-screen repair, "
                   "System Protection on, Windows Update on, agent repaired).\n\n" % len(modern))
            if old:
                msg += ("%d PC(s) are still on an OLD agent. The app will set them up to install the current agent "
                        "by themselves at their next login - nothing to run on them.\n\n" % len(old))
            msg += "Continue?"
            if not messagebox.askyesno(APP, msg):
                return
            # Queue the full fix for all current-agent PCs (reaches every 2.3.2+ agent over the LAN).
            self.queue_agent_want("ALL", "fix-all", True)
            self._log_event("info", "Queued 'fix everything' for %d current-agent PC(s); %d old PC(s) will be set "
                            "up to self-install." % (len(modern), len(old)), "Agent")
            try:
                self._fix_track([r.get("pc") for r in modern], "Fix everything")
            except Exception:  # noqa: BLE001
                pass
            self.livepcs_count.set("")
            # Push / set up the agent on every PC that needs it - runs off the UI thread itself.
            self._livepcs_update_all(_from_fix_all=True)

        self.var_status.set("Checking which PCs can be fixed... (you can keep using the app)")
        self._run_bg(work, done=after_read)

    def _mac_for_pc(self, ip, name=None):
        """Best MAC we know for a PC, so we can Wake-on-LAN it. Looks in the scanned devices (by IP, then name),
        then falls back to the MAC the agent reported in its last details. Returns '' if unknown."""
        try:
            for d in (getattr(self, "devices", []) or []):
                if ip and d.get("ip") == ip and d.get("mac"):
                    return d.get("mac")
            if name:
                for d in (getattr(self, "devices", []) or []):
                    if (d.get("name") or "").upper() == name.upper() and d.get("mac"):
                        return d.get("mac")
        except Exception:  # noqa: BLE001
            pass
        # fall back to the adapter MAC the agent last reported for this PC
        try:
            folder = EP.reports_dir(self._settings().get("endpoint_dir") or "")
            for rec in EP.read_reports(folder):
                if (rec.get("hostname") or "").upper() == (name or "").upper() or rec.get("ip") == ip:
                    for a in (rec.get("adapters") or []):
                        if isinstance(a, dict) and not a.get("wifi") and a.get("mac"):
                            return a.get("mac")
        except Exception:  # noqa: BLE001
            pass
        return ""

    def _watchdog_log_window(self):
        """Rakesh, 25 Dec 10:18: visible per-PC log of what the watchdog tried, why it failed
        (unreachable / SMB blocked / WinRM blocked) and what succeeded - no guessing."""
        import tkinter as tk
        from tkinter import ttk
        w = tk.Toplevel(self); w.title("%s - Watchdog log" % APP); w.geometry("900x480")
        ttk.Label(w, padding=(10, 8), foreground="#5b21b6",
                  text="Every revival attempt the background watchdog has made. Runs every 10 min "
                       "on stale-but-online PCs. Newest first.").pack(anchor="w")
        cols = ("at", "pc", "result", "detail")
        tv = ttk.Treeview(w, columns=cols, show="headings")
        for c, (h, width) in zip(cols, [("Time", 80), ("PC", 140), ("Result", 100), ("Detail", 560)]):
            tv.heading(c, text=h); tv.column(c, width=width)
        tv.pack(fill="both", expand=True, padx=10, pady=8)
        def fill():
            for c in tv.get_children(): tv.delete(c)
            for row in getattr(self, "watchdog_log", []):
                tag = row["result"]
                tv.insert("", "end", values=(row["at"], row["pc"], row["result"], row["detail"]), tags=(tag,))
            tv.tag_configure("revived", foreground="#047857")
            tv.tag_configure("failed", foreground="#b91c1c")
            tv.tag_configure("unreachable", foreground="#6b7280")
        ttk.Button(w, text="Refresh", command=fill).pack(side="left", padx=10, pady=(0, 10))
        ttk.Button(w, text="Close", command=w.destroy).pack(side="right", padx=10, pady=(0, 10))
        fill()

    def _auto_update_fleet(self):
        """Rakesh, 25 Dec 09:58: 'no manual cmds, everything auto'. One click updates every PC
        in the fleet with zero user action on the target PCs. Two parallel strategies:

        (A) Queue 'update-now' for every PC that IS reporting - 2.3.2+ agents poll this within
            ~2 min and self-update over LAN/HTTP via /api/agent-dist.

        (B) For PCs that are stale (not reporting) or on pre-2.3.2 agents: SMB push from THIS
            IT PC to \\<PC>\\C$\\ProgramData\\NetworkDoctor\\agent\\networkdoctor-agent.ps1 and
            schtasks /Create /S \\<PC> /SC ONCE /ST <now+1min> /TN NetworkDoctor_Update /TR
            'powershell -File ... -Mode update' /F /RU SYSTEM, then schtasks /Run. Admin creds
            on this IT PC (Rakesh is IT Exec) cover the workgroup. PCs that refuse SMB are listed
            as 'needs physical access' - the only honest answer for a PC with the firewall closed.

        No input required. Runs off the UI thread. Progress + per-PC result in the status bar."""
        from tkinter import messagebox
        import subprocess, pathlib, os as _os
        def work():
            try:
                rows = EP.live_pcs(EP.default_dirs(self._settings().get("endpoint_dir") or ""))
            except Exception:
                rows = []
            # (A) queue update-now for everyone - cheap, idempotent, picked up by 2.3.2+
            queued = 0
            for r in rows:
                nm = (r.get("pc") or "").strip()
                if nm:
                    try:
                        self.queue_agent_want(nm, "update-now", True)
                        queued += 1
                    except Exception:
                        pass
            # (B) SMB push for stale/too-old. The payload is our bundled 2.9.52 agent file.
            try:
                from nd_agent import FILES
                payload = FILES.get("networkdoctor-agent.ps1", "")
            except Exception:
                payload = ""
            if not payload:
                return {"queued": queued, "pushed": 0, "refused": [], "note": "agent payload missing"}
            # Decide who needs the SMB push: not reporting, OR reporting an agent < 2.3.2.
            def too_old(v):
                try:
                    parts = [int(x) for x in str(v).split(".")[:3]]
                    while len(parts) < 3: parts.append(0)
                    return parts < [2, 3, 2]
                except Exception:
                    return True
            needs_push = [r for r in rows
                          if not (r.get("reporting") or "").lower().startswith("yes")
                          or too_old(r.get("agent"))]
            pushed, refused = 0, []
            # Stage the payload once in TEMP so every target reads from the same file.
            tmp = pathlib.Path(_os.environ.get("TEMP", "/tmp")) / "nd-agent-push.ps1"
            try:
                tmp.write_text(payload, encoding="utf-8")
            except Exception:
                return {"queued": queued, "pushed": 0, "refused": [r.get("pc") for r in needs_push],
                        "note": "couldn't stage agent for push"}
            for r in needs_push:
                nm = (r.get("pc") or "").strip()
                if not nm:
                    continue
                dst_dir = f"\\\\{nm}\\C$\\ProgramData\\NetworkDoctor\\agent"
                dst = f"{dst_dir}\\networkdoctor-agent.ps1"
                try:
                    # Copy the file. If SMB is open to this IT PC's creds, succeeds silently.
                    pathlib.Path(dst_dir).mkdir(parents=True, exist_ok=True)
                    import shutil
                    shutil.copyfile(str(tmp), dst)
                    # Schedule a one-shot task on the target to run the update.
                    tr = (r'powershell.exe -NoProfile -ExecutionPolicy Bypass -File '
                          r'"C:\ProgramData\NetworkDoctor\agent\networkdoctor-agent.ps1" -Mode update')
                    subprocess.run(
                        ["schtasks", "/Create", "/S", nm, "/SC", "ONCE", "/ST", "00:00",
                         "/TN", "NetworkDoctor_Update", "/TR", tr, "/F", "/RU", "SYSTEM"],
                        capture_output=True, timeout=20)
                    subprocess.run(["schtasks", "/Run", "/S", nm, "/TN", "NetworkDoctor_Update"],
                                   capture_output=True, timeout=20)
                    pushed += 1
                except Exception:
                    refused.append(nm)
            return {"queued": queued, "pushed": pushed, "refused": refused, "note": ""}

        def after(res):
            msg = f"Queued update-now for {res['queued']} reporting PC(s).\n"
            if res.get('pushed'):
                msg += f"SMB-pushed and triggered on {res['pushed']} stale/too-old PC(s).\n"
            if res.get('refused'):
                tail = ", ".join(res['refused'][:8]) + (" ..." if len(res['refused']) > 8 else "")
                msg += (f"\n{len(res['refused'])} PC(s) refused SMB "
                        "(firewall closed / offline / wrong creds): " + tail +
                        ".\nThose need WoL + another retry, or a physical visit.")
            if res.get('note'):
                msg += "\n\nNote: " + res['note']
            messagebox.showinfo(APP, msg)

        self.var_status.set("Auto-updating fleet (queue + SMB push)...")
        self._run_bg(work, done=after)

    def _agent_revival_loop(self):
        """Rakesh, 25 Dec 10:18: 'make watchdog more better in case of IP change or anything else'.
        Hardened revival loop. Every 10 min, for each stale-but-online PC, tries multiple reach
        paths in order and logs each attempt so Rakesh can see what worked / what didn't.

        Reach paths per PC (first success wins):
          1. Hostname via DNS/NetBIOS   - works even if DHCP gave the PC a new IP
          2. Last-known IP              - works if DNS is broken but the lease held
          3. ARP-table MAC match        - finds the PC by its known MAC on a new IP

        Revival paths per PC (tries all - redundancy):
          A. SMB file copy + schtasks   - the standard path
          B. WinRM Invoke-Command       - when SMB is blocked but WinRM open (many Win11 PCs)
          C. Queue update-now           - picked up by any surviving agent on next poll

        Every attempt logged to self.watchdog_log (visible in Diagnose > Watchdog log) so you
        see per-PC why a revival succeeded or failed instead of guessing."""
        import time as _t, subprocess, pathlib, os as _os, shutil, socket
        from datetime import datetime
        self.watchdog_log = getattr(self, "watchdog_log", [])

        def logrow(pc, result, detail):
            self.watchdog_log.insert(0, {
                "at": datetime.now().strftime("%H:%M:%S"),
                "pc": pc, "result": result, "detail": detail,
            })
            self.watchdog_log = self.watchdog_log[:200]

        def reachable_target(name, last_ip, mac):
            """Return a (target, how) tuple of the first reach path that pings OK, or (None, why)."""
            tried = []
            # 1) hostname -> fresh IP via DNS/NetBIOS
            try:
                fresh = socket.gethostbyname(name)
                tried.append(f"dns={fresh}")
                if subprocess.run(["ping", "-n", "1", "-w", "800", fresh],
                                  capture_output=True, timeout=5).returncode == 0:
                    return name, f"dns -> {fresh}"
            except Exception:
                tried.append("dns=fail")
            # 2) last-known IP
            if last_ip:
                tried.append(f"last={last_ip}")
                try:
                    if subprocess.run(["ping", "-n", "1", "-w", "800", last_ip],
                                      capture_output=True, timeout=5).returncode == 0:
                        return name, f"last-ip -> {last_ip}"
                except Exception:
                    pass
            # 3) ARP-table MAC match (handles DHCP-changed IP when DNS is also stale)
            if mac:
                try:
                    arp = subprocess.run(["arp", "-a"], capture_output=True, timeout=5, text=True)
                    for line in arp.stdout.splitlines():
                        if mac.replace(":", "-").lower() in line.lower() \
                                or mac.replace("-", ":").lower() in line.lower():
                            parts = line.split()
                            if parts and parts[0].count(".") == 3:
                                found = parts[0]
                                tried.append(f"arp={found}")
                                if subprocess.run(["ping", "-n", "1", "-w", "800", found],
                                                  capture_output=True, timeout=5).returncode == 0:
                                    return name, f"arp-mac -> {found}"
                except Exception:
                    tried.append("arp=fail")
            return None, "unreachable (" + ", ".join(tried) + ")"

        while True:
            try:
                _t.sleep(600)
                try:
                    rows = EP.live_pcs(EP.default_dirs(self._settings().get("endpoint_dir") or ""))
                except Exception:
                    continue
                now = datetime.now()
                def age_min(r):
                    ls = r.get("last_seen") or r.get("newest") or ""
                    try:
                        t = datetime.fromisoformat(ls.replace("Z", "+00:00").split("+")[0].strip())
                        return (now - t).total_seconds() / 60
                    except Exception:
                        return 99999
                stale = [r for r in rows if age_min(r) > 60 and (r.get("pc") or "").strip()]
                if not stale:
                    continue
                try:
                    from nd_agent import FILES
                    payload = FILES.get("networkdoctor-agent.ps1", "")
                except Exception:
                    payload = ""
                if not payload:
                    continue
                tmp = pathlib.Path(_os.environ.get("TEMP", "/tmp")) / "nd-agent-revive.ps1"
                try:
                    tmp.write_text(payload, encoding="utf-8")
                except Exception:
                    continue
                revived = 0
                for r in stale:
                    nm = (r.get("pc") or "").strip()
                    ip = (r.get("ip") or "").strip()
                    mac = (r.get("mac") or self._mac_for_pc(ip, nm) if hasattr(self, "_mac_for_pc") else "") or ""
                    target, how = reachable_target(nm, ip, mac)
                    if not target:
                        logrow(nm, "unreachable", how)
                        continue
                    # Also queue update-now (path C) - if the dead agent happens to revive on its
                    # own, this nudges it to the newest version at the same time.
                    try: self.queue_agent_want(nm, "update-now", True)
                    except Exception: pass
                    paths_tried = []
                    ok_detail = ""
                    # Path A: SMB copy + schtasks (hostname-addressed, so DHCP changes don't matter)
                    try:
                        dst_dir = f"\\\\{target}\\C$\\ProgramData\\NetworkDoctor\\agent"
                        pathlib.Path(dst_dir).mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(str(tmp), f"{dst_dir}\\networkdoctor-agent.ps1")
                        tr = (r'powershell.exe -NoProfile -ExecutionPolicy Bypass -File '
                              r'"C:\ProgramData\NetworkDoctor\agent\networkdoctor-agent.ps1" '
                              r'-Mode background')
                        subprocess.run(
                            ["schtasks", "/Create", "/S", target, "/SC", "MINUTE", "/MO", "1",
                             "/TN", "NetworkDoctor_Agent", "/TR", tr, "/F", "/RU", "SYSTEM"],
                            capture_output=True, timeout=20, check=True)
                        subprocess.run(["schtasks", "/Run", "/S", target, "/TN", "NetworkDoctor_Agent"],
                                       capture_output=True, timeout=20)
                        ok_detail = f"SMB+schtasks via {how}"
                    except Exception as e:
                        paths_tried.append(f"SMB failed: {type(e).__name__}")
                    # Path B: WinRM Invoke-Command - works when SMB is firewalled but WinRM open
                    if not ok_detail:
                        try:
                            ps = ('powershell.exe -NoProfile -Command "Invoke-Command -ComputerName '
                                  + target + ' -ScriptBlock {Start-ScheduledTask -TaskName '
                                  r"'NetworkDoctor_Agent'" + '}"')
                            r2 = subprocess.run(ps, shell=True, capture_output=True, timeout=20)
                            if r2.returncode == 0:
                                ok_detail = f"WinRM Start-ScheduledTask via {how}"
                            else:
                                paths_tried.append("WinRM failed")
                        except Exception:
                            paths_tried.append("WinRM n/a")
                    if ok_detail:
                        revived += 1
                        logrow(nm, "revived", ok_detail)
                    else:
                        logrow(nm, "failed", how + "; " + "; ".join(paths_tried))
                if revived:
                    try:
                        self._log_event("info",
                            f"Watchdog: revived {revived}/{len(stale)} stale PC(s). See Diagnose > Watchdog log for details.",
                            "Agent")
                    except Exception:
                        pass
            except Exception:
                pass

    def _wake_stale_and_update(self):
        """Rakesh, 24 Dec: Diagnose window shows 15+ PCs 'not reporting' for days with old agents
        (2.3.0, 2.7.8 ... 2.9.50). Fix-everything+update can't reach them because they're offline
        or asleep. This fires WoL at the last-known MAC of each stale PC (sleeping Dell/HP office
        boxes nearly all have WoL enabled by default), then queues an agent update so the moment
        they wake they pull the latest 2.9.52 instead of running their old code. Non-reporting PCs
        with no WoL support will still need a physical visit; they're listed in the status line."""
        from tkinter import messagebox
        def work():
            try:
                return EP.live_pcs(EP.default_dirs(self._settings().get("endpoint_dir") or ""))
            except Exception:
                return []
        def after(rows):
            stale = [r for r in (rows or []) if not (r.get("reporting") or "").lower().startswith("yes")]
            if not stale:
                messagebox.showinfo(APP, "No stale PCs - every PC is currently reporting.")
                return
            woken, unreachable = 0, []
            for r in stale:
                ip = (r.get("ip") or "").strip()
                nm = (r.get("pc") or "").strip()
                try:
                    if self._wake_pc(ip, nm):
                        woken += 1
                    else:
                        unreachable.append(nm or ip)
                    # Queue an update for this PC so when it comes online, its next check-in pulls 2.9.52.
                    if nm:
                        self.queue_agent_want(nm, "update-agent", True)
                except Exception:
                    unreachable.append(nm or ip)
            msg = ("Sent WoL to %d of %d stale PC(s) and queued the agent update for all.\n\n"
                   "Woken PCs will install agent 2.9.52 on their first boot." % (woken, len(stale)))
            if unreachable:
                tail = ", ".join(unreachable[:8]) + (" ..." if len(unreachable) > 8 else "")
                msg += ("\n\n%d PC(s) have no known MAC (never scanned on the LAN, or roaming): "
                        "%s. These need a physical check / power-on." % (len(unreachable), tail))
            messagebox.showinfo(APP, msg)
            self.var_status.set("WoL sent to %d stale PC(s); update queued." % woken)
        self.var_status.set("Checking the fleet... (you can keep using the app)")
        self._run_bg(work, done=after)

    def _wake_pc(self, ip, name=None):
        """Send a Wake-on-LAN magic packet to a (probably sleeping) PC so it wakes and then self-updates / runs the
        queued job - no one has to walk to it (Rakesh, 12 Dec). Returns 1 if a packet was sent, else 0. Needs the
        PC's network card to have WoL enabled (most office desktops do); harmless when it isn't."""
        mac = self._mac_for_pc(ip, name)
        if not mac:
            return 0
        try:
            pre = self.net.split("/")[1] if getattr(self, "net", "") and "/" in self.net else 24
            NT.wake_on_lan(mac, self.lip, int(pre), ip)
            return 1
        except Exception:  # noqa: BLE001
            return 0

    def _livepcs_update_all(self, _from_fix_all=False):
        """One click: push the newest agent to EVERY online Windows PC over the admin share, so old agents
        (2.2.0/2.3.0 that can't self-update) jump onto the self-updating build in one pass - no visiting any PC
        and no auto-deploy opt-in needed (Rakesh, 2 Dec: 'update all agent at once'). After this, every PC
        self-updates by itself. Runs off the UI thread; reuses the same admin login and deploy_all as the Setup
        button. Guest devices are fine to include here - the user asked for all - but we still only target
        Windows PCs the scan found online."""
        from tkinter import messagebox
        creds = DP.admin_creds(self._settings().get("admin_logins") or [])
        # Does ANY PC genuinely need the admin-share push? Only agents OLDER than the self-update floor do; every PC
        # already on a self-updating agent gets the new version over the LAN with NO admin password. So check this
        # FIRST and don't nag for an admin login when every agent is already current (Rakesh, 17 Dec: "agent is
        # already on all PCs, why ask admin login again"). Publish the newest agent so self-updaters can pull it,
        # queue update-now for them, and only ask for admin if a truly-old agent remains.
        try:
            folder0 = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
            live0 = {(_r.get("pc") or "").upper(): _r for _r in EP.live_pcs(folder0)}
        except Exception:  # noqa: BLE001
            live0 = {}
        old_agents = []
        for t in DP.windows_targets(getattr(self, "devices", []) or []):
            r = live0.get((t.get("name") or "").upper())
            cur = EP._ver_tuple(r.get("agent")) if r and r.get("agent") else None
            if cur is not None and cur < EP.SELF_UPDATE_FLOOR:
                old_agents.append(t.get("name"))
        if not creds and not old_agents:
            # Nothing needs an admin push - everything self-updates over the LAN. Just do the LAN nudge quietly.
            try:
                nd_agent.publish(self._settings().get("endpoint_dir") or "")
                for t in DP.windows_targets(getattr(self, "devices", []) or []):
                    try: self.queue_agent_want(t.get("name"), "update-now", True)
                    except Exception: pass  # noqa: BLE001
            except Exception:  # noqa: BLE001
                pass
            if not _from_fix_all:
                messagebox.showinfo(APP, "All agents are already current (2.9.46) and self-updating - no admin login "
                                         "needed. Any new version is pulled automatically over the network.")
            return
        if not creds:
            # Some genuinely OLD agents (below the self-update floor) remain - those DO need a one-time admin push.
            msg = ("The safe self-fixes are on their way to every PC now.\n\n%d PC(s) run an OLD agent that can't "
                   "self-update (%s). To push the new agent to just those, Network Doctor needs one admin login: "
                   "Setup > 'Deploy the PC agent' > type an admin user and password > 'Save login', then press the "
                   "button again. Every other PC is already updating itself - no action needed."
                   % (len(old_agents), ", ".join([n for n in old_agents if n][:6]))
                   if _from_fix_all else
                   "%d PC(s) run an OLD agent that can't self-update (%s). To push to just those, Network Doctor needs "
                   "one admin login.\n\nOpen Setup > 'Deploy the PC agent', type an office admin user and password "
                   "once, click 'Save login', then press this button again."
                   % (len(old_agents), ", ".join([n for n in old_agents if n][:6])))
            messagebox.showinfo(APP, msg)
            return
        targets = DP.windows_targets(getattr(self, "devices", []) or [])
        if not targets:
            if not _from_fix_all:
                messagebox.showinfo(APP, "No online PCs found yet. Run a scan first, then press this again.")
            return
        # Only push to PCs that actually NEED it. A PC already on a self-updating agent (>= the self-update floor)
        # keeps itself current over the LAN and does NOT need the admin-share push - pushing to it just produces a
        # scary "could not update / request not supported" when the share is closed, even though it is already up
        # to date (Rakesh, 10 Dec: "why update only one PC when all are on 2.6.0"). So skip up-to-date PCs and only
        # target the genuinely old ones (e.g. 2.3.0) that cannot self-update. We read each PC's current agent
        # version from the latest Live PCs read.
        try:
            folder = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
            live = {(_r.get("pc") or "").upper(): _r for _r in EP.live_pcs(folder)}
        except Exception:  # noqa: BLE001
            live = {}
        # Clicking Update must UPDATE NOW, not after a wait (Rakesh, 10 Dec). Two kinds of PC, both acted on now:
        #  - A PC on a self-updating agent (>= the floor) can't take the admin-share push on a workgroup, but it
        #    polls the app every ~60s: so we QUEUE an "update-now" job for it and make sure the newest agent is
        #    published - it then updates itself within a minute, no credentials or open share needed.
        #  - A PC on a very old agent (< the floor) can't self-update at all, so it still needs the admin-share push.
        # Re-publish the newest agent first so there is definitely a newer version for the self-updaters to pull.
        try:
            nd_agent.publish(self._settings().get("endpoint_dir") or "")
        except Exception:  # noqa: BLE001
            pass
        # PCs whose Windows admin share is known dead (workgroup / "request not supported") can NEVER take the
        # C$ push - retrying them just throws the same scary error every time (Rakesh, 10 Dec: "fix this
        # permanently"). Skip them here exactly as the background auto-deploy does; they self-update over the LAN.
        dead = set(self._settings().get("deploy_dead_share_ips") or [])
        need, selfupd, skipped_dead, woke = [], 0, 0, 0
        for t in targets:
            r = live.get((t.get("name") or "").upper())
            cur = EP._ver_tuple(r.get("agent")) if r and r.get("agent") else None
            # A PC on a self-updating agent (>= floor) OR whose version we can't see right now (offline/stale -
            # it may well already be current) is handled over the LAN: queue "update-now" and let it apply itself
            # when it next reports. We do NOT force the admin-share push on an unknown PC - that was the source of
            # the "16 PCs: request not supported" wall, because every workgroup PC with no live row landed here.
            is_stale = bool(r and r.get("stale"))              # agent hasn't reported in 1h+ - it may just be off
            # A PC already on a SELF-UPDATING agent (>= floor) is ALWAYS handled over the LAN - never the admin-share
            # push. It fetches the new agent itself from the share and needs no admin password at all. This is true
            # whether it is live or stale: a live one gets the "update-now" nudge now; a stale one (off right now, or
            # a blank-password account that can't be reached over the network anyway) simply self-updates the next
            # time it comes online and polls. Pushing to it was pointless and produced the misleading "wrong
            # password" error on a PC that has no password / doesn't need one (Rakesh, 12 Dec: MAYANK on 2.7.3).
            if cur is None or cur >= EP.SELF_UPDATE_FLOOR:
                selfupd += 1
                try:
                    self.queue_agent_want(t.get("name") or t.get("ip"), "update-now")   # update within ~60s when it polls
                except Exception:  # noqa: BLE001
                    pass
                # If the PC is STALE it is probably asleep (modern standby after inactivity) or off. Send it a
                # Wake-on-LAN packet so it wakes on its own and then self-updates - no one has to walk to it (Rakesh,
                # 12 Dec: "if a PC is on but in sleep mode, how does it solve it"). Best-effort: works when the PC's
                # network card has WoL enabled; harmless otherwise. The queued update-now is waiting for it on wake.
                if is_stale:
                    try:
                        woke += self._wake_pc(t.get("ip"), t.get("name"))
                    except Exception:  # noqa: BLE001
                        pass
            elif t.get("ip") in dead:
                skipped_dead += 1          # genuinely old agent, but its share can't be pushed - LAN is its only way
                try:
                    self.queue_agent_want(t.get("name") or t.get("ip"), "update-now")
                except Exception:  # noqa: BLE001
                    pass
            else:
                need.append(t)         # genuinely old agent (< floor) with a share we haven't found dead yet
        self._agent_selfupd = selfupd
        if not need:
            woke_note = ("  Also sent a wake-up signal to %d sleeping/offline PC(s) so they wake and update on "
                         "their own." % woke) if woke else ""
            if not _from_fix_all:
                messagebox.showinfo(APP, "Told all %d online PC(s) to update now - each one applies it within about "
                                    "a minute (they are already on a self-updating agent, which a workgroup PC can "
                                    "only update over the LAN, not the admin share).%s Press Refresh in a minute to "
                                    "see them on %s." % (selfupd, woke_note, nd_agent.AGENT_VERSION))
            self.livepcs_count.set("Told %d PC(s) to update now%s - applies within ~1 min."
                                   % (selfupd, (", woke %d" % woke) if woke else ""))
            return
        targets = need
        if _from_fix_all:
            pass  # already confirmed in _livepcs_fix_everything; go straight to the push
        elif not messagebox.askyesno(APP, "Push the latest agent (%s) to all %d online PC(s) now, using the saved "
                                        "admin login?\n\nNothing on the PCs changes except updating the agent. "
                                        "Old agents that could not update themselves will be fixed in this one "
                                        "pass, and every PC self-updates by itself afterwards."
                                        % (nd_agent.AGENT_VERSION, len(targets))):
            return
        import tempfile
        src = tempfile.mkdtemp(prefix="nd-agent-all-")
        try:
            for name, text in nd_agent.FILES.items():
                with open(os.path.join(src, name), "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not prepare the agent files: %s" % e)
            return
        central = self._settings().get("endpoint_dir") or ""
        self.livepcs_count.set("Updating agents on %d PC(s)... this can take a minute." % len(targets))

        def work():
            def prog(i, total, res):
                self.q.put(("call", lambda: self.livepcs_count.set("Updating agents... %d of %d done" % (i, total))))
            try:
                results = DP.deploy_all(targets, creds, central, src, progress=prog)
            except Exception as e:  # noqa: BLE001
                msg = "Update failed: %s" % e        # bind now; `e` is cleared when the except block exits
                self.q.put(("call", lambda m=msg: messagebox.showerror(APP, m)))
                return
            self.q.put(("call", lambda: done(results)))

        def done(results):
            ok = sum(1 for r in results if r.get("ok"))
            fails = [r for r in results if not r.get("ok")]
            self._log_event("info", "Pushed agent %s to %d of %d online PC(s)." %
                            (nd_agent.AGENT_VERSION, ok, len(results)), "Agent")
            selfupd = getattr(self, "_agent_selfupd", 0)
            # Remember every PC whose share just refused the push, so it is NEVER retried over the share again -
            # from now on it (and "Fix everything") only queues the LAN self-update for it. This is what makes the
            # fix permanent: the "request not supported" wall cannot come back on these PCs (Rakesh, 10 Dec).
            dead = set(self._settings().get("deploy_dead_share_ips") or [])
            newly_dead = []
            for r in fails:
                detail = (r.get("detail") or "").lower()
                if any(s in detail for s in ("not supported", "access is denied", "error 1326", "error 67",
                                             "logon failure", "no logon servers", "unreachable",
                                             "network path was not found", "network name cannot be found",
                                             "system error 5", "system error 67")):
                    ip = r.get("ip")
                    if ip and ip not in dead:
                        newly_dead.append(ip)
                    if r.get("name") or ip:
                        try:
                            self.queue_agent_want(r.get("name") or ip, "update-now")  # LAN is their only route now
                        except Exception:  # noqa: BLE001
                            pass
            if newly_dead:
                dead |= set(newly_dead)
                self._settings()["deploy_dead_share_ips"] = sorted(dead)
                self._save_settings()
            # These failed PCs were on OLD agents that can't self-update, and the direct push was refused - so
            # automatically drop the one-file setup into each one's Startup folder (needs only write access), and
            # it installs the current agent by itself at next login. No command to run on any PC (Rakesh, 15 Dec:
            # "I don't need manual cmds more").
            fallbacks = [{"ip": r.get("ip"), "name": r.get("name") or r.get("ip")}
                         for r in fails if r.get("ip")]
            if fallbacks:
                try:
                    self._push_enabler_many(fallbacks, creds)
                except Exception:  # noqa: BLE001
                    pass
            self.livepcs_count.set("Agent update: %d updating over the LAN, %d pushed, %d set to install at next login."
                                   % (selfupd, ok, len(fallbacks)))
            # Reframe for the user: a workgroup PC refusing the admin-share push is EXPECTED, not an error - those
            # PCs self-update over the LAN. Only surface a problem if something truly couldn't be reached at all.
            real_fails = [r for r in fails if r.get("ip") not in dead]
            parts = []
            total_lan = selfupd + len(newly_dead)
            if total_lan:
                parts.append("%d PC(s) are updating themselves over the LAN - each applies it within about a minute. "
                             "(Workgroup PCs can only update this way, never over the Windows admin share - that is "
                             "normal, not an error.)" % total_lan)
            if ok:
                parts.append("Pushed the update directly to %d PC(s)." % ok)
            if real_fails:
                # Group the unreachable PCs by reason AND name them, so IT knows exactly WHICH PC to fix (Rakesh,
                # 12 Dec: "wrong password error but it doesn't say which PC"). Each fail record carries name/ip.
                by_reason = {}
                for f in real_fails:
                    reason = (f.get("detail") or "unreachable").strip()[:80]
                    who = f.get("name") or f.get("ip") or "?"
                    by_reason.setdefault(reason, []).append(who)
                lines = []
                for reason, pcs in sorted(by_reason.items(), key=lambda kv: -len(kv[1])):
                    names = ", ".join(sorted(set(pcs)))
                    lines.append("\n  - %s: %s" % (reason, names))
                parts.append("%d PC(s) could not be reached (they may be off right now); they will update themselves "
                             "when they next come online:" % len(real_fails)
                             + "".join(lines)
                             + "\n\nFix a 'wrong password' PC: open that PC in the list and save the right admin "
                               "login for it (Setup > Deploy the PC agent), or run the one-file setup on it once "
                               "(Setup > Deploy > 'Make 1-file setup') - after that it self-updates on its own.")
            msg = "\n\n".join(parts) or "Everything is already on the latest agent."
            messagebox.showinfo(APP, msg)
            self._livepcs_refresh()

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _tab_rca(self):
        f = self.nav.page("rca")
        self._page_header(f, "rca", "Root cause")
        top = ttk.Frame(f, padding=(0, 6))
        top.pack(fill="x")
        ttk.Button(top, text="Run root cause analysis", style="Big.TButton", command=self.run_rca).pack(side="left")
        # Rakesh, 11 Dec: "root cause do not have fix option till now". The fixer lives here now - one button auto-fixes
        # every safe alert, closes the false ones, and leaves only the real ones (same engine as the Alerts tab).
        ttk.Button(top, text="Fix everything now", style="Big.TButton",
                   command=self.fix_all_alerts).pack(side="left", padx=6)
        ttk.Button(top, text="Fixer summary & patterns", command=self.run_fix_summary).pack(side="left", padx=6)
        ttk.Button(top, text="Full screen", command=self._rca_fullscreen).pack(side="right")
        ttk.Label(top, text="Combines the scan, live monitor, router log and traffic, PLUS what the auto-fixer has "
                            "solved and the appearance patterns of each alert across all PCs.",
                  foreground="#667085").pack(side="left", padx=10)
        self.trca = text_box(f)

    def _tab_problems(self):
        f = self.nav.page("problems")
        self._page_header(f, "problems", "Problems")
        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True)
        a, b = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(a, weight=2)
        pw.add(b, weight=3)
        bar = ttk.Frame(a, padding=(0, 2))
        bar.pack(fill="x")
        ttk.Button(bar, text="Mark as known / ignore", command=self._ignore_problem).pack(side="left")
        ttk.Button(bar, text="Show / restore ignored", command=self._show_ignored_problems).pack(side="left", padx=6)
        self.tp = make_tree(a, ("sev", "count"), ("Severity", "Devices"), (100, 80), first=("Problem", 700))
        self.tp.bind("<<TreeviewSelect>>", self._show_issue)
        self.txt = text_box(b)
        self.row_issue = {}

    def _tab_checks(self):
        f = self.nav.page("checks")
        self._page_header(f, "checks", "Health checks")
        self.tc = make_tree(f, ("res", "det"), ("Result", "Details"), (100, 800), first=("Check", 300))

    def _category_page(self, key, title, cats, actions, intro=""):
        """A focused page for ONE kind of device (cameras, or PCs): the filtered list plus the buttons that only
        make sense for that kind. Keeps the big 'All devices' tab for everything and gives each team a clean
        single place to work from."""
        f = self.nav.page(key)
        self._page_header(f, key, title)
        if intro:
            ttk.Label(f, text=intro, foreground="#667085", wraplength=1100, justify="left").pack(anchor="w")
        # A wrapping button bar so the right-most actions are never clipped on a narrow window (Rakesh, 15 Dec).
        bar = nd_tabs.ButtonBar(f)
        bar.add("Tag (name, dept, owner)...", lambda k=key: self._cat_tag(k))
        for txt, cmd in actions:
            bar.add(txt, cmd)
        bar.add("Open selected in browser", lambda k=key: self._cat_open_web(k))
        bar.add("Refresh", lambda k=key: self._fill_category(k))
        tv = make_tree(f, ("ip", "mac", "vendor", "kind", "status", "notes"),
                       ("IP", "MAC address", "Vendor", "Kind", "Status", "Notes"),
                       (120, 150, 180, 120, 100, 260), first=("Name", 230), selectmode="extended", sr=True)
        tv.bind("<Double-1>", lambda e, k=key: self._cat_tag(k))
        self._cat = getattr(self, "_cat", {})
        self._cat[key] = {"tv": tv, "cats": cats, "rows": {}}

    def _fill_category(self, key):
        info = getattr(self, "_cat", {}).get(key)
        if not info:
            return
        tv = info["tv"]
        tv.delete(*tv.get_children())
        info["rows"] = {}
        devs = [d for d in self.devices if d.get("category") in info["cats"]]
        # Hide an OFFLINE ghost of a device that is actually live again under a new IP/MAC (Rakesh, 16 Dec: a camera
        # whose old .28/.133 no longer answers but is online at a new address was showing TWICE - a live row AND a
        # stale offline row). core.drop_relocated_ghosts keeps a genuinely dead device (no live twin) visible.
        devs = core.drop_relocated_ghosts(devs)

        def is_new(d):
            return bool(d.get("recent")) and d.get("online")
        # newest first, then by IP - so a camera you just added jumps to the top with a NEW mark
        for d in sorted(devs, key=lambda x: (not is_new(x), core.ip_key(x.get("ip", "")))):
            new = is_new(d)
            name = (d.get("name") or core.auto_name(d)) + ("  (NEW)" if new else "")
            kind = "DVR / NVR" if core.cctv_role(d) == "nvr" else core.AUTO_KIND.get(d.get("category"), "")
            status = "online" if d.get("online") else "offline"
            notes = list(d.get("notes") or [])
            if d.get("recent"):
                notes.insert(0, d["recent"])          # "new since .." shown in Notes
            note = "; ".join(notes)[:70]
            iid = tv.insert("", "end", text=name, tags=("new",) if new else (),
                            values=(d.get("ip", ""), d.get("mac", ""), d.get("vendor", ""),
                                    kind, status, note))
            info["rows"][iid] = d

    def _cat_open_web(self, key):
        info = getattr(self, "_cat", {}).get(key)
        if not info:
            return
        sel = info["tv"].selection()
        d = info["rows"].get(sel[0]) if sel else None
        if not d or not d.get("ip"):
            return
        import webbrowser
        webbrowser.open(f"http://{d['ip']}")

    def show_free_ips(self):
        """List every IP in the subnet that no known device uses, so the user can pick a safe address when setting
        a device's IP by hand. Conservative: an IP any device has (online or seen before) is treated as taken."""
        import ipaddress
        import tkinter as tk
        from tkinter import ttk
        try:
            net = str(ipaddress.ip_network((self.gw or "192.168.0.1") + "/24", strict=False))
        except ValueError:
            net = "192.168.0.0/24"
        used = set()
        for d in self.devices:
            if d.get("ip"):
                used.add(d["ip"])
            used.update(d.get("ips") or [])
            used.update(d.get("stale_ips") or [])
        free = core.free_ips(net, used, self.gw)
        ranges = core.collapse_ranges(free)
        w = tk.Toplevel(self)
        w.title("Free IP addresses")
        w.geometry("470x580")
        ttk.Label(w, justify="left", text=(
            f"{len(free)} free address(es) in {net} - no known device uses these.\n\n"
            "For a PERMANENT hand-typed IP, pick one OUTSIDE your router's DHCP pool so the router never hands it "
            "to someone else. If your pool is .100-.254, choose a free address below .100.")).pack(
            anchor="w", padx=10, pady=8)
        box = tk.Text(w, wrap="none", font=("Consolas", 10))
        box.pack(fill="both", expand=True, padx=10, pady=6)
        box.insert("end", "FREE RANGES\n-----------\n" + "\n".join(ranges)
                   + "\n\nALL FREE IPs\n------------\n" + "\n".join(free))
        box.configure(state="disabled")
        bar = ttk.Frame(w)
        bar.pack(fill="x", padx=10, pady=6)
        ttk.Button(bar, text="Copy all free IPs",
                   command=lambda: (self.clipboard_clear(), self.clipboard_append("\n".join(free)))).pack(side="left")
        ttk.Button(bar, text="Refresh", command=lambda: (w.destroy(), self.show_free_ips())).pack(side="left", padx=6)
        ttk.Button(bar, text="Full IP map (used + free)...", command=self.show_ip_map).pack(side="right")

    def _ip_dest(self, ip):
        """Top destination(s) this IP connects to, read from live flow data (blank if we have none). Reuses the same
        site-naming the Live monitor uses, so the names read the same across the app."""
        mon = getattr(self, "mon", None)
        if not (mon and getattr(mon, "traffic", None)):
            return ""
        try:
            rem = mon.traffic.remotes(ip)[0]
        except Exception:  # noqa: BLE001
            return ""
        if not rem:
            return ""
        rem.sort(key=lambda x: -(x[1][0] + x[1][1]))
        from collections import Counter
        sites = Counter()
        for n, ((remote, svc, proto, inbound), v) in enumerate(rem[:120]):
            try:
                info = self.orgs.cache_peek(remote)
                nm = self._site_name(ip, remote, info, svc, inbound)
            except Exception:  # noqa: BLE001
                nm = remote
            if nm:
                sites[nm] += v[0] + v[1]
        sites.pop("", None)
        return ", ".join(name for name, _ in sites.most_common(3))

    def show_ip_map(self):
        """Full IP map (Rakesh, 17 Dec): every address in the range, used AND free side by side, with the device name,
        type, MAC, maker, department, location, router port, last-seen and (for online IPs) where it connects to.
        Filter by status, search, and export the whole thing to Excel."""
        import tkinter as tk
        from tkinter import ttk
        import nd_ipmap as IM
        rows, net = IM.build_rows(self)
        for r in rows:
            if r["status"] in ("used", "this_pc", "gateway"):
                r["dest"] = self._ip_dest(r["ip"])
            else:
                r["dest"] = ""
        s = IM.summary(rows)
        w = tk.Toplevel(self)
        w.title("Full IP map - " + net)
        w.geometry("1180x660")
        top = ttk.Frame(w)
        top.pack(fill="x", padx=10, pady=8)
        ttk.Label(top, text=(f"{net}:  {s['used']} used   {s['free']} free   {s['reserved']} reserved   "
                             f"({s['total']} addresses)"), font=("Segoe UI", 11, "bold")).pack(side="left")
        var_show = tk.StringVar(value="All")
        ttk.Label(top, text="   Show:").pack(side="left")
        cb = ttk.Combobox(top, textvariable=var_show, state="readonly", width=16,
                          values=["All", "Used only", "Free only", "Reserved"])
        cb.pack(side="left", padx=4)
        var_q = tk.StringVar()
        ttk.Label(top, text="  Search:").pack(side="left")
        ent = ttk.Entry(top, textvariable=var_q, width=22)
        ent.pack(side="left", padx=4)
        cols = [c[0] for c in IM.COLUMNS]
        tv = nd_tabs.UI["make_tree"](w, tuple(cols), tuple(c[1] for c in IM.COLUMNS),
                                     tuple(c[2] for c in IM.COLUMNS), first=None, search=False)

        def fill(*_a):
            tv.delete(*tv.get_children())
            show = var_show.get()
            q = (var_q.get() or "").strip().lower()
            for r in rows:
                if show == "Used only" and r["status"] not in ("used", "this_pc", "gateway"):
                    continue
                if show == "Free only" and r["status"] != "free":
                    continue
                if show == "Reserved" and r["status"] != "reserved":
                    continue
                vals = tuple(str(r.get(k, "")) for k in cols)
                if q and q not in " ".join(vals).lower():
                    continue
                tag = ("off",) if r["status"] == "free" else ("ok",) if r["status"] in ("used", "this_pc") else ()
                tv.insert("", "end", values=vals, tags=tag)
            try:
                tv.tag_configure("off", foreground="#98a2b3")
                tv.tag_configure("ok", foreground="#1f7a3d")
            except Exception:  # noqa: BLE001
                pass

        cb.bind("<<ComboboxSelected>>", fill)
        ent.bind("<KeyRelease>", fill)
        fill()
        bar = ttk.Frame(w)
        bar.pack(fill="x", padx=10, pady=6)
        ttk.Button(bar, text="Export to Excel", style="Big.TButton",
                   command=lambda: self._ip_map_export(rows, net)).pack(side="left")
        ttk.Button(bar, text="Refresh", command=lambda: (w.destroy(), self.show_ip_map())).pack(side="left", padx=6)
        ttk.Label(bar, text="  Green = used, grey = free. Export gives the full sheet.",
                  foreground="#667085").pack(side="left")

    def _ip_map_export(self, rows, net):
        from tkinter import filedialog, messagebox
        import nd_ipmap as IM
        try:
            import nd_xlsx
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Excel export needs the spreadsheet helper: %s" % e)
            return
        path = filedialog.asksaveasfilename(defaultextension=".xlsx",
                                            initialfile="ip-map-" + net.replace("/", "_") + ".xlsx",
                                            filetypes=[("Excel", "*.xlsx")])
        if not path:
            return
        data = IM.export_rows_for_excel(rows)
        headers = [h for _k, h, _w in IM.COLUMNS]
        keys = [k for k, _h, _w in IM.COLUMNS]
        widths = [w // 7 or 12 for _k, _h, w in IM.COLUMNS]
        try:
            nd_xlsx.write(path, headers, [[row.get(k, "") for k in keys] for row in data],
                          widths=widths, sheet="IP map")
            messagebox.showinfo(APP, "Saved the full IP map to:\n%s" % path)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not save the Excel file: %s" % e)

    # ---------------------------------------------------------------- Remote desktop (Rakesh, 17 Dec)
    def open_remote_desktop(self, pc=None):
        """Open the remote-desktop window for a PC: live screen, and (only if the PC is on the allow-list and you
        turn Control on) mouse + keyboard, file send/receive and a remote 'Fix my PC'. Everything is session-token
        + report-key authenticated and written to the audit log; the controlled PC shows a banner."""
        import tkinter as tk
        from tkinter import ttk, messagebox, filedialog
        import base64
        if getattr(self, "rd", None) is None:
            messagebox.showinfo(APP, "Turn on the phone link / PC reports first (Setup) - remote desktop uses that "
                                      "same secure channel.")
            return
        if not pc:
            # ask which PC: the live PCs that have an agent
            pcs = sorted({(d.get("name") or "").strip() for d in self.devices
                          if (d.get("name") or "").strip()} | set(self.rd.allowed_list()))
            if not pcs:
                messagebox.showinfo(APP, "No PCs found yet. Scan first, or install the agent on the PC.")
                return
            win = tk.Toplevel(self)
            win.title("Remote desktop - pick a PC")
            win.geometry("320x120")
            ttk.Label(win, text="Which PC do you want to connect to?", padding=8).pack(anchor="w")
            var = tk.StringVar(value=pcs[0])
            ttk.Combobox(win, textvariable=var, values=pcs, state="readonly", width=30).pack(padx=8)
            ttk.Button(win, text="Connect", command=lambda: (win.destroy(), self.open_remote_desktop(var.get()))
                       ).pack(pady=10)
            return

        rd = self.rd
        sess = rd.open(pc, control=False, who="IT")
        self.queue_agent_want(pc, "rd-start")          # tell the PC's agent to start streaming
        self.queue_agent_want("ALL", "rd-start")       # fleet channel too, in case the per-PC job is slow

        w = tk.Toplevel(self)
        w.title("Remote desktop - " + pc)
        w.geometry("1120x720")
        bar = ttk.Frame(w)
        bar.pack(fill="x")
        state = {"control": False, "closed": False, "scale": 1.0, "rw": 1, "rh": 1}

        var_ctrl = tk.BooleanVar(value=False)
        var_allow = tk.BooleanVar(value=rd.is_allowed(pc))
        status = tk.StringVar(value="connecting...")

        def toggle_allow():
            rd.set_allowed(pc, var_allow.get())
            if not var_allow.get() and var_ctrl.get():
                var_ctrl.set(False)
                toggle_ctrl()

        def toggle_ctrl():
            on = var_ctrl.get()
            if on and not rd.is_allowed(pc):
                messagebox.showwarning(APP, "Tick 'Allow control of this PC' first. Control is off by default for "
                                             "safety - you must allow each PC explicitly.")
                var_ctrl.set(False)
                return
            rd.set_control(pc, on)
            state["control"] = on

        ttk.Checkbutton(bar, text="Allow control of this PC", variable=var_allow, command=toggle_allow).pack(
            side="left", padx=6, pady=4)
        ttk.Checkbutton(bar, text="Control (mouse + keyboard)", variable=var_ctrl, command=toggle_ctrl).pack(
            side="left", padx=6)
        ttk.Button(bar, text="Send file...", command=lambda: _send_file()).pack(side="left", padx=6)
        ttk.Button(bar, text="Run 'Fix my PC'", command=lambda: (rd.queue_command(pc, "fix")
                   and messagebox.showinfo(APP, "Asked the PC to run Fix my PC."))).pack(side="left", padx=6)
        ttk.Label(bar, textvariable=status, foreground="#667085").pack(side="left", padx=10)
        ttk.Button(bar, text="Disconnect", command=lambda: _close()).pack(side="right", padx=6)

        canvas = tk.Canvas(w, bg="#111")
        canvas.pack(fill="both", expand=True)
        state["img"] = None

        def _send_file():
            p = filedialog.askopenfilename()
            if not p:
                return
            try:
                with open(p, "rb") as fh:
                    b = fh.read()
                if len(b) > 20 * 1024 * 1024:
                    messagebox.showwarning(APP, "Keep files under 20 MB for now.")
                    return
                import os as _os
                rd.push_file(pc, _os.path.basename(p), base64.b64encode(b).decode())
                messagebox.showinfo(APP, "Will be placed on the PC's Desktop on its next poll.")
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(APP, "Could not send: %s" % e)

        def _canvas_xy(e):
            # map a click on the (scaled) canvas back to the remote screen's real pixels
            sc = state["scale"] or 1.0
            return int(e.x / sc), int(e.y / sc)

        def on_move(e):
            if state["control"]:
                x, y = _canvas_xy(e)
                rd.queue_input(pc, [{"t": "move", "x": x, "y": y}])

        def on_click(btn, down):
            def h(e):
                if state["control"]:
                    x, y = _canvas_xy(e)
                    rd.queue_input(pc, [{"t": "down" if down else "up", "btn": btn, "x": x, "y": y}])
            return h

        def on_wheel(e):
            if state["control"]:
                rd.queue_input(pc, [{"t": "scroll", "dy": 120 if e.delta > 0 else -120}])

        VK = {"Return": 0x0D, "BackSpace": 0x08, "Tab": 0x09, "Escape": 0x1B, "space": 0x20, "Delete": 0x2E,
              "Left": 0x25, "Up": 0x26, "Right": 0x27, "Down": 0x28, "Shift_L": 0x10, "Control_L": 0x11,
              "Alt_L": 0x12, "Home": 0x24, "End": 0x23}

        def on_key(down):
            def h(e):
                if not state["control"]:
                    return
                if e.char and 32 <= ord(e.char[0]) < 127 and down:
                    rd.queue_input(pc, [{"t": "text", "s": e.char}])
                elif e.keysym in VK:
                    rd.queue_input(pc, [{"t": "key", "vk": VK[e.keysym], "down": down}])
            return h

        canvas.bind("<Motion>", on_move)
        canvas.bind("<ButtonPress-1>", on_click("left", True))
        canvas.bind("<ButtonRelease-1>", on_click("left", False))
        canvas.bind("<ButtonPress-3>", on_click("right", True))
        canvas.bind("<ButtonRelease-3>", on_click("right", False))
        canvas.bind("<MouseWheel>", on_wheel)
        w.bind("<KeyPress>", on_key(True))
        w.bind("<KeyRelease>", on_key(False))
        canvas.focus_set()

        # a centred message on the canvas, so the view is NEVER a silent blank (Rakesh, 17 Dec: no blank pages)
        def _say(msg):
            try:
                canvas.delete("msg")
                cw, ch = canvas.winfo_width(), canvas.winfo_height()
                canvas.create_text(max(cw, 2) // 2, max(ch, 2) // 2, text=msg, fill="#cfd4dc",
                                   font=("Segoe UI", 12), width=max(cw - 60, 200), justify="center", tags="msg")
            except Exception:  # noqa: BLE001
                pass

        _say("Connecting to " + pc + "...\nThe PC's agent starts streaming within about a minute.")

        def _tickframe():
            if state["closed"]:
                return
            data, meta = rd.latest_frame(pc)
            if not data:
                _say("Waiting for " + pc + " to start streaming...\n(the agent launches the screen share within ~1 min; "
                     "the PC must be on, signed in, and reporting)")
                w.after(300, _tickframe)
                return
            drawn = False
            try:
                from PIL import Image, ImageTk
                from io import BytesIO
                im = Image.open(BytesIO(data))
                cw, ch = max(canvas.winfo_width(), 1), max(canvas.winfo_height(), 1)
                state["scale"] = min(cw / im.width, ch / im.height, 1.0)
                im = im.resize((max(1, int(im.width * state["scale"])), max(1, int(im.height * state["scale"]))))
                ph = ImageTk.PhotoImage(im)
                state["img"] = ph
                canvas.delete("all")
                canvas.create_image(0, 0, anchor="nw", image=ph)
                drawn = True
                age = meta.get("t")
                status.set(("CONTROLLING " if state["control"] else "Viewing ") + pc
                           + ("  (live)" if age and time.time() - age < 4 else "  (reconnecting...)"))
            except Exception:  # noqa: BLE001
                drawn = False
            if not drawn:
                _say("Receiving the screen but can't display it here.\n(If this persists, the app needs the image "
                     "library - tell me and I'll fix the build.)")
            w.after(150, _tickframe)

        def _close():
            state["closed"] = True
            try:
                rd.set_control(pc, False)
                rd.close(pc)
                self.queue_agent_want(pc, "rd-start", on=False)
            except Exception:  # noqa: BLE001
                pass
            w.destroy()

        w.protocol("WM_DELETE_WINDOW", _close)
        w.after(300, _tickframe)

    def show_self_heal(self):
        """The Self-healing (Fixer AI) window: what the app has fixed by itself, what it suggests, and the auto-heal
        switch. Rakesh wants the app to fix its own and the network's routine problems without him (Rakesh, 17 Dec)."""
        import tkinter as tk
        from tkinter import ttk
        import nd_selfheal
        if getattr(self, "_heal_engine", None) is None:
            self._heal_engine = nd_selfheal.HealEngine(nd_selfheal.build_rules())
        w = tk.Toplevel(self)
        w.title("Self-healing - Fixer AI")
        w.geometry("760x560")
        top = ttk.Frame(w)
        top.pack(fill="x", padx=10, pady=8)
        var_auto = tk.BooleanVar(value=bool(self._settings().get("self_heal_auto", True)))

        def save_auto():
            self._settings()["self_heal_auto"] = bool(var_auto.get())
            self._save_settings()

        ttk.Checkbutton(top, text="Fix problems automatically (no need to ask)", variable=var_auto,
                        command=save_auto).pack(side="left")
        ttk.Button(top, text="Check & heal now", style="Big.TButton",
                   command=lambda: (_run(), _fill())).pack(side="right")
        ttk.Button(top, text="What would it fix? (dry run)", command=lambda: (_run(dry=True), _fill())).pack(
            side="right", padx=6)
        ttk.Label(w, text="Network Doctor watches its own health and the network, and fixes the routine problems by "
                          "itself - no paid AI, no key. Risky fixes (that could disrupt a device) are only suggested.",
                  foreground="#667085", wraplength=720, justify="left").pack(anchor="w", padx=10)

        # --- Ask box (offline knowledge base) + outage check (free internet, no AI) ---
        ask = ttk.Frame(w)
        ask.pack(fill="x", padx=10, pady=(6, 0))
        ttk.Label(ask, text="Ask / describe a problem:").pack(side="left")
        var_q = tk.StringVar()
        ent = ttk.Entry(ask, textvariable=var_q, width=40)
        ent.pack(side="left", padx=4)
        ttk.Button(ask, text="Answer", command=lambda: _answer()).pack(side="left")
        ttk.Button(ask, text="Check outages (is it down?)", command=lambda: _outages()).pack(side="right")
        ent.bind("<Return>", lambda _e: _answer())

        box = nd_tabs.UI["text_box"](w)
        box.configure(font=("Consolas", 10))

        def _answer():
            import nd_fixerkb as KB
            box.configure(state="normal")
            box.delete("1.0", "end")
            q = var_q.get().strip()
            hits = KB.ask(q)
            if not hits:
                box.insert("end", "  No match in the built-in guide for that. Try different words (an error code, a "
                           "symptom), or run 'Check & heal now' to let the app inspect itself.\n", "mute")
            for hdr in hits:
                box.insert("end", "  " + hdr["title"] + "\n", "ok")
                box.insert("end", "    Likely cause: " + hdr["cause"] + "\n", "mute")
                box.insert("end", "    Fix: " + hdr["fix"] + "\n\n", "mute")
            box.configure(state="disabled")

        def _outages():
            import nd_fixerkb as KB
            box.configure(state="normal")
            box.delete("1.0", "end")
            box.insert("end", "  Checking common services and your line (free, no AI)...\n\n", "mute")
            box.configure(state="disabled")
            w.update_idletasks()

            def work():
                rows = KB.check_status()
                v = KB.verdict(rows)
                if any(r["state"] == "down" for r in rows):
                    KB.log_outage("service", v)

                def done():
                    if not box.winfo_exists():
                        return
                    box.configure(state="normal")
                    box.delete("1.0", "end")
                    box.insert("end", "  " + v + "\n\n", "warn" if "outage" in v or "DOWN" in v or "down" in v
                               else "ok")
                    for r in rows:
                        mark = {"up": "UP  ", "slow": "SLOW", "down": "DOWN", "offline": "----"}.get(r["state"], "?")
                        ms = ("  %d ms" % r["ms"]) if r.get("ms") else ""
                        tagc = "ok" if r["state"] == "up" else "warn" if r["state"] in ("slow", "down") else "mute"
                        box.insert("end", "    %s  %s%s\n" % (mark, r["name"], ms), tagc)
                    hist = KB.read_outages(30)
                    if hist:
                        box.insert("end", "\n  Your outage history (last 30 days):\n", "mute")
                        for e in list(reversed(hist))[:12]:
                            when = time.strftime("%d-%b %H:%M", time.localtime(e["t"]))
                            box.insert("end", "    [%s] %s: %s\n" % (when, e["kind"], e["detail"]), "mute")
                    box.configure(state="disabled")
                self.after(0, done)
            threading.Thread(target=work, daemon=True).start()

        def _run(dry=False):
            try:
                self._heal_engine.run_once(self._heal_signals(), self._heal_actions(), auto=not dry and
                                           bool(self._settings().get("self_heal_auto", True)))
            except Exception:  # noqa: BLE001
                pass

        def _fill():
            box.configure(state="normal")
            box.delete("1.0", "end")
            stt = self._heal_engine.status()
            box.insert("end", "  %d health rules active. Fixed so far this session: %d.\n"
                       % (stt["rules"], stt["healed_total"]), "ok")
            if stt["paused"]:
                box.insert("end", "  Needs you (a fix kept failing): " + ", ".join(stt["paused"]) + "\n", "warn")
            box.insert("end", "\n  Recent self-healing:\n", "mute")
            recent = self._heal_engine.recent(40)
            if not recent:
                box.insert("end", "    (nothing needed fixing yet - everything healthy)\n", "mute")
            for e in reversed(recent):
                when = time.strftime("%d-%b %H:%M", time.localtime(e["t"]))
                tagc = "ok" if e.get("ok") else "warn"
                mark = "FIXED" if e.get("ok") else ("SUGGEST" if e["action"] == "suggest" else "tried")
                box.insert("end", "    [%s] %-8s %s\n" % (when, mark, e["title"]), tagc)
                if e.get("explain"):
                    box.insert("end", "              %s\n" % e["explain"], "mute")
            # what the PCs fixed BY THEMSELVES (the agent's own self-heal), read from their heal-*.csv reports
            try:
                folder = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
                pcheals = EP.read_pc_heals(folder, since_days=7)
            except Exception:  # noqa: BLE001
                pcheals = []
            if pcheals:
                box.insert("end", "\n  PCs that fixed themselves (their agent, no IT PC needed):\n", "mute")
                for e in pcheals[:30]:
                    box.insert("end", "    [%s] %s on %s - %s\n"
                               % (e["time"][5:16], e["what"], e["pc"], e["detail"]), "ok")
            box.configure(state="disabled")

        _fill()

    def _cat_tag(self, key):
        """Tag (name / department / where connected / owner) the selected device(s) from the Cameras or Computers
        page - same tagging as the All-devices tab, so you can say which camera is whose and where it is."""
        info = getattr(self, "_cat", {}).get(key)
        if not info:
            return
        many = [info["rows"][i] for i in info["tv"].selection() if i in info["rows"] and info["rows"][i].get("mac")]
        if not many:
            messagebox.showinfo(APP, "Select a device (with a MAC address) in the list first.")
            return
        nd_tabs.TagDialog(self, many)

    def _tab_cameras(self):
        self._category_page(
            "cameras", "Cameras & DVR / NVR", (core.CAT_CAM,),
            [("Check camera pictures", self._camera_picture_check),
             ("Camera health report", self._camera_health),
             ("Firmware & versions", self._camera_firmware),
             ("Edit IP / reboot (direct)", self._camera_fix),
             ("Stop cameras changing their IP", self._camera_lock_ips),
             ("Which cameras are missing?", self._cameras_missing_window),
             ("Direct camera check (PoE, no router)", self._direct_camera_check),
             ("Cameras in this NVR / DVR", self._nvr_cameras),
             ("Check NVRs for duplicate cameras", self._nvr_dupes),
             ("Cameras NOT recorded on any NVR", self._nvr_missing),
             ("Restart & fix camera IPs", lambda: self.show_tab("bwplan")),
             ("PoE & camera settings", lambda: self.show_tab("setup"))],
            intro="Every CCTV camera and recorder on the network. DVR / NVR recorders are told apart from cameras "
                  "automatically. A camera whose IP keeps moving: 'Stop cameras changing their IP' writes the "
                  "address inside the camera itself. Use 'Restart & fix camera IPs' for the restart -> fixed-IP "
                  "-> bind flow.")

    def _ip_watch(self):
        """After every scan: has any camera / recorder wandered to a different address by itself? (Rakesh, 19 Dec:
        "it is random IP change so I am not sure which will change and how many days - today one NVR .13 changed
        to .11 automatically".) The watchdog follows each camera by its most durable handle, not by MAC - these
        boards invent a new MAC on most boots - and says which recorder channel the move has blinded. Returns the
        scan-issue rows; it also logs one alert per move and remembers the moves so 'Stop cameras changing their
        IP' can offer to put each one back."""
        import nd_ipwatch as IPW
        try:
            nvr_map = (self.db or {}).get("nvr_map") or {}
            expect, events = IPW.check((self.db or {}).get(IPW.STORE) or {}, self.devices, nvr_map)
            self.db[IPW.STORE] = expect
            self._ip_moves = {e["new_ip"]: e["old_ip"] for e in events
                              if e["kind"] == "moved" and e.get("new_ip")}
            for line in IPW.alert_lines(events):
                try:
                    self.alert_log.add("warning", line, source="IP watchdog", lip=self.lip, gw=self.gw)
                except Exception:  # noqa: BLE001
                    pass
            if events:
                self.alert_log.save()
            try:
                core.save_db(self.db)
            except Exception:  # noqa: BLE001
                pass
            # and put right what can be put right without asking - a camera sitting on an address the router
            # reserves for a different camera is settled by writing each one's own address inside it.
            try:
                self._camera_ip_autofix()
            except Exception:  # noqa: BLE001
                pass
            return IPW.issues(events)
        except Exception:  # noqa: BLE001 - the watchdog must never break a scan
            return []

    def _foreign_lan_issue(self):
        """A phone or PC that reached this app over the LAN but from a DIFFERENT private network than the office
        (Rakesh, 19 Dec: "why is my phone getting this IP in wifi" - it had 172.16.0.2/16 while the office is
        192.168.0.0/24). Nothing on the phone shows why, and a scan of the office range can never see it: the one
        place it is visible is the address the client actually arrives from. Something on the Wi-Fi is handing
        out its own addresses - almost always an access point left in 'router' mode with its DHCP server on."""
        try:
            import nd_share as SH
            seen = getattr(getattr(self, "share", None), "lan_clients", None) or {}
            net = (self.net or "").strip() or ((self.lip or "") + "/24" if self.lip else "")
            if not net:
                return []
            recent = [ip for ip, t in seen.items() if time.time() - t < 7 * 86400
                      and SH.foreign_lan(ip, net)]
            if not recent:
                return []
            nets = sorted({".".join(ip.split(".")[:2]) + ".x.x" for ip in recent})
            return [{"sev": "warning",
                     "title": "A second DHCP server is giving out addresses on your Wi-Fi",
                     "detail": "A phone or PC reached Network Doctor from %s, which is NOT your office network "
                               "(%s). The office router cannot hand out an address like that, so something else "
                               "on the Wi-Fi is running its own DHCP server and putting devices on a network of "
                               "its own. An access point left in 'router' mode is the usual cause; a spare or 4G "
                               "router plugged into a LAN socket is the other. Devices on it are cut off from the "
                               "cameras, the recorders and the office PCs, and they cannot be given a fixed IP by "
                               "your router." % (", ".join(sorted(recent)[:4]), net),
                     "fix": "Find the access point / router that owns the %s range (log in to each AP: Tenda, "
                            "TP-Link EAP, any spare router) and switch it to Access Point / Bridge mode with its "
                            "own DHCP server turned OFF, so every device gets its address from the office router. "
                            "Security > Network guard > 'Block rogue DHCP' stops a new one appearing."
                            % nets[0],
                     "items": ["%s reached this PC from %s" % ("A device", ip) for ip in sorted(recent)[:6]]}]
        except Exception:  # noqa: BLE001 - never let this break a scan
            return []

    def _other_dhcp_window(self):
        """Find the device that is giving out a SECOND IP range, and tidy the router's fixed IPs (Rakesh,
        19 Dec: his phone, set to DHCP on the office Wi-Fi, came up with 172.16.0.2/16 while the office is
        192.168.0.0/24, and he asked which device is doing it and wanted every device back on one range).

        Everything here is read from the router, because that is the only place it is visible: the foreign
        address shows in its ARP table with the MAC behind it, and the bridge host table says which physical
        port that MAC is on. The reservations list below shows every fixed IP, and marks the ones whose device
        no longer matches - the state that swapped .13 and .14. Renaming or removing one is a single click."""
        import nd_otherdhcp as OD
        c = self.router_client(ask=True)
        if c is None:
            messagebox.showinfo(APP, "No router login is saved yet - add it in Setup, then run this again.")
            return
        win = tk.Toplevel(self)
        win.title("One IP range for everything")
        win.transient(self)
        win.geometry("980x660")
        f = ttk.Frame(win, padding=12)
        f.pack(fill="both", expand=True)
        var = tk.StringVar(value="Reading the router...")
        ttk.Label(f, textvariable=var, foreground="#0f766e", wraplength=930, justify="left",
                  font=("Segoe UI", 10, "bold")).pack(anchor="w", fill="x")
        ttk.Label(f, text="Fixed IPs the router keeps (a red row means the device answering there is not the "
                          "one the address is kept for):", wraplength=930).pack(anchor="w", pady=(10, 2))
        tv = make_tree(f, ("ip", "mac", "now", "state"),
                       ("Fixed IP", "Kept for (MAC)", "Answering there now", "State"),
                       (110, 150, 230, 260), first=("Name on the router", 200), height=14,
                       selectmode="browse")
        tv.tag_configure("bad", background="#fdd8d8", foreground="#7a271a")
        rows_by_iid = {}
        state = {"gw_mac": "", "impostors": [], "reads": {}}
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 0))
        note = tk.StringVar(value="")
        ttk.Label(f, textvariable=note, foreground="#b45309", wraplength=930).pack(anchor="w", pady=(6, 0))

        def read_all():
            """All four listings over ONE connection, through the RouterOS API. The API needs no script
            permission and no :execute, which is exactly where the terminal route fails on RouterOS 6 - the
            first build of this screen used it and simply sat on "Reading the router..." (Rakesh, 19 Dec).
            Falls back to the terminal per listing only if the API refuses it."""
            cl = self.router_client(ask=False)
            if cl is None:
                raise RuntimeError("no router login is saved on this PC")
            reads, err = {}, ""
            with cl:
                for key, api, cli in OD.READS:
                    try:
                        reads[key] = cl.cmd(api)
                    except Exception as e1:  # noqa: BLE001 - try the terminal, then give up on this one listing
                        try:
                            reads[key] = cl.run_cli(cli)
                        except Exception as e2:  # noqa: BLE001
                            reads[key], err = [], "%s / %s" % (str(e1)[:60], str(e2)[:60])
            return reads, err

        def load():
            var.set("Reading the router...")

            def work():
                try:
                    reads, err = read_all()
                except Exception as e:  # noqa: BLE001 - always say what happened; never sit on "Reading..."
                    msg = str(e)[:160]
                    self.q.put(("call", lambda m=msg: var.set("Could not read the router: " + m)))
                    return
                net = (self.net or "").strip() or ((self.lip or "") + "/24" if self.lip else "192.168.0.0/24")
                found = OD.find(reads, net, getattr(self, "devices", []) or [])
                res = OD.reservations(reads.get("leases", ""), devices=getattr(self, "devices", []) or [])

                gw_mac = next((d.get("mac") for d in (getattr(self, "devices", []) or [])
                               if d.get("ip") == self.gw and d.get("mac")), "")
                impostors = OD.gateway_impostors(reads, self.gw or "", gw_mac)
                state["gw_mac"], state["impostors"], state["reads"] = gw_mac, impostors, reads

                def show():
                    head = ""
                    if impostors:
                        head = ("%d device(s) other than the router are answering for %s: %s. That is what takes "
                                "the office down - a managed switch reset to its factory address is the usual "
                                "one. Press 'Only the router may be %s'. "
                                % (len(impostors), self.gw,
                                   ", ".join("%s%s" % (i["mac"], " on port " + i["port"] if i["port"] else "")
                                             for i in impostors[:4]), self.gw))
                    var.set(head + found["summary"] + (("   (could not read part of the router: " + err)
                                                       if err else ""))
                    tv.delete(*tv.get_children())
                    rows_by_iid.clear()
                    for r in res:
                        iid = tv.insert("", "end", text=r["comment"] or "-",
                                        values=(r["ip"], r["mac"] or "-",
                                                (r["live_name"] or "-") + ("  " + r["live_mac"]
                                                                           if r["live_mac"] else ""),
                                                "WRONG DEVICE - this address is kept for another MAC"
                                                if r["mismatch"] else "ok"),
                                        tags=("bad",) if r["mismatch"] else ())
                        rows_by_iid[iid] = r
                    note.set("%d fixed IP(s) on the router, %d of them now held by a different device."
                             % (len(res), sum(1 for r in res if r["mismatch"])))
                self.q.put(("call", show))
            threading.Thread(target=work, daemon=True, name="other-dhcp").start()

        def selected():
            sel = tv.selection()
            return rows_by_iid.get(sel[0]) if sel else None

        def rename():
            r = selected()
            if not r:
                note.set("Pick a row first.")
                return
            from tkinter import simpledialog
            new = simpledialog.askstring(APP, "Name for the fixed IP %s on the router:" % r["ip"],
                                         initialvalue=r["comment"] or r["live_name"] or "", parent=win)
            if new is None:
                return
            safe = re.sub(r'[";\\\\]', "", new)[:40]

            def work():
                try:
                    cl = self.router_client(ask=False)
                    with cl:
                        if r.get("id"):
                            cl.cmd("/ip/dhcp-server/lease/set", _id=r["id"], comment=safe)
                        else:
                            cl.run_cli('/ip dhcp-server lease set [find where address="%s"] comment="%s"'
                                       % (r["ip"], safe))
                    msg = "Renamed %s to '%s' on the router." % (r["ip"], safe)
                except Exception as e:  # noqa: BLE001
                    msg = "Could not rename it: " + str(e)[:120]
                self.q.put(("call", lambda m=msg: (note.set(m), load())))
            threading.Thread(target=work, daemon=True).start()

        def release():
            r = selected()
            if not r:
                note.set("Pick a row first.")
                return
            if not messagebox.askyesno(APP, "Remove the fixed IP %s (kept for %s) from the router?\n\nThe device "
                                       "then gets an ordinary address from the office range. Do this for a "
                                       "reservation that belongs to a device you no longer have, or one a "
                                       "different device has taken over." % (r["ip"], r["mac"] or "?"),
                                       parent=win):
                return

            def work():
                try:
                    run_cli('/ip dhcp-server lease remove [find where address="%s" and dynamic=no]' % r["ip"])
                    msg = "Removed the fixed IP %s." % r["ip"]
                except Exception as e:  # noqa: BLE001
                    msg = "Could not remove it: " + str(e)[:120]
                self.q.put(("call", lambda m=msg: (note.set(m), load())))
            threading.Thread(target=work, daemon=True).start()

        def block_rogue():
            if not messagebox.askyesno(APP, "Stop any device other than the office router giving out IP "
                                       "addresses?\n\nThe router drops DHCP answers coming from anything else "
                                       "on the bridge. Devices already holding a wrong address get a correct "
                                       "one at their next renewal (or restart them).", parent=win):
                return
            cmd = T.guard_commands({"dhcp": True}, [], self.lip, "bridge")[0]
            self._router_job("Block any other DHCP server", cmd)
            note.set("Sent to the router. Re-run this screen in a minute to confirm.")

        def lock_gateway():
            gw_mac = state.get("gw_mac") or next((d.get("mac") for d in (getattr(self, "devices", []) or [])
                                                  if d.get("ip") == self.gw and d.get("mac")), "")
            if not (self.gw and gw_mac):
                note.set("The router's own MAC address is not known yet - run a scan first.")
                return
            apply_text, _undo = OD.gateway_lock(self.gw, gw_mac, "bridge")
            if not messagebox.askyesno(APP, "Only the router (%s) may answer for %s from now on?\n\nAnything "
                                       "else claiming that address - a managed switch that fell back to its "
                                       "factory 192.168.0.1, a spare router - is dropped at the bridge, so it "
                                       "can no longer take the office down. Nothing else is affected, and no "
                                       "device needs a reservation for this."
                                       % (gw_mac, self.gw), parent=win):
                return
            self._router_job("Only the router may be " + self.gw, apply_text)
            note.set("Sent to the router. Any switch sitting on %s must now be given an address of its own "
                     "(its own web page), or it will have no management access." % self.gw)

        def separate_pool():
            import nd_dhcp as DH
            reads = state.get("reads") or {}
            try:
                cl = self.router_client(ask=False)
                with cl:
                    pools = cl.cmd("/ip/pool/print")
                    servers = cl.cmd("/ip/dhcp-server/print")
            except Exception as e:  # noqa: BLE001
                note.set("Could not read the router's pool: " + str(e)[:120])
                return
            leases = reads.get("leases") or []
            u = DH.usage(pools, leases, servers)
            # everything that must never be handed out: the router, this PC, and every fixed-category device
            fixed = {self.gw, self.lip}
            for d in (getattr(self, "devices", []) or []):
                if d.get("ip") and d.get("category") in core.FIXED_MAC_CATS:
                    fixed.add(d["ip"])
            for ip in ((self.db or {}).get("nvr_map") or {}):
                fixed.add(ip)
            plan = DH.plan_separate(u, (self.net or "").strip() or "192.168.0.0/24", fixed)
            if not plan:
                note.set("The pool already keeps clear of every camera, recorder, switch and printer - nothing "
                         "to change." if u else "No DHCP pool was found on the router.")
                return
            if not messagebox.askyesno(APP, "Move the address pool off your fixed devices?\n\nNow:  %s\nAfter: "
                                       "%s  (%d addresses for phones and laptops)\n\n%d camera/switch/printer "
                                       "address(es) are inside the pool today, which is why the router hands a "
                                       "camera's address to a phone and two devices end up fighting over it:\n%s"
                                       "\n\nPhones keep working - they renew into the new range within a few "
                                       "minutes, or when they reconnect."
                                       % (plan["old"], plan["ranges"], plan["total"], len(plan["clash"]),
                                          ", ".join(plan["clash"][:10])), parent=win):
                return
            cmd = '/ip pool set [find name="%s"] ranges=%s' % (plan["pool"], plan["ranges"])
            self._router_job("Keep fixed devices out of the DHCP pool", cmd)
            note.set("Sent: the pool is now %s. Fixed addresses can no longer be handed to a phone."
                     % plan["ranges"])

        ttk.Button(bar, text="Re-read the router", command=load).pack(side="left")
        ttk.Button(bar, text="Rename this fixed IP", command=rename).pack(side="left", padx=6)
        ttk.Button(bar, text="Remove this fixed IP", command=release).pack(side="left")
        ttk.Button(bar, text="Block any other DHCP server", command=block_rogue).pack(side="left", padx=10)
        ttk.Button(bar, text="Only the router may be the gateway", style="Big.TButton",
                   command=lock_gateway).pack(side="left")
        ttk.Button(bar, text="Keep fixed devices out of the pool", command=separate_pool).pack(side="left",
                                                                                                padx=6)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")
        load()

    def _cameras_missing_window(self):
        """Name the cameras that are missing, instead of only counting them (Rakesh, 19 Dec: "six cameras are
        off but can't find it - 43 cameras and 3 NVR/DVR should be running but only 40 live"). Everything
        needed is already held in three places that were never put together: the recorders' channel maps, the
        device history, and this scan."""
        import nd_cammissing as CM
        rows, counts = CM.missing(self.db or {}, getattr(self, "devices", []) or [])
        win = tk.Toplevel(self)
        win.title("Which cameras are missing?")
        win.transient(self)
        win.geometry("980x560")
        f = ttk.Frame(win, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text=CM.summary(rows, counts), foreground="#b42318" if rows else "#1f7a3d",
                  wraplength=930, justify="left", font=("Segoe UI", 10, "bold")).pack(anchor="w", fill="x")
        ttk.Label(f, text="Live now: %d camera(s) and %d recorder(s). Walk the list below - each row says "
                          "where to look." % (counts["cameras_live"], counts["nvr_live"]),
                  wraplength=930).pack(anchor="w", pady=(2, 8))
        tv = make_tree(f, ("ip", "role", "nvr", "why"),
                       ("Address", "Type", "On recorder", "Where it was / what it breaks"),
                       (120, 95, 160, 470), first=("Name", 170), height=16, selectmode="browse")
        for r in rows:
            tv.insert("", "end", text=r["name"] or r["ip"],
                      values=(r["ip"], "DVR / NVR" if r.get("role") == "nvr" else "Camera",
                              ("%s ch %s" % (r["nvr"], r["chan"])) if r.get("nvr") else "-", r["why"]))
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(8, 0))
        note = tk.StringVar(value="")
        ttk.Label(f, textvariable=note, foreground="#b45309", wraplength=930).pack(anchor="w", pady=(6, 0))

        def ping_all():
            note.set("Knocking on each missing address...")

            def work():
                back = []
                for r in rows:
                    try:    # a camera that ignores ping still answers its web / video port
                        if core.ping(r["ip"]) or any(core.tcp_open(r["ip"], p) for p in (80, 554, 34567, 8000)):
                            back.append(r["ip"])
                    except Exception:  # noqa: BLE001
                        pass
                msg = ("%d of them answered a direct knock: %s - they are on the network but missed the scan; "
                       "run a scan again." % (len(back), ", ".join(back[:8]))) if back else \
                      ("None of the %d answered a direct knock - they are genuinely off (power, PoE port, or "
                       "cable). Check the switch port each one was last seen on." % len(rows))
                self.q.put(("call", lambda m=msg: note.set(m)))
            threading.Thread(target=work, daemon=True, name="missing-ping").start()

        ttk.Button(bar, text="Knock on each one now", style="Big.TButton", command=ping_all).pack(side="left")
        ttk.Button(bar, text="Copy the list", command=lambda: (
            self.clipboard_clear(),
            self.clipboard_append("\n".join("%s  %s  %s" % (r["ip"], r["name"] or "-", r["why"]) for r in rows)),
            note.set("Copied."))).pack(side="left", padx=8)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")

    def _camera_lock_apply(self, rows, progress=None):
        """Write each row's intended address INSIDE the camera (DHCP off), one at a time, in the order the plan
        gave - the camera standing on somebody else's address goes first so that address is free when its owner
        is written in. Blocking: the caller runs it on a worker thread. Returns (done, failed, notes)."""
        import nd_dvrip as DV
        import nd_ipwatch as IPW
        ok = failed = 0
        notes = []
        for r in rows:
            ip, target = r["ip"], r["target"]
            if progress:
                progress(ip, "working...")
            cred = self._xmeye_cred(ip)
            if not cred:
                msg = "no working login - add it in Setup > Camera/NVR/DVR logins"
                failed += 1
            else:
                try:
                    DV.set_static_ip(ip, cred[0], cred[1], target, gw=self.gw or "")
                    time.sleep(2)
                    msg = ("put back to %s" if target != ip else "locked to %s") % target
                    if not DV.reachable(target):
                        msg += " (still restarting - re-check in a minute)"
                    try:    # remember it as deliberate, so a later move is reported as a real fault
                        self.db[IPW.STORE] = IPW.mark_locked((self.db or {}).get(IPW.STORE) or {}, target)
                    except Exception:  # noqa: BLE001
                        pass
                    ok += 1
                except Exception as e:  # noqa: BLE001 - one camera must never stop the run
                    msg = "could not set it: " + str(e)[:80]
                    failed += 1
            notes.append("%s (%s): %s" % (r.get("name") or ip, ip, msg))
            if progress:
                progress(ip, msg)
        try:
            core.save_db(self.db)
        except Exception:  # noqa: BLE001
            pass
        return ok, failed, notes

    def _camera_ip_autofix(self):
        """Put a camera that is on the WRONG address back on its own, by itself (Rakesh, 19 Dec: "solve these
        issues permanently"). Only addresses the router already reserves for that exact MAC are written, so
        nothing is guessed: a camera that swapped places with another is simply told, inside itself, which
        address is its own - and then it keeps it through power cuts, because it stops asking the router at all.
        Runs only while 'Auto-fix safe issues' is on, and writes what it did to the alert log."""
        if not self._settings().get("auto_fix", True):
            return
        import nd_camlock as CLK
        with core.DB_LOCK:
            bound = {m: (b or {}).get("ip") for m, b in ((self.db or {}).get("bindings") or {}).items()}
        rows = [r for r in CLK.plan(getattr(self, "devices", []) or [], (self.db or {}).get("nvr_map") or {},
                                    restore=getattr(self, "_ip_moves", None) or {}, bound=bound)
                if r["target"] != r["ip"]]
        if not rows or getattr(self, "_cam_fix_busy", False):
            return
        self._cam_fix_busy = True

        def work():
            try:
                ok, failed, notes = self._camera_lock_apply(rows)
                for n in notes:
                    self._health_log("Camera IP", "info" if ok else "warn", n)
                if ok:
                    self.alert_log.add("info", "Put %d camera(s) back on their own IP automatically: %s"
                                       % (ok, "; ".join(notes[:4])), source="IP watchdog")
                    self.alert_log.save()
            except Exception:  # noqa: BLE001 - never let the auto-fix break a scan
                pass
            finally:
                self._cam_fix_busy = False
        threading.Thread(target=work, daemon=True, name="camera-ip-autofix").start()

    def _camera_lock_ips(self):
        """Stop cameras wandering to a different IP - the thing that breaks an NVR / DVR channel (Rakesh, 19 Dec).

        A router reservation cannot hold these cameras: most of them invent a new locally-administered MAC on
        every boot, and some ship with a cloned / blank OUI shared by several cameras - and a reservation is
        keyed by MAC. So this writes each camera's CURRENT address INSIDE the camera (DHCP off, nd_dvrip), which
        is the only place it can't be taken away from. Nothing moves to a new address: every camera keeps the IP
        it already has, so the recorder's channels, the saved maps and the tags all stay correct. One camera at a
        time, verified before the next, and anything without a working login is simply listed for you."""
        import nd_camlock as CLK
        import nd_dvrip as DV
        moves = getattr(self, "_ip_moves", None) or {}
        # The router's own reservations are the intent: the address each camera is SUPPOSED to hold. Writing
        # that inside the camera is what settles a swap for good (Rakesh, 19 Dec: .13 and .14 traded places).
        with core.DB_LOCK:
            bound = {m: (b or {}).get("ip") for m, b in ((self.db or {}).get("bindings") or {}).items()}
        rows = CLK.plan(getattr(self, "devices", []) or [], (self.db or {}).get("nvr_map") or {}, restore=moves,
                        bound=bound)
        if not rows:
            messagebox.showinfo(APP, "No camera or recorder is online right now - run a scan first.")
            return
        back = [r for r in rows if r["target"] != r["ip"]]
        win = tk.Toplevel(self)
        win.title("Stop cameras changing their IP")
        win.transient(self)
        fr = ttk.Frame(win, padding=12)
        fr.pack(fill="both", expand=True)
        ttk.Label(fr, text=CLK.summary(rows), foreground="#0f766e", wraplength=720).pack(anchor="w")
        ttk.Label(fr, text=("Each camera KEEPS the address it has now - it is just written inside the camera so "
                            "the router can never move it again. A camera may restart for a few seconds."
                            + ("   %d camera(s) that wandered off since the last scan are at the top and will be "
                               "PUT BACK to the address their recorder expects." % len(back) if back else "")),
                  wraplength=720).pack(anchor="w", pady=(2, 8))
        tv = make_tree(fr, ("ip", "target", "role", "mac", "why", "state"),
                       ("Answering on", "Will be fixed to", "Type", "MAC", "Why its IP moves", "Result"),
                       (110, 110, 90, 140, 380, 190), first=("Camera", 180), height=16,
                       selectmode="extended")
        iids = {}
        for r in rows:
            iids[r["ip"]] = tv.insert("", "end", text=r["name"],
                                      values=(r["ip"], r["target"],
                                              "DVR / NVR" if r["role"] == "nvr" else "Camera",
                                              r["mac"], r["why"], "waiting"),
                                      tags=("move",) if r["target"] != r["ip"] else ())
        tv.tag_configure("move", background="#fdecb8")
        bar = ttk.Frame(fr)
        bar.pack(fill="x", pady=(8, 0))
        status = tk.StringVar(value="")
        ttk.Label(fr, textvariable=status, foreground="#b45309", wraplength=720).pack(anchor="w", pady=(6, 0))
        btn = {}

        def start(selected_only):
            want = [r for r in rows if not selected_only or iids[r["ip"]] in tv.selection()]
            if not want:
                status.set("Select the cameras you want to lock first, or use 'Lock all'.")
                return
            n_back = sum(1 for r in want if r["target"] != r["ip"])
            if not messagebox.askyesno(APP, "Write the address inside %d camera(s) now?\n\n%sA camera may restart "
                                       "for a few seconds.\n\nIt is done one at a time and each one is checked "
                                       "before the next."
                                       % (len(want),
                                          ("%d of them wandered off and will be PUT BACK to the address their "
                                           "recorder expects; the rest keep the IP they have today, so the NVR / "
                                           "DVR channels keep working.\n\n" % n_back) if n_back else
                                          "Nothing changes address - each one keeps the IP it has today, so the "
                                          "NVR / DVR channels keep working.\n\n"),
                                       parent=win):
                return
            for b in btn.values():
                b.configure(state="disabled")

            def work():
                def say(ip, msg):
                    self.q.put(("call", lambda i=ip, m=msg: tv.set(iids[i], "state", m)))
                ok, failed, _notes = self._camera_lock_apply(want, progress=say)

                def done():
                    for b in btn.values():
                        b.configure(state="normal")
                    try:
                        core.save_db(self.db)
                    except Exception:  # noqa: BLE001
                        pass
                    status.set("Done: %d camera(s) now hold their IP inside themselves, %d could not be done "
                               "(usually no saved login for that brand - add it in Setup > Camera/NVR/DVR "
                               "logins, or use 'Edit IP / reboot (direct)' for that one). Run a scan to confirm."
                               % (ok, failed))
                self.q.put(("call", done))
            threading.Thread(target=work, daemon=True, name="camera-lock").start()

        btn["all"] = ttk.Button(bar, text="Lock all (%d)" % len(rows), style="Big.TButton",
                                command=lambda: start(False))
        btn["all"].pack(side="left")
        btn["sel"] = ttk.Button(bar, text="Lock selected", command=lambda: start(True))
        btn["sel"].pack(side="left", padx=8)
        ttk.Button(bar, text="Close", command=win.destroy).pack(side="right")

    def _xmeye_cred(self, ip):
        """A working (user, password) for the XMeye/local camera at `ip`, or None. Tries the device's saved
        login, then the saved camera vault, then common defaults - using the same read_info the sweep uses."""
        import nd_dvrip as DV
        import nd_camhealth as H
        # Fast pre-check: if the recorder's port doesn't even open in ~1s, it's offline or its IP changed - don't
        # sit through a 6s connect timeout for every saved + default credential (that stacking is what froze the
        # UI into "Not Responding" when .28 went offline). Rule it out instantly instead. (Rakesh, 15 Dec)
        if not DV.reachable(ip):
            return None
        settings = self._settings()
        mac = next((d.get("mac", "") for d in (getattr(self, "devices", []) or []) if d.get("ip") == ip), "")
        tries = []
        s = SW.saved_get(settings.get("device_logins") or {}, mac)
        if s:
            tries.append(s)
        tries += SW.trylist_pairs(settings.get("cam_logins") or [])
        tries += list(H.COMMON_DEFAULTS)
        for u, p in tries:
            try:
                DV.read_info(ip, u, p)
                return (u, p)
            except Exception:  # noqa: BLE001
                continue
        return None

    def _ask_nvr_login(self, ip):
        """Ask for an NVR/DVR login (used when the saved one doesn't work, e.g. the recorder refuses config to a
        limited user - code 607). A 'Save for future use' box adds it to the camera/NVR login vault so it isn't
        typed again. Returns (user, pw) or None. The login is verified before it's accepted/saved."""
        import nd_dvrip as DV
        dlg = tk.Toplevel(self)
        dlg.title("NVR / DVR login - " + ip)
        dlg.transient(self)
        dlg.grab_set()
        f = ttk.Frame(dlg, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="This recorder (%s) didn't accept the saved login.\nEnter an admin login for it:" % ip,
                  justify="left").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 10))
        ttk.Label(f, text="User").grid(row=1, column=0, sticky="w")
        uv = tk.StringVar(value="admin")
        ttk.Entry(f, textvariable=uv, width=24).grid(row=1, column=1, sticky="w", pady=2)
        ttk.Label(f, text="Password").grid(row=2, column=0, sticky="w")
        pv = tk.StringVar()
        ttk.Entry(f, textvariable=pv, show="*", width=24).grid(row=2, column=1, sticky="w", pady=2)
        save = tk.BooleanVar(value=True)
        ttk.Checkbutton(f, text="Save this login for future use", variable=save).grid(
            row=3, column=0, columnspan=2, sticky="w", pady=(6, 4))
        msg = tk.StringVar()
        ttk.Label(f, textvariable=msg, foreground="#b91c1c", wraplength=300).grid(
            row=4, column=0, columnspan=2, sticky="w")
        out = {}

        def ok():
            u, p = uv.get().strip(), pv.get()
            if not u:
                msg.set("Enter the user name.")
                return
            msg.set("Checking...")
            dlg.update_idletasks()
            try:
                DV.read_info(ip, u, p)                 # verify it actually logs in before saving
            except Exception as e:  # noqa: BLE001
                msg.set("Login failed: " + str(e))
                return
            if save.get():
                SW.trylist_add(self._settings().setdefault("cam_logins", []), u, p)
                self._save_settings()
            out["cred"] = (u, p)
            dlg.destroy()

        bar = ttk.Frame(f)
        bar.grid(row=5, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(bar, text="Cancel", command=dlg.destroy).pack(side="right", padx=4)
        ttk.Button(bar, text="Use login", command=ok).pack(side="right")
        self.wait_window(dlg)
        return out.get("cred")

    def _nvr_cred_or_ask(self, ip):
        """The saved working login for `ip`, or - if none works - prompt for one (with save). None if cancelled."""
        return self._xmeye_cred(ip) or self._ask_nvr_login(ip)

    def _nvr_cameras(self):
        """List the cameras already added to a recorder (NVR/DVR) - its channel names, each channel's camera
        IP and online state where the recorder reports them. Read-only; uses the saved NVR login."""
        from tkinter import simpledialog
        import nd_dvrip as DV
        # offer the recorders we already know about as a hint
        nvrs = [d.get("ip") for d in (getattr(self, "devices", []) or [])
                if d.get("ip") and "dvr" in str(d.get("category", "")).lower() + str(d.get("reason", "")).lower()]
        hint = ("  Known recorders: " + ", ".join(nvrs[:4])) if nvrs else ""
        ip = simpledialog.askstring(APP, "NVR / DVR to read - type its IP (e.g. 192.168.0.74):" + hint, parent=self)
        if not ip:
            return
        ip = ip.strip()
        cred = self._nvr_cred_or_ask(ip)                 # prompt for a login (with save) if the saved one fails
        if not cred:
            return
        win = tk.Toplevel(self)
        win.title("Cameras in NVR " + ip)
        win.transient(self)
        fr = ttk.Frame(win, padding=12)
        fr.pack(fill="both", expand=True)
        status = tk.StringVar(value="Reading channels from " + ip + "...")
        ttk.Label(fr, textvariable=status, foreground="#0f766e", wraplength=420).pack(anchor="w")
        tv = make_tree(fr, ("name", "camip", "state"), ("Channel name", "Camera IP", "State"),
                       (220, 140, 90), first=("Ch", 50), height=14, sr=False)

        def copy_raw():
            def w2():
                try:
                    txt = DV.raw_config(ip, cred[0], cred[1])
                except Exception as e:  # noqa: BLE001
                    txt = "raw read failed: " + str(e)

                def done():
                    self.clipboard_clear()
                    self.clipboard_append(txt)
                    status.set("Raw NVR info copied - paste it to Claude so the camera-IP read can be tuned "
                               "for this model.")
                self.q.put(("call", done))
            threading.Thread(target=w2, daemon=True).start()

        ttk.Button(fr, text="Copy raw NVR info (if Camera IP is blank)", command=copy_raw).pack(anchor="w", pady=(6, 0))

        def work():
            import nd_nvrmap as _NMAP
            try:
                chans = DV.list_channels(ip, cred[0], cred[1])
            except Exception as e:  # noqa: BLE001
                chans = []
                err = str(e)
            else:
                err = ""
            # If the recorder gave us camera IPs, SAVE them as this NVR's channel map so future scans know the
            # cameras even when the recorder can't be read again (encrypted/locked firmware). If the live read
            # gave nothing, FALL BACK to the saved map (read earlier from the recorder's web page).
            if any(c.get("ip") for c in chans):
                _NMAP.set_map(self.db, ip, chans, name=ip)
                try:
                    core.save_db(self.db)
                    # this recorder is now proven: the device lists group it under DVR / NVR from here on
                    core.set_recorders_from_db(self.db, getattr(self, "devices", []))
                except Exception:  # noqa: BLE001
                    pass
            else:
                saved = _NMAP.get_map(self.db, ip)
                if saved and saved.get("channels"):
                    # Use the saved camera list, and set each channel's online state LIVE from this scan's
                    # network view (the camera IP is up now or not) - so the saved map gives live health.
                    live = {d.get("ip") for d in (getattr(self, "devices", []) or [])
                            if d.get("online") and d.get("ip")}
                    chans = [{"chan": c["chan"], "ip": c["ip"], "name": c.get("name", ""),
                              "online": (c["ip"] in live) if c.get("ip") else None}
                             for c in saved["channels"]]
                    err = ""
                elif err or not chans:
                    self.q.put(("call", lambda: status.set(
                        "Could not read channels live" + ((": " + err) if err else "") +
                        ", and no saved camera list exists for this recorder yet. If its web page is encrypted, "
                        "ask Claude to pull the list once via the browser - after that every scan uses it.")))
                    return

            # fill blank channel IPs by matching the channel NAME to a scanned camera (for recorders that report
            # only names, e.g. code 607 on the config read)
            import nd_nvrdup as _NDUP
            scanned = [{"ip": d.get("ip"), "mac": d.get("mac"), "name": d.get("name")}
                       for d in (getattr(self, "devices", []) or []) if d.get("ip")]
            _NDUP.enrich_from_scan([{"nvr": ip, "name": ip, "channels": chans}], scanned)

            # which live cameras on the network are NOT added to this NVR?
            nvr_ips = {ch.get("ip") for ch in chans if ch.get("ip")}
            live_cams = [d for d in (getattr(self, "devices", []) or [])
                         if d.get("online") and d.get("ip") and d.get("ip") != ip
                         and core.CAT_CAM in str(d.get("category", ""))]
            not_added = [d for d in live_cams if d.get("ip") not in nvr_ips] if nvr_ips else []

            def show():
                for ch in chans:
                    st = "online" if ch.get("online") else ("offline" if ch.get("online") is False else "-")
                    tv.insert("", "end", text=str(ch["chan"]),
                              values=(ch["name"], ch.get("ip") or "-", st))
                added = len(nvr_ips)
                msg = "%d channel(s) on this recorder. " % len(chans)
                if nvr_ips:
                    msg += "%d have a camera IP. " % added
                    if not_added:
                        names = ", ".join((d.get("name") or d.get("ip")) + " (" + d["ip"] + ")"
                                          for d in not_added[:12])
                        msg += "\nLIVE cameras NOT added to this NVR (%d): %s" % (len(not_added), names)
                    else:
                        msg += "\nEvery live camera on the network is added to this NVR."
                else:
                    msg += ("Channel names are read from the NVR, but it didn't report each channel's camera "
                            "IP in a format I can match, so I can't yet say which live cameras are missing. "
                            "Tell me the NVR brand/model and I'll tune it.")
                status.set(msg)
            self.q.put(("call", show))

        threading.Thread(target=work, daemon=True).start()

    def _nvr_missing(self):
        """The camera every site worries about: one that is LIVE on the network but recorded on NO NVR/DVR.
        A cross-recorder duplicate (same camera on two NVRs) wastes a channel, so a duplicate usually means one
        other camera went un-added - this finds it (Rakesh, 24 Nov). Uses the saved NVR channel maps + the live
        scan; no recorder login needed."""
        import nd_nvrmap as NMAP
        from collections import Counter
        maps = self.db.get("nvr_map") or {}
        if not maps:
            messagebox.showinfo(APP, "No NVR camera lists saved yet. Open 'Cameras in this NVR / DVR' first, "
                                     "or ask Claude to read your recorders once.")
            return
        # every camera live on the network right now
        live_cams = [{"ip": d.get("ip"), "name": d.get("name") or d.get("ip")}
                     for d in (getattr(self, "devices", []) or [])
                     if d.get("online") and d.get("ip") and core.CAT_CAM in str(d.get("category", ""))
                     and core.cctv_role(d) != "nvr"]
        mapped = NMAP.all_mapped_ips(self.db)                 # ip -> (nvr, chan, name)
        missing = [c for c in live_cams if c["ip"] not in mapped]
        # cross-recorder duplicates (same camera IP on >1 recorder) - these "use up" the slots
        allrec = [(ip, c["ip"]) for ip, rec in maps.items() for c in rec["channels"]]
        ipcount = Counter(ip for _, ip in allrec)
        dupes = {ip: [nv for nv, cip in allrec if cip == ip] for ip, n in ipcount.items() if n > 1}

        win = tk.Toplevel(self)
        win.title("Cameras not recorded on any NVR")
        win.transient(self)
        fr = ttk.Frame(win, padding=12)
        fr.pack(fill="both", expand=True)
        head = ("%d camera(s) are LIVE on the network but recorded on NO NVR." % len(missing)) if missing \
            else "Every live camera is recorded on an NVR."
        if dupes:
            head += "\n%d camera(s) are recorded on TWO NVRs (a wasted channel each): %s" % (
                len(dupes), ", ".join("%s (on %s)" % (ip, " & ".join(nv)) for ip, nv in dupes.items()))
            if missing:
                head += "\nThat's why a camera is un-recorded: free a duplicate channel and add the missing one."
        ttk.Label(fr, textvariable=tk.StringVar(value=head), foreground="#b91c1c" if missing else "#0f766e",
                  wraplength=560, justify="left").pack(anchor="w", pady=(0, 8))
        tv = make_tree(fr, ("camip", "name"), ("Camera IP", "Name on network"), (160, 320),
                       first=("#", 40), height=12, sr=False)
        for i, c in enumerate(sorted(missing, key=lambda x: core.ip_key(x["ip"])), 1):
            tv.insert("", "end", text=str(i), values=(c["ip"], c["name"]))
        if missing:
            def copy_list():
                self.clipboard_clear()
                self.clipboard_append("\n".join(c["ip"] for c in missing))
                messagebox.showinfo(APP, "Copied the missing camera IP(s) - add them to an NVR channel.")
            ttk.Button(fr, text="Copy missing IPs", command=copy_list).pack(anchor="w", pady=(8, 0))

    def _nvr_dupes(self):
        """Read every NVR/DVR on the network and find cameras added twice: within one recorder (offer to switch
        the duplicate channel off - confirmed) or across two recorders (notify only - deleting the wrong copy
        would lose a feed). Read-only except the confirmed channel-off."""
        import nd_dvrip as DV
        import nd_nvrdup as NDUP
        nvrs = [d for d in (getattr(self, "devices", []) or [])
                if d.get("ip") and core.CAT_CAM in str(d.get("category", "")) and core.cctv_role(d) == "nvr"]
        if not nvrs:
            messagebox.showinfo(APP, "No NVR/DVR found on the network yet. Run a Scan first.")
            return
        # resolve a login for each recorder on the Tk thread first (prompt-with-save if the saved one fails)
        creds = {}
        for d in nvrs:
            c = self._nvr_cred_or_ask(d["ip"])
            if c:
                creds[d["ip"]] = c
        if not creds:
            return
        win = tk.Toplevel(self)
        win.title("NVR/DVR cameras - duplicates & cameras not recorded")
        win.transient(self)
        win.geometry("720x560")                 # opens at a usable size (content loads async, so don't rely on it to grow)
        win.minsize(520, 360)
        win.resizable(True, True)
        fr = ttk.Frame(win, padding=12)
        fr.pack(fill="both", expand=True)
        status = tk.StringVar(value="Reading %d recorder(s)..." % len(nvrs))
        ttk.Label(fr, textvariable=status, foreground="#0f766e", wraplength=680, justify="left").pack(anchor="w")
        body = nd_tabs.scroll_area(fr)          # long duplicate/orphan lists scroll instead of cramming

        def work():
            recs = []
            for d in nvrs:
                cred = creds.get(d["ip"])
                if not cred:
                    continue
                try:
                    chans = DV.list_channels(d["ip"], cred[0], cred[1])
                except Exception:  # noqa: BLE001
                    continue
                recs.append({"nvr": d["ip"], "name": d.get("name") or d["ip"], "channels": chans})
            # Some recorders (code 607) don't report each channel's camera IP, only its NAME. Tie those channels
            # to the SCANNED camera of the same name - which has a real IP/MAC - so duplicate/orphan detection
            # still works without the NVR's cooperation.
            scanned = [{"ip": d.get("ip"), "mac": d.get("mac"), "name": d.get("name")}
                       for d in (getattr(self, "devices", []) or []) if d.get("ip")]
            NDUP.enrich_from_scan(recs, scanned)
            dups = NDUP.find_duplicates(recs)
            # How many channels do we actually have a camera IP for? The orphan check ("live but in no recorder")
            # is only trustworthy when most channels resolved to an IP. On recorders that hide channel IPs (code
            # 607) and whose channel names don't match the scan, almost nothing resolves - so EVERY camera would
            # look like an orphan, which is a false alarm. Only run the orphan check when coverage is good.
            total_ch = sum(len(r["channels"]) for r in recs)
            with_ip = sum(1 for r in recs for ch in r["channels"] if (ch.get("ip") or "").strip())
            coverage = (with_ip / total_ch) if total_ch else 0.0
            orphans = []
            if coverage >= 0.6:                           # at least 60% of channels have a known camera IP
                live = [{"ip": d.get("ip"), "name": d.get("name") or d.get("ip")}
                        for d in (getattr(self, "devices", []) or [])
                        if d.get("ip") and d.get("online") and core.CAT_CAM in str(d.get("category", ""))
                        and core.cctv_role(d) != "nvr"]
                orphans = NDUP.find_orphans(recs, live)
            self.q.put(("call", lambda: show(recs, dups, orphans, total_ch, with_ip)))

        def show(recs, dups, orphans, total_ch=0, with_ip=0):
            for w in body.winfo_children():
                w.destroy()
            within, cross = dups["within"], dups["cross"]
            if not recs:
                status.set("Couldn't read any recorder - add the NVR/DVR login in Setup > Camera/NVR/DVR logins.")
                return
            # orphans are only meaningful when we resolved most channels' camera IPs
            low_cov = total_ch and with_ip < 0.6 * total_ch
            has_maybe = dups.get("maybe_cross") or dups.get("maybe_within")
            if not within and not cross and not orphans and not has_maybe:
                if low_cov:
                    status.set("Read %d recorder(s), %d channel(s). These recorders don't report each channel's "
                               "camera IP (and their channel names don't match the scan), so I can't reliably say "
                               "which cameras are missing - I won't guess and flag them all. Duplicates by name are "
                               "still checked (none found). To get the missing-camera list, the NVR channel names "
                               "need to match the camera names in Devices, or the NVR must expose channel IPs."
                               % (len(recs), total_ch))
                else:
                    status.set("Read %d recorder(s). No duplicate cameras, and every live camera is on a recorder."
                               % len(recs))
                return
            if low_cov:
                ttk.Label(body, text="Note: these recorders don't report channel IPs, so the 'not in any recorder' "
                          "list is unreliable and is hidden. Duplicates found by channel name are shown below.",
                          wraplength=640, foreground="#92400e").pack(anchor="w", pady=(2, 6))
            if orphans:
                self._record_alert("warning", "%d camera(s) live on the network but in NO NVR/DVR (not recorded): %s"
                                   % (len(orphans), ", ".join(o["ip"] for o in orphans[:6])), "NVR check")
                ttk.Label(body, text="Live but NOT in any recorder (not being recorded):",
                          font=("", 9, "bold"), foreground="#b91c1c").pack(anchor="w", pady=(4, 2))
                for o in orphans:
                    ttk.Label(body, wraplength=560, justify="left",
                              text="  %s  %s" % (o["ip"], ("- " + o["name"]) if o["name"] else "")).pack(anchor="w")
            orphan_txt = ("%d live camera(s) in no recorder." % len(orphans)) if not low_cov \
                else "missing-camera list hidden (recorders don't report channel IPs)."
            status.set("Read %d recorder(s): %d duplicate within an NVR, %d on more than one NVR; %s"
                       % (len(recs), len(within), len(cross), orphan_txt))
            if cross:
                self._record_alert("warning", "%d camera(s) recorded by more than one NVR: %s"
                                   % (len(cross), ", ".join(x["camera"] for x in cross[:6])), "NVR check")
                ttk.Label(body, text="On more than one NVR (notify only - you choose which to keep):",
                          font=("", 9, "bold")).pack(anchor="w", pady=(4, 2))
                for x in cross:
                    where = "  +  ".join("%s ch%s" % (o["name"], o["chan"]) for o in x["on"])
                    ttk.Label(body, wraplength=560, justify="left",
                              text="  %s  ->  %s" % (x["camera"], where)).pack(anchor="w")
            if within:
                ttk.Label(body, text="Same camera twice in ONE NVR (safe to switch the extra channel off):",
                          font=("", 9, "bold")).pack(anchor="w", pady=(10, 2))
                for x in within:
                    row = ttk.Frame(body)
                    row.pack(fill="x", pady=1)
                    extra = x["channels"][1]            # keep the first channel, drop the later one
                    ttk.Label(row, wraplength=380, justify="left",
                              text="  %s on %s channels %s" % (x["camera"], x["name"],
                                                               ", ".join(map(str, x["channels"])))).pack(side="left")
                    ttk.Button(row, text="Switch off ch %d" % extra,
                               command=lambda nv=x["nvr"], nm=x["name"], ch=extra, cam=x["camera"]:
                               self._nvr_drop_dup(nv, nm, ch, cam)).pack(side="right")
            # NAME-only matches - NOT confirmed duplicates. Two different cameras can share a name (e.g. two real
            # 'FG AREA' cameras), so these are shown for review only, never with a delete button.
            maybe_cross = dups.get("maybe_cross", [])
            maybe_within = dups.get("maybe_within", [])
            if maybe_cross or maybe_within:
                ttk.Label(body, text="Same NAME on more than one channel - could be ONE camera added twice, or "
                          "TWO different cameras you gave the same name. Check before removing anything:",
                          font=("", 9, "bold"), foreground="#92400e", wraplength=640).pack(anchor="w", pady=(10, 2))
                for x in maybe_cross:
                    where = "  +  ".join("%s ch%s" % (o["name"], o["chan"]) for o in x["on"])
                    ttk.Label(body, wraplength=560, justify="left",
                              text="  '%s'  ->  %s" % (x["camera"], where)).pack(anchor="w")
                for x in maybe_within:
                    ttk.Label(body, wraplength=560, justify="left",
                              text="  '%s' on %s channels %s" % (x["camera"], x["name"],
                                                                 ", ".join(map(str, x["channels"])))).pack(anchor="w")

        threading.Thread(target=work, daemon=True).start()

    def _nvr_drop_dup(self, nvr_ip, nvr_name, chan, cam):
        if not messagebox.askyesno(APP, "Switch OFF channel %d on '%s'?\n\nThat channel is a DUPLICATE of camera "
                                   "%s (already on another channel of the same NVR). The channel slot stays - it "
                                   "just stops pulling this camera, and you can turn it back on in the NVR. "
                                   "Continue?" % (chan, nvr_name, cam)):
            return
        cred = self._xmeye_cred(nvr_ip)
        if not cred:
            messagebox.showinfo(APP, "No working login for this NVR.")
            return

        def work():
            try:
                ok = DV.disable_channel(nvr_ip, cred[0], cred[1], chan - 1)   # chan is 1-based
                msg = ("Channel %d switched off on %s." % (chan, nvr_name) if ok
                       else "Couldn't change channel %d on %s (its firmware didn't accept it)." % (chan, nvr_name))
            except Exception as e:  # noqa: BLE001
                msg = "Couldn't switch off channel %d: %s" % (chan, e)
            self.q.put(("call", lambda: messagebox.showinfo(APP, msg)))

        import nd_dvrip as DV
        threading.Thread(target=work, daemon=True).start()

    def _camera_fix(self):
        """Change a camera's IP, switch it to DHCP, or reboot it - directly from the app, no browser. Shows the
        free (unused) IPs first so a new fixed IP cannot clash. For XMeye / local-brand cameras (port 34567)."""
        from tkinter import simpledialog
        import nd_dvrip as DV
        ip = simpledialog.askstring(APP, "Camera to manage - type its current IP (e.g. 192.168.1.64):",
                                    parent=self)
        if not ip:
            return
        ip = ip.strip()
        used = {d.get("ip") for d in (getattr(self, "devices", []) or []) if d.get("ip")}
        free = IPFIX.free_ips(used, IPFIX.base24(ip)) if IPFIX.base24(ip) else []
        suggest = next((f for f in free if f != ip), ip)

        win = tk.Toplevel(self)
        win.title("Camera tools - " + ip)
        win.transient(self)
        win.resizable(False, False)
        frm = ttk.Frame(win, padding=12)
        frm.pack(fill="both", expand=True)
        ttk.Label(frm, text=f"Camera {ip}   (uses your saved camera login)").grid(
            row=0, column=0, columnspan=3, sticky="w", pady=(0, 2))
        ttk.Label(frm, text=("Free IPs on this range: " + ", ".join(free[:10])) if free else
                  "Run a scan to list free IPs on this range.",
                  foreground="#0f766e", wraplength=360).grid(row=1, column=0, columnspan=3, sticky="w", pady=(0, 8))
        ttk.Label(frm, text="New fixed IP:").grid(row=2, column=0, sticky="e")
        v_new = tk.StringVar(value=suggest)
        ttk.Entry(frm, textvariable=v_new, width=16).grid(row=2, column=1, sticky="w")
        status = tk.StringVar(value="")
        ttk.Label(frm, textvariable=status, foreground="#b45309", wraplength=360).grid(
            row=5, column=0, columnspan=3, sticky="w", pady=(8, 0))

        def run(fn, desc):
            status.set(desc + "...")

            def work():
                cred = self._xmeye_cred(ip)
                if not cred:
                    msg = "No working login for this camera. Add it in Setup > Camera/NVR/DVR logins."
                else:
                    try:
                        msg = fn(cred) or (desc + " done")
                    except Exception as e:  # noqa: BLE001
                        msg = "Failed: " + str(e)
                self.q.put(("call", lambda: status.set(msg)))

            threading.Thread(target=work, daemon=True).start()

        def set_ip(cred):
            new = v_new.get().strip()
            if new in used and new != ip:
                return "That IP is already used by another device - pick a free one from the list above."
            return DV.set_static_ip(ip, cred[0], cred[1], new)

        def set_mac(cred):
            mac_now = next((d.get("mac") for d in (getattr(self, "devices", []) or [])
                            if d.get("ip") == ip and d.get("mac")), ip)
            r = DV.set_mac(ip, cred[0], cred[1], IPFIX.gen_unique_mac(mac_now))
            return r.get("note") if isinstance(r, dict) else str(r)

        ttk.Button(frm, text="Set fixed IP", command=lambda: run(set_ip, "Setting IP")).grid(
            row=3, column=0, pady=6, padx=2)
        ttk.Button(frm, text="Switch to DHCP", command=lambda: run(
            lambda c: DV.set_dhcp(ip, c[0], c[1]), "Switching to DHCP")).grid(row=3, column=1, pady=6, padx=2)
        ttk.Button(frm, text="Reboot", command=lambda: run(
            lambda c: DV.reboot(ip, c[0], c[1]) or "reboot sent", "Rebooting")).grid(row=3, column=2, pady=6, padx=2)
        ttk.Button(frm, text="Set unique MAC (if supported)",
                   command=lambda: run(set_mac, "Setting MAC")).grid(row=6, column=0, columnspan=2, pady=(2, 0),
                                                                     padx=2, sticky="w")
        # Reach a camera on another subnet (can't open in browser / fixes fail): borrow a temp IP on its range.
        off = IPFIX.base24(ip) and IPFIX.base24(ip) != IPFIX.base24(self.lip or "")
        ttk.Button(frm, text=("Reach / open (other subnet)" if off else "Open in browser"),
                   command=lambda: self._camera_reach(ip, status)).grid(row=4, column=0, pady=(8, 0), padx=2)
        ttk.Button(frm, text="Close", command=win.destroy).grid(row=4, column=2, sticky="e", pady=(4, 0))

    def _iface_for_ip(self, ip):
        """Name of the Windows adapter that currently holds `ip` (for netsh add/delete address). '' if unknown."""
        if not core.IS_WIN:
            return ""
        try:
            out = core.run(["powershell", "-NoProfile", "-Command",
                            "(Get-NetIPAddress -IPAddress %s -AddressFamily IPv4)."
                            "InterfaceAlias" % ip], 8) or ""
            return out.strip().splitlines()[0].strip() if out.strip() else ""
        except Exception:  # noqa: BLE001
            return ""

    def _camera_reach(self, ip, status=None):
        """Open an off-subnet camera that the browser/fixes can't reach: add a temporary second IP on this PC
        in the camera's range (main network untouched), open the camera, offer one-click removal. Falls back
        to the manual guide if it needs admin or the adapter can't be found. Same-subnet: just open it."""
        def say(m):
            if status is not None:
                status.set(m)
        off = IPFIX.base24(ip) and IPFIX.base24(ip) != IPFIX.base24(self.lip or "")
        if not off:
            webbrowser.open(f"http://{ip}")
            say("Opened http://%s - if nothing loads, the camera's web page may be on another port." % ip)
            return
        guide = IPFIX.reach_guide(ip)
        if not (core.IS_WIN and core.is_admin()):
            messagebox.showinfo(APP, "To reach a camera on another subnet automatically, run Network Doctor as "
                                     "administrator.\n\nOr do it by hand:\n\n" + guide)
            return
        iface = self._iface_for_ip(self.lip or "")
        if not iface:
            messagebox.showinfo(APP, "Couldn't find this PC's network adapter automatically.\n\n" + guide)
            return
        used = {d.get("ip") for d in (getattr(self, "devices", []) or []) if d.get("ip")}
        temp = IPFIX.reach_ip(ip, used)
        if not temp:
            messagebox.showinfo(APP, "Couldn't pick a free temporary IP.\n\n" + guide)
            return
        r = core.run(IPFIX.netsh_add_argv(iface, temp), 12)
        say("Added temporary IP %s on '%s' - opening camera..." % (temp, iface))
        webbrowser.open(f"http://{ip}")

        def remove():
            core.run(IPFIX.netsh_del_argv(iface, temp), 12)
            say("Removed temporary IP %s. Main network unchanged." % temp)
            w.destroy()
        w = tk.Toplevel(self)
        w.title("Reach camera " + ip)
        w.transient(self)
        f = ttk.Frame(w, padding=12)
        f.pack(fill="both", expand=True)
        ttk.Label(f, wraplength=420, justify="left",
                  text=("Your PC now also answers on %s, so it can reach the camera at %s.\n\n"
                        "1. The camera's page should have opened in your browser - log in.\n"
                        "2. Change the camera's IP to your main range (e.g. a free %s.x), save.\n"
                        "3. Click 'Done - remove temporary IP' below.\n\n"
                        "Your main network kept working the whole time."
                        % (temp, ip, IPFIX.base24(self.lip or "") or "192.168.0"))).pack(anchor="w")
        if ("netsh" in (r or "").lower() and "not" in (r or "").lower()) or "requires elevation" in (r or "").lower():
            ttk.Label(f, text="(Adding the temp IP may have failed - if the camera doesn't open, use the manual "
                              "steps.)", foreground="#b45309", wraplength=420).pack(anchor="w", pady=(6, 0))
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(10, 0))
        ttk.Button(bar, text="Done - remove temporary IP", command=remove).pack(side="left")
        ttk.Button(bar, text="Open camera again", command=lambda: webbrowser.open(f"http://{ip}")).pack(side="left", padx=6)
        ttk.Button(bar, text="Show manual steps",
                   command=lambda: messagebox.showinfo(APP, guide)).pack(side="right")

    def _camera_health(self):
        """Fault report for every camera: reachable? login still works? default password? model + firmware.
        Safe fixes only (reboot, reset-to-DHCP, re-bind) - firmware is reported, never auto-flashed. Off-thread."""
        import nd_camhealth as H
        import nd_poecheck as PC
        import nd_dvrip as DV
        def _base24(ip):
            try:
                return ".".join((ip or "").split(".")[:3])
            except Exception:  # noqa: BLE001
                return ""
        my_net = _base24(self.lip)
        cams = [{"name": d.get("name") or d.get("ip"), "ip": d.get("ip"), "mac": d.get("mac", ""),
                 "online": bool(d.get("online")),
                 "offsubnet": bool(my_net) and _base24(d.get("ip")) != my_net}
                for d in (getattr(self, "devices", []) or [])
                if d.get("ip") and core.CAT_CAM in str(d.get("category", ""))]
        if not cams:
            messagebox.showinfo(APP, "No cameras in the device list yet.\n\nRun a scan - or 'Direct camera "
                                     "check' - first, then try the health report.")
            return
        self.var_status.set(f"Checking {len(cams)} camera(s)...")
        settings = self._settings()
        saved_store = settings.get("device_logins") or {}
        vault = SW.trylist_pairs(settings.get("cam_logins") or [])

        def ports_of(c):
            return PC.camera_ports_open(c["ip"])

        import nd_camline as CL

        def probe_login(c):
            if PC._tcp_open(c["ip"], DV.PORT, 0.6):          # XMeye / local cameras (port 34567)
                tries = []
                s = SW.saved_get(saved_store, c.get("mac", ""))
                if s:
                    tries.append((s, False))
                tries += [((u, p), False) for u, p in vault]
                tries += [((u, p), True) for u, p in H.COMMON_DEFAULTS]
                for (u, p), isdef in tries:
                    try:
                        info = DV.read_info(c["ip"], u, p)   # raises on a refused login
                        return info, {"user": u, "default": isdef or H.is_default(u, p)}
                    except Exception:  # noqa: BLE001
                        continue
                return None, None                            # reachable on 34567 but no login worked
            # Hikvision / Dahua HTTP cameras: flag ONLY if a common default password actually logs in
            if PC._tcp_open(c["ip"], 80, 0.5) or PC._tcp_open(c["ip"], 8000, 0.5):
                hit = CL.default_login_http(c["ip"], list(H.COMMON_DEFAULTS))
                if hit:
                    return None, {"user": hit[0], "default": True}
                return None, None
            return None, False

        def work():
            recs = H.report(cams, ports_of, probe_login)
            self.q.put(("call", lambda: self._camera_health_done(recs)))

        threading.Thread(target=work, daemon=True).start()

    def _camera_firmware(self):
        """Show every camera's recorded model + firmware (and version history). Safe: tracking only - the app
        never flashes firmware. The assisted-update + brick-recovery steps are in docs/CAMERA_FIRMWARE.md."""
        import nd_camreg as REG
        reg = self._settings().get("camera_registry") or {}
        cams = REG.cameras(reg)
        if not cams:
            messagebox.showinfo(APP, "No camera firmware recorded yet.\n\nRun 'Camera health report' once "
                                     "(while online) - it records each camera's model and firmware, and tracks "
                                     "any version change over time.")
            return
        lines = []
        for e in cams:
            lines.append(f"{e.get('name') or e.get('ip')}  ({e.get('ip')})   {e.get('model') or '?'}   "
                         f"fw {e.get('firmware') or '?'}   seen {e.get('last_seen', '')}")
            hist = e.get("history", [])
            if len(hist) > 1:
                lines.append("          firmware history: " + " -> ".join(h["ver"] for h in hist))
        messagebox.showinfo(APP, f"Recorded cameras ({len(cams)}):\n\n" + "\n".join(lines[:60]) +
                            "\n\nTo update firmware safely: back up each camera's config first (Restart & fix "
                            "camera IPs > config backup), apply the correct vendor file for that exact model, "
                            "then re-run the health report to confirm the new version. The app never flashes "
                            "firmware by itself - wrong firmware bricks a camera.")

    def _camera_health_done(self, recs):
        import nd_camhealth as H
        import nd_camreg as REG
        try:                                              # remember each camera's model + firmware across sessions
            reg = self._settings().setdefault("camera_registry", {})
            REG.record_all(reg, [{"name": r["name"], "ip": r["ip"], "mac": r["mac"], "model": r["model"],
                                  "firmware": r["firmware"]} for r in recs if r["status"] != "OFFLINE"])
            self._save_settings()
        except Exception:  # noqa: BLE001
            pass
        s = H.summary(recs)
        self.var_status.set(f"Camera health: {s['ok']} OK, {s['check']} to check, {s['offline']} offline")
        lines = []
        for r in recs:
            tag = {"OFFLINE": "OFFLINE", "CHECK": "CHECK  ", "OK": "OK     "}.get(r["status"], "")
            extra = [x for x in (r["model"], ("fw " + r["firmware"]) if r["firmware"] else "") if x]
            lines.append(f"{tag} {r['name']} ({r['ip']})" + ("   " + "  ".join(extra) if extra else ""))
            for i in r["issues"]:
                lines.append("          - " + i)
            if r["fix"]:
                lines.append("            fix: " + r["fix"])
        (messagebox.showwarning if (s["offline"] or s["check"]) else messagebox.showinfo)(
            APP, f"Camera health  -  {s['ok']} OK, {s['check']} to check, {s['offline']} offline\n\n"
            + "\n".join(lines[:60]) + "\n\n(Firmware is shown for you to update per-camera - the app never "
            "flashes firmware, to avoid bricking a camera.)")

    def _direct_camera_check(self):
        """Find cameras on a direct PoE link (no router / no DHCP). ONVIF + XMeye broadcast out of every network
        card (works for local/no-name brands, even with no IP), plus a brand-agnostic port sweep of every
        subnet this PC is on and of any camera subnet discovery reveals. Runs off-thread."""
        import nd_poecheck as PC
        from tkinter import simpledialog
        if not messagebox.askyesno(APP, "Direct camera check\n\nPlug this PC into the PoE switch that feeds the "
                                        "cameras, then click Yes.\n\nIt finds cameras by ONVIF + XMeye broadcast "
                                        "(works for local brands - no router or DHCP needed) and by scanning the "
                                        "cameras' subnet.\n\nTip: turn WiFi off so only the PoE cable is active. "
                                        "If you know the cameras' IP range you can enter it next.\n\nStart now?"):
            return
        extra = simpledialog.askstring(APP, "Camera IP range to scan (optional)\n\nIf you know it, type the first "
                                            "three numbers, e.g.  192.168.1\nLeave blank to auto-detect from this "
                                            "PC's network cards.", parent=self)
        extra = (extra or "").strip().rstrip(".")
        self.var_status.set("Direct camera check: listening for cameras...")

        def work():
            try:
                found = PC.discover(timeout=4.0)        # broadcast/multicast out of every card, resent 3x
            except Exception:  # noqa: BLE001
                found = []
            # build the list of IPs to port-scan: every local /24 (skip APIPA 169.254), each discovered camera's
            # /24, and any range the user typed - so coverage does not depend on the PC being on one right subnet.
            targets = set()
            try:
                for lip in PC.local_ipv4s():
                    # skip APIPA /24 (swept by ARP instead) and VPN/CGNAT cards (e.g. Tailscale 100.64/10) -
                    # a direct PoE check must not reach across a tunnel and list a remote camera.
                    if lip and not lip.startswith("169.254") and PC.is_local_link(lip):
                        targets.update(PC.subnet_ips(lip))
                for c in found:
                    if c.get("ip") and PC.is_local_link(c["ip"]):
                        targets.update(PC.subnet_ips(c["ip"]))
                if extra and extra.count(".") == 2:
                    targets.update("%s.%d" % (extra, n) for n in range(1, 255))
            except Exception:  # noqa: BLE001
                pass
            try:
                swept = PC.sweep_many(sorted(targets)) if targets else []
            except Exception:  # noqa: BLE001
                swept = []
            seen = {c.get("ip") for c in found if c.get("ip")}
            for s in swept:
                if s["ip"] not in seen:
                    found.append(s)
                    seen.add(s["ip"])
            # ARP-sweep the common camera subnets - finds a camera on a DIFFERENT subnet (the classic "4th
            # camera won't show" case) because ARP is a Layer-2 broadcast that crosses subnets on one switch.
            try:
                if core.scapy_ok():
                    arp = PC.arp_sweep(PC.COMMON_SUBNETS,
                                       lambda net: core.scapy_arp_all_replies(net, self.gw or ""))
                    for a in arp:
                        if a["ip"] not in seen and a["ip"] != self.lip:
                            found.append(a)
                            seen.add(a["ip"])
            except Exception:  # noqa: BLE001
                pass
            # Keep only cameras on a directly-connected local link (PoE/LAN). Drops anything discovered over a
            # VPN/CGNAT card (Tailscale 100.64/10) or the WAN - those are not on this PoE switch.
            found = [c for c in found if PC.is_local_link(c.get("ip", ""))]
            self.q.put(("call", lambda: self._direct_camera_done(found)))

        threading.Thread(target=work, daemon=True).start()

    def _direct_camera_done(self, cams):
        self.var_status.set(f"Direct camera check: {len(cams)} camera(s) found")
        if not cams:
            messagebox.showinfo(APP, "No cameras answered on this link.\n\nCheck: the PC is plugged into the PoE "
                                     "switch, the cameras have power (PoE), and - for the subnet scan - set this "
                                     "PC's IP to the cameras' range (e.g. 192.168.1.50) if you know it.")
            return
        lines = []
        for c in cams:
            bits = [c.get("ip") or "?"]
            if c.get("brand") or c.get("guess"):
                bits.append(c.get("brand") or c.get("guess"))
            if c.get("model"):
                bits.append(c["model"])
            if c.get("mac"):
                bits.append(c["mac"])
            how = ", ".join(c.get("seen_by") or [])
            port = c.get("port")
            tail = (f"  [{how}]" if how else "") + (f" port {port} open" if port else "")
            lines.append("  " + "  -  ".join(bits) + tail)
        messagebox.showinfo(APP, f"{len(cams)} camera(s) connected on this link:\n\n" + "\n".join(lines[:40]) +
                            "\n\n(Found by ONVIF/XMeye broadcast and subnet scan - these are powered and "
                            "connected right now.)")

    def _tab_computers(self):
        self._category_page(
            "computers", "PCs & laptops", (core.CAT_PC,),
            [("PC Care (clean & repair)", lambda: self.show_tab("pccare")),
             ("Usage per computer", lambda: self.show_tab("usage")),
             ("Bandwidth plan", lambda: self.show_tab("bwplan"))],
            intro="Every computer and laptop on the network. Open PC Care to clean and repair a PC, or Usage to "
                  "see what each one is using.")

    def _tab_setup(self):
        f = nd_tabs.scroll_area(self.nav.page("setup"))   # a long page of cards - let it scroll, not cram
        top = nd_tabs.section_card(f, "Quick actions", "#334155")
        qbar = nd_tabs.ButtonBar(top, pady=(0, 0), bg=nd_theme.CARD)
        qbar.add("Copy router commands", self.copy_setup)
        qbar.add("Allow in Windows Firewall", self.firewall)
        qbar.add("Update threat lists", lambda: threading.Thread(
            target=self.reload_threats, args=(True,), daemon=True).start())
        qbar.add("Reset dismissed issues", self._reset_dismissed_issues)
        # Rakesh, 24 Dec: 'my own pc is showing stale'. One-click force-update for the PS agent on
        # THIS PC - launches networkdoctor-agent.ps1 -Mode update which pulls the latest from
        # /api/agent-dist (served by this very admin app over its own LAN port), replaces the ps1,
        # restarts and reports. Fixes the common 'agent 2.9.48 stuck for 27h' case without hunting
        # for a terminal.
        qbar.add("Update agent on THIS PC now", self._force_update_local_agent)
        # Rakesh, 24 Dec: 'simple copy paste it directly share with claude'. One tap -> markdown
        # diagnostic report on the clipboard (versions, cloud health, stale fleet, timings, flagged
        # issues from the last 24h). Paste into any new Claude chat and he has full context.
        qbar.add("Copy report for Claude", self._copy_diag_to_clipboard)
        self.var_threat = tk.StringVar(value="Threat lists: loading...")
        ttk.Label(top, textvariable=self.var_threat).pack(anchor="w", padx=4, pady=(4, 0))
        # Simple / Full menu (Rakesh, 14 Dec: the store copy should be compact). Simple hides the advanced IT tabs
        # (Advanced Network, This PC & Wi-Fi, Firewall); Full shows everything. Takes effect on the next start.
        viewc = nd_tabs.section_card(f, "App menu", "#0369a1")
        self.var_simple = tk.BooleanVar(value=bool(self._settings().get("simple_mode", False)))

        def _toggle_simple():
            self._settings()["simple_mode"] = bool(self.var_simple.get())
            self._save_settings()
            from tkinter import messagebox
            messagebox.showinfo(APP, "Saved. Close and reopen Network Doctor to apply the menu change.")
        ttk.Checkbutton(viewc, text="Simple menu (hide Advanced Network, This PC & Wi-Fi and Firewall - best for a "
                                    "basic user)", variable=self.var_simple, command=_toggle_simple).pack(anchor="w")
        rep = nd_tabs.section_card(f, "Daily report & learning", "#7c3aed")
        ttk.Button(rep, text="Daily report", command=self._daily_report_now).pack(side="left")
        ttk.Button(rep, text="Teach the brain", command=self._teach_brain).pack(side="left", padx=6)
        ttk.Label(rep, text="   A report of today's issues & fixes is saved to your Reports folder each day.",
                  ).pack(side="left")
        cam = nd_tabs.section_card(f, "Cameras & PoE power", "#b45309")
        ttk.Button(cam, text="Check camera pictures", command=self._camera_picture_check).pack(side="left")
        ttk.Label(cam, text="   Catches a frozen / covered camera that still pings.    PoE budget (W):").pack(
            side="left")
        self.var_poe_budget = tk.StringVar(value=str(self._settings().get("poe_budget_w", 0) or ""))
        ep = ttk.Entry(cam, textvariable=self.var_poe_budget, width=6)
        ep.pack(side="left")
        ep.bind("<FocusOut>", lambda _e: self._save_poe_budget())
        ttk.Label(cam, text="(your PoE switch/injector watts - 0 = off)").pack(side="left", padx=6)
        acc = nd_tabs.section_card(f, "WiFi access & whitelist", "#0369a1")
        ttk.Button(acc, text="Let blocked devices connect", command=self._fix_access).pack(side="left")
        ttk.Button(acc, text="Whitelist devices", command=self._edit_whitelist).pack(side="left", padx=6)
        ttk.Button(acc, text="Turn on SNMP (safe)", command=self._snmp_button).pack(side="left")
        ttk.Label(acc, text="   Fixes 'reply-only' ARP that blocks unbound phones; whitelisted devices are always "
                            "allowed internet and never blocked.").pack(side="left")
        up = nd_tabs.section_card(f, "App updates", "#0f766e")
        ttk.Button(up, text="Check for updates", command=lambda: self.check_updates(False)).pack(side="left")
        ttk.Label(up, text="   New versions:").pack(side="left")
        self.var_updmode = tk.StringVar(value=self._update_mode())
        cbu = ttk.Combobox(up, textvariable=self.var_updmode, values=list(self.UPDATE_MODES), width=34, state="readonly")
        cbu.pack(side="left", padx=4)

        def _mode(_=None):
            self._settings()["update_mode"] = self.UPDATE_MODES[self.var_updmode.get()]
            self._save_settings()
            if self.UPDATE_MODES[self.var_updmode.get()] != "off":
                self.check_updates(True, force=True)
        cbu.bind("<<ComboboxSelected>>", _mode)
        self.var_upd = tk.StringVar(value=f"Version {VERSION}")
        ttk.Label(up, textvariable=self.var_upd).pack(side="left", padx=10)
        ttk.Button(up, text="Release page", command=lambda: webbrowser.open(U.RELEASES_PAGE)).pack(side="right")
        st = self._settings()
        au = nd_tabs.section_card(f, "Automatic checks (24/7)", "#047857")
        ttk.Label(au, text="Full scan every").pack(side="left")
        self.var_full_min = tk.StringVar(value=str(st.get("auto_full_min", 30)))
        cb1 = ttk.Combobox(au, textvariable=self.var_full_min, values=["off", "15", "30", "60", "120"], width=5,
                           state="readonly")
        cb1.pack(side="left", padx=(4, 2))
        ttk.Label(au, text="min      Loop / conflict check every").pack(side="left")
        self.var_quick_min = tk.StringVar(value=str(st.get("auto_quick_min", 5)))
        cb2 = ttk.Combobox(au, textvariable=self.var_quick_min, values=["off", "2", "5", "10", "15"], width=5,
                           state="readonly")
        cb2.pack(side="left", padx=(4, 2))
        ttk.Label(au, text="min").pack(side="left")
        for cb in (cb1, cb2):
            cb.bind("<<ComboboxSelected>>", lambda e: self._save_auto())
        self.var_alerts = tk.BooleanVar(value=st.get("alerts", True))
        ttk.Checkbutton(au, text="Pop-up + sound for new problems", variable=self.var_alerts,
                        command=self._save_auto).pack(side="left", padx=12)
        self.var_alert_new = tk.BooleanVar(value=st.get("alert_new", True))
        ttk.Checkbutton(au, text="Alert when a device joins or stops answering", variable=self.var_alert_new,
                        command=self._save_auto).pack(side="left", padx=4)
        self.var_autostart = tk.BooleanVar(value=self._autostart_enabled())
        ttk.Checkbutton(au, text="Start with Windows" if core.IS_WIN else "Start at login",
                        variable=self.var_autostart, command=self.toggle_autostart).pack(side="left", padx=4)
        ttk.Button(au, text="Health log", command=self.open_health_log).pack(side="right")
        ttk.Button(au, text="Run check now", command=lambda: self.start_quick(manual=True)).pack(side="right", padx=6)
        # Keep this PC on its fixed IP and keep office DNS clean (Rakesh, 9 Dec: PC drifted to .118, DNS listed
        # dead .20/.70 before 8.8.8.8). One button pins THIS PC to .70 on the router by its MAC and sets DHCP DNS
        # to "this PC, 8.8.8.8" so names work when the PC is on and fall straight back to 8.8.8.8 when it's off.
        myc = nd_tabs.section_card(f, "Keep my PC on .70 and fix office DNS", "#b45309")
        self.var_mypc_info = tk.StringVar(value="")
        ttk.Button(myc, text="Pin my PC to .70 + fix DNS", command=self._pin_my_pc).pack(side="left")
        ttk.Label(myc, textvariable=self.var_mypc_info, font=("Segoe UI", 10, "bold")).pack(side="left", padx=12)
        ttk.Label(f, text="This reserves 192.168.0.70 for THIS PC on the router (by its network card), so it "
                          "always gets .70 instead of a random address, and sets every PC's DNS to this PC first "
                          "then 8.8.8.8 - so website names stay accurate while this PC is on, and the office "
                          "keeps working on 8.8.8.8 the moment it is off. Needs the router login saved below.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        # Keep every permanent device (cameras, NVR/DVR, switches, printers) pinned to a FIXED IP on the router,
        # automatically, so IP conflicts and the daily "likely DHCP" churn stop for good (Rakesh, 10 Dec).
        fx = nd_tabs.section_card(f, "Keep cameras, NVR/DVR, switches & printers on fixed IPs", "#047857")
        self.var_autoreserve = tk.BooleanVar(value=self._settings().get("auto_reserve_fixed", True))
        ttk.Checkbutton(fx, text="Automatically pin permanent devices to a fixed IP", variable=self.var_autoreserve,
                        command=self._toggle_autoreserve).pack(side="left")
        ttk.Button(fx, text="Pin all now", command=lambda: threading.Thread(
            target=lambda: self._autoreserve_fixed(force=True), daemon=True).start()).pack(side="left", padx=10)
        ttk.Label(f, text="Each camera, NVR/DVR, switch and printer is reserved on the router at the IP it already "
                          "has (nothing is moved, so no camera needs re-adding in the NVR). After this they keep the "
                          "same IP after every power cut - no IP conflicts, no loops, and no need to re-check them. "
                          "Phones and PCs are left on DHCP. Needs the router login saved below.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        ph = nd_tabs.section_card(f, "Phone app link (office LAN only)", "#1d4ed8")
        self.var_share = tk.BooleanVar(value=self._settings().get("share_enabled", False))
        ttk.Checkbutton(ph, text="Allow the Network Doctor phone app to connect", variable=self.var_share,
                        command=self.toggle_share).pack(side="left")
        self.var_share_info = tk.StringVar(value="off")
        ttk.Label(ph, textvariable=self.var_share_info, font=("Segoe UI", 10, "bold")).pack(side="left", padx=12)
        ttk.Button(ph, text="Remove paired phones", command=self.forget_phones).pack(side="right")
        ttk.Button(ph, text="New pairing code", command=self.new_share_code).pack(side="right", padx=6)
        # Password-lock the productivity screenshots (Rakesh, 11 Dec). Set here; never stored in the app's code -
        # only a salted check is saved, and the screenshots on disk are encrypted with the password.
        sc = nd_tabs.section_card(f, "Screenshot password (locks the productivity screenshots)", "#7c3aed")
        self.var_shotpw_info = tk.StringVar(
            value="ON - screenshots are encrypted with your password" if self._settings().get("shot_vault")
            else "off - screenshots are protected only by the folder lock")
        ttk.Button(sc, text="Set / change password", command=self._set_shot_password).pack(side="left")
        ttk.Button(sc, text="Turn off", command=self._clear_shot_password).pack(side="left", padx=6)
        ttk.Label(sc, textvariable=self.var_shotpw_info, font=("Segoe UI", 10, "bold")).pack(side="left", padx=12)
        ttk.Label(f, text="When set, every screenshot is encrypted on this PC with your password - nobody can open "
                          "one without it, not even on this PC. You type the password once per session to view them "
                          "in the Day timeline. The password is never saved in the app or sent anywhere; if you "
                          "forget it, the existing screenshots cannot be opened again.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        # Remote access from outside the office (Rakesh, 9 Dec: "mobile not connecting from outside"). Tailscale
        # gives this PC a fixed 100.x address that works from anywhere and never changes, so the phone saves it
        # once. One button installs + signs in; the status shows the address, which the phone adopts by itself.
        # ONE "Remote access" card with the two ways to reach the PC from outside, so they aren't two look-alike
        # sections (Rakesh, 15 Dec: "remote access from anywhere and without Tailscale look the same - merge them").
        # Direct (router port-forward) is the recommended, nothing-on-phone way; Tailscale is the fallback for an
        # office without a fixed public IP.
        rm = nd_tabs.section_card(f, "Remote access - use the app from outside the office", "#0f766e")
        self.var_remote_info = tk.StringVar(value="checking...")
        ttk.Label(rm, text="Recommended - Direct (no Tailscale, nothing on the phone):",
                  font=("Segoe UI", 9, "bold"), foreground="#0f766e").pack(anchor="w")
        drbar = nd_tabs.ButtonBar(rm, pady=(2, 2), bg=nd_theme.CARD)
        drbar.add("Turn on direct remote access", self._direct_remote_setup)
        drbar.add("Turn off", self._direct_remote_undo)
        ttk.Label(rm, text="Opens ONE port on your router straight to this PC, so the phone reaches the office from "
                  "anywhere - no Tailscale, no VPN, nothing to switch on. Safe: the app still needs your phone's "
                  "saved key, and the router admin/API stay closed. Needs the router login saved below and a fixed "
                  "public IP.", foreground="#667085", wraplength=1040, justify="left").pack(anchor="w", pady=(0, 6))
        ttk.Separator(rm, orient="horizontal").pack(fill="x", pady=4)
        ttk.Label(rm, text="Alternative - Tailscale (for an office without a fixed public IP):",
                  font=("Segoe UI", 9, "bold"), foreground="#b45309").pack(anchor="w")
        tsbar = nd_tabs.ButtonBar(rm, pady=(2, 2), bg=nd_theme.CARD)
        tsbar.add("Turn on remote access (Tailscale)", self._remote_access_setup)
        tb = ttk.Label(rm, textvariable=self.var_remote_info, font=("Segoe UI", 10, "bold"))
        tsbar._btns.append(tb)
        tsbar.add("How it works", self._remote_access_help)
        ttk.Label(rm, text="Keeps the PC reachable over an encrypted private link (not open to the internet). Use "
                  "this only if Direct can't be used. The PC must stay on.", foreground="#667085",
                  wraplength=1040, justify="left").pack(anchor="w", pady=(0, 6))
        self.after(800, self._remote_access_refresh)
        # Direct VPN to the office over the fixed public IP - no Tailscale, no PC (Rakesh, 9 Dec). Sets up an
        # L2TP/IPsec VPN on the router the hacker-safe way and shows the phone connection details once.
        vp = nd_tabs.section_card(f, "Phone VPN - connect from anywhere without the PC (fixed public IP)", "#7c3aed")
        ttk.Button(vp, text="Set up phone VPN", command=self._vpn_setup).pack(side="left")
        ttk.Button(vp, text="Turn off VPN", command=self._vpn_undo).pack(side="left", padx=6)
        ttk.Button(vp, text="How it works", command=self._vpn_help).pack(side="right")
        ttk.Label(f, text="Sets up a secure L2TP/IPsec VPN on the router so your phone connects straight to the "
                          "office over your fixed public internet IP - no Tailscale and no PC needed. Only the "
                          "encrypted VPN is exposed (never the router's admin or the raw API), and the tunnel "
                          "needs both a secret key and a VPN password. After connecting, the phone can scan, fix "
                          "and quarantine over the router exactly as on office Wi-Fi.", foreground="#667085",
                  wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        # Owner Pro activation: set your email + a secret once, then sign in on the phone to turn on Pro
        # (which enables remote access from anywhere). This is the owner-only unlock for your own build.
        ow = nd_tabs.section_card(f, "Pro / owner sign-in (unlocks remote access from your phone)", "#047857")
        import nd_owner as OW
        _cfg = OW.owner_config(core.DATA_DIR) or {}
        ttk.Label(ow, text="Owner email:").pack(side="left")
        self.var_owner_email = tk.StringVar(value=_cfg.get("email", ""))
        ttk.Entry(ow, textvariable=self.var_owner_email, width=26).pack(side="left", padx=4)
        self.var_owner_info = tk.StringVar(
            value=("Pro ON (owner)" if core.IS_PRO else "Set your email, then press 'Set / show secret'"))
        ttk.Button(ow, text="Sign in with Google (Pro)", style="Big.TButton",
                   command=self._pro_google_signin).pack(side="left", padx=6)
        ttk.Button(ow, text="Set / show secret", command=self._owner_set).pack(side="left", padx=6)
        ttk.Button(ow, text="Sign out everywhere", command=self._owner_logout).pack(side="right")
        ttk.Label(ow, textvariable=self.var_owner_info, font=("Segoe UI", 10, "bold")).pack(side="left", padx=10)
        tel = nd_tabs.section_card(f, "Help improve Network Doctor (optional)", "#64748b")
        self.var_telemetry = tk.BooleanVar(value=self.telemetry.enabled)
        self.chk_telemetry = ttk.Checkbutton(tel, text="Send anonymous usage & crash reports",
                                             variable=self.var_telemetry, command=self._telemetry_toggle)
        self.chk_telemetry.pack(side="left")
        ttk.Label(tel, text="Admin address:").pack(side="left", padx=(12, 2))
        self.var_telemetry_url = tk.StringVar(value=self.telemetry.admin_url() or TL.DEFAULT_ADMIN_URL)
        e = ttk.Entry(tel, textvariable=self.var_telemetry_url, width=34)
        e.pack(side="left")
        e.bind("<FocusOut>", lambda _e: self._telemetry_save_url())
        ttk.Button(tel, text="What gets sent?", command=self._telemetry_preview).pack(side="left", padx=(8, 2))
        ttk.Button(tel, text="Send now", command=self._telemetry_send_now).pack(side="left")
        self.btn_telemetry_lock = ttk.Button(tel, text="", command=self._telemetry_lock_toggle)
        self.btn_telemetry_lock.pack(side="left", padx=(8, 2))
        self._telemetry_lock_refresh()
        ttk.Label(f, text="Never sent: IP addresses, host names, user names, passwords or anything scanned - "
                          "only which features get used and sanitised crash details, tagged with a random id "
                          "no one can trace back to you. Off by default. The admin address is the developer's "
                          "own Remote access tunnel (see above) - leave it blank and nothing is sent even if "
                          "this is switched on. 'Lock' is for a managed PC: it switches reporting on and keeps "
                          "it on from this console - only someone sitting at this PC can unlock it - but never "
                          "hides it; this page keeps showing it is on.", foreground="#667085", wraplength=1100,
                  justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        rs = nd_tabs.section_card(f, "Backup & reset / change device", "#b91c1c")
        ttk.Button(rs, text="Backup now", command=self._backup_now).pack(side="left")
        ttk.Button(rs, text="Full reset (start over)", command=self._factory_reset).pack(side="left", padx=(8, 0))
        ttk.Button(rs, text="Backup folder...", command=self._pick_backup_dir).pack(side="left", padx=(8, 0))
        ttk.Button(rs, text="Get PC agent (download)", command=self._get_pc_agent).pack(side="left", padx=(8, 0))
        ttk.Label(rs, text="Backup now saves a full zip of everything this app stored to your "
                  "NetworkDoctor-Backups folder. Full reset ALWAYS makes that backup first, then clears "
                  "everything on this PC (paired phones, report key, Pro sign-in, tags and logins, phone controls, "
                  "and all screenshots, history and logs) - so nothing is lost. Use reset before moving to another "
                  "PC or leaving. It never touches your PCs, cameras or router.",
                  foreground="#667085", wraplength=1040, justify="left").pack(anchor="w", pady=(0, 6))
        dnsf = nd_tabs.section_card(f, "Website names & filtering", "#4338ca")
        self.var_dnsfilter = tk.BooleanVar(value=bool(st.get("dnsfilter_always_on")))
        ttk.Checkbutton(dnsf, text="Always learn website names / filter sites (keeps running across restarts)",
                        variable=self.var_dnsfilter, command=self._dnsfilter_toggle).pack(side="left")
        self.var_dnsfilter_info = tk.StringVar(value="")
        ttk.Label(dnsf, textvariable=self.var_dnsfilter_info, foreground="#5b21b6").pack(side="left", padx=12)
        ttk.Button(dnsf, text="Tools tab (block lists, categories)",
                   command=lambda: self.show_tab("tools")).pack(side="left", padx=(8, 0))
        self._dnsfilter_info_refresh()
        ip = self.lip or "this PC's IP"
        ttk.Label(f, text=f"Devices in 'Analyse' / Usage that only show a generic owner (Akamai CDN, Google "
                          f"services...) have not had their real website name learned yet - Network Doctor learns "
                          f"it by answering each device's own DNS look-ups. To get the real names (and be able "
                          f"to filter sites): turn this on, AND set the router's DHCP DNS server to {ip} (Tools "
                          f"tab has the exact place). Needs this PC kept on and administrator rights (port 53).",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(0, 6))
        ro = nd_tabs.section_card(f, "Router login (optional) - apply changes on a MikroTik and run router commands",
                                  "#7c3aed")
        r = st.get("router_api") or {}
        self.var_ro_host = tk.StringVar(value=RO.clean_host(r.get("host")) or self.gw or "")
        self.var_ro_user = tk.StringVar(value=r.get("user", ""))
        self.var_ro_pw = tk.StringVar(value=RO.unprotect(r.get("pw", "")) if r.get("pw") else "")
        self.var_ro_ssl = tk.BooleanVar(value=bool(r.get("ssl")))
        for lbl, var, w, show in (("Router IP", self.var_ro_host, 15, ""), ("User", self.var_ro_user, 12, ""),
                                  ("Password", self.var_ro_pw, 14, "*")):
            ttk.Label(ro, text=lbl + ":").pack(side="left", padx=(6, 2))
            ttk.Entry(ro, textvariable=var, width=w, show=show).pack(side="left")
        ttk.Checkbutton(ro, text="API-SSL (8729)", variable=self.var_ro_ssl).pack(side="left", padx=6)
        ttk.Button(ro, text="Save + test", command=self.router_save_test).pack(side="left", padx=4)
        ttk.Button(ro, text="Apply router settings now", command=lambda: self.router_apply(
            M.router_setup_commands(self.lip), "Router settings (NetFlow, log, SNMP, loop protection)")).pack(
            side="left", padx=4)
        ttk.Button(ro, text="Show Wi-Fi password", command=self.router_wifi_password).pack(side="left", padx=4)
        ttk.Button(ro, text="Forget login", command=self.router_forget).pack(side="right")
        self.var_ro_info = tk.StringVar(value="saved - " + (r.get("ident") or "") if r.get("user") else
                                        "not set: commands are shown to paste in WinBox instead")
        ttk.Label(f, textvariable=self.var_ro_info, foreground="#5b21b6").pack(anchor="w", padx=8)
        ttk.Label(f, text="Not a MikroTik, or no router login? Blocking a single device's internet (the phone "
                          "app's Block button, the right-click menu's \"Block internet\", and Auto-defense) "
                          "still works on any router or access point - it runs from this PC (ARP method) "
                          "instead of the router, and needs administrator rights plus Npcap (Tools > \"Setup "
                          "check - what is missing\" has 'Get Npcap'). Site-wide whitelist/blocklist (above), "
                          "connected devices and usage already work on any router too, without any of this.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(2, 6))
        # Remote reporting: a public HTTPS endpoint so laptops OUTSIDE the office still report usage + details
        # (Rakesh, 15 Dec: 10-30 remote users). The agent tries the LAN first, then this - so one agent works both
        # in-office and remote. Must be https:// for safety (the key + data travel over the internet).
        rr = nd_tabs.section_card(f, "Remote reporting - get data from laptops OUTSIDE the office (over the internet)",
                                  "#b45309")
        self.var_pubrep = tk.StringVar(value=str(st.get("public_report_url") or ""))
        ttk.Label(rr, text="Public HTTPS address:").pack(side="left", padx=(6, 2))
        ttk.Entry(rr, textvariable=self.var_pubrep, width=42).pack(side="left")
        ttk.Button(rr, text="Save", command=self._save_public_report).pack(side="left", padx=4)
        ttk.Button(rr, text="Test", command=self._test_public_report).pack(side="left", padx=4)
        ttk.Button(rr, text="Clear", command=lambda: (self.var_pubrep.set(""), self._save_public_report())).pack(
            side="right")
        self.var_pubrep_info = tk.StringVar(value=("saved: " + st.get("public_report_url")) if st.get(
            "public_report_url") else "not set - remote laptops report only when on the office network")
        ttk.Label(f, textvariable=self.var_pubrep_info, foreground="#9a3412").pack(anchor="w", padx=8)
        ttk.Label(f, text="For laptops used outside the office, give an HTTPS address that reaches this PC's "
                          "reporting port from the internet - e.g. a Cloudflare Tunnel (https://nd.yourdomain.com) "
                          "or your office's public IP behind an HTTPS reverse proxy. Use https:// only: the report "
                          "key and the usage data travel over the internet. Office PCs keep using the fast local "
                          "network automatically; only laptops that can't reach it fall through to this. The remote "
                          "laptop then needs the agent installed once (make the 1-file setup below and run it on "
                          "that laptop). Ask me for the exact tunnel setup steps.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(2, 6))
        dep = nd_tabs.section_card(f, "Deploy the PC agent to all computers (save one admin login, install "
                                      "everywhere - no visiting each PC)", "#0f766e")
        self.var_dep_label = tk.StringVar(value="office-admin")
        self.var_dep_user = tk.StringVar()
        self.var_dep_pw = tk.StringVar()
        # Credential fields stay on one row; the action buttons go into a WRAPPING bar below so none is clipped
        # on a narrow window ("Allow agent removal" was showing as "Allo") (Rakesh, 15 Dec).
        credrow = tk.Frame(dep, bg=nd_theme.CARD)
        credrow.pack(fill="x")
        for lbl, var, w, show in (("Label", self.var_dep_label, 12, ""), ("Admin user", self.var_dep_user, 14, ""),
                                  ("Password", self.var_dep_pw, 14, "*")):
            ttk.Label(credrow, text=lbl + ":").pack(side="left", padx=(6, 2))
            ttk.Entry(credrow, textvariable=var, width=w, show=show).pack(side="left")
        ttk.Button(credrow, text="Save login", command=self._agent_cred_save).pack(side="left", padx=4)
        depbar = nd_tabs.ButtonBar(dep, pady=(4, 2), bg=nd_theme.CARD)
        depbar.add("Install / update agent on all PCs", self._agent_deploy_all)
        depbar.add("Make 1-file setup (copy to any PC, double-click)", self._make_enabler)
        depbar.add("Queue setup on all reachable PCs (auto-runs at next login)", self._push_enabler_startup)
        depbar.add("Allow agent removal (tamper-off)", self._allow_agent_removal)
        self.var_autodeploy = tk.BooleanVar(value=bool(self._settings().get("auto_deploy_agent", False)))
        chk = ttk.Checkbutton(depbar.frame, text="Auto-install on permanent PCs (skip guests)",
                              variable=self.var_autodeploy, command=self._toggle_autodeploy)
        depbar._btns.append(chk)
        self.var_dep_info = tk.StringVar(value=self._agent_cred_summary())
        ttk.Label(f, textvariable=self.var_dep_info, foreground="#0f766e").pack(anchor="w", padx=8)
        ttk.Label(f, text="Saves an encrypted Windows admin login and installs the agent on every online PC over "
                          "the admin share (C$) - no need to visit each PC. The agent reports usage / app names "
                          "and gives staff the 'Fix my PC' button. Needs File & Printer Sharing on; on workgroup "
                          "PCs also LocalAccountTokenFilterPolicy=1. After the first install, PCs self-update "
                          "within ~2 minutes, so you only do this once per PC.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(2, 6))

        rec = nd_tabs.section_card(f, "Recorders - keep the usage history while this PC is off", "#1d4ed8")
        bar = ttk.Frame(rec)
        bar.pack(fill="x")
        ttk.Button(bar, text="Make recorder", command=self._recorder_make).pack(side="left", padx=4)
        ttk.Button(bar, text="Stop recording", command=self._recorder_stop).pack(side="left", padx=4)
        ttk.Button(bar, text="Import now", command=lambda: self._recorders_import(manual=True)).pack(side="left", padx=4)
        ttk.Button(bar, text="Refresh", command=self._recorders_refresh).pack(side="left", padx=4)
        cols = (("pc", "PC", 150), ("ip", "IP", 110), ("state", "Status", 360), ("last", "Last data", 110),
                ("wait", "Files waiting", 90), ("imp", "Files imported", 100))
        self.tree_rec = ttk.Treeview(rec, columns=[c[0] for c in cols], show="headings", height=4)
        for k, t, w in cols:
            self.tree_rec.heading(k, text=t)
            self.tree_rec.column(k, width=w, anchor="w")
        self.tree_rec.pack(fill="x", pady=(6, 0))
        self.var_rec_info = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.var_rec_info, foreground="#1d4ed8").pack(anchor="w", padx=8)
        ttk.Label(f, text="The router sends its traffic data only to this PC, so hours when it is off were lost. "
                          "A recorder is another office PC with the agent that also gets a copy and saves it; when "
                          "this PC is on again, everything is added automatically (every 2 minutes). Seconds this "
                          "PC already received, or another recorder already gave, are never counted twice.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(2, 6))
        self.after(1500, self._recorders_refresh)

        cam = nd_tabs.section_card(f, "Camera / NVR / DVR logins - save once, the Login sweep tries them "
                                      "automatically (no re-typing)", "#b45309")
        self.var_cam_user = tk.StringVar()
        self.var_cam_pw = tk.StringVar()
        for lbl, var, w, show in (("User", self.var_cam_user, 14, ""), ("Password", self.var_cam_pw, 14, "*")):
            ttk.Label(cam, text=lbl + ":").pack(side="left", padx=(6, 2))
            ttk.Entry(cam, textvariable=var, width=w, show=show).pack(side="left")
        ttk.Button(cam, text="Add login", command=self._cam_cred_save).pack(side="left", padx=4)
        ttk.Button(cam, text="Clear all", command=self._cam_cred_clear).pack(side="left", padx=4)
        self.var_cam_info = tk.StringVar(value=self._cam_cred_summary())
        ttk.Label(f, text="These are the logins the sweep TRIES on cameras/NVRs/DVRs (the router login is in its "
                          "own box below). The one that works for each device is then remembered automatically.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", padx=8, pady=(2, 0))
        ttk.Label(f, textvariable=self.var_cam_info, foreground="#b45309").pack(anchor="w", padx=8, pady=(0, 6))

        self.tsetup = text_box(f)
        self._fill_setup()

    # ---------------------------------------------------------------- camera/NVR/DVR login vault
    def _cam_cred_summary(self):
        shown = SW.trylist_show(self._settings().get("cam_logins") or [])
        return "saved camera/NVR/DVR logins: " + ", ".join(f"{u} / {m}" for u, m in shown) if shown else \
               "no camera login saved yet - add the ones your cameras use"

    def _cam_cred_save(self):
        user, pw = self.var_cam_user.get().strip(), self.var_cam_pw.get()
        if not user:
            messagebox.showinfo(APP, "Type the camera/NVR/DVR user name (and password) first.")
            return
        SW.trylist_add(self._settings().setdefault("cam_logins", []), user, pw)
        self._save_settings()
        self.var_cam_user.set("")
        self.var_cam_pw.set("")
        self.var_cam_info.set(self._cam_cred_summary())
        messagebox.showinfo(APP, "Camera login saved (encrypted). The Login sweep will try it automatically.")

    def _cam_cred_clear(self):
        if messagebox.askyesno(APP, "Remove all saved camera/NVR/DVR logins?"):
            self._settings()["cam_logins"] = []
            self._save_settings()
            self.var_cam_info.set(self._cam_cred_summary())

    # ---------------------------------------------------------------- PC agent deployment
    def _agent_cred_summary(self):
        creds = DP.admin_list(self._settings().get("admin_logins") or [])
        return "saved admin logins: " + ", ".join(f"{lb} ({u})" for lb, u in creds) if creds else \
               "no admin login saved yet - add one to install the agent on all PCs"

    def _agent_cred_save(self):
        user, pw = self.var_dep_user.get().strip(), self.var_dep_pw.get()
        if not user or not pw:
            messagebox.showinfo(APP, "Type the Windows admin user name and password first.\n\nTip: use a local "
                                     "administrator account that exists on the office PCs (or a domain admin).")
            return
        store = self._settings().setdefault("admin_logins", [])
        DP.admin_set(store, self.var_dep_label.get().strip() or user, user, pw)
        self._save_settings()
        self.var_dep_pw.set("")
        self.var_dep_info.set(self._agent_cred_summary())
        messagebox.showinfo(APP, "Admin login saved (encrypted on this PC).\n\nNow click 'Install / update agent "
                                 "on all PCs'.")

    # STACK tags that correspond to a device/service we can actually detect on THIS network. If one of these is
    # present and a fresh advisory matches it, we raise one actionable security note (not every news item).
    _THREAT_ON_NET = {
        "MikroTik router": lambda self: bool(self._settings().get("router_host")),
        "CCTV cameras / NVR": lambda self: any(getattr(d, "get", lambda k, _=None: None)("cat") in
                                               ("camera", "nvr") for d in (getattr(self, "devices", []) or [])),
        "Windows": lambda self: any((d.get("cat") if hasattr(d, "get") else None) == "pc"
                                    for d in (getattr(self, "devices", []) or [])),
    }

    # ---------------------------------------------------------------- passkey / security-key prompts
    def passkey_rows(self, days=7, force=False):
        """Every "sign in with a passkey" request Windows recorded on THIS PC, newest first. Cached for a
        minute: reading the event log takes a second and several places ask for it."""
        now = time.time()
        c = getattr(self, "_pk_cache", None)
        if c and not force and now - c[0] < 60:
            return c[1]
        rows = []
        if core.IS_WIN:
            out = core.run(["wevtutil", "qe", "Microsoft-Windows-WebAuthN/Operational", "/c:400", "/rd:true",
                            "/f:xml"], 40)
            rows = PK.parse_log(out)
            cut = now - days * 86400
            rows = [r for r in rows if r["t"] >= cut]
        self._pk_cache = (now, rows)
        return rows

    def passkey_allowed(self):
        return list(self._settings().get("passkey_allowed") or [])

    def passkey_allow(self, exe, allow=True):
        """Mark a program as expected (or take that back) and re-judge at once."""
        st = self._settings()
        cur = {str(x).lower() for x in st.get("passkey_allowed") or []}
        exe = str(exe or "").lower()
        if allow:
            cur.add(exe)
        else:
            cur.discard(exe)
        st["passkey_allowed"] = sorted(cur)
        self._save_settings()
        self._pk_cache = None

    def _cleaning_snapshot(self):
        """Any PC being cleaned right now - which step, and how much longer. Cheap: a few small files."""
        try:
            import nd_progress as PG
            folder = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
            now = time.time()
            return [{"pc": p.get("pc", ""), "state": p.get("state", ""), "step": p.get("step"),
                     "total": p.get("total"), "left": p.get("left"), "text": PG.summary(p, now)}
                    for p in PG.read_all(folder, now)][:20]
        except Exception:  # noqa: BLE001
            return []

    def _pchealth_snapshot(self, max_age=120):
        """What every PC's agent has found - drivers, disks, memory, backups - for the phone. Cached, because
        a phone refreshing every few seconds must not re-read the whole share folder each time."""
        now = time.time()
        got = getattr(self, "_pch_snap", None)
        if got and now - got[0] < max_age:
            return got[1]
        rows = []
        try:
            folder = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
            # rows_to_issues_safe so one odd agent record never blanks the phone's PC-health list either (v7.49).
            for g in PH.rows_to_issues_safe(EP.read_health(folder, since_days=30))[:80]:
                rows.append({"sev": g["sev"], "pc": g["pc"], "title": g["title"], "what": g["what"],
                             "last": g["last"], "count": g["count"], "current": bool(g["current"]),
                             "kind": g.get("kind", "")})
        except Exception:  # noqa: BLE001
            rows = (got or (0, []))[1] if got else []
        self._pch_snap = (now, rows)
        return rows

    def _brain_publish(self):
        """Fold every PC's confirmed-threat log (brainlog-*.csv) into one office-wide brain and publish it to the
        share, so every PC recognises a threat the moment any single PC has caught it (Rakesh, 9 Dec: the brain
        gets better with patterns and logs). Pure file work; safe to run on a worker thread. The share is where
        the agents write - the same endpoint_dir the rest of the app reads."""
        try:
            share = self._settings().get("endpoint_dir") or ""
            if not share:
                return
            folder = EP.default_dirs(share)
            TBRAIN.write_shared_brain(folder, share)
        except Exception:  # noqa: BLE001 - the brain is best-effort; never let it break the app
            pass

    def _fleet_threat_sweep(self):
        """When the SAME confirmed-bad threat is on 2+ PCs, treat it as a spreading breach (Rakesh, 12 Dec): deep-
        clean EVERY affected PC automatically, make sure the signature is blacklisted network-wide (the shared brain,
        which every agent pulls, so it is killed/blocked on sight everywhere), and raise ONE clear alert. Runs on the
        IT PC on a worker thread, once per threat per day so it can't spam the fix queue. Never raises."""
        try:
            cfg = self._settings()
            if cfg.get("auto_fleet_clean") is False:
                return
            share = cfg.get("endpoint_dir") or ""
            if not share:
                return
            folder = EP.default_dirs(share)
            try:
                bad = TBRAIN.learned_bad(folder)
            except Exception:  # noqa: BLE001
                return
            now = time.time()
            hist = cfg.setdefault("fleet_clean_hist", {})
            changed = False
            for g in bad:
                pcs = sorted(p for p in (g.get("pcs") or set()) if p)
                if len(pcs) < 2:
                    continue                       # only a threat that has SPREAD (2+ PCs) triggers the fleet response
                sig = g.get("sig") or g.get("sha") or ""
                if not sig:
                    continue
                # make sure it is blacklisted network-wide so every agent kills/blocks it on sight (idempotent)
                try:
                    TBRAIN.write_shared_brain(folder, share)
                except Exception:  # noqa: BLE001
                    pass
                last = float(hist.get(sig) or 0)
                if now - last < 86400:
                    continue                       # already handled this threat in the last day; don't re-queue
                hist[sig] = now
                changed = True
                # deep-clean every affected PC right now (fix-security runs the agent's full rogue removal)
                cleaned = 0
                for pc in pcs:
                    try:
                        self.queue_agent_want(pc, "fix-security", True)
                        cleaned += 1
                    except Exception:  # noqa: BLE001
                        continue
                name = g.get("name") or sig
                self._record_alert_plain(
                    "critical",
                    "Spreading threat across the network: %s found on %d PCs (%s) - auto-cleaning all of them and "
                    "blacklisting it network-wide so it cannot come back." % (name, len(pcs), ", ".join(pcs[:8])),
                    "Fleet defense", kind="breach", item=name,
                    detail="%s on %d PCs; deep-clean queued on %d; blacklisted in the office brain" % (name, len(pcs), cleaned))
            for k in [k for k, t in hist.items() if now - float(t or 0) > 7 * 86400]:
                hist.pop(k, None)
            if changed:
                self._save_settings()
        except Exception:  # noqa: BLE001 - fleet defense is best-effort; never break the tick
            pass

    def _brainpack_publish(self):
        """Publish the 'standby brain' pack to the share so Rakesh's phone keeps working if THIS PC is off/broken
        (10 Dec: don't be reliant on the PC). Writes a small brain/ folder with the current phone snapshot, a
        heartbeat, the elected standby agent's IP, and salted hashes of the phone tokens (never the raw tokens).
        One other agent PC - the one this elects - serves that pack to the phone when our heartbeat goes stale.
        Pure file work; safe on a worker thread; never raises."""
        try:
            share = self._settings().get("endpoint_dir") or ""
            if not share:
                return                       # no shared folder -> no standby is possible; the LAN-only setup still works
            folder = EP.reports_dir(share)   # the ONE share folder the agents read (their $Central); write brain/ here
            # candidate standbys: self-updating agents reporting recently (they can run the standby server), minus
            # this PC itself. Elect the lowest IP deterministically so every agent agrees with no coordinator.
            try:
                ips = sorted(EP.recent_agent_ips(EP.default_dirs(share), hours=24, min_version=(2, 7, 3)))
            except Exception:  # noqa: BLE001
                ips = []
            mine = {self.lip} if getattr(self, "lip", "") else set()
            cands = [ip for ip in ips if ip not in mine]
            standby_ip = BP.elect_standby(cands)
            self._standby_ip = standby_ip        # cached so _snapshot can read it without re-scanning the share
            # phone tokens + report key come from the share server's store (may be absent if the phone never paired)
            tokens, rkey = [], ""
            try:
                if self.share and getattr(self.share, "store", None):
                    tokens = list((self.share.store.get("phones") or {}).keys())
                    rkey = self.share.store.get("report_key", "")
            except Exception:  # noqa: BLE001
                pass
            snap = self._snapshot()
            BP.write_pack(folder, snap, tokens, rkey, standby_ip)
        except Exception:  # noqa: BLE001 - best-effort; a failed pack must never affect the running app
            pass

    def _pchealth_check(self):
        """What the agents found on the office PCs (agent 1.8.0+): drivers, disk space and health, a restart
        Windows has been waiting days for, Windows Update switched off. Reading the files is slow, so it runs
        on a worker thread; the agent fixes the safe things by itself and these are what is left."""
        if getattr(self, "_pch_busy", False):
            return
        self._pch_busy = True
        folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")

        def work():
            found = []
            try:
                found = PH.alerts_for(PH.rows_to_issues(EP.read_health(folder, since_days=14)))
            except Exception:  # noqa: BLE001
                pass
            self.q.put(("call", lambda f=found: self._pchealth_alerts(f)))

        threading.Thread(target=work, daemon=True).start()

    def _beacon_fleet_map(self, found):
        """How many DISTINCT PCs phone home to each outside destination (and each /24), across every PC's findings.
        A destination shared by many PCs is an office service (ERP/Tally cloud, AV/update CDN, Microsoft), not
        malware - judge_alert uses this to clear the beacons the static IP lists can't name (Rakesh, 14 Dec)."""
        import re as _re
        by_ip, by_net = {}, {}
        for a in found or []:
            if (a.get("pc_kind") or a.get("kind") or "").lower() != "beacon":
                continue
            pc = (a.get("pc") or "").strip().lower()
            if not pc:
                continue
            m = _re.search(r"\b(\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3})\b",
                           str(a.get("item") or a.get("text") or ""))
            if not m:
                continue
            ip = m.group(1)
            by_ip.setdefault(ip, set()).add(pc)
            by_net.setdefault(ip.rsplit(".", 1)[0], set()).add(pc)
        return {"ip": {k: len(v) for k, v in by_ip.items()},
                "net": {k: len(v) for k, v in by_net.items()}}

    def _pchealth_alerts(self, found):
        self._pch_busy = False
        # Cache the fleet beacon map so _record_alert_plain (new alerts) and _auto_close_false (the backlog) both
        # judge a beacon with the same fleet context - a shared-service phone-home never becomes an open alert.
        try:
            self._beacon_fleet = self._beacon_fleet_map(found)
        except Exception:  # noqa: BLE001
            self._beacon_fleet = {}
        for a in found:
            # pass the kind + the text (which carries the specifics judge_alert reads: temp, power cuts, the IP, the
            # program) so a likely-false alarm is filtered out before it floods the alert list (Rakesh, 10 Dec).
            self._record_alert_plain(a["sev"], a["text"], "PC health",
                                     kind=a.get("pc_kind", ""), item=a.get("pc", ""), detail=a["text"])
        # A BREACH must reach Rakesh's phone AT ONCE, not wait for the next poll (Rakesh, 10 Dec: alert me
        # immediately when a breach is found). Push the worst new breach as a high-priority phone notification.
        try:
            self._push_breach_alerts(found)
        except Exception:  # noqa: BLE001 - a push failure must never break the health check
            pass

    _BREACH_WORDS = ("breach", "quarantin", "contain", "rogue", "hidden code", "calling out",
                     "phone-home", "malware", "auto-protect is off")

    def _push_breach_alerts(self, found):
        """Fire an immediate high-priority phone push for any NEW breach finding, so IT is alerted the moment the
        agent reports it - even when the app and phone are not being watched. De-duped so one breach buzzes once."""
        st = self._settings()
        topic = st.get("push_topic")
        if not topic:
            return
        seen = st.setdefault("_breach_pushed", {})
        now = time.time()
        # prune old marks (anything older than a day)
        for k in [k for k, t in seen.items() if now - t > 86400]:
            seen.pop(k, None)
        import nd_push as PUSH
        BREACH_KINDS = {"breach", "contained", "rogue_program", "rogue", "malware",
                        "fileless", "bad_parent", "beacon", "ransomware"}
        fired = False
        for a in found:
            txt = (a.get("text") or "")
            pk = (a.get("pc_kind") or "").lower()
            is_breach = (a.get("sev") == "critical") and (pk in BREACH_KINDS
                                                          or any(w in txt.lower() for w in self._BREACH_WORDS))
            if not is_breach:
                continue
            # Only a finding the app itself judges GENUINE buzzes the phone as a breach. A likely-false or
            # unconfirmed ("check") one stays in the Alerts list with its verdict (Rakesh, 11 Dec: alerts without
            # a solid check). judge_alert is the same test the alert list uses.
            try:
                verdict = PH.judge_alert(pk, a.get("pc", ""), txt).get("verdict")
            except Exception:  # noqa: BLE001
                verdict = "check"
            if not CF.breach_push_ok(verdict):
                continue
            key = txt[:120]
            if key in seen:
                continue
            seen[key] = now
            # Put the breach TIME in the notification itself, so you know WHEN it happened, not just when the
            # phone buzzed (Rakesh, 10 Dec: unsure about the time). alerts_for already appends "at <dd Mon HH:MM>".
            when = a.get("when") or 0
            tstr = ""
            try:
                if when:
                    tstr = time.strftime("%H:%M", time.localtime(float(when)))
            except (TypeError, ValueError, OSError):
                tstr = ""
            title = ("⚠ Breach at %s" % tstr) if tstr else "⚠ Possible breach detected"
            try:
                PUSH.send(topic, title, txt, priority="urgent", tag="rotating_light")
                fired = True
            except Exception:  # noqa: BLE001
                pass
        if fired:
            self._save_settings()

    def _passkey_check(self):
        """Watch who asks for passkeys on this PC and on every PC running the agent, and alert on anything
        that is not an ordinary browser (Rakesh, 30 Nov: a passkey box kept appearing - "make things more
        better for all systems so that this type of things can find and solve by Network Doctor
        automatically"). Reading the log is slow, so it runs on a worker thread."""
        if getattr(self, "_pk_busy", False):
            return
        self._pk_busy = True
        allowed = self.passkey_allowed()
        folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
        me = core.host_name() if hasattr(core, "host_name") else ""

        def work():
            found = []
            try:
                for g in PK.judge(self.passkey_rows(force=True), allowed):
                    found += PK.alerts_for([g], me)
            except Exception:  # noqa: BLE001
                pass
            try:
                import nd_endpoint as _EP
                for pc, rows in _EP.read_passkey(folder, since_days=2).items():
                    for g in PK.judge(rows, allowed):
                        found += PK.alerts_for([g], pc)
            except Exception:  # noqa: BLE001
                pass
            self.q.put(("call", lambda f=found: self._passkey_alerts(f)))

        threading.Thread(target=work, daemon=True).start()

    def _passkey_alerts(self, found):
        self._pk_busy = False
        for a in found:
            self._record_alert_plain(a["sev"], a["text"], "Passkey watch")

    # ---- big internet services down (Rakesh, 14 Dec: "whatsapp outage today but it did not notify at morning").
    # The outage checker (nd_outage) only ran when Tools > Web check was pressed by hand, so nothing ever watched
    # WhatsApp/Gmail/Teams on its own and an outage never became an alert or a phone push. Now a few tiny probes per
    # service run every 3 min (1 min while a failure is being confirmed) on a worker thread, from app start - so a
    # morning outage is caught as soon as the PC is on. One merged alert + phone push when a service goes down
    # (after 2 failed rounds, and only while the other services work), one "back up" push when it answers again.
    def _svc_watch_tick(self):
        st = self._settings()
        if not st.get("svc_watch", True) or getattr(self, "_svcwatch_busy", False):
            return
        self._svcwatch_busy = True
        import nd_outage as O
        skip = O.blocked_domains(st.get("blocked_sites"))

        def work():
            try:
                res = O.check_services(skip_domains=skip)
            except Exception:  # noqa: BLE001 - a probe problem must never break the tick
                res = None
            self.q.put(("call", lambda r=res: self._svc_watch_apply(r)))
        threading.Thread(target=work, daemon=True).start()

    def _svc_watch_apply(self, res, now=None):
        """Window thread: feed one round into the watch, raise/push what changed, save the down set."""
        self._svcwatch_busy = False
        if not res:
            return
        import nd_outage as O
        st = self._settings()
        w = getattr(self, "_svcwatch", None)
        if w is None:
            w = self._svcwatch = O.ServiceWatch(state=st.get("svc_watch_state") or {})
        now = time.time() if now is None else now
        ev = w.update(res, now)
        self._svcwatch_every = w.next_interval()
        self._svcwatch_last = {"t": now, "results": res, "event": ev}
        if ev["new_down"]:
            title, text = O.down_alert(ev, res)
            self._log_event("critical", text, "Service outage")
            try:
                e = self.alert_log.add("critical", text, "Service outage", self.lip, self.gw)
                self._pushed_alert_id = e.get("id")   # pushed below with its own title - no second generic buzz
                self._alerts_touched()
            except Exception:  # noqa: BLE001
                pass
            if self._may_popup("critical"):
                self._popup("critical", text)
            self._svc_push(title, text, "high", "rotating_light")
        if ev["recovered"]:
            title, text = O.up_message(ev, now)
            self._log_event("info", text, "Service outage")
            if not ev["down"]:
                try:
                    if self.alert_log.resolve("Service outage:"):
                        self._alerts_touched()
                except Exception:  # noqa: BLE001
                    pass
            self._svc_push(title, text, "default", "white_check_mark")
        state = w.to_dict()
        if st.get("svc_watch_state") != state:
            st["svc_watch_state"] = state
            self._save_settings()

    def _svc_push(self, title, text, priority, tag):
        st = self._settings()
        topic = st.get("push_topic")
        if not topic or not st.get("push_enabled", True):
            return
        import nd_push as PUSH
        threading.Thread(target=lambda: PUSH.send(topic, title, text, priority=priority, tag=tag),
                         daemon=True).start()

    def _threatnews_refresh(self):
        """Pull the latest cyber-threat headlines (daily-ish), cache them for both apps, and raise ONE actionable
        security note when a fresh advisory affects a device/service we can see on this network (Rakesh, 28 Nov:
        after the Outlook outage + SAP hack news, wants better security + a daily incident feed in both apps)."""
        try:
            data = TN.refresh(core.DATA_DIR)
        except Exception:
            return
        self._threatnews = data                        # phone + Security tab read this
        # raise a note only for advisories that both affect his stack AND match something present on the network,
        # and only once per advisory (dedup by title via the alert log's own 1-hour same-text collapse).
        try:
            present = set()
            for tag, test in self._THREAT_ON_NET.items():
                try:
                    if test(self):
                        present.add(tag)
                except Exception:
                    pass
            new_since = time.time() - 6 * 3600
            for it in data.get("affecting", []):
                if data.get("generated", 0) < new_since:
                    break                               # cache is old; don't re-alert stale news
                hit = [t for t in it.get("tags", []) if t in present]
                if not hit:
                    continue
                txt = f"Security advisory may affect your {', '.join(hit)}: {it['title']}"
                self.q.put(("call", lambda t=txt, s=it.get("source", ""): self.alert_log.add("note", t, s)))
        except Exception:
            pass

    def _agent_secret(self):
        """The tamper-off secret, kept on the IT PC. The enabler writes it to each PC (central.txt line 2); the
        agent only uninstalls when IT writes a removal token carrying this exact secret - so no user, even a
        local admin, can forge an uninstall. Created once and reused."""
        st = self._settings()
        sec = st.get("agent_secret")
        if not sec:
            import secrets
            sec = secrets.token_urlsafe(18)
            st["agent_secret"] = sec
            self._save_settings()
        return sec

    def _allow_agent_removal(self):
        """Tamper-OFF, from IT only (like Sophos): write a removal token to the share so the chosen PC's agent
        (or ALL) uninstalls itself cleanly on its next check. Until this is done, the agent self-heals and
        cannot be removed by a user (Rakesh, 26 Nov)."""
        central = self._settings().get("endpoint_dir") or ""
        # No share required: removal now travels over the LAN want channel (the agent honours a 'uninstall'
        # want), so this works even with a blank endpoint_dir. If a share IS set we also drop the old token file
        # there, so older agents that only read the share still get it.
        from tkinter import simpledialog
        who = simpledialog.askstring(APP, "Allow the agent to be REMOVED from which PC?\n\n"
                                     "Type the PC's Windows computer name exactly, or 'ALL' to allow removal on "
                                     "every PC.\n\nThe agent uninstalls itself within ~1 minute. Everything else "
                                     "stays protected.", parent=self)
        if not who:
            return
        who = who.strip()
        if not messagebox.askyesno(APP, f"Allow the agent to be removed from '{who}'?\n\nThe agent on {who} will "
                                        "uninstall itself within about a minute. To re-protect it, run the "
                                        "one-time setup on it again."):
            return
        # LAN channel: queue the uninstall want for that PC (or ALL).
        self.queue_agent_want(who, "uninstall", True)
        # Belt and braces: if a share is configured, write the legacy token too.
        if central:
            try:
                import os as _os
                tok_dir = _os.path.join(central, "agent-remove")
                _os.makedirs(tok_dir, exist_ok=True)
                fn = "ALL.txt" if who.upper() == "ALL" else "%s.txt" % who
                with open(_os.path.join(tok_dir, fn), "w", encoding="ascii") as fh:
                    fh.write(self._agent_secret())
            except Exception:  # noqa: BLE001 - the LAN channel already carried it
                pass
        self._log_event("info", "Allowed agent removal for %s." % who, "Agent")
        messagebox.showinfo(APP, f"Removal allowed for '{who}'. The agent there will uninstall within about a "
                            "minute.\n\nTo re-protect it, run the one-time setup on it again.")

    def _make_enabler(self):
        """Write a one-time setup folder (Enable-NetworkDoctor.cmd + the agent files) that any PC can run once -
        locally, by GPO startup script, or copied via the common admin - to open the remote-admin doors AND
        install the agent. After a PC runs it once, the normal push and the agent's self-update reach it with no
        further visit. This is the reliable way onto workgroup PCs Windows blocks by default (Rakesh, 24 Nov)."""
        from tkinter import filedialog
        central = self._settings().get("endpoint_dir") or ""   # blank is correct: agent uses the LAN route; never the dead LeakLog share
        secret = self._agent_secret()          # the tamper-off secret, created once and kept on the IT PC
        path = filedialog.asksaveasfilename(
            title="Save the 1-file setup (e.g. to a USB drive or your IT share)",
            defaultextension=".cmd",
            initialfile=f"Setup-NetworkDoctor-agent-{nd_agent.AGENT_VERSION}.cmd",
            filetypes=[("Setup command", "*.cmd")])
        if not path:
            return
        try:
            txt = DP.single_file_enabler(central, nd_agent.FILES["networkdoctor-agent.ps1"],
                                         nd_agent.FILES.get("fix-launch.cmd", ""), secret,
                                         *self._agent_report_route(),
                                         agent_version=nd_agent.AGENT_VERSION)
            with open(path, "w", encoding="utf-8", newline="") as fh:
                fh.write(txt)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, f"Could not write the setup file: {e}")
            return
        messagebox.showinfo(APP, "1-file setup saved to:\n" + path + "\n\n"
                            "It is ONE self-contained file (the agent is carried inside it). On each PC the push "
                            "can't reach, just copy this one file over and double-click it - it asks for admin, "
                            "opens the remote-management doors, and installs the agent (reporting to\n" + central +
                            ").\n\nEasiest ways to get it onto every PC:\n"
                            "  - USB stick / AnyDesk: copy the one file, double-click, done.\n"
                            "  - Each PC's Startup folder: drop it in once (runs at next login).\n"
                            "  - \\\\pc\\C$ or shared folder: copy and run once.\n\n"
                            "After a PC runs it once, Network Doctor reaches it remotely from then on and the agent "
                            "self-updates from the share - no more per-PC visits, and nothing left to lose.")

    def _chrome_signed_in_emails(self):
        """Google emails currently signed into Chrome on this PC, read from Chrome's own local profile files (no
        network, no browser automation). Each profile's Preferences holds account_info[].email. Returns a list,
        most-recent profile first. Empty if Chrome isn't installed or nobody is signed in (Rakesh, 17 Dec)."""
        import json as _json, glob as _glob
        out, seen = [], set()
        base = os.path.join(os.environ.get("LOCALAPPDATA", ""), "Google", "Chrome", "User Data")
        if not os.path.isdir(base):
            return out
        prefs = []
        for p in [os.path.join(base, "Default", "Preferences")] + \
                 _glob.glob(os.path.join(base, "Profile *", "Preferences")):
            try:
                prefs.append((os.path.getmtime(p), p))
            except OSError:
                pass
        for _mt, p in sorted(prefs, reverse=True):
            try:
                with open(p, encoding="utf-8", errors="replace") as fh:
                    d = _json.load(fh)
                for a in (d.get("account_info") or []):
                    e = (a.get("email") or "").strip().lower()
                    if e and e not in seen:
                        seen.add(e)
                        out.append(e)
            except Exception:  # noqa: BLE001 - a locked/odd profile just contributes nothing
                continue
        return out

    def _pro_google_signin(self):
        """Activate Pro by signing in with the owner's Google account - no key to type (Rakesh, 17 Dec). First try the
        account already signed into Chrome; if that's the owner, activate instantly. Otherwise open Google sign-in in
        Chrome and let the owner confirm the email. Nothing leaves the PC - the email is matched against the built-in
        owner list locally."""
        import nd_owner as OW
        # 1) Is an owner account already signed into Chrome? Then activate with one click.
        for e in self._chrome_signed_in_emails():
            if OW.is_owner_email(e):
                ok, payload = OW.activate_with_google(core.DATA_DIR, e)
                if ok:
                    core.refresh_pro()
                    self.var_owner_email.set(e)
                    self.var_owner_info.set("Pro ON - signed in as %s" % e)
                    messagebox.showinfo(APP, "Pro is now ON on this PC.\n\nSigned in with your Google account:\n    %s"
                                             "\n\nYou won't need to enter a key again on this PC." % e)
                    return
                messagebox.showerror(APP, "Could not activate: %s" % payload)
                return
        # 2) No owner account signed into Chrome yet. Open Google sign-in so the owner can sign in, then confirm.
        try:
            import webbrowser
            webbrowser.open("https://accounts.google.com/")
        except Exception:  # noqa: BLE001
            pass
        from tkinter import simpledialog
        email = simpledialog.askstring(APP, "Sign in to your Google account in the Chrome window that just opened,\n"
                                            "then type that Google email here to turn on Pro:", parent=self)
        if not email:
            return
        ok, payload = OW.activate_with_google(core.DATA_DIR, email.strip())
        if ok:
            core.refresh_pro()
            self.var_owner_email.set(email.strip().lower())
            self.var_owner_info.set("Pro ON - signed in as %s" % email.strip().lower())
            messagebox.showinfo(APP, "Pro is now ON on this PC. You won't need to enter a key again.")
        else:
            messagebox.showerror(APP, str(payload))

    def _owner_set(self):
        """Register the owner email + show the activation secret to type on the phone. Owner-only Pro unlock."""
        import nd_owner as OW
        email = self.var_owner_email.get().strip()
        try:
            secret = OW.set_owner(core.DATA_DIR, email)
        except ValueError as e:
            messagebox.showerror(APP, str(e))
            return
        messagebox.showinfo(APP, "Owner set: %s\n\nActivation secret (type this in the phone app > Pro sign-in):"
                                 "\n\n    %s\n\nKeep it private - anyone with this secret can turn on Pro on this "
                                 "PC. You can change it later by setting the email again." % (email, secret))
        self.var_owner_info.set("Owner set - sign in on the phone to activate Pro")

    def _owner_logout(self):
        """Sign out of Pro on every device at once (from the PC)."""
        if not messagebox.askyesno(APP, "Sign out of Pro on ALL devices (this PC and every phone)? You'll sign in "
                                        "again with your email + secret to turn it back on."):
            return
        import nd_owner as OW
        OW.logout_everywhere(core.DATA_DIR)
        core.refresh_pro()
        self._settings()["remote_enabled"] = False
        self._save_settings()
        if getattr(self, "share", None):
            self.share.remote_enabled = False
        self.var_owner_info.set("Signed out - set email & sign in on the phone to re-activate")
        messagebox.showinfo(APP, "Signed out of Pro everywhere. Remote access is off until you sign in again.")

    def _toggle_autodeploy(self):
        on = self.var_autodeploy.get()
        self._settings()["auto_deploy_agent"] = on
        self._save_settings()
        if on and not DP.admin_creds(self._settings().get("admin_logins") or []):
            messagebox.showinfo(APP, "Auto-install is on. Save an admin login above so it can reach the PCs - "
                                     "then it installs the agent on permanent PCs by itself, skipping guests.")

    def _auto_point_dhcp_dns(self):
        """When the app has the router login AND 'Always learn website names' is on, set the router's DHCP DNS
        server to this PC automatically, so every PC asks us for DNS and site/usage names come out accurate -
        instead of guessing from raw IPs. Rakesh gave router access on purpose so this happens by itself, with
        no hand-editing of DNS (3 Dec). Idempotent (skips networks already pointing here); never raises; logs
        once when it actually changes something, and remembers it did so it doesn't log every 30 min."""
        if not self._settings().get("dnsfilter_always_on"):
            return
        try:
            import nd_routeros as RO
            import nd_poecheck as _poe
            c = RO.from_settings(self._settings(), self.gw)
            if not c:
                return   # no router login saved - nothing to do (the UI still shows the manual instruction)
            own = sorted(_poe.local_ipv4s())
            # pick the LAN IP on the router's subnet (the one PCs can reach); fall back to the first.
            ip = next((a for a in own if a.startswith("192.168.")), own[0] if own else "")
            if not ip:
                return
            with c:
                res = c.set_dhcp_dns(ip)
            changed = res.get("changed") or []
            if changed:
                self._rebaseline_config_async("auto DNS point")   # the app's own edit must not alert as a change
            if changed and not getattr(self, "_dns_pointed", False):
                self._dns_pointed = True
                self.q.put(("call", lambda: self._log_event(
                    "info", "Pointed the router's DHCP DNS at this PC (%s) so website/usage names are accurate "
                            "network-wide. Changed: %s." % (ip, ", ".join(changed)), "DNS")))
            elif res.get("error") and not getattr(self, "_dns_point_warned", False):
                self._dns_point_warned = True
                err = res["error"]
                self.q.put(("call", lambda: self._log_event(
                    "warning", "Could not set the router's DHCP DNS automatically (%s). You can set it by hand: "
                               "DHCP network DNS server = %s." % (err, ip), "DNS")))
        except Exception:  # noqa: BLE001 - router access is best-effort; never break the loop
            return

    def _auto_deploy_permanent(self):
        """Automatically install the agent on PERMANENT office PCs/laptops (seen across 5+ days), never on guest
        devices that appear for 1-3 days (Rakesh, 27 Nov: install on all permanent PCs by itself, not manually,
        skip guests). Only runs when the user turned it on (auto_deploy_agent) AND an admin login is saved. It
        targets permanent PCs that have NOT checked in as an agent recently, so it won't re-install endlessly.
        Runs hourly off the UI thread; never raises. This is the one place the app installs software on its own -
        it is gated behind an explicit opt-in setting and the same admin login the manual deploy uses."""
        if not self._settings().get("auto_deploy_agent", False):
            return
        creds = DP.admin_creds(self._settings().get("admin_logins") or [])
        if not creds:
            return
        devices = getattr(self, "devices", []) or []
        perm = DP.permanent_targets(devices, self.db, min_days=5)
        if not perm:
            return
        # Skip PCs whose agent already checked in recently AND is new enough to self-update (>= 2.3.2); an agent
        # older than that cannot update itself, so it must be re-pushed once from here (Rakesh, 2 Dec: no more
        # per-PC installs). recent_agent_ips(min_version=...) returns only the self-updating ones as "covered".
        folder = EP.reports_dir(self._settings().get("endpoint_dir") or "")
        try:
            covered = EP.recent_agent_ips(folder, hours=48, min_version=EP.SELF_UPDATE_FLOOR)
            stale = EP.stale_agent_ips(folder, hours=48)
        except Exception:  # noqa: BLE001
            covered, stale = set(), set()
        # PCs where the admin share is DEAD (standalone/workgroup: "request not supported" / access denied) can
        # never be pushed to over C$, and retrying them every hour just spams failed-Administrator logins on
        # those PCs - which the app then flagged as a brute-force attack on itself (Rakesh, 3 Dec). Remember the
        # dead ones in settings and skip them, so the hourly retries (and the false alerts) stop at the source.
        dead = set(self._settings().get("deploy_dead_share_ips") or [])
        # Targets: permanent PCs that are not covered, PLUS any PC still on an old agent that cannot self-update,
        # minus the ones whose admin share we already know is dead.
        todo = [t for t in perm if t["ip"] not in covered and t["ip"] not in dead]
        stale_only = [t for t in (DP.windows_targets(devices) or [])
                      if t["ip"] in stale and t["ip"] not in dead
                      and t["ip"] not in {x["ip"] for x in todo}]
        todo += stale_only
        if not todo:
            return
        central = self._settings().get("endpoint_dir") or ""
        import tempfile
        src = tempfile.mkdtemp(prefix="nd-agent-auto-")
        try:
            for name, text in nd_agent.FILES.items():
                with open(os.path.join(src, name), "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
            results = DP.deploy_all(todo, creds, central, src, workers=4)
            ok = sum(1 for r in results if r.get("ok"))
            # Record PCs whose share is unreachable so we stop retrying (and stop the self-inflicted alerts).
            newly_dead = []
            for r in results:
                if r.get("ok"):
                    continue
                detail = (r.get("detail") or "").lower()
                if any(s in detail for s in ("not supported", "access is denied", "error 1326",
                                             "logon failure", "no logon servers", "unreachable",
                                             "network path was not found", "system error 5")):
                    if r.get("ip") and r["ip"] not in dead:
                        newly_dead.append(r["ip"])
            # For every PC the direct push COULDN'T install (workgroup / remote-UAC), automatically drop the
            # one-file setup into its Startup folder instead - that needs only write access, so it reaches these
            # PCs, and they install the current agent by themselves at next login. This is what finally gets the
            # old/stale PCs current with no command and no per-PC visit (Rakesh, 15 Dec: proper fix for ALL not-
            # updated PCs). Only PCs with sharing fully off (can't even be written to) are left for a USB copy.
            failed = [{"ip": r.get("ip"), "name": r.get("name") or r.get("ip")}
                      for r in results if not r.get("ok") and r.get("ip")]
            startup_ok = 0
            if failed:
                try:
                    enabler = DP.single_file_enabler(central, nd_agent.FILES["networkdoctor-agent.ps1"],
                                                     nd_agent.FILES.get("fix-launch.cmd", ""), self._agent_secret(),
                                                     *self._agent_report_route(),
                                                     agent_version=nd_agent.AGENT_VERSION)
                    sres = DP.push_enabler_to_startup(failed, creds, enabler)
                    startup_ok = sum(1 for r in sres if r.get("ok"))
                    # A PC where we SUCCESSFULLY dropped the Startup setup is on its way to current - don't also
                    # mark its share dead (it will self-update and start reporting), so drop those from newly_dead.
                    done_ips = {r.get("ip") for r in sres if r.get("ok")}
                    newly_dead = [ip for ip in newly_dead if ip not in done_ips]
                except Exception:  # noqa: BLE001
                    pass
            if newly_dead:
                dead |= set(newly_dead)
                self._settings()["deploy_dead_share_ips"] = sorted(dead)
                self.q.put(("call", lambda: self._log_event(
                    "info", "%d PC(s) have File & Printer Sharing fully off - they need the one-file setup copied "
                            "once by USB/AnyDesk." % len(newly_dead), "Agent")))
            if ok or startup_ok:
                self.q.put(("call", lambda o=ok, s=startup_ok: self._log_event(
                    "info", "Auto-agent: installed on %d PC(s) directly, set %d more to self-install at next login "
                            "(guests skipped)." % (o, s), "Agent")))
        except Exception:  # noqa: BLE001
            return

    def _agent_deploy_all(self):
        creds = DP.admin_creds(self._settings().get("admin_logins") or [])
        if not creds:
            messagebox.showinfo(APP, "Save an admin login first (above).")
            return
        targets = DP.windows_targets(getattr(self, "devices", []) or [])
        if not targets:
            messagebox.showinfo(APP, "No online PCs found. Run a scan first, then try again.")
            return
        central = self._settings().get("endpoint_dir") or ""
        # NOTE: a blank endpoint_dir is the normal, correct state now - reports land in Downloads\NetworkDoctor
        # and agents report over the LAN port, so there is nothing to warn about. The old "No shared folder is
        # set... Continue anyway?" popup was obsolete noise that fired on every deploy; removed (Rakesh, 2 Dec).
        if not messagebox.askyesno(APP, f"Install / update the PC agent on {len(targets)} online PC(s) now, using "
                                        f"the saved admin login? Nothing on the PCs is changed except installing "
                                        f"the agent."):
            return
        import tempfile
        src = tempfile.mkdtemp(prefix="nd-agent-")
        try:
            for name, text in nd_agent.FILES.items():
                with open(os.path.join(src, name), "w", encoding="utf-8", newline="") as fh:
                    fh.write(text)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, f"Could not prepare the agent files: {e}")
            return
        self.var_dep_info.set(f"deploying to {len(targets)} PC(s)... (this can take a minute)")

        def work():
            def prog(i, total, res):   # called from worker threads - marshal the label to the Tk thread
                self.q.put(("call", lambda: self.var_dep_info.set(f"deploying... {i} of {total} done")))
            results = DP.deploy_all(targets, creds, central, src, progress=prog)
            self.q.put(("call", lambda: done(results)))

        def done(results):
            ok = sum(1 for r in results if r["ok"])
            lines = [("OK   " if r["ok"] else "FAIL ") + f"{r.get('name', r['ip'])}: {r['detail']}" for r in results]
            self.var_dep_info.set(f"done: {ok} of {len(results)} PC(s) installed")
            (messagebox.showinfo if ok else messagebox.showwarning)(
                APP, f"Agent installed/updated on {ok} of {len(results)} PC(s).\n\n" + "\n".join(lines[:30]) +
                ("" if ok == len(results) else "\n\nFailing PCs usually need File & Printer Sharing on, or (workgroup) "
                 "LocalAccountTokenFilterPolicy=1."))
        threading.Thread(target=work, daemon=True).start()

    def _push_enabler_startup(self):
        """Drop the 1-file setup into every reachable PC's Startup folder, so each installs the agent by itself at
        next login - no carrying, no per-PC visit. Works on PCs we can WRITE to even when the full push is blocked
        by the remote UAC token (Rakesh, 28 Nov: 0/23, wants it fully automatic)."""
        creds = DP.admin_creds(self._settings().get("admin_logins") or [])
        if not creds:
            messagebox.showinfo(APP, "Save an admin login first (above).")
            return
        targets = DP.windows_targets(getattr(self, "devices", []) or [])
        if not targets:
            messagebox.showinfo(APP, "No online PCs found. Run a scan first, then try again.")
            return
        central = self._settings().get("endpoint_dir") or ""   # blank is correct: agent uses the LAN route; never the dead LeakLog share
        secret = self._agent_secret()
        if not messagebox.askyesno(APP, f"Queue the one-time setup on {len(targets)} online PC(s)? It copies one "
                                        f"file to each PC's Startup folder; the PC installs the agent by itself at "
                                        f"its next login or reboot. Nothing else is changed."):
            return
        try:
            enabler = DP.single_file_enabler(central, nd_agent.FILES["networkdoctor-agent.ps1"],
                                             nd_agent.FILES.get("fix-launch.cmd", ""), secret,
                                             *self._agent_report_route(),
                                             agent_version=nd_agent.AGENT_VERSION)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, f"Could not build the setup file: {e}")
            return
        self.var_dep_info.set(f"queueing setup on {len(targets)} PC(s)...")

        def work():
            def prog(i, total, res):
                self.q.put(("call", lambda: self.var_dep_info.set(f"queueing... {i} of {total} done")))
            results = DP.push_enabler_to_startup(targets, creds, enabler, progress=prog)
            self.q.put(("call", lambda: done(results)))

        def done(results):
            ok = sum(1 for r in results if r["ok"])
            lines = [("OK   " if r["ok"] else "FAIL ") + f"{r.get('name', r['ip'])}: {r['detail']}" for r in results]
            self.var_dep_info.set(f"queued on {ok} of {len(results)} PC(s) - they install at next login")
            (messagebox.showinfo if ok else messagebox.showwarning)(
                APP, f"Setup queued on {ok} of {len(results)} PC(s). Each installs the agent by itself at its next "
                f"login or reboot.\n\n" + "\n".join(lines[:30]) +
                ("" if ok == len(results) else "\n\nPCs that failed even to receive the file have File & Printer "
                 "Sharing fully off - copy the 1-file setup to those by USB/AnyDesk and double-click once."))
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- router access (optional)
    def router_save_test(self):
        user = self.var_ro_user.get().strip()
        if not user:
            messagebox.showinfo(APP, "Type the router user name and password first.\n\nTip: make a separate user "
                                     "for Network Doctor in WinBox > System > Users (group 'full', or 'write' + api), "
                                     "and in IP > Services allow 'api' only from this PC's IP.")
            return
        host = RO.clean_host(self.var_ro_host.get())
        if not host:
            messagebox.showinfo(APP, "Type the router's IP first, e.g. 192.168.1.1 - just the address, no "
                                     "http:// and no :port (the API-SSL box above already picks 8728 vs 8729).")
            return
        self.var_ro_host.set(host)  # reflect what was actually cleaned/saved, e.g. a pasted "http://x/80" -> "x"
        RO.close_all()   # a login kept open with the old user / password must not be reused
        st = self._settings()
        st["router_api"] = {"host": host, "user": user,
                            "pw": RO.protect(self.var_ro_pw.get()), "ssl": self.var_ro_ssl.get()}
        self._save_settings()
        self.var_ro_info.set("testing...")
        c = RO.from_settings(st, self.gw)

        def work():
            try:
                with c:
                    name, ver = c.identity()
                res = (True, f"connected to '{name}' (RouterOS {ver})")
            except RO.RosError as e:
                res = (False, str(e))
            self.q.put(("call", lambda: done(*res)))

        def done(ok, text):
            if ok:
                st["router_api"]["ident"] = text
                self._save_settings()
            self.var_ro_info.set(("saved - " if ok else "NOT working: ") + text)
            (messagebox.showinfo if ok else messagebox.showerror)(APP, ("Router login works: " if ok else "") + text)
        threading.Thread(target=work, daemon=True).start()

    def _router_fetch(self):
        """For the scan (worker thread): the router's ARP table and DHCP leases, with the names devices gave."""
        c = RO.from_settings(self._settings(), self.gw)
        if not c:
            return None
        extra = {}
        try:
            with c:
                leases = c.leases()
                arp = c.cmd("/ip/arp/print")
                # read-only extras for "All IP ranges"; a router without one of them just gives an empty list
                for key, path in (("addresses", "/ip/address/print"), ("dhcp_networks", "/ip/dhcp-server/network/print"),
                                  ("hosts", "/interface/bridge/host/print"), ("neighbors", "/ip/neighbor/print")):
                    try:
                        extra[key] = c.cmd(path)
                    except RO.RosError:
                        extra[key] = []
        except RO.RosError as e:
            return {"error": str(e)}
        out_l = {}
        for x in leases:
            mac = core.norm_mac(x.get("mac-address", ""))
            if mac:
                out_l[mac] = {"host": (x.get("host-name") or "").strip()[:40], "ip": x.get("address", ""),
                              "static": x.get("dynamic") != "true", "status": x.get("status", "")}
        out_a = {}
        for x in arp:
            mac = core.norm_mac(x.get("mac-address", ""))
            if mac and x.get("address") and x.get("invalid") != "true" and not core.is_bad_mac(mac):
                out_a[x["address"]] = mac
        return {"leases": out_l, "arp": out_a, **extra}

    def router_forget(self):
        self._settings().pop("router_api", None)
        self._save_settings()
        self.var_ro_pw.set("")
        self.var_ro_info.set("not set: commands are shown to paste in WinBox instead")

    def router_wifi_password(self):
        """Recover the Wi-Fi password(s) saved on the router, for when the user has forgotten it. Reads the key
        from the router's own wireless config (not cracked). Needs the router login."""
        c = self.router_client()
        if not c:
            return
        self.var_ro_info.set("Reading Wi-Fi password...")

        def work():
            try:
                with c:
                    wifi = c.wifi_passwords()
            except Exception as e:  # noqa: BLE001
                self.q.put(("call", lambda m=str(e): self.var_ro_info.set("Couldn't read it: " + m)))
                return

            def done():
                self.var_ro_info.set("Wi-Fi password read" if wifi else "No Wi-Fi password found")
                if not wifi:
                    messagebox.showinfo(APP, "No Wi-Fi password found on this router.\n\nThe Wi-Fi may be run by a "
                                        "separate access point - check that device - or this login can't read the "
                                        "wireless config.")
                    return
                txt = "\n\n".join(("Wi-Fi \"%s\"\n    Password: %s" % (s, p)) if s else ("Password: %s" % p)
                                  for s, p in wifi)
                top = tk.Toplevel(self)
                top.title("Your Wi-Fi password")
                top.transient(self)
                fr = ttk.Frame(top, padding=14)
                fr.pack(fill="both", expand=True)
                ttk.Label(fr, text="Read from your router (this is your own saved key):",
                          foreground="#0f766e").pack(anchor="w", pady=(0, 8))
                box = tk.Text(fr, height=min(10, 2 + 3 * len(wifi)), width=52, wrap="word")
                box.insert("1.0", txt)
                box.configure(state="disabled")
                box.pack(fill="both", expand=True)

                def copy():
                    self.clipboard_clear()
                    self.clipboard_append(txt)
                ttk.Button(fr, text="Copy", command=copy).pack(anchor="e", pady=(8, 0))
            self.q.put(("call", done))
        threading.Thread(target=work, daemon=True).start()

    def router_client(self, ask=True):
        c = RO.from_settings(self._settings(), self.gw)
        if not c and ask:
            messagebox.showinfo(APP, "No router login is saved.\n\nSetup > Router login (user + password), or copy "
                                     "the commands and paste them in WinBox > New Terminal.")
        return c

    def loop_rescue(self):
        """LOOP RESCUE (Rakesh, 17 Dec): when a switching loop floods the LAN, this PC's internet dies and the app
        can freeze - exactly when you need to fix it. This runs ENTIRELY off the UI thread, connects to the router
        with a short timeout and several retries (a tiny API call squeezes through a flooded link), finds the looping
        port, and offers to block it in one click. So you can kill the loop even in the middle of the storm."""
        import tkinter as tk
        from tkinter import ttk
        w = tk.Toplevel(self)
        w.title("Loop rescue - fix a flood even when the network is choked")
        w.geometry("640x420")
        ttk.Label(w, text="Use this when the office network has gone very slow / your internet dropped and the app "
                          "feels stuck - it's usually a looped cable flooding the network. This talks to the router "
                          "with short, repeated tries so it works even during the flood, finds the port causing it, "
                          "and lets you block that one port in a click (reversible).",
                  wraplength=600, justify="left").pack(anchor="w", padx=12, pady=8)
        status = tk.StringVar(value="")
        ttk.Label(w, textvariable=status, foreground="#5b21b6").pack(anchor="w", padx=12)
        box = nd_tabs.UI["text_box"](w)
        box.configure(font=("Consolas", 10))
        state = {"found": []}

        def _say(s):
            self.q.put(("call", lambda: status.set(s)))

        def _fill(findings):
            def do():
                box.configure(state="normal")
                box.delete("1.0", "end")
                if not findings:
                    box.insert("end", "  No loop or broadcast flood found on the router right now.\n", "ok")
                for f in findings:
                    box.insert("end", "  " + f["title"] + "\n", "crit")
                    for e in f.get("evidence", []):
                        box.insert("end", "      " + e + "\n", "mute")
                    if f.get("port"):
                        box.insert("end", "      culprit port: %s\n" % f["port"], "warn")
                box.configure(state="disabled")
            self.q.put(("call", do))

        def work():
            import nd_routeros as RO
            import nd_lanhealth as LH
            _say("Reaching the router through the flood (short, repeated tries)...")
            try:
                c = RO.rescue_connect(self._settings(), self.gw)
            except Exception as e:  # noqa: BLE001
                _say("Could not reach the router: %s" % e)
                return
            _say("Connected. Checking for a loop / flood...")
            try:
                findings = [f for f in LH.diagnose(c) if f.get("action") == "block_port"]
            except Exception as e:  # noqa: BLE001
                _say("Check failed: %s" % e)
                return
            state["found"] = findings
            _fill(findings)
            _say("Done." if findings else "No loop/flood right now - if the office is slow for another reason, run "
                 "the full LAN check.")

        def block():
            findings = state.get("found") or []
            if not findings:
                from tkinter import messagebox
                messagebox.showinfo(APP, "Run the check first (or nothing to block).", parent=w)
                return
            f = findings[0]
            port = f.get("port", "")
            from tkinter import messagebox
            if port and not messagebox.askyesno(APP, "Block (disable) port '%s' on the router now to stop the loop? "
                                                      "Reversible - re-enable it after you pull the duplicate cable."
                                                      % port, parent=w):
                return

            def bw():
                import nd_routeros as RO
                import nd_lanhealth as LH
                try:
                    c = RO.rescue_connect(self._settings(), self.gw)
                    ok, msg = LH.apply_fix(c, "block_port", port=port)
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, str(e)
                self.q.put(("call", lambda: status.set(msg)))
                self._health_log("Loop rescue", "warning" if ok else "info", msg)
            threading.Thread(target=bw, daemon=True).start()

        def protect():
            def pw():
                import nd_routeros as RO
                import nd_lanhealth as LH
                try:
                    c = RO.rescue_connect(self._settings(), self.gw)
                    ok, msg = LH.apply_fix(c, "loop_protect")
                except Exception as e:  # noqa: BLE001
                    ok, msg = False, str(e)
                self.q.put(("call", lambda: status.set(msg)))
            threading.Thread(target=pw, daemon=True).start()

        bar = ttk.Frame(w)
        bar.pack(fill="x", padx=12, pady=8)
        ttk.Button(bar, text="Find the loop now", style="Big.TButton",
                   command=lambda: threading.Thread(target=work, daemon=True).start()).pack(side="left")
        ttk.Button(bar, text="Block the culprit port", command=block).pack(side="left", padx=6)
        ttk.Button(bar, text="Turn on loop protection (no port disabled)", command=protect).pack(side="left")
        threading.Thread(target=work, daemon=True).start()

    def router_apply(self, script, what, done=None, detail=""):
        """Runs a RouterOS script on the router in the background; reports the result. `detail` is shown only in
        the question (e.g. the names of the sites about to be blocked), never in the status line or the log."""
        c = self.router_client()
        if not c:
            return False
        if not messagebox.askyesno(APP, f"Apply on the router now?\n\n{what}\n\n"
                                        + (detail.rstrip() + "\n\n" if detail else "")
                                        + "Keep the UNDO commands at hand."):
            return False
        self.var_status.set(f"{what}: sending to the router...")

        def work():
            try:
                with c:
                    err = c.run_script(script)
            except RO.RosError as e:
                err = str(e)
            self.q.put(("call", lambda: finish(err)))

        def finish(err):
            m = re.search(r"line (\d+)", err or "")
            lines = script.splitlines()
            if m and 0 < int(m.group(1)) <= len(lines):  # show the line the router refused
                err += f"\n\nLine {m.group(1)}:\n{lines[int(m.group(1)) - 1][:300]}"
            self._health_log("Router", "warning" if err else "info", f"{what}: " + (err or "applied").splitlines()[0])
            if err:
                self.var_status.set(f"{what}: the router reported a problem")
                messagebox.showerror(APP, f"{what}\n\nThe router refused the commands:\n{err}\n\nA line the router "
                                          "cannot read stops the whole script, so nothing was applied. Please report "
                                          "this line; meanwhile copy the commands and paste them in WinBox > New "
                                          "Terminal (there only that one line fails).")
            else:
                self.var_status.set(f"{what}: applied on the router.")
                messagebox.showinfo(APP, f"{what}: applied on the router.")
            if done:
                done(err)
        threading.Thread(target=work, daemon=True).start()
        return True

    def router_cli(self, command, title="Router"):
        """Runs one router command and shows its output in a window."""
        c = self.router_client()
        if not c:
            return
        win = tk.Toplevel(self)
        win.title(f"{title}: {command[:60]}")
        win.geometry("900x520")
        t = text_box(win)
        t.configure(font=("Consolas", 10))
        t.insert("end", f"[{c.host}] {RO.bounded(command)}\n\nrunning...\n")

        def work():
            try:
                with c:
                    out = c.run_cli(command)
            except RO.RosError as e:
                out = "Failed: " + str(e)
            self.q.put(("call", lambda: show(out)))

        def show(out):
            if not win.winfo_exists():
                return
            t.delete("3.0", "end")
            t.insert("end", (out.strip() or "(done - no output)") + "\n")
        threading.Thread(target=work, daemon=True).start()

    def _fill_setup(self):
        t = self.tsetup
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", "What works without any setup\n", "h")
        t.insert("end", "Scan, categories, IP conflicts, duplicate names, rogue DHCP, broadcast storms seen by this PC, "
                        "router ping stability, per-device ping / browser / traceroute.\n\n")
        t.insert("end", "What needs the router to SEND data to this PC (one time, 2 minutes)\n", "h")
        t.insert("end", "On a switched network a PC cannot see other devices' traffic or the router's ports. The router "
                        "is the only place that sees both, so it sends two standard feeds to this PC. Network Doctor "
                        "stays a separate app: without a router login (below) it never logs in to the router.\n")
        t.insert("end", "  - Traffic data (NetFlow, UDP 2055): bandwidth per device, apps / sites, dangerous destinations\n")
        t.insert("end", f"  - Router log (syslog, UDP {M.SYSLOG_PORT}): ether2 up/down, loops, DHCP vs static, IP conflicts\n\n")
        t.insert("end", f"Use a PC that stays on, with a fixed IP. This PC: {self.lip}\n", "warn")
        t.insert("end", "\nMikroTik commands (WinBox > New Terminal, paste once):\n", "h")
        t.insert("end", M.router_setup_commands(self.lip), "mono")
        t.insert("end", "\nOther brands: enable 'NetFlow v5/v9' or 'IPFIX' export to this PC port 2055, and "
                        f"'remote syslog' to this PC port {M.SYSLOG_PORT}.\n")
        t.insert("end", "\nOptional - packet sniffer (loop echo test, who sends the broadcasts, ARP-spoofing / NetCut "
                        "detection, DHCP requests): install Npcap from https://npcap.com and build the exe with Scapy.\n")
        t.configure(state="disabled")

    # ---------------------------------------------------------------- monitor
    def start_monitor(self):
        """Start the live monitor. Anything that goes wrong here used to vanish: Tk swallows the error from an
        `after` callback, self.mon stayed None, and the header simply read "Live monitor: off" for ever with no
        reason given (Rakesh, 1 Dec, right after the 5.3 -> 5.4 update restart). Now the reason is shown and
        logged, and it tries again by itself."""
        try:
            self._start_monitor()
        except Exception as e:  # noqa: BLE001
            self._monitor_failed(e)

    def _monitor_failed(self, err):
        why = f"{type(err).__name__}: {err}".strip()[:160]
        self.mon_error = why
        n = getattr(self, "_mon_tries", 0) + 1
        self._mon_tries = n
        self.var_mon.set(f"Live monitor: not running - {why}")
        self._health_log("Live monitor", "warning", f"could not start ({why}) - try {n}")
        if n <= 6:                                  # 5 s, 15 s, 45 s, 2 min, 5 min, then the tick watchdog
            self.after(min(300, 5 * 3 ** (n - 1)) * 1000, self.start_monitor)

    def _monitor_watchdog(self):
        """Every tick: if the monitor is not running and the user did not stop it, bring it back. A monitor
        that is quietly off means no storm, loop, malware or passkey detection at all."""
        if getattr(self, "mon_user_stopped", False) or self.mon_error_fatal:
            return
        if self.mon and self.mon.running:
            self._mon_tries = 0
            self.mon_error = ""
            return
        if time.time() - getattr(self, "_mon_retry_t", 0) < 60:
            return
        self._mon_retry_t = time.time()
        self.start_monitor()

    def _start_monitor(self):
        if self.mon and self.mon.running:
            return
        if core.IS_WIN and core.is_admin():  # in the background: netsh + PowerShell take a few seconds
            threading.Thread(target=self.firewall, kwargs={"quiet": True}, daemon=True).start()
        try:
            nets = core.parse_nets(self.var_net.get())
            local = next((n for n in nets if core.in_net(self.lip, n)), nets[0])
            lan = ", ".join(str(n) for n in [local] + [n for n in nets if n != local])  # this PC's network first
        except ValueError:
            lan = self.net
        self.mon = M.Monitor(lan, self.gw, self.lip, self.threat, self.orgs)
        self._mon_lan = lan
        self._refresh_trusted_router_macs()
        if self.usage:
            self.mon.traffic.sink = self.usage.add_flow
            self.mon.on_dns = self._on_dns_line
            # real site names read from TLS ClientHello (SNI) - names a site even when DNS is cached or the
            # router's DNS log dropped, so usage shows the true site, not "CDN (various)".
            self.mon.on_sni = lambda client, dst, host: self.usage.dns_seen(client, host, (dst,))
            M.NAME_APP = self.usage.app_for
            if self.cov:
                self.mon.on_flow_raw = lambda data, t: self.cov.note("flow", CL.packet_time(t, data), len(data))
        self._feed_monitor()
        self.mon.start()
        self.ev_seen = 0
        self.te.delete(*self.te.get_children())
        self.btn_mon.configure(text="Stop monitor")

    def _feed_monitor(self):
        """Give the monitor what the scan learned: the router's real MAC and the DHCP lease time."""
        if not self.mon:
            return
        gwd = next((d for d in self.devices if d.get("online") and d.get("ip") == self.gw and d.get("mac")), None)
        if gwd:
            self.mon.gw_mac = gwd["mac"]
        if self.raw:
            self.mon.lease_time = M._lease_from_raw(self.raw) or self.raw["meta"].get("self_lease")

    def toggle_monitor(self):
        if self.mon and self.mon.running:
            self.mon_user_stopped = True       # a deliberate stop: the watchdog must not switch it back on
            self.mon.stop()
            self.btn_mon.configure(text="Start monitor")
            self.var_mon.set("Live monitor: stopped by you")
            self._tick_once()
        else:
            self.mon_user_stopped = False
            self._mon_tries = 0
            self.start_monitor()

    def _checklist_build(self):
        """Build the phone checklist OFF the UI thread (it walks devices/agents + router feed status). Stores the
        data cache the phone snapshot reads; only reads app state, never touches Tk."""
        try:
            self._checklist_cache = [{"ok": ok, "title": t, "detail": d}
                                     for ok, t, d, _, _ in self.home.checklist()]
        except Exception:  # noqa: BLE001
            pass

    def _tick(self):
        try:
            self._tick_once()
        except Exception:
            pass
        try:
            # Home only needs refreshing every ~6 s, not every 2 s - it rebuilds threat/problem/usage cards on the
            # UI thread, and doing that every tick was a big part of the "Not Responding" freeze (Rakesh, 14 Dec).
            if self.nav.current() == "home" and time.time() - getattr(self, "_home_ref_t", 0) > 6:
                self._home_ref_t = time.time()
                self.home.refresh()
                # Keep the TOP BAR's device count in step with the Home card. After a scan finishes, background
                # liveness pings keep marking a few more devices online (phones that answer late, devices that wake),
                # and the Home card - refreshed here every 6 s - picked those up while the top bar stayed frozen at
                # the number counted the moment the scan ended (Rakesh, 17 Dec: top bar 96, Home card 103). Re-read
                # the live count into the top bar on the same beat. Only while NOT scanning (the scan driver owns
                # var_sum during a scan).
                if not getattr(self, "scanning", False) and getattr(self, "snapshot_t", 0):
                    try:
                        when = time.strftime("%d-%b %H:%M", time.localtime(self.snapshot_t))
                        self.var_sum.set(f"Last scan ({when}):  " + self._summary_text())
                    except Exception:  # noqa: BLE001
                        pass
            if time.time() - getattr(self, "_upd_tick_t", 0) > 60:  # hourly + daily-15:00 update check
                self._upd_tick_t = time.time()
                self._daily_update()
            if time.time() - getattr(self, "_self_inv_t", 0) > 86400:
                self._self_inventory()
            if time.time() - getattr(self, "_report_t", 0) > 3600:  # once/hour is enough; it self-guards per day
                self._report_t = time.time()
                self._auto_daily_report()
            if time.time() - getattr(self, "_usage_insight_t", 0) > 86400:
                self._usage_insight_t = time.time()
                self._usage_spike_check()          # reads the history in a worker thread
            if getattr(self, "usage", None) and time.time() - getattr(self, "_usage_compact_t", 0) > 3600:
                # keeps usage.db bounded now that every PC reports: old hourly detail -> one row a day (logged)
                self._usage_compact_t = time.time()
                threading.Thread(target=self._usage_compact, daemon=True).start()
            if time.time() - getattr(self, "_endpoint_t", 0) > 300:   # USB copies seen by the LeakWatch agent
                self._endpoint_t = time.time()
                threading.Thread(target=self._endpoint_check, daemon=True).start()
            if time.time() - getattr(self, "_pk_t", 0) > 600:         # who asked for a passkey (this PC + agents)
                self._pk_t = time.time()
                threading.Thread(target=self._passkey_check, daemon=True).start()
            if time.time() - getattr(self, "_heal_t", 0) > 90:        # self-healing: fix app + network issues itself
                self._heal_t = time.time()
                try:
                    self._self_heal_pass()
                except Exception:  # noqa: BLE001
                    pass
            # Check every ~2 min (was 30) so a BREACH is seen and pushed to the phone quickly, not up to half an
            # hour later (Rakesh, 10 Dec: alert me immediately). The read is on a worker thread, so it never
            # freezes the window; _record_alert_plain already de-dupes so nothing is raised twice.
            if time.time() - getattr(self, "_pch_t", 0) > 120:        # what the agents found on the office PCs
                self._pch_t = time.time()
                threading.Thread(target=self._pchealth_check, daemon=True).start()
            if time.time() - getattr(self, "_falsesweep_t", 0) > 300:  # every 5 min: auto-close alerts the app can
                self._falsesweep_t = time.time()                       # see are false alarms, so the list only ever
                threading.Thread(target=self._auto_sweep_and_fix, daemon=True).start()  # holds REAL issues (Rakesh 11Dec)
            if time.time() - getattr(self, "_privsweep_t", 0) > 300:   # every 5 min: move screenshots + monitoring
                self._privsweep_t = time.time()                        # logs into the owner-only private folder
                threading.Thread(target=self._secure_private_records, daemon=True).start()
            if time.time() - getattr(self, "_brain_t", 0) > 600:      # every 10 min: fold every PC's confirmed
                self._brain_t = time.time()                           # threats into one office-wide brain and
                threading.Thread(target=self._brain_publish, daemon=True).start()  # publish it for the agents
            if time.time() - getattr(self, "_fleet_t", 0) > 600:      # every 10 min: a threat on 2+ PCs -> deep-clean
                self._fleet_t = time.time()                           # every affected PC + blacklist it network-wide
                threading.Thread(target=self._fleet_threat_sweep, daemon=True).start()
            if time.time() - getattr(self, "_brainpack_t", 0) > 60:   # every 1 min: publish the standby-brain pack
                self._brainpack_t = time.time()                       # (snapshot + heartbeat + hashed phone tokens)
                threading.Thread(target=self._brainpack_publish, daemon=True).start()  # so the phone survives PC off
            if time.time() - getattr(self, "_poe_t", 0) > 300:        # router PoE load (quiet on non-PoE routers)
                self._poe_t = time.time()
                threading.Thread(target=self._poe_poll, daemon=True).start()
            if time.time() - getattr(self, "_lanhealth_t", 0) > 600:  # every 10 min: LAN layer-2 health (storm/
                self._lanhealth_t = time.time()                       # loop/slow-link/proxy-ARP) via the brain
                threading.Thread(target=self._lan_health_check, daemon=True).start()
            if time.time() - getattr(self, "_dhcpgrow_t", 0) > 900:   # every 15 min: keep DHCP pool headroom so
                self._dhcpgrow_t = time.time()                        # it never fills (auto-grow +20 when low)
                threading.Thread(target=self._dhcp_headroom_check, daemon=True).start()
            if time.time() - getattr(self, "_autoreserve_t", 0) > 1800:  # every 30 min: pin permanent devices
                self._autoreserve_t = time.time()                        # (cameras/NVR/switches/printers) to a
                threading.Thread(target=self._autoreserve_fixed, daemon=True).start()  # fixed IP so conflicts stop
            self._auto_name_traffic()  # keep DNS naming on (self-throttled to 30 min) so sites stay clear
            if time.time() - getattr(self, "_dnsapply_t", 0) > 1800:   # every 30 min: if we have router access and
                self._dnsapply_t = time.time()                        # name-learning is on, point DHCP DNS at us
                threading.Thread(target=self._auto_point_dhcp_dns, daemon=True).start()
            if time.time() - getattr(self, "_autodeploy_t", 0) > 3600:  # hourly: push agent to PERMANENT PCs
                self._autodeploy_t = time.time()                        # only (guests seen 1-3 days are skipped)
                threading.Thread(target=self._auto_deploy_permanent, daemon=True).start()
            if time.time() - getattr(self, "_access_t", 0) > 600:     # devices blocked from joining (reply-only ARP)
                self._access_t = time.time()
                threading.Thread(target=self._access_poll, daemon=True).start()
            if time.time() - getattr(self, "_threatnews_t", 0) > 6 * 3600:  # ~4x/day: pull cyber-threat headlines
                self._threatnews_t = time.time()                           # + flag ones affecting his own stack
                threading.Thread(target=self._threatnews_refresh, daemon=True).start()
            if time.time() - getattr(self, "_checklist_t", 0) > 30:  # for the phone app (built OFF the UI thread now)
                self._checklist_t = time.time()                      # - checklist() walks devices/agents and was
                threading.Thread(target=self._checklist_build, daemon=True).start()  # freezing the window (14 Dec)
            if time.time() - getattr(self, "_snmp_bw_t", 0) > 25:
                self._snmp_bw_t = time.time()
                self._snmp_bw_sample()
            if time.time() - getattr(self, "_configbak_t", 0) > 21600:  # every 6h: catch hand-made router changes
                self._configbak_t = time.time()
                self._config_backup_auto()
            if time.time() - getattr(self, "_arpblock_t", 0) > 30:  # release any LAN block past its time limit -
                self._arpblock_t = time.time()                      # a safety net independent of how it started
                for ip in self.arpblock.expired():
                    e = self.arpblock.active.get(ip) or {}
                    self.arpblock.stop(ip)
                    self._health_log("LAN block", "info", f"Released {e.get('name') or ip} after the time limit.")
        except Exception:
            pass
        try:   # its own try: a failure in any check above must never stop the outage watch (and the reverse)
            if time.time() - getattr(self, "_svcwatch_t", 0) > getattr(self, "_svcwatch_every", 0):
                self._svcwatch_t = time.time()     # WhatsApp/Gmail/Teams... down? every 3 min, 1 min while
                self._svc_watch_tick()             # confirming a failure; the probes run on a worker thread
        except Exception:  # noqa: BLE001
            self._svcwatch_busy = False
        # These are only on-screen status labels; refreshing them every 2 s added needless UI-thread work. Every
        # ~5 s is imperceptible and lighter (Rakesh, 14 Dec: make the app lighter so it stops hanging).
        if time.time() - getattr(self, "_label_t", 0) > 5:
            self._label_t = time.time()
            try:
                self._share_label()
            except Exception:
                pass
            try:
                self._dnsfilter_info_refresh()
            except Exception:
                pass
        try:
            self._auto_tick()
        except Exception:
            pass
        try:
            nbs = len(self.mon.neighbors) if self.mon else 0
            if nbs != getattr(self, "_nb_count", 0) and self.devices:
                self._nb_count = nbs
                self.after_tags_changed()
        except Exception:
            pass
        self.after(2000, self._tick)

    def _snmp_bw_sample(self):
        """Kicks off a background read of every saved switch's port counters (nd_switchbw.sample_switch
        blocks ~1.2s per switch doing real SNMP I/O, so it must never run on the Tk thread). Devices.
        fill_devices() reads the result from self._snmp_bw_cache; this never touches it directly."""
        import nd_switchbw as SB
        switches = SB.get_switches(self.db)
        if not switches or getattr(self, "_snmp_bw_busy", False):
            return
        self._snmp_bw_busy = True

        def work():
            try:
                caches = [SB.sample_switch(s["ip"], s.get("community", "public"), s.get("version", "2c"))
                          for s in switches]
                merged = SB.merge_caches(caches)
                self._snmp_bw_cache, self._snmp_bw_cache_t = merged, time.time()
            except Exception:
                pass
            finally:
                self._snmp_bw_busy = False
        threading.Thread(target=work, daemon=True).start()

    def config_backup_path(self):
        st = self._settings()
        if "config_backups" in st:      # 3.28.0 - 3.28.3 kept "/export" text here (see nd_configbak.py)
            st.pop("config_backups", None)
            self._save_settings()
        return os.path.join(core.DATA_DIR, "config_backups.json")

    def _config_backup_auto(self):
        """Every 6h: read the router's own settings (print only) and, if they changed since the last
        backup, raise a normal alert - the same place a hand-made change in Winbox (a firewall rule, a port
        forward...) would otherwise go completely unnoticed. Never runs on the Tk thread (reads over the
        network); never writes anything to the router."""
        if getattr(self, "_configbak_busy", False):
            return
        import nd_routeros as RO
        import nd_configbak as CB
        c = RO.from_settings(self._settings(), self.gw)
        if not c:
            return
        path = self.config_backup_path()
        self._configbak_busy = True

        def work():
            try:
                with c:
                    res = CB.run_backup(c, path)
                if res["ok"] and res["changed"]:  # the first-ever backup is a baseline, not a "change"
                    self.q.put(("call", lambda: self._record_alert_plain(
                        "warning", "Router configuration changed: " + res["summary"], "Config backup")))
            except Exception:
                pass
            finally:
                self._configbak_busy = False
        threading.Thread(target=work, daemon=True).start()

    def _rebaseline_config_async(self, reason=""):
        """After the app makes its OWN router change, re-record the config as the new baseline so the 6-hourly
        backup checker does not flag the app's own edit as a mystery 'config changed' (Rakesh, 9 Dec: the alert
        kept firing on the .70/DNS changes the app itself made). Only OUTSIDE changes (WinBox by hand, a hacker)
        should alert. Runs off the UI thread; best-effort."""
        import nd_routeros as RO
        import nd_configbak as CB
        c = RO.from_settings(self._settings(), self.gw)
        if not c:
            return
        path = self.config_backup_path()

        def work():
            try:
                with c:
                    if CB.rebaseline(c, path):
                        self.q.put(("call", lambda: self._log_event(
                            "info", "Re-baselined the router config backup after an app change%s - only changes "
                                    "made outside the app will be flagged from now." %
                                    ((" (" + reason + ")") if reason else ""), "Config backup")))
            except Exception:  # noqa: BLE001
                pass
        threading.Thread(target=work, daemon=True).start()

    def _note_feeds(self, mon):
        """Remembers that the router log / NetFlow arrived (and at which PC IP), at most every 10 minutes."""
        changed = False
        with core.DB_LOCK:
            seen = self.db.setdefault("feeds_seen", {})
            for k, last in (("syslog", mon.last_syslog), ("flow", mon.last_flow)):
                h = seen.get(k) or {}
                if last and (last - h.get("ts", 0) > 600 or h.get("lip") != mon.lip):
                    seen[k] = {"ts": last, "lip": mon.lip}
                    changed = True
        if changed:
            core.save_db(self.db)

    def _self_inventory(self):
        """This PC's own details for the inventory (Windows; PowerShell in the background, once a day)."""
        if not core.IS_WIN or getattr(self, "_self_inv_running", False):
            return
        self._self_inv_running = True
        self._self_inv_t = time.time()

        def work():
            try:
                out = core.run(T.local_inventory_cmd(), 180)
                hw = json.loads(out[out.find("{"):out.rfind("}") + 1]) if "{" in out else {}
                mac = core.local_mac(self.lip) or ""
                data = {"hostname": socket.gethostname(), "user": os.environ.get("USERNAME", ""),
                        "os": hw.get("os_name", ""), "hw": hw, "adapters": [{"mac": mac}] if mac else [],
                        "actions": ["details of the Network Doctor PC itself"]}
                if hw:
                    self.q.put(("call", lambda: self._apply_report(self.lip, data, quiet=True)))
            except Exception:
                pass
            finally:
                self._self_inv_running = False
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- recorders (history while this PC is off)
    def _on_dns_line(self, text):
        """Router DNS-log line: to the usage history, and noted as 'received live' for the recorders' import."""
        ok = self.usage.dns_log(text)
        if ok and self.cov:
            self.cov.note("dns", time.time())
        return ok

    def _lan_text(self):
        lan = getattr(self, "_mon_lan", "")
        if lan:
            return lan
        try:
            nets = core.parse_nets(self.var_net.get())
            local = next((n for n in nets if core.in_net(self.lip, n)), nets[0])
            return ", ".join(str(n) for n in [local] + [n for n in nets if n != local])
        except Exception:  # noqa: BLE001
            return self.net

    def _rec_root(self):
        # A blank endpoint_dir is normal now, so default the recorder folder to the same place every other
        # report lives (Downloads\NetworkDoctor\collect) instead of returning nothing and blocking the feature
        # with "set the shared folder first". One source fix clears all the recorder/agent-removal blockers.
        central = self._settings().get("endpoint_dir") or ""
        base = central or EP.reports_dir("")
        return base, os.path.join(base, "collect")

    def _recorders_import(self, manual=False):
        """In the background: adds every finished recorder file from the share to the usage history, through the
        same code as live traffic. Slices the app already has (live or from another recorder) are skipped."""
        central, root = self._rec_root()
        if not (self.usage and self.cov and root) or self._rec_busy or not os.path.isdir(root):
            if manual and not root:
                messagebox.showinfo(APP, "Set the IT shared folder first (Setup > endpoint_dir).")
            return
        self._rec_busy = True

        def make_traffic(sink):
            t = M.TrafficStore(self._lan_text(), CL._NoThreat(), self.orgs, lambda *a, **k: None)
            t.sink = sink
            return t

        def work():
            res = {}
            try:
                if self._rec_importer is None:
                    self._rec_importer = CL.Importer(self.usage, self.cov, make_traffic, M.FlowParser)
                if self.mon:
                    self._rec_importer.seed_templates(dict(self.mon.parser.templates))
                res = self._rec_importer.run([root])
            except Exception as e:  # noqa: BLE001
                res = {"error": str(e)}
            finally:
                self._rec_busy = False
            self._rec_last = dict(res, t=time.time())
            if res.get("flows") or res.get("dns"):
                self.q.put(("call", lambda: self._health_log(
                    "Recorders", "info", f"Added {res['flows']} traffic records and {res['dns']} DNS look-ups "
                    f"recorded by {', '.join(res['pcs'])} while this PC was off")))
            if manual:
                self.q.put(("call", lambda: self._recorders_refresh(note=True)))
        threading.Thread(target=work, daemon=True, name="recorders-import").start()

    def _agent_pcs(self):
        """{PC name: IP} from the PC agents' reports in the share."""
        central, _ = self._rec_root()
        out = {}
        try:
            import nd_endpoint as _EP
            for r in _EP.read_reports(_EP.default_dirs(central)):
                pc = (r.get("hostname") or "").strip()
                if pc and r.get("ip"):
                    out[pc] = r["ip"]
        except Exception:  # noqa: BLE001
            pass
        return out

    def _cloud_publish_fleet(self):
        """Rakesh, 24 Dec: 'rakesh pc is my own it pc and it is on lan network so its latest data should
        be available there'. Problem: the admin phone's Chat tool list_pcs reads from the cloud's
        /api/pc-state, but individual PC agents (including Rakesh's own IT PC) only started reporting to
        the cloud with agent 2.9.51 - older ones still post only to the LAN share. So the chat said 'no
        PC is reporting' even though the desktop app on his IT PC had every PC's report sitting in the
        share locally.

        This method bridges that gap: the desktop app periodically re-publishes every PC report it has
        in the LAN share to the cloud, using the same report_key the agents use. One HTTP POST per PC
        per cycle, newest-report-wins semantics (ON CONFLICT DO UPDATE on the cloud side). The admin's
        chat and PC list then see the full fleet from anywhere even on PCs still running old agents.

        Called on a background thread every ~60s from _cloud_publish_loop(), self-healing (any error on
        one PC never stops the others; a network failure is just retried the next cycle)."""
        if not getattr(self, "_cloud_publish_enabled", True):
            return
        try:
            import nd_endpoint as _EP
            import urllib.request, json as _json
            key = (self._settings().get("share", {}) or {}).get("report_key", "").strip()
            if not key:
                return                      # no key, nothing to authenticate with
            central, _r = self._rec_root()
            reports = _EP.read_reports(_EP.default_dirs(central))
            if not reports:
                return
            url_base = "https://ndcloud.pacheriya.com"
            for rep in reports:
                host = (rep.get("hostname") or "").strip()
                if not host:
                    continue
                # Mirror the PC agent's wire format: /api/agent?name=pc-<host>.json with X-ND-Report.
                name = "pc-{}.json".format(host)
                body = _json.dumps(rep).encode("utf-8")
                req = urllib.request.Request(
                    url_base + "/api/agent?name=" + urllib.parse.quote(name) + "&replace=1",
                    data=body, method="POST",
                )
                req.add_header("X-ND-Report", key)
                req.add_header("Content-Type", "application/json")
                try:
                    with urllib.request.urlopen(req, timeout=8) as r:
                        r.read()
                except Exception:
                    continue                 # single-PC failures never block the rest of the fleet
        except Exception:
            pass

    def _cloud_publish_loop(self):
        """Infinite background loop that publishes the fleet to cloud every 60s. Started once from
        the app's init sequence. Cheap: <1 KB per PC per minute, skipped entirely if no report_key."""
        import time as _t
        while True:
            try: self._cloud_publish_fleet()
            except Exception: pass
            try: self._cloud_self_test()
            except Exception: pass
            _t.sleep(60)

    def _copy_diag_to_clipboard(self):
        """Build the Claude-ready diagnostic markdown and put it on the clipboard. Toast so Rakesh
        knows it worked and can paste right into any chat."""
        try:
            text = nd_diag.build_report(self)
            self.clipboard_clear()
            self.clipboard_append(text)
            self.update()  # keeps the clipboard content after the app closes on some Tk versions
            kb = len(text.encode('utf-8')) // 1024 or 1
            self.var_status.set(f"Diagnostic report copied ({kb} KB). Paste into Claude.")
            from tkinter import messagebox
            messagebox.showinfo(APP, f"Diagnostic report copied to clipboard ({kb} KB).\n\n"
                                "Open any Claude chat (claude.ai or the Chat (AI) tab here) and paste it.")
        except Exception as e:
            self.var_status.set(f"Could not copy report: {e}")

    def _force_update_local_agent(self):
        """Rakesh, 24 Dec: 'my own pc is showing stale'. The 'Fix everything + update agents' button
        tries the whole fleet; this one targets the PS agent on THIS admin PC specifically, for the
        case where the local agent has fallen behind (RAKESH-IT stale 27h on agent 2.9.48 while the
        rest of the fleet moved on). Runs the agent's own -Mode update path which fetches
        /api/agent-dist from this admin, replaces the installed .ps1, restarts and reports.

        Shows the result in a dialog so you know whether it worked without digging through the agent
        folder. Entirely harmless if the agent is already current."""
        import subprocess, os, threading, tkinter.messagebox as mb
        candidates = [
            os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "NetworkDoctor", "networkdoctor-agent.ps1"),
            os.path.join(os.environ.get("ProgramData", r"C:\ProgramData"), "NetworkDoctor", "agent", "networkdoctor-agent.ps1"),
        ]
        agent = next((p for p in candidates if os.path.exists(p)), "")
        if not agent:
            mb.showinfo(APP, "Could not find the PS agent on this PC. Install it from 'Fix everything + update agents' "
                        "first, then come back and press this button.")
            return
        self.var_status.set("Updating the agent on this PC... this takes ~20 seconds.")

        def _run():
            try:
                r = subprocess.run(
                    ["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", agent, "-Mode", "update"],
                    capture_output=True, text=True, timeout=120,
                    creationflags=0x08000000 if core.IS_WIN else 0,
                )
                # Read back the version from the (possibly replaced) agent file.
                ver = "unknown"
                try:
                    with open(agent, encoding="utf-8-sig", errors="replace") as fh:
                        for line in fh:
                            if '$AgentVersion' in line and '=' in line:
                                import re as _re
                                m = _re.search(r'"([0-9.]+)"', line)
                                if m: ver = m.group(1); break
                except Exception:
                    pass
                self.after(0, lambda: mb.showinfo(
                    APP,
                    f"Local agent is now version {ver}.\n\n"
                    f"Exit code: {r.returncode}\n"
                    f"(it may take 1-2 minutes for the new version to appear in the Computers list)"))
                self.var_status.set(f"Local agent updated to {ver}")
            except Exception as e:
                self.after(0, lambda: mb.showerror(APP, f"Update failed: {e}"))
                self.var_status.set("Local agent update failed")

        threading.Thread(target=_run, daemon=True).start()

    def _cloud_self_test(self):
        """Rakesh, 24 Dec: 'Fix all these types of issues in the app'. Runs once a minute after startup to
        catch the class of silent-misconfiguration bugs that bit us this week - wrong PublicReportUrl,
        missing report_key, dead cloud endpoint, id mismatch. Writes a small badge into the About tab so
        the user sees the status without having to ask. Never shows a popup or interrupts work."""
        try:
            import urllib.request
            # 1. Is the cloud reachable at all?
            with urllib.request.urlopen("https://ndcloud.pacheriya.com/api/hello", timeout=5) as r:
                r.read()
            # 2. Do we have a report_key configured?
            key = (self._settings().get("share", {}) or {}).get("report_key", "").strip()
            if not key:
                self._cloud_status = "no key (set up share)"
                return
            # 3. Did our own PC publish reach cloud? Check /api/debug which counts reports.
            req = urllib.request.Request("https://ndcloud.pacheriya.com/api/debug")
            req.add_header("X-ND-Report", key)
            with urllib.request.urlopen(req, timeout=5) as r:
                import json as _json
                data = _json.loads(r.read())
            pc_count = int(data.get("total_reports", 0) or 0)
            self._cloud_status = f"ok, {pc_count} reports in cloud"
        except Exception as e:
            self._cloud_status = f"unreachable ({e})"

    def cloud_status(self):
        """Public getter the About tab reads to show the current self-test state."""
        return getattr(self, "_cloud_status", "checking...")

    def _recorders_refresh(self, note=False):
        tree = getattr(self, "tree_rec", None)
        if not tree:
            return
        central, _ = self._rec_root()
        rows = CL.status(central, self.cov, agents=self._agent_pcs()) if central else []
        tree.delete(*tree.get_children())
        now = time.time()
        for r in rows:
            state = r["state"] + (" - PC's IP changed: press Make recorder again" if r["ip_changed"] else "")
            tree.insert("", "end", iid=r["pc"], values=(r["pc"], r["ip"], state, CL.fmt_ago(r["last_data"], now),
                                                         r["pending_on_pc"] + r["waiting"], r["imported"]))
        last = self._rec_last
        if not central:
            msg = "Set the IT shared folder (endpoint_dir) first - recorders send their files there."
        elif not rows:
            msg = ("No recorder yet. Pick a PC that stays on (or is on when this one is off) and press "
                   "'Make recorder'.")
        else:
            msg = f"{sum(1 for r in rows if r['state'] == 'Recording')} of {len(rows)} recording."
        if last.get("t"):
            msg += (f" Last import {CL.fmt_ago(last['t'], now)}: {last.get('flows', 0)} records, "
                    f"{last.get('dns', 0)} DNS look-ups" + (f", error: {last['error']}" if last.get("error") else "") + ".")
        self.var_rec_info.set(msg)

    def _recorder_make(self):
        """Turn a PC (with the PC agent) into a recorder: switch file in the share + a copy of the router's
        traffic data and DNS log to that PC. Reversible with 'Stop recording' or the router reset."""
        central, _ = self._rec_root()
        if not central:
            messagebox.showinfo(APP, "Set the IT shared folder first (Setup > endpoint_dir).")
            return
        pcs = self._agent_pcs()
        on = CL.switched_on(central)
        if len(on) >= CL.MAX_RECORDERS:
            messagebox.showinfo(APP, f"{CL.MAX_RECORDERS} recorders are enough (each one is one more copy of the "
                                     "traffic data on the router). Stop one first.")
            return
        from tkinter import simpledialog
        listing = ", ".join(sorted(pcs)) or "(no PC agent has reported yet)"
        who = simpledialog.askstring(APP, "Which PC should record while this PC is off?\n\nPick one that stays on "
                                     "(or is on when this one is off). It must have the PC agent.\n\nPCs with the "
                                     f"agent: {listing}\n\nType the PC's computer name:", parent=self)
        if not who:
            return
        who = who.strip()
        match = next((p for p in pcs if p.lower() == who.lower()), None)
        if not match:
            messagebox.showinfo(APP, f"'{who}' has no PC agent report in the share yet. Install the agent there "
                                     "first (Setup > Deploy the PC agent).")
            return
        ip = pcs[match]
        if ip == self.lip:
            messagebox.showinfo(APP, "That is this PC. Pick another PC - this one already records while it is on.")
            return
        if not messagebox.askyesno(APP, f"Make {match} ({ip}) a recorder?\n\n- The router sends a COPY of the "
                                        f"traffic data and DNS log to {ip} (UDP {CL.FLOW_PORT} / {CL.DNS_PORT}). "
                                        "This PC keeps getting its own copy; no rule, limit or block changes.\n"
                                        f"- The agent on {match} opens those two ports for the local network "
                                        "only and saves what arrives (about 20-100 MB a day, kept 14 days).\n"
                                        "- Undo: 'Stop recording', or the router reset.\n\nKeep that PC on a fixed "
                                        "IP (IP-MAC binding)."):
            return
        try:
            CL.set_switch(central, match, True, self._agent_secret())
        except OSError as e:
            messagebox.showerror(APP, f"Could not write to the share: {e}")
            return
        self._rec_router(CL.router_add(ip), f"Recorder {match}: copy of traffic data to {ip}")
        self._recorders_refresh()

    def _recorder_stop(self):
        tree = getattr(self, "tree_rec", None)
        sel = tree.selection() if tree else ()
        if not sel:
            messagebox.showinfo(APP, "Select a recorder in the list first.")
            return
        central, _ = self._rec_root()
        pc = sel[0]
        ip = tree.item(pc, "values")[1] or self._agent_pcs().get(pc, "")
        if not messagebox.askyesno(APP, f"Stop recording on {pc}?\n\nThe router stops sending it a copy, and the "
                                        "agent there closes its ports. Files already in the share are still "
                                        "imported."):
            return
        try:
            CL.set_switch(central, pc, False, "")
        except OSError:
            pass
        if ip:
            self._rec_router(CL.router_remove(ip), f"Stop recorder {pc}")
        self._recorders_refresh()

    def _rec_router(self, script, what):
        """Applies a recorder change on the router (router login saved), else copies it for WinBox."""
        if self.router_client(ask=False):
            self.router_apply(script, what, done=lambda err: self._recorders_refresh())
            return
        self.clipboard_clear()
        self.clipboard_append(script)
        messagebox.showinfo(APP, f"{what}\n\nNo router login is saved, so the commands were copied. Paste them "
                                 "in WinBox > New Terminal:\n\n" + script)

    def _usage_devices(self):
        """Tells the usage history which MAC / name is behind each IP (after a scan or a tag change)."""
        if self.usage:
            try:
                self.usage.set_devices(self.devices, T.tags_of(self.db))
            except Exception:
                pass

    def _usage_tick(self):
        """Saves usage every minute; every 3 minutes reads the router's DNS cache (names of internet addresses)."""
        if not self.usage:
            return
        # Flush usage to disk every ~20 s, not every 2 s. It's a SQLite write and, with every PC reporting, doing it
        # on the UI thread every tick was needless work that helped freeze the window (Rakesh, 14 Dec). The buffer
        # holds fine for 20 s; it's also flushed on close.
        if time.time() - getattr(self, "_usage_flush_t", 0) > 20:
            self._usage_flush_t = time.time()
            try:
                self.usage.flush()
                if self.cov:
                    self.cov.flush()
            except Exception:
                pass
        if time.time() - self._rec_t > 120:   # recorders: pick up what they recorded while this PC was off
            self._rec_t = time.time()
            self._recorders_import()
        # router DNS cache: names of the sites each address belongs to. Printing the whole cache costs the router
        # CPU (thousands of entries); while this PC's own DNS server answers the office it already sees every
        # name, so read the router's cache only every 5 minutes then.
        every = 300 if (self.dnsfilter is not None and self.dnsfilter.queries) else 60
        if time.time() - self._dns_poll_t < every:
            return
        self._dns_poll_t = time.time()
        c = RO.from_settings(self._settings(), self.gw)

        def work():
            # this PC's own DNS cache - names ITS live traffic exactly, with no router login needed
            if core.IS_WIN and self.lip:
                try:
                    out = core.run(["ipconfig", "/displaydns"], 8) or ""
                    pairs = US.cache_pairs(US.displaydns_rows(out))
                    if pairs:
                        self.usage.learn_names(pairs, self.lip)
                except Exception:
                    pass
            # the router's DNS cache - names every device's traffic (needs the router login saved)
            if c:
                try:
                    with c:
                        rows = c.cmd("/ip/dns/cache/all/print")
                    self.usage.learn_names(US.cache_pairs(rows))
                except Exception:
                    pass
        threading.Thread(target=work, daemon=True).start()
        self._auto_name_traffic()

    def _auto_name_traffic(self):
        """Turn DNS naming ON automatically for everyone and KEEP it on, so sites stay clear (no 'CDN (various)' /
        'Unnamed servers'). If a lot of traffic has no name (usage is 'blind' because the router DNS log isn't
        arriving) and a router login is saved, apply the name-traffic fix. RE-CHECKS every 30 min, not just once,
        because this office's router reboots on power cuts and can lose the logging setting (Rakesh: sites still
        not clear, 27 Nov). Skippable via auto_name_dns=False; fully reversible from the Assistant ('naming')."""
        if not self._settings().get("auto_name_dns", True):
            return
        if time.time() - getattr(self, "_name_dns_t", 0) < 1800:
            return                      # re-check at most every 30 min
        if self.usage is None or self.usage.dns_log_rx > 0:
            return                      # DNS log already arriving -> naming already works, nothing to do
        if self.usage.naming_blindness() < 0.25:
            return                      # most traffic is already named -> don't touch the router
        c = self.router_client(ask=False)
        if not c:
            return                      # no login -> can't; the Assistant shows the manual option
        self._name_dns_t = time.time()
        first = not getattr(self, "_named_traffic_done", False)
        self._named_traffic_done = True

        def work():
            try:
                apply_s, _undo = T.name_traffic_commands()
                with c:
                    c.run_script(apply_s)
                if first:               # only log the first time so it isn't noisy on every re-check
                    self.q.put(("call", lambda: self._log_event(
                        "info", "DNS naming turned on automatically (so every device's sites get named for usage "
                        "and productivity).", "Usage")))
            except Exception:  # noqa: BLE001
                self._name_dns_t = 0    # let it retry on the next tick if the apply failed
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- Self-healing (Rakesh, 17 Dec)
    def _heal_signals(self):
        """Gather the health facts the self-heal rules read. All best-effort - a missing signal reads as 'healthy'
        so the engine never acts on a blind spot."""
        import types as _t
        s = _t.SimpleNamespace()
        mon = getattr(self, "mon", None)
        st = self._settings()
        s.share_on = bool(self.var_share.get()) if hasattr(self, "var_share") else False
        s.reports_enabled = bool(st.get("reports_enabled", False))
        s.monitor_running = bool(mon and getattr(mon, "running", False))
        s.share_running = bool(getattr(self, "share", None) and getattr(self.share, "running", False))
        s.router_configured = bool(self.gw)
        # age of the newest router feed (syslog or flow); None if we never had one
        last = [t for t in (getattr(mon, "last_syslog", None), getattr(mon, "last_flow", None)) if t]
        s.feeds_age = (time.time() - max(last)) if last else None
        try:
            s.data_dir_ok = os.path.isdir(core.DATA_DIR) and os.access(core.DATA_DIR, os.W_OK)
        except Exception:  # noqa: BLE001
            s.data_dir_ok = True
        # network: DNS + gateway reachability (cheap, cached between passes)
        s.dns_broken = bool(getattr(self, "_heal_dns_broken", False))
        s.gateway_set = bool(self.gw)
        s.gateway_down = bool(getattr(self, "_heal_gw_down", False))
        s.ip_conflicts = sum(1 for d in (self.devices or []) if d.get("conflict"))
        # agent fleet
        try:
            s.stale_agents = len(getattr(self, "_stale_pcs", []) or [])
        except Exception:  # noqa: BLE001
            s.stale_agents = 0
        s.outdated_agents = int(getattr(self, "_outdated_agent_count", 0) or 0)
        return s

    def _heal_actions(self):
        """The real fixes the self-heal rules call. Each returns True if it ran. Conservative and reversible."""
        app = self

        class Actions:
            def restart_monitor(self):
                try:
                    app.start_monitor()
                    return True
                except Exception:  # noqa: BLE001
                    return False

            def restart_share(self):
                try:
                    app._ensure_share()
                    return bool(app.share and app.share.running)
                except Exception:  # noqa: BLE001
                    return False

            def rearm_feeds(self):
                # bounce the monitor so the UDP listeners re-bind and the router feeds flow again
                try:
                    app.start_monitor()
                    return True
                except Exception:  # noqa: BLE001
                    return False

            def ensure_data_dir(self):
                try:
                    os.makedirs(core.DATA_DIR, exist_ok=True)
                    return os.access(core.DATA_DIR, os.W_OK)
                except Exception:  # noqa: BLE001
                    return False

            def fix_dns(self):
                try:
                    if core.IS_WIN:
                        core.run(["ipconfig", "/flushdns"], 8)
                    app._heal_dns_broken = False
                    return True
                except Exception:  # noqa: BLE001
                    return False

            def renew_ip(self):
                try:
                    if core.IS_WIN:
                        core.run(["ipconfig", "/renew"], 20)
                    app._heal_gw_down = False
                    return True
                except Exception:  # noqa: BLE001
                    return False

            def resolve_ip_conflict(self):
                return False      # suggest-only rule; never auto-run

            def rewake_stale_agents(self):
                try:
                    app.queue_agent_want("ALL", "agent-resume")
                    return True
                except Exception:  # noqa: BLE001
                    return False

            def push_agent_update(self):
                return True       # agents self-update on their own timer; nothing destructive to do

        return Actions()

    def _self_heal_pass(self):
        """One self-healing pass: detect app/network/agent problems and fix the safe ones automatically. Runs on
        the _tick timer. Dangerous fixes are only ever suggested (shown on the Fix Assistant), never auto-run."""
        import nd_selfheal
        if getattr(self, "_heal_engine", None) is None:
            self._heal_engine = nd_selfheal.HealEngine(nd_selfheal.build_rules())
        # refresh the two probed signals occasionally (DNS + gateway), off the UI thread
        if time.time() - getattr(self, "_heal_probe_t", 0) > 120:
            self._heal_probe_t = time.time()
            threading.Thread(target=self._heal_probe, daemon=True).start()
        auto = bool(self._settings().get("self_heal_auto", True))
        res = self._heal_engine.run_once(self._heal_signals(), self._heal_actions(), auto=auto)
        for row in res["fixed"]:
            self._health_log("Self-heal", "info", "Fixed: %s - %s" % (row["title"], row.get("explain", "")))
            # keep an outage history for the big network/app problems, so Rakesh can see a history later
            if row["name"] in ("gateway_unreachable", "dns_broken", "monitor_down", "share_down", "feeds_stale"):
                try:
                    import nd_fixerkb as KB
                    KB.log_outage("app" if "down" in row["name"] or "feeds" in row["name"] else "network",
                                  row["title"])
                except Exception:  # noqa: BLE001
                    pass

    def _heal_probe(self):
        """Cheap network probes for the healer: is DNS resolving, is the gateway answering. Cached on self."""
        try:
            import socket
            socket.setdefaulttimeout(2.5)
            try:
                socket.gethostbyname("www.google.com")
                self._heal_dns_broken = False
            except Exception:  # noqa: BLE001
                # a second name in case one host is just down
                try:
                    socket.gethostbyname("cloudflare.com")
                    self._heal_dns_broken = False
                except Exception:  # noqa: BLE001
                    self._heal_dns_broken = True
        except Exception:  # noqa: BLE001
            pass
        try:
            if self.gw:
                out = core.run(core.ping_cmd(self.gw, 1000), 4)
                self._heal_gw_down = not bool(re.search(r"ttl", out, re.I))
        except Exception:  # noqa: BLE001
            self._heal_gw_down = False

    def _tick_once(self):
        self._monitor_watchdog()
        mon = self.mon
        if not mon:
            if not self.mon_error and not self.mon_user_stopped:
                self.var_mon.set("Live monitor: starting...")
            return
        if not mon.running and not self.mon_user_stopped:
            self.var_mon.set("Live monitor: not running - restarting it")
        page = getattr(self, "sweep_tab", None)
        if self.scanning or self.quick_running or getattr(self, "_auto_sweep_busy", False) \
                or (page is not None and page.running):
            # this app's own scan / check / login sweep is running: its burst of ARP and probes is not a
            # storm and a late ping is not a dead router (nd_monitor: quiet_until). 25 s past the end.
            mon.quiet_until = time.time() + 25
        if core.IS_PRO and getattr(self, "defense", None):
            self.defense.gw_ip = self.gw
            self.defense.own_ip = getattr(self, "lip", "")
            self._scan_watch()
        fs = mon.feed_status()
        self._note_feeds(mon)
        self._usage_tick()
        self.mon_labels["flows"].set(fs["flows"])
        self.mon_labels["syslog"].set(fs["syslog"])
        # show how naming is doing: real site names read from TLS (SNI) + from the router DNS log. If both are 0
        # while traffic flows, naming isn't working (DNS log not arriving) and sites show as "CDN / service".
        nm = ""
        try:
            sni = getattr(mon, "sni_rx", 0)
            dns = self.usage.dns_log_rx if self.usage else 0
            if sni or dns:
                nm = f"  |  names: {sni} from TLS, {dns} from DNS"
            elif fs["sniffer"].startswith("running"):
                nm = "  |  names: none yet (turn on router DNS logging in Setup if sites show as CDN/service)"
        except Exception:  # noqa: BLE001
            pass
        self.mon_labels["sniffer"].set(fs["sniffer"] + nm)
        b = f"{fs['bcast']:.0f}" if fs["bcast"] is not None else "?"
        g = (f"{fs['gw_avg']:.0f} ms avg, {fs['gw_max']:.0f} max" if fs["gw_avg"] is not None else
             "not answering" if fs["gw"] else "no router found")
        mc = f"  |  multicast {fs['mcast']:.0f}/s" if fs.get("mcast") is not None else ""
        bl = "broadcast+multicast" if fs.get("bcast_mixed") else "broadcasts"
        self.mon_labels["health"].set(f"{bl} {b}/s{mc}  |  router {g}, loss {fs['gw_loss']:.0f}%")
        rt = fs["runtime"]
        self.var_mon.set(f"Live monitor: {'ON' if mon.running else 'stopped'} {rt // 3600}h{rt % 3600 // 60:02d}m"
                         + (f" | {fs['bcast']:.0f} bc/s" if fs["bcast"] is not None else ""))
        # events - capped per tick so an event storm (broadcast loop, ARP flood) cannot freeze the UI;
        # any backlog is drained on a follow-up that lets Tk process clicks/repaints in between.
        EV_PER_TICK = 150
        evs = mon.events_since(self.ev_seen)
        for e in evs[:EV_PER_TICK]:
            self.ev_seen = e["seq"]
            if e["sev"] == "debug":
                continue
            self.te.insert("", 0, text=M.tstr(e["t"]), values=(e["sev"].upper(), e["src"], e["text"]),
                           tags=(e["sev"],))
            self._event_alert(e)
        if len(evs) > EV_PER_TICK:
            self.after(1, lambda: self._tick_once() if self.mon else None)
        kids = self.te.get_children()
        if len(kids) > 1500:
            self.te.delete(*kids[1500:])
        # The graph, the top-talkers table and the bandwidth column are only DRAWN while their page is on screen
        # (14 Dec, lighter app: they were redrawn every 2 s all day behind other pages, and with the window
        # minimised). The talkers' app/site cache also feeds the phone, so it still refreshes every 15 s unseen.
        now_t = time.time()
        if self._page_shown("monitor"):
            self._graph()
        if self._page_shown("monitor") or now_t - getattr(self, "_talkers_t", 0) >= 15:
            self._talkers_t = now_t
            self._talkers()
        if (self.var_sort_bw.get() or mon.last_flow) and self._page_shown("devices"):
            self._update_bw_column()

    def _page_shown(self, key):
        """True when that page is the one on screen and the window is not minimised (cheap; never raises)."""
        try:
            return self.nav.current() == key and self.state() != "iconic"
        except Exception:  # noqa: BLE001
            return True

    def _graph(self):
        c = self.cv
        c.delete("all")
        w, h = max(c.winfo_width(), 400), max(c.winfo_height(), 100)
        now = time.time()
        span = 600
        data = self.mon.samples_copy(now - span)
        x0 = 50
        sx = lambda t: x0 + (w - x0 - 10) * (t - (now - span)) / span
        c.create_line(x0, h - 18, w - 10, h - 18, fill="#d0d5dd")
        mb = max([s[1] for s in data if s[1] is not None] + [100])
        ml = max([s[2] for s in data if s[2] is not None] + [20])
        c.create_text(4, 4, anchor="nw", fill="#2e90fa", text=f"bcast {mb:.0f}/s")
        c.create_text(4, 18, anchor="nw", fill="#f79009", text=f"ping {ml:.0f} ms")
        c.create_text(x0, h - 4, anchor="sw", fill="#667085", text="10 min ago")
        c.create_text(w - 10, h - 4, anchor="se", fill="#667085", text="now")
        if mb > M.STORM_PPS:
            y300 = h - 18 - (h - 30) * M.STORM_PPS / mb
            c.create_line(x0, y300, w - 10, y300, fill="#fda29b", dash=(4, 3))
            c.create_text(w - 12, y300 - 2, anchor="se", fill="#f04438", text=f"storm level {M.STORM_PPS}/s")
        for iface, lst in self.mon.links_copy().items():
            for t, s in lst:
                if t >= now - span and s == "down":
                    x = sx(t)
                    c.create_line(x, 10, x, h - 18, fill="#f04438", width=2)
                    c.create_text(x + 2, 10, anchor="nw", fill="#f04438", text=f"{iface} down")
        pb, pl = [], []
        for t, b, ms in data:
            x = sx(t)
            if b is not None:
                pb += [x, h - 18 - (h - 30) * b / mb]
            if ms is not None:
                pl += [x, h - 18 - (h - 30) * ms / ml]
            else:
                c.create_line(x, h - 18, x, h - 26, fill="#f04438")
        if len(pb) >= 4:
            c.create_line(*pb, fill="#2e90fa", width=2)
        if len(pl) >= 4:
            c.create_line(*pl, fill="#f79009", width=1)

    def _talkers(self):
        tv = self.tt
        mon = self.mon
        if not mon.last_flow:
            if not tv.exists("wait"):
                tv.delete(*tv.get_children())
                tv.insert("", "end", iid="wait", text="Waiting for traffic data from the router",
                          values=("", "", "", "", "See Setup tab", ""))
            return
        if tv.exists("wait"):
            tv.delete("wait")
        rates = mon.traffic.rates(120)
        names = {d["ip"]: d for d in self.devices if d.get("online")}
        # Only show devices that are ACTUALLY using bandwidth right now or in the last 10 min. The router's flow
        # table keeps an IP after its device leaves, so without this filter a phone that went offline (e.g. an
        # ex-employee's) lingered on the list with a stale total and no name (Rakesh, 10 Dec: "app caches all
        # devices, not updating usage properly, a device without name is in it"). An IP with no current rate AND
        # no traffic in the last 10 min is gone - drop it.
        active = []
        for ip, r in rates.items():
            if (r["down_bps"] + r["up_bps"]) > 0:
                active.append((ip, r))
            else:
                u10, d10 = mon.traffic.window_total(ip, 600)
                if u10 + d10 > 0:
                    active.append((ip, r))
        top = sorted(active, key=lambda x: -(x[1]["down_bps"] + x[1]["up_bps"]))[:30]
        cache = getattr(self, "_app_cache", {})
        now = time.time()
        keep = set()
        for pos, (ip, r) in enumerate(top):
            c = cache.get(ip)
            if not c or now - c[0] > 15:  # main app / risk summary refreshed every 15 s per device
                rem, threats, risks = mon.traffic.remotes(ip)
                rem.sort(key=lambda x: -(x[1][0] + x[1][1]))
                app_c, site_c = Counter(), Counter()
                for n, ((remote, svc, proto, inbound), v) in enumerate(rem[:300]):
                    info = self.orgs.get(remote) if n < 5 else self.orgs.cache_peek(remote)
                    known = self.usage.app_for(ip, remote) if (self.usage and not inbound) else None
                    app_c[known or M.classify(remote, svc, proto, info, inbound, ip)[0]] += v[0] + v[1]
                    site_c[self._site_name(ip, remote, info, svc, inbound)] += v[0] + v[1]
                main = app_c.most_common(1)[0][0] if app_c else ""
                site_c.pop("", None)
                main_site = site_c.most_common(1)[0][0] if site_c else ""
                bad = [k for k, v in threats.items() if v[1] != "tor" and not v[2]]
                risk = ("MALWARE: " + bad[0]) if bad else (sorted(risks)[0] if risks else "")
                c = cache[ip] = (now, main, risk, bool(bad), bool(risks), main_site)
            _, main, risk, bad, risky, main_site = c
            u10, d10 = mon.traffic.window_total(ip, 600)
            d = names.get(ip)
            # Skip a leftover that is neither online NOR moving data now - a device that left (e.g. an ex-employee's
            # phone) whose flow row the router still holds (Rakesh, 10 Dec). The active filter above catches most;
            # this is the belt-and-braces guard, placed before keep.add so the stale row is also removed from view.
            if not d and (r["down_bps"] + r["up_bps"]) == 0 and (u10 + d10) == 0:
                continue
            tag = ("critical",) if bad else ("warning",) if risky else ("hot",) if r["down_bps"] + r["up_bps"] > 1.25e6 else ()
            iid = "t" + ip
            keep.add(iid)
            vals = (ip, M.fmt_rate(r["down_bps"]), M.fmt_rate(r["up_bps"]), M.fmt_bytes(u10 + d10), main, main_site,
                    risk)
            # Name it from the current online scan. A device SENDING traffic that isn't in the current scan is an
            # unknown device on the network - show that plainly (and flag it) rather than a bare "-" (Rakesh, 10 Dec).
            if d and d.get("name"):
                text = d["name"]
            elif d:
                text = ip                                  # online but un-named - show its IP, not a dash
            else:
                text = "unknown device %s (not in last scan)" % ip
                if not tag:
                    tag = ("warning",)                     # a talker not seen in the scan is worth a look
            if tv.exists(iid):
                # tv.item bypasses the Sr auto-number wrapper (only tv.insert has it), so set the data columns by
                # NAME here - never pass a raw values tuple to tv.item on an Sr table, or it overwrites the Sr
                # column and shifts everything left (Rakesh, 28 Nov: Sr/IP/Download headers misaligned).
                tv.item(iid, text=text, tags=tag)
                for col, val in zip(("ip", "down", "up", "ten", "app", "site", "risk"), vals):
                    tv.set(iid, col, val)
                tv.move(iid, "", pos)
            else:
                tv.insert("", pos, iid=iid, text=text, values=vals, tags=tag)
        for iid in tv.get_children():
            if iid not in keep:
                tv.delete(iid)
        self._app_cache = cache

    def _site_name(self, lan, remote, info, port, inbound):
        """The website a device talks to: its DNS name when known, else the server's reverse name / owner."""
        if inbound:
            return ""
        name = ""
        if self.usage:
            try:
                name, _ = self.usage.name_for(lan, remote)
            except Exception:
                name = ""
        site = US.site_of(name) if name else ""
        if not site and port in M.P2P_PORTS:
            site = "peer-to-peer (torrent)"
        if not site:
            ptr, org = (info or {}).get("ptr", ""), (info or {}).get("org", "")
            site = US.pretty_site(f"{ptr} {org}".strip()) if (ptr or org) else ""
        return site

    def _talker_open(self, _):
        sel = self.tt.selection()
        if not sel:
            return
        ip = self.tt.set(sel[0], "ip")            # by column name (robust to the Sr column)
        d = next((x for x in self.devices if x.get("ip") == ip), None)
        if d is None:
            d = {"ip": ip, "mac": "", "name": "", "category": core.CAT_UNK, "reason": "seen only in traffic data",
                 "ports": [], "vendor": "", "online": True, "names": {}, "notes": [], "ips": {ip}, "random": False}
        DeviceWindow(self, d)

    def _update_bw_column(self):
        if not self.mon or not self.mon.last_flow:
            return
        rates = self.mon.traffic.rates(120)
        for iid, d in self.row_dev.items():
            r = rates.get(d["ip"])
            if r and self.tv.exists(iid):
                self.tv.set(iid, "bw", f"\u2193 {M.fmt_rate(r['down_bps'])}  \u2191 {M.fmt_rate(r['up_bps'])}")

    # ---------------------------------------------------------------- scan
    def start_scan(self, auto=False):
        if getattr(self, "scanning", False):
            return
        if self.quick_running:  # the loop / conflict check finishes first (a few seconds)
            self.pending_scan = True
            self.var_status.set("Scan will start when the running check finishes...")
            return
        try:
            nets = core.parse_nets(self.var_net.get())
        except ValueError as e:
            messagebox.showerror(APP, "Enter one or more networks, separated by commas, like\n"
                                      "192.168.0.0/24, 192.168.1.0/24\n\n" + str(e))
            return
        net = ", ".join(map(str, nets))
        st = self._settings()
        if net != self.net:
            st["scan_nets"] = net  # remembered: the next start and the automatic scans use the same networks
        else:
            st.pop("scan_nets", None)
        self._save_settings()
        self.telemetry.note("scan_auto" if auto else "scan_manual")
        self.stop_ev.clear()
        self.scanning = True
        self._scan_is_auto = auto
        self.btn_scan.configure(state="disabled")
        self.btn_stop.configure(state="normal")
        opts = {"deep": self.var_deep.get(), "fast": self.var_fast.get(),
                "auto_ranges": self.var_allranges.get(),
                # find off-subnet wired devices by MAC (Layer-2 ARP) when offline OR when 'All IP ranges' is on,
                # so a camera on a factory-default subnet (e.g. 192.168.1.x) is found even in online mode
                "l2_discover": self._offline_mode() or self.var_allranges.get(),
                "router_snmp": self._settings().get("router_snmp") or None,
                "router_fetch": self._router_fetch if RO.from_settings(self._settings(), self.gw) else None}
        threading.Thread(target=self._worker, args=(net, opts), daemon=True).start()

    def _save_allranges(self):
        self._settings()["scan_all_ranges"] = bool(self.var_allranges.get())
        self._save_settings()

    def stop_scan(self):
        self.stop_ev.set()
        self.var_status.set("Stopping...")

    def _worker(self, net, opts):
        try:
            t0 = time.time()
            raw = core.scan(net, opts, lambda p, s: self.q.put(("prog", p, s)), self.stop_ev)
            raw["meta"]["duration"] = int(time.time() - t0)
            if not self.oui:
                self.oui = core.load_oui()
            devices = core.build_devices(raw, self.oui, self.db)
            # Keep ONE identity per physical device across name / IP / MAC-rotation changes, so a renamed PC or a
            # phone that randomized its MAC updates in place instead of showing up as a new or stale device
            # (Rakesh, 16 Dec). Adds d['stable_id'] (+ d['same_as_mac'] when a MAC rotated) and keeps db['identity'].
            try:
                import nd_identity as _ID
                _ID.resolve(devices, self.db)
                _ID.prune_identity(self.db)
            except Exception:  # noqa: BLE001
                pass
            issues, checks = core.analyse(raw, devices, self.db)
            before = set(self.db.get("devices") or {})
            raw["meta"]["new_macs"] = [d["mac"] for d in devices if d.get("online") and d.get("mac")
                                       and d["mac"] not in before] if before else []
            # the other half of "new since last scan": devices that answered last time and don't now - taken
            # before update_db overwrites last_online_macs with this scan's own set.
            was_online = set(self.db.get("last_online_macs") or [])
            now_online = {d["mac"] for d in devices if d.get("online") and d.get("mac")}
            raw["meta"]["missing_macs"] = sorted(was_online - now_online) if was_online else []
            core.update_db(self.db, raw, devices)
            # An IP that just changed hands to a new device: drop the old owner's cached usage/rate now, so the
            # new device's data is immediate and correct, not inherited (Rakesh, 20 Nov).
            flipped = self.db.pop("ip_flipped", None)
            if flipped and getattr(self, "mon", None) and getattr(self.mon, "traffic", None):
                for ip in flipped:
                    self.mon.traffic.forget_ip(ip)
            self.q.put(("done", raw, devices, issues, checks))
        except core.Stopped:
            self.q.put(("stopped",))
        except Exception as e:
            import traceback
            self.q.put(("error", f"{e}\n\n{traceback.format_exc()[-1500:]}"))

    def _poll(self):
        # Drain at most POLL_BUDGET messages per tick so a burst (event storm, many job results) can never
        # freeze the window - the UI gets to repaint between batches. If more are waiting, come back in 10ms
        # instead of the usual 100ms so nothing lags (Rakesh, 24 Nov: PC app stops responding many times a day).
        processed = 0
        more = False
        try:
            while True:
                if processed >= self.POLL_BUDGET:
                    more = True
                    break
                msg = self.q.get_nowait()
                processed += 1
                k = msg[0]
                if k == "call":  # a background job's result, run here in the window's thread
                    try:
                        msg[1]()
                    except Exception as _e:  # noqa: BLE001 - one bad callback must never kill the poll loop
                        try:
                            self._log_event("warning", "A background result could not be shown: %s" % _e, "App")
                        except Exception:  # noqa: BLE001
                            pass
                elif k == "prog":
                    self.pb["value"] = msg[1]
                    self.var_status.set(msg[2])
                elif k == "status":
                    self.var_status.set(msg[1])
                elif k == "threat":
                    self.var_threat.set("Threat lists: " + self.threat.status)
                elif k == "scapy":
                    self.var_deep.set(bool(msg[1]))
                elif k == "upd":
                    self._on_update_info(*msg[1:])
                elif k in ("upd_prog", "upd_err", "upd_ready"):
                    self._on_update_msg(msg)
                elif k == "netdetect":
                    self._apply_netdetect(msg[1])
                elif k == "remote_scan":
                    self.start_scan()
                elif k == "self_heal_now":
                    try:
                        self._self_heal_pass()
                    except Exception:  # noqa: BLE001
                        pass
                elif k == "done":
                    self.raw, self.devices, self.issues, self.checks = msg[1:]
                    self._finish()
                elif k == "stopped":
                    self._reset("Scan stopped.")
                elif k == "error":
                    self._reset("Scan failed.")
                    self.last_scan_t = time.time()  # the automatic scan tries again after the normal interval
                    self._health_log("Full scan", "warning", "scan failed: " + msg[1].splitlines()[0][:200])
                    if not getattr(self, "_scan_is_auto", False):  # unattended runs never block on a dialog
                        messagebox.showerror(APP, msg[1])
                    if self.pending_scan:
                        self.pending_scan = False
                elif k == "watch":
                    self._on_watch(*msg[1:])
                elif k == "pc_report":
                    self._apply_report(*msg[1:])
                elif k == "quick_done":
                    self._on_quick(*msg[1:])
                elif k == "quick_err":
                    self.quick_running = False
                    self.quick_summary = "check failed"
                    self._health_log("Loop / conflict check", "warning", "check failed: " + msg[1][:200])
                    self._auto_label()
        except queue.Empty:
            pass
        self.after(10 if more else 100, self._poll)

    def _reset(self, text):
        self.scanning = False
        self.btn_scan.configure(state="normal")
        self.btn_stop.configure(state="disabled")
        self.pb["value"] = 0
        self.var_status.set(text)

    def _finish(self):
        m = self.raw["meta"]
        self._reset(f"Scan finished in {m['duration']} s at {m['finished']}.")
        tm = m.get("timing") or {}
        if tm:   # where the time went (Health log): the first place to look when a scan feels slow
            self._health_log("Full scan", "info", f"Scan took {m['duration']} s: finding devices {tm.get('find')} s, "
                             f"identifying + tests {tm.get('identify_and_tests')} s.")
        self.pb["value"] = 100
        self.last_scan_t = time.time()
        self._feed_monitor()
        T.apply_tags(self.devices, self.db, self.mon.neighbors_copy() if self.mon else {})
        self._usage_devices()
        self.issues = self.issues + T.binding_issues(self.devices, self.db) + T.report_issues(self.db) + T.mac_health_issues(self.devices, T.tags_of(self.db))
        self.issues = self.issues + self._ip_watch() + self._foreign_lan_issue()
        self._new_devices(self.raw["meta"].get("new_macs") or [])
        self._missing_devices(self.raw["meta"].get("missing_macs") or [])
        try:
            self._auto_sweep()
        except Exception:
            pass
        conflict_ips = set()
        for i in self.issues:
            mm = re.match(r"IP conflict on (\S+)", i["title"])
            if mm:
                conflict_ips.add(mm.group(1))
        for d in self.devices:
            d["conflict"] = d["ip"] in conflict_ips
        self.var_sum.set(self._summary_text())
        self.fill_devices()
        self.fill_problems()
        self.fill_checks()
        if self.mon:
            self.mon.self_mac = self.raw.get("self_mac")
        self.arpblock.self_mac = self.raw.get("self_mac") or self.arpblock.self_mac
        self.arpblock.gw_ip = self.gw or self.arpblock.gw_ip
        self._evaluate("Full scan", self.issues, dhcp_tested=True)
        self._auto_label()
        self._tab_changed()
        # when this scan's device list was counted - lets the top bar's live refresh (in _tick) show a correct
        # "Last scan (time)" while keeping the count in step with the Home card (Rakesh, 17 Dec count mismatch).
        self.snapshot_t = time.time()
        self._snapshot_save()

    def _summary_text(self):
        """The one-line count under the progress bar (devices online, problems, how many of each kind)."""
        on = sum(1 for d in self.devices if d["online"])
        c = Counter(i["sev"] for i in self.issues)
        cats = Counter(d["category"] for d in self.devices if d["online"])
        nvr = sum(1 for d in self.devices if d["online"] and core.cctv_role(d) == "nvr")
        parts = []
        for k, v in sorted(cats.items(), key=lambda x: core.CAT_ORDER.index(x[0])):
            short = k.split(" (")[0].split(" /")[0]
            if k == core.CAT_CAM and nvr:
                if v - nvr:
                    parts.append(f"{short}: {v - nvr}")
                parts.append(f"DVR / NVR: {nvr}")
            else:
                parts.append(f"{short}: {v}")
        return (f"{on} devices online   |   {c['critical']} critical   {c['warning']} warnings   "
                f"{c['info']} notes   |   " + "  ".join(parts))

    # ---------------------------------------------------------------- last scan kept across restarts
    def _snapshot_path(self):
        return os.path.join(core.DATA_DIR, "last_scan.json")

    def _snapshot_save(self):
        """After every finished scan: keep the result so the lists are full the moment the app opens again
        (they were empty after every restart / update until the first scan finished)."""
        try:
            m = self.raw["meta"]
            text = nd_snapshot.dumps(self.devices, self.issues, self.checks,
                                     {"finished": m.get("finished"), "duration": m.get("duration"),
                                      "subnet": self.var_net.get().strip()})
        except Exception:  # noqa: BLE001
            return
        threading.Thread(target=nd_snapshot.write, args=(self._snapshot_path(), text), daemon=True).start()

    def _snapshot_restore(self):
        """At start: show the last scan's devices, problems and checks, labelled with their time. The scan that
        starts by itself a moment later replaces them. Nothing is evaluated or alerted from this old picture."""
        if self.devices or self.raw:
            return False                         # a scan already delivered live results
        snap = nd_snapshot.load(self._snapshot_path())
        if not snap or not snap["devices"]:
            return False
        was, now = (snap["meta"].get("subnet") or "").strip(), self.var_net.get().strip()
        if was and now and was != now:
            return False                         # a different network than the one saved (laptop moved office)
        self.devices, self.issues, self.checks = snap["devices"], snap["issues"], snap["checks"]
        self.snapshot_t = snap["saved"]
        try:
            T.apply_tags(self.devices, self.db, {})      # names / departments edited since then
        except Exception:  # noqa: BLE001
            pass
        when = time.strftime("%d-%b %H:%M", time.localtime(snap["saved"]))
        self.var_sum.set(f"Last scan ({when}):  " + self._summary_text())
        if not getattr(self, "scanning", False):
            self.var_status.set(f"Showing the last scan from {nd_snapshot.age_text(snap['saved'])} - updating now.")
        self.fill_devices()
        self.fill_problems()
        self.fill_checks()
        self._tab_changed()
        return True

    # ---------------------------------------------------------------- tables
    def fill_devices(self):
        tv = self.tv
        # Which devices are recorders is read fresh from the saved channel maps before every draw, so a recorder
        # read (or a new seed) splits the list into "DVR / NVR recorders" and "CCTV cameras" straight away.
        try:
            core.set_recorders_from_db(self.db, self.devices)
        except Exception:  # noqa: BLE001
            pass
        tv.delete(*tv.get_children())
        qy = self.var_q.get().strip().lower()
        bad = {}
        for i in self.issues:
            if i["sev"] in ("critical", "warning"):
                for it in i["items"]:
                    for ip in re.findall(r"\d+\.\d+\.\d+\.\d+", it):
                        bad.setdefault(ip, i["sev"])
        rates = self.mon.traffic.rates(120) if self.mon and self.mon.last_flow else {}
        new_macs = set((self.raw or {}).get("meta", {}).get("new_macs") or [])
        self.row_dev = {}
        with core.DB_LOCK:
            sweep_status = dict(self.db.get("sweep_status") or {})
        unchecked = T.unchecked_macs(self.devices, sweep_status, core.CAT_CAM)
        flat = self.var_flat.get()
        fargs = (qy, "" if self.var_fdept.get() == "All" else self.var_fdept.get(),
                 "" if self.var_floc.get() == "All" else self.var_floc.get(), self.var_fshow.get())
        if flat:      # every device in one list, in IP order (click any column title for another order)
            groups = [(None, sorted(T.filter_devices(list(self.devices), *fargs),
                                    key=lambda d: core.ip_key(d.get("ip") or "0.0.0.0")))]
        else:
            # Group by the DISPLAY group, not the raw category, so DVR/NVR recorders are one group and cameras
            # another, switches/APs their own, etc. (Rakesh, 2 Dec). display_group() is the shared rule.
            by_group = {}
            for d in T.filter_devices(list(self.devices), *fargs):
                by_group.setdefault(core.display_group(d), []).append(d)
            groups = [(g, by_group.get(g, [])) for g in core.GROUP_ORDER]
        for c, ds in groups:
            if self.var_sort_bw.get():
                # rank by LIVE rate only; an offline device has no live rate (its IP's traffic may now be another
                # device's), so it sorts to the bottom instead of above real talkers on stale numbers
                ds.sort(key=lambda d: -(sum((rates.get(d["ip"]) or {}).get(k, 0) for k in ("down_bps", "up_bps"))
                                        if d["online"] else 0))
            if not ds:
                continue
            n_recent = sum(1 for d in ds if d.get("recent") and d["online"])
            n_unchk = sum(1 for d in ds if d.get("mac") in unchecked and not d.get("recent"))
            if flat:
                parent = ""
            else:
                # count first and short, so it is never cut off by the column width
                parent = tv.insert("", "end", open=True, tags=("cat",), text=f"{c}  ({len(ds)})" + (
                    f"  -  {n_recent} new" if n_recent else "") + (f"  -  {n_unchk} unchecked" if n_unchk else ""))
            if not self.var_sort_bw.get() and not flat:
                # Within a group: online devices first (offline sink to the bottom so the two don't mix), and in
                # the CCTV group the recorders (DVR/NVR) sort ABOVE the plain cameras instead of being scattered
                # among them (Rakesh, 27 Nov). Stable sort keeps IP order inside each band.
                ds.sort(key=lambda d: (
                    0 if d["online"] else 1,
                    core.ip_key(d.get("ip") or "0.0.0.0")))
            if (n_recent or n_unchk) and not self.var_sort_bw.get() and not flat:
                # new / unchecked devices float to the very top of the group (keeps the online/recorder order below)
                ds.sort(key=lambda d: not ((d.get("recent") and d["online"]) or d.get("mac") in unchecked))
            for d in ds:
                svc = ", ".join(core.PORTS.get(p, str(p)) for p in d["ports"])
                up = d.get("upnp") or {}
                if up.get("modelName"):
                    svc = (svc + "; " if svc else "") + "UPnP: " + up["modelName"]
                elif d["http"] and (d["http"].get("title") or d["http"].get("server")):
                    svc = (svc + "; " if svc else "") + "web: " + (d["http"].get("title") or d["http"].get("server"))
                typ, _ = M.ip_type(d, self.mon, self.db, self.raw) if d["online"] else ("", "")
                typ = "Not known yet" if typ == "Unknown" else typ
                # "Bandwidth now" is a LIVE rate - only meaningful for a device that is online right now. An
                # offline device shows nothing (its old rate, or traffic from whatever took over its IP, must not
                # be shown as if it were live - Rakesh, 20 Nov: offline devices showed kbps "now").
                r = rates.get(d["ip"]) if d["online"] else None
                if r:
                    bw = f"\u2193 {M.fmt_rate(r['down_bps'])}  \u2191 {M.fmt_rate(r['up_bps'])}"
                elif d["online"]:
                    sr = (getattr(self, "_snmp_bw_cache", None) or {}).get(d.get("mac")) \
                        if time.time() - getattr(self, "_snmp_bw_cache_t", 0) < 90 else None
                    bw = (f"\u2193 {M.fmt_rate(sr['down_bps'])}  \u2191 {M.fmt_rate(sr['up_bps'])}  (switch)"
                          if sr else "")
                else:
                    bw = ""
                recent = d.get("recent") if d["online"] else ""
                tag = ("off" if not d["online"] else bad.get(d["ip"], "")
                       or ("new" if (d.get("mac") in new_macs or recent) else ""))
                # keep the NAME clean and fully visible - a short "(new)" mark only; full note goes to Notes
                show_new = bool(recent) or tag == "new"
                name = (d["name"] or "-") + ("  (new)" if show_new else "")
                notes = list(d["notes"])
                if recent:
                    notes.insert(0, recent)            # full "new since .." / "was under '..' until .." lives here
                if not tag and d.get("mac") in unchecked:
                    tag = "unchecked"
                    notes.append("not read by the Login sweep yet")
                iid = tv.insert(parent, "end", text=name, tags=(tag,) if tag else (),
                                values=(d["status"], d.get("dept", ""),
                                        ", ".join(sorted(d["ips"], key=core.ip_key)), typ,
                                        d["mac"] or "-",
                                        d["vendor"], bw, svc, d["reason"], "; ".join(notes)))
                self.row_dev[iid] = d
        tree_resort(tv)        # a column the user sorted by (IP, name...) stays sorted after every redraw
        for k in getattr(self, "_cat", {}):   # keep the Cameras / Computers pages in sync with each scan
            self._fill_category(k)
        try:
            self._refresh_guests()            # the auto guest list fills itself on every scan (Rakesh, 10 Dec)
        except Exception:  # noqa: BLE001
            pass

    def fill_problems(self):
        tv = self.tp
        tv.delete(*tv.get_children())
        self.row_issue = {}
        ignored = set(self._settings().get("ignored_problems") or [])
        shown = [i for i in self.issues if core.problem_key(i["title"]) not in ignored]
        nhidden = len(self.issues) - len(shown)
        if not shown:
            tv.insert("", "end", text="No problems found by the scan"
                      + (f"  ({nhidden} marked as known, hidden)" if nhidden else ""), tags=("pass",))
        for i in shown:
            iid = tv.insert("", "end", text=i["title"], values=(i["sev"].upper(), len(i["items"]) or ""), tags=(i["sev"],))
            self.row_issue[iid] = i
        if nhidden and shown:
            tv.insert("", "end", text=f"({nhidden} problem(s) marked as known are hidden - 'Show / restore ignored')",
                      tags=("pass",))
        kids = tv.get_children()
        if kids:
            tv.selection_set(kids[0])

    def _ignore_problem(self):
        """Mark the selected problem as known so it stops showing and alerting - permanently, across scans. Stored
        by a count-independent key, so '4 devices...' and '6 devices...' of the same problem both stay hidden."""
        from tkinter import messagebox
        sel = self.tp.selection()
        i = self.row_issue.get(sel[0]) if sel else None
        if not i:
            messagebox.showinfo(APP, "Select a problem in the list first.")
            return
        if not messagebox.askyesno(APP, f"Mark this as known and stop showing it?\n\n\"{i['title']}\"\n\nYou can bring "
                                        f"it back any time with 'Show / restore ignored'."):
            return
        s = self._settings()
        lst = s.setdefault("ignored_problems", [])
        k = core.problem_key(i["title"])
        if k not in lst:
            lst.append(k)
        self._save_settings()
        self.fill_problems()

    def _show_ignored_problems(self):
        import tkinter as tk
        from tkinter import ttk
        s = self._settings()
        lst = list(s.get("ignored_problems") or [])
        if not lst:
            from tkinter import messagebox
            messagebox.showinfo(APP, "Nothing is marked as known - all problems are shown.")
            return
        w = tk.Toplevel(self)
        w.title("Problems marked as known")
        w.geometry("560x420")
        ttk.Label(w, text="These problems are hidden. Untick one and Save to show it again.",
                  ).pack(anchor="w", padx=10, pady=8)
        vars_ = {}
        # map each stored key back to the latest matching problem title for a friendly label
        titles = {core.problem_key(i["title"]): i["title"] for i in self.issues}
        for k in lst:
            v = tk.BooleanVar(value=True)
            vars_[k] = v
            ttk.Checkbutton(w, text=titles.get(k, k), variable=v).pack(anchor="w", padx=14)

        def save():
            s["ignored_problems"] = [k for k, v in vars_.items() if v.get()]
            self._save_settings()
            self.fill_problems()
            w.destroy()
        ttk.Button(w, text="Save", command=save).pack(pady=10)

    def _show_issue(self, _=None):
        sel = self.tp.selection()
        i = self.row_issue.get(sel[0]) if sel else None
        t = self.txt
        t.configure(state="normal")
        t.delete("1.0", "end")
        if i:
            t.insert("end", i["title"] + "\n", "h1")
            t.insert("end", "\n" + i["detail"] + "\n\n")
            t.insert("end", "How to fix: " + i["fix"] + "\n\n", "ok")
            for it in i["items"]:
                t.insert("end", "  - " + it + "\n", "mono")
        t.configure(state="disabled")

    def fill_checks(self):
        tv = self.tc
        tv.delete(*tv.get_children())
        lab = {"pass": "PASS", "fail": "FAIL", "warn": "CHECK", "skip": "SKIPPED"}
        for n, s, d in self.checks:
            tv.insert("", "end", text=n, values=(lab[s], d), tags=(s,))

    # ---------------------------------------------------------------- RCA
    def run_rca(self):
        """Root cause: the network problem patterns PLUS the fleet's top sites and heaviest usage, so this one page
        answers 'what's wrong AND what are people doing' (Rakesh, 14 Dec: root cause should show full sites + usage
        history). Wrapped so a failure writes a message instead of leaving the page blank."""
        t = getattr(self, "trca", None)
        if t is None:
            return
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", f"Root cause analysis - {time.strftime('%d-%b-%Y %H:%M')}\n", "h1")
        try:
            finds, missing = M.rca_network(self.mon, self.devices, self.issues, self.db)
            self.rca_cache = (finds, missing)
            if not self.raw:
                t.insert("end", "Tip: run a Scan too, so devices have names in the findings.\n", "mute")
            if not finds:
                t.insert("end", "\nNo network problem pattern found in the data collected so far.\n", "ok")
            for n, f in enumerate(finds, 1):
                t.insert("end", f"\n{n}. {f['title']}\n", "h")
                t.insert("end", f"   Confidence: {f['conf']}\n", "crit" if f["conf"] == "High" else "warn")
                t.insert("end", "   Evidence:\n", "mute")
                for e in f["evidence"]:
                    t.insert("end", f"     - {e}\n", "mono")
                t.insert("end", "   What to do:\n", "mute")
                for a in f["actions"]:
                    t.insert("end", f"     > {a}\n", "ok")
            if missing:
                t.insert("end", "\nTo make this analysis more complete\n", "h")
                for m in missing:
                    t.insert("end", f"  - {m}\n", "warn")
        except Exception as e:  # noqa: BLE001
            t.insert("end", "\nCould not complete the network pattern analysis: %s\n" % e, "warn")
        # ---- Top sites & heaviest usage across the fleet (from the agents' usage history) ----
        try:
            self._rca_usage_section(t)
        except Exception as e:  # noqa: BLE001
            t.insert("end", "\nUsage history could not be read: %s\n" % e, "mute")
        t.configure(state="disabled")

    def _rca_usage_section(self, t):
        """Append a fleet-wide 'top sites + heaviest PCs' section to the Root cause page from the agents' usage
        history (the same data the Usage tab shows), so Root cause carries the full picture (Rakesh, 14 Dec)."""
        folder = EP.reports_dir(self._settings().get("endpoint_dir") or "")
        usage = EP.read_usage(folder, days=14) or []
        if not usage:
            t.insert("end", "\nTop sites & usage\n", "h")
            t.insert("end", "  No usage history yet - it builds as the agents report (needs website-name learning "
                            "on for site names). See the Internet & Usage tab.\n", "mute")
            return
        from collections import Counter
        sites = Counter()
        heaviest = []
        for d in usage:
            pc = d.get("pc") or d.get("user") or "?"
            visits = 0
            for h in (d.get("history") or []):
                dom = h.get("domain") or h.get("url") or ""
                v = int(h.get("visits") or 1)
                if dom:
                    sites[dom] += v
                visits += v
            if visits:
                heaviest.append((pc, visits))
        t.insert("end", "\nTop sites across the office (last 14 days)\n", "h")
        if sites:
            for dom, v in sites.most_common(15):
                t.insert("end", "   %-34s %d visits\n" % (dom[:34], v), "mono")
        else:
            # Say WHY it's empty and the one thing to turn on, instead of a dead end (Rakesh, 14 Dec: fix issues that
            # make things hard for everyone). Browsing history needs the agent's history collection, which arrives
            # with usage; website NAMES need the website firewall (DNS) on for exact per-site names.
            t.insert("end", "   No browsing history on the IT PC yet. It is collected by each PC's agent and arrives "
                            "with its usage data; for exact site names, turn on the website firewall in Setup > "
                            "Website names & filtering. The live heaviest users are still shown below.\n", "mute")
        heaviest.sort(key=lambda x: -x[1])
        if heaviest:
            t.insert("end", "\nBusiest PCs by browsing (last 14 days)\n", "h")
            for pc, v in heaviest[:10]:
                t.insert("end", "   %-22s %d visits\n" % (pc[:22], v), "mono")
        t.insert("end", "\n(Full per-person apps, sites and productivity are in the Internet & Usage tab.)\n", "mute")

    def _fix_summary_data(self, now=None):
        """Gather the fixer+pattern summary from the shared folder's health history and the app's fix history.
        Reads 14 days of health CSVs across every PC, so it is cached for 30s - the phone polls far more often
        than this data changes, and an uncached read on every snapshot made each phone poll slow (Rakesh, 10 Dec:
        'not connecting properly')."""
        c = getattr(self, "_fixsum_cache", None)
        if c and time.time() - c[0] < 30:
            return c[1]
        rows = []
        try:
            folder = EP.reports_dir(self._settings().get("endpoint_dir") or "")
            rows = EP.read_health(folder, since_days=14, now=now)
        except Exception:  # noqa: BLE001
            rows = []
        out = EP.fixer_summary(rows, self._fix_history(), self._fix_stats(), now=now)
        self._fixsum_cache = (time.time(), out)
        return out

    def run_fix_summary(self):
        """Root cause -> what the auto-fixer solved, what's still open, which alerts are mass false-alarms, and the
        appearance pattern of every signal across all PCs (Rakesh, 10 Dec)."""
        d = self._fix_summary_data()
        t = self.trca
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", f"Fixer summary & appearance patterns - {time.strftime('%d-%b-%Y %H:%M')}\n", "h1")
        t.insert("end", f"Across {d['total_pcs']} PCs:  {d['total_signals']} distinct signals   "
                        f"| fixer auto-solved {d['solved']}   | {d['open']} need a look   "
                        f"| {d['false']} look like false alarms\n\n", "mute")

        if d["false"]:
            t.insert("end", "Likely FALSE alarms (same signal on many PCs at once - not real breaches)\n", "h")
            for s in d["signals"]:
                if s["verdict"] != "likely_false":
                    continue
                t.insert("end", f"  - {s['kind']}: {s['item']}  ", "mono")
                t.insert("end", f"on {s['pc_count']} PCs, {s['count']}x, {s['first']} -> {s['last']}"
                                f"{'  (burst: '+str(s['burst'])+' PCs in one minute)' if s['burst']>1 else ''}\n", "mute")
            t.insert("end", "\n")

        genuine = [s for s in d["signals"] if s["verdict"] != "likely_false"]
        if genuine:
            t.insert("end", "Needs attention (real or unconfirmed)\n", "h")
            for s in genuine:
                tag = "crit" if s["verdict"] == "genuine" else "warn"
                t.insert("end", f"  {'[REAL] ' if s['verdict']=='genuine' else '[CHECK] '}", tag)
                t.insert("end", f"{s['kind']}: {s['item']}  ", "mono")
                t.insert("end", f"on {s['pc_count']} PC(s), {s['count']}x, {s['first']} -> {s['last']}\n", "mute")
                # the upgraded pattern engine's read: when it tends to fire, whether it is getting worse, and how
                # sure the app is of this verdict (Rakesh, 11 Dec: find better patterns and logic).
                extra = f"       pattern: {s.get('when_pattern','')}, {s.get('trend','steady')}; " \
                        f"confidence {s.get('confidence',0)}%"
                if s.get("when_pattern") == "after hours / night":
                    extra += "  (fires when staff are gone - worth a close look)"
                t.insert("end", extra + "\n", "mute")
                if s["pc_count"] <= 6 and s["pcs"]:
                    t.insert("end", f"       PCs: {', '.join(s['pcs'])}\n", "mute")
            t.insert("end", "\n")

        if d["fixer"]:
            t.insert("end", "Auto-fixer track record (what it has learned)\n", "h")
            for r in d["fixer"]:
                t.insert("end", f"  - {r['kind']}: tried {r['tries']}, solved {r['ok']}, undone {r['undone']}, "
                                f"confidence {r['confidence']}%\n", "mono")
            t.insert("end", "\n")
        if d["fixer_recent"]:
            t.insert("end", "Recent auto-fixes\n", "h")
            for r in d["fixer_recent"]:
                t.insert("end", f"  - {r['at']}  {r['kind']}: {r['title']}  [{r['status']}]\n", "mono")
        if not d["signals"] and not d["fixer_recent"]:
            t.insert("end", "\nNothing collected yet. The agents report through the day (PCs are off at night).\n", "ok")
        t.configure(state="disabled")

    def _rca_fullscreen(self):
        """Open the current Root cause / fixer text in a full-screen window so Rakesh can read the whole list at
        once (Rakesh, 10 Dec: everything in a single full screen)."""
        import tkinter as tk
        w = tk.Toplevel(self)
        w.title("Root cause - full screen")
        try:
            w.state("zoomed")
        except tk.TclError:
            w.attributes("-fullscreen", True)
        w.bind("<Escape>", lambda _e: w.destroy())
        bar = ttk.Frame(w, padding=6)
        bar.pack(fill="x")
        ttk.Button(bar, text="Run root cause", command=lambda: (self.run_rca(), _copy())).pack(side="left")
        ttk.Button(bar, text="Fixer summary & patterns", command=lambda: (self.run_fix_summary(), _copy())).pack(side="left", padx=6)
        ttk.Button(bar, text="Close (Esc)", command=w.destroy).pack(side="right")
        big = text_box(w)

        def _copy():
            big.configure(state="normal")
            big.delete("1.0", "end")
            big.insert("end", self.trca.get("1.0", "end"))
            big.configure(state="disabled")
        _copy()

    # ---------------------------------------------------------------- device actions
    def _sel(self, _=None):
        sel = [self.row_dev[i] for i in self.tv.selection() if i in self.row_dev]
        d = sel[0] if sel else None
        if d:
            self.selected_device = d
        self.var_sel.set((f"{len(sel)} devices selected" if len(sel) > 1 else f"{d['name'] or '-'}  {d['ip']}")
                         if d else "Select a device:")

    def _menu(self, ev):
        iid = self.tv.identify_row(ev.y)
        if iid not in self.row_dev:
            return
        if iid not in self.tv.selection():
            self.tv.selection_set(iid)
        m = tk.Menu(self, tearoff=0)
        for lab, k in (("Analyse (root cause)", "analyse"), ("Ping (live graph)", "ping"), ("Open in browser", "web"),
                       ("Traceroute", "trace"), (None, None), ("Tag (name, department, where connected)...", "label"),
                       ("Show on network map", "map"), ("Commands for this device", "cmds"),
                       ("Port scan", "ports"), ("Website / server check", "webcheck"),
                       ("Watch: alert if it stops answering", "watch"),
                       ("Open shared folders", "share"), ("Remote Desktop", "rdp"), ("Wake on LAN", "wol"),
                       ("Forgot password? Official reset guide", "pwreset"),
                       (None, None), ("Block internet (keep local network)", "block"), ("Unblock", "unblock"),
                       (None, None), ("Copy IP", "cip"), ("Copy MAC", "cmac"), ("Copy all details", "call")):
            if lab is None:
                m.add_separator()
            else:
                m.add_command(label=lab, command=lambda k=k: self.act(k))
        m.tk_popup(ev.x_root, ev.y_root)

    def open_web(self, d):
        port = (d.get("http") or {}).get("port")
        if not port:
            for p in (80, 443, 8080, 8000, 8443):
                if p in d.get("ports", []):
                    port = p
                    break
        port = port or 80
        webbrowser.open(("https" if port in (443, 8443) else "http") + f"://{d['ip']}" +
                        ("" if port in (80, 443) else f":{port}"))

    # ------------------------------------------------------------------ website filter / name learning (persistent)
    def dns_filter_start(self, announce=False):
        """Starts the website filter as a permanent background service (survives app restarts, unlike the
        Tools tab's manual 'Start firewall' which stops when that page closes) - this is also how Network Doctor
        learns real website/app names (Analyse a device, Usage tab) instead of only the generic address owner
        ('Akamai CDN', 'Google services'): every look-up it answers feeds nd_usage.UsageStore.dns_seen()."""
        if self.dnsfilter:
            return True
        try:
            fw = nd_toolstab.build_dns_filter().start()
        except OSError as e:
            self.dnsfilter = None
            if announce:
                messagebox.showerror(APP, f"Could not start the website filter on port 53 ({e}).\n\nAnother DNS "
                                          "service runs on this PC (Internet Connection Sharing, a VPN, Docker...), "
                                          "or Network Doctor needs administrator rights.")
            return False
        if self.usage:
            fw.on_answer = self.usage.dns_seen
        self.dnsfilter = fw
        # Let the office reach this DNS server through Windows Firewall (UDP+TCP 53, local subnet only). A blocked
        # question is not refused, it is silently dropped - every PC then waits a second per new name before its
        # backup DNS (14 Dec "dns is making internet slow for all"). The rule is removed when the filter stops.
        threading.Thread(target=self._dns_firewall_rule, args=(True,), daemon=True).start()
        self._verify_internet_or_revert()   # if this PC can't resolve after starting the filter, self-heal
        return True

    def _dns_firewall_rule(self, on):
        import nd_dnsfilter as DNSF   # (DF is nd_defense here)
        try:
            done = DNSF.open_firewall() if on else DNSF.close_firewall()
        except Exception:  # noqa: BLE001
            done = False
        if done:
            self.q.put(("call", lambda: self._log_event(
                "info", ("Allowed the office to reach this PC's DNS server in Windows Firewall (rule '%s', UDP/TCP "
                         "53, local network only)." if on else
                         "Removed the Windows Firewall rule '%s' (website filter stopped).") % DNSF.FW_RULE, "DNS")))

    def dns_filter_stop(self):
        if self.dnsfilter:
            self.dnsfilter.stop()
            self.dnsfilter = None
            threading.Thread(target=self._dns_firewall_rule, args=(False,), daemon=True).start()
        # Safety net (Rakesh, 9 Dec): if we had pointed the router's DHCP DNS at THIS PC, we must point it back at
        # the router now - otherwise every PC (and this one) keeps asking a resolver that is no longer running and
        # loses all name resolution ("DNS request timed out, Server 192.168.0.20"). Restoring DHCP DNS to the
        # router is the correct, working default. Runs off the UI thread; best-effort.
        if getattr(self, "_dns_pointed", False):
            self._dns_pointed = False
            import threading
            threading.Thread(target=self._restore_dhcp_dns, daemon=True).start()

    def _own_adapter_name(self):
        """The Windows name of the connected network adapter (for netsh). Falls back to 'Ethernet'."""
        try:
            out = subprocess.run(["netsh", "interface", "show", "interface"], capture_output=True, text=True,
                                 stdin=subprocess.DEVNULL, timeout=6,
                                 creationflags=0x08000000 if core.IS_WIN else 0).stdout or ""
            for line in out.splitlines():
                parts = line.split()
                # columns: Admin State | State | Type | Interface Name...
                if len(parts) >= 4 and parts[1].lower() == "connected" and parts[2].lower() == "dedicated":
                    return " ".join(parts[3:])
        except Exception:  # noqa: BLE001
            pass
        return "Ethernet"

    def _set_own_dns_public(self, primary="8.8.8.8", secondary="8.8.4.4"):
        """Point THIS PC's own adapter straight at the public resolvers, so the host never depends on its own
        (possibly stopped) name-service and can't be left with 'No internet' (Rakesh, 9 Dec). Best-effort; needs
        admin. Returns True if the commands ran."""
        if not core.IS_WIN:
            return False
        nic = self._own_adapter_name()
        kw = dict(capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=10, creationflags=0x08000000)
        try:
            subprocess.run(["netsh", "interface", "ip", "set", "dns", f"name={nic}", "static", primary], **kw)
            subprocess.run(["netsh", "interface", "ip", "add", "dns", f"name={nic}", secondary, "index=2"], **kw)
            subprocess.run(["ipconfig", "/flushdns"], **kw)
            return True
        except Exception:  # noqa: BLE001
            return False

    def _can_resolve(self, name="www.google.com", timeout=3.0):
        """Quick 'is DNS actually working on this PC' check - one lookup against the system resolver."""
        import socket as _s
        try:
            old = _s.getdefaulttimeout()
            _s.setdefaulttimeout(timeout)
            try:
                _s.gethostbyname(name)
                return True
            finally:
                _s.setdefaulttimeout(old)
        except Exception:  # noqa: BLE001
            return False

    def _verify_internet_or_revert(self):
        """Safety net after ANY change that could affect this PC's connectivity: if names no longer resolve,
        put this PC's DNS straight on the public resolvers so it is never left offline. Runs off the UI thread."""
        def work():
            import time as _t
            _t.sleep(2)                                   # let the change settle
            if self._can_resolve():
                return                                    # still online - nothing to do
            # Lost name resolution: fix THIS PC immediately (other PCs fall back to 8.8.8.8 on their own).
            self._set_own_dns_public()
            _t.sleep(2)
            ok = self._can_resolve()
            self.q.put(("call", lambda: self._log_event(
                "warning" if ok else "critical",
                ("This PC lost DNS after a network change - automatically set its DNS to 8.8.8.8 and it is "
                 "working again." if ok else
                 "This PC lost DNS after a network change and the automatic fix did not restore it - set the "
                 "adapter DNS to 8.8.8.8 by hand, or set IP/DNS back to Automatic (DHCP)."), "DNS")))
        import threading
        threading.Thread(target=work, daemon=True).start()

    def _pin_my_pc(self):
        """Pin THIS PC to 192.168.0.70 on the router (static DHCP lease by its MAC) and set office DHCP DNS to
        'this PC, 8.8.8.8'. Fixes the drift Rakesh saw (PC on .118) and the messy DNS list (.20/.70 before
        8.8.8.8). Runs off the UI thread; needs the router login saved in Setup."""
        from tkinter import messagebox
        if not messagebox.askyesno(APP,
                "Keep this PC on 192.168.0.70 and fix office DNS?\n\n"
                "- Reserves .70 for this PC on the router (by its network card), so it always gets .70.\n"
                "- Sets every PC's DNS to this PC first, then 8.8.8.8 - accurate names while this PC is on, and "
                "the office keeps working on 8.8.8.8 when it is off.\n\nThis needs the router login saved in Setup."):
            return
        self.var_mypc_info.set("working...")

        def work():
            import nd_routeros as RO
            msg, ok = "", False
            try:
                c = RO.from_settings(self._settings(), self.gw)
                if not c:
                    msg = "No router login saved. Add it in Setup (router user + password), then try again."
                else:
                    mac = core.local_mac(self.lip) or ""
                    with c:
                        r1 = c.reserve_ip(mac, "192.168.0.70", "Rakesh IT PC (reserved)") if mac else {"ok": False, "error": "could not read this PC's MAC"}
                        r2 = c.set_dhcp_dns("192.168.0.70", fallback="8.8.8.8")
                    # CRITICAL (Rakesh, 9 Dec, "No internet"): the office DNS now points every PC at THIS PC
                    # first - but THIS PC must NOT ask itself, because its own filter may not be running, which
                    # left it with no internet while every other PC (falling back to 8.8.8.8) was fine. So set
                    # this host's OWN adapter straight to the public resolvers. Other PCs still get .70 first.
                    self._set_own_dns_public()
                    if r1.get("ok"):
                        ok = True
                        msg = ("Done. This PC is reserved on .70 (it will get .70 after the next network "
                               "reconnect or reboot), office DNS is this PC then 8.8.8.8, and THIS PC now uses "
                               "8.8.8.8 directly so it never loses internet if its own name-service is off.")
                    else:
                        msg = "Could not reserve .70: %s" % (r1.get("error") or "unknown")
                    if r2.get("error"):
                        msg += " (DNS: %s)" % r2["error"]
            except Exception as e:  # noqa: BLE001
                msg = "Could not apply: %s" % e

            def done():
                self.var_mypc_info.set("done" if ok else "needs attention")
                messagebox.showinfo(APP, msg)
                if ok:
                    self._log_event("info", "Reserved .70 for this PC and set office DNS to .70,8.8.8.8.", "DNS")
                    self._rebaseline_config_async("pinned .70 + DNS")   # don't let this edit alert as 'config changed'
                self._verify_internet_or_revert()   # never leave this PC offline after the change
            self.q.put(("call", done))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _restore_dhcp_dns(self):
        """Point the router's DHCP DNS back at the router itself, so the network keeps resolving names after the
        app's DNS filter stops. Best-effort; never raises."""
        try:
            import nd_routeros as RO
            c = RO.from_settings(self._settings(), self.gw)
            if not c:
                return
            gw = self.gw or "192.168.0.1"
            with c:
                res = c.set_dhcp_dns(gw)
            if res.get("changed"):
                self._rebaseline_config_async("DNS restored to router")   # own edit, don't alert on it
                self.q.put(("call", lambda: self._log_event(
                    "info", "DNS filter stopped - pointed the router's DHCP DNS back at the router (%s) so the "
                            "network keeps resolving names." % gw, "DNS")))
        except Exception:  # noqa: BLE001
            return

    def dns_filter_toggle(self, on, announce=True):
        """Setup checkbox: 'on' persists across restarts via settings; starting can fail (port 53 busy / no admin
        rights), in which case the setting is NOT saved as on, so the app does not keep silently retrying forever."""
        if on:
            ok = self.dns_filter_start(announce=announce)
            self._settings()["dnsfilter_always_on"] = ok
        else:
            self.dns_filter_stop()
            self._settings()["dnsfilter_always_on"] = False
        self._save_settings()
        return self.dnsfilter is not None

    def trace(self, d):
        cmd = ["tracert", "-d", "-w", "700", "-h", "15", d["ip"]] if core.IS_WIN else ["traceroute", "-n", d["ip"]]
        CommandWindow(self, f"Traceroute {d['ip']}", cmd)

    def act(self, what):
        sel = self.tv.selection()
        d = self.row_dev.get(sel[0]) if sel else None
        if not d:
            messagebox.showinfo(APP, "Select a device in the list first.")
            return
        ip, mac = d["ip"], d["mac"]
        try:
            if what == "analyse":
                DeviceWindow(self, d)
            elif what == "ping":
                PingWindow(self, ip, d["name"])
            elif what == "web":
                self.open_web(d)
            elif what == "pwreset":
                import nd_pwreset as PR
                blob = " ".join(str(x) for x in (d.get("vendor", ""), d.get("name", ""),
                                                 (d.get("http") or {}).get("title", ""),
                                                 (d.get("http") or {}).get("server", ""), d.get("category", "")))
                messagebox.showinfo(APP, PR.guide_text(blob))
            elif what == "trace":
                self.trace(d)
            elif what == "label":
                many = [self.row_dev[i] for i in self.tv.selection() if i in self.row_dev and self.row_dev[i].get("mac")]
                if not many:
                    messagebox.showinfo(APP, "This device has no MAC address to remember it by.")
                    return
                nd_tabs.TagDialog(self, many)
            elif what == "map":
                self.selected_device = d
                self.map.selected = d.get("mac") or d.get("ip")
                self.show_tab("map")
            elif what == "cmds":
                self.selected_device = d
                self.show_tab("commands")
            elif what == "share" and core.IS_WIN:
                subprocess.Popen(["explorer", f"\\\\{ip}"])
            elif what == "share" and core.IS_MAC:
                subprocess.Popen(["open", f"smb://{ip}"])
            elif what == "rdp" and core.IS_WIN:
                subprocess.Popen(["mstsc", f"/v:{ip}"])
            elif what == "wol" and mac:
                pre = int(self.net.split("/")[1]) if "/" in self.net else 24
                _, sent = NT.wake_on_lan(mac, self.lip, pre, ip)
                self.var_status.set(f"Wake-on-LAN sent to {mac} ({len(sent)} packets)")
            elif what == "ports":
                self.selected_device = d
                self.show_tab("tools")
                self.tools.show("ports")
                self.tools.var_ptarget.set(ip)
            elif what == "webcheck":
                self.show_tab("tools")
                self.tools.show("web")
                port = (d.get("http") or {}).get("port") or 80
                self.tools.var_url.set(("https://" if port in (443, 8443) else "http://") + ip +
                                       ("" if port in (80, 443) else f":{port}"))
            elif what in ("block", "unblock"):
                if not mac:
                    messagebox.showinfo(APP, "This device has no MAC address yet - wait for the next scan.")
                    return
                on = what == "block"
                verb = "Block this device's internet access (it keeps the local network)?" if on else \
                      "Unblock this device?"
                if not messagebox.askyesno(APP, f"{verb}\n\n{d['name'] or ip}"):
                    return
                res = self._remote("block", {"mac": mac, "ip": ip, "on": on})
                self.var_status.set(res.get("message") or ("Blocked." if on else "Unblocked."))
                if not res.get("ok") and not res.get("job"):
                    messagebox.showerror(APP, res.get("message") or "Could not do this.")
            elif what == "watch" and mac:
                T.set_tag(self.db, mac, watch="1")
                core.save_db(self.db)
                self.watch_now()
                self.var_status.set(f"{d['name'] or ip} is now watched (Security > Critical devices).")
            elif what in ("cip", "cmac", "call"):
                txt = ip if what == "cip" else mac if what == "cmac" else \
                    f"{d['name']}\t{', '.join(sorted(d['ips'], key=core.ip_key))}\t{mac}\t{d['vendor']}\t{d['category']}"
                self.clipboard_clear()
                self.clipboard_append(txt or "")
                self.var_status.set("Copied.")
        except Exception as e:
            messagebox.showerror(APP, str(e))

    # ---------------------------------------------------------------- misc
    def copy_setup(self):
        self.clipboard_clear()
        self.clipboard_append(M.router_setup_commands(self.lip))
        self.var_status.set("Router commands copied - paste them in WinBox > New Terminal.")

    def _firewall_work(self):
        """The slow part of firewall(): several netsh calls + a PowerShell Get-NetFirewall query that can take
        a minute or more. Runs OFF the UI thread so the window stays responsive. Returns the removed-rule count."""
        name = "Network Doctor receivers"
        core.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"], 10)
        core.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in", "action=allow",
                  "protocol=UDP", f"localport={M.FLOW_PORT},{M.SYSLOG_PORT},5678,8788", "profile=any"], 10)
        tname = "Network Doctor LAN (phone link, PC reports, speed test)"
        core.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={tname}"], 10)
        core.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={tname}", "dir=in", "action=allow",
                  "protocol=TCP", f"localport=8787,{NT.LAN_PORT}",
                  "remoteip=10.0.0.0/8,172.16.0.0/12,192.168.0.0/16", "profile=any"], 10)
        # Clicking Cancel in Windows' "allow this app" prompt silently adds BLOCK rules for the exe. A block rule
        # wins over every allow rule, so the router log / NetFlow / phone link never arrive. Remove those.
        exe = sys.executable.replace("'", "''")
        removed = core.run(["powershell", "-NoProfile", "-NonInteractive", "-Command",
                            f"$r=Get-NetFirewallApplicationFilter -Program '{exe}' -ErrorAction SilentlyContinue | "
                            "Get-NetFirewallRule -ErrorAction SilentlyContinue | "
                            "Where-Object {$_.Direction -eq 'Inbound' -and $_.Action -eq 'Block'}; "
                            "$n=@($r).Count; if($n){$r | Remove-NetFirewallRule}; $n"], 60).strip()
        self._settings()["fw_ok"] = time.time()
        self._save_persist()
        return removed

    def _reset_dismissed_issues(self):
        """Bring back any recurring issues the user dismissed from the 'Send to Claude' banner (Rakesh, 15 Dec)
        AND any alert types permanently muted via 'Never show this type of alert again' (Rakesh, 24 Dec)."""
        from tkinter import messagebox
        st = self._settings()
        n = len(st.get("dismissed_issue_sigs") or [])
        mt = len(st.get("mute_titles") or [])
        if not n and not mt:
            messagebox.showinfo(APP, "Nothing is dismissed or permanently muted - nothing to reset.")
            return
        msg = ("Bring back %d dismissed issue(s) and %d permanently-muted alert type(s)?"
               % (n, mt))
        if messagebox.askyesno(APP, msg):
            st["dismissed_issue_sigs"] = []
            st["mute_titles"] = []
            self._save_settings()
            self.var_status.set("Cleared %d dismissed issue(s) and %d muted alert type(s)." % (n, mt))

    def firewall(self, quiet=False):
        if not core.IS_WIN:
            return
        if not core.is_admin():
            if not quiet:
                messagebox.showinfo(APP, "Restart as Administrator first (button at top right).")
            return
        if quiet:
            # Called from a startup background thread - already off the UI thread, so run it directly.
            try:
                self._firewall_work()
            except Exception:  # noqa: BLE001
                pass
            return

        def done(removed):
            extra = (f"\n\nAlso removed {removed} Windows rule(s) that were BLOCKING Network Doctor (created when "
                     "Windows asked to allow the app and Cancel was clicked)." if removed.isdigit() and int(removed) else "")
            self.var_status.set("Windows Firewall updated.")
            messagebox.showinfo(APP, f"Windows Firewall now allows the router feeds (UDP {M.FLOW_PORT}, {M.SYSLOG_PORT}) "
                                     f"and, from the office network only, the phone link / PC reports / LAN speed test "
                                     f"(TCP 8787, {NT.LAN_PORT})." + extra)
        # Run off the UI thread so the app stays usable (scroll, switch menus) while Windows works (Rakesh, 15 Dec).
        self._run_bg(self._firewall_work, done=done,
                     busy="Updating Windows Firewall... (you can keep using the app)")

    def forget_offline(self):
        off = [d["mac"] for d in self.devices if not d["online"] and d["mac"]]
        if not off:
            messagebox.showinfo(APP, "No offline devices in memory.")
            return
        if messagebox.askyesno(APP, f"Forget {len(off)} offline device(s)? Labels are kept."):
            for mac in off:
                self.db["devices"].pop(mac, None)
            core.save_db(self.db)
            self.devices = [d for d in self.devices if d["online"]]
            self.fill_devices()

    def _ask_path(self, ext, kind):
        if not self.raw:
            messagebox.showinfo(APP, "Run a scan first.")
            return None
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M")
        return filedialog.asksaveasfilename(initialdir=core.REPORT_DIR, initialfile=f"network_{kind}_{stamp}{ext}",
                                            defaultextension=ext, filetypes=[(ext.upper()[1:], "*" + ext)])

    def exp_html(self):
        p = self._ask_path(".html", "report")
        if not p:
            return
        core.export_html(p, self.raw, self.devices, self.issues, self.checks)
        finds, missing = M.rca_network(self.mon, self.devices, self.issues, self.db)
        e = lambda x: html.escape(str(x))
        sec = ["<h2>Root cause analysis</h2>"]
        for f in finds:
            sev = "critical" if f["conf"] == "High" else "warning"
            sec.append(f"<div class='i {sev}'><span class='s {sev}'>{e(f['conf'])}</span><b>{e(f['title'])}</b><ul>" +
                       "".join(f"<li>{e(x)}</li>" for x in f["evidence"]) + "</ul><p class=fix>" +
                       "<br>".join(e(a) for a in f["actions"]) + "</p></div>")
        if not finds:
            sec.append("<div class=i>No problem pattern found.</div>")
        if self.mon and self.mon.last_flow:
            sec.append("<h2>Top bandwidth users (last 10 min)</h2><div class=c><table><tr><th>IP</th><th>Download</th>"
                       "<th>Upload</th></tr>")
            r = self.mon.traffic.rates(600)
            for ip, v in sorted(r.items(), key=lambda x: -(x[1]["down_bps"] + x[1]["up_bps"]))[:15]:
                sec.append(f"<tr><td>{e(ip)}</td><td>{e(M.fmt_rate(v['down_bps']))}</td><td>{e(M.fmt_rate(v['up_bps']))}</td></tr>")
            sec.append("</table></div>")
        with open(p, encoding="utf-8") as fh:
            doc = fh.read()
        doc = doc.replace("<h2>Problems</h2>", "".join(sec) + "<h2>Problems</h2>", 1)
        with open(p, "w", encoding="utf-8") as fh:
            fh.write(doc)
        webbrowser.open("file://" + os.path.abspath(p))

    def exp_csv(self):
        p = self._ask_path(".csv", "devices")
        if not p:
            return
        import csv
        import nd_dpdp
        rates = self.mon.traffic.rates(600) if self.mon and self.mon.last_flow else {}
        # Build a name -> PC report map so this ONE export also carries each PC's hardware + DPDP verdict (Rakesh,
        # 15 Dec: CPU/RAM/OS/DPDP were missing from the device CSV). A device that isn't a reporting PC just leaves
        # these columns blank.
        reports = (self.db.get("pc_reports") or {})
        rep_by_name = {}
        for host, rep in reports.items():
            if isinstance(rep, dict):
                rep_by_name[str(host).upper()] = rep

        tags_all = T.tags_of(self.db)

        def _tag_for(d):
            # the richest tag for this device, by any of its MACs
            best, best_score = {}, -1
            for m in ([d.get("mac")] + list(d.get("macs", []) or []) + (d.get("_merged_macs") or [])):
                t = tags_all.get(m) if m else None
                if not t:
                    continue
                s = sum(1 for f in ("user", "dept", "owner", "serial", "warranty_until") if t.get(f))
                if s > best_score:
                    best, best_score = t, s
            return best

        def pc_cols(d):
            # match the device to a PC report by computer name or display name
            for key in (str(d.get("names", {}).get("netbios", "")).upper(), str(d.get("name", "")).upper()):
                rep = rep_by_name.get(key)
                if rep:
                    break
            else:
                rep = {}
            tag = _tag_for(d)
            hw = rep.get("hw") if isinstance(rep.get("hw"), dict) else {}
            # tag-sourced fields are available even when the PC has no fresh hardware report (old/stale agent).
            # Order must match the hw path's last 7 columns: serial, user, dept, purchase, warranty, agent, time.
            tag_cols = [tag.get("serial", ""), tag.get("user", ""), tag.get("dept", "") or tag.get("owner", ""),
                        tag.get("purchase_date", ""), tag.get("warranty_until", ""),
                        d.get("agent", ""), rep.get("time", "")]
            if not hw:
                return [""] * 9 + tag_cols      # (+1 for the Replace/upgrade reason column, blank with no hw)
            try:
                a = nd_dpdp.assess(hw)
            except Exception:  # noqa: BLE001
                a = {"verdict": "", "checks": {}}
            # The plain reason for the verdict, for management: e.g. "Replace this PC - it cannot run Windows 11
            # (Intel Core 7th-gen - too old...)" or "Turn on BitLocker...". Built from the DPDP fixes (Rakesh,
            # 16 Dec: show WHY it must be replaced). OK PCs get a short 'compliant' note.
            reason = "; ".join(a.get("fixes", [])) or ("Compliant - no action needed" if a.get("verdict") == "OK"
                                                       else "")
            disks = T.disks_text(hw.get("disks")) if hasattr(T, "disks_text") else ""
            return [hw.get("cpu", ""), hw.get("ram_gb", ""), hw.get("os_name", "") or hw.get("os_version", ""),
                    hw.get("disk_gb", ""), disks, hw.get("bios", "") or hw.get("firmware", ""),
                    a.get("verdict", ""), a.get("cpu_win11_text", ""), reason,
                    hw.get("serial", "") or tag.get("serial", ""),
                    tag.get("user", ""), tag.get("dept", "") or tag.get("owner", ""),
                    tag.get("purchase_date", ""), tag.get("warranty_until", ""),
                    rep.get("agent", "") or d.get("agent", ""), rep.get("time", "")]

        # Merge the ADAPTERS of one physical PC into a single row (Rakesh, 16 Dec: every PC showed twice because it
        # has two network cards - Ethernet + Wi-Fi - each with its own MAC/IP). We group computers by their computer
        # name (netbios), and when several rows share a name we emit ONE row that lists all its IPs and MACs, prefers
        # the Online status, and keeps the richest PC/DPDP details. Devices with no computer name (cameras, phones,
        # unmanaged) are never merged - each stays its own row.
        def _merge_group(ds):
            ds = sorted(ds, key=lambda x: (not x.get("online"), x.get("ip", "")))  # online first
            head = dict(ds[0])
            ips, macs, allips = [], [], []
            for x in ds:
                if x.get("ip") and x["ip"] not in ips:
                    ips.append(x["ip"])
                if x.get("mac") and x["mac"] not in macs:
                    macs.append(x["mac"])
                for a in x.get("ips", []):
                    if a not in allips:
                        allips.append(a)
            head["_merged_ips"] = ips
            head["_merged_macs"] = macs
            head["_merged_allips"] = allips
            head["status"] = "Online" if any(x.get("online") for x in ds) else head.get("status", "")
            head["online"] = any(x.get("online") for x in ds)
            # keep the member that actually has PC hardware details, so the DPDP columns aren't blank
            for x in ds:
                if self._dpdp_verdict_for(x.get("name", "")) not in ("", "-"):
                    head["name"] = x.get("name", head.get("name", ""))
                    break
            return head

        comp_groups = {}
        others = []
        for d in self.devices:
            cat = str(d.get("category", ""))
            cname = (d.get("names", {}) or {}).get("netbios", "") or (d.get("name", "") if "Computer" in cat else "")
            if "Computer" in cat and cname:
                comp_groups.setdefault(cname.strip().upper(), []).append(d)
            else:
                others.append(d)
        # One physical PC renamed shows up under two names (SUMIT / SUMIT-DESIGN, Rahul / RAHUL-ACCOUNTS). The two
        # share the same network card, so merge name-groups that share any MAC into one row - the real PC - instead
        # of exporting a live row AND a dead orphan row (Rakesh, 16 Dec: "fix these permanently"). Union-find over the
        # name-groups keyed by MAC; a group with no MAC stays on its own. The kept row prefers the member with agent
        # hardware (handled in _merge_group), so the merged PC shows full specs, not blanks.
        def _macs_of(group):
            s = set()
            for x in group:
                if x.get("mac"):
                    s.add(str(x["mac"]).upper())
                for m in x.get("macs", []) or []:
                    if m:
                        s.add(str(m).upper())
            return s
        gnames = list(comp_groups)
        parent = {n: n for n in gnames}
        def _find(n):
            while parent[n] != n:
                parent[n] = parent[parent[n]]
                n = parent[n]
            return n
        mac_owner = {}
        for n in gnames:
            for mac in _macs_of(comp_groups[n]):
                if mac in mac_owner:
                    a, b = _find(mac_owner[mac]), _find(n)
                    if a != b:
                        parent[a] = b
                else:
                    mac_owner[mac] = n
        fused = {}
        for n in gnames:
            fused.setdefault(_find(n), []).extend(comp_groups[n])
        merged_rows = [_merge_group(v) for v in fused.values()] + others
        merged_rows.sort(key=lambda d: (str(d.get("category", "")), str(d.get("name", "")).upper()))

        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["Category", "Status", "Name", "IP", "All IPs", "IP type", "IP type evidence", "MAC", "Randomized",
                        "Vendor", "Download (10 min avg)", "Upload (10 min avg)", "Services", "Why category",
                        "PC verified?",
                        "Computer name", "First seen", "Notes",
                        "CPU", "RAM GB", "Windows", "Disk GB", "Disks", "Firmware/BIOS",
                        "DPDP verdict", "Win11 CPU", "Replace / upgrade reason",
                        "Serial", "User", "Department", "Purchase date", "Warranty until", "Agent", "Last reported"])
            for d in merged_rows:
                typ, ev = M.ip_type(d, self.mon, self.db, self.raw) if d["online"] else ("", "")
                r = (rates.get(d["ip"]) or {}) if d["online"] else {}   # no live rate for an offline device
                ips = d.get("_merged_ips") or [d.get("ip", "")]
                macs = d.get("_merged_macs") or [d.get("mac", "")]
                allips = d.get("_merged_allips") or d.get("ips", [])
                # Cross-check that a device filed as a PC really is one (Rakesh, 16 Dec): confirmed by an agent
                # report, strong (Windows ports/name), or weak (soft guess - maybe not a PC, or a PC missing the
                # agent). Blank for non-PC devices.
                _cn = (d.get("names", {}).get("netbios", "") or d.get("name", "")).strip().upper()
                _has_agent = bool(_cn and _cn in rep_by_name)
                _lvl, _ = core.pc_confidence(d, has_agent=_has_agent)
                _verify = {"confirmed": "Confirmed (agent)", "strong": "Likely (Windows signals)",
                           "weak": "Unverified - check", "not_pc": ""}.get(_lvl, "")
                w.writerow([d["category"], d["status"], d["name"], ", ".join(ips),
                            " ".join(sorted(allips, key=core.ip_key)),
                            typ, ev, ", ".join(macs), "yes" if d["random"] else "", d["vendor"],
                            M.fmt_rate(r["down_bps"]) if r else "", M.fmt_rate(r["up_bps"]) if r else "",
                            ", ".join(core.PORTS.get(x, str(x)) for x in d["ports"]), d["reason"], _verify,
                            d["names"].get("netbios", ""), d.get("first_seen", ""), "; ".join(d["notes"])]
                           + pc_cols(d))
        self.var_status.set(f"Saved {p}  (one row per PC - adapters merged; CPU / RAM / Windows / DPDP included)")

    def _dpdp_dashboard(self):
        """One whole-office DPDP view for records and management (Rakesh, 16 Dec: "every DPDP compliance function...
        so it can support me", both real security AND evidence). Shows the fleet's compliance at a glance - how many
        PCs meet every security safeguard, each control's pass rate - plus the BREACH REGISTER (every real security
        incident the app detected, with date/PC/action), which is the record the Act's 72-hour breach-report duty
        expects. Offers an Excel export. Internal readiness aid, not legal advice."""
        import nd_dpdp
        import nd_dpdp_compliance as DC
        import tkinter as tk
        from tkinter import ttk, messagebox
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            reports = EP.read_reports(folder)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not read the PC reports: %s" % e)
            return
        assessments = _dpdp_assessments(reports)
        snap = DC.fleet_snapshot(assessments)
        try:
            alerts = self.alert_log.recent(5000) if getattr(self, "alert_log", None) else []
        except Exception:  # noqa: BLE001
            alerts = []
        register = DC.breach_register(alerts)

        w = tk.Toplevel(self)
        w.title("%s - DPDP dashboard + breach register" % APP)
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w.geometry("%dx%d+%d+%d" % (min(1000, sw - 80), min(700, sh - 120), 60, 50))
            w.minsize(720, 460)
        except Exception:  # noqa: BLE001
            w.geometry("940x680")
        head = "\n".join(DC.readiness_lines(snap, register))
        tk.Label(w, text=head, justify="left", anchor="w", wraplength=940, padx=12, pady=10).pack(fill="x")

        # safeguard controls table
        tk.Label(w, text="Security safeguards (DPDP 'reasonable security safeguards')", anchor="w",
                 font=("", 10, "bold"), padx=12).pack(fill="x")
        ctv = make_tree(w, ("pass", "fail", "unknown", "pct"), ("Pass", "Fail", "Unknown", "Pass %"),
                        (70, 60, 80, 70), first=("Control", 260), sr=True, height=6)
        for c in snap["controls"]:
            ctv.insert("", "end", values=(c["pass"], c["fail"], c["unknown"], "%d%%" % c["pass_pct"]),
                       text=c["label"])
        ctv.pack(fill="x", padx=12, pady=(0, 8))

        # breach register table
        tk.Label(w, text="Breach register (security incidents - keep for the 72-hour reporting duty)", anchor="w",
                 font=("", 10, "bold"), padx=12).pack(fill="x")
        btv = make_tree(w, ("pc", "sev", "action", "summary"), ("PC", "Severity", "Action", "What happened"),
                        (130, 80, 150, 420), first=("When", 130), sr=True)
        if register:
            for r in register:
                btv.insert("", "end", text=r["when"],
                           values=(r["pc"], r["severity"], r["action"], r["summary"]))
        else:
            btv.insert("", "end", text="", values=("", "", "", "No security incidents on record."))
        btv.pack(fill="both", expand=True, padx=12, pady=(0, 8))

        def _export():
            from tkinter import filedialog
            import nd_xlsx
            p = filedialog.asksaveasfilename(parent=w, defaultextension=".xlsx",
                                             initialfile="DPDP-compliance-%s.xlsx" % time.strftime("%Y%m%d"),
                                             filetypes=[("Excel", "*.xlsx")])
            if not p:
                return
            try:
                header, rows = DC.csv_rows(snap, register)
                nd_xlsx.write(p, header, rows, sheet="DPDP compliance")
                messagebox.showinfo(APP, "Saved: %s" % p, parent=w)
            except Exception as e:  # noqa: BLE001
                messagebox.showerror(APP, "Could not save: %s" % e, parent=w)

        bar = tk.Frame(w)
        bar.pack(fill="x", padx=12, pady=(0, 10))
        ttk.Button(bar, text="Export to Excel (for records / management)...", command=_export).pack(side="left")
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")

    def _dpdp_check(self):
        """A DPDP (India Digital Personal Data Protection Act) device-readiness cross-check: for every reporting PC,
        show whether its basic security safeguards are in place (OK), can be switched on (FIX: encrypt disk,
        antivirus, firewall, Windows Update, screen lock), or the PC needs replacing/upgrading because its OS is
        out of security support (REPLACE). Reads the agents' reports; offers an Excel export (Rakesh, 15 Dec)."""
        import nd_dpdp
        import tkinter as tk
        from tkinter import ttk, messagebox
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            reports = EP.read_reports(folder)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not read the PC reports: %s" % e)
            return
        seen, items = set(), []
        for d in reports:
            host = (d.get("hostname") or "").strip()
            if not host or host.upper() in seen:
                continue
            seen.add(host.upper())
            hw = d.get("hw") if isinstance(d.get("hw"), dict) else {}
            a = nd_dpdp.assess(hw)
            items.append((host, a, hw))
        if not items:
            messagebox.showinfo(APP, "No PC has reported yet. Install the agent on the PCs first, then try again.")
            return
        order = {"REPLACE": 0, "UPGRADE": 1, "FIX": 2, "OK": 3}
        items.sort(key=lambda it: (order.get(it[1]["verdict"], 4), it[0]))
        s = nd_dpdp.summary([a for _, a, _ in items])

        w = tk.Toplevel(self)
        w.title("%s - DPDP device compliance check" % APP)
        try:
            sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
            w.geometry("%dx%d+%d+%d" % (min(1100, sw - 80), min(720, sh - 120), 50, 40))
            w.minsize(760, 480)
        except Exception:  # noqa: BLE001
            w.geometry("1000x700")
        head = ("%d PC(s) checked:   %d OK   ·   %d need a fix   ·   %d can upgrade to Win11   ·   %d must be "
                "replaced.\n"
                "DPDP needs 'reasonable security safeguards' on devices holding personal data. This checks the "
                "ones a PC can report: supported Windows, Windows-11 capability (CPU + TPM 2.0 + Secure Boot), disk "
                "encryption, antivirus, firewall, Windows Update and screen auto-lock. It is an internal aid, not "
                "legal advice.\n"
                "Windows 11 minimum: 64-bit CPU (Intel 8th-gen or AMD Ryzen 2000+, which use DDR4/DDR5), 4 GB RAM, "
                "64 GB storage, TPM 2.0, Secure Boot.  For smooth use (no hanging): 16 GB+ RAM, an SSD, and a "
                "DDR4/DDR5 PC - an old DDR3 machine frustrates the user whatever you add."
                % (len(items), s["OK"], s["FIX"], s.get("UPGRADE", 0), s["REPLACE"]))
        tk.Label(w, text=head, justify="left", anchor="w", wraplength=1040, padx=12, pady=10).pack(fill="x")
        cols = ("verdict", "os", "win11", "ddr", "ram", "ssd", "act", "upd", "enc", "av", "fw", "lock", "nolog",
                "tpm", "sb", "why")
        heads = ("Status", "Windows", "Win11 CPU", "DDR4+", "RAM 16GB+", "SSD", "Activated", "Updates", "Encrypted",
                 "Antivirus", "Firewall", "Screen lock", "No auto-login", "TPM 2.0", "Secure Boot", "What to do")
        tv = make_tree(w, cols, heads, (92, 160, 82, 60, 80, 56, 72, 70, 76, 80, 68, 80, 86, 66, 82, 280),
                       first=("PC", 140), sr=True)
        tv.tag_configure("REPLACE", background="#fde8e8", foreground="#b42318")
        tv.tag_configure("UPGRADE", background="#ffedd5", foreground="#9a3412")
        tv.tag_configure("FIX", background="#fef3c7")
        tv.tag_configure("OK", background="#e9f9ef", foreground="#047857")

        def mark(v):
            return {"pass": "yes", "fail": "NO", "unknown": "?"}[v]
        rows_for_xlsx = []
        for host, a, hw in items:
            c = a["checks"]
            why = "; ".join(a["fixes"][:2]) if a["fixes"] else "All good"
            av = "yes" if c["antivirus"] == "pass" else mark(c["antivirus"])
            win11 = mark(c.get("win11_capable", "unknown"))
            ddr_m = mark(c.get("ddr4_plus", "unknown"))
            ram_m = mark(c.get("ram_ok", "unknown"))
            ssd_m = mark(c.get("ssd_ok", "unknown"))
            tv.insert("", "end", text=host, tags=(a["verdict"],),
                      values=(a["verdict"], a["os_text"][:24], win11, ddr_m, ram_m, ssd_m, mark(c["activated"]),
                              mark(c["updates_current"]), mark(c["encrypted"]), av, mark(c["firewall"]),
                              mark(c["screen_lock"]), mark(c["no_autologin"]), mark(c["tpm"]),
                              mark(c["secure_boot"]), why))
            rows_for_xlsx.append([host, a["verdict"], a["os_text"], win11, a.get("cpu_win11_text", ""), ddr_m,
                                  ram_m, ssd_m, mark(c["activated"]), mark(c["updates_current"]),
                                  mark(c["encrypted"]), av, mark(c["firewall"]), mark(c["windows_update"]),
                                  mark(c["screen_lock"]), mark(c["no_autologin"]), mark(c["tpm"]),
                                  mark(c["secure_boot"]), "; ".join(a["reasons"]), "; ".join(a["fixes"])])
        bar = ttk.Frame(w, padding=(10, 8))
        bar.pack(fill="x")

        def export():
            import nd_xlsx
            import datetime as _dt
            os.makedirs(core.REPORT_DIR, exist_ok=True)
            p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR,
                                             initialfile="dpdp_check_%s.xlsx" % _dt.datetime.now().strftime("%Y%m%d-%H%M"),
                                             defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")])
            if not p:
                return
            hdr = ["PC", "Status", "Windows", "Win11 capable", "CPU / Win11", "DDR4+", "RAM 16GB+", "SSD",
                   "Activated", "Updates current", "Encrypted", "Antivirus", "Firewall", "Windows Update",
                   "Screen lock", "No auto-login", "TPM 2.0", "Secure Boot", "Why", "What to do"]
            nd_xlsx.write(p, hdr, rows_for_xlsx, sheet="DPDP check")
            self.var_status.set("Saved DPDP check to %s" % p)
            try:
                os.startfile(p)
            except Exception:  # noqa: BLE001
                pass
        ttk.Button(bar, text="Export to Excel (.xlsx)", command=export).pack(side="left")
        ttk.Label(bar, text="  Tip: 'FIX' PCs are fixed by Fix everything + turning on BitLocker; 'REPLACE' PCs run "
                  "an unsupported Windows.", foreground="#64748b").pack(side="left", padx=8)

    def _dpdp_row_cols(self, hw, nd_dpdp, mk):
        """The DPDP columns for one PC's hardware dict, in the header order used by the full export."""
        if not hw:
            return [""] * 13
        try:
            a = nd_dpdp.assess(hw)
        except Exception:  # noqa: BLE001
            return [""] * 13
        c = a.get("checks", {})
        return [a.get("verdict", ""), mk(c.get("cpu_win11", "unknown")), mk(c.get("ddr4_plus", "unknown")),
                mk(c.get("ram_ok", "unknown")), mk(c.get("ssd_ok", "unknown")), mk(c.get("tpm", "unknown")),
                mk(c.get("secure_boot", "unknown")), mk(c.get("encrypted", "unknown")),
                mk(c.get("antivirus", "unknown")), mk(c.get("firewall", "unknown")),
                mk(c.get("updates_current", "unknown")), mk(c.get("screen_lock", "unknown")),
                "; ".join(a.get("fixes", [])[:2])]

    def _export_device_details(self):
        """Save a permanent .xlsx with the FULL device details of every PC that has reported - the same columns
        as the hand-made USER LIST sheet (user, dept, designation, system name, specs, OS, serial, product id,
        warranty), read straight from the agents' reports + each PC's tag (Rakesh, 15 Dec). Built with the
        lightweight nd_xlsx writer - a real Excel file, no extra dependency."""
        import nd_xlsx
        import nd_dpdp
        from tkinter import filedialog, messagebox
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            reports = EP.read_reports(folder)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not read the PC reports: %s" % e)
            return

        def _mk(v):
            return {"pass": "yes", "fail": "NO", "unknown": "?"}.get(v, "")
        if not reports:
            messagebox.showinfo(APP, "No PC has reported yet. Install the agent on the PCs first (Setup > Deploy "
                                "the PC agent), then try again.")
            return
        tags = T.tags_of(self.db)
        # one row per PC (newest report wins - read_reports is newest-first, so keep the first per hostname)
        seen, rows = set(), []
        for d in reports:
            host = (d.get("hostname") or "").strip()
            if not host or host.upper() in seen:
                continue
            seen.add(host.upper())
            hw = d.get("hw") if isinstance(d.get("hw"), dict) else {}
            # tag (owner/dept/...) is keyed by the PC's adapter MAC
            tag = {}
            for a in (d.get("adapters") or []):
                m = core.norm_mac(str((a or {}).get("mac") or ""))
                if m and tags.get(m):
                    tag = tags[m]
                    break
            ram = hw.get("ram_total_gb") or hw.get("ram_gb")
            rows.append([
                tag.get("name", "") or hw.get("logged_on", "") or d.get("user", ""),   # User Name
                tag.get("dept", ""),                                                    # Department
                tag.get("kind", "") or tag.get("owner", ""),                            # Designation (role)
                host,                                                                   # System User Name (PC name)
                (str(hw.get("maker", "")) + " " + str(hw.get("model", ""))).strip(),    # System (make+model)
                ("%g GB" % hw.get("disk_gb")) if hw.get("disk_gb") else "",             # Storage
                hw.get("graphics", ""),                                                 # Graphics Card
                ("%g GB" % ram) if ram else "",                                         # Installed RAM
                hw.get("cpu", ""),                                                      # Processor
                hw.get("model", ""),                                                    # Device Name (model)
                hw.get("machine_id", ""),                                               # Device ID
                hw.get("product_id", ""),                                               # Product ID
                hw.get("system_type", ""),                                              # System Type
                hw.get("pen_touch", ""),                                                # Pen & Touch
                hw.get("os_name", "") or d.get("os", ""),                               # Windows Edition
                hw.get("win_version", ""),                                              # Version (e.g. 23H2)
                hw.get("installed_on", ""),                                             # Installed On
                hw.get("os_build", "") or hw.get("os_version", ""),                     # OS Build
                hw.get("serial", ""),                                                   # Serial Number
                tag.get("purchase_date", ""),                                           # Warranty Start (from tag)
                tag.get("warranty_until", ""),                                          # Warranty End (from tag)
                d.get("ip", ""),                                                        # Current IP
                d.get("agent", ""),                                                     # Agent version
                d.get("time", ""),                                                      # Last reported
            ] + self._dpdp_row_cols(hw, nd_dpdp, _mk))
        rows.sort(key=lambda r: str(r[3]).upper())   # by PC name
        headers = ["User Name", "Department", "Designation", "System User Name", "System", "Storage",
                   "Graphics Card", "Installed RAM", "Processor", "Device Name", "Device ID", "Product ID",
                   "System Type", "Pen & Touch", "Windows Edition", "Version", "Installed On", "OS Build",
                   "Serial Number", "Warranty Start Date", "Warranty END Date", "Current IP", "Agent",
                   "Last reported",
                   # --- DPDP compliance columns (Rakesh, 15 Dec: all data + DPDP in one file, office + remote) ---
                   "DPDP verdict", "Win11 CPU OK", "DDR4+", "RAM 16GB+", "SSD", "TPM 2.0", "Secure Boot",
                   "Encrypted", "Antivirus", "Firewall", "Updates current", "Screen lock",
                   "DPDP - what to do"]
        import datetime as _dt
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        stamp = _dt.datetime.now().strftime("%Y%m%d-%H%M")
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR,
                                         initialfile="device_details_%s.xlsx" % stamp,
                                         defaultextension=".xlsx", filetypes=[("Excel", "*.xlsx")])
        if not p:
            return

        def work():
            nd_xlsx.write(p, headers, rows, sheet="Device Details")
            return len(rows)

        def done(n):
            self.var_status.set("Saved %d PC(s) to %s" % (n, p))
            if messagebox.askyesno(APP, "Saved details for %d PC(s) to:\n%s\n\nColumns with no value are fields "
                                   "that PC hasn't reported yet (or warranty dates, which you fill in by tagging "
                                   "the PC). Open the file now?" % (n, p)):
                try:
                    os.startfile(p)
                except Exception:  # noqa: BLE001
                    pass
        self._run_bg(work, done=done, busy="Building the Excel file...")

    def elevate(self):
        if core.IS_STORE:
            # The Store package does not declare the "allowElevation" restricted capability (Microsoft Store
            # policy 10.6.3 flags it for review and is unlikely to approve it for what is, here, a convenience
            # button rather than a feature the app cannot work without), so a packaged, Store-installed copy
            # cannot relaunch itself elevated via UAC - that call would fail silently inside the MSIX container.
            # Admin-only checks (IP-conflict rounds, the firewall rule, raw tests) stay reachable another way:
            # Setup > "Start with Windows" registers a Scheduled Task with /RL HIGHEST, which Task Scheduler
            # runs elevated at logon without a UAC prompt (see toggle_autostart() below), and the full,
            # non-Store build (GitHub releases) can elevate itself on demand for anyone who wants that instead.
            messagebox.showinfo(APP, "The Microsoft Store version can't restart itself as Administrator (the "
                                      "Store doesn't allow that for this kind of app).\n\nTo still get the "
                                      "admin-only checks (IP-conflict rounds, the firewall rule, raw tests):\n"
                                      "- Turn on Setup > \"Start with Windows\" - it then starts as Administrator "
                                      "every time, without asking.\n"
                                      "- Or install the full version from GitHub, which can restart itself as "
                                      "Administrator on demand.")
            return
        try:
            if getattr(sys, "frozen", False):
                exe, params = sys.executable, ""
            else:
                exe = sys.executable.replace("python.exe", "pythonw.exe") if sys.executable.endswith("python.exe") else sys.executable
                params = f'"{os.path.abspath(__file__)}"'
            os.environ.clear()  # the new copy must not inherit this one-file exe's private variables
            os.environ.update(U.clean_env())
            if ctypes.windll.shell32.ShellExecuteW(None, "runas", exe, params, core.HERE, 1) > 32:
                self._close()
        except Exception as e:
            messagebox.showerror(APP, str(e))

    # ---------------------------------------------------------------- automatic checks (24/7) and alerts
    # monitor events that deserve a pop-up (critical / warning only); stp_tc is only logged
    # "risk" was missing here, so a CRITICAL traffic finding (Telnet / SMB / mining port to the internet)
    # only appeared in the Live monitor timeline: no alert row, no pop-up, no auto-fix (Rakesh, 30 Nov:
    # "critical issues are showing which can be a ransomware attack but i did not get a notification nor any
    # immediate action by fixer").
    ALERT_KINDS = {"storm", "loop", "loop_echo", "mac_flap", "gw_down", "arp_spoof", "threat", "conflict",
                   "rogue_dhcp", "router_power", "link_down", "exposed", "risk", "login_fail"}
    TASK_NAME = "Network Doctor"
    PLIST_ID = "io.github.yadavrkpacheriya.networkdoctor"

    def _auto_init(self):
        self.quick_running = False
        self.pending_scan = False
        self.last_quick_t = 0
        self.last_dhcp_probe = 0
        self.alerts_active = {}   # problem key -> {"title","sev","first","last","source"}
        self.alert_cool = {}      # monitor-event key -> time of last pop-up
        self.alert_mute_until = self._settings().get("mute_until", 0) or 0
        self.alert_mute_level = self._settings().get("mute_level")   # None = full mute; "critical" = serious only
        # Quiet mode (permanent, ON by default): only MAJOR issues the app couldn't fix itself pop up.
        # It is a saved setting, so it survives restarts AND updates - you never have to mute again.
        self.alert_quiet = self._settings().get("quiet_mode", True)
        self.alert_win = None
        self.alert_lines = []
        self.alert_log = AL.AlertLog(os.path.join(core.DATA_DIR, "alerts.json"))
        self.alert_log.on_close = self._alert_closed
        self._pro_built = {}  # also holds the always-visible "Pro / Activate" page when locked
        self.telemetry = TL.Telemetry(APP, VERSION, self._settings(), self._save_settings)
        self.telemetry.install_hook()
        self.telemetry.install_tk_hook(self)
        self.telemetry.start_background()
        self.dnsfilter = None
        # Router-agnostic per-device internet block (ARP spoofing from this PC) - the "block" phone action's
        # fallback when no MikroTik login is saved, so it is NOT Pro-gated: self_mac/gw_ip are filled in once
        # a scan completes (see fill_devices() / the self.mon.self_mac assignment) and kept current from there.
        self.arpblock = AB.ArpBlocker(self_mac="", gw_ip=self.gw)
        if core.IS_PRO:
            self.accounts = AU.Accounts()
            self.audit = AU.AuditLog()
            self.defense = DF.Defense(self._settings(), self.gw, getattr(self, "lip", ""))
            self._portscan_seen = {}
        self.quick_summary = "not run yet"

    @staticmethod
    def _interval(var):
        v = var.get().strip()
        return None if v == "off" or not v.isdigit() else int(v) * 60

    def _save_auto(self):
        st = self._settings()
        st["auto_full_min"] = self.var_full_min.get()
        st["auto_quick_min"] = self.var_quick_min.get()
        st["alerts"] = self.var_alerts.get()
        st["alert_new"] = self.var_alert_new.get()
        self._save_settings()
        self._auto_label()

    def _auto_label(self):
        f, q = self.var_full_min.get(), self.var_quick_min.get()
        txt = f"Auto: scan {'off' if f == 'off' else f + 'm'} \u00b7 check {'off' if q == 'off' else q + 'm'}"
        if self.quick_running:
            txt += " \u00b7 checking..."
        elif self.last_quick_t:
            txt += f" \u00b7 {time.strftime('%H:%M', time.localtime(self.last_quick_t))} {self.quick_summary}"
        n = len(self.alerts_active)
        self.var_autoinfo.set(txt + (f" \u00b7 {n} open" if n else ""))

    def _auto_tick(self):
        now = time.time()
        full, quick = self._interval(self.var_full_min), self._interval(self.var_quick_min)
        busy = getattr(self, "scanning", False) or self.quick_running
        if busy:
            return
        if full and self.last_scan_t and now - self.last_scan_t > full:
            self.start_scan(auto=True)
        elif quick and self.devices and now - max(self.last_quick_t, self.last_scan_t) > quick:
            self.start_quick()

    def start_quick(self, manual=False):
        if self.quick_running or getattr(self, "scanning", False):
            if manual:
                messagebox.showinfo(APP, "A scan or check is already running.")
            return
        if not self.devices:
            if manual:
                messagebox.showinfo(APP, "Run a full scan first - the check tests the devices it found.")
            return
        self.quick_running = True
        self.telemetry.note("quick_check_manual" if manual else "quick_check_auto")
        known = sorted({ip for d in self.devices if d.get("online") for ip in d.get("ips", [])}, key=core.ip_key)
        do_dhcp = manual or time.time() - self.last_dhcp_probe > 1800
        if do_dhcp:
            self.last_dhcp_probe = time.time()
        opts = {"deep": self.var_deep.get(), "dhcp": do_dhcp}
        net = self.var_net.get().strip() or self.net
        self._auto_label()
        threading.Thread(target=self._quick_worker, args=(net, known, opts), daemon=True).start()

    def _quick_worker(self, net, known, opts):
        try:
            raw = core.quick_check(net, known, opts)
            issues, checks = core.analyse_quick(raw, list(self.devices), self.db)
            self.q.put(("quick_done", raw, issues, checks, opts))
        except Exception as e:
            self.q.put(("quick_err", f"{type(e).__name__}: {e}"))

    def _on_quick(self, raw, issues, checks, opts):
        self.quick_running = False
        self.last_quick_t = time.time()
        # DHCP only counts as tested when replies could actually be received (Windows often blocks the listener)
        dhcp = bool(opts.get("dhcp")) and raw["meta"]["tests"].get("dhcp") is not None
        # the Problems and Health checks tabs always show the latest result of these checks
        keep = [i for i in self.issues if not core.QUICK_TITLES.search(i["title"])
                or (not dhcp and "dhcp" in i["title"].lower())]
        order = {"critical": 0, "warning": 1, "info": 2}
        self.issues = sorted(keep + issues, key=lambda i: order.get(i["sev"], 3))
        if not dhcp:
            checks = [c for c in checks if "DHCP" not in c[0]]
        names = {c[0] for c in checks}
        self.checks = [c for c in self.checks if c[0] not in names] + checks
        conflict_ips = {m.group(1) for i in self.issues for m in [re.match(r"IP conflict on (\S+)", i["title"])] if m}
        changed = False
        for d in self.devices:
            c = d["ip"] in conflict_ips
            changed = changed or (bool(d.get("conflict")) != c)
            d["conflict"] = c
        # the quick check's ARP sweep is a liveness signal: mark a device offline the moment it stops
        # answering, so a PC that was switched off disappears from the (connected-only) list within minutes,
        # not only after the next full scan.
        alive_now = set(raw.get("arp") or {})
        if raw["meta"]["tests"].get("scapy_arp") and alive_now:
            alive_now.add(self.lip)
            if self.gw:
                alive_now.add(self.gw)
            for d in self.devices:
                on = any(ip in alive_now for ip in (d.get("ips") or [d.get("ip")]))
                if on != d.get("online"):
                    d["online"] = on
                    changed = True
        self.fill_problems()
        self.fill_checks()
        if changed:
            self.fill_devices()
            # a device went on/offline since the last scan: refresh the Home cards too, so its counts (incl.
            # the camera count) match reality instead of waiting for a tab switch (Rakesh, 24 Nov).
            if getattr(self, "home", None) and self.nav.current() == "home":
                self.home.refresh()
        bad = [i for i in issues if i["sev"] in ("critical", "warning")]
        self.quick_summary = "OK" if not bad else f"{len(bad)} problem(s)"
        self._health_log("Loop / conflict check", "ok" if not bad else max((i["sev"] for i in bad), key=lambda s: order[s] * -1),
                         "OK - no loop, conflict or instability found" if not bad else
                         "; ".join(i["title"] for i in bad))
        self._evaluate("Loop / conflict check", issues, dhcp_tested=dhcp)
        self._auto_label()
        for cb in list(getattr(self, "_quick_done_cbs", [])):
            try:
                cb()
            except Exception:
                pass
        self._quick_done_cbs = []
        if self.pending_scan:
            self.pending_scan = False
            self.start_scan()

    @staticmethod
    def _akey(title):
        # numbers that change from check to check (e.g. "2500/second") must not make a "new" problem; IPs stay
        return re.sub(r"(?<![\d.])\d+(?:\.\d+)?(?![\d.])", "#", title)

    def _evaluate(self, source, issues, dhcp_tested=True):
        """Pop-up for problems that are new, a 'resolved' note for problems that went away."""
        now = time.time()
        found = {}
        for i in issues:
            if i["sev"] == "critical" or (i["sev"] == "warning" and core.QUICK_TITLES.search(i["title"])):
                found[self._akey(i["title"])] = i
        for k, i in found.items():
            if k not in self.alerts_active:
                self.alerts_active[k] = {"title": i["title"], "sev": i["sev"], "first": now, "source": source}
                self._raise_alert(i["sev"], i["title"], i["items"][:3], source)
            self.alerts_active[k]["last"] = now
        full = source == "Full scan"
        for k in list(self.alerts_active):
            a = self.alerts_active[k]
            if a.get("source") == "Device watch":
                continue  # the device watch resolves its own alerts
            covered = full or bool(core.QUICK_TITLES.search(a["title"]))
            if covered and not dhcp_tested and "dhcp" in a["title"].lower():
                covered = False
            if covered and k not in found:
                del self.alerts_active[k]
                self._log_event("info", f"Resolved: {a['title']}", source)
                if self.alert_log.resolve(a["title"]):
                    self.alert_log.save()
                    self._refresh_alerts()

    def _event_alert(self, e):
        if e["src"] == "Auto check" or e["sev"] not in ("critical", "warning") or e["kind"] not in self.ALERT_KINDS:
            return
        d = e.get("data") or {}
        key = (e["kind"], d.get("iface") or d.get("ip") or d.get("mac") or "")
        now = time.time()
        self._record_alert(e["sev"], e["text"], "Live monitor")  # every time: repeats are counted (auto-fix at 5)
        if now - self.alert_cool.get(key, 0) < 900:  # same kind of event on the same port/device: once per 15 min
            return
        self.alert_cool[key] = now
        self._health_log("Live monitor", e["sev"], f"{e['src']}: {e['text']}")
        if self._may_popup(e["sev"]):
            self._popup(e["sev"], e["text"])

    _SEV_RANK = {"critical": 3, "warning": 2, "info": 1, "note": 0}

    def _may_popup(self, sev, fixing=False):
        """Should this pop up now? Off if alerts are disabled. The app is already fixing it itself -> stays
        quiet. Quiet mode (on by default, saved) lets ONLY major (critical) issues through. A timed mute, if
        set, still applies on top. Everything is always kept in the health log and the Alerts tab either way."""
        if not self.var_alerts.get():
            return False
        if fixing:                                     # the app is auto-solving this one - don't bother the user
            return False
        if self.alert_quiet and self._SEV_RANK.get(sev, 1) < self._SEV_RANK["critical"]:
            return False                               # only major issues pop up
        if time.time() < self.alert_mute_until:
            lvl = self.alert_mute_level
            return bool(lvl) and self._SEV_RANK.get(sev, 1) >= self._SEV_RANK.get(lvl, 3)
        return True

    def _set_quiet(self, on):
        """Turn quiet mode (only major issues pop up) on/off and SAVE it, so it holds across restarts and
        app updates. This is the 'auto-mute' - set once, never again."""
        self.alert_quiet = bool(on)
        self._settings()["quiet_mode"] = self.alert_quiet
        self._save_settings()
        self.var_status.set("Quiet mode on - only major issues pop up (everything still in the health log)."
                            if on else "Showing all alerts.")

    def _set_mute(self, hours, level=None):
        """Mute pop-ups for `hours`. level=None silences everything; level="critical" still lets serious
        issues through. Saved so a multi-day mute survives a restart. Alerts keep going to the health log."""
        self.alert_mute_until = time.time() + hours * 3600
        self.alert_mute_level = level
        self._settings()["mute_until"] = self.alert_mute_until
        self._settings()["mute_level"] = level
        self._save_settings()
        if hours >= 24:
            days = round(hours / 24)
            self.var_status.set(f"Alerts muted for {days} day(s)"
                                + (" - only serious issues will still alert you." if level
                                   else " - nothing will pop up.") + " (all still in the health log.)")
        else:
            self.var_status.set(f"Alerts muted for {round(hours)} hour(s)"
                                + (" (serious still shown)." if level else ".") + " (still in the health log.)")

    def _mute_title_forever(self, items):
        """Rakesh, 24 Dec: 'no option for make this type of alert remove permanently which need
        not do anything special'. Add every alert title in the currently-visible window to a
        persistent block list so _record_alert / _popup never re-raise them. Scoped by TITLE (not
        by item text) so a 'Half-duplex cable link on 1 PC(s)' silence covers 'on 5 PC(s)' too.
        Reversible from Setup > Resets ('Reset dismissed issues' already clears mute_titles)."""
        titles = set((self._settings().get("mute_titles") or []))
        for it in (items or []):
            t = str(it.get("title", "") or it.get("text", "") or "").strip()
            if not t:
                continue
            # Normalize PC-count variations: 'Half-duplex cable link on 3 PC(s)' -> 'Half-duplex cable link on N PC(s)'
            import re as _re
            norm = _re.sub(r"on \d+ PC\(s\)", "on N PC(s)", t)
            titles.add(norm)
        self._settings()["mute_titles"] = sorted(titles)
        self._save_settings()
        # Close any OPEN alerts whose title now matches a muted title so the current popup clears.
        try:
            import re as _re
            muted_norms = set(titles)
            for a in list(self.alert_log.recent(500)):
                t = str(a.get("text", ""))[:120]
                norm = _re.sub(r"on \d+ PC\(s\)", "on N PC(s)", t)
                for m in muted_norms:
                    if norm.startswith(m[:40]):
                        self.alert_log.resolve_matching(a.get("text", ""), "", delete=True)
                        break
            self.alert_log.save()
            self._refresh_alerts()
        except Exception:
            pass
        self.var_status.set(f"This alert type is muted permanently. Undo: Setup > Reset dismissed issues.")

    def _title_muted(self, title):
        """True if this title is in the permanent block list. Called by _record_alert / _popup."""
        import re as _re
        norm = _re.sub(r"on \d+ PC\(s\)", "on N PC(s)", str(title or "")).strip()
        muted = self._settings().get("mute_titles") or []
        for m in muted:
            if norm.startswith(m[:40]):
                return True
        return False

    def _unmute(self):
        self.alert_mute_until = 0
        self.alert_mute_level = None
        self._settings()["mute_until"] = 0
        self._settings()["mute_level"] = None
        self._save_settings()
        self.var_status.set("Alerts on.")

    # ---- failed-login alerts that came back after being cleared (Rakesh, 11 Dec: "Failed login alerts are still
    # showing when I cleared the alert and user pc is shut down now"). The agent keeps a failed login in its report
    # for ~24 h, so the same old attempt is read again on every check. The "already cleared at this count" memory was
    # kept only in RAM and only by two of the many ways to close an alert, so the hourly self-update (which restarts
    # the app), a phone clear or "Fix all" brought the same old alert straight back. It is now saved, and every way
    # of closing an alert feeds it (AlertLog.on_close). A NEW attempt (a higher count) still alerts.
    _BF_RE = re.compile(r"^(\d+) failed logins on (\S+): account '([^']*)' from (\S+)")

    def _bf_cleared(self):
        d = getattr(self, "_bruteforce_cleared", None)
        if d is None:
            d = {}
            now = time.time()
            for fp, v in (self._settings().get("bruteforce_cleared") or {}).items():
                try:
                    if now - float(v[1]) < 3 * 86400:
                        d[fp] = int(v[0])
                except (TypeError, ValueError, IndexError):
                    pass
            self._bruteforce_cleared = d
        return d

    def _bf_remember(self, fp, fails):
        d = self._bf_cleared()
        d[fp] = max(d.get(fp, 0), int(fails or 0))
        for key, a in list(getattr(self, "alerts_active", {}).items()):
            if key == "bruteforce:" + fp:
                self.alerts_active.pop(key, None)
        st = self._settings().setdefault("bruteforce_cleared", {})
        st[fp] = [d[fp], time.time()]
        now = time.time()
        for k in [k for k, v in st.items() if not isinstance(v, list) or now - float(v[-1] or 0) > 3 * 86400]:
            st.pop(k, None)
        try:
            self._save_settings()
        except Exception:  # noqa: BLE001
            pass

    def _alert_closed(self, x):
        """AlertLog hook: an alert was fixed, acknowledged, dismissed or cleared - by any button, phone or sweep."""
        m = self._BF_RE.match(str(x.get("text") or ""))
        if m:
            self._bf_remember("%s|%s|%s" % (m.group(2), m.group(3), m.group(4)), int(m.group(1)))

    def _raise_alert(self, sev, title, items, source):
        text = title + (" - " + "; ".join(items) if items else "")
        self._log_event(sev, text, source)
        e = self._record_alert(sev, text, source)       # runs auto-fix; e tells us if the app is handling it
        fixing = bool(e and (e.get("autofix") or e.get("status") == "fixed"))
        if self._may_popup(sev, fixing=fixing):
            self._popup(sev, text)

    def _usage_spike_check(self):
        """Once a day: a device using several times its own normal daily amount (nd_usage.insights()'s
        "device_spike" entries) becomes a real alert, not just a line on the Usage tab nobody necessarily
        visits - the same "far above its own normal" check, just surfaced where problems already get noticed.
        insights() reads weeks of history, so it runs in a worker thread; only the alerts go back to the UI."""
        store = getattr(self, "usage", None)
        if not store:
            return

        def work():
            try:
                found = [i for i in store.insights() if i.get("kind") == "device_spike"]
            except Exception:  # noqa: BLE001
                return
            if found:
                self.q.put(("call", lambda: self._usage_spikes_raise(found)))
        threading.Thread(target=work, daemon=True).start()

    def _usage_spikes_raise(self, found):
        now = time.time()
        for i in found:
            key = f"usage_spike:{i['dev']}:{i['day']}"
            if key in self.alerts_active:
                continue
            self.alerts_active[key] = {"title": i["title"], "sev": i["sev"], "first": now, "last": now,
                                       "source": "Usage insights"}
            self._raise_alert(i["sev"], i["title"], [i["text"], i["action"]], "Usage insights")

    def _usage_compact(self):
        try:
            self.usage.compact()
        except Exception:  # noqa: BLE001 - the history stays as it was; tried again in an hour
            pass

    def _endpoint_check(self):
        """New USB-drive copies reported by the LeakWatch agent on the office PCs (nd_endpoint) become alerts -
        the one leak the office network can never see. Each PC+user group is raised once per its latest event.
        The agent logs are READ ON A BACKGROUND THREAD (they grow to tens of MB) and only the results are applied
        on the window thread, so this check can never freeze the window (Rakesh, 30 Nov: app slow, CPU 100%)."""
        share = self._settings().get("endpoint_dir") or ""
        # Publish the newest PC agent to the share so every office PC self-updates (no per-PC reinstall).
        # Once per distinct share per run, off-thread - a slow network share must never block the tick/UI.
        # With no endpoint_dir set the app published nothing, so NO PC could self-update - 9 agents were
        # reporting and agent-dist did not exist (Rakesh, 1 Dec). Fall back to the share the agents themselves
        # read, from this PC's central.txt, so a blank setting can never stop every update again.
        # One visible folder for every report (Rakesh, 1 Dec). Done once per run: anything still sitting in
        # the old hidden folders is moved in, so he has one place to look and one file set to send me.
        if not getattr(self, "_reports_adopted", False):
            self._reports_adopted = True
            try:
                dest = EP.reports_dir(share)
                threading.Thread(target=lambda d=dest, s=share: EP.adopt_into(
                    d, [x for x in EP.default_dirs(s) if x != d]), daemon=True).start()
            except Exception:  # noqa: BLE001 - tidying must never break the tick
                pass
        if getattr(self, "_agent_pub_share", None) != (share or "<central>"):
            self._agent_pub_share = share or "<central>"
            try:
                import nd_agent
                threading.Thread(target=lambda s=share: nd_agent.publish(s), daemon=True).start()
            except Exception:  # noqa: BLE001 - publishing is best-effort
                pass
        if getattr(self, "_endpoint_busy", False):
            return                                  # the previous read is still running (slow share)
        self._endpoint_busy = True
        folder = EP.default_dirs(share)
        want_procs = bool(self.usage)

        def work():
            data = {"events": None, "reports": [], "procs": None, "auth": []}
            try:
                data["events"] = EP.read_events(folder, since_days=7)
                try:
                    data["reports"] = list(EP.read_reports(folder))
                except Exception:  # noqa: BLE001
                    pass
                if want_procs:
                    try:
                        data["procs"] = EP.proc_name_map(EP.read_conns(folder, since_days=1))
                    except Exception:  # noqa: BLE001
                        pass
                try:
                    data["auth"] = EP.read_auth(folder, since_days=1)
                except Exception:  # noqa: BLE001
                    pass
            except Exception:  # noqa: BLE001 - a bad share should never stop the tick
                data["events"] = None
            self.q.put(("call", lambda: self._endpoint_apply(data)))
        threading.Thread(target=work, daemon=True).start()

    def _endpoint_apply(self, data):
        """Window thread: turn what the background read found into inventory details and alerts."""
        self._endpoint_busy = False
        events = data.get("events")
        if events is None:
            return
        self._endpoint_events = events
        # PC details the agents wrote -> straight into the inventory (no per-PC script run by hand)
        try:
            for rep in data.get("reports") or []:
                if rep.get("ip") or rep.get("hostname"):
                    self._apply_report(rep.get("ip") or rep.get("hostname"), rep, quiet=True)
        except Exception:  # noqa: BLE001
            pass
        # which app opened each connection -> names site/app usage exactly for native apps
        if self.usage and data.get("procs") is not None:
            try:
                self.usage.set_proc_app(data["procs"])
            except Exception:  # noqa: BLE001
                pass

        def who(pc, user):
            dev = next((d for d in self.devices if (d.get("name") or "").lower() == (pc or "").lower()), None)
            dept = (dev.get("dept") if dev else "") or ""
            return f"{user or '?'} on {pc or '?'}" + (f" - {dept}" if dept else "")
        # password-guessing (brute force): Windows failed logons the agents reported.
        # IMPORTANT: these come from the agent's auth-*.csv, which keeps a failed-login row for ~24h. So the
        # SAME past attempt (same PC+account+source+count) is read on every scan. Without the guard below,
        # clearing the alert just let the same old row raise it again on the next tick - "same alert again and
        # again, attempt count unchanged, no new attempt" (Rakesh, 2 Dec). We now remember the count the user
        # cleared for each PC+account+source and only re-raise when a NEW attempt pushes the count higher.
        cleared = self._bf_cleared()
        # The app's own IPs: failed Administrator logins coming FROM here are our own agent-deploy attempts over
        # the admin share, not an attack - auth_alert_rows drops those (cached so we don't probe sockets hourly).
        own = getattr(self, "_own_ips_cache", None)
        if own is None:
            try:
                import nd_poecheck as _poe
                own = self._own_ips_cache = set(_poe.local_ipv4s())
            except Exception:  # noqa: BLE001
                own = self._own_ips_cache = set()
        try:
            for sev, title, text, fp, fails in EP.auth_alert_rows(data.get("auth") or [], self_ips=own):
                if fails <= cleared.get(fp, 0):
                    continue                         # already cleared at this count - no new attempt since
                key = "bruteforce:" + fp
                active = self.alerts_active.get(key)
                if active and active.get("fails", 0) >= fails:
                    continue                         # same count already showing - don't duplicate
                self.alerts_active[key] = {"title": title, "sev": sev, "first": time.time(),
                                           "last": time.time(), "source": "LeakWatch (login)",
                                           "fails": fails, "fp": fp}
                self._raise_alert(sev, title, [text], "LeakWatch (login)")
        except Exception:  # noqa: BLE001
            pass
        for sev, title, text in EP.leak_alerts(events, who=who):
            key = "usb_copy:" + title
            if key in self.alerts_active:
                continue
            self.alerts_active[key] = {"title": title, "sev": sev, "first": time.time(), "last": time.time(),
                                       "source": "LeakWatch (USB)"}
            self._raise_alert(sev, title, [text, "Ask the person what was copied and why."], "LeakWatch (USB)")

    def _dhcp_headroom_check(self, force=False):
        """Keep the DHCP pool from running out, by itself (every 15 min, off the window thread, never raises).
        The pool is MEASURED from the router's own lease / pool rows (nd_dhcp.usage: bound leases + reservations
        inside the pool range). When fewer than 20 addresses are free it first clears what holds nothing (unbound
        left-over leases, the app's own reservations for devices gone 14+ days) and, only if that is not enough,
        widens the pool by 20 with one plain `/ip pool set` - recorded in Auto-fixes with an Undo. Guarded by the
        dhcp_auto_grow setting (default on); `force` is the manual button."""
        if not force and not self._settings().get("dhcp_auto_grow", True):
            return
        c = self.router_client(ask=False)
        if not c:
            return
        try:
            with c:
                u = self._dhcp_heal(c)
        except Exception:  # noqa: BLE001 - a router read must never break the tick
            return
        self._dhcp_after(u)

    def _dhcp_avoid(self, leases):
        """Addresses the pool must never grow onto: the router, the reserved ones (Setup), and every device that
        is online on a fixed address without any lease (recorders, cameras set by hand)."""
        leased = {l.get("address") for l in leases or []}
        out = {self.gw} | set(self._settings().get("reserved_ips") or [])
        for d in list(self.devices):
            ip = d.get("ip")
            if ip and d.get("online") and ip not in leased:
                out.add(ip)
        return {x for x in out if x}

    def _dhcp_heal(self, c, change=True):
        """Background thread, router client already open: measure the pool and, when it is short, reclaim then
        widen. Returns the usage dict AFTER healing (plus 'reclaimed' / 'grew' / 'exhausted'), or None when the
        router has no pool. Raises RosError on a router failure (callers swallow it)."""
        import nd_dhcp as DH
        pools = c.cmd("/ip/pool/print")
        leases = c.cmd("/ip/dhcp-server/lease/print")
        try:
            servers = c.cmd("/ip/dhcp-server/print")
        except RO.RosError:
            servers = []
        u = DH.usage(pools, leases, servers)
        if not u or not change or u["free"] >= DH.MIN_FREE:
            return u
        gone = 0
        for lid in DH.reclaimable(leases):
            try:
                c.talk(["/ip/dhcp-server/lease/remove", "=.id=" + lid])
                gone += 1
            except RO.RosError:
                pass
        if gone:
            leases = c.cmd("/ip/dhcp-server/lease/print")
            u = DH.usage(pools, leases, servers) or u
            u["reclaimed"] = gone
            if u["free"] >= DH.MIN_FREE:
                return u
        plan = DH.plan_grow(u, self._lan_subnet(), avoid=self._dhcp_avoid(leases))
        if plan and plan.get("ranges") and u.get("id"):
            before = dict(u)
            c.talk(["/ip/pool/set", "=.id=" + u["id"], "=ranges=" + plan["ranges"]])
            u = DH.usage(c.cmd("/ip/pool/print"), leases, servers) or u
            u["grew"] = plan
            after = dict(u)
            self.q.put(("call", lambda: self._dhcp_grew(before, after, plan)))
        elif plan and plan.get("exhausted"):
            u["exhausted"] = True
        return u

    def _dhcp_grew(self, before, after, plan):
        """Window thread: record the widening in Auto-fixes (with its Undo) and in the logs."""
        name = plan.get("pool", "")
        try:
            fx = AF.new_fix(self._fix_history(), "dhcp_full", f"Widened the DHCP pool by {plan['added']} addresses",
                            cmd=f'/ip pool set [find name="{name}"] ranges={plan["ranges"]}',
                            undo_cmd=f'/ip pool set [find name="{name}"] ranges={plan["old"]}', alert_id="")
            AF.record_try(self._fix_stats(), "dhcp_full")
            AF.mark_result(self._fix_history(), fx["id"], True, "")
            AF.mark_ok(self._fix_history(), self._fix_stats(), fx["id"])
        except Exception:  # noqa: BLE001 - the pool is already widened; bookkeeping must not raise
            pass
        msg = (f"DHCP pool widened: {plan['old']} -> {plan['ranges']} "
               f"({before['free']} free -> {after['free']} free of {after['total']})")
        self._health_log("DHCP pool", "info", msg)

    def _toggle_autoreserve(self):
        on = self.var_autoreserve.get()
        self._settings()["auto_reserve_fixed"] = on
        self._save_settings()
        if on:                     # turned on -> do a pass now instead of waiting for the next 30-min tick
            import threading
            threading.Thread(target=lambda: self._autoreserve_fixed(force=True), daemon=True).start()

    def _autoreserve_fixed(self, force=False):
        """Pin every PERMANENT device (router, switches/APs, cameras, NVR/DVR, printers, biometric) to a FIXED IP
        by writing a reserved static DHCP lease MAC->IP on the router, automatically, so IP conflicts and the
        daily 'likely DHCP' churn stop for good and these devices never need checking again (Rakesh, 10 Dec: make
        permanent devices static so no conflict/loop and no re-checking; long-pending since 16 Nov).

        Deliberately NON-DISRUPTIVE: it reserves each device at the IP it ALREADY has (move=none), so nothing's
        address changes and no camera needs re-adding in the NVR. It skips: randomized-MAC phones (can't be
        reserved), hand-typed/manual IPs, the .70 reservation and any device already holding a static lease.
        Runs off the window thread, guarded by a setting (default on), self-throttled, and never raises - a router
        hiccup must never affect the office. Returns nothing; logs a one-line summary when it changes anything."""
        if not force and not self._settings().get("auto_reserve_fixed", True):
            return
        c = self.router_client(ask=False)
        if not c:
            return
        reserved_ips = set(self._settings().get("reserved_ips") or []) | ({"192.168.0.70"})
        done, skipped = 0, 0
        try:
            with c:
                try:
                    leases = c.cmd("/ip/dhcp-server/lease/print")
                except RO.RosError:
                    return
                # MACs that already have a STATIC lease - don't touch them again
                static_macs = {(l.get("mac-address") or "").upper()
                               for l in leases if str(l.get("dynamic")).lower() in ("false", "no", "")}
                known_bind = {}
                with core.DB_LOCK:
                    for m, v in (self.db.get("bindings") or {}).items():
                        if isinstance(v, dict) and v.get("ip"):
                            known_bind[m.upper()] = v["ip"]
                for d in list(self.devices):
                    cat = d.get("category") or ""
                    if cat not in core.FIXED_MAC_CATS:          # only permanent infrastructure, never PCs/phones
                        continue
                    mac = (d.get("mac") or "").upper()
                    ip = d.get("ip") or ""
                    # An OFFLINE permanent device (e.g. a camera that moved off .28) was previously skipped, so it
                    # never got pinned and kept drifting to a new IP. Reserve it at its last-known IP instead, so it
                    # comes back to the same address every time (Rakesh, 15 Dec). Only when we have a stable MAC and a
                    # remembered IP that nothing else is using right now.
                    if not d.get("online"):
                        if not mac or core.is_random_mac(mac):
                            continue
                        last = known_bind.get(mac) or ip
                        if not last:
                            continue
                        if any(o.get("online") and (o.get("ip") == last) and (o.get("mac") or "").upper() != mac
                               for o in self.devices):
                            skipped += 1                        # another device holds that IP now - don't fight it
                            continue
                        ip = last
                    if not mac or not ip:
                        continue
                    if core.is_random_mac(mac):                 # a rotating private MAC can't be pinned
                        skipped += 1
                        continue
                    typ = (self.ip_type_of(d) or "").lower()
                    if "static" in typ or "fixed" in typ or "manual" in typ:
                        continue                                # already a hand-set fixed IP on the device itself
                    if ip in reserved_ips and mac != "F8:75:A4:8D:B7:FA":
                        skipped += 1                            # someone else sitting on a reserved IP - leave for the planner
                        continue
                    if mac in static_macs:
                        continue                                # already reserved on the router
                    r = c.reserve_ip(mac, ip, "Network Doctor fixed device (%s)" % (d.get("name") or cat)[:40])
                    if r.get("ok"):
                        done += 1
                        static_macs.add(mac)
                    else:
                        skipped += 1
        except Exception:  # noqa: BLE001 - a router error must never break the tick
            return
        if done:
            with core.DB_LOCK:
                b = self.db.setdefault("bindings", {})
                for d in list(self.devices):
                    if d.get("mac") and d.get("category") in core.FIXED_MAC_CATS and d.get("ip"):
                        b[(d.get("mac") or "").upper()] = {"ip": d["ip"], "time": core.now_s()}
                core.save_db(self.db)
            self.q.put(("call", lambda n=done: self._health_log(
                "Fixed IPs", "info", "Pinned %d permanent device(s) to a fixed IP on the router (cameras, NVR/DVR, "
                "switches, printers) - they keep the same IP after every power cut, so no more IP conflicts." % n)))

    def _dhcp_after(self, u):
        """Any thread: remember the latest pool measurement and close DHCP alerts once there is room again."""
        import nd_dhcp as DH
        self.dhcp_usage = u
        if u and u["free"] > DH.WARN_FREE:
            self.q.put(("call", lambda: self._dhcp_resolved(u)))

    def _dhcp_resolved(self, u):
        """Window thread: the pool has room - the open 'DHCP pool almost full' alerts are no longer true."""
        n = self.alert_log.resolve("The DHCP pool is almost full")
        if n:
            self.alert_log.save()
            self._refresh_alerts()
            self._log_event("info", f"DHCP pool has room again ({u['free']} free of {u['total']}) - "
                                    f"closed {n} DHCP alert(s).", "Auto check")

    def _auto_fix_dhcp(self, e):
        """The brain's fix for 'DHCP pool almost full': measure, reclaim, widen (_dhcp_heal) - and call the alert
        fixed ONLY when the pool really has room afterwards. Before, the fix counted as 'done' as soon as the
        router accepted a script, so it was applied 88 times while nothing changed (Rakesh, 30 Nov)."""
        import nd_dhcp as DH
        if getattr(self, "_dhcp_fixing", False):
            return
        c = self.router_client(ask=False)
        if not c:
            if not e.get("auto_note"):
                e["auto_note"] = ("Auto-fix is ready but no router login is saved - add it in "
                                  "Setup > Router login and this fixes itself.")
                self._alerts_touched()
            return
        self._dhcp_fixing = True
        allow = self._settings().get("dhcp_auto_grow", True)
        e["autofix"] = "trying"

        def work():
            u, err = None, ""
            try:
                with c:
                    u = self._dhcp_heal(c, change=allow)
            except Exception as ex:  # noqa: BLE001
                err = str(ex)
            self.q.put(("call", lambda: done(u, err)))

        def done(u, err):
            self._dhcp_fixing = False
            self.dhcp_usage = u or getattr(self, "dhcp_usage", None)
            if err or not u:
                e["autofix"] = "failed: " + (err or "no DHCP pool on the router")[:120]
                e["auto_note"] = "Could not check the DHCP pool on the router: " + (err or "no pool found")[:160]
            elif u["free"] > DH.WARN_FREE:
                e["autofix"] = "done"
                e.pop("auto_note", None)
                self._dhcp_resolved(u)
            else:
                e["autofix"] = ""
                e["auto_note"] = DH.describe(u) + (
                    " Every address of this network is already in the pool - free some reservations or give "
                    "phones their own network." if u.get("exhausted") else
                    " Automatic widening is switched off." if not allow else "")
            self.alert_log.save()
            self._refresh_alerts()
        threading.Thread(target=work, daemon=True).start()

    def _lan_health_check(self):
        """Every ~10 min, read the router's layer-2 health (broadcast storms, switching loops, slow/half-duplex
        ports, proxy-ARP) and raise each fault as an alert, so the brain tracks recurrence and auto-applies the
        SAFE reversible fixes (IGMP snooping, turn off proxy-ARP) by itself - the user's ask: solve the slowness
        automatically and regularly so the same issues don't keep coming back. Loops / slow cables stay as loud
        alerts (a human has to pull the cable). Runs off the UI thread; never raises. Auto-clears when a fault
        is gone, so a fixed/reconnected LAN doesn't leave a stale alert (matches the connect/disconnect rule)."""
        if not self._settings().get("lan_health_auto", True):
            return
        c = self.router_client(ask=False)
        if not c:
            return
        try:
            import nd_lanhealth as LH
            findings = LH.diagnose(c)
        except Exception:  # noqa: BLE001 - a router read must never break the tick
            return
        active_keys = set()
        order = {"critical": 0, "warning": 1, "info": 2, "ok": 3}

        def raise_one(sev, title, items):
            key = "lan_health:" + title
            active_keys.add(key)
            if key in self.alerts_active:
                self.alerts_active[key]["last"] = time.time()
                return
            self.alerts_active[key] = {"title": title, "sev": sev, "first": time.time(),
                                       "last": time.time(), "source": "LAN health"}
            self.q.put(("call", lambda: self._raise_alert(sev, title, items, "LAN health")))

        for f in findings:
            if f.get("sev") in ("critical", "warning"):
                raise_one(f["sev"], f["title"], list(f.get("evidence", [])) + list(f.get("fixes", []))[:2])

        # auto-clear LAN-health alerts whose fault is no longer present (self-healed, cable re-seated, etc.)
        for key in [k for k in self.alerts_active if k.startswith("lan_health:") and k not in active_keys]:
            self.alerts_active.pop(key, None)
            self.q.put(("call", lambda k=key: self._clear_lan_alert(k[len("lan_health:"):])))
        self._lan_health_last = findings

    def _clear_lan_alert(self, title):
        """Mark a LAN-health alert fixed once its fault is gone (same behaviour as a reconnect clearing a
        disconnect alert). Best-effort - the alert log owns the record."""
        try:
            for e in self.alert_log.recent(200):
                if e.get("source") == "LAN health" and e.get("text", "").startswith(title) \
                        and e.get("status") != "fixed":
                    e["status"] = "fixed"
                    e["fixed_at"] = time.time()
            self._alerts_touched()
        except Exception:  # noqa: BLE001
            pass

    def _record_alert(self, sev, text, source):
        """Keeps the alert (time, priority, fix) for the Alerts tab, the export and the phone."""
        try:
            # Rakesh, 24 Dec: permanently-muted titles never enter the log or pop up.
            try:
                if self._title_muted(text):
                    return None
            except Exception:
                pass
            e = self.alert_log.add(sev, text, source, self.lip, self.gw)
            self._alerts_touched()  # debounced save + UI refresh: a burst saves/refreshes once, not per event
            self._auto_fix(e)
            if core.IS_PRO and getattr(self, "defense", None):
                self._defense_consider(e)
            return e
        except Exception:
            return None

    def _alerts_touched(self):
        """Mark the alert log changed and flush (save to disk + rebuild the Alerts tab) once, shortly
        after. Doing this per event during a storm rebuilt the whole Alerts tab hundreds of times and
        froze the UI (the alert window stopped responding)."""
        if threading.current_thread() is not threading.main_thread():
            self.q.put(("call", self._alerts_touched))
            return
        self._alerts_dirty = True
        if not getattr(self, "_alerts_flush_pending", False):
            self._alerts_flush_pending = True
            self.after(400, self._flush_alerts)

    def _flush_alerts(self):
        self._alerts_flush_pending = False
        if not getattr(self, "_alerts_dirty", False):
            return
        self._alerts_dirty = False
        try:
            self.alert_log.save()
        except Exception:
            pass
        self._refresh_alerts()
        self._maybe_push_approvals()

    def _maybe_push_approvals(self):
        """If new fixes are waiting for the user's OK, buzz the phone via ntfy (background push, works when the
        app is closed). Debounced by count so it only pushes when the number of pending approvals GOES UP, not
        on every flush (Rakesh, 24 Nov: full background push)."""
        st = self._settings()
        if not st.get("push_enabled", True):
            return
        topic = st.get("push_topic")
        if not topic:
            return  # no topic set up yet (Setup > Phone alerts) - nothing to push to
        try:
            pend = [x for x in self.alert_log.recent(200)
                    if x.get("status") == "open" and x.get("approval") != "rejected"
                    and AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)["kind"] not in AL.AUTO_SAFE
                    and any(f["where"] == "router"
                            for f in AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)["auto"])]
        except Exception:  # noqa: BLE001
            return
        n = len(pend)
        last = getattr(self, "_pushed_approvals", 0)
        self._pushed_approvals = n
        if n > last and n > 0:
            import nd_push as PUSH
            first = AL.explain(pend[0]["text"], pend[0]["sev"], self.lip, self.gw, self.net)["title"]
            threading.Thread(target=lambda: PUSH.approval_push(topic, n, first), daemon=True).start()

        # Also push NEW serious alerts that are not router-approval items - a critical/high alert (a rogue
        # process on a PC, a wrong-password login on the router, a camera that stopped answering) should buzz
        # the phone too, not only sit in the list (Rakesh, 1 Dec). Debounced by the newest alert id we have
        # already pushed, so a quiet network never re-sends and a busy one sends at most one summary per flush.
        # Only push the alerts that are worth waking the phone for (Rakesh, 9 Dec: critical + internet/router
        # down only - warnings stay in the app so a real alert is never lost in notification noise). This is a
        # setting so it can be widened later without a code change; default is the quiet "critical + down" set.
        push_level = str(st.get("push_alert_level", "critical_down"))
        def _worth_pushing(x):
            sev = str(x.get("sev", "")).lower()
            if push_level == "all":
                return sev in ("critical", "warning")
            if sev == "critical":
                return True
            # critical_down (default): also push internet/router-down even when it's only a warning. The kind may
            # be on the row or derived from the text - check both, and the plain wording as a last resort.
            kind = str(x.get("kind", "")).lower()
            if not kind:
                try:
                    kind = str(AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net).get("kind", "")).lower()
                except Exception:  # noqa: BLE001
                    kind = ""
            if kind in ("internet_down", "router_down", "wan_down"):
                return True
            txt = str(x.get("text", "")).lower()
            return ("not answering" in txt or "internet" in txt and "down" in txt or "no internet" in txt)
        try:
            serious = [x for x in self.alert_log.recent(60)
                       if x.get("status") == "open" and x.get("approval") != "rejected"
                       and _worth_pushing(x)]
        except Exception:  # noqa: BLE001
            serious = []
        if serious:
            newest = serious[0].get("id")
            if newest and newest != getattr(self, "_pushed_alert_id", None):
                self._pushed_alert_id = newest
                hi = serious[0]
                title = AL.explain(hi["text"], hi["sev"], self.lip, self.gw, self.net)["title"]
                body = (title if len(serious) == 1
                        else "%s (+%d more alert(s))" % (title, len(serious) - 1))
                import nd_push as PUSH
                threading.Thread(
                    target=lambda t=topic, b=body: PUSH.send(t, "Network Doctor alert", b,
                                                             priority="high", tag="rotating_light"),
                    daemon=True).start()

    # 3.24.1 and earlier waited for the same alert to repeat 5 times before touching it - safe with no
    # undo, but on a network with many DIFFERENT one-off alerts (a different camera each time) that
    # threshold was effectively never reached, so auto-fix looked "blank" despite real fixable alerts
    # sitting there. Now that every fix has an undo and a post-fix regression check (nd_autofix.py), a
    # safe fix-kind can act on the FIRST occurrence; repeat_threshold() still raises it back up for a
    # kind that turns out to need an undo, so a bad fix-kind is throttled automatically rather than by
    # waiting up front.
    AUTO_FIX_AFTER = 1
    POLL_BUDGET = 40        # max queue messages handled per 100ms UI tick (keeps the window responsive)

    def _agent_want_jobs(self):
        return self._settings().setdefault("agent_wants", {})   # {pc_upper: {what: token}}

    def _agent_want_token(self, pc, what):
        """Serve a queued job to the agent over the LAN port. Returns a token string (so the agent runs it once)
        or None. A job cleared by IT returns None, which is how 'uncontain' and 'netshield off' reach the PC.
        A job queued under the pseudo-PC 'ALL' is served to every PC (used by the Live PCs "Fix everything"
        button), newest token winning so a per-PC job can still override."""
        if not pc or not what:
            return None
        jobs = self._agent_want_jobs()
        if what == "*":
            # 8.20: every job for this PC in ONE answer, so an agent asks once a minute instead of ~10 times
            # (Rakesh, 11 Dec: "app is itself making pc slow"). Same newest-token-wins rule as below.
            out = {}
            for w in set((jobs.get(str(pc).upper()) or {})) | set((jobs.get("ALL") or {})):
                t = self._agent_want_token(pc, w)
                if t and w != "*":
                    out[w] = t
            return out
        mine = (jobs.get(str(pc).upper()) or {}).get(what)
        everyone = (jobs.get("ALL") or {}).get(what)
        # Prefer whichever token is newer so clearing one channel doesn't strand the job on the other.
        if mine and everyone:
            try:
                return mine if int(mine) >= int(everyone) else everyone
            except (TypeError, ValueError):
                return mine
        return mine or everyone

    def queue_agent_want(self, pc, what, on=True):
        """Queue (on=True) or clear (on=False) a job for one PC (or 'ALL'). Used for auto-containment control:
        netshield on/off and uncontain. Stored in settings so it survives a restart and is served over
        /api/agent-want."""
        import time as _t
        jobs = self._agent_want_jobs()
        key = str(pc).upper()
        d = jobs.setdefault(key, {})
        if on:
            d[what] = str(int(_t.time()))     # a fresh token => the agent runs it once
        else:
            d.pop(what, None)
        self._save_settings()

    def _agent_paused(self, pc):
        """Is monitoring currently PAUSED on this PC? True when the newest of the pause/resume jobs queued for it
        (its own, or the fleet-wide ALL) is 'agent-pause'. Lets the phone show the right Stop/Resume label and the
        'paused' badge without the agent having to report (a paused agent stops reporting)."""
        pause = self._agent_want_token(pc, "agent-pause")
        resume = self._agent_want_token(pc, "agent-resume")
        if not pause:
            return False
        if not resume:
            return True
        try:
            return int(pause) >= int(resume)
        except (TypeError, ValueError):
            return True

    def _refresh_trusted_router_macs(self):
        """Tell the live monitor which MACs are legitimate network equipment (managed switches / APs), so a
        switch that answers ARP for the router IP is never flagged as ARP spoofing / a hacking tool. Taken
        from this PC's own device inventory (category = Network equipment) plus any MAC the user tagged as a
        switch/AP. Rakesh, 1 Dec: TP-Link ES216G at .3 was raising a false 'ARP spoofing' alert every scan."""
        mon = getattr(self, "mon", None)
        if not mon:
            return
        trusted = set()
        try:
            for d in (self.db.get("devices") or {}).values():
                cat = (d.get("category") or "").lower()
                if "network equipment" in cat or "switch" in cat or "access point" in cat or cat.startswith("router"):
                    for m in ([d.get("mac")] + list((d.get("macs") or []))):
                        if m:
                            trusted.add(core.norm_mac(m))
            for mac, t in (self.db.get("tags") or {}).items():
                k = (str(t.get("kind") or "") + " " + str(t.get("dept") or "")).lower()
                if "switch" in k or "access point" in k or "router" in k or "ap" == k.strip():
                    trusted.add(core.norm_mac(mac))
        except Exception:  # noqa: BLE001 - never block monitor start over this
            pass
        try:
            mon.trusted_router_macs = trusted
        except Exception:  # noqa: BLE001
            pass

    def _fix_history(self):
        return self._settings().setdefault("fix_history", [])

    def _fix_stats(self):
        return self._settings().setdefault("fix_stats", {})

    def _brain(self):
        """The learning brain (nd_brain). Lives in settings so it syncs like everything else. Seeded once with
        the built-in networking curriculum so it recognises common problems from the first day, then learns."""
        kb = BR._migrate(self._settings().setdefault("brain", BR.blank()))
        if BR.seed(kb):
            self._save_settings()
        return kb

    def _auto_fix(self, e):
        """The same problem repeats several times: apply its safe fix by itself (setting in Alerts; on by
        default). How many repeats it takes starts at AUTO_FIX_AFTER and is adjusted per fix-kind by its
        own track record (nd_autofix.repeat_threshold) - a kind that has needed an Undo is tried more
        cautiously, one with a clean record is tried sooner."""
        # Don't block forever on a PAST FAILURE: if a previous auto-fix attempt failed, allow a retry on a
        # later repeat (the router login may have been added since, or a transient error cleared). Only an
        # in-progress ("trying") or successful ("done") attempt, or a fixed alert, stops a new attempt
        # (Rakesh, 24 Nov: DHCP auto-fix stuck open after a failed attempt).
        af = e.get("autofix")
        if af in ("trying", "done") or e.get("status") == "fixed" or not self._settings().get("auto_fix", True):
            return
        r = AL.explain(e["text"], e["sev"], self.lip, self.gw, self.net)
        need = AF.repeat_threshold(self._fix_stats(), r["kind"], self.AUTO_FIX_AFTER)
        brain = self._brain()
        src = "external" if "internet" in (e.get("text") or "").lower() else ""
        d = BR.decide(brain, e.get("text", ""), r["kind"], e.get("category", ""), src, e.get("sev", "warning"))
        BR.recurrence(brain, f"{r['kind']}|{e.get('category', '')}")
        has_safe_router_fix = r["kind"] in AL.AUTO_SAFE and \
            any(a["where"] == "router" for a in r["auto"]) and self.router_client(ask=False) is not None
        if d.get("apply_now"):
            need = 1                     # a PERMANENT self-healing recipe for a recurring issue: act on sight
        elif d["confidence"] < 0.4:
            need += 2                    # the brain is unsure here: be more careful (never for a recurring one)
        elif has_safe_router_fix:
            need = 1                     # a safe router fix exists and the router login is saved: fix on sight
        elif d["auto_ok"]:
            need = min(need, 1)          # a proven-safe fix for this exact situation: act sooner
        if e.get("count", 1) < need:
            return
        if r["kind"] == "ip_conflict":
            self._auto_fix_ip_conflict(e, r)
            return
        if r["kind"] == "dns":
            self._auto_fix_dns(e, r)
            return
        if r["kind"] == "dhcp_full":
            self._auto_fix_dhcp(e)
            return
        fix = next((a for a in r["auto"] if a["where"] == "router"), None) if r["kind"] in AL.AUTO_SAFE else None
        if fix:
            c = self.router_client(ask=False)
            if not c:
                # The brain wanted to self-heal but has no router login to do it with: say so ON the alert
                # (once) instead of silently re-logging, so the user knows the one thing to set (Rakesh, 24 Nov).
                if not e.get("auto_note"):
                    e["auto_note"] = ("Auto-fix is ready but no router login is saved - add it in "
                                      "Setup > Router login and this fixes itself.")
                    self._alerts_touched()
                return
            e["autofix"] = "trying"
            self._apply_router_fix(e, r["kind"], fix["label"], fix["cmd"], fix.get("undo", ""), c)
            return
        # Not an auto-SAFE fix (nothing to change) - but if there's a read-only diagnostic for this kind
        # ("router_read": a query, never a change), run it by itself and attach the result to the alert.
        # Safe for ANY kind, not just AUTO_SAFE, because it changes nothing on the router - this is the
        # "find" half of the learning brain: more context collected automatically, no action taken.
        diag = next((a for a in r["auto"] if a["where"] == "router_read"), None)
        if diag and not e.get("auto_diag"):
            self._auto_diagnose(e, diag)

    def _auto_diagnose(self, e, diag):
        c = self.router_client(ask=False)
        if not c:
            return
        e["auto_diag"] = "running"

        def work():
            try:
                with c:
                    out = c.run_cli(diag["cmd"])
            except Exception as ex:
                out = f"(could not read: {ex})"
            self.q.put(("call", lambda: done(out)))

        def done(out):
            e["auto_diag"] = out.strip() if out else "(no output)"
            e["auto_diag_at"] = time.time()
            self._alerts_touched()
        threading.Thread(target=work, daemon=True).start()

    def _auto_fix_dns(self, e, r):
        """Slow/failing DNS makes every page 'wake up slowly' - the top cause of the office feeling slow on a
        full line. The fix points the router at fast public DNS AND blocks port 53 from the internet in the
        same step (the hardened DNS_FIX script that finds the WAN itself), so it is safe to auto-apply even on
        this public-IP line. We capture the router's CURRENT DNS first and build a full undo = restore the ISP
        servers + allow-remote-requests + remove the WAN block, so it is exactly reversible (Reset / the
        regression check put the ISP value back). If we can't read the old value, we do NOT auto-change it."""
        c = self.router_client(ask=False)
        if not c:
            if not e.get("auto_note"):
                e["auto_note"] = ("Auto-fix is ready but no router login is saved - add it in "
                                  "Setup > Router login and this fixes itself.")
                self._alerts_touched()
            return
        e["autofix"] = "trying"

        def work():
            undo = ""
            try:
                with c:
                    cur = c.cmd("/ip/dns/print")
                    row = cur[0] if cur else {}
                    prev = (row.get("servers") or "").strip()
                    are = (row.get("allow-remote-requests") or "").strip() or "no"
                    undo = ("/ip dns set servers=%s allow-remote-requests=%s\n" % (prev, are)) + AL.DNS_UNDO + \
                           "/ip dns cache flush\n"
            except Exception:  # noqa: BLE001 - if we can't read the old value we must NOT auto-change DNS
                undo = ""
            self.q.put(("call", lambda: apply_it(undo)))

        def apply_it(undo):
            if not undo:
                e["autofix"] = ""
                if not e.get("auto_note"):
                    e["auto_note"] = ("Could not read the router's current DNS to make the change reversible, "
                                      "so it was left for you to apply from the Slow-site check.")
                    self._alerts_touched()
                return
            fix = next((a for a in r["auto"] if a["where"] == "router"), None)
            if not fix:
                e["autofix"] = ""
                return
            self._apply_router_fix(e, "dns", fix["label"], fix["cmd"], undo, c)
        threading.Thread(target=work, daemon=True).start()

    def _auto_fix_ip_conflict(self, e, r):
        """Two devices claim the same IP: if exactly one of them is tagged 'Default device for its IP'
        (Devices tab > tag), bind that one's MAC to the IP so it always keeps it - the other negotiates
        a different IP from the router. Does nothing (stays a manual alert) if nobody is tagged, or both
        are: the app must not guess which device the office actually wants there."""
        macs = AL.MAC_RE.findall(e["text"])
        ip = e.get("ip") or (AL.IP_RE.search(e["text"]).group(0) if AL.IP_RE.search(e["text"]) else "")
        if not macs or not ip:
            return
        umacs = [m.upper() for m in macs]
        pmac = T.priority_mac_for(T.tags_of(self.db), umacs)
        c = self.router_client(ask=False)
        if not c:
            # The permanent fix (binding the IP on the router) is done over the LAN - no internet needed - but it
            # needs the router login saved. Say so ON the alert so the user knows the one thing to set, instead of
            # the clash returning every day with no explanation (Rakesh, 14 Dec: fix loops/conflicts immediately).
            if not e.get("auto_note"):
                e["auto_note"] = ("Ready to fix this on the router by itself (binds the IP so it can't clash again) - "
                                  "add the router login in Setup > Router login and this fixes itself, no internet "
                                  "needed.")
                self._alerts_touched()
            return
        if not pmac:
            # No device tagged 'Default': instead of doing nothing (which let the clash return every day),
            # reserve the IP for whoever the router ALREADY leases it to - a principled choice, not a guess.
            if not e.get("_ipfix_tried"):
                e["_ipfix_tried"] = True
                self._reserve_lease_holder_async(e, ip, umacs, c)
            return
        name = T.tags_of(self.db).get(pmac, {}).get("name") or pmac
        cmd = (f':do {{remove [find where mac-address="{pmac}"]}} on-error={{}}; '
               f':do {{add address={ip} mac-address="{pmac}" comment="ND: priority binding - {name}"}} '
               f'on-error={{:put "NOT BOUND"}}')
        undo = f':do {{remove [find where mac-address="{pmac}" and comment~"^ND: priority binding"]}} on-error={{}}'
        e["autofix"] = "trying"
        self._apply_router_fix(e, "ip_conflict", f"Give {ip} permanently to {name}", cmd, undo, c, mac=pmac, ip=ip)

    def _reserve_lease_holder_async(self, e, ip, umacs, c):
        """Untagged IP conflict: read the router's DHCP leases off-thread, let nd_ipfix pick the keeper (the
        MAC the router already leases this IP to), then reserve it. This is the permanent fix that stops the
        daily recurrence without guessing or touching any camera. Safe: router-only, undoable, regression-checked."""
        def work():
            try:
                with c:
                    leases = c.leases()
            except Exception:
                leases = []
            try:
                keeper, reason = IPFIX.choose_keeper(ip, umacs, leases, T.tags_of(self.db))
            except Exception:
                keeper, reason = None, ""
            self.q.put(("call", lambda: self._reserve_lease_holder_done(e, ip, keeper, reason, c)))

        threading.Thread(target=work, daemon=True).start()

    def _reserve_lease_holder_done(self, e, ip, keeper, reason, c):
        if not keeper or e.get("autofix") or e.get("status") == "fixed":
            return
        name = (T.tags_of(self.db).get(keeper) or {}).get("name") or ""
        cmd, undo = IPFIX.reserve_recipe(ip, keeper, name)
        e["autofix"] = "trying"
        self._apply_router_fix(e, "ip_conflict", f"Reserve {ip} for {name or keeper} ({reason})",
                               cmd, undo, c, mac=keeper, ip=ip)

    def _apply_router_fix(self, e, kind, label, cmd, undo_cmd, c, mac=None, ip=None):
        before_ids = {a["id"] for a in self.alert_log.items}
        fix_entry = AF.new_fix(self._fix_history(), kind, label, mac=mac, ip=ip or e.get("ip"), cmd=cmd,
                               undo_cmd=undo_cmd, alert_id=e["id"])
        self._fix_regression_windows = getattr(self, "_fix_regression_windows", {})
        self._fix_regression_windows[fix_entry["id"]] = before_ids
        AF.record_try(self._fix_stats(), kind)

        def work():
            try:
                with c:
                    err = c.run_script(cmd)
            except Exception as ex:
                err = str(ex)
            self.q.put(("call", lambda: done(err)))

        def done(err):
            e["autofix"] = "failed: " + err[:120] if err else "done"
            if err:
                # Make the real reason visible ON the alert (not just the event log), so a failing auto-fix is
                # diagnosable - the common one is a router login without write/policy rights (Rakesh, 24 Nov).
                hint = ""
                low = err.lower()
                if "policy" in low or "permission" in low or "not enough" in low or "access" in low:
                    hint = " - the router login needs write+policy rights; use the full admin account in " \
                           "Setup > Router login."
                e["auto_note"] = "Auto-fix tried but the router refused: " + err[:160] + hint
            AF.mark_result(self._fix_history(), fix_entry["id"], not err, err[:200] if err else "")
            if not err:
                e.pop("auto_note", None)
                self.alert_log.set_status({e["id"]}, "fixed", f"auto-fixed after {e['count']} repeats: {label}")
                self._rebaseline_config_async("auto-fix: " + label)   # app's own router change - don't re-alert it
                self.after(AF.REGRESSION_WINDOW * 1000 + 2000, lambda: self._check_fix_regression(fix_entry["id"]))
            self.alert_log.save()
            self._save_settings()
            self._refresh_alerts()
            self._log_event("info" if not err else "warning",
                            f"Auto-fix ({e['count']} repeats) - {label}: " + ("done" if not err else err[:120]),
                            "Auto-fix")
        threading.Thread(target=work, daemon=True).start()

    def _check_fix_regression(self, fix_id):
        """Reconfirms a while after an auto-fix: did a NEW problem on the same device/IP show up that
        was not there before the fix? If so, undo it automatically and record the outcome - this is the
        'learning' the Alerts tab's Auto-fixes list tracks per fix-kind."""
        before = getattr(self, "_fix_regression_windows", {})
        ok, bad = AF.check_regressions(self._fix_history(), self.alert_log.items, before)
        for fid in ok:
            AF.mark_ok(self._fix_history(), self._fix_stats(), fid)
            fx = AF.find(self._fix_history(), fid)
            if fx:
                BR.learn_outcome(self._brain(), fx.get("title", ""), fx.get("kind", ""), ok=True)
        for fid in bad:
            fx = AF.find(self._fix_history(), fid)
            if fx:
                BR.learn_outcome(self._brain(), fx.get("title", ""), fx.get("kind", ""), ok=False)
            if fx and fx.get("undo_cmd"):
                self._undo_fix(fid, auto=True)
            else:
                AF.mark_undone(self._fix_history(), self._fix_stats(), fid, auto=True,
                               note="new issue seen after the fix (no undo command to run)")
        if ok or bad:
            self._save_settings()
            self._refresh_alerts()

    def _undo_fix(self, fix_id, auto=False):
        """Reverts one applied auto-fix (Alerts tab > Auto-fixes > Undo, or called automatically by
        _check_fix_regression). Feeds nd_autofix's learning store either way."""
        fx = AF.find(self._fix_history(), fix_id)
        if not fx or not fx.get("undo_cmd"):
            return
        c = self.router_client(ask=False)

        def work():
            try:
                with c:
                    err = c.run_script(fx["undo_cmd"])
            except Exception as ex:
                err = str(ex)
            self.q.put(("call", lambda: done(err)))

        def done(err):
            if err:
                self._log_event("warning", f"Undo failed for '{fx['title']}': {err[:150]}", "Auto-fix")
                return
            AF.mark_undone(self._fix_history(), self._fix_stats(), fix_id, auto=auto,
                           note="undone automatically: a new issue appeared" if auto else "undone by you")
            BR.learn_outcome(self._brain(), fx.get("title", ""), fx.get("kind", ""), ok=False)
            self._save_settings()
            self._refresh_alerts()
            self._log_event("info", ("Auto-fix undone by itself (a new issue appeared after it): "
                                     if auto else "Auto-fix undone: ") + fx["title"], "Auto-fix")
        if not c:
            done("no router connection")
            return
        threading.Thread(target=work, daemon=True).start()

    # ---------------------------------------------------------------- auto-defense (Pro)
    ALERT_THREAT = {"exposed": "exposed", "malware": "malware", "arp_spoof": "arp_spoof", "rogue_dhcp": "rogue_dhcp",
                    "loop": "loop", "login_fail": "login_fail", "torrent": "torrent"}

    def _defense_status(self):
        d = getattr(self, "defense", None)
        if not d:
            return {"ok": False, "message": "Pro feature"}
        c = d.config()
        return {"ok": True, "armed": c["armed"], "mode": c["mode"], "night_only": c["night_only"],
                "night_from": c["night_from"], "night_to": c["night_to"], "is_night": DF.is_night(c),
                "levels": c["levels"], "exclude_ips": c["exclude_ips"], "exclude_macs": c["exclude_macs"],
                "cooldown_min": c["cooldown_min"], "ladder": DF.LADDER,
                "threats": {k: v[0] for k, v in DF.THREATS.items()},
                "contained": [dict(v, key=k) for k, v in d.contained().items()]}

    def _defense_consider(self, e):
        """An alert was raised: if it is a live attack and auto-defense is armed, contain the attacker."""
        try:
            kind = AL.explain(e["text"], e["sev"], self.lip, self.gw, self.net)["kind"]
        except Exception:
            return
        threat = self.ALERT_THREAT.get(kind)
        if not threat:
            return
        ip = e.get("ip", "")
        d = self._dev_by({"ip": ip}) if ip else None
        mac = (d or {}).get("mac", "")
        self._defense_act(threat, ip, mac, (d or {}).get("name") or ip or "a device", e.get("text", ""),
                          (d or {}).get("category", ""))

    def _defense_act(self, threat, ip, mac, name, reason, category=""):
        d = getattr(self, "defense", None)
        if not d:
            return
        why = d.guard(threat, category)
        if why:
            self._log_event("warning", f"Auto-defense did NOT cut {name} ({ip or mac}): {why}.", "Auto-defense")
            return
        import nd_access as AC
        if mac and AC.is_whitelisted(self._settings().get("wifi_whitelist"), mac):
            self._log_event("info", f"Auto-defense left {name} ({ip or mac}) alone - it is on your whitelist.",
                            "Auto-defense")
            return
        level = d.planned(threat, ip, mac, category)
        if level == "notify":
            return
        key = (mac or ip or name).upper()
        if d.cool(threat, key):
            return
        action = {"internet": "block", "isolate": "isolate", "poweroff": "poweroff"}[level]
        args = {"mac": mac, "ip": ip}
        label = {"block": "cut the internet of", "isolate": "quarantined", "poweroff": "powered off"}[action]

        def work():
            res = self._remote(action, dict(args))
            ok = res.get("ok", True)
            if res.get("job"):  # wait for the router job so the audit says what really happened
                for _ in range(40):
                    j = (self.__dict__.get("phone_jobs") or {}).get(res["job"], {})
                    if j.get("done"):
                        ok = j.get("ok", False)
                        break
                    time.sleep(1)
            self.q.put(("call", lambda: self._defense_done(threat, level, ip, mac, name, reason, label, ok, key)))
        threading.Thread(target=work, daemon=True).start()

    def _defense_done(self, threat, level, ip, mac, name, reason, label, ok, key):
        if ok:
            self.defense.note_contained(key, {"kind": threat, "level": level, "ip": ip, "mac": mac, "name": name,
                                              "by": "auto-defense"})
            mins = self.defense.config().get("release_min", 60)
            if mins and level == "internet":
                self.after(int(mins * 60000), self._defense_expire)
        self.audit.add("auto-defense", "auto", level, f"{threat} {name} {ip} {mac}".strip(),
                       "done" if ok else "FAILED")
        txt = f"Auto-defense {label} {name} ({ip or mac}) - {DF.THREATS.get(threat, ('threat',))[0]}" + \
              ("" if ok else " [tried, router refused - do it by hand]")
        self._log_event("critical", txt, "Auto-defense")
        self._record_alert_plain("critical", txt, "Auto-defense")
        if self.var_alerts.get():
            self._popup("critical", txt)

    def _defense_expire(self):
        """An automatic internet cut ends by itself (the router rule is removed) so a wrong guess cannot last."""
        d = getattr(self, "defense", None)
        for key in (d.expired() if d else []):
            v = d.active.get(key) or {}
            res = self._remote("block", {"mac": v.get("mac", ""), "ip": v.get("ip", ""), "on": False})
            if res.get("ok") or res.get("job"):
                d.release(key)
                self._log_event("info", f"Auto-defense released {v.get('name') or key} after the time limit.",
                                "Auto-defense")

    def _record_alert_plain(self, sev, text, source, kind="", item="", detail=""):
        """Log an alert WITHOUT re-running the defense engine (avoids a loop). A PC-health alert the app judges a
        LIKELY FALSE alarm (a warm-but-clean SSD, clean power cuts, a signed business app, a cloud/DNS 'beacon')
        is NOT raised as an open alert at all - it just floods the list and comes straight back after a Clear
        (Rakesh, 10 Dec: cleared 3000, back to 754 with the same false SSD / 'program hiding' alerts). The finding
        still shows in Computers with its verdict, so nothing real is hidden - only the false noise is kept out."""
        try:
            if source == "PC health":
                try:
                    import nd_pchealth as _PH
                    v = _PH.judge_alert(kind, item, detail or text,
                                        fleet=getattr(self, "_beacon_fleet", None)).get("verdict")
                    if v == "likely_false":
                        return                     # don't raise a known false alarm
                except Exception:  # noqa: BLE001
                    pass
            self.alert_log.add(sev, text, source, self.lip, self.gw)
            self._alerts_touched()  # debounced save + refresh (see _record_alert)
        except Exception:
            pass

    def _scan_watch(self):
        """Pro: spot a device scanning the LAN or spreading to many PCs (port-scan / lateral movement)."""
        mon = self.mon
        if not (core.IS_PRO and mon and mon.last_flow):
            return
        cat_of = {x.get("ip"): x.get("category", "") for x in self.devices if x.get("ip")}
        for d in list(self.devices):
            ip = d.get("ip")
            if not ip or not d.get("online") or d.get("ip") == self.gw or d.get("self"):
                continue
            try:
                rem = mon.traffic.remotes(ip)[0]
            except Exception:
                continue
            hosts = {k[0] for k, _v in rem if not k[3] and core.is_private_ip(k[0]) and k[0] != ip}
            # an NVR/DVR pulling video from the office cameras is normal, not a scan (nd_confirm.scan_hosts)
            hosts = CF.scan_hosts(d.get("category", ""), hosts, lambda h: cat_of.get(h, ""))
            n = len(hosts)
            # Confirmed only when the jump to many internal hosts LASTS a minute (nd_confirm.scan_step): one
            # traffic snapshot used to raise a critical alert AND let auto-defense cut the device (Rakesh, 11 Dec).
            threat = CF.scan_step(self._portscan_seen.setdefault(ip, {}), n, time.time())
            if threat:
                # "NAME (ip)" when named, so the alert log can tell it is the same device as an earlier IP-only one
                who = f"{d['name']} ({ip})" if d.get("name") and d.get("name") != ip else ip
                self._record_alert("critical", f"{who} has been contacting {n} other devices on the "
                                               "LAN for over a minute - possible network scan or an intruder spreading",
                                   "Intrusion watch")
                self._defense_act(threat, ip, d.get("mac", ""), d.get("name") or ip, f"{n} internal hosts",
                                  d.get("category", ""))

    def _refresh_alerts(self):
        if threading.current_thread() is not threading.main_thread():
            self.q.put(("call", self._refresh_alerts))
            return
        tab = getattr(self, "alerts_tab", None)
        if tab:
            tab.refresh()
        try:
            n = len(self.alert_log.recent(3000, only_open=True))
            self.nav.set_label("alerts", f"Alerts ({n})" if n else "Alerts")
        except Exception:
            pass

    def _log_event(self, sev, text, source):
        if self.mon:
            self.mon.event(sev, "Auto check", text, "auto")
        self._health_log(source, sev, text)

    def _setup_gaps(self):
        """What would let Network Doctor do more - the 'what is missing' part of the daily report."""
        g = []
        st = self._settings()
        if not (st.get("router_api") or {}).get("host"):
            g.append("No router login saved - Setup > Router login. Without it, fixes can only be copied, not "
                     "applied, and the phone's router tools cannot work.")
        if not st.get("dnsfilter_always_on"):
            g.append("Website-name learning is off - Setup > Website names & filtering. Usage then shows real "
                     "apps/sites instead of 'CDN' / 'unknown'.")
        try:
            bogus = T.mac_health_issues(self.devices, T.tags_of(self.db))
            for i in bogus:
                g.append(i["title"] + " - Devices > line up / fixed IP.")
        except Exception:  # noqa: BLE001
            pass
        try:
            from collections import Counter
            miss = Counter()
            # "saved login" means a working credential in settings["device_logins"] (keyed by MAC) - a camera
            # that was swept but refused the password is in sweep_status yet genuinely has no saved login, so
            # check the credential store, consistent with restart_cameras / picture check. (R-009)
            saved = dict(self._settings().get("device_logins") or {})
            login_cats = (core.CAT_CAM, core.CAT_BIO, core.CAT_NET)
            for d in self.devices:
                if (d.get("online") and d.get("mac") and d["mac"] not in saved
                        and d.get("category") in login_cats):
                    miss[d.get("category", "device")] += 1
            for cat, n in miss.items():
                g.append(f"{n} {cat} have no saved login yet - run the Login sweep so passwords are checked and "
                         "the brute-force watch can tell a real failure from a never-tried device.")
        except Exception:  # noqa: BLE001
            pass
        return g

    def _make_daily_report(self, day=None, save=True, open_after=False):
        import nd_report as RP
        day = day or time.strftime("%Y-%m-%d")
        start = time.mktime(time.strptime(day, "%Y-%m-%d"))
        end = start + 86400
        problems = [{"text": a.get("title") or a.get("text", ""), "sev": a.get("sev", "warning"),
                     "kind": a.get("kind", ""), "count": a.get("count", 1), "source": a.get("source", "")}
                    for a in self.alert_log.items if start <= a.get("t", 0) < end]
        # ok = held; undone/auto_undone = rolled back; failed = the command itself failed - all three show
        # as "did not work" so nothing a user shares back silently disappears. applied = still in its check window.
        smap = {"ok": "ok", "undone": "undone", "auto_undone": "undone", "failed": "undone"}
        fixes = [{"title": f.get("title", ""), "kind": f.get("kind", ""),
                  "status": smap.get(f.get("status"), "applied"), "note": f.get("note", "")}
                 for f in self._fix_history() if start <= f.get("at", 0) < end]
        net = f"**Network:** {sum(1 for d in self.devices if d.get('online'))} devices online, router {self.gw}."
        # close the learning loop: of the problems earlier reports could NOT name, which can the brain name now
        # (because it was taught since)? Show them, then stop tracking them. New unknowns from today get added.
        brain = self._brain()
        st = self._settings()
        prev_unknown = st.get("brain_unknowns") or []
        learned = RP.recently_learned(brain, prev_unknown)
        learned_texts = {l["text"] for l in learned}
        today_unknown = [{"text": p["text"], "day": day} for p in problems if not p.get("kind") and p.get("text")]
        seen = {u["text"] for u in prev_unknown}
        merged = [u for u in prev_unknown if u.get("text") not in learned_texts]
        merged += [u for u in today_unknown if u["text"] not in seen and u["text"] not in learned_texts]
        st["brain_unknowns"] = merged[-200:]
        self._save_settings()
        md = RP.build_daily(day, problems, fixes, self._setup_gaps(), brain=brain, net_summary=net, learned=learned)
        path = None
        if save:
            try:
                os.makedirs(core.REPORT_DIR, exist_ok=True)
                path = os.path.join(core.REPORT_DIR, RP.default_name(day))
                with open(path, "w", encoding="utf-8") as f:
                    f.write(md)
            except OSError:
                path = None
        if open_after and path:
            self.open_folder(os.path.dirname(path))
        return path, md

    def _save_poe_budget(self):
        try:
            w = float(self.var_poe_budget.get() or 0)
        except ValueError:
            w = 0
        self._settings()["poe_budget_w"] = max(0.0, w)
        self._save_settings()

    def _poe_poll(self):
        """Background: read the router's PoE-out load and warn before it browns-out the cameras (quiet on a
        router with no PoE ports, like a hEX). Budget/IR-headroom come from Setup; 0 budget = capability present
        but no judgement (no false alarms) until the user enters the injector/switch watt budget."""
        try:
            import nd_poe as POE
            c = RO.from_settings(self._settings(), self.gw)
            if not c:
                return
            st = self._settings()
            budget = float(st.get("poe_budget_w", 0) or 0)
            ir = float(st.get("poe_ir_headroom_w", 0) or 0)
            with c:
                summary, alert = POE.read(c, budget_w=budget, ir_headroom_w=ir)
            self.poe_summary = summary
            if alert:
                key = "poe_overload"
                if time.time() - self.alert_cool.get(key, 0) >= 1800:   # once / 30 min
                    self.alert_cool[key] = time.time()
                    self.q.put(("call", lambda: self._raise_alert(alert["sev"], alert["text"], [], "PoE watch")))
        except RO.RosError:
            pass
        except Exception:  # noqa: BLE001
            pass

    def _access_poll(self):
        """Background: detect what is stopping devices from joining - a LAN interface set to ARP 'reply-only'
        (blocks every unbound device, e.g. phones that rotate their MAC) or a near-full DHCP pool. Only WARNS and
        remembers, with the one-click fix a review away; it never changes the router on its own."""
        try:
            import nd_access as AC
            c = RO.from_settings(self._settings(), self.gw)
            if not c:
                return
            with c:
                info, alert = AC.read(c)
                u = None
                if (info.get("pool") or {}).get("free") is not None:
                    # heal BEFORE alerting: reclaim / widen now, and only warn if it is still tight afterwards
                    u = self._dhcp_heal(c, change=self._settings().get("dhcp_auto_grow", True))
            if u:
                info["pool"] = dict(info.get("pool") or {}, used=u["used"], static=u["static"],
                                    dynamic=u["dynamic"], free=u["free"], total=u["total"], ranges=u["ranges"],
                                    tight=u["free"] <= AC.POOL_WARN_FREE, exhausted=bool(u.get("exhausted")))
                alert = AC.assess(info["blockers"], info["pool"])
                self._dhcp_after(u)
            self.access_info = info
            if alert:
                BR.recurrence(self._brain(), f"{alert['kind']}|")   # track so a recurring block escalates
                key = alert["kind"]
                if time.time() - self.alert_cool.get(key, 0) >= 3600:
                    self.alert_cool[key] = time.time()
                    self.q.put(("call", lambda a=alert: self._raise_alert(
                        a["sev"], a["text"] + "   (Setup > WiFi access > fix)", [], "Access guard")))
            if not self._settings().get("snmp_auto_done"):   # once: turn SNMP on safely so counters can be read
                self._snmp_apply(auto=True)
        except RO.RosError:
            pass
        except Exception:  # noqa: BLE001
            pass

    def _lan_subnet(self):
        """This LAN as CIDR (e.g. 192.168.0.0/24) from the router IP - used to lock SNMP to the office network."""
        try:
            import ipaddress
            return str(ipaddress.ip_network((self.gw or "192.168.0.1") + "/24", strict=False))
        except Exception:  # noqa: BLE001
            return ""

    def _snmp_button(self):
        """Setup button: turn SNMP on safely, off the Tk thread so the UI never freezes on the router call."""
        threading.Thread(target=self._snmp_apply, kwargs={"auto": False}, daemon=True).start()

    def _snmp_persist(self, community, undo, subnet, auto, msg_err=""):
        """Runs on the Tk thread (via the queue): write the SNMP result to settings and tell the user. Keeping the
        settings write on one thread avoids racing the main thread's own saves."""
        if msg_err:
            if not auto:
                from tkinter import messagebox
                messagebox.showerror("SNMP", f"Router error: {msg_err}")
            return
        s = self._settings()
        s["snmp_auto_done"] = True
        if community:
            s["snmp_community"] = community
        if undo is not None:
            s["snmp_undo"] = undo
        self._save_settings()
        if auto:
            self._log_event("info", f"SNMP turned on safely - read-only, locked to {subnet}, private community.",
                            "SNMP")
        else:
            from tkinter import messagebox
            messagebox.showinfo("SNMP", f"SNMP is on - read-only, locked to {subnet}, with a private community. "
                                        f"Network Doctor can now read switch / PoE / interface counters. "
                                        f"Hacker-safe: it cannot be reached from the internet and nothing can be "
                                        f"changed over SNMP.")

    def _snmp_apply(self, auto=False):
        """Turn SNMP on the router SAFELY: a random read-only community, locked to the LAN only (never 'public',
        never the internet). Reversible. auto=True is the one-time enable when a router login already exists. All
        router I/O here; the settings write + any message is marshalled to the Tk thread via _snmp_persist."""
        import nd_snmpcfg as SN
        c = RO.from_settings(self._settings(), self.gw)
        if not c:
            if not auto:
                from tkinter import messagebox
                self.q.put(("call", lambda: messagebox.showinfo(
                    "SNMP", "Add your router login first (Setup > Router login).")))
            return
        subnet = self._lan_subnet()
        try:
            with c:
                st = SN.status(c)
                if auto and st.get("enabled"):      # already on - just remember and don't touch it
                    self.q.put(("call", lambda: self._snmp_persist(st.get("community", ""), None, subnet, True)))
                    return
                res = SN.enable(c, subnet)
            self.q.put(("call", lambda: self._snmp_persist(res["community"], res["undo"], subnet, auto)))
        except RO.RosError as ex:
            msg = str(ex)
            self.q.put(("call", lambda: self._snmp_persist("", None, subnet, auto, msg_err=msg)))

    def _fix_access(self):
        """Reviewed one-click: set the blocking interface(s) ARP back to 'enabled' so unbound devices can join,
        after taking a full router config backup. Recorded in the fix history with an Undo, and the brain learns
        it. Nothing else on the router is touched; bound devices keep their fixed IPs."""
        import nd_access as AC
        import nd_configbak as CB
        from tkinter import messagebox
        c = RO.from_settings(self._settings(), self.gw)
        if not c:
            messagebox.showinfo("WiFi access", "Add your router login first (Setup > Router login).")
            return
        try:
            with c:
                info, _ = AC.read(c)
                blockers = info.get("blockers") or []
                if not blockers:
                    pool = info.get("pool") or {}
                    msg = ("No interface is blocking devices (ARP is fine)." if not pool.get("tight")
                           else "ARP is fine, but the DHCP pool is almost full - widen the range in the router "
                                "(IP > Pool) so new devices get an address.")
                    messagebox.showinfo("WiFi access", msg)
                    return
                names = ", ".join(b["name"] for b in blockers)
                if not messagebox.askyesno("Let blocked devices connect",
                                           f"{names} is set to ARP 'reply-only', which blocks every device you "
                                           f"have not bound (phones especially).\n\nSet it back to 'enabled' so "
                                           f"they can join? Bound devices keep their fixed IPs. A router backup is "
                                           f"taken first and you can Undo this."):
                    return
                try:
                    CB.run_backup(c, self.config_backup_path())     # fresh backup before any change
                except Exception:  # noqa: BLE001
                    pass
                AC.apply_fix(c, blockers)
            # undo keyed by interface NAME (stable across sessions) so Fixer > Undo restores it exactly
            undo_script = "\n".join(
                f'/interface set [find name="{b["name"]}"] arp={b.get("arp", "reply-only")}' for b in blockers)
            fh = self._fix_history()
            e = AF.new_fix(fh, "arp_block", f"Set {names} ARP to 'enabled' so unbound devices can connect",
                           undo_cmd=undo_script)
            AF.mark_ok(fh, self._fix_stats(), e["id"])
            BR.learn_outcome(self._brain(), f"{names} reply-only arp blocked unbound devices", "arp_block", ok=True)
            self._save_settings()
            messagebox.showinfo("WiFi access", f"Done - {names} now accepts unbound devices. Ask a blocked phone "
                                               f"to reconnect. You can Undo this from Fixer > history.")
        except RO.RosError as ex:
            messagebox.showerror("WiFi access", f"Router error: {ex}")

    def _edit_whitelist(self):
        """Pick devices that must always get internet. Whitelisted devices are never blocked or quarantined by the
        app's own security features, so they stay online whether or not their MAC is randomised - no binding
        needed. Stored in settings as wifi_whitelist=[{mac,name}]."""
        import nd_access as AC
        import tkinter as tk
        from tkinter import ttk
        st = self._settings()
        wl = st.setdefault("wifi_whitelist", [])
        on = {AC.norm_mac(w.get("mac")) for w in wl}
        w = tk.Toplevel(self)
        w.title("Whitelist devices - always allowed internet")
        w.geometry("560x520")
        ttk.Label(w, text="Ticked devices always get internet and are never blocked by Network Doctor,\n"
                          "even if their WiFi MAC changes. Untick to remove.", justify="left").pack(anchor="w",
                                                                                                    padx=10, pady=8)
        box = ttk.Frame(w)
        box.pack(fill="both", expand=True, padx=10)
        cv = tk.Canvas(box, highlightthickness=0)
        sb = ttk.Scrollbar(box, orient="vertical", command=cv.yview)
        inner = ttk.Frame(cv)
        inner.bind("<Configure>", lambda _e: cv.configure(scrollregion=cv.bbox("all")))
        cv.create_window((0, 0), window=inner, anchor="nw")
        cv.configure(yscrollcommand=sb.set)
        cv.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        vars_ = {}
        devs = sorted([d for d in self.devices if d.get("mac")],
                      key=lambda d: (not d.get("online"), d.get("name") or d.get("ip") or ""))
        for d in devs:
            mac = AC.norm_mac(d.get("mac"))
            v = tk.BooleanVar(value=mac in on)
            vars_[mac] = (v, d.get("name") or d.get("hostname") or d.get("ip") or mac)
            label = f"{'●' if d.get('online') else '○'} {vars_[mac][1]}  -  {d.get('ip', '')}  {mac}"
            ttk.Checkbutton(inner, text=label, variable=v).pack(anchor="w")

        def save():
            new = []
            for mac, (v, name) in vars_.items():
                if v.get():
                    new.append({"mac": mac, "name": name})
            # keep any whitelisted MAC that is not currently a known device (offline/unseen)
            known = set(vars_)
            for old in wl:
                if AC.norm_mac(old.get("mac")) not in known:
                    new.append(old)
            st["wifi_whitelist"] = new
            self._save_settings()
            w.destroy()
        ttk.Button(w, text="Save whitelist", command=save).pack(pady=8)

    def _camera_picture_check(self):
        """Manual: for every online camera, grab two snapshots a few seconds apart and flag any that is frozen,
        black or covered even though it still pings (nd_livecheck). Runs on a background thread; never automatic,
        so it adds no steady load to the office network. Learns each camera's normal snapshot size as it goes."""
        self.var_status.set("Checking camera pictures... (this takes a moment)")
        threading.Thread(target=self._camera_picture_worker, daemon=True).start()

    def _camera_picture_worker(self):
        import nd_livecheck as LC
        import nd_sweep as SW
        # read-only snapshot of what we need; nothing here mutates shared state from this background thread
        mem_all = dict(self._settings().get("cam_live") or {})
        # the saved camera login lives in settings["device_logins"] (keyed by MAC), not db["sweep_status"]
        # (status only). Reading the wrong store meant the picture check never used a saved login either. (R-009)
        store = dict(self._settings().get("device_logins") or {})
        cams = [d for d in self.devices if d.get("online") and d.get("category") == core.CAT_CAM and d.get("ip")]
        checked = frozen = dark = 0
        updates = {}                               # mac -> new cam_live entry, applied on the Tk thread at the end
        for d in cams:
            mac, ip = d.get("mac", ""), d["ip"]
            auth = SW.saved_get(store, mac)
            mem = mem_all.get(mac) or {}
            urls = [mem["url"]] if mem.get("url") else [f"http://{ip}{p}" for p in LC.SNAPSHOT_PATHS]
            a = b""
            used = ""
            for u in urls:
                a = LC.fetch(u, auth=auth)
                if len(a) >= 800:
                    used = u
                    break
            if not used:
                continue                           # this camera has no reachable HTTP snapshot - skip quietly
            time.sleep(3)
            b = LC.fetch(used, auth=auth)
            bk = CF.camera_baseline_key(time.localtime().tm_hour)  # night IR frames are small: own baseline
            r = LC.compare(a, b, baseline_bytes=mem.get(bk, 0))
            if r["status"] != "ok":
                # CONFIRM before alerting: many cameras cache their snapshot for a few seconds, and one small
                # frame is often just a moment of dark. Take one more frame later; alert only if it agrees.
                time.sleep(12)
                c = LC.fetch(used, auth=auth)
                r2 = LC.compare(b, c, baseline_bytes=mem.get(bk, 0))
                if r2["status"] != r["status"]:
                    r = r2 if r2["status"] == "ok" else {**r2, "status": "unconfirmed"}
            checked += 1
            name = d.get("name") or d.get("hostname") or ip
            entry = {k: v for k, v in mem.items() if k in ("base", "base_n")}
            entry["url"] = used
            if r["status"] == "ok":
                entry[bk] = LC.update_baseline(mem.get(bk, 0), r["size"])
                updates[mac] = entry
            elif r["status"] == "unconfirmed":
                updates[mac] = entry                   # the two looks disagreed: no alert, baseline untouched
            else:
                entry[bk] = mem.get(bk, 0) or r["size"]
                updates[mac] = entry
                if r["status"] == "frozen":
                    frozen += 1
                elif r["status"] == "dark":
                    dark += 1
                self.q.put(("call", lambda rr=r, nm=name, p=ip:
                            self._raise_alert(rr["sev"], f"Camera {nm} ({p}): {rr['detail']} (seen again on a second look 12 s later)", [], "Camera picture")))
        self.q.put(("call", lambda u=updates, ck=checked, fz=frozen, dk=dark: self._camera_picture_done(u, ck, fz, dk)))

    def _camera_picture_done(self, updates, checked, frozen, dark):
        """On the Tk thread: merge the learned snapshot baselines into settings and show the result - so the
        settings file is only ever written from one thread."""
        self._settings().setdefault("cam_live", {}).update(updates)
        self._save_settings()
        self.var_status.set(
            f"Camera pictures: checked {checked}, {frozen} frozen, {dark} possibly covered."
            + ("" if checked else " (no camera exposed an HTTP snapshot - set a snapshot URL to use this.)"))

    def _daily_report_now(self):
        path, _ = self._make_daily_report(open_after=True)
        self.var_status.set(f"Daily report saved: {path}" if path else "Could not save the report.")

    def _auto_daily_report(self):
        """Once per day, write yesterday's report automatically (nothing pops up; it just lands in the folder)."""
        today = time.strftime("%Y-%m-%d")
        if self._settings().get("last_report_day") == today:
            return
        self._settings()["last_report_day"] = today
        self._save_settings()
        y = time.strftime("%Y-%m-%d", time.localtime(time.time() - 86400))
        try:
            self._make_daily_report(day=y, save=True)
        except Exception:  # noqa: BLE001
            pass

    def _teach_brain(self):
        """Paste guidance (lines like 'TEACH kind=gw_flap: router keeps dropping arp') and the brain learns to
        recognise those - and look-alike - problems next time."""
        w = tk.Toplevel(self)
        w.title("Teach the brain")
        w.geometry("640x420")
        ttk.Label(w, text="Paste what Claude replied to your daily report. Lines like\n"
                          "   TEACH kind=gw_flap: router keeps dropping for seconds, arp conflict\n"
                          "teach the brain to recognise that problem (and ones worded like it) next time.",
                  justify="left").pack(anchor="w", padx=10, pady=8)
        txt = text_box(w)
        txt.configure(height=14)
        import nd_brain as BR

        def learn():
            exs = BR.parse_teach(txt.get("1.0", "end"))
            n = BR.teach(self._brain(), exs)
            self._save_settings()
            messagebox.showinfo("Teach the brain", f"Learned {n} example(s)." if n else
                                "No 'TEACH kind=...: ...' lines found. Check the format.")
            if n:
                w.destroy()
        bar = ttk.Frame(w)
        bar.pack(fill="x", padx=10, pady=6)
        ttk.Button(bar, text="Learn these", style="Big.TButton", command=learn).pack(side="left")
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")

    def _health_log(self, source, level, text):
        """One line per check / problem in Documents/NetworkDoctor Reports/health-log-YYYY-MM.csv (opens in Excel)."""
        try:
            os.makedirs(core.REPORT_DIR, exist_ok=True)
            p = os.path.join(core.REPORT_DIR, time.strftime("health-log-%Y-%m.csv"))
            new = not os.path.exists(p)
            with open(p, "a", newline="", encoding="utf-8-sig" if new else "utf-8") as f:
                w = csv.writer(f)
                if new:
                    w.writerow(["Time", "Check", "Level", "Result"])
                w.writerow([time.strftime("%Y-%m-%d %H:%M:%S"), source, level, text])
        except Exception:
            pass

    def open_health_log(self):
        p = os.path.join(core.REPORT_DIR, time.strftime("health-log-%Y-%m.csv"))
        if not os.path.exists(p):
            messagebox.showinfo(APP, "No health log yet - it starts with the first automatic check.")
            return
        try:
            if core.IS_WIN:
                os.startfile(p)
            else:
                subprocess.Popen(["open" if core.IS_MAC else "xdg-open", p])
        except Exception as e:
            messagebox.showerror(APP, str(e))

    def _popup(self, sev, text):
        """Queue an alert for the pop-up window. 8.20 (Rakesh, 11 Dec: "Pop up are also flickering till now"):
        every alert used to rebuild, raise and beep the window on its own, so a check that raised ten alerts made
        it flash ten times, and an alert read again from an old report popped again every check. Now the same
        alert pops at most once in 30 minutes, and everything raised close together is shown in ONE refresh."""
        # Rakesh, 24 Dec: respect permanent per-title mutes - never show the window either.
        try:
            if self._title_muted(text):
                return
        except Exception:
            pass
        now = time.time()
        seen = getattr(self, "_popup_seen", None)
        if seen is None:
            seen = self._popup_seen = {}
        key = re.sub(r"\d+", "#", text)[:200]          # "12 failed logins" and "13 failed logins" are one alert
        if now - seen.get(key, 0) < 1800:
            return
        seen[key] = now
        if len(seen) > 500:
            for k in [k for k, t in seen.items() if now - t > 1800]:
                seen.pop(k, None)
        self.alert_lines.append((time.strftime("%H:%M:%S"), sev, text))
        self.alert_lines = self.alert_lines[-40:]
        if getattr(self, "_popup_due", False):
            return                                        # a refresh is already on its way
        self._popup_due = True
        try:
            self.after(2000, self._popup_show)
        except Exception:  # noqa: BLE001 - no Tk loop (tests): show now
            self._popup_show()

    def _popup_show(self):
        self._popup_due = False
        w = self.alert_win
        if w is None or not w.winfo_exists():
            w = self.alert_win = tk.Toplevel(self)
            w.title("Network Doctor - alert")
            w.geometry("760x400")
            try:
                w.attributes("-topmost", True)
            except Exception:
                pass
            bar = ttk.Frame(w, padding=6)
            bar.pack(fill="x", side="bottom")

            def show(tab):
                self.deiconify()
                self.lift()
                self.show_tab(tab)
                if tab == "rca":
                    self.run_rca()
                w.destroy()

            def mute_and_close(hours, level=None):
                self._set_mute(hours, level)
                w.destroy()
            def trouble():
                # Troubleshoot the alert this window is showing (the newest line), not just "the newest open alert
                # in the log" - that one may be unrelated, or there may be none (already auto-fixed, a pop-up-only
                # warning), and then the button did nothing at all (Rakesh, 14 Dec).
                latest = self.alert_lines[-1] if self.alert_lines else None
                show("alerts")
                self.alerts_tab.open_latest(latest[2] if latest else None, latest[1] if latest else "warning")
            ttk.Button(bar, text="Troubleshoot", style="Big.TButton", command=trouble).pack(side="left")
            ttk.Button(bar, text="All alerts / export", command=lambda: show("alerts")).pack(side="left", padx=6)
            ttk.Button(bar, text="Root cause", command=lambda: show("rca")).pack(side="left")
            # `text` is NOT in scope here (this is _popup_show, not _popup) - referencing it raised NameError, which
            # aborted the build AFTER the button bar was packed but BEFORE the text area was created, leaving the
            # blank pop-up with only the three buttons (Rakesh, 14 Dec: "blank alert pop up is still showing"). Use
            # the newest queued alert line instead.
            _latest_text = (self.alert_lines[-1][2] if self.alert_lines else "") or ""
            if "torrent" in _latest_text.lower():
                def torrent():
                    w.destroy()
                    self.show_tab("tools")
                    self.tools.show("guard")
                    for k, v in self.tools.g.items():
                        v.set(k == "torrent")
                    self.tools._guard_make()
                ttk.Button(bar, text="Block torrents...", style="Big.TButton", command=torrent).pack(side="left",
                                                                                                    padx=6)
            mb = ttk.Menubutton(bar, text="Mute...")
            mm = tk.Menu(mb, tearoff=0)
            _quiet = tk.BooleanVar(value=self.alert_quiet)
            mm.add_checkbutton(label="Quiet mode - only major issues pop up (stays on after updates)",
                               variable=_quiet, command=lambda: self._set_quiet(_quiet.get()))
            mm.add_separator()
            mm.add_command(label="1 hour (everything)", command=lambda: mute_and_close(1))
            mm.add_separator()
            mm.add_command(label="1 day - only serious issues alert",
                           command=lambda: mute_and_close(24, "critical"))
            mm.add_command(label="3 days - only serious issues alert",
                           command=lambda: mute_and_close(72, "critical"))
            mm.add_command(label="7 days - only serious issues alert",
                           command=lambda: mute_and_close(168, "critical"))
            mm.add_separator()
            # Rakesh, 24 Dec: 'no option for make this type of alert remove permanently which need
            # not do anything special'. Per-ALERT-TITLE permanent mute - closes the window and
            # never raises this exact alert title again, no matter how often it triggers.
            mm.add_command(label="Never show this type of alert again",
                           command=lambda: (self._mute_title_forever(
                               [{"title": l[2]} for l in self.alert_lines]), w.destroy()))
            mm.add_separator()
            mm.add_command(label="Turn mute off", command=lambda: (self._unmute(), w.destroy()))
            mb["menu"] = mm
            mb.pack(side="right")
            ttk.Button(bar, text="Close", command=w.destroy).pack(side="right", padx=6)
            ttk.Button(bar, text="Clear all alerts",
                       command=lambda: (self.clear_all_alerts(), w.destroy())).pack(side="right", padx=6)
            self.alert_txt = text_box(w)
        # The text area must exist AND still belong to this window; if the window was rebuilt or the widget was
        # destroyed, recreate it - otherwise the popup renders blank (Rakesh, 12 Dec: a blank Troubleshoot window).
        t = getattr(self, "alert_txt", None)
        try:
            ok = t is not None and t.winfo_exists() and t.winfo_toplevel() is w
        except Exception:  # noqa: BLE001
            ok = False
        if not ok:
            self.alert_txt = t = text_box(w)
        t.configure(state="normal")
        t.delete("1.0", "end")
        if not self.alert_lines:
            t.insert("end", "No new problems right now.\n", "h1")
            t.insert("end", "This window shows new alerts as they happen. Use the buttons below to open the full "
                            "Alerts list or Root cause.\n", "mute")
            t.configure(state="disabled")
            try:
                w.deiconify(); w.lift()
            except Exception:  # noqa: BLE001
                pass
            return
        t.insert("end", "New network problems\n", "h1")
        shown = 0
        for ts, sv, tx in reversed(self.alert_lines):
            # Guard EACH line: one odd alert must never abort the fill and leave a blank pop-up (Rakesh, 14 Dec:
            # "why am I seeing the blank alert pop up"). A line that can't be explained is still shown as plain text.
            try:
                r = AL.explain(tx, sv, self.lip, self.gw, getattr(self, "net", ""))
            except Exception:  # noqa: BLE001
                r = {"prio_text": "alert", "prio": 3, "fix": ""}
            try:
                t.insert("end", f"{ts}  ", "mute")
                t.insert("end", (r.get("prio_text") or "alert").upper() + "  ",
                         "crit" if r.get("prio", 3) <= 2 else "warn")
                t.insert("end", (tx or "") + "\n")
                fx = (r.get("fix") or "").replace("(the button below)", "(Troubleshoot)").replace("(button below)", "(Troubleshoot)")
                if fx:
                    t.insert("end", "      Fix: " + fx + "\n", "mute")
                shown += 1
            except Exception:  # noqa: BLE001
                continue
        if not shown:
            t.insert("end", "A new alert came in - open the Alerts list below to see it.\n", "mute")
        t.configure(state="disabled")
        try:
            w.deiconify()
            w.lift()
            if core.IS_WIN:
                import winsound
                winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
            else:
                self.bell()
        except Exception:
            pass

    # ---- start with Windows / at Mac login (keeps the 24/7 checks running after a restart)
    def _launch_cmd(self):
        if getattr(sys, "frozen", False):
            return [sys.executable, "--minimized"]
        exe = sys.executable
        if core.IS_WIN and exe.lower().endswith("python.exe"):
            exe = exe[:-10] + "pythonw.exe"
        return [exe, os.path.abspath(__file__), "--minimized"]

    def _plist_path(self):
        return os.path.join(os.path.expanduser("~"), "Library", "LaunchAgents", self.PLIST_ID + ".plist")

    def _autostart_enabled(self):
        try:
            if core.IS_WIN:
                r = subprocess.run(["schtasks", "/Query", "/TN", self.TASK_NAME], capture_output=True,
                                   stdin=subprocess.DEVNULL, creationflags=0x08000000)
                return r.returncode == 0
            if core.IS_MAC:
                return os.path.exists(self._plist_path())
            return os.path.exists(core.LINUX_AUTOSTART_FILE)  # Linux: an XDG autostart .desktop entry
        except Exception:
            pass
        return False

    def toggle_autostart(self):
        on = self.var_autostart.get()
        ok, err = True, ""
        try:
            if core.IS_WIN:
                if on:  # Task Scheduler, highest privileges: starts at login without a UAC prompt
                    tr = subprocess.list2cmdline(self._launch_cmd())
                    cmd = ["schtasks", "/Create", "/TN", self.TASK_NAME, "/SC", "ONLOGON", "/RL", "HIGHEST",
                           "/DELAY", "0000:30", "/TR", tr, "/F"]
                else:
                    cmd = ["schtasks", "/Delete", "/TN", self.TASK_NAME, "/F"]
                r = subprocess.run(cmd, capture_output=True, text=True, stdin=subprocess.DEVNULL,
                                   creationflags=0x08000000, errors="replace")
                ok, err = r.returncode == 0, (r.stderr or r.stdout).strip()
            elif core.IS_MAC:
                p = self._plist_path()
                if on:
                    os.makedirs(os.path.dirname(p), exist_ok=True)
                    args = "".join(f"<string>{html.escape(a)}</string>" for a in self._launch_cmd())
                    with open(p, "w", encoding="utf-8") as f:
                        f.write('<?xml version="1.0" encoding="UTF-8"?>\n'
                                '<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" '
                                '"http://www.apple.com/DTDs/PropertyList-1.0.dtd">\n<plist version="1.0"><dict>'
                                f"<key>Label</key><string>{self.PLIST_ID}</string>"
                                f"<key>ProgramArguments</key><array>{args}</array>"
                                "<key>RunAtLoad</key><true/></dict></plist>\n")
                elif os.path.exists(p):
                    os.remove(p)
            else:  # Linux: an XDG autostart .desktop entry - every desktop environment honours it, no root needed
                if on:
                    os.makedirs(core.LINUX_AUTOSTART_DIR, exist_ok=True)
                    with open(core.LINUX_AUTOSTART_FILE, "w", encoding="utf-8") as f:
                        f.write(core.linux_autostart_entry(self._launch_cmd()))
                elif os.path.exists(core.LINUX_AUTOSTART_FILE):
                    os.remove(core.LINUX_AUTOSTART_FILE)
        except Exception as e:
            ok, err = False, str(e)
        if not ok:
            self.var_autostart.set(not on)
            hint = "\n\nRestart Network Doctor as Administrator and try again." if core.IS_WIN and not core.is_admin() else ""
            messagebox.showerror(APP, f"Could not change the start-up setting: {err}{hint}")
        elif on:
            self.var_status.set("Network Doctor will start automatically (minimised) when you log in.")

    def _on_close_button(self):
        if (self._interval(self.var_quick_min) or self._interval(self.var_full_min)) and not messagebox.askyesno(
                APP, "Closing Network Doctor stops the automatic loop / conflict checks and the live monitor.\n\n"
                     "Close anyway?\n\n(No = keep it running minimised)"):
            self.iconify()
            return
        self._close()

    # ---------------------------------------------------------------- critical-device watch
    WATCH_EVERY = 30   # seconds between pings
    WATCH_FAILS = 3    # missed rounds before "down" (about 1.5 minutes)
    CAM_DOWN_MINS = 15  # a camera / NVR must be silent this long before we cry wolf (survives reboots/blips)
    WATCH_LATENCY_MS = 150    # a LAN device answers in a few ms; sustained triple digits means real trouble
    WATCH_LATENCY_STREAK = 10  # consecutive slow rounds (5 min) before "high latency" fires - ignores one slow reply

    def watch_now(self):
        self.watch_wake.set()

    def _watch_targets(self):
        by_mac = {d["mac"]: d for d in list(self.devices) if d.get("mac")}
        hist = self.db.get("devices") or {}
        out = {}
        for mac, t in T.watched(self.db).items():
            # A critical device (router / NVR / DVR / camera) has a FIXED hardware MAC - it is never a randomized
            # MAC. If a watched entry's MAC is now randomized, a roaming PHONE has taken that device's old name/IP
            # (Rakesh, 9 Dec: a phone on .13 was alerting as "Office NVR"). Never watch a phone as a critical
            # device - it produces false "not answering" alerts and can't be the real NVR.
            if core.is_random_mac(mac):
                continue
            d = by_mac.get(mac) or {}
            ip = d.get("ip") or (hist.get(mac) or {}).get("ip")
            if ip:
                out[mac] = (t.get("name") or d.get("name") or ip, ip, t.get("parent", ""))
        # Auto-watch every camera / NVR / DVR that's online (on by default), so any one going offline for
        # 15+ min raises a critical alert - the "all cameras live 24x7" check. Explicit watches keep priority.
        self._auto_cam = set()
        if self._settings().get("watch_cameras", True) and not self._offline_mode():
            for mac, d in by_mac.items():
                if mac in out or not d.get("online") or not d.get("ip"):
                    continue
                # A real camera/NVR/DVR has a fixed MAC - never auto-watch a randomized-MAC device as one (that's
                # a phone that was mis-categorised), so it can't raise a false "Camera/NVR OFFLINE" alert.
                if core.is_random_mac(mac):
                    continue
                if core.CAT_CAM in str(d.get("category", "")):   # covers both cameras and NVR/DVR
                    out[mac] = (d.get("name") or d["ip"], d["ip"], "")
                    self._auto_cam.add(mac)
        return out

    @staticmethod
    def _watch_ping(ip):
        for _ in range(2):
            t = NT.ping_times(core.run(core.ping_cmd(ip, 1000), 5))
            if t:
                return t[0]
        return None

    def _camera_selfheal(self, mac, old_ip, name):
        """A watched camera stopped answering. Before alerting, check whether it simply changed IP (same MAC):
        find that MAC on the network again (ARP table, then broadcast discovery) and, if it's at a new IP, move
        the watch there silently. Only if the MAC can't be found anywhere does the 15-min alert go ahead."""
        macU = (mac or "").upper()

        def work():
            found = ""
            try:
                for ip, m in core.os_arp_table().items():
                    if (m or "").upper() == macU and ip != old_ip:
                        found = ip
                        break
            except Exception:  # noqa: BLE001
                pass
            if not found:
                try:
                    import nd_poecheck as _PC
                    for cam in _PC.discover(timeout=3.0):
                        if (cam.get("mac") or "").upper() == macU and cam.get("ip"):
                            found = cam["ip"]
                            break
                except Exception:  # noqa: BLE001
                    pass
            self.q.put(("call", lambda: self._selfheal_done(mac, old_ip, found, name)))

        threading.Thread(target=work, daemon=True).start()

    def _selfheal_done(self, mac, old_ip, new_ip, name):
        st = self.watch_state.get(mac)
        if st is not None:
            st["healing"] = False
        if not new_ip or new_ip == old_ip:
            return                                  # truly unreachable - let the 15-min timer alert
        for d in self.devices:                      # camera just moved IP: update it everywhere, reconnect quietly
            if d.get("mac") == mac:
                d["ip"] = new_ip
        h = (self.db.get("devices") or {}).get(mac)
        if h:
            h["ip"] = new_ip
        if st is not None:
            st["ip"], st["fails"], st["down_since"] = new_ip, 0, None
        self.alerts_active.pop(f"watch:{mac}", None)
        self._log_event("info", f"Self-healed: {name} changed IP {old_ip} -> {new_ip}, reconnected - no alert",
                        "Device watch")

    def _watch_loop(self):
        """Background thread: pings the watched devices and hands the results to the window."""
        time.sleep(5)
        while self.alive:
            try:
                targets = self._watch_targets()
                if targets:
                    items = list(targets.items())
                    pool = threading.BoundedSemaphore(16)
                    res = {}

                    # pool/res bound per round: a ping that outlived join(10) used to write into the NEXT round's
                    # results (late-binding closure), showing a stale up/down for that device
                    def one(mac, ip, pool=pool, res=res):
                        with pool:
                            res[mac] = self._watch_ping(ip)
                    ths = [threading.Thread(target=one, args=(m, v[1]), daemon=True) for m, v in items]
                    for th in ths:
                        th.start()
                    for th in ths:
                        th.join(10)
                    self.q.put(("watch", targets, dict(res)))
            except Exception:
                pass
            self.watch_wake.wait(self.WATCH_EVERY)
            self.watch_wake.clear()

    def _on_watch(self, targets, res):
        now = time.time()
        for mac in list(self.watch_state):
            if mac not in targets:
                self.watch_state.pop(mac, None)
                self.alerts_active.pop(f"watch:{mac}", None)
        tags = T.tags_of(self.db)
        names = {d.get("mac"): d.get("name") or d.get("ip") for d in self.devices if d.get("mac")}
        for mac, (name, ip, parent) in targets.items():
            st = self.watch_state.setdefault(mac, {"fails": 0, "down_since": None, "downs": 0, "rtt": None,
                                                   "hist": deque(maxlen=24 * 3600 // self.WATCH_EVERY)})
            st["name"], st["ip"] = name, ip
            rtt = res.get(mac)
            st["hist"].append((now, rtt is not None))
            if rtt is not None:
                st["rtt"] = rtt
                if st["down_since"]:
                    mins = (now - st["down_since"]) / 60
                    self.alerts_active.pop(f"watch:{mac}", None)
                    # Also close the alert in the LOG (the list the user sees). Popping alerts_active only
                    # cleared the in-memory tracker, so the "not answering" alert stayed open forever after the
                    # device came back (Rakesh, 24 Nov). The alert title is "name (OLD ip)", so match by the
                    # device NAME and its MAC - both survive an IP change, which the old-IP text would not.
                    did = False
                    for word in ("answering", "offline", "responding", "OFFLINE"):
                        if name and self.alert_log.resolve_matching(word, name, delete=True):
                            did = True
                        if mac and self.alert_log.resolve_matching(word, mac, delete=True):
                            did = True
                        if ip and self.alert_log.resolve_matching(word, ip, delete=True):
                            did = True
                    if did:
                        self.alert_log.save()
                        self.q.put(("call", self._refresh_alerts))
                    self._log_event("info", f"Back up: {name} ({ip}) answers again after {mins:.0f} min", "Device watch")
                    st["last_down"] = st["down_since"]
                    st["down_since"] = None
                st["fails"] = 0
                st["bad_rtt"] = T.latency_streak(st.get("bad_rtt", 0), rtt, self.WATCH_LATENCY_MS)
                if st["bad_rtt"] == self.WATCH_LATENCY_STREAK:
                    mins = self.WATCH_LATENCY_STREAK * self.WATCH_EVERY // 60
                    title = f"High latency to {name} ({ip}): {rtt:.0f} ms for {mins} min"
                    self._raise_alert("warning", title,
                                      [f"Usually a few ms on a LAN - check its cable or Wi-Fi signal, a switch "
                                       "port, or something on it saturating the network; if it's a stale ARP/DNS "
                                       "entry, PC fix script's 'Renew the IP and clear old address caches' can help"],
                                      "Device watch")
            else:
                st["fails"] += 1
                is_cam = mac in getattr(self, "_auto_cam", set())
                need = max(self.WATCH_FAILS, int(self.CAM_DOWN_MINS * 60 / self.WATCH_EVERY)) if is_cam \
                    else self.WATCH_FAILS
                # SELF-HEAL first: a camera that stops answering has usually just changed IP. Early in the
                # outage, re-find it by MAC and move the watch to its new IP silently - only alert if that fails.
                if is_cam and st["fails"] == 3 and not st.get("healing") and not st["down_since"]:
                    st["healing"] = True
                    self._camera_selfheal(mac, ip, name)
                if st["fails"] >= need and not st["down_since"] and not self._offline_mode():
                    st["down_since"] = now - (need - 1) * self.WATCH_EVERY
                    st["downs"] += 1
                    title = (f"Camera/NVR OFFLINE {self.CAM_DOWN_MINS}+ min: {name} ({ip}) - not recording!"
                             if is_cam else f"Critical device not answering: {name} ({ip})")
                    pname = (tags.get(parent, {}).get("name") or names.get(parent)) if parent else ""
                    same = [v["name"] for m, v in self.watch_state.items() if m != mac and v.get("down_since")
                            and parent and (tags.get(m, {}).get("parent") == parent)]
                    hint = (f"also down behind {pname}: {', '.join(same)} - check {pname} and its uplink" if same else
                            f"connected to {pname} - check its power, cable and that switch port" if pname else
                            "check its power and cable; tag where it is connected so the map shows the path")
                    self.alerts_active[f"watch:{mac}"] = {"title": title, "sev": "critical", "first": now,
                                                          "last": now, "source": "Device watch"}
                    self._raise_alert("critical", title, [hint], "Device watch")
        down_since = {v["name"]: v["down_since"] for v in self.watch_state.values() if v.get("down_since")}
        cluster = T.mass_disconnect(down_since, now)
        if cluster and now - self._mass_cool > 900 and not self._offline_mode():  # not when offline on purpose
            self._mass_cool = now
            title = f"Possible shared failure: {len(cluster)} watched devices went offline within a few minutes"
            self._raise_alert("critical", title,
                               [f"{', '.join(cluster)} - check what they share (same switch, AP, power strip, or "
                                "a router / firmware restart) rather than fixing each one separately"],
                               "Device watch")
        self._auto_label()
        try:
            if self.nav.current() == "t_watch":
                self.tools.refresh_watch()
            if self.nav.current() == "map" and any(v.get("down_since") for v in self.watch_state.values()):
                self.map.redraw()
        except Exception:
            pass

    def _new_devices(self, macs):
        """New MAC addresses since the earlier scans (listed in Problems by the scan engine): a note and a pop-up.
        Named per category too ('6 CCTV cameras, 2 Phones') so a count change is explained, not just a number."""
        if not macs:
            return
        allnew = [d for d in self.devices if d.get("mac") in set(macs)]
        for d in allnew:
            d.setdefault("notes", []).append("NEW on the network")      # note on every new device (shown in list)
        # but only ALERT for devices worth noticing - a new phone joining the Wi-Fi is normal and was noise.
        news = [d for d in allnew if d.get("category") not in (core.CAT_PHONE, core.CAT_IOT)]
        if not news:
            return
        items = [f"{d.get('name') or '-'}  {d.get('ip')}  {d.get('mac')}  {d.get('vendor') or ''}  ({d.get('category')})"
                 + ("  random MAC" if d.get("random") else "") for d in news]
        by = core.breakdown_text(news)
        txt = f"{len(news)} new device(s) on the network" + (f" ({by})" if by else "") + ": " + \
            "; ".join(i.split("  (")[0] for i in items[:4]) + (f" and {len(items) - 4} more" if len(items) > 4 else "")
        self._health_log("Full scan", "info", txt)
        self._record_alert("warning", txt, "Full scan")
        if self.mon:
            self.mon.event("info", "Auto check", txt, "auto")
        if self._settings().get("alert_new", True) and self._may_popup("warning"):
            self._popup("warning", txt)

    def _auto_sweep(self):
        """After every scan: each device that has a remembered login is asked once with exactly that login
        (nothing typed, nothing guessed). What it answers goes to the Inventory; a refused login (password
        changed) or a camera / recorder that stopped responding becomes an alert at once."""
        import nd_sweep as SW
        st = self._settings()
        if not st.get("sweep_remember", True) or getattr(self, "_auto_sweep_busy", False):
            return
        if self._offline_mode():          # disconnected on purpose: don't flag remembered devices as "down"
            return
        page = getattr(self, "sweep_tab", None)
        if page is not None and page.running:
            return
        store = st.setdefault("device_logins", {})
        saved = SW.saved_all(store)
        if not saved:
            return
        devices = list(self.devices)
        targets = SW.auto_targets(devices, saved)
        self._auto_sweep_busy = True
        sw = SW.Sweep([], saved=saved)

        def work():
            results = []
            try:
                results = sw.run(targets) if targets else []
            except Exception:
                pass
            self.q.put(("call", lambda: done(results)))

        def done(results):
            self._auto_sweep_busy = False
            for mac in sw.stale:                      # refused: forget it, so it is never sent again
                store.pop(mac, None)
            if sw.stale:
                self._save_settings()
            if not hasattr(self, "_login_fail_streaks"):
                self._login_fail_streaks = {}             # device -> consecutive login-probe failures (busy-camera guard)
            findings = SW.auto_findings(results, devices, set(saved), streaks=self._login_fail_streaks)
            now, seen = time.time(), set()
            for sev, text in findings:
                key = "login_check:" + text
                seen.add(key)
                self._health_log("Login check", sev, text)
                if key in self.alerts_active:           # still the same problem: count it, no second pop-up
                    self.alerts_active[key]["last"] = now
                    self._record_alert_plain(sev, text, "Login check")
                else:
                    self.alerts_active[key] = {"title": text[:80], "sev": sev, "first": now, "last": now,
                                               "source": "Login check"}
                    self._raise_alert(sev, text, [], "Login check")
            for key in [k for k in self.alerts_active if k.startswith("login_check:") and k not in seen]:
                self.alerts_active.pop(key, None)       # fixed: a new occurrence pops up again
            if page is not None:
                for r in results:
                    try:
                        page._save_result(r)
                    except Exception:
                        pass
                page.show_auto(results, findings)
        threading.Thread(target=work, daemon=True).start()

    def _diagnose_offline(self, hist, cat):
        """A short human reason for why this device is offline right now, as best we can tell from
        a quick live check. Runs lightweight probes on the main thread (each with a very short
        timeout) so the scan loop never stalls waiting on an unreachable device.

        Returns one of:
          - 'ARP replies but no ping' - the device is still on the switch but its OS/service is wedged
          - 'no ARP, no ping'         - the device is powered off, cable out, or on a different VLAN
          - 'gateway unreachable'     - the whole subnet is down, not just this device
          - 'reachable now'           - it came back between the scan and this check (transient)
          - ''                        - couldn't tell (no IP on record)
        """
        ip = (hist or {}).get("ip", "")
        if not ip:
            return ""
        try:
            import subprocess as _sp, socket as _sock
            flags = ["-n", "1", "-w", "500"] if core.IS_WIN else ["-c", "1", "-W", "1"]
            r = _sp.run(["ping", *flags, ip], capture_output=True, timeout=3,
                        creationflags=0x08000000 if core.IS_WIN else 0)
            if r.returncode == 0:
                return "reachable now"
        except Exception:
            pass
        # Check if the gateway is up - if not, every device will look dead.
        try:
            gw = ".".join(ip.split(".")[:3] + ["1"])
            flags = ["-n", "1", "-w", "500"] if core.IS_WIN else ["-c", "1", "-W", "1"]
            g = _sp.run(["ping", *flags, gw], capture_output=True, timeout=3,
                        creationflags=0x08000000 if core.IS_WIN else 0)
            if g.returncode != 0:
                return "gateway unreachable (whole subnet down?)"
        except Exception:
            pass
        # ARP cache: if the MAC is still on the LAN switch we have a half-alive device.
        try:
            a = _sp.run(["arp", "-a", ip] if core.IS_WIN else ["arp", "-n", ip],
                        capture_output=True, timeout=3, text=True,
                        creationflags=0x08000000 if core.IS_WIN else 0)
            if a.returncode == 0 and ip in (a.stdout or "") and "incomplete" not in (a.stdout or "").lower():
                return "ARP replies but no ping - service wedged or firewall now blocks ICMP"
        except Exception:
            pass
        # Nothing came back on any probe; typical for power-off / unplugged / dead device.
        return "no ping, no ARP - likely powered off or cable unplugged"

    def _missing_devices(self, macs):
        """The other half of "new device(s) since the last scan": devices that answered last scan and don't
        now. Without this, a camera dropping off the network (power cut, cable pulled, it died) is invisible
        until someone notices the total is lower - the exact gap that made "32 yesterday, 40 today" unreadable."""
        # First, CLOSE any open "stopped answering" alert whose device is back online now. These alerts are
        # raised by _record_alert (not tracked in alerts_active), so the normal resolve loop never cleared
        # them - they stayed open forever after the device returned (Rakesh, 24 Nov). Match by MAC/IP in the
        # alert text, which is exactly what _record_alert wrote.
        online_now = [(d.get("mac"), d.get("ip")) for d in self.devices if d.get("online")]
        closed = False
        for mac, ip in online_now:
            for key in (mac, ip):
                if key and self.alert_log.resolve_matching("stopped answering", key, delete=True):
                    closed = True
        if closed:
            self.alert_log.save()
            self._refresh_alerts()
        if not macs:
            return
        if self._offline_mode():          # disconnected on purpose: remembered devices dropping off is expected
            return
        hist = self.db.get("devices") or {}
        gone = []
        for mac in macs:
            h = hist.get(mac) or {}
            cat = h.get("category", "")
            # Rakesh, 24 Dec: 'my online devices which are permanent in network like pc camera and
            # printers are getting offline ... not alert me'. Alert on infrastructure as before AND on
            # permanent PCs (first_seen 5+ days ago), which filters out laptop sleep / guest laptops.
            if cat not in core.FIXED_MAC_CATS and cat != core.CAT_PC:
                continue
            if cat == core.CAT_PC:
                # Permanence gate for PCs only: skip anything that isn't a long-settled PC to avoid
                # buzzing on every laptop lid-close.
                first = h.get("first_seen") or ""
                try:
                    import datetime as _dt
                    f = _dt.datetime.strptime(first[:16], "%Y-%m-%d %H:%M")
                    if (_dt.datetime.now() - f).days < 5:
                        continue
                except (ValueError, TypeError):
                    continue
            name = self.db.get("labels", {}).get(mac) or (h.get("names") or [""])[-1] or "-"
            # Diagnose WHY it's offline, as best we can from what the last scan saw. Rakesh, 24 Dec:
            # 'it can't find the reason'. We fire a lightweight ARP + ping check on the device's last
            # known IP; the specific failure mode (unreachable / responds but port 80 down / gateway
            # issue) becomes the alert's reason text so he isn't left guessing.
            reason = self._diagnose_offline(h, cat)
            gone.append({"category": cat, "name": name, "ip": h.get("ip", ""), "mac": mac,
                         "vendor": h.get("vendor", ""), "reason": reason})
        if not gone:
            return
        gmacs = {g["mac"] for g in gone}
        for d in self.devices:
            if d.get("mac") in gmacs:
                d.setdefault("notes", []).append("STOPPED ANSWERING since last scan")
        # Include the per-device reason (Rakesh, 24 Dec: 'it can't find the reason'). A compact format
        # so a 4-device drop still fits in one alert line: "CAM-01 192.168.1.42 (no ping - power/cable?)".
        items = [f"{g['name']} {g['ip']}" + (f" ({g.get('reason')})" if g.get('reason') else "") for g in gone]
        by = core.breakdown_text(gone)
        txt = f"{len(gone)} permanent device(s) stopped answering since the last scan" \
            + (f" ({by})" if by else "") + \
            ": " + "; ".join(items[:4]) + (f" and {len(items) - 4} more" if len(items) > 4 else "")
        self._health_log("Full scan", "info", txt)
        self._record_alert("warning", txt, "Full scan")
        if self.mon:
            self.mon.event("info", "Auto check", txt, "auto")
        if self._settings().get("alert_new", True) and self._may_popup("warning"):
            self._popup("warning", txt)

    # ---------------------------------------------------------------- phone link
    def toggle_share(self):
        on = self.var_share.get()
        self._settings()["share_enabled"] = on
        self._save_settings()
        self._ensure_share()

    def _ensure_phone_firewall(self):
        """Make sure Windows Firewall allows the phone app to reach this PC on TCP 8787.

        When direct remote access is ON (a router port-forward to this PC), the connection from the phone arrives
        from an INTERNET source address, not the office subnet - so a 'remoteip=localsubnet' rule silently drops it,
        and the phone can reach the PC on office Wi-Fi but NOT from outside. That was a real reason remote access
        failed even with a fixed public IP (Rakesh, 11 Dec). So: if direct remote is on, the TCP rule allows ANY
        remote IP (the app's token is still required on every call, so the open port is not an open door); otherwise
        it stays local-subnet only. UDP discovery is always LAN-only. Idempotent and self-healing; needs admin."""
        if not core.IS_WIN:
            return
        if not core.is_admin():
            # Not admin -> we can't add the rule, so the phone can't reach this PC. Say so plainly instead of failing
            # silently (Rakesh, 17 Dec: phone can't connect even on the same Wi-Fi) - the fix is to run as admin once.
            self.q.put(("call", lambda: self._log_event(
                "warning", "Phone can't connect: Windows Firewall port (TCP 8787) needs administrator to open. "
                "Restart Network Doctor as Administrator once (the firewall rule is then permanent).", "Phone link")))
            return
        name = "Network Doctor phone link"
        direct_on = bool(self._settings().get("remote_addr"))      # set when direct remote access is configured
        # Allow the whole private LAN, not only the exact subnet: a PC on 192.168.0.x and a phone on 192.168.1.x (or
        # a separate Wi-Fi SSID / guest range) are both "on the network" but a 'localsubnet' rule blocks the phone
        # (Rakesh, 17 Dec: not reachable even on the same network). 'any' when direct remote is on. The app's token is
        # still required on every call, so a wider firewall scope is not an open door.
        scope = "any" if direct_on else "10.0.0.0/8,172.16.0.0/12,192.168.0.0/16"
        try:
            # recreate the TCP rule each time with the right scope (delete-then-add), so turning direct remote on or
            # off actually widens/narrows it instead of being skipped because a rule already exists.
            core.run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}", "protocol=TCP",
                      f"localport={SH.HTTP_PORT}"], 10)
            core.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={name}", "dir=in",
                      "action=allow", "protocol=TCP", f"localport={SH.HTTP_PORT}", f"remoteip={scope}"], 10)
            disc = f"{name} discovery"
            if disc not in core.run(["netsh", "advfirewall", "firewall", "show", "rule", f"name={disc}"], 10):
                core.run(["netsh", "advfirewall", "firewall", "add", "rule", f"name={disc}", "dir=in",
                          "action=allow", "protocol=UDP", f"localport={SH.DISCOVERY_PORT}", "remoteip=localsubnet"], 10)
            self.q.put(("call", lambda: self._log_event(
                "info", "Windows Firewall rule for the phone app set (TCP %s, remote=%s)." % (SH.HTTP_PORT, scope),
                "Phone link")))
        except Exception:  # noqa: BLE001
            pass

    def _telemetry_toggle(self):
        if self.telemetry.locked:
            self.var_telemetry.set(True)  # locked: the checkbox cannot turn this off, only "Unlock" can
            return
        self.telemetry.set_enabled(self.var_telemetry.get())
        if self.var_telemetry.get():
            self._telemetry_save_url()  # commit whatever address is shown now (including the suggested default)

    def _telemetry_save_url(self):
        self.telemetry.set_admin_url(self.var_telemetry_url.get())

    def _telemetry_lock_refresh(self):
        locked = self.telemetry.locked
        self.var_telemetry.set(self.telemetry.enabled)
        self.chk_telemetry.configure(state="disabled" if locked else "normal")
        self.btn_telemetry_lock.configure(text="Unlock (admin)" if locked else "Lock (admin)")

    def _telemetry_lock_toggle(self):
        locked = self.telemetry.locked
        if not locked:
            if not messagebox.askyesno(APP, "Lock usage & crash reports ON for this PC?\n\nReporting switches on "
                                            "and the person using this PC cannot turn it off themselves - only "
                                            "someone sitting at this console can (Unlock). The Setup page keeps "
                                            "showing it is on and what gets sent; nothing is hidden."):
                return
            self._telemetry_save_url()  # commit whatever address is shown now, same as turning it on by hand
        self.telemetry.set_locked(not locked)
        self._telemetry_lock_refresh()

    def _dnsfilter_toggle(self):
        on = self.dns_filter_toggle(self.var_dnsfilter.get(), announce=True)
        self.var_dnsfilter.set(on)
        self._dnsfilter_info_refresh()

    def _dnsfilter_info_refresh(self):
        if not hasattr(self, "var_dnsfilter_info"):
            return
        if not self.dnsfilter:
            self.var_dnsfilter_info.set("off" if not self.var_dnsfilter.get() else "")
            return
        snap = self.dnsfilter.snapshot()
        if snap["queries"]:
            hit = snap.get("cache_hits", 0) * 100 // max(1, snap["queries"])
            up = snap.get("upstream_ms")
            self.var_dnsfilter_info.set(f"on - {snap['queries']:,} look-ups from {len(snap['clients'])} "
                                        f"device(s), {snap['blocked']:,} blocked, {hit}% from cache"
                                        + (f", internet DNS {up:.0f} ms" if up is not None else "")
                                        + (f", {snap['failed']:,} failed" if snap.get("failed") else ""))
        else:
            self.var_dnsfilter_info.set("on - no device uses this PC as its DNS server yet (set it on the router)")

    def _telemetry_preview(self):
        rep = self.telemetry.pending_report()
        win = tk.Toplevel(self)
        win.title("What would be sent right now")
        txt = tk.Text(win, width=80, height=24, font=("Consolas", 9), wrap="word")
        txt.pack(fill="both", expand=True)
        txt.insert("1.0", json.dumps(rep, indent=2))
        txt.configure(state="disabled")

    def _telemetry_send_now(self):
        self._telemetry_save_url()

        def work():
            ok, detail = self.telemetry.send_now()
            self.q.put(("call", lambda: messagebox.showinfo(APP, ("Sent." if ok else "Not sent: ") + detail)))
        threading.Thread(target=work, daemon=True).start()

    def enable_reports(self):
        """Lets PC fix scripts report back (also when the phone link is off). Returns the report key."""
        self._settings()["reports_enabled"] = True
        self._save_settings()
        self._ensure_share()
        return self._settings().setdefault("share", {}).get("report_key", "")

    def _agent_drop(self, name, offset, replace, body):
        """A PC agent delivered a piece of a report file over the phone-link port (server thread). Stored in the
        app's own data folder, which _endpoint_check already reads. A new or changed pc-<NAME>.json makes the
        next tick read the reports at once, so a freshly set-up PC shows within seconds, not after 5 minutes."""
        import nd_agentdrop
        code, ans = nd_agentdrop.accept(EP.reports_dir(self._settings().get("endpoint_dir") or ""),
                                        name, offset, replace, body)
        if code == 200 and str(name).startswith("pc-"):
            self._endpoint_t = 0
        return code, ans

    @staticmethod
    def _safe_dev(dev):
        import re as _re
        s = _re.sub(r"[^A-Za-z0-9._-]+", "_", str(dev or "phone")).strip("_") or "phone"
        return s[:48]

    def _phone_shots_dir(self):
        """Phone screen checks live in a 'phones' subfolder of the private dir - deliberately NOT alongside the
        PC screenshots, so the PC's own screenshot viewer never shows a child's phone screens (Rakesh, 20 Dec:
        phone functions belong only in his logged-in mobile app). The mobile API reads them from here."""
        import os as _os
        d = _os.path.join(EP.private_dir(self._settings().get("endpoint_dir") or ""), "phones")
        _os.makedirs(d, exist_ok=True)
        return d

    def _phone_shot_save(self, dev, data):
        import os as _os, time as _time
        d = self._phone_shots_dir()
        safe = self._safe_dev(dev)
        name = "shot-%s-%s.jpg" % (safe, _time.strftime("%Y%m%d-%H%M%S"))
        with open(_os.path.join(d, name), "wb") as f:
            f.write(data)
        # routine per-minute shots expire on their own via the same sweep the PC shots use; no special cap here.

    def _phone_shot_latest(self, dev):
        import os as _os, glob as _glob
        d = self._phone_shots_dir()
        safe = self._safe_dev(dev)
        shots = sorted(_glob.glob(_os.path.join(d, "shot-%s-*.jpg" % safe)))  # plaintext only; .enc stays locked
        return shots[-1] if shots else None

    def _phone_shot_list(self, dev):
        """Recent screen checks for a phone, newest first, so the admin app can glance back a few frames. Returns
        name + a readable time parsed from the PC-style filename (shot-<dev>-YYYYMMDD-HHMMSS.jpg)."""
        import os as _os, glob as _glob, re as _re
        d = self._phone_shots_dir()
        safe = self._safe_dev(dev)
        out = []
        for p in sorted(_glob.glob(_os.path.join(d, "shot-%s-*.jpg" % safe)), reverse=True)[:20]:
            name = _os.path.basename(p)
            m = _re.search(r"-(\d{8})-(\d{6})\.jpg$", name)
            at = ""
            if m:
                dt, tm = m.group(1), m.group(2)
                at = "%s-%s-%s %s:%s" % (dt[0:4], dt[4:6], dt[6:8], tm[0:2], tm[2:4])
            out.append({"name": name, "at": at})
        return out

    def _phone_shot_by_name(self, dev, name):
        """Serve one recent screen check by name, with the name validated so nothing outside this phone's own
        shots in the private folder can be read (no path traversal)."""
        import os as _os
        safe = self._safe_dev(dev)
        base = _os.path.basename(name or "")  # strip any path
        if not base.startswith("shot-%s-" % safe) or not base.endswith(".jpg") or "/" in (name or "") \
                or "\\" in (name or "") or ".." in base:
            return None
        p = _os.path.join(self._phone_shots_dir(), base)
        return p if _os.path.isfile(p) else None

    def _save_public_report(self):
        """Save the public HTTPS reporting address for remote laptops. Rejects anything that isn't a valid
        https:// (or http:// for a test) URL, so a bad value can never reach the agent's report.txt."""
        from tkinter import messagebox
        url = (self.var_pubrep.get() or "").strip().rstrip("/")
        st = self._settings()
        if not url:
            st["public_report_url"] = ""
            self._save_settings()
            self.var_pubrep_info.set("not set - remote laptops report only when on the office network")
            return
        if not DP._REPORT_URL.match(url):
            messagebox.showwarning(APP, "That address isn't valid. Use a full URL like "
                                   "https://nd.yourdomain.com (letters, numbers, dots, hyphens; https:// is "
                                   "strongly recommended for the internet).")
            return
        if url.lower().startswith("http://"):
            if not messagebox.askyesno(APP, "This is a plain http:// address, so the report key and all usage "
                                       "data would travel over the internet UNENCRYPTED - anyone in between can "
                                       "read them. Use https:// instead.\n\nSave it anyway?"):
                return
        st["public_report_url"] = url
        self._save_settings()
        self.var_pubrep_info.set("saved: " + url)
        self.var_status.set("Remote reporting address saved. New 1-file setups will include it; existing agents "
                            "pick it up at their next self-update.")

    def _test_public_report(self):
        """Check that the public address actually reaches this PC's reporting endpoint, so you find a wrong
        tunnel/port NOW, not after deploying to 30 laptops."""
        from tkinter import messagebox
        import urllib.request, urllib.error
        url = (self.var_pubrep.get() or "").strip().rstrip("/")
        if not DP._REPORT_URL.match(url):
            messagebox.showwarning(APP, "Enter a valid https:// address first.")
            return
        key = self._settings().setdefault("share", {}).get("report_key", "")

        def work():
            # Success means the request REACHED this PC's reporting endpoint - not that it was accepted. The app
            # answers a ping with no real report piece as HTTP 403 "not accepted" / 401 "not paired"; both prove the
            # tunnel/port-forward reaches the app (a wrong tunnel gives a connection error or a 502/1033 from
            # Cloudflare instead). So treat 200 and the app's own 401/403 as "reachable" (Rakesh, 16 Dec: the Test
            # button kept reporting a working tunnel as failed because the app rejected the keyless ping).
            try:
                req = urllib.request.Request(url + "/api/agent?name=__ping__.json&replace=1", data=b"",
                                             headers={"X-ND-Report": key}, method="POST")
                with urllib.request.urlopen(req, timeout=8) as r:
                    return (True, r.status)
            except urllib.error.HTTPError as e:  # the app answered, just refused the ping - still proves reachability
                if e.code in (401, 403):
                    return (True, e.code)
                return (False, "HTTP %s" % e.code)
            except Exception as e:  # noqa: BLE001
                return (False, str(e)[:160])

        def done(res):
            ok, info = res
            if ok:
                messagebox.showinfo(APP, "Reached Network Doctor on this PC through %s (HTTP %s). The tunnel works - "
                                    "remote agents pointed here with the report key will report in." % (url, info))
            else:
                messagebox.showwarning(APP, "Could not reach %s:\n%s\n\nCheck that the tunnel/port-forward points "
                                       "to this PC's port %d, and that it's HTTPS. The office firewall must allow "
                                       "it in." % (url, info, SH.HTTP_PORT))
        self._run_bg(work, done=done, busy="Testing the remote reporting address...")

    def _agent_report_route(self):
        """(addresses, key) the 1-file setup writes into the agent's report.txt: this PC's LAN address and its
        name, on the phone-link port. Also makes sure that port is listening from now on (reports_enabled), even
        with the phone link switched off. ([], "") when the port could not be opened."""
        import socket as _socket
        st = self._settings()
        if not st.get("reports_enabled"):
            st["reports_enabled"] = True
            self._save_settings()
        # Do NOT call _ensure_share() here: this can run on the share server's HTTP thread (the phone asked for the
        # setup file), and _ensure_share() reads self.var_share, a Tk variable, which raises off the main thread and
        # became a 500 on the phone's "Download setup" (Rakesh, 11 Dec). The share is already running whenever the
        # phone reaches this, so just use it; if it somehow isn't, start it from the MAIN thread via the queue.
        if not (self.share and self.share.running):
            try:
                self.q.put(("call", self._ensure_share))
            except Exception:  # noqa: BLE001
                pass
            return [], ""
        urls = []
        for host in (self.lip, _socket.gethostname()):
            u = f"http://{host}:{SH.HTTP_PORT}" if host else ""
            if u and DP._REPORT_URL.match(u) and u not in urls:
                urls.append(u)
        # A public HTTPS endpoint for REMOTE users, set in Setup > Remote reporting. Added LAST so office PCs use
        # the fast LAN route first and only remote PCs (which can't reach the LAN URLs) fall through to it (Rakesh,
        # 15 Dec: remote laptops must report over the internet).
        pub = str(st.get("public_report_url") or "").strip()
        if pub and DP._REPORT_URL.match(pub) and pub not in urls:
            urls.append(pub)
        return urls, st.setdefault("share", {}).get("report_key", "")

    def _ensure_share(self):
        on = self.var_share.get()
        need = on or self._settings().get("reports_enabled", False)
        if need and not (self.share and self.share.running):
            store = self._settings().setdefault("share", {})
            if getattr(self, "rd", None) is None:
                try:
                    import nd_remotedesktop
                    self.rd = nd_remotedesktop.RemoteDesktop()
                except Exception:  # noqa: BLE001
                    self.rd = None
            self.share = SH.ShareServer(APP, VERSION, self._snapshot, self._remote_cmd, store, self._save_settings,
                                        report_fn=lambda client, data: self.q.put(("pc_report", client, data)),
                                        auth=getattr(self, "accounts", None), agent_fn=self._agent_drop,
                                        want_fn=self._agent_want_token, rd=self.rd,
                                        shot_fn=self._phone_shot_save, shot_latest_fn=self._phone_shot_latest,
                                        shot_list_fn=self._phone_shot_list, shot_byname_fn=self._phone_shot_by_name)
            self.share.remote_enabled = bool(core.IS_PRO and self._settings().get("remote_enabled", False))
            self.share.remote_addr = (self._settings().get("remote_addr") or "").strip()   # phone refreshes this on LAN
            self._save_settings()
            if not self.share.start():
                if on:
                    self.var_share.set(False)
                messagebox.showerror(APP, "Phone link / PC reports could not start: " + (self.share.error or "?"))
                self.share = None
            else:
                # Make sure Windows Firewall lets the phone reach us. This runs EVERY time the share is (re)started,
                # not just once - because the firewall can be turned back on later (our own Fix-Security does that)
                # or the rule removed, which left the phone unable to connect even on the office Wi-Fi (Rakesh,
                # 9 Dec). Off the UI thread so a slow netsh never freezes the app.
                import threading
                threading.Thread(target=self._ensure_phone_firewall, daemon=True).start()
                # Lock the screenshots / monitoring-record folder to this Windows account only (Rakesh, 11 Dec),
                # and sweep anything already delivered into it. Off the UI thread (icacls can be slow).
                threading.Thread(target=self._secure_private_records, daemon=True).start()
        elif not need and self.share:
            self.share.stop()
            self.share = None
        if self.share:
            self.share.pairing_enabled = on
        self._share_label()

    def _apply_report(self, client, data, quiet=False):
        """A PC fix script reported: tag every adapter MAC of that PC with its computer name."""
        host = str(data.get("hostname") or "")[:40]
        user = str(data.get("user") or "")[:60]
        tags = T.tags_of(self.db)
        macs = []
        for a in data.get("adapters") or []:
            if not isinstance(a, dict):
                continue
            for key in ("mac", "permanent"):
                mac = core.norm_mac(str(a.get(key) or ""))
                if mac and not core.is_bad_mac(mac) and mac not in macs:
                    macs.append(mac)
        # Carry the PC's tag (owner/dept/serial/purchase...) across a rename or a new network card, keyed on the
        # agent's stable machine_id, and set the name to the current hostname (Rakesh, 15 Dec: Sanju's PC renamed
        # to FANAIR but its tag details did not follow). Falls back to the old behaviour when no machine_id.
        mid = str((data.get("hw") or {}).get("machine_id") or data.get("machine_id") or "")
        if mid:
            # Rename handling: by default a name change is recorded as a pending decision (shown in colour on
            # the Computers list with Keep-details / Edit options), not applied silently. Set "auto_rename_pc"
            # on to apply new names straight away and always keep the old details (Rakesh, 15 Dec).
            auto = bool(self._settings().get("auto_rename_pc"))
            T.carry_pc_tag(self.db, mid, macs, host, auto_rename=auto)
        for mac in macs:
            t = tags.get(mac, {})
            if not mid:
                T.set_tag(self.db, mac, name=None if t.get("name") else host)
            T.set_tag(self.db, mac, notes=None if t.get("notes") else f"user {user}" if user else None)
        links = []
        for a in data.get("adapters") or []:
            if isinstance(a, dict) and str(a.get("status", "")).lower() == "up" and not a.get("wifi"):
                try:
                    links.append({"name": str(a.get("name") or "")[:40], "speed": str(a.get("speed") or "")[:20],
                                  "bps": int(a.get("bps") or 0), "duplex": a.get("duplex") if isinstance(
                                      a.get("duplex"), bool) else None, "errors": int(a.get("errors") or 0)})
                except (TypeError, ValueError):
                    pass
        with core.DB_LOCK:
            self.db.setdefault("pc_reports", {})[host or client] = {
                "time": core.now_s(), "ip": client, "user": user, "os": str(data.get("os") or "")[:60], "macs": macs,
                "links": links[:6], "actions": [str(x)[:120] for x in (data.get("actions") or [])][:10],
                "hw": T.clean_hw(data.get("hw"))}
        core.save_db(self.db)
        acts = "; ".join(str(x) for x in (data.get("actions") or [])[:4])
        if not quiet and acts != "daily inventory report":
            self._log_event("info", f"PC fix script ran on {host} ({client}) - {acts}", "PC fix script")
        rx = T.REPORT_TITLES
        self.issues = [i for i in self.issues if not rx.search(i["title"])] + T.report_issues(self.db)
        self.fill_problems()
        self.after_tags_changed()

    def _share_label(self):
        sh = self.share
        if not sh or not sh.running:
            self.var_share_info.set("off")
            return
        if not sh.pairing_enabled:
            self.var_share_info.set(f"phone link off - accepting PC fix script reports on {self.lip}")
            return
        n = len(sh.phones())
        last = ""
        if sh.last_client and time.time() - sh.last_client[1] < 30:
            last = f"   |   phone {sh.last_client[0]} connected"
        warn = f"   ({sh.error})" if sh.error else ""
        self.var_share_info.set(f"Pairing code: {sh.code}    PC address: {self.lip}    Paired phones: {n}{last}{warn}")

    def new_share_code(self):
        if self.share:
            self.share.code = SH.ShareServer.new_code()
            self._share_label()

    def forget_phones(self):
        if not self.share:
            store = self._settings().get("share", {})
            store["phones"] = {}
            self._save_settings()
            return
        phones = self.share.phones()
        if phones and messagebox.askyesno(APP, f"Remove {len(phones)} paired phone(s)? They will need a new code."):
            for tok, _ in phones:
                self.share.forget(tok)
        self._share_label()

    # ---------------------------------------------------------------- phone app actions (phone-link thread)
    def _job(self, title, fn):
        """Runs fn() -> text in the background; the phone polls with action 'job'."""
        jobs = self.__dict__.setdefault("phone_jobs", {})
        jid = f"{int(time.time() * 1000)}"
        jobs[jid] = {"id": jid, "title": title, "done": False, "ok": None, "text": "", "t": time.time()}

        def work():
            try:
                text = fn()
                jobs[jid].update(done=True, ok=True, text=str(text or "done")[:20000])
            except Exception as e:
                jobs[jid].update(done=True, ok=False, text=f"{type(e).__name__}: {e}"[:2000])
        threading.Thread(target=work, daemon=True).start()
        for k in [k for k, v in jobs.items() if time.time() - v["t"] > 3600]:
            jobs.pop(k, None)
        return {"ok": True, "job": jid, "message": title + " started"}

    def _arp_fallback_block(self, d, mac, ip, on):
        """Router-agnostic internet block (nd_arpblock) for the "block"/"isolate" phone actions when no
        MikroTik login is saved - works on any router, but only ever cuts internet, never full LAN
        isolation (see nd_arpblock.py's module docstring for why). Always answers the same {ok, message}
        shape as _router_job() so callers do not need to care which path ran."""
        name = (d or {}).get("name") or mac
        if not on:
            was = self.arpblock.stop(ip)
            return {"ok": True, "message": f"Unblocked {name}." if was else f"{name} was not blocked."}
        if not self.arpblock.available():
            return {"ok": False, "message": "No router login is saved, and the LAN block needs administrator "
                                            "rights plus Npcap (Tools > \"Setup check - what is missing\" has "
                                            "'Get Npcap'). Either save a router login (Setup > Router login), "
                                            "or install Npcap and restart Network Doctor as Administrator."}
        category = (d or {}).get("category", "")
        why = AB.plan(category, ip, mac, DF.Defense(self._settings(), self.gw, getattr(self, "lip", "")))
        if why:
            return {"ok": False, "message": f"Not blocking {name}: {why}."}
        mins = (self._settings().get("defense") or {}).get("release_min", 60) or 0
        ok, msg = self.arpblock.start(ip, mac, name=name, minutes=mins)
        if not ok:
            return {"ok": False, "message": msg}
        self._health_log("LAN block", "info", f"Blocked internet of {name} ({ip}) - LAN method, no router login")
        until = f" for up to {mins} min" if mins else ""
        return {"ok": True, "message": f"Blocked internet of {name}{until} (LAN method, works without a router "
                                       "login - the local network is still reachable)."}

    def _router_job(self, title, script):
        c = self.router_client(ask=False)
        if not c:
            return {"ok": False, "message": "No router login is saved on the PC (Setup > Router login)."}

        def run():
            with c:
                err = c.run_script(script)
            self._health_log("Router", "warning" if err else "info", f"{title} (from the phone): {err or 'applied'}")
            if err:
                raise RuntimeError("the router refused it: " + err)
            return f"{title}: applied on the router."
        return self._job(title, run)

    def _dev_by(self, args):
        mac = core.norm_mac(str(args.get("mac") or "")) if args.get("mac") else ""
        ip = str(args.get("ip") or "")
        for d in list(self.devices):
            if mac and d.get("mac") == mac or not mac and ip and d.get("ip") == ip:
                return d
        return None

    def _remote_cmd(self, name, args=None):
        """Actions the paired phone app may run. Pro: the signed-in user's role is checked and every change is
        written to the audit log. Always answers a dict {ok, message[, job]}."""
        a = args if isinstance(args, dict) else {}
        token = a.pop("_auth", "")
        ip = a.pop("_ip", "")
        actor = None
        # "pro_login" is the owner proving himself with the activation secret - it is checked against that
        # secret on this PC, so it must NOT also need a user sign-in (it answered "please sign in" once Pro
        # accounts existed: Rakesh, 30 Nov - "asking for sign-in for activating Pro even after signed in").
        if name != "pro_login" and core.IS_PRO and getattr(self, "accounts", None) and self.accounts.has_users():
            ok, s = self.accounts.may(token, name)
            if not ok:
                return {"ok": False, "message": s, "login": "sign in" in str(s)}
            actor = s
        try:
            res = self._remote(name, a)
            if not isinstance(res, dict):
                res = {"ok": True, "message": str(res)}
        except Exception as e:
            res = {"ok": False, "message": f"{type(e).__name__}: {e}"}
        if core.IS_PRO and getattr(self, "audit", None) and actor and name not in ("job",):
            self.audit.add(actor["user"], actor["role"], name,
                           " ".join(f"{k}={v}" for k, v in a.items() if k in
                                    ("ip", "mac", "url", "opt", "i", "on", "macs", "status")),
                           "done" if res.get("ok", True) else str(res.get("message", "")), ip)
        return res

    # An alert the phone holds can be gone on the PC (merged into a newer row, cleared, or the PC forgotten): say so
    # instead of a silent "Alert updated" that changed nothing.
    _ALERT_GONE = ("This alert is no longer on the PC (it was cleared or merged into a newer one). Pull down to "
                   "refresh the list and open it again.")

    PRO_ACTIONS = {"vuln", "capture", "exposure", "hardening", "isolate", "unisolate", "router_reboot", "poweroff",
                   "defense", "defense_config", "defense_arm", "defense_release", "audit"}

    def _remote(self, name, a):
        ipre = re.compile(r"^\d{1,3}(\.\d{1,3}){3}$")
        if name in self.PRO_ACTIONS and not core.IS_PRO:
            return {"ok": False, "message": "This is a Pro feature (your private build)."}
        if name == "scan":
            if getattr(self, "scanning", False):
                return "a scan is already running"
            self.q.put(("remote_scan",))
            return "scan started"
        if name == "self_heal_log":
            # the phone asks what the app + PCs have self-healed (Rakesh, 17 Dec)
            rows = []
            try:
                eng = getattr(self, "_heal_engine", None)
                for e in (eng.recent(30) if eng else []):
                    rows.append({"t": e["t"], "pc": "Network Doctor (app)", "what": e["title"],
                                 "ok": bool(e.get("ok")), "detail": e.get("explain", "")})
            except Exception:  # noqa: BLE001
                pass
            try:
                folder = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
                for e in EP.read_pc_heals(folder, since_days=7):
                    rows.append({"t": 0, "pc": e["pc"], "what": e["what"], "ok": True, "detail": e["detail"]})
            except Exception:  # noqa: BLE001
                pass
            return {"ok": True, "heals": rows[:60]}
        if name == "self_heal_run":
            # the phone tells the app to run a self-heal pass now
            try:
                self.q.put(("self_heal_now",))
                return {"ok": True, "message": "Running a self-heal check now."}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "message": str(e)}
        if name == "job":
            j = (self.__dict__.get("phone_jobs") or {}).get(str(a.get("id")))
            return dict(j, ok=True) if j else {"ok": False, "message": "unknown job"}
        if name == "quick":
            self.q.put(("call", lambda: self.start_quick(manual=True)))
            return {"ok": True, "message": "Quick check started on the PC"}
        if name == "threat_news":
            data = getattr(self, "_threatnews", None)
            if not data:
                try:
                    data = TN.refresh(core.DATA_DIR)
                    self._threatnews = data
                except Exception:
                    data = {"generated": 0, "items": [], "affecting": []}
            return {"ok": True, "generated": data.get("generated", 0),
                    "items": data.get("items", []), "affecting": data.get("affecting", [])}
        if name == "pc_full_report":
            # One PC's own report, for the phone (Rakesh, 1 Dec: "download the file anytime through my pc or
            # mobile"). Read-only; the agent wrote it, the app only hands it over. (Was wrongly nested inside the
            # setup_cmd branch, so it never ran - fixed 10 Dec.)
            try:
                import nd_pcreport as PR
                folders = EP.default_dirs((self._settings() or {}).get("endpoint_dir") or "")
                who = str((a or {}).get("pc") or "").strip()
                recs = PR.find(folders)
                if not who and recs:
                    who = recs[0]["pc"]
                text = PR.read(folders, who) if who else ""
                if not text:
                    return {"ok": False, "error": PR.summary(recs)}
                return {"ok": True, "filename": f"NetworkDoctor-{who}.txt", "text": text}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": str(e)}
        if name == "setup_cmd":
            # Build the 1-file agent setup (clean-replace, embeds the saved share + tamper secret) so the phone
            # or another PC can download it on demand (Rakesh, 28 Nov). Returned as text; the HTTP layer streams
            # it as Setup-NetworkDoctor.cmd.
            try:
                central = self._settings().get("endpoint_dir") or ""   # blank is correct: agent uses the LAN route; never the dead LeakLog share
                txt = DP.single_file_enabler(central, nd_agent.FILES["networkdoctor-agent.ps1"],
                                             nd_agent.FILES.get("fix-launch.cmd", ""), self._agent_secret(),
                                             *self._agent_report_route(),
                                             agent_version=nd_agent.AGENT_VERSION)
                return {"ok": True,
                        "filename": f"Setup-NetworkDoctor-agent-{nd_agent.AGENT_VERSION}.cmd", "text": txt}
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "message": f"could not build setup: {e}"}
        if name in ("ping", "trace"):
            ip = str(a.get("ip", ""))
            if not ipre.match(ip):
                return {"ok": False, "message": "not an IP address"}
            if name == "ping":
                cmd = ["ping", "-n", "8", ip] if core.IS_WIN else ["ping", "-c", "8", ip]
            else:
                cmd = ["tracert", "-d", "-w", "700", "-h", "15", ip] if core.IS_WIN else ["traceroute", "-n", ip]
            return self._job(f"{'Ping' if name == 'ping' else 'Traceroute'} {ip} from the PC", lambda: core.run(cmd, 90))
        if name == "wol":
            mac = core.norm_mac(str(a.get("mac", "")))
            pre = int(self.net.split("/")[1]) if "/" in (self.net or "") else 24
            m, sent = NT.wake_on_lan(mac, self.lip, pre, a.get("ip"))
            return {"ok": True, "message": f"Magic packet for {m} sent to {', '.join(sent)}"}
        if name == "tag":
            mac = core.norm_mac(str(a.get("mac", "")))
            if not mac:
                return {"ok": False, "message": "this device has no MAC address"}
            vals = {k: str(a[k])[:60] for k in ("name", "dept", "location", "notes") if k in a}
            if "watch" in a:
                vals["watch"] = T.watch_value(a.get("watch"))
            if "priority" in a:
                vals["priority"] = T.priority_value(a.get("priority"))

            def do():
                T.set_tag(self.db, mac, **vals)
                self.after_tags_changed()
            self.q.put(("call", do))
            return {"ok": True, "message": "Saved on the PC"}
        if name == "set_trusted":
            app_name = str(a.get("app", ""))[:120]
            if not app_name or not getattr(self, "usage", None):
                return {"ok": False, "message": "no app name, or usage tracking is off on the PC"}
            self.usage.set_trusted(app_name, bool(a.get("trusted", True)))
            return {"ok": True, "message": f"{'Trusted' if a.get('trusted', True) else 'Un-trusted'}: {app_name}"}
        if name == "undo_fix":
            fid = str(a.get("id", ""))
            fx = AF.find(self._fix_history(), fid)
            if not fx:
                return {"ok": False, "message": "fix not found"}
            if not fx.get("undo_cmd"):
                return {"ok": False, "message": "this fix has no undo command"}
            self.q.put(("call", lambda: self._undo_fix(fid)))
            return {"ok": True, "message": "Undoing on the PC..."}
        if name == "push_setup":
            # Phone asks the PC to set up background push: make a secret ntfy topic if there isn't one, and
            # (optionally) send a test push so the user confirms the phone receives it.
            import nd_push as PUSH
            st = self._settings()
            topic = st.get("push_topic")
            if not topic:
                topic = PUSH.new_topic()
                st["push_topic"] = topic
                st["push_enabled"] = True
                self._save_settings()
            ok = True
            if a.get("test"):
                ok = PUSH.approval_push(topic, 1, "Test: push is working")
            return {"ok": True, "topic": topic, "url": PUSH.topic_url(topic),
                    "test_sent": bool(a.get("test")) and ok}
        if name == "approve_reject":
            # The user rejected a pending-approval fix from the phone: mark it so it stops being offered.
            x = self.alert_log.get(str(a.get("id")))
            if not x:
                return {"ok": False, "message": "alert not found"}
            x["approval"] = "rejected"
            self.alert_log.save()
            self._refresh_alerts()
            return {"ok": True, "message": "Rejected - this fix won't be offered again"}
        if name in ("quickscan", "fullscan"):
            # Phone or PC asks a PC (or ALL) to run a scan (Rakesh, 3 Dec). Quick = fast event-viewer / health /
            # usage read; Full = deep every-file + hidden-process scan, several minutes, lowest priority. The
            # agent picks the job up over the LAN within ~5 min. 'pc' omitted or 'ALL' = every reporting PC.
            pc = str(a.get("pc") or "").strip() or "ALL"
            label = "Quick scan" if name == "quickscan" else "Full scan"
            if pc.upper() == "ALL":
                done = 0
                try:
                    for p in list(getattr(self, "_livepcs_rows", {}) or {}):
                        self.queue_agent_want(p, name, True); done += 1
                except Exception:  # noqa: BLE001
                    done = 0
                if not done:
                    self.queue_agent_want("ALL", name, True)
                return {"ok": True, "message": "%s queued for %s. Each runs within ~5 minutes." %
                        (label, ("%d PCs" % done) if done else "all PCs")}
            self.queue_agent_want(pc, name, True)
            return {"ok": True, "message": "%s queued for %s (runs within ~5 minutes)." % (label, pc)}
        if name in ("fix-cpuram", "fix-disk", "fix-slow", "fix-security", "undo-security", "fix-crash", "fix-all",
                    "approve-downloads", "remove-downloads"):
            # Phone or PC triggers a safe repair the agent runs as SYSTEM (2.4.0), per PC or for ALL.
            pc = str(a.get("pc") or "").strip() or "ALL"
            label = {"fix-cpuram": "Free CPU/RAM", "fix-disk": "Free & check disk", "fix-slow": "Fix slow/hang",
                     "fix-security": "Security hardening", "undo-security": "Undo security hardening",
                     "fix-crash": "Blue-screen repair",
                     "approve-downloads": "Keep the flagged downloads", "remove-downloads": "Remove the flagged downloads",
                     "fix-all": "Fix everything"}.get(name, name)
            if pc.upper() == "ALL":
                done = 0
                try:
                    for p in list(getattr(self, "_livepcs_rows", {}) or {}):
                        self.queue_agent_want(p, name, True); done += 1
                except Exception:  # noqa: BLE001
                    done = 0
                if not done:
                    self.queue_agent_want("ALL", name, True)
                return {"ok": True, "message": "%s queued for %s. Each applies it within ~2 minutes." %
                        (label, ("%d PCs" % done) if done else "all PCs")}
            self.queue_agent_want(pc, name, True)
            return {"ok": True, "message": "%s queued for %s (applies within ~2 minutes)." % (label, pc)}
        if name == "agent_power":
            # Phone (or PC) pauses or resumes the Network Doctor agent on one PC or ALL (Rakesh, 11 Dec:
            # "stop agent through my mobile if needed in all or single pc"). PAUSE = the agent stays installed
            # and self-heals, but stops scanning, screen capture and reporting; it keeps a tiny heartbeat so it
            # can be resumed the same way. RESUME puts it straight back to work. This is NOT uninstall (that is
            # a separate, deliberate action) - so a paused agent cannot be deleted by the user, and one click
            # brings it back. The agent picks it up over the LAN within ~60s.
            pc = str(a.get("pc") or "").strip() or "ALL"
            on = bool(a.get("on", True))   # on=True -> pause (stop); on=False -> resume
            want_on, want_off = ("agent-pause", "agent-resume") if on else ("agent-resume", "agent-pause")
            verb = "Paused" if on else "Resumed"
            if pc.upper() == "ALL":
                done = 0
                try:
                    for p in list(getattr(self, "_livepcs_rows", {}) or {}):
                        self.queue_agent_want(p, want_on, True)
                        self.queue_agent_want(p, want_off, False)
                        done += 1
                except Exception:  # noqa: BLE001
                    done = 0
                if not done:
                    self.queue_agent_want("ALL", want_on, True)
                    self.queue_agent_want("ALL", want_off, False)
                return {"ok": True, "message": "%s monitoring on %s. Takes effect within ~60s." %
                        (verb, ("%d PCs" % done) if done else "all PCs")}
            self.queue_agent_want(pc, want_on, True)
            self.queue_agent_want(pc, want_off, False)
            return {"ok": True, "message": "%s monitoring on %s (within ~60s). It stays installed; resume anytime." %
                    (verb, pc)}
        if name == "disk_health":
            # Every PC's disk health in one list, worst first, so worn disks can be replaced in a batch (Rakesh,
            # 11 Dec). Read-only; needs the PCs to be on agent 2.8.7+ (which reports per-disk health).
            try:
                folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
                return dict(EP.disk_health(folder), ok=True)
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "message": str(e)}
        if name == "ack_alert":
            # Acknowledge a real but software-unfixable alert (a worn disk being replaced) so it stops re-nagging.
            if not self.alert_log.get(str(a.get("id"))):
                return {"ok": False, "message": self._ALERT_GONE}
            self.alert_log.set_status({str(a.get("id"))}, "acknowledged", "acknowledged on the phone")
            self.alert_log.save()
            self._refresh_alerts()
            return {"ok": True, "message": "Acknowledged - it won't keep alerting."}
        if name == "forget_pc":
            # Remove a stale PC's old report files so it stops showing in the list - for a PC that was renamed,
            # reset or retired (Rakesh, 11 Dec: reset RAHUL's PC and renamed it, old name still shows). Only
            # clears the OLD records; if that PC's agent is still live it simply re-appears on its next report, so
            # this is safe. It does NOT touch the PC itself. A LIVE (not stale) PC is refused unless force=1, so a
            # working PC is never wiped from the list by accident.
            pc = str(a.get("pc") or "").strip()
            if not pc:
                return {"ok": False, "message": "which PC?"}
            row = (getattr(self, "_livepcs_rows", {}) or {}).get(pc.upper()) \
                or (getattr(self, "_livepcs_rows", {}) or {}).get(pc)
            if row and not row.get("stale") and not a.get("force"):
                return {"ok": False, "message": "%s is still reporting (live), not stale - it will just re-appear. "
                        "Remove it only after it is renamed/retired." % pc, "needs_force": True}

            def do():
                folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
                n = EP.forget_pc(folder, pc)
                a_cleared = 0
                try:
                    if getattr(self, "alert_log", None):
                        a_cleared = self.alert_log.forget_pc(pc)   # also wipe its stale alert history (Rakesh, 12 Dec)
                except Exception:  # noqa: BLE001
                    pass
                self.q.put(("call", self._livepcs_refresh))
                try:
                    self.q.put(("call", self._refresh_alerts))
                except Exception:  # noqa: BLE001
                    pass
                return n, a_cleared
            n, a_cleared = do()
            tail = (" and %d old alert(s)" % a_cleared) if a_cleared else ""
            return {"ok": True, "message": "Removed %s from the list (%d old record file(s)%s cleared)." % (pc, n, tail)}
        if name in ("day_timeline", "day_timeline_days", "day_shot", "shot_password_status", "set_shot_password"):
            return self._remote_productivity(name, a)
        if name in ("uncontain", "contain_limited", "netshield_off", "netshield_on"):
            # Act on the auto-containment notification. `pc` = the PC name the contained alert carries.
            pc = str(a.get("pc") or "").strip()
            if not pc:
                return {"ok": False, "message": "which PC?"}
            if name == "uncontain":
                self.queue_agent_want(pc, "uncontain", True)
                self.queue_agent_want(pc, "contain-limited", False)
                msg = "Restoring internet on %s - it will be back within a minute." % pc
            elif name == "contain_limited":
                self.queue_agent_want(pc, "contain-limited", True)
                self.queue_agent_want(pc, "uncontain", False)
                msg = "%s back online; only the bad address stays blocked." % pc
            elif name == "netshield_off":
                self.queue_agent_want(pc, "netshield-off", True)
                self.queue_agent_want(pc, "netshield-arm", False)
                self.queue_agent_want(pc, "netshield", False)
                msg = "Auto-protect set to REPORTING-ONLY for %s (it will notify, not block)." % pc
            else:
                # Arm auto-protect: the PC will auto-block a confirmed breach. Off by default, so this is a
                # conscious choice (the autopsy's safe-by-default fix).
                self.queue_agent_want(pc, "netshield-arm", True)
                self.queue_agent_want(pc, "netshield-off", False)
                msg = "Auto-protect ARMED for %s - it will block a confirmed breach by itself." % pc
            return {"ok": True, "message": msg}
        if name == "update_all_agents":
            # Phone asks the PC to push the newest agent to every online PC over the saved admin login - the
            # same one-pass update as the desktop "Update all agents now" button (Rakesh, 2 Dec). Needs one
            # admin login saved on the PC; it runs in the background and the result shows in the activity log.
            creds = DP.admin_creds(self._settings().get("admin_logins") or [])
            if not creds:
                return {"ok": False, "message": "Save one admin login on the PC first (Setup > Deploy the "
                                                 "PC agent > admin user + password > Save login), then try again."}
            targets = DP.windows_targets(getattr(self, "devices", []) or [])
            if not targets:
                return {"ok": False, "message": "No online PCs found yet. Run a scan first, then try again."}
            if getattr(self, "_agent_push_busy", False):
                return {"ok": True, "message": "An agent update is already running."}
            self._agent_push_busy = True
            central = self._settings().get("endpoint_dir") or ""

            def push():
                import tempfile
                src = tempfile.mkdtemp(prefix="nd-agent-phone-")
                ok = 0
                try:
                    for nm, text in nd_agent.FILES.items():
                        with open(os.path.join(src, nm), "w", encoding="utf-8", newline="") as fh:
                            fh.write(text)
                    results = DP.deploy_all(targets, creds, central, src, workers=4)
                    ok = sum(1 for r in results if r.get("ok"))
                except Exception:  # noqa: BLE001
                    results = []
                self._agent_push_busy = False
                self.q.put(("call", lambda: self._log_event(
                    "info", "Phone: pushed agent %s to %d of %d online PC(s)." %
                    (nd_agent.AGENT_VERSION, ok, len(targets)), "Agent")))

            threading.Thread(target=push, daemon=True).start()
            return {"ok": True, "message": "Updating the agent on %d online PC(s) now. They will show the new "
                                           "version within a couple of minutes, and self-update by themselves "
                                           "from here on." % len(targets)}
        if name == "alert_status":
            st = a.get("status")
            # "acknowledged" = a real but software-unfixable problem the user accepts and is acting on (above all a
            # worn-out SSD being replaced): it stays on record but stops re-nagging and is not reopened by the agent
            # re-detecting it (Rakesh, 11 Dec: the disk-wear alert kept coming back after chkdsk/DISM, which cannot
            # cure physical wear).
            new = "acknowledged" if st == "acknowledged" else ("fixed" if st == "fixed" else "open")
            if not self.alert_log.get(str(a.get("id"))):
                return {"ok": False, "message": self._ALERT_GONE}
            self.alert_log.set_status({str(a.get("id"))}, new, "marked on the phone")
            self.alert_log.save()
            self._refresh_alerts()
            return {"ok": True, "message": "Disk marked for replacement - it won't keep alerting." if new == "acknowledged" else "Alert updated"}
        if name == "fix_all":
            # Fix all open alerts from the phone - SAME rule as the desktop 'Fix all' (Rakesh, 11 Dec): clear
            # everything without solid proof of a breach/virus, keep only genuine threats and real hardware faults.
            return self._fix_all_phone()
        if name == "alert_fix":
            x = self.alert_log.get(str(a.get("id")))
            if not x:
                return {"ok": False, "message": self._ALERT_GONE}
            r = AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)
            fixes = [f for f in r["auto"] if f["where"] in ("router", "router_read")]
            n = int(a.get("n", 0))
            if not 0 <= n < len(fixes):
                return {"ok": False, "message": "This alert has no automatic router fix - use the steps on this "
                                            "screen (or the PC repair button, when there is one)."}
            f = fixes[n]
            cmd = f["cmd"]
            if cmd in ("@torrent_guard", "@dhcp_guard"):
                cmd = T.guard_commands({"torrent" if "torrent" in cmd else "dhcp": True}, [], self.lip, "bridge")[0]
            if f["where"] == "router_read":
                c = self.router_client(ask=False)
                if not c:
                    return {"ok": False, "message": "No router login is saved on the PC."}

                def read():
                    with c:
                        return c.run_cli(cmd)
                return self._job(f["label"], read)
            res = self._router_job(f["label"], cmd)
            if res.get("ok"):
                self.alert_log.set_status({x["id"]}, "fixed", "fixed from the phone: " + f["label"])
                self.alert_log.save()
                self._refresh_alerts()
            return res
        if name == "config_backup":
            # Phone-app parity for Setup > Config backup & diff: the PC does the real work (it already
            # has the router login saved), the phone just gets the summary text back - same pattern as
            # every other phone action. Read-only; never changes the router.
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC (Setup > Router)."}
            path = self.config_backup_path()

            def backup():
                import nd_configbak as CB
                with c:
                    res = CB.run_backup(c, path)
                if not res["ok"]:
                    return "The router returned nothing - try again."
                msg = res["summary"] + f"\n{res['count']} backup(s) kept on the PC."
                if res["diff"]:
                    msg += "\n\n" + "\n".join(res["diff"][:200])
                return msg
            return self._job("Router config backup", backup)
        if name == "block":
            d = self._dev_by(a)
            mac = (d or {}).get("mac") or core.norm_mac(str(a.get("mac", "")))
            ip = (d or {}).get("ip") or str(a.get("ip", ""))
            if not mac:
                return {"ok": False, "message": "device not found"}
            if not self.router_client(ask=False):
                return self._arp_fallback_block(d, mac, ip, a.get("on", True))
            if a.get("on", True):
                # Cut the device off from the INTERNET in BOTH directions while keeping the local network:
                #   out: it cannot reach the internet (dst-address=!LAN)
                #   in : the internet cannot reach it (dst-address=device, src-address=!LAN)
                # So a camera is no longer exposed to the internet (hackers can't reach it) but the NVR and
                # PCs on the LAN still see it; a printer/PC keeps the LAN and loses only the internet.
                lan = self.net if (self.net and "/" in (self.net or "")) else ""
                top = "place-before=([/ip firewall filter find]->0)"
                dst = f" dst-address=!{lan}" if lan else ""
                out_rule = f'chain=forward src-mac-address={mac}{dst} action=drop comment="ND phone block {mac}"'
                script = (f':do {{ /ip firewall filter add {out_rule} {top} }} '
                          f'on-error={{ /ip firewall filter add {out_rule} }}')
                if ip and lan:
                    in_rule = (f'chain=forward dst-address={ip} src-address=!{lan} action=drop '
                               f'comment="ND phone block {mac}"')
                    script += (f'\n:do {{ /ip firewall filter add {in_rule} {top} }} '
                               f'on-error={{ /ip firewall filter add {in_rule} }}')
                return self._router_job(f"Block internet of {(d or {}).get('name') or mac} (keeps local network)",
                                        script)
            return self._router_job(f"Unblock {(d or {}).get('name') or mac}",
                                    f'/ip firewall filter remove [find where comment="ND phone block {mac}"]')
        if name in ("isolate", "unisolate"):
            d = self._dev_by(a)
            mac = (d or {}).get("mac") or core.norm_mac(str(a.get("mac", "")))
            ip = (d or {}).get("ip") or str(a.get("ip", ""))
            if not mac:
                return {"ok": False, "message": "device not found (need its MAC)"}
            who = (d or {}).get("name") or mac
            if not self.router_client(ask=False):
                # No MikroTik login: fall back to the internet-only LAN block (nd_arpblock) - full two-way
                # quarantine needs a router firewall rule, which this fallback deliberately does not attempt
                # (see nd_arpblock.py's docstring), so say plainly that only the internet side is cut.
                res = self._arp_fallback_block(d, mac, ip, name == "isolate")
                if res.get("ok") and name == "unisolate":
                    getattr(self, "defense", None) and self.defense.release(mac)
                elif res.get("ok") and name == "isolate":
                    res["message"] += (" Note: without a router login this only cuts the internet, not the "
                                       "local network - full quarantine needs a MikroTik login (Setup).")
                return res
            if name == "unisolate":
                res = self._router_job(f"Release {who} from quarantine",
                                       f'/ip firewall filter remove [find where comment="ND isolate {mac}"]')
                if res.get("ok") or res.get("job"):
                    getattr(self, "defense", None) and self.defense.release(mac)
                return res
            r1 = f'chain=forward src-mac-address={mac} action=drop comment="ND isolate {mac}"'
            r2 = f'chain=forward dst-address={ip} action=drop comment="ND isolate {mac}"' if ip else ""
            top = "place-before=([/ip firewall filter find]->0)"
            script = f':do {{ /ip firewall filter add {r1} {top} }} on-error={{ /ip firewall filter add {r1} }}'
            if r2:
                script += f'\n:do {{ /ip firewall filter add {r2} {top} }} on-error={{ /ip firewall filter add {r2} }}'
            return self._router_job(f"Quarantine {who} (block ALL its traffic)", script)
        if name == "router_reboot":
            return self._router_job("Reboot the router", "/system reboot")
        if name == "poweroff":
            d = self._dev_by(a)
            host = (d or {}).get("name") or str(a.get("host", "")) or str(a.get("ip", ""))
            mac = (d or {}).get("mac") or core.norm_mac(str(a.get("mac", "")))
            how = "shutdown" if a.get("shutdown") else "isolate"  # default: disable the PC's own network card
            with core.DB_LOCK:
                self.db.setdefault("agent_cmds", {}).setdefault(host, []).append(
                    {"cmd": how, "t": core.now_s()})
            core.save_db(self.db)
            msg = f"{host}: will {'shut down' if how == 'shutdown' else 'disconnect itself'} when its agent next " \
                  "checks in (within a minute if the agent is installed)."
            if mac:  # contain at the router straight away, agent or not
                self._remote("isolate", {"mac": mac, "ip": (d or {}).get("ip", "")})
                msg = "Quarantined at the router now; " + msg
            return {"ok": True, "message": msg}
        if name == "defense":  # read the current auto-defense status
            return self._defense_status()
        if name == "defense_config":
            if not getattr(self, "defense", None):
                return {"ok": False, "message": "Pro feature"}
            self.defense.save({k: a[k] for k in ("armed", "mode", "night_only", "night_from", "night_to",
                                                 "levels", "exclude_ips", "exclude_macs", "cooldown_min") if k in a})
            self._save_settings()
            return dict(self._defense_status(), ok=True, message="Auto-defense settings saved")
        if name == "defense_arm":
            if not getattr(self, "defense", None):
                return {"ok": False, "message": "Pro feature"}
            self.defense.save({"armed": bool(a.get("armed", True)), "mode": a.get("mode", "auto")})
            self._save_settings()
            return dict(self._defense_status(), ok=True,
                        message=("Auto-defense ARMED" if a.get("armed", True) else "Auto-defense off"))
        if name == "defense_release":
            if not getattr(self, "defense", None):
                return {"ok": False, "message": "Pro feature"}
            key = core.norm_mac(str(a.get("mac", ""))) or str(a.get("ip", ""))
            self._remote("unisolate", {"mac": a.get("mac", ""), "ip": a.get("ip", "")})
            self.defense.release(key)
            return {"ok": True, "message": "Released"}
        if name == "audit":
            return {"ok": True, "entries": self.audit.recent(int(a.get("n", 200))) if getattr(self, "audit", None)
                    else []}
        if name == "bind":
            devs = [self._dev_by({"mac": m}) for m in (a.get("macs") or [])]
            devs = [d for d in devs if d and d.get("mac") and d.get("ip")]
            if not devs:
                return {"ok": False, "message": "no device to bind"}
            apply, _undo = T.binding_commands(devs, T.tags_of(self.db), False, False, "bridge")
            res = self._router_job(f"IP-MAC binding ({len(devs)} device(s))", apply)
            if res.get("ok"):
                with core.DB_LOCK:
                    b = self.db.setdefault("bindings", {})
                    for d in devs:
                        b[d["mac"]] = {"ip": d["ip"], "time": core.now_s()}
                core.save_db(self.db)
            return res
        if name == "guard":
            opt = str(a.get("opt", ""))
            if opt not in ("torrent", "dns", "dhcp", "random"):
                return {"ok": False, "message": "unknown guard option"}
            script = T.guard_commands({opt: True}, [], self.lip, "bridge")[0]
            return self._router_job({"torrent": "Block torrents", "dns": "All DNS through the router",
                                     "dhcp": "Block rogue DHCP", "random": "Block randomized MACs"}[opt], script)
        if name == "block_sites":
            # block distracting sites for the WHOLE Wi-Fi on the router itself (no PC needed). Groups:
            # social / chat / video / shopping; plus any typed domains. Replaces the previous ND set.
            groups = a.get("groups") or []
            if isinstance(groups, str):
                groups = [g for g in re.split(r"[\s,]+", groups) if g]
            keep_wa = a.get("keep_whatsapp")
            keep_wa = bool((self._settings().get("blocked_sites") or {}).get("keep_whatsapp", True)
                           if keep_wa is None else keep_wa)
            plan = T.site_plan(groups, [a.get("sites", "")], keep_whatsapp=keep_wa)
            uniq = plan["all"]
            if not uniq:
                return {"ok": False, "message": "no sites chosen"}
            apply, _ = T.site_block_commands(uniq, plan["exact"])
            self._settings()["blocked_sites"] = {"groups": list(groups), "keep_whatsapp": keep_wa,
                                                 "sites": [x for x in re.split(r"[\s,]+", str(a.get("sites", ""))) if x]}
            self._save_settings()
            return self._router_job(f"Block {len(uniq)} site(s) for the whole network", apply)
        if name == "unblock_sites":
            _, undo = T.site_block_commands([])
            self._settings()["blocked_sites"] = {}
            self._save_settings()
            return self._router_job("Unblock all sites (ND list)", undo)
        if name == "router_cmd":
            i = int(a.get("i", -1))
            if not 0 <= i < len(T.COMMANDS) or T.COMMANDS[i][1] != "Router":
                return {"ok": False, "message": "not a router command"}
            d = self._dev_by(a)
            gwd = next((x for x in self.devices if x.get("ip") == self.gw and x.get("mac")), None)
            vals = T.command_values(d, self.gw, gwd["mac"] if gwd else "", self.lip)
            vals.update({k: str(v) for k, v in (a.get("values") or {}).items() if re.fullmatch(r"\w+", k)})
            text, missing = T.fill(T.COMMANDS[i][3], vals)
            if missing:
                return {"ok": False, "message": "fill in: " + ", ".join(missing), "missing": missing}
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC."}

            def run():
                with c:
                    if re.search(r"\b(add|set|remove|disable|enable)\b", text):
                        err = c.run_script(text)
                        if err:
                            raise RuntimeError(err)
                        return "applied:\n" + text
                    return c.run_cli(text) or "(no output)"
            return self._job(T.COMMANDS[i][2], run)
        if name == "vuln":
            import nd_vuln as V

            def run():
                f = V.assess(list(self.devices), self.db, self.mon, self.lip, active=bool(a.get("active", True)))
                if not f:
                    return "No weaknesses found - nothing open, no default-login devices, no poisoner."
                out = []
                for x in f:
                    out.append(f"[{x['sev'].upper()}] {x['title']} - {x['device']}")
                    out.append("   " + x["detail"])
                    out.append("   Fix: " + x["fix"])
                    out.append("")
                out.append("Hardening commands (run on each PC / via GPO):")
                out += [f"  {lbl}\n    {cmd}" for lbl, cmd in V.HARDENING]
                return "\n".join(out)
            return self._job("Security check (vulnerabilities)", run)
        if name == "capture":
            import nd_capture as CP
            if not CP.HAVE_SCAPY:
                return {"ok": False, "message": "Packet capture needs Npcap (npcap.com) on this PC."}
            secs = min(120, max(5, int(a.get("seconds", 20))))
            cap = CP.Capture()

            def run():
                done = threading.Event()
                cap.start(secs, str(a.get("bpf", "")), on_done=lambda _c: done.set())
                done.wait(secs + 10)
                if cap.error:
                    raise RuntimeError(cap.error)
                r = cap.analyse()
                out = [f"{r['packets']} packets, {r['bytes'] // 1024} kB in {r['seconds']} s", ""]
                out.append("Protocols: " + ", ".join(f"{k} {v}" for k, v in r["protocols"][:8]))
                out.append("")
                out.append("Top talkers:")
                out += [f"  {t['ip']}  {t['bytes'] // 1024} kB" for t in r["talkers"][:10]]
                if r["dns"]:
                    out.append("")
                    out.append("Websites looked up:")
                    out += [f"  {d['name']} ({d['n']}x)" for d in r["dns"][:15]]
                if r["findings"]:
                    out.append("")
                    out.append("Suspicious:")
                    for sev, title, detail in r["findings"]:
                        out.append(f"  [{sev.upper()}] {title}: {detail}")
                return "\n".join(out)
            return self._job(f"Packet capture ({secs}s)", run)
        if name == "exposure":
            import nd_expose as EX
            pro = self._settings().get("pro", {})

            def run():
                ip = str(a.get("ip", "")) or EX.public_ip()
                if not ip:
                    raise RuntimeError("Could not find the public IP - check the internet connection.")
                sh = EX.shodan(ip, pro.get("shodan_key", "")) if pro.get("shodan_key") else \
                    {"ok": False, "error": "no Shodan key saved (Setup > Pro)"}
                ce = EX.censys(ip, pro.get("censys_id", ""), pro.get("censys_secret", "")) if pro.get("censys_id") \
                    else {"ok": False, "error": "no Censys key saved"}
                out = [EX.summary(ip, sh, ce), ""]
                if sh.get("ok") and sh.get("services"):
                    out.append("Shodan sees:")
                    out += [f"  port {s['port']}/{s['proto']}  {s['product']}  {s['banner'][:60]}" for s in sh["services"]]
                elif not sh.get("ok"):
                    out.append("Shodan: " + sh.get("error", ""))
                if ce.get("ok") and ce.get("services"):
                    out.append("Censys sees: " + ", ".join(f"{s['port']}/{s['proto']}" for s in ce["services"]))
                elif not ce.get("ok"):
                    out.append("Censys: " + ce.get("error", ""))
                return "\n".join(out)
            return self._job("Internet exposure check", run)
        if name == "hardening":
            import nd_vuln as V
            return {"ok": True, "commands": [{"label": l, "cmd": c} for l, c in V.HARDENING]}
        if name == "slow":
            import nd_slow as S
            url = S.norm_url(str(a.get("url", "")))
            if not url:
                return {"ok": False, "message": "type a website"}
            dev = self._dev_by(a)
            mbps = float(a.get("mbps") or self._settings().get("line_mbps") or 100)
            ctx = {"gw": self.gw, "lip": self.lip, "mon": self.mon, "usage": self.usage, "db": self.db,
                   "raw": self.raw, "issues": list(self.issues), "devices": list(self.devices),
                   "router": self.router_client(ask=False), "line_mbps": mbps}

            def run():
                m = S.measure(url, dev, ctx)
                m["gw"] = self.gw
                out = []
                for f in S.judge(m):
                    out.append(f"■ {f['title']}  ({f['conf']})")
                    out += ["   · " + e for e in f.get("evidence", [])[:6]]
                    out += ["   → " + x for x in f.get("fixes", [])[:6]]
                    out.append("")
                return "\n".join(out) or "No problem found."
            return self._job(f"Slow website check: {url}", run)
        if name == "set_category":
            if not self.usage:
                return {"ok": False, "message": "usage history is off"}
            self.usage.set_category(str(a.get("kind", "app")), str(a.get("value", "")), a.get("cat") or None,
                                    str(a.get("dept", "")) or "")
            self._usage_snap_cache = None
            return {"ok": True, "message": "Category saved"}
        if name == "name_traffic":
            # Phone parity for v4.48 "make website & app names visible": turn on the router DNS log, redirect
            # all DNS to the router and block public DoH, so Usage can name each device's sites/apps.
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC (Setup > Router)."}
            apply_s, _undo = T.name_traffic_commands()
            return self._router_job("Make website & app names visible", apply_s)
        if name == "lan_health":
            # Phone can run the whole-LAN check (broadcast storm / loop / slow link / proxy-ARP / DNS redirect)
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC (Setup > Router)."}

            def runlan():
                import nd_lanhealth as LH
                fs = LH.diagnose(c)
                lines = [("[%s] %s" % (f["sev"].upper(), f["title"])) for f in fs]
                return {"ok": True, "message": "\n".join(lines) or "LAN looks healthy",
                        "findings": fs}
            return self._job("Check the whole LAN", runlan)
        if name == "dns_fix":
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC (Setup > Router)."}
            return self._router_job("Fix DNS (ISP-first + block WAN 53)", AL.DNS_FIX)
        if name == "smb_block":
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC (Setup > Router)."}
            return self._router_job("Block SMB to the internet", AL.SMB_FIX)
        if name == "dhcp_grow":
            c = self.router_client(ask=False)
            if not c:
                return {"ok": False, "message": "No router login is saved on the PC (Setup > Router)."}
            threading.Thread(target=lambda: self._dhcp_headroom_check(force=True), daemon=True).start()
            return {"ok": True, "message": "Checking the DHCP pool on the router now. If fewer than 20 addresses "
                                           "are free it clears unused leases and then widens the pool by 20 "
                                           "(see Alerts > Auto-fixes)."}
        if name == "pwreset":
            import nd_pwreset as PR
            blob = str(a.get("brand") or a.get("text") or "")
            return {"ok": True, "message": PR.guide_text(blob)}
        if name == "pro_logout":
            # Sign out everywhere: void all activation tokens (bump session version), turn Pro + remote access
            # off on this PC. The owner re-signs-in (same email+secret) to turn it back on wherever they want.
            import nd_owner as OW
            OW.logout_everywhere(core.DATA_DIR)
            core.refresh_pro()
            self._settings()["remote_enabled"] = False
            self._save_settings()
            if getattr(self, "share", None):
                self.share.remote_enabled = False
            self.q.put(("call", lambda: self._log_event("info", "Signed out of Pro everywhere.", "Pro")))
            return {"ok": True, "message": "Signed out of Pro on all devices. Remote access is off until you "
                                           "sign in again."}
        if name == "pro_login":
            # Owner signs in from the phone with his email + activation secret -> unlock Pro on this PC, and turn
            # on remote access so the phone works from anywhere immediately. Owner-only (secret verified on the PC).
            import nd_owner as OW
            ok, res = OW.activate_with_login(core.DATA_DIR, str(a.get("email", "")), str(a.get("secret", "")))
            if not ok:
                return {"ok": False, "message": str(res)}
            core.refresh_pro()
            # enable remote access now that Pro is on, and make sure the share server picks it up
            self._settings()["remote_enabled"] = True
            self._save_settings()
            if getattr(self, "share", None):
                self.share.remote_enabled = True
            self.q.put(("call", lambda: self._log_event("info", "Pro activated by owner sign-in; remote access on.",
                                                        "Pro")))
            return {"ok": True, "message": "Pro activated. Remote access is on - you can now use the app from "
                                           "anywhere.", "email": (res or {}).get("email", "")}
        return {"ok": False, "message": f"unknown action '{name}'"}

    def _remote_access_refresh(self):
        """Show whether remote access is live (Tailscale running + a 100.x address) and what the address is."""
        try:
            hint = self._remote_hint()
            if hint:
                self.var_remote_info.set("ON - reachable at %s" % hint)
            else:
                self.var_remote_info.set("off - press the button to turn it on")
        except Exception:  # noqa: BLE001
            self.var_remote_info.set("off")

    def _vpn_help(self):
        from tkinter import messagebox
        messagebox.showinfo(APP,
            "Phone VPN lets your phone connect straight to the office from anywhere over your fixed public "
            "internet IP - no Tailscale and no PC needed.\n\n"
            "It sets up an L2TP/IPsec VPN on the router the safe way: only the encrypted VPN is reachable from "
            "the internet (never the router's admin page or the raw API), and connecting needs BOTH a secret key "
            "and a VPN password.\n\n"
            "1. Press 'Set up phone VPN'. The app configures the router and shows you the connection details "
            "ONCE (public IP, secret key, user, password) - write them down.\n"
            "2. On the phone: Settings > VPN > Add > type L2TP/IPsec PSK, put in those details.\n"
            "3. Turn the VPN on when you're outside; the Network Doctor app then works as if on office Wi-Fi.\n\n"
            "Keep the details safe - anyone with them could reach your office network.")

    def _vpn_setup(self):
        """Set up the L2TP/IPsec VPN on the router and show the phone connection details once. The app GENERATES
        strong random credentials (not real user passwords) and the user types them into the phone's VPN settings
        themselves. Needs the router login saved. Runs off the UI thread."""
        from tkinter import messagebox
        if not messagebox.askyesno(APP,
                "Set up a phone VPN on the router?\n\nThis lets your phone reach the office from anywhere over "
                "your fixed public IP, with no PC needed. Only the encrypted VPN is exposed - the router admin "
                "and API stay closed. You'll get the connection details to enter on your phone once.\n\n"
                "This needs the router login saved in Setup. Continue?"):
            return
        import secrets
        user = "ndphone"
        pw = secrets.token_urlsafe(14)
        psk = secrets.token_urlsafe(20)
        self.var_remote_info.set("")

        def work():
            import nd_routeros as RO
            msg, ok, pub = "", False, ""
            try:
                c = RO.from_settings(self._settings(), self.gw)
                if not c:
                    msg = "No router login saved. Add it in Setup (router user + password), then try again."
                else:
                    with c:
                        err = c.setup_l2tp_vpn(user, pw, psk)
                        # the router's public (WAN/PPPoE) address, for the phone's VPN "server" field
                        try:
                            pub = c.public_ip() if hasattr(c, "public_ip") else ""
                        except Exception:  # noqa: BLE001
                            pub = ""
                    if err:
                        msg = "The router refused the VPN setup: %s\n\n(The router login may need write+policy " \
                              "rights.)" % err
                    else:
                        ok = True
                        self._rebaseline_config_async("phone VPN setup")
            except Exception as e:  # noqa: BLE001
                msg = "Could not set up the VPN: %s" % e

            def done():
                if ok:
                    server = pub or "your office public IP (ask your ISP, or see the router's WAN address)"
                    messagebox.showinfo(APP,
                        "Phone VPN is ON. Enter these on your phone once (Settings > VPN > Add, type "
                        "'L2TP/IPsec PSK'):\n\n"
                        "  Server address:  %s\n"
                        "  Type:            L2TP/IPsec PSK\n"
                        "  IPsec pre-shared key:  %s\n"
                        "  Username:        %s\n"
                        "  Password:        %s\n\n"
                        "Write these down now - they are shown once. Keep them safe; anyone with them can reach "
                        "your office network. Turn the VPN on when you're outside, then open Network Doctor." %
                        (server, psk, user, pw))
                    self._log_event("info", "Set up the phone L2TP/IPsec VPN on the router (user %s)." % user, "VPN")
                else:
                    messagebox.showwarning(APP, msg)
            self.q.put(("call", done))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _direct_remote_setup(self):
        """Remote access WITHOUT Tailscale and with nothing to install or toggle on the phone (Rakesh, 9 Dec):
        forward one router port straight to this PC's Network Doctor app, then save the public address so the phone
        adopts it and connects from anywhere. The app's token stays required on every call, so the open port is not
        an open door. Needs the router login saved. Runs off the UI thread."""
        from tkinter import messagebox
        port = SH.HTTP_PORT
        if not messagebox.askyesno(APP,
                "Turn on remote access WITHOUT Tailscale?\n\n"
                "This forwards ONE port on your router (TCP %d) straight to this PC, so your phone reaches the "
                "office from anywhere - no Tailscale, no VPN, nothing to install or switch on. It works because "
                "the app always requires your phone's saved key, so the open port cannot be used without it; the "
                "router admin, WinBox and API stay closed.\n\n"
                "This needs the router login saved in Setup, and your office to have a fixed public IP. Continue?"
                % port):
            return
        pc_ip = getattr(self, "lip", "") or ""
        self.var_remote_info.set("")

        def work():
            import nd_routeros as RO
            import nd_net as NET
            msg, ok, pub, cgnat = "", False, "", None
            try:
                c = RO.from_settings(self._settings(), self.gw)
                if not c:
                    msg = "No router login saved. Add it in Setup (router user + password), then try again."
                else:
                    # FIRST check the office is actually reachable from the internet. Behind carrier-grade NAT
                    # (common on Jio/Airtel) a port-forward silently does nothing - which is why this kept failing
                    # (Rakesh, 11 Dec). If CGNAT, do NOT set up a dead forward; steer to Tailscale.
                    router_wan = ""
                    try:
                        with c:
                            router_wan = c.public_ip() if hasattr(c, "public_ip") else ""
                    except Exception:  # noqa: BLE001
                        router_wan = ""
                    cg = NET.cgnat_status(router_wan)
                    if cg.get("verdict") == "cgnat":
                        cgnat = cg
                        raise _StopDirect()
                    with c:
                        err = c.setup_direct_remote(pc_ip, pub_port=port, pc_port=port)
                        try:
                            pub = c.public_ip() if hasattr(c, "public_ip") else ""
                        except Exception:  # noqa: BLE001
                            pub = ""
                    if err:
                        msg = "The router refused the port-forward: %s\n\n(The router login may need write rights.)" % err
                    else:
                        ok = True
                        if pub:
                            addr = "http://%s:%d" % (pub, port)
                            self._settings()["remote_addr"] = addr      # phone adopts this as its remote hint
                            self._save_settings()
                            self._rhint = None       # drop the 5-minute cache so the NEW address goes out now
                            try:
                                if getattr(self, "share", None):
                                    self.share.remote_addr = addr       # so /api/hello hands the new address to phones
                            except Exception:  # noqa: BLE001
                                pass
                            self._rhint = None                          # clear the cache so the hint updates now
                        # widen the Windows Firewall rule to accept the connection coming from the INTERNET (the
                        # port-forward delivers it from an internet source, which the local-subnet rule would drop)
                        import threading as _th
                        _th.Thread(target=self._ensure_phone_firewall, daemon=True).start()
                        self._rebaseline_config_async("direct remote access setup")
            except _StopDirect:
                pass          # CGNAT detected - handled in done() below
            except Exception as e:  # noqa: BLE001
                msg = "Could not set up direct remote access: %s" % e

            def done():
                if cgnat:
                    # the office is behind CGNAT: a port-forward can never be reached. Explain plainly and offer the
                    # one thing that DOES work through CGNAT - Tailscale (Rakesh, 11 Dec: it didn't work without it).
                    if messagebox.askyesno(APP,
                        "Remote access without Tailscale will NOT work for this office.\n\n%s\n\n"
                        "This is why it kept failing before - not a setup mistake. The reliable fix is Tailscale, "
                        "which connects your phone and this PC through an encrypted link that works even behind "
                        "carrier-grade NAT, from anywhere.\n\nTurn on Tailscale remote access now?" % cgnat.get("reason", "")):
                        self._remote_access_setup()
                    self._log_event("info", "Direct remote access not possible (CGNAT: %s). Offered Tailscale."
                                    % cgnat.get("reason", "")[:120], "Remote")
                    return
                if ok:
                    where = ("http://%s:%d" % (pub, port)) if pub else \
                        ("http://<your office public IP>:%d (ask your ISP, or see the router's WAN address)" % port)
                    messagebox.showinfo(APP,
                        "Direct remote access is ON. Nothing to install on the phone.\n\n"
                        "On office Wi-Fi, open Network Doctor on the phone once - it saves this address by itself:\n\n"
                        "  %s\n\n"
                        "After that, from anywhere (mobile data, home), just open the app - it connects over this "
                        "address automatically. Keep this PC on with Network Doctor running. Your phone's saved key "
                        "is still required, so no one else can get in." % where)
                    self._log_event("info", "Turned on direct remote access (router port-forward TCP %d -> this PC)." % port, "Remote")
                else:
                    messagebox.showwarning(APP, msg)
            self.q.put(("call", done))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _direct_remote_undo(self):
        from tkinter import messagebox
        if not messagebox.askyesno(APP, "Turn off direct remote access?\n\nThis removes the router port-forward, so "
                                   "the phone can no longer reach the office from outside over the public IP."):
            return

        def work():
            import nd_routeros as RO
            msg, ok = "", False
            try:
                c = RO.from_settings(self._settings(), self.gw)
                if c:
                    with c:
                        c.undo_direct_remote()
                    ok = True
                    self._settings()["remote_addr"] = ""
                    self._save_settings()
                    self._rhint = None
                    import threading as _th
                    _th.Thread(target=self._ensure_phone_firewall, daemon=True).start()  # narrow back to LAN-only
                    self._rebaseline_config_async("direct remote access off")
                else:
                    msg = "No router login saved."
            except Exception as e:  # noqa: BLE001
                msg = "Could not turn it off: %s" % e
            self.q.put(("call", lambda: messagebox.showinfo(APP, "Direct remote access is off.") if ok
                        else messagebox.showwarning(APP, msg)))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _vpn_undo(self):
        from tkinter import messagebox
        if not messagebox.askyesno(APP, "Turn off the phone VPN?\n\nThis removes the VPN from the router. Your "
                                   "phone will no longer be able to connect from outside over the public IP "
                                   "(Tailscale remote access, if set up, still works)."):
            return

        def work():
            import nd_routeros as RO
            msg = "Could not turn off the VPN."
            try:
                c = RO.from_settings(self._settings(), self.gw)
                if not c:
                    msg = "No router login saved."
                else:
                    with c:
                        err = c.undo_l2tp_vpn()
                    msg = "The router refused: %s" % err if err else "Phone VPN turned off."
                    if not err:
                        self._rebaseline_config_async("phone VPN removed")
            except Exception as e:  # noqa: BLE001
                msg = "Could not turn off the VPN: %s" % e
            self.q.put(("call", lambda: messagebox.showinfo(APP, msg)))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _remote_access_help(self):
        from tkinter import messagebox
        messagebox.showinfo(APP,
            "Remote access lets you use the phone app from anywhere, not just the office Wi-Fi.\n\n"
            "It uses Tailscale - a free, encrypted private network. Your PC gets a fixed address (100.x.x.x) "
            "that never changes and is NOT open to the public internet; only your own signed-in devices can "
            "reach it.\n\n"
            "1. Press 'Turn on remote access'. Network Doctor installs Tailscale and opens the sign-in page.\n"
            "2. Sign in with Google/Microsoft (your choice) - you do this yourself; Network Doctor never sees "
            "your password.\n"
            "3. Install the Tailscale app on your phone and sign in with the SAME account.\n\n"
            "That's it. The phone picks up the PC's address automatically next time it connects on the office "
            "Wi-Fi, then works from outside too. Keep this PC switched on.")

    def _remote_access_setup(self):
        """One click to turn on remote access. Installs Tailscale (winget) if missing and opens its sign-in. The
        user signs in themselves in the Tailscale window - Network Doctor never handles the account or password.
        After sign-in the 100.x address appears and auto-advertises to the phone. Runs off the UI thread."""
        from tkinter import messagebox
        if not core.IS_WIN:
            messagebox.showinfo(APP, "Remote access setup runs on the Windows PC that hosts Network Doctor.")
            return
        if self._remote_hint():
            messagebox.showinfo(APP, "Remote access is already on. The phone will use it automatically from "
                                "outside the office.")
            return
        if not messagebox.askyesno(APP,
                "Turn on remote access?\n\nNetwork Doctor will install Tailscale (a free, encrypted private "
                "network) and open its sign-in page. You sign in yourself - Network Doctor never sees your "
                "password. Then install Tailscale on your phone with the same account.\n\nContinue?"):
            return
        self.var_remote_info.set("installing Tailscale...")

        def work():
            import subprocess as _sp
            kw = dict(capture_output=True, text=True, stdin=_sp.DEVNULL, errors="replace", timeout=300)
            kw["creationflags"] = 0x08000000
            ok = False
            ts = r"C:\Program Files\Tailscale\tailscale.exe"
            try:
                if not os.path.exists(ts):
                    # winget is on Windows 10/11 by default; a silent machine-wide install, no credentials needed.
                    _sp.run(["winget", "install", "--id", "tailscale.tailscale", "-e", "--silent",
                             "--accept-source-agreements", "--accept-package-agreements"], **kw)
                if os.path.exists(ts):
                    # 'tailscale up' opens the sign-in URL in the user's browser - THEY sign in, we never touch it.
                    _sp.Popen([ts, "up"], creationflags=0x08000000)
                    ok = True
            except Exception:  # noqa: BLE001
                ok = False

            def done():
                if ok:
                    self.var_remote_info.set("sign-in opened - finish it in the Tailscale window, then it turns on")
                    messagebox.showinfo(APP, "Tailscale is installed and its sign-in has opened.\n\nSign in there "
                                        "(Google/Microsoft - your choice), then install Tailscale on your phone "
                                        "with the SAME account. The phone will find this PC automatically.")
                else:
                    self.var_remote_info.set("could not install automatically")
                    messagebox.showwarning(APP, "Could not install Tailscale automatically. Install it once from "
                                           "https://tailscale.com/download, sign in, and remote access turns on "
                                           "by itself - no other setup needed.")
                self.after(4000, self._remote_access_refresh)
            self.q.put(("call", done))

        import threading
        threading.Thread(target=work, daemon=True).start()

    def _remote_hint(self):
        """A STABLE address the phone can use from outside the office. In order of preference:
        0. The public HTTPS tunnel (public_report_url, e.g. https://nd.pacheriya.com) - the MOST stable: real HTTPS,
           no port-forward, survives the office IP changing, nothing to install on the phone. Rakesh, 16 Dec: the
           phone was auto-adopting the OLD direct public-IP (unstable) instead of the tunnel; the tunnel now wins so
           the phone auto-switches to it.
        1. A direct port-forward the user turned on - saved as 'remote_addr', e.g. http://<public-ip>:8787.
        2. The PC's Tailscale IP, when Tailscale is running. Cached for 5 minutes."""
        now = time.time()
        c = getattr(self, "_rhint", None)
        if c and now - c[0] < 300:
            return c[1]
        # 0. the public tunnel wins - it is the stable remote address
        try:
            tunnel = (self._settings().get("public_report_url") or "").strip()
        except Exception:  # noqa: BLE001
            tunnel = ""
        if tunnel.startswith("http"):
            self._rhint = (now, tunnel)
            return tunnel
        # 1. a saved direct-remote address (no Tailscale needed)
        try:
            direct = (self._settings().get("remote_addr") or "").strip()
        except Exception:  # noqa: BLE001
            direct = ""
        if direct:
            if "://" not in direct:
                direct = "http://" + direct
            self._rhint = (now, direct)
            return direct
        hint = ""
        try:
            exe = "tailscale"
            if core.IS_WIN:
                alt = r"C:\Program Files\Tailscale\tailscale.exe"
                if os.path.exists(alt):
                    exe = alt
            kw = dict(capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=4, errors="replace")
            if core.IS_WIN:
                kw["creationflags"] = 0x08000000
            out = subprocess.run([exe, "ip", "-4"], **kw).stdout or ""
            for line in out.splitlines():
                ip = line.strip()
                p = ip.split(".")
                if len(p) == 4 and all(x.isdigit() for x in p) and p[0] == "100":  # 100.x = Tailscale (CGNAT range)
                    hint = f"http://{ip}:{SH.HTTP_PORT}"
                    break
        except Exception:
            hint = ""
        self._rhint = (now, hint)
        return hint

    def _claude_report_text(self):
        """The same 'Send to Claude' bundle the desktop builds, as plain text, for the PHONE to show and copy
        (Rakesh, 14 Dec). Lists every recurring problem the app couldn't fix itself, with its history - the exact
        thing to paste to Claude for a permanent fix. Returns '' when nothing needs Claude. Never raises."""
        try:
            import nd_issues as ISS
            items = list(getattr(self.alert_log, "items", []))
            fleet = ISS.beacon_fleet(items)
            rows = [r for r in ISS.top_issues(items, days=1, n=20) if ISS.needs_claude(r, fleet)]
            if not rows:
                return ""
            parts = ["# Network Doctor - %d recurring issue(s) needing a permanent fix\n" % len(rows)]
            for r in rows:
                note = ""
                try:
                    import nd_brain as BR
                    note = "; ".join(BR.decide(self._brain(), r["title"], r["kind"]).get("why", []))
                except Exception:  # noqa: BLE001
                    pass
                parts.append(ISS.claude_report(r, items, code="", brain_note=note))
                parts.append("\n---\n")
            return "\n".join(parts)
        except Exception:  # noqa: BLE001
            return ""

    def _snapshot(self):
        """Everything the phone app shows. Runs on the phone-link thread: reads data only, never Tk.

        CACHED for a few seconds: building the snapshot reads every PC's health/report files, the device
        inventory (up to 600), the network map and the fixer summary - several seconds of disk work. The phone
        polls every ~6s and the brain-pack publisher calls this too, so without a cache each poll rebuilt the lot
        inside the HTTP thread and timed out, which showed as 'office PC not reachable' while the PC was fine
        (Rakesh, 10 Dec). A 4s cache means rapid/concurrent calls get the last build instantly; the data is still
        effectively live. The cache is held under a lock so two threads never build at once."""
        import threading as _th
        now0 = time.time()
        lock = getattr(self, "_snap_lock", None)
        if lock is None:
            lock = self._snap_lock = _th.Lock()
        cached = getattr(self, "_snap_cache", None)
        if cached and (now0 - cached[0]) < 4.0:
            return cached[1]
        with lock:
            cached = getattr(self, "_snap_cache", None)      # another thread may have just built it
            if cached and (time.time() - cached[0]) < 4.0:
                return cached[1]
            snap = self._snapshot_build()
            self._snap_cache = (time.time(), snap)
            return snap

    def _snapshot_build(self):
        """The actual (uncached) snapshot build. See _snapshot for why this is wrapped in a short cache."""
        mon = self.mon
        rates = mon.traffic.rates(120) if mon and mon.last_flow else {}
        devs = []
        for d in list(self.devices):
            typ, why = M.ip_type(d, mon, self.db, self.raw) if d.get("online") else ("", "")
            r = (rates.get(d.get("ip")) or {}) if d.get("online") else {}   # live rate only for online devices
            devs.append({"name": d.get("name", ""), "ip": d.get("ip", ""),
                         "ips": sorted(d.get("ips", []), key=core.ip_key), "mac": d.get("mac") or "",
                         "vendor": d.get("vendor", ""), "category": d.get("category", ""),
                         "reason": d.get("reason", ""), "status": d.get("status", ""), "online": bool(d.get("online")),
                         "ip_type": typ, "ip_type_why": why, "ports": d.get("ports", []), "dept": d.get("dept", ""),
                         "services": [core.PORTS.get(x, str(x)) for x in d.get("ports", [])],
                         "web_port": (d.get("http") or {}).get("port"), "notes": d.get("notes", []),
                         "random_mac": bool(d.get("random")), "down_bps": r.get("down_bps"), "up_bps": r.get("up_bps")})
        finds, missing = M.rca_network(mon, list(self.devices), list(self.issues), self.db)
        now = time.time()
        try:
            import nd_phones
            phones = nd_phones.phones(EP.reports_dir(self._settings().get("endpoint_dir") or ""))
            pol = (self._settings().get("share", {}) or {}).get("phone_policies", {}) or {}
            for ph in phones:
                ph["policy"] = pol.get(ph.get("id"), {})
        except Exception:  # noqa: BLE001 - the phone list must never break the whole snapshot
            phones = []
        snap = {"pc": socket.gethostname(), "version": VERSION, "time": now, "network": self.net,
                "gateway": self.gw, "pc_ip": self.lip, "remote_hint": self._remote_hint(), "phones": phones,
                "devices": devs, "issues": list(self.issues),
                "checks": [{"name": n, "result": r, "detail": x} for n, r, x in self.checks],
                "rca": {"findings": finds, "missing": missing},
                "scan": dict((self.raw or {}).get("meta", {}), tests=None) if self.raw else None,
                "scanning": bool(getattr(self, "scanning", False)), "monitor": None,
                "auto": {"summary": self.quick_summary, "last_check": self.last_quick_t or None,
                         "active_alerts": [dict(v) for v in list(self.alerts_active.values())]},
                "watch": [{"name": v.get("name"), "ip": v.get("ip"), "down": bool(v.get("down_since")),
                           "rtt": v.get("rtt"), "downs": v.get("downs", 0)} for v in list(self.watch_state.values())],
                "pchealth": self._pchealth_snapshot(), "cleaning": self._cleaning_snapshot()}
        snap["checklist"] = list(getattr(self, "_checklist_cache", []))
        # DPDP / IT-compliance block for the PHONE (Rakesh, 16 Dec: "add all in phone app also"). The same fleet
        # snapshot + breach register the desktop Compliance page shows, so the phone can display the cards, the
        # per-PC verdict list and the breach register without a second request. Cheap + cached-cheap; never breaks
        # the snapshot (a failure just omits the block).
        try:
            import nd_dpdp as _DP
            import nd_dpdp_compliance as _DC
            _folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            _seen, _assess, _pcs = set(), [], []
            for _d in EP.read_reports(_folder):
                _host = (_d.get("hostname") or "").strip()
                if not _host or _host.upper() in _seen:
                    continue
                _seen.add(_host.upper())
                _hw = _d.get("hw") if isinstance(_d.get("hw"), dict) else {}
                _a = _DP.assess(_hw)
                _assess.append((_host, _a))
                _reason = "; ".join(_a.get("fixes", [])) or ("Compliant - no action needed"
                                                             if _a.get("verdict") == "OK" else "")
                _pcs.append({"pc": _host, "verdict": _a.get("verdict", ""),
                             "os": _a.get("os_text", ""), "win11": _a.get("cpu_win11_text", ""),
                             "reason": _reason[:200]})
            _fs = _DC.fleet_snapshot(_assess)
            try:
                _al = self.alert_log.recent(5000) if getattr(self, "alert_log", None) else []
            except Exception:  # noqa: BLE001
                _al = []
            _reg = _DC.breach_register(_al)
            _, _n72 = _DC.register_within_hours(_reg, 72)
            snap["compliance"] = {
                "compliant_pct": _fs.get("compliant_pct", 0), "total": _fs.get("total", 0),
                "verdicts": _fs.get("verdicts", {}), "controls": _fs.get("controls", []),
                "lines": _DC.readiness_lines(_fs, _reg),
                "pcs": _pcs,
                "incidents": len(_reg), "incidents_72h": _n72,
                "register": [{"when": r["when"], "pc": r["pc"], "severity": r["severity"],
                              "action": r["action"], "summary": r["summary"]} for r in _reg[:200]],
            }
        except Exception:  # noqa: BLE001
            snap["compliance"] = None
        # A ready-to-copy "Send to Claude" bundle for the PHONE (Rakesh, 14 Dec: show the diagnosis on mobile and let
        # it auto-copy for Claude, like the desktop). Same recurring-issue list the desktop banner uses; built here so
        # the phone just displays and copies the text. Kept small and cached-cheap; never breaks the snapshot.
        try:
            snap["claude_report"] = self._claude_report_text()
        except Exception:  # noqa: BLE001
            snap["claude_report"] = ""
        alerts = []
        import nd_pchealth as _PHv
        for x in self.alert_log.recent(80):
            r = AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)
            try:
                verdict = _PHv.judge_alert(r["kind"], x.get("ip", ""), x["text"],
                                           fleet=getattr(self, "_beacon_fleet", None)).get("verdict", "check")
            except Exception:  # noqa: BLE001
                verdict = "check"
            # the PC the alert is about (its text is "PCNAME: ...") and the one-press PC repair for its kind, so the
            # phone's Troubleshoot can show a real "Fix on the PC" button instead of a dead-end (Rakesh, 11 Dec).
            # The repair is looked up by explain()'s kind AND the agent's own kind the text names (a full disk / slow
            # PC / file-system error was "pc_health" and got no button - Rakesh, 14 Dec), and only for a PC that
            # reports: with no PC name the phone used to send no 'pc', which queued the repair on EVERY PC.
            pc_name = AL.alert_pc(x.get("text") or "", x.get("pc") or "")
            rep = self._alert_pc_repair(x, r["kind"]) or {}
            if rep:
                pc_name = rep["pc"]
            pc_job, pc_job_label = rep.get("job"), rep.get("label")
            # a flagged risky download isn't a one-press "fix" - it's a keep-or-remove decision, so give the phone
            # both choices for that PC (Rakesh, 12 Dec: chat with the user, then keep or remove).
            pc_choices = []
            if r["kind"] == "risky_download" and pc_name:
                pc_choices = [{"job": "approve-downloads", "label": "Keep (approve)"},
                              {"job": "remove-downloads", "label": "Remove"}]
            alerts.append({"id": x["id"], "t": x["t"], "last": x["last"], "prio": x["prio"],
                           "pc_choices": pc_choices,
                           "prio_text": AL.PRIO[x["prio"]], "text": x["text"], "title": r["title"], "why": r["why"],
                           "fix": x["fix"], "status": x.get("status", ""), "count": x.get("count", 1),
                           "kind": r["kind"],                         # so the phone can group/filter by type
                           "verdict": verdict,                        # genuine / likely_false / check - for the phone's real-only view
                           # "", "trying", "done" - handling state; an automatic PC repair stores "trying: <what>" /
                           # "done: <what>", so the phone gets the plain state word plus the note to show
                           "autofix": PAF.autofix_state(x.get("autofix", "")),
                           # e.g. "needs a router login to self-fix", or what an automatic PC repair did
                           "auto_note": x.get("auto_note", "") or (
                               x.get("autofix", "") if ": " in str(x.get("autofix", "")) else ""),
                           "auto_safe": r["kind"] in AL.AUTO_SAFE,    # the brain CAN auto-fix this kind
                           "pc": pc_name,                             # which office PC this alert is about
                           "pc_job": pc_job or "",                    # the agent job that fixes this kind on that PC
                           "pc_job_label": pc_job_label or "",
                           "steps": r["steps"], "ip": x.get("ip", ""),
                           "fixes": [f["label"] for f in r["auto"] if f["where"] in ("router", "router_read")],
                           "pc_fixes": [f["label"] + ": " + f["cmd"] for f in r["auto"] if f["where"] == "pc"]})
        snap["alerts"] = alerts
        # Approval queue: open alerts that HAVE a one-press router/PC fix but were NOT auto-applied (not auto-
        # safe, or no router login). The phone surfaces these for the user to Approve / Reject / Ask Claude
        # (Rakesh, 24 Nov). Each carries the fix label the phone will run via alert_fix if approved.
        pending = []
        for x in self.alert_log.recent(200):
            if x.get("status") != "open" or x.get("approval") == "rejected":
                continue
            r = AL.explain(x["text"], x["sev"], self.lip, self.gw, self.net)
            fx = [f for f in r["auto"] if f["where"] == "router"]
            if fx and r["kind"] not in AL.AUTO_SAFE:          # has a fix but needs a human yes
                pending.append({"id": x["id"], "prio": x["prio"], "prio_text": AL.PRIO[x["prio"]],
                                "title": r["title"], "text": x["text"], "fix": fx[0]["label"],
                                "why": r["why"], "ip": x.get("ip", "")})
        snap["pending_approval"] = pending
        # Auto-containment: PCs the agent has cut off (or limited). Each carries the three actions the phone
        # shows - Undo (full internet back), Limited (only the bad address stays blocked), Turn off auto-protect
        # for this PC - so Rakesh "just gets notified and can select undo or limited quarantine" (2 Dec).
        contained = []
        try:
            for c in EP.contained_pcs(EP.reports_dir(self._settings().get("endpoint_dir") or "")):
                contained.append({"pc": c["pc"], "state": c["state"], "when": c.get("when"),
                                  "detail": c.get("detail", ""),
                                  "actions": [{"action": "uncontain", "label": "Undo - full internet"},
                                              {"action": "contain_limited", "label": "Limited - block only the bad address"},
                                              {"action": "netshield_off", "label": "Turn off auto-protect for this PC"}]})
        except Exception:  # noqa: BLE001
            pass
        snap["contained"] = contained
        # Live PCs for the phone: one row per reporting agent PC with the real CPU/RAM/disk, its health state,
        # how fresh the last report is, and whether the agent is too old to self-update - the same data the
        # desktop Live PCs menu shows (Rakesh, 2 Dec: "update the phone app also for the same"). Read-only.
        livepcs = []
        try:
            folder = EP.default_dirs(self._settings().get("endpoint_dir") or "")
            old_n = 0
            pc_rows = EP.live_pcs(folder, now=now)
            down_pcs = []
            for r in pc_rows:
                if r.get("renamed_away"):
                    continue                     # a renamed PC's old name is retired, not shown on the phone either
                if r.get("agent_old"):
                    old_n += 1
                if r.get("stale"):
                    down_pcs.append(r.get("pc") or r.get("ip") or "?")
                livepcs.append({"pc": r["pc"], "ip": r.get("ip", ""), "agent": r.get("agent", ""),
                                "agent_old": bool(r.get("agent_old")),
                                "cpu": r.get("cpu", ""), "ram": r.get("ram", ""), "disk": r.get("disk", ""),
                                "last": r.get("last", ""), "fresh": r.get("fresh", ""),
                                "stale": bool(r.get("stale")), "worst": r.get("worst", "ok"),
                                "contained": r.get("contained", ""),
                                "paused": self._agent_paused(r["pc"]),   # IT stopped monitoring on this PC
                                "findings": r.get("findings", []),
                                # inventory columns, same as the PC app (Rakesh, 12 Dec)
                                "eth": r.get("eth", ""), "disk_status": r.get("disk_status", ""),
                                "nalerts": r.get("nalerts", 0), "ncrit": r.get("ncrit", 0),
                                # Full system info so the phone shows the same specs/usage as the PC app detail
                                # pane (Rakesh, 9 Dec: "I need all functions on mobile also").
                                "os": r.get("os", ""), "os_version": r.get("os_version", ""),
                                "cpu_name": r.get("cpu_name", ""), "model": r.get("model", ""),
                                "serial": r.get("serial", ""), "uptime": r.get("uptime", ""),
                                "ram_gb": r.get("ram_gb"), "mem_used_pct": r.get("mem_used_pct", ""),
                                "disk_gb": r.get("disk_gb"), "disk_free_gb": r.get("disk_free_gb")})
            snap["livepcs_old"] = old_n          # how many agents the "Update all agents" button would fix
            snap["can_update_agents"] = bool(DP.admin_creds(self._settings().get("admin_logins") or []))
            # disconnected important devices + PCs that dropped off, for the phone's own "Disconnected" view
            try:
                disc = [{"name": d.get("name", ""), "ip": d.get("ip", ""), "kind": d.get("kind", ""),
                         "last_seen": d.get("last_seen", ""), "reason": d.get("reason", ""),
                         "new_ip": d.get("new_ip", "")}
                        for d in self._disconnected_reason(core.disconnected_important(list(self.devices)))]
            except Exception:  # noqa: BLE001
                disc = []
            try:
                appeared = [{"name": d.get("name", ""), "ip": d.get("ip", ""), "kind": d.get("kind", ""),
                             "since": d.get("since", "")} for d in core.recently_appeared_important(list(self.devices))]
            except Exception:  # noqa: BLE001
                appeared = []
            snap["disconnected"] = {"devices": disc, "pcs": down_pcs, "appeared": appeared}
        except Exception:  # noqa: BLE001
            pass
        snap["livepcs"] = livepcs
        # Standby-brain hint: tell the phone the IP of the agent PC that will answer if THIS PC goes offline, so the
        # phone can fail over to it automatically (Rakesh, 10 Dec: don't rely on the PC). The election scans the
        # share, so we DON'T redo it on every snapshot - the brain-pack publisher computes it once a minute and
        # stashes it in _standby_ip; we just read that here. Keeps the snapshot (and so each phone poll) fast.
        snap["standby"] = getattr(self, "_standby_ip", "")
        # Fixer summary & appearance patterns for the phone (Rakesh, 10 Dec: "what about the mobile app"). Same data
        # the desktop Root cause 'Fixer summary & patterns' shows - which signals are mass false alarms, which are
        # genuine, the fixer's track record, and recent auto-fixes - so the phone can show it too.
        try:
            fs = self._fix_summary_data(now=now)
            # keep the phone payload small: drop long PC lists on big mass groups, cap signals
            for sg in fs.get("signals", []):
                if len(sg.get("pcs", [])) > 8:
                    sg["pcs"] = sg["pcs"][:8]
            fs["signals"] = fs.get("signals", [])[:40]
            fs["fixer_recent"] = fs.get("fixer_recent", [])[:12]
            snap["fixer_summary"] = fs
        except Exception:  # noqa: BLE001
            snap["fixer_summary"] = None
        # Security brain: how much the office-wide threat memory has learned, for the phone (Rakesh, 9 Dec).
        try:
            snap["brain"] = {"summary": TBRAIN.summary(EP.default_dirs(self._settings().get("endpoint_dir") or ""), now=now),
                             "learned": len(TBRAIN.learned_bad(EP.default_dirs(self._settings().get("endpoint_dir") or ""), now=now))}
        except Exception:  # noqa: BLE001
            snap["brain"] = {"summary": "", "learned": 0}
        # Background phone push: the topic used to be created ONLY when the phone sent a push_setup action,
        # which never fired for Rakesh - so push_topic stayed empty and every push silently no-opped (Rakesh,
        # 1 Dec: "phone does not notify, it just shows when I open the app"). Create it here on first snapshot
        # so the phone always has a real topic to subscribe to, with no manual setup step.
        st = self._settings()
        if not st.get("push_topic"):
            try:
                import nd_push as PUSH
                st["push_topic"] = PUSH.new_topic()
                st.setdefault("push_enabled", True)
                self._save_settings()
            except Exception:  # noqa: BLE001 - push is best-effort, never block the snapshot
                pass
        snap["push_topic"] = st.get("push_topic", "")   # phone subscribes to this ntfy topic
        snap["fixes"] = [{"id": e["id"], "kind": e["kind"], "title": e["title"], "mac": e.get("mac"),
                          "ip": e.get("ip"), "status": e["status"], "at": e["at"], "note": e.get("note", ""),
                          "undoable": bool(e.get("undo_cmd"))}
                         for e in sorted(self._fix_history(), key=lambda e: -e["at"])[:60]]
        snap["fix_stats"] = AF.stats_summary(self._fix_stats())
        snap["trusted_apps"] = self.usage.trusted_apps() if getattr(self, "usage", None) else []
        snap["router_login"] = bool(RO.from_settings(self._settings(), self.gw))
        snap["phone_api"] = 3
        snap["pro"] = bool(core.IS_PRO)
        if core.IS_PRO:
            snap["defense"] = self._defense_status()
            snap["audit"] = (self.audit.recent(60) if getattr(self, "audit", None) else [])
            snap["accounts"] = list(self.accounts.users().keys()) if getattr(self, "accounts", None) else []
        try:
            bad, ports = self.map.problems()
            root = T.build_map(list(self.devices), self.db, self.gw, bad, ports)

            def node(n, depth=0):
                d = n.get("dev") or {}
                return {"label": n.get("label", ""), "sub": n.get("sub", ""), "kind": n.get("kind", ""),
                        "bad": n.get("bad") or n.get("child_bad") or "", "ip": d.get("ip", ""), "mac": d.get("mac", ""),
                        "children": [node(c, depth + 1) for c in n.get("children", [])] if depth < 8 else []}
            snap["map"] = node(root)
        except Exception:
            snap["map"] = None
        if not getattr(self, "_cmd_lib", None):
            self._cmd_lib = [{"i": i, "group": c[0], "where": c[1], "name": c[2], "cmd": c[3], "use": c[4]}
                             for i, c in enumerate(T.COMMANDS)]
        snap["commands"] = self._cmd_lib
        try:
            import nd_slow
            snap["slow_sites"] = [{"label": a, "url": b} for a, b in nd_slow.COMMON_SITES]
        except Exception:
            snap["slow_sites"] = []
        snap["line_mbps"] = self._settings().get("line_mbps") or 100
        snap["usage"] = self._usage_snapshot()
        try:
            leases = [{"mac-address": m, "address": v.get("ip", ""), "host-name": v.get("host", "")}
                      for m, v in ((self.raw or {}).get("leases") or {}).items()]
            keep = ("name", "ip", "mac", "vendor", "category", "host", "dept", "location", "status", "first_seen",
                    "os", "model", "serial", "cpu", "ram_gb", "disk_gb", "disk_free_gb", "user", "online",
                    "maker", "ram_detail", "disks", "gpu", "monitors", "keyboards", "mice", "printers", "antivirus",
                    "firewall", "driver_problems", "last_update", "bios", "software_count", "flag_text")
            snap["inventory"] = [{k: r.get(k, "") for k in keep}
                                 for r in T.inventory_rows(list(self.devices), self.db, leases)][:600]
        except Exception:
            snap["inventory"] = []
        if mon:
            names = {d["ip"]: d.get("name", "") for d in devs}
            online_ips = {d["ip"] for d in devs if d.get("online")}
            # Same active-only filter as the desktop Live monitor: drop a device that is neither online nor moving
            # data now, so an ex-employee's offline phone doesn't linger on the phone's usage list either, and an
            # unknown active talker is labelled instead of blank (Rakesh, 10 Dec).
            talk = []
            for ip, r in rates.items():
                active = (r["down_bps"] + r["up_bps"]) > 0 or sum(mon.traffic.window_total(ip, 600)) > 0
                if active or ip in online_ips:
                    talk.append((ip, r))
            talk = sorted(talk, key=lambda x: -(x[1]["down_bps"] + x[1]["up_bps"]))[:15]
            cache = dict(getattr(self, "_app_cache", {}))  # main app / website per device (Live monitor)
            def talk_name(ip):
                return names.get(ip) or (ip if ip in online_ips else "unknown device %s (not in last scan)" % ip)
            snap["monitor"] = {
                "status": mon.feed_status(), "running": mon.running,
                "samples": [[round(t), b, m] for t, b, m in mon.samples_copy(now - 600)][::2],
                "events": [{"t": e["t"], "sev": e["sev"], "src": e["src"], "text": e["text"]}
                           for e in mon.events_copy()[-150:] if e["sev"] != "debug"][::-1],
                "links_down": {k: [t for t, st in v if st == "down" and t > now - 3600]
                               for k, v in mon.links_copy().items()},
                "talkers": [{"ip": ip, "name": talk_name(ip), "down_bps": r["down_bps"], "up_bps": r["up_bps"],
                             "last10": sum(mon.traffic.window_total(ip, 600)),
                             "app": (cache.get(ip) or ("", ""))[1], "site": (cache.get(ip) or ("",) * 6)[5],
                             "risk": (cache.get(ip) or ("",) * 3)[2]} for ip, r in talk]}
        return snap

    def _usage_snapshot(self):
        """Usage for the phone app (today and 7 days, advisor), refreshed at most once a minute."""
        c = getattr(self, "_usage_snap_cache", None)
        if c and time.time() - c[0] < 60:
            return c[1]
        out = None
        if self.usage:
            try:
                def cut(sm):
                    return {"start": sm["start"], "end": sm["end"], "cats": sm["cats"],
                            "apps": [dict(x, trusted=self.usage.is_trusted(x["app"])) for x in sm["apps"][:25]],
                            "sites": [dict(x, site=US.pretty_site(x["site"])) for x in sm["sites"][:25]],
                            "devices": sm["devices"][:60]}
                # names for device IPs, so the phone can show "Rahul" not "192.168.0.57" in the top-users chart
                dnames = {d.get("ip"): (d.get("name") or d.get("ip")) for d in list(self.devices)}
                heavy = [dict(h, name=dnames.get(h["dev"], h["dev"])) for h in self.usage.heavy_downloads(days=14)]
                out = {"today": cut(self.usage.summary(1)), "week": cut(self.usage.summary(7)),
                       "insights": self.usage.insights(), "labels": US.CAT_LABEL,
                       "trusted_apps": self.usage.trusted_apps(),
                       # newest PC features for the phone: occasional heavy-download sites (movie/game) + the
                       # top-10 lists are derived on the phone from week apps/sites/devices already sent above.
                       "heavy": heavy[:30], "dev_names": dnames}
            except Exception:
                out = None
        self._usage_snap_cache = (time.time(), out)
        return out

    # ---------------------------------------------------------------- online updates (GitHub Releases)
    @staticmethod
    def _read_json(path):
        try:
            with open(path, encoding="utf-8") as f:
                d = json.load(f)
            return d if isinstance(d, dict) else None
        except Exception:
            return None

    def _settings(self):
        if not hasattr(self, "_set"):
            # If settings.json is ever torn/corrupt, recover from the .bak backup before falling back to a
            # blank dict - a blank dict would silently wipe every saved tag, camera login, whitelist and
            # ignored problem (a "new bug every day with no update"). See _save_settings for the atomic write.
            p = os.path.join(core.DATA_DIR, "settings.json")
            self._set = self._read_json(p) or self._read_json(p + ".bak") or {}
            # .70 is reserved for Rakesh's own PC - the IP planner must never auto-assign it to another device
            # (Rakesh, 20 Nov). Seed it once; after that the user's own edits to reserved_ips are kept.
            if "reserved_ips" not in self._set:
                self._set["reserved_ips"] = ["192.168.0.70"]
        return self._set

    def _save_settings(self):
        # Atomic write: dump to a temp file, fsync, keep the last good file as .bak, then os.replace() it in.
        # os.replace is atomic on Windows and POSIX, so a reader (or a colliding writer) can never see a
        # half-written settings.json - the file class of "settings wiped itself overnight" bug is gone.
        try:
            os.makedirs(core.DATA_DIR, exist_ok=True)
            path = os.path.join(core.DATA_DIR, "settings.json")
            tmp = path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(self._settings(), f, indent=1)
                f.flush()
                try:
                    os.fsync(f.fileno())
                except Exception:
                    pass
            if os.path.exists(path):
                try:
                    os.replace(path, path + ".bak")   # last known-good backup
                except Exception:
                    pass
            os.replace(tmp, path)
        except Exception:
            pass

    def _backup_dir(self):
        import os as _os
        d = (self._settings().get("backup_dir") or "").strip() \
            or _os.path.join(_os.path.expanduser("~"), "NetworkDoctor-Backups")
        try:
            _os.makedirs(d, exist_ok=True)
        except OSError:
            d = _os.path.join(_os.path.expanduser("~"), "NetworkDoctor-Backups")
            _os.makedirs(d, exist_ok=True)
        return d

    def _auto_backup_check(self):
        """Auto-backup every 3 days so nothing can be lost (Rakesh, 20 Dec). Makes a fresh zip if the newest one
        is older than 3 days (or none exists), keeps the last 10, and reschedules itself. Point the backup folder
        at your Google-Drive-synced folder (Setup) and these land on your Drive automatically - no password needed."""
        import os as _os, glob as _glob, time as _time
        try:
            d = self._backup_dir()
            zips = sorted(_glob.glob(_os.path.join(d, "NetworkDoctor-backup-*.zip")), key=_os.path.getmtime)
            newest = _os.path.getmtime(zips[-1]) if zips else 0
            if _time.time() - newest >= 3 * 86400:
                self._backup_everything()
                zips = sorted(_glob.glob(_os.path.join(d, "NetworkDoctor-backup-*.zip")), key=_os.path.getmtime)
                for old in zips[:-10]:  # keep the 10 most recent
                    try:
                        _os.remove(old)
                    except OSError:
                        pass
        except Exception:
            pass
        try:
            self.after(6 * 3600 * 1000, self._auto_backup_check)  # check again in 6h
        except Exception:
            pass

    def _backup_everything(self):
        """Zip every file Network Doctor saved on this PC (its data folder + any custom reports/screenshots) into
        ~/NetworkDoctor-Backups, OUTSIDE the data folder so a reset can't touch it. Returns the zip path, or ''.
        This is what makes the reset safe (Rakesh, 20 Dec: back up before deleting, nothing lost permanently)."""
        import os as _os, time as _time, zipfile as _zip
        out = _os.path.join(self._backup_dir(), "NetworkDoctor-backup-%s.zip" % _time.strftime("%Y%m%d-%H%M%S"))
        roots = [core.DATA_DIR]
        try:
            rep = EP.reports_dir(self._settings().get("endpoint_dir") or "")
            if rep and _os.path.isdir(rep) and _os.path.normcase(_os.path.abspath(rep)) \
                    != _os.path.normcase(_os.path.abspath(core.DATA_DIR)):
                roots.append(rep)
        except Exception:
            pass
        bdir = _os.path.normcase(_os.path.abspath(self._backup_dir()))
        with _zip.ZipFile(out, "w", _zip.ZIP_DEFLATED) as z:
            for root in roots:
                if not root or not _os.path.isdir(root):
                    continue
                label = _os.path.basename(root.rstrip("/\\")) or "data"
                for dirpath, _dirs, files in _os.walk(root):
                    if _os.path.normcase(_os.path.abspath(dirpath)).startswith(bdir):
                        continue  # never recurse into the backups folder itself
                    for fn in files:
                        fp = _os.path.join(dirpath, fn)
                        try:
                            z.write(fp, _os.path.join(label, _os.path.relpath(fp, root)))
                        except OSError:
                            pass
        return out if _os.path.isfile(out) else ""

    def _get_pc_agent(self):
        """Open the latest PC agent/app installer download in the browser, straight from the app (Rakesh, 20 Dec:
        the agent should be downloaded from the app, not passed by hand). For office PCs, 'Push-install to a PC'
        is still the hands-off way; this is the manual download for a PC you set up directly."""
        import webbrowser
        from tkinter import messagebox
        url = None
        try:
            url = U.latest_setup_url()
        except Exception:
            url = None
        target = url or U.RELEASES_PAGE
        try:
            webbrowser.open(target)
            messagebox.showinfo(APP, "Opening the latest PC agent download in your browser:\n\n%s\n\nRun it on the "
                                "PC you want to monitor. (For office PCs you can also use Push-install.)" % target)
        except Exception as e:
            messagebox.showerror(APP, "Could not open the browser (%s). Download it here:\n%s" % (e, target))

    def _pick_backup_dir(self):
        """Choose where backups go. Point it at your Google-Drive-synced folder and the 3-day auto-backups land
        on your Drive with no password/OAuth (Rakesh, 20 Dec: auto backup on his Drive)."""
        from tkinter import filedialog, messagebox
        d = filedialog.askdirectory(title="Backup folder (tip: pick a folder inside your Google Drive)")
        if not d:
            return
        self._settings()["backup_dir"] = d
        self._save_settings()
        messagebox.showinfo(APP, "Backups will be saved to:\n%s\n\nPut this inside your Google Drive folder and "
                            "every 3-day auto-backup is on your Drive automatically." % d)

    def _backup_now(self):
        """Manual 'Backup now' button - a complete, real backup zip (verified non-empty), saved on this PC."""
        from tkinter import messagebox
        import os as _os
        try:
            path = self._backup_everything()
        except Exception as e:
            return messagebox.showerror(APP, "Backup failed: %s" % e)
        if path and _os.path.getsize(path) > 0:
            messagebox.showinfo(APP, "Backup saved:\n%s\n\nSize: %.1f MB" % (path, _os.path.getsize(path) / 1e6))
        else:
            messagebox.showerror(APP, "Backup could not be created.")

    def _factory_reset(self):
        """Wipe this PC's Network Doctor state so it can be moved to another device or started clean (Rakesh,
        20 Dec). Removes settings, accounts, Pro/owner sign-in, the report key, device tags/logins, phone
        policies + queued commands, and every stored report/screenshot/log. Two confirmations; irreversible.
        Does not touch PCs, cameras or the router - only files this app wrote."""
        from tkinter import messagebox
        import glob as _glob
        import shutil as _shutil
        if not messagebox.askyesno(APP, "Full reset?\n\nThis erases EVERYTHING Network Doctor saved on this PC: "
                                   "paired phones, the report key, Pro sign-in, device tags and logins, phone "
                                   "controls and queued commands, and all stored screenshots, history and logs.\n\n"
                                   "Your PCs, cameras and router are NOT touched. This cannot be undone.\n\n"
                                   "Continue?", icon="warning", default="no"):
            return
        if not messagebox.askyesno(APP, "Last check - really wipe this PC's Network Doctor setup and start over?",
                                   icon="warning", default="no"):
            return
        # capture where the reports live before we blank the settings
        try:
            reports = EP.reports_dir(self._settings().get("endpoint_dir") or "")
        except Exception:
            reports = ""
        # back up EVERYTHING first - nothing is deleted until a real backup zip exists (Rakesh, 20 Dec). If the
        # backup fails, stop and do not wipe, so a reset can never lose data.
        backup_path = ""
        try:
            backup_path = self._backup_everything()
        except Exception:
            backup_path = ""
        if not backup_path or not os.path.isfile(backup_path) or os.path.getsize(backup_path) <= 0:
            return messagebox.showerror(APP, "Reset stopped: could not make a backup first, so nothing was "
                                        "deleted. Try 'Backup now', then reset again.")
        # stop the phone link / server and background workers so nothing rewrites the files we are about to remove
        for attr, meth in (("share", "stop"), ("accounts", None), ("rd", "stop")):
            obj = getattr(self, attr, None)
            if obj is not None and meth and hasattr(obj, meth):
                try:
                    getattr(obj, meth)()
                except Exception:
                    pass
        # blank in-memory state first, so even if a file delete fails nothing useful is left loaded
        self._set = {}
        try:
            self.db = {}
        except Exception:
            pass
        removed = 0
        # 1) the app's own data folder (settings.json, accounts, owner sign-in, default reports, tag mirror)
        try:
            for name in os.listdir(core.DATA_DIR):
                p = os.path.join(core.DATA_DIR, name)
                try:
                    if os.path.isdir(p):
                        _shutil.rmtree(p, ignore_errors=True)
                    else:
                        os.remove(p)
                    removed += 1
                except OSError:
                    pass
        except Exception:
            pass
        # 2) a custom reports/share folder outside the data dir: remove only Network Doctor's own files there
        try:
            if reports and os.path.isdir(reports) and os.path.normcase(os.path.abspath(reports)) \
                    != os.path.normcase(os.path.abspath(core.DATA_DIR)):
                priv = EP.private_dir(self._settings().get("endpoint_dir") or "")
                for pat in ("pc-*", "usage-*", "conn-*", "activity-*", "events-*", "shot-*", "screennames-*",
                            "histlog-*", "leak-*", "auth-*", "key-*", "health-*", "heal-*", "report-*",
                            "prog-*", "brain", "shot-keep.txt"):
                    for p in _glob.glob(os.path.join(reports, pat)) + _glob.glob(os.path.join(priv, pat)):
                        try:
                            _shutil.rmtree(p, ignore_errors=True) if os.path.isdir(p) else os.remove(p)
                            removed += 1
                        except OSError:
                            pass
                try:
                    if os.path.isdir(priv) and not os.listdir(priv):
                        os.rmdir(priv)
                except OSError:
                    pass
        except Exception:
            pass
        messagebox.showinfo(APP, "Network Doctor has been reset (%d item(s) removed).\n\nA full backup was saved "
                            "first at:\n%s\n\nClose the app now and open it again to set it up fresh - a new report "
                            "key will be made on first start." % (removed, backup_path))
        try:
            self.destroy()
        except Exception:
            pass

    def _save_persist(self):
        """Thread-safe save. _save_settings has no lock, so a background thread writing settings.json
        while the main thread also writes it can truncate/corrupt the file (a 'new bug with no update').
        Any code that may run off the main thread must save through here, not _save_settings directly."""
        if threading.current_thread() is not threading.main_thread():
            self.q.put(("call", self._save_settings))
        else:
            self._save_settings()

    UPDATE_MODES = {"Install automatically (recommended)": "auto", "Ask me first": "ask", "Never check": "off"}
    UPDATE_EVERY = 6 * 3600  # (old) seconds between automatic checks - now once a day at 15:00, see _daily_update

    def _daily_update(self):
        """Automatic update check: hourly (so a fix reaches this PC within ~1 h of release, not the next day -
        Rakesh, 11 Dec: updates too slow), plus the daily 15:00 catch-all for a PC that was off. Either being due
        triggers a check."""
        last = self._settings().get("last_check", 0)
        due = U.daily_due(last) or U.interval_due(last)
        if self._update_mode(True) != "off" and due \
                and not getattr(self, "_checking", False) and time.time() - getattr(self, "_upd_fail_t", 0) > 1800:
            self.check_updates(True)

    def _update_mode(self, code=False):
        # Microsoft Store keeps its package current by itself; the .deb install updates itself through
        # pkexec (see apply_deb in nd_update.py) *if* pkexec is available - only fall back to "off" (manual
        # 'sudo apt install') when that mechanism genuinely isn't there to use.
        if core.IS_STORE or (U.is_packaged_install() and not U.pkexec_available()):
            return "off" if code else next(k for k, v in self.UPDATE_MODES.items() if v == "off")
        st = self._settings()
        m = st.get("update_mode")
        if m not in ("auto", "ask", "off"):
            m = "auto" if st.get("auto_update", True) else "off"  # setting from older versions
        return m if code else next(k for k, v in self.UPDATE_MODES.items() if v == m)

    def check_updates(self, auto=False, force=False):  # noqa: ARG002 (force kept for callers)
        if core.IS_STORE:
            self.var_upd.set(f"Version {VERSION} - Microsoft Store updates this")
            if not auto:
                messagebox.showinfo(APP, "This copy is from the Microsoft Store: the Store installs new versions "
                                         "by itself (Microsoft Store > Library > Get updates).")
            return
        if U.is_packaged_install() and not U.pkexec_available():
            self.var_upd.set(f"Version {VERSION} - update with a new .deb")
            if not auto:
                messagebox.showinfo(APP, "This copy was installed from the .deb package, and automatic updates "
                                         "need 'pkexec' (policykit-1), which isn't installed here: download the "
                                         "newest NetworkDoctor_*_amd64.deb from the Releases page and install it "
                                         "with 'sudo apt install ./NetworkDoctor_*_amd64.deb' (or dpkg -i) instead.")
            return
        """auto=True: the scheduled check (daily at 15:00). auto=False: the user pressed a button."""
        if auto and self._update_mode(True) == "off":
            return
        if getattr(self, "_checking", False):
            return
        self._checking = True
        self.var_upd.set("Checking GitHub for a new version...")
        threading.Thread(target=self._check_worker, args=(auto,), daemon=True).start()

    def _check_worker(self, auto):
        try:
            info, err = U.check(VERSION), None
        except U.UpdateError as e:
            info, err = None, str(e)
        self.q.put(("upd", info, err, auto))

    def _on_update_info(self, info, err, auto):
        self._checking = False
        st = self._settings()
        if err and auto:
            self._upd_fail_t = time.time()  # try again in 30 minutes (no internet at 15:00)
        else:
            st["last_check"] = time.time()
            self._save_settings()
        if err:
            self.var_upd.set(f"Update check failed: {err}")
            if not auto:
                messagebox.showwarning(APP, err)
            return
        if not info:
            self.var_upd.set(f"Version {VERSION} - up to date (checked {time.strftime('%d-%b %H:%M')})")
            self.btn_update.configure(text=f"Update  v{VERSION}")
            if not auto:
                messagebox.showinfo(APP, f"You have the latest version ({VERSION}).")
            return
        self.update_info = info
        self.var_upd.set(f"Version {info['version']} is available (you have {VERSION})")
        self.btn_update.configure(text=f"Update to {info['version']}", style="Big.TButton")
        if not auto:
            self._ask_update(info)
            return
        mode = self._update_mode(True)
        if mode == "auto":
            self._auto_update(info)
        elif mode == "ask" and st.get("skip") != info["version"]:
            self._ask_update(info)

    def _scheduled_check(self):
        self._upd_next = None
        self.check_updates(True)

    def _ask_update(self, info):
        notes = info["notes"][:900] or "(no release notes)"
        extra = ("\n\n(This installs the new .deb with 'pkexec' - you'll see your desktop's own password "
                 "prompt.)" if U.is_packaged_install() else "")
        r = messagebox.askyesnocancel(
            APP, f"Network Doctor {info['version']} is available - you have {VERSION}.\n\n{notes}{extra}\n\n"
                 "Update now?\n\nYes = update and restart   No = later   Cancel = skip this version")
        if r is True:
            self.update_now()
        elif r is None:
            self._settings()["skip"] = info["version"]
            self._save_settings()

    def _auto_update(self, info):
        """Installs without asking - waits for a running scan / check to finish first."""
        if getattr(self, "_updating", False):
            return
        if getattr(self, "scanning", False) or self.quick_running:
            self.after(60 * 1000, lambda: self._auto_update(info))
            return
        if time.time() < self._settings().get("upd_postpone_until", 0):
            return
        self.update_now(silent=True)

    def _restart_args(self):
        args = ["--updated-from", VERSION]
        if self.state() == "iconic" or "--minimized" in sys.argv:
            args.append("--minimized")
        return args

    def update_now(self, silent=False):
        if getattr(self, "_ready_path", None) and not silent:
            path, self._ready_path = self._ready_path, None
            self._updating = True
            self._upd_silent = False
            self._install(path)
            return
        info = getattr(self, "update_info", None)
        if not info:
            self.check_updates(False)
            return
        if getattr(self, "_updating", False):
            return
        self._updating = True
        self._upd_silent = silent
        self.upd_lbl = tk.StringVar(value="")
        self.upd_pb = None
        self.upd_win = None
        if silent:
            self.btn_update.configure(text=f"Downloading {info['version']}...")
            self.var_upd.set(f"Downloading version {info['version']} in the background...")
        else:
            self._update_window(info)

        def work():
            try:
                if U.is_frozen():
                    path = U.download_exe(info, lambda d, t: self.q.put(("upd_prog", d, t)))
                    self.q.put(("upd_ready", path))
                else:
                    U.update_sources(info, core.HERE)
                    self.q.put(("upd_ready", None))
            except U.UpdateError as e:
                self.q.put(("upd_err", str(e)))
            except Exception as e:
                self.q.put(("upd_err", f"{type(e).__name__}: {e}"))
        threading.Thread(target=work, daemon=True).start()

    def _update_window(self, info):
        win = tk.Toplevel(self)
        win.title("Updating Network Doctor")
        win.geometry("460x130")
        win.transient(self)
        ttk.Label(win, text=f"Downloading version {info['version']} from GitHub...", padding=10).pack(anchor="w")
        self.upd_pb = ttk.Progressbar(win, maximum=100, length=420)
        self.upd_pb.pack(padx=14)
        ttk.Label(win, textvariable=self.upd_lbl, padding=10).pack(anchor="w")
        self.upd_win = win

    def _on_update_msg(self, msg):
        k = msg[0]
        if k == "upd_prog":
            d, t = msg[1], msg[2]
            if t and self.upd_pb is not None:
                self.upd_pb["value"] = 100 * d / t
            txt = f"{d / 1048576:.1f} MB" + (f" of {t / 1048576:.1f} MB" if t else "")
            self.upd_lbl.set(txt)
            if self._upd_silent:
                self.var_upd.set(f"Downloading the new version: {txt}")
        elif k == "upd_err":
            self._updating = False
            try:
                if self.upd_win:
                    self.upd_win.destroy()
            except Exception:
                pass
            self.btn_update.configure(text="Update now" if getattr(self, "update_info", None) else
                                      f"Update  v{VERSION}")
            self.var_upd.set("Update failed: " + msg[1][:120])
            self._health_log("Update", "warning", "update failed: " + msg[1][:200])
            if not self._upd_silent:
                messagebox.showerror(APP, "Update failed: " + msg[1] +
                                     f"\n\nYou can also download it from:\n{U.RELEASES_PAGE}")
        elif k == "upd_ready":
            if self._upd_silent:
                self._countdown(msg[1])
            else:
                self.upd_lbl.set("Verified. Restarting...")
                self.update_idletasks()
                self._install(msg[1])

    def _countdown(self, path, secs=60):
        """Downloaded and verified: restart in 60 s unless the user says Later."""
        info = self.update_info
        self.btn_update.configure(text=f"Install {info['version']}")
        win = tk.Toplevel(self)
        win.title("Network Doctor update")
        win.attributes("-topmost", True)
        win.resizable(False, False)
        ttk.Label(win, text=f"Network Doctor {info['version']} is ready (you have {VERSION}).",
                  font=("Segoe UI", 11, "bold"), padding=(14, 12, 14, 2)).pack(anchor="w")
        var = tk.StringVar()
        ttk.Label(win, textvariable=var, padding=(14, 2)).pack(anchor="w")
        ttk.Label(win, text="Monitoring and automatic checks continue after the restart.", foreground="#667085",
                  padding=(14, 0, 14, 8)).pack(anchor="w")
        bar = ttk.Frame(win, padding=(14, 0, 14, 12))
        bar.pack(fill="x")
        state = {"left": secs, "done": False}

        def now():
            if state["done"]:
                return
            state["done"] = True
            var.set("Restarting...")
            win.update_idletasks()
            self._install(path)

        def later():
            state["done"] = True
            self._updating = False
            self._settings()["upd_postpone_until"] = time.time() + 20 * 3600
            self._save_settings()
            self.var_upd.set(f"Version {info['version']} downloaded - press 'Update' at the top to install it")
            self.btn_update.configure(text=f"Update to {info['version']}")
            self._ready_path = path
            win.destroy()
        ttk.Button(bar, text="Restart now", style="Big.TButton", command=now).pack(side="left")
        ttk.Button(bar, text="Later (tomorrow)", command=later).pack(side="left", padx=8)
        win.protocol("WM_DELETE_WINDOW", later)
        try:  # top-right corner of the main window, away from the alert pop-up (top-left)
            win.update_idletasks()
            x = self.winfo_rootx() + self.winfo_width() - win.winfo_reqwidth() - 30
            win.geometry(f"+{max(0, x)}+{self.winfo_rooty() + 60}")
        except Exception:
            pass

        def tick():
            if state["done"]:
                return
            if state["left"] <= 0:
                now()
                return
            var.set(f"Restarting in {state['left']} seconds to install it.")
            state["left"] -= 1
            self.after(1000, tick)
        tick()

    def _install(self, path):
        self._health_log("Update", "info", f"updating {VERSION} -> {self.update_info['version']}")
        try:
            if path:
                U.apply_update(path, self._restart_args())
            else:
                U.restart_sources(core.HERE, self._restart_args())
        except Exception as e:
            self._updating = False
            messagebox.showerror(APP, f"Update failed: {e}\n\nYou can also download it from:\n{U.RELEASES_PAGE}")
            return
        self._close()

    def _after_update_note(self):
        """Started by the updater: say so, once."""
        if "--update-failed" in sys.argv:
            # The updater could not replace the program file and reopened THIS (old) version instead of leaving
            # the app closed (Rakesh, 30 Nov: the app was gone from 13:42 until it was started by hand, so the
            # phone could not reach the PC). Say so, and do not try again for a few hours.
            self._settings()["upd_postpone_until"] = time.time() + 6 * 3600
            self._save_settings()
            self.var_status.set("The update could not be installed (the program file was still in use). "
                                "This version keeps running; it will try again later.")
            self._health_log("Update", "warning", "update could not replace the program file - still on "
                             f"{VERSION}, retry in 6 hours")
            return
        if "--updated-from" not in sys.argv:
            return
        try:
            old = sys.argv[sys.argv.index("--updated-from") + 1]
        except IndexError:
            old = "?"
        self.var_status.set(f"Updated from {old} to {VERSION}. What's new: Setup > Release page.")
        self.var_upd.set(f"Version {VERSION} - updated from {old} just now")
        self._health_log("Update", "info", f"updated from {old} to {VERSION}")
        st = self._settings()
        st.pop("upd_postpone_until", None)
        st.pop("skip", None)
        self._save_settings()

    def _close(self):
        self.alive = False
        self.watch_wake.set()
        try:
            if self.mon:
                self.mon.stop()
            if self.usage:          # the last minute of live traffic, and which seconds it covered
                self.usage.flush(force=True)
            if getattr(self, "cov", None):
                self.cov.flush()
            self.orgs.close()
            if self.share:
                self.share.stop()
            if getattr(self, "telemetry", None):
                self.telemetry.stop_background()
            if getattr(self, "dnsfilter", None):
                self.dnsfilter.stop()
            if getattr(self, "arpblock", None):
                self.arpblock.shutdown()  # heals every active LAN block before the app that refreshes it exits
        except Exception:
            pass
        self.destroy()


def selftest(app, out_dir):
    """--selftest <folder>: opens every section and page, saves a screenshot of each (Windows), checks the phone
    link answers, writes selftest.txt and closes. Used by the automatic Windows test before a release."""
    import traceback
    os.makedirs(out_dir, exist_ok=True)
    errors, lines = [], []
    app.report_callback_exception = lambda e, v, tb: errors.append("".join(traceback.format_exception(e, v, tb)))

    def pump(sec):
        end = time.time() + sec
        while time.time() < end:
            app.update()
            time.sleep(0.05)

    def shot(name):
        if not core.IS_WIN:
            return
        path = os.path.join(os.path.abspath(out_dir), name + ".png")
        ps = ("Add-Type -AssemblyName System.Windows.Forms,System.Drawing; "
              "$b=[System.Windows.Forms.Screen]::PrimaryScreen.Bounds; "
              "$i=New-Object System.Drawing.Bitmap $b.Width,$b.Height; "
              "$g=[System.Drawing.Graphics]::FromImage($i); $g.CopyFromScreen($b.Location,[System.Drawing.Point]::Empty,$b.Size); "
              f"$i.Save('{path}')")
        core.run(["powershell", "-NoProfile", "-Command", ps], 30)

    app.alert_mute_until = time.time() + 3600
    app.deiconify()
    try:
        app.state("zoomed")
    except Exception:
        pass
    pump(3)
    n = 0
    for sec in nd_tabs.SECTIONS:
        for page, title in sec[4]:
            n += 1
            before = len(errors)
            try:
                app.nav.select(page)
            except Exception:
                errors.append(traceback.format_exc())
            pump(1.5)
            for w in [w for w in app.winfo_children() if isinstance(w, tk.Toplevel)]:
                w.destroy()
            try:
                bad = nd_tabs.layout_problems(app.nav.pages.get(page))
                if bad:
                    errors.append(f"layout: {sec[1]} > {title}: " + "; ".join(bad))
            except Exception:
                errors.append(traceback.format_exc())
            shot(f"{n:02d}-{sec[1].replace(' & ', '-').replace(' ', '-')}-{title.replace(' ', '-').replace('/', '-').replace('?', '')}")
            lines.append(f"{'FAIL' if len(errors) > before else 'ok  '}  {sec[1]} > {title}")
    # the phone link answers (state + an action)
    try:
        import urllib.request
        app.var_share.set(True)
        app.toggle_share()
        pump(2)
        if app.share and app.share.httpd:
            tok = "selftest-token"
            app.share.store["phones"][tok] = {"name": "selftest"}
            base = f"http://127.0.0.1:{SH.HTTP_PORT}"
            r = urllib.request.urlopen(urllib.request.Request(base + "/api/state", headers={"X-ND-Token": tok}), timeout=20)
            st = json.loads(r.read())
            lines.append(f"ok    phone link /api/state: {len(json.dumps(st)) // 1024} kB, keys {len(st)}")
            req = urllib.request.Request(base + "/api/action", data=json.dumps({"action": "ping", "args": {"ip": "127.0.0.1"}}).encode(),
                                         headers={"X-ND-Token": tok, "Content-Type": "application/json"}, method="POST")
            res = json.loads(urllib.request.urlopen(req, timeout=20).read())
            lines.append(f"{'ok  ' if res.get('ok') else 'FAIL'}  phone link /api/action ping: {res.get('message')}")
            # Bootstrap check: a fresh (UNPAIRED) LAN PC must be able to download the 1-file agent setup, so a
            # standalone PC with no domain/share can install itself. Hit it with NO token.
            try:
                boot = urllib.request.urlopen(base + "/api/setup-cmd", timeout=20)
                body = boot.read()
                ok_boot = boot.status == 200 and len(body) > 200 and b"echo" in body.lower()
                lines.append(("ok    " if ok_boot else "FAIL  ") +
                             "bootstrap /api/setup-cmd (unpaired LAN): %d bytes" % len(body))
                if not ok_boot:
                    errors.append("bootstrap setup-cmd returned too little or wrong content")
            except Exception as _be:  # noqa: BLE001
                errors.append("bootstrap /api/setup-cmd failed (a standalone PC could not self-install): %r" % _be)
                lines.append("FAIL  bootstrap /api/setup-cmd")
            app.share.store["phones"].pop(tok, None)
        else:
            lines.append(f"FAIL  phone link did not start: {getattr(app.share, 'error', '')}")
    except Exception:
        errors.append(traceback.format_exc())
        lines.append("FAIL  phone link")
    # --- DATA-CORRECTNESS CHECKS -------------------------------------------------------------------------
    # The page-open checks above only prove nothing CRASHES. Every bug that wasted real time on 2 Dec was a
    # CORRECTNESS bug with real agent data (Live PCs read the wrong folder -> 0 PCs; CPU/RAM/disk read the
    # wrong JSON keys -> blank; a brute-force alert matched the exposure rule -> wrong fix; a cleared alert
    # re-raised; the update popup was swallowed). So we now feed KNOWN agent reports and assert the exact
    # outputs. If any of these fail, the build must not ship. Keeping them here (not only in pytest) means the
    # packaged .exe/.deb is verified too, the way it actually runs.
    def check(name, cond, got=""):
        lines.append(("ok    " if cond else "FAIL  ") + "data: " + name + ("" if cond else "  -> " + str(got)))
        if not cond:
            errors.append("data check FAILED: %s -> %s" % (name, got))

    try:
        import tempfile as _tmp
        d = _tmp.mkdtemp(prefix="nd-selftest-data-")
        # a PC exactly as a real agent writes it: metrics under hw.*, old agent, housekeeping health only
        with open(os.path.join(d, "pc-TESTPC.json"), "w", encoding="utf-8") as fh:
            json.dump({"hostname": "TESTPC", "ip": "192.168.0.123", "agent": "2.3.0",
                       "hw": {"cpu_load": 11, "mem_used_pct": 60, "disk_gb": 500, "disk_free_gb": 200,
                              "last_boot": "20261201080000.000000+330", "os_name": "Windows 11 Pro"}}, fh)
        mon = time.strftime("%Y-%m", time.localtime())
        with open(os.path.join(d, "health-TESTPC-%s.csv" % mon), "w", encoding="utf-8") as fh:
            fh.write("time,pc,kind,severity,item,detail\n")
            fh.write("%s,TESTPC,reboot,warning,Windows,restart waiting\n" % time.strftime("%Y-%m-%d %H:%M:%S"))

        rows = EP.live_pcs(d)
        r = rows[0] if rows else {}
        # 1) Live PCs finds the PC (the "showing 0" bug)
        check("live_pcs finds the reporting PC", len(rows) == 1, len(rows))
        # 2) metrics populate from hw.* (the blank CPU/RAM/disk bug)
        check("CPU from hw.cpu_load", r.get("cpu") == 11, r.get("cpu"))
        check("RAM free = 100-used", r.get("ram") == 40, r.get("ram"))
        check("Disk free = free/total", r.get("disk") == 40, r.get("disk"))
        # 3) housekeeping-only PC is NOT warning (the "everything warning" bug)
        check("housekeeping stays ok (not warning)", r.get("worst") == "note", r.get("worst"))
        # 4) old agent flagged + freshness present (the stuck-agent + trust-signal work)
        check("old agent flagged", r.get("agent_old") is True, r.get("agent_old"))
        check("freshness label present", bool(r.get("fresh")), r.get("fresh"))

        # 5) brute-force external RDP classifies as bruteforce, NOT exposed (the wrong-troubleshoot bug)
        auth = [{"pc": "TESTPC", "account": "admin", "source": "45.148.10.9", "logon": "RDP",
                 "process": "svchost.exe", "src_port": "4001", "fails": 9, "time": "2026-12-02 13:00:00"}]
        arows = EP.auth_alert_rows(auth)
        check("brute-force alert produced", len(arows) == 1, len(arows))
        if arows:
            sev, title, text, fp, fails = arows[0]
            rec = AL.explain(title + " " + text, sev, "192.168.0.70", "192.168.0.1", "192.168.0.0/24")
            check("external login classified as bruteforce", rec.get("kind") == "bruteforce", rec.get("kind"))
            check("brute-force fix mentions Remote Desktop", "Remote Desktop" in rec.get("fix", ""), rec.get("fix", "")[:40])
            check("alert shows source IP", "Source IP: 45.148.10.9" in text, text[:60])
            check("alert fingerprint stable", fp == "TESTPC|admin|45.148.10.9", fp)
        # 6) genuine exposure still classifies as exposed (no regression)
        rec2 = AL.explain("192.168.0.201 can be opened from the internet - a port forward exposes this DVR",
                          "critical", "192.168.0.70", "192.168.0.1", "192.168.0.0/24")
        check("real exposure still 'exposed'", rec2.get("kind") == "exposed", rec2.get("kind"))
    except Exception:
        errors.append(traceback.format_exc())
        lines.append("FAIL  data checks raised")

    with open(os.path.join(out_dir, "selftest.txt"), "w", encoding="utf-8") as f:
        f.write(f"Network Doctor {VERSION} self-test, {n} pages\n" + "\n".join(lines) + "\n\nERRORS: " + str(len(errors)) + "\n")
        f.write("\n---\n".join(errors))
    print("\n".join(lines), "\nERRORS:", len(errors), flush=True)
    os._exit(1 if errors else 0)


def _focus_existing_window():
    """Bring the already-running Network Doctor window to the front (Windows), so a second click just shows it."""
    if not core.IS_WIN:
        return
    try:
        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32
        EnumWindows = user32.EnumWindows
        EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        found = []

        def _cb(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            n = user32.GetWindowTextLengthW(hwnd)
            buf = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(hwnd, buf, n + 1)
            if buf.value.startswith(APP):          # "Network Doctor ..."
                found.append(hwnd)
                return False
            return True
        EnumWindows(EnumWindowsProc(_cb), 0)
        if found:
            hwnd = found[0]
            user32.ShowWindow(hwnd, 9)             # SW_RESTORE (un-minimise)
            user32.SetForegroundWindow(hwnd)
    except Exception:  # noqa: BLE001
        pass


def _single_instance():
    """Return True if this is the only instance; if another is already running, focus it and return False.
    Stops a slow first launch from being clicked 2-3 times into several copies (Rakesh, 15 Dec). An
    updater/admin relaunch legitimately overlaps the closing old copy, so it is allowed through."""
    if any(a in sys.argv for a in ("--updated-from", "--update-failed", "--relaunch", "--selftest")):
        return True
    if core.IS_WIN:
        try:
            import ctypes
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
            # A global named mutex: created once; a second launch finds it already there (ERROR_ALREADY_EXISTS=183).
            h = kernel32.CreateMutexW(None, False, "Global\\NetworkDoctorSingleInstance")
            err = ctypes.get_last_error()
            if not h:
                return True                        # could not create the guard - never block startup
            if err == 183:                         # ERROR_ALREADY_EXISTS
                _focus_existing_window()
                return False
            globals()["_ND_MUTEX"] = h             # keep a reference so the mutex lives for the whole process
            return True
        except Exception:  # noqa: BLE001
            return True                            # never block startup if the guard itself fails
    # non-Windows: a simple PID lock file
    try:
        lock = os.path.join(core.DATA_DIR, "nd.lock")
        os.makedirs(core.DATA_DIR, exist_ok=True)
        if os.path.exists(lock):
            try:
                pid = int(open(lock).read().strip() or "0")
                os.kill(pid, 0)                    # raises if that PID is gone
                return False
            except (ValueError, ProcessLookupError, PermissionError):
                pass
        with open(lock, "w") as f:
            f.write(str(os.getpid()))
        return True
    except Exception:  # noqa: BLE001
        return True


if __name__ == "__main__":
    if not _single_instance():
        sys.exit(0)                                # another copy is already running - it was brought to front
    _app = App()
    if "--selftest" in sys.argv:
        _app.after(4000, lambda: selftest(_app, sys.argv[sys.argv.index("--selftest") + 1]
                                          if len(sys.argv) > sys.argv.index("--selftest") + 1 else "selftest"))
    _app.mainloop()
    os._exit(0)  # do not wait for background lookups / pings still running
