"""Network-free regression tests for climate feed retries and safe reporting."""
import datetime as dt
from email.utils import format_datetime
import ssl
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch, Mock
from urllib.error import HTTPError, URLError

import climate_collect as c
import cloud_run as cloud
import common
import http_fresh

def http(code, retry_after=None):
    headers = {} if retry_after is None else {"Retry-After": retry_after}
    return HTTPError("https://example.invalid/?private=do-not-print", code,
                     "fixture failure", headers, None)

class ClimateRetryTests(unittest.TestCase):
    def test_transient_then_success(self):
        fn = Mock(side_effect=[http(503), TimeoutError("timeout"), (b"new", {})])
        with patch.object(c.time, "sleep") as sleep:
            self.assertEqual(c.download_with_retry("co2", fn), (b"new", {}))
        self.assertEqual(fn.call_count, 3)
        self.assertEqual([x.args[0] for x in sleep.call_args_list], [10, 30])

    def test_retries_keep_conditional_unchanged_result(self):
        fn = Mock(side_effect=[URLError(ConnectionResetError("connection reset")), (None, {"etag": "old"})])
        with patch.object(c.time, "sleep"):
            self.assertEqual(c.download_with_retry("co2", fn), (None, {"etag": "old"}))
        self.assertEqual(fn.call_count, 2)

    def test_persistent_outage_still_fails(self):
        fn = Mock(side_effect=http(503))
        with patch.object(c.time, "sleep") as sleep:
            with self.assertRaises(HTTPError):
                c.download_with_retry("co2", fn)
        self.assertEqual(fn.call_count, 3)
        self.assertEqual(sleep.call_count, 2)

    def test_no_retries_for_validation_certificate_or_permanent_http(self):
        for error in (ValueError("bad archive"), http(404), http(403),
                      URLError(ssl.SSLCertVerificationError("bad cert"))):
            with self.subTest(error=error):
                fn = Mock(side_effect=error)
                with patch.object(c.time, "sleep") as sleep:
                    with self.assertRaises(type(error)):
                        c.download_with_retry("co2", fn)
                self.assertEqual(fn.call_count, 1)
                sleep.assert_not_called()

    def test_retry_after_is_respected(self):
        fn = Mock(side_effect=[http(429, "22"), b"ok"])
        with patch.object(c.time, "sleep") as sleep:
            self.assertEqual(c.download_with_retry("co2", fn), b"ok")
        sleep.assert_called_once_with(22)
        fn = Mock(side_effect=http(429, "120"))
        with patch.object(c.time, "sleep") as sleep:
            with self.assertRaises(HTTPError):
                c.download_with_retry("co2", fn)
        self.assertEqual(fn.call_count, 1)
        sleep.assert_not_called()

    def test_retry_after_http_date(self):
        now = dt.datetime.now(dt.timezone.utc)
        wait = c.retry_delay(http(503, format_datetime(now + dt.timedelta(seconds=40), usegmt=True)), 10)
        self.assertGreaterEqual(wait, 38)
        self.assertLessEqual(wait, 41)

    def test_safe_reporting_and_targeted_mode(self):
        raw = ("noise\nCLIMATE_FAILURE co2 http-503\n"
               "CLIMATE_FAILURE co2 unexpected secret text\n"
               "CLIMATE_FAILURE unknown http-503\n"
               "CLIMATE_FAILURE gistemp archive-validation\n")
        self.assertEqual(cloud.climate_failures(raw), [("co2", "http-503"), ("gistemp", "archive-validation")])
        self.assertEqual(cloud.choose({"enabled": ["gfs","climate"], "approved_providers": []}, "climate-only"), ["climate"])
        with self.assertRaises(ValueError):
            cloud.choose({"enabled": ["gfs"], "approved_providers": []}, "climate-only")

    def test_outage_preserves_database_and_last_success(self):
        key = "co2_mlo_daily_ppm"
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            with patch.multiple(common, STATE=state, DATA=state/"cache", DB=state/"observations.sqlite3"):
                t = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=2)
                common.store_rows([(key, t, 420., "preliminary", "fixture")])
                common.status("co2", True, "fixture")
                with common.conn() as db:
                    before = db.execute("SELECT * FROM observation").fetchall()
                    last_success = db.execute("SELECT last_success_at FROM update_status WHERE feed='co2'").fetchone()[0]
                with patch.object(http_fresh, "check", side_effect=http(503)) as check, \
                     patch.object(c.time, "sleep"), patch.object(sys, "argv", ["climate_collect.py", "--only", "co2"]):
                    self.assertEqual(c.main(), 1)
                    self.assertEqual(check.call_count, 3)
                with common.conn() as db:
                    self.assertEqual(db.execute("SELECT * FROM observation").fetchall(), before)
                    self.assertEqual(db.execute("SELECT ok,last_success_at FROM update_status WHERE feed='co2'").fetchone(), (0, last_success))

    def test_recovered_conditional_request_keeps_archive_unchanged(self):
        with tempfile.TemporaryDirectory() as temp:
            state = Path(temp)
            with patch.multiple(common, STATE=state, DATA=state/"cache", DB=state/"observations.sqlite3"), \
                 patch.object(http_fresh, "check", side_effect=[http(503), (None, {"etag": "fixture"})]) as check, \
                 patch.object(c.time, "sleep"), patch.object(sys, "argv", ["climate_collect.py", "--only", "co2"]):
                self.assertEqual(c.main(), 0)
                self.assertEqual(check.call_count, 2)
                self.assertEqual(check.call_args_list[0], check.call_args_list[1])
                with common.conn() as db:
                    self.assertEqual(db.execute("SELECT ok FROM update_status WHERE feed='co2'").fetchone(), (1,))

if __name__ == "__main__":
    unittest.main()
