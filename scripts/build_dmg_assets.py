#!/usr/bin/env python3
"""Build DMG installer background (2x supersampled) and standalone Chinese tutorial HTML for Paoying (泡影)."""
from __future__ import annotations

import argparse
import base64
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter


def _find_cn_font(size: int, bold: bool = False):
    from PIL import ImageFont

    candidates = (
        [
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
        ]
        if bold
        else [
            "/System/Library/Fonts/Hiragino Sans GB.ttc",
            "/System/Library/Fonts/STHeiti Light.ttc",
            "/System/Library/Fonts/STHeiti Medium.ttc",
            "/Library/Fonts/Arial Unicode.ttf",
        ]
    )
    for fp in candidates:
        p = Path(fp)
        if p.exists():
            try:
                return ImageFont.truetype(str(p), size=size, index=0)
            except Exception:
                try:
                    return ImageFont.truetype(str(p), size=size)
                except Exception:
                    continue
    return ImageFont.load_default()


def _draw_dashed_rounded_rect(
    draw: ImageDraw.ImageDraw,
    box: tuple[int, int, int, int],
    radius: int,
    color: tuple[int, int, int, int],
    width: int = 3,
    dash_len: int = 18,
    gap_len: int = 12,
) -> None:
    x0, y0, x1, y1 = box
    pts: list[tuple[float, float]] = []
    steps = 12
    corners = [
        (x1 - radius, y0 + radius, -math.pi / 2, 0.0),
        (x1 - radius, y1 - radius, 0.0, math.pi / 2),
        (x0 + radius, y1 - radius, math.pi / 2, math.pi),
        (x0 + radius, y0 + radius, math.pi, 1.5 * math.pi),
    ]
    for cx, cy, a0, a1 in corners:
        for s in range(steps + 1):
            ang = a0 + (a1 - a0) * (s / steps)
            pts.append((cx + radius * math.cos(ang), cy + radius * math.sin(ang)))
    pts.append(pts[0])

    cum = 0.0
    for i in range(len(pts) - 1):
        p0, p1 = pts[i], pts[i + 1]
        seg_len = math.hypot(p1[0] - p0[0], p1[1] - p0[1])
        if seg_len <= 1e-6:
            continue
        pos = 0.0
        while pos < seg_len:
            cycle = (cum + pos) % (dash_len + gap_len)
            if cycle < dash_len:
                step = min(dash_len - cycle, seg_len - pos)
                t0 = pos / seg_len
                t1 = (pos + step) / seg_len
                draw.line(
                    [
                        (p0[0] + (p1[0] - p0[0]) * t0, p0[1] + (p1[1] - p0[1]) * t0),
                        (p0[0] + (p1[0] - p0[0]) * t1, p0[1] + (p1[1] - p0[1]) * t1),
                    ],
                    fill=color,
                    width=width,
                )
                pos += step
            else:
                pos += min((dash_len + gap_len) - cycle, seg_len - pos)
        cum += seg_len


