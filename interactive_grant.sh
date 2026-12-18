#!/bin/sh
# Run from Terminal. Each step requests Location authorization for one test
# bundle and waits up to 30 s. Click "Allow" if a prompt appears; note which
# steps showed a prompt. Results are appended to results/interactive.jsonl.
HERE=$(cd "$(dirname "$0")" && pwd); B=$HERE/build
mkdir -p "$HERE/results"
run() {
  label=$1; py=$2
  echo; echo "=== $label  ($py)"
  echo "    -> watch for a Location prompt; click Allow if one appears"
  out=$(PYTHONPATH="$HERE/deps" "$py" "$HERE/locprobe.py" --request --json)
  echo "$out" | python3 -c 'import json,sys; d=json.load(sys.stdin); print("    bundle_id=%s status=%s scan=%s" % (d["bundle_id"], d["status_after_request"], d["scan"]))'
  printf '{"label":"%s",%s\n' "$label" "${out#\{}" >> "$HERE/results/interactive.jsonl"
  printf "    Did a prompt appear? [y/n] "; read ans
  echo "{\"label\":\"$label\",\"prompt_seen\":\"$ans\"}" >> "$HERE/results/interactive.jsonl"
}
run "A unsigned copy in .app (#734 style)" "$B/A_copy.app/Contents/MacOS/python3.12"
run "I per-install Python.app + launcher"  "$B/pbs-launcher/bin/python3.12"
run "J per-venv Python.app + launcher"     "$B/venv-j/bin/python"
run "N per-venv, no usage description"     "$B/venv-n/bin/python"
echo; echo "Now open System Settings > Privacy & Security > Location Services"
echo "and note which of these appear: A_copy, Python (I/J/N show as python3.12 or bundle name)."
