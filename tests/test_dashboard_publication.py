"""Exercise the dashboard contract independently of publication staging and browser tools."""

import csv
import hashlib
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from wui import dashboard as d
from wui.publication_site import Page


class DashboardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.inventory = json.loads((ROOT / d.INVENTORY).read_bytes())
        paths = [*cls.inventory["assets"], "assets/hazard.png", *(f"assets/data/{k}.json" for k in d.LAYERS)]
        cls.site = {p: (ROOT / "docs" / p).read_bytes() for p in paths}
        cls.home = Page(cls.site["index.html"])
        cls.app = cls.site["assets/app.js"].decode()
        cls.tables = {p: (ROOT / "outputs/tables" / p).read_bytes() for p in d.TABLES}
        cls.blocks = {f["properties"]["GEOID20"]: f["properties"]
                      for f in json.loads(cls.site["assets/data/exposure.json"])["features"]}

    def check(self):
        d.check_dashboard(self.site, self.home, self.inventory, self.tables)

    def test_control_and_deferred_layer_wiring(self):
        hazard = self.inventory["hazard"]
        for old, new in (("assets/data/", "/assets/data/"), ("'fire': deferredFacility", "'police': deferredFacility"),
                         ("assets/hazard.png", "hazard.png"), ('"opacity": 0.58', '"opacity": 0.85'),
                         ("36.97625858609336", "37.5")):
            with self.subTest(old=old), self.assertRaises(ValueError):
                d.check_controls(self.home, self.app.replace(old, new), hazard)
        with patch.dict(self.home.inputs["wui-input-wui"], {"data-layer-id": "fire"}):
            with self.assertRaisesRegex(ValueError, "control wui"):
                d.check_controls(self.home, self.app, hazard)

    def test_web_bytes_counts_and_dimensions(self):
        for path in ("assets/hazard.png", "assets/data/schools.json", "assets/performance.css"):
            with self.subTest(path=path), patch.dict(self.site, {path: self.site[path][:-1] + b"!"}):
                with self.assertRaisesRegex(ValueError, "SHA-256"):
                    self.check()
        with patch.dict(self.inventory["hazard"], width=12), self.assertRaisesRegex(ValueError, "dimensions"):
            self.check()
        with patch.dict(self.inventory["layers"]["utah"], count=2), self.assertRaisesRegex(ValueError, "count"):
            self.check()

    def test_coordinate_order_and_polygon_nesting(self):
        point = [-111.9, 40.6]
        ring = [point, [-111.8, 40.6], [-111.9, 40.7], point]
        d.check_geometry({"type": "MultiPolygon", "coordinates": [[ring]]})
        for bad in ([], [ring[:-1]], [[point] * 4], [[ring]], [ring, []],
                    [[point, point[::-1], ring[2], point]]):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                d.check_geometry({"type": "Polygon", "coordinates": bad})
        for pair in (None, point[::-1], [0, 0], [True, 40], [-112, "40"], [float("nan"), 40], [-112, 40, 1]):
            with self.subTest(pair=pair), self.assertRaises(ValueError):
                d.check_xy(pair)

    def test_unique_polygon_ids_and_county_labels(self):
        layer = json.loads(self.site["assets/data/wui.json"])
        first, second = layer["features"][:2]
        layer["features"] = [first, second]
        for row, key, value in ((first, "id", second["id"]), (first["properties"], "COUNTY_NAME", "Unknown"),
                                (first["properties"], "WUI_POLYGON_ID", second["properties"]["WUI_POLYGON_ID"]),
                                (first["properties"], "WUI_AREA_M2", -1)):
            with self.subTest(key=key), patch.dict(row, {key: value}), self.assertRaises(ValueError):
                d.check_polygons("wui", layer, 2)

    def test_block_attributes_and_rounding(self):
        small = next(p for p in self.blocks.values() if p["IS_EXPOSED"] and not p["EXPOSED_AREA_KM2"])
        d.check_block(small)
        for key, value in (("GEOID20", "490000000000"), ("PERCENT_WUI", 105), ("IS_EXPOSED", 1),
                           ("WUI_EXPOSURE_CLASS", "No WUI Exposure"), ("EXPOSURE_PROPORTION", float("nan")),
                           ("EST_ACS_POP_EXPOSED", -1), ("INTERSECTING_WUI_POLYGONS", 0),
                           ("EST_ACS_HOUSING_EXPOSED", small["ACS_HOUSING_UNITS"] + 1)):
            with self.subTest(key=key), patch.dict(small, {key: value}), self.assertRaises(ValueError):
                d.check_block(small)

    def test_facility_locations_popups_and_tooltips(self):
        first, second = json.loads(self.site["assets/data/fire.json"])[:2]
        d.check_marker("fire", first, self.blocks)
        for key, value in (("position", first["position"][::-1]), ("tooltip", second["tooltip"]),
                           ("popup", first["popup"].replace("Fire Stations", "Schools")),
                           ("popup", first["popup"].replace(" miles", " km")),
                           ("options", dict(first["options"], fillColor="red"))):
            with self.subTest(key=key), patch.dict(first, {key: value}), self.assertRaises(ValueError):
                d.check_marker("fire", first, self.blocks)

    def test_table_mismatches_even_if_checksums_are_refreshed(self):
        rows = list(csv.DictReader(io.StringIO(self.tables["county_exposure.csv"].decode("utf-8-sig"))))
        for field in ("EST_ACS_POP_EXPOSED", "WUI_INTERSECTION_COUNT", "EXPOSED_AREA_KM2"):
            with self.subTest(field=field), patch.dict(rows[0], {field: "0"}), self.assertRaises(ValueError):
                d.check_counties(self.blocks, rows)
        key = "facility_proximity.csv"
        changed = self.tables[key].replace(b"Shelters,1,37,", b"Shelters,2,36,")
        with patch.dict(self.tables, {key: changed}):
            with self.assertRaisesRegex(ValueError, "Unreviewed dashboard table"):
                self.check()
            digest = hashlib.sha256(changed.replace(b"\r\n", b"\n")).hexdigest()
            with patch.dict(self.inventory["tables"], {key: digest}), self.assertRaisesRegex(ValueError, "proximity"):
                self.check()
