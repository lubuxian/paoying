from __future__ import annotations

import copy
import hashlib
import json
import math
import mimetypes
import os
import re
import shutil
import sqlite3
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from email.utils import formatdate
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx
from fastapi import Body, FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, Response, StreamingResponse
from fastapi.staticfiles import StaticFiles

import agent_bridge
import asr
import audio_vault
import config
import db
import kongying_bridge
import models_api
import overlay_renderer
import packaging
import render_engine
import sticker_vault
import subtitle_engine
import webcode_library

APP_DIR = Path(__file__).resolve().parent
STATIC_DIR = APP_DIR / "static"
ROOT_DIR = APP_DIR.parent
APP_VERSION = (ROOT_DIR / "VERSION").read_text(encoding="utf-8").strip() if (ROOT_DIR / "VERSION").is_file() else "0.1.0"

_main_conn: sqlite3.Connection | None = None
_audio_conn: sqlite3.Connection | None = None


def _get_conns() -> tuple[sqlite3.Connection, sqlite3.Connection, dict[str, Any]]:
    global _main_conn, _audio_conn
    base_cfg = config.load_config()
    if _main_conn is None:
        _main_conn = db.init_db(base_cfg)
    if _audio_conn is None:
        _audio_conn = audio_vault.init_audio_db(base_cfg)
    runtime_cfg = db.get_runtime_config(_main_conn, base_cfg)
    return _main_conn, _audio_conn, runtime_cfg


@asynccontextmanager
async def lifespan(_app: FastAPI):
    _, _, cfg = _get_conns()
    try:
        packaging.cleanup_orphaned_job_artifacts(cfg)
    except Exception:
        pass
    try:
        packaging.cleanup_all_caches(cfg, force_all=False)
    except Exception:
        pass
    yield
    try:
        packaging.cleanup_orphaned_job_artifacts(cfg)
    except Exception:
        pass
    if _audio_conn is not None:
        try:
            _audio_conn.close()
        except Exception:
            pass
    if _main_conn is not None:
        try:
            _main_conn.close()
        except Exception:
            pass


app = FastAPI(title="泡影 Paoying Desktop Backend", version=APP_VERSION, lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.middleware("http")
async def _no_cache_dev_assets(request: Request, call_next):
    response = await call_next(request)
    p = request.url.path or ""
    if p == "/" or (p.startswith("/static/") and not p.startswith("/static/vendor/") and (p.endswith(".js") or p.endswith(".css") or p.endswith(".html"))):
        response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
        response.headers["Pragma"] = "no-cache"
    return response


@app.exception_handler(HTTPException)
async def _http_exception_handler(_request: Request, exc: HTTPException) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"ok": False, "detail": str(exc.detail or "请求处理失败")})


@app.exception_handler(RequestValidationError)
async def _validation_exception_handler(_request: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"ok": False, "detail": "请求参数格式不完整或类型有误，请检查输入内容"})


@app.exception_handler(Exception)
async def _unhandled_exception_handler(_request: Request, exc: Exception) -> JSONResponse:
    msg = models_api.redact_secrets(str(exc))
    return JSONResponse(status_code=500, content={"ok": False, "detail": f"服务处理失败：{msg}"})


def _mask_secret(val: str) -> str:
    s = str(val or "").strip()
    if not s:
        return ""
    if len(s) <= 8:
        return "*" * len(s)
    return s[:4] + "****" + s[-4:]


def _guess_mime(path: Path) -> str:
    ext = path.suffix.lower()
    explicit = {
        ".mp4": "video/mp4",
        ".mov": "video/quicktime",
        ".m4v": "video/mp4",
        ".webm": "video/webm",
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".flac": "audio/flac",
        ".ogg": "audio/ogg",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
    }
    if ext in explicit:
        return explicit[ext]
    mt, _ = mimetypes.guess_type(str(path))
    return mt or "application/octet-stream"


