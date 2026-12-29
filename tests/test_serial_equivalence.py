"""Exercise serial evidence isolation with a tiny stand-in for the raster computation."""

import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import verify_current_equivalence as verify


class SerialEvidenceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        base = Path(temp.name).resolve()
        self.workspace = base / "workspace"
        evidence = ROOT / "evidence"
        self.manifest = json.loads((evidence / "current_run_manifest.json").read_bytes())
        self.hpc = json.loads((evidence / "current_hpc_result.json").read_bytes())
        self.run = self.workspace / "outputs/publication" / self.manifest["run_id"]
        self.output = self.run / "serial_equivalence/result.json"

        # Keep the checkout entirely outside the verification target.
        repo = base / "repo"
        source = repo / "evidence/reference/serial_reference.json"
        source.parent.mkdir(parents=True)
        source.write_bytes((evidence / "reference/serial_reference.json").read_bytes())
        self.retained = repo / "evidence/current_serial_dask_equivalence.json"
        self.retained.write_bytes(b"retained")
        self.enterContext(patch.object(verify, "REPOSITORY", repo))
        # Selection has its own provenance tests. Keep the real manifest and raster checks.
        self.enterContext(patch.object(verify.publication, "select_run", return_value=self.run))

        inputs = self.hpc["current_inputs"].values()
        names = {item["path"] for item in inputs} | set(self.hpc["outputs"].values())
        names.update(json.loads(source.read_bytes())["supporting_inputs"].values())
        data = b"raster"
        checksum = verify.digest(data)
        for item in self.manifest["files"]:
            if item["path"] in names:
                path = self.workspace / item["path"]
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(data)
                item.update(bytes=len(data), sha256=checksum)
        for item in inputs:
            item["sha256"] = checksum
        self.mask = self.run / "study_area_mask.tif"
        self.mask.write_bytes(b"mask")
        self.hpc["study_mask_sha256"] = verify.sha256(self.mask)
        self.comparisons = {
            key: {"passed": True, "bitwise_differing_valid_pixels": 0} for key in self.hpc["outputs"]
        }
        self.replay = self.enterContext(patch.object(verify, "replay", return_value=(self.comparisons, 1.0)))

    def invoke(self):
        (self.run / "run_manifest.json").write_text(json.dumps(self.manifest), encoding="utf-8")
        (self.run / "hpc_result.json").write_text(json.dumps(self.hpc), encoding="utf-8")
        with contextlib.redirect_stdout(io.StringIO()):
            verify.main([str(self.workspace), "--run", str(self.run)])

    def assert_record(self, status):
        record = json.loads(self.output.read_bytes())
        self.assertEqual(record["status"], status)
        self.assertEqual(record["run_id"], self.run.name)
        for item in ["run_manifest", "hpc_result"]:
            self.assertEqual(record[item + "_sha256"], verify.sha256(self.run / (item + ".json")))
        self.assertEqual(self.retained.read_bytes(), b"retained")

    def test_success_is_run_local_and_cannot_be_overwritten(self):
        self.invoke()
        self.assert_record("passed")
        original = self.output.read_bytes()
        with self.assertRaises(FileExistsError):
            self.invoke()
        self.assertEqual(self.output.read_bytes(), original)
        self.replay.assert_called_once()

    def test_differing_pixels_write_local_failure(self):
        self.comparisons["normalized_hazard"]["bitwise_differing_valid_pixels"] = 1
        with self.assertRaises(AssertionError):
            self.invoke()
        self.assert_record("failed")

    def test_comparison_error_is_preserved_locally(self):
        self.replay.side_effect = RuntimeError("shape mismatch")
        with self.assertRaisesRegex(RuntimeError, "shape mismatch"):
            self.invoke()
        self.assert_record("failed")

    def test_strict_run_qa_dask_and_output_identity_before_writes(self):
        for field, value in [("analytical_qa_passed", "true"), ("run_id", "other"), ("engine", "rasterio")]:
            with patch.dict(self.manifest, {field: value}), self.assertRaises(ValueError):
                self.invoke()
        self.hpc["outputs"]["normalized_hazard"] = "outputs/publication/other/normalized.tif"
        with self.assertRaises(ValueError):
            self.invoke()
        self.assertFalse(self.output.parent.exists())
        self.replay.assert_not_called()

    def test_changed_component_output_or_mask_stops_before_writes(self):
        for path in (self.workspace / self.hpc["current_inputs"]["fuel_hazard"]["path"],
                     self.workspace / self.hpc["outputs"]["hazard_class"], self.mask):
            previous = path.read_bytes()
            path.write_bytes(b"x" * len(previous))
            with self.subTest(file=path.name), self.assertRaises(ValueError):
                self.invoke()
            path.write_bytes(previous)
        self.assertFalse(self.output.parent.exists())
        self.replay.assert_not_called()


if __name__ == "__main__":
    unittest.main()
