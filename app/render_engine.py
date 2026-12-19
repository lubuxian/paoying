from __future__ import annotations

import json
import re
import shutil
import subprocess
import threading
import time
import uuid
from pathlib import Path
from typing import Any

from config import get_cache_dirs, resolve_ffmpeg_bin

_RENDER_JOBS: dict[str, dict[str, Any]] = {}
_RENDER_PROCS: dict[str, subprocess.Popen[str]] = {}
_RENDER_CANCELLED: set[str] = set()
_RENDER_LOCK = threading.Lock()


def _is_track_audible(key: str, muted_tracks: dict[str, Any], solo_tracks: dict[str, Any], global_muted: bool) -> bool:
    has_solo = any(bool(v) for v in (solo_tracks or {}).values())
    if has_solo:
        return bool((solo_tracks or {}).get(key))
    return not bool((muted_tracks or {}).get(key)) and not bool(global_muted)


def classify_delivery_mode(width: int, height: int) -> dict[str, Any]:
    """Classify recommended workflow based on mounted video resolution (720p proxy vs 1080p/4K master)."""
    w = int(width or 0)
    h = int(height or 0)
    short_edge = min(w, h) if (w > 0 and h > 0) else 0
    if short_edge == 0:
        return {"tier": "unknown", "label": "未导入视频", "can_direct_render": False, "recommend": "import"}
    if short_edge <= 720:
        return {
            "tier": "proxy_720p",
            "label": "720p 参考代理 · 推荐回批 FCP",
            "can_direct_render": True,
            "recommend": "fcpxml",
        }
    if short_edge >= 2160:
        return {
            "tier": "master_4k",
            "label": "4K 母版 · 支持直出成片 / 回批",
            "can_direct_render": True,
            "recommend": "direct_render",
        }
    return {
        "tier": "master_1080p",
        "label": "1080p 高清 · 支持直出成片 / 回批",
        "can_direct_render": True,
        "recommend": "direct_render",
    }


def _hex_to_ass_bgr(color_str: str, alpha_0_255: int = 0) -> str:
    """Convert #RRGGBB or rgba(...) into ASS &HAABBGGRR format."""
    c = (color_str or "#ffffff").strip()
    if c.startswith("#") and len(c) in (7, 4):
        if len(c) == 4:
            c = "#" + "".join(ch * 2 for ch in c[1:])
        r = int(c[1:3], 16)
        g = int(c[3:5], 16)
        b = int(c[5:7], 16)
        return f"&H{alpha_0_255:02X}{b:02X}{g:02X}{r:02X}"
    m = re.match(r"rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)(?:\s*,\s*([0-9.]+))?\s*\)", c)
    if m:
        r, g, b = int(m.group(1)), int(m.group(2)), int(m.group(3))
        a_f = float(m.group(4)) if m.group(4) is not None else 1.0
        a_ass = max(0, min(255, int(round((1.0 - a_f) * 255))))
        return f"&H{a_ass:02X}{b:02X}{g:02X}{r:02X}"
    return f"&H{alpha_0_255:02X}FFFFFF"


def _fmt_ass_time(sec: float) -> str:
    cs_total = max(0, int(round(float(sec) * 100.0)))
    h = cs_total // 360000
    cs_total %= 360000
    m = cs_total // 6000
    cs_total %= 6000
    s = cs_total // 100
    cs = cs_total % 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _build_ass_style_line(style_name: str, style: dict[str, Any], h: int) -> str:
    scale = h / 1080.0
    font_raw = str(style.get("fontFamily") or "PingFang SC").split(",")[0].strip().strip("'\"")
    text_scale = max(0.3, min(4.0, float(style.get("textScale") if style.get("textScale") is not None else 100.0) / 100.0))
    font_size = max(14, int(round(float(style.get("fontSize") or 52) * text_scale * scale)))
    letter_em = float(style.get("letterSpacing") if style.get("letterSpacing") is not None else 0.14)
    spacing_px = round(font_size * letter_em, 1)

    fw = style.get("fontWeight")
    if isinstance(fw, str):
        is_bold = fw.strip().lower() in ("bold", "bolder", "600", "700", "800", "900")
    elif isinstance(fw, (int, float)):
        is_bold = fw >= 600
    else:
        is_bold = bool(style.get("bold", True))
    bold_flag = -1 if is_bold else 0
    italic_flag = -1 if bool(style.get("italic", False)) else 0

    primary_col = _hex_to_ass_bgr(str(style.get("color") or "#ffffff"), 0)
    stroke_on = bool(style.get("strokeEnabled", True))
    stroke_w_raw = float(style.get("strokeWidth") or 4)
    if str(style.get("strokePosition") or "outer") == "inner":
        stroke_w_raw *= 0.65
    outline_w = round(stroke_w_raw * text_scale * scale, 1) if stroke_on else 0.0
    outline_col = _hex_to_ass_bgr(str(style.get("strokeColor") or "#0b0d14"), 0)

    shadow_on = bool(style.get("shadowEnabled", True))
    shadow_op = float(style.get("shadowOpacity") if style.get("shadowOpacity") is not None else 65) / 100.0
    shadow_alpha_ass = max(0, min(255, int(round((1.0 - max(0.0, min(1.0, shadow_op))) * 255))))
    shadow_dist = float(style.get("shadowDistance") if style.get("shadowDistance") is not None else (float(style.get("shadowBlur") or 8) * 0.35))
    shadow_depth = round(max(1.0, shadow_dist * text_scale * scale), 1) if shadow_on else 0.0
    shadow_col = _hex_to_ass_bgr(str(style.get("shadowColor") or "#000000"), shadow_alpha_ass)

    bg_on = bool(style.get("bgEnabled", False))
    border_style = 3 if bg_on else 1
    if bg_on:
        bg_op = float(style.get("bgOpacity") if style.get("bgOpacity") is not None else 75) / 100.0
        bg_alpha_ass = max(0, min(255, int(round((1.0 - max(0.0, min(1.0, bg_op))) * 255))))
        outline_col = _hex_to_ass_bgr(str(style.get("bgColor") or "#0b0d14"), bg_alpha_ass)
        pad_y = float(style.get("bgPaddingY") if style.get("bgPaddingY") is not None else 8)
        outline_w = max(6.0, round(pad_y * 1.4 * text_scale * scale, 1))

    bottom_pct = float(style.get("bottomPct") or 9.5)
    margin_v = max(24, int(round(h * (bottom_pct / 100.0))))

    return (
        f"Style: {style_name},{font_raw},{font_size},{primary_col},&H000000FF,{outline_col},{shadow_col},"
        f"{bold_flag},{italic_flag},0,0,100,100,{spacing_px},0,{border_style},{outline_w},{shadow_depth},2,40,40,{margin_v},1"
    )


