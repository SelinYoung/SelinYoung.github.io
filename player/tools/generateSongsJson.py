#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成 songs.json
- 读取 music_list.txt
- 按顺序用 music_list 的每一行填充 file 字段
"""

import json
import os
from pathlib import Path


def prepend_line(path, text):
    """在文件最前面插入 text"""
    try:
        with open(path, "r", encoding="utf-8") as f:
            content = f.read()
    except UnicodeDecodeError:
        print(f"[ERROR] 文件编码不正确！")
        return
    with open(path, "w", encoding="utf-8") as f:
        f.write(text + content)

def read_list(path):
    """读取列表文件，返回非空行（去掉首尾空白）。"""
    """自动兼容 utf-8 / utf-8-sig / gbk / gb18030。"""
    for enc in ("utf-8-sig", "utf-8", "gb18030", "gbk"):
        try:
            with open(path, "r", encoding=enc) as f:
                return [line.strip() for line in f if line.strip()]
        except UnicodeDecodeError:
            continue
    # 兜底：用 gb18030 + 容错替换，避免整体失败
    with open(path, "r", encoding="gb18030", errors="replace") as f:
        return [line.strip() for line in f if line.strip()]

def main():
    base_dir = Path(__file__).resolve().parent

    music_list = read_list(base_dir.parent / "music_list.txt")
    
    succ_count = 0

    songs=[]
    for i, music in enumerate(music_list):
        # 1) 读取音频内嵌标签
        music_path = base_dir.parent / "m" / music
        if music_path.exists():
            succ_count += 1
            print(f"[OK] 已处理 {succ_count} ：{music_path}")
        else:
            print(f"[WARN] 音频文件不存在: {music_path}")

        # 2) 追加到结果
        songs.append({
            'file': music
        })

    out_path = base_dir.parent / "songs.json"
    with open(out_path, "w", encoding="utf-8") as f:
        json.dump(songs, f, ensure_ascii=False, indent=2)

    print(f"已处理 {succ_count} 首，未处理 {len(songs)-succ_count} 首，共 {len(songs)} 首")
    print(f"已生成 {out_path}")
    print(f"")


if __name__ == "__main__":
    main()


