"""Exercise snapshot preflight on tiny fixtures and check the real release metadata."""

from collections import Counter
from copy import deepcopy
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "scripts")]

import check_snapshot
from wui import provenance, runtime, snapshot


class ReferenceTests(unittest.TestCase):
    def test_release_identity_and_recipe(self):
        manifest = snapshot.release_manifest(ROOT)
        for file, key in (("current_run_manifest.json", "snapshot_manifest_sha256"),
                          ("snapshot_packaging.json", "packaged_snapshot_manifest_sha256")):
            self.assertEqual(json.loads((ROOT / "evidence" / file).read_bytes())[key], snapshot.RELEASE_SHA256)
        rows = manifest["cache_inputs"]
        self.assertEqual(len({row["path"] for row in rows}), 1067)
        self.assertEqual(Counter(row["role"] for row in rows), {"source": 526, "derived": 541})
        for row in rows:
            self.assertEqual(snapshot._role(row["path"]), row["role"], row["path"])
        if sys.version_info[:3] == snapshot.RECIPE_PYTHON:
            self.assertEqual(snapshot.recipe_hash(ROOT), manifest["recipe_sha256"])
        else:
            with self.assertRaisesRegex(ValueError, "Python 3.14.7"):
                snapshot.verify_snapshot(ROOT, ROOT)


