#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Build-time step for the static-only player (the equivalent of `npm run build`).

Runtime needs no Python at all: the browser fetches songs.json (only a `file`
field per song), reads the tag region of each music file with HTTP Range
requests, and parses the embedded cover plus title/artist in
static/js/cover.js. Lyrics are plain files r/<audio stem>.lrc.

This build step does exactly two things and NEVER writes songs.json:
    1. normalizes non-PNG embedded covers to PNG in m/<file> (idempotent,
       files already normalized are left untouched) - the only audio rewrite,
    2. verifies every listed song has: a music file, a readable embedded
       cover, and readable title/artist tags. Problems are [WARN] but
       non-fatal, so a build never fails.

songs.json is built and maintained by hand; this script only reads it.
Reads:
    songs.json          - song list, [{ "file": "..." }, ...]
    m/<file>            - embedded album art + tags
Writes:
    m/<file>            - in-place, only when a new song's cover is not PNG yet

Run this once after adding/removing songs. Build-time dependencies: Pillow
(for JPEG -> PNG conversion) and mutagen (for tag verification); the rest is stdlib.
"""

from __future__ import annotations

import json
from pathlib import Path

from cover import extract_cover
from normalize_covers import normalize_all

try:
    from mutagen import File as MutaFile
except ImportError:                       # tag check is optional
    MutaFile = None

ROOT = Path(__file__).resolve().parent.parent
SONGS_JSON = ROOT / "songs.json"
MUSIC = ROOT / "m"


def read_files() -> list[str]:
    """Read the manually-built song list and return the `file` values."""
    data = json.loads(SONGS_JSON.read_text(encoding="utf-8"))
    if isinstance(data, dict):             # tolerate an older wrapper object
        data = data.get("songs", [])
    return [str(x["file"]) for x in data if isinstance(x, dict) and x.get("file")]


def get_tags(path: Path) -> tuple[str, str]:
    """Read (title, artist) from a music file; empty strings on failure."""
    title, artist = "", ""
    if MutaFile is None:
        return title, artist
    try:
        audio = MutaFile(path, easy=True)   # easy=True unifies tag keys
        if audio:
            v = audio.get("title")
            title = v[0] if v else ""
            v = audio.get("artist")
            artist = v[0] if v else ""
    except Exception as e:
        print(f"[WARN] 读取标签失败 {path}: {e}")
    return title, artist


def main() -> None:
    files = read_files()
    print(f"[1/3] read songs.json: {len(files)} songs (file field only, no write-back)")

    print("[2/3] normalizing embedded covers to PNG ...")
    # normalize_all expects dicts with a `music` key; build them from `file`.
    tally = normalize_all(MUSIC, [{"music": f} for f in files])
    print("      ", tally)

    print("[3/3] verifying music files, covers and tags ...")
    problems: list[str] = []
    clean = 0
    for i, file in enumerate(files):
        issues = []
        path = MUSIC / file
        if not path.is_file():
            issues.append(f"[{i}] missing music file: {file}")
        else:
            if extract_cover(path) is None:
                issues.append(f"[{i}] no readable embedded cover: {file}")
            title, artist = get_tags(path)
            if not title or not artist:
                issues.append(
                    f"[{i}] missing title/artist tag: {file} "
                    f"(title={title!r}, artist={artist!r})"
                )
        if issues:
            problems.extend(issues)
        else:
            clean += 1

    for line in problems:
        print("  [WARN]", line)
    print(f"  [OK] {len(files)} songs, {clean} clean (music + cover + tags), no cover files generated")
    if problems:
        # Non-fatal: a build never fails because of a warning.
        print(f"  [INFO] {len(problems)} warning(s) above are non-fatal; build continues.")


if __name__ == "__main__":
    main()
