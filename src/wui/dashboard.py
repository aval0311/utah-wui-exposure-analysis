"""Validate a reviewed v3 dashboard using only the Python standard library."""

from collections import Counter
import csv
import hashlib
from html.parser import HTMLParser
import io
import json
import math
import re
import struct


COUNTIES = {"salt-lake": ("Salt Lake", "49035"), "utah": ("Utah", "49049"),
            "washington": ("Washington", "49053")}
# File key, marker label, analytical table label, marker color.
FACILITIES = {
    "fire": ("Fire Stations", "Fire Stations", "orange"),
    "hospitals": ("Hospitals/Medical Facilities", "Hospitals and Medical Facilities", "red"),
    "police": ("Police/Sheriff Stations", "Police and Sheriff Stations", "blue"),
    "schools": ("Public Schools", "Public Schools", "green"),
    "shelters": ("Emergency Shelters", "Emergency Shelters", "purple"),
}
PROXIMITY = ("Inside High-Risk WUI", "Within 1 Mile of WUI",
             "More Than 1 Mile and Within 5 Miles", "More Than 5 Miles from WUI")
LAYERS = (*COUNTIES, "wui", "exposure", *FACILITIES)
TABLES = ("county_exposure.csv", "facility_proximity.csv")
INVENTORY = "evidence/dashboard_inventory.json"


class _Text(HTMLParser):
    def __init__(self, html):
        super().__init__()
        self.parts = []
        self.feed(html)
        self.close()

    def handle_data(self, data):
        if data.strip():
            self.parts.append(data.strip())


def popup_fields(html):
    """The exported popup contains a heading followed by labeled table cells."""
    parts = _Text(html).parts
    labels = parts[1::2]
    if (not labels or len(parts) % 2 != 1 or len(set(labels)) != len(labels)
            or not all(label.endswith(":") for label in labels)):
        raise ValueError("Missing or duplicate facility popup fields")
    return {"Name": parts[0], **{key[:-1]: value for key, value in zip(labels, parts[2::2], strict=True)}}


def check_controls(home, app, hazard):
    """Check the current split loader contract. Exercise actual JS in the browser test."""
    def registrations(name):
        match = re.search(rf"var\s+{name}\s*=\s*{{(.*?)\n\s*}};", app, re.S)
        if not match:
            raise ValueError(f"Missing dashboard registry {name}")
        return re.findall(r"""^\s*['"]([^'"]+)['"]\s*:""", match[1], re.M)

    controls = (*LAYERS, "hazard", "topographic", "imagery")
    if (sorted(registrations("deferredLayers")) != sorted(LAYERS)
            or sorted(registrations("layers")) != sorted(controls)
            or not re.search(r"""fetch\(\s*['"]assets/data/['"]\s*\+\s*id\s*\+\s*['"]\.json['"]\s*[,)]""", app)):
        raise ValueError("Unexpected dashboard layer registry or fetch URL")
    for key in controls:
        item = home.inputs.get("wui-input-" + key, {})
        kind = "radio" if key in ("topographic", "imagery") else "checkbox"
        if (item.get("data-layer-id") != key or item.get("type") != kind
                or ("checked" in item) != (key in (*COUNTIES, "exposure"))
                or "wui-row-" + key not in home.ids):
            raise ValueError(f"Missing or mismatched dashboard control {key}")
    slider = home.inputs.get("wui-opacity-hazard", {})
    expected = {"data-opacity-id": "hazard", "min": "0", "max": "100", "type": "range",
                "value": f"{100 * hazard['opacity']:g}"}
    overlay = re.search(r'L\.imageOverlay\(\s*"assets/hazard\.png",\s*(\[.*?\]\]),\s*\{\s*"opacity":\s*([0-9.]+),', app, re.S)
    if (any(slider.get(k) != v for k, v in expected.items()) or not overlay
            or json.loads(overlay[1]) != hazard["bounds"]
            or float(overlay[2]) != hazard["opacity"]
            or not 0 < hazard["opacity"] <= 1):
        raise ValueError("Check hazard overlay path, bounds and opacity control")


