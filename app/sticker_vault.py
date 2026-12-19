from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import httpx
import numpy as np
from PIL import Image

import config
import models_api

OPENMOJI_CATALOG_URL = "https://cdn.jsdelivr.net/npm/openmoji@15.1.0/data/openmoji.json"
OPENMOJI_SVG_TMPL = "https://cdn.jsdelivr.net/npm/openmoji@15.1.0/color/svg/{hexcode}.svg"
NOTO_CATALOG_URL = "https://googlefonts.github.io/noto-emoji-animation/data/api.json"
NOTO_GIF_TMPL = "https://fonts.gstatic.com/s/e/notoemoji/latest/{codepoint}/512.gif"
NOTO_WEBP_TMPL = "https://fonts.gstatic.com/s/e/notoemoji/latest/{codepoint}/512.webp"

CATALOG_TTL_SEC = 86400  # 24h
MAX_FAVORITES = 300

ALLOWED_STICKER_HOSTS = frozenset({
    "cdn.jsdelivr.net",
    "fonts.gstatic.com",
    "googlefonts.github.io",
    "media.giphy.com",
    "i.giphy.com",
})

# Bilingual search expansion so Chinese packaging queries hit English OpenMoji / Noto / Giphy catalogs
ZH_ALIAS: dict[str, list[str]] = {
    "箭头": ["arrow", "rightwards", "leftwards", "upwards", "downwards", "back", "pointing"],
    "指": ["point", "finger", "hand", "arrow"],
    "笑": ["smile", "grin", "laugh", "joy", "haha", "rofl"],
    "大笑": ["laugh", "joy", "rofl", "grin"],
    "笑哭": ["joy", "tears", "rofl"],
    "哭": ["cry", "sob", "sad", "tear"],
    "泪": ["tear", "cry", "sob"],
    "心": ["heart", "love"],
    "爱心": ["heart", "love", "sparkling"],
    "比心": ["heart", "love", "hands"],
    "火": ["fire", "flame", "hot", "lit"],
    "燃": ["fire", "flame", "lit"],
    "爆": ["boom", "explosion", "collision", "fire", "pop"],
    "爆炸": ["explosion", "collision", "boom"],
    "闪电": ["lightning", "zap", "bolt", "high voltage"],
    "电": ["lightning", "zap", "electric"],
    "赞": ["thumbs up", "like", "ok", "100"],
    "点赞": ["thumbs up", "like", "+1"],
    "棒": ["thumbs up", "100", "clap", "star"],
    "牛": ["100", "fire", "crown", "ox", "cow", "trophy"],
    "666": ["100", "fire", "clapping", "thumbs up"],
    "鼓掌": ["clap", "applause", "clapping"],
    "掌声": ["clap", "applause"],
    "惊": ["shock", "astonished", "scream", "open mouth", "exploding"],
    "震惊": ["astonished", "exploding head", "shock", "scream"],
    "惊讶": ["astonished", "surprised", "flushed"],
    "问号": ["question", "thinking", "confused"],
    "疑惑": ["thinking", "question", "monocle"],
    "叹号": ["exclamation", "warning"],
    "感叹": ["exclamation", "astonished"],
    "警告": ["warning", "prohibited", "stop", "alert"],
    "注意": ["warning", "eyes", "bell"],
    "对勾": ["check", "check mark", "white heavy check"],
    "打勾": ["check", "check mark"],
    "叉": ["cross mark", "multiply", "cancel"],
    "错": ["cross mark", "no"],
    "星": ["star", "sparkles", "glowing"],
    "星星": ["star", "sparkles", "glowing"],
    "闪耀": ["sparkles", "glitter", "star"],
    "皇冠": ["crown", "king", "queen"],
    "王冠": ["crown"],
    "奖杯": ["trophy", "medal", "1st place"],
    "冠军": ["trophy", "1st place", "crown"],
    "钱": ["money", "dollar", "coin", "rich"],
    "金币": ["coin", "money", "gold"],
    "红包": ["red envelope", "money", "gift"],
    "发财": ["money", "dollar", "coin"],
    "音乐": ["music", "note", "notes", "headphone"],
    "音符": ["musical note", "notes"],
    "耳机": ["headphone"],
    "麦克风": ["microphone", "mic"],
    "手机": ["mobile", "phone", "smartphone"],
    "相机": ["camera", "flash"],
    "电脑": ["laptop", "desktop", "computer"],
    "键盘": ["keyboard"],
    "鼠标": ["mouse"],
    "咖啡": ["coffee"],
    "茶": ["tea", "teacup"],
    "猫": ["cat", "kitty"],
    "狗": ["dog", "puppy"],
    "龙": ["dragon"],
    "太阳": ["sun", "sunny"],
    "月亮": ["moon", "crescent"],
    "云": ["cloud"],
    "雨": ["rain", "umbrella", "cloud with rain"],
    "雪": ["snow", "snowflake"],
    "风": ["wind", "dash", "dashing"],
    "花": ["flower", "blossom", "rose", "cherry blossom"],
    "树": ["tree", "evergreen"],
    "庆祝": ["party", "confetti", "tada", "popper"],
    "礼花": ["party popper", "confetti", "fireworks"],
    "派对": ["party", "confetti", "ball"],
    "彩带": ["confetti", "ribbon"],
    "气球": ["balloon"],
    "礼物": ["gift", "present", "wrapped"],
    "加油": ["flexed biceps", "muscle", "fire", "100"],
    "拳头": ["fist", "punch", "oncoming fist"],
    "比耶": ["victory", "peace"],
    "剪刀手": ["victory"],
    "害羞": ["blush", "smiling face with smiling eyes", "pleading"],
    "脸红": ["flushed", "blush"],
    "墨镜": ["sunglasses", "cool"],
    "酷": ["sunglasses", "cool"],
    "思考": ["thinking", "think"],
    "想": ["thinking", "thought"],
    "困": ["sleepy", "sleeping", "yawning"],
    "睡": ["sleeping", "zzz"],
    "生气": ["angry", "rage", "pouting"],
    "怒": ["anger", "angry", "rage"],
    "吐": ["vomiting", "nauseated"],
    "晕": ["dizzy", "woozy"],
    "鬼脸": ["zany", "winking face with tongue"],
    "摊手": ["shrug"],
    "闭嘴": ["zipper", "shushing"],
    "嘘": ["shushing"],
    "书": ["book", "scroll"],
    "毛笔": ["paintbrush", "fountain pen", "calligraphy"],
    "画笔": ["paintbrush", "palette"],
    "剪刀": ["scissors"],
    "胶片": ["film", "clapper", "movie"],
    "电影": ["clapper", "film", "projector"],
    "播放": ["play button"],
    "暂停": ["pause button"],
    "快进": ["fast-forward"],
    "时钟": ["clock", "watch", "timer"],
    "闹钟": ["alarm clock"],
    "倒计时": ["hourglass", "timer", "stopwatch"],
    "定位": ["pin", "pushpin", "compass"],
    "放大镜": ["magnifying glass", "search"],
    "搜索": ["magnifying glass"],
    "标签": ["label", "bookmark", "tag"],
    "文件夹": ["folder"],
    "眼睛": ["eyes", "eye"],
    "看": ["eyes"],
}

