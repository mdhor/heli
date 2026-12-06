#!/usr/bin/env bash
# $1 = YYYY-MM-DD. Laster ned adsb.lol globe_history for dagen og lager out/obs-hist-<dato>.jsonl
set -euo pipefail
D="$1"; Y="${D:0:4}"; TAG="v${D//-/.}-planes-readsb-prod-0"
mkdir -p dl out traces
gh release download "$TAG" --repo "adsblol/globe_history_$Y" --dir dl || { echo "fant ikke $TAG"; exit 0; }
ls -la dl
# Arkivet er delt i flere filer (.tar.aa, .tar.ab ...). Vi trenger bare norske spor (hex 47xxxx).
cat $(ls dl/* | sort) | tar -x -C traces --wildcards '*trace_full_47*' 2>/dev/null || true
rm -rf dl
python3 -m heli.history traces "out/obs-hist-$D.jsonl"
