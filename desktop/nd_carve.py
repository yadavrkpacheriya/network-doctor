"""nd_carve.py - pull photos and documents out of a disk image when the file system is gone (pure logic).

This never touches a disk. It reads the IMAGE FILE made by nd_rescue.read_image, scans it for the headers
that file formats start with, and writes out whatever it finds. A directory is not needed: a JPEG starts
with the same three bytes whether or not anything remembers its name.

What it cannot do, said plainly so the screen can say it too:
  * File names and folders are gone. Files come out as 000001.jpg, 000002.pdf and so on, newest-first
    ordering is impossible - only the order they sit on the disk.
  * A file stored in pieces scattered around the disk (fragmented) comes out truncated or broken. Photos
    straight off a camera or phone are usually in one piece, so they survive this well.
  * Blocks the disk could not read were filled with zeros by the imager, so a file across one is damaged.
  * On an SSD that was formatted, TRIM has usually already erased the blocks - the scan will simply find
    nothing. That is not a bug in this code.
"""
from __future__ import annotations

import os
import re
import struct

CHUNK = 8 << 20          # how much of the image is examined at a time
OVERLAP = 1 << 16        # carried between chunks so a header on a boundary is not missed
MIN_SIZE = 4096          # anything smaller than this is noise, not a file worth keeping
MAX_SIZE = 512 << 20     # one carved file is never allowed to run away

JPEG, PNG, PDF, ZIP, MP4, GIF = "jpg", "png", "pdf", "zip", "mp4", "gif"

# header -> (kind, how its end is found)
HEADERS = [
    (b"\xff\xd8\xff", JPEG),
    (b"\x89PNG\r\n\x1a\n", PNG),
    (b"%PDF-", PDF),
    (b"PK\x03\x04", ZIP),
    (b"GIF87a", GIF),
    (b"GIF89a", GIF),
]
# .docx/.xlsx/.pptx are ZIP files; this is how a carved ZIP is named correctly
OOXML = [(b"word/", "docx"), (b"xl/", "xlsx"), (b"ppt/", "pptx")]

EXT = {JPEG: ".jpg", PNG: ".png", PDF: ".pdf", GIF: ".gif", MP4: ".mp4",
       ZIP: ".zip", "docx": ".docx", "xlsx": ".xlsx", "pptx": ".pptx"}


def find_headers(buf, base=0):
    """Every file header in this buffer, as (absolute offset, kind), in disk order."""
    hits = []
    for sig, kind in HEADERS:
        start = 0
        while True:
            i = buf.find(sig, start)
            if i < 0:
                break
            hits.append((base + i, kind))
            start = i + 1
    # ftyp boxes sit 4 bytes in, so an MP4/MOV header is matched on its own
    for m in re.finditer(rb"\x00\x00\x00.ftyp", buf):
        i = m.start()
        if i >= 0:
            hits.append((base + i, MP4))
    hits.sort()
    return hits


def end_of(buf, start, kind):
    """Where this file ends inside `buf`, or None when the end is not in this buffer. `start` is relative."""
    if kind == JPEG:
        i = buf.find(b"\xff\xd9", start + 3)
        return i + 2 if i > 0 else None
    if kind == PNG:
        i = buf.find(b"IEND\xaeB`\x82", start + 8)
        return i + 8 if i > 0 else None
    if kind == GIF:
        i = buf.find(b"\x00\x3b", start + 6)
        return i + 2 if i > 0 else None
    if kind == PDF:
        last = None
        at = start
        while True:
            i = buf.find(b"%%EOF", at)
            if i < 0:
                break
            last = i + 5
            at = i + 5
        return last
    if kind == ZIP:
        i = buf.rfind(b"PK\x05\x06", start)
        if i < 0 or i + 22 > len(buf):
            return None
        try:
            comment = struct.unpack_from("<H", buf, i + 20)[0]
        except struct.error:
            return None
        return i + 22 + comment
    if kind == MP4:
        try:
            size = struct.unpack_from(">I", buf, start)[0]
        except struct.error:
            return None
        # walk the top-level boxes while they stay sane
        at, total = start, 0
        while at + 8 <= len(buf):
            try:
                size = struct.unpack_from(">I", buf, at)[0]
            except struct.error:
                break
            if size < 8 or size > MAX_SIZE:
                break
            at += size
            total += size
        return at if total >= MIN_SIZE else None
    return None


def name_zip(body):
    """A carved ZIP: Word, Excel, PowerPoint or a plain archive."""
    head = body[:4096]
    for marker, kind in OOXML:
        if marker in head:
            return kind
    return ZIP


def carve(image_path, out_dir, kinds=None, min_size=MIN_SIZE, max_size=MAX_SIZE,
          on_progress=None, should_stop=None, chunk=CHUNK, overlap=OVERLAP):
    """Scan `image_path` and write every file found into `out_dir`. Returns a summary dict:
    {"found": {kind: count}, "bytes": n, "files": [(path, kind, offset, size)], "stopped": bool}."""
    want = set(kinds) if kinds else None
    os.makedirs(out_dir, exist_ok=True)
    total = os.path.getsize(image_path)
    found, files, written, n = {}, [], 0, 0
    stopped = False
    with open(image_path, "rb") as f:
        pos = 0
        while pos < total:
            if should_stop is not None and should_stop():
                stopped = True
                break
            f.seek(pos)
            buf = f.read(chunk + overlap)
            if not buf:
                break
            for abs_off, kind in find_headers(buf, pos):
                rel = abs_off - pos
                if rel >= chunk:            # belongs to the next chunk, it will be seen there
                    continue
                if want and kind not in want and not (kind == ZIP and want & {"docx", "xlsx", "pptx"}):
                    continue
                end = end_of(buf, rel, kind)
                if end is None:
                    # the end is past this buffer: read a window big enough and look again
                    f.seek(abs_off)
                    big = f.read(min(max_size, total - abs_off))
                    end2 = end_of(big, 0, kind)
                    body = big[:end2] if end2 else None
                else:
                    body = buf[rel:end]
                if not body or len(body) < min_size or len(body) > max_size:
                    continue
                real = name_zip(body) if kind == ZIP else kind
                if want and real not in want and kind not in want:
                    continue
                n += 1
                path = os.path.join(out_dir, "%06d%s" % (n, EXT.get(real, ".bin")))
                with open(path, "wb") as out:
                    out.write(body)
                found[real] = found.get(real, 0) + 1
                files.append((path, real, abs_off, len(body)))
                written += len(body)
            pos += chunk
            if on_progress is not None:
                on_progress(min(pos, total), total, n)
    return {"found": found, "bytes": written, "files": files, "stopped": stopped}


def summary(res):
    if not res["found"]:
        return ("Nothing was found. On an SSD that was formatted this is the usual result: the controller "
                "has already erased those blocks (TRIM) and they now read as blank.")
    bits = ", ".join("%d %s" % (c, k) for k, c in sorted(res["found"].items(), key=lambda kv: -kv[1]))
    mb = res["bytes"] // (1 << 20)
    tail = " (stopped early)" if res.get("stopped") else ""
    return f"Recovered {sum(res['found'].values())} files - {bits} - {mb} MB{tail}. Names are gone; open them to see what is what."
