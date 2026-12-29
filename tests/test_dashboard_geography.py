"""Optional spatial regression tests. Run in the project environment with Shapely 2."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "scripts"), str(ROOT / "src")]
try:
    from shapely import STRtree, box
except ImportError:
    raise unittest.SkipTest("Dashboard geography checks require Shapely 2") from None

import verify_dashboard_geography as geography


class DashboardGeographyTests(unittest.TestCase):
    def test_self_intersection_is_rejected(self):
        bowtie = [[0, 0], [1, 1], [0, 1], [1, 0], [0, 0]]
        feature = {"geometry": {"type": "Polygon", "coordinates": [bowtie]}}
        with self.assertRaisesRegex(ValueError, "crossed polygon"):
            geography.polygon(feature, "crossed polygon")

    def test_check_every_part_but_allow_edge_and_cross_county_features(self):
        counties = {"A": box(0, 0, 1, 1), "B": box(1, 0, 2, 1)}
        crossing = box(0.99, 0.1, 1.5, 0.9)
        self.assertFalse(geography.check_placement(crossing, counties, ["A", "B"], "crossing"))
        self.assertTrue(geography.check_placement(crossing, counties, ["B"], "edge"))
        with self.assertRaisesRegex(ValueError, "interior overlap"):
            geography.check_placement(box(1, 0, 2, 1), counties, ["A", "B"], "touch only")
        with self.assertRaisesRegex(ValueError, "displaced"):
            geography.check_placement(crossing.union(box(3, 0, 4, 1)), counties, ["A", "B"], "misplaced")

    def test_facility_joins_and_shared_locations(self):
        counties = {"A": box(-113, 40, -111, 41)}
        blocks = {"001": box(-113, 40, -112, 41)}
        wui = STRtree([box(-112.8, 40.1, -112.2, 40.8)])
        row = {"position": [40.3, -112.5], "popup": "sample"}
        records = {"schools": [row, row.copy()]}
        fields = {"Name": "School", "County": "A", "Block Group": "001", "WUI Status": "Inside High-Risk WUI"}
        with patch.object(geography, "popup_fields", return_value=fields):
            result = geography.check_facilities(records, counties, blocks, wui)
            self.assertEqual(result["facilities"], 2)
            self.assertEqual(result["distinct_positions"], 1)
            self.assertEqual(result["source_review"][0]["records_at_same_position"], 2)
            for lon, reason in ((-113.5, "county"), (-111.5, "block group"), (-112.1, "WUI Status")):
                with self.subTest(lon=lon), self.assertRaisesRegex(ValueError, reason):
                    row["position"] = [40.3, lon]
                    geography.check_facilities(records, counties, blocks, wui)

    def test_staged_results_must_be_reconciled(self):
        with tempfile.TemporaryDirectory() as directory:
            site = Path(directory) / "docs"
            site.mkdir()
            report = {"dashboard_reconciliation": {"required": True}}
            (site.parent / "review.json").write_text(json.dumps(report), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "dashboard reconciliation"):
                geography.verify(site)


if __name__ == "__main__":
    unittest.main()
