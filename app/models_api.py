from __future__ import annotations

import base64
import hashlib
import json
import re
import ssl
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from config import DEFAULT_AI_PROMPTS

USD_TO_CNY = 7.25


def redact_secrets(text: str) -> str:
    """Redact API keys and bearer tokens from any external error message or URL."""
    cleaned = re.sub(r"([?&]key=)[^&\s\"']+", r"\1REDACTED", str(text or ""))
    cleaned = re.sub(r"(Bearer\s+)[A-Za-z0-9._\-]+", r"\1REDACTED", cleaned)
    cleaned = re.sub(r"(x-api-key['\":\s]+)[A-Za-z0-9._\-]+", r"\1REDACTED", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"\bsk-ant-[A-Za-z0-9._\-]{10,}", "sk-ant-REDACTED", cleaned)
    return cleaned


def _detect_image_mime(image_path: Path) -> str:
    """Detect image MIME type from magic header bytes (falls back to image/jpeg)."""
    try:
        head = image_path.read_bytes()[:12]
        if head.startswith(b"\x89PNG\r\n\x1a\n"):
            return "image/png"
        if len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP":
            return "image/webp"
        if head[:4] in (b"GIF8",):
            return "image/gif"
    except OSError:
        pass
    suf = image_path.suffix.lower()
    if suf == ".png":
        return "image/png"
    if suf == ".webp":
        return "image/webp"
    return "image/jpeg"


def detect_advanced_protocol(base_url: str, model: str) -> str:
    """Detect native protocol for Mode A (先进 AI): 'gemini' | 'anthropic' | 'openai_compat'."""
    u = (base_url or "").strip().lower()
    m = (model or "").strip().lower()
    if "openrouter.ai" in u or "api.openai.com" in u or "api.x.ai" in u:
        return "openai_compat"
    if "anthropic.com" in u or (m.startswith("claude") and "/" not in m):
        return "anthropic"
    if "googleapis.com" in u or "generativelanguage" in u or "/v1beta" in u:
        return "gemini"
    if not u:
        return "gemini" if (not m or "gemini" in m) else "openai_compat"
    if m.startswith("gemini") and "/" not in m and "openai" not in u:
        return "gemini"
    return "openai_compat"


def get_model_pricing(model: str) -> dict[str, Any]:
    """Return estimated USD pricing per 1M tokens for a model ID (unified USD)."""
    low = (model or "").lower()
    if "embedding" in low:
        in_usd, out_usd, tier = 0.02, 0.00, "语义向量"
    elif "claude" in low:
        if "haiku" in low:
            in_usd, out_usd, tier = 0.80, 4.00, "轻量快速"
        elif "opus" in low:
            in_usd, out_usd, tier = 15.00, 75.00, "旗舰高精度"
        else:
            in_usd, out_usd, tier = 3.00, 15.00, "旗舰多模态"
    elif "grok" in low:
        in_usd, out_usd, tier = 0.30, 0.50, "高速多模态"
    elif "gpt-" in low or low.startswith(("o3", "o4")):
        if "mini" in low or "nano" in low:
            in_usd, out_usd, tier = 0.15, 0.60, "高性价比"
        else:
            in_usd, out_usd, tier = 2.50, 10.00, "旗舰多模态"
    elif "flash-lite" in low or "lite" in low:
        in_usd, out_usd, tier = 0.075, 0.30, "极速高性价比"
    elif "flash" in low:
        in_usd, out_usd, tier = 0.15, 0.60, "均衡主力"
    elif "pro" in low:
        in_usd, out_usd, tier = 1.25, 5.00, "旗舰高精度"
    elif "qwen" in low or "glm" in low or "doubao" in low:
        in_usd, out_usd, tier = 0.14, 0.42, "传统多模态"
    else:
        in_usd, out_usd, tier = 0.15, 0.60, "标准多模态"

    return {
        "input_per_1m_usd": in_usd,
        "output_per_1m_usd": out_usd,
        "tier": tier,
        "hint": f"约 ${in_usd}/M输入 · ${out_usd}/M输出",
    }


def estimate_cost_usd(model: str, prompt_tokens: int, output_tokens: int) -> float:
    p = get_model_pricing(model)
    cost = (max(0, prompt_tokens) / 1_000_000.0) * p["input_per_1m_usd"] + (
        max(0, output_tokens) / 1_000_000.0
    ) * p["output_per_1m_usd"]
    return round(cost, 8)


def _make_httpx_client(timeout: Any = 30.0, follow_redirects: bool = True) -> httpx.Client:
    """Create httpx.Client honoring macOS System Proxy settings if env proxies are unset."""
    proxies = urllib.request.getproxies()
    proxy_url = proxies.get("https") or proxies.get("http") or proxies.get("all")
    if proxy_url and (
        proxy_url.startswith("http://")
        or proxy_url.startswith("https://")
        or proxy_url.startswith("socks5://")
    ):
        return httpx.Client(timeout=timeout, proxy=proxy_url, follow_redirects=follow_redirects)
    return httpx.Client(timeout=timeout, follow_redirects=follow_redirects)


_RETRYABLE_HTTP_STATUS = frozenset({429, 500, 502, 503, 504})


def _post_with_retry(
    url: str,
    *,
    timeout: float,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    json_payload: dict[str, Any] | None = None,
    max_attempts: int = 3,
) -> httpx.Response:
    """POST with a fresh httpx.Client per attempt, retrying transient SSL/EOF/network/429/5xx errors."""
    backoffs = (1.2, 2.5, 4.0)
    last_exc: Exception | None = None
    resp: httpx.Response | None = None
    for attempt in range(max(1, max_attempts)):
        try:
            with _make_httpx_client(timeout=timeout) as client:
                resp = client.post(url, params=params, headers=headers, json=json_payload)
            if resp.status_code not in _RETRYABLE_HTTP_STATUS or attempt == max_attempts - 1:
                return resp
        except (httpx.TransportError, httpx.TimeoutException, ssl.SSLError, ConnectionError, OSError) as exc:
            last_exc = exc
            if attempt == max_attempts - 1:
                raise
        time.sleep(backoffs[min(attempt, len(backoffs) - 1)])
    if resp is not None:
        return resp
    assert last_exc is not None
    raise last_exc


@dataclass
class VisionResult:
    """Normalized structured output returned by all multimodal vision adapters."""

    is_broll: bool
    summary: str
    tags: list[str]
    confidence: float
    provider: str
    model: str
    raw_text: str = ""
    prompt_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    switched_from: str = ""
    quality_verdict: str = "pass"
    quality_reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "is_broll": self.is_broll,
            "summary": self.summary,
            "tags": self.tags,
            "confidence": self.confidence,
            "provider": self.provider,
            "model": self.model,
            "prompt_tokens": self.prompt_tokens,
            "output_tokens": self.output_tokens,
            "total_tokens": self.total_tokens,
            "estimated_cost_usd": self.estimated_cost_usd,
            "switched_from": self.switched_from,
            "quality_verdict": self.quality_verdict,
            "quality_reason": self.quality_reason,
        }


@dataclass
class ChatResult:
    """Normalized assistant chat output with referenced asset IDs and token usage."""

    reply: str
    recommended_asset_ids: list[int] = field(default_factory=list)
    provider: str = ""
    model: str = ""
    prompt_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    estimated_cost_usd: float = 0.0
    switched_from: str = ""


