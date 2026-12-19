from __future__ import annotations

import json
import sqlite3
import subprocess
import threading
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

import httpx


def _detect_kongying_app_path(cfg: dict[str, Any]) -> str:
    ky = cfg.get("kongying") or {}
    cands: list[str] = []
    explicit = str(ky.get("app_path") or "").strip()
    if explicit:
        cands.append(explicit)
    cands.extend([
        "/Applications/空影.app",
        "/Applications/Koshow.app",
        "/Applications/MediaVault.app",
        str(Path.home() / "Applications" / "空影.app"),
        str(Path.home() / "Applications" / "Koshow.app"),
    ])
    for raw in cands:
        try:
            p = Path(raw).expanduser()
            if p.exists():
                return str(p)
        except OSError:
            continue
    return explicit


def _resolve_local_data_dir(cfg: dict[str, Any]) -> Path:
    ky = cfg.get("kongying") or {}
    raw = str(ky.get("local_data_dir") or "~/.cosmos-mediavault/data").strip()
    return Path(raw).expanduser()


def _resolve_candidate_endpoints(cfg: dict[str, Any]) -> list[str]:
    ky = cfg.get("kongying") or {}
    cands: list[str] = []
    explicit = str(ky.get("endpoint_url") or "").strip().rstrip("/")
    if explicit:
        cands.append(explicit)
    if bool(ky.get("auto_detect", True)):
        last_port_file = Path.home() / ".cosmos-mediavault" / "last_port"
        if last_port_file.is_file():
            try:
                port = int(last_port_file.read_text(encoding="utf-8").strip())
                if 1 <= port <= 65535:
                    cands.append(f"http://127.0.0.1:{port}")
            except Exception:
                pass
        for default_ep in ("http://127.0.0.1:8000", "http://127.0.0.1:18923"):
            if default_ep not in cands:
                cands.append(default_ep)
    return cands


def _open_readonly_sqlite(db_path: Path) -> sqlite3.Connection | None:
    if not db_path.is_file():
        return None
    try:
        uri = f"file:{quote(str(db_path), safe='/')}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, timeout=3.0)
        conn.row_factory = sqlite3.Row
        return conn
    except Exception:
        return None


def _table_has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        return any(str(r["name"] if isinstance(r, sqlite3.Row) else r[1]) == column for r in rows)
    except Exception:
        return False


def _probe_http_endpoint(ep: str, timeout: float = 2.0) -> dict[str, Any] | None:
    """Probe any MediaVault/Koshow HTTP endpoint (supports both /api/health and /api/system/version)."""
    clean_ep = str(ep or "").strip().rstrip("/")
    if not clean_ep:
        return None
    if not clean_ep.startswith(("http://", "https://")):
        clean_ep = "http://" + clean_ep
    try:
        with httpx.Client(timeout=timeout) as client:
            site_name = ""
            alive = False
            try:
                hr = client.get(f"{clean_ep}/api/health")
                if hr.status_code == 200:
                    hd = hr.json() if hr.content else {}
                    if isinstance(hd, dict) and (hd.get("status") == "ok" or hd.get("ok") is True or hd.get("db_ok") is True):
                        alive = True
                        site_name = str(hd.get("site") or hd.get("site_name") or hd.get("app_name") or "").strip()
            except Exception:
                pass
            if not alive:
                vr_sys = client.get(f"{clean_ep}/api/system/version")
                if vr_sys.status_code == 200:
                    vd = vr_sys.json() if vr_sys.content else {}
                    alive = True
                    site_name = str(vd.get("site_name") or vd.get("app_name") or "空影").strip()
            if not alive:
                return None

            video_count = 0
            audio_count = 0
            try:
                vr = client.get(f"{clean_ep}/api/assets", params={"page_size": 1})
                if vr.status_code == 200:
                    video_count = int(vr.json().get("total") or 0)
            except Exception:
                pass
            try:
                ar = client.get(f"{clean_ep}/api/audio/bootstrap", params={"scope_mode": "all"})
                if ar.status_code == 200:
                    audio_count = int((ar.json().get("stats") or {}).get("total_count") or 0)
            except Exception:
                pass
            return {
                "endpoint": clean_ep,
                "site_name": site_name or "空影资产库",
                "video_count": video_count,
                "audio_count": audio_count,
            }
    except Exception:
        return None


