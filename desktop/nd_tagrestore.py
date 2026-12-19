# -*- coding: utf-8 -*-
"""Get the device names / departments / types back out of a backup. Reading only - nothing is written here.

Rakesh, 19 Dec: "read backup file and get all cameras and PC tagged names again". Before the PC was wiped, a
dated backup zip of the shared folder was made. A backup can carry the tags in any of several shapes depending
on when and how it was taken, so this looks for all of them and merges what it finds:

  * device-tags.json   - the shared tag mirror the app writes ({"labels": {...}, "tags": {mac: {...}}})
  * devices_db.json    - the whole app database (its "tags", "labels" and, from older builds, "devices")
  * a tag sheet        - the CSV the Devices tab exports ("MAC","Name","Department","Location","Type",...)
  * last_scan.json     - the saved last scan; its devices still carry the name each one was showing

Returns a {"labels": {...}, "tags": {mac: {...}}} set in the same shape the app merges with nd_core.merge_tags,
plus a per-file note of what came from where, so the user can see what was found before anything is changed.
"""

import csv
import io
import json
import os
import zipfile

# the tag fields worth bringing back (same names the app stores)
FIELDS = ("name", "dept", "location", "kind", "owner", "notes", "parent", "router_port", "switch_port",
          "serial", "purchase_date", "warranty_until", "watch", "priority", "machine_id", "tag", "user")
# the CSV header the Devices tab exports -> our field names
CSV_MAP = {"mac": "mac", "name": "name", "department": "dept", "location": "location", "type": "kind",
           "connected to (mac)": "parent", "router port": "router_port", "switch port": "switch_port",
           "notes": "notes", "owner / handled by": "owner", "serial number": "serial",
           "purchase date": "purchase_date", "warranty until": "warranty_until"}
WANTED = ("device-tags.json", "devices_db.json", "last_scan.json")
MAX_BYTES = 40 * 1024 * 1024        # never read a huge file out of a backup


def _norm_mac(m):
    m = str(m or "").strip().upper().replace("-", ":")
    return m if len(m.split(":")) == 6 else ""


def _add(out, mac, fields):
    mac = _norm_mac(mac)
    if not mac:
        return 0
    kept = {k: str(v).strip() for k, v in (fields or {}).items()
            if k in FIELDS and str(v or "").strip()}
    if not kept:
        return 0
    out["tags"].setdefault(mac, {}).update(kept)
    if kept.get("name"):
        out["labels"][mac] = kept["name"]
    return 1


def from_tag_mirror(data, out):
    """device-tags.json, or the same shape inside a bigger file."""
    n = 0
    for mac, name in (data.get("labels") or {}).items():
        n += _add(out, mac, {"name": name})
    for mac, t in (data.get("tags") or {}).items():
        if isinstance(t, dict):
            n += _add(out, mac, t)
    for mac, t in (data.get("devices") or {}).items():     # older builds mirrored the scan's per-MAC store
        if isinstance(t, dict):
            n += _add(out, mac, t)
    return n


def from_last_scan(data, out):
    """last_scan.json - every device in the saved scan still carries the name it was showing."""
    n = 0
    for d in (data.get("devices") or []):
        if isinstance(d, dict) and not d.get("auto_name"):
            n += _add(out, d.get("mac"), {"name": d.get("name"), "dept": d.get("dept"),
                                          "kind": (d.get("tag") or {}).get("kind") if
                                          isinstance(d.get("tag"), dict) else ""})
    return n


def from_csv(text, out):
    """The exported tag sheet (also an edited copy of it)."""
    try:
        rows = list(csv.reader(io.StringIO(text.lstrip("\ufeff"))))
    except Exception:  # noqa: BLE001
        return 0
    if not rows:
        return 0
    head = [str(h).strip().lower() for h in rows[0]]
    cols = {}
    for i, h in enumerate(head):
        for key, field in CSV_MAP.items():
            if h.startswith(key):
                cols.setdefault(field, i)
    if "mac" not in cols:
        return 0
    n = 0
    for r in rows[1:]:
        if not any(str(x).strip() for x in r):
            continue
        vals = {f: (r[i] if i < len(r) else "") for f, i in cols.items() if f != "mac"}
        n += _add(out, r[cols["mac"]] if cols["mac"] < len(r) else "", vals)
    return n


def read_blob(name, blob, out):
    """One file out of a backup. Returns how many devices it contributed."""
    low = os.path.basename(str(name or "")).lower()
    try:
        text = blob.decode("utf-8", "replace") if isinstance(blob, bytes) else str(blob)
    except Exception:  # noqa: BLE001
        return 0
    if low.endswith(".json"):
        try:
            data = json.loads(text)
        except Exception:  # noqa: BLE001
            return 0
        if not isinstance(data, dict):
            return 0
        if low == "last_scan.json" or ("devices" in data and isinstance(data.get("devices"), list)):
            return from_last_scan(data, out)
        return from_tag_mirror(data, out)
    if low.endswith(".csv"):
        return from_csv(text, out)
    return 0


def _interesting(name):
    low = os.path.basename(str(name or "")).lower()
    return low in WANTED or (low.endswith(".csv") and ("tag" in low or "device" in low or "inventory" in low))


def read_backup(path, opener=None):
    """Read a backup .zip, or a folder, and return ({"labels","tags"}, notes).

    `notes` is a list of "<file>: N device(s)" lines, so the user sees exactly what was found and from where
    before anything is merged into the live database."""
    out = {"labels": {}, "tags": {}}
    notes = []
    opener = opener or open
    if zipfile.is_zipfile(path):
        with zipfile.ZipFile(path) as z:
            for info in z.infolist():
                if info.is_dir() or info.file_size > MAX_BYTES or not _interesting(info.filename):
                    continue
                n = read_blob(info.filename, z.read(info), out)
                if n:
                    notes.append("%s: %d device(s)" % (info.filename, n))
    elif os.path.isdir(path):
        for root, _dirs, files in os.walk(path):
            for f in files:
                full = os.path.join(root, f)
                if not _interesting(f):
                    continue
                try:
                    if os.path.getsize(full) > MAX_BYTES:
                        continue
                    with opener(full, "rb") as fh:
                        n = read_blob(f, fh.read(), out)
                except Exception:  # noqa: BLE001 - one unreadable file must never stop the restore
                    continue
                if n:
                    notes.append("%s: %d device(s)" % (os.path.relpath(full, path), n))
    elif os.path.isfile(path):
        try:
            with opener(path, "rb") as fh:
                n = read_blob(path, fh.read(), out)
            if n:
                notes.append("%s: %d device(s)" % (os.path.basename(path), n))
        except Exception:  # noqa: BLE001
            pass
    return out, notes


def summary(found, db=None):
    """A plain line: how many names/tags are in the backup, and how many of them the app does not have now."""
    tags = found.get("tags") or {}
    if not tags:
        return "No device names or tags were found in that backup."
    named = sum(1 for t in tags.values() if t.get("name"))
    new = len(tags)
    if db is not None:
        have = db.get("tags") or {}
        new = sum(1 for mac, t in tags.items()
                  if any(v and not (have.get(mac) or {}).get(k) for k, v in t.items()))
    return ("Found %d device(s) in the backup, %d of them with a name. %d would gain something they are missing "
            "now." % (len(tags), named, new))
