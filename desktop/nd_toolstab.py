# -*- coding: utf-8 -*-
"""Network Doctor - the Tools tab: everyday network-engineer tools in one place."""

import concurrent.futures as cf
import ipaddress
import json
import os
import queue
import re
import statistics
import threading
import time
import tkinter as tk
import webbrowser
from tkinter import ttk, messagebox, simpledialog, filedialog

import nd_core as core
import nd_dnsfilter as DF
import nd_monitor as M
import nd_net as NT
import nd_plugins
import nd_snmp
import nd_passkey as PK
import nd_pchealth as PH
import nd_progress as PG
import nd_pcreport as PR
import nd_rescue as RES
import nd_carve as CRV
import nd_tabs
import nd_theme
import nd_theme as TH
import nd_tools as T
import nd_endpoint as EP

APP = "Network Doctor"


# ------------------------------------------------------------------ website firewall / DNS name learning
# Shared between the Tools tab's manual "Start firewall" button (one DnsFilter, stops when the page/app closes)
# and the persistent one Setup can keep running across restarts (NetworkDoctor.py's App.dnsfilter) - both load
# and build from the exact same settings file, so turning one on shows the other's state too.
def fw_load():
    try:
        with open(DF.SETTINGS, encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return {}


def fw_save(cfg):
    try:
        os.makedirs(core.DATA_DIR, exist_ok=True)
        with open(DF.SETTINGS, "w", encoding="utf-8") as fh:
            json.dump(cfg, fh, indent=1)
    except OSError:
        pass


def build_dns_filter(cfg=None):
    """A DnsFilter ready to .start(), built from the saved website-firewall settings (categories downloaded,
    blocked/allowed lists, safe search) - or sane defaults if nothing was ever saved."""
    cfg = cfg if cfg is not None else fw_load()
    blocked = set(cfg.get("blocked", []))
    for key in cfg.get("categories", ["ads", "adult", "gambling"]):
        try:
            blocked |= DF.load_category(key)
        except Exception:
            pass
    return DF.DnsFilter(blocked=blocked, allowed=cfg.get("allowed", []), safe_search=cfg.get("safe_search", True))


TOOLS = [
    ("login", "Login attempts (brute force)",
     "Who tried to log in and failed, on every PC that runs the agent - the account, how many tries, and whether "
     "it came from a device on your network or from an outside (internet) IP. Reads Windows' own failed-logon log "
     "(Event ID 4625). An attempt from an outside IP raises an alert on its own."),
    ("pchealth", "PC health (what the agent found and fixed on each PC)",
     "Every PC running the agent checks itself a few times a day: a device with no working driver, a disk "
     "nearly full or reporting a fault, a Windows update waiting days for a restart, Windows Update switched "
     "off. Once a week, while nobody is using the PC, the agent also tidies it up by itself - old temporary "
     "files, Windows Update leftovers, the component store, the DNS cache, a driver re-scan, and a Windows "
     "repair if Windows reports damage. It never empties the Recycle Bin, closes a program or restarts a PC; "
     "those stay with 'Fix my PC', where somebody is watching."),
    ("passkey", "Passkey prompts (who asks for your sign-in keys)",
     "Windows shows a 'Sign in with a passkey' box when a program asks to use the key for a website account. "
     "A browser you are typing in is normal; a background program or a remote-control tool asking for your "
     "Google (or bank, or Microsoft) passkey is not - approving one hands over that account. This page lists "
     "every request on this PC and on every PC running the agent: which program, which website, when, how "
     "often and how it ended. Anything that is not an ordinary browser raises an alert by itself."),
    ("rescue", "Disk rescue (a drive that stopped working)",
     "A disk that died mid-format, shows as RAW, or vanished from Windows. Works in the only order that "
     "keeps your files: look (read-only) - copy the whole disk to an image, skipping bad spots - pull the "
     "photos and documents out of that image - and only then, on purpose, make the disk usable again. If "
     "the disk is not answering at all it runs every revive software can try, in order, and tells you "
     "honestly when the problem has stopped being a software one."),
    ("watch", "Critical devices (alert if down)",
     "Ping the devices the office cannot work without (router, server, ERP PC, DVR, switches) every 30 seconds. "
     "If one stops answering for about 1.5 minutes you get a pop-up, a sound and a line in the health log."),
    ("speed", "Internet speed and quality",
     "Public IP and ISP, ping / jitter / loss to the router and the internet, download and upload speed, and latency "
     "while the line is busy (bufferbloat). Uses the Cloudflare speed-test servers."),
    ("switch", "Switch / router details (SNMP, any brand)",
     "Reads a managed switch or router of any brand over SNMP: model, uptime, every port with its speed, traffic "
     "and errors, LLDP neighbours, which device is plugged into which port, live traffic with a loop finder, and "
     "port off / on / restart / rename."),
    ("website", "Website firewall (block sites for the whole network)",
     "Blocks ads, adult sites, gambling, social media, video or games - or your own list - for every phone, PC and TV "
     "on the network, with nothing to install on them. Shows which device tried to open what."),
    ("guard", "Network guard (rogue router, DNS, random MACs)",
     "Stops a second router from handing out its own IP / DNS, sends every DNS question through the office router "
     "(or this PC's website firewall), and blocks phones / laptops that hide behind a randomized MAC - so each "
     "device keeps one identity and one history. Applied on a MikroTik directly (router login in Setup) or as "
     "commands to paste."),
    ("ports", "Port scanner",
     "Which services a device offers (open TCP ports), with what each one is and the risky ones marked."),
    ("dns", "DNS lookup / DNS server test",
     "Look up any record (A, MX, TXT, PTR...) on any DNS server, or compare the router's, the ISP's and public DNS "
     "servers for speed, failures and hijacking."),
    ("web", "Website / server check",
     "Is a web server, ERP, router page or camera web page up? DNS, connect, TLS and answer times, and when its "
     "certificate expires."),
    ("remote", "Remote access (VPN) readiness - am I behind CGNAT?",
     "Before blaming Tailscale/WireGuard for a slow, relayed remote connection: checks whether your ISP gives "
     "this office its own public IP, or shares one address between many customers (CGNAT) - if it's CGNAT, no "
     "router setting (port-forward, UPnP, even a brand-new VPN) can ever make a direct connection; only your "
     "ISP can fix that."),
    ("lan", "LAN speed test (PC to PC)",
     "Real speed through the cables and switches between this PC and another PC running Network Doctor. Finds "
     "100 Mbps cables and slow switches."),
    ("wifi", "Wi-Fi analyzer",
     "Nearby Wi-Fi networks, channels, signal and security, the least crowded channel, and the signal of this PC."),
    ("nic", "This PC's network adapters",
     "Link speed (1 Gbps / 100 Mbps), duplex, packet errors, DHCP / IP and MTU of every network card in this PC."),
    ("mtu", "MTU finder",
     "Largest packet that passes without being split - finds PPPoE / VPN problems where some websites hang."),
    ("subnet", "Subnet calculator",
     "Network, mask, wildcard, broadcast and host range for any address, and how to split it."),
    ("wol", "Wake-on-LAN",
     "Switch on a PC that is off, from here (Wake-on-LAN must be on in that PC's BIOS / network card)."),
    ("mac", "MAC address lookup",
     "Manufacturer of a MAC address, whether it is randomized, and where that MAC was last seen on this network."),
    ("ready", "Setup check - what is missing",
     "Checks everything Network Doctor needs to see the whole network and tells you what to switch on."),
    ("backup", "Router config backup & diff",
     "Saves a snapshot of the router's own settings (read-only) and shows exactly what changed since the last "
     "one - who hand-added a firewall rule or port forward last week, with no record anywhere else in the app."),
]


# Tool pages that are a long form of settings (taller than a normal window): they get a scrolling page. The
# other tool pages end in an output box that simply shrinks to fit, so they need none.
SCROLL_TOOLS = {"website"}


class ToolsTab:
    def __init__(self, app, parent=None):
        """Every tool is its own page in the section it belongs to (app.nav pages 't_<key>'), built the first
        time it is opened."""
        self.app = app
        self.q = queue.Queue()
        self.frames, self.texts, self.status, self.stops, self.btns = {}, {}, {}, {}, {}
        self.lan_server = None
        self.live = set()
        self.current = None
        app.after(150, self._poll)

    # ------------------------------------------------------------------ plumbing
    def show(self, key=None):
        key = key or "watch"
        if key == "inventory":  # its own page
            self.app.nav.select("inventory")
            return
        if key not in {t[0] for t in TOOLS}:
            return
        if self.app.nav.current() != "t_" + key:
            self.app.nav.select("t_" + key)  # comes back here through the page-change handler
            return
        if key not in self.frames:
            page = self.app.nav.page("t_" + key)
            if key in SCROLL_TOOLS:      # a long form: scroll it instead of cutting its lower half off
                page = nd_tabs.scroll_area(page)
            f = ttk.Frame(page, padding=(4, 4, 0, 0))
            f.pack(fill="both", expand=True)
            self.frames[key] = f
            name, desc = next((n, d) for k, n, d in TOOLS if k == key)
            col = nd_tabs.PAGE_COLOR.get("t_" + key, "#334155")
            nd_theme.page_header(f, name, col, desc)
            ttk.Frame(f, height=6).pack()
            getattr(self, "_build_" + key)(f)
        self.current = key
        if key == "watch":
            self.refresh_watch()
        if key == "switch":
            # The app's "Turn on SNMP (safe)" sets a RANDOM private community (never 'public') and saves it.
            # Pre-fill the Read box with it, so reading the router works right after enabling SNMP instead of
            # silently failing against the default 'public'. A community the user typed themselves is kept.
            saved = (self.app._settings().get("snmp_community") or "").strip()
            if saved and self.var_sw_comm.get().strip() in ("", "public"):
                self.var_sw_comm.set(saved)

    def _adv(self, toggle_row, container, after=None):
        """A right-aligned 'Advanced' tick box on toggle_row that shows/hides an (empty) frame in container.
        Returns the frame - pack the secondary buttons into it. Keeps the normal view to just the main action."""
        var = tk.BooleanVar(value=False)
        adv = ttk.Frame(container)

        def tog():
            if var.get():
                adv.pack(fill="x", after=after) if after else adv.pack(fill="x")
            else:
                adv.pack_forget()
        ttk.Checkbutton(toggle_row, text="Advanced", variable=var, command=tog).pack(side="right")
        return adv

    def _out_box(self, f, key):
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=(4, 2))
        v = tk.StringVar(value="")
        ttk.Label(bar, textvariable=v, foreground="#5b21b6").pack(side="left")
        ttk.Button(bar, text="Copy result", command=lambda: self._copy(key)).pack(side="right")
        self.status[key] = v
        t = nd_tabs.UI["text_box"](f)
        t.configure(state="disabled", font=("Consolas", 10))
        self.texts[key] = t
        return t

    def _copy(self, key):
        self.app.clipboard_clear()
        self.app.clipboard_append(self.texts[key].get("1.0", "end").strip())

    def _run_btn(self, row, key, text, fn, side="left"):
        b = ttk.Button(row, text=text, style="Big.TButton", command=lambda: self.start(key, fn))
        b.pack(side=side, padx=4)
        self.btns.setdefault(key, []).append(b)
        return b

    def _stop_btn(self, row, key):
        ttk.Button(row, text="Stop", command=lambda: self.stops.get(key) and self.stops[key].set()).pack(side="left")

    def start(self, key, fn):
        if self.stops.get(key) and not self.stops[key].is_set():
            return  # already running
        stop = threading.Event()
        self.stops[key] = stop
        self.live.discard(key)
        t = self.texts[key]
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.configure(state="disabled")
        for b in self.btns.get(key, []):
            b.configure(state="disabled")
        self.status[key].set("working...")

        def out(text, tag=""):
            self.q.put((key, text, tag))

        def work():
            try:
                fn(out, stop)
            except Exception as e:
                out(f"\nFailed: {type(e).__name__}: {e}", "crit")
            finally:
                self.q.put((key, None, "done"))
        threading.Thread(target=work, daemon=True).start()

    def _poll(self):
        try:
            while True:
                key, text, tag = self.q.get_nowait()
                if tag == "done":
                    if self.stops.get(key):
                        self.stops[key].set()
                    for b in self.btns.get(key, []):
                        b.configure(state="normal")
                    if self.status[key].get() == "working...":
                        self.status[key].set("finished " + time.strftime("%H:%M:%S"))
                elif tag == "status":
                    self.status[key].set(text)
                elif tag == "call":
                    text()
                elif tag == "clear":  # live views redraw from the top and stay scrolled there
                    t = self.texts[key]
                    t.configure(state="normal")
                    t.delete("1.0", "end")
                    t.configure(state="disabled")
                    self.live.add(key)
                elif tag == "log":
                    self.app._health_log(*text)
                else:
                    t = self.texts[key]
                    t.configure(state="normal")
                    t.insert("end", text + ("\n" if not text.endswith("\n") else ""), tag or ())
                    t.see("1.0" if key in self.live else "end")
                    t.configure(state="disabled")
        except queue.Empty:
            pass
        self.app.after(150, self._poll)

    def _targets(self, extra=()):
        app = self.app
        vals = list(extra)
        for d in sorted([d for d in app.devices if d.get("online")], key=lambda d: core.ip_key(d.get("ip", ""))):
            vals.append(f"{d['ip']}   {d.get('name') or ''}".rstrip())
        return vals

    @staticmethod
    def _ip_of(text):
        return (text or "").strip().split()[0] if (text or "").strip() else ""

    def _combo(self, row, label, values, width=28, default=""):
        ttk.Label(row, text=label).pack(side="left")
        v = tk.StringVar(value=default)
        cb = ttk.Combobox(row, textvariable=v, values=values, width=width)
        cb.pack(side="left", padx=(4, 10))
        extras = list(values)
        cb.bind("<Button-1>", lambda e: cb.configure(values=self._targets(extras)))
        return v, cb

    # ------------------------------------------------------------------ critical devices
    def _build_watch(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Label(row, text="Device:").pack(side="left")
        self.var_wdev = tk.StringVar()
        self.wcb = ttk.Combobox(row, textvariable=self.var_wdev, width=52, state="readonly")
        self.wcb.pack(side="left", padx=4)
        ttk.Button(row, text="Watch this device", style="Big.TButton", command=lambda: self._set_watch(True)).pack(
            side="left", padx=4)
        ttk.Button(row, text="Stop watching", command=lambda: self._set_watch(False)).pack(side="left")
        ttk.Button(row, text="Watch router + all network equipment", command=self._watch_gear).pack(side="left", padx=8)
        self.wt = nd_tabs.UI["make_tree"](f, ("ip", "status", "up", "rtt", "downs", "since", "where"),
                                          ("IP", "Status", "Up (24 h)", "Last ping", "Times down", "Down since / last down",
                                           "Connected to"), (115, 120, 85, 80, 95, 170, 220), first=("Device", 220),
                                          search=True, sr=True)
        ttk.Label(f, text="You can also tick 'Watch' in Tag... for any device. Watching works while Network Doctor runs "
                          "(turn on Setup > Start with Windows on the monitoring PC).", foreground="#667085").pack(
            anchor="w", pady=4)

    def _wdevs(self):
        app = self.app
        out = {}
        for d in sorted([d for d in app.devices if d.get("mac")], key=lambda d: core.ip_key(d.get("ip", ""))):
            out[f"{d.get('name') or '-'}   {d.get('ip', '')}   {d['mac']}"] = d
        return out

    def _set_watch(self, on):
        d = self._wdevs().get(self.var_wdev.get())
        if not d:
            messagebox.showinfo(APP, "Choose a device first (run a scan if the list is empty).")
            return
        T.set_tag(self.app.db, d["mac"], watch="1" if on else "")
        core.save_db(self.app.db)
        self.app.watch_now()
        self.refresh_watch()

    def _watch_gear(self):
        tags = T.tags_of(self.app.db)
        n = 0
        for d in self.app.devices:
            if d.get("mac") and d.get("online") and (d.get("ip") == self.app.gw or T.is_gear(d, tags)):
                T.set_tag(self.app.db, d["mac"], watch="1")
                n += 1
        core.save_db(self.app.db)
        self.app.watch_now()
        self.refresh_watch()
        messagebox.showinfo(APP, f"{n} device(s) are now watched.")

    def refresh_watch(self):
        if "watch" not in self.frames:
            return
        self.wcb.configure(values=list(self._wdevs()))
        tv = self.wt
        tv.delete(*tv.get_children())
        tags = T.tags_of(self.app.db)
        names = {d.get("mac"): (d.get("name") or d.get("ip")) for d in self.app.devices if d.get("mac")}
        st_all = self.app.watch_state
        rows = T.watched(self.app.db)
        if not rows:
            tv.insert("", "end", text="No device is watched yet - choose one above and press 'Watch this device'.")
            return
        for mac, t in sorted(rows.items(), key=lambda kv: (kv[1].get("name") or "").lower()):
            st = st_all.get(mac) or {}
            hist = st.get("hist") or []
            up = f"{100.0 * sum(1 for _, ok in hist if ok) / len(hist):.1f}%" if hist else "-"
            if not st:
                status, tag = "starting...", ()
            elif st.get("down_since"):
                status, tag = "DOWN", ("critical",)
            elif st.get("fails"):
                status, tag = f"missed {st['fails']} ping(s)", ("warning",)
            else:
                status, tag = "OK", ("pass",)
            since = time.strftime("%d-%b %H:%M", time.localtime(st["down_since"])) if st.get("down_since") else (
                "last: " + time.strftime("%d-%b %H:%M", time.localtime(st["last_down"])) if st.get("last_down") else "")
            par = tags.get(t.get("parent") or "", {})
            where = (par.get("name") or names.get(t.get("parent")) or "") + (
                f" port {t['switch_port']}" if t.get("switch_port") else "")
            if not where and t.get("router_port"):
                where = "router " + t["router_port"]
            tv.insert("", "end", text=t.get("name") or names.get(mac) or mac, tags=tag,
                      values=(st.get("ip", "not seen yet"), status, up,
                              f"{st['rtt']:.0f} ms" if st.get("rtt") is not None else "-", st.get("downs", 0), since,
                              where))

    # ------------------------------------------------------------------ internet speed
    def _build_speed(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self._run_btn(row, "speed", "Run speed test (about 30 s)", self._speed)
        self._stop_btn(row, "speed")
        ttk.Label(row, text="  Other people's downloads during the test lower the result - see Live monitor > Top "
                            "bandwidth users.", foreground="#667085").pack(side="left")
        self._out_box(f, "speed")

    def _speed(self, out, stop):
        app = self.app
        out("Public address", "h")
        info = NT.public_ip_info()
        if not info:
            out("The internet is not reachable from this PC (or speed.cloudflare.com is blocked by a firewall).", "crit")
        else:
            out(f"  Public IP  {info['ip']}")
            if info.get("isp"):
                out(f"  ISP        {info['isp']}" + (f"  (AS{info['asn']})" if info.get("asn") else ""))
            out(f"  Location   {info.get('city', '')} {info.get('country', '')} - speed-test server {info.get('colo', '')}")
        out("\nPing quality (10 pings each)", "h")
        targets = []
        if app.gw:
            targets.append(("Router (your LAN)", app.gw))
        dns = NT.system_dns_servers()
        if dns and dns[0] != app.gw:
            targets.append(("DNS server", dns[0]))
        targets += [("Internet - Cloudflare", "1.1.1.1"), ("Internet - Google", "8.8.8.8")]
        with cf.ThreadPoolExecutor(len(targets)) as ex:
            res = list(ex.map(lambda t: NT.ping_stats(t[1], 10), targets))
        for (lab, ip), r in zip(targets, res):
            if r["recv"]:
                out(f"  {lab:<24}{ip:<16}{r['avg']:6.1f} ms   jitter {r['jitter']:5.1f} ms   loss {r['loss']:3.0f}%",
                    "warn" if r["loss"] > 0 or r["jitter"] > 30 else "")
            else:
                out(f"  {lab:<24}{ip:<16}  no answer", "crit")
        gwr = res[0] if app.gw else None
        inet = [r for (lab, _), r in zip(targets, res) if lab.startswith("Internet")]
        if gwr and gwr["loss"] > 0:
            out("  ! Pings to the ROUTER are lost: the problem is inside the office (loop, bad cable, weak Wi-Fi or an "
                "overloaded router) - not the ISP.", "crit")
        elif inet and all(r["loss"] > 0 for r in inet):
            out("  ! The router is fine but the internet loses packets: the ISP line / modem. Show this to the ISP.", "warn")
        idle = inet[0]["avg"] if inet and inet[0]["recv"] else None
        if stop.is_set() or not info:
            return
        out("\nDownload", "h")
        down = up = loaded = None
        try:
            with NT.LoadedPinger("1.1.1.1") as lp:
                down = NT.throughput("down", 8, 4, stop, lambda m: out(f"download {m:.0f} Mbit/s ...", "status"))
            loaded = statistics.median(lp.times) if lp.times else None
            out(f"  {down:.1f} Mbit/s", "ok")
        except Exception as e:
            out(f"  failed: {e}", "crit")
        if stop.is_set():
            return
        out("\nUpload", "h")
        try:
            up = NT.throughput("up", 8, 3, stop, lambda m: out(f"upload {m:.0f} Mbit/s ...", "status"))
            out(f"  {up:.1f} Mbit/s", "ok")
        except Exception as e:
            out(f"  failed: {e}", "crit")
        out("\nLatency", "h")
        if idle is not None:
            out(f"  idle {idle:.0f} ms" + (f",  while downloading {loaded:.0f} ms" if loaded is not None else ""))
        tips = NT.grade_line(down, up, idle, loaded)
        for tline in tips:
            out("  ! " + tline, "warn")
        if not tips and down:
            out("  Line looks healthy.", "ok")
        out("Speed test", "status")
        out(("Speed test", "info", f"down {down or 0:.1f} Mbit/s, up {up or 0:.1f} Mbit/s, ping {idle or 0:.0f} ms, "
                                   f"loaded {loaded or 0:.0f} ms, ISP {info.get('isp', '')}"), "log")
        out("\n(The result is saved in the health log, so you can compare days and times.)", "mute")

    # ------------------------------------------------------------------ port scanner
    def _build_ports(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.var_ptarget, _ = self._combo(row, "Device:", [], 30)
        ttk.Label(row, text="Ports:").pack(side="left")
        self.var_pset = tk.StringVar(value=list(NT.PRESETS)[0])
        cb = ttk.Combobox(row, textvariable=self.var_pset, values=list(NT.PRESETS), width=26, state="readonly")
        cb.pack(side="left", padx=4)
        self.var_plist = tk.StringVar(value="common")
        cb.bind("<<ComboboxSelected>>", lambda e: self.var_plist.set(NT.PRESETS[self.var_pset.get()]))
        ttk.Entry(row, textvariable=self.var_plist, width=22).pack(side="left", padx=4)
        self._run_btn(row, "ports", "Scan", self._ports)
        self._stop_btn(row, "ports")
        if self.app.selected_device:
            self.var_ptarget.set(self.app.selected_device.get("ip", ""))
        self._out_box(f, "ports")

    def _ports(self, out, stop):
        host = self._ip_of(self.var_ptarget.get())
        if not host:
            out("Choose a device or type an IP / name.", "warn")
            return
        ports = NT.parse_ports(self.var_plist.get())
        out(f"Scanning {len(ports):,} TCP ports on {host} ...", "h")
        t0 = time.time()
        ip, found = NT.port_scan(host, ports, stop=stop,
                                 progress=lambda d, n, k: out(f"{d:,} / {n:,} ports checked, {k} open", "status"))
        out(f"{len(found)} open port(s) on {ip}   ({time.time() - t0:.1f} s)\n", "h")
        if not found:
            out("No open ports: the device is off, blocks everything (firewall), or offers no services on these ports.")
        for r in found:
            out(f"  {r['port']:>5}  {r['service'][:34]:<34} {r['banner'][:70]}")
            if r["risk"]:
                out(f"         ! {r['risk']}", "warn")
        if stop.is_set():
            out("\n(stopped)", "mute")

    # ------------------------------------------------------------------ switch / router (SNMP)
    def _build_switch(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.var_sw, _ = self._combo(row, "Switch / router:", [], 30)
        ttk.Label(row, text="Community:").pack(side="left")
        self.var_sw_comm = tk.StringVar(value="public")
        ttk.Entry(row, textvariable=self.var_sw_comm, width=14).pack(side="left", padx=4)
        ttk.Label(row, text="Version:").pack(side="left")
        self.var_sw_ver = tk.StringVar(value="2c")
        ttk.Combobox(row, textvariable=self.var_sw_ver, values=["2c", "1"], width=4,
                     state="readonly").pack(side="left", padx=4)
        self._run_btn(row, "switch", "Read", self._switch)
        ttk.Button(row, text="Save for bandwidth fallback", command=self._switch_save_bw).pack(side="left", padx=(16, 0))
        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=(4, 0))
        self._run_btn(row2, "switch", "Live traffic + loop check", self._switch_live)
        self._run_btn(row2, "switch", "Map all switches", self._switch_map)
        self._stop_btn(row2, "switch")
        row3 = ttk.Frame(f)
        row3.pack(fill="x", pady=(4, 0))
        ttk.Label(row3, text="Port:").pack(side="left")
        self.var_sw_port = tk.StringVar()
        self.cb_sw_port = ttk.Combobox(row3, textvariable=self.var_sw_port, values=[], width=24, state="readonly")
        self.cb_sw_port.pack(side="left", padx=4)
        ttk.Label(row3, text="Write community:").pack(side="left")
        self.var_sw_wcomm = tk.StringVar()
        ttk.Entry(row3, textvariable=self.var_sw_wcomm, width=14, show="*").pack(side="left", padx=4)
        row4 = ttk.Frame(f)
        row4.pack(fill="x", pady=(4, 0))
        for label, action in (("Turn off", "off"), ("Turn on", "on"), ("Restart port", "restart"),
                              ("Rename...", "rename"), ("Undo last change", "undo")):
            b = ttk.Button(row4, text=label, command=lambda a=action: self._switch_change(a))
            b.pack(side="left", padx=2)
            self.btns.setdefault("switch", []).append(b)
        ttk.Label(f, text="Turn on SNMP (v2c) on the switch first, with a community name. Reading never changes "
                          "anything. Live traffic refreshes every 5 seconds until you press Stop. To turn ports off / on "
                          "or rename them, press Read first, then use the switch's read-write community; every change "
                          "asks first and can be undone.", foreground="#667085", wraplength=900, justify="left").pack(
            anchor="w")
        self.sw_ports, self.sw_macs, self.sw_undo, self.sw_host = {}, {}, [], ""
        if self.app.selected_device:
            self.var_sw.set(self.app.selected_device.get("ip", ""))
        self._out_box(f, "switch")

    def _switch_save_bw(self):
        """Remembers this switch's SNMP details so Network Doctor can keep asking it for port bandwidth
        in the background - the fallback the Devices tab uses for cameras/NVRs whose traffic to a local
        recorder never crosses the router, so NetFlow alone never sees it."""
        import nd_switchbw as SB
        host = self._ip_of(self.var_sw.get())
        if not host:
            messagebox.showinfo(APP, "Choose a switch or router, or type its IP, first.")
            return
        SB.add_switch(self.app.db, host, self.var_sw_comm.get().strip() or "public", self.var_sw_ver.get())
        core.save_db(self.app.db)
        messagebox.showinfo(APP, f"Saved. {host} will be asked for port bandwidth every ~25s in the "
                                 f"background, as a fallback for devices on it that never show up in the "
                                 f"Devices tab's live bandwidth (only used for ports with exactly one "
                                 f"device - never guessed when several devices share a port).")

    def _switch(self, out, stop):
        host = self._ip_of(self.var_sw.get())
        if not host:
            out("Choose a switch or router, or type its IP.", "warn")
            return
        creds = {"community": self.var_sw_comm.get().strip() or "public", "version": self.var_sw_ver.get()}
        out(f"Reading {host} over SNMP v{creds['version']} ...", "h")
        plugin = nd_plugins.find(host, creds)
        if not plugin:
            out("No SNMP answer. Check that SNMP is on, the community name is right, and this PC's IP is "
                "allowed to read it.", "crit")
            return
        d = plugin.read(host, creds)
        si = d["system"]
        out(f"\n{si['name'] or host}" + (f"  -  {si['vendor']}" if si["vendor"] else ""), "h")
        if si["descr"]:
            out("  " + si["descr"][:160])
        out(f"  Up for {nd_snmp.uptime_text(si['uptime'])}" + (f"   Location: {si['location']}" if si["location"] else "")
            + (f"   Contact: {si['contact']}" if si["contact"] else ""))

        ports = [i for i in d["interfaces"] if i["type"] != 24]  # 24 = loopback
        up = [i for i in ports if i["status"] == "up"]

        def keep(ports=ports, macs=d["macs"]):
            self.sw_host, self.sw_macs = host, macs
            self.sw_ports = {f"{i['name']}" + (f"  ({i['alias']})" if i["alias"] else ""): i for i in ports}
            self.cb_sw_port.configure(values=list(self.sw_ports))
        out(keep, "call")
        out(f"\nPorts ({len(ports)}, {len(up)} up)", "h")
        for i in ports:
            if i["status"] != "up":
                out(f"  {i['name'][:24]:<24} {i['status']}" + (f"   {i['alias']}" if i["alias"] else ""), "mute")
                continue
            out(f"  {i['name'][:24]:<24} up     {nd_snmp.speed_text(i['speed_mbps']):<9} in {M.fmt_bytes(i['in_octets']):>9}"
                f"  out {M.fmt_bytes(i['out_octets']):>9}" + (f"   {i['alias']}" if i["alias"] else ""))
            if i["speed_mbps"] in (10, 100) and i["type"] == 6:
                out(f"      ! runs at {i['speed_mbps']} Mbps - check the cable or the device's network card", "warn")
            if i["in_errors"] or i["out_errors"]:
                out(f"      ! errors in/out {i['in_errors']:,} / {i['out_errors']:,} - bad cable, connector or duplex "
                    "mismatch", "warn")

        if d["neighbors"]:
            out("\nNeighbours (LLDP)", "h")
            for n in d["neighbors"]:
                out(f"  {n['local_port'][:24]:<24} {n['name'] or n['chassis']}" + (f"  port {n['port']}" if n["port"] else ""))

        by_port = nd_snmp.ports_with_devices(d["macs"])
        out(f"\nDevices per port ({len(d['macs'])} MAC addresses)", "h")
        if not by_port:
            out("  The switch did not share its MAC address table.", "mute")
        known = {x.get("mac"): x for x in self.app.devices if x.get("mac")}
        for port, macs in by_port.items():
            if len(macs) > 4:
                out(f"  {port[:24]:<24} {len(macs)} devices - probably a link to another switch, AP or the router")
                continue
            for k, mac in enumerate(macs):
                x = known.get(mac)
                who = f"{x.get('name') or ''}  {x.get('ip', '')}".strip() if x else ""
                out(f"  {(port if k == 0 else '')[:24]:<24} {mac}  {who}")

    def _switch_live(self, out, stop):
        """Traffic per port every 5 s, plus loop signs: broadcast storms and MACs bouncing between ports."""
        host = self._ip_of(self.var_sw.get())
        if not host:
            out("Choose a switch or router, or type its IP.", "warn")
            return
        c = nd_snmp.Snmp(host, self.var_sw_comm.get().strip() or "public", self.var_sw_ver.get())
        out(f"Reading {host} ...", "h")
        try:
            si = nd_snmp.system_info(c)
            ifs = {i["index"]: i for i in nd_snmp.interfaces(c) if i["type"] != 24}
        except nd_snmp.SnmpError as e:
            out(f"No SNMP answer ({e}). Check that SNMP is on, the community name is right, and this PC's IP is "
                "allowed to read it.", "crit")
            return
        name = si["name"] or host
        known = {x.get("mac"): x for x in self.app.devices if x.get("mac")}
        prev, macs, rounds, logged = nd_snmp.counters(c), None, 0, set()
        moves_seen = {}  # (port_a, port_b) -> set of MACs that bounced between them this session
        while not stop.wait(5):
            try:
                cur = nd_snmp.counters(c)
                if rounds % 6 == 0:  # MAC table every 30 s: it is big on large switches
                    m = nd_snmp.mac_table(c, list(ifs.values()))
                    if macs is not None:
                        for pair, ms in nd_snmp.mac_moves(macs, m).items():
                            moves_seen.setdefault(pair, set()).update(ms)
                    macs = m
            except nd_snmp.SnmpError as e:
                out(f"{name} stopped answering ({e}) - retrying", "status")
                continue
            rates, prev, rounds = nd_snmp.rates(prev, cur), cur, rounds + 1
            rows = []
            for idx, r in rates.items():
                i = ifs.get(idx)
                if i:
                    rows.append((r.get("in", 0) + r.get("out", 0), i, r))
            rows.sort(key=lambda x: -x[0])
            alerts = [(i, lv, t) for _, i, r in rows for lv, t in nd_snmp.port_warnings(r, i["speed_mbps"])]
            loops = {p: ms for p, ms in moves_seen.items() if len(ms) >= 3}

            out("", "clear")
            out(f"{name}  -  live traffic   {time.strftime('%H:%M:%S')}   (every 5 s, press Stop to end)", "h")
            if loops or any(lv == "crit" for _, lv, _ in alerts):
                out("\nLOOP WARNING", "crit")
                for (a, b), ms in loops.items():
                    out(f"  {len(ms)} devices keep jumping between {a} and {b}: these two ports are connected to each "
                        "other through a loop. Unplug the cable on one of them.", "crit")
                for i, lv, t in alerts:
                    if lv == "crit":
                        out(f"  {i['name']}: {t}", "crit")
                for key in [f"{a}|{b}" for a, b in loops] + [i["name"] for i, lv, _ in alerts if lv == "crit"]:
                    if key not in logged:
                        logged.add(key)
                        out(("Loop check", "crit", f"{name}: possible loop at {key.replace('|', ' <-> ')}"), "log")
            out(f"\n  {'Port':<22} {'Speed':<9} {'In':>11} {'Out':>11} {'Busy':>5} {'Bcast/s':>8}  Device")
            for total, i, r in rows[:40]:
                u = nd_snmp.utilisation(r, i["speed_mbps"])
                who = ""
                if macs:
                    on = [mac for mac, port in macs.items() if port == i["name"]]
                    if len(on) == 1 and on[0] in known:
                        who = known[on[0]].get("name") or known[on[0]].get("ip", "")
                    elif len(on) > 4:
                        who = f"{len(on)} devices (switch / AP)"
                    elif on:
                        who = on[0] if len(on) == 1 else f"{len(on)} devices"
                lvs = [lv for lv, _ in nd_snmp.port_warnings(r, i["speed_mbps"])]
                mark = "!!" if "crit" in lvs else ("! " if lvs else "  ")
                out(f"{mark}{i['name'][:22]:<22} {nd_snmp.speed_text(i['speed_mbps']):<9} {M.fmt_rate(r.get('in', 0)):>11} "
                    f"{M.fmt_rate(r.get('out', 0)):>11} {'' if u is None else f'{u:.0f}%':>5} "
                    f"{r.get('bcast', 0):>8,.0f}  {who[:30]}", "mute" if total < 1000 and not lvs else "")
            warns = [(i, t) for i, lv, t in alerts if lv == "warn"]
            if warns:
                out("\nOther problems", "h")
                for i, t in warns:
                    out(f"  {i['name']}: {t}", "warn")
            if not loops and not alerts:
                out("\nNo loop signs and no busy or faulty ports right now.", "ok")
            out(f"{name}: {len(rows)} ports, updated {time.strftime('%H:%M:%S')}", "status")

    def _switch_map(self, out, stop):
        """Every switch reachable from this one through LLDP, how they are cabled, and rings / loops."""
        host = self._ip_of(self.var_sw.get())
        if not host:
            out("Choose the main switch or router, or type its IP.", "warn")
            return
        out(f"Mapping the switches from {host} ...", "h")
        r = nd_snmp.discover(host, self.var_sw_comm.get().strip() or "public", self.var_sw_ver.get(),
                             progress=lambda ip, n: out(f"reading {ip} ({n} switches so far)", "status"))
        devs = r["devices"]
        if not devs:
            out("No SNMP answer from the switch. Check that SNMP is on and the community name is right.", "crit")
            return
        known = {x.get("ip"): x for x in self.app.devices if x.get("ip")}
        out(f"\n{len(devs)} switch(es) / router(s), {len(r['links'])} cable(s) between them and to other devices", "h")
        for ip, d in devs.items():
            si = d["system"]
            uplinks = {lp for a, lp, b, _ in r["links"] if a == ip} | {bp for a, _, b, bp in r["links"] if b == ip}
            hosts = sum(1 for p in d["macs"].values() if p not in uplinks)
            out(f"\n{si['name'] or ip}  ({ip})" + (f"  -  {si['vendor']}" if si.get("vendor") else "")
                + f"   {len([i for i in d['interfaces'] if i['status'] == 'up'])} ports up, {hosts} devices", "h")
            for a, ap, b, bp in r["links"]:
                if ip not in (a, b):
                    continue
                mine, other, oport = (ap, b, bp) if a == ip else (bp, a, ap)
                name = devs[other]["system"]["name"] if other in devs else other
                st = d.get("stp", {}).get(mine, "")
                out(f"  {mine[:20]:<20} -> {name}" + (f" ({other})" if other in devs else "")
                    + (f" port {oport}" if oport else "")
                    + (f"   [spanning tree: {st}]" if st and st != "forwarding" else ""),
                    "warn" if st == "blocking" else "")
        for name, ip in r["unreached"].items():
            if ip:
                x = known.get(ip)
                out(f"\n  Not read: {name} ({ip}) - it uses another community or has SNMP off" if not x else
                    f"\n  Not read: {name} ({ip}, {x.get('name') or ''}) - another community or SNMP off", "mute")
        if r["loops"]:
            out("\nRings (more than one path between switches)", "h")
            for ring in r["loops"]:
                names = ", ".join(devs[i]["system"]["name"] or i for i in ring)
                blocked = nd_snmp.ring_blocked(devs, ring)
                if blocked:
                    out(f"  {names}: OK - spanning tree blocks " + ", ".join(
                        f"{devs[i]['system']['name'] or i} {p}" for i, p in blocked) + " (backup path)", "ok")
                else:
                    out(f"  {names}: NOT protected - no port is blocked by spanning tree. This is a network loop "
                        "unless the extra cables are a link aggregation (LACP). Turn on spanning tree (RSTP) on these "
                        "switches, or unplug one of the cables listed above.", "crit")
                    out(("Loop check", "crit", f"ring without spanning tree: {names}"), "log")
        else:
            out("\nNo rings: there is exactly one path between any two switches, so no loop between them.", "ok")
        out(f"{len(devs)} switches mapped", "status")

    def _switch_change(self, action):
        """Port off / on / restart / rename / undo. Asks first (in the window), then runs in the background."""
        host = self.sw_host
        if action == "undo":
            if not self.sw_undo:
                messagebox.showinfo("Undo", "No change to undo.", parent=self.app)
                return
            desc, index, kind, value = self.sw_undo[-1]
            if not messagebox.askyesno("Undo", f"Undo: {desc}?", parent=self.app):
                return
            self.sw_undo.pop()
            port = {"index": index, "name": desc.split(":")[0]}
        else:
            port = self.sw_ports.get(self.var_sw_port.get())
            if not host or not port:
                messagebox.showinfo("Switch", "Press Read first, then choose a port.", parent=self.app)
                return
        wcomm = self.var_sw_wcomm.get().strip()
        if not wcomm:
            messagebox.showinfo("Switch", "Type the switch's read-WRITE community. Reading uses the normal one; "
                                          "changes need the write one.", parent=self.app)
            return
        name, index = port["name"], port["index"]
        if action in ("off", "restart"):
            risk = nd_snmp.port_risk(name, self.sw_macs, [core.local_mac(self.app.lip or "")])
            what = "Turn off" if action == "off" else "Restart (off for 5 seconds, then on)"
            msg = f"{what} port {name} on {host}?" + (f"\n\nWARNING: {risk}." if risk else "")
            if not messagebox.askyesno("Switch port", msg, icon="warning" if risk else "question", parent=self.app):
                return
        elif action == "on":
            if not messagebox.askyesno("Switch port", f"Turn on port {name} on {host}?", parent=self.app):
                return
        elif action == "rename":
            new = simpledialog.askstring("Rename port", f"New description for {name}:", parent=self.app,
                                         initialvalue=port.get("alias", ""))
            if new is None:
                return
        c = nd_snmp.Snmp(host, wcomm, self.var_sw_ver.get())

        def work(out, stop):
            if action == "undo":
                out(f"Undo: {desc} ...", "h")
                if kind == "admin":
                    out(f"  port is now {nd_snmp.set_port(c, index, value == 'up')}", "ok")
                else:
                    nd_snmp.set_alias(c, index, value)
                    out(f"  description is back to '{value}'", "ok")
                return
            if action in ("off", "on"):
                before = nd_snmp.port_admin(c, index)
                now = nd_snmp.set_port(c, index, action == "on")
                out(f"Port {name} on {host} is now {now}.", "ok" if now == ("up" if action == "on" else "down") else "warn")
                self.sw_undo.append((f"{name}: turned {'on' if action == 'on' else 'off'}", index, "admin", before))
            elif action == "restart":
                out(f"Restarting port {name} on {host} ...", "h")
                nd_snmp.set_port(c, index, False)
                out("  off - waiting 5 seconds")
                time.sleep(5)
                now = nd_snmp.set_port(c, index, True)
                out(f"  on again ({now}). The device on it reconnects in a few seconds.", "ok" if now == "up" else "warn")
            elif action == "rename":
                old = nd_snmp.set_alias(c, index, new)
                out(f"Port {name} description: '{old}' -> '{new}'", "ok")
                self.sw_undo.append((f"{name}: renamed to '{new}'", index, "alias", old))
            out(("Switch change", "info", f"{host} {name}: {action}" + (f" '{new}'" if action == "rename" else "")), "log")
        self.start("switch", work)

    # ------------------------------------------------------------------ website firewall
    def _build_website(self, f):
        cfg = self._fw_load()
        top = ttk.Frame(f)
        top.pack(fill="x")
        left = ttk.LabelFrame(top, text=" Block ", padding=6)
        left.pack(side="left", fill="y")
        self.fw_cats = {}
        for key, (label, _, _) in DF.CATEGORIES.items():
            v = tk.BooleanVar(value=key in cfg.get("categories", ["ads", "adult", "gambling"]))
            ttk.Checkbutton(left, text=label, variable=v).pack(anchor="w")
            self.fw_cats[key] = v
        self.fw_safe = tk.BooleanVar(value=cfg.get("safe_search", True))
        ttk.Checkbutton(left, text="Safe search (Google, Bing, YouTube, DuckDuckGo)", variable=self.fw_safe).pack(
            anchor="w", pady=(6, 0))
        self.fw_lists = {}
        for key, label in (("blocked", "Also block (one site per line)"), ("allowed", "Always allow (one per line)")):
            lf = ttk.LabelFrame(top, text=f" {label} ", padding=4)
            lf.pack(side="left", fill="both", expand=True, padx=(8, 0))
            t = tk.Text(lf, height=7, width=28, font=("Consolas", 10))
            t.pack(fill="both", expand=True)
            t.insert("1.0", "\n".join(cfg.get(key, [])))
            self.fw_lists[key] = t
        # Router-native block: works for the WHOLE Wi-Fi with no PC kept on (DNS static on the router).
        rb = ttk.LabelFrame(f, text=" Block for the whole network on the router (no PC needed) ", padding=6)
        rb.pack(fill="x", pady=(8, 0))
        # APP PICKER: one tick per app, so some apps are blocked and the rest keep running (Rakesh, 30 Nov:
        # "i want to select some apps which may block and some which will run properly"). Click a line (or
        # press space) to switch that app between BLOCKED and open; clicking a group line does the whole group.
        cfg0 = self.app._settings().get("blocked_sites") or {}
        self.fw_apps = dict.fromkeys(T.apps_of(cfg0.get("groups") or [], cfg0.get("apps") or []), True)
        self.fw_router = {}                      # kept so older code/tests can still read the group ticks
        gr = ttk.Frame(rb)
        gr.pack(fill="x")
        ttk.Label(gr, text="Tick the apps to block - everything else keeps working:",
                  font=("Segoe UI", 9, "bold")).pack(side="left")
        ttk.Button(gr, text="Facebook, Instagram, Messenger, Threads (WhatsApp stays on)",
                   command=self._meta_preset).pack(side="left", padx=(10, 6))
        ttk.Button(gr, text="Clear all", command=lambda: self._pick_all(False)).pack(side="left")
        self.fw_sum = ttk.Label(gr, text="", foreground="#b42318", font=("Segoe UI", 9, "bold"))
        self.fw_sum.pack(side="left", padx=(10, 0))
        pick = ttk.Frame(rb)
        pick.pack(fill="x", pady=(4, 0))
        self.fw_pick = ttk.Treeview(pick, columns=("state", "sites"), show="tree", height=9, selectmode="browse")
        self.fw_pick.column("#0", width=230, stretch=False)
        self.fw_pick.column("state", width=80, stretch=False)
        self.fw_pick.column("sites", width=640, stretch=True)
        self.fw_pick.tag_configure("block", foreground="#b42318")
        self.fw_pick.tag_configure("open", foreground="#475467")
        self.fw_pick.tag_configure("group", font=("Segoe UI", 9, "bold"))
        psb = ttk.Scrollbar(pick, orient="vertical", command=self.fw_pick.yview)
        self.fw_pick.configure(yscrollcommand=psb.set)
        psb.pack(side="right", fill="y")
        self.fw_pick.pack(side="left", fill="x", expand=True)
        self.fw_pick.bind("<Button-1>", self._pick_click)
        self.fw_pick.bind("<space>", lambda e: self._pick_toggle(self.fw_pick.focus()))
        self.fw_pick.bind("<Return>", lambda e: self._pick_toggle(self.fw_pick.focus()))
        self.fw_pick.bind("<Double-1>", self._pick_full)
        self.fw_pick_rows = {}
        ck = ttk.Frame(rb)
        ck.pack(fill="x", pady=(4, 0))
        # WhatsApp is a Meta app: some of its servers sit under facebook.com and fbcdn.net, so blocking
        # Facebook as a whole domain would take WhatsApp down too. Unless WhatsApp is itself ticked, Facebook
        # is blocked page by page instead - no separate option to get wrong.
        ttk.Label(ck, text="Check a site:").pack(side="left")
        self.fw_check = tk.StringVar()
        ttk.Entry(ck, textvariable=self.fw_check, width=28).pack(side="left", padx=6)
        self.fw_check_out = ttk.Label(ck, text="", foreground="#667085")
        self.fw_check_out.pack(side="left")
        self.fw_check.trace_add("write", lambda *a: self._site_plan_show())
        self.fw_note = ttk.Label(rb, text="", foreground="#475467", wraplength=1180, justify="left")
        self.fw_note.pack(anchor="w", pady=(2, 0))
        for t in self.fw_lists.values():
            t.bind("<KeyRelease>", lambda e: self._site_plan_show(), add="+")
        self._site_plan_show()
        ttk.Label(rb, text="Also uses the 'Also block' list above. Blocks these for every device that uses the "
                           "router's DNS (the normal setup) - you do NOT need to keep this PC on.",
                  foreground="#667085", wraplength=900, justify="left").pack(anchor="w", pady=(4, 4))
        rbar = ttk.Frame(rb)
        rbar.pack(fill="x")
        ttk.Button(rbar, text="Block on the router now", style="Big.TButton",
                   command=lambda: self._router_block_sites(False)).pack(side="left")
        ttk.Button(rbar, text="Remove router block",
                   command=lambda: self._router_block_sites(True)).pack(side="left", padx=6)
        ttk.Button(rbar, text="Make blocks reach phones (force DNS)",
                   command=lambda: self._force_dns(False)).pack(side="left", padx=6)
        ttk.Button(rbar, text="Undo force-DNS",
                   command=lambda: self._force_dns(True)).pack(side="left")
        row = ttk.Frame(f)
        row.pack(fill="x", pady=6)
        ttk.Label(f, text="The firewall below instead uses THIS PC as the DNS server (more categories, live counts), "
                          "and needs the PC on. The router block above is simpler for just blocking a few sites.",
                  foreground="#667085", wraplength=900, justify="left").pack(anchor="w")
        self._run_btn(row, "website", "Start firewall", self._website)
        self._stop_btn(row, "website")
        ip = self.app.lip or "this PC's IP"
        ttk.Label(f, text=f"To filter the whole network: in the router's DHCP settings set the DNS server to {ip} "
                          "(and remove the others). To filter one device: set its DNS to that IP. Keep this PC on and "
                          "Network Doctor running. On Mac / Linux it needs administrator rights (port 53).",
                  foreground="#667085", wraplength=900, justify="left").pack(anchor="w")
        self._out_box(f, "website")

    def _fw_load(self):
        return fw_load()

    def _fw_save(self, cfg):
        fw_save(cfg)

    def _force_dns(self, remove=False):
        """Make a router site-block actually reach phones that set their own DNS, by redirecting all client DNS to
        the router and dropping DNS-over-TLS. Reversible. Warns about the DNS-over-HTTPS limit."""
        app = self.app
        if not app.router_client(ask=False):
            if messagebox.askyesno(APP, "No router login is saved yet. Open Setup to add it?"):
                app.show_tab("setup")
            return
        if remove:
            _, undo = T.force_dns_commands()
            app.router_apply(undo, "Undo force-DNS (phones can set their own DNS again)")
            return
        if not messagebox.askyesno(APP, "Force every device to use the router's DNS?\n\nThis makes blocked sites "
                                        "stop opening on phones that set their own DNS (like 8.8.8.8). It redirects "
                                        "all DNS to the router and blocks DNS-over-TLS.\n\nNote: phones with "
                                        "'Private DNS' set to a DNS-over-HTTPS provider can still slip through - "
                                        "that looks like normal web traffic. Turn Private DNS off on the phone, or "
                                        "I can block the known providers' IPs too.\n\nA backup is taken and you can "
                                        "Undo this. Continue?"):
            return
        apply, _ = T.force_dns_commands()
        app.router_apply(apply, "Force all devices through the router's DNS")

    def _site_plan(self):
        return T.site_plan([], DF.parse_list(self.fw_lists["blocked"].get("1.0", "end")),
                           DF.parse_list(self.fw_lists["allowed"].get("1.0", "end")),
                           apps=[k for k, on in self.fw_apps.items() if on])

    # ---- the app picker
    def _pick_click(self, e):
        """A click on the tick (or anywhere on the line) switches that app, or the whole group."""
        iid = self.fw_pick.identify_row(e.y)
        if iid and self.fw_pick.identify_region(e.x, e.y) != "separator":
            self._pick_toggle(iid)
            return "break"
        return None

    def _pick_toggle(self, iid):
        kind, key = self.fw_pick_rows.get(iid, (None, None))
        if kind == "app":
            self.fw_apps[key] = not self.fw_apps.get(key)
        elif kind == "group":
            keys = T.GROUP_APPS[key]
            on = not all(self.fw_apps.get(k) for k in keys)
            for k in keys:
                self.fw_apps[k] = on
        else:
            return
        self._site_plan_show()

    def _pick_full(self, e=None):
        """Double-click an app: its complete address list in a box (the row can be wider than the window)."""
        iid = self.fw_pick.identify_row(e.y) if e is not None else self.fw_pick.focus()
        kind, key = self.fw_pick_rows.get(iid, (None, None))
        if kind != "app":
            return "break"
        plan = self._site_plan()
        r = next(x for x in plan["apps"] if x["key"] == key)
        full = r["blocked"] if r["on"] else r["sites"]
        messagebox.showinfo(APP, f"{r['label']} - {'WILL BE BLOCKED' if r['on'] else 'keeps working'} "
                                 f"({len(full)} address(es)):\n\n" + "\n".join(full))
        return "break"

    def _pick_all(self, on):
        for k, _l, _g, _s in T.APPS:
            self.fw_apps[k] = on
        self._site_plan_show()

    def _pick_fill(self, plan):
        """Draw the picker: a bold group line, then its apps, each with a tick box and its own state."""
        tv = self.fw_pick
        open_now = {iid for iid, (kind, _k) in self.fw_pick_rows.items()
                    if kind == "group" and tv.exists(iid) and tv.item(iid, "open")}
        open_keys = {self.fw_pick_rows[i][1] for i in open_now}
        if not self.fw_pick_rows:
            open_keys = {"social"}                      # first time: the group he asked about is unfolded
        tv.delete(*tv.get_children())
        self.fw_pick_rows = {}
        by_key = {r["key"]: r for r in plan["apps"]}
        for g in plan["groups"]:
            keys = T.GROUP_APPS[g["key"]]
            n = sum(1 for k in keys if by_key[k]["on"])
            mark = "[x]" if n == len(keys) else ("[-]" if n else "[  ]")
            gid = tv.insert("", "end", text=f"{mark} {g['label']}", open=g["key"] in open_keys,
                            values=(f"{n} of {len(keys)}", "" if n else "all of these keep working"),
                            tags=("group", "block" if n else "open"))
            self.fw_pick_rows[gid] = ("group", g["key"])
            for k in keys:
                r = by_key[k]
                iid = tv.insert(gid, "end", text=("[x] " if r["on"] else "[  ] ") + r["label"],
                                values=("BLOCKED" if r["on"] else "open",
                                        ", ".join(r["blocked"] if r["on"] else r["sites"])),
                                tags=("block" if r["on"] else "open",))
                self.fw_pick_rows[iid] = ("app", k)

    def _meta_preset(self):
        """One click: Facebook, Instagram, Messenger and Threads ticked, WhatsApp left running."""
        for k in ("facebook", "instagram", "messenger", "threads"):
            self.fw_apps[k] = True
        self.fw_apps["whatsapp"] = False
        self._site_plan_show()
        messagebox.showinfo(APP, "Ticked: Facebook, Instagram, Messenger, Threads.\n\n"
                                 "WhatsApp keeps working: Facebook is blocked page by page (facebook.com, "
                                 "m.facebook.com, web.facebook.com...), so WhatsApp's own servers under "
                                 "facebook.com and the shared media CDN fbcdn.net stay reachable.\n\n"
                                 "Press 'Block on the router now' to apply.")

    def _site_plan_show(self):
        """Redraw the app picker and the one-line summary of what will be sent to the router."""
        plan = self._site_plan()
        self._pick_fill(plan)
        n = len(plan["all"])
        apps_on = sum(1 for r in plan["apps"] if r["on"])
        self.fw_sum.configure(text=f"{apps_on} app(s), {n} address(es) will be blocked" if n else
                              "nothing ticked - everything keeps working",
                              foreground="#b42318" if n else "#667085")
        bits = []
        if plan["typed"]:
            bits.append("Also block list: " + ", ".join(plan["typed"]))
        if plan["keep_whatsapp"] and (plan["kept_for_whatsapp"] or plan["exact"]):
            bits.append("WhatsApp keeps working - Facebook is blocked page by page, so whatsapp.com, "
                        "whatsapp.net and the shared media CDN fbcdn.net stay reachable.")
        if plan["allowed"]:
            bits.append("Always allow: " + ", ".join(plan["allowed"]))
        self.fw_note.configure(text="   ".join(bits))
        kind, line = T.site_status(self.fw_check.get(), plan)
        self.fw_check_out.configure(text=line or "type any site, e.g. web.whatsapp.com   |   click a line above "
                                                 "to block or unblock that app",
                                    foreground={"blocked": "#b42318", "open": "#067647"}.get(kind, "#667085"))

    def _router_block_sites(self, remove=False):
        """Block (or unblock) the chosen site groups + 'Also block' list on the router itself, so the whole
        Wi-Fi is covered with no PC kept on."""
        app = self.app
        if not app.router_client(ask=False):
            if messagebox.askyesno(APP, "No router login is saved yet. Open Setup to add it?\n\n(This blocks the "
                                        "sites on the router itself, for every device - no PC needed afterwards.)"):
                app.show_tab("setup")
            return
        if remove:
            _, undo = T.site_block_commands([])
            app.router_apply(undo, "Unblock all sites (router)")
            app._settings()["blocked_sites"] = {}
            app._save_settings()
            return
        extra = DF.parse_list(self.fw_lists["blocked"].get("1.0", "end"))
        plan = self._site_plan()                 # the same list the page shows; 'Always allow' sites are left out
        uniq = plan["all"]
        if not uniq:
            messagebox.showinfo(APP, "Tick a group (Social media, Chat, Video, Shopping) or type sites in "
                                     "'Also block' above.")
            return
        apply, _ = T.site_block_commands(uniq, plan["exact"])
        detail = "\n\n".join(f"{label} ({n}): {sites}" for label, state, n, sites, tag, _f in
                               T.site_plan_rows(plan) if state == "BLOCKED")
        if plan["kept_for_whatsapp"]:
            detail += "\n\nWhatsApp keeps working: " + ", ".join(plan["kept_for_whatsapp"]) + " stay open."
        app.router_apply(apply, f"Block {len(uniq)} site(s) for the whole network",
                         detail=detail + "\n\nEvery other website stays open.")
        app._settings()["blocked_sites"] = {"groups": [], "apps": plan["chosen"], "sites": list(extra),
                                            "keep_whatsapp": plan["keep_whatsapp"]}
        app._save_settings()

    def _website(self, out, stop):
        cfg = {"categories": [k for k, v in self.fw_cats.items() if v.get()], "safe_search": self.fw_safe.get(),
               "blocked": sorted(DF.parse_list(self.fw_lists["blocked"].get("1.0", "end"))),
               "allowed": sorted(DF.parse_list(self.fw_lists["allowed"].get("1.0", "end")))}
        self._fw_save(cfg)
        blocked = set(cfg["blocked"])
        for key in cfg["categories"]:
            out(f"Loading the {DF.CATEGORIES[key][0].lower()} list ...", "status")
            names = DF.load_category(key)
            blocked |= names
            out(f"  {DF.CATEGORIES[key][0]}: {len(names):,} sites")
        out(f"  Your own list: {len(cfg['blocked'])} sites, always allowed: {len(cfg['allowed'])}")
        if getattr(self.app, "dnsfilter", None):
            out("\nThe website filter is already running permanently (Setup > 'Always learn website names'). "
                "Its own live counts are shown there; no need to start a second one here.", "warn")
            return
        try:
            fw = DF.DnsFilter(blocked=blocked, allowed=cfg["allowed"], safe_search=cfg["safe_search"]).start()
        except OSError as e:
            out(f"\nCould not start on port 53 ({e}).", "crit")
            out("Another DNS service runs on this PC (Internet Connection Sharing, a VPN, Docker...), or Network "
                "Doctor needs administrator rights (Mac / Linux: start it with sudo).", "warn")
            return
        names = {d.get("ip"): d.get("name") or d.get("ip") for d in self.app.devices if d.get("ip")}
        out(("Website firewall", "info", f"started, {len(blocked):,} sites blocked"), "log")
        self.dnsf = fw
        if getattr(self.app, "usage", None):
            fw.on_answer = self.app.usage.dns_seen
        try:
            while not stop.wait(3):
                snap = fw.snapshot()
                out("", "clear")
                out(f"Website firewall ON at {self.app.lip or 'this PC'}   {time.strftime('%H:%M:%S')}", "h")
                out(f"  {len(blocked):,} sites blocked   |   {snap['queries']:,} look-ups, {snap['blocked']:,} blocked"
                    + ("   |   safe search on" if cfg["safe_search"] else ""))
                if not snap["queries"]:
                    out("\n  No device uses this PC as its DNS server yet - set it in the router (see above).", "warn")
                if snap["clients"]:
                    out("\nDevices using the firewall", "h")
                    for ip, n in sorted(snap["clients"].items(), key=lambda kv: -kv[1])[:15]:
                        b = snap["blocked_clients"].get(ip, 0)
                        out(f"  {names.get(ip, ip)[:28]:<28} {ip:<15} {n:>6,} look-ups  {b:>5,} blocked")
                if snap["top"]:
                    out("\nMost blocked sites", "h")
                    for name, n in snap["top"]:
                        out(f"  {n:>5,}  {name}")
                recent = [r for r in snap["recent"] if r[3] == "blocked"][-12:]
                if recent:
                    out("\nJust blocked", "h")
                    for t, ip, name, _ in reversed(recent):
                        out(f"  {time.strftime('%H:%M:%S', time.localtime(t))}  {names.get(ip, ip)[:24]:<24} {name}",
                            "mute")
                out(f"ON - {snap['queries']:,} look-ups, {snap['blocked']:,} blocked", "status")
        finally:
            self.dnsf = None
            fw.stop()
            out("\nWebsite firewall stopped. Devices fall back to their other DNS server (if the router gives one).",
                "warn")
            out(("Website firewall", "info", "stopped"), "log")

    # ------------------------------------------------------------------ DNS
    def _build_dns(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Name or IP:").pack(side="left")
        self.var_dname = tk.StringVar(value="google.com")
        ttk.Entry(row, textvariable=self.var_dname, width=30).pack(side="left", padx=4)
        ttk.Label(row, text="Type:").pack(side="left")
        self.var_dtype = tk.StringVar(value="A")
        ttk.Combobox(row, textvariable=self.var_dtype, values=list(NT.QTYPES), width=6, state="readonly").pack(
            side="left", padx=4)
        ttk.Label(row, text="Server:").pack(side="left")
        self.var_dsrv = tk.StringVar(value="This PC's DNS")
        ttk.Combobox(row, textvariable=self.var_dsrv, width=22,
                     values=["This PC's DNS", f"Router {self.app.gw or ''}".strip(), "1.1.1.1 Cloudflare",
                             "8.8.8.8 Google", "9.9.9.9 Quad9"]).pack(side="left", padx=4)
        self._run_btn(row, "dns", "Look up", self._dns)
        self._run_btn(row, "dns", "Test DNS servers", self._dns_bench)
        self._out_box(f, "dns")

    def _dns_server(self):
        v = self.var_dsrv.get().strip()
        if v.startswith("This PC"):
            s = NT.system_dns_servers()
            return s[0] if s else (self.app.gw or "8.8.8.8")
        for tok in v.split():
            try:
                ipaddress.ip_address(tok)
                return tok
            except ValueError:
                continue
        return v

    def _dns(self, out, stop):
        name, typ, srv = self.var_dname.get().strip(), self.var_dtype.get(), self._dns_server()
        if not name:
            return
        if typ == "A":
            try:
                ipaddress.ip_address(name)
                typ = "PTR"
            except ValueError:
                pass
        r = NT.dns_query(name, typ, srv)
        out(f"{typ} {r.get('query', name)}  @ {srv}", "h")
        if "error" in r:
            out(f"  {r['error']} - the server does not answer DNS (wrong address, blocked, or down).", "crit")
            return
        out(f"  answer: {NT.RCODES.get(r['rcode'], r['rcode'])} in {r['ms']:.0f} ms"
            + ("   (authoritative)" if r["aa"] else ""), "ok" if r["rcode"] == 0 else "warn")
        for x in r["records"]:
            if x["section"] == "answer":
                out(f"  {x['type']:<6} {x['data']}   (ttl {x['ttl']} s)")
        if not [x for x in r["records"] if x["section"] == "answer"]:
            out("  no records of this type.")
            for x in r["records"]:
                out(f"  [authority] {x['type']} {x['data']}", "mute")

    def _dns_bench(self, out, stop):
        app = self.app
        servers = []
        for s in NT.system_dns_servers():
            servers.append(("This PC's DNS", s))
        if app.gw and app.gw not in [s for _, s in servers]:
            servers.append(("Router", app.gw))
        servers += NT.PUBLIC_DNS
        out("Testing DNS servers (14 look-ups each + a hijack test)...", "h")
        res = NT.dns_benchmark(servers)
        res.sort(key=lambda r: (r["fail_pct"] > 20, r["median"] if r["median"] is not None else 9e9))
        for r in res:
            med = f"{r['median']:6.0f} ms" if r["median"] is not None else "   no answer"
            out(f"  {r['label']:<16}{r['server']:<16}{med}   failures {r['fail_pct']:3.0f}%"
                + ("   ! REDIRECTS non-existent names (DNS hijacking)" if r["hijack"] else ""),
                "crit" if r["median"] is None else "warn" if r["fail_pct"] or r["hijack"] else "")
        good = [r for r in res if r["median"] is not None and not r["fail_pct"]]
        if good:
            b = good[0]
            out(f"\nFastest reliable: {b['label']} {b['server']}.", "ok")
            sysd = [r for r in res if r["label"] == "This PC's DNS" and r["median"] is not None]
            if sysd and b["median"] and sysd[0]["median"] > b["median"] * 2 and sysd[0]["median"] - b["median"] > 30:
                out(f"This PC's DNS is much slower - set the router to use {b['server']} (MikroTik: /ip dns set "
                    f"servers={b['server']},{'8.8.8.8' if b['server'] != '8.8.8.8' else '1.1.1.1'} allow-remote-requests=yes)"
                    " and give PCs the router as DNS.", "warn")

    # ------------------------------------------------------------------ web check
    def _build_web(self, f):
        import nd_outage as O
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.var_url, _ = self._combo(row, "Address:", [], 36, "https://www.google.com")
        self._run_btn(row, "web", "Check", self._web)
        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=(4, 0))
        ttk.Label(row2, text="Or a known service:").pack(side="left")
        self.var_known_svc = tk.StringVar(value="")
        cb = ttk.Combobox(row2, textvariable=self.var_known_svc, state="readonly", width=28,
                          values=[""] + sorted(O.STATUSPAGE_PRESETS))
        cb.pack(side="left", padx=4)
        ttk.Button(row2, text="Check this instead", command=self._web_known).pack(side="left")
        ttk.Label(f, text="\"Is it down for everyone, or just us?\" - checks how far a connection gets "
                          "(DNS/connect/secure handshake/response) from THIS network, which is itself the "
                          "diagnosis, plus the official status page for services that publish one "
                          "(Microsoft 365 doesn't, so that one is the network check only).",
                  foreground="#667085", wraplength=640, justify="left").pack(anchor="w", pady=(2, 4))
        self._out_box(f, "web")

    def _web_known(self):
        name = self.var_known_svc.get()
        if name:
            self.var_url.set(name)
            self.start("web", self._web)

    def _web(self, out, stop):
        import nd_outage as O
        tgt = self.var_url.get().strip()
        if tgt and tgt[0].isdigit() and "   " in tgt:
            tgt = tgt.split()[0]
        if not tgt:
            return
        known = tgt if tgt in O.STATUSPAGE_PRESETS else None
        host = O.STATUSPAGE_PRESETS[known][0] if known else tgt
        out(known or host, "h")
        rows = NT.web_check(host)
        for lab, val, sev in rows:
            out(f"  {lab:<14}{val}", {"critical": "crit", "warning": "warn"}.get(sev, ""))
        level, msg = O.verdict(rows)
        out(f"\nIs it just us?  {msg}", {"critical": "crit", "warn": "warn"}.get(level, "ok"))
        if known:
            st = O.official_status(known)
            if st["available"]:
                out(f"Official status: {st['indicator']} - {st['description']}",
                    "" if st["indicator"] == "none" else "warn")
            else:
                out(f"No public status page for {known} (needs sign-in) - check manually: "
                    f"{st.get('manual_link', '')}", "")

    # ------------------------------------------------------------------ remote access (CGNAT) readiness
    def _build_remote(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self._run_btn(row, "remote", "Check", self._remote)
        ttk.Label(f, text="Read-only - this only looks, it never changes router settings, opens a port, or "
                          "turns anything on. A direct VPN connection needs a real public IP; this tells you "
                          "whether you have one before you (or I) change anything.",
                  foreground="#667085", wraplength=640, justify="left").pack(anchor="w", pady=(2, 4))
        self._out_box(f, "remote")

    def _remote(self, out, stop):
        out("Checking whether this office has its own public IP, or shares one via your ISP's NAT (CGNAT)", "h")
        tunnel = NT.vpn_tunnel_active()
        if tunnel:
            out("  A VPN/tunnel (Tailscale, WireGuard, etc.) looks ACTIVE on this PC right now - its own "
                "exit path can be mistaken for your ISP's address. Disconnect it for the most reliable "
                "result; this check cross-checks two independent sources below to guard against that.", "warn")
        info = NT.public_ip_info()
        if not info or not info.get("ip"):
            out("\nCould not reach the internet to check - try again once online.", "crit")
            return
        out(f"  Seen from the internet, source 1: {info['ip']}")
        second = NT.second_opinion_ip()
        if second:
            out(f"  Seen from the internet, source 2 (independent provider): {second}")
        import nd_routeros as RO
        c = RO.from_settings(self.app._settings(), self.app.gw)
        if not c:
            out("\nNo router login saved (Setup > Router), so I can't ask it directly. In Winbox, open "
                "IP > Cloud and compare its 'Public Address' with the address(es) above - different = CGNAT.", "warn")
            return
        try:
            with c:
                cloud = c.cmd("/ip/cloud/print")
                router_ip = (cloud[0].get("public-address") if cloud else "") or ""
        except Exception as e:
            out(f"\nCould not ask the router: {e}", "crit")
            return
        if not router_ip:
            out("\nThe router didn't report a public address - turn on IP > Cloud once (read-only; it "
                "just asks MikroTik's own server what your address looks like from outside) and check again.", "warn")
            return
        out(f"  What the router itself sees as its own public address: {router_ip}")
        readings = [v for v in (info["ip"], second) if v]
        agree = sum(1 for v in readings if v == router_ip)
        if agree == len(readings) and readings:
            out("\nEvery reading matches the router's own address - this office is NOT behind CGNAT. A VPN "
                "CAN connect directly here instead of relaying, but that needs opening exactly one port to "
                "exactly one trusted device - never a blanket 'allow everything in' setting. Tell me which "
                "device/VPN and I'll give you the single, scoped rule (with an Undo), not a wide-open one.", "ok")
        elif agree > 0:
            out(f"\nMixed result - {agree} of {len(readings)} independent readings match the router's own "
                "address" + (" while a VPN/tunnel was active on this PC, which is the likely cause" if tunnel
                              else "") + ". Disconnect any VPN/Tailscale on this PC and press Check again before "
                "trusting a CGNAT verdict either way.", "warn")
        else:
            out("\nEvery reading differs from the router's own address - your ISP shares one public IP across "
                "many customers (CGNAT). No router setting - port-forward, UPnP, even a brand-new VPN server - "
                "can fix this, because the real public address never reaches your router at all. The only "
                "fixes: ask your ISP for a static/public IP (often a paid business add-on), or accept a "
                "relayed VPN connection - the delay you saw is the normal cost of CGNAT, not a misconfiguration.",
                "crit")

    # ------------------------------------------------------------------ router config backup & diff
    def _build_backup(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self._run_btn(row, "backup", "Backup now", self._backup)
        ttk.Button(row, text="Show diff (last two backups)", command=self._backup_show_diff).pack(side="left", padx=4)
        ttk.Button(row, text="Save last backup to file", command=self._backup_export).pack(side="left", padx=4)
        ttk.Label(f, text="Reads the router's own settings (read-only; passwords and keys are never stored) "
                          "and compares them with the previous copy, so a hand-made change (a firewall rule, "
                          "a port forward, a new static lease...) someone added in Winbox shows up here "
                          "instead of being a silent mystery later. Also runs by itself every 6 hours. "
                          "Rules Network Doctor added itself are left out - they are in Alerts > Auto-fixes.",
                  foreground="#667085", wraplength=640, justify="left").pack(anchor="w", pady=(2, 4))
        self._out_box(f, "backup")

    def _backup(self, out, stop):
        out("Backing up the router's own configuration (read-only - this only reads it)", "h")
        import nd_routeros as RO
        import nd_configbak as CB
        c = RO.from_settings(self.app._settings(), self.app.gw)
        if not c:
            out("\nNo router login saved (Setup > Router) - add it there first.", "warn")
            return
        try:
            with c:
                res = CB.run_backup(c, self.app.config_backup_path())
        except Exception as e:
            out(f"\nCould not read the router's config: {e}", "crit")
            return
        if not res["ok"]:
            out("\nThe router returned nothing - try again.", "warn")
            return
        if res["first"]:
            out("  " + res["summary"], "ok")
            return
        if not res["diff"]:
            out(f"  No changes since the last backup ({res['count']} saved in total).", "ok")
            return
        out(f"  Saved - {res['count']} backup(s) now kept (oldest ones are dropped past "
            f"{CB.MAX_SNAPSHOTS}).", "ok")
        out("  " + res["summary"])
        out("\n" + "\n".join(res["diff"]))

    def _backup_show_diff(self):
        import nd_configbak as CB
        hist = CB.load(self.app.config_backup_path())
        prev, last = CB.previous(hist), CB.latest(hist)
        t = self.texts["backup"]
        t.configure(state="normal")
        t.delete("1.0", "end")
        if not last:
            t.insert("end", "No backup saved yet - press 'Backup now'.")
        elif not prev:
            t.insert("end", "Only one backup saved so far - nothing to compare it with yet.")
        else:
            diff = CB.diff_snapshots(prev["text"], last["text"])
            when = lambda e: time.strftime("%d-%b-%Y %H:%M", time.localtime(e["at"]))  # noqa: E731
            t.insert("end", f"{when(prev)}  ->  {when(last)}\n" + CB.summarize_diff(diff) + "\n\n"
                     + ("\n".join(diff) if diff else "(identical)"))
        t.configure(state="disabled")

    def _backup_export(self):
        import nd_configbak as CB
        last = CB.latest(CB.load(self.app.config_backup_path()))
        if not last:
            messagebox.showinfo("Config backup", "No backup saved yet - press 'Backup now' first.")
            return
        path = filedialog.asksaveasfilename(defaultextension=".txt", filetypes=[("Text", "*.txt")],
                                            initialfile="router-config-record.txt")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as fh:
                fh.write("# Network Doctor - record of the router's settings (for comparing, not a restore file;\n"
                         "# passwords and keys are left out on purpose). For a restorable backup use WinBox >\n"
                         "# Files > Backup.\n" + last["text"])
        except OSError as e:
            messagebox.showerror("Config backup", f"Could not save the file: {e}")
            return
        messagebox.showinfo("Config backup", f"Saved to {path}")

    # ------------------------------------------------------------------ LAN speed
    def _build_lan(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.var_lanrx = tk.BooleanVar(value=False)
        ttk.Checkbutton(row, text=f"Receiver ON on this PC (TCP {NT.LAN_PORT}, 60 min)", variable=self.var_lanrx,
                        command=self._lan_rx).pack(side="left")
        ttk.Separator(row, orient="vertical").pack(side="left", fill="y", padx=10)
        self.var_lantarget, _ = self._combo(row, "Other PC:", [], 28)
        self._run_btn(row, "lan", "Test speed", self._lan)
        ttk.Label(f, text="How: open Network Doctor on the other PC, Fix & Commands > LAN speed test, tick 'Receiver ON'. Then "
                          "press Test speed here. Test across the switch you suspect.", foreground="#667085").pack(
            anchor="w", pady=(4, 0))
        self._out_box(f, "lan")

    def _lan_rx(self):
        if self.var_lanrx.get():
            try:
                self.app.firewall(quiet=True)
                self.lan_server = NT.LanSpeedServer()
                self.lan_server.start()
                self.status["lan"].set(f"receiver on: other PCs can test to {self.app.lip}")
            except OSError as e:
                self.var_lanrx.set(False)
                messagebox.showerror(APP, f"Could not start the receiver: {e}")
        elif self.lan_server:
            self.lan_server.stop()
            self.lan_server = None
            self.status["lan"].set("receiver off")

    def _lan(self, out, stop):
        ip = self._ip_of(self.var_lantarget.get())
        if not ip:
            out("Choose the other PC.", "warn")
            return
        out(f"Testing {self.app.lip} <-> {ip} (5 s each way)...", "h")
        try:
            up, down = NT.lan_speed_test(ip, 5, lambda s: out("  " + s))
        except OSError as e:
            out(f"  {ip} does not answer on TCP {NT.LAN_PORT}: tick 'Receiver ON' in Network Doctor on that PC, and "
                f"allow it in its firewall (Setup > Allow in Windows Firewall). ({e})", "crit")
            return
        out(f"  {ip} -> this PC: {down:.0f} Mbit/s")
        worst = min(up, down)
        out("\n" + NT.lan_advice(worst), "ok" if worst >= 600 else "warn")
        out(("LAN speed test", "info", f"{self.app.lip} <-> {ip}: up {up:.0f} / down {down:.0f} Mbit/s"), "log")

    # ------------------------------------------------------------------ Wi-Fi
    def _build_wifi(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self._run_btn(row, "wifi", "Scan Wi-Fi", self._wifi)
        ttk.Label(row, text="  Run it on a laptop where the Wi-Fi problem is - it sees what that spot sees.",
                  foreground="#667085").pack(side="left")
        self._out_box(f, "wifi")

    def _wifi(self, out, stop):
        cur, nets, note = NT.wifi_scan()
        if note:
            out(note, "warn")
        if not nets and not cur:
            return
        lines, counts = NT.wifi_analyse(nets, cur)
        out("Advice", "h")
        for ln in lines:
            out(ln, "warn" if "!" in ln else "")
        out(f"\n{len(nets)} access point(s) seen", "h")
        out(f"  {'Network (SSID)':<28}{'Band':<9}{'Ch':>4}{'Signal':>8}   {'Security':<22}BSSID")
        for n in sorted(nets, key=lambda n: (n.get("band", ""), n.get("channel") or 0, -(n.get("signal") or 0))):
            out(f"  {n['ssid'][:27]:<28}{n.get('band', ''):<9}{n.get('channel') or '':>4}"
                f"{(str(n['signal']) + '%') if n.get('signal') is not None else '':>8}   "
                f"{(n.get('auth') or '')[:21]:<22}{n.get('bssid', '')}",
                "warn" if (n.get("signal") or 100) < 35 else "")
        out("\nChannel use (2.4 GHz)", "h")
        for ch in range(1, 14):
            if counts.get(ch):
                out(f"  ch {ch:>2} {'#' * counts[ch]}  {counts[ch]}")
        five = sorted(c for c in counts if c > 14)
        if five:
            out("Channel use (5 GHz)", "h")
            for ch in five:
                out(f"  ch {ch:>3} {'#' * counts[ch]}  {counts[ch]}")

    # ------------------------------------------------------------------ adapters
    def _build_nic(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self._run_btn(row, "nic", "Check adapters", self._nic)
        ttk.Label(row, text="  To check every office PC at once, run the PC fix script - it reports cable speed too "
                            "(Problems tab).", foreground="#667085").pack(side="left")
        self._out_box(f, "nic")

    def _nic(self, out, stop):
        ads = NT.adapters()
        if not ads:
            out("Could not read the network adapters.", "crit")
            return
        out("Findings", "h")
        for sev, text in NT.adapter_findings(ads):
            out(("  ! " if sev != "ok" else "  ") + text, {"critical": "crit", "warning": "warn", "ok": "ok"}.get(sev, ""))
        out("\nAdapters", "h")
        for a in sorted(ads, key=lambda a: (str(a.get("status")).lower() != "up", bool(a.get("virtual")))):
            vir = "  (virtual)" if a.get("virtual") else ""
            out(f"  {a.get('name')}{vir} - {a.get('desc', '')}", "" if str(a.get("status")).lower() == "up" else "mute")
            if str(a.get("status")).lower() != "up":
                out(f"      {a.get('status')}", "mute")
                continue
            dup = "" if a.get("duplex") is None else ("full duplex" if a.get("duplex") else "HALF duplex")
            out(f"      link {a.get('speed') or '?'} {dup}   MAC {a.get('mac', '')}   "
                f"{'Wi-Fi' if a.get('wifi') else 'cable'}")
            if a.get("ip"):
                out(f"      IP {a['ip']}" + (f"/{a['prefix']}" if a.get("prefix") else "") +
                    (f"   DHCP {a['dhcp']}" if a.get("dhcp") else "") + (f"   MTU {a['mtu']}" if a.get("mtu") else ""))
            out(f"      errors in/out {int(a.get('rxerr') or 0):,} / {int(a.get('txerr') or 0):,}   discarded "
                f"{int(a.get('rxdisc') or 0):,} / {int(a.get('txdisc') or 0):,}")

    # ------------------------------------------------------------------ MTU
    def _build_mtu(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.var_mtu, _ = self._combo(row, "Target:", ["8.8.8.8", "1.1.1.1"], 28, "8.8.8.8")
        self._run_btn(row, "mtu", "Find MTU", self._mtu)
        self._stop_btn(row, "mtu")
        self._out_box(f, "mtu")

    def _mtu(self, out, stop):
        t = self._ip_of(self.var_mtu.get())
        out(f"Finding the largest packet to {t} ...", "h")
        m = NT.mtu_probe(t, out, stop)
        if m:
            out(f"\nPath MTU: {m}", "h")
            out(NT.mtu_advice(m), "ok" if m >= 1500 else "warn")

    # ------------------------------------------------------------------ subnet
    def _build_subnet(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Address:").pack(side="left")
        pre = self.app.net.split("/")[1] if "/" in self.app.net else "24"
        self.var_sub = tk.StringVar(value=f"{self.app.lip}/{pre}")
        e = ttk.Entry(row, textvariable=self.var_sub, width=30)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self._subnet())
        ttk.Button(row, text="Calculate", style="Big.TButton", command=self._subnet).pack(side="left", padx=4)
        ttk.Label(row, text="   Is this IP in the same network?").pack(side="left")
        self.var_sub2 = tk.StringVar()
        e2 = ttk.Entry(row, textvariable=self.var_sub2, width=16)
        e2.pack(side="left", padx=4)
        e2.bind("<Return>", lambda ev: self._subnet())
        self._out_box(f, "subnet")
        self._subnet()

    def _subnet(self):
        t = self.texts["subnet"]
        t.configure(state="normal")
        t.delete("1.0", "end")
        try:
            rows, net = NT.subnet_info(self.var_sub.get())
            for k, v in rows:
                t.insert("end", f"  {k:<24}{v}\n")
            other = self.var_sub2.get().strip()
            if other:
                inside = ipaddress.ip_address(other) in net
                t.insert("end", f"\n  {other} is {'INSIDE' if inside else 'NOT in'} {net}" +
                         ("" if inside else " - it needs the router (gateway) to reach this network") + "\n",
                         "ok" if inside else "warn")
        except ValueError as e:
            t.insert("end", str(e), "crit")
        t.configure(state="disabled")

    # ------------------------------------------------------------------ Wake-on-LAN
    def _build_wol(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Device:").pack(side="left")
        self.var_wol = tk.StringVar()
        self.wolcb = ttk.Combobox(row, textvariable=self.var_wol, width=56)
        self.wolcb.pack(side="left", padx=4)
        self.wolcb.bind("<Button-1>", lambda e: self.wolcb.configure(values=list(self._wol_devs())))
        ttk.Button(row, text="Wake up", style="Big.TButton", command=self._wol).pack(side="left", padx=4)
        ttk.Label(f, text="Pick a PC (also ones that are off now - they are remembered from earlier scans) or type a MAC.",
                  foreground="#667085").pack(anchor="w", pady=4)
        self._out_box(f, "wol")

    def _wol_devs(self):
        app = self.app
        tags = T.tags_of(app.db)
        out = {}
        for mac, h in (app.db.get("devices") or {}).items():
            name = tags.get(mac, {}).get("name") or (h.get("names") or [""])[-1]
            out[f"{name or '-'}   {h.get('ip', '')}   {mac}"] = (mac, h.get("ip"))
        return dict(sorted(out.items(), key=lambda kv: kv[0].lower()))

    def _wol(self):
        v = self.var_wol.get().strip()
        mac, ip = self._wol_devs().get(v, (None, None))
        if not mac:
            mac = core.norm_mac(v.split()[-1]) if v else None
        t = self.texts["wol"]
        t.configure(state="normal")
        try:
            pre = int(self.app.net.split("/")[1]) if "/" in self.app.net else 24
            m, sent = NT.wake_on_lan(mac or "", self.app.lip, pre, ip)
            t.insert("end", f"{time.strftime('%H:%M:%S')}  magic packet for {m} sent to {', '.join(sent)}\n", "ok")
            t.insert("end", "  A PC needs 'Wake on LAN' / 'Wake on Magic Packet' ON in BIOS and in the network card's "
                            "Power Management, and must be on cable (most Wi-Fi cannot wake). Give it 1-2 minutes.\n",
                     "mute")
        except ValueError as e:
            t.insert("end", str(e) + "\n", "crit")
        t.configure(state="disabled")

    # ------------------------------------------------------------------ MAC lookup
    # ------------------------------------------------------------------ network guard
    def _build_guard(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self.g = {k: tk.BooleanVar(value=v) for k, v in (("dhcp", True), ("dns", True), ("random", False),
                                                         ("torrent", False))}
        ttk.Checkbutton(row, text="Only the router gives out IPs (drop other DHCP servers)",
                        variable=self.g["dhcp"]).pack(side="left")
        ttk.Checkbutton(row, text="All DNS through", variable=self.g["dns"]).pack(side="left", padx=(12, 2))
        self.var_g_dns = tk.StringVar(value="router")
        ttk.Radiobutton(row, text="the router", value="router", variable=self.var_g_dns).pack(side="left")
        ttk.Radiobutton(row, text="this PC (website firewall)", value="pc", variable=self.var_g_dns).pack(side="left")
        ttk.Checkbutton(row, text="Block randomized MACs", variable=self.g["random"]).pack(side="left", padx=12)
        ttk.Checkbutton(row, text="Block torrents (BitTorrent apps + torrent sites)",
                        variable=self.g["torrent"]).pack(side="left")
        row2 = ttk.Frame(f)
        row2.pack(fill="x", pady=(6, 2))
        ttk.Label(row2, text="Devices acting as a second router (from the last scan) - ticked ones are blocked from "
                             "giving DHCP / DNS:", foreground="#344054").pack(side="left")
        ttk.Label(row2, text="Bridge:").pack(side="right")
        self.var_g_bridge = tk.StringVar(value="bridge")
        ttk.Entry(row2, textvariable=self.var_g_bridge, width=10).pack(side="right", padx=4)
        lf = ttk.Frame(f, height=120)
        lf.pack(fill="x")
        self.g_tv = nd_tabs.UI["make_tree"](lf, ("block", "ip", "mac", "vendor", "why"),
                                           ("Block", "IP", "MAC", "Maker", "Why it looks like a router"),
                                           (55, 120, 140, 160, 520), first=("Name", 170))
        self.g_tv.configure(height=4)
        self.g_tv.bind("<Button-1>", self._guard_toggle)
        self.g_rows, self.g_tick = {}, set()
        bar = ttk.Frame(f)
        bar.pack(fill="x", pady=4)
        ttk.Button(bar, text="Turn on protection (apply on router)", style="Big.TButton",
                   command=lambda: self._guard_apply(False)).pack(side="left")
        ttk.Button(bar, text="Refresh list", command=self._guard_refresh).pack(side="left", padx=6)
        adv = self._adv(bar, f, after=bar)
        ttk.Button(adv, text="UNDO on router", command=lambda: self._guard_apply(True)).pack(side="left")
        ttk.Button(adv, text="Make commands", command=self._guard_make).pack(side="left", padx=4)
        ttk.Button(adv, text="Copy commands", command=lambda: self._guard_copy(False)).pack(side="left")
        ttk.Button(adv, text="Copy UNDO", command=lambda: self._guard_copy(True)).pack(side="left", padx=4)
        ttk.Button(adv, text="Save .rsc", command=self._guard_save).pack(side="left")
        self.g_apply = self.g_undo = ""
        self._out_box(f, "guard")
        self._guard_refresh()

    def _guard_refresh(self):
        tv = self.g_tv
        tv.delete(*tv.get_children())
        self.g_rows = {}
        for c in T.rogue_candidates(self.app.devices, self.app.raw, self.app.gw):
            d = c["dev"]
            iid = tv.insert("", "end", text=d.get("name") or "-",
                            values=("☑" if d["mac"] in self.g_tick else "☐", d["ip"], d["mac"], d.get("vendor", ""),
                                    c["why"]))
            self.g_rows[iid] = d
        if not self.g_rows:
            tv.insert("", "end", text="none found", values=("", "", "", "", "Run a scan; extra routers show up here"))

    def _guard_toggle(self, ev):
        iid = self.g_tv.identify_row(ev.y)
        d = self.g_rows.get(iid)
        if d and self.g_tv.identify_column(ev.x) == "#1":
            self.g_tick.symmetric_difference_update({d["mac"]})
            self._guard_refresh()

    def _guard_make(self):
        opts = {k: v.get() for k, v in self.g.items()}
        opts["dns_target"] = self.var_g_dns.get()
        if opts["dns"] and opts["dns_target"] == "pc" and not getattr(self, "dnsf", None):
            messagebox.showwarning("Network guard", "DNS to this PC needs the Website firewall running here (Security > "
                                                    "Website firewall > Start), or every device loses internet names. "
                                                    "Choose 'the router' or start the firewall first.")
            return False
        if opts["random"] and not messagebox.askyesno(
                "Network guard", "Block randomized MACs: phones and laptops using a private Wi-Fi address get NO "
                                 "network until 'Private address' / 'Random hardware address' is switched off for the "
                                 "office Wi-Fi.\n\nTell staff first. Continue?"):
            return False
        self.g_apply, self.g_undo = T.guard_commands(opts, sorted(self.g_tick), self.app.lip,
                                                     self.var_g_bridge.get().strip() or "bridge")
        t = self.texts["guard"]
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("end", self.g_apply + "\n# ---------------- UNDO ----------------\n" + self.g_undo)
        t.configure(state="disabled")
        self.status["guard"].set("commands ready")
        return True

    def _guard_apply(self, undo):
        if not self.g_apply and not self._guard_make():
            return
        self.app.router_apply(self.g_undo if undo else self.g_apply,
                              "Network guard - UNDO" if undo else "Network guard")

    def _guard_copy(self, undo):
        if not self.g_apply and not self._guard_make():
            return
        self.app.clipboard_clear()
        self.app.clipboard_append(self.g_undo if undo else self.g_apply)
        self.status["guard"].set("copied - paste in WinBox > New Terminal")

    def _guard_save(self):
        if not self.g_apply and not self._guard_make():
            return
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR, initialfile="ndguard.rsc",
                                         defaultextension=".rsc", filetypes=[("RouterOS script", "*.rsc")])
        if p:
            name = T.write_rsc(p, self.g_apply, self.g_undo)
            messagebox.showinfo("Network guard", T.RSC_HOWTO.format(file=name, undo=name[:-4] + "-undo.rsc"))

    # ------------------------------------------------------------------ inventory
    def _build_inventory(self, f):
        """The Inventory tab: every device and PC, hardware, peripherals, antivirus, drivers."""
        nd_theme.page_header(f, "Inventory - every device and PC on the network",
                             nd_tabs.PAGE_COLOR.get("inventory", nd_theme.ACCENT))
        ttk.Label(f, text="Devices come from the scan, the history and the router. PCs add RAM, SSD / HDD, CPU, "
                          "graphics, monitors, keyboard, mouse, printers, antivirus, firewall, driver problems, "
                          "Windows update and installed programs when the PC details script runs on them once "
                          "(this PC adds its own details by itself). Nothing is changed on the PCs.",
                  foreground="#667085", wraplength=1100, justify="left").pack(anchor="w", pady=(0, 6))
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="Search:").pack(side="left")
        self.var_inv_q = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.var_inv_q, width=24)
        e.pack(side="left", padx=4)
        e.bind("<KeyRelease>", lambda ev: self._inv_fill())
        self.var_inv_show = tk.StringVar(value="All devices")
        cb = ttk.Combobox(row, textvariable=self.var_inv_show, state="readonly", width=28,
                          values=["All devices", "Online now", "PCs with details", "PCs without details",
                                  "Not tagged", "Randomized MAC"] + list(T.INV_FILTERS))
        cb.pack(side="left", padx=4)
        cb.bind("<<ComboboxSelected>>", lambda ev: self._inv_fill())
        ttk.Button(row, text="Export to Excel", style="Big.TButton", command=self._inv_export).pack(side="left", padx=4)
        ttk.Button(row, text="Refresh", command=self._inv_refresh).pack(side="left")
        adv = self._adv(row, f, after=row)
        ttk.Button(adv, text="Tag selected...", command=self._inv_tag).pack(side="left")
        ttk.Button(adv, text="Import edited Excel sheet", command=self._inv_import).pack(side="left", padx=4)
        ttk.Button(adv, text="Get PC details (script)...",
                   command=lambda: nd_tabs.FixScriptDialog(self.app)).pack(side="left")
        ttk.Button(adv, text="Collect from all PCs (admin login)...",
                   command=self._inv_collect).pack(side="left", padx=4)
        self.var_inv_sum = tk.StringVar(value="")
        ttk.Label(f, textvariable=self.var_inv_sum, foreground="#5b21b6").pack(anchor="w", pady=(4, 2))
        pw = ttk.PanedWindow(f, orient="vertical")
        pw.pack(fill="both", expand=True)
        fr = ttk.Frame(pw)
        det = ttk.Frame(pw)
        pw.add(fr, weight=3)
        pw.add(det, weight=2)
        cols = T.INV_COLS[1:]
        self.inv_tv = nd_tabs.UI["make_tree"](fr, tuple(c[0] for c in cols), tuple(c[1] for c in cols),
                                             tuple(c[2] for c in cols), first=(T.INV_COLS[0][1], T.INV_COLS[0][2]),
                                             search=True, sr=True)
        self.inv_tv.tag_configure("warn", foreground="#b42318")
        # Rakesh, 24 Dec: permanent infrastructure (PCs, cameras, printers, NVR, switches, AP, router)
        # that has gone offline - stands out BIG RED with a light red band so he can scan the inventory
        # and spot problems instantly. Non-permanent offline (guests, visitors) stays visually muted.
        self.inv_tv.tag_configure("off_perm", foreground="#ffffff", background="#dc2626")
        self.inv_tv.tag_configure("off", foreground="#94a3b8")
        self.inv_tv.bind("<Double-1>", lambda e: self._inv_tag())
        self.inv_tv.bind("<<TreeviewSelect>>", lambda e: self._inv_detail())
        bar = ttk.Frame(det)
        bar.pack(fill="x", pady=(4, 2))
        self.var_inv_dev = tk.StringVar(value="Select a device to see all its details")
        ttk.Label(bar, textvariable=self.var_inv_dev, font=("Segoe UI", 10, "bold")).pack(side="left")
        ttk.Button(bar, text="Copy details", command=self._inv_copy).pack(side="right", padx=3)
        ttk.Button(bar, text="Copy serial no.", command=lambda: self._inv_copy("serial")).pack(side="right", padx=3)
        ttk.Button(bar, text="Driver download page", command=self._inv_drivers).pack(side="right", padx=3)
        ttk.Button(bar, text="Driver commands", command=lambda: (self.app.show_tab("commands"),
                                                                  self.app.commands.select_group("Drivers & updates")
                                                                  if hasattr(self.app.commands, "select_group")
                                                                  else None)).pack(side="right", padx=3)
        self.inv_text = tk.Text(det, height=12, wrap="word", font=("Consolas", 10), relief="flat",
                                highlightthickness=1, highlightbackground="#d0d5dd")
        self.inv_text.pack(fill="both", expand=True)
        self.inv_text.configure(state="disabled")
        self.inv_rows, self.inv_leases, self.inv_items, self.inv_sel = [], None, {}, None
        self._inv_refresh(router=False)

    def _inv_collect(self):
        """Reads RAM, disks, printers, antivirus... from every Windows PC with an administrator login (remote WMI)."""
        if not core.IS_WIN:
            messagebox.showinfo("Inventory", "Collecting PC details remotely works from Windows.")
            return
        pcs = [d for d in self.app.devices if d.get("online") and d.get("mac") and not d.get("self") and
               (d.get("category") == core.CAT_PC or 445 in (d.get("ports") or []) or 135 in (d.get("ports") or []))]
        if not pcs:
            messagebox.showinfo("Inventory", "No Windows PCs found yet - scan first.")
            return
        user = simpledialog.askstring(
            "Collect PC details", f"{len(pcs)} PCs. Windows administrator user name that works on these PCs\n"
            "(e.g. administrator, or OFFICE\\itadmin for a domain):", parent=self.app)
        if not user:
            return
        pw = simpledialog.askstring("Collect PC details", f"Password for {user} (used once, not saved):", show="*",
                                    parent=self.app)
        if pw is None:
            return
        script = T.remote_inventory_ps()
        res = {"ok": 0, "fail": []}
        self.var_inv_sum.set(f"Reading details from {len(pcs)} PCs (about 20 s each, 6 at a time)...")

        def one(d):
            import subprocess
            env = dict(os.environ, ND_IP=d["ip"], ND_USER=user, ND_PW=pw)
            try:
                r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                                   input=script, capture_output=True, text=True, timeout=120, env=env,
                                   creationflags=0x08000000)
                out = r.stdout + "\n" + r.stderr
            except Exception as e:
                out = "ERROR: " + str(e)
            hw, err = T.parse_remote_inventory(out)
            if hw:
                data = {"hostname": hw.get("hostname") or d.get("name") or d["ip"], "user": hw.get("logged_on", ""),
                        "os": hw.get("os_name", ""), "hw": hw, "adapters": [{"mac": d["mac"]}],
                        "actions": ["daily inventory report"]}
                self.q.put(("inventory", lambda: self.app._apply_report(d["ip"], data, quiet=True), "call"))
                res["ok"] += 1
            else:
                res["fail"].append(f"{d.get('name') or '-'} {d['ip']}: {err}")
            self.q.put(("inventory", lambda: self.var_inv_sum.set(
                f"Reading PC details... {res['ok']} done, {len(res['fail'])} failed of {len(pcs)}"), "call"))

        def work():
            with cf.ThreadPoolExecutor(6) as ex:
                list(ex.map(one, pcs))
            self.q.put(("inventory", lambda: self._inv_collect_done(res, len(pcs)), "call"))
        threading.Thread(target=work, daemon=True).start()

    def _inv_collect_done(self, res, n):
        self._inv_done(None, "")
        msg = f"PC details read from {res['ok']} of {n} PCs."
        if res["fail"]:
            msg += ("\n\nNot read:\n" + "\n".join(res["fail"][:25]) +
                    "\n\nFor these, run 'Get PC details (script)... > Inventory only' once on the PC: it reports by "
                    "itself every day after that.")
        messagebox.showinfo("Inventory", msg)

    def _inv_detail(self):
        sel = [self.inv_items[i] for i in self.inv_tv.selection() if i in self.inv_items]
        if not sel:
            return
        r = self.inv_sel = sel[0]
        self.var_inv_dev.set(f"{r.get('name') or '-'}   {r.get('ip', '')}   {r.get('mac', '')}")
        lines = []
        if r.get("flags"):
            lines.append("NEEDS ATTENTION: " + ", ".join(r["flags"]))
            lines.append("")
        for k, h in (("vendor", "Maker"), ("category", "Type"), ("host", "Host name"), ("status", "Status"),
                     ("dept", "Department"), ("location", "Location"), ("user", "User"), ("os", "Windows")):
            if r.get(k):
                lines.append(f"{h:<22}{r[k]}")
        for k, h in T.HW_FIELDS:
            v = r.get(k)
            if not v or k == "software" or (k == "maker" and v == r.get("vendor")):
                continue
            v = str(v).replace(" | ", "\n" + " " * 22).replace("|", "\n" + " " * 22)
            lines.append(f"{h:<22}{v}")
        if r.get("report_time"):
            lines.append(f"{'Details from':<22}{r['report_time']}")
        if r.get("software"):
            lines.append("")
            lines.append("Installed programs:")
            lines.extend("  " + x.strip() for x in str(r["software"]).split("|") if x.strip())
        if not r.get("model") and "omputer" in str(r.get("category", "")):
            lines.append("")
            lines.append("No hardware details yet: run 'Get PC details (script)...' once on this PC "
                         "(choose 'Inventory only' - it changes nothing).")
        t = self.inv_text
        t.configure(state="normal")
        t.delete("1.0", "end")
        t.insert("1.0", "\n".join(lines))
        t.configure(state="disabled")

    def _inv_copy(self, what=None):
        r = self.inv_sel
        if not r:
            return
        txt = str(r.get("serial", "")) if what == "serial" else self.inv_text.get("1.0", "end").strip()
        self.app.clipboard_clear()
        self.app.clipboard_append(txt)
        self.app.var_status.set("Copied" + (f" serial {txt}" if what == "serial" else " the device details"))

    def _inv_drivers(self):
        r = self.inv_sel
        if not r:
            messagebox.showinfo("Drivers", "Select a PC first.")
            return
        url = T.driver_page(r.get("maker") or r.get("vendor", ""), r.get("serial", ""), r.get("model", ""))
        if r.get("serial"):
            self._inv_copy("serial")
        webbrowser.open(url)

    def _inv_refresh(self, router=True):
        c = self.app.router_client(ask=False) if router else None
        if c:
            self.var_inv_sum.set("reading host names from the router...")

            def work():
                try:
                    with c:
                        ls = c.leases()
                except Exception as e:
                    ls, err = None, str(e)
                else:
                    err = ""
                self.q.put(("inventory", lambda: self._inv_done(ls, err), "call"))
            threading.Thread(target=work, daemon=True).start()
        else:
            self._inv_done(self.inv_leases, "")

    def _inv_done(self, leases, err):
        if leases is not None:
            self.inv_leases = leases
        elif not self.inv_leases and (self.app.raw or {}).get("leases"):  # host names the last scan read
            self.inv_leases = [{"mac-address": m, "address": v.get("ip", ""), "host-name": v.get("host", "")}
                               for m, v in self.app.raw["leases"].items()]
        self.inv_rows = T.inventory_rows(self.app.devices, self.app.db, self.inv_leases)
        self._inv_fill()
        if err:
            self.var_inv_sum.set(self.var_inv_sum.get() + f"   (router: {err})")

    def _inv_fill(self):
        q = self.var_inv_q.get().strip().lower()
        show = self.var_inv_show.get()
        tv = self.inv_tv
        tv.delete(*tv.get_children())
        self.inv_items = {}
        n = 0
        for r in self.inv_rows:
            if q and q not in " ".join(str(v) for v in r.values()).lower():
                continue
            if (show == "Online now" and not r["online"] or show == "PCs with details" and not T.pc_has_details(r) or
                    show == "PCs without details" and (T.pc_has_details(r) or not T.is_computer(r)) or
                    show == "Not tagged" and (r["dept"] or r["location"]) or show == "Randomized MAC" and not r["random"]
                    or show in T.INV_FILTERS and not T.INV_FILTERS[show](r)):
                continue
            # Rakesh, 24 Dec: colour priority - permanent-critical AND offline beats everything else
            # (bright red band), then driver/attention flag (warn, red text), then plain-offline guest
            # devices (muted grey), then normal online rows (no tag).
            if (not r["online"]) and r.get("permanent_crit"):
                tag_set = ("off_perm",)
            elif r.get("flags"):
                tag_set = ("warn",)
            elif not r["online"]:
                tag_set = ("off",)
            else:
                tag_set = ()
            iid = tv.insert("", "end", text=r["name"] or "-", values=tuple(r.get(c[0], "") for c in T.INV_COLS[1:]),
                            tags=tag_set)
            self.inv_items[iid] = r
            n += 1
        pcs = sum(1 for r in self.inv_rows if T.pc_has_details(r))
        att = sum(1 for r in self.inv_rows if r.get("flags"))
        self.var_inv_sum.set(f"{n} shown of {len(self.inv_rows)} devices  |  online {sum(r['online'] for r in self.inv_rows)}"
                             f"  |  PCs with hardware details {pcs}  |  needing attention {att}  |  "
                             + ("router host names included" if self.inv_leases else
                                "tip: a router login in Setup adds the host name of every device"))

    def _inv_tag(self):
        sel = [self.inv_items[i] for i in self.inv_tv.selection() if i in self.inv_items]
        devs = []
        for r in sel:
            if not r["mac"]:
                continue
            d = next((x for x in self.app.devices if x.get("mac") == r["mac"]), None)
            devs.append(d or {"mac": r["mac"], "ip": r["ip"], "name": r["name"]})
        if not devs:
            messagebox.showinfo("Inventory", "Select one or more devices (Ctrl / Shift + click).")
            return
        dlg = nd_tabs.TagDialog(self.app, devs)
        dlg.bind("<Destroy>", lambda e: self._inv_done(None, "") if e.widget is dlg else None, add="+")

    def _inv_export(self):
        os.makedirs(core.REPORT_DIR, exist_ok=True)
        p = filedialog.asksaveasfilename(initialdir=core.REPORT_DIR,
                                         initialfile=time.strftime("network-inventory-%Y%m%d.xlsx"),
                                         defaultextension=".xlsx",
                                         filetypes=[("Excel workbook", "*.xlsx"), ("CSV", "*.csv")])
        if not p:
            return
        try:
            if p.lower().endswith(".csv"):
                T.export_inventory_csv(p, self.inv_rows)
            else:
                T.export_inventory_xlsx(p, self.inv_rows)
        except OSError as e:
            messagebox.showerror("Inventory", f"Could not save the file (is it open in Excel?): {e}")
            return
        self.app.var_status.set(f"Inventory saved: {p} - edit Name, Department, Location, Owner, Serial no., "
                                "Purchase date, Warranty until, Router port or Notes in Excel, then "
                                "'Import edited Excel sheet'.")
        self.app.open_folder(os.path.dirname(p))

    def _inv_import(self):
        p = filedialog.askopenfilename(initialdir=core.REPORT_DIR,
                                       filetypes=[("Excel workbook or CSV", "*.xlsx *.csv")])
        if not p:
            return
        try:
            devs, cells, skipped = T.inventory_import(T.inventory_table(p), self.app.db, self.inv_rows)
        except Exception as e:  # noqa: BLE001 - a damaged or foreign file: say so, change nothing
            messagebox.showerror("Inventory", f"Could not read this sheet: {e}")
            return
        if devs:
            core.save_db(self.app.db)
            self.app.after_tags_changed()
            self._inv_refresh(router=False)
        messagebox.showinfo("Inventory", f"{cells} change(s) on {devs} device(s) taken from the sheet."
                            + (f"\n{skipped} row(s) skipped: MAC missing or not a device of this network."
                               if skipped else "")
                            + ("" if devs else "\nNothing was different from what the app already has."))

    # ------------------------------------------------------------------ PC health (agent findings)
    def _build_pchealth(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Refresh", style="Big.TButton", command=self._pchealth_refresh).pack(side="left")
        ttk.Button(row, text="Run 'Fix my PC' on the selected PC",
                   command=self._pchealth_fix).pack(side="left", padx=6)
        ttk.Button(row, text="Full report from this PC",
                   command=self._pchealth_report).pack(side="left", padx=3)
        for job, label in PH.JOBS.items():
            ttk.Button(row, text=label, command=lambda j=job: self._pchealth_job(j)).pack(side="left", padx=3)
        self.var_pch = tk.StringVar(value="reading...")
        ttk.Label(row, textvariable=self.var_pch, foreground="#667085").pack(side="left", padx=10)
        cols = ("sev", "pc", "what", "seen", "count")
        heads = ("Level", "PC", "What to do", "Last seen", "Times")
        self.pch_tv = nd_tabs.UI["make_tree"](f, cols, heads, (80, 150, 560, 120, 55), first=("Problem", 440))
        self.pch_tv.tag_configure("critical", foreground=TH.BAD)
        self.pch_tv.tag_configure("warning", foreground=TH.WARN)
        self.pch_tv.tag_configure("ok", foreground=TH.MUTED)
        self.pch_tv.tag_configure("old", foreground=TH.MUTED)
        self.pch_rows = {}
        self._pchealth_refresh()

    def _pchealth_refresh(self):
        app = self.app
        tv = self.pch_tv
        tv.delete(*tv.get_children())
        self.pch_rows = {}
        # Read and summarise independently so one bad record can never blank the whole tab. If read_health
        # throws, we still try with what we can; if rows_to_issues throws, we fall back to the raw rows so the
        # PC's problems still show instead of a blank table with an error (Rakesh, 9 Dec: tab blank + unpack err).
        rows = []
        try:
            folder = EP.default_dirs((app._settings() or {}).get("endpoint_dir") or "")
            rows = EP.read_health(folder, since_days=30)
        except Exception as e:  # noqa: BLE001
            self.var_pch.set(f"could not read the agents' reports: {e}")
            rows = []
        issues = PH.rows_to_issues_safe(rows)   # never raises; shows raw problems if summarising fails
        for g in issues:
            tag = g["sev"] if g["current"] else "old"
            iid = tv.insert("", "end", text=g["title"],
                            values=(g["sev"].upper() if g["sev"] != "ok" else "done", g["pc"], g["what"],
                                    time.strftime("%d-%b %H:%M", time.localtime(g["last"])), g["count"]),
                            tags=(tag,))
            self.pch_rows[iid] = g
        # say what happened to anything we asked a PC to do, so a button never looks ignored
        waiting = []
        jobs = (app._settings() or {}).get("pc_jobs") or {}
        for key, asked in list(jobs.items()):
            job, _, pc = str(key).partition("|")
            state = PH.job_state(issues, job, pc, asked)
            if state == "done":
                try:
                    os.remove(PH.job_path((app._settings() or {}).get("endpoint_dir") or "", job, pc))
                except OSError:
                    pass
                jobs.pop(key, None)
            elif state == "waiting" and time.time() - asked < 7 * 86400:
                waiting.append(f"{pc}: {PH.JOBS.get(job, job)}")
            else:
                jobs.pop(key, None)
        note = ("   Waiting for: " + "; ".join(waiting)) if waiting else ""
        # A clean that is running now, with the step it is on and what is left (Rakesh, 1 Dec).
        live = ""
        try:
            now = time.time()
            lines = [PG.summary(p, now) for p in PG.read_all(folder, now)]
            live = "   " + "   |   ".join([x for x in lines if x][:3])
        except Exception:  # noqa: BLE001
            live = ""
        self.var_pch.set(PH.summary(issues) + note + (live if live.strip() else ""))

    def _pchealth_job(self, job):
        """Ask the selected PC's agent to do a job it cannot be told to do any other way: Windows' own memory
        test or a file-system repair (both run before Windows at the next restart), or an immediate copy of
        the users' files to the IT PC. The request is a file in the share; the agent reads it within ~5 min."""
        sel = self.pch_tv.selection()
        if not sel or sel[0] not in self.pch_rows:
            messagebox.showinfo(APP, "Select a line for the PC you mean first.")
            return
        pc = self.pch_rows[sel[0]]["pc"]
        share = (self.app._settings() or {}).get("endpoint_dir") or ""
        path = PH.job_path(share, job, pc)
        if not path:
            messagebox.showinfo(APP, "Set the shared folder in Setup first - that is how a PC is asked to do "
                                     "a job.")
            return
        ask = {"ramtest": f"Run Windows' own memory test on {pc} at its next restart?\n\nIt runs before "
                          f"Windows and takes 10-20 minutes. The user cannot use the PC while it runs.",
               "chkdsk": f"Schedule a file-system repair on {pc} at its next restart?\n\nIt runs before "
                         f"Windows. On a large or damaged disk it can take a long time.",
               "evacuate": f"Copy the users' Desktop, Documents and Pictures from {pc} to this PC now?\n\n"
                           f"Copy only - nothing on {pc} is moved, changed or deleted."}[job]
        if not messagebox.askyesno(APP, ask):
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="ascii") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
        except OSError as e:
            messagebox.showerror(APP, f"Could not write the request to the shared folder:\n{e}")
            return
        self.app._settings().setdefault("pc_jobs", {})[f"{job}|{pc}"] = time.time()
        self.app._save_settings()
        self.var_pch.set(f"Asked {pc} to: {PH.JOBS[job]} - its agent picks the job up within about 5 minutes.")

    def _pchealth_fix(self):
        """Run the full 'Fix my PC' on the PC of the selected row (the agent's own weekly tidy-up is the safe
        half; this is the one that also empties the Recycle Bin and restarts Explorer)."""
        sel = self.pch_tv.selection()
        if not sel or sel[0] not in self.pch_rows:
            messagebox.showinfo(APP, "Select a PC in the list first.")
            return
        pc = self.pch_rows[sel[0]]["pc"]
        if hasattr(self.app, "run_fix_on_pc"):
            self.app.run_fix_on_pc(pc)
        else:
            messagebox.showinfo(APP, f"Open the Computers tab and press 'Fix my PC' for {pc}.")

    # ------------------------------------------------------------------ passkey prompts
    def _build_passkey(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Check now", style="Big.TButton", command=self._passkey_refresh).pack(side="left")
        ttk.Button(row, text="This program is expected",
                   command=lambda: self._passkey_mark(True)).pack(side="left", padx=6)
        ttk.Button(row, text="Not mine - keep warning",
                   command=lambda: self._passkey_mark(False)).pack(side="left")
        self.var_pk = tk.StringVar(value="reading...")
        ttk.Label(row, textvariable=self.var_pk, foreground="#667085").pack(side="left", padx=10)
        cols = ("level", "site", "count", "last", "pc", "what")
        heads = ("Verdict", "Website", "Times", "Last seen", "PC", "What to do")
        self.pk_tv = nd_tabs.UI["make_tree"](f, cols, heads, (90, 150, 55, 140, 120, 560), first=("Program", 230))
        self.pk_tv.tag_configure("critical", foreground=TH.BAD)
        self.pk_tv.tag_configure("warning", foreground=TH.WARN)
        self.pk_tv.tag_configure("note", foreground=TH.MUTED)
        self.pk_rows = {}
        self._passkey_refresh()

    def _passkey_refresh(self):
        """This PC's own prompts plus every agent PC's, judged by the same rules (nd_passkey)."""
        app = self.app
        tv = self.pk_tv
        tv.delete(*tv.get_children())
        self.pk_rows = {}
        allowed = app.passkey_allowed()
        groups = []
        try:
            me = PK.judge(app.passkey_rows(), allowed)
        except Exception as e:  # noqa: BLE001
            me = []
            self.var_pk.set(f"could not read this PC's log: {e}")
        groups += [("this PC", g) for g in me]
        try:
            folder = EP.default_dirs((app._settings() or {}).get("endpoint_dir") or "")
            for pc, rows in EP.read_passkey(folder, since_days=14).items():
                groups += [(pc, g) for g in PK.judge(rows, allowed)]
        except Exception:  # noqa: BLE001
            pass
        order = {"critical": 0, "warning": 1, "note": 2}
        groups.sort(key=lambda x: (order[x[1]["level"]], -x[1]["last"]))
        for pc, g in groups:
            iid = tv.insert("", "end", text=g["app"] or g["exe"],
                            values=(g["level"].upper() if g["level"] != "note" else "ok", g["sites"], g["count"],
                                    time.strftime("%d-%b %H:%M", time.localtime(g["last"])), pc, g["what"]),
                            tags=(g["level"],))
            self.pk_rows[iid] = g
        if me or groups:
            self.var_pk.set(PK.summary([g for _pc, g in groups]))
        elif not core.IS_WIN:
            self.var_pk.set("Windows only - this log exists on Windows PCs.")
        else:
            self.var_pk.set("No passkey request recorded yet.")

    def _passkey_mark(self, expected):
        """Mark the selected program as expected (stops the alerts) or put it back under watch."""
        sel = self.pk_tv.selection()
        if not sel or sel[0] not in self.pk_rows:
            messagebox.showinfo(APP, "Select a program in the list first.")
            return
        g = self.pk_rows[sel[0]]
        if expected and not messagebox.askyesno(APP, f"Treat passkey requests from {g['app'] or g['exe']} as "
                                                     f"expected?\n\nOnly do this for a program you started "
                                                     f"yourself. Network Doctor will stop alerting about it."):
            return
        self.app.passkey_allow(g["exe"], expected)
        self._passkey_refresh()

    def _build_login(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Check now", style="Big.TButton", command=self._login_refresh).pack(side="left", padx=4)
        ttk.Button(row, text="Look up outside IPs", command=lambda: self._login_refresh(lookup=True)).pack(
            side="left", padx=4)
        ttk.Label(row, text="  Failed logins - from the PC agents AND the router log (admin via web). Outside "
                            "attackers are shown first, in red, with who the IP belongs to.",
                  foreground="#667085").pack(side="left")
        self._out_box(f, "login")
        self._login_refresh()

    def _login_ctx(self):
        """Local facts so an IP seen in a log line can be judged: this PC, the router, the LAN, known devices."""
        app = self.app
        known = set()
        try:
            for d in (app.devices or []):
                if d.get("ip"):
                    known.add(d["ip"])
        except Exception:  # noqa: BLE001
            pass
        return {"lan_cidr": getattr(app, "net", None), "this_ip": getattr(app, "lip", None),
                "gateway": getattr(app, "gw", None), "known_ips": known,
                "public_ip": (app._settings() or {}).get("office_public_ip") or None}

    def _router_login_fails(self):
        """Failed logins the ROUTER reported over syslog (the 'login failure for user admin from X via web' lines in
        the screenshot). Grouped by source IP so 300 identical tries show as one attacker with a count."""
        mon = getattr(self.app, "mon", None)
        if not mon:
            return []
        try:
            evs = mon.events_copy()
        except Exception:  # noqa: BLE001
            return []
        groups = {}
        for e in evs:
            if e.get("kind") != "login_fail":
                continue
            d = e.get("data") or {}
            ip = d.get("ip") or ""
            if not ip:
                continue
            g = groups.setdefault(ip, {"ip": ip, "users": set(), "fails": 0, "first": e["t"], "last": e["t"]})
            g["fails"] += 1
            if d.get("user"):
                g["users"].add(d["user"])
            g["first"] = min(g["first"], e["t"])
            g["last"] = max(g["last"], e["t"])
        return sorted(groups.values(), key=lambda g: g["fails"], reverse=True)

    def _login_refresh(self, lookup=False):
        import nd_ipintel as IP
        t = self.texts["login"]

        def show(lines):
            if not t.winfo_exists():
                return
            t.configure(state="normal")
            t.delete("1.0", "end")
            for text, kind in lines:
                t.insert("end", "  " + text + "\n", {"ok": "ok", "warn": "warn", "crit": "crit"}.get(kind, "mute"))
            t.configure(state="disabled")

        app = self.app
        ctx = self._login_ctx()
        lines = []

        # --- 1) The ROUTER's own login-failure log (brute force on the router itself: admin via web) ---
        rfails = self._router_login_fails()
        if rfails:
            total = sum(g["fails"] for g in rfails)
            lines.append((f"ROUTER login attacks: {total} failed tries from {len(rfails)} IP(s) (from the router log)",
                          "crit"))
            lines.append(("", "mute"))
            for g in rfails[:25]:
                v = IP.describe(g["ip"], ctx, do_lookup=lookup)
                users = ", ".join(sorted(g["users"])) or "admin"
                last = time.strftime("%d-%b %H:%M", time.localtime(g["last"]))
                mark = "crit" if v["code"] == "outside" else "warn" if v["code"] in ("lan", "known_device") else "ok"
                lines.append((f"[{v['label']}]  {g['fails']} tries  user '{users}'  from {g['ip']}  (last {last})",
                              mark))
                lines.append(("       " + v["summary"], "mute"))
                if v["code"] == "outside" and not lookup:
                    pass
            if not lookup:
                lines.append(("", "mute"))
                lines.append(("Tip: click 'Look up outside IPs' to fetch each attacker's ISP, country and whether it "
                              "is a data-centre / attack server.", "mute"))
            lines.append(("", "mute"))
            lines.append(("To STOP these: on the router, IP > Services, set www/winbox/ssh/api 'Available From' to "
                          "your LAN only; rename the 'admin' user; update RouterOS.", "mute"))
            lines.append(("", "mute"))

        # --- 2) Failed logins the PC agents reported (someone trying a Windows account) ---
        folder = EP.default_dirs((app._settings() or {}).get("endpoint_dir") or "")
        try:
            rows = EP.auth_history(EP.read_auth(folder, since_days=7), list(app.devices))
        except Exception as e:  # noqa: BLE001
            rows = []
            if not rfails:
                show([(f"Could not read the login log: {e}", "warn")])
                return
        if rows:
            ext = [g for g in rows if g["scope"] == "external"]
            lines.append((f"PC login failures: {len(rows)} source(s) in the last 7 days"
                          + (f" - {len(ext)} from OUTSIDE your network" if ext else ""),
                          "warn" if ext else "mute"))
            lines.append(("", "mute"))
            # Plain words for HOW the login was attempted, so Rakesh can tell at a glance whether it is someone at
            # the keyboard, a remote-desktop (RDP) attempt, a network/share login, or Network Doctor's own agent -
            # not just a count (Rakesh, 17 Dec: "not giving proper details - who, remote or physical or network").
            def how_words(logon, scope):
                lg = (logon or "").lower()
                if "rdp" in lg or lg == "10":
                    return "REMOTE desktop (RDP) - someone connecting in"
                if "network" in lg or lg == "3":
                    return "over the NETWORK (a share / network login)"
                if "console" in lg or lg == "2":
                    return "PHYSICALLY at the keyboard of this PC"
                if "service" in lg or lg in ("4", "5"):
                    return "a background service / scheduled task on the PC"
                if "unlock" in lg or lg == "7":
                    return "unlocking the screen at the PC"
                return "logon type " + (logon or "?")

            for g in rows:
                kind = "warn" if g["scope"] == "external" else "ok" if g["scope"] == "internal" else "mute"
                tag = {"external": "[OUTSIDE / internet]", "internal": "[inside your network]",
                       "local": "[at this PC]"}[g["scope"]]
                lines.append((f"{tag}  {g['fails']} failed tries  for account '{g['account']}'  on {g['pc']}", kind))
                # who + how, spelled out
                src = g.get("source") or ""
                who = g.get("who") or ""
                lines.append((f"       How: {how_words(g.get('logon'), g['scope'])}", "mute"))
                lines.append((f"       From: {src or 'this PC'}  ({who})", "mute"))
                # for an outside IP, add ISP / country / data-centre details (and tell it apart from the app itself)
                m = re.search(r"(\d+\.\d+\.\d+\.\d+)", src)
                if m:
                    v = IP.describe(m.group(1), ctx, do_lookup=lookup)
                    if v["code"] in ("this_pc", "gateway", "own_wan"):
                        lines.append(("       This is " + v["label"] + " - NOT an attacker.", "ok"))
                    elif v["code"] == "outside":
                        lines.append(("       " + (v["summary"] if lookup else
                                      "Outside the network - click 'Look up outside IPs' for who owns this IP."),
                                      "warn"))
                lines.append((f"       Last seen: {g['last']}", "mute"))
                lines.append(("", "mute"))

        if not lines:
            show([("No failed logins recorded yet. Router attacks appear here once the router sends its log (Setup > "
                   "router syslog); PC attacks appear once the agent is installed on the PCs you want watched.",
                   "mute")])
            return
        show(lines)

    def _build_mac(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        ttk.Label(row, text="MAC:").pack(side="left")
        self.var_mac = tk.StringVar()
        e = ttk.Entry(row, textvariable=self.var_mac, width=26)
        e.pack(side="left", padx=4)
        e.bind("<Return>", lambda ev: self._mac())
        ttk.Button(row, text="Look up", style="Big.TButton", command=self._mac).pack(side="left", padx=4)
        ttk.Button(row, text="Find it on the network (asks the router)", command=self._mac_find).pack(
            side="left", padx=4)
        ttk.Button(row, text="Router ports (devices on each)", command=self._router_ports).pack(side="left", padx=4)
        ttk.Label(row, text="  any format: 00-11-22-33-44-55, 0011.2233.4455, 001122334455 (first 6 digits are enough "
                            "for the vendor)", foreground="#667085").pack(side="left")
        self._out_box(f, "mac")

    def _mac(self):
        t = self.texts["mac"]
        t.configure(state="normal")
        t.delete("1.0", "end")
        raw = self.var_mac.get().strip()
        hexs = "".join(c for c in raw if c in "0123456789abcdefABCDEF")
        if 6 <= len(hexs) < 12:
            hexs = hexs + "0" * (12 - len(hexs))
        try:
            rows = NT.mac_info(hexs if len(hexs) == 12 else raw, self.app.oui)
            for k, v in rows:
                t.insert("end", f"  {k:<20}{v}\n")
            mac = core.norm_mac(hexs)
            d = next((d for d in self.app.devices if d.get("mac") == mac), None)
            h = (self.app.db.get("devices") or {}).get(mac)
            tag = T.tags_of(self.app.db).get(mac, {})
            if d:
                t.insert("end", f"\n  On the network now: {d.get('name') or '-'}  {d.get('ip')}  ({d.get('category')})\n",
                         "ok")
            elif h:
                t.insert("end", f"\n  Seen before: last {h.get('last_seen', '?')} at {h.get('ip', '?')}\n", "warn")
            else:
                t.insert("end", "\n  Never seen on this network by Network Doctor.\n", "mute")
            if tag:
                t.insert("end", "  Tag: " + ", ".join(f"{k} {v}" for k, v in tag.items()) + "\n")
        except ValueError as e:
            t.insert("end", str(e), "crit")
        t.configure(state="disabled")

    def _router_ports(self):
        """How many devices sit on each router port - asks the router's bridge host table (read-only). A port
        with many devices has a switch on it; a port full of fake-MAC devices is the camera segment."""
        t = self.texts["mac"]

        def show(lines):
            if not t.winfo_exists():
                return
            t.configure(state="normal")
            t.delete("1.0", "end")
            for text, kind in lines:
                t.insert("end", "  " + text + "\n", {"ok": "ok", "warn": "warn"}.get(kind, "mute"))
            t.configure(state="disabled")

        show([("Asking the router which devices are on each port ...", "mute")])
        app = self.app
        devices = list(app.devices)
        with core.DB_LOCK:
            tags = T.tags_of(app.db)
        import nd_routeros as RO
        c = RO.from_settings(app._settings(), app.gw)
        if not c:
            show([("No router login saved. Setup > Router to add it.", "warn")])
            return

        def work():
            try:
                with c:
                    hosts = c.cmd("/interface/bridge/host/print")
            except Exception as e:  # noqa: BLE001
                msg = str(e)
                app.q.put(("call", lambda: show([(f"The router could not be asked: {msg}", "warn")])))
                return
            rows = T.router_port_summary(hosts, devices, tags)
            lines = [("Devices on each router port (a port with many devices has a switch on it):", "mute"), ("", "mute")]
            for port, info in rows:
                tag = "warn" if info["bogus"] else "ok"
                extra = f" - {info['bogus']} with a fake / cloned MAC (cameras)" if info["bogus"] else ""
                lines.append((f"{port}: {info['count']} device(s){extra}", tag))
                if info["named"]:
                    lines.append(("     " + ", ".join(info["named"][:12])
                                  + (" ..." if len(info["named"]) > 12 else ""), "mute"))
            if not rows:
                lines.append(("The router returned no bridge host entries (hardware offload may hide them).", "warn"))
            app.q.put(("call", lambda: show(lines)))
        threading.Thread(target=work, daemon=True).start()

    def _mac_find(self):
        """Where is this MAC? The device list, the history, and - read-only - the router's ARP table, DHCP
        leases and bridge table (which port). For a "top sender" in an alert that no scan has found."""
        mac = T.mac_query(self.var_mac.get())
        t = self.texts["mac"]

        def show(lines):
            if not t.winfo_exists():
                return
            t.configure(state="normal")
            t.delete("1.0", "end")
            for text, kind in lines:
                t.insert("end", "  " + text + "\n", {"ok": "ok", "warn": "warn"}.get(kind, "mute"))
            t.configure(state="disabled")

        if not mac:
            show([("Type the whole MAC address (12 hex digits, any format).", "warn")])
            return
        show([(f"Looking for {mac} ...", "mute")])
        app = self.app
        devices, self_mac = list(app.devices), (app.raw or {}).get("self_mac") or ""
        with core.DB_LOCK:
            history = dict(app.db.get("devices") or {})
        import nd_routeros as RO
        c = RO.from_settings(app._settings(), app.gw)

        def work():
            router = None
            if c:
                router = {}
                try:
                    with c:
                        for key, path in (("arp", "/ip/arp/print"), ("leases", "/ip/dhcp-server/lease/print"),
                                          ("hosts", "/interface/bridge/host/print")):
                            try:
                                router[key] = c.cmd(path)
                            except RO.RosError:
                                router[key] = []
                except Exception as e:  # noqa: BLE001 - shown as a line
                    router = {"error": str(e)}
            lines = [(f"MAC {mac}", "mute")]
            if router and router.get("error"):
                lines.append((f"The router could not be asked: {router['error']}", "warn"))
                router = None
            lines += T.locate_mac(mac, devices, history, router, self_mac)
            app.q.put(("call", lambda: show(lines)))
        threading.Thread(target=work, daemon=True).start()

    # ------------------------------------------------------------------ setup check
    def _build_ready(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x")
        self._run_btn(row, "ready", "Check now", self._ready)
        app = self.app
        for txt, cmd in (("Restart as Administrator", app.elevate if core.IS_WIN else None),
                         ("Allow in Windows Firewall", app.firewall if core.IS_WIN else None),
                         ("Get Npcap (packet sniffer)", lambda: webbrowser.open("https://npcap.com/#download")),
                         ("Copy router commands", app.copy_setup),
                         ("IP-MAC binding", lambda: app.show_tab("binding"))):
            if cmd:
                ttk.Button(row, text=txt, command=cmd).pack(side="left", padx=3)
        self._out_box(f, "ready")

    def _ready(self, out, stop):
        app = self.app
        good, todo = [], []

        def item(ok, text, fix=""):
            (good if ok else todo).append((text, fix))
        if core.IS_WIN:
            item(core.is_admin(), "Running as Administrator (IP-conflict rounds, firewall rule, raw tests)",
                 "Press 'Restart as Administrator' (top right), or turn on Setup > Start with Windows - it starts as "
                 "administrator without asking.")
            rule = "Network Doctor receivers" in core.run(
                ["netsh", "advfirewall", "firewall", "show", "rule", "name=Network Doctor receivers"], 10)
            item(rule, "Windows Firewall lets the router feeds in", "Press 'Allow in Windows Firewall' (as administrator).")
        item(core.scapy_ok(), "Packet sniffer (Npcap) - loop echo test, who floods broadcasts, ARP-spoofing detection",
             "Install Npcap from npcap.com (tick 'WinPcap API-compatible mode'), then restart Network Doctor."
             if core.IS_WIN else "Run Network Doctor with administrator rights (sudo) for the sniffer.")
        mon = app.mon
        item(bool(mon and mon.last_flow and time.time() - mon.last_flow < 600),
             "Router sends traffic data (NetFlow) - bandwidth per device, websites / apps, malware",
             "Paste the router commands once (button 'Copy router commands', then WinBox > New Terminal).")
        item(bool(mon and mon.last_syslog and time.time() - mon.last_syslog < 3600 * 6),
             "Router sends its log (syslog) - ether2 up/down, DHCP, IP conflicts, login attempts",
             "Same router commands as above (they set up both feeds).")
        item("loaded" in str(app.threat.status).lower() or any(c.isdigit() for c in str(app.threat.status)),
             f"Threat lists: {app.threat.status}", "Setup > Update threat lists (needs internet).")
        item(app._autostart_enabled(), "Starts with Windows / at login - keeps watching 24/7",
             "Setup > tick 'Start with Windows' on the PC that stays on.")
        item(app._interval(app.var_quick_min) is not None, "Automatic loop / conflict checks are on",
             "Setup > Automatic checks: choose a check interval.")
        if core.IS_WIN:
            dh = core.local_dhcp_enabled(app.lip)
            bound = app.lip in [b.get("ip") for b in (app.db.get("bindings") or {}).values()] if isinstance(
                app.db.get("bindings"), dict) else False
            item(dh is False or bound, f"This monitoring PC keeps the same IP ({app.lip})",
                 "The router feeds go to this IP - reserve it in the IP-MAC binding tab (this PC is always included).")
        w = T.watched(app.db)
        item(bool(w), f"Critical devices watched: {len(w)}",
             "Security > Critical devices: watch the router, server, ERP PC, DVR and switches.")
        tags = T.tags_of(app.db)
        on = [d for d in app.devices if d.get("online") and d.get("mac")]
        tagged = [d for d in on if tags.get(d["mac"], {}).get("dept") or tags.get(d["mac"], {}).get("parent")]
        if on:
            pct = 100 * len(tagged) / len(on)
            item(pct >= 60, f"Devices tagged with department / switch: {len(tagged)} of {len(on)} ({pct:.0f}%)",
                 "Devices tab: select devices > Tag... - the map can only trace problems to tagged switches / ports.")
        gear = [d for d in on if T.is_gear(d, tags) and d.get("ip") != app.gw]
        nogear_port = [d for d in gear if not tags.get(d["mac"], {}).get("router_port") and
                       not tags.get(d["mac"], {}).get("parent")]
        if gear:
            item(not nogear_port, f"Switches / access points placed on the map: {len(gear) - len(nogear_port)} of "
                                  f"{len(gear)}", "Tag each switch with the router port (or switch) it is plugged into.")
        rep = app.db.get("pc_reports") or {}
        item(bool(rep), f"PCs that ran the PC fix script: {len(rep)}",
             "IP-MAC binding > PC fix script: stops random MACs and reports each PC's name and cable speed.")
        out(f"Ready: {len(good)}     To do: {len(todo)}", "h")
        for text, fix in todo:
            out(f"\n  [ ] {text}", "warn")
            out(f"      -> {fix}")
        if good:
            out("\nAlready fine", "h")
            for text, _ in good:
                out(f"  [x] {text}", "ok")


    # ------------------------------------------------------------------ disk rescue
    # A disk that died mid-format, shows as RAW, or has vanished. The page keeps one order on purpose:
    # look (read-only) -> image -> recover from the image -> make usable. The last one destroys everything,
    # so it stays locked until the disk's own serial number is typed back, and it is never offered for the
    # disk Windows is running from. When the data is not wanted, the switch at the top says so and the
    # image/recover steps are simply skipped - nothing else changes.
    def _build_rescue(self, f):
        row = ttk.Frame(f)
        row.pack(fill="x", pady=4)
        ttk.Button(row, text="Look at the disks", style="Big.TButton",
                   command=self._rescue_look).pack(side="left")
        ttk.Button(row, text="Try to revive it", command=self._rescue_revive).pack(side="left", padx=6)
        ttk.Button(row, text="Save an image of this disk...",
                   command=self._rescue_image).pack(side="left", padx=3)
        ttk.Button(row, text="Recover files from an image...",
                   command=self._rescue_recover).pack(side="left", padx=3)
        ttk.Button(row, text="Make the disk usable again",
                   command=self._rescue_usable).pack(side="left", padx=3)
        ttk.Button(row, text="Check & protect this disk",
                   command=self._rescue_protect).pack(side="left", padx=3)
        row2 = ttk.Frame(f)
        row2.pack(fill="x")
        self.var_nodata = tk.BooleanVar(value=False)
        ttk.Checkbutton(row2, text="I do not need the files on this disk (skip the image and recovery steps)",
                        variable=self.var_nodata).pack(side="left")
        self.var_deep = tk.BooleanVar(value=True)
        ttk.Checkbutton(row2, text="Deep clean (write zeros over the whole disk - slower, revives a disk a "
                                   "quick format cannot)", variable=self.var_deep).pack(side="left", padx=12)
        cols = ("state", "size", "bus", "style", "health", "serial")
        heads = ("State", "Size", "Connected by", "Partitions", "Health", "Serial")
        self.rsc_tv = nd_tabs.UI["make_tree"](f, cols, heads, (110, 90, 110, 90, 90, 160),
                                              first=("Disk", 300))
        self.rsc_tv.tag_configure("bad", foreground=TH.BAD)
        self.rsc_tv.tag_configure("warn", foreground=TH.WARN)
        self.rsc_tv.tag_configure("ok", foreground=TH.MUTED)
        self.rsc_tv.bind("<<TreeviewSelect>>", lambda e: self._rescue_explain())
        self.rsc_disks = {}
        self.rsc_done = set()
        self._out_box(f, "rescue")
        self._rescue_say(
            "Press 'Look at the disks'. Nothing is written to any disk by that - it only reads what "
            "Windows knows.\n\nIf a disk is missing from this list it is not answering at all, and no "
            "software (this tool or any other) can read or format it until it comes back. 'Try to revive "
            "it' runs everything software can try, in order, and tells you plainly when the problem has "
            "stopped being a software one.", "")

    def _rescue_say(self, text, tag="", clear=False):
        t = self.texts["rescue"]
        t.configure(state="normal")
        if clear:
            t.delete("1.0", "end")
        t.insert("end", text + "\n", tag or ())
        t.see("end")
        t.configure(state="disabled")

    def _rescue_ps(self, script, timeout=180):
        import subprocess
        if os.name != "nt":
            raise RuntimeError("This page works on Windows, where the disks are.")
        r = subprocess.run(["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", "-"],
                           input=script, capture_output=True, text=True, timeout=timeout,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        return (r.stdout or "") + (r.stderr or "")

    _DISKS_PS = (
        "Get-Disk | ForEach-Object { $d=$_; "
        "$v=@(Get-Partition -DiskNumber $d.Number -ErrorAction SilentlyContinue | "
        "Get-Volume -ErrorAction SilentlyContinue | Select-Object FileSystem,Size); "
        "[pscustomobject]@{Number=$d.Number;FriendlyName=\"$($d.FriendlyName)\";"
        "SerialNumber=\"$($d.SerialNumber)\".Trim();Size=$d.Size;PartitionStyle=\"$($d.PartitionStyle)\";"
        "OperationalStatus=\"$($d.OperationalStatus)\";HealthStatus=\"$($d.HealthStatus)\";"
        "BusType=\"$($d.BusType)\";IsBoot=$d.IsBoot;IsSystem=$d.IsSystem;volumes=$v} } | "
        "ConvertTo-Json -Depth 4 -Compress")

    def _rescue_disks(self):
        out = self._rescue_ps(self._DISKS_PS, 90)
        i = out.find("[")
        j = out.find("{") if i < 0 else i
        if j < 0:
            return []
        try:
            data = json.loads(out[j:].strip())
        except ValueError:
            return []
        return data if isinstance(data, list) else [data]

    def _rescue_look(self):
        self.status["rescue"].set("reading...")
        try:
            disks = self._rescue_disks()
        except Exception as e:  # noqa: BLE001
            self._rescue_say(f"Could not read the disks: {e}", "crit", clear=True)
            self.status["rescue"].set("failed")
            return
        tv = self.rsc_tv
        tv.delete(*tv.get_children())
        self.rsc_disks = {}
        for d in disks:
            state, _, _ = RES.verdict(d)
            size = int(d.get("Size") or 0)
            tag = {"locked": "bad", "no_table": "warn", "raw": "warn"}.get(state, "ok")
            name = f"Disk {d.get('Number')}  {d.get('FriendlyName') or ''}".strip()
            if d.get("IsBoot") or d.get("IsSystem"):
                name += "   (Windows runs from this one)"
            iid = tv.insert("", "end", text=name,
                            values=(state.replace("_", " "),
                                    f"{size / (1 << 30):.0f} GB" if size else "-",
                                    d.get("BusType") or "", d.get("PartitionStyle") or "",
                                    d.get("HealthStatus") or "", d.get("SerialNumber") or ""),
                            tags=(tag,))
            self.rsc_disks[iid] = d
        self.status["rescue"].set(f"{len(disks)} disk(s) - {time.strftime('%H:%M:%S')}")
        missing = ("\n\nIf the disk you are looking for is NOT in this list, it is not answering on the "
                   "bus. Windows Setup, Disk Management and every recovery tool see exactly the same "
                   "nothing - press 'Try to revive it'.")
        self._rescue_say("Read-only: nothing was written to any disk." + missing, "", clear=True)

    def _rescue_sel(self):
        sel = self.rsc_tv.selection()
        if not sel or sel[0] not in self.rsc_disks:
            messagebox.showinfo(APP, "Select a disk in the list first.")
            return None
        return self.rsc_disks[sel[0]]

    def _rescue_explain(self):
        sel = self.rsc_tv.selection()
        if not sel or sel[0] not in self.rsc_disks:
            return
        d = self.rsc_disks[sel[0]]
        state, meaning, can = RES.verdict(d)
        self._rescue_say(f"Disk {d.get('Number')}  {d.get('FriendlyName') or ''}\n\n{meaning}\n\n{can}",
                         "crit" if state == "locked" else "", clear=True)
        if state == "locked":
            for title, text in RES.revive_steps(d):
                self._rescue_say(f"\n{title}\n  " + text.replace("\n", "\n  "))

    def _rescue_revive(self):
        """Everything software can try, in order, re-checking after each step. It stops the moment the disk
        appears with a real size - and says so plainly when it has run out of things to try."""
        def work(out, stop):
            done = set(self.rsc_done)
            while True:
                stage = RES.next_stage(done, False)
                if stage is None:
                    break
                if stage == "rescan":
                    out("\nStep 1 - asking Windows to look again", "h")
                    for cmd, what in RES.rescan_commands():
                        out(f"  {what}")
                        self._rescue_ps(cmd, 120)
                elif stage == "controller":
                    out("\nStep 2 - resetting the disk controller (the link is dropped and brought back; "
                        "nothing on any disk is changed)", "h")
                    script = "\n".join(c for c, _ in RES.controller_reset_commands())
                    self._rescue_ps(script, 180)
                    out("  done")
                elif stage == "power":
                    out("\nStep 3 - this part needs you; software cannot cut power to a SATA port", "h")
                    for s in RES.power_steps():
                        out("  * " + s, "warn")
                    done.add(stage)
                    self.rsc_done = done
                    out("\nDo those, then press 'Look at the disks' again. If it appears, press "
                        "'Try to revive it' once more and it will go on to the last step.", "warn")
                    return
                elif stage == "linux":
                    out("\nStep 4 - the last thing software can do, and it is not Windows", "h")
                    for title, text in RES.linux_plan():
                        out(f"\n  {title}\n    " + text.replace("\n", "\n    "))
                    out("\nThat is the end of what any software can do from here.", "crit")
                    done.add(stage)
                    self.rsc_done = done
                    return
                done.add(stage)
                if stop.is_set():
                    return
                try:
                    now = self._rescue_disks()
                except Exception:  # noqa: BLE001
                    now = []
                live = [d for d in now if int(d.get("Size") or 0) > 0]
                out(f"  -> {len(now)} disk(s) seen, {len(live)} reporting a real size")
                self.q.put(("rescue", self._rescue_look, "call"))
                if len(live) > len(
                        [d for d in self.rsc_disks.values() if int(d.get("Size") or 0) > 0]):
                    out("\nA disk has come back. Image it BEFORE anything else touches it.", "ok")
                    return
            self.rsc_done = done
        self.start("rescue", work)

    def _rescue_image(self):
        d = self._rescue_sel()
        if not d:
            return
        size = int(d.get("Size") or 0)
        if not size:
            messagebox.showinfo(APP, "This disk reports no size, so there is nothing to read. Use "
                                     "'Try to revive it' first.")
            return
        dst = filedialog.asksaveasfilename(
            title="Save the image on a DIFFERENT, healthy drive", defaultextension=".img",
            initialfile=f"disk{d.get('Number')}.img", filetypes=[("Disk image", "*.img")])
        if not dst:
            return
        free = 0
        try:
            free = __import__("shutil").disk_usage(os.path.dirname(dst) or ".").free
        except OSError:
            pass
        if free and free < size:
            messagebox.showerror(APP, f"That drive has {free / (1 << 30):.0f} GB free; the image needs "
                                      f"{size / (1 << 30):.0f} GB. Choose somewhere else.")
            return

        def work(out, stop):
            out(f"Copying disk {d.get('Number')} ({size / (1 << 30):.0f} GB) to {dst}", "h")
            out("Read-only on the source. A spot that cannot be read is retried in small pieces and then "
                "left blank, so everything after it stays at its correct place in the image.\n")
            last = [0.0]

            def prog(done, total, bad):
                if time.time() - last[0] < 2:
                    return
                last[0] = time.time()
                pct = 100.0 * done / max(1, total)
                self.q.put(("rescue", f"{pct:.1f}%  -  {done >> 20} MB of {total >> 20} MB"
                                      f"{'  (' + str(bad >> 10) + ' KB unreadable)' if bad else ''}",
                            "status"))
            with open(rf"\\.\PHYSICALDRIVE{int(d['Number'])}", "rb") as src, open(dst, "wb") as out_f:
                res = RES.read_image(src, out_f, size, on_progress=prog, should_stop=stop.is_set)
            out("\n" + RES.summary(res, size), "ok" if not res["bad_bytes"] else "warn")
            out("\nNow press 'Recover files from an image...' and choose this file. The disk itself is not "
                "needed any more.", "ok")
        self.start("rescue", work)

    def _rescue_recover(self):
        img = filedialog.askopenfilename(title="The image file", filetypes=[("Disk image", "*.img *.dd *.raw"),
                                                                            ("All files", "*.*")])
        if not img:
            return
        out_dir = filedialog.askdirectory(title="Where to put the recovered files (on a healthy drive)")
        if not out_dir:
            return

        def work(out, stop):
            out(f"Scanning {os.path.basename(img)} for photos and documents", "h")
            out("Names and folders are gone - files come out as 000001.jpg, 000002.pdf and so on. Open them "
                "to see what is what.\n")
            last = [0.0]

            def prog(done, total, n):
                if time.time() - last[0] < 2:
                    return
                last[0] = time.time()
                self.q.put(("rescue", f"{100.0 * done / max(1, total):.1f}%  -  {n} files so far", "status"))
            res = CRV.carve(img, out_dir, on_progress=prog, should_stop=stop.is_set)
            out("\n" + CRV.summary(res), "ok" if res["found"] else "warn")
            if res["found"]:
                out(f"\nThey are in: {out_dir}")
        self.start("rescue", work)

    def _rescue_usable(self):
        """The destructive step. Locked behind the disk's own serial number, never offered for the disk
        Windows runs from, and - unless the files have been given up on - only after an image exists."""
        d = self._rescue_sel()
        if not d:
            return
        if RES.is_protected(d):
            messagebox.showerror(APP, "That is the disk Windows is running from. This tool will not touch it.")
            return
        serial = (d.get("SerialNumber") or "").strip()
        if not serial:
            messagebox.showerror(APP, "This disk does not report a serial number, so there is no safe way "
                                      "to be sure which disk you mean. Not continuing.")
            return
        if not int(d.get("Size") or 0):
            messagebox.showinfo(APP, "This disk reports no size. Windows cannot format what it cannot "
                                     "address - use 'Try to revive it' first; for a locked SSD the step "
                                     "that works is the Linux secure erase it shows you.")
            return
        if not self.var_nodata.get():
            if not messagebox.askyesno(APP, "Everything on this disk will be destroyed, and nothing here "
                                            "can bring it back.\n\nIf there are files you want, press No, "
                                            "save an image first and recover from it.\n\nContinue anyway?"):
                return
        typed = simpledialog.askstring(
            APP, f"Disk {d.get('Number')}  {d.get('FriendlyName') or ''}\n\nType this disk's serial number "
                 f"exactly to confirm:\n\n{serial}", parent=self.app)
        cmds = RES.make_usable_commands(d, typed or "", deep=bool(self.var_deep.get()))
        if not cmds:
            self._rescue_say("The serial did not match, so nothing was done.", "warn", clear=True)
            return

        def work(out, stop):
            out(f"Disk {d.get('Number')} - {d.get('FriendlyName') or ''}", "h")
            if self.var_deep.get():
                out("Deep clean: zeros are written over the whole disk. Roughly a minute per 10 GB - a "
                    "500 GB disk takes about an hour. Leave it running.\n", "warn")
            for c in cmds:
                out("  " + c)
                res = self._rescue_ps(c, 60 * 180)
                if res.strip():
                    out("    " + res.strip().replace("\n", "\n    "))
                if stop.is_set():
                    return
            out("\nDone. Press 'Look at the disks' - it should now show a partition and a drive letter.", "ok")
            self.q.put(("rescue", self._rescue_look, "call"))
        self.start("rescue", work)

    def _rescue_protect(self):
        """A disk that still works. Two jobs: find out whether it is already failing (its own counters, not
        a guess), and switch on the things that decide whether the next interruption costs one file or the
        whole disk. Read-only except for the Windows settings it names before changing them."""
        d = self._rescue_sel()
        if not d:
            return

        def work(out, stop):
            out(f"Disk {d.get('Number')}  {d.get('FriendlyName') or ''}", "h")
            out("\nWhat the disk says about itself (read-only)", "h")
            try:
                raw = self._rescue_ps(RES.health_command(d.get("Number")), 120)
                i = raw.find("{")
                data = json.loads(raw[i:].strip()) if i >= 0 else {}
                if isinstance(data, list):
                    data = data[0] if data else {}
            except Exception as e:  # noqa: BLE001
                out(f"  could not read the counters: {e}", "warn")
                data = {}
            for k in ("Health", "Media", "Wear", "ReadErrorsUncorrected", "ReadErrorsCorrected",
                      "PowerOnHours", "Temperature"):
                if data.get(k) not in (None, ""):
                    out(f"  {k:<24}{data[k]}")
            bad = RES.health_judge(data)
            if bad:
                out("")
                for sev, _, text in bad:
                    out("  " + text, "crit" if sev == "critical" else "warn")
                out("\n  Copy what matters off this disk FIRST. Hardening a failing disk helps nobody.",
                    "crit")
            elif data:
                out("\n  Nothing in its counters says it is failing.", "ok")

            out("\nWhy the other three died, and how this one avoids it", "h")
            for r in RES.RULES:
                out("  * " + r)

            letters = [v.get("DriveLetter") for v in (d.get("volumes") or []) if v.get("DriveLetter")]
            out("\nWindows settings worth switching on for this disk", "h")
            for what, cmd in RES.harden_commands(letters):
                out("  " + what)
                res = self._rescue_ps(cmd, 180)
                if res.strip():
                    out("    " + res.strip().replace("\n", "\n    "))
                if stop.is_set():
                    return
            out("\nDone. The agent already watches these counters a few times a day, so a disk that starts "
                "to fail says so before it goes.", "ok")
        self.start("rescue", work)

    def _pchealth_report(self):
        """Each PC's agent writes a full report about itself - verdict, what starts by itself, odd folders,
        who it talks to - a few times a day. This reads the newest one for the selected PC, with no need to
        walk over to it (Rakesh, 1 Dec)."""
        sel = self.pch_tv.selection()
        pc = self.pch_rows[sel[0]]["pc"] if sel and sel[0] in self.pch_rows else ""
        folders = EP.default_dirs((self.app._settings() or {}).get("endpoint_dir") or "")
        recs = PR.find(folders)
        if not pc:
            if not recs:
                messagebox.showinfo(APP, PR.summary(recs))
                return
            pc = recs[0]["pc"]
        text = PR.read(folders, pc)
        if not text:
            messagebox.showinfo(APP, f"{pc} has not sent a full report yet.\n\n" + PR.summary(recs))
            return
        win = tk.Toplevel(self.app)
        win.title(f"{APP} - full report from {pc}")
        win.geometry("1000x680")
        bar = ttk.Frame(win, padding=6)
        bar.pack(fill="x")
        rec = [r for r in recs if r["pc"] == pc][0]
        ttk.Label(bar, text=f"{pc}   -   written {PR.age_text(rec['when'])}   -   "
                            f"{PR.verdict_of(text)}").pack(side="left")

        def save():
            path = filedialog.asksaveasfilename(parent=win, defaultextension=".txt",
                                                initialfile=f"NetworkDoctor-{pc}.txt")
            if path:
                try:
                    with open(path, "w", encoding="utf-8") as f:
                        f.write(text)
                except OSError as e:  # noqa: BLE001
                    messagebox.showerror(APP, str(e), parent=win)
        ttk.Button(bar, text="Save as...", command=save).pack(side="right")
        box = nd_tabs.UI["text_box"](win)
        box.configure(font=("Consolas", 10))
        box.insert("1.0", text)
        box.configure(state="disabled")
