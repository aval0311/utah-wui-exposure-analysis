"""Coordinate readiness checks run before snapshot, rebuild and refresh writes."""

import contextlib
import io
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import check_snapshot
from wui import coordinates, runtime, snapshot


class FailureTests(unittest.TestCase):
    def test_controls_use_absolute_tolerance_per_axis(self):
        xy = (429467.044, 4496405.916)
        coordinates._check_xy("control", (xy[0] + .0004, xy[1] - .0004), xy, .0005)
        for value in (math.inf, -math.inf, math.nan, xy[1] + .0006, xy[1] - .4):
            with self.subTest(value=value), self.assertRaises(coordinates.CoordinateError):
                coordinates._check_xy("control", (xy[0], value), xy, .0005)

    def test_different_or_unidentified_operation_is_rejected(self):
        t = Mock()
        operation = t.get_last_used_operation.return_value
        for expected, codes in (
            (coordinates.FORWARD, ()),
            (coordinates.FORWARD, (1746, 16012)),
            (coordinates.FORWARD, (1188, 16011)),
            (coordinates.REVERSE, (16012, 1746)),
            (coordinates.REVERSE, (1188, 16012)),
        ):
            steps = []
            for i, code in enumerate(codes):
                step = Mock()
                step.to_json_dict.return_value = {
                    "id": {"authority": "EPSG" if i else "INVERSE(EPSG)", "code": code}
                }
                steps.append(step)
            operation.operations = steps
            with self.subTest(codes=codes), self.assertRaises(coordinates.CoordinateError):
                coordinates._check_operation(t, expected, "control")

    def test_cli_failure_does_not_start_inventory_check(self):
        with patch.object(coordinates, "check_coordinates",
                          side_effect=coordinates.CoordinateError("Wrong operation")), \
                patch.object(check_snapshot, "verify_snapshot") as verify, \
                contextlib.redirect_stderr(io.StringIO()) as err:
            with self.assertRaises(SystemExit) as stopped:
                check_snapshot.main([str(ROOT)])
            self.assertEqual(stopped.exception.code, 1)
            self.assertIn("Wrong operation", err.getvalue())
            verify.assert_not_called()

    def test_failed_preflight_preserves_workspace_in_all_modes(self):
        with tempfile.TemporaryDirectory() as d, \
                patch.object(coordinates, "check_coordinates",
                             side_effect=coordinates.CoordinateError("Invalid easting")), \
                patch.object(runtime, "verify_snapshot") as verify:
            work = Path(d) / "workspace"
            data = work / "data"
            data.mkdir(parents=True)
            note = data / "local.txt"
            note.write_bytes(b"<WORKSPACE>/data")
            for mode, rebuild in (("snapshot", False), ("snapshot", True), ("refresh", False)):
                with self.subTest(mode=mode, rebuild=rebuild), \
                        self.assertRaisesRegex(coordinates.CoordinateError, "Invalid easting"):
                    runtime.initialize_run(ROOT, str(work), mode, rebuild)
                self.assertEqual(note.read_bytes(), b"<WORKSPACE>/data")
                self.assertEqual(set(work.rglob("*")), {data, note})
            verify.assert_not_called()
            missing = Path(d) / "new"
            with self.assertRaises(coordinates.CoordinateError):
                runtime.initialize_run(ROOT, str(missing), "refresh", False)
            self.assertFalse(missing.exists())

    def test_missing_library_has_recovery_instructions(self):
        with patch.object(coordinates, "_configure_process"), \
                patch.object(coordinates, "_probe", side_effect=ImportError("pyproj unavailable")), \
                self.assertRaisesRegex(coordinates.CoordinateError, "pyproj unavailable.*pinned"):
            coordinates.check_coordinates()


@unittest.skipUnless(sys.version_info[:3] == snapshot.RECIPE_PYTHON, "Use the pinned analytical environment")
class EnvironmentTests(unittest.TestCase):
    def test_standalone_cli_overrides_inherited_network_setting(self):
        with tempfile.TemporaryDirectory() as d:
            env = dict(os.environ, PROJ_NETWORK="ON")
            result = subprocess.run(
                [sys.executable, "-I", "-B", str(ROOT / "scripts/check_snapshot.py"), "--coordinates-only"],
                cwd=d, env=env, capture_output=True, text=True, timeout=90,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("10 historical points", result.stdout)
            self.assertIn("PROJ networking off", result.stdout)
            self.assertNotIn("input files", result.stdout)
            self.assertEqual(list(Path(d).iterdir()), [])

    def test_actual_forward_and_reverse_with_repeat_initialization(self):
        report = coordinates.check_coordinates()
        self.assertEqual(report, coordinates.check_coordinates())
        self.assertFalse(report["proj_network"])
        self.assertEqual(report["historical_controls_passed"], 10)
        self.assertTrue(report["washington_check_passed"])
        for direction in ("forward", "reverse"):
            self.assertIn("NAD83 to WGS 84 (1)", report[direction])

    def test_rejects_network_enabled_cached_transformer_before_use(self):
        coordinates.check_coordinates()
        cached = Mock(is_network_enabled=True)
        with patch("geopandas.array.TransformerFromCRS", return_value=cached), \
                self.assertRaisesRegex(coordinates.CoordinateError, "cached"):
            coordinates.check_coordinates()
        cached.transform.assert_not_called()

    def test_geopandas_reprojection_must_also_match(self):
        coordinates.check_coordinates()
        import geopandas as gpd

        original = gpd.GeoSeries.to_crs

        def misplaced(series, target):
            result = original(series, target)
            if target.to_epsg() == 26912:
                result.iloc[-1] = result.iloc[0]
            return result

        with patch.object(gpd.GeoSeries, "to_crs", misplaced), \
                self.assertRaisesRegex(coordinates.CoordinateError, "Washington"):
            coordinates.check_coordinates()

    def test_receipt_is_local_to_the_new_run(self):
        with tempfile.TemporaryDirectory() as d:
            work = Path(d) / "workspace"
            _, output, _ = runtime.initialize_run(ROOT, str(work), "refresh", False)
            receipt = (output / "coordinate_preflight.json").read_text(encoding="utf8")
            self.assertEqual(json.loads(receipt), coordinates.check_coordinates())
            self.assertFalse((work / "snapshot_manifest.json").exists())
            self.assertNotIn(str(work), receipt)


if __name__ == "__main__":
    unittest.main()
