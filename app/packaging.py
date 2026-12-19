from __future__ import annotations

import base64
import json
import os
import re
import shutil
import sqlite3
import tempfile
import threading
import time
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any
from urllib.parse import quote
from datetime import datetime, timezone

from config import get_cache_dirs, get_data_dir, get_mounts

from audio_vault import (
    LEGACY_TEMP_CACHE_DIRS,
    MUSIC_CATEGORIES,
    SFX_CATEGORIES,
    _call_gemini_text_json,
    _extract_gemini_text_from_response,
    _parse_json_object,
    build_effective_audio_cfg,
    decode_audio_row,
    delete_ai_draft,
    generate_music_with_lyria,
    get_audio_vault_root,
    load_ai_draft,
    normalize_audio_category,
    normalize_audio_kind,
    probe_audio_metadata_and_peaks,
    resolve_audio_mac_path,
    sanitize_cn_title,
    search_audio_assets,
)
from db import record_ai_usage
from models_api import _post_with_retry, detect_advanced_protocol, estimate_cost_usd, get_ai_client, redact_secrets


# ======================================================================
# FCPXML Rational Timecode Helpers (Strictly Frame-Aligned)
# ======================================================================

_STANDARD_FPS_TABLE: list[tuple[float, int, int]] = [
    (23.976, 1001, 24000),
    (24.0, 100, 2400),
    (25.0, 100, 2500),
    (29.97, 1001, 30000),
    (30.0, 100, 3000),
    (50.0, 100, 5000),
    (59.94, 1001, 60000),
    (60.0, 100, 6000),
]


def fps_to_frame_duration(fps: float) -> tuple[int, int]:
    """Return (frameDuration_num, timescale_den) tuple for standard FCPXML frame rates."""
    val = float(fps or 30.0)
    if val <= 0:
        val = 30.0
    best = min(_STANDARD_FPS_TABLE, key=lambda item: abs(item[0] - val))
    return best[1], best[2]


def sec_to_fcp_rational(sec: float, fps: float = 30.0) -> str:
    """Convert seconds to an exact frame-aligned FCPXML rational time string."""
    s = max(0.0, float(sec or 0.0))
    fd_num, scale = fps_to_frame_duration(fps)
    frames = round((s * scale) / fd_num)
    if frames <= 0:
        return "0s"
    return f"{frames * fd_num}/{scale}s"


def parse_fcp_rational_sec(raw: str | None) -> float:
    """Parse FCPXML time values like '0s', '15s', '3003/30000s' into seconds."""
    txt = str(raw or "").strip().lower().rstrip("s")
    if not txt:
        return 0.0
    if "/" in txt:
        parts = txt.split("/", 1)
        try:
            num = float(parts[0])
            den = float(parts[1])
            return num / den if den != 0 else 0.0
        except ValueError:
            return 0.0
    try:
        return float(txt)
    except ValueError:
        return 0.0


# ======================================================================
# Speech Ducking & Anti-Clip Volume Keyframe Engine
# ======================================================================


def merge_speech_segments(segments: list[dict[str, Any]], gap_threshold: float = 2.0) -> list[tuple[float, float]]:
    """Normalize and merge close speech segments so BGM doesn't pump frantically on short breaths."""
    clean: list[tuple[float, float]] = []
    for seg in segments or []:
        try:
            a = max(0.0, float(seg.get("start", 0.0)))
            b = max(a, float(seg.get("end", 0.0)))
        except (TypeError, ValueError):
            continue
        if b - a >= 0.15:
            clean.append((a, b))
    if not clean:
        return []
    clean.sort(key=lambda x: x[0])
    merged: list[tuple[float, float]] = [clean[0]]
    for a, b in clean[1:]:
        prev_a, prev_b = merged[-1]
        if a - prev_b <= gap_threshold:
            merged[-1] = (prev_a, max(prev_b, b))
        else:
            merged.append((a, b))
    return merged


def compute_ducking_keyframes(
    clip_start: float,
    clip_duration: float,
    speech_segments: list[dict[str, Any]],
    *,
    base_gain_db: float = -8.0,
    duck_db: float = -18.0,
    fade_in: float = 0.8,
    fade_out: float = 1.2,
    duck_enabled: bool = True,
) -> list[dict[str, float]]:
    """
    Build unified volume keyframes (time_sec relative to clip start, db) shared identically
    between browser Web Audio real-time mixing and FCPXML <adjust-volume> export.
    """
    dur = max(0.2, float(clip_duration or 0.2))
    fi = max(0.0, min(dur * 0.45, float(fade_in or 0.0)))
    fo = max(0.0, min(dur * 0.45, float(fade_out or 0.0)))
    base_db = round(max(-48.0, min(6.0, float(base_gain_db))), 1)
    low_db = round(max(-48.0, min(base_db, float(duck_db))), 1)

    merged = merge_speech_segments(speech_segments) if duck_enabled else []
    c_end = clip_start + dur
    local_speeches: list[tuple[float, float]] = []
    for sa, sb in merged:
        if sb <= clip_start or sa >= c_end:
            continue
        la = max(0.0, sa - clip_start)
        lb = min(dur, sb - clip_start)
        if lb - la >= 0.15:
            local_speeches.append((la, lb))

    def _target_level_at(t: float) -> float:
        for la, lb in local_speeches:
            if la <= t <= lb:
                return low_db
        return base_db

    points: list[tuple[float, float]] = []
    # Start / Fade-in
    start_target = _target_level_at(fi if fi > 0.05 else 0.0)
    if fi >= 0.08:
        points.append((0.0, -48.0))
        points.append((round(fi, 3), start_target))
    else:
        points.append((0.0, _target_level_at(0.0)))

    # Duck ramps inside clip body
    body_start = fi + 0.05
    body_end = max(body_start, dur - fo - 0.05)
    for la, lb in local_speeches:
        dip_start = max(body_start, la - 0.28)
        dip_hold = max(dip_start + 0.04, la)
        rise_hold = min(body_end, lb)
        rise_end = min(body_end, lb + 0.35)
        if dip_hold < body_end and rise_hold > body_start:
            if dip_start > body_start + 0.05:
                points.append((round(dip_start, 3), base_db))
            points.append((round(dip_hold, 3), low_db))
            points.append((round(rise_hold, 3), low_db))
            if rise_end < body_end - 0.05:
                points.append((round(rise_end, 3), base_db))

    # End / Fade-out
    if fo >= 0.08:
        end_pre = round(max(0.0, dur - fo), 3)
        points.append((end_pre, _target_level_at(end_pre)))
        points.append((round(dur, 3), -48.0))
    else:
        points.append((round(dur, 3), _target_level_at(dur)))

    # Sort and deduplicate monotonically
    points.sort(key=lambda p: p[0])
    dedup: list[dict[str, float]] = []
    for t_val, db_val in points:
        t_clean = round(max(0.0, min(dur, t_val)), 3)
        db_clean = round(max(-60.0, min(6.0, db_val)), 1)
        if dedup and abs(t_clean - dedup[-1]["time_sec"]) < 0.035:
            dedup[-1]["db"] = db_clean
        else:
            dedup.append({"time_sec": t_clean, "db": db_clean})
    return dedup


# ======================================================================
# Global AI Mode 1: Auto Score BGM Across Entire Video (Recommended)
# ======================================================================