def build_vision_prompt(
    media_type: str,
    is_contact_sheet: bool,
    frame_count: int,
    duration: float,
    category_hint: str = "",
    voice_note: str = "",
    voice_keywords: list[str] | None = None,
    custom_prompts: dict[str, Any] | None = None,
) -> str:
    """
    Construct concise Chinese vision prompt using customizable system guidance from Settings
    while enforcing the strict JSON output contract required by the scanner parser.
    """
    _ = voice_keywords
    cp = custom_prompts if isinstance(custom_prompts, dict) else {}
    hint_block = f"\n分类侧重：{category_hint.strip()}" if category_hint.strip() else ""

    if media_type == "image":
        base_inst = str(cp.get("image_vision") or "").strip() or str(DEFAULT_AI_PROMPTS["image_vision"])
        return (
            f"{base_inst}"
            f"{hint_block}\n\n"
            "必须严格只输出合法 JSON 对象（不要使用 markdown 代码块）：\n"
            '{"is_broll": true, "summary": "极简深色科技感活动海报主视觉，中央可见「保持好奇」字样", "tags": ["海报设计", "深蓝渐变", "视觉参考", "排版"], "confidence": 0.95}'
        )

    grid_desc = "2×2 四宫格" if frame_count <= 4 else "3×2 六宫格"
    seq_desc = (
        f"这是一段 {duration:.1f} 秒视频按时间先后拼接的 {grid_desc} 帧图（序号 1→{frame_count}）。"
        if is_contact_sheet
        else f"这是一段 {duration:.1f} 秒视频的代表帧。"
    )
    include_voice = bool(cp.get("include_voice_in_vision", DEFAULT_AI_PROMPTS["include_voice_in_vision"]))
    clean_voice = (voice_note or "").strip()
    voice_block = (
        f"\n参考口播文案（本地转写可能含少量同音字误差，请以画面为准）：{clean_voice[:160]}"
        if include_voice and clean_voice
        else ""
    )
    base_inst = str(cp.get("video_vision") or "").strip() or str(DEFAULT_AI_PROMPTS["video_vision"])
    return (
        f"{base_inst}\n\n"
        f"{seq_desc}{hint_block}{voice_block}\n\n"
        "必须严格只输出合法 JSON 对象（不要使用 markdown 代码块，quality_verdict 只能为 \"pass\" | \"review\" | \"reject\"）：\n"
        '{"is_broll": true, "summary": "黄昏海边延时摄影全景镜头", "tags": ["延时摄影", "海景", "黄昏", "空镜"], "confidence": 0.94, "quality_verdict": "pass", "quality_reason": ""}'
    )


