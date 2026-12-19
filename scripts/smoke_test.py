#!/usr/bin/env python3
"""End-to-end smoke test for Paoying ('泡影') v1.0.0 backend engines & APIs."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import time
import wave
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

ROOT_DIR = Path(__file__).resolve().parent.parent
APP_DIR = ROOT_DIR / "app"
sys.path.insert(0, str(APP_DIR))


def _make_test_docx(path: Path) -> None:
    xml_body = (
        '<?xml version="1.0" encoding="UTF-8" standalone="yes"?>'
        '<w:document xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">'
        '<w:body>'
        '<w:p><w:r><w:t>大家好 我是泡掌</w:t></w:r></w:p>'
        '<w:p><w:r><w:t>今天用 Final Cut Pro 和 FFmpeg 测试 10-bit H.265 字幕校准</w:t></w:r></w:p>'
        '</w:body></w:document>'
    )
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr("word/document.xml", xml_body)


def _make_test_media(video_path: Path, audio_path: Path) -> None:
    ffmpeg = shutil.which("ffmpeg") or "/opt/homebrew/bin/ffmpeg"
    # 3-second 1080p 30fps video with speech-like tone bursts + silence valley (1.0s-1.4s)
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "color=c=0x18202c:s=1920x1080:r=30:d=3.0",
            "-f", "lavfi", "-i", "sine=f=440:r=48000:d=3.0",
            "-af", "volume='if(between(t,1.0,1.45),0.002,0.5)':eval=frame",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            str(video_path),
        ],
        check=True,
    )
    subprocess.run(
        [
            ffmpeg, "-y", "-v", "error",
            "-f", "lavfi", "-i", "sine=f=330:r=48000:d=2.0",
            str(audio_path),
        ],
        check=True,
    )


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="paoying_smoke_") as tmp_str:
        tmp = Path(tmp_str)
        os.environ["PAOYING_DATA_DIR"] = str(tmp / "paoying_data")
        os.environ["PAOYING_CONFIG_PATH"] = str(tmp / "config.json")

        from fastapi.testclient import TestClient
        import main as paoying_main
        import subtitle_engine

        video_path = tmp / "test_1080p.mp4"
        audio_path = tmp / "bgm_test.wav"
        docx_path = tmp / "script.docx"
        _make_test_media(video_path, audio_path)
        _make_test_docx(docx_path)

        with TestClient(paoying_main.app) as client:
            # 1. Health & Kongying auto-detection
            r = client.get("/api/health")
            assert r.status_code == 200, r.text
            hd = r.json()
            assert hd["ok"] is True and hd["app"] == "paoying"
            print("[1/7] /api/health OK:", hd["asr_engine"], "kongying_active=", hd["kongying"]["active"])

            r = client.get("/api/kongying/status")
            assert r.status_code == 200
            ky = r.json()["kongying"]
            print("[2/7] /api/kongying/status OK:", ky["mode"], "videos=", ky["video_count"])

            if ky["active"] and ky["video_count"] > 0:
                rv = client.get("/api/kongying/videos")
                assert rv.status_code == 200, rv.text
                vd = rv.json()
                assert len(vd["items"]) > 0, "Kongying videos should not be empty"
                assert len(vd["categories"]) > 0, "Kongying categories should sync"

            rp = client.post("/api/subtitles/presets", json={"name": "测试自定义样式", "style": {"fontSize": 54, "color": "#fbbf24"}})
            assert rp.status_code == 200, rp.text
            pid_new = rp.json()["item"]["id"]
            rd = client.delete(f"/api/subtitles/presets/{pid_new}")
            assert rd.status_code == 200, rd.text

            rc = client.get("/api/cache/stats")
            assert rc.status_code == 200 and rc.json()["ok"] is True

            # VibeCode presets (compact_preview_html + POST / GET / DELETE)
            rwp = client.get("/api/webcode/presets")
            assert rwp.status_code == 200, rwp.text
            tpls = rwp.json().get("webcode_templates", [])
            assert len(tpls) >= 1 and tpls[0].get("compact_preview_html"), "Missing compact_preview_html"

            rvp_post = client.post(
                "/api/vibecode/presets",
                json={"name": "测试自定义包装条", "title": "测试标题", "subtitle": "测试副标", "html": "<div>test</div>"},
            )
            assert rvp_post.status_code == 200, rvp_post.text
            vp_id = rvp_post.json()["item"]["id"]
            rvp_get = client.get("/api/vibecode/presets")
            assert rvp_get.status_code == 200 and any(x["id"] == vp_id for x in rvp_get.json().get("items", []))
            rvp_del = client.delete(f"/api/vibecode/presets/{vp_id}")
            assert rvp_del.status_code == 200, rvp_del.text

            # 2. Media probe & waveform
            r = client.post("/api/media/probe", json={"path": str(video_path)})
            assert r.status_code == 200, r.text
            probe = r.json()
            assert probe["width"] == 1920 and probe["height"] == 1080
            assert probe["delivery"]["tier"] == "master_1080p"

            r = client.post("/api/media/waveform", json={"path": str(video_path), "bins": 1000})
            assert r.status_code == 200
            wf = r.json()
            assert len(wf["peaks"]) == 1000
            print("[3/7] /api/media/probe + waveform OK:", probe["delivery"]["label"])

            # 3. DOCX parse + EDU segmentation + Calibration + Jianying Enter-to-Split
            with docx_path.open("rb") as fh:
                r = client.post("/api/subtitles/parse-script", files={"file": ("script.docx", fh, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")})
            assert r.status_code == 200, r.text
            parsed = r.json()
            assert "Final Cut Pro" in parsed["text"] and "FFmpeg" in parsed["terms"]

            rms, dur, _ = subtitle_engine.extract_16k_wav_and_rms(paoying_main.config.load_config(), str(video_path))
            words = [
                {"word": "大家好", "start": 0.1, "end": 0.45, "prob": 0.95},
                {"word": "我是泡掌", "start": 0.48, "end": 0.95, "prob": 0.95},
                {"word": "如果", "start": 1.48, "end": 1.75, "prob": 0.95},
                {"word": "测试一下", "start": 1.78, "end": 2.45, "prob": 0.95},
            ]
            edus = subtitle_engine.segment_words_into_edus(words, rms)
            cal = subtitle_engine.calibrate_cues_to_waveform(edus, rms, dur, fps=30.0)
            assert len(cal) >= 2
            split_req = {"cue": cal[0], "split_index": 3, "video_path": str(video_path), "fps": 30.0}
            r = client.post("/api/subtitles/split", json=split_req)
            assert r.status_code == 200, r.text
            split_cues = r.json()["cues"]
            assert len(split_cues) == 2 and split_cues[0]["end"] == split_cues[1]["start"]
            print("[4/7] .docx + EDU + Waveform Calibration + Enter-to-Split OK:", [c["text"] for c in split_cues])

            # 4. Agent-First Tool Bus & AI Workbench Chat
            r = client.post("/api/ai/workbench-chat", json={"message": "开启全局防爆音人声闪避", "context": {"duration": 3.0}})
            assert r.status_code == 200
            assert r.json()["actions"][0]["tool"] == "audio.set_auto_duck"
            r = client.post("/api/ai/workbench-chat", json={"message": "在当前区间生成代码动画：关键帧缓动", "context": {"current_time": 0.5}})
            assert r.status_code == 200
            wc_act = r.json()["actions"][0]
            assert wc_act["tool"] == "webcode.insert_clip" and "__PAOYING_OVERLAY__" in wc_act["args"]["overlay"]["html"]
            print("[5/7] AI Workbench Tool Bus OK:", wc_act["args"]["overlay"]["title"])

            # 5. FCPXML Round-Trip (Scheme B + Scheme A Original Spine Injection with Subtitles + Audio Keyframes)
            clips_payload = [
                {
                    "clip_id": "c1",
                    "track": "bgm",
                    "lane": 0,
                    "title_cn": "测试配乐",
                    "mac_path": str(audio_path),
                    "start_sec": 0.0,
                    "duration_sec": 2.0,
                    "trim_start_sec": 0.0,
                    "asset_duration": 2.0,
                    "gain_db": -8.0,
                    "fade_in": 0.3,
                    "fade_out": 0.4,
                    "keyframes": [{"time_sec": 0.0, "db": -8.0}, {"time_sec": 1.0, "db": -18.0}, {"time_sec": 2.0, "db": -8.0}],
                }
            ]
            r = client.post("/api/packaging/export-fcpxml", json={
                "project_name": "冒烟测试",
                "fps": 30.0,
                "duration": 3.0,
                "clips": clips_payload,
                "subtitles": split_cues,
                "include_subtitles": True,
            })
            assert r.status_code == 200, r.text
            xml_b = r.json()["fcpxml"]
            root_b = ET.fromstring(xml_b)
            assert root_b.find(".//caption") is not None and root_b.find(".//adjust-volume") is not None
            assert "captionFormat=SRT." in xml_b and root_b.find(".//title") is None, "Subtitles must use native SRT <caption> mode"
            dtd_path = Path("/Applications/Final Cut Pro.app/Contents/Frameworks/Interchange.framework/Versions/A/Resources/FCPXMLv1_11.dtd")
            if dtd_path.is_file() and Path("/usr/bin/xmllint").is_file():
                dtd_url = dtd_path.as_uri()
                v_b = subprocess.run(["/usr/bin/xmllint", "--noout", "--dtdvalid", dtd_url, "-"], input=xml_b, text=True, capture_output=True)
                assert v_b.returncode == 0, f"Scheme B FCPXML DTD error: {v_b.stderr}"

            orig_xml = """<?xml version="1.0" encoding="UTF-8"?>
