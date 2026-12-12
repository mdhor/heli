"""Felles logikk: hente ADS-B, spore helikoptre og forutsi landing på St. Olavs."""
from __future__ import annotations

import json
import math
import time
import urllib.request
from dataclasses import dataclass, field

# St. Olavs hospital, helikopterplass på taket (ca.)
HELIPAD = (63.4199, 10.3856)
# Kjente andre landingssteder i nærheten som gir falske treff hvis vi ikke skiller dem ut
OTHER_PADS = {
    "Rosten (luftambulansebase)": (63.3681, 10.3739),
    "Værnes": (63.4578, 10.9240),
    "Frosta (helikopterbase)": (63.5974, 10.7549),
    "Frosta nord (landingsplass)": (63.6133, 10.7605),
}

HELI_TYPES = {
    "EC35", "EC45", "H145", "EC30", "EC20", "EC55", "EC75", "H160", "H175",
    "A109", "A119", "A139", "A169", "A189", "AW09", "A101", "EH10",
    "S92", "S76", "S61", "AS32", "AS50", "AS55", "AS65", "AS3B", "NH90",
    "B06", "B407", "B412", "B429", "B505", "R44", "R66", "R22", "BK17", "MI8",
}

SOURCE = "https://api.adsb.lol/v2/point/{lat}/{lon}/{nm}"

USER_AGENT = "helikopter-ntfy/1.0 (personal hobby poller)"