def parse_ai_json(raw_text: str) -> dict[str, Any]:
    """Parse and normalize strict JSON from LLM response text."""
    text = (raw_text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
        text = re.sub(r"\s*```$", "", text)

    # Extract outermost JSON object if extra prose slipped in
    match = re.search(r"\{[\s\S]*\}", text)
    if not match:
        raise ValueError(f"AI 返回内容未包含合法 JSON 对象: {text[:200]}")

    data = json.loads(match.group(0))
    if not isinstance(data, dict):
        raise ValueError("AI 返回 JSON 根节点必须为对象")

    raw_broll = data.get("is_broll", True)
    if isinstance(raw_broll, str):
        is_broll = raw_broll.strip().lower() not in ("false", "0", "no", "否")
    else:
        is_broll = bool(raw_broll)

    summary = str(data.get("summary") or "").strip()
    raw_tags = data.get("tags") or []
    if isinstance(raw_tags, str):
        tags = [t.strip() for t in re.split(r"[,，、\s]+", raw_tags) if t.strip()]
    elif isinstance(raw_tags, list):
        tags = [str(t).strip() for t in raw_tags if str(t).strip()]
    else:
        tags = []

    # Deduplicate tags preserving order
    seen: set[str] = set()
    unique_tags: list[str] = []
    for tag in tags:
        if tag not in seen:
            seen.add(tag)
            unique_tags.append(tag)

    try:
        confidence = float(data.get("confidence", 0.85))
    except (TypeError, ValueError):
        confidence = 0.85
    confidence = max(0.0, min(1.0, round(confidence, 4)))

    raw_qv = str(data.get("quality_verdict") or "pass").strip().lower()
    if raw_qv in ("reject", "rejected", "fail", "discard", "废片", "丢弃"):
        quality_verdict = "reject"
    elif raw_qv in ("review", "pending", "pending_review", "warn", "待确认", "疑似"):
        quality_verdict = "review"
    else:
        quality_verdict = "pass"
    quality_reason = "" if quality_verdict == "pass" else str(data.get("quality_reason") or "").strip()[:30]

    return {
        "is_broll": is_broll,
        "summary": summary,
        "tags": unique_tags[:6],
        "confidence": confidence,
        "quality_verdict": quality_verdict,
        "quality_reason": quality_reason,
    }


def _encode_image_b64(image_path: Path) -> str:
    return base64.b64encode(image_path.read_bytes()).decode("ascii")


def _gemini_cost_rank(model_id: str) -> tuple[int, tuple[int, ...], int, str]:
    """
    Rank Gemini models by cost-performance (higher tuple is better when sorted reverse=True):
    Tier 3: flash-lite (cheapest/fastest)
    Tier 2: flash (balanced)
    Tier 1: pro
    """
    low = model_id.lower()
    if "flash-lite" in low:
        tier = 3
    elif "flash" in low:
        tier = 2
    elif "pro" in low:
        tier = 1
    else:
        tier = 0
    is_stable = 1 if ("preview" not in low and "exp" not in low and "image" not in low and "omni" not in low) else 0
    is_latest_alias = 1 if low.endswith("-latest") else 0
    ver_nums = tuple(int(n) for n in re.findall(r"(\d+)", low)[:3])
    return (tier, ver_nums, is_stable * 2 + is_latest_alias, model_id)


def _filter_multimodal_gemini_ids(raw_ids: list[str]) -> list[str]:
    kept: list[str] = []
    for mid in raw_ids:
        low = mid.lower()
        if "gemini" not in low:
            continue
        if any(bad in low for bad in ("embedding", "tts", "robotics", "image", "audio", "live", "aqa")):
            continue
        kept.append(mid)
    return kept


class GeminiClient:
    """Google Gemini REST API client (supports sync generateContent, chat, model probing & async batch)."""

    provider_name = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = "gemini-3.5-flash-lite",
        base_url: str = "https://generativelanguage.googleapis.com/v1beta",
        timeout: float = 90.0,
        auto_fallback: bool = True,
    ) -> None:
        self.api_key = (api_key or "").strip()
        self.model = (model or "gemini-3.5-flash-lite").strip()
        self.base_url = (base_url or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
        self.timeout = timeout
        self.auto_fallback = auto_fallback

    def _build_generate_payload(self, image_path: Path, prompt: str) -> dict[str, Any]:
        b64 = _encode_image_b64(image_path)
        return {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"text": prompt},
                        {
                            "inlineData": {
                                "mimeType": "image/jpeg",
                                "data": b64,
                            }
                        },
                    ],
                }
            ],
            "generationConfig": {
                "temperature": 0.2,
                "maxOutputTokens": 1536,
                "responseMimeType": "application/json",
            },
        }

    @staticmethod
    def _is_model_retired_response(status_code: int, body_text: str) -> bool:
        if status_code not in (404, 410):
            return False
        low = (body_text or "").lower()
        return any(
            k in low
            for k in ("no longer available", "not found", "deprecated", "retired", "is not supported")
        )

    def _pick_best_value_fallback(self, exclude_model: str, error_text: str = "") -> str | None:
        """Pick the best-value live callable Gemini model when the configured model is retired."""
        preferred: list[str] = [
            "gemini-3.5-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-3.8-flash",
            "gemini-3.5-flash",
            "gemini-flash-latest",
        ]
        # Also inspect models listed by /models and Google's own error recommendation
        rec_match = re.search(r"models/([a-zA-Z0-9._-]+)", error_text or "")
        listed: list[str] = []
        try:
            with _make_httpx_client(timeout=12.0) as client:
                rl = client.get(f"{self.base_url}/models", params={"key": self.api_key, "pageSize": 100})
                if rl.status_code == 200:
                    raw_ids = [
                        str(m.get("name") or "").removeprefix("models/")
                        for m in (rl.json().get("models") or [])
                        if "generateContent" in (m.get("supportedGenerationMethods") or [])
                    ]
                    listed = sorted(_filter_multimodal_gemini_ids(raw_ids), key=_gemini_cost_rank, reverse=True)
        except Exception:
            listed = []

        candidates: list[str] = []
        for m in preferred + listed + ([rec_match.group(1)] if rec_match else []):
            if m and m != exclude_model and m not in candidates and not m.startswith("gemini-2.5-flash"):
                candidates.append(m)

        with _make_httpx_client(timeout=12.0) as client:
            for cand in candidates[:8]:
                try:
                    r = client.post(
                        f"{self.base_url}/models/{cand}:generateContent",
                        params={"key": self.api_key},
                        json={"contents": [{"role": "user", "parts": [{"text": "ok"}]}], "generationConfig": {"maxOutputTokens": 64}},
                    )
                    if r.status_code == 200:
                        return cand
                except Exception:
                    continue
        return None

    def _post_generate(self, payload: dict[str, Any]) -> tuple[dict[str, Any], str, str]:
        """POST :generateContent with automatic retired-model fallback & secret-redacted errors."""
        if not self.api_key:
            raise RuntimeError("未配置 Gemini API Key（可在系统设置填写或设置环境变量 GEMINI_API_KEY）")

        used_model = self.model
        switched_from = ""
        url = f"{self.base_url}/models/{used_model}:generateContent"
        resp = _post_with_retry(
            url,
            timeout=self.timeout,
            params={"key": self.api_key},
            json_payload=payload,
        )
        if resp.status_code != 200 and self.auto_fallback and self._is_model_retired_response(resp.status_code, resp.text):
            fallback = self._pick_best_value_fallback(used_model, resp.text)
            if fallback:
                switched_from = used_model
                used_model = fallback
                self.model = fallback
                url2 = f"{self.base_url}/models/{used_model}:generateContent"
                resp = _post_with_retry(
                    url2,
                    timeout=self.timeout,
                    params={"key": self.api_key},
                    json_payload=payload,
                )

        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"Gemini HTTP {resp.status_code} ({used_model}): {resp.text[:280]}"))
        return resp.json(), used_model, switched_from

    @staticmethod
    def _extract_usage(body: dict[str, Any]) -> tuple[int, int, int]:
        meta = body.get("usageMetadata") or {}
        pt = int(meta.get("promptTokenCount") or 0)
        cand = int(meta.get("candidatesTokenCount") or 0)
        thoughts = int(meta.get("thoughtsTokenCount") or 0)
        ot = cand + thoughts
        tt = int(meta.get("totalTokenCount") or (pt + ot))
        return pt, ot, tt

    def analyze_image(self, image_path: Path, prompt: str) -> VisionResult:
        payload = self._build_generate_payload(image_path, prompt)
        body, used_model, switched_from = self._post_generate(payload)
        raw_text = self._extract_text(body)
        parsed = parse_ai_json(raw_text)
        pt, ot, tt = self._extract_usage(body)
        return VisionResult(
            is_broll=parsed["is_broll"],
            summary=parsed["summary"],
            tags=parsed["tags"],
            confidence=parsed["confidence"],
            provider=self.provider_name,
            model=used_model,
            raw_text=raw_text,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(used_model, pt, ot),
            switched_from=switched_from,
            quality_verdict=parsed["quality_verdict"],
            quality_reason=parsed["quality_reason"],
        )

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        thinking_budget: int | None = None,
    ) -> ChatResult:
        if not self.api_key:
            raise RuntimeError("未配置 Gemini API Key（可在系统设置填写或设置环境变量 GEMINI_API_KEY）")
        contents: list[dict[str, Any]] = []
        for msg in messages:
            role = "model" if msg.get("role") == "assistant" else "user"
            txt = str(msg.get("content") or "").strip()
            if txt:
                contents.append({"role": role, "parts": [{"text": txt}]})
        if not contents:
            raise ValueError("对话消息不能为空")

        gen_cfg: dict[str, Any] = {
            "temperature": 0.35,
            "maxOutputTokens": 4096 if not is_lightweight_model(self.model) else 2048,
            "responseMimeType": "application/json",
        }
        if thinking_budget is not None:
            gen_cfg["thinkingConfig"] = {"thinkingBudget": max(0, int(thinking_budget))}
        payload: dict[str, Any] = {
            "systemInstruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": gen_cfg,
        }
        try:
            body, used_model, switched_from = self._post_generate(payload)
        except RuntimeError as exc:
            if "thinkingConfig" in gen_cfg and ("thinkingConfig" in str(exc) or "thinking" in str(exc).lower() or "HTTP 400" in str(exc)):
                gen_cfg.pop("thinkingConfig", None)
                body, used_model, switched_from = self._post_generate(payload)
            else:
                raise
        raw_text = self._extract_text(body)
        pt, ot, tt = self._extract_usage(body)

        reply = raw_text.strip()
        rec_ids: list[int] = []
        try:
            clean = reply
            if clean.startswith("```"):
                clean = re.sub(r"^```(?:json)?\s*", "", clean, flags=re.IGNORECASE)
                clean = re.sub(r"\s*```$", "", clean)
            match = re.search(r"\{[\s\S]*\}", clean)
            if match:
                data = json.loads(match.group(0))
                if isinstance(data, dict):
                    reply = str(data.get("reply") or data.get("answer") or reply).strip()
                    raw_ids = data.get("recommended_asset_ids") or data.get("asset_ids") or []
                    if isinstance(raw_ids, list):
                        for x in raw_ids:
                            try:
                                aid = int(x)
                                if aid not in rec_ids:
                                    rec_ids.append(aid)
                            except (TypeError, ValueError):
                                pass
        except Exception:
            pass

        return ChatResult(
            reply=reply,
            recommended_asset_ids=rec_ids[:12],
            provider=self.provider_name,
            model=used_model,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(used_model, pt, ot),
            switched_from=switched_from,
        )

    @staticmethod
    def _extract_text(body: dict[str, Any]) -> str:
        candidates = body.get("candidates") or []
        if not candidates:
            raise ValueError(f"Gemini 未返回 candidates: {json.dumps(body, ensure_ascii=False)[:300]}")
        parts = candidates[0].get("content", {}).get("parts") or []
        non_thought = [str(p.get("text") or "") for p in parts if p.get("text") and not p.get("thought")]
        if non_thought:
            return "".join(non_thought)
        return "".join(str(p.get("text") or "") for p in parts)

    def submit_batch(
        self,
        items: list[tuple[str, Path, str]],
        display_name: str = "mediavault-batch",
    ) -> dict[str, Any]:
        """Submit inline batch requests via Gemini Batch API (50% cost)."""
        if not self.api_key:
            raise RuntimeError("未配置 Gemini API Key，无法提交 Batch 批处理任务")

        inline_requests = []
        for asset_uid, image_path, prompt in items:
            inline_requests.append(
                {
                    "metadata": {"asset_uid": asset_uid},
                    "request": self._build_generate_payload(image_path, prompt),
                }
            )

        url = f"{self.base_url}/models/{self.model}:batchGenerateContent"
        payload = {
            "batch": {
                "display_name": display_name,
                "input_config": {
                    "requests": {
                        "requests": inline_requests,
                    }
                },
            }
        }
        with _make_httpx_client(timeout=max(self.timeout, 120.0)) as client:
            resp = client.post(url, params={"key": self.api_key}, json=payload)
            if resp.status_code != 200:
                raise RuntimeError(redact_secrets(f"Batch 提交失败 HTTP {resp.status_code}: {resp.text[:280]}"))
            return resp.json()

    def poll_batch(self, job_name: str) -> dict[str, Any]:
        """Fetch Gemini Batch job state and parse completed inline responses if finished."""
        if not self.api_key:
            raise RuntimeError("未配置 Gemini API Key，无法查询 Batch 任务")
        clean_name = job_name.lstrip("/")
        url = f"{self.base_url}/{clean_name}"
        with _make_httpx_client(timeout=self.timeout) as client:
            resp = client.get(url, params={"key": self.api_key})
            if resp.status_code != 200:
                raise RuntimeError(redact_secrets(f"Batch 查询失败 HTTP {resp.status_code}: {resp.text[:280]}"))
            body = resp.json()

        metadata = body.get("metadata") or {}
        state = body.get("state") or metadata.get("state") or ("JOB_STATE_SUCCEEDED" if body.get("done") else "JOB_STATE_RUNNING")
        results: dict[str, VisionResult | str] = {}

        resp_obj = body.get("response") or {}
        inlined = (
            (resp_obj.get("inlinedResponses") or {}).get("inlinedResponses")
            or ((body.get("dest") or {}).get("inlinedResponses"))
            or []
        )
        for entry in inlined:
            uid = (entry.get("metadata") or {}).get("asset_uid", "")
            if not uid:
                continue
            if entry.get("error"):
                results[uid] = redact_secrets(f"Batch error: {entry['error']}")
                continue
            try:
                resp_inner = entry.get("response") or {}
                raw_text = self._extract_text(resp_inner)
                parsed = parse_ai_json(raw_text)
                pt, ot, tt = self._extract_usage(resp_inner)
                # Batch API costs 50%
                cost = round(estimate_cost_usd(self.model, pt, ot) * 0.5, 8)
                results[uid] = VisionResult(
                    is_broll=parsed["is_broll"],
                    summary=parsed["summary"],
                    tags=parsed["tags"],
                    confidence=parsed["confidence"],
                    provider=self.provider_name,
                    model=self.model,
                    raw_text=raw_text,
                    prompt_tokens=pt,
                    output_tokens=ot,
                    total_tokens=tt,
                    estimated_cost_usd=cost,
                    quality_verdict=parsed["quality_verdict"],
                    quality_reason=parsed["quality_reason"],
                )
            except Exception as exc:
                results[uid] = f"解析失败: {redact_secrets(str(exc))}"

        return {
            "job_name": body.get("name") or job_name,
            "state": state,
            "done": bool(body.get("done", state in ("JOB_STATE_SUCCEEDED", "JOB_STATE_FAILED", "JOB_STATE_CANCELLED"))),
            "results": results,
            "raw": body,
        }

    def test_connection(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "未填写 Gemini API Key"
        url = f"{self.base_url}/models/{self.model}:generateContent"
        try:
            t0 = time.monotonic()
            with _make_httpx_client(timeout=15.0) as client:
                resp = client.post(
                    url,
                    params={"key": self.api_key},
                    json={"contents": [{"role": "user", "parts": [{"text": "请回复ok"}]}], "generationConfig": {"maxOutputTokens": 64}},
                )
                ms = int((time.monotonic() - t0) * 1000)
                if resp.status_code == 200:
                    pricing = get_model_pricing(self.model)
                    return True, f"模型 {self.model} 实测调用成功 ({ms}ms · {pricing['hint']})"
                if self._is_model_retired_response(resp.status_code, resp.text):
                    fb = self._pick_best_value_fallback(self.model, resp.text)
                    hint = f"，建议切换为可用高性价比模型：{fb}" if fb else ""
                    return False, f"模型 {self.model} 已被官方下线/不可用 (HTTP {resp.status_code}){hint}"
                return False, redact_secrets(f"HTTP {resp.status_code}: {resp.text[:220]}")
        except Exception as exc:
            return False, f"请求异常: {redact_secrets(str(exc))}"


class OpenAICompatClient:
    """OpenAI-compatible multimodal client (OpenAI / OpenRouter / Qwen-VL / GLM-4V / Doubao / Ollama)."""

    provider_name = "openai_compat"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 90.0,
    ) -> None:
        raw_url = (base_url or "https://dashscope.aliyuncs.com/compatible-mode/v1").strip().rstrip("/")
        if raw_url.endswith("/chat/completions"):
            raw_url = raw_url[: -len("/chat/completions")]
        self.base_url = raw_url
        self.api_key = (api_key or "").strip()
        self.model = (model or "qwen-vl-plus").strip()
        self.timeout = timeout

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        if "openrouter.ai" in self.base_url.lower():
            headers["HTTP-Referer"] = "https://github.com/lubuxian/paoying"
            headers["X-Title"] = "Paoying"
        return headers

    def _vision_chat_completion(self, image_path: Path, prompt: str) -> tuple[str, int, int, int]:
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise RuntimeError("未配置 OpenAI 兼容接口 API Key")

        b64 = _encode_image_b64(image_path)
        mime = _detect_image_mime(image_path)
        headers = self._build_headers()

        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.2,
            "response_format": {"type": "json_object"},
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "text", "text": prompt},
                        {
                            "type": "image_url",
                            "image_url": {"url": f"data:{mime};base64,{b64}"},
                        },
                    ],
                }
            ],
        }
        url = f"{self.base_url}/chat/completions"
        resp = _post_with_retry(url, timeout=self.timeout, headers=headers, json_payload=payload)
        if resp.status_code == 400 and "response_format" in resp.text:
            payload.pop("response_format", None)
            resp = _post_with_retry(url, timeout=self.timeout, headers=headers, json_payload=payload)
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"OpenAI兼容接口 HTTP {resp.status_code}: {resp.text[:260]}"))
        body = resp.json()

        choices = body.get("choices") or []
        if not choices:
            raise ValueError(f"模型未返回 choices: {json.dumps(body, ensure_ascii=False)[:300]}")
        content = choices[0].get("message", {}).get("content", "")
        if isinstance(content, list):
            raw_text = "".join(str(item.get("text") or "") for item in content if isinstance(item, dict))
        else:
            raw_text = str(content)

        usage = body.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or 0)
        ot = int(usage.get("completion_tokens") or 0)
        tt = int(usage.get("total_tokens") or (pt + ot))
        return raw_text, pt, ot, tt

    def analyze_image(self, image_path: Path, prompt: str) -> VisionResult:
        raw_text, pt, ot, tt = self._vision_chat_completion(image_path, prompt)
        parsed = parse_ai_json(raw_text)
        return VisionResult(
            is_broll=parsed["is_broll"],
            summary=parsed["summary"],
            tags=parsed["tags"],
            confidence=parsed["confidence"],
            provider=self.provider_name,
            model=self.model,
            raw_text=raw_text,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(self.model, pt, ot),
            quality_verdict=parsed["quality_verdict"],
            quality_reason=parsed["quality_reason"],
        )

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        thinking_budget: int | None = None,
    ) -> ChatResult:
        _ = thinking_budget
        if not self.api_key and "localhost" not in self.base_url and "127.0.0.1" not in self.base_url:
            raise RuntimeError("未配置 OpenAI 兼容接口 API Key")
        headers = self._build_headers()

        chat_msgs = [{"role": "system", "content": system_prompt}]
        for m in messages:
            role = "assistant" if m.get("role") == "assistant" else "user"
            txt = str(m.get("content") or "").strip()
            if txt:
                chat_msgs.append({"role": role, "content": txt})

        payload: dict[str, Any] = {
            "model": self.model,
            "temperature": 0.35,
            "response_format": {"type": "json_object"},
            "messages": chat_msgs,
        }
        url = f"{self.base_url}/chat/completions"
        resp = _post_with_retry(url, timeout=self.timeout, headers=headers, json_payload=payload)
        if resp.status_code == 400 and "response_format" in resp.text:
            payload.pop("response_format", None)
            resp = _post_with_retry(url, timeout=self.timeout, headers=headers, json_payload=payload)
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"OpenAI兼容接口 HTTP {resp.status_code}: {resp.text[:260]}"))
        body = resp.json()

        choices = body.get("choices") or []
        raw_text = str((choices[0].get("message", {}) if choices else {}).get("content") or "").strip()
        usage = body.get("usage") or {}
        pt = int(usage.get("prompt_tokens") or 0)
        ot = int(usage.get("completion_tokens") or 0)
        tt = int(usage.get("total_tokens") or (pt + ot))

        reply = raw_text
        rec_ids: list[int] = []
        try:
            match = re.search(r"\{[\s\S]*\}", raw_text)
            if match:
                data = json.loads(match.group(0))
                if isinstance(data, dict):
                    reply = str(data.get("reply") or data.get("answer") or raw_text).strip()
                    raw_ids = data.get("recommended_asset_ids") or data.get("asset_ids") or []
                    if isinstance(raw_ids, list):
                        for x in raw_ids:
                            try:
                                aid = int(x)
                                if aid not in rec_ids:
                                    rec_ids.append(aid)
                            except (TypeError, ValueError):
                                pass
        except Exception:
            pass

        return ChatResult(
            reply=reply,
            recommended_asset_ids=rec_ids[:12],
            provider=self.provider_name,
            model=self.model,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(self.model, pt, ot),
        )

    def test_connection(self) -> tuple[bool, str]:
        headers = self._build_headers()
        try:
            t0 = time.monotonic()
            with _make_httpx_client(timeout=15.0) as client:
                ping_payload = {
                    "model": self.model,
                    "max_tokens": 16,
                    "messages": [{"role": "user", "content": "hi"}],
                }
                chat_resp = client.post(f"{self.base_url}/chat/completions", headers=headers, json=ping_payload)
                ms = int((time.monotonic() - t0) * 1000)
                if chat_resp.status_code == 200:
                    pricing = get_model_pricing(self.model)
                    return True, f"模型 {self.model} 实测调用成功 ({ms}ms · {pricing['hint']})"
                return False, redact_secrets(f"HTTP {chat_resp.status_code}: {chat_resp.text[:220]}")
        except Exception as exc:
            return False, f"请求异常: {redact_secrets(str(exc))}"


