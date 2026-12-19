from __future__ import annotations

import base64
import difflib
import hashlib
import json
import math
import os
import re
import struct
import subprocess
import sys
import threading
import time
import urllib.request
import uuid
import wave
import zipfile
import xml.etree.ElementTree as ET
from array import array
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

from config import get_cache_dirs, get_data_dir, resolve_ffmpeg_bin

# Proven homophone & tech alias dictionary from vlog-srt-subtitle v2.0
DEFAULT_ALIASES: list[tuple[str, str]] = [
    ("卡费", "咖啡"),
    ("叶变", "烟灭"),
    ("截然一生", "孑然一身"),
    ("艺人公司", "一人公司"),
    ("职场事故", "职场世故"),
    ("废话初选", "废话初筛"),
    ("际废", "计费"),
    ("积费", "计费"),
    ("poken", "token"),
    ("飞线性", "非线性"),
    ("情同意合", "情投意合"),
    ("你浓我浓", "你侬我侬"),
    ("默昂", "moveon"),
    ("知男", "直男"),
    ("至本", "治本"),
    ("验用", "焉用"),
    ("cloud", "claude"),
    ("openroot", "openrouter"),
    ("通义签问", "通义千问"),
    ("币源", "闭源"),
    ("看月", "开源"),
    ("沾墨", "蘸墨"),
    ("站墨", "蘸墨"),
    ("仕途", "试图"),
    ("戳了", "搓了"),
    ("抽针", "抽帧"),
    ("重复针", "重复帧"),
    ("fmpg", "ffmpeg"),
    ("竞争", "静帧"),
    ("甚有体会", "深有体会"),
    ("最少token", "最烧token"),
    ("反攻", "返工"),
    ("tangleron", "炭治郎"),
    ("止读", "只读"),
    ("翻砖", "搬砖"),
    ("指令方向", "指明方向"),
    ("追述", "赘述"),
    ("斜杠plan", "plan"),
    ("grammy", "grillme"),
    ("靠问", "拷问"),
    ("抖音", "抖m"),
    ("aukus", "orchestrator"),
    ("多远化", "多元化"),
    ("铺入", "铺路"),
    ("手动作", "手动做"),
    ("缓冻", "缓动"),
    ("出篇", "出片"),
    ("肌肉技艺", "肌肉记忆"),
    ("acelog3", "slog3"),
    ("rac2020", "rec2020"),
    ("rac709", "rec709"),
    ("史比特", "10bit"),
    ("pros", "prores"),
    ("金融性", "兼容性"),
    ("商单", "账单"),
    ("scare", "skill"),
    ("scale", "skill"),
    ("差声文句", "差生文具"),
    ("母版", "模板"),
    ("裹脚簿", "裹脚布"),
    ("科兴", "氪金"),
    ("gpti", "gpt啊gemini"),
    ("从来我们", "重来我们"),
    ("王义之", "王羲之"),
    ("王義之", "王羲之"),
    ("ate", "@"),
    ("艾特", "@"),
    ("爱特", "@"),
    ("艾特你", "@你"),
]

_T2S_PAIRS: list[tuple[str, str]] = [
    ("書", "书"), ("聯", "联"), ("門", "门"), ("個", "个"), ("們", "们"),
    ("這", "这"), ("來", "来"), ("時", "时"), ("為", "为"), ("與", "与"),
    ("點", "点"), ("發", "发"), ("畫", "画"), ("寫", "写"), ("筆", "笔"),
    ("紙", "纸"), ("藝", "艺"), ("術", "术"), ("傳", "传"), ("統", "统"),
    ("歷", "历"), ("節", "节"), ("歡", "欢"), ("樂", "乐"), ("國", "国"),
    ("學", "学"), ("會", "会"), ("說", "说"), ("話", "话"), ("請", "请"),
    ("謝", "谢"), ("觀", "观"), ("頻", "频"), ("導", "导"), ("輯", "辑"),
    ("軟", "软"), ("體", "体"), ("設", "设"), ("計", "计"), ("構", "构"),
    ("圖", "图"), ("樣", "样"), ("條", "条"), ("塊", "块"), ("軌", "轨"),
    ("顯", "显"), ("選", "选"), ("擇", "择"), ("動", "动"), ("效", "效"),
    ("視", "视"), ("轉", "转"), ("換", "换"), ("刪", "删"), ("貼", "贴"),
    ("義", "义"), ("過", "过"), ("還", "还"), ("沒", "没"), ("從", "从"),
    ("對", "对"), ("經", "经"), ("進", "进"), ("開", "开"), ("關", "关"),
    ("問", "问"), ("題", "题"), ("實", "实"), ("際", "际"), ("長", "长"),
    ("張", "张"), ("當", "当"), ("讓", "让"), ("給", "给"), ("總", "总"),
    ("結", "结"), ("線", "线"), ("級", "级"), ("號", "号"), ("邊", "边"),
    ("達", "达"), ("連", "连"), ("運", "运"), ("遠", "远"), ("裏", "里"),
    ("複", "复"), ("雜", "杂"), ("專", "专"), ("業", "业"), ("詞", "词"),
    ("語", "语"), ("讀", "读"), ("認", "认"), ("識", "识"), ("準", "准"),
    ("確", "确"), ("講", "讲"), ("談", "谈"), ("練", "练"), ("習", "习"),
    ("紅", "红"), ("黃", "黄"), ("藍", "蓝"), ("綠", "绿"), ("銀", "银"),
    ("鐵", "铁"), ("銅", "铜"), ("華", "华"), ("萬", "万"), ("歲", "岁"),
    ("無", "无"), ("氣", "气"), ("頭", "头"), ("臉", "脸"), ("腳", "脚"),
    ("風", "风"), ("飛", "飞"), ("馬", "马"), ("鳥", "鸟"), ("魚", "鱼"),
    ("龍", "龙"), ("鳳", "凤"), ("齊", "齐"), ("廣", "广"), ("廠", "厂"),
    ("應", "应"), ("廳", "厅"), ("廟", "庙"), ("慶", "庆"), ("莊", "庄"),
    ("盧", "卢"), ("葉", "叶"), ("處", "处"), ("雖", "虽"), ("雙", "双"),
    ("難", "难"), ("雲", "云"), ("電", "电"), ("靈", "灵"), ("靜", "静"),
    ("響", "响"), ("頁", "页"), ("順", "顺"), ("預", "预"), ("領", "领"),
    ("顏", "颜"), ("類", "类"), ("願", "愿"), ("顧", "顾"), ("飯", "饭"),
    ("飲", "饮"), ("養", "养"), ("館", "馆"), ("駕", "驾"), ("驗", "验"),
    ("鬧", "闹"), ("麗", "丽"), ("黨", "党"), ("齒", "齿"), ("齡", "龄"),
    ("贊", "赞"), ("訂", "订"), ("閱", "阅"), ("賞", "赏"),
    ("欄", "栏"), ("組", "组"), ("戲", "戏"), ("劇", "剧"), ("鏡", "镜"),
]
_T2S_TRANS = str.maketrans(dict(_T2S_PAIRS))

def _trad_to_simp(text: str) -> str:
    if not text:
        return ""
    s = text.replace("王義之", "王羲之").replace("王义之", "王羲之")
    return s.translate(_T2S_TRANS).replace("王义之", "王羲之")


def _build_s2t_trans() -> dict[int, str]:
    seen_s: set[str] = set()
    dup_s: set[str] = set()
    for _, s in _T2S_PAIRS:
        if s in seen_s:
            dup_s.add(s)
        seen_s.add(s)
    # Keep unambiguous 1:1 simplified->traditional characters
    return str.maketrans({s: t for t, s in _T2S_PAIRS if s not in dup_s and len(s) == 1 and len(t) == 1})


_S2T_TRANS = _build_s2t_trans()


def _simp_to_trad(text: str) -> str:
    if not text:
        return ""
    try:
        import opencc  # type: ignore
        return opencc.OpenCC("s2twp").convert(text)
    except Exception:
        return text.translate(_S2T_TRANS)

# Standard technical term capitalization normalization
# Use ASCII lookarounds instead of \b because Python's Unicode \b fails next to CJK characters (e.g. 被Ai接管, 一坨Rec709).
TECH_CASE_MAP: list[tuple[str, str]] = [
    (r"(?<![A-Za-z0-9])ai(?![A-Za-z0-9])", "AI"),
    (r"(?<![A-Za-z0-9])token(?![A-Za-z0-9])", "Token"),
    (r"(?<![A-Za-z0-9])api(?![A-Za-z0-9])", "API"),
    (r"(?<![A-Za-z0-9])srt(?![A-Za-z0-9])", "SRT"),
    (r"(?<![A-Za-z0-9])ffmpeg(?![A-Za-z0-9])", "FFmpeg"),
    (r"(?<![A-Za-z0-9])ffprobe(?![A-Za-z0-9])", "ffprobe"),
    (r"(?<![A-Za-z0-9])final\s*cut\s*pro(?![A-Za-z0-9])", "Final Cut Pro"),
    (r"(?<![A-Za-z0-9])final\s*cut(?![A-Za-z0-9])", "Final Cut"),
    (r"(?<![A-Za-z0-9])fcpxml(?![A-Za-z0-9])", "FCPXML"),
    (r"(?<![A-Za-z0-9])prores(?![A-Za-z0-9])", "ProRes"),
    (r"(?<![A-Za-z0-9])aigc(?![A-Za-z0-9])", "AIGC"),
    (r"(?<![A-Za-z0-9])a-?\s*roll(?![A-Za-z0-9])", "A-Roll"),
    (r"(?<![A-Za-z0-9])b-?\s*roll(?![A-Za-z0-9])", "B-Roll"),
    (r"(?<![A-Za-z0-9])rec\.?\s*709(?![A-Za-z0-9])", "Rec.709"),
    (r"(?<![A-Za-z0-9])rec\.?\s*2020(?![A-Za-z0-9])", "Rec.2020"),
    (r"(?<![A-Za-z0-9])s-?log3(?![A-Za-z0-9])", "S-Log3"),
    (r"(?<![A-Za-z0-9])chatgpt(?![A-Za-z0-9])", "ChatGPT"),
    (r"(?<![A-Za-z0-9])gemini(?![A-Za-z0-9])", "Gemini"),
    (r"(?<![A-Za-z0-9])claude\s*code(?![A-Za-z0-9])", "Claude Code"),
    (r"(?<![A-Za-z0-9])claude(?![A-Za-z0-9])", "Claude"),
    (r"(?<![A-Za-z0-9])openai(?![A-Za-z0-9])", "OpenAI"),
    (r"(?<![A-Za-z0-9])codex(?![A-Za-z0-9])", "Codex"),
    (r"(?<![A-Za-z0-9])anthropic(?![A-Za-z0-9])", "Anthropic"),
    (r"(?<![A-Za-z0-9])antigravity(?![A-Za-z0-9])", "Antigravity"),
    (r"(?<![A-Za-z0-9])opencode(?![A-Za-z0-9])", "OpenCode"),
    (r"(?<![A-Za-z0-9])hyperframes?\s*studio(?![A-Za-z0-9])", "HyperFrames Studio"),
    (r"(?<![A-Za-z0-9])hyperframes(?![A-Za-z0-9])", "HyperFrames"),
    (r"(?<![A-Za-z0-9])heygen(?![A-Za-z0-9])", "HeyGen"),
    (r"(?<![A-Za-z0-9])github(?![A-Za-z0-9])", "GitHub"),
    (r"(?<![A-Za-z0-9])three\.?\s*js(?![A-Za-z0-9])", "Three.js"),
    (r"(?<![A-Za-z0-9])node\.?\s*js(?![A-Za-z0-9])", "Node.js"),
    (r"(?<![A-Za-z0-9])next\.?\s*js(?![A-Za-z0-9])", "Next.js"),
    (r"(?<![A-Za-z0-9])vue\.?\s*js(?![A-Za-z0-9])", "Vue.js"),
    (r"(?<![A-Za-z0-9])nuxt\.?\s*js(?![A-Za-z0-9])", "Nuxt.js"),
    (r"(?<![A-Za-z0-9])gsap(?![A-Za-z0-9])", "GSAP"),
    (r"(?<![A-Za-z0-9])html(?![A-Za-z0-9])", "HTML"),
    (r"(?<![A-Za-z0-9])css(?![A-Za-z0-9])", "CSS"),
    (r"(?<![A-Za-z0-9])javascript(?![A-Za-z0-9])", "JavaScript"),
    (r"(?<![A-Za-z0-9])typescript(?![A-Za-z0-9])", "TypeScript"),
    (r"(?<![A-Za-z0-9])react(?![A-Za-z0-9])", "React"),
    (r"(?<![A-Za-z0-9])apache\s*2\.?\s*0(?![A-Za-z0-9])", "Apache 2.0"),
    (r"(?<![A-Za-z0-9])vibe\s*coding(?![A-Za-z0-9])", "vibe coding"),
    (r"(?<![A-Za-z0-9])remotion(?![A-Za-z0-9])", "Remotion"),
    (r"(?<![A-Za-z0-9])cursor(?![A-Za-z0-9])", "Cursor"),
    (r"(?<![A-Za-z0-9])h\.?\s*264(?![A-Za-z0-9])", "H.264"),
    (r"(?<![A-Za-z0-9])h\.?\s*265(?![A-Za-z0-9])", "H.265"),
    (r"(?<![A-Za-z0-9])10-?\s*bit(?![A-Za-z0-9])", "10-bit"),
    (r"(?<![A-Za-z0-9])720p(?![A-Za-z0-9])", "720p"),
    (r"(?<![A-Za-z0-9])1080p(?![A-Za-z0-9])", "1080p"),
    (r"(?<![A-Za-z0-9])4k(?![A-Za-z0-9])", "4K"),
]

_HALLUCINATION_EXACT = frozenset({
    "中文字幕志愿者",
    "请不吝点赞",
    "订阅转发打赏支持",
    "字幕由amara.org社区提供",
    "感谢观看",
    "感谢收看",
    "拜拜",
})

_HALLUCINATION_SUBSTRINGS = (
    "明镜",
    "点点栏目",
    "请不吝点赞",
    "订阅转发",
    "打赏支持",
    "中文字幕志愿者",
    "字幕由",
    "amara.org",
    "优优独播剧场",
    "yoyo television",
    "字幕组",
    "谢谢观看",
)


def _is_hallucination_text(txt: str) -> bool:
    clean = re.sub(r"[\s，。！？、,.!?;:·…—~～]+", "", _trad_to_simp(txt or "")).lower()
    if not clean:
        return True
    if clean in _HALLUCINATION_EXACT:
        return True
    for sub in _HALLUCINATION_SUBSTRINGS:
        if sub in clean:
            return True
    if re.match(r"^(行|啊|嗯|哦|哈|啦)\1{3,}$", clean):
        return True
    return False

_DISCOURSE_STARTERS = frozenset({"好", "好了", "好的", "那", "当然", "对"})
_LABEL_PREFIXES = frozenset({"上联", "下联", "横批", "上联内容", "下联内容", "第一", "第二", "第三"})
_SYNTACTIC_SPLIT_BEFORE = (
    "如果", "因为", "所以", "但是", "虽然", "只要", "直到",
    "哪怕", "即使", "否则", "而且", "然后", "接着", "另外", "不过",
)

_RMS_CACHE: dict[str, tuple[list[float], float, Path]] = {}
_SUB_JOBS: dict[str, dict[str, Any]] = {}
_SUB_JOBS_CANCELLED: set[str] = set()
_SUB_JOBS_LOCK = threading.Lock()


def cancel_transcribe_job(job_id: str) -> dict[str, Any]:
    """Signal a running subtitle transcription/proofreading job to stop and release transient chunks."""
    jid = str(job_id or "").strip()
    with _SUB_JOBS_LOCK:
        _SUB_JOBS_CANCELLED.add(jid)
        st = _SUB_JOBS.get(jid)
        if st and st.get("status") == "running":
            st["status"] = "cancelled"
            st["stage"] = "正在停止并清理临时碎片..."
        return dict(st) if st else {"job_id": jid, "status": "cancelled"}


def visual_cjk_len(text: str) -> float:
    """Compute visual width in CJK-character units (ASCII letters count ~0.5 CJK width)."""
    total = 0.0
    for ch in (text or ""):
        if "\u4e00" <= ch <= "\u9fff":
            total += 1.0
        elif "A" <= ch <= "Z":
            total += 0.58
        elif ("a" <= ch <= "z") or ("0" <= ch <= "9"):
            total += 0.48
        elif ch in " @.-/_":
            total += 0.28
        else:
            total += 0.75
    return total


def _join_sub_tokens(left: str, right: str) -> str:
    """Join two adjacent subtitle tokens with an ASCII word space only when needed."""
    l_s = (left or "").rstrip()
    r_s = (right or "").lstrip()
    if not l_s:
        return r_s
    if not r_s:
        return l_s
    if l_s.endswith(".") or r_s.startswith("."):
        return l_s + r_s
    l_last = l_s[-1]
    r_first = r_s[0]
    if l_last.isascii() and l_last.isalnum() and r_first.isascii() and r_first.isalnum():
        return f"{l_s} {r_s}"
    return l_s + r_s


_DOTTED_SUFFIXES = frozenset({
    "js", "ts", "jsx", "tsx", "py", "md", "ai", "io", "com", "org", "net", "dev", "app", "css", "html", "json", "xml",
})


def strip_cn_punct(text: str) -> str:
    """Remove Chinese & sentence-ending English punctuation while enforcing Simplified Chinese & tech casing."""
    out = _trad_to_simp(text or "")
    # Normalize spaced decimals & dotted framework names BEFORE stripping stray dots
    out = re.sub(r"(\d)\.\s+(\d)", r"\1.\2", out)
    out = re.sub(r"([A-Za-z]{2,})\.\s+(js|ts|py|ai|io|com|org|net|dev|app)\b", r"\1.\2", out, flags=re.IGNORECASE)
    out = re.sub(r"[，。！？、；：（）《》“”「」『』【】—…·~～,!?;]+", "", out)
    # Preserve . and : only when sandwiched between alphanumerics (e.g. Three.js, Apache 2.0, Rec.709, H.264, 16:9)
    out = re.sub(r"(?<![A-Za-z0-9])[.:]+|[.:]+(?![A-Za-z0-9])", "", out)
    # Tighten space between CJK and Latin/digit/@, and between two CJK characters
    out = re.sub(r"([\u4e00-\u9fff])\s+([A-Za-z0-9@])", r"\1\2", out)
    out = re.sub(r"([A-Za-z0-9@])\s+([\u4e00-\u9fff])", r"\1\2", out)
    while True:
        tightened = re.sub(r"([\u4e00-\u9fff])\s+([\u4e00-\u9fff])", r"\1\2", out)
        if tightened == out:
            break
        out = tightened
    out = re.sub(r"@\s+([A-Za-z0-9_\u4e00-\u9fff])", r"@\1", out)
    for pat, repl in TECH_CASE_MAP:
        out = re.sub(pat, repl, out, flags=re.IGNORECASE)
    return re.sub(r"\s{2,}", " ", out).strip()


_COMMON_SHORT_ACRONYMS = frozenset({
    "ai", "ui", "ux", "mg", "pr", "ae", "ps", "au", "fc", "fcp", "html", "css",
    "js", "ts", "py", "gsap", "svg", "png", "jpg", "gif", "webp", "mp4", "mov",
    "wav", "mp3", "m4a", "srt", "ass", "xml", "json", "yaml", "api", "sdk", "cli",
    "gui", "ide", "url", "dom", "npm", "pip", "git", "ssh", "nas", "cpu", "gpu",
    "ram", "llm", "asr", "tts", "ocr", "rag", "bgm", "sfx", "fps", "rgb", "hdr",
    "sdr", "lut", "mac", "win", "ios", "app", "web", "pro", "max", "air", "mini",
    "lite", "plus", "code", "open", "ppt", "pdf", "doc", "docx",
})

_DEFAULT_LATIN_LEXICON: dict[str, str] = {
    "hyperframes": "HyperFrames",
    "studio": "Studio",
    "remotion": "Remotion",
    "antigravity": "Antigravity",
    "opencode": "OpenCode",
    "openai": "OpenAI",
    "codex": "Codex",
    "anthropic": "Anthropic",
    "claude": "Claude",
    "code": "Code",
    "chatgpt": "ChatGPT",
    "gemini": "Gemini",
    "github": "GitHub",
    "heygen": "HeyGen",
    "html": "HTML",
    "css": "CSS",
    "javascript": "JavaScript",
    "typescript": "TypeScript",
    "react": "React",
    "gsap": "GSAP",
    "three.js": "Three.js",
    "node.js": "Node.js",
    "next.js": "Next.js",
    "vue.js": "Vue.js",
    "nuxt.js": "Nuxt.js",
    "ffmpeg": "FFmpeg",
    "ffprobe": "ffprobe",
    "fcpxml": "FCPXML",
    "prores": "ProRes",
    "apache": "Apache",
    "cursor": "Cursor",
    "vibe": "vibe",
    "coding": "coding",
    "web": "Web",
    "ui": "UI",
    "ux": "UX",
    "ai": "AI",
    "ppt": "PPT",
    "api": "API",
    "srt": "SRT",
    "token": "Token",
    "rec.709": "Rec.709",
    "rec.2020": "Rec.2020",
    "h.264": "H.264",
    "h.265": "H.265",
    "2.0": "2.0",
}


