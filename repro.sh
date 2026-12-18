#!/bin/sh
# Reproducer for astral-sh/python-build-standalone#734 (Location Services).
#
#   ./repro.sh [--version 3.12] [--dest DIR] [--id BUNDLE_ID] [--request]
#
# 1. Probes the unmodified uv-managed interpreter (before).
# 2. Copies the install to DIR (default /Users/Shared/pbs734-repro, which must
#    be outside your home folder) and adds DIR/<install>/Python.app containing
#    a copy of the same python3.X binary, an Info.plist, and an ad-hoc
#    signature whose identifier is the bundle id. Nothing else is changed.
# 3. Probes the bundled binary (after). With --request it asks for Location
#    authorization (click Allow), then probes again.
#
# Needs: macOS, uv, Wi-Fi on. Writes only under DIR and ./deps-<version>.
set -eu

VERSION=3.12; DEST=/Users/Shared/pbs734-repro; ID=""; REQUEST=0
while [ $# -gt 0 ]; do
  case $1 in
    --version) VERSION=$2; shift 2 ;;
    --dest) DEST=$2; shift 2 ;;
    --id) ID=$2; shift 2 ;;
    --request) REQUEST=1; shift ;;
    *) echo "unknown option $1" >&2; exit 64 ;;
  esac
done

HERE=$(cd "$(dirname "$0")" && pwd)
ORIG=$(uv python find --managed-python "$VERSION")
ORIG=$(python3 -c 'import os,sys;print(os.path.realpath(sys.argv[1]))' "$ORIG")
INSTALL=$(dirname "$(dirname "$ORIG")")
NAME=$(basename "$INSTALL")
EXE=$(basename "$ORIG")
[ -n "$ID" ] || ID="dev.pbs734.repro.$(echo "$NAME" | tr -c 'a-zA-Z0-9.\n' '-')"

DEPS="$HERE/deps-$VERSION"
[ -d "$DEPS" ] || uv pip install -q --target "$DEPS" --python "$ORIG" pyobjc-framework-CoreWLAN

echo "install:   $INSTALL"
echo "bundle id: $ID"
mkdir -p "$DEST"
COPY="$DEST/$NAME"
rm -rf "$COPY"
cp -R "$INSTALL" "$COPY"
APP="$COPY/Python.app"
mkdir -p "$APP/Contents/MacOS"
cp "$COPY/bin/$EXE" "$APP/Contents/MacOS/$EXE"
cat > "$APP/Contents/Info.plist" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>CFBundleIdentifier</key><string>$ID</string>
  <key>CFBundleExecutable</key><string>$EXE</string>
  <key>CFBundleName</key><string>Python ($NAME)</string>
  <key>CFBundlePackageType</key><string>APPL</string>
</dict></plist>
EOF
codesign --force --sign - --identifier "$ID" "$APP"
codesign --verify --strict "$APP"
BUNDLED="$APP/Contents/MacOS/$EXE"
# locationd picks up a new bundle path asynchronously (~1-2 s).
sleep 5

probe() {
  PYTHONPATH="$DEPS" "$1" "$HERE/locprobe.py" --json $2 | python3 -c '
import json, sys
d = json.load(sys.stdin)
st = d.get("status_after_request", d["status_after_runloop"])
print("  %-8s bundle_id=%s signing_id=%s status=%s ssid=%d bssid=%d/%d" % (
    sys.argv[1], d["bundle_id"], d["codesign"].get("Identifier"), st,
    d["scan"]["ssid"], d["scan"]["bssid"], d["scan"]["networks"]))' "$3" || true
}

echo
echo "Same python3.X bytes, before and after bundling:"
probe "$ORIG" "" before
probe "$BUNDLED" "" after
if [ $REQUEST = 1 ]; then
  echo "Requesting authorization: click Allow on the prompt."
  probe "$BUNDLED" --request request
  probe "$BUNDLED" "" after
fi