class AnthropicClient:
    """Anthropic Claude native REST API client (/v1/messages)."""

    provider_name = "anthropic"

    def __init__(
        self,
        base_url: str,
        api_key: str,
        model: str,
        timeout: float = 90.0,
    ) -> None:
        raw_url = (base_url or "https://api.anthropic.com/v1").strip().rstrip("/")
        if raw_url.endswith("/messages"):
            raw_url = raw_url[: -len("/messages")]
        self.base_url = raw_url
        self.api_key = (api_key or "").strip()
        self.model = (model or "claude-sonnet-4-5").strip()
        self.timeout = timeout

    def _headers(self) -> dict[str, str]:
        return {
            "Content-Type": "application/json",
            "x-api-key": self.api_key,
            "anthropic-version": "2023-06-01",
        }

    def _vision_message(self, image_path: Path, prompt: str) -> tuple[str, int, int, int]:
        if not self.api_key:
            raise RuntimeError("未配置 Claude API Key")
        b64 = _encode_image_b64(image_path)
        mime = _detect_image_mime(image_path)
        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 1024,
            "temperature": 0.2,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {
                            "type": "image",
                            "source": {"type": "base64", "media_type": mime, "data": b64},
                        },
                        {"type": "text", "text": prompt},
                    ],
                }
            ],
        }
        url = f"{self.base_url}/messages"
        resp = _post_with_retry(url, timeout=self.timeout, headers=self._headers(), json_payload=payload)
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"Claude 接口 HTTP {resp.status_code}: {resp.text[:260]}"))
        body = resp.json()
        blocks = body.get("content") or []
        raw_text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
        if not raw_text:
            raise ValueError(f"Claude 未返回文本内容: {json.dumps(body, ensure_ascii=False)[:300]}")
        usage = body.get("usage") or {}
        pt = int(usage.get("input_tokens") or 0)
        ot = int(usage.get("output_tokens") or 0)
        return raw_text, pt, ot, pt + ot

    def analyze_image(self, image_path: Path, prompt: str) -> VisionResult:
        raw_text, pt, ot, tt = self._vision_message(image_path, prompt)
        parsed = parse_ai_json(raw_text)
        return VisionResult(
            is_broll=parsed["is_broll"],
            summary=parsed["summary"],
            tags=parsed["tags"],
            confidence=parsed["confidence"],
            provider=self.provider_name,
            model=self.model,
            raw_text=raw_text,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(self.model, pt, ot),
            quality_verdict=parsed["quality_verdict"],
            quality_reason=parsed["quality_reason"],
        )

    def chat(
        self,
        system_prompt: str,
        messages: list[dict[str, str]],
        thinking_budget: int | None = None,
    ) -> ChatResult:
        _ = thinking_budget
        if not self.api_key:
            raise RuntimeError("未配置 Claude API Key")
        norm_msgs: list[dict[str, str]] = []
        for m in messages:
            role = "assistant" if m.get("role") == "assistant" else "user"
            txt = str(m.get("content") or "").strip()
            if not txt:
                continue
            if not norm_msgs and role == "assistant":
                continue
            if norm_msgs and norm_msgs[-1]["role"] == role:
                norm_msgs[-1]["content"] += "\n" + txt
            else:
                norm_msgs.append({"role": role, "content": txt})
        if not norm_msgs:
            norm_msgs = [{"role": "user", "content": "hi"}]

        payload: dict[str, Any] = {
            "model": self.model,
            "max_tokens": 2048,
            "temperature": 0.35,
            "system": system_prompt,
            "messages": norm_msgs,
        }
        url = f"{self.base_url}/messages"
        resp = _post_with_retry(url, timeout=self.timeout, headers=self._headers(), json_payload=payload)
        if resp.status_code != 200:
            raise RuntimeError(redact_secrets(f"Claude 接口 HTTP {resp.status_code}: {resp.text[:260]}"))
        body = resp.json()
        blocks = body.get("content") or []
        raw_text = "".join(str(b.get("text") or "") for b in blocks if isinstance(b, dict) and b.get("type") == "text").strip()
        usage = body.get("usage") or {}
        pt = int(usage.get("input_tokens") or 0)
        ot = int(usage.get("output_tokens") or 0)
        tt = pt + ot

        reply = raw_text
        rec_ids: list[int] = []
        try:
            match = re.search(r"\{[\s\S]*\}", raw_text)
            if match:
                data = json.loads(match.group(0))
                if isinstance(data, dict):
                    reply = str(data.get("reply") or data.get("answer") or raw_text).strip()
                    raw_ids = data.get("recommended_asset_ids") or data.get("asset_ids") or []
                    if isinstance(raw_ids, list):
                        for x in raw_ids:
                            try:
                                aid = int(x)
                                if aid not in rec_ids:
                                    rec_ids.append(aid)
                            except (TypeError, ValueError):
                                pass
        except Exception:
            pass

        return ChatResult(
            reply=reply,
            recommended_asset_ids=rec_ids[:12],
            provider=self.provider_name,
            model=self.model,
            prompt_tokens=pt,
            output_tokens=ot,
            total_tokens=tt,
            estimated_cost_usd=estimate_cost_usd(self.model, pt, ot),
        )

    def test_connection(self) -> tuple[bool, str]:
        if not self.api_key:
            return False, "未配置 API Key"
        try:
            t0 = time.monotonic()
            with _make_httpx_client(timeout=15.0) as client:
                resp = client.post(
                    f"{self.base_url}/messages",
                    headers=self._headers(),
                    json={
                        "model": self.model,
                        "max_tokens": 16,
                        "messages": [{"role": "user", "content": "hi"}],
                    },
                )
                ms = int((time.monotonic() - t0) * 1000)
                if resp.status_code == 200:
                    pricing = get_model_pricing(self.model)
                    return True, f"模型 {self.model} 实测调用成功 ({ms}ms · {pricing['hint']})"
                return False, redact_secrets(f"HTTP {resp.status_code}: {resp.text[:220]}")
        except Exception as exc:
            return False, f"请求异常: {redact_secrets(str(exc))}"


