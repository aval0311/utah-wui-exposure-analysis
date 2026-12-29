"""ML v1 checks for the publication exporter and presentation builder.

The independently runnable hosted viewer carries the same function.
The publication tests check both copies against the archived release.
"""

import hashlib
import json
import re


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
