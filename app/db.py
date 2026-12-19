from __future__ import annotations

import json
import re
import shutil
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import DEFAULT_CONFIG, deep_merge, get_data_dir, get_db_path, load_config, save_config_updates
from edition_defaults import DEFAULT_CATEGORIES

USD_TO_CNY = 7.25

DEFAULT_PATH_STOPWORDS: set[str] = {
    str(w).strip().lower()
    for w in (DEFAULT_CONFIG.get("scanner", {}).get("path_stopwords") or [])
    if str(w).strip()
}


def redact_secrets_text(text: str) -> str:
    """Strip sensitive API keys / Bearer tokens from error strings before storing in SQLite."""
    out = re.sub(r"([?&]key=)[^&\s\"']+", r"\1REDACTED", str(text or ""))
    out = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1REDACTED", out)
    return out


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def get_connection(cfg: dict[str, Any] | None = None, db_path: Path | None = None) -> sqlite3.Connection:
    """Open SQLite connection with WAL mode and concurrency pragmas."""
    if cfg is None:
        cfg = load_config()
    target = db_path or get_db_path(cfg)
    target.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(target), timeout=15.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row

    journal_mode = str(cfg.get("storage", {}).get("sqlite_journal_mode", "WAL")).upper()
    if journal_mode not in ("WAL", "DELETE", "TRUNCATE"):
        journal_mode = "WAL"

    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 15000;")
    conn.execute(f"PRAGMA journal_mode = {journal_mode};")
    conn.execute("PRAGMA synchronous = NORMAL;")
    return conn


def checkpoint_wal(conn: sqlite3.Connection, mode: str = "TRUNCATE") -> None:
    """Flush WAL log safely for NAS/Docker bind-mount consistency."""
    m = mode.upper() if str(mode or "").upper() in {"PASSIVE", "FULL", "RESTART", "TRUNCATE"} else "TRUNCATE"
    try:
        conn.execute(f"PRAGMA wal_checkpoint({m});")
    except sqlite3.DatabaseError:
        pass


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, col_def: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {col_def};")