<fcpxml version="1.11"><resources><format id="r1" frameDuration="100/3000s" width="1920" height="1080"/><asset id="r2" name="A001" start="0s" duration="9000/3000s" hasVideo="1" hasAudio="1"><media-rep kind="original-media" src="file:///tmp/A001.mov"/></asset></resources>
<library><event name="E"><project name="OriginalProj"><sequence format="r1" duration="9000/3000s"><spine><asset-clip ref="r2" offset="0s" start="0s" duration="9000/3000s" name="A001"/></spine></sequence></project></event></library></fcpxml>"""
            r = client.post("/api/packaging/export-fcpxml", json={
                "project_name": "冒烟测试",
                "fps": 30.0,
                "duration": 3.0,
                "original_fcpxml": orig_xml,
                "clips": clips_payload,
                "subtitles": split_cues,
                "include_subtitles": True,
            })
            assert r.status_code == 200, r.text
            assert r.json()["mode"] == "scheme_a"
            root_a = ET.fromstring(r.json()["fcpxml"])
            assert root_a.find(".//spine/asset-clip/caption") is not None
            assert "captionFormat=SRT." in r.json()["fcpxml"] and root_a.find(".//spine/asset-clip/title") is None
            if dtd_path.is_file() and Path("/usr/bin/xmllint").is_file():
                v_a = subprocess.run(["/usr/bin/xmllint", "--noout", "--dtdvalid", dtd_path.as_uri(), "-"], input=r.json()["fcpxml"], text=True, capture_output=True)
                assert v_a.returncode == 0, f"Scheme A FCPXML DTD error: {v_a.stderr}"

            # Verify ephemeral AI cache audio auto-archives to sibling folder next to FCP library/video
            cache_dir = paoying_main.packaging.get_packaging_ai_cache_dir(paoying_main.config.load_config())
            ephem_wav = cache_dir / "ai_test_cache.wav"
            shutil.copy2(str(audio_path), str(ephem_wav))
            fcp_parent = tmp / "FCP_Proj"
            fcp_parent.mkdir(parents=True, exist_ok=True)
            r_arch = client.post("/api/packaging/export-fcpxml", json={
                "project_name": "归档测试",
                "fps": 30.0,
                "duration": 3.0,
                "fcp_archive_base_dir": str(fcp_parent),
                "clips": [{
                    "clip_id": "c_ai",
                    "track": "bgm",
                    "lane": 0,
                    "title_cn": "AI定制配乐",
                    "mac_path": str(ephem_wav),
                    "source_mode": "packaging_ai_cache",
                    "start_sec": 0.0,
                    "duration_sec": 2.0,
                    "asset_duration": 2.0,
                    "gain_db": -8.0,
                }],
                "subtitles": [],
                "include_subtitles": False,
            })
            assert r_arch.status_code == 200, r_arch.text
            arch_res = r_arch.json()
            from urllib.parse import quote as url_quote
            assert arch_res["archived_count"] == 1
            assert Path(arch_res["archive_dir"]).parent == fcp_parent
            assert url_quote("泡影AI音频归档_") in arch_res["fcpxml"] or "泡影AI音频归档_" in arch_res["fcpxml"]
            assert list(Path(arch_res["archive_dir"]).glob("*.wav"))
            print("[6/7] FCPXML Scheme A + Scheme B + AI Audio Archive OK")

            # 6. Direct 1080p Final Render with Subtitles + Mixed Audio
            out_mp4 = tmp / "final_1080p.mp4"
            r = client.post("/api/render/start", json={
                "video_path": str(video_path),
                "output_path": str(out_mp4),
                "duration": 3.0,
                "codec": "hevc_10bit",
                "include_subtitles": True,
                "subtitles": split_cues,
                "subtitle_style": {"fontSize": 52, "color": "#ffffff", "strokeEnabled": True, "strokeWidth": 4},
                "clips": clips_payload,
            })
            assert r.status_code == 200, r.text
            jid = r.json()["job_id"]
            st = {}
            for _ in range(60):
                sr = client.get(f"/api/render/status/{jid}")
                st = sr.json()
                if st["status"] in ("done", "error"):
                    break
                time.sleep(0.3)
            assert st.get("status") == "done", st
            assert out_mp4.is_file() and out_mp4.stat().st_size > 10000
            vstream = next((s for s in st["ffprobe"].get("streams", []) if s.get("width")), {})
            assert vstream.get("width") == 1920 and vstream.get("height") == 1080
            print("[7/8] Direct 1080p 10-bit HEVC Render OK:", vstream)

            # 8. Round 4 Checks: @ unequal-length script align, model status, agent status, VibeCode postMessage
            mock_words = [
                {"word": ch, "start": 0.1 * i, "end": 0.1 * (i + 1), "prob": 0.9}
                for i, ch in enumerate(["在", "春", "节", "期", "间", "ate", "你", "的", "人", "一", "定", "不", "会", "少"])
            ]
            aligned, corrs = subtitle_engine._map_script_terminology_onto_words(mock_words, "在春节期间@你的人一定不会少")
            joined = "".join(w["word"] for w in aligned)
            assert "@" in joined and "ate" not in joined, f"Expected @ replacement, got {joined}"

            rms_st = client.get("/api/subtitles/model-status")
            assert rms_st.status_code == 200 and rms_st.json().get("ok") is True, rms_st.text

            rag = client.get("/api/agent/status")
            assert rag.status_code == 200 and rag.json().get("ok") is True, rag.text

            r_ag_test = client.post("/api/agent/test", json={"provider": "auto"})
            assert r_ag_test.status_code == 200 and r_ag_test.json().get("provider") in ("antigravity", "opencode", "builtin"), r_ag_test.text
            if rag.json().get("agy_available"):
                assert r_ag_test.json().get("provider") == "antigravity", r_ag_test.text

            r_ag_models = client.get("/api/agent/models", params={"provider": "antigravity"})
            assert r_ag_models.status_code == 200 and r_ag_models.json().get("ok") is True, r_ag_models.text

            r_ag_gen = client.post("/api/vibecode/agent-generate", json={
                "prompt": "",
                "start_sec": 0.0,
                "end_sec": 3.0,
                "video_path": str(video_path),
                "subtitle_lines": ["重点概念展示", "第二行说明"],
                "provider": "builtin",
            })
            assert r_ag_gen.status_code == 200 and "__PAOYING_OVERLAY__" in r_ag_gen.json().get("html", ""), r_ag_gen.text

            import webcode_library
            compact_html = webcode_library.render_compact_preview_html("step_badge", "测试卡片", "动态预览")
            assert "paoying-seek" in compact_html and "__PAOYING_OVERLAY__" in compact_html

            # 9. Round 6 Checks: 20ms vu_peaks, online favorites endpoint, Kongying thumb_urls
            rwv = client.post("/api/media/waveform", json={"path": str(video_path), "bins": 200})
            assert rwv.status_code == 200 and rwv.json().get("ok") is True, rwv.text
            wvd = rwv.json()
            assert isinstance(wvd.get("vu_peaks"), list) and isinstance(wvd.get("vu_hop_sec"), (int, float)), wvd

            rfav = client.get("/api/audio/online/favorites")
            assert rfav.status_code == 200 and rfav.json().get("ok") is True and isinstance(rfav.json().get("keys"), list), rfav.text

            rkyv = client.get("/api/kongying/videos", params={"limit": 5})
            assert rkyv.status_code == 200 and rkyv.json().get("ok") is True, rkyv.text
            for vit in rkyv.json().get("items") or []:
                assert isinstance(vit.get("thumb_urls"), list), f"Missing thumb_urls on video item: {vit}"

            # 10. Round 7 Checks: subtitle_engine v2.1 hallucination filter, ate->@, 王義之->王羲之
            assert subtitle_engine._is_hallucination_text("请不吝点赞 订阅转发 打赏支持明镜与点点栏目") is True
            assert subtitle_engine._is_hallucination_text("正常书法口播内容") is False

            w_at = [
                {"word": "在春节期间", "start": 0.0, "end": 0.8},
                {"word": "ate", "start": 0.8, "end": 1.1},
                {"word": "你的人一定不会少", "start": 1.1, "end": 2.2},
            ]
            mapped_at, _ = subtitle_engine._map_script_terminology_onto_words(w_at, "在春节期间@你的人一定不会少")
            joined_at = "".join(x["word"] for x in mapped_at)
            assert "@" in joined_at and "ate" not in joined_at.lower(), f"Expected @ alignment, got: {joined_at}"

            w_trad = [
                {"word": "大书法家", "start": 0.0, "end": 0.8},
                {"word": "王義之", "start": 0.8, "end": 1.4},
                {"word": "在门前", "start": 1.4, "end": 2.0},
            ]
            mapped_trad, _ = subtitle_engine._map_script_terminology_onto_words(w_trad, "大书法家王羲之在门前")
            joined_trad = "".join(x["word"] for x in mapped_trad)
            assert "王羲之" in joined_trad and "義" not in joined_trad, f"Expected 王羲之, got: {joined_trad}"

            # 11. Round 8 Checks: Mixkit CDN URL whitelist & redirect-aware httpx helper
            import audio_vault
            import models_api
            assert audio_vault.validate_online_audio_url("https://assets.mixkit.co/active_storage/sfx/2393/2393-preview.mp3").startswith("https://assets.mixkit.co/")
            with models_api._make_httpx_client(timeout=5.0, follow_redirects=True) as hc:
                assert hc.follow_redirects is True

            # 12. Round 9 Checks: long-silence cue onset snap, 100Hz hires_peaks_b64, /api/stash CRUD
            rms_gap = [1200.0 if (i < 100 or 450 <= i < 550) else 25.0 for i in range(600)]
            cues_gap = [
                {"id": "s1", "start": 0.0, "end": 1.9, "text": "第一句引子"},
                {"id": "s2", "start": 2.0, "end": 11.0, "text": "后面的引子可以适当写扁"},
            ]
            cal_gap = subtitle_engine.calibrate_cues_to_waveform(cues_gap, rms_gap, duration=12.0, fps=30.0)
            assert cal_gap[1]["start"] >= 8.85, f"Expected long-silence onset snap >= 8.85s, got {cal_gap[1]}"

            assert wvd.get("hires_hz") == 100 and isinstance(wvd.get("hires_peaks_b64"), str) and len(wvd.get("hires_peaks_b64")) > 0, wvd

            rst_post = client.post("/api/stash", json={
                "kind": "audio",
                "title": "测试转场音",
                "duration": 2.5,
                "badges": ["关键帧"],
                "data": {"title_cn": "测试转场音", "duration_sec": 2.5, "keyframes": [{"id": "k1", "time_sec": 0.0, "db": -3.0}, {"id": "k2", "time_sec": 2.5, "db": -9.0}]},
            })
            assert rst_post.status_code == 200 and rst_post.json().get("ok") is True, rst_post.text
            stash_id = rst_post.json()["item"]["id"]
            rst_get = client.get("/api/stash")
            assert rst_get.status_code == 200 and any(x["id"] == stash_id and len(x["data"]["keyframes"]) == 2 for x in rst_get.json().get("items", [])), rst_get.text
            rst_del = client.delete(f"/api/stash/{stash_id}")
            assert rst_del.status_code == 200 and all(x["id"] != stash_id for x in rst_del.json().get("items", [])), rst_del.text

            # 13. Round 10 Checks: Zero-flash Frame 0 VibeCode, Runtime Bridge v2, fitCompact seek(1.2), Title Library CRUD, Translate & Trad conversion
            wc_html = webcode_library.render_webcode_html("glass_chapter", "测试主标", "测试副标")
            assert "seek(0.0, 3.5)" in wc_html and "paoying-bounds" in wc_html and "paoying-text" in wc_html and "paoying-style" in wc_html
            cmp_html = webcode_library.render_compact_preview_html("custom", "测试主标", "测试副标", custom_html=wc_html)
            assert "fitCompact" in cmp_html and "seek(1.2, 3.5)" in cmp_html

            rtp1 = client.post("/api/title/presets", json={
                "kind": "title",
                "name": "测试琥珀标题",
                "sample_text": "重要观点",
                "style": {"fontSize": 64, "color": "#fbbf24"},
            })
            assert rtp1.status_code == 200 and rtp1.json().get("ok") is True, rtp1.text
            tp1_id = rtp1.json()["item"]["id"]

            rtp2 = client.post("/api/title/presets", json={
                "kind": "webcode",
                "name": "测试动效角标",
                "title": "动效角标",
                "subtitle": "副标",
                "html": wc_html,
            })
            assert rtp2.status_code == 200 and rtp2.json().get("ok") is True, rtp2.text
            tp2_id = rtp2.json()["item"]["id"]

            rtpg = client.get("/api/title/presets")
            tp_ids = {x["id"] for x in rtpg.json().get("items", [])}
            assert tp1_id in tp_ids and tp2_id in tp_ids
            assert client.delete(f"/api/title/presets/{tp1_id}").status_code == 200
            assert client.delete(f"/api/title/presets/{tp2_id}").status_code == 200

            r_tr_empty = client.post("/api/subtitles/translate", json={"cues": [], "target_lang": "en"})
            assert r_tr_empty.status_code == 400 and "字幕" in str(r_tr_empty.json().get("detail", ""))
            assert subtitle_engine._simp_to_trad("简体视频红书") != "简体视频红书"

            print("[9/9] Round 4-10 Checks (Round 10 zero-flash VibeCode, Title Library CRUD, translate/simp2trad + all prior rounds) OK")

            # 14. Round 11 Checks: Bridge v3, /api/vibecode/upgrade-html, ASS \fad(, Sticker Vault, chroma_key, ZH_ALIAS, path guard, Stash PATCH tag
            import numpy as np
            from PIL import Image
            import render_engine
            import sticker_vault

            v2_html = "<html><body><div id='card'>hi</div><script>(function(){ if (window.__paoyingBridgeV2) return; })();</script></body></html>"
            r_up = client.post("/api/vibecode/upgrade-html", json={"html": v2_html})
            assert r_up.status_code == 200 and r_up.json().get("ok") is True, r_up.text
            up_html = r_up.json()["html"]
            assert "__paoyingBridgeV2" not in up_html and "__paoyingBridgeV3" in up_html and "getAnimations" in up_html
            up_twice = webcode_library.ensure_seek_postmessage_bridge(up_html)
            assert up_twice.count("__paoyingBridgeV3)") == 1

            ass_txt = render_engine.build_ass_subtitles(
                [{"start": 0.2, "end": 2.0, "text": "测试转场字幕"}],
                {"fontSize": 52, "transitionPreset": "fade-up"},
                1920,
                1080,
            )
            assert r"\fad(" in ass_txt, f"Expected ASS fad tag, got: {ass_txt}"

            im = Image.new("RGBA", (4, 4), (0, 255, 0, 255))
            im.putpixel((1, 1), (255, 0, 0, 255))
            keyed = sticker_vault.chroma_key_to_rgba(im)
            assert keyed.getpixel((0, 0))[3] == 0, f"Green pixel alpha should be 0, got {keyed.getpixel((0, 0))}"
            assert keyed.getpixel((1, 1))[3] == 255, f"Red pixel alpha should remain 255, got {keyed.getpixel((1, 1))}"

            assert "arrow" in sticker_vault._expand_query_terms("箭头")
            try:
                sticker_vault.resolve_sticker_file(paoying_main.config.load_config(), "cache", "../x.png")
                raise AssertionError("Expected ValueError for path traversal")
            except ValueError:
                pass

            c_stats = paoying_main.packaging.get_all_cache_stats(paoying_main.config.load_config())
            assert "stickers" in (c_stats.get("buckets") or {}), f"Missing stickers bucket: {c_stats}"

            # Stash PATCH tag persistence check
            rst_p = client.post("/api/stash", json={"kind": "sticker", "tag": 1, "title": "标签测试贴图", "duration": 3.0, "data": {"id": "stk_t", "title": "标签测试贴图", "url": "/api/stickers/file/cache/a.png", "start": 0, "end": 3}})
            assert rst_p.status_code == 200
            st_p_id = rst_p.json()["item"]["id"]
            rp_patch = client.patch(f"/api/stash/{st_p_id}", json={"tag": 4})
            assert rp_patch.status_code == 200 and any(x["id"] == st_p_id and x.get("tag") == 4 for x in rp_patch.json().get("items", []))
            assert client.delete(f"/api/stash/{st_p_id}").status_code == 200

            # Network-tolerant OpenMoji search
            try:
                rom = client.get("/api/stickers/search?source=openmoji&q=箭头&limit=5")
                if rom.status_code == 200:
                    om_items = rom.json().get("items") or []
                    if om_items:
                        assert om_items[0]["format"] == "svg"
            except Exception:
                pass

            print("[10/10] Round 11 Checks (Bridge v3, upgrade-html, ASS anim, chroma_key, ZH_ALIAS, stickers cache, Stash tag PATCH) OK")

            # 15. Round 12 Checks: paoying_snap RGBA, overlay_renderer PNG seq, Stash tags/clear, unified FCPXML archive, render_engine overlay composite
            import overlay_renderer

            snap_bin = overlay_renderer.resolve_snap_bin()
            assert snap_bin and Path(snap_bin).exists(), f"Missing paoying_snap binary: {snap_bin}"

            svg_file = tmp / "test_arrow.svg"
            svg_file.write_text(
                '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 72 72"><circle cx="36" cy="36" r="22" fill="#f59e0b"/></svg>',
                encoding="utf-8",
            )
            seq_meta = overlay_renderer.prepare_sticker_png_sequence(
                paoying_main.config.load_config(),
                "smoke_svg_arrow",
                svg_file,
            )
            assert seq_meta and seq_meta.get("frame_count", 0) >= 1, f"SVG sequence failed: {seq_meta}"
            frame1_path = Path(seq_meta["dir"]) / seq_meta["frames"][0]
            assert frame1_path.exists()
            with Image.open(frame1_path) as fr_img:
                rgba_img = fr_img.convert("RGBA")
                assert rgba_img.getpixel((0, 0))[3] == 0, f"Expected transparent corner, got {rgba_img.getpixel((0, 0))}"
                assert rgba_img.getpixel((rgba_img.width // 2, rgba_img.height // 2))[3] > 200

            r_seq = client.get("/api/stickers/seq/smoke_svg_arrow/frame_0001.png")
            assert r_seq.status_code == 200 and r_seq.headers.get("content-type", "").startswith("image/png")

            r_prep = client.post("/api/stickers/prepare-sequence", json={
                "id": "stk_smoke_1",
                "sticker_id": "smoke_svg_arrow",
                "mac_path": str(svg_file),
                "format": "svg",
                "title": "测试箭头",
            })
            assert r_prep.status_code == 200 and r_prep.json().get("ok") is True and len(r_prep.json().get("frame_urls") or []) >= 1

            # Stash custom tags + Clear All check
            r_tags = client.put("/api/stash/tags", json={"tags": [{"id": 1, "name": "氛围音效"}, {"id": 2, "name": "标题预设"}, {"id": 3, "name": "常用贴图"}]})
            assert r_tags.status_code == 200 and len(r_tags.json().get("tags", [])) == 3
            r_st_add = client.post("/api/stash", json={"kind": "sticker", "tag": 3, "title": "清空测试贴图", "duration": 2.0, "data": {"id": "stk_c", "title": "清空测试贴图"}})
            assert r_st_add.status_code == 200 and len(r_st_add.json().get("items", [])) >= 1
            r_st_clr = client.delete("/api/stash")
            assert r_st_clr.status_code == 200 and r_st_clr.json().get("items") == []

            # Unified FCPXML + sibling archive (SRT + 包装序列) check
            r_fcp = client.post("/api/packaging/export-fcpxml", json={
                "project_name": "Round12测试工程",
                "fps": 30,
                "duration": 3.0,
                "video_path": str(video_path),
                "clips": [
                    {
                        "clip_id": "ac_r12",
                        "track": "bgm",
                        "mac_path": str(audio_path),
                        "title_cn": "测试配乐",
                        "start_sec": 0.0,
                        "duration_sec": 1.5,
                        "gain_db": -6.0,
                    }
                ],
                "subtitles": [{"id": "s1", "start": 0.2, "end": 1.8, "text": "第一句字幕"}],
                "include_subtitles": True,
                "sticker_clips": [{
                    "id": "stk_fcp_1",
                    "sticker_id": "smoke_svg_arrow",
                    "mac_path": str(svg_file),
                    "format": "svg",
                    "title": "FCPX箭头",
                    "start": 0.3,
                    "end": 1.4,
                    "transform": {"x": 120, "y": -80, "scale": 100, "rotation": 0, "opacity": 90},
                }],
                "title_clips": [{
                    "id": "ttl_fcp_1",
                    "text": "重点演示",
                    "start": 0.5,
                    "end": 1.6,
                    "style": {"fontSize": 64, "color": "#fbbf24", "bottomPct": 45},
                    "transform": {"x": 0, "y": 0, "scale": 100, "rotation": 0, "opacity": 100},
                }],
            })
            assert r_fcp.status_code == 200, r_fcp.text
            fcp_d = r_fcp.json()
            assert fcp_d.get("overlay_count", 0) >= 2, f"Expected >=2 archived overlays: {fcp_d}"
            assert fcp_d.get("srt_archive_path") and Path(fcp_d["srt_archive_path"]).exists()
            assert any(Path(d_p).is_dir() and list(Path(d_p).glob("frame_*.png")) for d_p in (fcp_d.get("overlay_dirs") or []))
            assert 'lane="3"' in (fcp_d.get("fcpxml") or ""), "Missing lane=3 overlay clip in FCPXML"

            # Direct render with sticker overlay compositing check
            r_rnd = client.post("/api/render/start", json={
                "video_path": str(video_path),
                "duration": 1.5,
                "fps": 30,
                "codec": "h264_hw",
                "include_subtitles": True,
                "subtitles": [{"id": "rs1", "start": 0.1, "end": 1.2, "text": "压制测试"}],
                "subtitle_style": {"fontSize": 48, "color": "#ffffff"},
                "clips": [],
                "sticker_clips": [{
                    "id": "stk_rnd_1",
                    "sticker_id": "smoke_svg_arrow",
                    "mac_path": str(svg_file),
                    "format": "svg",
                    "title": "压制贴图",
                    "start": 0.2,
                    "end": 1.1,
                    "transform": {"x": 80, "y": -60, "scale": 90, "rotation": 0, "opacity": 100},
                }],
            })
            assert r_rnd.status_code == 200 and r_rnd.json().get("ok") is True, r_rnd.text
            rnd_id = r_rnd.json()["job_id"]
            rnd_status = None
            for _ in range(90):
                rs_resp = client.get(f"/api/render/status/{rnd_id}")
                rnd_status = rs_resp.json()
                if rnd_status.get("status") != "running":
                    break
                time.sleep(0.25)
            assert rnd_status and rnd_status.get("status") == "done", f"Render failed: {rnd_status}"
            assert Path(rnd_status["output_path"]).exists() and Path(rnd_status["output_path"]).stat().st_size > 10000

            print("[11/11] Round 12 Checks (paoying_snap RGBA, PNG seq, Stash tags/clear, unified FCPXML archive, overlay direct render) OK")

            # 16. Round 13 Checks: /api/subtitles/save-srt, /api/export/still-frame, /api/export/audio-stems (bus & stems)
            srt_out = tmp / "round13_test.srt"
            r_srt = client.post("/api/subtitles/save-srt", json={
                "cues": [{"start": 0.1, "end": 1.5, "text": "第十三轮字幕导出"}],
                "fps": 30,
                "save_path": str(srt_out),
            })
            assert r_srt.status_code == 200 and r_srt.json().get("ok") is True, r_srt.text
            assert srt_out.is_file() and "第十三轮字幕导出" in srt_out.read_text(encoding="utf-8")

            still_out = tmp / "round13_still.png"
            r_still = client.post("/api/export/still-frame", json={
                "video_path": str(video_path),
                "time_sec": 0.5,
                "duration": 3.0,
                "fps": 30,
                "output_path": str(still_out),
                "include_subtitles": True,
                "subtitles": [{"id": "st1", "start": 0.2, "end": 1.2, "text": "静帧合成字幕"}],
                "subtitle_style": {"fontSize": 52, "color": "#ffffff"},
                "sticker_clips": [{
                    "id": "stk_st_1",
                    "sticker_id": "smoke_svg_arrow",
                    "mac_path": str(svg_file),
                    "format": "svg",
                    "title": "静帧贴图",
                    "start": 0.1,
                    "end": 1.5,
                    "transform": {"x": 50, "y": -40, "scale": 100, "rotation": 0, "opacity": 100},
                }],
            })
            assert r_still.status_code == 200 and r_still.json().get("ok") is True, r_still.text
            assert still_out.is_file() and still_out.stat().st_size > 1000
            with Image.open(still_out) as sim:
                assert sim.size == (1920, 1080)

            bus_out = tmp / "round13_bus.wav"
            stem_dir = tmp / "round13_stems"
            stem_tracks = [
                {"key": "ref", "name": "原片人声"},
                {"key": "bgm:0", "name": "音乐轨 1"},
            ]
            stem_clips = [{
                "clip_id": "ac_st_1",
                "track": "bgm",
                "lane": 0,
                "mac_path": str(audio_path),
                "title_cn": "测试分轨配乐",
                "start_sec": 0.2,
                "duration_sec": 1.4,
                "gain_db": -3.0,
                "fade_in": 0.1,
                "fade_out": 0.1,
            }]
            r_bus = client.post("/api/export/audio-stems", json={
                "mode": "bus",
                "format": "wav",
                "project_name": "十三轮工程",
                "video_path": str(video_path),
                "duration": 2.5,
                "tracks": stem_tracks,
                "clips": stem_clips,
                "output_path": str(bus_out),
            })
            assert r_bus.status_code == 200 and r_bus.json().get("ok") is True, r_bus.text
            assert bus_out.is_file() and bus_out.stat().st_size > 10000

            r_stems = client.post("/api/export/audio-stems", json={
                "mode": "stems",
                "format": "wav",
                "project_name": "十三轮工程",
                "video_path": str(video_path),
                "duration": 2.5,
                "tracks": stem_tracks,
                "clips": stem_clips,
                "output_dir": str(stem_dir),
            })
            assert r_stems.status_code == 200 and r_stems.json().get("ok") is True, r_stems.text
            stem_files = r_stems.json().get("files") or []
            assert len(stem_files) == 2 and all(Path(f).is_file() and Path(f).stat().st_size > 10000 for f in stem_files)

            print("[12/12] Round 13 Checks (save-srt, still-frame composite, audio-stems bus & stems export) OK")

            # 17. Round 14 Checks: project audio symlink import/unlink, local audio vault delete, render cancel & custom output_path
            raw_r14 = tmp / "原文件保留名_R14.wav"
            shutil.copyfile(audio_path, raw_r14)
            r_pa_imp = client.post("/api/packaging/project-audio-import", json={
                "project_id": "proj_smoke_r14",
                "paths": [str(raw_r14)],
            })
            assert r_pa_imp.status_code == 200 and r_pa_imp.json().get("ok") is True, r_pa_imp.text
            pa_items = r_pa_imp.json().get("items") or []
            assert len(pa_items) == 1, f"Expected 1 symlink audio item: {pa_items}"
            assert pa_items[0]["filename"] == "原文件保留名_R14.wav", f"Expected exact filename preserved: {pa_items[0]}"
            sym_path = Path(pa_items[0]["symlink_path"])
            assert sym_path.is_symlink(), f"Expected symlink at {sym_path}"

            r_pa_del = client.request("DELETE", "/api/packaging/project-audio-link", json={"symlink_path": str(sym_path)})
            assert r_pa_del.status_code == 200 and r_pa_del.json().get("unlinked") is True, r_pa_del.text
            assert not sym_path.exists() and not sym_path.is_symlink()
            assert raw_r14.is_file(), "Original audio file should remain intact after unlinking symlink"

            # Local audio vault delete check (sandboxed temp DB)
            vault_test_wav = tmp / "vault_delete_test.wav"
            shutil.copyfile(audio_path, vault_test_wav)
            r_vi = client.post("/api/audio/import-paths", json={"paths": [str(vault_test_wav)]})
            assert r_vi.status_code == 200, r_vi.text
            vi_items = r_vi.json().get("imported") or []
            if vi_items:
                vid = vi_items[0]["id"]
                r_vd = client.delete(f"/api/audio/item/{vid}")
                assert r_vd.status_code == 200 and r_vd.json().get("deleted") is True, r_vd.text
            r_vd_404 = client.delete("/api/audio/item/99999999")
            assert r_vd_404.status_code == 404, r_vd_404.text

            # Custom render output_path + cancel endpoint cleanup check
            custom_render_out = tmp / "r14_custom_cancel_out.mp4"
            r_rc_start = client.post("/api/render/start", json={
                "video_path": str(video_path),
                "output_path": str(custom_render_out),
                "duration": 3.0,
                "fps": 30,
                "codec": "h264",
                "include_subtitles": False,
                "clips": [],
                "sticker_clips": [{
                    "id": "stk_rc_1",
                    "sticker_id": "smoke_svg_arrow",
                    "mac_path": str(svg_file),
                    "format": "svg",
                    "title": "取消测试",
                    "start": 0.0,
                    "end": 2.5,
                    "transform": {"x": 0, "y": 0, "scale": 100, "rotation": 0, "opacity": 100},
                }],
                "muted_tracks": {"ref": True},
                "solo_tracks": {},
            })
            assert r_rc_start.status_code == 200 and r_rc_start.json().get("ok") is True, r_rc_start.text
            rc_job_id = r_rc_start.json()["job_id"]
            r_rc_cancel = client.post(f"/api/render/cancel/{rc_job_id}")
            assert r_rc_cancel.status_code == 200 and r_rc_cancel.json().get("ok") is True, r_rc_cancel.text
            rc_final = None
            for _ in range(40):
                rc_final = client.get(f"/api/render/status/{rc_job_id}").json()
                if rc_final.get("status") != "running":
                    break
                time.sleep(0.15)
            assert rc_final and rc_final.get("status") in ("cancelled", "done"), f"Unexpected cancel state: {rc_final}"
            if rc_final.get("status") == "cancelled":
                assert not custom_render_out.exists(), "Cancelled render must unlink partial output file"

            print("[13/13] Round 14 Checks (project audio symlink import/unlink, local vault delete, render cancel & custom output_path) OK")

            # 18. Round 15 Checks: Multi-track batch SRT export
            srt_batch_dir = tmp / "round15_srt_batch"
            r_srt_b = client.post("/api/subtitles/save-srt-batch", json={
                "project_name": "多语测试工程",
                "fps": 30,
                "output_dir": str(srt_batch_dir),
                "tracks": [
                    {"name": "中文", "cues": [{"start": 0.1, "end": 1.2, "text": "你好世界"}]},
                    {"name": "English", "cues": [{"start": 0.1, "end": 1.2, "text": "Hello World"}]},
                ],
            })
            assert r_srt_b.status_code == 200 and r_srt_b.json().get("ok") is True, r_srt_b.text
            srt_b_files = [Path(f) for f in (r_srt_b.json().get("files") or [])]
            assert len(srt_b_files) == 2 and all(fp.is_file() for fp in srt_b_files), f"Missing batch SRT files: {srt_b_files}"
            assert "你好世界" in srt_b_files[0].read_text(encoding="utf-8")
            assert "Hello World" in srt_b_files[1].read_text(encoding="utf-8")
            assert "中文" in srt_b_files[0].name and "English" in srt_b_files[1].name

            print("[14/14] Round 15 Checks (multi-track save-srt-batch independent exports) OK")

            # 19. Round 16 (v1.0) Checks: Version 1.0.0 + static AOT Tailwind CSS
            assert str(hd.get("version") or "").startswith("1.0."), f"Expected version 1.0.x, got: {hd}"
            r_idx = client.get("/")
            assert r_idx.status_code == 200, r_idx.text
            assert "/static/tailwind.compiled.css?v=" in r_idx.text, "Index missing AOT compiled Tailwind CSS"
            assert "/static/vendor/tailwindcss.js" not in r_idx.text, "Index must not load runtime Tailwind JIT CDN script"
            assert "v1.0" in r_idx.text, "Index missing v1.0 badge"
            r_tw = client.get("/static/tailwind.compiled.css")
            assert r_tw.status_code == 200 and len(r_tw.text) > 25000, f"Unexpected compiled CSS len={len(r_tw.text)}"
            assert ".w-\\[980px\\]" in r_tw.text, "Compiled CSS missing .w-[980px] utility"
            print("[15/15] Round 16 (v1.0) Checks (version 1.0.0, AOT static Tailwind CSS, zero runtime JIT) OK")

            # 20. Round 17 (v1.0.1) Checks: Shortcut Map fixed height & in-place edit UI, concise AI cache hint, Full-Context AI Director
            r_idx2 = client.get("/")
            assert "快捷键地图" in r_idx2.text and "h-[780px]" in r_idx2.text, "Shortcuts map must have fixed h-[780px] and simplified title"
            assert "AI 现做配乐仅作当前项目缓存" in r_idx2.text, "Missing simplified AI music cache hint"
            assert "30天自动过期与容量上限自动清理，不写入空影主库" not in r_idx2.text, "Old verbose AI cache text should be removed"

            r_tools = client.get("/api/tools/list")
            assert r_tools.status_code == 200
            tool_names = {t["name"] for t in (r_tools.json().get("tools") or [])}
            assert len(tool_names) >= 18 and {"audio.search_library", "timeline.add_markers", "webcode.preview_generate", "subtitle.batch_replace"} <= tool_names, f"Missing director tools: {tool_names}"

            rich_ctx = {
                "project_name": "春联测试片",
                "duration": 45.0,
                "fps": 30.0,
                "current_time": 6.0,
                "subtitle_count": 2,
                "subtitles_summary": [{"id": "s1", "start": 1.0, "end": 3.0, "text": "大家好我是泡长"}],
                "clips_summary": [],
                "visuals_summary": [],
                "markers": [],
            }
            r_c1 = client.post("/api/ai/workbench-chat", json={"message": "总结一下整片的信息和状态", "context": rich_ctx})
            c1_reply = r_c1.json().get("reply", "")
            assert r_c1.status_code == 200 and r_c1.json().get("ok") is True and any(k in c1_reply for k in ("春联测试片", "45", "泡长")), r_c1.text

            r_c2 = client.post("/api/ai/workbench-chat", json={"message": "去音频库帮我推荐一首配乐", "context": rich_ctx})
            assert r_c2.status_code == 200 and r_c2.json().get("ok") is True, r_c2.text

            r_c3 = client.post("/api/ai/workbench-chat", json={"message": "生成一个科技感字幕条预览", "context": rich_ctx})
            assert r_c3.status_code == 200 and r_c3.json().get("ok") is True, r_c3.text
            wc_cards = [c for c in (r_c3.json().get("cards") or []) if c.get("type") == "webcode"]
            assert len(wc_cards) == 1 and wc_cards[0]["overlay"].get("compact_preview_html"), f"Expected VibeCode preview card: {r_c3.text}"

            r_c4 = client.post("/api/ai/workbench-chat", json={"message": "把泡长批量替换成泡影", "context": rich_ctx})
            assert r_c4.status_code == 200 and any(a.get("tool") == "subtitle.batch_replace" for a in (r_c4.json().get("actions") or [])), r_c4.text

            print("[16/16] Round 17 (v1.0.1) Checks (Shortcut Map fixed h-[780px], single-line cache tip, 24-tool Full-Context AI Director) OK")

            # 21. Round 18 (v1.0.2) Checks: ai_chats cache bucket + REST CRUD + AI workbench simplification & audio '生成' button
            r_cs = client.post("/api/ai/chats/save", json={
                "id": "smoke_chat_1",
                "messages": [
                    {"id": "m1", "role": "user", "text": "帮我总结一下整片结构"},
                    {"id": "m2", "role": "assistant", "text": "全长 45 秒，包含两句核心台词。"},
                ],
            })
            assert r_cs.status_code == 200 and r_cs.json()["item"]["title"] == "帮我总结一下整片结构", r_cs.text
            r_cl = client.get("/api/ai/chats")
            assert r_cl.status_code == 200 and any(x["id"] == "smoke_chat_1" for x in (r_cl.json().get("items") or [])), r_cl.text

            r_stats2 = client.get("/api/cache/stats")
            assert r_stats2.status_code == 200
            buckets2 = r_stats2.json().get("buckets") or {}
            assert "ai_chats" in buckets2 and buckets2["ai_chats"]["count"] >= 1, f"Missing ai_chats cache bucket: {buckets2}"

            r_cd = client.delete("/api/ai/chats/smoke_chat_1")
            assert r_cd.status_code == 200 and r_cd.json().get("deleted") is True, r_cd.text

            r_idx3 = client.get("/")
            assert "对话列表" in r_idx3.text and "startAiInputResize" in r_idx3.text, "Missing AI chat list or input resize handle"
            ai_sec = r_idx3.text.split("inspectorView === 'primary:ai'")[1].split("inspectorView === 'primary:subtitle'")[0]
            assert "已载入逐字稿" not in ai_sec and "clearAiWorkbenchChat" not in ai_sec and "pickScriptFile()" not in ai_sec, "Removed UI elements still present in AI Workbench"
            assert "miniAiLoading ? '生成中...' : '生成'" in r_idx3.text, "Audio AI generate button should say 生成"

            print("[17/17] Round 18 (v1.0.2) Checks (ai_chats cache bucket, chat list, input resize handle, simplified '生成' button) OK")

            # 22. Round 19 Checks: active project delete guard (409), exclusive cache cleanup + symlink removal, audio ingest-to-vault & scan-vault
            cfg_r19 = paoying_main.config.load_config()
            cache_dir_r19 = paoying_main.packaging.get_packaging_ai_cache_dir(cfg_r19)
            cache_dir_r19.mkdir(parents=True, exist_ok=True)
            excl_cache = cache_dir_r19 / "smoke_r19_exclusive_audio.wav"
            shared_cache = cache_dir_r19 / "smoke_r19_shared_audio.wav"
            shutil.copy2(str(audio_path), str(excl_cache))
            shutil.copy2(str(audio_path), str(shared_cache))

            links_dir_r19 = paoying_main.config.get_data_dir(cfg_r19) / "project_links" / "smoke_r19_hist"
            links_dir_r19.mkdir(parents=True, exist_ok=True)
            (links_dir_r19 / "dummy.txt").write_text("link", encoding="utf-8")

            r_p1 = client.put("/api/packaging/projects/smoke_r19_active", json={
                "project_name": "运行中工程",
                "clips": [{"clip_id": "c_sh", "mac_path": str(shared_cache)}],
            })
            assert r_p1.status_code == 200, r_p1.text
            r_p2 = client.put("/api/packaging/projects/smoke_r19_hist", json={
                "project_name": "待删历史工程",
                "clips": [
                    {"clip_id": "c_ex", "mac_path": str(excl_cache)},
                    {"clip_id": "c_sh2", "mac_path": str(shared_cache)},
                ],
            })
            assert r_p2.status_code == 200, r_p2.text

            # Must refuse deleting currently running project
            r_del_act = client.delete("/api/packaging/projects/smoke_r19_active?active_project_id=smoke_r19_active")
            assert r_del_act.status_code == 409, f"Expected 409 for active project delete, got {r_del_act.status_code}: {r_del_act.text}"

            # Deleting historical project must delete exclusive cache & project_links, keep shared cache
            r_del_hist = client.delete("/api/packaging/projects/smoke_r19_hist?active_project_id=smoke_r19_active")
            assert r_del_hist.status_code == 200 and r_del_hist.json().get("freed_cache_files", 0) >= 1, r_del_hist.text
            assert not excl_cache.exists(), "Exclusive cache file should be released on project delete"
            assert shared_cache.exists(), "Shared cache file must NOT be deleted while referenced by surviving project"
            assert not links_dir_r19.exists(), "Project symlink dir should be removed on project delete"

            # Cleanup active smoke project & shared cache
            r_del_fin = client.delete("/api/packaging/projects/smoke_r19_active?active_project_id=other_proj")
            assert r_del_fin.status_code == 200
            assert not shared_cache.exists(), "Shared cache file should be released once last referencing project is deleted"

            # Full audio ingest-to-vault test (with cleanup so user vault stays spotless)
            ingest_wav = tmp / "smoke_r19_ingest_test.wav"
            shutil.copy2(str(audio_path), str(ingest_wav))
            r_ing = client.post("/api/audio/ingest-to-vault", json={
                "title_cn": "冒烟测试入库短音",
                "mac_path": str(ingest_wav),
                "source_origin": "ai_generated",
                "audio_kind": "sfx",
            })
            assert r_ing.status_code == 200 and r_ing.json().get("ok") is True, r_ing.text
            ing_item = r_ing.json().get("item") or {}
            assert ing_item.get("id") and Path(r_ing.json().get("vault_path", "")).is_file(), f"Ingested file missing: {r_ing.text}"

            # Clean up test record & file from vault
            _, aconn_r19, cfg_clean = paoying_main._get_conns()
            paoying_main.audio_vault.delete_local_audio_item(aconn_r19, cfg_clean, int(ing_item["id"]))

            # Scan-vault endpoint smoke check
            r_scan = client.post("/api/audio/scan-vault?max_files=5")
            assert r_scan.status_code == 200 and r_scan.json().get("ok") is True, r_scan.text
            r_sstat = client.get("/api/audio/scan-status")
            assert r_sstat.status_code == 200 and r_sstat.json().get("ok") is True, r_sstat.text
            for _ in range(30):
                st = client.get("/api/audio/scan-status").json()
                if not st.get("running"):
                    break
                time.sleep(0.1)

            print("[18/18] Round 19 Checks (active project 409 guard, exclusive/shared cache cleanup, audio ingest-to-vault & scan-vault) OK")

            # 23. Round 20 Checks: Kongying asset binding UI replaces local vault path & scan UI
            r_idx4 = client.get("/")
            assert "全局音频母库路径" not in r_idx4.text and "立即扫描建库" not in r_idx4.text, "Removed local vault scan UI still present in Paoying settings"
            assert "绑定空影应用" in r_idx4.text and "一键下载空影安装包" in r_idx4.text and "前往 GitHub" in r_idx4.text, "Missing Kongying bind/download UI"
            r_set20 = client.get("/api/settings")
            assert r_set20.status_code == 200 and "app_path" in (r_set20.json().get("kongying") or {}), r_set20.text
            r_dl20 = client.get("/api/kongying/download-installer/status")
            assert r_dl20.status_code == 200 and r_dl20.json().get("ok") is True, r_dl20.text
            print("[19/19] Round 20 Checks (Kongying link/app bind/DMG status, removed local vault scan UI) OK")

            # 24. Round 21 Checks: Top-Layer popover Toast + strict manual Kongying endpoint priority + /api/health probe
            r_idx5 = client.get("/")
            assert 'popover="manual"' in r_idx5.text and "paoying-toast-popover" in r_idx5.text, "Toast must use Top-Layer popover"
            assert "clearKongyingManualEndpoint" in r_idx5.text and "loadKongyingManualEndpoint" in r_idx5.text and "手动加载" in r_idx5.text and "恢复自动" in r_idx5.text, "Missing manual-load / restore-auto buttons"

            st_bad = paoying_main.kongying_bridge.detect_kongying_extension({
                "kongying": {"auto_detect": True, "endpoint_url": "http://127.0.0.1:19999"}
            })
            assert st_bad["active"] is False and st_bad["mode"] == "http_error" and st_bad["manual_override"] is True, st_bad

            # Verify live LAN /api/health compatibility only when explicitly configured via env
            smoke_nas_url = os.environ.get("PAOYING_SMOKE_NAS_URL", "").strip()
            if smoke_nas_url:
                st_nas = paoying_main.kongying_bridge.detect_kongying_extension({
                    "kongying": {"auto_detect": True, "endpoint_url": smoke_nas_url}
                })
                if st_nas.get("active"):
                    assert st_nas["mode"] == "http" and st_nas["manual_override"] is True and st_nas.get("audio_count", 0) > 0, st_nas
                    print(f"    -> Live Kongying endpoint verified: site={st_nas['site_name']} videos={st_nas['video_count']} audios={st_nas['audio_count']}")
            print("[20/20] Round 21 Checks (Top-Layer Toast popover, strict manual endpoint priority, /api/health probe) OK")

            # 25. Round 23 Checks: strict text-input keyboard isolation & header rename focus decoupling
            js_src = (Path(__file__).resolve().parent.parent / "app" / "static" / "paoying.js").read_text(encoding="utf-8")
            assert "ev.isComposing" in js_src and 'activeWorkspacePane !== "inspector"' not in js_src, "Old space-stealing guard still present"
            assert "@focus=\"activeWorkspacePane = 'header'\"" in r_idx5.text and "@keydown.stop" in r_idx5.text, "Header rename input missing focus/keydown isolation"
            assert '@click="!videoPath && pickVideoFile()"' in r_idx5.text and '@click="!scriptText && pickScriptFile()"' in r_idx5.text, "Unmounted asset cards should be clickable to mount"
            print("[21/21] Round 23-24 Checks (IME/text-input isolation, header rename guard, clickable unmounted cards) OK")

            # 26. Round 25 Checks: Multi-word domain terms, Anchor-Bridge alignment, phonetic sweep & /api/subtitles/proofread-script
            real_script = (
                "【HyperFrames 全自动剪辑】\n"
                "听说这个就是让很多剪辑师丢了饭碗的 vibe coding，全是 AI 自己在操作。我们今天来好好研究一下。\n"
                "同学们大家好我是炮长，但是一接触这个 vibe coding，真是感觉帮我省了一大半事。"
            )
            r_terms = paoying_main.subtitle_engine.extract_domain_terms(real_script)
            assert "vibe coding" in r_terms, f"Expected multi-word 'vibe coding' in {r_terms}"
            assert "HyperFrames" in r_terms, f"Expected 'HyperFrames' in {r_terms}"

            misheard_words = [
                {"word": "听说", "start": 0.1, "end": 0.5},
                {"word": "这个就是", "start": 0.5, "end": 1.1},
                {"word": "让很多剪辑师", "start": 1.1, "end": 2.0},
                {"word": "丢了饭碗的", "start": 2.0, "end": 2.5},
                {"word": "webcoding,", "start": 2.5, "end": 3.1},
                {"word": "全是", "start": 3.2, "end": 3.5},
                {"word": "AI", "start": 3.5, "end": 3.8},
                {"word": "自己在操作。", "start": 3.8, "end": 4.7},
            ]
            aligned_w, corr_w = paoying_main.subtitle_engine._map_script_terminology_onto_words(misheard_words, real_script)
            aligned_txt = ""
            for w in aligned_w:
                aligned_txt = paoying_main.subtitle_engine._join_sub_tokens(
                    aligned_txt,
                    paoying_main.subtitle_engine.strip_cn_punct(w["word"]),
                )
            assert "vibe coding" in aligned_txt, f"Anchor-Bridge alignment failed: {aligned_txt} corr={corr_w}"
            assert "," not in aligned_txt, f"Trailing English comma leaked: {aligned_txt}"

            r_pr = client.post("/api/subtitles/proofread-script", json={
                "cues": [
                    {"id": "p1", "start": 2.5, "end": 3.1, "text": "webcoding,"},
                    {"id": "p2", "start": 5.0, "end": 7.0, "text": "其实用webcoding写动画很省事"},
                ],
                "script_text": real_script,
                "use_ai": False,
            })
            assert r_pr.status_code == 200 and r_pr.json().get("changed_count") == 2, r_pr.text
            pr_cues = r_pr.json()["cues"]
            assert pr_cues[0]["text"] == "vibe coding", f"Unexpected cue 0: {pr_cues[0]}"
            assert "vibe coding" in pr_cues[1]["text"], f"Off-script phonetic sweep failed: {pr_cues[1]}"
            print("[22/22] Round 25 Checks (multi-word terms, Anchor-Bridge, phonetic 'webcoding,'->'vibe coding', proofread-script API) OK")

            # 27. Round 26 Checks: AI model escalation guard, BPE/segmentation overhaul (all 11 screenshot bugs),
            #     native SRT FCPXML round-trip + sibling archive + ASS transform/style parity + render toggle UI
            ma = paoying_main.models_api
            assert ma.is_lightweight_model("gemini-3.5-flash-lite") is True
            assert ma.is_lightweight_model("gemini-3.8-flash") is False, "'mini' must not falsely match inside 'gemini'!"
            assert ma.is_lightweight_model("gemini-3.5-flash") is False
            assert ma.is_lightweight_model("gpt-4o-mini") is True
            assert ma.is_lightweight_model("gpt-4o") is False

            se = paoying_main.subtitle_engine
            r26_script = (
                "比较常用的框架有两种，一是 HyperFrames，另一种是 Remotion。\n"
                "也可以叫做基于 Web 技术栈的视频渲染引擎。你也可以把它理解为把 PPT 动画录成视频。\n"
                "但是 HyperFrames 更加擅长前端动画，技术审美更有现代感。\n"
                "区别在于 Remotion 要求用 React / TypeScript 组件来写，而 HyperFrames 则直接用原生 HTML、CSS 和常见前端动画库（比如 GSAP、Three.js 等）来写。\n"
                "总之对于日常创作而言，我觉得用 HyperFrames 就够了。因此这期视频，也就只以 HyperFrames 框架来演示。\n"
                "定下框架后，比如谷歌的 Antigravity、OpenAI 的 Codex、Anthropic 的 Claude Code 等。\n"
                "我们可以直接从官网或者 GitHub 下载 HyperFrames Studio 安装包。"
            )
            r26_cues = [
                {"id": "c22", "start": 39.70, "end": 42.73, "text": "也可以叫做基于Web技术栈的视频渲染"},
                {"id": "c23", "start": 42.73, "end": 43.13, "text": "引擎"},
                {"id": "c27", "start": 48.20, "end": 50.73, "text": "你也可以把它理解为把PPT动画录成视"},
                {"id": "c28", "start": 50.73, "end": 51.03, "text": "频"},
                {"id": "c30", "start": 53.00, "end": 54.03, "text": "一是HyperFrames,"},
                {"id": "c40", "start": 68.23, "end": 70.37, "text": "但是HyperFrames更加擅长前"},
                {"id": "c41", "start": 70.37, "end": 72.57, "text": "端动画 技术审美更有现代感"},
                {"id": "c62", "start": 104.13, "end": 104.97, "text": "HTMLCSS"},
                {"id": "c63", "start": 105.23, "end": 106.93, "text": "用HFMS和常见前端动画库"},
                {"id": "c64", "start": 107.13, "end": 108.57, "text": "比如GSAPThree."},
                {"id": "c65", "start": 108.57, "end": 109.80, "text": "js等来写"},
                {"id": "c70", "start": 117.57, "end": 119.33, "text": "我觉得用HFms就够了"},
                {"id": "c71", "start": 119.33, "end": 122.63, "text": "因此这期视频也就只以HFms框架来演"},
                {"id": "c72", "start": 123.03, "end": 123.90, "text": "示 定下框架后"},
                {"id": "c77", "start": 132.40, "end": 134.03, "text": "OpenAICodexAnth"},
                {"id": "c78", "start": 134.03, "end": 135.77, "text": "ropicClaudeCode等等"},
                {"id": "c94", "start": 164.73, "end": 166.00, "text": "载HyperFrameStudio安"},
                {"id": "c95", "start": 166.00, "end": 166.43, "text": "装包"},
            ]
            r26_res = se.proofread_cues_with_script(
                paoying_main.config.load_config(), r26_cues, r26_script, use_ai=False, resegment=True, fps=30.0
            )
            r26_lines = [c["text"] for c in r26_res["cues"]]
            joined_r26 = "\n".join(r26_lines)
            assert "," not in joined_r26 and "，" not in joined_r26, f"Comma leaked: {r26_lines}"
            assert not any(ln.endswith(".") for ln in r26_lines), f"Trailing dot leaked: {r26_lines}"
            assert "HFMS" not in joined_r26 and "HFms" not in joined_r26, f"HFms not restored: {r26_lines}"
            assert "HTML CSS" in joined_r26, f"Expected 'HTML CSS': {r26_lines}"
            assert "GSAP Three.js" in joined_r26, f"Expected 'GSAP Three.js': {r26_lines}"
            assert "OpenAI Codex" in joined_r26 and "Anthropic Claude Code" in joined_r26, f"Expected spaced OpenAI/Anthropic terms: {r26_lines}"
            assert "Anth" not in joined_r26 or "Anthropic" in joined_r26, f"Split Anthropic: {r26_lines}"
            assert "HyperFrames Studio安装包" in joined_r26, f"Expected intact HyperFrames Studio安装包: {r26_lines}"
            assert not any(se.visual_cjk_len(ln) <= 2.1 for ln in r26_lines), f"Orphan cue left: {r26_lines}"

            # Multi-lane FCPXML native SRT archive (zero PNG sequences for subtitles, .fcpxml archived alongside .srt)
            fcp_r26_dir = tmp / "FCP_R26"
            fcp_r26_dir.mkdir(parents=True, exist_ok=True)
            r_fcp26 = client.post("/api/packaging/export-fcpxml", json={
                "project_name": "二十六轮回批",
                "fps": 30.0,
                "duration": 5.0,
                "fcp_archive_base_dir": str(fcp_r26_dir),
                "clips": clips_payload,
                "subtitles": [
                    {"id": "zh1", "lane": 0, "start": 0.2, "end": 1.8, "text": "中文主轨"},
                    {"id": "en1", "lane": 1, "start": 0.2, "end": 1.8, "text": "English track", "mode": "translated:en"},
                ],
                "track_names": {"sub:0": "简体中文", "sub:1": "English"},
                "include_subtitles": True,
            })
            assert r_fcp26.status_code == 200, r_fcp26.text
            d26 = r_fcp26.json()
            assert d26.get("overlay_count") == 0, "Subtitles must NOT be rendered as PNG overlay sequences"
            assert d26.get("subtitle_lane_count") == 2 and len(d26.get("srt_archive_paths") or []) == 2, d26
            assert d26.get("fcpxml_archive_path") and Path(d26["fcpxml_archive_path"]).is_file(), d26
            assert Path(d26["fcpxml_archive_path"]).parent == Path(d26["archive_dir"]), d26
            assert "captionFormat=SRT.zh-Hans" in d26["fcpxml"] and "captionFormat=SRT.en" in d26["fcpxml"], d26["fcpxml"][:400]
            assert "renderIncludeSubtitles = false" in client.get("/").text and "不渲染字幕（纯净画面）" in client.get("/").text

            # ASS style parity (textScale, textX, textY, textRotation)
            ass_out = paoying_main.render_engine.build_ass_subtitles(
                [{"start": 0.1, "end": 1.5, "text": "样式测试"}],
                {"fontSize": 50, "textScale": 120, "textX": 100, "textY": -40, "textRotation": 5, "fontWeight": 700, "italic": True},
                1920,
                1080,
            )
            assert "\\pos(" in ass_out and "\\frz-5.0" in ass_out and ",60," in ass_out, ass_out

            print("[23/23] Round 26 Checks (AI escalation guard, 11-screenshot BPE/segmentation overhaul, native SRT FCPXML archive, ASS parity & render toggle) OK")

            # 28. Round 27 Checks: Pure no-script fast AI semantic proofreading (thinkingBudget=256),
            #     unified subtitle inspector UI (standalone proofread button removed, cancel + AI 语义精校 added),
            #     and crash-safe orphan fragment reaper preserving reusable waveform caches.
            html_r27 = client.get("/").text
            assert "proofreadExistingSubtitles" not in html_r27, "Standalone 逐字稿精校 button should be removed"
            assert "cancelSubtitleJob" in html_r27 and "AI 语义精校" in html_r27, "Missing cancelSubtitleJob or AI 语义精校 label"

            t_r27 = time.time()
            r_ns = client.post("/api/subtitles/proofread-script", json={
                "cues": [
                    {"id": "ns1", "start": 0.1, "end": 1.0, "text": "相当于把网"},
                    {"id": "ns2", "start": 1.0, "end": 2.2, "text": "页上那些UI动画"},
                    {"id": "ns3", "start": 2.3, "end": 3.5, "text": "这是用ai生成的字幕,"},
                ],
                "script_text": "",
                "use_ai": True,
                "resegment": False,
            })
            dt_r27 = time.time() - t_r27
            assert r_ns.status_code == 200 and r_ns.json().get("ok") is True, r_ns.text
            ns_data = r_ns.json()
            ns_texts = [c["text"] for c in ns_data["cues"]]
            assert dt_r27 < 12.0, f"No-script AI proofreading too slow: {dt_r27:.2f}s"
            assert ns_data.get("used_ai") is True, f"Expected live AI semantic proofreading: {ns_data}"
            assert not any("," in t or "，" in t for t in ns_texts), f"Comma leaked: {ns_texts}"
            assert any("AI" in t for t in ns_texts), f"Expected AI uppercase normalization: {ns_texts}"
            assert any("网页" in t for t in ns_texts), f"Expected broken 网|页 repaired: {ns_texts}"

            # Crash-safe orphan fragment reaper test
            cfg_r27 = paoying_main.config.load_config()
            cdirs_r27 = paoying_main.config.get_cache_dirs(cfg_r27)
            valid_wave = cdirs_r27["scratch"] / "deadbeefdeadbeef_16k.wav"
            valid_p100 = cdirs_r27["scratch"] / "deadbeefdeadbeef_16k.p100.b64"
            valid_wave.write_bytes(b"RIFF" + b"\x00" * 1600)
            valid_p100.write_text("AAAA", encoding="ascii")

            fake_chunk = cdirs_r27["scratch"] / "deadbeefdeadbeef_16k_c0.wav"
            fake_fix = cdirs_r27["scratch"] / "deadbeefdeadbeef_16k_fix2.wav"
            fake_ass = cdirs_r27["scratch"] / "render_crash99.ass"
            fake_ov_dir = cdirs_r27["scratch"] / "render_crash99_ov_0"
            fake_ov_dir.mkdir(parents=True, exist_ok=True)
            (fake_ov_dir / "frame_0001.png").write_bytes(b"png")
            fake_part_mp4 = cdirs_r27["renders"] / "crash_out.paoying_tmp.mp4"
            fake_zero_mp4 = cdirs_r27["renders"] / "zero_crash.mp4"
            fake_proj_tmp = cdirs_r27["root"] / "packaging_projects" / ".proj_x.abc.tmp"
            fake_proj_tmp.parent.mkdir(parents=True, exist_ok=True)
            fake_tracked = cdirs_r27["tmp"] / "tracked_inflight_artifact.bin"
            for fp in (fake_chunk, fake_fix, fake_ass, fake_part_mp4, fake_proj_tmp, fake_tracked):
                fp.write_bytes(b"tmpdata")
            fake_zero_mp4.write_bytes(b"")

            paoying_main.packaging.register_inflight_artifact(cfg_r27, "crash_job_99", fake_tracked)
            reap_res = paoying_main.packaging.cleanup_orphaned_job_artifacts(cfg_r27)
            assert reap_res["removed_files"] >= 7, f"Expected >=7 reaped orphans: {reap_res}"
            for fp in (fake_chunk, fake_fix, fake_ass, fake_ov_dir, fake_part_mp4, fake_zero_mp4, fake_proj_tmp, fake_tracked):
                assert not fp.exists(), f"Orphan artifact was not reaped: {fp}"
            assert valid_wave.exists() and valid_p100.exists(), "Valid reusable waveform cache MUST be preserved!"
            valid_wave.unlink(missing_ok=True)
            valid_p100.unlink(missing_ok=True)

            print(f"[24/24] Round 27 Checks (no-script AI proofread in {dt_r27:.2f}s, unified UI, crash-safe orphan reaper) OK")

            # 29. Round 28 Checks: Pull available AI model list (/api/settings/ai-models) &
            #     default-ON adaptive cost-performance model mode (ai.adaptive_model).
            html_r28 = client.get("/").text
            assert "自适应性价比模型" in html_r28 and "拉取模型列表" in html_r28, "Missing Round 28 AI settings UI"
            assert "fetchAiModels" in html_r28 and "onSelectPulledAiModel" in html_r28, "Missing Round 28 AI model handlers"

            r_set28 = client.get("/api/settings")
            assert r_set28.status_code == 200, r_set28.text
            d_set28 = r_set28.json()
            assert "adaptive_model" in (d_set28.get("ai") or {}), f"Missing adaptive_model in /api/settings: {d_set28.get('ai')}"
            orig_adaptive = bool(d_set28["ai"].get("adaptive_model", True))

            # Toggle persistence False -> True
            r_put_off = client.put("/api/settings", json={"ai": {"adaptive_model": False}})
            assert r_put_off.status_code == 200 and r_put_off.json()["ai"]["adaptive_model"] is False, r_put_off.text
            r_put_on = client.put("/api/settings", json={"ai": {"adaptive_model": orig_adaptive}})
            assert r_put_on.status_code == 200 and r_put_on.json()["ai"]["adaptive_model"] is orig_adaptive, r_put_on.text

            # Live /api/settings/ai-models check (uses saved API key when api_key left blank)
            r_models28 = client.post("/api/settings/ai-models", json={"ai": {"mode": d_set28["ai"]["mode"]}})
            assert r_models28.status_code == 200, r_models28.text
            dm28 = r_models28.json()
            assert dm28.get("ok") is True and len(dm28.get("models") or []) > 0, f"Expected live models list: {dm28}"
            first_m = dm28["models"][0]
            assert first_m.get("id") and "hint" in first_m and "tier" in first_m, f"Model item missing metadata: {first_m}"

            # Adaptive routing vs strict manual pin unit checks
            import json as _json
            cfg_base28 = paoying_main.config.load_config()
            if (cfg_base28.get("ai") or {}).get("mode", "gemini") == "gemini" and ((cfg_base28.get("ai") or {}).get("gemini") or {}).get("api_key"):
                cfg_pin = _json.loads(_json.dumps(cfg_base28))
                cfg_pin["ai"]["adaptive_model"] = False
                cfg_pin["ai"]["gemini"]["model"] = "gemini-3.5-flash-lite"
                c_pin, esc_pin = paoying_main.models_api.get_capable_subtitle_ai_client(cfg_pin)
                assert c_pin.model == "gemini-3.5-flash-lite" and esc_pin == "", f"Manual pin violated: {c_pin.model}, esc={esc_pin}"

                cfg_auto = _json.loads(_json.dumps(cfg_base28))
                cfg_auto["ai"]["adaptive_model"] = True
                cfg_auto["ai"]["gemini"]["model"] = "gemini-3.5-flash-lite"
                c_auto, esc_auto = paoying_main.models_api.get_capable_subtitle_ai_client(cfg_auto)
                assert not paoying_main.models_api.is_lightweight_model(c_auto.model), f"Adaptive mode should escalate from lite: {c_auto.model}"
                assert esc_auto == "gemini-3.5-flash-lite", f"Unexpected esc_auto={esc_auto}"

            print(f"[25/25] Round 28 Checks (AI model list: {len(dm28['models'])} models, adaptive_model toggle & strict manual pin) OK")

            # 30. Round 29 Checks: Auto-prune empty subtitle tracks (subtitles only),
            #     center playhead on inspector subtitle click, persistent per-lane monitor subtitle slots,
            #     half-open [start, end) exact boundary switch & smooth playback clock anchor.
            html_r29 = client.get("/").text
            for tok in ("data-stage-sub-lane", "data-stage-sub-text", "activeSubtitleForLane", "stageSubWrapperStyle"):
                assert tok in html_r29, f"Missing Round 29 monitor subtitle slot token: {tok}"
            assert "stage_sub_lane_" in html_r29 and "stage_sub_' + cue.id" not in html_r29, "Monitor subtitles must use persistent per-lane slots"

            js_r29 = (Path(__file__).resolve().parent.parent / "app" / "static" / "paoying.js").read_text(encoding="utf-8")
            for tok in (
                "_pruneEmptySubtitleLanes",
                "_syncLiveSubtitleDom",
                "_findActiveSubInLane",
                "_resetPlaybackClockAnchor",
                "_ensureVideoFrameCallback",
                "_scrollPlayheadIntoCenter(sub.start, true)",
            ):
                assert tok in js_r29, f"Missing Round 29 JS function/call: {tok}"

            node_bin = "/usr/local/bin/node" if Path("/usr/local/bin/node").is_file() else "node"
            node_test = r"""
