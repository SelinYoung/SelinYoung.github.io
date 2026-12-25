# Ciallo 音乐播放器 — 纯前端静态版

> **本文是项目唯一说明文档**，由原根目录 `README.md` 与 `tools/ReadMe.txt` 合并而来（2026-12-19）。
> 全部改动、排查结论与验证结果记录在 [`__libcache__/ChangLog.md`](__libcache__/ChangLog.md)。

## 一、项目总览（运行期架构）

和 `python_version/` 并列的独立项目，**运行期没有任何后端逻辑**：所有内容都是普通静态文件，由任意 HTTP 文件服务器托管即可。对应原版 Vite「构建期打包、运行期只做静态托管」的模式——这里连封面都不落地成文件，浏览器直接从音乐文件里解析内嵌图片，**歌名/歌手也从音频标签读取**。`songs.json` 由人工维护，**每项只有 `file` 字段**（音乐文件名），浏览器据此构建播放列表。

访问地址（现有 IIS 站点根目录是 `E:\7.HTTPS\home`）：

- 首页：<https://172.16.5.125/player/>
- 打开第 9 首《心路》：<https://172.16.5.125/player/?song=9>（也支持 `#9`）

运行期服务器**不用 Python**；`tools/` 里全是构建期工具，网页跑起来后一个都不会用到。

## 二、目录结构

```
player/
├── index.html            # 页面
├── favicon.svg
├── songs.json            # 歌曲清单（人工维护，数组，每项只有 file 字段）
├── web.config            # IIS：.flac/.lrc 的 MIME + Cache-Control: no-store
├── static/               # CSS / JS（cover.js 解析内嵌封面+标签、main.js 歌词解析）/ 离线 FontAwesome 字体
├── i/
│   ├── default.png        # 封面兜底图
│   └── default.lrc        # 歌词兜底（「暂无歌词」，保留用户自定义署名）
├── m/                    # 2346 首音乐（内嵌封面 + title/artist 标签）
├── r/                    # 歌词 LRC，文件名必须与音频同名（stem.lrc）；缺失时前端回退 i/default.lrc
└── tools/                        # 构建期工具（本文件夹）
    ├── README.md                 # 本文：项目说明 + 工具详解 + 运行/部署方法
    ├── cover.py                  # 内嵌封面解析（ID3v2 APIC/PIC、FLAC/Ogg PICTURE）
    ├── normalize_covers.py       # 把非 PNG 内嵌封面就地转成 PNG
    ├── build_static.py           # 构建：封面归一化（音频改写）+ 封面/音频/标签校验，不写 songs.json
    ├── generateSongsJson.py      # 由 music_list.txt 生成 songs.json（每项只有 file 字段）
    ├── fetch_lyrics.py           # 歌词抓取（清过时 lrc → 网易云 → QQ → 酷狗 → LRCLIB），抓一首存一首
    ├── 1_start_generateSongsList.bat
    ├── 2_start_generateSongsJson.bat
    ├── 3_start_fetch_lyrics.bat
    ├── 4_start_build_static.bat
    └── __libcache__/             # 历史记录、日志、报告、备份等（详见下方规则）
        ├── ChangLog.md             # 工作日志：全部改动、排查过程与验证结果
        ├── songs.json.bak          # 历史清单备份（早期抓取遗留，现已不再生成新备份）
        ├── lyrics_fetch_report.json      # 抓取报告（本轮汇总：来源统计、written、not_found、pruned、delay_mode 等）
        ├── lyrics_not_found.json         # 已确认各平台都无歌词的 file 名列表（下次启动跳过；首次运行后才生成）
        ├── lyrics_fetch_qq_report.json   # 第二轮 QQ 补抓的历史汇总报告（已并入台账，保留作历史）
        ├── orphan_cleanup_report.json    # 本轮过时歌曲清理报告（收尾时由中间日志合并生成）
        ├── lrclib_source_map.json        # 【唯一逐首来源台账】每轮按 songs.json 同步 + 命中即更新
        └── lyrics_fetch_journal.jsonl    # 【追加式中间日志 WAL】运行期只追加，正常收尾验证后删除；残留=上轮中断
```

### 文件组织规则（务必遵守）

**`tools/` 根目录只放四类内容**：批处理（`.bat`）、Python 脚本（`.py`）、必要工具、以及本 `README.md`。不要在此堆放报告、备份、日志或临时文件。