def numeric(value):
    return type(value) in (int, float) and math.isfinite(value)


def check_xy(pair):
    # Geographic exports are longitude first. Leaflet marker positions reverse that order.
    if (not isinstance(pair, list) or len(pair) != 2 or not all(map(numeric, pair))
            or not (-114.23 <= pair[0] <= -110.85 and 36.97 <= pair[1] <= 40.93)):
        raise ValueError("Expected finite coordinates within the Utah study extent")


def check_geometry(geometry):
    kind = geometry["type"]
    coordinates = geometry["coordinates"]
    if kind not in ("Polygon", "MultiPolygon") or not isinstance(coordinates, list) or not coordinates:
        raise ValueError("Expected a nonempty polygon or multipolygon")
    for polygon in ([coordinates] if kind == "Polygon" else coordinates):
        if not isinstance(polygon, list) or not polygon:
            raise ValueError("Missing polygon rings")
        for ring in polygon:
            if not isinstance(ring, list) or len(ring) < 4 or ring[0] != ring[-1]:
                raise ValueError("Short or open polygon ring")
            for pair in ring:
                check_xy(pair)
            if len(set(map(tuple, ring))) < 3:
                raise ValueError("Degenerate polygon ring")


def check_block(p):
    geoid = p["GEOID20"]
    if not (re.fullmatch(r"[0-9]{12}", geoid) and any(
            geoid.startswith(prefix) and p["COUNTY_NAME"] == name + " County"
            for name, prefix in COUNTIES.values())):
        raise ValueError(f"Invalid block group or county {geoid}")
    area, covered = p["BLOCK_GROUP_AREA_KM2"], p["EXPOSED_AREA_KM2"]
    share, pct = p["EXPOSURE_PROPORTION"], p["PERCENT_WUI"]
    intersections = p["INTERSECTING_WUI_POLYGONS"]
    if (not all(map(numeric, (area, covered, share, pct))) or area <= 0 or not 0 <= covered <= area
            or not 0 <= share <= 1 or not math.isclose(pct, share * 100)
            or type(intersections) is not int or intersections < 0):
        raise ValueError(f"Invalid exposure values for {geoid}")

    # Areas display two decimals, shares four. Small intersections can display 0.00 km².
    exposed = share > 0
    status = "WUI Exposure Present" if exposed else "No WUI Exposure"
    label = "No WUI Exposure"
    if exposed:
        for low, high in ((0, 10), (10, 25), (25, 50), (50, 75), (75, 100)):
            if low < pct <= high:
                label = f"Greater Than {low}% to {high}%"
                break
    if (p["IS_EXPOSED"] is not exposed or (intersections > 0) != exposed
            or p["EXPOSURE_STATUS"] != status or p["WUI_EXPOSURE_CLASS"] != label
            or abs(covered - area * share) > 0.005 * (1 + share) + 0.00005 * area
            or (not exposed and covered)):
        raise ValueError(f"Inconsistent exposure area, status or class for {geoid}")
    for total, estimate in (("ACS_POPULATION", "EST_ACS_POP_EXPOSED"),
                            ("ACS_HOUSING_UNITS", "EST_ACS_HOUSING_EXPOSED")):
        if (type(p[total]) is not int or type(p[estimate]) is not int
                or not 0 <= p[estimate] <= p[total]
                or abs(p[estimate] - p[total] * share) > 0.5 + 0.00005 * p[total]
                or any(not numeric(p[k]) or p[k] < 0 for k in (total + "_MOE", estimate + "_MOE"))):
            raise ValueError(f"Invalid {estimate} or margin of error for {geoid}")


