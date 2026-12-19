from __future__ import annotations

import array
import importlib.util
import math
import os
import platform
import re
import shutil
import subprocess
import urllib.request
import uuid
import wave
from pathlib import Path
from typing import Any

from config import get_cache_dirs


def _apply_system_proxy_env() -> None:
    """Propagate macOS system proxy into HTTP(S)_PROXY for HuggingFace weight downloads if unset."""
    proxies = urllib.request.getproxies()
    http_p = proxies.get("http") or ""
    https_p = proxies.get("https") or http_p
    if http_p and not os.environ.get("HTTP_PROXY") and not os.environ.get("http_proxy"):
        os.environ["HTTP_PROXY"] = http_p
    if https_p and not os.environ.get("HTTPS_PROXY") and not os.environ.get("https_proxy"):
        os.environ["HTTPS_PROXY"] = https_p

from edition_defaults import DEFAULT_ASR_DOMAIN_TERMS

_CHAR_STOPWORDS = frozenset(
    "这那写个大小多少一两几每好坏错对别单整文汉书练生熟识本该此其何哪怎"
)

CALLIGRAPHY_TERMS: tuple[str, ...] = DEFAULT_ASR_DOMAIN_TERMS

_FASTER_WHISPER_CACHE: dict[tuple[str, str], Any] = {}


def detect_asr_engine(preferred: str = "auto") -> str:
    """Detect available local ASR backend ('mlx-whisper', 'faster-whisper', or 'none')."""
    pref = (preferred or "auto").strip().lower()
    has_mlx = platform.system() == "Darwin" and platform.machine() == "arm64" and importlib.util.find_spec("mlx_whisper") is not None
    has_fw = importlib.util.find_spec("faster_whisper") is not None

    if pref == "mlx-whisper":
        return "mlx-whisper" if has_mlx else ("faster-whisper" if has_fw else "none")
    if pref == "faster-whisper":
        return "faster-whisper" if has_fw else ("mlx-whisper" if has_mlx else "none")
    if has_mlx:
        return "mlx-whisper"
    if has_fw:
        return "faster-whisper"
    return "none"


def _resolve_ffmpeg_bin() -> str:
    """Resolve absolute ffmpeg path across local helper bin, Homebrew, and PATH."""
    cands = [
        Path(__file__).resolve().parent.parent / "bin" / "ffmpeg",
        Path.home() / ".cosmos-mediavault" / "bin" / "ffmpeg",
        Path("/opt/homebrew/bin/ffmpeg"),
        Path("/usr/local/bin/ffmpeg"),
    ]
    for p in cands:
        try:
            if p.is_file() and os.access(p, os.X_OK):
                return str(p)
        except OSError:
            pass
    return shutil.which("ffmpeg") or "ffmpeg"


def extract_audio_window(
    video_path: Path,
    start_sec: float,
    dur_sec: float,
    out_wav: Path,
) -> bool:
    """Extract 16kHz mono PCM WAV snippet using fast input-side -ss seek."""
    if dur_sec <= 0.2:
        return False
    out_wav.parent.mkdir(parents=True, exist_ok=True)
    cmd = [
        _resolve_ffmpeg_bin(),
        "-hide_banner",
        "-loglevel",
        "error",
        "-ss",
        f"{max(0.0, start_sec):.3f}",
        "-t",
        f"{dur_sec:.3f}",
        "-i",
        str(video_path),
        "-vn",
        "-ac",
        "1",
        "-ar",
        "16000",
        "-c:a",
        "pcm_s16le",
        "-y",
        str(out_wav),
    ]
    proc = subprocess.run(cmd, capture_output=True, text=True, check=False)
    return proc.returncode == 0 and out_wav.exists() and out_wav.stat().st_size > 1024