_CAT_LOCK = threading.Lock()
_FAV_LOCK = threading.Lock()


def get_sticker_cache_dir(cfg: dict[str, Any]) -> Path:
    d = (config.get_data_dir(cfg) / "cache" / "stickers").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_sticker_vault_dir(cfg: dict[str, Any]) -> Path:
    d = (config.get_data_dir(cfg) / "sticker_vault").resolve()
    d.mkdir(parents=True, exist_ok=True)
    return d


def sanitize_filename(name: str) -> str:
    raw = str(name or "").strip()
    if not raw or "/" in raw or "\\" in raw or ".." in raw or "\x00" in raw:
        raise ValueError("非法文件名")
    clean = re.sub(r"[^a-zA-Z0-9._-]", "", raw)
    if clean != raw or not re.match(r"^[a-zA-Z0-9_-]+\.[a-zA-Z0-9]{2,6}$", clean):
        raise ValueError("非法文件名格式")
    return clean


def is_allowed_sticker_url(url: str) -> bool:
    try:
        u = urlparse(str(url or "").strip())
    except Exception:
        return False
    if u.scheme != "https" or not u.hostname:
        return False
    host = u.hostname.lower()
    return host in ALLOWED_STICKER_HOSTS or host.endswith(".giphy.com")


def _expand_query_terms(q: str) -> list[str]:
    clean = str(q or "").strip().lower()
    if not clean:
        return []
    terms: list[str] = [clean]
    for tok in re.split(r"[\s,，、/|]+", clean):
        if tok and tok not in terms:
            terms.append(tok)
    for zh, ens in ZH_ALIAS.items():
        if zh in clean:
            for e in ens:
                el = e.lower()
                if el not in terms:
                    terms.append(el)
    return terms