const fs = require('fs');
const window = {};
const src = fs.readFileSync('app/static/paoying.js', 'utf8');
function extractMethod(name) {
  const start = src.indexOf('      ' + name + '(');
  if (start < 0) throw new Error('Method not found: ' + name);
  const open = src.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('Unclosed method: ' + name);
}
const _live = { lastStageSubIdByLane: {}, lastStageSubRichByLane: {}, subCursorByLane: {} };
const ctx = eval('({\n' + [
  'trackLaneIndices',
  '_pruneEmptySubtitleLanes',
  '_hasImmediateSubSuccessor',
  '_findActiveSubIdxInLane',
  '_findActiveSubInLane',
].map(extractMethod).join(',\n') + '\n})');

// 1. Test auto-prune empty extra subtitle lanes without touching audio/overlay tracks
ctx.extraTrackLanes = { overlay: 2, subtitle: 3, bgm: 2, sfx: 2 };
ctx.webcodeClips = []; ctx.titleClips = []; ctx.stickerClips = []; ctx.clips = [];
ctx.subtitles = [
  { id: 's1', lane: 0, start: 0, end: 1, text: 'a' },
  { id: 's2', lane: 2, start: 0, end: 1, text: 'b' },
];
ctx.subtitleTrackStyles = { 0: { fontSize: 52 }, 1: { fontSize: 40 }, 2: { fontSize: 36 } };
ctx.customTrackNames = { 'subtitle:0': '主中文', 'subtitle:1': '空轨', 'subtitle:2': '英文', 'bgm:1': '氛围乐' };
const pruned = ctx._pruneEmptySubtitleLanes();
if (!pruned) throw new Error('Expected empty subtitle lane 1 to be pruned');
if (ctx.extraTrackLanes.subtitle !== 2) throw new Error('Expected subtitle lane count 2, got ' + ctx.extraTrackLanes.subtitle);
if (ctx.extraTrackLanes.bgm !== 2 || ctx.extraTrackLanes.sfx !== 2 || ctx.extraTrackLanes.overlay !== 2) {
  throw new Error('Non-subtitle tracks must NOT be touched: ' + JSON.stringify(ctx.extraTrackLanes));
}
if (ctx.subtitles[1].lane !== 1) throw new Error('Expected lane 2 cue compacted to lane 1');
if (ctx.subtitleTrackStyles[1].fontSize !== 36) throw new Error('Expected style for old lane 2 remapped to 1');
if (ctx.customTrackNames['subtitle:1'] !== '英文' || ctx.customTrackNames['bgm:1'] !== '氛围乐') {
  throw new Error('Unexpected track names: ' + JSON.stringify(ctx.customTrackNames));
}

