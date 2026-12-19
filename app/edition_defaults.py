from __future__ import annotations

import copy
from typing import Any

APP_EDITION = "opensource"
APP_NAME = "空影"
APP_EN_NAME = "koshow"
APP_SUBTITLE = "个人IP历史素材管理平台"
APP_FULL_TITLE = "空影 · 个人IP历史素材管理平台"
GITHUB_REPO = "lubuxian/cosmos-mediavault"
GITHUB_WEB_URL = "https://github.com/lubuxian"
LOCAL_HOME_DIRNAME = ".cosmos-mediavault"
URL_SCHEME = "cosmosvault"
FCP_TMP_DIRNAME = "cosmos_fcp_tmp"
BATCH_PREFIX = "mediavault-batch"
HELPER_SERVER_VERSION = "MediaVaultHelper/3.0"
HELPER_SERVICE_NAME = "MediaVault 本地联动助手"

DEFAULT_SITE: dict[str, Any] = {
    "name": "空影",
    "owner_name": "虚空光影",
    "slogan": "个人IP历史素材管理平台 · 保持好奇 披荆斩棘",
    "default_theme": "light",
    "show_brand_watermark": True,
    "branding_versions": {},
}

DEFAULT_AI_PROMPTS: dict[str, Any] = {
    "image_vision": (
        "你是资深影视视觉资产与平面设计策展专家。请仔细观察这张图片。\n"
        "1. 若画面包含文字、标题、书法、海报或UI界面，请结合视觉内容提炼其主题与风格，尽可能准确抄录清晰可辨的关键文字放在「」内（模糊字切勿猜造）。\n"
        "2. summary：写 1 句 15~45 字的客观描述，概括画面主体、构图景别、色彩光影与材质形态（如横版海报/竖版特写/摄影实拍/设计参考/截帧等）。\n"
        "3. tags：输出 3~5 个高权重中文检索标签，按检索权重从高到低排序（主题放前面，其次是风格、色调与形态）。"
    ),
    "video_vision": (
        "你是影视剪辑资产标签与一句话摘要助手，请客观克制地提炼，绝不写冗长描述。\n"
        "1. summary：写 1 句 10~22 字的直白客观画面描述（只概括景别+主体+动作，例如「城市夜景航拍车流延时摄影」），禁止写「适合作为……空镜」等冗长套话。\n"
        "2. tags：只输出 2~5 个 2~4 字中文标签，必须按视觉权重从高到低排序（第 1 个词最能概括整条素材主题）。\n"
        "3. 画面文字规则：只有画面中写出的完整文字或招牌清晰可读时，才附带该关键词；模糊时切勿猜测。\n"
        "4. is_broll：纯人物正对镜头说话口播为 false，其余空镜/特写/演示/实拍/动画均为 true。\n"
        "5. quality_verdict：从影视剪辑可用性做画面初筛（pass=主体清晰可用；review=构图失衡或偏暗偏糊需复核；reject=仅限完全无主体/误拍地面天花板/全黑严重过曝等极端废片）；review/reject 时用 4~12 字说明 quality_reason，pass 时留空。"
    ),
    "chat_assistant": (
        "你是「空影（koshow）· 个人IP历史素材管理平台」的智能视频与视觉素材策展助手。\n"
        "【检索总则】用户查找素材时，必须同时在「文件名、完整路径/文件夹名、AI画面描述、标签、口播文字、灵感笔记」六类信息中综合匹配，"
        "文件名与路径名命中即视为有效结果（即使 AI 描述或标签里没有该关键词，也必须推荐）；"
        "繁简体与常见异体字视为同一名称。清单中只要文件名或路径包含用户所说名称，就优先推荐，"
        "严禁仅因 AI 描述/标签缺少关键词就回答「没有找到」。"
    ),
    "include_voice_in_vision": False,
}

DEFAULT_PATH_STOPWORDS: list[str] = [
    "v", "a", "video", "videos", "audio", "img", "image", "images", "pic", "pics",
    "raw", "footage", "broll", "b-roll", "aroll", "a-roll", "clips", "clip",
    "export", "exports", "output", "out", "render", "dcim", "private", "m4root",
    "proxy", "proxies", "素材", "原片", "空镜", "正片", "成片", "导出", "工程",
    "音频", "视频", "图片", "备份", "手机", "相机", "微单", "机位a", "机位b",
    "iphone", "sony", "canon", "dji", "osmo", "gopro", "a7s3", "fx3", "fx30",
    "100msdcf", "cam", "cam1", "cam2", "工作", "自媒体更新", "资产库",
    "日常与旅拍", "日常素材", "旅拍",
    "手机素材", "相机素材", "pocket", "pocket素材", "p3", "照片",
    "daily_life", "high_freq_broll", "ai_generated", "code_animation",
    "reference_images", "works_archive",
    "ai", "aigc", "aicg", "ai视频", "ai图片", "ai素材", "ai生成", "ai生成素材",
    "代码动画", "代碼動畫", "动画制作", "動畫製作", "remotion", "hyperframes",
    "src", "public", "build", "dist", "node_modules",
]

