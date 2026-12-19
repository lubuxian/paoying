import AppKit
import Foundation
import UniformTypeIdentifiers
import WebKit

final class PaoyingWindow: NSWindow {
    override func noResponder(for eventSelector: Selector) {
        if eventSelector == #selector(NSResponder.keyDown(with:)) {
            return
        }
        super.noResponder(for: eventSelector)
    }
}

final class PaoyingWebView: WKWebView {
    var lastMouseDownEvent: NSEvent?
    var isWebTextEditing: Bool = false
    var hasWebTextSelection: Bool = false

    override func mouseDown(with event: NSEvent) {
        lastMouseDownEvent = event
        super.mouseDown(with: event)
    }

    override func magnify(with event: NSEvent) {
        let loc = convert(event.locationInWindow, from: nil)
        let z = max(0.5, pageZoom)
        let clientX = loc.x / z
        let clientY = (isFlipped ? loc.y : (bounds.height - loc.y)) / z
        let mag = event.magnification
        evaluateJavaScript(
            String(format: "window.paoyingTrackpadPinch && window.paoyingTrackpadPinch(%.5f, %.2f, %.2f)", mag, clientX, clientY),
            completionHandler: nil
        )
    }

    override func performKeyEquivalent(with event: NSEvent) -> Bool {
        if let first = window?.firstResponder, first !== self, first is NSTextView || first is NSTextField {
            return super.performKeyEquivalent(with: event)
        }
        let rawMods = event.modifierFlags.intersection(.deviceIndependentFlagsMask)
        let mods = rawMods.subtracting([.shift, .capsLock, .numericPad, .function])
        let ch = (event.charactersIgnoringModifiers ?? "").lowercased()
        if mods == [.control] && ch == "b" {
            (NSApp.delegate as? PaoyingAppDelegate)?.menuToggleStash(nil)
            return true
        }
        if !isWebTextEditing && mods == [.control] {
            if ch == "r" { (NSApp.delegate as? PaoyingAppDelegate)?.menuMonitorRulers(nil); return true }
            if ch == "g" { (NSApp.delegate as? PaoyingAppDelegate)?.menuMonitorGrid(nil); return true }
            if ch == "t" { (NSApp.delegate as? PaoyingAppDelegate)?.menuMonitorSafe(nil); return true }
            if ch == "1" { (NSApp.delegate as? PaoyingAppDelegate)?.menuTabAi(nil); return true }
            if ch == "2" { (NSApp.delegate as? PaoyingAppDelegate)?.menuTabSub(nil); return true }
            if ch == "3" { (NSApp.delegate as? PaoyingAppDelegate)?.menuTabTitle(nil); return true }
            if ch == "4" { (NSApp.delegate as? PaoyingAppDelegate)?.menuTabClipText(nil); return true }
            if ch == "5" { (NSApp.delegate as? PaoyingAppDelegate)?.menuTabClipTransform(nil); return true }
            if ch == "6" { (NSApp.delegate as? PaoyingAppDelegate)?.menuTabClipAudio(nil); return true }
        }
        if !isWebTextEditing && mods == [.command] {
            if ch == "z" {
                let act = rawMods.contains(.shift) ? "redo" : "undo"
                (NSApp.delegate as? PaoyingAppDelegate)?.dispatchMenuAction(act)
                return true
            } else if ch == "c" && !rawMods.contains(.shift) {
                (NSApp.delegate as? PaoyingAppDelegate)?.dispatchMenuAction("copy_clip")
                return true
            } else if ch == "v" && !rawMods.contains(.shift) {
                (NSApp.delegate as? PaoyingAppDelegate)?.dispatchMenuAction("paste_clip")
                return true
            }
        }
        if mods == [.command] {
            if ch == "=" || ch == "+" {
                (NSApp.delegate as? PaoyingAppDelegate)?.menuZoomInUI(nil)
                return true
            } else if ch == "-" || ch == "_" {
                (NSApp.delegate as? PaoyingAppDelegate)?.menuZoomOutUI(nil)
                return true
            } else if ch == "0" {
                (NSApp.delegate as? PaoyingAppDelegate)?.menuZoomResetUI(nil)
                return true
            }
        }
        return super.performKeyEquivalent(with: event)
    }

    override func willOpenMenu(_ menu: NSMenu, with event: NSEvent) {
        if isWebTextEditing {
            let allowed = Set<String>([
                "WKMenuItemIdentifierCut",
                "WKMenuItemIdentifierCopy",
                "WKMenuItemIdentifierPaste",
                "WKMenuItemIdentifierSelectAll",
                "WKMenuItemIdentifierLookUp",
            ])
            menu.items.removeAll { item in
                guard let ident = item.identifier?.rawValue else { return true }
                return !allowed.contains(ident)
            }
        } else if hasWebTextSelection {
            menu.items.removeAll { item in
                item.identifier?.rawValue != "WKMenuItemIdentifierCopy"
            }
        } else {
            menu.items.removeAll()
        }
        super.willOpenMenu(menu, with: event)
    }
}

