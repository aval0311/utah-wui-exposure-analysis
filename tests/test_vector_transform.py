"""Regression checks for the standalone WUI vector transformation helper."""

from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from wui import coordinates, snapshot, vector_transform
from wui.coordinates import CoordinateError
from wui.vector_transform import transform_vector


@unittest.skipUnless(sys.version_info[:3] == snapshot.RECIPE_PYTHON, "Use the pinned analytical environment")
class VectorTransformTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        coordinates._configure_process()
        import geopandas
        import shapely

        cls.gpd = geopandas
        cls.geo = shapely

    def points(self):
        _, lon, lat, _, _ = zip(*coordinates.CONTROLS)
        return self.gpd.GeoSeries.from_xy(lon, lat, crs=4326)

    def test_controls_without_automatic_reprojection(self):
        original = self.points().rename("location")
        original.attrs["source"] = {"label": "controls"}
        with patch.object(self.gpd.GeoSeries, "to_crs", side_effect=AssertionError), \
                patch.object(self.gpd.GeoDataFrame, "to_crs", side_effect=AssertionError):
            projected = transform_vector(original, "EPSG:26912")
            back = transform_vector(projected, original.crs)
        self.assertEqual(projected.name, original.name)
        self.assertEqual(back.attrs, original.attrs)
        self.assertIsNot(projected.attrs["source"], original.attrs["source"])
        self.assertEqual(projected.crs.to_epsg(), 26912)
        self.assertEqual(back.crs, original.crs)
        for control, xy, ll in zip(coordinates.CONTROLS, projected, back, strict=True):
            label, lon, lat, east, north = control
            with self.subTest(control=label):
                self.assertAlmostEqual(xy.x, east, delta=0.0005)
                self.assertAlmostEqual(xy.y, north, delta=0.0005)
                self.assertAlmostEqual(ll.x, lon, delta=1e-9)
                self.assertAlmostEqual(ll.y, lat, delta=1e-9)

    def test_county_shapes_attributes_and_active_column(self):
        import pandas as pd

        shell = self.geo.box(-114.053, 37, -113, 37.6)
        hole = self.geo.box(-113.9, 37.2, -113.7, 37.4)
        polygon = self.geo.Polygon(shell.exterior, [hole.exterior])
        multi = self.geo.MultiPolygon([polygon, self.geo.box(-112, 40, -111.9, 40.1)])
        frame = self.gpd.GeoDataFrame({
            "id": ["Washington", "multi", "facility"],
            "count": pd.array([7, None, 3], dtype="Int64"),
            "boundary": [polygon, multi, self.geo.Point(-111.8, 40.6)],
        }, geometry="boundary", crs=4326, index=pd.Index([9, 4, 9], name="row"))
        frame["original"] = frame.geometry.copy()
        frame.attrs["source"] = "synthetic"
        before = frame.copy()
        projected = transform_vector(frame, 26912)
        self.assertTrue(frame.equals(before))
        self.assertEqual(frame.crs.to_epsg(), 4326)
        self.assertEqual(projected.active_geometry_name, "boundary")
        self.assertEqual(projected.attrs, before.attrs)
        self.assertEqual(projected.crs.to_epsg(), 26912)
        self.assertEqual(projected["original"].crs.to_epsg(), 4326)
        self.assertTrue(projected.columns.equals(frame.columns))
        pd.testing.assert_frame_equal(projected.drop(columns="boundary"), before.drop(columns="boundary"))
        self.assertEqual(len(projected.geometry.iloc[0].interiors), 1)
        self.assertEqual(len(projected.geometry.iloc[1].geoms), 2)
        back = transform_vector(projected, 4326)
        self.assertTrue(self.geo.equals_exact(back.geometry.array, frame.geometry.array, 1e-9).all())

    def test_empty_layer_has_target_crs(self):
        layer = self.gpd.GeoDataFrame(geometry=self.points().iloc[:0])
        projected = transform_vector(layer, 26912)
        self.assertTrue(projected.empty)
        self.assertEqual(projected.crs.to_epsg(), 26912)

    def test_projection_leaves_polygon_repair_to_the_caller(self):
        crossing = self.geo.Polygon([(-112, 40), (-111, 41), (-112, 41), (-111, 40)])
        source = self.gpd.GeoSeries([crossing], crs=4326)
        projected = transform_vector(source, 26912)
        self.assertEqual(projected.iloc[0].geom_type, "Polygon")
        self.assertFalse(projected.iloc[0].is_valid)
        self.assertTrue(self.geo.equals_exact(transform_vector(projected, 4326).iloc[0], crossing, 1e-9))

    def test_invalid_crs_and_unsupported_pairs(self):
        points = self.points()
        with self.assertRaises(TypeError):
            transform_vector(list(points), 26912)
        with self.assertRaises(CoordinateError):
            transform_vector(self.gpd.GeoDataFrame({"id": [1]}), 26912)
        for source, target in [(None, 26912), (4326, 4326), (4326, "bad-crs"),
                               (4326, 32612), (4269, 26912), (26912, 5070)]:
            with self.subTest(source=source, target=target), self.assertRaises(CoordinateError):
                transform_vector(points.set_crs(source, allow_override=True), target)

    def test_bad_coordinates_and_unsupported_dimensions(self):
        for geometry in [None, self.geo.Point(), self.geo.Point(float("nan"), 40),
                         self.geo.Point(-111, float("inf")), self.geo.Point(40, -111),
                         self.geo.Point(-181, 40), self.geo.Point(-111, 40, 1),
                         self.geo.from_wkt("POINT M (-111 40 2)")]:
            layer = self.gpd.GeoSeries([self.geo.Point(-111, 40), geometry], crs=4326)
            with self.subTest(geometry=geometry), self.assertRaises(CoordinateError):
                transform_vector(layer, 26912)
        with self.assertRaises(CoordinateError):
            transform_vector(self.gpd.GeoSeries([self.geo.Point(0, 0)], crs=26912), 4326)

    def test_grid_rank_cannot_override_operation_identity(self):
        points = self.points()
        projected = transform_vector(points, 26912)
        for layer, target, expected in [(points, 26912, projected), (projected, 4326, points)]:
            approved = vector_transform._select_transformer(layer.crs, expected.crs)
            wrong = Mock()
            step = Mock()
            step.to_json_dict.return_value = {"id": {"authority": "INVERSE(EPSG)", "code": 1746}}
            wrong.operations = [approved.operations[0], step, approved.operations[2]]
            with patch("pyproj.transformer.TransformerGroup") as group:
                group.return_value.transformers = [wrong, approved]
                actual = transform_vector(layer, target)
                group.assert_called_once_with(layer.crs, expected.crs, always_xy=True, allow_ballpark=False)
                self.assertTrue(self.geo.equals_exact(actual.array, expected.array, 1e-9).all())
                wrong.transform.assert_not_called()

    def test_missing_unidentified_ambiguous_or_online_operations(self):
        points = self.points()
        target = transform_vector(points, 26912).crs
        approved = vector_transform._select_transformer(points.crs, target)
        unknown = Mock(operations=[Mock()])
        unknown.operations[0].to_json_dict.return_value = {}
        online = Mock(operations=approved.operations, is_network_enabled=True)
        unbounded = Mock(operations=approved.operations, is_network_enabled=False, area_of_use=None)
        for candidates in ([], [unknown], [approved, approved], [online], [unbounded]):
            with patch("pyproj.transformer.TransformerGroup") as group, self.assertRaises(CoordinateError):
                group.return_value.transformers = candidates
                transform_vector(points, target)
        online.transform.assert_not_called()

    def test_concurrent_calls_preserve_controls_in_both_directions(self):
        from concurrent.futures import ThreadPoolExecutor

        original = self.points()
        reference = transform_vector(original, 26912)

        def round_trip(layer):
            projected = transform_vector(layer, 26912)
            return projected, transform_vector(projected, 4326)

        copies = [original.copy() for _ in range(8)]
        with ThreadPoolExecutor(max_workers=4) as pool:
            for xy, ll in pool.map(round_trip, copies):
                self.assertTrue(reference.to_wkb().equals(xy.to_wkb()))
                self.assertTrue(self.geo.equals_exact(ll.array, original.array, 1e-9).all())

    def test_network_must_be_disabled_before_selection(self):
        with patch("pyproj.network.is_network_enabled", return_value=True), \
                patch.object(vector_transform, "_select_transformer") as select, \
                self.assertRaisesRegex(CoordinateError, "network"):
            transform_vector(self.points(), 26912)
        select.assert_not_called()

    def test_invalid_transform_output_is_rejected(self):
        import numpy as np

        transformer = Mock()
        transformer.area_of_use.bounds = (-180, -90, 180, 90)
        transformer.transform.side_effect = lambda x, y, errcheck: (x, np.full_like(y, np.nan))
        with patch.object(vector_transform, "_select_transformer", return_value=transformer), \
                self.assertRaisesRegex(CoordinateError, "finite"):
            transform_vector(self.points(), 26912)
        self.assertTrue(transformer.transform.call_args.kwargs["errcheck"])


if __name__ == "__main__":
    unittest.main()