def build_dmg_background(bg_out: Path, version: str) -> None:
    S = 2
    W, H = 1080 * S, 680 * S
    VW = 720 * S
    CX = 360 * S
    img = Image.new("RGBA", (W, H), (242, 245, 250, 255))
    draw = ImageDraw.Draw(img)

    for y in range(H):
        t = min(1.0, y / float(460 * S))
        r = int(248 - t * 14)
        g = int(250 - t * 11)
        b = int(254 - t * 6)
        draw.line([(0, y), (W, y)], fill=(r, g, b, 255))

    glow = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    gdraw = ImageDraw.Draw(glow)
    gdraw.ellipse((55 * S, 85 * S, 325 * S, 315 * S), fill=(56, 189, 248, 28))
    gdraw.ellipse((395 * S, 85 * S, 665 * S, 315 * S), fill=(251, 146, 60, 24))
    gdraw.ellipse((150 * S, -40 * S, 570 * S, 135 * S), fill=(56, 189, 248, 20))
    glow = glow.filter(ImageFilter.GaussianBlur(radius=42 * S))
    img = Image.alpha_composite(img, glow)

    overlay = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    odraw = ImageDraw.Draw(overlay)

    for gx in range(28 * S, W, 32 * S):
        for gy in range(28 * S, H, 32 * S):
            odraw.ellipse((gx - 1, gy - 1, gx + 1, gy + 1), fill=(15, 23, 42, 18))

    cy = 190 * S
    half_box = 56 * S
    left_box = (190 * S - half_box, cy - half_box, 190 * S + half_box, cy + half_box)
    right_box = (530 * S - half_box, cy - half_box, 530 * S + half_box, cy + half_box)

    odraw.rounded_rectangle(left_box, radius=20 * S, fill=(255, 255, 255, 228), outline=(15, 23, 42, 34), width=2)
    odraw.rounded_rectangle(right_box, radius=20 * S, fill=(37, 99, 235, 16))
    _draw_dashed_rounded_rect(
        odraw, right_box, radius=20 * S, color=(37, 99, 235, 148), width=2 * S, dash_len=10 * S, gap_len=7 * S
    )

    ax0, ax1 = 295 * S, 425 * S
    odraw.rounded_rectangle((ax0, cy - 3 * S, ax1 - 14 * S, cy + 3 * S), radius=3 * S, fill=(37, 99, 235, 232))
    odraw.polygon(
        [
            (ax1, cy),
            (ax1 - 20 * S, cy - 13 * S),
            (ax1 - 14 * S, cy),
            (ax1 - 20 * S, cy + 13 * S),
        ],
        fill=(14, 165, 233, 255),
    )

    odraw.line([(115 * S, 304 * S), (VW - 115 * S, 304 * S)], fill=(15, 23, 42, 30), width=2)
    img = Image.alpha_composite(img, overlay)

    text_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(text_layer)

    title_font = _find_cn_font(24 * S, bold=True)
    sub_font = _find_cn_font(11 * S, bold=False)
    hint_font = _find_cn_font(12 * S, bold=True)
    small_font = _find_cn_font(10 * S, bold=False)

    title = "泡影"
    tw = tdraw.textlength(title, font=title_font)
    tdraw.text((CX - tw / 2, 26 * S), title, font=title_font, fill=(15, 23, 42, 255))

    sub = f"PAOYING · AI 智能视频包装工作台 · v{version} · macOS Apple Silicon 开源版"
    sw = tdraw.textlength(sub, font=sub_font)
    tdraw.text((CX - sw / 2, 62 * S), sub, font=sub_font, fill=(71, 85, 105, 245))

    drag_txt = "将左侧应用拖入右侧「应用程序」即可完成安装"
    dw = tdraw.textlength(drag_txt, font=hint_font)
    tdraw.text((CX - dw / 2, 276 * S), drag_txt, font=hint_font, fill=(30, 41, 59, 245))

    tut_hint = "首次打开放行权限与配置说明，请双击下方「安装与使用教程.html」"
    uhw = tdraw.textlength(tut_hint, font=small_font)
    tdraw.text((CX - uhw / 2, 314 * S), tut_hint, font=small_font, fill=(71, 85, 105, 240))

    img = Image.alpha_composite(img, text_layer)
    final_bg = img.resize((1080, 680), Image.Resampling.LANCZOS).convert("RGB")
    bg_out.parent.mkdir(parents=True, exist_ok=True)
    final_bg.save(bg_out, "PNG", dpi=(72, 72))