// 1b. Test emptying all cues still keeps primary subtitle lane 1
ctx.subtitles = [];
ctx._pruneEmptySubtitleLanes();
if (ctx.extraTrackLanes.subtitle !== 1) throw new Error('Primary subtitle lane 1 must always be kept');

// 2. Test half-open [start, end) exact boundary switch (#34 59.6->62.1 vs #35 62.1->63.8)
_live.subCursorByLane = {};
ctx.subtitles = [
  { id: 'c34', lane: 0, start: 59.6, end: 62.1, text: '因为都是智能体自己在写代码出片' },
  { id: 'c35', lane: 0, start: 62.1, end: 63.8, text: '反正都不需要自己动手的' },
];
const at6209 = ctx._findActiveSubInLane(62.09, 0);
const at6210 = ctx._findActiveSubInLane(62.1, 0);
const at6380 = ctx._findActiveSubInLane(63.8, 0);
if (!at6209 || at6209.id !== 'c34') throw new Error('Expected c34 at 62.09');
if (!at6210 || at6210.id !== 'c35') throw new Error('Expected c35 at exact boundary 62.10, got ' + (at6210 && at6210.id));
if (!at6380 || at6380.id !== 'c35') throw new Error('Expected c35 held at final trailing end 63.80');
console.log('NODE_R29_OK');
"""
            nr = subprocess.run([node_bin, "-e", node_test], cwd=str(Path(__file__).resolve().parent.parent), capture_output=True, text=True)
            assert nr.returncode == 0 and "NODE_R29_OK" in nr.stdout, f"Node R29 test failed:\n{nr.stdout}\n{nr.stderr}"

            print("[26/26] Round 29 Checks (auto-prune empty subtitle lanes, center playhead, persistent slots & half-open [start,end) sync) OK")

            # 31. Round 30 Checks: Timeline focus isolation (never steal focus into inspector input on clip click),
            #     reactive proxy preservation in activeSubtitleForLane, and +65ms continuous-playback lead compensation.
            js_r30 = (Path(__file__).resolve().parent.parent / "app" / "static" / "paoying.js").read_text(encoding="utf-8")
            css_r30 = (Path(__file__).resolve().parent.parent / "app" / "static" / "styles.css").read_text(encoding="utf-8")
            assert "scrollToSubtitleCard(st.item.id, false)" in js_r30, "Timeline clip click must NOT focus inspector input"
            assert "scrollToSubtitleCard(st.item.id, true)" not in js_r30, "Old focus-stealing scrollToSubtitleCard call still present"
            assert 'this.activateWorkspacePane("timeline", ev);' in js_r30, "onSubtitleClipMouseDown must activate timeline pane and blur inputs"
            assert "[data-stage-sub-lane]" in css_r30 and "will-change: contents" in css_r30, "Subtitle slot must be promoted to dedicated GPU layer"

            node_test_30 = r"""
