#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "$0")" && pwd)"
cd "$ROOT"

APP_NAME="LiveInterpreter"
VERSION="0.8.1"
ARCH="$(uname -m)"
TARGET="arm64-apple-macosx14.2"
if [[ "$ARCH" != "arm64" ]]; then
  TARGET="x86_64-apple-macosx14.2"
fi

# Pick a macOS SDK matching the installed Swift compiler (avoid mismatch with newer beta SDKs).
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

# 1. Compile native macOS CoreAudio ProcessAudio helper
echo "==> Compiling tools/ProcessAudio..."
mkdir -p "$ROOT/tools"
swiftc -O -sdk "$SDK_PATH" -target "$TARGET" \
  "$ROOT/macos/ProcessAudio.swift" \
  -framework AppKit -framework CoreAudio -framework AudioToolbox \
  -o "$ROOT/tools/ProcessAudio"

# 2. Compile native macOS AppKit/CoreText SubtitleOverlay helper
echo "==> Compiling tools/SubtitleOverlay..."
swiftc -O -sdk "$SDK_PATH" -target "$TARGET" \
  "$ROOT/macos/SubtitleOverlay.swift" \
  -framework AppKit -framework CoreGraphics -framework CoreText \
  -o "$ROOT/tools/SubtitleOverlay"

# 3. Generate macOS AppIcon.icns
echo "==> Generating AppIcon.icns..."
BUILD_TMP="$ROOT/build/mac_tmp"
rm -rf "$BUILD_TMP"
mkdir -p "$BUILD_TMP"
swiftc -O -sdk "$SDK_PATH" -target "$TARGET" \
  "$ROOT/macos/generate_icon.swift" \
  -framework AppKit -framework CoreGraphics \
  -o "$BUILD_TMP/generate_icon"
"$BUILD_TMP/generate_icon" "$BUILD_TMP/AppIcon.iconset"
iconutil -c icns "$BUILD_TMP/AppIcon.iconset" -o "$BUILD_TMP/AppIcon.icns"

# 4. Freeze Python backend with PyInstaller (.venv312)
PYTHON_BIN="${LIVE_INTERPRETER_MAC_PYTHON:-$ROOT/.venv312/bin/python}"
PYINSTALLER_BIN="${LIVE_INTERPRETER_MAC_PYINSTALLER:-$ROOT/.venv312/bin/pyinstaller}"
if [[ ! -x "$PYINSTALLER_BIN" ]]; then
  echo "Error: PyInstaller not found at $PYINSTALLER_BIN. Run uv venv --python 3.12 .venv312 && uv pip install -r requirements-cloud.txt pyinstaller" >&2
  exit 1
fi
echo "==> Freezing LiveInterpreterBackend with PyInstaller ($("$PYTHON_BIN" --version))..."
"$PYINSTALLER_BIN" --noconfirm --clean "$ROOT/LiveInterpreterBackendMac.spec"

# 5. Compile native SwiftUI frontend binary
echo "==> Compiling LiveInterpreter SwiftUI macOS app..."
APP_BUNDLE="$ROOT/dist/${APP_NAME}.app"
rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" \
         "$APP_BUNDLE/Contents/Resources/backend" \
         "$APP_BUNDLE/Contents/Resources/tools" \
         "$APP_BUNDLE/Contents/Resources/hotwords" \
         "$APP_BUNDLE/Contents/Resources/edge_extension"

swiftc -O -sdk "$SDK_PATH" -target "$TARGET" \
  -parse-as-library \
  "$ROOT/macos/LiveInterpreterMac/Models.swift" \
  "$ROOT/macos/LiveInterpreterMac/KeychainStore.swift" \
  "$ROOT/macos/LiveInterpreterMac/BackendController.swift" \
  "$ROOT/macos/LiveInterpreterMac/ContentView.swift" \
  "$ROOT/macos/LiveInterpreterMac/LiveInterpreterApp.swift" \
  -framework AppKit -framework SwiftUI -framework Security -framework Combine \
  -o "$APP_BUNDLE/Contents/MacOS/${APP_NAME}"

