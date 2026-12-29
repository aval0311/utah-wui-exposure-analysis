"""Explicit, offline reprojection for the Utah WUI vector layers.

This opt-in helper is independent of the archived v3 notebook and its startup
check. Keep any topology repair in the layer-specific analysis.
"""

from copy import deepcopy
from threading import Lock

from . import coordinates
from .coordinates import CoordinateError


# In the pinned pyproj, discovery of unavailable grids can set a shared
# PROJ error while another thread is transforming coordinates with errcheck.
# Keep selection and use together within each process.
_PROJECTION_LOCK = Lock()

# always_xy=True adds one axis-order conversion on the geographic side.
_AXIS = ("EPSG", 15498)


def _operation_ids(transformer):
    steps = []
    for operation in transformer.operations:
        identifier = operation.to_json_dict().get("id") or {}
        steps.append((identifier.get("authority"), identifier.get("code")))
    return tuple(steps)


def _select_transformer(source, target):
    from pyproj import CRS
    from pyproj.transformer import TransformerGroup

    geographic = CRS.from_epsg(4326)
    projected = CRS.from_epsg(26912)
    if source == geographic and target == projected:
        expected = (_AXIS, *coordinates.FORWARD)
    elif source == projected and target == geographic:
        expected = (*coordinates.REVERSE, _AXIS)
    else:
        raise CoordinateError("Expected EPSG:4326 to EPSG:26912 or the reverse.")

    # Group transformers are not thread-safe. Select per call, never by rank.
    group = TransformerGroup(source, target, always_xy=True, allow_ballpark=False)
    matches = [t for t in group.transformers if _operation_ids(t) == expected]
    if len(matches) != 1:
        raise CoordinateError(
            f"Expected one NAD83 to WGS 84 (1) and UTM 12N operation chain, found {len(matches)}."
        )
    chosen = matches[0]
    if chosen.is_network_enabled or chosen.area_of_use is None:
        raise CoordinateError("Expected an offline operation with a known area of use.")
    return chosen


def _transform_geometry(geometry, target, transformer):
    import numpy as np
    import shapely

    values = geometry.array
    if np.any(shapely.is_missing(values) | shapely.is_empty(values)):
        raise CoordinateError("Missing or empty geometries cannot be projected.")
    if np.any(shapely.get_coordinate_dimension(values) != 2):
        raise CoordinateError("Expected 2D geometries. Z and M ordinates cannot be discarded.")

    def validate(x, y, geographic):
        if not (np.isfinite(x).all() and np.isfinite(y).all()):
            raise CoordinateError("Coordinates must be finite.")
        if geographic:
            # Use the datum operation's bounds. The study area extends slightly
            # west of the nominal UTM zone boundary in Washington County.
            west, south, east, north = transformer.area_of_use.bounds
            if np.any((x < west) | (x > east) | (y < south) | (y > north)):
                raise CoordinateError("Longitude or latitude outside the operation's area of use.")

    def project(x, y):
        validate(x, y, geometry.crs.is_geographic)
        xx, yy = transformer.transform(x, y, errcheck=True)
        validate(xx, yy, target.is_geographic)
        return xx, yy

    return shapely.transform(values, project, interleaved=False)


def transform_vector(layer, target_crs):
    """Return a copy of a GeoSeries or GeoDataFrame with its active geometry projected.

    Accept only EPSG:4326 and EPSG:26912 in opposite directions. An empty
    layer is allowed. Each present row must contain a nonempty 2D geometry.
    This disables PROJ networking in the calling process. It does not run
    the v3 preflight or modify the notebook's choice of transformation.
    Calls to this helper run one at a time within each process.
    """
    with _PROJECTION_LOCK:
        return _project_layer(layer, target_crs)


def _project_layer(layer, target_crs):
    coordinates._configure_process()
    import pyproj

    pyproj.network.set_network_enabled(False)
    if pyproj.network.is_network_enabled():
        raise CoordinateError("PROJ network access is still enabled.")

    import geopandas as gpd

    if not isinstance(layer, (gpd.GeoDataFrame, gpd.GeoSeries)):
        raise TypeError("Expected a GeoDataFrame or GeoSeries.")
    if isinstance(layer, gpd.GeoDataFrame) and layer.active_geometry_name is None:
        raise CoordinateError("An active geometry column is required.")
    geometry = layer.geometry
    if geometry.crs is None:
        raise CoordinateError("Source geometry has no CRS.")
    try:
        target = pyproj.CRS.from_user_input(target_crs)
        transformer = _select_transformer(geometry.crs, target)
        result = _transform_geometry(geometry, target, transformer)
    except pyproj.exceptions.ProjError as exc:
        raise CoordinateError(f"Vector projection failed. {exc}") from exc

    projected = gpd.GeoSeries(result, crs=target, index=geometry.index, name=geometry.name)
    if isinstance(layer, gpd.GeoSeries):
        projected.attrs = deepcopy(layer.attrs)
        return projected
    return layer.set_geometry(projected)