def ai_auto_score_packaging(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    payload: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    duration = max(2.0, float(payload.get("duration") or 0.0))
    script_text = str(payload.get("script_text") or "").strip()
    transcript_segs = payload.get("transcript_segments") if isinstance(payload.get("transcript_segments"), list) else []
    speech_segs = payload.get("speech_segments") if isinstance(payload.get("speech_segments"), list) else []
    scope_mode = str(payload.get("scope_mode") or "all").strip()
    allow_lyria = bool(payload.get("allow_lyria_fallback", True))

    if not speech_segs and transcript_segs:
        speech_segs = [
            {"start": s.get("start", 0.0), "end": s.get("end", 0.0)}
            for s in transcript_segs
            if isinstance(s, dict)
        ]

    timeline_lines: list[str] = []
    for seg in transcript_segs[:80]:
        if isinstance(seg, dict):
            a = float(seg.get("start") or 0.0)
            b = float(seg.get("end") or a)
            txt = str(seg.get("text") or "").strip()
            if txt:
                timeline_lines.append(f"[{a:.1f}s - {b:.1f}s] {txt[:80]}")
    timeline_ctx = "\n".join(timeline_lines) if timeline_lines else "（未提供带时间码逐句转写，请结合总时长与逐字稿均匀规划起承转合）"

    cats_str = "、".join(MUSIC_CATEGORIES)
    prompt = (
        "你是资深影视声音导演与配乐统筹。请阅读以下视频总时长、完整文案与时间码线索，为全片规划 2 到 5 段互不重叠的背景音乐配乐段落（覆盖片头、主体推进与结尾）。\n"
        f"视频总时长：{duration:.2f} 秒\n"
        f"可用标准音乐分类：{cats_str}\n\n"
        f"【全局逐字稿】\n{script_text[:6000] if script_text else '（未提供文字逐字稿，请按标准叙事节奏规划片头引子-中段叙事-结尾升华）'}\n\n"
        f"【带时间码语音参考】\n{timeline_ctx}\n\n"
        "严格只输出 JSON 对象：\n"
        "{\n"
        '  "global_tone": "30~60字总结全片配乐总基调与情绪走势",\n'
        '  "segments": [\n'
        "    {\n"
        '      "start_sec": 0.0,\n'
        '      "end_sec": 28.0,\n'
        '      "label": "片头引子",\n'
        '      "category": "国风雅韵",\n'
        '      "mood": "空灵静谧",\n'
        '      "search_query": "古琴 书房 空灵 慢速",\n'
        '      "base_gain_db": -8.0,\n'
        '      "duck_db": -18.0,\n'
        '      "fade_in": 0.8,\n'
        '      "fade_out": 1.5,\n'
        '      "reason": "15~35字说明为什么这里配这段风格",\n'
        '      "lyria_prompt": "Detailed English prompt if library lacks a good match; end with Instrumental only, no vocals."\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    plan = _call_gemini_text_json(prompt, cfg, main_conn, task_type="packaging_auto_score", temperature=0.25)
    raw_segs = plan.get("segments") if isinstance(plan.get("segments"), list) else []
    if not raw_segs:
        raw_segs = [
            {
                "start_sec": 0.0,
                "end_sec": duration,
                "label": "全片氛围铺底",
                "category": "舒缓治愈",
                "mood": "平和雅致",
                "search_query": "舒缓 治愈 叙事 铺底",
                "base_gain_db": -9.0,
                "duck_db": -18.0,
                "fade_in": 0.8,
                "fade_out": 1.5,
                "reason": "全片稳态温和铺底音乐",
                "lyria_prompt": "Warm calm acoustic and ambient underscore, gentle progression, instrumental only, no vocals.",
            }
        ]

    # Sort and clamp segments so clips never overlap or exceed video duration
    norm_segs: list[dict[str, Any]] = []
    cursor = 0.0
    for s in raw_segs[:6]:
        if not isinstance(s, dict):
            continue
        sa = max(cursor, min(duration - 0.5, float(s.get("start_sec") or cursor)))
        sb = max(sa + 1.5, min(duration, float(s.get("end_sec") or duration)))
        if sa >= duration - 0.5:
            break
        norm_segs.append({**s, "start_sec": round(sa, 2), "end_sec": round(sb, 2)})
        cursor = sb

    clips: list[dict[str, Any]] = []
    used_audio_ids: set[int] = set()
    lyria_used_count = 0

    for idx, seg in enumerate(norm_segs):
        cat = normalize_audio_category("music", str(seg.get("category") or "舒缓治愈"))
        q_str = str(seg.get("search_query") or cat).strip()
        seg_start = float(seg["start_sec"])
        seg_dur = max(1.0, float(seg["end_sec"]) - seg_start)

        chosen_item: dict[str, Any] | None = None
        source_mode = "vault"

        # 1. Try semantic + lexical search in vault (prefer category match, avoid back-to-back dupes)
        search_res = search_audio_assets(
            audio_conn,
            cfg,
            q=q_str,
            audio_kind="music",
            scope_mode=scope_mode,
            semantic=True,
            page_size=8,
        )
        cands = search_res.get("items") or []
        if not cands:
            search_res = search_audio_assets(
                audio_conn,
                cfg,
                q="",
                audio_kind="music",
                category=cat,
                scope_mode=scope_mode,
                semantic=False,
                page_size=8,
            )
            cands = search_res.get("items") or []

        for c in cands:
            if int(c["id"]) not in used_audio_ids:
                chosen_item = c
                break
        if chosen_item is None and cands:
            chosen_item = cands[0]

        # 2. Optional Lyria fallback if vault returned nothing for this segment (max 2 auto generations -> 30-day packaging cache only)
        if chosen_item is None and allow_lyria and lyria_used_count < 2 and str(seg.get("lyria_prompt") or "").strip():
            try:
                dur_mode = "full_song" if seg_dur > 36.0 else "clip_30s"
                gen_res = generate_music_with_lyria(
                    None,
                    cfg,
                    prompt=str(seg["lyria_prompt"]),
                    title_cn=sanitize_cn_title(str(seg.get("label") or f"{cat}配乐")),
                    category=cat,
                    mood=str(seg.get("mood") or ""),
                    duration_mode=dur_mode,
                    instrumental=True,
                    save_to_vault=False,
                    main_conn=main_conn,
                )
                draft_obj = gen_res.get("draft")
                if draft_obj and draft_obj.get("draft_id"):
                    chosen_item = stage_draft_to_packaging_cache(cfg, str(draft_obj["draft_id"]))
                    source_mode = "packaging_ai_cache"
                    lyria_used_count += 1
            except Exception:
                chosen_item = None

        if chosen_item is None:
            continue

        aid_int = int(chosen_item.get("id") or 0)
        if aid_int > 0:
            used_audio_ids.add(aid_int)
        asset_dur = max(1.0, float(chosen_item.get("duration") or seg_dur))
        actual_dur = round(min(seg_dur, asset_dur), 2)
        base_db = float(seg.get("base_gain_db") if seg.get("base_gain_db") is not None else -9.0)
        duck_db = float(seg.get("duck_db") if seg.get("duck_db") is not None else -18.0)
        fi = float(seg.get("fade_in") if seg.get("fade_in") is not None else 0.8)
        fo = float(seg.get("fade_out") if seg.get("fade_out") is not None else 1.2)
        kfs = compute_ducking_keyframes(
            seg_start,
            actual_dur,
            speech_segs,
            base_gain_db=base_db,
            duck_db=duck_db,
            fade_in=fi,
            fade_out=fo,
            duck_enabled=bool(speech_segs),
        )
        lane_idx = _assign_non_overlapping_lane(clips, "bgm", seg_start, seg_start + actual_dur)
        clips.append({
            "clip_id": f"bgm_{idx + 1}_{uuid.uuid4().hex[:6]}",
            "track": "bgm",
            "lane": lane_idx,
            "audio_id": aid_int,
            "title_cn": chosen_item["title_cn"],
            "category": chosen_item["category"],
            "start_sec": round(seg_start, 2),
            "duration_sec": actual_dur,
            "trim_start_sec": 0.0,
            "asset_duration": asset_dur,
            "gain_db": round(base_db, 1),
            "duck_db": round(duck_db, 1),
            "duck_enabled": bool(speech_segs),
            "fade_in": round(fi, 2),
            "fade_out": round(fo, 2),
            "keyframes": kfs,
            "stream_url": chosen_item.get("stream_url") or (f"/api/audio/stream/{aid_int}" if aid_int > 0 else ""),
            "mac_path": chosen_item.get("mac_path") or "",
            "relative_path": chosen_item.get("relative_path") or "",
            "mount_id": chosen_item.get("mount_id") or "local",
            "waveform_peaks": chosen_item.get("waveform_peaks") or [],
            "label": str(seg.get("label") or chosen_item["category"]),
            "reason": str(seg.get("reason") or ""),
            "source_mode": source_mode,
        })

    return {
        "global_tone": str(plan.get("global_tone") or "").strip(),
        "clips": clips,
        "lyria_generated_count": lyria_used_count,
    }


# ======================================================================
# Global AI Mode 2 (Optional): Visual Motion / Code Animation SFX Spotting
# ======================================================================


def _decode_data_url_blob(raw: str, default_mime: str = "image/jpeg") -> tuple[bytes, str] | None:
    txt = str(raw or "").strip()
    if not txt:
        return None
    mime = default_mime
    if txt.startswith("data:") and "," in txt:
        header, b64_part = txt.split(",", 1)
        m = re.match(r"data:([^;]+);base64", header)
        if m:
            mime = m.group(1)
        txt = b64_part
    try:
        return base64.b64decode(txt), mime
    except Exception:
        return None


def _decode_data_url_image(raw: str) -> tuple[bytes, str] | None:
    return _decode_data_url_blob(raw, "image/jpeg")


def ai_spot_visual_sfx(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    payload: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    duration = max(1.0, float(payload.get("duration") or 0.0))
    sheets_raw = payload.get("contact_sheets") if isinstance(payload.get("contact_sheets"), list) else []
    scope_mode = str(payload.get("scope_mode") or "all").strip()
    if not sheets_raw:
        raise ValueError("请先加载参考视频以抽取时间轴预览画面接触表")

    decoded_imgs: list[tuple[bytes, str]] = []
    for s in sheets_raw[:4]:
        item = _decode_data_url_image(str(s))
        if item and len(item[0]) <= 3_500_000:
            decoded_imgs.append(item)
    if not decoded_imgs:
        raise ValueError("接触表画面数据无效")

    sfx_cats = "、".join(SFX_CATEGORIES)
    prompt = (
        "你是影视声音动效（SFX）点位指导。下面这组按时间顺序排列并标有时间码的视频画面接触表，展示了参考成片的画面变化。\n"
        f"视频总时长：{duration:.2f} 秒\n"
        f"可用标准音效分类：{sfx_cats}\n\n"
        "请找出画面中出现**明显动效、代码动画弹出、文字标题入画、场景硬切转场或特写高亮动作**的关键时间点（最多 10 个，宁缺毋滥，不要乱塞），并为其匹配合适音效。\n"
        "严格只输出 JSON 对象：\n"
        "{\n"
        '  "events": [\n'
        "    {\n"
        '      "time_sec": 4.2,\n'
        '      "event_label": "代码动画卡片弹出",\n'
        '      "sfx_category": "UI与字幕音",\n'
        '      "search_query": "清脆 弹出 提示音 UI",\n'
        '      "gain_db": -6.0,\n'
        '      "reason": "画面出现MG图形卡片展开"\n'
        "    }\n"
        "  ]\n"
        "}"
    )

    eff_cfg = build_effective_audio_cfg(cfg)
    ai = eff_cfg.get("ai") or {}
    gc = ai.get("gemini") or {}
    api_key = str(gc.get("api_key") or "").strip()
    base_url = str(gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(gc.get("model") or "gemini-3.5-flash-lite").strip()
    proto = detect_advanced_protocol(base_url, model)

    parsed: dict[str, Any] = {}
    if str(ai.get("mode") or "gemini") == "gemini" and api_key and proto == "gemini":
        parts: list[dict[str, Any]] = [{"text": prompt}]
        for img_bytes, mime in decoded_imgs:
            parts.append({"inlineData": {"mimeType": mime, "data": base64.b64encode(img_bytes).decode("ascii")}})
        resp = _post_with_retry(
            f"{base_url}/models/{model}:generateContent",
            timeout=90.0,
            params={"key": api_key},
            json_payload={
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": 0.2, "maxOutputTokens": 2048, "responseMimeType": "application/json"},
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"视觉动效识音失败 HTTP {resp.status_code}: {resp.text[:260]}"))
        body = resp.json()
        usage = body.get("usageMetadata") or {}
        pt = int(usage.get("promptTokenCount") or 0)
        ot = int(usage.get("candidatesTokenCount") or 0)
        tt = int(usage.get("totalTokenCount") or (pt + ot))
        if main_conn is not None:
            record_ai_usage(
                main_conn,
                purpose="packaging_visual_sfx",
                provider="gemini",
                model=model,
                prompt_tokens=pt,
                output_tokens=ot,
                total_tokens=tt,
                estimated_cost_usd=estimate_cost_usd(model, pt, ot),
            )
            main_conn.commit()
        parsed = _parse_json_object(_extract_gemini_text_from_response(body))
    else:
        client = get_ai_client(eff_cfg)
        # Send first composite sheet via OpenAI-compat vision if configured
        img_bytes, mime = decoded_imgs[0]
        data_uri = f"data:{mime};base64,{base64.b64encode(img_bytes).decode('ascii')}"
        text, pt, ot, tt, used_model = client.chat_reply(
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
            system_prompt="你只输出合法 JSON 对象。",
        )
        if main_conn is not None:
            record_ai_usage(
                main_conn,
                purpose="packaging_visual_sfx",
                provider=client.provider_name,
                model=used_model,
                prompt_tokens=pt,
                output_tokens=ot,
                total_tokens=tt,
                estimated_cost_usd=estimate_cost_usd(used_model, pt, ot),
            )
            main_conn.commit()
        parsed = _parse_json_object(text)

    events = parsed.get("events") if isinstance(parsed.get("events"), list) else []
    clips: list[dict[str, Any]] = []
    for idx, ev in enumerate(events[:12]):
        if not isinstance(ev, dict):
            continue
        t_sec = max(0.0, min(duration - 0.1, float(ev.get("time_sec") or 0.0)))
        cat = normalize_audio_category("sfx", str(ev.get("sfx_category") or "UI与字幕音"))
        q_str = str(ev.get("search_query") or cat).strip()

        res = search_audio_assets(
            audio_conn,
            cfg,
            q=q_str,
            audio_kind="sfx",
            scope_mode=scope_mode,
            semantic=True,
            page_size=5,
        )
        cands = res.get("items") or []
        if not cands:
            res = search_audio_assets(
                audio_conn,
                cfg,
                q="",
                audio_kind="sfx",
                category=cat,
                scope_mode=scope_mode,
                semantic=False,
                page_size=4,
            )
            cands = res.get("items") or []
        if not cands:
            continue

        chosen = cands[0]
        asset_dur = max(0.3, float(chosen.get("duration") or 1.5))
        actual_dur = round(min(asset_dur, max(0.4, duration - t_sec)), 2)
        gain_db = round(max(-36.0, min(3.0, float(ev.get("gain_db") if ev.get("gain_db") is not None else -6.0))), 1)
        kfs = [
            {"time_sec": 0.0, "db": gain_db},
            {"time_sec": actual_dur, "db": gain_db},
        ]
        lane_idx = _assign_non_overlapping_lane(clips, "sfx", t_sec, t_sec + actual_dur)
        clips.append({
            "clip_id": f"sfx_{idx + 1}_{uuid.uuid4().hex[:6]}",
            "track": "sfx",
            "lane": lane_idx,
            "audio_id": int(chosen["id"]),
            "title_cn": chosen["title_cn"],
            "category": chosen["category"],
            "start_sec": round(t_sec, 2),
            "duration_sec": actual_dur,
            "trim_start_sec": 0.0,
            "asset_duration": asset_dur,
            "gain_db": gain_db,
            "duck_db": gain_db,
            "duck_enabled": False,
            "fade_in": 0.0,
            "fade_out": 0.05,
            "keyframes": kfs,
            "stream_url": chosen.get("stream_url") or f"/api/audio/stream/{chosen['id']}",
            "mac_path": chosen.get("mac_path") or "",
            "relative_path": chosen.get("relative_path") or "",
            "mount_id": chosen.get("mount_id") or "local",
            "waveform_peaks": chosen.get("waveform_peaks") or [],
            "label": str(ev.get("event_label") or chosen["category"]),
            "reason": str(ev.get("reason") or ""),
            "source_mode": "visual_sfx",
        })

    return {"clips": clips, "events_detected": len(events)}


# ======================================================================
# Local Range Tool (R Key): Suggest or Lyria-Generate for [In, Out]
# ======================================================================


def _analyze_range_multimodal(
    cfg: dict[str, Any],
    main_conn: sqlite3.Connection | None,
    *,
    range_in: float,
    range_out: float,
    instruction: str,
    target_track: str,
    range_transcript: str,
    surrounding_transcript: str,
    global_script: str,
    global_tone: str,
    range_audio_wav: str,
    range_contact_sheet: str,
) -> dict[str, Any]:
    """
    4-stage multimodal pipeline for Local Range AI:
      1) Transcribe range audio snippet (using Mac Whisper text if supplied, or native Gemini audio listening),
      2) Align with local & global script to identify narrative role,
      3) Inspect range contact-sheet frames for visual style, tone, subject, and pacing,
      4) Output unified style/search/Lyria recommendation JSON.
    """
    range_dur = round(max(0.2, range_out - range_in), 2)
    img_item = _decode_data_url_blob(range_contact_sheet, "image/jpeg")
    if img_item and len(img_item[0]) > 3_500_000:
        img_item = None
    wav_item = _decode_data_url_blob(range_audio_wav, "audio/wav")
    if wav_item and len(wav_item[0]) > 4_500_000:
        wav_item = None

    global_excerpt = (global_script or "").strip()[:5500]
    music_cats = "、".join(MUSIC_CATEGORIES)
    sfx_cats = "、".join(SFX_CATEGORIES)

    prompt = (
        "你是资深影视声音包装导演，正在处理时间线上用户圈出的一个局部片段。\n"
        "请严格依次执行以下 4 步后台分析，并输出唯一合法的 JSON 结果：\n"
        "【第 1 步 · 区间语音自动转录】\n"
        "- 若附带了区间音频文件，请仔细听清并逐句转录该区间里实际说出的口播内容（无语音或纯音乐则填空字符串 \"\"）；若下方已提供本地 Whisper 转录文本，请结合音频语气温和核对校准。\n"
        "【第 2 步 · 与逐字稿 / 全局逐字稿对齐】\n"
        "- 将该区间的口播（或前后相邻字幕）与整篇全片逐字稿进行语义对齐，定位它属于整篇稿件的哪一段核心表述，以及承担什么叙事作用（例如：开篇引入、技法拆解、情绪转折、高潮展现、轻松过渡、结语收束）。\n"
        "【第 3 步 · 区间抽帧画面风格与基调分析】\n"
        "- 仔细观察附带的该区间画面关键帧拼接图（含左上角时间码），识别画面主体（书画运笔、器材展示、软件代码界面、口播近景、转场动效等）、色彩光影氛围、节奏快慢与情绪基调。\n"
        "【第 4 步 · 音频风格匹配与检索 / 创作决策】\n"
        "- 综合口播内容、全篇逐字稿语境、画面视觉基调，以及用户补充要求（若有），决策应该铺设音乐(bgm)还是音效(sfx)，并给出精准中文检索词和完整英文 Lyria 配乐 Prompt。\n\n"
        f"区间时间：{range_in:.2f}s - {range_out:.2f}s（时长 {range_dur:.2f}s）\n"
        f"用户指定轨道倾向：{target_track}\n"
        f"用户补充需求：{instruction or '（无额外手输文字，请全权依据上述多模态声画分析结果自动决策）'}\n"
        f"全片已有总调性参考：{global_tone or '（未预设）'}\n"
        f"本地已提取的区间转录：{range_transcript or '（待根据区间音频自动听写转录）'}\n"
        f"相邻上下文文本：{surrounding_transcript or '（无）'}\n"
        f"全篇逐字稿原文参考：\n{global_excerpt or '（未提供全篇逐字稿）'}\n\n"
        f"可选音乐标准大类：{music_cats}\n"
        f"可选音效标准大类：{sfx_cats}\n\n"
        "严格只输出以下结构的合法 JSON 对象：\n"
        "{\n"
        '  "transcribed_speech": "该区间内口播原话转录（无说话则填空字符串）",\n'
        '  "matched_script_excerpt": "在全局逐字稿中匹配到的对应核心句子或段落摘要（20-45字，无逐字稿则概括口播主题）",\n'
        '  "narrative_role": "一句话定位叙事角色（如：开篇悬念引入 / 核心笔法教学讲解 / 节奏转折过渡）",\n'
        '  "visual_summary": "依据区间抽帧概括画面内容与构图动势（15-35字）",\n'
        '  "style_tone": "总结声画合一的气氛基调关键词（如：清雅古韵·留白静谧 / 现代极客·轻快律动）",\n'
        '  "recommended_track": "bgm 或 sfx",\n'
        '  "recommended_category": "严格从上方标准大类中择一",\n'
        '  "mood": "2-4字情绪标签",\n'
        '  "bpm_feel": "慢速 或 中速 或 快速",\n'
        '  "title_cn": "6-10字新曲目中文命名",\n'
        '  "search_query": "2-5个高精准中文音库检索关键词，空格分隔",\n'
        '  "suggested_gain_db": -8.0,\n'
        '  "reason": "30-60字中文推荐理由，说明为何契合当前口播与画面基调",\n'
        '  "lyria_prompt": "Detailed English music prompt matching visual tone and speech pacing, ending with Instrumental only, no vocals."\n'
        "}"
    )

    eff_cfg = build_effective_audio_cfg(cfg)
    ai = eff_cfg.get("ai") or {}
    gc = ai.get("gemini") or {}
    api_key = str(gc.get("api_key") or "").strip()
    base_url = str(gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(gc.get("model") or "gemini-3.5-flash-lite").strip()
    proto = detect_advanced_protocol(base_url, model)

    if str(ai.get("mode") or "gemini") == "gemini" and api_key and proto == "gemini":
        parts: list[dict[str, Any]] = [{"text": prompt}]
        if wav_item:
            parts.append({"inlineData": {"mimeType": wav_item[1], "data": base64.b64encode(wav_item[0]).decode("ascii")}})
        if img_item:
            parts.append({"inlineData": {"mimeType": img_item[1], "data": base64.b64encode(img_item[0]).decode("ascii")}})
        resp = _post_with_retry(
            f"{base_url}/models/{model}:generateContent",
            timeout=90.0,
            params={"key": api_key},
            json_payload={
                "contents": [{"role": "user", "parts": parts}],
                "generationConfig": {"temperature": 0.25, "maxOutputTokens": 2048, "responseMimeType": "application/json"},
            },
        )
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"区间多模态分析失败 HTTP {resp.status_code}: {resp.text[:260]}"))
        body = resp.json()
        usage = body.get("usageMetadata") or {}
        pt = int(usage.get("promptTokenCount") or 0)
        ot = int(usage.get("candidatesTokenCount") or 0)
        tt = int(usage.get("totalTokenCount") or (pt + ot))
        if main_conn is not None:
            record_ai_usage(
                main_conn,
                purpose="packaging_range_multimodal",
                provider="gemini",
                model=model,
                prompt_tokens=pt,
                output_tokens=ot,
                total_tokens=tt,
                estimated_cost_usd=estimate_cost_usd(model, pt, ot),
            )
            main_conn.commit()
        parsed = _parse_json_object(_extract_gemini_text_from_response(body))
        if isinstance(parsed, dict) and parsed:
            return parsed

    if img_item:
        client = get_ai_client(eff_cfg)
        data_uri = f"data:{img_item[1]};base64,{base64.b64encode(img_item[0]).decode('ascii')}"
        text, pt, ot, tt, used_model = client.chat_reply(
            messages=[
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {"type": "image_url", "image_url": {"url": data_uri}},
                    ],
                }
            ],
            system_prompt="你只输出合法 JSON 对象。",
        )
        if main_conn is not None:
            record_ai_usage(
                main_conn,
                purpose="packaging_range_multimodal",
                provider=client.provider_name,
                model=used_model,
                prompt_tokens=pt,
                output_tokens=ot,
                total_tokens=tt,
                estimated_cost_usd=estimate_cost_usd(used_model, pt, ot),
            )
            main_conn.commit()
        parsed = _parse_json_object(text)
        if isinstance(parsed, dict) and parsed:
            return parsed

    parsed_txt = _call_gemini_text_json(prompt, cfg, main_conn, task_type="packaging_range_multimodal", temperature=0.25)
    return parsed_txt if isinstance(parsed_txt, dict) else {}


def ai_suggest_for_range(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    payload: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    range_in = max(0.0, float(payload.get("range_in") if payload.get("range_in") is not None else (payload.get("range_start") or 0.0)))
    raw_out = payload.get("range_out") if payload.get("range_out") is not None else payload.get("range_end")
    range_out = max(range_in + 0.2, float(raw_out if raw_out is not None else (range_in + 5.0)))
    range_dur = round(range_out - range_in, 2)
    instruction = str(payload.get("instruction") or "").strip()
    mode = str(payload.get("mode") or "vault_search").strip().lower()
    target_track = str(payload.get("target_track") or "auto").strip().lower()
    range_transcript = str(payload.get("range_transcript") or payload.get("transcript_context") or "").strip()
    surrounding_transcript = str(payload.get("surrounding_transcript") or "").strip()
    global_script = str(payload.get("global_script") or payload.get("full_script") or "").strip()
    global_tone = str(payload.get("global_tone") or "").strip()
    range_audio_wav = str(payload.get("range_audio_wav") or "").strip()
    range_contact_sheet = str(payload.get("range_contact_sheet") or "").strip()
    scope_mode = str(payload.get("scope_mode") or "all").strip()

    if not any([instruction, range_transcript, range_audio_wav, range_contact_sheet, global_script]):
        raise ValueError("请先挂载参考片、导入逐字稿或输入区间需求")

    analysis = _analyze_range_multimodal(
        cfg,
        main_conn,
        range_in=range_in,
        range_out=range_out,
        instruction=instruction,
        target_track=target_track,
        range_transcript=range_transcript,
        surrounding_transcript=surrounding_transcript,
        global_script=global_script,
        global_tone=global_tone,
        range_audio_wav=range_audio_wav,
        range_contact_sheet=range_contact_sheet,
    )

    rec_track_raw = str(analysis.get("recommended_track") or ("sfx" if range_dur <= 5.5 else "bgm")).strip().lower()
    rec_track = "sfx" if (target_track == "sfx" or (target_track == "auto" and "sfx" in rec_track_raw)) else "bgm"
    rec_kind = "sfx" if rec_track == "sfx" else "music"
    rec_cat = normalize_audio_category(rec_kind, str(analysis.get("recommended_category") or ("UI与字幕音" if rec_kind == "sfx" else "舒缓治愈")))

    transcribed = str(analysis.get("transcribed_speech") or range_transcript).strip()
    analysis_summary = {
        "transcribed_speech": transcribed,
        "matched_script_excerpt": str(analysis.get("matched_script_excerpt") or "").strip(),
        "narrative_role": str(analysis.get("narrative_role") or "").strip(),
        "visual_summary": str(analysis.get("visual_summary") or "").strip(),
        "style_tone": str(analysis.get("style_tone") or "").strip(),
        "recommended_track": rec_track,
        "recommended_category": rec_cat,
        "mood": str(analysis.get("mood") or "").strip(),
        "bpm_feel": str(analysis.get("bpm_feel") or "中速").strip(),
        "search_query": str(analysis.get("search_query") or "").strip(),
    }

    if mode == "lyria_generate":
        dur_mode = "full_song" if range_dur > 34.0 else "clip_30s"
        music_cat = normalize_audio_category("music", str(analysis.get("recommended_category") or "舒缓治愈"))
        lyria_prompt = str(analysis.get("lyria_prompt") or "").strip()
        if not lyria_prompt:
            lyria_prompt = f"{analysis_summary['style_tone']} {instruction or transcribed or 'calm artistic documentary score'}, Instrumental only, no vocals."
        gen = generate_music_with_lyria(
            None,
            cfg,
            prompt=lyria_prompt,
            title_cn=str(analysis.get("title_cn") or "区间定制配乐"),
            category=music_cat,
            mood=analysis_summary["mood"],
            bpm_feel=analysis_summary["bpm_feel"] or "中速",
            duration_mode=dur_mode,
            instrumental=True,
            save_to_vault=False,
            main_conn=main_conn,
        )
        return {
            "mode": "lyria_generate",
            "range_in": range_in,
            "range_out": range_out,
            "reply": str(analysis.get("reason") or "已结合区间语音、逐字稿及画面基调为你定制配乐"),
            "recommended_track": "bgm",
            "analysis": analysis_summary,
            "draft": gen.get("draft"),
            "candidates": [],
        }

    # Mode: vault_search
    eff_kind = normalize_audio_kind("music" if target_track == "bgm" else ("sfx" if target_track == "sfx" else rec_kind))
    q_text = str(analysis.get("search_query") or instruction or analysis_summary["style_tone"] or transcribed[:24]).strip()
    rec_gain = float(analysis.get("suggested_gain_db") if analysis.get("suggested_gain_db") is not None else (-5.5 if eff_kind == "sfx" else -8.5))

    res = search_audio_assets(
        audio_conn,
        cfg,
        q=q_text,
        audio_kind=eff_kind,
        scope_mode=scope_mode,
        semantic=True,
        page_size=6,
    )
    items = res.get("items") or []
    if not items and rec_cat:
        res = search_audio_assets(
            audio_conn,
            cfg,
            q="",
            audio_kind=eff_kind,
            category=rec_cat,
            scope_mode=scope_mode,
            semantic=False,
            page_size=6,
        )
        items = res.get("items") or []
    if not items:
        res = search_audio_assets(
            audio_conn,
            cfg,
            q=instruction or q_text,
            audio_kind="",
            scope_mode="all",
            semantic=True,
            page_size=6,
        )
        items = res.get("items") or []

    return {
        "mode": "vault_search",
        "range_in": range_in,
        "range_out": range_out,
        "reply": str(analysis.get("reason") or f"已结合区间语音、逐字稿与画面基调从库中匹配「{range_in:.1f}s - {range_out:.1f}s」候选素材"),
        "suggested_gain_db": round(max(-36.0, min(3.0, rec_gain)), 1),
        "recommended_track": rec_track,
        "analysis": analysis_summary,
        "candidates": items[:5],
        "draft": None,
    }


# ======================================================================
# 30-Day Ephemeral Packaging AI Cache & Multi-Lane Helpers
# ======================================================================

PACKAGING_AI_CACHE_TTL_DAYS = 30
PACKAGING_AI_CACHE_MAX_MB = 500
_FCP_ANCHOR_FOLLOWING_TAGS = frozenset({
    "marker",
    "chapter-marker",
    "keyword",
    "rating",
    "analysis-marker",
    "audio-channel-source",
    "filter-video",
    "filter-video-mask",
    "filter-audio",
    "metadata",
})


def _assign_non_overlapping_lane(
    existing_clips: list[dict[str, Any]],
    track: str,
    start_sec: float,
    end_sec: float,
) -> int:
    lane = 0
    while True:
        conflict = False
        for c in existing_clips:
            if c.get("track") != track or int(c.get("lane") or 0) != lane:
                continue
            cs = float(c.get("start_sec") or 0.0)
            ce = cs + float(c.get("duration_sec") or 0.0)
            if ce > start_sec + 0.02 and cs < end_sec - 0.02:
                conflict = True
                break
        if not conflict:
            return lane
        lane += 1


def get_packaging_ai_cache_dir(cfg: dict[str, Any]) -> Path:
    d = get_data_dir(cfg) / "cache" / "packaging_ai_audio"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resolve_packaging_cache_mac_path(cfg: dict[str, Any], filename: str) -> str:
    fn = Path(str(filename or "")).name
    if not fn:
        return ""
    return str((get_packaging_ai_cache_dir(cfg) / fn).resolve())


def get_packaging_ai_cache_stats(cfg: dict[str, Any]) -> dict[str, Any]:
    cache_dir = get_packaging_ai_cache_dir(cfg)
    max_mb = int(((cfg.get("packaging_plugin") or {}).get("max_cache_mb")) or PACKAGING_AI_CACHE_MAX_MB)
    total_bytes = 0
    count = 0
    for fp in cache_dir.iterdir():
        if fp.is_file():
            try:
                total_bytes += fp.stat().st_size
                if fp.suffix.lower() != ".json":
                    count += 1
            except OSError:
                pass
    return {"bytes": total_bytes, "count": count, "ttl_days": PACKAGING_AI_CACHE_TTL_DAYS, "max_mb": max_mb}


def get_vibecode_cache_dir(cfg: dict[str, Any]) -> Path:
    d = get_data_dir(cfg) / "cache" / "vibecode"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _prune_dir_by_ttl_and_size(
    target_dir: Path,
    *,
    max_age_days: int = PACKAGING_AI_CACHE_TTL_DAYS,
    max_bytes: int = PACKAGING_AI_CACHE_MAX_MB * 1024 * 1024,
    force_all: bool = False,
) -> tuple[int, int]:
    if not target_dir.is_dir():
        return 0, 0
    now = time.time()
    cutoff = max(1, int(max_age_days)) * 86400
    removed = 0
    freed = 0
    surviving: list[tuple[Path, float, int]] = []
    for fp in list(target_dir.iterdir()):
        if not fp.is_file():
            continue
        try:
            st = fp.stat()
            if force_all or (now - st.st_mtime) > cutoff:
                freed += st.st_size
                fp.unlink(missing_ok=True)
                removed += 1
            else:
                surviving.append((fp, st.st_mtime, st.st_size))
        except OSError:
            pass
    if not force_all and max_bytes > 0:
        total_b = sum(item[2] for item in surviving)
        if total_b > max_bytes:
            surviving.sort(key=lambda item: item[1])
            for fp, _, sz in surviving:
                if total_b <= max_bytes:
                    break
                try:
                    fp.unlink(missing_ok=True)
                    total_b -= sz
                    freed += sz
                    removed += 1
                except OSError:
                    pass
    return removed, freed


def cleanup_packaging_ai_cache(
    cfg: dict[str, Any],
    max_age_days: int = PACKAGING_AI_CACHE_TTL_DAYS,
    force_all: bool = False,
) -> dict[str, Any]:
    cache_dir = get_packaging_ai_cache_dir(cfg)
    max_mb = int(((cfg.get("packaging_plugin") or {}).get("max_cache_mb")) or PACKAGING_AI_CACHE_MAX_MB)
    removed, freed = _prune_dir_by_ttl_and_size(
        cache_dir,
        max_age_days=max_age_days,
        max_bytes=max(32, max_mb) * 1024 * 1024,
        force_all=force_all,
    )
    return {"removed_files": removed, "freed_bytes": freed, "stats": get_packaging_ai_cache_stats(cfg)}


def _sticker_cache_dir(cfg: dict[str, Any]) -> Path:
    d = (get_cache_dirs(cfg)["root"] / "stickers").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _sticker_seq_cache_dir(cfg: dict[str, Any]) -> Path:
    d = (get_cache_dirs(cfg)["root"] / "sticker_seqs").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _ai_chats_cache_dir(cfg: dict[str, Any]) -> Path:
    d = get_cache_dirs(cfg)["ai_chats"].resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def _subtitle_baselines_cache_dir(cfg: dict[str, Any]) -> Path:
    d = get_cache_dirs(cfg)["subtitle_baselines"].resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_all_cache_stats(cfg: dict[str, Any]) -> dict[str, Any]:
    cdirs = get_cache_dirs(cfg)
    ai_stats = get_packaging_ai_cache_stats(cfg)
    vc_dir = get_vibecode_cache_dir(cfg)
    buckets: dict[str, dict[str, Any]] = {
        "packaging_ai_audio": {"bytes": ai_stats["bytes"], "count": ai_stats["count"], "label": "AI 配乐缓存"},
    }
    for key, d, lbl in (
        ("vibecode", vc_dir, "VibeCode 代码动画缓存"),
        ("ai_chats", _ai_chats_cache_dir(cfg), "AI 工作台对话缓存"),
        ("subtitle_baselines", _subtitle_baselines_cache_dir(cfg), "字幕复盘基准缓存"),
        ("stickers", _sticker_cache_dir(cfg), "贴图缓存（在线下载 / AI 生成）"),
        ("sticker_seqs", _sticker_seq_cache_dir(cfg), "贴图 PNG 序列缓存"),
        ("ai_drafts", cdirs["ai_drafts"], "AI 配乐临时草稿与碎片"),
        ("online_previews", cdirs["online_previews"], "在线音频试听缓存"),
        ("packaging_tmp", cdirs["packaging_tmp"], "打包临时碎片"),
        ("renders", cdirs["renders"], "临时渲染与回批缓存"),
        ("tmp", cdirs["tmp"], "通用临时文件"),
        ("scratch", cdirs["scratch"], "波形与字幕中间缓存"),
    ):
        tb = 0
        cnt = 0
        if d.is_dir():
            for fp in d.iterdir():
                if fp.is_file():
                    try:
                        tb += fp.stat().st_size
                        cnt += 1
                    except OSError:
                        pass
        buckets[key] = {"bytes": tb, "count": cnt, "label": lbl}
    total_bytes = sum(b["bytes"] for b in buckets.values())
    total_count = sum(b["count"] for b in buckets.values())
    max_mb = int(((cfg.get("packaging_plugin") or {}).get("max_cache_mb")) or PACKAGING_AI_CACHE_MAX_MB)
    return {
        "total_bytes": total_bytes,
        "total_count": total_count,
        "ttl_days": PACKAGING_AI_CACHE_TTL_DAYS,
        "max_mb": max_mb,
        "buckets": buckets,
    }


_INFLIGHT_LOCK = threading.Lock()


def _inflight_manifest_path(cfg: dict[str, Any]) -> Path:
    d = get_cache_dirs(cfg)["tmp"]
    d.mkdir(parents=True, exist_ok=True)
    return d / "inflight_jobs.json"


def _load_inflight_map(manifest_path: Path) -> dict[str, list[str]]:
    if not manifest_path.is_file():
        return {}
    try:
        data = json.loads(manifest_path.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            return {
                str(k): [str(p) for p in v if isinstance(p, str)]
                for k, v in data.items()
                if isinstance(v, list)
            }
    except Exception:
        pass
    return {}


def _save_inflight_map(manifest_path: Path, mapping: dict[str, list[str]]) -> None:
    tmp = manifest_path.with_name(f".{manifest_path.name}.{uuid.uuid4().hex[:6]}.tmp")
    try:
        tmp.write_text(json.dumps(mapping, ensure_ascii=False), encoding="utf-8")
        tmp.replace(manifest_path)
    except OSError:
        tmp.unlink(missing_ok=True)


def register_inflight_artifact(cfg: dict[str, Any], job_id: str, path: str | Path) -> None:
    """Record a transient task artifact so startup/shutdown cleanup can reap it if the app crashes."""
    jid = str(job_id or "").strip()
    p_str = str(path or "").strip()
    if not jid or not p_str:
        return
    with _INFLIGHT_LOCK:
        mp = _inflight_manifest_path(cfg)
        mapping = _load_inflight_map(mp)
        items = mapping.setdefault(jid, [])
        if p_str not in items:
            items.append(p_str)
            _save_inflight_map(mp, mapping)


def unregister_inflight_job(cfg: dict[str, Any], job_id: str) -> None:
    """Remove a completed or cleanly cancelled job from the in-flight artifact manifest."""
    jid = str(job_id or "").strip()
    if not jid:
        return
    with _INFLIGHT_LOCK:
        mp = _inflight_manifest_path(cfg)
        mapping = _load_inflight_map(mp)
        if jid in mapping:
            mapping.pop(jid, None)
            _save_inflight_map(mp, mapping)


def cleanup_orphaned_job_artifacts(cfg: dict[str, Any]) -> dict[str, Any]:
    """
    Reap transient intermediate files left behind by interrupted, force-quit, or crashed tasks
    while strictly preserving reusable waveform caches (<sha1>_16k.wav / .p100.b64) and user media.
    """
    cdirs = get_cache_dirs(cfg)
    cache_root_real = os.path.realpath(str(cdirs["root"]))
    removed = 0
    freed = 0

    def _safe_delete_entry(target: Path, allow_outside_cache_if_marked: bool = False) -> None:
        nonlocal removed, freed
        if not target.exists() and not target.is_symlink():
            return
        name = target.name
        try:
            real_p = os.path.realpath(str(target))
        except OSError:
            return
        in_cache = real_p == cache_root_real or real_p.startswith(cache_root_real + os.sep)
        marked_tmp = (".paoying_tmp." in name) or name.endswith(".part") or name.endswith(".tmp")
        if not in_cache and not (allow_outside_cache_if_marked and marked_tmp):
            return
        try:
            if target.is_dir() and not target.is_symlink():
                for sub in target.rglob("*"):
                    if sub.is_file():
                        try:
                            freed += sub.stat().st_size
                        except OSError:
                            pass
                shutil.rmtree(target, ignore_errors=True)
                removed += 1
            else:
                try:
                    freed += target.stat().st_size if not target.is_symlink() else 0
                except OSError:
                    pass
                target.unlink(missing_ok=True)
                removed += 1
        except OSError:
            pass

    # 1. Reap manifest-tracked artifacts from crashed/interrupted jobs
    with _INFLIGHT_LOCK:
        mp = _inflight_manifest_path(cfg)
        mapping = _load_inflight_map(mp)
        for paths in mapping.values():
            for raw_p in paths:
                _safe_delete_entry(Path(raw_p), allow_outside_cache_if_marked=True)
        if mapping:
            _save_inflight_map(mp, {})

    # 2. Sweep scratch/ for orphaned Whisper chunk slices & render/still intermediates (keep *_16k.wav & .p100.b64)
    scratch_dir = cdirs.get("scratch")
    if isinstance(scratch_dir, Path) and scratch_dir.is_dir():
        frag_file_re = re.compile(r"(?:_c\d+\.wav|_fix\d+\.wav|^render_.*\.(?:ass|tmp|part)|^still_.*\.(?:ass|tmp|part)|\.paoying_tmp\.|\.tmp$|\.part$)", re.IGNORECASE)
        frag_dir_re = re.compile(r"^(?:render|still)_.*_ov_\d+$", re.IGNORECASE)
        for entry in list(scratch_dir.iterdir()):
            if entry.is_dir() and frag_dir_re.match(entry.name):
                _safe_delete_entry(entry)
            elif entry.is_file() and frag_file_re.search(entry.name):
                _safe_delete_entry(entry)

    # 3. Sweep renders/ and tmp/ for partial/temp files or 0-byte mp4
    for dkey in ("renders", "tmp"):
        d = cdirs.get(dkey)
        if not isinstance(d, Path) or not d.is_dir():
            continue
        for entry in list(d.iterdir()):
            if entry.name == "inflight_jobs.json":
                continue
            if not entry.is_file():
                continue
            if ".paoying_tmp." in entry.name or entry.name.endswith(".tmp") or entry.name.endswith(".part"):
                _safe_delete_entry(entry)
            elif entry.suffix.lower() == ".mp4":
                try:
                    if entry.stat().st_size == 0:
                        _safe_delete_entry(entry)
                except OSError:
                    pass

    # 4. Sweep packaging_projects/ for atomic-write .*.tmp leftovers
    proj_dir = cdirs["root"] / "packaging_projects"
    if proj_dir.is_dir():
        for entry in list(proj_dir.glob(".*.tmp")):
            if entry.is_file():
                _safe_delete_entry(entry)

    # 5. Sweep packaging_ai_audio/ for corrupted/empty error fragments & orphaned sidecar JSONs
    ai_audio_dir = cdirs["root"] / "packaging_ai_audio"
    audio_exts = {".mp3", ".wav", ".m4a", ".ogg", ".flac", ".aac", ".opus"}
    if ai_audio_dir.is_dir():
        for entry in list(ai_audio_dir.iterdir()):
            if not entry.is_file():
                continue
            ext = entry.suffix.lower()
            if ext in audio_exts:
                try:
                    if entry.stat().st_size < 512:
                        sidecar = entry.with_suffix(".json")
                        _safe_delete_entry(entry)
                        if sidecar.is_file():
                            _safe_delete_entry(sidecar)
                except OSError:
                    pass
            elif ext == ".json":
                try:
                    obj = json.loads(entry.read_text(encoding="utf-8"))
                    fn = str((obj or {}).get("filename") or "").strip() if isinstance(obj, dict) else ""
                    if not fn or not (ai_audio_dir / Path(fn).name).is_file():
                        _safe_delete_entry(entry)
                except Exception:
                    _safe_delete_entry(entry)

    # 6. Sweep stale/empty temp drafts inside managed buckets and migrate/reap legacy /tmp/mediavault_* dirs
    now_ts = time.time()
    for dkey in ("ai_drafts", "online_previews", "packaging_tmp"):
        d = cdirs.get(dkey)
        if not isinstance(d, Path) or not d.is_dir():
            continue
        for entry in list(d.iterdir()):
            if not entry.is_file():
                continue
            try:
                st = entry.stat()
                if st.st_size == 0 or (now_ts - st.st_mtime) > 300:
                    _safe_delete_entry(entry)
            except OSError:
                pass
    tmp_root_real = os.path.realpath(tempfile.gettempdir())
    for legacy_dir in LEGACY_TEMP_CACHE_DIRS:
        try:
            if not legacy_dir.is_dir():
                continue
            leg_real = os.path.realpath(str(legacy_dir))
            if not (leg_real.startswith(tmp_root_real + os.sep) and legacy_dir.name.startswith("mediavault_")):
                continue
            for entry in list(legacy_dir.iterdir()):
                if entry.is_file():
                    try:
                        freed += entry.stat().st_size
                    except OSError:
                        pass
                    entry.unlink(missing_ok=True)
                    removed += 1
        except OSError:
            pass

    return {"removed_files": removed, "freed_bytes": freed}


def cleanup_all_caches(cfg: dict[str, Any], force_all: bool = False, bucket: str = "all") -> dict[str, Any]:
    cdirs = get_cache_dirs(cfg)
    max_mb = int(((cfg.get("packaging_plugin") or {}).get("max_cache_mb")) or PACKAGING_AI_CACHE_MAX_MB)
    max_b = max(32, max_mb) * 1024 * 1024
    bucket_map: dict[str, Path] = {
        "packaging_ai_audio": get_packaging_ai_cache_dir(cfg),
        "vibecode": get_vibecode_cache_dir(cfg),
        "ai_chats": _ai_chats_cache_dir(cfg),
        "subtitle_baselines": _subtitle_baselines_cache_dir(cfg),
        "stickers": _sticker_cache_dir(cfg),
        "sticker_seqs": _sticker_seq_cache_dir(cfg),
        "ai_drafts": cdirs["ai_drafts"],
        "online_previews": cdirs["online_previews"],
        "packaging_tmp": cdirs["packaging_tmp"],
        "renders": cdirs["renders"],
        "tmp": cdirs["tmp"],
        "scratch": cdirs["scratch"],
    }
    target_dirs = [bucket_map[bucket]] if (bucket and bucket != "all" and bucket in bucket_map) else list(bucket_map.values())
    total_removed = 0
    total_freed = 0
    if not bucket or bucket in ("all", "scratch", "tmp", "renders"):
        orph = cleanup_orphaned_job_artifacts(cfg)
        total_removed += int(orph.get("removed_files") or 0)
        total_freed += int(orph.get("freed_bytes") or 0)
    for d in target_dirs:
        rm, fr = _prune_dir_by_ttl_and_size(d, max_age_days=PACKAGING_AI_CACHE_TTL_DAYS, max_bytes=max_b, force_all=force_all)
        total_removed += rm
        total_freed += fr
    return {"removed_files": total_removed, "freed_bytes": total_freed, "stats": get_all_cache_stats(cfg)}


def list_ai_chat_sessions(cfg: dict[str, Any], limit: int = 50) -> list[dict[str, Any]]:
    d = _ai_chats_cache_dir(cfg)
    items: list[dict[str, Any]] = []
    for fp in d.glob("chat_*.json"):
        if not fp.is_file():
            continue
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("id"):
                msgs = obj.get("messages") if isinstance(obj.get("messages"), list) else []
                items.append({
                    "id": str(obj["id"]),
                    "title": str(obj.get("title") or "新对话"),
                    "created_at": str(obj.get("created_at") or ""),
                    "updated_at": str(obj.get("updated_at") or obj.get("created_at") or ""),
                    "message_count": len(msgs),
                    "messages": msgs,
                })
        except Exception:
            continue
    items.sort(key=lambda x: str(x.get("updated_at") or ""), reverse=True)
    return items[:max(1, limit)]


def save_ai_chat_session(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    d = _ai_chats_cache_dir(cfg)
    raw_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(payload.get("id") or ""))
    cid = raw_id or f"chat_{uuid.uuid4().hex[:10]}"
    msgs = payload.get("messages") if isinstance(payload.get("messages"), list) else []
    clean_msgs = []
    first_user = ""
    for m in msgs[-60:]:
        if not isinstance(m, dict):
            continue
        role = str(m.get("role") or "assistant")
        txt = str(m.get("text") or "")
        if role == "user" and not first_user and txt.strip():
            first_user = txt.strip()
        clean_msgs.append({
            "id": str(m.get("id") or f"m_{uuid.uuid4().hex[:8]}"),
            "role": role,
            "text": txt,
            "cards": m.get("cards") if isinstance(m.get("cards"), list) else [],
            "jump_points": m.get("jump_points") if isinstance(m.get("jump_points"), list) else [],
            "executed": m.get("executed") if isinstance(m.get("executed"), list) else [],
        })
    title = str(payload.get("title") or "").strip() or (first_user[:18] if first_user else "新对话")
    now_iso = datetime.now(timezone.utc).isoformat()
    created_at = str(payload.get("created_at") or now_iso)
    fp = d / f"chat_{cid}.json"
    if fp.is_file() and not payload.get("created_at"):
        try:
            prev = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(prev, dict) and prev.get("created_at"):
                created_at = str(prev["created_at"])
        except Exception:
            pass
    doc = {
        "id": cid,
        "title": title,
        "created_at": created_at,
        "updated_at": now_iso,
        "message_count": len(clean_msgs),
        "messages": clean_msgs,
    }
    fp.write_text(json.dumps(doc, ensure_ascii=False), encoding="utf-8")
    max_mb = int(((cfg.get("packaging_plugin") or {}).get("max_cache_mb")) or PACKAGING_AI_CACHE_MAX_MB)
    _prune_dir_by_ttl_and_size(d, max_age_days=PACKAGING_AI_CACHE_TTL_DAYS, max_bytes=max(32, max_mb) * 1024 * 1024, force_all=False)
    return doc


def delete_ai_chat_session(cfg: dict[str, Any], chat_id: str) -> bool:
    d = _ai_chats_cache_dir(cfg)
    raw_id = re.sub(r"[^a-zA-Z0-9_-]", "", str(chat_id or ""))
    if not raw_id:
        return False
    fp = d / f"chat_{raw_id}.json"
    if fp.is_file():
        fp.unlink(missing_ok=True)
        return True
    return False


def stage_draft_to_packaging_cache(cfg: dict[str, Any], draft_id: str) -> dict[str, Any]:
    """Copy a previewed Lyria AI draft into the 30-day packaging_ai_audio cache WITHOUT polluting the master vault."""
    meta, src_audio = load_ai_draft(draft_id, cfg=cfg)
    if (not src_audio.is_file()) or src_audio.stat().st_size < 1024:
        try:
            delete_ai_draft(draft_id)
        except Exception:
            pass
        raise RuntimeError("AI 配乐草稿文件缺失或为空，已自动清理")

    cache_dir = get_packaging_ai_cache_dir(cfg)
    ext = src_audio.suffix.lower() or ".mp3"
    dest_name = f"ai_{draft_id}{ext}"
    dest_audio = cache_dir / dest_name
    sidecar_path = cache_dir / f"ai_{draft_id}.json"

    try:
        shutil.copy2(str(src_audio), str(dest_audio))
        dur_val = float(meta.get("duration") or 0.0)
        peaks_val = meta.get("waveform_peaks") if isinstance(meta.get("waveform_peaks"), list) else []
        if dur_val <= 0.2 or not peaks_val:
            reprobe = probe_audio_metadata_and_peaks(dest_audio, bins=96)
            if dur_val <= 0.2:
                dur_val = float(reprobe.get("duration") or 0.0)
            if not peaks_val:
                peaks_val = reprobe.get("waveform_peaks") or []
        if (not dest_audio.is_file()) or dest_audio.stat().st_size < 1024 or dur_val <= 0.2:
            raise RuntimeError("AI 配乐音频暂存校验失败或内容为空，已自动清理")
        sidecar = {
            "cache_id": draft_id,
            "filename": dest_name,
            "title_cn": str(meta.get("title_cn") or "AI定制配乐"),
            "category": str(meta.get("category") or "舒缓治愈"),
            "duration": dur_val,
            "waveform_peaks": peaks_val,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        sidecar_path.write_text(json.dumps(sidecar, ensure_ascii=False), encoding="utf-8")
    except Exception:
        dest_audio.unlink(missing_ok=True)
        sidecar_path.unlink(missing_ok=True)
        try:
            delete_ai_draft(draft_id)
        except Exception:
            pass
        raise

    try:
        delete_ai_draft(draft_id)
    except Exception:
        pass
    cleanup_packaging_ai_cache(cfg, max_age_days=PACKAGING_AI_CACHE_TTL_DAYS, force_all=False)

    return {
        "id": 0,
        "cache_id": draft_id,
        "filename": dest_name,
        "major_type": "music",
        "title_cn": sidecar["title_cn"],
        "category": sidecar["category"],
        "duration": sidecar["duration"],
        "waveform_peaks": sidecar["waveform_peaks"],
        "stream_url": f"/api/packaging/cache-audio/{dest_name}",
        "mac_path": resolve_packaging_cache_mac_path(cfg, dest_name),
        "relative_path": "",
        "mount_id": "",
        "source_mode": "packaging_ai_cache",
    }


# ======================================================================
# Dual-Scheme FCPXML 1.11 Generator (Scheme B & Scheme A Project Clone)
# ======================================================================


def _build_adjust_volume_elem(gain_db: float, keyframes: list[dict[str, float]], clip_start_in_asset: float, fps: float) -> ET.Element:
    adj = ET.Element("adjust-volume", {"amount": f"{round(float(gain_db), 1)}dB"})
    if keyframes and len(keyframes) >= 2:
        param = ET.SubElement(adj, "param", {"name": "amount"})
        kfa = ET.SubElement(param, "keyframeAnimation")
        for kf in keyframes:
            t_rel = max(0.0, float(kf.get("time_sec") or 0.0))
            db_val = round(max(-60.0, min(6.0, float(kf.get("db") if kf.get("db") is not None else gain_db))), 1)
            ET.SubElement(
                kfa,
                "keyframe",
                {
                    "time": sec_to_fcp_rational(clip_start_in_asset + t_rel, fps),
                    "value": f"{db_val}dB",
                },
            )
    return adj


def _normalize_export_clips(cfg: dict[str, Any], payload: dict[str, Any]) -> list[dict[str, Any]]:
    raw_clips = payload.get("clips") if isinstance(payload.get("clips"), list) else []
    master_bgm_db = float(payload.get("master_bgm_db") or 0.0)
    master_sfx_db = float(payload.get("master_sfx_db") or 0.0)
    bgm_muted = bool(payload.get("bgm_muted", False))
    sfx_muted = bool(payload.get("sfx_muted", False))

    max_bgm_lanes = 1
    for c in raw_clips:
        if isinstance(c, dict) and str(c.get("track") or "").lower() != "sfx":
            max_bgm_lanes = max(max_bgm_lanes, max(0, int(c.get("lane") or 0)) + 1)

    out: list[dict[str, Any]] = []

    for idx, c in enumerate(raw_clips):
        if not isinstance(c, dict):
            continue
        track = str(c.get("track") or "bgm").lower()
        if track not in ("bgm", "sfx", "dialogue"):
            track = "bgm"
        if (track == "bgm" and bgm_muted) or (track == "sfx" and sfx_muted):
            continue
        lane_idx = max(0, int(c.get("lane") or 0))
        fcp_lane = str(-(max_bgm_lanes + lane_idx + 1)) if track == "sfx" else str(-(lane_idx + 1))
        role_map = {
            "sfx": "effects.effects-1",
            "dialogue": "dialogue.dialogue-1",
            "bgm": "music.music-1",
        }
        channels = max(1, min(2, int(c.get("channels") or 2)))

        mac_path = str(c.get("mac_path") or "").strip()
        if not mac_path:
            mac_path = resolve_audio_mac_path(cfg, c)
        if not mac_path:
            continue

        start_sec = max(0.0, float(c.get("start_sec") or 0.0))
        trim_start = max(0.0, float(c.get("trim_start_sec") or 0.0))
        asset_dur = max(0.5, float(c.get("asset_duration") or c.get("duration_sec") or 10.0))
        dur_sec = max(0.2, min(float(c.get("duration_sec") or asset_dur), asset_dur - trim_start))
        offset_db = master_sfx_db if track == "sfx" else master_bgm_db
        base_gain = float(c.get("gain_db") if c.get("gain_db") is not None else (-6.0 if track == "sfx" else -9.0))
        final_gain = round(max(-60.0, min(6.0, base_gain + offset_db)), 1)

        raw_kfs = c.get("keyframes") if isinstance(c.get("keyframes"), list) else []
        adj_kfs: list[dict[str, float]] = []
        for kf in raw_kfs:
            if not isinstance(kf, dict):
                continue
            t_val = max(0.0, min(dur_sec, float(kf.get("time_sec") or 0.0)))
            db_val = round(max(-60.0, min(6.0, float(kf.get("db") if kf.get("db") is not None else base_gain) + offset_db)), 1)
            adj_kfs.append({"time_sec": t_val, "db": db_val})

        fade_in = max(0.0, min(dur_sec * 0.48, float(c.get("fade_in") or 0.0)))
        fade_out = max(0.0, min(dur_sec * 0.48, float(c.get("fade_out") or 0.0)))
        if fade_in >= 0.05 or fade_out >= 0.05:
            if not adj_kfs:
                adj_kfs = [
                    {"time_sec": 0.0, "db": final_gain},
                    {"time_sec": dur_sec, "db": final_gain},
                ]
            adj_kfs.sort(key=lambda x: x["time_sec"])
            if fade_in >= 0.05:
                fi_target = adj_kfs[0]["db"] if adj_kfs[0]["db"] > -40.0 else final_gain
                adj_kfs = [k for k in adj_kfs if k["time_sec"] > fade_in + 0.02]
                adj_kfs.insert(0, {"time_sec": round(fade_in, 3), "db": fi_target})
                adj_kfs.insert(0, {"time_sec": 0.0, "db": -48.0})
            if fade_out >= 0.05:
                fo_start = round(max(0.0, dur_sec - fade_out), 3)
                fo_target = adj_kfs[-1]["db"] if adj_kfs and adj_kfs[-1]["db"] > -40.0 else final_gain
                adj_kfs = [k for k in adj_kfs if k["time_sec"] < fo_start - 0.02]
                adj_kfs.append({"time_sec": fo_start, "db": fo_target})
                adj_kfs.append({"time_sec": round(dur_sec, 3), "db": -48.0})
            adj_kfs.sort(key=lambda x: x["time_sec"])

        out.append({
            "idx": idx,
            "track": track,
            "lane": fcp_lane,
            "role": role_map[track],
            "channels": channels,
            "title_cn": str(c.get("title_cn") or f"音频片段_{idx + 1}"),
            "mac_path": mac_path,
            "file_uri": "file://" + quote(mac_path, safe="/:"),
            "start_sec": start_sec,
            "trim_start_sec": trim_start,
            "duration_sec": dur_sec,
            "asset_duration": asset_dur,
            "gain_db": final_gain,
            "keyframes": adj_kfs,
        })
    return out


def _normalize_export_subtitles(payload: dict[str, Any], fps: float = 30.0) -> list[dict[str, Any]]:
    if not bool(payload.get("include_subtitles", True)):
        return []
    raw_subs = payload.get("subtitles") if isinstance(payload.get("subtitles"), list) else []
    eff_fps = max(1.0, float(fps or payload.get("fps") or 30.0))
    grouped: dict[int, list[dict[str, Any]]] = {}
    for idx, s in enumerate(raw_subs):
        if not isinstance(s, dict):
            continue
        txt = str(s.get("text") or "").strip()
        if not txt:
            continue
        lane = max(0, int(s.get("lane") or 0))
        st_f = max(0, int(round(max(0.0, float(s.get("start") or 0.0)) * eff_fps)))
        ed_f = max(st_f + 1, int(round(max(float(s.get("end") or 0.0), (st_f + 1) / eff_fps) * eff_fps)))
        grouped.setdefault(lane, []).append({
            "idx": idx + 1,
            "lane": lane,
            "mode": str(s.get("mode") or ""),
            "st_f": st_f,
            "ed_f": ed_f,
            "text": txt,
        })

    out: list[dict[str, Any]] = []
    running_idx = 1
    for lane in sorted(grouped.keys()):
        items = sorted(grouped[lane], key=lambda x: (x["st_f"], x["ed_f"]))
        for i, cur in enumerate(items):
            st_f = cur["st_f"]
            ed_f = cur["ed_f"]
            if i + 1 < len(items):
                nxt_st_f = items[i + 1]["st_f"]
                if ed_f > nxt_st_f:
                    ed_f = nxt_st_f
            if ed_f <= st_f:
                continue
            st_sec = round(st_f / eff_fps, 4)
            ed_sec = round(ed_f / eff_fps, 4)
            out.append({
                "idx": running_idx,
                "lane": lane,
                "mode": cur["mode"],
                "start": st_sec,
                "end": ed_sec,
                "duration": round((ed_f - st_f) / eff_fps, 4),
                "text": cur["text"],
            })
            running_idx += 1
    return out


def _detect_caption_bcp47_lang(cues: list[dict[str, Any]], track_name: str = "") -> str:
    modes = " ".join(str(c.get("mode") or "") for c in cues).lower()
    if "translated:en" in modes or "en" == track_name.strip().lower() or "英文" in track_name or "english" in track_name.lower():
        return "en"
    if "translated:ja" in modes or "日" in track_name:
        return "ja"
    if "translated:ko" in modes or "韩" in track_name:
        return "ko"
    if "zh-hant" in modes or "繁" in track_name:
        return "zh-Hant"
    return "zh-Hans"


def _build_fcp_srt_caption_elem(
    fcp_lane: str,
    role_str: str,
    offset_sec: float,
    dur_sec: float,
    text: str,
    fps: float,
    uid_key: str,
) -> ET.Element:
    """Build an Apple FCPXMLv1_11.dtd-valid native SRT <caption> element (zero PNG sequence rendering)."""
    cap_el = ET.Element(
        "caption",
        {
            "lane": fcp_lane,
            "offset": sec_to_fcp_rational(offset_sec, fps),
            "name": (text[:20] or "字幕"),
            "start": "3600s",
            "duration": sec_to_fcp_rational(dur_sec, fps),
            "enabled": "1",
            "role": role_str,
        },
    )
    txt_el = ET.SubElement(cap_el, "text")
    ts_id = f"ts_cap_{uid_key}"
    ET.SubElement(txt_el, "text-style", {"ref": ts_id}).text = text
    tsd = ET.SubElement(cap_el, "text-style-def", {"id": ts_id})
    ET.SubElement(tsd, "text-style", {"fontColor": "1 1 1 1"})
    return cap_el


def _build_subtitle_role_map(
    subtitles: list[dict[str, Any]],
    track_names: dict[str, Any] | None = None,
) -> tuple[dict[int, list[dict[str, Any]]], dict[int, tuple[str, str, str]]]:
    """
    Group normalized subtitles by lane and compute (fcp_lane_str, fcp_role_str, safe_track_label) per lane.
    """
    by_lane: dict[int, list[dict[str, Any]]] = {}
    for s in subtitles:
        by_lane.setdefault(int(s.get("lane") or 0), []).append(s)
    tn_map = track_names if isinstance(track_names, dict) else {}
    meta: dict[int, tuple[str, str, str]] = {}
    for seq_i, lane in enumerate(sorted(by_lane.keys())):
        cues = by_lane[lane]
        raw_name = str(tn_map.get(f"sub:{lane}") or f"字幕轨 {lane + 1}").strip()
        safe_name = sanitize_cn_title(raw_name, fallback=f"字幕轨{lane + 1}")
        lang = _detect_caption_bcp47_lang(cues, raw_name)
        role_prefix = "SRT" if seq_i == 0 else safe_name
        role_str = f"{role_prefix}?captionFormat=SRT.{lang}"
        fcp_lane = str(seq_i + 1)
        meta[lane] = (fcp_lane, role_str, safe_name)
    return by_lane, meta


def _ensure_basic_title_effect(resources: ET.Element) -> str:
    for child in resources:
        if child.tag == "effect" and "Basic Title" in str(child.attrib.get("name") or ""):
            return str(child.attrib.get("id"))
    rid = "r_paoying_basic_title"
    ET.SubElement(
        resources,
        "effect",
        {
            "id": rid,
            "name": "Basic Title",
            "uid": ".../Titles.localized/Bumper:Opener.localized/Basic Title.localized/Basic Title.moti",
        },
    )
    return rid


def _hex_to_fcp_rgba(color_str: str) -> str:
    c = (color_str or "#ffffff").strip()
    if c.startswith("#") and len(c) == 7:
        r = round(int(c[1:3], 16) / 255.0, 4)
        g = round(int(c[3:5], 16) / 255.0, 4)
        b = round(int(c[5:7], 16) / 255.0, 4)
        return f"{r} {g} {b} 1"
    return "1 1 1 1"


def _build_fcp_title_elem(
    title_effect_id: str,
    lane: str,
    offset_sec: float,
    dur_sec: float,
    text: str,
    style: dict[str, Any],
    fps: float,
    idx: int,
) -> ET.Element:
    font_name = str(style.get("fontFamily") or "PingFang SC").split(",")[0].strip().strip("'\"") or "PingFang SC"
    font_size = str(int(round(float(style.get("fontSize") or 52))))
    font_color = _hex_to_fcp_rgba(str(style.get("color") or "#ffffff"))
    stroke_on = bool(style.get("strokeEnabled", True))
    stroke_color = _hex_to_fcp_rgba(str(style.get("strokeColor") or "#000000"))
    stroke_w = str(int(round(float(style.get("strokeWidth") or 4)))) if stroke_on else "0"
    bottom_pct = float(style.get("bottomPct") or 9.5)
    y_pos = round(-420.0 + (bottom_pct - 9.5) * 8.0, 1)

    t_el = ET.Element(
        "title",
        {
            "ref": title_effect_id,
            "lane": lane,
            "offset": sec_to_fcp_rational(offset_sec, fps),
            "name": text[:16],
            "start": "3600s",
            "duration": sec_to_fcp_rational(dur_sec, fps),
        },
    )
    ET.SubElement(
        t_el,
        "param",
        {"name": "Position", "key": "9999/999166631/999166633/1/100/101", "value": f"0 {y_pos}"},
    )
    txt_el = ET.SubElement(t_el, "text")
    ts_id = f"ts_paoying_{idx}"
    ET.SubElement(txt_el, "text-style", {"ref": ts_id}).text = text
    tsd = ET.SubElement(t_el, "text-style-def", {"id": ts_id})
    ET.SubElement(
        tsd,
        "text-style",
        {
            "font": font_name,
            "fontSize": font_size,
            "fontColor": font_color,
            "strokeColor": stroke_color,
            "strokeWidth": stroke_w,
            "alignment": "center",
        },
    )
    return t_el


def _inject_into_original_fcpxml(
    original_xml: str,
    clips: list[dict[str, Any]],
    fps: float,
    project_suffix: str = " - 泡影智能包装版",
    subtitles: list[dict[str, Any]] | None = None,
    subtitle_style: dict[str, Any] | None = None,
    track_names: dict[str, Any] | None = None,
) -> str:
    root = ET.fromstring(original_xml)
    resources = root.find("resources")
    if resources is None:
        resources = ET.Element("resources")
        root.insert(0, resources)

    # Find max existing resource rN id
    max_rid = 10
    for child in resources:
        rid = str(child.attrib.get("id") or "")
        m = re.fullmatch(r"r(\d+)", rid)
        if m:
            max_rid = max(max_rid, int(m.group(1)))

    # Register unique audio assets
    uri_to_rid: dict[str, str] = {}
    for c in clips:
        uri = c["file_uri"]
        if uri in uri_to_rid:
            continue
        max_rid += 1
        rid = f"r{max_rid}"
        uri_to_rid[uri] = rid
        asset_el = ET.SubElement(
            resources,
            "asset",
            {
                "id": rid,
                "name": c["title_cn"],
                "start": "0s",
                "duration": sec_to_fcp_rational(c["asset_duration"], fps),
                "hasVideo": "0",
                "hasAudio": "1",
                "audioSources": "1",
                "audioChannels": str(c.get("channels") or 2),
                "audioRate": "48000",
            },
        )
        ET.SubElement(asset_el, "media-rep", {"kind": "original-media", "src": uri})

    # Native FCPXML 1.11 SRT <caption> elements (never Basic Title or PNG sequences)
    _ = subtitle_style

    # Find <project> -> <sequence> -> <spine>
    project_el = root.find(".//project")
    if project_el is None:
        raise ValueError("上传的 FCPXML 中未找到 <project> 时间线工程节点，请确认是从 Final Cut Pro 导出的项目 XML")
    orig_name = str(project_el.attrib.get("name") or "未命名工程")
    if not orig_name.endswith(project_suffix.strip()):
        project_el.attrib["name"] = f"{orig_name}{project_suffix}"
    project_el.attrib.pop("uid", None)

    seq_el = project_el.find("sequence")
    spine_el = seq_el.find("spine") if seq_el is not None else None
    if spine_el is None:
        raise ValueError("FCPXML 工程内未找到主故事线 <spine>")

    # Map primary spine elements with timeline [start, end)
    anchors: list[dict[str, Any]] = []
    cursor = 0.0
    for elem in list(spine_el):
        if elem.tag == "transition":
            continue
        e_dur = parse_fcp_rational_sec(elem.attrib.get("duration"))
        if "offset" in elem.attrib:
            e_off = parse_fcp_rational_sec(elem.attrib.get("offset"))
        else:
            e_off = cursor
        e_local_start = parse_fcp_rational_sec(elem.attrib.get("start"))
        anchors.append({
            "elem": elem,
            "tl_start": e_off,
            "tl_end": e_off + max(0.05, e_dur),
            "local_start": e_local_start,
        })
        cursor = max(cursor, e_off + e_dur)

    if not anchors:
        raise ValueError("FCPXML 主故事线 <spine> 为空，无法挂载包装轨")

    def _insert_connected_clip(t_start: float, child_el: ET.Element) -> None:
        chosen = next((a for a in anchors if a["tl_start"] <= t_start < a["tl_end"]), None)
        if chosen is None:
            chosen = anchors[-1] if t_start >= anchors[-1]["tl_end"] else anchors[0]
        anchor_el = chosen["elem"]
        insert_idx = len(anchor_el)
        for ci, child in enumerate(list(anchor_el)):
            if child.tag in _FCP_ANCHOR_FOLLOWING_TAGS:
                insert_idx = ci
                break
        anchor_el.insert(insert_idx, child_el)

    for c in clips:
        t_start = c["start_sec"]
        chosen = next((a for a in anchors if a["tl_start"] <= t_start < a["tl_end"]), None)
        if chosen is None:
            chosen = anchors[-1] if t_start >= anchors[-1]["tl_end"] else anchors[0]
        delta_in_anchor = max(0.0, t_start - chosen["tl_start"])
        conn_offset = chosen["local_start"] + delta_in_anchor
        rid = uri_to_rid[c["file_uri"]]
        ac = ET.Element(
            "asset-clip",
            {
                "ref": rid,
                "lane": c["lane"],
                "offset": sec_to_fcp_rational(conn_offset, fps),
                "name": c["title_cn"],
                "start": sec_to_fcp_rational(c["trim_start_sec"], fps),
                "duration": sec_to_fcp_rational(c["duration_sec"], fps),
                "audioRole": c["role"],
                "enabled": "1",
            },
        )
        ac.append(_build_adjust_volume_elem(c["gain_db"], c["keyframes"], c["trim_start_sec"], fps))
        src_ch = "1" if int(c.get("channels") or 2) == 1 else "1, 2"
        ET.SubElement(ac, "audio-channel-source", {"srcCh": src_ch, "role": c["role"]})
        _insert_connected_clip(t_start, ac)

    sub_by_lane, sub_meta = _build_subtitle_role_map(subtitles or [], track_names)
    for lane in sorted(sub_by_lane.keys()):
        fcp_lane, role_str, _ = sub_meta[lane]
        for s in sub_by_lane[lane]:
            t_start = s["start"]
            chosen = next((a for a in anchors if a["tl_start"] <= t_start < a["tl_end"]), None)
            if chosen is None:
                chosen = anchors[-1] if t_start >= anchors[-1]["tl_end"] else anchors[0]
            delta_in_anchor = max(0.0, t_start - chosen["tl_start"])
            conn_offset = chosen["local_start"] + delta_in_anchor
            cap_el = _build_fcp_srt_caption_elem(
                fcp_lane,
                role_str,
                conn_offset,
                s["duration"],
                s["text"],
                fps,
                f"a_{lane}_{s['idx']}",
            )
            _insert_connected_clip(t_start, cap_el)

    xml_body = ET.tostring(root, encoding="unicode")
    ET.fromstring(xml_body)
    return f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n{xml_body}\n'


def _is_ephemeral_audio_clip(cfg: dict[str, Any], clip: dict[str, Any]) -> bool:
    source_mode = str(clip.get("source_mode") or "").strip().lower()
    if source_mode in ("packaging_ai_cache", "ai_draft", "ephemeral"):
        return True
    mac_path = str(clip.get("mac_path") or "").strip()
    if not mac_path:
        return False
    try:
        real_p = os.path.realpath(mac_path)
        cache_root = os.path.realpath(str(get_data_dir(cfg) / "cache"))
        tmp_root = os.path.realpath(tempfile.gettempdir())
        if real_p.startswith(cache_root + os.sep) or real_p.startswith(tmp_root + os.sep):
            return True
    except Exception:
        pass
    return False


def _resolve_fcp_archive_parent(cfg: dict[str, Any], payload: dict[str, Any]) -> Path:
    explicit_raw = str(
        payload.get("fcp_archive_base_dir")
        or ((cfg.get("packaging_plugin") or {}).get("fcp_library_dir"))
        or ""
    ).strip()
    if explicit_raw:
        cand = Path(explicit_raw).expanduser()
        if cand.suffix.lower() in (".fcpbundle", ".fcpxml", ".fcpxmld") or cand.is_file():
            cand = cand.parent
        elif cand.name.endswith(".fcpbundle"):
            cand = cand.parent
        if cand.exists() and cand.is_dir():
            return cand

    video_path = str(payload.get("video_path") or "").strip()
    if video_path:
        vp = Path(video_path).expanduser()
        try:
            data_root = os.path.realpath(str(get_data_dir(cfg)))
            if vp.exists() and not os.path.realpath(str(vp)).startswith(data_root + os.sep):
                return vp.parent
        except Exception:
            pass

    movies = Path.home() / "Movies"
    return movies if movies.is_dir() else Path.home()


def _archive_ephemeral_audio_for_fcp(
    cfg: dict[str, Any],
    clips: list[dict[str, Any]],
    payload: dict[str, Any],
    proj_name: str,
) -> tuple[list[dict[str, Any]], str, int]:
    """Copy AI-generated/cached audio files into a sibling archive folder next to the FCP library/video before FCPXML export."""
    ephemeral_indices = [i for i, c in enumerate(clips) if _is_ephemeral_audio_clip(cfg, c)]
    if not ephemeral_indices:
        return clips, "", 0

    parent_dir = _resolve_fcp_archive_parent(cfg, payload)
    safe_proj = sanitize_cn_title(proj_name, fallback="泡影工程")
    archive_dir = parent_dir / f"泡影AI音频归档_{safe_proj}"
    archive_dir.mkdir(parents=True, exist_ok=True)

    archived_count = 0
    copied_map: dict[str, Path] = {}
    out_clips = [dict(c) for c in clips]
    for idx in ephemeral_indices:
        c = out_clips[idx]
        src_str = str(c.get("mac_path") or "").strip()
        if not src_str:
            continue
        src = Path(src_str)
        if not src.is_file():
            continue
        if src_str in copied_map:
            dest = copied_map[src_str]
        else:
            ext = src.suffix or ".mp3"
            clean_title = sanitize_cn_title(str(c.get("title_cn") or src.stem), fallback="AI配乐")
            short_id = uuid.uuid4().hex[:6]
            dest = archive_dir / f"{clean_title}_{short_id}{ext}"
            shutil.copy2(str(src), str(dest))
            copied_map[src_str] = dest
            archived_count += 1
        dest_str = str(dest.resolve())
        c["mac_path"] = dest_str
        c["file_uri"] = "file://" + quote(dest_str, safe="/:")
        c["archived_for_fcp"] = True

    return out_clips, str(archive_dir), archived_count


def _archive_overlays_for_fcp(
    cfg: dict[str, Any],
    payload: dict[str, Any],
    bundle_dir: Path,
    fps: float,
) -> tuple[list[dict[str, Any]], list[str]]:
    """Render sticker/title/VibeCode overlays to PNG sequences (and alpha ProRes MOV if multi-frame) inside FCP archive dir."""
    import overlay_renderer

    entries: list[tuple[str, dict[str, Any]]] = []
    for raw in (payload.get("sticker_clips") or []):
        if isinstance(raw, dict):
            entries.append(("sticker", raw))
    for raw in (payload.get("title_clips") or []):
        if isinstance(raw, dict):
            entries.append(("title", raw))
    for raw in (payload.get("webcode_clips") or []):
        if isinstance(raw, dict):
            entries.append(("webcode", raw))
    if not entries:
        return [], []

    seq_root = bundle_dir / "包装序列"
    seq_root.mkdir(parents=True, exist_ok=True)
    rendered_items: list[dict[str, Any]] = []
    overlay_dirs: list[str] = []

    for idx, (kind, clip) in enumerate(entries, start=1):
        raw_name = str(clip.get("title") or clip.get("text") or kind)
        safe_name = sanitize_cn_title(raw_name, fallback=f"{kind}_{idx}")
        item_dir = seq_root / f"{idx:02d}_{safe_name}"
        try:
            ov = overlay_renderer.render_overlay_to_png_seq(cfg, clip, kind, item_dir, width=1920, height=1080, fps=fps)
        except Exception:
            continue
        overlay_dirs.append(str(item_dir))
        frames = ov.get("frames") or []
        if not frames:
            continue
        asset_path: Path
        is_still = len(frames) == 1
        if is_still:
            asset_path = item_dir / frames[0]
        else:
            mov_path = seq_root / f"{idx:02d}_{safe_name}.mov"
            try:
                asset_path = overlay_renderer.encode_png_seq_to_alpha_mov(item_dir, mov_path, fps=float(ov.get("fps") or fps))
            except Exception:
                asset_path = item_dir / frames[0]
                is_still = True
        asset_str = str(asset_path.resolve())
        rendered_items.append({
            **ov,
            "is_still": is_still,
            "asset_path": asset_str,
            "file_uri": "file://" + quote(asset_str, safe="/:"),
        })
    return rendered_items, overlay_dirs


def build_packaging_fcpxml(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Generate Scheme A (lossless cloned original Project) or Scheme B (audio + SRT + PNG-sequence FCPXML 1.11)."""
    fps = float(payload.get("fps") or 30.0)
    duration = max(1.0, float(payload.get("duration") or 30.0))
    proj_name = sanitize_cn_title(str(payload.get("project_name") or "泡影智能包装"), fallback="泡影智能包装")
    raw_clips = _normalize_export_clips(cfg, payload)
    raw_meta = payload.get("clips") if isinstance(payload.get("clips"), list) else []
    for c in raw_clips:
        src_meta = raw_meta[c["idx"]] if c["idx"] < len(raw_meta) and isinstance(raw_meta[c["idx"]], dict) else {}
        c["source_mode"] = src_meta.get("source_mode") or ""
    clips, archive_dir, archived_count = _archive_ephemeral_audio_for_fcp(cfg, raw_clips, payload, proj_name)
    subtitles = _normalize_export_subtitles(payload, fps=fps)
    subtitle_style = payload.get("subtitle_style") if isinstance(payload.get("subtitle_style"), dict) else {}
    track_names = payload.get("track_names") if isinstance(payload.get("track_names"), dict) else {}
    sub_by_lane, sub_meta = _build_subtitle_role_map(subtitles, track_names)
    has_overlays = any(bool(payload.get(k)) for k in ("sticker_clips", "title_clips", "webcode_clips"))
    if not clips and not subtitles and not has_overlays:
        raise ValueError("当前时间线上没有可导出的音乐、音效、字幕或包装素材")

    from subtitle_engine import build_srt_text
    srt_text = build_srt_text(sub_by_lane[sorted(sub_by_lane.keys())[0]], fps=fps) if sub_by_lane else ""

    bundle_dir = Path(archive_dir) if archive_dir else (_resolve_fcp_archive_parent(cfg, payload) / f"泡影回批资产_{proj_name}")
    srt_archive_path = ""
    srt_archive_paths: list[str] = []
    overlay_items: list[dict[str, Any]] = []
    overlay_dirs: list[str] = []
    if srt_text or has_overlays or clips:
        bundle_dir.mkdir(parents=True, exist_ok=True)
        if not archive_dir:
            archive_dir = str(bundle_dir)
    if sub_by_lane:
        srt_dir = bundle_dir / "字幕"
        srt_dir.mkdir(parents=True, exist_ok=True)
        multi_lane = len(sub_by_lane) > 1
        for lane in sorted(sub_by_lane.keys()):
            _, _, safe_label = sub_meta[lane]
            lane_srt = build_srt_text(sub_by_lane[lane], fps=fps)
            fn_srt = f"{proj_name}_{safe_label}.srt" if multi_lane else f"{proj_name}.srt"
            srt_fp = srt_dir / fn_srt
            srt_fp.write_text(lane_srt, encoding="utf-8")
            srt_archive_paths.append(str(srt_fp))
            if not srt_archive_path:
                srt_archive_path = str(srt_fp)
    if has_overlays:
        overlay_items, overlay_dirs = _archive_overlays_for_fcp(cfg, payload, bundle_dir, fps)

    original_xml = str(payload.get("original_fcpxml") or "").strip()
    if original_xml:
        xml_text = _inject_into_original_fcpxml(
            original_xml,
            clips,
            fps=fps,
            subtitles=subtitles,
            subtitle_style=subtitle_style,
            track_names=track_names,
        )
        out_fn = f"{proj_name}_泡影包装副本.fcpxml"
        fcpxml_arch_fp = bundle_dir / out_fn
        fcpxml_arch_fp.write_text(xml_text, encoding="utf-8")
        return {
            "mode": "scheme_a",
            "filename": out_fn,
            "clip_count": len(clips),
            "subtitle_count": len(subtitles),
            "subtitle_lane_count": len(sub_by_lane),
            "overlay_count": len(overlay_items),
            "overlay_dirs": overlay_dirs,
            "srt_archive_path": srt_archive_path,
            "srt_archive_paths": srt_archive_paths,
            "fcpxml_archive_path": str(fcpxml_arch_fp),
            "archive_dir": archive_dir,
            "archived_count": archived_count,
            "fcpxml": xml_text,
            "srt": srt_text,
        }

    # Scheme B: Standalone clean packaging project (Audio + Subtitles + Overlay PNG Sequences)
    fd_num, scale = fps_to_frame_duration(fps)
    root = ET.Element("fcpxml", {"version": "1.11"})
    resources = ET.SubElement(root, "resources")
    ET.SubElement(
        resources,
        "format",
        {
            "id": "r1",
            "name": f"FFVideoFormat1080p{int(round(fps))}",
            "frameDuration": f"{fd_num}/{scale}s",
            "width": "1920",
            "height": "1080",
            "colorSpace": "1-1-1 (Rec. 709)",
        },
    )

    rid_counter = 2
    uri_to_rid: dict[str, str] = {}
    for c in clips:
        uri = c["file_uri"]
        if uri in uri_to_rid:
            continue
        rid = f"r{rid_counter}"
        rid_counter += 1
        uri_to_rid[uri] = rid
        asset_el = ET.SubElement(
            resources,
            "asset",
            {
                "id": rid,
                "name": c["title_cn"],
                "start": "0s",
                "duration": sec_to_fcp_rational(c["asset_duration"], fps),
                "hasVideo": "0",
                "hasAudio": "1",
                "audioSources": "1",
                "audioChannels": str(c.get("channels") or 2),
                "audioRate": "48000",
            },
        )
        ET.SubElement(asset_el, "media-rep", {"kind": "original-media", "src": uri})

    for ov in overlay_items:
        uri = ov["file_uri"]
        if uri in uri_to_rid:
            continue
        rid = f"r{rid_counter}"
        rid_counter += 1
        uri_to_rid[uri] = rid
        ov_attrs: dict[str, str] = {
            "id": rid,
            "name": ov["title"],
            "start": "0s",
            "hasVideo": "1",
            "hasAudio": "0",
            "format": "r1",
        }
        if not ov.get("is_still"):
            ov_attrs["duration"] = sec_to_fcp_rational(ov["duration"], fps)
        ov_asset = ET.SubElement(resources, "asset", ov_attrs)
        ET.SubElement(ov_asset, "media-rep", {"kind": "original-media", "src": uri})

    # Native FCPXML 1.11 SRT <caption> elements (never Basic Title or PNG sequences)
    _ = subtitle_style

    lib = ET.SubElement(root, "library")
    evt = ET.SubElement(lib, "event", {"name": "泡影音频回批"})
    proj = ET.SubElement(evt, "project", {"name": f"{proj_name}_音频回批"})
    max_clip_end = max((c["start_sec"] + c["duration_sec"]) for c in clips) if clips else 0.0
    max_sub_end = max((s["end"]) for s in subtitles) if subtitles else 0.0
    max_ov_end = max((o["end"]) for o in overlay_items) if overlay_items else 0.0
    tl_dur = max(duration, max_clip_end, max_sub_end, max_ov_end)
    seq = ET.SubElement(
        proj,
        "sequence",
        {
            "format": "r1",
            "duration": sec_to_fcp_rational(tl_dur, fps),
            "tcStart": "0s",
            "tcFormat": "NDF",
            "audioLayout": "stereo",
            "audioRate": "48k",
        },
    )
    spine = ET.SubElement(seq, "spine")
    gap = ET.SubElement(
        spine,
        "gap",
        {
            "name": "泡影回批对齐锚点（全选下方音轨与包装贴图复制回原时间线开头即可）",
            "offset": "0s",
            "start": "0s",
            "duration": sec_to_fcp_rational(tl_dur, fps),
        },
    )
    for c in clips:
        rid = uri_to_rid[c["file_uri"]]
        ac = ET.SubElement(
            gap,
            "asset-clip",
            {
                "ref": rid,
                "lane": c["lane"],
                "offset": sec_to_fcp_rational(c["start_sec"], fps),
                "name": c["title_cn"],
                "start": sec_to_fcp_rational(c["trim_start_sec"], fps),
                "duration": sec_to_fcp_rational(c["duration_sec"], fps),
                "audioRole": c["role"],
                "enabled": "1",
            },
        )
        ac.append(_build_adjust_volume_elem(c["gain_db"], c["keyframes"], c["trim_start_sec"], fps))
        src_ch = "1" if int(c.get("channels") or 2) == 1 else "1, 2"
        ET.SubElement(ac, "audio-channel-source", {"srcCh": src_ch, "role": c["role"]})

    overlay_lane_str = str(max(3, len(sub_by_lane) + 2))
    for ov in overlay_items:
        rid = uri_to_rid[ov["file_uri"]]
        if ov.get("is_still"):
            ET.SubElement(
                gap,
                "video",
                {
                    "ref": rid,
                    "lane": overlay_lane_str,
                    "offset": sec_to_fcp_rational(ov["start"], fps),
                    "name": ov["title"],
                    "start": "0s",
                    "duration": sec_to_fcp_rational(ov["duration"], fps),
                    "enabled": "1",
                },
            )
        else:
            ET.SubElement(
                gap,
                "asset-clip",
                {
                    "ref": rid,
                    "lane": overlay_lane_str,
                    "offset": sec_to_fcp_rational(ov["start"], fps),
                    "name": ov["title"],
                    "start": "0s",
                    "duration": sec_to_fcp_rational(ov["duration"], fps),
                    "enabled": "1",
                },
            )

    for lane in sorted(sub_by_lane.keys()):
        fcp_lane, role_str, _ = sub_meta[lane]
        for s in sub_by_lane[lane]:
            gap.append(
                _build_fcp_srt_caption_elem(
                    fcp_lane,
                    role_str,
                    s["start"],
                    s["duration"],
                    s["text"],
                    fps,
                    f"b_{lane}_{s['idx']}",
                )
            )

    xml_body = ET.tostring(root, encoding="unicode")
    ET.fromstring(xml_body)
    xml_full = f'<?xml version="1.0" encoding="UTF-8"?>\n<!DOCTYPE fcpxml>\n{xml_body}\n'
    out_fn_b = f"{proj_name}_音频回批.fcpxml"
    fcpxml_arch_fp_b = bundle_dir / out_fn_b
    fcpxml_arch_fp_b.write_text(xml_full, encoding="utf-8")
    return {
        "mode": "scheme_b",
        "filename": out_fn_b,
        "clip_count": len(clips),
        "subtitle_count": len(subtitles),
        "subtitle_lane_count": len(sub_by_lane),
        "overlay_count": len(overlay_items),
        "overlay_dirs": overlay_dirs,
        "srt_archive_path": srt_archive_path,
        "srt_archive_paths": srt_archive_paths,
        "fcpxml_archive_path": str(fcpxml_arch_fp_b),
        "archive_dir": archive_dir,
        "archived_count": archived_count,
        "fcpxml": xml_full,
        "srt": srt_text,
    }


# ======================================================================
# Persistent Packaging Projects Store (data/cache/packaging_projects/)
# ======================================================================


def _validate_project_id(project_id: str) -> str:
    clean = str(project_id or "").strip()
    if not re.fullmatch(r"[a-zA-Z0-9_-]{4,48}", clean):
        raise ValueError("无效的包装项目 ID")
    return clean


def get_packaging_projects_dir(cfg: dict[str, Any]) -> Path:
    d = get_data_dir(cfg) / "cache" / "packaging_projects"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _project_summary(data: dict[str, Any], fp: Path) -> dict[str, Any]:
    clips = data.get("clips") if isinstance(data.get("clips"), list) else []
    return {
        "project_id": str(data.get("project_id") or fp.stem),
        "project_name": str(data.get("project_name") or "未命名包装工程"),
        "video_filename": str(data.get("video_filename") or ""),
        "duration": float(data.get("duration") or 0.0),
        "clip_count": len(clips),
        "has_fcpxml": bool(data.get("original_fcpxml")),
        "updated_at": str(data.get("updated_at") or ""),
        "size_bytes": fp.stat().st_size if fp.exists() else 0,
    }


def list_packaging_projects(cfg: dict[str, Any]) -> dict[str, Any]:
    proj_dir = get_packaging_projects_dir(cfg)
    items: list[dict[str, Any]] = []
    total_bytes = 0
    for fp in proj_dir.glob("*.json"):
        try:
            sz = fp.stat().st_size
            total_bytes += sz
            raw = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                items.append(_project_summary(raw, fp))
        except Exception:
            pass
    items.sort(key=lambda x: x.get("updated_at") or "", reverse=True)
    return {
        "items": items,
        "total_bytes": total_bytes,
        "total_count": len(items),
    }


def get_packaging_project(cfg: dict[str, Any], project_id: str) -> dict[str, Any]:
    pid = _validate_project_id(project_id)
    fp = get_packaging_projects_dir(cfg) / f"{pid}.json"
    if not fp.is_file():
        raise FileNotFoundError("历史包装项目不存在")
    data = json.loads(fp.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError("历史项目数据损坏")
    data["project_id"] = pid
    return data


def save_packaging_project(cfg: dict[str, Any], project_id: str, payload: dict[str, Any]) -> dict[str, Any]:
    pid = _validate_project_id(project_id)
    proj_dir = get_packaging_projects_dir(cfg)
    fp = proj_dir / f"{pid}.json"
    tmp_fp = proj_dir / f".{pid}.{uuid.uuid4().hex[:6]}.tmp"

    snap = dict(payload or {})
    snap["project_id"] = pid
    snap["project_name"] = str(snap.get("project_name") or "未命名包装工程").strip() or "未命名包装工程"
    snap["updated_at"] = datetime.now(timezone.utc).isoformat()

    tmp_fp.write_text(json.dumps(snap, ensure_ascii=False), encoding="utf-8")
    tmp_fp.replace(fp)
    return _project_summary(snap, fp)


def delete_packaging_project(
    cfg: dict[str, Any],
    project_id: str,
    active_project_id: str = "",
) -> dict[str, Any]:
    pid = _validate_project_id(project_id)
    if active_project_id and str(active_project_id).strip():
        try:
            active_pid = _validate_project_id(str(active_project_id).strip())
        except ValueError:
            active_pid = str(active_project_id).strip()
        if active_pid == pid:
            raise ValueError("当前正在运行的工程无法删除，请先切换或新建其他工程后再删除")

    proj_dir = get_packaging_projects_dir(cfg)
    fp = proj_dir / f"{pid}.json"
    raw_target = ""
    if fp.is_file():
        try:
            raw_target = fp.read_text(encoding="utf-8")
        except OSError:
            raw_target = ""

    # Collect cache filenames referenced exclusively by the target project
    candidate_files: list[Path] = []
    if raw_target:
        cache_dirs = get_cache_dirs(cfg)
        cache_root = cache_dirs["root"]
        cache_roots: list[Path] = []
        for d in (
            get_packaging_ai_cache_dir(cfg),
            get_vibecode_cache_dir(cfg),
            _sticker_seq_cache_dir(cfg),
            cache_dirs.get("scratch"),
            cache_root / "online_audio_cache",
            cache_root / "ai_drafts",
        ):
            if isinstance(d, Path) and d.is_dir() and d not in cache_roots:
                cache_roots.append(d)

        seen_paths: set[Path] = set()
        for root_dir in cache_roots:
            try:
                for entry in root_dir.iterdir():
                    if entry in seen_paths:
                        continue
                    name = entry.name
                    if not name or len(name) < 6:
                        continue
                    if name in raw_target:
                        seen_paths.add(entry)
                        candidate_files.append(entry)
            except OSError:
                continue

        # Also extract explicit mac_path / stream_url basenames inside project JSON
        try:
            parsed = json.loads(raw_target)
        except Exception:
            parsed = {}
        if isinstance(parsed, dict):
            clips = parsed.get("clips") if isinstance(parsed.get("clips"), list) else []
            for c in clips:
                if not isinstance(c, dict):
                    continue
                mp = str(c.get("mac_path") or "").strip()
                if mp:
                    p = Path(mp)
                    if p.is_file():
                        for root_dir in cache_roots:
                            try:
                                p.resolve().relative_to(root_dir.resolve())
                                if p not in seen_paths:
                                    seen_paths.add(p)
                                    candidate_files.append(p)
                                break
                            except ValueError:
                                continue

    freed_bytes = 0
    freed_cache_files = 0
    if fp.is_file():
        try:
            freed_bytes += fp.stat().st_size
            fp.unlink(missing_ok=True)
        except OSError:
            pass

    # Remove project-specific external audio symlink directory
    links_dir = get_data_dir(cfg) / "project_links" / pid
    if links_dir.is_dir():
        try:
            for item in links_dir.rglob("*"):
                try:
                    if item.is_file() and not item.is_symlink():
                        freed_bytes += item.stat().st_size
                except OSError:
                    pass
            shutil.rmtree(links_dir, ignore_errors=True)
        except OSError:
            pass

    # Remove candidate cache files not referenced by any surviving project
    if candidate_files:
        surviving_blob_parts: list[str] = []
        for other in proj_dir.glob("*.json"):
            if other.stem == pid:
                continue
            try:
                surviving_blob_parts.append(other.read_text(encoding="utf-8"))
            except OSError:
                continue
        surviving_blob = "\n".join(surviving_blob_parts)

        for cand in candidate_files:
            if cand.name and cand.name in surviving_blob:
                continue
            try:
                if cand.is_dir() and not cand.is_symlink():
                    for subf in cand.rglob("*"):
                        if subf.is_file():
                            try:
                                freed_bytes += subf.stat().st_size
                            except OSError:
                                pass
                    shutil.rmtree(cand, ignore_errors=True)
                    freed_cache_files += 1
                elif cand.is_file() or cand.is_symlink():
                    try:
                        freed_bytes += cand.stat().st_size if not cand.is_symlink() else 0
                    except OSError:
                        pass
                    cand.unlink(missing_ok=True)
                    freed_cache_files += 1
            except OSError:
                continue

    return {
        "ok": True,
        "deleted": True,
        "project_id": pid,
        "freed_cache_files": freed_cache_files,
        "freed_bytes": freed_bytes,
    }


def clear_packaging_projects(cfg: dict[str, Any]) -> dict[str, Any]:
    proj_dir = get_packaging_projects_dir(cfg)
    removed = 0
    freed = 0
    for fp in list(proj_dir.glob("*.json")):
        try:
            freed += fp.stat().st_size
            fp.unlink(missing_ok=True)
            removed += 1
        except OSError:
            pass
    return {"removed_files": removed, "freed_bytes": freed}
