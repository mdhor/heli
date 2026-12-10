import io
import tempfile
import unittest
import urllib.error
from unittest import mock

import heli.poller as P


class Blocked(unittest.TestCase):
    def test_exits_when_blocked(self):
        clock = [1000.0]

        def fake_fetch(nm):
            raise urllib.error.HTTPError("u", 429, "Too Many Requests", {}, io.BytesIO())

        def fake_sleep(s):
            clock[0] += s

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(P, "fetch", fake_fetch), \
                mock.patch.object(P.time, "sleep", fake_sleep), \
                mock.patch.object(P.time, "time", lambda: clock[0]):
            with self.assertRaises(SystemExit) as cm:
                P.run({**P.DEFAULTS, "log_dir": d, "dry_run": True})
        self.assertEqual(cm.exception.code, P.EXIT_BLOCKED)


if __name__ == "__main__":
    unittest.main()


class Quiet(unittest.TestCase):
    def test_weekday_office_hours_muted(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        from heli.poller import is_quiet
        cfg = {"quiet": {"days": [0, 1, 2, 3, 4], "start": "08:00", "end": "16:00"}}
        oslo = ZoneInfo("Europe/Oslo")
        ts = lambda *a: dt.datetime(*a, tzinfo=oslo).timestamp()
        self.assertTrue(is_quiet(cfg, ts(2026, 12, 9, 8, 0)))     # onsdag 08:00
        self.assertTrue(is_quiet(cfg, ts(2026, 12, 9, 15, 59)))
        self.assertFalse(is_quiet(cfg, ts(2026, 12, 9, 16, 0)))
        self.assertFalse(is_quiet(cfg, ts(2026, 12, 9, 7, 59)))
        self.assertFalse(is_quiet(cfg, ts(2026, 12, 12, 12, 0)))  # lørdag
        self.assertFalse(is_quiet({}, ts(2026, 12, 9, 12, 0)))


class Backoff(unittest.TestCase):
    def test_transient_errors_retry_at_normal_interval(self):
        from heli.poller import error_backoff_s
        self.assertEqual([error_backoff_s(f, 30) for f in (1, 2, 3)], [30, 30, 30])
        self.assertEqual(error_backoff_s(4, 30), 60)
        self.assertEqual(error_backoff_s(20, 30), 300)