**`tools/__libcache__/` 专门存放非运行期资料**：历史记录、日志说明（`ChangLog.md`）、抓取报告、备份（`.bak`）、来源判定 JSON、被删歌词备份等。以后**凡是脚本生成的报告 / 临时文件 / 备份，一律写进 `tools/__libcache__/`**，不要落在 `tools/` 根目录。

- `fetch_lyrics.py` 的 `REPORT` 指向 `tools/__libcache__/lyrics_fetch_report.json`，`NOT_FOUND` 指向 `tools/__libcache__/lyrics_not_found.json`，`SOURCE_MAP` 指向 `tools/__libcache__/lrclib_source_map.json`，`ORPHAN_REPORT` 指向 `tools/__libcache__/orphan_cleanup_report.json`，`JOURNAL` 指向 `tools/__libcache__/lyrics_fetch_journal.jsonl`，写入前自动建目录；**抓取阶段不写 `songs.json`、不做清单 `.bak` 备份**。`songs.json` 由人工维护，`build_static.py` 只读不写。
- **追加式中间日志（WAL）**：运行期所有 JSON 变更只往 `lyrics_fetch_journal.jsonl` 顺序追加一行自包含事件（不反复全量重写几百 KB 的台账），正常收尾才与「原来的 json」对比合并、一次性改写各目标文件、逐条验证无误后删除中间日志；上轮中断留下的日志在下次启动时先回放合并（断点续跑）。详见「抓取工具」一节。`--dry-run` / `--status` 不写也不回放日志。
- **`lrclib_source_map.json` 是唯一的逐首歌词来源台账**，也是当前歌曲文件的歌词来源依据：每轮在清完过时歌词之后、抓词之前，先按 `songs.json` 同步内存台账（删掉已不在歌单里的曲目字典、保留已有歌曲的 map 信息），本轮以内内存台账即为抓取依据，**台账文件本身在收尾提交时统一改写**；之后每首歌词命中并写盘时，把 `name` / `artist` / `music` / `lrc` / `source` / `bucket` 六个字段并入内存台账并追加一条事件，按 `music` 文件名去重（已有则更新 `source` / `bucket` 并保留原 `idx`，没有则新增）。`bucket` 用本轮启动时刻（`MM-DD HH:MM`）标记轮次。两份汇总报告只有统计数字、没有逐条字段，其对应的逐条记录全部已在此台账中。台账缺某曲但同名歌词已存在时，不抓取，直接把该曲 `source` 补成 `original`。
- `.bat` 由用户自行维护（当前未设置 `PYTHONDONTWRITEBYTECODE`）；若手动运行 `py` 产生了 `__pycache__/`，可直接删除。
- **`__pycache__/` 为什么时有时无**：它不是项目文件，而是 Python 的字节码缓存，只在「脚本导入了同目录的本地模块」时才生成。本工具里只有 `4_start_build_static.bat`（`build_static.py` 里 `from cover import ...` / `from normalize_covers import ...`）会生成 `tools/__pycache__/`（`cover.cpython-311.pyc` 等）；`2_start_generateSongsJson.bat`、`3_start_fetch_lyrics.bat` 只运行单个脚本、不导入本地模块，**不会生成**。它可随时删除、不影响任何功能，下次跑 4 号 bat 又会重建；名字相近的 `__libcache__/` 是常驻的历史/报告目录，不要混淆。

## 三、封面：浏览器内解析

服务器**不保存任何封面文件**。切歌时 `static/js/cover.js`：

1. 对 `m/<music>` 发 `Range: bytes=0-16383` 请求，只读 16 KiB 头部判断容器（ID3v2 / FLAC / Ogg）；
2. 按标签头里的长度再发一次精确的 Range 请求，读出 APIC/PIC 帧或 `METADATA_BLOCK_PICTURE` 块，不会下载整首歌；
3. 解析出图片字节后 `URL.createObjectURL(new Blob(...))` 得到内存中的 `blob:` URL，赋给封面 `<img>` 和背景层；切歌或解析失败时用 `./i/default.png` 兜底，旧 blob URL 会 `revokeObjectURL` 释放。

前端解析器与 `tools/cover.py` 的处理口径一致（含 ID3v2.2 PIC、v2.3 反同步、v2.4 扩展头与 synchsafe 帧长、FLAC PICTURE 块长度、按 magic bytes 判定 MIME）。要求服务器支持 Range/206，IIS 已满足；即使服务端忽略 Range，代码也只读取流的前若干字节后 `cancel()`，不会把几十 MB 音频拉进内存。`no-store` 与「状态只在内存」的策略不变。