def _build_script_latin_lexicon(script_text: str) -> tuple[dict[str, str], set[tuple[str, str]]]:
    """Collect canonical Latin/dotted/version words and adjacent bigrams from reference script + defaults."""
    lex: dict[str, str] = dict(_DEFAULT_LATIN_LEXICON)
    bigrams: set[tuple[str, str]] = {
        ("hyperframes", "studio"),
        ("claude", "code"),
        ("vibe", "coding"),
        ("final", "cut"),
        ("cut", "pro"),
        ("apache", "2.0"),
        ("openai", "codex"),
        ("anthropic", "claude"),
    }
    if not script_text:
        return lex, bigrams
    tok_pat = re.compile(r"[A-Za-z]+(?:\.[A-Za-z0-9]+)+|[A-Za-z]+|\d+\.\d+")
    for line in script_text.splitlines():
        prev_low = ""
        prev_end = -10
        for m in tok_pat.finditer(line):
            raw = m.group(0).strip(".")
            if not raw:
                continue
            low = raw.lower()
            if low not in lex or (any(c.isupper() for c in raw) and not any(c.isupper() for c in lex[low])):
                # Prefer canonical casing from TECH_CASE_MAP when present
                lex[low] = raw
            gap_str = line[prev_end : m.start()] if prev_end >= 0 else "x"
            if prev_low and re.fullmatch(r"[\s/、,]+", gap_str):
                bigrams.add((prev_low, low))
            prev_low = low
            prev_end = m.end()
    # Keep canonical tech spellings authoritative
    for k, v in _DEFAULT_LATIN_LEXICON.items():
        lex[k] = v
    return lex, bigrams


def _split_camel_fallback(seg: str) -> list[str]:
    if not seg:
        return []
    # Split version numbers attached to letters (e.g. Apache2.0 -> Apache, 2.0)
    parts: list[str] = []
    for chunk in re.findall(r"[A-Za-z]+|\d+\.\d+|\d+", seg):
        if chunk[0].isdigit():
            parts.append(chunk)
        else:
            sub = re.sub(r"([a-z])([A-Z])", r"\1 \2", chunk)
            sub = re.sub(r"([A-Z]{2,})([A-Z][a-z])", r"\1 \2", sub)
            parts.extend(p for p in sub.split(" ") if p)
    return parts


def _tokenize_glued_latin_run(
    raw_ascii: str,
    lex_map: dict[str, str],
    bigram_set: set[tuple[str, str]],
) -> list[str]:
    """
    Split a contiguous ASCII/dotted/numeric run (e.g. 'HTMLCSS', 'GSAPThree.js',
    'OpenAICodexAnthropicClaudeCode', 'HyperFrameStudio', 'Apache2.0') into whole-word tokens.
    """
    s = (raw_ascii or "").strip()
    if not s:
        return []
    # Keep pure leading @ attached to first token
    prefix = ""
    if s.startswith("@"):
        prefix = "@"
        s = s[1:]
        if not s:
            return ["@"]
    low = s.lower()
    if low in lex_map:
        return [prefix + lex_map[low]]

    # Also match single-token dotted names or pure numbers quickly
    if re.fullmatch(r"\d+(?:\.\d+)?", s):
        return [prefix + s]

    n = len(s)
    # Build DP table: dp[i] = (score, token_list) for s[i:]
    # Lower score = better; lexicon hit gets strong bonus, singular-stem bigram match also supported
    dp: list[tuple[float, list[str]] | None] = [None] * (n + 1)
    dp[n] = (0.0, [])

    # Pre-check max word length in lexicon
    max_lex_len = max((len(k) for k in lex_map), default=12)

    for i in range(n - 1, -1, -1):
        best: tuple[float, list[str]] | None = None
        end_lim = min(n, i + max(max_lex_len, 24))
        for j in range(i + 1, end_lim + 1):
            piece = s[i:j]
            plow = piece.lower()
            rest = dp[j]
            if rest is None:
                continue
            next_tok_low = rest[1][0].lower() if rest[1] else ""
            canon: str | None = None
            step_cost = 999.0

            if plow in lex_map and (len(plow) >= 2 or plow.isdigit()):
                canon = lex_map[plow]
                # Strongly favor longer known words (e.g. OpenAI over Open+AI, Three.js over Three+.js)
                step_cost = 1.0 - min(0.85, len(plow) * 0.04)
            elif len(plow) >= 6 and (plow + "s") in lex_map and next_tok_low and ((plow + "s", next_tok_low) in bigram_set):
                canon = lex_map[plow + "s"]
                step_cost = 1.25 - min(0.8, len(plow) * 0.03)
            elif re.fullmatch(r"\d+\.\d+", piece):
                canon = piece
                step_cost = 1.1

            if canon is not None:
                # Penalize cutting inside an uppercase run unless it's a valid lexicon boundary
                cand_score = step_cost + rest[0]
                if best is None or cand_score < best[0]:
                    best = (cand_score, [canon] + rest[1])

        if best is None:
            # Allow consuming one unknown span up to next position where a lexicon word of len>=3 starts
            next_pos = i + 1
            while next_pos < n:
                found_lex = False
                for k_len in range(min(max_lex_len, n - next_pos), 2, -1):
                    if s[next_pos : next_pos + k_len].lower() in lex_map:
                        found_lex = True
                        break
                if found_lex:
                    break
                next_pos += 1
            rest = dp[next_pos]
            if rest is not None:
                unk_parts = _split_camel_fallback(s[i:next_pos])
                if unk_parts:
                    best = (10.0 + len(unk_parts) * 2.0 + rest[0], unk_parts + rest[1])
        dp[i] = best

    res_tokens = dp[0][1] if dp[0] is not None else _split_camel_fallback(s)
    if prefix and res_tokens:
        res_tokens[0] = prefix + res_tokens[0]
    return res_tokens


def _is_pure_ascii_word(tok: str) -> bool:
    return bool(tok) and bool(re.fullmatch(r"[@A-Za-z0-9._+-]+", tok))


def _coalesce_and_tokenize_words(
    words: list[dict[str, Any]],
    script_text: str = "",
) -> list[dict[str, Any]]:
    """
    Merge Whisper BPE subword fragments (e.g. 'Hy'+'per'+'Frames', 'Three.'+'js', '2.'+'0')
    and split glued multi-word Latin runs (e.g. 'OpenAICodexAnthropicClaudeCode', 'HTMLCSS',
    'GSAPThree.js', 'HyperFrameStudio') into clean whole-word tokens with interpolated timestamps.
    """
    if not words:
        return []
    lex_map, bigram_set = _build_script_latin_lexicon(script_text)

    # First pass: split mixed CJK + ASCII tokens into atomic segments while preserving timing
    atomic: list[dict[str, Any]] = []
    seg_pat = re.compile(r"[@A-Za-z0-9][A-Za-z0-9._+-]*|\s+|[^\sA-Za-z0-9@]+")
    for w in words:
        raw_txt = str(w.get("word") or "")
        st = float(w.get("start") or 0.0)
        ed = max(st + 0.01, float(w.get("end") or st + 0.04))
        dur = max(0.01, ed - st)
        sb = bool(w.get("space_before", False))
        sb_tag = str(w.get("script_break") or "")
        prob = float(w.get("prob") if w.get("prob") is not None else 0.9)

        # Separate trailing sentence punct (except dot inside word like 'Three.')
        clean_body = re.sub(r"[，。！？、；：（）《》“”「」『』【】—…·~～,!?;]+", "", raw_txt).strip()
        if not clean_body:
            # Pure punctuation token: propagate hard break to previous atomic token
            if atomic and re.search(r"[，。！？；：!?;]", raw_txt):
                atomic[-1]["script_break"] = "clause"
            continue

        trailing_hard = bool(re.search(r"[，。！？；：,!?;]$", raw_txt.strip()))
        parts = [p.strip() for p in seg_pat.findall(clean_body) if p.strip()]
        if not parts:
            continue
        total_len = sum(len(p) for p in parts) or 1
        acc_len = 0
        for pi, part in enumerate(parts):
            p_st = st + dur * (acc_len / total_len)
            acc_len += len(part)
            p_ed = st + dur * (acc_len / total_len)
            if pi > 0 and p_st == st and not part:
                continue
            atomic.append({
                "word": part,
                "start": p_st,
                "end": max(p_st + 0.01, p_ed),
                "prob": prob,
                "space_before": sb if pi == 0 else False,
                "script_break": (sb_tag or ("clause" if trailing_hard else "")) if pi == len(parts) - 1 else "",
            })

    # Second pass: coalesce dotted suffixes ('Three.' + 'js', '2.' + '0') and contiguous ASCII runs
    out: list[dict[str, Any]] = []
    i = 0
    while i < len(atomic):
        cur = dict(atomic[i])
        cur_w = cur["word"]
        # Merge pure ASCII run across adjacent tokens
        if _is_pure_ascii_word(cur_w):
            run_items = [cur]
            j = i + 1
            while j < len(atomic):
                nxt = atomic[j]
                nxt_w = nxt["word"]
                gap = float(nxt["start"]) - float(run_items[-1]["end"])
                prev_w = run_items[-1]["word"]
                prev_sb = str(run_items[-1].get("script_break") or "")
                # Never merge across an explicit clause break unless completing 'Three.' + 'js'
                is_dotted_join = (
                    prev_w.endswith(".")
                    and _is_pure_ascii_word(nxt_w)
                    and gap < 0.45
                    and (nxt_w.lower().rstrip(".") in _DOTTED_SUFFIXES or nxt_w[0].isdigit())
                )
                if is_dotted_join:
                    run_items[-1]["word"] = prev_w + nxt_w
                    run_items[-1]["end"] = max(run_items[-1]["end"], nxt["end"])
                    run_items[-1]["script_break"] = nxt.get("script_break") or ""
                    j += 1
                    continue
                if prev_sb == "clause" or prev_sb == "enum":
                    break
                if _is_pure_ascii_word(nxt_w) and gap < 0.30:
                    # Preserve explicit word boundary if Whisper gave leading space AND previous wasn't a fragment
                    if nxt.get("space_before") and prev_w.lower() in lex_map and nxt_w.lower() in lex_map:
                        break
                    run_items.append(dict(nxt))
                    j += 1
                    continue
                break

            # Combine run into raw string & check if it needs glued-word splitting
            combined_raw = "".join(it["word"] for it in run_items)
            # Strip trailing standalone dot unless part of numeric/extension
            trailing_dot_break = False
            if combined_raw.endswith(".") and not re.search(r"\.[A-Za-z0-9]+$", combined_raw):
                combined_raw = combined_raw.rstrip(".")
                trailing_dot_break = True

            if combined_raw:
                run_st = float(run_items[0]["start"])
                run_ed = max(run_st + 0.02, float(run_items[-1]["end"]))
                run_dur = run_ed - run_st
                end_sb = str(run_items[-1].get("script_break") or "")
                if trailing_dot_break and end_sb != "clause":
                    end_sb = end_sb or ""
                # Only split via DP tokenizer if glued multi-word or single known term
                if len(run_items) > 1 or (combined_raw.lower() in lex_map) or len(combined_raw) >= 8 or re.search(r"[a-z][A-Z]|[A-Z]{2,}[A-Z][a-z]|\d+\.\d+", combined_raw):
                    sub_toks = _tokenize_glued_latin_run(combined_raw, lex_map, bigram_set)
                else:
                    sub_toks = [combined_raw]
                if not sub_toks:
                    sub_toks = [combined_raw]
                tot_c = sum(max(1, len(t)) for t in sub_toks)
                acc_c = 0
                for ti, tok_str in enumerate(sub_toks):
                    t_st = run_st + run_dur * (acc_c / tot_c)
                    acc_c += max(1, len(tok_str))
                    t_ed = run_st + run_dur * (acc_c / tot_c)
                    out.append({
                        "word": tok_str,
                        "start": t_st,
                        "end": max(t_st + 0.02, t_ed),
                        "prob": run_items[0].get("prob", 0.9),
                        "space_before": bool(ti > 0 or run_items[0].get("space_before")),
                        "script_break": end_sb if ti == len(sub_toks) - 1 else "",
                    })
            i = j
            continue

        # Strip standalone stray punctuation on CJK token
        cw_clean = re.sub(r"[.:]+$", "", cur_w)
        if cw_clean:
            cur["word"] = cw_clean
            out.append(cur)
        i += 1
    return out


def _normalize_with_index_map(raw_str: str) -> tuple[str, list[tuple[int, int]]]:
    """Normalize string while mapping every output char index back to its exact (start, end) slice in raw_str."""
    base = _trad_to_simp(raw_str or "").lower()
    aliases = sorted(DEFAULT_ALIASES, key=lambda kv: -len(kv[0]))
    norm_chars: list[str] = []
    spans: list[tuple[int, int]] = []
    pos = 0
    n = len(base)
    while pos < n:
        matched = False
        for src, dst in aliases:
            if base.startswith(src, pos):
                for ch in dst:
                    norm_chars.append("他" if ch == "它" else ch)
                    spans.append((pos, pos + len(src)))
                pos += len(src)
                matched = True
                break
        if not matched:
            ch = base[pos]
            norm_chars.append("他" if ch == "它" else ch)
            spans.append((pos, pos + 1))
            pos += 1
    return "".join(norm_chars), spans


def parse_script_bytes(filename: str, content: bytes) -> dict[str, Any]:
    """Parse pasted text, .txt, .md, .srt, or .docx Word document into clean script text & proper nouns."""
    ext = Path(filename or "script.txt").suffix.lower()
    text = ""
    if ext == ".docx":
        import io
        with zipfile.ZipFile(io.BytesIO(content)) as zf:
            xml_bytes = zf.read("word/document.xml")
        root = ET.fromstring(xml_bytes)
        ns = {"w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main"}
        paras: list[str] = []
        for p in root.findall(".//w:p", ns):
            runs = [t.text or "" for t in p.findall(".//w:t", ns)]
            line = "".join(runs).strip()
            if line:
                paras.append(line)
        text = "\n".join(paras)
    elif ext == ".srt":
        raw = content.decode("utf-8-sig", errors="replace")
        cues = parse_srt_text(raw)
        text = "\n".join(c["text"] for c in cues)
    else:
        text = content.decode("utf-8-sig", errors="replace")

    terms = extract_domain_terms(text)
    return {
        "ok": True,
        "filename": filename,
        "char_count": len(text),
        "text": text,
        "terms": terms,
    }


_EN_STOPWORDS = frozenset({
    "a", "an", "the", "is", "am", "are", "was", "were", "be", "to", "of", "in",
    "on", "at", "by", "for", "with", "and", "or", "but", "if", "so", "it", "this",
    "that", "my", "your", "our", "we", "you", "he", "she", "they", "me", "us",
})


def _strip_outline_headings(script_text: str) -> str:
    """Drop standalone outline chapter headers like '【HyperFrames 全自动剪辑】' or '# 标题' before alignment."""
    kept: list[str] = []
    for raw_ln in (script_text or "").splitlines():
        ln = raw_ln.strip()
        if not ln:
            continue
        if re.match(r"^【[^】]{1,40}】$", ln):
            continue
        if re.match(r"^#{1,6}\s+\S+", ln):
            continue
        kept.append(ln)
    return "\n".join(kept) if kept else (script_text or "")


def _phonetic_latin_key(s: str) -> str:
    """Fold common Mandarin-English Whisper acoustic confusions (e.g. 'webcoding' <-> 'vibe coding')."""
    k = re.sub(r"[^a-z0-9]+", "", (s or "").lower())
    if not k:
        return ""
    k = k.replace("ph", "f").replace("th", "s").replace("ck", "k").replace("qu", "kw")
    k = k.replace("w", "v").replace("r", "l").replace("p", "b")
    # Drop silent trailing 'e' on words >= 4 chars and fold vowel pairs
    k = re.sub(r"ee|ea|ie|ei", "i", k)
    k = re.sub(r"oo|ou", "u", k)
    k = k.replace("y", "i")
    # Collapse internal 'e' after first vowel cluster to align 'vibecoding' / 'vibcoding'
    k = re.sub(r"([bcdfghjklmnpqrstvwxz])e([bcdfghjklmnpqrstvwxz])", r"\1\2", k)
    k = re.sub(r"(.)\1+", r"\1", k)
    return k


def _extract_latin_phrase_vocab(script_text: str) -> list[str]:
    """Extract canonical English terms & multi-word phrases (>=4 alpha chars) from script text."""
    if not script_text:
        return []
    phrases: list[str] = []
    seen: set[str] = set()
    # Multi-word phrases (2-3 Latin tokens) first so "vibe coding" beats standalone "vibe"
    for m in re.finditer(r"[A-Za-z][A-Za-z0-9._+-]*(?:\s+[A-Za-z][A-Za-z0-9._+-]*){0,2}", script_text):
        tok = re.sub(r"\s+", " ", m.group(0)).strip(" .-_+")
        parts = tok.split(" ")
        while parts and parts[0].lower() in _EN_STOPWORDS:
            parts.pop(0)
        while parts and parts[-1].lower() in _EN_STOPWORDS:
            parts.pop()
        if not parts:
            continue
        cand = " ".join(parts)
        alpha_only = re.sub(r"[^A-Za-z0-9]", "", cand)
        if len(alpha_only) < 4:
            continue
        low = cand.lower()
        if low not in seen:
            seen.add(low)
            phrases.append(cand)
        if len(parts) > 1:
            for part in parts:
                pa = re.sub(r"[^A-Za-z0-9]", "", part)
                if len(pa) >= 5 and part.lower() not in seen and part.lower() not in _EN_STOPWORDS:
                    seen.add(part.lower())
                    phrases.append(part)
    # Sort longest/multi-word first for greedy matching
    phrases.sort(key=lambda x: (-len(x.split()), -len(x)))
    return phrases


def _sweep_script_proper_nouns_onto_text(
    text: str,
    latin_vocab: list[str],
    script_norm_set: set[str],
) -> tuple[str, list[dict[str, str]]]:
    """Replace misheard English tokens (e.g. 'webcoding' -> 'vibe coding') anywhere in text, even off-script."""
    if not text or not latin_vocab:
        return text, []
    vocab_keys = [(term, _phonetic_latin_key(term), re.sub(r"[^a-z0-9]+", "", term.lower())) for term in latin_vocab]
    vocab_keys = [vk for vk in vocab_keys if len(vk[1]) >= 4]
    if not vocab_keys:
        return text, []

    changes: list[dict[str, str]] = []

    def _match_best(raw_tok: str) -> str | None:
        has_space_tok = " " in (raw_tok or "").strip()
        compact = re.sub(r"[^a-z0-9]+", "", raw_tok.lower())
        if len(compact) < 3 or compact in script_norm_set:
            return None
        # Check consonant-skeleton / ordered-subsequence match for compressed acronyms like HFMS/HFms -> HyperFrames
        if (not has_space_tok) and 3 <= len(compact) <= 7 and compact not in _COMMON_SHORT_ACRONYMS:
            subseq_hits: list[tuple[float, str]] = []
            for term, _vkey, vcompact in vocab_keys:
                if " " in term or len(vcompact) < len(compact) + 3:
                    continue
                if compact[0] != vcompact[0]:
                    continue
                # Ordered subsequence check
                it = iter(vcompact)
                if not all(ch in it for ch in compact):
                    continue
                # If term has CamelCase uppercase initials (e.g. HyperFrames -> {'h', 'f'}), require them present
                camel_caps = {ch.lower() for ch in term if ch.isupper()}
                if len(camel_caps) >= 2 and not camel_caps.issubset(set(compact)):
                    continue
                # Prefer longer matching overlap ratio
                score_s = len(compact) / float(len(vcompact))
                if len(camel_caps) >= 2:
                    score_s += 0.25
                subseq_hits.append((score_s, term))
            if subseq_hits:
                subseq_hits.sort(key=lambda kv: -kv[0])
                if len(subseq_hits) == 1 or subseq_hits[0][0] >= subseq_hits[1][0] + 0.08:
                    return subseq_hits[0][1]

        if len(compact) < 4:
            return None
        key = _phonetic_latin_key(raw_tok)
        if len(key) < 4:
            return None
        best_term = None
        best_score = 0.0
        for term, vkey, vcompact in vocab_keys:
            if has_space_tok and (" " not in term):
                # Never collapse two separate words (e.g. "HTML CSS") into a single word ("HTML")
                continue
            if compact == vcompact:
                if raw_tok != term:
                    return term
                return None
            # Reject wildly different lengths
            if abs(len(compact) - len(vcompact)) > max(3, int(len(vcompact) * 0.45)):
                continue
            sim_phon = difflib.SequenceMatcher(None, key, vkey, autojunk=False).ratio()
            sim_raw = difflib.SequenceMatcher(None, compact, vcompact, autojunk=False).ratio()
            score = max(sim_phon, sim_raw)
            # Small boost when sharing suffix (like "coding", "frames", "studio")
            if len(compact) >= 6 and len(vcompact) >= 6 and compact[-4:] == vcompact[-4:]:
                score = min(1.0, score + 0.06)
            if score >= 0.78 and score > best_score:
                best_score = score
                best_term = term
        return best_term

    # Check single or adjacent two-word English spans (e.g. "webcoding" or "web coding")
    vocab_lower_set = {t.lower() for t in latin_vocab}
    pat = re.compile(r"[A-Za-z][A-Za-z0-9._+-]*(?:\s+[A-Za-z][A-Za-z0-9._+-]*)?")

    def _repl(m: re.Match[str]) -> str:
        raw = m.group(0)
        parts = raw.split()
        if len(parts) == 2 and f"{parts[0].lower()} {parts[1].lower()}" in vocab_lower_set:
            return raw
        best = _match_best(raw)
        if best is not None:
            if best != raw:
                changes.append({"from": raw, "to": best})
            return best
        if len(parts) == 2:
            p0 = _match_best(parts[0])
            p1 = _match_best(parts[1])
            new_p0 = p0 or parts[0]
            new_p1 = p1 or parts[1]
            joined = f"{new_p0} {new_p1}"
            if joined != raw:
                changes.append({"from": raw, "to": joined})
            return joined
        return raw

    out = pat.sub(_repl, text)
    return out, changes