def detect_kongying_extension(cfg: dict[str, Any]) -> dict[str, Any]:
    """
    Detect connected 空影 / MediaVault asset library (strictly read-only).
    Priority rule:
      - If user explicitly configured `kongying.endpoint_url`, ONLY use that endpoint
        (never silently fall back to local ~/.cosmos-mediavault SQLite).
      - Otherwise auto-detect local HTTP ports first, then read-only local SQLite.
    """
    ky = cfg.get("kongying") or {}
    auto_detect = bool(ky.get("auto_detect", True))
    explicit_ep = str(ky.get("endpoint_url") or "").strip().rstrip("/")
    data_dir = _resolve_local_data_dir(cfg)
    vault_db = data_dir / "vault.db"
    audio_db = data_dir / "audio_vault" / "audio_vault.db"

    app_path = _detect_kongying_app_path(cfg)
    app_installed = bool(app_path and Path(app_path).expanduser().exists())
    installed = bool(
        explicit_ep
        or app_installed
        or (auto_detect and (vault_db.is_file() or audio_db.is_file() or (Path.home() / ".cosmos-mediavault").is_dir()))
    )

    # 1. Manual override takes ABSOLUTE priority (no silent fallback to local test SQLite)
    if explicit_ep:
        probed = _probe_http_endpoint(explicit_ep, timeout=2.5)
        if probed is not None:
            return {
                "installed": True,
                "active": True,
                "mode": "http",
                "manual_override": True,
                "site_name": probed["site_name"],
                "endpoint": probed["endpoint"],
                "local_data_dir": str(data_dir),
                "app_path": app_path,
                "app_installed": app_installed,
                "bind_summary": f"已连接手动指定的资产库（{probed['site_name']}）",
                "video_count": probed["video_count"],
                "audio_count": probed["audio_count"],
            }
        clean_ep = explicit_ep if explicit_ep.startswith(("http://", "https://")) else ("http://" + explicit_ep)
        return {
            "installed": True,
            "active": False,
            "mode": "http_error",
            "manual_override": True,
            "site_name": "手动指定未连通",
            "endpoint": clean_ep,
            "local_data_dir": str(data_dir),
            "app_path": app_path,
            "app_installed": app_installed,
            "bind_summary": f"无法连接手动指定地址：{clean_ep}（请检查网络或点「恢复自动」）",
            "video_count": 0,
            "audio_count": 0,
        }

    # 2. Auto-detect local HTTP services first
    if auto_detect:
        for ep in _resolve_candidate_endpoints(cfg):
            probed = _probe_http_endpoint(ep, timeout=0.8)
            if probed is not None:
                return {
                    "installed": True,
                    "active": True,
                    "mode": "http",
                    "manual_override": False,
                    "site_name": probed["site_name"],
                    "endpoint": probed["endpoint"],
                    "local_data_dir": str(data_dir),
                    "app_path": app_path,
                    "app_installed": app_installed,
                    "bind_summary": "已检测到空影资产库并自动绑定",
                    "video_count": probed["video_count"],
                    "audio_count": probed["audio_count"],
                }

    # 3. Fall back to direct zero-copy read-only SQLite access on ~/.cosmos-mediavault/data/
    if auto_detect and (vault_db.is_file() or audio_db.is_file()):
        video_count = 0
        audio_count = 0
        site_name = "空影本地库"
        conn = _open_readonly_sqlite(vault_db)
        if conn is not None:
            try:
                where_v = "WHERE COALESCE(is_missing,0)=0" if _table_has_column(conn, "media_assets", "is_missing") else ""
                row = conn.execute(f"SELECT COUNT(*) AS c FROM media_assets {where_v}").fetchone()
                video_count = int(row["c"]) if row else 0
            except Exception:
                pass
            finally:
                conn.close()
        aconn = _open_readonly_sqlite(audio_db)
        if aconn is not None:
            try:
                where_a = "WHERE COALESCE(is_missing,0)=0" if _table_has_column(aconn, "audio_assets", "is_missing") else ""
                row = aconn.execute(f"SELECT COUNT(*) AS c FROM audio_assets {where_a}").fetchone()
                audio_count = int(row["c"]) if row else 0
            except Exception:
                pass
            finally:
                aconn.close()
        return {
            "installed": True,
            "active": True,
            "mode": "sqlite",
            "manual_override": False,
            "site_name": site_name,
            "endpoint": "",
            "local_data_dir": str(data_dir),
            "app_path": app_path,
            "app_installed": app_installed,
            "bind_summary": "已检测到空影本机库并自动绑定",
            "video_count": video_count,
            "audio_count": audio_count,
        }

    return {
        "installed": installed,
        "active": False,
        "mode": "none",
        "manual_override": False,
        "site_name": "未连接空影",
        "endpoint": "",
        "local_data_dir": str(data_dir),
        "app_path": app_path,
        "app_installed": app_installed,
        "bind_summary": "未检测到运行中的空影资产库",
        "video_count": 0,
        "audio_count": 0,
    }


