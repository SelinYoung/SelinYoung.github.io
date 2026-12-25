#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Normalize embedded album art to PNG, in place, at build time.

Supported: MP3 ID3v2.2/2.3/2.4 (PIC/APIC) and FLAC METADATA_BLOCK_PICTURE.
Ogg/Opus is not rewritten: static/js/cover.js reads its embedded picture
directly in the browser. No cover files are exported by the build anymore.
This is an optional format cleanup - the player handles other image formats
too, so normalization is not required for a cover to show up.

Idempotent: a file whose picture is already real PNG data is left untouched.
Rewrites go through a sibling ".covertmp" file and os.replace(), so the
original is never truncated; audio frames are streamed in 1 MiB chunks and
never loaded into memory. Build-time only dependency: Pillow.
"""

from __future__ import annotations

import io
import os
import shutil
import struct
from pathlib import Path

from cover import MAX_TAG_BYTES, _mime_of, _synchsafe

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
CHUNK = 1024 * 1024


# --------------------------------------------------------------------------
# image conversion
# --------------------------------------------------------------------------

def png_size(blob: bytes) -> tuple[int, int]:
    from PIL import Image
    with Image.open(io.BytesIO(blob)) as im:
        return im.size


def to_png(blob: bytes) -> tuple[bytes, tuple[int, int]] | None:
    """Return (png_bytes, (w, h)), or None when the picture is already PNG."""
    from PIL import Image

    im = Image.open(io.BytesIO(blob))
    im.load()
    if blob.startswith(PNG_MAGIC) and im.format == "PNG":
        return None
    im = im.convert("RGB")
    out = io.BytesIO()
    im.save(out, format="PNG", optimize=True)
    return out.getvalue(), im.size


# --------------------------------------------------------------------------
# MP3 / ID3v2
# --------------------------------------------------------------------------

def _apic_parts(payload: bytes, version: int):
    """Return (png_prefix, declared_mime, image_bytes) for an APIC/PIC payload.

    png_prefix is everything before the image bytes with the MIME/format field
    already replaced by "image/png" (or "PNG"), so the caller only appends the
    new image bytes. Returns None when the layout cannot be parsed.
    """
    if len(payload) < 4:
        return None
    enc = payload[0]
    if version == 2:
        # PIC: enc(1) + 3-char format + NUL + picture type + desc + image
        if payload[4:5] != b"\x00":
            return None
        mime = payload[1:4].decode("latin1", "replace")
        desc_pos = 6  # after enc + format + NUL + picture type
        head = payload[:1] + b"PNG"
        rest_start = 4  # NUL + picture type + description
    else:
        nul = payload.find(b"\x00", 1)
        if nul < 0:
            return None
        mime = payload[1:nul].decode("latin1", "replace")
        desc_pos = nul + 2  # after MIME terminator + picture type
        head = payload[:1] + b"image/png\x00"
        rest_start = nul + 1  # picture type + description

    # description terminator: single NUL for latin1/UTF-8, double for UTF-16.
    # UTF-16 must be scanned on 2-byte boundaries: an ASCII character ends
    # with 0x00, so a plain find() can match one byte too early and leave a
    # stray NUL in front of the image data.
    if enc in (1, 2):
        end = -1
        for p in range(desc_pos, len(payload) - 1, 2):
            if payload[p:p + 2] == b"\x00\x00":
                end = p
                break
        if end < 0:
            return None
        img_start = end + 2
    else:
        end = payload.find(b"\x00", desc_pos)
        if end < 0:
            return None
        img_start = end + 1
    if img_start >= len(payload):
        return None
    return head + payload[rest_start:img_start], mime, payload[img_start:]


def _tag_size_bytes(size: int) -> bytes:
    """Synchsafe 4-byte size, used by the tag header and v2.4 frame headers."""
    return bytes(((size >> 21) & 0x7F, (size >> 14) & 0x7F,
                  (size >> 7) & 0x7F, size & 0x7F))


def _frame_size_bytes(size: int, version: int) -> bytes:
    if version == 4:
        return _tag_size_bytes(size)
    if version == 2:
        return size.to_bytes(3, "big")
    return size.to_bytes(4, "big")


def _rewrite(path: Path, audio_offset: int, new_head: bytes) -> None:
    """Atomically replace a file's header, streaming the unchanged audio data."""
    tmp = path.with_name(path.name + ".covertmp")
    expected = len(new_head) + path.stat().st_size - audio_offset
    try:
        with path.open("rb") as src, tmp.open("wb") as dst:
            dst.write(new_head)
            src.seek(audio_offset)
            shutil.copyfileobj(src, dst, CHUNK)
        if tmp.stat().st_size != expected:
            raise OSError(f"size mismatch: {tmp.stat().st_size} != {expected}")
        os.replace(tmp, path)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def normalize_mp3(path: Path) -> str:
    with path.open("rb") as f:
        head = f.read(10)
        if head[:3] != b"ID3":
            return "skip: no ID3v2"
        version, flags = head[3], head[4]
        size = _synchsafe(head[6:10])
        if version not in (2, 3, 4) or flags or not (0 < size <= MAX_TAG_BYTES):
            return "skip: unsupported ID3 version/flags"
        body = f.read(size)
    if len(body) < size:
        return "skip: truncated tag"

    pos, n = 0, len(body)
    while pos + 6 <= n:
        if version == 2:
            fid, fhead = body[pos:pos + 3], 6
            fsize = int.from_bytes(body[pos + 3:pos + 6], "big")
            fflags = 0
        else:
            fid, fhead = body[pos:pos + 4], 10
            raw = body[pos + 4:pos + 8]
            fsize = _synchsafe(raw) if version == 4 else int.from_bytes(raw, "big")
            fflags = int.from_bytes(body[pos + 8:pos + 10], "big")
        if not fid.strip(b"\x00") or fsize <= 0 or pos + fhead + fsize > n:
            break
        payload = body[pos + fhead:pos + fhead + fsize]
        if fid in (b"APIC", b"PIC"):
            if fflags & 0xC0:  # compressed / encrypted frame
                return "skip: compressed/encrypted picture frame"
            parts = _apic_parts(payload, 2 if version == 2 else version)
            if parts is None:
                return "skip: unparsable picture frame"
            prefix, mime, blob = parts
            mime_ok = _mime_of(blob, mime) == "image/png"
            png = to_png(blob)
            if png is None and mime_ok:
                return "already-png"
            new_blob = png[0] if png else blob  # PNG data but wrong declared MIME
            new_payload = prefix + new_blob
            new_frame = (fid + _frame_size_bytes(len(new_payload), version)
                         + body[pos + (6 if version == 2 else 8):pos + fhead]
                         + new_payload)
            new_body = body[:pos] + new_frame + body[pos + fhead + fsize:]
            new_head = head[:6] + _tag_size_bytes(len(new_body))
            _rewrite(path, 10 + size, new_head + new_body)
            return "converted"
        pos += fhead + fsize
    return "skip: no APIC/PIC frame"