def extract_domain_terms(script_text: str, max_terms: int = 56) -> list[str]:
    """Extract @mentions, multi-word English/tech terms, quoted/bracketed terms & frequent CJK proper nouns."""
    if not script_text:
        return []
    found: list[str] = []
    seen: set[str] = set()

    def _push(tok: str) -> None:
        clean = re.sub(r"\s+", " ", tok or "").strip(" .-_+，。！？、；：")
        low = clean.lower()
        if not clean or low in seen or low in _EN_STOPWORDS:
            return
        if len(found) >= max_terms:
            return
        seen.add(low)
        found.append(clean)

    # 1. @mentions & explicit quoted/bracketed headings
    for m in re.finditer(r"@[A-Za-z0-9_\u4e00-\u9fff]{1,20}|「([^」]{2,16})」|《([^》]{2,16})》|【([^】]{2,20})】", script_text):
        _push(m.group(1) or m.group(2) or m.group(3) or m.group(0))

    # 2. Multi-word English/tech phrases first (e.g. "vibe coding", "Final Cut Pro", "HyperFrames")
    for phrase in _extract_latin_phrase_vocab(script_text):
        if len(found) >= max_terms:
            break
        _push(phrase)

    # 3. Remaining short English acronyms (e.g. "AI", "UI", "MG", "4K")
    for m in re.finditer(r"\b(?:[A-Z]{2,6}|[A-Za-z0-9]{2,4})\b", script_text):
        if len(found) >= max_terms:
            break
        tok = m.group(0)
        if re.search(r"[A-Za-z]", tok) and tok.lower() not in _EN_STOPWORDS:
            _push(tok)

    # 4. Frequent Chinese n-grams (proper nouns)
    if len(found) < max_terms:
        clean_cn = re.sub(r"[^\u4e00-\u9fff]+", " ", script_text)
        freq: dict[str, int] = {}
        for chunk in clean_cn.split():
            for L in (3, 2, 4):
                for idx in range(0, max(0, len(chunk) - L + 1)):
                    sub = chunk[idx : idx + L]
                    freq[sub] = freq.get(sub, 0) + 1
        for tok, cnt in sorted(freq.items(), key=lambda kv: (-kv[1], -len(kv[0]))):
            if cnt >= 3:
                _push(tok)
            if len(found) >= max_terms:
                break
    return found


def parse_srt_text(raw_srt: str) -> list[dict[str, Any]]:
    """Parse SRT string into structured cues."""
    blocks = re.split(r"\r?\n\s*\r?\n", (raw_srt or "").strip())
    cues: list[dict[str, Any]] = []
    tc_re = re.compile(
        r"(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})\s*-->\s*(\d{1,2}):(\d{2}):(\d{2})[,.](\d{3})"
    )

    def _to_sec(h: str, m: str, s: str, ms: str) -> float:
        return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000.0

    for idx, blk in enumerate(blocks, 1):
        lines = [ln.strip() for ln in blk.splitlines() if ln.strip()]
        if not lines:
            continue
        tc_idx = -1
        m = None
        for li, ln in enumerate(lines[:3]):
            m = tc_re.search(ln)
            if m:
                tc_idx = li
                break
        if m is None:
            continue
        st = _to_sec(*m.groups()[:4])
        ed = _to_sec(*m.groups()[4:])
        body = " ".join(lines[tc_idx + 1 :]).strip()
        if not body:
            continue
        cues.append({
            "id": f"sub_{idx}_{uuid.uuid4().hex[:6]}",
            "start": round(st, 3),
            "end": round(max(st + 0.1, ed), 3),
            "text": body,
            "mode": "imported",
            "has_internal_space": " " in body,
            "words": [],
        })
    return cues


def format_srt_timestamp(sec: float) -> str:
    ms_total = max(0, int(round(float(sec) * 1000.0)))
    h = ms_total // 3600000
    ms_total %= 3600000
    m = ms_total // 60000
    ms_total %= 60000
    s = ms_total // 1000
    ms = ms_total % 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def build_srt_text(cues: list[dict[str, Any]], fps: float = 30.0) -> str:
    lines: list[str] = []
    for idx, c in enumerate(cues, 1):
        st = float(c.get("start") or 0.0)
        ed = max(st + 1.0 / max(1.0, fps), float(c.get("end") or st + 0.5))
        lines.append(f"{idx}")
        lines.append(f"{format_srt_timestamp(st)} --> {format_srt_timestamp(ed)}")
        lines.append(str(c.get("text") or "").strip())
        lines.append("")
    return "\n".join(lines)