final class PaoyingAppDelegate: NSObject, NSApplicationDelegate, WKScriptMessageHandler, WKUIDelegate, WKNavigationDelegate {
    var window: PaoyingWindow!
    var webView: PaoyingWebView!
    var backendProcess: Process?
    let port: Int = Int(ProcessInfo.processInfo.environment["PAOYING_PORT"] ?? "18960") ?? 18960
    var monitorGuideItems: [String: NSMenuItem] = [:]

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.regular)
        setupMainMenu()
        setupMainWindow()
        ensureBackendAndLoad()
        NSApp.activate(ignoringOtherApps: true)
    }

    func applicationWillTerminate(_ notification: Notification) {
        if let proc = backendProcess, proc.isRunning {
            let pid = proc.processIdentifier
            proc.terminate()
            for _ in 0..<12 {
                if !proc.isRunning { break }
                usleep(50_000)
            }
            if proc.isRunning {
                kill(pid, SIGKILL)
            }
        }
    }

    func applicationShouldTerminateAfterLastWindowClosed(_ sender: NSApplication) -> Bool {
        return true
    }

    private func setupMainWindow() {
        let screenRect = NSScreen.main?.visibleFrame ?? NSRect(x: 0, y: 0, width: 1440, height: 900)
        let frame = screenRect

        window = PaoyingWindow(
            contentRect: frame,
            styleMask: [.titled, .closable, .miniaturizable, .resizable, .fullSizeContentView],
            backing: .buffered,
            defer: false
        )
        window.title = "泡影 · AI 智能视频包装工作台"
        window.titleVisibility = .hidden
        window.titlebarAppearsTransparent = true
        window.isMovableByWindowBackground = false
        window.minSize = NSSize(width: 1080, height: 680)
        window.appearance = NSAppearance(named: .darkAqua)
        window.backgroundColor = NSColor(calibratedRed: 0.07, green: 0.08, blue: 0.10, alpha: 1.0)

        let cfg = WKWebViewConfiguration()
        cfg.mediaTypesRequiringUserActionForPlayback = []
        cfg.preferences.setValue(false, forKey: "developerExtrasEnabled")
        let ucc = WKUserContentController()
        ucc.add(self, name: "paoyingNative")
        cfg.userContentController = ucc

        webView = PaoyingWebView(frame: window.contentView!.bounds, configuration: cfg)
        webView.autoresizingMask = [.width, .height]
        webView.uiDelegate = self
        webView.navigationDelegate = self
        webView.setValue(false, forKey: "drawsBackground")
        window.contentView?.wantsLayer = true
        let savedZoom = UserDefaults.standard.object(forKey: "paoying_ui_zoom") as? Double ?? 1.0
        webView.pageZoom = CGFloat(min(1.50, max(0.85, savedZoom)))

        let splashHTML = """
        <!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8"><style>
        *{box-sizing:border-box}
        body{margin:0;height:100vh;display:flex;flex-direction:column;align-items:center;justify-content:center;
        background:radial-gradient(circle at 50% 44%, #151b26 0%, #0b0e14 68%, #07090d 100%);
        color:#e2e8f0;font-family:-apple-system,"PingFang SC",sans-serif;overflow:hidden;}
        .logo-box{position:relative;width:min(46vh,360px);height:min(46vh,360px);border-radius:24%;overflow:hidden;
        box-shadow:0 28px 80px rgba(0,0,0,0.72),0 0 64px rgba(56,189,248,0.16);}
        .logo-box svg{width:100%;height:100%;display:block;}
        .stroke-draw{stroke-dasharray:520;stroke-dashoffset:520;animation:drawStroke 1.15s cubic-bezier(.19,1,.22,1) forwards;}
        .prism-fill{opacity:0;animation:fadeIn 0.55s ease-out 0.45s forwards;}
        .sweep-sheen{position:absolute;inset:-40%;width:55%;background:linear-gradient(108deg,transparent 0%,rgba(255,255,255,0.06) 35%,rgba(255,255,255,0.42) 50%,rgba(56,189,248,0.16) 62%,transparent 100%);transform:translateX(-180%) skewX(-18deg);animation:sweepLight 1.35s cubic-bezier(.16,1,.3,1) 0.28s forwards;pointer-events:none;}
        .brand{margin-top:26px;font-size:28px;font-weight:700;letter-spacing:0.24em;color:#f1f5f9;opacity:0;transform:translateY(6px);animation:riseIn 0.6s ease-out 0.3s forwards;}
        .slogan{margin-top:16px;font-size:clamp(32px,4.4vw,52px);font-weight:800;letter-spacing:0.28em;background:linear-gradient(90deg,#e2e8f0,#ffffff,#fb923c);-webkit-background-clip:text;color:transparent;text-shadow:0 6px 32px rgba(251,146,60,0.28);opacity:0;transform:translateY(6px);animation:riseIn 0.65s ease-out 0.55s forwards;}
        .sub{margin-top:20px;font-size:13px;letter-spacing:0.14em;color:#64748b;}
        @keyframes drawStroke{to{stroke-dashoffset:0;}}
        @keyframes fadeIn{to{opacity:1;}}
        @keyframes sweepLight{to{transform:translateX(340%) skewX(-18deg);}}
        @keyframes riseIn{to{opacity:1;transform:translateY(0);}}
        </style></head><body>
        <div class="logo-box">
          <svg viewBox="0 0 256 256" fill="none">
            <rect x="12" y="12" width="232" height="232" rx="54" fill="#0d1119" stroke="rgba(255,255,255,0.18)" stroke-width="2"/>
            <circle cx="128" cy="128" r="72" class="stroke-draw" stroke="#e2e8f0" stroke-width="7.5" stroke-opacity="0.92"/>
            <circle cx="64" cy="128" r="21" class="stroke-draw" fill="#090c12" stroke="#e2e8f0" stroke-width="3.2"/>
            <circle cx="64" cy="128" r="12" class="prism-fill" fill="none" stroke="#38bdf8" stroke-width="2"/>
            <g class="prism-fill" transform="translate(192 128)">
              <circle cx="0" cy="0" r="21" fill="#0d1118" stroke="#e2e8f0" stroke-width="3.2"/>
              <circle cx="0" cy="-10.5" r="3.4" fill="#fb923c"/><circle cx="10" cy="-3.2" r="3.4" fill="#cbd5e1"/><circle cx="6.2" cy="8.5" r="3.4" fill="#cbd5e1"/><circle cx="-6.2" cy="8.5" r="3.4" fill="#cbd5e1"/><circle cx="-10" cy="-3.2" r="3.4" fill="#cbd5e1"/><circle cx="0" cy="0" r="3.2" fill="#f8fafc"/>
            </g>
            <path d="M128 84 L152 128 L128 172 L104 128 Z" class="stroke-draw" stroke="#38bdf8" stroke-width="3.5" fill="#0b101b" fill-opacity="0.72" stroke-linejoin="round"/>
            <path d="M128 96 L142 128 L128 160 L114 128 Z" class="prism-fill" fill="#fb923c" fill-opacity="0.75"/>
            <line x1="90" y1="128" x2="166" y2="128" class="prism-fill" stroke="#f8fafc" stroke-width="2"/>
          </svg>
          <div class="sweep-sheen"></div>
        </div>
        <div class="brand">泡影 · PAOYING</div>
        <div class="slogan">AI 时代的古法</div>
        <div class="sub">正在唤醒本地引擎...</div>
        </body></html>
        """
        webView.loadHTMLString(splashHTML, baseURL: nil)

        window.contentView?.addSubview(webView)
        window.setFrame(screenRect, display: true)
        window.makeKeyAndOrderFront(nil)
    }

    private func pythonHasModules(_ pyPath: String, modules: [String]) -> Bool {
        let modList = modules.map { "'\($0)'" }.joined(separator: ",")
        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: pyPath)
        proc.arguments = ["-c", "import importlib.util, sys; sys.exit(0 if all(importlib.util.find_spec(m) for m in (\(modList))) else 1)"]
        proc.standardOutput = FileHandle.nullDevice
        proc.standardError = FileHandle.nullDevice
        do {
            try proc.run()
            proc.waitUntilExit()
            return proc.terminationStatus == 0
        } catch {
            return false
        }
    }

    private func findPythonBinary() -> String? {
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let candidates = [
            ProcessInfo.processInfo.environment["PAOYING_PYTHON"] ?? "",
            "\(home)/.paoying/.venv/bin/python",
            "\(home)/.cosmos-mediavault/.venv/bin/python",
            "/opt/homebrew/bin/python3.11",
            "/opt/homebrew/bin/python3.12",
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            "/usr/bin/python3"
        ]
        for c in candidates where !c.isEmpty {
            if FileManager.default.isExecutableFile(atPath: c) &&
                pythonHasModules(c, modules: ["fastapi", "uvicorn", "httpx", "PIL", "numpy"]) {
                return c
            }
        }
        return nil
    }

    private func findRequirementsPath() -> String? {
        if let resURL = Bundle.main.resourceURL {
            let bundled = resURL.appendingPathComponent("payload/requirements.txt").path
            if FileManager.default.fileExists(atPath: bundled) {
                return bundled
            }
        }
        let appDir = findAppDirectory()
        let cand = URL(fileURLWithPath: appDir).deletingLastPathComponent().appendingPathComponent("requirements.txt").path
        return FileManager.default.fileExists(atPath: cand) ? cand : nil
    }

    private func offerFirstTimeBootstrap() {
        let alert = NSAlert()
        alert.alertStyle = .informational
        alert.messageText = "欢迎使用「泡影 · AI 智能视频包装工作台」"
        alert.informativeText = "检测到本机尚未初始化独立 Python 运行环境或核心依赖。\n\n点击「一键安装并启动」将在个人目录 (~/.paoying/.venv) 自动配置所有组件与静态 FFmpeg（海外官方源优先，超时自动切换国内镜像），不会影响系统其他软件。\n\n配置完成后将自动重新打开泡影桌面端。"
        alert.addButton(withTitle: "一键安装并启动")
        alert.addButton(withTitle: "取消")
        let resp = alert.runModal()
        guard resp == .alertFirstButtonReturn else {
            NSApp.terminate(nil)
            return
        }

        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let logDir = "\(home)/.paoying/logs"
        try? FileManager.default.createDirectory(atPath: logDir, withIntermediateDirectories: true)
        let setupScript = "\(logDir)/first_time_setup.command"
        let appBundlePath = Bundle.main.bundlePath
        let reqPath = findRequirementsPath() ?? ""

        let scriptContent = """
        #!/usr/bin/env bash
        set -euo pipefail

        PAOYING_HOME="$HOME/.paoying"
        VENV_DIR="$PAOYING_HOME/.venv"
        BIN_DIR="$PAOYING_HOME/bin"
        APP_BUNDLE_DIR="\(appBundlePath)"
        REQ_FILE="\(reqPath)"
        mkdir -p "$PAOYING_HOME" "$BIN_DIR" "$PAOYING_HOME/logs"
        export PATH="$BIN_DIR:$PAOYING_HOME/python/bin:/opt/homebrew/bin:/usr/local/bin:/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

        echo "============================================================"
        echo "  泡影 (Paoying) · 首次运行环境一键初始化"
        echo "  安装位置: $PAOYING_HOME"
        echo "============================================================"

        find_python310_plus() {
          local cand
          for cand in \\
            "$PAOYING_HOME/python/bin/python3" \\
            "/opt/homebrew/bin/python3.11" \\
            "/opt/homebrew/bin/python3.12" \\
            "/opt/homebrew/bin/python3.13" \\
            "/usr/local/bin/python3.11" \\
            "/usr/local/bin/python3.12" \\
            "/Library/Frameworks/Python.framework/Versions/3.11/bin/python3" \\
            "/Library/Frameworks/Python.framework/Versions/3.12/bin/python3" \\
            "$(command -v python3 2>/dev/null || true)"; do
            if [ -n "$cand" ] && [ -x "$cand" ]; then
              if "$cand" -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >/dev/null 2>&1; then
                echo "$cand"
                return 0
              fi
            fi
          done
          return 1
        }

        BASE_PY="$(find_python310_plus || true)"
        if [ -z "$BASE_PY" ]; then
          echo ""
          echo "==> [1/3] 未发现 Python 3.10+，正在下载独立便携 Python 3.11..."
          ARCH="$(uname -m)"
          if [ "$ARCH" = "arm64" ]; then
            PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20250212/cpython-3.11.11+20250212-aarch64-apple-darwin-install_only_stripped.tar.gz"
          else
            PBS_URL="https://github.com/astral-sh/python-build-standalone/releases/download/20250212/cpython-3.11.11+20250212-x86_64-apple-darwin-install_only_stripped.tar.gz"
          fi
          PBS_TAR="/tmp/paoying_py311_$$.tar.gz"
          if ! curl -fL --connect-timeout 15 --max-time 240 -o "$PBS_TAR" "$PBS_URL"; then
            echo "    官方源连接受限，切换国内镜像源下载 Python 3.11..."
            curl -fL --connect-timeout 15 --max-time 300 -o "$PBS_TAR" "https://ghfast.top/$PBS_URL"
          fi
          rm -rf "$PAOYING_HOME/python"
          tar -xzf "$PBS_TAR" -C "$PAOYING_HOME"
          rm -f "$PBS_TAR"
          BASE_PY="$PAOYING_HOME/python/bin/python3"
        fi
        echo "    使用 Python: $BASE_PY ($("$BASE_PY" --version 2>&1))"

        echo ""
        echo "==> [2/3] 创建隔离虚拟环境并安装泡影核心依赖（官方 PyPI 优先，超时切换清华镜像）..."
        if [ ! -x "$VENV_DIR/bin/python" ]; then
          "$BASE_PY" -m venv "$VENV_DIR"
        fi
        PY_BIN="$VENV_DIR/bin/python"
        "$PY_BIN" -m pip install --upgrade pip --timeout 20 --retries 1 >/dev/null 2>&1 || true

        if [ -n "$REQ_FILE" ] && [ -f "$REQ_FILE" ]; then
          if ! "$PY_BIN" -m pip install --timeout 30 --retries 1 -r "$REQ_FILE"; then
            echo "    官方 PyPI 连接较慢或受限，切换清华镜像源..."
            "$PY_BIN" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60 -r "$REQ_FILE"
          fi
        else
          PKGS=(fastapi uvicorn httptools httpx pillow numpy python-multipart faster-whisper)
          if [ "$(uname -m)" = "arm64" ]; then
            PKGS+=(uvloop mlx-whisper)
          fi
          if ! "$PY_BIN" -m pip install --timeout 30 --retries 1 "${PKGS[@]}"; then
            echo "    官方 PyPI 连接较慢或受限，切换清华镜像源..."
            "$PY_BIN" -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple --timeout 60 "${PKGS[@]}"
          fi
        fi

        echo ""
        echo "==> [3/3] 检查 FFmpeg / FFprobe（免 Homebrew · 三源冗余）..."
        FF_ARCH="amd64"
        GH_ARCH="x64"
        if [ "$(uname -m)" = "arm64" ]; then
          FF_ARCH="arm64"
          GH_ARCH="arm64"
        fi

        find_valid_media_tool() {
          local tool="$1"
          local dir
          for dir in "$BIN_DIR" "/opt/homebrew/bin" "/usr/local/bin" "/usr/bin" "/bin"; do
            if [ -x "$dir/$tool" ] && "$dir/$tool" -version >/dev/null 2>&1; then
              echo "$dir/$tool"
              return 0
            fi
          done
          return 1
        }

        if ! find_valid_media_tool ffmpeg >/dev/null 2>&1 || ! find_valid_media_tool ffprobe >/dev/null 2>&1; then
          if command -v brew >/dev/null 2>&1; then
            echo "    检测到 Homebrew，正在尝试 brew install ffmpeg..."
            brew install ffmpeg || true
          fi
        fi

        for tool in ffmpeg ffprobe; do
          if find_valid_media_tool "$tool" >/dev/null 2>&1; then
            continue
          fi
          TOOL_OK=0
          FF_ZIP="/tmp/paoying_${tool}_$$.zip"
          FF_UNPACK="/tmp/paoying_${tool}_unpack_$$"
          rm -rf "$FF_UNPACK" "$FF_ZIP"
          mkdir -p "$FF_UNPACK"
          if curl -fL --connect-timeout 15 --max-time 180 -o "$FF_ZIP" "https://ffmpeg.martin-riedl.de/redirect/latest/macos/${FF_ARCH}/snapshot/${tool}.zip"; then
            unzip -o -q "$FF_ZIP" -d "$FF_UNPACK" || true
            FOUND_BIN="$(find "$FF_UNPACK" -type f -name "$tool" | head -n 1 || true)"
            if [ -n "$FOUND_BIN" ]; then
              mv -f "$FOUND_BIN" "$BIN_DIR/$tool"
              chmod +x "$BIN_DIR/$tool"
              xattr -dr com.apple.quarantine "$BIN_DIR/$tool" >/dev/null 2>&1 || true
              codesign --force --sign - "$BIN_DIR/$tool" >/dev/null 2>&1 || true
              if "$BIN_DIR/$tool" -version >/dev/null 2>&1; then TOOL_OK=1; fi
            fi
          fi
          rm -rf "$FF_ZIP" "$FF_UNPACK"

          if [ "$TOOL_OK" -eq 0 ]; then
            if curl -fL --connect-timeout 15 --max-time 180 -o "$BIN_DIR/$tool" "https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/${tool}-darwin-${GH_ARCH}"; then
              chmod +x "$BIN_DIR/$tool"
              xattr -dr com.apple.quarantine "$BIN_DIR/$tool" >/dev/null 2>&1 || true
              codesign --force --sign - "$BIN_DIR/$tool" >/dev/null 2>&1 || true
              if "$BIN_DIR/$tool" -version >/dev/null 2>&1; then TOOL_OK=1; fi
            fi
          fi

          if [ "$TOOL_OK" -eq 0 ]; then
            if curl -fL --connect-timeout 15 --max-time 240 -o "$BIN_DIR/$tool" "https://gh-proxy.com/https://github.com/eugeneware/ffmpeg-static/releases/download/b6.1.1/${tool}-darwin-${GH_ARCH}"; then
              chmod +x "$BIN_DIR/$tool"
              xattr -dr com.apple.quarantine "$BIN_DIR/$tool" >/dev/null 2>&1 || true
              codesign --force --sign - "$BIN_DIR/$tool" >/dev/null 2>&1 || true
              if "$BIN_DIR/$tool" -version >/dev/null 2>&1; then TOOL_OK=1; fi
            fi
          fi

          if [ "$TOOL_OK" -eq 0 ]; then
            rm -f "$BIN_DIR/$tool"
            echo "    ⚠️ 未能自动安装 $tool，请稍后手动安装 Homebrew 与 ffmpeg。"
          fi
        done

        echo ""
        echo "✅ 环境初始化完成！正在启动泡影桌面端..."
        if [ -d "$APP_BUNDLE_DIR" ]; then
          open -a "$APP_BUNDLE_DIR"
        fi
        echo "您可以关闭此终端窗口。"
        """

        do {
            try scriptContent.write(toFile: setupScript, atomically: true, encoding: .utf8)
            try FileManager.default.setAttributes([.posixPermissions: 0o755], ofItemAtPath: setupScript)
            let opener = Process()
            opener.executableURL = URL(fileURLWithPath: "/usr/bin/open")
            opener.arguments = ["-a", "Terminal", setupScript]
            try opener.run()
        } catch {
            let errAlert = NSAlert()
            errAlert.alertStyle = .critical
            errAlert.messageText = "无法启动初始化脚本"
            errAlert.informativeText = error.localizedDescription
            errAlert.runModal()
        }
        NSApp.terminate(nil)
    }

    private func findAppDirectory() -> String {
        if let resURL = Bundle.main.resourceURL {
            let bundled = resURL.appendingPathComponent("payload/app").path
            if FileManager.default.fileExists(atPath: "\(bundled)/main.py") {
                return bundled
            }
        }
        let exeURL = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
        var cur = exeURL.deletingLastPathComponent()
        for _ in 0..<6 {
            let cand = cur.appendingPathComponent("app/main.py").path
            if FileManager.default.fileExists(atPath: cand) {
                return cur.appendingPathComponent("app").path
            }
            cur = cur.deletingLastPathComponent()
        }
        return FileManager.default.currentDirectoryPath + "/app"
    }

    private func isBackendAlive(completion: @escaping (Bool) -> Void) {
        guard let url = URL(string: "http://127.0.0.1:\(port)/api/health") else {
            completion(false)
            return
        }
        var req = URLRequest(url: url)
        req.timeoutInterval = 0.7
        URLSession.shared.dataTask(with: req) { _, resp, _ in
            let code = (resp as? HTTPURLResponse)?.statusCode ?? 0
            DispatchQueue.main.async { completion(code == 200) }
        }.resume()
    }

    private func ensureBackendAndLoad() {
        isBackendAlive { [weak self] alive in
            guard let self = self else { return }
            if alive {
                self.loadMainWorkspace()
                return
            }
            guard let py = self.findPythonBinary() else {
                self.offerFirstTimeBootstrap()
                return
            }
            self.startBackendProcess(pythonPath: py)
            self.pollBackendUntilReady(attemptsLeft: 40)
        }
    }

    private func startBackendProcess(pythonPath py: String) {
        let appDir = findAppDirectory()
        let home = FileManager.default.homeDirectoryForCurrentUser.path
        let logDir = "\(home)/.paoying/logs"
        try? FileManager.default.createDirectory(atPath: logDir, withIntermediateDirectories: true)

        let proc = Process()
        proc.executableURL = URL(fileURLWithPath: py)
        var args = ["-B", "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", "\(port)"]
        if pythonHasModules(py, modules: ["uvloop", "httptools"]) {
            args.append(contentsOf: ["--loop", "uvloop", "--http", "httptools"])
        }
        proc.arguments = args
        proc.currentDirectoryURL = URL(fileURLWithPath: appDir)

        var env = ProcessInfo.processInfo.environment
        let extraPath = "/opt/homebrew/bin:/usr/local/bin:\(home)/.paoying/bin:\(home)/.cosmos-mediavault/bin"
        env["PATH"] = extraPath + ":" + (env["PATH"] ?? "/usr/bin:/bin")
        env["PYTHONPATH"] = appDir
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONUNBUFFERED"] = "1"
        env["PAOYING_APP_BUNDLE_PATH"] = Bundle.main.bundlePath
        proc.environment = env

        let logFile = "\(logDir)/backend.log"
        FileManager.default.createFile(atPath: logFile, contents: nil)
        if let fh = FileHandle(forWritingAtPath: logFile) {
            proc.standardOutput = fh
            proc.standardError = fh
        }

        do {
            try proc.run()
            self.backendProcess = proc
        } catch {
            let alert = NSAlert()
            alert.messageText = "无法启动泡影本地引擎"
            alert.informativeText = "Python: \(py)\nAppDir: \(appDir)\n错误: \(error.localizedDescription)"
            alert.runModal()
        }
    }

    private func pollBackendUntilReady(attemptsLeft: Int) {
        if attemptsLeft <= 0 {
            let alert = NSAlert()
            alert.messageText = "泡影后台服务启动超时"
            alert.informativeText = "请检查 ~/.paoying/logs/backend.log 日志。"
            alert.runModal()
            return
        }
        isBackendAlive { [weak self] alive in
            guard let self = self else { return }
            if alive {
                self.loadMainWorkspace()
            } else {
                DispatchQueue.main.asyncAfter(deadline: .now() + 0.25) {
                    self.pollBackendUntilReady(attemptsLeft: attemptsLeft - 1)
                }
            }
        }
    }

    private func loadMainWorkspace() {
        let cacheTypes: Set<String> = [WKWebsiteDataTypeDiskCache, WKWebsiteDataTypeMemoryCache]
        WKWebsiteDataStore.default().removeData(ofTypes: cacheTypes, modifiedSince: .distantPast) { [weak self] in
            guard let self = self, let url = URL(string: "http://127.0.0.1:\(self.port)/") else { return }
            let req = URLRequest(url: url, cachePolicy: .reloadIgnoringLocalAndRemoteCacheData, timeoutInterval: 15)
            self.webView.load(req)
        }
    }

    // MARK: - Native Menu Bar -> JS & External Links Bridge
    func dispatchMenuAction(_ action: String) {
        let escaped = action.replacingOccurrences(of: "'", with: "\\'")
        webView?.evaluateJavaScript("window.paoyingMenuAction && window.paoyingMenuAction('\(escaped)')")
    }

    @objc func menuNewProject(_ sender: Any?) { dispatchMenuAction("new_project") }
    @objc func menuOpenProjects(_ sender: Any?) { dispatchMenuAction("open_projects") }
    @objc func menuImportVideo(_ sender: Any?) { dispatchMenuAction("import_video") }
    @objc func menuImportScript(_ sender: Any?) { dispatchMenuAction("import_script") }
    @objc func menuImportProjectAudio(_ sender: Any?) { dispatchMenuAction("import_project_audio") }
    @objc func menuImportSrt(_ sender: Any?) { dispatchMenuAction("import_srt") }
    @objc func menuExportSrt(_ sender: Any?) { dispatchMenuAction("export_srt") }
    @objc func menuExportFcpxml(_ sender: Any?) { dispatchMenuAction("export_fcpxml") }
    @objc func menuExportRender(_ sender: Any?) { dispatchMenuAction("export_render") }
    @objc func menuExportStill(_ sender: Any?) { dispatchMenuAction("export_still") }
    @objc func menuExportAudio(_ sender: Any?) { dispatchMenuAction("export_audio") }
    @objc func menuDeleteSelected(_ sender: Any?) { dispatchMenuAction("delete_selected") }
    @objc func menuSelectAllSubs(_ sender: Any?) { dispatchMenuAction("select_all_subs") }
    @objc func menuSplitPlayhead(_ sender: Any?) { dispatchMenuAction("split_playhead") }
    @objc func menuAddBlankSub(_ sender: Any?) { dispatchMenuAction("add_blank_sub") }
    @objc func menuAddMarker(_ sender: Any?) { dispatchMenuAction("add_marker") }
    @objc func menuStashSelected(_ sender: Any?) { dispatchMenuAction("stash_selected") }
    @objc func menuToolSelect(_ sender: Any?) { dispatchMenuAction("tool:select") }
    @objc func menuToolBlade(_ sender: Any?) { dispatchMenuAction("tool:blade") }
    @objc func menuToolRange(_ sender: Any?) { dispatchMenuAction("tool:range") }
    @objc func menuToggleLeftLib(_ sender: Any?) { dispatchMenuAction("toggle_left_lib") }
    @objc func menuLibMedia(_ sender: Any?) { dispatchMenuAction("lib:media") }
    @objc func menuLibAudio(_ sender: Any?) { dispatchMenuAction("lib:audio") }
    @objc func menuLibVideo(_ sender: Any?) { dispatchMenuAction("lib:sticker_lib") }
    @objc func menuLibSubtitle(_ sender: Any?) { dispatchMenuAction("lib:subtitle_lib") }
    @objc func menuLibTitle(_ sender: Any?) { dispatchMenuAction("lib:title_lib") }
    @objc func menuLibWebcode(_ sender: Any?) { dispatchMenuAction("lib:webcode_lib") }
    @objc func menuPlayPause(_ sender: Any?) { dispatchMenuAction("play_pause") }
    @objc func menuShuttleJ(_ sender: Any?) { dispatchMenuAction("shuttle_j") }
    @objc func menuShuttleK(_ sender: Any?) { dispatchMenuAction("shuttle_k") }
    @objc func menuShuttleL(_ sender: Any?) { dispatchMenuAction("shuttle_l") }
    @objc func menuStepPrev(_ sender: Any?) { dispatchMenuAction("step_prev") }
    @objc func menuStepNext(_ sender: Any?) { dispatchMenuAction("step_next") }
    @objc func menuSeekStart(_ sender: Any?) { dispatchMenuAction("seek_start") }
    @objc func menuRangeIn(_ sender: Any?) { dispatchMenuAction("range_in") }
    @objc func menuRangeOut(_ sender: Any?) { dispatchMenuAction("range_out") }
    @objc func menuRangeClear(_ sender: Any?) { dispatchMenuAction("range_clear") }
    @objc func menuToggleSkim(_ sender: Any?) { dispatchMenuAction("toggle_skim") }
    @objc func menuToggleSnap(_ sender: Any?) { dispatchMenuAction("toggle_snap") }
    @objc func menuToggleFollow(_ sender: Any?) { dispatchMenuAction("toggle_follow") }
    @objc func menuFitTimeline(_ sender: Any?) { dispatchMenuAction("fit_timeline") }
    @objc func menuZoomInTimeline(_ sender: Any?) { dispatchMenuAction("zoom_in_tl") }
    @objc func menuZoomOutTimeline(_ sender: Any?) { dispatchMenuAction("zoom_out_tl") }
    @objc func menuToggleTheme(_ sender: Any?) { dispatchMenuAction("toggle_theme") }
    @objc func menuToggleFocusLine(_ sender: Any?) { dispatchMenuAction("toggle_focus_line") }
    @objc func menuToggleStash(_ sender: Any?) { dispatchMenuAction("toggle_stash") }
    @objc func menuOpenSettings(_ sender: Any?) { dispatchMenuAction("open_settings") }
    @objc func menuOpenShortcuts(_ sender: Any?) { dispatchMenuAction("open_shortcuts") }
    @objc func menuOpenAbout(_ sender: Any?) { dispatchMenuAction("open_about") }
    @objc func menuCheckUpdate(_ sender: Any?) { dispatchMenuAction("check_update") }
    @objc func menuOpenGithub(_ sender: Any?) {
        if let u = URL(string: "https://github.com/lubuxian/paoying") { NSWorkspace.shared.open(u) }
    }
    @objc func menuOpenYoutube(_ sender: Any?) {
        if let u = URL(string: "https://www.youtube.com/@cosmosfilm%E8%99%9A%E7%A9%BA%E5%85%89%E5%BD%B1") { NSWorkspace.shared.open(u) }
    }
    @objc func menuOpenBilibili(_ sender: Any?) {
        if let u = URL(string: "https://space.bilibili.com/327974408") { NSWorkspace.shared.open(u) }
    }
    @objc func menuOpenEdu(_ sender: Any?) {
        if let u = URL(string: "https://edu.cosmos-film.com") { NSWorkspace.shared.open(u) }
    }
    @objc func menuMonitorModeStd(_ sender: Any?) { dispatchMenuAction("monitor_mode:standard") }
    @objc func menuMonitorModeFloat(_ sender: Any?) { dispatchMenuAction("monitor_mode:float") }
    @objc func menuMonitorModeVert(_ sender: Any?) { dispatchMenuAction("monitor_mode:vertical") }
    @objc func menuMonitorRulers(_ sender: Any?) { dispatchMenuAction("monitor_guide:rulers") }
    @objc func menuMonitorGrid(_ sender: Any?) { dispatchMenuAction("monitor_guide:grid") }
    @objc func menuMonitorSafe(_ sender: Any?) { dispatchMenuAction("monitor_guide:safe") }
    @objc func menuClearMonitorGuides(_ sender: Any?) { dispatchMenuAction("clear_monitor_guides") }
    @objc func menuReloadVideo(_ sender: Any?) { dispatchMenuAction("reload_video") }
    @objc func menuTabAi(_ sender: Any?) { dispatchMenuAction("tab:primary:ai") }
    @objc func menuTabSub(_ sender: Any?) { dispatchMenuAction("tab:primary:subtitle") }
    @objc func menuTabTitle(_ sender: Any?) { dispatchMenuAction("tab:primary:title") }
    @objc func menuTabClipText(_ sender: Any?) { dispatchMenuAction("tab:clip:text") }
    @objc func menuTabClipTransform(_ sender: Any?) { dispatchMenuAction("tab:clip:transform") }
    @objc func menuTabClipAudio(_ sender: Any?) { dispatchMenuAction("tab:clip:audio") }
    @objc func menuResetWorkspace(_ sender: Any?) { dispatchMenuAction("reset_workspace") }

    private func currentUiZoom() -> CGFloat {
        if let wv = webView { return wv.pageZoom }
        let saved = UserDefaults.standard.object(forKey: "paoying_ui_zoom") as? Double ?? 1.0
        return CGFloat(min(1.50, max(0.85, saved)))
    }

    @discardableResult
    private func setUiZoom(_ target: CGFloat, notifyJs: Bool = true) -> CGFloat {
        let clamped = (min(1.50, max(0.85, target)) * 100).rounded() / 100.0
        UserDefaults.standard.set(Double(clamped), forKey: "paoying_ui_zoom")
        webView?.pageZoom = clamped
        if notifyJs {
            let pct = Int((clamped * 100).rounded())
            webView?.evaluateJavaScript("window.paoyingUiZoomChanged && window.paoyingUiZoomChanged(\(pct))", completionHandler: nil)
        }
        return clamped
    }

    @objc func menuZoomInUI(_ sender: Any?) { _ = setUiZoom(currentUiZoom() + 0.10) }
    @objc func menuZoomOutUI(_ sender: Any?) { _ = setUiZoom(currentUiZoom() - 0.10) }
    @objc func menuZoomResetUI(_ sender: Any?) { _ = setUiZoom(1.0) }

    private func setupMainMenu() {
        let mainMenu = NSMenu()

        // 1. App Menu (泡影)
        let appItem = NSMenuItem()
        mainMenu.addItem(appItem)
        let appMenu = NSMenu()
        appMenu.addItem(withTitle: "关于 泡影", action: #selector(menuOpenAbout(_:)), keyEquivalent: "")
        appMenu.addItem(withTitle: "检查更新...", action: #selector(menuCheckUpdate(_:)), keyEquivalent: "")
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "偏好设置...", action: #selector(menuOpenSettings(_:)), keyEquivalent: ",")
        let scMenuItem = appMenu.addItem(withTitle: "快捷键面板...", action: #selector(menuOpenShortcuts(_:)), keyEquivalent: "k")
        scMenuItem.keyEquivalentModifierMask = [.command, .option]
        appMenu.addItem(NSMenuItem.separator())
        appMenu.addItem(withTitle: "隐藏 泡影", action: #selector(NSApplication.hide(_:)), keyEquivalent: "h")
        appMenu.addItem(withTitle: "退出 泡影", action: #selector(NSApplication.terminate(_:)), keyEquivalent: "q")
        appItem.submenu = appMenu

        // 2. File Menu (文件)
        let fileItem = NSMenuItem()
        mainMenu.addItem(fileItem)
        let fileMenu = NSMenu(title: "文件")
        fileMenu.addItem(withTitle: "新建包装工程", action: #selector(menuNewProject(_:)), keyEquivalent: "n")
        let projItem = fileMenu.addItem(withTitle: "项目列表...", action: #selector(menuOpenProjects(_:)), keyEquivalent: "o")
        projItem.keyEquivalentModifierMask = [.command, .shift]
        fileMenu.addItem(NSMenuItem.separator())
        fileMenu.addItem(withTitle: "导入/替换参考片...", action: #selector(menuImportVideo(_:)), keyEquivalent: "i")
        let scrItem = fileMenu.addItem(withTitle: "导入/替换逐字稿 (.docx / .txt)...", action: #selector(menuImportScript(_:)), keyEquivalent: "i")
        scrItem.keyEquivalentModifierMask = [.command, .shift]
        let pAudItem = fileMenu.addItem(withTitle: "导入工程本地音频...", action: #selector(menuImportProjectAudio(_:)), keyEquivalent: "i")
        pAudItem.keyEquivalentModifierMask = [.command, .option]
        fileMenu.addItem(withTitle: "导入 SRT 字幕...", action: #selector(menuImportSrt(_:)), keyEquivalent: "")
        fileMenu.addItem(NSMenuItem.separator())
        fileMenu.addItem(withTitle: "回批 Final Cut 音频...", action: #selector(menuExportFcpxml(_:)), keyEquivalent: "e")
        let exportSubHost = fileMenu.addItem(withTitle: "导出", action: nil, keyEquivalent: "")
        let exportSubMenu = NSMenu(title: "导出")
        let renItem = exportSubMenu.addItem(withTitle: "导出成片 (MP4)...", action: #selector(menuExportRender(_:)), keyEquivalent: "e")
        renItem.keyEquivalentModifierMask = [.command, .shift]
        let srtExpItem = exportSubMenu.addItem(withTitle: "导出 SRT 字幕...", action: #selector(menuExportSrt(_:)), keyEquivalent: "s")
        srtExpItem.keyEquivalentModifierMask = [.command, .option]
        let stillItem = exportSubMenu.addItem(withTitle: "导出当前静帧 (PNG)...", action: #selector(menuExportStill(_:)), keyEquivalent: "p")
        stillItem.keyEquivalentModifierMask = [.command, .shift]
        let audExpItem = exportSubMenu.addItem(withTitle: "导出音频（总线 / 分轨）...", action: #selector(menuExportAudio(_:)), keyEquivalent: "e")
        audExpItem.keyEquivalentModifierMask = [.command, .option]
        exportSubHost.submenu = exportSubMenu
        fileItem.submenu = fileMenu

        // 3. Edit Menu (编辑)
        let editItem = NSMenuItem()
        mainMenu.addItem(editItem)
        let editMenu = NSMenu(title: "编辑")
        editMenu.addItem(withTitle: "撤销", action: Selector(("undo:")), keyEquivalent: "z")
        let redoItem = editMenu.addItem(withTitle: "重做", action: Selector(("redo:")), keyEquivalent: "z")
        redoItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "剪切", action: #selector(NSText.cut(_:)), keyEquivalent: "x")
        editMenu.addItem(withTitle: "拷贝", action: #selector(NSText.copy(_:)), keyEquivalent: "c")
        editMenu.addItem(withTitle: "粘贴", action: #selector(NSText.paste(_:)), keyEquivalent: "v")
        editMenu.addItem(withTitle: "全选文本", action: #selector(NSText.selectAll(_:)), keyEquivalent: "a")
        let selSubItem = editMenu.addItem(withTitle: "全选当前字幕轨", action: #selector(menuSelectAllSubs(_:)), keyEquivalent: "a")
        selSubItem.keyEquivalentModifierMask = [.command, .shift]
        editMenu.addItem(withTitle: "删除选中片段 (Backspace)", action: #selector(menuDeleteSelected(_:)), keyEquivalent: "")
        editMenu.addItem(NSMenuItem.separator())
        editMenu.addItem(withTitle: "在播放头分割", action: #selector(menuSplitPlayhead(_:)), keyEquivalent: "b")
        editMenu.addItem(withTitle: "插入空白字幕 (⌥⇧N)", action: #selector(menuAddBlankSub(_:)), keyEquivalent: "")
        editMenu.addItem(withTitle: "添加标记点 (M)", action: #selector(menuAddMarker(_:)), keyEquivalent: "")
        editMenu.addItem(withTitle: "收纳到素材夹 (F)", action: #selector(menuStashSelected(_:)), keyEquivalent: "")
        let toolsSubHost = editMenu.addItem(withTitle: "编辑工具", action: nil, keyEquivalent: "")
        let toolsSubMenu = NSMenu(title: "编辑工具")
        toolsSubMenu.addItem(withTitle: "选择工具 (A)", action: #selector(menuToolSelect(_:)), keyEquivalent: "")
        toolsSubMenu.addItem(withTitle: "切割工具 (B)", action: #selector(menuToolBlade(_:)), keyEquivalent: "")
        toolsSubMenu.addItem(withTitle: "区间工具 (R)", action: #selector(menuToolRange(_:)), keyEquivalent: "")
        toolsSubHost.submenu = toolsSubMenu
        editItem.submenu = editMenu

        // 4. Libraries Menu (资料库)
        let libItem = NSMenuItem()
        mainMenu.addItem(libItem)
        let libMenu = NSMenu(title: "资料库")
        let toggleLibItem = libMenu.addItem(withTitle: "展开/收起左侧素材库", action: #selector(menuToggleLeftLib(_:)), keyEquivalent: "1")
        toggleLibItem.keyEquivalentModifierMask = [.command, .control]
        libMenu.addItem(NSMenuItem.separator())
        libMenu.addItem(withTitle: "资产管理", action: #selector(menuLibMedia(_:)), keyEquivalent: "1")
        libMenu.addItem(withTitle: "智能音频库", action: #selector(menuLibAudio(_:)), keyEquivalent: "2")
        libMenu.addItem(withTitle: "贴图库", action: #selector(menuLibVideo(_:)), keyEquivalent: "3")
        libMenu.addItem(withTitle: "字幕预设库", action: #selector(menuLibSubtitle(_:)), keyEquivalent: "4")
        libMenu.addItem(withTitle: "标题预设库", action: #selector(menuLibTitle(_:)), keyEquivalent: "5")
        libMenu.addItem(withTitle: "VibeCode 动态标题", action: #selector(menuLibWebcode(_:)), keyEquivalent: "6")
        libItem.submenu = libMenu

        // 5. Playback Menu (播放)
        let playItem = NSMenuItem()
        mainMenu.addItem(playItem)
        let playMenu = NSMenu(title: "播放")
        playMenu.addItem(withTitle: "播放 / 暂停 (Space)", action: #selector(menuPlayPause(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "倍速回退 1x/2x/4x/8x (J)", action: #selector(menuShuttleJ(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "暂停播放 (K)", action: #selector(menuShuttleK(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "倍速快进 1x/2x/4x/8x (L)", action: #selector(menuShuttleL(_:)), keyEquivalent: "")
        playMenu.addItem(NSMenuItem.separator())
        playMenu.addItem(withTitle: "上一帧 (←)", action: #selector(menuStepPrev(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "下一帧 (→)", action: #selector(menuStepNext(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "回到开头", action: #selector(menuSeekStart(_:)), keyEquivalent: "")
        playMenu.addItem(NSMenuItem.separator())
        playMenu.addItem(withTitle: "打入点 (I)", action: #selector(menuRangeIn(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "打出点 (O)", action: #selector(menuRangeOut(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "取消选区 (X)", action: #selector(menuRangeClear(_:)), keyEquivalent: "")
        playMenu.addItem(NSMenuItem.separator())
        playMenu.addItem(withTitle: "浏览擦写开关 (S)", action: #selector(menuToggleSkim(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "自动吸附开关 (N)", action: #selector(menuToggleSnap(_:)), keyEquivalent: "")
        playMenu.addItem(withTitle: "播放连续滚动 (⌥⇧S)", action: #selector(menuToggleFollow(_:)), keyEquivalent: "")
        playItem.submenu = playMenu

        // 6. View Menu (视图)
        let viewItem = NSMenuItem()
        mainMenu.addItem(viewItem)
        let viewMenu = NSMenu(title: "视图")
        let inspSubHost = viewMenu.addItem(withTitle: "检查器", action: nil, keyEquivalent: "")
        let inspSubMenu = NSMenu(title: "检查器")
        inspSubMenu.addItem(withTitle: "AI 工作台 (⌃1)", action: #selector(menuTabAi(_:)), keyEquivalent: "")
        inspSubMenu.addItem(withTitle: "字幕检查器 (⌃2)", action: #selector(menuTabSub(_:)), keyEquivalent: "")
        inspSubMenu.addItem(withTitle: "标题检查器 (⌃3)", action: #selector(menuTabTitle(_:)), keyEquivalent: "")
        inspSubMenu.addItem(NSMenuItem.separator())
        inspSubMenu.addItem(withTitle: "文本检查器 (⌃4)", action: #selector(menuTabClipText(_:)), keyEquivalent: "")
        inspSubMenu.addItem(withTitle: "变换检查器 (⌃5)", action: #selector(menuTabClipTransform(_:)), keyEquivalent: "")
        inspSubMenu.addItem(withTitle: "声音检查器 (⌃6)", action: #selector(menuTabClipAudio(_:)), keyEquivalent: "")
        inspSubHost.submenu = inspSubMenu

        let monitorSubItem = viewMenu.addItem(withTitle: "监视器", action: nil, keyEquivalent: "")
        let monitorSubMenu = NSMenu(title: "监视器")
        monitorSubMenu.addItem(withTitle: "标准内嵌模式", action: #selector(menuMonitorModeStd(_:)), keyEquivalent: "")
        monitorSubMenu.addItem(withTitle: "悬浮画中画模式", action: #selector(menuMonitorModeFloat(_:)), keyEquivalent: "")
        monitorSubMenu.addItem(withTitle: "竖版双列模式", action: #selector(menuMonitorModeVert(_:)), keyEquivalent: "")
        monitorSubMenu.addItem(NSMenuItem.separator())
        let rulersItem = monitorSubMenu.addItem(withTitle: "标尺 (⌃R)", action: #selector(menuMonitorRulers(_:)), keyEquivalent: "")
        let gridItem = monitorSubMenu.addItem(withTitle: "构图网格 (⌃G)", action: #selector(menuMonitorGrid(_:)), keyEquivalent: "")
        let safeItem = monitorSubMenu.addItem(withTitle: "安全区 (⌃T)", action: #selector(menuMonitorSafe(_:)), keyEquivalent: "")
        self.monitorGuideItems = ["rulers": rulersItem, "grid": gridItem, "safe": safeItem]
        monitorSubMenu.addItem(withTitle: "清除全部参考线", action: #selector(menuClearMonitorGuides(_:)), keyEquivalent: "")
        monitorSubMenu.addItem(NSMenuItem.separator())
        monitorSubMenu.addItem(withTitle: "重载视频帧 (⌥R)", action: #selector(menuReloadVideo(_:)), keyEquivalent: "")
        monitorSubItem.submenu = monitorSubMenu

        viewMenu.addItem(NSMenuItem.separator())
        viewMenu.addItem(withTitle: "展开/收起底部素材夹 (⌃B)", action: #selector(menuToggleStash(_:)), keyEquivalent: "")
        viewMenu.addItem(withTitle: "时间线适配全片 (⇧Z)", action: #selector(menuFitTimeline(_:)), keyEquivalent: "")
        viewMenu.addItem(withTitle: "放大时间线 (⌥=)", action: #selector(menuZoomInTimeline(_:)), keyEquivalent: "")
        viewMenu.addItem(withTitle: "缩小时间线 (⌥-)", action: #selector(menuZoomOutTimeline(_:)), keyEquivalent: "")
        viewMenu.addItem(NSMenuItem.separator())
        let resetWsItem = viewMenu.addItem(withTitle: "重置工作区", action: #selector(menuResetWorkspace(_:)), keyEquivalent: "r")
        resetWsItem.keyEquivalentModifierMask = [.command, .shift]
        viewMenu.addItem(withTitle: "切换深浅色主题", action: #selector(menuToggleTheme(_:)), keyEquivalent: "")
        viewMenu.addItem(withTitle: "显示/隐藏当前聚焦参考线", action: #selector(menuToggleFocusLine(_:)), keyEquivalent: "")
        viewMenu.addItem(NSMenuItem.separator())
        let zoomInItem = viewMenu.addItem(withTitle: "放大界面与文字", action: #selector(menuZoomInUI(_:)), keyEquivalent: "+")
        zoomInItem.keyEquivalentModifierMask = [.command]
        let zoomResetItem = viewMenu.addItem(withTitle: "默认界面大小", action: #selector(menuZoomResetUI(_:)), keyEquivalent: "0")
        zoomResetItem.keyEquivalentModifierMask = [.command]
        let zoomOutItem = viewMenu.addItem(withTitle: "缩小界面与文字", action: #selector(menuZoomOutUI(_:)), keyEquivalent: "-")
        zoomOutItem.keyEquivalentModifierMask = [.command]
        viewItem.submenu = viewMenu

        // 7. Help Menu (帮助)
        let helpItem = NSMenuItem()
        mainMenu.addItem(helpItem)
        let helpMenu = NSMenu(title: "帮助")
        let helpScItem = helpMenu.addItem(withTitle: "快捷键可视化面板...", action: #selector(menuOpenShortcuts(_:)), keyEquivalent: "k")
        helpScItem.keyEquivalentModifierMask = [.command, .option]
        helpMenu.addItem(withTitle: "关于泡影 v1.0", action: #selector(menuOpenAbout(_:)), keyEquivalent: "")
        helpMenu.addItem(withTitle: "检查更新...", action: #selector(menuCheckUpdate(_:)), keyEquivalent: "")
        helpMenu.addItem(NSMenuItem.separator())
        helpMenu.addItem(withTitle: "虚空光影创作营（官网学习）", action: #selector(menuOpenEdu(_:)), keyEquivalent: "")
        helpMenu.addItem(withTitle: "虚空光影 YouTube 频道", action: #selector(menuOpenYoutube(_:)), keyEquivalent: "")
        helpMenu.addItem(withTitle: "虚空光影 B 站频道", action: #selector(menuOpenBilibili(_:)), keyEquivalent: "")
        helpMenu.addItem(withTitle: "GitHub 开源源码", action: #selector(menuOpenGithub(_:)), keyEquivalent: "")
        helpItem.submenu = helpMenu

        NSApp.mainMenu = mainMenu
    }

    // MARK: - WKScriptMessageHandler (Window Drag/Zoom, File Picking & External Links)
    func userContentController(_ userContentController: WKUserContentController, didReceive message: WKScriptMessage) {
        guard message.name == "paoyingNative",
              let body = message.body as? [String: Any],
              let reqId = body["id"] as? String,
              let action = body["action"] as? String else { return }

        DispatchQueue.main.async { [weak self] in
            guard let self = self else { return }
            if action == "startWindowDrag" {
                if let evt = self.webView.lastMouseDownEvent, (NSEvent.pressedMouseButtons & 1) != 0 {
                    self.window.performDrag(with: evt)
                }
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                return
            }

            if action == "toggleWindowZoom" {
                self.window.performZoom(nil)
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                return
            }

            if action == "getUiZoom" {
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true, "zoom": Double(self.currentUiZoom())])
                return
            }

            if action == "adjustUiZoom" {
                var target = self.currentUiZoom()
                if let explicit = body["zoom"] as? Double {
                    target = CGFloat(explicit)
                } else if let delta = body["delta"] as? Double {
                    target += CGFloat(delta)
                }
                let updated = self.setUiZoom(target, notifyJs: false)
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true, "zoom": Double(updated)])
                return
            }

            if action == "setTextEditing" {
                self.webView.isWebTextEditing = (body["editing"] as? Bool) ?? false
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                return
            }

            if action == "setTextSelection" {
                self.webView.hasWebTextSelection = (body["hasSelection"] as? Bool) ?? false
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                return
            }

            if action == "copyText" {
                let text = body["text"] as? String ?? ""
                if !text.isEmpty {
                    NSPasteboard.general.clearContents()
                    NSPasteboard.general.setString(text, forType: .string)
                }
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": !text.isEmpty])
                return
            }

            if action == "setProjectTitle" {
                let title = (body["title"] as? String ?? "未命名包装工程").trimmingCharacters(in: .whitespacesAndNewlines)
                let finalTitle = title.isEmpty ? "未命名包装工程" : title
                self.window.title = "\(finalTitle) · 泡影"
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                return
            }

            if action == "setMonitorGuides" {
                if let guides = body["guides"] as? [String: Any] {
                    for (k, item) in self.monitorGuideItems {
                        let on = (guides[k] as? Bool) ?? false
                        item.state = on ? .on : .off
                    }
                }
                self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                return
            }

            if action == "openExternal" {
                if let raw = body["url"] as? String,
                   (raw.hasPrefix("https://") || raw.hasPrefix("http://")),
                   let url = URL(string: raw) {
                    NSWorkspace.shared.open(url)
                    self.resolveNativeCallback(reqId: reqId, payload: ["ok": true])
                } else {
                    self.resolveNativeCallback(reqId: reqId, payload: ["ok": false])
                }
                return
            }

            if action == "saveFile" {
                let savePanel = NSSavePanel()
                let defName = (body["defaultName"] as? String ?? "export").trimmingCharacters(in: .whitespacesAndNewlines)
                savePanel.nameFieldStringValue = defName.isEmpty ? "export" : defName
                let ext = (body["ext"] as? String ?? "").lowercased()
                if ext == "png" {
                    savePanel.allowedContentTypes = [.png]
                } else if ext == "mp4" {
                    savePanel.allowedContentTypes = [.mpeg4Movie]
                } else if ext == "wav" {
                    savePanel.allowedContentTypes = [.wav]
                } else if ext == "mp3" {
                    savePanel.allowedContentTypes = [.mp3]
                } else if ext == "m4a" {
                    savePanel.allowedContentTypes = [.mpeg4Audio]
                } else if ext == "srt", let srtType = UTType(filenameExtension: "srt") {
                    savePanel.allowedContentTypes = [srtType, .plainText]
                }
                if let msg = body["message"] as? String, !msg.isEmpty {
                    savePanel.message = msg
                }
                savePanel.canCreateDirectories = true
                savePanel.beginSheetModal(for: self.window) { resp in
                    var res: [String: Any] = ["ok": false]
                    if resp == .OK, let url = savePanel.url {
                        res["ok"] = true
                        res["path"] = url.path
                        res["name"] = url.lastPathComponent
                    }
                    self.resolveNativeCallback(reqId: reqId, payload: res)
                }
                return
            }

            if action == "pickFolder" {
                let dirPanel = NSOpenPanel()
                dirPanel.canChooseFiles = false
                dirPanel.canChooseDirectories = true
                dirPanel.canCreateDirectories = true
                dirPanel.allowsMultipleSelection = false
                if let msg = body["message"] as? String, !msg.isEmpty {
                    dirPanel.message = msg
                }
                dirPanel.beginSheetModal(for: self.window) { resp in
                    var res: [String: Any] = ["ok": false]
                    if resp == .OK, let url = dirPanel.url {
                        res["ok"] = true
                        res["path"] = url.path
                        res["name"] = url.lastPathComponent
                    }
                    self.resolveNativeCallback(reqId: reqId, payload: res)
                }
                return
            }

            let panel = NSOpenPanel()
            panel.canChooseFiles = true
            panel.canChooseDirectories = (action == "pickAudio" || action == "pickFcpDir")
            panel.allowsMultipleSelection = (action == "pickAudio")

            if action == "pickVideo" {
                panel.allowedContentTypes = [.mpeg4Movie, .quickTimeMovie, .movie]
                panel.message = "选择本地参考或母版视频 (720p / 1080p / 4K)"
            } else if action == "pickScript" {
                var types: [UTType] = [.plainText]
                if let docx = UTType(filenameExtension: "docx") { types.append(docx) }
                if let md = UTType(filenameExtension: "md") { types.append(md) }
                if let srt = UTType(filenameExtension: "srt") { types.append(srt) }
                panel.allowedContentTypes = types
                panel.message = "选择逐字稿 (.docx / .txt / .md / .srt)"
            } else if action == "pickSrt" {
                var types: [UTType] = [.plainText]
                if let srt = UTType(filenameExtension: "srt") { types.append(srt) }
                panel.allowedContentTypes = types
                panel.message = "选择 SRT 字幕文件"
            } else if action == "pickAudio" {
                panel.allowedContentTypes = [.audio, .mp3, .wav, .mpeg4Audio]
                panel.message = "选择本地音频文件或音效文件夹"
            } else if action == "pickFcpDir" {
                panel.canChooseFiles = true
                panel.canChooseDirectories = true
                panel.treatsFilePackagesAsDirectories = false
                if let fcpb = UTType(filenameExtension: "fcpbundle") {
                    panel.allowedContentTypes = [fcpb, .folder]
                }
                panel.message = "选择 Final Cut 资源库 (.fcpbundle) 或归档目录"
            } else if action == "pickKongyingApp" {
                panel.canChooseFiles = true
                panel.canChooseDirectories = false
                panel.allowsMultipleSelection = false
                panel.treatsFilePackagesAsDirectories = false
                panel.allowedContentTypes = [.application]
                panel.directoryURL = URL(fileURLWithPath: "/Applications")
                panel.message = "选择已安装的空影应用程序 (.app)"
            }

            panel.beginSheetModal(for: self.window) { resp in
                var result: [String: Any] = [:]
                if resp == .OK {
                    if action == "pickAudio" {
                        result["paths"] = panel.urls.map { $0.path }
                    } else if let url = panel.url {
                        result["path"] = url.path
                        result["name"] = url.lastPathComponent
                        if action == "pickSrt" {
                            result["content"] = (try? String(contentsOf: url, encoding: .utf8)) ?? ""
                        }
                    }
                }
                self.resolveNativeCallback(reqId: reqId, payload: result)
            }
        }
    }

    private func resolveNativeCallback(reqId: String, payload: [String: Any]) {
        guard let jsonData = try? JSONSerialization.data(withJSONObject: payload, options: []),
              let jsonStr = String(data: jsonData, encoding: .utf8) else { return }
        let safeId = reqId.replacingOccurrences(of: "'", with: "")
        webView?.evaluateJavaScript("window.paoyingNativeCallback && window.paoyingNativeCallback('\(safeId)', \(jsonStr))")
    }

    // MARK: - WKUIDelegate (External Links & Alerts/Confirms)
    func webView(_ webView: WKWebView, createWebViewWith configuration: WKWebViewConfiguration, for navigationAction: WKNavigationAction, windowFeatures: WKWindowFeatures) -> WKWebView? {
        if let url = navigationAction.request.url,
           url.scheme == "https" || url.scheme == "http" {
            NSWorkspace.shared.open(url)
        }
        return nil
    }

    func webView(_ webView: WKWebView, runJavaScriptAlertPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping () -> Void) {
        let alert = NSAlert()
        alert.messageText = "泡影提示"
        alert.informativeText = message
        alert.addButton(withTitle: "好")
        alert.beginSheetModal(for: window) { _ in completionHandler() }
    }

    func webView(_ webView: WKWebView, runJavaScriptConfirmPanelWithMessage message: String, initiatedByFrame frame: WKFrameInfo, completionHandler: @escaping (Bool) -> Void) {
        let alert = NSAlert()
        alert.messageText = "请确认"
        alert.informativeText = message
        alert.addButton(withTitle: "确认")
        alert.addButton(withTitle: "取消")
        alert.beginSheetModal(for: window) { resp in completionHandler(resp == .alertFirstButtonReturn) }
    }
}

let app = NSApplication.shared
let delegate = PaoyingAppDelegate()
app.delegate = delegate
app.run()
