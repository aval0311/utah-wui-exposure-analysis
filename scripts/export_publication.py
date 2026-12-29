"""Check a completed WUI run and optionally stage a review copy outside the project."""

import argparse
import csv
import sys
import tempfile
from pathlib import Path

if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wui.publication import prepare, select_run
from wui.publication_site import read_file


def destination(path, repository, workspace=None, *, existing=False):
    if path.is_symlink() or path.is_junction():
        raise ValueError("A review directory cannot be a link")
    target = path.resolve()
    roots = (repository, workspace) if workspace else (repository,)
    if any(target.is_relative_to(root) or root.is_relative_to(target) for root in roots):
        raise ValueError("Use a review directory outside the repository and data workspace")
    if existing:
        if not target.is_dir():
            raise ValueError("No staged review directory found")
    elif target.exists() or not target.parent.is_dir():
        raise ValueError("Choose a new directory under an existing parent")
    return target


def verify(directory, files):
    """Compare every file against the in-memory plan, including the review record."""
    paths = set()
    for path in directory.rglob("*"):
        if path.is_symlink() or path.is_junction():
            raise ValueError(f"Unexpected link in stage: {path}")
        if not path.is_dir():
            paths.add(path.relative_to(directory).as_posix())
    if paths != files.keys():
        raise ValueError(f"Unexpected or missing staged paths: {sorted(paths ^ files.keys())}")
    for path, expected in files.items():
        if read_file(directory, path) != expected:
            raise ValueError(f"Staged bytes differ for {path}")


def stage(target, files):
    # Keep partial writes private and on the same filesystem as the final rename.
    with tempfile.TemporaryDirectory(dir=target.parent, prefix=".wui-") as temporary:
        draft = Path(temporary) / "draft"
        for path, data in files.items():
            output = draft / path
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(data)
        verify(draft, files)
        if target.exists() or target.is_symlink():
            raise FileExistsError(target)
        draft.rename(target)


def main(argv=None, *, repository=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path, help="Data workspace containing outputs/publication")
    parser.add_argument("--run", type=Path, help="Pin a run directory for release review (default: latest passed run)")
    action = parser.add_mutually_exclusive_group()
    action.add_argument("--dry-run", action="store_true", help="Validate without writing (default)")
    action.add_argument("--stage", type=Path, help="Write a verified copy to a new directory")
    action.add_argument("--verify-stage", type=Path, help="Compare a stage with a fresh dry run")
    args = parser.parse_args(argv)
    repository = (repository or Path(__file__).resolve().parents[1]).resolve()
    try:
        workspace = args.workspace.resolve(strict=True)
        if args.stage or args.verify_stage:
            target = destination(args.stage or args.verify_stage, repository, workspace,
                                 existing=bool(args.verify_stage))
        run = select_run(workspace, args.run, report=print, repository=repository)
        files, review = prepare(repository, workspace, run)
        if args.stage:
            stage(target, files)
            print(f"Staged and verified {len(files)} files in {target}")
        elif args.verify_stage:
            verify(target, files)
            print(f"Verified {len(files)} files in {target}")
        else:
            print("Dry run passed. No files written.")
        print(f"Run {run.name} ({review['data_mode']}, {review['engine']})")
        print("Run classification:", review["classification"])
        print("Proposed changes:", ", ".join(review["changed"]) or "none")
        if not review["sensitivity_included"]:
            print("Sensitivity was omitted. Review any prior sensitivity files separately.")
        if "dashboard_reconciliation" in review:
            print(review["status"])
        if review["changed"]:
            print("Review the README headline, saved notebook outputs and map layers against this run.")
        print("The site is a reference copy. No release was published.")
    except (OSError, ValueError, KeyError, TypeError, AttributeError, csv.Error, OverflowError) as error:
        parser.exit(1, f"Publication check failed: {error}\n")


if __name__ == "__main__":
    main()
