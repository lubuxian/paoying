from __future__ import annotations

import hashlib
import json
import math
import operator
import re
import sqlite3
import threading
import time
from array import array
from collections import OrderedDict
from pathlib import Path
from typing import Any, Callable

from config import load_config
from db import checkpoint_wal, get_connection, get_runtime_config, record_ai_usage, utc_now_iso
from models_api import _post_with_retry, detect_advanced_protocol, estimate_cost_usd, redact_secrets

DEFAULT_GEMINI_EMBED_MODEL = "gemini-embedding-001"
DEFAULT_OPENAI_EMBED_MODEL = "text-embedding-v3"
DEFAULT_EMBED_DIM = 768
EMBED_BATCH_SIZE = 40
QUERY_CACHE_MAX = 128
QUERY_CACHE_TTL_SEC = 1800.0
DEFAULT_MIN_SEMANTIC_SCORE = 0.655

_CACHE_LOCK = threading.Lock()
_QUERY_VEC_CACHE: OrderedDict[tuple[str, str, int, str], tuple[float, array]] = OrderedDict()
_INDEX_CACHE: dict[str, Any] = {
    "key": None,
    "vectors": {},  # asset_id -> array('f')
}

_BARE_FILE_RE = re.compile(r"^[A-Za-z0-9_.\-]{1,40}\.(mp4|mov|mxf|mkv|jpg|jpeg|png|webp|tif|tiff)$", re.IGNORECASE)
_BARE_CODE_RE = re.compile(r"^(?:[A-Za-z]{1,6}[_-]?\d{2,8}|[0-9]{4,10})$")


