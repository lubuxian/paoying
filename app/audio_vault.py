from __future__ import annotations

import base64
import copy
import hashlib
import html
import io
import ipaddress
import json
import math
import os
import re
import shutil
import sqlite3
import ssl
import struct
import subprocess
import tempfile
import threading
import time
import uuid
import wave
from array import array
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlparse

import httpx

from config import get_audio_vault_root, get_cache_dirs, get_data_dir, get_mounts, load_config
from db import checkpoint_wal, get_connection, get_runtime_config, record_ai_usage, utc_now_iso
from models_api import (
    _make_httpx_client,
    _post_with_retry,
    detect_advanced_protocol,
    estimate_cost_usd,
    get_ai_client,
    redact_secrets,
)
from semantic import DEFAULT_EMBED_DIM, get_embedding_config

AUDIO_EXTENSIONS: frozenset[str] = frozenset({
    ".mp3", ".wav", ".flac", ".m4a", ".aac", ".ogg", ".opus", ".aif", ".aiff", ".caf", ".wma",
})

MUSIC_CATEGORIES: list[str] = [
    "国风雅韵",
    "古典管弦",
    "史诗宏大",
    "舒缓治愈",
    "轻松明快",
    "空灵氛围",
    "科技电子",
    "悬疑张力",
    "都市律动",
    "燃系卡点",
]

SFX_CATEGORIES: list[str] = [
    "转场呼啸",
    "UI与字幕音",
    "重音卡点",
    "情绪与综艺",
    "书斋与器物",
    "自然环境",
    "乐器点缀",
    "机械与快门",
    "科技与故障",
    "人声与气息",
]

VALID_SCOPES: tuple[str, ...] = ("common", "all")
VALID_BPM_FEELS: tuple[str, ...] = ("慢速", "中速", "快速")

_MUSIC_CATEGORY_ALIASES: dict[str, str] = {
    "国风": "国风雅韵",
    "古风": "国风雅韵",
    "中国风": "国风雅韵",
    "民乐": "国风雅韵",
    "古琴": "国风雅韵",
    "古筝": "国风雅韵",
    "古典": "古典管弦",
    "钢琴": "古典管弦",
    "管弦": "古典管弦",
    "交响": "古典管弦",
    "大提琴": "古典管弦",
    "史诗": "史诗宏大",
    "历史": "史诗宏大",
    "宏大": "史诗宏大",
    "电影感": "史诗宏大",
    "震撼": "史诗宏大",
    "舒缓": "舒缓治愈",
    "治愈": "舒缓治愈",
    "温暖": "舒缓治愈",
    "抒情": "舒缓治愈",
    "煽情": "舒缓治愈",
    "轻快": "轻松明快",
    "轻松": "轻松明快",
    "欢快": "轻松明快",
    "活泼": "轻松明快",
    "小清新": "轻松明快",
    "空灵": "空灵氛围",
    "氛围": "空灵氛围",
    "冥想": "空灵氛围",
    "留白": "空灵氛围",
    "环境音乐": "空灵氛围",
    "科技": "科技电子",
    "电子": "科技电子",
    "电音": "科技电子",
    "合成器": "科技电子",
    "未来": "科技电子",
    "悬疑": "悬疑张力",
    "紧张": "悬疑张力",
    "悬念": "悬疑张力",
    "压抑": "悬疑张力",
    "都市": "都市律动",
    "爵士": "都市律动",
    "律动": "都市律动",
    "lofi": "都市律动",
    "lo-fi": "都市律动",
    "燃": "燃系卡点",
    "卡点": "燃系卡点",
    "激昂": "燃系卡点",
    "摇滚": "燃系卡点",
    "动感": "燃系卡点",
}

_SFX_CATEGORY_ALIASES: dict[str, str] = {
    "转场": "转场呼啸",
    "呼啸": "转场呼啸",
    "嗖": "转场呼啸",
    "whoosh": "转场呼啸",
    "swish": "转场呼啸",
    "swipe": "转场呼啸",
    "穿越": "转场呼啸",
    "闪白": "转场呼啸",
    "ui": "UI与字幕音",
    "字幕": "UI与字幕音",
    "提示音": "UI与字幕音",
    "气泡": "UI与字幕音",
    "水滴": "UI与字幕音",
    "点击": "UI与字幕音",
    "键盘": "UI与字幕音",
    "打字": "UI与字幕音",
    "粒子": "UI与字幕音",
    "重音": "重音卡点",
    "撞击": "重音卡点",
    "卡点": "重音卡点",
    "hit": "重音卡点",
    "boom": "重音卡点",
    "impact": "重音卡点",
    "riser": "重音卡点",
    "震撼": "重音卡点",
    "情绪": "情绪与综艺",
    "综艺": "情绪与综艺",
    "卡通": "情绪与综艺",
    "搞笑": "情绪与综艺",
    "滑稽": "情绪与综艺",
    "尴尬": "情绪与综艺",
    "书斋": "书斋与器物",
    "器物": "书斋与器物",
    "翻书": "书斋与器物",
    "纸张": "书斋与器物",
    "paper": "书斋与器物",
    "毛笔": "书斋与器物",
    "碎": "书斋与器物",
    "自然": "自然环境",
    "环境": "自然环境",
    "雨": "自然环境",
    "风": "自然环境",
    "水": "自然环境",
    "鸟": "自然环境",
    "动物": "自然环境",
    "雷": "自然环境",
    "乐器": "乐器点缀",
    "点缀": "乐器点缀",
    "敲钟": "乐器点缀",
    "鼓": "乐器点缀",
    "古琴": "乐器点缀",
    "风铃": "乐器点缀",
    "机械": "机械与快门",
    "快门": "机械与快门",
    "相机": "机械与快门",
    "胶片": "机械与快门",
    "钟表": "机械与快门",
    "秒针": "机械与快门",
    "火车": "机械与快门",
    "汽车": "机械与快门",
    "故障": "科技与故障",
    "科幻": "科技与故障",
    "glitch": "科技与故障",
    "电流": "科技与故障",
    "信号": "科技与故障",
    "激光": "科技与故障",
    "人声": "人声与气息",
    "气息": "人声与气息",
    "笑声": "人声与气息",
    "欢呼": "人声与气息",
    "掌声": "人声与气息",
    "人群": "人声与气息",
}

_BILINGUAL_QUERY_HINTS: dict[str, str] = {
    "古风": "chinese traditional guzheng guqin",
    "古琴": "guqin traditional chinese",
    "古筝": "guzheng chinese harp",
    "竹笛": "chinese bamboo flute dizi",
    "箫": "chinese xiao flute",
    "流水": "gentle stream flowing water",
    "溪水": "brook creek water",
    "雨声": "rain falling ambiance",
    "风声": "wind blowing breeze",
    "竹林": "bamboo forest wind",
    "毛笔": "brush stroke paper",
    "翻书": "page turn book flip",
    "水滴": "water droplet pop",
    "转场": "whoosh swish transition",
    "嗖": "whoosh swish fast",
    "打字": "keyboard typing click",
    "点击": "ui click button",
    "气泡": "bubble pop notification",
    "故障": "glitch static interference",
    "电子": "electronic synth ambient",
    "钢琴": "piano solo gentle",
    "史诗": "epic cinematic orchestral",
    "悬疑": "suspense dark tension",
    "治愈": "warm calm healing acoustic",
    "轻快": "upbeat cheerful light",
    "钟声": "temple bell chime",
    "相机": "camera shutter click",
    "掌声": "applause crowd cheer",
}

_ALLOWED_ONLINE_HOSTS: frozenset[str] = frozenset({
    "api.openverse.org",
    "openverse.org",
    "upload.wikimedia.org",
    "commons.wikimedia.org",
    "freesound.org",
    "cdn.freesound.org",
    "api.jamendo.com",
    "mp3d.jamendo.com",
    "prod-1.storage.jamendo.com",
    "usercontent.jamendo.com",
    "archive.org",
    "ccmixter.org",
    "dig.ccmixter.org",
    "mixkit.co",
    "assets.mixkit.co",
})

_AUDIO_EMBED_LOCK = threading.Lock()
_AUDIO_INDEX_CACHE: dict[str, Any] = {
    "key": None,
    "vectors": {},
}

RECENT_ONLINE_LIMIT = 20
_ONLINE_DL_LOCK = threading.Lock()
_ONLINE_DL_JOBS: dict[str, dict[str, Any]] = {}


class _DownloadCancelled(Exception):
    """Raised internally when user cancels an in-flight online download."""


_CACHE_DIRS_INIT = get_cache_dirs()
ONLINE_PREVIEW_CACHE_DIR = _CACHE_DIRS_INIT["online_previews"]
AI_MUSIC_DRAFT_DIR = _CACHE_DIRS_INIT["ai_drafts"]
PACKAGING_CACHE_DIR = _CACHE_DIRS_INIT["packaging_tmp"]
LEGACY_TEMP_CACHE_DIRS: tuple[Path, ...] = (
    Path(tempfile.gettempdir()) / "mediavault_online_previews",
    Path(tempfile.gettempdir()) / "mediavault_ai_music_drafts",
    Path(tempfile.gettempdir()) / "mediavault_packaging_cache",
)


def _validate_draft_id(draft_id: str) -> str:
    clean = str(draft_id or "").strip().lower()
    if not re.fullmatch(r"[a-f0-9]{12,24}", clean):
        raise ValueError("无效的草稿 ID")
    return clean


def get_ai_draft_meta_path(draft_id: str) -> Path:
    AI_MUSIC_DRAFT_DIR.mkdir(parents=True, exist_ok=True)
    cid = _validate_draft_id(draft_id)
    return AI_MUSIC_DRAFT_DIR / f"{cid}.json"