def init_db(cfg: dict[str, Any] | None = None, db_path: Path | None = None) -> sqlite3.Connection:
    """Create database schema, FTS5 index, run safe migrations, and seed default categories."""
    if cfg is None:
        cfg = load_config()
    conn = get_connection(cfg, db_path)

    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS categories (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            slug TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            description TEXT NOT NULL DEFAULT '',
            folder_match TEXT NOT NULL DEFAULT '',
            scan_videos INTEGER NOT NULL DEFAULT 1,
            scan_images INTEGER NOT NULL DEFAULT 0,
            scan_mode TEXT NOT NULL DEFAULT 'deep',
            thumb_mode TEXT NOT NULL DEFAULT 'single',
            thumb_count INTEGER NOT NULL DEFAULT 1,
            enable_proxy INTEGER NOT NULL DEFAULT 1,
            enable_ai INTEGER NOT NULL DEFAULT 1,
            ai_prompt_hint TEXT NOT NULL DEFAULT '',
            enable_quality_check INTEGER NOT NULL DEFAULT 0,
            sort_order INTEGER NOT NULL DEFAULT 100,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS media_assets (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            asset_uid TEXT UNIQUE NOT NULL,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE RESTRICT,
            mount_id TEXT NOT NULL DEFAULT '',
            source_path TEXT NOT NULL DEFAULT '',
            relative_path TEXT NOT NULL,
            subfolder TEXT NOT NULL DEFAULT '',
            filename TEXT NOT NULL,
            ext TEXT NOT NULL,
            media_type TEXT NOT NULL DEFAULT 'video',
            file_size INTEGER NOT NULL DEFAULT 0,
            mtime REAL NOT NULL DEFAULT 0,
            duration REAL NOT NULL DEFAULT 0,
            width INTEGER NOT NULL DEFAULT 0,
            height INTEGER NOT NULL DEFAULT 0,
            fps REAL NOT NULL DEFAULT 0,
            codec TEXT NOT NULL DEFAULT '',
            has_audio INTEGER NOT NULL DEFAULT 0,
            captured_at TEXT NOT NULL DEFAULT '',
            thumb_paths TEXT NOT NULL DEFAULT '[]',
            contact_sheet_path TEXT NOT NULL DEFAULT '',
            proxy_path TEXT NOT NULL DEFAULT '',
            last_accessed_at TEXT NOT NULL DEFAULT '',
            sharpness_score REAL,
            motion_score REAL,
            brightness_score REAL,
            quality_issues TEXT NOT NULL DEFAULT '[]',
            status TEXT NOT NULL DEFAULT 'approved',
            is_broll INTEGER NOT NULL DEFAULT 1,
            summary TEXT NOT NULL DEFAULT '',
            tags TEXT NOT NULL DEFAULT '[]',
            ai_confidence REAL,
            ai_status TEXT NOT NULL DEFAULT 'pending',
            ai_provider TEXT NOT NULL DEFAULT '',
            ai_model TEXT NOT NULL DEFAULT '',
            ai_error TEXT NOT NULL DEFAULT '',
            is_favorite INTEGER NOT NULL DEFAULT 0,
            rating INTEGER NOT NULL DEFAULT 0,
            user_notes TEXT NOT NULL DEFAULT '',
            voice_note TEXT NOT NULL DEFAULT '',
            voice_tail TEXT NOT NULL DEFAULT '',
            voice_verdict TEXT NOT NULL DEFAULT '',
            voice_keywords TEXT NOT NULL DEFAULT '[]',
            dir_level1 TEXT NOT NULL DEFAULT '',
            dir_level2 TEXT NOT NULL DEFAULT '',
            needs_processing INTEGER NOT NULL DEFAULT 0,
            is_missing INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_assets_cat_status ON media_assets(category_id, status, is_missing);
        CREATE INDEX IF NOT EXISTS idx_assets_broll ON media_assets(is_broll, status);
        CREATE INDEX IF NOT EXISTS idx_assets_subfolder ON media_assets(category_id, subfolder);
        CREATE INDEX IF NOT EXISTS idx_assets_ai_status ON media_assets(ai_status);

        CREATE TABLE IF NOT EXISTS client_helpers (
            helper_id TEXT PRIMARY KEY,
            hostname TEXT NOT NULL DEFAULT '',
            os_name TEXT NOT NULL DEFAULT '',
            arch TEXT NOT NULL DEFAULT '',
            env_json TEXT NOT NULL DEFAULT '{}',
            last_seen TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS album_grids (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
            subfolder TEXT NOT NULL,
            grid_index INTEGER NOT NULL,
            grid_image_path TEXT NOT NULL,
            asset_ids TEXT NOT NULL DEFAULT '[]',
            item_count INTEGER NOT NULL DEFAULT 0,
            updated_at TEXT NOT NULL,
            UNIQUE(category_id, subfolder, grid_index)
        );

        CREATE TABLE IF NOT EXISTS app_settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS batch_jobs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            job_name TEXT UNIQUE NOT NULL,
            model TEXT NOT NULL,
            state TEXT NOT NULL,
            asset_uids TEXT NOT NULL DEFAULT '[]',
            total_count INTEGER NOT NULL DEFAULT 0,
            completed_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS ai_usage_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            purpose TEXT NOT NULL,
            provider TEXT NOT NULL DEFAULT '',
            model TEXT NOT NULL DEFAULT '',
            asset_id INTEGER,
            prompt_tokens INTEGER NOT NULL DEFAULT 0,
            output_tokens INTEGER NOT NULL DEFAULT 0,
            total_tokens INTEGER NOT NULL DEFAULT 0,
            estimated_cost_usd REAL NOT NULL DEFAULT 0.0,
            status TEXT NOT NULL DEFAULT 'ok',
            error_message TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL
        );

        CREATE VIRTUAL TABLE IF NOT EXISTS media_fts USING fts5(
            asset_id UNINDEXED,
            filename,
            subfolder,
            summary,
            tags,
            user_notes,
            tokenize='trigram'
        );

        CREATE TABLE IF NOT EXISTS asset_embeddings (
            asset_id INTEGER PRIMARY KEY REFERENCES media_assets(id) ON DELETE CASCADE,
            model TEXT NOT NULL,
            dim INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            vector BLOB NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_asset_embeddings_model ON asset_embeddings(model);
        """
    )

    _ensure_column(conn, "media_assets", "mount_id", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "source_path", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "last_accessed_at", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "voice_note", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "voice_tail", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "voice_verdict", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "voice_keywords", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "media_assets", "dir_level1", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "dir_level2", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "semantic_path", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "needs_processing", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "media_assets", "manually_approved", "INTEGER NOT NULL DEFAULT 0")
    _ensure_column(conn, "media_assets", "marks", "TEXT NOT NULL DEFAULT '[]'")
    _ensure_column(conn, "media_assets", "start_tc", "TEXT NOT NULL DEFAULT ''")
    _ensure_column(conn, "media_assets", "start_tc_rate", "TEXT NOT NULL DEFAULT ''")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_dirs ON media_assets(dir_level1, dir_level2);")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_assets_relay ON media_assets(needs_processing);")

    seed_default_categories(conn)
    migrate_existing_assets_v4(conn, cfg)
    migrate_manual_approvals_v6(conn)
    migrate_v7_remove_grid9_and_unify_categories(conn, cfg)
    migrate_v8_topdown_semantic_paths(conn, cfg)
    conn.commit()
    return conn


def seed_default_categories(conn: sqlite3.Connection) -> None:
    """Seed default Category Profiles ONLY on a fresh empty database; never recreate user-deleted categories."""
    if get_setting(conn, "default_categories_seeded", False):
        return
    cnt = int(conn.execute("SELECT COUNT(*) FROM categories").fetchone()[0] or 0)
    if cnt > 0:
        set_setting(conn, "default_categories_seeded", True)
        return

    now = utc_now_iso()
    for cat in DEFAULT_CATEGORIES:
        conn.execute(
            """
            INSERT INTO categories (
                slug, name, description, folder_match,
                scan_videos, scan_images, scan_mode, thumb_mode, thumb_count,
                enable_proxy, enable_ai, ai_prompt_hint, enable_quality_check,
                sort_order, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cat["slug"],
                cat["name"],
                cat["description"],
                cat["folder_match"],
                cat["scan_videos"],
                cat["scan_images"],
                cat["scan_mode"],
                cat["thumb_mode"],
                cat["thumb_count"],
                cat["enable_proxy"],
                cat["enable_ai"],
                cat["ai_prompt_hint"],
                cat["enable_quality_check"],
                cat["sort_order"],
                now,
                now,
            ),
        )
    set_setting(conn, "default_categories_seeded", True)


def list_categories(conn: sqlite3.Connection, with_counts: bool = False) -> list[dict[str, Any]]:
    """Return all category profiles ordered by sort_order, id."""
    if with_counts:
        rows = conn.execute(
            """
            SELECT c.*,
                COALESCE(SUM(CASE WHEN a.is_missing = 0 AND a.status != 'rejected' THEN 1 ELSE 0 END), 0) AS active_count,
                COALESCE(SUM(CASE WHEN a.is_missing = 0 AND a.status = 'approved' AND a.needs_processing = 0 THEN 1 ELSE 0 END), 0) AS approved_count,
                COALESCE(SUM(CASE WHEN a.is_missing = 0 AND a.status = 'pending_review' AND a.needs_processing = 0 THEN 1 ELSE 0 END), 0) AS pending_count,
                COALESCE(SUM(CASE WHEN a.is_missing = 0 AND a.needs_processing = 1 AND a.status != 'rejected' THEN 1 ELSE 0 END), 0) AS relay_count,
                COALESCE(SUM(CASE WHEN a.is_missing = 0 AND a.status = 'rejected' THEN 1 ELSE 0 END), 0) AS rejected_count
            FROM categories c
            LEFT JOIN media_assets a ON a.category_id = c.id
            GROUP BY c.id
            ORDER BY c.sort_order ASC, c.id ASC
            """
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM categories ORDER BY sort_order ASC, id ASC"
        ).fetchall()
    return [dict(r) for r in rows]


def _is_generic_dir_segment(seg: str, stopwords: set[str]) -> bool:
    s = seg.strip()
    if not s:
        return True
    low = s.lower()
    if low in stopwords:
        return True
    # Single ASCII char like 'v', 'a', 'b' or single digit
    if len(s) == 1 and s.isascii():
        return True
    # Common camera reel / year / date-only folder noise like DCIM, 100MSDCF, 2025, 20261125
    if re.fullmatch(r"\d{3,4}[a-z]{3,6}", low):
        return True
    if re.fullmatch(r"(?:19|20)\d{2}", low):
        return True
    if re.fullmatch(r"\d{6,8}", low):
        return True
    return False


def _has_cjk(seg: str) -> bool:
    return bool(re.search(r"[\u3400-\u9fff]", seg or ""))


def _is_engineering_slug(seg: str) -> bool:
    """Detect ASCII code-project slug dirs (e.g. demo-motion-remotion, hyperframes-shot)."""
    s = (seg or "").strip()
    if not s or not s.isascii():
        return False
    low = s.lower()
    if re.fullmatch(r"[a-z0-9]+(?:[-_][a-z0-9]+)+", low):
        return True
    if low.endswith(("remotion", "hyperframes")):
        return True
    return False


def extract_semantic_path(
    rel_path: str,
    source_abs: str,
    subfolder: str,
    cat_name: str,
    cfg: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """
    Top-down semantic path extraction:
    1) Strip upper organizational stopwords & years from the top to locate the first meaningful
       episode/project/album directory (dir_level1).
    2) Below dir_level1, pick the nearest single meaningful subdirectory (preferring Chinese names
       and skipping stopwords & ASCII engineering slugs like remotion project folders) as dir_level2.
    3) Never force the immediate parent folder when it was already filtered out as a stopword.
    """
    cfg_words = ((cfg or {}).get("scanner") or {}).get("path_stopwords") or []
    stopwords = DEFAULT_PATH_STOPWORDS | {str(w).strip().lower() for w in cfg_words if str(w).strip()}

    raw = (rel_path or source_abs or "").replace("\\", "/").strip("/")
    parts = [p for p in raw.split("/") if p]
    dir_parts = parts[:-1] if len(parts) >= 2 else []

    # Strip /Volumes/<vol>, /media/<vol>, /Users/<user>, /tmp/... if an unmapped abs path was passed
    if len(dir_parts) >= 2 and dir_parts[0] in ("Volumes", "media", "mnt", "Users", "tmp", "private"):
        dir_parts = dir_parts[2:]
    elif len(dir_parts) == 1 and dir_parts[0] in ("Volumes", "media", "mnt", "Users", "tmp", "private"):
        dir_parts = []

    meaningful = [
        seg for seg in dir_parts
        if not _is_generic_dir_segment(seg, stopwords) and not _is_engineering_slug(seg)
    ]

    sf = (subfolder or "").strip()
    sf_usable = sf if (sf and not _is_generic_dir_segment(sf, stopwords) and not _is_engineering_slug(sf)) else ""

    if meaningful:
        dir_level1 = meaningful[0]
        sub_candidates = meaningful[1:]
        if sub_candidates:
            cjk_subs = [s for s in sub_candidates if _has_cjk(s)]
            dir_level2 = cjk_subs[-1] if cjk_subs else sub_candidates[-1]
        else:
            dir_level2 = sf_usable if (sf_usable and sf_usable != dir_level1) else "默认目录"
    else:
        non_stop = [seg for seg in dir_parts if not _is_generic_dir_segment(seg, stopwords)]
        if non_stop:
            dir_level1 = non_stop[0]
            dir_level2 = non_stop[-1] if len(non_stop) >= 2 else (sf_usable if (sf_usable and sf_usable != dir_level1) else "默认目录")
        else:
            dir_level1 = cat_name
            dir_level2 = sf_usable if (sf_usable and sf_usable != dir_level1) else "默认目录"

    semantic_path = f"{dir_level1} / {dir_level2}" if dir_level2 and dir_level2 != "默认目录" else dir_level1
    return dir_level1, dir_level2, semantic_path


def sync_asset_fts(conn: sqlite3.Connection, asset_id: int) -> None:
    """Refresh FTS5 row for a single asset across filename, paths, transcript, AI summary, and tags."""
    row = conn.execute(
        """
        SELECT id, filename, source_path, relative_path, subfolder, dir_level1, dir_level2, semantic_path,
               summary, voice_note, voice_tail, voice_keywords, tags, user_notes
        FROM media_assets WHERE id = ?
        """,
        (asset_id,),
    ).fetchone()
    conn.execute("DELETE FROM media_fts WHERE asset_id = ?", (asset_id,))
    if not row:
        return
    try:
        tags_list = json.loads(row["tags"] or "[]")
        tags_text = " ".join(str(t) for t in tags_list)
    except json.JSONDecodeError:
        tags_text = str(row["tags"] or "")
    try:
        vk_list = json.loads(row["voice_keywords"] or "[]")
        vk_text = " ".join(str(t) for t in vk_list)
    except json.JSONDecodeError:
        vk_text = ""

    combined_path = " ".join(
        x for x in (
            row["semantic_path"] or "",
            row["dir_level1"] or "",
            row["dir_level2"] or "",
            row["subfolder"] or "",
            row["relative_path"] or "",
            row["source_path"] or "",
        )
        if x
    ).strip()
    combined_summary = " ".join(
        x for x in (row["summary"] or "", row["voice_note"] or "", row["voice_tail"] or "") if x
    ).strip()
    combined_tags = " ".join(x for x in (tags_text, vk_text) if x).strip()

    conn.execute(
        "INSERT INTO media_fts (asset_id, filename, subfolder, summary, tags, user_notes) VALUES (?, ?, ?, ?, ?, ?)",
        (
            row["id"],
            row["filename"] or "",
            combined_path,
            combined_summary,
            combined_tags,
            row["user_notes"] or "",
        ),
    )


def record_ai_usage(
    conn: sqlite3.Connection,
    purpose: str,
    provider: str,
    model: str,
    prompt_tokens: int = 0,
    output_tokens: int = 0,
    total_tokens: int = 0,
    estimated_cost_usd: float = 0.0,
    asset_id: int | None = None,
    status: str = "ok",
    error_message: str = "",
) -> None:
    """Append AI call record (bounded to latest 200 rows) and update cumulative token/cost totals."""
    pt = max(0, int(prompt_tokens or 0))
    ot = max(0, int(output_tokens or 0))
    tt = max(0, int(total_tokens or (pt + ot)))
    cost = max(0.0, float(estimated_cost_usd or 0.0))
    now = utc_now_iso()

    conn.execute(
        """
        INSERT INTO ai_usage_logs (
            purpose, provider, model, asset_id, prompt_tokens, output_tokens, total_tokens,
            estimated_cost_usd, status, error_message, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (purpose, provider, model, asset_id, pt, ot, tt, cost, status, redact_secrets_text(error_message)[:300], now),
    )

    # Keep ai_usage_logs bounded to latest 200 rows so DB never bloats
    conn.execute(
        "DELETE FROM ai_usage_logs WHERE id NOT IN (SELECT id FROM ai_usage_logs ORDER BY id DESC LIMIT 200)"
    )

    totals = get_setting(conn, "ai_usage_totals", {})
    if not isinstance(totals, dict):
        totals = {}
    totals["prompt_tokens"] = int(totals.get("prompt_tokens", 0)) + pt
    totals["output_tokens"] = int(totals.get("output_tokens", 0)) + ot
    totals["total_tokens"] = int(totals.get("total_tokens", 0)) + tt
    totals["estimated_cost_usd"] = round(float(totals.get("estimated_cost_usd", 0.0)) + cost, 6)
    totals["calls"] = int(totals.get("calls", 0)) + 1
    if purpose == "vision":
        totals["vision_calls"] = int(totals.get("vision_calls", 0)) + 1
    elif purpose == "chat":
        totals["chat_calls"] = int(totals.get("chat_calls", 0)) + 1
    elif purpose == "embedding":
        totals["embedding_calls"] = int(totals.get("embedding_calls", 0)) + 1
    totals["last_model"] = model
    totals["updated_at"] = now
    set_setting(conn, "ai_usage_totals", totals)


def reset_ai_usage(conn: sqlite3.Connection) -> None:
    """Clear AI usage log rows and cumulative token/cost totals without touching media assets."""
    conn.execute("DELETE FROM ai_usage_logs")
    conn.execute("DELETE FROM app_settings WHERE key = 'ai_usage_totals'")
    conn.commit()


def get_ai_usage_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    """Return cumulative AI token & USD cost estimates plus recent bounded call logs."""
    totals = get_setting(conn, "ai_usage_totals", {})
    if not isinstance(totals, dict):
        totals = {}
    cost_usd = float(totals.get("estimated_cost_usd", 0.0) or 0.0)
    rows = conn.execute(
        "SELECT id, purpose, provider, model, asset_id, prompt_tokens, output_tokens, total_tokens, estimated_cost_usd, status, error_message, created_at "
        "FROM ai_usage_logs ORDER BY id DESC LIMIT 20"
    ).fetchall()
    return {
        "prompt_tokens": int(totals.get("prompt_tokens", 0)),
        "output_tokens": int(totals.get("output_tokens", 0)),
        "total_tokens": int(totals.get("total_tokens", 0)),
        "estimated_cost_usd": round(cost_usd, 6),
        "calls": int(totals.get("calls", 0)),
        "vision_calls": int(totals.get("vision_calls", 0)),
        "chat_calls": int(totals.get("chat_calls", 0)),
        "embedding_calls": int(totals.get("embedding_calls", 0)),
        "last_model": str(totals.get("last_model", "")),
        "recent_logs": [dict(r) for r in rows],
    }


def migrate_existing_assets_v4(conn: sqlite3.Connection, cfg: dict[str, Any]) -> None:
    """Non-destructive in-place v4 migration: semantic paths, secret redaction, FTS rebuild, retired Gemini migration."""
    done_flag = get_setting(conn, "migration_v4_done", False)
    runtime_cfg = get_runtime_config(conn, cfg)

    # 1. Auto-migrate retired Gemini 2.5 Flash models to gemini-3.5-flash-lite
    retired_models = {"gemini-2.5-flash", "gemini-2.5-flash-lite"}
    cur_gem_model = str(runtime_cfg.get("ai", {}).get("gemini", {}).get("model") or "")
    if cur_gem_model in retired_models:
        overrides = get_setting(conn, "runtime_overrides", {})
        if not isinstance(overrides, dict):
            overrides = {}
        patched = deep_merge(overrides, {"ai": {"gemini": {"model": "gemini-3.5-flash-lite"}}})
        set_setting(conn, "runtime_overrides", patched)
        save_config_updates({"ai": {"gemini": {"model": "gemini-3.5-flash-lite"}}})
        set_setting(
            conn,
            "ai_model_notice",
            {
                "from_model": cur_gem_model,
                "to_model": "gemini-3.5-flash-lite",
                "reason": f"原默认模型 {cur_gem_model} 已被 Google 下线 (404)，系统已自动切换至性价比更高的可用模型 gemini-3.5-flash-lite。",
                "created_at": utc_now_iso(),
            },
        )

    if done_flag:
        return

    # 2. Redact any leaked API key query strings from historical ai_error rows
    err_rows = conn.execute("SELECT id, ai_error FROM media_assets WHERE ai_error != ''").fetchall()
    for er in err_rows:
        cleaned = redact_secrets_text(er["ai_error"])
        if cleaned != er["ai_error"]:
            conn.execute("UPDATE media_assets SET ai_error = ? WHERE id = ?", (cleaned, er["id"]))

    # 3. Backfill semantic dir_level1 / dir_level2 / semantic_path & rebuild FTS5 for all existing assets
    cats = {int(r["id"]): r["name"] for r in conn.execute("SELECT id, name FROM categories").fetchall()}
    rows = conn.execute(
        "SELECT id, category_id, relative_path, source_path, subfolder FROM media_assets"
    ).fetchall()
    for r in rows:
        cat_name = cats.get(int(r["category_id"]), "默认分类")
        dl1, dl2, spath = extract_semantic_path(
            rel_path=r["relative_path"] or "",
            source_abs=r["source_path"] or "",
            subfolder=r["subfolder"] or "",
            cat_name=cat_name,
            cfg=runtime_cfg,
        )
        conn.execute(
            "UPDATE media_assets SET dir_level1 = ?, dir_level2 = ?, semantic_path = ? WHERE id = ?",
            (dl1, dl2, spath, r["id"]),
        )
        sync_asset_fts(conn, int(r["id"]))

    conn.commit()
    set_setting(conn, "migration_v4_done", True)


def migrate_manual_approvals_v6(conn: sqlite3.Connection) -> None:
    """Idempotently clear lingering negative screening flags on previously approved assets."""
    if get_setting(conn, "migration_v6_manual_approval_done", False):
        return
    conn.execute(
        """
        UPDATE media_assets
        SET manually_approved = 1,
            quality_issues = '[]',
            voice_verdict = CASE WHEN voice_verdict = 'negative' THEN 'neutral' ELSE voice_verdict END
        WHERE status = 'approved'
          AND (
            voice_verdict = 'negative'
            OR (quality_issues IS NOT NULL AND quality_issues != '' AND quality_issues != '[]')
          )
        """
    )
    conn.commit()
    set_setting(conn, "migration_v6_manual_approval_done", True)


def migrate_v7_remove_grid9_and_unify_categories(conn: sqlite3.Connection, cfg: dict[str, Any]) -> None:
    """Retire 3x3 photo wall, clean cache/grids, and unify 日常生活 & 实拍 B-roll rules."""
    if get_setting(conn, "migration_v7_unify_done", False):
        return
    now = utc_now_iso()
    conn.execute(
        "UPDATE categories SET name = '实拍 B-roll', updated_at = ? WHERE slug = 'high_freq_broll' AND name = '高频实拍 B-roll'",
        (now,),
    )
    conn.execute(
        """
        UPDATE categories
        SET name = '日常与旅拍',
            description = '展示头/中/尾 3 帧缩略图，默认生成 720p 代理、AI 描述标签与画质初筛。',
            scan_mode = 'deep',
            thumb_mode = 'triple',
            thumb_count = 3,
            enable_proxy = 1,
            enable_ai = 1,
            enable_quality_check = 1,
            ai_prompt_hint = CASE
                WHEN TRIM(ai_prompt_hint) = '' THEN '这是日常生活与旅行实拍视频素材的接触表，请客观提炼场景地点特征、人物动作、氛围与适用剪辑标签，is_broll 默认设为 true。'
                ELSE ai_prompt_hint
            END,
            updated_at = ?
        WHERE slug = 'daily_life' AND name IN ('低频日常', '日常生活')
        """,
        (now,),
    )
    conn.execute(
        "UPDATE categories SET thumb_mode = 'triple', thumb_count = 3, scan_mode = 'deep', updated_at = ? WHERE thumb_mode = 'grid9'",
        (now,),
    )
    conn.execute("DELETE FROM album_grids")
    conn.commit()
    try:
        grids_dir = get_data_dir(cfg) / "cache" / "grids"
        if grids_dir.exists():
            shutil.rmtree(grids_dir, ignore_errors=True)
    except Exception:
        pass
    set_setting(conn, "migration_v7_unify_done", True)


def migrate_v8_topdown_semantic_paths(conn: sqlite3.Connection, cfg: dict[str, Any]) -> None:
    """Merge new default stopwords into runtime overrides and recompute all semantic paths top-down."""
    if get_setting(conn, "migration_v8_semantic_paths_done", False):
        return

    overrides = get_setting(conn, "runtime_overrides", {})
    if not isinstance(overrides, dict):
        overrides = {}
    default_words = [
        str(w).strip()
        for w in (DEFAULT_CONFIG.get("scanner", {}).get("path_stopwords") or [])
        if str(w).strip()
    ]
    scanner_ov = overrides.get("scanner")
    if isinstance(scanner_ov, dict) and isinstance(scanner_ov.get("path_stopwords"), list):
        existing_words = [str(w).strip() for w in scanner_ov["path_stopwords"] if str(w).strip()]
        seen_low: set[str] = set()
        merged_words: list[str] = []
        for w in [*existing_words, *default_words]:
            lw = w.lower()
            if lw not in seen_low:
                seen_low.add(lw)
                merged_words.append(w)
        scanner_ov["path_stopwords"] = merged_words
        set_setting(conn, "runtime_overrides", overrides)
        save_config_updates({"scanner": {"path_stopwords": merged_words}})

    runtime_cfg = get_runtime_config(conn, cfg)
    cats = {int(r["id"]): r["name"] for r in conn.execute("SELECT id, name FROM categories").fetchall()}
    rows = conn.execute(
        "SELECT id, category_id, relative_path, source_path, subfolder FROM media_assets"
    ).fetchall()
    for r in rows:
        cat_name = cats.get(int(r["category_id"]), "默认分类")
        dl1, dl2, spath = extract_semantic_path(
            rel_path=r["relative_path"] or "",
            source_abs=r["source_path"] or "",
            subfolder=r["subfolder"] or "",
            cat_name=cat_name,
            cfg=runtime_cfg,
        )
        conn.execute(
            "UPDATE media_assets SET dir_level1 = ?, dir_level2 = ?, semantic_path = ? WHERE id = ?",
            (dl1, dl2, spath, r["id"]),
        )
        sync_asset_fts(conn, int(r["id"]))

    conn.commit()
    set_setting(conn, "migration_v8_semantic_paths_done", True)
    checkpoint_wal(conn, mode="TRUNCATE")


def decode_asset_row(row: sqlite3.Row | dict[str, Any]) -> dict[str, Any]:
    """Convert raw SQLite row into clean JSON-serializable asset dictionary."""
    d = dict(row)
    for json_field in ("thumb_paths", "quality_issues", "tags", "voice_keywords", "marks"):
        raw = d.get(json_field)
        if isinstance(raw, str):
            try:
                d[json_field] = json.loads(raw)
            except json.JSONDecodeError:
                d[json_field] = []
        elif raw is None:
            d[json_field] = []
    d["is_broll"] = bool(d.get("is_broll", 1))
    d["has_audio"] = bool(d.get("has_audio", 0))
    d["is_favorite"] = bool(d.get("is_favorite", 0))
    d["is_missing"] = bool(d.get("is_missing", 0))
    d["needs_processing"] = bool(d.get("needs_processing", 0))
    d["manually_approved"] = bool(d.get("manually_approved", 0))
    return d


def get_setting(conn: sqlite3.Connection, key: str, default: Any = None) -> Any:
    """Read JSON setting from app_settings."""
    row = conn.execute("SELECT value FROM app_settings WHERE key = ?", (key,)).fetchone()
    if not row:
        return default
    try:
        return json.loads(row["value"])
    except json.JSONDecodeError:
        return row["value"]


def set_setting(conn: sqlite3.Connection, key: str, value: Any) -> None:
    """Upsert JSON setting into app_settings."""
    now = utc_now_iso()
    conn.execute(
        """
        INSERT INTO app_settings (key, value, updated_at)
        VALUES (?, ?, ?)
        ON CONFLICT(key) DO UPDATE SET value = excluded.value, updated_at = excluded.updated_at
        """,
        (key, json.dumps(value, ensure_ascii=False), now),
    )
    conn.commit()


def get_runtime_config(conn: sqlite3.Connection, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Merge base config.json with live overrides stored in app_settings."""
    base = cfg or load_config()
    overrides = get_setting(conn, "runtime_overrides", {})
    if isinstance(overrides, dict) and overrides:
        merged = deep_merge(base, overrides)
        if not merged.get("ai", {}).get("gemini", {}).get("api_key"):
            env_key = base.get("ai", {}).get("gemini", {}).get("api_key", "")
            if env_key:
                merged["ai"]["gemini"]["api_key"] = env_key
                merged["ai"]["gemini"]["_from_env"] = True
        return merged
    return base