**歌名/歌手同样来自音频标签**：`cover.js` 另导出 `extractTags(file)`，用同一套 Range + 标签解析读取**完整标签对象**（ID3 `TIT2`/`TPE1`/`TALB`/`TCON`/`TYER`/`TDRC`/`COMM`/`TRCK`… 及 v2.2 三字符帧，FLAC/Ogg 的 Vorbis `TITLE`/`ARTIST`/`ALBUM`/`GENRE`/`DATE`/`COMMENT`…），统一映射为 `title`/`artist`/`album`/`genre`/`year`/`comment`/`tracknumber`/`composer` 等键，口径与 `tools/fetch_lyrics.py` 的 `get_tags()`（mutagen `easy=True`）一致。`main.js` 在每首歌首次播放时读取一次并缓存到 `s.tags`，读不到时歌名回退文件名（去扩展名）、歌手留空。全库 2346 首中 2345 首 title/artist 齐全，仅 `yihuik苡慧 - 致你.mp3` 缺这两项（构建时会有 `[WARN]`）。

**曲目信息面板（`i` 图标）**：底栏搜索按钮左侧新增 `fa-info-circle` 按钮，点击弹出 `info-popup`，显示当前曲目完整标签（歌名、歌手、专辑、流派、年份、备注、音轨、碟号、专辑歌手、作曲、作词、版权、出版、编码器、编码者、语言、节拍、副标题、分组）及格式（仅扩展名，如 `mp3`），只显示有值的字段。网易云在 FLAC `description` 里塞的 `163 key(Don't modify):...` 加密串不是真实备注，前端自动过滤。面板与播放列表/搜索弹窗互斥，按钮自身与面板内部点击不关闭，点击其它空白位置复位；切歌时若面板开着会刷新为当前曲目。

前端 `cover.js` 与 Python `cover.py` 的两处口径必须保持一致（改解析规则时两边同步）：

- ID3 标签上限 **32 MiB**（原 8 MiB 会漏掉 9~10 MiB 的大标签封面）；
- UTF-16 描述终止符按 **2 字节边界扫描**（原按字节 `find(0x00,0x00)` 错位，导致 22 首封面 blob 开头多一个 `00`，Pillow 打不开）。

`tools/normalize_covers.py` 仍保留：所有音乐的**内嵌封面都是 PNG**，所以不需要扩展名索引（`coverExt` 已删除）。归一化是可选的格式统一（已是 PNG 的文件直接跳过，幂等），不再是封面显示的前提——JPEG 等格式前端也能直接解析。

## 四、与 python_version 的差异

| 项 | Python 版 | 静态版 |
|---|---|---|
| 歌曲清单 | `GET /api/songs`（`songs.py`，含 name/artist） | `GET ./songs.json`（人工维护，仅 `file` 字段） |
| 歌名/歌手 | 后端由清单/标签提供 | 浏览器 Range 读音频标签（`extractTags()`） |
| 封面 | `GET /api/cover/<i>` 后端实时解析 | 浏览器 Range 读取音乐文件、前端解析成 `blob:` URL（无封面文件） |
| 音乐 / 歌词 / 封面兜底 | `server.py` 提供，含 Range/206 | IIS 静态文件提供，同样支持 Range/206 |
| 短链 | `/9`（后端路由） | `?song=9` / `#9`（静态服务器无 SPA fallback） |
| `Cache-Control: no-store` | `server.py` 的 `CACHE_CONTROL` | `web.config` 的 customHeaders |
| HTTPS / Wake Lock | 自签证书的 8000 端口 | 现有 443 IIS 站点（安全上下文） |
| 配置 | `host_ip.json` + `server.py` 配置区 | 无 |

播放逻辑（一屏适配、跑马灯、搜索、播放模式、歌词滚动、屏幕常亮、内存状态 `memoryState`）与 Python 版基本一致，`static/js/main.js` 的差异点：