# 6. Assemble .app bundle resources
echo "==> Assembling ${APP_BUNDLE}..."
cp "$ROOT/macos/Info.plist" "$APP_BUNDLE/Contents/Info.plist"
# Local builds are ad-hoc signed, so their Keychain ACL changes on every rebuild.
# Mark the bundle as a development build: it then reads the API key from a 0600
# file instead of the Keychain. Release builds must not set this key.
if [ "${LIVE_INTERPRETER_RELEASE:-0}" != "1" ]; then
  /usr/libexec/PlistBuddy -c "Add :LIDevBuild bool true" "$APP_BUNDLE/Contents/Info.plist" 2>/dev/null \
    || /usr/libexec/PlistBuddy -c "Set :LIDevBuild true" "$APP_BUNDLE/Contents/Info.plist"
fi
cp "$BUILD_TMP/AppIcon.icns" "$APP_BUNDLE/Contents/Resources/AppIcon.icns"
cp -R "$ROOT/dist/LiveInterpreterBackend/." "$APP_BUNDLE/Contents/Resources/backend/"
cp "$ROOT/tools/ProcessAudio" "$APP_BUNDLE/Contents/Resources/tools/ProcessAudio"
cp "$ROOT/tools/SubtitleOverlay" "$APP_BUNDLE/Contents/Resources/tools/SubtitleOverlay"
chmod +x "$APP_BUNDLE/Contents/Resources/tools/ProcessAudio" \
         "$APP_BUNDLE/Contents/Resources/tools/SubtitleOverlay" \
         "$APP_BUNDLE/Contents/Resources/backend/LiveInterpreterBackend"
cp "$ROOT/hotwords/yumemita_bangdream_strict.txt" "$APP_BUNDLE/Contents/Resources/hotwords/"
cp "$ROOT/hotwords/yumemita_bangdream.txt" "$APP_BUNDLE/Contents/Resources/hotwords/"
cp "$ROOT/hotwords/yumemita_background.md" "$APP_BUNDLE/Contents/Resources/hotwords/"
cp -R "$ROOT/edge_extension/." "$APP_BUNDLE/Contents/Resources/edge_extension/"

# 7. Codesign.
#
# macOS ties the Keychain ACL *and* the TCC grant ("record system audio") to the
# signature. An ad-hoc signature changes on every rebuild, so those grants were
# revoked each time -- one system prompt per rebuild, and no audio until it was
# answered. A stable self-signed development identity fixes both; it is created
# on demand in its own keychain (see macos/dev-signing.sh).
echo "==> Codesigning ${APP_BUNDLE}..."
SIGN_IDENTITY="-"
if [ "${LIVE_INTERPRETER_ADHOC:-0}" != "1" ] && [ -x "$ROOT/macos/dev-signing.sh" ]; then
  DEV_KEYCHAIN="$("$ROOT/macos/dev-signing.sh" 2>/dev/null | tail -1)"
  if [ -n "$DEV_KEYCHAIN" ] && [ -f "$DEV_KEYCHAIN" ]; then
    DEV_PASSWORD="$(cat "$(dirname "$DEV_KEYCHAIN")/keychain-password" 2>/dev/null)"
    security unlock-keychain -p "$DEV_PASSWORD" "$DEV_KEYCHAIN" >/dev/null 2>&1 || true
    # codesign only looks in the user search list; append our dev keychain
    # without wiping other keychains the developer already configured.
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
  echo "    (no stable identity; falling back to ad-hoc -- Keychain and audio"
  echo "     permissions will be asked again after every rebuild)"
  codesign --force --deep --sign - "$APP_BUNDLE"
fi
codesign --verify --deep --strict "$APP_BUNDLE"

# 8. Build distributable DMG
DMG_PATH="$ROOT/dist/${APP_NAME}-v${VERSION}-macOS-${ARCH}.dmg"
rm -f "$DMG_PATH"
DMG_STAGE="$BUILD_TMP/dmg_stage"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
cp -R "$APP_BUNDLE" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"
echo "==> Creating DMG: ${DMG_PATH}..."
hdiutil create -volname "Live Interpreter ${VERSION}" \
  -srcfolder "$DMG_STAGE" \
  -ov -format UDZO "$DMG_PATH"

echo ""
echo "Build complete!"
echo "  App: $APP_BUNDLE"
echo "  DMG: $DMG_PATH"