def is_adaptive_model_enabled(runtime_cfg: dict[str, Any]) -> bool:
    """Return True when adaptive cost-performance model routing is enabled (default True)."""
    return bool((runtime_cfg.get("ai") or {}).get("adaptive_model", True))


_ECONOMY_MODEL_CACHE: dict[tuple[str, str, str], str] = {}
_CAPABLE_SUBTITLE_MODEL_CACHE: dict[tuple[str, str, str, str], str] = {}


def _probe_gemini_model(base_url: str, api_key: str, model_id: str, timeout: float = 8.0) -> bool:
    try:
        url = f"{base_url.rstrip('/')}/models/{model_id}:generateContent"
        with _make_httpx_client(timeout=timeout) as hc:
            r = hc.post(
                url,
                params={"key": api_key},
                json={
                    "contents": [{"role": "user", "parts": [{"text": "ok"}]}],
                    "generationConfig": {"maxOutputTokens": 16},
                },
            )
        return r.status_code == 200
    except Exception:
        return False


def get_ai_client(runtime_cfg: dict[str, Any]) -> GeminiClient | OpenAICompatClient | AnthropicClient:
    """Instantiate active multimodal vision/economy client from runtime config."""
    ai_cfg = runtime_cfg.get("ai", {})
    mode = str(ai_cfg.get("mode", "gemini")).lower()
    if mode == "openai_compat":
        oc = ai_cfg.get("openai_compat", {})
        return OpenAICompatClient(
            base_url=oc.get("base_url", "https://dashscope.aliyuncs.com/compatible-mode/v1"),
            api_key=oc.get("api_key", ""),
            model=oc.get("model", "qwen-vl-plus"),
        )
    gc = ai_cfg.get("gemini", {})
    base_url = gc.get("base_url", "https://generativelanguage.googleapis.com/v1beta")
    model = gc.get("model", "gemini-3.5-flash-lite")
    proto = detect_advanced_protocol(base_url, model)
    if proto == "anthropic":
        return AnthropicClient(
            base_url=base_url or "https://api.anthropic.com/v1",
            api_key=gc.get("api_key", ""),
            model=model or "claude-sonnet-4-5",
        )
    if proto == "openai_compat":
        return OpenAICompatClient(
            base_url=base_url or "https://api.openai.com/v1",
            api_key=gc.get("api_key", ""),
            model=model or "gpt-4.1-mini",
        )
    client = GeminiClient(
        api_key=gc.get("api_key", ""),
        model=model,
        base_url=base_url,
        auto_fallback=bool(ai_cfg.get("auto_fallback_model", True)),
    )
    # In adaptive mode, if configured model is heavier/more expensive than lightweight tier,
    # automatically select & cache the cheapest live callable economy Gemini model.
    if (
        is_adaptive_model_enabled(runtime_cfg)
        and client.api_key
        and not is_lightweight_model(client.model)
    ):
        key_hash = hashlib.sha1(client.api_key.encode("utf-8")).hexdigest()[:10]
        eco_cache_key = (client.provider_name, client.base_url, key_hash)
        cached_eco = _ECONOMY_MODEL_CACHE.get(eco_cache_key)
        if cached_eco:
            return _clone_client_with_model(client, cached_eco) if cached_eco != client.model else client
        eco_candidates = [
            "gemini-3.5-flash-lite",
            "gemini-flash-lite-latest",
            "gemini-3.8-flash",
            "gemini-3.5-flash",
        ]
        winner = ""
        for cand in eco_candidates:
            if _probe_gemini_model(client.base_url, client.api_key, cand, timeout=8.0):
                winner = cand
                break
        if winner:
            _ECONOMY_MODEL_CACHE[eco_cache_key] = winner
            if winner != client.model:
                return _clone_client_with_model(client, winner)
        else:
            _ECONOMY_MODEL_CACHE[eco_cache_key] = client.model
    return client