1. `fetch('./songs.json')` → 数组直接映射为 `[{file, title:'', artist:''}]`，不再有 `data.songs` 包装；
2. 播放时调 `EmbeddedCover.extractCoverUrl(file)` 解析内嵌封面得 `blob:` URL（原 `./covers/<序号>.png` 已废弃），调 `EmbeddedCover.extractTags(file)` 读 title/artist 填歌名与歌手；
3. 音频地址 `./m/<file>`、歌词地址 `./r/<同名 stem>.lrc`（404 自动回退 `./i/default.lrc`）；地址都经 `encodeURIComponent` 编码；
4. `history.replaceState` 从 `/<序号>` 改为 `?song=<序号>`（保留当前目录路径）。

`web.config` 是必须的：IIS 默认没有 `.flac`、`.lrc` 的 MIME 映射（会返回 404.3），也默认不发 `Cache-Control` 头。

## 五、构建期工具详解（tools/ 文件夹）

### 1. cover.py —— 只读的内嵌封面解析器接口

对外就一个 `extract_cover(path)`，返回 `(mime, 图片字节)` 或 `None`。纯标准库，支持 MP3 ID3v2.2/2.3/2.4 的 APIC/PIC、FLAC `METADATA_BLOCK_PICTURE`、Ogg/Opus 里 base64 的 PICTURE；处理 synchsafe 长度、反同步、v2.4 扩展头、压缩/加密帧跳过、按 magic bytes 判定真实 MIME，并有 32 MiB 上限防止把整首歌读进内存。

UTF-16 描述终止符按 2 字节边界扫描，避免 ASCII 字符末尾的 00 被误判为终止符前半字节（曾导致 22 首封面 blob 开头多一个 00，Pillow 打不开）。

绝不写文件。现在唯一用途是给 `build_static.py` 做「每首歌封面能不能解析出来」的校验；同时也是前端 `cover.js` 的解析口径参照。

### 2. normalize_covers.py —— 内嵌封面归一化接口（会改写音频文件）

把非 PNG 的内嵌封面就地转成 PNG：用 Pillow 转图，MP3 重建 APIC/PIC 帧并更新帧长与标签头 synchsafe 大小，FLAC 重建 PICTURE 块的 MIME/宽高/位深/图片长度/块长度。

安全改写：同目录 `.covertmp` 临时文件 + `os.replace()` 原子替换，音频帧按 1 MiB 流式复制，中途失败清理临时文件；已是 PNG 直接跳过（幂等）。Ogg 不改写。导出 `normalize_all()`、`to_png()`，并复用 `cover.py` 里的常量和 `_mime_of` / `_synchsafe`。

历史上是为了让所有封面统一 `.png`、从而去掉 coverExt 索引。现在属于可选步骤：前端本来就能解析 JPEG，它不再是显示封面的前提。**注意：跑一次会把约 1640 首的 JPEG 封面就地转成 PNG，运行前建议先备份 `m/`。**

### 3. build_static.py —— 构建入口 / 校验器（只读 songs.json）

三步，**全程只读 `songs.json`，不写回、不备份**：

1. 读 `songs.json`（数组，每项只有 `file`），打印首数；
2. 调 `normalize_all()` 把非 PNG 内嵌封面就地转 PNG（幂等，已转过的不动）——这是构建期**唯一的音频文件改写**；
3. 逐首校验：音乐文件在、`extract_cover()` 能解析出封面、mutagen 能读到 `title`/`artist`（沿用与抓取工具相同的 `get_tags()` 口径，mutagen 缺失时自动跳过标签校验）。有问题打印 `[WARN]`，但**所有警告非致命，脚本始终退出码 0**（末尾打印 `[INFO] N warning(s) ... build continues.`）。

不生成 `covers/`、不导出封面、不生成/修改 `songs.json`。加歌后跑一次 `py -3 tools/build_static.py` 即完成全量自检。当前基线：2346 首中 2344 项全过（clean = 音乐 + 封面 + 标签），2 条警告：`薛之谦 - 下雨了.mp3` 无内嵌封面、`yihuik苡慧 - 致你.mp3` 缺 title/artist 标签。

**歌词不参与构建校验**：前端按 `r/<同名 stem>.lrc` 取词，文件不存在就回退 `i/default.lrc`，所以缺歌词不算错误。加歌时把歌词按音频文件名同名放进 `r/` 即可，无需改任何 json 字段。

### 4. fetch_lyrics.py —— 歌词批量抓取（一份工具完成全部抓取）