def build_ass_subtitles(
    subtitles: list[dict[str, Any]],
    style: dict[str, Any],
    width: int,
    height: int,
) -> str:
    """Generate ASS subtitle script matching user's live preview style, per-cue overrides & safety margin."""
    w = max(640, int(width or 1920))
    h = max(360, int(height or 1080))

    style_lines = [_build_ass_style_line("Default", style, h)]
    events: list[str] = []
    for idx, c in enumerate(subtitles):
        txt = str(c.get("text") or "").strip().replace("\n", "\\N")
        if not txt:
            continue
        style_name = "Default"
        ov = c.get("styleOverride")
        merged = dict(style or {})
        if isinstance(ov, dict) and ov:
            style_name = f"Cue_{idx}"
            merged = {**merged, **ov}
            style_lines.append(_build_ass_style_line(style_name, merged, h))
        anim = str(merged.get("transitionPreset") or "").strip()
        if not anim or anim == "none":
            anim = str(merged.get("entranceAnim") or "none").strip()
        tags: list[str] = []
        tx = float(merged.get("textX") or 0.0)
        ty = float(merged.get("textY") or 0.0)
        trot = float(merged.get("textRotation") or 0.0)
        if abs(tx) > 0.5 or abs(ty) > 0.5:
            bottom_pct = float(merged.get("bottomPct") or 9.5)
            margin_v = max(24.0, h * (bottom_pct / 100.0))
            cx = int(round(w * 0.5 + tx * (w / 1920.0)))
            cy = int(round(h - margin_v + ty * (h / 1080.0)))
            tags.append(f"\\pos({cx},{cy})")
        if abs(trot) > 0.2:
            tags.append(f"\\frz{-trot:.1f}")
        if anim == "pop-spring":
            tags.append(r"\fad(200,120)\fscx84\fscy84\t(0,260,\fscx100\fscy100)")
        elif anim in ("fade-up", "slide-left"):
            tags.append(r"\fad(300,120)")
        anim_tag = ("{" + "".join(tags) + "}") if tags else ""
        st = _fmt_ass_time(float(c.get("start") or 0.0))
        ed = _fmt_ass_time(max(float(c.get("start") or 0.0) + 0.1, float(c.get("end") or 0.5)))
        events.append(f"Dialogue: 0,{st},{ed},{style_name},,0,0,0,,{anim_tag}{txt}")

    header = (
        "[Script Info]\n"
        "ScriptType: v4.00+\n"
        f"PlayResX: {w}\n"
        f"PlayResY: {h}\n"
        "WrapStyle: 2\n"
        "ScaledBorderAndShadow: yes\n\n"
        "[V4+ Styles]\n"
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, "
        "Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, "
        "Alignment, MarginL, MarginR, MarginV, Encoding\n"
        + "\n".join(style_lines)
        + "\n\n[Events]\n"
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
    )

    return header + "\n".join(events) + "\n"


def _build_piecewise_volume_expr(keyframes: list[dict[str, float]], base_db: float) -> str:
    """Build FFmpeg `volume='...'` piecewise-linear gain expression from keyframes (local clip seconds)."""
    def _db_to_amp(db: float) -> float:
        if db <= -47.5:
            return 0.0
        return round(10.0 ** (db / 20.0), 5)

    if not keyframes or len(keyframes) < 2:
        return f"{_db_to_amp(base_db)}"

    kfs = sorted(keyframes, key=lambda k: float(k.get("time_sec") or 0.0))
    expr = f"{_db_to_amp(float(kfs[-1].get('db') if kfs[-1].get('db') is not None else base_db))}"
    for i in range(len(kfs) - 2, -1, -1):
        t0 = float(kfs[i].get("time_sec") or 0.0)
        t1 = float(kfs[i + 1].get("time_sec") or t0 + 0.01)
        a0 = _db_to_amp(float(kfs[i].get("db") if kfs[i].get("db") is not None else base_db))
        a1 = _db_to_amp(float(kfs[i + 1].get("db") if kfs[i + 1].get("db") is not None else base_db))
        dt = max(0.001, t1 - t0)
        if abs(a1 - a0) < 1e-4:
            seg = f"{a0}"
        else:
            seg = f"({a0}+({a1}-{a0})*(t-{t0:.3f})/{dt:.3f})"
        expr = f"if(lt(t,{t1:.3f}),{seg},{expr})"
    return expr


