from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

from edition_defaults import DEFAULT_AI_PROMPTS, get_default_config

PAOYING_HOME = Path.home() / ".paoying"
DEFAULT_PORT = 18960


def _build_paoying_default_config() -> dict[str, Any]:
    cfg = get_default_config()
    cfg["site"] = {
        "name": "泡影",
        "owner_name": "泡掌",
        "slogan": "如梦幻泡影 · AI 智能视频包装工作台",
        "default_theme": "dark",
        "show_brand_watermark": False,
        "branding_versions": {},
    }
    cfg["storage"]["data_dir"] = str(PAOYING_HOME / "data")
    cfg.setdefault("ai", {})["adaptive_model"] = True
    cfg["asr"]["model_size"] = "large-v3"
    cfg["kongying"] = {
        "auto_detect": True,
        "endpoint_url": "",
        "local_data_dir": str(Path.home() / ".cosmos-mediavault" / "data"),
    }
    cfg["agent_bridge"] = {
        "provider": "auto",
        "model": "",
        "agy_path": "",
        "opencode_path": "",
    }
    cfg["sticker_plugin"] = {
        "giphy_api_key": "",
        "image_model": "gemini-3.1-flash-lite-image",
    }
    return cfg


DEFAULT_CONFIG: dict[str, Any] = _build_paoying_default_config()


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override dictionary into a copy of base."""
    result = copy.deepcopy(base)
    for key, val in override.items():
        if isinstance(val, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], val)
        else:
            result[key] = copy.deepcopy(val)
    return result


def get_project_root() -> Path:
    """Return repository/project root (parent of app/)."""
    return Path(__file__).resolve().parent.parent


def find_config_path() -> Path:
    """Locate config file by priority: PAOYING_CONFIG_PATH -> ~/.paoying/config.json -> project config.json."""
    env_path = os.environ.get("PAOYING_CONFIG_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()

    home_cfg = PAOYING_HOME / "config.json"
    if home_cfg.exists():
        return home_cfg

    root = get_project_root()
    local_cfg = root / "config.json"
    if local_cfg.exists():
        return local_cfg

    return home_cfg


def _load_json_resilient(path: Path) -> dict[str, Any]:
    raw = path.read_text(encoding="utf-8", errors="replace").replace("\x00", "").strip()
    if not raw:
        return {}
    obj, _ = json.JSONDecoder().raw_decode(raw)
    return obj if isinstance(obj, dict) else {}


def load_config() -> dict[str, Any]:
    """Load configuration merged with defaults and environment overrides."""
    cfg_path = find_config_path()
    loaded: dict[str, Any] = {}
    if cfg_path.exists():
        try:
            loaded = _load_json_resilient(cfg_path)
        except Exception:
            loaded = {}
    else:
        ex = get_project_root() / "config.example.json"
        if ex.exists():
            try:
                loaded = _load_json_resilient(ex)
            except Exception:
                loaded = {}

    cfg = deep_merge(DEFAULT_CONFIG, loaded)
    cfg["_config_path"] = str(cfg_path)
    cfg["_config_base_dir"] = str(cfg_path.parent)

    env_data_dir = (
        os.environ.get("PAOYING_DATA_DIR", "").strip()
        or os.environ.get("VAULT_DATA_DIR", "").strip()
    )
    if env_data_dir:
        cfg["storage"]["data_dir"] = env_data_dir

    if not cfg["ai"]["gemini"].get("api_key"):
        env_key = (
            os.environ.get("PAOYING_GEMINI_API_KEY", "").strip()
            or os.environ.get("VAULT_GEMINI_API_KEY", "").strip()
            or os.environ.get("GEMINI_API_KEY", "").strip()
        )
        if env_key:
            cfg["ai"]["gemini"]["api_key"] = env_key
            cfg["ai"]["gemini"]["_from_env"] = True

    return cfg


def save_config_updates(updates: dict[str, Any]) -> bool:
    """Persist config overrides back to ~/.paoying/config.json (or PAOYING_CONFIG_PATH)."""
    cfg_path = find_config_path()
    try:
        cfg_path.parent.mkdir(parents=True, exist_ok=True)
        current: dict[str, Any] = {}
        if cfg_path.exists():
            current = _load_json_resilient(cfg_path)
        merged = deep_merge(current, updates)
        tmp_path = cfg_path.with_suffix(".tmp")
        tmp_path.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp_path.replace(cfg_path)
        return True
    except OSError:
        return False


def get_data_dir(cfg: dict[str, Any] | None = None) -> Path:
    """Resolve and ensure the Paoying runtime data directory and subdirectories exist."""
    if cfg is None:
        cfg = load_config()
    raw = str(cfg["storage"]["data_dir"])
    p = Path(raw).expanduser()
    if not p.is_absolute():
        base = Path(cfg.get("_config_base_dir") or get_project_root())
        p = (base / p).resolve()
    for sub in (
        "cache/thumbnails",
        "cache/proxies",
        "cache/whisper",
        "cache/scratch",
        "cache/renders",
        "cache/tmp",
        "media_imports",
        "branding",
    ):
        (p / sub).mkdir(parents=True, exist_ok=True)
    return p


def get_branding_dir(cfg: dict[str, Any] | None = None) -> Path:
    d = get_data_dir(cfg) / "branding"
    d.mkdir(parents=True, exist_ok=True)
    return d


def get_cache_dirs(cfg: dict[str, Any] | None = None) -> dict[str, Path]:
    data_dir = get_data_dir(cfg)
    cache_root = data_dir / "cache"
    return {
        "root": cache_root,
        "thumbnails": cache_root / "thumbnails",
        "proxies": cache_root / "proxies",
        "whisper": cache_root / "whisper",
        "scratch": cache_root / "scratch",
        "renders": cache_root / "renders",
        "tmp": cache_root / "tmp",
        "ai_chats": cache_root / "ai_chats",
        "subtitle_baselines": cache_root / "subtitle_baselines",
        "ai_drafts": cache_root / "ai_drafts",
        "online_previews": cache_root / "online_previews",
        "packaging_tmp": cache_root / "packaging_tmp",
    }


def get_db_path(cfg: dict[str, Any] | None = None) -> Path:
    return get_data_dir(cfg) / "vault.db"


def safe_join_under(root: Path, relative_path: str) -> Path:
    clean_rel = relative_path.lstrip("/").replace("\\", "/")
    root_real = os.path.realpath(str(root))
    target_real = os.path.realpath(os.path.join(root_real, clean_rel))
    if target_real != root_real and not target_real.startswith(root_real + os.sep):
        raise PermissionError(f"Path escapes allowed root: {relative_path}")
    return Path(target_real)


def get_mounts(cfg: dict[str, Any]) -> list[dict[str, str]]:
    mounts = cfg.get("paths", {}).get("mounts") or []
    result: list[dict[str, str]] = []
    for m in mounts:
        if isinstance(m, dict) and (m.get("mac_prefix") or m.get("nas_prefix")):
            result.append(
                {
                    "id": str(m.get("id") or "default").strip(),
                    "name": str(m.get("name") or m.get("id") or "默认卷").strip(),
                    "mac_prefix": str(m.get("mac_prefix") or "").rstrip("/"),
                    "nas_prefix": str(m.get("nas_prefix") or "").rstrip("/"),
                }
            )
    return result


def map_mac_to_mount(cfg: dict[str, Any], abs_path: str) -> tuple[str, str]:
    norm = os.path.realpath(abs_path)
    raw_norm = abs_path.rstrip("/")
    candidates: list[tuple[str, str]] = []
    for m in get_mounts(cfg):
        if m["mac_prefix"]:
            candidates.append((m["id"], m["mac_prefix"]))
        if m["nas_prefix"]:
            candidates.append((m["id"], m["nas_prefix"]))
    candidates.sort(key=lambda item: len(item[1]), reverse=True)
    for mount_id, prefix in candidates:
        pref_clean = prefix.rstrip("/")
        pref_real = os.path.realpath(pref_clean)
        for cand, base in ((norm, pref_real), (raw_norm, pref_clean)):
            if cand == base or cand.startswith(base + os.sep):
                rel = os.path.relpath(cand, base).replace("\\", "/")
                return mount_id, rel
    return "", norm.replace("\\", "/")


def translate_incoming_path_for_host(cfg: dict[str, Any], raw_path: str) -> str:
    return (raw_path or "").strip()


def is_running_in_docker(cfg: dict[str, Any]) -> bool:
    return False


def resolve_asset_host_path(cfg: dict[str, Any], asset_row: dict[str, Any]) -> Path | None:
    data_dir = get_data_dir(cfg)
    mount_id = str(asset_row.get("mount_id") or "").strip()
    rel_path = str(asset_row.get("relative_path") or "").strip()
    source_path = str(asset_row.get("source_path") or "").strip()

    if mount_id == "__uploads__" and rel_path:
        try:
            p = safe_join_under(data_dir / "uploads", rel_path)
            if p.exists():
                return p
        except PermissionError:
            pass

    if source_path and Path(source_path).exists():
        return Path(source_path)

    mounts_by_id = {m["id"]: m for m in get_mounts(cfg)}
    if mount_id and mount_id in mounts_by_id and rel_path:
        mac_pref = mounts_by_id[mount_id]["mac_prefix"]
        if mac_pref:
            try:
                p = safe_join_under(Path(mac_pref), rel_path)
                if p.exists():
                    return p
            except PermissionError:
                pass
    return None


def is_allowed_local_media_path(abs_path: str, cfg: dict[str, Any] | None = None) -> bool:
    import tempfile
    if not abs_path or "\x00" in abs_path:
        return False
    real = os.path.realpath(abs_path)
    blocked_prefixes = ("/System", "/Library", "/bin", "/sbin", "/usr", "/etc", "/private/etc", "/private/var/db", "/private/var/root")
    for bp in blocked_prefixes:
        if real == bp or real.startswith(bp + os.sep):
            return False

    allowed_roots = [
        "/Volumes",
        os.path.realpath(str(Path.home())),
        os.path.realpath(tempfile.gettempdir()),
        "/tmp",
        "/private/tmp",
    ]
    if cfg is not None:
        for m in get_mounts(cfg):
            if m["mac_prefix"]:
                allowed_roots.append(os.path.realpath(m["mac_prefix"]))
            if m["nas_prefix"]:
                allowed_roots.append(os.path.realpath(m["nas_prefix"]))

    return any(real == ar or real.startswith(ar + os.sep) for ar in allowed_roots)


def _probe_kongying_audio_vault_root() -> Path | None:
    """Detect user-configured global audio master vault from local Kongying/Cosmos config if mounted."""
    cfg_path = Path.home() / ".cosmos-mediavault" / "config.json"
    if not cfg_path.is_file():
        return None
    try:
        ky_cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        if not isinstance(ky_cfg, dict):
            return None
        ap = ky_cfg.get("audio_plugin") or {}
        local_root = str(ap.get("local_root") or "").strip()
        if local_root:
            p = Path(local_root).expanduser()
            if p.is_dir() and os.access(p, os.W_OK):
                return p.resolve()
        vault_rel = str(ap.get("vault_rel") or "素材/智能音频总库").strip().strip("/")
        mounts = (ky_cfg.get("paths") or {}).get("mounts") or []
        if isinstance(mounts, list):
            for m in mounts:
                if not isinstance(m, dict):
                    continue
                mp = str(m.get("mac_prefix") or "").strip()
                if not mp:
                    continue
                cand = Path(mp).expanduser() / vault_rel
                if cand.is_dir() and os.access(cand, os.W_OK):
                    return cand.resolve()
    except Exception:
        return None
    return None


def get_audio_vault_root(cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    if cfg is None:
        cfg = load_config()
    ap = cfg.get("audio_plugin") or {}
    env_root = os.environ.get("VAULT_AUDIO_ROOT", "").strip()
    custom_root = str(ap.get("local_root") or "").strip()

    chosen: Path | None = None
    source_tag = "local"
    for cand_raw, tag in ((env_root, "env"), (custom_root, "custom")):
        if cand_raw:
            cand = Path(cand_raw).expanduser()
            try:
                cand.mkdir(parents=True, exist_ok=True)
                chosen = cand.resolve()
                source_tag = tag
                break
            except OSError:
                continue

    if chosen is None:
        ky_root = _probe_kongying_audio_vault_root()
        if ky_root is not None:
            chosen = ky_root
            source_tag = "kongying"

    if chosen is None:
        chosen = (get_data_dir(cfg) / "audio_vault").resolve()
        chosen.mkdir(parents=True, exist_ok=True)

    writable = bool(chosen.exists() and chosen.is_dir() and os.access(chosen, os.W_OK))
    return {
        "path": chosen,
        "mount_id": "local_audio_vault",
        "rel_prefix": str(chosen),
        "root_label": chosen.name or "全局音频母库",
        "mac_prefix": str(chosen.parent),
        "default_scope": "all",
        "multi_channel_enabled": False,
        "writable": writable,
        "source": source_tag,
    }


def resolve_ffmpeg_bin(name: str = "ffmpeg") -> str:
    """Find ffmpeg/ffprobe binary robustly inside macOS GUI app environments."""
    import shutil
    found = shutil.which(name)
    if found:
        return found
    for cand in (
        f"/opt/homebrew/bin/{name}",
        f"/usr/local/bin/{name}",
        str(Path.home() / ".paoying" / "bin" / name),
        str(Path.home() / ".cosmos-mediavault" / "bin" / name),
    ):
        if Path(cand).is_file() and os.access(cand, os.X_OK):
            return cand
    return name
