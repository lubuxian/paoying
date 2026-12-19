"""
External Coding Agent Bridge for Paoying VibeCode Subtitle-Strip Engine.
Supports:
- Antigravity CLI (`agy`) using the user's configured Antigravity subscription & models
- OpenCode CLI (`opencode run`) using OpenCode models
- Built-in Paoying AI (Gemini / OpenAI-compatible vision + chat)
Focuses exclusively on packaging selected timeline ranges into animated HTML5 subtitle strips
informed by overlapping subtitles and an extracted midpoint video frame.
"""

from __future__ import annotations

import copy
import json
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path
from typing import Any

import config
import models_api
import webcode_library

_MODELS_CACHE: dict[str, tuple[float, list[dict[str, str]]]] = {}
_MODELS_CACHE_TTL = 300.0


def _resolve_cli_binary(custom_path: str, names: tuple[str, ...], extra_paths: tuple[str, ...]) -> str:
    if custom_path:
        p = Path(custom_path).expanduser()
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
    for name in names:
        hit = shutil.which(name)
        if hit:
            return hit
    for cand in extra_paths:
        p = Path(cand).expanduser()
        if p.is_file() and os.access(str(p), os.X_OK):
            return str(p)
    return ""


def get_agent_status(cfg: dict[str, Any]) -> dict[str, Any]:
    ab = cfg.get("agent_bridge") or {}
    provider = str(ab.get("provider") or "auto").strip().lower()
    model = str(ab.get("model") or "").strip()
    agy_bin = _resolve_cli_binary(
        str(ab.get("agy_path") or ""),
        ("agy",),
        ("~/.local/bin/agy", "/usr/local/bin/agy", "/opt/homebrew/bin/agy"),
    )
    opencode_bin = _resolve_cli_binary(
        str(ab.get("opencode_path") or ""),
        ("opencode",),
        ("~/.opencode/bin/opencode", "~/.local/bin/opencode", "/opt/homebrew/bin/opencode"),
    )

    resolved = "builtin"
    if provider == "antigravity" and agy_bin:
        resolved = "antigravity"
    elif provider == "opencode" and opencode_bin:
        resolved = "opencode"
    elif provider == "auto":
        if agy_bin:
            resolved = "antigravity"
        elif opencode_bin:
            resolved = "opencode"

    return {
        "provider": provider,
        "model": model,
        "resolved": resolved,
        "agy_available": bool(agy_bin),
        "agy_path": agy_bin,
        "opencode_available": bool(opencode_bin),
        "opencode_path": opencode_bin,
    }


