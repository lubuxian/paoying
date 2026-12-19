from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from config import get_data_dir
from db import get_setting, set_setting
from models_api import get_capable_subtitle_ai_client

# Traditional editable subtitle presets (tab: 字幕库)
SUBTITLE_PRESETS: list[dict[str, Any]] = [
    {
        "id": "vlog_crisp_white",
        "name": "口播极简白",
        "desc": "白字黑描边 · 柔和投影",
        "badge": "推荐",
        "builtin": True,
        "style": {
            "fontFamily": "PingFang SC, Noto Sans SC, sans-serif",
            "fontSize": 52,
            "letterSpacing": 0.14,
            "color": "#ffffff",
            "strokeEnabled": True,
            "strokeColor": "#0b0d14",
            "strokeWidth": 4,
            "strokePosition": "outer",
            "shadowEnabled": True,
            "shadowColor": "#000000",
            "shadowOpacity": 65,
            "shadowDistance": 4,
            "shadowAngle": 90,
            "shadowBlur": 10,
            "bgEnabled": False,
            "bgColor": "#0b0d14",
            "bgOpacity": 72,
            "bgRadius": 10,
            "bgPaddingX": 16,
            "bgPaddingY": 6,
            "bottomPct": 9.5,
            "entranceAnim": "none",
        },
    },
    {
        "id": "amber_highlight",
        "name": "琥珀金重点",
        "desc": "琥珀亮黄 · 粗黑描边",
        "badge": "金句",
        "builtin": True,
        "style": {
            "fontFamily": "PingFang SC, Noto Sans SC, sans-serif",
            "fontSize": 56,
            "letterSpacing": 0.14,
            "color": "#fbbf24",
            "strokeEnabled": True,
            "strokeColor": "#111827",
            "strokeWidth": 5,
            "strokePosition": "outer",
            "shadowEnabled": True,
            "shadowColor": "#000000",
            "shadowOpacity": 75,
            "shadowDistance": 5,
            "shadowAngle": 90,
            "shadowBlur": 12,
            "bgEnabled": False,
            "bgColor": "#111827",
            "bgOpacity": 75,
            "bgRadius": 10,
            "bgPaddingX": 16,
            "bgPaddingY": 6,
            "bottomPct": 10.0,
            "entranceAnim": "fade-up",
        },
    },
    {
        "id": "glass_pill",
        "name": "深邃玻璃条",
        "desc": "暗夜胶囊底框 · 防干扰",
        "badge": "防干扰",
        "builtin": True,
        "style": {
            "fontFamily": "PingFang SC, Noto Sans SC, sans-serif",
            "fontSize": 48,
            "letterSpacing": 0.14,
            "color": "#f8fafc",
            "strokeEnabled": False,
            "strokeColor": "#000000",
            "strokeWidth": 0,
            "strokePosition": "outer",
            "shadowEnabled": False,
            "shadowColor": "#000000",
            "shadowOpacity": 50,
            "shadowDistance": 3,
            "shadowAngle": 90,
            "shadowBlur": 6,
            "bgEnabled": True,
            "bgColor": "#0f172a",
            "bgOpacity": 78,
            "bgRadius": 12,
            "bgPaddingX": 18,
            "bgPaddingY": 7,
            "bottomPct": 9.0,
            "entranceAnim": "fade-up",
        },
    },
    {
        "id": "cinema_serif",
        "name": "纪录片宋韵",
        "desc": "人文衬线体 · 宽呼吸字距",
        "badge": "人文",
        "builtin": True,
        "style": {
            "fontFamily": "Songti SC, STSong, Noto Serif SC, serif",
            "fontSize": 50,
            "letterSpacing": 0.18,
            "color": "#f5f0e6",
            "strokeEnabled": True,
            "strokeColor": "#18181b",
            "strokeWidth": 3,
            "strokePosition": "outer",
            "shadowEnabled": True,
            "shadowColor": "#000000",
            "shadowOpacity": 70,
            "shadowDistance": 4,
            "shadowAngle": 90,
            "shadowBlur": 10,
            "bgEnabled": False,
            "bgColor": "#000000",
            "bgOpacity": 60,
            "bgRadius": 8,
            "bgPaddingX": 16,
            "bgPaddingY": 6,
            "bottomPct": 9.5,
            "entranceAnim": "none",
        },
    },
    {
        "id": "pop_emerald",
        "name": "翠影弹跳花字",
        "desc": "薄荷翠亮色 · 弹簧动效",
        "badge": "花字",
        "builtin": True,
        "style": {
            "fontFamily": "PingFang SC, sans-serif",
            "fontSize": 60,
            "letterSpacing": 0.14,
            "color": "#34d399",
            "strokeEnabled": True,
            "strokeColor": "#062c22",
            "strokeWidth": 5,
            "strokePosition": "outer",
            "shadowEnabled": True,
            "shadowColor": "#000000",
            "shadowOpacity": 65,
            "shadowDistance": 6,
            "shadowAngle": 90,
            "shadowBlur": 14,
            "bgEnabled": False,
            "bgColor": "#062c22",
            "bgOpacity": 75,
            "bgRadius": 12,
            "bgPaddingX": 18,
            "bgPaddingY": 6,
            "bottomPct": 14.0,
            "entranceAnim": "pop-spring",
        },
    },
]

