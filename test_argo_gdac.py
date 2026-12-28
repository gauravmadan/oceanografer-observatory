"""Offline regression tests for revision caching and unchanged Argo QC."""
import datetime as dt
import io
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import argo_gdac as gdac

BOX = [-60, -10, 45, 65, 0, 2000, "2026-11-29", "2026-12-29"]
FILE = "aoml/1901393/profiles/R1901393_232.nc"
D_FILE = FILE.replace("/R", "/D")
REV = "20261228120000"


def row(file=FILE, date="20261227100000", lat="55", lon="-35", revision=REV):
    return f"{file},{date},{lat},{lon},A,846,AO,{revision}\n"


class ArgoCacheTests(unittest.TestCase):
    def test_index_selection_and_revision(self):
        lines = ["# GDAC fixture\n", gdac.HEADER + "\n", row(),
                 row(date="20261229000000"), row(lat="66"), row(lon="350.1"),
                 row(D_FILE, revision="20261228140000")]
        self.assertEqual(gdac.select_index(lines, BOX), [(D_FILE, "20261228140000")])
        with self.assertRaises(ValueError):
            gdac.select_index(["bad header", row()], BOX)
        with self.assertRaises(ValueError):
            gdac.select_index([gdac.HEADER + "\n", row("../secrets.nc")], BOX)
        with self.assertRaises(ValueError):
            gdac.select_index([gdac.HEADER + "\n", row(), row(revision="20261228140000")], BOX)
        self.assertNotEqual(gdac.cache_path(Path("/tmp"), FILE, REV),
                            gdac.cache_path(Path("/tmp"), FILE, "20261228130000"))

    def test_blank_revision_never_reused(self):
        lines = [gdac.HEADER + "\n", row(revision="")]
        self.assertNotEqual(gdac.select_index(lines, BOX), gdac.select_index(lines, BOX))

    def test_download_reuse_revision_and_cleanup(self):
        class Response(io.BytesIO):
            headers = {}
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            raw = b"CDF\x01" + b"mock-netcdf-fixture"
            with patch.object(gdac.urllib.request, "urlopen", side_effect=lambda *a, **k: Response(raw)) as get:
                one = gdac.download_profiles("https://example.invalid", cache, [(FILE, REV)], budget=4, workers=2)
                two = gdac.download_profiles("https://example.invalid", cache, [(FILE, REV)], budget=4, workers=2)
                three = gdac.download_profiles("https://example.invalid", cache, [(FILE, "20261228130000")], budget=4, workers=2)
                self.assertEqual(get.call_count, 2)
            self.assertEqual(one, two)
            self.assertNotEqual(two, three)
            (cache / "user-data.nc").write_bytes(b"unrelated")
            gdac.prune_profiles(cache, three)
            self.assertFalse(one[0].exists())
            self.assertTrue(three[0].exists())
            self.assertTrue((cache / "user-data.nc").exists())

    def test_incomplete_window_fails_closed_and_retains_completed_cache(self):
        second = FILE.replace("_232", "_233")
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            good = gdac.cache_path(cache, FILE, REV)
            good.write_bytes(b"CDF\x01gooddata")
            with patch.object(gdac.urllib.request, "urlopen", side_effect=TimeoutError("unavailable")), patch.object(gdac.time, "sleep"):
                with self.assertRaisesRegex(RuntimeError, "Incomplete GDAC profile window"):
                    gdac.download_profiles("https://example.invalid", cache, [(FILE, REV), (second, REV)], budget=5, workers=2)
            self.assertTrue(good.exists())
            self.assertFalse(gdac.cache_path(cache, second, REV).exists())


class ArgoScientificTests(unittest.TestCase):
    def test_core_profile_decode_and_adjusted_qc(self):
        # No real provider requests. Exercise the same Argo engine used on the runner.
        import importlib.util
        if importlib.util.find_spec("xarray") is None or importlib.util.find_spec("argopy") is None:
            self.skipTest("Requires the scientific runner environment")
        import numpy as np
        import xarray as xr
        import argo
        dims = ("N_PROF", "N_LEVELS")
        fields = {
            "PLATFORM_NUMBER": ("N_PROF", np.array([b"1901393"], dtype="S7")),
            "CYCLE_NUMBER": ("N_PROF", [232]),
            "DIRECTION": ("N_PROF", np.array([b"A"])),
            "DATA_MODE": ("N_PROF", np.array([b"D"])),
            "JULD": ("N_PROF", np.array(["2026-12-27T10:00"], dtype="datetime64[ns]")),
            "JULD_QC": ("N_PROF", np.array([b"1"])),
            "JULD_LOCATION": ("N_PROF", np.array(["2026-12-27T10:00"], dtype="datetime64[ns]")),
            "LATITUDE": ("N_PROF", [55.0]), "LONGITUDE": ("N_PROF", [-35.0]),
            "POSITION_QC": ("N_PROF", np.array([b"1"])),
        }
        for name, raw, adj in (("PRES", [10, 20, 30], [10, 20, 30]),
                               ("TEMP", [8, 9, 10], [7, 8, 9]),
                               ("PSAL", [34, 35, 36], [33, 34, 35])):
            fields[name] = (dims, np.array([raw], dtype=float))
            fields[name+"_QC"] = (dims, np.array([[b"1", b"1", b"1"]]))
            fields[name+"_ADJUSTED"] = (dims, np.array([adj], dtype=float))
            fields[name+"_ADJUSTED_QC"] = (dims, np.array([[b"1", b"4", b"2"]]))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/"fixture.nc"
            xr.Dataset(fields, attrs={"Conventions":"Argo-3.1"}).to_netcdf(path)
            data = gdac.decode_profile(path)
            f = argo.point_frame(data)
            self.assertEqual(len(f), 3)
            np.testing.assert_allclose(f.t.to_numpy(), [7, np.nan, 9], equal_nan=True)
            np.testing.assert_allclose(f.s.to_numpy(), [33, np.nan, 35], equal_nan=True)
            np.testing.assert_allclose(f.p.to_numpy(), [10, np.nan, 30], equal_nan=True)

if __name__ == "__main__":
    unittest.main()
