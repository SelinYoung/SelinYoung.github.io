#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""批量抓取歌词并写入 r/，抓不到的不写文件，播放器自动回退 i/default.lrc。

一份脚本完成全部工作（原 fetch_lyrics.py + fetch_lyrics_qq.py 已合并到这里）：

数据源优先级（逐首尝试，命中即停）：
  1. 网易云音乐  search/get/web + song/lyric      —— 中文覆盖好，带时间轴
  2. QQ 音乐     client_search_cp + fcg_query_lyric_new.fcg
  3. 酷狗音乐    song_search_v2 + lyrics.kugou.com search/download
                                                     —— KRC 解密后转成 LRC
  4. LRCLIB      /api/get + /api/search           —— 最后的歌词兜底源：
                                                     带 syncedLyrics 直接用（有真实时间轴）；
                                                     纯文本不再伪造时间戳，写成「不滚动歌词」格式
                                                     （首行 [00:00:00]文件名，其余行 [99:00.00]歌词，见 plain_to_lrc）

写入策略（追加式中间日志 WAL：运行期只追加，收尾才改写 JSON；抓一首存一首 + 断点续跑）：
  - 运行期所有 JSON 变更（台账 upsert/delete、无词列表、过时清理报告）都不再反复全量重写，
    而是往 tools/__libcache__/lyrics_fetch_journal.jsonl 顺序追加一行自包含事件（flush 到页缓存）；
    每行 O(1) 顺序写，中断不丢已完成的行；
  - 完全结束后 commit_journal() 把日志与「原来的 json」对比合并 → 一次性原子改写
    lrclib_source_map.json / lyrics_not_found.json / orphan_cleanup_report.json
    → 逐条验证事件生效 + 与原 json 对比无意外差异 + 写后复读一致 → 验证无误才删除中间文件；
    任何失败保留日志，下次启动继续（事件幂等，回放不产生重复数据）；
  - 启动时若发现中间日志残留，先回放合并（断点续跑），再走正常流程；
    --status / --dry-run 只读提示、不回放、不写文件；
  - 流程顺序：清过时 lrc → 按 songs.json 同步内存台账 → 补录 original → 统计 → 限速抓取；
  - 统计待处理曲目之前，先删掉 r/ 里在 m/ 没有同名音频文件的过时 .lrc（自动清理）；
  - 接着按 songs.json 同步台账：删掉已不在歌单里的曲目字典，保留已有歌曲的 map 信息；
    本轮以内内存台账即为抓取依据，台账文件在收尾提交时统一改写；
  - 上述两处清理「发现一首过时歌曲」时，在删对应 lrc / 字典的同时更新内存报告并追加事件，
    同一首歌的 lrc 与字典合并为一条；dry-run 只列出不写；
  - 缺台账但同名 lrc 已存在的歌**跳过抓取**，直接补一条 source=original 的台账记录
    （bucket 取该 lrc 文件的修改时间，不伪装成本轮抓取）；
  - 待抓判定：只有歌词文件缺失才抓取并覆盖；已记录无词的曲目仍跳过、不联网重试；
  - 按优先级处理完一首，拿到歌词文本后立刻覆盖写 r/<name>.lrc（歌词文件本身仍实时落盘），
    台账变更只追加事件；中断后重跑可续；
  - 抓不到的歌不创建占位歌词文件，而是把该曲目的 file 名记进
    __libcache__/lyrics_not_found.json 列表（收尾提交时落盘）；下次启动直接跳过这些歌，
    不再联网重试；播放器发现同名歌词不存在时自动回退 i/default.lrc 显示「暂无歌词」；
  - 每命中一首，把 name/artist/music/lrc/source/bucket 六个字段并入
    tools/__libcache__/lrclib_source_map.json（唯一逐首来源台账，按 music 文件名索引，
    已有则更新来源与轮次、没有则新增）；
  - 全程不修改 songs.json、不做 json 备份；
  - songs.json 只含 file 字段（人工维护），目标文件名一律由音乐文件名推导
    （stem + .lrc），要求歌词与音频同名同目录。

限速：默认每首歌间隔 1~240 秒（加权随机，1 秒概率略高、之后按权重递减），
避免触发平台风控；--no-delay 可关闭用于试跑。

安全约定：
  - 自动清理只动 r/ 下、在 m/ 无同名音频的 .lrc；stem 不完全相等即删，不做归一化；dry-run 只列出不删除；
  - 台账同步只删 music 不在 songs.json 里的字典，已有歌曲的 map 信息原样保留；
  - 命中后覆盖写 r/<name>.lrc（仅在缺歌词文件时才会走到这一步）；
  - 不覆盖 i/default.lrc（只在不存时创建，已存在则保留用户自定义内容）；
  - 命中来源按歌名/歌手打分（>=6 分才接受），避免明显错配；打分前把繁体折算成简体，
    避免「過/过」这类简繁差异把正确候选判成 0 分；
  - --dry-run 不写任何文件（含中间日志、无词列表、来源台账与过时清理报告）；
    要重新尝试已记录的曲目，删除或编辑 __libcache__/lyrics_not_found.json 即可；
    中间日志残留时可先跑一次正式抓取（或删除该日志放弃上轮未提交的变更）。
  - 来源台账只记录真正命中并写盘的歌词，未命中的曲目不写入；按 music 文件名去重，
    重新抓到同一首时更新 source / bucket，保留原有 idx。

运行（可在任意目录执行）：
  py -3 tools/fetch_lyrics.py              完整抓取（清过时歌词 → 按 songs.json 同步台账 → 补录 original + 抓缺歌词的歌，加权随机 1~240 秒/首）
  py -3 tools/fetch_lyrics.py --status     只看当前状态，不联网、不写文件
  py -3 tools/fetch_lyrics.py --limit 5    只处理前 5 首（试跑）
  py -3 tools/fetch_lyrics.py --dry-run    联网抓取但不写任何文件
  py -3 tools/fetch_lyrics.py --no-delay   关闭限速（仅试跑用；默认每首 1~240 秒加权随机）
  py -3 tools/fetch_lyrics.py --delay 60   指定每首间隔秒数（默认加权随机 1~240 秒）

