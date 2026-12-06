"""Gjør om adsb.lol sine historiske sporfiler (globe_history) til samme obs-format som polleren logger,
slik at evalueringen kan kjøres på uker med ekte data.

python -m heli.history <mappe med trace_full_*.json> <utfil.jsonl> [--step 20]
"""
from __future__ import annotations

import argparse
import collections
import gzip
import json
import sys
from pathlib import Path

from .core import HELI_TYPES, HELIPAD, haversine_km

RADIUS_KM = 185  # 100 nm, som polleren


def read_trace(path: Path):
    raw = path.read_bytes()
    try:
        raw = gzip.decompress(raw)
    except OSError:
        pass
    return json.loads(raw)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("trace_dir")
    ap.add_argument("out")
    ap.add_argument("--step", type=int, default=20)
    a = ap.parse_args(argv)
    buckets = collections.defaultdict(list)
    n_files = n_heli = 0
    for p in Path(a.trace_dir).rglob("trace_full_*.json"):
        n_files += 1
        try:
            d = read_trace(p)
        except Exception:  # noqa: BLE001
            continue
        t = (d.get("t") or "").upper()
        cat = None
        for pt in d.get("trace", [])[:50]:
            if len(pt) > 8 and isinstance(pt[8], dict) and pt[8].get("category"):
                cat = pt[8]["category"]
                break
        if t not in HELI_TYPES and cat != "A7":
            continue
        base = d["timestamp"]
        used = False
        last_bucket = None
        for pt in d["trace"]:
            ts, lat, lon, alt, gs, trk = base + pt[0], pt[1], pt[2], pt[3], pt[4], pt[5]
            if lat is None:
                continue
            dist = haversine_km((lat, lon), HELIPAD)
            if dist > RADIUS_KM:
                continue
            b = int(ts // a.step) * a.step
            if b == last_bucket:
                continue
            last_bucket = b
            used = True
            buckets[b].append({"hex": d["icao"], "f": ((pt[8] or {}).get("flight", "") if len(pt) > 8 and isinstance(pt[8], dict) else "").strip(),
                               "r": d.get("r", ""), "t": t, "lat": round(lat, 5), "lon": round(lon, 5),
                               "alt": None if alt == "ground" else alt, "gs": gs, "trk": trk, "d": round(dist, 2)})
        n_heli += used
    with open(a.out, "w", encoding="utf-8") as f:
        for b in sorted(buckets):
            f.write(json.dumps({"ts": b, "kind": "obs", "src": "history", "helis": buckets[b]}) + "\n")
    print(f"{n_files} sporfiler, {n_heli} helikoptre i området, {len(buckets)} tidssteg", file=sys.stderr)


if __name__ == "__main__":
    main()
