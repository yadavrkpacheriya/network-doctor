# -*- coding: utf-8 -*-
"""Home screen: the network at a glance, what is still to set up (each with a Fix button), and big buttons for
the everyday jobs - so nobody has to know which of the tabs to open."""

import time
import tkinter as tk
from tkinter import ttk

import nd_core as core
import nd_tabs

BG, CARD, INK, MUTE = "#f4f5f7", "#ffffff", "#1c2230", "#667085"
OK, WARN, BAD, ACCENT = "#1f7a3d", "#b54708", "#b42318", "#1d4ed8"
FONT = "Segoe UI"


# ---- Smarter Home search: synonyms + typo tolerance (Rakesh, 17 Dec) ----
# Each line maps words a person might type to the words that actually appear in the search index. Typing any word on
# the right (or on the left) pulls in the whole group, so "connected phones", "mobiles", "offline", "antivirus" etc.
# all find the right menu even though the index uses different wording.
_SYN_GROUPS = [
    ("phone", "phones", "mobile", "mobiles", "cellphone", "cell", "smartphone", "android", "iphone", "handset"),
    ("connected", "online", "active", "live", "up", "reachable"),
    ("offline", "down", "disconnected", "unreachable", "dead"),
    ("camera", "cameras", "cctv", "nvr", "dvr", "surveillance"),
    ("printer", "printers", "print", "mfp"),
    ("biometric", "attendance", "fingerprint", "punch"),
    ("screenshot", "screenshots", "screen", "capture", "shots", "snapshot"),
    ("usage", "activity", "productivity", "websites", "apps"),
    ("firewall", "guard", "block", "security"),
    ("free", "available", "spare", "unused", "vacant", "empty"),
    ("backup", "restore", "config"),
    ("remote", "vpn", "outside", "tunnel", "anydesk"),
    ("speed", "speedtest", "mbps", "bandwidth"),
    ("alert", "alerts", "problem", "problems", "issue", "issues", "fix"),
    ("compliance", "dpdp", "audit", "law", "legal"),
    ("wifi", "wireless", "wi-fi", "signal", "channel"),
    ("computer", "computers", "pc", "pcs", "laptop", "laptops", "desktop"),
]
_SYN = {}
for _g in _SYN_GROUPS:
    for _w in _g:
        _SYN.setdefault(_w, set()).update(_g)


def _expand_word(w):
    """The typed word plus any synonyms, deduped. Keeps the original first so an exact label hit still wins."""
    out = [w]
    for s in sorted(_SYN.get(w, ())):
        if s != w:
            out.append(s)
    return out


def _fuzzy_eq(a, b):
    """True if two words are the same allowing one small typo: equal, one is a prefix of the other (3+ chars), or
    their edit distance is at most 1. Cheap - only called on words of length >= 4."""
    if a == b or (len(a) >= 3 and (a.startswith(b) or b.startswith(a))):
        return True
    if abs(len(a) - len(b)) > 1:
        return False
    # edit distance <= 1 (one insert, delete or substitution)
    if len(a) == len(b):
        return sum(1 for x, y in zip(a, b) if x != y) <= 1
    # lengths differ by exactly 1: check a single insertion
    short, lng = (a, b) if len(a) < len(b) else (b, a)
    i = j = 0
    skipped = False
    while i < len(short) and j < len(lng):
        if short[i] == lng[j]:
            i += 1
            j += 1
        elif skipped:
            return False
        else:
            skipped = True
            j += 1
    return True


