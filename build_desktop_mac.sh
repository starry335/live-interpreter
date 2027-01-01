#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

APP_NAME="Live Interpreter"
VERSION="0.9.2"
ARCH="$(uname -m)"
TARGET="arm64-apple-macosx14.2"
if [[ "$ARCH" != "arm64" ]]; then
  TARGET="x86_64-apple-macosx14.2"
fi

SDK_PATH="${MACOS_SDK_PATH:-}"
if [[ -z "$SDK_PATH" ]]; then
  for cand in \
    "/Library/Developer/CommandLineTools/SDKs/MacOSX.sdk" \
    "$(xcrun --show-sdk-path 2>/dev/null || true)"; do
    if [[ -n "$cand" && -d "$cand" ]]; then
      SDK_PATH="$cand"
      break
    fi
  done
fi
echo "==> Using SDK: $SDK_PATH (target: $TARGET)"
export SDKROOT="$SDK_PATH"

echo "==> 1. Compiling macOS native helpers (ProcessAudio + SubtitleOverlay)..."
mkdir -p "$ROOT/tools"
swiftc -O -sdk "$SDK_PATH" -target "$TARGET" \
  "$ROOT/macos/ProcessAudio.swift" \
  -framework AppKit -framework CoreAudio -framework AudioToolbox \
  -o "$ROOT/tools/ProcessAudio"

swiftc -O -sdk "$SDK_PATH" -target "$TARGET" \
  "$ROOT/macos/SubtitleOverlay.swift" \
  -framework AppKit -framework CoreGraphics -framework CoreText \
  -o "$ROOT/tools/SubtitleOverlay"

echo "==> 2. Freezing LiveInterpreterBackend via PyInstaller..."
PYINSTALLER_BIN="${LIVE_INTERPRETER_MAC_PYINSTALLER:-$ROOT/.venv312/bin/pyinstaller}"
if [[ ! -x "$PYINSTALLER_BIN" ]]; then
  echo "Error: PyInstaller not found at $PYINSTALLER_BIN" >&2
  exit 1
fi
"$PYINSTALLER_BIN" --noconfirm --clean "$ROOT/LiveInterpreterBackendMac.spec"

echo "==> 3. Building shared frontend & Tauri v2 macOS app..."
cd "$ROOT/desktop"
npm ci --no-audit --no-fund
npm run tauri build -- --bundles app

APP_BUNDLE="$ROOT/desktop/src-tauri/target/release/bundle/macos/${APP_NAME}.app"
if [[ ! -d "$APP_BUNDLE" ]]; then
  echo "Error: expected bundle not found at $APP_BUNDLE" >&2
  exit 1
fi

echo "==> 4. Embedding backend, native helpers, hotwords, and browser extension..."
RES="$APP_BUNDLE/Contents/Resources"
mkdir -p "$RES/backend" "$RES/tools" "$RES/hotwords" "$RES/edge_extension"
cp -R "$ROOT/dist/LiveInterpreterBackend/." "$RES/backend/"
cp "$ROOT/tools/ProcessAudio" "$RES/tools/ProcessAudio"
cp "$ROOT/tools/SubtitleOverlay" "$RES/tools/SubtitleOverlay"
chmod +x "$RES/tools/ProcessAudio" "$RES/tools/SubtitleOverlay" "$RES/backend/LiveInterpreterBackend"
cp "$ROOT/hotwords/yumemita_bangdream_strict.txt" "$RES/hotwords/"
cp "$ROOT/hotwords/yumemita_bangdream.txt" "$RES/hotwords/"
cp "$ROOT/hotwords/yumemita_background.md" "$RES/hotwords/"
cp -R "$ROOT/edge_extension/." "$RES/edge_extension/"
mkdir -p "$RES/docs"
cp -R "$ROOT/docs/." "$RES/docs/"
if [ -d "$ROOT/.agents/skills/hotword-onboarding" ]; then
  mkdir -p "$RES/.agents/skills/hotword-onboarding"
  cp -R "$ROOT/.agents/skills/hotword-onboarding/." "$RES/.agents/skills/hotword-onboarding/"
fi