def _map_openmoji_category(group: str, subgroups: str, text: str) -> str:
    g = (group or "").lower()
    sg = (subgroups or "").lower()
    t = (text or "").lower()
    if "arrow" in sg or "arrow" in t or "av-symbol" in sg or "geometric" in sg:
        return "arrows"
    if g in ("smileys-emotion", "people-body") or "face" in sg or "hand" in sg:
        return "expressions"
    if (
        "sparkle" in t
        or "fire" in t
        or "flame" in t
        or "boom" in t
        or "collision" in t
        or "party" in t
        or "confetti" in t
        or "lightning" in t
        or "sky-weather" in sg
        or "event" in sg
    ):
        return "effects"
    return "objects"


def _map_noto_category(categories: list[str], tags: list[str]) -> str:
    cats = " ".join(str(x).lower() for x in (categories or []))
    t = " ".join(str(x).lower() for x in (tags or []))
    if "arrow" in t or "symbol" in cats:
        return "arrows"
    if "smiley" in cats or "emotion" in cats or "people" in cats or "gesture" in cats:
        return "expressions"
    if (
        "sparkle" in t
        or "fire" in t
        or "party" in t
        or "celebrat" in cats
        or "weather" in cats
        or "boom" in t
        or "heart" in t
    ):
        return "effects"
    return "objects"


def _load_or_fetch_catalog(cfg: dict[str, Any], filename: str, url: str) -> Any:
    cache_dir = get_sticker_cache_dir(cfg)
    fp = cache_dir / filename
    with _CAT_LOCK:
        if fp.is_file():
            try:
                age = time.time() - fp.stat().st_mtime
                if age < CATALOG_TTL_SEC:
                    return json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                pass
    try:
        with httpx.Client(timeout=25.0, follow_redirects=True) as client:
            resp = client.get(url)
            resp.raise_for_status()
            data = resp.json()
        with _CAT_LOCK:
            tmp = fp.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
            tmp.replace(fp)
        return data
    except Exception as exc:
        if fp.is_file():
            try:
                return json.loads(fp.read_text(encoding="utf-8"))
            except Exception:
                pass
        raise RuntimeError(f"拉取在线贴图目录失败：{models_api.redact_secrets(str(exc))}") from exc