def check_polygons(key, data, count):
    rows = data["features"]
    if data["type"] != "FeatureCollection" or not isinstance(rows, list) or not rows or len(rows) != count:
        raise ValueError(f"Unexpected polygon layer or count in {key}")
    ids, properties = set(), {}
    for row in rows:
        fid, p = row["id"], row["properties"]
        if row["type"] != "Feature" or not re.fullmatch("[0-9]+", fid) or fid in ids:
            raise ValueError(f"Invalid or duplicate feature ID {fid} in {key}")
        ids.add(fid)
        check_geometry(row["geometry"])
        if key in COUNTIES:
            name = COUNTIES[key][0]
            if p["COUNTY_NAME"] != name.upper() or p["COUNTY_DISPLAY_NAME"] != name + " County":
                raise ValueError(f"Incorrect county for {key}")
            identity = name
        elif key == "wui":
            identity = p["WUI_POLYGON_ID"]
            sqm, sqkm = p["WUI_AREA_M2"], p["WUI_AREA_KM2"]
            if (not re.fullmatch("WUI-[0-9]{5}", identity) or not numeric(sqm) or sqm <= 0
                    or not numeric(sqkm) or sqkm != round(sqm / 1e6, 2)
                    or p["COUNTY_NAME"] not in ("Salt Lake", "Utah", "Washington", "Salt Lake, Utah")):
                raise ValueError(f"Invalid WUI polygon attributes for {identity}")
        else:
            check_block(p)
            identity = p["GEOID20"]
        if identity in properties:
            raise ValueError(f"Duplicate {key} identifier {identity}")
        properties[identity] = p
    return properties


def check_marker(key, row, blocks):
    check_xy(row["position"][::-1])
    label, _, color = FACILITIES[key]
    options = {"color": color, "fillColor": color, "radius": 4,
               "opacity": 1, "fillOpacity": 0.8}
    if row["options"]["fill"] is not True or any(row["options"][k] != v for k, v in options.items()):
        raise ValueError(f"Invalid {key} marker styling")
    fields = popup_fields(row["popup"])
    proximity = fields["WUI Proximity"]
    band = PROXIMITY.index(proximity)
    distance = re.fullmatch(r"([0-9]+\.[0-9]{2}) miles", fields["Distance to WUI"])
    # The displayed distance is rounded. Either adjacent class can display 1.00 or 5.00.
    low, high = ((0, 0), (0, 1), (1, 5), (5, 500))[band]
    if not distance or not low <= float(distance[1]) <= high:
        raise ValueError(f"Invalid {key} proximity distance")
    p = blocks[fields["Block Group"]]
    expected = {
        "County": p["COUNTY_NAME"].removesuffix(" County").upper(), "Facility Type": label,
        "WUI Status": "Outside High-Risk WUI" if band else "Inside High-Risk WUI",
        "WUI Proximity Screen": ("Flagged by one-mile proximity rule" if band < 2
                                 else "Outside the one-mile proximity rule"),
        "Block Group WUI": f"{p['PERCENT_WUI']:.2f}%",
        "Estimated Exposed Population in Block Group": f"{p['EST_ACS_POP_EXPOSED']:,}",
        "Estimated Exposed Housing in Block Group": f"{p['EST_ACS_HOUSING_EXPOSED']:,}",
    }
    for name, value in expected.items():
        if fields[name] != value:
            raise ValueError(f"Inconsistent {key} popup field {name}")
    if " ".join(_Text(row["tooltip"]).parts) != fields["Name"] + " | " + label:
        raise ValueError(f"Inconsistent {key} tooltip")
    return proximity


