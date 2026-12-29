# -*- coding: utf-8 -*-
"""
Network Doctor - window parts for: Network map, IP-MAC binding, Commands, the tag editor and the
PC fix script. The main window sets UI["make_tree"] / UI["text_box"] before creating these.
"""

import os
import re
import subprocess
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog, filedialog

import nd_core as core
import nd_theme as TH
import nd_view
import nd_tools as T

UI = {}


SCROLL_NATIVE = ("Treeview", "Text", "Listbox")    # widgets whose own class binding already scrolls them


def _can_scroll(w):
    """True when widget w currently has more content than it shows (so a wheel turn would move it)."""
    try:
        first, last = w.yview()
    except Exception:  # noqa: BLE001
        return False
    return (last - first) < 0.999


def wheel_target(w):
    """Which widget a mouse-wheel turn over `w` should scroll: walk up from the widget under the pointer to the
    first thing that can actually move. Returns ("native", widget) when a tree / text / list scrolls itself,
    ("canvas", canvas) for a scrolling page, or (None, None). A tree or inner area that already shows everything
    passes the wheel on to the page around it, so the page never feels stuck."""
    seen = 0
    while w is not None and seen < 60:
        seen += 1
        try:
            cls = w.winfo_class()
        except Exception:  # noqa: BLE001
            return None, None
        if cls in SCROLL_NATIVE and _can_scroll(w):
            return "native", w
        if cls == "Canvas" and str(w.cget("yscrollcommand")) and _can_scroll(w):
            return "canvas", w
        if cls in ("Toplevel", "Tk"):
            return None, None
        w = getattr(w, "master", None)
    return None, None


def install_wheel_router(root):
    """ONE mouse-wheel handler for the whole app (Rakesh, 28 + 30 Nov: wheel scrolling must work on every tab).
    Earlier each scroll area bound the wheel on itself / its children, which either lost the wheel when the
    pointer moved onto a button, or needed every page wrapped in another scroll area (which cut pages off at
    265 px when a page already had its own). Now: wherever the pointer is, find the nearest scrollable thing
    above it and scroll that. Trees, text boxes and lists keep their own built-in wheel handling."""
    def on_wheel(e):
        try:
            w = root.winfo_containing(e.x_root, e.y_root)
        except Exception:  # noqa: BLE001 - pointer over a window that is being destroyed
            return
        kind, target = wheel_target(w)
        if kind != "canvas":
            return                      # nothing to scroll, or a native widget is already handling it
        num, delta = getattr(e, "num", 0), getattr(e, "delta", 0)
        if num == 4 or (isinstance(delta, int) and delta > 0):
            step = -1
        elif num == 5 or (isinstance(delta, int) and delta < 0):
            step = 1
        else:
            return
        notches = max(1, abs(int(delta / 120))) if isinstance(delta, int) and delta else 1
        target.yview_scroll(step * 2 * notches, "units")

    for seq in ("<MouseWheel>", "<Button-4>", "<Button-5>"):
        try:
            root.bind_all(seq, on_wheel, add="+")
        except tk.TclError:
            pass


def scroll_area(parent):
    """A vertical scrolling column inside parent. Returns the inner frame to pack content into - so a long page of
    cards (Setup) scrolls instead of cramming everything into one screen. The mouse wheel is handled app-wide by
    install_wheel_router, so nothing is bound here. The inner frame is always at least as tall as the visible
    area, so content packed with expand=True still fills the page, and the scrollbar only shows when needed."""
    cv = tk.Canvas(parent, highlightthickness=0)
    sb = ttk.Scrollbar(parent, orient="vertical", command=cv.yview)
    inner = ttk.Frame(cv, padding=(4, 4))
    win = cv.create_window((0, 0), window=inner, anchor="nw")
    state = {"sb": False, "busy": False}

    def _resize(_e=None):
        if state["busy"]:
            return
        state["busy"] = True
        try:
            need, have = inner.winfo_reqheight(), cv.winfo_height()
            if have <= 1:                      # not laid out yet
                return
            # never shorter than the visible area: children that expand keep filling the page
            cv.itemconfigure(win, height=max(need, have))
            cv.configure(scrollregion=(0, 0, max(inner.winfo_reqwidth(), cv.winfo_width()), max(need, have)))
            want = need > have + 2
            if want != state["sb"]:            # show the scrollbar only when there is something to scroll
                state["sb"] = want
                if want:
                    sb.pack(side="right", fill="y", before=cv)
                else:
                    sb.pack_forget()
                    cv.yview_moveto(0)
        finally:
            state["busy"] = False

    inner.bind("<Configure>", _resize)
    cv.bind("<Configure>", lambda e: (cv.itemconfigure(win, width=e.width), _resize()))
    cv.configure(yscrollcommand=sb.set)
    cv.pack(side="left", fill="both", expand=True)
    for _d in (50, 300, 1000):               # late-built sections extend the scroll region
        cv.after(_d, _resize)
    return inner


def layout_problems(page):
    """Structural layout faults of one page, for the release self-test. Catches the bug that cut Home and Setup
    off at 265 px in 4.89-4.96: a vertical scroll area placed INSIDE another one (the inner canvas gets no height
    from the outer scrolling frame and collapses to Tk's default). Returns a list of plain sentences (empty = ok)."""
    out = []
    if page is None:
        return out

    def is_scroller(w):
        try:
            return w.winfo_class() == "Canvas" and bool(str(w.cget("yscrollcommand")))
        except Exception:  # noqa: BLE001
            return False

    def walk(w, inside):
        here = is_scroller(w)
        if here and inside:
            try:
                short = w.winfo_ismapped() and w.winfo_height() < 300 and w.winfo_reqheight() <= 300
            except Exception:  # noqa: BLE001
                short = True
            if short:
                out.append("a scrolling area sits inside another scrolling area and has collapsed "
                           f"({w.winfo_height()} px high)")
        for c in w.winfo_children():
            walk(c, inside or here)
    walk(page, False)
    return out


class ButtonBar:
    """A row of action buttons that WRAPS onto more rows when the window is too narrow, so the right-most
    buttons are never clipped (Rakesh, 15 Dec: "Cameras NOT recor..." cut off). Use: bar = ButtonBar(parent);
    bar.add(text, command); it lays itself out and reflows on resize."""

    def __init__(self, parent, pad=3, pady=(6, 6), bg=None):
        import tkinter as _tk
        from tkinter import ttk as _ttk
        self._ttk = _ttk
        self.frame = _tk.Frame(parent, bg=bg or TH.PANEL)
        self.frame.pack(fill="x", pady=pady)
        self._pad = pad
        self._btns = []
        self._w = -1
        self.frame.bind("<Configure>", self._reflow)

    def add(self, text, command, **kw):
        b = self._ttk.Button(self.frame, text=text, command=command, **kw)
        self._btns.append(b)
        self.frame.after(1, lambda: self._reflow(force=True))
        return b

    def _reflow(self, _event=None, force=False):
        width = self.frame.winfo_width()
        if width <= 1 or not self._btns:
            return
        if not force and self._w == width:
            return
        self._w = width
        # Fully clear the grid first, so no phantom row keeps its height from an earlier (narrower) layout - that
        # phantom height was the blank band between the buttons and the list (Rakesh, 14-15 Dec). grid_propagate(1)
        # makes the frame shrink to exactly the rows now in use.
        try:
            self.frame.grid_propagate(True)
            total_cols = self.frame.grid_size()[0]
            total_rows = self.frame.grid_size()[1]
            for b in self._btns:
                b.grid_forget()
            for r in range(total_rows):
                self.frame.grid_rowconfigure(r, minsize=0, weight=0)
            for c in range(total_cols):
                self.frame.grid_columnconfigure(c, minsize=0, weight=0)
        except Exception:  # noqa: BLE001
            pass
        row = col = used = 0
        for b in self._btns:
            w = b.winfo_reqwidth() + self._pad * 2
            if used + w > width and col > 0:
                row += 1
                col = used = 0
            b.grid(row=row, column=col, sticky="w", padx=self._pad, pady=2)
            col += 1
            used += w


def section_card(parent, title, color="#475569", pady=(0, 10)):
    """A titled section with a small COLOURED header bar, so a page of settings is easy to scan instead of a
    wall of same-looking boxes. Returns the body frame - pack the controls into it."""
    import tkinter as _tk
    from tkinter import ttk as _ttk
    outer = _tk.Frame(parent, bg=TH.LINE, highlightthickness=0)     # 1 px border around a white card
    outer.pack(fill="x", pady=pady)
    inner = _tk.Frame(outer, bg=TH.CARD)
    inner.pack(fill="x", padx=1, pady=1)
    head = _tk.Frame(inner, bg=TH.CARD)
    head.pack(fill="x")
    _tk.Frame(head, bg=color, width=4).pack(side="left", fill="y")
    _tk.Label(head, text=title, bg=TH.CARD, fg=TH.INK, font=(TH.FAMILY, 10, "bold"),
              anchor="w", padx=9, pady=7).pack(side="left", fill="x", expand=True)
    _tk.Frame(inner, bg=TH.LINE, height=1).pack(fill="x")
    body = _ttk.Frame(inner, padding=(12, 10), style="Card.TFrame")
    body.pack(fill="x")
    return body


def stat_tiles(parent, tiles):
    """A row of compact metric tiles - one glanceable number each (Rakesh, 12 Dec: show specs/usage in cards, not a
    wall of text). `tiles` is a list of (label, value, sub, colour). Wraps to the width available."""
    import tkinter as _tk
    row = _tk.Frame(parent, bg=TH.CARD)
    row.pack(fill="x", pady=(0, 4))
    for label, value, sub, colour in tiles:
        cell = _tk.Frame(row, bg=TH.LINE)
        cell.pack(side="left", padx=(0, 8), pady=2)
        inner = _tk.Frame(cell, bg="#ffffff")
        inner.pack(padx=1, pady=1)
        _tk.Frame(inner, bg=colour or TH.ACCENT, height=3).pack(fill="x")
        pad = _tk.Frame(inner, bg="#ffffff")
        pad.pack(fill="both", padx=12, pady=(6, 8))
        _tk.Label(pad, text=str(label).upper(), bg="#ffffff", fg=TH.MUTED,
                  font=(TH.FAMILY, 8, "bold")).pack(anchor="w")
        _tk.Label(pad, text=str(value), bg="#ffffff", fg=TH.INK,
                  font=(TH.FAMILY, 16, "bold")).pack(anchor="w")
        if sub:
            _tk.Label(pad, text=str(sub), bg="#ffffff", fg=TH.MUTED, font=(TH.FAMILY, 8)).pack(anchor="w")
    return row


def bars(parent, data, height=150, unit=""):
    """A simple horizontal bar chart drawn on a Canvas (no matplotlib - light and theme-matching). `data` is a list
    of (label, value, colour). Values scale to the widest bar. Used for day/week usage so numbers read at a glance."""
    import tkinter as _tk
    data = [(str(l), float(v or 0), c) for (l, v, c) in data]
    if not data:
        _tk.Label(parent, text="No data yet.", bg=TH.CARD, fg=TH.MUTED, font=(TH.FAMILY, 9)).pack(anchor="w")
        return None
    mx = max((v for _, v, _ in data), default=0) or 1
    rowh = 24
    cv = _tk.Canvas(parent, height=max(height, rowh * len(data) + 8), bg="#ffffff",
                    highlightthickness=0)
    cv.pack(fill="x")
    def draw(_=None):
        cv.delete("all")
        w = cv.winfo_width() or 600
        labw, valw, pad = 120, 90, 8
        barmax = max(60, w - labw - valw - pad * 2)
        for i, (label, val, colour) in enumerate(data):
            y = 4 + i * rowh
            cv.create_text(labw - 6, y + rowh / 2 - 2, text=label[:18], anchor="e",
                           fill=TH.TEXT, font=(TH.FAMILY, 9))
            bw = int(barmax * (val / mx))
            cv.create_rectangle(labw, y + 3, labw + barmax, y + rowh - 5, fill="#eef2f7", width=0)
            if bw > 0:
                cv.create_rectangle(labw, y + 3, labw + max(2, bw), y + rowh - 5, fill=colour or TH.ACCENT, width=0)
            txt = ("%g%s" % (round(val, 1), unit)) if val else "0" + unit
            cv.create_text(labw + barmax + pad, y + rowh / 2 - 2, text=txt, anchor="w",
                           fill=TH.INK, font=(TH.FAMILY, 9, "bold"))
    cv.bind("<Configure>", draw)
    cv.after(30, draw)
    return cv
APP = "Network Doctor"


def _looks_like_question(text):
    """A plain question for the data layer (nd_ask) rather than a fix request."""
    low = (text or "").lower()
    return (low.startswith(("which", "what", "who", "how many", "how much", "where")) or low.endswith("?")
            or any(w in low for w in ("most", "least", "top", "disconnect", "uses the", "using the")))

# colours: fill, outline
STYLE = {"cloud": ("#e8f1fb", "#0b6bcb"), "router": ("#dbeafe", "#1d4ed8"), "port": ("#f2f4f7", "#667085"),
         "gear": ("#e0f2fe", "#0369a1"), "dev": ("#ffffff", "#98a2b3"), "off": ("#f2f4f7", "#c0c5cc"),
         "group": ("#fff7e6", "#b54708")}
BAD = {"critical": ("#fdecea", "#d92d20"), "warning": ("#fff4e0", "#dc6803")}


def _sel_values(var):
    return var.get().strip()


# ==========================================================================
# tag editor (one or many devices)
# ==========================================================================
class TagDialog(tk.Toplevel):
    def __init__(self, app, devices):
        super().__init__(app)
        self.app, self.devs = app, [d for d in devices if d.get("mac")]
        many = len(self.devs) > 1
        self.title(f"Tag {len(self.devs)} devices" if many else f"Tag {self.devs[0].get('name') or self.devs[0].get('ip')}")
        self.transient(app)
        self.resizable(False, False)
        tags = T.tags_of(app.db)
        first = tags.get(self.devs[0]["mac"], {}) if not many else {}
        frm = ttk.Frame(self, padding=12)
        frm.pack(fill="both", expand=True)
        if many:
            ttk.Label(frm, text="Empty fields are left unchanged on the selected devices.",
                      foreground="#667085").grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        else:
            d = self.devs[0]
            ttk.Label(frm, text=f"{d.get('ip', '')}   {d['mac']}   {d.get('vendor', '')}", foreground="#667085"
                      ).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 8))
        depts = sorted({t.get("dept", "") for t in tags.values() if t.get("dept")})
        gear = [d for d in app.devices if d.get("mac") and T.is_gear(d, tags) and d not in self.devs]
        self.parent_opts = {"": "", "(router directly)": "__router__"}
        for g in gear:
            self.parent_opts[f"{g.get('name') or g.get('ip')} ({g.get('ip', '')})"] = g["mac"]
        ports = set(f"ether{i}" for i in range(1, 11)) | {t.get("router_port") for t in tags.values() if t.get("router_port")}
        if app.mon:
            ports |= set(app.mon.links_copy())
        self.vars = {}
        rows = [("name", "Name", "entry", None), ("dept", "Department", "combo", depts),
                ("location", "Location / room", "entry", None), ("kind", "Type", "combo_ro", T.KINDS),
                ("parent", "Connected to (switch / AP)", "combo_ro", list(self.parent_opts)),
                ("router_port", "Router port (for switches / APs / direct cables)", "combo", sorted(ports, key=T._natural)),
                ("switch_port", "Switch port number", "entry", None), ("notes", "Notes", "entry", None),
                ("watch", "Critical - alert if it stops answering", "combo_ro", ["", "Yes", "No"] if many else ["No", "Yes"]),
                ("priority", "Default device for its IP (wins IP conflicts; auto-fix binds this one)",
                 "combo_ro", ["", "Yes", "No"] if many else ["No", "Yes"]),
                ("owner", "Owner / handled by", "entry", None), ("serial", "Serial number", "entry", None),
                ("purchase_date", "Purchase date (YYYY-MM-DD)", "entry", None),
                ("warranty_until", "Warranty until (YYYY-MM-DD)", "entry", None)]
        for r, (key, label, typ, values) in enumerate(rows, start=1):
            ttk.Label(frm, text=label).grid(row=r, column=0, sticky="w", pady=3, padx=(0, 10))
            cur = first.get(key, "")
            if key in ("watch", "priority"):
                cur = "" if many else ("Yes" if cur == "1" else "No")
            if key == "parent" and cur:
                cur = next((k for k, v in self.parent_opts.items() if v == cur), "")
            v = tk.StringVar(value=cur)
            self.vars[key] = v
            if typ == "entry":
                w = ttk.Entry(frm, textvariable=v, width=40)
            else:
                w = ttk.Combobox(frm, textvariable=v, values=values or [], width=38,
                                 state="readonly" if typ == "combo_ro" else "normal")
            w.grid(row=r, column=1, sticky="w", pady=3)
        bar = ttk.Frame(frm)
        bar.grid(row=len(rows) + 1, column=0, columnspan=2, sticky="e", pady=(10, 0))
        ttk.Button(bar, text="Save", command=self.save).pack(side="right")
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        if not many:
            ttk.Button(bar, text="Clear tag", command=self.clear).pack(side="left")
        self.bind("<Return>", lambda e: self.save())
        self.grab_set()

    def save(self):
        router = next((d for d in self.app.devices if d.get("ip") == self.app.gw and d.get("mac")), None)
        many = len(self.devs) > 1
        for d in self.devs:
            f = {}
            for k, v in self.vars.items():
                val = v.get().strip()
                if k == "parent":
                    val = self.parent_opts.get(val, "")
                    if val == "__router__":
                        val = router["mac"] if router else ""
                f[k] = (val or None) if many else val
                if k == "watch":
                    f[k] = "1" if val == "Yes" else "" if val == "No" else None
            T.set_tag(self.app.db, d["mac"], **f)
        core.save_db(self.app.db)
        self.destroy()
        self.app.after_tags_changed()
        if hasattr(self.app, "watch_now"):
            self.app.watch_now()

    def clear(self):
        T.set_tag(self.app.db, self.devs[0]["mac"], **{k: "" for k in T.TAG_FIELDS})
        core.save_db(self.app.db)
        self.destroy()
        self.app.after_tags_changed()


