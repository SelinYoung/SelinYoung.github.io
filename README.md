# GitHub Pages 部署演示仓库

这是一个最小可运行的静态网站，用来走通 GitHub Pages 的完整流程。

## 目录结构

```
github-pages-demo/
├── index.html              # 网站首页（入口文件，必须有）
├── .nojekyll               # 空文件，跳过 Jekyll 构建，避免下划线目录被忽略
├── README.md               # 本说明
└── .github/workflows/
    └── deploy.yml          # 可选的 Actions 自动部署配置（默认分支直推不需要它）
```

## 方式 A：分支直推（最简单，推荐新手）

### 1. 本地预览

在本目录执行：

```bash
python -m http.server 8080
```

打开 `http://localhost:8080` 确认页面正常，然后按 `Ctrl+C` 停止。

### 2. 在 GitHub 上创建空仓库

网页端：右上角 `+` → `New repository` → 填仓库名（例如 `github-pages-demo`）→ **不要勾选** Add a README / .gitignore / license（避免本地首次推送冲突）→ `Create repository`。

命令行端（已安装并登录 `gh` 时）：

```bash
gh repo create github-pages-demo --public --source=. --remote=origin --push
```

### 3. 推送本地文件

```bash
git init
git add .
git commit -m "init: github pages demo"
git branch -M main
git remote add origin https://github.com/<你的用户名>/<仓库名>.git
git push -u origin main
```

### 4. 开启 Pages

进入仓库网页 → `Settings` → `Pages` → `Build and deployment`：

- Source 选 **Deploy from a branch**
- Branch 选 **main**，目录选 **/ (root)**
- 点 `Save`

等待 1–2 分钟，访问：

```
https://<你的用户名>.github.io/<仓库名>/
```

> 如果仓库名与用户名相同（`<用户名>.github.io`），地址就是 `https://<用户名>.github.io/`，没有仓库名后缀。

### 5. 以后每次更新

```bash
# 修改 index.html 后
git add .
git commit -m "update page"
git push
```

推送后约 1–2 分钟自动上线，无需再去 Settings 操作。

## 方式 B：GitHub Actions 自动部署（适合有构建步骤的项目）

仓库里已附带 `.github/workflows/deploy.yml`。使用方式：  
`Settings` → `Pages` → Source 改为 **GitHub Actions**，然后推送代码即自动构建并发布到 `gh-pages` 分支。

如果是 Vite / React / Vue 等框架项目，把 workflow 里的构建步骤换成 `npm ci && npm run build`，并把 `upload-pages-artifact` 的 `path` 改为 `dist`。

## 常见坑

| 现象             | 原因与解决                                                                   |
| -------------- | ----------------------------------------------------------------------- |
| 页面 404         | Pages 没开启，或选错了分支/目录；确认选中 `main` + `/ (root)`                            |
| CSS / JS 加载失败  | 用了绝对路径 `/style.css`，在 `用户名.github.io/仓库名/` 子路径下会指错；改用相对路径 `./style.css` |
| 框架项目资源 404     | Vite 需设置 `base: './'` 或 `base: '/仓库名/'`                                 |
| 刷新子路由 404（SPA） | 需要 404 回退，可把 `index.html` 复制为 `404.html` 作为简单兜底                         |
| 改了没生效          | 浏览器缓存，强制刷新（Ctrl+F5）；或等待 1–2 分钟构建                                        |
| 自定义域名          | 在仓库根目录建 `CNAME` 文件写入域名，并在域名商处把 CNAME 指向 `<用户名>.github.io`               |

## IIS 与 GitHub Pages 的 MIME 差异（本站实测）

仓库中仅保留根目录一个 `web.config`（已合并原 `apk/`、`app/`、`player/` 子目录配置，并用 `<location path="player">` 保留 no-store 策略），**只对 IIS 生效**，GitHub Pages 会完全忽略它。本站关键扩展名在两边的表现：

| 扩展名                                                   | IIS（已配置）                                  | GitHub Pages（mime-db 内置）                 | 影响                                                           |
| ----------------------------------------------------- | ----------------------------------------- | ---------------------------------------- | ------------------------------------------------------------ |
| `.apk`                                                | `application/vnd.android.package-archive` | 已内置同样的类型                                 | 两边均可正常下载安装                                                   |
| `.lrc`                                                | `text/plain; charset=utf-8`               | **未收录**，通常回退为 `application/octet-stream` | 播放器的 `fetch().then(r => r.text())` 仍可正常解析歌词；直接点开链接会下载而不是显示文本 |
| `.flac`                                               | `audio/flac`                              | **未收录**（mime-db 1.54.0 尚无 `.flac` 扩展名映射） | 若将来放入 `.flac` 音频，可能回退为 `application/octet-stream` 导致浏览器无法播放  |
| `.mp3` / `.jpg` / `.png` / `.woff2` / `.svg` / `.ico` | 已显式配置                                     | 已内置                                      | 两边一致，无需处理                                                    |

**结论**：GitHub Pages 无法按仓库自定义 MIME 类型或响应头（`player/web.config` 里的 `Cache-Control: no-store` 在 Pages 上同样不生效）。若迁移到 IIS，根目录这一个 `web.config` 已合并全部 MIME、目录浏览/默认文档设置，以及 `player` 路径的 `Cache-Control: no-store`，且每条映射前都有 `<remove>` 防止与服务器级配置重复定义报 `500.19`；若必须在 GitHub Pages 上强制自定义 MIME/响应头，只能把站点前置一层 CDN（如 Cloudflare）或用其他托管平台。
