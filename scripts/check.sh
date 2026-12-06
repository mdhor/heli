#!/usr/bin/env bash
# Sikkerhetsnett før push til main: enhetstester + backtest mot all data i data-grenen.
# Bruk: scripts/check.sh <mappe med data-grenen>   (skriver evaluering til stdout)
set -euo pipefail
DATA=${1:?data-mappe}
python3 -m unittest -q 2>&1 | tail -3
TMP=$(mktemp -d)
cp "$DATA"/logs/obs-*.jsonl "$DATA"/logs/status-*.jsonl "$TMP"/ 2>/dev/null || true
for f in "$DATA"/history/obs-hist-*.jsonl; do [ -e "$f" ] && cp "$f" "$TMP/obs-$(basename "$f")"; done
python3 -m heli.evaluate --log-dir "$TMP" --grid