# ==========================================================================
# network map
# ==========================================================================
class MapTab:
    W, H, DX, DY = 190, 30, 228, 36

    def __init__(self, app, parent):
        self.app = app
        self.collapsed = {"offline"}  # old records stay folded until opened
        self.selected = None
        self.root = None
        self.boxes = {}
        top = ttk.Frame(parent, padding=(0, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Find:").pack(side="left")
        self.var_q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.var_q, width=26)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self.find())
        ttk.Button(top, text="Find", command=self.find).pack(side="left")
        self.var_bad = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Only problem paths", variable=self.var_bad, command=self.redraw).pack(side="left", padx=10)
        ttk.Button(top, text="Refresh", command=self.redraw).pack(side="left")
        ttk.Button(top, text="Import tags (CSV)", command=self.import_csv).pack(side="right")
        ttk.Button(top, text="Restore names from a backup", command=self.restore_from_backup).pack(side="right",
                                                                                                   padx=6)
        ttk.Button(top, text="Export tags (CSV)", command=self.export_csv).pack(side="right", padx=6)
        ttk.Label(top, text="Red = problem   Orange = warning   Grey = offline   Double-click = fold / unfold",
                  foreground="#667085").pack(side="right", padx=10)
        pw = ttk.PanedWindow(parent, orient="horizontal")
        pw.pack(fill="both", expand=True)
        left, right = ttk.Frame(pw), ttk.Frame(pw, padding=(8, 0))
        pw.add(left, weight=4)
        pw.add(right, weight=1)
        self.cv = tk.Canvas(left, bg="white", highlightthickness=1, highlightbackground="#d0d5dd")
        ys = ttk.Scrollbar(left, orient="vertical", command=self.cv.yview)
        xs = ttk.Scrollbar(left, orient="horizontal", command=self.cv.xview)
        self.cv.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        self.cv.grid(row=0, column=0, sticky="nsew")
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        left.rowconfigure(0, weight=1)
        left.columnconfigure(0, weight=1)
        self.cv.bind("<Button-1>", self.click)
        self._cw = 0
        self.cv.bind("<Configure>", self._resized)
        self.cv.bind("<Double-1>", self.dclick)
        self.var_info = tk.StringVar(value="Click a device on the map.")
        ttk.Label(right, textvariable=self.var_info, justify="left", wraplength=260).pack(anchor="w", fill="x")
        self.btns = ttk.Frame(right)
        self.btns.pack(anchor="w", pady=8, fill="x")
        for txt, fn in (("Tag (name, dept, where connected)...", self.tag), ("Analyse (root cause)", self.analyse),
                        ("Ping", self.ping), ("Open in browser", self.web), ("Commands for this device", self.cmds),
                        ("Show in Devices list", self.show_dev)):
            ttk.Button(self.btns, text=txt, command=fn).pack(fill="x", pady=2)
        ttk.Label(right, text="\nTracing tip: tag each switch / AP with the router port it is plugged into and "
                              "each PC with the switch it is on. Then a port that drops or a device that floods "
                              "the network lights up the whole path, and the department behind it.",
                  wraplength=260, foreground="#667085", justify="left").pack(anchor="w")

    # ---- data
    def problems(self):
        app = self.app
        bad = {}

        def put(k, sev):
            if k and (bad.get(k) != "critical"):
                bad[k] = sev
        for i in app.issues:
            if i["sev"] in ("critical", "warning"):
                for it in i["items"]:
                    for ip in re.findall(r"\d+\.\d+\.\d+\.\d+", it):
                        put(ip, i["sev"])
        for a in list(app.alerts_active.values()):
            for ip in re.findall(r"\d+\.\d+\.\d+\.\d+", a["title"]):
                put(ip, a["sev"])
        ports = {}
        if app.mon:
            for mac, _ in app.mon.top_broadcasters(600)[:3]:
                put(mac, "critical" if any(e["kind"] == "storm" for e in app.mon.events_copy()[-200:]) else "warning")
            now = time.time()
            for iface, lst in app.mon.links_copy().items():
                n = sum(1 for t, s in lst if s == "down" and t > now - 3600)
                if n:
                    ports[iface] = n
            for e in app.mon.events_copy()[-300:]:
                if e["kind"] == "arp_spoof":
                    put((e["data"] or {}).get("mac"), "critical")
        return bad, ports

    def _resized(self, ev):
        if abs(ev.width - self._cw) > 60:  # the matrix uses the window width
            self._cw = ev.width
            self.app.after_idle(self.redraw)

    def redraw(self):
        app = self.app
        bad, ports = self.problems()
        self.root = T.build_map(app.devices, app.db, app.gw, bad, ports)
        cv = self.cv
        cv.delete("all")
        self.boxes = {}
        if not app.devices:
            cv.create_text(20, 20, anchor="nw", text="Run a scan first - the map is built from the devices it finds.",
                           fill="#667085")
            return
        path = set(T.map_path(self.root, self.selected)) if self.selected else set()
        y = [10]

        def visible(n):
            return not self.var_bad.get() or n.get("child_bad") or n.get("bad") or n["kind"] in ("cloud", "router")

        cw = max(self.cv.winfo_width(), 900)
        gap = 10

        def line_col(c):
            return "#d92d20" if (c.get("child_bad") == "critical" or c.get("bad") == "critical") else \
                "#dc6803" if (c.get("child_bad") or c.get("bad")) else "#c0c5cc"

        def is_leaf(c):
            return not [k for k in c["children"] if visible(k)] or c["id"] in self.collapsed

        def place(n, depth):
            kids = [c for c in n["children"] if visible(c)] if n["id"] not in self.collapsed else []
            x = 10 + depth * self.DX
            branches = [c for c in kids if not is_leaf(c)]
            leaves = [c for c in kids if is_leaf(c)]
            if not kids:
                cy = y[0]
                y[0] += self.DY
                self.draw_node(n, x, cy, n["id"] in path)
                return cy
            ys_ = [place(c, depth + 1) for c in branches]
            mid = x + self.W + (self.DX - self.W) / 2
            gx = 10 + (depth + 1) * self.DX
            if len(leaves) > 3:  # many devices on one switch / port: a matrix instead of one long column
                cols = max(1, int((cw - gx) // (self.W + gap)))
                top = y[0]
                rows = []
                for i, c in enumerate(leaves):
                    r, k = divmod(i, cols)
                    if k == 0:
                        rows.append([])
                    rows[-1].append(c)
                    self.draw_node(c, gx + k * (self.W + gap), top + r * self.DY, c["id"] in path)
                y[0] = top + len(rows) * self.DY
                for r, row in enumerate(rows):
                    ry = top + r * self.DY + self.H / 2
                    col = next((line_col(c) for c in row if line_col(c) != "#c0c5cc"), "#c0c5cc")
                    cv.create_line(mid, ry, gx, ry, fill=col, width=2 if col != "#c0c5cc" else 1)
                    for k in range(1, len(row)):  # small bus under each row
                        bx = gx + k * (self.W + gap) - gap / 2
                        cv.create_line(bx - gap / 2, ry, bx + gap / 2, ry, fill="#c0c5cc")
                ys_.append(top)
                ys_.append(top + (len(rows) - 1) * self.DY)
            else:
                ys_ += [place(c, depth + 1) for c in leaves]
            cy = (min(ys_) + max(ys_)) / 2 if not leaves or len(leaves) <= 3 else min(ys_)
            for c in kids:
                if c["id"] not in self.boxes:
                    continue
                cx, ccy = self.boxes[c["id"]][0], self.boxes[c["id"]][1]
                if len(leaves) > 3 and c in leaves:
                    continue
                hot = c["id"] in path and n["id"] in path
                col = line_col(c)
                cv.create_line(x + self.W, cy + self.H / 2, mid, cy + self.H / 2, mid, ccy + self.H / 2, cx, ccy + self.H / 2,
                               fill="#1d4ed8" if hot else col, width=3 if hot else (2 if col != "#c0c5cc" else 1))
            if len(leaves) > 3:
                last = max(ys_)
                cv.create_line(x + self.W, cy + self.H / 2, mid, cy + self.H / 2, mid, last + self.H / 2, fill="#c0c5cc")
            self.draw_node(n, x, cy, n["id"] in path)
            return cy
        # the "Internet" root is not drawn: router, "not placed" and "offline" start at the left edge
        for top in [c for c in self.root["children"] if visible(c)]:
            place(top, 0)
            y[0] += 10
        cv.configure(scrollregion=(0, 0, max(10 + 5 * self.DX, cw), y[0] + 20))

    def draw_node(self, n, x, y, on_path):
        fill, line = STYLE.get(n["kind"], STYLE["dev"])
        sev = n.get("bad")
        if sev in BAD:
            fill, line = BAD[sev]
        width = 3 if (n["id"] == self.selected or on_path) else 1
        if n["id"] == self.selected:
            line = "#1d4ed8"
        cv = self.cv
        r = cv.create_rectangle(x, y, x + self.W, y + self.H, fill=fill, outline=line, width=width,
                                dash=(3, 2) if n.get("random") else None)
        icon = {"cloud": "☁", "router": "◉", "port": "▫", "gear": "≣", "group": "…"}.get(n["kind"], "")
        label = (icon + " " if icon else "") + n["label"]
        if n["children"] and n["kind"] not in ("dev", "off"):
            label += f"  ({n['count']})" + (" +" if n["id"] in self.collapsed else "")
        cv.create_text(x + 6, y + 9, anchor="w", text=label[:34], font=("Segoe UI", 9, "bold"),
                       fill="#98a2b3" if n["kind"] == "off" else "#1c2230")
        if n.get("sub"):
            cv.create_text(x + 6, y + 22, anchor="w", text=n["sub"][:40], font=("Segoe UI", 7), fill="#667085")
        self.boxes[n["id"]] = (x, y, n, r)

    # ---- interaction
    def hit(self, ev):
        x, y = self.cv.canvasx(ev.x), self.cv.canvasy(ev.y)
        for nid, (bx, by, n, _) in self.boxes.items():
            if bx <= x <= bx + self.W and by <= y <= by + self.H:
                return n
        return None

    def click(self, ev):
        n = self.hit(ev)
        if not n:
            return
        self.selected = n["id"]
        d = n.get("dev")
        if d:
            self.app.selected_device = d
            t = d.get("tag") or {}
            lines = [d.get("name") or "(no name)", f"IP {d.get('ip', '')}   MAC {d.get('mac') or '-'}",
                     d.get("vendor", ""), f"Type: {t.get('kind') or d.get('category', '')}",
                     f"Department: {t.get('dept') or '-'}   Location: {t.get('location') or '-'}",
                     f"Router port: {t.get('router_port') or '-'}   Switch port: {t.get('switch_port') or '-'}",
                     f"Status: {d.get('status', '')}"]
            if n.get("bad"):
                lines.append(f"\nPROBLEM: involved in a current {n['bad']} - see Problems / Root cause.")
            path = T.map_path(self.root, n["id"])
            names = [self.boxes[p][2]["label"] for p in path if p in self.boxes]
            lines.append("\nPath: " + " > ".join(names))
            self.var_info.set("\n".join(x for x in lines if x is not None))
        else:
            self.var_info.set(f"{n['label']}\n{n.get('sub', '')}\n{n['count']} device(s) behind it")
        self.redraw()

    def dclick(self, ev):
        n = self.hit(ev)
        if n and n["children"]:
            self.collapsed.symmetric_difference_update({n["id"]})
            self.redraw()

    def find(self):
        q = self.var_q.get().strip().lower()
        if not q or not self.root:
            return
        hits = []

        def walk(n):
            d = n.get("dev") or {}
            t = d.get("tag") or {}
            blob = " ".join([n["label"], n.get("sub", ""), d.get("mac") or "", d.get("vendor", ""), t.get("dept", ""),
                             t.get("location", ""), t.get("notes", "")]).lower()
            if q in blob:
                hits.append(n["id"])
            for c in n["children"]:
                walk(c)
        walk(self.root)
        if not hits:
            messagebox.showinfo(APP, f"Nothing on the map matches '{q}'.")
            return
        self.selected = hits[0]
        for p in T.map_path(self.root, hits[0]):
            self.collapsed.discard(p)
        self.redraw()
        bx, by = self.boxes[hits[0]][0], self.boxes[hits[0]][1]
        sr = [float(v) for v in str(self.cv.cget("scrollregion")).split()] or [0, 0, 1, 1]
        if sr[3] > 0:
            self.cv.yview_moveto(max(0, (by - 100) / sr[3]))
            self.cv.xview_moveto(max(0, (bx - 100) / max(sr[2], 1)))

    def _dev(self):
        d = self.app.selected_device
        if not d:
            messagebox.showinfo(APP, "Click a device on the map first.")
        return d

    def tag(self):
        d = self._dev()
        if d and d.get("mac"):
            TagDialog(self.app, [d])

    def analyse(self):
        d = self._dev()
        if d:
            self.app.open_device(d)

    def ping(self):
        d = self._dev()
        if d:
            self.app.ping_device(d)

    def web(self):
        d = self._dev()
        if d:
            self.app.open_web(d)

    def cmds(self):
        if self._dev():
            self.app.show_tab("commands")

    def show_dev(self):
        d = self._dev()
        if d:
            self.app.show_tab("devices")
            self.app.var_q.set(d.get("mac") or d.get("ip"))

    def export_csv(self):
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR, initialfile="network-doctor-tags.csv",
                                         defaultextension=".csv", filetypes=[("CSV", "*.csv")])
        if p:
            with open(p, "w", encoding="utf-8-sig", newline="") as f:
                f.write(T.tags_to_csv(self.app.devices, self.app.db))
            self.app.var_status.set(f"Tags saved to {p} - edit in Excel and import again.")

    def import_csv(self):
        p = filedialog.askopenfilename(initialdir=core.REPORT_DIR, filetypes=[("CSV", "*.csv")])
        if not p:
            return
        try:
            with open(p, encoding="utf-8-sig", errors="replace") as f:
                n, skipped = T.tags_from_csv(f.read(), self.app.db)
        except Exception as e:
            messagebox.showerror(APP, f"Could not import: {e}")
            return
        core.save_db(self.app.db)
        self.app.after_tags_changed()
        messagebox.showinfo(APP, f"{n} device tag(s) imported" + (f", {skipped} row(s) without a valid MAC skipped." if skipped else "."))

    def restore_from_backup(self):
        """Bring every camera / PC name, department and type back out of a backup zip or folder (Rakesh, 19 Dec:
        "read backup file and get all cameras and PC tagged names again"). It reads whichever of the known shapes
        the backup happens to carry - the shared tag mirror, the whole database, an exported tag sheet, or the
        saved last scan - shows what it found, and only fills in what this PC is missing."""
        import nd_tagrestore as TR
        p = filedialog.askopenfilename(title="Pick the backup (.zip) - or Cancel to pick a folder",
                                       filetypes=[("Backup", "*.zip"), ("All files", "*.*")])
        if not p:
            p = filedialog.askdirectory(title="Pick the backup folder")
        if not p:
            return
        try:
            found, notes = TR.read_backup(p)
        except Exception as e:  # noqa: BLE001
            messagebox.showerror(APP, "Could not read that backup: %s" % e)
            return
        if not found.get("tags"):
            messagebox.showinfo(APP, "No device names or tags were found in that backup.\n\nIt should contain "
                                     "one of: device-tags.json, devices_db.json, an exported tag sheet (CSV), or "
                                     "last_scan.json.")
            return
        if not messagebox.askyesno(APP, "%s\n\nFound in:\n%s\n\nBring them back? Anything you have named on this "
                                   "PC already is kept as it is." % (TR.summary(found, self.app.db),
                                                                     "\n".join(notes[:8]) or p)):
            return
        core.merge_tags(self.app.db, found)
        core.save_db(self.app.db)
        self.app.after_tags_changed()
        messagebox.showinfo(APP, "Done - %d device(s) read from the backup. Names, departments and types are "
                                 "back; they are also copied to the shared folder so the next reinstall keeps "
                                 "them." % len(found["tags"]))


# ==========================================================================
# IP-MAC binding
# ==========================================================================
class BindingTab:
    def __init__(self, app, parent):
        self.app = app
        self.checked = set()
        self.rows = {}
        # all the settings the old page showed - kept, but tucked into "Advanced" so the normal view is one button
        self.var_strict = tk.BooleanVar(value=False)
        self.var_block = tk.BooleanVar(value=False)
        self.var_rebind = tk.BooleanVar(value=False)
        self.var_bridge = tk.StringVar(value="bridge")
        self.want = {}  # mac -> IP chosen by the user for the reservation
        self.apply = self.undo = ""

        ttk.Label(parent, text="Give every device the same IP for good (a DHCP reservation on the router). "
                  "Devices stay on 'automatic', so nothing on them changes - this is what stops IP clashes.",
                  wraplength=1100, foreground="#344054", padding=(0, 6)).pack(anchor="w")

        # --- the one simple action ---
        top = self.top_row = ttk.Frame(parent)
        top.pack(fill="x")
        ttk.Button(top, text="Bind all devices to their current IP", style="Big.TButton",
                   command=self.bind_all_current).pack(side="left")
        self.var_sum = tk.StringVar(value="")
        ttk.Label(top, textvariable=self.var_sum, foreground="#667085").pack(side="left", padx=12)
        self.adv_on = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Advanced", variable=self.adv_on, command=self._toggle_adv).pack(side="right")

        # --- advanced (hidden by default) ---
        self.adv = ttk.Frame(parent)
        a1 = ttk.Frame(self.adv)
        a1.pack(fill="x", pady=(4, 0))
        ttk.Button(a1, text="Tick all", command=self.tick_all).pack(side="left")
        ttk.Button(a1, text="Untick all", command=self.untick_all).pack(side="left", padx=6)
        ttk.Checkbutton(a1, text="Strict: a hand-typed IP cannot use the network", variable=self.var_strict).pack(
            side="left", padx=10)
        ttk.Checkbutton(a1, text="Block randomized MACs", variable=self.var_block).pack(side="left")
        ttk.Checkbutton(a1, text="Moved devices: bind NEW IP", variable=self.var_rebind).pack(side="left", padx=(10, 0))
        ttk.Label(a1, text="Bridge:").pack(side="left", padx=(10, 2))
        ttk.Entry(a1, textvariable=self.var_bridge, width=9).pack(side="left")
        a2 = ttk.Frame(self.adv)
        a2.pack(fill="x", pady=2)
        ttk.Button(a2, text="Bind ticked devices on the router", style="Big.TButton",
                   command=self.bind_now).pack(side="left")
        ttk.Button(a2, text="Set IP of selected...", command=self.edit_ip).pack(side="left", padx=6)
        ttk.Button(a2, text="Forget binding of selected", command=self.forget).pack(side="left")
        ttk.Button(a2, text="Only show commands", command=self.make).pack(side="left", padx=6)
        ttk.Button(a2, text="Copy", command=lambda: self.copy(self.apply)).pack(side="left")
        ttk.Button(a2, text="Copy UNDO", command=lambda: self.copy(self.undo)).pack(side="left", padx=4)
        ttk.Button(a2, text="Save .rsc", command=self.save).pack(side="left")
        ttk.Button(a2, text="PC fix script...", command=lambda: FixScriptDialog(app)).pack(side="left", padx=6)

        pw = ttk.PanedWindow(parent, orient="vertical")
        pw.pack(fill="both", expand=True, pady=(6, 0))
        a, b = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(a, weight=3)
        pw.add(b, weight=2)
        self.tv = UI["make_tree"](a, ("bind", "name", "dept", "ip", "mac", "type", "note"),
                                  ("Bind", "Name", "Department", "IP", "MAC", "IP type now", "Note"),
                                  (50, 200, 130, 115, 140, 110, 420), first=None, search=True)
        self.tv.bind("<Button-1>", self.toggle)
        self.tv.bind("<Double-1>", self.edit_ip)
        self.txt = UI["text_box"](b)
        self.txt.configure(font=("Consolas", 9))

    def _toggle_adv(self):
        if self.adv_on.get():
            self.adv.pack(fill="x", after=self.top_row)
        else:
            self.adv.pack_forget()

    def bind_all_current(self):
        """The one simple action: tick every bindable device, keep each on its current IP, and reserve them all
        on the router in one go - no strict mode, no manual IPs, nothing that can cut a device off."""
        self.want = {}
        self.var_strict.set(False)
        self.tick_all()
        self.bind_now()

    def refresh(self):
        app = self.app
        tags = T.tags_of(app.db)
        with core.DB_LOCK:
            binds = dict(app.db.get("bindings") or {})
        self.cands = T.binding_candidates(app.devices, app.issues, app.gw)
        tv = self.tv
        tv.delete(*tv.get_children())
        self.rows = {}
        for c in self.cands:
            d = c["dev"]
            t = tags.get(d["mac"], {})
            if d.get("self"):
                self.checked.add(d["mac"])
            typ = app.ip_type_of(d)
            note = c["why"] or ("this PC - always bound (keeps your WinBox access in strict mode)" if d.get("self")
                                else "manual IP: bind it, then switch the device to automatic" if "tatic" in typ else "")
            b = binds.get(d["mac"])
            if b and b.get("ip") and b["ip"] != d["ip"]:
                user = self._ip_user(b["ip"], d["mac"])
                note = (f"BOUND to {b['ip']} but now on {d['ip']}. " +
                        (f"{b['ip']} is now used by {user} - tick 'Moved devices: bind their NEW IP'." if user else
                         "Commands keep " + b["ip"] + " (paste them, then renew the device's IP), or tick 'Moved "
                         "devices: bind their NEW IP'.")) + (" " + note if note else "")
            elif b:
                note = f"bound to {b['ip']} ({b.get('time', '')})" + (" - " + note if note else "")
            w = self.want.get(d["mac"])
            if w:
                note = f"will be bound to {w} (chosen) - renew the device's IP after applying" + (
                    " - " + c["why"] if c["why"] else "")
            iid = tv.insert("", "end", values=("☑" if d["mac"] in self.checked and c["ok"] else ("☐" if c["ok"] else "—"),
                                               t.get("name") or d.get("name") or "-", t.get("dept", ""),
                                               f"{w}  (now {d['ip']})" if w else d["ip"], d["mac"],
                                               typ, note), tags=() if c["ok"] else ("warning",))
            self.rows[iid] = c
        self.var_sum.set(f"{len(self.checked & {c['dev']['mac'] for c in self.cands if c['ok']})} of "
                         f"{sum(1 for c in self.cands if c['ok'])} bindable devices ticked")

    def _ip_user(self, ip, mac):
        """Name / MAC of another online device using ip, or ''."""
        for d in self.app.devices:
            if d.get("online") and d.get("mac") != mac and ip in (d.get("ips") or {d.get("ip")}):
                return d.get("name") or d.get("mac") or ip
        return ""

    def check_ip(self, ip, mac):
        """'' when ip may be reserved for mac, otherwise the reason."""
        import ipaddress
        try:
            a = ipaddress.IPv4Address(ip)
        except ValueError:
            return "that is not an IP address"
        try:
            net = ipaddress.ip_network(self.app.net, strict=False)
        except ValueError:
            net = None
        if net and a not in net:
            return f"it is outside this network ({net})"
        if net and a in (net.network_address, net.broadcast_address):
            return "it is the network / broadcast address"
        if ip == self.app.gw:
            return "it is the router's own IP"
        user = self._ip_user(ip, mac)
        if user:
            return f"{user} is using it now"
        with core.DB_LOCK:
            other = next((m for m, b in (self.app.db.get("bindings") or {}).items() if b.get("ip") == ip and m != mac),
                         None)
        other = other or next((m for m, w in self.want.items() if w == ip and m != mac), None)
        if other:
            return f"it is already reserved for {other}"
        return ""

    def edit_ip(self, ev=None):
        if ev is not None:
            iid = self.tv.identify_row(ev.y)
            if iid:
                self.tv.selection_set(iid)
        sel = [i for i in self.tv.selection() if i in self.rows]
        if not sel:
            messagebox.showinfo(APP, "Select (highlight) a device first, or double-click its row.")
            return "break"
        c = self.rows[sel[0]]
        d = c["dev"]
        if not c["ok"]:
            messagebox.showinfo(APP, f"This device cannot be bound yet: {c['why']}.")
            return "break"
        cur = self.want.get(d["mac"]) or ((self.app.db.get("bindings") or {}).get(d["mac"]) or {}).get("ip") or d["ip"]
        while True:
            ip = simpledialog.askstring(APP, f"IP to reserve for {d.get('name') or d['mac']} ({d['mac']}).\n"
                                             f"Now on {d['ip']}. Empty = use its current IP.",
                                        initialvalue=cur, parent=self.app)
            if ip is None:
                return "break"
            ip = ip.strip()
            if not ip or ip == d["ip"]:
                self.want.pop(d["mac"], None)
                break
            why = self.check_ip(ip, d["mac"])
            if not why:
                self.want[d["mac"]] = ip
                break
            messagebox.showwarning(APP, f"{ip} cannot be used: {why}.")
            cur = ip
        self.checked.add(d["mac"])
        self.refresh()
        return "break"

    def bind_now(self):
        """Ticked devices -> reservations on the router directly (no WinBox, no copy / paste)."""
        if not self.app.router_client(ask=False):
            self.make()
            if self.apply and messagebox.askyesno(
                    APP, "No router login is saved yet, so Network Doctor cannot send this to the router itself.\n\n"
                         "Open Setup to save the router login now? (The commands are shown below meanwhile.)"):
                self.app.show_tab("setup")
            return
        self.apply = ""
        self.apply_router()

    def apply_router(self):
        if not self.apply:
            self.make()
        if self.apply:
            self.app.router_apply(self.apply, f"IP-MAC binding ({self.apply.count('mac-address=')} devices)",
                                  done=lambda err: None if err else self.app.var_status.set(
                                      "Binding applied. Renew the IP on moved devices (unplug / re-plug, or "
                                      "'ipconfig /renew'), then scan again."))

    def forget(self):
        sel = [self.rows[i]["dev"]["mac"] for i in self.tv.selection() if i in self.rows]
        with core.DB_LOCK:
            b = self.app.db.get("bindings") or {}
            gone = [m for m in sel if m in b]
            for m in gone:
                del b[m]
        if not gone:
            messagebox.showinfo(APP, "Select (highlight) one or more bound devices in the list first.")
            return
        core.save_db(self.app.db)
        self.refresh()
        self.app.var_status.set(f"Forgot {len(gone)} binding(s). Network Doctor no longer warns about them. To also "
                                "remove the reservation on the router, use 'Copy UNDO commands' or delete the lease "
                                "in WinBox > IP > DHCP Server > Leases.")

    def toggle(self, ev):
        iid = self.tv.identify_row(ev.y)
        c = self.rows.get(iid)
        if not c or not c["ok"] or self.tv.identify_column(ev.x) not in ("#1",):
            return
        mac = c["dev"]["mac"]
        if c["dev"].get("self"):
            return
        self.checked.symmetric_difference_update({mac})
        self.refresh()

    def tick_all(self):
        self.checked |= {c["dev"]["mac"] for c in self.cands if c["ok"]}
        self.refresh()

    def untick_all(self):
        self.checked = {c["dev"]["mac"] for c in self.cands if c["dev"].get("self")}
        self.refresh()

    def make(self):
        rows = [c["dev"] for c in self.cands if c["ok"] and c["dev"]["mac"] in self.checked]
        # A bound device that shows up on another IP keeps its reserved IP (that is what the warning asks for),
        # unless the user chose to move the binding, or the reserved IP is now taken by another device.
        with core.DB_LOCK:
            binds = dict(self.app.db.get("bindings") or {})
        kept = []
        rows = [dict(d, ip=self.want[d["mac"]]) if self.want.get(d["mac"]) else d for d in rows]
        if not self.var_rebind.get():
            out = []
            for d in rows:
                b = binds.get(d["mac"])
                if (not self.want.get(d["mac"]) and b and b.get("ip") and b["ip"] != d["ip"]
                        and not self._ip_user(b["ip"], d["mac"])):
                    d = dict(d, ip=b["ip"])
                    kept.append(d)
                out.append(d)
            rows = out
        if not rows:
            messagebox.showinfo(APP, "Tick at least one device.")
            return
        if self.var_strict.get() and not messagebox.askyesno(
                APP, "Strict mode: after pasting, ONLY the ticked devices and devices that get their IP from the "
                     "router can talk to the router. A printer / camera with a hand-typed IP that is NOT ticked "
                     "loses network.\n\nTick every device that must keep working (the list ticks this PC for you). "
                     "Keep the undo commands ready.\n\nContinue?"):
            return
        if self.var_block.get() and not messagebox.askyesno(
                APP, "Block randomized MACs: phones and laptops using a private / random Wi-Fi address will get no "
                     "network until they switch to their device MAC for this Wi-Fi.\n\nContinue?"):
            return
        self.apply, self.undo = T.binding_commands(rows, T.tags_of(self.app.db), self.var_strict.get(),
                                                   self.var_block.get(), self.var_bridge.get().strip() or "bridge")
        with core.DB_LOCK:
            b = self.app.db.setdefault("bindings", {})
            for d in rows:
                b[d["mac"]] = {"ip": d["ip"], "time": core.now_s()}
        core.save_db(self.app.db)
        t = self.txt
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", self.apply)
        t.insert("end", "\n# ------------------------------- UNDO (keep these) -------------------------------\n")
        t.insert("end", self.undo)
        t.configure(state="disabled")
        self.var_sum.set(f"Commands for {len(rows)} devices ready - Copy and paste them in WinBox > New Terminal. "
                         "Network Doctor will warn if a bound device later shows up on another IP." +
                         (f" {len(kept)} moved device(s) keep their reserved IP - renew their IP after pasting."
                          if kept else ""))

    def copy(self, text):
        if not text:
            messagebox.showinfo(APP, "Press 'Make router commands' first.")
            return
        self.app.clipboard_clear()
        self.app.clipboard_append(text)
        self.app.var_status.set("Copied - paste in WinBox > New Terminal.")

    def save(self):
        if not self.apply:
            messagebox.showinfo(APP, "Press 'Make router commands' first.")
            return
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR, initialfile=time.strftime("ndbind-%Y%m%d.rsc"),
                                         defaultextension=".rsc", filetypes=[("RouterOS script", "*.rsc")])
        if p:
            name = T.write_rsc(p, self.apply, self.undo)
            messagebox.showinfo(APP, T.RSC_HOWTO.format(file=name, undo=name[:-4] + "-undo.rsc"))
            self.app.var_status.set(f"Saved {p} and its undo file.")


# ==========================================================================
# PC fix script
# ==========================================================================
class FixScriptDialog(tk.Toplevel):
    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("PC fix script - run on every office PC")
        self.transient(app)
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        ttk.Label(f, text="Creates NetworkDoctor-PC-Fix.cmd. Run it once on each Windows PC (double-click, from a "
                          "shared folder, or a domain login script). It asks for administrator rights itself.",
                  wraplength=560, justify="left").pack(anchor="w", pady=(0, 8))
        self.v = {k: tk.BooleanVar(value=val) for k, val in
                  (("random_off", True), ("renew", True), ("lock_gw", False), ("report", True), ("daily", True),
                   ("maint", False))}
        ttk.Checkbutton(f, text="Turn off random (private) MAC addresses for Wi-Fi - the PC keeps one MAC",
                        variable=self.v["random_off"]).pack(anchor="w")
        row = ttk.Frame(f)
        row.pack(anchor="w", pady=2)
        ttk.Label(row, text="Manually typed IP found on the PC:").pack(side="left")
        self.var_dhcp = tk.StringVar(value="ask")
        for val, txt in (("ask", "ask the person"), ("yes", "switch to automatic"), ("no", "leave it")):
            ttk.Radiobutton(row, text=txt, value=val, variable=self.var_dhcp).pack(side="left", padx=6)
        ttk.Checkbutton(f, text="Renew the IP and clear old ARP / DNS caches (a few seconds offline)",
                        variable=self.v["renew"]).pack(anchor="w")
        gwd = next((d for d in app.devices if d.get("ip") == app.gw and d.get("mac")), None)
        self.gw_mac = gwd["mac"] if gwd else ""
        ttk.Checkbutton(f, text=f"Lock the router's MAC {self.gw_mac or '(scan first)'} - stops NetCut / ARP spoofing "
                                "(use the Undo script if the router is ever replaced)",
                        variable=self.v["lock_gw"]).pack(anchor="w")
        ttk.Checkbutton(f, text=f"Report the PC's name, user, MAC and hardware (model, serial, CPU, RAM, SSD, printers, mouse, keyboard, antivirus, drivers) "
                                f"to this Network Doctor ({app.lip}) - fills the Inventory and tags it on the map", variable=self.v["report"]).pack(anchor="w")
        ttk.Checkbutton(f, text="Keep the details up to date: the PC reports again every day by itself (a small Windows "
                                "task; the Undo script removes it)", variable=self.v["daily"]).pack(anchor="w", padx=(20, 0))
        ttk.Checkbutton(f, text="Weekly disk maintenance (Sundays 3am): Windows' own TRIM on an SSD or defrag on a "
                                "spinning disk, plus an online health check - never a live repair or a forced "
                                "defrag while someone is using the PC; the Undo script removes the task",
                        variable=self.v["maint"]).pack(anchor="w")
        ttk.Label(f, text="\nFor an unattended login script choose 'switch to automatic' or 'leave it' (nobody is "
                          "there to answer). Run from \\\\server\\share or a local copy - not a mapped drive letter, "
                          "which disappears when Windows asks for admin rights.", wraplength=560, foreground="#667085",
                  justify="left").pack(anchor="w")
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(10, 0))
        ttk.Button(bar, text="Create scripts", style="Big.TButton", command=self.create).pack(side="right")
        ttk.Button(bar, text="Cancel", command=self.destroy).pack(side="right", padx=6)
        ttk.Button(bar, text="Inventory only (changes nothing)", command=self.inventory_only).pack(side="left")

    def inventory_only(self):
        """Only read the PC details (RAM, SSD, printers, antivirus...) and report them; no network changes."""
        for k in ("random_off", "renew", "lock_gw", "maint"):
            self.v[k].set(False)
        self.v["report"].set(True)
        self.v["daily"].set(True)
        self.var_dhcp.set("no")
        self.create()

    def create(self):
        app = self.app
        opts = {k: v.get() for k, v in self.v.items()}
        opts["to_dhcp"] = self.var_dhcp.get()
        if opts["lock_gw"] and not self.gw_mac:
            messagebox.showerror(APP, "Run a scan first so the router's MAC is known.")
            return
        key = app.enable_reports() if opts["report"] else ""
        url = f"http://{app.lip}:8787/api/report" if opts["report"] else ""
        fix, undo = T.pc_fix_script(opts, app.gw, self.gw_mac, url, key)
        folder = os.path.join(core.REPORT_DIR, "PC fix")
        os.makedirs(folder, exist_ok=True)
        for name, text in (("NetworkDoctor-PC-Fix.cmd", fix), ("NetworkDoctor-PC-Undo.cmd", undo)):
            with open(os.path.join(folder, name), "w", encoding="ascii", errors="replace", newline="") as fh:
                fh.write(text)
        self.destroy()
        messagebox.showinfo(APP, f"Created in:\n{folder}\n\n- NetworkDoctor-PC-Fix.cmd: run on each PC\n"
                                 "- NetworkDoctor-PC-Undo.cmd: reverses it\n\n"
                                 + ("Each PC reports back here and gets tagged with its name. Keep Network Doctor "
                                    "open while the scripts run." if opts["report"] else ""))
        app.open_folder(folder)