def is_lightweight_model(model_id: str) -> bool:
    """Return True if the model ID belongs to a lightweight/economy tier that benefits from escalation on complex tasks."""
    low = (model_id or "").strip().lower()
    # Use separator boundaries so 'mini' does NOT falsely match inside 'gemini'!
    return bool(re.search(r"(?:^|[-_./])(?:lite|nano|mini|haiku|turbo|8b|7b)(?:$|[-_./])", low))


def _clone_client_with_model(
    client: GeminiClient | OpenAICompatClient | AnthropicClient,
    model_id: str,
) -> GeminiClient | OpenAICompatClient | AnthropicClient:
    if isinstance(client, GeminiClient):
        return GeminiClient(
            api_key=client.api_key,
            model=model_id,
            base_url=client.base_url,
            timeout=client.timeout,
            auto_fallback=client.auto_fallback,
        )
    if isinstance(client, AnthropicClient):
        return AnthropicClient(
            base_url=client.base_url,
            api_key=client.api_key,
            model=model_id,
            timeout=client.timeout,
        )
    return OpenAICompatClient(
        base_url=client.base_url,
        api_key=client.api_key,
        model=model_id,
        timeout=client.timeout,
    )


def get_ai_client_for_task(
    runtime_cfg: dict[str, Any],
    task_tier: str = "economy",
) -> tuple[GeminiClient | OpenAICompatClient | AnthropicClient, str]:
    """Unified task-tier client selector: 'economy' (lightweight/cheap) or 'capable' (high-accuracy reasoning/code)."""
    if str(task_tier or "economy").lower() == "capable":
        return get_capable_subtitle_ai_client(runtime_cfg)
    return get_ai_client(runtime_cfg), ""