def _range_file_response(file_path: Path, request: Request) -> Response:
    if not file_path.is_file():
        raise HTTPException(status_code=404, detail="文件不存在")
    st = file_path.stat()
    file_size = st.st_size
    mime = _guess_mime(file_path)
    etag = f'"{st.st_mtime_ns}-{file_size}"'
    last_mod = formatdate(st.st_mtime, usegmt=True)
    common_headers = {
        "Accept-Ranges": "bytes",
        "Cache-Control": "private, max-age=3600",
        "ETag": etag,
        "Last-Modified": last_mod,
    }
    range_hdr = request.headers.get("range") or request.headers.get("Range")
    if not range_hdr:
        return FileResponse(path=str(file_path), media_type=mime, headers=common_headers)

    m = re.match(r"bytes=(\d*)-(\d*)", range_hdr.strip())
    if not m:
        return FileResponse(path=str(file_path), media_type=mime, headers=common_headers)

    start_s, end_s = m.group(1), m.group(2)
    start = int(start_s) if start_s else 0
    end = int(end_s) if end_s else (file_size - 1)
    if start >= file_size or end < start:
        return Response(status_code=416, headers={"Content-Range": f"bytes */{file_size}"})
    end = min(end, file_size - 1)
    length = end - start + 1

    def _iter_chunks():
        with file_path.open("rb") as fh:
            fh.seek(start)
            remaining = length
            while remaining > 0:
                chunk = fh.read(min(512 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    return StreamingResponse(
        _iter_chunks(),
        status_code=206,
        media_type=mime,
        headers={
            **common_headers,
            "Content-Range": f"bytes {start}-{end}/{file_size}",
            "Content-Length": str(length),
        },
    )


# ======================================================================
# Root & Health
# ======================================================================


@app.get("/", response_class=HTMLResponse)
def index_page() -> HTMLResponse:
    html_path = STATIC_DIR / "paoying.html"
    if not html_path.is_file():
        raise HTTPException(status_code=404, detail="paoying.html missing")
    css_p = STATIC_DIR / "styles.css"
    tw_p = STATIC_DIR / "tailwind.compiled.css"
    js_p = STATIC_DIR / "paoying.js"
    css_v = str(int(css_p.stat().st_mtime)) if css_p.is_file() else "1"
    tw_v = str(int(tw_p.stat().st_mtime)) if tw_p.is_file() else "1"
    js_v = str(int(js_p.stat().st_mtime)) if js_p.is_file() else "1"
    html_text = html_path.read_text(encoding="utf-8")
    html_text = html_text.replace('href="/static/tailwind.compiled.css"', f'href="/static/tailwind.compiled.css?v={tw_v}"')
    html_text = html_text.replace('href="/static/styles.css"', f'href="/static/styles.css?v={css_v}"')
    html_text = html_text.replace('src="/static/paoying.js"', f'src="/static/paoying.js?v={js_v}"')
    return HTMLResponse(
        html_text,
        headers={
            "Cache-Control": "no-store, no-cache, must-revalidate, max-age=0",
            "Pragma": "no-cache",
        },
    )


@app.get("/api/health")
def api_health() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    ky = kongying_bridge.detect_kongying_extension(cfg)
    return {
        "ok": True,
        "app": "paoying",
        "version": APP_VERSION,
        "asr_engine": asr.detect_asr_engine(cfg.get("asr", {}).get("engine", "auto")),
        "ffmpeg_bin": config.resolve_ffmpeg_bin("ffmpeg"),
        "kongying": ky,
    }


# ======================================================================
# Settings & API Configuration (Inherits Smart Audio Vault Pattern)
# ======================================================================


@app.get("/api/settings")
def api_get_settings() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    ai = cfg.get("ai") or {}
    g = ai.get("gemini") or {}
    oc = ai.get("openai_compat") or {}
    ap = cfg.get("audio_plugin") or {}
    ky = cfg.get("kongying") or {}
    vault_root_info = config.get_audio_vault_root(cfg)
    return {
        "ok": True,
        "version": APP_VERSION,
        "site": cfg.get("site") or {},
        "ai": {
            "mode": ai.get("mode") or "gemini",
            "adaptive_model": bool(ai.get("adaptive_model", True)),
            "auto_fallback_model": bool(ai.get("auto_fallback_model", True)),
            "gemini": {
                "base_url": g.get("base_url") or "https://generativelanguage.googleapis.com/v1beta",
                "model": g.get("model") or "gemini-3.5-flash-lite",
                "has_key": bool(g.get("api_key")),
                "api_key_masked": _mask_secret(g.get("api_key") or ""),
            },
            "openai_compat": {
                "base_url": oc.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1",
                "model": oc.get("model") or "qwen-vl-plus",
                "has_key": bool(oc.get("api_key")),
                "api_key_masked": _mask_secret(oc.get("api_key") or ""),
            },
        },
        "audio_plugin": {
            "freesound_has_key": bool(ap.get("freesound_api_key")),
            "freesound_masked": _mask_secret(ap.get("freesound_api_key") or ""),
            "jamendo_has_key": bool(ap.get("jamendo_client_id")),
            "jamendo_masked": _mask_secret(ap.get("jamendo_client_id") or ""),
            "music_model_clip": ap.get("music_model_clip") or "lyria-3-clip-preview",
            "music_model_full": ap.get("music_model_full") or "lyria-3.5",
            "local_root": ap.get("local_root") or "",
            "effective_vault_root": str(vault_root_info.get("path") or ""),
            "vault_writable": bool(vault_root_info.get("writable")),
            "vault_source": str(vault_root_info.get("source") or "local"),
        },
        "kongying": {
            "auto_detect": bool(ky.get("auto_detect", True)),
            "endpoint_url": ky.get("endpoint_url") or "",
            "app_path": ky.get("app_path") or "",
            "local_data_dir": ky.get("local_data_dir") or "~/.cosmos-mediavault/data",
            "status": kongying_bridge.detect_kongying_extension(cfg),
        },
        "packaging_plugin": {
            "max_cache_mb": int(((cfg.get("packaging_plugin") or {}).get("max_cache_mb")) or packaging.PACKAGING_AI_CACHE_MAX_MB),
            "fcp_library_dir": str(((cfg.get("packaging_plugin") or {}).get("fcp_library_dir")) or ""),
        },
        "sticker_plugin": {
            "giphy_has_key": bool((cfg.get("sticker_plugin") or {}).get("giphy_api_key")),
            "giphy_masked": _mask_secret((cfg.get("sticker_plugin") or {}).get("giphy_api_key") or ""),
            "image_model": str((cfg.get("sticker_plugin") or {}).get("image_model") or "gemini-3.1-flash-lite-image"),
        },
        "agent_bridge": agent_bridge.get_agent_status(cfg),
    }


@app.put("/api/settings")
def api_put_settings(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, _, cfg = _get_conns()
    updates: dict[str, Any] = {}
    if isinstance(payload.get("site"), dict):
        updates["site"] = payload["site"]
    if isinstance(payload.get("ai"), dict):
        ai_in = payload["ai"]
        ai_out: dict[str, Any] = {}
        if "mode" in ai_in:
            ai_out["mode"] = str(ai_in["mode"])
        if "adaptive_model" in ai_in:
            ai_out["adaptive_model"] = bool(ai_in["adaptive_model"])
        if isinstance(ai_in.get("gemini"), dict):
            g = dict(ai_in["gemini"])
            if not str(g.get("api_key") or "").strip():
                g.pop("api_key", None)
            ai_out["gemini"] = g
        if isinstance(ai_in.get("openai_compat"), dict):
            oc = dict(ai_in["openai_compat"])
            if not str(oc.get("api_key") or "").strip():
                oc.pop("api_key", None)
            ai_out["openai_compat"] = oc
        updates["ai"] = ai_out
    if isinstance(payload.get("audio_plugin"), dict):
        ap = dict(payload["audio_plugin"])
        for kf in ("freesound_api_key", "jamendo_client_id"):
            if not str(ap.get(kf) or "").strip():
                ap.pop(kf, None)
        updates["audio_plugin"] = ap
    if isinstance(payload.get("kongying"), dict):
        updates["kongying"] = payload["kongying"]
    if isinstance(payload.get("packaging_plugin"), dict):
        pp = dict(payload["packaging_plugin"])
        if "max_cache_mb" in pp:
            try:
                pp["max_cache_mb"] = max(50, min(10000, int(pp["max_cache_mb"])))
            except Exception:
                pp["max_cache_mb"] = packaging.PACKAGING_AI_CACHE_MAX_MB
        updates["packaging_plugin"] = pp
    if isinstance(payload.get("agent_bridge"), dict):
        ab = dict(payload["agent_bridge"])
        updates["agent_bridge"] = {
            "provider": str(ab.get("provider") or "auto"),
            "model": str(ab.get("model") or "").strip(),
            "agy_path": str(ab.get("agy_path") or "").strip(),
            "opencode_path": str(ab.get("opencode_path") or "").strip(),
        }
    if isinstance(payload.get("sticker_plugin"), dict):
        sp = dict(payload["sticker_plugin"])
        if not str(sp.get("giphy_api_key") or "").strip():
            sp.pop("giphy_api_key", None)
        if "image_model" in sp:
            sp["image_model"] = str(sp.get("image_model") or "gemini-3.1-flash-lite-image").strip()
        updates["sticker_plugin"] = sp

    overrides = db.get_setting(main_conn, "runtime_overrides", {}) or {}
    merged = config.deep_merge(overrides, updates)
    db.set_setting(main_conn, "runtime_overrides", merged)
    config.save_config_updates(updates)
    return api_get_settings()


def _build_effective_ai_cfg(cfg: dict[str, Any], payload: dict[str, Any] | None) -> dict[str, Any]:
    """Merge optional unsaved AI form overrides onto runtime cfg, preserving saved API keys when blank."""
    eff_cfg = copy.deepcopy(cfg)
    if not isinstance(payload, dict):
        return eff_cfg
    ai_src = payload.get("ai") if isinstance(payload.get("ai"), dict) else payload
    ai_dst = eff_cfg.setdefault("ai", {})
    if "mode" in ai_src and str(ai_src.get("mode") or "").strip():
        ai_dst["mode"] = str(ai_src["mode"]).strip()
    if "adaptive_model" in ai_src:
        ai_dst["adaptive_model"] = bool(ai_src["adaptive_model"])
    for slot in ("gemini", "openai_compat"):
        if isinstance(ai_src.get(slot), dict):
            s_in = ai_src[slot]
            s_dst = ai_dst.setdefault(slot, {})
            for fk in ("model", "base_url"):
                if fk in s_in and str(s_in.get(fk) or "").strip():
                    s_dst[fk] = str(s_in[fk]).strip()
            if str(s_in.get("api_key") or "").strip():
                s_dst["api_key"] = str(s_in["api_key"]).strip()
    # Flat override convenience (mode + base_url + api_key + model)
    active_slot = "gemini" if str(ai_dst.get("mode") or "gemini").lower() == "gemini" else "openai_compat"
    if not isinstance(ai_src.get(active_slot), dict):
        s_dst = ai_dst.setdefault(active_slot, {})
        for fk in ("model", "base_url"):
            if fk in ai_src and str(ai_src.get(fk) or "").strip():
                s_dst[fk] = str(ai_src[fk]).strip()
        if str(ai_src.get("api_key") or "").strip():
            s_dst["api_key"] = str(ai_src["api_key"]).strip()
    return eff_cfg


@app.post("/api/settings/ai-models")
def api_list_ai_models(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    eff_cfg = _build_effective_ai_cfg(cfg, payload)
    ok, models, msg = models_api.list_available_models(eff_cfg)
    return {
        "ok": ok,
        "mode": str((eff_cfg.get("ai") or {}).get("mode") or "gemini"),
        "models": models,
        "message": msg,
    }


@app.post("/api/settings/test-ai")
def api_test_ai(payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    eff_cfg = _build_effective_ai_cfg(cfg, payload)
    adaptive = models_api.is_adaptive_model_enabled(eff_cfg)
    client = models_api.get_ai_client(eff_cfg)
    ok, msg = client.test_connection()
    cap_model = ""
    if ok and adaptive:
        cap_client, _ = models_api.get_capable_subtitle_ai_client(eff_cfg)
        cap_model = str(getattr(cap_client, "model", "") or client.model)
        if cap_model and cap_model != client.model:
            eco_p = models_api.get_model_pricing(client.model)
            cap_p = models_api.get_model_pricing(cap_model)
            msg = (
                f"自适应性价比模型实测通过：常规轻量任务使用 {client.model}（{eco_p['hint']}），"
                f"字幕精校/复杂任务自动升档 {cap_model}（{cap_p['hint']}）"
            )
        else:
            msg = f"自适应性价比模型实测通过：{msg}"
    if ok and getattr(client, "provider_name", "") == "gemini":
        msg = f"{msg} · 已自动联动 Lyria 音乐生成与多模态音频分析 API"
    return {
        "ok": ok,
        "message": msg,
        "adaptive_model": adaptive,
        "economy_model": str(getattr(client, "model", "") or ""),
        "capable_model": cap_model or str(getattr(client, "model", "") or ""),
    }


@app.post("/api/settings/import-from-kongying")
def api_import_from_kongying() -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    res = kongying_bridge.read_kongying_ai_config()
    if not res.get("found"):
        raise HTTPException(status_code=404, detail="本机未找到空影配置 (~/.cosmos-mediavault/config.json)")
    updates: dict[str, Any] = {"ai": res["ai"]}
    ap: dict[str, Any] = {}
    if res.get("freesound_api_key"):
        ap["freesound_api_key"] = res["freesound_api_key"]
    if res.get("jamendo_client_id"):
        ap["jamendo_client_id"] = res["jamendo_client_id"]
    if ap:
        updates["audio_plugin"] = ap
    overrides = db.get_setting(main_conn, "runtime_overrides", {}) or {}
    db.set_setting(main_conn, "runtime_overrides", config.deep_merge(overrides, updates))
    config.save_config_updates(updates)
    return {"ok": True, "message": "已从本机空影配置导入 AI 与检索密钥", "settings": api_get_settings()}


# ======================================================================
# Local Media Probe, Stream (HTTP 206), Waveform & Upload
# ======================================================================


@app.get("/api/media/stream")
def api_media_stream(request: Request, path: str = Query(...)) -> Response:
    _, _, cfg = _get_conns()
    if not config.is_allowed_local_media_path(path, cfg):
        raise HTTPException(status_code=403, detail="路径不在允许的本地媒体目录范围内")
    return _range_file_response(Path(path), request)


@app.post("/api/media/probe")
def api_media_probe(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    raw_path = str(payload.get("path") or "").strip()
    if not raw_path:
        raise HTTPException(status_code=400, detail="缺少视频路径")
    if not config.is_allowed_local_media_path(raw_path, cfg):
        raise HTTPException(status_code=403, detail="路径访问受限")
    p = Path(raw_path)
    if not p.is_file():
        raise HTTPException(status_code=404, detail="视频文件不存在")

    ffprobe = config.resolve_ffmpeg_bin("ffprobe")
    pr = subprocess.run(
        [
            ffprobe, "-v", "error",
            "-show_entries", "format=duration,size,bit_rate:stream=codec_type,codec_name,width,height,r_frame_rate,avg_frame_rate,channels,sample_rate",
            "-of", "json", str(p),
        ],
        capture_output=True,
        text=True,
        timeout=25,
    )
    if pr.returncode != 0:
        raise HTTPException(status_code=400, detail=f"ffprobe 解析失败: {pr.stderr[:240]}")

    info = json.loads(pr.stdout or "{}")
    fmt = info.get("format") or {}
    streams = info.get("streams") or []
    vs = next((s for s in streams if s.get("codec_type") == "video"), {})
    aus = next((s for s in streams if s.get("codec_type") == "audio"), None)

    def _parse_fps(raw_r: str) -> float:
        if "/" in str(raw_r):
            a, b = raw_r.split("/", 1)
            try:
                num, den = float(a), float(b)
                return round(num / den, 3) if den > 0 else 30.0
            except Exception:
                return 30.0
        try:
            return round(float(raw_r), 3)
        except Exception:
            return 30.0

    fps = _parse_fps(vs.get("avg_frame_rate") or vs.get("r_frame_rate") or "30/1")
    width = int(vs.get("width") or 0)
    height = int(vs.get("height") or 0)
    dur = float(fmt.get("duration") or 0.0)
    delivery = render_engine.classify_delivery_mode(width, height)

    return {
        "ok": True,
        "path": str(p),
        "filename": p.name,
        "stream_url": f"/api/media/stream?path={quote(str(p))}",
        "duration": round(dur, 3),
        "width": width,
        "height": height,
        "fps": fps,
        "codec": str(vs.get("codec_name") or ""),
        "has_audio": aus is not None,
        "size_bytes": int(fmt.get("size") or p.stat().st_size),
        "delivery": delivery,
    }


@app.post("/api/media/waveform")
def api_media_waveform(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    raw_path = str(payload.get("path") or "").strip()
    bins = max(200, min(8000, int(payload.get("bins") or 4000)))
    if not raw_path or not Path(raw_path).is_file():
        raise HTTPException(status_code=404, detail="媒体文件不存在")
    if not config.is_allowed_local_media_path(raw_path, cfg):
        raise HTTPException(status_code=403, detail="路径访问受限")

    rms_20ms, dur, _ = subtitle_engine.extract_16k_wav_and_rms(cfg, raw_path)
    if not rms_20ms:
        return {"ok": True, "duration": dur, "peaks": [0.0] * bins, "vu_peaks": [], "vu_hop_sec": 0.02, "speech_segments": []}

    # Resample 20ms RMS envelope into `bins` display peaks (0..1)
    n = len(rms_20ms)
    peaks: list[float] = []
    max_rms = max(rms_20ms) or 1.0
    norm_ref = max(max_rms, 3000.0)
    for b in range(bins):
        i0 = int((b * n) / bins)
        i1 = max(i0 + 1, int(((b + 1) * n) / bins))
        pk = max(rms_20ms[i0:i1])
        peaks.append(round(min(1.0, (pk / norm_ref) ** 0.72), 4))

    # High-precision 20ms (50Hz) RMS envelope for real-time stereo VU meter ballistics
    stride = 1 if n <= 90000 else math.ceil(n / 90000)
    vu_hop_sec = round(0.02 * stride, 4)
    vu_peaks: list[float] = []
    for i in range(0, n, stride):
        val = max(rms_20ms[i : i + stride]) if stride > 1 else rms_20ms[i]
        vu_peaks.append(round(min(1.0, (val / norm_ref) ** 0.72), 3))

    # Speech intervals for auto-ducking (adaptive threshold calibrated to clip loudness)
    on_th = max(450.0, norm_ref * 0.06)
    off_th = max(280.0, norm_ref * 0.035)
    speech_segments: list[dict[str, float]] = []
    in_speech = False
    sp_start = 0.0
    for idx, val in enumerate(rms_20ms):
        t = idx * 0.02
        if val >= on_th and not in_speech:
            in_speech = True
            sp_start = t
        elif val < off_th and in_speech:
            in_speech = False
            if t - sp_start >= 0.15:
                speech_segments.append({"start": round(sp_start, 2), "end": round(t, 2)})
    if in_speech and dur - sp_start >= 0.15:
        speech_segments.append({"start": round(sp_start, 2), "end": round(dur, 2)})

    hires_b64, _ = subtitle_engine.extract_100hz_peaks_b64(cfg, raw_path)

    return {
        "ok": True,
        "duration": round(dur, 3),
        "peaks": peaks,
        "vu_peaks": vu_peaks,
        "vu_hop_sec": vu_hop_sec,
        "hires_peaks_b64": hires_b64,
        "hires_hz": 100,
        "speech_segments": packaging.merge_speech_segments(speech_segments, gap_threshold=0.75),
    }


@app.get("/api/audio/hires-peaks")
def api_audio_hires_peaks(path: str = "", audio_id: int = 0) -> dict[str, Any]:
    _, audio_conn, cfg = _get_conns()
    resolved_path: Path | None = None
    if audio_id > 0:
        row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (audio_id,)).fetchone()
        if row:
            resolved_path = audio_vault.resolve_audio_host_path(cfg, dict(row))
    raw_p = path.strip()
    if resolved_path is None and raw_p:
        if not config.is_allowed_local_media_path(raw_p, cfg):
            raise HTTPException(status_code=403, detail="路径访问受限")
        cand = Path(raw_p)
        if cand.is_file():
            resolved_path = cand
    if resolved_path is None or not resolved_path.is_file():
        return {"ok": False, "hires_peaks_b64": "", "hires_hz": 100, "duration": 0.0}
    try:
        b64, dur = subtitle_engine.extract_100hz_peaks_b64(cfg, str(resolved_path))
        return {"ok": True, "hires_peaks_b64": b64, "hires_hz": 100, "duration": round(dur, 3)}
    except Exception:
        return {"ok": False, "hires_peaks_b64": "", "hires_hz": 100, "duration": 0.0}


@app.post("/api/media/import-upload")
async def api_media_import_upload(file: UploadFile = File(...)) -> dict[str, Any]:
    """Store dragged-in video/media cleanly inside ~/.paoying/data/media_imports/ when browser lacks POSIX path."""
    _, _, cfg = _get_conns()
    imports_dir = config.get_data_dir(cfg) / "media_imports"
    imports_dir.mkdir(parents=True, exist_ok=True)
    safe_name = Path(file.filename or f"media_{uuid.uuid4().hex[:6]}.mp4").name
    dest = imports_dir / f"{uuid.uuid4().hex[:6]}_{safe_name}"
    with dest.open("wb") as out:
        while True:
            chunk = await file.read(1024 * 1024)
            if not chunk:
                break
            out.write(chunk)
    return {"ok": True, "path": str(dest), "filename": safe_name}


# ======================================================================
# Subtitles Engine Endpoints (Script Parse, ASR, Enter-Split, Calibrate, SRT)
# ======================================================================


@app.post("/api/subtitles/parse-script")
async def api_subtitles_parse_script(
    file: UploadFile | None = File(default=None),
    path: str = Query(default=""),
) -> dict[str, Any]:
    if file is not None:
        content = await file.read()
        return subtitle_engine.parse_script_bytes(file.filename or "script.txt", content)
    if path and Path(path).is_file():
        p = Path(path)
        return subtitle_engine.parse_script_bytes(p.name, p.read_bytes())
    raise HTTPException(status_code=400, detail="请提供逐字稿文件 (.docx / .txt / .md / .srt)")


@app.get("/api/subtitles/model-status")
def api_subtitles_model_status() -> dict[str, Any]:
    return {"ok": True, **subtitle_engine.get_asr_model_status()}


@app.post("/api/subtitles/install-model")
def api_subtitles_install_model(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    model_id = str((payload or {}).get("model_id") or "mlx-community/whisper-small-mlx").strip()
    return {"ok": True, **subtitle_engine.start_asr_model_install(model_id=model_id)}


@app.get("/api/subtitles/install-status")
def api_subtitles_install_status() -> dict[str, Any]:
    return {"ok": True, **subtitle_engine.get_asr_model_install_status()}


@app.post("/api/subtitles/transcribe")
def api_subtitles_transcribe(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    video_path = str(payload.get("video_path") or "").strip()
    if not video_path or not Path(video_path).is_file():
        raise HTTPException(status_code=400, detail="请先挂载本地视频后再智能识别字幕")
    script_text = str(payload.get("script_text") or "")
    fps = float(payload.get("fps") or 30.0)
    output_language = str(payload.get("output_language") or "zh-Hans")
    ai_proofread = bool(payload.get("ai_proofread", True))
    return subtitle_engine.start_transcribe_job(
        cfg,
        video_path=video_path,
        script_text=script_text,
        fps=fps,
        output_language=output_language,
        ai_proofread=ai_proofread,
    )


@app.post("/api/subtitles/cancel/{job_id}")
def api_subtitles_cancel(job_id: str) -> dict[str, Any]:
    return {"ok": True, **subtitle_engine.cancel_transcribe_job(job_id)}


@app.post("/api/subtitles/proofread-script")
def api_subtitles_proofread_script(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    cues = payload.get("cues") if isinstance(payload.get("cues"), list) else []
    script_text = str(payload.get("script_text") or "")
    use_ai = bool(payload.get("use_ai", True))
    video_path = str(payload.get("video_path") or "").strip()
    fps = float(payload.get("fps") or 30.0)
    resegment = bool(payload.get("resegment", True))
    if not cues:
        raise HTTPException(status_code=400, detail="当前没有可精校的字幕条目")
    if not script_text.strip() and not use_ai:
        raise HTTPException(status_code=400, detail="未挂载逐字稿时需开启 AI 语义精校")
    return subtitle_engine.proofread_cues_with_script(
        cfg,
        cues,
        script_text=script_text,
        use_ai=use_ai,
        video_path=video_path,
        fps=fps,
        resegment=resegment,
    )


@app.post("/api/subtitles/translate")
def api_subtitles_translate(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    cues = payload.get("cues") if isinstance(payload.get("cues"), list) else []
    target_lang = str(payload.get("target_lang") or "en").strip()
    if not cues:
        raise HTTPException(status_code=400, detail="当前没有可翻译的字幕条目")
    try:
        translated = subtitle_engine.translate_cues_with_llm(cfg, cues, target_lang)
        return {"ok": True, "cues": translated, "target_lang": target_lang}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"AI 翻译字幕失败：{exc}")


@app.get("/api/subtitles/job/{job_id}")
def api_subtitles_job_status(job_id: str) -> dict[str, Any]:
    st = subtitle_engine.get_transcribe_job(job_id)
    if st is None:
        raise HTTPException(status_code=404, detail="字幕识别任务不存在")
    return st


@app.post("/api/subtitles/split")
def api_subtitles_split(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    cue = payload.get("cue")
    split_index = int(payload.get("split_index") or 0)
    video_path = str(payload.get("video_path") or "")
    fps = float(payload.get("fps") or 30.0)
    if not isinstance(cue, dict):
        raise HTTPException(status_code=400, detail="缺少字幕条目")
    try:
        pair = subtitle_engine.split_subtitle_cue(cfg, cue, split_index, video_path=video_path, fps=fps)
        return {"ok": True, "cues": pair}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/subtitles/recalibrate")
def api_subtitles_recalibrate(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    cues = payload.get("cues") if isinstance(payload.get("cues"), list) else []
    video_path = str(payload.get("video_path") or "").strip()
    fps = float(payload.get("fps") or 30.0)
    if not video_path or not Path(video_path).is_file():
        raise HTTPException(status_code=400, detail="需要本地视频路径才能做波形校准")
    rms, dur, _ = subtitle_engine.extract_16k_wav_and_rms(cfg, video_path)
    out = subtitle_engine.calibrate_cues_to_waveform(cues, rms, dur, fps=fps)
    return {"ok": True, "cues": out}


@app.post("/api/subtitles/import-srt")
def api_subtitles_import_srt(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    srt_text = str(payload.get("srt_text") or "")
    script_text = str(payload.get("script_text") or "")
    video_path = str(payload.get("video_path") or "").strip()
    fps = float(payload.get("fps") or 30.0)
    cues = subtitle_engine.parse_srt_text(srt_text)
    if script_text.strip() and cues:
        # Clean typography and apply script homophone fixes per cue
        for c in cues:
            c["text"] = subtitle_engine.strip_cn_punct(c["text"])
    if video_path and Path(video_path).is_file() and bool(payload.get("calibrate", False)):
        rms, dur, _ = subtitle_engine.extract_16k_wav_and_rms(cfg, video_path)
        cues = subtitle_engine.calibrate_cues_to_waveform(cues, rms, dur, fps=fps)
    return {"ok": True, "cues": cues, "count": len(cues)}


@app.get("/api/subtitles/learned-rules")
def api_subtitles_learned_rules() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, "rules": subtitle_engine.load_learned_subtitle_rules(cfg)}


@app.post("/api/subtitles/export-srt")
def api_subtitles_export_srt(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    cues = payload.get("cues") if isinstance(payload.get("cues"), list) else []
    fps = float(payload.get("fps") or 30.0)
    video_path = str(payload.get("video_path") or "").strip()
    name = packaging.sanitize_cn_title(str(payload.get("project_name") or "泡影字幕"), fallback="泡影字幕")
    ver = int(payload.get("version") or 1)
    srt_content = subtitle_engine.build_srt_text(cues, fps=fps)
    out_path = str(payload.get("output_path") or "").strip()
    if out_path:
        p = Path(out_path).expanduser()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(srt_content, encoding="utf-8")
    if video_path and cues:
        subtitle_engine.review_subtitle_corrections(cfg, video_path, cues, async_mode=True)
    return {
        "ok": True,
        "filename": f"{name}_v{ver}.srt",
        "srt": srt_content,
        "output_path": out_path,
    }


@app.post("/api/subtitles/save-srt")
def api_subtitles_save_srt(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    cues = payload.get("cues") if isinstance(payload.get("cues"), list) else []
    fps = float(payload.get("fps") or 30.0)
    video_path = str(payload.get("video_path") or "").strip()
    save_path = str(payload.get("save_path") or payload.get("output_path") or "").strip()
    if not save_path:
        raise HTTPException(status_code=400, detail="请指定 SRT 字幕保存路径")
    srt_content = subtitle_engine.build_srt_text(cues, fps=fps)
    p = Path(save_path).expanduser().resolve()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(srt_content, encoding="utf-8")
    if video_path and cues:
        subtitle_engine.review_subtitle_corrections(cfg, video_path, cues, async_mode=True)
    return {"ok": True, "file_path": str(p), "filename": p.name, "srt": srt_content}


@app.post("/api/subtitles/save-srt-batch")
def api_subtitles_save_srt_batch(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    tracks = payload.get("tracks") if isinstance(payload.get("tracks"), list) else []
    if not tracks:
        raise HTTPException(status_code=400, detail="请至少选择一条字幕轨道")
    fps = float(payload.get("fps") or 30.0)
    video_path = str(payload.get("video_path") or "").strip()
    output_dir_raw = str(payload.get("output_dir") or "").strip()
    if not output_dir_raw:
        raise HTTPException(status_code=400, detail="请指定 SRT 字幕导出目录")
    out_dir = Path(output_dir_raw).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    proj_raw = str(payload.get("project_name") or "").strip()
    safe_proj = re.sub(r'[\\/:*?"<>|]+', "_", proj_raw).strip()

    written_files: list[str] = []
    used_names: set[str] = set()
    primary_cues: list[dict[str, Any]] = []
    for idx, tr in enumerate(tracks):
        if not isinstance(tr, dict):
            continue
        t_name_raw = str(tr.get("name") or f"字幕轨_{idx + 1}").strip()
        safe_track = re.sub(r'[\\/:*?"<>|]+', "_", t_name_raw).strip() or f"字幕轨_{idx + 1}"
        base_stem = f"{safe_proj}_{safe_track}" if safe_proj else safe_track
        cand_name = f"{base_stem}.srt"
        suffix_idx = 2
        while cand_name.lower() in used_names:
            cand_name = f"{base_stem}_{suffix_idx}.srt"
            suffix_idx += 1
        used_names.add(cand_name.lower())

        cues = tr.get("cues") if isinstance(tr.get("cues"), list) else []
        if idx == 0 and cues:
            primary_cues = cues
        srt_content = subtitle_engine.build_srt_text(cues, fps=fps)
        fp = out_dir / cand_name
        fp.write_text(srt_content, encoding="utf-8")
        written_files.append(str(fp))

    if not written_files:
        raise HTTPException(status_code=400, detail="所选字幕轨道均无效，未能写入 SRT 文件")
    if video_path and primary_cues:
        subtitle_engine.review_subtitle_corrections(cfg, video_path, primary_cues, async_mode=True)
    return {"ok": True, "files": written_files, "output_dir": str(out_dir)}


# ======================================================================
# Kongying Extension Bridge (Auto-Activated Audio & Video Libraries)
# ======================================================================


@app.get("/api/kongying/status")
def api_kongying_status() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, "kongying": kongying_bridge.detect_kongying_extension(cfg)}


@app.get("/api/kongying/videos")
def api_kongying_videos(q: str = "", category: str = "", tag: str = "", media_type: str = "", limit: int = 60) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return kongying_bridge.list_kongying_videos(cfg, query=q, category=category, tag=tag, media_type=media_type, limit=limit)


@app.get("/api/kongying/audio")
def api_kongying_audio(q: str = "", kind: str = "all", category: str = "all", limit: int = 60) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return kongying_bridge.list_kongying_audio(cfg, query=q, kind=kind, category=category, limit=limit)


@app.post("/api/kongying/bind-app")
def api_kongying_bind_app(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, _, cfg = _get_conns()
    app_path = str(payload.get("app_path") or "").strip()
    if not app_path:
        raise HTTPException(status_code=400, detail="请选择空影应用程序 (.app)")
    try:
        res = kongying_bridge.launch_and_bind_kongying_app(cfg, app_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))

    ky_update: dict[str, Any] = {"app_path": res["app_path"]}
    if res.get("endpoint_url"):
        ky_update["endpoint_url"] = res["endpoint_url"]
    updates = {"kongying": ky_update}
    overrides = db.get_setting(main_conn, "runtime_overrides", {}) or {}
    db.set_setting(main_conn, "runtime_overrides", config.deep_merge(overrides, updates))
    config.save_config_updates(updates)
    return res


@app.post("/api/kongying/download-installer/start")
def api_kongying_dl_start() -> dict[str, Any]:
    return kongying_bridge.start_kongying_dmg_download()


@app.get("/api/kongying/download-installer/status")
def api_kongying_dl_status() -> dict[str, Any]:
    return kongying_bridge.get_kongying_dmg_download_status()


# ======================================================================
# Audio Vault, Online Search & AI Music (Merged with Kongying Audio Extension)
# ======================================================================


@app.get("/api/audio/bootstrap")
def api_audio_bootstrap(scope: str = "all") -> dict[str, Any]:
    _, audio_conn, cfg = _get_conns()
    data = audio_vault.get_audio_bootstrap_data(audio_conn, cfg, scope_mode=scope)
    data["kongying"] = kongying_bridge.detect_kongying_extension(cfg)
    return data


@app.get("/api/audio/assets")
def api_audio_assets(
    q: str = "",
    kind: str = "",
    category: str = "",
    sort: str = "newest",
    page: int = 1,
    page_size: int = 36,
    include_kongying: bool = True,
) -> dict[str, Any]:
    _, audio_conn, cfg = _get_conns()
    res = audio_vault.search_audio_assets(
        audio_conn, cfg, q=q, audio_kind=kind, category=category, sort=sort, page=page, page_size=page_size
    )
    items = list(res.get("items") or [])
    for it in items:
        it["stream_url"] = f"/api/audio/stream/{it['id']}"
        if not it.get("mac_path"):
            it["mac_path"] = audio_vault.resolve_audio_mac_path(cfg, it)
    if include_kongying and page == 1:
        ky_audio = kongying_bridge.list_kongying_audio(cfg, query=q, kind=kind or "all", category=category or "all", limit=36)
        items.extend(ky_audio.get("items") or [])
    res["items"] = items
    return res


@app.get("/api/audio/stream/{audio_id}")
def api_audio_stream(audio_id: int, request: Request) -> Response:
    _, audio_conn, cfg = _get_conns()
    row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (audio_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="音频素材不存在")
    p = audio_vault.resolve_audio_host_path(cfg, dict(row))
    if not p or not p.is_file():
        raise HTTPException(status_code=404, detail="音频文件缺失")
    return _range_file_response(p, request)


@app.post("/api/audio/import-paths")
def api_audio_import_paths(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    paths = [str(p) for p in (payload.get("paths") or []) if str(p).strip()]
    if not paths:
        raise HTTPException(status_code=400, detail="请至少选择一个音频文件或文件夹")
    return audio_vault.import_local_audio_files(audio_conn, cfg, paths, main_conn=main_conn)


@app.delete("/api/audio/item/{audio_id}")
def api_audio_delete_item(audio_id: int) -> dict[str, Any]:
    _, audio_conn, cfg = _get_conns()
    res = audio_vault.delete_local_audio_item(audio_conn, cfg, audio_id)
    if not res.get("ok"):
        raise HTTPException(status_code=404, detail=str(res.get("detail") or "音频素材不存在"))
    return res


@app.post("/api/packaging/project-audio-import")
def api_project_audio_import(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Traditional NLE media import: symlink external audio into project_links without AI renaming or vault polling."""
    import os
    _, _, cfg = _get_conns()
    raw_pid = str(payload.get("project_id") or "default").strip()
    pid = re.sub(r"[^a-zA-Z0-9_-]", "_", raw_pid)[:64] or "default"
    paths = [str(p).strip() for p in (payload.get("paths") or []) if str(p).strip()]
    if not paths:
        raise HTTPException(status_code=400, detail="请至少选择一个音频文件或文件夹")

    links_root = (config.get_data_dir(cfg) / "project_links" / pid).resolve()
    links_root.mkdir(parents=True, exist_ok=True)
    audio_exts = set(audio_vault.AUDIO_EXTENSIONS)

    candidates: list[Path] = []
    for rp in paths:
        cand = Path(rp).expanduser()
        if cand.is_dir():
            for child in sorted(cand.rglob("*")):
                if child.is_file() and child.suffix.lower() in audio_exts:
                    candidates.append(child)
        elif cand.is_file() and cand.suffix.lower() in audio_exts:
            candidates.append(cand)

    items: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for src in candidates:
        try:
            real_src = src.resolve()
            probe = audio_vault.probe_audio_metadata_and_peaks(real_src, bins=96)
            aid = f"pa_{uuid.uuid4().hex[:8]}"
            link_name = f"{aid}_{src.name}"
            link_path = (links_root / link_name).resolve()
            if link_path.is_symlink() or link_path.exists():
                link_path.unlink(missing_ok=True)
            os.symlink(str(real_src), str(link_path))
            items.append({
                "id": aid,
                "filename": src.name,
                "mac_path": str(link_path),
                "source_path": str(real_src),
                "symlink_path": str(link_path),
                "stream_url": f"/api/media/stream?path={quote(str(real_src))}",
                "duration": float(probe.get("duration") or 0.0),
                "waveform_peaks": probe.get("waveform_peaks") or [],
            })
        except Exception as exc:
            errors.append({"path": str(src), "error": str(exc)})
    return {"ok": True, "items": items, "errors": errors}


@app.delete("/api/packaging/project-audio-link")
def api_project_audio_unlink(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    raw_link = str(payload.get("symlink_path") or "").strip()
    if not raw_link:
        raise HTTPException(status_code=400, detail="缺少软链接路径")
    links_base = (config.get_data_dir(cfg) / "project_links").resolve()
    target = Path(raw_link).expanduser()
    # Validate parent without resolving symlink target itself
    try:
        resolved_parent = target.parent.resolve()
    except OSError:
        resolved_parent = target.parent
    if links_base != resolved_parent and links_base not in resolved_parent.parents:
        raise HTTPException(status_code=403, detail="仅允许移除工程符号链接目录下的链接")
    if target.is_symlink() or target.is_file():
        target.unlink(missing_ok=True)
    return {"ok": True, "unlinked": True}


@app.get("/api/audio/online/search")
def api_audio_online_search(q: str, kind: str = "") -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    return audio_vault.search_online_opensource_audio(audio_conn, cfg, query=q, audio_kind=kind, main_conn=main_conn)


@app.get("/api/audio/online/preview")
def api_audio_online_preview(url: str) -> Response:
    safe_url = audio_vault.validate_online_audio_url(url)
    cache_audio, cache_meta = audio_vault.get_online_preview_cache_paths(safe_url)
    if cache_audio.is_file() and cache_audio.stat().st_size > 256:
        ct = "audio/mpeg"
        if cache_meta.is_file():
            try:
                ct = json.loads(cache_meta.read_text(encoding="utf-8")).get("content_type") or ct
            except Exception:
                pass
        return FileResponse(str(cache_audio), media_type=ct)
    with httpx.Client(timeout=20.0, follow_redirects=True) as client:
        r = client.get(safe_url, headers={"User-Agent": "PaoyingAudioStudio/0.1"})
        if r.status_code != 200:
            raise HTTPException(status_code=502, detail="开源音频预览流加载失败")
        ct = r.headers.get("content-type") or "audio/mpeg"
        cache_audio.parent.mkdir(parents=True, exist_ok=True)
        cache_audio.write_bytes(r.content)
        cache_meta.write_text(json.dumps({"content_type": ct}), encoding="utf-8")
        audio_vault.prune_online_preview_cache()
        return Response(content=r.content, media_type=ct)


@app.get("/api/audio/online/waveform")
def api_audio_online_waveform(url: str, bins: int = 96) -> dict[str, Any]:
    return {"ok": True, "peaks": audio_vault.fetch_openverse_waveform_peaks(url, bins=bins)}


@app.post("/api/audio/online/download/start")
def api_audio_online_download_start(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return audio_vault.start_online_download_task(cfg, payload)


@app.get("/api/audio/online/download/status/{task_id}")
def api_audio_online_download_status(task_id: str) -> dict[str, Any]:
    return audio_vault.get_online_download_task_status(task_id)


@app.post("/api/audio/online/download/cancel/{task_id}")
def api_audio_online_download_cancel(task_id: str) -> dict[str, Any]:
    return audio_vault.cancel_online_download_task(task_id)


@app.get("/api/audio/online/favorites")
def api_audio_online_favorites() -> dict[str, Any]:
    _, audio_conn, _ = _get_conns()
    return {"ok": True, "keys": audio_vault.list_online_favorite_keys(audio_conn)}


@app.post("/api/audio/online/favorite")
def api_audio_online_favorite(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    return audio_vault.favorite_online_audio_sync(audio_conn, main_conn, cfg, payload)


@app.delete("/api/audio/online/favorite")
def api_audio_online_unfavorite(
    provider: str = Query(default=""),
    online_id: str = Query(default=""),
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    _, audio_conn, cfg = _get_conns()
    prov = (provider or (payload or {}).get("provider") or "openverse").strip()
    oid = (online_id or (payload or {}).get("online_id") or "").strip()
    if not oid:
        raise HTTPException(status_code=400, detail="缺少 online_id")
    return audio_vault.unfavorite_online_audio(audio_conn, cfg, prov, oid)


@app.post("/api/audio/ingest-to-vault")
def api_audio_ingest_to_vault(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    try:
        return audio_vault.ingest_audio_to_master_vault(audio_conn, main_conn, cfg, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"入库失败：{exc}")


@app.post("/api/audio/scan-vault")
def api_audio_scan_vault(max_files: int = Query(default=300, ge=1, le=2000)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return audio_vault.start_audio_vault_scan_task(cfg, max_files=max_files)


@app.get("/api/audio/scan-status")
def api_audio_scan_status() -> dict[str, Any]:
    return audio_vault.get_audio_vault_scan_status()


@app.post("/api/packaging/ai/quick-generate")
def api_packaging_ai_quick_generate(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="请描述想要的配乐风格或情绪")
    res = audio_vault.generate_music_with_lyria(
        audio_conn,
        cfg,
        prompt=prompt,
        title_cn=str(payload.get("title_cn") or ""),
        category=str(payload.get("category") or "舒缓治愈"),
        duration_mode=str(payload.get("duration_mode") or "clip_30s"),
        instrumental=bool(payload.get("instrumental", True)),
        save_to_vault=False,
        main_conn=main_conn,
    )
    if res.get("draft_id"):
        res["stream_url"] = f"/api/audio/ai/draft/{res['draft_id']}/stream"
    return res


@app.get("/api/audio/ai/draft/{draft_id}/stream")
def api_audio_draft_stream(draft_id: str, request: Request) -> Response:
    _, _, cfg = _get_conns()
    _, fp = audio_vault.load_ai_draft(draft_id, cfg=cfg)
    return _range_file_response(fp, request)


@app.post("/api/packaging/ai/draft/{draft_id}/stage-cache")
def api_packaging_stage_draft(draft_id: str) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return packaging.stage_draft_to_packaging_cache(cfg, draft_id)


@app.get("/api/packaging/cache-audio/{filename}")
def api_packaging_cache_audio(filename: str, request: Request) -> Response:
    _, _, cfg = _get_conns()
    p = Path(packaging.resolve_packaging_cache_mac_path(cfg, filename))
    return _range_file_response(p, request)


@app.get("/api/audio/cache/stats")
def api_audio_cache_stats() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    stats = audio_vault.get_ai_ephemeral_cache_stats(cfg=cfg)
    stats["packaging_cache"] = packaging.get_packaging_ai_cache_stats(cfg)
    return stats


@app.post("/api/audio/cache/clear")
def api_audio_cache_clear() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    r1 = audio_vault.sweep_ai_ephemeral_caches(force_all=True, cfg=cfg)
    r2 = packaging.cleanup_packaging_ai_cache(cfg, force_all=True)
    return {"ok": True, "ephemeral": r1, "packaging": r2}


@app.get("/api/cache/stats")
def api_cache_stats() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, **packaging.get_all_cache_stats(cfg)}


@app.post("/api/cache/clear")
def api_cache_clear(bucket: str = "all", payload: dict[str, Any] | None = Body(default=None)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    b = str((payload or {}).get("bucket") or bucket or "all").strip()
    r1 = {"removed_files": 0, "freed_bytes": 0}
    if b in ("all", "ephemeral"):
        r1 = audio_vault.sweep_ai_ephemeral_caches(force_all=True, cfg=cfg)
    r2 = packaging.cleanup_all_caches(cfg, force_all=True, bucket=b)
    return {"ok": True, "ephemeral": r1, **r2}


# ======================================================================
# Global Reusable Clip Stash Bin (素材夹)
# ======================================================================
_STASH_LOCK = threading.Lock()


def _stash_bin_path(cfg: dict[str, Any]) -> Path:
    p = config.get_data_dir(cfg) / "stash_bin.json"
    return p


def _read_stash_items(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    p = _stash_bin_path(cfg)
    if not p.is_file():
        return []
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def _enrich_stash_item(it: dict[str, Any]) -> dict[str, Any]:
    out = dict(it)
    data = out.get("data")
    if out.get("kind") == "webcode" and isinstance(data, dict) and data.get("html"):
        upgraded = webcode_library.ensure_seek_postmessage_bridge(str(data["html"]))
        data = dict(data)
        data["html"] = upgraded
        out["data"] = data
        out["compact_preview_html"] = webcode_library.render_compact_preview_html(
            "custom",
            str(out.get("title") or data.get("title") or "案例演示"),
            str(data.get("subtitle") or ""),
            custom_html=upgraded,
        )
    return out


def _enrich_stash_items(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [_enrich_stash_item(x) for x in items]


def _write_stash_items(cfg: dict[str, Any], items: list[dict[str, Any]]) -> None:
    p = _stash_bin_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(items[:80], ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(p)


def _stash_tags_path(cfg: dict[str, Any]) -> Path:
    return config.get_data_dir(cfg) / "stash_tags.json"


def _default_stash_tags() -> list[dict[str, Any]]:
    return [{"id": 1, "name": "1号"}, {"id": 2, "name": "2号"}]


def _read_stash_tags(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    p = _stash_tags_path(cfg)
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(raw, list) and len(raw) >= 1:
                out = []
                for row in raw[:12]:
                    if isinstance(row, dict) and str(row.get("name") or "").strip():
                        out.append({"id": int(row.get("id") or (len(out) + 1)), "name": str(row["name"]).strip()[:20]})
                if out:
                    return out
        except Exception:
            pass
    return _default_stash_tags()


@app.get("/api/stash")
def api_stash_list() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    with _STASH_LOCK:
        return {"ok": True, "items": _enrich_stash_items(_read_stash_items(cfg)), "tags": _read_stash_tags(cfg)}


@app.put("/api/stash/tags")
def api_stash_save_tags(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    raw = payload.get("tags") if isinstance(payload, dict) else None
    if not isinstance(raw, list) or not raw:
        raise HTTPException(status_code=400, detail="标签列表不能为空")
    clean: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for row in raw[:12]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()[:20]
        if not name:
            continue
        tid = int(row.get("id") or (len(clean) + 1))
        if tid in seen_ids:
            continue
        seen_ids.add(tid)
        clean.append({"id": tid, "name": name})
    if not clean:
        clean = _default_stash_tags()
    with _STASH_LOCK:
        p = _stash_tags_path(cfg)
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(clean, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
        return {"ok": True, "tags": clean}


@app.delete("/api/stash")
def api_stash_clear_all() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    with _STASH_LOCK:
        _write_stash_items(cfg, [])
        return {"ok": True, "items": []}


@app.post("/api/stash")
def api_stash_add(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    item = dict(payload or {})
    if not item.get("kind") or not isinstance(item.get("data"), dict):
        raise HTTPException(status_code=400, detail="素材夹数据格式无效")
    sid = str(item.get("id") or f"stash_{uuid.uuid4().hex[:8]}")
    item["id"] = sid
    item.setdefault("created_at", time.time())
    with _STASH_LOCK:
        cur = [x for x in _read_stash_items(cfg) if str(x.get("id") or "") != sid]
        cur.insert(0, item)
        _write_stash_items(cfg, cur)
        return {"ok": True, "item": _enrich_stash_item(item), "items": _enrich_stash_items(cur[:80])}


@app.delete("/api/stash/{stash_id}")
def api_stash_delete(stash_id: str) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    with _STASH_LOCK:
        cur = [x for x in _read_stash_items(cfg) if str(x.get("id") or "") != stash_id]
        _write_stash_items(cfg, cur)
        return {"ok": True, "items": _enrich_stash_items(cur[:80])}


@app.patch("/api/stash/{stash_id}")
def api_stash_patch(stash_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    with _STASH_LOCK:
        cur = _read_stash_items(cfg)
        updated = False
        for idx, x in enumerate(cur):
            if str(x.get("id") or "") == stash_id:
                cp = dict(x)
                if "tag" in payload:
                    try:
                        cp["tag"] = max(1, min(12, int(payload["tag"])))
                    except Exception:
                        cp["tag"] = 1
                if "title" in payload and str(payload["title"]).strip():
                    cp["title"] = str(payload["title"]).strip()
                cur[idx] = cp
                updated = True
                break
        if updated:
            _write_stash_items(cfg, cur)
        return {"ok": updated, "items": _enrich_stash_items(cur[:80])}


# ======================================================================
# Sticker Library (贴图库：OpenMoji / Noto Animated Emoji / Giphy / Gemini AI)
# ======================================================================


@app.get("/api/stickers/search")
def api_stickers_search(
    q: str = "",
    source: str = "noto",
    category: str = "all",
    limit: int = 60,
) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return sticker_vault.search_stickers(cfg, q=q, source=source, category=category, limit=limit)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/stickers/fetch")
def api_stickers_fetch(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        res = sticker_vault.fetch_and_cache_sticker(
            cfg,
            sticker_id=str(payload.get("id") or ""),
            asset_url=str(payload.get("asset_url") or payload.get("url") or ""),
            title=str(payload.get("title") or ""),
            fmt=str(payload.get("format") or ""),
            source=str(payload.get("source") or "online"),
            category=str(payload.get("category") or "objects"),
        )
        try:
            seq = overlay_renderer.prepare_sticker_png_sequence(cfg, res["id"], res["mac_path"])
            res["seq_frames"] = seq.get("frame_urls") or []
            res["seq_fps"] = seq.get("fps") or 1.0
            res["seq_frame_count"] = seq.get("frame_count") or 1
        except Exception:
            res["seq_frames"] = []
            res["seq_fps"] = 1.0
            res["seq_frame_count"] = 0
        return res
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=str(exc))


@app.post("/api/stickers/prepare-sequence")
def api_stickers_prepare_sequence(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        src_path = overlay_renderer._resolve_sticker_source_path(cfg, payload)
        sid = str(payload.get("sticker_id") or payload.get("id") or src_path.stem)
        return overlay_renderer.prepare_sticker_png_sequence(cfg, sid, src_path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/stickers/seq/{sticker_id}/{filename}")
def api_stickers_seq_frame(sticker_id: str, filename: str) -> Response:
    _, _, cfg = _get_conns()
    try:
        fp = overlay_renderer.resolve_sticker_seq_frame(cfg, sticker_id, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    return FileResponse(fp, media_type="image/png", headers={"Cache-Control": "public, max-age=604800"})


@app.get("/api/stickers/favorites")
def api_stickers_favorites() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, "items": sticker_vault.list_favorites(cfg)}


@app.post("/api/stickers/favorite")
def api_stickers_favorite_add(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return sticker_vault.add_favorite(cfg, payload)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.delete("/api/stickers/favorite")
def api_stickers_favorite_del(
    id: str = Query(default=""),
    payload: dict[str, Any] | None = Body(default=None),
) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    sid = (id or (payload or {}).get("id") or "").strip()
    if not sid:
        raise HTTPException(status_code=400, detail="缺少贴图 id")
    return sticker_vault.remove_favorite(cfg, sid)


@app.post("/api/stickers/ai/generate")
def api_stickers_ai_generate(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return sticker_vault.ai_generate_sticker(
            cfg,
            prompt=str(payload.get("prompt") or ""),
            style_preset=str(payload.get("style_preset") or "3d"),
            model_override=str(payload.get("model") or ""),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/stickers/file/{bucket}/{filename}")
def api_stickers_file(bucket: str, filename: str) -> Response:
    _, _, cfg = _get_conns()
    try:
        fp = sticker_vault.resolve_sticker_file(cfg, bucket, filename)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    ext = fp.suffix.lower()
    mime = {
        ".svg": "image/svg+xml",
        ".gif": "image/gif",
        ".webp": "image/webp",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
    }.get(ext, "application/octet-stream")
    return FileResponse(fp, media_type=mime, headers={"Cache-Control": "public, max-age=604800"})


# ======================================================================
# Packaging AI, Projects, FCPXML Export & Finder / FCP Integration
# ======================================================================


@app.post("/api/packaging/ai/auto-score")
def api_packaging_auto_score(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    return packaging.ai_auto_score_packaging(audio_conn, cfg, payload, main_conn=main_conn)


@app.post("/api/packaging/ai/visual-sfx")
def api_packaging_visual_sfx(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    return packaging.ai_spot_visual_sfx(audio_conn, cfg, payload, main_conn=main_conn)


@app.post("/api/packaging/ai/range-suggest")
def api_packaging_range_suggest(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, audio_conn, cfg = _get_conns()
    try:
        return packaging.ai_suggest_for_range(audio_conn, cfg, payload, main_conn=main_conn)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"局部智能配音失败：{models_api.redact_secrets(str(exc))}")


@app.post("/api/packaging/export-fcpxml")
def api_packaging_export_fcpxml(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        res = packaging.build_packaging_fcpxml(cfg, payload)
        out_dir = config.get_cache_dirs(cfg)["renders"]
        xml_path = out_dir / res["filename"]
        xml_path.write_text(res["fcpxml"], encoding="utf-8")
        srt_path = ""
        if res.get("srt"):
            sp = out_dir / (Path(res["filename"]).stem + ".srt")
            sp.write_text(res["srt"], encoding="utf-8")
            srt_path = str(sp)
        # Prefer the FCPXML archived directly inside the FCP sibling archive folder
        arch_xml = str(res.get("fcpxml_archive_path") or "").strip()
        res["file_path"] = arch_xml if (arch_xml and Path(arch_xml).is_file()) else str(xml_path)
        res["srt_path"] = str(res.get("srt_archive_path") or srt_path)
        v_path_fc = str(payload.get("video_path") or "").strip()
        subs_fc = payload.get("subtitles") if isinstance(payload.get("subtitles"), list) else []
        if v_path_fc and subs_fc and payload.get("include_subtitles", True):
            subtitle_engine.review_subtitle_corrections(cfg, v_path_fc, subs_fc, async_mode=True)
        return {"ok": True, **res}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/system/import-fcp")
def api_system_import_fcp(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    file_path = str(payload.get("file_path") or "").strip()
    if not file_path or not Path(file_path).is_file():
        raise HTTPException(status_code=404, detail="FCPXML 文件不存在")
    res = subprocess.run(["open", "-a", "Final Cut Pro", file_path], capture_output=True, text=True, timeout=10)
    return {"ok": res.returncode == 0, "file_path": file_path, "stderr": res.stderr}


@app.post("/api/system/reveal-finder")
def api_system_reveal_finder(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    file_path = str(payload.get("file_path") or "").strip()
    if not file_path or not Path(file_path).exists():
        raise HTTPException(status_code=404, detail="目标路径不存在")
    subprocess.run(["open", "-R", file_path], capture_output=True, timeout=8)
    return {"ok": True}


@app.post("/api/system/open-url")
def api_system_open_url(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    url = str(payload.get("url") or "").strip()
    if not (url.startswith("https://") or url.startswith("http://")):
        raise HTTPException(status_code=400, detail="仅支持打开 http/https 官方链接")
    subprocess.run(["open", url], capture_output=True, timeout=8)
    return {"ok": True, "url": url}


def _ver_tuple(v: str) -> tuple[int, ...]:
    nums: list[int] = []
    for part in str(v or "").lstrip("vV").split("-")[0].split("."):
        digits = "".join(ch for ch in part if ch.isdigit())
        nums.append(int(digits) if digits else 0)
    while len(nums) < 3:
        nums.append(0)
    return tuple(nums[:3])


@app.get("/api/system/check-update")
def api_system_check_update() -> dict[str, Any]:
    latest_tag = ""
    release_url = "https://github.com/lubuxian/paoying/releases"
    try:
        with httpx.Client(timeout=4.0, follow_redirects=True) as client:
            r = client.get(
                "https://api.github.com/repos/lubuxian/paoying/releases/latest",
                headers={"Accept": "application/vnd.github+json", "User-Agent": "PaoyingDesktop"},
            )
            if r.status_code == 200:
                body = r.json()
                latest_tag = str(body.get("tag_name") or "").lstrip("vV")
                release_url = str(body.get("html_url") or release_url)
    except Exception:
        pass
    if not latest_tag:
        return {
            "ok": True,
            "current_version": APP_VERSION,
            "latest_version": APP_VERSION,
            "has_update": False,
            "release_url": release_url,
            "message": f"当前已是本地最新构建版 v{APP_VERSION}（如网络受限可直接前往 GitHub 查看更新）",
        }
    has_update = _ver_tuple(latest_tag) > _ver_tuple(APP_VERSION)
    return {
        "ok": True,
        "current_version": APP_VERSION,
        "latest_version": latest_tag,
        "has_update": has_update,
        "release_url": release_url,
        "message": f"发现新版本 v{latest_tag}（当前 v{APP_VERSION}）" if has_update else f"当前已是最新版本 v{APP_VERSION}",
    }


@app.get("/api/packaging/projects")
def api_packaging_projects_list() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return packaging.list_packaging_projects(cfg)


@app.get("/api/packaging/projects/{project_id}")
def api_packaging_project_get(project_id: str) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return packaging.get_packaging_project(cfg, project_id)


@app.put("/api/packaging/projects/{project_id}")
def api_packaging_project_put(project_id: str, payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return packaging.save_packaging_project(cfg, project_id, payload)


@app.delete("/api/packaging/projects/{project_id}")
def api_packaging_project_delete(
    project_id: str,
    active_project_id: str = Query(default=""),
) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return packaging.delete_packaging_project(cfg, project_id, active_project_id=active_project_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))


# ======================================================================
# WebCode & Traditional Subtitle Library Presets
# ======================================================================


@app.get("/api/webcode/presets")
def api_webcode_presets() -> dict[str, Any]:
    main_conn, _, cfg = _get_conns()
    return {
        "ok": True,
        "subtitle_presets": webcode_library.get_all_subtitle_presets(main_conn),
        "webcode_templates": webcode_library.get_all_vibecode_presets(main_conn),
        "vibecode_cache": webcode_library.list_vibecode_cache_items(cfg),
    }


@app.get("/api/vibecode/presets")
def api_vibecode_presets_list() -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    return {"ok": True, "items": webcode_library.get_all_vibecode_presets(main_conn)}


@app.post("/api/vibecode/presets")
def api_vibecode_presets_save(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    html = str(payload.get("html") or "").strip()
    if not html:
        raise HTTPException(status_code=400, detail="缺少字幕条代码内容")
    item = webcode_library.save_custom_vibecode_preset(
        main_conn,
        name=str(payload.get("name") or payload.get("title") or "自定义字幕条"),
        title=str(payload.get("title") or "案例演示"),
        subtitle=str(payload.get("subtitle") or ""),
        html=html,
        category=str(payload.get("category") or "自定义"),
    )
    return {"ok": True, "item": item, "items": webcode_library.get_all_vibecode_presets(main_conn)}


@app.delete("/api/vibecode/presets/{preset_id}")
def api_vibecode_presets_delete(preset_id: str) -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    deleted = webcode_library.delete_custom_vibecode_preset(main_conn, preset_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="内置预设不可删除或该预设不存在")
    return {"ok": True, "items": webcode_library.get_all_vibecode_presets(main_conn)}


@app.get("/api/subtitles/presets")
def api_subtitles_presets_list() -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    return {"ok": True, "items": webcode_library.get_all_subtitle_presets(main_conn)}


@app.post("/api/subtitles/presets")
def api_subtitles_presets_save(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    style = payload.get("style")
    if not isinstance(style, dict):
        raise HTTPException(status_code=400, detail="缺少字幕样式配置")
    item = webcode_library.save_custom_subtitle_preset(
        main_conn,
        name=str(payload.get("name") or "自定义字幕样式"),
        style=style,
        badge=str(payload.get("badge") or "自定义"),
        desc=str(payload.get("desc") or ""),
    )
    return {"ok": True, "item": item, "items": webcode_library.get_all_subtitle_presets(main_conn)}


@app.delete("/api/subtitles/presets/{preset_id}")
def api_subtitles_presets_delete(preset_id: str) -> dict[str, Any]:
    main_conn, _, _ = _get_conns()
    deleted = webcode_library.delete_custom_subtitle_preset(main_conn, preset_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="内置样式不可删除或该自定义样式不存在")
    return {"ok": True, "items": webcode_library.get_all_subtitle_presets(main_conn)}


@app.get("/api/title/presets")
def api_title_presets_list() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, "items": webcode_library.get_all_title_presets(cfg)}


@app.post("/api/title/presets")
def api_title_presets_save(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    item = webcode_library.save_title_preset(cfg, payload)
    return {"ok": True, "item": item, "items": webcode_library.get_all_title_presets(cfg)}


@app.delete("/api/title/presets/{preset_id}")
def api_title_presets_delete(preset_id: str) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    deleted = webcode_library.delete_title_preset(cfg, preset_id)
    if not deleted:
        raise HTTPException(status_code=404, detail="内置标题不可删除或该标题预设不存在")
    return {"ok": True, "items": webcode_library.get_all_title_presets(cfg)}


@app.get("/api/vibecode/cache")
def api_vibecode_cache_list() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, "items": webcode_library.list_vibecode_cache_items(cfg)}


@app.delete("/api/vibecode/cache/{item_id}")
def api_vibecode_cache_delete(item_id: str) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    ok = webcode_library.delete_vibecode_cache_item(cfg, item_id)
    if not ok:
        raise HTTPException(status_code=404, detail="缓存条目不存在")
    return {"ok": True, "items": webcode_library.list_vibecode_cache_items(cfg)}


@app.post("/api/webcode/generate")
def api_webcode_generate(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    prompt = str(payload.get("prompt") or "").strip()
    if not prompt:
        raise HTTPException(status_code=400, detail="请描述想要的包装动画效果或文字内容")
    res = webcode_library.generate_custom_webcode(
        cfg,
        prompt=prompt,
        title_text=str(payload.get("title_text") or ""),
        subtitle_text=str(payload.get("subtitle_text") or ""),
        duration_sec=float(payload.get("duration_sec") or 4.0),
        save_cache=bool(payload.get("save_cache", True)),
    )
    return {"ok": True, **res}


@app.get("/api/agent/status")
def api_agent_status() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, **agent_bridge.get_agent_status(cfg)}


@app.post("/api/agent/test")
def api_agent_test(payload: dict[str, Any] = Body(default={})) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    prov = str((payload or {}).get("provider") or "").strip()
    return agent_bridge.test_agent_connection(cfg, provider_override=prov)


@app.get("/api/agent/models")
def api_agent_models(provider: str = "") -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return agent_bridge.list_agent_models(cfg, provider=provider)


@app.post("/api/vibecode/agent-generate")
def api_vibecode_agent_generate(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    prompt = str(payload.get("prompt") or "").strip()
    raw_subs = payload.get("subtitle_lines")
    sub_lines = [str(x).strip() for x in raw_subs if str(x).strip()] if isinstance(raw_subs, list) else []
    if not prompt and not sub_lines:
        raise HTTPException(status_code=400, detail="请框选时间区间或输入字幕包装需求")
    res = agent_bridge.generate_vibecode_with_agent(
        cfg,
        prompt=prompt,
        title_text=str(payload.get("title_text") or ""),
        subtitle_text=str(payload.get("subtitle_text") or ""),
        start_sec=float(payload.get("start_sec") or 0.0),
        end_sec=float(payload.get("end_sec") or 4.0),
        video_path=str(payload.get("video_path") or ""),
        subtitle_lines=sub_lines,
        provider_override=str(payload.get("provider") or ""),
        model_override=str(payload.get("model") or ""),
    )
    return {"ok": True, **res}


@app.post("/api/vibecode/agent-revise")
def api_vibecode_agent_revise(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    prompt = str(payload.get("prompt") or "").strip()
    anno = payload.get("annotation") if isinstance(payload.get("annotation"), dict) else None
    if not prompt and not (anno and anno.get("note")):
        raise HTTPException(status_code=400, detail="请圈选区域或输入修改要求")
    raw_subs = payload.get("subtitle_lines")
    sub_lines = [str(x).strip() for x in raw_subs if str(x).strip()] if isinstance(raw_subs, list) else []
    res = agent_bridge.generate_vibecode_with_agent(
        cfg,
        prompt=prompt or str((anno or {}).get("note") or "局部微调"),
        title_text=str(payload.get("title_text") or ""),
        subtitle_text=str(payload.get("subtitle_text") or ""),
        start_sec=float(payload.get("start_sec") or 0.0),
        end_sec=float(payload.get("end_sec") or 4.0),
        video_path=str(payload.get("video_path") or ""),
        subtitle_lines=sub_lines,
        previous_html=str(payload.get("previous_html") or ""),
        annotation=anno,
        provider_override=str(payload.get("provider") or ""),
        model_override=str(payload.get("model") or ""),
    )
    return {"ok": True, **res}


@app.post("/api/vibecode/upgrade-html")
def api_vibecode_upgrade_html(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    html = str(payload.get("html") or "")
    return {"ok": True, "html": webcode_library.ensure_seek_postmessage_bridge(html)}


# ======================================================================
# Direct Final Video Render (1080p / 4K with Real-Time Progress)
# ======================================================================


@app.post("/api/render/start")
def api_render_start(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return {"ok": True, **render_engine.start_direct_render_job(cfg, payload)}
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/render/status/{job_id}")
def api_render_status(job_id: str) -> dict[str, Any]:
    st = render_engine.get_render_job_status(job_id)
    if st is None:
        raise HTTPException(status_code=404, detail="渲染任务不存在")
    return {"ok": True, **st}


@app.post("/api/render/cancel/{job_id}")
def api_render_cancel(job_id: str) -> dict[str, Any]:
    return {"ok": render_engine.cancel_render_job(job_id)}


@app.post("/api/export/still-frame")
def api_export_still_frame(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return render_engine.export_still_frame(cfg, payload)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/export/audio-stems")
def api_export_audio_stems(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    try:
        return render_engine.export_audio_mix_or_stems(cfg, payload)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# ======================================================================
# Agent-First Open Tool Bus & AI Workbench Chat
# ======================================================================

TOOL_REGISTRY: list[dict[str, Any]] = [
    {"name": "subtitle.transcribe", "desc": "全片智能识别字幕（支持携带逐字稿提高专有名词准确率与精准确句）"},
    {"name": "subtitle.update_style", "desc": "批量修改字幕字体、字号、字距、颜色、描边、投影或安全区位置"},
    {"name": "subtitle.batch_replace", "desc": "全片批量查找替换字幕文本或专有名词纠错"},
    {"name": "subtitle.translate", "desc": "将当前字幕翻译为英文/日文/韩文/繁体中文并输出至字幕轨 2"},
    {"name": "audio.search_library", "desc": "从本地音频库与空影音频库精准检索并推荐匹配当前画面或情绪的配乐/音效"},
    {"name": "audio.ai_generate", "desc": "根据指令调用 AI 创作配乐或音效（自动纳入项目缓存并在回批时归档）"},
    {"name": "audio.range_suggest", "desc": "根据时间轴选区 [I/O] 或 M 标记点上下文，从音库检索或 AI 生成配乐音效"},
    {"name": "audio.auto_duck", "desc": "开启或关闭全局防爆音与人声闪避保护包络"},
    {"name": "webcode.preview_generate", "desc": "调用 VibeCode 引擎生成实时动态字幕条/包装标题卡片，支持先预览再插入时间线或存为预设"},
    {"name": "webcode.insert_clip", "desc": "将生成的 VibeCode 动态字幕条直接插入时间线指定区间"},
    {"name": "timeline.seek", "desc": "将播放头精准跳转到指定时间点（秒）"},
    {"name": "timeline.set_range", "desc": "在时间线设置或清除 I/O 入出点选区"},
    {"name": "timeline.add_markers", "desc": "在时间线一个或多个时间点批量打上标记点 M"},
    {"name": "timeline.add_title", "desc": "在时间线标题轨创建并插入独立概念标题条"},
    {"name": "timeline.insert_audio", "desc": "将音频库或 AI 配乐直接贴入时间线指定区间（支持同时设定增益与淡入淡出）"},
    {"name": "timeline.update_audio_clips", "desc": "批量调整选中或指定类型音频片段的音量增益(dB)、淡入淡出、静音或人声闪避开关"},
    {"name": "timeline.delete_clips", "desc": "删除当前选中或指定 ID 的时间线片段"},
    {"name": "timeline.trim_or_move_clip", "desc": "移动或修剪指定或选中片段的起止时间"},
    {"name": "timeline.set_mixer", "desc": "调节原片人声/音乐/音效母线推子音量或轨道静音/独奏状态"},
    {"name": "ui.switch_tab", "desc": "切换检查器视图（AI 工作台/字幕/标题/文本/变换/声音）"},
    {"name": "ui.open_library", "desc": "打开并切换到左侧资产/音频/贴图/字幕/标题/Vibe 素材库"},
    {"name": "export.fcpxml", "desc": "一键生成 FCPXML 回批到 Final Cut Pro"},
    {"name": "export.render", "desc": "打开导出弹窗或直接导出成片 MP4"},
    {"name": "export.srt", "desc": "打开或导出 SRT 字幕文件"},
]


@app.get("/api/tools/list")
def api_tools_list() -> dict[str, Any]:
    return {"ok": True, "tools": TOOL_REGISTRY}


@app.post("/api/tools/call")
def api_tools_call(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    tool_name = str(payload.get("tool") or "").strip()
    args = payload.get("args") if isinstance(payload.get("args"), dict) else {}
    if tool_name == "subtitle.transcribe":
        vpath = str(args.get("video_path") or "")
        if not vpath or not Path(vpath).is_file():
            raise HTTPException(status_code=400, detail="请先挂载视频文件后再执行上字幕")
        job = subtitle_engine.start_transcribe_job(
            cfg, video_path=vpath, script_text=str(args.get("script_text") or ""), fps=float(args.get("fps") or 30.0)
        )
        return {"ok": True, "tool": tool_name, "result": job}
    if tool_name in ("webcode.create", "webcode.preview_generate"):
        wc = webcode_library.generate_custom_webcode(
            cfg,
            prompt=str(args.get("prompt") or "重点提示"),
            title_text=str(args.get("title_text") or ""),
            subtitle_text=str(args.get("subtitle_text") or ""),
            duration_sec=float(args.get("duration_sec") or 4.0),
        )
        return {"ok": True, "tool": tool_name, "result": wc}
    return {"ok": True, "tool": tool_name, "client_action": {"tool": tool_name, "args": args}}


def _ai_extract_json_object(raw: str) -> dict[str, Any] | None:
    txt = str(raw or "").strip()
    if not txt:
        return None
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", txt, re.DOTALL)
    if fenced:
        txt = fenced.group(1).strip()
    if "{" not in txt or "}" not in txt:
        return None
    try:
        obj = json.loads(txt[txt.find("{") : txt.rfind("}") + 1])
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def _ai_search_audio_candidates(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    query: str = "",
    kind: str = "",
    limit: int = 6,
) -> list[dict[str, Any]]:
    raw_q = str(query or "").strip()
    # Try direct query, then mood/keyword fallback, then broad top items so recommendation never fails blank
    queries_to_try = [raw_q] if raw_q else [""]
    for kw in re.findall(r"[\u4e00-\u9fff]{2,4}|[a-zA-Z]{3,12}", raw_q):
        if kw not in queries_to_try and kw not in ("帮我", "找一首", "推荐", "音乐", "配乐", "音效", "音频", "素材库", "适合", "这片", "这个"):
            queries_to_try.append(kw)
    if "" not in queries_to_try:
        queries_to_try.append("")

    seen_keys: set[tuple[str, float]] = set()
    collected: list[dict[str, Any]] = []
    for q in queries_to_try:
        res = audio_vault.search_audio_assets(
            audio_conn, cfg, q=q, audio_kind=kind or "", category="", sort="newest", page=1, page_size=18
        )
        local_items = list(res.get("items") or [])
        for it in local_items:
            it["stream_url"] = f"/api/audio/stream/{it['id']}"
            if not it.get("mac_path"):
                it["mac_path"] = audio_vault.resolve_audio_mac_path(cfg, it)
        ky_res = kongying_bridge.list_kongying_audio(cfg, query=q, kind=kind or "all", category="all", limit=18)
        ky_items = list(ky_res.get("items") or [])
        for it in [*local_items, *ky_items]:
            title = str(it.get("title_cn") or it.get("filename") or "").strip()
            dur = round(float(it.get("duration") or it.get("duration_sec") or 0.0), 1)
            key = (title, dur)
            if not title or key in seen_keys:
                continue
            seen_keys.add(key)
            collected.append({
                "id": it.get("id") or 0,
                "title_cn": title,
                "category": str(it.get("category") or "配乐"),
                "major_type": str(it.get("major_type") or ("sfx" if kind == "sfx" else "music")),
                "duration": float(it.get("duration") or it.get("duration_sec") or 12.0),
                "stream_url": str(it.get("stream_url") or ""),
                "mac_path": str(it.get("mac_path") or ""),
                "waveform_peaks": it.get("waveform_peaks") or [],
                "source": str(it.get("source") or "vault"),
            })
            if len(collected) >= limit:
                return collected
        if collected and q == raw_q:
            break
    return collected[:limit]


def _ai_generate_cached_music(
    main_conn: sqlite3.Connection,
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    prompt: str,
    title_cn: str = "",
    category: str = "氛围配乐",
    duration_mode: str = "clip_30s",
) -> dict[str, Any]:
    res = audio_vault.generate_music_with_lyria(
        audio_conn,
        cfg,
        prompt=prompt,
        title_cn=title_cn,
        category=category,
        duration_mode=duration_mode,
        instrumental=True,
        save_to_vault=False,
        main_conn=main_conn,
    )
    did = str(
        res.get("draft_id")
        or ((res.get("draft") or {}).get("draft_id") if isinstance(res.get("draft"), dict) else "")
        or ""
    ).strip()
    if not did:
        raise RuntimeError("AI 配乐未返回有效草稿标识，请重试")
    staged = packaging.stage_draft_to_packaging_cache(cfg, did)
    mac_p = Path(str(staged.get("mac_path") or ""))
    if (
        (not staged.get("stream_url"))
        or (not mac_p.is_file())
        or mac_p.stat().st_size < 1024
        or float(staged.get("duration") or 0.0) < 0.25
    ):
        try:
            if mac_p.is_file():
                mac_p.unlink(missing_ok=True)
            sidecar_p = mac_p.with_suffix(".json")
            if sidecar_p.is_file():
                sidecar_p.unlink(missing_ok=True)
        except OSError:
            pass
        raise RuntimeError("AI 配乐生成结果为空或音频文件损坏，已自动清理无效缓存，请重试")
    return staged


def _build_ai_director_context_text(context: dict[str, Any], attached_script: str) -> str:
    proj = context.get("project_name") or "未命名工程"
    vfile = context.get("video_filename") or "未挂载视频"
    res_str = context.get("resolution") or "1920x1080"
    fps = float(context.get("fps") or 30.0)
    dur = float(context.get("duration") or 0.0)
    cur_t = float(context.get("current_time") or 0.0)
    r_in = context.get("range_in")
    r_out = context.get("range_out")
    range_str = f"{float(r_in):.2f}s - {float(r_out):.2f}s" if (r_in is not None and r_out is not None and float(r_out) > float(r_in)) else "无激活选区"

    sel = context.get("selection") if isinstance(context.get("selection"), dict) else {}
    mixer = context.get("mixer") if isinstance(context.get("mixer"), dict) else {}
    sub_style = context.get("subtitle_style") if isinstance(context.get("subtitle_style"), dict) else {}

    markers = context.get("markers") or []
    marker_lines = [f"[{float(m.get('time_sec', 0)):.1f}s] {m.get('label', '标记')}" for m in markers[:25] if isinstance(m, dict)]

    clips = context.get("clips_summary") or []
    clip_lines = [
        f"- id={c.get('clip_id')} | {c.get('track')}:{(c.get('lane', 0) + 1)} | {c.get('title_cn')} | {float(c.get('start_sec', 0)):.1f}s-{float(c.get('end_sec', 0)):.1f}s | gain={c.get('gain_db', 0)}dB | duck={c.get('duck_enabled', False)}"
        for c in clips[:30]
        if isinstance(c, dict)
    ]

    visuals = context.get("visuals_summary") or []
    vis_lines = [
        f"- id={v.get('id')} | {v.get('kind')} | {v.get('title')} | {float(v.get('start', 0)):.1f}s-{float(v.get('end', 0)):.1f}s"
        for v in visuals[:25]
        if isinstance(v, dict)
    ]

    subs = context.get("subtitles_summary") or []
    sub_lines = [
        f"[{float(s.get('start', 0)):.1f}-{float(s.get('end', 0)):.1f}] {s.get('text', '')}"
        for s in subs[:80]
        if isinstance(s, dict)
    ]

    parts = [
        f"工程：{proj} | 主视频：{vfile} | 分辨率：{res_str} | 帧率：{fps:.0f}fps | 总时长：{dur:.1f}s",
        f"播放头：{cur_t:.2f}s | I/O选区：{range_str} | 全局自动闪避：{'开启' if context.get('global_auto_duck') else '关闭'}",
        f"当前选中：{json.dumps(sel, ensure_ascii=False)} | 混音推子：{json.dumps(mixer, ensure_ascii=False)}",
        f"字幕总条数：{context.get('subtitle_count', len(subs))} | 当前样式：字号={sub_style.get('fontSize', 52)}, 字距={sub_style.get('letterSpacing', 0.14)}, 颜色={sub_style.get('color', '#ffffff')}, 描边={sub_style.get('strokeEnabled', True)}, 投影={sub_style.get('shadowEnabled', True)}",
        "时间线标记点：" + ("；".join(marker_lines) if marker_lines else "无"),
        "音频片段列表：\n" + ("\n".join(clip_lines) if clip_lines else "（暂无音轨片段）"),
        "视觉包装片段列表：\n" + ("\n".join(vis_lines) if vis_lines else "（暂无独立标题/Vibe/贴图）"),
        "字幕时间轴摘录：\n" + ("\n".join(sub_lines) if sub_lines else "（尚无字幕）"),
    ]
    if attached_script:
        parts.append(f"挂载逐字稿摘要（共 {len(attached_script)} 字）：\n{attached_script[:2400]}")
    return "\n".join(parts)


def _resolve_backend_tools(
    main_conn: sqlite3.Connection,
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    raw_actions: list[dict[str, Any]],
    context: dict[str, Any],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], list[str]]:
    client_actions: list[dict[str, Any]] = []
    cards: list[dict[str, Any]] = []
    tool_errors: list[str] = []
    fps = float(context.get("fps") or 30.0)
    video_path = str(context.get("video_path") or "")
    current_time = float(context.get("current_time") or 0.0)
    r_in = context.get("range_in")
    r_out = context.get("range_out")
    range_len = (float(r_out) - float(r_in)) if (r_in is not None and r_out is not None and float(r_out) > float(r_in)) else 0.0
    def_st = float(r_in) if r_in is not None else current_time
    def_ed = float(r_out) if (r_out is not None and float(r_out) > def_st) else round(def_st + 4.0, 2)

    for act in raw_actions:
        if not isinstance(act, dict):
            continue
        t = str(act.get("tool") or "").strip()
        a = act.get("args") if isinstance(act.get("args"), dict) else {}
        if not t:
            continue

        if t == "audio.search_library":
            q = str(a.get("query") or "")
            kind = str(a.get("kind") or "")
            lim = int(a.get("limit") or 5)
            found = _ai_search_audio_candidates(audio_conn, cfg, query=q, kind=kind, limit=lim)
            st = float(a.get("start_sec") if a.get("start_sec") is not None else def_st)
            dur = float(a.get("duration_sec") or 0)
            for idx, item in enumerate(found):
                cards.append({
                    "id": f"aic_aud_{uuid.uuid4().hex[:8]}",
                    "type": "audio",
                    "item": item,
                    "start_sec": st,
                    "duration_sec": dur or float(item.get("duration") or 12.0),
                })
                if idx == 0 and a.get("auto_insert"):
                    client_actions.append({
                        "tool": "timeline.insert_audio",
                        "args": {
                            "item": item,
                            "start_sec": st,
                            "duration_sec": dur or min(30.0, float(item.get("duration") or 15.0)),
                            "gain_db": a.get("gain_db", -6),
                            "fade_in_sec": a.get("fade_in_sec", 0.5),
                            "fade_out_sec": a.get("fade_out_sec", 1.0),
                        },
                    })
        elif t == "audio.ai_generate":
            prompt = str(a.get("prompt") or a.get("instruction") or "温暖治愈电影感氛围配乐")
            dur_mode = str(a.get("duration_mode") or ("full_song" if range_len > 30.0 else "clip_30s"))
            try:
                staged = _ai_generate_cached_music(
                    main_conn,
                    audio_conn,
                    cfg,
                    prompt=prompt,
                    title_cn=str(a.get("title_cn") or ""),
                    category=str(a.get("category") or "氛围配乐"),
                    duration_mode=dur_mode,
                )
                st = float(a.get("start_sec") if a.get("start_sec") is not None else def_st)
                staged_dur = float(staged.get("duration") or 0.0)
                raw_target = float(a.get("duration_sec") or (range_len if range_len >= 1.0 else 0.0) or staged_dur or 15.0)
                dur = round(min(raw_target, staged_dur), 3) if staged_dur > 0.5 else round(raw_target, 3)
                cards.append({
                    "id": f"aic_ai_{uuid.uuid4().hex[:8]}",
                    "type": "audio",
                    "is_ai": True,
                    "item": staged,
                    "start_sec": st,
                    "duration_sec": dur,
                })
                if a.get("auto_insert"):
                    client_actions.append({
                        "tool": "timeline.insert_audio",
                        "args": {"item": staged, "start_sec": st, "duration_sec": dur, "gain_db": a.get("gain_db", -6)},
                    })
            except Exception as exc:
                tool_errors.append(f"AI 配乐生成失败：{exc}")
        elif t in ("webcode.preview_generate", "webcode.create"):
            st = float(a.get("start_sec") if a.get("start_sec") is not None else def_st)
            ed = float(a.get("end_sec") if (a.get("end_sec") is not None and float(a.get("end_sec")) > st) else max(st + 3.5, def_ed))
            wc = webcode_library.generate_custom_webcode(
                cfg,
                prompt=str(a.get("prompt") or a.get("title_text") or "重点概念标题"),
                title_text=str(a.get("title_text") or ""),
                subtitle_text=str(a.get("subtitle_text") or ""),
                duration_sec=round(max(1.0, ed - st), 2),
                save_cache=True,
            )
            cards.append({
                "id": f"aic_wc_{uuid.uuid4().hex[:8]}",
                "type": "webcode",
                "overlay": wc,
                "start_sec": st,
                "end_sec": ed,
            })
            if a.get("auto_insert"):
                client_actions.append({"tool": "webcode.insert_clip", "args": {"start_sec": st, "end_sec": ed, "overlay": wc}})
        elif t == "subtitle.transcribe":
            if video_path and Path(video_path).is_file():
                sc = str(a.get("script_text") or "")
                job = subtitle_engine.start_transcribe_job(cfg, video_path=video_path, script_text=sc, fps=fps)
                client_actions.append({"tool": "ui.switch_tab", "args": {"tab": "subtitle"}})
                client_actions.append({"tool": "subtitle.poll_job", "args": {"job_id": job["job_id"], "script_text": sc}})
        else:
            client_actions.append({"tool": t, "args": a})
    return client_actions, cards, tool_errors


@app.get("/api/ai/chats")
def api_ai_chats_list() -> dict[str, Any]:
    _, _, cfg = _get_conns()
    return {"ok": True, "items": packaging.list_ai_chat_sessions(cfg)}


@app.post("/api/ai/chats/save")
def api_ai_chats_save(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    saved = packaging.save_ai_chat_session(cfg, payload if isinstance(payload, dict) else {})
    return {"ok": True, "item": saved, "items": packaging.list_ai_chat_sessions(cfg)}


@app.delete("/api/ai/chats/{chat_id}")
def api_ai_chats_delete(chat_id: str) -> dict[str, Any]:
    _, _, cfg = _get_conns()
    deleted = packaging.delete_ai_chat_session(cfg, chat_id)
    return {"ok": True, "deleted": deleted, "items": packaging.list_ai_chat_sessions(cfg)}


@app.post("/api/ai/workbench-chat")
def api_ai_workbench_chat(payload: dict[str, Any] = Body(...)) -> dict[str, Any]:
    """Full-context AI Director & Tool Bus orchestrator for the Paoying AI Workbench."""
    main_conn, audio_conn, cfg = _get_conns()
    message = str(payload.get("message") or "").strip()
    attached_script = str(payload.get("attached_script") or "").strip()
    raw_history = payload.get("history") if isinstance(payload.get("history"), list) else []
    context = payload.get("context") if isinstance(payload.get("context"), dict) else {}
    video_path = str(context.get("video_path") or "")
    fps = float(context.get("fps") or 30.0)
    range_in = context.get("range_in")
    range_out = context.get("range_out")
    current_time = float(context.get("current_time") or 0.0)

    low = message.lower()
    is_compound = any(k in message for k in ("然后", "顺便", "并且", "并帮我", "同时", "推荐", "总结", "分析", "怎么", "为什么"))

    # 1. Zero-latency deterministic fast path for unambiguous single commands (works with or without API key)
    m_rep = re.search(r"(?:把|将)[「\"']?([^「」\"'\s]{1,24})[」\"']?(?:批量)?(?:替换成|替换为|改成|改为)[「\"']?([^「」\"'\s]{1,24})[」\"']?", message)
    if m_rep and not is_compound:
        f_txt, r_txt = m_rep.group(1), m_rep.group(2)
        return {
            "ok": True,
            "reply": f"已执行全片字幕批量替换：将「{f_txt}」统一替换为「{r_txt}」（可用顶部或对话内撤销恢复）。",
            "actions": [{"tool": "subtitle.batch_replace", "args": {"find": f_txt, "replace": r_txt}}],
            "cards": [],
            "jump_points": [],
        }

    if any(k in message for k in ("上字幕", "识别字幕", "转录字幕", "全片字幕", "生成字幕")) and not is_compound:
        if not video_path or not Path(video_path).is_file():
            return {
                "ok": True,
                "reply": "收到！请先在左侧「资产」面板挂载参考视频，我即可立刻启动智能上字幕并对齐逐字稿。",
                "actions": [{"tool": "ui.switch_tab", "args": {"tab": "subtitle"}}],
                "cards": [],
                "jump_points": [],
            }
        script_to_use = attached_script
        if not script_to_use and len(message) > 30:
            parts = re.split(r"(?:参考(?:的)?逐字稿(?:如下)?[：:]|\n)", message, maxsplit=1)
            if len(parts) == 2 and len(parts[1].strip()) > 12:
                script_to_use = parts[1].strip()
        job = subtitle_engine.start_transcribe_job(cfg, video_path=video_path, script_text=script_to_use, fps=fps)
        hint = f"（已载入 {len(script_to_use)} 字逐字稿作为术语校准基准）" if script_to_use else "（未附带逐字稿，将纯声学高精度切分）"
        return {
            "ok": True,
            "reply": f"已启动全片智能上字幕任务 {hint}，字幕检查器将实时显示结果。",
            "actions": [
                {"tool": "ui.switch_tab", "args": {"tab": "subtitle"}},
                {"tool": "subtitle.poll_job", "args": {"job_id": job["job_id"], "script_text": script_to_use}},
            ],
            "cards": [],
            "jump_points": [],
        }

    if any(k in message for k in ("闪避", "防爆音", "压低配乐")) and not is_compound:
        enable = not ("关闭" in message or "取消" in message)
        return {
            "ok": True,
            "reply": f"已帮你{'开启' if enable else '关闭'}全局防爆音与人声闪避保护。",
            "actions": [{"tool": "audio.set_auto_duck", "args": {"enabled": enable}}],
            "cards": [],
            "jump_points": [],
        }

    if any(k in low for k in ("回批", "final cut", "fcpxml")) and not is_compound:
        return {
            "ok": True,
            "reply": "已为你触发一键回批 Final Cut Pro 打包导出。",
            "actions": [{"tool": "export.fcpxml", "args": {}}],
            "cards": [],
            "jump_points": [],
        }

    if any(k in low for k in ("在当前区间", "区间生成")) and any(k in low for k in ("代码动画", "代码字幕", "webcode", "包装条", "字幕条", "标题条", "花字", "动效标题")) and ("预览" not in message) and not is_compound:
        c_acts, cards, _errs = _resolve_backend_tools(
            main_conn,
            audio_conn,
            cfg,
            [{"tool": "webcode.preview_generate", "args": {"prompt": message, "auto_insert": True}}],
            context,
        )
        wc = cards[0]["overlay"] if cards else {}
        st = cards[0].get("start_sec", current_time) if cards else current_time
        ed = cards[0].get("end_sec", current_time + 4.0) if cards else (current_time + 4.0)
        return {
            "ok": True,
            "reply": f"已在 {st:.1f}s - {ed:.1f}s 区间为你生成并插入代码驱动字幕条「{wc.get('title', '动态标题')}」，支持实时预览与时间线修剪。",
            "actions": c_acts,
            "cards": cards,
            "jump_points": [],
        }

    # 2. Full LLM Director planning whenever API key is configured (sees complete timeline, subtitles, script & full 24 tools)
    client = models_api.get_ai_client(cfg)
    if getattr(client, "api_key", "") and message:
        tools_brief = "\n".join(f"- {t['name']}: {t['desc']}" for t in TOOL_REGISTRY)
        sys_p = (
            "你是专业视频包装软件「泡影 (Paoying)」的全能 AI 包装导演兼时间线总控代理。\n"
            "你完全掌握当前工程的全片视频、音频轨、时间线标记、全部带时间戳字幕、逐字稿与样式混音参数。\n"
            "你可以自由回答整片内容概括、节奏诊断、文案提炼、金句与高潮定位等问题；同时也可以主动调用工具推荐音频、生成 VibeCode 动态字幕条预览卡片、或直接操控时间线。\n\n"
            f"可用工具列表：\n{tools_brief}\n\n"
            "关键工具参数约定：\n"
            "- audio.search_library: {\"query\":\"情绪或乐器或场景关键词\",\"kind\":\"music|sfx|\",\"limit\":5,\"start_sec\":可选,\"auto_insert\":false}\n"
            "- audio.ai_generate: {\"prompt\":\"详细英文或中文配乐描述\",\"title_cn\":\"中文曲名\",\"start_sec\":可选,\"duration_sec\":15,\"auto_insert\":false}\n"
            "- webcode.preview_generate: {\"prompt\":\"动效描述\",\"title_text\":\"简短主标(2至8字)\",\"subtitle_text\":\"可选副标\",\"start_sec\":可选,\"end_sec\":可选,\"auto_insert\":false}（默认先生成预览卡片供用户审阅，除非用户明确说直接插入/加上/放到时间线）\n"
            "- timeline.seek: {\"time_sec\": 数字}\n"
            "- timeline.set_range: {\"start_sec\": 数字, \"end_sec\": 数字} 或 {\"clear\": true}\n"
            "- timeline.add_markers: {\"markers\": [{\"time_sec\": 数字, \"label\": \"说明\"}]}\n"
            "- timeline.add_title: {\"text\":\"标题文字\",\"start_sec\":数字,\"end_sec\":数字}\n"
            "- timeline.update_audio_clips: {\"target\":\"selected|all|bgm|sfx\",\"gain_db\":可选数字,\"fade_in_sec\":可选,\"fade_out_sec\":可选,\"duck_enabled\":可选布尔,\"muted\":可选布尔}\n"
            "- timeline.delete_clips: {\"clip_ids\":[],\"subtitle_ids\":[],\"title_ids\":[],\"use_selected\":true}\n"
            "- timeline.trim_or_move_clip: {\"clip_id\":可选,\"start_sec\":可选,\"duration_sec\":可选}\n"
            "- timeline.set_mixer: {\"ref_db\":可选,\"bgm_db\":可选,\"sfx_db\":可选}\n"
            "- subtitle.batch_replace: {\"find\":\"原词\",\"replace\":\"新词\"}\n"
            "- subtitle.update_style: {\"fontSize\":56,\"color\":\"#fbbf24\",\"strokeEnabled\":true,\"shadowEnabled\":true,\"letterSpacing\":0.14}\n"
            "- subtitle.translate: {\"lang\":\"en|ja|ko|zh-Hant|zh-Hans\"}\n"
            "- audio.set_auto_duck: {\"enabled\": true|false}\n\n"
            "输出格式严格遵守：\n"
            "- 严禁在未输出对应 actions 的情况下口头宣称「已生成/已修改/已调用」。\n"
            "- 仅当纯粹回答问题且无需任何界面卡片/时间线动作时，可直接回复清晰中文自然语言。\n"
            "- 只要涉及跳转时间点、推荐音乐、生成预览卡片或操控时间线，务必只输出一个 JSON 对象：\n"
            "{\"reply\":\"自然友好的中文回复（禁止出现波浪号）\",\"jump_points\":[{\"time_sec\":12.5,\"label\":\"定位点标签\"}],\"actions\":[{\"tool\":\"...\",\"args\":{}}]}\n"
        )
        ctx_text = _build_ai_director_context_text(context, attached_script)
        chat_msgs: list[dict[str, str]] = []
        for hm in raw_history[-8:]:
            if isinstance(hm, dict) and hm.get("role") in ("user", "assistant") and hm.get("text"):
                chat_msgs.append({"role": str(hm["role"]), "content": str(hm["text"])[:800]})
        chat_msgs.append({"role": "user", "content": f"【当前工程实时上下文】\n{ctx_text}\n\n【用户本轮指令】\n{message}"})
        try:
            res = client.chat(sys_p, chat_msgs)
            raw_reply = str(res.reply or "")
            parsed = _ai_extract_json_object(raw_reply)
            reply_txt = str(parsed.get("reply") or "已为你完成处理。") if isinstance(parsed, dict) else raw_reply.strip()
            raw_acts = (parsed.get("actions") if isinstance(parsed, dict) and isinstance(parsed.get("actions"), list) else [])
            client_acts, cards, tool_errors = _resolve_backend_tools(main_conn, audio_conn, cfg, raw_acts, context)
            jps = (parsed.get("jump_points") if isinstance(parsed, dict) and isinstance(parsed.get("jump_points"), list) else [])

            # Safety nets: if user explicitly requested VibeCode preview, library audio, or AI music generation
            # and LLM omitted the tool call (or hallucinated "已生成"), execute the real backend tool now.
            if any(k in low for k in ("代码动画", "代码字幕", "webcode", "包装条", "字幕条", "标题条", "花字", "动效标题")) and not any(c.get("type") == "webcode" for c in cards):
                auto_ins = any(k in message for k in ("插入", "贴入", "放到时间线", "加到时间线")) and ("预览" not in message)
                extra_acts, extra_cards, extra_errs = _resolve_backend_tools(
                    main_conn, audio_conn, cfg,
                    [{"tool": "webcode.preview_generate", "args": {"prompt": message, "auto_insert": auto_ins}}],
                    context,
                )
                client_acts.extend(extra_acts)
                cards.extend(extra_cards)
                tool_errors.extend(extra_errs)

            wants_ai_music = (
                any(k in message for k in ("生成", "做一首", "现做", "创作", "写一首", "配一段", "来一段"))
                and any(k in low for k in ("音乐", "配乐", "bgm", "背景音", "曲子", "旋律", "伴奏"))
                and not any(k in message for k in ("音频库", "库里找", "找一首", "检索"))
            )
            ai_music_forced = False
            if wants_ai_music and not any(c.get("type") == "audio" for c in cards):
                auto_ins = any(k in message for k in ("直接插入", "直接贴入", "放到时间线", "加到时间线")) and ("预览" not in message)
                extra_acts, extra_cards, extra_errs = _resolve_backend_tools(
                    main_conn, audio_conn, cfg,
                    [{"tool": "audio.ai_generate", "args": {"prompt": message, "auto_insert": auto_ins}}],
                    context,
                )
                client_acts.extend(extra_acts)
                cards.extend(extra_cards)
                tool_errors.extend(extra_errs)
                ai_music_forced = bool(extra_cards)

            if any(k in low for k in ("找音乐", "找一首", "推荐音乐", "推荐配乐", "推荐音效", "音频库")) and not any(c.get("type") == "audio" for c in cards):
                kind = "sfx" if ("音效" in message or "sfx" in low) else "music"
                extra_acts, extra_cards, extra_errs = _resolve_backend_tools(
                    main_conn, audio_conn, cfg,
                    [{"tool": "audio.search_library", "args": {"query": message, "kind": kind, "limit": 5}}],
                    context,
                )
                client_acts.extend(extra_acts)
                cards.extend(extra_cards)
                tool_errors.extend(extra_errs)

            # Truthfulness guard: never let the LLM falsely claim "已生成/已放置" when the tool failed or produced no card
            if tool_errors and not cards and not client_acts:
                reply_txt = "\n".join(tool_errors)
            elif ai_music_forced:
                gen_card = next((c for c in cards if c.get("type") == "audio"), {})
                title_gen = (gen_card.get("item") or {}).get("title_cn") or "AI 配乐"
                reply_txt = f"已为你生成「{title_gen}」（暂存于当前项目缓存），可直接在下方卡片试听、入库或一键贴入当前选区。"
            elif tool_errors:
                reply_txt = (reply_txt + "\n" if reply_txt else "") + "\n".join(tool_errors)

            if reply_txt or client_acts or cards:
                return {
                    "ok": True,
                    "reply": reply_txt or "已为你完成处理。",
                    "actions": client_acts,
                    "cards": cards,
                    "jump_points": jps,
                }
        except Exception as exc:
            # Fall through to deterministic local director below if LLM fails on a known local command
            llm_err = str(exc)
        else:
            llm_err = ""
    else:
        llm_err = ""

    # 3. High-Agency Offline / Zero-Key Director Router
    if any(k in message for k in ("整片", "概括", "总结", "信息", "多少条", "现状", "工程状态", "有什么内容")):
        subs = context.get("subtitles_summary") or []
        clips = context.get("clips_summary") or []
        vis = context.get("visuals_summary") or []
        dur = float(context.get("duration") or 0.0)
        summary_lines = [
            f"当前工程「{context.get('project_name') or '未命名工程'}」全长 {dur:.1f} 秒（{context.get('resolution') or '1920x1080'} · {int(fps)}fps）。",
            f"时间线上共有字幕 {context.get('subtitle_count', len(subs))} 条、音频片段 {len(clips)} 个、视觉包装 {len(vis)} 个、标记点 {len(context.get('markers') or [])} 个。",
        ]
        if attached_script:
            summary_lines.append(f"已挂载逐字稿 {len(attached_script)} 字，开头摘要：{attached_script[:90]}...")
        elif subs:
            sample = " / ".join(str(s.get("text") or "") for s in subs[:4] if isinstance(s, dict))
            summary_lines.append(f"前段字幕摘要：{sample}")
        return {"ok": True, "reply": "\n".join(summary_lines), "actions": [], "cards": [], "jump_points": []}

    if any(k in message for k in ("代码动画", "代码字幕", "webcode", "包装条", "字幕条", "标题条", "花字", "动效标题")):
        auto_ins = any(k in message for k in ("插入", "贴入", "放到时间线", "加到时间线", "在当前区间", "区间生成")) and ("预览" not in message)
        c_acts, cards, _errs = _resolve_backend_tools(
            main_conn,
            audio_conn,
            cfg,
            [{"tool": "webcode.preview_generate", "args": {"prompt": message, "auto_insert": auto_ins}}],
            context,
        )
        wc = cards[0]["overlay"] if cards else {}
        st = cards[0].get("start_sec", current_time) if cards else current_time
        ed = cards[0].get("end_sec", current_time + 4.0) if cards else (current_time + 4.0)
        return {
            "ok": True,
            "reply": f"已调用 VibeCode 生成字幕条「{wc.get('title', '动态标题')}」（{st:.1f}s - {ed:.1f}s）。你可以在下方卡片实时预览效果，并一键插入时间线或存为预设。",
            "actions": c_acts,
            "cards": cards,
            "jump_points": [],
        }

    if any(k in message for k in ("音效", "配乐", "找音乐", "找一首", "推荐音乐", "推荐配乐", "bgm", "sfx", "音乐", "背景音", "曲子", "旋律", "伴奏")):
        if any(k in message for k in ("生成", "做一首", "现做", "创作", "写一首", "配一段", "来一段")):
            auto_ins = any(k in message for k in ("直接插入", "直接贴入", "放到时间线", "加到时间线")) and ("预览" not in message)
            c_acts, cards, errs = _resolve_backend_tools(
                main_conn,
                audio_conn,
                cfg,
                [{"tool": "audio.ai_generate", "args": {"prompt": message, "auto_insert": auto_ins}}],
                context,
            )
            if errs and not cards:
                return {"ok": True, "reply": "\n".join(errs), "actions": [], "cards": [], "jump_points": []}
            return {
                "ok": True,
                "reply": "已为你创作 AI 配乐并暂存于当前项目缓存，可在下方直接试听、入库或一键贴入当前选区：",
                "actions": c_acts,
                "cards": cards,
                "jump_points": [],
            }
        kind = "sfx" if ("音效" in message or "sfx" in low) else ("music" if any(k in message for k in ("配乐", "音乐", "bgm")) else "")
        c_acts, cards, _errs = _resolve_backend_tools(
            main_conn,
            audio_conn,
            cfg,
            [{"tool": "audio.search_library", "args": {"query": message, "kind": kind, "limit": 5}}],
            context,
        )
        if cards:
            return {
                "ok": True,
                "reply": f"已从音频素材库为你挑选 {len(cards)} 条匹配候选，可直接试听或一键贴入时间线：",
                "actions": c_acts,
                "cards": cards,
                "jump_points": [{"time_sec": cards[0]["start_sec"], "label": "建议落点"}],
            }
        return {
            "ok": True,
            "reply": "音频素材库当前暂无匹配条目，正在尝试围绕选区做 AI 智能配音。",
            "actions": [{"tool": "audio.range_suggest", "args": {"mode": "vault_search", "instruction": message}}],
            "cards": [],
            "jump_points": [],
        }

    m_seek = re.search(r"(?:跳到|跳转到|定位到)\s*(?:(\d+)\s*[:分]\s*(\d+(?:\.\d+)?)|(\d+(?:\.\d+)?)\s*秒?)", message)
    if m_seek:
        if m_seek.group(1) is not None:
            t_sec = int(m_seek.group(1)) * 60 + float(m_seek.group(2))
        else:
            t_sec = float(m_seek.group(3))
        return {
            "ok": True,
            "reply": f"已将播放头定位到 {t_sec:.1f} 秒。",
            "actions": [{"tool": "timeline.seek", "args": {"time_sec": t_sec}}],
            "cards": [],
            "jump_points": [{"time_sec": t_sec, "label": f"定位至 {t_sec:.1f}s"}],
        }

    if any(k in message for k in ("打标记", "加标记", "打一个标记")):
        lbl_m = re.search(r"(?:写上|标注|名称|叫)[「\"']?([^」\"'\n]{1,16})[」\"']?", message)
        lbl = lbl_m.group(1) if lbl_m else "AI 标记"
        return {
            "ok": True,
            "reply": f"已在 {current_time:.1f} 秒位置打下标记点「{lbl}」。",
            "actions": [{"tool": "timeline.add_markers", "args": {"markers": [{"time_sec": current_time, "label": lbl}]}}],
            "cards": [],
            "jump_points": [{"time_sec": current_time, "label": lbl}],
        }

    if any(k in message for k in ("描边", "阴影", "字号", "黄色", "琥珀", "白色")):
        patch: dict[str, Any] = {}
        if "无描边" in message or "去掉描边" in message:
            patch["strokeEnabled"] = False
        elif "描边" in message:
            patch["strokeEnabled"] = True
        if "阴影" in message:
            patch["shadowEnabled"] = not ("去掉阴影" in message)
        if "黄" in message or "琥珀" in message:
            patch["color"] = "#fbbf24"
        elif "白" in message:
            patch["color"] = "#ffffff"
        if patch:
            return {
                "ok": True,
                "reply": "已根据你的要求更新全局字幕样式，监视器已实时生效。",
                "actions": [{"tool": "subtitle.update_style", "args": patch}],
                "cards": [],
                "jump_points": [],
            }

    if llm_err:
        return {
            "ok": True,
            "reply": f"AI 接口调用提示：{llm_err}（你仍可直接使用「总结整片信息」「推荐配乐」「生成字幕条预览」「把 A 替换成 B」「开启人声闪避」等指令）",
            "actions": [],
            "cards": [],
            "jump_points": [],
        }

    return {
        "ok": True,
        "reply": "我已全面接管工作台上下文。你可以直接问我「总结整片信息」、「推荐几首适合的配乐」、「生成一段科技感字幕条预览」、「把某个词批量替换成正确词」、「跳到 01:20 打个标记」；在偏好设置填写 API Key 后更可解锁全上下文深度推理与批量自动编排。",
        "actions": [],
        "cards": [],
        "jump_points": [],
    }
