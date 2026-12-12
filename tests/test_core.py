import unittest

from heli.core import point_from_ac, HELIPAD, OTHER_PADS, Params, Point, Track, assess, bearing_deg, detect_landing, detect_mission_departure, haversine_km
from heli.evaluate import replay, score


def fly(start, end, kt=120, t0=1_000_000.0, hexid="a1", reg="LN-TST", step=20, land=True):
    d = haversine_km(start, end)
    n = max(2, int(d / (kt * 1.852) * 3600 / step))
    rows = []
    for i in range(n + 1):
        f = i / n
        lat, lon = start[0] + (end[0] - start[0]) * f, start[1] + (end[1] - start[1]) * f
        rem = haversine_km((lat, lon), end)
        near = land and rem < 0.5
        rows.append({"ts": t0 + i * step, "helis": [{
            "hex": hexid, "f": "DOC", "r": reg, "t": "EC45", "lat": lat, "lon": lon,
            "alt": 300 if near else 3000, "gs": 10 if near else kt,
            "trk": bearing_deg((lat, lon), end), "d": haversine_km((lat, lon), HELIPAD)}]})
    return rows


def track_of(rows):
    tr = Track(hex="a1")
    hits = []
    for r in rows:
        h = r["helis"][0]
        tr.add(Point(t=r["ts"], lat=h["lat"], lon=h["lon"], alt=h["alt"], gs=h["gs"], track=h["trk"]))
        hits.append(detect_mission_departure(tr))
    return hits


class Core(unittest.TestCase):
    def test_mission_departure_from_rosten(self):
        rosten = OTHER_PADS["Rosten (luftambulansebase)"]
        out = fly(rosten, (63.0, 9.5), land=False)
        self.assertTrue(any(track_of(out)))
        # flyging inn mot Rosten er ikke avgang
        self.assertFalse(any(track_of(fly((63.0, 9.5), rosten, land=False))))

    def test_approach_gives_alert_and_landing(self):
        a, l = replay(fly((63.05, 10.2), HELIPAD), Params())
        self.assertEqual(len(l), 1)
        self.assertEqual(len(a), 1)
        s = score(a, l)
        self.assertEqual(s["treff"], 1)
        self.assertEqual(s["falske varsler"], 0)

    def test_departure_is_not_landing(self):
        rows = fly(HELIPAD, (63.05, 10.2), land=False)
        rows[0]["helis"][0].update(alt=200, gs=5)  # står på plassen ved start
        a, l = replay(rows, Params())
        self.assertEqual(l, [])
        self.assertEqual(a, [])

    def test_pass_by_no_alert(self):
        a, l = replay(fly((63.3, 9.0), (63.6, 11.5), land=False), Params())
        self.assertEqual(a, [])
        self.assertEqual(l, [])

    def test_one_alert_counts_once(self):
        al = [{"ts": 0, "hex": "a"}]
        la = [{"ts": 600, "hex": "a"}, {"ts": 1200, "hex": "a"}]
        s = score(al, la)
        self.assertEqual(s["treff"], 1)
        self.assertEqual(s["bom (ingen varsel)"], 1)

    def test_rosten_close_in_rejected(self):
        # Fra vest, 15 km unna, rett mot Rosten
        rows = fly((63.37, 10.08), OTHER_PADS["Rosten (luftambulansebase)"], land=False)
        a, _ = replay(rows, Params())
        self.assertEqual(a, [])

    def test_frosta_landing_rejected(self):
        # LN-ONU flyr inn fra nordøst og lander på Frosta, rett på linja mot St. Olavs
        rows = fly((63.69, 10.91), OTHER_PADS["Frosta nord (landingsplass)"], land=False)
        a, _ = replay(rows, Params())
        self.assertEqual(a, [])
        # samme retning, men rett til St. Olavs, gir fortsatt varsel
        a, l = replay(fly((63.69, 10.91), HELIPAD), Params())
        self.assertEqual(len(a), 1)

    def test_stale_position_ignored(self):
        ac = {"lat": 63.42, "lon": 10.39, "alt_baro": "ground", "gs": 0, "seen_pos": 600}
        self.assertIsNone(point_from_ac(ac, 1000.0))
        ac["seen_pos"] = 2
        self.assertIsNotNone(point_from_ac(ac, 1000.0))


if __name__ == "__main__":
    unittest.main()