# --------------------------------------------------------------------------
# FLAC
# --------------------------------------------------------------------------

def _flac_parts(data: bytes):
    """Return (picture_type, declared_mime, description, image_bytes)."""
    if len(data) < 32:
        return None
    try:
        p = 4  # picture type comes first
        pictype = int.from_bytes(data[:4], "big")
        mime_len = int.from_bytes(data[p:p + 4], "big"); p += 4
        if mime_len > 1024 or p + mime_len > len(data):
            return None
        mime = data[p:p + mime_len].decode("latin1", "replace"); p += mime_len
        desc_len = int.from_bytes(data[p:p + 4], "big"); p += 4
        if p + desc_len + 20 > len(data):
            return None
        desc = data[p:p + desc_len]; p += desc_len
        p += 16  # width, height, depth, indexed colours (rebuilt from the image)
        data_len = int.from_bytes(data[p:p + 4], "big"); p += 4
        blob = data[p:p + data_len]
    except (IndexError, ValueError):
        return None
    return (pictype, mime, desc, blob) if blob else None


def _build_picture(pictype: int, desc: bytes, blob: bytes, size) -> bytes:
    w, h = size
    mime = b"image/png"
    return (struct.pack(">I", pictype)
            + struct.pack(">I", len(mime)) + mime
            + struct.pack(">I", len(desc)) + desc
            + struct.pack(">4I", w, h, 24, 0)  # RGB, 24-bit, not indexed
            + struct.pack(">I", len(blob)) + blob)


def normalize_flac(path: Path) -> str:
    with path.open("rb") as f:
        magic = f.read(4)
        if magic != b"fLaC":
            return "skip: not FLAC"
        blocks = []
        offset = 4
        for _ in range(64):
            hdr = f.read(4)
            if len(hdr) < 4:
                return "skip: truncated metadata"
            last = bool(hdr[0] & 0x80)
            btype = hdr[0] & 0x7F
            length = int.from_bytes(hdr[1:4], "big")
            if length > MAX_TAG_BYTES:
                return "skip: oversized metadata block"
            data = f.read(length)
            if len(data) < length:
                return "skip: truncated metadata block"
            blocks.append([btype, last, data])
            offset += 4 + length
            if last:
                break
        else:
            return "skip: too many metadata blocks"

    new_meta = bytearray(magic)
    state = None
    for btype, last, data in blocks:
        if btype == 6 and state is None:
            parts = _flac_parts(data)
            if parts is None:
                return "skip: unparsable PICTURE block"
            pictype, mime, desc, blob = parts
            mime_ok = _mime_of(blob, mime) == "image/png"
            png = to_png(blob)
            if png is None and mime_ok:
                state = "already-png"
            else:
                new_blob, size = png if png else (blob, png_size(blob))
                data = _build_picture(pictype, desc, new_blob, size)
                state = "converted"
        if len(data) > 0xFFFFFF:
            return "skip: PICTURE block exceeds 24-bit length"
        new_meta += bytes((btype | (0x80 if last else 0),)) + len(data).to_bytes(3, "big") + data
    if state != "converted":
        return state or "skip: no PICTURE block"
    _rewrite(path, offset, bytes(new_meta))
    return "converted"


# --------------------------------------------------------------------------

def normalize_all(music_dir: Path, songs: list[dict], verbose: bool = True) -> dict:
    """Normalize every song's embedded cover; return a status tally."""
    tally: dict[str, int] = {}
    for i, song in enumerate(songs):
        path = music_dir / song["music"]
        suffix = path.suffix.lower()
        if suffix == ".mp3":
            status = normalize_mp3(path)
        elif suffix == ".flac":
            status = normalize_flac(path)
        else:
            status = "skip: container not rewritten"
        key = status.split(":")[0]
        tally[key] = tally.get(key, 0) + 1
        if verbose:
            print(f"  [{i:3}] {key:10} {song['music'][:62]}")
    return tally