const fs = require('fs');
const src = fs.readFileSync('app/static/paoying.js', 'utf8');
function extractMethod(name) {
  const start = src.indexOf('      ' + name + '(');
  if (start < 0) throw new Error('Method not found: ' + name);
  const open = src.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('Unclosed method: ' + name);
}
const rawCues = [
  { id: 'c1', lane: 0, start: 10.0, end: 11.0, text: '第一句' },
  { id: 'c2', lane: 0, start: 11.0, end: 12.0, text: '第二句' },
];
const proxiedCues = rawCues.map((c) => new Proxy(c, { get(t, k) { return k === '__isProxy' ? true : t[k]; } }));
const window = { Alpine: { raw: (x) => (x === proxiedCues ? rawCues : x) } };
const _live = { lastStageSubIdByLane: {}, lastStageSubRichByLane: {}, stageSubDomCache: {}, subCursorByLane: {} };
const textNode = { textContent: '' };
const boxNode = { classList: { toggle() {} } };
const slotNode = { style: { display: '' }, isConnected: true, querySelector: (sel) => sel.includes('text') ? textNode : boxNode };
const stage = { querySelector: () => slotNode };
const ctx = eval('({\n' + [
  '_hasImmediateSubSuccessor',
  '_findActiveSubIdxInLane',
  '_findActiveSubInLane',
  '_syncLiveSubtitleDom',
].map(extractMethod).join(',\n') + '\n})');
ctx.subtitles = proxiedCues;
ctx.trackLaneIndices = () => [0];
ctx.effectiveCueStyle = () => ({});
ctx._cueNeedsRichAlpineSync = () => false;
ctx.$refs = { monitorStage: stage };
ctx.playbackSpeed = 1;
ctx.selectedSubId = '';