def haversine_km(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    d = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 2 * 6371.0 * math.asin(math.sqrt(d))


def bearing_deg(a, b):
    lat1, lon1 = map(math.radians, a)
    lat2, lon2 = map(math.radians, b)
    y = math.sin(lon2 - lon1) * math.cos(lat2)
    x = math.cos(lat1) * math.sin(lat2) - math.sin(lat1) * math.cos(lat2) * math.cos(lon2 - lon1)
    return (math.degrees(math.atan2(y, x)) + 360) % 360


def angle_diff(a, b):
    return abs((a - b + 180) % 360 - 180)


def is_helicopter(ac: dict) -> bool:
    if ac.get("category") == "A7":
        return True
    if (ac.get("t") or "").upper() in HELI_TYPES:
        return True
    return False


def fetch(nm: int, timeout: float = 15.0) -> list[dict]:
    """Hent fly innen nm nautiske mil fra helipad (adsb.lol)."""
    url = SOURCE.format(lat=HELIPAD[0], lon=HELIPAD[1], nm=nm)
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.load(r)
    return data.get("ac") or []


@dataclass
class Point:
    t: float
    lat: float
    lon: float
    alt: float | None  # fot, None = på bakken / ukjent
    gs: float | None
    track: float | None


@dataclass
class Track:
    hex: str
    flight: str = ""
    reg: str = ""
    typ: str = ""
    points: list[Point] = field(default_factory=list)
    alerted_at: float | None = None
    alert_eta_min: float | None = None
    landed_at: float | None = None
    mission_at: float | None = None

    def add(self, p: Point, keep_s: float = 900):
        self.points.append(p)
        cut = p.t - keep_s
        self.points = [q for q in self.points if q.t >= cut]

    @property
    def last(self) -> Point:
        return self.points[-1]


@dataclass
class Params:
    window_min: float = 30.0       # varsle når ETA er under dette
    min_gs_kt: float = 50.0        # må være i fart
    max_heading_off: float = 25.0  # grader fra kurs mot St. Olavs
    min_approach_s: float = 45.0   # avstanden må ha minket så lenge (90 -> 45 07.12: +2.5 min snittvarsel, like mange falske på 31 landinger)
    min_closing_ratio: float = 0.7  # faktisk avstandsreduksjon / bakkefart
    rosten_margin_km: float = 1.5  # kurslinje som treffer Rosten klart bedre enn St. Olavs
    xt_min_km: float = 2.0         # kurslinjen må passere så nær St. Olavs ...
    xt_frac: float = 0.05          # ... eller innenfor denne andelen av avstanden
    realert_after_s: float = 3600.0


def cross_track_km(p: Point, target) -> float:
    """Hvor langt fra target kurslinjen passerer (km). Stor verdi = flyr forbi."""
    if p.track is None:
        return 999.0
    d = haversine_km((p.lat, p.lon), target)
    off = math.radians(angle_diff(p.track, bearing_deg((p.lat, p.lon), target)))
    if off > math.pi / 2:
        return 999.0
    return abs(d * math.sin(off))


def heading_for_pad_ahead(p: Point, pad, dist_target: float,
                          max_xt_km: float = 1.0, max_pad_km: float = 10.0) -> bool:
    """Sant når en annen landingsplass ligger nær kurslinjen og nærmere enn St. Olavs."""
    d_pad = haversine_km((p.lat, p.lon), pad)
    return d_pad < max_pad_km and d_pad < dist_target and cross_track_km(p, pad) < max_xt_km


def assess(tr: Track, now: float, prm: Params) -> dict | None:
    """Returnerer en prediksjon hvis helikopteret ser ut til å være på vei inn mot St. Olavs."""
    p = tr.last
    if now - p.t > 120 or p.alt is None or p.gs is None or p.track is None:
        return None
    if p.gs < prm.min_gs_kt:
        return None
    pos = (p.lat, p.lon)
    dist = haversine_km(pos, HELIPAD)
    brg = bearing_deg(pos, HELIPAD)
    off = angle_diff(p.track, brg)
    if off > prm.max_heading_off:
        return None
    # Avstanden må ha minket jevnt over en periode
    old = [q for q in tr.points if p.t - q.t >= prm.min_approach_s]
    if not old:
        return None
    q = old[-1]
    dt = p.t - q.t
    d_old = haversine_km((q.lat, q.lon), HELIPAD)
    closing_kmh = (d_old - dist) / dt * 3600
    gs_kmh = p.gs * 1.852
    if closing_kmh <= 0 or closing_kmh < prm.min_closing_ratio * gs_kmh:
        return None
    # Avvis hvis det helt klart sikter mot Rosten (gjelder bare når vi er nær nok til å skille)
    xt_target = cross_track_km(p, HELIPAD)
    if xt_target > max(prm.xt_min_km, prm.xt_frac * dist):
        return None
    xt_rosten = cross_track_km(p, OTHER_PADS["Rosten (luftambulansebase)"])
    if dist < 40 and xt_rosten + prm.rosten_margin_km < xt_target:
        return None
    # Avvis hvis Frosta-basen ligger rett foran oss (lander der, ikke på St. Olavs)
    if any(heading_for_pad_ahead(p, OTHER_PADS[k], dist)
           for k in ("Frosta (helikopterbase)", "Frosta nord (landingsplass)")):
        return None
    eta_min = dist / closing_kmh * 60 + 1.5  # + innflyging/landing
    if eta_min > prm.window_min:
        return {"would": False, "eta_min": eta_min, "dist_km": dist, "off": off}
    return {"would": True, "eta_min": eta_min, "dist_km": dist, "off": off,
            "closing_kmh": closing_kmh, "xt_km": xt_target}


def detect_landing(tr: Track, approach_km: float = 3.0) -> bool:
    """Sant hvis helikopteret nå er lavt og sakte ved helipad OG kom inn utenfra.

    Krever et tidligere punkt (innen sporets historikk) lenger enn approach_km unna,
    slik at avganger og helikoptre som allerede står på plassen ikke telles som landinger.
    """
    p = tr.last
    if haversine_km((p.lat, p.lon), HELIPAD) > 1.0:
        return False
    if not ((p.alt is None or p.alt < 1200) and (p.gs is None or p.gs < 40)):
        return False
    return any(haversine_km((q.lat, q.lon), HELIPAD) > approach_km for q in tr.points[:-1])


def detect_mission_departure(tr: Track, base_km: float = 1.0, away_km: float = 3.0) -> bool:
    """Sant når helikopteret nettopp har lettet fra Rosten-basen og er på vei ut på oppdrag.

    Av 61 slike avganger 08.11-08.12 endte 39 med landing på St. Olavs, median 64 min senere.
    """
    base = OTHER_PADS["Rosten (luftambulansebase)"]
    if len(tr.points) < 2:
        return False
    p = tr.last
    d_now = haversine_km((p.lat, p.lon), base)
    if d_now < away_km or haversine_km((p.lat, p.lon), HELIPAD) < 1.0:
        return False
    if d_now <= haversine_km((tr.points[-2].lat, tr.points[-2].lon), base):
        return False  # må være på vei bort
    return any(haversine_km((q.lat, q.lon), base) < base_km for q in tr.points[:-1])


def point_from_ac(ac: dict, now: float, max_age_s: float = 60.0) -> Point | None:
    if ac.get("lat") is None or ac.get("lon") is None:
        return None
    seen = float(ac.get("seen_pos", ac.get("seen", 0)) or 0)
    if seen > max_age_s:  # adsb.lol beholder siste posisjon en stund etter at transponderen er slått av
        return None
    alt = ac.get("alt_baro")
    alt = None if alt == "ground" else (float(alt) if alt is not None else None)
    return Point(t=now - seen, lat=float(ac["lat"]), lon=float(ac["lon"]), alt=alt,
                 gs=ac.get("gs"), track=ac.get("track", ac.get("true_heading")))