数据源优先级：**网易云音乐 → QQ 音乐 → 酷狗音乐 → LRCLIB → `i/default.lrc` 兜底**。按歌名/歌手打分（>=6 分才接受）避免错配；LRCLIB 是最后的歌词兜底源。`norm()` 打分前会把**常用繁体折算成简体**（内置约 350 字映射表，无额外依赖），避免库内繁体标签与平台简体候选（如「你最近過得好嗎?」/「你最近过得好吗」）被判 0 分而漏抓。

**搜索用的歌名/歌手**：`songs.json` 只有 `file` 字段，脚本开跑前先用 `get_tags()`（mutagen `easy=True`）逐首从 `m/` 音频标签读 `title`/`artist`，只补进内存清单、绝不写回 json；标签读不到时按库内「歌手 - 歌名」命名规律用文件名兜底拆分。这一口径与 `build_static.py`、前端 `extractTags()` 一致。

- 酷狗返回的是加密 KRC（逐字歌词），脚本解读：base64 → 去 4 字节头 → 16 字节密钥循环异或 → zlib 解压 → 转成普通 LRC。
- LRCLIB 纯文本歌词不再伪造均匀时间戳，改为「不滚动歌词」格式：首行 `[00:00:00]文件名`、其余行 `[99:00.00]歌词`，首行作标题在开头显示，其余行 99:00 远超歌曲时长、前端解析后整段静态全显不高亮不滚动。前端 `main.js` 歌词正则已兼容 `[mm:ss.xx]` 与 `[mm:ss:xx]`（三段冒号），纯音乐占位 `[00:00:00]` 也能正常显示。
- **追加式中间日志（WAL，运行期只追加、收尾才改写 JSON）**：为避免每首歌都全量重写几百 KB 的 `lrclib_source_map.json`，运行期所有 JSON 变更（台账 `upsert`/`delete`、无词列表、过时清理报告）只往 `tools/__libcache__/lyrics_fetch_journal.jsonl` **顺序追加一行自包含事件**（每行 O(1) 顺序写并 flush 到页缓存，中断不丢已完成的行；末尾半行在读取时跳过）。事件类型：`t=map` + `op=upsert`/`delete`（含 `music`/`data`）、`t=nolyric`（`file`）、`t=orphan`（`song`/`kind`/`detail`/`reason`/`bucket`），每行带 `time`。**完全结束后** `commit_journal()` 才与「原来的 json」对比合并、一次性原子改写三个目标文件、逐条验证事件生效且无日志之外的差异、写后复读一致，**验证无误才删除中间文件**；任何失败都保留日志。事件均为幂等操作，所以「已写入目标文件但还没删日志」时被中断，回放也不会产生重复或错数据。
- **断点续跑（日志残留即回放）**：启动时若发现 `lyrics_fetch_journal.jsonl` 残留（上轮 Ctrl+C / 强杀），先回放合并并从断点继续，之后正常按 `r/` 歌词文件重算待抓列表；`--status` / `--dry-run` 只提示条数、不回放、不写文件。Ctrl+C 时已写盘的歌词保留、中间日志保留。
- **先清过时歌词，再同步台账，再统计**：统计待处理曲目之前，先删掉 `r/` 里在 `m/` 没有同名音频文件的 `.lrc`（自动清除过时歌词）；同名按 stem **字符串完全相等**判定，不做任何归一化，不完全匹配就删掉；只动 `r/` 下的 `.lrc`，`--dry-run` 只列出不删除，逐个打印 `[PRUNE]` 并给出数量。
- **按 songs.json 同步来源台账**：清完过时歌词之后、抓词之前，按当前歌单更新**内存台账** —— 删掉 `music` 不在 `songs.json` 里的过时字典，保留已有歌曲的 map 信息，每删一条追加一条 `map:delete` 事件（打印 `[MAP-PRUNE]` 与保留/清理数量）。本轮以内内存台账即为抓取依据，台账 JSON 文件在收尾提交时统一改写一次；`--dry-run` 只在内存中模拟、不写文件。
- **过时歌曲清理报告（每发现一首追加一条事件）**：上述两处清理在删对应 lrc / 台账字典的**同时**，更新内存报告并向中间日志追加一条 `orphan` 事件（逐条打印 `[ORPHAN-REPORT]`）；报告 `tools/__libcache__/orphan_cleanup_report.json` 在**收尾提交时**由日志合并生成、验证无误后落盘，中断也不丢（日志在就能重建）。报告含 `generated_at` / `bucket` / `total` / `items`；每首过时歌曲一条，字段 `song`（去扩展名的统一键）、`lrc`（被删歌词名）、`map`（被删字典的 `music`）、`reason`（`no_same_name_audio` / `not_in_songs_json`）、`time`。同一首歌的 lrc 与字典合并成一条；本轮无发现则不创建/不覆盖报告；`--dry-run` 只列出不写。
- **缺台账但同名 lrc 已有 → 补录 `original`、跳过抓取**：同步台账后，凡 `music` 不在台账里、但 `r/` 已有同名非空歌词的曲目，**不联网、不覆盖**，直接补一条台账记录并把 `source` 填成 `original`（打印 `[MAP-ORIGINAL]`），`bucket` 取该 lrc 文件的修改时间，不伪装成本轮抓取；其它字段 `name` / `artist` / `music` / `lrc` / `idx` 照常补齐。补录以 `map:upsert` 事件追加到中间日志，`--dry-run` 只列出不写。
- **待抓判定（仅缺歌词文件才抓）**：只有 `r/` 歌词文件缺失才抓取并覆盖；已有歌词文件的（含刚补录 `original` 的）一律跳过。已记录无词的曲目仍跳过、不联网重试。控制台会分别打印缺歌词文件数与补录后仍缺台账信息数。
- **抓一首存一首**：按优先级处理完一首、拿到歌词文本就立刻**覆盖写** `r/<name>.lrc`（歌词文件本身仍实时落盘），不攒批；同时把该首的 `name` / `artist` / `music` / `lrc` / `source` / `bucket` 并入内存台账，并以 `map:upsert` 事件追加到中间日志（收尾提交时统一改写台账 JSON）。
- **无词列表（自动跳过重复重试）**：各平台都没抓到歌词的曲目，不写占位歌词文件，而是把 `songs.json` 的 `file` 名追加进 `tools/__libcache__/lyrics_not_found.json`（JSON 数组，以 `nolyric:add` 事件追加、收尾提交时落盘）。**下次启动若该文件存在，里面的歌直接跳过、不再联网重试**；`--dry-run` 不写此文件；想重新尝试某几首，从该列表删掉对应项即可。
- **不碰 `songs.json`、不做 json 备份**：抓取阶段完全不改清单（`songs.json` 由人工维护，`build_static.py` 也只读不写）。
- 目标文件名一律由音乐文件名推导（stem + `.lrc`），与音频同名；播放器按同名规则读取，缺失时回退 `i/default.lrc`。
- 限速：默认逐首串行、每首间隔**加权随机 1~240 秒**，避免平台风控。权重按秒数线性递减（1 秒权重 240 最高，240 秒权重 1 最低），即 1 秒概率略高、后面逐级递减；`P(1)≈0.83%`（均匀分布的约 2 倍），均值约 80.7 秒，用于预计耗时估算。`--no-delay` 仅试跑用；`--delay N` 指定固定间隔。
- 命中后覆盖写 `r/<name>.lrc`（仅在缺歌词文件时才会走到这一步）；不覆盖 `i/default.lrc`（只在不存时创建，已存在则保留用户自定义内容）。
- 报告写到 `tools/__libcache__/lyrics_fetch_report.json`（含 `written` / `not_found` / `pruned` / `delay_mode` / `source_map_records` / `source_map_pruned` / `source_map_original` / `orphan_report_items` / `journal_file` / `journal_resumed` / `journal_events` / `skipped_recorded` / `recorded_no_lyrics` / 来源统计）；逐条来源不写报告，统一写台账。`journal_events = -1` 表示收尾提交失败、中间日志已保留待下轮回放。
- 依赖：Python 3 标准库 + mutagen（读歌曲时长与 `title`/`artist` 标签；缺失时时长降级为 0、歌名走文件名兜底）。

