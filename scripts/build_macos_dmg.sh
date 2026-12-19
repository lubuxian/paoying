#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
VERSION="$(cat "$ROOT_DIR/VERSION" 2>/dev/null | tr -d '[:space:]' || echo "1.0.0")"
APP_NAME="泡影"
APP_BUNDLE_NAME="${APP_NAME}.app"
DMG_OUT="$ROOT_DIR/dist/${APP_NAME}.dmg"

BUILD_WORK="/tmp/paoying_dmg_build_$$"
STAGE_DIR="$BUILD_WORK/dmg_stage"
TMP_DMG="$BUILD_WORK/temp_rw.dmg"
PREVIEW_DIR="/tmp/paoying_dmg_preview"
MOUNT_POINT=""

cleanup() {
  set +e
  if [ -n "$MOUNT_POINT" ] && [ -d "$MOUNT_POINT" ]; then
    hdiutil detach "$MOUNT_POINT" -force >/dev/null 2>&1 || true
  fi
  rm -rf "$BUILD_WORK"
}
trap cleanup EXIT

ASSETS_PY="${ASSETS_PY:-}"
if [ -z "$ASSETS_PY" ]; then
  for cand in \
    "$HOME/.paoying/.venv/bin/python" \
    "$HOME/.cosmos-mediavault/.venv/bin/python" \
    "/opt/homebrew/bin/python3.11" \
    "/opt/homebrew/bin/python3.12" \
    "$(command -v python3 2>/dev/null || true)"; do
    if [ -n "$cand" ] && [ -x "$cand" ] && "$cand" -c "import PIL" >/dev/null 2>&1; then
      ASSETS_PY="$cand"
      break
    fi
  done
fi
if [ -z "$ASSETS_PY" ]; then
  echo "❌ 未找到带 Pillow 的 Python，请先安装 Pillow 后再构建 DMG。" >&2
  exit 1
fi

echo "==> [1/4] 编译签名最新 dist/${APP_BUNDLE_NAME} (v${VERSION})..."
bash "$ROOT_DIR/macos/build_app.sh"

LOGO_SRC="$ROOT_DIR/logo-1024.png"
if [ ! -f "$LOGO_SRC" ]; then
  LOGO_SRC="$ROOT_DIR/app/static/assets/logo-1024.png"
fi

echo "==> [2/4] 生成 DMG 视觉背景与中文安装教程..."
rm -rf "$BUILD_WORK"
mkdir -p "$STAGE_DIR/.background" "$PREVIEW_DIR"
"$ASSETS_PY" "$SCRIPT_DIR/build_dmg_assets.py" \
  --logo "$LOGO_SRC" \
  --version "$VERSION" \
  --bg-out "$STAGE_DIR/.background/dmg-bg.png" \
  --html-out "$STAGE_DIR/安装与使用教程.html"
cp -f "$STAGE_DIR/.background/dmg-bg.png" "$PREVIEW_DIR/dmg-bg.png"

echo "==> [3/4] 组装 DMG 暂存目录并设置 Finder 视觉布局..."
ditto "$ROOT_DIR/dist/$APP_BUNDLE_NAME" "$STAGE_DIR/$APP_BUNDLE_NAME"
ln -s /Applications "$STAGE_DIR/Applications"

APP_MB="$(du -sm "$STAGE_DIR" | awk '{print $1}')"
DMG_MB=$(( APP_MB + 120 ))
if [ "$DMG_MB" -lt 180 ]; then
  DMG_MB=180
fi

rm -f "$TMP_DMG" "$DMG_OUT"
hdiutil create \
  -volname "$APP_NAME" \
  -srcfolder "$STAGE_DIR" \
  -fs HFS+ \
  -fsargs "-c c=64,a=16,e=16" \
  -format UDRW \
  -size "${DMG_MB}m" \
  "$TMP_DMG" >/dev/null

ATTACH_OUT="$(hdiutil attach -readwrite -noverify -noautoopen "$TMP_DMG")"
MOUNT_POINT="$(echo "$ATTACH_OUT" | awk '/\/Volumes\// { idx=index($0, "/Volumes/"); print substr($0, idx); exit }')"
VOL_NAME="$(basename "$MOUNT_POINT")"
echo "    已挂载临时镜像: $MOUNT_POINT (Volume: $VOL_NAME, ${DMG_MB}MB)"

if [ -f "$ROOT_DIR/macos/AppIcon.icns" ]; then
  cp -f "$ROOT_DIR/macos/AppIcon.icns" "$MOUNT_POINT/.VolumeIcon.icns"
  SetFile -a C "$MOUNT_POINT" 2>/dev/null || true
fi
if [ -d "$MOUNT_POINT/.background" ]; then
  SetFile -a V "$MOUNT_POINT/.background" 2>/dev/null || true
fi

set +e
osascript <<APPLESCRIPT_EOF
tell application "Finder"
  tell disk "${VOL_NAME}"
    open
    set current view of container window to icon view
    set toolbar visible of container window to false
    set statusbar visible of container window to false
    try
      set sidebar width of container window to 0
    end try
    set the bounds of container window to {180, 120, 900, 600}
    set viewOptions to the icon view options of container window
    set arrangement of viewOptions to not arranged
    set icon size of viewOptions to 84
    set text size of viewOptions to 13
    try
      set background picture of viewOptions to file ".background:dmg-bg.png"
    end try
    try
      set position of item "${APP_BUNDLE_NAME}" of container window to {190, 190}
    end try
    try
      set position of item "Applications" of container window to {530, 190}
    end try
    try
      set position of item "安装与使用教程.html" of container window to {360, 382}
    end try
    close
    open
    set the bounds of container window to {180, 120, 900, 600}
    update without registering applications
    delay 2
  end tell
end tell
APPLESCRIPT_EOF
OSASCRIPT_RC=$?
set -e
if [ "$OSASCRIPT_RC" -ne 0 ]; then
  echo "    ⚠️ AppleScript Finder 布局调整返回 $OSASCRIPT_RC（将保留默认图标布局继续打包）"
fi

sync
sleep 2
hdiutil detach "$MOUNT_POINT" -quiet || hdiutil detach "$MOUNT_POINT" -force
MOUNT_POINT=""

echo "==> [4/4] 压缩生成最终发布 DMG: $DMG_OUT"
hdiutil convert "$TMP_DMG" -format UDZO -imagekey zlib-level=9 -o "$DMG_OUT" >/dev/null
rm -f "$TMP_DMG"

echo "✅ DMG 打包完成: $DMG_OUT ($(du -h "$DMG_OUT" | awk '{print $1}'))"
