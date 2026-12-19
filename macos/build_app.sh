#!/usr/bin/env bash
set -euo pipefail

INSTALL_APP=0
AUTO_LAUNCH=1
for arg in "$@"; do
  case "$arg" in
    --install)
      INSTALL_APP=1
      ;;
    --no-launch)
      AUTO_LAUNCH=0
      ;;
    -h|--help)
      echo "用法: ./macos/build_app.sh [--install] [--no-launch]"
      echo "  --install    编译签名后直接热替换安装至 /Applications/泡影.app 并重启预览"
      echo "  --no-launch  配合 --install 使用，仅替换安装不自动拉起窗口"
      exit 0
      ;;
    *)
      echo "未知参数: $arg" >&2
      exit 1
      ;;
  esac
done

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VERSION="$(cat "$ROOT_DIR/VERSION" 2>/dev/null | tr -d '[:space:]' || echo "1.0.0")"
APP_BUNDLE="$ROOT_DIR/dist/泡影.app"
INSTALL_DEST="/Applications/泡影.app"
PAYLOAD_DIR="$APP_BUNDLE/Contents/Resources/payload"

echo "==> [1/4] 清理并构建 App Bundle 目录: $APP_BUNDLE (v${VERSION})"
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$PAYLOAD_DIR"

echo "==> [2/4] 编译原生 Apple Silicon (arm64) Swift 桌面壳与透明序列渲染器..."
swiftc -O \
  -target arm64-apple-macos13.0 \
  -framework AppKit \
  -framework WebKit \
  -framework UniformTypeIdentifiers \
  "$SCRIPT_DIR/main.swift" \
  -o "$APP_BUNDLE/Contents/MacOS/Paoying"
swiftc -O \
  -target arm64-apple-macos13.0 \
  -framework AppKit \
  -framework WebKit \
  "$SCRIPT_DIR/paoying_snap.swift" \
  -o "$SCRIPT_DIR/paoying_snap"
cp -f "$SCRIPT_DIR/paoying_snap" "$APP_BUNDLE/Contents/MacOS/paoying_snap"

if command -v node >/dev/null 2>&1 && [ -f "$ROOT_DIR/scripts/precompile_tailwind.js" ]; then
  echo "==> 预编译静态 Tailwind CSS（移除运行时 JIT 编译开销）..."
  node "$ROOT_DIR/scripts/precompile_tailwind.js"
fi

echo "==> [3/4] 打包后端与静态资源 Payload 及图标..."
cp -f "$SCRIPT_DIR/AppIcon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
rsync -a \
  --exclude="__pycache__" \
  --exclude="*.pyc" \
  --exclude=".DS_Store" \
  --exclude="._*" \
  "$ROOT_DIR/app/" "$PAYLOAD_DIR/app/"
cp -f "$ROOT_DIR/VERSION" "$PAYLOAD_DIR/VERSION"
cp -f "$ROOT_DIR/config.example.json" "$PAYLOAD_DIR/config.example.json"
cp -f "$ROOT_DIR/requirements.txt" "$PAYLOAD_DIR/requirements.txt"

cat > "$APP_BUNDLE/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleDevelopmentRegion</key>
  <string>zh_CN</string>
  <key>CFBundleDisplayName</key>
  <string>泡影</string>
  <key>CFBundleExecutable</key>
  <string>Paoying</string>
  <key>CFBundleIconFile</key>
  <string>AppIcon</string>
  <key>CFBundleIdentifier</key>
  <string>com.cosmosfilm.paoying</string>
  <key>CFBundleInfoDictionaryVersion</key>
  <string>6.0</string>
  <key>CFBundleName</key>
  <string>泡影</string>
  <key>CFBundlePackageType</key>
  <string>APPL</string>
  <key>CFBundleShortVersionString</key>
  <string>${VERSION}</string>
  <key>CFBundleVersion</key>
  <string>${VERSION}</string>
  <key>LSMinimumSystemVersion</key>
  <string>13.0</string>
  <key>NSHighResolutionCapable</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
EOF

echo "==> [4/4] 校验 Info.plist 与本地签名..."
plutil -lint "$APP_BUNDLE/Contents/Info.plist"
codesign --force --deep -s - "$APP_BUNDLE"
codesign --verify --deep --strict "$APP_BUNDLE"
echo "✅ 构建完成: $APP_BUNDLE (v${VERSION})"

if [ "$INSTALL_APP" -eq 1 ]; then
  echo "==> [安装] 正在停止旧进程并热替换实装至: $INSTALL_DEST"
  pkill -f "Paoying|uvicorn.*18960" || true
  for _ in {1..12}; do
    if ! lsof -iTCP:18960 -sTCP:LISTEN -t >/dev/null 2>&1; then
      break
    fi
    sleep 0.25
  done
  rm -rf "$INSTALL_DEST"
  ditto "$APP_BUNDLE" "$INSTALL_DEST"
  codesign --verify --deep --strict "$INSTALL_DEST"
  echo "✅ 已实装至: ${INSTALL_DEST}（用户工程与配置 ~/.paoying 原样保留）"

  if [ "$AUTO_LAUNCH" -eq 1 ]; then
    echo "==> [重启] 正在启动原生桌面端: $INSTALL_DEST"
    open -a "$INSTALL_DEST"
    HEALTH_OK=0
    for _ in {1..60}; do
      HEALTH="$(curl -fsS --max-time 1 "http://127.0.0.1:18960/api/health" 2>/dev/null || true)"
      if [ -n "$HEALTH" ]; then
        echo "✅ 服务已就绪: $HEALTH"
        HEALTH_OK=1
        break
      fi
      sleep 0.25
    done
    if [ "$HEALTH_OK" -eq 0 ]; then
      echo "⚠️ 等待 18960 健康探针超时，请检查 ~/.paoying/logs/backend.log" >&2
      exit 1
    fi
  fi
fi