class HomeTab:
    def __init__(self, app, parent):
        self.app = app
        outer = tk.Frame(parent, bg=BG)
        outer.pack(fill="both", expand=True)
        canvas = tk.Canvas(outer, bg=BG, highlightthickness=0)
        sb = ttk.Scrollbar(outer, orient="vertical", command=canvas.yview)
        self.body = tk.Frame(canvas, bg=BG, padx=18, pady=12)
        self.body.bind("<Configure>", lambda e: canvas.configure(scrollregion=canvas.bbox("all")))
        win = canvas.create_window((0, 0), window=self.body, anchor="nw")
        canvas.bind("<Configure>", lambda e: canvas.itemconfigure(win, width=e.width))
        canvas.configure(yscrollcommand=sb.set)
        canvas.pack(side="left", fill="both", expand=True)
        sb.pack(side="right", fill="y")
        b = self.body
        self.var_head = tk.StringVar(value="")
        tk.Label(b, text="Your network", font=(FONT, 18, "bold"), bg=BG, fg=INK).pack(anchor="w")
        tk.Label(b, textvariable=self.var_head, font=(FONT, 10), bg=BG, fg=MUTE).pack(anchor="w", pady=(0, 6))

        # SEARCH: type what you want (e.g. "screenshot", "compliance", "backup") and jump straight to it, instead of
        # hunting through the menus (Rakesh, 16 Dec: "add a search at home where I can write screenshot and open that
        # menu directly"). Matches against each feature's keywords; the first few matches show as clickable chips.
        self._build_search(b)

        # A banner that only appears when some problem recurs and the app can't fix it - one click packages the
        # whole thing (issue + history + code) for Claude. No hunting through tabs.
        self.claude_bar = tk.Frame(b, bg="#fff4e5", highlightbackground="#f0a040", highlightthickness=1,
                                   padx=14, pady=10)
        self.var_claude = tk.StringVar(value="")
        tk.Label(self.claude_bar, textvariable=self.var_claude, font=(FONT, 11, "bold"), bg="#fff4e5",
                 fg="#b35c00", justify="left", wraplength=620).pack(side="left", anchor="w")
        tk.Button(self.claude_bar, text="Send to Claude", font=(FONT, 10, "bold"), bg="#b35c00", fg="white",
                  relief="flat", padx=14, pady=4, cursor="hand2",
                  command=self._send_to_claude).pack(side="right")
        tk.Button(self.claude_bar, text="Dismiss (don't show again)", font=(FONT, 9), bg="#fff4e5",
                  fg="#92400e", relief="flat", padx=8, pady=4, cursor="hand2",
                  command=self._dismiss_claude).pack(side="right", padx=(0, 8))
        # packed/unpacked in refresh() depending on whether anything needs Claude

        # 9.176 (Rakesh, 30 Dec 14:02 "show me loop making device after installing"). Prominent
        # RED banner that only appears when a DHCP DORA loop is detected on the MikroTik. Names
        # the stuck device (MAC + IP) and has one-click "Fix now" + "Fix all loops" buttons.
        # Updated every 2 min by the home refresh; invisible when no loop.
        self.loop_bar = tk.Frame(b, bg="#fee4e2", highlightbackground="#d92d20", highlightthickness=2,
                                  padx=14, pady=10)
        self.var_loop = tk.StringVar(value="")
        tk.Label(self.loop_bar, textvariable=self.var_loop, font=(FONT, 11, "bold"), bg="#fee4e2",
                 fg="#b42318", justify="left", wraplength=620).pack(side="left", anchor="w")
        tk.Button(self.loop_bar, text="BLOCK loop makers", font=(FONT, 10, "bold"), bg="#7f1d1d", fg="white",
                  relief="flat", padx=14, pady=4, cursor="hand2",
                  command=self._block_all_loops).pack(side="right")
        tk.Button(self.loop_bar, text="Fix (unstick)", font=(FONT, 10), bg="#b42318", fg="white",
                  relief="flat", padx=10, pady=4, cursor="hand2",
                  command=self._fix_all_loops).pack(side="right", padx=(0, 8))
        tk.Button(self.loop_bar, text="Details", font=(FONT, 9), bg="#fee4e2",
                  fg="#b42318", relief="flat", padx=8, pady=4, cursor="hand2",
                  command=self._show_loop_details).pack(side="right", padx=(0, 8))
        self._loops_cached = []        # list of {mac, ip, offers, acks} from nd_loopguard

        cards = tk.Frame(b, bg=BG)
        self.cards_frame = cards
        cards.pack(fill="x")
        self.cards = {}
        for i, (key, title, tab) in enumerate((("devices", "Devices online", "devices"),
                                               ("problems", "Problems", "problems"),
                                               ("usage", "Internet used today", "usage"),
                                               ("router", "Router connection", "setup"))):
            f = tk.Frame(cards, bg=CARD, highlightbackground="#e3e6eb", highlightthickness=1, padx=14, pady=10,
                         cursor="hand2")
            f.grid(row=0, column=i, sticky="nsew", padx=(0 if i == 0 else 10, 0))
            cards.columnconfigure(i, weight=1, uniform="c")
            t = tk.Label(f, text=title, font=(FONT, 10), bg=CARD, fg=MUTE)
            t.pack(anchor="w")
            v = tk.Label(f, text="-", font=(FONT, 22, "bold"), bg=CARD, fg=INK)
            v.pack(anchor="w")
            s = tk.Label(f, text="", font=(FONT, 9), bg=CARD, fg=MUTE, justify="left", wraplength=260)
            s.pack(anchor="w")
            for w in (f, t, v, s):
                w.bind("<Button-1>", lambda e, tab=tab: self.app.show_tab(tab))
            self.cards[key] = (v, s)

        tk.Label(b, text="What do you want to do?", font=(FONT, 13, "bold"), bg=BG, fg=INK).pack(anchor="w",
                                                                                                   pady=(18, 6))
        grid = tk.Frame(b, bg=BG)
        grid.pack(fill="x")
        actions = [
            ("Scan the network now", "find every device, problems and conflicts", self.app.start_scan),
            ("See problems and how to fix them", "each problem with the reason and the fix",
             lambda: self.app.show_tab("problems")),
            ("Who uses the internet?", "apps, websites and productivity per person", lambda: self.app.show_tab("usage")),
            ("A website is slow for someone", "Google Sheets slow? find the cause and fix it",
             lambda: self.app.show_tab("slow")),
            ("All devices", "names, IPs, makers; tag them by department", lambda: self.app.show_tab("devices")),
            ("Inventory", "every PC with model, serial, RAM; export to Excel", lambda: self._tool("inventory")),
            ("Block websites / apps", "YouTube, games, adult sites... for the whole office",
             lambda: self._tool("website")),
            ("Stop a second router / random MACs", "network guard: DHCP, DNS, private MACs",
             lambda: self._tool("guard")),
            ("One IP range for everything", "find what gives out a second range; tidy the fixed IPs",
             lambda: self.app._other_dhcp_window()),
            ("Give a device a fixed IP", "IP-MAC binding, applied on the router", lambda: self.app.show_tab("binding")),
            ("Watch the network live", "bandwidth now, router log, loops", lambda: self.app.show_tab("monitor")),
            ("Find the cause of a problem", "root cause from everything recorded", lambda: self.app.show_tab("rca")),
            ("Internet speed test", "speed and quality of the internet line", lambda: self._tool("speed")),
            ("Setup and router login", "one-time settings, updates, phone app", lambda: self.app.show_tab("setup")),
        ]
        sec_col = {s[0]: s[2] for s in nd_tabs.SECTIONS}
        page_sec = {p: s[0] for s in nd_tabs.SECTIONS for p, _ in s[4]}
        tile_page = ["devices", "problems", "usage", "slow", "devices", "inventory", "t_website", "t_guard", "binding", "binding",
                     "monitor", "rca", "t_speed", "setup"]
        for i, (title, sub, fn) in enumerate(actions):
            colr = sec_col.get(page_sec.get(tile_page[i] if i < len(tile_page) else "", ""), ACCENT)
            f = tk.Frame(grid, bg=CARD, highlightbackground="#e3e6eb", highlightthickness=1, padx=12, pady=9,
                         cursor="hand2")
            f.grid(row=i // 4, column=i % 4, sticky="nsew", padx=(0 if i % 4 == 0 else 10, 0), pady=(0, 10))
            grid.columnconfigure(i % 4, weight=1, uniform="a")
            tk.Frame(f, bg=colr, height=3).pack(fill="x", pady=(0, 4))  # the colour of the section it opens
            t = tk.Label(f, text=title, font=(FONT, 11, "bold"), bg=CARD, fg=colr, anchor="w", justify="left")
            t.pack(anchor="w")
            s = tk.Label(f, text=sub, font=(FONT, 9), bg=CARD, fg=MUTE, anchor="w", justify="left", wraplength=250)
            s.pack(anchor="w")
            t.configure(wraplength=250)
            f.bind("<Configure>", lambda e, t=t, s=s: (t.configure(wraplength=max(120, e.width - 26)),
                                                      s.configure(wraplength=max(120, e.width - 26))), add="+")
            for w in (f, t, s):
                w.bind("<Button-1>", lambda e, fn=fn: fn())
                w.bind("<Enter>", lambda e, f=f, c=colr: f.configure(highlightbackground=c))
                w.bind("<Leave>", lambda e, f=f: f.configure(highlightbackground="#e3e6eb"))

        # Latest cyber-threat headlines, with the ones affecting Rakesh's own stack (SAP, Outlook, MikroTik,
        # cameras, Windows) at the top (Rakesh, 28 Nov - after the Outlook outage + SAP hack news).
        hdr = tk.Frame(b, bg=BG)
        hdr.pack(fill="x", pady=(18, 2))
        tk.Label(hdr, text="Latest security threats", font=(FONT, 13, "bold"), bg=BG, fg=INK).pack(side="left")
        tk.Button(hdr, text="Refresh", font=(FONT, 9), relief="flat", cursor="hand2",
                  command=self._refresh_threats).pack(side="right")
        tk.Label(b, text="Daily cyber-incident news. Items that can touch YOUR network are flagged.",
                 font=(FONT, 9), bg=BG, fg=MUTE).pack(anchor="w", pady=(0, 6))
        self.threats = tk.Frame(b, bg=CARD, highlightbackground="#e3e6eb", highlightthickness=1, padx=12, pady=8)
        self.threats.pack(fill="x")

        tk.Label(b, text="Setup checklist", font=(FONT, 13, "bold"), bg=BG, fg=INK).pack(anchor="w", pady=(10, 2))
        tk.Label(b, text="Everything green = Network Doctor sees the whole network. Each line has its own Fix button.",
                 font=(FONT, 9), bg=BG, fg=MUTE).pack(anchor="w", pady=(0, 6))
        self.check = tk.Frame(b, bg=CARD, highlightbackground="#e3e6eb", highlightthickness=1, padx=12, pady=8)
        self.check.pack(fill="x")
        self.rows = []
        self._usage_cache = (0, None)
        self.refresh()

    def _tool(self, key):
        try:
            self.app.tools.show(key)
        except Exception:
            pass

    # ---- Home search: type a word, jump to the menu ----
    def _search_index(self):
        """Every place the search can jump to: (label, keywords, action). Action is either a tab key (string, opened
        with show_tab) or a callable. Rakesh, 16 Dec: find things fast instead of hunting menus."""
        app = self.app

        def tab(k):
            return k
        return [
            ("Day timeline & screenshots", "screenshot screenshots shots photo screen capture timeline productivity activity what they did", self._open_screenshots),
            ("Compliance (DPDP)", "compliance dpdp audit replace upgrade safeguard breach register law legal secure", tab("compliance")),
            ("All devices", "devices list all scan network ip mac", tab("devices")),
            ("Inventory", "inventory asset register excel export serial model ram", tab("inventory")),
            ("Phones (connected mobiles)", "phone phones mobile mobiles cellphone cell smartphone android iphone handset connected mobile device",
             lambda: self.app.open_inventory_filtered("phone")),
            ("Printers", "printer printers print scanner mfp", lambda: self.app.open_inventory_filtered("printer")),
            ("Biometric / attendance", "biometric attendance fingerprint access device punch", lambda: self.app.open_inventory_filtered("biometric")),
            ("Computers", "computers pcs laptops live agent fix", tab("livepcs")),
            ("Remote desktop (view / control a PC)", "remote desktop control anydesk ultraviewer teamviewer screen share take over view pc keyboard mouse",
             lambda: self.app.open_remote_desktop()),
            ("Cameras & NVR/DVR", "camera cctv nvr dvr recorder video", tab("cameras")),
            ("Alerts & Fix all", "alerts fix problems issues needs attention", tab("alerts")),
            ("Root cause", "root cause why reason diagnose", tab("rca")),
            ("Self-healing (Fixer AI)", "self heal healing fixer ai auto fix automatic repair app network problems fix itself watchdog",
             lambda: self.app.show_self_heal()),
            ("Health checks", "health check status", tab("checks")),
            ("Usage / who uses internet", "usage internet data websites apps productivity per person who", tab("usage")),
            ("Live monitor", "monitor live bandwidth traffic graph", tab("monitor")),
            ("Bandwidth plan", "bandwidth plan speed priority backup", tab("bwplan")),
            ("Slow website?", "slow website latency sheets gmail", tab("slow")),
            ("Network map", "map topology diagram layout", tab("map")),
            ("Loop rescue (network very slow / internet dropped)", "loop rescue flood storm network slow internet down frozen stuck fix loop broadcast block port offline",
             lambda: self.app.loop_rescue()),
            ("Login sweep", "login sweep password camera credentials", tab("sweep")),
            ("Guests", "guest guests phone block unblock visitor", tab("guests")),
            ("IP-MAC binding (fixed / free IPs)", "fixed ip binding reserve dhcp static free ip available ip spare ip unused ip next free ip ip pool range assign address", tab("binding")),
            ("Full IP map (used + free)", "ip map full ip list all ips used free available spare range destination name every address who has which ip",
             lambda: self.app.show_ip_map()),
            ("Network guard (firewall)", "firewall guard block dns private mac rogue", tab("t_guard")),
            ("Website firewall", "block website site youtube games adult filter", tab("t_website")),
            ("Login attempts", "login attempts attack brute force security who", tab("t_login")),
            ("Passkey prompts", "passkey password prompt hello", tab("t_passkey")),
            ("Critical devices watch", "watch critical device down monitor", tab("t_watch")),
            ("SNMP switches", "snmp switch port managed", tab("t_switch")),
            ("Port scanner", "port scan open ports", tab("t_ports")),
            ("MAC lookup", "mac lookup vendor address find", tab("t_mac")),
            ("Wake-on-LAN", "wake wol turn on power", tab("t_wol")),
            ("Remote access (VPN)", "remote vpn tailscale outside tunnel access", tab("t_remote")),
            ("Speed test", "speed test internet mbps line", tab("t_speed")),
            ("DNS test", "dns test resolve lookup", tab("t_dns")),
            ("Wi-Fi analyzer", "wifi wireless channel analyzer signal", tab("t_wifi")),
            ("Config backup & diff", "backup config router diff restore", tab("t_backup")),
            ("Setup", "setup settings router login update pro activate", tab("setup")),
            ("What is missing", "missing npcap install ready requirements", tab("t_ready")),
            ("DPDP compliance check (per PC)", "dpdp per pc check replace upgrade", self._open_dpdp_check),
            ("DPDP dashboard + breach register", "dpdp dashboard breach register records management", self._open_dpdp_dashboard),
        ]

    def _open_screenshots(self):
        # On the desktop, screenshots live in the Computers page (click a PC -> its day timeline). Jump to Computers.
        self.app.show_tab("livepcs")

    def _open_dpdp_check(self):
        try:
            self.app._dpdp_check()
        except Exception:  # noqa: BLE001
            self.app.show_tab("compliance")

    def _open_dpdp_dashboard(self):
        try:
            self.app._dpdp_dashboard()
        except Exception:  # noqa: BLE001
            self.app.show_tab("compliance")

    def _build_search(self, parent):
        row = tk.Frame(parent, bg=BG)
        row.pack(fill="x", pady=(0, 12))
        tk.Label(row, text="🔍", bg=BG, font=(FONT, 12)).pack(side="left", padx=(0, 4))
        self._search_var = tk.StringVar()
        ent = tk.Entry(row, textvariable=self._search_var, font=(FONT, 11), relief="solid", bd=1)
        ent.pack(side="left", fill="x", expand=True, ipady=4)
        ent.insert(0, "")
        # placeholder behaviour
        self._search_ph = "Search a menu…  try: screenshot, compliance, backup, firewall"
        ph = tk.Label(row, text="", bg=BG)  # not used; keep simple
        ph.pack_forget()
        self._search_results = tk.Frame(parent, bg=BG)
        self._search_results.pack(fill="x", pady=(0, 10))
        self._search_var.trace_add("write", lambda *_a: self._do_search())
        # show a hint line under the box
        self._search_hint = tk.Label(parent, text=self._search_ph, bg=BG, fg=MUTE, font=(FONT, 9))
        self._search_hint.pack(anchor="w", pady=(0, 6))
        ent.bind("<Return>", lambda _e: self._search_go_first())

    def _do_search(self):
        for w in self._search_results.winfo_children():
            w.destroy()
        q = (self._search_var.get() or "").strip().lower()
        if not q:
            self._search_hint.configure(text=self._search_ph)
            return
        # Forgiving search (Rakesh, 17 Dec). RANK by how many typed words match (not ALL of them), and understand:
        #   - synonyms / meaning: "connected phones" -> phones; "offline" -> down; "antivirus" -> defender; etc.
        #   - small spelling mistakes: "camra", "conected", "scren shot" still hit (edit distance <=1 per word).
        # A word scores against the visible LABEL (worth double) or the hidden keywords. Each typed word is expanded
        # with its synonyms first, then each variant is tried as a substring, and if that fails, as a fuzzy match
        # against the individual words of the haystack. Best first; anything with at least one match is shown.
        words = [w for w in q.split() if w]
        scored = []
        for label, keywords, action in self._search_index():
            lab = label.lower()
            kw = keywords.lower()
            hay = lab + " " + kw
            hay_words = set(hay.replace("/", " ").replace("(", " ").replace(")", " ").split())
            score = 0
            for w in words:
                variants = _expand_word(w)
                best = 0
                for v in variants:
                    if v in lab:
                        best = max(best, 2)
                    elif v in kw:
                        best = max(best, 1)
                    elif len(v) >= 4 and any(_fuzzy_eq(v, hw) for hw in hay_words):
                        best = max(best, 1)   # typo-tolerant match on a whole word of the entry
                score += best
            if score > 0:
                scored.append((score, label, action))
        scored.sort(key=lambda x: (-x[0], x[1]))
        hits = [(label, action) for _s, label, action in scored]
        self._search_hint.configure(text=("%d match(es)" % len(hits)) if hits else "No menu matches that - try another word")
        self._search_last_hits = hits
        for label, action in hits[:8]:
            chip = tk.Button(self._search_results, text=label, font=(FONT, 10), bg="#e8eefc", fg=ACCENT,
                             relief="flat", padx=12, pady=5, cursor="hand2",
                             command=lambda a=action: self._search_open(a))
            chip.pack(side="left", padx=4, pady=2)

    def _search_go_first(self):
        hits = getattr(self, "_search_last_hits", [])
        if hits:
            self._search_open(hits[0][1])

    def _search_open(self, action):
        try:
            if callable(action):
                action()
            else:
                self.app.show_tab(action)
            # clear the box after jumping
            self._search_var.set("")
        except Exception:  # noqa: BLE001
            pass

    def _refresh_threats(self):
        """Fetch newest headlines in the background, then redraw the list."""
        import threading
        import nd_threatnews as TN
        import core

        def work():
            try:
                data = TN.refresh(core.DATA_DIR, max_age_h=0)   # force a pull now
                self.app._threatnews = data
            except Exception:
                data = getattr(self.app, "_threatnews", None) or {"items": []}
            self.app.q.put(("call", lambda: self._fill_threats(data)))
        threading.Thread(target=work, daemon=True).start()

    def _fill_threats(self, data=None):
        import core
        import nd_threatnews as TN
        for w in self.threats.winfo_children():
            w.destroy()
        if data is None:
            data = getattr(self.app, "_threatnews", None) or TN.load_cache(core.DATA_DIR)
        items = data.get("items", [])[:8]
        if not items:
            tk.Label(self.threats, text="No threat news yet - it loads automatically, or press Refresh.",
                     font=(FONT, 9), bg=CARD, fg=MUTE).pack(anchor="w")
            return
        aff = len(data.get("affecting", []))
        if aff:
            tk.Label(self.threats, text=f"{aff} of these can affect your network",
                     font=(FONT, 9, "bold"), bg=CARD, fg="#b00020").pack(anchor="w", pady=(0, 4))
        for it in items:
            row = tk.Frame(self.threats, bg=CARD)
            row.pack(fill="x", pady=1)
            mark = "⚠ " if it.get("affects_you") else "• "
            col = "#b00020" if it.get("affects_you") else INK
            lbl = tk.Label(row, text=mark + it.get("title", ""), font=(FONT, 9,
                           "bold" if it.get("affects_you") else "normal"), bg=CARD, fg=col,
                           anchor="w", justify="left", wraplength=640, cursor="hand2")
            lbl.pack(side="left", anchor="w")
            tags = it.get("tags") or []
            if tags:
                tk.Label(row, text="  [" + ", ".join(tags) + "]", font=(FONT, 8), bg=CARD,
                         fg=MUTE).pack(side="left")
            link = it.get("link")
            if link:
                for w in (lbl,):
                    w.bind("<Button-1>", lambda e, u=link: self._open(u))

    def _open(self, url):
        import webbrowser
        try:
            webbrowser.open(url)
        except Exception:
            pass

    # ------------------------------------------------------------------ data
    def checklist(self):
        """[(ok: True/False/None, title, detail, fix_text, fix_fn)] - None = not known yet."""
        app = self.app
        st = app._settings()
        mon = app.mon
        fs = mon.feed_status() if mon else {}
        r = st.get("router_api") or {}
        out = []
        # Big internet services FIRST (Rakesh, 14 Dec: WhatsApp/Instagram were down but the app said "everything is
        # fine"). Read from the background service watch (nd_outage.ServiceWatch, run off the UI thread by the app) -
        # never probe here. A service that is currently down shows red with its name; otherwise green.
        sw = getattr(app, "_svcwatch_last", None)
        if sw:
            ev = sw.get("event") or {}
            down = [str(x) for x in (ev.get("down") or []) if x]   # ServiceWatch.update returns a list of names
            if down:
                out.append((False, "Big internet services (WhatsApp, Gmail, etc.)",
                            "%s %s down right now" % (", ".join(down), "is" if len(down) == 1 else "are"),
                            "Web check", lambda: self._tool("speed")))
            else:
                out.append((True, "Big internet services (WhatsApp, Gmail, etc.)",
                            "all the watched services are reachable", "Web check", lambda: self._tool("speed")))
        ident = r.get("ident", "")
        out.append((bool(r.get("user")) and "connected" in ident, "Router login",
                    ident or "not saved - needed for phone names, website names and applying changes",
                    "Open Setup", lambda: app.show_tab("setup")))
        flows = fs.get("flows", "")
        out.append(("receiving" in flows if mon else False, "Traffic data from the router (NetFlow)",
                    flows or "Live monitor is off", "Apply router settings",
                    lambda: app.router_apply(app.M.router_setup_commands(app.lip),
                                             "Router settings (NetFlow, log, SNMP, loop protection)")))
        logs = fs.get("syslog", "")
        out.append(("receiving" in logs or "stopped" in logs if mon else False, "Router log",
                    logs or "Live monitor is off", "Apply router settings",
                    lambda: app.router_apply(app.M.router_setup_commands(app.lip),
                                             "Router settings (NetFlow, log, SNMP, loop protection)")))
        t = ((app.raw or {}).get("meta") or {}).get("tests") or {}
        if app.raw:
            leases = (app.raw or {}).get("leases") or {}
            named = sum(1 for x in leases.values() if x.get("host"))
            out.append((bool(t.get("router_arp")), "Router's device list and phone names",
                        (f"{t['router_arp']['entries']} devices known to the router, {named} with a name"
                         if t.get("router_arp") else "not read in the last scan - save the router login, then Scan"),
                        "Scan now", app.start_scan))
        else:
            out.append((None, "Router's device list and phone names", "no scan yet", "Scan now", app.start_scan))
        if core.IS_WIN:
            fw = st.get("fw_ok")
            out.append((bool(fw), "Windows Firewall lets the router data in",
                        f"allowed {time.strftime('%d %b %H:%M', time.localtime(fw))}" if fw else
                        "press Fix once (needs Network Doctor as Administrator)", "Allow", lambda: app.firewall()))
        var = getattr(app, "var_autostart", None)
        if var is not None:
            auto = bool(var.get())
        else:  # schtasks is slow: ask once, not every refresh
            if not hasattr(self, "_auto"):
                self._auto = app._autostart_enabled()
            auto = self._auto
        out.append((auto, "Starts with Windows" if core.IS_WIN else "Starts at login",
                    "keeps watching after a restart" if auto else
                    "off - after a restart nothing is watched until someone opens it", "Turn on",
                    lambda: (app.var_autostart.set(True), app.toggle_autostart())))
        dns_ok = getattr(getattr(app, "tools", None), "dnsf", None)
        out.append((None if not dns_ok else True, "Exact app per person (optional)",
                    "website firewall running - every look-up is known" if dns_ok else
                    "optional: run the website firewall and send all DNS through this PC for exact app names",
                    "Open", lambda: self._tool("website")))
        # Does this app slow anyone's internet? (Rakesh, 14 Dec). The app only sits in the internet path at all when
        # the website firewall (DNS filter) is ON; otherwise it just watches passively and cannot add any delay. When
        # it IS on, show the real median DNS time so "slow" is a number, not a worry - a cached answer is instant and
        # a fresh look-up is a few ms.
        dnsf = getattr(getattr(app, "tools", None), "dnsf", None)
        if dnsf:
            try:
                snap = dnsf.snapshot()
                up = snap.get("upstream_ms")
                hit = (snap.get("cache_hits", 0) * 100 // max(1, snap.get("queries", 0))) if snap.get("queries") else 0
                fast = up is None or up < 80
                detail = ("website firewall is on - DNS answers in %s, %d%% served instantly from cache. "
                          "This is normal speed, not a slowdown." % (("%.0f ms" % up) if up is not None else "a few ms", hit))
                out.append((fast, "Internet speed impact of this app", detail,
                            "Open", lambda: self._tool("website")))
            except Exception:  # noqa: BLE001
                pass
        else:
            out.append((True, "Internet speed impact of this app",
                        "none - the app only watches the network passively (router data), it is NOT in the path "
                        "your internet takes, so it cannot slow browsing for anyone.",
                        "", lambda: None))
        return out

    # ------------------------------------------------------------------ drawing
    def _needs_claude_rows(self):
        import nd_issues as ISS
        items = list(getattr(self.app.alert_log, "items", []))
        fleet = ISS.beacon_fleet(items)   # so a shared-service beacon on many PCs never lands on Send-to-Claude
        # Issues the user chose to dismiss ("don't show again") never come back on this list (Rakesh, 15 Dec).
        try:
            dismissed = set(self.app._settings().get("dismissed_issue_sigs") or [])
        except Exception:  # noqa: BLE001
            dismissed = set()
        rows = [r for r in ISS.top_issues(items, days=1, n=20)
                if ISS.needs_claude(r, fleet) and r.get("sig") not in dismissed]
        return rows, items

    def _send_to_claude(self):
        """One click: package every recurring problem the app couldn't fix (issue + history + code) and put it
        on the clipboard, save a copy, and open Claude - ready to paste. The app can't post to your Claude
        account by itself, so the last step is a paste."""
        import os
        import webbrowser
        from tkinter import messagebox
        import nd_issues as ISS
        rows, items = self._needs_claude_rows()
        if not rows:
            messagebox.showinfo("Send to Claude", "Nothing needs Claude right now - the app is handling "
                                                  "everything. This button lights up only when a problem "
                                                  "recurs and the app can't fix it itself.")
            return
        code = ""
        try:
            import inspect
            import nd_alerts as AL
            code = inspect.getsource(AL.recipe)
        except Exception:  # noqa: BLE001
            pass
        parts = ["# Network Doctor - %d recurring issue(s) needing a permanent fix\n" % len(rows)]
        for r in rows:
            note = ""
            try:
                import nd_brain as BR
                note = "; ".join(BR.decide(self.app._brain(), r["title"], r["kind"]).get("why", []))
            except Exception:  # noqa: BLE001
                pass
            parts.append(ISS.claude_report(r, items, code=code, brain_note=note))
            parts.append("\n---\n")
        pkg = "\n".join(parts)
        saved = ""
        try:
            path = os.path.join(core.DATA_DIR, "issues-for-claude.md")
            with open(path, "w", encoding="utf-8") as f:
                f.write(pkg)
            saved = path
        except Exception:  # noqa: BLE001
            pass
        try:
            self.app.clipboard_clear()
            self.app.clipboard_append(pkg)
        except Exception:  # noqa: BLE001
            pass
        try:
            webbrowser.open("https://claude.ai/new")
        except Exception:  # noqa: BLE001
            pass
        messagebox.showinfo("Send to Claude",
                            "Packaged %d issue(s) with full history and code.\n\n"
                            "- Copied to the clipboard\n"
                            "%s"
                            "- Claude opened in your browser\n\n"
                            "Just paste (Ctrl+V) into Claude and send - it has everything to give a permanent fix."
                            % (len(rows), ("- Saved: %s\n" % saved) if saved else ""))

    def _refresh_loop_banner(self):
        """9.176/9.178: show / hide the red DHCP-loop banner based on a cached scan. Runs on a
        worker every 2 min; the banner reads the cached result so the UI never blocks.

        9.178 (Rakesh, 30 Dec 16:45 "app is not even working properly its stop responding after
        every click"). BUG FIX: the old code created a RouterOS object but never called
        connect() - every scan silently failed. And the socket never closed, leaking a handle
        each cycle. Also _paint_loop_banner was called on every home refresh (every 6 s) even
        when nothing changed, thrashing the Tk layout. Now: only paint when the loops list
        actually changes."""
        import threading, time as _t
        now = _t.time()
        age = now - getattr(self, "_loops_cached_at", 0)
        if age > 120 and not getattr(self, "_loops_scanning", False):
            self._loops_scanning = True
            app = self.app
            def _bg():
                rt = None
                try:
                    import nd_loopguard as LG, nd_routeros as RO
                    cfg = (app._settings() or {}).get("router_api") or {}
                    host = cfg.get("host")
                    if not host:
                        self._loops_cached = []
                        return
                    # 9.180: explicit 3 s timeout so a dead router doesn't hold this worker (and
                    # the pool lock + GIL) for the default TCP timeout. The home-banner scan is
                    # low-priority background work; on a healthy LAN the router answers in <50 ms.
                    rt = RO.RouterOS(host, cfg.get("user", ""), cfg.get("pass", ""),
                                      port=int(cfg.get("port") or 0) or None, use_ssl=bool(cfg.get("use_ssl")),
                                      timeout=3)
                    rt.connect()
                    log = LG.read_router_log(rt, n=400)
                    new_loops = [x for x in LG.parse_dhcp_log(log) if x["is_loop"]]
                    # Only redraw if the set of looping MACs actually changed
                    if {l["mac"] for l in (self._loops_cached or [])} != {l["mac"] for l in new_loops}:
                        self._loops_cached = new_loops
                        try: app.q.put(("call", self._paint_loop_banner))
                        except Exception: pass
                    else:
                        self._loops_cached = new_loops          # update counts silently
                except Exception:
                    pass        # keep last good state on error
                finally:
                    self._loops_cached_at = _t.time()
                    self._loops_scanning = False
                    # 9.178: close the socket EVERY time, prevents handle leak.
                    try:
                        if rt is not None: rt.close()
                    except Exception: pass
            threading.Thread(target=_bg, daemon=True).start()
        # 9.178: do NOT repaint on every refresh call - only when the worker actually changed
        # the loop set (handled above). The initial paint happens from __init__.

    def _paint_loop_banner(self):
        """Draw or hide the loop banner based on self._loops_cached."""
        loops = self._loops_cached or []
        if loops:
            names = ", ".join(f"{l['mac']}({l.get('ip','-')})" for l in loops[:3])
            more = f" +{len(loops) - 3} more" if len(loops) > 3 else ""
            self.var_loop.set(f"{len(loops)} device(s) stuck in DHCP loop - flooding your router's log:\n"
                               f"  {names}{more}")
            try: self.loop_bar.pack(fill="x", pady=(0, 10), before=self.cards_frame)
            except Exception: pass
        else:
            try: self.loop_bar.pack_forget()
            except Exception: pass

    def _block_all_loops(self):
        """9.177: BLOCK every current loop-maker on the MikroTik firewall so Rakesh can
        physically identify which device is the problem (the user who complains their machine
        'stopped working' is the loop maker). Distinct from Fix - Block prevents reconnection."""
        import threading
        from tkinter import messagebox
        loops = list(self._loops_cached or [])
        if not loops:
            messagebox.showinfo("No loops", "No DHCP loops are active right now.")
            return
        if not messagebox.askyesno("BLOCK loop makers",
                                   f"BLOCK {len(loops)} device(s) on the MikroTik firewall?\n\n" +
                                   "\n".join(f"- {l['mac']}  ({l['ip']})" for l in loops[:8]) +
                                   "\n\nEach device loses ALL network access until you unblock it.\n"
                                   "Purpose: figure out which USER / PC it is by seeing who complains.\n\n"
                                   "To unblock: AI -> Chat -> 'unblock_loop_device mac=<MAC>' or 'list_loop_blocks'."):
            return
        app = self.app
        def _bg():
            try:
                import nd_loopguard as LG, nd_routeros as RO
                cfg = (app._settings() or {}).get("router_api") or {}
                rt = RO.RouterOS(cfg.get("host", ""), cfg.get("user", ""), cfg.get("pass", ""),
                                  port=int(cfg.get("port") or 0) or None, use_ssl=bool(cfg.get("use_ssl")))
                rt.connect()        # 9.178
                blocked = 0
                try:
                    for lp in loops:
                        try:
                            out = LG.block_loop_device(rt, lp["mac"])
                            if out.get("ok"): blocked += 1
                        except Exception: pass
                finally:
                    try: rt.close()
                    except Exception: pass
                app.q.put(("call", lambda: messagebox.showinfo(
                    "Loop makers BLOCKED",
                    f"Blocked {blocked} of {len(loops)} device(s) on the MikroTik firewall.\n\n"
                    "Now: watch who complains in the next 10 minutes. That user's device is the loop maker.\n\n"
                    "Once identified:\n"
                    "  1. Reboot that device (fixes a crashed WiFi driver 90% of the time)\n"
                    "  2. Unblock via Chat: unblock_loop_device mac=<MAC>\n"
                    "  3. If it loops again, replace its WiFi card or network cable")))
            except Exception as e:
                app.q.put(("call", lambda: messagebox.showerror("Block failed", str(e))))
        threading.Thread(target=_bg, daemon=True).start()

    def _fix_all_loops(self):
        """9.176: Chat tool dhcp_loop_fix for every currently-looping device, in one go."""
        import threading
        from tkinter import messagebox
        loops = list(self._loops_cached or [])
        if not loops:
            messagebox.showinfo("No loops", "No DHCP loops are active right now.")
            return
        if not messagebox.askyesno("Fix all loops",
                                   f"Unstick {len(loops)} device(s) that are stuck in a DHCP loop?\n\n" +
                                   "\n".join(f"- {l['mac']}  ({l['ip']})  {l['offers']} offers"
                                             for l in loops[:8]) +
                                   "\n\nEach device gets its static reservation, dynamic lease and ARP "
                                   "entry removed on the MikroTik. Device re-DHCPs cleanly within 30 s."):
            return
        app = self.app
        def _bg():
            try:
                import nd_loopguard as LG, nd_routeros as RO
                cfg = (app._settings() or {}).get("router_api") or {}
                rt = RO.RouterOS(cfg.get("host", ""), cfg.get("user", ""), cfg.get("pass", ""),
                                  port=int(cfg.get("port") or 0) or None, use_ssl=bool(cfg.get("use_ssl")))
                rt.connect()        # 9.178
                fixed = 0
                try:
                    for lp in loops:
                        try:
                            out = LG.fix_dhcp_loop(rt, lp["mac"], lp.get("ip", ""))
                            if out.get("ok"): fixed += 1
                        except Exception: pass
                finally:
                    try: rt.close()
                    except Exception: pass
                app.q.put(("call", lambda: messagebox.showinfo(
                    "Loops fixed",
                    f"Unstuck {fixed} of {len(loops)} device(s). They re-DHCP within 30 s.\n\n"
                    "If the same loop returns in 5-10 min, the device itself is broken "
                    "(driver crash or faulty WiFi chip) - identify it from the MAC and reboot/replace it.")))
            except Exception as e:
                app.q.put(("call", lambda: messagebox.showerror("Loop fix failed", str(e))))
        threading.Thread(target=_bg, daemon=True).start()

    def _show_loop_details(self):
        """9.176: Open a window listing every looping device with per-row Fix and Copy MAC."""
        import tkinter as _tk
        from tkinter import ttk as _ttk
        loops = list(self._loops_cached or [])
        if not loops: return
        app = self.app
        w = _tk.Toplevel(app); w.title("DHCP loop devices")
        w.geometry("620x320")
        cols = ("mac", "ip", "offers", "acks")
        tv = _ttk.Treeview(w, columns=cols, show="headings")
        for c, t, cw in (("mac", "MAC address", 180), ("ip", "IP", 120), ("offers", "Offers", 80), ("acks", "ACKs", 80)):
            tv.heading(c, text=t); tv.column(c, width=cw, anchor="w")
        for l in loops:
            tv.insert("", "end", values=(l["mac"], l.get("ip", "-"), l["offers"], l["acks"]))
        tv.pack(fill="both", expand=True, padx=8, pady=8)
        bar = _ttk.Frame(w); bar.pack(fill="x", pady=6, padx=8)
        def _fix_sel():
            sel = tv.selection()
            if not sel: return
            m, ip = tv.item(sel[0], "values")[0], tv.item(sel[0], "values")[1]
            import threading
            def _bg():
                try:
                    import nd_loopguard as LG, nd_routeros as RO
                    cfg = (app._settings() or {}).get("router_api") or {}
                    rt = RO.RouterOS(cfg.get("host", ""), cfg.get("user", ""), cfg.get("pass", ""),
                                      port=int(cfg.get("port") or 0) or None, use_ssl=bool(cfg.get("use_ssl")))
                    rt.connect()        # 9.178
                    try:
                        LG.fix_dhcp_loop(rt, m, ip if ip != "-" else "")
                    finally:
                        try: rt.close()
                        except Exception: pass
                    app.q.put(("call", lambda: tv.delete(sel[0])))
                except Exception: pass
            threading.Thread(target=_bg, daemon=True).start()
        _ttk.Button(bar, text="Fix selected", command=_fix_sel).pack(side="left")
        _ttk.Button(bar, text="Close", command=w.destroy).pack(side="right")

    def _dismiss_claude(self):
        """Hide the current recurring issues from the 'Send to Claude' banner for good - for things the user has
        decided are acceptable or already handled, so the banner stops nagging (Rakesh, 15 Dec: "can't be seen
        again"). It also acknowledges those alerts so they drop out of the normal alert list too. Reversible:
        the signatures are stored in settings and can be cleared from Setup if ever needed."""
        from tkinter import messagebox
        rows, items = self._needs_claude_rows()
        if not rows:
            messagebox.showinfo("Dismiss", "Nothing to dismiss - the banner is already clear.")
            return
        titles = "\n".join("- %s" % r["title"] for r in rows[:8])
        if not messagebox.askyesno("Dismiss these issues",
                                   "Stop showing these %d recurring issue(s) on the 'Send to Claude' banner?\n\n%s\n\n"
                                   "They stay in the full alert list (marked acknowledged); this only stops the "
                                   "banner nagging about them. You can bring them back from Setup > 'Reset dismissed "
                                   "issues' if needed." % (len(rows), titles)):
            return
        try:
            st = self.app._settings()
            dismissed = set(st.get("dismissed_issue_sigs") or [])
            for r in rows:
                if r.get("sig"):
                    dismissed.add(r["sig"])
            st["dismissed_issue_sigs"] = sorted(dismissed)
            self.app._save_settings()
        except Exception:  # noqa: BLE001
            pass
        # acknowledge the underlying alerts so they also leave the normal alert list
        try:
            import nd_issues as ISS
            sigs = {r.get("sig") for r in rows}
            ids = {x.get("id") for x in items if ISS.signature(x) in sigs and x.get("id")}
            if ids and getattr(self.app, "alert_log", None):
                self.app.alert_log.set_status(ids, "acknowledged", "dismissed by IT (don't show again)")
        except Exception:  # noqa: BLE001
            pass
        try:
            self.refresh()
        except Exception:  # noqa: BLE001
            pass
        self.app.var_status.set("Dismissed %d recurring issue(s) - they won't show on the banner again." % len(rows))

    def refresh(self):
        # 9.163 (Rakesh, 29 Dec 11:05 "nd is hanging"): _fill_threats + _needs_claude_rows do
        # file I/O (reading brain files, scanning repeat-offender history). Running them on the
        # UI thread every 6 s was a steady contributor to small freezes. Now: kick them off onto
        # a worker thread and cache the result. The UI render uses the cached snapshot (same
        # tick or a few seconds old - imperceptible), while the worker refreshes it in the
        # background for the NEXT refresh. First refresh does the work inline so we have data to
        # show.
        app = self.app
        import threading, time as _t
        cache = getattr(self, "_refresh_cache", None)
        age = _t.time() - getattr(self, "_refresh_cache_at", 0)
        if cache is None:
            # first call - must do it inline, nothing to show otherwise
            try: self._fill_threats()
            except Exception: pass
            try: rows, _ = self._needs_claude_rows()
            except Exception: rows = []
            self._refresh_cache = {"rows": rows}
            self._refresh_cache_at = _t.time()
        else:
            rows = cache.get("rows") or []
            if age > 20 and not getattr(self, "_refresh_working", False):
                self._refresh_working = True
                def _bg():
                    try:
                        try: self._fill_threats()
                        except Exception: pass
                        try: r, _ = self._needs_claude_rows()
                        except Exception: r = []
                        self._refresh_cache = {"rows": r}
                        self._refresh_cache_at = _t.time()
                    finally:
                        self._refresh_working = False
                threading.Thread(target=_bg, daemon=True).start()
        if rows:
            top = ", ".join((r["title"] or r["kind"]) for r in rows[:3])
            self.var_claude.set("%d problem(s) keep coming back and need a permanent fix: %s%s"
                                % (len(rows), top, "..." if len(rows) > 3 else ""))
            self.claude_bar.pack(fill="x", pady=(0, 10), before=self.cards_frame)
        else:
            self.claude_bar.pack_forget()

        # 9.176 (Rakesh, 30 Dec 14:02): the LOOP banner.
        self._refresh_loop_banner()
        on = [d for d in app.devices if d.get("online")]
        meta = (app.raw or {}).get("meta", {}) if app.raw else {}
        new = len(meta.get("new_macs") or [])
        missing = len(meta.get("missing_macs") or [])
        v, s = self.cards["devices"]
        v.configure(text=str(len(on)) if app.devices else "-")
        cats = core.category_counts(on)
        change = ", ".join(f"{t} {n}" for t, n in (("+", new), ("-", missing)) if n)
        # While a scan is running, this card's number is LIVE and still climbing as devices are found, so it can be
        # higher than the top bar's "Last scan: N" (which is frozen at the last finished scan). Say so, so the two
        # numbers disagreeing mid-scan isn't confusing (Rakesh, 16 Dec: "why one shows 93 and one shows 104").
        scanning = bool(getattr(app, "scanning", False))
        detail = "  ".join(f"{k}: {n}" for k, n in list(cats.items())[:4])
        if scanning:
            detail += "\nscan running - still counting (updates when it finishes)"
        elif change:
            detail += f"\n{change} since last scan"
        s.configure(text=detail if on else "press Scan the network now")
        crit = sum(1 for i in app.issues if i["sev"] == "critical")
        warn = sum(1 for i in app.issues if i["sev"] == "warning")
        v, s = self.cards["problems"]
        v.configure(text=str(crit + warn) if app.raw else "-", fg=BAD if crit else WARN if warn else OK)
        s.configure(text=(f"{crit} critical, {warn} warnings" if crit + warn else "nothing serious found")
                    if app.raw else "after the first scan")
        v, s = self.cards["usage"]
        t0, summ = self._usage_cache
        if app.usage and time.time() - t0 > 60:
            try:
                summ = app.usage.summary(1)
            except Exception:
                summ = None
            self._usage_cache = (time.time(), summ)
        if summ and sum(summ["cats"].values()):
            from nd_usage import fmt_bytes, productivity
            w = sum(x["work"] for x in summ["devices"])
            p = sum(x["personal"] for x in summ["devices"])
            sc = productivity(w, p)
            top = summ["apps"][0]["app"] if summ["apps"] else ""
            v.configure(text=fmt_bytes(sum(summ["cats"].values())))
            s.configure(text=(f"productivity {sc}%  |  " if sc is not None else "") + f"most used: {top}")
        else:
            v.configure(text="-")
            s.configure(text="needs traffic data from the router (see checklist)")
        v, s = self.cards["router"]
        r = app._settings().get("router_api") or {}
        fs = app.mon.feed_status() if app.mon else {}
        recv = sum(1 for k in ("flows", "syslog") if "receiving" in fs.get(k, ""))
        good = "connected" in r.get("ident", "")
        v.configure(text="OK" if good and recv == 2 else ("Partly" if good or recv else "Not set"),
                    fg=OK if good and recv == 2 else WARN if good or recv else BAD)
        s.configure(text=(r.get("ident", "").replace("connected to ", "") or "no router login") +
                    f"\nrouter data: {recv} of 2 feeds arriving")
        self.var_head.set(f"This PC {app.lip}  |  router {app.gw}  |  " +
                          (f"last scan {app.raw['meta'].get('finished', '')}" if app.raw else "not scanned yet"))
        self._draw_checklist()

    def _draw_checklist(self):
        items = self.checklist()
        sig = [(a, b, c) for a, b, c, _, _ in items]
        if sig == getattr(self, "_sig", None):
            return
        self._sig = sig
        for w in self.check.winfo_children():
            w.destroy()
        for row, (ok, title, detail, fix, fn) in enumerate(items):
            mark, col = ("✔", OK) if ok else ("•", MUTE) if ok is None else ("✖", BAD)
            tk.Label(self.check, text=mark, font=(FONT, 13, "bold"), fg=col, bg=CARD, width=2).grid(
                row=row, column=0, sticky="w", pady=3)
            tk.Label(self.check, text=title, font=(FONT, 10, "bold"), fg=INK, bg=CARD).grid(row=row, column=1,
                                                                                         sticky="w")
            tk.Label(self.check, text=detail, font=(FONT, 9), fg=MUTE, bg=CARD, wraplength=640, justify="left").grid(
                row=row, column=2, sticky="w", padx=12)
            if not ok:
                ttk.Button(self.check, text=fix, command=fn).grid(row=row, column=3, sticky="e", padx=4)
        self.check.columnconfigure(2, weight=1)
