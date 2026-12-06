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
