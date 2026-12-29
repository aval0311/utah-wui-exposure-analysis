"""Verify the hosted ML evidence. The repository builder stages both HTML editions."""

import argparse
import hashlib
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NOTEBOOK = "wui_ml_v1_snapshot.ipynb"
MANIFEST = "release_manifest.json"


def verify(root=ROOT, active_notebook=False):
    """Check saved bytes, allowing only notebook outputs to vary during execution."""
    root = Path(root).resolve()
    if (root / MANIFEST).is_symlink():
        raise ValueError("Expected a local manifest")
    manifest = json.loads((root / MANIFEST).read_bytes())
    if manifest.get("presentation_target") != "hosted":
        raise ValueError("Expected the hosted ML manifest")
    rows = manifest["files"]
    names = {row["path"] for row in rows}
    if len(rows) != 50 or len(names) != 50 or not {"index.html", "viewer.py", NOTEBOOK} <= names:
        raise ValueError("Expected 50 distinct ML release files")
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
