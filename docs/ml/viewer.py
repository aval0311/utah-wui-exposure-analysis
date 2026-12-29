"""Verify the hosted ML evidence. The repository builder stages both HTML editions."""

import argparse
import hashlib
import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NOTEBOOK = "wui_ml_v1_snapshot.ipynb"
MANIFEST = "release_manifest.json"


# Standalone copy of the release checks in src/wui/ml_manifest.py.
def hosted_manifest(content):
    """Validate metadata and the approved ML file list before opening any listed path."""
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError("Duplicate ML manifest key")
        return obj

    manifest = json.loads(content, object_pairs_hook=unique)
    expected = {
        "schema_version": 1,
        "version": "1.0.0",
        "hash_algorithm": "SHA-256",
        "presentation_target": "hosted",
        "notebook_input_sha256": "b49c482c0f5525a2b231a4e6997af8e5900cef4e28102f237e9abd10d36c6e68",
    }
    if not isinstance(manifest, dict):
        raise ValueError("Expected a hosted ML manifest object")
    for key, value in expected.items():
        actual = manifest.get(key)
        if type(actual) is not type(value) or actual != value:
            raise ValueError(f"Unexpected ML manifest field: {key}")
    build = manifest.get("presentation_build")
    if not isinstance(build, dict) or build.get("source_release") != "ml-v1.0.0":
        raise ValueError("Unexpected ML manifest field: presentation_build.source_release")

    # Only the six presentation files can differ from the archived ml-v1.0.0 package.
    # Pin the other 44 sorted (path, bytes, sha256) triples without requiring the archive.
    presentation = {"README.md", "PUBLISHING.md", "RELEASE_VALIDATION.md",
                    "REPRODUCIBILITY.md", "viewer.py", "index.html"}
    rows = manifest.get("files")
    if not isinstance(rows, list) or len(rows) != 50:
        raise ValueError("Expected 50 distinct ML release files")
    files = {}
    for row in rows:
        if (not isinstance(row, dict) or not isinstance(row.get("path"), str)
                or type(row.get("bytes")) is not int or row["bytes"] <= 0
                or not isinstance(row.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", row["sha256"])):
            raise ValueError("Invalid ML inventory record")
        files[row["path"]] = (row["bytes"], row["sha256"])
    if len(files) != 50 or not presentation.issubset(files):
        raise ValueError("Expected 50 distinct ML release files including the hosted presentation")
    shared = sorted((path, *record) for path, record in files.items() if path not in presentation)
    data = json.dumps(shared, separators=(",", ":")).encode()
    if hashlib.sha256(data).hexdigest() != "2a23382fc2209e0b6d92146ed5e48c6d07432d1551d42373260a96c939c1ac08":
        raise ValueError("Shared ML evidence must match the original release")
    return manifest


def verify(root=ROOT, active_notebook=False):
    """Check saved bytes, allowing only notebook outputs to vary during execution."""
    root = Path(root).resolve()
    if (root / MANIFEST).is_symlink():
        raise ValueError("Expected a local manifest")
    manifest = hosted_manifest((root / MANIFEST).read_bytes())
    rows = manifest["files"]
    names = {row["path"] for row in rows}
    actual = set()
    for path in root.rglob("*"):
        if path.is_symlink() or (hasattr(path, "is_junction") and path.is_junction()):
            raise ValueError(f"Unexpected link in the ML package: {path.name}")
        relative = path.relative_to(root)
        if path.is_file() and not {"__pycache__", ".ipynb_checkpoints"}.intersection(relative.parts):
            actual.add(relative.as_posix())
    if names | {MANIFEST} != actual or MANIFEST in names:
        raise ValueError("ML files differ from the hosted inventory")
    for row in rows:
        path = root / row["path"]
        if active_notebook and row["path"] == NOTEBOOK:
            notebook = json.loads(path.read_bytes())
            inputs = [(c["cell_type"], "".join(c["source"])) for c in notebook["cells"]]
            source = json.dumps(inputs, ensure_ascii=False).encode("utf-8")
            if hashlib.sha256(source).hexdigest() != manifest["notebook_input_sha256"]:
                raise ValueError("Snapshot notebook source differs")
            continue
        data = path.read_bytes()
        if len(data) != row["bytes"] or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise ValueError(f"Release file differs: {row['path']}")
    return {
        "verified_files": len(rows), "version": manifest["version"],
        "notebook_check": "source only during execution" if active_notebook else "full file",
        "new_model_fits": 0, "new_predictions": 0,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--verify", action="store_true", help="Check every file (default)")
    parser.add_argument("--build", action="store_true", help="Disabled in the hosted copy")
    if parser.parse_args().build:
        parser.error("In-place builds are disabled. From the repository root, run "
                     "python scripts/build_ml_presentation.py --target hosted --stage ../ml-hosted-review "
                     "or select --target offline with a new directory.")
    try:
        print(json.dumps(verify(), indent=2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"Hosted ML verification failed: {error}\n")
