# 泡影 (`Paoying`) v1.0

> **Mac Apple Silicon 原生 AI 智能视频包装工作台**
> 虚空光影出品 · MIT 开源

聚焦视频剪辑后段最高频的包装需求：**高精度声学上字幕 · 逐字稿对齐与批量精修 · 多轨时间线与响度感知人声闪避 · VibeCode 动态字幕/标题包装 · AI 工作台 · 无损回批 Final Cut Pro 与 1080p/4K 直出成片**。

---

## 一、直接安装 DMG（推荐）

1. 前往 [GitHub Releases](https://github.com/lubuxian/paoying/releases/latest) 下载 `泡影-AI智能视频包装工作台-v1.0.0-macOS.dmg`。
2. 打开 DMG，将 **`泡影.app`** 拖入右侧 **`应用程序 (Applications)`** 文件夹。
3. 双击「应用程序」中的 **泡影** 即可启动（纯原生桌面窗口，无需挂着命令行）。

> **首次打开权限放行**：开源版使用本地 ad-hoc 签名。若 macOS 提示“已损坏”或“无法验证开发者”，请在「系统设置 → 隐私与安全性」底部点击「仍要打开」，或在终端执行一次：
> ```bash
> xattr -cr /Applications/泡影.app
> ```
>
> **首次环境初始化**：若本机尚未安装 Python 运行依赖，首次启动会弹出引导窗口，一键在 `~/.paoying/.venv` 中配置独立运行环境与静态 FFmpeg（海外官方源优先，超时自动切换国内镜像），不影响系统环境。

---

## 二、核心能力一览

- **高精度字幕引擎**：支持导入 `.docx / .txt / .md / .srt` 逐字稿，自动提取术语注入本地 `mlx-whisper` / `faster-whisper`，结合 20ms RMS 波形气口校准、光标处 `Enter` 断句、批量查找替换及人声覆盖缺失守卫。
- **全高度多轨时间线**：支持 `J/K/L` 1x 至 8x 正反倍速穿梭、`I/O/X` 区间选区、`V` 键禁用/启用片段、红色浏览红线（Skimmer）、吸附线、波形缩放与 `⌘Z / ⇧⌘Z` 撤销重做。
- **智能音频与混音闪避**：自带开源在线音库检索、AI 配乐生成缓存（30 天自动清理）、音频关键帧包络线拖拽、逐轨 `M`/`S` 静音独奏以及响度感知防爆音与人声闪避开关。
- **AI 工作台与 VibeCode 包装**：支持 Gemini 与 OpenAI 兼容接口（可自由拉取模型列表与自适应性价比路由），提供全片上下文助手、代码驱动动态字幕/标题条预览与透明 PNG 序列渲染。
- **无损回批与多格式导出**：一键导出 FCPXML 1.11（音频关键帧 + 原生 SRT 字幕 + 透明包装 PNG 序列 + AI 音频同级归档），支持直出 1080p/4K 成片、多轨独立 `.srt`、静帧 PNG 与分轨音频。
- **可选联动「空影 (`koshow`)」**：无需空影也可纯本地运行；若本机或局域网运行 [空影 (`lubuxian/cosmos-mediavault`)](https://github.com/lubuxian/cosmos-mediavault)，可在设置页自动探测或手动填写地址，直接检索个人视频/音频母库。

---

## 三、开发、实装热替换与 DMG 打包

### 1. 环境要求
- macOS 13.0+ (Apple Silicon `arm64`)
- Xcode Command Line Tools（提供 `swiftc`）
- Python 3.10+（推荐安装 `requirements.txt` 依赖）
- `ffmpeg` / `ffprobe`

### 2. 日常修改并直接推送到本机实装 `/Applications/泡影.app`
所有工程草稿、设置与缓存均保存在 `~/.paoying/` 下，替换 `/Applications/泡影.app` **不会丢失任何数据**。在仓库根目录执行：

```bash
./macos/build_app.sh --install
```

脚本会自动完成：Swift 原生壳编译、Tailwind AOT 静态编译、资源打包签名、优雅关闭旧进程、原子替换 `/Applications/泡影.app` 并重新拉起原生窗口（零终端预览）。

若仅构建不自动拉起，可添加 `--no-launch`；仅构建 `dist/泡影.app` 不安装则直接执行 `./macos/build_app.sh`。

### 3. 生成发布级可视化 DMG
```bash
./scripts/build_macos_dmg.sh
```
输出文件位于 `dist/泡影.dmg`（内含 `泡影.app`、`Applications` 软链接与离线 `安装与使用教程.html`）。

### 4. 运行自动化冒烟测试
```bash
python3 scripts/smoke_test.py
```
（如使用独立虚拟环境，请用对应 venv 的 `python` 运行。）

---

## 四、目录结构

```text
├── app/
│   ├── main.py              # FastAPI 后端服务、AI 工作台与工具总线
│   ├── subtitle_engine.py   # 字幕引擎（逐字稿对齐 / Whisper / AI 精校 / 波形校准）
│   ├── audio_vault.py       # 音库检索、AI 配乐缓存与响度分析
│   ├── webcode_library.py   # VibeCode 动态字幕/标题包装与预设库
│   ├── overlay_renderer.py  # 透明 RGBA PNG 序列渲染与离屏调度
│   ├── packaging.py         # FCPXML 1.11 回批归档与缓存生命周期管理
│   ├── render_engine.py     # VideoToolbox 硬件加速成片合成导出
│   ├── kongying_bridge.py   # 空影 (koshow) 扩展探测桥接
│   └── static/              # Alpine.js + 静态 AOT Tailwind 前端界面
├── macos/
│   ├── main.swift           # 原生 AppKit + WKWebView 桌面壳与首次引导
│   ├── paoying_snap.swift   # 离屏 WKWebView 透明 RGBA PNG 渲染 CLI
│   ├── build_app.sh         # 编译签名与 --install 热替换实装脚本
│   └── AppIcon.icns         # 应用图标
├── scripts/
│   ├── build_dmg_assets.py  # DMG 背景与离线 HTML 教程生成器
│   ├── build_macos_dmg.sh   # 可视化 DMG 打包脚本
│   └── smoke_test.py        # 36 组全链路端到端冒烟测试
└── docs/
    └── architecture-master-plan.md
```

---

## 开源协议

本项目基于 [MIT License](./LICENSE) 开源 · 虚空光影 (Cosmos Film)
