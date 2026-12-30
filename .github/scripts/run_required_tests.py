"""Run a required CI suite and reject missing, unexecuted or skipped tests."""

import argparse
from collections import Counter
from pathlib import Path
import sys
import unittest


TESTS = Path(__file__).resolve().parents[2] / "tests"
SUITES = {
    "publication": (
        "test*publication*.py",
        {"test_publication": 42, "test_dashboard_publication": 7, "test_ml_publication": 14},
    ),
    "serial": ("test_serial_equivalence.py", {"test_serial_equivalence": 5}),
}


def modules(suite):
    """Count each module separately so new tests cannot hide a missing suite."""
    for test in suite:
        if isinstance(test, unittest.TestSuite):
            yield from modules(test)
        else:
            yield type(test).__module__


def run_required(name):
    pattern, minimums = SUITES[name]
    loader = unittest.TestLoader()
    suite = loader.discover(str(TESTS), pattern=pattern)
    if loader.errors:
        sys.exit("\n".join(loader.errors))

    counts = Counter(modules(suite))
    for module, minimum in minimums.items():
        print(f"{module} discovered {counts[module]} tests", flush=True)
        if counts[module] < minimum:
            sys.exit(f"{module} needs at least {minimum} tests. Check discovery for {pattern}.")

    # unittest counts skipped cases as run and can report OK despite skips.
    discovered = suite.countTestCases()
    result = unittest.TextTestRunner(verbosity=2).run(suite)
    for test, reason in result.skipped:
        print(f"Skipped required test {test.id()}: {reason}", file=sys.stderr)
    if not result.wasSuccessful() or result.testsRun != discovered or result.skipped:
        sys.exit(
            f"Required {name} tests failed. Discovered {discovered}, "
            f"ran {result.testsRun}, skipped {len(result.skipped)}."
        )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("suite", choices=SUITES)
    run_required(parser.parse_args().suite)
