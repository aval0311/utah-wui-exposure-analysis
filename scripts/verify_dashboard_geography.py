"""Check topology and joins in the displayed dashboard layers with Shapely 2.

Run after the publication checks. The only data inputs are the reviewed site
and dashboard inventory. The report preserves all co-located records.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
if __name__ == "__main__":
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(ROOT / "src"))

try:
    import shapely as shp
    from shapely import STRtree
    from shapely.geometry import Point, box, shape
except ImportError:
    raise SystemExit("Geography verification requires Shapely 2 in the project environment.") from None

from wui.dashboard import COUNTIES, FACILITIES, INVENTORY, popup_fields
from wui.publication_site import read_file


def polygon(feature, label):
    geometry = shape(feature["geometry"])
    if geometry.geom_type not in {"Polygon", "MultiPolygon"} or geometry.is_empty:
        raise ValueError(f"{label}: expected a nonempty polygon or multipolygon")
    if not geometry.is_valid:
        raise ValueError(f"{label}: {shp.is_valid_reason(geometry)}")
    return geometry


def check_placement(geometry, counties, names, label):
    """Allow edge differences between sources. Return True for a boundary exception."""
    if any(name not in counties for name in names):
        raise ValueError(f"{label}: unknown county {names}")
    parts = [counties[name] for name in names]
    if len(parts) == 1:
        footprint = parts[0]
    else:
        # A shared border alone does not make a WUI polygon a multi-county feature.
        for name, part in zip(names, parts, strict=True):
            if not part.relate_pattern(geometry, "2********"):
                raise ValueError(f"{label}: no interior overlap with {name}")
        footprint = shp.union_all(parts)
    if footprint.covers(geometry):
        return False
    # County outlines and Census geography are drawn at different resolutions.
    # Test an interior point in every part, including disjoint multipolygon pieces.
    for piece in shp.get_parts(geometry):
        if not footprint.covers(piece.representative_point()):
            raise ValueError(f"{label}: polygon part displaced outside {names}")
    return True


def check_facilities(layers, counties, blocks, wui):
    positions, names = Counter(), Counter()
    inside = 0
    for layer, records in layers.items():
        for i, record in enumerate(records):
            label = f"{layer}.json[{i}]"
            lat, lon = record["position"]  # Leaflet order, reversed for GeoJSON geometry.
            point = Point(lon, lat)
            fields = popup_fields(record["popup"])
            county = fields["County"].title()
            geoid = fields["Block Group"]
            if county not in counties or not counties[county].covers(point):
                raise ValueError(f"{label}: point outside stated county {county}")
            if geoid not in blocks or not blocks[geoid].covers(point):
                raise ValueError(f"{label}: point outside referenced block group {geoid}")
            within = bool(wui.query(point, predicate="covered_by").size)
            status = "Inside High-Risk WUI" if within else "Outside High-Risk WUI"
            if fields["WUI Status"] != status:
                raise ValueError(f"{label}: location disagrees with WUI Status")
            inside += within
            positions[lat, lon] += 1
            names[layer, fields["Name"], lat, lon] += 1
    return {
        "facilities": sum(positions.values()),
        "inside_wui": inside,
        "distinct_positions": len(positions),
        "shared_positions": sum(n > 1 for n in positions.values()),
        "source_review": [{"layer": layer, "name": name, "records_at_same_position": n}
                          for (layer, name, _, _), n in names.items() if n > 1],
    }


def verify(site):
    """Read the repository docs or a staged site's web root."""
    site = site.resolve(strict=True)
    if site.name == "docs" and (site.parent / "review.json").is_file():
        review = json.loads(read_file(site.parent, "review.json"))
        if review.get("dashboard_reconciliation", {}).get("required"):
            raise ValueError("Staged analytical results require dashboard reconciliation")
    inventory = json.loads(read_file(ROOT, INVENTORY))

    def load(layer):
        rows = json.loads(read_file(site, f"assets/data/{layer}.json"))
        if layer not in FACILITIES:
            rows = rows["features"]
        if len(rows) != inventory["layers"][layer]["count"]:
            raise ValueError(f"{layer}.json: feature count differs from reviewed inventory")
        return rows

    (south, west), (north, east) = inventory["hazard"]["bounds"]
    if not (-90 <= south < north <= 90 and -180 <= west < east <= 180):
        raise ValueError("Invalid dashboard hazard bounds")
    extent = box(west, south, east, north)
    counties = {}
    for layer, (name, _) in COUNTIES.items():
        feature, = load(layer)
        county = polygon(feature, name)
        if feature["properties"]["COUNTY_DISPLAY_NAME"] != f"{name} County" or not extent.covers(county):
            raise ValueError(f"{layer}.json: incorrect county label or outside the hazard overlay")
        shp.prepare(county)
        counties[name] = county

    wui_edges = block_edges = exposed = intersections = 0
    polygons = []
    for feature in load("wui"):
        props = feature["properties"]
        label = props["WUI_POLYGON_ID"]
        geometry = polygon(feature, label)
        wui_edges += check_placement(geometry, counties, props["COUNTY_NAME"].split(", "), label)
        polygons.append(geometry)
    wui = STRtree(polygons)

    blocks = {}
    for feature in load("exposure"):
        props = feature["properties"]
        geoid = props["GEOID20"]
        if geoid in blocks:
            raise ValueError(f"Duplicate block group {geoid}")
        block = polygon(feature, geoid)
        county = props["COUNTY_NAME"].removesuffix(" County")
        block_edges += check_placement(block, counties, [county], geoid)
        # Positive interior overlap is distinct from a shared edge or rounded area of zero.
        hits = sum(block.relate_pattern(polygons[i], "2********") for i in wui.query(block))
        if hits != props["INTERSECTING_WUI_POLYGONS"] or bool(hits) != props["IS_EXPOSED"]:
            raise ValueError(f"{geoid}: {hits} WUI overlaps disagree with exposure attributes")
        exposed += bool(hits)
        intersections += hits
        blocks[geoid] = block

    facilities = check_facilities({name: load(name) for name in FACILITIES}, counties, blocks, wui)
    return {
        "status": "passed",
        "counties": len(counties),
        "wui_features": len(polygons),
        "block_groups": len(blocks),
        "boundary_differences": {"wui": wui_edges, "block_groups": block_edges},
        "exposed_block_groups": exposed,
        "block_group_wui_intersections": intersections,
        **facilities,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--site", type=Path, default=ROOT / "docs", help="Web root containing assets/data")
    try:
        print(json.dumps(verify(parser.parse_args().site), indent=2))
    except (OSError, ValueError, TypeError, KeyError, AttributeError, IndexError, shp.errors.GEOSException) as error:
        parser.exit(1, f"Dashboard geography check failed: {error}\n")
