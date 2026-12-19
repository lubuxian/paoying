/* 泡影 (Paoying) v0.1.0 — Full-Height NLE Timeline, Agent-First Tool Bus & Dual Delivery UI */
(function () {
  "use strict";

  const _nativeCallbacks = {};
  let _nativeReqSeq = 0;

  window.paoyingNativeCallback = function (reqId, payload) {
    const fn = _nativeCallbacks[reqId];
    if (fn) {
      delete _nativeCallbacks[reqId];
      fn(payload);
    }
  };

  function callNativeBridge(action, extra) {
    return new Promise((resolve) => {
      const handler = window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.paoyingNative;
      if (!handler) {
        resolve(null);
        return;
      }
      const reqId = "req_" + (++_nativeReqSeq);
      _nativeCallbacks[reqId] = resolve;
      handler.postMessage({ id: reqId, action: action, ...(extra || {}) });
    });
  }

  function makeId(prefix) {
    return prefix + "_" + Math.random().toString(36).slice(2, 9);
  }

  function dbToGain(db) {
    const val = Number(db || 0);
    if (val <= -59.5) return 0;
    return Math.pow(10, val / 20);
  }

  function evalKeyframesDb(keyframes, localSec, fallbackDb) {
    if (!Array.isArray(keyframes) || keyframes.length < 2) return Number(fallbackDb || 0);
    const kfs = [...keyframes].sort((a, b) => Number(a.time_sec) - Number(b.time_sec));
    if (localSec <= Number(kfs[0].time_sec)) return Number(kfs[0].db);
    if (localSec >= Number(kfs[kfs.length - 1].time_sec)) return Number(kfs[kfs.length - 1].db);
    for (let i = 0; i < kfs.length - 1; i++) {
      const a = kfs[i];
      const b = kfs[i + 1];
      const t0 = Number(a.time_sec);
      const t1 = Number(b.time_sec);
      if (localSec >= t0 && localSec <= t1) {
        const ratio = t1 > t0 ? (localSec - t0) / (t1 - t0) : 0;
        return Number(a.db) + (Number(b.db) - Number(a.db)) * ratio;
      }
    }
    return Number(fallbackDb || 0);
  }

  function round3(v) { return Math.round(Number(v || 0) * 1000) / 1000; }

  function formatFriendlyError(err, fallback) {
    const fb = fallback || "操作未能完成，请重试";
    if (!err) return fb;
    const raw = typeof err === "string" ? err : (err.detail || err.message || String(err));
    const low = raw.toLowerCase();
    if (low.includes("syntaxerror") || low.includes("did not match the expected pattern") || low.includes("unexpected token")) {
      return "服务端返回格式异常，请确认参数或网络/API 配置后重试";
    }
    if (low.includes("failed to fetch") || low.includes("networkerror") || low.includes("load failed")) {
      return "本地引擎连接中断，请稍候重试";
    }
    if (low.includes("abort")) {
      return "请求已超时或取消，请重试";
    }
    return raw || fb;
  }

  async function safeFetchJson(url, opts) {
    const r = await fetch(url, opts);
    const txt = await r.text();
    let data = null;
    try {
      data = txt ? JSON.parse(txt) : {};
    } catch (_e) {
      throw new Error(r.ok ? "响应数据解析失败" : `请求失败（状态码 ${r.status}）`);
    }
    if (!r.ok) {
      throw new Error(formatFriendlyError(data && (data.detail || data.message), `请求失败（状态码 ${r.status}）`));
    }
    return data;
  }

  function hexToRgba(hex, opacityPct) {
    const raw = String(hex || "#000000").trim();
    const alpha = Math.max(0, Math.min(1, Number(opacityPct ?? 100) / 100));
    if (raw.startsWith("rgba") || raw.startsWith("rgb")) {
      const m = raw.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
      if (m) return `rgba(${m[1]}, ${m[2]}, ${m[3]}, ${alpha.toFixed(2)})`;
      return raw;
    }
    let clean = raw.replace("#", "");
    if (clean.length === 3) clean = clean.split("").map((ch) => ch + ch).join("");
    if (clean.length !== 6) return `rgba(0, 0, 0, ${alpha.toFixed(2)})`;
    const r = parseInt(clean.slice(0, 2), 16) || 0;
    const g = parseInt(clean.slice(2, 4), 16) || 0;
    const b = parseInt(clean.slice(4, 6), 16) || 0;
    return `rgba(${r}, ${g}, ${b}, ${alpha.toFixed(2)})`;
  }

  function normalizeHex(colorStr, fallbackHex) {
    const raw = String(colorStr || "").trim();
    if (/^#[0-9a-fA-F]{6}$/.test(raw)) return raw;
    const m = raw.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
    if (m) {
      const toH = (n) => Math.max(0, Math.min(255, Number(n))).toString(16).padStart(2, "0");
      return `#${toH(m[1])}${toH(m[2])}${toH(m[3])}`;
    }
    return fallbackHex || "#000000";
  }

  function paoyingApp() {
    // Non-reactive high-frequency playback/meter state & Undo/Redo stacks (excluded from Alpine Proxy)
    const _live = {
      vuPeaks: [],
      vuHopSec: 0.02,
      refHiPeaks: null, // Uint8Array @ 100Hz
      refHiHz: 100,
      clipHiPeaks: new Map(), // key -> { peaks: Uint8Array, hz: 100, duration: number }
      smoothL: -60,
      smoothR: -60,
      clipHoldUntil: 0,
      lastClipBadge: false,
      lastVuFrameAt: 0,
      playSec: 0,
      skimmerSec: 0,
      skimmerVisible: false,
      lastReactiveTimeAt: 0,
      lastReactiveSkimAt: 0,
      lastActiveCueSig: "",
      lastSkimSeekAt: 0,
      lastScrubSeekAt: 0,
      vidLastRawSec: -1,
      vidAnchorSec: 0,
      vidAnchorMs: 0,
      lastVidMuted: null,
      lastVidVol: -1,
      lastStageSubIdByLane: {},
      lastStageSubRichByLane: {},
      stageSubDomCache: {},
      subCursorByLane: {},
      internalFollowScrollAt: 0,
      rvfcVideo: null,
    };
    const _undoStack = [];
    const _redoStack = [];
    const _audioBufCache = new Map(); // url -> Promise<AudioBuffer|null>
    const _clipLoudnessCache = new Map(); // url -> { rmsDb, peakDb }
    const _activeBufNodes = new Map(); // clip_id -> { src, gNode, panNode, startedAtCtx, mediaOffset, url }
    const _clipPeaksCache = new Map(); // cache_key -> number[]
    let _clipClipboard = null;
    let _rangeAiAbort = null;

    return {
      // Theme & Layout
      isNativeApp: Boolean(window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.paoyingNative),
      splashVisible: true,
      splashFading: false,
      uiZoom: 1.0,
      theme: "dark",
      tcJumpEditing: false,
      tcJumpInputVal: "",
      activeWorkspacePane: "timeline", // 'timeline' | 'monitor' | 'inspector' | 'library'
      monitorLayoutMode: "standard", // 'standard' | 'float' | 'vertical'
      leftLibOpen: true,
      leftPaneWidthPx: 320,
      monitorHeightPx: 340,
      followPlayhead: true,
      pipPos: { x: 0, y: 0, w: 340 },
      pipInitialized: false,
      verticalPaneWidthPx: 320,
      videoStageW: 640,
      videoStageH: 360,
      _monitorResizeObs: null,
      timelineViewportW: 780,
      _timelineResizeObs: null,
      openMenu: "",
      exportMenuOpen: false,
      toolMenuOpen: false,
      historyOpen: false,
      monitorProjOpen: false,
      activeLib: "audio", // 'media' | 'audio' | 'sticker_lib' | 'subtitle_lib' | 'title_lib' | 'webcode_lib'
      inspectorView: "primary:ai", // 'primary:ai' | 'primary:subtitle' | 'primary:title' | 'clip:text' | 'clip:transform' | 'clip:audio'
      rightPaneWidthPx: 440,
      settingsDialogSize: { w: 1020, h: 700 },
      playbackSpeed: 1,
      _reverseShuttleActive: false,
      _reverseLastMs: 0,
      _lastReverseVideoSeekMs: 0,
      subListScrollTop: 0,
      _subScrollRaf: 0,
      shortcutModalCategory: "timeline",
      selectedShortcutId: "play_pause",
      diagramFilterKey: "",
      ctxMenu: { open: false, x: 0, y: 0, kind: "", item: null },
      toastMsg: "",
      toastType: "success",
      _toastTimer: null,
      mountedAudioAssets: [],
      libTabsOverflow: false,
      showFocusLine: true,
      mutedTracks: {},
      soloTracks: {},
      renderOutputPath: "",
      _audioPickMode: "vault",

      // Project & Video State
      projectId: "",
      projectName: "未命名包装工程",
      historyProjects: [],
      _autoSaveTimer: null,
      videoPath: "",
      videoUrl: "",
      videoFilename: "",
      videoWidth: 0,
      videoHeight: 0,
      fps: 30,
      duration: 0,
      currentTime: 0,
      isPlaying: false,
      _tailPlayActive: false,
      _tailLastFrameMs: 0,
      _playReqToken: 0,
      videoRecovering: false,
      _pendingSkimSec: null,
      _lastSkimDispatchAt: 0,
      _lastClipAudioSyncAt: 0,
      deliveryMode: { tier: "unknown", label: "未导入视频", can_direct_render: false, recommend: "import" },

      // Kongying Extension Status
      kongyingStatus: { installed: false, active: false, mode: "none", video_count: 0, audio_count: 0 },

      // Waveforms & Speech
      refWaveform: [],
      speechSegments: [],
      waveformLoading: false,
      _waveRaf: null,

      // Timeline Interaction
      toolMode: "select", // 'select' | 'blade' | 'range'
      skimmingEnabled: true,
      snapEnabled: true,
      snapGuideSec: null,
      zoomPxPerSec: 22,
      trackHeightScale: 1.0,
      trackBaseHeights: { webcode: 42, subtitle: 46, broll: 50, voice: 82 },
      extraTrackLanes: { overlay: 1, subtitle: 1, bgm: 1, sfx: 1 },
      subtitleTrackStyles: {},
      titlePresets: [],
      activeWebcodeBounds: null,
      bottomPanelFront: "stash",
      stashDrawerHeight: 240,
      stashActiveTag: 1,
      stashTags: [{ id: 1, name: "1号" }, { id: 2, name: "2号" }],
      editingStashTagId: null,
      editingStashTagName: "",
      stashTimelinePreview: null,
      stashCardScale: 1.0,
      monitorGuides: { rulers: false, grid: false, safe: false },
      customMonitorGuides: [],
      activeGuideDrag: null,
      subtitleOutputLang: "zh-Hans",
      subtitleAiProofread: true,
      subProofreadLoading: false,
      subtitleTranslateEnabled: false,
      subtitleTranslateLang: "en",
      subTranslateLoading: false,
      customTrackNames: {},
      editingTrackNameKey: "",
      editingTrackNameVal: "",
      rangeIn: null,
      rangeOut: null,
      markers: [],
      skimmerVisible: false,
      skimmerSec: 0,
      skimmerPx: 0,
      marqueeBox: null,
      viewWinStartSec: 0,
      viewWinEndSec: 600,
      _scrollViewTimer: null,
      _zoomRaf: null,
      _pendingZoomFactor: 1,
      vibeElapsedSec: 0,
      vibeStageText: "",
      _vibeTimer: null,
      stashDrawerOpen: false,
      stashItems: [],
      selectedStashId: "",
      stashDropActive: false,
      stashDragGhost: null,
      _dragState: null,

      // Subtitles & Styling
      scriptText: "",
      scriptFilename: "",
      scriptPath: "",
      subtitles: [],
      selectedSubId: "",
      selectedSubIds: [],
      subSearchQuery: "",
      subReplaceText: "",
      subFindReplaceOpen: false,
      subReplaceFeedback: "",
      onlineDlState: {},
      videoCardRanges: {},
      subJobId: "",
      subJobRunning: false,
      subJobProgress: 0,
      subJobStage: "",
      subJobElapsedSec: 0,
      _subJobTimer: null,
      asrModelStatus: { ready: true, package_installed: true, model_cached: true, model_id: "mlx-community/whisper-small-mlx", installing: false },
      asrInstallState: { status: "idle", progress: 0, stage: "", error: "" },
      _asrInstallPollTimer: null,
      subtitlePresets: [],
      applyStyleToAllSubtitles: true,
      textPanelStrokeOpen: false,
      textPanelShadowOpen: false,
      textPanelBgOpen: false,
      textSavePresetOpen: false,
      newPresetName: "",
      titleSavePresetOpen: false,
      newTitlePresetName: "",
      subtitleStyle: {
        fontFamily: "PingFang SC, Noto Sans SC, sans-serif",
        fontSize: 52,
        letterSpacing: 0.14,
        lineHeight: 1.35,
        color: "#ffffff",
        strokeEnabled: true,
        strokeColor: "#0b0d14",
        strokeWidth: 4,
        strokePosition: "outer",
        shadowEnabled: true,
        shadowColor: "#000000",
        shadowOpacity: 65,
        shadowDistance: 4,
        shadowAngle: 90,
        shadowBlur: 10,
        bgEnabled: false,
        bgColor: "#0b0d14",
        bgOpacity: 72,
        bgRadius: 10,
        bgPaddingX: 16,
        bgPaddingY: 6,
        bottomPct: 9.5,
        entranceAnim: "none",
        textX: 0,
        textY: 0,
        textScale: 100,
        textRotation: 0,
        transitionPreset: "none",
      },

      // Standalone Titles, VibeCode & B-roll Clips
      titleClips: [],
      selectedTitleId: "",
      newTitleDraft: {
        text: "重点概念标题",
        duration: 3.5,
        style: {
          fontFamily: "PingFang SC, Noto Sans SC, sans-serif",
          fontSize: 64,
          letterSpacing: 0.14,
          lineHeight: 1.35,
          color: "#ffffff",
          strokeEnabled: true,
          strokeColor: "#0b0d14",
          strokeWidth: 5,
          strokePosition: "outer",
          shadowEnabled: true,
          shadowColor: "#000000",
          shadowOpacity: 65,
          shadowDistance: 4,
          shadowAngle: 90,
          shadowBlur: 12,
          bgEnabled: false,
          bgColor: "#0b0d14",
          bgOpacity: 75,
          bgRadius: 12,
          bgPaddingX: 20,
          bgPaddingY: 8,
          bottomPct: 45,
          entranceAnim: "pop-spring",
          textX: 0,
          textY: 0,
          textScale: 100,
          textRotation: 0,
          transitionPreset: "none",
        },
      },
      webcodeTemplates: [],
      vibecodeCacheItems: [],
      pendingGeneratedVibe: null,
      pendingPresetName: "",
      vibePreviewKey: "",
      _vibePreviewRaf: null,
      webcodeClips: [],
      selectedWebcodeId: "",
      activeWebcodeClipId: "",
      activeWebcodeHtml: "",
      webcodePrompt: "",
      webcodeLoading: false,
      vibecodeAssets: [],
      agentStatus: { provider: "auto", model: "", resolved: "builtin", agy_available: false, opencode_available: false },
      agentProviderOverride: "",
      agentModelOverride: "",
      agentModels: [],
      agentModelsLoading: false,
      circleEditActive: false,
      circleEditBox: null,
      circleEditNote: "",
      brollClips: [],
      selectedBrollId: "",
      stickerClips: [],
      selectedStickerId: "",

      // Audio Clips, Mixer & Live Stereo VU Meter
      clips: [],
      selectedClipId: "",
      selectedClipIds: [],
      selectedKeyframe: null,
      refAudioDb: 0,
      masterBgmDb: -4,
      masterSfxDb: -1,
      refAudioMuted: false,
      bgmMuted: false,
      sfxMuted: false,
      globalAutoDuckEnabled: false,
      refKeyframes: [],
      leftVuDb: -48,
      rightVuDb: -48,
      clipWarning: false,

      // Web Audio Engine Nodes
      _audioCtx: null,
      _masterGain: null,
      _splitter: null,
      _analyserL: null,
      _analyserR: null,
      _videoSourceNode: null,
      _videoGainNode: null,
      _clipAudioPool: {},
      _vuRaf: null,

      // Libraries & Preview Audio
      audioLibTab: "local",
      audioSearchQ: "",
      audioLibKind: "",
      audioLibItems: [],
      onlineSearchQ: "",
      onlineLoading: false,
      onlineItems: [],
      onlineFavoriteKeys: [],
      onlineFavBusyKey: "",
      onlineIngestBusyKey: "",
      miniAiPrompt: "",
      miniAiLoading: false,
      miniAiRecent: [],
      kongyingAppBusy: false,
      kongyingDmgState: { running: false, done: false, percent: 0, saved_path: "", error: "", message: "" },
      _kongyingDmgTimer: null,
      stickerLibTab: "online",
      stickerSource: "noto",
      stickerCategory: "all",
      stickerSearchQ: "",
      stickerItems: [],
      stickerLoading: false,
      stickerHoverId: "",
      stickerFetchingId: "",
      stickerHasGiphyKey: false,
      stickerAiPrompt: "",
      stickerAiStyle: "3d",
      stickerAiLoading: false,
      stickerAiItems: [],
      _stickerAiAbort: null,
      _stickerFetchAbort: null,
      videoLibQ: "",
      videoLibCategory: "",
      videoLibTag: "",
      videoLibCategories: [],
      videoLibTags: [],
      videoLibItems: [],
      scrubVidId: null,
      scrubRatio: 0,
      scrubTimeSec: 0,
      scrubThumbUrl: "",
      previewAudioKey: "",
      previewCurrentTime: 0,
      previewDuration: 0,

      // Range AI & AI Workbench Chat
      rangeLoadingMode: "",
      rangeStatusText: "",
      rangeStatusError: false,
      rangeCandidates: [],
      aiChatInput: "",
      aiChatLoading: false,
      aiChatSessions: [],
      activeAiChatId: "",
      aiChatListOpen: false,
      aiChatInputHeight: 68,
      aiChatMessages: [
        {
          id: "welcome",
          role: "assistant",
          text: "你好，我是「泡影」全能 AI 包装导演。你可以自然对话：\n• 询问「总结整片信息 / 定位金句节点 / 有多少条字幕与配乐」\n• 指示「去音频库找适合的背景音乐」「AI 现做一段配乐」\n• 指示「生成科技感字幕条预览」并一键插入或存预设\n• 操控时间线「上字幕」「把 A 替换成 B」「给选中配乐降到 -12dB」「跳到 01:20 打标记」「开启人声闪避」",
        },
      ],

      // Settings & Render & Export
      settingsForm: {
        ai: {
          mode: "gemini",
          adaptive_model: true,
          gemini: { model: "gemini-3.5-flash-lite", base_url: "https://generativelanguage.googleapis.com/v1beta", api_key: "" },
          openai_compat: { model: "qwen-vl-plus", base_url: "https://dashscope.aliyuncs.com/compatible-mode/v1", api_key: "" },
        },
        audio_plugin: { freesound_api_key: "", jamendo_client_id: "", local_root: "" },
        kongying: { auto_detect: true, endpoint_url: "", app_path: "" },
        packaging_plugin: { max_cache_mb: 500, fcp_library_dir: "" },
        agent_bridge: { provider: "auto", model: "", agy_path: "", opencode_path: "" },
        sticker_plugin: { giphy_api_key: "", image_model: "gemini-3.1-flash-lite-image" },
      },
      settingsTab: "ai",
      settingsMeta: { gemini_masked: "", openai_masked: "", freesound_masked: "", jamendo_masked: "", giphy_masked: "" },
      aiModelsList: [],
      aiModelsLoading: false,
      aiModelsMsg: "",
      aiModelsMode: "",
      settingsStatusMsg: "",
      settingsStatusType: "info",
      cacheStats: null,
      shortcutBindings: {},
      shortcutMapEditMode: false,
      shortcutDraftBindings: {},
      _shortcutCaptureTarget: "settings",
      recordingShortcutAction: "",
      exporting: false,
      renderCodec: "hevc_10bit",
      renderIncludeSubtitles: true,
      renderJob: null,
      _renderPollTimer: null,
      audioExportMode: "bus",
      audioExportFormat: "wav",
      audioExportSelectedKeys: [],
      audioExportRunning: false,
      audioExportStatus: "",
      audioExportError: false,
      srtExportSelectedKeys: [],
      srtExportRunning: false,
      srtExportStatus: "",
      srtExportError: false,
      _paneResizeRaf: 0,
      _resizeWaveTimer: 0,

      async init() {
        const savedTheme = localStorage.getItem("paoying_theme");
        if (savedTheme === "light" || savedTheme === "dark") this.theme = savedTheme;
        try {
          const savedFocusLine = localStorage.getItem("paoying_show_focus_line");
          if (savedFocusLine === "0") this.showFocusLine = false;
        } catch (_e) {}
        try {
          const savedGuides = JSON.parse(localStorage.getItem("paoying_monitor_guides") || "null");
          if (savedGuides && typeof savedGuides === "object") {
            this.monitorGuides = {
              rulers: Boolean(savedGuides.rulers),
              grid: Boolean(savedGuides.grid),
              safe: Boolean(savedGuides.safe),
            };
          }
          const savedCustomGuides = JSON.parse(localStorage.getItem("paoying_custom_monitor_guides") || "[]");
          if (Array.isArray(savedCustomGuides)) {
            this.customMonitorGuides = savedCustomGuides.filter(
              (g) => g && (g.axis === "h" || g.axis === "v") && Number.isFinite(Number(g.pct))
            );
          }
        } catch (_e) {}
        this._syncNativeMonitorGuides();
        this._loadShortcutBindings();

        window.paoyingMenuAction = (act) => this.handleNativeMenuAction(act);
        window.paoyingRenameProject = (name) => this.renameCurrentProject(name);
        window.paoyingTrackpadPinch = (mag, clientX, clientY) => this.handleTrackpadPinch(mag, clientX, clientY);
        window.paoyingUiZoomChanged = (pct) => {
          const z = Math.max(0.85, Math.min(1.5, Number(pct || 100) / 100));
          this.uiZoom = Math.round(z * 100) / 100;
          this.showToast(`界面文字与图标缩放：${Math.round(this.uiZoom * 100)}%`, "success");
        };

        if (this.isNativeApp) {
          callNativeBridge("getUiZoom").then((res) => {
            if (res && typeof res.zoom === "number") {
              this.uiZoom = Math.round(res.zoom * 100) / 100;
            }
          });
        } else {
          const savedZoom = Number(localStorage.getItem("paoying_browser_zoom") || "1");
          if (savedZoom >= 0.85 && savedZoom <= 1.5) {
            this.uiZoom = Math.round(savedZoom * 100) / 100;
            document.documentElement.style.zoom = String(this.uiZoom);
          }
        }

        await Promise.all([
          this.refreshKongyingStatus(),
          this.loadPresets(),
          this.loadTitlePresets(),
          this.refreshHistoryProjects(),
          this.checkAsrModelStatus(),
          this.refreshAgentStatus(),
          this.fetchOnlineFavorites(),
          this.loadStashItems(),
          this.fetchAiChatSessions(),
        ]);

        if (!this._boundsBridgeWired) {
          this._boundsBridgeWired = true;
          window.addEventListener("message", (ev) => {
            if (!ev || !ev.data) return;
            if (ev.data.type === "paoying-ready") {
              const active = this.activeWebcodeOverlay();
              const frame = this.$refs.webcodePreviewFrame;
              if (active && frame && frame.contentWindow && (!ev.data.clipId || ev.data.clipId === active.id)) {
                const t = this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime;
                try {
                  frame.contentWindow.postMessage({ type: "paoying-init", clipId: active.id }, "*");
                  if (active.style) frame.contentWindow.postMessage({ type: "paoying-style", style: active.style }, "*");
                  frame.contentWindow.postMessage(
                    { type: "paoying-seek", localSec: Math.max(0, t - active.start), durationSec: Math.max(0.2, active.end - active.start) },
                    "*"
                  );
                } catch (_e) {}
              }
            } else if (ev.data.type === "paoying-bounds") {
              const nx = Number(ev.data.x || 0);
              const ny = Number(ev.data.y || 0);
              const nw = Number(ev.data.w || 0);
              const nh = Number(ev.data.h || 0);
              if (nw < 8 || nh < 8 || (nw > 1440 && nh > 810)) return;
              const prev = this.activeWebcodeBounds;
              const cid = String(ev.data.clipId || "");
              if (
                prev &&
                prev.clipId === cid &&
                Math.abs(prev.x - nx) <= 1 &&
                Math.abs(prev.y - ny) <= 1 &&
                Math.abs(prev.w - nw) <= 1 &&
                Math.abs(prev.h - nh) <= 1
              ) {
                return;
              }
              this.activeWebcodeBounds = { clipId: cid, x: nx, y: ny, w: nw, h: nh };
            }
          });
        }

        // Keep macOS WKWebView text editing flag synchronized so Cmd+V / Cmd+Z work natively in inputs
        if (!this._focusSyncWired) {
          this._focusSyncWired = true;
          const updateEditFlag = () => {
            const ae = document.activeElement;
            const tag = (ae && ae.tagName ? ae.tagName : "").toUpperCase();
            const editing = Boolean(ae && (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ae.isContentEditable));
            callNativeBridge("setTextEditing", { editing });
          };
          document.addEventListener("focusin", updateEditFlag, true);
          document.addEventListener("focusout", () => setTimeout(updateEditFlag, 20), true);
          let _lastHasSel = false;
          document.addEventListener("selectionchange", () => {
            const hasSelection = Boolean(window.getSelection && String(window.getSelection().toString() || "").trim());
            if (hasSelection !== _lastHasSel) {
              _lastHasSel = hasSelection;
              callNativeBridge("setTextSelection", { hasSelection });
            }
          });
          window.addEventListener("resize", () => this._clampPipIntoViewport());
          window.addEventListener("blur", () => {
            if (this._dragState) this.onWindowMouseUp(null);
            this.onTimelineMouseLeave();
          });
        }

        // Reactive ResizeObservers for timeline viewport & exact video-frame overlay coordinates
        this.$nextTick(() => {
          const sc = this.$refs.timelineScroll;
          const measureViewport = () => {
            if (!sc) return;
            const vw = Math.max(200, sc.clientWidth - 156);
            this.timelineViewportW = vw;
            const mMin = this.minZoomPxPerSec();
            if (this.zoomPxPerSec < mMin) {
              this.zoomPxPerSec = mMin;
              if (!this._dragState) {
                clearTimeout(this._resizeWaveTimer);
                this._resizeWaveTimer = setTimeout(() => this.renderAllWaveforms(), 120);
              }
            }
            this._updateTimelineViewWindow(true);
            this._syncPlayheadDom();
          };
          measureViewport();
          if (sc && typeof ResizeObserver !== "undefined" && !this._timelineResizeObs) {
            this._timelineResizeObs = new ResizeObserver(measureViewport);
            this._timelineResizeObs.observe(sc);
          }

          const ms = this.$refs.monitorStage;
          this.updateMonitorFrameMetrics();
          if (ms && typeof ResizeObserver !== "undefined" && !this._monitorResizeObs) {
            this._monitorResizeObs = new ResizeObserver(() => this.updateMonitorFrameMetrics());
            this._monitorResizeObs.observe(ms);
          }
          const lts = this.$refs.leftLibTabStrip;
          this.checkLibTabsOverflow();
          if (lts && typeof ResizeObserver !== "undefined" && !this._libTabResizeObs) {
            this._libTabResizeObs = new ResizeObserver(() => this.checkLibTabsOverflow());
            this._libTabResizeObs.observe(lts);
          }
          this._syncPlayheadDom(this.currentTime);
        });

        setTimeout(() => { this.splashFading = true; }, 1150);
        setTimeout(() => { this.splashVisible = false; }, 1620);

        if (this.historyProjects.length > 0) {
          await this.openProject(this.historyProjects[0].project_id);
        } else {
          this.projectId = makeId("proj");
          this.syncNativeProjectTitle();
        }
        this.startVuLoop();
        this._initHoverTooltip();
      },

      _initHoverTooltip() {
        if (this._hoverTipBound) return;
        this._hoverTipBound = true;
        let tipTimer = 0;
        let activeEl = null;
        const hideTip = () => {
          clearTimeout(tipTimer);
          activeEl = null;
          const box = document.getElementById("paoying-hover-tip");
          if (box) box.style.opacity = "0";
        };
        const esc = (s) => String(s || "").replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
        document.addEventListener("mouseover", (ev) => {
          const el = ev.target && ev.target.closest ? ev.target.closest("[data-tip], [title]") : null;
          if (!el) { hideTip(); return; }
          if (el.hasAttribute("title")) {
            const t = el.getAttribute("title") || "";
            if (t) el.setAttribute("data-tip", t);
            el.removeAttribute("title");
          }
          const rawTip = (el.getAttribute("data-tip") || "").trim();
          if (!rawTip || el === activeEl) return;
          activeEl = el;
          clearTimeout(tipTimer);
          tipTimer = setTimeout(() => {
            const box = document.getElementById("paoying-hover-tip");
            if (!box || !document.body.contains(el)) return;
            const m = rawTip.match(/^(.*?)\s*[\[\(]([^\]\)]{1,18})[\]\)]\s*$/);
            if (m && m[1].trim()) {
              box.innerHTML = `<span>${esc(m[1].trim())}</span><span class="paoying-tip-kbd">${esc(m[2].trim())}</span>`;
            } else {
              box.innerHTML = `<span>${esc(rawTip)}</span>`;
            }
            box.style.left = "0px";
            box.style.top = "0px";
            box.style.opacity = "0";
            const rect = el.getBoundingClientRect();
            const bw = box.offsetWidth || 160;
            const bh = box.offsetHeight || 30;
            const vw = window.innerWidth || 1280;
            const vh = window.innerHeight || 800;
            const left = Math.max(10, Math.min(vw - bw - 10, rect.left + rect.width / 2 - bw / 2));
            let top = rect.bottom + 8;
            if (top + bh > vh - 10) top = Math.max(10, rect.top - bh - 8);
            box.style.left = `${Math.round(left)}px`;
            box.style.top = `${Math.round(top)}px`;
            box.style.opacity = "1";
          }, 160);
        }, true);
        document.addEventListener("mouseout", (ev) => {
          if (!activeEl) return;
          const rel = ev.relatedTarget;
          if (!rel || !activeEl.contains(rel)) hideTip();
        }, true);
        document.addEventListener("pointerdown", hideTip, true);
        document.addEventListener("keydown", hideTip, true);
        document.addEventListener("wheel", hideTip, { passive: true, capture: true });
      },

      _clampPipIntoViewport() {
        const vw = Math.max(480, window.innerWidth || 1280);
        const vh = Math.max(360, window.innerHeight || 800);
        const w = Math.max(260, Math.min(720, Number(this.pipPos?.w || 340), vw - 24));
        const ar = (this.videoWidth && this.videoHeight) ? (this.videoHeight / this.videoWidth) : (9 / 16);
        const h = Math.round(w * Math.min(1.8, Math.max(0.45, ar))) + 76;
        const maxX = Math.max(12, vw - w - 12);
        const maxY = Math.max(56, vh - h - 12);
        const x = Math.max(12, Math.min(maxX, Number(this.pipPos?.x ?? maxX)));
        const y = Math.max(56, Math.min(maxY, Number(this.pipPos?.y ?? maxY)));
        this.pipPos = { x, y, w };
      },

      _placePipBottomRightTimeline() {
        const sc = this.$refs.timelineScroll;
        const w = Math.max(260, Math.min(720, (this.pipPos && this.pipPos.w) ? this.pipPos.w : 340, (window.innerWidth || 1280) - 24));
        const ar = (this.videoWidth && this.videoHeight) ? (this.videoHeight / this.videoWidth) : (9 / 16);
        const h = Math.round(w * Math.min(1.8, Math.max(0.45, ar))) + 76;
        if (sc) {
          const rect = sc.getBoundingClientRect();
          if (rect.width > 200 && rect.height > 150) {
            this.pipPos = {
              x: Math.max(16, Math.round(rect.right - w - 16)),
              y: Math.max(64, Math.round(rect.bottom - h - 14)),
              w,
            };
            this._clampPipIntoViewport();
            this.pipInitialized = true;
            return;
          }
        }
        this.pipPos = {
          x: Math.max(16, window.innerWidth - w - 28),
          y: Math.max(84, window.innerHeight - h - 72),
          w,
        };
        this._clampPipIntoViewport();
        this.pipInitialized = true;
      },

      setMonitorLayoutMode(mode) {
        const next = (mode === this.monitorLayoutMode && mode !== "standard") ? "standard" : mode;
        this.monitorLayoutMode = next || "standard";
        if (this.monitorLayoutMode === "float") {
          if (!this.pipInitialized) this._placePipBottomRightTimeline();
          else this._clampPipIntoViewport();
        }
        this.$nextTick(() => {
          const sc = this.$refs.timelineScroll;
          if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
          const mMin = this.minZoomPxPerSec();
          if (this.zoomPxPerSec < mMin) this.zoomPxPerSec = mMin;
          this.updateMonitorFrameMetrics();
          this.renderAllWaveforms();
        });
      },

      resetWorkspace() {
        this.monitorLayoutMode = "standard";
        this.leftLibOpen = true;
        this.leftPaneWidthPx = 320;
        this.rightPaneWidthPx = 440;
        this.monitorHeightPx = 340;
        this.verticalPaneWidthPx = 300;
        this.inspectorView = "primary:ai";
        this.stashDrawerOpen = false;
        this.pipInitialized = false;
        this.circleEditActive = false;
        this.activeGuideDrag = null;
        this._placePipBottomRightTimeline();
        this.$nextTick(() => {
          const sc = this.$refs.timelineScroll;
          if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
          this.fitTimelineToWindow();
          this.updateMonitorFrameMetrics();
          this.renderAllWaveforms();
        });
        this.showToast("✅ 已重置工作区布局（三栏、监视器与时间线已归位）", "success");
      },

      updateMonitorFrameMetrics() {
        const stage = this.$refs.monitorStage;
        if (!stage) return;
        const sw = stage.clientWidth;
        const sh = stage.clientHeight;
        if (sw < 20 || sh < 20) return;
        const vid = this.$refs.refVideo;
        const nw = (vid && vid.videoWidth) || this.videoWidth || 1920;
        const nh = (vid && vid.videoHeight) || this.videoHeight || 1080;
        const ar = (nw > 0 && nh > 0) ? (nw / nh) : (16 / 9);
        let fw = sw;
        let fh = sw / ar;
        if (fh > sh) {
          fh = sh;
          fw = sh * ar;
        }
        fw = Math.max(40, Math.round(fw));
        fh = Math.max(24, Math.round(fh));
        if (Math.abs(fw - this.videoStageW) >= 1 || Math.abs(fh - this.videoStageH) >= 1) {
          this.videoStageW = fw;
          this.videoStageH = fh;
        }
      },

      monitorVideoFrameStyle() {
        return {
          width: (this.videoStageW || 640) + "px",
          height: (this.videoStageH || 360) + "px",
        };
      },

      videoStageScale() {
        return Math.max(0.08, (this.videoStageW || 640) / 1920);
      },

      startPipDrag(ev) {
        const floating = this.monitorLayoutMode === "float";
        if (!floating || ev.button !== 0) return;
        if (ev.target && ev.target.closest("button, input, select, textarea, a")) return;
        this._dragState = {
          type: "pip-move",
          startX: ev.clientX,
          startY: ev.clientY,
          origX: this.pipPos.x,
          origY: this.pipPos.y,
        };
      },

      startPipResize(ev) {
        const floating = this.monitorLayoutMode === "float";
        if (!floating || ev.button !== 0) return;
        ev.stopPropagation();
        this._dragState = {
          type: "pip-resize",
          startX: ev.clientX,
          startY: ev.clientY,
          origW: this.pipPos.w,
          origX: this.pipPos.x,
          origY: this.pipPos.y,
        };
      },

      uiZoomPct() {
        return Math.round(Number(this.uiZoom || 1) * 100);
      },

      async adjustUiZoom(delta) {
        const next = Math.round(Math.min(1.5, Math.max(0.85, Number(this.uiZoom || 1) + Number(delta || 0))) * 100) / 100;
        await this.applyUiZoomTarget(next);
      },

      async resetUiZoom() {
        await this.applyUiZoomTarget(1.0);
      },

      async applyUiZoomTarget(targetZoom) {
        const clamped = Math.round(Math.min(1.5, Math.max(0.85, Number(targetZoom || 1))) * 100) / 100;
        this.uiZoom = clamped;
        if (this.isNativeApp) {
          const res = await callNativeBridge("adjustUiZoom", { zoom: clamped });
          if (res && typeof res.zoom === "number") {
            this.uiZoom = Math.round(res.zoom * 100) / 100;
          }
        } else {
          localStorage.setItem("paoying_browser_zoom", String(clamped));
          document.documentElement.style.zoom = String(clamped);
        }
        this.showToast(`界面文字与图标缩放：${this.uiZoomPct()}%`, "success");
      },

      showToast(msg, type) {
        this.toastMsg = msg;
        this.toastType = type || "success";
        if (this._toastTimer) clearTimeout(this._toastTimer);
        const el = this.$refs.toastBanner;
        if (el && typeof el.showPopover === "function") {
          try { el.hidePopover(); } catch (_e) {}
          try { el.showPopover(); } catch (_e) {}
        }
        this._toastTimer = setTimeout(() => { this.closeToast(); }, 4200);
      },

      closeToast() {
        this.toastMsg = "";
        if (this._toastTimer) {
          clearTimeout(this._toastTimer);
          this._toastTimer = null;
        }
        const el = this.$refs.toastBanner;
        if (el && typeof el.hidePopover === "function") {
          try { el.hidePopover(); } catch (_e) {}
        }
      },

      syncNativeProjectTitle() {
        callNativeBridge("setProjectTitle", { title: this.projectName || "未命名包装工程" });
      },

      renameCurrentProject(name) {
        const clean = String(name || "").trim() || "未命名包装工程";
        if (clean === this.projectName) return;
        this.projectName = clean;
        this.syncNativeProjectTitle();
        this.scheduleAutoSave();
      },

      toggleTheme() {
        this.theme = this.theme === "dark" ? "light" : "dark";
        localStorage.setItem("paoying_theme", this.theme);
      },

      closeFloatingMenus() {
        this.openMenu = "";
        this.exportMenuOpen = false;
        this.toolMenuOpen = false;
        this.historyOpen = false;
        this.monitorProjOpen = false;
        this.ctxMenu.open = false;
      },

      onGlobalContextMenu(ev) {
        const tgt = ev && ev.target;
        const tag = (tgt && tgt.tagName ? tgt.tagName : "").toUpperCase();
        const isEditable = Boolean(tgt && (tag === "INPUT" || tag === "TEXTAREA" || tgt.isContentEditable));
        const isSelectableText = Boolean(
          (tgt && tgt.closest && tgt.closest(".ai-chat-selectable"))
          || (window.getSelection && String(window.getSelection().toString() || "").trim())
        );
        if (!isEditable && !isSelectableText) {
          ev.preventDefault();
        }
      },

      onHeaderMouseDown(ev) {
        if (ev.button !== 0) return;
        const interactive = ev.target && ev.target.closest("button, input, select, textarea, a, [role='button']");
        if (interactive) return;
        callNativeBridge("startWindowDrag");
      },

      onHeaderDblClick(ev) {
        const interactive = ev.target && ev.target.closest("button, input, select, textarea, a, [role='button']");
        if (interactive) return;
        callNativeBridge("toggleWindowZoom");
      },

      scrollTabs(el, deltaPx) {
        if (!el) return;
        el.scrollBy({ left: Number(deltaPx || 0), behavior: "smooth" });
      },

      checkLibTabsOverflow() {
        const el = this.$refs.leftLibTabStrip;
        this.libTabsOverflow = Boolean(el && el.scrollWidth > el.clientWidth + 4);
      },

      toggleShowFocusLine() {
        this.showFocusLine = !this.showFocusLine;
        try {
          localStorage.setItem("paoying_show_focus_line", this.showFocusLine ? "1" : "0");
        } catch (_e) {}
      },

      async openExternalUrl(url) {
        const nat = await callNativeBridge("openExternal", { url });
        if (nat && nat.ok) return;
        try {
          await safeFetchJson("/api/system/open-url", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ url }),
          });
        } catch (_e) {
          window.open(url, "_blank", "noopener,noreferrer");
        }
      },

      async checkAppUpdate() {
        try {
          const d = await safeFetchJson("/api/system/check-update");
          this.showToast(d.message || "已完成版本检查", "success");
          if (d.has_update && d.release_url && confirm(d.message + "\n是否前往 GitHub 下载新版？")) {
            this.openExternalUrl(d.release_url);
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "检查更新失败"), "error");
        }
      },

      handleNativeMenuAction(act) {
        if (act === "new_project") this.createNewProject();
        else if (act === "open_projects") this.openProjectsModal();
        else if (act === "undo") this.undo();
        else if (act === "redo") this.redo();
        else if (act === "copy_clip") this.copySelectedClip();
        else if (act === "paste_clip") this.pasteClipboardAtPlayhead();
        else if (act === "delete_selected") this.deleteSelectedItems();
        else if (act === "select_all_subs") this.selectAllActiveLaneSubtitles();
        else if (act === "add_blank_sub") this.addBlankSubtitleAtPlayhead();
        else if (act === "add_marker") this.addMarkerAtPlayhead();
        else if (act === "stash_selected") this.stashSelectedClip();
        else if (act === "toggle_disable_clip") this.toggleDisableSelectedClips();
        else if (act === "import_video") this.pickVideoFile();
        else if (act === "import_script") this.pickScriptFile();
        else if (act === "import_project_audio") this.pickProjectAudioAssets();
        else if (act === "import_srt") this.pickSrtFile();
        else if (act === "export_srt") this.openSrtExportModal();
        else if (act === "export_fcpxml") this.exportToFcp(false);
        else if (act === "export_render") this.openRenderModal();
        else if (act === "export_still") this.exportStillFrame();
        else if (act === "export_audio") this.openAudioExportModal();
        else if (act === "split_playhead") this.splitAtPlayhead();
        else if (act === "play_pause") this.togglePlay();
        else if (act === "shuttle_j") this.shuttleJ();
        else if (act === "shuttle_k") this.shuttleK();
        else if (act === "shuttle_l") this.shuttleL();
        else if (act === "step_prev") this.stepFrames(-1);
        else if (act === "step_next") this.stepFrames(1);
        else if (act === "seek_start") this.seekTo(0);
        else if (act === "range_in") this.setRangeInAtPlayhead();
        else if (act === "range_out") this.setRangeOutAtPlayhead();
        else if (act === "range_clear") this.clearRange();
        else if (act === "toggle_skim") this.toggleSkimming();
        else if (act === "toggle_snap") { this.snapEnabled = !this.snapEnabled; this.snapGuideSec = null; }
        else if (act === "toggle_follow") this.followPlayhead = !this.followPlayhead;
        else if (act === "fit_timeline") this.fitTimelineToWindow();
        else if (act === "zoom_in_tl") this.zoomTimelineBy(1.25);
        else if (act === "zoom_out_tl") this.zoomTimelineBy(0.8);
        else if (act === "reset_workspace") this.resetWorkspace();
        else if (act === "toggle_theme") this.toggleTheme();
        else if (act === "toggle_focus_line") this.toggleShowFocusLine();
        else if (act === "toggle_left_lib") this.toggleLeftLib();
        else if (act === "toggle_stash") this.toggleBottomDrawer("stash");
        else if (act === "open_settings") this.openSettingsModal();
        else if (act === "open_shortcuts") this.openShortcutsModal();
        else if (act === "open_about") { if (this.$refs.aboutDialog) this.$refs.aboutDialog.showModal(); }
        else if (act === "check_update") this.checkAppUpdate();
        else if (act === "clear_monitor_guides") this.clearAllMonitorGuides();
        else if (act === "reload_video") this.recoverVideoElement(true);
        else if (act.startsWith("tool:")) this.toolMode = act.slice(5);
        else if (act.startsWith("monitor_mode:")) this.setMonitorLayoutMode(act.slice(13));
        else if (act.startsWith("monitor_guide:")) this.toggleMonitorGuide(act.slice(14));
        else if (act === "lib:video") this.openLibrary("sticker_lib");
        else if (act.startsWith("lib:")) this.openLibrary(act.slice(4));
        else if (act.startsWith("tab:")) {
          const t = act.slice(4);
          this.inspectorView = t.includes(":") ? t : ("primary:" + t);
        }
      },

      // ----------------------------------------------------------------
      // Native macOS File Pickers (Zero-Copy POSIX Paths) + Browser Fallback
      // ----------------------------------------------------------------
      async pickVideoFile() {
        const nat = await callNativeBridge("pickVideo");
        if (nat && nat.path) {
          await this.mountLocalVideo(nat.path);
          return;
        }
        this.$refs.videoFileInput.click();
      },

      async onBrowserVideoSelected(ev) {
        const f = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        if (!f) return;
        const fd = new FormData();
        fd.append("file", f);
        const r = await fetch("/api/media/import-upload", { method: "POST", body: fd });
        const d = await r.json();
        if (d.ok && d.path) await this.mountLocalVideo(d.path);
      },

      async onDropFiles(ev) {
        const files = Array.from((ev.dataTransfer && ev.dataTransfer.files) || []);
        if (!files.length) return;
        const f = files[0];
        const ext = (f.name.split(".").pop() || "").toLowerCase();
        if (["mp4", "mov", "m4v", "webm"].includes(ext)) {
          const fd = new FormData();
          fd.append("file", f);
          const r = await fetch("/api/media/import-upload", { method: "POST", body: fd });
          const d = await r.json();
          if (d.ok && d.path) await this.mountLocalVideo(d.path);
        } else if (["txt", "md", "docx"].includes(ext)) {
          await this._uploadScriptFile(f);
        } else if (ext === "srt") {
          const txt = await f.text();
          await this._importSrtContent(txt);
        }
      },

      async mountLocalVideo(path) {
        try {
          const d = await safeFetchJson("/api/media/probe", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path }),
          });
          this.videoPath = d.path;
          this.videoUrl = d.stream_url;
          this.videoFilename = d.filename;
          this.videoWidth = d.width;
          this.videoHeight = d.height;
          this.fps = d.fps || 30;
          this.duration = d.duration || 0;
          this.deliveryMode = d.delivery || this.deliveryMode;
          this.videoRecovering = false;
          if (this.projectName === "未命名包装工程" && d.filename) {
            this.projectName = d.filename.replace(/\.[^.]+$/, "");
            this.syncNativeProjectTitle();
          }
          this.currentTime = 0;
          _live.playSec = 0;
          await this.$nextTick();
          this.updateMonitorFrameMetrics();
          this.fitTimelineToWindow();
          this._syncPlayheadDom(0);
          await this.loadReferenceWaveform(d.path);
          this.scheduleAutoSave();
        } catch (err) {
          alert(formatFriendlyError(err, "视频解析失败"));
        }
      },

      async loadReferenceWaveform(path) {
        this.waveformLoading = true;
        try {
          const d = await safeFetchJson("/api/media/waveform", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ path, bins: 4000 }),
          });
          if (d.ok) {
            this.refWaveform = d.peaks || [];
            _live.vuPeaks = (Array.isArray(d.vu_peaks) && d.vu_peaks.length) ? d.vu_peaks : (d.peaks || []);
            _live.vuHopSec = Number(d.vu_hop_sec || 0.02);
            _live.refHiPeaks = this._decodeB64Uint8(d.hires_peaks_b64 || "");
            _live.refHiHz = Number(d.hires_hz || 100);
            this.speechSegments = d.speech_segments || [];
            let healedDuck = false;
            for (const c of this.clips) {
              if (c.duck_enabled && c.duck_v !== 2 && c.stream_url && _clipLoudnessCache.has(c.stream_url)) {
                this._applySpeechDuckToClip(c);
                healedDuck = true;
              }
            }
            if (healedDuck) this.syncClipAudioPlayback(true);
            this.renderAllWaveforms();
          }
        } catch (_e) {
        } finally {
          this.waveformLoading = false;
        }
      },

      _decodeB64Uint8(b64) {
        if (!b64 || typeof atob !== "function") return null;
        try {
          const bin = atob(b64);
          const arr = new Uint8Array(bin.length);
          for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
          return arr;
        } catch (_e) {
          return null;
        }
      },

      async _ensureClipHiresPeaks(clip) {
        if (!clip) return null;
        const key = clip.mac_path || (clip.audio_id ? `id:${clip.audio_id}` : clip.stream_url || clip.clip_id);
        if (!key) return null;
        const existing = _live.clipHiPeaks.get(key);
        if (existing) return existing;
        _live.clipHiPeaks.set(key, { loading: true, peaks: null, hz: 100 });
        try {
          const qs = new URLSearchParams();
          if (clip.mac_path) qs.set("path", clip.mac_path);
          else if (clip.audio_id) qs.set("audio_id", String(clip.audio_id));
          else return null;
          const d = await safeFetchJson("/api/audio/hires-peaks?" + qs.toString());
          if (d.ok && d.hires_peaks_b64) {
            const peaks = this._decodeB64Uint8(d.hires_peaks_b64);
            const rec = { loading: false, peaks, hz: Number(d.hires_hz || 100), duration: Number(d.duration || 0) };
            _live.clipHiPeaks.set(key, rec);
            this.renderAllWaveforms();
            return rec;
          }
        } catch (_e) {}
        _live.clipHiPeaks.set(key, { loading: false, peaks: null, hz: 100 });
        return null;
      },

      async pickScriptFile() {
        const nat = await callNativeBridge("pickScript");
        if (nat && nat.path) {
          try {
            const d = await safeFetchJson("/api/subtitles/parse-script?path=" + encodeURIComponent(nat.path), { method: "POST" });
            if (d.ok) {
              this.scriptText = d.text || "";
              this.scriptFilename = nat.name || d.filename || nat.path.split("/").pop() || "逐字稿";
              this.scriptPath = nat.path;
              this.showToast(`✅ 已导入逐字稿：${this.scriptFilename}（${this.scriptText.length} 字）`, "success");
              this.scheduleAutoSave();
            }
          } catch (err) {
            alert(formatFriendlyError(err, "逐字稿解析失败"));
          }
          return;
        }
        this.$refs.scriptFileInput.click();
      },

      async onBrowserScriptSelected(ev) {
        const f = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        if (f) await this._uploadScriptFile(f);
      },

      async _uploadScriptFile(f) {
        try {
          const fd = new FormData();
          fd.append("file", f);
          const d = await safeFetchJson("/api/subtitles/parse-script", { method: "POST", body: fd });
          if (d.ok) {
            this.scriptText = d.text || "";
            this.scriptFilename = f.name || d.filename || "逐字稿";
            this.scriptPath = "";
            this.showToast(`✅ 已导入逐字稿：${this.scriptFilename}（${this.scriptText.length} 字）`, "success");
            this.scheduleAutoSave();
          }
        } catch (err) {
          alert(formatFriendlyError(err, "逐字稿解析失败"));
        }
      },

      clearLoadedScript() {
        this.scriptText = "";
        this.scriptFilename = "";
        this.scriptPath = "";
        this.scheduleAutoSave();
      },

      async pickSrtFile() {
        const nat = await callNativeBridge("pickSrt");
        if (nat && nat.content) {
          await this._importSrtContent(nat.content);
          return;
        }
        this.$refs.srtFileInput.click();
      },

      async onBrowserSrtSelected(ev) {
        const f = ev.target.files && ev.target.files[0];
        ev.target.value = "";
        if (f) await this._importSrtContent(await f.text());
      },

      async _importSrtContent(srtText) {
        const r = await fetch("/api/subtitles/import-srt", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            srt_text: srtText,
            script_text: this.scriptText,
            video_path: this.videoPath,
            fps: this.fps,
            calibrate: Boolean(this.videoPath),
          }),
        });
        const d = await r.json();
        if (d.ok) {
          this.subtitles = d.cues || [];
          this.inspectorView = "primary:subtitle";
          this.scheduleAutoSave();
        }
      },

      async pickAudioFiles() {
        this._audioPickMode = "vault";
        const nat = await callNativeBridge("pickAudio");
        if (nat && Array.isArray(nat.paths) && nat.paths.length > 0) {
          await fetch("/api/audio/import-paths", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ paths: nat.paths }),
          });
          await this.fetchAudioLibrary();
          return;
        }
        if (!this.isNativeApp) {
          this.$refs.extAudioInput.click();
        }
      },

      async pickProjectAudioAssets() {
        this._audioPickMode = "project";
        const nat = await callNativeBridge("pickAudio");
        if (nat && Array.isArray(nat.paths) && nat.paths.length > 0) {
          this._audioPickMode = "vault";
          try {
            const d = await safeFetchJson("/api/packaging/project-audio-import", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ project_id: this.projectId || "default", paths: nat.paths }),
            });
            const added = Array.isArray(d.items) ? d.items : [];
            if (added.length > 0) {
              const seen = new Set(this.mountedAudioAssets.map((x) => x.symlink_path || x.mac_path));
              for (const item of added) {
                const k = item.symlink_path || item.mac_path;
                if (!seen.has(k)) {
                  seen.add(k);
                  this.mountedAudioAssets.push(item);
                }
              }
              this.scheduleAutoSave();
              this.showToast(`✅ 已挂载 ${added.length} 条本地音频（保留原文件名，未写入智能音频库）`, "success");
            }
          } catch (err) {
            this.showToast(formatFriendlyError(err, "挂载本地音频失败"), "error");
          }
          return;
        }
        if (!this.isNativeApp) {
          this.$refs.extAudioInput.click();
        } else {
          this._audioPickMode = "vault";
        }
      },

      insertProjectAudioAsset(pa) {
        if (!pa) return;
        const dur = Math.max(0.5, Number(pa.duration || 5.0));
        this.insertVaultAudioAtPlayhead({
          id: 0,
          title_cn: pa.filename || "本地音频",
          filename: pa.filename || "本地音频",
          duration: dur,
          stream_url: pa.stream_url || "",
          mac_path: pa.mac_path || pa.source_path || "",
          waveform_peaks: Array.isArray(pa.waveform_peaks) ? pa.waveform_peaks : [],
          audio_kind: dur > 15 ? "music" : "sfx",
        });
      },

      async removeProjectAudioAsset(pa) {
        if (!pa) return;
        try {
          if (pa.symlink_path) {
            await safeFetchJson("/api/packaging/project-audio-link", {
              method: "DELETE",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ symlink_path: pa.symlink_path }),
            });
          }
          this.mountedAudioAssets = this.mountedAudioAssets.filter(
            (x) => (x.symlink_path || x.id) !== (pa.symlink_path || pa.id)
          );
          if (this.previewAudioKey === ("pa_" + (pa.id || pa.filename))) {
            const p = this.$refs.previewAudioPlayer;
            if (p) p.pause();
            this.previewAudioKey = "";
          }
          this.scheduleAutoSave();
        } catch (err) {
          this.showToast(formatFriendlyError(err, "移除音频软链接失败"), "error");
        }
      },

      async onBrowserAudioSelected(ev) {
        const mode = this._audioPickMode || "vault";
        this._audioPickMode = "vault";
        const files = Array.from(ev.target.files || []);
        ev.target.value = "";
        const uploadedPaths = [];
        for (const f of files) {
          const fd = new FormData();
          fd.append("file", f);
          const r = await fetch("/api/media/import-upload", { method: "POST", body: fd });
          const d = await r.json();
          if (d.ok && d.path) {
            uploadedPaths.push(d.path);
          }
        }
        if (!uploadedPaths.length) return;
        if (mode === "project") {
          try {
            const d = await safeFetchJson("/api/packaging/project-audio-import", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ project_id: this.projectId || "default", paths: uploadedPaths }),
            });
            const added = Array.isArray(d.items) ? d.items : [];
            const seen = new Set(this.mountedAudioAssets.map((x) => x.symlink_path || x.mac_path));
            for (const item of added) {
              const k = item.symlink_path || item.mac_path;
              if (!seen.has(k)) {
                seen.add(k);
                this.mountedAudioAssets.push(item);
              }
            }
            this.scheduleAutoSave();
          } catch (err) {
            this.showToast(formatFriendlyError(err, "挂载本地音频失败"), "error");
          }
          return;
        }
        await fetch("/api/audio/import-paths", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ paths: uploadedPaths }),
        });
        await this.fetchAudioLibrary();
      },

      // ----------------------------------------------------------------
      // Video Playback & Web Audio Stereo VU Metering
      // ----------------------------------------------------------------
      ensureAudioGraph() {
        if (this._audioCtx) return;
        const AC = window.AudioContext || window.webkitAudioContext;
        if (!AC) return;
        const ctx = new AC();
        const master = ctx.createGain();
        const splitter = ctx.createChannelSplitter(2);
        const anL = ctx.createAnalyser();
        const anR = ctx.createAnalyser();
        anL.fftSize = 1024;
        anR.fftSize = 1024;

        master.connect(splitter);
        splitter.connect(anL, 0);
        splitter.connect(anR, 1);
        master.connect(ctx.destination);

        this._audioCtx = ctx;
        this._masterGain = master;
        this._splitter = splitter;
        this._analyserL = anL;
        this._analyserR = anR;
        // Keep <video> detached from MediaElementAudioSourceNode so WKWebView/AVFoundation seek buffers never echo or lag lip-sync
        this.syncMixerGains();
      },

      _resetPlaybackClockAnchor(sec) {
        const s = Number(sec || 0);
        _live.vidLastRawSec = -1;
        _live.vidAnchorSec = Number.isFinite(s) ? Math.max(0, s) : 0;
        _live.vidAnchorMs = performance.now();
        _live.lastStageSubIdByLane = {};
        _live.lastStageSubRichByLane = {};
        _live.stageSubDomCache = {};
        _live.subCursorByLane = {};
      },

      _ensureVideoFrameCallback(vid) {
        // Keep vid.currentTime (AVFoundation continuous audio master clock) as the single clock source.
        // Do NOT overwrite _live.vidAnchorSec with discrete meta.mediaTime frames (avoids 20-40ms clock ping-pong).
        if (!vid || typeof vid.requestVideoFrameCallback !== "function") return;
        if (_live.rvfcVideo === vid) return;
        _live.rvfcVideo = vid;
      },

      onVideoLoadedMetadata() {
        const vid = this.$refs.refVideo;
        if (!vid) return;
        if (vid.videoWidth > 0 && vid.videoHeight > 0) {
          this.videoWidth = vid.videoWidth;
          this.videoHeight = vid.videoHeight;
        }
        if (vid.duration && !this.duration) this.duration = vid.duration;
        this.videoRecovering = false;
        _live.lastVidMuted = null;
        _live.lastVidVol = -1;
        this._resetPlaybackClockAnchor(vid.currentTime || this.currentTime || 0);
        this._ensureVideoFrameCallback(vid);
        this.$nextTick(() => this.updateMonitorFrameMetrics());
        this.syncWebcodeOverlayFrame();
        this.syncBrollOverlayFrame(this.currentTime);
      },

      onVideoSeeked() {
        const vid = this.$refs.refVideo;
        if (vid && !this.isPlaying) {
          this._resetPlaybackClockAnchor(vid.currentTime || _live.playSec || 0);
        } else if (vid) {
          _live.vidLastRawSec = Number(vid.currentTime || 0);
          _live.vidAnchorSec = _live.vidLastRawSec;
          _live.vidAnchorMs = performance.now();
        }
        if (this._pendingSkimSec !== null && vid && !this.isPlaying && (_live.skimmerVisible || this.skimmerVisible)) {
          const target = this._pendingSkimSec;
          this._pendingSkimSec = null;
          if (Math.abs(vid.currentTime - target) > 0.03) {
            _live.lastSkimSeekAt = performance.now();
            try { vid.currentTime = target; } catch (_e) {}
          }
        }
      },

      onVideoStalled() {
        if (this.videoUrl && !this.isPlaying) {
          this.recoverVideoElement(false);
        }
      },

      onVideoError() {
        if (this.videoUrl) {
          this.recoverVideoElement(true);
        }
      },

      recoverVideoElement(forceReload) {
        const vid = this.$refs.refVideo;
        if (!vid || !this.videoUrl) return;
        const restoreTime = this.currentTime || 0;
        if (!forceReload && vid.readyState >= 2) {
          this.videoRecovering = false;
          return;
        }
        this.videoRecovering = true;
        _live.lastVidMuted = null;
        _live.lastVidVol = -1;
        const onReady = () => {
          try {
            if (Math.abs(vid.currentTime - restoreTime) > 0.08) {
              vid.currentTime = restoreTime;
            }
          } catch (_e) {}
          this.videoRecovering = false;
          vid.removeEventListener("loadeddata", onReady);
          vid.removeEventListener("canplay", onReady);
        };
        vid.addEventListener("loadeddata", onReady);
        vid.addEventListener("canplay", onReady);
        try {
          vid.load();
        } catch (_e) {
          this.videoRecovering = false;
        }
      },

      onVideoEnded() {
        const effDur = this.effectiveDuration();
        const vidDur = (this.$refs.refVideo && this.$refs.refVideo.duration) || this.duration || 0;
        if (this.isPlaying && effDur > vidDur + 0.15) {
          // Smoothly continue timeline tail clock past video end for title/VibeCode/BGM tails
          this._tailPlayActive = true;
          this._tailLastFrameMs = performance.now();
          this.currentTime = Math.max(this.currentTime, vidDur);
        } else {
          this.isPlaying = false;
          this._tailPlayActive = false;
          this.stopAllClipAudioNodes();
        }
      },

      _waitVideoSeeked(vid, timeoutMs, expectedSec) {
        return new Promise((resolve) => {
          if (!vid) {
            resolve();
            return;
          }
          const needsWait = vid.seeking || (expectedSec !== undefined && Math.abs((vid.currentTime || 0) - expectedSec) > 0.015);
          if (!needsWait) {
            resolve();
            return;
          }
          let done = false;
          let retried = false;
          let timer = null;
          const finish = () => {
            if (done) return;
            done = true;
            if (timer) clearTimeout(timer);
            vid.removeEventListener("seeked", onSeeked);
            resolve();
          };
          const onSeeked = () => {
            if (expectedSec !== undefined && !retried && Math.abs((vid.currentTime || 0) - expectedSec) > 0.05) {
              retried = true;
              try { vid.currentTime = expectedSec; } catch (_e) { finish(); }
              return;
            }
            finish();
          };
          vid.addEventListener("seeked", onSeeked);
          timer = setTimeout(finish, timeoutMs || 280);
        });
      },

      async togglePlay() {
        const vid = this.$refs.refVideo;
        const effDur = this.effectiveDuration();
        if (!this.videoUrl && effDur <= 0) return;
        this.ensureAudioGraph();
        if (this._audioCtx && this._audioCtx.state === "suspended") {
          await this._audioCtx.resume();
        }
        if (this.isPlaying) {
          this._playReqToken += 1;
          const wasReverse = Boolean(this._reverseShuttleActive);
          this._reverseShuttleActive = false;
          this.playbackSpeed = 1;
          this._tailPlayActive = false;
          if (vid) {
            try { vid.pause(); } catch (_e) {}
            try { vid.playbackRate = 1; } catch (_e) {}
          }
          const bvPause = this.$refs.brollVideo;
          if (bvPause && !bvPause.paused) { try { bvPause.pause(); } catch (_e) {} }
          this.isPlaying = false;
          if (!wasReverse && vid && this.videoUrl && vid.currentTime <= (vid.duration || this.duration || 0) + 0.05) {
            _live.playSec = vid.currentTime || _live.playSec;
          }
          this.currentTime = _live.playSec;
          this._resetPlaybackClockAnchor(_live.playSec);
          this._syncPlayheadDom(_live.playSec);
          this._syncLiveSubtitleDom(_live.playSec);
          if (!this.followPlayhead) {
            this._scrollPlayheadIntoCenter(_live.playSec);
          }
          this.syncBrollOverlayFrame(_live.playSec);
          this.stopAllClipAudioNodes();
          return;
        }

        // Final Cut behavior: if skimmer is currently visible over the timeline, playback begins at skimmer position
        this._reverseShuttleActive = false;
        if (this.playbackSpeed <= 0) this.playbackSpeed = 1;
        let targetSec = _live.playSec || this.currentTime;
        if (this.skimmingEnabled && (_live.skimmerVisible || this.skimmerVisible)) {
          targetSec = Math.max(0, Math.min(effDur, Number(_live.skimmerSec || this.skimmerSec || 0)));
          _live.playSec = targetSec;
          this.currentTime = targetSec;
          this._syncPlayheadDom(targetSec);
        }

        const myToken = ++this._playReqToken;
        this._pendingSkimSec = null;
        this.stopAllClipAudioNodes();

        const vidDur = (vid && Number.isFinite(vid.duration) && vid.duration > 0) ? vid.duration : Number(this.duration || 0);
        if (vid && this.videoUrl && (vidDur <= 0 || targetSec < vidDur - 0.03)) {
          this._tailPlayActive = false;
          if (vid.readyState === 0) {
            this.recoverVideoElement(true);
          }
          try { vid.pause(); } catch (_e) {}
          if (vid.seeking || Math.abs((vid.currentTime || 0) - targetSec) > 0.005) {
            try { vid.currentTime = Math.max(0, targetSec); } catch (_e) {}
            await this._waitVideoSeeked(vid, 280, targetSec);
          }
          if (myToken !== this._playReqToken) return;
          this.syncMixerGains();
          try { vid.playbackRate = Math.max(0.25, Number(this.playbackSpeed || 1)); } catch (_e) {}
          this._ensureVideoFrameCallback(vid);
          await vid.play().catch(() => {});
          if (myToken !== this._playReqToken) {
            try { vid.pause(); } catch (_e) {}
            return;
          }
          // Anchor clock AFTER AVPlayer actually starts so startup latency is never baked in
          const actualStart = Number.isFinite(vid.currentTime) ? vid.currentTime : targetSec;
          _live.playSec = actualStart;
          this._resetPlaybackClockAnchor(actualStart);
        } else {
          if (vid) try { vid.pause(); } catch (_e) {}
          this._tailPlayActive = true;
          this._tailLastFrameMs = performance.now();
          this._resetPlaybackClockAnchor(targetSec);
        }

        this.isPlaying = true;
        this._syncLiveSubtitleDom(_live.playSec);
        this.syncBrollOverlayFrame(_live.playSec);
        this.syncClipAudioPlayback(true);
      },

      shuttleK() {
        if (this.isPlaying) {
          this.togglePlay();
        } else {
          this._reverseShuttleActive = false;
          this.playbackSpeed = 1;
        }
      },

      async shuttleL() {
        const effDur = this.effectiveDuration();
        if (!this.videoUrl && effDur <= 0) return;
        if (!this.isPlaying) {
          this._reverseShuttleActive = false;
          this.playbackSpeed = 1;
          await this.togglePlay();
          return;
        }
        if (this._reverseShuttleActive || this.playbackSpeed < 1) {
          this._reverseShuttleActive = false;
          this.playbackSpeed = 1;
          const vid = this.$refs.refVideo;
          const curSec = Math.max(0, Math.min(effDur, _live.playSec || this.currentTime));
          const vidDur = (vid && Number.isFinite(vid.duration) && vid.duration > 0) ? vid.duration : Number(this.duration || 0);
          if (vid && this.videoUrl && (vidDur <= 0 || curSec < vidDur - 0.03)) {
            this._tailPlayActive = false;
            try { vid.currentTime = curSec; } catch (_e) {}
            try { vid.playbackRate = 1; } catch (_e) {}
            this._resetPlaybackClockAnchor(curSec);
            this.syncMixerGains();
            vid.play().catch(() => {});
          } else {
            this._tailPlayActive = true;
            this._tailLastFrameMs = performance.now();
          }
          this.syncClipAudioPlayback(true);
          return;
        }
        const ladder = [1, 2, 4, 8];
        const idx = ladder.indexOf(Number(this.playbackSpeed || 1));
        this.playbackSpeed = ladder[Math.min(ladder.length - 1, idx >= 0 ? idx + 1 : 1)];
        const vid = this.$refs.refVideo;
        if (vid && this.videoUrl) {
          try { vid.playbackRate = this.playbackSpeed; } catch (_e) {}
        }
        this.syncClipAudioPlayback(true);
      },

      async shuttleJ() {
        const effDur = this.effectiveDuration();
        if (!this.videoUrl && effDur <= 0) return;
        this.ensureAudioGraph();
        if (this._audioCtx && this._audioCtx.state === "suspended") {
          await this._audioCtx.resume();
        }
        if (!this.isPlaying || !this._reverseShuttleActive || this.playbackSpeed > 0) {
          this.playbackSpeed = -1;
        } else {
          const revLadder = [-1, -2, -4, -8];
          const idx = revLadder.indexOf(Number(this.playbackSpeed || -1));
          this.playbackSpeed = revLadder[Math.min(revLadder.length - 1, idx >= 0 ? idx + 1 : 1)];
        }
        this._playReqToken += 1;
        this._pendingSkimSec = null;
        this._tailPlayActive = false;
        this._reverseShuttleActive = true;
        this._reverseLastMs = performance.now();
        this._lastReverseVideoSeekMs = 0;
        const vid = this.$refs.refVideo;
        if (vid) { try { vid.pause(); vid.playbackRate = 1; } catch (_e) {} }
        const bvPause = this.$refs.brollVideo;
        if (bvPause && !bvPause.paused) { try { bvPause.pause(); } catch (_e) {} }
        this.stopAllClipAudioNodes();
        if ((_live.playSec || this.currentTime) <= 0.005) {
          _live.playSec = 0;
          this.currentTime = 0;
          this._reverseShuttleActive = false;
          this.playbackSpeed = 1;
          this.isPlaying = false;
          this._syncPlayheadDom(0);
          return;
        }
        this.isPlaying = true;
      },

      seekTo(sec) {
        this._reverseShuttleActive = false;
        if (!this.isPlaying) this.playbackSpeed = 1;
        const effDur = this.effectiveDuration();
        const t = Math.max(0, Math.min(effDur, Number(sec || 0)));
        _live.playSec = t;
        this.currentTime = t;
        this._resetPlaybackClockAnchor(t);
        this._syncPlayheadDom(t);
        this._syncLiveSubtitleDom(t);
        this._pendingSkimSec = null;
        const vid = this.$refs.refVideo;
        if (vid && this.videoUrl) {
          const vidDur = (Number.isFinite(vid.duration) && vid.duration > 0) ? vid.duration : Number(this.duration || 0);
          if (t < vidDur - 0.02 || vidDur <= 0) {
            if (this.isPlaying && this._tailPlayActive) {
              this._tailPlayActive = false;
              vid.play().catch(() => {});
            }
            if (vid.readyState === 0) {
              this.recoverVideoElement(true);
            } else if (Math.abs(vid.currentTime - t) > 0.005) {
              try { vid.currentTime = t; } catch (_e) {}
            }
          } else {
            try { vid.pause(); } catch (_e) {}
            if (this.isPlaying) {
              this._tailPlayActive = true;
              this._tailLastFrameMs = performance.now();
            }
          }
        }
        if (this.isPlaying) {
          this.syncClipAudioPlayback(true);
        }
        this.syncWebcodeOverlayFrame();
        this.syncBrollOverlayFrame(t);
      },

      stepFrames(delta) {
        const f = Math.max(1, Number(this.fps || 30));
        const skimActive = this.skimmingEnabled && (_live.skimmerVisible || this.skimmerVisible);
        const base = (skimActive && Number.isFinite(_live.skimmerSec)) ? _live.skimmerSec : this.currentTime;
        const curIdx = Math.round(base * f);
        const nextIdx = Math.max(0, curIdx + Number(delta || 1));
        const nextSec = Math.min(this.effectiveDuration(), round3(nextIdx / f));
        this.seekTo(nextSec);
        if (skimActive) {
          _live.skimmerSec = nextSec;
          this.skimmerSec = nextSec;
          this.skimmerPx = this.secToPx(nextSec);
          this._syncSkimmerDom(true, nextSec);
        }
      },

      isTrackAudible(key) {
        const hasSolo = Object.values(this.soloTracks || {}).some(Boolean);
        if (hasSolo) return Boolean(this.soloTracks && this.soloTracks[key]);
        const globalMuted = key === "ref"
          ? Boolean(this.refAudioMuted)
          : (key.startsWith("bgm:") ? Boolean(this.bgmMuted) : (key.startsWith("sfx:") ? Boolean(this.sfxMuted) : false));
        return !(this.mutedTracks && this.mutedTracks[key]) && !globalMuted;
      },

      toggleTrackMute(key) {
        const next = !(this.mutedTracks && this.mutedTracks[key]);
        this.mutedTracks = { ...(this.mutedTracks || {}), [key]: next };
        this.syncMixerGains();
        this._lastClipAudioSyncAt = 0;
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      toggleTrackSolo(key) {
        const next = !(this.soloTracks && this.soloTracks[key]);
        this.soloTracks = { ...(this.soloTracks || {}), [key]: next };
        this.syncMixerGains();
        this._lastClipAudioSyncAt = 0;
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      syncMixerGains() {
        const vid = this.$refs.refVideo;
        if (!vid) return;
        let db = Number(this.refAudioDb || 0);
        if (Array.isArray(this.refKeyframes) && this.refKeyframes.length > 0) {
          const curSec = this.isPlaying ? _live.playSec : this.currentTime;
          db = evalKeyframesDb(this.refKeyframes, curSec, db);
        }
        const audible = this.isTrackAudible("ref");
        const nextMuted = !audible;
        const nextVol = !audible ? 0 : Math.max(0, Math.min(1, dbToGain(db)));
        if (_live.lastVidMuted !== nextMuted) {
          _live.lastVidMuted = nextMuted;
          vid.muted = nextMuted;
        }
        if (Math.abs(Number(_live.lastVidVol) - nextVol) > 0.002) {
          _live.lastVidVol = nextVol;
          vid.volume = nextVol;
        }
      },

      _measureAudioBufferLoudness(buf) {
        if (!buf || !buf.length) return { rmsDb: -18, peakDb: -6 };
        const ch = buf.getChannelData(0);
        const len = ch.length;
        const stride = Math.max(1, Math.floor(len / 40000));
        let sumSq = 0;
        let cnt = 0;
        let peak = 0;
        for (let i = 0; i < len; i += stride) {
          const s = Math.abs(ch[i]);
          if (s > peak) peak = s;
          sumSq += s * s;
          cnt += 1;
        }
        const rms = cnt > 0 ? Math.sqrt(sumSq / cnt) : 0;
        const rmsDb = rms <= 0.00025 ? -72 : Math.max(-72, Math.min(0, 20 * Math.log10(rms)));
        const peakDb = peak <= 0.00025 ? -72 : Math.max(-72, Math.min(0, 20 * Math.log10(peak)));
        return { rmsDb, peakDb };
      },

      _preloadClipAudioBuffer(clip) {
        if (!clip || !clip.stream_url || !this._audioCtx) return Promise.resolve(null);
        const url = clip.stream_url;
        if (_audioBufCache.has(url)) return _audioBufCache.get(url);
        const p = fetch(url)
          .then((r) => (r.ok ? r.arrayBuffer() : null))
          .then((ab) => (ab && this._audioCtx ? this._audioCtx.decodeAudioData(ab) : null))
          .then((buf) => {
            if (buf && buf.duration > 0) {
              _clipLoudnessCache.set(url, this._measureAudioBufferLoudness(buf));
              const hasRefPeaks = Boolean((_live.refHiPeaks && _live.refHiPeaks.length) || (this.refWaveform && this.refWaveform.length));
              let healedDuck = false;
              for (const c of this.clips) {
                if (c.stream_url === url) {
                  c.asset_duration = round3(buf.duration);
                  if (Number(c.duration_sec || 0) > buf.duration && (!c.asset_duration || Number(c.duration_sec) === 5.0)) {
                    c.duration_sec = round3(buf.duration);
                  }
                  if (hasRefPeaks && c.duck_enabled && c.duck_v !== 2) {
                    this._applySpeechDuckToClip(c);
                    healedDuck = true;
                  }
                }
              }
              if (healedDuck) this.syncClipAudioPlayback(true);
            }
            return buf;
          })
          .catch(() => null);
        _audioBufCache.set(url, p);
        return p;
      },

      _evalClipFadeGain(clip, localSec) {
        const dur = Math.max(0.05, Number(clip.duration_sec || 0.05));
        const fi = Math.min(dur * 0.45, Math.max(0, Number(clip.fade_in || 0)));
        const fo = Math.min(dur * 0.45, Math.max(0, Number(clip.fade_out || 0)));
        let mult = 1;
        if (fi > 0.02 && localSec < fi) {
          mult *= Math.pow(Math.max(0, localSec / fi), 1.6);
        }
        if (fo > 0.02 && localSec > dur - fo) {
          mult *= Math.pow(Math.max(0, (dur - localSec) / fo), 1.6);
        }
        return mult;
      },

      syncClipAudioPlayback(forceResync) {
        if (!this._audioCtx || !this._masterGain) return;
        if (this.clips.length === 0 && _activeBufNodes.size === 0) return;
        if (this._reverseShuttleActive) {
          for (const cid of Array.from(_activeBufNodes.keys())) {
            this._stopBufferNode(cid);
          }
          return;
        }
        const nowMs = performance.now();
        if (!forceResync && nowMs - this._lastClipAudioSyncAt < 38) return;
        this._lastClipAudioSyncAt = nowMs;

        const rate = Math.max(0.25, Number(this.playbackSpeed || 1));
        const nowTime = this.isPlaying ? _live.playSec : this.currentTime;
        const activeIds = new Set();

        for (const clip of this.clips) {
          const start = Number(clip.start_sec || 0);
          const dur = Number(clip.duration_sec || 0);
          const end = start + dur;
          if (nowTime < start || nowTime >= end) continue;
          const trackKey = clip.track + ":" + Number(clip.lane || 0);
          if (clip.disabled || clip.muted || !this.isTrackAudible(trackKey)) continue;
          if (!clip.stream_url) continue;

          activeIds.add(clip.clip_id);
          const localSec = nowTime - start;
          const mediaOffset = Math.max(0, Number(clip.trim_start_sec || 0) + localSec);

          const masterOffset = clip.track === "sfx" ? this.masterSfxDb : this.masterBgmDb;
          const dbVal = evalKeyframesDb(clip.keyframes, localSec, clip.gain_db) + Number(masterOffset || 0);
          const gainLin = dbToGain(dbVal) * this._evalClipFadeGain(clip, localSec);
          const panNorm = Math.max(-1, Math.min(1, this.evalAudioPan(clip, localSec) / 100));

          const bufPromise = _audioBufCache.get(clip.stream_url);
          let nodeEntry = _activeBufNodes.get(clip.clip_id);

          if (!bufPromise) {
            this._preloadClipAudioBuffer(clip).then((buf) => {
              if (buf && this.isPlaying && !this._reverseShuttleActive) this.syncClipAudioPlayback(true);
            });
            continue;
          }

          if (nodeEntry && nodeEntry.buffer) {
            if (mediaOffset >= nodeEntry.buffer.duration - 0.02) {
              this._stopBufferNode(clip.clip_id);
              continue;
            }
            const elapsedCtx = Math.max(0, this._audioCtx.currentTime - nodeEntry.startedAtCtx);
            const expectedPos = nodeEntry.mediaOffset + elapsedCtx * (nodeEntry.rate || 1);
            const rateChanged = Math.abs((nodeEntry.rate || 1) - rate) > 0.01;
            const drift = Math.abs(expectedPos - mediaOffset);
            if (forceResync || rateChanged || drift > 0.18 * rate) {
              this._startBufferNode(clip, nodeEntry.buffer, mediaOffset, end - nowTime, gainLin, panNorm);
            } else {
              if (Math.abs(nodeEntry.lastGain - gainLin) > 0.002) {
                nodeEntry.lastGain = gainLin;
                nodeEntry.gNode.gain.setTargetAtTime(gainLin, this._audioCtx.currentTime, 0.022);
              }
              if (nodeEntry.panNode && Math.abs(nodeEntry.lastPan - panNorm) > 0.01) {
                nodeEntry.lastPan = panNorm;
                nodeEntry.panNode.pan.setTargetAtTime(panNorm, this._audioCtx.currentTime, 0.022);
              }
            }
          } else {
            bufPromise.then((buf) => {
              if (!buf || !this.isPlaying || this._reverseShuttleActive) return;
              const liveT = _live.playSec;
              const st = Number(clip.start_sec || 0);
              const ed = st + Number(clip.duration_sec || 0);
              const mOff = Math.max(0, Number(clip.trim_start_sec || 0) + (liveT - st));
              if (liveT >= st && liveT < ed && mOff < buf.duration - 0.02) {
                this._startBufferNode(clip, buf, mOff, ed - liveT, gainLin, panNorm);
              }
            });
          }
        }

        for (const cid of Array.from(_activeBufNodes.keys())) {
          if (!activeIds.has(cid)) {
            this._stopBufferNode(cid);
          }
        }
      },

      _startBufferNode(clip, buffer, mediaOffset, maxRemainingSec, gainLin, panNorm) {
        if (!this._audioCtx || !this._masterGain || !buffer || this._reverseShuttleActive) return;
        this._stopBufferNode(clip.clip_id);
        const rate = Math.max(0.25, Number(this.playbackSpeed || 1));
        const playDur = Math.max(0.02, Math.min(maxRemainingSec, buffer.duration - mediaOffset));
        if (playDur <= 0.02) return;
        const src = this._audioCtx.createBufferSource();
        src.buffer = buffer;
        src.loop = false;
        try { src.playbackRate.setValueAtTime(rate, this._audioCtx.currentTime); } catch (_e) {}
        const gNode = this._audioCtx.createGain();
        gNode.gain.setValueAtTime(gainLin, this._audioCtx.currentTime);
        let panNode = null;
        if (typeof this._audioCtx.createStereoPanner === "function") {
          panNode = this._audioCtx.createStereoPanner();
          panNode.pan.setValueAtTime(panNorm, this._audioCtx.currentTime);
          src.connect(gNode);
          gNode.connect(panNode);
          panNode.connect(this._masterGain);
        } else {
          src.connect(gNode);
          gNode.connect(this._masterGain);
        }
        const entry = {
          src,
          buffer,
          gNode,
          panNode,
          startedAtCtx: this._audioCtx.currentTime,
          mediaOffset,
          rate,
          url: clip.stream_url,
          lastGain: gainLin,
          lastPan: panNorm,
        };
        _activeBufNodes.set(clip.clip_id, entry);
        src.onended = () => {
          const cur = _activeBufNodes.get(clip.clip_id);
          if (cur && cur.src === src) {
            try { src.disconnect(); gNode.disconnect(); if (panNode) panNode.disconnect(); } catch (_e) {}
            _activeBufNodes.delete(clip.clip_id);
          }
        };
        try {
          src.start(0, mediaOffset, playDur);
        } catch (_e) {
          this._stopBufferNode(clip.clip_id);
        }
      },

      _stopBufferNode(clipId) {
        const entry = _activeBufNodes.get(clipId);
        if (!entry) return;
        _activeBufNodes.delete(clipId);
        try { entry.src.onended = null; } catch (_e) {}
        try { entry.src.stop(0); } catch (_e) {}
        try { entry.src.disconnect(); entry.gNode.disconnect(); if (entry.panNode) entry.panNode.disconnect(); } catch (_e) {}
      },

      stopAllClipAudioNodes() {
        for (const cid of Array.from(_activeBufNodes.keys())) {
          this._stopBufferNode(cid);
        }
      },

      _activeOverlaySignature(sec) {
        let tSig = "";
        let hasKf = false;
        let hasAnim = false;
        const tRaw = (window.Alpine && typeof window.Alpine.raw === "function") ? window.Alpine.raw(this.titleClips) : this.titleClips;
        for (let i = 0; i < tRaw.length; i++) {
          const tc = tRaw[i];
          if (sec >= tc.start && sec <= tc.end) {
            tSig += tc.id + ",";
            if (tc.transformKeyframes && Object.keys(tc.transformKeyframes).length > 0) hasKf = true;
            const st = tc.style || {};
            const anim = String((st.transitionPreset && st.transitionPreset !== "none" ? st.transitionPreset : st.entranceAnim) || "none");
            if (anim !== "none" && (sec - Number(tc.start || 0)) <= 0.34) hasAnim = true;
          }
        }
        let wId = "";
        const wRaw = (window.Alpine && typeof window.Alpine.raw === "function") ? window.Alpine.raw(this.webcodeClips) : this.webcodeClips;
        for (let i = 0; i < wRaw.length; i++) {
          const w = wRaw[i];
          if (sec >= w.start && sec <= w.end) {
            wId = w.id;
            break;
          }
        }
        let bId = "";
        const bRaw = (window.Alpine && typeof window.Alpine.raw === "function") ? window.Alpine.raw(this.brollClips) : this.brollClips;
        for (let i = 0; i < bRaw.length; i++) {
          const b = bRaw[i];
          if (sec >= b.start && sec <= b.end) {
            bId = b.id;
            break;
          }
        }
        let stkSig = "";
        const sRaw = (window.Alpine && typeof window.Alpine.raw === "function") ? window.Alpine.raw(this.stickerClips) : this.stickerClips;
        for (let i = 0; i < sRaw.length; i++) {
          const stk = sRaw[i];
          if (sec >= stk.start && sec <= stk.end) {
            stkSig += stk.id + ",";
            if (stk.motionPreset && stk.motionPreset !== "none") hasAnim = true;
          }
        }
        return { sig: `${tSig}|${wId}|${bId}|${stkSig}`, hasKf, hasAnim, hasWebcode: Boolean(wId) };
      },

      _cueNeedsRichAlpineSync(cue) {
        if (!cue) return false;
        if (cue.styleOverride && Object.keys(cue.styleOverride).length > 0) return true;
        if (cue.transformKeyframes && Object.keys(cue.transformKeyframes).length > 0) return true;
        const st = this.effectiveCueStyle(cue);
        let anim = String(st.transitionPreset || "").trim();
        if (!anim || anim === "none") anim = String(st.entranceAnim || "none").trim();
        return Boolean(anim && anim !== "none");
      },

      _hasImmediateSubSuccessor(arr, idx, ln, endSec) {
        const len = arr.length;
        for (let j = idx + 1; j < len; j++) {
          const nxt = arr[j];
          if (!nxt || nxt.disabled || Number(nxt.lane || 0) !== ln) continue;
          return Number(nxt.start) <= endSec + 0.0005;
        }
        return false;
      },

      _findActiveSubIdxInLane(sec, laneIdx) {
        const ln = Number(laneIdx || 0);
        const t = Number(sec || 0);
        const arr = (window.Alpine && typeof window.Alpine.raw === "function") ? window.Alpine.raw(this.subtitles) : this.subtitles;
        const len = arr ? arr.length : 0;
        if (!len) return -1;

        const matchAt = (i) => {
          const s = arr[i];
          if (!s || s.disabled || Number(s.lane || 0) !== ln) return false;
          const st = Number(s.start);
          const ed = Number(s.end);
          if (t < st || t > ed) return false;
          if (t < ed) return true;
          return !this._hasImmediateSubSuccessor(arr, i, ln, ed);
        };

        const curIdx = _live.subCursorByLane && _live.subCursorByLane[ln];
        if (typeof curIdx === "number" && curIdx >= 0 && curIdx < len) {
          if (matchAt(curIdx)) return curIdx;
          for (let step = 1; step <= 4 && curIdx + step < len; step++) {
            const ni = curIdx + step;
            if (Number(arr[ni].lane || 0) === ln) {
              if (matchAt(ni)) {
                _live.subCursorByLane[ln] = ni;
                return ni;
              }
              if (Number(arr[ni].start) > t) break;
            }
          }
        }

        // Fallback full scan (also handles unsorted cues cleanly)
        for (let i = 0; i < len; i++) {
          if (matchAt(i)) {
            _live.subCursorByLane[ln] = i;
            return i;
          }
        }
        return -1;
      },

      _findActiveSubInLane(sec, laneIdx, preferRaw = false) {
        const idx = this._findActiveSubIdxInLane(sec, laneIdx);
        if (idx < 0) return null;
        if (preferRaw) {
          const arr = (window.Alpine && typeof window.Alpine.raw === "function") ? window.Alpine.raw(this.subtitles) : this.subtitles;
          return arr[idx] || null;
        }
        return this.subtitles[idx] || null;
      },

      _syncLiveSubtitleDom(sec, isLiveForwardPlayback = false) {
        const lanes = this.trackLaneIndices("subtitle");
        const stage = this.$refs.monitorStage;
        let needsAlpine = false;
        const selId = this.selectedSubId || "";
        // Exact 0ms single source of truth matching Alpine activeSubtitleForLane (no split-brain +65ms lead)
        const lookupSec = Number(sec || 0);
        if (!_live.stageSubDomCache) _live.stageSubDomCache = {};
        for (let li = 0; li < lanes.length; li++) {
          const ln = lanes[li];
          const cue = this._findActiveSubInLane(lookupSec, ln, true);
          const cueId = cue ? cue.id : "";
          const prevId = _live.lastStageSubIdByLane[ln] || "";
          const isRich = this._cueNeedsRichAlpineSync(cue);
          const wasRich = Boolean(_live.lastStageSubRichByLane[ln]);
          if (cue) {
            const st = this.effectiveCueStyle(cue);
            const anim = String((st.transitionPreset && st.transitionPreset !== "none" ? st.transitionPreset : st.entranceAnim) || "none");
            const local = lookupSec - Number(cue.start || 0);
            if ((anim !== "none" && local >= 0 && local <= 0.34) || (cue.transformKeyframes && Object.keys(cue.transformKeyframes).length > 0)) {
              needsAlpine = true;
            }
          }
          let refs = _live.stageSubDomCache[ln];
          if (stage && (!refs || !refs.slotEl || !refs.slotEl.isConnected)) {
            const slotEl = stage.querySelector(`[data-stage-sub-lane="${ln}"]`);
            refs = slotEl ? {
              slotEl,
              textEl: slotEl.querySelector(`[data-stage-sub-text="${ln}"]`),
              boxEl: slotEl.querySelector(`[data-stage-sub-box="${ln}"]`),
            } : null;
            _live.stageSubDomCache[ln] = refs;
          }
          const expectedDisplay = cue ? "" : "none";
          const expectedText = cue ? (cue.text || "") : "";
          const domStale = Boolean(
            refs && refs.slotEl && (
              refs.slotEl.style.display !== expectedDisplay ||
              (refs.textEl && refs.textEl.textContent !== expectedText)
            )
          );
          if (cueId !== prevId || domStale) {
            _live.lastStageSubIdByLane[ln] = cueId;
            _live.lastStageSubRichByLane[ln] = isRich;
            if (refs && refs.slotEl) {
              refs.slotEl.style.display = expectedDisplay;
              if (refs.textEl) refs.textEl.textContent = expectedText;
              if (refs.boxEl) {
                const isSel = Boolean(cue && selId && cue.id === selId);
                refs.boxEl.classList.toggle("monitor-text-box", isSel);
                refs.boxEl.classList.toggle("cursor-pointer", !isSel);
              }
            }
            if (cueId !== prevId && (isRich || wasRich || (selId && (cueId === selId || prevId === selId)))) {
              needsAlpine = true;
            }
          }
        }
        return { needsAlpine };
      },

      _syncToolbarTimecodeDom(secOverride) {
        const tcEl = this.$refs.tcToolbarText || this.$refs.tcRulerText;
        if (!tcEl) return;
        if (this.hasActiveRange()) {
          const dur = Math.max(0, Number(this.rangeOut) - Number(this.rangeIn));
          tcEl.textContent = this.formatTime(dur, true);
        } else {
          const sec = secOverride !== undefined ? secOverride : _live.playSec;
          tcEl.textContent = this.formatTime(sec, true);
        }
      },

      _syncPlayheadDom(secOverride) {
        const sec = secOverride !== undefined ? secOverride : _live.playSec;
        const el = this.$refs.playheadLine;
        if (el) {
          el.style.transform = `translate3d(${(152 + this.secToPx(sec)).toFixed(1)}px, 0, 0)`;
        }
        this._syncToolbarTimecodeDom(sec);
        const mtEl = this.$refs.monitorTimecode;
        if (mtEl && (!_live.skimmerVisible || this.isPlaying)) {
          mtEl.textContent = `${this.formatTime(sec, true)} / ${this.formatTime(this.effectiveDuration(), true)}`;
        }
      },

      parseTimecodeToSec(raw) {
        const s = String(raw || "").trim().replace(/[：；;]/g, ":").replace(/[。，,]/g, ".");
        if (!s) return null;
        if (s.includes(":")) {
          const parts = s.split(":").map((p) => Number(p.trim()));
          if (parts.some((n) => !Number.isFinite(n) || n < 0)) return null;
          if (parts.length === 3) return parts[0] * 3600 + parts[1] * 60 + parts[2];
          if (parts.length === 2) return parts[0] * 60 + parts[1];
          return null;
        }
        // 4-digit MMSS shorthand (e.g. "1040" -> 10:40, "0312" -> 03:12)
        if (/^\d{3,4}(?:\.\d+)?$/.test(s) && !s.includes(".")) {
          const secPart = Number(s.slice(-2));
          const minPart = Number(s.slice(0, -2));
          if (Number.isFinite(minPart) && Number.isFinite(secPart) && secPart < 60) {
            return minPart * 60 + secPart;
          }
        }
        const n = Number(s);
        return Number.isFinite(n) && n >= 0 ? n : null;
      },

      startTimecodeJump() {
        this.tcJumpInputVal = this.formatTime(_live.playSec ?? this.currentTime, true);
        this.tcJumpEditing = true;
        this.activeWorkspacePane = "header";
        this.$nextTick(() => {
          const inp = this.$refs.tcJumpInput;
          if (inp) {
            inp.focus();
            inp.select();
          }
        });
      },

      cancelTimecodeJump() {
        this.tcJumpEditing = false;
        if (this.activeWorkspacePane === "header") {
          this.activeWorkspacePane = "timeline";
        }
      },

      commitTimecodeJump() {
        const parsed = this.parseTimecodeToSec(this.tcJumpInputVal);
        this.tcJumpEditing = false;
        this.activeWorkspacePane = "timeline";
        if (parsed === null) return;
        const clamped = Math.max(0, Math.min(this.effectiveDuration(), parsed));
        this.seekTo(clamped);
        this._scrollPlayheadIntoCenter(clamped, true);
      },

      _syncSkimmerDom(visible, sec) {
        const lineEl = this.$refs.skimmerLine;
        const pillEl = this.$refs.skimmerPill;
        if (lineEl) {
          if (!visible) {
            lineEl.style.display = "none";
          } else {
            const px = 152 + this.secToPx(sec);
            lineEl.style.display = "";
            lineEl.style.transform = `translate3d(${px.toFixed(1)}px, 0, 0)`;
            if (pillEl) pillEl.textContent = this.formatTime(sec, true);
          }
        }
        const mtEl = this.$refs.monitorTimecode;
        if (mtEl) {
          if (visible && this.skimmingEnabled && !this.isPlaying) {
            mtEl.textContent = `浏览 ${this.formatTime(sec, true)} / ${this.formatTime(this.effectiveDuration(), true)}`;
          } else {
            mtEl.textContent = `${this.formatTime(_live.playSec, true)} / ${this.formatTime(this.effectiveDuration(), true)}`;
          }
        }
      },

      startVuLoop() {
        const bufL = new Float32Array(1024);
        const bufR = new Float32Array(1024);
        const tick = (nowMs) => {
          const dt = Math.min(0.08, Math.max(0.004, (nowMs - (_live.lastVuFrameAt || nowMs)) / 1000));
          _live.lastVuFrameAt = nowMs;
          const vid = this.$refs.refVideo;

          if (this.isPlaying) {
            if (this._reverseShuttleActive) {
              const dt = Math.min(0.08, Math.max(0, (nowMs - (this._reverseLastMs || nowMs)) / 1000));
              this._reverseLastMs = nowMs;
              const stepBack = dt * Math.abs(Number(this.playbackSpeed || 1));
              const nxt = Math.max(0, _live.playSec - stepBack);
              _live.playSec = nxt;
              if (vid && this.videoUrl) {
                const vidDur = (Number.isFinite(vid.duration) && vid.duration > 0) ? vid.duration : Number(this.duration || 0);
                if (nxt <= vidDur && (!vid.seeking || (nowMs - (this._lastReverseVideoSeekMs || 0)) > 95) && (nowMs - (this._lastReverseVideoSeekMs || 0)) >= 40) {
                  this._lastReverseVideoSeekMs = nowMs;
                  try { vid.currentTime = nxt; } catch (_e) {}
                }
              }
              if (nxt <= 0.002) {
                _live.playSec = 0;
                this.currentTime = 0;
                this.isPlaying = false;
                this._reverseShuttleActive = false;
                this.playbackSpeed = 1;
                this.stopAllClipAudioNodes();
              }
            } else if (this._tailPlayActive) {
              const rate = Math.max(0.25, Number(this.playbackSpeed || 1));
              const step = Math.min(0.1, Math.max(0, (nowMs - (this._tailLastFrameMs || nowMs)) / 1000)) * rate;
              this._tailLastFrameMs = nowMs;
              const nxt = _live.playSec + step;
              const effDur = this.effectiveDuration();
              if (nxt >= effDur) {
                _live.playSec = effDur;
                this.currentTime = effDur;
                this.isPlaying = false;
                this._tailPlayActive = false;
                this.playbackSpeed = 1;
                this.stopAllClipAudioNodes();
              } else {
                _live.playSec = nxt;
              }
            } else if (vid) {
              const rawV = Number(vid.currentTime || 0);
              const vidDur = (Number.isFinite(vid.duration) && vid.duration > 0) ? vid.duration : 0;
              if (_live.vidLastRawSec < 0 || Math.abs(rawV - _live.vidLastRawSec) > 0.0001) {
                _live.vidLastRawSec = rawV;
                _live.vidAnchorSec = rawV;
                _live.vidAnchorMs = nowMs;
              }
              if (!vid.paused && !vid.seeking && vid.readyState >= 2) {
                const rate = Math.max(0.25, Number(vid.playbackRate || this.playbackSpeed || 1));
                const dtAnchor = Math.max(0, (nowMs - _live.vidAnchorMs) / 1000) * rate;
                let smoothSec = _live.vidAnchorSec + Math.min(0.045, dtAnchor);
                if (smoothSec < _live.playSec && (_live.playSec - smoothSec) < 0.06) {
                  smoothSec = _live.playSec;
                }
                if (vidDur > 0 && smoothSec > vidDur) smoothSec = vidDur;
                _live.playSec = smoothSec;
              } else {
                _live.playSec = rawV || _live.playSec;
              }
            }
            this._syncPlayheadDom(_live.playSec);
            const isForwardLive = !this._reverseShuttleActive;
            const subSync = this._syncLiveSubtitleDom(_live.playSec, isForwardLive);
            if (this.followPlayhead) {
              this._followPlayheadPageTurn(_live.playSec);
            }
            this.syncWebcodeOverlayFrame(_live.playSec);
            this.syncBrollOverlayFrame(_live.playSec);

            const ov = this._activeOverlaySignature(_live.playSec);
            if (subSync.needsAlpine || ov.sig !== _live.lastActiveCueSig || ov.hasKf || ov.hasAnim || (nowMs - _live.lastReactiveTimeAt >= 350)) {
              _live.lastActiveCueSig = ov.sig;
              _live.lastReactiveTimeAt = nowMs;
              this.currentTime = _live.playSec;
            }
            if (!this._reverseShuttleActive) {
              this.syncMixerGains();
              this.syncClipAudioPlayback(false);
            }
          }

          let targetL = -60;
          let targetR = -60;
          if (this._analyserL && this._analyserR && this.isPlaying) {
            this._analyserL.getFloatTimeDomainData(bufL);
            this._analyserR.getFloatTimeDomainData(bufR);
            const calcDb = (arr) => {
              let peak = 0;
              for (let i = 0; i < arr.length; i++) {
                const a = Math.abs(arr[i]);
                if (a > peak) peak = a;
              }
              return peak <= 0.001 ? -60 : Math.max(-60, Math.min(0, 20 * Math.log10(peak)));
            };
            targetL = calcDb(bufL);
            targetR = calcDb(bufR);
          }
          const vuArr = _live.vuPeaks;
          if (this.isPlaying && !this._tailPlayActive && this.isTrackAudible("ref") && vuArr && vuArr.length && this.duration > 0) {
            const hop = _live.vuHopSec > 0 ? _live.vuHopSec : (this.duration / vuArr.length);
            const exactIdx = Math.max(0, Math.min(vuArr.length - 1, _live.playSec / hop));
            const i0 = Math.floor(exactIdx);
            const i1 = Math.min(vuArr.length - 1, i0 + 1);
            const frac = exactIdx - i0;
            const rawPeak = Number(vuArr[i0] || 0) * (1 - frac) + Number(vuArr[i1] || 0) * frac;
            const env = Math.max(0, Math.min(1, rawPeak)) * dbToGain(this.refAudioDb);
            if (env > 0.001) {
              const envDb = Math.max(-60, Math.min(0, 20 * Math.log10(env)));
              targetL = Math.max(targetL, envDb);
              targetR = Math.max(targetR, envDb);
            }
          }

          if (this.isPlaying) {
            _live.smoothL = targetL > _live.smoothL
              ? (_live.smoothL + (targetL - _live.smoothL) * 0.88)
              : Math.max(targetL, _live.smoothL - 56 * dt);
            _live.smoothR = targetR > _live.smoothR
              ? (_live.smoothR + (targetR - _live.smoothR) * 0.88)
              : Math.max(targetR, _live.smoothR - 56 * dt);
            if (_live.smoothL >= -0.3 || _live.smoothR >= -0.3) {
              _live.clipHoldUntil = nowMs + 800;
            }
          } else {
            // Instant snappy drop to -infinity on stop (zero sluggish fade)
            _live.smoothL = -60;
            _live.smoothR = -60;
            _live.clipHoldUntil = 0;
          }

          const fillL = this.$refs.vuFillL;
          const fillR = this.$refs.vuFillR;
          const valL = this.$refs.vuValL;
          const valR = this.$refs.vuValR;
          const badgeEl = this.$refs.vuClipBadge;
          if (fillL) fillL.style.transform = `scaleX(${Math.max(0, Math.min(1, (_live.smoothL + 60) / 60)).toFixed(4)})`;
          if (fillR) fillR.style.transform = `scaleX(${Math.max(0, Math.min(1, (_live.smoothR + 60) / 60)).toFixed(4)})`;
          if (valL) valL.textContent = _live.smoothL <= -59.5 ? "-∞ dB" : (_live.smoothL.toFixed(1) + "dB");
          if (valR) valR.textContent = _live.smoothR <= -59.5 ? "-∞ dB" : (_live.smoothR.toFixed(1) + "dB");
          const clippingNow = nowMs < _live.clipHoldUntil;
          if (badgeEl && clippingNow !== _live.lastClipBadge) {
            _live.lastClipBadge = clippingNow;
            badgeEl.textContent = clippingNow ? "爆音警告" : "安全电平";
            badgeEl.className = "px-2 py-0.5 rounded text-[11px] font-mono-tech font-bold " + (clippingNow ? "bg-red-600 text-white animate-pulse" : "bg-emerald-500/15 text-emerald-400");
          }

          this._vuRaf = requestAnimationFrame(tick);
        };
        this._vuRaf = requestAnimationFrame(tick);
      },

      // ----------------------------------------------------------------
      // Timeline Geometry, Snapping, Playhead & Waveform Rendering
      // ----------------------------------------------------------------
      effectiveDuration() {
        let maxEnd = Number(this.duration || 0);
        for (const s of this.subtitles) maxEnd = Math.max(maxEnd, Number(s.end || 0));
        for (const t of this.titleClips) maxEnd = Math.max(maxEnd, Number(t.end || 0));
        for (const b of this.brollClips) maxEnd = Math.max(maxEnd, Number(b.end || 0));
        for (const st of this.stickerClips) maxEnd = Math.max(maxEnd, Number(st.end || 0));
        for (const c of this.clips) maxEnd = Math.max(maxEnd, Number(c.start_sec || 0) + Number(c.duration_sec || 0));
        for (const w of this.webcodeClips) maxEnd = Math.max(maxEnd, Number(w.end || 0));
        return Math.max(30, maxEnd);
      },

      minZoomPxPerSec() {
        const el = this.$refs.timelineScroll;
        const w = el && el.clientWidth > 200 ? Math.max(200, el.clientWidth - 156) : Math.max(200, Number(this.timelineViewportW || 600));
        return Math.max(0.15, w / Math.max(10, this.effectiveDuration()));
      },

      secToPx(sec) {
        return Math.max(0, Number(sec || 0)) * Number(this.zoomPxPerSec || 20);
      },

      pxToSec(px) {
        return Math.max(0, Number(px || 0) / Math.max(0.1, Number(this.zoomPxPerSec || 20)));
      },

      timelineWidthPx() {
        return Math.max(280, this.secToPx(this.effectiveDuration()) + 90);
      },

      getTrackHeight(key) {
        const base = this.trackBaseHeights[key] || 56;
        return Math.round(base * Number(this.trackHeightScale || 1));
      },

      trackLaneIndices(track) {
        let maxLane = Math.max(0, Number((this.extraTrackLanes && this.extraTrackLanes[track]) || 1) - 1);
        if (track === "overlay") {
          for (const w of this.webcodeClips) maxLane = Math.max(maxLane, Number(w.lane || 0));
          for (const t of this.titleClips) maxLane = Math.max(maxLane, Number(t.lane || 0));
          for (const s of this.stickerClips) maxLane = Math.max(maxLane, Number(s.lane || 0));
        } else if (track === "subtitle") {
          for (const s of this.subtitles) maxLane = Math.max(maxLane, Number(s.lane || 0));
        } else {
          for (const c of this.clips) {
            if (c.track === track) maxLane = Math.max(maxLane, Number(c.lane || 0));
          }
        }
        const arr = [];
        for (let i = 0; i <= maxLane; i++) arr.push(i);
        return arr;
      },

      addGenericTrack(track) {
        const cur = this.trackLaneIndices(track).length;
        this.extraTrackLanes = { ...this.extraTrackLanes, [track]: cur + 1 };
        this.scheduleAutoSave();
      },

      removeGenericTrackLane(track, laneIdx) {
        const laneNum = Number(laneIdx || 0);
        const indices = this.trackLaneIndices(track);
        if (indices.length <= 1) return;
        this.pushUndoSnapshot();
        if (track === "overlay") {
          this.webcodeClips = this.webcodeClips.filter((w) => Number(w.lane || 0) !== laneNum);
          this.titleClips = this.titleClips.filter((t) => Number(t.lane || 0) !== laneNum);
          this.stickerClips = this.stickerClips.filter((s) => Number(s.lane || 0) !== laneNum);
          for (const w of this.webcodeClips) { if (Number(w.lane || 0) > laneNum) w.lane = Number(w.lane) - 1; }
          for (const t of this.titleClips) { if (Number(t.lane || 0) > laneNum) t.lane = Number(t.lane) - 1; }
          for (const s of this.stickerClips) { if (Number(s.lane || 0) > laneNum) s.lane = Number(s.lane) - 1; }
          if (this.selectedWebcodeId && !this.webcodeClips.some((w) => w.id === this.selectedWebcodeId)) this.selectedWebcodeId = "";
          if (this.selectedTitleId && !this.titleClips.some((t) => t.id === this.selectedTitleId)) this.selectedTitleId = "";
          if (this.selectedStickerId && !this.stickerClips.some((s) => s.id === this.selectedStickerId)) this.selectedStickerId = "";
          this.syncWebcodeOverlayFrame();
        } else if (track === "subtitle") {
          this.subtitles = this.subtitles.filter((s) => Number(s.lane || 0) !== laneNum);
          const nextLaneStyles = {};
          for (const s of this.subtitles) {
            if (Number(s.lane || 0) > laneNum) s.lane = Number(s.lane) - 1;
          }
          for (const k of Object.keys(this.subtitleTrackStyles || {})) {
            const n = Number(k);
            if (n < laneNum) nextLaneStyles[n] = this.subtitleTrackStyles[k];
            else if (n > laneNum) nextLaneStyles[n - 1] = this.subtitleTrackStyles[k];
          }
          this.subtitleTrackStyles = nextLaneStyles;
          this.selectedSubIds = this.selectedSubIds.filter((id) => this.subtitles.some((s) => s.id === id));
          if (this.selectedSubId && !this.subtitles.some((s) => s.id === this.selectedSubId)) {
            this.selectedSubId = this.selectedSubIds[0] || "";
          }
        }
        const nextNames = { ...this.customTrackNames };
        delete nextNames[`${track}:${laneNum}`];
        for (let i = laneNum + 1; i < indices.length; i++) {
          const oldKey = `${track}:${i}`;
          const newKey = `${track}:${i - 1}`;
          if (nextNames[oldKey]) {
            nextNames[newKey] = nextNames[oldKey];
            delete nextNames[oldKey];
          }
        }
        this.customTrackNames = nextNames;
        this.extraTrackLanes = { ...this.extraTrackLanes, [track]: Math.max(1, indices.length - 1) };
        this.scheduleAutoSave();
      },

      _pruneEmptySubtitleLanes() {
        const indices = this.trackLaneIndices("subtitle");
        if (indices.length <= 1) return false;
        const usedLanes = new Set();
        for (let i = 0; i < this.subtitles.length; i++) {
          usedLanes.add(Math.max(0, Number((this.subtitles[i] && this.subtitles[i].lane) || 0)));
        }
        let keptLanes = indices.filter((ln) => usedLanes.has(ln));
        if (keptLanes.length === 0) keptLanes = [0];
        if (keptLanes.length === indices.length) return false;

        const laneMap = new Map();
        keptLanes.forEach((oldLn, newLn) => laneMap.set(oldLn, newLn));

        for (let i = 0; i < this.subtitles.length; i++) {
          const s = this.subtitles[i];
          const oldLn = Math.max(0, Number((s && s.lane) || 0));
          s.lane = laneMap.has(oldLn) ? laneMap.get(oldLn) : 0;
        }

        const nextStyles = {};
        for (const k of Object.keys(this.subtitleTrackStyles || {})) {
          const n = Number(k);
          if (laneMap.has(n)) nextStyles[laneMap.get(n)] = this.subtitleTrackStyles[k];
        }
        this.subtitleTrackStyles = nextStyles;

        const nextNames = {};
        for (const k of Object.keys(this.customTrackNames || {})) {
          if (k.startsWith("subtitle:")) {
            const oldLn = Number(k.slice(9));
            if (laneMap.has(oldLn)) nextNames[`subtitle:${laneMap.get(oldLn)}`] = this.customTrackNames[k];
          } else {
            nextNames[k] = this.customTrackNames[k];
          }
        }
        this.customTrackNames = nextNames;
        this.extraTrackLanes = { ...this.extraTrackLanes, subtitle: Math.max(1, keptLanes.length) };
        _live.lastStageSubIdByLane = {};
        _live.lastStageSubRichByLane = {};
        _live.stageSubDomCache = {};
        _live.subCursorByLane = {};
        return true;
      },

      addAudioTrack(track) {
        const cur = this.trackLaneIndices(track).length;
        this.extraTrackLanes = { ...this.extraTrackLanes, [track]: cur + 1 };
        this.scheduleAutoSave();
      },

      removeAudioTrackLane(track, laneIdx) {
        const laneNum = Number(laneIdx || 0);
        const indices = this.trackLaneIndices(track);
        const clipsInLane = this.clips.filter((c) => c.track === track && Number(c.lane || 0) === laneNum);
        if (indices.length <= 1 && clipsInLane.length === 0) return;
        this.pushUndoSnapshot();
        this.clips = this.clips.filter((c) => !(c.track === track && Number(c.lane || 0) === laneNum));
        if (indices.length <= 1) {
          this.extraTrackLanes = { ...this.extraTrackLanes, [track]: 1 };
          this.selectedClipId = "";
          this.selectedClipIds = [];
          this.renderAllWaveforms();
          this.scheduleAutoSave();
          return;
        }
        const nextNames = { ...this.customTrackNames };
        delete nextNames[`${track}:${laneNum}`];
        for (const c of this.clips) {
          if (c.track === track && Number(c.lane || 0) > laneNum) {
            c.lane = Number(c.lane) - 1;
          }
        }
        for (let i = laneNum + 1; i < indices.length; i++) {
          const oldKey = `${track}:${i}`;
          const newKey = `${track}:${i - 1}`;
          if (nextNames[oldKey]) {
            nextNames[newKey] = nextNames[oldKey];
            delete nextNames[oldKey];
          }
        }
        this.customTrackNames = nextNames;
        this.extraTrackLanes = { ...this.extraTrackLanes, [track]: Math.max(1, indices.length - 1) };
        this.selectedClipIds = this.selectedClipIds.filter((id) => this.clips.some((c) => c.clip_id === id));
        if (this.selectedClipId && !this.clips.some((c) => c.clip_id === this.selectedClipId)) {
          this.selectedClipId = "";
        }
        this.renderAllWaveforms();
        this.scheduleAutoSave();
      },

      _followPlayheadPageTurn(playSec) {
        // Final Cut Pro style continuous timeline scrolling tracking the playhead
        const sc = this.$refs.timelineScroll;
        if (!sc) return;
        const trackViewW = Math.max(120, sc.clientWidth - 152);
        const absX = this.secToPx(playSec);
        const relX = absX - sc.scrollLeft;
        // If playhead starts or stays in the visible left half, never jump until crossing 50% midpoint
        if (relX >= 0 && relX < trackViewW * 0.5) return;
        const maxScroll = Math.max(0, sc.scrollWidth - sc.clientWidth);
        const targetScroll = Math.max(0, Math.min(maxScroll, absX - trackViewW * 0.5));
        if (absX > trackViewW * 0.5 || sc.scrollLeft > targetScroll + 4) {
          if (Math.abs(targetScroll - sc.scrollLeft) > 1.5) {
            _live.internalFollowScrollAt = performance.now();
            sc.scrollLeft = targetScroll;
            this._updateTimelineViewWindow(false);
            this.renderAllWaveformsIfNeeded();
          }
        }
      },

      _scrollPlayheadIntoCenter(playSec, forceCenter = false) {
        const sc = this.$refs.timelineScroll;
        if (!sc) return;
        const trackViewW = Math.max(120, sc.clientWidth - 152);
        const absX = this.secToPx(playSec);
        const relX = absX - sc.scrollLeft;
        if (forceCenter || relX < 0 || relX > trackViewW) {
          const maxScroll = Math.max(0, sc.scrollWidth - sc.clientWidth);
          _live.internalFollowScrollAt = performance.now();
          sc.scrollLeft = Math.max(0, Math.min(maxScroll, absX - trackViewW * 0.5));
          this._updateTimelineViewWindow(true);
          this._syncPlayheadDom(playSec);
          this.renderAllWaveformsIfNeeded();
        }
      },

      _updateTimelineViewWindow(force) {
        const sc = this.$refs.timelineScroll;
        if (!sc) return;
        const trackW = Math.max(240, sc.clientWidth - 152);
        const st = Math.max(0, this.pxToSec(Math.max(0, sc.scrollLeft - trackW * 0.6)));
        const ed = this.pxToSec(sc.scrollLeft + trackW * 1.6);
        if (force || Math.abs(st - this.viewWinStartSec) > Math.max(1.5, (ed - st) * 0.18) || Math.abs(ed - this.viewWinEndSec) > Math.max(1.5, (ed - st) * 0.18)) {
          this.viewWinStartSec = st;
          this.viewWinEndSec = ed;
        }
      },

      onTimelineScroll() {
        if (performance.now() - Number(_live.internalFollowScrollAt || 0) < 20) return;
        this._updateTimelineViewWindow(false);
        this.renderAllWaveformsIfNeeded();
      },

      visibleRulerTicks() {
        const all = this.rulerTicks();
        if (all.length <= 28) return all;
        const st = this.viewWinStartSec;
        const ed = this.viewWinEndSec;
        return all.filter((t) => t.sec >= st && t.sec <= ed);
      },

      visibleTimelineSubtitles(laneIdx) {
        const ln = laneIdx !== undefined ? Number(laneIdx) : 0;
        const list = this.subtitles.filter((s) => Number(s.lane || 0) === ln);
        if (list.length <= 60) return list;
        const st = this.viewWinStartSec;
        const ed = this.viewWinEndSec;
        return list.filter((s) => Number(s.end) >= st && Number(s.start) <= ed);
      },

      getTrackDisplayName(key, fallback) {
        const custom = this.customTrackNames && this.customTrackNames[key];
        return (custom && String(custom).trim()) ? custom : fallback;
      },

      startRenameTrack(key, fallback) {
        this.editingTrackNameKey = key;
        this.editingTrackNameVal = this.getTrackDisplayName(key, fallback);
        this.$nextTick(() => {
          const inp = document.querySelector(`[data-track-rename="${key}"]`);
          if (inp) { inp.focus(); inp.select(); }
        });
      },

      commitRenameTrack(key, fallback) {
        if (this.editingTrackNameKey !== key) return;
        const val = String(this.editingTrackNameVal || "").trim() || fallback;
        this.customTrackNames = { ...this.customTrackNames, [key]: val };
        this.editingTrackNameKey = "";
        this.scheduleAutoSave();
      },

      getClipKeyframeTimes(clip) {
        if (!clip || !clip.transformKeyframes || typeof clip.transformKeyframes !== "object") return [];
        const times = [];
        for (const list of Object.values(clip.transformKeyframes)) {
          if (!Array.isArray(list)) continue;
          for (const k of list) {
            const t = round3(Number(k.time || 0));
            if (!times.some((x) => Math.abs(x - t) < 0.04)) times.push(t);
          }
        }
        return times.sort((a, b) => a - b);
      },

      rulerTicks() {
        const dur = this.effectiveDuration();
        const pxPerSec = this.zoomPxPerSec;
        let step = 1;
        if (pxPerSec < 2) step = 60;
        else if (pxPerSec < 5) step = 30;
        else if (pxPerSec < 12) step = 15;
        else if (pxPerSec < 25) step = 5;
        else if (pxPerSec < 60) step = 2;
        const ticks = [];
        for (let s = 0; s <= dur; s += step) {
          ticks.push({ sec: s, px: this.secToPx(s), label: this.formatTime(s, false) });
        }
        return ticks;
      },

      fitTimelineToWindow() {
        const el = this.$refs.timelineScroll;
        const w = el && el.clientWidth > 200 ? Math.max(200, el.clientWidth - 156) : Math.max(200, Number(this.timelineViewportW || 600));
        this.timelineViewportW = w;
        this.zoomPxPerSec = Math.max(0.15, Math.min(140, w / Math.max(10, this.effectiveDuration())));
        if (el) el.scrollLeft = 0;
        this._updateTimelineViewWindow(true);
        this._syncPlayheadDom();
        if (_live.skimmerVisible) this._syncSkimmerDom(true, _live.skimmerSec);
        this.renderAllWaveforms();
      },

      _applyZoomWithPivot(rawNextZoom, pivotSec) {
        const minZ = this.minZoomPxPerSec();
        const nextZoom = Math.max(minZ, Math.min(180, Number(rawNextZoom || minZ)));
        const el = this.$refs.timelineScroll;
        const contentEl = this.$refs.timelineContent;
        if (!el) {
          this.zoomPxPerSec = nextZoom;
          this.renderAllWaveforms();
          return;
        }
        const trackViewW = Math.max(120, el.clientWidth - 152);
        const oldVisualX = this.secToPx(pivotSec) - el.scrollLeft;
        const pivotInView = oldVisualX >= -4 && oldVisualX <= trackViewW + 4;
        const targetVisualX = pivotInView ? oldVisualX : (trackViewW * 0.5);

        this.zoomPxPerSec = nextZoom;
        if (contentEl) {
          contentEl.style.width = (152 + this.timelineWidthPx()) + "px";
        }
        if (nextZoom <= minZ + 0.02) {
          el.scrollLeft = 0;
        } else {
          const maxScroll = Math.max(0, el.scrollWidth - el.clientWidth);
          el.scrollLeft = Math.max(0, Math.min(maxScroll, this.secToPx(pivotSec) - targetVisualX));
        }
        this._updateTimelineViewWindow(true);
        this._syncPlayheadDom();
        if (_live.skimmerVisible) {
          this.skimmerPx = this.secToPx(_live.skimmerSec);
          this._syncSkimmerDom(true, _live.skimmerSec);
        }
        this.renderAllWaveforms();
      },

      zoomTimelineBy(factor, _anchorClientX) {
        this._pendingZoomFactor = Number(this._pendingZoomFactor || 1) * Number(factor || 1);
        if (this._zoomRaf) return;
        this._zoomRaf = requestAnimationFrame(() => {
          this._zoomRaf = null;
          const f = this._pendingZoomFactor || 1;
          this._pendingZoomFactor = 1;
          const pivotSec = (this.skimmingEnabled && _live.skimmerVisible) ? _live.skimmerSec : (_live.playSec || this.currentTime);
          this._applyZoomWithPivot(this.zoomPxPerSec * f, pivotSec);
        });
      },

      handleTrackpadPinch(magnification, clientX, clientY) {
        const el = this.$refs.timelineScroll;
        if (!el) return;
        const rect = el.getBoundingClientRect();
        if (clientX < rect.left || clientX > rect.right || clientY < rect.top || clientY > rect.bottom) return;
        const factor = Math.max(0.75, Math.min(1.35, 1 + Number(magnification || 0)));
        this.zoomTimelineBy(factor);
      },

      onTimelineWheel(ev) {
        if (ev.ctrlKey || ev.metaKey) {
          ev.preventDefault();
          const factor = Math.exp(-Number(ev.deltaY || 0) * 0.01);
          this.zoomTimelineBy(factor);
        }
      },

      onZoomSliderInput(val) {
        // Zoom slider always pivots strictly on the playhead
        this._applyZoomWithPivot(Number(val), _live.playSec || this.currentTime);
      },

      _collectSnapTargets(excludeId) {
        const targets = [0];
        if (excludeId !== "__playhead__") targets.push(_live.playSec || this.currentTime);
        if (this.rangeIn !== null) targets.push(this.rangeIn);
        if (this.rangeOut !== null) targets.push(this.rangeOut);
        for (const m of this.markers) targets.push(Number(m.time || 0));
        for (const sub of this.subtitles) {
          if (sub.id !== excludeId) targets.push(Number(sub.start), Number(sub.end));
        }
        for (const tc of this.titleClips) {
          if (tc.id !== excludeId) targets.push(Number(tc.start), Number(tc.end));
        }
        for (const wc of this.webcodeClips) {
          if (wc.id !== excludeId) targets.push(Number(wc.start), Number(wc.end));
        }
        for (const br of this.brollClips) {
          if (br.id !== excludeId) targets.push(Number(br.start), Number(br.end));
        }
        for (const st of this.stickerClips) {
          if (st.id !== excludeId) targets.push(Number(st.start), Number(st.end));
        }
        for (const c of this.clips) {
          if (c.clip_id !== excludeId) targets.push(Number(c.start_sec), Number(c.start_sec) + Number(c.duration_sec));
        }
        return targets;
      },

      snapSec(rawSec, excludeId) {
        const s = Math.max(0, rawSec);
        if (!this.snapEnabled) {
          this.snapGuideSec = null;
          return s;
        }
        if (s <= this.pxToSec(14)) {
          this.snapGuideSec = 0;
          return 0;
        }
        const tol = Math.max(0.06, this.pxToSec(18));
        const targets = this._collectSnapTargets(excludeId);
        let best = s;
        let bestDist = tol;
        let hit = null;
        for (const tg of targets) {
          const d = Math.abs(s - tg);
          if (d < bestDist) {
            bestDist = d;
            best = tg;
            hit = tg;
          }
        }
        this.snapGuideSec = hit;
        return best;
      },

      snapClipMove(rawStart, dur, excludeId) {
        const s = Math.max(0, Number(rawStart || 0));
        if (!this.snapEnabled) {
          this.snapGuideSec = null;
          return s;
        }
        if (s <= this.pxToSec(14)) {
          this.snapGuideSec = 0;
          return 0;
        }
        const tol = Math.max(0.06, this.pxToSec(18));
        const targets = this._collectSnapTargets(excludeId);
        let bestStart = s;
        let bestDist = tol;
        let hit = null;
        const end = s + Number(dur || 0);
        for (const tg of targets) {
          const dHead = Math.abs(s - tg);
          if (dHead < bestDist) {
            bestDist = dHead;
            bestStart = tg;
            hit = tg;
          }
          const dTail = Math.abs(end - tg);
          if (dTail < bestDist && tg - dur >= 0) {
            bestDist = dTail;
            bestStart = tg - dur;
            hit = tg;
          }
        }
        this.snapGuideSec = hit;
        return Math.max(0, bestStart);
      },

      _clientXToTimelineSec(clientX) {
        const el = this.$refs.timelineScroll;
        if (!el) return 0;
        const rect = el.getBoundingClientRect();
        const xInCanvas = clientX - rect.left + el.scrollLeft - 152;
        return Math.max(0, Math.min(this.effectiveDuration(), this.pxToSec(xInCanvas)));
      },

      toggleSkimming() {
        this.skimmingEnabled = !this.skimmingEnabled;
        if (!this.skimmingEnabled) {
          _live.skimmerVisible = false;
          this.skimmerVisible = false;
          this.snapGuideSec = null;
          this._pendingSkimSec = null;
          this._syncSkimmerDom(false, 0);
        }
      },

      onTimelineMouseMove(ev) {
        if (this._dragState && ev && typeof ev.buttons === "number" && (ev.buttons & 1) === 0) {
          this.onWindowMouseUp(ev);
        }
        if (!this.skimmingEnabled || this._dragState) return;
        if (ev.target && ev.target.closest && ev.target.closest(".pkg-track-header")) {
          this.onTimelineMouseLeave();
          return;
        }
        const rawSec = this._clientXToTimelineSec(ev.clientX);
        const sec = this.snapEnabled ? this.snapSec(rawSec, "__skimmer__") : rawSec;
        _live.skimmerVisible = true;
        _live.skimmerSec = sec;
        this._syncSkimmerDom(true, sec);
        if (!this.isPlaying) {
          this._syncLiveSubtitleDom(sec, false);
        }

        const nowMs = performance.now();
        const ov = this._activeOverlaySignature(sec);
        if (!this.skimmerVisible || ov.sig !== _live.lastActiveCueSig || ov.hasKf || (ov.hasWebcode && nowMs - _live.lastReactiveSkimAt > 45) || (nowMs - _live.lastReactiveSkimAt > 140)) {
          _live.lastActiveCueSig = ov.sig;
          _live.lastReactiveSkimAt = nowMs;
          this.skimmerVisible = true;
          this.skimmerSec = sec;
          this.skimmerPx = this.secToPx(sec);
        }

        const vid = this.$refs.refVideo;
        if (!this.isPlaying && vid && this.videoUrl) {
          if (vid.readyState === 0) {
            this.recoverVideoElement(true);
          } else if (vid.seeking || (nowMs - _live.lastSkimSeekAt) < 48) {
            this._pendingSkimSec = sec;
          } else if (Math.abs(vid.currentTime - sec) > 0.03) {
            _live.lastSkimSeekAt = nowMs;
            this._pendingSkimSec = null;
            try { vid.currentTime = sec; } catch (_e) {}
          }
          this.syncWebcodeOverlayFrame(sec);
          this.syncBrollOverlayFrame(sec);
        }
      },

      onTimelineMouseLeave() {
        _live.skimmerVisible = false;
        this.skimmerVisible = false;
        this.snapGuideSec = null;
        this._pendingSkimSec = null;
        this._syncSkimmerDom(false, 0);
        if (!this.isPlaying) {
          this._syncLiveSubtitleDom(_live.playSec, false);
        }
        const vid = this.$refs.refVideo;
        const backSec = _live.playSec || this.currentTime;
        if (!this.isPlaying && vid && this.videoUrl) {
          if (vid.readyState === 0) {
            this.recoverVideoElement(true);
          } else if (Math.abs(vid.currentTime - backSec) > 0.03) {
            try { vid.currentTime = backSec; } catch (_e) {}
          }
          this.syncWebcodeOverlayFrame(backSec);
          this.syncBrollOverlayFrame(backSec);
        }
      },

      clearTimelineSelection() {
        this.selectedSubId = "";
        this.selectedSubIds = [];
        this.selectedTitleId = "";
        this.selectedWebcodeId = "";
        this.selectedBrollId = "";
        this.selectedStickerId = "";
        this.selectedClipId = "";
        this.selectedClipIds = [];
        if (this.editingTrackNameKey) {
          try {
            const inp = document.querySelector(`[data-track-rename="${this.editingTrackNameKey}"]`);
            if (inp && typeof inp.blur === "function") inp.blur();
          } catch (_e) {}
          this.editingTrackNameKey = "";
        }
      },

      onRulerMouseDown(ev) {
        const tag = (ev.target && ev.target.tagName || "").toUpperCase();
        if (tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
          ev.preventDefault();
          try { window.getSelection()?.removeAllRanges?.(); } catch (_e) {}
        }
        if (this.editingTrackNameKey) {
          try {
            const inp = document.querySelector(`[data-track-rename="${this.editingTrackNameKey}"]`);
            if (inp && typeof inp.blur === "function") inp.blur();
          } catch (_e) {}
          this.editingTrackNameKey = "";
        }
        const rawSec = this._clientXToTimelineSec(ev.clientX);
        const sec = this.snapEnabled ? this.snapSec(rawSec, "__playhead__") : rawSec;
        this.seekTo(sec < this.pxToSec(6) ? 0 : sec);
        this._dragState = { type: "playhead" };
      },

      startPlayheadDrag(_ev) {
        this._dragState = { type: "playhead" };
      },

      onTimelineMouseDown(ev) {
        if (ev.button !== 0) return;
        const tag = (ev.target && ev.target.tagName || "").toUpperCase();
        if (tag !== "INPUT" && tag !== "TEXTAREA" && tag !== "SELECT") {
          ev.preventDefault();
          try { window.getSelection()?.removeAllRanges?.(); } catch (_e) {}
        }
        if (this.editingTrackNameKey && !(ev.target && ev.target.hasAttribute && ev.target.hasAttribute("data-track-rename"))) {
          try {
            const inp = document.querySelector(`[data-track-rename="${this.editingTrackNameKey}"]`);
            if (inp && typeof inp.blur === "function") inp.blur();
          } catch (_e) {}
          this.editingTrackNameKey = "";
        }
        if (ev.target && ev.target.closest && ev.target.closest(".pkg-track-header, [data-no-timeline-seek], button, input, select, textarea, a")) {
          return;
        }
        const sec = this._clientXToTimelineSec(ev.clientX);
        if (this.toolMode === "range") {
          this.rangeIn = sec;
          this.rangeOut = sec;
          this._dragState = { type: "range-create", anchor: sec };
          return;
        }
        const el = this.$refs.timelineScroll;
        const rect = el.getBoundingClientRect();
        const x = ev.clientX - rect.left + el.scrollLeft;
        const y = ev.clientY - rect.top + el.scrollTop;
        this._dragState = { type: "marquee-or-seek", startX: x, startY: y, startSec: sec, moved: false };
      },

      startRangeEdgeDrag(_ev, edge) {
        this._dragState = { type: "range-edge", edge };
      },

      startTrackHeightDrag(ev, key) {
        this._dragState = { type: "track-height", key, startY: ev.clientY, startH: this.trackBaseHeights[key] || 56 };
      },

      startLeftPaneSplitterDrag(ev) {
        document.body.classList.add("is-resizing-pane");
        this._dragState = { type: "left-pane-split", startX: ev.clientX, startW: this.leftPaneWidthPx };
      },

      startMonitorHeightDrag(ev) {
        document.body.classList.add("is-resizing-pane");
        this._dragState = { type: "monitor-height-split", startY: ev.clientY, startH: this.monitorHeightPx };
      },

      startPaneSplitterDrag(ev) {
        document.body.classList.add("is-resizing-pane");
        if (this.monitorLayoutMode === "vertical") {
          // Leftmost splitter in dual-column vertical mode adjusts ONLY the Monitor width
          this._dragState = { type: "vertical-monitor-split", startX: ev.clientX, startW: this.verticalPaneWidthPx };
        } else {
          this._dragState = { type: "pane-split", startX: ev.clientX, startW: this.rightPaneWidthPx };
        }
      },

      isSubSelected(id) {
        return this.selectedSubId === id || this.selectedSubIds.includes(id);
      },

      toggleSelectAllSubtitles(laneIdx) {
        const hasLane = laneIdx !== undefined;
        const targetSubs = hasLane ? this.subtitles.filter((s) => Number(s.lane || 0) === Number(laneIdx)) : this.subtitles;
        if (!targetSubs.length) return;
        const laneIds = targetSubs.map((s) => s.id);
        const allSelected = laneIds.every((id) => this.selectedSubIds.includes(id));
        if (allSelected) {
          const drop = new Set(laneIds);
          this.selectedSubIds = this.selectedSubIds.filter((id) => !drop.has(id));
          if (drop.has(this.selectedSubId)) this.selectedSubId = this.selectedSubIds[0] || "";
        } else {
          const merged = new Set([...this.selectedSubIds, ...laneIds]);
          this.selectedSubIds = Array.from(merged);
          this.selectedSubId = laneIds[0] || "";
        }
      },

      _selectClipsInMarquee(mb) {
        const el = this.$refs.timelineScroll;
        if (!el || !mb) return;
        const rect = el.getBoundingClientRect();
        const bLeft = rect.left - el.scrollLeft + mb.left;
        const bTop = rect.top - el.scrollTop + mb.top;
        const bRight = bLeft + mb.width;
        const bBottom = bTop + mb.height;

        const subHit = [];
        el.querySelectorAll("[data-sub-box-id]").forEach((node) => {
          const r = node.getBoundingClientRect();
          if (r.right >= bLeft && r.left <= bRight && r.bottom >= bTop && r.top <= bBottom) {
            const sid = node.getAttribute("data-sub-box-id");
            if (sid) subHit.push(sid);
          }
        });

        const clipHit = [];
        el.querySelectorAll("[data-clip-box-id]").forEach((node) => {
          const r = node.getBoundingClientRect();
          if (r.right >= bLeft && r.left <= bRight && r.bottom >= bTop && r.top <= bBottom) {
            const cid = node.getAttribute("data-clip-box-id");
            if (cid) clipHit.push(cid);
          }
        });

        this.selectedSubIds = subHit;
        if (subHit.length > 0) this.selectedSubId = subHit[0];
        this.selectedClipIds = clipHit;
        if (clipHit.length > 0) this.selectedClipId = clipHit[0];
      },

      selectAllActiveLaneSubtitles() {
        const cur = this.selectedSubtitleCue();
        const lane = cur ? Number(cur.lane || 0) : 0;
        this.toggleSelectAllSubtitles(lane);
      },

      onSubListScroll(ev) {
        const top = ev && ev.target ? Number(ev.target.scrollTop || 0) : 0;
        if (this._subScrollRaf) return;
        this._subScrollRaf = requestAnimationFrame(() => {
          this._subScrollRaf = 0;
          this.subListScrollTop = top;
        });
      },

      visibleInspectorSubtitles() {
        if (this.inspectorView !== "primary:subtitle") return [];
        const list = this.filteredSubtitles();
        if (!list.length) return [];
        if ((this.subSearchQuery || "").trim() || list.length <= 42) {
          return list.map((sub, idx) => ({ sub, idx }));
        }
        const ROW_H = 94;
        const startIdx = Math.max(0, Math.floor((this.subListScrollTop || 0) / ROW_H) - 6);
        const endIdx = Math.min(list.length, startIdx + 34);
        const out = [];
        for (let i = startIdx; i < endIdx; i++) {
          out.push({ sub: list[i], idx: i });
        }
        return out;
      },

      subVirtualPadStyle() {
        if (this.inspectorView !== "primary:subtitle") {
          return { paddingTop: "0px", paddingBottom: "0px" };
        }
        const list = this.filteredSubtitles();
        if ((this.subSearchQuery || "").trim() || list.length <= 42) {
          return { paddingTop: "0px", paddingBottom: "0px" };
        }
        const ROW_H = 94;
        const startIdx = Math.max(0, Math.floor((this.subListScrollTop || 0) / ROW_H) - 6);
        const endIdx = Math.min(list.length, startIdx + 34);
        return {
          paddingTop: `${startIdx * ROW_H}px`,
          paddingBottom: `${Math.max(0, (list.length - endIdx) * ROW_H)}px`,
        };
      },

      scrollToSubtitleCard(subId, focusInput) {
        if (this.inspectorView === "primary:subtitle" && !(this.subSearchQuery || "").trim()) {
          const listData = this.filteredSubtitles();
          const hitIdx = listData.findIndex((s) => s.id === subId);
          if (hitIdx >= 0) {
            const approxTop = Math.max(0, hitIdx * 94 - 4);
            this.subListScrollTop = approxTop;
            if (this.$refs.subtitleListScroll) {
              this.$refs.subtitleListScroll.scrollTop = approxTop;
            }
          }
        }
        this.$nextTick(() => {
          const list = this.$refs.subtitleListScroll;
          const card = list ? list.querySelector(`[data-sub-card-id="${subId}"]`) : document.querySelector(`[data-sub-card-id="${subId}"]`);
          if (card) {
            if (list) {
              const listRect = list.getBoundingClientRect();
              const cardRect = card.getBoundingClientRect();
              const targetTop = Math.max(0, list.scrollTop + (cardRect.top - listRect.top) - 4);
              list.scrollTo({ top: targetTop, behavior: "smooth" });
            } else {
              card.scrollIntoView({ block: "start", behavior: "smooth" });
            }
            if (focusInput) {
              const inp = card.querySelector("input");
              if (inp) inp.focus({ preventScroll: true });
            }
          }
        });
      },

      onSubtitleClipMouseDown(ev, sub) {
        if (ev.button !== 0) return;
        this.activateWorkspacePane("timeline", ev);
        if (ev.metaKey || ev.ctrlKey) {
          const idx = this.selectedSubIds.indexOf(sub.id);
          if (idx >= 0) {
            this.selectedSubIds.splice(idx, 1);
          } else {
            this.selectedSubIds = [...this.selectedSubIds, sub.id];
          }
          this.selectedSubId = this.selectedSubIds[this.selectedSubIds.length - 1] || "";
        } else {
          this.selectedSubId = sub.id;
          this.selectedSubIds = [sub.id];
        }
        this.selectedTitleId = "";
        this.selectedWebcodeId = "";
        this.selectedBrollId = "";
        if (this.toolMode === "blade") {
          const cutSec = this._clientXToTimelineSec(ev.clientX);
          this.splitSubtitleAtSec(sub, cutSec);
          return;
        }
        const inPrimary = String(this.inspectorView || "").startsWith("primary:");
        if (inPrimary) {
          if (this.inspectorView === "primary:subtitle") {
            this.scrollToSubtitleCard(sub.id, false);
          }
        } else {
          this.inspectorView = "clip:text";
        }
        this.startGenericDrag(ev, "subtitle", sub, "move");
      },

      getSubtitleEdgeInfo(ev, sub, side) {
        const lane = Number(sub.lane || 0);
        const sameLane = this.subtitles
          .filter((s) => Number(s.lane || 0) === lane)
          .sort((a, b) => Number(a.start) - Number(b.start));
        const idx = sameLane.findIndex((s) => s.id === sub.id);
        const el = ev.currentTarget;
        const rect = el ? el.getBoundingClientRect() : null;
        if (side === "right") {
          const nxt = idx >= 0 && idx + 1 < sameLane.length ? sameLane[idx + 1] : null;
          const adj = Boolean(nxt && Math.abs(Number(nxt.start) - Number(sub.end)) <= 0.08);
          if (!adj) return { mode: "trim-right-solo", cursorClass: "cursor-trim-left-out", partner: null, partnerSide: "" };
          const dist = rect ? Math.abs(rect.right - ev.clientX) : 0;
          if (dist <= 5) return { mode: "ripple-joint", cursorClass: "cursor-trim-roll", partner: nxt, partnerSide: "right" };
          return { mode: "trim-right-solo", cursorClass: "cursor-trim-left-out", partner: null, partnerSide: "" };
        }
        const prv = idx > 0 ? sameLane[idx - 1] : null;
        const adj = Boolean(prv && Math.abs(Number(sub.start) - Number(prv.end)) <= 0.08);
        if (!adj) return { mode: "trim-left-solo", cursorClass: "cursor-trim-right-in", partner: null, partnerSide: "" };
        const dist = rect ? Math.abs(ev.clientX - rect.left) : 0;
        if (dist <= 5) return { mode: "ripple-joint", cursorClass: "cursor-trim-roll", partner: prv, partnerSide: "left" };
        return { mode: "trim-left-solo", cursorClass: "cursor-trim-right-in", partner: null, partnerSide: "" };
      },

      updateSubtitleEdgeCursor(ev, sub, side) {
        const el = ev.currentTarget;
        if (!el) return;
        const info = this.getSubtitleEdgeInfo(ev, sub, side);
        el.classList.remove("cursor-trim-roll", "cursor-trim-left-out", "cursor-trim-right-in");
        el.classList.add(info.cursorClass);
      },

      startSubtitleEdgeDrag(ev, sub, side) {
        if (ev.button !== 0) return;
        const info = this.getSubtitleEdgeInfo(ev, sub, side);
        this.selectedSubId = sub.id;
        this.selectedSubIds = [sub.id];
        this.selectedTitleId = "";
        this.selectedWebcodeId = "";
        this.selectedBrollId = "";
        this.selectedStickerId = "";
        const normMode = info.mode === "ripple-joint"
          ? (info.partnerSide === "left" ? "trim-left" : "trim-right")
          : info.mode;
        this._dragState = {
          type: "generic-clip",
          kind: "subtitle",
          item: sub,
          origItem: sub,
          mode: normMode,
          isDuplicate: false,
          startX: ev.clientX,
          startY: ev.clientY,
          origLane: Number(sub.lane || 0),
          origStart: Number(sub.start),
          origEnd: Number(sub.end),
          ripplePartner: info.partner,
          ripplePartnerSide: info.partnerSide,
          origPartnerStart: info.partner ? Number(info.partner.start) : 0,
          origPartnerEnd: info.partner ? Number(info.partner.end) : 0,
          moved: false,
          _newLaneDwellKey: "",
          _newLaneDwellSince: 0,
          _preUndo: this._captureUndoState(),
        };
      },

      _selectSingleItem(kind, item) {
        const inPrimary = String(this.inspectorView || "").startsWith("primary:");
        if (kind === "subtitle") {
          this.selectedSubId = item.id;
          this.selectedSubIds = [item.id];
          this.selectedTitleId = "";
          this.selectedWebcodeId = "";
          this.selectedBrollId = "";
          this.selectedStickerId = "";
        } else if (kind === "title") {
          this.selectedTitleId = item.id;
          this.selectedSubId = "";
          this.selectedWebcodeId = "";
          this.selectedBrollId = "";
          this.selectedStickerId = "";
          if (!inPrimary) this.inspectorView = "clip:text";
        } else if (kind === "webcode") {
          this.selectedWebcodeId = item.id;
          this.selectedSubId = "";
          this.selectedTitleId = "";
          this.selectedBrollId = "";
          this.selectedStickerId = "";
          if (!inPrimary) this.inspectorView = "clip:text";
        } else if (kind === "broll") {
          this.selectedBrollId = item.id;
          this.selectedSubId = "";
          this.selectedTitleId = "";
          this.selectedWebcodeId = "";
          this.selectedStickerId = "";
          if (!inPrimary) this.inspectorView = "clip:transform";
        } else if (kind === "sticker") {
          this.selectedStickerId = item.id;
          this.selectedSubId = "";
          this.selectedTitleId = "";
          this.selectedWebcodeId = "";
          this.selectedBrollId = "";
          if (!inPrimary) this.inspectorView = "clip:transform";
        }
      },

      _applyDragDuplicate(wantClone) {
        const st = this._dragState;
        if (!st) return;
        if (st.type === "generic-clip" && st.mode === "move" && st.origItem) {
          if (wantClone && !st.isDuplicate) {
            const curStart = st.item.start;
            const curEnd = st.item.end;
            const curLane = st.item.lane;
            st.origItem.start = st.origStart;
            st.origItem.end = st.origEnd;
            st.origItem.lane = st.origLane;
            const clone = JSON.parse(JSON.stringify(st.origItem));
            clone.id = makeId(st.kind === "subtitle" ? "sub" : (st.kind === "title" ? "ttl" : (st.kind === "broll" ? "br" : (st.kind === "sticker" ? "stk" : "wc"))));
            clone.start = curStart;
            clone.end = curEnd;
            clone.lane = curLane;
            if (st.kind === "subtitle") this.subtitles.push(clone);
            else if (st.kind === "title") this.titleClips.push(clone);
            else if (st.kind === "webcode") this.webcodeClips.push(clone);
            else if (st.kind === "broll") this.brollClips.push(clone);
            else if (st.kind === "sticker") this.stickerClips.push(clone);
            st.item = clone;
            st.isDuplicate = true;
            this._selectSingleItem(st.kind, clone);
          } else if (!wantClone && st.isDuplicate && st.item !== st.origItem) {
            const curStart = st.item.start;
            const curEnd = st.item.end;
            const curLane = st.item.lane;
            const dropId = st.item.id;
            if (st.kind === "subtitle") this.subtitles = this.subtitles.filter((x) => x.id !== dropId);
            else if (st.kind === "title") this.titleClips = this.titleClips.filter((x) => x.id !== dropId);
            else if (st.kind === "webcode") this.webcodeClips = this.webcodeClips.filter((x) => x.id !== dropId);
            else if (st.kind === "broll") this.brollClips = this.brollClips.filter((x) => x.id !== dropId);
            else if (st.kind === "sticker") this.stickerClips = this.stickerClips.filter((x) => x.id !== dropId);
            st.origItem.start = curStart;
            st.origItem.end = curEnd;
            st.origItem.lane = curLane;
            st.item = st.origItem;
            st.isDuplicate = false;
            this._selectSingleItem(st.kind, st.origItem);
          }
        } else if (st.type === "audio-clip" && st.mode === "clip-move" && st.origClip) {
          if (wantClone && !st.isDuplicate) {
            const curStart = st.clip.start_sec;
            const curLane = st.clip.lane;
            st.origClip.start_sec = st.origStart;
            st.origClip.lane = st.origLane;
            const clone = JSON.parse(JSON.stringify(st.origClip));
            clone.clip_id = makeId("ac");
            if (Array.isArray(clone.keyframes)) {
              clone.keyframes = clone.keyframes.map((k) => ({ ...k, id: makeId("kf") }));
            }
            clone.start_sec = curStart;
            clone.lane = curLane;
            this.clips.push(clone);
            this._preloadClipAudioBuffer(clone);
            this._ensureClipHiresPeaks(clone);
            st.clip = clone;
            st.isDuplicate = true;
            this.selectedClipId = clone.clip_id;
            this.selectedClipIds = [clone.clip_id];
            this.renderAllWaveforms(true);
          } else if (!wantClone && st.isDuplicate && st.clip !== st.origClip) {
            const curStart = st.clip.start_sec;
            const curLane = st.clip.lane;
            const dropId = st.clip.clip_id;
            this.clips = this.clips.filter((x) => x.clip_id !== dropId);
            st.origClip.start_sec = curStart;
            st.origClip.lane = curLane;
            st.clip = st.origClip;
            st.isDuplicate = false;
            this.selectedClipId = st.origClip.clip_id;
            this.selectedClipIds = [st.origClip.clip_id];
            this.renderAllWaveforms(true);
          }
        }
      },

      startGenericDrag(ev, kind, item, mode) {
        if (ev.button !== 0) return;
        const origItem = item;
        this._selectSingleItem(kind, item);
        let ripplePartner = null;
        let ripplePartnerSide = "";
        if (kind === "subtitle" && (mode === "trim-left" || mode === "trim-right" || mode === "ripple-joint")) {
          const lane = Number(item.lane || 0);
          const sameLane = this.subtitles.filter((s) => Number(s.lane || 0) === lane).sort((a, b) => Number(a.start) - Number(b.start));
          const idx = sameLane.findIndex((s) => s.id === item.id);
          if (idx >= 0) {
            if ((mode === "trim-right" || mode === "ripple-joint") && idx + 1 < sameLane.length) {
              const nxt = sameLane[idx + 1];
              if (Math.abs(Number(nxt.start) - Number(item.end)) <= 0.08) {
                ripplePartner = nxt;
                ripplePartnerSide = "right";
              }
            } else if (mode === "trim-left" && idx > 0) {
              const prv = sameLane[idx - 1];
              if (Math.abs(Number(item.start) - Number(prv.end)) <= 0.08) {
                ripplePartner = prv;
                ripplePartnerSide = "left";
              }
            }
          }
        }
        this._dragState = {
          type: "generic-clip",
          kind,
          item,
          origItem,
          mode: mode === "ripple-joint" ? (ripplePartnerSide === "left" ? "trim-left" : "trim-right") : mode,
          isDuplicate: false,
          startX: ev.clientX,
          startY: ev.clientY,
          origLane: Number(item.lane || 0),
          origStart: Number(item.start),
          origEnd: Number(item.end),
          ripplePartner,
          ripplePartnerSide,
          origPartnerStart: ripplePartner ? Number(ripplePartner.start) : 0,
          origPartnerEnd: ripplePartner ? Number(ripplePartner.end) : 0,
          moved: false,
          _newLaneDwellKey: "",
          _newLaneDwellSince: 0,
          _preUndo: this._captureUndoState(),
        };
        if (mode === "move" && ev.altKey && origItem) {
          this._applyDragDuplicate(true);
        }
      },

      startClipDrag(ev, clip, mode) {
        if (ev.button !== 0) return;
        const origClip = clip;
        this.selectedClipId = clip.clip_id;
        if (!this.selectedClipIds.includes(clip.clip_id) || ev.altKey) {
          this.selectedClipIds = [clip.clip_id];
        }
        const inPrimary = String(this.inspectorView || "").startsWith("primary:");
        if (!inPrimary) {
          this.inspectorView = "clip:audio";
        }
        this._dragState = {
          type: "audio-clip",
          clip,
          origClip,
          mode,
          isDuplicate: false,
          startX: ev.clientX,
          startY: ev.clientY,
          origLane: Number(clip.lane || 0),
          origStart: Number(clip.start_sec),
          origDur: Number(clip.duration_sec),
          origTrim: Number(clip.trim_start_sec || 0),
          moved: false,
          _newLaneDwellKey: "",
          _newLaneDwellSince: 0,
          _preUndo: this._captureUndoState(),
        };
        if (mode === "clip-move" && ev.altKey && origClip) {
          this._applyDragDuplicate(true);
        }
      },

      startFadeDrag(ev, clip, side) {
        this._dragState = {
          type: "fade-drag",
          clip,
          side,
          startX: ev.clientX,
          origFade: Number(side === "in" ? clip.fade_in || 0 : clip.fade_out || 0),
        };
      },

      startKeyframeDrag(ev, targetId, kf) {
        if (targetId !== "ref") {
          const clip = this.clips.find((x) => x.clip_id === targetId);
          if (clip && clip.duck_enabled) {
            this.showToast("当前开启了人声闪避保护，请先关闭闪避再手动调节关键帧", "info");
            return;
          }
        }
        this.selectedKeyframe = { target: targetId, kfId: kf.id };
        this._dragState = {
          type: "kf-drag",
          targetId,
          kf,
          startX: ev.clientX,
          startY: ev.clientY,
          origTime: Number(kf.time_sec),
          origDb: Number(kf.db),
        };
      },

      _resolveDwellTargetLane(st, laneTrack, desiredLane, overTimeline) {
        const curMax = Math.max(0, Number((this.extraTrackLanes && this.extraTrackLanes[laneTrack]) || 1) - 1);
        const now = performance.now();
        if (!overTimeline) {
          st._newLaneDwellKey = "";
          st._newLaneDwellSince = 0;
          return null;
        }
        if (desiredLane <= curMax) {
          st._newLaneDwellKey = "";
          st._newLaneDwellSince = 0;
          return Math.max(0, desiredLane);
        }
        const key = `${laneTrack}:${desiredLane}`;
        if (st._newLaneDwellKey !== key) {
          st._newLaneDwellKey = key;
          st._newLaneDwellSince = now;
          return curMax;
        }
        if (now - Number(st._newLaneDwellSince || now) < 1200) {
          return curMax;
        }
        const nextLane = Math.min(7, curMax + 1);
        this.extraTrackLanes = { ...this.extraTrackLanes, [laneTrack]: nextLane + 1 };
        st._newLaneDwellSince = now;
        return nextLane;
      },

      onWindowMouseMove(ev) {
        const st = this._dragState;
        if (!st) return;
        if (ev && typeof ev.buttons === "number" && (ev.buttons & 1) === 0) {
          this.onWindowMouseUp(ev);
          return;
        }

        if (st.type === "playhead") {
          const rawSec = this._clientXToTimelineSec(ev.clientX);
          const sec = this.snapEnabled ? this.snapSec(rawSec, "__playhead__") : rawSec;
          this.seekTo(sec < this.pxToSec(8) ? 0 : sec);
        } else if (st.type === "stash-resize") {
          const dy = st.startY - ev.clientY;
          this.stashDrawerHeight = Math.max(150, Math.min(580, Math.round(st.origH + dy)));
        } else if (st.type === "ai-input-resize") {
          const dy = st.startY - ev.clientY;
          this.aiChatInputHeight = Math.max(54, Math.min(280, Math.round(st.origH + dy)));
        } else if (st.type === "left-pane-split") {
          const nextW = Math.max(240, Math.min(760, Math.round(st.startW + (ev.clientX - st.startX))));
          st.pendingVal = nextW;
          if (!this._paneResizeRaf) {
            this._paneResizeRaf = requestAnimationFrame(() => {
              this._paneResizeRaf = 0;
              if (!this._dragState || this._dragState.type !== "left-pane-split") return;
              this.leftPaneWidthPx = this._dragState.pendingVal;
              const sc = this.$refs.timelineScroll;
              if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
              const mMin = this.minZoomPxPerSec();
              if (this.zoomPxPerSec < mMin) this.zoomPxPerSec = mMin;
              this.checkLibTabsOverflow();
            });
          }
        } else if (st.type === "monitor-height-split") {
          const nextH = Math.max(200, Math.min(640, Math.round(st.startH + (ev.clientY - st.startY))));
          st.pendingVal = nextH;
          if (!this._paneResizeRaf) {
            this._paneResizeRaf = requestAnimationFrame(() => {
              this._paneResizeRaf = 0;
              if (!this._dragState || this._dragState.type !== "monitor-height-split") return;
              this.monitorHeightPx = this._dragState.pendingVal;
              this.updateMonitorFrameMetrics();
            });
          }
        } else if (st.type === "settings-resize") {
          const dx = ev.clientX - st.startX;
          const dy = ev.clientY - st.startY;
          this.settingsDialogSize = {
            w: Math.max(680, Math.min(Math.round(window.innerWidth * 0.95), Math.round(st.origW + dx))),
            h: Math.max(460, Math.min(Math.round(window.innerHeight * 0.92), Math.round(st.origH + dy))),
          };
        } else if (st.type === "monitor-guide-drag") {
          const frameEl = this.$refs.monitorStage && this.$refs.monitorStage.querySelector(".monitor-video-frame");
          const rect = frameEl ? frameEl.getBoundingClientRect() : null;
          if (rect && rect.width > 20 && rect.height > 20) {
            const pct = st.guide.axis === "h"
              ? ((ev.clientY - rect.top) / rect.height) * 100
              : ((ev.clientX - rect.left) / rect.width) * 100;
            st.guide.pct = Math.max(-2, Math.min(102, Math.round(pct * 10) / 10));
            this.activeGuideDrag = { id: st.guide.id, axis: st.guide.axis, pct: st.guide.pct };
          }
        } else if (st.type === "monitor-clip-scale") {
          const deltaPx = (ev.clientX - st.startX) + (ev.clientY - st.startY) * 0.5;
          if (Math.abs(deltaPx) > 2) st.moved = true;
          const c = st.clip;
          if (c) {
            if (!c.transform) c.transform = { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 };
            c.transform.scale = Math.max(25, Math.min(350, Math.round(st.origScale + deltaPx * 0.45)));
          }
        } else if (st.type === "range-create") {
          const cur = this._clientXToTimelineSec(ev.clientX);
          this.rangeIn = Math.min(st.anchor, cur);
          this.rangeOut = Math.max(st.anchor, cur);
          this._syncToolbarTimecodeDom();
        } else if (st.type === "range-edge") {
          const cur = this._clientXToTimelineSec(ev.clientX);
          if (st.edge === "left") this.rangeIn = Math.min(this.rangeOut - 0.1, Math.max(0, cur));
          else this.rangeOut = Math.max(this.rangeIn + 0.1, cur);
          this._syncToolbarTimecodeDom();
        } else if (st.type === "track-height") {
          const dy = ev.clientY - st.startY;
          this.trackBaseHeights[st.key] = Math.max(28, Math.min(180, Math.round((st.startH + dy) / this.trackHeightScale)));
          this.renderAllWaveforms();
        } else if (st.type === "pane-split" || st.type === "vertical-monitor-split" || st.type === "vertical-split") {
          const nextW = st.type === "vertical-monitor-split"
            ? Math.max(220, Math.min(620, Math.round(st.startW + (st.startX - ev.clientX))))
            : Math.max(320, Math.min(720, Math.round(st.startW + (st.startX - ev.clientX))));
          st.pendingVal = nextW;
          st.pendingType = st.type;
          if (!this._paneResizeRaf) {
            this._paneResizeRaf = requestAnimationFrame(() => {
              this._paneResizeRaf = 0;
              if (!this._dragState) return;
              if (this._dragState.pendingType === "vertical-monitor-split") {
                this.verticalPaneWidthPx = this._dragState.pendingVal;
              } else if (this._dragState.pendingType === "pane-split" || this._dragState.pendingType === "vertical-split") {
                this.rightPaneWidthPx = this._dragState.pendingVal;
              }
              const sc = this.$refs.timelineScroll;
              if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
              const mMin = this.minZoomPxPerSec();
              if (this.zoomPxPerSec < mMin) this.zoomPxPerSec = mMin;
              this.updateMonitorFrameMetrics();
            });
          }
        } else if (st.type === "pip-move") {
          const maxX = Math.max(20, window.innerWidth - this.pipPos.w - 12);
          const maxY = Math.max(70, window.innerHeight - 190);
          this.pipPos.x = Math.max(12, Math.min(maxX, st.origX + (ev.clientX - st.startX)));
          this.pipPos.y = Math.max(70, Math.min(maxY, st.origY + (ev.clientY - st.startY)));
        } else if (st.type === "pip-resize") {
          const dx = st.startX - ev.clientX;
          const dy = st.startY - ev.clientY;
          const delta = Math.abs(dx) >= Math.abs(dy) ? dx : Math.round(dy * (16 / 9));
          const maxRight = st.origX + st.origW;
          const maxAllowedW = Math.min(720, Math.max(260, maxRight - 8));
          const nextW = Math.max(260, Math.min(maxAllowedW, Math.round(st.origW + delta)));
          const ar = (this.videoWidth && this.videoHeight) ? (this.videoHeight / this.videoWidth) : (9 / 16);
          const dh = Math.round((nextW - st.origW) * Math.min(1.8, Math.max(0.45, ar)));
          const maxY = Math.max(58, window.innerHeight - 190);
          this.pipPos.w = nextW;
          this.pipPos.x = Math.max(8, maxRight - nextW);
          this.pipPos.y = Math.max(58, Math.min(maxY, st.origY - dh));
          this.updateMonitorFrameMetrics();
        } else if (st.type === "monitor-text-move") {
          const dxPx = ev.clientX - st.startX;
          const dyPx = ev.clientY - st.startY;
          if (Math.abs(dxPx) > 2 || Math.abs(dyPx) > 2) st.moved = true;
          const ratio = st.stageWidth > 80 ? (1920 / st.stageWidth) : 3.0;
          this.updateActiveTextTransformProp("textX", Math.round(st.origX + dxPx * ratio));
          this.updateActiveTextTransformProp("textY", Math.round(st.origY + dyPx * ratio));
        } else if (st.type === "monitor-text-scale") {
          const deltaPx = (ev.clientX - st.startX) + (ev.clientY - st.startY) * 0.5;
          if (Math.abs(deltaPx) > 2) st.moved = true;
          const nextSc = Math.max(25, Math.min(350, Math.round(st.origScale + deltaPx * 0.45)));
          this.updateActiveTextTransformProp("textScale", nextSc);
        } else if (st.type === "monitor-clip-move") {
          const dxPx = ev.clientX - st.startX;
          const dyPx = ev.clientY - st.startY;
          if (Math.hypot(dxPx, dyPx) > 2) st.moved = true;
          const ratio = st.stageWidth > 80 ? (1920 / st.stageWidth) : 3.0;
          const c = st.clip;
          if (c) {
            if (!c.transform) c.transform = { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 };
            c.transform.x = Math.round(Math.max(-1920, Math.min(1920, st.origX + dxPx * ratio)));
            c.transform.y = Math.round(Math.max(-1080, Math.min(1080, st.origY + dyPx * ratio)));
          }
        } else if (st.type === "stash-drop") {
          if (Math.hypot(ev.clientX - st.startX, ev.clientY - st.startY) > 4) st.moved = true;
          const sc = this.$refs.timelineScroll;
          const contentEl = this.$refs.timelineContent;
          const scRect = sc ? sc.getBoundingClientRect() : null;
          const contentRect = contentEl ? contentEl.getBoundingClientRect() : null;
          const inTrackBody = Boolean(
            scRect && contentRect &&
            ev.clientX >= scRect.left + 152 && ev.clientX <= scRect.right &&
            ev.clientY >= scRect.top + 32 && ev.clientY <= scRect.bottom
          );
          if (inTrackBody && st.item) {
            const rawSec = Math.max(0, this.pxToSec(ev.clientX - scRect.left - 152 + sc.scrollLeft));
            const dur = Math.max(0.4, Number(st.item.duration || 3.0));
            const snapped = this.snapEnabled ? this.snapClipMove(rawSec, dur, "__stash_preview__") : rawSec;
            const elUnder = document.elementFromPoint(ev.clientX, ev.clientY);
            const laneEl = elUnder && elUnder.closest ? elUnder.closest("[data-lane-track]") : null;
            let track = laneEl ? (laneEl.getAttribute("data-lane-track") || "") : "";
            let lane = laneEl ? Number(laneEl.getAttribute("data-lane-index") || 0) : 0;
            let topPx = 38;
            let heightPx = 38;
            if (laneEl) {
              const lr = laneEl.getBoundingClientRect();
              topPx = Math.max(32, Math.round(lr.top - contentRect.top + 4));
              heightPx = Math.max(24, Math.round(lr.height - 8));
            } else {
              track = st.item.kind === "audio" ? (st.item.data?.track || "bgm") : (st.item.kind === "subtitle" ? "subtitle" : "overlay");
              const fallbackEl = contentEl.querySelector(`[data-lane-track="${track}"]`);
              if (fallbackEl) {
                const fr = fallbackEl.getBoundingClientRect();
                topPx = Math.max(32, Math.round(fr.top - contentRect.top + 4));
                heightPx = Math.max(24, Math.round(fr.height - 8));
              }
            }
            this.stashTimelinePreview = {
              start: round3(Math.max(0, snapped)),
              dur: round3(dur),
              topPx,
              heightPx,
              title: st.item.title || "素材片段",
              kind: st.item.kind,
              track,
              lane,
              item: st.item,
            };
          } else {
            this.stashTimelinePreview = null;
          }
          this.stashDragGhost = {
            visible: true,
            x: ev.clientX,
            y: ev.clientY,
            title: (st.item && st.item.title) || "素材片段",
          };
        } else if (st.type === "generic-clip") {
          if (st.mode === "move" && Boolean(ev.altKey) !== Boolean(st.isDuplicate)) {
            this._applyDragDuplicate(Boolean(ev.altKey));
          }
          if (Math.abs(ev.clientX - st.startX) > 3 || Math.abs(ev.clientY - st.startY) > 6) st.moved = true;
          const rawDt = (ev.clientX - st.startX) / Math.max(0.1, this.zoomPxPerSec);
          const item = st.item;
          if (st.mode === "move") {
            const dur = st.origEnd - st.origStart;
            const ns = this.snapClipMove(Math.max(0, st.origStart + rawDt), dur, item.id);
            item.start = round3(ns);
            item.end = round3(ns + dur);
            const dropEl = document.elementFromPoint(ev.clientX, ev.clientY);
            this.stashDropActive = Boolean(dropEl && dropEl.closest("[data-stash-dropzone='1']"));
            const sc = this.$refs.timelineScroll;
            const scRect = sc ? sc.getBoundingClientRect() : null;
            const overTimeline = Boolean(
              scRect && !this.stashDropActive &&
              ev.clientX >= scRect.left && ev.clientX <= scRect.right &&
              ev.clientY >= scRect.top && ev.clientY <= scRect.bottom
            );
            if (st.kind === "subtitle" || st.kind === "webcode" || st.kind === "title" || st.kind === "sticker") {
              const laneTrack = st.kind === "subtitle" ? "subtitle" : "overlay";
              const laneH = Math.max(32, this.getTrackHeight(laneTrack === "subtitle" ? "subtitle" : "webcode"));
              const laneShift = Math.round((ev.clientY - (st.startY || ev.clientY)) / laneH);
              const desired = Math.max(0, Number(st.origLane || 0) + laneShift);
              const resolved = this._resolveDwellTargetLane(st, laneTrack, desired, overTimeline);
              if (resolved !== null) item.lane = resolved;
            }
          } else if (st.mode === "trim-left" || st.mode === "trim-left-solo" || (st.mode === "ripple-joint" && st.ripplePartnerSide === "left")) {
            if ((st.mode === "trim-left" || st.mode === "ripple-joint") && st.ripplePartner && st.ripplePartnerSide === "left") {
              const p = st.ripplePartner;
              const ns = this.snapSec(
                Math.max(st.origPartnerStart + 0.12, Math.min(st.origEnd - 0.12, st.origStart + rawDt)),
                item.id
              );
              item.start = round3(ns);
              p.end = round3(ns);
            } else {
              const ns = this.snapSec(Math.max(0, Math.min(st.origEnd - 0.12, st.origStart + rawDt)), item.id);
              item.start = round3(ns);
            }
          } else if (st.mode === "trim-right" || st.mode === "trim-right-solo" || st.mode === "ripple-joint") {
            if ((st.mode === "trim-right" || st.mode === "ripple-joint") && st.ripplePartner && st.ripplePartnerSide === "right") {
              const p = st.ripplePartner;
              const ne = this.snapSec(
                Math.max(st.origStart + 0.12, Math.min(st.origPartnerEnd - 0.12, st.origEnd + rawDt)),
                item.id
              );
              item.end = round3(ne);
              p.start = round3(ne);
            } else {
              const ne = this.snapSec(Math.max(st.origStart + 0.12, st.origEnd + rawDt), item.id);
              item.end = round3(ne);
            }
          }
          if (st.kind === "webcode") this.syncWebcodeOverlayFrame();
          else if (st.kind === "broll") this.syncBrollOverlayFrame();
        } else if (st.type === "audio-clip") {
          if (st.mode === "clip-move" && Boolean(ev.altKey) !== Boolean(st.isDuplicate)) {
            this._applyDragDuplicate(Boolean(ev.altKey));
          }
          if (Math.abs(ev.clientX - st.startX) > 3 || Math.abs(ev.clientY - st.startY) > 6) st.moved = true;
          const rawDt = (ev.clientX - st.startX) / Math.max(0.1, this.zoomPxPerSec);
          const c = st.clip;
          if (st.mode === "clip-move") {
            c.start_sec = round3(this.snapClipMove(Math.max(0, st.origStart + rawDt), c.duration_sec, c.clip_id));
            const dropEl = document.elementFromPoint(ev.clientX, ev.clientY);
            this.stashDropActive = Boolean(dropEl && dropEl.closest("[data-stash-dropzone='1']"));
            const sc = this.$refs.timelineScroll;
            const scRect = sc ? sc.getBoundingClientRect() : null;
            const overTimeline = Boolean(
              scRect && !this.stashDropActive &&
              ev.clientX >= scRect.left && ev.clientX <= scRect.right &&
              ev.clientY >= scRect.top && ev.clientY <= scRect.bottom
            );
            const laneH = Math.max(36, this.getTrackHeight(c.track));
            const laneShift = Math.round((ev.clientY - st.startY) / laneH);
            const desired = Math.max(0, Math.min(7, st.origLane + laneShift));
            const resolved = this._resolveDwellTargetLane(st, c.track, desired, overTimeline);
            if (resolved !== null) c.lane = resolved;
            this.renderAllWaveformsIfNeeded();
          } else if (st.mode === "clip-trim-right") {
            c.duration_sec = round3(Math.max(0.25, Math.min(c.asset_duration || 300, st.origDur + rawDt)));
            this.renderAllWaveforms(true);
          } else if (st.mode === "clip-trim-left") {
            const maxDelta = st.origDur - 0.25;
            const delta = Math.max(-st.origTrim, Math.min(maxDelta, rawDt));
            c.start_sec = round3(Math.max(0, st.origStart + delta));
            c.trim_start_sec = round3(Math.max(0, st.origTrim + delta));
            c.duration_sec = round3(st.origDur - delta);
            this.renderAllWaveforms(true);
          }
        } else if (st.type === "mixer-kf-drag") {
          const dt = (ev.clientX - st.startX) / Math.max(0.1, this.zoomPxPerSec);
          const dy = ev.clientY - st.startY;
          const dur = Math.max(0.1, Number(st.clip.duration_sec || 1));
          st.kf.time_sec = round3(Math.max(0, Math.min(dur, st.origTime + dt)));
          st.kf.db = Math.round(Math.max(-36, Math.min(6, st.origDb - dy * 0.28)) * 10) / 10;
          st.clip.manual_keyframes = true;
          this.syncClipAudioPlayback(false);
        } else if (st.type === "fade-drag") {
          const dt = (ev.clientX - st.startX) / Math.max(0.5, this.zoomPxPerSec);
          const c = st.clip;
          if (st.side === "in") c.fade_in = round3(Math.max(0, Math.min(c.duration_sec * 0.45, st.origFade + dt)));
          else c.fade_out = round3(Math.max(0, Math.min(c.duration_sec * 0.45, st.origFade - dt)));
        } else if (st.type === "clip-vol-line") {
          const deltaDb = Math.round(((st.startY - ev.clientY) * 0.25) * 10) / 10;
          if (Math.abs(deltaDb) > 0.05) st.moved = true;
          const c = st.clip;
          c.gain_db = Math.round(Math.max(-36, Math.min(6, st.origGain + deltaDb)) * 10) / 10;
          if (Array.isArray(c.keyframes) && Array.isArray(st.origKfs) && st.origKfs.length > 0) {
            c.keyframes = st.origKfs.map((ok) => ({
              ...ok,
              db: Math.round(Math.max(-36, Math.min(6, Number(ok.db ?? st.origGain) + deltaDb)) * 10) / 10,
            }));
          } else {
            this._recomputeClipKeyframes(c);
          }
          this.syncClipAudioPlayback(false);
        } else if (st.type === "ref-vol-line") {
          const deltaDb = Math.round(((st.startY - ev.clientY) * 0.25) * 10) / 10;
          if (Math.abs(deltaDb) > 0.05) st.moved = true;
          this.refAudioDb = Math.round(Math.max(-24, Math.min(6, st.origDb + deltaDb)) * 10) / 10;
          this.syncMixerGains();
        } else if (st.type === "kf-drag") {
          const dt = (ev.clientX - st.startX) / Math.max(0.5, this.zoomPxPerSec);
          const dy = ev.clientY - st.startY;
          if (Math.abs(ev.clientX - st.startX) > 2 || Math.abs(dy) > 2) st.moved = true;
          const clip = st.targetId !== "ref" ? this.clips.find((x) => x.clip_id === st.targetId) : null;
          const maxT = clip ? Math.max(0.1, Number(clip.duration_sec || 1)) : this.effectiveDuration();
          st.kf.time_sec = round3(Math.max(0, Math.min(maxT, st.origTime + dt)));
          st.kf.db = Math.round(Math.max(-36, Math.min(6, st.origDb - dy * 0.28)) * 10) / 10;
          if (clip) {
            clip.manual_keyframes = true;
            this.syncClipAudioPlayback(false);
          } else {
            this.syncMixerGains();
          }
        } else if (st.type === "marquee-or-seek") {
          const el = this.$refs.timelineScroll;
          const rect = el.getBoundingClientRect();
          const cx = ev.clientX - rect.left + el.scrollLeft;
          const cy = ev.clientY - rect.top + el.scrollTop;
          if (Math.hypot(cx - st.startX, cy - st.startY) > 5) {
            st.moved = true;
            this.marqueeBox = {
              left: Math.min(st.startX, cx),
              top: Math.min(st.startY, cy),
              width: Math.abs(cx - st.startX),
              height: Math.abs(cy - st.startY),
            };
            this._selectClipsInMarquee(this.marqueeBox);
          }
        }
      },

      onWindowMouseUp(ev) {
        document.body.classList.remove("is-resizing-pane");
        const st = this._dragState;
        this._dragState = null;
        this.snapGuideSec = null;
        const wasStashDrop = this.stashDropActive;
        this.stashDropActive = false;
        this.stashDragGhost = null;
        const prevStash = this.stashTimelinePreview;
        this.stashTimelinePreview = null;
        this.activeGuideDrag = null;
        if (!st) return;

        if (st.type === "monitor-guide-drag") {
          const g = st.guide;
          if (g && (g.pct < 1.5 || g.pct > 98.5)) {
            this.removeMonitorGuide(g.id);
          } else {
            this._saveCustomMonitorGuides();
          }
          return;
        }
        if (st.type === "left-pane-split" || st.type === "monitor-height-split" || st.type === "pane-split" || st.type === "vertical-monitor-split" || st.type === "vertical-split") {
          this.$nextTick(() => {
            const sc = this.$refs.timelineScroll;
            if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
            this.updateMonitorFrameMetrics();
            this.renderAllWaveforms();
          });
          return;
        }
        if (st.type === "settings-resize") {
          return;
        }

        if (st.type === "stash-drop") {
          if (prevStash) {
            this.insertStashItemAtPlayhead(st.item, round3(prevStash.start), { track: prevStash.track, lane: prevStash.lane });
            return;
          }
          const scroller = this.$refs.timelineScroll;
          if (scroller && ev) {
            const rect = scroller.getBoundingClientRect();
            const inside = ev.clientX >= rect.left + 152 && ev.clientX <= rect.right && ev.clientY >= rect.top + 32 && ev.clientY <= rect.bottom;
            if (inside) {
              const targetSec = Math.max(0, this.pxToSec(ev.clientX - rect.left - 152 + scroller.scrollLeft));
              const elUnder = document.elementFromPoint(ev.clientX, ev.clientY);
              const laneEl = elUnder && elUnder.closest ? elUnder.closest("[data-lane-track]") : null;
              const laneHint = laneEl ? {
                track: laneEl.getAttribute("data-lane-track") || "",
                lane: Number(laneEl.getAttribute("data-lane-index") || 0),
              } : null;
              this.insertStashItemAtPlayhead(st.item, round3(targetSec), laneHint);
            }
          }
          return;
        }

        if (st.type === "marquee-or-seek") {
          if (st.moved && this.marqueeBox) {
            this._selectClipsInMarquee(this.marqueeBox);
            this.marqueeBox = null;
          } else {
            this.clearTimelineSelection();
            const snapped = this.snapEnabled ? this.snapSec(st.startSec, "__playhead__") : st.startSec;
            this.snapGuideSec = null;
            this.seekTo(snapped);
          }
        } else if (st.type === "generic-clip" || st.type === "audio-clip" || st.type === "clip-vol-line" || st.type === "ref-vol-line" || st.type === "fade-drag" || st.type === "kf-drag" || st.type === "mixer-kf-drag" || st.type === "monitor-text-move" || st.type === "monitor-text-scale" || st.type === "monitor-clip-move" || st.type === "monitor-clip-scale") {
          if (wasStashDrop && st.mode === "move" && st.type === "generic-clip" && st.item) {
            if (st.isDuplicate && st.origItem && st.item !== st.origItem) {
              this.addClipToStash(st.kind, st.item);
              const dropId = st.item.id;
              if (st.kind === "subtitle") this.subtitles = this.subtitles.filter((x) => x.id !== dropId);
              else if (st.kind === "title") this.titleClips = this.titleClips.filter((x) => x.id !== dropId);
              else if (st.kind === "webcode") this.webcodeClips = this.webcodeClips.filter((x) => x.id !== dropId);
              else if (st.kind === "broll") this.brollClips = this.brollClips.filter((x) => x.id !== dropId);
              else if (st.kind === "sticker") this.stickerClips = this.stickerClips.filter((x) => x.id !== dropId);
            } else {
              st.item.start = st.origStart;
              st.item.end = st.origEnd;
              st.item.lane = st.origLane || 0;
              this.addClipToStash(st.kind, st.item);
            }
            if (st.kind === "subtitle") this._pruneEmptySubtitleLanes();
            return;
          }
          if (wasStashDrop && st.mode === "clip-move" && st.type === "audio-clip" && st.clip) {
            if (st.isDuplicate && st.origClip && st.clip !== st.origClip) {
              this.addClipToStash("audio", st.clip);
              this.clips = this.clips.filter((x) => x.clip_id !== st.clip.clip_id);
            } else {
              st.clip.start_sec = st.origStart;
              st.clip.lane = st.origLane;
              this.addClipToStash("audio", st.clip);
            }
            this.renderAllWaveforms(true);
            return;
          }
          if (st.type === "generic-clip" && st.moved && st.item) {
            if (st.kind === "webcode" || st.kind === "title" || st.kind === "sticker") {
              this._resolveOverlayLaneOverlap(st.item);
            } else if (st.kind === "subtitle") {
              this._resolveSubtitleLaneOverlap(st.item);
              this._pruneEmptySubtitleLanes();
            }
          } else if (st.type === "kf-drag") {
            if (st.targetId === "ref") {
              this.refKeyframes.sort((a, b) => Number(a.time_sec) - Number(b.time_sec));
            } else {
              const kc = this.clips.find((x) => x.clip_id === st.targetId);
              if (kc && Array.isArray(kc.keyframes)) {
                kc.keyframes.sort((a, b) => Number(a.time_sec) - Number(b.time_sec));
              }
            }
          } else if (st.type === "audio-clip" && st.moved && st.clip) {
            const movedLane = this._resolveAudioClipLaneOverlap(st.clip);
            if (st.clip.duck_enabled && !st.clip.manual_keyframes) {
              this._applySpeechDuckToClip(st.clip);
              this.syncClipAudioPlayback(false);
            }
            if (movedLane) this.renderAllWaveforms();
          }
          if (st.moved && st._preUndo) {
            this.pushUndoSnapshot(st._preUndo);
          }
          if (st.type === "generic-clip" && st.kind === "subtitle" && !st.moved && this.inspectorView === "primary:subtitle") {
            this.scrollToSubtitleCard(st.item.id, false);
          }
          this.scheduleAutoSave();
        }
      },

      startVerticalSplitDrag(ev) {
        document.body.classList.add("is-resizing-pane");
        this._dragState = { type: "vertical-split", startX: ev.clientX, startW: this.rightPaneWidthPx };
      },

      renderAllWaveformsIfNeeded() {
        return this.renderAllWaveforms(false);
      },

      renderAllWaveforms(force = true) {
        if (force) this._waveForcePending = true;
        const doForce = Boolean(force || this._waveForcePending);
        if (this._waveRaf) cancelAnimationFrame(this._waveRaf);
        this._waveRaf = requestAnimationFrame(() => {
          const isForce = Boolean(this._waveForcePending || doForce);
          this._waveForcePending = false;
          this._drawRefWaveform(isForce);
          this._drawClipWaveforms(isForce);
        });
      },

      _drawRefWaveform(force = true) {
        const canvas = this.$refs.refWaveCanvas;
        const scroller = this.$refs.timelineScroll;
        const hi = _live.refHiPeaks;
        const peaks = (hi && hi.length) ? hi : this.refWaveform;
        if (!canvas) return;
        if (!scroller || !peaks || !peaks.length) {
          const ctx = canvas.getContext("2d");
          if (ctx && canvas.width && canvas.height) {
            ctx.clearRect(0, 0, canvas.width, canvas.height);
          }
          canvas.width = 0;
          canvas.height = 0;
          canvas._waveCache = null;
          return;
        }
        const totalDur = this.duration > 0 ? this.duration : this.effectiveDuration();
        const pxPerSec = Math.max(0.1, Number(this.zoomPxPerSec || 20));
        const hiHz = Number(_live.refHiHz || 100);
        const totalW = Math.max(100, Math.round(this.secToPx(totalDur)));
        const h = Math.max(24, this.getTrackHeight("voice"));
        const needL = Math.max(0, scroller.scrollLeft);
        const needR = Math.min(totalW, scroller.scrollLeft + scroller.clientWidth);
        const prev = canvas._waveCache;
        if (
          !force &&
          prev &&
          prev.totalW === totalW &&
          prev.pxPerSec === pxPerSec &&
          prev.hiHz === hiHz &&
          prev.h === h &&
          prev.peaksLen === peaks.length &&
          prev.theme === this.theme &&
          prev.left <= needL &&
          prev.right >= needR
        ) {
          return;
        }
        const overscan = 480;
        const viewLeft = Math.max(0, Math.floor(needL - overscan));
        const viewW = Math.min(totalW - viewLeft, Math.ceil(scroller.clientWidth + overscan * 2));
        if (viewW <= 0) return;

        canvas._waveCache = { left: viewLeft, right: viewLeft + viewW, totalW, pxPerSec, hiHz, h, peaksLen: peaks.length, theme: this.theme };
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        canvas.style.left = viewLeft + "px";
        canvas.style.width = viewW + "px";
        canvas.width = Math.round(viewW * dpr);
        canvas.height = Math.round(h * dpr);

        const ctx = canvas.getContext("2d");
        ctx.scale(dpr, dpr);
        ctx.clearRect(0, 0, viewW, h);
        ctx.fillStyle = this.theme === "dark" ? "rgba(56, 189, 248, 0.56)" : "rgba(31, 92, 77, 0.48)";

        const n = peaks.length;
        const isByte = !Array.isArray(peaks);
        const mid = h / 2;
        const step = pxPerSec >= 120 ? 1 : 1.5;
        const barW = step <= 1 ? 1 : 1.2;
        for (let px = 0; px < viewW; px += step) {
          const absX0 = viewLeft + px;
          const absX1 = absX0 + step;
          let i0 = 0;
          let i1 = 0;
          if (isByte && hiHz > 0) {
            // Exact time-based 100Hz indexing: avoids linear drift when WAV duration != container video duration
            const sec0 = absX0 / pxPerSec;
            const sec1 = absX1 / pxPerSec;
            const rawI0 = Math.floor(sec0 * hiHz);
            if (rawI0 >= n) break;
            i0 = Math.max(0, rawI0);
            i1 = Math.min(n - 1, Math.max(i0, Math.ceil(sec1 * hiHz) - 1));
          } else {
            i0 = Math.min(n - 1, Math.max(0, Math.floor((absX0 / totalW) * n)));
            i1 = Math.min(n - 1, Math.max(i0, Math.ceil((absX1 / totalW) * n) - 1));
          }
          let mx = 0;
          for (let i = i0; i <= i1; i++) {
            const val = isByte ? peaks[i] / 255 : peaks[i];
            if (val > mx) mx = val;
          }
          const barH = Math.max(1.5, mx * (h - 6));
          ctx.fillRect(px, mid - barH / 2, barW, barH);
        }
      },

      _drawClipWaveforms(force = true) {
        const scroller = this.$refs.timelineScroll;
        const needL = scroller ? Math.max(0, scroller.scrollLeft) : 0;
        const needR = scroller ? (scroller.scrollLeft + scroller.clientWidth) : 100000;
        const overscan = 320;
        const vLeft = Math.max(0, needL - overscan);
        const vRight = needR + overscan;
        const dpr = Math.min(2, window.devicePixelRatio || 1);
        const canvases = document.querySelectorAll(".pkg-clip-wave-canvas");
        for (const cv of canvases) {
          const cid = cv.getAttribute("data-clip-id");
          const clip = this.clips.find((c) => c.clip_id === cid);
          if (!clip) continue;
          const cx = this.secToPx(clip.start_sec);
          const totalW = Math.max(2, Math.round(this.secToPx(clip.duration_sec)));
          if (cx + totalW < vLeft || cx > vRight) {
            if (cv.width !== 0) {
              cv.width = 0;
              cv.height = 0;
              cv._waveCache = null;
            }
            continue;
          }
          const hiKey = clip.mac_path || (clip.audio_id ? `id:${clip.audio_id}` : clip.stream_url || clip.clip_id);
          const hiObj = _live.clipHiPeaks.get(hiKey);
          const hiPeaks = (hiObj && hiObj.peaks && hiObj.peaks.length) ? hiObj.peaks : null;
          const hiHz = Number((hiObj && hiObj.hz) || 100);
          const peaks = hiPeaks || (clip.waveform_peaks || []);
          const pxPerSec = Math.max(0.1, Number(this.zoomPxPerSec || 20));
          const trimStart = Number(clip.trim_start_sec || 0);
          const clipNeedL = Math.max(0, Math.floor(needL - cx));
          const clipNeedR = Math.min(totalW, Math.ceil(needR - cx));
          const clipViewLeft = Math.max(0, Math.floor(vLeft - cx));
          const clipViewRight = Math.min(totalW, Math.ceil(vRight - cx));
          const drawW = Math.max(2, clipViewRight - clipViewLeft);
          const h = Math.max(24, cv.parentElement ? cv.parentElement.clientHeight : 44);
          const prev = cv._waveCache;
          if (
            !force &&
            prev &&
            prev.totalW === totalW &&
            prev.pxPerSec === pxPerSec &&
            prev.hiHz === hiHz &&
            prev.h === h &&
            prev.peaksLen === peaks.length &&
            prev.trimStart === trimStart &&
            prev.left <= clipNeedL &&
            prev.right >= clipNeedR
          ) {
            continue;
          }
          cv._waveCache = { left: clipViewLeft, right: clipViewRight, totalW, pxPerSec, hiHz, h, peaksLen: peaks.length, trimStart };
          cv.style.left = clipViewLeft + "px";
          cv.style.width = drawW + "px";
          cv.width = Math.round(drawW * dpr);
          cv.height = Math.round(h * dpr);
          const ctx = cv.getContext("2d");
          ctx.scale(dpr, dpr);
          ctx.clearRect(0, 0, drawW, h);
          if (!peaks.length) continue;
          ctx.fillStyle = clip.track === "sfx" ? "rgba(249, 115, 22, 0.38)" : "rgba(20, 184, 166, 0.38)";
          const n = peaks.length;
          const isByte = !Array.isArray(peaks);
          const assetDur = Math.max(Number(clip.asset_duration || clip.duration_sec || 1), trimStart + Number(clip.duration_sec || 0));
          const startRatio = Math.max(0, Math.min(1, trimStart / Math.max(0.1, assetDur)));
          const spanRatio = Math.max(0.01, Math.min(1 - startRatio, Number(clip.duration_sec || 0) / Math.max(0.1, assetDur)));
          const mid = h / 2;
          const step = pxPerSec >= 120 ? 1 : 1.5;
          const barW = step <= 1 ? 1 : 1.2;
          for (let px = 0; px < drawW; px += step) {
            let i0 = 0;
            let i1 = 0;
            if (hiPeaks && isByte && hiHz > 0) {
              const srcSec0 = trimStart + (clipViewLeft + px) / pxPerSec;
              const srcSec1 = trimStart + (clipViewLeft + px + step) / pxPerSec;
              const rawI0 = Math.floor(srcSec0 * hiHz);
              if (rawI0 >= n) break;
              i0 = Math.max(0, rawI0);
              i1 = Math.min(n - 1, Math.max(i0, Math.ceil(srcSec1 * hiHz) - 1));
            } else {
              const frac0 = startRatio + ((clipViewLeft + px) / totalW) * spanRatio;
              const frac1 = startRatio + ((clipViewLeft + px + step) / totalW) * spanRatio;
              i0 = Math.min(n - 1, Math.max(0, Math.floor(frac0 * n)));
              i1 = Math.min(n - 1, Math.max(i0, Math.ceil(frac1 * n) - 1));
            }
            let mx = 0;
            for (let i = i0; i <= i1; i++) {
              const val = isByte ? peaks[i] / 255 : peaks[i];
              if (val > mx) mx = val;
            }
            const bh = Math.max(1.5, mx * (h - 8));
            ctx.fillRect(px, mid - bh / 2, barW, bh);
          }
        }
      },

      // ----------------------------------------------------------------
      // Audio Keyframes & Mixer Logic
      // ----------------------------------------------------------------
      dbToPercentY(db) {
        const clamped = Math.max(-36, Math.min(6, Number(db || 0)));
        return Math.round(((6 - clamped) / 42) * 100);
      },

      refVolumePoints() {
        if (!this.refKeyframes.length) {
          const y = this.dbToPercentY(this.refAudioDb);
          return `0,${y} 100,${y}`;
        }
        const dur = this.effectiveDuration();
        return this.refKeyframes.map((k) => `${((k.time_sec / dur) * 100).toFixed(2)},${this.dbToPercentY(k.db)}`).join(" ");
      },

      clipVolumePoints(clip) {
        const kfs = clip.keyframes || [];
        if (kfs.length < 2) {
          const y = this.dbToPercentY(clip.gain_db || 0);
          return `0,${y} 100,${y}`;
        }
        const dur = Math.max(0.1, clip.duration_sec);
        return kfs.map((k) => `${((k.time_sec / dur) * 100).toFixed(2)},${this.dbToPercentY(k.db)}`).join(" ");
      },

      clipEnvelopePath(clip) {
        const dur = Math.max(0.1, Number(clip.duration_sec || 1));
        const kfs = clip.keyframes || [];
        const samples = 48;
        const pts = [];
        for (let i = 0; i <= samples; i++) {
          const frac = i / samples;
          const t = frac * dur;
          const db = (kfs.length >= 2) ? evalKeyframesDb(kfs, t, clip.gain_db) : Number(clip.gain_db || 0);
          const fadeMul = this._evalClipFadeGain(clip, t);
          const baseY = this.dbToPercentY(db);
          // Blend envelope Y down toward 100 proportionally to fade attenuation
          const y = fadeMul >= 0.999 ? baseY : (baseY + (100 - baseY) * (1 - fadeMul));
          pts.push(`${(frac * 100).toFixed(2)},${y.toFixed(2)}`);
        }
        return "M " + pts.join(" L ");
      },

      clipFadeShadePath(clip) {
        const dur = Math.max(0.1, Number(clip.duration_sec || 1));
        const fi = Math.max(0, Number(clip.fade_in || 0));
        const fo = Math.max(0, Number(clip.fade_out || 0));
        const kfs = clip.keyframes || [];
        const parts = [];
        if (fi > 0.02) {
          const fiPct = Math.min(48, (fi / dur) * 100);
          const dbIn = (kfs.length >= 2) ? evalKeyframesDb(kfs, fi, clip.gain_db) : Number(clip.gain_db || 0);
          const yIn = this.dbToPercentY(dbIn);
          parts.push(`M 0,100 L 0,0 L ${fiPct.toFixed(2)},0 L ${fiPct.toFixed(2)},${yIn.toFixed(2)} Q ${(fiPct * 0.35).toFixed(2)},${yIn.toFixed(2)} 0,100 Z`);
        }
        if (fo > 0.02) {
          const foPct = Math.min(48, (fo / dur) * 100);
          const sx = Math.max(52, 100 - foPct);
          const dbOut = (kfs.length >= 2) ? evalKeyframesDb(kfs, Math.max(0, dur - fo), clip.gain_db) : Number(clip.gain_db || 0);
          const yOut = this.dbToPercentY(dbOut);
          parts.push(`M ${sx.toFixed(2)},${yOut.toFixed(2)} L ${sx.toFixed(2)},0 L 100,0 L 100,100 Q ${(100 - foPct * 0.35).toFixed(2)},${yOut.toFixed(2)} ${sx.toFixed(2)},${yOut.toFixed(2)} Z`);
        }
        return parts.join(" ");
      },

      clipFadeArcOnlyPath(clip) {
        const dur = Math.max(0.1, Number(clip.duration_sec || 1));
        const fi = Math.max(0, Number(clip.fade_in || 0));
        const fo = Math.max(0, Number(clip.fade_out || 0));
        const kfs = clip.keyframes || [];
        const parts = [];
        if (fi > 0.02) {
          const fiPct = Math.min(48, (fi / dur) * 100);
          const dbIn = (kfs.length >= 2) ? evalKeyframesDb(kfs, fi, clip.gain_db) : Number(clip.gain_db || 0);
          const yIn = this.dbToPercentY(dbIn);
          parts.push(`M 0,100 Q ${(fiPct * 0.35).toFixed(2)},${yIn.toFixed(2)} ${fiPct.toFixed(2)},${yIn.toFixed(2)}`);
        }
        if (fo > 0.02) {
          const foPct = Math.min(48, (fo / dur) * 100);
          const sx = Math.max(52, 100 - foPct);
          const dbOut = (kfs.length >= 2) ? evalKeyframesDb(kfs, Math.max(0, dur - fo), clip.gain_db) : Number(clip.gain_db || 0);
          const yOut = this.dbToPercentY(dbOut);
          parts.push(`M ${sx.toFixed(2)},${yOut.toFixed(2)} Q ${(100 - foPct * 0.35).toFixed(2)},${yOut.toFixed(2)} 100,100`);
        }
        return parts.join(" ");
      },

      // Zoom-synced Audio Envelope Editor (Cmd+V Mixer popup)
      mixerCurveWidthPx() {
        const c = this.selectedClip();
        if (!c) return 420;
        return Math.max(360, Math.round(Number(c.duration_sec || 1) * Number(this.zoomPxPerSec || 20)));
      },

      mixerPlayheadPx() {
        const c = this.selectedClip();
        if (!c) return 0;
        const local = Math.max(0, Math.min(Number(c.duration_sec || 0), this.currentTime - Number(c.start_sec || 0)));
        return Math.round(local * Number(this.zoomPxPerSec || 20));
      },

      mixerClipCurvePoints(clip) {
        if (!clip) return "0,60 400,60";
        const w = this.mixerCurveWidthPx();
        const dur = Math.max(0.1, Number(clip.duration_sec || 1));
        const kfs = (clip.keyframes && clip.keyframes.length >= 2)
          ? clip.keyframes
          : [
              { id: "k0", time_sec: 0, db: Number(clip.gain_db || 0) },
              { id: "k1", time_sec: dur, db: Number(clip.gain_db || 0) },
            ];
        return kfs.map((k) => {
          const x = (Math.max(0, Math.min(dur, Number(k.time_sec))) / dur) * w;
          const y = (this.dbToPercentY(k.db) / 100) * 120;
          return `${x.toFixed(1)},${y.toFixed(1)}`;
        }).join(" ");
      },

      onMixerCurveClick(ev) {
        const c = this.selectedClip();
        if (!c) return;
        const rect = ev.currentTarget.getBoundingClientRect();
        const x = Math.max(0, Math.min(rect.width, ev.clientX - rect.left));
        const y = Math.max(0, Math.min(rect.height, ev.clientY - rect.top));
        const dur = Math.max(0.1, Number(c.duration_sec || 1));
        const localT = round3((x / Math.max(1, rect.width)) * dur);
        const db = Math.round((6 - (y / Math.max(1, rect.height)) * 42) * 10) / 10;
        if (!Array.isArray(c.keyframes) || c.keyframes.length < 2) {
          c.keyframes = [
            { id: makeId("kf"), time_sec: 0, db: Number(c.gain_db || 0) },
            { id: makeId("kf"), time_sec: dur, db: Number(c.gain_db || 0) },
          ];
        }
        c.keyframes.push({ id: makeId("kf"), time_sec: localT, db });
        c.keyframes.sort((a, b) => a.time_sec - b.time_sec);
        c.manual_keyframes = true;
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      startMixerKfDrag(ev, clip, kf) {
        ev.stopPropagation();
        this.selectedKeyframe = { target: clip.clip_id, kfId: kf.id };
        this._dragState = {
          type: "mixer-kf-drag",
          clip,
          kf,
          startX: ev.clientX,
          startY: ev.clientY,
          origTime: Number(kf.time_sec),
          origDb: Number(kf.db),
        };
      },

      clipFadeInPx(clip) { return Math.max(0, this.secToPx(clip.fade_in || 0)); },
      clipFadeOutPx(clip) { return Math.max(0, this.secToPx(clip.fade_out || 0)); },

      visibleClipKeyframes(clip) {
        if (!clip || !Array.isArray(clip.keyframes) || clip.keyframes.length === 0) return [];
        if (clip.manual_keyframes || clip.duck_enabled || clip.keyframes.length > 2) return clip.keyframes;
        return [];
      },

      clipKfLeftStyle(clip, kf) {
        const dur = Math.max(0.1, Number((clip && clip.duration_sec) || 1));
        const pct = Math.max(0, Math.min(100, (Number((kf && kf.time_sec) || 0) / dur) * 100));
        return `clamp(7px, ${pct.toFixed(2)}%, calc(100% - 7px))`;
      },

      addAudioKeyframeAtEvent(ev, clip) {
        if (!clip) return null;
        this.selectedClipId = clip.clip_id;
        this.selectedClipIds = [clip.clip_id];
        if (clip.duck_enabled) {
          this.showToast("当前开启了人声闪避保护，请先关闭闪避再手动加关键帧", "info");
          return null;
        }
        const box = ev && ev.currentTarget && ev.currentTarget.closest(".timeline-clip");
        const rect = box ? box.getBoundingClientRect() : (ev && ev.currentTarget ? ev.currentTarget.getBoundingClientRect() : null);
        const dur = Math.max(0.1, Number(clip.duration_sec || 1));
        let local = round3(dur * 0.5);
        let db = Number(clip.gain_db || 0);
        if (rect && rect.width > 8 && rect.height > 8) {
          const rx = Math.max(0, Math.min(rect.width, ev.clientX - rect.left));
          const ry = Math.max(0, Math.min(rect.height, ev.clientY - rect.top));
          local = round3((rx / rect.width) * dur);
          db = Math.round(Math.max(-36, Math.min(6, 6 - (ry / rect.height) * 42)) * 10) / 10;
        }
        this.pushUndoSnapshot();
        if (!Array.isArray(clip.keyframes) || clip.keyframes.length < 2) {
          clip.keyframes = [
            { id: makeId("kf"), time_sec: 0, db: Number(clip.gain_db || 0) },
            { id: makeId("kf"), time_sec: dur, db: Number(clip.gain_db || 0) },
          ];
        }
        const kf = { id: makeId("kf"), time_sec: local, db };
        clip.keyframes.push(kf);
        clip.keyframes.sort((a, b) => Number(a.time_sec) - Number(b.time_sec));
        clip.manual_keyframes = true;
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
        return kf;
      },

      onRefVolumeMouseDown(ev) {
        if (ev.altKey) {
          const sec = this._clientXToTimelineSec(ev.clientX);
          const kf = { id: makeId("rkf"), time_sec: round3(sec), db: this.refAudioDb };
          this.refKeyframes.push(kf);
          this.refKeyframes.sort((a, b) => a.time_sec - b.time_sec);
          this.scheduleAutoSave();
          this.startKeyframeDrag(ev, "ref", kf);
          return;
        }
        this._dragState = {
          type: "ref-vol-line",
          startY: ev.clientY,
          origDb: Number(this.refAudioDb || 0),
          moved: false,
          _preUndo: this._captureUndoState(),
        };
      },

      onClipVolumeMouseDown(ev, clip) {
        if (!clip) return;
        this.selectedClipId = clip.clip_id;
        this.selectedClipIds = [clip.clip_id];
        if (ev.altKey) {
          if (clip.duck_enabled) {
            this.showToast("当前开启了人声闪避保护，请先关闭闪避再手动加关键帧", "info");
            return;
          }
          const kf = this.addAudioKeyframeAtEvent(ev, clip);
          if (kf) this.startKeyframeDrag(ev, clip.clip_id, kf);
          return;
        }
        this._dragState = {
          type: "clip-vol-line",
          clip,
          startY: ev.clientY,
          origGain: Number(clip.gain_db || 0),
          origKfs: JSON.parse(JSON.stringify(clip.keyframes || [])),
          moved: false,
          _preUndo: this._captureUndoState(),
        };
      },

      removeKeyframe(targetId, kfId) {
        if (targetId !== "ref") {
          const chk = this.clips.find((x) => x.clip_id === targetId);
          if (chk && chk.duck_enabled) return;
        }
        this.pushUndoSnapshot();
        if (targetId === "ref") {
          this.refKeyframes = this.refKeyframes.filter((k) => k.id !== kfId);
        } else {
          const c = this.clips.find((x) => x.clip_id === targetId);
          if (c) c.keyframes = (c.keyframes || []).filter((k) => k.id !== kfId);
        }
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      _recomputeClipKeyframes(clip) {
        if (!clip.manual_keyframes && !clip.duck_enabled) {
          clip.keyframes = [
            { id: makeId("kf"), time_sec: 0, db: clip.gain_db },
            { id: makeId("kf"), time_sec: clip.duration_sec, db: clip.gain_db },
          ];
        }
      },

      _getEffectiveSpeechIntervals() {
        const raw = [];
        if (Array.isArray(this.subtitles) && this.subtitles.length > 0) {
          for (const s of this.subtitles) {
            const st = Number(s.start || 0);
            const ed = Number(s.end || 0);
            if (ed > st + 0.05) raw.push({ start: st, end: ed });
          }
        } else {
          for (const seg of (this.speechSegments || [])) {
            const st = Number(Array.isArray(seg) ? seg[0] : (seg.start ?? 0));
            const ed = Number(Array.isArray(seg) ? seg[1] : (seg.end ?? 0));
            if (ed > st + 0.05) raw.push({ start: st, end: ed });
          }
        }
        if (!raw.length) return [];
        raw.sort((a, b) => a.start - b.start);
        const merged = [{ ...raw[0] }];
        for (let i = 1; i < raw.length; i++) {
          const prev = merged[merged.length - 1];
          if (raw[i].start - prev.end <= 0.65) {
            prev.end = Math.max(prev.end, raw[i].end);
          } else {
            merged.push({ ...raw[i] });
          }
        }
        return merged;
      },

      _resolveAudioClipLaneOverlap(clip) {
        if (!clip) return false;
        const cStart = Number(clip.start_sec || 0);
        const cEnd = cStart + Math.max(0.1, Number(clip.duration_sec || 0));
        const track = clip.track === "sfx" ? "sfx" : "bgm";
        const origLane = Math.max(0, Number(clip.lane || 0));
        const laneBusy = (laneIdx) => this.clips.some((other) => {
          if (other.clip_id === clip.clip_id) return false;
          if ((other.track === "sfx" ? "sfx" : "bgm") !== track) return false;
          if (Number(other.lane || 0) !== laneIdx) return false;
          const oStart = Number(other.start_sec || 0);
          const oEnd = oStart + Math.max(0.1, Number(other.duration_sec || 0));
          return cStart < oEnd - 0.03 && cEnd > oStart + 0.03;
        });
        if (!laneBusy(origLane)) return false;
        let targetLane = origLane;
        for (let l = 0; l <= 7; l++) {
          if (!laneBusy(l)) {
            targetLane = l;
            break;
          }
        }
        if (targetLane === origLane && origLane < 7) targetLane = origLane + 1;
        clip.lane = targetLane;
        const neededCount = targetLane + 1;
        const curCount = Number((this.extraTrackLanes && this.extraTrackLanes[track]) || 1);
        if (neededCount > curCount) {
          this.extraTrackLanes = { ...this.extraTrackLanes, [track]: neededCount };
        }
        return true;
      },

      _resolveOverlayLaneOverlap(item) {
        if (!item) return false;
        const st = Number(item.start || 0);
        const ed = Number(item.end || 0);
        const origLane = Math.max(0, Number(item.lane || 0));
        const busy = (ln) => {
          for (const w of this.webcodeClips) {
            if (w.id === item.id || Number(w.lane || 0) !== ln) continue;
            if (Math.min(ed, Number(w.end || 0)) - Math.max(st, Number(w.start || 0)) > 0.04) return true;
          }
          for (const t of this.titleClips) {
            if (t.id === item.id || Number(t.lane || 0) !== ln) continue;
            if (Math.min(ed, Number(t.end || 0)) - Math.max(st, Number(t.start || 0)) > 0.04) return true;
          }
          for (const s of this.stickerClips) {
            if (s.id === item.id || Number(s.lane || 0) !== ln) continue;
            if (Math.min(ed, Number(s.end || 0)) - Math.max(st, Number(s.start || 0)) > 0.04) return true;
          }
          return false;
        };
        if (!busy(origLane)) return false;
        let targetLane = origLane;
        for (let l = 0; l <= 7; l++) {
          if (!busy(l)) { targetLane = l; break; }
        }
        if (targetLane === origLane && origLane < 7) targetLane = origLane + 1;
        item.lane = targetLane;
        const needed = targetLane + 1;
        if (needed > Number((this.extraTrackLanes && this.extraTrackLanes.overlay) || 1)) {
          this.extraTrackLanes = { ...this.extraTrackLanes, overlay: needed };
        }
        return true;
      },

      _resolveSubtitleLaneOverlap(sub) {
        if (!sub) return false;
        const st = Number(sub.start || 0);
        const ed = Number(sub.end || 0);
        const origLane = Math.max(0, Number(sub.lane || 0));
        const busy = (ln) => {
          for (const s of this.subtitles) {
            if (s.id === sub.id || Number(s.lane || 0) !== ln) continue;
            if (Math.min(ed, Number(s.end || 0)) - Math.max(st, Number(s.start || 0)) > 0.04) return true;
          }
          return false;
        };
        if (!busy(origLane)) return false;
        let targetLane = origLane;
        for (let l = 0; l <= 5; l++) {
          if (!busy(l)) { targetLane = l; break; }
        }
        if (targetLane === origLane && origLane < 5) targetLane = origLane + 1;
        sub.lane = targetLane;
        const needed = targetLane + 1;
        if (needed > Number((this.extraTrackLanes && this.extraTrackLanes.subtitle) || 1)) {
          this.extraTrackLanes = { ...this.extraTrackLanes, subtitle: needed };
        }
        return true;
      },

      toggleGlobalAutoDuck() {
        this.globalAutoDuckEnabled = !this.globalAutoDuckEnabled;
        if (this.globalAutoDuckEnabled) {
          for (const c of this.clips) {
            if (c.track === "bgm") {
              if (!c.duck_enabled) {
                c.manual_kf_backup = JSON.parse(JSON.stringify(c.keyframes || []));
                c.manual_kf_was_custom = Boolean(c.manual_keyframes);
              }
              c.manual_keyframes = false;
              this._applySpeechDuckToClip(c);
            }
          }
        } else {
          for (const c of this.clips) {
            if (c.track === "bgm" && c.duck_enabled) {
              c.duck_enabled = false;
              if (Array.isArray(c.manual_kf_backup) && c.manual_kf_backup.length >= 2) {
                c.keyframes = JSON.parse(JSON.stringify(c.manual_kf_backup));
                c.manual_keyframes = Boolean(c.manual_kf_was_custom);
              } else {
                c.manual_keyframes = false;
                const dur = Math.max(0.1, Number(c.duration_sec || 1));
                const g = Number(c.gain_db ?? 0);
                c.keyframes = [
                  { id: makeId("kf"), time_sec: 0, db: g },
                  { id: makeId("kf"), time_sec: dur, db: g },
                ];
              }
            }
          }
        }
        this.syncClipAudioPlayback(true);
        this.scheduleAutoSave();
      },

      toggleSelectedClipDuck() {
        const c = this.selectedClip();
        if (!c) return;
        this.pushUndoSnapshot();
        if (c.duck_enabled) {
          c.duck_enabled = false;
          if (Array.isArray(c.manual_kf_backup) && c.manual_kf_backup.length >= 2) {
            c.keyframes = JSON.parse(JSON.stringify(c.manual_kf_backup));
            c.manual_keyframes = Boolean(c.manual_kf_was_custom);
          } else {
            c.manual_keyframes = false;
            const dur = Math.max(0.1, Number(c.duration_sec || 1));
            const g = Number(c.gain_db ?? 0);
            c.keyframes = [
              { id: makeId("kf"), time_sec: 0, db: g },
              { id: makeId("kf"), time_sec: dur, db: g },
            ];
          }
          this.syncClipAudioPlayback(true);
          this.scheduleAutoSave();
          return;
        }
        c.manual_kf_backup = JSON.parse(JSON.stringify(c.keyframes || []));
        c.manual_kf_was_custom = Boolean(c.manual_keyframes);
        c.manual_keyframes = false;
        this._applySpeechDuckToClip(c);
        this.syncClipAudioPlayback(true);
        this.scheduleAutoSave();
      },

      applySelectedClipAntiClipDuck() {
        this.toggleSelectedClipDuck();
      },

      _applySpeechDuckToClip(clip) {
        const baseDb = Number(clip.gain_db ?? -6);
        const dur = Math.max(0.1, Number(clip.duration_sec || 1));
        const cs = Number(clip.start_sec || 0);

        let loud = clip.stream_url ? _clipLoudnessCache.get(clip.stream_url) : null;
        if (!loud) {
          if (clip.stream_url) {
            this._preloadClipAudioBuffer(clip).then((b) => {
              if (b && clip.duck_enabled) {
                this._applySpeechDuckToClip(clip);
                this.syncClipAudioPlayback(true);
              }
            });
          }
          loud = { rmsDb: -18, peakDb: -6 };
        }
        const effRms = loud.rmsDb + baseDb;
        const effPeak = loud.peakDb + baseDb;
        const excessDb = Math.max(effRms - (-28), effPeak - (-16));
        const effectiveMaxDrop = excessDb <= 0
          ? 3.0
          : Math.max(3.0, Math.min(11.0, excessDb * 0.85 + 2.5));

        // Pure acoustic-energy weighted vocal ducking from A-roll audio peaks (NEVER subtitles)
        const hi = _live.refHiPeaks;
        const peaks = (hi && hi.length) ? hi : this.refWaveform;
        const totalDur = this.duration > 0 ? this.duration : this.effectiveDuration();
        if (!peaks || !peaks.length || totalDur <= 0.05) {
          clip.keyframes = [
            { id: makeId("kf"), time_sec: 0, db: baseDb },
            { id: makeId("kf"), time_sec: round3(dur), db: baseDb },
          ];
          clip.duck_v = 2;
          clip.duck_enabled = true;
          return 0;
        }

        const n = peaks.length;
        const isByte = !Array.isArray(peaks);
        // Estimate room-tone noise floor from 25th percentile of peaks
        const sampleVals = [];
        const stepSample = Math.max(1, Math.floor(n / 600));
        for (let i = 0; i < n; i += stepSample) {
          sampleVals.push(isByte ? peaks[i] / 255 : Number(peaks[i] || 0));
        }
        sampleVals.sort((a, b) => a - b);
        const p25 = sampleVals.length ? sampleVals[Math.floor(sampleVals.length * 0.25)] : 0.02;
        const noiseFloor = Math.max(0.015, Math.min(0.08, p25 * 1.1));
        const speechThreshold = Math.max(0.045, noiseFloor * 1.55);

        const stepSec = 0.05;
        const numSteps = Math.max(2, Math.round(dur / stepSec));
        const targetDbs = [];
        const smoothedDbs = [];
        let curDb = baseDb;
        const alphaAtk = 0.42; // Fast attack (~120ms)
        const alphaRel = 0.14; // Smooth release (~380ms)

        for (let k = 0; k <= numSteps; k++) {
          const lt = Math.min(dur, k * stepSec);
          const absT = cs + lt;
          // Lookahead/hold acoustic window: [-0.14s, +0.20s]
          const w0 = Math.max(0, absT - 0.14);
          const w1 = Math.min(totalDur, absT + 0.20);
          const i0 = Math.max(0, Math.min(n - 1, Math.floor((w0 / totalDur) * n)));
          const i1 = Math.max(i0, Math.min(n - 1, Math.ceil((w1 / totalDur) * n)));
          let maxE = 0;
          let sumSq = 0;
          let cnt = 0;
          for (let i = i0; i <= i1; i++) {
            const v = isByte ? peaks[i] / 255 : Number(peaks[i] || 0);
            if (v > maxE) maxE = v;
            sumSq += v * v;
            cnt += 1;
          }
          const rms = cnt > 0 ? Math.sqrt(sumSq / cnt) : 0;
          const energy = maxE * 0.6 + rms * 0.4;

          let tgt = baseDb;
          if (energy > speechThreshold) {
            const norm = Math.max(0, Math.min(1, (energy - speechThreshold) / Math.max(0.10, 0.56 - speechThreshold)));
            const drop = effectiveMaxDrop * Math.pow(norm, 0.82);
            tgt = Math.max(-30, Math.round((baseDb - drop) * 10) / 10);
          }
          targetDbs.push({ t: round3(lt), db: tgt });
          const alpha = tgt < curDb ? alphaAtk : alphaRel;
          curDb = curDb + (tgt - curDb) * alpha;
          smoothedDbs.push({ t: round3(lt), db: Math.round(curDb * 10) / 10 });
        }

        // Simplify curve while keeping inflection points >= 0.7dB
        const simplified = [smoothedDbs[0]];
        let inDip = smoothedDbs[0].db < baseDb - 2.0;
        let hitCount = inDip ? 1 : 0;
        for (let i = 1; i < smoothedDbs.length - 1; i++) {
          const prevKept = simplified[simplified.length - 1];
          const cur = smoothedDbs[i];
          const next = smoothedDbs[i + 1];
          const slopePrev = cur.db - prevKept.db;
          const slopeNext = next.db - cur.db;
          const isInflection = (slopePrev * slopeNext <= 0) || Math.abs(slopeNext - slopePrev) > 0.7;
          if (isInflection && Math.abs(cur.db - prevKept.db) >= 0.65 && (cur.t - prevKept.t) >= 0.08) {
            simplified.push(cur);
          }
          const nowDip = cur.db < baseDb - 2.0;
          if (nowDip && !inDip) hitCount += 1;
          inDip = nowDip;
        }
        const lastPt = smoothedDbs[smoothedDbs.length - 1];
        if (simplified[simplified.length - 1].t < lastPt.t - 0.01) {
          simplified.push(lastPt);
        }

        clip.keyframes = simplified.map((pt) => ({ id: makeId("kf"), time_sec: pt.t, db: pt.db }));
        clip.duck_v = 2;
        clip.duck_enabled = true;
        return hitCount;
      },

      selectedClip() {
        const id = this.selectedClipId;
        if (!id) return null;
        const idx = Number(this._memoSelClipIdx);
        if (idx >= 0 && idx < this.clips.length) {
          const cached = this.clips[idx];
          if (cached && cached.clip_id === id) return cached;
        }
        const hit = this.clips.findIndex((c) => c.clip_id === id);
        this._memoSelClipIdx = hit;
        return hit >= 0 ? this.clips[hit] : null;
      },
      isClipSelected(cid) { return this.selectedClipId === cid || this.selectedClipIds.includes(cid); },
      removeClip(cid) {
        this.pushUndoSnapshot();
        this.clips = this.clips.filter((c) => c.clip_id !== cid);
        this.selectedClipIds = this.selectedClipIds.filter((id) => id !== cid);
        if (this.selectedClipId === cid) this.selectedClipId = "";
        this.scheduleAutoSave();
      },

      evalAudioVolInspector() {
        if (this.inspectorView !== "clip:audio") return 0;
        return this.evalAudioVolumeAtPlayhead();
      },

      evalAudioPanInspector() {
        if (this.inspectorView !== "clip:audio") return 0;
        return this.evalAudioPanAtPlayhead();
      },

      evalAudioVolumeAtPlayhead() {
        const c = this.selectedClip();
        if (!c) return 0;
        if (c.duck_enabled) return Number(c.gain_db || 0);
        const local = Math.max(0, Math.min(Number(c.duration_sec || 0), this.currentTime - Number(c.start_sec || 0)));
        if (c.manual_keyframes && Array.isArray(c.keyframes) && c.keyframes.length >= 2) {
          return Math.round(evalKeyframesDb(c.keyframes, local, c.gain_db) * 10) / 10;
        }
        return Number(c.gain_db || 0);
      },

      updateAudioVolumeAtPlayhead(val) {
        const c = this.selectedClip();
        if (!c) return;
        const db = Math.max(-36, Math.min(12, Number(val || 0)));
        if (c.duck_enabled) {
          // Auto-duck system: volume fader shifts global base level & every duck keyframe coherently
          const prevGain = Number(c.gain_db ?? 0);
          const delta = db - prevGain;
          c.gain_db = db;
          if (Array.isArray(c.keyframes)) {
            c.keyframes = c.keyframes.map((k) => ({
              ...k,
              db: Math.round(Math.max(-36, Math.min(12, Number(k.db ?? prevGain) + delta)) * 10) / 10,
            }));
          }
          this.syncClipAudioPlayback(false);
          this.scheduleAutoSave();
          return;
        }
        c.gain_db = db;
        if (c.manual_keyframes && Array.isArray(c.keyframes) && c.keyframes.length > 0) {
          const dur = Number(c.duration_sec || 1);
          const local = round3(Math.max(0, Math.min(dur, this.currentTime - Number(c.start_sec || 0))));
          const idx = c.keyframes.findIndex((k) => Math.abs(Number(k.time_sec) - local) <= 0.15);
          if (idx >= 0) {
            c.keyframes[idx].db = db;
          } else {
            c.keyframes.push({ id: makeId("kf"), time_sec: local, db });
            c.keyframes.sort((a, b) => a.time_sec - b.time_sec);
          }
          c.manual_keyframes = true;
        } else {
          this._recomputeClipKeyframes(c);
        }
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      hasAudioKeyframeAtPlayhead() {
        const c = this.selectedClip();
        if (!c || !(c.manual_keyframes || c.duck_enabled) || !Array.isArray(c.keyframes)) return false;
        const local = this.currentTime - Number(c.start_sec || 0);
        if (local < -0.05 || local > Number(c.duration_sec || 0) + 0.05) return false;
        return c.keyframes.some((k) => Math.abs(Number(k.time_sec) - local) <= 0.15);
      },

      toggleAudioVolumeKeyframeAtPlayhead() {
        const c = this.selectedClip();
        if (!c) return;
        const dur = Number(c.duration_sec || 1);
        const local = round3(Math.max(0, Math.min(dur, this.currentTime - Number(c.start_sec || 0))));
        const curDb = this.evalAudioVolumeAtPlayhead();
        if (!Array.isArray(c.keyframes) || c.keyframes.length < 2) {
          c.keyframes = [
            { id: makeId("kf"), time_sec: 0, db: Number(c.gain_db || 0) },
            { id: makeId("kf"), time_sec: dur, db: Number(c.gain_db || 0) },
          ];
        }
        const existingIdx = c.keyframes.findIndex((k) => Math.abs(Number(k.time_sec) - local) <= 0.15);
        if (c.manual_keyframes && existingIdx >= 0 && c.keyframes.length > 2) {
          c.keyframes.splice(existingIdx, 1);
        } else if (c.manual_keyframes && existingIdx >= 0) {
          c.keyframes.splice(existingIdx, 1);
          if (c.keyframes.length < 2) c.manual_keyframes = false;
        } else if (existingIdx >= 0) {
          c.keyframes[existingIdx].db = curDb;
          c.manual_keyframes = true;
        } else {
          c.keyframes.push({ id: makeId("kf"), time_sec: local, db: curDb });
          c.keyframes.sort((a, b) => a.time_sec - b.time_sec);
          c.manual_keyframes = true;
        }
        this.scheduleAutoSave();
      },

      evalAudioPan(clip, localSec) {
        if (!clip) return 0;
        const list = clip.panKeyframes;
        if (!Array.isArray(list) || list.length === 0) return Number(clip.pan || 0);
        const sorted = [...list].sort((a, b) => Number(a.time_sec) - Number(b.time_sec));
        if (localSec <= Number(sorted[0].time_sec)) return Number(sorted[0].pan);
        if (localSec >= Number(sorted[sorted.length - 1].time_sec)) return Number(sorted[sorted.length - 1].pan);
        for (let i = 0; i < sorted.length - 1; i++) {
          const a = sorted[i];
          const b = sorted[i + 1];
          const t0 = Number(a.time_sec);
          const t1 = Number(b.time_sec);
          if (localSec >= t0 && localSec <= t1) {
            const frac = t1 > t0 ? (localSec - t0) / (t1 - t0) : 0;
            return Number(a.pan) + (Number(b.pan) - Number(a.pan)) * frac;
          }
        }
        return Number(clip.pan || 0);
      },

      evalAudioPanAtPlayhead() {
        const c = this.selectedClip();
        if (!c) return 0;
        const local = Math.max(0, Math.min(Number(c.duration_sec || 0), this.currentTime - Number(c.start_sec || 0)));
        return this.evalAudioPan(c, local);
      },

      updateAudioPanAtPlayhead(val) {
        const c = this.selectedClip();
        if (!c) return;
        const p = Math.max(-100, Math.min(100, Math.round(Number(val || 0))));
        c.pan = p;
        if (Array.isArray(c.panKeyframes) && c.panKeyframes.length > 0) {
          const dur = Number(c.duration_sec || 1);
          const local = round3(Math.max(0, Math.min(dur, this.currentTime - Number(c.start_sec || 0))));
          const idx = c.panKeyframes.findIndex((k) => Math.abs(Number(k.time_sec) - local) <= 0.15);
          if (idx >= 0) {
            c.panKeyframes[idx].pan = p;
          } else {
            c.panKeyframes.push({ id: makeId("pkf"), time_sec: local, pan: p });
            c.panKeyframes.sort((a, b) => a.time_sec - b.time_sec);
          }
        }
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      hasAudioPanKeyframeAtPlayhead() {
        const c = this.selectedClip();
        if (!c || !Array.isArray(c.panKeyframes) || c.panKeyframes.length === 0) return false;
        const local = this.currentTime - Number(c.start_sec || 0);
        if (local < -0.05 || local > Number(c.duration_sec || 0) + 0.05) return false;
        return c.panKeyframes.some((k) => Math.abs(Number(k.time_sec) - local) <= 0.15);
      },

      toggleAudioPanKeyframeAtPlayhead() {
        const c = this.selectedClip();
        if (!c) return;
        const dur = Number(c.duration_sec || 1);
        const local = round3(Math.max(0, Math.min(dur, this.currentTime - Number(c.start_sec || 0))));
        if (!Array.isArray(c.panKeyframes)) c.panKeyframes = [];
        const idx = c.panKeyframes.findIndex((k) => Math.abs(Number(k.time_sec) - local) <= 0.15);
        if (idx >= 0) {
          c.panKeyframes.splice(idx, 1);
        } else {
          c.panKeyframes.push({ id: makeId("pkf"), time_sec: local, pan: Math.round(this.evalAudioPanAtPlayhead()) });
          c.panKeyframes.sort((a, b) => a.time_sec - b.time_sec);
        }
        this.scheduleAutoSave();
      },

      jumpAudioKeyframe(prop, dir) {
        const c = this.selectedClip();
        if (!c) return;
        const list = prop === "pan" ? (c.panKeyframes || []) : (c.keyframes || []);
        if (!list.length) return;
        const localT = Math.max(0, this.currentTime - Number(c.start_sec || 0));
        if (dir < 0) {
          const prev = [...list].sort((a, b) => a.time_sec - b.time_sec).reverse().find((k) => Number(k.time_sec) < localT - 0.05);
          if (prev) this.seekTo(Number(c.start_sec || 0) + Number(prev.time_sec));
        } else {
          const nxt = [...list].sort((a, b) => a.time_sec - b.time_sec).find((k) => Number(k.time_sec) > localT + 0.05);
          if (nxt) this.seekTo(Number(c.start_sec || 0) + Number(nxt.time_sec));
        }
      },

      resetAudioClipProp(prop) {
        const c = this.selectedClip();
        if (!c) return;
        if (prop === "volume") {
          c.gain_db = 0;
          c.manual_keyframes = false;
          this._recomputeClipKeyframes(c);
        } else if (prop === "pan") {
          c.pan = 0;
          c.panKeyframes = [];
        } else if (prop === "fade_in") {
          c.fade_in = 0;
        } else if (prop === "fade_out") {
          c.fade_out = 0;
        }
        this.syncClipAudioPlayback(false);
        this.scheduleAutoSave();
      },

      audioKeyframeSummary() {
        const c = this.selectedClip();
        if (!c) return "关键帧 0";
        const vCnt = (c.manual_keyframes || c.duck_enabled) && Array.isArray(c.keyframes) ? c.keyframes.length : 0;
        const pCnt = Array.isArray(c.panKeyframes) ? c.panKeyframes.length : 0;
        return `音量帧 ${vCnt} · 声相帧 ${pCnt}`;
      },

      formatPanLabel(pan) {
        const v = Math.round(Number(pan || 0));
        if (v === 0) return "居中 (C)";
        return v < 0 ? `左偏 L${Math.abs(v)}` : `右偏 R${v}`;
      },

      // ----------------------------------------------------------------
      // Standalone Titles, Two-Tier Text Inspector & Transform Keyframes
      // ----------------------------------------------------------------
      selectedTitleClip() {
        return this.titleClips.find((t) => t.id === this.selectedTitleId) || null;
      },

      selectedBroll() {
        return this.brollClips.find((b) => b.id === this.selectedBrollId) || null;
      },

      selectedSticker() {
        return this.stickerClips.find((s) => s.id === this.selectedStickerId) || null;
      },

      activeStickerClips(overrideTime) {
        const t = overrideTime !== undefined ? overrideTime : (this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime);
        return this.stickerClips.filter((s) => !s.disabled && t >= Number(s.start) && t <= Number(s.end));
      },

      removeStickerClip(id) {
        this.pushUndoSnapshot();
        this.stickerClips = this.stickerClips.filter((s) => s.id !== id);
        if (this.selectedStickerId === id) this.selectedStickerId = "";
        this.scheduleAutoSave();
      },

      cueEntranceStyle(cue) {
        if (!cue) return {};
        const st = cue.style ? cue.style : this.effectiveCueStyle(cue);
        let anim = String(st.transitionPreset || "").trim();
        if (!anim || anim === "none") anim = String(st.entranceAnim || "none").trim();
        if (!anim || anim === "none") return {};
        const t = this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime;
        const local = Math.max(0, Number(t) - Number(cue.start || 0));
        // Never collapse selected/paused overlay to opacity:0 at frame 0 (fixes ghost outline bug)
        if (!this.isPlaying && (this.selectedSubId === cue.id || this.selectedTitleId === cue.id || local < 0.02)) {
          return {};
        }
        const dur = 0.28;
        const p = Math.max(0, Math.min(1, local / dur));
        const ease = 1 - Math.pow(1 - p, 3);
        if (anim === "fade-up") {
          const ty = ((1 - ease) * 16).toFixed(1);
          return { opacity: ease.toFixed(3), transform: `translateY(${ty}px)` };
        }
        if (anim === "slide-left") {
          const tx = ((1 - ease) * -28).toFixed(1);
          return { opacity: ease.toFixed(3), transform: `translateX(${tx}px)` };
        }
        if (anim === "pop-spring") {
          const sc = (0.82 + 0.18 * ease + Math.sin(p * Math.PI) * 0.06).toFixed(3);
          return { opacity: Math.min(1, p * 2.2).toFixed(3), transform: `scale(${sc})` };
        }
        return {};
      },

      stickerMotionStyle(st) {
        if (!st) return {};
        const mot = String(st.motionPreset || "pop").trim();
        if (mot === "none") return {};
        const t = this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime;
        const local = Math.max(0, Number(t) - Number(st.start || 0));
        if (!this.isPlaying && (this.selectedStickerId === st.id || local < 0.02)) {
          return {};
        }
        if (mot === "pop") {
          const p = Math.min(1, local / 0.26);
          const sc = 0.72 + 0.28 * (1 - Math.pow(1 - p, 3)) + Math.sin(p * Math.PI) * 0.09;
          return { transform: `scale(${sc.toFixed(3)})`, opacity: Math.min(1, p * 3).toFixed(3) };
        }
        if (mot === "float") {
          const dy = Math.sin(local * 3.2) * 8;
          return { transform: `translateY(${dy.toFixed(1)}px)` };
        }
        if (mot === "shake") {
          const rot = Math.sin(local * 14) * 5;
          return { transform: `rotate(${rot.toFixed(1)}deg)` };
        }
        if (mot === "spin") {
          const deg = (local * 90) % 360;
          return { transform: `rotate(${deg.toFixed(1)}deg)` };
        }
        return {};
      },

      _saveCustomMonitorGuides() {
        try { localStorage.setItem("paoying_custom_monitor_guides", JSON.stringify(this.customMonitorGuides || [])); } catch (_e) {}
      },

      startCreateMonitorGuide(ev, axis) {
        if (ev.button !== 0) return;
        const frameEl = this.$refs.monitorStage && this.$refs.monitorStage.querySelector(".monitor-video-frame");
        const rect = frameEl ? frameEl.getBoundingClientRect() : null;
        if (!rect || rect.width < 20 || rect.height < 20) return;
        const pct = axis === "h"
          ? ((ev.clientY - rect.top) / rect.height) * 100
          : ((ev.clientX - rect.left) / rect.width) * 100;
        const gd = { id: makeId("mg"), axis: axis === "h" ? "h" : "v", pct: Math.max(0, Math.min(100, Math.round(pct * 10) / 10)) };
        this.customMonitorGuides.push(gd);
        this.activeGuideDrag = { ...gd };
        this._dragState = { type: "monitor-guide-drag", guide: gd };
      },

      startMoveMonitorGuide(ev, gd) {
        if (!gd || ev.button !== 0) return;
        this.activeGuideDrag = { ...gd };
        this._dragState = { type: "monitor-guide-drag", guide: gd };
      },

      removeMonitorGuide(id) {
        this.customMonitorGuides = (this.customMonitorGuides || []).filter((g) => g.id !== id);
        this._saveCustomMonitorGuides();
      },

      clearAllMonitorGuides() {
        this.customMonitorGuides = [];
        this._saveCustomMonitorGuides();
      },

      stickerThumbUrl(st) {
        if (!st) return "";
        if (Array.isArray(st.seq_frames) && st.seq_frames.length > 0) {
          return st.seq_frames[0];
        }
        return st.url || "";
      },

      _syncNativeMonitorGuides() {
        try {
          if (this.isNativeApp) {
            callNativeBridge("setMonitorGuides", { guides: { ...this.monitorGuides } });
          }
        } catch (_e) {}
      },

      toggleMonitorGuide(k) {
        if (!["rulers", "grid", "safe"].includes(k)) return;
        this.monitorGuides = { ...this.monitorGuides, [k]: !this.monitorGuides[k] };
        try { localStorage.setItem("paoying_monitor_guides", JSON.stringify(this.monitorGuides)); } catch (_e) {}
        this._syncNativeMonitorGuides();
      },

      activeTitleClips(overrideTime) {
        const t = overrideTime !== undefined ? overrideTime : (this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime);
        return this.titleClips.filter((tc) => !tc.disabled && t >= Number(tc.start) && t <= Number(tc.end));
      },

      addNewTitleClip() {
        this.pushUndoSnapshot();
        const txt = String(this.newTitleDraft.text || "").trim() || "重点概念标题";
        const dur = Math.max(0.5, Number(this.newTitleDraft.duration || 3.5));
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const tc = {
          id: makeId("ttl"),
          start: st,
          end: round3(st + dur),
          text: txt,
          style: JSON.parse(JSON.stringify(this.newTitleDraft.style || this.subtitleStyle)),
          transform: { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 },
          transformKeyframes: {},
        };
        this.titleClips.push(tc);
        this.selectedTitleId = tc.id;
        this.selectedSubId = "";
        this.selectedWebcodeId = "";
        this.selectedBrollId = "";
        this.inspectorView = "clip:text";
        this.showToast(`✅ 已添加标题「${txt.slice(0, 12)}」到时间线`, "success");
        this.scheduleAutoSave();
      },

      removeTitleClip(id) {
        this.pushUndoSnapshot();
        this.titleClips = this.titleClips.filter((t) => t.id !== id);
        if (this.selectedTitleId === id) this.selectedTitleId = "";
        this.scheduleAutoSave();
      },

      titleDraftPreviewCss() {
        return this._buildTextStyleCss(this.newTitleDraft.style || this.subtitleStyle, 0.34);
      },

      titleClipPreviewCss(tc) {
        return this._buildTextStyleCss((tc && tc.style) || this.subtitleStyle, this.videoStageScale());
      },

      selectedVisualClip() {
        return this.selectedTitleClip() || this.selectedSubtitleCue() || this.selectedWebcode() || this.selectedSticker() || this.selectedBroll() || null;
      },

      activeSecondaryClipLabel() {
        const tc = this.selectedTitleClip();
        if (tc) return "标题 · " + (tc.text || "").slice(0, 8);
        const sub = this.selectedSubtitleCue();
        if (sub) return "字幕 · " + (sub.text || "").slice(0, 8);
        const wc = this.selectedWebcode();
        if (wc) return "包装 · " + (wc.title || "").slice(0, 8);
        const st = this.selectedSticker();
        if (st) return "贴图 · " + (st.title || "").slice(0, 8);
        const br = this.selectedBroll();
        if (br) return "贴片 · " + (br.title || "").slice(0, 8);
        const ac = this.selectedClip();
        if (ac) return "声音 · " + (ac.title_cn || "").slice(0, 8);
        return "";
      },

      evalTransformAt(clip, absTime) {
        const def = { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 };
        if (!clip) return def;
        const base = { ...def, ...(clip.transform || {}) };
        const t = absTime !== undefined ? absTime : this.currentTime;
        const localT = Math.max(0, t - Number(clip.start || 0));
        const kfMap = clip.transformKeyframes || {};
        const out = { ...base };
        for (const prop of ["x", "y", "scale", "rotation", "opacity"]) {
          const list = kfMap[prop];
          if (!Array.isArray(list) || list.length === 0) continue;
          if (list.length === 1 || localT <= list[0].time) {
            out[prop] = Number(list[0].value);
          } else if (localT >= list[list.length - 1].time) {
            out[prop] = Number(list[list.length - 1].value);
          } else {
            for (let i = 0; i < list.length - 1; i++) {
              const a = list[i];
              const b = list[i + 1];
              if (localT >= a.time && localT <= b.time) {
                const span = Math.max(0.0001, b.time - a.time);
                const frac = (localT - a.time) / span;
                out[prop] = Number(a.value) + (Number(b.value) - Number(a.value)) * frac;
                break;
              }
            }
          }
        }
        return out;
      },

      hasTransformKeyframeAtPlayhead(prop) {
        const clip = this.selectedVisualClip();
        if (!clip || !clip.transformKeyframes || !Array.isArray(clip.transformKeyframes[prop])) return false;
        const localT = Math.max(0, this.currentTime - Number(clip.start || 0));
        return clip.transformKeyframes[prop].some((k) => Math.abs(Number(k.time) - localT) <= 0.08);
      },

      toggleTransformKeyframe(prop) {
        const clip = this.selectedVisualClip();
        if (!clip) return;
        if (!clip.transformKeyframes || typeof clip.transformKeyframes !== "object") clip.transformKeyframes = {};
        if (!Array.isArray(clip.transformKeyframes[prop])) clip.transformKeyframes[prop] = [];
        const localT = round3(Math.max(0, this.currentTime - Number(clip.start || 0)));
        const list = clip.transformKeyframes[prop];
        const idx = list.findIndex((k) => Math.abs(Number(k.time) - localT) <= 0.08);
        if (idx >= 0) {
          list.splice(idx, 1);
        } else {
          const curVal = Number(this.evalTransformAt(clip, this.currentTime)[prop] ?? 0);
          list.push({ time: localT, value: curVal });
          list.sort((a, b) => a.time - b.time);
        }
        this.scheduleAutoSave();
      },

      jumpTransformKeyframe(prop, dir) {
        const clip = this.selectedVisualClip();
        if (!clip || !clip.transformKeyframes || !Array.isArray(clip.transformKeyframes[prop])) return;
        const list = clip.transformKeyframes[prop];
        if (!list.length) return;
        const localT = Math.max(0, this.currentTime - Number(clip.start || 0));
        if (dir < 0) {
          const prev = [...list].reverse().find((k) => Number(k.time) < localT - 0.05);
          if (prev) this.seekTo(Number(clip.start || 0) + Number(prev.time));
        } else {
          const nxt = list.find((k) => Number(k.time) > localT + 0.05);
          if (nxt) this.seekTo(Number(clip.start || 0) + Number(nxt.time));
        }
      },

      evalTransformInspector(prop) {
        if (this.inspectorView !== "clip:transform") {
          return (prop === "scale" || prop === "opacity") ? 100 : 0;
        }
        const val = this.evalTransformAt(this.selectedVisualClip())[prop];
        return Math.round(Number(val ?? ((prop === "scale" || prop === "opacity") ? 100 : 0)) * 10) / 10;
      },

      toggleSmartKeyframeAtPlayhead() {
        if (this.inspectorView === "clip:audio" || (this.selectedClip() && !this.selectedVisualClip())) {
          this.toggleAudioVolumeKeyframeAtPlayhead();
          this.showToast("◆ 已切换当前播放头音频关键帧", "info");
          return;
        }
        const vc = this.selectedVisualClip();
        if (vc) {
          this.toggleTransformKeyframe("scale");
          this.showToast("◆ 已切换当前播放头缩放关键帧", "info");
          return;
        }
        this.showToast("请先选中时间线上的音频或视觉片段", "info");
      },

      jumpSmartKeyframe(dir) {
        if (this.inspectorView === "clip:audio" || (this.selectedClip() && !this.selectedVisualClip())) {
          this.jumpAudioKeyframe("volume", dir);
          return;
        }
        const vc = this.selectedVisualClip();
        if (!vc || !vc.transformKeyframes) return;
        const times = [];
        for (const prop of ["x", "y", "scale", "rotation", "opacity"]) {
          const arr = vc.transformKeyframes[prop];
          if (Array.isArray(arr)) {
            for (const k of arr) times.push(Number(k.time));
          }
        }
        if (!times.length) return;
        const unique = Array.from(new Set(times)).sort((a, b) => a - b);
        const start = Number(vc.start || 0);
        const localT = Math.max(0, this.currentTime - start);
        if (dir < 0) {
          const prev = [...unique].reverse().find((t) => t < localT - 0.05);
          if (prev !== undefined) this.seekTo(start + prev);
        } else {
          const nxt = unique.find((t) => t > localT + 0.05);
          if (nxt !== undefined) this.seekTo(start + nxt);
        }
      },

      updateTransformProp(prop, val) {
        const clip = this.selectedVisualClip();
        if (!clip) return;
        const num = Number(val);
        if (!clip.transform || typeof clip.transform !== "object") {
          clip.transform = { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 };
        }
        clip.transform[prop] = num;
        if (clip.transformKeyframes && Array.isArray(clip.transformKeyframes[prop]) && clip.transformKeyframes[prop].length > 0) {
          const localT = round3(Math.max(0, this.currentTime - Number(clip.start || 0)));
          const list = clip.transformKeyframes[prop];
          const idx = list.findIndex((k) => Math.abs(Number(k.time) - localT) <= 0.08);
          if (idx >= 0) {
            list[idx].value = num;
          } else {
            list.push({ time: localT, value: num });
            list.sort((a, b) => a.time - b.time);
          }
        }
        this.scheduleAutoSave();
      },

      resetTransformProp(prop) {
        const clip = this.selectedVisualClip();
        if (!clip) return;
        const defVal = (prop === "scale" || prop === "opacity") ? 100 : 0;
        if (!clip.transform || typeof clip.transform !== "object") {
          clip.transform = { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 };
        }
        clip.transform[prop] = defVal;
        if (clip.transformKeyframes && clip.transformKeyframes[prop]) {
          delete clip.transformKeyframes[prop];
        }
        this.scheduleAutoSave();
      },

      resetAllTransformProps() {
        const clip = this.selectedVisualClip();
        if (!clip) return;
        clip.transform = { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 };
        clip.transformKeyframes = {};
        this.scheduleAutoSave();
      },

      clipTransformWrapperStyle(clip) {
        if (!clip) return {};
        const t = this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime;
        const tf = this.evalTransformAt(clip, t);
        const stageScale = this.videoStageScale();
        const pxX = (tf.x * stageScale).toFixed(1);
        const pxY = (tf.y * stageScale).toFixed(1);
        const sc = (Number(tf.scale ?? 100) / 100).toFixed(3);
        const rot = Number(tf.rotation ?? 0).toFixed(1);
        const op = Math.max(0, Math.min(1, Number(tf.opacity ?? 100) / 100)).toFixed(3);
        let origin = "center center";
        const b = this.activeWebcodeBounds;
        if (clip.html && b && (!b.clipId || b.clipId === clip.id)) {
          const ox = ((Number(b.x || 0) + Number(b.w || 0) * 0.5) * stageScale).toFixed(1);
          const oy = ((Number(b.y || 0) + Number(b.h || 0) * 0.5) * stageScale).toFixed(1);
          origin = `${ox}px ${oy}px`;
        }
        return {
          transform: `translate(${pxX}px, ${pxY}px) scale(${sc}) rotate(${rot}deg)`,
          opacity: op,
          transformOrigin: origin,
        };
      },

      // ----------------------------------------------------------------
      // Subtitle Batch Inspector & Jianying Enter-to-Split Engine
      // ----------------------------------------------------------------
      filteredSubtitles() {
        const q = (this.subSearchQuery || "").trim().toLowerCase();
        return this.subtitles.filter((s) => {
          if (q && !String(s.text || "").toLowerCase().includes(q)) return false;
          return true;
        });
      },

      highlightSubMatchHtml(text) {
        const esc = (str) => String(str || "")
          .replace(/&/g, "&amp;")
          .replace(/</g, "&lt;")
          .replace(/>/g, "&gt;")
          .replace(/"/g, "&quot;");
        const raw = String(text || "");
        const q = (this.subSearchQuery || "").trim();
        if (!q) return esc(raw);
        const qLower = q.toLowerCase();
        const rLower = raw.toLowerCase();
        let out = "";
        let pos = 0;
        let idx = rLower.indexOf(qLower, pos);
        while (idx !== -1) {
          out += esc(raw.slice(pos, idx));
          out += `<mark class="bg-amber-400 text-black font-bold px-1 rounded">${esc(raw.slice(idx, idx + q.length))}</mark>`;
          pos = idx + q.length;
          idx = rLower.indexOf(qLower, pos);
        }
        out += esc(raw.slice(pos));
        return out;
      },

      activeSubtitleForLane(laneIdx) {
        const t = this.isPlaying ? _live.playSec : (this.skimmingEnabled && this.skimmerVisible ? this.skimmerSec : this.currentTime);
        return this._findActiveSubInLane(t, laneIdx);
      },

      stageSubWrapperStyle(laneIdx) {
        const cue = this.activeSubtitleForLane(laneIdx);
        const ln = Number(laneIdx || 0);
        const st = cue ? this.effectiveCueStyle(cue) : this.getSubtitleLaneStyle(ln);
        return {
          bottom: (st.bottomPct || (ln > 0 ? 3.5 : 9.5)) + "%",
          ...(cue ? this.clipTransformWrapperStyle(cue) : {}),
        };
      },

      activeSubtitleCue() {
        const t = this.isPlaying ? _live.playSec : (this.skimmingEnabled && this.skimmerVisible ? this.skimmerSec : this.currentTime);
        return this._findActiveSubInLane(t, 0);
      },

      activeSubtitleCues() {
        const t = this.isPlaying ? _live.playSec : (this.skimmingEnabled && this.skimmerVisible ? this.skimmerSec : this.currentTime);
        const lanes = this.trackLaneIndices("subtitle");
        const out = [];
        for (const ln of lanes) {
          const hit = this._findActiveSubInLane(t, ln);
          if (hit) out.push(hit);
        }
        return out;
      },

      getSubtitleLaneStyle(laneIdx) {
        const ln = Number(laneIdx || 0);
        if (ln <= 0) return this.subtitleStyle || {};
        if (!this.subtitleTrackStyles || typeof this.subtitleTrackStyles !== "object") {
          this.subtitleTrackStyles = {};
        }
        if (!this.subtitleTrackStyles[ln]) {
          this.subtitleTrackStyles[ln] = { ...JSON.parse(JSON.stringify(this.subtitleStyle || {})), bottomPct: 3.5, fontSize: 38 };
        }
        return this.subtitleTrackStyles[ln];
      },

      selectedSubtitleCue() {
        const id = this.selectedSubId;
        if (!id) return null;
        const idx = Number(this._memoSelSubIdx);
        if (idx >= 0 && idx < this.subtitles.length) {
          const cached = this.subtitles[idx];
          if (cached && cached.id === id) return cached;
        }
        const hit = this.subtitles.findIndex((s) => s.id === id);
        this._memoSelSubIdx = hit;
        return hit >= 0 ? this.subtitles[hit] : null;
      },

      activeTextInspectorStyle() {
        if (this.inspectorView !== "clip:text") return this.subtitleStyle;
        return this.activeTextEditableStyle();
      },

      effectiveCueStyle(cue) {
        const lane = Number((cue && cue.lane) || 0);
        const base = this.getSubtitleLaneStyle(lane);
        if (cue && cue.styleOverride && typeof cue.styleOverride === "object") {
          return { ...base, ...cue.styleOverride };
        }
        return base;
      },

      hasEditableTextClip() {
        return Boolean(this.selectedSubtitleCue() || this.selectedTitleClip() || this.selectedWebcode());
      },

      activeTextEditableStyle() {
        const wc = this.selectedWebcode();
        if (wc && !this.selectedTitleClip() && !this.selectedSubtitleCue()) {
          return { ...this.subtitleStyle, ...(wc.style || {}) };
        }
        const tc = this.selectedTitleClip();
        if (tc) return tc.style || this.subtitleStyle;
        const cue = this.selectedSubtitleCue();
        const laneStyle = this.getSubtitleLaneStyle(Number((cue && cue.lane) || 0));
        if (cue && !this.applyStyleToAllSubtitles) {
          return { ...laneStyle, ...(cue.styleOverride || {}) };
        }
        return laneStyle;
      },

      updateActiveTextContent(val) {
        const tc = this.selectedTitleClip();
        if (tc) {
          tc.text = String(val || "");
          this.scheduleAutoSave();
          return;
        }
        const cue = this.selectedSubtitleCue();
        if (cue) {
          cue.text = String(val || "");
          cue.has_internal_space = cue.text.includes(" ");
          this.scheduleAutoSave();
        }
      },

      updateActiveTextStyleField(key, val) {
        const wc = this.selectedWebcode();
        if (wc && !this.selectedTitleClip() && !this.selectedSubtitleCue()) {
          if (!wc.style || typeof wc.style !== "object") {
            wc.style = JSON.parse(JSON.stringify(this.subtitleStyle));
          }
          wc.style[key] = val;
          this.applyStyleToWebcodeFrame(wc);
          this.scheduleAutoSave();
          return;
        }
        const tc = this.selectedTitleClip();
        if (tc) {
          if (!tc.style || typeof tc.style !== "object") {
            tc.style = JSON.parse(JSON.stringify(this.subtitleStyle));
          }
          tc.style[key] = val;
          this.scheduleAutoSave();
          return;
        }
        const cue = this.selectedSubtitleCue();
        const lane = Number((cue && cue.lane) || 0);
        if (cue && !this.applyStyleToAllSubtitles) {
          if (!cue.styleOverride || typeof cue.styleOverride !== "object") {
            cue.styleOverride = {};
          }
          cue.styleOverride[key] = val;
          this.scheduleAutoSave();
          return;
        }
        const laneStyle = this.getSubtitleLaneStyle(lane);
        laneStyle[key] = val;
        this.scheduleAutoSave();
      },

      resetSelectedSubtitleStyle() {
        const cue = this.selectedSubtitleCue();
        if (cue) {
          cue.styleOverride = null;
          this.scheduleAutoSave();
        }
      },

      updateActiveTextTransformProp(key, val) {
        this.updateActiveTextStyleField(key, Number(val));
      },

      resetActiveTextStyleField(key) {
        const defaults = {
          fontFamily: "PingFang SC, Noto Sans SC, sans-serif",
          fontSize: this.selectedTitleClip() ? 64 : 52,
          letterSpacing: 0.14,
          lineHeight: 1.35,
          color: "#ffffff",
          strokeColor: "#0b0d14",
          strokeWidth: this.selectedTitleClip() ? 5 : 4,
          strokePosition: "outer",
          shadowColor: "#000000",
          shadowOpacity: 65,
          shadowDistance: 4,
          shadowAngle: 90,
          shadowBlur: 10,
          bgColor: "#0b0d14",
          bgOpacity: 72,
          bgRadius: 10,
          bgPaddingX: 16,
          bgPaddingY: 6,
          textX: 0,
          textY: 0,
          textScale: 100,
          textRotation: 0,
          transitionPreset: "none",
        };
        if (Object.prototype.hasOwnProperty.call(defaults, key)) {
          this.updateActiveTextStyleField(key, defaults[key]);
        }
      },

      resetActiveTextAll() {
        const wc = this.selectedWebcode();
        const tc = this.selectedTitleClip();
        const cue = this.selectedSubtitleCue();
        const isTitle = Boolean(tc);
        const def = {
          fontFamily: "PingFang SC, Noto Sans SC, sans-serif",
          fontSize: isTitle ? 64 : 52,
          letterSpacing: 0.14,
          lineHeight: 1.35,
          color: "#ffffff",
          strokeEnabled: true,
          strokeColor: "#0b0d14",
          strokeWidth: isTitle ? 5 : 4,
          strokePosition: "outer",
          shadowEnabled: true,
          shadowColor: "#000000",
          shadowOpacity: 65,
          shadowDistance: 4,
          shadowAngle: 90,
          shadowBlur: 10,
          bgEnabled: false,
          bgColor: "#0b0d14",
          bgOpacity: 72,
          bgRadius: 10,
          bgPaddingX: 16,
          bgPaddingY: 6,
          bottomPct: isTitle ? 45 : 9.5,
          entranceAnim: "none",
          textX: 0,
          textY: 0,
          textScale: 100,
          textRotation: 0,
          transitionPreset: "none",
        };
        if (wc && !tc && !cue) {
          wc.style = null;
          this.applyStyleToWebcodeFrame(wc);
        } else if (tc) {
          tc.style = def;
        } else if (cue && !this.applyStyleToAllSubtitles) {
          cue.styleOverride = null;
        } else {
          const lane = Number((cue && cue.lane) || 0);
          if (lane > 0) this.subtitleTrackStyles[lane] = { ...def, bottomPct: 3.5, fontSize: 38 };
          else this.subtitleStyle = def;
        }
        this.scheduleAutoSave();
      },

      textInnerBoxStyle(styleObj) {
        const st = styleObj || this.subtitleStyle || {};
        const stageScale = this.videoStageScale();
        const tx = (Number(st.textX || 0) * stageScale).toFixed(1);
        const ty = (Number(st.textY || 0) * stageScale).toFixed(1);
        const tsc = (Number(st.textScale ?? 100) / 100).toFixed(3);
        const trot = Number(st.textRotation || 0).toFixed(1);
        return {
          transform: `translate(${tx}px, ${ty}px) scale(${tsc}) rotate(${trot}deg)`,
          transformOrigin: "center center",
        };
      },

      startMonitorTextDrag(ev, item, isTitle) {
        if (ev.button !== 0 || this.circleEditActive) return;
        ev.stopPropagation();
        if (isTitle) {
          this.selectedTitleId = item.id;
          this.selectedSubId = "";
        } else {
          this.selectedSubId = item.id;
          this.selectedSubIds = [item.id];
          this.selectedTitleId = "";
        }
        this.inspectorView = "clip:text";
        const st = this.activeTextEditableStyle();
        this._dragState = {
          type: "monitor-text-move",
          startX: ev.clientX,
          startY: ev.clientY,
          origX: Number(st.textX || 0),
          origY: Number(st.textY || 0),
          stageWidth: this.videoStageW || 640,
          moved: false,
          _preUndo: this._captureUndoState(),
        };
      },

      startMonitorTextScale(ev) {
        if (ev.button !== 0) return;
        ev.stopPropagation();
        const st = this.activeTextEditableStyle();
        this._dragState = {
          type: "monitor-text-scale",
          startX: ev.clientX,
          startY: ev.clientY,
          origScale: Number(st.textScale ?? 100),
          moved: false,
          _preUndo: this._captureUndoState(),
        };
      },

      toHexColor(c, fb) {
        return normalizeHex(c, fb);
      },

      _buildTextStyleCss(st, scale) {
        const px = Math.max(5, Math.round((st.fontSize || 52) * scale));
        const shadowParts = [];
        const strokePos = st.strokePosition || "outer";
        const sw = Number(st.strokeWidth ?? 4) * scale;
        if (st.strokeEnabled && sw > 0) {
          const sc = st.strokeColor || "#0b0d14";
          const r = Math.max(0.8, sw * 0.55);
          if (strokePos === "outer") {
            for (let a = 0; a < 8; a++) {
              const ang = (a * Math.PI) / 4;
              shadowParts.push(`${(Math.cos(ang) * r).toFixed(1)}px ${(Math.sin(ang) * r).toFixed(1)}px 0 ${sc}`);
            }
          } else if (strokePos === "center") {
            shadowParts.push(
              `-${(r * 0.65).toFixed(1)}px -${(r * 0.65).toFixed(1)}px 0 ${sc}`,
              `${(r * 0.65).toFixed(1)}px -${(r * 0.65).toFixed(1)}px 0 ${sc}`,
              `-${(r * 0.65).toFixed(1)}px ${(r * 0.65).toFixed(1)}px 0 ${sc}`,
              `${(r * 0.65).toFixed(1)}px ${(r * 0.65).toFixed(1)}px 0 ${sc}`
            );
          }
        }
        if (st.shadowEnabled) {
          const dist = Number(st.shadowDistance ?? 4) * scale;
          const rad = (Number(st.shadowAngle ?? 90) * Math.PI) / 180;
          const sx = (Math.cos(rad) * dist).toFixed(1);
          const sy = (Math.sin(rad) * dist).toFixed(1);
          const blur = Math.max(0, Number(st.shadowBlur ?? 10) * scale).toFixed(1);
          const sCol = hexToRgba(st.shadowColor || "#000000", st.shadowOpacity ?? 65);
          shadowParts.push(`${sx}px ${sy}px ${blur}px ${sCol}`);
        }
        const css = {
          fontFamily: st.fontFamily,
          fontSize: px + "px",
          letterSpacing: (st.letterSpacing || 0.14) + "em",
          lineHeight: String(st.lineHeight || 1.35),
          color: st.color || "#ffffff",
          textShadow: shadowParts.join(", ") || "none",
          backgroundColor: st.bgEnabled ? hexToRgba(st.bgColor || "#0b0d14", st.bgOpacity ?? 72) : "transparent",
          borderRadius: st.bgEnabled ? Math.round((st.bgRadius ?? 10) * scale * 1.4) + "px" : "0px",
          padding: st.bgEnabled
            ? `${Math.max(2, Math.round((st.bgPaddingY ?? 6) * scale * 1.2))}px ${Math.max(6, Math.round((st.bgPaddingX ?? 16) * scale * 1.2))}px`
            : "0px 4px",
        };
        if (st.strokeEnabled && sw > 0 && strokePos === "inner") {
          css.webkitTextStroke = `${Math.max(0.5, sw * 0.35).toFixed(1)}px ${st.strokeColor || "#0b0d14"}`;
        }
        return css;
      },

      subtitlePreviewCss(cue) {
        return this._buildTextStyleCss(this.effectiveCueStyle(cue), this.videoStageScale());
      },

      presetThumbCss(styleObj) {
        return this._buildTextStyleCss({ ...this.subtitleStyle, ...(styleObj || {}) }, 0.38);
      },

      subMatchCount() {
        const q = (this.subSearchQuery || "").trim();
        if (!q) return 0;
        let cnt = 0;
        for (const s of this.subtitles) {
          const txt = String(s.text || "");
          if (txt.includes(q)) cnt += txt.split(q).length - 1;
        }
        return cnt;
      },

      replaceInSelectedSubtitle() {
        const q = (this.subSearchQuery || "").trim();
        const cue = this.selectedSubtitleCue();
        if (!q || !cue) return;
        const rep = this.subReplaceText ?? "";
        if (!String(cue.text || "").includes(q)) {
          this.subReplaceFeedback = "当前选中条未命中查找词";
          return;
        }
        this.pushUndoSnapshot();
        cue.text = String(cue.text || "").split(q).join(rep);
        cue.has_internal_space = cue.text.includes(" ");
        this.subReplaceFeedback = `✅ 已替换选中条（→ ${rep || "已删除"}）`;
        this.subSearchQuery = "";
        this.subReplaceText = "";
        this.scheduleAutoSave();
      },

      replaceAllSubtitles() {
        const q = (this.subSearchQuery || "").trim();
        if (!q) return;
        const rep = this.subReplaceText ?? "";
        if (!this.subtitles.some((s) => String(s.text || "").includes(q))) {
          this.subReplaceFeedback = "未找到匹配的字幕内容";
          return;
        }
        this.pushUndoSnapshot();
        let replacedCues = 0;
        let replacedOcc = 0;
        for (const s of this.subtitles) {
          const txt = String(s.text || "");
          if (txt.includes(q)) {
            const parts = txt.split(q);
            replacedOcc += parts.length - 1;
            replacedCues += 1;
            s.text = parts.join(rep);
            s.has_internal_space = s.text.includes(" ");
          }
        }
        this.subReplaceFeedback = replacedCues > 0
          ? `✅ 已在 ${replacedCues} 条字幕中替换 ${replacedOcc} 处`
          : "未找到匹配的字幕内容";
        if (replacedCues > 0) {
          this.subSearchQuery = "";
          this.subReplaceText = "";
          this.scheduleAutoSave();
        }
      },

      async saveStylePresetFrom(styleObj, rawName, sourceKind) {
        const name = String(rawName || "").trim() || "我的自定义样式";
        try {
          const cleanStyle = JSON.parse(JSON.stringify(styleObj || this.activeTextEditableStyle()));
          const d = await safeFetchJson("/api/subtitles/presets", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ name, style: cleanStyle, badge: sourceKind === "title" ? "标题样式" : "自定义" }),
          });
          if (d.items) this.subtitlePresets = d.items;
          this.newPresetName = "";
          this.textSavePresetOpen = false;
          this.newTitlePresetName = "";
          this.titleSavePresetOpen = false;
          this.showToast(`✅ 已保存样式「${name}」到字幕库`, "success");
        } catch (err) {
          alert(formatFriendlyError(err, "保存样式失败"));
        }
      },

      async saveCurrentStyleAsPreset() {
        await this.saveStylePresetFrom(this.activeTextEditableStyle(), this.newPresetName, this.selectedTitleClip() ? "title" : "subtitle");
      },

      async loadTitlePresets() {
        try {
          const d = await safeFetchJson("/api/title/presets");
          if (d && d.ok) this.titlePresets = d.items || [];
        } catch (_e) {}
      },

      async saveActivePresetSmart() {
        const wc = this.selectedWebcode();
        const tc = this.selectedTitleClip();
        if (wc || tc) {
          const payload = wc
            ? {
                kind: "webcode",
                name: String(this.newPresetName || "").trim() || wc.title || "VibeCode 标题条",
                title: wc.title || "案例演示",
                subtitle: wc.subtitle || "",
                html: wc.html || "",
                style: wc.style || {},
                duration: Math.max(1.0, Number(wc.end || 0) - Number(wc.start || 0)),
              }
            : {
                kind: "title",
                name: String(this.newPresetName || "").trim() || tc.text || "花字标题",
                sample_text: tc.text || "标题文字",
                style: JSON.parse(JSON.stringify(tc.style || this.subtitleStyle)),
                duration: Math.max(1.0, Number(tc.end || 0) - Number(tc.start || 0)),
              };
          try {
            const d = await safeFetchJson("/api/title/presets", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(payload),
            });
            if (d && d.ok) {
              this.titlePresets = d.items || this.titlePresets;
              this.textSavePresetOpen = false;
              this.newPresetName = "";
              this.showToast(`🏷️ 已保存到标题库：${payload.name}`, "success");
            }
          } catch (err) {
            this.showToast(formatFriendlyError(err, "保存到标题库失败"), "error");
          }
          return;
        }
        await this.saveCurrentStyleAsPreset();
      },

      insertTitlePreset(tp) {
        if (!tp) return;
        this.pushUndoSnapshot();
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const dur = Number(tp.duration || 3.5);
        if (tp.kind === "webcode" && tp.html) {
          const wc = {
            id: makeId("wc"),
            lane: 0,
            template_id: "title_preset",
            start: st,
            end: round3(st + dur),
            title: tp.title || tp.name || "标题条",
            subtitle: tp.subtitle || "",
            html: tp.html,
            style: tp.style && Object.keys(tp.style).length ? JSON.parse(JSON.stringify(tp.style)) : null,
          };
          this.webcodeClips.push(wc);
          this._resolveOverlayLaneOverlap(wc);
          this.selectedWebcodeId = wc.id;
          this.selectedTitleId = "";
          this.selectedSubId = "";
          this.inspectorView = "clip:text";
          this.syncWebcodeOverlayFrame();
        } else {
          const tc = {
            id: makeId("ttl"),
            lane: 0,
            text: tp.sample_text || tp.name || "花字标题",
            start: st,
            end: round3(st + dur),
            style: JSON.parse(JSON.stringify(tp.style || this.subtitleStyle)),
          };
          this.titleClips.push(tc);
          this._resolveOverlayLaneOverlap(tc);
          this.selectedTitleId = tc.id;
          this.selectedWebcodeId = "";
          this.selectedSubId = "";
          this.inspectorView = "clip:text";
        }
        this.scheduleAutoSave();
      },

      async deleteTitlePreset(presetId) {
        try {
          const d = await safeFetchJson("/api/title/presets/" + encodeURIComponent(presetId), { method: "DELETE" });
          if (d && d.ok) this.titlePresets = d.items || [];
        } catch (err) {
          alert(formatFriendlyError(err, "删除标题预设失败"));
        }
      },

      toggleBottomDrawer(which) {
        if (which === "stash") {
          this.stashDrawerOpen = !this.stashDrawerOpen;
          if (this.stashDrawerOpen) this.bottomPanelFront = "stash";
        } else {
          this.inspectorView = "clip:audio";
        }
      },

      startStashResize(ev) {
        if (ev.button !== 0) return;
        this._dragState = {
          type: "stash-resize",
          startY: ev.clientY,
          origH: Number(this.stashDrawerHeight || 240),
        };
      },

      async deleteSubtitlePreset(presetId) {
        try {
          const d = await safeFetchJson("/api/subtitles/presets/" + encodeURIComponent(presetId), { method: "DELETE" });
          if (d.items) this.subtitlePresets = d.items;
        } catch (err) {
          alert(formatFriendlyError(err, "删除样式失败"));
        }
      },

      selectSubtitleCue(sub) {
        if (!sub) return;
        this.selectedSubId = sub.id;
        this.selectedSubIds = [sub.id];
        this.selectedTitleId = "";
        this.selectedWebcodeId = "";
        this.selectedBrollId = "";
        this.seekTo(sub.start);
        this._scrollPlayheadIntoCenter(sub.start, true);
      },

      async startSubtitleTranscribe(overrideScript) {
        if (!this.videoPath) {
          alert("请先导入视频后再智能识别字幕");
          return;
        }
        const effScript = overrideScript !== undefined ? overrideScript : this.scriptText;
        this.inspectorView = "primary:subtitle";
        this.subJobRunning = true;
        this.subJobProgress = 5;
        this.subJobElapsedSec = 0;
        this.subJobStage = "1/5 正在启动字幕识别任务...";
        if (this._subJobTimer) clearInterval(this._subJobTimer);
        this._subJobTimer = setInterval(() => {
          if (this.subJobRunning) this.subJobElapsedSec += 1;
        }, 1000);

        try {
          const r = await fetch("/api/subtitles/transcribe", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              video_path: this.videoPath,
              script_text: effScript,
              fps: this.fps || 30,
              output_language: this.subtitleOutputLang || "zh-Hans",
              ai_proofread: Boolean(this.subtitleAiProofread || String(effScript || "").trim()),
            }),
          });
          const job = await r.json();
          if (job.job_id) {
            this.subJobId = job.job_id;
            this._pollSubtitleJob(job.job_id);
          } else {
            this.subJobRunning = false;
            if (this._subJobTimer) { clearInterval(this._subJobTimer); this._subJobTimer = null; }
            this.subJobStage = "启动失败，请重试";
          }
        } catch (err) {
          this.subJobRunning = false;
          if (this._subJobTimer) { clearInterval(this._subJobTimer); this._subJobTimer = null; }
          this.subJobStage = "启动失败";
          this.showToast(formatFriendlyError(err, "启动字幕识别失败"), "error");
        }
      },

      async cancelSubtitleJob() {
        const jid = this.subJobId;
        if (!jid) return;
        this.subJobStage = "正在停止并清理临时碎片...";
        try {
          await safeFetchJson("/api/subtitles/cancel/" + encodeURIComponent(jid), { method: "POST" });
        } catch (_e) {}
      },

      async translateSubtitlesToLane() {
        const baseCues = this.subtitles.filter((s) => Number(s.lane || 0) === 0);
        if (!baseCues.length) {
          this.showToast("请先识别或导入基础字幕轨后再执行 AI 翻译", "error");
          return;
        }
        this.subTranslateLoading = true;
        try {
          const d = await safeFetchJson("/api/subtitles/translate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              cues: baseCues,
              target_lang: this.subtitleTranslateLang || "en",
            }),
          });
          if (d && d.ok && Array.isArray(d.cues)) {
            this.pushUndoSnapshot();
            this.subtitles = [...this.subtitles.filter((s) => Number(s.lane || 0) !== 1), ...d.cues];
            this.extraTrackLanes = { ...this.extraTrackLanes, subtitle: Math.max(2, Number((this.extraTrackLanes && this.extraTrackLanes.subtitle) || 1)) };
            this.getSubtitleLaneStyle(1);
            this.scheduleAutoSave();
            this.showToast(`🌐 已将 ${d.cues.length} 条字幕翻译并写入「字幕轨 2」`, "success");
          }
        } catch (err) {
          alert(formatFriendlyError(err, "AI 字幕翻译失败"));
        } finally {
          this.subTranslateLoading = false;
        }
      },

      async _pollSubtitleJob(jobId) {
        const stopTimer = () => {
          if (this._subJobTimer) {
            clearInterval(this._subJobTimer);
            this._subJobTimer = null;
          }
        };
        const poll = async () => {
          try {
            const r = await fetch("/api/subtitles/job/" + encodeURIComponent(jobId));
            const st = await r.json();
            this.subJobProgress = st.progress || 0;
            this.subJobStage = st.stage || "";
            if (st.status === "done") {
              this.subJobRunning = false;
              this.subJobId = "";
              stopTimer();
              this.subtitles = st.cues || [];
              this.scheduleAutoSave();
              this.showToast(st.stage || `已完成字幕生成（共 ${this.subtitles.length} 条）`, "success");
            } else if (st.status === "cancelled") {
              this.subJobRunning = false;
              this.subJobId = "";
              stopTimer();
              this.showToast("已停止字幕识别并清理临时碎片", "info");
            } else if (st.status === "error") {
              this.subJobRunning = false;
              this.subJobId = "";
              stopTimer();
              alert("字幕识别失败：" + (st.error || "未知错误"));
            } else {
              setTimeout(poll, 450);
            }
          } catch (_e) {
            if (this.subJobRunning) setTimeout(poll, 900);
          }
        };
        setTimeout(poll, 350);
      },

      async splitSubtitleFromInput(ev, sub) {
        const input = ev.target;
        const txt = String(sub.text || "");
        const s0 = input.selectionStart || 0;
        const s1 = input.selectionEnd || 0;
        let splitIdx = 0;
        if (s1 > s0) {
          splitIdx = (s0 === 0 && s1 < txt.length) ? s1 : s0;
        } else if (s0 > 0 && s0 < txt.length) {
          splitIdx = s0;
        } else if (txt.includes(" ")) {
          splitIdx = txt.indexOf(" ");
        }
        if (splitIdx <= 0 || splitIdx >= txt.length) return;
        await this._executeSubtitleSplit(sub, splitIdx);
      },

      async splitSubtitleAtFirstSpace(sub) {
        const sp = String(sub.text || "").indexOf(" ");
        if (sp > 0) await this._executeSubtitleSplit(sub, sp);
      },

      async splitSubtitleAtPlayhead(sub) {
        const dur = Math.max(0.1, sub.end - sub.start);
        const ratio = Math.max(0.15, Math.min(0.85, (this.currentTime - sub.start) / dur));
        const splitIdx = Math.max(1, Math.min(sub.text.length - 1, Math.round(sub.text.length * ratio)));
        await this._executeSubtitleSplit(sub, splitIdx);
      },

      async splitSubtitleAtSec(sub, cutSec) {
        const dur = Math.max(0.1, sub.end - sub.start);
        const ratio = Math.max(0.15, Math.min(0.85, (cutSec - sub.start) / dur));
        const splitIdx = Math.max(1, Math.min(sub.text.length - 1, Math.round(sub.text.length * ratio)));
        await this._executeSubtitleSplit(sub, splitIdx);
      },

      async _executeSubtitleSplit(sub, splitIdx) {
        const r = await fetch("/api/subtitles/split", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cue: sub, split_index: splitIdx, video_path: this.videoPath, fps: this.fps }),
        });
        const d = await r.json();
        if (r.ok && d.ok && Array.isArray(d.cues)) {
          const i = this.subtitles.findIndex((x) => x.id === sub.id);
          if (i >= 0) {
            this.pushUndoSnapshot();
            this.subtitles.splice(i, 1, ...d.cues);
            this.selectedSubId = d.cues[1].id;
            this.selectedSubIds = [d.cues[1].id];
            this.scheduleAutoSave();
          }
        }
      },

      async checkAsrModelStatus() {
        try {
          const d = await safeFetchJson("/api/subtitles/model-status");
          if (d.ok) {
            this.asrModelStatus = d;
            if (d.install_state) this.asrInstallState = d.install_state;
            if (d.installing) this.pollAsrModelInstall();
          }
        } catch (_e) {}
      },

      async installAsrModel() {
        try {
          this.asrInstallState = { status: "running", progress: 5, stage: "正在启动语音识别依赖检查...", error: "" };
          const d = await safeFetchJson("/api/subtitles/install-model", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ model_id: "mlx-community/whisper-small-mlx" }),
          });
          if (d.ok) {
            this.asrInstallState = d;
            this.pollAsrModelInstall();
          }
        } catch (err) {
          this.asrInstallState = { status: "error", progress: 100, stage: "安装失败", error: formatFriendlyError(err, "安装失败") };
        }
      },

      pollAsrModelInstall() {
        if (this._asrInstallPollTimer) clearTimeout(this._asrInstallPollTimer);
        const step = async () => {
          try {
            const d = await safeFetchJson("/api/subtitles/install-status");
            if (d.ok) {
              this.asrInstallState = d;
              if (d.model_status) this.asrModelStatus = d.model_status;
              if (d.status === "running") {
                this._asrInstallPollTimer = setTimeout(step, 600);
                return;
              }
              if (d.status === "done") {
                this.showToast("✅ 本地语音识别模型已安装就绪", "success");
              }
            }
          } catch (_e) {}
        };
        this._asrInstallPollTimer = setTimeout(step, 450);
      },

      onSubtitleTextareaKeydown(ev, sub) {
        if (ev.key === "Enter" && !ev.shiftKey) {
          ev.preventDefault();
          this.splitSubtitleFromInput(ev, sub);
        } else if (ev.key === "Backspace" && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
          const el = ev.target;
          if (el && el.selectionStart === 0 && el.selectionEnd === 0) {
            ev.preventDefault();
            this.mergeSubtitleWithPrev(sub);
          }
        }
      },

      mergeSubtitleWithPrev(sub) {
        const i = this.subtitles.findIndex((x) => x.id === sub.id);
        if (i <= 0) return;
        this.pushUndoSnapshot();
        const prv = this.subtitles[i - 1];
        const prevTxt = String(prv.text || "").trim();
        const curTxt = String(sub.text || "").trim();
        const needSpace = /[A-Za-z0-9]$/.test(prevTxt) && /^[A-Za-z0-9]/.test(curTxt);
        prv.text = prevTxt + (needSpace ? " " : "") + curTxt;
        prv.end = Math.max(Number(prv.end || 0), Number(sub.end || 0));
        prv.has_internal_space = prv.text.includes(" ");
        this.subtitles.splice(i, 1);
        this.selectedSubId = prv.id;
        this.selectedSubIds = [prv.id];
        this.scheduleAutoSave();
      },

      mergeSubtitleWithNext(sub) {
        const i = this.subtitles.findIndex((x) => x.id === sub.id);
        if (i < 0 || i + 1 >= this.subtitles.length) return;
        this.pushUndoSnapshot();
        const nxt = this.subtitles[i + 1];
        sub.text = (sub.text + " " + nxt.text).trim();
        sub.end = nxt.end;
        sub.has_internal_space = sub.text.includes(" ");
        this.subtitles.splice(i + 1, 1);
        this._pruneEmptySubtitleLanes();
        this.scheduleAutoSave();
      },

      removeSubtitleCue(id) {
        this.pushUndoSnapshot();
        this.subtitles = this.subtitles.filter((s) => s.id !== id);
        this.selectedSubIds = this.selectedSubIds.filter((sid) => sid !== id);
        if (this.selectedSubId === id) this.selectedSubId = this.selectedSubIds[0] || "";
        this._pruneEmptySubtitleLanes();
        this.scheduleAutoSave();
      },

      removeSelectedSubtitles() {
        const ids = new Set(this.selectedSubIds.length ? this.selectedSubIds : (this.selectedSubId ? [this.selectedSubId] : []));
        if (!ids.size) return;
        this.pushUndoSnapshot();
        this.subtitles = this.subtitles.filter((s) => !ids.has(s.id));
        this.selectedSubIds = [];
        this.selectedSubId = "";
        this._pruneEmptySubtitleLanes();
        this.scheduleAutoSave();
      },

      addBlankSubtitleAtPlayhead() {
        this.pushUndoSnapshot();
        const st = round3(this.currentTime);
        const cue = {
          id: makeId("sub"),
          start: st,
          end: round3(st + 2.0),
          text: "双击输入新字幕",
          mode: "manual",
          has_internal_space: false,
          words: [],
        };
        this.subtitles.push(cue);
        this.subtitles.sort((a, b) => a.start - b.start);
        this.selectedSubId = cue.id;
        this.selectedSubIds = [cue.id];
        this.selectedTitleId = "";
        this.inspectorView = "primary:subtitle";
        this.scheduleAutoSave();
      },

      async recalibrateSubtitles() {
        if (!this.videoPath || !this.subtitles.length) return;
        const r = await fetch("/api/subtitles/recalibrate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ cues: this.subtitles, video_path: this.videoPath, fps: this.fps }),
        });
        const d = await r.json();
        if (d.ok) {
          this.subtitles = d.cues || this.subtitles;
          this.scheduleAutoSave();
        }
      },

      availableSubtitleExportTracks() {
        return this.trackLaneIndices("subtitle").map((lane) => {
          const key = "subtitle:" + lane;
          const defName = "字幕轨 " + (lane + 1);
          const name = this.getTrackDisplayName(key, defName);
          const cues = this.subtitles.filter((s) => !s.disabled && Number(s.lane || 0) === lane);
          return { lane, key, name, cues };
        });
      },

      openSrtExportModal() {
        const tracks = this.availableSubtitleExportTracks();
        const nonEmpty = tracks.filter((tr) => tr.cues.length > 0).map((tr) => tr.key);
        this.srtExportSelectedKeys = nonEmpty.length ? nonEmpty : tracks.map((tr) => tr.key);
        this.srtExportStatus = "";
        this.srtExportError = false;
        this.$refs.srtExportDialog.showModal();
      },

      toggleSrtExportTrack(key) {
        if (this.srtExportSelectedKeys.includes(key)) {
          this.srtExportSelectedKeys = this.srtExportSelectedKeys.filter((k) => k !== key);
        } else {
          this.srtExportSelectedKeys = [...this.srtExportSelectedKeys, key];
        }
      },

      selectSrtExportPreset(mode) {
        const tracks = this.availableSubtitleExportTracks();
        if (mode === "all") {
          this.srtExportSelectedKeys = tracks.map((t) => t.key);
        } else {
          this.srtExportSelectedKeys = tracks.filter((t) => t.cues.length > 0).map((t) => t.key);
        }
      },

      async runSrtExport() {
        const all = this.availableSubtitleExportTracks();
        const selected = all.filter((tr) => this.srtExportSelectedKeys.includes(tr.key));
        if (!selected.length) {
          this.srtExportError = true;
          this.srtExportStatus = "请至少勾选一条要导出的字幕轨道";
          return;
        }
        const totalCues = selected.reduce((acc, tr) => acc + tr.cues.length, 0);
        if (totalCues === 0) {
          this.srtExportError = true;
          this.srtExportStatus = "所选字幕轨暂无字幕内容，请勾选非空字幕轨";
          return;
        }
        const safeProj = String(this.projectName || "泡影字幕").replace(/[\\/:*?"<>|]/g, "_").trim() || "泡影字幕";
        this.srtExportRunning = true;
        this.srtExportError = false;
        try {
          if (selected.length === 1) {
            const tr = selected[0];
            const safeTrack = String(tr.name || "字幕轨").replace(/[\\/:*?"<>|]/g, "_").trim() || "字幕轨";
            const defaultFilename = `${safeProj}_${safeTrack}.srt`;
            if (this.isNativeApp) {
              const nat = await callNativeBridge("saveFile", {
                defaultName: defaultFilename,
                ext: "srt",
                message: "选择 SRT 字幕保存位置",
              });
              if (!nat || !nat.ok || !nat.path) return;
              const d = await safeFetchJson("/api/subtitles/save-srt", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cues: tr.cues, fps: this.fps, save_path: nat.path, video_path: this.videoPath, project_id: this.projectId }),
              });
              if (d && d.ok) {
                this.srtExportStatus = `✅ 已导出 SRT 字幕：${d.filename || nat.name}`;
                this.showToast(`✅ 已导出 SRT 字幕：${d.filename || nat.name}`, "success");
                this.revealMacPath(d.file_path || nat.path);
              }
            } else {
              const d = await safeFetchJson("/api/subtitles/export-srt", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({ cues: tr.cues, fps: this.fps, project_name: `${safeProj}_${safeTrack}`, video_path: this.videoPath, project_id: this.projectId }),
              });
              if (d && d.ok && d.srt) {
                this._downloadTextFile(d.filename || defaultFilename, d.srt);
                this.srtExportStatus = `✅ 已导出 SRT 字幕：${d.filename || defaultFilename}`;
                this.showToast(`✅ 已导出 SRT 字幕：${d.filename || defaultFilename}`, "success");
              }
            }
          } else {
            if (this.isNativeApp) {
              const nat = await callNativeBridge("pickFolder", {
                message: `选择多语字幕保存目录（将为 ${selected.length} 条字幕轨分别导出独立 SRT）`,
              });
              if (!nat || !nat.ok || !nat.path) return;
              const d = await safeFetchJson("/api/subtitles/save-srt-batch", {
                method: "POST",
                headers: { "Content-Type": "application/json" },
                body: JSON.stringify({
                  tracks: selected.map((tr) => ({ name: tr.name, cues: tr.cues })),
                  fps: this.fps,
                  output_dir: nat.path,
                  project_name: this.projectName,
                  video_path: this.videoPath,
                  project_id: this.projectId,
                }),
              });
              if (d && d.ok) {
                const cnt = (d.files || []).length;
                this.srtExportStatus = `✅ 已分别导出 ${cnt} 份独立 SRT 字幕至：${d.output_dir}`;
                this.showToast(`✅ 已分别导出 ${cnt} 份独立 SRT 字幕`, "success");
                if (d.files && d.files[0]) this.revealMacPath(d.files[0]);
              }
            } else {
              for (const tr of selected) {
                const safeTrack = String(tr.name || "字幕轨").replace(/[\\/:*?"<>|]/g, "_").trim() || "字幕轨";
                const d = await safeFetchJson("/api/subtitles/export-srt", {
                  method: "POST",
                  headers: { "Content-Type": "application/json" },
                  body: JSON.stringify({ cues: tr.cues, fps: this.fps, project_name: `${safeProj}_${safeTrack}` }),
                });
                if (d && d.ok && d.srt) {
                  this._downloadTextFile(d.filename || `${safeProj}_${safeTrack}.srt`, d.srt);
                }
              }
              this.srtExportStatus = `✅ 已分别导出 ${selected.length} 份独立 SRT 字幕`;
              this.showToast(`✅ 已分别导出 ${selected.length} 份独立 SRT 字幕`, "success");
            }
          }
        } catch (err) {
          this.srtExportError = true;
          this.srtExportStatus = "❌ " + formatFriendlyError(err, "导出 SRT 失败");
        } finally {
          this.srtExportRunning = false;
        }
      },

      async exportSrt() {
        this.openSrtExportModal();
      },

      async exportStillFrame() {
        if (!this.videoPath) {
          this.showToast("请先挂载参考片后再导出静帧", "info");
          return;
        }
        const t = this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime;
        const safeName = String(this.projectName || "泡影静帧").replace(/[\\/:*?"<>|]/g, "_").trim() || "泡影静帧";
        const tcTag = this.formatTime(t, true).replace(/:/g, "-");
        let outputPath = "";
        if (this.isNativeApp) {
          const nat = await callNativeBridge("saveFile", {
            defaultName: `${safeName}_${tcTag}.png`,
            ext: "png",
            message: "导出当前监视器画面静帧 (PNG)",
          });
          if (!nat || !nat.ok || !nat.path) return;
          outputPath = nat.path;
        }
        try {
          this.showToast("正在合成当前帧（含字幕与贴图包装）...", "info");
          const d = await safeFetchJson("/api/export/still-frame", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              video_path: this.videoPath,
              time_sec: t,
              duration: this.duration,
              fps: this.fps,
              output_path: outputPath,
              include_subtitles: true,
              subtitles: this.subtitles,
              subtitle_style: this.subtitleStyle,
              sticker_clips: this.stickerClips,
              title_clips: this.titleClips,
              webcode_clips: this.webcodeClips,
            }),
          });
          if (d && d.ok && d.output_path) {
            this.showToast(`✅ 已导出静帧 (${d.width}×${d.height})：${d.output_path.split("/").pop()}`, "success");
            if (this.isNativeApp) this.revealMacPath(d.output_path);
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "导出静帧失败"), "error");
        }
      },

      availableAudioExportTracks() {
        const list = [];
        if (this.videoPath) {
          list.push({
            key: "ref",
            kind: "ref",
            name: "原片人声",
            detail: `${Number(this.refAudioDb || 0)}dB${this.refAudioMuted ? " · 已静音" : ""}`,
          });
        }
        for (const lane of this.trackLaneIndices("bgm")) {
          const defName = lane === 0 ? "音乐轨 1" : `音乐轨 ${lane + 1}`;
          const name = this.getTrackDisplayName("bgm:" + lane, defName);
          const cnt = this.clips.filter((c) => c.track === "bgm" && Number(c.lane || 0) === lane).length;
          list.push({ key: "bgm:" + lane, kind: "bgm", name, detail: `${cnt} 片段` });
        }
        for (const lane of this.trackLaneIndices("sfx")) {
          const defName = lane === 0 ? "音效轨 1" : `音效轨 ${lane + 1}`;
          const name = this.getTrackDisplayName("sfx:" + lane, defName);
          const cnt = this.clips.filter((c) => c.track === "sfx" && Number(c.lane || 0) === lane).length;
          list.push({ key: "sfx:" + lane, kind: "sfx", name, detail: `${cnt} 片段` });
        }
        return list;
      },

      openAudioExportModal() {
        const tracks = this.availableAudioExportTracks();
        this.audioExportSelectedKeys = tracks
          .filter((tr) => tr.kind === "ref" || !tr.detail.startsWith("0 片段"))
          .map((tr) => tr.key);
        if (!this.audioExportSelectedKeys.length) {
          this.audioExportSelectedKeys = tracks.map((tr) => tr.key);
        }
        this.audioExportStatus = "";
        this.audioExportError = false;
        this.$refs.audioExportDialog.showModal();
      },

      toggleAudioExportTrack(key) {
        if (this.audioExportSelectedKeys.includes(key)) {
          this.audioExportSelectedKeys = this.audioExportSelectedKeys.filter((k) => k !== key);
        } else {
          this.audioExportSelectedKeys = [...this.audioExportSelectedKeys, key];
        }
      },

      selectAudioExportPreset(mode) {
        const tracks = this.availableAudioExportTracks();
        if (mode === "all") {
          this.audioExportSelectedKeys = tracks.map((t) => t.key);
        } else if (mode === "bgm") {
          this.audioExportSelectedKeys = tracks.filter((t) => t.kind === "bgm").map((t) => t.key);
        } else if (mode === "sfx") {
          this.audioExportSelectedKeys = tracks.filter((t) => t.kind === "sfx").map((t) => t.key);
        }
      },

      async runAudioExport() {
        const all = this.availableAudioExportTracks();
        const selected = all.filter((tr) => this.audioExportSelectedKeys.includes(tr.key));
        if (!selected.length) {
          this.audioExportError = true;
          this.audioExportStatus = "请至少勾选一条要导出的音频轨道";
          return;
        }
        const safeProj = String(this.projectName || "泡影音频").replace(/[\\/:*?"<>|]/g, "_").trim() || "泡影音频";
        const ext = this.audioExportFormat || "wav";
        let outputPath = "";
        let outputDir = "";
        if (this.isNativeApp) {
          if (this.audioExportMode === "bus") {
            const nat = await callNativeBridge("saveFile", {
              defaultName: `${safeProj}_总线混音.${ext}`,
              ext,
              message: "选择总线混音音频导出路径",
            });
            if (!nat || !nat.ok || !nat.path) return;
            outputPath = nat.path;
          } else {
            const nat = await callNativeBridge("pickFolder", {
              message: "选择分轨音频保存目录（将按轨道名分别输出）",
            });
            if (!nat || !nat.ok || !nat.path) return;
            outputDir = nat.path;
          }
        }
        this.audioExportRunning = true;
        this.audioExportError = false;
        this.audioExportStatus = this.audioExportMode === "bus" ? "正在混合渲染总线音频..." : `正在分别渲染 ${selected.length} 条独立分轨音频...`;
        try {
          const d = await safeFetchJson("/api/export/audio-stems", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              mode: this.audioExportMode,
              format: ext,
              project_name: this.projectName,
              video_path: this.videoPath,
              duration: this.effectiveDuration(),
              tracks: selected.map((tr) => ({ key: tr.key, name: tr.name })),
              clips: this.clips.filter((c) => !c.disabled),
              ref_audio_db: this.refAudioDb,
              ref_keyframes: this.refKeyframes,
              master_bgm_db: this.masterBgmDb,
              master_sfx_db: this.masterSfxDb,
              output_path: outputPath,
              output_dir: outputDir,
            }),
          });
          if (d && d.ok) {
            if (d.mode === "bus") {
              this.audioExportStatus = `✅ 总线音频导出完成：${d.output_path}`;
              this.showToast("✅ 已导出总线混音音频", "success");
              if (this.isNativeApp && d.output_path) this.revealMacPath(d.output_path);
            } else {
              this.audioExportStatus = `✅ 已分轨导出 ${(d.files || []).length} 个音频文件至：${d.output_dir}`;
              this.showToast(`✅ 已导出 ${(d.files || []).length} 条分轨音频`, "success");
              if (this.isNativeApp && d.files && d.files[0]) this.revealMacPath(d.files[0]);
            }
          }
        } catch (err) {
          this.audioExportError = true;
          this.audioExportStatus = "❌ " + formatFriendlyError(err, "导出音频失败");
        } finally {
          this.audioExportRunning = false;
        }
      },

      applySubtitlePreset(preset) {
        this.pushUndoSnapshot();
        this.subtitleStyle = { ...this.subtitleStyle, ...(preset.style || {}) };
        this.applyStyleToAllSubtitles = true;
        this.inspectorView = "clip:text";
        this.scheduleAutoSave();
      },

      applySubtitlePresetToSelected(preset) {
        const cue = this.selectedSubtitleCue();
        if (!cue) {
          this.applySubtitlePreset(preset);
          return;
        }
        this.pushUndoSnapshot();
        cue.styleOverride = { ...(preset.style || {}) };
        this.applyStyleToAllSubtitles = false;
        this.inspectorView = "clip:text";
        this.scheduleAutoSave();
      },

      // ----------------------------------------------------------------
      // WebCode & B-Roll Overlays (Seekable Sandbox)
      // ----------------------------------------------------------------
      activeWebcodeOverlay(overrideTime) {
        const t = overrideTime !== undefined ? overrideTime : (this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime);
        return this.webcodeClips.find((w) => !w.disabled && t >= w.start && t <= w.end) || null;
      },

      syncWebcodeOverlayFrame(overrideTime) {
        if (this.webcodeClips.length === 0 && !this.activeWebcodeClipId && !this.activeWebcodeHtml) return;
        const t = overrideTime !== undefined ? overrideTime : (this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime);
        const active = this.activeWebcodeOverlay(t);
        if (!active) {
          this.activeWebcodeClipId = "";
          this.activeWebcodeHtml = "";
          this.activeWebcodeBounds = null;
          return;
        }
        const changed = this.activeWebcodeClipId !== active.id;
        if (changed) {
          this.activeWebcodeClipId = active.id;
          this.activeWebcodeHtml = active.html || "";
          this.activeWebcodeBounds = null;
        }
        const sendMsgs = () => {
          const frame = this.$refs.webcodePreviewFrame;
          if (!frame || !frame.contentWindow) return;
          try {
            if (changed) {
              frame.contentWindow.postMessage({ type: "paoying-init", clipId: active.id }, "*");
              if (active.style) frame.contentWindow.postMessage({ type: "paoying-style", style: active.style }, "*");
            }
            frame.contentWindow.postMessage(
              { type: "paoying-seek", localSec: Math.max(0, t - active.start), durationSec: Math.max(0.2, active.end - active.start) },
              "*"
            );
          } catch (_e) {}
        };
        sendMsgs();
        if (changed) setTimeout(sendMsgs, 60);
      },

      webcodeTightBoxStyle(wc) {
        if (!wc) return { display: "none" };
        const s = this.videoStageScale();
        const b = this.activeWebcodeBounds;
        if (b && (!b.clipId || b.clipId === wc.id) && b.w >= 16 && b.h >= 12 && b.w < 1800) {
          const pad = 6;
          return {
            left: Math.max(0, b.x * s - pad).toFixed(1) + "px",
            top: Math.max(0, b.y * s - pad).toFixed(1) + "px",
            width: Math.max(36, b.w * s + pad * 2).toFixed(1) + "px",
            height: Math.max(24, b.h * s + pad * 2).toFixed(1) + "px",
          };
        }
        return { left: "14%", top: "54%", width: "72%", height: "24%" };
      },

      startMonitorClipScale(ev, clip, kind) {
        if (!clip || ev.button !== 0) return;
        ev.stopPropagation();
        if (!clip.transform) clip.transform = { x: 0, y: 0, scale: 100, rotate: 0, opacity: 100 };
        this._dragState = {
          type: "monitor-clip-scale",
          kind: kind || "webcode",
          clip,
          startX: ev.clientX,
          startY: ev.clientY,
          origScale: Number(clip.transform.scale ?? 100),
          moved: false,
          _preUndo: this._captureUndoState(),
        };
      },

      updateWebcodeTextInPlace(wc) {
        if (!wc) return;
        const frame = this.$refs.webcodePreviewFrame;
        if (frame && frame.contentWindow && this.activeWebcodeClipId === wc.id) {
          try {
            frame.contentWindow.postMessage({ type: "paoying-text", title: wc.title || "", subtitle: wc.subtitle || "" }, "*");
          } catch (_e) {}
        }
        try {
          const parser = new DOMParser();
          const doc = parser.parseFromString(String(wc.html || ""), "text/html");
          const root = doc.getElementById("card") || doc.body;
          if (root) {
            let tEl = root.querySelector('[data-role="title"], .title, h1, h2');
            let sEl = root.querySelector('[data-role="sub"], [data-role="subtitle"], .sub, .subtitle, p');
            if (!tEl || !sEl) {
              const leaves = [];
              const walk = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
              let node;
              while ((node = walk.nextNode())) {
                const pe = node.parentElement;
                if (pe && pe.tagName !== "SCRIPT" && pe.tagName !== "STYLE" && String(node.nodeValue || "").trim()) {
                  if (!leaves.includes(pe)) leaves.push(pe);
                }
              }
              if (!tEl && leaves.length >= 1) tEl = leaves[0];
              if (!sEl && leaves.length >= 2 && leaves[1] !== tEl) sEl = leaves[1];
            }
            if (tEl) tEl.textContent = wc.title || "";
            if (sEl) sEl.textContent = wc.subtitle || "";
            wc.html = "<!DOCTYPE html>\n" + doc.documentElement.outerHTML;
          }
        } catch (_e) {}
        this.scheduleAutoSave();
      },

      applyStyleToWebcodeFrame(wc) {
        if (!wc) return;
        const frame = this.$refs.webcodePreviewFrame;
        if (frame && frame.contentWindow && this.activeWebcodeClipId === wc.id) {
          try {
            frame.contentWindow.postMessage({ type: "paoying-style", style: wc.style || {} }, "*");
          } catch (_e) {}
        }
      },

      selectedWebcode() {
        return this.webcodeClips.find((w) => w.id === this.selectedWebcodeId) || null;
      },

      insertWebcodeTemplate(tpl) {
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const dur = Number(tpl.defaultDuration || 4.0);
        const wc = {
          id: makeId("wc"),
          lane: 0,
          template_id: tpl.id,
          start: st,
          end: round3(st + dur),
          title: tpl.defaultTitle,
          subtitle: tpl.defaultSubtitle,
          html: tpl.preview_html,
        };
        this.webcodeClips.push(wc);
        this._resolveOverlayLaneOverlap(wc);
        this.selectedWebcodeId = wc.id;
        this.selectedTitleId = "";
        this.selectedSubId = "";
        this.inspectorView = "clip:text";
        this.syncWebcodeOverlayFrame();
        this.scheduleAutoSave();
      },

      async refreshAgentStatus() {
        try {
          const d = await safeFetchJson("/api/agent/status");
          if (d.ok) {
            this.agentStatus = d;
            if (!this.agentModelOverride && d.model) this.agentModelOverride = d.model;
            await this.fetchAgentModels(this.agentProviderOverride || d.provider || "auto");
          }
        } catch (_e) {}
      },

      async fetchAgentModels(provider) {
        this.agentModelsLoading = true;
        try {
          const prov = encodeURIComponent(provider || "");
          const d = await safeFetchJson("/api/agent/models?provider=" + prov);
          if (d.ok && Array.isArray(d.models)) {
            this.agentModels = d.models;
            if (this.agentModelOverride && !this.agentModels.some((m) => m.id === this.agentModelOverride)) {
              this.agentModelOverride = "";
            }
          }
        } catch (_e) {
          this.agentModels = [];
        } finally {
          this.agentModelsLoading = false;
        }
      },

      rangeSubtitleLines() {
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const ed = round3(this.rangeOut !== null && this.rangeOut > st ? this.rangeOut : st + 4.0);
        const hits = this.subtitles
          .filter((s) => Number(s.end) >= st - 0.05 && Number(s.start) <= ed + 0.05)
          .map((s) => String(s.text || "").trim())
          .filter(Boolean);
        if (hits.length > 0) return hits.slice(0, 6);
        const active = this.activeSubtitleCue();
        return active && active.text ? [String(active.text).trim()] : [];
      },

      startMonitorClipTransformDrag(ev, clip, kind) {
        if (!clip || ev.button !== 0) return;
        const stageEl = this.$refs.monitorStage;
        if (!stageEl) return;
        ev.stopPropagation();
        if (!clip.transform) clip.transform = { x: 0, y: 0, scale: 100, rotate: 0, opacity: 100 };
        if (kind === "webcode") {
          this.selectedWebcodeId = clip.id;
          this.selectedTitleId = "";
          this.selectedSubId = "";
          this.selectedStickerId = "";
        } else if (kind === "title") {
          this.selectedTitleId = clip.id;
          this.selectedWebcodeId = "";
          this.selectedSubId = "";
          this.selectedStickerId = "";
        } else if (kind === "sticker") {
          this.selectedStickerId = clip.id;
          this.selectedWebcodeId = "";
          this.selectedTitleId = "";
          this.selectedSubId = "";
          if (!String(this.inspectorView || "").startsWith("primary:")) {
            this.inspectorView = "clip:transform";
          }
        }
        this._dragState = {
          type: "monitor-clip-move",
          kind: kind || "webcode",
          clip,
          startX: ev.clientX,
          startY: ev.clientY,
          origX: Number(clip.transform.x || 0),
          origY: Number(clip.transform.y || 0),
          stageWidth: this.videoStageW || stageEl.clientWidth || 640,
          stageRect: stageEl.getBoundingClientRect(),
          moved: false,
          _preUndo: this._captureUndoState(),
        };
      },

      async generateWebcodeClip() {
        const subLines = this.rangeSubtitleLines();
        if (!this.webcodePrompt.trim() && subLines.length === 0) {
          this.showToast("请框选包含字幕的时间区间或输入包装需求", "error");
          return;
        }
        this.webcodeLoading = true;
        this.vibeElapsedSec = "0.0";
        this.vibeStageText = "正在连接智能体并解析字幕文案...";
        const t0 = performance.now();
        const progressTimer = setInterval(() => {
          const el = (performance.now() - t0) / 1000;
          this.vibeElapsedSec = el.toFixed(1);
          if (el < 2.0) this.vibeStageText = "正在连接智能体并解析字幕文案...";
          else if (el < 6.0) this.vibeStageText = "正在构思极简排版与 2D 缓动关键帧...";
          else this.vibeStageText = "正在编译 1920x1080 透明动效预览层...";
        }, 200);
        try {
          const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
          const ed = round3(this.rangeOut !== null && this.rangeOut > st ? this.rangeOut : st + 4.0);
          const d = await safeFetchJson("/api/vibecode/agent-generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              prompt: this.webcodePrompt,
              start_sec: st,
              end_sec: ed,
              video_path: this.videoPath || "",
              subtitle_lines: subLines,
              provider: this.agentProviderOverride || "",
              model: this.agentModelOverride || "",
            }),
          });
          if (d.ok) {
            this.pendingGeneratedVibe = {
              id: d.id || makeId("wc"),
              title: d.title || "字幕包装条",
              subtitle: d.subtitle || "",
              html: d.html || "",
              compact_preview_html: d.compact_preview_html || d.html || "",
              duration: Math.max(1.5, ed - st),
              provider: d.provider || "builtin",
            };
            this.pendingPresetName = d.title || "";
            this.fetchVibecodeCache();
            this.showToast(d.reply || "✨ 已生成字幕条预览，可插入选定区间或存为全局预设", "success");
          }
        } catch (err) {
          alert(formatFriendlyError(err, "VibeCode 字幕包装生成失败"));
        } finally {
          clearInterval(progressTimer);
          this.webcodeLoading = false;
        }
      },

      insertPendingVibeOnly() {
        const pv = this.pendingGeneratedVibe;
        if (!pv) return;
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const dur = Number(pv.duration || 4.0);
        const wc = {
          id: makeId("wc"),
          template_id: "custom",
          start: st,
          end: round3(st + dur),
          title: pv.title || "案例演示",
          subtitle: pv.subtitle || "",
          html: pv.html || "",
        };
        this.webcodeClips.push(wc);
        this.selectedWebcodeId = wc.id;
        this.selectedTitleId = "";
        this.selectedSubId = "";
        this.pendingGeneratedVibe = null;
        this.webcodePrompt = "";
        this.inspectorView = "clip:text";
        this.syncWebcodeOverlayFrame();
        this.scheduleAutoSave();
      },

      async savePendingVibeAsPreset(alsoInsert) {
        const pv = this.pendingGeneratedVibe;
        if (!pv) return;
        const name = String(this.pendingPresetName || "").trim() || pv.title || "AI 自定义预设";
        try {
          const d = await safeFetchJson("/api/vibecode/presets", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              name,
              title: pv.title || name,
              subtitle: pv.subtitle || "",
              html: pv.html || "",
              category: "自定义预设",
            }),
          });
          if (d.items) this.webcodeTemplates = d.items;
          this.showToast(`⭐ 已固化保存全局预设「${name}」`, "success");
          if (alsoInsert) {
            this.insertPendingVibeOnly();
          } else {
            this.pendingGeneratedVibe = null;
          }
        } catch (err) {
          alert(formatFriendlyError(err, "保存 VibeCode 预设失败"));
        }
      },

      async savePendingVibeToTitles() {
        const pv = this.pendingGeneratedVibe;
        if (!pv) return;
        const name = String(this.pendingPresetName || "").trim() || pv.title || "Vibe 标题预设";
        try {
          const d = await safeFetchJson("/api/title/presets", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              kind: "webcode",
              name,
              title: pv.title || name,
              subtitle: pv.subtitle || "",
              html: pv.html || "",
              style: {},
              duration: 4.0,
            }),
          });
          if (d && d.ok) {
            this.titlePresets = d.items || this.titlePresets;
            this.showToast(`🏷️ 已保存至标题预设库：${name}`, "success");
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "存为标题预设失败"), "error");
        }
      },

      async deleteVibecodePreset(presetId) {
        try {
          const d = await safeFetchJson("/api/vibecode/presets/" + encodeURIComponent(presetId), { method: "DELETE" });
          if (d.items) this.webcodeTemplates = d.items;
        } catch (err) {
          alert(formatFriendlyError(err, "删除预设失败"));
        }
      },

      insertCachedVibecode(vc) {
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const wc = {
          id: makeId("wc"),
          template_id: "custom",
          start: st,
          end: round3(st + 4.0),
          title: vc.title || "案例演示",
          subtitle: vc.subtitle || "",
          html: vc.html,
        };
        this.webcodeClips.push(wc);
        this.selectedWebcodeId = wc.id;
        this.selectedTitleId = "";
        this.selectedSubId = "";
        this.inspectorView = "clip:text";
        this.syncWebcodeOverlayFrame();
        this.scheduleAutoSave();
      },

      async fetchVibecodeCache() {
        try {
          const d = await safeFetchJson("/api/vibecode/cache");
          if (d.ok) this.vibecodeCacheItems = d.items || [];
        } catch (_e) {}
      },

      async deleteCachedVibecode(itemId) {
        try {
          const d = await safeFetchJson("/api/vibecode/cache/" + encodeURIComponent(itemId), { method: "DELETE" });
          if (d.ok) this.vibecodeCacheItems = d.items || [];
        } catch (err) {
          alert(formatFriendlyError(err, "删除缓存失败"));
        }
      },

      async saveCachedVibeToTitles(vc) {
        if (!vc) return;
        const name = String(vc.title || "").trim() || "Vibe 标题预设";
        try {
          const d = await safeFetchJson("/api/title/presets", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              kind: "webcode",
              name,
              title: vc.title || name,
              subtitle: vc.subtitle || "",
              html: vc.html || "",
              style: {},
              duration: 4.0,
            }),
          });
          if (d && d.ok) {
            this.titlePresets = d.items || this.titlePresets;
            this.showToast(`🏷️ 已保存至标题预设库：${name}`, "success");
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "存为标题预设失败"), "error");
        }
      },

      startVibePreview(key, iframeEl) {
        this.stopVibePreview(key, null);
        this.vibePreviewKey = key;
        const t0 = performance.now();
        const dur = 2.4;
        const step = () => {
          if (this.vibePreviewKey !== key) return;
          const elapsed = ((performance.now() - t0) / 1000) % dur;
          if (iframeEl && iframeEl.contentWindow) {
            try {
              iframeEl.contentWindow.postMessage({ type: "paoying-seek", localSec: elapsed, durationSec: dur }, "*");
            } catch (_e) {}
          }
          this._vibePreviewRaf = requestAnimationFrame(step);
        };
        this._vibePreviewRaf = requestAnimationFrame(step);
      },

      stopVibePreview(key, iframeEl) {
        if (this._vibePreviewRaf) {
          cancelAnimationFrame(this._vibePreviewRaf);
          this._vibePreviewRaf = null;
        }
        if (this.vibePreviewKey === key) this.vibePreviewKey = "";
        if (iframeEl && iframeEl.contentWindow) {
          try {
            iframeEl.contentWindow.postMessage({ type: "paoying-seek", localSec: 1.0, durationSec: 3.5 }, "*");
          } catch (_e) {}
        }
      },

      async rebuildWebcodeHtml(wc) {
        const r = await fetch("/api/webcode/generate", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ prompt: wc.title, title_text: wc.title, subtitle_text: wc.subtitle, duration_sec: wc.end - wc.start }),
        });
        const d = await r.json();
        if (d.ok && d.html) {
          wc.html = d.html;
          this.activeWebcodeClipId = "";
          this.syncWebcodeOverlayFrame();
        }
      },

      removeWebcodeClip(id) {
        this.pushUndoSnapshot();
        this.webcodeClips = this.webcodeClips.filter((w) => w.id !== id);
        if (this.selectedWebcodeId === id) this.selectedWebcodeId = "";
        this.syncWebcodeOverlayFrame();
        this.scheduleAutoSave();
      },

      activeBrollClip(overrideTime) {
        const t = overrideTime !== undefined ? overrideTime : (this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime);
        return this.brollClips.find((b) => !b.disabled && t >= Number(b.start) && t <= Number(b.end)) || null;
      },

      syncBrollOverlayFrame(overrideTime) {
        if (this.brollClips.length === 0) return;
        const t = overrideTime !== undefined ? overrideTime : (this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime);
        const active = this.activeBrollClip(t);
        const bv = this.$refs.brollVideo;
        if (!bv) return;
        if (!active) {
          if (!bv.paused) {
            try { bv.pause(); } catch (_e) {}
          }
          return;
        }
        const srcUrl = active.proxy_url || active.stream_url || (active.mac_path ? ("/api/media/stream?path=" + encodeURIComponent(active.mac_path)) : "");
        if (!srcUrl) return;
        if (bv.dataset.brollUrl !== srcUrl) {
          bv.dataset.brollUrl = srcUrl;
          bv.src = srcUrl;
          try { bv.load(); } catch (_e) {}
        }
        const srcOffset = Math.max(0, Number(active.source_in || 0) + (t - Number(active.start || 0)));
        const bDur = (Number.isFinite(bv.duration) && bv.duration > 0) ? bv.duration : 0;
        const targetT = bDur > 0 ? Math.min(Math.max(0, bDur - 0.02), srcOffset) : srcOffset;
        if (this.isPlaying) {
          if (bv.readyState >= 1 && !bv.seeking && Math.abs((bv.currentTime || 0) - targetT) > 0.25) {
            try { bv.currentTime = targetT; } catch (_e) {}
          }
          if (bv.paused && bv.readyState >= 2) {
            bv.play().catch(() => {});
          }
        } else {
          if (!bv.paused) {
            try { bv.pause(); } catch (_e) {}
          }
          if (bv.readyState >= 1 && !bv.seeking && Math.abs((bv.currentTime || 0) - targetT) > 0.04) {
            try { bv.currentTime = targetT; } catch (_e) {}
          }
        }
      },

      removeBrollClip(id) {
        this.pushUndoSnapshot();
        this.brollClips = this.brollClips.filter((b) => b.id !== id);
        if (this.selectedBrollId === id) this.selectedBrollId = "";
        this.syncBrollOverlayFrame();
        this.scheduleAutoSave();
      },

      setVideoCardIO(vid, side, sec) {
        if (!vid || !vid.id) return;
        const dur = Math.max(0.2, Number(vid.duration || 8.0));
        const clamped = round3(Math.max(0, Math.min(dur, Number(sec || 0))));
        const prev = this.videoCardRanges[vid.id] || { inSec: 0, outSec: dur };
        let nextIn = side === "in" ? clamped : Number(prev.inSec || 0);
        let nextOut = side === "out" ? clamped : Number(prev.outSec || dur);
        if (side === "in" && nextIn >= nextOut - 0.2) nextOut = round3(Math.min(dur, nextIn + Math.max(0.4, Math.min(4.0, dur - nextIn))));
        if (side === "out" && nextOut <= nextIn + 0.2) nextIn = round3(Math.max(0, nextOut - Math.max(0.4, Math.min(4.0, nextOut))));
        this.videoCardRanges = {
          ...this.videoCardRanges,
          [vid.id]: { inSec: round3(nextIn), outSec: round3(nextOut) },
        };
      },

      clearVideoCardIO(vid) {
        if (!vid || !vid.id || !this.videoCardRanges[vid.id]) return;
        const copy = { ...this.videoCardRanges };
        delete copy[vid.id];
        this.videoCardRanges = copy;
      },

      getVideoCardIO(vid) {
        if (!vid || !vid.id) return null;
        return this.videoCardRanges[vid.id] || null;
      },

      getVideoCardIOStyle(vid) {
        const r = this.getVideoCardIO(vid);
        if (!r) return {};
        const dur = Math.max(0.2, Number(vid.duration || 8.0));
        const leftPct = Math.max(0, Math.min(100, (r.inSec / dur) * 100));
        const rightPct = Math.max(leftPct + 1, Math.min(100, (r.outSec / dur) * 100));
        return { left: leftPct.toFixed(2) + "%", width: (rightPct - leftPct).toFixed(2) + "%" };
      },

      insertBrollIntoTimeline(vid) {
        this.pushUndoSnapshot();
        const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
        const io = this.getVideoCardIO(vid);
        const fullDur = Number(vid.duration || 4.0);
        const sourceIn = io ? round3(io.inSec) : 0;
        const sourceOut = io ? round3(io.outSec) : round3(Math.min(8.0, Math.max(1.5, fullDur)));
        const clipDur = Math.max(0.4, round3(sourceOut - sourceIn));
        const br = {
          id: makeId("br"),
          title: vid.title || vid.filename || "视频贴片",
          mac_path: vid.mac_path || "",
          proxy_url: vid.proxy_url || "",
          stream_url: vid.proxy_url || (vid.mac_path ? ("/api/media/stream?path=" + encodeURIComponent(vid.mac_path)) : ""),
          source_in: sourceIn,
          source_out: sourceOut,
          start: st,
          end: round3(st + clipDur),
          transform: { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 },
          transformKeyframes: {},
        };
        this.brollClips.push(br);
        this.selectedBrollId = br.id;
        this.selectedSubId = "";
        this.selectedTitleId = "";
        this.selectedWebcodeId = "";
        this.syncBrollOverlayFrame();
        this.scheduleAutoSave();
        this.showToast(`✅ 已插入贴片「${br.title.slice(0, 12)}」（${clipDur.toFixed(1)}s）`, "success");
      },

      // ----------------------------------------------------------------
      // Libraries, Kongying Extension & Audio Insertion
      // ----------------------------------------------------------------
      async refreshKongyingStatus() {
        try {
          const r = await fetch("/api/kongying/status");
          const d = await r.json();
          if (d.ok && d.kongying) this.kongyingStatus = d.kongying;
        } catch (_e) {}
      },

      async loadPresets() {
        try {
          const d = await safeFetchJson("/api/webcode/presets");
          if (d.ok) {
            this.subtitlePresets = d.subtitle_presets || [];
            this.webcodeTemplates = d.webcode_templates || [];
            this.vibecodeCacheItems = d.vibecode_cache || [];
          }
        } catch (_e) {}
      },

      closeLibraryToStudio() {
        this.circleEditActive = false;
        this.$nextTick(() => this.updateMonitorFrameMetrics());
      },

      toggleLeftLib() {
        if (this.leftLibOpen) {
          this.leftLibOpen = false;
          this.$nextTick(() => {
            const sc = this.$refs.timelineScroll;
            if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
            this.updateMonitorFrameMetrics();
            this.renderAllWaveforms();
            this.checkLibTabsOverflow();
          });
        } else {
          this.openLibrary(this.activeLib || "audio");
        }
      },

      openLibrary(libName) {
        const target = libName === "video" ? "sticker_lib" : libName;
        this.leftLibOpen = true;
        this.activeLib = target;
        if (target === "webcode_lib") {
          this.loadPresets();
          this.fetchVibecodeCache();
          this.fetchAgentModels(this.agentProviderOverride || this.agentStatus.provider || "auto");
        }
        if (target === "audio") {
          this.fetchAudioLibrary();
          this.fetchOnlineFavorites();
        }
        if (target === "sticker_lib") this.fetchStickerLibrary();
        if (target === "subtitle_lib") this.loadPresets();
        if (target === "title_lib") this.loadTitlePresets();
        this.$nextTick(() => {
          const sc = this.$refs.timelineScroll;
          if (sc) this.timelineViewportW = Math.max(200, sc.clientWidth - 156);
          this.updateMonitorFrameMetrics();
          this.checkLibTabsOverflow();
        });
      },

      activeLibraryTitle() {
        const map = {
          media: "📁 项目管理",
          audio: "🎵 音频库（本地 / 空影 / 在线 / AI）",
          sticker_lib: "🎨 贴图库（Noto 动态 / OpenMoji / AI）",
          subtitle_lib: "🔤 传统字幕样式与动画库",
          title_lib: "🏷️ 标题 / 花字预设库",
          webcode_lib: "VibeCode",
        };
        return map[this.activeLib] || "资料库";
      },

      async fetchStickerLibrary() {
        this.stickerLoading = true;
        try {
          const src = this.stickerLibTab === "favorites" ? "favorites" : (this.stickerSource || "noto");
          const qs = new URLSearchParams({
            q: this.stickerSearchQ || "",
            source: src,
            category: this.stickerCategory || "all",
            limit: "72",
          });
          const d = await safeFetchJson("/api/stickers/search?" + qs.toString());
          this.stickerItems = d.items || [];
          if (typeof d.has_giphy_key === "boolean") this.stickerHasGiphyKey = d.has_giphy_key;
        } catch (err) {
          this.showToast(formatFriendlyError(err, "加载贴图库失败"), "error");
        } finally {
          this.stickerLoading = false;
        }
      },

      async insertStickerIntoTimeline(stItem) {
        if (!stItem) return;
        this.stickerFetchingId = stItem.id;
        const ctrl = new AbortController();
        const timer = setTimeout(() => ctrl.abort(), 20000);
        try {
          const d = await safeFetchJson("/api/stickers/fetch", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            signal: ctrl.signal,
            body: JSON.stringify({
              id: stItem.id,
              asset_url: stItem.asset_url || stItem.url,
              title: stItem.title || "贴图",
              format: stItem.format || "png",
              source: stItem.source || "online",
              category: stItem.category || "objects",
            }),
          });
          if (!d || !d.url) throw new Error("贴图缓存返回无效地址");
          this.pushUndoSnapshot();
          const st = round3(this.rangeIn !== null ? this.rangeIn : this.currentTime);
          const ed = round3(this.rangeOut !== null && this.rangeOut > st + 0.3 ? this.rangeOut : st + 3.0);
          const clip = {
            id: makeId("stk"),
            sticker_id: d.id || stItem.id,
            title: stItem.title || d.title || "贴图",
            url: d.url,
            mac_path: d.mac_path || "",
            format: d.format || stItem.format || "png",
            animated: Boolean(d.animated),
            seq_frames: Array.isArray(d.seq_frames) ? d.seq_frames : [],
            seq_fps: Number(d.seq_fps || 24),
            seq_frame_count: Number(d.seq_frame_count || 0),
            motionPreset: "pop",
            start: st,
            end: ed,
            lane: 0,
            transform: { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 },
            transformKeyframes: {},
          };
          this.stickerClips.push(clip);
          this._resolveOverlayLaneOverlap(clip);
          this._selectSingleItem("sticker", clip);
          this.scheduleAutoSave();
          this.showToast(`✅ 已添加贴图「${clip.title}」到时间线`, "success");
        } catch (err) {
          if (err && err.name === "AbortError") {
            this.showToast("贴图下载超时（20s），请检查网络后重试", "error");
          } else {
            this.showToast(formatFriendlyError(err, "贴图插入失败"), "error");
          }
        } finally {
          clearTimeout(timer);
          this.stickerFetchingId = "";
        }
      },

      stickerCurrentFrameUrl(st) {
        if (!st) return "";
        if (this.isPlaying && st.animated && st.url && !String(st.url).toLowerCase().endsWith(".svg")) {
          return st.url;
        }
        const frames = st.seq_frames;
        if (Array.isArray(frames) && frames.length > 0) {
          const t = this.skimmingEnabled && this.skimmerVisible && !this.isPlaying ? this.skimmerSec : this.currentTime;
          const local = Math.max(0, Number(t) - Number(st.start || 0));
          const fps = Math.max(1, Number(st.seq_fps || 24));
          const idx = Math.floor(local * fps) % frames.length;
          return frames[idx] || frames[0] || st.url;
        }
        return st.url || "";
      },

      async _ensureProjectStickerSequences() {
        let updated = false;
        for (const st of (this.stickerClips || [])) {
          if (Array.isArray(st.seq_frames) && st.seq_frames.length > 0) continue;
          try {
            const d = await safeFetchJson("/api/stickers/prepare-sequence", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(st),
            });
            if (d && d.ok && Array.isArray(d.frame_urls) && d.frame_urls.length > 0) {
              st.sticker_id = d.sticker_id || st.sticker_id;
              st.seq_frames = d.frame_urls;
              st.seq_fps = Number(d.fps || 24);
              st.seq_frame_count = Number(d.frame_count || d.frame_urls.length);
              updated = true;
            }
          } catch (_e) {}
        }
        if (updated) {
          this.stickerClips = [...this.stickerClips];
        }
      },

      async toggleFavoriteSticker(stItem) {
        if (!stItem) return;
        const wasFav = Boolean(stItem.is_favorite);
        try {
          if (wasFav) {
            await safeFetchJson("/api/stickers/favorite?id=" + encodeURIComponent(stItem.id), { method: "DELETE" });
          } else {
            await safeFetchJson("/api/stickers/favorite", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(stItem),
            });
          }
          const nextFav = !wasFav;
          for (const x of this.stickerItems) { if (x.id === stItem.id) x.is_favorite = nextFav; }
          for (const x of this.stickerAiItems) { if (x.id === stItem.id) x.is_favorite = nextFav; }
          if (this.stickerLibTab === "favorites") await this.fetchStickerLibrary();
          this.showToast(nextFav ? "⭐ 已永久收藏至本地贴图库" : "已取消收藏", "success");
        } catch (err) {
          this.showToast(formatFriendlyError(err, "收藏操作失败"), "error");
        }
      },

      async generateAiSticker() {
        const prompt = String(this.stickerAiPrompt || "").trim();
        if (!prompt) {
          this.showToast("请先描述想要生成的贴图或表情内容", "error");
          return;
        }
        this.stickerAiLoading = true;
        this._stickerAiAbort = new AbortController();
        try {
          const d = await safeFetchJson("/api/stickers/ai/generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            signal: this._stickerAiAbort.signal,
            body: JSON.stringify({ prompt, style_preset: this.stickerAiStyle || "3d" }),
          });
          if (d && d.item) {
            this.stickerAiItems = [d.item, ...this.stickerAiItems];
            this.showToast("✨ 透明底贴图已生成（缓存 30 天）", "success");
          }
        } catch (err) {
          if (err && err.name === "AbortError") {
            this.showToast("已取消 AI 生成贴图", "info");
          } else {
            this.showToast(formatFriendlyError(err, "AI 生成贴图失败"), "error");
          }
        } finally {
          this.stickerAiLoading = false;
          this._stickerAiAbort = null;
        }
      },

      cancelAiSticker() {
        if (this._stickerAiAbort) {
          try { this._stickerAiAbort.abort(); } catch (_e) {}
          this._stickerAiAbort = null;
        }
        this.stickerAiLoading = false;
      },

      async fetchAudioLibrary() {
        try {
          const qs = new URLSearchParams({
            q: this.audioSearchQ || "",
            kind: this.audioLibKind || "",
          });
          const d = await safeFetchJson("/api/audio/assets?" + qs.toString());
          this.audioLibItems = d.items || [];
        } catch (err) {
          this.showToast(formatFriendlyError(err, "加载音频库失败"), "error");
        }
      },

      async deleteLocalAudioItem(item) {
        if (!item || !item.id) return;
        try {
          await safeFetchJson("/api/audio/item/" + encodeURIComponent(item.id), { method: "DELETE" });
          this.audioLibItems = this.audioLibItems.filter((x) => x.id !== item.id);
          if (this.previewAudioKey === ("lib_" + item.id)) {
            const p = this.$refs.previewAudioPlayer;
            if (p) p.pause();
            this.previewAudioKey = "";
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "删除音频条目失败"), "error");
        }
      },

      async fetchKongyingVideos() {
        try {
          const qs = new URLSearchParams({
            q: this.videoLibQ || "",
            category: this.videoLibCategory || "",
            tag: this.videoLibTag || "",
            limit: "80",
          });
          const d = await safeFetchJson("/api/kongying/videos?" + qs.toString());
          if (d.status) this.kongyingStatus = d.status;
          this.videoLibItems = d.items || [];
          if (Array.isArray(d.categories) && d.categories.length > 0) {
            this.videoLibCategories = d.categories;
          }
          if (Array.isArray(d.available_tags)) {
            this.videoLibTags = d.available_tags;
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "同步空影视频库失败"), "error");
        }
      },

      onVideoCardScrub(ev, vid) {
        if (!vid || !ev || !ev.currentTarget) return;
        const rect = ev.currentTarget.getBoundingClientRect();
        if (rect.width <= 4) return;
        const ratio = Math.max(0, Math.min(0.995, (ev.clientX - rect.left) / rect.width));
        const dur = Number(vid.duration || 0);
        const sec = dur > 0 ? ratio * dur : 0;
        this.scrubVidId = vid.id;
        this.scrubRatio = ratio;
        this.scrubTimeSec = sec;
        const urls = Array.isArray(vid.thumb_urls) && vid.thumb_urls.length > 0 ? vid.thumb_urls : (vid.thumb_url ? [vid.thumb_url] : []);
        if (urls.length > 0) {
          const idx = Math.min(urls.length - 1, Math.max(0, Math.floor(ratio * urls.length)));
          this.scrubThumbUrl = urls[idx] || "";
        } else {
          this.scrubThumbUrl = "";
        }
        const nowMs = performance.now();
        if (dur > 0 && nowMs - _live.lastScrubSeekAt > 55) {
          const vEl = ev.currentTarget.querySelector("video");
          if (vEl && vEl.dataset.ready === "1" && !vEl.seeking) {
            _live.lastScrubSeekAt = nowMs;
            try { vEl.currentTime = sec; } catch (_e) {}
          }
        }
      },

      onVideoCardLeave(vid) {
        if (!vid || this.scrubVidId === vid.id) {
          this.scrubVidId = null;
          this.scrubThumbUrl = "";
        }
      },

      onlineItemKey(it) {
        if (!it) return "";
        const prov = String(it.provider || it.online_provider || "openverse").trim();
        const oid = String(it.online_id || it.id || "").trim();
        return `${prov}:${oid}`;
      },

      isOnlineFavorited(it) {
        const k = this.onlineItemKey(it);
        return Boolean(k && this.onlineFavoriteKeys.includes(k));
      },

      isOnlineIngested(it) {
        return this.isOnlineFavorited(it);
      },

      isClipCacheOrigin(clip) {
        if (!clip || typeof clip !== "object") return false;
        if (clip.vault_ingested) return false;
        const orig = String(clip.source_origin || clip.origin || "").toLowerCase();
        if (orig === "online" || orig === "ai" || orig === "ai_generated" || orig === "cache") return true;
        const mp = String(clip.mac_path || "").toLowerCase();
        const su = String(clip.stream_url || "").toLowerCase();
        if (mp.includes("packaging_ai_audio") || mp.includes("online_audio_cache") || mp.includes("ai_draft")) return true;
        if (su.includes("/api/packaging/") || su.includes("/api/audio/ai/draft/") || su.includes("/api/audio/online/")) return true;
        return false;
      },

      async ingestOnlineAudioToVault(it) {
        const key = this.onlineItemKey(it);
        if (!key || this.onlineIngestBusyKey) return;
        this.onlineIngestBusyKey = key;
        try {
          const d = await safeFetchJson("/api/audio/ingest-to-vault", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...it, source_origin: "online" }),
          });
          if (d && d.ok) {
            if (!this.onlineFavoriteKeys.includes(key)) {
              this.onlineFavoriteKeys = [...this.onlineFavoriteKeys, key];
            }
            const cat = d.category ? `「${d.category}」` : "";
            const name = d.title_cn || it.title_cn || it.title || "音频";
            this.showToast(
              d.already_exists
                ? `ℹ️ 「${name}」已在智能音频库中`
                : `✅ 「${name}」已自动入库${cat}并归档至全局音频母库`,
              "success"
            );
            await this.fetchAudioLibrary();
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "自动入库失败"), "error");
        } finally {
          this.onlineIngestBusyKey = "";
        }
      },

      async ingestAiDraftToVault(draft) {
        if (!draft || draft.ingesting || draft.ingested) return;
        draft.ingesting = true;
        try {
          const d = await safeFetchJson("/api/audio/ingest-to-vault", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              draft_id: draft.draft_id,
              stream_url: draft.stream_url || "",
              mac_path: draft.mac_path || "",
              title_cn: draft.title_cn || draft.prompt || "AI 配乐",
              source_origin: "ai_generated",
              prompt: draft.prompt || "",
              audio_kind: "music",
            }),
          });
          if (d && d.ok) {
            draft.ingested = true;
            this.showToast(`✅ 「${d.title_cn || draft.title_cn}」已自动入库至智能音频库`, "success");
            await this.fetchAudioLibrary();
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "AI 配乐入库失败"), "error");
        } finally {
          draft.ingesting = false;
        }
      },

      async insertAiDraftAgain(draft) {
        if (!draft || !draft.draft_id) return;
        try {
          const staged = draft.staged_asset || (await safeFetchJson("/api/packaging/ai/draft/" + encodeURIComponent(draft.draft_id) + "/stage-cache", { method: "POST" }));
          draft.staged_asset = staged;
          this.insertVaultAudioAtPlayhead({ ...staged, source_origin: "ai_generated" });
        } catch (err) {
          this.showToast(formatFriendlyError(err, "贴入失败"), "error");
        }
      },

      async ingestAiCardAudioToVault(card) {
        if (!card || !card.item || card._ingesting || card._ingested) return;
        card._ingesting = true;
        try {
          const item = card.item;
          const d = await safeFetchJson("/api/audio/ingest-to-vault", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              ...item,
              source_origin: card.is_ai ? "ai_generated" : (item.source_origin || "online"),
            }),
          });
          if (d && d.ok) {
            card._ingested = true;
            item.vault_ingested = true;
            this.showToast(`✅ 「${d.title_cn || item.title_cn}」已自动入库至智能音频库`, "success");
            await this.fetchAudioLibrary();
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "入库失败"), "error");
        } finally {
          card._ingesting = false;
        }
      },

      async ingestSelectedClipToVault() {
        const clip = this.selectedClip();
        if (!clip || clip._ingesting || clip.vault_ingested) return;
        clip._ingesting = true;
        try {
          const d = await safeFetchJson("/api/audio/ingest-to-vault", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              title_cn: clip.title_cn || "音频片段",
              mac_path: clip.mac_path || "",
              stream_url: clip.stream_url || "",
              source_origin: clip.source_origin || "ai_generated",
              audio_kind: clip.track === "sfx" ? "sfx" : "music",
            }),
          });
          if (d && d.ok) {
            clip.vault_ingested = true;
            this.showToast(`✅ 「${d.title_cn || clip.title_cn}」已自动入库至智能音频库`, "success");
            this.scheduleAutoSave();
            await this.fetchAudioLibrary();
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "片段入库失败"), "error");
        } finally {
          clip._ingesting = false;
        }
      },

      async fetchOnlineFavorites() {
        try {
          const d = await safeFetchJson("/api/audio/online/favorites");
          if (d.ok && Array.isArray(d.keys)) {
            this.onlineFavoriteKeys = d.keys;
          }
        } catch (_e) {}
      },

      async toggleOnlineFavorite(it) {
        const key = this.onlineItemKey(it);
        if (!key || this.onlineFavBusyKey) return;
        this.onlineFavBusyKey = key;
        try {
          const favNow = this.isOnlineFavorited(it);
          if (favNow) {
            const prov = String(it.provider || it.online_provider || "openverse");
            const oid = String(it.online_id || it.id || "");
            const d = await safeFetchJson(
              `/api/audio/online/favorite?provider=${encodeURIComponent(prov)}&online_id=${encodeURIComponent(oid)}`,
              { method: "DELETE" }
            );
            if (d.ok) {
              this.onlineFavoriteKeys = this.onlineFavoriteKeys.filter((k) => k !== key);
              this.showToast("已取消收藏并从本地音频库移除", "info");
              await this.fetchAudioLibrary();
            }
          } else {
            const d = await safeFetchJson("/api/audio/online/favorite", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify(it),
            });
            if (d.ok) {
              if (!this.onlineFavoriteKeys.includes(key)) {
                this.onlineFavoriteKeys = [...this.onlineFavoriteKeys, key];
              }
              this.showToast("★ 已收藏并永久收录到本地音频库", "success");
              await this.fetchAudioLibrary();
            }
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "收藏操作失败"), "error");
        } finally {
          this.onlineFavBusyKey = "";
        }
      },

      async searchOnlineAudio() {
        if (!this.onlineSearchQ.trim()) return;
        this.onlineLoading = true;
        try {
          const [d] = await Promise.all([
            safeFetchJson("/api/audio/online/search?q=" + encodeURIComponent(this.onlineSearchQ)),
            this.fetchOnlineFavorites(),
          ]);
          this.onlineItems = d.items || [];
        } catch (err) {
          alert(formatFriendlyError(err, "在线开源检索失败"));
        } finally {
          this.onlineLoading = false;
        }
      },

      async downloadOnlineAndInsert(item) {
        const k = this.onlineItemKey(item);
        const setDlState = (patch) => {
          this.onlineDlState = { ...this.onlineDlState, [k]: { status: "idle", percent: 0, error: "", ...(this.onlineDlState[k] || {}), ...patch } };
        };
        setDlState({ status: "running", percent: 5, error: "" });
        try {
          const t = await safeFetchJson("/api/audio/online/download/start", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ...item, save_to_vault: false }),
          });
          if (!t.task_id) {
            setDlState({ status: "error", percent: 0, error: "下载任务创建失败" });
            return;
          }
          const startedAt = Date.now();
          let lastPct = 5;
          let lastBytes = 0;
          let lastProgressAt = startedAt;
          const poll = async () => {
            try {
              const sd = await safeFetchJson("/api/audio/online/download/status/" + encodeURIComponent(t.task_id));
              const asset = sd.item || sd.asset;
              if ((sd.status === "completed" || sd.status === "done") && asset) {
                setDlState({ status: "idle", percent: 100, error: "" });
                this.insertVaultAudioAtPlayhead({ ...asset, source_origin: "online" });
                this.showToast("✅ 已缓存并贴入时间线（仅临时缓存，点「入库」可永久归档至智能音频库）", "success");
                return;
              }
              if (sd.status === "failed" || sd.status === "error") {
                const msg = sd.error || "下载音频失败，请重试";
                setDlState({ status: "error", percent: 0, error: msg });
                this.showToast(msg, "error");
                return;
              }
              if (sd.status === "cancelled") {
                setDlState({ status: "idle", percent: 0, error: "" });
                return;
              }
              const rawPct = sd.percent !== undefined ? Number(sd.percent) : Math.round(Number(sd.progress || 0) * 100);
              const pct = Math.max(5, Math.min(99, Number.isFinite(rawPct) && rawPct > 0 ? Math.round(rawPct) : lastPct));
              const bytesNow = Number(sd.downloaded_bytes || 0);
              const now = Date.now();
              if (pct > lastPct || bytesNow > lastBytes) {
                lastPct = pct;
                lastBytes = bytesNow;
                lastProgressAt = now;
              }
              if (now - lastProgressAt > 30000 || now - startedAt > 90000) {
                fetch("/api/audio/online/download/cancel/" + encodeURIComponent(t.task_id), { method: "POST" }).catch(() => {});
                setDlState({ status: "error", percent: 0, error: "下载超时，请重试" });
                this.showToast("⏳ 音频下载超时，已自动终止，请点击重试", "error");
                return;
              }
              setDlState({ status: "running", percent: pct, error: "" });
              setTimeout(poll, 420);
            } catch (err) {
              const msg = formatFriendlyError(err, "下载状态查询失败，请重试");
              setDlState({ status: "error", percent: 0, error: msg });
              this.showToast(msg, "error");
            }
          };
          setTimeout(poll, 400);
        } catch (err) {
          const msg = formatFriendlyError(err, "下载音频失败，请重试");
          setDlState({ status: "error", percent: 0, error: msg });
          this.showToast(msg, "error");
        }
      },

      async runMiniAiGenerate() {
        if (!this.miniAiPrompt.trim()) return;
        this.miniAiLoading = true;
        try {
          const d = await safeFetchJson("/api/packaging/ai/quick-generate", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ prompt: this.miniAiPrompt }),
          });
          if (d.draft_id) {
            const staged = await safeFetchJson("/api/packaging/ai/draft/" + encodeURIComponent(d.draft_id) + "/stage-cache", { method: "POST" });
            const recentItem = {
              draft_id: d.draft_id,
              title_cn: staged.title_cn || d.title_cn || this.miniAiPrompt.slice(0, 14),
              prompt: this.miniAiPrompt,
              duration: Number(staged.duration || d.duration || 0),
              stream_url: d.stream_url || staged.stream_url || "",
              mac_path: staged.mac_path || "",
              staged_asset: staged,
              ingested: false,
              ingesting: false,
            };
            this.miniAiRecent = [recentItem, ...this.miniAiRecent.filter((x) => x.draft_id !== d.draft_id)].slice(0, 10);
            this.insertVaultAudioAtPlayhead({ ...staged, source_origin: "ai_generated" });
          } else {
            alert(d.detail || "AI 配乐生成失败，请检查设置中的 Gemini Key");
          }
        } catch (err) {
          alert(formatFriendlyError(err, "AI 配乐生成失败，请检查设置中的 API Key"));
        } finally {
          this.miniAiLoading = false;
        }
      },

      insertVaultAudioAtPlayhead(item, overrideStart, overrideDur) {
        const rawItem = (item && !item.stream_url && item.draft && typeof item.draft === "object") ? item.draft : item;
        if (!rawItem || typeof rawItem !== "object") {
          this.showToast("音频素材地址无效或尚未生成完成，无法贴入时间线", "error");
          return false;
        }
        const resolvedStream = String(rawItem.stream_url || (rawItem.id ? `/api/audio/stream/${rawItem.id}` : "")).trim();
        if (!resolvedStream || resolvedStream.endsWith("/undefined")) {
          this.showToast("音频素材地址无效或尚未生成完成，无法贴入时间线", "error");
          return false;
        }
        const track = (rawItem.audio_kind === "sfx" || rawItem.major_type === "sfx") ? "sfx" : "bgm";
        const st = round3(overrideStart !== undefined ? overrideStart : this.currentTime);
        const assetDur = Number(rawItem.duration || 0);
        let dur = round3(overrideDur !== undefined ? overrideDur : Math.min(30, Math.max(1.0, Number(assetDur || 5.0))));
        if (assetDur > 0.5) {
          dur = round3(Math.min(dur, assetDur));
        }
        const clip = {
          clip_id: makeId("ac"),
          track,
          lane: 0,
          audio_id: rawItem.id || 0,
          title_cn: rawItem.title_cn || rawItem.filename || "音频片段",
          start_sec: st,
          duration_sec: dur,
          trim_start_sec: 0,
          asset_duration: Number(assetDur || dur),
          gain_db: track === "sfx" ? -3 : -8,
          duck_db: -16,
          duck_enabled: false,
          fade_in: track === "bgm" ? 0.5 : 0,
          fade_out: track === "bgm" ? 0.8 : 0,
          keyframes: [
            { id: makeId("kf"), time_sec: 0, db: track === "sfx" ? -3 : -8 },
            { id: makeId("kf"), time_sec: dur, db: track === "sfx" ? -3 : -8 },
          ],
          stream_url: resolvedStream,
          mac_path: rawItem.mac_path || "",
          source_mode: rawItem.source_mode || "",
          waveform_peaks: Array.isArray(rawItem.waveform_peaks) ? rawItem.waveform_peaks : [],
        };
        this.pushUndoSnapshot();
        this.clips.push(clip);
        this._preloadClipAudioBuffer(clip);
        this._ensureClipHiresPeaks(clip);
        const shiftedLane = this._resolveAudioClipLaneOverlap(clip);
        this.selectedClipId = clip.clip_id;
        this.selectedClipIds = [clip.clip_id];
        this.renderAllWaveforms();
        this.scheduleAutoSave();
        if (shiftedLane) {
          this.showToast(`已自动分配至「${track === 'sfx' ? '音效轨' : '音乐轨'} ${clip.lane + 1}」避免重叠`, "info");
        }
        return true;
      },

      insertVaultAudioIntoRange(cand) {
        const st = this.rangeIn !== null ? this.rangeIn : this.currentTime;
        const dur = (this.rangeIn !== null && this.rangeOut !== null && this.rangeOut > this.rangeIn)
          ? Math.min(cand.duration || 30, this.rangeOut - this.rangeIn)
          : Math.min(cand.duration || 10, 15);
        this.insertVaultAudioAtPlayhead(cand, st, dur);
      },

      toggleAudioPreview(key, url) {
        const p = this.$refs.previewAudioPlayer;
        if (!p || !url) return;
        if (this.previewAudioKey === key && !p.paused) {
          p.pause();
          this.previewAudioKey = "";
          return;
        }
        p.src = url;
        p.play().catch(() => {});
        this.previewAudioKey = key;
      },

      // ----------------------------------------------------------------
      // Markers, Range AI & Agent-First AI Workbench Chat
      // ----------------------------------------------------------------
      _activeIoTargetSec() {
        if (this.skimmingEnabled && (_live.skimmerVisible || this.skimmerVisible)) {
          return round3(Math.max(0, Math.min(this.effectiveDuration(), Number(_live.skimmerSec ?? this.skimmerSec ?? 0))));
        }
        return round3(Math.max(0, Number(_live.playSec ?? this.currentTime ?? 0)));
      },

      setRangeInAtPlayhead() {
        const t = this._activeIoTargetSec();
        this.rangeIn = t;
        if (this.rangeOut !== null && this.rangeOut <= t) this.rangeOut = null;
        this._syncToolbarTimecodeDom();
      },

      setRangeOutAtPlayhead() {
        const t = this._activeIoTargetSec();
        this.rangeOut = t;
        if (this.rangeIn !== null && this.rangeIn >= t) this.rangeIn = null;
        this._syncToolbarTimecodeDom();
      },
      clearRange() { this.rangeIn = null; this.rangeOut = null; this._syncToolbarTimecodeDom(); },

      hasActiveRange() {
        return this.rangeIn !== null && this.rangeOut !== null && Number(this.rangeOut) > Number(this.rangeIn);
      },

      cancelRangeAiSuggest() {
        if (_rangeAiAbort) {
          try { _rangeAiAbort.abort(); } catch (_e) {}
          _rangeAiAbort = null;
        }
        this.rangeLoadingMode = "";
        this.rangeStatusError = false;
        this.rangeStatusText = "已停止当前生成";
      },

      addMarkerAtPlayhead() {
        const t = round3(this._activeIoTargetSec());
        this.markers.push({ id: makeId("mk"), time: t, label: String(this.markers.length + 1) });
        this.scheduleAutoSave();
      },
      selectMarker(mk) {
        this.rangeIn = Math.max(0, round3(mk.time - 2.0));
        this.rangeOut = round3(mk.time + 2.0);
      },

      async runRangeAiSuggest(mode) {
        if (!this.hasActiveRange() && this.markers.length === 0) {
          this.rangeStatusError = true;
          this.rangeStatusText = "请先在时间线按 I/O 划定选区或点击 M 标记点，再触发生成";
          this.showToast("请先按 I / O 在时间线划定选区后再开始", "info");
          return;
        }
        if (_rangeAiAbort) {
          try { _rangeAiAbort.abort(); } catch (_e) {}
        }
        _rangeAiAbort = new AbortController();
        this.rangeLoadingMode = mode;
        this.rangeStatusError = false;
        this.rangeStatusText = mode === "lyria_generate" ? "正在根据所选区间 AI 生成配乐..." : "正在检索所选区间匹配音效...";
        try {
          const st = this.hasActiveRange() ? Number(this.rangeIn) : Math.max(0, Number(this.markers[this.markers.length - 1].time) - 2);
          const ed = this.hasActiveRange() ? Number(this.rangeOut) : st + 4;
          const nearbyText = this.subtitles
            .filter((s) => s.end >= st - 2 && s.start <= ed + 2)
            .map((s) => s.text)
            .join(" ");
          const res = await fetch("/api/packaging/ai/range-suggest", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            signal: _rangeAiAbort.signal,
            body: JSON.stringify({
              mode,
              range_in: st,
              range_out: ed,
              range_start: st,
              range_end: ed,
              target_track: "auto",
              range_transcript: nearbyText || this.scriptText.slice(0, 600),
              transcript_context: nearbyText || this.scriptText.slice(0, 600),
              global_script: this.scriptText,
              full_script: this.scriptText,
              frames_b64: [],
            }),
          });
          if (!res.ok) {
            let detail = `HTTP ${res.status}`;
            try {
              const errData = await res.json();
              detail = errData.detail || errData.error || detail;
            } catch (_e) {}
            throw new Error(detail);
          }
          const d = await res.json();
          if (d.draft && d.draft.draft_id) {
            const stRes = await fetch("/api/packaging/ai/draft/" + encodeURIComponent(d.draft.draft_id) + "/stage-cache", {
              method: "POST",
              signal: _rangeAiAbort.signal,
            });
            const staged = await stRes.json();
            this.rangeCandidates = [staged];
            this.rangeStatusText = d.reply || "已生成 AI 配乐候选，可点击试听或贴入区间";
          } else {
            this.rangeCandidates = d.candidates || [];
            this.rangeStatusText = d.reply || (this.rangeCandidates.length ? `已匹配 ${this.rangeCandidates.length} 条候选` : "请先导入本地音频或配置 AI Key");
          }
        } catch (err) {
          if (err && err.name === "AbortError") {
            this.rangeStatusError = false;
            this.rangeStatusText = "已停止当前生成";
          } else {
            this.rangeStatusError = true;
            this.rangeStatusText = "局部匹配失败：" + formatFriendlyError(err, "请检查设置中的 AI 接口或先挂载视频与音频素材");
          }
        } finally {
          _rangeAiAbort = null;
          this.rangeLoadingMode = "";
        }
      },

      _defaultAiWelcomeMsg() {
        return {
          id: "welcome",
          role: "assistant",
          text: "你好，我是「泡影」全能 AI 包装导演。你可以自然对话：\n• 询问「总结整片信息 / 定位金句节点 / 有多少条字幕与配乐」\n• 指示「去音频库找适合的背景音乐」「AI 现做一段配乐」\n• 指示「生成科技感字幕条预览」并一键插入或存预设\n• 操控时间线「上字幕」「把 A 替换成 B」「给选中配乐降到 -12dB」「跳到 01:20 打标记」「开启人声闪避」",
        };
      },

      activeAiChatTitle() {
        const hit = (this.aiChatSessions || []).find((s) => s.id === this.activeAiChatId);
        return (hit && hit.title) ? hit.title : "新对话";
      },

      startAiInputResize(ev) {
        if (ev.button !== 0) return;
        this._dragState = {
          type: "ai-input-resize",
          startY: ev.clientY,
          origH: Number(this.aiChatInputHeight || 68),
        };
      },

      async fetchAiChatSessions() {
        try {
          const d = await safeFetchJson("/api/ai/chats");
          if (d && d.ok && Array.isArray(d.items)) {
            this.aiChatSessions = d.items;
            if (!this.activeAiChatId && d.items.length > 0 && (!this.aiChatMessages || this.aiChatMessages.length <= 1)) {
              this.switchAiChatSession(d.items[0].id);
            }
          }
        } catch (_e) {}
      },

      startNewAiChatSession(_silent) {
        this.activeAiChatId = makeId("chat");
        this.aiChatMessages = [this._defaultAiWelcomeMsg()];
        this.aiChatListOpen = false;
      },

      switchAiChatSession(chatId) {
        const hit = (this.aiChatSessions || []).find((s) => s.id === chatId);
        if (!hit) return;
        this.activeAiChatId = hit.id;
        this.aiChatMessages = (Array.isArray(hit.messages) && hit.messages.length > 0)
          ? JSON.parse(JSON.stringify(hit.messages))
          : [this._defaultAiWelcomeMsg()];
        this.aiChatListOpen = false;
        this.$nextTick(() => {
          const el = this.$refs.aiChatFeed;
          if (el) el.scrollTop = el.scrollHeight;
        });
      },

      async _saveActiveAiChatSession() {
        try {
          const cid = this.activeAiChatId || makeId("chat");
          this.activeAiChatId = cid;
          const d = await safeFetchJson("/api/ai/chats/save", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              id: cid,
              messages: this.aiChatMessages,
            }),
          });
          if (d && d.ok && Array.isArray(d.items)) {
            this.aiChatSessions = d.items;
          }
        } catch (_e) {}
      },

      async deleteAiChatSession(chatId) {
        if (!chatId) return;
        try {
          const d = await safeFetchJson("/api/ai/chats/" + encodeURIComponent(chatId), { method: "DELETE" });
          if (d && d.ok && Array.isArray(d.items)) {
            this.aiChatSessions = d.items;
          } else {
            this.aiChatSessions = (this.aiChatSessions || []).filter((s) => s.id !== chatId);
          }
          if (this.activeAiChatId === chatId) {
            if (this.aiChatSessions.length > 0) {
              this.switchAiChatSession(this.aiChatSessions[0].id);
            } else {
              this.activeAiChatId = "";
              this.aiChatMessages = [this._defaultAiWelcomeMsg()];
            }
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "删除历史对话失败"), "error");
        }
      },

      _buildAiWorkbenchContext() {
        const subs = (this.subtitles || []).slice(0, 120).map((s) => ({
          id: s.id,
          start: round3(s.start || 0),
          end: round3(s.end || 0),
          text: String(s.text || "").slice(0, 90),
          lane: Number(s.lane || 0),
        }));
        const clips = (this.clips || []).slice(0, 40).map((c) => ({
          clip_id: c.clip_id,
          track: c.track,
          lane: Number(c.lane || 0),
          title_cn: c.title_cn,
          start_sec: round3(c.start_sec || 0),
          end_sec: round3(Number(c.start_sec || 0) + Number(c.duration_sec || 0)),
          gain_db: Number(c.gain_db ?? 0),
          duck_enabled: Boolean(c.duck_enabled),
          muted: Boolean(c.muted),
        }));
        const visuals = [
          ...(this.titleClips || []).map((t) => ({ id: t.id, kind: "title", title: t.text, start: t.start, end: t.end })),
          ...(this.webcodeClips || []).map((w) => ({ id: w.id, kind: "webcode", title: w.title, start: w.start, end: w.end })),
          ...(this.stickerClips || []).map((s) => ({ id: s.id, kind: "sticker", title: s.title, start: s.start, end: s.end })),
        ].slice(0, 40);
        return {
          project_name: this.projectName || "未命名包装工程",
          video_path: this.videoPath,
          video_filename: this.videoFilename || "",
          resolution: `${this.videoWidth || 1920}x${this.videoHeight || 1080}`,
          fps: this.fps,
          duration: round3(this.effectiveDuration()),
          current_time: round3(this.currentTime || 0),
          range_in: this.rangeIn,
          range_out: this.rangeOut,
          subtitle_count: (this.subtitles || []).length,
          clip_count: (this.clips || []).length,
          global_auto_duck: Boolean(this.globalAutoDuckEnabled),
          selection: {
            clip_id: this.selectedClipId || "",
            sub_id: this.selectedSubId || "",
            title_id: this.selectedTitleId || "",
            webcode_id: this.selectedWebcodeId || "",
            sticker_id: this.selectedStickerId || "",
          },
          mixer: {
            ref_db: Number(this.refAudioDb || 0),
            bgm_db: Number(this.masterBgmDb || 0),
            sfx_db: Number(this.masterSfxDb || 0),
          },
          subtitle_style: {
            fontSize: this.subtitleStyle?.fontSize,
            letterSpacing: this.subtitleStyle?.letterSpacing,
            color: this.subtitleStyle?.color,
            strokeEnabled: this.subtitleStyle?.strokeEnabled,
            shadowEnabled: this.subtitleStyle?.shadowEnabled,
          },
          markers: (this.markers || []).slice(0, 30),
          clips_summary: clips,
          visuals_summary: visuals,
          subtitles_summary: subs,
        };
      },

      insertAiCardAudio(card) {
        if (!card || !card.item) return;
        const rawItem = (!card.item.stream_url && card.item.draft && typeof card.item.draft === "object") ? card.item.draft : card.item;
        const hasR = this.hasActiveRange();
        const st = card.start_sec !== undefined ? Number(card.start_sec) : (hasR ? Number(this.rangeIn) : Number(this.currentTime || 0));
        let dur = hasR
          ? Math.max(0.5, Number(this.rangeOut) - Number(this.rangeIn))
          : Number(card.duration_sec || rawItem.duration || 12.0);
        if (Number(rawItem.duration || 0) > 0.5) {
          dur = Math.min(dur, Number(rawItem.duration));
        }
        const ok = this.insertVaultAudioAtPlayhead(rawItem, st, dur);
        if (ok !== false) {
          this.showToast(`✅ 已贴入「${rawItem.title_cn || "音频"}」`, "success");
        }
      },

      insertAiCardWebcode(card) {
        if (!card || !card.overlay) return;
        this.pushUndoSnapshot();
        const st = round3(card.start_sec !== undefined ? card.start_sec : (this.rangeIn !== null ? this.rangeIn : this.currentTime));
        const ed = round3(card.end_sec !== undefined && Number(card.end_sec) > st ? card.end_sec : (this.rangeOut !== null && this.rangeOut > st ? this.rangeOut : st + 4.0));
        const wc = {
          id: card.overlay.id || makeId("wc"),
          lane: 0,
          template_id: "ai",
          start: st,
          end: ed,
          title: card.overlay.title || "动态字幕条",
          subtitle: card.overlay.subtitle || "",
          html: card.overlay.html,
          transform: { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 },
          transformKeyframes: {},
        };
        this.webcodeClips.push(wc);
        this._resolveOverlayLaneOverlap(wc);
        this.selectedWebcodeId = wc.id;
        this.selectedTitleId = "";
        this.selectedSubId = "";
        this.syncWebcodeOverlayFrame();
        this.scheduleAutoSave();
        this.showToast(`✅ 已插入动态字幕条「${wc.title}」`, "success");
      },

      async saveAiCardWebcodePreset(card) {
        if (!card || !card.overlay) return;
        try {
          const d = await safeFetchJson("/api/vibecode/presets", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              name: card.overlay.title || "AI 动态字幕条",
              title: card.overlay.title || "重点字幕",
              subtitle: card.overlay.subtitle || "",
              html: card.overlay.html,
            }),
          });
          if (d && d.ok && Array.isArray(d.items)) {
            this.webcodeTemplates = d.items;
          }
          this.showToast(`💾 已将「${card.overlay.title || "字幕条"}」保存为 VibeCode 预设`, "success");
        } catch (err) {
          this.showToast(formatFriendlyError(err, "保存预设失败"), "error");
        }
      },

      _getActiveSelectedText() {
        try {
          if (window.getSelection) {
            return String(window.getSelection().toString() || "");
          }
        } catch (_e) {}
        return "";
      },

      async copyTextToClipboard(text) {
        const clean = String(text || "");
        if (!clean) return false;
        let copied = false;
        if (window.webkit && window.webkit.messageHandlers && window.webkit.messageHandlers.paoying) {
          try {
            const res = await callNativeBridge("copyText", { text: clean });
            if (res && res.ok) copied = true;
          } catch (_e) {}
        }
        if (!copied && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
          try {
            await navigator.clipboard.writeText(clean);
            copied = true;
          } catch (_e) {}
        }
        if (!copied) {
          try {
            const ta = document.createElement("textarea");
            ta.value = clean;
            ta.setAttribute("readonly", "readonly");
            ta.style.position = "fixed";
            ta.style.opacity = "0";
            ta.style.left = "-9999px";
            document.body.appendChild(ta);
            ta.select();
            copied = document.execCommand("copy");
            document.body.removeChild(ta);
          } catch (_e) {}
        }
        return copied;
      },

      async copyAiChatMessage(msg) {
        const txt = String((msg && msg.text) || "");
        if (!txt) return;
        const ok = await this.copyTextToClipboard(txt);
        if (ok && msg) {
          msg._copied = true;
          setTimeout(() => { msg._copied = false; }, 1500);
        }
      },

      onAiChatKeyDown(ev) {
        if (!ev || ev.isComposing || ev.keyCode === 229) return;
        if (ev.key === "Enter" && !ev.shiftKey && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
          ev.preventDefault();
          ev.stopPropagation();
          if (!this.aiChatLoading) this.sendAiWorkbenchChat();
        }
      },

      async sendAiWorkbenchChat() {
        const msg = (this.aiChatInput || "").trim();
        if (!msg) return;
        this.aiChatMessages.push({ id: makeId("m"), role: "user", text: msg });
        this.aiChatInput = "";
        this.aiChatLoading = true;
        this.$nextTick(() => {
          const el = this.$refs.aiChatFeed;
          if (el) el.scrollTop = el.scrollHeight;
        });

        try {
          const hist = (this.aiChatMessages || [])
            .filter((m) => m.id !== "welcome" && m.text)
            .slice(-10)
            .map((m) => ({ role: m.role, text: m.text }));
          const d = await safeFetchJson("/api/ai/workbench-chat", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              message: msg,
              attached_script: this.scriptText,
              history: hist,
              context: this._buildAiWorkbenchContext(),
            }),
          });
          const actions = Array.isArray(d.actions) ? d.actions : [];
          const mutatingTools = new Set([
            "audio.set_auto_duck",
            "subtitle.update_style",
            "subtitle.batch_replace",
            "webcode.insert_clip",
            "timeline.add_markers",
            "timeline.add_title",
            "timeline.insert_audio",
            "timeline.update_audio_clips",
            "timeline.delete_clips",
            "timeline.trim_or_move_clip",
            "timeline.set_mixer",
          ]);
          if (actions.some((a) => mutatingTools.has(a && a.tool))) {
            this.pushUndoSnapshot();
          }
          const executed = [];
          for (const act of actions) {
            const label = await this._executeToolBusAction(act);
            if (label) executed.push(label);
          }
          this.aiChatMessages.push({
            id: makeId("m"),
            role: "assistant",
            text: d.reply || "已执行。",
            cards: Array.isArray(d.cards) ? d.cards : [],
            jump_points: Array.isArray(d.jump_points) ? d.jump_points : [],
            executed,
          });
          await this._saveActiveAiChatSession();
        } catch (err) {
          this.aiChatMessages.push({
            id: makeId("m"),
            role: "assistant",
            text: "处理指令失败：" + formatFriendlyError(err, "请稍后重试"),
          });
          await this._saveActiveAiChatSession();
        } finally {
          this.aiChatLoading = false;
          this.$nextTick(() => {
            const el = this.$refs.aiChatFeed;
            if (el) el.scrollTop = el.scrollHeight;
          });
        }
      },

      async _executeToolBusAction(act) {
        if (!act || !act.tool) return "";
        const t = act.tool;
        const a = act.args || {};
        if (t === "ui.switch_tab" && a.tab) {
          this.inspectorView = String(a.tab).includes(":") ? a.tab : ("primary:" + a.tab);
          return "切换检查器";
        }
        if (t === "ui.open_library" && a.lib) {
          this.openLibrary(String(a.lib));
          return "切换素材库";
        }
        if (t === "subtitle.poll_job" && a.job_id) {
          if (a.script_text) this.scriptText = a.script_text;
          this.subJobRunning = true;
          this._pollSubtitleJob(a.job_id);
          return "启动智能上字幕";
        }
        if (t === "subtitle.batch_replace" && a.find !== undefined) {
          const findStr = String(a.find || "");
          const repStr = String(a.replace || "");
          if (!findStr) return "";
          let hit = 0;
          for (const s of (this.subtitles || [])) {
            if (String(s.text || "").includes(findStr)) {
              s.text = String(s.text).split(findStr).join(repStr);
              s.has_internal_space = s.text.includes(" ");
              hit += 1;
            }
          }
          this.scheduleAutoSave();
          return `替换 ${hit} 条字幕`;
        }
        if (t === "subtitle.translate") {
          if (a.lang) this.subtitleTranslateLang = String(a.lang);
          await this.translateSubtitlesToLane();
          return "翻译字幕";
        }
        if (t === "audio.set_auto_duck") {
          this.globalAutoDuckEnabled = !Boolean(a.enabled);
          this.toggleGlobalAutoDuck();
          return Boolean(a.enabled) ? "开启人声闪避" : "关闭人声闪避";
        }
        if (t === "subtitle.update_style") {
          this.subtitleStyle = { ...this.subtitleStyle, ...a };
          this.scheduleAutoSave();
          return "更新字幕样式";
        }
        if (t === "webcode.insert_clip" && a.overlay) {
          const st = round3(a.start_sec !== undefined ? a.start_sec : this.currentTime);
          const ed = round3(a.end_sec !== undefined && Number(a.end_sec) > st ? a.end_sec : st + 4.0);
          const wc = {
            id: a.overlay.id || makeId("wc"),
            lane: 0,
            template_id: "ai",
            start: st,
            end: ed,
            title: a.overlay.title || "动态标题",
            subtitle: a.overlay.subtitle || "",
            html: a.overlay.html,
            transform: { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 },
            transformKeyframes: {},
          };
          this.webcodeClips.push(wc);
          this._resolveOverlayLaneOverlap(wc);
          this.selectedWebcodeId = wc.id;
          this.syncWebcodeOverlayFrame();
          this.scheduleAutoSave();
          return `插入包装条「${wc.title}」`;
        }
        if (t === "timeline.seek" && a.time_sec !== undefined) {
          this.seekTo(Number(a.time_sec || 0));
          return `定位到 ${this.formatTime(Number(a.time_sec || 0), true)}`;
        }
        if (t === "timeline.set_range") {
          if (a.clear) {
            this.clearRange();
            return "清除选区";
          }
          const st = Math.max(0, Number(a.start_sec ?? this.currentTime));
          const ed = Math.max(st + 0.5, Number(a.end_sec ?? st + 4.0));
          this.rangeIn = round3(st);
          this.rangeOut = round3(ed);
          this._syncToolbarTimecodeDom();
          return `划定选区 ${this.formatTime(st, true)}-${this.formatTime(ed, true)}`;
        }
        if (t === "timeline.add_markers" && Array.isArray(a.markers)) {
          let added = 0;
          for (const mk of a.markers) {
            if (!mk || mk.time_sec === undefined) continue;
            this.markers.push({
              id: makeId("mk"),
              time_sec: round3(Math.max(0, Number(mk.time_sec || 0))),
              label: String(mk.label || "AI 标记"),
            });
            added += 1;
          }
          this.scheduleAutoSave();
          return added ? `添加 ${added} 个标记点` : "";
        }
        if (t === "timeline.add_title") {
          const txt = String(a.text || a.title || "重点标题").trim();
          const st = round3(a.start_sec !== undefined ? a.start_sec : (this.rangeIn !== null ? this.rangeIn : this.currentTime));
          const ed = round3(a.end_sec !== undefined && Number(a.end_sec) > st ? a.end_sec : st + 3.5);
          const tc = {
            id: makeId("ttl"),
            lane: 0,
            start: st,
            end: ed,
            text: txt,
            style: JSON.parse(JSON.stringify(this.subtitleStyle)),
            transform: { x: 0, y: 0, scale: 100, rotation: 0, opacity: 100 },
            transformKeyframes: {},
          };
          this.titleClips.push(tc);
          this._resolveOverlayLaneOverlap(tc);
          this.selectedTitleId = tc.id;
          this.scheduleAutoSave();
          return `添加标题「${txt.slice(0, 10)}」`;
        }
        if (t === "timeline.insert_audio" && a.item) {
          const st = a.start_sec !== undefined ? Number(a.start_sec) : Number(this.currentTime || 0);
          const dur = a.duration_sec !== undefined ? Number(a.duration_sec) : undefined;
          this.insertVaultAudioAtPlayhead(a.item, st, dur);
          const inserted = this.selectedClip();
          if (inserted) {
            if (a.gain_db !== undefined) inserted.gain_db = Number(a.gain_db);
            if (a.fade_in_sec !== undefined) inserted.fade_in = Math.max(0, Number(a.fade_in_sec));
            if (a.fade_out_sec !== undefined) inserted.fade_out = Math.max(0, Number(a.fade_out_sec));
            if (a.duck_enabled === true && !inserted.duck_enabled) this._applySpeechDuckToClip(inserted);
            this._recomputeClipKeyframes(inserted);
            this.syncClipAudioPlayback(false);
          }
          return `贴入音频「${a.item.title_cn || "音频"}」`;
        }
        if (t === "timeline.update_audio_clips") {
          const tgt = String(a.target || "selected");
          const list = this.clips.filter((c) => {
            if (a.clip_id && c.clip_id === a.clip_id) return true;
            if (tgt === "all") return true;
            if (tgt === "bgm" || tgt === "sfx") return c.track === tgt;
            return c.clip_id === this.selectedClipId || this.selectedClipIds.includes(c.clip_id);
          });
          for (const c of list) {
            if (a.gain_db !== undefined) c.gain_db = Math.max(-36, Math.min(12, Number(a.gain_db)));
            if (a.fade_in_sec !== undefined) c.fade_in = Math.max(0, Number(a.fade_in_sec));
            if (a.fade_out_sec !== undefined) c.fade_out = Math.max(0, Number(a.fade_out_sec));
            if (a.muted !== undefined) c.muted = Boolean(a.muted);
            if (a.duck_enabled === true && !c.duck_enabled) this._applySpeechDuckToClip(c);
            else if (a.duck_enabled === false) c.duck_enabled = false;
            this._recomputeClipKeyframes(c);
          }
          this.syncClipAudioPlayback(false);
          this.scheduleAutoSave();
          return list.length ? `调整 ${list.length} 个音频片段` : "";
        }
        if (t === "timeline.delete_clips") {
          let cnt = 0;
          if (Array.isArray(a.clip_ids) && a.clip_ids.length) {
            const drop = new Set(a.clip_ids);
            cnt += this.clips.filter((c) => drop.has(c.clip_id)).length;
            this.clips = this.clips.filter((c) => !drop.has(c.clip_id));
          }
          if (Array.isArray(a.subtitle_ids) && a.subtitle_ids.length) {
            const drop = new Set(a.subtitle_ids);
            cnt += this.subtitles.filter((s) => drop.has(s.id)).length;
            this.subtitles = this.subtitles.filter((s) => !drop.has(s.id));
          }
          if (Array.isArray(a.title_ids) && a.title_ids.length) {
            const drop = new Set(a.title_ids);
            cnt += this.titleClips.filter((x) => drop.has(x.id)).length;
            this.titleClips = this.titleClips.filter((x) => !drop.has(x.id));
          }
          if (cnt === 0 && a.use_selected !== false) {
            this.deleteSelectedItems();
            return "删除选中片段";
          }
          this.syncClipAudioPlayback(false);
          this.scheduleAutoSave();
          return cnt ? `删除 ${cnt} 个片段` : "";
        }
        if (t === "timeline.trim_or_move_clip") {
          const ac = a.clip_id ? this.clips.find((c) => c.clip_id === a.clip_id) : this.selectedClip();
          if (ac) {
            if (a.start_sec !== undefined) ac.start_sec = round3(Math.max(0, Number(a.start_sec)));
            if (a.duration_sec !== undefined) ac.duration_sec = round3(Math.max(0.2, Number(a.duration_sec)));
            this.syncClipAudioPlayback(false);
            this.renderAllWaveforms();
            this.scheduleAutoSave();
            return "调整片段时码";
          }
          const vc = this.selectedVisualClip();
          if (vc) {
            if (a.start_sec !== undefined) vc.start = round3(Math.max(0, Number(a.start_sec)));
            if (a.end_sec !== undefined) vc.end = round3(Math.max(vc.start + 0.2, Number(a.end_sec)));
            else if (a.duration_sec !== undefined) vc.end = round3(vc.start + Math.max(0.2, Number(a.duration_sec)));
            this.syncWebcodeOverlayFrame();
            this.scheduleAutoSave();
            return "调整视觉片段时码";
          }
          return "";
        }
        if (t === "timeline.set_mixer") {
          if (a.ref_db !== undefined) this.refAudioDb = Math.max(-36, Math.min(12, Number(a.ref_db)));
          if (a.bgm_db !== undefined) this.masterBgmDb = Math.max(-36, Math.min(12, Number(a.bgm_db)));
          if (a.sfx_db !== undefined) this.masterSfxDb = Math.max(-36, Math.min(12, Number(a.sfx_db)));
          this.syncMixerGains();
          this.syncClipAudioPlayback(false);
          this.scheduleAutoSave();
          return "调整混音推子";
        }
        if (t === "audio.range_suggest") {
          await this.runRangeAiSuggest(a.mode || "vault_search");
          return "区间智能配音";
        }
        if (t === "export.fcpxml") {
          await this.exportToFcp(false);
          return "触发 FCP 回批";
        }
        if (t === "export.render") {
          this.openRenderModal();
          return "打开导出成片";
        }
        if (t === "export.srt") {
          this.openSrtExportModal();
          return "打开导出 SRT";
        }
        return "";
      },

      // ----------------------------------------------------------------
      // Export: Audio-Only FCPXML Round-Trip & Direct 1080p/4K Final Render
      // ----------------------------------------------------------------
      async exportToFcp(downloadOnly) {
        this.exporting = true;
        try {
          const d = await safeFetchJson("/api/packaging/export-fcpxml", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              project_name: this.projectName,
              fps: this.fps,
              duration: this.effectiveDuration(),
              video_path: this.videoPath,
              original_fcpxml: "",
              clips: this.clips.filter((c) => !c.disabled),
              subtitles: this.subtitles.filter((s) => !s.disabled),
              subtitle_style: this.subtitleStyle,
              track_names: this.trackNames,
              sticker_clips: this.stickerClips.filter((s) => !s.disabled),
              title_clips: this.titleClips.filter((t) => !t.disabled),
              webcode_clips: this.webcodeClips.filter((w) => !w.disabled),
              include_subtitles: this.subtitles.some((s) => !s.disabled),
              master_bgm_db: this.masterBgmDb,
              master_sfx_db: this.masterSfxDb,
              bgm_muted: this.bgmMuted,
              sfx_muted: this.sfxMuted,
            }),
          });
          if (d.archive_dir) {
            const parts = [];
            if (d.archived_count > 0) parts.push(`${d.archived_count} 个音频`);
            const srtLaneCnt = Number(d.subtitle_lane_count || (d.srt_archive_path ? 1 : 0));
            if (srtLaneCnt > 0) parts.push(`${srtLaneCnt} 轨 SRT 字幕`);
            if (d.overlay_count > 0) parts.push(`${d.overlay_count} 组透明包装序列`);
            if (d.fcpxml_archive_path) parts.push("FCPXML");
            this.showToast(`✅ 已归档${parts.length ? ("（" + parts.join(" · ") + "）") : ""}：${d.archive_dir}`, "success");
          }
          if (downloadOnly || !d.file_path) {
            this._downloadTextFile(d.filename, d.fcpxml);
          } else {
            await safeFetchJson("/api/system/import-fcp", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ file_path: d.file_path }),
            });
          }
        } catch (err) {
          alert(formatFriendlyError(err, "回批 Final Cut 失败"));
        } finally {
          this.exporting = false;
        }
      },

      openRenderModal() {
        this.renderJob = null;
        this.$refs.renderDialog.showModal();
      },

      async pickRenderOutputPath() {
        if (!this.isNativeApp) {
          this.showToast("浏览器预览模式将导出至服务端默认缓存目录", "info");
          return;
        }
        const safeProj = String(this.projectName || this.videoFilename || "泡影成片")
          .replace(/\.[^.]+$/, "")
          .replace(/[\\/:*?"<>|]/g, "_")
          .trim() || "泡影成片";
        const nat = await callNativeBridge("saveFile", {
          defaultName: `${safeProj}_泡影成片.mp4`,
          ext: "mp4",
          message: "选择成片 MP4 导出路径",
        });
        if (nat && nat.ok && nat.path) {
          this.renderOutputPath = nat.path;
        }
      },

      async startDirectRender() {
        if (!this.videoPath) return;
        const r = await fetch("/api/render/start", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            video_path: this.videoPath,
            output_path: this.renderOutputPath || "",
            duration: this.duration,
            fps: this.fps,
            codec: this.renderCodec,
            include_subtitles: this.renderIncludeSubtitles,
            subtitles: this.subtitles.filter((s) => !s.disabled),
            subtitle_style: this.subtitleStyle,
            clips: this.clips.filter((c) => !c.disabled),
            sticker_clips: this.stickerClips.filter((s) => !s.disabled),
            title_clips: this.titleClips.filter((t) => !t.disabled),
            webcode_clips: this.webcodeClips.filter((w) => !w.disabled),
            ref_audio_db: this.refAudioDb,
            ref_audio_muted: this.refAudioMuted,
            ref_keyframes: this.refKeyframes,
            master_bgm_db: this.masterBgmDb,
            master_sfx_db: this.masterSfxDb,
            bgm_muted: this.bgmMuted,
            sfx_muted: this.sfxMuted,
            muted_tracks: this.mutedTracks,
            solo_tracks: this.soloTracks,
          }),
        });
        const d = await r.json();
        if (!r.ok || !d.ok) {
          alert(d.detail || "启动导出失败");
          return;
        }
        this.renderJob = d;
        this._pollRenderJob(d.job_id);
      },

      _pollRenderJob(jobId) {
        if (this._renderPollTimer) clearTimeout(this._renderPollTimer);
        const poll = async () => {
          const r = await fetch("/api/render/status/" + encodeURIComponent(jobId));
          const d = await r.json();
          this.renderJob = d;
          if (d.status === "running") {
            this._renderPollTimer = setTimeout(poll, 400);
          }
        };
        this._renderPollTimer = setTimeout(poll, 400);
      },

      async cancelDirectRender() {
        if (this._renderPollTimer) {
          clearTimeout(this._renderPollTimer);
          this._renderPollTimer = null;
        }
        if (this.renderJob && this.renderJob.job_id) {
          this.renderJob = { ...this.renderJob, stage: "正在终止渲染并清理临时文件..." };
          try {
            const d = await safeFetchJson("/api/render/cancel/" + encodeURIComponent(this.renderJob.job_id), { method: "POST" });
            if (d && d.job) this.renderJob = d.job;
            else this.renderJob = { ...this.renderJob, status: "cancelled", stage: "已取消导出" };
          } catch (_e) {
            this.renderJob = { ...this.renderJob, status: "cancelled", stage: "已取消导出" };
          }
          this.showToast("已终止渲染并清理临时文件", "info");
        }
      },

      async revealMacPath(p) {
        if (!p) return;
        await fetch("/api/system/reveal-finder", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ file_path: p }),
        });
      },

      // ----------------------------------------------------------------
      // Project Persistence (Silent Auto-Save), Settings, Cache & Shortcuts
      // ----------------------------------------------------------------
      scheduleAutoSave() {
        if (!this.projectId) return;
        if (this._autoSaveTimer) clearTimeout(this._autoSaveTimer);
        this._autoSaveTimer = setTimeout(() => this.saveCurrentProject(), 700);
      },

      async saveCurrentProject() {
        if (!this.projectId) return;
        const payload = {
          project_id: this.projectId,
          project_name: this.projectName,
          video_path: this.videoPath,
          video_filename: this.videoFilename,
          video_width: this.videoWidth,
          video_height: this.videoHeight,
          fps: this.fps,
          duration: this.duration,
          script_text: this.scriptText,
          script_filename: this.scriptFilename,
          script_path: this.scriptPath,
          subtitles: this.subtitles,
          subtitle_style: this.subtitleStyle,
          subtitle_track_styles: this.subtitleTrackStyles,
          title_clips: this.titleClips,
          webcode_clips: this.webcodeClips,
          broll_clips: this.brollClips,
          sticker_clips: this.stickerClips,
          markers: this.markers,
          clips: this.clips,
          ref_audio_db: this.refAudioDb,
          master_bgm_db: this.masterBgmDb,
          master_sfx_db: this.masterSfxDb,
          ref_keyframes: this.refKeyframes,
          extra_track_lanes: this.extraTrackLanes,
          custom_track_names: this.customTrackNames,
          mounted_audio_assets: this.mountedAudioAssets,
          muted_tracks: this.mutedTracks,
          solo_tracks: this.soloTracks,
        };
        try {
          await safeFetchJson("/api/packaging/projects/" + encodeURIComponent(this.projectId), {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(payload),
          });
          await this.refreshHistoryProjects();
        } catch (_e) {}
      },

      async refreshHistoryProjects() {
        try {
          const d = await safeFetchJson("/api/packaging/projects");
          this.historyProjects = d.items || [];
        } catch (_e) {}
      },

      async openProject(pid) {
        try {
          const d = await safeFetchJson("/api/packaging/projects/" + encodeURIComponent(pid));
          this.stopAllClipAudioNodes();
          _undoStack.length = 0;
          _redoStack.length = 0;
          _live.vuPeaks = [];
          _live.refHiPeaks = null;
          _live.clipHiPeaks.clear();
          _audioBufCache.clear();
          _clipPeaksCache.clear();
          _live.playSec = 0;
          this.clearTimelineSelection();
          this.videoCardRanges = {};
          const bvReset = this.$refs.brollVideo;
          if (bvReset) { try { bvReset.pause(); bvReset.removeAttribute("src"); bvReset.dataset.brollUrl = ""; } catch (_e) {} }
          this.projectId = d.project_id;
          this.projectName = d.project_name || "未命名包装工程";
          this.syncNativeProjectTitle();
          this.scriptText = d.script_text || "";
          this.scriptFilename = d.script_filename || (this.scriptText ? "已保存逐字稿" : "");
          this.scriptPath = d.script_path || "";
          this.subtitles = d.subtitles || [];
          if (d.subtitle_style) this.subtitleStyle = { ...this.subtitleStyle, ...d.subtitle_style };
          this.subtitleTrackStyles = d.subtitle_track_styles || {};
          this.titleClips = d.title_clips || [];
          this.webcodeClips = d.webcode_clips || [];
          this.brollClips = d.broll_clips || [];
          this.stickerClips = d.sticker_clips || [];
          this._ensureProjectStickerSequences();
          this.markers = d.markers || [];
          this.clips = d.clips || [];
          for (const c of this.clips) {
            if (Array.isArray(c.waveform_peaks) && c.waveform_peaks.length) {
              _clipPeaksCache.set(c.clip_id, c.waveform_peaks);
            }
            this._preloadClipAudioBuffer(c);
            this._ensureClipHiresPeaks(c);
          }
          this.refAudioDb = d.ref_audio_db ?? 0;
          this.masterBgmDb = d.master_bgm_db ?? -4;
          this.masterSfxDb = d.master_sfx_db ?? -1;
          this.refKeyframes = d.ref_keyframes || [];
          this.extraTrackLanes = {
            overlay: Math.max(1, ...this.webcodeClips.map((x) => Number(x.lane || 0) + 1), ...this.titleClips.map((x) => Number(x.lane || 0) + 1), ...this.stickerClips.map((x) => Number(x.lane || 0) + 1)),
            subtitle: Math.max(1, ...this.subtitles.map((x) => Number(x.lane || 0) + 1)),
            bgm: Math.max(1, ...this.clips.filter((c) => c.track === "bgm").map((c) => Number(c.lane || 0) + 1)),
            sfx: Math.max(1, ...this.clips.filter((c) => c.track === "sfx").map((c) => Number(c.lane || 0) + 1)),
          };
          this.customTrackNames = d.custom_track_names || {};
          this.mountedAudioAssets = Array.isArray(d.mounted_audio_assets) ? d.mounted_audio_assets : [];
          this.mutedTracks = (d.muted_tracks && typeof d.muted_tracks === "object") ? d.muted_tracks : {};
          this.soloTracks = (d.solo_tracks && typeof d.solo_tracks === "object") ? d.solo_tracks : {};
          this.syncMixerGains();
          this._upgradeWebcodeHtml();
          if (d.video_path) {
            await this.mountLocalVideo(d.video_path);
          } else {
            this.videoPath = "";
            this.videoUrl = "";
            this.videoFilename = d.video_filename || "";
            this.duration = d.duration || 0;
            this.$nextTick(() => {
              this.updateMonitorFrameMetrics();
              this._syncPlayheadDom(0);
            });
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "打开工程失败"), "error");
        }
      },

      async createNewProject() {
        this.isPlaying = false;
        this.shuttleRate = 0;
        if (typeof this.stopPlayback === "function") {
          try { this.stopPlayback(); } catch (_e) {}
        }
        this.stopAllClipAudioNodes();
        if (this.$refs.refVideo) {
          try {
            this.$refs.refVideo.pause();
            this.$refs.refVideo.removeAttribute("src");
            this.$refs.refVideo.load();
          } catch (_e) {}
        }
        if (this.$refs.brollVideo) {
          try {
            this.$refs.brollVideo.pause();
            this.$refs.brollVideo.removeAttribute("src");
            this.$refs.brollVideo.load();
          } catch (_e) {}
        }
        _undoStack.length = 0;
        _redoStack.length = 0;
        _live.vuPeaks = [];
        _live.refHiPeaks = null;
        _live.refHiPath = "";
        _live.clipHiPeaks.clear();
        _clipPeaksCache.clear();
        if (this._audioBufCache && typeof this._audioBufCache.clear === "function") {
          this._audioBufCache.clear();
        }
        _live.playSec = 0;
        this.currentTime = 0;
        this.hoverTime = null;
        this.rangeIn = null;
        this.rangeOut = null;
        this.fps = 30;
        this.zoomPxPerSec = 40;
        this.selectedSubId = "";
        this.selectedSubIds = [];
        this.selectedClipId = "";
        this.selectedClipIds = [];
        this.selectedTitleId = "";
        this.selectedWebcodeId = "";
        this.selectedStickerId = "";
        this.selectedBrollId = "";
        this.projectId = makeId("proj");
        this.projectName = "未命名包装工程";
        this.syncNativeProjectTitle();
        this.videoPath = "";
        this.videoUrl = "";
        this.videoFilename = "";
        this.videoWidth = 0;
        this.videoHeight = 0;
        this.duration = 0;
        this.subtitles = [];
        this.subtitleTrackStyles = {};
        this.extraTrackLanes = { overlay: 1, subtitle: 1, bgm: 1, sfx: 1 };
        this.customTrackNames = {};
        this.titleClips = [];
        this.clips = [];
        this.webcodeClips = [];
        this.brollClips = [];
        this.stickerClips = [];
        this.markers = [];
        this.refWaveform = [];
        this.speechSegments = [];
        this.refKeyframes = [];
        this.refAudioDb = 0;
        this.bgmMasterDb = 0;
        this.sfxMasterDb = 0;
        this.scriptText = "";
        this.scriptFilename = "";
        this.scriptPath = "";
        this.mountedAudioAssets = [];
        this.rangeCandidates = [];
        this.rangeStatusText = "";
        this.mutedTracks = {};
        this.soloTracks = {};
        this.activeAiChatId = "";
        this.aiChatMessages = [this._defaultAiWelcomeMsg()];
        this.syncMixerGains();
        this.$nextTick(() => {
          this.renderAllWaveforms(true);
          this.updateMonitorFrameMetrics();
          this._syncPlayheadDom(0);
          if (this.$refs.timelineScroll) this.$refs.timelineScroll.scrollLeft = 0;
        });
        this.scheduleAutoSave();
        this.refreshHistoryProjects();
      },

      async deleteProject(pid) {
        if (!pid) return;
        if (pid === this.projectId) {
          this.showToast("当前正在运行的工程无法删除，请先切换或新建其他工程", "warn");
          return;
        }
        try {
          const d = await safeFetchJson(
            "/api/packaging/projects/" + encodeURIComponent(pid) + "?active_project_id=" + encodeURIComponent(this.projectId || ""),
            { method: "DELETE" }
          );
          const freedCnt = Number((d && d.freed_cache_files) || 0);
          if (freedCnt > 0) {
            this.showToast(`✅ 已删除工程并释放 ${freedCnt} 个专属缓存文件`, "success");
          } else {
            this.showToast("✅ 已删除历史工程", "success");
          }
          await this.refreshHistoryProjects();
          this.loadCacheStats();
        } catch (err) {
          this.showToast(formatFriendlyError(err, "删除工程失败"), "error");
        }
      },

      async loadCacheStats() {
        try {
          const d = await safeFetchJson("/api/cache/stats");
          if (d.ok) this.cacheStats = d;
        } catch (_e) {}
      },

      cacheStatsText() {
        if (!this.cacheStats) return "统计中...";
        const mb = (Number(this.cacheStats.total_bytes || 0) / (1024 * 1024)).toFixed(1);
        return `已用 ${mb} MB · ${this.cacheStats.total_count || 0} 个文件`;
      },

      activateWorkspacePane(pane, ev) {
        this.activeWorkspacePane = pane;
        if (pane !== "inspector") {
          const ae = document.activeElement;
          const tgt = ev && ev.target;
          if (ae && ae !== document.body && ae !== tgt) {
            const tag = (ae.tagName || "").toUpperCase();
            if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || ae.isContentEditable) {
              if (!tgt || !(tgt.closest && tgt.closest("input, textarea, select, [contenteditable]"))) {
                try { ae.blur(); } catch (_e) {}
              }
            }
          }
        }
      },

      async _upgradeWebcodeHtml() {
        for (const wc of this.webcodeClips) {
          if (!wc || !wc.html || String(wc.html).includes("__paoyingBridgeV3")) continue;
          try {
            const d = await safeFetchJson("/api/vibecode/upgrade-html", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ html: String(wc.html) }),
            });
            if (d && d.ok && d.html) {
              wc.html = d.html;
              if (this.activeWebcodeClipId === wc.id) this.activeWebcodeHtml = d.html;
            }
          } catch (_e) {}
        }
      },

      stashKindLabel(kind) {
        return ({ audio: "音频", title: "标题", webcode: "包装条", subtitle: "字幕", sticker: "贴图", broll: "视频贴片" })[kind] || "片段";
      },

      visibleStashItems() {
        const tg = Number(this.stashActiveTag || 1);
        return (this.stashItems || []).filter((x) => Number(x.tag || 1) === tg);
      },

      stashIframeScale() {
        return Number((0.28 * Number(this.stashCardScale || 1)).toFixed(3));
      },

      stashWavePath(stItem) {
        const peaks = stItem && stItem.data && Array.isArray(stItem.data.waveform_peaks) ? stItem.data.waveform_peaks : [];
        if (!peaks.length) return "M 2 50 L 98 50";
        const bars = 46;
        const parts = [];
        for (let i = 0; i < bars; i++) {
          const idx = Math.min(peaks.length - 1, Math.floor((i / bars) * peaks.length));
          const val = Math.max(0.06, Math.min(1, Number(peaks[idx] || 0)));
          const x = (2 + (i / (bars - 1)) * 96).toFixed(1);
          const half = Math.max(3, val * 38);
          parts.push(`M${x} ${(50 - half).toFixed(1)}V${(50 + half).toFixed(1)}`);
        }
        return parts.join(" ");
      },

      async moveStashItemTag(stashId, nextTag) {
        if (!stashId) return;
        const tg = Math.max(1, Math.min(12, Number(nextTag || 1)));
        try {
          const d = await safeFetchJson("/api/stash/" + encodeURIComponent(stashId), {
            method: "PATCH",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tag: tg }),
          });
          if (d && d.ok && Array.isArray(d.items)) {
            this.stashItems = d.items;
          } else {
            for (const x of this.stashItems) { if (x.id === stashId) x.tag = tg; }
          }
          this.stashActiveTag = tg;
        } catch (err) {
          this.showToast(formatFriendlyError(err, "移动素材夹标签失败"), "error");
        }
      },

      async loadStashItems() {
        try {
          const d = await safeFetchJson("/api/stash");
          if (d && d.ok) {
            this.stashItems = d.items || [];
            if (Array.isArray(d.tags) && d.tags.length > 0) {
              this.stashTags = d.tags;
            }
            if (!this.stashTags.some((t) => Number(t.id) === Number(this.stashActiveTag))) {
              this.stashActiveTag = Number(this.stashTags[0]?.id || 1);
            }
          }
        } catch (_e) {}
      },

      onStashTagClick(tg) {
        if (!tg) return;
        if (this.stashActiveTag === tg.id) {
          this.startRenameStashTag(tg);
        } else {
          this.stashActiveTag = tg.id;
        }
      },

      startRenameStashTag(tg) {
        if (!tg) return;
        this.editingStashTagId = tg.id;
        this.editingStashTagName = String(tg.name || (tg.id + "号"));
        this.$nextTick(() => {
          const el = document.querySelector(`[data-stash-tag-input="${tg.id}"]`);
          if (el) {
            el.focus();
            el.select();
          }
        });
      },

      async commitRenameStashTag() {
        const tid = this.editingStashTagId;
        if (!tid) return;
        const nextName = String(this.editingStashTagName || "").trim();
        this.editingStashTagId = null;
        if (!nextName) return;
        this.stashTags = this.stashTags.map((t) => (t.id === tid ? { ...t, name: nextName.slice(0, 16) } : t));
        await this._saveStashTags();
      },

      async addStashTag() {
        const maxId = this.stashTags.reduce((m, t) => Math.max(m, Number(t.id || 0)), 0);
        if (this.stashTags.length >= 12) {
          this.showToast("最多支持 12 个自定义素材夹标签组", "info");
          return;
        }
        const nid = maxId + 1;
        const newTag = { id: nid, name: nid + "号" };
        this.stashTags = [...this.stashTags, newTag];
        this.stashActiveTag = nid;
        await this._saveStashTags();
        this.startRenameStashTag(newTag);
      },

      async removeStashTag(tagId) {
        if (this.stashTags.length <= 1) return;
        const fallback = this.stashTags.find((t) => t.id !== tagId) || this.stashTags[0];
        this.stashTags = this.stashTags.filter((t) => t.id !== tagId);
        for (const it of (this.stashItems || [])) {
          if (Number(it.tag || 1) === Number(tagId)) {
            await this.moveStashItemTag(it.id, fallback.id);
          }
        }
        if (this.stashActiveTag === tagId) this.stashActiveTag = fallback.id;
        await this._saveStashTags();
      },

      async _saveStashTags() {
        try {
          const d = await safeFetchJson("/api/stash/tags", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ tags: this.stashTags }),
          });
          if (d && d.ok && Array.isArray(d.tags)) {
            this.stashTags = d.tags;
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "保存素材夹标签失败"), "error");
        }
      },

      async clearAllStashItems() {
        if (!this.stashItems || this.stashItems.length === 0) return;
        try {
          const d = await safeFetchJson("/api/stash", { method: "DELETE" });
          if (d && d.ok) {
            this.stashItems = [];
            this.selectedStashId = "";
            this.showToast("🗑️ 已清空素材夹全部素材", "info");
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "清空素材夹失败"), "error");
        }
      },

      async stashSelectedClip() {
        if (this.selectedClipId) {
          const c = this.clips.find((x) => x.clip_id === this.selectedClipId);
          if (c) return this.addClipToStash("audio", c);
        }
        if (this.selectedTitleId) {
          const tc = this.titleClips.find((x) => x.id === this.selectedTitleId);
          if (tc) return this.addClipToStash("title", tc);
        }
        if (this.selectedWebcodeId) {
          const wc = this.webcodeClips.find((x) => x.id === this.selectedWebcodeId);
          if (wc) return this.addClipToStash("webcode", wc);
        }
        if (this.selectedStickerId) {
          const sk = this.stickerClips.find((x) => x.id === this.selectedStickerId);
          if (sk) return this.addClipToStash("sticker", sk);
        }
        if (this.selectedSubId) {
          const sb = this.subtitles.find((x) => x.id === this.selectedSubId);
          if (sb) return this.addClipToStash("subtitle", sb);
        }
        if (this.selectedBrollId) {
          const br = this.brollClips.find((x) => x.id === this.selectedBrollId);
          if (br) return this.addClipToStash("broll", br);
        }
        this.showToast("请先在时间线选中需要收纳的片段", "info");
      },

      async addClipToStash(kind, item) {
        if (!item) return;
        const clone = JSON.parse(JSON.stringify(item));
        const badges = [];
        let title = "片段素材";
        let duration = 2.0;
        if (kind === "audio") {
          title = clone.title_cn || "音频片段";
          duration = Math.max(0.2, Number(clone.duration_sec || 2.0));
          if ((clone.keyframes && clone.keyframes.length > 2) || clone.manual_keyframes) badges.push("关键帧");
          if (clone.duck_enabled) badges.push("人声闪避");
          if (Number(clone.fade_in || 0) > 0.02 || Number(clone.fade_out || 0) > 0.02) badges.push("淡入淡出");
        } else {
          title = clone.text || clone.title || (kind === "sticker" ? "贴图" : (kind === "broll" ? "视频贴片" : "包装条"));
          duration = Math.max(0.3, Number(clone.end || 0) - Number(clone.start || 0));
          if (clone.transformKeyframes && Object.keys(clone.transformKeyframes).length > 0) badges.push("变换帧");
          if (clone.transform && (clone.transform.x || clone.transform.y || Number(clone.transform.scale || 100) !== 100 || clone.transform.rotation || clone.transform.rotate)) {
            badges.push("变换");
          }
          if (clone.styleOverride) badges.push("独立样式");
          if (clone.transitionStyle) badges.push("转场");
        }
        try {
          const d = await safeFetchJson("/api/stash", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({
              id: makeId("stash"),
              kind,
              tag: Number(this.stashActiveTag || 1),
              title: String(title).slice(0, 48),
              duration: round3(duration),
              badges,
              data: clone,
            }),
          });
          if (d && d.ok) {
            this.stashItems = d.items || this.stashItems;
            if (d.item && d.item.id) this.selectedStashId = d.item.id;
            this.showToast("📦 已收纳至素材夹（完整保留关键帧与参数）", "success");
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "收纳素材失败"), "error");
        }
      },

      startStashItemDrag(ev, stItem) {
        if (!stItem || ev.button !== 0) return;
        this.selectedStashId = stItem.id;
        this._dragState = {
          type: "stash-drop",
          item: stItem,
          startX: ev.clientX,
          startY: ev.clientY,
          moved: false,
        };
      },

      insertSelectedStashAtPlayhead() {
        const list = this.visibleStashItems();
        const stItem = list.find((x) => x.id === this.selectedStashId) || list[0] || this.stashItems[0];
        if (!stItem) {
          this.showToast("请先在素材夹中选择或拖拽一条素材", "info");
          return;
        }
        this.insertStashItemAtPlayhead(stItem);
      },

      insertStashItemAtPlayhead(stItem, overrideSec, laneHint) {
        if (!stItem || !stItem.data) return;
        const t = round3(overrideSec !== undefined ? overrideSec : this.currentTime);
        const clone = JSON.parse(JSON.stringify(stItem.data));
        const kind = stItem.kind;
        this.pushUndoSnapshot();
        if (kind === "audio") {
          clone.clip_id = makeId("ac");
          clone.start_sec = t;
          const dur = Math.max(0.2, Number(clone.duration_sec || stItem.duration || 2.0));
          clone.duration_sec = round3(dur);
          if (laneHint && (laneHint.track === "bgm" || laneHint.track === "sfx")) {
            clone.track = laneHint.track;
            clone.lane = Math.max(0, Number(laneHint.lane || 0));
          }
          if (Array.isArray(clone.keyframes)) {
            clone.keyframes = clone.keyframes.map((k) => ({ ...k, id: makeId("kf") }));
          }
          this.clips.push(clone);
          this._resolveAudioClipLaneOverlap(clone);
          if (clone.duck_enabled) {
            clone.manual_keyframes = false;
            this._applySpeechDuckToClip(clone);
          }
          this._preloadClipAudioBuffer(clone);
          this._ensureClipHiresPeaks(clone);
          this.selectedClipId = clone.clip_id;
          this.selectedClipIds = [clone.clip_id];
          this.renderAllWaveforms();
          this.syncClipAudioPlayback(false);
        } else if (kind === "title") {
          const dur = Math.max(0.4, Number(clone.end || 0) - Number(clone.start || 0) || stItem.duration || 3.0);
          clone.id = makeId("tt");
          clone.start = t;
          clone.end = round3(t + dur);
          clone.lane = (laneHint && laneHint.track === "overlay") ? Math.max(0, Number(laneHint.lane || 0)) : 0;
          this.titleClips.push(clone);
          this._resolveOverlayLaneOverlap(clone);
          this._selectSingleItem("title", clone);
        } else if (kind === "webcode") {
          const dur = Math.max(0.4, Number(clone.end || 0) - Number(clone.start || 0) || stItem.duration || 3.5);
          clone.id = makeId("wc");
          clone.start = t;
          clone.end = round3(t + dur);
          clone.lane = (laneHint && laneHint.track === "overlay") ? Math.max(0, Number(laneHint.lane || 0)) : 0;
          this.webcodeClips.push(clone);
          this._resolveOverlayLaneOverlap(clone);
          this._selectSingleItem("webcode", clone);
          this.syncWebcodeOverlayFrame();
        } else if (kind === "sticker") {
          const dur = Math.max(0.4, Number(clone.end || 0) - Number(clone.start || 0) || stItem.duration || 3.0);
          clone.id = makeId("stk");
          clone.start = t;
          clone.end = round3(t + dur);
          clone.lane = (laneHint && laneHint.track === "overlay") ? Math.max(0, Number(laneHint.lane || 0)) : 0;
          this.stickerClips.push(clone);
          this._resolveOverlayLaneOverlap(clone);
          this._selectSingleItem("sticker", clone);
        } else if (kind === "subtitle") {
          const dur = Math.max(0.4, Number(clone.end || 0) - Number(clone.start || 0) || stItem.duration || 2.0);
          clone.id = makeId("sub");
          clone.start = t;
          clone.end = round3(t + dur);
          clone.lane = (laneHint && laneHint.track === "subtitle") ? Math.max(0, Number(laneHint.lane || 0)) : 0;
          this.subtitles.push(clone);
          this._resolveSubtitleLaneOverlap(clone);
          this.subtitles.sort((a, b) => Number(a.start || 0) - Number(b.start || 0));
          this.selectedSubId = clone.id;
          this.selectedSubIds = [clone.id];
        } else if (kind === "broll") {
          const dur = Math.max(0.4, Number(clone.end || 0) - Number(clone.start || 0) || stItem.duration || 4.0);
          clone.id = makeId("br");
          clone.start = t;
          clone.end = round3(t + dur);
          this.brollClips.push(clone);
          this.selectedBrollId = clone.id;
          this.syncBrollOverlayFrame();
        }
        this.scheduleAutoSave();
      },

      async removeStashItem(id) {
        if (!id) return;
        try {
          const d = await safeFetchJson("/api/stash/" + encodeURIComponent(id), { method: "DELETE" });
          if (d && d.ok) {
            this.stashItems = d.items || this.stashItems.filter((x) => x.id !== id);
            if (this.selectedStashId === id) this.selectedStashId = "";
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "移除收纳素材失败"), "error");
        }
      },

      async clearAllCaches(bucket = "all") {
        try {
          const b = String(bucket || "all");
          const d = await safeFetchJson("/api/cache/clear", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ bucket: b }),
          });
          if (d.stats) this.cacheStats = d.stats;
          if (b === "all" || b === "vibecode_ai") this.vibecodeCacheItems = [];
          if (b === "all" || b === "ai_chats") {
            this.aiChatSessions = [];
            this.activeAiChatId = "";
            this.aiChatMessages = [this._defaultAiWelcomeMsg()];
          }
          const freedMb = (Number(d.freed_bytes || 0) / (1024 * 1024)).toFixed(1);
          this.settingsStatusType = "success";
          this.settingsStatusMsg = `✅ 已清理 ${d.removed_files || 0} 个缓存文件（释放 ${freedMb} MB）`;
        } catch (err) {
          this.settingsStatusType = "error";
          this.settingsStatusMsg = "❌ " + formatFriendlyError(err, "清理缓存失败");
        }
      },

      async clearCacheBucket(bKey) {
        return this.clearAllCaches(bKey || "all");
      },

      async pickFcpArchiveDir() {
        const nat = await callNativeBridge("pickFcpDir");
        if (nat && nat.path) {
          this.settingsForm.packaging_plugin.fcp_library_dir = nat.path;
        }
      },

      async recheckKongyingLink() {
        await this.refreshKongyingStatus();
        await this.fetchAudioLibrary();
        if (this.kongyingStatus && this.kongyingStatus.active) {
          this.showToast("✓ " + (this.kongyingStatus.bind_summary || "已检测到空影资产库并自动绑定"), "success");
        } else {
          this.showToast((this.kongyingStatus && this.kongyingStatus.bind_summary) || "未检测到运行中的空影资产库", "error");
        }
      },

      async loadKongyingManualEndpoint() {
        const ep = String(this.settingsForm.kongying.endpoint_url || "").trim();
        if (!ep) {
          this.showToast("请先输入空影资产库服务地址", "warn");
          return;
        }
        try {
          const d = await safeFetchJson("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kongying: { endpoint_url: ep } }),
          });
          if (d && d.kongying && d.kongying.status) {
            this.kongyingStatus = d.kongying.status;
          } else {
            await this.refreshKongyingStatus();
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "加载手动地址失败"), "error");
          return;
        }
        await this.fetchAudioLibrary();
        if (this.kongyingStatus && this.kongyingStatus.active) {
          this.showToast("✓ " + (this.kongyingStatus.bind_summary || `已手动加载 ${ep}`), "success");
        } else {
          this.showToast((this.kongyingStatus && this.kongyingStatus.bind_summary) || `无法连接 ${ep}`, "error");
        }
      },

      async clearKongyingManualEndpoint() {
        this.settingsForm.kongying.endpoint_url = "";
        try {
          const d = await safeFetchJson("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ kongying: { endpoint_url: "" } }),
          });
          if (d && d.kongying && d.kongying.status) {
            this.kongyingStatus = d.kongying.status;
          } else {
            await this.refreshKongyingStatus();
          }
        } catch (_e) {
          await this.refreshKongyingStatus();
        }
        await this.fetchAudioLibrary();
        if (this.kongyingStatus && this.kongyingStatus.active) {
          this.showToast("✓ 已恢复自动探测并连接：" + (this.kongyingStatus.site_name || "空影资产库"), "success");
        } else {
          this.showToast("已恢复自动探测（未检测到运行中的空影资产库）", "warn");
        }
      },

      async bindKongyingApp() {
        const nat = await callNativeBridge("pickKongyingApp");
        if (!nat || !nat.path) return;
        this.kongyingAppBusy = true;
        try {
          const d = await safeFetchJson("/api/kongying/bind-app", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ app_path: nat.path }),
          });
          this.settingsForm.kongying.app_path = d.app_path || nat.path;
          if (d.endpoint_url) {
            this.settingsForm.kongying.endpoint_url = d.endpoint_url;
          }
          if (d.status) this.kongyingStatus = d.status;
          this.showToast(d.message || "已绑定并启动空影应用", d.connected ? "success" : "info");
        } catch (err) {
          this.showToast(formatFriendlyError(err, "绑定空影应用失败"), "error");
        } finally {
          this.kongyingAppBusy = false;
        }
      },

      async downloadKongyingInstaller() {
        try {
          const d = await safeFetchJson("/api/kongying/download-installer/start", { method: "POST" });
          if (d && d.ok) {
            this.kongyingDmgState = {
              running: Boolean(d.running),
              done: Boolean(d.done),
              percent: Number(d.percent || 1),
              saved_path: d.saved_path || "",
              error: d.error || "",
              message: d.message || "正在查询最新空影安装包...",
            };
            this._pollKongyingDmg();
          }
        } catch (err) {
          this.showToast(formatFriendlyError(err, "启动下载失败"), "error");
        }
      },

      _pollKongyingDmg() {
        if (this._kongyingDmgTimer) clearTimeout(this._kongyingDmgTimer);
        this._kongyingDmgTimer = setTimeout(async () => {
          try {
            const d = await safeFetchJson("/api/kongying/download-installer/status");
            if (d && d.ok) {
              this.kongyingDmgState = {
                running: Boolean(d.running),
                done: Boolean(d.done),
                percent: Number(d.percent || 0),
                saved_path: d.saved_path || "",
                error: d.error || "",
                message: d.message || "",
              };
              if (d.running) {
                this._pollKongyingDmg();
              } else if (d.done) {
                this.showToast("✅ 空影安装包已下载至下载文件夹", "success");
              }
            }
          } catch (_e) {}
        }, 500);
      },

      openProjectsModal() {
        this.openMenu = "";
        if (this.$refs.projectsDialog) this.$refs.projectsDialog.showModal();
      },

      openShortcutsModal() {
        this.openMenu = "";
        this.diagramFilterKey = "";
        this.shortcutMapEditMode = false;
        this.recordingShortcutAction = "";
        this.shortcutDraftBindings = { ...(this.shortcutBindings || {}) };
        if (!this.shortcutModalCategory) this.shortcutModalCategory = "timeline";
        if (!this.selectedShortcutId) this.selectedShortcutId = "play_pause";
        if (this.$refs.shortcutsDialog) this.$refs.shortcutsDialog.showModal();
      },

      closeShortcutsModal() {
        this.shortcutMapEditMode = false;
        this.recordingShortcutAction = "";
        this.shortcutDraftBindings = {};
        if (this.$refs.shortcutsDialog) this.$refs.shortcutsDialog.close();
      },

      toggleShortcutMapEditMode() {
        this.recordingShortcutAction = "";
        if (this.shortcutMapEditMode) {
          this.shortcutMapEditMode = false;
          this.shortcutDraftBindings = {};
        } else {
          this.shortcutDraftBindings = { ...(this.shortcutBindings || {}) };
          this.shortcutMapEditMode = true;
        }
      },

      startMapShortcutCapture(sc) {
        if (!this.shortcutMapEditMode || !sc || !sc.editableAction) return;
        this._shortcutCaptureTarget = "map";
        this.selectedShortcutId = sc.id;
        this.recordingShortcutAction = sc.editableAction;
      },

      isShortcutDraftDirty(action) {
        if (!action || !this.shortcutMapEditMode) return false;
        const schema = this.shortcutSchemaList().find((x) => x.action === action);
        const defK = schema ? schema.defaultKey : "";
        const curSaved = String((this.shortcutBindings && this.shortcutBindings[action]) || defK).toLowerCase();
        const curDraft = String((this.shortcutDraftBindings && this.shortcutDraftBindings[action]) || defK).toLowerCase();
        return curSaved !== curDraft;
      },

      shortcutMapDirtyCount() {
        if (!this.shortcutMapEditMode) return 0;
        let cnt = 0;
        for (const item of this.shortcutSchemaList()) {
          if (this.isShortcutDraftDirty(item.action)) cnt += 1;
        }
        return cnt;
      },

      discardShortcutMapDraft() {
        this.shortcutDraftBindings = { ...(this.shortcutBindings || {}) };
        this.recordingShortcutAction = "";
      },

      saveShortcutMapDraft() {
        const dirty = this.shortcutMapDirtyCount();
        this.shortcutBindings = { ...(this.shortcutDraftBindings || {}) };
        this.recordingShortcutAction = "";
        try { localStorage.setItem("paoying_shortcuts_v1", JSON.stringify(this.shortcutBindings)); } catch (_e) {}
        this.showToast(`✅ 已保存 ${dirty} 项自定义快捷键`, "success");
      },

      resetShortcutMapDefaults() {
        const defs = {};
        for (const item of this.shortcutSchemaList()) defs[item.action] = item.defaultKey;
        this.shortcutDraftBindings = defs;
        this.recordingShortcutAction = "";
      },

      async openSettingsModal() {
        try {
          const d = await safeFetchJson("/api/settings");
          if (d.ok) {
            this.settingsForm.ai.mode = d.ai.mode || "gemini";
            this.settingsForm.ai.adaptive_model = d.ai.adaptive_model !== false;
            this.settingsForm.ai.gemini.model = d.ai.gemini.model || "";
            this.settingsForm.ai.gemini.base_url = d.ai.gemini.base_url || "";
            this.settingsForm.ai.gemini.api_key = "";
            this.settingsForm.ai.openai_compat.model = d.ai.openai_compat.model || "";
            this.settingsForm.ai.openai_compat.base_url = d.ai.openai_compat.base_url || "";
            this.settingsForm.ai.openai_compat.api_key = "";
            this.aiModelsMsg = "";
            this.settingsForm.kongying.endpoint_url = (d.kongying && d.kongying.endpoint_url) || "";
            this.settingsForm.kongying.app_path = (d.kongying && d.kongying.app_path) || "";
            if (d.kongying && d.kongying.status) {
              this.kongyingStatus = d.kongying.status;
            }
            if (d.audio_plugin) {
              this.settingsForm.audio_plugin.local_root = d.audio_plugin.local_root || "";
            }
            if (d.packaging_plugin) {
              this.settingsForm.packaging_plugin.max_cache_mb = d.packaging_plugin.max_cache_mb || 500;
              this.settingsForm.packaging_plugin.fcp_library_dir = d.packaging_plugin.fcp_library_dir || "";
            }
            if (d.sticker_plugin) {
              this.settingsForm.sticker_plugin = {
                giphy_api_key: "",
                image_model: d.sticker_plugin.image_model || "gemini-3.1-flash-lite-image",
              };
            }
            if (d.agent_bridge) {
              this.settingsForm.agent_bridge.provider = d.agent_bridge.provider || "auto";
              this.settingsForm.agent_bridge.model = d.agent_bridge.model || "";
              this.settingsForm.agent_bridge.agy_path = d.agent_bridge.agy_path || "";
              this.settingsForm.agent_bridge.opencode_path = d.agent_bridge.opencode_path || "";
              this.agentStatus = d.agent_bridge;
              this.fetchAgentModels(this.settingsForm.agent_bridge.provider);
            }
            this.settingsMeta = {
              gemini_masked: d.ai.gemini.api_key_masked || "",
              openai_masked: d.ai.openai_compat.api_key_masked || "",
              freesound_masked: d.audio_plugin.freesound_masked || "",
              jamendo_masked: d.audio_plugin.jamendo_masked || "",
              giphy_masked: (d.sticker_plugin && d.sticker_plugin.giphy_masked) || "",
            };
            this.settingsStatusMsg = "";
            this.settingsStatusType = "info";
            this.loadCacheStats();
            this.$refs.settingsDialog.showModal();
          }
        } catch (err) {
          alert(formatFriendlyError(err, "加载设置失败"));
        }
      },

      async saveSettings() {
        try {
          const d = await safeFetchJson("/api/settings", {
            method: "PUT",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify(this.settingsForm),
          });
          this.settingsStatusType = d.ok ? "success" : "error";
          this.settingsStatusMsg = d.ok ? "✅ 设置已保存" : "❌ 保存失败，请重试";
          await this.refreshKongyingStatus();
          await this.fetchAudioLibrary();
          return Boolean(d.ok);
        } catch (err) {
          this.settingsStatusType = "error";
          this.settingsStatusMsg = "❌ " + formatFriendlyError(err, "保存设置失败");
          return false;
        }
      },

      async applySettings() {
        const ok = await this.saveSettings();
        if (ok) this.settingsStatusMsg = "✅ 设置已应用";
      },

      async saveSettingsAndClose() {
        const ok = await this.saveSettings();
        if (ok && this.$refs.settingsDialog) {
          this.recordingShortcutAction = "";
          this.$refs.settingsDialog.close();
          this.showToast("✅ 设置已保存并应用", "success");
        }
      },

      startSettingsResize(ev) {
        if (ev.button !== 0) return;
        this._dragState = {
          type: "settings-resize",
          startX: ev.clientX,
          startY: ev.clientY,
          origW: Number(this.settingsDialogSize?.w || 1020),
          origH: Number(this.settingsDialogSize?.h || 700),
        };
      },

      getActiveAiModel() {
        return this.settingsForm.ai.mode === "gemini"
          ? (this.settingsForm.ai.gemini.model || "")
          : (this.settingsForm.ai.openai_compat.model || "");
      },

      setActiveAiModel(val) {
        const clean = String(val || "").trim();
        if (this.settingsForm.ai.mode === "gemini") {
          this.settingsForm.ai.gemini.model = clean;
        } else {
          this.settingsForm.ai.openai_compat.model = clean;
        }
      },

      onSelectPulledAiModel(val) {
        if (val === "__adaptive__") {
          this.settingsForm.ai.adaptive_model = true;
          return;
        }
        if (val) {
          this.settingsForm.ai.adaptive_model = false;
          this.setActiveAiModel(val);
        }
      },

      async fetchAiModels() {
        this.aiModelsLoading = true;
        this.aiModelsMsg = "";
        try {
          const d = await safeFetchJson("/api/settings/ai-models", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ai: this.settingsForm.ai }),
          });
          if (d.ok) {
            this.aiModelsList = Array.isArray(d.models) ? d.models : [];
            this.aiModelsMode = d.mode || this.settingsForm.ai.mode;
            this.aiModelsMsg = "✅ " + (d.message || ("已拉取 " + this.aiModelsList.length + " 个可用模型"));
            this.settingsStatusType = "success";
            this.settingsStatusMsg = this.aiModelsMsg;
          } else {
            this.aiModelsMsg = "❌ " + (d.message || "拉取模型列表失败");
            this.settingsStatusType = "error";
            this.settingsStatusMsg = this.aiModelsMsg;
          }
        } catch (err) {
          this.aiModelsMsg = "❌ " + formatFriendlyError(err, "拉取模型列表失败");
          this.settingsStatusType = "error";
          this.settingsStatusMsg = this.aiModelsMsg;
        } finally {
          this.aiModelsLoading = false;
        }
      },

      async testAiConnection() {
        this.settingsStatusType = "info";
        this.settingsStatusMsg = "⏳ 正在保存配置并测试 AI 连通性...";
        await this.saveSettings();
        try {
          const d = await safeFetchJson("/api/settings/test-ai", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ ai: this.settingsForm.ai }),
          });
          this.settingsStatusType = d.ok ? "success" : "error";
          this.settingsStatusMsg = (d.ok ? "✅ " : "❌ ") + (d.message || (d.ok ? "连接成功" : "连接失败"));
        } catch (err) {
          this.settingsStatusType = "error";
          this.settingsStatusMsg = "❌ " + formatFriendlyError(err, "AI 连通性测试失败");
        }
      },

      async testAgentConnection() {
        this.settingsStatusType = "info";
        this.settingsStatusMsg = "⏳ 正在检测外部智能体连接状态...";
        await this.saveSettings();
        try {
          const d = await safeFetchJson("/api/agent/test", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ provider: this.settingsForm.agent_bridge.provider }),
          });
          this.settingsStatusType = d.ok ? "success" : "error";
          this.settingsStatusMsg = (d.ok ? "✅ " : "❌ ") + (d.message || "检测完成");
          await this.refreshAgentStatus();
        } catch (err) {
          this.settingsStatusType = "error";
          this.settingsStatusMsg = "❌ " + formatFriendlyError(err, "智能体探测失败");
        }
      },

      async importSettingsFromKongying() {
        try {
          const d = await safeFetchJson("/api/settings/import-from-kongying", { method: "POST" });
          if (d.ok) await this.openSettingsModal();
          this.settingsStatusType = d.ok ? "success" : "error";
          this.settingsStatusMsg = (d.ok ? "✅ " : "❌ ") + (d.message || d.detail || "导入完成");
        } catch (err) {
          this.settingsStatusType = "error";
          this.settingsStatusMsg = "❌ " + formatFriendlyError(err, "导入空影配置失败");
        }
      },

      openContextMenu(ev, kind, item) {
        this.ctxMenu = {
          open: true,
          x: Math.min(window.innerWidth - 270, ev.clientX),
          y: Math.min(window.innerHeight - 280, ev.clientY),
          kind,
          item,
        };
      },

      toggleClipDisabled(item) {
        if (!item) return;
        this.pushUndoSnapshot();
        item.disabled = !Boolean(item.disabled);
        this._syncLiveSubtitleDom(_live.playSec, false);
        this.syncClipAudioPlayback(true);
        this.syncWebcodeOverlayFrame();
        this.syncBrollOverlayFrame();
        this.scheduleAutoSave();
      },

      toggleDisableSelectedClips() {
        const targets = [];
        const seen = new Set();
        const push = (obj) => {
          if (obj && !seen.has(obj)) {
            seen.add(obj);
            targets.push(obj);
          }
        };
        const subIds = (this.selectedSubIds && this.selectedSubIds.length)
          ? this.selectedSubIds
          : (this.selectedSubId ? [this.selectedSubId] : []);
        for (const sid of subIds) push(this.subtitles.find((s) => s.id === sid));

        const clipIds = (this.selectedClipIds && this.selectedClipIds.length)
          ? this.selectedClipIds
          : (this.selectedClipId ? [this.selectedClipId] : []);
        for (const cid of clipIds) push(this.clips.find((c) => c.clip_id === cid));

        if (this.selectedTitleId) push(this.titleClips.find((t) => t.id === this.selectedTitleId));
        if (this.selectedWebcodeId) push(this.webcodeClips.find((w) => w.id === this.selectedWebcodeId));
        if (this.selectedStickerId) push(this.stickerClips.find((s) => s.id === this.selectedStickerId));
        if (this.selectedBrollId) push(this.brollClips.find((b) => b.id === this.selectedBrollId));

        if (!targets.length) return;
        this.pushUndoSnapshot();
        const nextDisabled = targets.some((it) => !it.disabled);
        for (const it of targets) {
          it.disabled = nextDisabled;
        }
        this._syncLiveSubtitleDom(_live.playSec, false);
        this.syncClipAudioPlayback(true);
        this.syncWebcodeOverlayFrame();
        this.syncBrollOverlayFrame();
        this.scheduleAutoSave();
      },

      splitAtPlayhead() {
        const t = this.currentTime;
        const sub = this.subtitles.find((s) => t > s.start + 0.12 && t < s.end - 0.12);
        if (sub) this.splitSubtitleAtSec(sub, t);
      },

      _captureUndoState() {
        const slimClips = this.clips.map((c) => {
          if (Array.isArray(c.waveform_peaks) && c.waveform_peaks.length) {
            _clipPeaksCache.set(c.clip_id, c.waveform_peaks);
          }
          const { waveform_peaks, ...rest } = c;
          return rest;
        });
        return JSON.stringify({
          subtitles: this.subtitles,
          titleClips: this.titleClips,
          brollClips: this.brollClips,
          stickerClips: this.stickerClips,
          clips: slimClips,
          webcodeClips: this.webcodeClips,
          markers: this.markers,
          subtitleStyle: this.subtitleStyle,
          refKeyframes: this.refKeyframes,
        });
      },

      _applyUndoSnapshotStr(rawStr, pushToOtherStack) {
        try {
          if (pushToOtherStack) pushToOtherStack.push(this._captureUndoState());
          const snap = JSON.parse(rawStr);
          if (Array.isArray(snap.subtitles)) this.subtitles = snap.subtitles;
          if (Array.isArray(snap.titleClips)) this.titleClips = snap.titleClips;
          if (Array.isArray(snap.brollClips)) this.brollClips = snap.brollClips;
          if (Array.isArray(snap.stickerClips)) this.stickerClips = snap.stickerClips;
          if (Array.isArray(snap.clips)) {
            this.clips = snap.clips.map((c) => ({
              ...c,
              waveform_peaks: c.waveform_peaks || _clipPeaksCache.get(c.clip_id) || [],
            }));
          }
          if (Array.isArray(snap.webcodeClips)) this.webcodeClips = snap.webcodeClips;
          if (Array.isArray(snap.markers)) this.markers = snap.markers;
          if (snap.subtitleStyle) this.subtitleStyle = snap.subtitleStyle;
          if (Array.isArray(snap.refKeyframes)) this.refKeyframes = snap.refKeyframes;
          this.selectedSubIds = this.selectedSubIds.filter((id) => this.subtitles.some((s) => s.id === id));
          if (this.selectedSubId && !this.subtitles.some((s) => s.id === this.selectedSubId)) {
            this.selectedSubId = this.selectedSubIds[0] || "";
          }
          this.selectedClipIds = this.selectedClipIds.filter((id) => this.clips.some((c) => c.clip_id === id));
          if (this.selectedClipId && !this.clips.some((c) => c.clip_id === this.selectedClipId)) {
            this.selectedClipId = this.selectedClipIds[0] || "";
          }
          this.syncWebcodeOverlayFrame();
          this.syncBrollOverlayFrame();
          this.syncClipAudioPlayback(false);
          this.renderAllWaveforms();
          this.scheduleAutoSave();
          return true;
        } catch (_e) {
          return false;
        }
      },

      pushUndoSnapshot(preCapturedStr) {
        const str = preCapturedStr || this._captureUndoState();
        if (_undoStack.length > 0 && _undoStack[_undoStack.length - 1] === str) return;
        _undoStack.push(str);
        if (_undoStack.length > 25) _undoStack.shift();
        _redoStack.length = 0;
      },

      undo() {
        if (!_undoStack.length) return;
        const prev = _undoStack.pop();
        this._applyUndoSnapshotStr(prev, _redoStack);
      },

      redo() {
        if (!_redoStack.length) return;
        const next = _redoStack.pop();
        this._applyUndoSnapshotStr(next, _undoStack);
      },

      deleteSelectedItems() {
        if (this.selectedSubIds.length > 0) {
          this.removeSelectedSubtitles();
          return;
        }
        if (this.selectedClipIds.length > 1) {
          this.pushUndoSnapshot();
          const dropSet = new Set(this.selectedClipIds);
          this.clips = this.clips.filter((c) => !dropSet.has(c.clip_id));
          this.selectedClipIds = [];
          this.selectedClipId = "";
          this.scheduleAutoSave();
          return;
        }
        if (this.selectedTitleId) this.removeTitleClip(this.selectedTitleId);
        else if (this.selectedSubId) this.removeSubtitleCue(this.selectedSubId);
        else if (this.selectedClipId) this.removeClip(this.selectedClipId);
        else if (this.selectedWebcodeId) this.removeWebcodeClip(this.selectedWebcodeId);
        else if (this.selectedStickerId) this.removeStickerClip(this.selectedStickerId);
        else if (this.selectedBrollId) this.removeBrollClip(this.selectedBrollId);
      },

      copySelectedClip() {
        const selText = this._getActiveSelectedText();
        if (selText) {
          this.copyTextToClipboard(selText);
          return;
        }
        if (this.selectedSubIds.length > 0) {
          const items = this.subtitles.filter((s) => this.selectedSubIds.includes(s.id));
          if (!items.length) return;
          const anchor = Math.min(...items.map((s) => Number(s.start || 0)));
          _clipClipboard = { kind: "subtitles", items: JSON.parse(JSON.stringify(items)), anchor };
          return;
        }
        if (this.selectedSubId) {
          const s = this.selectedSubtitleCue();
          if (!s) return;
          _clipClipboard = { kind: "subtitles", items: [JSON.parse(JSON.stringify(s))], anchor: Number(s.start || 0) };
          return;
        }
        if (this.selectedTitleId) {
          const tc = this.selectedTitleClip();
          if (!tc) return;
          _clipClipboard = { kind: "title", item: JSON.parse(JSON.stringify(tc)) };
          return;
        }
        if (this.selectedWebcodeId) {
          const wc = this.selectedWebcode();
          if (!wc) return;
          _clipClipboard = { kind: "webcode", item: JSON.parse(JSON.stringify(wc)) };
          return;
        }
        if (this.selectedBrollId) {
          const br = this.selectedBroll();
          if (!br) return;
          _clipClipboard = { kind: "broll", item: JSON.parse(JSON.stringify(br)) };
          return;
        }
        if (this.selectedStickerId) {
          const st = this.selectedSticker();
          if (!st) return;
          _clipClipboard = { kind: "sticker", item: JSON.parse(JSON.stringify(st)) };
          return;
        }
        if (this.selectedClipIds.length > 0 || this.selectedClipId) {
          const ids = this.selectedClipIds.length > 0 ? this.selectedClipIds : [this.selectedClipId];
          const items = this.clips.filter((c) => ids.includes(c.clip_id));
          if (!items.length) return;
          const anchor = Math.min(...items.map((c) => Number(c.start_sec || 0)));
          _clipClipboard = { kind: "audio", items: JSON.parse(JSON.stringify(items)), anchor };
        }
      },

      pasteClipboardAtPlayhead() {
        if (!_clipClipboard) return;
        const playheadSec = round3(Math.max(0, Number(_live.playSec ?? this.currentTime ?? 0)));
        this.pushUndoSnapshot();
        this.clearTimelineSelection();
        if (_clipClipboard.kind === "subtitles") {
          const addedIds = [];
          for (const src of _clipClipboard.items) {
            const offset = Number(src.start || 0) - Number(_clipClipboard.anchor || 0);
            const dur = Math.max(0.2, Number(src.end || 0) - Number(src.start || 0));
            const clone = JSON.parse(JSON.stringify(src));
            clone.id = makeId("sub");
            clone.start = round3(Math.max(0, playheadSec + offset));
            clone.end = round3(clone.start + dur);
            this.subtitles.push(clone);
            this._resolveSubtitleLaneOverlap(clone);
            addedIds.push(clone.id);
          }
          this.subtitles.sort((a, b) => a.start - b.start);
          if (addedIds.length === 1) this.selectedSubId = addedIds[0];
          else this.selectedSubIds = addedIds;
        } else if (_clipClipboard.kind === "title") {
          const src = _clipClipboard.item;
          const dur = Math.max(0.2, Number(src.end || 0) - Number(src.start || 0));
          const clone = JSON.parse(JSON.stringify(src));
          clone.id = makeId("ttl");
          clone.start = playheadSec;
          clone.end = round3(playheadSec + dur);
          this.titleClips.push(clone);
          this._resolveOverlayLaneOverlap(clone);
          this.selectedTitleId = clone.id;
        } else if (_clipClipboard.kind === "webcode") {
          const src = _clipClipboard.item;
          const dur = Math.max(0.2, Number(src.end || 0) - Number(src.start || 0));
          const clone = JSON.parse(JSON.stringify(src));
          clone.id = makeId("wc");
          clone.start = playheadSec;
          clone.end = round3(playheadSec + dur);
          this.webcodeClips.push(clone);
          this._resolveOverlayLaneOverlap(clone);
          this.selectedWebcodeId = clone.id;
          this.syncWebcodeOverlayFrame();
        } else if (_clipClipboard.kind === "broll") {
          const src = _clipClipboard.item;
          const dur = Math.max(0.2, Number(src.end || 0) - Number(src.start || 0));
          const clone = JSON.parse(JSON.stringify(src));
          clone.id = makeId("br");
          clone.start = playheadSec;
          clone.end = round3(playheadSec + dur);
          this.brollClips.push(clone);
          this.selectedBrollId = clone.id;
          this.syncBrollOverlayFrame();
        } else if (_clipClipboard.kind === "sticker") {
          const src = _clipClipboard.item;
          const dur = Math.max(0.2, Number(src.end || 0) - Number(src.start || 0));
          const clone = JSON.parse(JSON.stringify(src));
          clone.id = makeId("stk");
          clone.start = playheadSec;
          clone.end = round3(playheadSec + dur);
          this.stickerClips.push(clone);
          this._resolveOverlayLaneOverlap(clone);
          this.selectedStickerId = clone.id;
        } else if (_clipClipboard.kind === "audio") {
          const addedIds = [];
          for (const src of _clipClipboard.items) {
            const offset = Number(src.start_sec || 0) - Number(_clipClipboard.anchor || 0);
            const clone = JSON.parse(JSON.stringify(src));
            clone.clip_id = makeId("ac");
            clone.start_sec = round3(Math.max(0, playheadSec + offset));
            if (Array.isArray(clone.keyframes)) {
              clone.keyframes = clone.keyframes.map((k) => ({ ...k, id: makeId("kf") }));
            }
            this.clips.push(clone);
            this._resolveAudioClipLaneOverlap(clone);
            if (clone.duck_enabled) this._applySpeechDuckToClip(clone);
            this._preloadClipAudioBuffer(clone);
            this._ensureClipHiresPeaks(clone);
            addedIds.push(clone.clip_id);
          }
          this.selectedClipId = addedIds[0] || "";
          this.selectedClipIds = addedIds;
          this.renderAllWaveforms();
        }
        this.scheduleAutoSave();
      },

      shortcutSchemaList() {
        return [
          { action: "play_pause", label: "播放 / 暂停", defaultKey: "Space" },
          { action: "shuttle_j", label: "倍速回退", defaultKey: "j" },
          { action: "shuttle_k", label: "暂停播放", defaultKey: "k" },
          { action: "shuttle_l", label: "倍速快进", defaultKey: "l" },
          { action: "tool_select", label: "选择模式", defaultKey: "a" },
          { action: "tool_blade", label: "切割工具", defaultKey: "b" },
          { action: "tool_range", label: "区间选区", defaultKey: "r" },
          { action: "toggle_skim", label: "浏览擦写", defaultKey: "s" },
          { action: "toggle_snap", label: "自动吸附", defaultKey: "n" },
          { action: "range_in", label: "打入点", defaultKey: "i" },
          { action: "range_out", label: "打出点", defaultKey: "o" },
          { action: "range_clear", label: "取消选区", defaultKey: "x" },
          { action: "add_marker", label: "添加标记", defaultKey: "m" },
          { action: "stash_selected", label: "收纳素材夹", defaultKey: "f" },
          { action: "toggle_disable_clip", label: "禁用/启用片段", defaultKey: "v" },
          { action: "tab_ai", label: "AI 工作台", defaultKey: "Ctrl+1" },
          { action: "tab_subtitle", label: "字幕检查器", defaultKey: "Ctrl+2" },
          { action: "tab_title", label: "标题检查器", defaultKey: "Ctrl+3" },
          { action: "tab_clip_text", label: "文本检查器", defaultKey: "Ctrl+4" },
          { action: "tab_clip_transform", label: "变换检查器", defaultKey: "Ctrl+5" },
          { action: "tab_clip_audio", label: "声音检查器", defaultKey: "Ctrl+6" },
          { action: "keyframe_toggle", label: "打关键帧", defaultKey: "Alt+k" },
          { action: "keyframe_prev", label: "上一关键帧", defaultKey: "[" },
          { action: "keyframe_next", label: "下一关键帧", defaultKey: "]" },
          { action: "toggle_duck", label: "人声闪避", defaultKey: "Alt+d" },
          { action: "guide_rulers", label: "显示标尺", defaultKey: "Ctrl+r" },
          { action: "guide_grid", label: "构图网格", defaultKey: "Ctrl+g" },
          { action: "guide_safe", label: "安全区", defaultKey: "Ctrl+t" },
          { action: "reload_video", label: "重载视频帧", defaultKey: "Alt+r" },
          { action: "toggle_stash", label: "展开素材夹", defaultKey: "Ctrl+b" },
          { action: "toggle_follow_playhead", label: "连续滚动", defaultKey: "Alt+Shift+s" },
          { action: "zoom_in_tl", label: "放大时间线", defaultKey: "Alt+=" },
          { action: "zoom_out_tl", label: "缩小时间线", defaultKey: "Alt+-" },
          { action: "fit_timeline", label: "适配全片", defaultKey: "Shift+z" },
        ];
      },

      shortcutCategories() {
        return [
          { id: "all", label: "全部快捷键" },
          { id: "timeline", label: "时间线操作" },
          { id: "subtitle", label: "字幕" },
          { id: "inspector", label: "检查器" },
          { id: "monitor", label: "监视器" },
          { id: "view", label: "视图与窗口" },
        ];
      },

      _bindingToKeyCodes(rawKey, fallbackCodes) {
        const s = String(rawKey || "").trim();
        if (!s) return fallbackCodes || [];
        const parts = s.split("+");
        const out = [];
        for (const p of parts) {
          const low = p.trim().toLowerCase();
          if (low === "ctrl") out.push("Ctrl");
          else if (low === "alt" || low === "opt") out.push("Alt");
          else if (low === "shift") out.push("Shift");
          else if (low === "cmd" || low === "meta") out.push("Meta");
          else if (low === "space") out.push("Space");
          else if (low === "[") out.push("[");
          else if (low === "]") out.push("]");
          else if (low === "=" || low === "+") out.push("=");
          else if (low === "-") out.push("-");
          else out.push(p.trim().toUpperCase());
        }
        return out;
      },

      shortcutCatalog() {
        const b = this.shortcutMapEditMode ? (this.shortcutDraftBindings || this.shortcutBindings || {}) : (this.shortcutBindings || {});
        const scBind = (act, defKey) => b[act] || defKey;
        const fmt = (raw) => this.formatShortcutDisplay(raw);
        return [
          // 时间线操作
          { id: "play_pause", editableAction: "play_pause", category: "timeline", label: "播放 / 暂停", display: fmt(scBind("play_pause", "Space")), keys: this._bindingToKeyCodes(scBind("play_pause", "Space"), ["Space"]) },
          { id: "shuttle_j", editableAction: "shuttle_j", category: "timeline", label: "倍速回退", display: fmt(scBind("shuttle_j", "j")), keys: this._bindingToKeyCodes(scBind("shuttle_j", "j"), ["J"]) },
          { id: "shuttle_k", editableAction: "shuttle_k", category: "timeline", label: "暂停播放", display: fmt(scBind("shuttle_k", "k")), keys: this._bindingToKeyCodes(scBind("shuttle_k", "k"), ["K"]) },
          { id: "shuttle_l", editableAction: "shuttle_l", category: "timeline", label: "倍速快进", display: fmt(scBind("shuttle_l", "l")), keys: this._bindingToKeyCodes(scBind("shuttle_l", "l"), ["L"]) },
          { id: "step_prev", category: "timeline", label: "逐帧预览 (上一帧)", display: "←", keys: ["←"] },
          { id: "step_next", category: "timeline", label: "逐帧预览 (下一帧)", display: "→", keys: ["→"] },
          { id: "tool_select", editableAction: "tool_select", category: "timeline", label: "选择模式", display: fmt(scBind("tool_select", "a")), keys: this._bindingToKeyCodes(scBind("tool_select", "a"), ["A"]) },
          { id: "tool_blade", editableAction: "tool_blade", category: "timeline", label: "切割工具", display: fmt(scBind("tool_blade", "b")), keys: this._bindingToKeyCodes(scBind("tool_blade", "b"), ["B"]) },
          { id: "tool_range", editableAction: "tool_range", category: "timeline", label: "区间选区", display: fmt(scBind("tool_range", "r")), keys: this._bindingToKeyCodes(scBind("tool_range", "r"), ["R"]) },
          { id: "split_playhead", category: "timeline", label: "播放头分割", display: "⌘B", keys: ["Meta", "B"] },
          { id: "range_in", editableAction: "range_in", category: "timeline", label: "打入点", display: fmt(scBind("range_in", "i")), keys: this._bindingToKeyCodes(scBind("range_in", "i"), ["I"]) },
          { id: "range_out", editableAction: "range_out", category: "timeline", label: "打出点", display: fmt(scBind("range_out", "o")), keys: this._bindingToKeyCodes(scBind("range_out", "o"), ["O"]) },
          { id: "range_clear", editableAction: "range_clear", category: "timeline", label: "取消选区", display: fmt(scBind("range_clear", "x")), keys: this._bindingToKeyCodes(scBind("range_clear", "x"), ["X"]) },
          { id: "toggle_skim", editableAction: "toggle_skim", category: "timeline", label: "浏览擦写开关", display: fmt(scBind("toggle_skim", "s")), keys: this._bindingToKeyCodes(scBind("toggle_skim", "s"), ["S"]) },
          { id: "toggle_snap", editableAction: "toggle_snap", category: "timeline", label: "自动吸附开关", display: fmt(scBind("toggle_snap", "n")), keys: this._bindingToKeyCodes(scBind("toggle_snap", "n"), ["N"]) },
          { id: "add_marker", editableAction: "add_marker", category: "timeline", label: "添加标记", display: fmt(scBind("add_marker", "m")), keys: this._bindingToKeyCodes(scBind("add_marker", "m"), ["M"]) },
          { id: "stash_selected", editableAction: "stash_selected", category: "timeline", label: "收纳到素材夹", display: fmt(scBind("stash_selected", "f")), keys: this._bindingToKeyCodes(scBind("stash_selected", "f"), ["F"]) },
          { id: "toggle_disable_clip", editableAction: "toggle_disable_clip", category: "timeline", label: "禁用 / 启用片段", display: fmt(scBind("toggle_disable_clip", "v")), keys: this._bindingToKeyCodes(scBind("toggle_disable_clip", "v"), ["V"]) },
          { id: "option_drag_dup", category: "timeline", label: "拖拽复制片段", display: "⌥ + 拖拽", keys: ["Alt"] },
          { id: "copy_clip", category: "timeline", label: "复制片段", display: "⌘C", keys: ["Meta", "C"] },
          { id: "paste_clip", category: "timeline", label: "粘贴到播放头", display: "⌘V", keys: ["Meta", "V"] },
          { id: "undo", category: "timeline", label: "撤销操作", display: "⌘Z", keys: ["Meta", "Z"] },
          { id: "redo", category: "timeline", label: "重做操作", display: "⇧⌘Z", keys: ["Shift", "Meta", "Z"] },
          { id: "delete_selected", category: "timeline", label: "删除选中片段", display: "Backspace", keys: ["Backspace"] },

          // 字幕操作
          { id: "sub_split_enter", category: "subtitle", label: "字幕断句", display: "Enter", keys: ["Enter"] },
          { id: "sub_merge_backspace", category: "subtitle", label: "合并字幕", display: "Backspace", keys: ["Backspace"] },
          { id: "add_blank_sub", category: "subtitle", label: "插入空白字幕", display: "⌥⇧N", keys: ["Alt", "Shift", "N"] },
          { id: "select_all_subs", category: "subtitle", label: "全选当前轨字幕", display: "⇧⌘A", keys: ["Shift", "Meta", "A"] },
          { id: "export_srt", category: "subtitle", label: "导出 SRT 字幕", display: "⌥⌘S", keys: ["Alt", "Meta", "S"] },

          // 检查器
          { id: "tab_ai", editableAction: "tab_ai", category: "inspector", label: "AI 工作台", display: fmt(scBind("tab_ai", "Ctrl+1")), keys: this._bindingToKeyCodes(scBind("tab_ai", "Ctrl+1"), ["Ctrl", "1"]) },
          { id: "tab_subtitle", editableAction: "tab_subtitle", category: "inspector", label: "字幕检查器", display: fmt(scBind("tab_subtitle", "Ctrl+2")), keys: this._bindingToKeyCodes(scBind("tab_subtitle", "Ctrl+2"), ["Ctrl", "2"]) },
          { id: "tab_title", editableAction: "tab_title", category: "inspector", label: "标题检查器", display: fmt(scBind("tab_title", "Ctrl+3")), keys: this._bindingToKeyCodes(scBind("tab_title", "Ctrl+3"), ["Ctrl", "3"]) },
          { id: "tab_clip_text", editableAction: "tab_clip_text", category: "inspector", label: "文本检查器", display: fmt(scBind("tab_clip_text", "Ctrl+4")), keys: this._bindingToKeyCodes(scBind("tab_clip_text", "Ctrl+4"), ["Ctrl", "4"]) },
          { id: "tab_clip_transform", editableAction: "tab_clip_transform", category: "inspector", label: "变换检查器", display: fmt(scBind("tab_clip_transform", "Ctrl+5")), keys: this._bindingToKeyCodes(scBind("tab_clip_transform", "Ctrl+5"), ["Ctrl", "5"]) },
          { id: "tab_clip_audio", editableAction: "tab_clip_audio", category: "inspector", label: "声音检查器", display: fmt(scBind("tab_clip_audio", "Ctrl+6")), keys: this._bindingToKeyCodes(scBind("tab_clip_audio", "Ctrl+6"), ["Ctrl", "6"]) },
          { id: "keyframe_toggle", editableAction: "keyframe_toggle", category: "inspector", label: "添加/取消关键帧", display: fmt(scBind("keyframe_toggle", "Alt+k")), keys: this._bindingToKeyCodes(scBind("keyframe_toggle", "Alt+k"), ["Alt", "K"]) },
          { id: "keyframe_prev", editableAction: "keyframe_prev", category: "inspector", label: "跳转上一关键帧", display: fmt(scBind("keyframe_prev", "[")), keys: this._bindingToKeyCodes(scBind("keyframe_prev", "["), ["["]) },
          { id: "keyframe_next", editableAction: "keyframe_next", category: "inspector", label: "跳转下一关键帧", display: fmt(scBind("keyframe_next", "]")), keys: this._bindingToKeyCodes(scBind("keyframe_next", "]"), ["]"]) },
          { id: "toggle_duck", editableAction: "toggle_duck", category: "inspector", label: "人声闪避保护开关", display: fmt(scBind("toggle_duck", "Alt+d")), keys: this._bindingToKeyCodes(scBind("toggle_duck", "Alt+d"), ["Alt", "D"]) },

          // 监视器
          { id: "guide_rulers", editableAction: "guide_rulers", category: "monitor", label: "显示标尺", display: fmt(scBind("guide_rulers", "Ctrl+r")), keys: this._bindingToKeyCodes(scBind("guide_rulers", "Ctrl+r"), ["Ctrl", "R"]) },
          { id: "guide_grid", editableAction: "guide_grid", category: "monitor", label: "显示构图网格", display: fmt(scBind("guide_grid", "Ctrl+g")), keys: this._bindingToKeyCodes(scBind("guide_grid", "Ctrl+g"), ["Ctrl", "G"]) },
          { id: "guide_safe", editableAction: "guide_safe", category: "monitor", label: "显示安全区", display: fmt(scBind("guide_safe", "Ctrl+t")), keys: this._bindingToKeyCodes(scBind("guide_safe", "Ctrl+t"), ["Ctrl", "T"]) },
          { id: "reload_video", editableAction: "reload_video", category: "monitor", label: "重载视频帧", display: fmt(scBind("reload_video", "Alt+r")), keys: this._bindingToKeyCodes(scBind("reload_video", "Alt+r"), ["Alt", "R"]) },
          { id: "export_still", category: "monitor", label: "导出当前静帧", display: "⇧⌘P", keys: ["Shift", "Meta", "P"] },

          // 视图与窗口
          { id: "toggle_stash", editableAction: "toggle_stash", category: "view", label: "展开/收起素材夹", display: fmt(scBind("toggle_stash", "Ctrl+b")), keys: this._bindingToKeyCodes(scBind("toggle_stash", "Ctrl+b"), ["Ctrl", "B"]) },
          { id: "fit_timeline", editableAction: "fit_timeline", category: "view", label: "时间线适配全片", display: fmt(scBind("fit_timeline", "Shift+z")), keys: this._bindingToKeyCodes(scBind("fit_timeline", "Shift+z"), ["Shift", "Z"]) },
          { id: "toggle_follow_playhead", editableAction: "toggle_follow_playhead", category: "view", label: "播放连续滚动开关", display: fmt(scBind("toggle_follow_playhead", "Alt+Shift+s")), keys: this._bindingToKeyCodes(scBind("toggle_follow_playhead", "Alt+Shift+s"), ["Alt", "Shift", "S"]) },
          { id: "zoom_in_tl", editableAction: "zoom_in_tl", category: "view", label: "放大时间线", display: fmt(scBind("zoom_in_tl", "Alt+=")), keys: this._bindingToKeyCodes(scBind("zoom_in_tl", "Alt+="), ["Alt", "="]) },
          { id: "zoom_out_tl", editableAction: "zoom_out_tl", category: "view", label: "缩小时间线", display: fmt(scBind("zoom_out_tl", "Alt+-")), keys: this._bindingToKeyCodes(scBind("zoom_out_tl", "Alt+-"), ["Alt", "-"]) },
          { id: "toggle_left_lib", category: "view", label: "收起/展开素材库", display: "⌃⌘1", keys: ["Ctrl", "Meta", "1"] },
          { id: "lib_media", category: "view", label: "切换至资产面板", display: "⌘1", keys: ["Meta", "1"] },
          { id: "lib_audio", category: "view", label: "切换至音频库", display: "⌘2", keys: ["Meta", "2"] },
          { id: "lib_sticker", category: "view", label: "切换至贴图库", display: "⌘3", keys: ["Meta", "3"] },
          { id: "lib_subtitle", category: "view", label: "切换至字幕预设库", display: "⌘4", keys: ["Meta", "4"] },
          { id: "lib_title", category: "view", label: "切换至标题预设库", display: "⌘5", keys: ["Meta", "5"] },
          { id: "lib_webcode", category: "view", label: "切换至 Vibe 面板", display: "⌘6", keys: ["Meta", "6"] },
          { id: "ui_zoom_in", category: "view", label: "放大界面文字与图标", display: "⌘+", keys: ["Meta", "="] },
          { id: "ui_zoom_out", category: "view", label: "缩小界面文字与图标", display: "⌘-", keys: ["Meta", "-"] },
          { id: "ui_zoom_reset", category: "view", label: "重置界面默认大小", display: "⌘0", keys: ["Meta", "0"] },
          { id: "reset_workspace", category: "view", label: "重置工作区布局", display: "⇧⌘R", keys: ["Shift", "Meta", "R"] },
          { id: "open_projects", category: "view", label: "打开项目列表", display: "⇧⌘O", keys: ["Shift", "Meta", "O"] },
          { id: "open_settings", category: "view", label: "打开偏好设置", display: "⌘,", keys: ["Meta", ","] },
          { id: "open_shortcuts", category: "view", label: "打开快捷键面板", display: "⌥⌘K", keys: ["Alt", "Meta", "K"] },
          { id: "export_render", category: "view", label: "导出成片", display: "⌘E", keys: ["Meta", "E"] },
          { id: "export_audio", category: "view", label: "导出音频 / 分轨", display: "⌥⌘E", keys: ["Alt", "Meta", "E"] },
        ];
      },

      filteredShortcutCatalog() {
        const list = this.shortcutCatalog();
        if (this.diagramFilterKey) {
          const fk = String(this.diagramFilterKey).toUpperCase();
          return list.filter((x) => Array.isArray(x.keys) && x.keys.some((k) => String(k).toUpperCase() === fk));
        }
        const cat = this.shortcutModalCategory || "timeline";
        if (cat === "all") return list;
        return list.filter((x) => x.category === cat);
      },

      keyboardRows() {
        return [
          [
            { code: "Esc", label: "Esc", flex: 1.3 },
            { code: "1", label: "1" }, { code: "2", label: "2" }, { code: "3", label: "3" },
            { code: "4", label: "4" }, { code: "5", label: "5" }, { code: "6", label: "6" },
            { code: "7", label: "7" }, { code: "8", label: "8" }, { code: "9", label: "9" },
            { code: "0", label: "0" }, { code: "-", label: "-" }, { code: "=", label: "+" },
            { code: "Backspace", label: "⌫ Backspace", flex: 2.1 },
          ],
          [
            { code: "Tab", label: "Tab", flex: 1.4 },
            { code: "Q", label: "Q" }, { code: "W", label: "W" }, { code: "E", label: "E" },
            { code: "R", label: "R" }, { code: "T", label: "T" }, { code: "Y", label: "Y" },
            { code: "U", label: "U" }, { code: "I", label: "I" }, { code: "O", label: "O" },
            { code: "P", label: "P" }, { code: "[", label: "[" }, { code: "]", label: "]" },
            { code: "\\", label: "\\", flex: 1.4 },
          ],
          [
            { code: "Caps", label: "Caps", flex: 1.75 },
            { code: "A", label: "A" }, { code: "S", label: "S" }, { code: "D", label: "D" },
            { code: "F", label: "F" }, { code: "G", label: "G" }, { code: "H", label: "H" },
            { code: "J", label: "J" }, { code: "K", label: "K" }, { code: "L", label: "L" },
            { code: ";", label: ";" }, { code: "'", label: "'" },
            { code: "Enter", label: "⏎ Enter", flex: 2.2 },
          ],
          [
            { code: "Shift", label: "⇧ Shift", flex: 2.3 },
            { code: "Z", label: "Z" }, { code: "X", label: "X" }, { code: "C", label: "C" },
            { code: "V", label: "V" }, { code: "B", label: "B" }, { code: "N", label: "N" },
            { code: "M", label: "M" }, { code: ",", label: "," }, { code: ".", label: "." },
            { code: "/", label: "/" },
            { code: "Shift", label: "⇧ Shift", flex: 2.3 },
          ],
          [
            { code: "Ctrl", label: "⌃ Control", flex: 1.4 },
            { code: "Alt", label: "⌥ Option", flex: 1.4 },
            { code: "Meta", label: "⌘ Command", flex: 1.7 },
            { code: "Space", label: "Space 空格键", flex: 5.5 },
            { code: "Meta", label: "⌘ Command", flex: 1.7 },
            { code: "←", label: "←", flex: 1.1 },
            { code: "→", label: "→", flex: 1.1 },
          ],
        ];
      },

      selectShortcutForDiagram(sc) {
        if (!sc) return;
        this.selectedShortcutId = sc.id;
      },

      onDiagramKeyClick(code) {
        const up = String(code || "").toUpperCase();
        this.diagramFilterKey = (String(this.diagramFilterKey || "").toUpperCase() === up) ? "" : code;
      },

      isKeyHighlightedOnDiagram(kDef) {
        if (!kDef) return false;
        const c = String(kDef.code || "").toUpperCase();
        if (this.diagramFilterKey && String(this.diagramFilterKey).toUpperCase() === c) return true;
        const cur = this.shortcutCatalog().find((x) => x.id === this.selectedShortcutId);
        return Boolean(cur && Array.isArray(cur.keys) && cur.keys.some((k) => String(k).toUpperCase() === c));
      },

      isKeyBoundInCategory(kDef) {
        if (!kDef) return false;
        const c = String(kDef.code || "").toUpperCase();
        return this.filteredShortcutCatalog().some((x) => Array.isArray(x.keys) && x.keys.some((k) => String(k).toUpperCase() === c));
      },

      _loadShortcutBindings() {
        const defs = {};
        for (const item of this.shortcutSchemaList()) defs[item.action] = item.defaultKey;
        try {
          const raw = localStorage.getItem("paoying_shortcuts_v1");
          if (raw) {
            const parsed = JSON.parse(raw);
            if (parsed && typeof parsed === "object") {
              this.shortcutBindings = { ...defs, ...parsed };
              return;
            }
          }
        } catch (_e) {}
        this.shortcutBindings = defs;
      },

      startShortcutCapture(action) {
        this._shortcutCaptureTarget = "settings";
        this.recordingShortcutAction = action;
      },

      resetDefaultShortcuts() {
        const defs = {};
        for (const item of this.shortcutSchemaList()) defs[item.action] = item.defaultKey;
        this.shortcutBindings = defs;
        this.shortcutDraftBindings = { ...defs };
        this.recordingShortcutAction = "";
        try { localStorage.removeItem("paoying_shortcuts_v1"); } catch (_e) {}
        this.showToast("已恢复全部默认快捷键", "success");
      },

      formatShortcutDisplay(k) {
        const s = String(k || "");
        if (!s) return "";
        if (s === "Space") return "Space";
        if (s.includes("+")) {
          const parts = s.split("+");
          const sym = (p) => (p === "Ctrl" ? "⌃" : (p === "Alt" ? "⌥" : (p === "Shift" ? "⇧" : p.toUpperCase())));
          return parts.map(sym).join("");
        }
        return s.length === 1 ? s.toUpperCase() : s;
      },

      _eventShortcutKey(ev) {
        if (ev.metaKey) return "";
        if (ev.code === "Space" && !ev.ctrlKey && !ev.shiftKey && !ev.altKey) return "Space";
        let k = String(ev.key || "").toLowerCase();
        const code = String(ev.code || "");
        if (code.startsWith("Digit") && (ev.ctrlKey || ev.altKey)) {
          k = code.slice(5);
        } else if (ev.altKey || ev.ctrlKey) {
          if (code.startsWith("Key")) k = code.slice(3).toLowerCase();
          else if (code === "Equal") k = "=";
          else if (code === "Minus") k = "-";
          else if (code === "BracketLeft") k = "[";
          else if (code === "BracketRight") k = "]";
        }
        if (!k || k === "shift" || k === "control" || k === "alt" || k === "meta") return "";
        const mods = [];
        if (ev.ctrlKey) mods.push("Ctrl");
        if (ev.altKey) mods.push("Alt");
        if (ev.shiftKey) mods.push("Shift");
        return mods.length ? [...mods, k].join("+") : k;
      },

      handleKeydown(ev) {
        if (this.recordingShortcutAction) {
          ev.preventDefault();
          ev.stopPropagation();
          if (ev.key === "Escape") {
            this.recordingShortcutAction = "";
            return;
          }
          const recKey = this._eventShortcutKey(ev);
          if (!recKey) return;
          if (this._shortcutCaptureTarget === "map") {
            this.shortcutDraftBindings = { ...(this.shortcutDraftBindings || this.shortcutBindings || {}), [this.recordingShortcutAction]: recKey };
            this.recordingShortcutAction = "";
          } else {
            this.shortcutBindings = { ...this.shortcutBindings, [this.recordingShortcutAction]: recKey };
            try { localStorage.setItem("paoying_shortcuts_v1", JSON.stringify(this.shortcutBindings)); } catch (_e) {}
            this.recordingShortcutAction = "";
            this.showToast(`⌨️ 已更新快捷键为 ${this.formatShortcutDisplay(recKey)}`, "success");
          }
          return;
        }

        if (ev.isComposing || ev.keyCode === 229) return;
        const isTextInput = (el) => {
          if (!el) return false;
          const t = (el.tagName || "").toUpperCase();
          if (t === "TEXTAREA" || t === "SELECT" || el.isContentEditable) return true;
          if (t === "INPUT") {
            const it = String(el.type || "text").toLowerCase();
            return !["range", "checkbox", "radio", "button", "submit", "reset", "color", "file"].includes(it);
          }
          return false;
        };
        if (isTextInput(ev.target) || isTextInput(document.activeElement)) {
          return;
        }
        const tag = (ev.target && ev.target.tagName || "").toUpperCase();
        if (tag === "INPUT" && ev.code === "Space" && !ev.metaKey && !ev.ctrlKey && !ev.altKey) {
          try { ev.target.blur(); } catch (_e) {}
        }

        const lowerKey = String(ev.key || "").toLowerCase();
        const codeStr = String(ev.code || "");

        // Command-modified shortcuts (for both native WKWebView & browser preview parity)
        if (ev.metaKey) {
          if (!ev.ctrlKey && !ev.altKey && !ev.shiftKey && lowerKey === "c") {
            ev.preventDefault(); ev.stopPropagation(); this.copySelectedClip(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && !ev.shiftKey && lowerKey === "v") {
            ev.preventDefault(); ev.stopPropagation(); this.pasteClipboardAtPlayhead(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && lowerKey === "z") {
            ev.preventDefault(); ev.stopPropagation();
            if (ev.shiftKey) this.redo(); else this.undo();
            return;
          }
          if (!ev.ctrlKey && !ev.altKey && !ev.shiftKey && lowerKey === "b") {
            ev.preventDefault(); ev.stopPropagation(); this.splitAtPlayhead(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && (ev.key === "=" || ev.key === "+")) {
            ev.preventDefault(); ev.stopPropagation(); this.adjustUiZoom(0.1); return;
          }
          if (!ev.ctrlKey && !ev.altKey && (ev.key === "-" || ev.key === "_")) {
            ev.preventDefault(); ev.stopPropagation(); this.adjustUiZoom(-0.1); return;
          }
          if (!ev.ctrlKey && !ev.altKey && ev.key === "0") {
            ev.preventDefault(); ev.stopPropagation(); this.resetUiZoom(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && !ev.shiftKey && (ev.key === "," || codeStr === "Comma")) {
            ev.preventDefault(); ev.stopPropagation(); this.openSettingsModal(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && ev.shiftKey && lowerKey === "a") {
            ev.preventDefault(); ev.stopPropagation(); this.selectAllActiveLaneSubtitles(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && ev.shiftKey && lowerKey === "o") {
            ev.preventDefault(); ev.stopPropagation(); this.openProjectsModal(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && ev.shiftKey && lowerKey === "p") {
            ev.preventDefault(); ev.stopPropagation(); this.exportStillFrame(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && ev.shiftKey && lowerKey === "r") {
            ev.preventDefault(); ev.stopPropagation(); this.resetWorkspace(); return;
          }
          if (!ev.ctrlKey && ev.altKey && !ev.shiftKey && (lowerKey === "k" || codeStr === "KeyK")) {
            ev.preventDefault(); ev.stopPropagation(); this.openShortcutsModal(); return;
          }
          if (!ev.ctrlKey && ev.altKey && !ev.shiftKey && (lowerKey === "s" || codeStr === "KeyS")) {
            ev.preventDefault(); ev.stopPropagation(); this.openSrtExportModal(); return;
          }
          if (!ev.ctrlKey && ev.altKey && !ev.shiftKey && (lowerKey === "e" || codeStr === "KeyE")) {
            ev.preventDefault(); ev.stopPropagation(); this.openAudioExportModal(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && !ev.shiftKey && lowerKey === "e") {
            ev.preventDefault(); ev.stopPropagation(); this.openRenderModal(); return;
          }
          if (ev.ctrlKey && !ev.altKey && !ev.shiftKey && codeStr === "Digit1") {
            ev.preventDefault(); ev.stopPropagation(); this.toggleLeftLib(); return;
          }
          if (!ev.ctrlKey && !ev.altKey && !ev.shiftKey && /^Digit[1-6]$/.test(codeStr)) {
            ev.preventDefault(); ev.stopPropagation();
            const libs = ["media", "audio", "sticker_lib", "subtitle_lib", "title_lib", "webcode_lib"];
            this.openLibrary(libs[Number(codeStr.slice(5)) - 1]);
            return;
          }
        }

        if (ev.altKey && ev.shiftKey && !ev.metaKey && !ev.ctrlKey && codeStr === "KeyN") {
          ev.preventDefault(); ev.stopPropagation(); this.addBlankSubtitleAtPlayhead(); return;
        }
        if (ev.key === "ArrowLeft" && !ev.metaKey && !ev.ctrlKey && !ev.altKey) { ev.preventDefault(); ev.stopPropagation(); this.stepFrames(-1); return; }
        if (ev.key === "ArrowRight" && !ev.metaKey && !ev.ctrlKey && !ev.altKey) { ev.preventDefault(); ev.stopPropagation(); this.stepFrames(1); return; }
        if ((ev.key === "Backspace" || ev.key === "Delete") && !ev.metaKey && !ev.ctrlKey && !ev.altKey) { ev.preventDefault(); ev.stopPropagation(); this.deleteSelectedItems(); return; }
        if (ev.key === "Escape") { ev.preventDefault(); ev.stopPropagation(); this.closeLibraryToStudio(); this.stashDrawerOpen = false; this.closeFloatingMenus(); return; }

        if (ev.key === "Alt" && this._dragState) {
          this._applyDragDuplicate(true);
        }
        const pressed = this._eventShortcutKey(ev);
        if (!pressed) return;
        const b = this.shortcutBindings || {};
        const match = (act, defKey) => String(b[act] || defKey).toLowerCase() === pressed.toLowerCase();

        if (match("play_pause", "Space")) { ev.preventDefault(); ev.stopPropagation(); this.togglePlay(); }
        else if (match("shuttle_j", "j")) { ev.preventDefault(); ev.stopPropagation(); this.shuttleJ(); }
        else if (match("shuttle_k", "k")) { ev.preventDefault(); ev.stopPropagation(); this.shuttleK(); }
        else if (match("shuttle_l", "l")) { ev.preventDefault(); ev.stopPropagation(); this.shuttleL(); }
        else if (match("tool_select", "a")) { ev.preventDefault(); ev.stopPropagation(); this.toolMode = "select"; }
        else if (match("tool_blade", "b")) { ev.preventDefault(); ev.stopPropagation(); this.toolMode = "blade"; }
        else if (match("tool_range", "r")) { ev.preventDefault(); ev.stopPropagation(); this.toolMode = "range"; }
        else if (match("toggle_skim", "s")) { ev.preventDefault(); ev.stopPropagation(); this.toggleSkimming(); }
        else if (match("toggle_snap", "n")) { ev.preventDefault(); ev.stopPropagation(); this.snapEnabled = !this.snapEnabled; this.snapGuideSec = null; }
        else if (match("range_in", "i")) { ev.preventDefault(); ev.stopPropagation(); this.setRangeInAtPlayhead(); }
        else if (match("range_out", "o")) { ev.preventDefault(); ev.stopPropagation(); this.setRangeOutAtPlayhead(); }
        else if (match("range_clear", "x")) { ev.preventDefault(); ev.stopPropagation(); this.clearRange(); }
        else if (match("add_marker", "m")) { ev.preventDefault(); ev.stopPropagation(); this.addMarkerAtPlayhead(); }
        else if (match("stash_selected", "f")) { ev.preventDefault(); ev.stopPropagation(); this.stashSelectedClip(); }
        else if (match("toggle_disable_clip", "v")) { ev.preventDefault(); ev.stopPropagation(); this.toggleDisableSelectedClips(); }
        else if (match("tab_ai", "Ctrl+1")) { ev.preventDefault(); ev.stopPropagation(); this.inspectorView = "primary:ai"; }
        else if (match("tab_subtitle", "Ctrl+2")) { ev.preventDefault(); ev.stopPropagation(); this.inspectorView = "primary:subtitle"; }
        else if (match("tab_title", "Ctrl+3")) { ev.preventDefault(); ev.stopPropagation(); this.inspectorView = "primary:title"; }
        else if (match("tab_clip_text", "Ctrl+4")) { ev.preventDefault(); ev.stopPropagation(); this.inspectorView = "clip:text"; }
        else if (match("tab_clip_transform", "Ctrl+5")) { ev.preventDefault(); ev.stopPropagation(); this.inspectorView = "clip:transform"; }
        else if (match("tab_clip_audio", "Ctrl+6")) { ev.preventDefault(); ev.stopPropagation(); this.inspectorView = "clip:audio"; }
        else if (match("keyframe_toggle", "Alt+k")) { ev.preventDefault(); ev.stopPropagation(); this.toggleSmartKeyframeAtPlayhead(); }
        else if (match("keyframe_prev", "[")) { ev.preventDefault(); ev.stopPropagation(); this.jumpSmartKeyframe(-1); }
        else if (match("keyframe_next", "]")) { ev.preventDefault(); ev.stopPropagation(); this.jumpSmartKeyframe(1); }
        else if (match("toggle_duck", "Alt+d")) { ev.preventDefault(); ev.stopPropagation(); this.toggleSelectedClipDuck(); }
        else if (match("guide_rulers", "Ctrl+r")) { ev.preventDefault(); ev.stopPropagation(); this.toggleMonitorGuide("rulers"); }
        else if (match("guide_grid", "Ctrl+g")) { ev.preventDefault(); ev.stopPropagation(); this.toggleMonitorGuide("grid"); }
        else if (match("guide_safe", "Ctrl+t")) { ev.preventDefault(); ev.stopPropagation(); this.toggleMonitorGuide("safe"); }
        else if (match("reload_video", "Alt+r")) { ev.preventDefault(); ev.stopPropagation(); this.recoverVideoElement(true); }
        else if (match("zoom_in_tl", "Alt+=")) { ev.preventDefault(); ev.stopPropagation(); this.zoomTimelineBy(1.25); }
        else if (match("zoom_out_tl", "Alt+-")) { ev.preventDefault(); ev.stopPropagation(); this.zoomTimelineBy(0.8); }
        else if (match("toggle_stash", "Ctrl+b")) { ev.preventDefault(); ev.stopPropagation(); this.toggleBottomDrawer("stash"); }
        else if (match("toggle_follow_playhead", "Alt+Shift+s")) { ev.preventDefault(); ev.stopPropagation(); this.followPlayhead = !this.followPlayhead; }
        else if (match("fit_timeline", "Shift+z")) { ev.preventDefault(); ev.stopPropagation(); this.fitTimelineToWindow(); }
      },

      handleKeyup(ev) {
        if (ev && ev.key === "Alt" && this._dragState && this._dragState.isDuplicate) {
          this._applyDragDuplicate(false);
        }
      },

      formatTime(sec, withDec) {
        const s = Math.max(0, Number(sec || 0));
        const mm = Math.floor(s / 60);
        const rem = s % 60;
        const ss = Math.floor(rem);
        const tenths = Math.floor((rem - ss) * 10);
        const base = String(mm).padStart(2, "0") + ":" + String(ss).padStart(2, "0");
        return withDec ? base + "." + tenths : base;
      },

      _downloadTextFile(filename, content) {
        const blob = new Blob([content], { type: "text/plain;charset=utf-8" });
        const a = document.createElement("a");
        a.href = URL.createObjectURL(blob);
        a.download = filename;
        a.click();
        setTimeout(() => URL.revokeObjectURL(a.href), 1500);
      },
    };
  }

  function round3(v) { return Math.round(Number(v || 0) * 1000) / 1000; }

  window.paoyingApp = paoyingApp;
})();
