"""Exercise the exporter with public fixtures and a small stand-in for the run HTML."""

import contextlib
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
from wui.publication import DASHBOARD, END, NOTEBOOK, START, select_run
from wui.publication_site import PAGES, check_pages, read_file, reviewed_site


def inventory(directory):
    return {p.relative_to(directory): hashlib.sha256(p.read_bytes()).digest()
            for p in directory.rglob("*") if p.is_file()}


def write_json(path, data):
    path.write_text(json.dumps(data), encoding="utf-8")


class PublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        temporary = tempfile.TemporaryDirectory()
        cls.addClassCleanup(temporary.cleanup)
        cls.project = Path(temporary.name).resolve() / "project"
        for directory in ("docs", "outputs/dashboard", "outputs/tables", "images"):
            shutil.copytree(ROOT / directory, cls.project / directory)
        for name in ("README.md", NOTEBOOK, "evidence/release_validation.json",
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
        self.manifest = json.loads((self.project / "evidence/current_run_manifest.json").read_bytes())
        self.run = self.workspace / "outputs/publication" / self.manifest["run_id"]
        (self.run / "dashboard").mkdir(parents=True)
        for source in ("outputs/tables/*.csv", "images/*.png"):
            for file in self.project.glob(source):
                shutil.copyfile(file, self.run / file.name)
        for name in ("hpc_result.json", "historical_occurrence_selection.json", "sensitivity_weights.json"):
            shutil.copyfile(self.project / "evidence" / ("current_" + name), self.run / name)
        self.dashboard = self.run / "dashboard" / (DASHBOARD + ".html")
        raw = b"<!DOCTYPE html><html><body>Standalone run only</body></html>"
        self.dashboard.write_bytes(raw)
        self.manifest["files"] = [{"path": self.dashboard.relative_to(self.workspace).as_posix(),
                                   "bytes": len(raw), "sha256": hashlib.sha256(raw).hexdigest()}]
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

    def test_default_and_explicit_dry_runs_are_read_only(self):
        before = inventory(self.project), inventory(self.base)
        self.assertIn("Dry run passed", self.invoke())
        self.assertIn("Dry run passed", self.invoke("--dry-run", "--run", self.run))
        self.assertEqual(before, (inventory(self.project), inventory(self.base)))

    def test_snapshot_preserves_reviewed_site_summaries_and_validation(self):
        before = inventory(self.project)
        (self.run / "private.csv").write_bytes(b"never copy")
        (self.run / "debug.png").write_bytes(b"never copy")
        self.invoke("--stage", self.target)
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
        self.assertIn("Verified", self.invoke("--verify-stage", self.target))
        changed = self.target / "docs/assets/app.js"
        changed.write_bytes(b"changed")
        with self.assertRaisesRegex(SystemExit, "1"), contextlib.redirect_stderr(io.StringIO()):
            self.invoke("--verify-stage", self.target)
        self.assertEqual(changed.read_bytes(), b"changed")

    def test_refresh_updates_only_summary_and_metadata(self):
        self.manifest["data_mode"] = "refresh"
        write_json(self.run / "run_manifest.json", self.manifest)
        (self.run / "weight_sensitivity.csv").unlink()
        (self.run / "sensitivity_weights.json").unlink()
        self.invoke("--stage", self.target)
        source = (self.project / "README.md").read_bytes()
        output = (self.target / "README.md").read_bytes()
        self.assertEqual(source.split(START.encode())[0], output.split(START.encode())[0])
        self.assertEqual(source.split(END.encode())[1], output.split(END.encode())[1])
        summary = output.decode().split(START)[1].split(END)[0].strip()
        self.assertIn("Accepted refresh run", summary)
        self.assertIn("complete refresh run", summary)
        self.assertNotIn("snapshot", summary)
        self.assertNotIn("Sensitivity uses", summary)
        self.assertFalse((self.target / "outputs/tables/weight_sensitivity.csv").exists())
        old = json.loads((self.project / NOTEBOOK).read_bytes())
        new = json.loads((self.target / NOTEBOOK).read_bytes())
        for a, b in zip(old["cells"], new["cells"], strict=True):
            if a["id"] == "release-summary":
                # The README follows checkout line endings, while notebook cells use LF.
                readme_summary = summary.replace("\r\n", "\n")
                notebook_summary = "".join(b["source"]).replace("\r\n", "\n")
                self.assertIn(readme_summary, notebook_summary)
            else:
                self.assertEqual(a, b)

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

    def test_incomplete_and_invalid_inputs(self):
        (self.run / "sensitivity_weights.json").unlink()
        self.rejected("supplied together")
        (self.run / "weight_sensitivity.csv").unlink()
        self.dashboard.write_bytes(b"wrong")
        self.rejected("Standalone dashboard")
        self.dashboard.write_bytes(b"<!DOCTYPE html><html><body>Standalone run only</body></html>")
        (self.run / "county_exposure.csv").write_bytes(b"COUNTY_NAME\n")
        self.rejected("county_exposure.csv")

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