运行（可在任意目录执行）：

```bat
py -3 tools/fetch_lyrics.py              完整抓取（回放残留日志 → 清过时歌词 → 同步台账 → 补录 original + 抓缺歌词的歌 → 收尾提交日志，加权随机 1~240 秒/首）
py -3 tools/fetch_lyrics.py --status     只看当前状态（含未提交日志条数），不联网、不写文件
py -3 tools/fetch_lyrics.py --limit 5    只处理前 5 首（试跑）
py -3 tools/fetch_lyrics.py --dry-run    联网抓取但不写任何文件
py -3 tools/fetch_lyrics.py --no-delay   关闭限速（试跑用）
py -3 tools/fetch_lyrics.py --delay 60   指定每首固定间隔秒数（默认加权随机 1~240 秒）
```

**当前歌词覆盖**（2026-12-19 19:53）：`r/` 中约 1393 个同名歌词文件，其余约 953 首无同名歌词、前端自动回退 `i/default.lrc` 显示「暂无歌词」。`songs.json` 里已无 `lrc` 字段，不存在清单与歌词文件的同步问题——把歌词按音频同名放进 `r/` 即刻生效，无需改 json、也无需重新构建。此前删除的 945 首 LRCLIB 歌词的备份与删除清单已由用户清理（`__libcache__` 中不再保留），完整过程见 `__libcache__/ChangLog.md`；这些历史来源仍可在 `lrclib_source_map.json` 的 `source` / `bucket` 字段追溯。

