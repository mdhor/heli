"""Poller: sjekker luftrommet jevnlig og varsler via ntfy før helikopter lander på St. Olavs.

Kjør:  python -m heli.poller --config config.json
Prøvemodus (ingen varsler, bare logg):  --dry-run
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from zoneinfo import ZoneInfo

from .core import (HELIPAD, Params, Point, Track, assess, detect_landing, detect_mission_departure, fetch,
                   haversine_km, is_helicopter, point_from_ac)

EXIT_BLOCKED = 3  # adsb.lol har avvist (429) i over blocked_exit_s; ny maskin/IP trengs

DEFAULTS = {
    "ntfy_server": "https://ntfy.sh",
    "ntfy_topic": "",
    "interval_s": 20,
    "radius_nm": 100,
    "log_dir": "logs",
    "dry_run": False,
    "params": {},
}


def load_config(path: str | None) -> dict:
    cfg = dict(DEFAULTS)
    if path and Path(path).exists():
        cfg.update(json.loads(Path(path).read_text(encoding="utf-8")))
    if os.environ.get("NTFY_TOPIC"):
        cfg["ntfy_topic"] = os.environ["NTFY_TOPIC"]
    return cfg


class Logger:
    def __init__(self, log_dir: str):
        self.dir = Path(log_dir)
        self.dir.mkdir(parents=True, exist_ok=True)

    def write(self, kind: str, rec: dict):
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        rec = {"ts": round(time.time(), 1), "kind": kind, **rec}
        with open(self.dir / f"{kind}-{day}.jsonl", "a", encoding="utf-8") as f:
            f.write(json.dumps(rec, ensure_ascii=False) + "\n")


def ntfy(cfg: dict, title: str, msg: str, prio: str = "high", click: str | None = None):
    if not cfg.get("ntfy_topic"):
        return
    body = {"topic": cfg["ntfy_topic"], "title": title, "message": msg, "tags": ["helicopter"],
            "priority": {"default": 3, "high": 4, "urgent": 5}.get(prio, 4)}
    if click:
        body["click"] = click
    req = urllib.request.Request(cfg["ntfy_server"].rstrip("/"), data=json.dumps(body).encode("utf-8"),
                                 headers={"Content-Type": "application/json"}, method="POST")
    urllib.request.urlopen(req, timeout=15).read()


def error_backoff_s(fails: int, interval_s: float) -> float:
    """Ventetid etter nettverksfeil (ikke 429). adsb.lol gir korte TLS-timeouts på kveldstid som går over
    ved neste forsøk, så de første 3 feilene prøver vi igjen etter vanlig intervall; deretter dobling."""
    if fails <= 3:
        return interval_s
    return min(300.0, interval_s * 2 ** min(fails - 3, 4))


def is_quiet(cfg: dict, now: float) -> bool:
    """Stilletid, f.eks. {"days": [0,1,2,3,4], "start": "08:00", "end": "16:00"} (0 = mandag, lokal tid)."""
    q = cfg.get("quiet")
    if not q:
        return False
    t = dt.datetime.fromtimestamp(now, ZoneInfo("Europe/Oslo"))
    if t.weekday() not in q.get("days", range(7)):
        return False
    hm = t.strftime("%H:%M")
    return q["start"] <= hm < q["end"]


def label(tr: Track) -> str:
    parts = [x for x in (tr.flight, tr.reg, tr.typ) if x]
    return " / ".join(parts) or tr.hex


def run(cfg: dict, max_runtime_s: float | None = None):
    prm = Params(**cfg.get("params", {}))
    log = Logger(cfg["log_dir"])
    tracks: dict[str, Track] = {}
    started = time.time()
    fails = 0
    polls = 0
    blocked_since = None
    last_hb = time.time()
    log.write("status", {"event": "start", "dry_run": cfg["dry_run"], "ntfy_configured": bool(cfg.get("ntfy_topic")), "params": prm.__dict__})
    alive = os.environ.get("HELI_ALIVE_FILE")
    while True:
        loop_t = time.time()
        if alive:
            Path(alive).touch()  # vaktbikkja i ci_poll.sh restarter polleren hvis denne blir gammel
        if max_runtime_s and loop_t - started > max_runtime_s:
            log.write("status", {"event": "stop", "reason": "max_runtime"})
            return
        try:
            acs = fetch(cfg["radius_nm"])
            fails = 0
            blocked_since = None
        except urllib.error.HTTPError as e:
            fails += 1
            retry = e.headers.get("Retry-After") if e.headers else None
            event = "rate_limited" if e.code == 429 else "fetch_error"
            log.write("status", {"event": event, "http_status": e.code, "retry_after": retry,
                                 "error": str(e)[:300], "fails": fails})
            print(f"{event}: HTTP {e.code} (retry-after {retry})", file=sys.stderr, flush=True)
            if e.code == 429:
                blocked_since = blocked_since or time.time()
                if time.time() - blocked_since > cfg.get("blocked_exit_s", 600):
                    log.write("status", {"event": "exit_blocked", "blocked_min": round((time.time() - blocked_since) / 60, 1)})
                    sys.exit(EXIT_BLOCKED)
            wait = float(retry) if retry and retry.isdigit() else 60 * min(fails, 3)
            time.sleep(min(300, wait))
            continue
        except Exception as e:  # noqa: BLE001
            fails += 1
            log.write("status", {"event": "fetch_error", "error": f"{type(e).__name__}: {e}"[:300], "fails": fails})
            print(f"fetch_error: {type(e).__name__}: {e}", file=sys.stderr, flush=True)
            time.sleep(error_backoff_s(fails, cfg["interval_s"]))
            continue
        now = time.time()
        polls += 1
        helis = [a for a in acs if is_helicopter(a)]
        if now - last_hb >= 1500:  # litt oftere enn logg-push (30 min), så hver push har noe nytt
            log.write("status", {"event": "heartbeat", "polls": polls, "n_ac": len(acs), "n_heli": len(helis)})
            last_hb, polls = now, 0
        snap = []
        for a in helis:
            p = point_from_ac(a, now)
            if p is None:
                continue
            h = a["hex"]
            tr = tracks.get(h) or Track(hex=h)
            tr.flight = (a.get("flight") or tr.flight or "").strip()
            tr.reg = a.get("r") or tr.reg
            tr.typ = a.get("t") or tr.typ
            if not tr.points or p.t > tr.points[-1].t:
                tr.add(p)
            tracks[h] = tr
            snap.append({"hex": h, "f": tr.flight, "r": tr.reg, "t": tr.typ, "lat": round(p.lat, 5),
                         "lon": round(p.lon, 5), "alt": p.alt, "gs": p.gs, "trk": p.track,
                         "d": round(haversine_km((p.lat, p.lon), HELIPAD), 2)})

            res = assess(tr, now, prm)
            if res and res.get("would"):
                recently = tr.alerted_at and now - tr.alerted_at < prm.realert_after_s
                if not recently:
                    tr.alerted_at, tr.alert_eta_min = now, res["eta_min"]
                    eta_clock = dt.datetime.fromtimestamp(now + res["eta_min"] * 60).strftime("%H:%M")
                    rec = {"hex": h, "label": label(tr), **{k: round(v, 2) for k, v in res.items() if isinstance(v, float)}}
                    quiet = is_quiet(cfg, now)
                    log.write("alert", {**rec, "dry_run": cfg["dry_run"], "quiet": quiet})
                    if not cfg["dry_run"] and not quiet:
                        try:
                            ntfy(cfg, f"Helikopter mot St. Olavs ca. kl. {eta_clock}",
                                 f"{label(tr)} er {res['dist_km']:.0f} km unna, ca. {res['eta_min']:.0f} min til landing.",
                                 click=f"https://globe.adsb.lol/?icao={h}")
                        except Exception as e:  # noqa: BLE001
                            log.write("status", {"event": "ntfy_error", "error": str(e)[:300]})
            if cfg.get("mission_alerts", True) and detect_mission_departure(tr) \
                    and not (tr.mission_at and now - tr.mission_at < 7200):
                tr.mission_at = now
                quiet = is_quiet(cfg, now)
                log.write("mission", {"hex": h, "label": label(tr), "dry_run": cfg["dry_run"], "quiet": quiet})
                if not cfg["dry_run"] and not quiet:
                    try:
                        ntfy(cfg, f"{tr.flight or tr.reg or 'Ambulansehelikopter'} har dratt fra Rosten",
                             "Ute på oppdrag. 2 av 3 slike turer ender på St. Olavs, vanligvis 30-120 min senere.",
                             prio="default", click=f"https://globe.adsb.lol/?icao={h}")
                    except Exception as e:  # noqa: BLE001
                        log.write("status", {"event": "ntfy_error", "error": str(e)[:300]})
            if detect_landing(tr) and not (tr.landed_at and now - tr.landed_at < 1800):
                tr.landed_at = now
                log.write("landing", {"hex": h, "label": label(tr), "alerted_at": tr.alerted_at,
                                      "lead_min": round((now - tr.alerted_at) / 60, 1) if tr.alerted_at else None})
        if snap:
            log.write("obs", {"n_ac": len(acs), "helis": snap})
        # rydd gamle spor
        for h in [h for h, t in tracks.items() if now - t.last.t > 1800]:
            del tracks[h]
        time.sleep(max(1.0, cfg["interval_s"] - (time.time() - loop_t)))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--config", default="config.json")
    ap.add_argument("--dry-run", action="store_true")
    ap.add_argument("--max-runtime-min", type=float)
    ap.add_argument("--log-dir")
    ap.add_argument("--test-ntfy", action="store_true", help="send en testmelding og avslutt")
    a = ap.parse_args(argv)
    cfg = load_config(a.config)
    if a.dry_run:
        cfg["dry_run"] = True
    if a.log_dir:
        cfg["log_dir"] = a.log_dir
    if a.test_ntfy:
        if not cfg.get("ntfy_topic"):
            sys.exit("ntfy_topic/NTFY_TOPIC er ikke satt")
        ntfy(cfg, "Test fra helikopter-ntfy", "Hvis du ser dette, virker varslene.", prio="default")
        print("sendt")
        return
    run(cfg, a.max_runtime_min * 60 if a.max_runtime_min else None)


if __name__ == "__main__":
    sys.exit(main())
