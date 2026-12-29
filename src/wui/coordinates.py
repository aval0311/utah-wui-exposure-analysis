"""Read-only checks for the v3 vector workflow. No analytical data required."""

import math
import os
from pathlib import Path
import sys


# Longitude, latitude and the easting/northing printed in the executed notebook.
# The geographic coordinates come from the later source copies checked against
# the published features. See evidence/README.md for provenance and limitations.
HISTORICAL = (
    ("490351113061", -111.833832625223, 40.6154680632962, 429467.044, 4496405.916),
    ("490351113062", -111.821598621184, 40.6077650631954, 430493.934, 4495541.121),
    ("490351114001", -111.882599649410, 40.7184230722518, 425456.581, 4507874.671),
    ("490351114002", -111.882634648672, 40.7128310717966, 425447.387, 4507253.955),
    ("490351114003", -111.882686646754, 40.7049700712947, 425434.226, 4506381.382),
    ("FAC-00001", -111.931451007436, 40.5614502839090, 421146.082, 4490492.552),
    ("FAC-00002", -111.626972081432, 40.1597879004907, 446606.623, 4445680.766),
    ("FAC-00003", -111.900393684272, 40.4163949084019, 423611.032, 4474363.810),
    ("FAC-00004", -111.715724124130, 40.3139257034162, 439186.433, 4462846.598),
    ("FAC-00005", -111.685295293780, 40.3098346414430, 441768.413, 4462372.048),
)
# Separate derived check for the third county, using its first boundary vertex.
WASHINGTON = ("Washington", -113.474587780483, 37.6071682069145, 281566.493, 4165110.538)
CONTROLS = (*HISTORICAL, WASHINGTON)
# EPSG 1188 is NAD83 to WGS 84 (1). EPSG 16012 is the UTM zone 12N conversion.
FORWARD = (("INVERSE(EPSG)", 1188), ("EPSG", 16012))
REVERSE = (("INVERSE(EPSG)", 16012), ("EPSG", 1188))
_DLL_HANDLE = None


class CoordinateError(ValueError):
    """The current process cannot reproduce the v3 controls."""


def _configure_process():
    """Set the kernel and its future workers up before importing GIS packages."""
    global _DLL_HANDLE
    os.environ["PROJ_NETWORK"] = "OFF"
    library = Path(sys.prefix) / "Library"
    native = library / "bin"
    if os.name == "nt" and native.is_dir() and _DLL_HANDLE is None:
        _DLL_HANDLE = os.add_dll_directory(str(native))
        if str(native) not in os.get_exec_path():
            os.environ["PATH"] = str(native) + os.pathsep + os.environ.get("PATH", "")
    for key, folder in (("PROJ_DATA", "proj"), ("PROJ_LIB", "proj"), ("GDAL_DATA", "gdal")):
        path = library / "share" / folder
        if path.is_dir():
            os.environ[key] = str(path)


def _check_xy(label, actual, expected, tolerance):
    # The archived coordinates were rounded independently to the nearest mm.
    for value, target in zip(actual, expected, strict=True):
        if not math.isfinite(value) or abs(value - target) > tolerance:
            raise CoordinateError(f"{label} returned {actual}, expected {expected} within {tolerance} per axis.")


def _check_operation(transformer, expected, label):
    used = transformer.get_last_used_operation()
    steps = []
    for step in used.operations:
        code = step.to_json_dict().get("id", {})
        pair = (code.get("authority"), code.get("code"))
        if pair != ("EPSG", 15498):  # Longitude/latitude axis normalization
            steps.append(pair)
    if tuple(steps) != expected:
        raise CoordinateError(f"{label} selected {used.description}. Expected NAD83 to WGS 84 (1) and UTM 12N.")


def _probe():
    # Publication checks must still work with the Python standard library.
    import pyproj

    pyproj.network.set_network_enabled(False)
    if pyproj.network.is_network_enabled():
        raise CoordinateError("PROJ network access is still enabled.")

    import geopandas as gpd
    import rasterio
    from geopandas.array import TransformerFromCRS

    geo = pyproj.CRS.from_epsg(4326)
    utm = pyproj.CRS.from_epsg(26912)
    # GeoPandas 1.1.4 caches these transformers. A fresh pyproj instance alone
    # cannot establish that a previously used kernel will make the same choice.
    forward = TransformerFromCRS(geo, utm, always_xy=True)
    reverse = TransformerFromCRS(utm, geo, always_xy=True)
    if forward.is_network_enabled or reverse.is_network_enabled:
        raise CoordinateError("A cached GeoPandas transformer still permits network access.")

    # Check each location separately since PROJ can switch operations by region.
    for name, lon, lat, east, north in CONTROLS:
        xy = forward.transform(lon, lat, errcheck=True)
        _check_operation(forward, FORWARD, name)
        _check_xy(name, xy, (east, north), 0.0005)
        back = reverse.transform(*xy, errcheck=True)
        _check_operation(reverse, REVERSE, name)
        _check_xy(name, back, (lon, lat), 1e-9)

    points = gpd.GeoSeries.from_xy([p[1] for p in CONTROLS], [p[2] for p in CONTROLS], crs=geo)
    projected = points.to_crs(utm)
    for (name, _, _, east, north), point in zip(CONTROLS, projected, strict=True):
        _check_xy(name, (point.x, point.y), (east, north), 0.0005)
    for (name, lon, lat, _, _), point in zip(CONTROLS, projected.to_crs(geo), strict=True):
        _check_xy(name, (point.x, point.y), (lon, lat), 1e-9)

    return {
        "scope": "v3 vector startup controls",
        "source_crs": "EPSG:4326",
        "target_crs": "EPSG:26912",
        "forward": forward.get_last_used_operation().description,
        "reverse": reverse.get_last_used_operation().description,
        "proj_network": False,
        "historical_controls_passed": len(HISTORICAL),
        "washington_check_passed": True,
        "versions": {"pyproj": pyproj.__version__, "PROJ": pyproj.proj_version_str,
                     "GeoPandas": gpd.__version__, "GDAL": rasterio.__gdal_version__},
    }


def check_coordinates():
    """Check the effective v3 operations without changing the analytical recipe."""
    try:
        _configure_process()
        return _probe()
    except (ImportError, OSError, RuntimeError, ValueError, AttributeError, TypeError) as error:
        raise CoordinateError(
            f"Coordinate preflight failed. {error} Use the pinned environment, check local PROJ "
            "data and restart the kernel. See data/README.md#coordinate-checks."
        ) from error