# Add audio capture usage descriptions & local networking for TCC / ATS
PLIST="$APP_BUNDLE/Contents/Info.plist"
/usr/libexec/PlistBuddy -c "Add :NSAudioCaptureUsageDescription string 'Live Interpreter 需要捕获系统或单个应用的音频以进行实时语音识别与翻译。'" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Set :NSAudioCaptureUsageDescription 'Live Interpreter 需要捕获系统或单个应用的音频以进行实时语音识别与翻译。'" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :NSMicrophoneUsageDescription string 'Live Interpreter 需要访问音频输入设备以进行实时语音识别与翻译。'" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Set :NSMicrophoneUsageDescription 'Live Interpreter 需要访问音频输入设备以进行实时语音识别与翻译。'" "$PLIST"
/usr/libexec/PlistBuddy -c "Add :NSAppTransportSecurity dict" "$PLIST" 2>/dev/null || true
/usr/libexec/PlistBuddy -c "Add :NSAppTransportSecurity:NSAllowsLocalNetworking bool true" "$PLIST" 2>/dev/null \
  || /usr/libexec/PlistBuddy -c "Set :NSAppTransportSecurity:NSAllowsLocalNetworking true" "$PLIST"

echo "==> 5. Signing macOS app bundle..."
SIGN_IDENTITY="-"
if [ -n "${LIVE_INTERPRETER_SIGN_IDENTITY:-}" ]; then
  if codesign --force --deep --sign "$LIVE_INTERPRETER_SIGN_IDENTITY" "$APP_BUNDLE"; then
    SIGN_IDENTITY="$LIVE_INTERPRETER_SIGN_IDENTITY"
  fi
elif [ "${LIVE_INTERPRETER_RELEASE:-0}" != "1" ] && [ "${LIVE_INTERPRETER_ADHOC:-0}" != "1" ] && [ -x "$ROOT/macos/dev-signing.sh" ]; then
  DEV_KEYCHAIN="$("$ROOT/macos/dev-signing.sh" 2>/dev/null | tail -1)"
  if [ -n "$DEV_KEYCHAIN" ] && [ -f "$DEV_KEYCHAIN" ]; then
    DEV_PASSWORD="$(cat "$(dirname "$DEV_KEYCHAIN")/keychain-password" 2>/dev/null)"
    security unlock-keychain -p "$DEV_PASSWORD" "$DEV_KEYCHAIN" >/dev/null 2>&1 || true
    EXISTING_KEYCHAINS=()
    while IFS= read -r kc; do
      kc="${kc#"${kc%%[![:space:]]*}"}"
      kc="${kc%"${kc##*[![:space:]]}"}"
      kc="${kc%\"}"
      kc="${kc#\"}"
      [ -n "$kc" ] && [ "$kc" != "$DEV_KEYCHAIN" ] && EXISTING_KEYCHAINS+=("$kc")
    done < <(security list-keychains -d user 2>/dev/null || true)
    security list-keychains -d user -s "$DEV_KEYCHAIN" "${EXISTING_KEYCHAINS[@]}" >/dev/null 2>&1 || true
    if codesign --force --deep --sign "Live Interpreter Dev" "$APP_BUNDLE" 2>/dev/null; then
      SIGN_IDENTITY="Live Interpreter Dev"
    fi
  fi
fi
if [ "$SIGN_IDENTITY" = "-" ]; then
  codesign --force --deep --sign - "$APP_BUNDLE"
fi
echo "    Signed with: $SIGN_IDENTITY"
codesign --verify --deep --strict "$APP_BUNDLE"

DMG_PATH="$ROOT/dist/LiveInterpreter-v${VERSION}-desktop-macOS-${ARCH}.dmg"
rm -f "$DMG_PATH"
STAGE="$ROOT/build/dmg_desktop_stage"
rm -rf "$STAGE"
mkdir -p "$STAGE"
cp -R "$APP_BUNDLE" "$STAGE/"
ln -s /Applications "$STAGE/Applications"
hdiutil create -volname "Live Interpreter ${VERSION}" -srcfolder "$STAGE" -ov -format UDZO "$DMG_PATH"

echo "Build complete!"
echo "  App: $APP_BUNDLE"
echo "  DMG: $DMG_PATH"
