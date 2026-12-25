#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动同步图片浏览网页（index.html）与图片目录（pic/）。

功能：
  1. 扫描 pic/ 目录中的图片，按自然顺序（1, 2, ..., 10, 11）生成 <div class="slide"> 条目；
  2. 自动添加新增图片、删除已移除图片的条目；
  3. 将每个 <img> 的 alt 同步为对应图片文件的文件名（不含扩展名）；
  4. 只替换 <div class="slider"> 容器内的内容，页面其余代码（样式、脚本等）保持不变。

用法：
  python sync_pics.py                 # 立即同步一次（默认路径：脚本同目录的 index.html 与 pic/）
  python sync_pics.py --dry-run       # 只预览结果，不修改文件
  python sync_pics.py --watch         # 持续监听 pic/ 目录，图片有增删时自动同步
  python sync_pics.py --html 路径 --pic-dir 路径

依赖：仅 Python 标准库（3.7+）。
"""

import argparse
import html
import os
import re
import sys
import time
from pathlib import Path
from urllib.parse import quote, unquote

IMAGE_EXTS = {
    ".jpg", ".jpeg", ".png", ".gif", ".webp",
    ".bmp", ".avif", ".svg", ".ico", ".tif", ".tiff",
}

SLIDER_OPEN_RE = re.compile(
    r'<div\b[^>]*\bclass\s*=\s*["\'][^"\']*\bslider\b[^"\']*["\'][^>]*>',
    re.IGNORECASE,
)
DIV_TAG_RE = re.compile(r"<(/?)(div)\b[^>]*>", re.IGNORECASE)
IMG_TAG_RE = re.compile(r"<img\b[^>]*>", re.IGNORECASE)
ATTR_RE = re.compile(r"([\w:-]+)\s*=\s*(?:\"([^\"]*)\"|'([^']*)')")


def natural_key(name: str):
    """自然排序：数字段按数值比较，保证 1, 2, ..., 10 的顺序。"""
    return [
        (0, int(part)) if part.isdigit() else (1, part.casefold())
        for part in re.split(r"(\d+)", name)
    ]


def list_images(pic_dir: Path):
    if not pic_dir.is_dir():
        raise FileNotFoundError(f"图片目录不存在：{pic_dir}")
    files = [
        p for p in pic_dir.iterdir()
        if p.is_file() and p.suffix.lower() in IMAGE_EXTS
    ]
    return sorted(files, key=lambda p: natural_key(p.name))


def rel_src(pic_file: Path, html_dir: Path) -> str:
    """生成相对网页目录的 URL（对非 ASCII / 特殊字符做百分号编码）。"""
    rel = os.path.relpath(pic_file, html_dir).replace(os.sep, "/")
    parts = [quote(part, safe="-_.~") for part in rel.split("/")]
    src = "/".join(parts)
    if not src.startswith(("./", "../", "/")):
        src = "./" + src
    return src


def detect_newline(text: str) -> str:
    return "\r\n" if "\r\n" in text else "\n"


def find_slider(html_text: str):
    """返回 slider 开始标签结束位置、匹配闭合标签起始位置。"""
    m = SLIDER_OPEN_RE.search(html_text)
    if not m:
        raise ValueError('未找到 <div class="slider"> 容器，无法同步')
    start = m.end()
    depth = 1
    for tag in DIV_TAG_RE.finditer(html_text, start):
        depth += -1 if tag.group(1) else 1
        if depth == 0:
            return start, tag.start()
    raise ValueError("slider 容器缺少闭合 </div>")


def line_indent(text: str, pos: int) -> str:
    line_start = text.rfind("\n", 0, pos) + 1
    return text[line_start:pos] if text[line_start:pos].isspace() else ""


def parse_img_attrs(inner: str):
    """提取当前幻灯片中 src -> alt 的映射，用于输出变更摘要。"""
    mapping = {}
    for tag in IMG_TAG_RE.finditer(inner):
        attrs = {k.lower(): (v1 if v1 is not None else v2 or "")
                 for k, v1, v2 in ATTR_RE.findall(tag.group(0))}
        src = attrs.get("src", "")
        if src:
            mapping[unquote(src)] = attrs.get("alt", "")
    return mapping


def build_inner(images, html_dir: Path, nl: str, slide_indent: str, close_indent: str) -> str:
    if not images:
        return ""
    lines = []
    for pic in images:
        src = html.escape(rel_src(pic, html_dir), quote=True)
        alt = html.escape(pic.stem, quote=True)
        lines.append(f'{slide_indent}<div class="slide"><img src="{src}" alt="{alt}" decoding="async" loading="lazy"></div>')
    return nl + nl.join(lines) + nl + close_indent


def sync_once(html_path: Path, pic_dir: Path, dry_run: bool = False) -> bool:
    """同步一次；返回是否实际写入了文件。"""
    raw = html_path.read_bytes()
    bom = b"\xef\xbb\xbf" if raw.startswith(b"\xef\xbb\xbf") else b""
    html_text = raw[len(bom):].decode("utf-8")
    nl = detect_newline(html_text)
    start, end = find_slider(html_text)
    old_inner = html_text[start:end]
    old_map = parse_img_attrs(old_inner)

    images = list_images(pic_dir)
    slide_indent = line_indent(html_text, start) + "  "
    close_indent = line_indent(html_text, end)

    new_inner = build_inner(images, html_path.parent, nl, slide_indent, close_indent)
    new_text = html_text[:start] + new_inner + html_text[end:]
    new_map = parse_img_attrs(new_inner)

    added = [k for k in new_map if k not in old_map]
    removed = [k for k in old_map if k not in new_map]
    alt_changed = [k for k in new_map if k in old_map and old_map[k] != new_map[k]]

    if new_text == html_text:
        print(f"已同步，无需修改（共 {len(images)} 张图片）：{html_path}")
        return False

    if dry_run:
        print(f"[预览] 将同步 {len(images)} 张图片到 {html_path}")
    else:
        html_path.write_bytes(bom + new_text.encode("utf-8"))
        print(f"已同步 {len(images)} 张图片：{html_path}")

    if added:
        print("  新增：" + "、".join(Path(unquote(s)).name for s in added))
    if removed:
        print("  删除：" + "、".join(Path(unquote(s)).name for s in removed))
    if alt_changed:
        print("  修正 alt：" + "、".join(Path(unquote(s)).stem for s in alt_changed))
    return not dry_run


def dir_snapshot(pic_dir: Path):
    """目录状态快照，用于判断是否有文件增删或内容改动。"""
    try:
        return {
            (p.name, p.stat().st_size, p.stat().st_mtime_ns)
            for p in pic_dir.iterdir() if p.is_file()
        }
    except OSError:
        return frozenset()


def watch(html_path: Path, pic_dir: Path, interval: float):
    print(f"监听中：{pic_dir}（每 {interval:g} 秒检查一次，按 Ctrl+C 退出）")
    last = dir_snapshot(pic_dir)
    sync_once(html_path, pic_dir)
    try:
        while True:
            time.sleep(interval)
            current = dir_snapshot(pic_dir)
            if current != last:
                last = current
                sync_once(html_path, pic_dir)
    except KeyboardInterrupt:
        print("\n已停止监听。")


def main():
    base = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description="自动同步图片浏览网页与图片目录")
    parser.add_argument("--html", type=Path, default=base / "index.html", help="网页文件路径")
    parser.add_argument("--pic-dir", type=Path, default=base / "pic", help="图片目录路径")
    parser.add_argument("--dry-run", action="store_true", help="仅预览，不写入文件")
    parser.add_argument("--watch", action="store_true", help="持续监听图片目录变化")
    parser.add_argument("--interval", type=float, default=1.0, help="监听轮询间隔（秒）")
    args = parser.parse_args()

    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

    html_path = args.html.resolve()
    pic_dir = args.pic_dir.resolve()
    if not html_path.is_file():
        parser.error(f"网页文件不存在：{html_path}")

    if args.watch:
        watch(html_path, pic_dir, args.interval)
    else:
        sync_once(html_path, pic_dir, args.dry_run)


if __name__ == "__main__":
    main()