def get_capable_subtitle_ai_client(
    runtime_cfg: dict[str, Any],
) -> tuple[GeminiClient | OpenAICompatClient | AnthropicClient, str]:
    """
    Return an AI client suitable for script-guided subtitle terminology restoration, semantic segmentation,
    and VibeCode synthesis.
    - When adaptive_model is OFF (manual pinned mode): strictly honor the configured model with zero overrides.
    - When adaptive_model is ON (default): select the best-value callable full-capability model on the same
      provider/API key (caching the result in-process), avoiding both underpowered lite models and unnecessarily
      expensive pro models when a strong flash tier is live.
    Returns (client, changed_from_model_id_or_empty_str).
    """
    client = get_ai_client(runtime_cfg)
    if not is_adaptive_model_enabled(runtime_cfg):
        return client, ""

    api_key = str(getattr(client, "api_key", "") or "").strip()
    orig_model = str(getattr(client, "model", "") or "").strip()
    if not api_key:
        return client, ""

    if client.provider_name == "gemini":
        if orig_model == "gemini-3.8-flash":
            return client, ""
    elif not is_lightweight_model(orig_model):
        return client, ""

    key_hash = hashlib.sha1(api_key.encode("utf-8")).hexdigest()[:10]
    cache_key = (client.provider_name, client.base_url, key_hash, f"{orig_model}:adaptive")
    cached_model = _CAPABLE_SUBTITLE_MODEL_CACHE.get(cache_key)
    if cached_model:
        if cached_model != orig_model:
            return _clone_client_with_model(client, cached_model), orig_model
        return client, ""

    candidates: list[str] = []
    if client.provider_name == "gemini":
        candidates.extend([
            "gemini-3.8-flash",
            "gemini-3.5-flash",
            "gemini-3.7-flash",
            "gemini-3.6-flash",
            "gemini-3-flash-preview",
            "gemini-3.1-pro-preview",
            "gemini-flash-latest",
        ])
    elif client.provider_name == "anthropic":
        candidates.extend([
            "claude-sonnet-4-5",
            "claude-3-7-sonnet-latest",
        ])
    else:
        low_m = orig_model.lower()
        low_u = client.base_url.lower()
        if "qwen" in low_m or "dashscope" in low_u:
            candidates.extend(["qwen-plus", "qwen-max"])
        else:
            candidates.extend(["gpt-4.1", "gpt-4o"])

    def _probe_cand(mid: str) -> bool:
        if client.provider_name == "gemini":
            return _probe_gemini_model(client.base_url, api_key, mid, timeout=10.0)
        try:
            cand_client = _clone_client_with_model(client, mid)
            ok, _ = cand_client.test_connection()
            return ok
        except Exception:
            return False

    winner = ""
    for cand in candidates:
        if not cand or is_lightweight_model(cand):
            continue
        if cand == orig_model:
            winner = cand
            break
        if _probe_cand(cand):
            winner = cand
            break

    # Dynamic fallback from live /models listing for Gemini if static list didn't hit
    if not winner and client.provider_name == "gemini":
        try:
            ok_list, listed, _ = list_available_models(runtime_cfg)
            if ok_list and listed:
                raw_ids = [str(m.get("id") or "") for m in listed]
                non_lite = [
                    mid for mid in _filter_multimodal_gemini_ids(raw_ids)
                    if mid and mid != orig_model and not is_lightweight_model(mid) and mid not in candidates
                ]
                # Prefer flash tier before pro tier for speed/cost balance
                non_lite.sort(key=_gemini_cost_rank, reverse=True)
                for cand in non_lite[:6]:
                    if _probe_cand(cand):
                        winner = cand
                        break
        except Exception:
            pass

    if winner:
        _CAPABLE_SUBTITLE_MODEL_CACHE[cache_key] = winner
        if winner != orig_model:
            return _clone_client_with_model(client, winner), orig_model
        return client, ""

    _CAPABLE_SUBTITLE_MODEL_CACHE[cache_key] = orig_model
    return client, ""


def _list_openai_compat_models(base_url: str, api_key: str) -> tuple[bool, list[dict[str, Any]], str]:
    clean_base = (base_url or "").strip().rstrip("/")
    if not clean_base:
        return False, [], "请先填写 Base URL"
    if clean_base.endswith("/chat/completions"):
        clean_base = clean_base[: -len("/chat/completions")]
    headers: dict[str, str] = {}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    if "openrouter.ai" in clean_base.lower():
        headers["HTTP-Referer"] = "https://github.com/lubuxian/paoying"
        headers["X-Title"] = "Paoying"
    try:
        with _make_httpx_client(timeout=15.0) as client:
            resp = client.get(f"{clean_base}/models", headers=headers)
            if resp.status_code in (404, 405):
                return False, [], "该服务商未开放 /models 列表接口，请手动填写模型名称"
            if resp.status_code != 200:
                return False, [], f"拉取失败 (HTTP {resp.status_code})"
            body = resp.json()
            raw_items = body.get("data") or body.get("models") or []
            models: list[dict[str, Any]] = []
            for item in raw_items:
                mid = str(item.get("id") or item.get("name") or "").strip()
                if mid:
                    pricing = get_model_pricing(mid)
                    models.append({
                        "id": mid,
                        "label": mid,
                        "tier": pricing["tier"],
                        "hint": pricing["hint"],
                        "lightweight": is_lightweight_model(mid),
                    })
            models.sort(key=lambda x: x["id"])
            return True, models, f"已拉取 {len(models)} 个可用模型"
    except Exception as exc:
        return False, [], f"拉取异常: {redact_secrets(str(exc))}"


