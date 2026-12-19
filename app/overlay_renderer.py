from __future__ import annotations

import html as html_lib
import json
import math
import re
import shutil
import statistics
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from PIL import Image, ImageSequence

import config
import sticker_vault
import webcode_library


def resolve_snap_bin() -> str | None:
    """Locate native macOS WKWebView alpha snapshot CLI (`paoying_snap`)."""
    here = Path(__file__).resolve()
    candidates: list[Path] = []
    for p in here.parents:
        candidates.append(p / "MacOS" / "paoying_snap")
        candidates.append(p / "macos" / "paoying_snap")
    candidates.extend([
        config.get_project_root() / "macos" / "paoying_snap",
        config.get_project_root() / "dist" / "泡影.app" / "Contents" / "MacOS" / "paoying_snap",
        Path("/Applications/泡影.app/Contents/MacOS/paoying_snap"),
    ])
    for cand in candidates:
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                return str(cand)
        except OSError:
            pass
    return None


def _clean_id(raw: str, fallback: str = "stk") -> str:
    cleaned = re.sub(r"[^a-zA-Z0-9_-]", "_", str(raw or "").strip())[:64]
    return cleaned or fallback


def get_sticker_seq_dir(cfg: dict[str, Any], sticker_id: str) -> Path:
    base = (config.get_data_dir(cfg) / "cache" / "sticker_seqs" / _clean_id(sticker_id)).resolve()
    base.mkdir(parents=True, exist_ok=True)
    return base


def resolve_sticker_seq_frame(cfg: dict[str, Any], sticker_id: str, filename: str) -> Path:
    clean_fname = sticker_vault.sanitize_filename(filename)
    seq_dir = get_sticker_seq_dir(cfg, sticker_id)
    fp = (seq_dir / clean_fname).resolve()
    if fp.parent != seq_dir or not fp.is_file():
        raise FileNotFoundError("贴图序列帧不存在")
    return fp


