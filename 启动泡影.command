#!/usr/bin/env bash
set -euo pipefail
ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [ ! -d "$ROOT_DIR/dist/泡影.app" ]; then
  bash "$ROOT_DIR/macos/build_app.sh"
fi
open "$ROOT_DIR/dist/泡影.app"