def _collect_top_tags(items: list[dict[str, Any]], max_tags: int = 24) -> list[dict[str, Any]]:
    counts: dict[str, int] = {}
    for it in items:
        for tg in it.get("tags") or []:
            s = str(tg or "").strip()
            if s:
                counts[s] = counts.get(s, 0) + 1
    ranked = sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"tag": k, "count": v} for k, v in ranked[:max_tags]]


def list_kongying_videos(
    cfg: dict[str, Any],
    query: str = "",
    category: str = "",
    tag: str = "",
    media_type: str = "",
    limit: int = 60,
) -> dict[str, Any]:
    """Query video/image B-roll assets from connected 空影 extension (read-only, synced categories & tags)."""
    status = detect_kongying_extension(cfg)
    if not status["active"]:
        return {"ok": True, "status": status, "items": [], "categories": [], "available_tags": [], "total": 0}

    q = (query or "").strip()
    cat = (category or "").strip()
    tg = (tag or "").strip()
    mtype = (media_type or "").strip()
    lim = max(1, min(150, int(limit or 60)))

    if status["mode"] == "http" and status["endpoint"]:
        ep = status["endpoint"]
        try:
            with httpx.Client(timeout=3.0) as client:
                # 1. Fetch live categories from 空影
                cats: list[dict[str, Any]] = []
                cat_id_filter: int | None = None
                try:
                    cr = client.get(f"{ep}/api/categories")
                    if cr.status_code == 200:
                        raw_cats = cr.json().get("items") or []
                        for c in raw_cats:
                            if not isinstance(c, dict):
                                continue
                            c_obj = {
                                "id": c.get("id"),
                                "slug": str(c.get("slug") or ""),
                                "name": str(c.get("name") or c.get("slug") or ""),
                            }
                            cats.append(c_obj)
                            if cat and cat != "all" and (
                                cat == c_obj["slug"]
                                or cat == str(c_obj["id"])
                                or cat == c_obj["name"]
                            ):
                                try:
                                    cat_id_filter = int(c.get("id"))
                                except Exception:
                                    pass
                except Exception:
                    cats = []

                params: dict[str, Any] = {"page": 1, "page_size": lim, "sort": "newest"}
                if q:
                    params["q"] = q
                if cat_id_filter is not None:
                    params["category_id"] = cat_id_filter
                elif cat and cat != "all" and cat.isdigit():
                    params["category_id"] = int(cat)
                if tg and tg != "all":
                    params["tag"] = tg
                if mtype and mtype != "all":
                    params["media_type"] = mtype

                r = client.get(f"{ep}/api/assets", params=params)
                if r.status_code == 200:
                    data = r.json()
                    items = []
                    for it in data.get("items") or []:
                        aid = it.get("id")
                        thumbs = it.get("thumb_paths") or []
                        thumb_urls: list[str] = []
                        for tp in thumbs:
                            tp_s = str(tp or "").strip()
                            if not tp_s:
                                continue
                            if tp_s.startswith("http://") or tp_s.startswith("https://"):
                                thumb_urls.append(tp_s)
                            else:
                                thumb_urls.append(f"{ep}/api/media/thumb/{quote(tp_s.lstrip('/'), safe='/')}")
                        thumb_url = thumb_urls[0] if thumb_urls else ""
                        proxy_rel = str(it.get("proxy_path") or "").strip().lstrip("/")
                        proxy_url = (
                            f"{ep}/api/media/proxy/{quote(proxy_rel, safe='/')}"
                            if proxy_rel
                            else f"{ep}/api/media/original/{aid}"
                        )
                        items.append({
                            "id": f"ky_{aid}",
                            "raw_id": aid,
                            "title": str(it.get("summary") or it.get("filename") or f"素材_{aid}"),
                            "filename": str(it.get("filename") or ""),
                            "category": str(it.get("category_name") or it.get("category_slug") or ""),
                            "category_slug": str(it.get("category_slug") or ""),
                            "category_id": it.get("category_id"),
                            "media_type": str(it.get("media_type") or "video"),
                            "duration": float(it.get("duration") or 0.0),
                            "width": int(it.get("width") or 0),
                            "height": int(it.get("height") or 0),
                            "fps": float(it.get("fps") or 30.0),
                            "mac_path": str(it.get("mac_path") or it.get("source_path") or ""),
                            "proxy_url": proxy_url,
                            "thumb_url": thumb_url,
                            "thumb_urls": thumb_urls,
                            "tags": it.get("tags") or [],
                            "source": "kongying_http",
                        })
                    return {
                        "ok": True,
                        "status": status,
                        "items": items,
                        "categories": cats,
                        "available_tags": _collect_top_tags(items),
                        "total": int(data.get("total") or len(items)),
                    }
        except Exception:
            pass

    # SQLite zero-copy read-only fallback
    data_dir = _resolve_local_data_dir(cfg)
    conn = _open_readonly_sqlite(data_dir / "vault.db")
    if conn is None:
        return {"ok": True, "status": status, "items": [], "categories": [], "available_tags": [], "total": 0}
    try:
        cats = [
            {"id": int(r["id"]), "slug": str(r["slug"]), "name": str(r["name"])}
            for r in conn.execute("SELECT id, slug, name FROM categories ORDER BY sort_order ASC").fetchall()
        ]
        where = ["COALESCE(m.status,'approved')='approved'"]
        if _table_has_column(conn, "media_assets", "is_missing"):
            where.append("COALESCE(m.is_missing,0)=0")
        params: list[Any] = []
        if cat and cat != "all":
            if cat.isdigit():
                where.append("c.id = ?")
                params.append(int(cat))
            else:
                where.append("(c.slug = ? OR c.name = ?)")
                params.extend([cat, cat])
        if mtype and mtype != "all":
            where.append("m.media_type = ?")
            params.append(mtype)
        if tg and tg != "all":
            where.append("m.tags LIKE ?")
            params.append(f"%{tg}%")
        if q:
            like = f"%{q}%"
            where.append("(m.filename LIKE ? OR m.summary LIKE ? OR m.tags LIKE ? OR m.semantic_path LIKE ?)")
            params.extend([like, like, like, like])
        sql = f"""
            SELECT m.*, c.slug AS category_slug, c.name AS category_name
            FROM media_assets m
            JOIN categories c ON m.category_id = c.id
            WHERE {' AND '.join(where)}
            ORDER BY m.id DESC
            LIMIT ?
        """
        params.append(lim)
        rows = conn.execute(sql, params).fetchall()
        items = []
        for r in rows:
            d = dict(r)
            aid = d["id"]
            try:
                thumbs = json.loads(d.get("thumb_paths") or "[]")
            except Exception:
                thumbs = []
            try:
                tags = json.loads(d.get("tags") or "[]")
            except Exception:
                tags = []
            src_path = str(d.get("source_path") or "")
            proxy_rel = str(d.get("proxy_path") or "")
            proxy_abs = str((data_dir / proxy_rel)) if proxy_rel else ""
            thumb_urls: list[str] = []
            for tp in thumbs or []:
                cand_t = data_dir / str(tp)
                if cand_t.is_file():
                    thumb_urls.append(f"/api/media/stream?path={quote(str(cand_t))}")
            thumb_url = thumb_urls[0] if thumb_urls else ""
            items.append({
                "id": f"ky_{aid}",
                "raw_id": aid,
                "title": str(d.get("summary") or d.get("filename") or f"素材_{aid}"),
                "filename": str(d.get("filename") or ""),
                "category": str(d.get("category_name") or ""),
                "category_slug": str(d.get("category_slug") or ""),
                "category_id": d.get("category_id"),
                "media_type": str(d.get("media_type") or "video"),
                "duration": float(d.get("duration") or 0.0),
                "width": int(d.get("width") or 0),
                "height": int(d.get("height") or 0),
                "fps": float(d.get("fps") or 30.0),
                "mac_path": src_path,
                "proxy_url": f"/api/media/stream?path={quote(proxy_abs if proxy_abs and Path(proxy_abs).is_file() else src_path)}" if (proxy_abs or src_path) else "",
                "thumb_url": thumb_url,
                "thumb_urls": thumb_urls,
                "tags": tags,
                "source": "kongying_sqlite",
            })
        return {
            "ok": True,
            "status": status,
            "items": items,
            "categories": cats,
            "available_tags": _collect_top_tags(items),
            "total": len(items),
        }
    finally:
        conn.close()