// Reactive proxy must be returned by default (preferRaw=false), raw object when preferRaw=true
const pHit = ctx._findActiveSubInLane(10.5, 0);
const rHit = ctx._findActiveSubInLane(10.5, 0, true);
if (!pHit || !pHit.__isProxy) throw new Error('Expected reactive proxy when preferRaw=false');
if (!rHit || rHit.__isProxy) throw new Error('Expected raw object when preferRaw=true');

// Exact 0ms single source of truth parity with Alpine activeSubtitleForLane (no split-brain +65ms lead)
ctx._syncLiveSubtitleDom(10.95, false);
if (textNode.textContent !== '第一句') throw new Error('Paused frame must be exact (0ms), got: ' + textNode.textContent);
ctx._syncLiveSubtitleDom(10.95, true);
if (textNode.textContent !== '第一句') throw new Error('Live playback must NOT apply split-brain +65ms lead, got: ' + textNode.textContent);
ctx._syncLiveSubtitleDom(11.00, true);
if (textNode.textContent !== '第二句') throw new Error('Exact boundary 11.00 must show 第二句, got: ' + textNode.textContent);
// Stale-DOM self-heal: if Alpine reverted textNode while cached cueId is still 'c2', next call must heal it
textNode.textContent = '第一句';
ctx._syncLiveSubtitleDom(11.02, true);
if (textNode.textContent !== '第二句') throw new Error('Stale DOM must self-heal to 第二句, got: ' + textNode.textContent);
console.log('NODE_R30_OK');
"""
            nr30 = subprocess.run([node_bin, "-e", node_test_30], cwd=str(Path(__file__).resolve().parent.parent), capture_output=True, text=True)
            assert nr30.returncode == 0 and "NODE_R30_OK" in nr30.stdout, f"Node R30 test failed:\n{nr30.stdout}\n{nr30.stderr}"

            print("[27/27] Round 30/34 Checks (timeline focus isolation, reactive proxy fix, 0ms parity & stale-DOM self-heal) OK")

            # 32. Round 31 Checks: Hybrid verbatim/ad-lib subtitle engine, 0ms default cont_shift,
            #     no double-calibration in start_transcribe_job, per-batch coverage gate & anti-hallucination guard.
            import inspect
            sig_cal = inspect.signature(paoying_main.subtitle_engine.calibrate_cues_to_waveform)
            assert float(sig_cal.parameters["cont_shift"].default) == 0.0, f"cont_shift must default to 0.0, got {sig_cal.parameters['cont_shift'].default}"
            src_se = (Path(__file__).resolve().parent.parent / "app" / "subtitle_engine.py").read_text(encoding="utf-8")
            assert "calibrate=False" in src_se and "sys_prompt_adlib_terms" in src_se and "transcribe_tail_from_sec" in src_se, "Missing Round 31 hybrid engine upgrades"

            outline_doc = (
                "【HyperFrames 工作流】\n"
                "我们来看代码剪辑框架，包含 HyperFrames 和 Remotion，支持 vibe coding 驱动渲染动画。\n"
                "【项目管理】\n"
                "这里可以设置 Storage 存储目录与缓存清理。\n"
                "【古法剪辑流】\n"
                "先在 Final Cut Pro 完成 A-Roll 粗剪，然后把参考配音和素材归档到文件夹，配合 Skill 与 MCP 协议自动化执行。"
            )
            # Ad-libbed commentary batch: 0 overlapping script paragraphs -> MUST return empty window!
            adlib_cues = [
                {"text": "我们现在点开右上角这个白色按钮"},
                {"text": "随便拖动一下这个滑块看看预览效果"},
                {"text": "如果觉得太慢了就可以调高一点倍速"},
                {"text": "大概拉到这个位置就差不多合适了"},
                {"text": "大家自己录屏的时候多试几次就会了"},
            ]
            win_adlib, cov_adlib, hits_adlib = paoying_main.subtitle_engine._find_matching_script_window(adlib_cues, outline_doc)
            assert win_adlib == "", f"Ad-lib batch MUST NOT receive outline text! got cov={cov_adlib} hits={hits_adlib} win={win_adlib[:60]}"

            # Verbatim batch: high overlap with outline_doc -> MUST return matched window!
            verb_cues = [
                {"text": "先在Final Cut Pro完成ARoll粗剪"},
                {"text": "然后把参考配音和素材归档到文件夹"},
                {"text": "配合Skill与MCP协议自动化执行"},
            ]
            win_verb, cov_verb, hits_verb = paoying_main.subtitle_engine._find_matching_script_window(verb_cues, outline_doc)
            assert win_verb and hits_verb >= 6 and cov_verb >= 0.18, f"Verbatim batch should match window: cov={cov_verb} hits={hits_verb}"

            # Long ad-libbed ASR words against sparse outline doc MUST NOT overwrite spoken lines!
            adlib_words = [
                {"word": ch, "start": 0.1 * i, "end": 0.1 * i + 0.09}
                for i, ch in enumerate("现在我们把鼠标移到左下角点击设置面板看看这个白色按钮怎么调节")
            ]
            mapped_adlib, corrs_adlib = paoying_main.subtitle_engine._map_script_terminology_onto_words(adlib_words, outline_doc)
            joined_adlib = "".join(w["word"] for w in mapped_adlib)
            assert "左下角点击设置面板" in joined_adlib and "白色按钮" in joined_adlib, f"Ad-lib words overwritten by script! {joined_adlib} corrs={corrs_adlib}"

            print(f"[28/28] Round 31 Checks (hybrid verbatim/ad-lib gate, cont_shift=0.0, ad-lib win='', verbatim hits={hits_verb}) OK")

            # 33. Round 32 Checks: Center click-to-jump timecode, trivial toasts removed, instant VU drop,
            #     voice-track markers, speech-coverage gap guard & export-triggered auto-learning review loop.
            html_r32 = client.get("/").text
            js_r32 = (Path(__file__).resolve().parent.parent / "app" / "static" / "paoying.js").read_text(encoding="utf-8")
            assert "tcToolbarText" in html_r32 and "startTimecodeJump" in html_r32 and "commitTimecodeJump" in html_r32, "Missing center click-to-jump timecode UI"
            assert "tcRulerText" not in html_r32, "Redundant ruler-header TC should be removed"
            assert "pkg-marker-line-voice" in html_r32 and 'class="pkg-marker-line"' not in html_r32, "M markers must live on voice track"
            assert "已撤销上一步操作" not in js_r32 and "按 ⌘Z 可撤销" not in js_r32, "Trivial delete/undo toasts should be removed"
            assert "_live.smoothL = -60;" in js_r32 and "parseTimecodeToSec" in js_r32, "Missing instant VU drop or timecode parser"

            # Synthetic dropped 5s vocal gap detection
            syn_rms = [50.0] * 500
            for k in range(100, 350):  # 2.0s .. 7.0s loud speech
                syn_rms[k] = 900.0
            syn_words = [{"word": "前", "start": 0.2, "end": 0.6}, {"word": "后", "start": 8.0, "end": 8.4}]
            gaps_r32 = paoying_main.subtitle_engine._find_uncovered_vocal_gaps(syn_rms, syn_words, 0.0, 10.0, min_gap_sec=1.8)
            assert len(gaps_r32) == 1 and gaps_r32[0][0] <= 2.2 and gaps_r32[0][1] >= 6.8, f"Expected ~2..7s vocal gap, got {gaps_r32}"

            # Baseline + learned rules API check (isolated temp video path, restore real rules file)
            cfg_r32 = paoying_main.config.load_config()
            rules_fp = paoying_main.subtitle_engine._learned_rules_path(cfg_r32)
            orig_rules_bytes = rules_fp.read_bytes() if rules_fp.is_file() else None
            fake_vp = "/tmp/smoke_r32_isolated_video.mp4"
            try:
                base_cues_r32 = [
                    {"id": f"r32_{i}", "lane": 0, "start": float(i), "end": float(i) + 0.7, "text": f"测试句{i}"}
                    for i in range(6)
                ]
                edit_cues_r32 = [
                    {"id": f"r32_{i}", "lane": 0, "start": float(i), "end": float(i) + 0.85, "text": f"测试句{i}"}
                    for i in range(6)
                ]
                bp_r32 = paoying_main.subtitle_engine.save_subtitle_baseline(cfg_r32, fake_vp, base_cues_r32)
                assert bp_r32 is not None and bp_r32.is_file(), "Baseline snapshot failed"
                rev_r32 = paoying_main.subtitle_engine.review_subtitle_corrections(cfg_r32, fake_vp, edit_cues_r32, async_mode=False)
                assert rev_r32 and rev_r32.get("reviewed") is True, rev_r32
                r_lr = client.get("/api/subtitles/learned-rules")
                assert r_lr.status_code == 200 and r_lr.json().get("ok") is True, r_lr.text
                bp_r32.unlink(missing_ok=True)
            finally:
                if orig_rules_bytes is not None:
                    rules_fp.write_bytes(orig_rules_bytes)
                elif rules_fp.is_file():
                    rules_fp.unlink(missing_ok=True)

            print("[29/29] Round 32 Checks (center TC jump, instant VU drop, voice markers, gap guard & auto-learning review) OK")

            # 34. Round 33 Checks: Anti-overwrite, CJK-adjacent tech casing, no CJK-space-CJK, Final Cut preservation,
            #     single-idx neighbor-stealing/shift rejection & no free-form prompt_hints meta-hallucination
            se33 = paoying_main.subtitle_engine
            assert se33.strip_cn_punct("被Ai接管") == "被AI接管"
            assert se33.strip_cn_punct("给ai收集") == "给AI收集"
            assert se33.strip_cn_punct("一坨Rec709") == "一坨Rec.709"
            assert se33.strip_cn_punct("诶 做得非常好") == "诶做得非常好"
            assert se33.strip_cn_punct("我手搓了一个 开源给大家") == "我手搓了一个开源给大家"
            assert se33.strip_cn_punct("回到Final Cut里") == "回到Final Cut里"
            assert se33.strip_cn_punct("回到Final Cut Pro里") == "回到Final Cut Pro里"
            assert se33.strip_cn_punct("OpenAI Codex") == "OpenAI Codex"

            # Multi-char alias RAC709 -> Rec.709 must NOT collapse to '9'
            w_rec = [
                {"word": "还原后", "start": 0.0, "end": 0.4},
                {"word": "就是一坨", "start": 0.4, "end": 0.9},
                {"word": "RAC709", "start": 0.9, "end": 1.6},
                {"word": "基本功", "start": 1.6, "end": 2.1},
            ]
            m_rec, _ = se33._map_script_terminology_onto_words(w_rec, "还原后就是一坨Rec.709，基本功和审美很重要")
            j_rec = "".join(w["word"] for w in m_rec)
            assert "Rec.709" in j_rec and "一坨9" not in j_rec, f"RAC709 collapsed: {j_rec}"

            # Spoken paraphrases MUST NOT be overwritten by script phrases in Pass 2
            w_para = [
                {"word": c, "start": i * 0.1, "end": i * 0.1 + 0.08}
                for i, c in enumerate("好刚刚这个流程介绍的是用纯代码动画以前这些要用AE做后来可以用剪映做然后HyperFrames就会调用")
            ]
            s_para = "好，刚刚这个流程是做纯HyperFrames动画，以前这些都是去剪映做，然后HyperFrames里圈出来选好智能体。"
            m_para, _ = se33._map_script_terminology_onto_words(w_para, s_para)
            j_para = "".join(w["word"] for w in m_para)
            assert "介绍的是用纯" in j_para and "要用AE做后来可以用" in j_para and "就会调用" in j_para, (
                f"Spoken paraphrases overwritten by script: {j_para}"
            )

            # Mock AI proofreader returning bad edits: neighbor-copy, 3-cue collapse, suffix hallucination, condensing
            from types import SimpleNamespace
            bad_ai_reply = _json.dumps([
                {"idx": 1, "text": "而这个镜头是06尺寸这个文件夹"},   # copies idx 2 -> REJECT
                {"idx": 3, "text": "全局审美和工作流的Skill"},       # suffix hallucination -> REJECT
                {"idx": 4, "text": "需要AI生成画面就用AIGC素材"},    # suffix hallucination -> REJECT
                {"start_idx": 5, "end_idx": 7, "lines": ["自动拉起预览会报错"]},  # 3-cue collapse -> REJECT
                {"idx": 8, "text": "这一期春联节目"},                 # valid 2-char homophone fix -> ACCEPT
            ], ensure_ascii=False)
            mock_cues_33 = [
                {"id": "k0", "lane": 0, "start": 0.0, "end": 1.0, "text": "每做一个镜头"},
                {"id": "k1", "lane": 0, "start": 1.0, "end": 2.0, "text": "就新建一个这个镜头的文件夹"},
                {"id": "k2", "lane": 0, "start": 2.0, "end": 3.0, "text": "而这个镜头是06尺寸这个文件夹"},
                {"id": "k3", "lane": 0, "start": 3.0, "end": 4.0, "text": "全局审美和工作流"},
                {"id": "k4", "lane": 0, "start": 4.0, "end": 5.0, "text": "需要AI生成画面就用AIGC"},
                {"id": "k5", "lane": 0, "start": 5.0, "end": 6.0, "text": "就是没有办法自动"},
                {"id": "k6", "lane": 0, "start": 6.0, "end": 7.0, "text": "拉起HyperFrames的预览"},
                {"id": "k7", "lane": 0, "start": 7.0, "end": 8.0, "text": "预览的时候会报错"},
                {"id": "k8", "lane": 0, "start": 8.0, "end": 9.0, "text": "这一期训练节目"},
            ]
            class _MockClient33:
                api_key = "mock"
                model = "mock-33"
                def __init__(self):
                    self.last_sys = ""
                def chat(self, sys_p, msgs, thinking_budget=None):
                    self.last_sys = sys_p
                    return SimpleNamespace(reply=bad_ai_reply)

            import models_api as _models_api_33
            orig_get_cap = _models_api_33.get_capable_subtitle_ai_client
            mc33 = _MockClient33()
            _models_api_33.get_capable_subtitle_ai_client = lambda _cfg: (mc33, "")
            # Also ensure prompt_hints are never injected even if present in rules file
            orig_load_lr = se33.load_learned_subtitle_rules
            se33.load_learned_subtitle_rules = lambda _cfg: {
                "onset_bias_sec": 0.0,
                "tail_pad_sec": 0.08,
                "soft_max_chars": 14,
                "term_replacements": {"训练": "春联"},
                "prompt_hints": ["TOXIC_HINT_SHOULD_NOT_APPEAR"],
            }
            try:
                pr33 = se33.proofread_cues_with_script(
                    cfg_r32, mock_cues_33, "", use_ai=True, resegment=False, calibrate=False
                )
            finally:
                _models_api_33.get_capable_subtitle_ai_client = orig_get_cap
                se33.load_learned_subtitle_rules = orig_load_lr

            out33 = [c["text"] for c in pr33["cues"]]
            assert "TOXIC_HINT_SHOULD_NOT_APPEAR" not in mc33.last_sys, "prompt_hints leaked into system prompt!"
            assert out33[1] == "就新建一个这个镜头的文件夹", f"Neighbor copy leaked: {out33}"
            assert out33[3] == "全局审美和工作流", f"Suffix hallucination leaked: {out33}"
            assert out33[4] == "需要AI生成画面就用AIGC", f"Suffix hallucination leaked: {out33}"
            assert len(out33) == 9 and out33[5] == "就是没有办法自动", f"3-cue collapse leaked: {out33}"
            assert out33[8] == "这一期春联节目", f"Valid typo fix blocked: {out33}"

            print("[30/30] Round 33 Checks (anti-overwrite, CJK-safe tech casing, no CJK spaces, anti-shift/collapse/hint guards) OK")

            # 35. Round 34 Checks: Exact time-based 100Hz waveform indexing (eliminates +34ms drift at 18:21),
            #     single master audio clock (no rVFC ping-pong), post-play anchor reset, tight 0.005s seek & skim sync.
            js_r34 = (Path(__file__).resolve().parent.parent / "app" / "static" / "paoying.js").read_text(encoding="utf-8")
            assert "Math.abs((vid.currentTime || 0) - targetSec) > 0.005" in js_r34, "togglePlay must use 0.005s seek threshold"
            assert "Math.abs(vid.currentTime - t) > 0.005" in js_r34, "seekTo must use 0.005s seek threshold"
            assert "await this._waitVideoSeeked(vid, 280, targetSec);" in js_r34, "togglePlay must wait for expectedSec seeked"
            assert "this._syncLiveSubtitleDom(sec, false);" in js_r34, "onTimelineMouseMove must sync subtitle DOM"
            # Verify togglePlay anchors clock AFTER await vid.play()
            tp_start = js_r34.index("      async togglePlay()")
            tp_block = js_r34[tp_start : tp_start + 3500]
            assert tp_block.index("await vid.play()") < tp_block.index("const actualStart ="), "Clock anchor must reset AFTER vid.play() resolves"
            # Verify _ensureVideoFrameCallback no longer overwrites vidAnchorSec with meta.mediaTime
            rvfc_start = js_r34.index("      _ensureVideoFrameCallback(vid)")
            rvfc_block = js_r34[rvfc_start : rvfc_start + 500]
            assert "_live.vidAnchorSec =" not in rvfc_block, "_ensureVideoFrameCallback must not overwrite vidAnchorSec"

            node_test_34 = r"""
