"""nd_view.py - every table can be shown as a TABLE (columns) or as a LIST (one line per record).

Rakesh, 30 Nov: "add list and table mode for each menus and tabs ... option for change in single current tab
or full app". On a narrow window, a projector or a laptop screen a 9-column table is unreadable; the same rows
as "Name - Column: value . Column: value" are easy to read. Both views are the SAME Treeview, so every page
keeps its sorting, filtering, selection, double-click and refresh code exactly as it is:

  table mode: all columns shown, the first column at its normal width;
  list  mode: the data columns are hidden and each row's first cell carries the whole record as one line.

The choice is remembered per page and can be applied to the whole app at once.
"""
from __future__ import annotations

TABLE, LIST = "table", "list"
SEP = "  ·  "               # between the fields of a list line
_trees = []                      # every table ever built (weakly: dead widgets are dropped on the next pass)
_mode = {"__all__": TABLE}       # page key -> mode, plus "__all__" for pages with no choice of their own
_on_change = []


def modes():
    return dict(_mode)


def load(saved):
    """Take the modes saved in settings (a dict page -> 'table'/'list')."""
    if isinstance(saved, dict):
        for k, v in saved.items():
            if v in (TABLE, LIST) and isinstance(k, str):
                _mode[k] = v
    _mode.setdefault("__all__", TABLE)


def mode_for(page):
    return _mode.get(page or "", _mode["__all__"])


def set_mode(mode, page=None):
    """set_mode(mode) sets the whole app (and forgets per-page choices); set_mode(mode, page) only that page."""
    if mode not in (TABLE, LIST):
        return
    if page:
        _mode[page] = mode
    else:
        _mode.clear()
        _mode["__all__"] = mode
    for fn in list(_on_change):
        try:
            fn()
        except Exception:  # noqa: BLE001
            pass


def on_change(fn):
    _on_change.append(fn)


def register(tv, heads, first_head=""):
    """make_tree() calls this for every table. `heads` are the column titles, in column order."""
    tv._view_heads = list(heads)
    tv._view_first = first_head
    tv._view_mode = TABLE
    tv._view_text = {}                       # iid -> the real first-column text, while list mode rewrites it
    tv._view_widths = None
    _wrap_insert(tv)
    _trees.append(tv)
    return tv


def _alive(tv):
    try:
        return bool(tv.winfo_exists())
    except Exception:  # noqa: BLE001
        return False


def line_for(text, values, heads):
    """One record as a single line: the name first, then every field that has something in it."""
    bits = []
    for head, val in zip(heads, list(values) + [""] * len(heads)):
        val = "" if val is None else str(val).strip()
        if not val or val == "-" or not str(head).strip():
            continue
        bits.append(f"{head}: {val}")
    name = str(text or "").strip()
    return (name + (SEP if name and bits else "") + SEP.join(bits)) or name


def _wrap_insert(tv):
    """Rows added while the list view is on are written as one line straight away."""
    real = tv.insert

    def insert(parent="", index="end", **kw):
        iid = real(parent, index, **kw)
        if getattr(tv, "_view_mode", TABLE) == LIST:
            _row_to_list(tv, iid)
        return iid

    tv.insert = insert
    real_delete = tv.delete

    def delete(*iids):
        for i in iids:                       # a deleted group takes its children's saved names with it
            for sub in [i] + list(_walk(tv, i)):
                tv._view_text.pop(sub, None)
        return real_delete(*iids)

    tv.delete = delete


def _row_to_list(tv, iid):
    try:
        if iid in tv._view_text:
            return
        text = tv.item(iid, "text")
        vals = [tv.set(iid, c) for c in tv["columns"]]
        tv._view_text[iid] = text
        tv.item(iid, text=line_for(text, vals, tv._view_heads))
    except Exception:  # noqa: BLE001
        pass


def _row_to_table(tv, iid):
    try:
        if iid in tv._view_text:
            tv.item(iid, text=tv._view_text.pop(iid))
    except Exception:  # noqa: BLE001
        pass


def _walk(tv, parent=""):
    for iid in tv.get_children(parent):
        yield iid
        for sub in _walk(tv, iid):
            yield sub


def apply_to(tv, mode):
    """Switch one table. Safe to call with the mode it already has."""
    if not _alive(tv):
        return
    if getattr(tv, "_view_mode", TABLE) == mode:
        return
    tv._view_mode = mode
    cols = list(tv["columns"])
    if mode == LIST:
        if tv._view_widths is None:
            tv._view_widths = (tv.column("#0", "width"), tv.column("#0", "stretch"))
        for iid in list(_walk(tv)):
            _row_to_list(tv, iid)
        try:
            tv.configure(displaycolumns=())
            tv.column("#0", width=max(600, tv.winfo_width() - 24), stretch=True)
            tv.heading("#0", text=(tv._view_first or "Row") + " - list view")
        except Exception:  # noqa: BLE001
            pass
    else:
        for iid in list(_walk(tv)):
            _row_to_table(tv, iid)
        try:
            tv.configure(displaycolumns=cols)
            if tv._view_widths:
                tv.column("#0", width=tv._view_widths[0], stretch=tv._view_widths[1])
            if tv._view_first:
                tv.heading("#0", text=tv._view_first)
        except Exception:  # noqa: BLE001
            pass


def refresh(page_of=None):
    """Put every live table into the mode its page asks for. `page_of(tv)` says which page a table is on."""
    alive = []
    for tv in _trees:
        if not _alive(tv):
            continue
        alive.append(tv)
        page = ""
        if page_of is not None:
            try:
                page = page_of(tv) or ""
            except Exception:  # noqa: BLE001
                page = ""
        apply_to(tv, mode_for(page))
    _trees[:] = alive