# Deterministic code-driven VibeCode overlay templates (tab: VibeCode 库)
WEBCODE_TEMPLATES: list[dict[str, Any]] = [
    {
        "id": "glass_chapter",
        "name": "悬浮玻璃章节卡",
        "category": "章节标题",
        "desc": "左侧滑入 · 翠绿竖线",
        "defaultDuration": 3.5,
        "defaultTitle": "案例演示",
        "defaultSubtitle": "精准声学卡点工作流",
    },
    {
        "id": "keynote_quote",
        "name": "Apple 极简金句条",
        "category": "观点强调",
        "desc": "居中弹入 · 舒展大字",
        "defaultDuration": 3.5,
        "defaultTitle": "案例演示",
        "defaultSubtitle": "原生静音谷对齐技术",
    },
    {
        "id": "step_badge",
        "name": "步骤编号角标",
        "category": "步骤指引",
        "desc": "角标微章 · 弹簧切入",
        "defaultDuration": 3.5,
        "defaultTitle": "STEP 01",
        "defaultSubtitle": "案例演示",
    },
    {
        "id": "dual_compare",
        "name": "双指标对比卡",
        "category": "数据对比",
        "desc": "双栏高对比 · 顶部居中",
        "defaultDuration": 3.5,
        "defaultTitle": "案例演示",
        "defaultSubtitle": "效率提升 3 倍",
    },
]


