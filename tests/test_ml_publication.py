"""Regression checks for the standalone and portfolio editions, using public data only."""

import contextlib
import hashlib
import inspect
import json
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]
from build_ml_presentation import ARCHIVE, MANIFEST, build
from wui.ml_manifest import hosted_manifest
from wui.publication_site import Page, reviewed_site


def inventory(folder):
    return {p.relative_to(folder).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in folder.rglob("*") if p.is_file()}


@contextlib.contextmanager
def changed(path, content):
    original = path.read_bytes()
    try:
        if content is None:
            path.unlink()
        else:
            path.write_bytes(content)
        yield
    finally:
        path.write_bytes(original)


class MLPublicationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        scratch = tempfile.TemporaryDirectory()
        cls.addClassCleanup(scratch.cleanup)
        cls.base = Path(scratch.name).resolve()
        cls.repo = cls.base / "review checkout"
        for name in ("docs", "scripts", "src", "outputs/tables", ARCHIVE):
            shutil.copytree(ROOT / name, cls.repo / name, ignore=shutil.ignore_patterns("__pycache__"))
        inventory_path = "evidence/dashboard_inventory.json"
        shutil.copyfile(ROOT / inventory_path, cls.repo / inventory_path)
        cls.ml = cls.repo / "docs/ml"
        cls.cli = cls.repo / "scripts/build_ml_presentation.py"

    def setUp(self):
        scratch = tempfile.TemporaryDirectory(dir=self.base)
        self.addCleanup(scratch.cleanup)
        self.out = Path(scratch.name)

    def invoke(self, script, *args, success=True):
        result = subprocess.run([sys.executable, "-I", "-S", str(script), *map(str, args)],
                                cwd=self.out, text=True, capture_output=True, timeout=60)
        if success:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout) if result.stdout else {}
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("Traceback", result.stderr)
        return result.stderr

    def test_both_stages_from_unrelated_directory(self):
        original = inventory(self.repo)
        for target, prefix in (("offline", ""), ("hosted", "ml/")):
            with self.subTest(target=target):
                stage = self.out / target
                args = ("--target", target)
                report = self.invoke(self.cli, *args, "--stage", stage)
                before = inventory(stage)
                self.assertEqual(report["target"], target)
                self.assertEqual(report["verified_files"], len(before))
                self.assertEqual(report["sha256"], before[prefix + "index.html"])
                self.assertEqual(report, self.invoke(self.cli, *args, "--verify-stage", stage))
                self.assertEqual(inventory(stage), before)
                result = self.invoke(stage / prefix / "viewer.py", "--verify")
                self.assertEqual(result["verified_files"], 50)
                self.assertEqual((result["new_model_fits"], result["new_predictions"]), (0, 0))
                if target == "offline":
                    self.invoke(stage / "viewer.py", "--build")
                    self.assertEqual(inventory(stage), before)
                else:
                    self.assertEqual(before, inventory(self.repo / "docs"))
        self.assertEqual(original, inventory(self.repo))

    def test_original_matches_all_historical_files(self):
        history = ROOT / "evidence/history/2026-10-16-4977792/release_file_checksums.json"
        records = json.loads(history.read_bytes())
        reference = {k.removeprefix("docs/ml/"): v for k, v in records.items() if k.startswith("docs/ml/")}
        result = build(self.repo, "offline")
        self.assertEqual(len(result), 51)
        self.assertEqual(reference, {k: {"bytes": len(b), "sha256": hashlib.sha256(b).hexdigest()}
                                     for k, b in result.items()})

    def test_both_builds_ignore_missing_or_stale_generated_html(self):
        for target in ("offline", "hosted"):
            with self.subTest(target=target):
                result = build(self.repo, target)
                with changed(self.ml / "index.html", None):
                    self.assertEqual(build(self.repo, target), result)
                with changed(self.ml / "index.html", b"stale"):
                    self.assertEqual(build(self.repo, target), result)

    def test_maps_anchors_and_navigation(self):
        for target, prefix in (("offline", ""), ("hosted", "ml/")):
            files = build(self.repo, target)
            html = files[prefix + "index.html"]
            page = Page(html)
            for year in range(2013, 2022):
                image = f"figures/map_{year}.png"
                self.assertIn(f"map-{year}", page.ids)
                self.assertIn(f"#map-{year}", page.resources)
                self.assertIn(image, page.resources)
                self.assertIn(prefix + image, files)
            if target == "offline":
                self.assertEqual(page.menus, 0)
                for link in page.resources:
                    url = urlsplit(link)
                    if url.scheme or url.netloc:
                        continue
                    if url.path:
                        self.assertIn(url.path, files)
                    if url.fragment:
                        self.assertIn(url.fragment, page.ids)
            else:
                self.assertEqual(page.links, ["../", "../history/", "../forecasting/"])
                self.assertEqual(page.current, 1)
                for text in (b"Project at a glance", b"/releases/tag/ml-v1.0.0", b"Next phase",
                             b"--target offline", b"--target hosted"):
                    self.assertIn(text, html)

    def test_hosted_legacy_command_cannot_overwrite_page(self):
        before = inventory(self.repo)
        for options in (("--build",), ("--build", "--verify")):
            error = self.invoke(self.ml / "viewer.py", *options, success=False)
            self.assertIn("In-place builds are disabled", error)
        self.assertEqual(before, inventory(self.repo))

    def test_wrong_target_and_tampered_stages_are_rejected(self):
        folder = self.out / "stage"
        self.invoke(self.cli, "--target", "offline", "--stage", folder)
        self.invoke(self.cli, "--target", "hosted", "--verify-stage", folder, success=False)
        for path in ("index.html", MANIFEST, "data/annual_comparison.csv"):
            with self.subTest(path=path), changed(folder / path, b"changed"):
                self.invoke(self.cli, "--target", "offline", "--verify-stage", folder, success=False)
                self.assertEqual((folder / path).read_bytes(), b"changed")

    def test_unsafe_output_locations_are_rejected(self):
        for path in (self.repo / "docs/review", self.repo / "review", self.out):
            self.invoke(self.cli, "--target", "offline", "--stage", path, success=False)
        self.assertEqual(list(self.out.iterdir()), [])
        self.assertFalse((self.repo / "review").exists())
        self.assertFalse((self.repo / "docs/review").exists())

    def test_missing_or_changed_shared_inputs_stop_both_targets(self):
        for path, content in (("data/model_comparison.csv", b"altered"), ("figures/map_2017.png", None)):
            with changed(self.ml / path, content):
                before = inventory(self.repo)
                for target in ("offline", "hosted"):
                    folder = self.out / target
                    error = self.invoke(self.cli, "--target", target, "--stage", folder, success=False)
                    self.assertIn(path, error)
                    self.assertFalse(folder.exists())
                self.assertEqual(before, inventory(self.repo))

    def test_layout_changes_never_rewrite_checksums(self):
        path = self.repo / "scripts/ml_presentation/hosted_header.html.in"
        template = path.read_bytes()
        original = (self.ml / MANIFEST).read_bytes()
        for marker in (b"portfolio-phase-nav", b"Project at a glance", b"../forecasting/"):
            self.assertIn(marker, template)
            with self.subTest(marker=marker), changed(path, template.replace(marker, b"missing")):
                with self.assertRaisesRegex(ValueError, "approved manifest"):
                    build(self.repo, "hosted")
                self.assertEqual((self.ml / MANIFEST).read_bytes(), original)
                self.assertEqual(len(build(self.repo, "offline")), 51)

    def test_frozen_manifest_and_text_are_independently_checked(self):
        for name in (MANIFEST, "viewer.py.txt", "REPRODUCIBILITY.md.txt"):
            with self.subTest(name=name), changed(self.repo / ARCHIVE / name, b"changed"):
                with self.assertRaises(ValueError):
                    build(self.repo, "offline")

    def assert_manifest_rejected(self, content, message):
        verify = runpy.run_path(str(self.ml / "viewer.py"))["verify"]
        with changed(self.ml / MANIFEST, content):
            for entry, check in (("viewer", lambda: verify(self.ml)),
                                 ("active notebook", lambda: verify(self.ml, active_notebook=True)),
                                 ("builder", lambda: build(self.repo, "hosted")),
                                 ("exporter", lambda: reviewed_site(self.repo))):
                with self.subTest(entry=entry), self.assertRaisesRegex(ValueError, message):
                    check()

    def test_standalone_checks_match_builder_and_frozen_inventory(self):
        standalone = runpy.run_path(str(self.ml / "viewer.py"))["hosted_manifest"]
        self.assertEqual(inspect.getsource(standalone), inspect.getsource(hosted_manifest))
        hosted = json.loads((self.ml / MANIFEST).read_bytes())
        frozen = json.loads((self.repo / ARCHIVE / MANIFEST).read_bytes())
        # The frozen manifest supplies all original paths and the shared evidence hashes.
        original = {**hosted, "files": list(reversed(frozen["files"]))}
        for key in ("version", "schema_version", "hash_algorithm", "notebook_input_sha256"):
            self.assertEqual(hosted[key], frozen[key])
        self.assertEqual(hosted_manifest(json.dumps(original)), original)

    def test_hosted_metadata_consistent_across_all_entry_points(self):
        data = json.loads((self.ml / MANIFEST).read_bytes())
        for key, value in (("schema_version", True), ("schema_version", 2),
                           ("hash_algorithm", "SHA-1"), ("notebook_input_sha256", "0" * 64),
                           ("presentation_target", "offline"), ("presentation_build", {"source_release": "other"})):
            with self.subTest(key=key, value=value):
                self.assert_manifest_rejected(json.dumps({**data, key: value}).encode(), key)
                self.assert_manifest_rejected(json.dumps({k: v for k, v in data.items() if k != key}).encode(), key)
        duplicate = b'{"version":"other",' + json.dumps(data).encode()[1:]
        self.assert_manifest_rejected(duplicate, "Duplicate ML manifest key")
        with changed(self.ml / MANIFEST, duplicate):
            self.assertEqual(len(build(self.repo, "offline")), 51)

    def test_empty_duplicate_and_wrong_version_manifests_fail(self):
        data = json.loads((self.ml / MANIFEST).read_bytes())
        self.assert_manifest_rejected(json.dumps({**data, "version": "1.0.1"}).encode(), "version")
        rows = data["files"]
        for files in ([], [rows[0]] * 50, rows[:-1], rows + [rows[0]]):
            with self.subTest(count=len(files)):
                self.assert_manifest_rejected(json.dumps({**data, "files": files}).encode(), "50 distinct")
        for edits, message in (({"path": "../other"}, "Shared ML evidence"),
                               ({"sha256": "0" * 64}, "Shared ML evidence"),
                               ({"bytes": True}, "Invalid ML inventory"),
                               ({"sha256": "invalid"}, "Invalid ML inventory")):
            with self.subTest(edits=edits):
                files = [{**rows[0], **edits}, *rows[1:]]
                self.assert_manifest_rejected(json.dumps({**data, "files": files}).encode(), message)

    def test_hosted_notebook_keeps_source_only_execution_check(self):
        verify = runpy.run_path(str(self.ml / "viewer.py"))["verify"]
        path = self.ml / "wui_ml_v1_snapshot.ipynb"
        notebook = json.loads(path.read_bytes())
        notebook["metadata"]["test"] = True
        with changed(path, json.dumps(notebook).encode()):
            self.assertEqual(verify(self.ml, active_notebook=True)["verified_files"], 50)
            with self.assertRaisesRegex(ValueError, "Release file differs"):
                verify(self.ml)
        notebook["cells"][0]["source"] = ["altered"]
        with changed(path, json.dumps(notebook).encode()):
            with self.assertRaisesRegex(ValueError, "notebook source differs"):
                verify(self.ml, active_notebook=True)


if __name__ == "__main__":
    unittest.main()