def list_kongying_audio(
    cfg: dict[str, Any],
    query: str = "",
    kind: str = "all",
    category: str = "all",
    limit: int = 60,
) -> dict[str, Any]:
    """Query audio assets from connected 空影 extension (strictly read-only)."""
    status = detect_kongying_extension(cfg)
    if not status["active"]:
        return {"ok": True, "status": status, "items": [], "categories": []}

    q = (query or "").strip()
    lim = max(1, min(150, int(limit or 60)))

    if status["mode"] == "http" and status["endpoint"]:
        ep = status["endpoint"]
        try:
            with httpx.Client(timeout=2.5) as client:
                params: dict[str, Any] = {"page": 1, "page_size": lim}
                if q:
                    params["q"] = q
                if kind and kind != "all":
                    params["audio_kind"] = kind
                if category and category != "all":
                    params["category"] = category
                r = client.get(f"{ep}/api/audio/assets", params=params)
                if r.status_code == 200:
                    data = r.json()
                    out = []
                    cats: list[str] = []
                    for it in data.get("items") or []:
                        aid = it.get("id")
                        item = dict(it)
                        item["id"] = f"ky_a_{aid}"
                        item["raw_id"] = aid
                        item["source"] = "kongying_http"
                        item["stream_url"] = f"{ep}/api/audio/stream/{aid}"
                        c_name = str(item.get("category") or "").strip()
                        if c_name and c_name not in cats:
                            cats.append(c_name)
                        out.append(item)
                    return {"ok": True, "status": status, "items": out, "categories": cats}
        except Exception:
            pass

    data_dir = _resolve_local_data_dir(cfg)
    aconn = _open_readonly_sqlite(data_dir / "audio_vault" / "audio_vault.db")
    if aconn is None:
        return {"ok": True, "status": status, "items": [], "categories": []}
    try:
        where: list[str] = []
        if _table_has_column(aconn, "audio_assets", "is_missing"):
            where.append("COALESCE(is_missing,0)=0")
        params: list[Any] = []
        if kind and kind != "all":
            where.append("audio_kind = ?")
            params.append(kind)
        if category and category != "all":
            where.append("category = ?")
            params.append(category)
        if q:
            like = f"%{q}%"
            where.append("(title_cn LIKE ? OR filename LIKE ? OR tags LIKE ? OR summary LIKE ?)")
            params.extend([like, like, like, like])
        where_sql = f"WHERE {' AND '.join(where)}" if where else ""
        rows = aconn.execute(
            f"SELECT * FROM audio_assets {where_sql} ORDER BY id DESC LIMIT ?",
            [*params, lim],
        ).fetchall()
        out = []
        cats = []
        for r in rows:
            d = dict(r)
            src = str(d.get("source_path") or d.get("relative_path") or "")
            for jf, dval in (("tags", []), ("waveform_peaks", [])):
                try:
                    d[jf] = json.loads(d.get(jf) or "[]")
                except Exception:
                    d[jf] = dval
            d["raw_id"] = d["id"]
            d["id"] = f"ky_a_{d['id']}"
            d["source"] = "kongying_sqlite"
            d["mac_path"] = src
            d["stream_url"] = f"/api/media/stream?path={quote(src)}" if src else ""
            c_name = str(d.get("category") or "").strip()
            if c_name and c_name not in cats:
                cats.append(c_name)
            out.append(d)
        return {"ok": True, "status": status, "items": out, "categories": cats}
    finally:
        aconn.close()