def get_all_subtitle_presets(main_conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    custom: list[dict[str, Any]] = []
    if main_conn is not None:
        raw = get_setting(main_conn, "custom_subtitle_presets", [])
        if isinstance(raw, list):
            for it in raw:
                if isinstance(it, dict) and it.get("id") and isinstance(it.get("style"), dict):
                    custom.append({**it, "builtin": False})
    return [*custom, *SUBTITLE_PRESETS]


def save_custom_subtitle_preset(
    main_conn: sqlite3.Connection,
    *,
    name: str,
    style: dict[str, Any],
    badge: str = "自定义",
    desc: str = "",
) -> dict[str, Any]:
    clean_name = (name or "").strip() or "自定义字幕样式"
    existing = get_setting(main_conn, "custom_subtitle_presets", [])
    if not isinstance(existing, list):
        existing = []
    item = {
        "id": f"sub_custom_{uuid.uuid4().hex[:8]}",
        "name": clean_name[:24],
        "desc": (desc or "").strip()[:40] or "自定义文本样式预设",
        "badge": (badge or "自定义")[:10],
        "builtin": False,
        "style": dict(style or {}),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    existing.insert(0, item)
    set_setting(main_conn, "custom_subtitle_presets", existing[:40])
    return item


def delete_custom_subtitle_preset(main_conn: sqlite3.Connection, preset_id: str) -> bool:
    existing = get_setting(main_conn, "custom_subtitle_presets", [])
    if not isinstance(existing, list):
        return False
    nxt = [it for it in existing if not (isinstance(it, dict) and str(it.get("id")) == preset_id)]
    if len(nxt) == len(existing):
        return False
    set_setting(main_conn, "custom_subtitle_presets", nxt)
    return True


def _vibecode_cache_dir(cfg: dict[str, Any]) -> Path:
    d = get_data_dir(cfg) / "cache" / "vibecode"
    d.mkdir(parents=True, exist_ok=True)
    return d


def save_vibecode_cache_item(cfg: dict[str, Any], item: dict[str, Any]) -> dict[str, Any]:
    cdir = _vibecode_cache_dir(cfg)
    vid = str(item.get("id") or f"wc_{uuid.uuid4().hex[:8]}")
    record = {
        "id": vid,
        "title": str(item.get("title") or "案例演示"),
        "subtitle": str(item.get("subtitle") or ""),
        "html": str(item.get("html") or ""),
        "source": str(item.get("source") or "ai"),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    (cdir / f"{vid}.json").write_text(json.dumps(record, ensure_ascii=False), encoding="utf-8")
    return record


def list_vibecode_cache_items(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    cdir = _vibecode_cache_dir(cfg)
    items: list[dict[str, Any]] = []
    for fp in cdir.glob("*.json"):
        try:
            obj = json.loads(fp.read_text(encoding="utf-8"))
            if isinstance(obj, dict) and obj.get("html"):
                obj["html"] = ensure_seek_postmessage_bridge(str(obj["html"]))
                obj["compact_preview_html"] = render_compact_preview_html(
                    "custom",
                    str(obj.get("title") or "案例演示"),
                    str(obj.get("subtitle") or ""),
                    custom_html=obj["html"],
                )
                items.append(obj)
        except Exception:
            pass
    items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
    return items[:40]


def delete_vibecode_cache_item(cfg: dict[str, Any], item_id: str) -> bool:
    clean = "".join(ch for ch in str(item_id or "") if ch.isalnum() or ch in ("_", "-"))
    if not clean:
        return False
    fp = _vibecode_cache_dir(cfg) / f"{clean}.json"
    if fp.is_file():
        fp.unlink(missing_ok=True)
        return True
    return False


_PAOYING_BRIDGE_JS = """<script>
(function(){
  if (window.__paoyingBridgeV3) return;
  window.__paoyingBridgeV3 = true;
  var _lastBounds = null;
  function measureSettled() {
    try {
      var vw = window.innerWidth || 1920, vh = window.innerHeight || 1080;
      var root = document.getElementById('card') || document.querySelector('[data-paoying-card]') || document.body;
      if (!root) return null;
      var rr = root.getBoundingClientRect ? root.getBoundingClientRect() : null;
      if ((root.id === 'card' || (root.hasAttribute && root.hasAttribute('data-paoying-card'))) && rr && rr.width >= 8 && rr.height >= 8) {
        if (!(rr.width > vw * 0.75 && rr.height > vh * 0.75)) {
          return { x: rr.left, y: rr.top, w: rr.width, h: rr.height };
        }
      }
      var minX = 1e9, minY = 1e9, maxX = -1e9, maxY = -1e9, count = 0;
      var els = root.querySelectorAll('*');
      for (var i = 0; i < els.length; i++) {
        var el = els[i];
        if (!el || el.tagName === 'SCRIPT' || el.tagName === 'STYLE') continue;
        var cs = window.getComputedStyle(el);
        if (cs.display === 'none' || cs.visibility === 'hidden' || Number(cs.opacity || '1') <= 0.02) continue;
        var r = el.getBoundingClientRect();
        if (!r || r.width < 2 || r.height < 2) continue;
        if (r.width > vw * 0.75 && r.height > vh * 0.75) continue;
        var hasOwnText = false;
        for (var k = 0; k < el.childNodes.length; k++) {
          if (el.childNodes[k].nodeType === 3 && String(el.childNodes[k].nodeValue || '').trim()) {
            hasOwnText = true;
            break;
          }
        }
        var hasBox = (cs.backgroundColor && cs.backgroundColor !== 'rgba(0, 0, 0, 0)' && cs.backgroundColor !== 'transparent')
          || (parseFloat(cs.borderTopWidth || '0') > 0 && cs.borderTopColor !== 'transparent');
        var isGfx = (el.tagName === 'SVG' || el.tagName === 'svg' || el.tagName === 'CANVAS' || el.tagName === 'IMG');
        if (hasOwnText || hasBox || isGfx || el.children.length === 0) {
          minX = Math.min(minX, r.left);
          minY = Math.min(minY, r.top);
          maxX = Math.max(maxX, r.right);
          maxY = Math.max(maxY, r.bottom);
          count++;
        }
      }
      if (count > 0 && maxX > minX && maxY > minY) {
        return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
      }
      if (rr && rr.width >= 8 && rr.height >= 8) {
        return { x: rr.left, y: rr.top, w: rr.width, h: rr.height };
      }
    } catch (_e) {}
    return null;
  }
  function reportBounds(force) {
    var b = measureSettled();
    if (!b || b.w < 8 || b.h < 8 || !window.parent) return;
    if (!force && _lastBounds &&
        Math.abs(_lastBounds.x - b.x) <= 1 &&
        Math.abs(_lastBounds.y - b.y) <= 1 &&
        Math.abs(_lastBounds.w - b.w) <= 1 &&
        Math.abs(_lastBounds.h - b.h) <= 1) {
      return;
    }
    _lastBounds = b;
    window.parent.postMessage({
      type: 'paoying-bounds',
      clipId: window.__PAOYING_CLIP_ID__ || '',
      x: b.x,
      y: b.y,
      w: b.w,
      h: b.h
    }, '*');
  }
  function postReady() {
    try {
      if (window.parent) {
        window.parent.postMessage({
          type: 'paoying-ready',
          clipId: window.__PAOYING_CLIP_ID__ || ''
        }, '*');
      }
    } catch (_e) {}
  }
  function scrubNativeAnimations(localSec) {
    var ls = Math.max(0, Number(localSec || 0));
    var lsMs = ls * 1000;
    try {
      if (document.getAnimations) {
        var anims = document.getAnimations();
        for (var i = 0; i < anims.length; i++) {
          try {
            anims[i].pause();
            anims[i].currentTime = lsMs;
          } catch (_ea) {}
        }
      }
    } catch (_e1) {}
    try {
      if (window.gsap && window.gsap.globalTimeline) {
        window.gsap.globalTimeline.pause();
        window.gsap.globalTimeline.time(ls, false);
      }
    } catch (_e2) {}
  }
  function updateTextInPlace(titleVal, subVal) {
    var root = document.getElementById('card') || document.body;
    if (!root) return;
    var tEl = root.querySelector('[data-role="title"], .title, h1, h2');
    var sEl = root.querySelector('[data-role="sub"], [data-role="subtitle"], .sub, .subtitle, p');
    if (!tEl || !sEl) {
      var leaves = [];
      var walk = document.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
      var node;
      while ((node = walk.nextNode())) {
        if (node.parentElement && node.parentElement.tagName !== 'SCRIPT' && node.parentElement.tagName !== 'STYLE' && String(node.nodeValue || '').trim()) {
          if (!leaves.includes(node.parentElement)) leaves.push(node.parentElement);
        }
      }
      if (!tEl && leaves.length >= 1) tEl = leaves[0];
      if (!sEl && leaves.length >= 2 && leaves[1] !== tEl) sEl = leaves[1];
    }
    if (tEl && typeof titleVal === 'string') tEl.textContent = titleVal;
    if (sEl && typeof subVal === 'string') sEl.textContent = subVal;
    setTimeout(function(){ reportBounds(true); }, 16);
  }
  function applyUserStyle(st) {
    if (!st || typeof st !== 'object') return;
    var tag = document.getElementById('paoying-user-style');
    if (!tag) {
      tag = document.createElement('style');
      tag.id = 'paoying-user-style';
      document.head.appendChild(tag);
    }
    var rules = [];
    var scope = '#card, #card *';
    var props = [];
    if (st.fontFamily) props.push('font-family:' + st.fontFamily + ' !important');
    if (st.color) props.push('color:' + st.color + ' !important');
    if (st.letterSpacing !== undefined) props.push('letter-spacing:' + Number(st.letterSpacing).toFixed(2) + 'em !important');
    if (st.lineHeight !== undefined) props.push('line-height:' + Number(st.lineHeight).toFixed(2) + ' !important');
    var sw = Number(st.strokeWidth || 0);
    if (sw > 0 && st.strokeColor) {
      props.push('-webkit-text-stroke:' + Math.max(1, sw * 0.45).toFixed(1) + 'px ' + st.strokeColor);
    } else if (sw === 0) {
      props.push('-webkit-text-stroke:0px transparent');
    }
    if (props.length) rules.push(scope + '{' + props.join(';') + '}');
    var fs = Number(st.fontSize || 0);
    if (fs > 0) {
      var z = Math.max(0.55, Math.min(2.2, fs / 52));
      rules.push('#card [data-role="title"], #card .title, #card h1{font-size:' + Math.round(56 * z) + 'px !important}');
      rules.push('#card [data-role="sub"], #card .sub, #card .subtitle{font-size:' + Math.round(30 * z) + 'px !important}');
    }
    if (st.bgEnabled) {
      rules.push('#card{background:' + (st.bgColor || 'rgba(15,18,25,0.9)') + ' !important;padding:' + Math.round(Number(st.bgPadding || 20)) + 'px ' + Math.round(Number(st.bgPadding || 20) * 1.7) + 'px !important;border-radius:' + Math.round(Number(st.bgRadius || 20)) + 'px !important;}');
    }
    tag.textContent = rules.join('\\n');
    setTimeout(function(){ reportBounds(true); }, 16);
  }
  window.addEventListener('message', function(e) {
    if (!e || !e.data) return;
    if (e.data.type === 'paoying-init' && e.data.clipId) {
      window.__PAOYING_CLIP_ID__ = e.data.clipId;
      postReady();
      reportBounds(true);
    } else if (e.data.type === 'paoying-seek') {
      if (window.__PAOYING_OVERLAY__ && typeof window.__PAOYING_OVERLAY__.seek === 'function') {
        window.__PAOYING_OVERLAY__.seek(e.data.localSec, e.data.durationSec);
      }
      scrubNativeAnimations(e.data.localSec);
      reportBounds(false);
    } else if (e.data.type === 'paoying-text') {
      updateTextInPlace(e.data.title, e.data.subtitle);
    } else if (e.data.type === 'paoying-style') {
      applyUserStyle(e.data.style);
    }
  });
  function onLoad() {
    postReady();
    setTimeout(function(){ reportBounds(true); }, 30);
  }
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', onLoad);
  else onLoad();
  window.addEventListener('resize', function(){ reportBounds(true); });
})();
</script>"""


def render_webcode_html(
    template_id: str,
    title_text: str,
    subtitle_text: str = "",
    accent_color: str = "#2dd4bf",
    custom_html: str = "",
) -> str:
    """Build deterministic seekable HTML overlay compliant with window.__PAOYING_OVERLAY__ contract."""
    if custom_html and "__PAOYING_OVERLAY__" in custom_html:
        return ensure_seek_postmessage_bridge(custom_html)

    safe_title = (title_text or "案例演示").replace("<", "&lt;").replace(">", "&gt;")
    safe_sub = (subtitle_text or "").replace("<", "&lt;").replace(">", "&gt;")

    if template_id == "step_badge":
        body_inner = f"""
        <div id="card" style="position:absolute;left:84px;top:110px;display:flex;align-items:center;gap:18px;padding:18px 32px;border-radius:20px;background:rgba(15,18,24,0.88);border:1.5px solid rgba(255,255,255,0.18);box-shadow:0 24px 56px rgba(0,0,0,0.48);">
          <div data-role="title" style="padding:10px 20px;border-radius:14px;background:{accent_color};color:#081018;font-weight:800;font-size:32px;letter-spacing:0.12em;white-space:nowrap;">{safe_title}</div>
          <div data-role="sub" style="color:#f8fafc;font-size:44px;font-weight:800;letter-spacing:0.14em;white-space:nowrap;">{safe_sub}</div>
        </div>"""
        anim_mode = "slide-left"
    elif template_id == "dual_compare":
        body_inner = f"""
        <div id="card" style="position:absolute;left:50%;top:130px;transform:translateX(-50%);display:flex;align-items:center;gap:28px;padding:24px 44px;border-radius:24px;background:rgba(12,15,22,0.9);border:1.5px solid rgba(255,255,255,0.2);box-shadow:0 26px 64px rgba(0,0,0,0.52);">
          <span data-role="title" style="color:{accent_color};font-size:56px;font-weight:800;letter-spacing:0.14em;white-space:nowrap;">{safe_title}</span>
          <span id="bar" style="width:3px;height:44px;background:rgba(255,255,255,0.28);transform-origin:center;"></span>
          <span data-role="sub" style="color:#f1f5f9;font-size:38px;font-weight:700;letter-spacing:0.14em;white-space:nowrap;">{safe_sub}</span>
        </div>"""
        anim_mode = "pop-center"
    elif template_id == "keynote_quote":
        body_inner = f"""
        <div id="card" style="position:absolute;left:50%;bottom:270px;transform:translateX(-50%);text-align:center;padding:28px 56px;border-radius:26px;background:rgba(11,13,20,0.88);border:1.5px solid rgba(255,255,255,0.22);box-shadow:0 28px 72px rgba(0,0,0,0.58);">
          <div data-role="title" style="color:#ffffff;font-size:74px;font-weight:800;letter-spacing:0.16em;white-space:nowrap;">{safe_title}</div>
          {f'<div data-role="sub" style="margin-top:12px;color:{accent_color};font-size:32px;font-weight:600;letter-spacing:0.16em;white-space:nowrap;">{safe_sub}</div>' if safe_sub else '<div data-role="sub" style="display:none"></div>'}
        </div>"""
        anim_mode = "pop-center"
    else:
        body_inner = f"""
        <div id="card" style="position:absolute;left:84px;bottom:270px;display:flex;align-items:stretch;gap:22px;padding:24px 38px;border-radius:22px;background:rgba(15,18,25,0.9);border:1.5px solid rgba(255,255,255,0.18);box-shadow:0 24px 58px rgba(0,0,0,0.52);">
          <div id="bar" style="width:7px;border-radius:999px;background:{accent_color};transform-origin:top center;"></div>
          <div>
            <div data-role="title" style="color:#ffffff;font-size:56px;font-weight:800;letter-spacing:0.15em;white-space:nowrap;">{safe_title}</div>
            {f'<div data-role="sub" style="margin-top:8px;color:#cbd5e1;font-size:30px;font-weight:500;letter-spacing:0.14em;white-space:nowrap;">{safe_sub}</div>' if safe_sub else '<div data-role="sub" style="display:none"></div>'}
          </div>
        </div>"""
        anim_mode = "slide-up"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:1920px;height:1080px;overflow:hidden;background:transparent;font-family:-apple-system,"PingFang SC","Noto Sans SC",sans-serif;}}
</style></head><body>{body_inner}
<script>
window.__PAOYING_OVERLAY__ = {{
  seek(localSec, durationSec) {{
    const card = document.getElementById('card');
    if (!card) return;
    const d = Math.max(0.5, Number(durationSec || 3));
    const t = Math.max(0, Math.min(d, Number(localSec || 0)));
    const inP = Math.min(1, t / 0.48);
    const titleP = Math.max(0, Math.min(1, (t - 0.06) / 0.42));
    const subP = Math.max(0, Math.min(1, (t - 0.14) / 0.42));
    const outP = t > d - 0.32 ? Math.max(0, (d - t) / 0.32) : 1;
    const ease = 1 - Math.pow(1 - inP, 3);
    const titleEase = 1 - Math.pow(1 - titleP, 3);
    const subEase = 1 - Math.pow(1 - subP, 3);
    const spring = inP < 1 ? (1 - Math.pow(1 - inP, 3) * Math.cos(inP * Math.PI * 1.4)) : 1;
    const alpha = Math.min(ease, outP);
    const baseTx = card.style.left === '50%' ? 'translateX(-50%) ' : '';
    const mode = '{anim_mode}';
    let xOff = 0;
    let yOff = (1 - ease) * 34;
    let sc = 0.92 + 0.08 * spring;
    if (mode === 'slide-left') {{
      xOff = (1 - ease) * -68;
      yOff = 0;
      sc = 0.96 + 0.04 * ease;
    }} else if (mode === 'pop-center') {{
      yOff = (1 - ease) * 24;
      sc = 0.86 + 0.14 * spring;
    }}
    card.style.opacity = alpha.toFixed(4);
    card.style.transform = baseTx + 'translate(' + xOff.toFixed(2) + 'px, ' + yOff.toFixed(2) + 'px) scale(' + sc.toFixed(4) + ')';
    const bar = document.getElementById('bar');
    if (bar) bar.style.transform = 'scaleY(' + Math.max(0.05, ease).toFixed(4) + ')';
    const tEl = card.querySelector('[data-role="title"]');
    if (tEl) {{
      tEl.style.clipPath = 'inset(0 ' + ((1 - titleEase) * 100).toFixed(1) + '% 0 0)';
      tEl.style.transform = 'translateY(' + ((1 - titleEase) * 12).toFixed(1) + 'px)';
    }}
    const sEl = card.querySelector('[data-role="sub"]');
    if (sEl) {{
      sEl.style.opacity = subEase.toFixed(4);
      sEl.style.transform = 'translateY(' + ((1 - subEase) * 10).toFixed(1) + 'px)';
    }}
  }}
}};
window.__PAOYING_OVERLAY__.seek(0.0, 3.5);
</script>{_PAOYING_BRIDGE_JS}</body></html>"""


def ensure_seek_postmessage_bridge(html: str) -> str:
    """Normalize initial seek(0) so Frame 0 never flashes, and inject unified Runtime Bridge v3."""
    if not html:
        return html
    out = re.sub(
        r"(window\.__PAOYING_OVERLAY__\.seek\()\s*(?!0(?:\.0+)?\s*,)[0-9.]+",
        r"\g<1>0.0",
        html,
    )
    out = re.sub(
        r"<script>\s*\(function\(\)\{\s*if\s*\(window\.__paoyingBridgeV[23]\).*?</script>",
        "",
        out,
        flags=re.DOTALL,
    )
    if "</body>" in out:
        return out.replace("</body>", _PAOYING_BRIDGE_JS + "</body>")
    return out + _PAOYING_BRIDGE_JS


def render_compact_preview_html(
    template_id: str,
    title_text: str,
    subtitle_text: str = "",
    accent_color: str = "#2dd4bf",
    custom_html: str = "",
) -> str:
    """Build a compact 720x200 centered preview HTML so VibeCode cards always display vividly."""
    if custom_html and "__PAOYING_OVERLAY__" in custom_html:
        fit_script = """
<script>
(function(){
  function findCard(){
    var c = document.getElementById('card') || document.querySelector('[data-paoying-card]');
    if (c) return c;
    var best = null, bestArea = 0;
    var els = document.body ? document.body.querySelectorAll('div,section') : [];
    for (var i = 0; i < els.length; i++) {
      var el = els[i];
      var r = el.getBoundingClientRect();
      if (r.width > 40 && r.width < 1600 && r.height > 24 && r.height < 600 && (el.innerText || '').trim()) {
        var area = r.width * r.height;
        if (area > bestArea) { bestArea = area; best = el; }
      }
    }
    return best || (document.body && document.body.firstElementChild);
  }
  function fitCompact(){
    try {
      if (window.__PAOYING_OVERLAY__ && typeof window.__PAOYING_OVERLAY__.seek === 'function') {
        window.__PAOYING_OVERLAY__.seek(1.2, 3.5);
      }
      var b = document.body;
      var h = document.documentElement;
      if (!b) return;
      if (h) { h.style.width = '720px'; h.style.height = '200px'; h.style.overflow = 'hidden'; }
      b.style.width = '720px';
      b.style.height = '200px';
      b.style.overflow = 'hidden';
      b.style.background = 'transparent';
      b.style.display = 'flex';
      b.style.alignItems = 'center';
      b.style.justifyContent = 'center';
      var el = findCard();
      if (!el || el.tagName === 'SCRIPT') return;
      // Unwrap any outer full-screen fixed/absolute wrappers above el
      var p = el.parentElement;
      while (p && p !== b) {
        p.style.position = 'static';
        p.style.inset = 'auto';
        p.style.width = 'auto';
        p.style.height = 'auto';
        p.style.transform = 'none';
        p.style.display = 'flex';
        p.style.alignItems = 'center';
        p.style.justifyContent = 'center';
        p = p.parentElement;
      }
      el.style.position = 'relative';
      el.style.left = 'auto';
      el.style.right = 'auto';
      el.style.top = 'auto';
      el.style.bottom = 'auto';
      el.style.margin = '0 auto';
      el.style.opacity = '1';
      var rect = el.getBoundingClientRect();
      if (rect.width > 0 && rect.height > 0) {
        var sx = 630 / rect.width;
        var sy = 156 / rect.height;
        var sc = Math.min(1.0, sx, sy);
        el.style.zoom = sc.toFixed(3);
      }
    } catch (_e) {}
  }
  window.addEventListener('message', function(e) {
    if (e && e.data && e.data.type === 'paoying-seek' && window.__PAOYING_OVERLAY__ && typeof window.__PAOYING_OVERLAY__.seek === 'function') {
      window.__PAOYING_OVERLAY__.seek(e.data.localSec, e.data.durationSec);
    }
  });
  if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', fitCompact);
  else fitCompact();
  setTimeout(fitCompact, 50);
  setTimeout(fitCompact, 180);
})();
</script>"""
        if "</body>" in custom_html:
            return custom_html.replace("</body>", fit_script + "</body>")
        return custom_html + fit_script

    safe_title = (title_text or "案例演示").replace("<", "&lt;").replace(">", "&gt;")
    safe_sub = (subtitle_text or "").replace("<", "&lt;").replace(">", "&gt;")

    if template_id == "step_badge":
        body_inner = f"""
        <div id="card" style="display:flex;align-items:center;gap:16px;padding:18px 30px;border-radius:18px;background:rgba(15,18,24,0.92);border:1.5px solid rgba(255,255,255,0.2);box-shadow:0 16px 40px rgba(0,0,0,0.48);">
          <div style="padding:10px 18px;border-radius:12px;background:{accent_color};color:#081018;font-weight:800;font-size:28px;letter-spacing:0.12em;white-space:nowrap;">{safe_title}</div>
          <div style="color:#f8fafc;font-size:36px;font-weight:800;letter-spacing:0.14em;white-space:nowrap;">{safe_sub}</div>
        </div>"""
        anim_mode = "slide-left"
    elif template_id == "dual_compare":
        body_inner = f"""
        <div id="card" style="display:flex;align-items:center;gap:24px;padding:20px 38px;border-radius:20px;background:rgba(12,15,22,0.92);border:1.5px solid rgba(255,255,255,0.22);box-shadow:0 18px 44px rgba(0,0,0,0.5);">
          <span style="color:{accent_color};font-size:44px;font-weight:800;letter-spacing:0.14em;white-space:nowrap;">{safe_title}</span>
          <span style="width:2.5px;height:36px;background:rgba(255,255,255,0.24);"></span>
          <span style="color:#f1f5f9;font-size:32px;font-weight:700;letter-spacing:0.14em;white-space:nowrap;">{safe_sub}</span>
        </div>"""
        anim_mode = "pop-center"
    elif template_id == "keynote_quote":
        body_inner = f"""
        <div id="card" style="text-align:center;padding:20px 44px;border-radius:22px;background:rgba(11,13,20,0.9);border:1.5px solid rgba(255,255,255,0.22);box-shadow:0 20px 48px rgba(0,0,0,0.55);">
          <div style="color:#ffffff;font-size:52px;font-weight:800;letter-spacing:0.16em;white-space:nowrap;">{safe_title}</div>
          {f'<div style="margin-top:8px;color:{accent_color};font-size:24px;font-weight:600;letter-spacing:0.16em;white-space:nowrap;">{safe_sub}</div>' if safe_sub else ''}
        </div>"""
        anim_mode = "pop-center"
    else:
        body_inner = f"""
        <div id="card" style="display:flex;align-items:stretch;gap:18px;padding:18px 34px;border-radius:20px;background:rgba(15,18,25,0.92);border:1.5px solid rgba(255,255,255,0.2);box-shadow:0 18px 44px rgba(0,0,0,0.5);">
          <div id="bar" style="width:6px;border-radius:999px;background:{accent_color};transform-origin:top center;"></div>
          <div>
            <div style="color:#ffffff;font-size:44px;font-weight:800;letter-spacing:0.15em;white-space:nowrap;">{safe_title}</div>
            {f'<div style="margin-top:6px;color:#cbd5e1;font-size:24px;font-weight:500;letter-spacing:0.14em;white-space:nowrap;">{safe_sub}</div>' if safe_sub else ''}
          </div>
        </div>"""
        anim_mode = "slide-up"

    return f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="UTF-8"><style>
*{{box-sizing:border-box;margin:0;padding:0}}
html,body{{width:720px;height:200px;overflow:hidden;background:transparent;display:flex;align-items:center;justify-content:center;font-family:-apple-system,"PingFang SC","Noto Sans SC",sans-serif;}}
</style></head><body>{body_inner}
<script>
window.__PAOYING_OVERLAY__ = {{
  seek(localSec, durationSec) {{
    const card = document.getElementById('card');
    if (!card) return;
    const d = Math.max(0.5, Number(durationSec || 3));
    const t = Math.max(0, Math.min(d, Number(localSec || 0)));
    const inP = Math.min(1, t / 0.42);
    const outP = t > d - 0.32 ? Math.max(0, (d - t) / 0.32) : 1;
    const ease = 1 - Math.pow(1 - inP, 3);
    const spring = inP < 1 ? (1 - Math.pow(1 - inP, 3) * Math.cos(inP * Math.PI * 1.4)) : 1;
    const alpha = Math.min(ease, outP);
    const mode = '{anim_mode}';
    let xOff = 0;
    let yOff = (1 - ease) * 28;
    let sc = 0.92 + 0.08 * spring;
    if (mode === 'slide-left') {{
      xOff = (1 - ease) * -52;
      yOff = 0;
      sc = 0.96 + 0.04 * ease;
    }} else if (mode === 'pop-center') {{
      yOff = (1 - ease) * 20;
      sc = 0.86 + 0.14 * spring;
    }}
    card.style.opacity = alpha.toFixed(4);
    card.style.transform = 'translate(' + xOff.toFixed(2) + 'px, ' + yOff.toFixed(2) + 'px) scale(' + sc.toFixed(4) + ')';
    const bar = document.getElementById('bar');
    if (bar) bar.style.transform = 'scaleY(' + Math.max(0.1, ease).toFixed(4) + ')';
  }}
}};
window.addEventListener('message', function(e) {{
  if (e && e.data && e.data.type === 'paoying-seek' && window.__PAOYING_OVERLAY__) {{
    window.__PAOYING_OVERLAY__.seek(e.data.localSec, e.data.durationSec);
  }}
}});
window.__PAOYING_OVERLAY__.seek(1.0, 3.5);
</script></body></html>"""


def get_all_vibecode_presets(main_conn: sqlite3.Connection | None = None) -> list[dict[str, Any]]:
    custom: list[dict[str, Any]] = []
    if main_conn is not None:
        raw = get_setting(main_conn, "custom_vibecode_presets", [])
        if isinstance(raw, list):
            for it in raw:
                if isinstance(it, dict) and it.get("id") and it.get("html"):
                    custom.append({
                        "id": str(it["id"]),
                        "name": str(it.get("name") or it.get("title") or "自定义字幕条"),
                        "category": str(it.get("category") or "自定义"),
                        "desc": str(it.get("desc") or "永久全局预设"),
                        "defaultDuration": float(it.get("defaultDuration") or 4.0),
                        "defaultTitle": str(it.get("title") or "案例演示"),
                        "defaultSubtitle": str(it.get("subtitle") or ""),
                        "builtin": False,
                        "preview_html": str(it["html"]),
                        "compact_preview_html": render_compact_preview_html(
                            "custom",
                            str(it.get("title") or "案例演示"),
                            str(it.get("subtitle") or ""),
                            custom_html=str(it["html"]),
                        ),
                    })
    builtins: list[dict[str, Any]] = []
    for tpl in WEBCODE_TEMPLATES:
        t = dict(tpl)
        t["builtin"] = True
        t["preview_html"] = render_webcode_html(tpl["id"], tpl["defaultTitle"], tpl["defaultSubtitle"])
        t["compact_preview_html"] = render_compact_preview_html(tpl["id"], tpl["defaultTitle"], tpl["defaultSubtitle"])
        builtins.append(t)
    return [*custom, *builtins]


def save_custom_vibecode_preset(
    main_conn: sqlite3.Connection,
    *,
    name: str,
    title: str,
    subtitle: str,
    html: str,
    category: str = "自定义",
) -> dict[str, Any]:
    clean_name = (name or title or "").strip() or "自定义字幕条"
    existing = get_setting(main_conn, "custom_vibecode_presets", [])
    if not isinstance(existing, list):
        existing = []
    item = {
        "id": f"vc_preset_{uuid.uuid4().hex[:8]}",
        "name": clean_name[:28],
        "category": (category or "自定义")[:12],
        "title": (title or clean_name)[:32],
        "subtitle": (subtitle or "")[:48],
        "html": str(html or ""),
        "defaultDuration": 4.0,
        "builtin": False,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    existing.insert(0, item)
    set_setting(main_conn, "custom_vibecode_presets", existing[:50])
    return {
        **item,
        "defaultTitle": item["title"],
        "defaultSubtitle": item["subtitle"],
        "preview_html": item["html"],
        "compact_preview_html": render_compact_preview_html("custom", item["title"], item["subtitle"], custom_html=item["html"]),
    }


def delete_custom_vibecode_preset(main_conn: sqlite3.Connection, preset_id: str) -> bool:
    existing = get_setting(main_conn, "custom_vibecode_presets", [])
    if not isinstance(existing, list):
        return False
    nxt = [it for it in existing if not (isinstance(it, dict) and str(it.get("id")) == preset_id)]
    if len(nxt) == len(existing):
        return False
    set_setting(main_conn, "custom_vibecode_presets", nxt)
    return True


_TITLE_LIB_LOCK = threading.Lock()


def _title_presets_path(cfg: dict[str, Any]) -> Path:
    return get_data_dir(cfg) / "title_presets.json"


def _builtin_title_presets() -> list[dict[str, Any]]:
    return [
        {
            "id": "builtin_title_amber_hero",
            "name": "琥珀金竖批大标题",
            "kind": "title",
            "builtin": True,
            "sample_text": "重要观点提炼",
            "duration": 3.2,
            "style": {
                "fontFamily": "PingFang SC, Noto Sans SC, sans-serif",
                "fontSize": 66,
                "letterSpacing": 0.16,
                "lineHeight": 1.35,
                "color": "#fbbf24",
                "strokeColor": "#0b0d14",
                "strokeWidth": 6,
                "strokePosition": "outer",
                "shadowColor": "#000000",
                "shadowOpacity": 75,
                "shadowDistance": 6,
                "bgEnabled": True,
                "bgColor": "#0f141e",
                "bgOpacity": 82,
                "bgRadius": 16,
                "bgPadding": 18,
                "bottomPct": 44,
                "transitionPreset": "pop-spring",
            },
        },
        {
            "id": "builtin_title_glass_chapter",
            "name": "悬浮青蓝章节角标",
            "kind": "webcode",
            "builtin": True,
            "title": "关键章节",
            "subtitle": "核心方法拆解",
            "duration": 3.5,
            "html": render_webcode_html("glass_chapter", "关键章节", "核心方法拆解"),
            "compact_preview_html": render_compact_preview_html("glass_chapter", "关键章节", "核心方法拆解"),
        },
    ]


def get_all_title_presets(cfg: dict[str, Any]) -> list[dict[str, Any]]:
    p = _title_presets_path(cfg)
    custom: list[dict[str, Any]] = []
    with _TITLE_LIB_LOCK:
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    for it in raw:
                        if isinstance(it, dict) and it.get("id"):
                            if it.get("kind") == "webcode" and it.get("html"):
                                it["html"] = ensure_seek_postmessage_bridge(str(it["html"]))
                                it["compact_preview_html"] = render_compact_preview_html(
                                    "custom",
                                    str(it.get("title") or it.get("name") or "案例演示"),
                                    str(it.get("subtitle") or ""),
                                    custom_html=it["html"],
                                )
                            custom.append(it)
            except Exception:
                pass
    return [*custom, *_builtin_title_presets()]


def save_title_preset(cfg: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    p = _title_presets_path(cfg)
    p.parent.mkdir(parents=True, exist_ok=True)
    kind = str(payload.get("kind") or "title")
    name = str(payload.get("name") or payload.get("title") or payload.get("sample_text") or "自定义标题").strip()[:32]
    pid = f"tp_{uuid.uuid4().hex[:8]}"
    record: dict[str, Any] = {
        "id": pid,
        "name": name,
        "kind": "webcode" if kind == "webcode" else "title",
        "builtin": False,
        "duration": float(payload.get("duration") or 3.5),
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    if record["kind"] == "webcode":
        html = ensure_seek_postmessage_bridge(str(payload.get("html") or ""))
        record["title"] = str(payload.get("title") or name)[:32]
        record["subtitle"] = str(payload.get("subtitle") or "")[:48]
        record["html"] = html
        record["style"] = payload.get("style") if isinstance(payload.get("style"), dict) else {}
        record["compact_preview_html"] = render_compact_preview_html("custom", record["title"], record["subtitle"], custom_html=html)
    else:
        record["sample_text"] = str(payload.get("sample_text") or name)[:40]
        record["style"] = payload.get("style") if isinstance(payload.get("style"), dict) else {}

    with _TITLE_LIB_LOCK:
        existing: list[dict[str, Any]] = []
        if p.is_file():
            try:
                raw = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(raw, list):
                    existing = [x for x in raw if isinstance(x, dict)]
            except Exception:
                existing = []
        existing.insert(0, {k: v for k, v in record.items() if k != "compact_preview_html"})
        tmp = p.with_suffix(".tmp")
        tmp.write_text(json.dumps(existing[:60], ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(p)
    return record


def delete_title_preset(cfg: dict[str, Any], preset_id: str) -> bool:
    p = _title_presets_path(cfg)
    with _TITLE_LIB_LOCK:
        if not p.is_file():
            return False
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(raw, list):
                return False
            nxt = [x for x in raw if not (isinstance(x, dict) and str(x.get("id")) == preset_id)]
            if len(nxt) == len(raw):
                return False
            tmp = p.with_suffix(".tmp")
            tmp.write_text(json.dumps(nxt, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(p)
            return True
        except Exception:
            return False


def generate_custom_webcode(
    cfg: dict[str, Any],
    prompt: str,
    title_text: str = "",
    subtitle_text: str = "",
    duration_sec: float = 4.0,
    save_cache: bool = True,
) -> dict[str, Any]:
    """Generate seekable VibeCode overlay via LLM if configured, else deterministic template fallback."""
    t_txt = (title_text or prompt[:10] or "案例演示").strip()
    s_txt = (subtitle_text or "").strip()

    client, _ = get_capable_subtitle_ai_client(cfg)
    has_key = bool(getattr(client, "api_key", ""))
    result: dict[str, Any] | None = None
    if has_key:
        sys_prompt = (
            "你是专业代码动画设计师。请生成一个自包含的透明背景 HTML 页面（画布 1920x1080），"
            "仅使用纯 2D 矢量变换（translateX/translateY/scale/opacity，禁止 rotateX/rotateY/perspective 以防模糊），"
            "包含文字擦除(clip-path)或线条生长动效；"
            "中文显式设置 letter-spacing: 0.14em; white-space: nowrap; 主包装容器 id='card'，底部保留 240px 字幕安全区。"
            "必须挂载 window.__PAOYING_OVERLAY__ = { seek(localSec, durationSec) } 方法供外部播放头驱动，脚本末尾调用 window.__PAOYING_OVERLAY__.seek(0.0, 3.5)。"
            "仅输出 JSON：{\"reply\":\"...\",\"title\":\"...\",\"subtitle\":\"...\",\"html\":\"<!DOCTYPE html>...\"}。"
        )
        user_msg = f"需求：{prompt}\n建议主标：{t_txt}\n建议副标：{s_txt}\n时长：{duration_sec}s"
        try:
            res = client.chat(sys_prompt, [{"role": "user", "content": user_msg}])
            raw = res.reply or ""
            if "{" in raw and "}" in raw:
                obj = json.loads(raw[raw.find("{") : raw.rfind("}") + 1])
                if isinstance(obj, dict) and "__PAOYING_OVERLAY__" in str(obj.get("html") or ""):
                    result = {
                        "id": f"wc_{uuid.uuid4().hex[:8]}",
                        "title": str(obj.get("title") or t_txt),
                        "subtitle": str(obj.get("subtitle") or s_txt),
                        "html": str(obj["html"]),
                        "source": "ai",
                    }
        except Exception:
            result = None

    if result is None:
        result = {
            "id": f"wc_{uuid.uuid4().hex[:8]}",
            "title": t_txt,
            "subtitle": s_txt,
            "html": render_webcode_html("glass_chapter", t_txt, s_txt),
            "source": "template_fallback",
        }

    result["html"] = ensure_seek_postmessage_bridge(result["html"])
    result["compact_preview_html"] = render_compact_preview_html(
        "custom",
        result["title"],
        result["subtitle"],
        custom_html=result["html"],
    )
    if save_cache:
        save_vibecode_cache_item(cfg, result)
    return result