def get_embedding_config(cfg: dict[str, Any]) -> dict[str, Any]:
    """Resolve active embedding provider, model, endpoint, API key, and vector dimension."""
    ai_cfg = cfg.get("ai", {})
    mode = str(ai_cfg.get("mode") or "gemini").strip().lower()
    if mode == "openai_compat":
        oc = ai_cfg.get("openai_compat", {})
        base_url = str(oc.get("base_url") or "https://dashscope.aliyuncs.com/compatible-mode/v1").rstrip("/")
        api_key = str(oc.get("api_key") or "").strip()
        model = str(oc.get("embedding_model") or DEFAULT_OPENAI_EMBED_MODEL).strip()
        dim = int(oc.get("embedding_dim") or DEFAULT_EMBED_DIM)
        return {
            "provider": "openai_compat",
            "model": model,
            "base_url": base_url,
            "api_key": api_key,
            "dim": dim,
            "enabled": bool(base_url and api_key),
        }

    gc = ai_cfg.get("gemini", {})
    base_url = str(gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    api_key = str(gc.get("api_key") or "").strip()
    adv_model = str(gc.get("model") or "").strip()
    proto = detect_advanced_protocol(base_url, adv_model)
    dim = int(gc.get("embedding_dim") or DEFAULT_EMBED_DIM)

    if proto == "openai_compat":
        default_emb = "openai/text-embedding-3-small" if "openrouter.ai" in base_url.lower() else "text-embedding-3-small"
        model = str(gc.get("embedding_model") or default_emb).strip()
        return {
            "provider": "openai_compat",
            "model": model,
            "base_url": base_url,
            "api_key": api_key,
            "dim": dim,
            "enabled": bool(base_url and api_key),
        }

    if proto == "anthropic":
        return {
            "provider": "anthropic",
            "model": "",
            "base_url": base_url,
            "api_key": api_key,
            "dim": dim,
            "enabled": False,
        }

    model = str(gc.get("embedding_model") or DEFAULT_GEMINI_EMBED_MODEL).strip()
    return {
        "provider": "gemini",
        "model": model,
        "base_url": base_url,
        "api_key": api_key,
        "dim": dim,
        "enabled": bool(api_key),
    }


def _parse_json_list(raw: Any) -> list[str]:
    if isinstance(raw, list):
        return [str(x).strip() for x in raw if str(x).strip()]
    if isinstance(raw, str) and raw.strip():
        try:
            arr = json.loads(raw)
            if isinstance(arr, list):
                return [str(x).strip() for x in arr if str(x).strip()]
        except json.JSONDecodeError:
            pass
    return []


def build_asset_embed_text(row: dict[str, Any]) -> str:
    """Build concise, high-signal Chinese/English text representation from existing asset metadata."""
    cat_name = str(row.get("category_name") or "").strip()
    sem_path = str(row.get("semantic_path") or "").strip()
    if not sem_path:
        dl1 = str(row.get("dir_level1") or "").strip()
        dl2 = str(row.get("dir_level2") or "").strip()
        sem_path = f"{dl1} / {dl2}".strip(" /")
    filename = str(row.get("filename") or "").strip()
    stem = Path(filename).stem if filename else ""
    mtype = str(row.get("media_type") or "video").strip()
    mtype_cn = "图片" if mtype == "image" else "视频"
    summary = str(row.get("summary") or "").strip()
    tags = _parse_json_list(row.get("tags"))
    voice_note = str(row.get("voice_note") or "").strip()
    voice_kws = _parse_json_list(row.get("voice_keywords"))
    user_notes = str(row.get("user_notes") or "").strip()

    parts: list[str] = []
    if cat_name:
        parts.append(f"分类：{cat_name}（{mtype_cn}）")
    else:
        parts.append(f"类型：{mtype_cn}")
    if sem_path and sem_path != cat_name:
        parts.append(f"目录：{sem_path}")
    if stem:
        parts.append(f"名称：{stem}")
    if summary:
        parts.append(f"画面：{summary}")
    if tags:
        parts.append(f"标签：{'、'.join(tags)}")
    if voice_kws:
        parts.append(f"口播词：{'、'.join(voice_kws)}")
    if voice_note:
        parts.append(f"口播：{voice_note[:180]}")
    if user_notes:
        parts.append(f"笔记：{user_notes[:180]}")

    return "\n".join(parts).strip() or filename or f"asset_{row.get('id', '')}"


def compute_content_hash(text: str) -> str:
    """Return short deterministic hash of asset embedding text."""
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()[:16]


def l2_normalize(values: list[float] | array) -> array:
    """Return L2-normalized float32 array('f')."""
    sq = 0.0
    for v in values:
        fv = float(v)
        sq += fv * fv
    norm = math.sqrt(sq)
    if norm <= 1e-12:
        return array("f", [0.0 for _ in values])
    inv = 1.0 / norm
    return array("f", (float(v) * inv for v in values))


def pack_vector(vec: array) -> bytes:
    """Serialize float32 array('f') to raw little-endian bytes for SQLite BLOB."""
    return vec.tobytes()


def unpack_vector(blob: bytes) -> array:
    """Deserialize SQLite BLOB back into float32 array('f')."""
    arr = array("f")
    if blob:
        arr.frombytes(blob)
    return arr


def dot_product(a: array, b: array) -> float:
    """Compute dot product (= cosine similarity for unit vectors) in C-speed sum(map(mul))."""
    if len(a) != len(b) or not len(a):
        return 0.0
    return float(sum(map(operator.mul, a, b)))


def invalidate_index_cache() -> None:
    """Clear in-memory vector index cache after embedding writes or deletions."""
    with _CACHE_LOCK:
        _INDEX_CACHE["key"] = None
        _INDEX_CACHE["vectors"] = {}


def embed_texts(
    cfg: dict[str, Any],
    texts: list[str],
    task_type: str = "RETRIEVAL_DOCUMENT",
    timeout: float = 25.0,
) -> tuple[list[array], int, str]:
    """Generate unit-normalized float32 embeddings via Gemini or OpenAI-compatible Embeddings API."""
    clean_texts = [str(t or "").strip() or "empty" for t in texts]
    if not clean_texts:
        return [], 0, ""

    ecfg = get_embedding_config(cfg)
    if not ecfg["enabled"]:
        raise RuntimeError("未配置可用的 AI API Key，无法生成语义向量")

    provider = ecfg["provider"]
    model = ecfg["model"]
    base_url = ecfg["base_url"]
    api_key = ecfg["api_key"]
    dim = int(ecfg["dim"])
    est_tokens = sum(max(1, len(t) // 2) for t in clean_texts)

    if provider == "gemini":
        if len(clean_texts) == 1:
            url = f"{base_url}/models/{model}:embedContent"
            payload: dict[str, Any] = {
                "model": f"models/{model}",
                "content": {"parts": [{"text": clean_texts[0]}]},
                "taskType": task_type,
                "outputDimensionality": dim,
            }
            resp = _post_with_retry(url, timeout=timeout, params={"key": api_key}, json_payload=payload)
            if resp.status_code != 200:
                raise RuntimeError(redact_secrets(f"Gemini Embed HTTP {resp.status_code} ({model}): {resp.text[:240]}"))
            body = resp.json()
            vals = (body.get("embedding") or {}).get("values") or []
            if not vals:
                raise RuntimeError("Gemini Embed 未返回有效向量")
            return [l2_normalize(vals)], est_tokens, model

        url = f"{base_url}/models/{model}:batchEmbedContents"
        payload = {
            "requests": [
                {
                    "model": f"models/{model}",
                    "content": {"parts": [{"text": t}]},
                    "taskType": task_type,
                    "outputDimensionality": dim,
                }
                for t in clean_texts
            ]
        }
        resp = _post_with_retry(url, timeout=timeout, params={"key": api_key}, json_payload=payload)
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"Gemini BatchEmbed HTTP {resp.status_code} ({model}): {resp.text[:240]}"))
        body = resp.json()
        raw_embs = body.get("embeddings") or []
        if len(raw_embs) != len(clean_texts):
            raise RuntimeError(f"Gemini BatchEmbed 返回数量不匹配 ({len(raw_embs)}/{len(clean_texts)})")
        vecs = [l2_normalize(e.get("values") or []) for e in raw_embs]
        return vecs, est_tokens, model

    # OpenAI-compatible /embeddings endpoint
    url = f"{base_url}/embeddings"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload = {
        "model": model,
        "input": clean_texts,
        "dimensions": dim,
    }
    resp = _post_with_retry(url, timeout=timeout, headers=headers, json_payload=payload)
    if resp.status_code == 400 and "dimensions" in resp.text:
        payload.pop("dimensions", None)
        resp = _post_with_retry(url, timeout=timeout, headers=headers, json_payload=payload)
    if resp.status_code != 200:
        raise RuntimeError(redact_secrets(f"Embeddings HTTP {resp.status_code} ({model}): {resp.text[:240]}"))
    body = resp.json()
    data_list = sorted(body.get("data") or [], key=lambda d: int(d.get("index", 0)))
    if len(data_list) != len(clean_texts):
        raise RuntimeError(f"Embeddings 返回数量不匹配 ({len(data_list)}/{len(clean_texts)})")
    usage_tokens = int((body.get("usage") or {}).get("total_tokens") or est_tokens)
    vecs = [l2_normalize(d.get("embedding") or []) for d in data_list]
    return vecs, usage_tokens, model


def _load_index_vectors(conn: sqlite3.Connection, model: str) -> dict[int, array]:
    """Load all cached asset vectors for `model` into memory, refreshing only when DB version changes."""
    meta = conn.execute(
        "SELECT COUNT(*) AS cnt, COALESCE(MAX(updated_at), '') AS max_upd FROM asset_embeddings WHERE model = ?",
        (model,),
    ).fetchone()
    cnt = int(meta["cnt"] or 0) if meta else 0
    max_upd = str(meta["max_upd"] or "") if meta else ""
    cache_key = (model, cnt, max_upd)

    with _CACHE_LOCK:
        if _INDEX_CACHE.get("key") == cache_key:
            return _INDEX_CACHE["vectors"]

    if cnt == 0:
        with _CACHE_LOCK:
            _INDEX_CACHE["key"] = cache_key
            _INDEX_CACHE["vectors"] = {}
        return {}

    rows = conn.execute(
        "SELECT asset_id, vector FROM asset_embeddings WHERE model = ?",
        (model,),
    ).fetchall()
    loaded: dict[int, array] = {}
    for r in rows:
        vec = unpack_vector(bytes(r["vector"]))
        if len(vec) > 0:
            loaded[int(r["asset_id"])] = vec

    with _CACHE_LOCK:
        _INDEX_CACHE["key"] = cache_key
        _INDEX_CACHE["vectors"] = loaded
    return loaded


def get_semantic_status(conn: sqlite3.Connection, cfg: dict[str, Any]) -> dict[str, Any]:
    """Return semantic embedding coverage statistics for the active embedding model."""
    ecfg = get_embedding_config(cfg)
    model = ecfg["model"]
    dim = int(ecfg["dim"])

    active_rows = conn.execute(
        """
        SELECT a.id, a.category_id, a.semantic_path, a.dir_level1, a.dir_level2,
               a.filename, a.media_type, a.summary, a.tags, a.voice_note,
               a.voice_keywords, a.user_notes, c.name AS category_name
        FROM media_assets a
        JOIN categories c ON c.id = a.category_id
        WHERE a.is_missing = 0 AND a.status != 'rejected'
        """
    ).fetchall()
    total_active = len(active_rows)

    existing_rows = conn.execute(
        "SELECT asset_id, model, dim, content_hash FROM asset_embeddings"
    ).fetchall()
    existing_map = {int(r["asset_id"]): r for r in existing_rows}

    indexed_count = 0
    stale_count = 0
    pending_count = 0
    for r in active_rows:
        aid = int(r["id"])
        ex = existing_map.get(aid)
        if ex is None:
            pending_count += 1
            continue
        text = build_asset_embed_text(dict(r))
        chash = compute_content_hash(text)
        if ex["model"] == model and int(ex["dim"]) == dim and ex["content_hash"] == chash:
            indexed_count += 1
        else:
            stale_count += 1

    coverage_pct = round((indexed_count / total_active) * 100.0, 1) if total_active > 0 else 0.0
    return {
        "enabled": ecfg["enabled"],
        "provider": ecfg["provider"],
        "model": model,
        "dim": dim,
        "total_active": total_active,
        "indexed_count": indexed_count,
        "stale_count": stale_count,
        "pending_count": pending_count,
        "coverage_pct": coverage_pct,
    }


def embed_single_asset_safe(conn: sqlite3.Connection, cfg: dict[str, Any], asset_id: int) -> bool:
    """Best-effort incremental embedding update for one asset; never raises."""
    try:
        ecfg = get_embedding_config(cfg)
        if not ecfg["enabled"]:
            return False
        row = conn.execute(
            """
            SELECT a.*, c.name AS category_name
            FROM media_assets a
            JOIN categories c ON c.id = a.category_id
            WHERE a.id = ?
            """,
            (asset_id,),
        ).fetchone()
        if not row or row["is_missing"] or row["status"] == "rejected":
            conn.execute("DELETE FROM asset_embeddings WHERE asset_id = ?", (asset_id,))
            conn.commit()
            invalidate_index_cache()
            return False

        text = build_asset_embed_text(dict(row))
        chash = compute_content_hash(text)
        ex = conn.execute(
            "SELECT model, dim, content_hash FROM asset_embeddings WHERE asset_id = ?",
            (asset_id,),
        ).fetchone()
        if ex and ex["model"] == ecfg["model"] and int(ex["dim"]) == int(ecfg["dim"]) and ex["content_hash"] == chash:
            return True

        vecs, tok_cnt, used_model = embed_texts(cfg, [text], task_type="RETRIEVAL_DOCUMENT", timeout=12.0)
        if not vecs:
            return False
        vec = vecs[0]
        now = utc_now_iso()
        conn.execute(
            """
            INSERT INTO asset_embeddings (asset_id, model, dim, content_hash, vector, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(asset_id) DO UPDATE SET
                model = excluded.model,
                dim = excluded.dim,
                content_hash = excluded.content_hash,
                vector = excluded.vector,
                updated_at = excluded.updated_at
            """,
            (asset_id, used_model, len(vec), chash, pack_vector(vec), now),
        )
        record_ai_usage(
            conn,
            purpose="embedding",
            provider=ecfg["provider"],
            model=used_model,
            prompt_tokens=tok_cnt,
            output_tokens=0,
            total_tokens=tok_cnt,
            estimated_cost_usd=estimate_cost_usd(used_model, tok_cnt, 0),
            asset_id=asset_id,
            status="ok",
        )
        conn.commit()
        invalidate_index_cache()
        return True
    except Exception:
        return False


def refresh_asset_embedding_async(asset_id: int) -> None:
    """Spawn a non-blocking daemon thread to refresh one asset's embedding after metadata edits."""
    aid = int(asset_id)

    def _worker() -> None:
        conn = None
        try:
            cfg = load_config()
            conn = get_connection(cfg)
            runtime_cfg = get_runtime_config(conn, cfg)
            embed_single_asset_safe(conn, runtime_cfg, aid)
        except Exception:
            pass
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    threading.Thread(target=_worker, daemon=True).start()


def rebuild_embeddings(
    conn: sqlite3.Connection,
    cfg: dict[str, Any],
    asset_ids: list[int] | None = None,
    force: bool = False,
    progress_cb: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    """Incrementally build or refresh asset_embeddings for active library items."""
    ecfg = get_embedding_config(cfg)
    if not ecfg["enabled"]:
        raise RuntimeError("未配置 AI API Key，无法构建语义检索索引")

    # Purge embeddings of rejected/missing assets first
    conn.execute(
        """
        DELETE FROM asset_embeddings
        WHERE asset_id IN (SELECT id FROM media_assets WHERE is_missing = 1 OR status = 'rejected')
        """
    )
    conn.commit()

    where = ["a.is_missing = 0", "a.status != 'rejected'"]
    params: list[Any] = []
    if asset_ids:
        ph = ",".join("?" for _ in asset_ids)
        where.append(f"a.id IN ({ph})")
        params.extend(int(aid) for aid in asset_ids)

    rows = conn.execute(
        f"""
        SELECT a.id, a.category_id, a.semantic_path, a.dir_level1, a.dir_level2,
               a.filename, a.media_type, a.summary, a.tags, a.voice_note,
               a.voice_keywords, a.user_notes, c.name AS category_name
        FROM media_assets a
        JOIN categories c ON c.id = a.category_id
        WHERE {' AND '.join(where)}
        ORDER BY a.id ASC
        """,
        params,
    ).fetchall()

    existing_rows = conn.execute(
        "SELECT asset_id, model, dim, content_hash FROM asset_embeddings"
    ).fetchall()
    existing_map = {int(r["asset_id"]): r for r in existing_rows}

    to_embed: list[tuple[int, str, str, str]] = []
    skipped = 0
    for r in rows:
        aid = int(r["id"])
        text = build_asset_embed_text(dict(r))
        chash = compute_content_hash(text)
        ex = existing_map.get(aid)
        if (
            not force
            and ex is not None
            and ex["model"] == ecfg["model"]
            and int(ex["dim"]) == int(ecfg["dim"])
            and ex["content_hash"] == chash
        ):
            skipped += 1
            continue
        to_embed.append((aid, str(r["filename"] or ""), text, chash))

    total = len(to_embed)
    if progress_cb:
        progress_cb({"type": "start", "total": total, "message": f"待生成语义向量 {total} 条（跳过已最新 {skipped} 条）"})

    processed = 0
    errors = 0
    for start_idx in range(0, total, EMBED_BATCH_SIZE):
        batch = to_embed[start_idx : start_idx + EMBED_BATCH_SIZE]
        texts = [item[2] for item in batch]
        if progress_cb:
            progress_cb(
                {
                    "type": "progress",
                    "total": total,
                    "file": batch[0][1],
                    "stage": "embedding",
                    "stage_label": f"正在编码语义向量 ({start_idx + 1}~{min(total, start_idx + len(batch))}/{total})",
                }
            )
        try:
            vecs, tok_cnt, used_model = embed_texts(cfg, texts, task_type="RETRIEVAL_DOCUMENT", timeout=35.0)
            now = utc_now_iso()
            for (aid, fname, _txt, chash), vec in zip(batch, vecs):
                conn.execute(
                    """
                    INSERT INTO asset_embeddings (asset_id, model, dim, content_hash, vector, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    ON CONFLICT(asset_id) DO UPDATE SET
                        model = excluded.model,
                        dim = excluded.dim,
                        content_hash = excluded.content_hash,
                        vector = excluded.vector,
                        updated_at = excluded.updated_at
                    """,
                    (aid, used_model, len(vec), chash, pack_vector(vec), now),
                )
                processed += 1
                if progress_cb:
                    progress_cb(
                        {
                            "type": "item",
                            "total": total,
                            "file": fname,
                            "stage": "done",
                            "stage_label": f"已写入向量 ({used_model})",
                        }
                    )
            record_ai_usage(
                conn,
                purpose="embedding",
                provider=ecfg["provider"],
                model=used_model,
                prompt_tokens=tok_cnt,
                output_tokens=0,
                total_tokens=tok_cnt,
                estimated_cost_usd=estimate_cost_usd(used_model, tok_cnt, 0),
                status="ok",
            )
            conn.commit()
        except Exception as exc:
            err_clean = redact_secrets(str(exc))[:240]
            record_ai_usage(
                conn,
                purpose="embedding",
                provider=ecfg["provider"],
                model=ecfg["model"],
                status="error",
                error_message=err_clean,
            )
            conn.commit()
            for _aid, fname, _txt, _chash in batch:
                errors += 1
                if progress_cb:
                    progress_cb(
                        {
                            "type": "item",
                            "total": total,
                            "file": fname,
                            "stage": "error",
                            "stage_label": err_clean,
                        }
                    )

    invalidate_index_cache()
    checkpoint_wal(conn, mode="PASSIVE")
    return {
        "total": total,
        "processed": processed,
        "skipped": skipped,
        "errors": errors,
        "model": ecfg["model"],
    }


def should_run_semantic_query(q: str) -> bool:
    """Return True for natural-language or multi-char queries; skip bare filenames/camera codes."""
    s = (q or "").strip()
    if not s:
        return False
    if _BARE_FILE_RE.match(s) or _BARE_CODE_RE.match(s):
        return False
    if len(s) == 1 and s.isascii():
        return False
    return True


def _get_query_vector(cfg: dict[str, Any], query: str) -> array | None:
    ecfg = get_embedding_config(cfg)
    if not ecfg["enabled"]:
        return None
    q_norm = (query or "").strip()
    cache_key = (ecfg["provider"], ecfg["model"], int(ecfg["dim"]), q_norm)
    now = time.monotonic()

    with _CACHE_LOCK:
        cached = _QUERY_VEC_CACHE.get(cache_key)
        if cached is not None:
            ts, vec = cached
            if (now - ts) <= QUERY_CACHE_TTL_SEC:
                _QUERY_VEC_CACHE.move_to_end(cache_key)
                return vec
            _QUERY_VEC_CACHE.pop(cache_key, None)

    vecs, _tok, _m = embed_texts(cfg, [q_norm], task_type="RETRIEVAL_QUERY", timeout=6.0)
    if not vecs:
        return None
    q_vec = vecs[0]

    with _CACHE_LOCK:
        _QUERY_VEC_CACHE[cache_key] = (now, q_vec)
        _QUERY_VEC_CACHE.move_to_end(cache_key)
        while len(_QUERY_VEC_CACHE) > QUERY_CACHE_MAX:
            _QUERY_VEC_CACHE.popitem(last=False)
    return q_vec


def semantic_rank_candidates(
    conn: sqlite3.Connection,
    cfg: dict[str, Any],
    query: str,
    allowed_ids: set[int] | None = None,
    min_score: float = DEFAULT_MIN_SEMANTIC_SCORE,
    top_k: int = 80,
) -> dict[int, float]:
    """
    Score indexed assets against `query` using cosine similarity in pure Python.
    Returns {asset_id: score} sorted descending, or {} if unindexed / offline / error.
    """
    if not should_run_semantic_query(query):
        return {}
    ecfg = get_embedding_config(cfg)
    if not ecfg["enabled"]:
        return {}

    try:
        index_vecs = _load_index_vectors(conn, ecfg["model"])
        if not index_vecs:
            return {}
        q_vec = _get_query_vector(cfg, query)
        if q_vec is None:
            return {}

        scored: list[tuple[float, int]] = []
        if allowed_ids is not None:
            for aid in allowed_ids:
                vec = index_vecs.get(aid)
                if vec is None:
                    continue
                sim = dot_product(q_vec, vec)
                if sim >= min_score:
                    scored.append((sim, aid))
        else:
            for aid, vec in index_vecs.items():
                sim = dot_product(q_vec, vec)
                if sim >= min_score:
                    scored.append((sim, aid))

        scored.sort(key=lambda item: (-item[0], -item[1]))
        if not scored:
            return {}
        top_score = scored[0][0]
        adaptive_floor = max(min_score, top_score - 0.06)
        return {aid: round(score, 4) for score, aid in scored[:top_k] if score >= adaptive_floor}
    except Exception:
        return {}
