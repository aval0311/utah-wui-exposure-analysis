"""Exercise the exporter with public fixtures and a small stand-in for the run HTML."""

import contextlib
import csv
import hashlib
import io
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]
import export_publication as export
from wui import provenance, snapshot
from wui.publication import COLUMNS, DASHBOARD, END, NOTEBOOK, START, check_tables, parse_table, select_run
from wui.publication_site import PAGES, check_pages, read_file, reviewed_site


def inventory(directory):
    return {p.relative_to(directory): hashlib.sha256(p.read_bytes()).digest()
            for p in directory.rglob("*") if p.is_file()}


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class AnalyticalValidationTests(unittest.TestCase):
    """Check the v3 relationships independently of staging and the hosted dashboard."""

    def setUp(self):
        self.tables = {
            name: parse_table(name, (ROOT / "outputs/tables" / f"{name}.csv").read_text(encoding="utf-8-sig"))
            for name in COLUMNS
        }
        self.evidence = {
            name: json.loads((ROOT / "evidence" / f"current_{name}.json").read_bytes())
            for name in ("run_manifest", "hpc_result", "historical_occurrence_selection", "sensitivity_weights")
        }
        self.manifest = self.evidence["run_manifest"]
        self.hpc = self.evidence["hpc_result"]

    def rejected(self, message):
        with self.assertRaisesRegex(ValueError, message):
            check_tables(self.tables, self.evidence)

    def test_exposure_limits_counts_and_percentages(self):
        row = self.tables["county_exposure"][0]
        for key, bad in (("EST_ACS_POP_EXPOSED", "2500000"), ("EST_ACS_HOUSING_EXPOSED", "9999999"),
                         ("TOTAL_ACS_POPULATION", "0"), ("EXPOSED_BLOCK_GROUPS", "2.5"),
                         ("WUI_INTERSECTION_COUNT", "3.1"), ("PERCENT_ACS_POP_EXPOSED", "0.39"),
                         ("PERCENT_ACS_HOUSING_EXPOSED", "0.35")):
            with self.subTest(key=key), patch.dict(row, {key: bad}):
                self.rejected(key)

    def test_exposure_rounding_and_zero_denominators(self):
        row = self.tables["county_exposure"][0]
        row.update(TOTAL_ACS_POPULATION="300.0", EST_ACS_POP_EXPOSED="1", PERCENT_ACS_POP_EXPOSED="0.33",
                   TOTAL_ACS_HOUSING_UNITS="0", EST_ACS_HOUSING_EXPOSED="0", PERCENT_ACS_HOUSING_EXPOSED="0")
        check_tables(self.tables, self.evidence)
        row["PERCENT_ACS_HOUSING_EXPOSED"] = "0.01"
        self.rejected("PERCENT_ACS_HOUSING_EXPOSED")

    def test_facility_groups_and_optional_run_total(self):
        rows = self.tables["facility_proximity"]
        for group in ("Unknown type", rows[1]["FACILITY_TYPE"]):
            with self.subTest(group=group), patch.dict(rows[0], FACILITY_TYPE=group):
                self.rejected("facility groups")
        with patch.dict(rows[0], {"Inside High-Risk WUI": "1.5"}):
            self.rejected("whole count")
        total = sum(int(v) for row in rows for k, v in row.items() if k != "FACILITY_TYPE")
        self.manifest["facility_count"] = total
        check_tables(self.tables, self.evidence)
        self.manifest["facility_count"] += 1
        self.rejected("facilities")

    def test_coverage_area_counts_and_shares(self):
        for table, percent in (("hazard_coverage", "STUDY_AREA_PERCENT"),
                               ("county_hazard_coverage", "COUNTY_PERCENT"),
                               ("county_hls_observation_support", "COUNTY_PERCENT")):
            row = self.tables[table][0]
            for key, value in (("PIXELS", "0.5"), ("AREA_KM2", "0.001"), (percent, "99.8")):
                with self.subTest(table=table, field=key), patch.dict(row, {key: value}):
                    self.rejected(key)
        self.manifest["study_mask"]["study_pixels"] += 1
        self.rejected("hazard_coverage.csv")

    @staticmethod
    def redistribute(rows, counts):
        for row, n in zip(rows, counts, strict=True):
            row.update(PIXELS=str(n), AREA_KM2=str(n * 0.0009), COUNTY_PERCENT=str(100 * n / sum(counts)))

    def test_county_categories_must_reconcile_even_when_local_shares_are_correct(self):
        rows = self.tables["county_hazard_coverage"][:5]
        counts = [int(r["PIXELS"]) for r in rows]
        counts[0] -= 1
        counts[1] += 1
        self.redistribute(rows, counts)
        self.rejected("regional total")

    def test_support_uses_separate_county_totals_and_allows_empty_bins(self):
        rows = self.tables["county_hls_observation_support"][:3]
        total = sum(int(r["PIXELS"]) for r in rows)
        high = int(rows[2]["PIXELS"])
        self.redistribute(rows, [0, total - high, high])
        check_tables(self.tables, self.evidence)
        self.redistribute(rows, [0, total - high + 1, high])
        self.rejected("observation support")
        self.redistribute(rows, [0, total, 0])
        self.rejected("too few supported pixels")

    def test_history_definition_dates_and_raster_validity(self):
        row = self.tables["historical_occurrence_summary"][0]
        cases = {"INCIDENT_TYPE": "RX", "START_UTC": "1995-01-01T00:00:00Z",
                 "END_UTC_EXCLUSIVE": "2000-01-01T00:00:00Z", "PERIMETER_RECORDS": "99",
                 "VALID_PIXELS": "1", "VALID_OUTSIDE_STUDY_AREA": "2", "MEAN": "nan", "PATH": "wrong.tif"}
        cases.update(dict.fromkeys(("FILE_EXISTS", "GRID_VALID", "STRUCTURE_VALID", "VALID"), "False"))
        for key, value in cases.items():
            with self.subTest(field=key), patch.dict(row, {key: value}):
                self.rejected("historical_occurrence_summary.csv")

    def test_agreeing_history_records_can_still_be_inconsistent(self):
        selection = self.manifest["historical_selection"]
        self.evidence["historical_occurrence_selection"] = selection
        for field in ("selected_outside_counties", "excluded_non_wildfire_records",
                      "wildfire_records_outside_period", "source_records"):
            with self.subTest(field=field), patch.dict(selection, {field: selection[field] + 1}):
                self.rejected("disagree|rectangle")
        selection["last_selected_discovery_utc"] = selection["end_utc_exclusive"]
        self.rejected("exclusive end")

    def test_sensitivity_sample_bounds_and_baseline(self):
        rows = self.tables["weight_sensitivity"]
        baseline = next(r for r in rows if r["SCENARIO"] == "Baseline")
        for key, value in (("MEAN_ABSOLUTE_SCORE_CHANGE", "0.01"), ("TOP_QUINTILE_JACCARD", "0.5"),
                           ("CLASS_AGREEMENT_PERCENT", "99"), ("SAMPLE_PIXELS", "100.5")):
            with self.subTest(field=key), patch.dict(baseline, {key: value}):
                self.rejected(key)
        for n in (99, 150001):
            for row in rows:
                row["SAMPLE_PIXELS"] = str(n)
            self.rejected("SAMPLE_PIXELS")

    def test_sensitivity_overlap_and_sample_consistency(self):
        row = self.tables["weight_sensitivity"][1]
        for key, value in (("TOP_QUINTILE_JACCARD", "2.0"), ("MEAN_ABSOLUTE_SCORE_CHANGE", "1.2"),
                           ("SAMPLE_PIXELS", str(int(row["SAMPLE_PIXELS"]) + 1))):
            with self.subTest(field=key), patch.dict(row, {key: value}):
                self.rejected(key)

    def test_sensitivity_checks_weights_even_when_their_sum_is_one(self):
        equal = self.evidence["sensitivity_weights"]["Equal weights"]
        for value in (True, -0.1, 0.5, float("nan")):
            with self.subTest(value=value), patch.dict(equal, fuel_hazard=value):
                self.rejected("weight")
        equal.update(fuel_hazard=0.2, slope_hazard=2 / 6 - 0.2)
        self.rejected("Equal weights")
        del self.tables["weight_sensitivity"], self.evidence["sensitivity_weights"]
        self.manifest["weights"]["fuel_hazard"] = 0
        self.rejected("weight sum")

    def test_component_paths_and_hashes_must_identify_the_recorded_inputs(self):
        inputs = self.hpc["current_inputs"]
        for change in ({"sha256": "0" * 64}, {"path": "absent.tif"}):
            with self.subTest(change=change), patch.dict(inputs["fuel_hazard"], change):
                self.rejected("HPC input fuel_hazard")
        inputs["slope_hazard"], inputs["aspect_hazard"] = inputs["aspect_hazard"], inputs["slope_hazard"]
        self.rejected("HPC input")

    def test_inventory_must_be_unique_and_include_all_rasters(self):
        records = self.manifest["files"]
        records.append(records[0])
        self.rejected("Duplicate run inventory")
        records.pop()
        for path in self.hpc["outputs"].values():
            remaining = [item for item in records if item["path"] != path]
            with self.subTest(path=path), patch.dict(self.manifest, files=remaining):
                self.rejected("missing from run inventory")

    def test_rasterio_and_dask_share_execution_checks(self):
        self.manifest["engine"] = self.hpc["engine"] = "rasterio"
        self.hpc.pop("workers", None)
        self.hpc.pop("stages", None)
        check_tables(self.tables, self.evidence)
        self.hpc["execution_mode"] = "benchmark"
        self.rejected("scope")


class PublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.project = Path(temporary.name).resolve() / "project"
        for directory in ("docs", "outputs/dashboard", "outputs/tables", "images"):
            shutil.copytree(ROOT / directory, cls.project / directory)
        for name in ("README.md", NOTEBOOK, "data/snapshot_manifest.json", "evidence/dashboard_inventory.json", "evidence/release_validation.json",
                     "evidence/release_validation.md", "evidence/current_run_manifest.json",
                     "evidence/current_historical_occurrence_selection.json",
                     "evidence/current_hpc_result.json", "evidence/current_sensitivity_weights.json"):
            (cls.project / name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, cls.project / name)

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name).resolve()
        self.workspace = self.base / "workspace"
        self.target = self.base / "review"
        self.fixture_run("20261013T114500Z_abc12345")
        self.complete()

    def fixture_run(self, run_id):
        def evidence(name):
            raw = (self.project / "evidence" / ("current_" + name)).read_bytes()
            return raw.replace(provenance.ACCEPTED_RUN.encode(), run_id.encode())

        self.manifest = json.loads(evidence("run_manifest.json"))
        self.run = self.workspace / "outputs/publication" / self.manifest["run_id"]
        (self.run / "dashboard").mkdir(parents=True)
        for source in ("outputs/tables/*.csv", "images/*.png"):
            for file in self.project.glob(source):
                shutil.copyfile(file, self.run / file.name)
        for name in ("hpc_result.json", "historical_occurrence_selection.json", "sensitivity_weights.json"):
            (self.run / name).write_bytes(evidence(name))
        self.dashboard = self.run / "dashboard" / (DASHBOARD + ".html")
        raw = b"<!DOCTYPE html><html><body>Standalone run only</body></html>"
        self.dashboard.write_bytes(raw)
        # Keep the real component and raster records. Only the standalone HTML is a stand-in.
        path = self.dashboard.relative_to(self.workspace).as_posix()
        record, = [item for item in self.manifest["files"] if item["path"] == path]
        record.update(bytes=len(raw), sha256=hashlib.sha256(raw).hexdigest())
        write_json(self.run / "run_manifest.json", self.manifest)

    def complete(self, *, revised=False):
        # Create genuine private records from the reviewed inventory without
        # requiring the separate source archive or analytical libraries.
        initial = (self.project / "data/snapshot_manifest.json").read_bytes()
        working = json.loads(initial)
        refresh = self.manifest["data_mode"] == "refresh"
        if refresh:
            self.manifest["snapshot_manifest_sha256"] = None
            (self.run / provenance.START).unlink(missing_ok=True)
        else:
            (self.workspace / "snapshot_manifest.json").write_bytes(initial)
            working["release_manifest_sha256"] = snapshot.RELEASE_SHA256
        if revised:
            working["recipe_sha256"] = "a" * 64
        working["path_aliases"] = [self.workspace.as_posix()]
        probe = {"source_crs": "EPSG:4326", "target_crs": "EPSG:26912", "proj_network": False,
                 "historical_controls_passed": 10, "washington_check_passed": True,
                 "forward": "Inverse of NAD83 to WGS 84 (1) + UTM zone 12N",
                 "reverse": "Inverse of UTM zone 12N + NAD83 to WGS 84 (1)"}
        write_json(self.run / provenance.PREFLIGHT, probe)
        state = dict(repository=self.project, root=self.workspace, output=self.run,
                     initial_digest=self.manifest["snapshot_manifest_sha256"],
                     recipe=working["recipe_sha256"], mode=self.manifest["data_mode"],
                     engine=self.manifest["engine"], rebuild=self.manifest["rebuild_derived"],
                     model_version=self.manifest["model_version"],
                     preflight_sha256=snapshot.sha256(self.run / provenance.PREFLIGHT))
        provenance.record(state, working, json.dumps(working).encode())
        write_json(self.run / "run_manifest.json", self.manifest)

    def invoke(self, *args):
        output = io.StringIO()
        with contextlib.redirect_stdout(output):
            export.main([str(self.workspace), *map(str, args)], repository=self.project)
        return output.getvalue()

    def rejected(self, message, *args):
        before = inventory(self.project), inventory(self.base)
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit) as failure:
            self.invoke(*(args or ("--stage", self.target)))
        self.assertEqual(failure.exception.code, 1)
        self.assertIn(message, errors.getvalue())
        self.assertEqual(before, (inventory(self.project), inventory(self.base)))
        self.assertFalse(self.target.exists())

    @contextlib.contextmanager
    def replace(self, name, data):
        path = self.project / name
        original = path.read_bytes()
        try:
            path.write_bytes(data)
            yield
        finally:
            path.write_bytes(original)

    def test_changed_results_stage_with_explicit_dashboard_hold(self):
        table = self.run / "facility_proximity.csv"
        original = table.read_bytes()
        table.write_bytes(original.replace(b"Shelters,1,37,", b"Shelters,2,36,"))
        self.complete()
        self.assertIn("Dashboard reconciliation required", self.invoke("--stage", self.target))
        review = json.loads((self.target / "review.json").read_bytes())
        self.assertEqual(review["dashboard_reconciliation"], {
            "required": True, "reference_run_id": provenance.ACCEPTED_RUN,
            "changed_tables": ["outputs/tables/facility_proximity.csv"],
        })
        self.assertEqual(inventory(self.project / "docs"), inventory(self.target / "docs"))

    def test_different_reference_run_requires_review_even_when_tables_match(self):
        path = "evidence/dashboard_inventory.json"
        record = json.loads((self.project / path).read_bytes())
        record["run_id"] = "20261012T180540Z_deadbeef"
        with self.replace(path, json.dumps(record).encode()):
            self.assertIn("Dashboard reconciliation required", self.invoke("--dry-run"))

    def test_default_and_explicit_dry_runs_are_read_only(self):
        before = inventory(self.project), inventory(self.base)
        self.assertIn("Dry run passed", self.invoke())
        self.assertIn("Dry run passed", self.invoke("--dry-run", "--run", self.run))
        self.assertEqual(before, (inventory(self.project), inventory(self.base)))

    def test_snapshot_preserves_reviewed_site_summaries_and_validation(self):
        self.fixture_run(provenance.ACCEPTED_RUN)
        history = self.run / "historical_occurrence_summary.csv"
        history.write_bytes(history.read_bytes().replace(b"<WORKSPACE>", str(self.workspace).encode()))
        # Only this test substitutes the digest for the small HTML fixture.
        checksum = provenance.text_digest((self.run / "run_manifest.json").read_bytes())
        self.enterContext(patch.object(provenance, "ACCEPTED_MANIFEST", checksum))
        before = inventory(self.project)
        (self.run / "private.csv").write_bytes(b"never copy")
        (self.run / "debug.png").write_bytes(b"never copy")
        self.invoke("--run", self.run, "--stage", self.target)
        self.assertEqual(before, inventory(self.project))
        self.assertEqual(inventory(self.project / "docs"), inventory(self.target / "docs"))
        for name in ("README.md", NOTEBOOK):
            self.assertEqual((self.target / name).read_bytes(), (self.project / name).read_bytes())
        for name in ("evidence/release_validation.json", "evidence/release_validation.md",
                     "outputs/tables/private.csv", "images/debug.png"):
            self.assertFalse((self.target / name).exists())
        report = json.loads((self.target / "review.json").read_bytes())
        self.assertEqual(report["standalone_dashboard"]["bytes"], self.dashboard.stat().st_size)
        self.assertEqual(report["reference_site"]["bytes"], (self.project / "docs/index.html").stat().st_size)
        self.assertIn("Verified", self.invoke("--run", self.run, "--verify-stage", self.target))
        changed = self.target / "docs/assets/app.js"
        changed.write_bytes(b"changed")
        with self.assertRaisesRegex(SystemExit, "1"), contextlib.redirect_stderr(io.StringIO()):
            self.invoke("--run", self.run, "--verify-stage", self.target)
        self.assertEqual(changed.read_bytes(), b"changed")

    def test_refresh_updates_only_summary_and_metadata(self):
        self.manifest["data_mode"] = "refresh"
        write_json(self.run / "run_manifest.json", self.manifest)
        (self.run / "weight_sensitivity.csv").unlink()
        (self.run / "sensitivity_weights.json").unlink()
        self.complete()
        self.invoke("--stage", self.target)
        source = (self.project / "README.md").read_bytes()
        output = (self.target / "README.md").read_bytes()
        self.assertEqual(source.split(START.encode())[0], output.split(START.encode())[0])
        self.assertEqual(source.split(END.encode())[1], output.split(END.encode())[1])
        summary = output.decode().split(START)[1].split(END)[0].strip()
        self.assertIn("Candidate refresh pending review", summary)
        self.assertIn("complete refresh run", summary)
        self.assertNotIn("snapshot", summary)
        self.assertNotIn("Sensitivity uses", summary)
        self.assertFalse((self.target / "outputs/tables/weight_sensitivity.csv").exists())
        old = json.loads((self.project / NOTEBOOK).read_bytes())
        new = json.loads((self.target / NOTEBOOK).read_bytes())
        self.assertEqual(new["metadata"]["portfolio"]["accepted_run"], provenance.ACCEPTED_RUN)
        self.assertEqual(new["metadata"]["portfolio"]["proposed_run"], self.run.name)
        for a, b in zip(old["cells"], new["cells"], strict=True):
            if a["id"] == "release-summary":
                # The README follows checkout line endings, while notebook cells use LF.
                readme_summary = summary.replace("\r\n", "\n")
                notebook_summary = "".join(b["source"]).replace("\r\n", "\n")
                self.assertIn(readme_summary, notebook_summary)
            else:
                self.assertEqual(a, b)

    def test_historical_identity_depends_on_reviewed_evidence_and_outputs(self):
        original = (ROOT / "evidence/current_run_manifest.json").read_bytes()
        self.assertEqual(provenance.text_digest(original), provenance.ACCEPTED_MANIFEST)
        self.fixture_run(provenance.ACCEPTED_RUN)
        (self.run / "run_manifest.json").write_bytes(original)
        self.assertEqual(select_run(self.workspace, self.run), self.run)
        self.assertNotEqual(select_run(self.workspace), self.run)
        write_json(self.run / "run_manifest.json", self.manifest)
        self.rejected("Historical run ID", "--run", self.run, "--stage", self.target)
        # Account for the fixture HTML only, then try a valid but different figure.
        checksum = provenance.text_digest((self.run / "run_manifest.json").read_bytes())
        with patch.object(provenance, "ACCEPTED_MANIFEST", checksum):
            shutil.copyfile(self.run / "hazard_overview.png", self.run / "county_exposure.png")
            self.rejected("reviewed outputs", "--run", self.run, "--dry-run")

    def test_new_runs_never_approve_themselves(self):
        for rebuild, revised, kind in [(False, False, "reproduction"), (True, False, "verification"),
                                       (True, True, "candidate")]:
            with self.subTest(kind=kind):
                self.manifest["rebuild_derived"] = rebuild
                self.complete(revised=revised)
                target = self.base / kind
                self.assertIn(kind, self.invoke("--run", self.run, "--stage", target))
                review = json.loads((target / "review.json").read_bytes())
                self.assertEqual(review["classification"], kind)
                self.assertTrue(all((target / path).is_file() for path in review["changed"]))
                self.assertTrue(review["dashboard_reconciliation"]["required"])
                self.assertEqual(review["accepted_run"], provenance.ACCEPTED_RUN)
                self.assertNotIn(self.workspace.as_posix(), json.dumps(review))
                self.assertNotIn("Accepted snapshot run", (target / "README.md").read_text(encoding="utf8"))
                metadata = json.loads((target / NOTEBOOK).read_bytes())["metadata"]["portfolio"]
                self.assertEqual(metadata["proposed_run"], self.run.name)
                self.assertEqual(metadata["accepted_run"], provenance.ACCEPTED_RUN)
                self.assertTrue((target / "evidence/proposed_run_manifest.json").is_file())
                self.assertFalse((target / "evidence/current_run_manifest.json").exists())
                for private in (provenance.START, provenance.FINAL, provenance.PREFLIGHT, provenance.IDENTITY):
                    self.assertFalse(list(target.rglob(private)))

    def test_reject_conflicting_manifest_and_receipt(self):
        for key, value in [("rebuild_derived", "false"), ("rebuild_derived", 1),
                           ("snapshot_manifest_sha256", "f" * 64), ("model_version", "2.0"),
                           ("study_mask", dict(self.manifest["study_mask"], sha256="f" * 64))]:
            with self.subTest(field=key):
                write_json(self.run / "run_manifest.json", {**self.manifest, key: value})
                for chosen in (None, self.run):
                    with self.assertRaises(ValueError):
                        select_run(self.workspace, chosen)
        write_json(self.run / "run_manifest.json", self.manifest)
        path = self.run / provenance.IDENTITY
        record = json.loads(path.read_bytes())
        for key, value in [("review_status", "accepted"), ("run_id", provenance.ACCEPTED_RUN),
                           ("recipe_sha256", "f" * 64), ("vector_method", "explicit"),
                           ("completed_inventory_sha256", "e" * 64), ("stage_settings_sha256", "0" * 64)]:
            with self.subTest(field=key):
                write_json(path, {**record, key: value})
                with self.assertRaises(ValueError):
                    select_run(self.workspace)
        path.unlink()
        self.rejected("run_identity.json", "--stage", self.target)

    def test_cannot_drop_completed_sensitivity_results(self):
        (self.run / "sensitivity_weights.json").unlink()
        (self.run / "weight_sensitivity.csv").unlink()
        self.rejected("availability differs", "--dry-run")

    def test_missing_or_changed_evidence_prevents_verification(self):
        self.invoke("--stage", self.target)
        for name in (provenance.START, provenance.FINAL, provenance.PREFLIGHT, "county_exposure.png"):
            with self.subTest(name=name):
                path = self.run / name
                before = path.read_bytes()
                path.write_bytes((self.run / "hazard_overview.png").read_bytes())
                with self.assertRaises(SystemExit), contextlib.redirect_stderr(io.StringIO()):
                    self.invoke("--verify-stage", self.target)
                path.write_bytes(before)
        self.assertIn("Verified", self.invoke("--verify-stage", self.target))

    def test_selected_input_must_match_completed_inventory(self):
        source = next(row for row in self.manifest["files"] if row["path"].startswith("data/"))
        source["sha256"] = "a" * 64
        write_json(self.run / "run_manifest.json", self.manifest)
        self.rejected("completed inventory disagree", "--dry-run")

    def test_only_rebuild_permits_a_revised_snapshot_recipe(self):
        self.complete(revised=True)
        self.rejected("snapshot replay requires", "--dry-run")

    def test_missing_duplicate_and_reversed_markers_leave_files_intact(self):
        for text in (START, END, START + START + END, END + START):
            with self.subTest(text=text), self.replace("README.md", text.encode()):
                self.rejected("marker pair")

    def test_duplicate_notebook_cell_is_not_silently_repaired(self):
        notebook = json.loads((self.project / NOTEBOOK).read_bytes())
        notebook["cells"].append({"id": "release-summary", "cell_type": "markdown"})
        with self.replace(NOTEBOOK, json.dumps(notebook).encode()):
            self.rejected("release-summary markdown cell")

    def test_no_unpassed_or_mislabeled_run(self):
        for key, value, message in (("analytical_qa_passed", "false", "analytical QA"),
                                    ("run_id", "wrong", "run_id"), ("data_mode", "other", "data mode")):
            with self.subTest(key=key):
                write_json(self.run / "run_manifest.json", {**self.manifest, key: value})
                self.rejected(message, "--run", self.run, "--stage", self.target)

    def test_explicit_run_does_not_scan_unrelated_runs(self):
        other = self.run.parent / "newer"
        other.mkdir()
        write_json(other / "run_manifest.json", {"analytical_qa_passed": False})
        self.assertEqual(select_run(self.workspace), self.run)
        (other / "run_manifest.json").write_bytes(b"{")
        self.assertEqual(select_run(self.workspace, self.run), self.run)
        self.rejected("directly under", "--run", self.base, "--stage", self.target)

    def test_malformed_newer_run_stops_discovery_without_fallback_or_writes(self):
        other = self.run.parent / "20261211T123000Z_deadbeef"
        other.mkdir()
        path = other / "run_manifest.json"
        write_json(path, {})
        self.rejected(f"{other.name}/run_manifest.json: analytical_qa_passed", "--dry-run")
        self.rejected(f"{other.name}/run_manifest.json: analytical_qa_passed", "--stage", self.target)
        self.assertIn(self.run.name, self.invoke("--run", self.run))
        for raw in (b"", b"{", b"null", b"[]", b'{"analytical_qa_passed": false, "invalid": NaN}',
                    b'{"analytical_qa_passed": true, "analytical_qa_passed": false}'):
            with self.subTest(raw=raw):
                path.write_bytes(raw)
                with self.assertRaisesRegex(ValueError, other.name):
                    select_run(self.workspace)
        path.unlink()
        with self.assertRaisesRegex(ValueError, "Missing file run_manifest"):
            select_run(self.workspace)

    def test_auto_and_explicit_selection_validate_the_same_fields(self):
        other = self.run.parent / "20261211T123000Z_deadbeef"
        other.mkdir()
        candidate = dict(self.manifest, run_id=other.name)
        for field, bad in (("analytical_qa_passed", 0), ("analytical_qa_passed", "false"),
                           ("coverage_mask_validation_passed", 1), ("run_id", self.run.name),
                           ("portfolio_version", "v1"), ("execution_scope", "partial"), ("engine", "other"),
                           ("completed_utc", "no date"), ("elapsed_seconds", True),
                           ("snapshot_manifest_sha256", "invalid"), ("files", []), ("files", [None])):
            with self.subTest(field=field, value=bad):
                write_json(other / "run_manifest.json", {**candidate, field: bad})
                for chosen in (None, other):
                    with self.assertRaisesRegex(ValueError, f"{other.name}.*{field}"):
                        select_run(self.workspace, chosen)

    def test_only_explicit_qa_failure_permits_reported_fallback(self):
        other = self.run.parent / "20261211T123000Z_deadbeef"
        other.mkdir()
        write_json(other / "run_manifest.json", {"analytical_qa_passed": False})
        output = self.invoke("--dry-run")
        self.assertIn(f"Skipped {other.name}: failed analytical QA", output)
        self.assertIn(f"Run {self.run.name}", output)
        self.rejected("failed analytical QA", "--run", other, "--stage", self.target)

    def test_incomplete_and_invalid_inputs(self):
        (self.run / "sensitivity_weights.json").unlink()
        self.rejected("supplied together")
        (self.run / "weight_sensitivity.csv").unlink()
        self.dashboard.write_bytes(b"wrong")
        self.rejected("Standalone dashboard")
        self.dashboard.write_bytes(b"<!DOCTYPE html><html><body>Standalone run only</body></html>")
        (self.run / "county_exposure.csv").write_bytes(b"COUNTY_NAME\n")
        self.rejected("county_exposure.csv")

    def test_impossible_estimate_stops_dry_run_and_stage_without_writes(self):
        path = self.run / "county_exposure.csv"
        rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"))))
        row = next(r for r in rows if r["COUNTY_NAME"] == "Salt Lake County")
        row["EST_ACS_POP_EXPOSED"] = "2500000"
        with path.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
            writer.writeheader()
            writer.writerows(rows)
        message = "Salt Lake County: EST_ACS_POP_EXPOSED 2,500,000 exceeds TOTAL_ACS_POPULATION"
        self.rejected(message, "--dry-run")
        self.rejected(message, "--stage", self.target)

    def test_mixed_run_evidence_and_incomplete_tables_fail(self):
        hpc = self.run / "hpc_result.json"
        original = hpc.read_bytes()
        report = json.loads(original)
        report["outputs"]["hazard_class"] = "outputs/publication/another/rasters/class.tif"
        write_json(hpc, report)
        self.rejected("different run")
        hpc.write_bytes(original)
        for name, message in (("facility_proximity", "proximity classes"),
                              ("county_hazard_coverage", "county coverage"),
                              ("county_hls_observation_support", "observation support")):
            with self.subTest(name=name):
                table = self.run / (name + ".csv")
                data = table.read_bytes()
                table.write_bytes(b"\n".join(data.splitlines()[:2]) + b"\n")
                self.rejected(message)
                table.write_bytes(data)

    def test_interrupted_write_leaves_no_partial_folder(self):
        write = Path.write_bytes

        def interrupt(path, content):
            if path.name == "index.html":
                raise OSError("simulated interruption")
            return write(path, content)

        with patch.object(Path, "write_bytes", interrupt):
            self.rejected("simulated interruption")
        self.assertEqual(list(self.base.iterdir()), [self.workspace])

    def test_dashboard_navigation_and_dynamic_layers(self):
        files = reviewed_site(self.project)
        site = {p.removeprefix("docs/"): content for p, content in files.items()}
        for page in PAGES:
            path = page + "index.html"
            with self.subTest(page=page), self.assertRaisesRegex(ValueError, "four project routes"):
                check_pages({**site, path: site[path].replace(b"portfolio-phase-nav", b"legacy")})
        with self.replace("docs/assets/data/wui.json", b"{}"):
            self.rejected("polygon layer")
        with self.replace("docs/forecasting/index.html", b"changed"):
            self.rejected("mismatched site file")

    def test_missing_and_unlisted_site_files_stop_staging(self):
        name = self.project / "docs/assets/data/salt-lake.json"
        original = name.read_bytes()
        try:
            name.unlink()
            self.rejected("Missing file assets/data/salt-lake.json")
        finally:
            name.write_bytes(original)
        extra = self.project / "docs/unreviewed.tmp"
        try:
            extra.write_bytes(b"unexpected")
            self.rejected("Unreviewed site inventory")
        finally:
            extra.unlink()

    def test_destination_and_input_boundaries(self):
        for path in (self.project / "docs/preview", self.workspace / "stage", self.base, self.run):
            self.rejected("Publication check failed", "--stage", path)
        for path in ("../private", "/absolute", "C:/outside", "x\\..\\file"):
            with self.assertRaises(ValueError):
                read_file(self.workspace, path)

    def test_failed_round_trip_cleans_up_temporary_output(self):
        with patch.object(export, "verify", side_effect=OSError("simulated read error")):
            self.rejected("simulated read error")
        self.assertEqual(list(self.base.iterdir()), [self.workspace])

    def test_verification_rejects_unexpected_or_missing_files(self):
        folder = self.base / "small"
        folder.mkdir()
        (folder / "extra").write_bytes(b"unexpected")
        for expected in ({}, {"extra": b"unexpected", "absent": b"data"}):
            with self.assertRaisesRegex(ValueError, "Unexpected or missing"):
                export.verify(folder, expected)


if __name__ == "__main__":
    unittest.main()