def extract_head_tail_audio(
    video_path: Path,
    duration: float,
    tmp_dir: Path,
    head_seconds: float = 30.0,
    tail_seconds: float = 30.0,
) -> tuple[Path | None, Path | None]:
    """
    Extract strictly capped head (<=30s) + tail (<=30s) audio windows into data/cache/tmp/.
    Middle segments of long videos are skipped to guarantee constant compute cost.
    """
    token = uuid.uuid4().hex[:10]
    head_wav = tmp_dir / f"asr_{token}_head.wav"
    tail_wav = tmp_dir / f"asr_{token}_tail.wav"

    if duration <= 0.4:
        return None, None

    if duration <= head_seconds:
        ok_h = extract_audio_window(video_path, 0.0, duration, head_wav)
        return (head_wav if ok_h else None), None

    if duration <= head_seconds + tail_seconds:
        ok_h = extract_audio_window(video_path, 0.0, head_seconds, head_wav)
        rem = max(0.0, duration - head_seconds)
        if rem < 5.0:
            # Clips slightly over 30s (e.g. 30.5s): capture the last <=12s so closing speech isn't split into a silent 0.5s sliver
            tail_dur = min(tail_seconds, min(12.0, duration))
            tail_start = max(0.0, duration - tail_dur)
            ok_t = extract_audio_window(video_path, tail_start, tail_dur, tail_wav)
        else:
            ok_t = extract_audio_window(video_path, head_seconds, rem, tail_wav)
        return (head_wav if ok_h else None), (tail_wav if ok_t else None)

    ok_h = extract_audio_window(video_path, 0.0, head_seconds, head_wav)
    tail_start = max(head_seconds, duration - tail_seconds)
    ok_t = extract_audio_window(video_path, tail_start, tail_seconds, tail_wav)
    return (head_wav if ok_h else None), (tail_wav if ok_t else None)


def has_speech_energy(
    wav_path: Path,
    silence_db_threshold: float = -42.0,
    min_voiced_ratio: float = 0.03,
) -> tuple[bool, float]:
    """
    Lightweight pure-stdlib 50ms frame RMS dBFS energy check.
    Returns (has_voice, peak_db) to skip silent / pure room-tone tracks without invoking Whisper.
    """
    if not wav_path.exists():
        return False, -96.0
    try:
        with wave.open(str(wav_path), "rb") as wf:
            rate = wf.getframerate()
            sampwidth = wf.getsampwidth()
            nchannels = wf.getnchannels()
            nframes = wf.getnframes()
            if sampwidth != 2 or nframes == 0:
                return False, -96.0
            raw = wf.readframes(nframes)
    except Exception:
        return False, -96.0

    samples = array.array("h")
    samples.frombytes(raw)
    if nchannels > 1:
        samples = samples[::nchannels]
    total = len(samples)
    if total == 0:
        return False, -96.0

    frame_len = max(160, int(rate * 0.05))  # 50ms window
    voiced_frames = 0
    total_frames = 0
    peak_db = -96.0

    for offset in range(0, total, frame_len):
        chunk = samples[offset : offset + frame_len]
        if not chunk:
            continue
        sum_sq = sum(s * s for s in chunk)
        rms = math.sqrt(sum_sq / len(chunk)) / 32768.0
        db = 20.0 * math.log10(max(rms, 1e-5))
        if db > peak_db:
            peak_db = db
        if db >= silence_db_threshold:
            voiced_frames += 1
        total_frames += 1

    if total_frames == 0:
        return False, -96.0
    ratio = voiced_frames / total_frames
    return (ratio >= min_voiced_ratio), round(peak_db, 1)