def prune_ai_drafts(max_keep: int = 16, max_age_sec: int = 43200) -> None:
    try:
        if not AI_MUSIC_DRAFT_DIR.exists():
            return
        now = time.time()
        metas = sorted(
            AI_MUSIC_DRAFT_DIR.glob("*.json"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for idx, mp in enumerate(metas):
            age_expired = (now - mp.stat().st_mtime) > max_age_sec
            if idx >= max_keep or age_expired:
                try:
                    info = json.loads(mp.read_text(encoding="utf-8"))
                    fn = str(info.get("filename") or "")
                    if fn:
                        (AI_MUSIC_DRAFT_DIR / fn).unlink(missing_ok=True)
                except Exception:
                    pass
                mp.unlink(missing_ok=True)
    except OSError:
        pass


def load_ai_draft(draft_id: str, cfg: dict[str, Any] | None = None) -> tuple[dict[str, Any], Path]:
    meta_path = get_ai_draft_meta_path(draft_id)
    if not meta_path.exists():
        raise FileNotFoundError("试听草稿不存在或已过期清理")
    meta = json.loads(meta_path.read_text(encoding="utf-8"))
    fn = str(meta.get("filename") or "").strip()
    if fn:
        audio_path = (AI_MUSIC_DRAFT_DIR / Path(fn).name).resolve()
        if str(audio_path).startswith(str(AI_MUSIC_DRAFT_DIR.resolve()) + os.sep) and audio_path.exists():
            return meta, audio_path
    if cfg is not None and isinstance(meta.get("vault_item"), dict):
        vault_fp = resolve_audio_host_path(cfg, meta["vault_item"])
        if vault_fp and vault_fp.exists():
            return meta, vault_fp
    raise FileNotFoundError("草稿音频文件已过期或已被清理")


def delete_ai_draft(draft_id: str) -> dict[str, Any]:
    meta_path = get_ai_draft_meta_path(draft_id)
    removed = False
    if meta_path.exists():
        try:
            info = json.loads(meta_path.read_text(encoding="utf-8"))
            fn = str(info.get("filename") or "").strip()
            if fn:
                ap = AI_MUSIC_DRAFT_DIR / Path(fn).name
                if ap.exists():
                    ap.unlink(missing_ok=True)
        except Exception:
            pass
        meta_path.unlink(missing_ok=True)
        removed = True
    return {"deleted": removed, "draft_id": draft_id}


def get_online_preview_cache_paths(safe_url: str) -> tuple[Path, Path]:
    ONLINE_PREVIEW_CACHE_DIR.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(str(safe_url or "").encode("utf-8")).hexdigest()[:24]
    return (
        ONLINE_PREVIEW_CACHE_DIR / f"{key}.bin",
        ONLINE_PREVIEW_CACHE_DIR / f"{key}.json",
    )


def prune_online_preview_cache(max_files: int = 20) -> None:
    try:
        if not ONLINE_PREVIEW_CACHE_DIR.exists():
            return
        bins = sorted(
            ONLINE_PREVIEW_CACHE_DIR.glob("*.bin"),
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        for old_bin in bins[max(1, int(max_files)) :]:
            old_meta = old_bin.with_suffix(".json")
            old_bin.unlink(missing_ok=True)
            old_meta.unlink(missing_ok=True)
    except OSError:
        pass


def _ephemeral_dir_stats(target_dir: Path) -> tuple[int, int]:
    if not target_dir.exists():
        return 0, 0
    total_bytes = 0
    count = 0
    for fp in target_dir.rglob("*"):
        if fp.is_file():
            try:
                total_bytes += fp.stat().st_size
                count += 1
            except OSError:
                pass
    return total_bytes, count


def _resolve_packaging_ai_cache_dir(cfg: dict[str, Any] | None = None) -> Path:
    if cfg is not None:
        base = get_data_dir(cfg)
    else:
        base = Path(os.environ.get("VAULT_DATA_DIR") or "/data")
    return base / "cache" / "packaging_ai_audio"


def get_ai_ephemeral_cache_stats(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Return size & count breakdown of ephemeral AI drafts, online audition caches, packaging temp & 30d AI cache (never touches vault母库)."""
    d_b, d_c = _ephemeral_dir_stats(AI_MUSIC_DRAFT_DIR)
    p_b, p_c = _ephemeral_dir_stats(ONLINE_PREVIEW_CACHE_DIR)
    k_b, k_c = _ephemeral_dir_stats(PACKAGING_CACHE_DIR)
    pkg_dir = _resolve_packaging_ai_cache_dir(cfg)
    pkg_b, pkg_c = _ephemeral_dir_stats(pkg_dir)
    return {
        "ai_music_drafts": {"bytes": d_b, "count": d_c},
        "online_previews": {"bytes": p_b, "count": p_c},
        "packaging_cache": {"bytes": k_b, "count": k_c},
        "packaging_ai_audio": {"bytes": pkg_b, "count": pkg_c, "ttl_days": 30},
        "total_bytes": d_b + p_b + k_b + pkg_b,
        "total_count": d_c + p_c + k_c + pkg_c,
    }


def sweep_ai_ephemeral_caches(
    force_all: bool = False,
    max_age_hours: int = 12,
    max_total_mb: int = 350,
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Auto-clean or force-purge ephemeral AI music drafts, online preview buffers, and packaging scratch/30d AI audio files."""
    removed_files = 0
    freed_bytes = 0
    pkg_ai_dir = _resolve_packaging_ai_cache_dir(cfg)
    buckets: list[tuple[Path, int, int]] = [
        (AI_MUSIC_DRAFT_DIR, 16, max(1, int(max_age_hours)) * 3600),
        (ONLINE_PREVIEW_CACHE_DIR, 20, 6 * 3600),
        (PACKAGING_CACHE_DIR, 10, 24 * 3600),
        (pkg_ai_dir, 400, 30 * 86400),
    ]

    if force_all:
        for bdir, _, _ in buckets:
            if not bdir.exists():
                continue
            for entry in list(bdir.iterdir()):
                try:
                    if entry.is_file():
                        freed_bytes += entry.stat().st_size
                        entry.unlink(missing_ok=True)
                        removed_files += 1
                    elif entry.is_dir():
                        sz, cnt = _ephemeral_dir_stats(entry)
                        shutil.rmtree(entry, ignore_errors=True)
                        freed_bytes += sz
                        removed_files += cnt
                except OSError:
                    pass
        return {"removed_files": removed_files, "freed_bytes": freed_bytes, "stats": get_ai_ephemeral_cache_stats(cfg)}

    now = time.time()
    prune_ai_drafts(max_keep=16, max_age_sec=max(1, int(max_age_hours)) * 3600)
    prune_online_preview_cache(max_files=20)

    for bdir, max_files, max_age in buckets:
        if not bdir.exists():
            continue
        files = sorted((p for p in bdir.rglob("*") if p.is_file()), key=lambda p: p.stat().st_mtime, reverse=True)
        for idx, fp in enumerate(files):
            try:
                st = fp.stat()
                if (now - st.st_mtime) > max_age or idx >= max_files * 2:
                    freed_bytes += st.st_size
                    fp.unlink(missing_ok=True)
                    removed_files += 1
            except OSError:
                pass

    # Global LRU cap across short-lived tmp buckets (exclude 30-day packaging_ai_audio unless >30d or manual clear)
    max_bytes = max(32, int(max_total_mb)) * 1024 * 1024
    all_files: list[tuple[float, int, Path]] = []
    cur_total = 0
    for bdir, _, _ in buckets[:3]:
        if not bdir.exists():
            continue
        for fp in bdir.rglob("*"):
            if fp.is_file():
                try:
                    st = fp.stat()
                    cur_total += st.st_size
                    all_files.append((st.st_mtime, st.st_size, fp))
                except OSError:
                    pass
    if cur_total > max_bytes:
        all_files.sort(key=lambda x: x[0])
        for _, sz, fp in all_files:
            if cur_total <= max_bytes:
                break
            try:
                fp.unlink(missing_ok=True)
                cur_total -= sz
                freed_bytes += sz
                removed_files += 1
            except OSError:
                pass

    return {"removed_files": removed_files, "freed_bytes": freed_bytes, "stats": get_ai_ephemeral_cache_stats(cfg)}


def build_effective_audio_cfg(cfg: dict[str, Any]) -> dict[str, Any]:
    """Resolve effective AI config for audio tasks (global system API or audio-plugin custom API)."""
    ap = cfg.get("audio_plugin") or {}
    ai_mode = str(ap.get("ai_mode") or "global").strip().lower()
    if ai_mode != "custom":
        return cfg
    custom_ai = ap.get("custom_ai") or {}
    custom_key = str(custom_ai.get("api_key") or "").strip()
    if not custom_key:
        return cfg

    eff = copy.deepcopy(cfg)
    ai_block = eff.setdefault("ai", {})
    provider = str(custom_ai.get("provider") or "gemini").strip().lower()
    if provider == "openai_compat":
        ai_block["mode"] = "openai_compat"
        ai_block["openai_compat"] = {
            "base_url": str(custom_ai.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1").strip().rstrip("/"),
            "api_key": custom_key,
            "model": str(custom_ai.get("model") or "qwen-vl-plus").strip(),
        }
        if isinstance(ai_block.get("gemini"), dict):
            ai_block["gemini"]["api_key"] = ""
    else:
        ai_block["mode"] = "gemini"
        gc = ai_block.setdefault("gemini", {})
        gc["base_url"] = str(custom_ai.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
        gc["api_key"] = custom_key
        gc["model"] = str(custom_ai.get("model") or "gemini-3.5-flash-lite").strip()
    return eff


def trim_recent_online_downloads(audio_conn: sqlite3.Connection, max_keep: int = RECENT_ONLINE_LIMIT) -> int:
    """Keep only the newest N items in source_origin='online'; older ones become 'online_archived' while remaining in categories."""
    keep_n = max(1, int(max_keep or RECENT_ONLINE_LIMIT))
    cur = audio_conn.execute(
        """
        UPDATE audio_assets
        SET source_origin = 'online_archived'
        WHERE source_origin = 'online'
          AND id NOT IN (
              SELECT id FROM audio_assets
              WHERE source_origin = 'online'
              ORDER BY created_at DESC, id DESC
              LIMIT ?
          )
        """,
        (keep_n,),
    )
    if cur.rowcount and cur.rowcount > 0:
        audio_conn.commit()
    return int(cur.rowcount or 0)


def normalize_audio_kind(raw: str) -> str:
    val = str(raw or "").strip().lower()
    if val in ("music", "bgm", "音乐", "背景音乐", "配乐"):
        return "music"
    return "sfx"


def normalize_audio_category(audio_kind: str, raw_cat: str) -> str:
    kind = normalize_audio_kind(audio_kind)
    valid = MUSIC_CATEGORIES if kind == "music" else SFX_CATEGORIES
    clean = str(raw_cat or "").strip()
    if clean in valid:
        return clean
    aliases = _MUSIC_CATEGORY_ALIASES if kind == "music" else _SFX_CATEGORY_ALIASES
    low = clean.lower()
    for k, target in aliases.items():
        if k in low or k in clean:
            return target
    return "舒缓治愈" if kind == "music" else "情绪与综艺"


def normalize_scopes(raw: Any, default_scope: str = "all") -> list[str]:
    if isinstance(raw, str):
        items = [x.strip().lower() for x in re.split(r"[,，\s]+", raw) if x.strip()]
    elif isinstance(raw, list):
        items = [str(x).strip().lower() for x in raw if str(x).strip()]
    else:
        items = []
    out: list[str] = []
    for it in items:
        if it in VALID_SCOPES and it not in out:
            out.append(it)
    if not out:
        out = [default_scope if default_scope in VALID_SCOPES else "common"]
    if "common" in out and len(out) > 1:
        out = ["common"]
    return out


def normalize_bpm_feel(raw: str) -> str:
    clean = str(raw or "").strip()
    if clean in VALID_BPM_FEELS:
        return clean
    low = clean.lower()
    if any(k in low for k in ("慢", "slow", "calm", "ambient")):
        return "慢速"
    if any(k in low for k in ("快", "fast", "upbeat", "high", "energetic")):
        return "快速"
    return "中速"


def sanitize_cn_title(raw: str, fallback: str = "未命名音频") -> str:
    txt = str(raw or "").strip()
    txt = Path(txt).stem if "." in txt and len(txt.rsplit(".", 1)[-1]) <= 5 else txt
    txt = re.sub(r'[\\/:*?"<>|\x00-\x1f《》「」【】\[\]()（）]+', "", txt).strip()
    txt = re.sub(r"\s+", "", txt)
    if not txt:
        txt = fallback
    if len(txt) > 28:
        txt = txt[:28]
    return txt


def get_audio_db_path(cfg: dict[str, Any] | None = None) -> Path:
    root_info = get_audio_vault_root(cfg)
    base = root_info["path"]
    if base is None:
        # Fallback inside local data dir only when NAS/audio root is temporarily unmounted
        from config import get_data_dir

        base = get_data_dir(cfg) / "audio_vault_fallback"
        base.mkdir(parents=True, exist_ok=True)
    return base / "audio_vault.db"


def get_audio_connection(cfg: dict[str, Any] | None = None, db_path: Path | None = None) -> sqlite3.Connection:
    if cfg is None:
        cfg = load_config()
    target = db_path or get_audio_db_path(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    journal_mode = str(cfg.get("storage", {}).get("sqlite_journal_mode", "WAL")).upper()
    if journal_mode not in ("WAL", "DELETE", "TRUNCATE"):
        journal_mode = "WAL"
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 15000;")
    try:
        conn.execute(f"PRAGMA journal_mode = {journal_mode};")
    except sqlite3.OperationalError:
        conn.execute("PRAGMA journal_mode = DELETE;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def init_audio_db(cfg: dict[str, Any] | None = None, db_path: Path | None = None) -> sqlite3.Connection:
    if cfg is None:
        cfg = load_config()
    conn = get_audio_connection(cfg, db_path)
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS audio_assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            audio_uid TEXT UNIQUE NOT NULL,
            source_fingerprint TEXT NOT NULL DEFAULT '',
            audio_kind TEXT NOT NULL DEFAULT 'sfx',
            category TEXT NOT NULL DEFAULT '情绪与综艺',
            title_cn TEXT NOT NULL,
            filename TEXT NOT NULL,
            original_filename TEXT NOT NULL DEFAULT '',
            original_rel_path TEXT NOT NULL DEFAULT '',
            ext TEXT NOT NULL DEFAULT '.wav',
            mount_id TEXT NOT NULL DEFAULT 'local',
            relative_path TEXT NOT NULL,
            vault_subpath TEXT NOT NULL,
            file_size INTEGER NOT NULL DEFAULT 0,
            duration REAL NOT NULL DEFAULT 0,
            sample_rate INTEGER NOT NULL DEFAULT 44100,
            channels INTEGER NOT NULL DEFAULT 2,
            bpm_feel TEXT NOT NULL DEFAULT '中速',
            is_instrumental INTEGER NOT NULL DEFAULT 1,
            mood TEXT NOT NULL DEFAULT '',
            summary TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]',
            scopes TEXT NOT NULL DEFAULT '["common"]',
            source_origin TEXT NOT NULL DEFAULT 'local',
            online_provider TEXT NOT NULL DEFAULT '',
            online_id TEXT NOT NULL DEFAULT '',
            license_info TEXT NOT NULL DEFAULT '',
            prompt_used TEXT NOT NULL DEFAULT '',
            marks TEXT NOT NULL DEFAULT '[]',
            waveform_peaks TEXT NOT NULL DEFAULT '[]',
            is_favorite INTEGER NOT NULL DEFAULT 0,
            user_notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_audio_kind_cat ON audio_assets(audio_kind, category);
        CREATE INDEX IF NOT EXISTS idx_audio_origin ON audio_assets(source_origin, created_at DESC);
        CREATE INDEX IF NOT EXISTS idx_audio_fp ON audio_assets(source_fingerprint);
        CREATE INDEX IF NOT EXISTS idx_audio_online ON audio_assets(online_provider, online_id);

        CREATE VIRTUAL TABLE IF NOT EXISTS audio_assets_fts USING fts5(
            audio_id UNINDEXED,
            title_cn,
            filename,
            original_filename,
            category,
            mood,
            summary,
            tags,
            user_notes,
            tokenize='trigram'
        );

        CREATE TABLE IF NOT EXISTS audio_embeddings (
            audio_id INTEGER PRIMARY KEY REFERENCES audio_assets(id) ON DELETE CASCADE,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            vector BLOB NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.commit()
    return conn


def sync_audio_fts(conn: sqlite3.Connection, audio_id: int) -> None:
    row = conn.execute(
        """
        SELECT id, title_cn, filename, original_filename, category, mood, summary, tags, user_notes
        FROM audio_assets WHERE id = ?
        """,
        (audio_id,),
    ).fetchone()
    conn.execute("DELETE FROM audio_assets_fts WHERE audio_id = ?", (audio_id,))
    if not row:
        return
    try:
        tags_list = json.loads(row["tags"] or "[]")
        tags_text = " ".join(str(t) for t in tags_list if str(t).strip())
    except json.JSONDecodeError:
        tags_text = str(row["tags"] or "")
    conn.execute(
        """
        INSERT INTO audio_assets_fts
        (audio_id, title_cn, filename, original_filename, category, mood, summary, tags, user_notes)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            audio_id,
            row["title_cn"] or "",
            row["filename"] or "",
            row["original_filename"] or "",
            row["category"] or "",
            row["mood"] or "",
            row["summary"] or "",
            tags_text,
            row["user_notes"] or "",
        ),
    )


def resolve_audio_host_path(cfg: dict[str, Any], row: dict[str, Any]) -> Path | None:
    root_info = get_audio_vault_root(cfg)
    sub = str(row.get("vault_subpath") or "").strip().lstrip("/")
    if root_info["path"] is not None and sub:
        cand = (root_info["path"] / sub).resolve()
        if cand.exists() and cand.is_file():
            return cand
    rel_raw = str(row.get("relative_path") or "").strip()
    if rel_raw:
        p_raw = Path(rel_raw).expanduser()
        if p_raw.is_absolute() and p_raw.exists() and p_raw.is_file():
            return p_raw
        mounts = {m["id"]: m for m in get_mounts(cfg)}
        mount_id = str(row.get("mount_id") or "local").strip()
        m = mounts.get(mount_id)
        if m:
            for key in ("mac_prefix", "nas_prefix"):
                pref = str(m.get(key) or "").strip()
                if pref:
                    cand = Path(pref) / rel_raw.lstrip("/")
                    if cand.exists() and cand.is_file():
                        return cand
    return None


def resolve_audio_mac_path(cfg: dict[str, Any], row: dict[str, Any]) -> str:
    root_info = get_audio_vault_root(cfg)
    sub = str(row.get("vault_subpath") or "").strip().lstrip("/")
    if root_info.get("path") is not None and sub:
        return str((Path(root_info["path"]) / sub).resolve())
    rel_raw = str(row.get("relative_path") or "").strip()
    if rel_raw and Path(rel_raw).is_absolute():
        return rel_raw
    mounts = {m["id"]: m for m in get_mounts(cfg)}
    mount_id = str(row.get("mount_id") or "local").strip()
    m = mounts.get(mount_id)
    if m and m.get("mac_prefix") and rel_raw:
        return f"{str(m['mac_prefix']).rstrip('/')}/{rel_raw.lstrip('/')}"
    if root_info.get("mac_prefix") and root_info.get("rel_prefix") and sub:
        return f"{str(root_info['mac_prefix']).rstrip('/')}/{str(root_info['rel_prefix']).strip('/')}/{sub}"
    return ""


def _parse_json_field(raw: Any, default: Any) -> Any:
    if isinstance(raw, type(default)):
        return raw
    if isinstance(raw, str) and raw.strip():
        try:
            parsed = json.loads(raw)
            if isinstance(parsed, type(default)):
                return parsed
        except json.JSONDecodeError:
            pass
    return default


def decode_audio_row(row: sqlite3.Row | dict[str, Any], cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    d = dict(row)
    d["tags"] = _parse_json_field(d.get("tags"), [])
    d["scopes"] = _parse_json_field(d.get("scopes"), ["common"])
    d["marks"] = _parse_json_field(d.get("marks"), [])
    d["waveform_peaks"] = _parse_json_field(d.get("waveform_peaks"), [])
    d["is_favorite"] = bool(d.get("is_favorite"))
    d["is_instrumental"] = bool(d.get("is_instrumental", 1))
    d["duration"] = float(d.get("duration") or 0.0)
    d["sample_rate"] = int(d.get("sample_rate") or 44100)
    d["channels"] = int(d.get("channels") or 2)
    d["file_size"] = int(d.get("file_size") or 0)
    d["media_type"] = "audio"
    if cfg is not None:
        d["mac_path"] = resolve_audio_mac_path(cfg, d)
    d["stream_url"] = f"/api/audio/stream/{d['id']}"
    return d


def compute_file_fingerprint(path: Path) -> str:
    try:
        st = path.stat()
        h = hashlib.sha1()
        h.update(str(st.st_size).encode("ascii"))
        with path.open("rb") as fh:
            h.update(fh.read(65536))
            if st.st_size > 131072:
                fh.seek(-65536, os.SEEK_END)
                h.update(fh.read(65536))
        return h.hexdigest()
    except OSError:
        return uuid.uuid4().hex[:20]


def _normalize_peaks(peaks: list[float], target_len: int = 96) -> list[float]:
    if not peaks:
        return [0.22 for _ in range(target_len)]
    mx = max(peaks) or 1.0
    if mx <= 0:
        return [0.15 for _ in range(target_len)]
    out: list[float] = []
    for p in peaks[:target_len]:
        val = max(0.06, min(1.0, (float(p) / mx) ** 0.72))
        out.append(round(val, 3))
    while len(out) < target_len:
        out.append(out[-1] if out else 0.15)
    return out


def _probe_wav_pure_python(path: Path, bins: int = 96) -> dict[str, Any] | None:
    try:
        with wave.open(str(path), "rb") as wf:
            ch = wf.getnchannels() or 1
            sr = wf.getframerate() or 44100
            sw = wf.getsampwidth() or 2
            nframes = wf.getnframes() or 0
            dur = float(nframes) / float(sr) if sr > 0 else 0.0
            peaks: list[float] = []
            if nframes > 0 and sw in (1, 2, 3, 4):
                step_frames = max(1, nframes // bins)
                read_chunk = min(step_frames, 512)
                for i in range(bins):
                    pos = min(nframes - 1, i * step_frames)
                    wf.setpos(pos)
                    raw = wf.readframes(read_chunk)
                    if not raw:
                        peaks.append(0.08)
                        continue
                    if sw == 2:
                        cnt = len(raw) // 2
                        samples = struct.unpack(f"<{cnt}h", raw[: cnt * 2])
                        pk = max((abs(s) for s in samples[:: max(1, ch)]), default=0) / 32768.0
                    elif sw == 1:
                        pk = max((abs(b - 128) for b in raw[:: max(1, ch)]), default=0) / 128.0
                    elif sw == 3:
                        mx_b = 0
                        stride = 3 * ch
                        for off in range(0, len(raw) - 2, stride):
                            v = int.from_bytes(raw[off : off + 3], "little", signed=True)
                            av = abs(v)
                            if av > mx_b:
                                mx_b = av
                        pk = mx_b / 8388608.0
                    else:
                        cnt = len(raw) // 4
                        samples = struct.unpack(f"<{cnt}i", raw[: cnt * 4])
                        pk = max((abs(s) for s in samples[:: max(1, ch)]), default=0) / 2147483648.0
                    peaks.append(pk)
            return {
                "duration": round(dur, 2),
                "sample_rate": int(sr),
                "channels": int(ch),
                "waveform_peaks": _normalize_peaks(peaks, bins),
            }
    except Exception:
        return None


def _probe_mp3_pure_python(path: Path) -> tuple[float, int, int]:
    """Parse MPEG audio header (skipping ID3v2) for sample rate, channels, and duration."""
    data = path.read_bytes()
    size = len(data)
    offset = 0
    if size >= 10 and data[:3] == b"ID3":
        tag_size = (
            ((data[6] & 0x7F) << 21)
            | ((data[7] & 0x7F) << 14)
            | ((data[8] & 0x7F) << 7)
            | (data[9] & 0x7F)
        )
        offset = min(size, 10 + tag_size)

    sr_table = {
        3: [44100, 48000, 32000],  # MPEG1
        2: [22050, 24000, 16000],  # MPEG2
        0: [11025, 12000, 8000],   # MPEG2.5
    }
    br_v1_l3 = [0, 32, 40, 48, 56, 64, 80, 96, 112, 128, 160, 192, 224, 256, 320, 0]
    br_v2_l3 = [0, 8, 16, 24, 32, 40, 48, 56, 64, 80, 96, 112, 128, 144, 160, 0]

    limit = min(size - 4, offset + 65536)
    for pos in range(offset, max(offset, limit)):
        if data[pos] == 0xFF and (data[pos + 1] & 0xE0) == 0xE0:
            b1, b2, b3 = data[pos + 1], data[pos + 2], data[pos + 3]
            ver = (b1 >> 3) & 0x03
            layer = (b1 >> 1) & 0x03
            br_idx = (b2 >> 4) & 0x0F
            sr_idx = (b2 >> 2) & 0x03
            ch_mode = (b3 >> 6) & 0x03
            if ver == 1 or layer == 0 or br_idx in (0, 15) or sr_idx == 3:
                continue
            sr = sr_table.get(ver, [44100, 48000, 32000])[sr_idx]
            channels = 1 if ch_mode == 3 else 2
            bitrate = (br_v1_l3[br_idx] if ver == 3 else br_v2_l3[br_idx]) * 1000
            # Check Xing / Info VBR frame count
            xing_off = pos + 4 + (32 if (ver == 3 and channels == 2) else 17 if (ver == 3 or channels == 2) else 13)
            if xing_off + 12 < size and data[xing_off : xing_off + 4] in (b"Xing", b"Info"):
                flags = struct.unpack(">I", data[xing_off + 4 : xing_off + 8])[0]
                if flags & 0x01:
                    frames = struct.unpack(">I", data[xing_off + 8 : xing_off + 12])[0]
                    samples_per_frame = 1152 if ver == 3 else 576
                    dur = (frames * samples_per_frame) / float(sr)
                    return round(dur, 2), sr, channels
            audio_bytes = max(0, size - pos)
            dur = (audio_bytes * 8.0) / float(max(32000, bitrate))
            return round(dur, 2), sr, channels
    return round((size * 8.0) / 128000.0, 2), 44100, 2


def _probe_compressed_byte_peaks(path: Path, bins: int = 96) -> list[float]:
    try:
        sz = path.stat().st_size
        if sz <= 0:
            return [0.22 for _ in range(bins)]
        start = min(sz, 4096) if sz > 8192 else 0
        span = max(1, sz - start)
        step = max(1, span // bins)
        peaks: list[float] = []
        with path.open("rb") as fh:
            for i in range(bins):
                fh.seek(min(sz - 1, start + i * step))
                chunk = fh.read(min(1024, step))
                if not chunk:
                    peaks.append(0.18)
                    continue
                # Byte spread variance serves as lightweight compressed-frame energy proxy
                # until browser Web Audio decodeAudioData refines exact PCM peaks.
                mean = sum(chunk) / len(chunk)
                mad = sum(abs(b - mean) for b in chunk) / len(chunk)
                peaks.append(max(0.12, min(1.0, mad / 72.0)))
        return _normalize_peaks(peaks, bins)
    except OSError:
        return [0.22 for _ in range(bins)]


def _find_host_bin(name: str) -> str | None:
    for cand in (
        shutil.which(name),
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        f"/usr/bin/{name}",
    ):
        if cand and os.path.isfile(cand) and os.access(cand, os.X_OK):
            return cand
    return None


def probe_audio_metadata_and_peaks(path: Path, bins: int = 96) -> dict[str, Any]:
    """Extract duration, sample_rate, channels, and 96-bin waveform peaks (using ffprobe/ffmpeg if present, else pure Python)."""
    ffprobe_bin = _find_host_bin("ffprobe")
    ffmpeg_bin = _find_host_bin("ffmpeg")
    if ffprobe_bin and ffmpeg_bin:
        try:
            r = subprocess.run(
                [
                    ffprobe_bin,
                    "-v", "error",
                    "-select_streams", "a:0",
                    "-show_entries", "stream=sample_rate,channels,duration:format=duration",
                    "-of", "json",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
            if r.returncode == 0:
                info = json.loads(r.stdout or "{}")
                st = (info.get("streams") or [{}])[0]
                fmt = info.get("format") or {}
                dur = float(st.get("duration") or fmt.get("duration") or 0.0)
                sr = int(st.get("sample_rate") or 44100)
                ch = int(st.get("channels") or 2)
                pcm = subprocess.run(
                    [ffmpeg_bin, "-v", "error", "-i", str(path), "-ac", "1", "-ar", "4000", "-f", "s16le", "-"],
                    capture_output=True,
                    timeout=20,
                    check=False,
                )
                peaks: list[float] = []
                if pcm.returncode == 0 and len(pcm.stdout) >= 4:
                    cnt = len(pcm.stdout) // 2
                    samples = struct.unpack(f"<{cnt}h", pcm.stdout[: cnt * 2])
                    blk = max(1, cnt // bins)
                    for i in range(bins):
                        seg = samples[i * blk : (i + 1) * blk]
                        pk = max((abs(s) for s in seg), default=0) / 32768.0
                        peaks.append(pk)
                return {
                    "duration": round(dur, 2),
                    "sample_rate": sr,
                    "channels": ch,
                    "waveform_peaks": _normalize_peaks(peaks, bins),
                }
        except Exception:
            pass

    ext = path.suffix.lower()
    if ext == ".wav":
        wav_meta = _probe_wav_pure_python(path, bins=bins)
        if wav_meta:
            return wav_meta

    dur, sr, ch = 0.0, 44100, 2
    if ext == ".mp3":
        dur, sr, ch = _probe_mp3_pure_python(path)
    elif ext == ".flac":
        try:
            head = path.read_bytes()[:64]
            if head[:4] == b"fLaC" and len(head) >= 26:
                raw_info = head[8:26]
                sr = (raw_info[10] << 12) | (raw_info[11] << 4) | (raw_info[12] >> 4)
                ch = ((raw_info[12] >> 1) & 0x07) + 1
                total_samples = (
                    ((raw_info[13] & 0x0F) << 32)
                    | (raw_info[14] << 24)
                    | (raw_info[15] << 16)
                    | (raw_info[16] << 8)
                    | raw_info[17]
                )
                dur = round(total_samples / float(max(1, sr)), 2)
        except Exception:
            pass
    elif ext in (".m4a", ".aac"):
        try:
            head = path.read_bytes()[:262144]
            idx = head.find(b"mvhd")
            if idx != -1 and idx + 28 < len(head):
                ver = head[idx + 4]
                if ver == 0:
                    timescale, duration_units = struct.unpack(">II", head[idx + 16 : idx + 24])
                else:
                    timescale, duration_units = struct.unpack(">IQ", head[idx + 24 : idx + 36])
                if timescale > 0:
                    dur = round(duration_units / float(timescale), 2)
        except Exception:
            pass
    elif ext in (".ogg", ".opus"):
        try:
            data = path.read_bytes()
            idx = data.find(b"vorbis")
            if idx != -1 and idx + 15 < len(data):
                ch = data[idx + 11] or 2
                sr = struct.unpack("<I", data[idx + 12 : idx + 16])[0] or 44100
            tail = data[max(0, len(data) - 65536) :]
            pos = tail.rfind(b"OggS")
            if pos != -1 and pos + 14 <= len(tail):
                gran = struct.unpack("<q", tail[pos + 6 : pos + 14])[0]
                if gran > 0 and sr > 0:
                    dur = round(gran / float(sr), 2)
        except Exception:
            pass

    if dur <= 0:
        try:
            sz = path.stat().st_size
            dur = round(max(0.5, (sz * 8.0) / 160000.0), 2)
        except OSError:
            dur = 1.0

    return {
        "duration": dur,
        "sample_rate": sr,
        "channels": ch,
        "waveform_peaks": _probe_compressed_byte_peaks(path, bins=bins),
    }


def _audio_mime_from_ext(ext: str) -> str:
    low = ext.lower()
    return {
        ".mp3": "audio/mpeg",
        ".wav": "audio/wav",
        ".flac": "audio/flac",
        ".ogg": "audio/ogg",
        ".opus": "audio/ogg",
        ".m4a": "audio/mp4",
        ".aac": "audio/aac",
        ".aif": "audio/aiff",
        ".aiff": "audio/aiff",
    }.get(low, "audio/mpeg")


def _extract_lightweight_audio_bytes(path: Path, max_bytes: int = 4_500_000) -> tuple[bytes, str]:
    """Return audio bytes <= max_bytes (trimming long WAVs to 22s in memory) for multimodal AI upload."""
    ext = path.suffix.lower()
    raw = path.read_bytes()
    if len(raw) <= max_bytes:
        return raw, _audio_mime_from_ext(ext)

    if ext == ".wav":
        try:
            with wave.open(io.BytesIO(raw), "rb") as wf:
                ch = wf.getnchannels() or 1
                sr = wf.getframerate() or 44100
                sw = wf.getsampwidth() or 2
                nframes = wf.getnframes() or 0
                take = min(nframes, sr * 20)
                pcm = wf.readframes(take)
            buf = io.BytesIO()
            with wave.open(buf, "wb") as out_wf:
                out_wf.setnchannels(ch)
                out_wf.setsampwidth(sw)
                out_wf.setframerate(sr)
                out_wf.writeframes(pcm)
            out_bytes = buf.getvalue()
            if len(out_bytes) <= max_bytes:
                return out_bytes, "audio/wav"
        except Exception:
            pass

    return raw[:max_bytes], _audio_mime_from_ext(ext)


def _extract_gemini_text_from_response(data: dict[str, Any]) -> str:
    cands = data.get("candidates") or []
    if cands:
        parts = ((cands[0].get("content") or {}).get("parts")) or []
        return "".join(str(p.get("text") or "") for p in parts).strip()
    return ""


def _parse_json_object(raw_text: str) -> dict[str, Any]:
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        raise ValueError(f"AI 未返回合法 JSON: {text[:160]}")
    obj = json.loads(m.group(0))
    if not isinstance(obj, dict):
        raise ValueError("AI 返回根节点必须为 JSON 对象")
    return obj


def _call_gemini_text_json(
    prompt: str,
    cfg: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
    task_type: str = "audio_text",
    temperature: float = 0.25,
) -> dict[str, Any]:
    eff_cfg = build_effective_audio_cfg(cfg)
    ai = eff_cfg.get("ai", {})
    gc = ai.get("gemini", {})
    api_key = str(gc.get("api_key") or "").strip()
    base_url = str(gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(gc.get("model") or "gemini-3.5-flash-lite").strip()
    proto = detect_advanced_protocol(base_url, model)

    if str(ai.get("mode") or "gemini") == "gemini" and api_key and proto == "gemini":
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "temperature": temperature,
                "maxOutputTokens": 2048,
                "responseMimeType": "application/json",
            },
        }
        resp = _post_with_retry(
            f"{base_url}/models/{model}:generateContent",
            timeout=60.0,
            params={"key": api_key},
            json_payload=payload,
        )
        if resp.status_code == 200:
            body = resp.json()
            usage = body.get("usageMetadata") or {}
            pt = int(usage.get("promptTokenCount") or 0)
            ot = int(usage.get("candidatesTokenCount") or 0)
            tt = int(usage.get("totalTokenCount") or (pt + ot))
            if main_conn is not None:
                record_ai_usage(
                    main_conn,
                    purpose=task_type,
                    provider="gemini",
                    model=model,
                    prompt_tokens=pt,
                    output_tokens=ot,
                    total_tokens=tt,
                    estimated_cost_usd=estimate_cost_usd(model, pt, ot),
                )
                main_conn.commit()
            return _parse_json_object(_extract_gemini_text_from_response(body))
        raise RuntimeError(redact_secrets(f"Gemini 请求失败 HTTP {resp.status_code}: {resp.text[:300]}"))

    client = get_ai_client(eff_cfg)
    text, pt, ot, tt, used_model = client.chat_reply(
        messages=[{"role": "user", "content": prompt}],
        system_prompt="你只输出合法 JSON 对象，不输出任何解释文字。",
    )
    if main_conn is not None:
        record_ai_usage(
            main_conn,
            purpose=task_type,
            provider=client.provider_name,
            model=used_model,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(used_model, pt, ot),
        )
        main_conn.commit()
    return _parse_json_object(text)


def analyze_audio_file_with_ai(
    audio_path: Path,
    cfg: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
    *,
    hint_title: str = "",
    hint_kind: str = "",
    hint_folder: str = "",
    default_scope: str = "all",
) -> dict[str, Any]:
    """
    Listen to an audio file with Gemini multimodal audio input (or metadata-aware text fallback)
    and return normalized taxonomy, Simplified Chinese filename title, mood, bpm_feel, scopes, and tags.
    """
    music_cats_str = "、".join(MUSIC_CATEGORIES)
    sfx_cats_str = "、".join(SFX_CATEGORIES)
    prompt = (
        "你是资深影视剪辑音频指导与资产命名专家。请仔细聆听这段音频，结合参考线索完成分类与简体中文命名。\n"
        f"参考线索：原文件名={hint_title or audio_path.name}，参考类型={hint_kind or '自动判断'}，来源目录={hint_folder or '未指定'}\n\n"
        "严格输出规则：\n"
        "1. `audio_kind`：只能二选一 `\"music\"`（成段配乐/曲目/旋律铺底）或 `\"sfx\"`（短促音效/转场/拟音/环境声）。\n"
        f"2. `category`：必须严格从以下固定分类中单选，严禁自创名称：\n"
        f"   - 当 `audio_kind` 为 `music` 时，只能选：{music_cats_str}\n"
        f"   - 当 `audio_kind` 为 `sfx` 时，只能选：{sfx_cats_str}\n"
        "3. `title_cn`：输出 **4 至 12 个简体汉字** 的高辨识度中文名（禁止出现英文、十六进制乱码、序号、网站水印或扩展名），让人一眼就知道声音是什么质感。\n"
        "   - 音效示例：`空气感快速划过转场嗖声`、`清脆水滴落入瓷碗回响`、`竹林微风吹拂树叶沙沙声`、`毛笔锋毫摩擦宣纸书写声`\n"
        "   - 音乐示例：`古琴箫声空灵水墨慢铺底`、`轻快温暖木吉他日常小品`、`厚重史诗弦乐历史开篇曲`\n"
        "4. `summary`：1 句 12~28 字的客观简体中文声音描述（说明音色质感、乐器/发声体与剪辑适用场景）。\n"
        "5. `mood`：2~4 字情绪词（如：雅致空灵、清脆利落、温暖治愈、悬疑紧张、欢快搞怪）。\n"
        "6. `bpm_feel`：只能三选一 `\"慢速\"`、`\"中速\"`、`\"快速\"`。\n"
        "7. `is_instrumental`：布尔值，纯音乐或纯音效为 `true`，含明显人声演唱为 `false`。\n"
        "8. `scopes`：固定输出 `[\"common\"]`（通用单库模式）。\n"
        "9. `tags`：输出 3~5 个简洁简体中文检索标签。\n\n"
        "严格只输出合法 JSON 对象。"
    )

    eff_cfg = build_effective_audio_cfg(cfg)
    eff_ai = eff_cfg.get("ai") or {}
    gc = eff_ai.get("gemini") or {}
    api_key = str(gc.get("api_key") or "").strip()
    base_url = str(gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    model = str(gc.get("model") or "gemini-3.5-flash-lite").strip()
    proto = detect_advanced_protocol(base_url, model)

    parsed: dict[str, Any] | None = None
    if str(eff_ai.get("mode") or "gemini") == "gemini" and api_key and proto == "gemini" and audio_path.exists():
        try:
            audio_bytes, mime_type = _extract_lightweight_audio_bytes(audio_path)
            b64 = base64.b64encode(audio_bytes).decode("ascii")
            payload = {
                "contents": [
                    {
                        "role": "user",
                        "parts": [
                            {"text": prompt},
                            {"inlineData": {"mimeType": mime_type, "data": b64}},
                        ],
                    }
                ],
                "generationConfig": {
                    "temperature": 0.2,
                    "maxOutputTokens": 1024,
                    "responseMimeType": "application/json",
                },
            }
            resp = _post_with_retry(
                f"{base_url}/models/{model}:generateContent",
                timeout=90.0,
                params={"key": api_key},
                json_payload=payload,
            )
            if resp.status_code == 200:
                body = resp.json()
                usage = body.get("usageMetadata") or {}
                pt = int(usage.get("promptTokenCount") or 0)
                ot = int(usage.get("candidatesTokenCount") or 0)
                tt = int(usage.get("totalTokenCount") or (pt + ot))
                if main_conn is not None:
                    record_ai_usage(
                        main_conn,
                        purpose="audio_analyze",
                        provider="gemini",
                        model=model,
                        prompt_tokens=pt,
                        output_tokens=ot,
                        total_tokens=tt,
                        estimated_cost_usd=estimate_cost_usd(model, pt, ot),
                    )
                    main_conn.commit()
                parsed = _parse_json_object(_extract_gemini_text_from_response(body))
        except Exception:
            parsed = None

    if parsed is None:
        # Text-only metadata fallback if direct audio upload failed or non-Gemini mode
        fallback_prompt = prompt + f"\n（当前无法传输二进制音频流，请严格根据原名与线索进行准确推理：{hint_title or audio_path.name}）"
        try:
            parsed = _call_gemini_text_json(fallback_prompt, cfg, main_conn, task_type="audio_analyze_text")
        except Exception:
            parsed = {}

    kind = normalize_audio_kind(parsed.get("audio_kind") or hint_kind or "sfx")
    cat = normalize_audio_category(kind, parsed.get("category") or "")
    title_cn = sanitize_cn_title(parsed.get("title_cn") or hint_title or audio_path.stem, fallback="中文音频素材")
    summary = str(parsed.get("summary") or f"{cat}：{title_cn}").strip()
    mood = str(parsed.get("mood") or "实用").strip()[:16]
    bpm_feel = normalize_bpm_feel(parsed.get("bpm_feel") or "中速")
    is_inst = 1 if bool(parsed.get("is_instrumental", True)) else 0
    scopes = normalize_scopes(parsed.get("scopes"), default_scope=default_scope)
    raw_tags = parsed.get("tags") or []
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in re.split(r"[,，、\s]+", raw_tags) if t.strip()]
    elif isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []
    if cat not in tags:
        tags.insert(0, cat)
    return {
        "audio_kind": kind,
        "category": cat,
        "title_cn": title_cn,
        "summary": summary,
        "mood": mood,
        "bpm_feel": bpm_feel,
        "is_instrumental": is_inst,
        "scopes": scopes,
        "tags": tags[:6],
    }


def _unique_vault_dest(dest_dir: Path, title_cn: str, ext: str) -> Path:
    safe_title = sanitize_cn_title(title_cn, fallback="音频素材")
    clean_ext = ext.lower() if ext.startswith(".") else f".{ext.lower()}"
    cand = dest_dir / f"{safe_title}{clean_ext}"
    if not cand.exists():
        return cand
    idx = 2
    while idx < 9999:
        cand = dest_dir / f"{safe_title}_{idx:02d}{clean_ext}"
        if not cand.exists():
            return cand
        idx += 1
    return dest_dir / f"{safe_title}_{uuid.uuid4().hex[:4]}{clean_ext}"


def _build_audio_embed_text(row: dict[str, Any]) -> str:
    tags = _parse_json_field(row.get("tags"), [])
    kind_label = "背景音乐 配乐 BGM" if row.get("audio_kind") == "music" else "音效 拟音 SFX"
    parts = [
        f"名称: {row.get('title_cn') or ''}",
        f"类型: {kind_label}",
        f"分类: {row.get('category') or ''}",
        f"情绪: {row.get('mood') or ''}",
        f"节奏: {row.get('bpm_feel') or ''}",
        f"描述: {row.get('summary') or ''}",
        f"标签: {' '.join(tags)}",
        f"笔记: {row.get('user_notes') or ''}",
    ]
    return "\n".join(p for p in parts if not p.endswith(": ")).strip()


def _audio_embed_hash(text: str, model: str, dim: int) -> str:
    return hashlib.sha1(f"{model}|{dim}|{text}".encode("utf-8")).hexdigest()


def _embed_texts_batch(texts: list[str], emb_cfg: dict[str, Any]) -> tuple[list[list[float]], int]:
    if not emb_cfg.get("enabled") or not texts:
        return [], 0
    provider = emb_cfg["provider"]
    model = emb_cfg["model"]
    base_url = emb_cfg["base_url"]
    api_key = emb_cfg["api_key"]
    dim = int(emb_cfg["dim"] or DEFAULT_EMBED_DIM)

    if provider == "gemini":
        requests_body = [
            {
                "model": f"models/{model}",
                "content": {"parts": [{"text": t}]},
                "outputDimensionality": dim,
            }
            for t in texts
        ]
        resp = _post_with_retry(
            f"{base_url}/models/{model}:batchEmbedContents",
            timeout=45.0,
            params={"key": api_key},
            json_payload={"requests": requests_body},
        )
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"Embedding HTTP {resp.status_code}: {resp.text[:240]}"))
        data = resp.json()
        vectors = [[float(v) for v in (e.get("values") or [])] for e in (data.get("embeddings") or [])]
        tokens = sum(max(1, len(t) // 3) for t in texts)
        return vectors, tokens

    headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}
    resp = _post_with_retry(
        f"{base_url}/embeddings",
        timeout=45.0,
        headers=headers,
        json_payload={"model": model, "input": texts, "dimensions": dim},
    )
    if resp.status_code != 200:
        raise RuntimeError(redact_secrets(f"Embedding HTTP {resp.status_code}: {resp.text[:240]}"))
    data = resp.json()
    items = sorted(data.get("data") or [], key=lambda x: int(x.get("index", 0)))
    vectors = [[float(v) for v in (it.get("embedding") or [])] for it in items]
    tokens = int((data.get("usage") or {}).get("total_tokens") or 0)
    return vectors, tokens


def _l2_normalize(vec: list[float]) -> array:
    arr = array("f", vec)
    norm = math.sqrt(sum(x * x for x in arr))
    if norm > 1e-9:
        for i in range(len(arr)):
            arr[i] /= norm
    return arr


def refresh_audio_embedding_sync(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    audio_id: int,
    main_conn: sqlite3.Connection | None = None,
) -> bool:
    emb_cfg = get_embedding_config(cfg)
    if not emb_cfg.get("enabled"):
        return False
    row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (audio_id,)).fetchone()
    if not row:
        return False
    text = _build_audio_embed_text(dict(row))
    if not text:
        return False
    chash = _audio_embed_hash(text, emb_cfg["model"], emb_cfg["dim"])
    existing = audio_conn.execute(
        "SELECT content_hash FROM audio_embeddings WHERE audio_id = ?", (audio_id,)
    ).fetchone()
    if existing and existing["content_hash"] == chash:
        return True
    try:
        vectors, tokens = _embed_texts_batch([text], emb_cfg)
        if not vectors or not vectors[0]:
            return False
        norm_arr = _l2_normalize(vectors[0])
        audio_conn.execute(
            """
            INSERT INTO audio_embeddings (audio_id, model, dim, content_hash, vector, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(audio_id) DO UPDATE SET
                model=excluded.model, dim=excluded.dim, content_hash=excluded.content_hash,
                vector=excluded.vector, updated_at=excluded.updated_at
            """,
            (audio_id, emb_cfg["model"], len(norm_arr), chash, norm_arr.tobytes(), utc_now_iso()),
        )
        audio_conn.commit()
        if main_conn is not None and tokens > 0:
            record_ai_usage(
                main_conn,
                purpose="audio_embedding",
                provider=emb_cfg["provider"],
                model=emb_cfg["model"],
                prompt_tokens=tokens,
                output_tokens=0,
                total_tokens=tokens,
                estimated_cost_usd=estimate_cost_usd(emb_cfg["model"], tokens, 0),
            )
            main_conn.commit()
        with _AUDIO_EMBED_LOCK:
            _AUDIO_INDEX_CACHE["key"] = None
        return True
    except Exception:
        return False


def refresh_audio_embedding_async(cfg: dict[str, Any], audio_id: int) -> None:
    def _worker() -> None:
        aconn = init_audio_db(cfg)
        try:
            refresh_audio_embedding_sync(aconn, cfg, audio_id)
        finally:
            aconn.close()

    threading.Thread(target=_worker, daemon=True).start()


def rebuild_audio_embeddings_batch(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    force: bool = False,
) -> dict[str, Any]:
    emb_cfg = get_embedding_config(cfg)
    if not emb_cfg.get("enabled"):
        return {"ok": False, "reason": "embedding_disabled", "updated": 0}
    rows = audio_conn.execute("SELECT * FROM audio_assets ORDER BY id ASC").fetchall()
    existing = {
        int(r["audio_id"]): str(r["content_hash"])
        for r in audio_conn.execute("SELECT audio_id, content_hash FROM audio_embeddings").fetchall()
    }
    pending: list[tuple[int, str, str]] = []
    for r in rows:
        d = dict(r)
        text = _build_audio_embed_text(d)
        if not text:
            continue
        chash = _audio_embed_hash(text, emb_cfg["model"], emb_cfg["dim"])
        if force or existing.get(int(d["id"])) != chash:
            pending.append((int(d["id"]), text, chash))

    updated = 0
    for i in range(0, len(pending), 32):
        batch = pending[i : i + 32]
        vecs, _ = _embed_texts_batch([x[1] for x in batch], emb_cfg)
        now = utc_now_iso()
        for (aid, _, chash), vec in zip(batch, vecs):
            if not vec:
                continue
            arr = _l2_normalize(vec)
            audio_conn.execute(
                """
                INSERT INTO audio_embeddings (audio_id, model, dim, content_hash, vector, updated_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(audio_id) DO UPDATE SET
                    model=excluded.model, dim=excluded.dim, content_hash=excluded.content_hash,
                    vector=excluded.vector, updated_at=excluded.updated_at
                """,
                (aid, emb_cfg["model"], len(arr), chash, arr.tobytes(), now),
            )
            updated += 1
        audio_conn.commit()
    with _AUDIO_EMBED_LOCK:
        _AUDIO_INDEX_CACHE["key"] = None
    return {"ok": True, "total": len(rows), "updated": updated}


def archive_audio_into_vault(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    src_path: Path,
    meta: dict[str, Any],
    *,
    transfer_mode: str = "copy",
    original_filename: str = "",
    original_rel_path: str = "",
    source_origin: str = "local",
    online_provider: str = "",
    online_id: str = "",
    license_info: str = "",
    prompt_used: str = "",
    precomputed_probe: dict[str, Any] | None = None,
    skip_embed: bool = False,
) -> dict[str, Any]:
    """
    Place an audio file under 全局智能音频总库/{音乐|音效}/{category}/{title_cn}{ext},
    register into audio_assets + audio_assets_fts, and refresh embedding.
    """
    root_info = get_audio_vault_root(cfg)
    vault_root = root_info["path"]
    if vault_root is None or not root_info.get("writable"):
        raise RuntimeError("全局智能音频总库目录未挂载或不可写")

    kind = normalize_audio_kind(meta.get("audio_kind") or "sfx")
    cat = normalize_audio_category(kind, meta.get("category") or "")
    kind_dir_name = "音乐" if kind == "music" else "音效"
    dest_dir = vault_root / kind_dir_name / cat
    dest_dir.mkdir(parents=True, exist_ok=True)

    ext = src_path.suffix.lower()
    if ext not in AUDIO_EXTENSIONS:
        ext = ".mp3"
    title_cn = sanitize_cn_title(meta.get("title_cn") or original_filename or src_path.stem)

    in_place_inside_root = False
    if transfer_mode == "register_existing":
        try:
            src_res = src_path.resolve()
            vr_res = vault_root.resolve()
            src_res.relative_to(vr_res)
            in_place_inside_root = True
        except ValueError:
            in_place_inside_root = False

    if in_place_inside_root:
        dest_path = src_path.resolve()
        vault_subpath = dest_path.relative_to(vault_root.resolve()).as_posix()
    elif transfer_mode == "register_existing" and src_path.parent.resolve() == dest_dir.resolve():
        dest_path = src_path
        vault_subpath = f"{kind_dir_name}/{cat}/{dest_path.name}"
    else:
        dest_path = _unique_vault_dest(dest_dir, title_cn, ext)
        if transfer_mode == "move":
            shutil.move(str(src_path), str(dest_path))
        elif transfer_mode == "hardlink":
            try:
                os.link(str(src_path), str(dest_path))
            except OSError:
                shutil.copy2(str(src_path), str(dest_path))
        else:
            shutil.copy2(str(src_path), str(dest_path))
        vault_subpath = f"{kind_dir_name}/{cat}/{dest_path.name}"

    probe = precomputed_probe or probe_audio_metadata_and_peaks(dest_path)
    fp = compute_file_fingerprint(src_path if (transfer_mode != "move" and src_path.exists()) else dest_path)
    rel_prefix = str(root_info.get("rel_prefix") or "audio_vault").strip("/")
    relative_path = f"{rel_prefix}/{vault_subpath}"
    uid = hashlib.sha1(f"audio|{vault_subpath}".encode("utf-8")).hexdigest()[:24]
    now = utc_now_iso()
    scopes = normalize_scopes(meta.get("scopes"), default_scope=str(root_info.get("default_scope") or "all"))
    tags = meta.get("tags") if isinstance(meta.get("tags"), list) else []
    if cat not in tags:
        tags = [cat, *tags]

    cur = audio_conn.execute(
        """
        INSERT INTO audio_assets (
            audio_uid, source_fingerprint, audio_kind, category, title_cn, filename,
            original_filename, original_rel_path, ext, mount_id, relative_path, vault_subpath,
            file_size, duration, sample_rate, channels, bpm_feel, is_instrumental, mood, summary,
            tags, scopes, source_origin, online_provider, online_id, license_info, prompt_used,
            marks, waveform_peaks, is_favorite, user_notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '[]', ?, 0, '', ?, ?)
        """,
        (
            uid,
            fp,
            kind,
            cat,
            title_cn,
            dest_path.name,
            original_filename or src_path.name,
            original_rel_path,
            ext,
            str(root_info.get("mount_id") or "local"),
            relative_path,
            vault_subpath,
            int(dest_path.stat().st_size),
            float(probe.get("duration") or 0.0),
            int(probe.get("sample_rate") or 44100),
            int(probe.get("channels") or 2),
            normalize_bpm_feel(meta.get("bpm_feel") or "中速"),
            1 if bool(meta.get("is_instrumental", 1)) else 0,
            str(meta.get("mood") or "").strip(),
            str(meta.get("summary") or "").strip(),
            json.dumps(tags[:6], ensure_ascii=False),
            json.dumps(scopes, ensure_ascii=False),
            source_origin,
            online_provider,
            online_id,
            license_info,
            prompt_used,
            json.dumps(probe.get("waveform_peaks") or [], ensure_ascii=False),
            now,
            now,
        ),
    )
    aid = int(cur.lastrowid)
    sync_audio_fts(audio_conn, aid)
    audio_conn.commit()
    checkpoint_wal(audio_conn, "PASSIVE")
    if not skip_embed:
        refresh_audio_embedding_async(cfg, aid)
    row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (aid,)).fetchone()
    return decode_audio_row(row, cfg)


def _scope_sql_clause(scope_mode: str) -> tuple[str, list[Any]]:
    sm = (scope_mode or "all").strip().lower()
    if sm in ("", "all", "common"):
        return "1=1", []
    return "1=1", []


def get_audio_bootstrap_data(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    scope_mode: str = "all",
) -> dict[str, Any]:
    trim_recent_online_downloads(audio_conn, RECENT_ONLINE_LIMIT)
    root_info = get_audio_vault_root(cfg)
    scope_sql, scope_params = _scope_sql_clause(scope_mode)

    counts_row = audio_conn.execute(
        f"""
        SELECT
            COUNT(*) AS total_count,
            COALESCE(SUM(CASE WHEN audio_kind = 'music' THEN 1 ELSE 0 END), 0) AS music_count,
            COALESCE(SUM(CASE WHEN audio_kind = 'sfx' THEN 1 ELSE 0 END), 0) AS sfx_count,
            COALESCE(SUM(CASE WHEN source_origin = 'online' THEN 1 ELSE 0 END), 0) AS online_count,
            COALESCE(SUM(CASE WHEN source_origin = 'ai' THEN 1 ELSE 0 END), 0) AS ai_count,
            COALESCE(SUM(CASE WHEN source_origin = 'local' THEN 1 ELSE 0 END), 0) AS local_count,
            COALESCE(SUM(CASE WHEN is_favorite = 1 THEN 1 ELSE 0 END), 0) AS favorite_count
        FROM audio_assets
        WHERE {scope_sql}
        """,
        scope_params,
    ).fetchone()

    cat_rows = audio_conn.execute(
        f"""
        SELECT audio_kind, category, COUNT(*) AS cnt
        FROM audio_assets
        WHERE {scope_sql}
        GROUP BY audio_kind, category
        """,
        scope_params,
    ).fetchall()
    cat_map = {(r["audio_kind"], r["category"]): int(r["cnt"]) for r in cat_rows}

    total_all = int(audio_conn.execute("SELECT COUNT(*) FROM audio_assets").fetchone()[0] or 0)
    emb_count = int(audio_conn.execute("SELECT COUNT(*) FROM audio_embeddings").fetchone()[0] or 0)
    ap = cfg.get("audio_plugin") or {}
    eff_cfg = build_effective_audio_cfg(cfg)
    return {
        "enabled": bool(ap.get("enabled", True)),
        "scope_mode": scope_mode,
        "default_scope": str(root_info.get("default_scope") or "all"),
        "multi_channel_enabled": bool(ap.get("multi_channel_enabled", False)),
        "ai_mode": str(ap.get("ai_mode") or "global"),
        "recent_online_limit": RECENT_ONLINE_LIMIT,
        "vault_root": {
            "path": str(root_info["path"] or ""),
            "mac_path": str(root_info["path"] or ""),
            "writable": bool(root_info.get("writable")),
        },
        "stats": {
            "total_count": int(counts_row["total_count"] or 0),
            "total_all_channels": total_all,
            "music_count": int(counts_row["music_count"] or 0),
            "sfx_count": int(counts_row["sfx_count"] or 0),
            "online_count": int(counts_row["online_count"] or 0),
            "ai_count": int(counts_row["ai_count"] or 0),
            "local_count": int(counts_row["local_count"] or 0),
            "favorite_count": int(counts_row["favorite_count"] or 0),
            "embedding_count": emb_count,
        },
        "taxonomy": {
            "music": [{"name": c, "count": cat_map.get(("music", c), 0)} for c in MUSIC_CATEGORIES],
            "sfx": [{"name": c, "count": cat_map.get(("sfx", c), 0)} for c in SFX_CATEGORIES],
        },
        "providers": {
            "openverse": True,
            "wikimedia": True,
            "freesound_configured": bool(str(ap.get("freesound_api_key") or "").strip()),
            "jamendo_configured": bool(str(ap.get("jamendo_client_id") or "").strip()),
            "lyria_configured": bool(str(((eff_cfg.get("ai") or {}).get("gemini") or {}).get("api_key") or "").strip()),
            "music_model_clip": str(ap.get("music_model_clip") or "lyria-3-clip-preview"),
            "music_model_full": str(ap.get("music_model_full") or "lyria-3.5"),
        },
    }


def _load_audio_vectors(audio_conn: sqlite3.Connection, emb_cfg: dict[str, Any]) -> dict[int, array]:
    db_path = str(audio_conn.execute("PRAGMA database_list").fetchone()[2] or "")
    cnt_row = audio_conn.execute("SELECT COUNT(*), COALESCE(MAX(updated_at), '') FROM audio_embeddings").fetchone()
    cache_key = f"{db_path}|{emb_cfg['model']}|{emb_cfg['dim']}|{cnt_row[0]}|{cnt_row[1]}"
    with _AUDIO_EMBED_LOCK:
        if _AUDIO_INDEX_CACHE["key"] == cache_key:
            return _AUDIO_INDEX_CACHE["vectors"]

    vecs: dict[int, array] = {}
    for r in audio_conn.execute(
        "SELECT audio_id, vector FROM audio_embeddings WHERE model = ? AND dim = ?",
        (emb_cfg["model"], int(emb_cfg["dim"])),
    ).fetchall():
        arr = array("f")
        arr.frombytes(r["vector"])
        vecs[int(r["audio_id"])] = arr

    with _AUDIO_EMBED_LOCK:
        _AUDIO_INDEX_CACHE["key"] = cache_key
        _AUDIO_INDEX_CACHE["vectors"] = vecs
    return vecs


def search_audio_assets(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    *,
    q: str = "",
    audio_kind: str = "",
    category: str = "",
    source_origin: str = "",
    scope_mode: str = "all",
    bpm_feel: str = "",
    instrumental_only: bool = False,
    favorite_only: bool = False,
    min_duration: float | None = None,
    max_duration: float | None = None,
    semantic: bool = True,
    sort: str = "newest",
    page: int = 1,
    page_size: int = 36,
) -> dict[str, Any]:
    scope_sql, scope_params = _scope_sql_clause(scope_mode)
    where = [scope_sql]
    params: list[Any] = list(scope_params)

    if audio_kind in ("music", "sfx"):
        where.append("audio_kind = ?")
        params.append(audio_kind)
    if category:
        where.append("category = ?")
        params.append(category)
    if source_origin in ("local", "online", "ai"):
        where.append("source_origin = ?")
        params.append(source_origin)
    if bpm_feel in VALID_BPM_FEELS:
        where.append("bpm_feel = ?")
        params.append(bpm_feel)
    if instrumental_only:
        where.append("is_instrumental = 1")
    if favorite_only:
        where.append("is_favorite = 1")
    if min_duration is not None:
        where.append("duration >= ?")
        params.append(float(min_duration))
    if max_duration is not None:
        where.append("duration <= ?")
        params.append(float(max_duration))

    where_sql = " AND ".join(where)
    clean_q = (q or "").strip()

    if not clean_q:
        order_sql = "created_at DESC, id DESC"
        if sort == "duration_asc":
            order_sql = "duration ASC, id DESC"
        elif sort == "duration_desc":
            order_sql = "duration DESC, id DESC"
        elif sort == "name":
            order_sql = "title_cn ASC, id DESC"
        total = int(audio_conn.execute(f"SELECT COUNT(*) FROM audio_assets WHERE {where_sql}", params).fetchone()[0] or 0)
        offset = max(0, (page - 1) * page_size)
        rows = audio_conn.execute(
            f"SELECT * FROM audio_assets WHERE {where_sql} ORDER BY {order_sql} LIMIT ? OFFSET ?",
            [*params, page_size, offset],
        ).fetchall()
        return {
            "items": [decode_audio_row(r, cfg) for r in rows],
            "total": total,
            "page": page,
            "page_size": page_size,
            "semantic_hits": 0,
        }

    # Hybrid lexical + semantic search
    candidates = audio_conn.execute(f"SELECT * FROM audio_assets WHERE {where_sql}", params).fetchall()
    tokens = [tok.lower() for tok in re.split(r"[\s,，、/]+", clean_q) if tok.strip()]
    q_low = clean_q.lower()
    lex_scores: dict[int, float] = {}
    cand_map: dict[int, sqlite3.Row] = {}

    fts_ids: set[int] = set()
    try:
        fts_term = " ".join(f'"{t}"' for t in tokens if len(t) >= 2)
        if fts_term:
            for r in audio_conn.execute(
                "SELECT audio_id FROM audio_assets_fts WHERE audio_assets_fts MATCH ? LIMIT 400", (fts_term,)
            ).fetchall():
                fts_ids.add(int(r["audio_id"]))
    except sqlite3.DatabaseError:
        pass

    for r in candidates:
        aid = int(r["id"])
        cand_map[aid] = r
        title = str(r["title_cn"] or "").lower()
        orig = str(r["original_filename"] or "").lower()
        orig_stem = Path(orig).stem.lower() if orig else ""
        fname = str(r["filename"] or "").lower()
        cat = str(r["category"] or "").lower()
        mood = str(r["mood"] or "").lower()
        summary = str(r["summary"] or "").lower()
        tags = str(r["tags"] or "").lower()
        notes = str(r["user_notes"] or "").lower()
        score = 0.0
        if q_low and (q_low == orig_stem or q_low == orig):
            score += 8.0
        if q_low in title:
            score += 4.5
        if q_low in orig or q_low in fname:
            score += 4.5
        if q_low in cat or q_low in tags:
            score += 3.2
        if q_low in summary or q_low in mood or q_low in notes:
            score += 2.2
        for tok in tokens:
            if tok == orig_stem or tok == orig:
                score += 6.0
            elif tok in title or tok in orig or tok in fname:
                score += 2.4
            elif tok in tags or tok in cat:
                score += 1.5
            elif tok in summary or tok in mood or tok in notes:
                score += 1.0
        if aid in fts_ids:
            score += 1.2
        if score > 0:
            lex_scores[aid] = score

    sem_scores: dict[int, float] = {}
    if semantic:
        emb_cfg = get_embedding_config(cfg)
        if emb_cfg.get("enabled"):
            try:
                vecs = _load_audio_vectors(audio_conn, emb_cfg)
                if vecs:
                    q_vecs, _ = _embed_texts_batch([clean_q], emb_cfg)
                    if q_vecs and q_vecs[0]:
                        qv = _l2_normalize(q_vecs[0])
                        for aid in cand_map:
                            av = vecs.get(aid)
                            if av is not None and len(av) == len(qv):
                                sim = sum(x * y for x, y in zip(qv, av))
                                if sim >= 0.60:
                                    sem_scores[aid] = sim
            except Exception:
                pass

    merged_ids = set(lex_scores.keys()) | set(sem_scores.keys())
    scored: list[tuple[float, str, int]] = []
    for aid in merged_ids:
        l_sc = lex_scores.get(aid, 0.0)
        s_sc = sem_scores.get(aid, 0.0)
        final_sc = l_sc * 1.4 + s_sc * 4.5
        scored.append((final_sc, str(cand_map[aid]["created_at"]), aid))

    scored.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
    total = len(scored)
    offset = max(0, (page - 1) * page_size)
    page_ids = [x[2] for x in scored[offset : offset + page_size]]
    items = [decode_audio_row(cand_map[aid], cfg) for aid in page_ids]
    return {
        "items": items,
        "total": total,
        "page": page,
        "page_size": page_size,
        "semantic_hits": len(sem_scores),
    }


def validate_online_audio_url(raw_url: str) -> str:
    url = str(raw_url or "").strip()
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        raise ValueError("不支持的音频链接协议")
    host = p.hostname.lower()
    if host in ("localhost", "127.0.0.1", "0.0.0.0") or host.endswith(".local"):
        raise PermissionError("禁止访问内网或本机地址")
    try:
        ip = ipaddress.ip_address(host)
        if ip.is_private or ip.is_loopback or ip.is_link_local:
            raise PermissionError("禁止访问内网 IP")
    except ValueError:
        pass
    allowed = any(host == h or host.endswith("." + h) for h in _ALLOWED_ONLINE_HOSTS)
    if not allowed:
        raise PermissionError(f"音频域名不在开源白名单内: {host}")
    return url


def expand_chinese_audio_query(query: str, audio_kind: str, cfg: dict[str, Any], main_conn: sqlite3.Connection | None = None) -> list[str]:
    clean = (query or "").strip()
    if not clean:
        return ["ambient calm"]
    if not re.search(r"[\u4e00-\u9fff]", clean):
        return [clean]

    # Fast local dictionary check first
    dict_hits: list[str] = []
    for zh, en in _BILINGUAL_QUERY_HINTS.items():
        if zh in clean and en not in dict_hits:
            dict_hits.append(en)

    try:
        kind_hint = "background music" if audio_kind == "music" else ("sound effect" if audio_kind == "sfx" else "music or sound effect")
        prompt = (
            f"将下面这个影视剪辑音频检索词翻译扩展成 2 个最适合在 Openverse / Wikimedia 开源曲库命中的简短英文搜索词（每组严格控制在 1 至 2 个英文单词，目标类型：{kind_hint}）。\n"
            f"中文检索词：{clean}\n"
            '严格输出 JSON：{"queries": ["2个单词短语1", "2个单词短语2"]}'
        )
        res = _call_gemini_text_json(prompt, cfg, main_conn, task_type="audio_query_translate", temperature=0.1)
        ai_qs = [str(x).strip() for x in (res.get("queries") or []) if str(x).strip() and not re.search(r"[\u4e00-\u9fff]", str(x))]
        if ai_qs:
            combined = ai_qs + dict_hits[:2]
            seen: list[str] = []
            for q in combined:
                if q and q not in seen:
                    seen.append(q)
            return seen[:3]
    except Exception:
        pass

    if dict_hits:
        return [d.split()[0] + (" " + d.split()[1] if len(d.split()) > 1 else "") for d in dict_hits[:2]]
    return ["chinese ambient" if audio_kind == "music" else "sound effect"]


def _search_openverse_audio(query: str, limit: int = 12) -> list[dict[str, Any]]:
    try:
        with _make_httpx_client(timeout=12.0) as client:
            r = client.get(
                "https://api.openverse.org/v1/audio/",
                params={"q": query, "page_size": min(20, limit), "license_type": "commercial"},
                headers={"User-Agent": "KoshowMediaVault/2.0"},
            )
        if r.status_code != 200:
            return []
        results = r.json().get("results") or []
        out: list[dict[str, Any]] = []
        for it in results:
            audio_url = str(it.get("url") or "").strip()
            if not audio_url:
                continue
            try:
                validate_online_audio_url(audio_url)
            except Exception:
                continue
            dur_ms = float(it.get("duration") or 0)
            dur_s = round(dur_ms / 1000.0, 1) if dur_ms > 1000 else round(dur_ms, 1)
            raw_title = str(it.get("title") or "Openverse Audio").strip()
            wf_url = str(it.get("waveform") or "").strip()
            out.append({
                "provider": "openverse",
                "provider_label": "Openverse",
                "online_id": str(it.get("id") or ""),
                "title": raw_title,
                "title_en": raw_title,
                "title_cn": "",
                "creator": str(it.get("creator") or "CC Author").strip(),
                "duration": dur_s,
                "license": f"{str(it.get('license') or 'CC').upper()} {it.get('license_version') or ''}".strip(),
                "audio_url": audio_url,
                "waveform_url": wf_url,
                "preview_proxy_url": f"/api/audio/online/preview?url={quote(audio_url, safe='')}",
                "tags": [str(t.get("name") or t) for t in (it.get("tags") or [])[:5] if t],
            })
        return out
    except Exception:
        return []


def _search_wikimedia_audio(query: str, limit: int = 12) -> list[dict[str, Any]]:
    try:
        with _make_httpx_client(timeout=12.0) as client:
            r = client.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "format": "json",
                    "generator": "search",
                    "gsrnamespace": "6",
                    "gsrsearch": f"{query} filetype:audio",
                    "gsrlimit": min(20, limit),
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime|extmetadata",
                },
                headers={"User-Agent": "KoshowMediaVault/2.0 (contact: local-vault)"},
            )
        if r.status_code != 200:
            return []
        pages = ((r.json().get("query") or {}).get("pages") or {}).values()
        out: list[dict[str, Any]] = []
        for p in pages:
            infos = p.get("imageinfo") or []
            if not infos:
                continue
            info = infos[0]
            audio_url = str(info.get("url") or "").strip()
            mime = str(info.get("mime") or "").lower()
            if not audio_url or ("audio" not in mime and "ogg" not in mime):
                continue
            try:
                validate_online_audio_url(audio_url)
            except Exception:
                continue
            extmeta = info.get("extmetadata") or {}
            lic = str((extmeta.get("LicenseShortName") or {}).get("value") or "CC / Public Domain")
            artist = re.sub(r"<[^>]+>", "", str((extmeta.get("Artist") or {}).get("value") or "Wikimedia Contributor")).strip()
            raw_title = str(p.get("title") or "").removeprefix("File:")
            clean_title = Path(raw_title).stem.replace("_", " ")
            out.append({
                "provider": "wikimedia",
                "provider_label": "Wikimedia Commons",
                "online_id": str(p.get("pageid") or clean_title),
                "title": clean_title,
                "title_en": clean_title,
                "title_cn": "",
                "creator": artist[:48],
                "duration": float(info.get("duration") or 0.0),
                "license": lic,
                "audio_url": audio_url,
                "waveform_url": "",
                "preview_proxy_url": f"/api/audio/online/preview?url={quote(audio_url, safe='')}",
                "tags": [],
            })
        return out
    except Exception:
        return []


def _search_freesound_audio(query: str, api_key: str, limit: int = 12) -> list[dict[str, Any]]:
    if not api_key:
        return []
    try:
        with _make_httpx_client(timeout=12.0) as client:
            r = client.get(
                "https://freesound.org/apiv2/search/text/",
                params={
                    "query": query,
                    "page_size": min(20, limit),
                    "fields": "id,name,duration,username,license,previews,tags",
                    "token": api_key,
                },
            )
        if r.status_code != 200:
            return []
        out: list[dict[str, Any]] = []
        for it in (r.json().get("results") or []):
            previews = it.get("previews") or {}
            audio_url = str(previews.get("preview-hq-mp3") or previews.get("preview-lq-mp3") or "").strip()
            if not audio_url:
                continue
            try:
                validate_online_audio_url(audio_url)
            except Exception:
                continue
            raw_name = str(it.get("name") or "Freesound SFX").strip()
            out.append({
                "provider": "freesound",
                "provider_label": "Freesound",
                "online_id": str(it.get("id") or ""),
                "title": raw_name,
                "title_en": raw_name,
                "title_cn": "",
                "creator": str(it.get("username") or "Freesound").strip(),
                "duration": round(float(it.get("duration") or 0.0), 1),
                "license": str(it.get("license") or "CC").split("/")[-2] if "/" in str(it.get("license") or "") else str(it.get("license") or "CC"),
                "audio_url": audio_url,
                "waveform_url": "",
                "preview_proxy_url": f"/api/audio/online/preview?url={quote(audio_url, safe='')}",
                "tags": [str(t) for t in (it.get("tags") or [])[:5]],
            })
        return out
    except Exception:
        return []


def _search_jamendo_audio(query: str, client_id: str, limit: int = 12) -> list[dict[str, Any]]:
    if not client_id:
        return []
    try:
        with _make_httpx_client(timeout=12.0) as client:
            r = client.get(
                "https://api.jamendo.com/v3.0/tracks/",
                params={
                    "client_id": client_id,
                    "format": "json",
                    "limit": min(20, limit),
                    "search": query,
                    "audioformat": "mp32",
                },
            )
        if r.status_code != 200:
            return []
        out: list[dict[str, Any]] = []
        for it in (r.json().get("results") or []):
            audio_url = str(it.get("audiodownload") or it.get("audio") or "").strip()
            if not audio_url:
                continue
            try:
                validate_online_audio_url(audio_url)
            except Exception:
                continue
            raw_name = str(it.get("name") or "Jamendo Track").strip()
            out.append({
                "provider": "jamendo",
                "provider_label": "Jamendo Music",
                "online_id": str(it.get("id") or ""),
                "title": raw_name,
                "title_en": raw_name,
                "title_cn": "",
                "creator": str(it.get("artist_name") or "Jamendo Artist").strip(),
                "duration": round(float(it.get("duration") or 0.0), 1),
                "license": str(it.get("license_ccurl") or "CC License"),
                "audio_url": audio_url,
                "waveform_url": "",
                "preview_proxy_url": f"/api/audio/online/preview?url={quote(audio_url, safe='')}",
                "tags": [],
            })
        return out
    except Exception:
        return []


def _search_mixkit_audio(query: str, audio_kind: str = "", limit: int = 12) -> list[dict[str, Any]]:
    """Query Mixkit CDN-backed royalty-free SFX & music pages (reachable cleanly without VPN in China)."""
    raw_slug = re.sub(r"[^a-z0-9]+", "-", str(query or "").lower()).strip("-") or "ambient"
    slugs = [raw_slug]
    if "-" in raw_slug:
        first_word = raw_slug.split("-", 1)[0]
        if first_word and first_word not in slugs:
            slugs.append(first_word)

    urls_to_try: list[tuple[str, str]] = []
    for sl in slugs:
        if audio_kind != "music":
            urls_to_try.append((f"https://mixkit.co/free-sound-effects/discover/{sl}/", "sfx"))
            urls_to_try.append((f"https://mixkit.co/free-sound-effects/{sl}/", "sfx"))
        if audio_kind != "sfx":
            urls_to_try.append((f"https://mixkit.co/free-stock-music/discover/{sl}/", "music"))
            urls_to_try.append((f"https://mixkit.co/free-stock-music/{sl}/", "music"))

    out: list[dict[str, Any]] = []
    seen_urls: set[str] = set()
    browser_headers = {
        "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        with _make_httpx_client(timeout=8.0, follow_redirects=True) as client:
            for page_url, kind_hint in urls_to_try:
                if len(out) >= limit:
                    break
                try:
                    r = client.get(page_url, headers=browser_headers)
                except Exception:
                    continue
                if r.status_code != 200 or "assets.mixkit.co" not in r.text:
                    continue
                page_html = r.text
                for m in re.finditer(r'data-audio-player-preview-url-value="(https://assets\.mixkit\.co/[^"]+\.mp3)"', page_html):
                    audio_url = m.group(1).strip()
                    if audio_url in seen_urls:
                        continue
                    try:
                        validate_online_audio_url(audio_url)
                    except Exception:
                        continue
                    tail = page_html[m.end() : m.end() + 3400]
                    tm = re.search(r'class="item-grid-card__title"[^>]*>([^<]+)<', tail)
                    raw_title = html.unescape(tm.group(1)).strip() if tm else f"Mixkit {kind_hint.upper()}"
                    dm = re.search(r'data-test-id="duration"[^>]*>\s*(\d+):(\d{2})\s*<', tail)
                    if not dm:
                        dm = re.search(r'item-grid-[a-z-]+__meta-time[^>]*>\s*(\d+):(\d{2})\s*<', tail)
                    dur_sec = float(int(dm.group(1)) * 60 + int(dm.group(2))) if dm else 0.0
                    oid = Path(urlparse(audio_url).path).stem.replace("-preview", "")
                    is_music = "/music/" in audio_url
                    seen_urls.add(audio_url)
                    out.append({
                        "provider": "mixkit",
                        "provider_label": "Mixkit极速",
                        "online_id": f"{'m' if is_music else 's'}_{oid}",
                        "title": raw_title,
                        "title_en": raw_title,
                        "title_cn": "",
                        "creator": "Mixkit",
                        "audio_kind": "music" if is_music else "sfx",
                        "duration": dur_sec,
                        "license": "Mixkit Free License",
                        "audio_url": audio_url,
                        "waveform_url": "",
                        "preview_proxy_url": f"/api/audio/online/preview?url={quote(audio_url, safe='')}",
                        "tags": [raw_slug, "mixkit"],
                    })
                    if len(out) >= limit:
                        break
    except Exception:
        return out
    return out


def _translate_online_titles_to_cn(
    items: list[dict[str, Any]],
    user_query: str,
    cfg: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
) -> None:
    """Batch-translate English open-source audio titles into crisp Simplified Chinese names."""
    pending: list[tuple[int, str]] = []
    for idx, it in enumerate(items[:25]):
        orig = str(it.get("title_en") or it.get("title") or "").strip()
        it["title_en"] = orig
        if re.search(r"[\u4e00-\u9fff]", orig):
            it["title_cn"] = sanitize_cn_title(orig, fallback=orig)
        else:
            pending.append((idx, orig))

    if pending:
        try:
            payload_items = [{"idx": idx, "title": title[:80]} for idx, title in pending]
            prompt = (
                "你是影视音频库中文命名助手。请将下面这批开源曲库的英文音频标题翻译为自然、直观的**简体中文短名**（每条 4 至 14 个汉字，去掉扩展名 .wav/.mp3、无意义数字编号和作者水印）。\n"
                f"用户检索语境：{user_query}\n"
                f"待译列表：{json.dumps(payload_items, ensure_ascii=False)}\n\n"
                '严格只输出 JSON：{"translations": [{"idx": 0, "title_cn": "简体中文短名"}]}'
            )
            res = _call_gemini_text_json(prompt, cfg, main_conn, task_type="audio_online_translate", temperature=0.1)
            trans_map = {
                int(entry.get("idx")): sanitize_cn_title(str(entry.get("title_cn") or ""), fallback="")
                for entry in (res.get("translations") or [])
                if isinstance(entry, dict) and entry.get("idx") is not None
            }
            for idx, orig in pending:
                if trans_map.get(idx):
                    items[idx]["title_cn"] = trans_map[idx]
        except Exception:
            pass

    q_hint = sanitize_cn_title(user_query, fallback="开源音频")
    for idx, it in enumerate(items):
        if not str(it.get("title_cn") or "").strip():
            it["title_cn"] = f"{q_hint}候选{idx + 1}"


def fetch_openverse_waveform_peaks(waveform_url: str, bins: int = 96) -> list[float]:
    """Fetch Openverse precomputed waveform JSON points and downsample into 96 normalized bars."""
    safe_url = validate_online_audio_url(waveform_url)
    with _make_httpx_client(timeout=6.0) as client:
        r = client.get(safe_url, headers={"User-Agent": "KoshowMediaVault/2.0"})
    if r.status_code != 200:
        raise RuntimeError(f"波形数据不可用 HTTP {r.status_code}")
    data = r.json()
    pts = [float(p) for p in (data.get("points") or []) if isinstance(p, (int, float))]
    if len(pts) < 8:
        raise ValueError("波形点阵为空")
    step = max(1, len(pts) // bins)
    sampled: list[float] = []
    for i in range(bins):
        seg = pts[i * step : (i + 1) * step]
        sampled.append(max((abs(v) for v in seg), default=0.05))
    return _normalize_peaks(sampled, bins)


def search_online_opensource_audio(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    query: str,
    audio_kind: str = "",
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    en_queries = expand_chinese_audio_query(query, audio_kind, cfg, main_conn)
    primary_en = en_queries[0]
    ap = cfg.get("audio_plugin") or {}
    fs_key = str(ap.get("freesound_api_key") or "").strip()
    jm_id = str(ap.get("jamendo_client_id") or "").strip()

    tasks: list[Any] = []
    items: list[dict[str, Any]] = []
    with ThreadPoolExecutor(max_workers=5) as pool:
        tasks.append(pool.submit(_search_mixkit_audio, primary_en, audio_kind, 12))
        tasks.append(pool.submit(_search_openverse_audio, primary_en, 12))
        tasks.append(pool.submit(_search_wikimedia_audio, primary_en, 12))
        if fs_key and audio_kind != "music":
            tasks.append(pool.submit(_search_freesound_audio, primary_en, fs_key, 12))
        if jm_id and audio_kind != "sfx":
            tasks.append(pool.submit(_search_jamendo_audio, primary_en, jm_id, 12))
        for fut in tasks:
            try:
                items.extend(fut.result())
            except Exception:
                pass

    # Fallback second query if primary returned sparse results
    if len(items) < 4 and len(en_queries) > 1:
        items.extend(_search_mixkit_audio(en_queries[1], audio_kind, 10))
        items.extend(_search_wikimedia_audio(en_queries[1], 10))
        items.extend(_search_openverse_audio(en_queries[1], 10))

    existing_rows = audio_conn.execute(
        "SELECT id, online_provider, online_id FROM audio_assets WHERE online_provider != '' AND online_id != ''"
    ).fetchall()
    existing_map = {(str(r["online_provider"]), str(r["online_id"])): int(r["id"]) for r in existing_rows}

    dedup: dict[str, dict[str, Any]] = {}
    for it in items:
        key = f"{it['provider']}:{it['online_id']}"
        if key in dedup:
            continue
        vault_id = existing_map.get((it["provider"], it["online_id"]))
        it["already_in_vault"] = bool(vault_id)
        it["vault_audio_id"] = vault_id or 0
        dedup[key] = it

    provider_priority = {"mixkit": 0, "freesound": 1, "openverse": 2, "jamendo": 3, "wikimedia": 4}
    sorted_items = sorted(dedup.values(), key=lambda x: provider_priority.get(str(x.get("provider") or ""), 9))
    final_items = sorted_items[:25]
    _translate_online_titles_to_cn(final_items, query, cfg, main_conn=main_conn)

    return {
        "query": query,
        "expanded_queries": en_queries,
        "items": final_items,
    }


def _resolve_online_download_ext(raw_url: str, ctype: str) -> str:
    low_ct = str(ctype or "").lower()
    url_ext = Path(urlparse(raw_url).path).suffix.lower()
    if url_ext in AUDIO_EXTENSIONS:
        return url_ext
    if "wav" in low_ct:
        return ".wav"
    if "ogg" in low_ct or "opus" in low_ct:
        return ".ogg"
    if "flac" in low_ct:
        return ".flac"
    if "mp4" in low_ct or "m4a" in low_ct:
        return ".m4a"
    return ".mp3"


def _set_dl_job(task_id: str, **updates: Any) -> None:
    with _ONLINE_DL_LOCK:
        job = _ONLINE_DL_JOBS.get(task_id)
        if job is not None:
            job.update(updates)


def _snapshot_dl_job(job: dict[str, Any]) -> dict[str, Any]:
    return {
        "task_id": job["task_id"],
        "status": job["status"],
        "percent": int(job.get("percent") or 0),
        "stage_label": str(job.get("stage_label") or ""),
        "downloaded_bytes": int(job.get("downloaded_bytes") or 0),
        "total_bytes": int(job.get("total_bytes") or 0),
        "item": job.get("item"),
        "error": str(job.get("error") or ""),
    }


def start_online_download_task(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    """Start an async streaming online audio download. Defaults to ephemeral 30-day packaging cache unless save_to_vault=True."""
    raw_url = validate_online_audio_url(str(payload.get("audio_url") or ""))
    provider = str(payload.get("provider") or "online").strip()
    online_id = str(payload.get("online_id") or "").strip()
    raw_title = str(payload.get("title") or payload.get("title_en") or "在线开源音频").strip()
    title_cn_hint = str(payload.get("title_cn") or "").strip()
    hint_kind = str(payload.get("audio_kind") or "").strip()
    lic = str(payload.get("license") or "Open License").strip()
    save_to_vault = bool(payload.get("save_to_vault", False))
    dur_hint = float(payload.get("duration") or 0.0)

    now_ts = time.time()
    task_id = uuid.uuid4().hex[:16]
    cancel_ev = threading.Event()
    job_obj: dict[str, Any] = {
        "task_id": task_id,
        "status": "running",
        "percent": 2,
        "stage_label": "正在连接开源曲库源站...",
        "downloaded_bytes": 0,
        "total_bytes": 0,
        "item": None,
        "error": "",
        "created_ts": now_ts,
        "cancel_event": cancel_ev,
    }
    with _ONLINE_DL_LOCK:
        stale_ids = [
            tid for tid, jb in _ONLINE_DL_JOBS.items()
            if jb.get("status") in ("completed", "failed", "cancelled") and now_ts - float(jb.get("created_ts") or 0) > 900
        ]
        for tid in stale_ids:
            _ONLINE_DL_JOBS.pop(tid, None)
        _ONLINE_DL_JOBS[task_id] = job_obj

    def _worker() -> None:
        main_conn = None
        audio_conn = None
        try:
            base_cfg = load_config()
            main_conn = get_connection(base_cfg)
            eff_cfg = get_runtime_config(main_conn, base_cfg)
            audio_conn = init_audio_db(eff_cfg)

            if online_id:
                dup = audio_conn.execute(
                    "SELECT * FROM audio_assets WHERE online_provider = ? AND online_id = ?",
                    (provider, online_id),
                ).fetchone()
                if dup:
                    _set_dl_job(
                        task_id,
                        status="completed",
                        percent=100,
                        stage_label="库中已存在，无需重复下载",
                        item=decode_audio_row(dup, eff_cfg),
                    )
                    return

            with tempfile.TemporaryDirectory() as td:
                tmp_path: Path | None = None
                dl_start = time.time()
                max_bytes = 45 * 1024 * 1024
                max_dl_seconds = 90.0

                # Reuse buffered preview cache if user already auditioned this exact URL
                cache_bin, cache_meta = get_online_preview_cache_paths(raw_url)
                if cache_bin.exists() and cache_bin.stat().st_size > 0:
                    cached_ctype = ""
                    if cache_meta.exists():
                        try:
                            cached_ctype = str(json.loads(cache_meta.read_text(encoding="utf-8")).get("content_type") or "")
                        except Exception:
                            cached_ctype = ""
                    ext = _resolve_online_download_ext(raw_url, cached_ctype)
                    tmp_path = Path(td) / f"download{ext}"
                    shutil.copy2(str(cache_bin), str(tmp_path))
                    c_sz = tmp_path.stat().st_size
                    _set_dl_job(
                        task_id,
                        downloaded_bytes=c_sz,
                        total_bytes=c_sz,
                        percent=76,
                        stage_label="命中试听缓存，正在进入 AI 听音命名（76%）...",
                    )
                else:
                    timeout_cfg = httpx.Timeout(connect=10.0, read=20.0, write=15.0, pool=10.0)
                    downloaded = 0
                    total_len = 0
                    ext = _resolve_online_download_ext(raw_url, "")
                    tmp_path = Path(td) / f"download{ext}"
                    for attempt in range(3):
                        if cancel_ev.is_set():
                            raise _DownloadCancelled()
                        if time.time() - dl_start > max_dl_seconds:
                            raise TimeoutError("下载耗时超过 90 秒超时上限，已自动中断并清理临时缓存")
                        req_headers = {"User-Agent": "KoshowMediaVault/2.0"}
                        if attempt > 0 and downloaded > 0:
                            req_headers["Range"] = f"bytes={downloaded}-"
                            _set_dl_job(
                                task_id,
                                stage_label=f"网络波动，正在断点续传（第 {attempt + 1} 次）...",
                            )
                        try:
                            with _make_httpx_client(timeout=timeout_cfg, follow_redirects=True) as client:
                                with client.stream("GET", raw_url, headers=req_headers) as resp:
                                    if resp.status_code not in (200, 206):
                                        raise RuntimeError(f"源站返回 HTTP {resp.status_code}")
                                    is_resume = resp.status_code == 206 and downloaded > 0
                                    if not is_resume:
                                        downloaded = 0
                                        total_len = int(resp.headers.get("content-length") or 0)
                                        if total_len > max_bytes:
                                            raise ValueError("音频文件超过 45MB 上限")
                                        ext = _resolve_online_download_ext(raw_url, str(resp.headers.get("content-type") or ""))
                                        tmp_path = Path(td) / f"download{ext}"
                                    else:
                                        cr = str(resp.headers.get("content-range") or "")
                                        m_cr = re.search(r"/(\d+)$", cr)
                                        if m_cr:
                                            total_len = int(m_cr.group(1))
                                    _set_dl_job(
                                        task_id,
                                        total_bytes=total_len,
                                        percent=max(6, int(job_obj.get("percent") or 6)),
                                        stage_label="正在流式下载音频...",
                                    )
                                    open_mode = "ab" if is_resume else "wb"
                                    with tmp_path.open(open_mode) as fh:
                                        for chunk in resp.iter_bytes(chunk_size=65536):
                                            if cancel_ev.is_set():
                                                raise _DownloadCancelled()
                                            if time.time() - dl_start > max_dl_seconds:
                                                raise TimeoutError("下载耗时超过 90 秒超时上限，已自动中断并清理临时缓存")
                                            if not chunk:
                                                continue
                                            downloaded += len(chunk)
                                            if downloaded > max_bytes:
                                                raise ValueError("音频文件超过 45MB 上限，已自动中止")
                                            fh.write(chunk)
                                            mb_done = downloaded / (1024 * 1024)
                                            if total_len > 0:
                                                pct = 6 + int(min(1.0, downloaded / total_len) * 70)
                                                mb_tot = total_len / (1024 * 1024)
                                                lbl = f"正在下载音频 {pct}%（{mb_done:.1f} / {mb_tot:.1f} MB）"
                                            else:
                                                pct = min(74, 8 + int(66 * (1.0 - math.exp(-mb_done / 4.0))))
                                                lbl = f"正在接收音频流 {pct}%（已下载 {mb_done:.1f} MB）"
                                            _set_dl_job(
                                                task_id,
                                                downloaded_bytes=downloaded,
                                                percent=pct,
                                                stage_label=lbl,
                                            )
                            break
                        except (httpx.TransportError, httpx.TimeoutException, ssl.SSLError, ConnectionError, OSError) as net_exc:
                            if attempt == 2 or cancel_ev.is_set() or (time.time() - dl_start > max_dl_seconds):
                                raise TimeoutError(f"网络传输中断，已尝试 3 次续传仍失败：{net_exc}") from net_exc
                            time.sleep(1.0 * (attempt + 1))

                if cancel_ev.is_set() or tmp_path is None or not tmp_path.exists() or tmp_path.stat().st_size <= 0:
                    raise _DownloadCancelled() if cancel_ev.is_set() else RuntimeError("下载结果为空文件")

                if not save_to_vault:
                    _set_dl_job(task_id, percent=92, stage_label="正在写入 30 天临时缓存（不占用本地永久库）...")
                    cache_dir = get_data_dir(eff_cfg) / "cache" / "packaging_ai_audio"
                    cache_dir.mkdir(parents=True, exist_ok=True)
                    safe_oid = re.sub(r"[^A-Za-z0-9_-]", "", online_id or uuid.uuid4().hex[:8])[:24] or uuid.uuid4().hex[:8]
                    dest_name = f"online_{re.sub(r'[^A-Za-z0-9_-]', '', provider)[:16] or 'src'}_{safe_oid}_{uuid.uuid4().hex[:6]}{tmp_path.suffix}"
                    dest_path = cache_dir / dest_name
                    shutil.move(str(tmp_path), str(dest_path))
                    probe = probe_audio_metadata_and_peaks(dest_path)
                    try:
                        import packaging as _pkg
                        _pkg.cleanup_packaging_ai_cache(eff_cfg, force_all=False)
                    except Exception:
                        pass
                    cache_item = {
                        "id": 0,
                        "title_cn": title_cn_hint or raw_title,
                        "filename": dest_name,
                        "audio_kind": hint_kind or "sfx",
                        "major_type": hint_kind or "sfx",
                        "category": "在线缓存",
                        "duration": float(probe.get("duration") or dur_hint or 5.0),
                        "stream_url": f"/api/packaging/cache-audio/{quote(dest_name)}",
                        "mac_path": str(dest_path.resolve()),
                        "source_mode": "packaging_ai_cache",
                        "online_provider": provider,
                        "online_id": online_id,
                        "license_info": lic,
                        "waveform_peaks": probe.get("waveform_peaks") or [],
                    }
                    _set_dl_job(
                        task_id,
                        status="completed",
                        percent=100,
                        stage_label="已缓存就绪（仅临时使用，收藏后入本地库）",
                        item=cache_item,
                    )
                    return

                _set_dl_job(task_id, percent=82, stage_label="AI 正在听音辨识与简体中文命名（82%）...")
                root_info = get_audio_vault_root(eff_cfg)
                meta = analyze_audio_file_with_ai(
                    tmp_path,
                    eff_cfg,
                    main_conn,
                    hint_title=title_cn_hint or raw_title,
                    hint_kind=hint_kind,
                    hint_folder=provider,
                    default_scope=str(root_info.get("default_scope") or "all"),
                )
                if cancel_ev.is_set():
                    raise _DownloadCancelled()

                _set_dl_job(task_id, percent=94, stage_label="正在归档写入母库与波形索引（94%）...")
                item = archive_audio_into_vault(
                    audio_conn,
                    eff_cfg,
                    tmp_path,
                    meta,
                    transfer_mode="move",
                    original_filename=f"{raw_title}{tmp_path.suffix}",
                    source_origin="online",
                    online_provider=provider,
                    online_id=online_id,
                    license_info=lic,
                )
                trim_recent_online_downloads(audio_conn, RECENT_ONLINE_LIMIT)
                _set_dl_job(
                    task_id,
                    status="completed",
                    percent=100,
                    stage_label="已入库",
                    item=item,
                )
        except _DownloadCancelled:
            _set_dl_job(task_id, status="cancelled", stage_label="已手动中断并清理临时缓存", error="已手动取消下载")
        except Exception as exc:
            _set_dl_job(task_id, status="failed", stage_label="下载或入库失败", error=redact_secrets(str(exc)))
        finally:
            if audio_conn is not None:
                audio_conn.close()
            if main_conn is not None:
                main_conn.close()

    threading.Thread(target=_worker, daemon=True).start()
    return _snapshot_dl_job(job_obj)


def get_online_download_task_status(task_id: str) -> dict[str, Any]:
    with _ONLINE_DL_LOCK:
        job = _ONLINE_DL_JOBS.get(task_id)
        if not job:
            raise KeyError("下载任务不存在或已过期")
        return _snapshot_dl_job(job)


def cancel_online_download_task(task_id: str) -> dict[str, Any]:
    with _ONLINE_DL_LOCK:
        job = _ONLINE_DL_JOBS.get(task_id)
        if not job:
            raise KeyError("下载任务不存在或已过期")
        job["cancel_event"].set()
        if job.get("status") == "running":
            job["status"] = "cancelled"
            job["stage_label"] = "正在中断下载并释放缓存..."
            job["error"] = "已手动取消下载"
        return _snapshot_dl_job(job)


def list_online_favorite_keys(audio_conn: sqlite3.Connection) -> list[str]:
    rows = audio_conn.execute(
        "SELECT DISTINCT online_provider, online_id FROM audio_assets WHERE source_origin = 'online' AND online_id != ''"
    ).fetchall()
    return [f"{str(r['online_provider'] or 'online')}:{str(r['online_id'])}" for r in rows]


def favorite_online_audio_sync(
    audio_conn: sqlite3.Connection,
    main_conn: sqlite3.Connection | None,
    cfg: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """Download/reuse cached online audio and permanently archive it into local audio_assets."""
    provider = str(payload.get("provider") or payload.get("online_provider") or "online").strip()
    online_id = str(payload.get("online_id") or payload.get("id") or "").strip()
    key = f"{provider}:{online_id}"
    if online_id:
        dup = audio_conn.execute(
            "SELECT * FROM audio_assets WHERE online_provider = ? AND online_id = ?",
            (provider, online_id),
        ).fetchone()
        if dup:
            return {"ok": True, "favorited": True, "key": key, "item": decode_audio_row(dup, cfg)}

    raw_url = validate_online_audio_url(str(payload.get("audio_url") or ""))
    raw_title = str(payload.get("title") or payload.get("title_en") or "在线开源音频").strip()
    title_cn_hint = str(payload.get("title_cn") or "").strip()
    hint_kind = normalize_audio_kind(payload.get("audio_kind") or "sfx")
    lic = str(payload.get("license") or "Open License").strip()

    with tempfile.TemporaryDirectory() as td:
        cache_bin, cache_meta = get_online_preview_cache_paths(raw_url)
        ext = ".mp3"
        tmp_path: Path | None = None
        if cache_bin.exists() and cache_bin.stat().st_size > 256:
            cached_ctype = ""
            if cache_meta.exists():
                try:
                    cached_ctype = str(json.loads(cache_meta.read_text(encoding="utf-8")).get("content_type") or "")
                except Exception:
                    cached_ctype = ""
            ext = _resolve_online_download_ext(raw_url, cached_ctype)
            tmp_path = Path(td) / f"fav{ext}"
            shutil.copy2(str(cache_bin), str(tmp_path))
        else:
            timeout_cfg = httpx.Timeout(connect=12.0, read=25.0, write=15.0, pool=10.0)
            with _make_httpx_client(timeout=timeout_cfg) as client:
                r = client.get(raw_url, headers={"User-Agent": "PaoyingAudioStudio/0.1"})
                if r.status_code != 200:
                    raise RuntimeError(f"下载失败 HTTP {r.status_code}")
                ext = _resolve_online_download_ext(raw_url, str(r.headers.get("content-type") or ""))
                tmp_path = Path(td) / f"fav{ext}"
                tmp_path.write_bytes(r.content)

        root_info = get_audio_vault_root(cfg)
        meta = {
            "audio_kind": hint_kind,
            "category": normalize_audio_category(hint_kind, str(payload.get("category") or "")),
            "title_cn": sanitize_cn_title(title_cn_hint or raw_title),
            "bpm_feel": "中速",
            "is_instrumental": 1,
            "mood": "",
            "summary": str(payload.get("title_en") or raw_title)[:120],
            "tags": ["在线收藏", provider],
            "scopes": [str(root_info.get("default_scope") or "all")],
        }
        item = archive_audio_into_vault(
            audio_conn,
            cfg,
            tmp_path,
            meta,
            transfer_mode="move",
            original_filename=f"{raw_title}{ext}",
            source_origin="online",
            online_provider=provider,
            online_id=online_id,
            license_info=lic,
        )
        audio_conn.execute("UPDATE audio_assets SET is_favorite = 1 WHERE id = ?", (int(item["id"]),))
        audio_conn.commit()
        return {"ok": True, "favorited": True, "key": key, "item": item}


def unfavorite_online_audio(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    provider: str,
    online_id: str,
) -> dict[str, Any]:
    rows = audio_conn.execute(
        "SELECT id FROM audio_assets WHERE source_origin = 'online' AND online_provider = ? AND online_id = ?",
        (provider, online_id),
    ).fetchall()
    removed = 0
    for r in rows:
        try:
            delete_audio_asset(audio_conn, cfg, int(r["id"]))
            removed += 1
        except Exception:
            pass
    return {"ok": True, "favorited": False, "key": f"{provider}:{online_id}", "removed": removed}


def download_and_archive_online_audio(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    payload: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    raw_url = validate_online_audio_url(str(payload.get("audio_url") or ""))
    provider = str(payload.get("provider") or "online").strip()
    online_id = str(payload.get("online_id") or "").strip()
    raw_title = str(payload.get("title") or "在线开源音频").strip()
    hint_kind = str(payload.get("audio_kind") or "").strip()
    lic = str(payload.get("license") or "Open License").strip()

    if online_id:
        dup = audio_conn.execute(
            "SELECT * FROM audio_assets WHERE online_provider = ? AND online_id = ?",
            (provider, online_id),
        ).fetchone()
        if dup:
            return {"already_existed": True, "item": decode_audio_row(dup, cfg)}

    with _make_httpx_client(timeout=45.0) as client:
        r = client.get(
            raw_url,
            follow_redirects=True,
            headers={"User-Agent": "KoshowMediaVault/2.0"},
        )
    if r.status_code != 200 or not r.content:
        raise RuntimeError(f"下载开源音频失败 HTTP {r.status_code}")
    if len(r.content) > 45 * 1024 * 1024:
        raise ValueError("音频文件超过 45MB 上限")

    ext = _resolve_online_download_ext(raw_url, str(r.headers.get("content-type") or ""))

    with tempfile.TemporaryDirectory() as td:
        tmp_file = Path(td) / f"download{ext}"
        tmp_file.write_bytes(r.content)
        root_info = get_audio_vault_root(cfg)
        meta = analyze_audio_file_with_ai(
            tmp_file,
            cfg,
            main_conn,
            hint_title=raw_title,
            hint_kind=hint_kind,
            hint_folder=provider,
            default_scope=str(root_info.get("default_scope") or "all"),
        )
        item = archive_audio_into_vault(
            audio_conn,
            cfg,
            tmp_file,
            meta,
            transfer_mode="move",
            original_filename=f"{raw_title}{ext}",
            source_origin="online",
            online_provider=provider,
            online_id=online_id,
            license_info=lic,
        )
    trim_recent_online_downloads(audio_conn, RECENT_ONLINE_LIMIT)
    return {"already_existed": False, "item": item}


def _extract_lyria_audio_b64(resp_json: dict[str, Any]) -> tuple[str, str]:
    """Extract base64 audio bytes and mime_type from Gemini Interactions API response."""
    out_audio = resp_json.get("output_audio")
    if isinstance(out_audio, dict) and out_audio.get("data"):
        return str(out_audio["data"]), str(out_audio.get("mime_type") or "audio/mp3")

    for step in resp_json.get("steps") or []:
        if not isinstance(step, dict):
            continue
        if step.get("type") != "model_output":
            continue
        for block in step.get("content") or []:
            if isinstance(block, dict) and block.get("type") == "audio" and block.get("data"):
                return str(block["data"]), str(block.get("mime_type") or "audio/mp3")
    return "", ""


def generate_music_with_lyria(
    audio_conn: sqlite3.Connection | None,
    cfg: dict[str, Any],
    *,
    prompt: str,
    title_cn: str = "",
    category: str = "国风雅韵",
    mood: str = "",
    bpm_feel: str = "中速",
    duration_mode: str = "clip_30s",
    instrumental: bool = True,
    scope: str = "",
    save_to_vault: bool = True,
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    eff_cfg = build_effective_audio_cfg(cfg)
    eff_ai = eff_cfg.get("ai") or {}
    gc = eff_ai.get("gemini") or {}
    ap = cfg.get("audio_plugin") or {}
    api_key = str(gc.get("api_key") or "").strip()
    if not api_key:
        if str(ap.get("ai_mode") or "global") == "custom" and str((ap.get("custom_ai") or {}).get("provider") or "") == "openai_compat":
            raise ValueError("音频库独立 API 当前为 OpenAI 兼容协议，Lyria 3.5 配乐生成需使用原生 Gemini API 或切回「复用系统全局 API」")
        raise ValueError("请先在系统设置中配置有效 Gemini API Key（或检查音频插件 API 模式）")
    base_url = str(gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    proto = detect_advanced_protocol(base_url, "lyria-3.5")
    if proto != "gemini":
        raise ValueError("Lyria 3.5 AI 音乐生成需原生 Gemini API 端点支持")

    is_full_song = str(duration_mode or "").strip().lower() in ("full_song", "full_2m")
    model_id = (
        str(ap.get("music_model_full") or "lyria-3.5")
        if is_full_song
        else str(ap.get("music_model_clip") or "lyria-3-clip-preview")
    )
    final_prompt = (prompt or "").strip()
    if not final_prompt:
        raise ValueError("请填写音乐风格描述提示词")
    if instrumental and "instrumental" not in final_prompt.lower():
        final_prompt = f"{final_prompt}. Instrumental only, strictly no vocals, no singing."

    resp = _post_with_retry(
        f"{base_url}/interactions",
        timeout=240.0,
        headers={
            "Content-Type": "application/json",
            "Api-Revision": "2026-05-20",
            "x-goog-api-key": api_key,
        },
        json_payload={
            "model": model_id,
            "input": final_prompt,
        },
        max_attempts=2,
    )
    if resp.status_code != 200:
        raise RuntimeError(redact_secrets(f"Lyria 音乐生成失败 HTTP {resp.status_code}: {resp.text[:320]}"))

    data = resp.json()
    b64, mime = _extract_lyria_audio_b64(data)
    if not b64:
        raise RuntimeError("Lyria 响应未包含音频数据（请确认当前 Gemini API Key 为付费可用层）")
    audio_bytes = base64.b64decode(b64)
    if len(audio_bytes) < 1024:
        raise RuntimeError("Lyria 返回的音频数据为空或损坏，请重试")
    ext = ".wav" if "wav" in mime.lower() else ".mp3"

    if main_conn is not None:
        est_usd = 0.08 if is_full_song else 0.04
        record_ai_usage(
            main_conn,
            purpose="ai_music_gen",
            provider="gemini",
            model=model_id,
            prompt_tokens=0,
            output_tokens=0,
            total_tokens=0,
            estimated_cost_usd=est_usd,
        )
        main_conn.commit()

    root_info = get_audio_vault_root(cfg)
    chosen_scope = normalize_scopes(scope or root_info.get("default_scope") or "all")
    chosen_cat = normalize_audio_category("music", category)
    chosen_title = sanitize_cn_title(title_cn or f"{chosen_cat}AI配乐")
    chosen_bpm = normalize_bpm_feel(bpm_feel)
    chosen_mood = str(mood or chosen_cat[:2]).strip()[:16]

    if not save_to_vault:
        draft_id = uuid.uuid4().hex[:16]
        AI_MUSIC_DRAFT_DIR.mkdir(parents=True, exist_ok=True)
        draft_filename = f"{draft_id}{ext}"
        draft_file = AI_MUSIC_DRAFT_DIR / draft_filename
        meta_path = get_ai_draft_meta_path(draft_id)
        try:
            draft_file.write_bytes(audio_bytes)
            probe = probe_audio_metadata_and_peaks(draft_file, bins=96)
            dur_val = float(probe.get("duration") or 0.0)
            if (not draft_file.is_file()) or draft_file.stat().st_size < 1024 or dur_val < 0.25:
                draft_file.unlink(missing_ok=True)
                meta_path.unlink(missing_ok=True)
                raise RuntimeError("AI 生成的音频时长异常或内容为空，已自动清理无效碎片，请重试")
            draft_meta: dict[str, Any] = {
                "draft_id": draft_id,
                "filename": draft_filename,
                "ext": ext,
                "audio_kind": "music",
                "category": chosen_cat,
                "title_cn": chosen_title,
                "mood": chosen_mood,
                "bpm_feel": chosen_bpm,
                "duration_mode": "full_song" if is_full_song else "clip_30s",
                "instrumental": bool(instrumental),
                "is_instrumental": bool(instrumental),
                "duration": dur_val,
                "sample_rate": int(probe.get("sample_rate") or 44100),
                "channels": int(probe.get("channels") or 2),
                "waveform_peaks": probe.get("waveform_peaks") or [],
                "scopes": chosen_scope,
                "model": model_id,
                "prompt_used": final_prompt,
                "summary": f"AI 试听草稿（{model_id}）：{final_prompt[:90]}",
                "saved_to_vault": False,
                "vault_audio_id": 0,
                "vault_item": None,
                "created_at": utc_now_iso(),
                "stream_url": f"/api/audio/ai/draft/{draft_id}/stream",
                "download_url": f"/api/audio/ai/draft/{draft_id}/download",
            }
            meta_path.write_text(
                json.dumps(draft_meta, ensure_ascii=False),
                encoding="utf-8",
            )
        except Exception:
            draft_file.unlink(missing_ok=True)
            meta_path.unlink(missing_ok=True)
            raise
        prune_ai_drafts()
        return {"draft_id": draft_id, "draft": draft_meta, "model": model_id, "prompt_used": final_prompt}

    if audio_conn is None:
        raise RuntimeError("保存入库需要有效音频库数据库连接")

    with tempfile.TemporaryDirectory() as td:
        tmp_fp = Path(td) / f"lyria{ext}"
        tmp_fp.write_bytes(audio_bytes)
        meta = {
            "audio_kind": "music",
            "category": chosen_cat,
            "title_cn": chosen_title,
            "summary": f"AI 生成（{model_id}）：{final_prompt[:80]}",
            "mood": chosen_mood,
            "bpm_feel": chosen_bpm,
            "is_instrumental": 1 if instrumental else 0,
            "scopes": chosen_scope,
            "tags": [chosen_cat, "AI配乐", "纯音乐" if instrumental else "人声曲"],
        }
        item = archive_audio_into_vault(
            audio_conn,
            cfg,
            tmp_fp,
            meta,
            transfer_mode="move",
            original_filename=f"{chosen_title}{ext}",
            source_origin="ai",
            online_provider="lyria",
            online_id=model_id,
            license_info="AI Generated (Lyria)",
            prompt_used=final_prompt,
        )
    return {"item": item, "model": model_id, "prompt_used": final_prompt}


def commit_ai_draft_to_vault(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    draft_id: str,
    overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Archive a previewed AI music draft permanently into 智能音频总库."""
    meta, audio_path = load_ai_draft(draft_id)
    if meta.get("saved_to_vault") and meta.get("vault_audio_id"):
        existing = audio_conn.execute(
            "SELECT * FROM audio_assets WHERE id = ?",
            (int(meta["vault_audio_id"]),),
        ).fetchone()
        if existing:
            return {"item": decode_audio_row(existing, cfg), "draft_id": draft_id, "already_committed": True}

    ov = overrides or {}
    root_info = get_audio_vault_root(cfg)
    chosen_cat = normalize_audio_category("music", ov.get("category") or meta.get("category") or "国风雅韵")
    chosen_title = sanitize_cn_title(ov.get("title_cn") or meta.get("title_cn") or "AI配乐")
    chosen_mood = str(ov.get("mood") or meta.get("mood") or chosen_cat[:2]).strip()[:16]
    chosen_bpm = normalize_bpm_feel(ov.get("bpm_feel") or meta.get("bpm_feel") or "中速")
    chosen_scopes = normalize_scopes(ov.get("scopes") or meta.get("scopes") or [str(root_info.get("default_scope") or "all")])
    is_inst = 1 if bool(meta.get("instrumental", True)) else 0
    model_id = str(meta.get("model") or "lyria-3-clip-preview")
    prompt_used = str(meta.get("prompt_used") or "")

    archive_meta = {
        "audio_kind": "music",
        "category": chosen_cat,
        "title_cn": chosen_title,
        "summary": f"AI 生成（{model_id}）：{prompt_used[:80]}",
        "mood": chosen_mood,
        "bpm_feel": chosen_bpm,
        "is_instrumental": is_inst,
        "scopes": chosen_scopes,
        "tags": [chosen_cat, "AI配乐", "纯音乐" if is_inst else "人声曲"],
    }
    probe = {
        "duration": float(meta.get("duration") or 0.0),
        "sample_rate": int(meta.get("sample_rate") or 44100),
        "channels": int(meta.get("channels") or 2),
        "waveform_peaks": meta.get("waveform_peaks") or [],
    }
    item = archive_audio_into_vault(
        audio_conn,
        cfg,
        audio_path,
        archive_meta,
        transfer_mode="copy",
        original_filename=f"{chosen_title}{audio_path.suffix}",
        source_origin="ai",
        online_provider="lyria",
        online_id=model_id,
        license_info="AI Generated (Lyria)",
        prompt_used=prompt_used,
        precomputed_probe=probe if probe["waveform_peaks"] else None,
    )
    meta["saved_to_vault"] = True
    meta["vault_audio_id"] = int(item["id"])
    meta["vault_item"] = item
    meta["title_cn"] = item["title_cn"]
    meta["category"] = item["category"]
    get_ai_draft_meta_path(draft_id).write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    # Remove duplicate ephemeral audio copy in /tmp immediately now that it lives permanently in 智能音频总库
    try:
        if str(audio_path.resolve()).startswith(str(AI_MUSIC_DRAFT_DIR.resolve()) + os.sep):
            audio_path.unlink(missing_ok=True)
    except OSError:
        pass
    return {"item": item, "draft_id": draft_id, "already_committed": False}


def digest_script_for_music_studio(
    script_text: str,
    cfg: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Digest the full video script once so the AI Music Studio dialogue knows global tone & section anchors."""
    text = (script_text or "").strip()
    if len(text) < 10:
        raise ValueError("请先上传或粘贴至少 10 个字的逐字稿")
    prompt = (
        "你是资深影视声音导演。请通读下面这篇视频逐字稿，完成全局风格消化与关键配乐段落锚点提炼（不需要此时生成具体音频）。\n\n"
        f"【全篇逐字稿】\n{text[:12000]}\n\n"
        "严格输出如下 JSON 对象：\n"
        "{\n"
        '  "global_tone": "40~80字概括全片主题气质、核心情绪主线、统领乐器编制与情绪起伏规律",\n'
        '  "ack_message": "40~70字自然友好的中文回复，告诉用户你已完整消化整篇逐字稿的风格，可以直接在对话框告诉你需要为哪个时间段、哪段文案或哪种感觉生成配乐",\n'
        '  "section_anchors": [\n'
        "    {\n"
        '      "label": "片头引入",\n'
        '      "excerpt": "12~26字对应原文摘录",\n'
        '      "quick_prompt": "结合全片基调，为逐字稿「片头引入」这段文案生成一段 30 秒……配乐"\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    res = _call_gemini_text_json(prompt, cfg, main_conn, task_type="audio_script_digest", temperature=0.25)
    anchors: list[dict[str, str]] = []
    for a in (res.get("section_anchors") or [])[:5]:
        if not isinstance(a, dict):
            continue
        lbl = str(a.get("label") or "").strip()
        qp = str(a.get("quick_prompt") or "").strip()
        if lbl and qp:
            anchors.append({
                "label": lbl[:16],
                "excerpt": str(a.get("excerpt") or "").strip()[:40],
                "quick_prompt": qp,
            })
    global_tone = str(res.get("global_tone") or "").strip() or "已理解全篇逐字稿叙事节奏与情绪基调。"
    ack_msg = str(res.get("ack_message") or "").strip() or f"逐字稿已同步并全局消化完成！全片基调：{global_tone}。请在下方告诉我你需要生成哪个时间段、对应哪段文案或什么风格的配乐。"
    return {
        "global_tone": global_tone,
        "ack_message": ack_msg,
        "section_anchors": anchors,
        "char_count": len(text),
    }


def studio_compose_music_turn(
    cfg: dict[str, Any],
    *,
    message: str,
    history: list[dict[str, str]] | None = None,
    script_text: str = "",
    global_tone: str = "",
    duration_mode: str = "clip_30s",
    instrumental: bool = True,
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Tab 3 Music Studio conversation turn: composes Lyria drafts with optional full-script context (does NOT pollute vault until committed)."""
    user_msg = (message or "").strip()
    if not user_msg:
        raise ValueError("请输入想创作的音乐风格、对应文案或时间段需求")

    cats = "、".join(MUSIC_CATEGORIES)
    hist_lines = []
    for h in (history or [])[-8:]:
        role = "用户" if h.get("role") == "user" else "助手"
        hist_lines.append(f"{role}: {str(h.get('content') or '')[:300]}")
    hist_ctx = "\n".join(hist_lines) if hist_lines else "（无）"

    script_clean = (script_text or "").strip()
    tone_clean = (global_tone or "").strip()
    if script_clean or tone_clean:
        script_block = (
            "【已同步的全局逐字稿参考】\n"
            f"全片总基调：{tone_clean or '请直接从下方逐字稿体悟'}\n"
            f"逐字稿全文节选：\n{script_clean[:6000]}\n\n"
            "请结合上方全片风格和用户指定的时间段/文案段落来构思本段音乐的乐器、节奏与情绪衔接；"
        )
    else:
        script_block = "（用户未上传逐字稿，当前为自由风格创作模式，请完全遵循用户本轮文字描述构思乐器、节奏与氛围）\n\n"

    prompt = (
        "你是「AI 音乐生成工作台」的专属作曲导演，使用 Google Lyria 3.5 为用户创作试听样本（生成后进入下方试听波形台，用户满意后再决定下载或入库）。\n"
        f"{script_block}"
        f"标准音乐分类仅限：{cats}\n"
        f"对话历史：\n{hist_ctx}\n\n"
        f"用户本轮指令：{user_msg}\n\n"
        "严格输出如下 JSON 对象：\n"
        "{\n"
        '  "reply": "30~70字简明中文说明（交代为哪段文案/时间点或按什么要求采用了何种乐器与节奏，如实说明已送入下方波形台试听）",\n'
        '  "should_generate": true,\n'
        '  "category": "国风雅韵",\n'
        '  "title_cn": "6~10字简体中文曲名",\n'
        '  "mood": "雅致",\n'
        '  "bpm_feel": "慢速",\n'
        '  "lyria_prompt": "Detailed English music prompt for Google Lyria 3.5 with instruments, tempo, mood, progression, and texture."\n'
        "}"
    )

    plan = _call_gemini_text_json(prompt, cfg, main_conn, task_type="audio_studio_compose", temperature=0.35)
    reply_text = str(plan.get("reply") or "已为你创作并送入下方试听波形台。").strip()
    should_gen = bool(plan.get("should_generate", True))
    lyria_prompt = str(plan.get("lyria_prompt") or "").strip()

    draft_obj = None
    if should_gen and lyria_prompt:
        gen_res = generate_music_with_lyria(
            None,
            cfg,
            prompt=lyria_prompt,
            title_cn=str(plan.get("title_cn") or "AI创作试听"),
            category=str(plan.get("category") or "国风雅韵"),
            mood=str(plan.get("mood") or ""),
            bpm_feel=str(plan.get("bpm_feel") or "中速"),
            duration_mode=duration_mode,
            instrumental=instrumental,
            save_to_vault=False,
            main_conn=main_conn,
        )
        draft_obj = gen_res.get("draft")

    return {
        "reply": reply_text,
        "generated": draft_obj is not None,
        "draft": draft_obj,
        "lyria_prompt": lyria_prompt,
    }


def plan_music_from_script(
    script_text: str,
    cfg: dict[str, Any],
    main_conn: sqlite3.Connection | None = None,
    channel_style: str = "",
) -> dict[str, Any]:
    text = (script_text or "").strip()
    if len(text) < 10:
        raise ValueError("请粘贴至少 10 个字的视频文案内容")
    cats = "、".join(MUSIC_CATEGORIES)
    style_hint = f"（参考基调：{channel_style.strip()}）" if str(channel_style or "").strip() else "（请结合文案自身题材与情绪起伏自主提炼配乐基调）"
    prompt = (
        f"你是资深自媒体影片声音导演。请通读下面整篇视频文案稿，站在全局统一调性的角度，为影片规划 3 到 5 个关键段落的配乐方案{style_hint}。\n"
        f"标准音乐分类仅限：{cats}\n\n"
        "【全篇文案】\n"
        f"{text[:12000]}\n\n"
        "严格输出如下 JSON 对象：\n"
        "{\n"
        '  "global_tone": "30~60字概括全片核心情绪主线、统领乐器编制与前后段落的过渡关系",\n'
        '  "segments": [\n'
        "    {\n"
        '      "segment_label": "片头引子",\n'
        '      "script_anchor": "对应文案首句或关键句摘录（15~30字）",\n'
        '      "category": "国风雅韵",\n'
        '      "title_cn": "6~10字简体中文曲名",\n'
        '      "mood": "空灵静谧",\n'
        '      "bpm_feel": "慢速",\n'
        '      "duration_mode": "clip_30s",\n'
        '      "instrumental": true,\n'
        '      "lyria_prompt": "Detailed English prompt for Google Lyria 3.5 incorporating global tone instruments, BPM, mood, and clear progression; end with Instrumental only, no vocals."\n'
        "    }\n"
        "  ]\n"
        "}"
    )
    res = _call_gemini_text_json(prompt, cfg, main_conn, task_type="audio_script_plan", temperature=0.3)
    segs = []
    for s in (res.get("segments") or [])[:6]:
        if not isinstance(s, dict):
            continue
        segs.append({
            "segment_label": str(s.get("segment_label") or "段落配乐").strip(),
            "script_anchor": str(s.get("script_anchor") or "").strip(),
            "category": normalize_audio_category("music", s.get("category") or "国风雅韵"),
            "title_cn": sanitize_cn_title(s.get("title_cn") or "主题配乐"),
            "mood": str(s.get("mood") or "沉稳").strip(),
            "bpm_feel": normalize_bpm_feel(s.get("bpm_feel") or "中速"),
            "duration_mode": "full_song" if s.get("duration_mode") == "full_song" else "clip_30s",
            "instrumental": bool(s.get("instrumental", True)),
            "lyria_prompt": str(s.get("lyria_prompt") or "").strip(),
        })
    return {
        "global_tone": str(res.get("global_tone") or "").strip(),
        "segments": segs,
    }


def _extract_assistant_query_terms(user_msg: str) -> tuple[str, str]:
    """Strip conversational fillers so raw filenames like '古风5' and core descriptors are extracted cleanly."""
    text = str(user_msg or "").strip()
    gentle = re.sub(
        r"(请问|能不能|可以|可不可以|麻烦|帮我|给我|为我|找出|找一下|找一首|找一条|找个|找点|找些|搜一下|搜一首|推荐几条|推荐一段|匹配一下|匹配)",
        " ",
        text,
    )
    gentle = re.sub(r"[「」『』\"'‘’“”()（）？?！!。，,、]+", " ", gentle)
    gentle = re.sub(r"\s+", " ", gentle).strip()

    strict = gentle
    strict = re.sub(r"(原来的?|之前的?|原先的?)?(文件名|名称|名字)(叫|是|为)?", " ", strict)
    strict = re.sub(r"(的)?(音效|声音|配乐|背景音乐|音乐|音频|素材|曲子|曲目)(吗|么|呢|呀|啊)?", " ", strict)
    strict = re.sub(r"\b(吗|么|呢|呀|啊|几条|一段|一首|一些|几个|那条|这条|里面|库里|有没有|一下)\b", " ", strict)
    strict = re.sub(r"(吗|么|呢|呀|啊|几条|一段|一首|一些|几个|那条|这条|里面|库里|有没有)$", "", strict).strip()
    strict = re.sub(r"\s+", " ", strict).strip()
    return strict, gentle


def _retrieve_assistant_audio_candidates(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    user_msg: str,
    script_context: str = "",
) -> list[dict[str, Any]]:
    """Retrieve matching vault audio items across all channels using exact/substring lookup + hybrid semantic search."""
    core_term, gentle_term = _retrieve_terms = _extract_assistant_query_terms(user_msg)
    merged: dict[int, dict[str, Any]] = {}

    # 1. Exact & substring SQL lookup for filename / original_filename / title_cn / category
    tokens = [t.strip() for t in re.split(r"[\s,，、/]+", core_term or gentle_term) if t.strip()]
    probe_terms: list[str] = []
    if core_term and len(core_term) <= 36:
        probe_terms.append(core_term)
    for tok in tokens:
        if tok and tok not in probe_terms and len(tok) <= 32:
            probe_terms.append(tok)

    for term in probe_terms[:4]:
        like_pat = f"%{term.lower()}%"
        rows = audio_conn.execute(
            """
            SELECT * FROM audio_assets
            WHERE LOWER(original_filename) LIKE ?
               OR LOWER(title_cn) LIKE ?
               OR LOWER(filename) LIKE ?
               OR LOWER(category) LIKE ?
               OR LOWER(tags) LIKE ?
            ORDER BY
                CASE WHEN LOWER(original_filename) = ? OR LOWER(original_filename) LIKE ? THEN 0 ELSE 1 END,
                created_at DESC,
                id DESC
            LIMIT 10
            """,
            (like_pat, like_pat, like_pat, like_pat, like_pat, term.lower(), f"{term.lower()}.%"),
        ).fetchall()
        for r in rows:
            aid = int(r["id"])
            if aid not in merged:
                merged[aid] = decode_audio_row(r, cfg)

    # 2. Hybrid lexical + 768d vector semantic search across full vault
    sem_query = core_term or gentle_term or user_msg
    if script_context.strip() and any(k in user_msg for k in ("文案", "逐字稿", "全篇", "这段", "开头", "结尾", "配乐")):
        sem_query = f"{sem_query} {script_context.strip()[:220]}".strip()

    try:
        res = search_audio_assets(
            audio_conn,
            cfg,
            q=sem_query,
            scope_mode="all",
            semantic=True,
            page_size=14,
        )
        for it in res.get("items") or []:
            aid = int(it["id"])
            if aid not in merged:
                merged[aid] = it
    except Exception:
        pass

    return list(merged.values())[:16]


def chat_generate_music(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    *,
    message: str,
    history: list[dict[str, str]] | None = None,
    duration_mode: str = "clip_30s",
    instrumental: bool = True,
    script_context: str = "",
    scope_mode: str = "all",
    main_conn: sqlite3.Connection | None = None,
) -> dict[str, Any]:
    """Global AI Audio Assistant: searches/recommends local music & SFX, matches scripts, and generates new music via Lyria only when requested."""
    user_msg = (message or "").strip()
    if not user_msg:
        raise ValueError("请输入音频需求（找音效、找配乐、按文案选曲或让 AI 生成音乐）")

    candidates = _retrieve_assistant_audio_candidates(audio_conn, cfg, user_msg, script_context=script_context)
    cand_map: dict[int, dict[str, Any]] = {int(c["id"]): c for c in candidates}

    cand_lines: list[str] = []
    for c in candidates:
        kind_cn = "音乐" if c.get("audio_kind") == "music" else "音效"
        orig_fn = str(c.get("original_filename") or "").strip()
        orig_part = f" | 原文件名={orig_fn}" if orig_fn else ""
        cand_lines.append(
            f"[ID={c['id']}] 类型={kind_cn} | 分类={c.get('category')} | 中文名={c.get('title_cn')}"
            f"{orig_part} | 时长={c.get('duration')}s | 情绪={c.get('mood')} | 节奏={c.get('bpm_feel')} | 描述={str(c.get('summary') or '')[:80]}"
        )
    cand_block = "\n".join(cand_lines) if cand_lines else "（当前关键词未检索到高度匹配的本地音频）"

    cats = "、".join(MUSIC_CATEGORIES)
    hist_lines = []
    for h in (history or [])[-8:]:
        role = "用户" if h.get("role") == "user" else "助手"
        hist_lines.append(f"{role}: {str(h.get('content') or '')[:300]}")
    hist_ctx = "\n".join(hist_lines) if hist_lines else "（无）"
    ctx_block = f"已同步的全片逐字稿调性参考：{script_context.strip()[:500]}\n" if str(script_context or "").strip() else ""

    prompt = (
        "你是「智能音频库」的全局 AI 音频助手，同时负责：1）在本地全局音频库中精准寻找现有音乐与音效（包括按原文件名、情绪、乐器或视频文案匹配）；2）仅当用户明确要求时调用 Lyria 3.5 AI 创作全新背景音乐。\n"
        f"{ctx_block}"
        f"标准音乐分类仅限：{cats}\n\n"
        f"【本地库检索候选清单】\n{cand_block}\n\n"
        f"对话历史：\n{hist_ctx}\n\n"
        f"用户最新指令：{user_msg}\n\n"
        "严格决策规则：\n"
        "1. 只要用户是在**寻找音频、找音效、找音乐、查原文件名（例如古风5）、问库里有没有某类声音、或根据文案/画面挑选现成配乐**，必须将 `intent` 设为 `\"search\"`、`should_generate` 设为 `false`，并从上方【本地库检索候选清单】中挑出最符合的 1 到 4 个真实 `ID` 填入 `matched_ids`（严禁编造清单外不存在的 ID！即使原文件名是古风5而当前分类在音乐国风雅韵，只要原文件名命中就必须推荐并顺便说明）。\n"
        "2. 只有当用户**明确要求新创作/生成一首配乐**（如「帮我生成一段…」「新写一首…」「把刚才那首改慢再生成」）时，才将 `intent` 设为 `\"generate\"`、`should_generate` 设为 `true`。\n"
        "3. 如果用户要求「AI 生成一个短音效（如水滴声/转场嗖声）」，AI 生成只支持生成音乐而不生成音效，必须设 `should_generate: false`，温和说明这一点，并优先从上方清单里挑选最匹配的本地音效 ID（或建议去「在线开源检索」搜索）。\n"
        "4. 当 `should_generate` 为 `true` 时，根据用户语气判断 `duration_mode`（明确要完整版/长曲选 `\"full_song\"`，否则 `\"clip_30s\"`）与 `instrumental`（明确要人声唱词为 `false`，否则 `true`）。\n\n"
        "严格只输出 JSON 对象：\n"
        "{\n"
        '  "intent": "search",\n'
        '  "should_generate": false,\n'
        '  "matched_ids": [152],\n'
        '  "reply": "25~80字友好简洁的中文回复，精准回应用户的查找或生成请求",\n'
        '  "duration_mode": "clip_30s",\n'
        '  "instrumental": true,\n'
        '  "category": "国风雅韵",\n'
        '  "title_cn": "6~10字简体中文曲名",\n'
        '  "mood": "雅致",\n'
        '  "bpm_feel": "慢速",\n'
        '  "lyria_prompt": "仅当 should_generate=true 时填写 Detailed English music prompt for Lyria; 否则留空字符串"\n'
        "}"
    )

    plan = _call_gemini_text_json(prompt, cfg, main_conn, task_type="audio_chat_plan", temperature=0.2)
    intent = str(plan.get("intent") or "search").strip().lower()
    reply_text = str(plan.get("reply") or "已为你处理该音频请求。").strip()
    should_gen = bool(plan.get("should_generate", False))

    # Double guard against accidental generation on pure lookup queries
    explicit_gen_words = ("生成", "创作", "谱曲", "谱一首", "新做", "再做一", "改慢", "改快", "重新生成", "帮我写一首")
    explicit_lookup_words = ("找出", "找一下", "找一找", "有没有", "原文件名", "原名", "在哪个", "搜一下", "帮我找", "库里")
    if should_gen and any(w in user_msg for w in explicit_lookup_words) and not any(w in user_msg for w in explicit_gen_words):
        should_gen = False
        intent = "search"

    matched_items: list[dict[str, Any]] = []
    seen_ids: set[int] = set()
    for raw_id in (plan.get("matched_ids") or [])[:6]:
        try:
            aid = int(raw_id)
        except (TypeError, ValueError):
            continue
        if aid in seen_ids:
            continue
        if aid in cand_map:
            matched_items.append(cand_map[aid])
            seen_ids.add(aid)
        else:
            row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (aid,)).fetchone()
            if row:
                matched_items.append(decode_audio_row(row, cfg))
                seen_ids.add(aid)

    # Fallback: if search intent returned no IDs from model yet candidates contain an exact original_filename match, include it
    if not should_gen and not matched_items and candidates:
        core_low = _extract_assistant_query_terms(user_msg)[0].lower()
        exact_hits = [
            c for c in candidates
            if core_low and (
                core_low == Path(str(c.get("original_filename") or "")).stem.lower()
                or core_low in str(c.get("original_filename") or "").lower()
            )
        ]
        if exact_hits:
            matched_items = exact_hits[:3]

    generated_item = None
    if should_gen and str(plan.get("lyria_prompt") or "").strip():
        eff_dur_mode = "full_song" if plan.get("duration_mode") == "full_song" or duration_mode == "full_song" else "clip_30s"
        eff_inst = bool(plan.get("instrumental", instrumental))
        gen_res = generate_music_with_lyria(
            audio_conn,
            cfg,
            prompt=str(plan["lyria_prompt"]),
            title_cn=str(plan.get("title_cn") or "AI对话配乐"),
            category=str(plan.get("category") or "国风雅韵"),
            mood=str(plan.get("mood") or ""),
            bpm_feel=str(plan.get("bpm_feel") or "中速"),
            duration_mode=eff_dur_mode,
            instrumental=eff_inst,
            main_conn=main_conn,
        )
        generated_item = gen_res["item"]

    result_items: list[dict[str, Any]] = []
    if generated_item is not None:
        result_items.append(generated_item)
    for m in matched_items:
        if generated_item is None or int(m.get("id") or 0) != int(generated_item.get("id") or 0):
            result_items.append(m)

    return {
        "reply": reply_text,
        "intent": "generate" if generated_item is not None else intent,
        "generated": generated_item is not None,
        "item": result_items[0] if result_items else None,
        "items": result_items,
        "lyria_prompt": str(plan.get("lyria_prompt") or ""),
    }


def update_audio_asset(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    audio_id: int,
    updates: dict[str, Any],
) -> dict[str, Any]:
    """Update metadata, rename Chinese title / move category folder safely, or store waveform peaks / I-O marks."""
    row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (audio_id,)).fetchone()
    if not row:
        raise FileNotFoundError("音频素材不存在")
    cur_data = dict(row)
    root_info = get_audio_vault_root(cfg)
    vault_root = root_info["path"]

    new_kind = normalize_audio_kind(updates.get("audio_kind") or cur_data["audio_kind"])
    new_cat = normalize_audio_category(new_kind, updates.get("category") or cur_data["category"])
    new_title = sanitize_cn_title(updates.get("title_cn") or cur_data["title_cn"], fallback=cur_data["title_cn"])
    new_scopes = (
        normalize_scopes(updates["scopes"], default_scope=str(root_info.get("default_scope") or "all"))
        if "scopes" in updates
        else _parse_json_field(cur_data["scopes"], ["common"])
    )
    new_bpm = normalize_bpm_feel(updates.get("bpm_feel") or cur_data["bpm_feel"])
    new_mood = str(updates.get("mood") if "mood" in updates else cur_data["mood"]).strip()[:16]
    new_summary = str(updates.get("summary") if "summary" in updates else cur_data["summary"]).strip()
    new_notes = str(updates.get("user_notes") if "user_notes" in updates else cur_data["user_notes"]).strip()
    new_fav = 1 if bool(updates.get("is_favorite", cur_data["is_favorite"])) else 0
    new_inst = 1 if bool(updates.get("is_instrumental", cur_data["is_instrumental"])) else 0

    raw_tags = updates.get("tags") if "tags" in updates else _parse_json_field(cur_data["tags"], [])
    if isinstance(raw_tags, str):
        new_tags = [t.strip() for t in re.split(r"[,，、\s]+", raw_tags) if t.strip()]
    elif isinstance(raw_tags, list):
        new_tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        new_tags = []

    new_marks = updates.get("marks") if isinstance(updates.get("marks"), list) else _parse_json_field(cur_data["marks"], [])
    new_peaks = (
        updates.get("waveform_peaks")
        if isinstance(updates.get("waveform_peaks"), list) and len(updates.get("waveform_peaks") or []) >= 16
        else _parse_json_field(cur_data["waveform_peaks"], [])
    )

    new_filename = cur_data["filename"]
    new_vault_subpath = cur_data["vault_subpath"]
    new_relative_path = cur_data["relative_path"]
    new_uid = cur_data["audio_uid"]

    need_move = (
        new_kind != cur_data["audio_kind"]
        or new_cat != cur_data["category"]
        or new_title != cur_data["title_cn"]
    )
    if need_move and vault_root is not None and root_info.get("writable"):
        src_fp = resolve_audio_host_path(cfg, cur_data)
        if src_fp and src_fp.exists():
            kind_dir_name = "音乐" if new_kind == "music" else "音效"
            dest_dir = vault_root / kind_dir_name / new_cat
            dest_dir.mkdir(parents=True, exist_ok=True)
            ext = cur_data["ext"] or src_fp.suffix.lower()
            target_fp = _unique_vault_dest(dest_dir, new_title, ext)
            if target_fp.resolve() != src_fp.resolve():
                shutil.move(str(src_fp), str(target_fp))
            new_filename = target_fp.name
            new_vault_subpath = f"{kind_dir_name}/{new_cat}/{new_filename}"
            rel_prefix = str(root_info.get("rel_prefix") or "audio_vault").strip("/")
            new_relative_path = f"{rel_prefix}/{new_vault_subpath}"
            new_uid = hashlib.sha1(f"audio|{new_vault_subpath}".encode("utf-8")).hexdigest()[:24]

    audio_conn.execute(
        """
        UPDATE audio_assets SET
            audio_uid = ?, audio_kind = ?, category = ?, title_cn = ?, filename = ?,
            relative_path = ?, vault_subpath = ?, bpm_feel = ?, is_instrumental = ?,
            mood = ?, summary = ?, tags = ?, scopes = ?, marks = ?, waveform_peaks = ?,
            is_favorite = ?, user_notes = ?, updated_at = ?
        WHERE id = ?
        """,
        (
            new_uid,
            new_kind,
            new_cat,
            new_title,
            new_filename,
            new_relative_path,
            new_vault_subpath,
            new_bpm,
            new_inst,
            new_mood,
            new_summary,
            json.dumps(new_tags[:8], ensure_ascii=False),
            json.dumps(new_scopes, ensure_ascii=False),
            json.dumps(new_marks, ensure_ascii=False),
            json.dumps(new_peaks[:128], ensure_ascii=False),
            new_fav,
            new_notes,
            utc_now_iso(),
            audio_id,
        ),
    )
    sync_audio_fts(audio_conn, audio_id)
    audio_conn.commit()
    checkpoint_wal(audio_conn, "PASSIVE")
    if "waveform_peaks" not in updates or len(updates) > 1:
        refresh_audio_embedding_async(cfg, audio_id)
    updated = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (audio_id,)).fetchone()
    return decode_audio_row(updated, cfg)


def delete_audio_asset(audio_conn: sqlite3.Connection, cfg: dict[str, Any], audio_id: int) -> dict[str, Any]:
    """Delete an entry from audio_vault.db and remove its archived copy inside 智能音频总库 (never touches legacy dirs)."""
    row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (audio_id,)).fetchone()
    if not row:
        raise FileNotFoundError("音频素材不存在")
    d = dict(row)
    root_info = get_audio_vault_root(cfg)
    vault_root = root_info["path"]
    removed_file = False
    if vault_root is not None and root_info.get("writable"):
        fp = resolve_audio_host_path(cfg, d)
        if fp and fp.exists():
            try:
                fp_real = fp.resolve()
                vr_real = vault_root.resolve()
                if str(fp_real).startswith(str(vr_real) + os.sep):
                    fp_real.unlink(missing_ok=True)
                    removed_file = True
            except OSError:
                pass
    audio_conn.execute("DELETE FROM audio_assets_fts WHERE audio_id = ?", (audio_id,))
    audio_conn.execute("DELETE FROM audio_assets WHERE id = ?", (audio_id,))
    audio_conn.commit()
    checkpoint_wal(audio_conn, "PASSIVE")
    with _AUDIO_EMBED_LOCK:
        _AUDIO_INDEX_CACHE["key"] = None
    return {"deleted_id": audio_id, "removed_file": removed_file}


def import_local_audio_files(
    audio_conn: sqlite3.Connection,
    cfg: dict[str, Any],
    paths: list[str],
    main_conn: sqlite3.Connection | None = None,
    default_scope: str = "",
) -> dict[str, Any]:
    """Import local/NAS audio file paths into 全局智能音频总库 with AI analysis & Simplified Chinese renaming."""
    root_info = get_audio_vault_root(cfg)
    chosen_scope = default_scope or str(root_info.get("default_scope") or "all")
    imported: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    errors: list[dict[str, str]] = []

    for raw_p in paths:
        cand = Path(str(raw_p or "").strip())
        if not cand.exists() or not cand.is_file():
            errors.append({"path": str(raw_p), "error": "文件不存在或当前主机不可访问"})
            continue
        if cand.suffix.lower() not in AUDIO_EXTENSIONS:
            skipped.append({"path": str(cand), "reason": "非音频格式"})
            continue
        fp = compute_file_fingerprint(cand)
        dup = audio_conn.execute(
            "SELECT id, title_cn FROM audio_assets WHERE source_fingerprint = ?", (fp,)
        ).fetchone()
        if dup:
            skipped.append({"path": str(cand), "reason": f"库中已存在重复音频：{dup['title_cn']}"})
            continue
        try:
            meta = analyze_audio_file_with_ai(
                cand,
                cfg,
                main_conn,
                hint_title=cand.stem,
                hint_folder=cand.parent.name,
                default_scope=chosen_scope,
            )
            item = archive_audio_into_vault(
                audio_conn,
                cfg,
                cand,
                meta,
                transfer_mode="copy",
                original_filename=cand.name,
                original_rel_path=str(cand),
                source_origin="local",
            )
            imported.append(item)
        except Exception as exc:
            errors.append({"path": str(cand), "error": str(exc)})
    return {"imported": imported, "skipped": skipped, "errors": errors}


def delete_local_audio_item(audio_conn: sqlite3.Connection, cfg: dict[str, Any], audio_id: int) -> dict[str, Any]:
    """Remove a local/cached audio asset from Paoying's audio_vault SQLite & internal storage (never deleting external folders)."""
    aid = int(audio_id)
    row = audio_conn.execute("SELECT * FROM audio_assets WHERE id = ?", (aid,)).fetchone()
    if not row:
        return {"ok": False, "deleted": False, "detail": "音频条目不存在"}
    rec = dict(row)
    sub = str(rec.get("vault_subpath") or "").strip().lstrip("/")
    root_info = get_audio_vault_root(cfg)
    vault_root = root_info.get("path")
    removed_file = False
    if vault_root is not None and sub:
        try:
            vr = Path(vault_root).resolve()
            fp = (vr / sub).resolve()
            if vr in fp.parents and fp.is_file():
                fp.unlink(missing_ok=True)
                removed_file = True
        except OSError:
            pass
    audio_conn.execute("DELETE FROM audio_embeddings WHERE audio_id = ?", (aid,))
    audio_conn.execute("DELETE FROM audio_assets_fts WHERE audio_id = ?", (aid,))
    audio_conn.execute("DELETE FROM audio_assets WHERE id = ?", (aid,))
    audio_conn.commit()
    checkpoint_wal(audio_conn, "PASSIVE")
    return {"ok": True, "deleted": True, "id": aid, "removed_file": removed_file}


# ======================================================================
# Unified Master Vault Ingestion & Background Directory Scanner
# ======================================================================

_VAULT_SCAN_LOCK = threading.Lock()
_VAULT_SCAN_STATE: dict[str, Any] = {
    "running": False,
    "root_path": "",
    "total": 0,
    "processed": 0,
    "added": 0,
    "skipped": 0,
    "failed": 0,
    "message": "",
    "started_at": "",
    "finished_at": "",
}


def _heuristic_audio_meta(file_path: Path, vault_root: Path | None = None, hint_kind: str = "", hint_title: str = "") -> dict[str, Any]:
    """Deterministic fallback taxonomy when AI API key is absent or offline."""
    parent_parts: list[str] = []
    if vault_root is not None:
        try:
            rel = file_path.resolve().relative_to(vault_root.resolve())
            parent_parts = list(rel.parts[:-1])
        except ValueError:
            parent_parts = [file_path.parent.name]
    else:
        parent_parts = [file_path.parent.name]
    joined = " ".join([*parent_parts, hint_title, file_path.stem]).lower()

    inferred_kind = ""
    if hint_kind in ("music", "sfx"):
        inferred_kind = hint_kind
    elif any(k in joined for k in ("音效", "sfx", "foley", "whoosh", "hit", "click", "drop", "rain", "wind", "ambience", "转场", "环境")):
        inferred_kind = "sfx"
    elif any(k in joined for k in ("音乐", "配乐", "bgm", "music", "ost", "piano", "guitar", "guqin", "弦乐", "纯音乐")):
        inferred_kind = "music"
    else:
        inferred_kind = "sfx" if any(p == "音效" for p in parent_parts) else "music"

    cat_pool = MUSIC_CATEGORIES if inferred_kind == "music" else SFX_CATEGORIES
    inferred_cat = ""
    for p in reversed(parent_parts):
        if p in cat_pool:
            inferred_cat = p
            break
    if not inferred_cat:
        inferred_cat = normalize_audio_category(inferred_kind, "")

    title = sanitize_cn_title(hint_title or file_path.stem)
    return {
        "audio_kind": inferred_kind,
        "category": inferred_cat,
        "title_cn": title,
        "bpm_feel": "中速",
        "is_instrumental": 1,
        "mood": "",
        "summary": f"自动归档于 {inferred_cat} 分类",
        "tags": [inferred_cat],
        "scopes": ["all"],
    }


def _resolve_local_audio_source(cfg: dict[str, Any], payload: dict[str, Any]) -> tuple[Path | None, str, str]:
    """Locate a local/cached audio file from mac_path, draft_id, or stream_url."""
    draft_id = str(payload.get("draft_id") or "").strip()
    if draft_id:
        try:
            draft_meta, fp = load_ai_draft(draft_id, cfg=cfg)
            if fp.is_file():
                return fp, "ai_generated", str(draft_meta.get("prompt") or "")
        except Exception:
            pass

    mac_path = str(payload.get("mac_path") or payload.get("file_path") or "").strip()
    if mac_path:
        p = Path(mac_path).expanduser()
        if p.is_file():
            return p, str(payload.get("source_origin") or "local"), str(payload.get("prompt") or "")

    stream_url = str(payload.get("stream_url") or "").strip()
    if stream_url:
        # Handle /api/packaging/cache/<filename> or /api/audio/ai/draft/<id>/stream
        m_draft = re.search(r"/api/audio/ai/draft/([A-Za-z0-9_-]+)/stream", stream_url)
        if m_draft:
            try:
                draft_meta, fp = load_ai_draft(m_draft.group(1), cfg=cfg)
                if fp.is_file():
                    return fp, "ai_generated", str(draft_meta.get("prompt") or "")
            except Exception:
                pass
        m_cache = re.search(r"/api/packaging/(?:cache|ai/cache)/([^/?#]+)", stream_url)
        if m_cache:
            fname = Path(m_cache.group(1)).name
            from config import get_data_dir
            for cand_dir in (
                get_data_dir(cfg) / "cache" / "packaging_ai_audio",
                get_data_dir(cfg) / "packaging_ai_audio",
            ):
                if isinstance(cand_dir, Path):
                    cand = cand_dir / fname
                    if cand.is_file():
                        return cand, str(payload.get("source_origin") or "ai_generated"), str(payload.get("prompt") or "")

    return None, "online", ""


def _notify_kongying_ingest_async(cfg: dict[str, Any], dest_path: Path) -> None:
    """Best-effort notification to remote Kongying HTTP endpoint if configured."""
    ky = cfg.get("kongying") or {}
    endpoint = str(ky.get("endpoint_url") or "").strip().rstrip("/")
    if not endpoint:
        return

    def _ping() -> None:
        try:
            with httpx.Client(timeout=4.0, follow_redirects=True) as client:
                client.post(
                    f"{endpoint}/api/audio/scan-vault",
                    json={"reason": "paoying_ingest", "hint_path": str(dest_path)},
                )
        except Exception:
            pass

    threading.Thread(target=_ping, daemon=True).start()


def ingest_audio_to_master_vault(
    audio_conn: sqlite3.Connection,
    main_conn: sqlite3.Connection | None,
    cfg: dict[str, Any],
    payload: dict[str, Any],
) -> dict[str, Any]:
    """
    Full Smart Audio Vault ingestion pipeline for Paoying online/AI/cached audio:
    1. Locate/download source file (preview cache / AI draft / local cache / online URL).
    2. Deduplicate by online_id or file fingerprint.
    3. Run AI audio analysis & Simplified Chinese naming/categorization (graceful heuristic fallback).
    4. Physically copy into <全局音频母库>/{音乐|音效}/{分类}/{中文名}.{ext}.
    5. Index in SQLite audio_assets + FTS5 + async semantic embedding.
    6. Best-effort notify Kongying endpoint to scan/sync if configured.
    """
    provider = str(payload.get("provider") or payload.get("online_provider") or "").strip()
    online_id = str(payload.get("online_id") or payload.get("id") or "").strip()
    raw_title = str(payload.get("title_cn") or payload.get("title") or payload.get("title_en") or "音频素材").strip()
    hint_kind = str(payload.get("audio_kind") or payload.get("major_type") or "").strip().lower()
    if hint_kind not in ("music", "sfx"):
        hint_kind = "music" if str(payload.get("track") or "") == "bgm" else ("sfx" if str(payload.get("track") or "") == "sfx" else "")
    lic = str(payload.get("license") or payload.get("license_info") or "").strip()

    if provider and online_id:
        dup = audio_conn.execute(
            "SELECT * FROM audio_assets WHERE online_provider = ? AND online_id = ?",
            (provider, online_id),
        ).fetchone()
        if dup:
            decoded = decode_audio_row(dup, cfg)
            return {
                "ok": True,
                "already_exists": True,
                "item": decoded,
                "vault_path": str(decoded.get("mac_path") or decoded.get("relative_path") or ""),
                "category": str(decoded.get("category") or ""),
                "audio_kind": str(decoded.get("audio_kind") or ""),
                "title_cn": str(decoded.get("title_cn") or raw_title),
            }

    local_src, detected_origin, prompt_used = _resolve_local_audio_source(cfg, payload)
    raw_url = str(payload.get("audio_url") or payload.get("download_url") or payload.get("preview_url") or "").strip()
    source_origin = str(payload.get("source_origin") or detected_origin or ("online" if raw_url else "ai_generated"))

    with tempfile.TemporaryDirectory() as td:
        src_path: Path | None = None
        orig_name = str(payload.get("filename") or payload.get("original_filename") or raw_title).strip()
        if local_src is not None and local_src.is_file():
            src_path = local_src
            if not orig_name or orig_name == "音频素材":
                orig_name = local_src.name
        elif raw_url:
            safe_url = validate_online_audio_url(raw_url)
            cache_bin, cache_meta = get_online_preview_cache_paths(safe_url)
            if cache_bin.is_file() and cache_bin.stat().st_size > 256:
                cached_ctype = ""
                if cache_meta.is_file():
                    try:
                        cached_ctype = str(json.loads(cache_meta.read_text(encoding="utf-8")).get("content_type") or "")
                    except Exception:
                        cached_ctype = ""
                ext = _resolve_online_download_ext(safe_url, cached_ctype)
                src_path = Path(td) / f"ingest{ext}"
                shutil.copy2(str(cache_bin), str(src_path))
            else:
                timeout_cfg = httpx.Timeout(connect=12.0, read=35.0, write=15.0, pool=10.0)
                with _make_httpx_client(timeout=timeout_cfg) as client:
                    r = client.get(safe_url, headers={"User-Agent": "PaoyingAudioStudio/1.0"})
                    if r.status_code != 200:
                        raise RuntimeError(f"下载音频失败 HTTP {r.status_code}")
                    ext = _resolve_online_download_ext(safe_url, str(r.headers.get("content-type") or ""))
                    src_path = Path(td) / f"ingest{ext}"
                    src_path.write_bytes(r.content)
            if not orig_name.lower().endswith(AUDIO_EXTENSIONS):
                orig_name = f"{orig_name}{src_path.suffix.lower()}"
            source_origin = "online"
        else:
            raise ValueError("未找到可入库的音频文件或下载地址")

        fp = compute_file_fingerprint(src_path)
        dup_fp = audio_conn.execute(
            "SELECT * FROM audio_assets WHERE source_fingerprint = ?",
            (fp,),
        ).fetchone()
        if dup_fp:
            decoded = decode_audio_row(dup_fp, cfg)
            return {
                "ok": True,
                "already_exists": True,
                "item": decoded,
                "vault_path": str(decoded.get("mac_path") or decoded.get("relative_path") or ""),
                "category": str(decoded.get("category") or ""),
                "audio_kind": str(decoded.get("audio_kind") or ""),
                "title_cn": str(decoded.get("title_cn") or raw_title),
            }

        # Prefer delegating ingestion to connected Kongying HTTP endpoint to avoid dual-library conflicts
        try:
            import kongying_bridge
            ky_status = kongying_bridge.detect_kongying_extension(cfg)
            if ky_status.get("active") and ky_status.get("mode") == "http" and ky_status.get("endpoint"):
                ep = str(ky_status["endpoint"]).rstrip("/")
                with httpx.Client(timeout=httpx.Timeout(connect=5.0, read=60.0, write=30.0, pool=10.0)) as client:
                    with open(src_path, "rb") as af:
                        up_r = client.post(
                            f"{ep}/api/audio/upload",
                            files={"files": (orig_name, af, "application/octet-stream")},
                            data={"default_scope": "common"},
                        )
                    if up_r.status_code == 200:
                        up_data = up_r.json()
                        imp_list = up_data.get("imported") or []
                        if imp_list:
                            it = imp_list[0]
                            return {
                                "ok": True,
                                "already_exists": False,
                                "delegated_to_kongying": True,
                                "item": it,
                                "vault_path": str(it.get("mac_path") or it.get("relative_path") or ""),
                                "category": str(it.get("category") or ""),
                                "audio_kind": str(it.get("audio_kind") or ""),
                                "title_cn": str(it.get("title_cn") or raw_title),
                            }
        except Exception:
            pass

        root_info = get_audio_vault_root(cfg)
        try:
            meta = analyze_audio_file_with_ai(
                src_path,
                cfg,
                main_conn=main_conn,
                hint_title=raw_title or orig_name,
                hint_kind=hint_kind,
                hint_folder=prompt_used or str(payload.get("category") or ""),
                default_scope=str(root_info.get("default_scope") or "all"),
            )
        except Exception:
            meta = _heuristic_audio_meta(src_path, root_info.get("path"), hint_kind=hint_kind, hint_title=raw_title)

        item = archive_audio_into_vault(
            audio_conn,
            cfg,
            src_path,
            meta,
            transfer_mode="copy",
            original_filename=orig_name,
            original_rel_path=str(local_src or ""),
            source_origin=source_origin,
            online_provider=provider or ("ai" if source_origin == "ai_generated" else ""),
            online_id=online_id,
            license_info=lic or ("AI 生成" if source_origin == "ai_generated" else ""),
            prompt_used=prompt_used,
        )
        dest_p = Path(str(root_info["path"])) / str(item.get("vault_subpath") or "")
        _notify_kongying_ingest_async(cfg, dest_p)
        return {
            "ok": True,
            "already_exists": False,
            "item": item,
            "vault_path": str(dest_p),
            "category": str(item.get("category") or ""),
            "audio_kind": str(item.get("audio_kind") or ""),
            "title_cn": str(item.get("title_cn") or raw_title),
        }


def get_audio_vault_scan_status() -> dict[str, Any]:
    with _VAULT_SCAN_LOCK:
        return {"ok": True, **_VAULT_SCAN_STATE}


def scan_audio_vault_directory(
    audio_conn: sqlite3.Connection,
    main_conn: sqlite3.Connection | None,
    cfg: dict[str, Any],
    max_files: int = 300,
) -> dict[str, Any]:
    """Scan the configured Global Audio Master Vault directory and register unindexed audio in-place."""
    root_info = get_audio_vault_root(cfg)
    vault_root = root_info.get("path")
    if not isinstance(vault_root, Path) or not vault_root.is_dir():
        return {"ok": False, "root_path": str(vault_root or ""), "total": 0, "added": 0, "skipped": 0, "failed": 0, "message": "全局音频母库目录不存在"}

    existing_subpaths = {
        str(r["vault_subpath"] or "")
        for r in audio_conn.execute("SELECT vault_subpath FROM audio_assets").fetchall()
    }
    existing_fps = {
        str(r["source_fingerprint"] or "")
        for r in audio_conn.execute("SELECT source_fingerprint FROM audio_assets").fetchall()
    }

    candidates: list[Path] = []
    for p in sorted(vault_root.rglob("*")):
        if p.name.startswith("._") or p.name.startswith("."):
            continue
        if p.is_file() and p.suffix.lower() in AUDIO_EXTENSIONS:
            candidates.append(p)
            if len(candidates) >= max(1, int(max_files)):
                break

    total = len(candidates)
    added = 0
    skipped = 0
    failed = 0
    with _VAULT_SCAN_LOCK:
        _VAULT_SCAN_STATE.update({
            "root_path": str(vault_root),
            "total": total,
            "processed": 0,
            "added": 0,
            "skipped": 0,
            "failed": 0,
            "message": f"正在扫描 {vault_root.name}（共 {total} 个音频文件）...",
        })

    vr = vault_root.resolve()
    for idx, fp in enumerate(candidates, start=1):
        try:
            subpath = fp.resolve().relative_to(vr).as_posix()
            if subpath in existing_subpaths:
                skipped += 1
            else:
                digest = compute_file_fingerprint(fp)
                if digest in existing_fps:
                    skipped += 1
                else:
                    try:
                        meta = analyze_audio_file_with_ai(
                            fp,
                            cfg,
                            main_conn=main_conn,
                            hint_title=fp.stem,
                            hint_folder=fp.parent.name,
                            default_scope=str(root_info.get("default_scope") or "all"),
                        )
                    except Exception:
                        meta = _heuristic_audio_meta(fp, vault_root=vr)
                    archive_audio_into_vault(
                        audio_conn,
                        cfg,
                        fp,
                        meta,
                        transfer_mode="register_existing",
                        original_filename=fp.name,
                        original_rel_path=subpath,
                        source_origin="vault_scan",
                    )
                    existing_subpaths.add(subpath)
                    existing_fps.add(digest)
                    added += 1
        except Exception:
            failed += 1
        with _VAULT_SCAN_LOCK:
            _VAULT_SCAN_STATE.update({
                "processed": idx,
                "added": added,
                "skipped": skipped,
                "failed": failed,
                "message": f"已扫描 {idx}/{total} · 新增入库 {added} · 跳过 {skipped}",
            })

    msg = f"扫描完成：新增 {added} 条，已存在跳过 {skipped} 条" + (f"，失败 {failed} 条" if failed else "")
    with _VAULT_SCAN_LOCK:
        _VAULT_SCAN_STATE.update({
            "running": False,
            "finished_at": utc_now_iso(),
            "message": msg,
        })
    return {
        "ok": True,
        "root_path": str(vault_root),
        "total": total,
        "processed": total,
        "added": added,
        "skipped": skipped,
        "failed": failed,
        "message": msg,
    }


def start_audio_vault_scan_task(cfg: dict[str, Any], max_files: int = 300) -> dict[str, Any]:
    with _VAULT_SCAN_LOCK:
        if _VAULT_SCAN_STATE.get("running"):
            return {"ok": True, "already_running": True, **_VAULT_SCAN_STATE}
        root_info = get_audio_vault_root(cfg)
        _VAULT_SCAN_STATE.update({
            "running": True,
            "root_path": str(root_info.get("path") or ""),
            "total": 0,
            "processed": 0,
            "added": 0,
            "skipped": 0,
            "failed": 0,
            "message": "正在启动全局音频母库扫描...",
            "started_at": utc_now_iso(),
            "finished_at": "",
        })

    def _worker() -> None:
        aconn = init_audio_db(cfg)
        try:
            scan_audio_vault_directory(aconn, None, cfg, max_files=max_files)
        except Exception as exc:
            with _VAULT_SCAN_LOCK:
                _VAULT_SCAN_STATE.update({
                    "running": False,
                    "finished_at": utc_now_iso(),
                    "message": f"扫描异常：{exc}",
                })
        finally:
            aconn.close()

    threading.Thread(target=_worker, daemon=True).start()
    return get_audio_vault_scan_status()
