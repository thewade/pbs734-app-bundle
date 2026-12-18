#!/bin/sh
# probe_with_logs.sh PYTHON [locprobe args]: run locprobe and show what
# locationd / airportd recorded for that process.
PY=$1; shift
HERE=$(cd "$(dirname "$0")" && pwd)
START=$(date '+%Y-%m-%d %H:%M:%S')
PYTHONPATH="$HERE/deps${PYTHONPATH:+:$PYTHONPATH}" "$PY" "$HERE/locprobe.py" "$@"
CODE=$?
sleep 1
/usr/bin/log show --start "$START" --style compact --info --debug \
  --predicate '(process == "locationd" AND (eventMessage CONTAINS "freshAuthorizationContext" OR eventMessage CONTAINS "get_verified_requirement" OR eventMessage CONTAINS[c] "prompt")) OR (process == "airportd" AND eventMessage CONTAINS "BEGIN REQ" AND eventMessage CONTAINS[c] "proc=python")' 2>/dev/null \
  | grep -v -e WiFiAgent -e '^Timestamp' | sed 's/\\134//g' \
  | sed -E 's/.*"Client":"[^:]*:([^"]*)".*"EffectiveRegistration":"([^"]*)".*/  locationd client=\1 registration=\2/; s/.*(proc=[^ ]+ bundleID=[^ ]+ codesignID=[^ ]+).*/  airportd \1/; s/.*get_verified_requirement: ([^"]*)", .*"str":"([^"]*)".*/  locationd verify: \1 req=\2/' \
  | sort -u | cut -c1-220
exit $CODE
