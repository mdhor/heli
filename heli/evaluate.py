"""Evaluering: spill av loggede observasjoner, finn faktiske landinger og mål treff, bom og varslingstid.

python -m heli.evaluate --log-dir logs [--since-hours 24] [--grid]
"""
from __future__ import annotations

import argparse
import collections
import datetime as dt
import glob
import itertools
import json
import statistics
import time
from pathlib import Path
try:
    from zoneinfo import ZoneInfo
    OSLO = ZoneInfo("Europe/Oslo")
except Exception:  # noqa: BLE001  (Windows uten tzdata: bruk lokal tid)
    OSLO = None

from .core import HELIPAD, Params, Point, Track, assess, detect_landing, haversine_km


def load_obs(log_dir: str, since: float = 0):
    rows = []
    for fn in sorted(glob.glob(str(Path(log_dir) / "obs-*.jsonl"))):
        with open(fn, encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if r["ts"] >= since:
                    rows.append(r)
    rows.sort(key=lambda r: r["ts"])
    return rows


def replay(rows, prm: Params):
    tracks: dict[str, Track] = {}
    alerts, landings = [], []
    for r in rows:
        now = r["ts"]
        for h in r["helis"]:
            tr = tracks.get(h["hex"]) or Track(hex=h["hex"], flight=h.get("f", ""), reg=h.get("r", ""), typ=h.get("t", ""))
            p = Point(t=now, lat=h["lat"], lon=h["lon"], alt=h["alt"], gs=h["gs"], track=h["trk"])
            if tr.points and now - tr.last.t > 1800:
                tr = Track(hex=h["hex"], flight=h.get("f", ""), reg=h.get("r", ""), typ=h.get("t", ""))
            tr.add(p)
            tracks[h["hex"]] = tr
            res = assess(tr, now, prm)
            if res and res.get("would") and not (tr.alerted_at and now - tr.alerted_at < prm.realert_after_s):
                tr.alerted_at = now
                alerts.append({"ts": now, "hex": h["hex"], "reg": tr.reg, "f": tr.flight, **res})
            if detect_landing(tr) and not (tr.landed_at and now - tr.landed_at < 1800):
                tr.landed_at = now
                landings.append({"ts": now, "hex": h["hex"], "reg": tr.reg, "f": tr.flight})
    return alerts, landings


def score(alerts, landings, max_lead_min=60):
    """Hvert varsel kan bare telle for én landing (den første etter varselet)."""
    used, leads, missed = set(), [], []
    for L in sorted(landings, key=lambda x: x["ts"]):
        cands = [i for i, a in enumerate(alerts) if i not in used
                 and a["hex"] == L["hex"] and 0 <= L["ts"] - a["ts"] <= max_lead_min * 60]
        if cands:
            i = min(cands, key=lambda i: alerts[i]["ts"])
            used.update(cands)  # senere varsler for samme innflyging er ikke falske
            leads.append((L["ts"] - alerts[i]["ts"]) / 60)
        else:
            missed.append(L)
    fps = [a for i, a in enumerate(alerts) if i not in used]
    return {
        "landinger": len(landings),
        "varsler": len(alerts),
        "treff": len(leads),
        "bom (ingen varsel)": len(missed),
        "falske varsler": len(fps),
        "median varslingstid min": round(statistics.median(leads), 1) if leads else None,
        "min varslingstid min": round(min(leads), 1) if leads else None,
        "andel 20+ min": round(sum(1 for x in leads if x >= 20) / len(leads), 2) if leads else None,
        "_fps": fps, "_missed": missed, "_leads": leads,
    }


def fmt_ts(ts):
    return dt.datetime.fromtimestamp(ts, OSLO).strftime("%d.%m %H:%M")


def report(log_dir: str, since_hours: float | None, grid: bool):
    since = time.time() - since_hours * 3600 if since_hours else 0
    rows = load_obs(log_dir, since)
    out = [f"# Evaluering ({len(rows)} observasjoner med helikopter"
           + (f", siste {since_hours} t" if since_hours else "") + ")", ""]
    base = Params()
    a, l = replay(rows, base)
    s = score(a, l)
    out.append("## Nåværende parametre")
    out += [f"- {k}: {v}" for k, v in s.items() if not k.startswith("_")]
    if s["_fps"]:
        out.append("\nFalske varsler:")
        out += [f"- {fmt_ts(x['ts'])} {x['reg'] or x['hex']} {x['f']} {x['dist_km']:.1f} km, ETA {x['eta_min']:.0f} min" for x in s["_fps"]]
    if s["_missed"]:
        out.append("\nLandinger uten varsel:")
        out += [f"- {fmt_ts(x['ts'])} {x['reg'] or x['hex']} {x['f']}" for x in s["_missed"]]
    if grid and l:
        out.append("\n## Parametersøk (beste 5)")
        res = []
        for w, off, ap in itertools.product([25, 30, 35], [15, 20, 25, 35], [60, 90, 150]):
            prm = Params(window_min=w, max_heading_off=off, min_approach_s=ap)
            s2 = score(*replay(rows, prm))
            res.append((s2["treff"] - 1.5 * s2["falske varsler"], prm, s2))
        res.sort(key=lambda x: -x[0])
        for sc, prm, s2 in res[:5]:
            out.append(f"- vindu {prm.window_min}, kurs ±{prm.max_heading_off}, tilnærming {prm.min_approach_s}s: "
                       f"treff {s2['treff']}/{s2['landinger']}, falske {s2['falske varsler']}, median {s2['median varslingstid min']} min")
    # driftsstatus fra polleren
    ev = collections.Counter()
    for fn in sorted(glob.glob(str(Path(log_dir) / "status-*.jsonl"))):
        for line in open(fn, encoding="utf-8"):
            try:
                r = json.loads(line)
            except json.JSONDecodeError:
                continue
            if r["ts"] >= since:
                ev[r.get("event")] += 1
                if r.get("event") == "start":
                    ev["ntfy_configured=" + str(r.get("ntfy_configured"))] += 1
    if ev:
        out.append("\n## Drift")
        out += [f"- {k}: {v}" for k, v in sorted(ev.items())]
    # helikoptre sett
    seen = {}
    for r in rows:
        for h in r["helis"]:
            k = h.get("r") or h["hex"]
            d = seen.setdefault(k, {"f": set(), "t": h.get("t"), "min_d": 1e9, "n": 0})
            d["f"].add(h.get("f") or "")
            d["min_d"] = min(d["min_d"], h["d"])
            d["n"] += 1
    out.append("\n## Helikoptre sett")
    for k, d in sorted(seen.items(), key=lambda x: x[1]["min_d"]):
        out.append(f"- {k} ({d['t']}) kallesignal {','.join(sorted(x for x in d['f'] if x)) or '-'}: nærmest {d['min_d']:.1f} km, {d['n']} obs")
    return "\n".join(out)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--log-dir", default="logs")
    ap.add_argument("--since-hours", type=float)
    ap.add_argument("--grid", action="store_true")
    a = ap.parse_args(argv)
    print(report(a.log_dir, a.since_hours, a.grid))


if __name__ == "__main__":
    main()
