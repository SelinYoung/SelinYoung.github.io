#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
自动提取 APK 启动图标到 icons/，并同步更新 info.json

info.json 新格式（app 数组即文件清单，index.html 直接用 file 字段拼下载链接）：
    {
        "app": [
            {"name": "显示名称", "info": "功能说明", "file": "文件名.apk", "icon": "icons/可选.png"}
        ]
    }
其中 file 是相对于 source/ 的 APK 文件名；name 用于页面标题与默认图标名
（icons/<name>.png），可省略 icon 字段。

用法：
    python extract_icons.py                 # 扫描 source/*.apk，已有图标跳过，补充 info.json 条目
    python extract_icons.py --force         # 覆盖已有图标
    python extract_icons.py --size 256      # 输出尺寸（默认 192）

依赖：Android SDK build-tools 中的 aapt2.exe，以及 Edge/Chrome 浏览器（用于渲染自适应图标的矢量 XML）。
默认自动查找这两个程序，也可用 --aapt2 / --browser 手动指定路径。
"""

import argparse
import base64
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

BASE = Path(__file__).resolve().parent
SOURCE_DIR = BASE / 'source'
ICON_DIR = BASE / 'icons'
# 自适应图标圆角比例：24/108 ≈ 22.2%，与 index.html 中 .app-icon 的 border-radius 保持一致
ICON_CORNER_RATIO = 24 / 108
ICON_VIEWPORT = 108


def find_tool(name, candidates, glob_patterns, arg_name):
    env = os.environ.get(arg_name.upper())
    if env and Path(env).is_file():
        return env
    for c in candidates:
        if c and Path(c).is_file():
            return c
    for root in candidates:
        if not root or not Path(root).is_dir():
            continue
        for p in sorted(Path(root).glob(glob_patterns), reverse=True):
            if p.is_file():
                return str(p)
    return None


def find_aapt2():
    sdk_roots = [
        r'C:\Program Files (x86)\Android\android-sdk',
        r'C:\Program Files\Android\android-sdk',
        os.path.join(os.environ.get('LOCALAPPDATA', ''), 'Android', 'Sdk'),
        os.path.join(os.environ.get('ANDROID_HOME', ''), ''),
        os.path.join(os.environ.get('ANDROID_SDK_ROOT', ''), ''),
    ]
    return find_tool(
        'aapt2', sdk_roots, 'build-tools/*/aapt2.exe', 'aapt2'
    )


def find_browser():
    candidates = [
        r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        r'C:\Program Files\Google\Chrome\Application\chrome.exe',
        r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
    ]
    return find_tool('browser', candidates, '', 'browser')


class Extractor:
    def __init__(self, aapt2, browser, size=192):
        self.aapt2 = aapt2
        self.browser = browser
        self.size = size

    def aapt2_run(self, *args):
        proc = subprocess.run(
            [self.aapt2, *args],
            capture_output=True, text=True, encoding='utf-8', errors='replace'
        )
        return proc.stdout + proc.stderr

    def icon_entry(self, apk):
        """返回 APK 启动图标资源路径。

        优先取主 Activity（launchable-activity）的 android:icon，即桌面实际显示的
        启动图标（如 SelinPlayer 的 @mipmap/ic_launcher 黑底白音符），避免取到
        application 上为 AOD 等场景设置的专用图标；主 Activity 未声明时再回退到
        application 声明的 anydpi 自适应图标 / 最高密度 PNG。
        """
        out = self.aapt2_run('dump', 'badging', str(apk))
        for line in out.splitlines():
            if not line.startswith('launchable-activity:'):
                continue
            m = re.search(r"\bicon='([^']+)'", line)
            if not m:
                continue
            icon = m.group(1).strip()
            if not icon:
                continue
            if icon.startswith('0x'):
                res = self.resolve_resource(apk, icon, prefer_xml=True)
                if res and res.get('file'):
                    return res['file']
            else:
                return icon

        entries = re.findall(r"application-icon-(\d+):'([^']+)'", out)
        if not entries:
            return None
        # 主 Activity 未声明 icon 时，优先选常规 ic_launcher（按密度从高到低），
        # 避开 AOD / round 专用图标
        names = self.resource_paths(apk)
        for dpi, path in sorted(entries, key=lambda x: int(x[0]), reverse=True):
            name = names.get(path, '')
            if name.rsplit('/', 1)[-1] == 'ic_launcher':
                return path
        for dpi, path in entries:
            if dpi == '65534':
                return path
        entries.sort(key=lambda x: int(x[0]))
        return entries[-1][1]

    def resource_paths(self, apk):
        """返回 {res 文件路径: 资源名称} 映射，用于区分常规与专用图标"""
        out = self.aapt2_run('dump', 'resources', str(apk))
        mapping = {}
        current = ''
        for line in out.splitlines():
            m = re.search(r'\bresource\s+0x[0-9a-fA-F]+\s+(\S+)', line)
            if m:
                current = m.group(1)
                continue
            m = re.search(r'\(file\)\s*(res/[^\s]+)\s+type=', line)
            if m and current:
                mapping[m.group(1)] = current
        return mapping

    def dump_xmltree(self, apk, res_path):
        """把 aapt2 dump xmltree 的输出解析成简易节点树"""
        out = self.aapt2_run('dump', 'xmltree', str(apk), '--file', res_path)
        stack = []
        root = None
        for line in out.splitlines():
            m = re.match(r'^(\s*)E:\s*([^\s(]+)', line)
            if m:
                indent, tag = len(m.group(1)), m.group(2)
                node = {'tag': tag, 'attrs': {}, 'children': []}
                while stack and stack[-1][0] >= indent:
                    stack.pop()
                if stack:
                    stack[-1][2]['children'].append(node)
                else:
                    root = node
                stack.append((indent, tag, node))
                continue
            m = re.match(r'^\s*A:\s*([^\s(]+)(?:\([^)]*\))?=(.*)$', line)
            if m and stack:
                attr = m.group(1).split(':')[-1]
                value = m.group(2).strip()
                # aapt2 对字符串属性输出形如 "M24,0..." (Raw: "M24,0...")，只取第一段引号内容
                if value.startswith('"'):
                    parts = value.split('"')
                    value = parts[1] if len(parts) > 1 else value.strip('"')
                stack[-1][2]['attrs'][attr] = value
        return root

    def resolve_resource(self, apk, res_id, prefer_xml=False):
        """把 @0x7f.. 资源 ID 解析为 {type: png/xml/color, ...}"""
        out = self.aapt2_run('dump', 'resources', str(apk))
        lines = out.splitlines()
        for i, line in enumerate(lines):
            if not re.search(r'\bresource\s+' + re.escape(res_id) + r'\b', line):
                continue
            block = []
            for j in range(i + 1, len(lines)):
                if re.search(r'\bresource\s+0x', lines[j]):
                    break
                block.append(lines[j])
            text = '\n'.join(block)
            files = re.findall(
                r'\((\w*)\)\s*\(file\)\s*(res/[^\s]+)\s+type=(PNG|XML|WEBP)',
                text
            )
            if files:
                prio = {'xxxhdpi': 5, 'xxhdpi': 4, 'xhdpi': 3, 'hdpi': 2, 'mdpi': 1, 'ldpi': 0, '': 0}
                if prefer_xml:
                    xml_files = [f for f in files if f[2].upper() == 'XML']
                    if xml_files:
                        xml_files.sort(key=lambda f: prio.get(f[0], 0))
                        dpi, path, ftype = xml_files[-1]
                        return {'type': ftype.lower(), 'file': path}
                files.sort(key=lambda f: prio.get(f[0], 0))
                dpi, path, ftype = files[-1]
                return {'type': ftype.lower(), 'file': path}
            color = re.search(r'\(\w*\)\s*(#[0-9a-fA-F]{6,8})', text)
            if color:
                return {'type': 'color', 'color': color.group(1)}
        return None

    def color_to_svg(self, value, apk):
        if not value:
            return '#e8eefc'
        if value.startswith('@0x'):
            res = self.resolve_resource(apk, value[1:])
            if res and res['type'] == 'color':
                value = res['color']
            else:
                return '#e8eefc'
        value = value.strip()
        if re.fullmatch(r'#[0-9a-fA-F]{8}', value):
            return '#' + value[3:]
        if re.fullmatch(r'#[0-9a-fA-F]{6}', value):
            return value
        return '#e8eefc'

    def vector_to_svg(self, node, apk, viewport=108):
        """把 VectorDrawable 节点树转成 SVG 片段"""
        attrs = node.get('attrs', {})
        w = float(attrs.get('viewportWidth', viewport) or viewport)
        h = float(attrs.get('viewportHeight', viewport) or viewport)
        sx = viewport / w if w else 1
        sy = viewport / h if h else 1
        return self._vector_children(node, apk, sx, sy)

    def _vector_children(self, node, apk, sx, sy):
        parts = []
        for child in node.get('children', []):
            tag = child['tag']
            a = child['attrs']
            if tag == 'path':
                d = a.get('pathData', '')
                if not d:
                    continue
                fill = self.color_to_svg(a.get('fillColor'), apk)
                stroke = self.color_to_svg(a.get('strokeColor'), apk) if a.get('strokeColor') else 'none'
                sw = a.get('strokeWidth', '')
                sw_attr = f' stroke-width="{float(sw) * sx:.3f}"' if sw else ''
                fill_attr = 'fill="' + fill + '"' if not a.get('strokeColor') else 'fill="none"'
                parts.append(
                    f'<path d="{d}" {fill_attr} stroke="{stroke}"{sw_attr}/>'
                )
            elif tag == 'group':
                px = float(a.get('pivotX', 0) or 0)
                py = float(a.get('pivotY', 0) or 0)
                rot = float(a.get('rotation', 0) or 0)
                scx = float(a.get('scaleX', 1) or 1)
                scy = float(a.get('scaleY', 1) or 1)
                tx = float(a.get('translateX', 0) or 0)
                ty = float(a.get('translateY', 0) or 0)
                transforms = []
                if tx or ty:
                    transforms.append(f'translate({tx * sx:.3f} {ty * sy:.3f})')
                if rot or scx != 1 or scy != 1:
                    transforms.append(f'translate({px * sx:.3f} {py * sy:.3f})')
                    if rot:
                        transforms.append(f'rotate({rot:.3f})')
                    if scx != 1 or scy != 1:
                        transforms.append(f'scale({scx:.3f} {scy:.3f})')
                    transforms.append(f'translate({-px * sx:.3f} {-py * sy:.3f})')
                tr = f' transform="{" ".join(transforms)}"' if transforms else ''
                parts.append(f'<g{tr}>' + self._vector_children(child, apk, sx, sy) + '</g>')
            else:
                parts.extend(self._vector_children(child, apk, sx, sy))
        return ''.join(parts)

    def layer_to_svg(self, apk, zf, res_path, viewport=108):
        """把背景/前景资源（颜色、位图、矢量 XML）转成 SVG 片段"""
        if res_path.startswith('@0x'):
            res = self.resolve_resource(apk, res_path[1:])
            if not res:
                return ''
            if res['type'] == 'color':
                return f'<rect width="{viewport}" height="{viewport}" fill="{self.color_to_svg(res["color"], apk)}"/>'
            res_path = res['file']

        if res_path.lower().endswith(('.png', '.webp', '.jpg', '.jpeg')):
            try:
                data = zf.read(res_path)
            except KeyError:
                return ''
            mime = 'image/jpeg' if res_path.lower().endswith(('.jpg', '.jpeg')) else 'image/' + res_path.rsplit('.', 1)[-1].lower()
            uri = 'data:' + mime + ';base64,' + base64.b64encode(data).decode('ascii')
            return f'<image href="{uri}" x="0" y="0" width="{viewport}" height="{viewport}" preserveAspectRatio="xMidYMid meet"/>'

        if res_path.lower().endswith('.xml'):
            tree = self.dump_xmltree(apk, res_path)
            if not tree:
                return ''
            tag = tree['tag']
            a = tree['attrs']
            if tag == 'color':
                return f'<rect width="{viewport}" height="{viewport}" fill="{self.color_to_svg(a.get("color"), apk)}"/>'
            if tag == 'shape':
                # ShapeDrawable 背景：<shape><solid android:color="..."/> 或 <gradient .../></shape>
                for sub in tree.get('children', []):
                    if sub['tag'] == 'solid':
                        col = self.color_to_svg(sub['attrs'].get('color'), apk)
                        return f'<rect width="{viewport}" height="{viewport}" fill="{col}"/>'
                    if sub['tag'] == 'gradient':
                        c1 = self.color_to_svg(sub['attrs'].get('startColor'), apk)
                        c2 = self.color_to_svg(sub['attrs'].get('endColor'), apk)
                        return (
                            f'<defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1">'
                            f'<stop offset="0" stop-color="{c1}"/>'
                            f'<stop offset="1" stop-color="{c2}"/>'
                            f'</linearGradient></defs>'
                            f'<rect width="{viewport}" height="{viewport}" fill="url(#g)"/>'
                        )
                return ''
            if tag == 'vector':
                return self.vector_to_svg(tree, apk, viewport)
            if tag == 'bitmap':
                src = a.get('src', '')
                if src:
                    return self.layer_to_svg(apk, zf, src, viewport)
            if tag == 'inset':
                src = a.get('src', '')
                if src:
                    return self.layer_to_svg(apk, zf, src, viewport)
        return ''

    def render_svg(self, svg):
        """用无头浏览器把 SVG 渲染成指定尺寸的 PNG"""
        if not self.browser:
            raise RuntimeError('未找到 Edge/Chrome，无法渲染矢量图标')
        html = (
            '<!DOCTYPE html><html><head><meta charset="utf-8">'
            '<style>html,body{margin:0;padding:0;overflow:hidden}'
            f'svg{{display:block;width:{self.size}px;height:{self.size}px}}</style></head>'
            f'<body>{svg}</body></html>'
        )
        with tempfile.TemporaryDirectory(prefix='apk_icon_') as td:
            html_path = Path(td) / 'icon.html'
            png_path = Path(td) / 'icon.png'
            html_path.write_text(html, encoding='utf-8')
            cmd = [
                self.browser,
                '--headless', '--disable-gpu', '--no-first-run',
                '--no-default-browser-check', '--hide-scrollbars',
                f'--window-size={self.size},{self.size}',
                f'--screenshot={png_path}',
                html_path.as_uri(),
            ]
            subprocess.run(cmd, capture_output=True, timeout=60)
            if not png_path.is_file():
                raise RuntimeError('浏览器渲染图标失败')
            return png_path.read_bytes()

    def extract(self, apk, out_path):
        entry = self.icon_entry(apk)
        if not entry:
            return '跳过（未找到图标声明）'
        with zipfile.ZipFile(apk) as zf:
            if entry.lower().endswith('.png') and entry in zf.namelist():
                out_path.write_bytes(zf.read(entry))
                return f'完成（直接提取 {entry}）'

            # 自适应图标：解析 <adaptive-icon> 的 background / foreground
            tree = self.dump_xmltree(apk, entry)
            bg_ref = fg_ref = None
            if tree and tree['tag'] == 'adaptive-icon':
                for child in tree.get('children', []):
                    if child['tag'] == 'background':
                        bg_ref = child['attrs'].get('drawable')
                    elif child['tag'] == 'foreground':
                        fg_ref = child['attrs'].get('drawable')
            if not bg_ref and not fg_ref:
                return f'跳过（无法解析 {entry}）'

            bg = self.layer_to_svg(apk, zf, bg_ref) if bg_ref else ''
            fg = self.layer_to_svg(apk, zf, fg_ref) if fg_ref else ''
            radius = ICON_VIEWPORT * ICON_CORNER_RATIO
            svg = (
                f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {ICON_VIEWPORT} {ICON_VIEWPORT}">'
                f'<defs><clipPath id="m"><rect width="{ICON_VIEWPORT}" height="{ICON_VIEWPORT}" rx="{radius:g}"/></clipPath></defs>'
                f'<g clip-path="url(#m)">{bg}{fg}</g></svg>'
            )
            out_path.write_bytes(self.render_svg(svg))
            return '完成（合成自适应图标）'


def load_info_json():
    """读取 info.json，返回 (data, items)，确保 data['app'] 为列表"""
    info_path = BASE / 'info.json'
    try:
        data = json.loads(info_path.read_text(encoding='utf-8')) if info_path.is_file() else {}
    except (ValueError, OSError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    items = data.get('app')
    if not isinstance(items, list):
        items = []
    data['app'] = items
    return data, items


def norm_file(value):
    """把 info.json 中的 file 字段规范化为相对 source/ 的路径"""
    if not isinstance(value, str):
        return ''
    value = value.strip().replace('\\', '/')
    if value.lower().startswith('source/'):
        value = value[len('source/'):]
    while value.startswith('./'):
        value = value[2:]
    return value


def icon_path_for(apk, items):
    """按 info.json 条目决定图标输出路径，与 index.html 的图标查找规则一致"""
    for entry in items:
        if not isinstance(entry, dict):
            continue
        f = norm_file(entry.get('file'))
        if f != apk.name and not (not f and entry.get('name') == apk.stem):
            continue
        # 若人工指定了 icon 字段（如 icons/xxx.png），直接写入该路径
        icon = entry.get('icon')
        if isinstance(icon, str) and icon.strip():
            p = Path(icon.strip().replace('\\', '/'))
            if p.is_absolute():
                return p
            if p.parts and p.parts[0].lower() == 'icons':
                return BASE / p
            return ICON_DIR / p
        name = entry.get('name')
        if isinstance(name, str) and name.strip():
            return ICON_DIR / (name.strip() + '.png')
        break
    return ICON_DIR / (apk.stem + '.png')


def update_info_json(apks, data, items):
    """按 source/*.apk 同步 info.json 的 app 数组。

    以 file 字段匹配已有条目（旧格式无 file 时按 name == apk.stem 兼容并补写 file），
    保留已有条目的 name / info / icon 与顺序，仅为缺失的 APK 追加
    {"name": "<文件名>", "info": "", "file": "<文件名>.apk"}。
    """
    known_files = {norm_file(e.get('file')) for e in items if isinstance(e, dict)}
    added = 0
    backfilled = 0
    for apk in apks:
        if apk.name in known_files:
            continue
        # 兼容旧格式：name 与 APK 文件名一致但缺少 file 字段时补写 file
        matched = None
        for entry in items:
            if (
                isinstance(entry, dict)
                and not norm_file(entry.get('file'))
                and entry.get('name') == apk.stem
            ):
                matched = entry
                break
        if matched is not None:
            matched['file'] = apk.name
            known_files.add(apk.name)
            backfilled += 1
            continue
        items.append({'name': apk.stem, 'info': '', 'file': apk.name})
        known_files.add(apk.name)
        added += 1

    if added or backfilled:
        (BASE / 'info.json').write_text(
            json.dumps(data, ensure_ascii=False, indent=4) + '\n', encoding='utf-8'
        )
    return len(items), added, backfilled


def main():
    parser = argparse.ArgumentParser(description='从 source/*.apk 自动提取图标到 icons/，并按新格式同步 info.json')
    parser.add_argument('--force', action='store_true', help='覆盖已存在的图标')
    parser.add_argument('--size', type=int, default=192, help='自适应图标输出尺寸（默认 192）')
    parser.add_argument('--aapt2', help='aapt2.exe 路径')
    parser.add_argument('--browser', help='Edge/Chrome 路径')
    args = parser.parse_args()

    aapt2 = args.aapt2 or find_aapt2()
    if not aapt2:
        print('错误：未找到 aapt2.exe，请用 --aapt2 指定 Android SDK build-tools 中的路径')
        return 1
    browser = args.browser or find_browser()

    SOURCE_DIR.mkdir(exist_ok=True)
    ICON_DIR.mkdir(exist_ok=True)
    apks = sorted(SOURCE_DIR.glob('*.apk'))
    if not apks:
        print(f'{SOURCE_DIR} 下没有 APK 文件')
        return 0

    data, items = load_info_json()
    ex = Extractor(aapt2, browser, args.size)
    for apk in apks:
        out = icon_path_for(apk, items)
        out.parent.mkdir(exist_ok=True)
        if out.exists() and not args.force:
            print(f'{apk.name} -> {out.relative_to(BASE).as_posix()} 已存在，跳过（需覆盖请加 --force）')
            continue
        try:
            result = ex.extract(apk, out)
            print(f'{apk.name} -> {out.relative_to(BASE).as_posix()} : {result}')
        except Exception as e:
            print(f'{apk.name} -> 失败: {e}')
            if out.exists():
                out.unlink()

    count, added, backfilled = update_info_json(apks, data, items)
    print(
        f'info.json -> 共 {count} 个条目，新增 {added} 个，'
        f'补齐 file 字段 {backfilled} 个（已有条目的 name/info 保持不变）'
    )
    return 0


if __name__ == '__main__':
    sys.exit(main())
