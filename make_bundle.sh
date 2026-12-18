#!/bin/sh
# Wrap a python-build-standalone (uv-managed) install in a minimal .app.
#
#   make_bundle.sh SRC_INSTALL DEST.app BUNDLE_ID [options]
#
#   --exe copy|hardlink|symlink   how Contents/MacOS/<python> is created (copy)
#   --lib symlink|copy|none       how Contents/lib is provided (symlink);
#                                 none: DEST.app sits inside SRC_INSTALL and
#                                 Python finds SRC_INSTALL/lib by walking up
#   --no-usage                    omit NSLocation*UsageDescription keys
#   --sign none|adhoc             re-sign the bundle afterwards (none)
#
# SRC_INSTALL is e.g. ~/.local/share/uv/python/cpython-3.12.13-macos-aarch64-none
# The interpreter is used unmodified unless --sign adhoc is given.
set -eu

SRC=$1; APP=$2; ID=$3; shift 3
EXE_MODE=copy; LIB_MODE=symlink; USAGE=1; SIGN=none
while [ $# -gt 0 ]; do
  case $1 in
    --exe) EXE_MODE=$2; shift 2 ;;
    --lib) LIB_MODE=$2; shift 2 ;;
    --no-usage) USAGE=0; shift ;;
    --sign) SIGN=$2; shift 2 ;;
    *) echo "unknown option $1" >&2; exit 64 ;;
  esac
done

SRC=$(cd "$SRC" && pwd -P)
PY=$(cd "$SRC/bin" && ls python3.[0-9]* | grep -E '^python3\.[0-9]+$' | head -1)
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS"

case $EXE_MODE in
  copy)     cp "$SRC/bin/$PY" "$APP/Contents/MacOS/$PY" ;;
  hardlink) ln "$SRC/bin/$PY" "$APP/Contents/MacOS/$PY" ;;
  symlink)  ln -s "$SRC/bin/$PY" "$APP/Contents/MacOS/$PY" ;;
esac

# The interpreter finds its stdlib (and rpath dylibs) via ../lib.
case $LIB_MODE in
  symlink) ln -s "$SRC/lib" "$APP/Contents/lib" ;;
  copy)    cp -R "$SRC/lib" "$APP/Contents/lib" ;;
  none)    ;;
esac

USAGE_KEYS=""
if [ $USAGE = 1 ]; then
  USAGE_KEYS="
  <key>NSLocationUsageDescription</key><string>Read Wi-Fi scan results.</string>
  <key>NSLocationWhenInUseUsageDescription</key><string>Read Wi-Fi scan results.</string>"
fi

cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleIdentifier</key><string>$ID</string>
  <key>CFBundleExecutable</key><string>$PY</string>
  <key>CFBundleName</key><string>$(basename "$APP" .app)</string>
  <key>CFBundlePackageType</key><string>APPL</string>$USAGE_KEYS
</dict>
</plist>
EOF

if [ "$SIGN" = adhoc ]; then
  # Signs Contents/MacOS/<python> with the bundle id as identifier and binds
  # Info.plist. Modifies the copied binary only (never the uv install).
  [ "$EXE_MODE" = copy ] || { echo "--sign adhoc needs --exe copy" >&2; exit 64; }
  codesign --force --sign - --identifier "$ID" "$APP"
fi

echo "$APP/Contents/MacOS/$PY"
