"""Verify the v3 release snapshot before starting Jupyter."""

import argparse
from pathlib import Path
import sys

REPOSITORY = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(REPOSITORY / "src"))

from wui import coordinates
from wui.snapshot import verify_snapshot


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("workspace", type=Path, nargs="?", help="Extracted v3 workspace")
    action.add_argument("--coordinates-only", action="store_true",
                        help="Check the vector environment without the snapshot archive")
    args = parser.parse_args(argv)
    try:
        report = coordinates.check_coordinates()
        print(f"PASS: {report['historical_controls_passed']} historical points and the Washington "
              f"boundary check in both directions. PROJ networking off. {report['forward']}")
        if args.coordinates_only:
            return
        manifest, _, _ = verify_snapshot(REPOSITORY, args.workspace.resolve(strict=True))
    except (OSError, ValueError, TypeError, KeyError, SyntaxError) as error:
        parser.exit(1, f"Snapshot verification failed: {error}\n")
    print(f"PASS: {len(manifest['cache_inputs'])} input files and the analytical recipe match the v3 release.")


if __name__ == "__main__":
    main()