def transcribe_wav(
    wav_path: Path,
    engine: str,
    model_size: str,
    whisper_cache_dir: Path,
) -> str:
    """Transcribe short 16kHz WAV snippet using local mlx-whisper or faster-whisper with cache under data/cache/whisper/."""
    _apply_system_proxy_env()
    whisper_cache_dir.mkdir(parents=True, exist_ok=True)
    hub_dir = whisper_cache_dir / "hub"
    hub_dir.mkdir(parents=True, exist_ok=True)
    os.environ["HF_HOME"] = str(whisper_cache_dir)
    os.environ["HF_HUB_CACHE"] = str(hub_dir)
    os.environ["HUGGINGFACE_HUB_CACHE"] = str(hub_dir)

    if engine == "mlx-whisper":
        import mlx_whisper

        repo_map = {
            "tiny": "mlx-community/whisper-tiny-mlx",
            "base": "mlx-community/whisper-base-mlx",
            "small": "mlx-community/whisper-small-mlx",
            "medium": "mlx-community/whisper-medium-mlx",
        }
        repo = repo_map.get(model_size, model_size if "/" in model_size else "mlx-community/whisper-base-mlx")
        result = mlx_whisper.transcribe(
            str(wav_path),
            path_or_hf_repo=repo,
            language="zh",
            condition_on_previous_text=False,
        )
        return str((result or {}).get("text") or "").strip()

    if engine == "faster-whisper":
        from faster_whisper import WhisperModel

        cache_key = (model_size, str(whisper_cache_dir))
        model = _FASTER_WHISPER_CACHE.get(cache_key)
        if model is None:
            model = WhisperModel(
                model_size,
                device="cpu",
                compute_type="int8",
                download_root=str(whisper_cache_dir),
            )
            _FASTER_WHISPER_CACHE[cache_key] = model
        segments, _ = model.transcribe(str(wav_path), language="zh", vad_filter=True)
        return " ".join(seg.text.strip() for seg in segments if seg.text.strip()).strip()

    return ""


_HALLUCINATION_RE = re.compile(
    r"(字幕\s*by\s*\S+|索兰娅|请不吝点赞|感谢观看|谢谢观看|订阅本频道|更多精彩|amara\.org|costell!?)",
    flags=re.IGNORECASE,
)