# ==========================================================================
# command library
# ==========================================================================
class CommandsTab:
    def __init__(self, app, parent):
        self.app = app
        top = ttk.Frame(parent, padding=(0, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Device:").pack(side="left")
        self.var_dev = tk.StringVar()
        self.cb = ttk.Combobox(top, textvariable=self.var_dev, width=46)
        self.cb.pack(side="left", padx=4)
        self.devmap = {}
        Suggest(self.cb, lambda: list(self.devmap), on_pick=lambda v: self.pick_dev())
        self.cb.bind("<<ComboboxSelected>>", lambda e: self.pick_dev())
        ttk.Label(top, text="Brand / type:").pack(side="left", padx=(10, 0))
        self.var_grp = tk.StringVar(value="All")
        self.cb_grp = ttk.Combobox(top, textvariable=self.var_grp, width=34, state="readonly")
        self.cb_grp.pack(side="left", padx=4)
        self.cb_grp.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Find:").pack(side="left", padx=(6, 0))
        self.var_cq = tk.StringVar()
        ent = ttk.Entry(top, textvariable=self.var_cq, width=16)
        ent.pack(side="left", padx=4)
        ent.bind("<KeyRelease>", lambda e: self.refresh())
        ttk.Button(top, text="Delete my command", command=self.delete).pack(side="right")
        ttk.Button(top, text="Add my own command...", command=self.add).pack(side="right", padx=6)
        ttk.Button(top, text="PC fix script...", command=lambda: FixScriptDialog(app)).pack(side="right")
        pw = ttk.PanedWindow(parent, orient="vertical")
        pw.pack(fill="both", expand=True)
        a, b = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(a, weight=3)
        pw.add(b, weight=1)
        self.tv = UI["make_tree"](a, ("where", "cmd"), ("Run on", "Command"), (130, 650), first=("What it does", 380))
        self.tv.bind("<<TreeviewSelect>>", self.show)
        self.tv.bind("<Double-1>", lambda e: self.run())
        bar = ttk.Frame(b, padding=(0, 6))
        bar.pack(fill="x")
        ttk.Button(bar, text="Copy", style="Big.TButton", command=self.copy).pack(side="left")
        self.btn_run = ttk.Button(bar, text="Run on this PC", command=self.run)
        self.btn_run.pack(side="left", padx=6)
        self.btn_router = ttk.Button(bar, text="Run on router", command=self.run_router)
        self.btn_router.pack(side="left")
        self.var_cmd = tk.StringVar(value="")
        ttk.Entry(bar, textvariable=self.var_cmd, font=("Consolas", 10)).pack(side="left", fill="x", expand=True, padx=6)
        self.var_use = tk.StringVar(value="Select a command.")
        ttk.Label(b, textvariable=self.var_use, wraplength=1100, justify="left").pack(anchor="w")
        self.items = {}

    def all_commands(self):
        mine = [tuple(c) for c in self.app._settings().get("custom_cmds", [])]
        return [("My commands",) + c[1:] if c[0] != "My commands" else c for c in mine] + list(T.COMMANDS)

    def refresh(self):
        devs = [d for d in self.app.devices if d.get("online")]
        self.devmap = {f"{d.get('name') or '-'}  {d.get('ip', '')}  {d.get('mac') or ''}": d for d in devs}
        self.cb.configure(values=list(self.devmap))
        sd = self.app.selected_device
        if sd:
            key = next((k for k, d in self.devmap.items() if d is sd or (d.get("mac") and d.get("mac") == sd.get("mac"))), "")
            self.var_dev.set(key)
        tv = self.tv
        tv.delete(*tv.get_children())
        self.items = {}
        groups = {}
        allc = self.all_commands()
        names = list(dict.fromkeys(c[0] for c in allc))
        self.cb_grp.configure(values=["All"] + names)
        want, q = self.var_grp.get(), self.var_cq.get().strip().lower()
        for c in allc:
            cat = c[0]
            if want not in ("All", "") and cat != want:
                continue
            if q and q not in " ".join(c).lower():
                continue
            if cat not in groups:
                groups[cat] = tv.insert("", "end", text=cat, open=True, tags=("cat",))
            iid = tv.insert(groups[cat], "end", text=c[2], values=(c[1], c[3].replace("\n", "  ;  ")))
            self.items[iid] = c
        self.show()

    def select_group(self, name):
        self.var_grp.set(name)
        self.refresh()

    def pick_dev(self):
        self.app.selected_device = self.devmap.get(self.var_dev.get())
        self.show()

    def values(self):
        app = self.app
        gwd = next((d for d in app.devices if d.get("ip") == app.gw and d.get("mac")), None)
        return T.command_values(app.selected_device, app.gw, gwd["mac"] if gwd else "", app.lip)

    def current(self):
        sel = self.tv.selection()
        return self.items.get(sel[0]) if sel else None

    def show(self, _=None):
        c = self.current()
        if not c:
            return
        text, missing = T.fill(c[3], self.values())
        self.var_cmd.set(text)
        where = {"This PC": "Runs on this PC (Run button) - or copy it to another PC.",
                 "Router": "Run on router (router login in Setup) - or paste it in WinBox > New Terminal.",
                 "Each PC": "Run on the PC concerned."}.get(
            c[1], "Paste it in that device's console (SSH / Telnet / serial) or follow it on its web page. "
                  "Check the model's manual: commands differ a little between firmware versions.")
        self.var_use.set(f"{c[2]}\n{c[4]}\n{where}" + (f"\nStill to fill: {', '.join(missing)} (asked when you run it)"
                                                       if missing else "")
                         + (f"\n\nPaste these lines one after the other:\n{text}" if "\n" in text else ""))
        plat = "Windows" if core.IS_WIN else "Mac" if core.IS_MAC else "Linux" if core.IS_LINUX else None
        can = c[1] == "This PC" and (c[0] == plat or c[0] == "My commands")
        self.btn_run.configure(state="normal" if can else "disabled")
        self.btn_router.configure(state="normal" if c[1] == "Router" else "disabled")

    def _final(self):
        text = self.var_cmd.get().strip()
        for k in sorted(set(re.findall(r"\{(\w+)\}", text))):
            hint = {"adapter": " (adapter name from 'ipconfig', e.g. Ethernet or Wi-Fi)",
                    "tcpport": " (TCP port, e.g. 80, 443, 445, 3389, 1433)", "host": " (a name, e.g. google.com)",
                    "limit": " (speed, e.g. 5M or 512k)", "port": " (router port, e.g. ether2)"}.get(k, "")
            v = simpledialog.askstring(APP, f"Value for {{{k}}}" + hint, parent=self.app)
            if not v:
                return None
            text = text.replace("{" + k + "}", v)
        return text

    def copy(self):
        text = self._final()
        if text:
            self.app.clipboard_clear()
            self.app.clipboard_append(text)
            self.app.var_status.set("Command copied.")

    def run(self):
        c = self.current()
        if not c or str(self.btn_run["state"]) == "disabled":
            return
        text = self._final()
        if not text:
            return
        try:
            if core.IS_WIN:
                # one plain string: cmd would mangle quotes like name="Ethernet" if Python quoted the pieces
                subprocess.Popen(f"cmd /k {text}", creationflags=0x00000010)  # new console window
            elif core.IS_MAC:
                esc = text.replace("\\", "\\\\").replace('"', '\\"')
                subprocess.Popen(["osascript", "-e", f'tell application "Terminal" to do script "{esc}"',
                                  "-e", 'tell application "Terminal" to activate'])
            else:
                subprocess.Popen(["x-terminal-emulator", "-e", "sh", "-c", text + "; exec sh"])
        except Exception as e:
            messagebox.showerror(APP, str(e))

    def run_router(self):
        c = self.current()
        if not c or c[1] != "Router":
            return
        text = self._final()
        if not text:
            return
        if re.search(r"\b(add|set|remove|disable|enable|reboot|reset)\b", text) and not messagebox.askyesno(
                APP, f"This changes the router:\n\n{text}\n\nRun it now?"):
            return
        self.app.router_cli(text, c[2])

    def add(self):
        name = simpledialog.askstring(APP, "What does the command do? (short name)", parent=self.app)
        if not name:
            return
        cmd = simpledialog.askstring(APP, "Command (you can use {ip} {mac} {name} {gw} {port}):", parent=self.app)
        if not cmd:
            return
        where = "Router" if messagebox.askyesno(APP, "Is it a router (WinBox terminal) command?\n\nNo = runs on this PC") \
            else "This PC"
        use = simpledialog.askstring(APP, "When to use it (optional):", parent=self.app) or ""
        st = self.app._settings()
        st.setdefault("custom_cmds", []).append(["My commands", where, name, cmd, use])
        self.app._save_settings()
        self.refresh()

    def delete(self):
        c = self.current()
        if not c or c[0] != "My commands":
            messagebox.showinfo(APP, "Select one of your own commands (under 'My commands').")
            return
        st = self.app._settings()
        st["custom_cmds"] = [x for x in st.get("custom_cmds", []) if tuple(x)[1:] != tuple(c)[1:]]
        self.app._save_settings()
        self.refresh()


# ==========================================================================
# usage: apps, websites, devices, productivity, advice
# ==========================================================================
class Suggest:
    """Type-to-search for a combobox: a list of matches drops down under it while typing (name, IP, MAC)."""

    def __init__(self, cb, values, on_pick=None):
        self.cb, self.values, self.on_pick = cb, values, on_pick
        self.pop = None
        cb.bind("<KeyRelease>", self.key, add="+")
        cb.bind("<FocusOut>", lambda e: cb.after(200, self.close), add="+")

    def key(self, ev):
        if ev.keysym in ("Return", "KP_Enter"):
            if self.pop and self.lb.size():
                self.pick(0)
            return
        if ev.keysym in ("Escape",):
            self.close()
            return
        if ev.keysym in ("Up", "Down", "Tab", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            if ev.keysym == "Down" and self.pop:
                self.lb.focus_set()
                self.lb.selection_set(0)
            return
        q = self.cb.get().strip().lower()
        words = q.split()
        hits = [v for v in self.values() if words and all(w in v.lower() for w in words)][:15]
        if not hits:
            self.close()
            return
        if not self.pop:
            self.pop = tk.Toplevel(self.cb)
            self.pop.overrideredirect(True)
            try:
                self.pop.attributes("-topmost", True)
            except Exception:
                pass
            self.lb = tk.Listbox(self.pop, font=("Segoe UI", 10), activestyle="none", relief="solid", borderwidth=1)
            self.lb.pack(fill="both", expand=True)
            self.lb.bind("<ButtonRelease-1>", lambda e: self.pick(self.lb.nearest(e.y)))
            self.lb.bind("<Return>", lambda e: self.pick((self.lb.curselection() or (0,))[0]))
            self.lb.bind("<Escape>", lambda e: self.close())
        self.lb.delete(0, "end")
        for h in hits:
            self.lb.insert("end", h)
        self.lb.configure(height=min(len(hits), 10))
        x, y = self.cb.winfo_rootx(), self.cb.winfo_rooty() + self.cb.winfo_height()
        self.pop.geometry(f"{max(self.cb.winfo_width(), 320)}x{min(len(hits), 10) * 20 + 4}+{x}+{y}")

    def pick(self, i):
        try:
            v = self.lb.get(i)
        except Exception:
            return
        self.cb.set(v)
        self.close()
        self.cb.icursor("end")
        if self.on_pick:
            self.on_pick(v)

    def close(self):
        if self.pop:
            try:
                self.pop.destroy()
            except Exception:
                pass
            self.pop = None


_UNITS = {"b": 1, "kb": 1e3, "mb": 1e6, "gb": 1e9, "tb": 1e12, "bps": 1, "kbps": 1e3, "mbps": 1e6, "gbps": 1e9}


def _sort_key(v):
    """'1.4 GB' / '5 h 20' / '75%' / '12 min' / names -> something that sorts the way a person expects."""
    t = str(v).strip().lower()
    m = re.fullmatch(r"(\d+) h (\d+)", t)
    if m:
        return (0, int(m.group(1)) * 60 + int(m.group(2)))
    m = re.fullmatch(r"(\d+) min", t)
    if m:
        return (0, int(m.group(1)))
    m = re.fullmatch(r"([\d.,]+)\s*([kmgt]?b(?:ps)?)?%?", t)
    if m:
        try:
            return (0, float(m.group(1).replace(",", "")) * _UNITS.get(m.group(2) or "b", 1))
        except ValueError:
            pass
    return (1, t)


def sortable(tv):
    """Click a column title to sort by it (numbers / sizes biggest first, names A-Z); click again to reverse."""
    state = {}

    def by(col):
        rev = state.get(col, None)
        rev = (col != "#0") if rev is None else not rev
        state.clear()
        state[col] = rev
        items = list(tv.get_children(""))
        items.sort(key=lambda i: _sort_key(tv.item(i, "text") if col == "#0" else tv.set(i, col)), reverse=rev)
        for pos, i in enumerate(items):
            tv.move(i, "", pos)
    tv.heading("#0", command=lambda: by("#0"))
    for c in tv["columns"]:
        tv.heading(c, command=lambda c=c: by(c))


class UsageTab:
    PERIODS = {"Today": 1, "Last 7 days": 7, "Last 30 days": 30}

    def __init__(self, app, parent):
        import nd_usage as US
        self.US = US
        self.app = app
        top = ttk.Frame(parent, padding=(0, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Period:").pack(side="left")
        self.var_period = tk.StringVar(value="Today")
        cb = ttk.Combobox(top, textvariable=self.var_period, values=list(self.PERIODS), state="readonly", width=13)
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Device:").pack(side="left", padx=(10, 0))
        self.var_dev = tk.StringVar(value="All devices")
        self.cb_dev = ttk.Combobox(top, textvariable=self.var_dev, state="readonly", width=34)
        self.cb_dev.pack(side="left", padx=4)
        self.cb_dev.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(top, text="Refresh", command=self.refresh).pack(side="left", padx=4)
        ttk.Button(top, text="Open dashboard (charts)", style="Big.TButton", command=self.dashboard).pack(side="right")
        ttk.Button(top, text="Monthly report", command=self.month_report).pack(side="right", padx=6)
        ttk.Button(top, text="Export (Excel CSV)", command=self.export).pack(side="right", padx=6)
        self.var_kpi = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self.var_kpi, font=("Segoe UI", 11, "bold"), padding=(0, 2)).pack(anchor="w")
        cat = ttk.Frame(parent)
        cat.pack(fill="x", pady=(0, 4))
        ttk.Label(cat, text="Selected app / website is:", foreground="#344054").pack(side="left")
        for c in (US.WORK, US.NEUTRAL, US.PERSONAL):
            ttk.Button(cat, text=US.CAT_LABEL[c], command=lambda c=c: self.set_cat(c)).pack(side="left", padx=3)
        ttk.Button(cat, text="Built-in rule", command=lambda: self.set_cat(None)).pack(side="left", padx=3)
        ttk.Label(cat, text="  for").pack(side="left")
        self.var_for = tk.StringVar(value="Everyone")
        self.cb_for = ttk.Combobox(cat, textvariable=self.var_for, state="readonly", width=18)
        self.cb_for.pack(side="left", padx=4)
        ttk.Button(cat, text="App list (all apps and their websites)...", command=lambda: AppListDialog(self)).pack(
            side="left", padx=8)
        ttk.Label(cat, text="(remembered, and applied to the history too)", foreground="#667085").pack(side="left")
        flt = ttk.Frame(parent)
        flt.pack(fill="x", pady=(0, 4))
        ttk.Label(flt, text="Find (user, app, website):").pack(side="left")
        self.var_find = tk.StringVar()
        e = ttk.Entry(flt, textvariable=self.var_find, width=24)
        e.pack(side="left", padx=4)
        e.bind("<KeyRelease>", lambda ev: self.fill())
        ttk.Label(flt, text="Category:").pack(side="left", padx=(8, 0))
        self.var_cat = tk.StringVar(value="All")
        cb = ttk.Combobox(flt, textvariable=self.var_cat, state="readonly", width=14,
                          values=["All"] + [US.CAT_LABEL[c] for c in (US.WORK, US.NEUTRAL, US.PERSONAL)])
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.fill())
        ttk.Label(flt, text="Department:").pack(side="left", padx=(8, 0))
        self.var_dept = tk.StringVar(value="All")
        self.cb_dept = ttk.Combobox(flt, textvariable=self.var_dept, state="readonly", width=14, values=["All"])
        self.cb_dept.pack(side="left", padx=4)
        self.cb_dept.bind("<<ComboboxSelected>>", lambda e: self.fill())
        ttk.Label(flt, text="Click a column title to sort (e.g. Traffic = biggest first)",
                  foreground="#667085").pack(side="left", padx=8)
        ttk.Button(flt, text="Get exact website names...", command=self.exact_names).pack(side="right")
        # Sub-tabs like the Computers tab, so each view has room instead of four cramped panes (Rakesh, 12 Dec:
        # usage menu is confusing; show everything clearly with tables + charts and live update).
        nb = ttk.Notebook(parent)
        nb.pack(fill="both", expand=True)
        f_over = ttk.Frame(nb); nb.add(f_over, text="Overview")
        f_apps = ttk.Frame(nb); nb.add(f_apps, text="Apps")
        f_sites = ttk.Frame(nb); nb.add(f_sites, text="Websites")
        f_devs = ttk.Frame(nb); nb.add(f_devs, text="By device")
        f_waste = ttk.Frame(nb); nb.add(f_waste, text="Time wasters")
        f_big = ttk.Frame(nb); nb.add(f_big, text="Big downloads")
        f_pat = ttk.Frame(nb); nb.add(f_pat, text="Patterns")
        self._nb = nb

        # --- Overview: headline tiles + two bar charts (top apps, top websites), rebuilt each refresh ---
        self.over_tiles = ttk.Frame(f_over); self.over_tiles.pack(fill="x", padx=6, pady=(8, 4))
        oc = ttk.Frame(f_over); oc.pack(fill="both", expand=True, padx=6)
        ocl, ocr = ttk.Frame(oc), ttk.Frame(oc)
        ocl.pack(side="left", fill="both", expand=True, padx=(0, 6))
        ocr.pack(side="left", fill="both", expand=True)
        ttk.Label(ocl, text="Top apps by traffic", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.over_apps = ttk.Frame(ocl); self.over_apps.pack(fill="x")
        ttk.Label(ocl, text="Productive vs unproductive", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 0))
        self.over_prod = ttk.Frame(ocl); self.over_prod.pack(fill="x")
        ttk.Label(ocr, text="Top websites by traffic", font=("Segoe UI", 10, "bold")).pack(anchor="w")
        self.over_sites = ttk.Frame(ocr); self.over_sites.pack(fill="x")
        ttk.Label(ocr, text="Busiest devices by traffic", font=("Segoe UI", 10, "bold")).pack(anchor="w", pady=(10, 0))
        self.over_devs = ttk.Frame(ocr); self.over_devs.pack(fill="x")

        # --- Apps / Websites / By device: the full tables (same data as before, one per sub-tab, full width) ---
        self.tv_apps = UI["make_tree"](f_apps, ("group", "cat", "bytes", "mins", "devs"),
                                       ("Group", "Category", "Traffic", "Active time", "Devices"),
                                       (140, 110, 100, 95, 70), first=("App", 240), sr=True)
        self.tv_sites = UI["make_tree"](f_sites, ("app", "cat", "bytes", "visits"),
                                        ("App", "Category", "Traffic", "Visits"),
                                        (180, 120, 100, 80), first=("Website", 300), sr=True)
        self.tv_devs = UI["make_tree"](f_devs, ("dept", "bytes", "work", "personal", "score", "top"),
                                       ("Dept", "Traffic", "Productive", "Unproductive", "Productivity",
                                        "Top unproductive"), (110, 100, 100, 110, 95, 200), first=("Device / user", 200),
                                       sr=True)
        self.tv_devs.bind("<Double-1>", self._pick_dev)

        # 9.123 (Rakesh, 25 Dec 14:33: "there is no options to black list or white devices or
        # websites in network"): right-click + a visible button bar on each list for one-tap block /
        # allow. The underlying actions ('block' for devices, 'block_sites' for sites) already
        # existed on the admin side - they just weren't reachable from this view, so a user seeing
        # "V2251 - Instagram - 1.9 GB - 7h35" on this screen had to leave for Home > Block websites
        # or Devices > right-click. Now it's inline.
        self.tv_devs.bind("<Button-3>", self._dev_menu)
        self.tv_sites.bind("<Button-3>", self._site_menu)
        self.tv_apps.bind("<Button-3>", self._app_menu)
        # visible action bar: a block/unblock pair on each list, so right-click is a shortcut, not
        # the only way. Each row is created inside the corresponding sub-tab frame above.
        for (frm, lbl, blk, unblk) in (
            (f_devs, "Device",  self._block_dev,  self._unblock_dev),
            (f_sites, "Website", self._block_site, self._unblock_site),
            (f_apps, "App",     self._block_app,  self._unblock_site),  # app -> block its websites
        ):
            bar = ttk.Frame(frm); bar.pack(fill="x", padx=6, pady=(4, 6))
            ttk.Button(bar, text=f"Block selected {lbl.lower()} (internet only; LAN stays)",
                       command=blk).pack(side="left")
            ttk.Button(bar, text="Allow (unblock)", command=unblk).pack(side="left", padx=(6, 0))
            ttk.Label(bar, text="Right-click a row too", foreground="#9ca3af").pack(side="left", padx=10)

        # --- Time wasters: who spends the most ACTIVE TIME on personal/entertainment sites (online movies, reels,
        # games). These use little data so "Big downloads" misses them - but they are what one working person
        # notices in the person next to them (Rakesh, 15 Dec). Ranked worst-first by personal minutes for the
        # chosen period, with their top time-wasting site and what share of their active time it is.
        ttk.Label(f_waste, text="People by time spent on personal / entertainment sites (online movies, reels, "
                  "games) in the chosen period - worst first. This catches streaming and gaming that uses little "
                  "data. Change the period at the top.",
                  foreground="#667085", wraplength=900, justify="left").pack(anchor="w", padx=6, pady=(8, 2))
        self.tv_waste = UI["make_tree"](f_waste, ("dept", "pers", "work", "share", "top"),
                                        ("Dept", "Personal time", "Work time", "Personal share", "Top site"),
                                        (110, 120, 110, 120, 240), first=("Device / user", 220), sr=True)

        # --- Big downloads: a device pulling a lot of data in a short burst over the last 14 days (likely a movie
        # or big file). Works for phones too, whenever they are on office Wi-Fi (Rakesh, 15 Dec). We see the SIZE and
        # the top site of the burst, never the file itself - HTTPS is encrypted.
        ttk.Label(f_big, text="Devices that pulled a lot of data in a short time (last 14 days) - likely a movie or "
                  "large file. Phones count too, but only while on office Wi-Fi.",
                  foreground="#667085", wraplength=900, justify="left").pack(anchor="w", padx=6, pady=(8, 2))
        self.tv_big = UI["make_tree"](f_big, ("gb", "when", "hours", "site"),
                                      ("Size GB", "On how many days", "Active hrs", "Top site of the burst"),
                                      (90, 150, 90, 300), first=("Device / user", 220), sr=True)

        # --- Patterns: what the advisor learned ---
        self.txt = UI["text_box"](f_pat)

        for tv in (self.tv_apps, self.tv_devs, self.tv_sites, self.tv_big, self.tv_waste):
            sortable(tv)
        self.devkeys = {}
        self.rows_apps, self.rows_sites = {}, {}
        self.last = None

    def refresh(self):
        """Reads the usage history in a worker thread and fills the tab when it is ready. Opening the tab
        used to run ~15 history queries + the advisor on the UI thread, which froze the whole app for many
        seconds once every PC reported its usage (Rakesh, 14 Dec: "whenever i try to open usage tab
        application got hang"). Clicks while a read runs are merged into one more read afterwards."""
        store = self.app.usage
        if not store:
            self.var_kpi.set("Usage history is not available on this PC (the usage database could not be opened).")
            return
        req = (self.PERIODS.get(self.var_period.get(), 1), self.var_dev.get())
        if getattr(self, "_busy", False):
            self._again = req                  # one more read with the latest choice when this one ends
            return
        self._busy, self._again = True, None
        if not self.last:
            self.var_kpi.set("Loading usage...")
        else:
            self.var_kpi.set(self.var_kpi.get().split("  (updating")[0] + "  (updating...)")
        q = self.app.q
        threading.Thread(target=self._load, args=(store, q, req), daemon=True).start()

    def _load(self, store, q, req):
        """Worker thread: everything that touches the history database. Only the result goes back to Tk."""
        days, dev_text = req
        try:
            names = store.names()
            devkeys = {"All devices": None}
            for k, v in sorted(names.items(), key=lambda kv: (kv[1].get("name") or kv[0]).lower()):
                devkeys[f"{v.get('name') or k}  {v.get('ip', '')}"] = k
            dev = devkeys.get(dev_text)
            s = store.cached(("summary", days, dev, time.strftime("%Y-%m-%d")), lambda: store.summary(days, dev),
                             max_age=30)
            ins = store.cached(("insights", time.strftime("%Y-%m-%d")), store.insights, max_age=120)
            big = store.cached(("heavy", time.strftime("%Y-%m-%d")), lambda: store.heavy_downloads(days=14),
                               max_age=120)
            res = (names, devkeys, s, ins, big, None)
        except Exception as e:  # noqa: BLE001 - a bad read must never leave the tab stuck on "Loading"
            res = (None, None, None, None, None, e)
        q.put(("call", lambda: self._loaded(*res)))

    def _loaded(self, names, devkeys, s, ins, big, err):
        self._busy = False
        again, self._again = getattr(self, "_again", None), None
        if err is not None:
            self.var_kpi.set(f"Could not read the usage history: {type(err).__name__}: {err}")
        else:
            self._apply(names, devkeys, s, ins, big)
        if again:
            self.refresh()

    def _big_fill(self, names, big):
        """Fill the Big downloads table. Resolve each device MAC to its friendly name."""
        tv = self.tv_big
        for i in tv.get_children():
            tv.delete(i)
        for r in (big or []):
            dv = r.get("dev", "")
            nm = (names.get(dv) or {}).get("name") if names else None
            label = nm or dv
            gb = round((r.get("down_mb", 0) or 0) / 1024.0, 2)
            site = r.get("site", "") or r.get("app", "")
            dys = r.get("days", 1) or 1
            when = "1 day" if dys == 1 else f"{dys} days"
            tag = "block" if r.get("suggest_block") else ""
            tv.insert("", "end", values=(label, gb, when, r.get("hours", ""), site), tags=(tag,))
        try:
            tv.tag_configure("block", foreground="#c0392b")
        except Exception:  # noqa: BLE001
            pass

    def _waste_fill(self, s):
        """Fill the Time wasters table: every device ranked by personal active minutes (worst first), with the
        share of its active time that is personal and its top personal site."""
        tv = self.tv_waste
        for i in tv.get_children():
            tv.delete(i)
        devs = sorted(s.get("devices", []), key=lambda x: -(x.get("personal", 0) or 0))
        for x in devs:
            pers = x.get("personal", 0) or 0
            work = x.get("work", 0) or 0
            neut = x.get("neutral", 0) or 0
            if pers <= 0:
                continue                       # only show people with some personal time
            active = pers + work + neut
            share = round(pers * 100.0 / active) if active else 0
            tag = "hot" if share >= 50 or pers >= 120 else ""
            tv.insert("", "end", values=(x.get("name", x.get("dev", "")), x.get("dept", ""), self._m(pers),
                                         self._m(work), f"{share}%", x.get("top", "")), tags=(tag,))
        try:
            tv.tag_configure("hot", foreground="#c0392b")
        except Exception:  # noqa: BLE001
            pass

    def _apply(self, names, devkeys, s, ins, big=None):
        self._names = names
        self.devkeys = devkeys
        self.cb_dev.configure(values=list(self.devkeys))
        self.cb_for.configure(values=["Everyone"] + self.departments())
        self.last = s
        fb = self.US.fmt_bytes
        tot = sum(s["cats"].values())
        work = sum(x["work"] for x in s["devices"])
        pers = sum(x["personal"] for x in s["devices"])
        score = self.US.productivity(work, pers)
        self.var_kpi.set(f"{fb(tot)} internet traffic  |  productive {self._m(work)}, unproductive {self._m(pers)}"
                         + (f"  |  productivity {score}%" if score is not None else "")
                         + f"  |  {len(s['devices'])} device(s)  |  {s['start']} to {s['end']}")
        self.cb_dept.configure(values=["All"] + sorted({x["dept"] for x in s["devices"] if x.get("dept")}))
        self.fill()
        self._overview(s, tot, work, pers, score)
        self._waste_fill(s)
        self._big_fill(names, big)
        self._advisor(ins, tot)

    def _overview(self, s, tot, work, pers, score):
        """Overview sub-tab: headline tiles + bar charts (top apps, top websites, busiest devices, productive vs
        unproductive), rebuilt from the same summary the tables use, so the glanceable view is always in step."""
        fb = self.US.fmt_bytes
        # tiles
        for w in self.over_tiles.winfo_children():
            w.destroy()
        tiles = [("Internet traffic", fb(tot), "this period", TH.ACCENT),
                 ("Productive", self._m(work), "work apps/sites", "#1d4ed8"),
                 ("Unproductive", self._m(pers), "personal", "#c2410c"),
                 ("Productivity", ("-" if score is None else f"{score}%"), "work share",
                  ("#16a34a" if (score or 0) >= 60 else "#d97706" if (score or 0) >= 35 else "#dc2626")),
                 ("Devices", str(len(s["devices"])), "seen", TH.INK)]
        stat_tiles(self.over_tiles, tiles)
        # charts (top 8 each)
        def top(rows, keyname, n=8):
            return sorted(rows, key=lambda x: -(x.get("bytes") or 0))[:n]
        for frame, rows, labelkey, colour in (
                (self.over_apps, s["apps"], "app", "#2563eb"),
                (self.over_sites, s["sites"], None, "#7c3aed"),
                (self.over_devs, s["devices"], "name", "#0d9488")):
            for w in frame.winfo_children():
                w.destroy()
            data = []
            for x in top(rows, labelkey):
                lab = (self.US.pretty_site(x["site"]) if labelkey is None else str(x.get(labelkey) or "?"))
                data.append((lab[:22], (x.get("bytes") or 0) / 1e6, colour))
            bars(frame, data, height=170, unit="MB")
        for w in self.over_prod.winfo_children():
            w.destroy()
        bars(self.over_prod, [("Productive", work, "#1d4ed8"), ("Unproductive", pers, "#c2410c")],
             height=70, unit="min")

    def fill(self):
        """The three tables, with the Find / Category / Department filters."""
        s = self.last
        if not s:
            return
        fb = self.US.fmt_bytes
        lab = self.US.CAT_LABEL
        q = self.var_find.get().strip().lower()
        want = self.var_cat.get()
        dept = self.var_dept.get()

        def keep(x, *texts):
            if want != "All" and lab.get(x.get("cat")) != want:
                return False
            return not q or any(q in str(t).lower() for t in texts)
        for tv in (self.tv_apps, self.tv_devs, self.tv_sites):
            tv.delete(*tv.get_children())
        self.rows_apps, self.rows_sites = {}, {}
        for x in s["apps"]:
            if not keep(x, x["app"], x.get("group", "")):
                continue
            iid = self.tv_apps.insert("", "end", text=x["app"], values=(x.get("group", ""), lab[x["cat"]], fb(x["bytes"]),
                                                                         self._m(x["minutes"]), x["devices"]),
                                      tags=(x["cat"],))
            self.rows_apps[iid] = x
        for x in s["devices"]:
            if dept != "All" and x.get("dept") != dept or q and not any(
                    q in str(t).lower() for t in (x["name"], x["dept"], x["top"], x["dev"])):
                continue
            self.tv_devs.insert("", "end", text=x["name"], iid="dev:" + x["dev"],
                                values=(x["dept"], fb(x["bytes"]), self._m(x["work"]), self._m(x["personal"]),
                                        "-" if x["score"] is None else f"{x['score']}%", x["top"]))
        for x in s["sites"]:
            site = self.US.pretty_site(x["site"])
            if not keep(x, site, x["site"], x["app"]):
                continue
            iid = self.tv_sites.insert("", "end", text=site, values=(x["app"], lab[x["cat"]], fb(x["bytes"]),
                                                                           x["visits"] or ""), tags=(x["cat"],))
            self.rows_sites[iid] = x
        for tv in (self.tv_apps, self.tv_sites):
            tv.tag_configure("personal", foreground="#c2410c")
            tv.tag_configure("work", foreground="#1d4ed8")

    def exact_names(self):
        messagebox.showinfo(
            APP, "Google, Meta and Akamai run hundreds of services on the same servers, so the traffic alone cannot "
                 "say Sheets or Search. The exact name comes from each device's DNS question.\n\n"
                 "Chrome / Edge 'secure DNS' sends those questions straight to Google or Cloudflare, so the router never "
                 "sees them. Network guard > 'All DNS through the router' sends every DNS question through the router "
                 "and blocks that bypass (browsers switch back to normal DNS by themselves). After that, usage shows "
                 "docs.google.com, mail.google.com, youtube.com ... per user.\n\nThe Network guard opens now.")
        self.app.show_tab("tools")
        self.app.tools.show("guard")
        try:
            for k, v in self.app.tools.g.items():
                if k in ("dns", "dhcp", "torrent", "random"):
                    v.set(k == "dns")
        except Exception:
            pass

    def _advisor(self, insights, tot):
        t = self.txt
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", "What the advisor learned\n", "h")
        for i in insights or []:
            t.insert("end", f"\n{i['title']}\n", "warn" if i["sev"] == "warning" else "h")
            t.insert("end", i["text"] + "\n")
            if i["action"]:
                t.insert("end", "What to do: " + i["action"] + "\n", "ok")
        if not tot:
            t.insert("end", "\nNo traffic recorded for this period yet. Usage needs: 1) NetFlow from the router (Setup > "
                            "Copy router commands, or Apply router settings now), 2) the Live monitor running. Website "
                            "names: router login in Setup (reads the router's DNS cache) or the website firewall.\n",
                     "warn")
        t.configure(state="disabled")

    @staticmethod
    def _m(minutes):
        m = int(minutes or 0)
        return f"{m} min" if m < 60 else f"{m // 60} h {m % 60:02d}"

    def _pick_dev(self, _=None):
        sel = self.tv_devs.selection()
        if sel and sel[0].startswith("dev:"):
            key = sel[0][4:]
            self.var_dev.set(next((k for k, v in self.devkeys.items() if v == key), "All devices"))
            self.refresh()

    # ---- 9.123 inline block / allow (Rakesh, 25 Dec 14:33) ---------------------------------
    def _selected_dev_key(self):
        """Returns the device-name key (as used in devkeys) for the current selection on tv_devs."""
        sel = self.tv_devs.selection()
        if not sel or not sel[0].startswith("dev:"):
            return None
        key = sel[0][4:]
        return next((k for k, v in self.devkeys.items() if v == key), None)

    def _dev_from_name(self, name):
        """Match a Usage-tab device label back to a core device dict (for its mac/ip)."""
        if not name:
            return None
        n = name.lower()
        for d in (self.app.devices or []):
            if (d.get("name") or "").lower() == n or (d.get("ip") or "") == name:
                return d
        return None

    def _block_dev(self):
        name = self._selected_dev_key()
        d = self._dev_from_name(name)
        if not d:
            messagebox.showinfo(APP, "Select a device row first.")
            return
        if not messagebox.askyesno(APP, f"Block internet for {d.get('name') or d.get('ip')}?\n\n"
                                        "The LAN stays - this only cuts its internet access.\n"
                                        "Use 'Allow' later to restore."):
            return
        try:
            self.app._remote_cmd("block", {"mac": d.get("mac"), "ip": d.get("ip"), "on": True})
            messagebox.showinfo(APP, "Blocked. The device keeps the LAN but loses the internet.")
        except Exception as e:
            messagebox.showerror(APP, f"Block failed: {e}")

    def _unblock_dev(self):
        name = self._selected_dev_key()
        d = self._dev_from_name(name)
        if not d:
            messagebox.showinfo(APP, "Select a device row first.")
            return
        try:
            self.app._remote_cmd("block", {"mac": d.get("mac"), "ip": d.get("ip"), "on": False})
            messagebox.showinfo(APP, "Unblocked - internet restored.")
        except Exception as e:
            messagebox.showerror(APP, f"Unblock failed: {e}")

    def _selected_site_text(self):
        sel = self.tv_sites.selection()
        if not sel:
            return None
        # tv_sites first column is the website (label); the tv row text carries it
        try:
            return str(self.tv_sites.item(sel[0], "text") or "")
        except Exception:
            return None

    def _block_site(self):
        site = self._selected_site_text()
        if not site:
            messagebox.showinfo(APP, "Select a website row first.")
            return
        if not messagebox.askyesno(APP, f"Block '{site}' for the whole network?\n\n"
                                        "Everyone on this Wi-Fi/LAN loses access to it until you 'Allow'."):
            return
        try:
            self.app._remote_cmd("block_sites", {"sites": site, "groups": []})
            messagebox.showinfo(APP, f"Blocked {site} on the router.")
        except Exception as e:
            messagebox.showerror(APP, f"Block failed: {e}")

    def _unblock_site(self):
        # Unblock-one isn't exposed per-site; the admin action 'unblock_sites' clears the ND list.
        # Offer that with a clear warning so a one-site mistake doesn't wipe the whole plan.
        if not messagebox.askyesno(APP, "Unblock ALL websites the ND list currently blocks?\n\n"
                                        "(Per-site unblock isn't supported yet - this clears the whole list; "
                                        "re-add the ones you still want blocked from the Block websites page.)"):
            return
        try:
            self.app._remote_cmd("unblock_sites", {})
            messagebox.showinfo(APP, "All ND-blocked websites unblocked.")
        except Exception as e:
            messagebox.showerror(APP, f"Unblock failed: {e}")

    def _block_app(self):
        sel = self.tv_apps.selection()
        if not sel:
            messagebox.showinfo(APP, "Select an app row first.")
            return
        try:
            app_name = str(self.tv_apps.item(sel[0], "text") or "")
        except Exception:
            app_name = ""
        if not app_name:
            return
        # Treat the app name as a site-family keyword - block_sites' groups pick up well-known ones
        # (social/video/chat/shopping) or a bare domain. Guide the user if the app name doesn't match.
        known = {"instagram": "instagram.com", "facebook": "facebook.com", "youtube": "youtube.com",
                 "whatsapp": "whatsapp.com", "tiktok": "tiktok.com", "snapchat": "snapchat.com",
                 "twitter": "twitter.com x.com", "reddit": "reddit.com", "netflix": "netflix.com",
                 "hotstar": "hotstar.com", "amazon": "amazon.in amazon.com",
                 "flipkart": "flipkart.com", "myntra": "myntra.com"}
        sites = known.get(app_name.lower().strip(), app_name.lower().strip() + ".com")
        if not messagebox.askyesno(APP, f"Block '{app_name}' network-wide?\n\nWill block: {sites}\n\n"
                                        "Everyone on this Wi-Fi/LAN loses access until you 'Allow'."):
            return
        try:
            self.app._remote_cmd("block_sites", {"sites": sites, "groups": []})
            messagebox.showinfo(APP, f"Blocked {app_name} ({sites}) on the router.")
        except Exception as e:
            messagebox.showerror(APP, f"Block failed: {e}")

    def _dev_menu(self, e):
        try:
            iid = self.tv_devs.identify_row(e.y)
            if iid: self.tv_devs.selection_set(iid)
            m = tk.Menu(self.tv_devs, tearoff=0)
            m.add_command(label="Block internet for this device", command=self._block_dev)
            m.add_command(label="Allow (unblock)", command=self._unblock_dev)
            m.tk_popup(e.x_root, e.y_root)
        except Exception: pass

    def _site_menu(self, e):
        try:
            iid = self.tv_sites.identify_row(e.y)
            if iid: self.tv_sites.selection_set(iid)
            m = tk.Menu(self.tv_sites, tearoff=0)
            m.add_command(label="Block this website (whole network)", command=self._block_site)
            m.add_command(label="Allow (clear ND block list)", command=self._unblock_site)
            m.tk_popup(e.x_root, e.y_root)
        except Exception: pass

    def _app_menu(self, e):
        try:
            iid = self.tv_apps.identify_row(e.y)
            if iid: self.tv_apps.selection_set(iid)
            m = tk.Menu(self.tv_apps, tearoff=0)
            m.add_command(label="Block this app (block its known websites)", command=self._block_app)
            m.add_command(label="Allow (clear ND block list)", command=self._unblock_site)
            m.tk_popup(e.x_root, e.y_root)
        except Exception: pass

    def departments(self):
        depts = {t.get("dept") for t in T.tags_of(self.app.db).values() if t.get("dept")}
        # the device names the last background read brought (no history query on the UI thread)
        depts |= {v.get("dept") for v in (getattr(self, "_names", None) or {}).values() if v.get("dept")}
        return sorted(depts)

    def dept_choice(self):
        v = self.var_for.get()
        return "" if v in ("", "Everyone") else v

    def set_cat(self, cat):
        sa = [self.rows_apps[i] for i in self.tv_apps.selection() if i in self.rows_apps]
        ss = [self.rows_sites[i] for i in self.tv_sites.selection() if i in self.rows_sites]
        if not sa and not ss:
            messagebox.showinfo(APP, "Select an app or a website in the lists first.")
            return
        dept = self.dept_choice()
        store, q = self.app.usage, self.app.q
        self.var_kpi.set("Saving the choice and applying it to the history...")

        def work():  # rewrites the stored history too: off the UI thread, like the reads
            try:
                for x in sa:
                    store.set_category("app", x["app"], cat, dept)
                for x in ss:  # a website's choice is for everyone; per department, choose its app
                    store.set_category("site", x["site"], cat)
            except Exception:  # noqa: BLE001 - the refresh below shows what was saved
                pass
            q.put(("call", self.refresh))
        threading.Thread(target=work, daemon=True).start()

    def dashboard(self):
        if not self.app.usage:
            return
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        path = os.path.join(core.REPORT_DIR, "usage-dashboard.html")
        with open(path, "w", encoding="utf-8") as f:
            f.write(self.US.dashboard_html(self.app.usage, 30))
        try:
            import webbrowser
            webbrowser.open("file:///" + path.replace("\\", "/"))
        except Exception:
            pass
        self.app.var_status.set(f"Dashboard saved: {path}")

    def month_report(self):
        """A day-by-day internet report for the current month: how much each day and on which devices/apps/
        sites/categories. Opens in the browser and is saved so it can be shared."""
        if not self.app.usage:
            return
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        path = os.path.join(core.REPORT_DIR, time.strftime("usage-month-%Y-%m.html"))
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.US.month_report_html(self.app.usage))
        except Exception as e:
            messagebox.showerror(APP, f"Could not build the monthly report: {e}")
            return
        try:
            import webbrowser
            webbrowser.open("file:///" + path.replace("\\", "/"))
        except Exception:
            pass
        self.app.var_status.set(f"Monthly report saved: {path}")

    def export(self):
        if not self.last:
            self.refresh()
            messagebox.showinfo(APP, "The usage history is still loading - try Export again in a moment.")
            return
        s = self.last
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR, initialfile=time.strftime("usage-%Y%m%d.csv"),
                                         defaultextension=".csv", filetypes=[("Excel CSV", "*.csv")])
        if not p or not s:
            return
        import csv
        lab = self.US.CAT_LABEL
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow([f"Usage {s['start']} to {s['end']}"])
            w.writerow([])
            w.writerow(["Device / user", "Department", "IP", "Traffic MB", "Productive min", "Neutral min",
                        "Unproductive min", "Productivity %", "Top unproductive app"])
            for x in s["devices"]:
                w.writerow([x["name"], x["dept"], x["ip"], round(x["bytes"] / 1048576, 1), x["work"], x["neutral"],
                            x["personal"], "" if x["score"] is None else x["score"], x["top"]])
            w.writerow([])
            w.writerow(["App", "Category", "Traffic MB", "Active min", "Devices"])
            for x in s["apps"]:
                w.writerow([x["app"], lab[x["cat"]], round(x["bytes"] / 1048576, 1), x["minutes"], x["devices"]])
            w.writerow([])
            w.writerow(["Website", "App", "Category", "Traffic MB", "Visits"])
            for x in s["sites"]:
                w.writerow([x["site"], x["app"], lab[x["cat"]], round(x["bytes"] / 1048576, 1), x["visits"]])
        self.app.var_status.set(f"Usage saved: {p}")


class AppListDialog(tk.Toplevel):
    """Every app Network Doctor knows, the websites that belong to it, and its category (per department too)."""

    def __init__(self, tab):
        super().__init__(tab.app)
        self.tab, self.store = tab, tab.app.usage
        self.US = tab.US
        self.title("App list - which websites belong to which app")
        self.geometry("1150x640")
        top = ttk.Frame(self, padding=8)
        top.pack(fill="x")
        ttk.Label(top, text="Search:").pack(side="left")
        self.var_q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.var_q, width=24)
        e.pack(side="left", padx=4)
        e.bind("<KeyRelease>", lambda ev: self.fill())
        ttk.Label(top, text="   Selected app is:").pack(side="left")
        for c in (self.US.WORK, self.US.NEUTRAL, self.US.PERSONAL):
            ttk.Button(top, text=self.US.CAT_LABEL[c], command=lambda c=c: self.set(c)).pack(side="left", padx=2)
        ttk.Button(top, text="Built-in", command=lambda: self.set(None)).pack(side="left", padx=2)
        ttk.Button(top, text="Trusted (ignore usage spikes)",
                   command=lambda: self.set_trust(True)).pack(side="left", padx=(12, 2))
        ttk.Button(top, text="Not trusted", command=lambda: self.set_trust(False)).pack(side="left", padx=2)
        ttk.Label(top, text=" for").pack(side="left")
        self.var_for = tk.StringVar(value=tab.var_for.get() or "Everyone")
        ttk.Combobox(top, textvariable=self.var_for, state="readonly", width=18,
                     values=["Everyone"] + tab.departments()).pack(side="left", padx=4)
        ttk.Button(top, text="Export (Excel CSV)", command=self.export).pack(side="right")
        ttk.Label(self, text="An app is recognised by the end of the website name it uses (m.facebook.com ends in "
                             "facebook.com). Facebook, Instagram, WhatsApp and Messenger are separate apps even though "
                             "they run on the same company's servers. 'For' a department: e.g. WhatsApp Productive for "
                             "Sales, Neutral for everyone else.", wraplength=1100, foreground="#667085",
                  padding=(8, 0)).pack(anchor="w")
        fr = ttk.Frame(self, padding=8)
        fr.pack(fill="both", expand=True)
        self.tv = UI["make_tree"](fr, ("group", "cat", "builtin", "trusted", "depts", "domains"),
                                  ("Group", "Category now", "Built-in", "Trusted", "Per department",
                                   "Websites (endings)"),
                                  (150, 105, 95, 70, 190, 560), first=("App", 210), search=True)
        self.fill()

    def fill(self):
        q = self.var_q.get().strip().lower()
        lab = self.US.CAT_LABEL
        tv = self.tv
        tv.delete(*tv.get_children())
        self.rows = {}
        for x in sorted(self.store.app_list(), key=lambda r: (r["group"], r["app"].lower())):
            if q and q not in (x["app"] + " " + x["group"] + " " + " ".join(x["domains"])).lower():
                continue
            now = x["chosen"] or x["builtin"]
            iid = tv.insert("", "end", text=x["app"], tags=(now,),
                            values=(x["group"], lab[now] + (" *" if x["chosen"] else ""), lab[x["builtin"]],
                                    "Yes" if self.store.is_trusted(x["app"]) else "",
                                    ", ".join(f"{d}: {lab[c]}" for d, c in sorted(x["depts"].items())),
                                    ", ".join(x["domains"])))
            self.rows[iid] = x
        tv.tag_configure("personal", foreground="#c2410c")
        tv.tag_configure("work", foreground="#1d4ed8")

    def set(self, cat):
        sel = [self.rows[i] for i in self.tv.selection() if i in self.rows]
        if not sel:
            messagebox.showinfo(APP, "Select one or more apps (Ctrl / Shift + click).", parent=self)
            return
        v = self.var_for.get()
        dept = "" if v in ("", "Everyone") else v
        for x in sel:
            self.store.set_category("app", x["app"], cat, dept)
        self.fill()
        self.tab.refresh()

    def set_trust(self, trusted):
        sel = [self.rows[i] for i in self.tv.selection() if i in self.rows]
        if not sel:
            messagebox.showinfo(APP, "Select one or more apps (Ctrl / Shift + click).", parent=self)
            return
        for x in sel:
            self.store.set_trusted(x["app"], trusted)
        self.fill()

    def export(self):
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        p = filedialog.asksaveasfilename(parent=self, initialdir=core.REPORT_DIR, initialfile="app-list.csv",
                                         defaultextension=".csv", filetypes=[("Excel CSV", "*.csv")])
        if not p:
            return
        import csv
        lab = self.US.CAT_LABEL
        with open(p, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.writer(f)
            w.writerow(["App", "Group", "Category now", "Built-in", "Trusted", "Per department",
                        "Websites (endings)"])
            for x in sorted(self.store.app_list(), key=lambda r: (r["group"], r["app"].lower())):
                w.writerow([x["app"], x["group"], lab[x["chosen"] or x["builtin"]], lab[x["builtin"]],
                            "Yes" if self.store.is_trusted(x["app"]) else "",
                            "; ".join(f"{d}: {lab[c]}" for d, c in sorted(x["depts"].items())),
                            " ".join(x["domains"])])
        self.tab.app.var_status.set(f"App list saved: {p}")


# ==========================================================================
# slow website for one person: measure every link, name the cause, fix it
# ==========================================================================
class SlowTab:
    def __init__(self, app, parent):
        import nd_slow as S
        self.S, self.app = S, app
        self.stop = None
        self.result = None
        intro = ("Someone says a website is slow (Google Sheets, Gmail, a portal)? Choose that person's device, the "
                 "website, and press Find the cause. Network Doctor tests every link - their Wi-Fi / cable, the office "
                 "network, the router, the internet line, DNS, the website itself, whether the line is full and who "
                 "fills it - and tells you the cause and the fix (about 1 minute).")
        ttk.Label(parent, text=intro, wraplength=1250, foreground="#344054", padding=(0, 6)).pack(anchor="w")
        r1 = ttk.Frame(parent)
        r1.pack(fill="x", pady=2)
        ttk.Label(r1, text="User / device:").pack(side="left")
        self.var_dev = tk.StringVar()
        self.cb_dev = ttk.Combobox(r1, textvariable=self.var_dev, width=44)
        self.cb_dev.pack(side="left", padx=4)
        self.devmap = {}
        Suggest(self.cb_dev, lambda: list(self.devmap) or self._all_names())
        ttk.Label(r1, text="  Website:").pack(side="left")
        self.var_url = tk.StringVar(value=S.COMMON_SITES[0][1])
        ttk.Entry(r1, textvariable=self.var_url, width=42).pack(side="left", padx=4)
        ttk.Label(r1, text="  Internet plan:").pack(side="left")
        self.var_mbps = tk.StringVar(value=str(app._settings().get("line_mbps") or 100))
        ttk.Entry(r1, textvariable=self.var_mbps, width=6).pack(side="left", padx=2)
        ttk.Label(r1, text="Mbps").pack(side="left")
        r2 = ttk.Frame(parent)
        r2.pack(fill="x", pady=2)
        ttk.Label(r2, text="Quick:").pack(side="left")
        for label, url in S.COMMON_SITES:
            ttk.Button(r2, text=label, command=lambda u=url: self.var_url.set(u)).pack(side="left", padx=2)
        self.var_load = tk.BooleanVar(value=False)
        ttk.Checkbutton(r2, text="Also test delay while the line is busy (uses the internet for 10 s)",
                        variable=self.var_load).pack(side="left", padx=10)
        r3 = ttk.Frame(parent)
        r3.pack(fill="x", pady=(4, 2))
        self.btn = ttk.Button(r3, text="Find the cause", style="Big.TButton", command=self.start)
        self.btn.pack(side="left")
        ttk.Button(r3, text="Stop", command=lambda: self.stop and self.stop.set()).pack(side="left", padx=6)
        self.btn_watch = ttk.Button(r3, text="Watch for drops", command=self.toggle_watch)
        self.btn_watch.pack(side="left", padx=6)
        # Whole-LAN layer-2 health: why a full 100 Mbps line still feels like 10 (storm / loop / 10-100 port).
        self.btn_lan = ttk.Button(r3, text="Check the whole LAN", command=self.lan_check)
        self.btn_lan.pack(side="left", padx=6)
        self._watch_on = False
        self._watch_events = []
        self.var_prog = tk.StringVar(value="")
        ttk.Label(r3, textvariable=self.var_prog, foreground="#5b21b6").pack(side="left", padx=8)
        self.btn_fix = ttk.Button(r3, text="Fix this on the router", command=self.fix, state="disabled")
        self.btn_fix.pack(side="right")
        # one click for the gentler fix (loop-protect / storm-control) that fixes a loop/flood WITHOUT disabling a port
        self.btn_fix_alt = ttk.Button(r3, text="Turn on loop/storm protection", command=self.fix_alt, state="disabled")
        self.btn_fix_alt.pack(side="right", padx=6)
        ttk.Button(r3, text="Copy report", command=self.copy).pack(side="right", padx=6)
        # The "run this on the user's PC" command is a single line - a copy button removes any guesswork about
        # what to paste and in what order (Rakesh, 26 Nov: the command in the box wasn't selectable).
        self.btn_copy_cmd = ttk.Button(r3, text="Copy PC command", command=self.copy_cmd, state="disabled")
        self.btn_copy_cmd.pack(side="right", padx=6)
        pw = ttk.PanedWindow(parent, orient="horizontal")
        pw.pack(fill="both", expand=True, pady=(6, 0))
        a, b = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(a, weight=2)
        pw.add(b, weight=3)
        self.tv = UI["make_tree"](a, ("conf",), ("Likely?",), (80,), first=("Cause (most likely first)", 380))
        self.tv.bind("<<TreeviewSelect>>", lambda e: self.show())
        for sev, col in (("critical", "#b42318"), ("warning", "#b54708"), ("ok", "#1f7a3d"), ("info", "#667085")):
            self.tv.tag_configure(sev, foreground=col)
        self.txt = UI["text_box"](b)
        self.items = {}
        self.findings = []

    def refresh(self):
        devs = sorted([d for d in self.app.devices if d.get("online")],
                      key=lambda d: ((d.get("name") or "~").lower(), core.ip_key(d.get("ip", ""))))
        self.devmap = {f"{d.get('name') or '-'}  {d.get('ip', '')}  {d.get('mac') or ''}".strip(): d for d in devs}
        self.cb_dev.configure(values=list(self.devmap))

    def _all_names(self):
        self.refresh()
        return list(self.devmap)

    def _device(self):
        v = self.var_dev.get().strip()
        if v in getattr(self, "devmap", {}):
            return self.devmap[v]
        low = v.lower()
        for d in self.app.devices:  # typed: an IP, a MAC or part of a name
            if v and (d.get("ip") == v or low in (d.get("name") or "").lower() or low == (d.get("mac") or "").lower()):
                return d
        hits = [d for k, d in self.devmap.items() if all(w in k.lower() for w in low.split())]
        return hits[0] if len(hits) == 1 else None

    def toggle_watch(self):
        """Start/stop a continuous watch that catches INTERMITTENT drops a one-shot test misses: it checks the
        site every 20 s in the background and logs each failure with its cause (Rakesh, 23 Nov - Google Sheets
        drops many times a day at random moments)."""
        if self._watch_on:
            self._watch_on = False
            self.btn_watch.config(text="Watch for drops")
            self._show_watch_summary(final=True)
            return
        url = self.S.norm_url(self.var_url.get())
        if not url:
            messagebox.showinfo(APP, "Type the website first, for example docs.google.com")
            return
        self._watch_url = url
        self._watch_events = []
        self._watch_checks = 0
        self._watch_on = True
        self.btn_watch.config(text="Stop watching")
        self.var_prog.set("Watching %s for drops... leave this running." % url)
        self._watch_tick()

    def _watch_tick(self):
        if not self._watch_on:
            return
        import threading as _th

        def probe():
            try:
                r = self.S.watch_probe(self._watch_url)
            except Exception as e:  # noqa: BLE001
                r = {"ok": False, "cause": "connect", "detail": str(e)}
            self.app.q.put(("call", lambda: self._watch_result(r)))
        _th.Thread(target=probe, daemon=True).start()

    def _watch_result(self, r):
        if not self._watch_on:
            return
        import time as _t
        self._watch_checks += 1
        if not r.get("ok") or r.get("cause") == "slow":
            self._watch_events.append({"ts": int(_t.time()), "cause": r.get("cause", "?"),
                                       "detail": r.get("detail", "")})
        self._show_watch_summary()
        self.app.after(20000, self._watch_tick)      # next check in 20 s

    def _show_watch_summary(self, final=False):
        import datetime as _dt
        s = self.S.summarize_watch(self._watch_events, day=_dt.date.today().isoformat())
        lines = ["WATCH on %s" % self._watch_url,
                 "Checks: %d    Drops today: %d" % (self._watch_checks, s["total"])]
        if s["total"]:
            by = ", ".join("%s x%d" % (c, n) for c, n in sorted(s["by_cause"].items(), key=lambda x: -x[1]))
            hrs = ", ".join("%s(%d)" % (h, n) for h, n in sorted(s["by_hour"].items()))
            lines += ["By cause: " + by, "By hour: " + hrs, "", "Most likely fix:", s["likely_fix"]]
            lines.append("")
            lines.append("Recent drops:")
            for e in self._watch_events[-10:]:
                when = _dt.datetime.fromtimestamp(e["ts"]).strftime("%H:%M:%S")
                lines.append("  %s  %s - %s" % (when, e["cause"], e["detail"][:70]))
        else:
            lines.append("No drops seen yet - keep it running; it logs each one the moment it happens.")
        self.txt.config(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", "\n".join(lines))
        self.txt.config(state="disabled")
        self.var_prog.set(("Watching... " if not final else "Watch stopped. ") +
                          "%d drop(s) logged today." % s["total"])

    def start(self):
        url = self.S.norm_url(self.var_url.get())
        if not url:
            messagebox.showinfo(APP, "Type the website, for example docs.google.com")
            return
        dev = self._device()
        if self.var_dev.get().strip() and not dev:
            messagebox.showinfo(APP, "That device is not in the last scan. Choose it from the list (Scan first), or "
                                     "leave it empty to test only the office network and the website.")
            return
        try:
            mbps = float(self.var_mbps.get()) if self.var_mbps.get().strip() else None
        except ValueError:
            mbps = None
        st = self.app._settings()
        if mbps:
            st["line_mbps"] = mbps
            self.app._save_settings()
        self.stop = threading.Event()
        self.btn.configure(state="disabled")
        self.btn_fix.configure(state="disabled")
        self.tv.delete(*self.tv.get_children())
        self.txt.configure(state="normal")
        self.txt.delete("1.0", "end")
        self.txt.configure(state="disabled")
        ctx = {"gw": self.app.gw, "lip": self.app.lip, "mon": self.app.mon, "usage": self.app.usage,
               "db": self.app.db, "raw": self.app.raw, "issues": list(self.app.issues),
               "devices": list(self.app.devices), "router": self.app.router_client(ask=False), "line_mbps": mbps}
        loaded = self.var_load.get()
        q = self.app.q

        def prog(pct, text):
            q.put(("call", lambda: self.var_prog.set(f"{pct}%  {text}")))

        def work():
            try:
                m = self.S.measure(url, dev, ctx, prog, self.stop, loaded)
                m["gw"] = self.app.gw
                f = self.S.judge(m)
            except Exception as e:
                m, f = {"url": url}, [{"sev": "critical", "title": f"The check failed: {type(e).__name__}: {e}",
                                       "conf": "", "evidence": [], "fixes": [], "action": None, "score": 0}]
            q.put(("call", lambda: self.done(m, f, mbps)))
        threading.Thread(target=work, daemon=True).start()

    def done(self, m, findings, mbps):
        self.btn.configure(state="normal")
        self.btn_copy_cmd.configure(state="normal" if m.get("url") else "disabled")
        self.result, self.findings, self.mbps = m, findings, mbps
        self.var_prog.set(f"Finished {time.strftime('%H:%M:%S')} - {len(findings)} finding(s)")
        self.tv.delete(*self.tv.get_children())
        self.items = {}
        for f in findings:
            iid = self.tv.insert("", "end", text=f["title"], values=(f["conf"],), tags=(f["sev"],))
            self.items[iid] = f
        kids = self.tv.get_children()
        if kids:
            self.tv.selection_set(kids[0])
        self.show()
        dev = m.get("device") or {}
        self.app._health_log("Slow website", "info", f"{m.get('host')} for {dev.get('name') or 'office'}: "
                                                     + (findings[0]["title"] if findings else "no finding"))

    def show(self):
        sel = self.tv.selection()
        f = self.items.get(sel[0]) if sel else None
        t = self.txt
        t.configure(state="normal")
        t.delete("1.0", "end")
        if f:
            t.insert("end", f["title"] + "\n", "h")
            if f.get("conf"):
                t.insert("end", f"How likely: {f['conf']}\n\n")
            if f["evidence"]:
                t.insert("end", "What was measured\n", "h")
                for e in f["evidence"]:
                    t.insert("end", f"  - {e}\n")
            if f["fixes"]:
                t.insert("end", "\nHow to fix it\n", "h")
                for x in f["fixes"]:
                    t.insert("end", f"  -> {x}\n", "ok")
            a = f.get("action") or ""
            if a.startswith("lan:"):
                scr = self._lan_fix_script(a[4:])
            elif a and not a.startswith("open:"):
                scr = self.S.fix_script(a, self.mbps, self._lan(), mtu=(self.result or {}).get("mtu"))
            else:
                scr = ""
            if scr:
                t.insert("end", "\nRouter commands for this fix (or press 'Fix this on the router'):\n", "h")
                t.insert("end", scr)
                if a.startswith("limit:"):
                    t.insert("end", "(If the limit seems ignored: Commands > Turn off FastTrack.)\n")
        m = self.result or {}
        if m:
            t.insert("end", "\nAll measurements\n", "h")
            for line in self._numbers(m):
                t.insert("end", f"  {line}\n")
            where = "Command Prompt" if core.IS_WIN else "Terminal"
            t.insert("end", f"\nCompare on the user's own PC - ONE command, open {where} and paste this single "
                            "line (press 'Copy PC command'):\n", "h")
            t.insert("end", self.S.compare_command(m.get("url", "")) + "\n")
        t.configure(state="disabled")
        a = (f or {}).get("action") or ""
        # for a loop/flood, make the primary button say "Block the port" so it's obvious what one click does
        if a == "lan:block_port" and (f or {}).get("lan_port"):
            fix_text = "Block the looping port (%s)" % (f or {}).get("lan_port")
        elif a.startswith("open:"):
            fix_text = "Open the right tool"
        else:
            fix_text = "Fix this on the router"
        self.btn_fix.configure(state="normal" if a else "disabled", text=fix_text)
        # the gentler alternate (loop-protect / storm-control) is enabled only when the finding offers one
        try:
            self.btn_fix_alt.configure(state="normal" if (f or {}).get("lan_alt") else "disabled")
        except Exception:  # noqa: BLE001
            pass

    def lan_check(self):
        """Read the router's layer-2 health (broadcast storms, switching loops, slow/half-duplex ports, proxy-ARP).
        This is the real answer to 'speedtest is full but everything is slow' - those faults add delay, not a cap."""
        c = self.app.router_client(ask=True)
        if not c:
            messagebox.showinfo(APP, "Save the router login first (Setup > Router), then try again.", parent=self.app)
            return
        self.btn_lan.configure(state="disabled")
        self.btn.configure(state="disabled")
        self.btn_fix.configure(state="disabled")
        self.var_prog.set("Reading the router's LAN health (about 3 seconds)...")
        self.tv.delete(*self.tv.get_children())
        q = self.app.q

        def work():
            try:
                import nd_lanhealth as LH
                fs = LH.diagnose(c)
            except Exception as e:  # noqa: BLE001
                fs = [{"sev": "critical", "title": f"LAN check failed: {type(e).__name__}: {e}",
                       "evidence": [], "fixes": [], "action": None}]
            # normalise to the same shape done() expects, and namespace the action so fix() routes to the LAN fixer
            norm = []
            for f in fs:
                a = f.get("action")
                norm.append({"sev": f.get("sev", "info"), "title": f.get("title", ""), "conf": "",
                             "evidence": f.get("evidence", []), "fixes": f.get("fixes", []),
                             "action": ("lan:" + a) if a else None, "score": 0,
                             # kept so the one-click "Fix now" can apply it LIVE on the router (Rakesh, 17 Dec)
                             "lan_action": a, "lan_port": f.get("port", ""), "lan_mac": f.get("mac", ""),
                             "lan_alt": f.get("alt_action", "")})
            q.put(("call", lambda: self._lan_done(norm)))
        threading.Thread(target=work, daemon=True).start()

    def _lan_done(self, findings):
        self.btn_lan.configure(state="normal")
        self.btn.configure(state="normal")
        self.result, self.findings, self.mbps = {"lan": True}, findings, \
            float(self.app._settings().get("line_mbps") or 100)
        self.var_prog.set(f"LAN check finished {time.strftime('%H:%M:%S')} - {len(findings)} finding(s)")
        self.tv.delete(*self.tv.get_children())
        self.items = {}
        for f in findings:
            iid = self.tv.insert("", "end", text=f["title"], values=(f["conf"],), tags=(f["sev"],))
            self.items[iid] = f
        kids = self.tv.get_children()
        if kids:
            self.tv.selection_set(kids[0])
        self.show()
        self.app._health_log("LAN health", "info", findings[0]["title"] if findings else "no finding")

    def _lan_fix_script(self, action):
        import nd_lanhealth as LH
        return LH.fix_script(action, lan=self._lan_iface(), ports=self._bridge_ports())

    def _lan_apply_live(self, action, port=""):
        """Apply a LAN fix LIVE on the router over the API in one click (Rakesh, 17 Dec). Returns (ok, message)."""
        import nd_lanhealth as LH
        c = self.app.router_client(ask=True)
        if not c:
            return False, "Need the router login first (Setup > router login) to apply this automatically."
        try:
            return LH.apply_fix(c, action, port=port, bridge=self._lan_iface())
        except Exception as e:  # noqa: BLE001
            return False, "Could not apply on the router: %s" % e

    def fix_alt(self):
        """The alternate, non-disruptive fix for the selected loop/storm finding: turn on loop protection / storm
        control / IGMP snooping on the router, so nothing gets disabled (Rakesh, 17 Dec one-click)."""
        sel = self.tv.selection()
        f = self.items.get(sel[0]) if sel else None
        alt = (f or {}).get("lan_alt", "")
        if not alt:
            messagebox.showinfo(APP, "No alternate fix for this item - use 'Fix this on the router'.", parent=self.app)
            return
        ok, msg = self._lan_apply_live(alt)
        messagebox.showinfo(APP, msg, parent=self.app)
        self.app._health_log("LAN fix", "info", msg)

    def _lan_iface(self):
        try:
            c = self.app.router_client(ask=False)
            if c:
                with c:
                    bp = c.cmd("/interface/bridge/port/print")
                    if bp:
                        return bp[0].get("bridge", "bridge")
        except Exception:  # noqa: BLE001
            pass
        return "bridge"

    def _bridge_ports(self):
        try:
            c = self.app.router_client(ask=False)
            if c:
                with c:
                    return [p.get("interface", "") for p in c.cmd("/interface/bridge/port/print")]
        except Exception:  # noqa: BLE001
            pass
        return []

    def _lan(self):
        try:
            import ipaddress
            return str(ipaddress.ip_network(self.app.net, strict=False))
        except Exception:
            return ""

    def _numbers(self, m):
        out = []
        for key, label in (("dev_ping", "user's device"), ("gw_ping", "router"), ("inet_ping", "internet 1.1.1.1")):
            p = m.get(key)
            if p:
                out.append(f"ping {label}: " + (f"loss {p['loss']:.0f}%, avg {p['avg']:.0f} ms, max {p['max']:.0f} ms, "
                                                f"jitter {p['jitter']:.0f} ms" if p.get("recv") else "no answer"))
        for d in m.get("dns") or []:
            out.append(f"DNS {d.get('label')} {d.get('server')}: " + (d["error"] if d.get("error") else
                                                                      f"{d.get('ms', 0):.0f} ms (repeat "
                                                                      f"{d.get('cached_ms') or 0:.0f} ms)"))
        for x in m.get("site_summary") or []:
            out.append(x)
        if m.get("mtu"):
            out.append(f"largest packet (MTU): {m['mtu']}")
        ln = m.get("line") or {}
        if ln.get("have_flows"):
            out.append(f"line now: {ln['down_bps'] / 1e6:.1f} Mbps in use" +
                       (f" of {ln['capacity_mbps']:.0f}" if ln.get("capacity_mbps") else ""))
        if m.get("router_cpu") is not None:
            out.append(f"router CPU: {m['router_cpu']}%")
        if (m.get("loaded") or {}).get("busy"):
            out.append(f"delay idle {m['loaded']['idle']:.0f} ms, while busy {m['loaded']['busy']:.0f} ms")
        return out

    def fix(self):
        sel = self.tv.selection()
        f = self.items.get(sel[0]) if sel else None
        a = (f or {}).get("action") or ""
        if a.startswith("open:"):
            where = a[5:]
            if where in ("website", "guard", "wifi"):
                self.app.show_tab("tools")
                self.app.tools.show(where)
            else:
                self.app.show_tab(where)
            return
        if a.startswith("lan:"):
            act = a[4:]
            if act == "mac_winbox_find_loop":
                scr = self._lan_fix_script(act)
                messagebox.showinfo(APP, "This is a read-only command. Paste it in WinBox > New Terminal to see "
                                         "which ports share a MAC (the looped cable):\n\n" + scr, parent=self.app)
                return
            # One-click LIVE fix for a loop / storm: block the exact culprit port (or apply the cap) on the router
            # right now, with a plain confirm, and say what to undo (Rakesh, 17 Dec: find the real device and fix it
            # in one click). block_port is reversible - re-enable the port after pulling the duplicate cable.
            port = (f or {}).get("lan_port", "")
            if act == "block_port" and port:
                if not messagebox.askyesno(APP, "Loop / broadcast flood found on port '%s'.\n\nBlock (disable) that "
                                                "port now to stop it immediately? This is reversible - re-enable the "
                                                "port after you remove the duplicate cable or the faulty device.\n\n"
                                                "Tip: 'Turn on loop protection' (the other button) fixes it for good "
                                                "without disabling a port." % port, parent=self.app):
                    return
                ok, msg = self._lan_apply_live("block_port", port=port)
                messagebox.showinfo(APP, msg, parent=self.app)
                self.app._health_log("LAN fix", "warning" if ok else "info",
                                     ("Blocked port %s (loop/flood)" % port) if ok else msg)
                return
            # other live fixes (storm control, igmp snoop, loop protect, proxy-arp off)
            ok, msg = self._lan_apply_live(act, port=port)
            messagebox.showinfo(APP, msg, parent=self.app)
            return
        if a == "queue_fair" and not self.mbps:
            messagebox.showinfo(APP, "Type your internet plan speed (Mbps) first, then run the check again.")
            return
        scr = self.S.fix_script(a, self.mbps, self._lan(), mtu=(self.result or {}).get("mtu"))
        if scr:
            self.app.router_apply(scr, f"Slow website fix: {f['title']}")

    def copy(self):
        m, fs = self.result, self.findings
        if not m:
            return
        dev = (m.get("device") or {}).get("name") or "office"
        lines = [f"Slow website check: {m.get('url')} for {dev}  ({time.strftime('%d %b %Y %H:%M')})", ""]
        for f in fs:
            lines.append(f"[{f['sev'].upper()}] {f['title']} ({f['conf']})")
            lines += [f"   measured: {e}" for e in f["evidence"]] + [f"   fix: {x}" for x in f["fixes"]]
        lines += ["", "Measurements:"] + [f"   {x}" for x in self._numbers(m)]
        self.app.clipboard_clear()
        self.app.clipboard_append("\n".join(lines))
        self.app.var_status.set("Report copied.")

    def copy_cmd(self):
        """Copy the single command to run on the user's own PC (curl timing) to the clipboard, so it can be
        pasted straight into Command Prompt - no selecting from the read-only box, no order confusion."""
        m = self.result or {}
        url = m.get("url", "")
        if not url:
            messagebox.showinfo(APP, "Run 'Find the cause' first - then this copies the PC command.", parent=self.app)
            return
        cmd = self.S.compare_command(url)
        self.app.clipboard_clear()
        self.app.clipboard_append(cmd)
        self.app.var_status.set("PC command copied - paste it in Command Prompt on the user's PC (one line).")


# ---------------------------------------------------------------- alerts: history, priority, fixes, troubleshoot
import nd_alerts as AL  # noqa: E402

PRIO_COLORS = {1: "#b42318", 2: "#c4320a", 3: "#1d4ed8", 4: "#667085"}


class AlertsTab:
    """Every alert with time, priority, device and fix; Troubleshoot fixes it or walks you through it."""

    def __init__(self, app, parent):
        self.app = app
        top = ttk.Frame(parent, padding=(0, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Show:").pack(side="left")
        # DEFAULT to real issues only, so hundreds of likely-false alarms (a warm SSD, a signed app, a cloud
        # 'beacon', power-cut restarts) never bury the 2-3 that actually need you (Rakesh, 10 Dec: "if false alarms
        # show in huge numbers, how do I find the real ones"). The other views are still one click away.
        self.var_show = tk.StringVar(value="Real issues only")
        cb = ttk.Combobox(top, textvariable=self.var_show, state="readonly", width=18,
                          values=["Real issues only", "Open alerts", "Likely false alarms", "All alerts", "Fixed"])
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Priority:").pack(side="left", padx=(8, 0))
        self.var_prio = tk.StringVar(value="All")
        cb = ttk.Combobox(top, textvariable=self.var_prio, state="readonly", width=20,
                          values=["All"] + list(AL.PRIO.values()))
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Label(top, text="Find:").pack(side="left", padx=(8, 0))
        self.var_q = tk.StringVar()
        e = ttk.Entry(top, textvariable=self.var_q, width=18)
        e.pack(side="left", padx=4)
        e.bind("<KeyRelease>", lambda ev: self.refresh())
        # One line per PC (Rakesh, 14 Dec: RAHUL-ACCOUNTS had 4 separate findings - merge them into one row so a
        # PC's problems are seen and fixed at a glance). Default ON so the list is compact.
        self.var_group = tk.BooleanVar(value=True)
        ttk.Checkbutton(top, text="One line per PC", variable=self.var_group,
                        command=self.refresh).pack(side="left", padx=(10, 0))
        # Hide the likely-false / environmental noise from the LIST by default, so the full list shows the real
        # issues, not 100+ rows (Rakesh, 17 Dec: "still showing more than 100 alerts in full list"). Tick to see them.
        self.var_showfalse = tk.BooleanVar(value=False)
        ttk.Checkbutton(top, text="Show likely-false too", variable=self.var_showfalse,
                        command=self.refresh).pack(side="left", padx=(10, 0))
        ttk.Button(top, text="Export to Excel (CSV)", command=lambda: self.export("csv")).pack(side="right")
        self.var_auto = tk.BooleanVar(value=app._settings().get("auto_fix", True))

        def _auto():
            app._settings()["auto_fix"] = self.var_auto.get()
            app._save_settings()
        ttk.Checkbutton(top, text="Auto-fix safe issues as soon as they're seen (learns and adapts; see "
                                   "Auto-fixes... for history/undo)",
                        variable=self.var_auto, command=_auto).pack(side="right", padx=10)
        ttk.Button(top, text="Export report (HTML)", command=lambda: self.export("html")).pack(side="right", padx=6)
        self.var_sum = tk.StringVar(value="")
        ttk.Label(parent, textvariable=self.var_sum, foreground="#5b21b6").pack(anchor="w")
        act = ttk.Frame(parent, padding=(0, 6, 0, 0))
        act.pack(fill="x", side="bottom")
        ttk.Button(act, text="Troubleshoot", style="Big.TButton", command=self.troubleshoot).pack(side="left")
        # Fast one-click actions on the selected row(s) (Rakesh, 14 Dec: delete / quarantine / whitelist right here
        # so fixing is quick - no drilling into Computers). Each works on every alert behind a grouped row.
        ttk.Button(act, text="Delete / clean", command=lambda: self.act_selected("delete")).pack(side="left", padx=(10, 0))
        ttk.Button(act, text="Quarantine PC", command=lambda: self.act_selected("quarantine")).pack(side="left", padx=6)
        ttk.Button(act, text="Whitelist", command=lambda: self.act_selected("whitelist")).pack(side="left")
        ttk.Button(act, text="Mark fixed", command=lambda: self.mark("fixed")).pack(side="left", padx=6)
        ttk.Button(act, text="Re-open", command=lambda: self.mark("open")).pack(side="left")
        ttk.Button(act, text="Copy", command=self.copy).pack(side="left", padx=6)
        ttk.Button(act, text="Auto-fixes...", command=self.open_autofixes).pack(side="left", padx=6)
        ttk.Button(act, text="Top daily issues", command=self.open_daily_issues).pack(side="left", padx=6)
        ttk.Button(act, text="Fix all", style="Big.TButton", command=self.app.fix_all_alerts).pack(side="left", padx=6)
        # Fix + clear EVERYTHING off the list, including the hardware items it can't auto-fix (Rakesh, 17 Dec)
        ttk.Button(act, text="Fix & clear everything",
                   command=lambda: self.app.fix_all_alerts(clear_everything=True)).pack(side="left", padx=6)
        ttk.Button(act, text="Clear all alerts", command=self.app.clear_all_alerts).pack(side="left", padx=6)
        ttk.Label(act, text="Double-click an alert to troubleshoot it", foreground="#667085").pack(side="left", padx=8)
        cols = ("prio", "device", "alert", "fix", "times", "status")
        heads = ("Priority", "Device", "Alert", "Fix", "Times", "Status")
        widths = (120, 170, 430, 420, 55, 110)
        self.tv = UI["make_tree"](parent, cols, heads, widths, first=("Time", 140), selectmode="extended")
        # A whole table of red text is hard to read (Rakesh, 30 Nov). The text stays ink-dark and the PRIORITY
        # is shown by a tinted row band instead, so the eye finds "fix now" without the page shouting.
        for p, c in PRIO_COLORS.items():
            self.tv.tag_configure(f"p{p}", foreground=TH.INK,
                                  background=TH.tint(c, 0.92 if p == 1 else 0.96) if p <= 2 else TH.CARD)
        self.tv.tag_configure("fixed", foreground=TH.MUTED, background=TH.CARD)
        self.tv.bind("<Double-1>", lambda e: self.troubleshoot())
        # Right-click any alert to act on it WITHOUT opening a page (Rakesh, 17 Dec: "need action showing but no option
        # after it so I don't have to open the page each time"). Every button along the bottom is here too.
        self.tv.bind("<Button-3>", self._row_menu)
        self.rows = {}

    def _row_menu(self, e):
        row = self.tv.identify_row(e.y)
        if row:
            if row not in self.tv.selection():
                self.tv.selection_set(row)
        if not self.tv.selection():
            return
        m = tk.Menu(self.tv, tearoff=0)
        m.add_command(label="Fix this now", command=self._fix_selected_now)
        m.add_command(label="Troubleshoot...", command=self.troubleshoot)
        m.add_separator()
        m.add_command(label="Quarantine the PC (cut its internet)", command=lambda: self.act_selected("quarantine"))
        m.add_command(label="Clean / repair the PC", command=lambda: self.act_selected("clean"))
        m.add_command(label="Whitelist (it's safe - stop alerting)", command=lambda: self.act_selected("whitelist"))
        m.add_separator()
        m.add_command(label="Mark fixed / remove from list", command=lambda: self.mark("fixed"))
        m.add_command(label="Re-open", command=lambda: self.mark("open"))
        try:
            m.tk_popup(e.x_root, e.y_root)
        finally:
            m.grab_release()

    def _fix_selected_now(self):
        """Apply the safe auto-fix (or quarantine a real breach) for the selected alert(s), in place - the same thing
        'Fix all' does, but just for what's picked, so a 'Needs action' row is actionable without opening its page."""
        alerts = self._selected_alerts()
        if not alerts:
            messagebox.showinfo(APP, "Pick one or more alerts first.")
            return
        self.app.fix_alerts_now(alerts)
        self.refresh()

    def names(self):
        return {d.get("ip"): (d.get("tag") or {}).get("name") or d.get("name") or "" for d in self.app.devices}

    def _verdict_of(self, x):
        """genuine / likely_false / check for an alert, from the app's own judge. Cached per alert id so the list
        doesn't re-judge 3000 rows on every redraw."""
        cache = getattr(self, "_verdict_cache", None)
        if cache is None:
            cache = self._verdict_cache = {}
        key = (x.get("id"), x.get("last"))
        if key in cache:
            return cache[key]
        v = "check"
        try:
            import nd_pchealth as _PH
            r = AL.explain(x["text"], x.get("sev", "warning"), self.app.lip, self.app.gw, self.app.net)
            v = _PH.judge_alert(r.get("kind", ""), x.get("ip", ""), x["text"]).get("verdict", "check")
        except Exception:  # noqa: BLE001
            v = "check"
        cache[key] = v
        return v

    def items(self):
        show, prio, q = self.var_show.get(), self.var_prio.get(), self.var_q.get().strip().lower()
        out = []
        for x in self.app.alert_log.recent(3000):
            # verdict-based views so hundreds of false alarms never bury the real issues (Rakesh, 10 Dec)
            if show in ("Real issues only", "Likely false alarms"):
                # Real issues = things still needing you: OPEN plus NEEDS_YOU (a real condition software can't fix,
                # kept visible but not re-nagging). Acknowledged false alarms never appear here (Rakesh, 15 Dec).
                if x.get("status") not in AL.NEEDS_ATTENTION:
                    continue
                v = self._verdict_of(x)
                if show == "Real issues only" and v == "likely_false":
                    continue
                # Also drop the "all clear / nothing needed / noted" noise from the REAL list: an informational note
                # or a routine-housekeeping item is not something that needs you (Rakesh, 17 Dec: list still full of
                # 'all clear'/'Noted' rows). Keep only warning/critical findings that aren't just an acknowledged note.
                if show == "Real issues only":
                    sev = (x.get("sev") or "").lower()
                    txt = (x.get("text") or "").lower()
                    if sev not in ("warning", "critical"):
                        continue
                    if "all clear" in txt or "no action needed" in txt or "nothing needed" in txt:
                        continue
                if show == "Likely false alarms" and v != "likely_false":
                    continue
            elif show == "Open alerts" and x.get("status") not in AL.NEEDS_ATTENTION \
                    or show == "Fixed" and x.get("status") != "fixed":
                continue
            if prio != "All" and AL.PRIO[x["prio"]] != prio:
                continue
            if q and q not in (x["text"] + x["fix"] + x.get("ip", "")).lower():
                continue
            out.append(x)
        return out

    def refresh(self):
        tv = self.tv
        sel = set(tv.selection())
        tv.delete(*tv.get_children())
        self.rows = {}
        names = self.names()
        xs = self.items()
        # Newest first, whatever its priority (Rakesh, 30 Nov: "sorts will default time wise means latest at
        # top no matter it is p1 p2 p3"). Open alerts still come before ones already fixed, and the Priority
        # column header still sorts by priority on a click.
        xs.sort(key=lambda x: (x.get("status") != "open", -x["last"], x["prio"]))
        seen = set()
        # Hide the likely-false / environmental noise from the list unless the user asks to see it, so the full list
        # is the REAL issues, not a wall of 100+ (Rakesh, 17 Dec). Already-fixed rows always stay visible.
        if not self.var_showfalse.get():
            xs = [x for x in xs if x.get("status") == "fixed" or self._verdict_of(x) != "likely_false"]
        # Insert only what a person will actually look at. Building 1500 Tk tree rows on the UI thread was a
        # real freeze as the alert log grew; the newest open alerts are first after the sort, so cap the render
        # and show a note if more exist (Rakesh, 24 Nov: PC app stops responding).
        CAP = 300
        self.groups = {}        # iid -> [member alerts] for a grouped row (empty/absent = a plain single row)
        if self.var_group.get():
            xs = self._group_by_pc(xs)
        total = len(xs)
        for x in xs[:CAP]:
            members = x.get("_members")                      # a grouped row carries its member alerts
            dev = (names.get(x.get("ip")) or "-") + (f"  {x['ip']}" if x.get("ip") else "")
            if members:
                dev = x.get("_pc") or dev
            # a tree row id must be unique; older logs can hold two alerts with the same id (both created in
            # the same millisecond), so suffix any repeat here. x["id"] itself is untouched, so set_status works.
            iid = x["id"]
            n = 0
            while iid in seen:
                n += 1
                iid = f"{x['id']}#{n}"
            seen.add(iid)
            tv.insert("", "end", iid=iid, text=time.strftime("%d-%b %H:%M:%S", time.localtime(x["t"])),
                      values=(AL.PRIO[x["prio"]], dev, x["text"], x["fix"], x.get("count", 1),
                              x.get("_status_text") or AL.status_text(x)),
                      tags=("fixed",) if (x.get("status") == "fixed" or x.get("_status_text")) else
                           (f"p{x['prio']}",))
            self.rows[iid] = x
            if members:
                self.groups[iid] = members
        for i in sel:
            if tv.exists(i):
                tv.selection_add(i)
        allx = self.app.alert_log.recent(3000)
        op = [x for x in allx if x.get("status") in AL.NEEDS_ATTENTION]
        real = [x for x in op if self._verdict_of(x) != "likely_false"]
        false_n = len(op) - len(real)
        more = f"  |  showing first {CAP} of {total}" if total > CAP else ""
        self.var_sum.set(f"{len(real)} REAL issue(s) need you  |  {false_n} likely false alarm(s) hidden  |  "
                         f"P1 fix now: {sum(x['prio'] == 1 for x in real)}  |  "
                         f"P2 today: {sum(x['prio'] == 2 for x in real)}{more}  |  "
                         "the same alert within an hour is counted, not repeated")

    def _group_by_pc(self, xs):
        """Collapse the OPEN alerts that belong to one PC into a single row (Rakesh, 14 Dec: RAHUL-ACCOUNTS showed 4
        separate findings). The row shows the PC, how many problems, and a short combined summary; its member alerts
        ride along in '_members' so the action buttons and troubleshoot can act on every one of them. Alerts with no
        PC name (network-wide, router, etc.) and already-fixed ones are left as their own rows."""
        groups, singles = {}, []
        for x in xs:
            pc = ""
            try:
                pc = AL.alert_pc(x.get("text") or "", x.get("pc") or "")
            except Exception:  # noqa: BLE001
                pc = ""
            # Group EVERY per-PC alert into that PC's single row, whatever its status, so a PC shows ONE line - not
            # 50 (Rakesh, 16 Dec: "why still more than 300 alerts" - the old rule only grouped open/needs_you, so
            # hundreds of past acknowledged/fixed/contained rows stayed separate under the "All alerts" view). The
            # severity counts below only tally the members still NEEDING attention, so a PC whose issues are all
            # handled drops out of the real-issue count but still collapses to one tidy row. Alerts with no PC name
            # (network-wide, router, etc.) stay their own rows.
            if not pc:
                singles.append(x)
                continue
            groups.setdefault(pc.upper(), []).append(x)
        out = []
        for pc, members in groups.items():
            if len(members) == 1:
                out.append(members[0])
                continue
            members.sort(key=lambda m: (m["prio"], -m["last"]))
            head = members[0]
            # severity counts tally only the alerts still NEEDING attention (open/needs_you), so a PC whose problems
            # are all fixed/false shows "all clear" instead of inflated numbers (Rakesh, 16 Dec).
            live = [m for m in members if m.get("status") in ("open", "needs_you")]
            crit = sum(1 for m in live if m["prio"] == 1)
            med = sum(1 for m in live if m["prio"] == 2)
            low = sum(1 for m in live if m["prio"] >= 3)
            parts = []
            if crit:
                parts.append("%d critical" % crit)
            if med:
                parts.append("%d medium" % med)
            if low:
                parts.append("%d low" % low)
            counts = ", ".join(parts) if parts else "all clear"
            # a compact one-line summary: the short problem phrase of each LIVE member, de-duplicated. When nothing
            # is live, show the newest handled item so the row still says what the PC was about.
            phrases = []
            for m in (live or members):
                t = (m.get("text") or "")
                t = t.split(":", 1)[1].strip() if ":" in t else t
                t = t.split(" - ")[0].split("  (")[0].strip()
                if t and t not in phrases:
                    phrases.append(t)
            summary = "%s - %s  (%s)" % (pc, counts, "; ".join(phrases[:3]) + ("; ..." if len(phrases) > 3 else ""))
            row = dict(live[0] if live else head)   # a live member heads the row so status/actions reflect real work
            row["text"] = summary
            row["fix"] = (("'Fix all' clears the safe ones; the rest need you (replace disk, add RAM). "
                           "Troubleshoot acts on all %d." % len(live)) if live
                          else "No action needed - all %d items on this PC are handled." % len(members))
            row["count"] = sum(m.get("count", 1) for m in members)
            row["prio"] = min((m["prio"] for m in live), default=min(m["prio"] for m in members))
            row["last"] = max(m["last"] for m in members)
            row["status"] = (live[0].get("status") if live else "acknowledged")
            if not live:
                # Say plainly that this PC's row is DONE. The row used to inherit the head alert's close reason,
                # so a PC whose Fix column says "No action needed - all 13 items handled" showed the status
                # "Noted - needs you" next to it, and it looked as if Fix all had changed nothing (Rakesh, 19 Dec).
                row["_status_text"] = ("Fixed (all %d)" % len(members)
                                       if all(m.get("status") == "fixed" for m in members)
                                       else "Handled - nothing to do (%d)" % len(members))
            row["_members"] = members
            row["_pc"] = pc
            row["_sev_counts"] = (crit, med, low)
            out.append(row)
        out.extend(singles)
        out.sort(key=lambda x: (x.get("status") != "open", -x["last"], x["prio"]))
        return out

    def selected(self):
        return [self.rows[i] for i in self.tv.selection() if i in self.rows]

    def _selected_alerts(self):
        """The real alerts behind the selected rows - a grouped row expands to all its members."""
        out, seen = [], set()
        for i in self.tv.selection():
            x = self.rows.get(i)
            if not x:
                continue
            members = self.groups.get(i) or [x]
            for m in members:
                if id(m) not in seen:
                    seen.add(id(m))
                    out.append(m)
        return out

    def act_selected(self, action):
        """Delete/clean, Quarantine, or Whitelist the selected alert(s) in one click, per PC (Rakesh, 14 Dec)."""
        alerts = self._selected_alerts()
        if not alerts:
            from tkinter import messagebox
            messagebox.showinfo("Network Doctor", "Pick one or more alerts first.")
            return
        self.app.alerts_quick_action(action, alerts)
        self.refresh()

    def mark(self, status):
        sel = self.selected()
        if sel:
            self.app.alert_log.set_status({x["id"] for x in sel}, status)
            self.app.alert_log.save()
            self.refresh()

    def copy(self):
        sel = self.selected() or self.items()[:30]
        lines = [f"{time.strftime('%d-%b %H:%M', time.localtime(x['t']))}  {AL.PRIO[x['prio']]}  {x['text']}"
                 f"\n    Fix: {x['fix']}" for x in sel]
        self.app.clipboard_clear()
        self.app.clipboard_append("\n".join(lines))
        self.app.var_status.set(f"Copied {len(sel)} alert(s) with their fixes.")

    def export(self, kind):
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        ext = ".csv" if kind == "csv" else ".html"
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR, defaultextension=ext,
                                         initialfile=time.strftime(f"network-alerts-%Y%m%d-%H%M{ext}"),
                                         filetypes=[("Excel CSV", "*.csv")] if kind == "csv" else [("Web page",
                                                                                                    "*.html")])
        if not p:
            return
        xs = self.selected() if len(self.selected()) > 1 else self.items()
        (AL.export_csv if kind == "csv" else AL.export_html)(p, xs, self.names())
        self.app.var_status.set(f"{len(xs)} alerts saved: {p}")
        if kind == "html":
            try:
                import webbrowser
                webbrowser.open("file:///" + p.replace("\\", "/"))
            except Exception:
                pass
        else:
            self.app.open_folder(os.path.dirname(p))

    def troubleshoot(self, alert=None):
        x = alert or (self.selected() or [None])[0]
        if not x:
            messagebox.showinfo(APP, "Select an alert first.")
            return
        # A grouped (one-line-per-PC) row is a synthetic summary - troubleshoot the first real member instead, so the
        # flow reads a genuine alert, not the "N problems - ..." summary text (Rakesh, 14 Dec).
        if x.get("_members"):
            x = x["_members"][0]
        # If the fixer brain ALREADY solved this, show the FIX RESULT, not a fresh troubleshoot flow that looks
        # like another alert (Rakesh, 10 Dec: clicking Fix on a solved issue should open the fix result).
        af = str(x.get("autofix") or "")
        already_fixed = x.get("status") == "fixed" or af == "done"
        if already_fixed:
            self._show_fix_result(x)
            return
        open_troubleshoot(self.app, x)

    def _show_fix_result(self, x):
        """A small window showing WHAT the fixer did for an already-solved alert, instead of re-troubleshooting."""
        w = tk.Toplevel(self.app)
        w.title("Fix result")
        w.geometry("640x380")
        w.transient(self.app)
        frm = ttk.Frame(w, padding=12); frm.pack(fill="both", expand=True)
        ttk.Label(frm, text="✓ This was fixed", foreground="#059669",
                  font=("Segoe UI", 12, "bold")).pack(anchor="w")
        ttk.Label(frm, text=x.get("text", ""), wraplength=600, justify="left",
                  foreground="#334155").pack(anchor="w", pady=(4, 8))
        t = tk.Text(frm, wrap="word", height=10, relief="flat", background="#f8fafc")
        t.pack(fill="both", expand=True)
        note = x.get("fixed_by") or x.get("auto_note") or x.get("fix") or "The fixer resolved this issue."
        when = ""
        try:
            ft = x.get("fixed_t") or x.get("fixed_at")
            if ft:
                when = "\n\nFixed at: " + time.strftime("%d %b %H:%M", time.localtime(float(ft)))
        except (TypeError, ValueError, OSError):
            when = ""
        t.insert("1.0", "What the fixer did:\n\n" + note + when +
                 "\n\nIf the problem comes back, it will be re-reported and fixed again.")
        t.configure(state="disabled")
        bb = ttk.Frame(frm); bb.pack(fill="x", pady=(8, 0))
        ttk.Button(bb, text="See full auto-fix history", command=lambda: (w.destroy(), self.open_autofixes())).pack(side="left")
        ttk.Button(bb, text="Troubleshoot again anyway",
                   command=lambda: (w.destroy(), open_troubleshoot(self.app, x))).pack(side="left", padx=6)
        ttk.Button(bb, text="Close", command=w.destroy).pack(side="right")

    def open_latest(self, text=None, sev="warning"):
        """The alert pop-up's Troubleshoot. Opens the alert the pop-up showed (found in the log by its text, open or
        already fixed); else the newest open alert; else the pop-up's own line explained on the spot. It used to
        take only the newest OPEN alert and silently do nothing when there was none (Rakesh, 14 Dec)."""
        x = find_alert(self.app.alert_log, text) if text else None
        if x is None:
            xs = self.app.alert_log.recent(1, only_open=True)
            x = xs[0] if xs else None
        if x is None and text:
            now = time.time()
            x = {"id": "popup-%d" % int(now * 1000), "text": text, "sev": sev or "warning", "t": now, "last": now,
                 "count": 1, "prio": 3, "ip": "", "fix": "", "status": "open"}
        if x is None:
            messagebox.showinfo(APP, "No open alerts right now - nothing to troubleshoot.")
            return
        self.troubleshoot(x)

    def open_autofixes(self):
        AutoFixWindow(self.app)

    def open_daily_issues(self):
        """Top recurring problems of the last 24 h (same kind + device, seen most often). The app keeps
        auto-fixing some; the ones it can't are flagged 'needs Claude' with a one-click package - the issue,
        its history, the app's reasoning and the exact code - to hand to Claude for a permanent root-cause fix."""
        import nd_issues as ISS
        app = self.app
        items = list(getattr(app.alert_log, "items", []))
        rows = ISS.top_issues(items, days=1, n=10)
        fleet = ISS.beacon_fleet(items)   # a shared-service beacon on many PCs isn't a "needs Claude" problem
        w = tk.Toplevel(app)
        w.title("Top daily issues")
        w.geometry("900x460")
        w.transient(app)
        top = ttk.Frame(w, padding=10)
        top.pack(fill="both", expand=True)
        rec = [r for r in rows if ISS.needs_claude(r, fleet)]
        ttk.Label(top, justify="left", foreground="#0f766e", wraplength=860,
                  text=("Most frequent problems in the last 24 hours. %d need a permanent fix (recurring and the "
                        "app couldn't solve them) - select one and 'Copy for Claude' to get the full issue + code "
                        "to paste to Claude." % len(rec))).pack(anchor="w")
        cols = ("device", "count", "status", "claude")
        tvw = UI["make_tree"](top, cols, ("Device", "Times today", "Status", "Needs Claude"),
                              (150, 90, 110, 100), first=("Issue", 300), height=12, sr=True)
        rowmap = {}
        for r in rows:
            iid = tvw.insert("", "end", text=r["title"] or r["kind"],
                             tags=("new",) if ISS.needs_claude(r, fleet) else (),
                             values=(r["ip"] or "(network)", r["count"], r["status"],
                                     "YES" if ISS.needs_claude(r, fleet) else "-"))
            rowmap[iid] = r

        def code_for(kind):
            try:
                import inspect
                import nd_alerts as AL
                return inspect.getsource(AL.recipe)
            except Exception:  # noqa: BLE001
                return ""

        def copy_for_claude():
            sel = tvw.selection()
            r = rowmap.get(sel[0]) if sel else None
            if not r:
                messagebox.showinfo("Top daily issues", "Select an issue first.")
                return
            note = ""
            try:
                import nd_brain as BR
                note = "; ".join(BR.decide(app._brain(), r["title"], r["kind"]).get("why", []))
            except Exception:  # noqa: BLE001
                pass
            md = ISS.claude_report(r, items, code=code_for(r["kind"]), brain_note=note)
            try:
                app.clipboard_clear()
                app.clipboard_append(md)
                messagebox.showinfo("Top daily issues",
                                    "Copied the full issue + history + code to the clipboard.\n\nPaste it to "
                                    "Claude (in this app's chat or claude.ai) and ask for a permanent fix.")
            except Exception:  # noqa: BLE001
                messagebox.showinfo("Top daily issues", md[:1500])

        def save_report():
            path = filedialog.asksaveasfilename(defaultextension=".md",
                                                filetypes=[("Markdown", "*.md"), ("Text", "*.txt")],
                                                initialfile="daily-issues.md")
            if not path:
                return
            parts = ["# Top daily issues (last 24 h)\n"]
            for i, r in enumerate(rows, 1):
                parts.append("%d. **%s** - %s - %d times - %s%s" %
                             (i, r["title"] or r["kind"], r["ip"] or "(network)", r["count"], r["status"],
                              "  **[needs Claude]**" if ISS.needs_claude(r, fleet) else ""))
            with open(path, "w", encoding="utf-8") as f:
                f.write("\n".join(parts))
            messagebox.showinfo("Top daily issues", "Saved: " + path)

        bar = ttk.Frame(top)
        bar.pack(fill="x", pady=(8, 0))
        ttk.Button(bar, text="Copy for Claude", command=copy_for_claude).pack(side="left")
        ttk.Button(bar, text="Save report", command=save_report).pack(side="left", padx=6)
        ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")
        if not rows:
            ttk.Label(top, text="No issues logged in the last 24 hours.").pack(anchor="w", pady=8)


class HistoryTab:
    """Alert history has always been kept (AlertLog never used to show it as a trend) - one row per day for
    the last 30/90 days, so an IT manager can see whether things are getting better or worse without reading
    thousands of raw alert rows."""

    def __init__(self, app, parent):
        self.app = app
        top = ttk.Frame(parent, padding=(0, 6))
        top.pack(fill="x")
        ttk.Label(top, text="Last:").pack(side="left")
        self.var_days = tk.StringVar(value="30 days")
        cb = ttk.Combobox(top, textvariable=self.var_days, state="readonly", width=12,
                          values=["14 days", "30 days", "90 days"])
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda e: self.refresh())
        ttk.Button(top, text="Export (CSV)", command=self.export).pack(side="right")
        ttk.Button(top, text="Power / UPS report", command=self.power_report).pack(side="right", padx=4)
        ttk.Label(parent, text="One row per day: how many alerts fired, and which kind was busiest. Open "
                               "alerts you've since fixed still count on the day they happened.",
                  foreground="#667085").pack(anchor="w")
        self.tv = UI["make_tree"](parent, ("total", "busiest"), ("Total alerts", "Busiest kind"), (120, 260),
                                  first=("Date", 120))
        self.refresh()

    def refresh(self):
        days = int(self.var_days.get().split()[0])
        rows = AL.trend_by_day(self.app.alert_log.items, days=days)
        self.rows = rows
        self.tv.delete(*self.tv.get_children())
        for r in reversed(rows):  # newest first on screen
            self.tv.insert("", "end", text=r["day"], values=(r["total"], AL.top_kind(r) or "-"),
                           tags=("warn",) if r["total"] > 10 else ())

    def export(self):
        p = filedialog.asksaveasfilename(initialfile="alert-history.csv", defaultextension=".csv",
                                          filetypes=[("CSV", "*.csv")])
        if p:
            AL.export_trend_csv(p, getattr(self, "rows", []))
            messagebox.showinfo(APP, f"Saved {p}")

    def power_report(self):
        PowerReportWindow(self.app)


class PowerReportWindow(tk.Toplevel):
    """Power-cut / UPS report: when many devices dropped together (a cut), which rode it out on UPS, and how much
    each device is offline per day / on average (Rakesh, 23 Nov)."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Power & UPS report")
        self.transient(app)
        self.geometry("860x600")
        self.minsize(640, 420)
        import nd_power as P
        import nd_core as core
        samples = (app.db or {}).get("power_log", [])
        names = {}
        for mac, h in (app.db or {}).get("devices", {}).items():
            names[mac] = app.db.get("labels", {}).get(mac) or (h.get("names") or [""])[-1] or mac
        data = P.summarize(samples, names=names)
        self._data = data
        self._samples = samples

        fr = ttk.Frame(self, padding=12)
        fr.pack(fill="both", expand=True)
        cov = data["coverage"]
        if not samples:
            ttk.Label(fr, text="No power data yet. Keep the app running (Live monitor on) - it records every "
                      "scan, and a report builds up over a day or two.", wraplength=800,
                      foreground="#667085").pack(anchor="w")
            return
        head = ("Power cuts seen: %d     On UPS (rode out a cut): %d     NOT on UPS (dropped): %d"
                % (cov["events"], len(cov["on_ups"]), len(cov["not_on_ups"])))
        ttk.Label(fr, text=head, font=("", 11, "bold"), foreground="#0f766e").pack(anchor="w", pady=(0, 2))
        ttk.Label(fr, text="A 'power cut' = several fixed devices going offline in the same scan. Devices that "
                  "stayed up through a cut are on a UPS; the rest are not. Below: how long each device is offline "
                  "per day, and its monthly average.", wraplength=820, foreground="#667085").pack(anchor="w")

        # devices NOT on UPS - the actionable list
        if cov["not_on_ups"]:
            box = ttk.LabelFrame(fr, text="Not on UPS (these die in a power cut)", padding=6)
            box.pack(fill="x", pady=8)
            txt = ", ".join(sorted(data["name_of"](m) for m in cov["not_on_ups"]))
            ttk.Label(box, text=txt, wraplength=800, foreground="#b91c1c").pack(anchor="w")

        # downtime table
        tv = UI["make_tree"](fr, ("avg", "total", "ups"),
                             ("Avg min/day", "Total min offline", "On UPS?"), (110, 140, 90),
                             first=("Device", 240), height=12)
        for d in data["devices"]:
            tv.insert("", "end", text=(d["name"] or d["mac"]),
                      values=("%.1f" % d["avg_min_per_day"], "%.0f" % d["total_min"], "yes" if d["on_ups"] else "no"),
                      tags=() if d["on_ups"] else ("warn",))
        tv.tag_configure("warn", foreground="#b91c1c")

        bar = ttk.Frame(fr)
        bar.pack(fill="x", pady=(8, 0))
        ttk.Button(bar, text="Export (CSV)", command=self._export).pack(side="right")

    def _export(self):
        p = filedialog.asksaveasfilename(initialfile="power-ups-report.csv", defaultextension=".csv",
                                          filetypes=[("CSV", "*.csv")])
        if not p:
            return
        import csv
        with open(p, "w", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            w.writerow(["Device", "MAC", "On UPS", "Avg min offline/day", "Total min offline"])
            for d in self._data["devices"]:
                w.writerow([d["name"] or d["mac"], d["mac"], "yes" if d["on_ups"] else "no",
                            d["avg_min_per_day"], round(d["total_min"])])
            w.writerow([])
            w.writerow(["Power cut at", "Devices dropped", "Survived (on UPS)"])
            for e in self._data["events"]:
                import datetime as _dt
                when = _dt.datetime.fromtimestamp(e["ts"]).strftime("%Y-%m-%d %H:%M") if e.get("ts") else ""
                w.writerow([when, e["count"], len(e["survived"])])
        messagebox.showinfo(APP, f"Saved {p}")


class AutoFixWindow(tk.Toplevel):
    """Every fix Network Doctor applied by itself: an Undo for each one, and per fix-kind how often it
    has needed one (nd_autofix's 'learning' store) - so a fix that keeps getting undone is visible, not
    silently repeating in the background."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.title("Auto-fixes applied by Network Doctor")
        self.geometry("980x520")
        ttk.Label(self, text="Every fix Network Doctor applied by itself. Undo reverts it immediately. "
                             "Learning (right-hand table): how reliable each kind of fix has been so far - "
                             "the app waits for fewer repeats before trying a kind with a clean record, and "
                             "more before trying one that has needed an Undo.",
                  wraplength=950, foreground="#667085", padding=8).pack(anchor="w")
        pw = ttk.PanedWindow(self, orient="horizontal")
        pw.pack(fill="both", expand=True, padx=8, pady=(0, 8))
        left, right = ttk.Frame(pw), ttk.Frame(pw)
        pw.add(left, weight=3)
        pw.add(right, weight=1)
        self.tv = UI["make_tree"](left, ("kind", "mac_ip", "status", "note"),
                                  ("Kind", "Device / IP", "Status", "Note"), (110, 170, 110, 420),
                                  first=("Fix applied", 220))
        bar = ttk.Frame(left)
        bar.pack(fill="x", pady=(6, 0))
        ttk.Button(bar, text="Undo selected", command=self.undo).pack(side="left")
        ttk.Button(bar, text="Refresh", command=self.fill).pack(side="left", padx=6)
        self.learn = UI["make_tree"](right, ("tries", "ok", "undone", "conf"),
                                     ("Tries", "OK", "Undone", "Confidence"), (50, 45, 55, 85),
                                     first=("Fix kind", 110))
        self.fill()

    def fill(self):
        import nd_autofix as AF
        self.tv.delete(*self.tv.get_children())
        for e in sorted(self.app._fix_history(), key=lambda e: -e["at"]):
            self.tv.insert("", "end", iid=e["id"], text=time.strftime("%d-%b %H:%M", time.localtime(e["at"])),
                           values=(e["kind"], e.get("mac") or e.get("ip") or "-", e["status"], e.get("note", "")))
        self.learn.delete(*self.learn.get_children())
        for r in AF.stats_summary(self.app._fix_stats()):
            self.learn.insert("", "end", text=r["kind"],
                              values=(r["tries"], r["ok"], r["undone"], f"{r['confidence']}%"))

    def undo(self):
        sel = self.tv.selection()
        if not sel:
            messagebox.showinfo(APP, "Select a fix first.", parent=self)
            return
        for fid in sel:
            self.app._undo_fix(fid)
        self.after(600, self.fill)


class TroubleshootWindow(tk.Toplevel):
    """One alert: what it means, automatic fixes (router / this PC), numbered steps with tick boxes, re-check."""

    def __init__(self, app, alert):
        super().__init__(app)
        # Build inside a guard: a failure half-way used to leave a BLANK window on screen with the error lost in
        # the background (Rakesh, 12 + 14 Dec: "a blank Troubleshoot window", "troubleshoot is not working").
        # Now the half-built window goes away and open_troubleshoot() says what failed.
        try:
            self._build(app, alert)
        except Exception:
            try:
                self.destroy()
            except Exception:  # noqa: BLE001
                pass
            raise

    def _build(self, app, alert):
        self.app, self.alert = app, alert
        self.undo_script = ""
        text = str(alert.get("text") or "")
        r = self.r = AL.explain(text, alert.get("sev") or "warning", app.lip, app.gw, getattr(app, "net", ""))
        self.title("Troubleshoot - " + r["title"][:60])
        self.geometry("820x640")
        self.minsize(700, 500)
        self.transient(app)
        f = ttk.Frame(self, padding=14)
        f.pack(fill="both", expand=True)
        # The Close / Mark fixed / Re-check bar is packed FIRST, at the bottom, so a long alert (named devices +
        # auto-diagnosis + several fixes + many steps) can never push it out of the window.
        bar = ttk.Frame(f)
        bar.pack(fill="x", side="bottom", pady=(8, 0))
        head = ttk.Frame(f)
        head.pack(fill="x")
        tk.Label(head, text=f" {r['prio_text']} ", bg=PRIO_COLORS.get(r["prio"], PRIO_COLORS[3]), fg="white",
                 font=("Segoe UI", 10, "bold")).pack(side="left")
        t0 = alert.get("t") or time.time()
        ttk.Label(head, text="  " + time.strftime("%d-%b-%Y %H:%M:%S", time.localtime(t0))
                  + (f"   ({alert.get('count', 1)} times, last "
                     f"{time.strftime('%H:%M', time.localtime(alert.get('last') or t0))})"
                     if (alert.get("count") or 1) > 1 else ""),
                  foreground="#667085").pack(side="left")
        ttk.Label(f, text=r["title"], font=("Segoe UI", 13, "bold"), wraplength=780, justify="left").pack(
            anchor="w", pady=(8, 2))
        ttk.Label(f, text=text, foreground="#667085", wraplength=780, justify="left").pack(anchor="w")
        self._build_mentioned(f, text)
        ttk.Label(f, text=r["why"], wraplength=780, justify="left").pack(anchor="w", pady=(8, 0))
        diag = alert.get("auto_diag")
        if diag and diag != "running":
            box = ttk.LabelFrame(f, text="Auto-diagnosed (read-only, no change made)", padding=6)
            box.pack(fill="x", pady=(6, 0))
            ttk.Label(box, text=diag, font=("Consolas", 9), wraplength=760, justify="left").pack(anchor="w")
        ttk.Label(f, text="Fix: " + r["fix"], font=("Segoe UI", 10, "bold"), wraplength=780, justify="left").pack(
            anchor="w", pady=(6, 6))
        # The one-press repair on the PC the alert is about (Free & check disk, Free CPU/RAM, Security clean...),
        # the same one Computers > 'Fix this now' and the phone send. Before, a PC alert only had "Open this PC".
        finder = getattr(app, "_alert_pc_repair", None)
        self.pc_rep = finder(alert, r["kind"]) if callable(finder) else None
        if r["auto"] or r.get("app") or self.pc_rep:
            box = ttk.LabelFrame(f, text="Fix it automatically", padding=8)
            box.pack(fill="x", pady=(0, 6))
            if self.pc_rep:
                ttk.Button(box, text=f"{self.pc_rep['label']} on {self.pc_rep['pc']}  (the PC agent runs it)",
                           style="Big.TButton", command=self.run_pc_repair).pack(anchor="w", pady=2)
            for a in r["auto"]:
                where = {"router": "on the router", "router_read": "reads the router", "pc": "on this PC"}.get(
                    a["where"], "")
                ttk.Button(box, text=f"{a['label']}  ({where})", style="Big.TButton",
                           command=lambda a=a: self.run(a)).pack(anchor="w", pady=2)
            if r.get("app"):
                ttk.Button(box, text=r["app"][0], command=lambda: self.go(r["app"][1])).pack(anchor="w", pady=2)
            if any(a["where"] in ("router", "router_read") for a in r["auto"]):
                ttk.Label(box, text="Router fixes need the router login (Setup) and ask before changing anything. "
                                    "Without a login, 'Show commands' gives them to paste in WinBox > New Terminal.",
                          foreground="#667085", wraplength=760, justify="left").pack(anchor="w")
            self.undo_script = "\n".join(
                s for s in (T.undo_for(self.script(a)) for a in r["auto"] if a["where"] == "router") if s)
            if any(a["where"] == "router" for a in r["auto"]):
                row = ttk.Frame(box)
                row.pack(anchor="w", pady=(4, 0), fill="x")
                ttk.Button(row, text="Show commands", command=self.show_cmds).pack(side="left")
                if self.undo_script:
                    ttk.Button(row, text="Undo this fix  (on the router)",
                               command=self.undo).pack(side="left", padx=6)
                    ttk.Label(box, text="If a fix causes trouble, 'Undo this fix' removes exactly what Network "
                                        "Doctor added and puts the router back. 'Show commands' lists both the fix "
                                        "and its undo.", foreground="#667085", wraplength=760,
                              justify="left").pack(anchor="w", pady=(2, 0))
        sb = ttk.LabelFrame(f, text="Step by step (tick each step when done)", padding=8)
        sb.pack(fill="both", expand=True)
        self.ticks = []
        for i, s in enumerate(r["steps"], 1):
            v = tk.BooleanVar(value=False)
            ttk.Checkbutton(sb, text=f"{i}.  {s}", variable=v).pack(anchor="w", pady=2)
            self.ticks.append(v)
        self.var_res = tk.StringVar(value="")
        ttk.Button(bar, text="Close", command=self.destroy).pack(side="right")
        ttk.Button(bar, text="Mark fixed", command=self.fixed).pack(side="right", padx=6)
        ttk.Button(bar, text="Re-check now", command=self.recheck).pack(side="right")
        ttk.Button(bar, text="Copy steps", command=self.copy).pack(side="left")
        ttk.Label(bar, textvariable=self.var_res, foreground="#027a48").pack(side="left", padx=8)

    def _build_mentioned(self, parent, text):
        """A MAC (or several, as in 'top senders AA:.., BB:..') sitting inside the alert's own sentence cannot be
        selected on its own. List the device(s) it names as real rows instead - name, type, IP, MAC - so finding
        and copying one is not a copy-paste exercise against a paragraph."""
        self.mentioned = T.mentioned_devices(text, getattr(self.app, "devices", []))
        if not self.mentioned:
            return
        box = ttk.LabelFrame(parent, text="Device(s) named above", padding=8)
        box.pack(fill="x", pady=(6, 0))
        self.tv_m = UI["make_tree"](box, ("name", "type", "ip", "mac", "note"),
                                    ("Name", "Type", "IP", "MAC", "Note"), (150, 190, 110, 140, 90), None,
                                    height=min(len(self.mentioned), 4), selectmode="browse")
        for row in self.mentioned:
            self.tv_m.insert("", "end", values=(row["name"] or "(unknown)", row["category"], row["ip"], row["mac"],
                                                row["note"]))
        self.tv_m.bind("<Double-1>", lambda ev: self._show_mentioned_in_devices())
        btns = ttk.Frame(box)
        btns.pack(anchor="w", pady=(6, 0))
        ttk.Button(btns, text="Copy", command=self._copy_mentioned).pack(side="left")
        ttk.Button(btns, text="Show in Devices", command=self._show_mentioned_in_devices).pack(side="left", padx=6)
        ttk.Button(btns, text="Open in browser", command=self._open_mentioned_web).pack(side="left")
        ttk.Label(box, text="Double-click a row to find it in Devices.", foreground="#667085").pack(anchor="w",
                                                                                                    pady=(2, 0))

    def _selected_mentioned(self):
        sel = self.tv_m.selection()
        if sel:
            i = self.tv_m.index(sel[0])
            return self.mentioned[i] if 0 <= i < len(self.mentioned) else None
        return self.mentioned[0] if self.mentioned else None

    def _copy_mentioned(self):
        lines = [f"{r['name'] or '(unknown)'}\t{r['category']}\t{r['ip']}\t{r['mac']}\t{r['note']}"
                for r in self.mentioned]
        self.app.clipboard_clear()
        self.app.clipboard_append("\n".join(lines))

    def _show_mentioned_in_devices(self):
        row = self._selected_mentioned()
        if not row:
            return
        self.app.show_tab("devices")
        self.app.var_q.set(row["mac"] or row["ip"])

    def _open_mentioned_web(self):
        row = self._selected_mentioned()
        if not row or not row["ip"]:
            messagebox.showinfo(APP, "No IP known for this device (it may be offline or not yet scanned).")
            return
        d = next((x for x in getattr(self.app, "devices", []) if x.get("mac") == row["mac"]), None) or \
            {"ip": row["ip"], "ports": []}
        self.app.open_web(d)

    def script(self, a):
        cmd = a["cmd"]
        if cmd in ("@torrent_guard", "@dhcp_guard"):
            key = "torrent" if cmd == "@torrent_guard" else "dhcp"
            cmd = T.guard_commands({key: True}, [], self.app.lip, "bridge")[0]
        return cmd

    def run_pc_repair(self):
        rep = self.pc_rep
        if not rep:
            return
        try:
            ok = self.app._troubleshoot_pc_repair(rep)
        except Exception as e:  # noqa: BLE001 - say it, never fail silently
            messagebox.showerror(APP, f"Could not queue {rep['label']} on {rep['pc']}:\n\n{type(e).__name__}: {e}")
            return
        if ok:
            self.var_res.set(f"{rep['label']} queued for {rep['pc']} - its agent runs it within a few minutes, then "
                             "the alert clears by itself if the problem is gone.")

    def run(self, a):
        if a["where"] == "pc":
            if not core.IS_WIN:
                messagebox.showinfo(APP, f"Run this on a Windows PC:\n\n{a['cmd']}")
                return
            try:
                subprocess.Popen(f"cmd /k {a['cmd']}", creationflags=0x00000010)
                self.var_res.set("Started in a new window on this PC.")
            except Exception as e:
                messagebox.showerror(APP, str(e))
            return
        if a["where"] == "router_read":
            self.app.router_cli(a["cmd"], a["label"])
            return

        def done(err):
            if not err:
                self.app.alert_log.set_status({self.alert["id"]}, "fixed", "automatic fix: " + a["label"])
                self.app.alert_log.save()
                self.app.alerts_tab.refresh()
                self.auto_recheck(f"Done: {a['label']}.")
        has_login = bool(self.app.router_client(ask=False))
        if self.app.router_apply(self.script(a), a["label"], done):
            self.var_res.set(f"Sending '{a['label']}' to the router...")
        elif not has_login:
            self.show_cmds()          # no router login: give the commands to paste (not after a plain "No")

    def undo(self):
        if not self.undo_script:
            return
        if not messagebox.askyesno(APP, "Undo this fix on the router?\n\nThis removes exactly what Network Doctor "
                                         "added for this fix and puts the router back as it was.\n\n"
                                         + self.undo_script + "\n\nContinue?"):
            return

        def done(err):
            if not err:
                self.app.alert_log.set_status({self.alert["id"]}, "open", "fix undone")
                self.app.alert_log.save()
                self.app.alerts_tab.refresh()
                self.auto_recheck("Fix undone.")
        if not self.app.router_apply(self.undo_script, "Undo: " + self.r["title"][:40], done):
            self.show_cmds()

    def auto_recheck(self, prefix=""):
        """After a fix or undo is applied, re-check automatically and say whether the issue is gone."""
        covered = bool(core.QUICK_TITLES.search(self.r["title"]))
        if not covered:
            self.var_res.set((prefix + " Applied. This check runs on the next full scan - "
                              "press 'Mark fixed' once the device can no longer be reached.").strip())
            return
        self.var_res.set((prefix + " Re-checking the network now...").strip())
        aid, akey = self.alert["id"], self.app._akey(self.r["title"])

        def after_scan():
            cur = self.app.alert_log.get(aid)
            still = (cur and cur.get("status") == "open") or any(
                self.app._akey(x["title"]) == akey for x in self.app.alert_log.recent(400, only_open=True))
            if still:
                self.var_res.set("Still showing after the fix - try the step-by-step below, then re-check.")
            else:
                self.var_res.set("Resolved - the re-check no longer finds this problem.")
        cbs = getattr(self.app, "_quick_done_cbs", None)
        if cbs is None:
            cbs = self.app._quick_done_cbs = []
        cbs.append(after_scan)
        try:
            self.app.start_quick(manual=True)
        except TypeError:
            self.app.start_quick()

    def show_cmds(self):
        txt = "\n\n".join(f"# {a['label']}\n{self.script(a)}" for a in self.r["auto"] if a["where"] == "router")
        if self.undo_script:
            txt += ("\n\n# ------------------------------- UNDO (keep these) -------------------------------\n"
                    "# Paste these to reverse the fix above if it causes any trouble:\n" + self.undo_script)
        w = tk.Toplevel(self)
        w.title("Commands - paste in WinBox > New Terminal")
        w.geometry("760x460")
        t = UI["text_box"](w)
        t.configure(state="normal")
        t.insert("1.0", txt)
        ttk.Button(w, text="Copy", command=lambda: (self.app.clipboard_clear(), self.app.clipboard_append(txt))).pack(
            anchor="e", padx=8, pady=6)

    def go(self, where):
        self.destroy()
        self.app.deiconify()
        if where == "rca":
            self.app.show_tab("rca")
            self.app.run_rca()
            return
        self.app.show_tab(where)
        if where == "livepcs":
            self._open_pc()

    def _open_pc(self):
        """'Open this PC' opens THAT PC's window, not just the Computers list to search by hand."""
        pc = AL.alert_pc(self.alert.get("text") or "", self.alert.get("pc") or "")
        tv = getattr(self.app, "livepcs_tv", None)
        rows = getattr(self.app, "_livepcs_rows", None) or {}
        iid = next((k for k in rows if str(k).upper() == pc.upper()), None) if pc else None
        if not iid or tv is None:
            return
        try:
            tv.selection_set(iid)
            tv.see(iid)
            self.app._livepcs_open_window()
        except Exception:  # noqa: BLE001 - the list is still shown
            pass

    def recheck(self):
        self.var_res.set("Checking the network again... (results in Problems and here)")
        try:
            self.app.start_quick(manual=True)
        except TypeError:
            self.app.start_quick()

    def fixed(self):
        self.app.alert_log.set_status({self.alert["id"]}, "fixed")
        self.app.alert_log.save()
        # If this is a brute-force (failed-login) alert, remember the count being dismissed and drop it from the
        # live set, so the same ~24h-old login row does not raise it again next scan. It re-raises only on a NEW
        # attempt (higher count). Without this, "Mark fixed" on a login alert re-appeared immediately.
        try:
            title = self.alert.get("title") or self.alert.get("text") or ""
            for key, a in list(getattr(self.app, "alerts_active", {}).items()):
                if key.startswith("bruteforce:") and a.get("title") and a["title"] in title:
                    if a.get("fp"):
                        self.app._bf_remember(a["fp"], a.get("fails", 0))   # saved: survives a restart
                    self.app.alerts_active.pop(key, None)
        except Exception:  # noqa: BLE001
            pass
        self.app.alerts_tab.refresh()
        self.destroy()

    def copy(self):
        r = self.r
        txt = (f"{r['prio_text']}: {r['title']}\n{self.alert.get('text', '')}\n\n{r['why']}\n\nFix: {r['fix']}\n"
               + "\n".join(f"{i}. {s}" for i, s in enumerate(r["steps"], 1)))
        self.app.clipboard_clear()
        self.app.clipboard_append(txt)
        self.var_res.set("Copied.")


def find_alert(log, text):
    """The newest alert in the log for this text (same text, or the same problem by its normalised key), any
    status - or None."""
    if not text:
        return None
    key = AL.dedup_key(text)
    for x in log.recent(3000):
        t = x.get("text") or ""
        if t == text or AL.dedup_key(t) == key:
            return x
    return None


def open_troubleshoot(app, alert):
    """Open the Troubleshoot window; if it cannot be built, SAY so (and log it) instead of a blank window or
    nothing at all. Returns the window or None."""
    try:
        return TroubleshootWindow(app, alert)
    except Exception as e:  # noqa: BLE001
        msg = f"{type(e).__name__}: {e}"
        try:
            app._health_log("Troubleshoot", "warning", "Troubleshoot window failed: " + msg)
        except Exception:  # noqa: BLE001
            pass
        messagebox.showerror(APP, "Troubleshoot could not open for this alert:\n\n"
                                  f"{str(alert.get('text') or '')[:300]}\n\n{msg}\n\n"
                                  "Its fix is still in the Alerts list (Fix column); please report this message.")
        return None


# ---------------------------------------------------------------- navigation: coloured sections with sub-tabs
class AssistantTab:
    """Plain-language 'Fix Assistant': type a problem, it routes to one of the app's built-in, tested fixes and
    applies it (with undo). It never runs free-form router commands - only fixes Network Doctor already ships."""

    def __init__(self, app, parent):
        import nd_assistant as A
        self.A, self.app = A, app
        self._last_undo = ""
        self._last_undo_label = ""
        self._btns = None
        self.var_status = tk.StringVar(value="")
        intro = ('Tell me the problem in your own words and I\'ll fix it using Network Doctor\'s built-in, tested '
                 'fixes - for example "block YouTube on the Wi-Fi", "internet is slow and pages hang", '
                 '"a camera is open to the internet", or "check my network for problems". Every fix can be undone. '
                 'You can also just ASK: "which website uses the most data", "which device disconnects the most", '
                 '"which devices are not on UPS".')
        ttk.Label(parent, text=intro, wraplength=1250, foreground="#344054", padding=(0, 6)).pack(anchor="w")
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=4)
        self.var_q = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.var_q)
        e.pack(side="left", fill="x", expand=True, padx=(0, 6))
        e.bind("<Return>", lambda _=None: self._solve())
        ttk.Button(row, text="Solve it", style="Big.TButton", command=self._solve).pack(side="left")
        chips = ttk.Frame(parent)
        chips.pack(fill="x", pady=(0, 6))
        ttk.Label(chips, text="Try:").pack(side="left")
        for ex in A.EXAMPLES:
            ttk.Button(chips, text=ex,
                       command=lambda x=ex: (self.var_q.set(x), self._solve())).pack(side="left", padx=2)
        self.out = ttk.Frame(parent)
        self.out.pack(fill="both", expand=True, pady=6)
        ttk.Label(self.out, text="Type a problem above and press Solve it.", foreground="#667085").pack(anchor="w")

    def _solve(self):
        text = self.var_q.get().strip()
        if not text:
            return
        p = self.A.plan(text, getattr(self.app, "net", ""), getattr(self.app, "lip", ""),
                        getattr(self.app, "gw", ""))
        # If it's not a fix request, it may be a plain question about what the app records
        # ("which website uses the most data", "which device disconnects the most"): answer from stored data.
        if not p.get("understood") and _looks_like_question(text):
            qa = self._answer_question(text)
            if qa and qa.get("understood"):
                self._show_answer(text, qa)
                return
        for w in self.out.winfo_children():
            w.destroy()
        self.var_status.set("")
        card = ttk.Frame(self.out)
        card.pack(fill="x", anchor="w")
        ttk.Label(card, text=p.get("title") or "", font=("Segoe UI", 12, "bold"),
                  wraplength=1150).pack(anchor="w")
        if p.get("detail"):
            ttk.Label(card, text=p["detail"], wraplength=1150, foreground="#344054").pack(anchor="w", pady=(2, 6))
        kind = p.get("kind")
        if kind == "sites" and (p.get("sites")):
            s = p["sites"]
            ttk.Label(card, text="Sites: " + ", ".join(s[:20]) + (" ..." if len(s) > 20 else ""),
                      foreground="#667085", wraplength=1150).pack(anchor="w", pady=(0, 4))
        self._btns = ttk.Frame(card)
        self._btns.pack(anchor="w", pady=4)
        if kind == "sites":
            ttk.Button(self._btns, text="Apply on the router now", style="Big.TButton",
                       command=lambda: self._apply(p["router_script"], p["title"],
                                                   p.get("undo_script", ""))).pack(side="left")
        elif kind == "naming":
            ttk.Button(self._btns, text="Apply & verify naming", style="Big.TButton",
                       command=lambda: self._apply_naming(p["router_script"], p["title"],
                                                          p.get("undo_script", ""))).pack(side="left")
        elif kind == "slow":
            ttk.Button(self._btns, text="Open the slow-website fix", style="Big.TButton",
                       command=lambda: self.app.show_tab("slow")).pack(side="left")
        elif kind == "scan":
            ttk.Button(self._btns, text="Scan the network now", style="Big.TButton",
                       command=self._scan).pack(side="left")
        elif kind == "recipe":
            ttk.Button(self._btns, text="Troubleshoot & fix", style="Big.TButton",
                       command=lambda: self._troubleshoot(p["recipe_text"])).pack(side="left")
        if self._last_undo:
            ttk.Button(self._btns, text="Undo last fix", command=self._undo).pack(side="left", padx=8)
        ttk.Label(card, textvariable=self.var_status, foreground="#047857", wraplength=1150).pack(anchor="w",
                                                                                                  pady=(6, 0))

    def _apply_naming(self, script, label, undo):
        """Apply the make-names-visible fix, then VERIFY it actually worked by watching whether the router's
        DNS log starts arriving (dns_log_rx climbs) - closing the 'finding/verifying' gap (Rakesh, 24 Nov)."""
        store = getattr(self.app, "usage", None)
        before = getattr(store, "dns_log_rx", 0) if store else 0

        def done(err):
            if err:
                return
            self._last_undo, self._last_undo_label = undo, label
            if self._btns is not None and self._btns.winfo_exists():
                ttk.Button(self._btns, text="Undo last fix", command=self._undo).pack(side="left", padx=8)
            self.var_status.set("Applied. Checking whether website names start arriving (about a minute)...")
            self.app.after(70000, lambda: self._verify_naming(before))
        self.app.router_apply(script, label, done)

    def _verify_naming(self, before):
        store = getattr(self.app, "usage", None)
        now = getattr(store, "dns_log_rx", 0) if store else 0
        got = now - before
        if got > 0:
            self.var_status.set("Working: %d website look-ups seen since the fix. Names will now fill in per "
                                "device - check Internet & Usage in a few minutes." % got)
        else:
            self.var_status.set("No DNS log arrived yet. Make sure the Live monitor is ON (Internet & Usage) so "
                                "the app can receive the router's log, and that the router can reach this PC on "
                                "UDP 514. If devices use a VPN or a private relay, their names can't be seen.")

    def _answer_question(self, text):
        import nd_ask
        ctx = {"usage": getattr(self.app, "usage", None), "db": getattr(self.app, "db", None),
               "names": self._mac_names(), "watch_events": self._watch_events()}
        try:
            return nd_ask.answer(text, ctx)
        except Exception:  # noqa: BLE001 - a question must never crash the tab
            return None

    def _mac_names(self):
        """mac -> display name, for the power/downtime answers."""
        out = {}
        db = getattr(self.app, "db", None) or {}
        for mac, h in (db.get("devices") or {}).items():
            nm = (db.get("labels") or {}).get(mac) or (h.get("names") or [""])[-1] if isinstance(h, dict) else ""
            if nm:
                out[mac] = nm
        return out

    def _watch_events(self):
        slow = getattr(self.app, "slow", None)
        return getattr(slow, "_watch_events", None) if slow else None

    def _show_answer(self, text, qa):
        for w in self.out.winfo_children():
            w.destroy()
        card = ttk.Frame(self.out)
        card.pack(fill="x", anchor="w")
        ttk.Label(card, text=text, font=("Segoe UI", 12, "bold"), wraplength=1150).pack(anchor="w")
        ttk.Label(card, text=qa["text"], wraplength=1150, foreground="#344054").pack(anchor="w", pady=(4, 6))
        rows = qa.get("rows") or []
        if rows:
            cols = list(rows[0].keys())
            tbl = ttk.Treeview(card, columns=cols, show="headings", height=min(len(rows), 6))
            for col in cols:
                tbl.heading(col, text=col.replace("_", " ").title())
                tbl.column(col, width=max(120, 900 // len(cols)), anchor="w")
            for r in rows:
                tbl.insert("", "end", values=[r.get(c, "") for c in cols])
            tbl.pack(anchor="w", fill="x", pady=4)

    def _apply(self, script, label, undo):
        def done(err):
            if not err:
                self.var_status.set("Done: " + label + ("   (you can Undo it)" if undo else ""))
                if undo:
                    self._last_undo, self._last_undo_label = undo, label
                    if self._btns is not None and self._btns.winfo_exists():
                        ttk.Button(self._btns, text="Undo last fix", command=self._undo).pack(side="left", padx=8)
        self.app.router_apply(script, label, done)

    def _undo(self):
        if not self._last_undo:
            return
        u, lbl = self._last_undo, self._last_undo_label
        self._last_undo = ""
        self.app.router_apply(u, "Undo: " + lbl[:40])
        self.var_status.set("Undone: " + lbl)

    def _scan(self):
        try:
            self.app.start_scan()
        except Exception:
            pass
        self.app.nav.select("alerts")

    def _troubleshoot(self, text):
        now = time.time()
        alert = {"id": str(int(now * 1000)), "text": text, "sev": "warning", "t": now, "last": now,
                 "count": 1, "prio": 2, "ip": "", "fix": "", "status": "open"}
        open_troubleshoot(self.app, alert)


SECTIONS = [  # key, title, colour, light colour, [(page, title), ...]
    ("home", "Home", "#334155", "#e2e8f0", [("home", "Overview")]),
    # 9.168 (Rakesh, 29 Dec 14:29 "merge all three ai in one which will do all works through a
    # single window so that app size can be small and lighter"). The three separate AI tops -
    # Chat (AI), Assistant, Fixer AI - are now ONE top-level "AI" menu carrying every AI/fix
    # page. Chat is first (the universal interface), followed by the live self-diagnose page,
    # then the traditional Fixer pages and the simpler Assistant wizard. One click to any of them.
    ("ai_s", "AI", "#7c3aed", "#ede9fe", [("chat", "Chat with the fleet"),
                                            ("nd_health", "Self-diagnose (live)"),
                                            ("alerts", "Alerts & Fix all"),
                                            ("rca", "Root cause"),
                                            ("problems", "Problems"),
                                            ("commands", "Commands"),
                                            ("pccare", "PC Care (repair & clean-up)"),
                                            ("checks", "Health checks"),
                                            ("history", "History & trends"),
                                            ("assist", "Fix Assistant (wizard)")]),
    # IP scan + the devices it finds + the asset register, in ONE section (Rakesh, 16 Dec: "scan and devices and
    # inventory is showing same data so merge them with all their data available"). The old separate Inventory
    # section is folded in here: All devices is the live list, Inventory is the saved asset register, and the map /
    # sweep / guests / binding pages all work on the same device set.
    ("devices_s", "Scan, Devices & Inventory", "#1d4ed8", "#dbeafe",
     [("devices", "All devices"), ("inventory", "Inventory"), ("map", "Network map"),
      ("sweep", "Login sweep"), ("guests", "Guests"), ("binding", "IP-MAC binding")]),
    # everything about the CCTV cameras / recorders in one place
    ("cameras_s", "Cameras", "#b45309", "#fef3c7", [("cameras", "Cameras & DVR/NVR")]),
    # Everything about the office PCs / laptops in ONE place (Rakesh, 10 Dec: merge the three sub-menus so each
    # PC's details, its issues and the fix per issue show together). The single "All computers" page is the
    # list + detail view; the old PCs & laptops and PC health sub-pages are folded into it.
    ("computers_s", "Computers", "#0f766e", "#ccfbf1", [("livepcs", "All computers")]),
    # DPDP + government IT-compliance, in one simple place (Rakesh, 16 Dec: "a new menu named compliance... where
    # everything related to dpdp or other govt IT compliance updates available in simple and compact view").
    ("compliance_s", "Compliance", "#9333ea", "#f3e8ff", [("compliance", "DPDP & IT compliance")]),
    ("internet_s", "Internet & Usage", "#047857", "#d1fae5", [("monitor", "Live monitor"), ("usage", "Usage"),
                                                              ("bwplan", "Bandwidth plan"), ("slow", "Slow website?")]),
    # advanced network tools + line tests
    ("nettools_s", "Advanced Network", "#0369a1", "#e0f2fe", [("t_switch", "Switches (SNMP)"),
                                                              ("t_ports", "Port scanner"), ("t_mac", "MAC lookup"),
                                                              ("t_wol", "Wake-on-LAN"), ("t_remote", "Remote access (VPN)"),
                                                              ("t_dns", "DNS test"), ("t_web", "Website check"),
                                                              ("t_speed", "Speed test")]),
    ("pctools_s", "This PC & Wi-Fi", "#a16207", "#fef9c3", [("t_lan", "LAN speed (PC to PC)"),
                                                            ("t_wifi", "Wi-Fi analyzer"), ("t_nic", "Network adapters"),
                                                            ("t_mtu", "MTU finder"), ("t_subnet", "Subnet calculator")]),
    # who is attacking / watching
    ("security_s", "Security", "#7c3aed", "#ede9fe", [("t_login", "Login attempts"),
                                                       ("t_passkey", "Passkey prompts"),
                                                       ("t_watch", "Critical devices")]),
    # block things for the whole network
    ("firewall_s", "Firewall", "#be123c", "#ffe4e6", [("t_guard", "Network guard"),
                                                      ("t_website", "Website firewall")]),
    ("setup_s", "Setup", "#475569", "#e2e8f0", [("setup", "Setup"), ("t_ready", "What is missing"),
                                                ("t_backup", "Config backup & diff"),
                                                ("activate", "Pro / Activate")]),
]

# Pages that need the internet - hidden from the menu in Offline mode. Everything else (scan, cameras, PCs,
# file scanner, usage, fixes, firewall, SNMP, ports, Wake-on-LAN, backups, setup) works offline and stays.
ONLINE_PAGES = {"t_speed", "t_web", "t_dns", "t_remote", "expose", "slow"}

# Offline mode keeps the menu to a handful of sections - the ones you actually use with the internet down:
# find devices, cameras, PCs, and the offline tools/fixes (incl. "What is missing" to install Npcap). Every
# other section is hidden to keep it simple; switch back to Online/Auto to see them all again.
VIEW_CHOICES = ("Table", "List", "Table (all tabs)", "List (all tabs)")

OFFLINE_SECTIONS = ["devices_s", "cameras_s", "computers_s", "ai_s", "setup_s"]

# SIMPLE MODE (the Play Store / Microsoft Store copy): advanced IT tabs that most downloaders never need are hidden
# so the app is compact and easy to understand (Rakesh, 14 Dec). The PAGES still exist (nothing removed), they're
# just not shown in the top menu; an IT user turns the full menu back on in Setup. One codebase, two faces.
SIMPLE_HIDE_SECTIONS = {"nettools_s", "pctools_s", "firewall_s"}


class SectionNav:
    """Two rows of coloured buttons (section, then its pages) above one page area. Pages are created up front
    (page(key) -> frame) and shown with select(key); on_change(key) runs after every switch."""

    def __init__(self, master, on_change=None, mode="auto", on_mode=None, simple=False):
        self.on_change = on_change
        self.on_mode = on_mode
        self.simple = bool(simple)   # Store copy: hide advanced IT tabs (pages still built, just not in the menu)
        self.fam = TH.FAMILY
        modebar = tk.Frame(master, bg=TH.PANEL)
        self.modebar = modebar   # the app packs the scan band before this when on Home (Rakesh, 17 Dec)
        modebar.pack(fill="x", padx=12, pady=(2, 0))
        tk.Label(modebar, text="Mode", bg=TH.PANEL, fg=TH.MUTED, font=(self.fam, 9)).pack(side="left")
        self._mode_var = tk.StringVar(value=mode or "auto")
        ttk.OptionMenu(modebar, self._mode_var, (mode or "auto"), "auto", "online", "offline",
                       command=lambda _=None: self._mode_changed()).pack(side="left", padx=6)
        self._mode_lbl = tk.Label(modebar, text="", bg=TH.PANEL, fg=TH.OK, font=(self.fam, 9))
        self._mode_lbl.pack(side="left", padx=8)
        # Table or list view (nd_view.py): for the page you are on, or for the whole app at once
        # (Rakesh, 30 Nov: "add list and table mode for each menus and tabs ... single current tab or full app").
        self.on_view = None
        tk.Label(modebar, text="View", bg=TH.PANEL, fg=TH.MUTED, font=(self.fam, 9)).pack(side="left", padx=(16, 4))
        self._view_var = tk.StringVar(value="Table")
        self._view_menu = ttk.OptionMenu(modebar, self._view_var, "Table", *VIEW_CHOICES,
                                         command=lambda _=None: self._view_changed())
        self._view_menu.pack(side="left")
        self.top = tk.Frame(master, bg=TH.PANEL)
        self.top.pack(fill="x", padx=12, pady=(2, 0))
        self.strip = tk.Frame(master, height=3, bg="#334155")
        self.strip.pack(fill="x", padx=12)
        self.sub = tk.Frame(master, bg=TH.PANEL)
        self.sub.pack(fill="x", padx=12)
        tk.Frame(master, height=1, bg=TH.LINE).pack(fill="x", padx=12)
        self.body = ttk.Frame(master)
        self.body.pack(fill="both", expand=True, padx=12, pady=(2, 6))   # compact: lists get the space (Rakesh, 17 Dec)
        self.pages, self.labels, self.sec_btn, self.sub_btn = {}, {}, {}, {}
        self.sub_mark = {}
        self.sec_of, self.last = {}, {}
        self.cur, self.cur_sec = None, None
        self._sec_order = [s[0] for s in SECTIONS if not (self.simple and s[0] in SIMPLE_HIDE_SECTIONS)]
        for key, title, col, light, subs in SECTIONS:
            # map every page to its section even for a hidden one, so a direct show_tab() still works; just don't
            # draw the top-menu button for a hidden section in simple mode.
            if self.simple and key in SIMPLE_HIDE_SECTIONS:
                for p, t in subs:
                    self.sec_of[p] = key
                continue
            b = tk.Label(self.top, text=title, font=(self.fam, 10), fg=TH.TEXT, bg=TH.PANEL,
                         padx=10, pady=4, cursor="hand2")
            b.bind("<Button-1>", lambda e, k=key: self.select_section(k))
            b.bind("<Enter>", lambda e, k=key: self._hover(k, True))
            b.bind("<Leave>", lambda e, k=key: self._hover(k, False))
            self.sec_btn[key] = b
            for p, t in subs:
                self.sec_of[p] = key
                self.labels[p] = t
            self.last[key] = subs[0][0]
        # lay the section buttons out with grid so they WRAP to another row when the window is too narrow -
        # otherwise the right-most menus (Setup, Firewall) get clipped with no way to scroll to them.
        self.top.bind("<Configure>", self._reflow)
        self.top.after(80, self._reflow)

    def _view_changed(self):
        """Apply the chosen view. The two "(all tabs)" choices set every page at once."""
        choice = self._view_var.get()
        mode = nd_view.LIST if choice.startswith("List") else nd_view.TABLE
        nd_view.set_mode(mode, None if "all tabs" in choice else (self.cur or ""))
        self._view_var.set("List" if mode == nd_view.LIST else "Table")
        if self.on_view:
            self.on_view()

    def show_view(self):
        """Show the view the page you just opened is using. 9.141 (Rakesh, 28 Dec 16:01
        "same look everywhere if anyone is selected then what is the use for that"): the
        Table/List dropdown only does anything on pages that have a Treeview (Devices,
        Cameras, Computers, Alerts, Usage, ...). On Home / Chat (AI) / Assistant / Setup
        the layout is cards or custom widgets and the dropdown's choice is ignored - which
        looked like a broken control. Hide the dropdown + its 'View' label entirely on
        those pages, show it again the moment the user opens a page that actually uses it."""
        try:
            self._view_var.set("List" if nd_view.mode_for(self.cur or "") == nd_view.LIST else "Table")
        except Exception:  # noqa: BLE001
            pass
        try:
            has_tree = False
            for tv in list(getattr(nd_view, "_trees", []) or []):
                try:
                    if not tv.winfo_exists():
                        continue
                    # walk up the widget tree from the Treeview to find which page it lives in
                    w = tv
                    for _ in range(40):
                        if not w:
                            break
                        if w is self.pages.get(self.cur):
                            has_tree = True; break
                        w = w.master
                    if has_tree:
                        break
                except Exception:
                    continue
            # the 'View' label was packed just before the dropdown; find it by its text
            lbl = None
            try:
                for ch in self._view_menu.master.pack_slaves():
                    if isinstance(ch, tk.Label) and str(ch.cget("text")) == "View":
                        lbl = ch; break
            except Exception:
                lbl = None
            if has_tree:
                try: self._view_menu.pack(side="left")
                except Exception: pass
                if lbl is not None:
                    try: lbl.pack(side="left", padx=(16, 4), before=self._view_menu)
                    except Exception: pass
            else:
                try: self._view_menu.pack_forget()
                except Exception: pass
                if lbl is not None:
                    try: lbl.pack_forget()
                    except Exception: pass
        except Exception:
            pass

    def _hover(self, key, on):
        """A menu button lights up under the pointer, so it reads as a button and not as plain text."""
        b = self.sec_btn.get(key)
        if b is None or key == self.cur_sec:
            return
        b.configure(bg=TH.tint(self.section(key)[2], 0.92) if on else TH.PANEL)

    def _visible_sections(self):
        """Section keys to show as top buttons - the full list online, a short offline set when offline."""
        if self._is_offline():
            return [k for k in OFFLINE_SECTIONS if k in self.sec_btn]
        return list(self._sec_order)

    def _reflow(self, _event=None, force=False):
        width = self.top.winfo_width()
        if width <= 1:
            return
        if not force and getattr(self, "_reflow_w", -1) == width:
            return                      # same width - avoid a Configure feedback loop
        self._reflow_w = width
        vis = self._visible_sections()
        for key in self._sec_order:
            if key not in vis:
                self.sec_btn[key].grid_remove()      # hidden offline
        row = col = used = 0
        for key in vis:
            b = self.sec_btn[key]
            w = b.winfo_reqwidth() + 2
            if used + w > width and col > 0:
                row += 1
                col = used = 0
            b.grid(row=row, column=col, sticky="w", padx=(0, 1), pady=0)
            col += 1
            used += w

    def _reflow_sub(self, _event=None):
        """Wrap the sub-tab cells onto as many rows as needed so no tab name is clipped on a narrow window."""
        cells = getattr(self, "_sub_cells", None)
        if not cells:
            return
        width = self.sub.winfo_width()
        if width <= 1:
            return
        if getattr(self, "_reflow_sub_w", -1) == width:
            return                                  # same width - avoid a Configure feedback loop
        self._reflow_sub_w = width
        # Clear any grid rows/cols left over from a PREVIOUS section's sub-tabs before re-laying out. Without this,
        # a section with 2 rows of sub-tabs (e.g. Fixer AI) left row-1's reserved height behind, so a 1-sub-tab page
        # like Computers showed a grey band between the menu and the list (Rakesh, 17 Dec: white space won't go).
        try:
            self.sub.grid_propagate(True)
            rows_n, cols_n = self.sub.grid_size()[1], self.sub.grid_size()[0]
            for _k, cell in cells:
                cell.grid_forget()
            for r in range(rows_n):
                self.sub.grid_rowconfigure(r, minsize=0, weight=0)
            for c in range(cols_n):
                self.sub.grid_columnconfigure(c, minsize=0, weight=0)
        except Exception:  # noqa: BLE001
            pass
        row = col = used = 0
        for _key, cell in cells:
            w = cell.winfo_reqwidth() + 2
            if used + w > width and col > 0:
                row += 1
                col = used = 0
            cell.grid(row=row, column=col, sticky="w", padx=0, pady=0)
            col += 1
            used += w

    def section(self, key):
        return next(s for s in SECTIONS if s[0] == key)

    def page(self, key):
        """The frame for one page (created once). A PLAIN frame: a long page wraps its own content in
        scroll_area() (Setup, Home ...). Wrapping every page here as well put a scroll area inside a scroll area,
        and the inner one collapsed to Tk's default 265 px - Home and Setup were cut off (4.89 - 4.96)."""
        if key not in self.pages:
            self.pages[key] = ttk.Frame(self.body)
        return self.pages[key]

    def current(self):
        return self.cur

    def set_label(self, key, text):
        self.labels[key] = text
        b = self.sub_btn.get(key)
        if b is not None:
            b.configure(text=f" {text} ")
        if key == "alerts" and "ai_s" in self.sec_btn:  # the open-alert count also on the merged AI section
            n = re.search(r"\((\d+)\)", text)
            self.sec_btn["ai_s"].configure(text=f"AI ({n.group(1)})" if n else "AI")

    def select_section(self, key):
        self.select(self.last.get(key) or self.section(key)[4][0][0])

    def _is_offline(self):
        m = self._mode_var.get()
        if m == "offline":
            return True
        if m == "online":
            return False
        try:
            return not core.online()                      # auto: follow the real connection
        except Exception:  # noqa: BLE001
            return False

    def visible_subs(self, sec_key):
        """A section's pages, hiding internet-only ones when offline, so local work (cameras, PCs, file
        scanner, scan, usage, fixes) stays and internet features drop out of the menu."""
        subs = self.section(sec_key)[4]
        if self._is_offline():
            return [(p, t) for p, t in subs if p not in ONLINE_PAGES]
        return list(subs)

    def _mode_changed(self):
        if self.on_mode:
            self.on_mode(self._mode_var.get())
        self.apply_mode()

    def apply_mode(self):
        off = self._is_offline()
        self._mode_lbl.configure(
            text="offline - only Cameras, Computers, Scan & fixes shown" if off else "online")
        vis_sec = self._visible_sections()
        sec, target = self.cur_sec, self.cur
        if off and (sec not in vis_sec):                  # whole section is now hidden - jump to the first offline one
            sec = vis_sec[0] if vis_sec else sec
            vsubs = self.visible_subs(sec) if sec else []
            target = vsubs[0][0] if vsubs else self.last.get(sec, self.cur)
        elif off and self.cur in ONLINE_PAGES:            # leave a now-hidden sub-page
            vsubs = self.visible_subs(sec) if sec else []
            target = vsubs[0][0] if vsubs else self.cur
        self.cur_sec = None                               # force the sub-bar to rebuild with the filter
        self._reflow(force=True)                          # re-lay the section buttons for the new mode
        if target:
            self.select(target)

    def select(self, key):
        if key not in self.sec_of:
            return
        sec = self.sec_of[key]
        _, _, col, light, subs = self.section(sec)
        if sec != self.cur_sec:
            for k, b in self.sec_btn.items():
                on = k == sec
                b.configure(bg=self.section(k)[2] if on else TH.PANEL, fg="white" if on else TH.TEXT,
                            font=(self.fam, 10, "bold" if on else "normal"))
            self.strip.configure(bg=col)
            for w in self.sub.winfo_children():
                w.destroy()
            self.sub_btn, self.sub_mark = {}, {}
            self._sub_cells = []                     # (key, cell) in order, for wrapping onto 2+ rows when narrow
            self.sub.configure(bg=TH.PANEL)
            for p, _t in self.visible_subs(sec):
                cell = tk.Frame(self.sub, bg=TH.PANEL)
                b = tk.Label(cell, text=self.labels[p], font=(self.fam, 10), bg=TH.PANEL, fg=TH.MUTED,
                             padx=11, pady=3, cursor="hand2")
                b.pack(fill="x")
                mark = tk.Frame(cell, height=3, bg=TH.PANEL)          # the underline of the open page
                mark.pack(fill="x")
                for w in (cell, b):
                    w.bind("<Button-1>", lambda e, k=p: self.select(k))
                self.sub_btn[p] = b
                self.sub_mark[p] = mark
                self._sub_cells.append((p, cell))
            # Lay the sub-tabs out with grid so they WRAP to a second row when the window is too narrow, instead of
            # the right-most tab names being clipped off the window edge (Rakesh, 15 Dec).
            self.sub.bind("<Configure>", self._reflow_sub)
            self._reflow_sub_w = -1
            self.sub.after(1, self._reflow_sub)
            self.cur_sec = sec
        for p, b in self.sub_btn.items():
            on = p == key
            b.configure(fg=col if on else TH.MUTED, font=(self.fam, 10, "bold" if on else "normal"))
            self.sub_mark[p].configure(bg=col if on else TH.PANEL)
        if self.cur and self.cur in self.pages:
            self.pages[self.cur].pack_forget()
        self.page(key).pack(fill="both", expand=True)
        self.cur = key
        self.last[sec] = key
        self.show_view()
        if self.on_change:
            self.on_change(key)


# Pro build: add the advanced-security pages into the existing coloured sections.
if core.IS_PRO:
    _PRO_PAGES = {
        "security_s": [("defense", "Auto-defense"), ("vuln", "Security check"), ("expose", "Internet exposure")],
        "ai_s": [("capture", "Packet capture")],   # Pro packet capture lives in the merged AI menu
        "setup_s": [("accounts", "Users & sign-in"), ("audit", "Audit log"),
                    ("telemetry", "Usage & crash reports")],
    }
    for _s in SECTIONS:
        _s[4].extend(_PRO_PAGES.get(_s[0], []))

PAGE_COLOR = {}            # page key -> its section colour, for colour-headed pages
for _sec in SECTIONS:
    for _pg, _pt in _sec[4]:
        PAGE_COLOR[_pg] = _sec[2]