def prepare_sticker_png_sequence(cfg: dict[str, Any], sticker_id: str, source_path: str | Path) -> dict[str, Any]:
    """Convert GIF/WebP/SVG/PNG sticker into true-alpha RGBA PNG frame sequence cached on disk."""
    src = Path(source_path).expanduser().resolve()
    if not src.is_file():
        raise FileNotFoundError(f"找不到贴图源文件：{src}")

    cid = _clean_id(sticker_id, src.stem)
    seq_dir = get_sticker_seq_dir(cfg, cid)
    meta_p = seq_dir / "meta.json"
    st = src.stat()

    if meta_p.is_file():
        try:
            meta = json.loads(meta_p.read_text(encoding="utf-8"))
            frames = meta.get("frames") or []
            if (
                meta.get("src_path") == str(src)
                and int(meta.get("src_mtime_ns") or 0) == int(st.st_mtime_ns)
                and int(meta.get("src_size") or 0) == int(st.st_size)
                and frames
                and all((seq_dir / f).is_file() for f in frames)
            ):
                fps = float(meta.get("fps") or 15.0)
                return {
                    "ok": True,
                    "sticker_id": cid,
                    "fps": fps,
                    "frame_count": len(frames),
                    "frames": frames,
                    "frame_urls": [f"/api/stickers/seq/{cid}/{f}" for f in frames],
                    "dir": str(seq_dir),
                }
        except Exception:
            pass

    # Clean stale frames
    for old in seq_dir.glob("frame_*.png"):
        old.unlink(missing_ok=True)

    ext = src.suffix.lower()
    frames: list[str] = []
    fps = 1.0

    if ext in (".gif", ".webp"):
        durations_ms: list[float] = []
        with Image.open(src) as im:
            idx = 0
            for fr in ImageSequence.Iterator(im):
                if idx >= 120:
                    break
                rgba = fr.convert("RGBA")
                fname = f"frame_{idx + 1:04d}.png"
                rgba.save(seq_dir / fname, format="PNG")
                frames.append(fname)
                d_ms = float(fr.info.get("duration") or im.info.get("duration") or 66)
                if d_ms >= 15:
                    durations_ms.append(d_ms)
                idx += 1
        if durations_ms and len(frames) > 1:
            med = max(20.0, float(statistics.median(durations_ms)))
            fps = float(max(4, min(30, round(1000.0 / med))))
        else:
            fps = 12.0 if len(frames) > 1 else 1.0
    elif ext == ".svg":
        snap = resolve_snap_bin()
        if not snap:
            raise RuntimeError("未找到原生 SVG 透明渲染器 paoying_snap，请先执行 build_app.sh 编译")
        out_png = seq_dir / "frame_0001.png"
        proc = subprocess.run(
            [snap, "svg", str(src), str(out_png), "512"],
            capture_output=True,
            text=True,
            timeout=25,
        )
        if proc.returncode != 0 or not out_png.is_file():
            raise RuntimeError(f"SVG 转换透明 PNG 失败：{proc.stderr or proc.stdout}")
        frames = ["frame_0001.png"]
        fps = 1.0
    else:
        with Image.open(src) as im:
            rgba = im.convert("RGBA")
            fname = "frame_0001.png"
            rgba.save(seq_dir / fname, format="PNG")
            frames = [fname]
            fps = 1.0

    meta_out = {
        "sticker_id": cid,
        "src_path": str(src),
        "src_mtime_ns": int(st.st_mtime_ns),
        "src_size": int(st.st_size),
        "fps": fps,
        "frames": frames,
    }
    tmp_m = meta_p.with_suffix(".tmp")
    tmp_m.write_text(json.dumps(meta_out, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp_m.replace(meta_p)

    return {
        "ok": True,
        "sticker_id": cid,
        "fps": fps,
        "frame_count": len(frames),
        "frames": frames,
        "frame_urls": [f"/api/stickers/seq/{cid}/{f}" for f in frames],
        "dir": str(seq_dir),
    }


def _hex_to_rgba(hex_str: str, opacity_pct: float = 100.0) -> str:
    h = str(hex_str or "#000000").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    try:
        r = int(h[0:2], 16)
        g = int(h[2:4], 16)
        b = int(h[4:6], 16)
    except Exception:
        r, g, b = 0, 0, 0
    a = max(0.0, min(1.0, float(opacity_pct) / 100.0))
    return f"rgba({r},{g},{b},{a:.3f})"


def build_title_overlay_html(tc: dict[str, Any], width: int = 1920, height: int = 1080) -> str:
    """Build deterministic transparent 1920x1080 HTML for a standalone title packaging clip."""
    st = tc.get("style") if isinstance(tc.get("style"), dict) else {}
    tf = tc.get("transform") if isinstance(tc.get("transform"), dict) else {}
    txt = html_lib.escape(str(tc.get("text") or "").strip()).replace("\n", "<br/>")
    font_family = str(st.get("fontFamily") or "PingFang SC, Noto Sans SC, sans-serif")
    font_size = max(18, min(180, int(st.get("fontSize") or 64)))
    letter_sp = float(st.get("letterSpacing") if st.get("letterSpacing") is not None else 0.14)
    line_ht = float(st.get("lineHeight") or 1.35)
    color = str(st.get("color") or "#ffffff")
    bottom_pct = float(st.get("bottomPct") if st.get("bottomPct") is not None else 45.0)

    shadows: list[str] = []
    if st.get("strokeEnabled"):
        sw = max(1.0, float(st.get("strokeWidth") or 4.0))
        sc = str(st.get("strokeColor") or "#0b0d14")
        pos = str(st.get("strokePosition") or "outer")
        if pos != "inner":
            rad = sw * (1.2 if pos == "outer" else 0.7)
            for dx, dy in ((-rad, 0), (rad, 0), (0, -rad), (0, rad), (-rad * 0.7, -rad * 0.7), (rad * 0.7, -rad * 0.7), (-rad * 0.7, rad * 0.7), (rad * 0.7, rad * 0.7)):
                shadows.append(f"{dx:.1f}px {dy:.1f}px 0 {sc}")
    if st.get("shadowEnabled"):
        ang = math.radians(float(st.get("shadowAngle") if st.get("shadowAngle") is not None else 90.0))
        dist = float(st.get("shadowDistance") if st.get("shadowDistance") is not None else 4.0)
        blur = float(st.get("shadowBlur") if st.get("shadowBlur") is not None else 12.0)
        op = float(st.get("shadowOpacity") if st.get("shadowOpacity") is not None else 65.0)
        sx = math.cos(ang) * dist
        sy = math.sin(ang) * dist
        shadows.append(f"{sx:.1f}px {sy:.1f}px {blur:.1f}px {_hex_to_rgba(str(st.get('shadowColor') or '#000000'), op)}")
    ts_css = ", ".join(shadows) if shadows else "none"

    stroke_css = ""
    if st.get("strokeEnabled") and str(st.get("strokePosition") or "outer") == "inner":
        sw = max(0.5, float(st.get("strokeWidth") or 4.0) * 0.35)
        stroke_css = f"-webkit-text-stroke:{sw:.1f}px {st.get('strokeColor') or '#0b0d14'};"

    bg_css = "background:transparent;padding:0;"
    if st.get("bgEnabled"):
        bg_rgba = _hex_to_rgba(str(st.get("bgColor") or "#0b0d14"), float(st.get("bgOpacity") if st.get("bgOpacity") is not None else 75.0))
        rad_px = int(st.get("bgRadius") or 12)
        px_x = int(st.get("bgPaddingX") or 20)
        px_y = int(st.get("bgPaddingY") or 8)
        bg_css = f"background:{bg_rgba};border-radius:{rad_px}px;padding:{px_y}px {px_x}px;"

    tx = float(tf.get("x") or 0.0) + float(st.get("textX") or 0.0)
    ty = float(tf.get("y") or 0.0) + float(st.get("textY") or 0.0)
    sc_val = (float(tf.get("scale") if tf.get("scale") is not None else 100.0) / 100.0) * (float(st.get("textScale") if st.get("textScale") is not None else 100.0) / 100.0)
    rot_val = float(tf.get("rotation") or 0.0) + float(st.get("textRotation") or 0.0)
    op_val = max(0.0, min(1.0, float(tf.get("opacity") if tf.get("opacity") is not None else 100.0) / 100.0))

    anim = str(st.get("transitionPreset") or "").strip()
    if not anim or anim == "none":
        anim = str(st.get("entranceAnim") or "none").strip()

    return f"""<!doctype html>
<html><head><meta charset="utf-8"><style>
html,body{{margin:0;padding:0;width:{width}px;height:{height}px;background:transparent;overflow:hidden;position:relative;}}
#wrap{{position:absolute;left:2.5%;right:2.5%;bottom:{bottom_pct:.2f}%;text-align:center;opacity:{op_val:.3f};transform:translate({tx:.1f}px,{ty:.1f}px) scale({sc_val:.3f}) rotate({rot_val:.1f}deg);transform-origin:center center;}}
#card{{display:inline-block;{bg_css}}}
#txt{{display:inline-block;font-family:{font_family};font-size:{font_size}px;font-weight:700;letter-spacing:{letter_sp:.2f}em;line-height:{line_ht:.2f};color:{color};text-shadow:{ts_css};{stroke_css}white-space:pre-wrap;}}
</style></head>
<body>
<div id="wrap"><div id="card"><span id="txt">{txt}</span></div></div>
<script>
window.__PAOYING_OVERLAY__ = {{
  seek: function(localSec, totalDur) {{
    var anim = {json.dumps(anim)};
    var el = document.getElementById('txt');
    if (!el || !anim || anim === 'none') return;
    var p = Math.max(0, Math.min(1, Number(localSec || 0) / 0.28));
    var ease = 1 - Math.pow(1 - p, 3);
    if (anim === 'fade-up') {{
      el.style.opacity = ease.toFixed(3);
      el.style.transform = 'translateY(' + ((1 - ease) * 18).toFixed(1) + 'px)';
    }} else if (anim === 'slide-left') {{
      el.style.opacity = ease.toFixed(3);
      el.style.transform = 'translateX(' + ((1 - ease) * -32).toFixed(1) + 'px)';
    }} else if (anim === 'pop-spring') {{
      var sc = 0.82 + 0.18 * ease + Math.sin(p * Math.PI) * 0.06;
      el.style.opacity = Math.min(1, p * 2.2).toFixed(3);
      el.style.transform = 'scale(' + sc.toFixed(3) + ')';
    }}
  }}
}};
window.__PAOYING_OVERLAY__.seek(0.0, 3.0);
</script>
</body></html>"""


def _resolve_sticker_source_path(cfg: dict[str, Any], st_clip: dict[str, Any]) -> Path:
    mp = str(st_clip.get("mac_path") or "").strip()
    if mp and Path(mp).is_file():
        return Path(mp)
    url = str(st_clip.get("url") or "").strip()
    m = re.match(r"^/api/stickers/file/(cache|vault)/([^/?#]+)", url)
    if m:
        return sticker_vault.resolve_sticker_file(cfg, m.group(1), m.group(2))
    # Fallback via asset fetch
    asset_url = str(st_clip.get("asset_url") or url).strip()
    if asset_url.startswith("https://"):
        res = sticker_vault.fetch_and_cache_sticker(
            cfg,
            str(st_clip.get("sticker_id") or st_clip.get("id") or "stk"),
            asset_url,
            title=str(st_clip.get("title") or "贴图"),
            fmt=str(st_clip.get("format") or "png"),
        )
        return Path(res["mac_path"])
    raise FileNotFoundError("找不到贴图本地源文件")


def render_overlay_to_png_seq(
    cfg: dict[str, Any],
    clip: dict[str, Any],
    kind: str,
    out_dir: Path,
    width: int = 1920,
    height: int = 1080,
    fps: float = 30.0,
    proc_cb: Any = None,
    cancel_check: Any = None,
) -> dict[str, Any]:
    """Render any sticker / standalone title / VibeCode clip into a transparent PNG sequence directory."""
    if cancel_check and cancel_check():
        raise RuntimeError("RENDER_CANCELLED")
    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    for old in out_dir.glob("frame_*.png"):
        old.unlink(missing_ok=True)

    start_sec = max(0.0, float(clip.get("start") or 0.0))
    end_sec = max(start_sec + 0.1, float(clip.get("end") or (start_sec + 3.0)))
    dur_sec = end_sec - start_sec
    tf = clip.get("transform") if isinstance(clip.get("transform"), dict) else {}

    if kind == "sticker":
        src = _resolve_sticker_source_path(cfg, clip)
        cid = str(clip.get("sticker_id") or clip.get("id") or src.stem)
        prep = prepare_sticker_png_sequence(cfg, cid, src)
        src_dir = Path(prep["dir"])
        for fn in prep["frames"]:
            if cancel_check and cancel_check():
                raise RuntimeError("RENDER_CANCELLED")
            shutil.copy2(str(src_dir / fn), str(out_dir / fn))
        return {
            "kind": "sticker",
            "title": str(clip.get("title") or "贴图"),
            "start": start_sec,
            "end": end_sec,
            "duration": dur_sec,
            "seq_dir": str(out_dir),
            "fps": float(prep["fps"] or 1.0),
            "frame_count": int(prep["frame_count"] or 1),
            "frames": list(prep["frames"]),
            "is_fullscreen": False,
            "transform": tf,
            "motion_preset": str(clip.get("motionPreset") or "pop"),
        }

    snap = resolve_snap_bin()
    if not snap:
        raise RuntimeError("未找到原生透明渲染器 paoying_snap，请重新构建应用")

    if kind == "title":
        html_str = build_title_overlay_html(clip, width=width, height=height)
        st_obj = clip.get("style") if isinstance(clip.get("style"), dict) else {}
        anim = str(st_obj.get("transitionPreset") or st_obj.get("entranceAnim") or "none").strip()
        is_anim = bool(anim and anim != "none")
        title_name = str(clip.get("text") or "标题").strip()
    else:
        raw_html = str(clip.get("html") or "").strip()
        html_str = webcode_library.ensure_seek_postmessage_bridge(raw_html)
        is_anim = True
        title_name = str(clip.get("title") or "包装条").strip()

    seq_fps = float(min(30.0, max(12.0, float(fps or 30.0)))) if is_anim else 1.0
    snap_dur = min(12.0, dur_sec) if is_anim else 1.0

    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tfh:
        tfh.write(html_str)
        tmp_html = Path(tfh.name)

    try:
        if cancel_check and cancel_check():
            raise RuntimeError("RENDER_CANCELLED")
        proc = subprocess.Popen(
            [snap, "seq", str(tmp_html), str(out_dir), str(width), str(height), f"{seq_fps:.2f}", f"{snap_dur:.3f}"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if proc_cb:
            proc_cb(proc)
        try:
            stdout_txt, stderr_txt = proc.communicate(timeout=120)
        except subprocess.TimeoutExpired:
            proc.terminate()
            proc.communicate()
            raise RuntimeError("包装 PNG 序列渲染超时")
        if cancel_check and cancel_check():
            raise RuntimeError("RENDER_CANCELLED")
        if proc.returncode != 0:
            raise RuntimeError(f"包装 PNG 序列渲染失败：{stderr_txt or stdout_txt}")
    finally:
        if proc_cb:
            proc_cb(None)
        tmp_html.unlink(missing_ok=True)

    frames = sorted(p.name for p in out_dir.glob("frame_*.png"))
    if not frames:
        raise RuntimeError("包装 PNG 序列输出为空")
    return {
        "kind": kind,
        "title": title_name,
        "start": start_sec,
        "end": end_sec,
        "duration": dur_sec,
        "seq_dir": str(out_dir),
        "fps": seq_fps,
        "frame_count": len(frames),
        "frames": frames,
        "is_fullscreen": True,
        "transform": tf if kind == "webcode" else {},
        "motion_preset": "none",
    }


def encode_png_seq_to_alpha_mov(seq_dir: str | Path, out_mov: str | Path, fps: float = 30.0) -> Path:
    """Wrap a transparent PNG sequence into a ProRes 4444 Alpha .mov for lossless Final Cut Pro import."""
    sdir = Path(seq_dir).resolve()
    mov_p = Path(out_mov).resolve()
    mov_p.parent.mkdir(parents=True, exist_ok=True)
    ffmpeg = config.resolve_ffmpeg_bin("ffmpeg")
    cmd = [
        ffmpeg, "-y", "-v", "error",
        "-framerate", f"{max(1.0, float(fps or 30.0)):.2f}",
        "-i", str(sdir / "frame_%04d.png"),
        "-c:v", "prores_ks",
        "-profile:v", "4444",
        "-pix_fmt", "yuva444p10le",
        "-movflags", "+faststart",
        str(mov_p),
    ]
    res = subprocess.run(cmd, capture_output=True, text=True, timeout=120)
    if res.returncode != 0 or not mov_p.is_file():
        raise RuntimeError(f"ProRes 4444 透明序列封装失败：{res.stderr[-300:]}")
    return mov_p