def list_available_models(runtime_cfg: dict[str, Any]) -> tuple[bool, list[dict[str, Any]], str]:
    """Fetch live available vision/multimodal models for Mode A (Gemini/OpenAI/Claude/OpenRouter) or Mode B."""
    ai_cfg = runtime_cfg.get("ai", {})
    mode = str(ai_cfg.get("mode", "gemini")).lower()

    if mode == "gemini":
        gc = ai_cfg.get("gemini", {})
        api_key = (gc.get("api_key") or "").strip()
        base_url = (gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").strip().rstrip("/")
        model = (gc.get("model") or "").strip()
        proto = detect_advanced_protocol(base_url, model)

        if proto == "anthropic":
            if not api_key:
                return False, [], "请先填写 API Key"
            clean_base = base_url[:-len("/messages")] if base_url.endswith("/messages") else base_url
            try:
                with _make_httpx_client(timeout=15.0) as client:
                    resp = client.get(
                        f"{clean_base}/models",
                        headers={"x-api-key": api_key, "anthropic-version": "2023-06-01"},
                    )
                    if resp.status_code != 200:
                        return False, [], f"拉取失败 (HTTP {resp.status_code})"
                    body = resp.json()
                    models = []
                    for item in body.get("data") or []:
                        mid = str(item.get("id") or "").strip()
                        if not mid:
                            continue
                        dname = str(item.get("display_name") or mid).strip()
                        pricing = get_model_pricing(mid)
                        models.append({
                            "id": mid,
                            "label": f"{dname} ({mid})" if dname != mid else mid,
                            "tier": pricing["tier"],
                            "hint": pricing["hint"],
                            "lightweight": is_lightweight_model(mid),
                        })
                    return True, models, f"已拉取 {len(models)} 个可用模型"
            except Exception as exc:
                return False, [], f"拉取异常: {redact_secrets(str(exc))}"

        if proto == "openai_compat":
            return _list_openai_compat_models(base_url, api_key)

        if not api_key:
            return False, [], "请先填写 API Key 或配置环境变量 GEMINI_API_KEY"
        try:
            models = []
            page_token = ""
            with _make_httpx_client(timeout=15.0) as client:
                for _ in range(3):
                    params: dict[str, Any] = {"key": api_key, "pageSize": 100}
                    if page_token:
                        params["pageToken"] = page_token
                    resp = client.get(f"{base_url}/models", params=params)
                    if resp.status_code != 200:
                        return False, [], f"拉取失败 (HTTP {resp.status_code})"
                    body = resp.json()
                    for m in body.get("models") or []:
                        methods = m.get("supportedGenerationMethods") or []
                        if "generateContent" not in methods:
                            continue
                        raw_name = str(m.get("name") or "")
                        model_id = raw_name.removeprefix("models/")
                        low = model_id.lower()
                        if "gemini" not in low or "embedding" in low or "tts" in low or "robotics" in low:
                            continue
                        display = str(m.get("displayName") or model_id)
                        pricing = get_model_pricing(model_id)
                        models.append({
                            "id": model_id,
                            "label": f"{display} ({model_id})" if display != model_id else model_id,
                            "tier": pricing["tier"],
                            "hint": pricing["hint"],
                            "lightweight": is_lightweight_model(model_id),
                        })
                    page_token = body.get("nextPageToken") or ""
                    if not page_token:
                        break
            models.sort(key=lambda x: _gemini_cost_rank(x["id"]), reverse=True)
            return True, models, f"已拉取 {len(models)} 个可用模型"
        except Exception as exc:
            return False, [], f"拉取异常: {redact_secrets(str(exc))}"

    oc = ai_cfg.get("openai_compat", {})
    return _list_openai_compat_models(
        oc.get("base_url") or "",
        (oc.get("api_key") or "").strip(),
    )


def probe_callable_models(runtime_cfg: dict[str, Any]) -> dict[str, Any]:
    """
    Actively ping top candidate models to identify which models are actually callable (not retired 404),
    their latency, pricing tier, and recommend the best-value live model.
    """
    ai_cfg = runtime_cfg.get("ai", {})
    mode = str(ai_cfg.get("mode", "gemini")).lower()
    gc = ai_cfg.get("gemini", {})
    adv_proto = detect_advanced_protocol(gc.get("base_url", ""), gc.get("model", "")) if mode == "gemini" else mode

    if mode != "gemini" or adv_proto != "gemini":
        client = get_ai_client(runtime_cfg)
        ok, msg = client.test_connection()
        if mode == "gemini":
            cur_m = str(gc.get("model") or client.model)
        else:
            cur_m = str(ai_cfg.get("openai_compat", {}).get("model") or "qwen-vl-plus")
        pricing = get_model_pricing(cur_m)
        return {
            "ok": ok,
            "mode": mode,
            "current_model": cur_m,
            "recommended_model": cur_m if ok else "",
            "message": msg,
            "results": [
                {
                    "id": cur_m,
                    "callable": ok,
                    "status_note": "实测可用" if ok else msg,
                    "latency_ms": 0,
                    "recommended": ok,
                    **pricing,
                }
            ],
        }

    api_key = (gc.get("api_key") or "").strip()
    base_url = (gc.get("base_url") or "https://generativelanguage.googleapis.com/v1beta").rstrip("/")
    cur_model = (gc.get("model") or "gemini-3.5-flash-lite").strip()

    if not api_key:
        return {
            "ok": False,
            "mode": "gemini",
            "current_model": cur_model,
            "recommended_model": "",
            "message": "请先填写 API Key",
            "results": [],
        }

    ok_list, listed, list_msg = list_available_models(runtime_cfg)
    listed_ids = [m["id"] for m in listed] if ok_list else []
    multimodal_ids = _filter_multimodal_gemini_ids(listed_ids)

    # Prioritized candidates: current model + top ranked flash-lite / flash / pro candidates
    ranked = sorted(multimodal_ids, key=_gemini_cost_rank, reverse=True)
    probe_ids: list[str] = []
    for mid in [
        cur_model,
        "gemini-3.5-flash-lite",
        "gemini-flash-lite-latest",
        "gemini-3.8-flash",
        "gemini-3.5-flash",
        "gemini-flash-latest",
        *ranked,
    ]:
        low = (mid or "").lower()
        if not mid or any(b in low for b in ("embedding", "tts", "robotics", "image", "omni")):
            continue
        if mid not in probe_ids:
            probe_ids.append(mid)
        if len(probe_ids) >= 8:
            break

    def _ping_one(mid: str) -> dict[str, Any]:
        pricing = get_model_pricing(mid)
        url = f"{base_url}/models/{mid}:generateContent"
        t0 = time.monotonic()
        try:
            with _make_httpx_client(timeout=12.0) as c:
                r = c.post(
                    url,
                    params={"key": api_key},
                    json={"contents": [{"role": "user", "parts": [{"text": "ok"}]}], "generationConfig": {"maxOutputTokens": 64}},
                )
            ms = int((time.monotonic() - t0) * 1000)
            if r.status_code == 200:
                return {
                    "id": mid,
                    "callable": True,
                    "latency_ms": ms,
                    "status_note": f"可用 · {ms}ms",
                    "recommended": False,
                    **pricing,
                }
            note = f"已下线/不可用 (HTTP {r.status_code})" if r.status_code == 404 else f"HTTP {r.status_code}"
            return {
                "id": mid,
                "callable": False,
                "latency_ms": ms,
                "status_note": note,
                "recommended": False,
                **pricing,
            }
        except Exception as exc:
            return {
                "id": mid,
                "callable": False,
                "latency_ms": 0,
                "status_note": redact_secrets(str(exc))[:80],
                "recommended": False,
                **pricing,
            }

    probed_map: dict[str, dict[str, Any]] = {}
    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = {pool.submit(_ping_one, mid): mid for mid in probe_ids}
        for fut in as_completed(futs):
            res = fut.result()
            probed_map[res["id"]] = res

    ordered = [probed_map[mid] for mid in probe_ids if mid in probed_map]
    callable_items = [x for x in ordered if x["callable"]]
    best_model = ""
    if callable_items:
        # Pick highest cost-performance callable model (flash-lite newest first, then flash newest)
        best_item = max(callable_items, key=lambda x: _gemini_cost_rank(x["id"]))
        best_item["recommended"] = True
        best_item["status_note"] = f"可用 · 性价比推荐 ({best_item['latency_ms']}ms)"
        best_model = best_item["id"]

    cur_item = probed_map.get(cur_model)
    cur_ok = bool(cur_item and cur_item["callable"])
    summary_msg = (
        f"实测 {len(callable_items)}/{len(ordered)} 个模型可调用"
        + (f"；当前模型 {cur_model} 正常" if cur_ok else f"；当前模型 {cur_model} 不可用，建议选用 {best_model or '其他可用模型'}")
    )

    return {
        "ok": len(callable_items) > 0,
        "mode": "gemini",
        "current_model": cur_model,
        "current_callable": cur_ok,
        "recommended_model": best_model,
        "message": summary_msg if ok_list or ordered else list_msg,
        "results": ordered,
    }