### 5. ChangLog.md —— 工作日志（在 `__libcache__/`）

记录从 2026-12-19 起所有改动、排查结论与验证结果，包括：图片解析 bug（UTF-16 终止符错位 22 首 + 8 MiB 上限 2 首）、`m/` 目录 401.3 权限修复与 206 验证、前端 `cover.js` / `main.js` 同步修复、外部歌词 API 抓取、945 首 LRCLIB 歌词删除等。

### 6. 其他文件（均在 `__libcache__/`）

- `songs.json.bak` —— 早期抓取遗留的清单备份（历史记录，保留；现在抓取和构建都不再生成新备份）。
- `lyrics_fetch_report.json` / `lyrics_fetch_qq_report.json` —— 汇总型抓取报告（只有统计数字，无逐条字段）；最新报告由 `fetch_lyrics.py` 覆盖写入前者。两份报告对应的逐条来源信息已全部并入 `lrclib_source_map.json`，保留作历史统计。
- `lyrics_not_found.json` —— 已确认各平台都无歌词的 `file` 名列表，由 `fetch_lyrics.py` 首次真实运行后生成（收尾提交时落盘）；下次启动跳过其中的曲目，可手动删项以重新尝试。
- `lrclib_source_map.json` —— **唯一、持续更新的逐首来源台账，也是当前歌曲的歌词来源依据**（字段 `idx` / `name` / `artist` / `music` / `lrc` / `source` / `bucket`）。合并基准 2324 条；每轮先按 `songs.json` 同步删过时字典，之后每命中一首即追加或更新一条（收尾提交时统一改写文件）。
- `orphan_cleanup_report.json` —— **本轮过时歌曲清理报告**，由 `fetch_lyrics.py` 在清理 lrc / 台账字典时每发现一首追加一条事件，收尾提交时合并生成；本轮无过时歌曲则不生成。与抓取汇总报告 `lyrics_fetch_report.json` 分开，后者只记本轮抓取统计。
- `lyrics_fetch_journal.jsonl` —— **追加式中间日志（WAL）**，运行期每发生一次 JSON 变更就顺序追加一行自包含事件；正常收尾时与「原来的 json」对比合并、验证无误后**删除**。文件残留说明上轮中途结束，下次启动会先回放合并（断点续跑）；末尾半行（强杀留下）读取时跳过。想放弃上轮未提交的变更，可手动删除此文件。

## 六、加歌 / 改歌单

1. 把音频放进 `m/`，音频里要有内嵌封面与 `title`/`artist` 标签（歌名/歌手由标签读取）；有歌词就把 `.lrc` 放进 `r/`，**文件名必须与音频同名**（`歌名.mp3` → `歌名.lrc`）。
2. 编辑 `songs.json` 的顶层数组，追加一项 `{"file": "音频文件名"}`，顺序即播放列表编号；歌名/歌手/歌词路径都无需写进 json。
3. 执行一次构建（**只读 songs.json，不写任何 json、不生成封面文件**）：

```bat
py -3 tools/build_static.py
```

脚本用 `tools/normalize_covers.py` 把新歌里非 PNG 的内嵌封面转成 PNG（唯一的音频改写），最后用 `tools/cover.py` + mutagen 逐首确认封面与标签可解析、音乐文件齐全；发现封面/音频/标签问题会打印 `[WARN]` 但以退出码 0 结束。歌词缺失不校验，前端自动回退 `i/default.lrc`。

## 七、歌词：来源与兜底