依赖：Python 3 标准库 + mutagen（读歌曲时长与 title/artist 标签；缺失时时长降级为 0、歌名走文件名兜底）。
报告：tools/__libcache__/lyrics_fetch_report.json
无词列表：tools/__libcache__/lyrics_not_found.json（file 名数组，下次启动跳过）
来源台账：tools/__libcache__/lrclib_source_map.json（逐首 name/artist/music/lrc/source/bucket，持续更新）
过时清理报告：tools/__libcache__/orphan_cleanup_report.json（本轮，收尾时由中间日志合并生成）
中间日志：tools/__libcache__/lyrics_fetch_journal.jsonl（追加式 WAL，正常收尾验证后删除；残留=上轮中断）
"""

from __future__ import annotations

import argparse
import base64
import json
import random
import re
import ssl
import sys
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent.parent
SONGS_JSON = ROOT / "songs.json"
R_DIR = ROOT / "r"
I_DIR = ROOT / "i"
DEFAULT_LRC = I_DIR / "default.lrc"
TOOLS = ROOT / "tools"
CACHE = TOOLS / "__libcache__"          # 报告/日志等历史文件统一放这里
CACHE.mkdir(parents=True, exist_ok=True)
REPORT = CACHE / "lyrics_fetch_report.json"
NOT_FOUND = CACHE / "lyrics_not_found.json"   # 已确认各平台都无歌词的曲目（file 名集合）
SOURCE_MAP = CACHE / "lrclib_source_map.json"  # 唯一逐首歌词来源台账（持续更新）
ORPHAN_REPORT = CACHE / "orphan_cleanup_report.json"  # 本轮过时歌曲清理报告（收尾时由中间日志合并生成）
JOURNAL = CACHE / "lyrics_fetch_journal.jsonl"  # 追加式中间日志（WAL）；存在即表示上轮未正常收尾

NETEASE_SEARCH = "https://music.163.com/api/search/get/web"
NETEASE_LYRIC = "https://music.163.com/api/song/lyric"
LRCLIB_GET = "https://lrclib.net/api/get"
LRCLIB_SEARCH = "https://lrclib.net/api/search"
QQ_SEARCH = "https://c.y.qq.com/soso/fcgi-bin/client_search_cp"
QQ_LYRIC = "https://c.y.qq.com/lyric/fcgi-bin/fcg_query_lyric_new.fcg"
KUGOU_LYRIC_SEARCH = "https://lyrics.kugou.com/search"
KUGOU_LYRIC_DOWNLOAD = "https://lyrics.kugou.com/download"

FALLBACK = "../i/default.lrc"
UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
CTX = ssl._create_unverified_context()
WORKERS = 8
TIMEOUT = 20
RETRIES = 3
# 酷狗 KRC 解密：base64 → 去 4 字节头 → 16 字节密钥循环异或 → zlib 解压
KRC_KEY = bytes([64, 71, 97, 119, 94, 50, 116, 71, 81, 54, 49, 45, 206, 210, 110, 105])

# 加权随机限速：秒数越小权重越大，1 秒权重最高、之后线性递减到 240 秒权重 1。
# 相比均匀分布，短间隔概率略高（1 秒约为均匀分布的 2 倍），长间隔概率逐级递减；
# 均值约 (DELAY_MAX + 2) / 3 秒，用于估算预计耗时。
DELAY_MIN, DELAY_MAX = 1, 240
DELAY_VALUES = tuple(range(DELAY_MIN, DELAY_MAX + 1))
DELAY_WEIGHTS = tuple(DELAY_MAX - s + DELAY_MIN for s in DELAY_VALUES)
DELAY_MEAN = sum(s * w for s, w in zip(DELAY_VALUES, DELAY_WEIGHTS)) / sum(DELAY_WEIGHTS)

try:
    from mutagen import File as MutaFile
except ImportError:  # 时长只用于 LRCLIB 精确匹配 / 纯文本时间戳，缺失可降级
    MutaFile = None

_cache_lock = threading.Lock()
_count_lock = threading.Lock()
_journal_lock = threading.Lock()   # 追加式中间日志的写入锁（并发模式下 handle 会多线程调用）
_search_cache: dict[str, list] = {}


# ---------- 通用 ----------

def random_delay() -> int:
    """加权随机取一次限速间隔（1~240 秒）：1 秒概率略高，之后按权重递减。"""
    return random.choices(DELAY_VALUES, weights=DELAY_WEIGHTS, k=1)[0]


def http_text(url: str, referer: str = "") -> str:
    headers = {"User-Agent": UA}
    if referer:
        headers["Referer"] = referer
    last = None
    for attempt in range(RETRIES):
        try:
            req = Request(url, headers=headers)
            with urlopen(req, timeout=TIMEOUT, context=CTX) as res:
                return res.read().decode("utf-8", "replace")
        except Exception as exc:  # noqa: BLE001
            last = exc
            time.sleep(0.6 * (attempt + 1) + random.random() * 0.3)
    raise last


def http_json(url: str, referer: str = ""):
    return json.loads(http_text(url, referer))


# 常用繁体→简体字符映射，仅用于歌名/歌手匹配打分（不是完整繁简转换表）。
# 平台返回的候选常是简体、库内标签常带繁体，不做归一会让 score() 判为 0 而漏抓。
_T2S = str.maketrans({
    "過": "过", "嗎": "吗", "體": "体", "專": "专", "輯": "辑", "愛": "爱",
    "夢": "梦", "億": "亿", "後": "后", "裡": "里", "時": "时", "間": "间",
    "開": "开", "關": "关", "風": "风", "雲": "云", "華": "华", "歲": "岁",
    "無": "无", "為": "为", "這": "这", "個": "个", "們": "们", "來": "来",
    "會": "会", "說": "说", "話": "话", "見": "见", "長": "长", "門": "门",
    "問": "问", "陽": "阳", "熱": "热", "帶": "带", "點": "点", "團": "团",
    "員": "员", "聲": "声", "樂": "乐", "歡": "欢", "離": "离", "別": "别",
    "還": "还", "進": "进", "遠": "远", "連": "连", "遲": "迟", "選": "选",
    "邊": "边", "達": "达", "運": "运", "適": "适", "導": "导", "層": "层",
    "屬": "属", "廣": "广", "應": "应", "慶": "庆", "態": "态", "戀": "恋",
    "憶": "忆", "憂": "忧", "懷": "怀", "擔": "担", "據": "据", "擊": "击",
    "舉": "举", "舊": "旧", "觀": "观", "覺": "觉", "訊": "讯", "記": "记",
    "訪": "访", "設": "设", "許": "许", "訴": "诉", "詞": "词", "認": "认",
    "語": "语", "誠": "诚", "課": "课", "調": "调", "談": "谈", "請": "请",
    "諾": "诺", "講": "讲", "謝": "谢", "證": "证", "識": "识", "譜": "谱",
    "譯": "译", "議": "议", "護": "护", "讀": "读", "變": "变", "讓": "让",
    "讚": "赞", "車": "车", "軍": "军", "轉": "转", "輕": "轻", "輪": "轮",
    "輸": "输", "農": "农", "醫": "医", "錢": "钱", "銀": "银", "鐵": "铁",
    "鐘": "钟", "鏡": "镜", "閉": "闭", "閒": "闲", "際": "际", "隨": "随",
    "險": "险", "隱": "隐", "雖": "虽", "雙": "双", "雜": "杂", "雞": "鸡",
    "難": "难", "電": "电", "霧": "雾", "靈": "灵", "靜": "静", "韓": "韩",
    "願": "愿", "類": "类", "顯": "显", "飛": "飞", "餘": "余", "馬": "马",
    "騎": "骑", "驚": "惊", "魚": "鱼", "鳥": "鸟", "鳳": "凤", "鳴": "鸣",
    "麗": "丽", "齡": "龄", "龍": "龙", "幾": "几", "場": "场", "處": "处",
    "虛": "虚", "號": "号", "蟲": "虫", "補": "补", "親": "亲", "規": "规",
    "視": "视", "發": "发", "單": "单", "賣": "卖", "買": "买", "實": "实",
    "寫": "写", "寬": "宽", "寧": "宁", "尋": "寻", "對": "对", "將": "将",
    "異": "异", "棄": "弃", "業": "业", "東": "东", "陳": "陈", "鄰": "邻",
    "鄭": "郑", "鄧": "邓", "郵": "邮", "鄉": "乡", "則": "则", "剛": "刚",
    "創": "创", "劇": "剧", "劉": "刘", "劍": "剑", "動": "动", "務": "务",
    "勝": "胜", "勞": "劳", "勢": "势", "勵": "励", "協": "协", "準": "准",
    "淨": "净", "涼": "凉", "減": "减", "溫": "温", "滿": "满", "滅": "灭",
    "濕": "湿", "濟": "济", "濤": "涛", "灣": "湾", "燦": "灿", "燈": "灯",
    "燒": "烧", "營": "营", "爭": "争", "爺": "爷", "牽": "牵", "猶": "犹",
    "獨": "独", "獻": "献", "環": "环", "產": "产", "畫": "画", "當": "当",
    "監": "监", "盤": "盘", "眾": "众", "礙": "碍", "禮": "礼", "稱": "称",
    "積": "积", "穩": "稳", "窮": "穷", "競": "竞", "筆": "笔", "節": "节",
    "築": "筑", "簡": "简", "籃": "篮", "紅": "红", "級": "级", "納": "纳",
    "純": "纯", "紙": "纸", "細": "细", "終": "终", "組": "组", "結": "结",
    "絕": "绝", "統": "统", "絲": "丝", "經": "经", "綠": "绿", "維": "维",
    "緊": "紧", "線": "线", "練": "练", "續": "续", "罰": "罚", "罷": "罢",
    "羅": "罗", "義": "义", "習": "习", "聖": "圣", "聞": "闻", "聯": "联",
    "聰": "聪", "職": "职", "腦": "脑", "臉": "脸", "臟": "脏", "臨": "临",
    "藍": "蓝", "蘇": "苏", "蘭": "兰", "術": "术", "衛": "卫", "裝": "装",
    "製": "制", "複": "复", "觸": "触", "訂": "订", "計": "计", "討": "讨",
    "訓": "训", "評": "评", "試": "试", "詩": "诗", "該": "该", "詳": "详",
    "誘": "诱", "諸": "诸", "謀": "谋", "謂": "谓", "貝": "贝", "負": "负",
    "財": "财", "貢": "贡", "貧": "贫", "貨": "货", "販": "贩", "貪": "贪",
    "貫": "贯", "責": "责", "貼": "贴", "貴": "贵", "貸": "贷", "費": "费",
    "賀": "贺", "資": "资", "賓": "宾", "賞": "赏", "質": "质", "贊": "赞",
    "贏": "赢", "趕": "赶", "趨": "趋", "躍": "跃", "軌": "轨", "軟": "软",
    "較": "较", "載": "载", "辦": "办", "辭": "辞", "迴": "回", "遺": "遗",
    "遷": "迁", "針": "针", "鈴": "铃", "鉛": "铅", "銅": "铜", "鋼": "钢",
    "錄": "录", "錯": "错", "鍵": "键", "鑑": "鉴", "閱": "阅", "陰": "阴",
    "隊": "队", "階": "阶", "頁": "页", "頂": "顶", "項": "项", "順": "顺",
    "須": "须", "預": "预", "頓": "顿", "頌": "颂", "領": "领", "頭": "头",
    "題": "题", "顏": "颜", "飄": "飘", "養": "养", "館": "馆", "馳": "驰",
    "駐": "驻", "駕": "驾", "鮮": "鲜", "鴉": "鸦", "鷗": "鸥", "麥": "麦",
    "麵": "面", "黃": "黄", "黨": "党", "齊": "齐", "齒": "齿", "臺": "台",
})


def norm(s: str) -> str:
    s = (s or "").lower().translate(_T2S)   # 繁体统一折算成简体后再比对
    s = re.sub(r"[（(][^)）]*[)）]", "", s)
    s = re.sub(r"\b(feat|ft)\b.*", "", s)
    s = re.sub(r"[\s\-_/\\&+·、，,。.!！?？:：'\"`~※*#\[\]【】]", "", s)
    return s


def score(title: str, artist: str, cand_title: str, cand_artist: str) -> int:
    t, a = norm(title), norm(artist)
    ct, ca = norm(cand_title), norm(cand_artist)
    if not t or not (t == ct or t in ct or ct in t):
        return 0
    sc = 6
    if a and ca and (a == ca or a in ca or ca in a):
        sc += 4
    return sc


def timed_lrc(text: str) -> bool:
    return bool(re.search(r"\[\d{1,2}:\d{2}", text or ""))


def duration_of(path: Path) -> int:
    if MutaFile is None:
        return 0
    try:
        audio = MutaFile(str(path))
        return int(audio.info.length) if audio else 0
    except Exception:  # noqa: BLE001
        return 0


def get_tags(path: Path) -> tuple[str, str]:
    """从音频文件中读取 (title, artist)，读取失败返回空字符串。"""
    title, artist = "", ""
    if MutaFile is None:
        return title, artist
    try:
        audio = MutaFile(str(path), easy=True)   # easy=True 统一键名
        if audio:
            v = audio.get("title")
            title = v[0] if v else ""
            v = audio.get("artist")
            artist = v[0] if v else ""
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 读取标签失败 {path}: {exc}")
    return title, artist


def split_filename(name: str) -> tuple[str, str]:
    """标签缺失时按「歌手 - 歌名」的库内命名规律兜底拆出 (title, artist)。"""
    stem = Path(name).stem
    parts = re.split(r"\s+-\s+", stem, maxsplit=1)
    if len(parts) == 2:
        return parts[1], parts[0]
    return stem, ""


def enrich_songs(songs: list) -> None:
    """就地补充 title/artist：优先音频标签，缺失时按文件名兜底。

    只改内存中的清单，绝不写回 songs.json（清单由人工维护）。
    """
    tagged = 0
    fallback = 0
    for s in songs:
        title, artist = get_tags(ROOT / "m" / s["file"])
        if title:
            tagged += 1
        else:
            title, artist = split_filename(s["file"])
            fallback += 1
        s["title"], s["artist"] = title, artist
    print(f"曲目信息：音频标签 {tagged} 首，文件名兜底 {fallback} 首", flush=True)


def plain_to_lrc(plain: str, seconds: int, lrc_name: str = "") -> str:
    """把纯文本歌词写成「不滚动歌词」格式。

    不再按歌曲时长伪造均匀时间戳（那样会假滚动且时间轴不准）。改为：
      首行  [00:00:00]<lrc 文件名（不带扩展名）>
      其余  [99:00.00]<歌词行>
    首行 00:00 作为标题在开头显示；其余行 99:00 远超任何歌曲时长，
    前端解析后这些行时间相同、不会随时间高亮/滚动，整段歌词一次性静态显示。
    lrc_name 为空时首行只写 [00:00:00] 标记。

    保留 seconds 参数以兼容旧调用方，但不再使用。
    """
    lines = [x.strip() for x in (plain or "").splitlines() if x.strip()]
    if not lines:
        return ""
    out = [f"[00:00:00]{lrc_name}"] if lrc_name else ["[00:00:00]"]
    out.extend(f"[99:00.00]{line}" for line in lines)
    return "\n".join(out)


def target_name(song: dict) -> str:
    """歌词目标文件名：一律由音乐文件名推导（与音频同名，播放器按此读取）。"""
    return Path(song.get("file", "")).stem + ".lrc"


def has_lyrics(name: str) -> bool:
    """r/ 中是否已有非空歌词文件（断点续跑与防覆盖的依据）。"""
    p = R_DIR / name
    return p.is_file() and p.stat().st_size > 0


# ---------- 追加式中间日志（WAL） ----------
#
# 运行期每发生一次变更只往 JOURNAL 顺序追加一行（每行自包含、flush 到 OS 页缓存），
# 不再反复全量重写几百 KB 的目标 JSON；正常收尾时才与原 JSON 对比、合并、原子改写并
# 逐条验证，验证无误才删除中间文件。中途结束（Ctrl+C / 强杀）则中间文件保留，
# 下次启动检测到就先回放合并（从断点继续），再走正常流程。

def journal_append(event: dict) -> None:
    """追加一条变更事件到中间文件；一次顺序写、每行自包含，中断也不丢已完成的行。"""
    event = {**event, "time": datetime.now().isoformat(timespec="seconds")}
    line = json.dumps(event, ensure_ascii=False) + "\n"
    with _journal_lock:
        with JOURNAL.open("a", encoding="utf-8") as fp:
            fp.write(line)
            fp.flush()
            # 不做 os.fsync：进程级中断时 OS 页缓存仍会落盘；避免每行一次磁盘同步


def load_journal() -> list[dict]:
    """读取中间文件的事件；末尾半行（强杀留下的不完整行）跳过并提示。"""
    if not JOURNAL.is_file():
        return []
    events, bad = [], 0
    for line in JOURNAL.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
            if isinstance(ev, dict) and ev.get("t"):
                events.append(ev)
            else:
                bad += 1
        except Exception:  # noqa: BLE001
            bad += 1
    if bad:
        print(f"[WARN] 中间日志跳过 {bad} 行不完整记录（不影响已完成行）", flush=True)
    return events


def apply_events(events: list[dict]) -> tuple[dict[str, dict], set[str], dict | None]:
    """在内存中把事件合并进三份目标数据，不写盘。返回 (台账, 无词集合, 过时报告或 None)。"""
    rows = load_source_map()
    no_lyrics = load_no_lyrics()
    orphan = None
    for ev in events:
        t = ev.get("t")
        if t == "map":
            music = str(ev.get("music") or "")
            if ev.get("op") == "delete":
                rows.pop(music, None)
            elif ev.get("op") == "upsert":
                data = ev.get("data")
                if isinstance(data, dict) and data.get("music"):
                    rows[str(data["music"])] = data
        elif t == "nolyric" and ev.get("op") == "add":
            file = ev.get("file")
            if file:
                no_lyrics.add(str(file))
        elif t == "orphan":
            if orphan is None:
                orphan = new_orphan_report(
                    ev.get("bucket") or datetime.now().strftime(BUCKET_FMT)
                )
            merge_orphan(orphan, ev.get("song", ""), ev.get("kind", ""),
                         ev.get("detail", ""), ev.get("reason", ""),
                         quiet=True, stamp=ev.get("time"))
    return rows, no_lyrics, orphan


def commit_journal(reason: str) -> int:
    """把中间日志与原 JSON 对比合并 → 原子改写 → 逐条验证 → 验证无误才删除中间文件。

    返回合并的事件数；任何验证失败都保留中间文件并抛错，下次启动继续。
    事件均为幂等操作（覆盖同值 / 删除不存在的键 / 集合去重 / reason 去重），
    因此「已写入目标文件但还没删中间文件」时被中断，回放也不会产生重复或错数据。
    """
    if not JOURNAL.is_file():
        return 0
    events = load_journal()
    if not events:
        JOURNAL.unlink()
        return 0

    old_rows = load_source_map()
    old_no_lyrics = load_no_lyrics()
    new_rows, new_no_lyrics, new_orphan = apply_events(events)

    # ① 与原 JSON 对比：台账差异只能出现在日志涉及的 music 键上，无意外改动
    touched: set[str] = set()
    for ev in events:
        if ev.get("t") != "map":
            continue
        music = ev.get("music") or (ev.get("data") or {}).get("music")
        if music:
            touched.add(str(music))
    diff = {k for k in set(old_rows) | set(new_rows) if old_rows.get(k) != new_rows.get(k)}
    unexpected = diff - touched
    if unexpected:
        raise RuntimeError(f"与原台账对比发现日志之外的差异: {sorted(unexpected)[:5]}")

    # ② 逐条验证事件已生效（同一 music 以最后一条事件为准）
    last_map: dict[str, dict] = {}
    for ev in events:
        if ev.get("t") != "map":
            continue
        music = ev.get("music") or (ev.get("data") or {}).get("music")
        if music:
            last_map[str(music)] = ev
    for music, ev in last_map.items():
        if ev.get("op") == "delete":
            if music in new_rows:
                raise RuntimeError(f"删除事件未生效: {music}")
        else:
            want = ev.get("data") or {}
            got = new_rows.get(music)
            if got is None or any(got.get(k) != want.get(k) for k in SOURCE_FIELDS):
                raise RuntimeError(f"更新事件未生效: {music}")
    for ev in events:
        if ev.get("t") == "nolyric" and ev.get("op") == "add" \
                and ev.get("file") not in new_no_lyrics:
            raise RuntimeError(f"无词记录未生效: {ev.get('file')}")
    if new_orphan is not None:
        by_song = {x["song"]: x for x in new_orphan["items"]}
        for ev in events:
            if ev.get("t") != "orphan":
                continue
            item = by_song.get(ev.get("song", ""))
            if item is None or item.get(ev.get("kind", "")) != ev.get("detail"):
                raise RuntimeError(f"过时记录未生效: {ev.get('song')}")

    # ③ 结构校验
    if any(not all(k in r for k in SOURCE_FIELDS) for r in new_rows.values()):
        raise RuntimeError("合并后台账存在字段缺失记录")
    if len({r.get("music") for r in new_rows.values()}) != len(new_rows):
        raise RuntimeError("合并后台账 music 不唯一")

    # ④ 一次性原子改写各目标文件（每个目标只写一次）
    save_source_map(new_rows)
    if new_no_lyrics != old_no_lyrics:
        tmp = NOT_FOUND.with_name(NOT_FOUND.name + ".tmp")
        tmp.write_text(json.dumps(sorted(new_no_lyrics), ensure_ascii=False, indent=2),
                       encoding="utf-8")
        tmp.replace(NOT_FOUND)
    if new_orphan is not None:
        tmp = ORPHAN_REPORT.with_name(ORPHAN_REPORT.name + ".tmp")
        tmp.write_text(json.dumps(new_orphan, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(ORPHAN_REPORT)

    # ⑤ 写后复读校验，确认落盘内容与预期完全一致
    if load_source_map() != new_rows:
        raise RuntimeError("台账落盘复读不一致")
    if load_no_lyrics() != new_no_lyrics:
        raise RuntimeError("无词列表落盘复读不一致")
    if new_orphan is not None:
        chk = json.loads(ORPHAN_REPORT.read_text(encoding="utf-8"))
        if chk.get("items") != new_orphan["items"] or chk.get("total") != new_orphan["total"]:
            raise RuntimeError("过时清理报告落盘复读不一致")

    # ⑥ 全部验证通过才删除中间文件
    JOURNAL.unlink()
    print(
        f"中间日志提交完成（{reason}）: 合并 {len(events)} 条事件，"
        f"台账 {len(new_rows)} 条、无词 {len(new_no_lyrics)} 条、过时报告 "
        f"{new_orphan['total'] if new_orphan else 0} 条；验证无误，已删除 {JOURNAL.name}",
        flush=True,
    )
    return len(events)


# ---------- 过时歌曲清理报告 ----------

def new_orphan_report(bucket: str) -> dict:
    """新建本轮过时歌曲清理报告（只在内存，收尾提交时由中间日志合并生成）。"""
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "bucket": bucket,
        "total": 0,
        "items": [],
    }


def merge_orphan(report: dict, song: str, kind: str, detail: str, reason: str,
                 quiet: bool = False, stamp: str | None = None) -> None:
    """只更新内存里的过时报告，不写盘；同一首歌的 lrc 与字典合并为一条。

    stamp 供回放时复用事件原始时间，保证重复合并幂等。
    """
    item = next((x for x in report["items"] if x["song"] == song), None)
    if item is None:
        item = {"song": song, "lrc": "", "map": "", "reason": [], "time": ""}
        report["items"].append(item)
        report["total"] = len(report["items"])
    if kind == "lrc":
        item["lrc"] = detail
    elif kind == "map":
        item["map"] = detail
    if reason not in item["reason"]:
        item["reason"].append(reason)
    item["time"] = stamp or datetime.now().isoformat(timespec="seconds")
    if not quiet:
        print(
            f"  [ORPHAN-REPORT] 记录过时歌曲: {song}"
            f"（{kind}={detail}, 原因={reason}）→ 追加到中间日志",
            flush=True,
        )


def record_orphan(report: dict, song: str, kind: str, detail: str,
                  reason: str, dry_run: bool = False) -> None:
    """发现一首过时歌曲：更新内存报告 + 追加一条事件到中间日志（中断也不丢）。

    dry-run 只在内存模拟并打印，不追加事件、不写任何文件。
    """
    merge_orphan(report, song, kind, detail, reason, quiet=True)
    print(
        f"  [ORPHAN-REPORT] {'将记录' if dry_run else '记录'}过时歌曲: {song}"
        f"（{kind}={detail}, 原因={reason}）"
        f"{'，dry-run 仅列出' if dry_run else '→ 追加到中间日志'}",
        flush=True,
    )
    if not dry_run:
        journal_append({
            "t": "orphan", "bucket": report.get("bucket", ""),
            "song": song, "kind": kind, "detail": detail, "reason": reason,
        })


def prune_orphan_lrcs(dry_run: bool = False, report: dict | None = None) -> int:
    """删除 r/ 中在 m/ 没有同名音频文件的过时歌词，返回清理数量。

    「同名」= 文件名去掉扩展名后的字符串完全相等，不做任何归一化；
    不完全匹配即视为过时、直接删掉。只处理 r/ 下的 .lrc 文件。
    传入 report 时，每发现一首就更新内存报告并追加一条中间日志事件（清文件的同时记录）。
    dry-run 只列出、不删除、不追加事件，保持「不写任何文件」的语义。
    """
    m_dir = ROOT / "m"
    if not m_dir.is_dir():
        print("[WARN] m/ 不存在，跳过过时歌词清理", flush=True)
        return 0
    audio_stems = {p.stem for p in m_dir.iterdir() if p.is_file()}
    orphans = [
        p for p in R_DIR.iterdir()
        if p.is_file() and p.suffix.lower() == ".lrc"
        and p.stem not in audio_stems
    ]
    for p in orphans:
        print(f"  [PRUNE] {'将删除' if dry_run else '删除'}过时歌词: {p.name}", flush=True)
        if report is not None:
            record_orphan(report, p.stem, "lrc", p.name, "no_same_name_audio", dry_run)
        if not dry_run:
            p.unlink()
    print(
        f"过时歌词清理: {len(orphans)} 个" + ("（dry-run 未删除）" if dry_run else ""),
        flush=True,
    )
    return len(orphans)


def load_no_lyrics() -> set[str]:
    """读取「已确认各平台都无歌词」的曲目列表（file 名）；文件不存在返回空集合。"""
    if not NOT_FOUND.is_file():
        return set()
    try:
        data = json.loads(NOT_FOUND.read_text(encoding="utf-8"))
        return {str(x) for x in data} if isinstance(data, list) else set()
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 读取无词记录失败，按空处理: {exc}", flush=True)
        return set()


def mark_no_lyrics(key: str, bucket: set[str], dry_run: bool = False) -> None:
    """把一首确认无词的曲目记进内存集合，并追加一条事件到中间日志。"""
    if key in bucket:
        return
    bucket.add(key)
    if not dry_run:
        journal_append({"t": "nolyric", "op": "add", "file": key})


# ---------- 逐首歌词来源台账 ----------

SOURCE_FIELDS = ("name", "artist", "music", "lrc", "source", "bucket")
BUCKET_FMT = "%m-%d %H:%M"          # 与历史 bucket 一致，如 "12-19 03:55"


def load_source_map() -> dict[str, dict]:
    """读取来源台账，按 music（音频文件名）索引；文件不存在或损坏返回空字典。"""
    if not SOURCE_MAP.is_file():
        return {}
    try:
        data = json.loads(SOURCE_MAP.read_text(encoding="utf-8"))
        return {
            str(x["music"]): x
            for x in data
            if isinstance(x, dict) and x.get("music")
        }
    except Exception as exc:  # noqa: BLE001
        print(f"[WARN] 读取来源台账失败，按空处理: {exc}", flush=True)
        return {}


def save_source_map(rows: dict[str, dict]) -> None:
    """原子写整份台账；按原有 idx 排序，新记录排在末尾。"""
    data = sorted(
        rows.values(),
        key=lambda x: (x.get("idx", 10 ** 9), str(x.get("music", ""))),
    )
    tmp = SOURCE_MAP.with_name(SOURCE_MAP.name + ".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(SOURCE_MAP)


def record_source(song: dict, lrc_name: str, source: str, bucket: str,
                  rows: dict[str, dict], dry_run: bool = False) -> None:
    """命中一首就把来源信息并进内存台账，并追加一条事件到中间日志。"""
    music = song.get("file", "")
    old = rows.get(music) or {}
    rec = {}
    if "idx" in old:
        rec["idx"] = old["idx"]
    rec.update({
        "name": song.get("title") or song.get("name") or "",
        "artist": song.get("artist", ""),
        "music": music,
        "lrc": lrc_name,
        "source": source,
        "bucket": bucket,
    })
    rows[music] = rec
    if not dry_run:
        journal_append({"t": "map", "op": "upsert", "music": music, "data": rec})


def sync_source_map(songs: list, rows: dict[str, dict], dry_run: bool = False,
                    report: dict | None = None) -> int:
    """按 songs.json 同步台账：删掉已不在歌单里的曲目字典，保留已有歌曲的 map 信息。

    在清过时歌词之后、抓词之前调用；只更新内存台账并追加事件到中间日志，
    台账文件本身在收尾提交时统一改写一次（本轮以内内存台账即为抓取依据）。
    传入 report 时，每发现一首过时歌曲就即时更新一次过时清理报告（清字典的同时记录）。
    dry-run 只在内存中模拟、不写文件，保持「不写任何文件」的语义。
    """
    current = {s["file"] for s in songs}
    stale = [k for k in rows if k not in current]
    for key in stale:
        print(f"  [MAP-PRUNE] {'将删除' if dry_run else '删除'}过时来源记录: {key}", flush=True)
        if report is not None:
            record_orphan(report, Path(key).stem, "map", key, "not_in_songs_json", dry_run)
        if not dry_run:
            del rows[key]
            journal_append({"t": "map", "op": "delete", "music": key})
    # 台账文件不在这里写盘：收尾时由 commit_journal 与原 JSON 对比后统一改写一次。
    kept = len(rows) - (len(stale) if dry_run else 0)
    print(
        f"来源台账同步: 保留 {kept} 条，清理过时 {len(stale)} 条"
        + ("（dry-run 未改动文件）" if dry_run else ""),
        flush=True,
    )
    return len(stale)


def backfill_originals(songs: list, rows: dict[str, dict], dry_run: bool = False) -> int:
    """台账缺该曲但同名 lrc 已存在：跳过抓取，直接补一条 source=original 的台账记录。

    bucket 取该 lrc 文件的修改时间（与历史 original 记录口径一致），不伪装成本轮抓取；
    dry-run 只在内存中模拟、不写文件。返回补录数量。
    """
    count = 0
    for idx, s in enumerate(songs):
        file = s["file"]
        if file in rows:
            continue
        lrc_name = target_name(s)
        if not has_lyrics(lrc_name):
            continue
        try:
            b = datetime.fromtimestamp((R_DIR / lrc_name).stat().st_mtime).strftime(BUCKET_FMT)
        except OSError:
            b = datetime.now().strftime(BUCKET_FMT)
        rec = {
            "idx": idx,
            "name": s.get("title") or s.get("name") or "",
            "artist": s.get("artist", ""),
            "music": file,
            "lrc": lrc_name,
            "source": "original",
            "bucket": b,
        }
        rows[file] = rec
        count += 1
        print(
            f"  [MAP-ORIGINAL] {'将补录' if dry_run else '补录'}已有同名歌词、跳过抓取: "
            f"{file} -> source=original (bucket={b})",
            flush=True,
        )
        if not dry_run:
            journal_append({"t": "map", "op": "upsert", "music": file, "data": rec})
    print(
        f"来源台账补录 original: {count} 首"
        + ("（dry-run 未改动文件）" if dry_run else ""),
        flush=True,
    )
    return count


# ---------- 数据源 1：网易云 ----------

def netease_rows(title: str, artist: str) -> list:
    key = f"netease\x00{title}\x00{artist}"
    with _cache_lock:
        if key in _search_cache:
            return _search_cache[key]
    query = f"{artist} {title}".strip()
    url = NETEASE_SEARCH + "?" + urlencode(
        {"s": query, "type": 1, "offset": 0, "limit": 6, "total": "true"}
    )
    data = http_json(url, "https://music.163.com/")
    rows = (data.get("result") or {}).get("songs") or []
    with _cache_lock:
        _search_cache[key] = rows
    return rows


def netease_lyric(song_id: int) -> str:
    url = NETEASE_LYRIC + "?" + urlencode(
        {"os": "pc", "id": song_id, "lv": 1, "kv": 1, "tv": -1}
    )
    data = http_json(url, "https://music.163.com/")
    text = ((data.get("lrc") or {}).get("lyric")) or ""
    return text if timed_lrc(text) else ""


def try_netease(title: str, artist: str) -> tuple[str, str]:
    rows = netease_rows(title, artist)
    best, best_score = None, 0
    for row in rows:
        arts = row.get("artists") or []
        art = arts[0].get("name", "") if arts else ""
        sc = score(title, artist, row.get("name", ""), art)
        if sc > best_score:
            best, best_score = row, sc
    if best and best_score >= 6:
        text = netease_lyric(best["id"])
        if text:
            return text, "netease"
    return "", ""


# ---------- 数据源 2：LRCLIB ----------

def try_lrclib(title: str, artist: str, seconds: int, lrc_name: str = "") -> tuple[str, str]:
    params = {"track_name": title, "artist_name": artist}
    if seconds:
        params["duration"] = seconds
    try:
        data = http_json(LRCLIB_GET + "?" + urlencode(params), "https://lrclib.net/")
        if data.get("syncedLyrics"):
            return data["syncedLyrics"], "lrclib-synced"
        if data.get("plainLyrics"):
            return plain_to_lrc(data["plainLyrics"], seconds, lrc_name), "lrclib-plain"
    except Exception:  # noqa: BLE001
        pass

    try:
        rows = http_json(
            LRCLIB_SEARCH + "?" + urlencode({"track_name": title, "artist_name": artist}),
            "https://lrclib.net/",
        )
    except Exception:  # noqa: BLE001
        return "", ""
    best, best_score = None, 0
    for row in rows or []:
        sc = score(title, artist, row.get("trackName", ""), row.get("artistName", ""))
        if sc > best_score:
            best, best_score = row, sc
    if not best or best_score < 6:
        return "", ""
    synced = best.get("syncedLyrics")
    if synced:
        return synced, "lrclib-synced"
    plain = best.get("plainLyrics")
    return (plain_to_lrc(plain, seconds, lrc_name), "lrclib-plain") if plain else ("", "")


# ---------- 数据源 3：QQ 音乐 ----------

def try_qq(title: str, artist: str) -> tuple[str, str]:
    key = f"qq\x00{title}\x00{artist}"
    with _cache_lock:
        cached = _search_cache.get(key)
    if cached is not None:
        rows = cached
    else:
        query = quote(f"{artist} {title}".strip())
        # w 参数必须是 quote 后的原样，避免 urlencode 二次编码
        url = f"{QQ_SEARCH}?p=1&n=6&w={query}&format=json&cr=1"
        try:
            data = json.loads(http_text(url, "https://y.qq.com/"))
            rows = (data.get("data") or {}).get("song", {}).get("list") or []
        except Exception:  # noqa: BLE001
            rows = []
        with _cache_lock:
            _search_cache[key] = rows

    best, best_score = None, 0
    for row in rows:
        singer = row.get("singer") or []
        artist_name = singer[0].get("name", "") if singer else ""
        sc = score(title, artist, row.get("songname", ""), artist_name)
        if sc > best_score:
            best, best_score = row, sc
    if not best or best_score < 6:
        return "", ""
    try:
        url = (
            f"{QQ_LYRIC}?songmid={best['songmid']}&format=json&nobase64=1"
        )
        data = json.loads(http_text(url, "https://y.qq.com/"))
    except Exception:  # noqa: BLE001
        return "", ""
    text = data.get("lyric") or ""
    return (text, "qq") if timed_lrc(text) else ("", "")


# ---------- 数据源 3：酷狗 ----------

def krc_to_lrc(krc_text: str) -> str:
    """把酷狗 KRC 逐字歌词转成普通 LRC（只取每行起始时间 + 纯文字）。"""
    out = []
    for line in (krc_text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^\[(\d+),(\d+)\](.*)$", line)
        if not m:
            continue
        start_ms = int(m.group(1))
        # 去掉 <起始,时长,标志> 逐字标签，只留文字
        text = re.sub(r"<[^>]*>", "", m.group(3)).strip()
        if not text:
            continue
        t = start_ms // 1000
        cs = (start_ms % 1000) // 10
        out.append(f"[{t // 60:02d}:{t % 60:02d}.{cs:02d}]{text}")
    return "\n".join(out)


def try_kugou(title: str, artist: str, seconds: int) -> tuple[str, str]:
    params = {
        "ver": 1, "man": "yes", "client": "pc",
        "keyword": f"{artist} {title}".strip(),
    }
    if seconds:
        params["duration"] = int(seconds * 1000)
    try:
        data = http_json(
            KUGOU_LYRIC_SEARCH + "?" + urlencode(params), "https://www.kugou.com/"
        )
        rows = data.get("candidates") or []
    except Exception:  # noqa: BLE001
        return "", ""

    best, best_score = None, 0
    for row in rows:
        sc = score(title, artist, row.get("song", ""), row.get("singer", ""))
        if sc > best_score:
            best, best_score = row, sc
    if not best or best_score < 6:
        return "", ""

    try:
        dl_params = {
            "ver": 1, "client": "pc", "id": best["id"],
            "accesskey": best["accesskey"], "format": "lrc", "content": "album",
        }
        data = http_json(
            KUGOU_LYRIC_DOWNLOAD + "?" + urlencode(dl_params), "https://www.kugou.com/"
        )
        raw = base64.b64decode(data["content"])
        if raw[:4] == b"krc1":
            dec = bytes(b ^ KRC_KEY[i % 16] for i, b in enumerate(raw[4:]))
            text = zlib.decompress(dec).decode("utf-8", "replace")
            lrc = krc_to_lrc(text)
        else:
            lrc = raw.decode("utf-8", "replace")
    except Exception:  # noqa: BLE001
        return "", ""
    return (lrc, "kugou") if timed_lrc(lrc) else ("", "")


# ---------- 单首抓取 ----------

def fetch_one(index: int, song: dict) -> tuple[int, str, str]:
    # title/artist 由 enrich_songs() 从音频标签读入内存；兼容旧清单的 name 字段。
    title = song.get("title") or song.get("name") or ""
    artist = song.get("artist", "")
    if not title:
        return index, "missing", ""

    seconds = duration_of(ROOT / "m" / song.get("file", ""))
    # lrc 文件名（不带扩展名）用于 LRCLIB 纯文本「不滚动歌词」首行标记
    lrc_name = Path(song.get("file", "")).stem
    chain = (
        (try_netease, (title, artist)),
        (try_qq, (title, artist)),
        (try_kugou, (title, artist, seconds)),
        (try_lrclib, (title, artist, seconds, lrc_name)),
    )
    for fn, args in chain:
        try:
            text, source = fn(*args)
            if text:
                return index, source, text
        except Exception:  # noqa: BLE001
            pass
    return index, "missing", ""


# ---------- 主流程 ----------

def load_songs() -> list:
    data = json.loads(SONGS_JSON.read_text(encoding="utf-8"))
    if isinstance(data, dict):             # tolerate the old wrapper object
        data = data.get("songs", [])
    return [x for x in data if isinstance(x, dict) and x.get("file")]


def show_status(songs: list) -> None:
    """只读状态：按 file 推导歌词名，检查 r/ 歌词文件与来源台账是否齐全。"""
    rows = load_source_map()
    have = 0
    missing_file = 0
    missing_map = 0
    ready = 0
    to_original = 0
    for s in songs:
        no_file = not has_lyrics(target_name(s))
        no_map = s["file"] not in rows
        if not no_file:
            have += 1
        if no_file:
            missing_file += 1
        if no_map:
            missing_map += 1
        if no_map and not no_file:
            to_original += 1
        if not no_file and not no_map:
            ready += 1
    recorded = load_no_lyrics()
    print(f"总歌曲: {len(songs)}")
    print(f"  r/ 已有歌词文件: {have}")
    print(f"  来源台账条目: {len(rows)}")
    print(f"  缺歌词文件: {missing_file}")
    print(f"  缺台账信息: {missing_map}")
    print(f"  待抓（仅缺歌词文件）: {missing_file}")
    print(f"  其中缺台账但已有同名 lrc（下轮补录 original 并跳过抓取）: {to_original}")
    print(f"  其中已记录「各平台都无歌词」、下次启动跳过: {len(recorded)}")
    ev = load_journal()
    print(f"  未提交的中间日志事件: {len(ev)}"
          + ("（下次正式启动会先回放合并）" if ev else ""))
    print(f"default.lrc: {'存在（保留原内容）' if DEFAULT_LRC.is_file() else '不存在'}")


def main() -> None:
    ap = argparse.ArgumentParser(
        description="批量抓取歌词（网易云 → QQ 音乐 → 酷狗 → LRCLIB），抓一首存一首"
    )
    ap.add_argument("--status", action="store_true", help="只查看状态，不联网、不写文件")
    ap.add_argument("--limit", type=int, default=0, help="只处理前 N 首待抓歌曲（0=全部）")
    ap.add_argument("--workers", type=int, default=WORKERS, help=f"并发数，默认 {WORKERS}")
    ap.add_argument("--dry-run", action="store_true", help="联网抓取但不写任何文件")
    ap.add_argument("--no-delay", action="store_true", help="关闭限速（仅试跑用）")
    ap.add_argument("--delay", type=int, default=0,
                    help="每首间隔固定秒数；0=加权随机 1~240 秒（默认，1 秒概率略高、后面递减）")
    args = ap.parse_args()

    # 断点续跑：上轮若中途结束会留下追加式中间日志，启动时先回放合并到各目标 JSON，
    # 验证无误后删除中间文件；之后的正常流程会自动从缺歌词的曲目继续。
    journal_resume = 0
    if JOURNAL.is_file():
        if args.status or args.dry_run:
            print(
                f"检测到未提交的中间日志: {JOURNAL.name}（{len(load_journal())} 条事件）；"
                f"{'--status' if args.status else '--dry-run'} 只读，不回放、不写文件",
                flush=True,
            )
        else:
            print(f"检测到未提交的中间日志，先回放合并（断点续跑）...", flush=True)
            journal_resume = commit_journal("启动时回放")

    songs = load_songs()
    if args.status:
        show_status(songs)
        return
    enrich_songs(songs)

    R_DIR.mkdir(exist_ok=True)
    I_DIR.mkdir(exist_ok=True)
    if not DEFAULT_LRC.is_file():
        DEFAULT_LRC.write_text("[00:00.00]暂无歌词\n", encoding="utf-8")
        print("已创建 i/default.lrc", flush=True)
    else:
        print("i/default.lrc 已存在，保留原内容", flush=True)

    # 先清过时歌词，再统计待处理曲目（避免已删掉的歌词仍被算作「已有」）。
    # 本轮 bucket 与过时清理报告在此初始化，两处清理共用同一份报告、每发现一首实时更新。
    bucket = datetime.now().strftime(BUCKET_FMT)
    orphan_report = new_orphan_report(bucket)
    pruned = prune_orphan_lrcs(args.dry_run, orphan_report)

    # 已确认各平台都无歌词的曲目（列表存于 __libcache__），下次启动直接跳过、不再联网重试。
    no_lyrics = load_no_lyrics()
    skipped = 0

    # 清除过期歌词之后、抓词之前：按 songs.json 更新一次来源台账
    # （删过时歌曲的字典，保留已有歌曲的 map 信息），后续以更新好的台账为抓取依据。
    source_rows = load_source_map()
    print(f"来源台账: 现有 {len(source_rows)} 条，本轮 bucket={bucket}", flush=True)
    map_pruned = sync_source_map(songs, source_rows, args.dry_run, orphan_report)
    # 缺台账但已有同名 lrc 的歌不抓，直接把 source 记成 original 补进台账。
    map_original = backfill_originals(songs, source_rows, args.dry_run)

    # 待抓：只有歌词文件缺失才抓取并覆盖；已有歌词文件的（含刚补录 original 的）一律跳过。
    # 已记录无词的曲目仍跳过、不联网重试。
    pending = []
    missing_file = 0
    missing_map = 0
    for i, s in enumerate(songs):
        name = target_name(s)
        file = s["file"]
        no_file = not has_lyrics(name)
        if no_file:
            missing_file += 1
        if file not in source_rows:
            missing_map += 1
        if not no_file:
            continue
        if file in no_lyrics:
            skipped += 1
            continue
        pending.append((i, name))
    if args.limit:
        pending = pending[: args.limit]
    print(
        f"共 {len(songs)} 首，待处理 {len(pending)} 首"
        f"（仅缺歌词文件才抓取；缺台账但已有同名 lrc 的补录 original {map_original} 首并跳过；"
        f"补录后仍缺台账信息 {missing_map} 首；已记录无词跳过 {skipped} 首）",
        flush=True,
    )

    # 限速模式（默认）：逐首串行，每首之间 sleep 加权随机 1~240 秒，避免平台风控。
    # --no-delay 模式：保留并发，用于快速试跑。
    slow = not args.no_delay
    gap = args.delay if args.delay > 0 else None
    if slow:
        print(
            f"限速模式：每首间隔 {'%d 秒（固定）' % gap if gap else '加权随机 1~240 秒（1 秒概率略高，后面递减）'}，"
            f"预计 {len(pending) * (gap or DELAY_MEAN) / 60:.0f} 分钟",
            flush=True,
        )

    tally: dict[str, int] = {}
    written = 0
    not_found = 0
    done = 0

    def handle(i: int, name: str, source: str, text: str) -> None:
        """单首结果：抓到立刻写 r/<name>.lrc；台账/无词变更只追加中间日志，收尾统一提交。"""
        nonlocal written, not_found
        with _count_lock:
            tally[source] = tally.get(source, 0) + 1
            if text:
                if not args.dry_run:
                    (R_DIR / name).write_text(text, encoding="utf-8")
                    record_source(songs[i], name, source, bucket, source_rows, args.dry_run)
                    written += 1
            else:
                not_found += 1
                if not args.dry_run:
                    mark_no_lyrics(songs[i]["file"], no_lyrics, args.dry_run)

    if slow:
        for n, (i, name) in enumerate(pending):
            _i, source, text = fetch_one(i, songs[i])
            handle(i, name, source, text)
            done += 1
            print(
                f"  [{done}/{len(pending)}] {songs[i].get('title') or songs[i].get('file', '')} → {source}"
                f"{' (%d 字)' % len(text) if text else ''}"
                f"{'，已写盘' if text and not args.dry_run else ''}",
                flush=True,
            )
            if n < len(pending) - 1:
                wait = gap if gap else random_delay()
                time.sleep(wait)
    else:
        with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
            futures = {pool.submit(fetch_one, i, songs[i]): (i, name) for i, name in pending}
            for fut in as_completed(futures):
                i, name = futures[fut]
                _i, source, text = fut.result()
                handle(i, name, source, text)
                done += 1
                if done % 100 == 0:
                    print(f"  抓取 {done}/{len(pending)}", flush=True)

    # 完全结束后：把中间日志与原 JSON 对比合并、一次性改写、逐条验证，
    # 验证无误才删除中间文件；失败则保留日志，下次启动自动回放（事件幂等）。
    journal_committed = 0
    if not args.dry_run:
        try:
            journal_committed = commit_journal("本轮结束")
        except Exception as exc:  # noqa: BLE001
            journal_committed = -1
            print(
                f"[ERROR] 中间日志提交失败，已保留 {JOURNAL.name}，下次启动自动回放: {exc}",
                file=sys.stderr, flush=True,
            )

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "total": len(songs),
        "attempted": len(pending),
        "sources": tally,
        "written": written,
        "not_found": not_found,
        "pruned": pruned,
        "delay_mode": "off" if not slow else (f"fixed-{gap}s" if gap else "weighted-random-1-240s"),
        "source_map_records": len(source_rows),
        "source_map_pruned": map_pruned,
        "source_map_original": map_original,
        "orphan_report_items": orphan_report["total"],
        "journal_file": JOURNAL.name,
        "journal_resumed": journal_resume,
        "journal_events": journal_committed,
        "skipped_recorded": skipped,
        "recorded_no_lyrics": len(no_lyrics),
        "note": "运行期变更只追加到 lyrics_fetch_journal.jsonl 中间日志；完全结束后与原 JSON 对比合并、一次性改写并验证无误才删除中间文件；启动时发现残留日志则先回放合并（断点续跑）。先清过时歌词并按 songs.json 同步台账，缺台账但已有同名 lrc 的补录 source=original 并跳过抓取，仅缺歌词文件的才抓取覆盖；抓一首存一首，命中记入来源台账，未命中记入无词列表且下次跳过，播放器回退 i/default.lrc",
        "dry_run": args.dry_run,
    }
    if not args.dry_run:
        REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")

    print("来源统计:", tally, flush=True)
    print(
        f"本轮写盘 {written} 首，未命中 {not_found} 首"
        f"（未命中不写占位文件，播放器回退 i/default.lrc）",
        flush=True,
    )
    if args.dry_run:
        print("dry-run：未写入任何文件（含中间日志与过时清理报告）", flush=True)
    else:
        print(f"报告: {REPORT}", flush=True)
        if orphan_report["total"]:
            print(f"过时歌曲清理报告: {orphan_report['total']} 条 -> {ORPHAN_REPORT}", flush=True)
        if journal_committed < 0:
            print(f"中间日志保留待下轮回放: {JOURNAL}", flush=True)


if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print(
            "\n已中断（已写盘的歌词保留；未提交的中间日志保留，下次启动自动回放并从断点续跑）",
            file=sys.stderr,
        )
        sys.exit(130)
