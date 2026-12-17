"""nd_theme.py - one place for how Network Doctor looks (Rakesh, 30 Nov: "make the app look more better").

The window was the raw Windows default: grey boxes, tiny rows, loud full-width colour bars, text-only menus.
Nothing here changes what the app DOES - only fonts, colours, spacing and the shape of the menu, headers,
tables and buttons. Pure Tk/ttk, no images, so it starts just as fast.

Rules kept throughout: one neutral ink/slate scale for everything, each section keeps its own accent colour
(so people still recognise where they are), white work surfaces, and nothing smaller than 9 pt.
"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk

try:                                  # the headless test harness fakes tkinter and has no font module
    from tkinter import font as tkfont
except Exception:  # noqa: BLE001
    tkfont = None

INK = "#0f172a"          # headings
TEXT = "#1f2937"         # normal text
MUTED = "#64748b"        # hints, secondary
LINE = "#dbe2ea"         # borders, rules
BG = "#eef2f7"           # window background
PANEL = "#f8fafc"        # bars behind the menu
CARD = "#ffffff"         # tables, inputs, work surfaces
SEL = "#dbeafe"          # selected row
ACCENT = "#1d4ed8"       # default accent (the blue the app already used)
OK = "#047857"
WARN = "#b45309"
BAD = "#b42318"
FAMILY = "Segoe UI"      # falls back to the system UI font where it does not exist


def font_family(root):
    """Segoe UI on Windows, the platform's own UI font elsewhere."""
    if tkfont is None:
        return FAMILY
    try:
        have = set(tkfont.families(root))
    except Exception:  # noqa: BLE001
        return FAMILY
    for f in (FAMILY, "Inter", "Ubuntu", "Cantarell", "DejaVu Sans", "Helvetica"):
        if f in have:
            return f
    return FAMILY