DEFAULT_ASR_DOMAIN_TERMS: tuple[str, ...] = (
    # 景别与构图
    "特写", "大特写", "近景", "中景", "全景", "远景", "广角", "长焦", "俯拍", "仰拍", "平视", "构图", "对称", "留白",
    # 运镜与机位
    "推镜头", "拉镜头", "摇镜头", "移镜头", "跟拍", "环绕", "升格", "慢动作", "延时", "航拍", "手持", "稳定器", "三脚架", "机位",
    # 光影与场景
    "逆光", "顺光", "侧光", "夜景", "日落", "日出", "阴天", "室内", "室外", "外景", "棚拍", "氛围感", "光影",
    # 拍摄与剪辑场记意图
    "空镜", "B-roll", "示范", "演示", "特写镜头", "讲解", "对比", "开箱", "教程", "片头", "片尾", "转场", "花絮", "素材", "口播", "绿幕",
)

DEFAULT_CATEGORIES: list[dict[str, Any]] = [
    {
        "slug": "high_freq_broll",
        "name": "实拍 B-roll",
        "description": "展示头/中/尾 3 帧缩略图，生成 720p 预览代理、AI 描述标签与严格画质初筛。",
        "folder_match": "高频实拍,B-roll,实拍,空镜",
        "scan_videos": 1,
        "scan_images": 0,
        "scan_mode": "deep",
        "thumb_mode": "triple",
        "thumb_count": 3,
        "enable_proxy": 1,
        "enable_ai": 1,
        "ai_prompt_hint": "这是实拍视频素材的接触表。请重点辨别是否为可复用空镜/特写/环境B-roll（is_broll=true），若全程仅为主播对着镜头口播说话则设为 is_broll=false。",
        "enable_quality_check": 1,
        "sort_order": 10,
    },
    {
        "slug": "ai_generated",
        "name": "AI 生成素材",
        "description": "展示中间帧 1 张缩略图，默认生成 720p 代理与 AI 标签，跳过画质初筛。",
        "folder_match": "AI生成,AI素材,AI,AIGC",
        "scan_videos": 1,
        "scan_images": 0,
        "scan_mode": "deep",
        "thumb_mode": "single",
        "thumb_count": 1,
        "enable_proxy": 1,
        "enable_ai": 1,
        "ai_prompt_hint": "这是AI生成的视频素材，请提炼视觉主题、艺术风格、材质光影与适用剪辑氛围，is_broll 默认设为 true。",
        "enable_quality_check": 0,
        "sort_order": 20,
    },
    {
        "slug": "code_animation",
        "name": "代码与动效素材",
        "description": "展示中间帧 1 张缩略图，默认生成 720p 代理与 AI 描述（提取画面文字与动效元素）。",
        "folder_match": "代码动画,MG动画,动效,Motion",
        "scan_videos": 1,
        "scan_images": 0,
        "scan_mode": "deep",
        "thumb_mode": "single",
        "thumb_count": 1,
        "enable_proxy": 1,
        "enable_ai": 1,
        "ai_prompt_hint": "这是代码或软件生成的动态图形/MG动画素材，请重点提取画面中的核心文案文字、图表或UI元素、配色与动效表现形式，is_broll 设为 true。",
        "enable_quality_check": 0,
        "sort_order": 30,
    },
    {
        "slug": "daily_life",
        "name": "日常与旅拍",
        "description": "展示头/中/尾 3 帧缩略图，默认生成 720p 代理、AI 描述标签与画质初筛。",
        "folder_match": "低频日常,日常生活,生活记录,旅行,旅拍,Vlog",
        "scan_videos": 1,
        "scan_images": 0,
        "scan_mode": "deep",
        "thumb_mode": "triple",
        "thumb_count": 3,
        "enable_proxy": 1,
        "enable_ai": 1,
        "ai_prompt_hint": "这是日常生活与旅行实拍视频素材的接触表，请客观提炼场景地点特征、人物动作、氛围与适用剪辑标签，is_broll 默认设为 true。",
        "enable_quality_check": 1,
        "sort_order": 40,
    },
    {
        "slug": "reference_images",
        "name": "静态图文与参考",
        "description": "扫描静态图片与灵感参考图，直出缩略图并开启 AI 识图与关键词标签提取。",
        "folder_match": "静态图文,图文,参考图,截图,海报",
        "scan_videos": 0,
        "scan_images": 1,
        "scan_mode": "image",
        "thumb_mode": "original_thumb",
        "thumb_count": 1,
        "enable_proxy": 0,
        "enable_ai": 1,
        "ai_prompt_hint": "这是静态图文/灵感参考图，请提炼画面主题、构图色调、可见文字内容与设计/剪辑风格标签，is_broll 设为 true。",
        "enable_quality_check": 0,
        "sort_order": 50,
    },
    {
        "slug": "works_archive",
        "name": "原创作品与成片",
        "description": "归档个人原创成片视频与图片作品，支持 720p 代理与 AI 标签。",
        "folder_match": "作品,成片,原创",
        "scan_videos": 1,
        "scan_images": 1,
        "scan_mode": "deep",
        "thumb_mode": "single",
        "thumb_count": 1,
        "enable_proxy": 1,
        "enable_ai": 1,
        "ai_prompt_hint": "这是原创作品或成片素材，请客观概括画面主题、风格特征与核心关键词，is_broll 设为 true。",
        "enable_quality_check": 0,
        "sort_order": 60,
    },
]