@unittest.skipUnless(sys.version_info[:3] == snapshot.RECIPE_PYTHON, "Use the pinned snapshot environment")
class SnapshotTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.repo, self.work = root / "repo", root / "workspace"
        self.reference = self.repo / "data/snapshot_manifest.json"
        self.reference.parent.mkdir(parents=True)
        (self.repo / "notebooks").mkdir()
        (self.repo / "notebooks/utah_wui_exposure_analysis.ipynb").write_text('{"cells":[]}')
        self.file = self.work / "snapshot_manifest.json"
        self.census = "data/processed/utah_three_county_2020_census_block_groups.gpkg"
        self.derived = "data/interim/processed.tif"
        for name in (*snapshot.REQUIRED_TABULAR_VECTOR_SOURCES, self.census, self.derived):
            path = self.work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"verified")
        self.data = dict(schema_version=2, snapshot_version="wui-publication-v3", stage_settings={},
                         recipe_sha256=snapshot.recipe_hash(self.repo), cache_inputs=snapshot.snapshot_inputs(self.work))
        self.file.write_bytes(json.dumps(self.data).encode())
        self.reference.write_bytes(self.file.read_bytes())
        self.enterContext(patch.object(snapshot, "RELEASE_SHA256", snapshot.sha256(self.reference)))
        self.enterContext(patch.object(check_snapshot, "REPOSITORY", self.repo))
        # Network blocking is exercised in a separate process by verify_snapshot_policy.py.
        self.enterContext(patch.object(runtime, "analytical_network_guard"))

    def start(self, rebuild=False):
        return runtime.initialize_run(self.repo, str(self.work), "snapshot", rebuild)

    def reject(self, message):
        with self.assertRaisesRegex(ValueError, message):
            self.start()
        self.assertFalse((self.work / "outputs").exists())

    def test_two_record_false_positive_rejected_by_both_entry_points(self):
        (self.work / self.census).write_bytes(b"modified")
        self.data["cache_inputs"] = [r for r in self.data["cache_inputs"]
                                     if r["path"] in snapshot.REQUIRED_TABULAR_VECTOR_SOURCES]
        self.file.write_text(json.dumps(self.data))
        with patch("sys.stderr"), self.assertRaises(SystemExit) as error:
            check_snapshot.main([str(self.work)])
        self.assertEqual(error.exception.code, 1)
        self.reject("2 missing")
        with self.assertRaisesRegex(ValueError, "2 missing"):
            self.start(True)

    def test_manifest_omissions_duplicates_and_unsafe_paths(self):
        rows = self.data["cache_inputs"]
        for override, issue in ((rows[:-1], "missing"), (rows + [rows[0]], "Duplicate"),
                                (rows + [dict(rows[0], path="data/extra.tif")], "unexpected"),
                                (rows + [dict(rows[0], path="data/../x")], "Invalid snapshot input path"),
                                (rows + [dict(rows[0], path="C:/x")], "Invalid snapshot input path"),
                                ([dict(rows[0], bytes=True), *rows[1:]], "Invalid snapshot record")):
            with self.subTest(issue=issue):
                self.file.write_text(json.dumps(dict(self.data, cache_inputs=override)))
                self.reject(issue)

    def test_rebuild_cannot_hide_a_source_edit(self):
        path = self.work / self.census
        path.write_bytes(b"modified")
        for changes in ({"role": "derived"}, {"sha256": snapshot.sha256(path)}, {}):
            data = deepcopy(self.data)
            next(r for r in data["cache_inputs"] if r["path"] == self.census).update(changes)
            self.file.write_text(json.dumps(data))
            with self.subTest(changes=changes), self.assertRaisesRegex(ValueError, "gpkg"):
                self.start(True)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Missing snapshot input"):
            self.start(True)

    def test_reference_and_settings_are_checked_before_writes(self):
        for field, value in (("stage_settings", {"extra": 1}), ("recipe_sha256", "0" * 64),
                             ("schema_version", 1), ("snapshot_version", "v2")):
            with self.subTest(field=field):
                self.file.write_text(json.dumps(dict(self.data, **{field: value})))
                self.reject(field)
        self.reference.write_bytes(self.file.read_bytes())
        self.reject("differs from the reviewed")

    def test_files_on_disk_are_checked_independently(self):
        extra = self.work / "data/extra.tif"
        extra.write_bytes(b"unlisted")
        self.reject("Unexpected managed")
        extra.unlink()
        source = self.work / self.census
        source.write_bytes(b"modified")
        self.reject("SHA-256")
        source.write_bytes(b"changed length")
        self.reject("size changed")
        source.unlink()
        self.reject("Missing snapshot input")

    def test_rebuild_must_restore_derived_files_and_preserve_sources(self):
        product = self.work / self.derived
        product.unlink()
        self.reject("Missing snapshot input")
        _, output, _ = self.start(True)
        with self.assertRaisesRegex(ValueError, "missing"):
            runtime.finish_contracts(self.work, "snapshot", True)
        product.write_bytes(b"regenerated")
        source = self.work / self.census
        source.write_bytes(b"modified")
        with self.assertRaisesRegex(ValueError, "gpkg"):
            runtime.finish_contracts(self.work, "snapshot", True)
        source.write_bytes(b"verified")
        runtime.finish_contracts(self.work, "snapshot", True)
        self.assertTrue((output / "working_snapshot_manifest.json").is_file())
        with self.assertRaisesRegex(ValueError, "size changed"):
            self.start()

    def test_local_metadata_and_repeat_runs_preserve_release(self):
        note = self.work / "data/local.txt"
        note.write_text("<WORKSPACE>/data")
        original = self.file.read_bytes()
        with patch("builtins.print") as report:
            check_snapshot.main([str(self.work)])
            self.assertIn("PASS: 4 input files", report.call_args.args[0])
        self.assertEqual(note.read_text(), "<WORKSPACE>/data")
        _, output, record = self.start()
        self.assertEqual(note.read_text(), self.work.as_posix() + "/data")
        runtime.finish_contracts(self.work, "snapshot", False)
        self.assertEqual(self.file.read_bytes(), original)
        self.assertEqual(self.reference.read_bytes(), original)
        self.assertEqual(self.start()[2], record)
        working = json.loads((output / "working_snapshot_manifest.json").read_bytes())
        self.assertEqual(working["release_manifest_sha256"], snapshot.RELEASE_SHA256)

    def test_record_distinguishes_verified_workspace_from_exact_archive(self):
        mask = self.work / provenance.MASK
        mask.parent.mkdir(parents=True)
        mask.write_bytes(b"fixture")
        self.data.update(cache_inputs=snapshot.snapshot_inputs(self.work), stage_settings={"stage_168": {}})
        self.reference.write_bytes(json.dumps(self.data).encode())
        snapshot.RELEASE_SHA256 = snapshot.sha256(self.reference)
        self.file.write_bytes(json.dumps(self.data, indent=2).encode())
        _, output, start = self.start()
        runtime.cache_contract(self.work, "snapshot", False, "stage_168",
                               {"HPC_ENGINE": "dask", "fire_hazard_model_version": "1.3"})
        runtime.finish_contracts(self.work, "snapshot", False)
        manifest = dict(run_id=output.name, data_mode="snapshot", rebuild_derived=False,
                        engine="dask", model_version="1.3", study_mask={"sha256": snapshot.sha256(mask)},
                        snapshot_manifest_sha256=start["manifest_sha256"])
        kind, record = provenance.identify(self.repo, output, b"", manifest)
        self.assertEqual(kind, "reproduction")
        self.assertEqual(record["starting_inventory_sha256"], snapshot.sha256(self.file))
        self.assertNotEqual(record["starting_inventory_sha256"], snapshot.RELEASE_SHA256)
        self.assertEqual(record["completed_inventory_sha256"], snapshot.sha256(output / provenance.FINAL))
        self.assertEqual(record["preflight_sha256"], snapshot.sha256(output / provenance.PREFLIGHT))

    def test_refresh_retains_the_previous_and_new_inventory_separately(self):
        initial = self.file.read_bytes()
        _, output, _ = runtime.initialize_run(self.repo, str(self.work), "refresh", False)
        (self.work / self.census).write_bytes(b"changed")
        runtime.finish_contracts(self.work, "refresh", False)
        record = json.loads((output / provenance.IDENTITY).read_bytes())
        self.assertEqual((output / provenance.START).read_bytes(), initial)
        self.assertEqual((output / provenance.FINAL).read_bytes(), self.file.read_bytes())
        self.assertNotEqual(record["starting_inventory_sha256"], record["completed_inventory_sha256"])
        self.assertEqual(record["completed_inventory_sha256"], snapshot.sha256(self.file))
        self.assertEqual(record["review_status"], "pending")

    def test_changed_recipe_or_coordinate_report_cannot_finalize(self):
        _, output, _ = self.start()
        probe = output / provenance.PREFLIGHT
        probe.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "preflight changed"):
            runtime.finish_contracts(self.work, "snapshot", False)
        self.assertFalse((output / provenance.IDENTITY).exists())
        _, output, _ = self.start()
        notebook = self.repo / "notebooks/utah_wui_exposure_analysis.ipynb"
        notebook.write_text(json.dumps({"cells": [{"cell_type": "code", "metadata": {"original_cell": 15},
                                                   "source": "value = 1"}]}))
        with self.assertRaisesRegex(ValueError, "changed during execution"):
            runtime.finish_contracts(self.work, "snapshot", False)
        self.assertFalse((output / provenance.IDENTITY).exists())

    def test_refresh_does_not_replace_the_release_reference(self):
        original = self.reference.read_bytes()
        runtime.initialize_run(self.repo, str(self.work), "refresh", False)
        (self.work / self.census).write_bytes(b"refreshed")
        runtime.finish_contracts(self.work, "refresh", False)
        self.assertEqual(self.reference.read_bytes(), original)
        with self.assertRaisesRegex(ValueError, "gpkg"):
            self.start()