def _list_openmoji_items(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    raw = _load_or_fetch_catalog(cfg, "openmoji_catalog.json", OPENMOJI_CATALOG_URL)
    if not isinstance(raw, list):
        return []
    out: list[dict[str, Any]] = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        if row.get("skintone") or row.get("skintone_combination"):
            continue
        hexcode = str(row.get("hexcode") or "").strip().upper()
        if not hexcode:
            continue
        group = str(row.get("group") or "")
        if group in ("extras-openmoji", "extras-unicode", "flags"):
            continue
        anno = str(row.get("annotation") or "").strip()
        tags = str(row.get("tags") or "").strip()
        sg = str(row.get("subgroups") or "").strip()
        cat = _map_openmoji_category(group, sg, f"{anno} {tags}")
        svg_url = OPENMOJI_SVG_TMPL.format(hexcode=hexcode)
        out.append({
            "id": f"openmoji_{hexcode}",
            "source": "openmoji",
            "title": anno or row.get("emoji") or hexcode,
            "emoji": str(row.get("emoji") or ""),
            "tags": tags,
            "category": cat,
            "format": "svg",
            "animated": False,
            "thumb_url": svg_url,
            "asset_url": svg_url,
            "license": "CC BY-SA 4.0",
            "popularity": 500 if cat in ("arrows", "effects") else 200,
        })
    return out


def _list_noto_items(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    raw = _load_or_fetch_catalog(cfg, "noto_catalog.json", NOTO_CATALOG_URL)
    icons = raw.get("icons", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
    out: list[dict[str, Any]] = []
    for row in icons:
        if not isinstance(row, dict):
            continue
        cp = str(row.get("codepoint") or "").strip().lower()
        if not cp:
            continue
        tags_list = [str(x).strip(":").replace("_", " ") for x in (row.get("tags") or []) if str(x).strip()]
        cats_list = [str(x) for x in (row.get("categories") or [])]
        cat = _map_noto_category(cats_list, tags_list)
        title = tags_list[0] if tags_list else str(row.get("name") or cp)
        out.append({
            "id": f"noto_{cp}",
            "source": "noto",
            "title": title,
            "emoji": "",
            "tags": ", ".join(tags_list),
            "category": cat,
            "format": "gif",
            "animated": True,
            "thumb_url": NOTO_WEBP_TMPL.format(codepoint=cp),
            "asset_url": NOTO_GIF_TMPL.format(codepoint=cp),
            "license": "CC BY 4.0",
            "popularity": int(row.get("popularity") or 0),
        })
    out.sort(key=lambda x: int(x.get("popularity") or 0), reverse=True)
    return out


def _search_giphy_items(cfg: dict[str, Any], q: str, limit: int = 36) -> list[dict[str, Any]]:
    key = str(((cfg.get("sticker_plugin") or {}).get("giphy_api_key")) or os.environ.get("GIPHY_API_KEY") or "").strip()
    if not key:
        return []
    endpoint = "https://api.giphy.com/v1/stickers/search" if q else "https://api.giphy.com/v1/stickers/trending"
    params: dict[str, Any] = {"api_key": key, "limit": min(50, max(12, limit)), "rating": "g", "lang": "zh-CN"}
    if q:
        params["q"] = q
    try:
        with httpx.Client(timeout=12.0, follow_redirects=True) as client:
            resp = client.get(endpoint, params=params)
            resp.raise_for_status()
            payload = resp.json()
        out: list[dict[str, Any]] = []
        for row in payload.get("data") or []:
            gid = str(row.get("id") or "").strip()
            imgs = row.get("images") or {}
            fw = imgs.get("fixed_width") or imgs.get("downsized") or imgs.get("original") or {}
            prev = imgs.get("fixed_width_small") or imgs.get("fixed_width_still") or fw
            asset_url = str(fw.get("url") or "").strip()
            thumb_url = str(prev.get("url") or asset_url).strip()
            if not gid or not asset_url:
                continue
            out.append({
                "id": f"giphy_{gid}",
                "source": "giphy",
                "title": str(row.get("title") or "Giphy 贴纸").strip(),
                "emoji": "",
                "tags": "giphy sticker",
                "category": "expressions",
                "format": "gif",
                "animated": True,
                "thumb_url": thumb_url,
                "asset_url": asset_url,
                "license": "Giphy API",
                "popularity": 400,
            })
        return out
    except Exception as exc:
        raise RuntimeError(f"Giphy 贴纸搜索失败：{models_api.redact_secrets(str(exc))}") from exc


def _score_item(item: dict[str, Any], terms: list[str]) -> int:
    if not terms:
        return int(item.get("popularity") or 100)
    title = str(item.get("title") or "").lower()
    tags = str(item.get("tags") or "").lower()
    emoji = str(item.get("emoji") or "")
    hay = f"{title} {tags} {emoji}"
    score = 0
    for idx, t in enumerate(terms):
        if t in title:
            score += 120 if idx == 0 else 70
        elif t in tags or t in emoji:
            score += 80 if idx == 0 else 45
        elif t in hay:
            score += 20
    return score


def search_stickers(
    cfg: dict[str, Any],
    q: str = "",
    source: str = "noto",
    category: str = "all",
    limit: int = 60,
) -> dict[str, Any]:
    src = str(source or "noto").strip().lower()
    cat = str(category or "all").strip().lower()
    lim = max(12, min(120, int(limit or 60)))
    favs = list_favorites(cfg)
    fav_ids = {str(x.get("id") or "") for x in favs}

    if src == "favorites":
        terms = _expand_query_terms(q)
        items = favs
        if cat and cat != "all":
            items = [x for x in items if str(x.get("category") or "objects") == cat]
        if terms:
            scored = [( _score_item(x, terms), x ) for x in items]
            items = [x for sc, x in scored if sc > 0]
        return {"ok": True, "source": "favorites", "items": [dict(x, is_favorite=True) for x in items[:lim]], "total": len(items)}

    pool: list[dict[str, Any]] = []
    if src == "giphy":
        pool = _search_giphy_items(cfg, q, limit=lim)
    elif src == "openmoji":
        pool = _list_openmoji_items(cfg)
    elif src == "all":
        try:
            pool.extend(_list_noto_items(cfg))
        except Exception:
            pass
        try:
            pool.extend(_list_openmoji_items(cfg))
        except Exception:
            pass
    else:
        pool = _list_noto_items(cfg)

    if cat and cat != "all":
        pool = [x for x in pool if str(x.get("category") or "objects") == cat]

    terms = _expand_query_terms(q)
    if terms and src != "giphy":
        scored: list[tuple[int, dict[str, Any]]] = []
        for it in pool:
            sc = _score_item(it, terms)
            if sc > 0:
                scored.append((sc + min(30, int(it.get("popularity") or 0) // 40), it))
        scored.sort(key=lambda pair: pair[0], reverse=True)
        matched = [it for _, it in scored[:lim]]
    else:
        matched = pool[:lim]

    out_items: list[dict[str, Any]] = []
    for it in matched:
        cp = dict(it)
        cp["is_favorite"] = str(cp.get("id") or "") in fav_ids
        out_items.append(cp)

    return {
        "ok": True,
        "source": src,
        "has_giphy_key": bool(((cfg.get("sticker_plugin") or {}).get("giphy_api_key")) or os.environ.get("GIPHY_API_KEY")),
        "items": out_items,
        "total": len(matched),
    }


def _safe_ext_from_url(url: str, fallback_fmt: str = "png") -> str:
    path = urlparse(str(url or "")).path.lower()
    for ext in (".gif", ".webp", ".svg", ".png", ".jpg", ".jpeg"):
        if path.endswith(ext):
            return ext.lstrip(".")
    f = str(fallback_fmt or "png").lower().lstrip(".")
    return f if f in ("gif", "webp", "svg", "png", "jpg") else "png"


def fetch_and_cache_sticker(
    cfg: dict[str, Any],
    sticker_id: str,
    asset_url: str,
    title: str = "",
    fmt: str = "",
    source: str = "online",
    category: str = "objects",
) -> dict[str, Any]:
    clean_id = re.sub(r"[^a-zA-Z0-9_-]", "_", str(sticker_id or f"stk_{uuid.uuid4().hex[:8]}"))[:64]
    cache_dir = get_sticker_cache_dir(cfg)
    vault_dir = get_sticker_vault_dir(cfg)

    # Check favorite vault first if already permanently saved
    for cand_ext in ("gif", "webp", "svg", "png", "jpg"):
        vp = vault_dir / f"{clean_id}.{cand_ext}"
        if vp.is_file():
            return {
                "ok": True,
                "id": clean_id,
                "bucket": "vault",
                "filename": vp.name,
                "url": f"/api/stickers/file/vault/{vp.name}",
                "mac_path": str(vp),
                "format": cand_ext,
                "animated": cand_ext in ("gif", "webp"),
                "title": title or clean_id,
                "source": source,
                "category": category,
            }

    # Check if already locally cached (e.g. AI generated cache file)
    if asset_url.startswith("/api/stickers/file/cache/"):
        fname = sanitize_filename(asset_url.rsplit("/", 1)[-1])
        cp = cache_dir / fname
        if cp.is_file():
            ext = cp.suffix.lstrip(".").lower() or "png"
            return {
                "ok": True,
                "id": clean_id,
                "bucket": "cache",
                "filename": cp.name,
                "url": f"/api/stickers/file/cache/{cp.name}",
                "mac_path": str(cp),
                "format": ext,
                "animated": ext in ("gif", "webp"),
                "title": title or clean_id,
                "source": source,
                "category": category,
            }

    if not is_allowed_sticker_url(asset_url):
        raise ValueError("不支持的贴图来源域名")

    ext = _safe_ext_from_url(asset_url, fmt or "png")
    digest = hashlib.sha1(f"{clean_id}:{asset_url}".encode("utf-8")).hexdigest()[:10]
    fname = sanitize_filename(f"{clean_id}_{digest}.{ext}")
    target = cache_dir / fname
    if not target.is_file() or target.stat().st_size == 0:
        try:
            with httpx.Client(timeout=20.0, follow_redirects=True) as client:
                resp = client.get(asset_url)
                resp.raise_for_status()
                raw = resp.content
            if not raw:
                raise RuntimeError("下载到的贴图内容为空")
            tmp = target.with_suffix(".tmp")
            tmp.write_bytes(raw)
            tmp.replace(target)
        except Exception as exc:
            raise RuntimeError(f"下载贴图失败：{models_api.redact_secrets(str(exc))}") from exc

    return {
        "ok": True,
        "id": clean_id,
        "bucket": "cache",
        "filename": fname,
        "url": f"/api/stickers/file/cache/{fname}",
        "mac_path": str(target),
        "format": ext,
        "animated": ext in ("gif", "webp"),
        "title": title or clean_id,
        "source": source,
        "category": category,
    }


def _fav_index_path(cfg: dict[str, Any]) -> Path:
    return get_sticker_vault_dir(cfg) / "index.json"


def list_favorites(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    idx_p = _fav_index_path(cfg)
    with _FAV_LOCK:
        if not idx_p.is_file():
            return []
        try:
            rows = json.loads(idx_p.read_text(encoding="utf-8"))
            if not isinstance(rows, list):
                return []
            vault_dir = get_sticker_vault_dir(cfg)
            cleaned: list[dict[str, Any]] = []
            for r in rows:
                if not isinstance(r, dict):
                    continue
                fn = str(r.get("filename") or "").strip()
                if fn and (vault_dir / fn).is_file():
                    cp = dict(r)
                    cp["url"] = f"/api/stickers/file/vault/{fn}"
                    cp["thumb_url"] = cp["url"]
                    cp["asset_url"] = cp["url"]
                    cp["is_favorite"] = True
                    cleaned.append(cp)
            return cleaned
        except Exception:
            return []


def add_favorite(cfg: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    sid = str(item.get("id") or "").strip()
    if not sid:
        raise ValueError("缺少贴图 ID")
    asset_url = str(item.get("asset_url") or item.get("url") or "").strip()
    title = str(item.get("title") or sid).strip()
    fmt = str(item.get("format") or "png").strip()
    src = str(item.get("source") or "online").strip()
    cat = str(item.get("category") or "objects").strip()

    vault_dir = get_sticker_vault_dir(cfg)
    clean_id = re.sub(r"[^a-zA-Z0-9_-]", "_", sid)[:64]

    local_src: Path | None = None
    if item.get("mac_path") and Path(str(item["mac_path"])).is_file():
        local_src = Path(str(item["mac_path"]))
    elif asset_url:
        fetched = fetch_and_cache_sticker(cfg, clean_id, asset_url, title=title, fmt=fmt, source=src, category=cat)
        local_src = Path(str(fetched["mac_path"]))
        fmt = str(fetched.get("format") or fmt)

    if not local_src or not local_src.is_file():
        raise RuntimeError("找不到贴图源文件，无法收藏到本地永久库")

    ext = local_src.suffix.lstrip(".").lower() or _safe_ext_from_url(asset_url, fmt)
    vname = sanitize_filename(f"{clean_id}.{ext}")
    vtarget = vault_dir / vname
    if local_src.resolve() != vtarget.resolve():
        tmp = vtarget.with_suffix(".tmp")
        tmp.write_bytes(local_src.read_bytes())
        tmp.replace(vtarget)

    record = {
        "id": sid,
        "source": src,
        "title": title,
        "tags": str(item.get("tags") or ""),
        "category": cat,
        "format": ext,
        "animated": ext in ("gif", "webp"),
        "filename": vname,
        "url": f"/api/stickers/file/vault/{vname}",
        "thumb_url": f"/api/stickers/file/vault/{vname}",
        "asset_url": f"/api/stickers/file/vault/{vname}",
        "mac_path": str(vtarget),
        "license": str(item.get("license") or ""),
        "is_favorite": True,
        "favorited_at": time.time(),
    }

    idx_p = _fav_index_path(cfg)
    with _FAV_LOCK:
        cur = []
        if idx_p.is_file():
            try:
                cur = json.loads(idx_p.read_text(encoding="utf-8")) or []
            except Exception:
                cur = []
        cur = [x for x in cur if str(x.get("id") or "") != sid]
        cur.insert(0, record)
        tmp_idx = idx_p.with_suffix(".tmp")
        tmp_idx.write_text(json.dumps(cur[:MAX_FAVORITES], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_idx.replace(idx_p)
    return {"ok": True, "item": record, "favorites": list_favorites(cfg)}


def remove_favorite(cfg: dict[str, Any], sticker_id: str) -> dict[str, Any]:
    sid = str(sticker_id or "").strip()
    idx_p = _fav_index_path(cfg)
    vault_dir = get_sticker_vault_dir(cfg)
    with _FAV_LOCK:
        cur = []
        if idx_p.is_file():
            try:
                cur = json.loads(idx_p.read_text(encoding="utf-8")) or []
            except Exception:
                cur = []
        kept = []
        for x in cur:
            if str(x.get("id") or "") == sid:
                fn = str(x.get("filename") or "").strip()
                if fn:
                    try:
                        (vault_dir / sanitize_filename(fn)).unlink(missing_ok=True)
                    except Exception:
                        pass
            else:
                kept.append(x)
        tmp_idx = idx_p.with_suffix(".tmp")
        tmp_idx.write_text(json.dumps(kept[:MAX_FAVORITES], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_idx.replace(idx_p)
    return {"ok": True, "removed_id": sid, "favorites": list_favorites(cfg)}


def chroma_key_to_rgba(img: Image.Image) -> Image.Image:
    """Convert pure #00FF00 green chroma-key background into clean transparent PNG alpha."""
    rgba = img.convert("RGBA")
    arr = np.asarray(rgba, dtype=np.float32).copy()
    r = arr[:, :, 0]
    g = arr[:, :, 1]
    b = arr[:, :, 2]

    max_rb = np.maximum(r, b)
    g_excess = g - max_rb

    # Core chroma screen + feathered edge band
    hard_bg = (g > 115.0) & (g_excess > 62.0)
    soft_bg = (g > 95.0) & (g_excess > 24.0) & (~hard_bg)

    alpha = arr[:, :, 3]
    alpha[hard_bg] = 0.0
    if np.any(soft_bg):
        t = np.clip((62.0 - g_excess[soft_bg]) / (62.0 - 24.0), 0.0, 1.0)
        alpha[soft_bg] = alpha[soft_bg] * (t * t)
        # Mild green spill suppression on semi-transparent fringe
        arr[:, :, 1][soft_bg] = np.minimum(g[soft_bg], max_rb[soft_bg] + 10.0)
    arr[:, :, 3] = np.clip(alpha, 0.0, 255.0)
    return Image.fromarray(arr.astype(np.uint8), mode="RGBA")


_STYLE_PROMPTS = {
    "3d": "cute glossy 3D clay render sticker icon, chunky clean silhouette, soft studio rim light, white die-cut sticker border",
    "flat": "bold flat vector motion-graphics sticker graphic, crisp geometric shapes, vivid high-contrast palette, clean dark outline",
    "handdrawn": "expressive Chinese ink-and-marker hand-drawn doodle sticker, playful bold brush strokes, white sticker border",
    "cyber": "neon futuristic tech HUD / cyber glow sticker graphic, sharp crisp edges, high saturation cyan magenta accents",
    "meme": "funny exaggerated Chinese vlog reaction sticker illustration, bold cartoon outline, expressive punchy design",
}


def ai_generate_sticker(
    cfg: dict[str, Any],
    prompt: str,
    style_preset: str = "3d",
    model_override: str = "",
) -> dict[str, Any]:
    clean_prompt = str(prompt or "").strip()
    if not clean_prompt:
        raise ValueError("请输入贴图描述提示词")

    ai_cfg = cfg.get("ai") or {}
    if str(ai_cfg.get("mode") or "gemini") != "gemini":
        raise RuntimeError("AI 生成透明贴图需要已配置 Gemini API Key（可在系统设置 -> AI 模式切换）")
    gem = ai_cfg.get("gemini") or {}
    api_key = str(gem.get("api_key") or "").strip()
    if not api_key:
        raise RuntimeError("请先在系统设置中填写 Gemini API Key")

    base_url = str(gem.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    st_cfg = cfg.get("sticker_plugin") or {}
    model = str(model_override or st_cfg.get("image_model") or "gemini-3.1-flash-lite-image").strip()
    style_desc = _STYLE_PROMPTS.get(str(style_preset or "3d"), _STYLE_PROMPTS["3d"])

    full_prompt = (
        f"Create a single centered video-editing sticker graphic of: {clean_prompt}. "
        f"Style: {style_desc}. "
        "CRITICAL BACKGROUND RULE: Place the sticker strictly centered with generous padding on a completely flat, solid, "
        "untextured bright pure chroma-key green (#00FF00) background. "
        "Do NOT draw checkerboard grids, shadows on the background, watermarks, or multiple scattered objects. "
        "Keep subject self-contained inside frame margins, no green tint inside the subject."
    )

    url = f"{base_url}/models/{model}:generateContent"
    body = {
        "contents": [{"parts": [{"text": full_prompt}]}],
        "generationConfig": {"responseModalities": ["IMAGE"]},
    }
    try:
        with httpx.Client(timeout=75.0, follow_redirects=True) as client:
            resp = client.post(url, params={"key": api_key}, json=body)
            if resp.status_code >= 400:
                err_txt = models_api.redact_secrets(resp.text[:400])
                raise RuntimeError(f"Gemini 生图接口返回 {resp.status_code}：{err_txt}")
            data = resp.json()
    except RuntimeError:
        raise
    except Exception as exc:
        raise RuntimeError(f"AI 贴图生成请求失败：{models_api.redact_secrets(str(exc))}") from exc

    img_bytes: bytes | None = None
    for cand in data.get("candidates") or []:
        content = cand.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data")
            if isinstance(inline, dict) and inline.get("data"):
                img_bytes = base64.b64decode(inline["data"])
                break
        if img_bytes:
            break

    if not img_bytes:
        raise RuntimeError("AI 模型未返回图像数据，请尝试换用更具体的中文/英文描述或检查图像模型名称")

    src_img = Image.open(io.BytesIO(img_bytes))
    rgba = chroma_key_to_rgba(src_img)
    rgba.thumbnail((720, 720), Image.Resampling.LANCZOS)

    sid = f"ai_stk_{uuid.uuid4().hex[:10]}"
    fname = f"{sid}.png"
    out_path = get_sticker_cache_dir(cfg) / fname
    rgba.save(out_path, format="PNG")

    url_path = f"/api/stickers/file/cache/{fname}"
    item = {
        "id": sid,
        "source": "ai",
        "title": clean_prompt[:24],
        "tags": f"ai {style_preset} {clean_prompt}",
        "category": "effects",
        "format": "png",
        "animated": False,
        "filename": fname,
        "url": url_path,
        "thumb_url": url_path,
        "asset_url": url_path,
        "mac_path": str(out_path),
        "license": "AI Generated (Cached)",
        "is_favorite": False,
    }
    return {"ok": True, "item": item}


def resolve_sticker_file(cfg: dict[str, Any], bucket: str, filename: str) -> Path:
    b = str(bucket or "").strip().lower()
    if b not in ("cache", "vault"):
        raise ValueError("不支持的贴图存储桶")
    clean = sanitize_filename(filename)
    base = get_sticker_cache_dir(cfg) if b == "cache" else get_sticker_vault_dir(cfg)
    p = (base / clean).resolve()
    if p.parent != base or not p.is_file():
        raise FileNotFoundError("贴图文件不存在")
    return p