def read_kongying_ai_config() -> dict[str, Any]:
    """Optionally read user's existing ~/.cosmos-mediavault/config.json AI keys upon explicit user request."""
    p = Path.home() / ".cosmos-mediavault" / "config.json"
    if not p.is_file():
        return {"found": False}
    try:
        data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
        ai = data.get("ai") or {}
        ap = data.get("audio_plugin") or {}
        return {
            "found": True,
            "ai": {
                "mode": ai.get("mode") or "gemini",
                "gemini": ai.get("gemini") or {},
                "openai_compat": ai.get("openai_compat") or {},
            },
            "freesound_api_key": ap.get("freesound_api_key") or "",
            "jamendo_client_id": ap.get("jamendo_client_id") or "",
        }
    except Exception:
        return {"found": False}


# ======================================================================
# App Binding / Auto-Launch & GitHub DMG Installer Download
# ======================================================================

def launch_and_bind_kongying_app(cfg: dict[str, Any], app_path: str) -> dict[str, Any]:
    raw = str(app_path or "").strip()
    if not raw:
        raise ValueError("未指定空影应用程序路径")
    app_p = Path(raw).expanduser()
    if not app_p.exists():
        raise ValueError("所选的空影应用程序不存在")

    try:
        subprocess.Popen(["open", str(app_p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except Exception as exc:
        raise RuntimeError(f"启动空影应用程序失败：{exc}")

    # Probe local HTTP endpoint up to ~10s after launching
    probe_cfg = dict(cfg or {})
    ky = dict(probe_cfg.get("kongying") or {})
    ky["app_path"] = str(app_p)
    ky["auto_detect"] = True
    probe_cfg["kongying"] = ky

    found_ep = ""
    for _ in range(12):
        time.sleep(0.8)
        cands: list[str] = []
        last_port_file = Path.home() / ".cosmos-mediavault" / "last_port"
        if last_port_file.is_file():
            try:
                port = int(last_port_file.read_text(encoding="utf-8").strip())
                if 1 <= port <= 65535:
                    cands.append(f"http://127.0.0.1:{port}")
            except Exception:
                pass
        for ep in ("http://127.0.0.1:8000", "http://127.0.0.1:8010", "http://127.0.0.1:18923"):
            if ep not in cands:
                cands.append(ep)
        for ep in cands:
            probed = _probe_http_endpoint(ep, timeout=0.7)
            if probed is not None:
                found_ep = probed["endpoint"]
                break
        if found_ep:
            break

    if found_ep:
        ky["endpoint_url"] = found_ep
        probe_cfg["kongying"] = ky
        st = detect_kongying_extension(probe_cfg)
        return {
            "ok": True,
            "launched": True,
            "connected": True,
            "endpoint_url": found_ep,
            "app_path": str(app_p),
            "message": f"已启动空影并自动绑定服务：{found_ep}",
            "status": st,
        }

    st = detect_kongying_extension(probe_cfg)
    return {
        "ok": True,
        "launched": True,
        "connected": bool(st.get("active")),
        "endpoint_url": str(st.get("endpoint") or ""),
        "app_path": str(app_p),
        "message": "已启动空影程序，待服务就绪后点击「重新检测」或填入服务地址",
        "status": st,
    }


_DMG_DL_LOCK = threading.Lock()
_DMG_DL_STATE: dict[str, Any] = {
    "running": False,
    "done": False,
    "percent": 0,
    "downloaded_bytes": 0,
    "total_bytes": 0,
    "filename": "",
    "saved_path": "",
    "error": "",
    "message": "",
}


def get_kongying_dmg_download_status() -> dict[str, Any]:
    with _DMG_DL_LOCK:
        return {"ok": True, **_DMG_DL_STATE}


def start_kongying_dmg_download() -> dict[str, Any]:
    with _DMG_DL_LOCK:
        if _DMG_DL_STATE.get("running"):
            return {"ok": True, "already_running": True, **_DMG_DL_STATE}
        _DMG_DL_STATE.update({
            "running": True,
            "done": False,
            "percent": 1,
            "downloaded_bytes": 0,
            "total_bytes": 0,
            "filename": "",
            "saved_path": "",
            "error": "",
            "message": "正在查询最新空影安装包...",
        })

    def _worker() -> None:
        part_path: Path | None = None
        try:
            with httpx.Client(timeout=httpx.Timeout(connect=12.0, read=60.0, write=15.0, pool=10.0), follow_redirects=True) as client:
                r = client.get(
                    "https://api.github.com/repos/lubuxian/cosmos-mediavault/releases/latest",
                    headers={"Accept": "application/vnd.github+json", "User-Agent": "PaoyingDesktop"},
                )
                if r.status_code != 200:
                    raise RuntimeError(f"查询 GitHub 发布页失败（HTTP {r.status_code}），可点击「前往 GitHub」手动下载")
                rel = r.json()
                assets = rel.get("assets") or []
                dmg_asset = None
                for a in assets:
                    name = str(a.get("name") or "")
                    if name.lower().endswith(".dmg") and a.get("browser_download_url"):
                        dmg_asset = a
                        break
                if not dmg_asset:
                    raise RuntimeError("未在最新版本中找到 DMG 安装包，请点击「前往 GitHub」查看")

                dl_url = str(dmg_asset["browser_download_url"])
                fname = Path(str(dmg_asset.get("name") or "koshow-macOS.dmg")).name
                total = int(dmg_asset.get("size") or 0)
                downloads_dir = Path.home() / "Downloads"
                downloads_dir.mkdir(parents=True, exist_ok=True)
                dest_path = downloads_dir / fname
                part_path = downloads_dir / f".{fname}.part"

                with _DMG_DL_LOCK:
                    _DMG_DL_STATE.update({
                        "filename": fname,
                        "total_bytes": total,
                        "message": f"正在下载 {fname}...",
                    })

                got = 0
                with client.stream("GET", dl_url, headers={"User-Agent": "PaoyingDesktop"}) as sr:
                    if sr.status_code != 200:
                        raise RuntimeError(f"下载失败（HTTP {sr.status_code}）")
                    if not total:
                        try:
                            total = int(sr.headers.get("content-length") or 0)
                        except Exception:
                            total = 0
                    with open(part_path, "wb") as f:
                        for chunk in sr.iter_bytes(chunk_size=65536):
                            if not chunk:
                                continue
                            f.write(chunk)
                            got += len(chunk)
                            pct = int(min(99, round((got / total) * 100))) if total > 0 else 50
                            with _DMG_DL_LOCK:
                                _DMG_DL_STATE.update({
                                    "downloaded_bytes": got,
                                    "total_bytes": total,
                                    "percent": pct,
                                    "message": f"正在下载 {fname}（{pct}%）",
                                })
                part_path.replace(dest_path)
                with _DMG_DL_LOCK:
                    _DMG_DL_STATE.update({
                        "running": False,
                        "done": True,
                        "percent": 100,
                        "saved_path": str(dest_path),
                        "error": "",
                        "message": f"已下载至下载文件夹：{fname}",
                    })
        except Exception as exc:
            if part_path is not None:
                try:
                    part_path.unlink(missing_ok=True)
                except OSError:
                    pass
            with _DMG_DL_LOCK:
                _DMG_DL_STATE.update({
                    "running": False,
                    "done": False,
                    "error": str(exc),
                    "message": str(exc),
                })

    threading.Thread(target=_worker, daemon=True).start()
    return get_kongying_dmg_download_status()