def load_rms_20ms(wav_path: Path) -> tuple[list[float], float]:
    """Compute 20ms RMS envelope from 16kHz mono PCM WAV."""
    with wave.open(str(wav_path), "rb") as w:
        sr = w.getframerate()
        nframes = w.getnframes()
        raw = w.readframes(nframes)
    samples = struct.unpack("<%dh" % (len(raw) // 2), raw)
    hop = max(1, sr // 50)
    rms: list[float] = []
    for i in range(0, len(samples) - hop + 1, hop):
        chunk = samples[i : i + hop]
        rms.append(math.sqrt(sum(x * x for x in chunk) / hop))
    return rms, nframes / float(sr)


def extract_16k_wav_and_rms(
    cfg: dict[str, Any],
    media_path: str,
) -> tuple[list[float], float, Path]:
    """Extract 16kHz mono PCM WAV into scratch cache (never touching source folder) and compute 20ms RMS."""
    p = Path(media_path)
    if not p.is_file():
        raise FileNotFoundError(f"媒体文件不存在: {media_path}")
    st = p.stat()
    key = hashlib.sha1(f"{p.resolve()}|{st.st_size}|{st.st_mtime}".encode()).hexdigest()[:16]
    if key in _RMS_CACHE and _RMS_CACHE[key][2].is_file():
        return _RMS_CACHE[key]

    scratch_dir = get_cache_dirs(cfg)["scratch"]
    wav_path = scratch_dir / f"{key}_16k.wav"
    if not wav_path.is_file() or wav_path.stat().st_size < 1024:
        ffmpeg = resolve_ffmpeg_bin("ffmpeg")
        cmd = [
            ffmpeg, "-y", "-v", "error",
            "-i", str(p),
            "-vn", "-ac", "1", "-ar", "16000", "-sample_fmt", "s16",
            str(wav_path),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if res.returncode != 0 or not wav_path.is_file():
            raise RuntimeError(f"提取音频波形失败: {res.stderr[:300]}")

    rms, dur = load_rms_20ms(wav_path)
    _RMS_CACHE[key] = (rms, dur, wav_path)
    return rms, dur, wav_path


def extract_100hz_peaks_b64(
    cfg: dict[str, Any],
    media_path: str,
) -> tuple[str, float]:
    """Extract and disk-cache 100Hz (10ms) uint8 amplitude peaks as base64 for zoom-sharp waveform rendering."""
    _rms, dur, wav_path = extract_16k_wav_and_rms(cfg, media_path)
    cache_file = wav_path.with_suffix(".p100.b64")
    if cache_file.is_file() and cache_file.stat().st_size > 0:
        try:
            return cache_file.read_text(encoding="ascii"), dur
        except OSError:
            pass

    raw_peaks: list[int] = []
    with wave.open(str(wav_path), "rb") as wf:
        sr = wf.getframerate() or 16000
        hop = max(80, int(round(sr * 0.01)))  # 10ms = 100Hz
        while True:
            raw = wf.readframes(hop)
            if not raw:
                break
            samples = array("h")
            samples.frombytes(raw[: (len(raw) // 2) * 2])
            if not samples:
                continue
            pk = max(abs(s) for s in samples)
            raw_peaks.append(pk)

    if not raw_peaks:
        return "", dur

    norm_ref = max(max(raw_peaks), 3500)
    packed = bytes(
        min(255, max(0, int(round(((pk / norm_ref) ** 0.72) * 255.0))))
        for pk in raw_peaks
    )
    b64 = base64.b64encode(packed).decode("ascii")
    try:
        cache_file.write_text(b64, encoding="ascii")
    except OSError:
        pass
    return b64, dur


def _has_complete_weights(folder: Path) -> bool:
    if not folder.is_dir():
        return False
    snaps = folder / "snapshots"
    if not snaps.is_dir():
        return False
    for p in snaps.rglob("*"):
        if p.is_file() and p.suffix.lower() in {".safetensors", ".npz", ".bin"} and p.stat().st_size > 10 * 1024 * 1024:
            return True
    return False


def _find_cached_mlx_whisper_repo() -> str | None:
    """Return an actually downloaded local MLX Whisper repo ID, or None if missing/incomplete."""
    hub_dir = Path.home() / ".cache" / "huggingface" / "hub"
    for model_id in (
        "mlx-community/whisper-large-v3-mlx",
        "mlx-community/whisper-large-v3-turbo",
        "mlx-community/whisper-small-mlx",
        "mlx-community/whisper-tiny",
    ):
        folder = hub_dir / ("models--" + model_id.replace("/", "--"))
        if _has_complete_weights(folder):
            return model_id
    return None


def _pick_cached_mlx_whisper_repo() -> str:
    """Prefer already-cached local Whisper model so offline runs never hang downloading 3GB."""
    return _find_cached_mlx_whisper_repo() or "mlx-community/whisper-small-mlx"


_MODEL_INSTALL_LOCK = threading.Lock()
_MODEL_INSTALL_STATE: dict[str, Any] = {
    "status": "idle",
    "progress": 0,
    "stage": "",
    "error": "",
    "model_id": "mlx-community/whisper-small-mlx",
}


def get_asr_model_status() -> dict[str, Any]:
    """Check whether local Whisper runtime + weights are installed and ready for offline/fast transcription."""
    import importlib.util
    pkg_ok = importlib.util.find_spec("mlx_whisper") is not None
    cached_repo = _find_cached_mlx_whisper_repo()
    target_repo = cached_repo or "mlx-community/whisper-small-mlx"
    with _MODEL_INSTALL_LOCK:
        inst = dict(_MODEL_INSTALL_STATE)
    return {
        "ready": bool(pkg_ok and cached_repo),
        "package_installed": pkg_ok,
        "model_cached": bool(cached_repo),
        "model_id": target_repo,
        "installing": inst.get("status") == "running",
        "install_state": inst,
    }


def get_asr_model_install_status() -> dict[str, Any]:
    with _MODEL_INSTALL_LOCK:
        st = dict(_MODEL_INSTALL_STATE)
    st["model_status"] = get_asr_model_status()
    return st


def _probe_url_reachable(url: str, timeout_sec: float = 10.0) -> bool:
    try:
        req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
            return int(getattr(resp, "status", 200)) < 500
    except Exception:
        try:
            req = urllib.request.Request(url, method="GET", headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                return int(getattr(resp, "status", 200)) < 500
        except Exception:
            return False


def start_asr_model_install(model_id: str = "mlx-community/whisper-small-mlx") -> dict[str, Any]:
    """One-click installer for mlx-whisper + acoustic weights with automatic 10-15s official->mirror fallback."""
    with _MODEL_INSTALL_LOCK:
        if _MODEL_INSTALL_STATE.get("status") == "running":
            return dict(_MODEL_INSTALL_STATE)
        _MODEL_INSTALL_STATE.update({
            "status": "running",
            "progress": 5,
            "stage": "正在检查本地语音识别依赖...",
            "error": "",
            "model_id": model_id,
        })

    def _set(pct: int, stage: str, status: str = "running", error: str = "") -> None:
        with _MODEL_INSTALL_LOCK:
            _MODEL_INSTALL_STATE.update({
                "status": status,
                "progress": pct,
                "stage": stage,
                "error": error,
            })

    def _run_worker() -> None:
        try:
            import importlib.util
            if importlib.util.find_spec("mlx_whisper") is None:
                _set(12, "正在从 GitHub / PyPI 官方源拉取 mlx-whisper 依赖...")
                use_mirror_pip = not _probe_url_reachable("https://pypi.org/simple/mlx-whisper/", timeout_sec=10.0)
                if use_mirror_pip:
                    _set(22, "检测到官方网络无法连通，正在自动切换国内镜像源...")
                    time.sleep(0.4)
                    _set(28, "镜像源切换成功，正在从清华源安装 mlx-whisper...")
                    cmd = [
                        sys.executable, "-m", "pip", "install", "-U", "mlx-whisper",
                        "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
                        "--trusted-host", "pypi.tuna.tsinghua.edu.cn",
                    ]
                else:
                    cmd = [sys.executable, "-m", "pip", "install", "-U", "mlx-whisper"]
                proc = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
                if proc.returncode != 0 and not use_mirror_pip:
                    _set(26, "官方源拉取超时或受阻，正在切换国内镜像源重试...")
                    cmd_m = [
                        sys.executable, "-m", "pip", "install", "-U", "mlx-whisper",
                        "-i", "https://pypi.tuna.tsinghua.edu.cn/simple",
                        "--trusted-host", "pypi.tuna.tsinghua.edu.cn",
                    ]
                    proc = subprocess.run(cmd_m, capture_output=True, text=True, timeout=300)
                if proc.returncode != 0:
                    raise RuntimeError("依赖安装失败：" + (proc.stderr or proc.stdout or "未知网络错误")[-240:])

            if _find_cached_mlx_whisper_repo() is None:
                _set(45, "正在从 Hugging Face 官方源拉取 Whisper 声学模型...")
                hf_ok = _probe_url_reachable(f"https://huggingface.co/{model_id}", timeout_sec=12.0)
                env = os.environ.copy()
                if not hf_ok:
                    _set(55, "检测到 Hugging Face 官方网络无法连通，正在切换国内镜像源...")
                    env["HF_ENDPOINT"] = "https://hf-mirror.com"
                    _set(62, f"镜像源切换成功，正在从 hf-mirror 拉取 {model_id}...")
                else:
                    _set(60, f"正在从 Hugging Face 下载 {model_id}...")

                dl_code = (
                    "from huggingface_hub import snapshot_download; "
                    f"snapshot_download(repo_id='{model_id}')"
                )
                dl_proc = subprocess.run([sys.executable, "-c", dl_code], env=env, capture_output=True, text=True, timeout=900)
                if dl_proc.returncode != 0 and "HF_ENDPOINT" not in env:
                    _set(65, "官方下载中断，正在切换国内镜像源 (hf-mirror) 重新拉取...")
                    env["HF_ENDPOINT"] = "https://hf-mirror.com"
                    dl_proc = subprocess.run([sys.executable, "-c", dl_code], env=env, capture_output=True, text=True, timeout=900)
                if dl_proc.returncode != 0:
                    raise RuntimeError("模型下载失败：" + (dl_proc.stderr or dl_proc.stdout or "下载失败")[-240:])

            st = get_asr_model_status()
            if not st["ready"]:
                raise RuntimeError("安装流程结束但未检测到完整声学模型权重，请重试")
            _set(100, f"语音识别模型已就绪：{st['model_id']}", status="done")
        except Exception as exc:
            _set(100, "安装失败", status="error", error=str(exc))

    threading.Thread(target=_run_worker, daemon=True).start()
    return dict(_MODEL_INSTALL_STATE)


def _find_silence_chunks(
    rms: list[float],
    duration: float,
    min_chunk_sec: float = 18.0,
    max_chunk_sec: float = 28.0,
    valley_rms: float = 180.0,
) -> list[tuple[float, float]]:
    """Split >60s audio at natural silence valleys (>=0.36s) into 18-28s chunks, skipping pure silence."""
    if duration <= 60.0:
        return [(0.0, duration)]

    hop_sec = 0.02
    chunks: list[tuple[float, float]] = []
    cur_start = 0.0
    total_bins = len(rms)

    while cur_start < duration - 0.1:
        target_min = cur_start + min_chunk_sec
        target_max = min(duration, cur_start + max_chunk_sec)
        if target_max >= duration - 0.5:
            chunks.append((cur_start, duration))
            break

        lo_bin = min(total_bins - 1, int(target_min / hop_sec))
        hi_bin = min(total_bins - 1, int(target_max / hop_sec))
        best_cut: float | None = None
        run = 0
        best_run = 0
        for b in range(lo_bin, hi_bin + 1):
            if rms[b] < valley_rms:
                run += 1
                if run >= 18 and run > best_run:  # >=0.36s
                    best_run = run
                    best_cut = (b - run // 2) * hop_sec
            else:
                run = 0

        if best_cut is None:
            # Fallback to local energy minimum near target_max - 2s
            mid_lo = max(lo_bin, hi_bin - 150)
            sub = rms[mid_lo : hi_bin + 1]
            if sub:
                min_idx = sub.index(min(sub))
                best_cut = (mid_lo + min_idx) * hop_sec
            else:
                best_cut = target_max

        chunks.append((cur_start, best_cut))
        cur_start = best_cut

    # Filter pure silence chunks
    active: list[tuple[float, float]] = []
    for st, ed in chunks:
        b0 = max(0, int(st / hop_sec))
        b1 = min(total_bins, int(ed / hop_sec) + 1)
        seg = rms[b0:b1]
        if not seg:
            continue
        sorted_seg = sorted(seg)
        p95 = sorted_seg[int(0.95 * (len(sorted_seg) - 1))]
        if max(seg) < 150.0 and p95 < 80.0:
            continue
        active.append((st, ed))
    return active or [(0.0, duration)]


def _find_uncovered_vocal_gaps(
    rms: list[float],
    words: list[dict[str, Any]],
    span_st: float,
    span_ed: float,
    min_gap_sec: float = 1.8,
    active_rms: float = 300.0,
) -> list[tuple[float, float]]:
    """
    Detect vocal spans inside [span_st, span_ed] that have dense active speech energy in 20ms RMS
    but zero decoded Whisper tokens (e.g. premature <|endoftext|> triggered by long initial_prompt).
    """
    if not rms or span_ed <= span_st + min_gap_sec:
        return []
    b0 = max(0, int(span_st / 0.02))
    b1 = min(len(rms), int(math.ceil(span_ed / 0.02)))
    if b1 <= b0:
        return []
    n_bins = b1 - b0
    covered = [False] * n_bins
    for w in words:
        ws = float(w.get("start") or 0.0) - 0.25
        we = float(w.get("end") or ws + 0.05) + 0.25
        if we <= span_st or ws >= span_ed:
            continue
        i0 = max(0, int((ws - span_st) / 0.02))
        i1 = min(n_bins, int(math.ceil((we - span_st) / 0.02)))
        for k in range(i0, i1):
            covered[k] = True

    min_bins = max(10, int(round(min_gap_sec / 0.02)))
    gaps: list[tuple[float, float]] = []
    run_s: int | None = None
    for k in range(n_bins):
        if not covered[k]:
            if run_s is None:
                run_s = k
        elif run_s is not None:
            if (k - run_s) >= min_bins:
                seg_rms = rms[b0 + run_s : b0 + k]
                active_ratio = sum(1 for v in seg_rms if v > active_rms) / max(1, len(seg_rms))
                if active_ratio >= 0.30:
                    gaps.append((round(span_st + run_s * 0.02, 3), round(span_st + k * 0.02, 3)))
            run_s = None
    if run_s is not None and (n_bins - run_s) >= min_bins:
        seg_rms = rms[b0 + run_s : b0 + n_bins]
        active_ratio = sum(1 for v in seg_rms if v > active_rms) / max(1, len(seg_rms))
        if active_ratio >= 0.30:
            gaps.append((round(span_st + run_s * 0.02, 3), round(span_st + n_bins * 0.02, 3)))
    return gaps


def _run_whisper_gap_recovery(
    cfg: dict[str, Any],
    wav_path: Path,
    ffmpeg: str,
    repo: str,
    lang_arg: dict[str, Any],
    default_prompt: str,
    g_st: float,
    g_ed: float,
    tag: str,
    job_id: str = "",
) -> list[dict[str, Any]]:
    import mlx_whisper  # type: ignore
    import packaging

    scratch_dir = wav_path.parent
    gap_wav = scratch_dir / f"{wav_path.stem}_{tag}.wav"
    if job_id:
        packaging.register_inflight_artifact(cfg, job_id, gap_wav)
    subprocess.run(
        [ffmpeg, "-y", "-v", "error", "-ss", f"{g_st:.3f}", "-to", f"{g_ed:.3f}", "-i", str(wav_path), "-c", "copy", str(gap_wav)],
        capture_output=True,
        timeout=60,
    )
    recovered: list[dict[str, Any]] = []
    try:
        res = mlx_whisper.transcribe(
            str(gap_wav),
            path_or_hf_repo=repo,
            word_timestamps=True,
            condition_on_previous_text=False,
            initial_prompt=default_prompt,
            **lang_arg,
        )
        for seg in res.get("segments") or []:
            seg_txt = (seg.get("text") or "").strip()
            if _is_hallucination_text(seg_txt):
                continue
            words = seg.get("words") or []
            if not words and seg_txt:
                recovered.append({
                    "word": seg_txt,
                    "start": g_st + float(seg.get("start") or 0.0),
                    "end": g_st + float(seg.get("end") or 0.1),
                    "prob": 0.8,
                })
                continue
            for w in words:
                raw_wt = str(w.get("word") or "")
                wt = raw_wt.strip()
                if not wt or _is_hallucination_text(wt):
                    continue
                ws = g_st + float(w.get("start") or 0.0)
                we = g_st + float(w.get("end") or ws + 0.04)
                recovered.append({
                    "word": wt,
                    "start": ws,
                    "end": max(ws + 0.02, we),
                    "prob": float(w.get("probability") if w.get("probability") is not None else 0.88),
                    "space_before": bool(raw_wt[:1].isspace()),
                })
    finally:
        gap_wav.unlink(missing_ok=True)
    return recovered


def run_chunked_asr(
    cfg: dict[str, Any],
    wav_path: Path,
    rms: list[float],
    duration: float,
    initial_prompt: str = "",
    progress_cb: Any = None,
    output_language: str = "zh-Hans",
    cancel_check: Any = None,
    job_id: str = "",
    start_sec: float = 0.0,
    end_sec: float | None = None,
) -> list[dict[str, Any]]:
    """Run local Whisper word-level transcription with silence chunking, cancellation, crash manifest & stretched-word guard."""
    import mlx_whisper  # type: ignore
    import packaging

    repo = _pick_cached_mlx_whisper_repo()
    eff_start = max(0.0, min(duration, float(start_sec or 0.0)))
    eff_end = duration if end_sec is None else max(eff_start, min(duration, float(end_sec)))
    if eff_end <= eff_start + 0.05:
        return []
    if eff_start > 0.01 or eff_end < duration - 0.05:
        b0_win = max(0, int(eff_start / 0.02))
        b1_win = min(len(rms), int(math.ceil(eff_end / 0.02)))
        sub_rms = rms[b0_win:b1_win]
        rel_chunks = _find_silence_chunks(sub_rms, eff_end - eff_start)
        chunks = [(eff_start + a, min(eff_end, eff_start + b)) for a, b in rel_chunks]
    else:
        chunks = _find_silence_chunks(rms, duration)
    scratch_dir = wav_path.parent
    ffmpeg = resolve_ffmpeg_bin("ffmpeg")
    all_words: list[dict[str, Any]] = []
    lang_arg: dict[str, Any] = {} if output_language == "auto" else {"language": "zh"}
    default_prompt = (
        "繁體中文口播，請使用台灣標準繁體字並保留專有名詞。"
        if output_language == "zh-Hant"
        else ("Natural bilingual or English speech." if output_language == "auto" else "简体中文视频口播，保持自然断句。")
    )

    for ci, (st, ed) in enumerate(chunks):
        if cancel_check and cancel_check():
            raise RuntimeError("SUBTITLE_CANCELLED")
        if progress_cb:
            pct = 18 + int(44 * (ci / max(1, len(chunks))))
            progress_cb(pct, f"2/5 本地 Whisper 声学分段转写 ({ci + 1}/{len(chunks)} 段)...")

        if len(chunks) == 1 and st <= 0.01 and abs(ed - duration) < 0.2:
            chunk_wav = wav_path
        else:
            chunk_wav = scratch_dir / f"{wav_path.stem}_c{ci}.wav"
            if job_id:
                packaging.register_inflight_artifact(cfg, job_id, chunk_wav)
            subprocess.run(
                [ffmpeg, "-y", "-v", "error", "-ss", f"{st:.3f}", "-to", f"{ed:.3f}", "-i", str(wav_path), "-c", "copy", str(chunk_wav)],
                capture_output=True,
                timeout=60,
            )

        try:
            chunk_words: list[dict[str, Any]] = []
            res = mlx_whisper.transcribe(
                str(chunk_wav),
                path_or_hf_repo=repo,
                word_timestamps=True,
                condition_on_previous_text=False,
                initial_prompt=initial_prompt or default_prompt,
                **lang_arg,
            )

            for seg in res.get("segments") or []:
                seg_txt = (seg.get("text") or "").strip()
                if _is_hallucination_text(seg_txt):
                    continue
                words = seg.get("words") or []
                if not words and seg_txt:
                    chunk_words.append({
                        "word": seg_txt,
                        "start": st + float(seg.get("start") or 0.0),
                        "end": st + float(seg.get("end") or 0.1),
                        "prob": 0.8,
                    })
                    continue
                for w in words:
                    raw_wt = str(w.get("word") or "")
                    wt = raw_wt.strip()
                    if not wt or _is_hallucination_text(wt):
                        continue
                    ws = st + float(w.get("start") or 0.0)
                    we = st + float(w.get("end") or ws + 0.04)
                    prob = float(w.get("probability") if w.get("probability") is not None else 0.9)
                    if prob < 0.35 and len(wt) <= 2 and wt in ("拜拜", "嗯", "啊"):
                        continue
                    chunk_words.append({
                        "word": wt,
                        "start": ws,
                        "end": max(ws + 0.02, we),
                        "prob": prob,
                        "space_before": bool(raw_wt[:1].isspace()),
                    })

            # Speech-Coverage Gap Guard: if long jargon initial_prompt triggered premature <|endoftext|>,
            # immediately re-decode any dropped vocal span >= 1.8s using clean short default_prompt.
            dropped_gaps = _find_uncovered_vocal_gaps(rms, chunk_words, st, ed, min_gap_sec=1.8, active_rms=300.0)
            for gi, (gst, ged) in enumerate(dropped_gaps):
                if cancel_check and cancel_check():
                    raise RuntimeError("SUBTITLE_CANCELLED")
                r_st = max(st, gst - 0.15)
                r_ed = min(ed, ged + 0.15)
                rec = _run_whisper_gap_recovery(
                    cfg, wav_path, ffmpeg, repo, lang_arg, default_prompt, r_st, r_ed, f"gap{ci}_{gi}", job_id=job_id
                )
                for rw in rec:
                    mid_r = (float(rw["start"]) + float(rw["end"])) * 0.5
                    if not any(float(ew["start"]) - 0.06 <= mid_r <= float(ew["end"]) + 0.06 for ew in chunk_words):
                        chunk_words.append(rw)
            all_words.extend(chunk_words)
        finally:
            if chunk_wav != wav_path and chunk_wav.is_file():
                try:
                    chunk_wav.unlink(missing_ok=True)
                except OSError:
                    pass

    # Stretched-word guard: re-decode segments where a single token spans > 1.5s across speech energy,
    # strictly clamping sub_st to prior kept token end so we never re-capture the previous phrase.
    repaired_words: list[dict[str, Any]] = []
    for wi, w in enumerate(all_words):
        if cancel_check and cancel_check():
            raise RuntimeError("SUBTITLE_CANCELLED")
        prev_kept_end = float(repaired_words[-1]["end"]) if repaired_words else eff_start
        if (w["end"] - w["start"]) > 1.5 and len(re.sub(r"\W+", "", w["word"])) <= 3:
            b0 = max(0, int(max(w["start"], prev_kept_end) / 0.02))
            b1 = min(len(rms), int(w["end"] / 0.02))
            onset_bin = next((k for k in range(b0, b1) if rms[k] > 350.0), None)
            if onset_bin is not None:
                sub_st = max(prev_kept_end, onset_bin * 0.02 - 0.12)
                sub_ed = min(eff_end, w["end"] + 0.05)
                if sub_ed - sub_st >= 0.35:
                    sub_wav = scratch_dir / f"{wav_path.stem}_fix{wi}.wav"
                    if job_id:
                        packaging.register_inflight_artifact(cfg, job_id, sub_wav)
                    subprocess.run(
                        [ffmpeg, "-y", "-v", "error", "-ss", f"{sub_st:.3f}", "-to", f"{sub_ed:.3f}", "-i", str(wav_path), "-c", "copy", str(sub_wav)],
                        capture_output=True,
                        timeout=45,
                    )
                    try:
                        sub_res = mlx_whisper.transcribe(
                            str(sub_wav),
                            path_or_hf_repo=repo,
                            language="zh",
                            word_timestamps=True,
                            condition_on_previous_text=False,
                            initial_prompt=initial_prompt or "简体中文口播",
                        )
                        sub_tokens: list[dict[str, Any]] = []
                        for sseg in sub_res.get("segments") or []:
                            if _is_hallucination_text(sseg.get("text") or ""):
                                continue
                            for sw in sseg.get("words") or []:
                                raw_swt = str(sw.get("word") or "")
                                swt = raw_swt.strip()
                                if swt and not _is_hallucination_text(swt):
                                    tw_st = sub_st + float(sw.get("start") or 0.0)
                                    tw_ed = sub_st + float(sw.get("end") or 0.04)
                                    if (tw_st + tw_ed) * 0.5 < prev_kept_end - 0.02:
                                        continue
                                    sub_tokens.append({
                                        "word": swt,
                                        "start": max(prev_kept_end, tw_st),
                                        "end": max(prev_kept_end + 0.02, tw_ed),
                                        "prob": float(sw.get("probability") or 0.85),
                                        "space_before": bool(raw_swt[:1].isspace()),
                                    })
                        if len(sub_tokens) > 1:
                            repaired_words.extend(sub_tokens)
                            continue
                    finally:
                        sub_wav.unlink(missing_ok=True)
        repaired_words.append(w)

    repaired_words.sort(key=lambda x: (x["start"], x["end"]))

    # Lightweight consecutive-duplicate hallucination guard (6+ CJK chars repeating with overlap/tiny gap)
    if len(repaired_words) >= 6:
        cjk_pos: list[tuple[str, int]] = []
        for wi, w in enumerate(repaired_words):
            for ch in str(w.get("word") or ""):
                if "\u4e00" <= ch <= "\u9fff":
                    cjk_pos.append((ch, wi))
        cjk_str = "".join(x[0] for x in cjk_pos)
        drop_word_indices: set[int] = set()
        ci = 0
        nc = len(cjk_str)
        while ci + 6 <= nc:
            found_dup = False
            for win_len in (12, 10, 8, 6):
                if ci + win_len > nc:
                    continue
                pat = cjk_str[ci : ci + win_len]
                prev_at = cjk_str.find(pat, max(0, ci - win_len - 4), ci)
                if prev_at >= 0:
                    w_prev_end = float(repaired_words[cjk_pos[prev_at + win_len - 1][1]]["end"])
                    w_cur_start = float(repaired_words[cjk_pos[ci][1]]["start"])
                    if w_cur_start <= w_prev_end + 0.08:
                        p_prob = sum(float(repaired_words[cjk_pos[k][1]].get("prob", 0.9)) for k in range(prev_at, prev_at + win_len)) / win_len
                        c_prob = sum(float(repaired_words[cjk_pos[k][1]].get("prob", 0.9)) for k in range(ci, ci + win_len)) / win_len
                        kill_lo, kill_hi = (ci, ci + win_len) if c_prob <= p_prob else (prev_at, prev_at + win_len)
                        keep_words = {cjk_pos[k][1] for k in range(nc) if not (kill_lo <= k < kill_hi)}
                        for k in range(kill_lo, kill_hi):
                            wi_k = cjk_pos[k][1]
                            if wi_k not in keep_words:
                                drop_word_indices.add(wi_k)
                        ci += win_len
                        found_dup = True
                        break
            if not found_dup:
                ci += 1
        if drop_word_indices:
            repaired_words = [w for wi, w in enumerate(repaired_words) if wi not in drop_word_indices]

    # Final global speech-coverage safety pass across [eff_start, eff_end]
    global_gaps = _find_uncovered_vocal_gaps(rms, repaired_words, eff_start, eff_end, min_gap_sec=2.0, active_rms=320.0)
    if global_gaps:
        for gi, (gst, ged) in enumerate(global_gaps):
            if cancel_check and cancel_check():
                raise RuntimeError("SUBTITLE_CANCELLED")
            r_st = max(eff_start, gst - 0.15)
            r_ed = min(eff_end, ged + 0.15)
            rec = _run_whisper_gap_recovery(
                cfg, wav_path, ffmpeg, repo, lang_arg, default_prompt, r_st, r_ed, f"ggap{gi}", job_id=job_id
            )
            for rw in rec:
                mid_r = (float(rw["start"]) + float(rw["end"])) * 0.5
                if not any(float(ew["start"]) - 0.06 <= mid_r <= float(ew["end"]) + 0.06 for ew in repaired_words):
                    repaired_words.append(rw)
        repaired_words.sort(key=lambda x: (x["start"], x["end"]))

    return repaired_words


def _map_script_terminology_onto_words(
    words: list[dict[str, Any]],
    script_text: str,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """
    Align Whisper token characters against reference script to fix homophones, multi-word
    English/tech terms (e.g. 'webcoding' -> 'vibe coding', 'HFms' -> 'HyperFrames'), @mentions,
    dotted identifiers ('Three.js'), and Traditional variants using Anchor-Bridge coalescing,
    while projecting script clause/enumeration breaks onto word tokens and honoring 配音绝对优先.
    """
    if not words or not script_text.strip():
        return words, []

    words = _coalesce_and_tokenize_words(words, script_text)
    if not words:
        return [], []

    w_chars: list[tuple[str, int]] = []  # (char, word_idx)
    for wi, w in enumerate(words):
        raw_w = str(w["word"] or "")
        # Keep '.' only when sandwiched between alphanumerics (Three.js, 2.0, Rec.709)
        clean = re.sub(r"[\s，。！？、；：（）《》“”「」『』【】—…·,!?;:/-]+", "", raw_w)
        clean = re.sub(r"(?<![A-Za-z0-9])\.+|\.+(?![A-Za-z0-9])", "", clean)
        for ch in clean:
            w_chars.append((ch, wi))
    if not w_chars:
        return words, []

    w_raw = "".join(c[0] for c in w_chars)
    body_script = _strip_outline_headings(script_text)
    s_src = _trad_to_simp(body_script)

    # Build cleaned script string while remembering ASCII word spaces & clause/enum breaks
    s_clean_list: list[str] = []
    s_space_before: list[bool] = []
    s_break_after: list[str] = []  # "" | "enum" | "clause"
    pending_space = False
    n_src = len(s_src)
    for si, ch in enumerate(s_src):
        if ch in "，。！？；：\n!?;":
            if s_break_after:
                s_break_after[-1] = "clause"
            pending_space = False
            continue
        if ch in "、/":
            if s_break_after and s_break_after[-1] != "clause":
                s_break_after[-1] = "enum"
            pending_space = True
            continue
        if ch in "（）《》“”「」『』【】—…·,:-~～":
            pending_space = False
            continue
        if ch == ".":
            prev_an = si > 0 and s_src[si - 1].isascii() and s_src[si - 1].isalnum()
            next_an = si + 1 < n_src and s_src[si + 1].isascii() and s_src[si + 1].isalnum()
            if not (prev_an and next_an):
                if s_break_after and not (si + 1 < n_src and s_src[si + 1] in " \t"):
                    s_break_after[-1] = "clause"
                elif s_break_after:
                    s_break_after[-1] = "clause"
                pending_space = False
                continue
        if ch.isspace():
            pending_space = True
            continue
        prev_is_ascii = bool(s_clean_list and s_clean_list[-1].isascii() and (s_clean_list[-1].isalnum() or s_clean_list[-1] == "."))
        cur_is_ascii = bool(ch.isascii() and (ch.isalnum() or ch == "."))
        s_space_before.append(bool(pending_space and prev_is_ascii and cur_is_ascii))
        s_clean_list.append(ch)
        s_break_after.append("")
        pending_space = False

    s_clean = "".join(s_clean_list)
    if not s_clean:
        return words, []

    def _slice_script(sj0: int, sj1: int) -> str:
        buf: list[str] = []
        for idx in range(sj0, sj1):
            if idx > sj0 and s_space_before[idx]:
                buf.append(" ")
            buf.append(s_clean[idx])
        return "".join(buf)

    w_norm, w_spans = _normalize_with_index_map(w_raw)
    s_norm, s_spans = _normalize_with_index_map(s_clean)

    sm = difflib.SequenceMatcher(None, w_norm, s_norm, autojunk=False)
    opcodes = sm.get_opcodes()
    corrected_chars = [c[0] for c in w_chars]
    char_script_idx: list[int | None] = [None] * len(w_chars)
    corrections: list[dict[str, str]] = []

    def _apply_span_repl(wi0: int, wi1: int, sj0: int, sj1: int) -> None:
        if wi1 <= wi0 or sj1 <= sj0:
            return
        orig = "".join(corrected_chars[wi0:wi1])
        repl = _slice_script(sj0, sj1)
        if not orig:
            return
        if orig != repl:
            if len(repl) == (wi1 - wi0) and " " not in repl:
                for k in range(wi1 - wi0):
                    corrected_chars[wi0 + k] = repl[k]
            else:
                corrected_chars[wi0] = repl
                for k in range(wi0 + 1, wi1):
                    corrected_chars[k] = ""
            corrections.append({"from": orig, "to": repl})
        # Map end of replaced span to end of script span so script_break attaches cleanly
        char_script_idx[wi0] = sj0
        char_script_idx[wi1 - 1] = sj1 - 1

    # Local-Density Verbatim Gate: identify contiguous opcodes that actually match the script verbatim.
    # Ad-libbed / outline-only speech outside verified verbatim clusters is NEVER overwritten by script text.
    verbatim_op_indices: set[int] = set()
    n_ops = len(opcodes)
    eq_indices = [k for k, op in enumerate(opcodes) if op[0] == "equal" and (op[2] - op[1]) >= 2]
    if eq_indices:
        clusters: list[list[int]] = [[eq_indices[0]]]
        for ek in eq_indices[1:]:
            prev_ek = clusters[-1][-1]
            w_gap = opcodes[ek][1] - opcodes[prev_ek][2]
            s_gap = opcodes[ek][3] - opcodes[prev_ek][4]
            if w_gap <= 14 and s_gap <= 22:
                clusters[-1].append(ek)
            else:
                clusters.append([ek])
        for cl in clusters:
            lo_op = cl[0]
            hi_op = cl[-1]
            w_span = max(1, opcodes[hi_op][2] - opcodes[lo_op][1])
            s_span = max(1, opcodes[hi_op][4] - opcodes[lo_op][3])
            matched_chars = sum(opcodes[k][2] - opcodes[k][1] for k in cl)
            is_verbatim = (
                (matched_chars >= 10 and (matched_chars / w_span) >= 0.42 and s_span <= w_span * 2.2 + 8)
                or (len(w_norm) <= 32 and (matched_chars / max(1, len(w_norm))) >= 0.42)
            )
            if is_verbatim:
                for k in range(lo_op, hi_op + 1):
                    verbatim_op_indices.add(k)
                if lo_op > 0 and opcodes[lo_op - 1][0] != "equal":
                    op_p = opcodes[lo_op - 1]
                    if (op_p[2] - op_p[1]) <= 12 and (op_p[4] - op_p[3]) <= 18:
                        verbatim_op_indices.add(lo_op - 1)
                if hi_op + 1 < n_ops and opcodes[hi_op + 1][0] != "equal":
                    op_n = opcodes[hi_op + 1]
                    if (op_n[2] - op_n[1]) <= 12 and (op_n[4] - op_n[3]) <= 18:
                        verbatim_op_indices.add(hi_op + 1)

    # Pass 1: exact alias-normalized equal spans inside VERBATIM clusters only.
    # Coalesce fragments sharing the exact same multi-char alias w_span (e.g. RAC709 -> Rec + '.' + 709 => Rec.709).
    p1_merged: dict[tuple[int, int], tuple[int, int]] = {}
    for op_idx, (tag, i1, i2, j1, j2) in enumerate(opcodes):
        if tag != "equal" or op_idx not in verbatim_op_indices:
            continue
        k = 0
        n_eq = i2 - i1
        while k < n_eq:
            w0, w1 = w_spans[i1 + k]
            step = 1
            while k + step < n_eq and w_spans[i1 + k + step] == (w0, w1):
                step += 1
            s0 = s_spans[j1 + k][0]
            s1 = s_spans[j1 + k + step - 1][1]
            prev = p1_merged.get((w0, w1))
            if prev is not None and s0 <= prev[1] + 2:
                p1_merged[(w0, w1)] = (min(prev[0], s0), max(prev[1], s1))
            elif prev is None:
                p1_merged[(w0, w1)] = (s0, s1)
            k += step

    for (w0, w1), (s0, s1) in p1_merged.items():
        for cp in range(w0, w1):
            char_script_idx[cp] = min(s1 - 1, s0 + (cp - w0))
        orig_piece = w_raw[w0:w1]
        repl_piece = _slice_script(s0, s1)
        if orig_piece != repl_piece:
            # Never downgrade uppercase short tech acronyms (e.g. AI -> Ai, AE -> ae)
            if orig_piece.lower() == repl_piece.lower() and orig_piece.isupper() and len(orig_piece) <= 5:
                continue
            _apply_span_repl(w0, w1, s0, s1)

    # Pass 2: Anchor-Bridge Coalescing ONLY inside verified verbatim clusters
    def _is_strong_anchor(op_i: int) -> bool:
        if op_i not in verbatim_op_indices:
            return False
        t, i1, i2, j1, j2 = opcodes[op_i]
        if t != "equal":
            return False
        seg_w = w_norm[i1:i2]
        cjk_len = sum(1 for ch in seg_w if "\u4e00" <= ch <= "\u9fff")
        return cjk_len >= 2 or len(seg_w) >= 5

    idx = 0
    while idx < n_ops:
        if idx not in verbatim_op_indices or _is_strong_anchor(idx):
            idx += 1
            continue
        blk_start = idx
        while idx < n_ops and idx in verbatim_op_indices and not _is_strong_anchor(idx):
            idx += 1
        blk_end = idx
        has_diff = any(opcodes[m][0] != "equal" for m in range(blk_start, blk_end))
        if not has_diff:
            continue
        prev_strong = blk_start > 0 and _is_strong_anchor(blk_start - 1)
        next_strong = blk_end < n_ops and _is_strong_anchor(blk_end)
        if not (prev_strong or next_strong):
            continue
        if not (prev_strong and next_strong):
            if blk_start == 0 and next_strong:
                if (opcodes[blk_end][2] - opcodes[blk_end][1]) < 3:
                    continue
            elif blk_end == n_ops and prev_strong:
                if (opcodes[blk_start - 1][2] - opcodes[blk_start - 1][1]) < 3:
                    continue
            else:
                continue

        i1_all = opcodes[blk_start][1]
        i2_all = opcodes[blk_end - 1][2]
        j1_all = opcodes[blk_start][3]
        j2_all = opcodes[blk_end - 1][4]
        if i2_all <= i1_all or j2_all <= j1_all:
            continue

        wi0 = w_spans[i1_all][0]
        wi1 = w_spans[i2_all - 1][1]
        sj0 = s_spans[j1_all][0]
        sj1 = s_spans[j2_all - 1][1]
        orig_seg = w_raw[wi0:wi1]
        repl_seg = _slice_script(sj0, sj1)
        is_latin_term = bool(re.search(r"[A-Za-z0-9@]", orig_seg + repl_seg))
        if is_latin_term:
            while wi0 > 0 and w_raw[wi0 - 1].isascii() and (w_raw[wi0 - 1].isalnum() or w_raw[wi0 - 1] == "."):
                wi0 -= 1
                if sj0 > 0 and s_clean[sj0 - 1].isascii() and (s_clean[sj0 - 1].isalnum() or s_clean[sj0 - 1] == "."):
                    sj0 -= 1
            while wi1 < len(w_raw) and w_raw[wi1].isascii() and (w_raw[wi1].isalnum() or w_raw[wi1] == "."):
                wi1 += 1
                if sj1 < len(s_clean) and s_clean[sj1].isascii() and (s_clean[sj1].isalnum() or s_clean[sj1] == "."):
                    sj1 += 1
            orig_seg = w_raw[wi0:wi1]
            repl_seg = _slice_script(sj0, sj1)

        w_len = wi1 - wi0
        s_len = sj1 - sj0
        w_cjk = sum(1 for c in orig_seg if "\u4e00" <= c <= "\u9fff")
        s_cjk = sum(1 for c in repl_seg if "\u4e00" <= c <= "\u9fff")
        if is_latin_term:
            # Strict Anti-Overwrite Gate:
            # 1) Both sides predominantly Latin/symbol/digit (e.g. webcoding -> vibe coding, HFms -> HyperFrames)
            # 2) Short CJK phonetic alias for a pure non-CJK symbol/term (e.g. 艾特 -> @)
            both_latin = (w_cjk <= 2 and s_cjk <= 2 and 1 <= w_len <= 24 and 1 <= s_len <= 28 and abs(w_len - s_len) <= 12)
            cjk_to_sym = (w_cjk <= 3 and s_cjk == 0 and 1 <= len(repl_seg) <= 12 and prev_strong and next_strong)
            if both_latin or cjk_to_sym:
                if orig_seg.lower() == repl_seg.lower() and orig_seg.isupper() and len(orig_seg) <= 5:
                    continue
                _apply_span_repl(wi0, wi1, sj0, sj1)
        else:
            # Pure Chinese: ONLY fix isolated 1-char homophones; never rewrite spoken phrases or particles
            _FUNC_KEEP = "了啦呢啊吗吧呀哦诶的得地就则很都也还再又更最新旧大小他她它这那在把被给从到向和与跟或而但可要能会想说做用看去来有没不是"
            if (
                w_len == 1
                and s_len == 1
                and prev_strong
                and next_strong
                and orig_seg not in _FUNC_KEEP
                and repl_seg not in _FUNC_KEEP
            ):
                _apply_span_repl(wi0, wi1, sj0, sj1)

    per_word: list[list[str]] = [[] for _ in words]
    word_touched: list[bool] = [False for _ in words]
    word_first_script_idx: list[int | None] = [None] * len(words)
    word_last_script_idx: list[int | None] = [None] * len(words)
    for idx_c, (_, wi) in enumerate(w_chars):
        word_touched[wi] = True
        if corrected_chars[idx_c]:
            per_word[wi].append(corrected_chars[idx_c])
        if char_script_idx[idx_c] is not None:
            if word_first_script_idx[wi] is None:
                word_first_script_idx[wi] = char_script_idx[idx_c]
            word_last_script_idx[wi] = char_script_idx[idx_c]

    out_words: list[dict[str, Any]] = []
    for wi, w in enumerate(words):
        txt = "".join(per_word[wi])
        s_idx = word_last_script_idx[wi]
        sb_tag = str(w.get("script_break") or "")
        if s_idx is not None and 0 <= s_idx < len(s_break_after) and s_break_after[s_idx]:
            next_s_idx = word_first_script_idx[wi + 1] if (wi + 1) < len(words) else None
            aligned_across = (wi == len(words) - 1) or (
                next_s_idx is not None and 0 < (next_s_idx - s_idx) <= 5
            )
            if aligned_across and sb_tag != "clause":
                sb_tag = s_break_after[s_idx]
        if word_touched[wi] and not txt:
            if out_words:
                out_words[-1]["end"] = max(out_words[-1]["end"], w["end"])
                if sb_tag and out_words[-1].get("script_break") != "clause":
                    out_words[-1]["script_break"] = sb_tag
            continue
        punct = "".join(re.findall(r"[，。！？、；：,!?;:]", str(w["word"] or "")))
        nw = dict(w)
        nw["word"] = _trad_to_simp((txt or str(w["word"] or ""))) + punct
        nw["script_break"] = sb_tag
        out_words.append(nw)

    # Re-tokenize once more so multi-word replacements like 'vibe coding' / 'HyperFrames Studio' are cleanly split
    out_words = _coalesce_and_tokenize_words(out_words, script_text)
    return out_words, corrections


_CORE_CJK_COMPOUNDS = frozenset({
    "视频", "引擎", "前端", "动画", "渲染", "演示", "下载", "安装", "装包", "框架",
    "组件", "软件", "工具", "技术", "审美", "现代", "开源", "协议", "商用", "许可",
    "门槛", "桌面", "程序", "管理", "系统", "订阅", "积分", "模型", "画面", "素材",
    "网页", "浏览", "览器", "智能", "能体", "剪辑", "字幕", "时间", "代码", "方式",
    "方法", "操作", "体感", "区别", "复杂", "需求", "公开", "企业", "创作", "制作",
    "配合", "官方", "官网", "更新", "体验", "数字", "字人", "公司", "开发", "研究",
    "专注", "创意", "表达", "自然", "语言", "驱动", "编程", "传统", "生成", "流行",
})

_CLAUSE_GOOD_RIGHT_STARTERS = (
    "基于", "把", "从", "下载", "通过", "借助", "绕开", "直接", "用", "来", "或者",
    "比如", "也就", "相当", "当然", "同时", "并且", "可以", "可能", "需要", "应该",
    "因为", "所以", "但是", "虽然", "如果", "只要", "直到", "哪怕", "即使", "不过",
    "然后", "接着", "另外", "而且", "还是", "也是", "则是", "就是",
)


def _build_cjk_bigrams(script_text: str) -> set[str]:
    bigrams: set[str] = set(_CORE_CJK_COMPOUNDS)
    if not script_text:
        return bigrams
    freq: dict[str, int] = {}
    for chunk in re.findall(r"[\u4e00-\u9fff]{2,}", _trad_to_simp(script_text)):
        for idx in range(len(chunk) - 1):
            bg = chunk[idx : idx + 2]
            freq[bg] = freq.get(bg, 0) + 1
    for bg, cnt in freq.items():
        if cnt >= 2:
            bigrams.add(bg)
    return bigrams


def segment_words_into_edus(
    words: list[dict[str, Any]],
    rms: list[float],
    soft_max_chars: int = 14,
    hard_max_chars: int = 18,
    script_text: str = "",
) -> list[dict[str, Any]]:
    """
    Visual-width, script-break & disyllabic-safe EDU segmentation:
    Stage A (acoustic + script clause/enum + anti-orphan lookahead + smart backtrack)
    -> Stage B (strict 4-category whitelist merge, never across clause breaks)
    -> Stage C (anti-orphan tail merger).
    """
    if not words:
        return []

    cjk_bigrams = _build_cjk_bigrams(script_text)
    soft_cjk = float(soft_max_chars)
    hard_cjk = float(hard_max_chars)

    def _has_silence_between(t1: float, t2: float) -> bool:
        if t2 - t1 >= 0.12:
            return True
        if not rms or t2 <= t1:
            return False
        b0 = max(0, int(t1 / 0.02))
        b1 = min(len(rms), int(t2 / 0.02) + 1)
        low_bins = sum(1 for k in range(b0, b1) if rms[k] < 180.0)
        return low_bins >= 2

    def _tok_has_sentence_punct(raw_tok: str) -> bool:
        rt = (raw_tok or "").strip()
        if not rt:
            return False
        if re.search(r"[，。！？；：,!?;:]$", rt):
            return True
        if re.search(r"[、]$", rt):
            return True
        if rt.endswith(".") and not re.search(r"[A-Za-z0-9]\.[A-Za-z0-9]", rt):
            return True
        return False

    def _join_tokens_text(toks: list[dict[str, Any]]) -> str:
        acc = ""
        for tk in toks:
            acc = _join_sub_tokens(acc, str(tk.get("clean") or ""))
        return strip_cn_punct(acc)

    def _choose_backtrack_cut(buf: list[dict[str, Any]]) -> int:
        """Pick best split index k (1..len(buf)) avoiding CJK compound splits & tiny orphans."""
        n_b = len(buf)
        if n_b <= 1:
            return n_b
        best_k = n_b
        best_score = -1e9
        for k in range(1, n_b + 1):
            left_txt = _join_tokens_text(buf[:k])
            left_vlen = visual_cjk_len(left_txt)
            if left_vlen < 5.0 and k < n_b:
                continue
            prev_tk = buf[k - 1]
            prev_clean = str(prev_tk.get("clean") or "")
            score = 0.0
            if prev_tk.get("script_break") == "enum":
                score += 4.5
            elif prev_tk.get("script_break") == "clause":
                score += 6.0
            if k < n_b:
                nxt_tk = buf[k]
                nxt_clean = str(nxt_tk.get("clean") or "")
                gap = max(0.0, float(nxt_tk["start"]) - float(prev_tk["end"]))
                score += min(3.0, gap * 25.0)
                if any(nxt_clean.startswith(st) for st in _CLAUSE_GOOD_RIGHT_STARTERS):
                    score += 2.6
                if prev_clean and prev_clean[-1] in "的了后时是为做与和及在从":
                    score += 1.6
                # Strongly penalize splitting inside a CJK disyllabic compound word
                if prev_clean and nxt_clean and (prev_clean[-1] + nxt_clean[0]) in cjk_bigrams:
                    score -= 7.5
                # Prefer cutting closer to right half so left cue stays balanced (8..15 CJK units)
                if left_vlen > hard_cjk:
                    score -= (left_vlen - hard_cjk) * 3.0
                else:
                    score += 0.12 * left_vlen
                # Avoid tiny trailing remnant pushed to next line
                right_vlen = visual_cjk_len(_join_tokens_text(buf[k:]))
                if right_vlen < 2.0:
                    score -= 2.0
            else:
                # Current end boundary (default)
                score += 0.08 * left_vlen
                if left_vlen > hard_cjk:
                    score -= (left_vlen - hard_cjk) * 3.5
            if score > best_score:
                best_score = score
                best_k = k
        return best_k

    # Stage A: Split into minimal Elementary Discourse Units (EDUs)
    edus: list[dict[str, Any]] = []
    cur_tokens: list[dict[str, Any]] = []
    cur_text = ""

    n_words = len(words)
    for wi, w in enumerate(words):
        raw_tok = str(w.get("word") or "")
        sb_tag = str(w.get("script_break") or "")
        has_punct_end = _tok_has_sentence_punct(raw_tok) or (sb_tag == "clause")
        clean_tok = strip_cn_punct(raw_tok)
        if not clean_tok:
            if cur_tokens and has_punct_end:
                edus.append({"text": cur_text, "tokens": cur_tokens, "punct_end": True})
                cur_tokens = []
                cur_text = ""
            continue

        if cur_tokens:
            prev_end = float(cur_tokens[-1]["end"])
            prev_clean_tok = str(cur_tokens[-1].get("clean") or "")
            gap_cur = float(w["start"]) - prev_end
            forms_cjk_compound = bool(
                prev_clean_tok and clean_tok
                and "\u4e00" <= prev_clean_tok[-1] <= "\u9fff"
                and "\u4e00" <= clean_tok[0] <= "\u9fff"
                and (prev_clean_tok[-1] + clean_tok[0]) in cjk_bigrams
                and gap_cur < 0.75
            )
            cand_text = _join_sub_tokens(cur_text, clean_tok)
            cand_vlen = visual_cjk_len(cand_text)
            force_split = False

            if (not forms_cjk_compound) and _has_silence_between(prev_end, float(w["start"])):
                force_split = True
            elif (not forms_cjk_compound) and any(clean_tok.startswith(kw) for kw in _SYNTACTIC_SPLIT_BEFORE) and visual_cjk_len(cur_text) >= 3.5:
                force_split = True

            if force_split:
                edus.append({"text": cur_text, "tokens": cur_tokens, "punct_end": False})
                cur_tokens = []
                cur_text = ""
            elif cand_vlen > hard_cjk:
                # Anti-orphan lookahead: if clause ends within <= 2.2 CJK units and fits in 19.8, keep together
                look_tail_vlen = 0.0
                look_ends_cleanly = False
                prev_look_end = prev_end
                for lw in range(wi, min(n_words, wi + 3)):
                    lw_obj = words[lw]
                    lw_clean = strip_cn_punct(str(lw_obj.get("word") or ""))
                    if not lw_clean:
                        look_ends_cleanly = True
                        break
                    if lw > wi and _has_silence_between(prev_look_end, float(lw_obj["start"])):
                        look_ends_cleanly = True
                        break
                    if lw > wi and any(lw_clean.startswith(kw) for kw in _SYNTACTIC_SPLIT_BEFORE):
                        look_ends_cleanly = True
                        break
                    look_tail_vlen += visual_cjk_len(lw_clean)
                    prev_look_end = float(lw_obj["end"])
                    if _tok_has_sentence_punct(str(lw_obj.get("word") or "")) or lw_obj.get("script_break") in ("clause", "enum") or lw == n_words - 1:
                        look_ends_cleanly = True
                        break

                if look_ends_cleanly and look_tail_vlen <= 2.2 and (visual_cjk_len(cur_text) + look_tail_vlen) <= 19.8:
                    pass
                else:
                    cut_k = _choose_backtrack_cut(cur_tokens)
                    if cut_k == len(cur_tokens) and cur_tokens:
                        # Avoid splitting inside a CJK compound between cur_tokens[-1] and clean_tok
                        last_c = str(cur_tokens[-1].get("clean") or "")
                        if last_c and clean_tok and (last_c[-1] + clean_tok[0]) in cjk_bigrams and len(cur_tokens) >= 3:
                            alt_k = _choose_backtrack_cut(cur_tokens[:-1])
                            cut_k = max(1, alt_k)
                    left_part = cur_tokens[:cut_k]
                    rem_part = cur_tokens[cut_k:]
                    if left_part:
                        edus.append({"text": _join_tokens_text(left_part), "tokens": left_part, "punct_end": False})
                    cur_tokens = list(rem_part)
                    cur_text = _join_tokens_text(cur_tokens)

        tok_copy = dict(w)
        tok_copy["clean"] = clean_tok
        cur_tokens.append(tok_copy)
        cur_text = strip_cn_punct(_join_sub_tokens(cur_text, clean_tok))

        # Split on clause punct, long enumeration break, or trailing time phrase ('的话'/'之后'/'之前')
        is_enum_break = (sb_tag == "enum" and visual_cjk_len(cur_text) >= 6.5)
        is_time_suffix = any(cur_text.endswith(suf) for suf in ("的话", "之后", "之前")) and visual_cjk_len(cur_text) >= 5.0
        if has_punct_end or is_enum_break or is_time_suffix:
            edus.append({"text": cur_text, "tokens": cur_tokens, "punct_end": True})
            cur_tokens = []
            cur_text = ""

    if cur_tokens:
        edus.append({"text": cur_text, "tokens": cur_tokens, "punct_end": False})

    # Stage B: 4-category strict inline space whitelist merge (NEVER across clause punct_end except starters/labels)
    merged: list[dict[str, Any]] = []
    i = 0
    while i < len(edus):
        cur = edus[i]
        if i + 1 < len(edus):
            nxt = edus[i + 1]
            t1, t2 = cur["text"], nxt["text"]
            v1, v2 = visual_cjk_len(t1), visual_cjk_len(t2)
            gap = float(nxt["tokens"][0]["start"]) - float(cur["tokens"][-1]["end"])
            comb_vlen = v1 + v2 + 0.3
            allow_cat = ""

            # Cat 1: Discourse starter (1-2 chars) + single short clause
            if t1 in _DISCOURSE_STARTERS and comb_vlen <= soft_cjk and gap < 0.28:
                allow_cat = "discourse"
            # Cat 2: Short label prefix
            elif t1 in _LABEL_PREFIXES and comb_vlen <= 15.0 and gap < 0.28:
                allow_cat = "label"
            # Cat 3: Balanced short parallel enumeration without clause boundary
            elif (not cur.get("punct_end")) and 2.0 <= v1 <= 6.0 and 2.0 <= v2 <= 6.0 and comb_vlen <= 12.5 and gap < 0.14:
                allow_cat = "enum"
            # Cat 4: Ultra-short continuous phrase without real pause or clause boundary
            elif (not cur.get("punct_end")) and comb_vlen <= 12.0 and gap < 0.08 and not (len(t1) == len(t2) and len(t1) in (5, 7)):
                allow_cat = "compact"

            if allow_cat:
                is_compound_join = bool(t1 and t2 and (t1[-1] + t2[0]) in cjk_bigrams)
                if is_compound_join or (gap < 0.04 and not cur.get("punct_end") and allow_cat == "compact"):
                    joined = strip_cn_punct(_join_sub_tokens(t1, t2))
                    sc_tag = "none"
                else:
                    joined = strip_cn_punct(f"{t1} {t2}")
                    sc_tag = allow_cat
                merged.append({
                    "text": joined,
                    "tokens": cur["tokens"] + nxt["tokens"],
                    "punct_end": bool(nxt.get("punct_end")),
                    "space_cat": sc_tag,
                })
                i += 2
                continue

        merged.append({
            "text": cur["text"],
            "tokens": cur["tokens"],
            "punct_end": bool(cur.get("punct_end")),
            "space_cat": "none",
        })
        i += 1

    # Stage C: Anti-orphan post-pass (absorb 1-2 CJK char tail orphans back onto their syntactic parent)
    cleaned_merged: list[dict[str, Any]] = []
    idx_m = 0
    while idx_m < len(merged):
        item = merged[idx_m]
        txt_m = str(item.get("text") or "").strip()
        vlen_m = visual_cjk_len(txt_m)
        if vlen_m <= 2.1 and txt_m not in _DISCOURSE_STARTERS and cleaned_merged:
            prev_item = cleaned_merged[-1]
            prev_txt = str(prev_item.get("text") or "")
            gap_prev = float(item["tokens"][0]["start"]) - float(prev_item["tokens"][-1]["end"])
            forms_compound = bool(prev_txt and txt_m and (prev_txt[-1] + txt_m[0]) in cjk_bigrams)
            can_merge_prev = (
                gap_prev <= (0.75 if forms_compound else 0.30)
                and (visual_cjk_len(prev_txt) + vlen_m) <= 20.5
                and (forms_compound or not prev_item.get("punct_end"))
            )
            if can_merge_prev:
                merged_txt = strip_cn_punct(_join_sub_tokens(prev_txt, txt_m))
                prev_item["text"] = merged_txt
                prev_item["tokens"] = prev_item["tokens"] + item["tokens"]
                prev_item["punct_end"] = bool(item.get("punct_end"))
                idx_m += 1
                continue
        cleaned_merged.append(item)
        idx_m += 1

    # Build cues
    cues: list[dict[str, Any]] = []
    for idx, item in enumerate(cleaned_merged, 1):
        txt = strip_cn_punct(item["text"])
        if not txt or _is_hallucination_text(txt):
            continue
        toks = item["tokens"]
        cues.append({
            "id": f"sub_{idx}_{uuid.uuid4().hex[:6]}",
            "start": float(toks[0]["start"]),
            "end": float(toks[-1]["end"]),
            "text": txt,
            "mode": "raw",
            "has_internal_space": " " in txt,
            "space_whitelist_cat": item.get("space_cat", "none"),
            "words": [
                {"word": tk.get("clean") or strip_cn_punct(tk["word"]), "start": tk["start"], "end": tk["end"]}
                for tk in toks
            ],
        })
    return cues


def calibrate_cues_to_waveform(
    cues: list[dict[str, Any]],
    rms: list[float],
    duration: float,
    fps: float = 30.0,
    cont_shift: float = 0.0,
    valley_rms: float = 160.0,
    onset_rms: float = 300.0,
    dip_snap: bool = True,
    tail_pad_sec: float | None = None,
    onset_bias_sec: float | None = None,
    cfg: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Apply Opening-Cue Guard, Silence-Valley-First, Continuous dip_snap (0ms base shift), acoustic tail-follow & frame-grid lock."""
    if not cues or not rms:
        return cues

    learned = load_learned_subtitle_rules(cfg) if cfg is not None else {}
    eff_onset_bias = float(onset_bias_sec if onset_bias_sec is not None else learned.get("onset_bias_sec", 0.0))
    eff_tail_pad = float(tail_pad_sec if tail_pad_sec is not None else learned.get("tail_pad_sec", 0.10))
    eff_shift = max(-0.18, min(0.18, float(cont_shift) + eff_onset_bias))

    max_duration = max(duration, len(rms) * 0.02)
    max_frames = max(1, int(round(max_duration * fps)))
    lead_sec = 1.0 / max(1.0, fps)

    calibrated: list[dict[str, Any]] = []
    for idx, cue in enumerate(cues):
        rst = float(cue.get("start") or 0.0)
        red = float(cue.get("end") or rst + 0.4)
        st = max(0.0, min(max_duration, rst + eff_shift))
        ed = max(0.0, min(max_duration, red + eff_shift))
        mode = "continuous_dip"
        snapped = False

        # Opening-Cue Guard
        if idx == 0 and rst <= 0.05:
            for k in range(0, min(len(rms) - 1, 10)):
                if rms[k] > onset_rms:
                    st = max(0.0, k * 0.02 - lead_sec)
                    mode = "opening_guard"
                    snapped = True
                    break

        # Silence-Valley-First (spans full cue length so long multi-second silences still snap to actual vocal onset)
        if not snapped:
            lo = max(0, int(round((rst - 0.15) * 50)))
            max_search_bin = min(len(rms) - 3, int(round((red - 0.16) * 50)))
            rst_bin = min(len(rms) - 1, max(0, int(round(rst * 50))))
            hi_initial = min(max_search_bin, max(lo + 4, int(round((rst + 0.90) * 50))))
            valley_start: int | None = None
            valley_end: int | None = None
            run = 0
            scan_limit = max_search_bin if (rst_bin < len(rms) and rms[rst_bin] < valley_rms * 1.25) else hi_initial
            for k in range(lo, scan_limit + 1):
                if rms[k] < valley_rms:
                    run += 1
                    if run >= 4:
                        if valley_start is None:
                            valley_start = k - run + 1
                        valley_end = k
                else:
                    if valley_end is not None:
                        break
                    run = 0

            if valley_end is not None and valley_start is not None:
                for k in range(valley_end, max_search_bin + 1):
                    if (rms[k] > onset_rms and rms[k + 1] > onset_rms) or rms[k] > onset_rms * 1.65:
                        cand = max(0.0, k * 0.02 - lead_sec)
                        if cand < ed - 0.16:
                            st = cand
                            mode = "silence_valley"
                            snapped = True
                            valley_trim = max(0.0, valley_start * 0.02 + 0.04)
                            if calibrated and calibrated[-1]["end"] > valley_trim and valley_trim > calibrated[-1]["start"] + 0.18:
                                calibrated[-1]["end"] = valley_trim
                        break

        # Continuous dip snap
        if not snapped and dip_snap:
            c_bin = min(len(rms) - 5, max(4, int(round(st * 50))))
            win = rms[c_bin - 4 : c_bin + 5]
            if win:
                min_i = win.index(min(win))
                if win[min_i] < 0.55 * max(win):
                    cand = (c_bin - 4 + min_i) * 0.02
                    if cand < ed - 0.18:
                        st = cand

        # Acoustic tail-follow: capture real vocal decay up to +220ms after Whisper's word.end,
        # but NEVER invade the next cue's onset in continuous speech (prevents +120ms to +220ms push-late bugs).
        next_raw_st = (float(cues[idx + 1].get("start") or max_duration) + eff_shift) if (idx + 1 < len(cues)) else max_duration
        e_bin = min(len(rms) - 1, max(0, int(round(ed * 50))))
        max_tail_bin = min(len(rms) - 1, e_bin + 11)
        if e_bin < len(rms) and rms[e_bin] >= valley_rms * 1.15:
            tail_bin = e_bin
            for k in range(e_bin + 1, max_tail_bin + 1):
                if (k * 0.02 + 0.02) > next_raw_st:
                    break
                if rms[k] >= valley_rms * 1.15:
                    tail_bin = k
                else:
                    break
            ed = max(ed, tail_bin * 0.02 + 0.02)
        if idx + 1 < len(cues) and next_raw_st > st + 0.16:
            ed = min(ed, next_raw_st)

        item = dict(cue)
        item["start"] = st
        item["end"] = max(st + 0.12, min(max_duration, ed))
        item["mode"] = mode
        calibrated.append(item)

    # Readability tail pad (default +0.08s) & close micro-gaps <= 0.20s;
    # clamp previous end when overlapping next onset so cue i+1 is NEVER pushed late.
    for idx in range(len(calibrated) - 1):
        gap = calibrated[idx + 1]["start"] - calibrated[idx]["end"]
        if gap < 0.0 and calibrated[idx + 1]["start"] > calibrated[idx]["start"] + 0.16:
            calibrated[idx]["end"] = calibrated[idx + 1]["start"]
        elif 0.0 < gap <= 0.20:
            calibrated[idx]["end"] = calibrated[idx + 1]["start"]
        elif gap > 0.20:
            calibrated[idx]["end"] = min(calibrated[idx]["end"] + max(0.0, min(0.22, eff_tail_pad)), calibrated[idx + 1]["start"])

    # Snap to exact frame grid & enforce strictly monotonic non-overlapping cues
    prev_end_f = 0
    for item in calibrated:
        st_f = max(0, min(max_frames, int(round(item["start"] * fps))))
        ed_f = max(0, min(max_frames, int(round(item["end"] * fps))))
        if prev_end_f > 0 and st_f < prev_end_f:
            st_f = prev_end_f
        if ed_f <= st_f:
            ed_f = min(max_frames, st_f + 4)
        prev_end_f = ed_f
        item["start"] = round(st_f / fps, 3)
        item["end"] = round(ed_f / fps, 3)
        item["start_frame"] = st_f
        item["end_frame"] = ed_f
        item["has_internal_space"] = " " in str(item.get("text") or "")

    return calibrated


def split_subtitle_cue(
    cfg: dict[str, Any],
    cue: dict[str, Any],
    split_index: int,
    video_path: str = "",
    fps: float = 30.0,
) -> list[dict[str, Any]]:
    """
    Jianying-style Enter-to-split: split cue at `split_index` and snap the cut timestamp
    using word timestamps + local 20ms RMS silence/energy dip + frame grid.
    """
    text = str(cue.get("text") or "")
    idx = max(1, min(len(text) - 1, int(split_index)))
    left_text = text[:idx].strip()
    right_text = text[idx:].strip()
    if not left_text or not right_text:
        raise ValueError("光标位置两侧均须有文字才能断句")

    st = float(cue.get("start") or 0.0)
    ed = max(st + 0.2, float(cue.get("end") or st + 1.0))

    # Estimate raw split time from word tokens if available, else char-weighted interpolation
    raw_cut = st + (ed - st) * (len(left_text) / max(1, len(left_text) + len(right_text)))
    words = cue.get("words") if isinstance(cue.get("words"), list) else []
    left_words: list[dict[str, Any]] = []
    right_words: list[dict[str, Any]] = []
    if words:
        acc = 0
        target_no_space = len(re.sub(r"\s+", "", left_text))
        cut_found = False
        for w in words:
            wt = re.sub(r"\s+", "", str(w.get("word") or ""))
            if not cut_found and acc + len(wt) >= target_no_space:
                raw_cut = float(w.get("end") or raw_cut)
                left_words.append(w)
                cut_found = True
            elif not cut_found:
                left_words.append(w)
            else:
                right_words.append(w)
            acc += len(wt)

    # Local waveform valley/dip & long-silence onset snap if video_path is available
    snapped_left_end = raw_cut
    snapped_right_start = raw_cut
    if video_path and Path(video_path).is_file():
        try:
            rms, _dur, _ = extract_16k_wav_and_rms(cfg, video_path)
            lo_bin = max(0, int(round((max(st + 0.08, raw_cut - 2.5)) * 50)))
            hi_bin = min(len(rms) - 1, int(round((min(ed - 0.08, raw_cut + 2.5)) * 50)))
            # Search for the widest silent valley (>= 6 bins = 120ms) nearest raw_cut
            best_val_start: int | None = None
            best_val_end: int | None = None
            best_val_score = float("inf")
            raw_bin = int(round(raw_cut * 50))
            run_s: int | None = None
            for b in range(lo_bin, hi_bin + 1):
                if rms[b] < 180.0:
                    if run_s is None:
                        run_s = b
                elif run_s is not None:
                    if (b - 1) - run_s >= 5:
                        mid_b = (run_s + b - 1) * 0.5
                        dist = abs(mid_b - raw_bin)
                        if dist < best_val_score:
                            best_val_score = dist
                            best_val_start = run_s
                            best_val_end = b - 1
                    run_s = None
            if run_s is not None and (hi_bin - run_s) >= 5:
                mid_b = (run_s + hi_bin) * 0.5
                if abs(mid_b - raw_bin) < best_val_score:
                    best_val_start = run_s
                    best_val_end = hi_bin

            if best_val_start is not None and best_val_end is not None and (best_val_end - best_val_start) >= 12:
                cand_left_end = best_val_start * 0.02 + 2.0 / max(1.0, fps)
                onset_b = next(
                    (k for k in range(best_val_end, min(len(rms) - 1, int(round((ed - 0.08) * 50)))) if rms[k] > 320.0),
                    best_val_end,
                )
                cand_right_start = onset_b * 0.02 - 1.0 / max(1.0, fps)
                if st + 0.12 <= cand_left_end <= cand_right_start <= ed - 0.12:
                    snapped_left_end = cand_left_end
                    snapped_right_start = cand_right_start
            else:
                d_lo = max(0, int(round((raw_cut - 0.18) * 50)))
                d_hi = min(len(rms) - 1, int(round((raw_cut + 0.22) * 50)))
                if d_hi > d_lo:
                    sub = rms[d_lo : d_hi + 1]
                    min_i = sub.index(min(sub))
                    cand = (d_lo + min_i) * 0.02
                    if st + 0.12 <= cand <= ed - 0.12:
                        snapped_left_end = cand
                        snapped_right_start = cand
        except Exception:
            pass

    st_f = int(round(st * fps))
    ed_f = int(round(ed * fps))
    cut_f1 = max(st_f + 3, min(ed_f - 3, int(round(snapped_left_end * fps))))
    cut_f2 = max(cut_f1, min(ed_f - 3, int(round(snapped_right_start * fps))))
    end_sec_1 = round(cut_f1 / fps, 3)
    start_sec_2 = round(cut_f2 / fps, 3)

    first = {
        "id": f"sub_{uuid.uuid4().hex[:8]}",
        "start": round(st, 3),
        "end": end_sec_1,
        "text": left_text,
        "mode": "split_manual",
        "has_internal_space": " " in left_text,
        "words": left_words,
    }
    second = {
        "id": f"sub_{uuid.uuid4().hex[:8]}",
        "start": start_sec_2,
        "end": round(ed, 3),
        "text": right_text,
        "mode": "split_manual",
        "has_internal_space": " " in right_text,
        "words": right_words,
    }
    return [first, second]


def _extract_flat_words_from_cues(cues: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Flatten existing cues into a monotonic word stream preserving word-level timestamps when available."""
    flat: list[dict[str, Any]] = []
    tok_pat = re.compile(r"[@A-Za-z0-9][A-Za-z0-9._+-]*|[\u4e00-\u9fff]|[^\s]")
    for c in cues:
        cst = float(c.get("start") or 0.0)
        ced = max(cst + 0.05, float(c.get("end") or cst + 0.4))
        ws = c.get("words") if isinstance(c.get("words"), list) else []
        if ws:
            for w in ws:
                wt = str(w.get("word") or "")
                if not wt.strip():
                    continue
                wst = max(cst - 0.05, float(w.get("start") or cst))
                wed = max(wst + 0.01, float(w.get("end") or wst + 0.04))
                flat.append({
                    "word": wt.strip(),
                    "start": wst,
                    "end": wed,
                    "space_before": bool(wt[:1].isspace()),
                })
        else:
            txt = str(c.get("text") or "").strip()
            parts = [p for p in tok_pat.findall(txt) if p.strip()]
            if not parts:
                continue
            tot = sum(len(p) for p in parts) or 1
            acc = 0
            for p in parts:
                p_st = cst + (ced - cst) * (acc / tot)
                acc += len(p)
                p_ed = cst + (ced - cst) * (acc / tot)
                flat.append({"word": p, "start": p_st, "end": max(p_st + 0.01, p_ed), "space_before": False})
    flat.sort(key=lambda x: (float(x["start"]), float(x["end"])))
    return flat


def _find_matching_script_window(
    chunk_cues: list[dict[str, Any]],
    body_script: str,
    window_margin: int = 700,
) -> tuple[str, float, int]:
    """
    Locate the matching segment of a script for a batch of cues via 4-gram CJK anchor hits.
    Returns (window_text, coverage_ratio, hit_count).
    If the batch is ad-libbed / outline-only (hit_count < 6 or coverage < 0.18), returns ("", coverage, hit_count)
    so AI NEVER receives unrelated script text that could overwrite actual spoken commentary.
    """
    if not body_script:
        return "", 0.0, 0
    sample_cn = re.sub(r"[^\u4e00-\u9fff]+", "", "".join(str(c.get("text") or "") for c in chunk_cues))
    if len(sample_cn) < 8:
        return "", 0.0, 0
    step = 150
    n_s = len(body_script)
    buckets = [0] * max(1, (n_s + step - 1) // step)
    seen_grams: set[str] = set()
    for i in range(0, len(sample_cn) - 3, 2):
        gram = sample_cn[i : i + 4]
        if gram in seen_grams:
            continue
        seen_grams.add(gram)
        pos = body_script.find(gram)
        if pos >= 0:
            buckets[min(len(buckets) - 1, pos // step)] += 1
    if len(seen_grams) < 4:
        return "", 0.0, 0
    if max(buckets) == 0:
        return "", 0.0, 0
    win_b = max(1, min(len(buckets), 8))
    best_b = 0
    best_sum = -1
    for b in range(0, max(1, len(buckets) - win_b + 1)):
        s_val = sum(buckets[b : b + win_b])
        if s_val > best_sum:
            best_sum = s_val
            best_b = b
    coverage = best_sum / max(1, len(seen_grams))
    if best_sum < 6 or coverage < 0.18:
        return "", coverage, best_sum
    lo = max(0, best_b * step - window_margin)
    hi = min(n_s, (best_b + win_b) * step + window_margin)
    return body_script[lo:hi], coverage, best_sum


def _redistribute_span_to_lines(span_cues: list[dict[str, Any]], lines: list[str]) -> list[dict[str, Any]]:
    """Redistribute monotonic timestamps & underlying word tokens from span_cues across revised lines."""
    if not lines:
        return []
    span_st = float(span_cues[0].get("start") or 0.0)
    span_ed = max(span_st + 0.15, float(span_cues[-1].get("end") or span_st + 0.5))
    flat_words = _extract_flat_words_from_cues(span_cues)
    weights = [max(1.0, visual_cjk_len(ln)) for ln in lines]
    tot_w = sum(weights) or 1.0

    # If word tokens match reasonably, partition them proportionally; else interpolate time
    new_cues: list[dict[str, Any]] = []
    acc_w = 0.0
    prev_ed = span_st
    for li, ln in enumerate(lines):
        clean_ln = strip_cn_punct(ln)
        if not clean_ln:
            continue
        r0 = acc_w / tot_w
        acc_w += weights[li]
        r1 = acc_w / tot_w
        t_st = prev_ed if li > 0 else span_st
        t_ed = span_ed if li == len(lines) - 1 else max(t_st + 0.12, span_st + (span_ed - span_st) * r1)
        if t_ed > span_ed:
            t_ed = span_ed
        if t_ed <= t_st:
            t_ed = t_st + 0.10
        sub_words = [
            {"word": w["word"], "start": w["start"], "end": w["end"]}
            for w in flat_words
            if ((float(w["start"]) + float(w["end"])) * 0.5) >= t_st - 0.04
            and ((float(w["start"]) + float(w["end"])) * 0.5) <= t_ed + 0.04
        ]
        # Snap boundary slightly to actual word edge when available
        if sub_words:
            if li > 0:
                t_st = max(prev_ed, min(t_ed - 0.08, float(sub_words[0]["start"])))
            if li < len(lines) - 1:
                t_ed = max(t_st + 0.08, min(span_ed, float(sub_words[-1]["end"])))
        prev_ed = t_ed
        new_cues.append({
            "id": span_cues[0].get("id") if (li == 0 and len(lines) == 1) else f"sub_ai_{uuid.uuid4().hex[:8]}",
            "lane": int(span_cues[0].get("lane") or 0),
            "start": round(t_st, 3),
            "end": round(t_ed, 3),
            "text": clean_ln,
            "mode": "script_ai_aligned",
            "has_internal_space": " " in clean_ln,
            "words": sub_words,
        })
    return new_cues


def proofread_cues_with_script(
    cfg: dict[str, Any],
    cues: list[dict[str, Any]],
    script_text: str = "",
    use_ai: bool = True,
    progress_cb: Any = None,
    video_path: str = "",
    fps: float = 30.0,
    resegment: bool = True,
    rms: list[float] | None = None,
    duration: float = 0.0,
    cancel_check: Any = None,
    calibrate: bool = True,
) -> dict[str, Any]:
    """
    Fast concurrent AI subtitle proofreader & re-segmenter (works WITH or WITHOUT reference script):
      - Step 1 (with script & resegment=True): rebuild cues from flattened word stream with script clause/enum breaks
      - Step 2 (0 API): strict punctuation cleanup + glued Latin retokenization + phonetic/consonant-skeleton sweep (when script mounted)
      - Step 3 (AI with auto-escalation away from -lite, thinkingBudget=256, 4x concurrent batches):
          * WITH script: windowed script-referenced terminology, homophone & line-break polish
          * WITHOUT script: pure semantic typo/homophone correction, tech casing & line-break optimization
      - Step 4: waveform calibration & frame-grid lock when RMS is available.
    """
    has_script = bool((script_text or "").strip())
    changes: list[dict[str, str]] = []
    did_structural_change = False
    eff_rms = rms
    eff_dur = duration
    if eff_rms is None and video_path and Path(video_path).is_file():
        try:
            eff_rms, eff_dur, _ = extract_16k_wav_and_rms(cfg, video_path)
        except Exception:
            eff_rms = None

    # Step 1: Local word-level re-segmentation using updated BPE coalescing + script breaks
    if resegment and has_script and cues:
        flat_words = _extract_flat_words_from_cues(cues)
        if flat_words:
            mapped_words, map_corrs = _map_script_terminology_onto_words(flat_words, script_text)
            if map_corrs:
                changes.extend(map_corrs[:40])
            rebuilt = segment_words_into_edus(mapped_words, eff_rms or [], script_text=script_text)
            if rebuilt:
                if len(rebuilt) != len(cues) or any(
                    str(a.get("text") or "") != str(b.get("text") or "")
                    for a, b in zip(rebuilt, cues)
                ):
                    did_structural_change = True
                out_cues = rebuilt
            else:
                out_cues = [dict(c) for c in cues]
        else:
            out_cues = [dict(c) for c in cues]
    else:
        out_cues = [dict(c) for c in cues]

    latin_vocab = _extract_latin_phrase_vocab(script_text) if has_script else []
    script_norm_set = {re.sub(r"[^a-z0-9]+", "", t.lower()) for t in latin_vocab}
    if has_script:
        for m in re.finditer(r"[A-Za-z][A-Za-z0-9._+-]*", script_text or ""):
            script_norm_set.add(re.sub(r"[^a-z0-9]+", "", m.group(0).lower()))
    lex_map, bigram_set = _build_script_latin_lexicon(script_text if has_script else "")

    changed_indices: set[int] = set()

    # Step 2: Local phonetic / consonant-skeleton proper-noun sweep + glued Latin retokenization + punct cleanup
    for i, c in enumerate(out_cues):
        orig = str(c.get("text") or "")
        cleaned = strip_cn_punct(orig)
        def _split_latin_match(mm: re.Match[str]) -> str:
            seg = mm.group(0)
            if seg.lower() in lex_map:
                return lex_map[seg.lower()]
            if len(seg) >= 7 or re.search(r"[a-z][A-Z]|[A-Z]{2,}[A-Z][a-z]", seg):
                toks = _tokenize_glued_latin_run(seg, lex_map, bigram_set)
                if len(toks) > 1:
                    return " ".join(toks)
            return seg
        cleaned = re.sub(r"[A-Za-z][A-Za-z0-9.]*", _split_latin_match, cleaned)
        if latin_vocab:
            cleaned, loc_ch = _sweep_script_proper_nouns_onto_text(cleaned, latin_vocab, script_norm_set)
            if loc_ch:
                changes.extend(loc_ch)
        cleaned = strip_cn_punct(cleaned)
        if cleaned and cleaned != orig:
            c["text"] = cleaned
            c["has_internal_space"] = " " in cleaned
            changed_indices.add(i)

    # Step 3: Fast concurrent AI proofreading (with OR without reference script)
    used_ai = False
    used_model_name = ""
    escalated_from = ""
    if use_ai and out_cues:
        try:
            import models_api
            client, escalated_from = models_api.get_capable_subtitle_ai_client(cfg)
            if getattr(client, "api_key", ""):
                used_model_name = str(getattr(client, "model", "") or "")
                terms_str = "、".join(extract_domain_terms(script_text, max_terms=64)) if has_script else ""
                body_script = _strip_outline_headings(script_text) if has_script else ""
                batch_size = 45
                batches: list[tuple[int, int, int]] = []
                for bi, start_idx in enumerate(range(0, len(out_cues), batch_size)):
                    end_bound = min(len(out_cues), start_idx + batch_size)
                    batches.append((bi, start_idx, end_bound))
                total_batches = max(1, len(batches))

                learned_rules = load_learned_subtitle_rules(cfg)
                learned_terms = learned_rules.get("term_replacements") if isinstance(learned_rules.get("term_replacements"), dict) else {}
                # Intentionally DO NOT inject free-form prompt_hints to avoid meta-hallucination / suffix invention
                learned_block = ""
                if learned_terms:
                    pairs = [
                        f"{k}->{v}"
                        for k, v in list(learned_terms.items())[:24]
                        if str(k).strip() and str(v).strip() and not (str(k).lower() == str(v).lower() and str(k).isupper())
                    ]
                    if pairs:
                        learned_block = "\n已知错词表：" + "、".join(pairs) + "\n"

                soft_target = max(13, min(16, int(learned_rules.get("soft_max_chars") or 14)))
                hard_target = max(soft_target + 2, min(19, soft_target + 4))
                seg_rule_txt = f"每行视觉宽度建议 10 至 {soft_target} 个汉字（上限 {hard_target} 个汉字，英文约半个汉字宽），遇到自然意群优先拆分；已经通顺合理的断句不要强行重拆"

                sys_prompt_verbatim = (
                    "你是极度保守的影视字幕校对员。请对照【参考逐字稿窗口】与【专有名词参考表】，对输入的字幕 JSON 进行极小幅稀疏校对：\n"
                    "1. 仅修复确定的同音错别字（如 训练->春联、进音->静音、蜂蜜->封面、时差->视差）、专有名词拼写/大小写与英文词间空格（如 HFMS/HFms -> HyperFrames、webcoding -> vibe coding、HTMLCSS -> HTML CSS、Rec709 -> Rec.709、ARoll -> A-Roll）；\n"
                    f"2. 仅修复明显错误断句：严禁把英文单词或双音节中文词劈成两行（如 Anth|ropic、视|频、前|端、演|示、安|装包、Three.|js、网|页），严禁留下 1-2 字孤儿尾行（{seg_rule_txt}）；\n"
                    "3. 繁体字转简体，移除所有中文标点与句尾英文逗号/句号（保留 Three.js、Apache 2.0、Rec.709、H.264、@ 等词内符号），严禁在两个汉字之间插入空格。\n"
                    f"{learned_block}\n"
                    "绝对铁律（违反即废弃）：\n"
                    "- **绝对忠于口播原话**：严禁总结、简略、润色、同义改写、删除口语/实词或把逐字稿里没说出口的词补进字幕（绝不把「就是没有办法自动拉起HyperFrames的预览 预览的时候会报错」简略成「自动拉起HyperFrames预览会报错」，绝不给「全局审美和工作流」擅自加「的Skill」，绝不给「AIGC」加「素材」，绝不删「文案是」「AI代码剪辑」「所谓的」「还是」）；参考逐字稿仅用于核对专有名词与明显同音错字！\n"
                    "- **严禁用单条 `{\"idx\": N}` 跨条借字、顺延或复制相邻条文字**；凡是跨条挪字/重断句必须用 `{\"start_idx\": A, \"end_idx\": B, \"lines\": [...]}`，且 `lines` 拼接后的文字必须与原区间逐字一致（仅修错别字/术语与切分点）！\n"
                    "- **极简稀疏输出**：只输出必须修改的 JSON 数组：\n"
                    "  * 单条改错字/术语：`{\"idx\": 12, \"text\": \"修正后字幕\"}`\n"
                    "  * 跨条修断句（最多相邻 4 条）：`{\"start_idx\": 40, \"end_idx\": 41, \"lines\": [\"第一行\", \"第二行\"]}`\n"
                    "- 无需修改绝不输出；全对输出 `[]`；严禁 Markdown 围栏或解释。"
                )
                sys_prompt_adlib_terms = (
                    "你是极度保守的影视字幕校对员。**当前批次为即兴录屏演示/脱稿口播**（未逐字命中参考稿），仅附带【专有名词参考表】用于核对术语拼写：\n"
                    "1. 100% 忠于说话人实际说出的原话与先后顺序，**严禁总结、简略、润色、同义改写、调换顺序、删除实词/口语或脑补添加没说出口的词**；\n"
                    "2. 仅修复确定的同音错别字（如 大马动画->代码动画、训练->春联、进音->静音、蜂蜜->封面、时差->视差）与专有名词拼写/大小写/英文词间空格（参考【专有名词参考表】）；\n"
                    f"3. 仅修复明显错误断句：严禁把英文单词或双音节中文词劈成两行（如 网|页、视|频、前|端、演|示、安|装包、Three.|js），严禁留下 1-2 字孤儿尾行（{seg_rule_txt}）；\n"
                    "4. 繁体字转简体，移除所有中文标点与句尾英文逗号/句号（保留 Three.js、Apache 2.0、Rec.709、H.264、@ 等词内符号），严禁在两个汉字之间插入空格。\n"
                    f"{learned_block}\n"
                    "绝对铁律（违反即废弃）：\n"
                    "- **严禁用单条 `{\"idx\": N}` 跨条借字、顺延或复制相邻条文字**；跨条挪字/重断句必须用 `{\"start_idx\": A, \"end_idx\": B, \"lines\": [...]}` 且拼接文字与原区间逐字一致！\n"
                    "- **极简稀疏输出**：只输出必须修改的 JSON 数组：\n"
                    "  * 单条改错字/术语：`{\"idx\": 12, \"text\": \"修正后字幕\"}`\n"
                    "  * 跨条修断句（最多相邻 4 条）：`{\"start_idx\": 1, \"end_idx\": 2, \"lines\": [\"第一行\", \"第二行\"]}`\n"
                    "- 无需修改绝不输出；全对输出 `[]`；严禁 Markdown 围栏或解释。"
                )
                sys_prompt_noscript = (
                    "你是极度保守的影视字幕校对员。当前无逐字稿，请仅依据上下文对本地 Whisper 转录字幕 JSON 进行极小幅稀疏校对：\n"
                    "1. 仅修复 95% 以上确定的同音错别字、技术术语拼写/大小写与英文词间空格（如 AI、Token、API、FFmpeg、HTML CSS、Three.js、HyperFrames、Remotion、vibe coding、Rec.709 等）；\n"
                    f"2. 仅修复明显错误断句：严禁把英文单词或双音节中文词劈成两行（如 网|页、视|频、前|端、演|示、安|装包、Three.|js），严禁留下 1-2 字孤儿尾行（{seg_rule_txt}）；\n"
                    "3. 繁体字转简体，移除所有中文标点与句尾英文逗号/句号（保留 Three.js、Apache 2.0、Rec.709、H.264、@ 等词内符号），严禁在两个汉字之间插入空格。\n"
                    f"{learned_block}\n"
                    "绝对铁律（违反即废弃）：\n"
                    "- **绝对忠于口播原话**：严禁总结、简略、润色、同义改写、删除口语/实词或脑补添词；\n"
                    "- **严禁用单条 `{\"idx\": N}` 跨条借字、顺延或复制相邻条文字**；跨条挪字/重断句必须用 `{\"start_idx\": A, \"end_idx\": B, \"lines\": [...]}` 且拼接文字与原区间逐字一致！\n"
                    "- **极简稀疏输出**：只输出必须修改的 JSON 数组：\n"
                    "  * 单条改错字/术语：`{\"idx\": 12, \"text\": \"修正后字幕\"}`\n"
                    "  * 跨条修断句（最多相邻 4 条）：`{\"start_idx\": 1, \"end_idx\": 2, \"lines\": [\"第一行\", \"第二行\"]}`\n"
                    "- 无需修改绝不输出；全对输出 `[]`；严禁 Markdown 围栏或解释。"
                )

                stage_prefix = "4/5 AI 混合精校与断句" if has_script else "4/5 AI 语义纠错与断句优化"
                if progress_cb:
                    progress_cb(74, f"{stage_prefix} (0/{total_batches} 批 · {used_model_name})...")

                def _run_batch(b_tuple: tuple[int, int, int]) -> tuple[bool, list[tuple[int, int, list[str], bool]], str]:
                    _bi, s_start, e_bound = b_tuple
                    if cancel_check and cancel_check():
                        return False, [], used_model_name
                    chunk = out_cues[s_start:e_bound]
                    payload_in = [{"idx": s_start + j, "text": str(c.get("text") or "")} for j, c in enumerate(chunk)]
                    batch_has_window = False
                    if has_script:
                        ref_window, _cov, _hits = _find_matching_script_window(chunk, body_script, window_margin=700)
                        use_win = bool(ref_window) and (len(chunk) < 10 or (_cov >= 0.30 and _hits >= 10))
                        if use_win:
                            batch_has_window = True
                            active_sys = sys_prompt_verbatim
                            user_msg = (
                                f"【专有名词参考表】\n{terms_str}\n\n"
                                f"【参考逐字稿窗口】\n{ref_window}\n\n"
                                f"【待校对字幕 JSON】\n{json.dumps(payload_in, ensure_ascii=False)}"
                            )
                        else:
                            active_sys = sys_prompt_adlib_terms
                            user_msg = (
                                f"【专有名词参考表】\n{terms_str}\n\n"
                                f"【待校对字幕 JSON】\n{json.dumps(payload_in, ensure_ascii=False)}"
                            )
                    else:
                        active_sys = sys_prompt_noscript
                        user_msg = f"【待校对字幕 JSON】\n{json.dumps(payload_in, ensure_ascii=False)}"

                    active_model = used_model_name
                    try:
                        res = client.chat(active_sys, [{"role": "user", "content": user_msg}], thinking_budget=256)
                    except Exception:
                        if escalated_from:
                            try:
                                fb_client = models_api.get_ai_client(cfg)
                                active_model = str(getattr(fb_client, "model", "") or "")
                                res = fb_client.chat(active_sys, [{"role": "user", "content": user_msg}], thinking_budget=256)
                            except Exception:
                                return False, [], active_model
                        else:
                            return False, [], active_model

                    raw = str(getattr(res, "reply", "") or "").strip()
                    l_idx = raw.find("[")
                    r_idx = raw.rfind("]")
                    if l_idx < 0 or r_idx <= l_idx:
                        return False, [], active_model
                    try:
                        arr = json.loads(raw[l_idx : r_idx + 1])
                    except Exception:
                        return False, [], active_model
                    if not isinstance(arr, list):
                        return False, [], active_model

                    edits: list[tuple[int, int, list[str], bool]] = []
                    for item in arr:
                        if not isinstance(item, dict):
                            continue
                        if "start_idx" in item and "end_idx" in item and isinstance(item.get("lines"), list):
                            try:
                                s_i = int(item["start_idx"])
                                e_i = int(item["end_idx"])
                            except (TypeError, ValueError):
                                continue
                            if not (s_start <= s_i <= e_i < e_bound) or (e_i - s_i) > 3:
                                continue
                            new_lines = [strip_cn_punct(str(x)) for x in item["lines"] if strip_cn_punct(str(x))]
                            if not new_lines or len(new_lines) > 5:
                                continue
                            edits.append((s_i, e_i, new_lines, batch_has_window))
                        elif "idx" in item and "text" in item:
                            try:
                                ci = int(item["idx"])
                            except (TypeError, ValueError):
                                continue
                            if not (s_start <= ci < e_bound):
                                continue
                            new_t = strip_cn_punct(str(item["text"]))
                            if new_t:
                                edits.append((ci, ci, [new_t], batch_has_window))
                    return True, edits, active_model

                all_span_edits: list[tuple[int, int, list[str], bool]] = []
                done_batches = 0
                with ThreadPoolExecutor(max_workers=min(4, total_batches)) as pool:
                    futs = [pool.submit(_run_batch, bt) for bt in batches]
                    for fut in as_completed(futs):
                        if cancel_check and cancel_check():
                            raise RuntimeError("SUBTITLE_CANCELLED")
                        ok_b, b_edits, m_used = fut.result()
                        if ok_b:
                            used_ai = True
                            all_span_edits.extend(b_edits)
                        if m_used:
                            used_model_name = m_used
                        done_batches += 1
                        if progress_cb:
                            pct = 74 + int(16 * (done_batches / total_batches))
                            progress_cb(pct, f"{stage_prefix} ({done_batches}/{total_batches} 批 · {used_model_name})...")

                # Deduplicate overlaps & coalesce adjacent single-idx word-moves into span edits
                all_span_edits.sort(key=lambda x: (x[0], -(x[1] - x[0])))
                deduped: list[tuple[int, int, list[str], bool]] = []
                last_end = -1
                for s_i, e_i, new_lines, batch_has_win in all_span_edits:
                    if s_i <= last_end:
                        continue
                    deduped.append((s_i, e_i, new_lines, batch_has_win))
                    last_end = e_i

                def _norm_alnum(s: str) -> str:
                    return re.sub(r"[^\w\u4e00-\u9fff]+", "", re.sub(r"\s+", "", str(s or "").lower()))

                def _cjk_only(s: str) -> str:
                    return "".join(ch for ch in str(s or "") if "\u4e00" <= ch <= "\u9fff")

                def _latin_only(s: str) -> str:
                    return "".join(re.findall(r"[A-Za-z0-9]+", str(s or "").lower()))

                coalesced: list[tuple[int, int, list[str], bool]] = []
                ci_pos = 0
                while ci_pos < len(deduped):
                    cur = deduped[ci_pos]
                    if ci_pos + 1 < len(deduped):
                        nxt = deduped[ci_pos + 1]
                        if (
                            cur[0] == cur[1]
                            and nxt[0] == nxt[1]
                            and nxt[0] == cur[0] + 1
                            and len(cur[2]) == 1
                            and len(nxt[2]) == 1
                        ):
                            o0 = str(out_cues[cur[0]].get("text") or "")
                            o1 = str(out_cues[nxt[0]].get("text") or "")
                            n0, n1 = cur[2][0], nxt[2][0]
                            if abs(len(_cjk_only(n0)) - len(_cjk_only(o0))) >= 2 or abs(len(_cjk_only(n1)) - len(_cjk_only(o1))) >= 2:
                                o_cat = _norm_alnum(o0 + o1)
                                n_cat = _norm_alnum(n0 + n1)
                                pair_sim = difflib.SequenceMatcher(None, o_cat, n_cat, autojunk=False).ratio() if (o_cat or n_cat) else 1.0
                                if pair_sim >= 0.85 and abs(len(_cjk_only(n0 + n1)) - len(_cjk_only(o0 + o1))) <= 2:
                                    coalesced.append((cur[0], nxt[0], [n0, n1], bool(cur[3] or nxt[3])))
                                    ci_pos += 2
                                    continue
                    coalesced.append(cur)
                    ci_pos += 1

                span_touched_indices: set[int] = set()
                for s_i, e_i, _nl, _bw in coalesced:
                    if e_i > s_i:
                        for k_idx in range(s_i, e_i + 1):
                            span_touched_indices.add(k_idx)

                # Strict anti-hallucination, anti-condensing & anti-shift guard
                accepted: list[tuple[int, int, list[str]]] = []
                for s_i, e_i, new_lines, _batch_has_win in coalesced:
                    orig_list = [str(out_cues[k].get("text") or "") for k in range(s_i, e_i + 1)]
                    if new_lines == orig_list:
                        continue
                    orig_joined = "".join(orig_list)
                    new_joined = "".join(new_lines)
                    orig_cjk = _cjk_only(orig_joined)
                    new_cjk = _cjk_only(new_joined)
                    orig_alnum = _norm_alnum(orig_joined)
                    new_alnum = _norm_alnum(new_joined)
                    sim = difflib.SequenceMatcher(None, orig_alnum, new_alnum, autojunk=False).ratio() if (orig_alnum or new_alnum) else 1.0
                    orig_latin = _latin_only(orig_joined)
                    new_latin = _latin_only(new_joined)
                    is_latin_fix = (orig_latin != new_latin) and bool(re.search(r"[A-Za-z]{2,}", new_joined))
                    # Block hallucinated brand-new Latin suffix/word appended onto a pure-Chinese cue (e.g. 工作流 -> 工作流的Skill)
                    if is_latin_fix and not orig_latin and len(new_latin) >= 2 and len(new_cjk) >= len(orig_cjk) and len(orig_cjk) >= 4:
                        continue

                    # Reject collapsing >= 3 cues into 1 cue for substantial speech
                    if (e_i - s_i + 1) >= 3 and len(new_lines) == 1 and len(orig_cjk) >= 15:
                        continue

                    # Reject single-idx neighbor duplication / shifting / stealing words
                    if s_i == e_i and len(new_lines) == 1:
                        rej_nb = False
                        for nb_idx in (s_i - 1, s_i + 1):
                            if not (0 <= nb_idx < len(out_cues)) or nb_idx in span_touched_indices:
                                continue
                            nb_alnum = _norm_alnum(out_cues[nb_idx].get("text") or "")
                            if len(new_alnum) >= 4 and len(nb_alnum) >= 4:
                                nb_sim = difflib.SequenceMatcher(None, new_alnum, nb_alnum, autojunk=False).ratio()
                                if nb_sim >= 0.72 and nb_sim > sim + 0.05:
                                    rej_nb = True
                                    break
                                if len(new_alnum) >= len(orig_alnum) + 3:
                                    if nb_idx == s_i + 1 and new_alnum.endswith(nb_alnum[:4]) and nb_alnum[:4] not in orig_alnum:
                                        rej_nb = True
                                        break
                                    if nb_idx == s_i - 1 and new_alnum.startswith(nb_alnum[-4:]) and nb_alnum[-4:] not in orig_alnum:
                                        rej_nb = True
                                        break
                        if rej_nb:
                            continue

                    # Strict CJK length-conservation & similarity gate
                    cjk_diff = abs(len(new_cjk) - len(orig_cjk))
                    if is_latin_fix:
                        if cjk_diff > 2:
                            continue
                        if sim < 0.50 and not (len(orig_alnum) <= 18 and sim >= 0.35):
                            continue
                    else:
                        if s_i == e_i:
                            max_cjk_diff = max(1, int(len(orig_cjk) * 0.10))
                            min_req_sim = 0.68 if (cjk_diff == 0 and orig_latin == new_latin) else 0.72
                        else:
                            max_cjk_diff = max(2, int(len(orig_cjk) * 0.10))
                            min_req_sim = 0.75
                        if cjk_diff > max_cjk_diff or sim < min_req_sim:
                            continue

                    accepted.append((s_i, e_i, new_lines))

                for s_i, e_i, new_lines in reversed(accepted):
                    span_cues = out_cues[s_i : e_i + 1]
                    orig_desc = " | ".join(str(c.get("text") or "") for c in span_cues)
                    new_desc = " | ".join(new_lines)
                    if len(new_lines) == 1 and s_i == e_i:
                        out_cues[s_i]["text"] = new_lines[0]
                        out_cues[s_i]["has_internal_space"] = " " in new_lines[0]
                        changed_indices.add(s_i)
                    else:
                        repl_cues = _redistribute_span_to_lines(span_cues, new_lines)
                        out_cues[s_i : e_i + 1] = repl_cues
                        did_structural_change = True
                        changed_indices.add(s_i)
                    changes.append({"from": orig_desc, "to": new_desc})
        except RuntimeError as r_exc:
            if "SUBTITLE_CANCELLED" in str(r_exc):
                raise
        except Exception:
            pass

    # Step 4: Waveform calibration & frame-grid lock if requested and RMS is available
    if calibrate and eff_rms and (resegment or did_structural_change):
        eff_d = eff_dur or (len(eff_rms) * 0.02)
        out_cues = calibrate_cues_to_waveform(out_cues, eff_rms, eff_d, fps=fps, cfg=cfg)

    # Guarantee zero duplicate IDs
    seen_ids: set[str] = set()
    for idx_f, c in enumerate(out_cues, 1):
        cid = str(c.get("id") or "")
        if not cid or cid in seen_ids:
            cid = f"sub_{idx_f}_{uuid.uuid4().hex[:6]}"
            c["id"] = cid
        seen_ids.add(cid)

    orig_texts = [str(c.get("text") or "") for c in cues]
    final_texts = [str(c.get("text") or "") for c in out_cues]
    changed_total = sum(
        max(i2 - i1, 1)
        for tag, i1, i2, _j1, _j2 in difflib.SequenceMatcher(None, orig_texts, final_texts, autojunk=False).get_opcodes()
        if tag != "equal"
    )
    return {
        "ok": True,
        "cues": out_cues,
        "changed_count": changed_total,
        "resegmented": bool(resegment and did_structural_change),
        "used_ai": used_ai,
        "ai_model": used_model_name,
        "escalated_from": escalated_from,
        "changes": changes[:80],
    }


def start_transcribe_job(
    cfg: dict[str, Any],
    video_path: str,
    script_text: str = "",
    fps: float = 30.0,
    output_language: str = "zh-Hans",
    ai_proofread: bool = True,
) -> dict[str, Any]:
    """Start async 5-stage subtitle generation job (always script-aligned when mounted, AI semantic polish even without script)."""
    import packaging

    job_id = f"subjob_{uuid.uuid4().hex[:10]}"
    lang_mode = output_language if output_language in ("zh-Hans", "zh-Hant", "auto") else "zh-Hans"
    has_script = bool((script_text or "").strip())
    job_state = {
        "job_id": job_id,
        "status": "running",
        "progress": 5,
        "stage": "1/5 提取 16kHz 人声音频与 20ms 能量波形...",
        "cues": [],
        "corrections": [],
        "stats": {},
        "error": "",
    }
    with _SUB_JOBS_LOCK:
        _SUB_JOBS[job_id] = job_state

    def _is_cancelled() -> bool:
        with _SUB_JOBS_LOCK:
            return job_id in _SUB_JOBS_CANCELLED

    def _update(pct: int, stage: str) -> None:
        with _SUB_JOBS_LOCK:
            if job_id in _SUB_JOBS and _SUB_JOBS[job_id].get("status") == "running":
                _SUB_JOBS[job_id]["progress"] = pct
                _SUB_JOBS[job_id]["stage"] = stage

    def _worker() -> None:
        t0 = time.time()
        try:
            rms, dur, wav_path = extract_16k_wav_and_rms(cfg, video_path)
            if _is_cancelled():
                raise RuntimeError("SUBTITLE_CANCELLED")
            _update(15, "2/5 加载本地 Whisper 声学模型...")
            terms = extract_domain_terms(script_text, max_terms=56) if has_script else []
            terms_clause = ("术语词表：" + "、".join(terms[:32]) + "。") if terms else ""
            if lang_mode == "zh-Hant":
                prompt = f"{terms_clause}繁體中文視頻口播，請嚴格保留上述中英文專有名詞拼寫並輸出台灣標準繁體。"
            elif lang_mode == "auto":
                prompt = terms_clause
            else:
                prompt = f"{terms_clause}简体中文视频口播，请严格保留上述中英文专有名词拼写。"
            words = run_chunked_asr(
                cfg,
                wav_path,
                rms,
                dur,
                initial_prompt=prompt,
                progress_cb=_update,
                output_language=lang_mode,
                cancel_check=_is_cancelled,
                job_id=job_id,
            )
            if _is_cancelled():
                raise RuntimeError("SUBTITLE_CANCELLED")

            _update(66, "3/5 逐字稿术语对齐与智能断句..." if has_script else "3/5 英文整词重组与智能断句...")
            corrections: list[dict[str, str]] = []
            if has_script:
                words, corrections = _map_script_terminology_onto_words(words, script_text)

            learned_job = load_learned_subtitle_rules(cfg)
            soft_job = max(13, min(16, int(learned_job.get("soft_max_chars") or 13)))
            hard_job = max(soft_job + 2, min(17, soft_job + 3))
            raw_cues = segment_words_into_edus(words, rms, soft_max_chars=soft_job, hard_max_chars=hard_job, script_text=script_text)
            if _is_cancelled():
                raise RuntimeError("SUBTITLE_CANCELLED")

            used_ai_flag = False
            ai_model_used = ""
            # Always run script alignment & proofreading when script is mounted;
            # also run pure AI semantic proofreading when no script is mounted & ai_proofread is enabled.
            if has_script or ai_proofread:
                _update(74, "4/5 准备 AI 逐字稿精校与断句..." if has_script else "4/5 准备 AI 语义纠错与断句优化...")
                pr = proofread_cues_with_script(
                    cfg,
                    raw_cues,
                    script_text,
                    use_ai=bool(ai_proofread or has_script),
                    progress_cb=_update,
                    video_path=video_path,
                    fps=fps,
                    resegment=False,
                    rms=rms,
                    duration=dur,
                    cancel_check=_is_cancelled,
                    calibrate=False,
                )
                raw_cues = pr["cues"]
                used_ai_flag = bool(pr.get("used_ai"))
                ai_model_used = str(pr.get("ai_model") or "")
                corrections.extend(pr.get("changes") or [])

            if _is_cancelled():
                raise RuntimeError("SUBTITLE_CANCELLED")

            _update(92, "5/5 20ms 声学气口波形校准与帧网格锁定...")
            final_cues = calibrate_cues_to_waveform(raw_cues, rms, dur, fps=fps, cfg=cfg)
            if lang_mode == "zh-Hant":
                for c in final_cues:
                    c["text"] = _simp_to_trad(str(c.get("text") or ""))
            save_subtitle_baseline(cfg, video_path, final_cues)

            elapsed = round(time.time() - t0, 2)
            if has_script and used_ai_flag:
                mode_label = f"逐字稿+AI精校 · {ai_model_used}" if ai_model_used else "逐字稿+AI精校"
            elif has_script:
                mode_label = "逐字稿对齐校准"
            elif used_ai_flag:
                mode_label = f"AI语义精校 · {ai_model_used}" if ai_model_used else "AI语义精校"
            else:
                mode_label = "本地声学校准"

            with _SUB_JOBS_LOCK:
                _SUB_JOBS[job_id].update({
                    "status": "done",
                    "progress": 100,
                    "stage": f"完成：共 {len(final_cues)} 条字幕（{mode_label} · 耗时 {elapsed}s）",
                    "cues": final_cues,
                    "corrections": corrections,
                    "stats": {
                        "count": len(final_cues),
                        "space_count": sum(1 for c in final_cues if c.get("has_internal_space")),
                        "duration": round(dur, 2),
                        "elapsed_sec": elapsed,
                        "fps": fps,
                        "used_ai": used_ai_flag,
                        "ai_model": ai_model_used,
                        "has_script": has_script,
                    },
                })
        except Exception as exc:
            if "SUBTITLE_CANCELLED" in str(exc) or _is_cancelled():
                with _SUB_JOBS_LOCK:
                    _SUB_JOBS[job_id].update({
                        "status": "cancelled",
                        "progress": 0,
                        "stage": "已停止字幕识别",
                        "error": "",
                    })
            else:
                with _SUB_JOBS_LOCK:
                    _SUB_JOBS[job_id].update({
                        "status": "error",
                        "progress": 100,
                        "stage": "字幕识别失败",
                        "error": str(exc),
                    })
        finally:
            with _SUB_JOBS_LOCK:
                _SUB_JOBS_CANCELLED.discard(job_id)
            packaging.unregister_inflight_job(cfg, job_id)

    threading.Thread(target=_worker, daemon=True).start()
    return dict(job_state)


def get_transcribe_job(job_id: str) -> dict[str, Any] | None:
    with _SUB_JOBS_LOCK:
        st = _SUB_JOBS.get(job_id)
        return dict(st) if st else None


_DEFAULT_LEARNED_RULES: dict[str, Any] = {
    "version": 1,
    "onset_bias_sec": 0.0,
    "tail_pad_sec": 0.08,
    "soft_max_chars": 14,
    "term_replacements": {},
    "prompt_hints": [],
    "review_count": 0,
    "last_reviewed_at": "",
    "history": [],
}
_RULES_LOCK = threading.Lock()


def _learned_rules_path(cfg: dict[str, Any]) -> Path:
    return get_data_dir(cfg) / "subtitle_learned_rules.json"


def _baseline_path_for_video(cfg: dict[str, Any], video_path: str) -> Path:
    bdir = get_cache_dirs(cfg)["subtitle_baselines"]
    bdir.mkdir(parents=True, exist_ok=True)
    key = hashlib.sha1(str(video_path or "").strip().encode("utf-8")).hexdigest()[:16]
    return bdir / f"{key}.json"


def load_learned_subtitle_rules(cfg: dict[str, Any]) -> dict[str, Any]:
    rules = json.loads(json.dumps(_DEFAULT_LEARNED_RULES))
    rp = _learned_rules_path(cfg)
    if rp.is_file():
        try:
            loaded = json.loads(rp.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                rules.update({k: loaded[k] for k in rules if k in loaded})
        except Exception:
            pass
    return rules


def save_subtitle_baseline(cfg: dict[str, Any], video_path: str, cues: list[dict[str, Any]]) -> Path | None:
    vp = str(video_path or "").strip()
    if not vp or not cues:
        return None
    try:
        bp = _baseline_path_for_video(cfg, vp)
        compact = [
            {
                "id": str(c.get("id") or ""),
                "lane": int(c.get("lane") or 0),
                "start": round(float(c.get("start") or 0.0), 3),
                "end": round(float(c.get("end") or 0.0), 3),
                "text": str(c.get("text") or ""),
            }
            for c in cues
        ]
        payload = {
            "video_path": vp,
            "created_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "cues": compact,
        }
        tmp = bp.with_suffix(".tmp")
        tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
        tmp.replace(bp)
        return bp
    except Exception:
        return None


def _median(vals: list[float]) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    m = len(s) // 2
    return s[m] if len(s) % 2 == 1 else (s[m - 1] + s[m]) * 0.5


def review_subtitle_corrections(
    cfg: dict[str, Any],
    video_path: str,
    final_cues: list[dict[str, Any]],
    script_text: str = "",
    async_mode: bool = True,
) -> dict[str, Any] | None:
    """
    Compare exported final_cues against the cached auto-generated baseline snapshot.
    When meaningful human corrections are detected (>= 3 edits), distill robust timing priors
    (onset_bias_sec, tail_pad_sec), line-width preferences (soft_max_chars), recurring term fixes,
    and concise AI prompt hints into subtitle_learned_rules.json so future transcriptions improve.
    """
    vp = str(video_path or "").strip()
    if not vp or not final_cues:
        return None

    def _run_review() -> dict[str, Any]:
        bp = _baseline_path_for_video(cfg, vp)
        if not bp.is_file():
            return {"reviewed": False, "reason": "no_baseline"}
        try:
            base_doc = json.loads(bp.read_text(encoding="utf-8"))
            base_cues = base_doc.get("cues") if isinstance(base_doc.get("cues"), list) else []
        except Exception:
            return {"reviewed": False, "reason": "bad_baseline"}
        if not base_cues:
            return {"reviewed": False, "reason": "empty_baseline"}

        base_by_id = {str(c.get("id") or ""): c for c in base_cues if c.get("id")}
        base_by_text: dict[str, list[dict[str, Any]]] = {}
        for c in base_cues:
            base_by_text.setdefault(str(c.get("text") or ""), []).append(c)

        start_deltas: list[float] = []
        end_deltas: list[float] = []
        split_widths: list[float] = []
        text_pairs: list[dict[str, str]] = []
        edit_count = 0

        for fc in final_cues:
            if int(fc.get("lane") or 0) > 0:
                continue
            fid = str(fc.get("id") or "")
            ftxt = str(fc.get("text") or "").strip()
            fst = float(fc.get("start") or 0.0)
            fed = float(fc.get("end") or fst)
            bc = base_by_id.get(fid)
            if not bc and ftxt in base_by_text:
                cands = base_by_text[ftxt]
                near = [x for x in cands if abs(float(x.get("start") or 0.0) - fst) < 2.0]
                if near:
                    bc = min(near, key=lambda x: abs(float(x.get("start") or 0.0) - fst))
            if bc:
                bst = float(bc.get("start") or 0.0)
                bed = float(bc.get("end") or bst)
                btxt = str(bc.get("text") or "").strip()
                ds = fst - bst
                de = fed - bed
                if btxt == ftxt:
                    if abs(ds) > 0.02 and abs(ds) <= 1.2:
                        start_deltas.append(ds)
                        edit_count += 1
                    if abs(de) > 0.02 and abs(de) <= 1.2:
                        end_deltas.append(de)
                        edit_count += 1
                else:
                    edit_count += 1
                    if len(text_pairs) < 40 and abs(len(ftxt) - len(btxt)) <= 12:
                        text_pairs.append({"from": btxt, "to": ftxt})
            else:
                edit_count += 1
                vw = visual_cjk_len(ftxt)
                if 4.0 <= vw <= 18.0:
                    split_widths.append(vw)

        if edit_count < 3:
            return {"reviewed": False, "reason": "insufficient_edits", "edit_count": edit_count}

        med_ds = round(_median(start_deltas), 3) if len(start_deltas) >= 5 else 0.0
        med_de = round(_median(end_deltas), 3) if len(end_deltas) >= 5 else 0.0
        med_vw = round(_median(split_widths), 1) if len(split_widths) >= 5 else 0.0

        distilled_terms: dict[str, str] = {}
        if text_pairs:
            try:
                import models_api
                client, _ = models_api.get_capable_subtitle_ai_client(cfg)
                if getattr(client, "api_key", ""):
                    sys_p = (
                        "你是字幕术语复盘器。根据用户手工修改前后的字幕对照，只提炼可跨视频复用的 1 对 1 明确错词/术语替换：\n"
                        "输出严格 JSON：{\"term_replacements\":{\"错词\":\"正词\"}}\n"
                        "严禁输出单条句子、语气词、口语风格或大小写降级替换；最多 8 条（每条 2-12 字）；没有则返回空对象。"
                    )
                    res = client.chat(sys_p, [{"role": "user", "content": json.dumps(text_pairs[:28], ensure_ascii=False)}], thinking_budget=128)
                    raw = str(getattr(res, "reply", "") or "")
                    l_i, r_i = raw.find("{"), raw.rfind("}")
                    if l_i >= 0 and r_i > l_i:
                        obj = json.loads(raw[l_i : r_i + 1])
                        if isinstance(obj.get("term_replacements"), dict):
                            for k, v in list(obj["term_replacements"].items())[:8]:
                                ks, vs = str(k).strip(), str(v).strip()
                                if not (ks and vs and ks != vs and 2 <= len(ks) <= 14 and len(vs) <= 18):
                                    continue
                                if ks.lower() == vs.lower() and ks.isupper():
                                    continue
                                distilled_terms[ks] = vs
            except Exception:
                pass

        with _RULES_LOCK:
            rules = load_learned_subtitle_rules(cfg)
            if len(start_deltas) >= 12 and abs(med_ds) >= 0.04:
                cur_on = float(rules.get("onset_bias_sec") or 0.0)
                nxt_on = cur_on * 0.80 + (cur_on + med_ds) * 0.20
                rules["onset_bias_sec"] = round(max(-0.08, min(0.08, nxt_on)), 3)
            if len(end_deltas) >= 12 and abs(med_de) >= 0.04:
                cur_tp = float(rules.get("tail_pad_sec") or 0.08)
                nxt_tp = cur_tp * 0.80 + (cur_tp + med_de) * 0.20
                rules["tail_pad_sec"] = round(max(0.04, min(0.16, nxt_tp)), 3)
            if len(split_widths) >= 8:
                cur_sw = float(rules.get("soft_max_chars") or 14)
                nxt_sw = cur_sw * 0.80 + med_vw * 0.20
                rules["soft_max_chars"] = max(13, min(16, int(round(nxt_sw))))

            tr_map = {
                str(k): str(v)
                for k, v in dict(rules.get("term_replacements") or {}).items()
                if not (str(k).lower() == str(v).lower() and str(k).isupper())
            }
            tr_map.update(distilled_terms)
            if len(tr_map) > 64:
                tr_map = dict(list(tr_map.items())[-64:])
            rules["term_replacements"] = tr_map
            # Never persist free-form prompt_hints so self-review cannot induce meta-hallucination
            rules["prompt_hints"] = []

            rules["review_count"] = int(rules.get("review_count") or 0) + 1
            rules["last_reviewed_at"] = time.strftime("%Y-%m-%d %H:%M:%S")
            hist = list(rules.get("history") or [])
            hist.insert(0, {
                "at": rules["last_reviewed_at"],
                "video": Path(vp).name,
                "edits": edit_count,
                "med_start_delta": med_ds,
                "med_end_delta": med_de,
                "med_split_width": med_vw,
                "new_terms": len(distilled_terms),
            })
            rules["history"] = hist[:20]

            rp = _learned_rules_path(cfg)
            rp.parent.mkdir(parents=True, exist_ok=True)
            tmp = rp.with_suffix(".tmp")
            tmp.write_text(json.dumps(rules, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(rp)
        return {"reviewed": True, "rules": rules, "edits": edit_count}

    if async_mode:
        threading.Thread(target=_run_review, daemon=True).start()
        return {"queued": True}
    return _run_review()


def transcribe_tail_from_sec(
    cfg: dict[str, Any],
    video_path: str,
    start_sec: float,
    script_text: str = "",
    fps: float = 30.0,
    output_language: str = "zh-Hans",
    ai_proofread: bool = True,
    progress_cb: Any = None,
) -> dict[str, Any]:
    """
    Re-transcribe and calibrate only the tail `[start_sec, duration]` of a video using the exact
    hybrid verbatim/ad-lib 5-stage pipeline so earlier manually proofread cues can be preserved intact.
    """
    t0 = time.time()
    rms, dur, wav_path = extract_16k_wav_and_rms(cfg, video_path)
    cut = max(0.0, min(dur, float(start_sec or 0.0)))
    has_script = bool((script_text or "").strip())
    lang_mode = str(output_language or "zh-Hans").strip()
    terms = extract_domain_terms(script_text, max_terms=56) if has_script else []
    terms_clause = ("术语词表：" + "、".join(terms[:32]) + "。") if terms else ""
    if lang_mode == "zh-Hant":
        prompt = f"{terms_clause}繁體中文視頻口播，請嚴格保留上述中英文專有名詞拼寫並輸出台灣標準繁體。"
    elif lang_mode == "auto":
        prompt = terms_clause
    else:
        prompt = f"{terms_clause}简体中文视频口播，请严格保留上述中英文专有名词拼写。"

    words = run_chunked_asr(
        cfg,
        wav_path,
        rms,
        dur,
        initial_prompt=prompt,
        progress_cb=progress_cb,
        output_language=lang_mode,
        job_id=f"tail_{uuid.uuid4().hex[:8]}",
        start_sec=cut,
        end_sec=dur,
    )
    corrections: list[dict[str, str]] = []
    if has_script:
        words, corrections = _map_script_terminology_onto_words(words, script_text)

    learned_tail = load_learned_subtitle_rules(cfg)
    soft_tail = max(13, min(16, int(learned_tail.get("soft_max_chars") or 13)))
    hard_tail = max(soft_tail + 2, min(17, soft_tail + 3))
    raw_cues = segment_words_into_edus(words, rms, soft_max_chars=soft_tail, hard_max_chars=hard_tail, script_text=script_text)
    used_ai = False
    ai_model = ""
    if has_script or ai_proofread:
        pr = proofread_cues_with_script(
            cfg,
            raw_cues,
            script_text,
            use_ai=bool(ai_proofread or has_script),
            progress_cb=progress_cb,
            video_path=video_path,
            fps=fps,
            resegment=False,
            rms=rms,
            duration=dur,
            calibrate=False,
        )
        raw_cues = pr["cues"]
        used_ai = bool(pr.get("used_ai"))
        ai_model = str(pr.get("ai_model") or "")
        corrections.extend(pr.get("changes") or [])

    final_cues = calibrate_cues_to_waveform(raw_cues, rms, dur, fps=fps, cfg=cfg)
    # Clamp strictly >= cut to avoid overlapping the user's preserved head
    cleaned_tail: list[dict[str, Any]] = []
    for c in final_cues:
        if float(c.get("end") or 0.0) <= cut + 0.05:
            continue
        if float(c.get("start") or 0.0) < cut:
            c = dict(c)
            c["start"] = round(cut, 3)
            c["start_frame"] = int(round(cut * fps))
            if float(c.get("end") or 0.0) <= float(c["start"]) + 0.08:
                continue
        if lang_mode == "zh-Hant":
            c["text"] = _simp_to_trad(str(c.get("text") or ""))
        cleaned_tail.append(c)
    return {
        "cues": cleaned_tail,
        "corrections": corrections,
        "used_ai": used_ai,
        "ai_model": ai_model,
        "duration": dur,
        "elapsed_sec": round(time.time() - t0, 2),
    }


_LANG_LABELS: dict[str, str] = {
    "en": "自然流畅的英文 (English)",
    "ja": "自然流畅的日文 (日本語)",
    "ko": "自然流畅的韩文 (한국어)",
    "zh-Hant": "台湾标准繁体中文",
    "zh-Hans": "中国大陆标准简体中文",
}


def translate_cues_with_llm(
    cfg: dict[str, Any],
    cues: list[dict[str, Any]],
    target_lang: str = "en",
) -> list[dict[str, Any]]:
    """Batch-translate subtitle cues via configured AI client while preserving exact timestamps and lane-ready structure."""
    import models_api

    client = models_api.get_ai_client(cfg)
    if not getattr(client, "api_key", ""):
        raise ValueError("当前未配置内置 AI 接口密钥，请先在「设置 -> AI 模式」填写 API Key 后再翻译字幕")

    lang_desc = _LANG_LABELS.get(target_lang, target_lang or "English")
    out_cues: list[dict[str, Any]] = []
    batch_size = 35
    for start_idx in range(0, len(cues), batch_size):
        chunk = cues[start_idx : start_idx + batch_size]
        payload_in = [{"idx": i, "text": str(c.get("text") or "")} for i, c in enumerate(chunk)]
        sys_prompt = (
            f"你是资深视频字幕翻译专家。请将输入的 JSON 字幕条目精准翻译为「{lang_desc}」，保持口语简洁自然，绝不合并或拆减条目数量。"
            "仅输出合法 JSON 数组：[{\"idx\":0,\"text\":\"...\"}]，不要输出 Markdown 围栏或多余解释。"
        )
        res = client.chat(sys_prompt, [{"role": "user", "content": json.dumps(payload_in, ensure_ascii=False)}])
        raw = str(getattr(res, "reply", "") or "").strip()
        translated_map: dict[int, str] = {}
        try:
            l_idx = raw.find("[")
            r_idx = raw.rfind("]")
            if l_idx >= 0 and r_idx > l_idx:
                arr = json.loads(raw[l_idx : r_idx + 1])
                if isinstance(arr, list):
                    for item in arr:
                        if isinstance(item, dict) and "idx" in item and "text" in item:
                            translated_map[int(item["idx"])] = str(item["text"]).strip()
        except Exception:
            translated_map = {}

        for i, orig in enumerate(chunk):
            new_cue = dict(orig)
            new_cue["id"] = f"sub_tr_{uuid.uuid4().hex[:8]}"
            new_cue["lane"] = int(orig.get("lane") or 0) + 1 if int(orig.get("lane") or 0) == 0 else int(orig.get("lane") or 1)
            new_cue["text"] = translated_map.get(i) or str(orig.get("text") or "")
            new_cue["mode"] = f"translated:{target_lang}"
            new_cue["words"] = []
            out_cues.append(new_cue)
    return out_cues