`r/` 里现在有约 1393 个 `.lrc`，来自外部歌词 API 批量抓取（优先级：网易云 → QQ 音乐 → 酷狗音乐 → LRCLIB，按歌名/歌手打分匹配；默认加权随机 1~240 秒/首，1 秒概率略高、后面递减）。**歌词文件名必须与音频同名**，播放器直接请求 `./r/<音频 stem>.lrc`，不再经过 json 的 `lrc` 字段。

2026-12-19 已删除全部 **945 首 LRCLIB 来源歌词**（同步 815 + 纯文本 130），当时的备份与清单已清理，完整过程见 `tools/__libcache__/ChangLog.md`；逐首历史来源以 `lrclib_source_map.json` 为准。另有 22 首各平台都抓不到歌词。

这些无同名歌词的曲目，浏览器请求 `./r/<stem>.lrc` 得到 404 后自动回退 `./i/default.lrc`，显示「暂无歌词」。要恢复某几首，把对应文件从备份复制回 `r/`（保持与音频同名）即刻生效，无需改 json、无需重新构建。

LRCLIB 是最后的歌词兜底源。若它只返回纯文本歌词，不再伪造均匀时间戳，而是写成「不滚动歌词」：

- 首行 `[00:00:00]<文件名>`、其余行 `[99:00.00]<歌词>`；
- 首行作标题在开头显示；其余行 99:00 远超任何歌曲时长，前端解析后同一时间点、不做高亮与滚动，整段歌词静态全显；
- 前端 `main.js` 的歌词正则已同时兼容 `[mm:ss.xx]` 与 `[mm:ss:xx]`（三段冒号），纯音乐占位 `[00:00:00]` 也能显示。

需要补抓或重抓歌词时（已有歌词不会被覆盖），命令见「第五节 · 4. fetch_lyrics.py」。

## 八、运行方法（bat 一键脚本）

按顺序在 Win10 下双击运行（会自动调用 Python 环境处理 `m/` 下的封面并校验）。注意第 2 步生成的 `songs.json` 只有 `file` 字段，可由你手动维护/替换，后续步骤都按新格式读取：

1. `1_start_generateSongsList.bat` —— 生成歌曲列表
2. `2_start_generateSongsJson.bat` —— 生成 `songs.json`
3. `3_start_fetch_lyrics.bat` —— 抓歌词（启动回放残留中间日志 → 先自动清过时 lrc，抓一首存一首，收尾统一提交日志；已有歌词、已记录无词的歌都跳过，可随时重跑断点续补）
4. `4_start_build_static.bat` —— 封面归一化 + 音频/封面/标签校验（只读 songs.json，不写回）

## 九、部署权限（IIS）

站点目录必须对 IIS 匿名账户可读，否则 `m/` 下的音频返回 **401.3**：前端既拿不到音频（无法播放），也拿不到内嵌封面（一直显示 `default.png`），而 `songs.json` 和 `r/` 歌词却能正常返回——这是该问题最典型的现象。

```bat
icacls "E:\7.HTTPS\home\player" /grant "IUSR:(RX)" /T /Q
icacls "E:\7.HTTPS\home\player" /grant "IIS_IUSRS:(RX)" /T /Q
icacls "E:\7.HTTPS\home\player" /grant "BUILTIN\Users:(RX)" /T /Q
```

验证方式：`curl -k -s -o /dev/null -w "%{http_code}\n" -H "Range: bytes=0-16383" "https://172.16.5.125/player/m/<歌曲文件名>"` 应返回 `206`。

## 十、工作日志与维护约定

所有改动、排查过程与验证结果记录在 [`__libcache__/ChangLog.md`](__libcache__/ChangLog.md)。

> **维护约定**：以后每新增一个功能或修复一个问题，都必须**同步更新 `__libcache__/ChangLog.md` 和本 `README.md`**。代码改完不算完成，文档/日志要一起更新；任何一次改动都要在 `ChangLog.md` 追加一条带日期的记录，写清「改了什么 / 为什么 / 验证结果」，不要只改代码不写文档。
>
> **命名约定**：日志用大驼峰（`ChangLog.md`）；执行脚本用小驼峰或下划线命名法（如 `fetch_lyrics.py`、`3_start_fetch_lyrics.bat`）。
>
> **文件放置约定**：`tools/` 根目录只放批处理、Python 脚本、必要工具和本 `README.md`；历史记录、日志、报告、备份、临时文件一律放 `tools/__libcache__/`，脚本生成的报告/备份也写到那里（详见「第二节 · 文件组织规则」）。