def build_tutorial_html(logo_path: Path, html_out: Path, version: str) -> None:
    logo_b64 = base64.b64encode(logo_path.read_bytes()).decode("ascii")
    mime = "image/png" if logo_path.suffix.lower() == ".png" else "image/jpeg"
    html = f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>泡影 · AI 智能视频包装工作台 · 安装与使用教程 (v{version})</title>
  <style>
    :root {{
      --bg: #0b0e14;
      --card: #131823;
      --muted: #1b2232;
      --border: rgba(255, 255, 255, 0.1);
      --text: #f1f5f9;
      --sub: #94a3b8;
      --accent: #38bdf8;
      --amber: #fb923c;
      --ok: #10b981;
    }}
    * {{ box-sizing: border-box; }}
    body {{
      margin: 0;
      padding: 36px 18px 64px;
      font-family: -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", sans-serif;
      background: radial-gradient(circle at top center, rgba(56, 189, 248, 0.14), transparent 45%), var(--bg);
      color: var(--text);
      line-height: 1.72;
    }}
    .wrap {{ max-width: 880px; margin: 0 auto; display: flex; flex-direction: column; gap: 20px; }}
    .hero {{
      background: linear-gradient(135deg, rgba(56, 189, 248, 0.14), rgba(251, 146, 60, 0.10));
      border: 1px solid var(--border);
      border-radius: 20px;
      padding: 28px;
      display: flex;
      align-items: center;
      gap: 22px;
      flex-wrap: wrap;
    }}
    .hero img {{
      width: 82px;
      height: 82px;
      border-radius: 20px;
      border: 1px solid rgba(255, 255, 255, 0.18);
      box-shadow: 0 12px 30px rgba(0, 0, 0, 0.45);
      flex-shrink: 0;
    }}
    h1 {{ margin: 0 0 6px; font-size: 24px; letter-spacing: 0.12em; }}
    .tagline {{ margin: 0; color: var(--sub); font-size: 14px; }}
    .badge {{
      display: inline-block;
      margin-top: 10px;
      padding: 3px 10px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.16);
      border: 1px solid rgba(56, 189, 248, 0.35);
      color: #7dd3fc;
      font-size: 12px;
      font-weight: 600;
    }}
    .card {{
      background: var(--card);
      border: 1px solid var(--border);
      border-radius: 18px;
      padding: 22px 24px;
    }}
    h2 {{ margin: 0 0 12px; font-size: 18px; color: #f8fafc; letter-spacing: 0.08em; }}
    p, li {{ font-size: 14.5px; color: #cbd5e1; margin: 6px 0; }}
    ul, ol {{ padding-left: 20px; margin: 8px 0; }}
    code, pre {{
      font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
      background: var(--muted);
      border: 1px solid rgba(255, 255, 255, 0.08);
      border-radius: 8px;
    }}
    code {{ padding: 2px 6px; font-size: 13px; color: #7dd3fc; }}
    pre {{ padding: 12px 14px; overflow-x: auto; font-size: 13px; color: #e2e8f0; margin: 10px 0; }}
    .tip {{
      margin-top: 10px;
      padding: 12px 14px;
      border-radius: 12px;
      background: rgba(16, 185, 129, 0.1);
      border: 1px solid rgba(16, 185, 129, 0.32);
      color: #a7f3d0;
      font-size: 13.5px;
    }}
    .warn {{
      margin-top: 10px;
      padding: 12px 14px;
      border-radius: 12px;
      background: rgba(251, 146, 60, 0.1);
      border: 1px solid rgba(251, 146, 60, 0.35);
      color: #fed7aa;
      font-size: 13.5px;
    }}
    a {{ color: var(--accent); text-decoration: none; }}
    a:hover {{ text-decoration: underline; }}
    .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap: 12px; margin-top: 10px; }}
    .kv {{ background: var(--muted); border: 1px solid var(--border); border-radius: 12px; padding: 12px 14px; }}
    .kv b {{ color: #f8fafc; display: block; margin-bottom: 4px; font-size: 14px; }}
    .kv span {{ color: var(--sub); font-size: 13px; }}
    .footer {{ text-align: center; color: #64748b; font-size: 13px; padding-top: 12px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <img src="data:{mime};base64,{logo_b64}" alt="泡影 Logo" />
      <div>
        <h1>泡影 · PAOYING</h1>
        <p class="tagline">Mac Apple Silicon 原生 AI 智能视频包装工作台 · 虚空光影出品</p>
        <span class="badge">v{version} · macOS 13.0+ (arm64) · MIT 开源版</span>
      </div>
    </div>

    <div class="card">
      <h2>一、安装步骤</h2>
      <ol>
        <li>将 DMG 窗口中的 <strong>泡影.app</strong> 拖拽到右侧的 <strong>应用程序 (Applications)</strong> 文件夹。</li>
        <li>拖入完成后，可直接从「应用程序」或启动台双击打开 <strong>泡影</strong>，无需挂着任何命令行窗口。</li>
      </ol>
      <div class="warn">
        <strong>首次打开提示“已损坏”或“无法验证开发者”？</strong><br />
        因为开源版使用本地 ad-hoc 签名（未购 Apple 商业公证证书），首次打开若被 macOS Gatekeeper 拦截，在「系统设置 → 隐私与安全性」底部点击「仍要打开」，或在终端执行一次以下命令即可永久放行：
        <pre>xattr -cr /Applications/泡影.app</pre>
      </div>
    </div>

    <div class="card">
      <h2>二、首次运行环境初始化</h2>
      <p>如果本机尚未配置 Python 运行依赖，首次打开「泡影」会弹出引导窗口。点击「一键安装并启动」，程序会在你的个人目录 <code>~/.paoying/.venv</code> 中自动安装：</p>
      <ul>
        <li>独立 Python 3.11 虚拟环境（不污染系统 Python）；</li>
        <li>FastAPI / Uvicorn / Pillow / NumPy / mlx-whisper / faster-whisper 核心组件（海外官方源优先，超时自动切换清华镜像）；</li>
        <li>静态原生 <code>ffmpeg</code> / <code>ffprobe</code>（自动保存至 <code>~/.paoying/bin</code>）。</li>
      </ul>
      <div class="tip">所有工程草稿、字幕基线、缓存与 API 配置均保存在 <code>~/.paoying/</code> 下，后续升级覆盖 <code>/Applications/泡影.app</code> 不会丢失任何历史数据。</div>
    </div>

    <div class="card">
      <h2>三、核心功能与常用快捷键</h2>
      <div class="grid">
        <div class="kv"><b>J / K / L</b><span>1x 至 8x 正反倍速穿梭与停播</span></div>
        <div class="kv"><b>I / O / X</b><span>设置入点 / 出点 / 清除区间选区</span></div>
        <div class="kv"><b>V</b><span>禁用或启用选中片段（预览与导出全链路跳过）</span></div>
        <div class="kv"><b>⌘B / B</b><span>切割工具 / 播放头处快速分割</span></div>
        <div class="kv"><b>M</b><span>在「原片人声」轨道打点标记</span></div>
        <div class="kv"><b>⇧Z</b><span>时间线全览适配当前工程时长</span></div>
      </div>
      <ul>
        <li><strong>智能上字幕</strong>：支持导入 <code>.docx / .txt / .srt</code> 逐字稿，结合本地 Whisper 声学模型与 AI 精校、20ms 气口波形校准。</li>
        <li><strong>AI 工作台与 VibeCode</strong>：支持连接 Gemini / OpenAI 兼容接口（在左上角「偏好设置」填写 API Key），提供全片上下文助手、AI 配乐生成与动态标题包装。</li>
        <li><strong>空影 (koshow) 联动</strong>：如本机或局域网运行空影资产库，可在设置页自动探测或填入服务地址，直接检索视频/音频母库。</li>
        <li><strong>无损回批 Final Cut Pro</strong>：支持一键导出 FCPXML 1.11（音频关键帧 + 原生 SRT 字幕 + 透明包装 PNG 序列），以及 1080p/4K 直出成片。</li>
      </ul>
    </div>

    <div class="card">
      <h2>四、开源仓库与版本更新</h2>
      <p>源码、更新日志与问题反馈：<a href="https://github.com/lubuxian/paoying" target="_blank">https://github.com/lubuxian/paoying</a></p>
      <p>在泡影左上角品牌菜单或顶部「帮助」菜单中点击 <strong>「检查更新」</strong>，即可实时查询最新 Release。</p>
    </div>

    <div class="footer">泡影 (Paoying) v{version} · 虚空光影 (Cosmos Film) · MIT License</div>
  </div>
</body>
</html>
"""
    html_out.parent.mkdir(parents=True, exist_ok=True)
    html_out.write_text(html, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="Generate Paoying DMG background and tutorial HTML")
    parser.add_argument("--logo", required=True, help="Path to logo PNG")
    parser.add_argument("--version", required=True, help="Version string (e.g. 1.0.0)")
    parser.add_argument("--bg-out", required=True, help="Output DMG background PNG path")
    parser.add_argument("--html-out", required=True, help="Output tutorial HTML path")
    args = parser.parse_args()

    build_dmg_background(Path(args.bg_out), args.version)
    build_tutorial_html(Path(args.logo), Path(args.html_out), args.version)


if __name__ == "__main__":
    main()