const fs = require('fs');
const src = fs.readFileSync('app/static/paoying.js', 'utf8');
function extractMethod(name) {
  const start = src.indexOf('      ' + name + '(');
  if (start < 0) throw new Error('Method not found: ' + name);
  const open = src.indexOf('{', start);
  let depth = 0;
  for (let i = open; i < src.length; i++) {
    if (src[i] === '{') depth++;
    else if (src[i] === '}') {
      depth--;
      if (depth === 0) return src.slice(start, i + 1);
    }
  }
  throw new Error('Unclosed method: ' + name);
}
const peaks = new Uint8Array(122923); // exact 1229.230s WAV @ 100Hz
peaks[110122] = 255; // single spike at exact 1101.22s
const _live = { refHiPeaks: peaks, refHiHz: 100 };
const window = { devicePixelRatio: 1 };
const drawn = [];
const fakeCtx = {
  scale() {}, clearRect() {},
  fillRect(x, y, w, h) { if (h > 5) drawn.push(x); },
};
const canvas = { width: 0, height: 0, style: {}, getContext: () => fakeCtx };
const viewLeft = Math.floor(1101.0 * 400);
const scroller = { scrollLeft: viewLeft + 480, clientWidth: 400 };
const ctx = eval('({\n' + [
  '_drawRefWaveform',
  'secToPx',
  'getTrackHeight',
].map(extractMethod).join(',\n') + '\n})');
ctx.duration = 1229.267; // video container duration (+37ms longer than WAV!)
ctx.zoomPxPerSec = 400;
ctx.theme = 'dark';
ctx.refWaveform = [];
ctx.trackBaseHeights = { voice: 64 };
ctx.trackHeightScale = 1;
ctx.$refs = { refWaveCanvas: canvas, timelineScroll: scroller };
ctx.effectiveDuration = () => 1229.267;
ctx._drawRefWaveform(true);
const actualLeft = parseFloat(canvas.style.left);
const absXs = drawn.map((dx) => actualLeft + dx);
if (!absXs.length) throw new Error('Expected spike bar to be drawn at 1101.22s');
const expectedX = 1101.22 * 400;
const minErr = Math.min(...absXs.map((x) => Math.abs(x - expectedX)));
if (minErr > 1.0) throw new Error('Waveform spike drifted! expectedX=' + expectedX + ' drawn=' + JSON.stringify(absXs) + ' errPx=' + minErr);
console.log('NODE_R34_OK errPx=' + minErr.toFixed(2) + ' absX=' + absXs[0]);
"""
            nr34 = subprocess.run([node_bin, "-e", node_test_34], cwd=str(Path(__file__).resolve().parent.parent), capture_output=True, text=True)
            assert nr34.returncode == 0 and "NODE_R34_OK" in nr34.stdout, f"Node R34 test failed:\n{nr34.stdout}\n{nr34.stderr}"

            print("[31/31] Round 34 Checks (exact 100Hz waveform indexing, single audio clock, post-play anchor & skim sync) OK")

            # 36. Round 35 Checks: Acoustic tail-follow must NEVER push the next cue's onset late in continuous speech
            rms_cont = [1000.0] * 120  # 2.4s continuous loud speech (50Hz)
            cues_cont = [
                {"id": "ct0", "start": 0.0, "end": 1.0, "text": "前一句连续口播"},
                {"id": "ct1", "start": 1.0, "end": 2.0, "text": "后一句紧接发音"},
            ]
            cal_cont = paoying_main.subtitle_engine.calibrate_cues_to_waveform(
                cues_cont, rms_cont, duration=2.4, fps=30.0, cont_shift=0.0, dip_snap=False, tail_pad_sec=0.08, onset_bias_sec=0.0
            )
            assert cal_cont[1]["start"] <= 1.04, f"Tail-follow pushed next cue onset late: {cal_cont}"
            assert cal_cont[0]["end"] == cal_cont[1]["start"], f"Expected tight non-overlapping boundary: {cal_cont}"
            print("[32/32] Round 35 Checks (tail-follow boundary clamp, baseline locked) OK")

            # 37. Round 37 (v1.0.21) Checks: V disable clips synced with Shortcut Map/Custom Settings,
            #     range duration toolbar timecode, clean AI Workbench (removed top sub-panel),
            #     Enter/Shift+Enter chat, and reliable AI music generation safety net + truthfulness guard.
            html_r37 = client.get("/").text
            js_r37 = (Path(__file__).resolve().parent.parent / "app" / "static" / "paoying.js").read_text(encoding="utf-8")
            css_r37 = (Path(__file__).resolve().parent.parent / "app" / "static" / "styles.css").read_text(encoding="utf-8")
            assert "timeline-clip-disabled" in css_r37 and "timeline-clip-disabled" in html_r37, "Missing disabled clip styling"
            assert "局部区间 / M 标记点配音" not in html_r37, "Redundant top AI music sub-panel should be removed"
            assert "onAiChatKeyDown($event)" in html_r37 and "Shift+Enter 换行" in html_r37, "Missing Enter/Shift+Enter chat input"
            assert "aiChatLoading" in html_r37 and "AI 正在思考并生成素材" in html_r37, "Missing AI generating status bubble"
            assert "toggle_disable_clip" in js_r37 and "toggleDisableSelectedClips" in js_r37, "Missing V disable shortcut wiring"
            assert "_syncToolbarTimecodeDom" in js_r37 and "hasActiveRange()" in html_r37, "Missing range duration toolbar timecode"
            assert "subtitles.filter((s) => !s.disabled)" in js_r37 and "clips.filter((c) => !c.disabled)" in js_r37, "Disabled clips must be excluded from exports"

            # Verify AI workbench-chat safety net when LLM lies ("已生成") without returning actions
            from types import SimpleNamespace as _SNS37
            import models_api as _ma37
            orig_get_ai_37 = _ma37.get_ai_client
            orig_gen_music_37 = paoying_main._ai_generate_cached_music

            class _LyingClient37:
                api_key = "mock"
                model = "mock-37"
                def chat(self, sys_p, msgs, thinking_budget=None):
                    return _SNS37(reply='{"reply":"已为您在结尾选区生成了一段舒缓的配乐。","actions":[]}')

            _ma37.get_ai_client = lambda _cfg: _LyingClient37()
            _gen_calls_37 = []
            def _mock_gen_ok(mc, ac, cfg, prompt, title_cn="", category="氛围配乐", duration_mode="clip_30s"):
                _gen_calls_37.append((prompt, duration_mode))
                return {
                    "id": "mock_bgm_37",
                    "title_cn": "结尾舒缓钢琴",
                    "category": category,
                    "duration": 39.0,
                    "stream_url": "/api/audio/stream/mock_bgm_37",
                    "mac_path": "",
                    "waveform_peaks": [],
                    "source": "ai_cache",
                }
            paoying_main._ai_generate_cached_music = _mock_gen_ok
            try:
                r37_ok = client.post("/api/ai/workbench-chat", json={
                    "message": "给选区生成一段舒缓一点的音乐，作为结尾。",
                    "context": {"duration": 1229.0, "range_in": 1189.9, "range_out": 1228.9},
                })
                assert r37_ok.status_code == 200, r37_ok.text
                d37 = r37_ok.json()
                assert len(_gen_calls_37) == 1 and _gen_calls_37[0][1] == "full_song", f"Expected full_song for 39s range, got {_gen_calls_37}"
                assert any(c.get("type") == "audio" and c.get("is_ai") is True for c in d37.get("cards", [])), f"Expected previewable AI audio card: {d37}"
                assert "结尾舒缓钢琴" in d37.get("reply", ""), f"Expected honest generated title in reply: {d37}"

                def _mock_gen_fail(*args, **kwargs):
                    raise RuntimeError("Lyria API 限流测试")
                paoying_main._ai_generate_cached_music = _mock_gen_fail
                r37_err = client.post("/api/ai/workbench-chat", json={
                    "message": "给选区生成一段舒缓一点的音乐，作为结尾。",
                    "context": {"duration": 1229.0, "range_in": 1189.9, "range_out": 1228.9},
                })
                d37e = r37_err.json()
                assert not d37e.get("cards") and "失败" in d37e.get("reply", "") and "Lyria API 限流测试" in d37e.get("reply", ""), f"Truthfulness guard failed: {d37e}"
            finally:
                _ma37.get_ai_client = orig_get_ai_37
                paoying_main._ai_generate_cached_music = orig_gen_music_37

            print("[33/34] Round 37 (v1.0.21) Checks (V-disable synced, range duration TC, clean AI panel, Enter/Shift+Enter, AI music safety net) OK")

            # 38. Round 38 (v1.0.22) Checks: Nested draft staging (no blank/empty waveform AI audio),
            #     managed cache buckets & error fragment cleanup, AI chat copyability & unclipped bubbles.
            import audio_vault as _av38
            import config as _cfg38
            import json as _json38
            import packaging as _pkg38
            import struct as _st38
            import wave as _wv38

            _, _, live_cfg_38 = paoying_main._get_conns()
            cdirs_38 = _cfg38.get_cache_dirs(live_cfg_38)
            assert _av38.AI_MUSIC_DRAFT_DIR == _cfg38.get_cache_dirs()["ai_drafts"], "AI_MUSIC_DRAFT_DIR must live under managed cache"
            stats_38 = _pkg38.get_all_cache_stats(live_cfg_38)
            for bkey in ("ai_drafts", "online_previews", "packaging_tmp", "packaging_ai_audio"):
                assert bkey in stats_38.get("buckets", {}), f"Missing managed cache bucket: {bkey}"

            # Test nested {"draft": {"draft_id": ...}} staging with real WAV
            orig_lyria_38 = _av38.generate_music_with_lyria
            orig_draft_dir_38 = _av38.AI_MUSIC_DRAFT_DIR
            tmp_draft_dir_38 = cdirs_38["ai_drafts"]
            tmp_draft_dir_38.mkdir(parents=True, exist_ok=True)
            test_did_ok = "aabbccdd11223344"
            test_did_bad = "deadbeef00112233"
            staged_ok_audio = None
            staged_ok_json = None
            try:
                wav_ok = tmp_draft_dir_38 / f"{test_did_ok}.wav"
                with _wv38.open(str(wav_ok), "wb") as wf:
                    wf.setnchannels(1)
                    wf.setsampwidth(2)
                    wf.setframerate(8000)
                    samples = _st38.pack("<" + "h" * 8000, *[int(12000 * ((i % 40) / 40.0 - 0.5)) for i in range(8000)])
                    wf.writeframes(samples)
                probe_ok = _av38.probe_audio_metadata_and_peaks(wav_ok, bins=96)
                (tmp_draft_dir_38 / f"{test_did_ok}.json").write_text(_json38.dumps({
                    "draft_id": test_did_ok,
                    "filename": wav_ok.name,
                    "title_cn": "测试结尾柔乐",
                    "category": "舒缓治愈",
                    "duration": float(probe_ok.get("duration") or 1.0),
                    "waveform_peaks": probe_ok.get("waveform_peaks") or [],
                }, ensure_ascii=False), encoding="utf-8")

                _av38.generate_music_with_lyria = lambda *a, **kw: {"draft": {"draft_id": test_did_ok, "title_cn": "测试结尾柔乐"}}
                staged_38 = paoying_main._ai_generate_cached_music(None, None, live_cfg_38, prompt="舒缓结尾")
                assert staged_38.get("title_cn") == "测试结尾柔乐", f"Unexpected staged title: {staged_38}"
                assert str(staged_38.get("stream_url") or "").startswith("/api/packaging/cache-audio/ai_"), staged_38
                assert "/undefined" not in str(staged_38.get("stream_url") or ""), staged_38
                assert len(staged_38.get("waveform_peaks") or []) >= 16, staged_38
                assert not wav_ok.exists(), "Source draft should be removed after staging"
                staged_ok_audio = Path(staged_38["mac_path"])
                staged_ok_json = staged_ok_audio.with_suffix(".json")
                assert staged_ok_audio.is_file() and staged_ok_audio.stat().st_size >= 1024

                # Test 0-byte / corrupt draft fails loudly and cleans fragments
                wav_bad = tmp_draft_dir_38 / f"{test_did_bad}.mp3"
                wav_bad.write_bytes(b"")
                meta_bad = tmp_draft_dir_38 / f"{test_did_bad}.json"
                meta_bad.write_text(_json38.dumps({"draft_id": test_did_bad, "filename": wav_bad.name}), encoding="utf-8")
                _av38.generate_music_with_lyria = lambda *a, **kw: {"draft": {"draft_id": test_did_bad}}
                raised_bad = False
                try:
                    paoying_main._ai_generate_cached_music(None, None, live_cfg_38, prompt="损坏测试")
                except RuntimeError:
                    raised_bad = True
                assert raised_bad, "Empty draft must raise RuntimeError"
                assert not wav_bad.exists() and not meta_bad.exists(), "Broken draft fragments must be cleaned immediately"

                # Test cleanup_orphaned_job_artifacts reaps tiny audio + orphan sidecar in packaging_ai_audio
                ai_dir_38 = cdirs_38["root"] / "packaging_ai_audio"
                ai_dir_38.mkdir(parents=True, exist_ok=True)
                tiny_mp3 = ai_dir_38 / "ai_testtiny0001.mp3"
                tiny_json = ai_dir_38 / "ai_testtiny0001.json"
                orphan_json = ai_dir_38 / "ai_testorphan0002.json"
                tiny_mp3.write_bytes(b"bad")
                tiny_json.write_text(_json38.dumps({"filename": tiny_mp3.name}), encoding="utf-8")
                orphan_json.write_text(_json38.dumps({"filename": "missing_audio_999.mp3"}), encoding="utf-8")
                _pkg38.cleanup_orphaned_job_artifacts(live_cfg_38)
                assert not tiny_mp3.exists() and not tiny_json.exists() and not orphan_json.exists(), "Corrupt/orphan cache fragments must be reaped"
            finally:
                _av38.generate_music_with_lyria = orig_lyria_38
                _av38.AI_MUSIC_DRAFT_DIR = orig_draft_dir_38
                for fp_clean in (
                    tmp_draft_dir_38 / f"{test_did_ok}.wav",
                    tmp_draft_dir_38 / f"{test_did_ok}.json",
                    tmp_draft_dir_38 / f"{test_did_bad}.mp3",
                    tmp_draft_dir_38 / f"{test_did_bad}.json",
                    staged_ok_audio,
                    staged_ok_json,
                ):
                    if fp_clean and Path(fp_clean).exists():
                        Path(fp_clean).unlink(missing_ok=True)

            # Static checks for AI chat copyability, unclipped bubbles, Swift bridge & JS /undefined guard
            swift_r38 = (Path(__file__).resolve().parent.parent / "macos" / "main.swift").read_text(encoding="utf-8")
            assert ".ai-chat-selectable" in css_r37 and "ai-chat-selectable" in html_r37, "Missing selectable AI chat CSS/HTML"
            assert "overflow-x-hidden" in html_r37 and "copyAiChatMessage(msg)" not in html_r37, "AI chat should stay unclipped without redundant copy button"
            assert "copyTextToClipboard" in js_r37 and "this._getActiveSelectedText()" in js_r37, "copySelectedClip must copy active text selection first"
            assert 'endsWith("/undefined")' in js_r37, "insertVaultAudioAtPlayhead must reject /undefined stream URLs"
            assert 'action == "setTextSelection"' in swift_r38 and 'action == "copyText"' in swift_r38 and "hasWebTextSelection" in swift_r38, "Missing Swift selection/copy bridge"

            print("[34/35] Round 38 (v1.0.22) Checks (nested AI draft staging, error cache cleanup, selectable AI chat, no clipping) OK")

            # 39. Round 39 (v1.0.23) Checks: Removed AI chat copy button, removed standalone bottom mixer drawer,
            #     renamed 轨道总控 -> 混音器 with right-side global 防爆音 & 闪避 button (default OFF).
            assert "copyAiChatMessage(msg)" not in html_r37, "Redundant AI chat copy button must be removed"
            assert "展开混音" not in html_r37, "Bottom expand-mixer button must be removed"
            assert 'x-show="audioMixerOpen"' not in html_r37, "Standalone bottom mixer drawer must be removed"
            assert ">轨道总控<" not in html_r37, "轨道总控 should be renamed to 混音器"
            assert "📦 素材夹" in html_r37, "Bottom stash button must remain"
            assert ">混音器<" in html_r37 and "toggleGlobalAutoDuck()" in html_r37, "Audio inspector must contain 混音器 and global duck toggle"
            assert "globalAutoDuckEnabled: false" in js_r37, "Global auto duck must default to false"
            assert 'action: "toggle_mixer"' not in js_r37, "toggle_mixer should be removed from shortcutSchemaList"
            assert "menuToggleMixer" not in swift_r38, "menuToggleMixer should be removed from macos/main.swift"

            print("[35/36] Round 39 (v1.0.23) Checks (no chat copy button, consolidated inspector mixer, default-off global duck) OK")

            # 40. Round 40 (v1.0.24) Checks: HTML tag balance, Alpine method integrity (no revealInFinder),
            #     skimmer _dragState self-heal + window blur cleanup, snapGuideSec clear on seek,
            #     timeline indicator z-index hierarchy, and high-visibility scrollbars.
            from html.parser import HTMLParser as _HP40
            import re as _re40

            _voids40 = {"meta", "link", "input", "img", "br", "hr", "source", "path", "line", "circle", "rect", "polyline", "polygon", "stop", "area", "base", "col", "embed", "param", "track", "wbr"}
            class _Bal40(_HP40):
                def __init__(self):
                    super().__init__()
                    self.stack = []
                    self.errs = []
                def handle_starttag(self, tag, attrs):
                    if tag not in _voids40:
                        self.stack.append((tag, self.getpos()[0]))
                def handle_startendtag(self, tag, attrs):
                    pass
                def handle_endtag(self, tag):
                    if tag in _voids40:
                        return
                    if self.stack and self.stack[-1][0] == tag:
                        self.stack.pop()
                    else:
                        top = self.stack[-1] if self.stack else None
                        self.errs.append(f"L{self.getpos()[0]} </{tag}> vs {top}")
            _bal40 = _Bal40()
            _bal40.feed(html_r37)
            assert not _bal40.errs and not _bal40.stack, f"HTML tag mismatch/unclosed: errs={_bal40.errs[:5]} stack={_bal40.stack[:5]}"

            assert "revealInFinder(" not in html_r37 and "revealMacPath(kongyingDmgState.saved_path)" in html_r37, "Broken revealInFinder reference must be fixed"
            _calls40 = set(_re40.findall(r'(?:@[\w.-]+|:[\w.-]+|x-(?:text|show|if|html|for|bind:[\w-]+))="([^"]+)"', html_r37))
            _defs40 = set(_re40.findall(r"^\s{6}(?:async\s+)?([a-zA-Z_$][\w$]*)\s*\(", js_r37, _re40.M))
            _defs40 |= set(_re40.findall(r"^(?:async\s+)?function\s+([a-zA-Z_$][\w$]*)\s*\(", js_r37, _re40.M))
            _ok_bi40 = {"Math", "Number", "String", "Boolean", "Object", "Array", "JSON", "Date", "parseInt", "parseFloat", "encodeURIComponent", "isNaN", "isFinite", "setTimeout", "clearTimeout", "window", "document", "console", "event", "$event", "$el", "$refs", "$nextTick", "alert", "confirm", "in", "minmax", "px", "repeat", "rgba", "scale", "var"}
            _missing40 = sorted({m.group(1) for expr in _calls40 for m in _re40.finditer(r"(?<![.\w$])([a-zA-Z_$][\w$]*)\s*\(", expr) if m.group(1) not in _defs40 and m.group(1) not in _ok_bi40})
            assert not _missing40, f"Undefined Alpine methods referenced in HTML: {_missing40}"

            assert "toggleSkimming()" in html_r37 and "toggleSkimming()" in js_r37, "Missing toggleSkimming helper"
            assert "(ev.buttons & 1) === 0" in js_r37, "Missing orphaned _dragState self-heal"
            assert 'window.addEventListener("blur"' in js_r37, "Missing window blur drag/skimmer cleanup"
            assert "this.snapGuideSec = null;\n            this.seekTo(snapped);" in js_r37, "Snap guide must clear immediately after click-to-seek"
            assert "timeline-scroll-canvas" in html_r37 and "timeline-scroll-canvas" in css_r37 and "min-width: 48px" in css_r37, "Missing visible scrollbar styling"
            assert ".pkg-skimmer-line" in css_r37 and "z-index: 58;" in css_r37 and "z-index: 57;" in css_r37 and "z-index: 34;" in css_r37, "Timeline z-index hierarchy must place skimmer(58) > playhead(57) > snap(34)"
            assert "audioMixerOpen" not in js_r37, "Dead audioMixerOpen property should be removed"

            print("[36/36] Round 40 (v1.0.24) Checks (balanced HTML, Alpine integrity, skimmer self-heal, snap clear, z-index & scrollbars) OK")

    print("ALL_SMOKE_TESTS_PASSED")


if __name__ == "__main__":
    main()