def test_agent_connection(cfg: dict[str, Any], provider_override: str = "") -> dict[str, Any]:
    st = get_agent_status(cfg)
    target = (provider_override or st["provider"] or "auto").strip().lower()
    if target == "auto" or not target:
        if st["agy_available"]:
            target = "antigravity"
        elif st["opencode_available"]:
            target = "opencode"
        else:
            target = "builtin"

    if target == "antigravity":
        bin_path = st["agy_path"]
        if not bin_path:
            return {"ok": False, "provider": "antigravity", "message": "未在本机检测到 Antigravity (agy) 命令"}
        try:
            proc = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=8)
            ver = (proc.stdout or proc.stderr or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else "ready"
            if proc.returncode != 0:
                return {"ok": False, "provider": "antigravity", "message": f"Antigravity CLI 执行异常：{ver}"}
            return {"ok": True, "provider": "antigravity", "bin_path": bin_path, "message": f"Antigravity 已连接 ({ver})"}
        except Exception as exc:
            return {"ok": False, "provider": "antigravity", "message": f"Antigravity 探测失败：{exc}"}

    if target == "opencode":
        bin_path = st["opencode_path"]
        if not bin_path:
            return {"ok": False, "provider": "opencode", "message": "未在本机检测到 OpenCode 命令"}
        try:
            proc = subprocess.run([bin_path, "--version"], capture_output=True, text=True, timeout=8)
            ver = (proc.stdout or proc.stderr or "").strip().splitlines()[0] if (proc.stdout or proc.stderr) else "ready"
            if proc.returncode != 0:
                return {"ok": False, "provider": "opencode", "message": f"OpenCode CLI 执行异常：{ver}"}
            return {"ok": True, "provider": "opencode", "bin_path": bin_path, "message": f"OpenCode 已连接 ({ver})"}
        except Exception as exc:
            return {"ok": False, "provider": "opencode", "message": f"OpenCode 探测失败：{exc}"}

    client = models_api.get_ai_client(cfg)
    has_key = bool(getattr(client, "api_key", ""))
    if not has_key:
        return {"ok": False, "provider": "builtin", "message": "内置 AI 尚未配置 API Key，请先填写或切换外部智能体"}
    return {"ok": True, "provider": "builtin", "message": f"已就绪（使用泡影内置 AI · {getattr(client, 'model', '')}）"}


def list_agent_models(cfg: dict[str, Any], provider: str = "") -> dict[str, Any]:
    """List selectable models for the chosen Agent provider (cached for 5 minutes)."""
    st = get_agent_status(cfg)
    target = (provider or st["provider"] or "auto").strip().lower()
    if target == "auto" or not target:
        target = "antigravity" if st["agy_available"] else ("opencode" if st["opencode_available"] else "builtin")

    now = time.time()
    cached = _MODELS_CACHE.get(target)
    if cached and (now - cached[0]) < _MODELS_CACHE_TTL:
        return {"ok": True, "provider": target, "models": cached[1], "cached": True}

    models: list[dict[str, str]] = []
    if target == "antigravity" and st["agy_path"]:
        try:
            proc = subprocess.run([st["agy_path"], "models"], capture_output=True, text=True, timeout=15)
            for line in (proc.stdout or "").splitlines():
                ln = line.strip()
                if not ln or ln.lower().startswith("fetching ") or ln.lower().startswith("error"):
                    continue
                if "\t" in ln:
                    mid, label = ln.split("\t", 1)
                else:
                    parts = ln.split(None, 1)
                    mid = parts[0]
                    label = parts[1] if len(parts) > 1 else parts[0]
                mid = mid.strip()
                if mid and re.match(r"^[a-zA-Z0-9._:/-]+$", mid):
                    models.append({"id": mid, "label": label.strip() or mid})
        except Exception:
            pass
    elif target == "opencode" and st["opencode_path"]:
        try:
            proc = subprocess.run([st["opencode_path"], "models"], capture_output=True, text=True, timeout=15)
            for line in (proc.stdout or "").splitlines():
                ln = line.strip()
                if not ln or " " in ln or "/" not in ln:
                    continue
                models.append({"id": ln, "label": ln})
        except Exception:
            pass
    else:
        ok, items, _ = models_api.list_available_models(cfg)
        if ok and items:
            for it in items:
                mid = str(it.get("id") or "").strip()
                if mid:
                    models.append({"id": mid, "label": str(it.get("name") or mid)})
        if not models:
            client = models_api.get_ai_client(cfg)
            cur_m = str(getattr(client, "model", "") or "gemini-3.5-flash-lite")
            models.append({"id": cur_m, "label": cur_m})

    if models:
        _MODELS_CACHE[target] = (now, models)
    return {"ok": True, "provider": target, "models": models, "cached": False}


def _extract_range_frame(cfg: dict[str, Any], video_path: str, start_sec: float, end_sec: float) -> Path | None:
    vp = (video_path or "").strip()
    if not vp or not Path(vp).is_file():
        return None
    ffmpeg = config.resolve_ffmpeg_bin()
    mid_sec = max(0.0, (float(start_sec) + float(end_sec)) / 2.0)
    tmp_dir = config.get_cache_dirs(cfg)["tmp"]
    tmp_dir.mkdir(parents=True, exist_ok=True)
    out_jpg = tmp_dir / f"vibe_frame_{uuid.uuid4().hex[:8]}.jpg"
    try:
        subprocess.run(
            [
                ffmpeg, "-y", "-v", "error",
                "-ss", f"{mid_sec:.3f}",
                "-i", vp,
                "-frames:v", "1",
                "-vf", "scale=960:-2",
                "-q:v", "4",
                str(out_jpg),
            ],
            capture_output=True,
            timeout=12,
        )
        if out_jpg.is_file() and out_jpg.stat().st_size > 1000:
            return out_jpg
    except Exception:
        pass
    return None


def _extract_html_and_meta(raw: str, default_title: str, default_subtitle: str) -> dict[str, str] | None:
    text = (raw or "").strip()
    if not text:
        return None
    if "{" in text and "}" in text:
        try:
            sub = text[text.find("{") : text.rfind("}") + 1]
            obj = json.loads(sub)
            if isinstance(obj, dict) and "__PAOYING_OVERLAY__" in str(obj.get("html") or ""):
                return {
                    "title": str(obj.get("title") or default_title),
                    "subtitle": str(obj.get("subtitle") or default_subtitle),
                    "reply": str(obj.get("reply") or "已完成字幕条动画生成"),
                    "html": str(obj["html"]),
                }
        except Exception:
            pass

    m = re.search(r"(<!DOCTYPE\s+html[\s\S]*?</html>)", text, re.IGNORECASE)
    if not m:
        m = re.search(r"(<html[\s\S]*?</html>)", text, re.IGNORECASE)
    if m and "__PAOYING_OVERLAY__" in m.group(1):
        return {
            "title": default_title,
            "subtitle": default_subtitle,
            "reply": "已完成字幕条动画生成",
            "html": m.group(1),
        }
    return None


def _build_subtitle_packaging_prompt(
    *,
    prompt: str,
    title_text: str,
    subtitle_text: str,
    start_sec: float,
    end_sec: float,
    subtitle_lines: list[str],
    frame_path: Path | None = None,
    visual_brief: str = "",
    previous_html: str = "",
    annotation: dict[str, Any] | None = None,
) -> str:
    dur = max(0.8, round(end_sec - start_sec, 2))
    sub_block = "\n".join(f"- {ln}" for ln in subtitle_lines if ln) or "（当前选区暂无字幕文本，请根据用户提示提炼 2-6 字短概念标题）"
    frame_note = ""
    if visual_brief:
        frame_note = f"\n【当前画面视觉分析】\n{visual_brief}\n"
    elif frame_path is not None:
        frame_note = f"\n【当前区间抽帧图像路径】（请读取该帧的画面构图、色调与主体留白来协调字幕条配色与位置）：{frame_path}\n"

    anno_desc = ""
    if isinstance(annotation, dict) and annotation:
        anno_desc = (
            f"\n【圈圈改改局部调整区域】left={annotation.get('x_pct', 0):.1f}%, "
            f"top={annotation.get('y_pct', 0):.1f}%, width={annotation.get('w_pct', 20):.1f}%, "
            f"height={annotation.get('h_pct', 20):.1f}%。调整要求：{annotation.get('note') or prompt}\n"
        )
    rev_desc = ""
    if previous_html.strip():
        rev_desc = f"\n【待微调的上一版 HTML（保持整体结构并按需求精修）】\n```html\n{previous_html[:12000]}\n```\n"

    return f"""你是泡影「VibeCode 轻量级字幕条动画生成器」，专注于生成单条 HTML5 动态字幕包装条（如科技风格人名条、章节角标、重点金句卡、数据标签条）。
绝对禁止调用 read_file、grep、终端命令或任何工具！直接根据下列文字描述纯文本输出单页 HTML JSON，不要尝试访问本地磁盘！
硬性规范：
1. 画布尺寸 1920x1080，background: transparent；单条轻量化排版，底部保留 240px 字幕安全区。
2. 仅用纯 2D 矢量变换（translateX / translateY / scale / opacity / clip-path，禁止静态 rotateX / rotateY / perspective 导致字体发糊）。
3. 动画质量要求：禁止“一上来静止满屏”或单一整块淡入；必须有明显的字形擦除/滑动展开（如 `clip-path: inset(...)` 横向揭幕）、装饰线条缩放生长（`scaleY` / `scaleX`）以及主副标题交错缓动进场。
4. 中文文本显式设置 letter-spacing: 0.14em; white-space: nowrap; 主包装容器必须设 id="card"，主标题设 data-role="title"，副标题设 data-role="sub"。
5. 必须挂载 `window.__PAOYING_OVERLAY__ = {{ seek(localSec, durationSec) }}` 并监听 `window.addEventListener('message', e => e.data?.type === 'paoying-seek' && window.__PAOYING_OVERLAY__.seek(e.data.localSec, e.data.durationSec))`；脚本末尾必须调用 **`window.__PAOYING_OVERLAY__.seek(0.0, {dur})`**（确保第 0 帧干净隐藏，第 1 帧起再渐显动画！）。
6. 仅输出 JSON（无 Markdown 围栏）：{{"reply":"简短中文说明","title":"短标题","subtitle":"短副标","html":"<!DOCTYPE html>..."}}。

默认建议时长：{dur}s
参考文案片段：{sub_block}
用户包装需求：{prompt or '设计一条高级感科技风格动态字幕条 / 人名标记条'}
"""


def generate_vibecode_with_agent(
    cfg: dict[str, Any],
    *,
    prompt: str = "",
    title_text: str = "",
    subtitle_text: str = "",
    start_sec: float = 0.0,
    end_sec: float = 4.0,
    video_path: str = "",
    subtitle_lines: list[str] | None = None,
    previous_html: str = "",
    annotation: dict[str, Any] | None = None,
    provider_override: str = "",
    model_override: str = "",
) -> dict[str, Any]:
    st = get_agent_status(cfg)
    chosen = (provider_override or st["provider"] or "auto").strip().lower()
    if chosen == "auto":
        chosen = st["resolved"]
    chosen_model = (model_override or st.get("model") or "").strip()

    sub_list = [str(s).strip() for s in (subtitle_lines or []) if str(s).strip()]
    t_txt = (title_text or (sub_list[0][:10] if sub_list else "") or prompt[:10] or "重点概念").strip()
    s_txt = (subtitle_text or (sub_list[1][:16] if len(sub_list) > 1 else "")).strip()
    dur = max(0.8, round(float(end_sec) - float(start_sec), 2))

    parsed: dict[str, str] | None = None
    used_source = "builtin"
    agent_note = ""

    full_prompt = _build_subtitle_packaging_prompt(
        prompt=prompt,
        title_text=t_txt,
        subtitle_text=s_txt,
        start_sec=float(start_sec),
        end_sec=float(end_sec),
        subtitle_lines=sub_list,
        previous_html=previous_html,
    )

    if chosen == "antigravity" and st["agy_path"]:
        cmd = [st["agy_path"], "-p", full_prompt, "--output-format", "text"]
        if chosen_model and "/" not in chosen_model:
            cmd.extend(["--model", chosen_model])
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            parsed = _extract_html_and_meta(proc.stdout or "", t_txt, s_txt)
            if parsed:
                used_source = "antigravity"
                agent_note = parsed.get("reply", "")
            else:
                agent_note = f"Antigravity 返回未包含有效动画代码，已自动切换内置方案（{(proc.stderr or proc.stdout or '')[:80]}）"
        except Exception as exc:
            agent_note = f"Antigravity 调用回退：{exc}"

    elif chosen == "opencode" and st["opencode_path"]:
        cmd = [st["opencode_path"], "run", "--auto"]
        if chosen_model and "/" in chosen_model:
            cmd.extend(["--model", chosen_model])
        cmd.append(full_prompt)
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90)
            parsed = _extract_html_and_meta(proc.stdout or "", t_txt, s_txt)
            if parsed:
                used_source = "opencode"
                agent_note = parsed.get("reply", "")
            else:
                agent_note = f"OpenCode 返回未包含有效动画代码，已自动切换内置方案（{(proc.stderr or proc.stdout or '')[:80]}）"
        except Exception as exc:
            agent_note = f"OpenCode 调用回退：{exc}"

    # Built-in API synthesis (or fallback if external CLI did not return HTML)
    if parsed is None:
        run_cfg = copy.deepcopy(cfg)
        if chosen_model:
            run_cfg.setdefault("ai", {})["adaptive_model"] = False
            mode = (run_cfg.get("ai") or {}).get("mode", "gemini")
            if mode == "gemini":
                run_cfg.setdefault("ai", {}).setdefault("gemini", {})["model"] = chosen_model
            elif mode == "openai_compat":
                run_cfg.setdefault("ai", {}).setdefault("openai_compat", {})["model"] = chosen_model
            client = models_api.get_ai_client(run_cfg)
        else:
            client, _ = models_api.get_capable_subtitle_ai_client(run_cfg)
        if getattr(client, "api_key", ""):
            try:
                chat_res = client.chat("请严格只返回符合规范的纯 JSON，不调用任何工具。", [{"role": "user", "content": full_prompt}])
                parsed = _extract_html_and_meta(getattr(chat_res, "reply", "") or "", t_txt, s_txt)
                if parsed:
                    used_source = "builtin"
                    agent_note = parsed.get("reply") or f"已通过内置 AI（{getattr(client, 'model', '')}）生成字幕条"
            except Exception as exc:
                agent_note = agent_note or f"内置 AI 调用回退：{exc}"

    if parsed is None:
        fallback_prompt = prompt or (" ".join(sub_list[:2]))
        if isinstance(annotation, dict) and annotation.get("note"):
            fallback_prompt = f"{fallback_prompt}（局部圈选调整：{annotation.get('note')}）"
        res = webcode_library.generate_custom_webcode(
            cfg,
            prompt=fallback_prompt,
            title_text=t_txt,
            subtitle_text=s_txt,
            duration_sec=dur,
        )
        res["provider"] = res.get("source", "builtin")
        res["reply"] = agent_note or ("已通过泡影内置 AI 生成字幕条" if res.get("source") == "ai" else "已按模板生成字幕条预览")
        return res

    safe_html = webcode_library.ensure_seek_postmessage_bridge(parsed["html"])
    item = {
        "id": f"wc_{uuid.uuid4().hex[:8]}",
        "title": parsed["title"][:32],
        "subtitle": parsed["subtitle"][:48],
        "html": safe_html,
        "compact_preview_html": webcode_library.render_compact_preview_html(
            "custom",
            parsed["title"][:32],
            parsed["subtitle"][:48],
            custom_html=safe_html,
        ),
        "source": used_source,
        "provider": used_source,
        "reply": agent_note or "已完成字幕条动画生成",
    }
    webcode_library.save_vibecode_cache_item(cfg, item)
    return item