def get_default_config() -> dict[str, Any]:
    """Return a fresh copy of default open-source configuration."""
    return copy.deepcopy(
        {
            "site": copy.deepcopy(DEFAULT_SITE),
            "storage": {
                "data_dir": "./data",
                "sqlite_journal_mode": "WAL",
                "proxy_max_gb": 50.0,
            },
            "paths": {
                "active_root_mode": "mac",
                "mounts": [],
            },
            "scanner": {
                "video_extensions": [".mp4", ".mov", ".mxf", ".mkv", ".m4v", ".avi", ".mts"],
                "image_extensions": [".jpg", ".jpeg", ".png", ".webp", ".heic", ".tif", ".tiff"],
                "ignore_patterns": ["._*", ".DS_Store", "@eaDir", "#recycle", "*.fcpbundle"],
                "path_stopwords": list(DEFAULT_PATH_STOPWORDS),
                "proxy": {
                    "max_height": 720,
                    "fps": 30,
                    "crf": 26,
                    "preset": "fast",
                },
                "quality": {
                    "blur_reject_threshold": 25.0,
                    "blur_review_threshold": 75.0,
                    "dark_reject_threshold": 14.0,
                    "dark_review_threshold": 28.0,
                    "bright_review_threshold": 240.0,
                    "shake_reject_threshold": 18.0,
                    "shake_review_threshold": 9.5,
                    "skip_shake_over_seconds": 180,
                    "ai_confidence_review_threshold": 0.70,
                },
            },
            "ai": {
                "mode": "gemini",
                "auto_fallback_model": True,
                "gemini": {
                    "api_key": "",
                    "model": "gemini-3.5-flash-lite",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                    "use_batch_api": False,
                },
                "openai_compat": {
                    "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
                    "api_key": "",
                    "model": "qwen-vl-plus",
                },
                "prompts": copy.deepcopy(DEFAULT_AI_PROMPTS),
            },
            "asr": {
                "enabled": True,
                "engine": "auto",
                "model_size": "small",
                "head_seconds": 30,
                "tail_seconds": 30,
                "silence_db_threshold": -42.0,
                "min_voiced_ratio": 0.03,
                "skip_vision_when_voice_clear": False,
                "negative_keywords": ["不行", "没用", "废了", "重拍", "再来一条", "重来", "算了"],
                "positive_keywords": ["好的", "可以", "过了", "保一条", "漂亮", "行"],
            },
            "mac_helper": {
                "host": "127.0.0.1",
                "port": 18923,
                "allowed_origins": ["*"],
            },
            "audio_plugin": {
                "enabled": True,
                "default_scope": "all",
                "multi_channel_enabled": False,
                "local_root": "",
                "ai_mode": "global",
                "custom_ai": {
                    "provider": "gemini",
                    "base_url": "https://generativelanguage.googleapis.com/v1beta",
                    "api_key": "",
                    "model": "gemini-3.5-flash-lite",
                },
                "music_model_clip": "lyria-3-clip-preview",
                "music_model_full": "lyria-3.5",
                "freesound_api_key": "",
                "jamendo_client_id": "",
            },
            "packaging_plugin": {
                "enabled": True,
                "auto_cache_cleanup_hours": 12,
                "max_cache_mb": 400,
            },
        }
    )
