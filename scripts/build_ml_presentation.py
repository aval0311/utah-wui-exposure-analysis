"""Stage the original ML v1 release or the four-page portfolio for local review."""

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]

from export_publication import destination, stage, verify
from ml_presentation.render import hosted_page, render_page
from wui.publication_site import digest, read_file, reviewed_site

ARCHIVE = "evidence/history/ml-v1.0.0"
MANIFEST = "release_manifest.json"
ORIGINAL_TEXT = {"README.md", "PUBLISHING.md", "RELEASE_VALIDATION.md", "REPRODUCIBILITY.md", "viewer.py"}
ORIGINAL_MANIFEST_SHA256 = "5c4bdfe921aac3fa0ee1a19fdd69a678c6ed9242da522b364f69c99516ce88eb"


def inventory(manifest):
    rows = manifest["files"]
    items = {row["path"]: (row["bytes"], row["sha256"]) for row in rows}
    if len(rows) != 50 or len(items) != len(rows) or MANIFEST in items:
        raise ValueError("Expected 50 distinct ML release files")
    return items


def build(repository, target):
    """Generate index.html from verified sources, independent of either saved HTML file."""
    if target not in ("offline", "hosted"):
        raise ValueError("Choose offline or hosted")
    offline = target == "offline"
    original = read_file(repository, f"{ARCHIVE}/{MANIFEST}")
    if digest(original) != ORIGINAL_MANIFEST_SHA256:
        raise ValueError("The original ml-v1.0.0 manifest differs from the tagged release")
    reference = json.loads(original)
    frozen = inventory(reference)
    manifest = original if offline else read_file(repository, f"docs/ml/{MANIFEST}")
    current = json.loads(manifest)
    if not offline and current.get("presentation_target") != "hosted":
        raise ValueError("Expected the hosted ML manifest")
    for key in ("version", "hash_algorithm", "notebook_input_sha256"):
        if current[key] != reference[key]:
            raise ValueError(f"Unexpected ML manifest field: {key}")
    expected = inventory(current)
    shared = frozen.keys() - ORIGINAL_TEXT - {"index.html"}
    if expected.keys() != frozen.keys() or any(expected[p] != frozen[p] for p in shared):
        raise ValueError("Shared ML evidence must match the original release")

    files = {MANIFEST: manifest}
    for path, record in expected.items():
        if path == "index.html":
            continue
        source = f"{ARCHIVE}/{path}.txt" if offline and path in ORIGINAL_TEXT else f"docs/ml/{path}"
        content = read_file(repository, source)
        if (len(content), digest(content)) != record:
            raise ValueError(f"{target} ML input differs: {path}")
        files[path] = content

    page = render_page(files)
    if not offline:
        template = read_file(repository, "scripts/ml_presentation/hosted_header.html.in")
        page = hosted_page(page, template.decode("utf-8").replace("\r\n", "\n"))
    index = page.encode("utf-8")
    if (len(index), digest(index)) != expected["index.html"]:
        raise ValueError(f"Rebuilt {target} index.html differs from its approved manifest")
    files["index.html"] = index
    if offline:
        return files

    # Return the full site so sibling routes work. Reuse the publication checks
    # and ensure the checked package matches the inputs used for rendering.
    site = reviewed_site(repository, ml_index=index)
    if any(site["docs/ml/" + path] != content for path, content in files.items()):
        raise ValueError("ML package changed during the build")
    return {path.removeprefix("docs/"): data for path, data in site.items()}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, choices=("offline", "hosted"))
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--stage", type=Path, help="Create a new review directory outside the checkout")
    action.add_argument("--verify-stage", type=Path, help="Compare an existing review directory without writing")
    args = parser.parse_args(argv)
    try:
        folder = destination(args.stage or args.verify_stage, ROOT, existing=bool(args.verify_stage))
        files = build(ROOT, args.target)
        prefix = "" if args.target == "offline" else "ml/"
        if args.verify_stage:
            name = prefix + MANIFEST
            if read_file(folder, name) != files[name]:
                raise ValueError(f"Expected the {args.target} manifest")
            verify(folder, files)
        else:
            stage(folder, files)
        index = files[prefix + "index.html"]
        print(json.dumps({
            "target": args.target, "verified_files": len(files), "entry": prefix + "index.html",
            "bytes": len(index), "sha256": digest(index), "status": "verified",
        }, indent=2))
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        parser.exit(1, f"ML presentation check failed: {error}\n")


if __name__ == "__main__":
    main()
