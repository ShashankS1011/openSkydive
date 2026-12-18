#!/usr/bin/env bash
# Builds the macOS screen stream helper (bridge/native/screen-stream) that
# bridge/openskydive_bridge/screen_stream.py starts, and wraps it in a small app bundle.
# Output: build/native/OpenSkydiveScreenStream.app (macOS only; needs the Command Line Tools).
#
# macOS records a Screen Recording grant against the code's designated requirement. A plain
# `swift build` output is ad-hoc signed and its designated requirement is its own cdhash, so every
# rebuild would lose the grant. Here the bundle is ad-hoc signed with a fixed identifier and a
# designated requirement of just that identifier, so a grant survives rebuilds. (Trade-off: any
# local ad-hoc code claiming this identifier satisfies it. Fine for development; a release signs
# with a Developer ID instead.) The identifier is the one PR #6's capture helper used, so a grant
# already given to that helper also covers this one.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
[ "$(uname)" = "Darwin" ] || { echo "The screen stream helper is macOS only." >&2; exit 1; }
xcrun --find swift >/dev/null 2>&1 || { echo "Needs the Command Line Tools: xcode-select --install" >&2; exit 1; }
ID="${OPENSKYDIVE_SCREEN_STREAM_ID:-dev.thinkflowlab.openskydive.capture}"
SRC="$ROOT/bridge/native/screen-stream"
APP="$ROOT/build/native/OpenSkydiveScreenStream.app"
EXE=openskydive-screen-stream
swift build -c release --package-path "$SRC" --scratch-path "$ROOT/build/native/.swift-build"
mkdir -p "$APP/Contents/MacOS"
cp "$ROOT/build/native/.swift-build/release/$EXE" "$APP/Contents/MacOS/$EXE"
cat > "$APP/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$ID</string>
  <key>CFBundleName</key><string>OpenSkydiveScreenStream</string>
  <key>CFBundleExecutable</key><string>$EXE</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleShortVersionString</key><string>0.1</string>
  <key>CFBundleVersion</key><string>1</string>
  <key>LSMinimumSystemVersion</key><string>14.0</string>
  <key>LSUIElement</key><true/>
</dict></plist>
PLIST
if [ -n "${APPLE_SIGNING_IDENTITY:-}" ]; then
  # A real identity: hardened runtime (ScreenCaptureKit needs no entitlement) and the default designated
  # requirement (identifier and team). A grant given to an ad-hoc build is asked for once more.
  codesign --force --sign "$APPLE_SIGNING_IDENTITY" --identifier "$ID" --options runtime --timestamp "$APP"
else
  codesign --force --sign - --identifier "$ID" -r="designated => identifier \"$ID\"" "$APP"
fi
echo "$APP/Contents/MacOS/$EXE"