def apply(root):
    """Style the whole app. Returns the font family actually used."""
    st = ttk.Style(root)
    for th in ("clam", "default"):          # clam takes styling properly on every platform; vista ignores most
        try:
            st.theme_use(th)
            break
        except Exception:  # noqa: BLE001
            pass
    global FAMILY
    FAMILY = fam = font_family(root)      # every later (FAMILY, size) in the app uses the font really present
    _fonts = (("TkDefaultFont", 10, "normal"), ("TkTextFont", 10, "normal"), ("TkMenuFont", 10, "normal"),
              ("TkHeadingFont", 10, "bold"), ("TkTooltipFont", 9, "normal"), ("TkIconFont", 10, "normal"))
    for name, size, weight in (_fonts if tkfont is not None else ()):
        try:
            tkfont.nametofont(name, root=root).configure(family=fam, size=size, weight=weight)
        except Exception:  # noqa: BLE001
            pass
    try:
        root.configure(background=CARD)
        root.option_add("*Font", (fam, 10))
        root.option_add("*Toplevel.background", BG)
    except Exception:  # noqa: BLE001
        pass

    line = 16
    try:
        line = tkfont.nametofont("TkDefaultFont").metrics("linespace")
    except Exception:  # noqa: BLE001
        pass

    # The work surface is white: pages, cards and their labels all share it, so no grey patch shows up
    # behind a label or a check box sitting on a card. Grey is only the frame around the menu.
    st.configure(".", background=CARD, foreground=TEXT, font=(fam, 10), focuscolor=ACCENT)
    st.configure("TFrame", background=CARD)
    st.configure("TLabel", background=CARD, foreground=TEXT)
    st.configure("Muted.TLabel", background=CARD, foreground=MUTED)
    st.configure("TLabelframe", background=CARD, bordercolor=LINE, relief="solid", borderwidth=1)
    st.configure("TLabelframe.Label", background=CARD, foreground=INK, font=(fam, 10, "bold"))
    st.configure("TNotebook", background=CARD, bordercolor=LINE)
    st.configure("TNotebook.Tab", padding=(14, 7), font=(fam, 10))
    st.configure("TSeparator", background=LINE)
    st.configure("TProgressbar", background=ACCENT, troughcolor="#e8edf3", bordercolor=LINE,
                 lightcolor=ACCENT, darkcolor=ACCENT, thickness=14)

    # Buttons: flat, roomy, with a clear hover. The old ones were the OS default and looked cramped.
    st.configure("TButton", background="#f3f6fa", foreground=TEXT, bordercolor="#cbd5e1", relief="solid",
                 borderwidth=1, padding=(12, 6), font=(fam, 10), anchor="center", focusthickness=0)
    st.map("TButton",
           background=[("disabled", "#f8fafc"), ("pressed", "#dde5ef"), ("active", "#e8eef6")],
           foreground=[("disabled", "#94a3b8")],
           bordercolor=[("active", "#94a3b8")])
    st.configure("Big.TButton", background=ACCENT, foreground="white", bordercolor=ACCENT,
                 font=(fam, 10, "bold"), padding=(16, 7), relief="solid", borderwidth=1)
    st.map("Big.TButton",
           background=[("disabled", "#bfd0f5"), ("pressed", "#1e40af"), ("active", "#2563eb")],
           foreground=[("disabled", "#eef2ff")], bordercolor=[("active", "#2563eb")])
    st.configure("Danger.TButton", background=BAD, foreground="white", bordercolor=BAD,
                 font=(fam, 10, "bold"), padding=(16, 7), relief="flat")
    st.map("Danger.TButton", background=[("pressed", "#911c11"), ("active", "#c53727")])
    st.configure("Link.TButton", background=CARD, foreground=ACCENT, relief="flat", borderwidth=0,
                 padding=(4, 2))

    st.configure("TCheckbutton", background=CARD, foreground=TEXT, padding=(2, 3), focusthickness=0,
                 indicatorbackground=CARD, indicatorforeground=ACCENT)
    st.map("TCheckbutton", background=[("active", CARD)], foreground=[("disabled", "#94a3b8")])
    st.configure("TRadiobutton", background=CARD, foreground=TEXT, padding=(2, 3))
    st.map("TRadiobutton", background=[("active", CARD)])

    st.configure("TEntry", fieldbackground=CARD, foreground=TEXT, bordercolor="#cbd5e1", lightcolor="#cbd5e1",
                 darkcolor="#cbd5e1", insertcolor=INK, padding=(6, 5), relief="flat")
    st.map("TEntry", bordercolor=[("focus", ACCENT)], lightcolor=[("focus", ACCENT)], darkcolor=[("focus", ACCENT)])
    st.configure("TCombobox", fieldbackground=CARD, background=CARD, foreground=TEXT, bordercolor="#cbd5e1",
                 lightcolor="#cbd5e1", darkcolor="#cbd5e1", arrowcolor=MUTED, padding=(6, 4), relief="flat")
    st.map("TCombobox", fieldbackground=[("readonly", CARD)], bordercolor=[("focus", ACCENT)])
    st.configure("TSpinbox", fieldbackground=CARD, bordercolor="#cbd5e1", arrowcolor=MUTED, padding=(5, 4))
    st.configure("TMenubutton", background=CARD, foreground=TEXT, bordercolor="#cbd5e1", relief="flat",
                 padding=(8, 4))

    # The toolbar, the status strip and the summary line sit on white cards instead of floating on grey.
    st.configure("Card.TFrame", background=CARD)
    st.configure("Card.TLabel", background=CARD, foreground=TEXT)
    st.configure("CardMuted.TLabel", background=CARD, foreground=MUTED)
    st.configure("CardHead.TLabel", background=CARD, foreground=INK, font=(fam, 11, "bold"))
    st.configure("Card.TCheckbutton", background=CARD, foreground=TEXT)
    st.map("Card.TCheckbutton", background=[("active", CARD)])
    st.configure("Card.TButton", background=CARD)

    st.configure("Vertical.TScrollbar", background="#cbd5e1", troughcolor="#f1f5f9", bordercolor=CARD,
                 arrowcolor=MUTED, relief="flat", width=12)
    st.configure("Horizontal.TScrollbar", background="#cbd5e1", troughcolor="#f1f5f9", bordercolor=CARD,
                 arrowcolor=MUTED, relief="flat")
    for s in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
        st.map(s, background=[("active", "#94a3b8")])

    # Tables: white, roomy rows, a quiet heading - the default was a cramped grey grid.
    st.configure("Treeview", background=CARD, fieldbackground=CARD, foreground=TEXT, bordercolor=LINE,
                 borderwidth=1, relief="solid", rowheight=max(22, line + 6), font=(fam, 10))  # compact rows (17 Dec)
    st.configure("Treeview.Heading", background="#f1f5f9", foreground=MUTED, relief="flat",
                 font=(fam, 9, "bold"), padding=(5, 3), bordercolor=LINE)
    st.map("Treeview.Heading", background=[("active", "#e2e8f0")])
    st.map("Treeview", background=[("selected", SEL)], foreground=[("selected", INK)])

    # A pane divider people can see and grab (Rakesh, 30 Nov: "resize option not available").
    st.configure("TPanedwindow", background="#c3ccd8")
    st.configure("Sash", sashthickness=7, gripcount=0, handlesize=0, background="#c3ccd8", bordercolor="#c3ccd8")
    return fam


def tint(hex_colour, amount=0.90):
    """A very light version of a section colour, for hover and sub-bar backgrounds."""
    try:
        h = hex_colour.lstrip("#")
        r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4))
    except Exception:  # noqa: BLE001
        return PANEL
    mix = lambda c: int(round(c + (255 - c) * amount))  # noqa: E731
    return "#%02x%02x%02x" % (mix(r), mix(g), mix(b))


def page_header(parent, title, colour=ACCENT, subtitle=""):
    """The title at the top of a page: a coloured accent bar, the title in ink on white, a thin rule under it.
    (The old header was a full-width block of saturated colour on every page - loud and dated.)"""
    wrap = tk.Frame(parent, bg=CARD, highlightthickness=0)
    wrap.pack(fill="x")
    row = tk.Frame(wrap, bg=CARD)
    row.pack(fill="x")
    tk.Frame(row, bg=colour, width=5).pack(side="left", fill="y")
    box = tk.Frame(row, bg=CARD)
    box.pack(side="left", fill="x", expand=True, padx=(10, 0), pady=(3, 3))   # compact header (Rakesh, 17 Dec)
    tk.Label(box, text=title, bg=CARD, fg=INK, font=(FAMILY, 12, "bold"), anchor="w").pack(fill="x")
    if subtitle:
        tk.Label(box, text=subtitle, bg=CARD, fg=MUTED, font=(FAMILY, 9), anchor="w").pack(fill="x")
    tk.Frame(wrap, bg=LINE, height=1).pack(fill="x")
    return wrap