def check_counties(blocks, rows):
    if sorted(row["COUNTY_NAME"] for row in rows) != sorted(n + " County" for n, _ in COUNTIES.values()):
        raise ValueError("County table does not cover the study area")
    for row in rows:
        name = row["COUNTY_NAME"]
        parts = [p for p in blocks.values() if p["COUNTY_NAME"] == name]
        for column, field in (("TOTAL_ACS_POPULATION", "ACS_POPULATION"),
                              ("TOTAL_ACS_HOUSING_UNITS", "ACS_HOUSING_UNITS"),
                              ("EXPOSED_BLOCK_GROUPS", "IS_EXPOSED"),
                              ("EST_ACS_POP_EXPOSED", "EST_ACS_POP_EXPOSED"),
                              ("EST_ACS_HOUSING_EXPOSED", "EST_ACS_HOUSING_EXPOSED"),
                              ("WUI_INTERSECTION_COUNT", "INTERSECTING_WUI_POLYGONS")):
            if sum(p[field] for p in parts) != float(row[column]):
                raise ValueError(f"Dashboard differs from {name} {column}")
        # The table rounds after summing. The map rounds each exposed block group first.
        tolerance = (1 + int(row["EXPOSED_BLOCK_GROUPS"])) * 0.005
        area = math.fsum(p["EXPOSED_AREA_KM2"] for p in parts)
        if not math.isclose(area, float(row["EXPOSED_AREA_KM2"]), abs_tol=tolerance):
            raise ValueError(f"Dashboard differs from {name} exposed area")


def check_dashboard(site, home, inventory, tables):
    """Pin exact web bytes and independently reconcile their contents with reviewed tables."""
    if (inventory["version"] != 1 or not re.fullmatch(r"[0-9]{8}T[0-9]{6}Z_[0-9a-f]{8}", inventory["run_id"])
            or set(inventory["layers"]) != set(LAYERS)
            or set(inventory["assets"]) != {"index.html", "assets/app.js", "assets/performance.css"}
            or set(inventory["tables"]) != set(TABLES)):
        raise ValueError("Unexpected dashboard inventory")

    def verify(path, record, kind):
        content = site[path]
        if len(content) != record["bytes"] or hashlib.sha256(content).hexdigest() != record["sha256"]:
            raise ValueError(f"Unreviewed {kind} {path}: size or SHA-256 mismatch")

    hazard = inventory["hazard"]
    app = site["assets/app.js"].decode("utf-8")
    check_controls(home, app, hazard)
    for path, record in inventory["assets"].items():
        verify(path, record, "dashboard file")
    verify("assets/hazard.png", hazard, "hazard image")
    header = site["assets/hazard.png"][16:24]
    if len(header) != 8 or struct.unpack(">II", header) != (hazard["width"], hazard["height"]):
        raise ValueError("Hazard image dimensions differ from inventory")

    records = {}
    for path, expected in inventory["tables"].items():
        content = tables[path].replace(b"\r\n", b"\n")
        if hashlib.sha256(content).hexdigest() != expected:
            raise ValueError(f"Unreviewed dashboard table {path}")
        records[path] = list(csv.DictReader(io.StringIO(content.decode("utf-8-sig"))))

    def layer(key):
        path = f"assets/data/{key}.json"
        record = inventory["layers"][key]
        verify(path, record, "facility layer" if key in FACILITIES else "polygon layer")
        return json.loads(site[path]), record["count"]

    for key in (*COUNTIES, "wui"):
        check_polygons(key, *layer(key))
    blocks = check_polygons("exposure", *layer("exposure"))
    check_counties(blocks, records["county_exposure.csv"])
    if {p["WUI_EXPOSURE_CLASS"] for p in blocks.values()} != set(inventory["colors"]):
        raise ValueError("Unreviewed exposure classes")
    facilities = records["facility_proximity.csv"]
    if sorted(row["FACILITY_TYPE"] for row in facilities) != sorted(f[1] for f in FACILITIES.values()):
        raise ValueError("Unexpected facility types in proximity table")
    for key, (_, label, _) in FACILITIES.items():
        rows, count = layer(key)
        if not isinstance(rows, list) or not rows or len(rows) != count:
            raise ValueError(f"Unexpected facility count for {key}")
        # Different facilities may share a position. Examine co-location in the geography check.
        if len({row["popup"] for row in rows}) != count:
            raise ValueError(f"Repeated {key} popup")
        totals = Counter(check_marker(key, row, blocks) for row in rows)
        reference = next(row for row in facilities if row["FACILITY_TYPE"] == label)
        if any(totals[band] != int(reference[band]) for band in PROXIMITY):
            raise ValueError(f"Dashboard differs from proximity table for {key}")
