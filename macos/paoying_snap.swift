import AppKit
import Foundation
import WebKit

final class SnapRunner: NSObject, NSApplicationDelegate, WKNavigationDelegate {
    var window: NSWindow!
    var webView: WKWebView!
    let mode: String
    let inputPath: String
    let outputPath: String
    let width: Int
    let height: Int
    let fps: Double
    let duration: Double
    private var finished = false

    init(mode: String, inputPath: String, outputPath: String, width: Int, height: Int, fps: Double, duration: Double) {
        self.mode = mode
        self.inputPath = inputPath
        self.outputPath = outputPath
        self.width = width
        self.height = height
        self.fps = fps
        self.duration = duration
        super.init()
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        NSApp.setActivationPolicy(.accessory)
        let rect = NSRect(x: -20000, y: -20000, width: CGFloat(width), height: CGFloat(height))
        window = NSWindow(contentRect: rect, styleMask: [.borderless], backing: .buffered, defer: false)
        window.isOpaque = false
        window.backgroundColor = .clear
        window.hasShadow = false

        let cfg = WKWebViewConfiguration()
        cfg.suppressesIncrementalRendering = false
        webView = WKWebView(frame: NSRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height)), configuration: cfg)
        webView.setValue(false, forKey: "drawsBackground")
        webView.navigationDelegate = self
        window.contentView = webView
        window.orderBack(nil)

        if mode == "svg" {
            let svgUrl = URL(fileURLWithPath: inputPath)
            guard let svgRaw = try? String(contentsOf: svgUrl, encoding: .utf8) else {
                fputs("{\"ok\":false,\"error\":\"无法读取 SVG 文件\"}\n", stderr)
                NSApp.terminate(nil)
                return
            }
            let html = """
            <!doctype html>
            <html><head><meta charset="utf-8"><style>
            html,body{margin:0;padding:0;width:100%;height:100%;background:transparent;overflow:hidden;display:flex;align-items:center;justify-content:center;}
            svg{width:92%;height:92%;max-width:92%;max-height:92%;display:block;}
            </style></head><body>\(svgRaw)</body></html>
            """
            webView.loadHTMLString(html, baseURL: svgUrl.deletingLastPathComponent())
        } else {
            let htmlUrl = URL(fileURLWithPath: inputPath)
            webView.loadFileURL(htmlUrl, allowingReadAccessTo: htmlUrl.deletingLastPathComponent())
        }
    }

    func webView(_ webView: WKWebView, didFinish navigation: WKNavigation!) {
        guard !finished else { return }
        if mode == "svg" {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.08) {
                self.captureSvgPng()
            }
        } else {
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.14) {
                let total = max(1, min(900, Int(ceil(self.duration * self.fps))))
                try? FileManager.default.createDirectory(atPath: self.outputPath, withIntermediateDirectories: true)
                self.captureSeqFrame(index: 0, total: total)
            }
        }
    }

    func webView(_ webView: WKWebView, didFail navigation: WKNavigation!, withError error: Error) {
        fputs("{\"ok\":false,\"error\":\"\(error.localizedDescription)\"}\n", stderr)
        exit(1)
    }

    private func writePng(_ image: NSImage, to path: String) -> Bool {
        guard let rep = NSBitmapImageRep(
            bitmapDataPlanes: nil,
            pixelsWide: width,
            pixelsHigh: height,
            bitsPerSample: 8,
            samplesPerPixel: 4,
            hasAlpha: true,
            isPlanar: false,
            colorSpaceName: .deviceRGB,
            bytesPerRow: 0,
            bitsPerPixel: 0
        ) else { return false }
        rep.size = NSSize(width: width, height: height)
        NSGraphicsContext.saveGraphicsState()
        NSGraphicsContext.current = NSGraphicsContext(bitmapImageRep: rep)
        NSColor.clear.setFill()
        NSRect(x: 0, y: 0, width: width, height: height).fill()
        image.draw(in: NSRect(x: 0, y: 0, width: width, height: height), from: .zero, operation: .copy, fraction: 1.0)
        NSGraphicsContext.restoreGraphicsState()
        guard let data = rep.representation(using: .png, properties: [:]) else { return false }
        do {
            try data.write(to: URL(fileURLWithPath: path))
            return true
        } catch {
            return false
        }
    }

    private func captureSvgPng() {
        finished = true
        let snapCfg = WKSnapshotConfiguration()
        snapCfg.rect = NSRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height))
        snapCfg.snapshotWidth = NSNumber(value: width)
        snapCfg.afterScreenUpdates = true
        webView.takeSnapshot(with: snapCfg) { image, error in
            if let img = image, self.writePng(img, to: self.outputPath) {
                print("{\"ok\":true,\"frame_count\":1,\"path\":\"\(self.outputPath)\"}")
                exit(0)
            } else {
                fputs("{\"ok\":false,\"error\":\"\(error?.localizedDescription ?? "截图失败")\"}\n", stderr)
                exit(1)
            }
        }
    }

    private func captureSeqFrame(index: Int, total: Int) {
        if index >= total {
            finished = true
            print("{\"ok\":true,\"frame_count\":\(total),\"fps\":\(self.fps)}")
            exit(0)
        }
        let t = Double(index) / max(1.0, self.fps)
        let seekJs = """
        (function(){
          var t = \(t);
          var dur = \(self.duration);
          if (window.__PAOYING_OVERLAY__ && typeof window.__PAOYING_OVERLAY__.seek === 'function') {
            window.__PAOYING_OVERLAY__.seek(t, dur);
          }
          if (document.getAnimations) {
            var anims = document.getAnimations();
            for (var i = 0; i < anims.length; i++) {
              try { anims[i].pause(); anims[i].currentTime = t * 1000; } catch (_e) {}
            }
          }
          if (window.gsap && window.gsap.globalTimeline) {
            try { window.gsap.globalTimeline.pause(); window.gsap.globalTimeline.time(t, false); } catch (_e2) {}
          }
          return true;
        })();
        """
        webView.evaluateJavaScript(seekJs) { _, _ in
            DispatchQueue.main.asyncAfter(deadline: .now() + 0.018) {
                let snapCfg = WKSnapshotConfiguration()
                snapCfg.rect = NSRect(x: 0, y: 0, width: CGFloat(self.width), height: CGFloat(self.height))
                snapCfg.snapshotWidth = NSNumber(value: self.width)
                snapCfg.afterScreenUpdates = true
                self.webView.takeSnapshot(with: snapCfg) { image, _ in
                    let fname = String(format: "frame_%04d.png", index + 1)
                    let outFile = (self.outputPath as NSString).appendingPathComponent(fname)
                    if let img = image {
                        _ = self.writePng(img, to: outFile)
                    }
                    self.captureSeqFrame(index: index + 1, total: total)
                }
            }
        }
    }
}

let args = CommandLine.arguments
if args.count < 4 {
    fputs("Usage: paoying_snap svg <in.svg> <out.png> [size] | seq <in.html> <out_dir> <w> <h> <fps> <duration>\n", stderr)
    exit(2)
}

let mode = args[1]
let inPath = args[2]
let outPath = args[3]
var w = 512, h = 512
var fps = 30.0
var dur = 3.0

if mode == "svg" {
    let sz = args.count > 4 ? (Int(args[4]) ?? 512) : 512
    w = sz
    h = sz
} else if mode == "seq" {
    w = args.count > 4 ? (Int(args[4]) ?? 1920) : 1920
    h = args.count > 5 ? (Int(args[5]) ?? 1080) : 1080
    fps = args.count > 6 ? (Double(args[6]) ?? 30.0) : 30.0
    dur = args.count > 7 ? (Double(args[7]) ?? 3.0) : 3.0
} else {
    fputs("Unknown mode: \(mode)\n", stderr)
    exit(2)
}

let app = NSApplication.shared
let runner = SnapRunner(mode: mode, inputPath: inPath, outputPath: outPath, width: w, height: h, fps: fps, duration: dur)
app.delegate = runner
app.run()