def start_direct_render_job(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Start async 1080p/4K hardware-accelerated final video render with real-time progress."""
    video_path = str(payload.get("video_path") or "").strip()
    if not video_path or not Path(video_path).is_file():
        raise FileNotFoundError("未找到原视频文件，请先挂载本地视频")

    out_path_raw = str(payload.get("output_path") or "").strip()
    if not out_path_raw:
        renders_dir = get_cache_dirs(cfg)["renders"]
        src_stem = Path(video_path).stem
        out_path_raw = str(renders_dir / f"{src_stem}_泡影成片_{uuid.uuid4().hex[:6]}.mp4")
    out_path = Path(out_path_raw).expanduser()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    job_id = f"render_{uuid.uuid4().hex[:10]}"
    state = {
        "job_id": job_id,
        "status": "running",
        "progress": 2,
        "stage": "准备渲染参数与字幕样式...",
        "output_path": str(out_path),
        "error": "",
        "ffprobe": {},
    }
    with _RENDER_LOCK:
        _RENDER_JOBS[job_id] = state

    def _set(pct: int, stage: str, **extra: Any) -> None:
        with _RENDER_LOCK:
            if job_id in _RENDER_JOBS:
                _RENDER_JOBS[job_id]["progress"] = pct
                _RENDER_JOBS[job_id]["stage"] = stage
                _RENDER_JOBS[job_id].update(extra)

    def _worker() -> None:
        import packaging
        ffmpeg = resolve_ffmpeg_bin("ffmpeg")
        ffprobe = resolve_ffmpeg_bin("ffprobe")
        scratch = get_cache_dirs(cfg)["scratch"]
        staging_path = out_path.with_name(f"{out_path.stem}.paoying_tmp{out_path.suffix or '.mp4'}")
        ass_path: Path | None = None
        ov_temp_dirs: list[Path] = []
        try:
            packaging.register_inflight_artifact(cfg, job_id, staging_path)
            # 1. Probe source video
            pr = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height,r_frame_rate", "-of", "json", video_path],
                capture_output=True,
                text=True,
                timeout=20,
            )
            pdata = json.loads(pr.stdout or "{}")
            dur = float((pdata.get("format") or {}).get("duration") or payload.get("duration") or 10.0)
            vstream = next((s for s in (pdata.get("streams") or []) if s.get("codec_type") == "video"), {})
            astream = next((s for s in (pdata.get("streams") or []) if s.get("codec_type") == "audio"), None)
            width = int(vstream.get("width") or 1920)
            height = int(vstream.get("height") or 1080)
            proj_fps = float(payload.get("fps") or 30.0)

            # 1b. Pre-render sticker / title / VibeCode overlays as PNG sequences
            import overlay_renderer
            ov_entries: list[tuple[str, dict[str, Any]]] = []
            for raw in (payload.get("sticker_clips") or []):
                if isinstance(raw, dict):
                    ov_entries.append(("sticker", raw))
            for raw in (payload.get("title_clips") or []):
                if isinstance(raw, dict):
                    ov_entries.append(("title", raw))
            for raw in (payload.get("webcode_clips") or []):
                if isinstance(raw, dict):
                    ov_entries.append(("webcode", raw))

            def _is_cancelled() -> bool:
                with _RENDER_LOCK:
                    return job_id in _RENDER_CANCELLED

            def _set_proc(p: Any) -> None:
                with _RENDER_LOCK:
                    if p is None:
                        _RENDER_PROCS.pop(job_id, None)
                    else:
                        _RENDER_PROCS[job_id] = p

            rendered_ovs: list[dict[str, Any]] = []
            if ov_entries:
                _set(5, f"预渲染 {len(ov_entries)} 个贴图/标题 PNG 序列...")
                for o_idx, (okind, oclip) in enumerate(ov_entries):
                    if _is_cancelled():
                        raise RuntimeError("RENDER_CANCELLED")
                    odir = scratch / f"{job_id}_ov_{o_idx}"
                    ov_temp_dirs.append(odir)
                    packaging.register_inflight_artifact(cfg, job_id, odir)
                    try:
                        ov_meta = overlay_renderer.render_overlay_to_png_seq(
                            cfg, oclip, okind, odir, width=width, height=height, fps=proj_fps,
                            proc_cb=_set_proc, cancel_check=_is_cancelled,
                        )
                        if ov_meta.get("frames"):
                            rendered_ovs.append(ov_meta)
                    except Exception as ov_exc:
                        if "RENDER_CANCELLED" in str(ov_exc):
                            raise
                        pass

            if _is_cancelled():
                raise RuntimeError("RENDER_CANCELLED")

            # 2. Build ASS subtitles if present & enabled
            subtitles = payload.get("subtitles") if isinstance(payload.get("subtitles"), list) else []
            include_subs = bool(payload.get("include_subtitles", True)) and len(subtitles) > 0
            escaped_ass = ""
            if include_subs:
                _set(8, "生成高精排版 ASS 字幕脚本...")
                ass_text = build_ass_subtitles(subtitles, payload.get("subtitle_style") or {}, width, height)
                ass_path = scratch / f"{job_id}.ass"
                ass_path.write_text(ass_text, encoding="utf-8")
                packaging.register_inflight_artifact(cfg, job_id, ass_path)
                escaped_ass = str(ass_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")

            # 3. Build audio mix + overlay composite filtergraph
            _set(12, "编译人声/配乐/音效混音与包装合成滤镜...")
            clips = payload.get("clips") if isinstance(payload.get("clips"), list) else []
            muted_tracks = payload.get("muted_tracks") if isinstance(payload.get("muted_tracks"), dict) else {}
            solo_tracks = payload.get("solo_tracks") if isinstance(payload.get("solo_tracks"), dict) else {}
            bgm_muted = bool(payload.get("bgm_muted", False))
            sfx_muted = bool(payload.get("sfx_muted", False))
            ref_muted = bool(payload.get("ref_audio_muted", False))
            ref_db = float(payload.get("ref_audio_db") or 0.0)
            master_bgm_db = float(payload.get("master_bgm_db") or 0.0)
            master_sfx_db = float(payload.get("master_sfx_db") or 0.0)

            cmd = [ffmpeg, "-y", "-hwaccel", "videotoolbox", "-i", video_path]
            filter_parts: list[str] = []
            mix_labels: list[str] = []

            if astream is not None and _is_track_audible("ref", muted_tracks, solo_tracks, ref_muted):
                ref_kfs = payload.get("ref_keyframes") if isinstance(payload.get("ref_keyframes"), list) else []
                ref_expr = _build_piecewise_volume_expr(ref_kfs, ref_db)
                filter_parts.append(f"[0:a]aresample=48000,aformat=channel_layouts=stereo,volume='{ref_expr}':eval=frame[aref]")
                mix_labels.append("[aref]")
            else:
                filter_parts.append(f"anullsrc=r=48000:cl=stereo:d={dur:.3f}[asil]")
                mix_labels.append("[asil]")

            in_idx = 1
            for c in clips:
                if not isinstance(c, dict):
                    continue
                trk = str(c.get("track") or "bgm").lower()
                tkey = f"{trk}:{int(c.get('lane') or 0)}"
                if bool(c.get("muted")) or not _is_track_audible(tkey, muted_tracks, solo_tracks, bgm_muted if trk == "bgm" else sfx_muted):
                    continue
                mpath = str(c.get("mac_path") or "").strip()
                if not mpath or not Path(mpath).is_file():
                    continue
                c_start = max(0.0, float(c.get("start_sec") or 0.0))
                c_trim = max(0.0, float(c.get("trim_start_sec") or 0.0))
                c_dur = max(0.1, float(c.get("duration_sec") or 2.0))
                c_db = float(c.get("gain_db") or 0.0) + (master_sfx_db if trk == "sfx" else master_bgm_db)
                fade_in = max(0.0, min(c_dur * 0.45, float(c.get("fade_in") or 0.0)))
                fade_out = max(0.0, min(c_dur * 0.45, float(c.get("fade_out") or 0.0)))
                raw_kfs = c.get("keyframes") if isinstance(c.get("keyframes"), list) else []
                adj_kfs = [
                    {
                        "time_sec": float(k.get("time_sec") or 0.0),
                        "db": float(k.get("db") if k.get("db") is not None else 0.0) + (master_sfx_db if trk == "sfx" else master_bgm_db),
                    }
                    for k in raw_kfs if isinstance(k, dict)
                ]
                vol_expr = _build_piecewise_volume_expr(adj_kfs, c_db)

                cmd.extend(["-ss", f"{c_trim:.3f}", "-t", f"{c_dur:.3f}", "-i", mpath])
                chain = [
                    f"[{in_idx}:a]aresample=48000",
                    "aformat=channel_layouts=stereo",
                    f"volume='{vol_expr}':eval=frame",
                ]
                if fade_in >= 0.03:
                    chain.append(f"afade=t=in:st=0:d={fade_in:.3f}")
                if fade_out >= 0.03:
                    chain.append(f"afade=t=out:st={max(0.0, c_dur - fade_out):.3f}:d={fade_out:.3f}")
                delay_ms = int(round(c_start * 1000.0))
                chain.append(f"adelay={delay_ms}|{delay_ms}")
                lbl = f"[ac{in_idx}]"
                filter_parts.append(",".join(chain) + lbl)
                mix_labels.append(lbl)
                in_idx += 1

            if len(mix_labels) == 1:
                filter_parts.append(f"{mix_labels[0]}acopy[aout]")
            else:
                filter_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:normalize=0:duration=first[aout]")

            # Video composite chain (overlays + ASS)
            prev_v = "0:v"
            for o_idx, ov in enumerate(rendered_ovs):
                sdir = Path(ov["seq_dir"])
                frames = ov["frames"]
                ov_dur = max(0.1, float(ov["end"]) - float(ov["start"]))
                ov_fps = max(1.0, float(ov.get("fps") or 1.0))
                st = max(0.0, float(ov["start"]))
                ed = max(st + 0.1, float(ov["end"]))
                if len(frames) == 1:
                    cmd.extend(["-loop", "1", "-t", f"{ov_dur:.3f}", "-i", str(sdir / frames[0])])
                else:
                    cmd.extend(["-stream_loop", "-1", "-framerate", f"{ov_fps:.2f}", "-t", f"{ov_dur:.3f}", "-i", str(sdir / "frame_%04d.png")])

                tf = ov.get("transform") if isinstance(ov.get("transform"), dict) else {}
                sc_pct = max(15.0, min(400.0, float(tf.get("scale") if tf.get("scale") is not None else 100.0)))
                op_val = max(0.0, min(1.0, float(tf.get("opacity") if tf.get("opacity") is not None else 100.0) / 100.0))
                tx = float(tf.get("x") or 0.0) * (width / 1920.0)
                ty = float(tf.get("y") or 0.0) * (height / 1080.0)
                vchain = [f"[{in_idx}:v]format=rgba"]
                if not ov.get("is_fullscreen"):
                    box_sz = max(32, int(round(220.0 * (width / 1920.0) * (sc_pct / 100.0))))
                    vchain.append(f"scale='if(gte(iw,ih),{box_sz},-1)':'if(gte(iw,ih),-1,{box_sz})':flags=bicubic")
                else:
                    vchain.append(f"scale={width}:{height}:flags=bicubic")
                if op_val < 0.995:
                    vchain.append(f"colorchannelmixer=aa={op_val:.3f}")
                vchain.append(f"setpts=PTS-STARTPTS+{st:.3f}/TB")
                ov_lbl = f"ovf{o_idx}"
                filter_parts.append(",".join(vchain) + f"[{ov_lbl}]")
                if not ov.get("is_fullscreen"):
                    ox = f"(W-w)/2+({tx:.1f})"
                    oy = f"(H-h)/2+({ty:.1f})"
                else:
                    ox = f"({tx:.1f})"
                    oy = f"({ty:.1f})"
                next_v = f"vv{o_idx}"
                filter_parts.append(f"[{prev_v}][{ov_lbl}]overlay=x='{ox}':y='{oy}':eof_action=pass:enable='between(t,{st:.3f},{ed:.3f})'[{next_v}]")
                prev_v = next_v
                in_idx += 1

            v_map = "0:v:0"
            if escaped_ass or prev_v != "0:v":
                if escaped_ass:
                    filter_parts.append(f"[{prev_v}]ass='{escaped_ass}'[vout]")
                else:
                    filter_parts.append(f"[{prev_v}]null[vout]")
                v_map = "[vout]"

            codec_mode = str(payload.get("codec") or "hevc_10bit").lower()
            if codec_mode == "h264":
                vcodec_args = ["-c:v", "h264_videotoolbox", "-b:v", "24M", "-pix_fmt", "yuv420p"]
            else:
                vcodec_args = [
                    "-c:v", "hevc_videotoolbox", "-profile:v", "main10", "-pix_fmt", "p010le",
                    "-tag:v", "hvc1", "-b:v", "45M" if max(width, height) >= 3840 else "24M",
                ]

            cmd.extend([
                "-filter_complex", ";".join(filter_parts),
                "-map", v_map,
                "-map", "[aout]",
                *vcodec_args,
                "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
                "-c:a", "aac", "-b:a", "256k", "-ar", "48000",
                "-movflags", "+faststart",
                "-progress", "pipe:1",
                str(staging_path),
            ])

            if _is_cancelled():
                raise RuntimeError("RENDER_CANCELLED")
            _set(16, "正在硬编码导出视频...")
            proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1)
            _set_proc(proc)

            if proc.stdout is not None:
                for line in proc.stdout:
                    if _is_cancelled():
                        try:
                            proc.terminate()
                        except Exception:
                            pass
                        break
                    line = line.strip()
                    if line.startswith("out_time_ms="):
                        try:
                            ms = int(line.split("=", 1)[1]) / 1000.0
                            pct = min(98, max(16, 16 + int(82 * (ms / max(0.1, dur * 1000.0)))))
                            _set(pct, f"硬件渲染成片中 ({pct}%)...")
                        except Exception:
                            pass

            stderr_out = proc.stderr.read() if proc.stderr else ""
            rc = proc.wait()
            _set_proc(None)

            if _is_cancelled():
                staging_path.unlink(missing_ok=True)
                _set(0, "已取消导出", status="cancelled", error="")
                return

            if rc != 0 or not staging_path.is_file():
                staging_path.unlink(missing_ok=True)
                _set(100, "渲染失败", status="error", error=stderr_out[-400:] or f"FFmpeg exited {rc}")
                return

            staging_path.replace(out_path)

            # Verify output via ffprobe
            vr = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration,size:stream=codec_name,width,height,pix_fmt", "-of", "json", str(out_path)],
                capture_output=True,
                text=True,
                timeout=15,
            )
            vinfo = json.loads(vr.stdout or "{}")
            _set(100, "成片渲染完成！", status="done", ffprobe=vinfo)
        except Exception as exc:
            if "RENDER_CANCELLED" in str(exc):
                staging_path.unlink(missing_ok=True)
                _set(0, "已取消导出", status="cancelled", error="")
            else:
                staging_path.unlink(missing_ok=True)
                _set(100, "渲染异常", status="error", error=str(exc))
        finally:
            with _RENDER_LOCK:
                _RENDER_CANCELLED.discard(job_id)
                _RENDER_PROCS.pop(job_id, None)
            staging_path.unlink(missing_ok=True)
            if ass_path is not None:
                ass_path.unlink(missing_ok=True)
            for od in ov_temp_dirs:
                shutil.rmtree(od, ignore_errors=True)
            packaging.unregister_inflight_job(cfg, job_id)

    threading.Thread(target=_worker, daemon=True).start()
    return dict(state)


def get_render_job_status(job_id: str) -> dict[str, Any] | None:
    with _RENDER_LOCK:
        st = _RENDER_JOBS.get(job_id)
        return dict(st) if st else None


def cancel_render_job(job_id: str) -> bool:
    with _RENDER_LOCK:
        _RENDER_CANCELLED.add(job_id)
        if job_id in _RENDER_JOBS:
            _RENDER_JOBS[job_id].update({"status": "cancelled", "stage": "已取消导出"})
        proc = _RENDER_PROCS.get(job_id)
        if proc and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        return job_id in _RENDER_JOBS or proc is not None


def _probe_video_geometry(ffprobe: str, video_path: str, fallback_dur: float = 10.0) -> tuple[float, int, int, bool]:
    pr = subprocess.run(
        [ffprobe, "-v", "error", "-show_entries", "format=duration:stream=codec_type,width,height", "-of", "json", video_path],
        capture_output=True,
        text=True,
        timeout=20,
    )
    pdata = json.loads(pr.stdout or "{}")
    dur = float((pdata.get("format") or {}).get("duration") or fallback_dur or 10.0)
    vstream = next((s for s in (pdata.get("streams") or []) if s.get("codec_type") == "video"), {})
    has_audio = any(s.get("codec_type") == "audio" for s in (pdata.get("streams") or []))
    return dur, int(vstream.get("width") or 1920), int(vstream.get("height") or 1080), has_audio


def _build_single_clip_audio_chain(
    c: dict[str, Any],
    in_idx: int,
    master_db: float,
    out_label: str,
) -> tuple[list[str], str]:
    c_start = max(0.0, float(c.get("start_sec") or 0.0))
    c_trim = max(0.0, float(c.get("trim_start_sec") or 0.0))
    c_dur = max(0.1, float(c.get("duration_sec") or 2.0))
    c_db = float(c.get("gain_db") or 0.0) + float(master_db)
    fade_in = max(0.0, min(c_dur * 0.45, float(c.get("fade_in") or 0.0)))
    fade_out = max(0.0, min(c_dur * 0.45, float(c.get("fade_out") or 0.0)))
    raw_kfs = c.get("keyframes") if isinstance(c.get("keyframes"), list) else []
    adj_kfs = [
        {
            "time_sec": float(k.get("time_sec") or 0.0),
            "db": float(k.get("db") if k.get("db") is not None else 0.0) + float(master_db),
        }
        for k in raw_kfs if isinstance(k, dict)
    ]
    vol_expr = _build_piecewise_volume_expr(adj_kfs, c_db)
    chain = [
        f"[{in_idx}:a]aresample=48000",
        "aformat=channel_layouts=stereo",
        f"volume='{vol_expr}':eval=frame",
    ]
    if fade_in >= 0.03:
        chain.append(f"afade=t=in:st=0:d={fade_in:.3f}")
    if fade_out >= 0.03:
        chain.append(f"afade=t=out:st={max(0.0, c_dur - fade_out):.3f}:d={fade_out:.3f}")
    delay_ms = int(round(c_start * 1000.0))
    chain.append(f"adelay={delay_ms}|{delay_ms}")
    input_args = ["-ss", f"{c_trim:.3f}", "-t", f"{c_dur:.3f}", "-i", str(c.get("mac_path") or "")]
    return input_args, ",".join(chain) + out_label


def export_still_frame(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Export current monitor frame as a composited PNG (video + stickers + titles + VibeCode + active subtitles)."""
    video_path = str(payload.get("video_path") or "").strip()
    if not video_path or not Path(video_path).is_file():
        raise FileNotFoundError("请先导入视频后再导出静帧")

    out_raw = str(payload.get("output_path") or "").strip()
    if out_raw:
        out_path = Path(out_raw).expanduser().resolve()
    else:
        exports_dir = get_cache_dirs(cfg)["renders"]
        exports_dir.mkdir(parents=True, exist_ok=True)
        out_path = exports_dir / f"泡影静帧_{int(time.time())}.png"
    out_path.parent.mkdir(parents=True, exist_ok=True)

    time_sec = max(0.0, float(payload.get("time_sec") or 0.0))
    ffmpeg = resolve_ffmpeg_bin("ffmpeg")
    ffprobe = resolve_ffmpeg_bin("ffprobe")
    scratch = get_cache_dirs(cfg)["scratch"]
    job_tag = f"still_{uuid.uuid4().hex[:8]}"

    dur, width, height, _ = _probe_video_geometry(ffprobe, video_path, fallback_dur=float(payload.get("duration") or 10.0))
    t_seek = max(0.0, min(max(0.0, dur - 0.04), time_sec))

    import overlay_renderer

    ov_temp_dirs: list[Path] = []
    ass_path: Path | None = None
    try:
        active_pngs: list[dict[str, Any]] = []
        idx = 0
        for okind, key in (("sticker", "sticker_clips"), ("title", "title_clips"), ("webcode", "webcode_clips")):
            for raw in (payload.get(key) or []):
                if not isinstance(raw, dict):
                    continue
                st_s = float(raw.get("start") or 0.0)
                ed_s = float(raw.get("end") or (st_s + 3.0))
                if not (st_s <= time_sec <= ed_s):
                    continue
                odir = scratch / f"{job_tag}_{idx}"
                ov_temp_dirs.append(odir)
                idx += 1
                try:
                    ov_meta = overlay_renderer.render_overlay_to_png_seq(
                        cfg, raw, okind, odir, width=width, height=height, fps=12.0
                    )
                    frames = ov_meta.get("frames") or []
                    if frames:
                        ov_fps = max(1.0, float(ov_meta.get("fps") or 1.0))
                        local = max(0.0, time_sec - st_s)
                        fidx = int(local * ov_fps) % len(frames) if okind == "sticker" else min(len(frames) - 1, int(local * ov_fps))
                        active_pngs.append({
                            "png_path": str(Path(ov_meta["seq_dir"]) / frames[fidx]),
                            "is_fullscreen": bool(ov_meta.get("is_fullscreen")),
                            "transform": ov_meta.get("transform") or {},
                        })
                except Exception:
                    pass

        subtitles = payload.get("subtitles") if isinstance(payload.get("subtitles"), list) else []
        include_subs = bool(payload.get("include_subtitles", True))
        active_subs = []
        if include_subs:
            for c in subtitles:
                if not isinstance(c, dict):
                    continue
                cs = float(c.get("start") or 0.0)
                ce = float(c.get("end") or (cs + 1.0))
                if cs <= time_sec <= ce and str(c.get("text") or "").strip():
                    c_copy = dict(c)
                    c_copy["start"] = 0.0
                    c_copy["end"] = 2.0
                    active_subs.append(c_copy)

        escaped_ass = ""
        if active_subs:
            ass_text = build_ass_subtitles(active_subs, payload.get("subtitle_style") or {}, width, height)
            ass_path = scratch / f"{job_tag}.ass"
            ass_path.write_text(ass_text, encoding="utf-8")
            escaped_ass = str(ass_path).replace("\\", "/").replace(":", "\\:").replace("'", "\\'")

        cmd = [ffmpeg, "-y", "-ss", f"{t_seek:.3f}", "-i", video_path]
        filter_parts: list[str] = []
        prev_v = "0:v"
        for o_i, ap in enumerate(active_pngs, start=1):
            cmd.extend(["-i", ap["png_path"]])
            tf = ap.get("transform") or {}
            sc_pct = max(15.0, min(400.0, float(tf.get("scale") if tf.get("scale") is not None else 100.0)))
            op_val = max(0.0, min(1.0, float(tf.get("opacity") if tf.get("opacity") is not None else 100.0) / 100.0))
            tx = float(tf.get("x") or 0.0) * (width / 1920.0)
            ty = float(tf.get("y") or 0.0) * (height / 1080.0)
            vchain = [f"[{o_i}:v]format=rgba"]
            if not ap.get("is_fullscreen"):
                box_sz = max(32, int(round(220.0 * (width / 1920.0) * (sc_pct / 100.0))))
                vchain.append(f"scale='if(gte(iw,ih),{box_sz},-1)':'if(gte(iw,ih),-1,{box_sz})':flags=bicubic")
            else:
                vchain.append(f"scale={width}:{height}:flags=bicubic")
            if op_val < 0.995:
                vchain.append(f"colorchannelmixer=aa={op_val:.3f}")
            ov_lbl = f"sov{o_i}"
            filter_parts.append(",".join(vchain) + f"[{ov_lbl}]")
            ox = "0" if ap.get("is_fullscreen") else f"(W-w)/2+({tx:.1f})"
            oy = "0" if ap.get("is_fullscreen") else f"(H-h)/2+({ty:.1f})"
            next_v = f"sv{o_i}"
            filter_parts.append(f"[{prev_v}][{ov_lbl}]overlay=x='{ox}':y='{oy}':format=auto[{next_v}]")
            prev_v = next_v

        if escaped_ass:
            filter_parts.append(f"[{prev_v}]ass='{escaped_ass}'[vout]")
            prev_v = "vout"

        if filter_parts:
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", f"[{prev_v}]"])
        cmd.extend(["-frames:v", "1", "-c:v", "png", str(out_path)])

        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(f"导出静帧失败：{proc.stderr[-300:] or proc.stdout[-200:]}")
        return {"ok": True, "output_path": str(out_path), "width": width, "height": height}
    finally:
        if ass_path is not None:
            ass_path.unlink(missing_ok=True)
        for od in ov_temp_dirs:
            shutil.rmtree(od, ignore_errors=True)


def _audio_codec_args(fmt: str) -> list[str]:
    f = str(fmt or "wav").lower().strip()
    if f == "mp3":
        return ["-c:a", "libmp3lame", "-b:a", "320k", "-ar", "48000", "-ac", "2"]
    if f == "m4a":
        return ["-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2"]
    return ["-c:a", "pcm_s24le", "-ar", "48000", "-ac", "2"]


def _sanitize_stem_name(name: str, fallback: str = "音轨") -> str:
    cleaned = re.sub(r'[\\/:*?"<>|\r\n]+', "_", str(name or "").strip()).strip(". ")
    return (cleaned or fallback)[:48]


def export_audio_mix_or_stems(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Export selected audio tracks either mixed into a single bus file or as aligned per-track stems."""
    mode = str(payload.get("mode") or "bus").lower().strip()
    if mode not in ("bus", "stems"):
        mode = "bus"
    fmt = str(payload.get("format") or "wav").lower().strip()
    if fmt not in ("wav", "mp3", "m4a"):
        fmt = "wav"

    selected_tracks = payload.get("tracks") if isinstance(payload.get("tracks"), list) else []
    selected_tracks = [t for t in selected_tracks if isinstance(t, dict) and str(t.get("key") or "").strip()]
    if not selected_tracks:
        raise ValueError("请至少勾选一条要导出的音频轨道")

    ffmpeg = resolve_ffmpeg_bin("ffmpeg")
    ffprobe = resolve_ffmpeg_bin("ffprobe")
    video_path = str(payload.get("video_path") or "").strip()
    has_ref_video = bool(video_path and Path(video_path).is_file())
    has_ref_audio = False
    dur = float(payload.get("duration") or 0.0)
    if has_ref_video:
        vdur, _, _, has_ref_audio = _probe_video_geometry(ffprobe, video_path, fallback_dur=dur or 10.0)
        if dur <= 0.1:
            dur = vdur
    clips = [c for c in (payload.get("clips") or []) if isinstance(c, dict) and str(c.get("mac_path") or "").strip() and Path(str(c.get("mac_path"))).is_file()]
    if dur <= 0.1:
        dur = max([float(c.get("start_sec") or 0.0) + float(c.get("duration_sec") or 0.0) for c in clips] or [5.0])
    dur = max(0.5, dur)

    ref_db = float(payload.get("ref_audio_db") or 0.0)
    master_bgm_db = float(payload.get("master_bgm_db") or 0.0)
    master_sfx_db = float(payload.get("master_sfx_db") or 0.0)
    ref_kfs = payload.get("ref_keyframes") if isinstance(payload.get("ref_keyframes"), list) else []
    proj_name = _sanitize_stem_name(str(payload.get("project_name") or "泡影音频"), fallback="泡影音频")
    codec_args = _audio_codec_args(fmt)

    def _build_track_inputs_and_filter(
        tkey: str, start_in_idx: int, bus_label: str
    ) -> tuple[list[str], list[str], int]:
        cmd_inputs: list[str] = []
        fparts: list[str] = []
        in_idx = start_in_idx
        if tkey == "ref":
            if has_ref_video and has_ref_audio:
                cmd_inputs.extend(["-i", video_path])
                ref_expr = _build_piecewise_volume_expr(ref_kfs, ref_db)
                fparts.append(
                    f"[{in_idx}:a]aresample=48000,aformat=channel_layouts=stereo,"
                    f"volume='{ref_expr}':eval=frame,apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[{bus_label}]"
                )
                in_idx += 1
            else:
                fparts.append(f"anullsrc=r=48000:cl=stereo:d={dur:.3f}[{bus_label}]")
            return cmd_inputs, fparts, in_idx

        parts = tkey.split(":", 1)
        ttype = parts[0]
        tlane = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else 0
        mdb = master_sfx_db if ttype == "sfx" else master_bgm_db
        lane_clips = [c for c in clips if str(c.get("track") or "bgm").lower() == ttype and int(c.get("lane") or 0) == tlane]
        if not lane_clips:
            fparts.append(f"anullsrc=r=48000:cl=stereo:d={dur:.3f}[{bus_label}]")
            return cmd_inputs, fparts, in_idx

        sub_lbls: list[str] = []
        for ci, c in enumerate(lane_clips):
            clbl = f"[{bus_label}_c{ci}]"
            c_args, c_flt = _build_single_clip_audio_chain(c, in_idx, mdb, clbl)
            cmd_inputs.extend(c_args)
            fparts.append(c_flt)
            sub_lbls.append(clbl)
            in_idx += 1
        if len(sub_lbls) == 1:
            fparts.append(f"{sub_lbls[0]}apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[{bus_label}]")
        else:
            fparts.append(
                f"{''.join(sub_lbls)}amix=inputs={len(sub_lbls)}:normalize=0:duration=longest,"
                f"apad=whole_dur={dur:.3f},atrim=0:{dur:.3f},asetpts=PTS-STARTPTS[{bus_label}]"
            )
        return cmd_inputs, fparts, in_idx

    if mode == "bus":
        out_raw = str(payload.get("output_path") or "").strip()
        if out_raw:
            out_path = Path(out_raw).expanduser().resolve()
        else:
            renders = get_cache_dirs(cfg)["renders"]
            renders.mkdir(parents=True, exist_ok=True)
            out_path = renders / f"{proj_name}_总线混音.{fmt}"
        out_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = [ffmpeg, "-y"]
        filter_parts: list[str] = []
        bus_labels: list[str] = []
        next_idx = 0
        for ti, tr in enumerate(selected_tracks):
            blbl = f"tbus{ti}"
            t_in, t_flt, next_idx = _build_track_inputs_and_filter(str(tr["key"]), next_idx, blbl)
            cmd.extend(t_in)
            filter_parts.extend(t_flt)
            bus_labels.append(f"[{blbl}]")

        if len(bus_labels) == 1:
            filter_parts.append(f"{bus_labels[0]}acopy[aout]")
        else:
            filter_parts.append(f"{''.join(bus_labels)}amix=inputs={len(bus_labels)}:normalize=0:duration=first[aout]")

        cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[aout]", "-t", f"{dur:.3f}", *codec_args, str(out_path)])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not out_path.is_file():
            raise RuntimeError(f"总线音频导出失败：{proc.stderr[-300:] or proc.stdout[-200:]}")
        return {"ok": True, "mode": "bus", "format": fmt, "output_path": str(out_path), "files": [str(out_path)]}

    # mode == "stems": export one aligned audio file per selected track inside output_dir
    out_dir_raw = str(payload.get("output_dir") or "").strip()
    out_dir = Path(out_dir_raw).expanduser().resolve() if out_dir_raw else (get_cache_dirs(cfg)["renders"] / f"{proj_name}_分轨导出")
    out_dir.mkdir(parents=True, exist_ok=True)

    exported_files: list[str] = []
    used_names: set[str] = set()
    for tr in selected_tracks:
        tkey = str(tr["key"])
        tname = _sanitize_stem_name(str(tr.get("name") or tkey), fallback=tkey.replace(":", "_"))
        stem_base = f"{proj_name}_{tname}"
        if stem_base in used_names:
            stem_base = f"{stem_base}_{tkey.replace(':', '_')}"
        used_names.add(stem_base)
        out_fp = out_dir / f"{stem_base}.{fmt}"

        cmd = [ffmpeg, "-y"]
        t_in, t_flt, _ = _build_track_inputs_and_filter(tkey, 0, "stemout")
        cmd.extend(t_in)
        cmd.extend(["-filter_complex", ";".join(t_flt), "-map", "[stemout]", "-t", f"{dur:.3f}", *codec_args, str(out_fp)])
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
        if proc.returncode != 0 or not out_fp.is_file():
            raise RuntimeError(f"分轨「{tname}」导出失败：{proc.stderr[-260:] or proc.stdout[-200:]}")
        exported_files.append(str(out_fp))

    return {"ok": True, "mode": "stems", "format": fmt, "output_dir": str(out_dir), "files": exported_files}