def strip_whisper_hallucinations(text: str) -> str:
    """Remove well-known Whisper silence hallucination phrases from Chinese/English output."""
    cleaned = _HALLUCINATION_RE.sub(" ", str(text or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip(" ,，。!?！？")
    return cleaned


def analyze_take_verdict(
    tail_text: str,
    head_text: str,
    duration: float,
    head_seconds: float,
    negative_keywords: list[str],
    positive_keywords: list[str],
) -> tuple[str, str]:
    """
    Determine closing verdict from tail speech (falling back to end of head speech for <=38s clips).
    Checks negative keywords first to avoid false approvals when speaker corrects themselves.
    """
    closing = tail_text.strip()
    if not closing and duration <= head_seconds + 8.0 and head_text.strip():
        closing = head_text.strip()[-28:]
    elif closing and duration <= head_seconds + 8.0 and head_text.strip():
        # Combine tail + end of head in case the closing phrase straddled the window boundary
        closing = f"{head_text.strip()[-20:]} {closing}".strip()

    if not closing:
        return "neutral", ""

    norm = re.sub(r"[\s,，。！!？?、~]+", "", closing)
    for kw in negative_keywords:
        k = kw.strip()
        if k and k in norm:
            return "negative", k

    for kw in positive_keywords:
        k = kw.strip()
        if k and k in norm:
            return "positive", k

    return "neutral", ""


def extract_calligraphy_keywords(text: str) -> list[str]:
    """Extract target Chinese characters ('X字'), stroke names, brush techniques, and styles from spoken slate."""
    clean = (text or "").strip()
    if not clean:
        return []

    found: list[str] = []
    seen: set[str] = set()

    def _add(tok: str) -> None:
        if tok and tok not in seen:
            seen.add(tok)
            found.append(tok)

    # 1. Extract explicit '<char>字' character names (e.g. '秋字', '永字')
    for m in re.finditer(r"([\u4e00-\u9fff])字", clean):
        ch = m.group(1)
        if ch not in _CHAR_STOPWORDS:
            _add(f"{ch}字")

    # 2. Extract known calligraphy strokes, brush techniques, scripts & materials (longest match priority)
    for term in CALLIGRAPHY_TERMS:
        if term in clean:
            _add(term)

    return found[:12]


def run_video_asr(
    video_path: Path,
    duration: float,
    has_audio: int,
    cfg: dict[str, Any],
) -> dict[str, Any]:
    """
    Run bounded (head <=30s + tail <=30s) local ASR on a video clip.
    Always cleans temp WAV files in data/cache/tmp/ in finally.
    """
    asr_cfg = cfg.get("asr") or {}
    if not asr_cfg.get("enabled", True):
        return {
            "voice_note": "",
            "voice_tail": "",
            "voice_verdict": "skipped",
            "matched_word": "",
            "voice_keywords": [],
            "engine": "disabled",
            "reason": "asr_disabled",
        }

    if not has_audio or duration <= 0.4:
        return {
            "voice_note": "",
            "voice_tail": "",
            "voice_verdict": "silent",
            "matched_word": "",
            "voice_keywords": [],
            "engine": "none",
            "reason": "no_audio",
        }

    engine = detect_asr_engine(str(asr_cfg.get("engine") or "auto"))
    if engine == "none":
        return {
            "voice_note": "",
            "voice_tail": "",
            "voice_verdict": "skipped",
            "matched_word": "",
            "voice_keywords": [],
            "engine": "none",
            "reason": "engine_missing",
        }

    cache_dirs = get_cache_dirs(cfg)
    head_sec = float(asr_cfg.get("head_seconds", 30))
    tail_sec = float(asr_cfg.get("tail_seconds", 30))
    silence_db = float(asr_cfg.get("silence_db_threshold", -42.0))
    min_voiced = float(asr_cfg.get("min_voiced_ratio", 0.03))
    model_size = str(asr_cfg.get("model_size") or "small")

    head_wav: Path | None = None
    tail_wav: Path | None = None
    try:
        head_wav, tail_wav = extract_head_tail_audio(
            video_path=video_path,
            duration=duration,
            tmp_dir=cache_dirs["tmp"],
            head_seconds=head_sec,
            tail_seconds=tail_sec,
        )

        head_voiced, head_peak = has_speech_energy(head_wav, silence_db, min_voiced) if head_wav else (False, -96.0)
        tail_voiced, tail_peak = has_speech_energy(tail_wav, silence_db, min_voiced) if tail_wav else (False, -96.0)

        if not head_voiced and not tail_voiced:
            return {
                "voice_note": "",
                "voice_tail": "",
                "voice_verdict": "silent",
                "matched_word": "",
                "voice_keywords": [],
                "engine": engine,
                "reason": "silence",
                "peak_db": max(head_peak, tail_peak),
            }

        head_text = strip_whisper_hallucinations(
            transcribe_wav(head_wav, engine, model_size, cache_dirs["whisper"]) if (head_wav and head_voiced) else ""
        )
        tail_text = strip_whisper_hallucinations(
            transcribe_wav(tail_wav, engine, model_size, cache_dirs["whisper"]) if (tail_wav and tail_voiced) else ""
        )

        neg_kws = list(asr_cfg.get("negative_keywords") or ["不行", "没用", "废了", "重拍", "再来一条", "重来", "算了"])
        pos_kws = list(asr_cfg.get("positive_keywords") or ["好的", "可以", "过了", "保一条", "漂亮", "行"])

        verdict, matched = analyze_take_verdict(
            tail_text=tail_text,
            head_text=head_text,
            duration=duration,
            head_seconds=head_sec,
            negative_keywords=neg_kws,
            positive_keywords=pos_kws,
        )
        keywords = extract_calligraphy_keywords(f"{head_text} {tail_text}")
        reason = "transcribed" if (head_text or tail_text) else "empty_transcript"
        return {
            "voice_note": head_text,
            "voice_tail": tail_text,
            "voice_verdict": verdict,
            "matched_word": matched,
            "voice_keywords": keywords,
            "engine": engine,
            "reason": reason,
        }
    except Exception as exc:
        return {
            "voice_note": "",
            "voice_tail": "",
            "voice_verdict": "skipped",
            "matched_word": "",
            "voice_keywords": [],
            "engine": engine,
            "reason": f"error:{str(exc)[:180]}",
        }
    finally:
        if head_wav is not None:
            head_wav.unlink(missing_ok=True)
        if tail_wav is not None:
            tail_wav.unlink(missing_ok=True)
