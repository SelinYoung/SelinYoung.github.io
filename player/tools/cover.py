#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Extract embedded album art from music files using only the stdlib.

Supported containers:
  * MP3 - ID3v2.2/2.3/2.4 APIC / PIC frames
  * FLAC - METADATA_BLOCK_PICTURE (block type 6)
  * Ogg Vorbis / Opus - METADATA_BLOCK_PICTURE in the comment header

Returns (mime_type, image_bytes) or None when no usable picture is found;
the caller then falls back to public/i/default.png.
"""

from __future__ import annotations

import base64
import struct
from pathlib import Path

MAX_TAG_BYTES = 32 * 1024 * 1024  # 8 MiB skipped 9-10 MiB covers; still far below a whole song


def _mime_of(data: bytes, hint: str = "") -> str:
    # Trust the actual magic bytes first: some taggers declare "image/jpeg"
    # while embedding PNG data, which would give the browser a wrong MIME.
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith((b"GIF87a", b"GIF89a")):
        return "image/gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    if data.startswith(b"BM"):
        return "image/bmp"
    if hint and "/" in hint:
        return hint.lower()
    return "image/jpeg"  # default when MIME is empty ("image/" or "")


def _synchsafe(b: bytes) -> int:
    return (b[0] << 21) | (b[1] << 14) | (b[2] << 7) | b[3]


def _deunsync(data: bytes) -> bytes:
    return data.replace(b"\xff\x00", b"\xff")


def _parse_apic(body: bytes, version: int) -> tuple[str, bytes] | None:
    """APIC (v2.3/2.4) or PIC (v2.2) frame payload."""
    if len(body) < 4:
        return None
    enc = body[0]  # 0 latin1, 1 UTF-16 with BOM, 2 UTF-16BE, 3 UTF-8
    if version == 2:
        # PIC: encoding(1) + 3-char image format + NUL + type + desc + NUL + data
        fmt = body[1:4].decode("latin1", "replace").lower()
        mime = "image/jpeg" if fmt.startswith("jpg") else "image/png" if fmt == "png" else ""
        pos = 4
        if pos >= len(body) or body[pos] != 0:
            return None
        pos += 1  # skip terminating NUL of the fixed 3-char format
        if pos >= len(body):
            return None
        pos += 1  # picture type
    else:
        nul = body.find(b"\x00", 1)
        if nul < 0:
            return None
        mime = body[1:nul].decode("latin1", "replace")
        pos = nul + 1
        if pos >= len(body):
            return None
        pos += 1  # picture type

    # description terminator: single NUL for latin1/UTF-8, double for UTF-16.
    # UTF-16 must be scanned on 2-byte boundaries: an ASCII character ends
    # with 0x00, so a plain find() can match one byte too early and leave a
    # stray NUL in front of the image data.
    if enc in (1, 2):
        end = -1
        for p in range(pos, len(body) - 1, 2):
            if body[p:p + 2] == b"\x00\x00":
                end = p
                break
        if end < 0:
            return None
        pos = end + 2
    else:
        end = body.find(b"\x00", pos)
        if end < 0:
            return None
        pos = end + 1
    data = body[pos:]
    return (_mime_of(data, mime), data) if data else None


def _id3(path: Path, head: bytes) -> tuple[str, bytes] | None:
    version = head[3]
    flags = head[4]
    size = _synchsafe(head[6:10])
    if size <= 0 or size > MAX_TAG_BYTES:
        return None
    with path.open("rb") as f:
        tag = f.read(10 + size)
    if len(tag) < 10 + size:
        return None

    body = tag[10:]
    if version == 3 and flags & 0x80:      # v2.3 tag-wide unsynchronisation
        body = _deunsync(body)
    elif version == 4 and flags & 0x40:     # v2.4 extended header
        ext = _synchsafe(body[:4])
        body = body[ext:]

    pos, n = 0, len(body)
    while pos + 10 <= n:
        if version == 2:
            fid = body[pos:pos + 3]
            if not fid.strip(b"\x00") or not all(65 <= c <= 90 or 48 <= c <= 57 for c in fid):
                break
            fsize = int.from_bytes(body[pos + 3:pos + 6], "big")
            fhead = 6
            fflags = 0
        else:
            fid = body[pos:pos + 4]
            if not fid.strip(b"\x00") or not all(65 <= c <= 90 or 48 <= c <= 57 for c in fid):
                break
            raw = body[pos + 4:pos + 8]
            fsize = _synchsafe(raw) if version == 4 else int.from_bytes(raw, "big")
            fhead = 10
            fflags = int.from_bytes(body[pos + 8:pos + 10], "big")
        if fsize <= 0 or pos + fhead + fsize > n:
            break
        payload = body[pos + fhead:pos + fhead + fsize]
        if version == 4 and fflags & 0x02:   # frame-level unsynchronisation
            payload = _deunsync(payload)
        if fid in (b"APIC", b"PIC"):
            if not (fflags & 0xC0):         # skip compressed / encrypted frames
                found = _parse_apic(payload, 2 if version == 2 else version)
                if found:
                    return found
        pos += fhead + fsize
    return None


def _flac_picture(data: bytes) -> tuple[str, bytes] | None:
    """Decode a FLAC PICTURE block payload (also used by Ogg covers).

    Layout (all big endian):
        uint32 picture type | uint32 mime_len | mime | uint32 desc_len | desc
        uint32 width | uint32 height | uint32 depth | uint32 indexed_colours
        uint32 data_len | image bytes
    """
    if len(data) < 32:
        return None
    try:
        p = 4  # picture type comes FIRST - omitting it shifts every field
        mime_len = int.from_bytes(data[p:p + 4], "big"); p += 4
        if mime_len > 1024 or p + mime_len > len(data):
            return None
        mime = data[p:p + mime_len].decode("latin1", "replace"); p += mime_len
        desc_len = int.from_bytes(data[p:p + 4], "big"); p += 4
        p += desc_len
        p += 16  # width, height, colour depth, indexed colours
        if p + 4 > len(data):
            return None
        data_len = int.from_bytes(data[p:p + 4], "big"); p += 4
        img = data[p:p + data_len]
    except (IndexError, ValueError):
        return None
    return (_mime_of(img, mime), img) if img else None


def _flac(path: Path) -> tuple[str, bytes] | None:
    with path.open("rb") as f:
        f.seek(4)  # skip "fLaC"
        for _ in range(64):
            hdr = f.read(4)
            if len(hdr) < 4:
                return None
            last = bool(hdr[0] & 0x80)
            btype = hdr[0] & 0x7F
            length = int.from_bytes(hdr[1:4], "big")
            if length > MAX_TAG_BYTES:
                return None
            if btype == 6:
                found = _flac_picture(f.read(length))
                if found:
                    return found
            else:
                f.seek(length, 1)
            if last:
                return None
    return None


def _ogg(path: Path) -> tuple[str, bytes] | None:
    """Find METADATA_BLOCK_PICTURE= in a Vorbis/Opus comment header."""
    with path.open("rb") as f:
        buf = f.read(MAX_TAG_BYTES)
    pos = 0
    while True:
        i = buf.find(b"OggS", pos)
        if i < 0:
            return None
        p = i + 27
        nseg = buf[i + 26]
        if p + nseg > len(buf):
            return None
        segs = buf[p:p + nseg]
        p += nseg
        packet = buf[p:p + sum(segs)]
        pos = p + sum(segs)
        cmt = None
        if packet.startswith(b"\x03vorbis"):
            q = 7
            vlen = int.from_bytes(packet[q:q + 4], "little"); q += 4 + vlen
            count = int.from_bytes(packet[q:q + 4], "little"); q += 4
            cmt = []
            for _ in range(min(count, 512)):
                clen = int.from_bytes(packet[q:q + 4], "little"); q += 4
                cmt.append(packet[q:q + clen]); q += clen
        elif packet.startswith(b"OpusTags"):
            q = 8
            vlen = int.from_bytes(packet[q:q + 4], "little"); q += 4 + vlen
            count = int.from_bytes(packet[q:q + 4], "little"); q += 4
            cmt = []
            for _ in range(min(count, 512)):
                clen = int.from_bytes(packet[q:q + 4], "little"); q += 4
                cmt.append(packet[q:q + clen]); q += clen
        if cmt:
            for c in cmt:
                if c.upper().startswith(b"METADATA_BLOCK_PICTURE="):
                    try:
                        blob = base64.b64decode(c.split(b"=", 1)[1])
                        found = _flac_picture(blob)
                        if found:
                            return found
                    except (ValueError, base64.binascii.Error):
                        pass
        if pos <= i:
            break
    return None


def extract_cover(path: Path) -> tuple[str, bytes] | None:
    """Return (mime, bytes) of the embedded picture, or None."""
    try:
        with path.open("rb") as f:
            head = f.read(10)
        if head[:3] == b"ID3":
            return _id3(path, head)
        if head[:4] == b"fLaC":
            return _flac(path)
        if head[:4] == b"OggS":
            return _ogg(path)
    except (OSError, ValueError, struct.error):
        pass
    return None
