"""Prepare review copies of the v3 analytical outputs without modifying the checkout."""

import csv
import io
import json
import math
import re
from datetime import datetime, timedelta
from pathlib import Path

from . import provenance

from .dashboard import INVENTORY, TABLES
from .publication_site import check_png, digest, read_file, reviewed_site
from .runtime import portable

NOTEBOOK = "notebooks/utah_wui_exposure_analysis.ipynb"
DASHBOARD = "Utah_WUI_Exposure_Composite_Fire_Hazard_Dashboard"
START = "<!-- RELEASE_RESULTS_START -->"
END = "<!-- RELEASE_RESULTS_END -->"
FIGURES = ("county_exposure", "facility_proximity", "hazard_overview", "county_coverage_diagnostics")
COLUMNS = {
    "county_exposure": ("COUNTY_NAME TOTAL_ACS_POPULATION TOTAL_ACS_HOUSING_UNITS EXPOSED_BLOCK_GROUPS "
                        "EST_ACS_POP_EXPOSED EST_ACS_HOUSING_EXPOSED EXPOSED_AREA_KM2 WUI_INTERSECTION_COUNT "
                        "PERCENT_ACS_POP_EXPOSED PERCENT_ACS_HOUSING_EXPOSED"),
    "county_hazard_coverage": "COUNTY CATEGORY PIXELS AREA_KM2 COUNTY_PERCENT",
    "county_hls_observation_support": "COUNTY INDEX SUPPORT PIXELS AREA_KM2 COUNTY_PERCENT",
    "facility_proximity": "FACILITY_TYPE",
    "hazard_coverage": "CATEGORY PIXELS AREA_KM2 STUDY_AREA_PERCENT",
    "historical_occurrence_summary": (
        "COMPONENT_ID OCCURRENCE_RECORDS COUNTY_OCCURRENCE_RECORDS INCIDENT_TYPE START_UTC END_UTC_EXCLUSIVE "
        "PERIMETER_RECORDS PRIMARY_OUTPUT PATH FILE_EXISTS GRID_VALID STRUCTURE_VALID "
        "VALID_PIXELS VALID_OUTSIDE_STUDY_AREA MINIMUM MAXIMUM MEAN VALID"),
    "weight_sensitivity": ("SCENARIO SAMPLE_PIXELS MEAN_ABSOLUTE_SCORE_CHANGE "
                           "CLASS_AGREEMENT_PERCENT TOP_QUINTILE_JACCARD"),
}

# Publication v3 uses a 30 m grid. Codes 1–5 follow the notebook's coverage order.
PIXEL_KM2 = 30 ** 2 / 1_000_000
COVERAGE = (
    "Confirmed nonburnable (excluded by policy)",
    "Missing or unrecognized FBFM40 class",
    "Burnable: insufficient NDVI or NDMI observations",
    "Burnable: missing another required component",
    "Valid modeled burnable land",
)
SUPPORT = ("No valid observations", "1–2 observations", "At least 3 observations")
COMPONENT_FILES = {
    "fuel_hazard": "composite_fuel_hazard_score.tif",
    "fuel_dryness": "vegetation_dryness_hazard_score.tif",
    "slope_hazard": "slope_hazard.tif",
    "aspect_hazard": "aspect_hazard.tif",
    "historical_fire_likelihood": "historical_fire_likelihood.tif",
    "human_ignition_potential": "human_ignition_potential.tif",
}
COMPONENTS = COMPONENT_FILES.keys()
RASTERS = {
    "normalized_hazard": "rasters/composite_fire_hazard_normalized.tif",
    "continuous_index_1_10": "rasters/composite_fire_hazard_index_1_10.tif",
    "hazard_class": "rasters/composite_fire_hazard_class.tif",
    "coverage_reason": "composite_coverage_reason.tif",
}
FACILITIES = {"Emergency Shelters", "Fire Stations", "Hospitals and Medical Facilities",
              "Police and Sheriff Stations", "Public Schools"}
DISTANCES = {"Inside High-Risk WUI", "Within 1 Mile of WUI",
             "More Than 1 Mile and Within 5 Miles", "More Than 5 Miles from WUI"}
RUN_ID = re.compile(r"[0-9]{8}T[0-9]{6}Z_[0-9a-f]{8}")


def _unique_fields(pairs):
    # Never let a second QA field silently override the first during discovery.
    fields = {}
    for key, value in pairs:
        if key in fields:
            raise ValueError(f"Duplicate field {key}")
        fields[key] = value
    return fields


def _run_inventory(files):
    inventory = {}
    if not isinstance(files, list) or not files:
        raise ValueError("Expected a nonempty files inventory")
    for index, record in enumerate(files):
        if not isinstance(record, dict) or not isinstance(record.get("path"), str) or not record["path"]:
            raise ValueError(f"Invalid files[{index}].path")
        if type(record.get("bytes")) is not int or record["bytes"] <= 0:
            raise ValueError(f"Invalid files[{index}].bytes")
        if not isinstance(record.get("sha256"), str) or not re.fullmatch("[0-9a-f]{64}", record["sha256"]):
            raise ValueError(f"Invalid files[{index}].sha256")
        if record["path"] in inventory:
            raise ValueError(f"Duplicate run inventory path: {record['path']}")
        inventory[record["path"]] = record["sha256"]
    return inventory


def _invalid_number(value):
    raise ValueError(f"Invalid JSON number {value}")


def _run_manifest(run, *, allow_failed=False):
    """Only an explicit QA failure permits fallback to an earlier run."""
    try:
        raw = read_file(run, "run_manifest.json")
        info = json.loads(raw, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
        if not isinstance(info, dict):
            raise ValueError("Expected a JSON object")
        passed = info.get("analytical_qa_passed")
        if type(passed) is not bool:
            raise ValueError("analytical_qa_passed must be a boolean analytical QA result")
        if (passed or "run_id" in info) and (info.get("run_id") != run.name or not RUN_ID.fullmatch(run.name)):
            raise ValueError("run_id must match the notebook run directory")
        if not passed:
            # Failed runs can be recorded before completion metadata exists.
            if allow_failed:
                return raw, info
            raise ValueError("analytical_qa_passed is false (failed analytical QA)")
        if info.get("coverage_mask_validation_passed") is not True:
            raise ValueError("coverage_mask_validation_passed must be true")
        if info.get("data_mode") not in ("snapshot", "refresh"):
            raise ValueError("Invalid data mode (data_mode)")
        if info.get("engine") not in ("dask", "rasterio"):
            raise ValueError("Invalid engine")
        if info.get("portfolio_version") != "wui_portfolio_publication_v3":
            raise ValueError("Expected portfolio_version wui_portfolio_publication_v3")
        if info.get("execution_scope") != "full_pipeline":
            raise ValueError("Expected execution_scope full_pipeline")
        elapsed = info.get("elapsed_seconds")
        if type(elapsed) not in (float, int) or not math.isfinite(elapsed) or elapsed <= 0:
            raise ValueError("Invalid elapsed_seconds")
        utc_time(info.get("completed_utc"), "completed_utc")
        if type(info.get("rebuild_derived")) is not bool or (
                info["rebuild_derived"] and info["data_mode"] == "refresh"):
            raise ValueError("Invalid rebuild_derived setting")
        if not isinstance(info.get("model_version"), str) or not info["model_version"].strip():
            raise ValueError("Invalid model_version")
        if info["data_mode"] == "snapshot" or info.get("snapshot_manifest_sha256") is not None:
            checksum = info.get("snapshot_manifest_sha256")
            if not isinstance(checksum, str) or not re.fullmatch("[0-9a-f]{64}", checksum):
                raise ValueError("Invalid snapshot_manifest_sha256")
        _run_inventory(info.get("files"))
        return raw, info
    except (OSError, ValueError, OverflowError) as error:
        raise ValueError(f"{run.name}/run_manifest.json: {error}") from error


def _identity(repository, run, raw, manifest):
    try:
        return provenance.identify(repository, run, raw, manifest)
    except (OSError, KeyError, TypeError, AttributeError, ValueError) as error:
        raise ValueError(f"{run.name}: cannot verify run identity: {error}") from error


def select_run(workspace, explicit=None, *, report=None, repository=None):
    repository = repository or Path(__file__).resolve().parents[2]
    parent = workspace / "outputs/publication"
    if parent.resolve() != parent or not parent.is_dir():
        raise ValueError(f"Expected a local run directory at {parent}")
    if explicit is not None:
        run = explicit.resolve(strict=True)
        if run.parent != parent or explicit.is_symlink() or explicit.is_junction():
            raise ValueError("Select a run directly under this workspace's outputs/publication")
        _identity(repository, run, *_run_manifest(run))
        return run
    for run in sorted(parent.iterdir(), reverse=True):
        if run.is_symlink() or run.is_junction() or not run.is_dir():
            if RUN_ID.fullmatch(run.name):
                raise ValueError(f"{run.name}: expected a local run directory")
            continue
        if not RUN_ID.fullmatch(run.name) and not (run / "run_manifest.json").exists():
            continue
        raw, info = _run_manifest(run, allow_failed=True)
        if info["analytical_qa_passed"]:
            _identity(repository, run, raw, info)
            return run
        if report is not None:
            report(f"Skipped {run.name}: failed analytical QA.")
    raise ValueError("No run passed analytical QA")


def _check_run_dashboard(run, manifest):
    # This is the original run artifact, never the source for docs/index.html.
    name = f"dashboard/{DASHBOARD}.html"
    data = read_file(run, name)
    path = f"outputs/publication/{run.name}/{name}"
    records = [item for item in manifest["files"] if item["path"] == path]
    if (len(records) != 1 or len(data) != records[0]["bytes"] or digest(data) != records[0]["sha256"]
            or b"</html>" not in data.lower()):
        raise ValueError("Standalone dashboard does not match the run inventory")
    return {"path": path, "bytes": len(data), "sha256": records[0]["sha256"]}


def count(value, field):
    """Accept whole counts, including CSV totals written with a .0 suffix."""
    if type(value) is int and value >= 0:
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.0+)?", value):
        return int(value.partition(".")[0])
    raise ValueError(f"{field}: expected a nonnegative whole count, got {value!r}")


def match(value, expected, field):
    # Allow floating-point roundoff in computed areas, shares and weights.
    if isinstance(value, bool) or not math.isclose(float(value), expected, rel_tol=1e-10, abs_tol=1e-10):
        raise ValueError(f"{field}: got {value!r}, expected {expected:g}")


def parse_table(name, content):
    reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
    header = reader.fieldnames or []
    rows = list(reader)
    missing = set(COLUMNS[name].split()) - set(header)
    if missing:
        raise ValueError(f"{name}.csv missing columns: {', '.join(sorted(missing))}")
    if (not rows or len(header) != len(set(header))
            or any(None in row or not all(row.values()) for row in rows)):
        raise ValueError(f"Invalid or empty table {name}.csv")
    labels = {"COUNTY", "COUNTY_NAME", "CATEGORY", "SCENARIO", "INDEX", "SUPPORT", "FACILITY_TYPE"}
    for line, row in enumerate(rows, start=2):
        for key, value in row.items():
            if key in labels:
                if any(c in value for c in "\r\n|<>"):
                    raise ValueError(f"Unexpected label in {name}.csv")
            elif name != "historical_occurrence_summary":
                try:
                    number = float(value)
                except ValueError:
                    raise ValueError(f"{name}.csv row {line}: invalid {key} {value!r}") from None
                if not math.isfinite(number) or number < 0 or ("PERCENT" in key and number > 100):
                    raise ValueError(f"{name}.csv row {line}: invalid {key} {value!r}")
    return rows


def check_exposure(rows):
    counties = [row["COUNTY_NAME"] for row in rows]
    if sorted(counties) != ["Salt Lake County", "Utah County", "Washington County"]:
        raise ValueError("Expected one exposure row per study county")
    for row in rows:
        label = f"county_exposure.csv {row['COUNTY_NAME']}"
        groups = count(row["EXPOSED_BLOCK_GROUPS"], f"{label} EXPOSED_BLOCK_GROUPS")
        intersections = count(row["WUI_INTERSECTION_COUNT"], f"{label} WUI_INTERSECTION_COUNT")
        if groups > intersections or (not groups and float(row["EXPOSED_AREA_KM2"]) > 0):
            raise ValueError(f"{label}: EXPOSED_BLOCK_GROUPS conflicts with intersections or exposed area")
        for kind, denominator in (("POP", "TOTAL_ACS_POPULATION"), ("HOUSING", "TOTAL_ACS_HOUSING_UNITS")):
            estimate = f"EST_ACS_{kind}_EXPOSED"
            percent = f"PERCENT_ACS_{kind}_EXPOSED"
            exposed = count(row[estimate], f"{label} {estimate}")
            total = count(row[denominator], f"{label} {denominator}")
            if exposed and not groups:
                raise ValueError(f"{label}: {estimate} must be zero without exposed block groups")
            if exposed > total:
                raise ValueError(f"{label}: {estimate} {exposed:,} exceeds {denominator} {total:,}")
            # The notebook sums rounded block-group estimates, then rounds the share to two decimals.
            share = exposed / total * 100 if total else 0
            match(row[percent], round(share * 100) / 100, f"{label} {percent}")
    return [name.removesuffix(" County") for name in counties]


def check_facilities(rows, manifest):
    if (set(rows[0]) != DISTANCES | {"FACILITY_TYPE"} or len(rows) != len(FACILITIES)
            or {r["FACILITY_TYPE"] for r in rows} != FACILITIES):
        raise ValueError("facility_proximity.csv: expected five facility groups and four proximity classes")
    total = sum(count(row[key], f"facility_proximity.csv {row['FACILITY_TYPE']} {key}")
                for row in rows for key in DISTANCES)
    # Older v3 manifests have no independent facility count. Never use a prior site's total.
    if "facility_count" in manifest and total != count(manifest["facility_count"], "facility_count"):
        raise ValueError(f"facility_proximity.csv: {total} facilities, run reports {manifest['facility_count']}")


def check_processing(manifest, hpc):
    """Cross-check the recorded evidence without requiring the original raster files."""
    if (hpc["status"] != "passed" or hpc["engine"] != manifest["engine"]
            or hpc["execution_mode"] != manifest["execution_scope"]):
        raise ValueError("HPC result and run manifest disagree on status, engine or scope")
    if utc_time(hpc["completed_utc"], "HPC completion") > utc_time(manifest["completed_utc"], "run completion"):
        raise ValueError("HPC completion is later than run completion")
    inventory = _run_inventory(manifest.get("files"))

    inputs = hpc["current_inputs"]
    if set(inputs) != COMPONENTS or len({r["path"] for r in inputs.values()}) != len(COMPONENTS):
        raise ValueError("HPC inputs must identify six distinct hazard components")
    for component, record in inputs.items():
        path = record["path"]
        if (path.rsplit("/", 1)[-1] != COMPONENT_FILES[component]
                or path not in inventory or inventory[path] != record["sha256"]):
            raise ValueError(f"HPC input {component}: path or SHA-256 differs from run inventory for {path}")
    outputs = hpc["outputs"]
    if set(outputs) != set(RASTERS):
        raise ValueError("HPC outputs must identify all four rasters")
    for key, suffix in RASTERS.items():
        expected = f"outputs/publication/{manifest['run_id']}/{suffix}"
        if outputs[key] != expected:
            raise ValueError(f"HPC output {key} has an incorrect path or belongs to a different run")
        if expected not in inventory:
            raise ValueError(f"HPC output missing from run inventory: {expected}")


def check_partition(rows, field, labels, percent, context, expected_total=None):
    """Verify one complete partition of a study or county grid."""
    if len(rows) != len(labels) or {r[field] for r in rows} != set(labels):
        raise ValueError(f"{context}: incomplete or duplicate {field} labels")
    pixels = {r[field]: count(r["PIXELS"], f"{context} {r[field]} PIXELS") for r in rows}
    total = sum(pixels.values())
    if not total or (expected_total is not None and total != expected_total):
        raise ValueError(f"{context}: {total} pixels, expected {expected_total or 'a positive total'}")
    for row in rows:
        label = row[field]
        n = pixels[label]
        match(row["AREA_KM2"], n * PIXEL_KM2, f"{context} {label} AREA_KM2")
        match(row[percent], 100 * n / total, f"{context} {label} {percent}")
    match(math.fsum(float(r[percent]) for r in rows), 100, f"{context} sum of {percent}")
    return pixels


def check_coverage(tables, counties, manifest, hpc):
    # Use the canonical mask. A reconstruction can differ at the study boundary.
    study = count(manifest["study_mask"]["study_pixels"], "study_pixels")
    regional = check_partition(tables["hazard_coverage"], "CATEGORY", COVERAGE, "STUDY_AREA_PERCENT",
                               "hazard_coverage.csv", study)
    recorded = check_partition(manifest["coverage_categories"], "CATEGORY", COVERAGE, "STUDY_AREA_PERCENT",
                               "run manifest coverage", study)
    counts = [count(n, "HPC coverage_counts") for n in hpc["coverage_counts"]]
    if regional != recorded or counts != [0] + [regional[k] for k in COVERAGE] or not counts[-1]:
        raise ValueError("Coverage counts differ from the completed run or no modeled pixels remain")

    coverage = tables["county_hazard_coverage"]
    support = tables["county_hls_observation_support"]
    # The notebook retains a separate row group for unassigned boundary pixels when present.
    boundary = "Study-area boundary (unassigned)"
    groups = set(counties)
    if any(row["COUNTY"] == boundary for row in coverage):
        groups.add(boundary)
    if {r["COUNTY"] for r in coverage} != groups:
        raise ValueError("Incomplete county coverage breakdown")
    if {(r["COUNTY"], r["INDEX"]) for r in support} != {(c, i) for c in groups for i in ("NDVI", "NDMI")}:
        raise ValueError("Incomplete county observation support")
    totals = dict.fromkeys(COVERAGE, 0)
    for county in sorted(groups):
        county_pixels = check_partition(
            [r for r in coverage if r["COUNTY"] == county], "CATEGORY", COVERAGE, "COUNTY_PERCENT",
            f"county_hazard_coverage.csv county coverage for {county}")
        for key, n in county_pixels.items():
            totals[key] += n
        # Burnable pixels in codes 4 and 5 require adequate support in both indices.
        total = sum(county_pixels.values())
        required = county_pixels[COVERAGE[3]] + county_pixels[COVERAGE[4]]
        low_support = 0
        for index in ("NDVI", "NDMI"):
            bins = check_partition(
                [r for r in support if r["COUNTY"] == county and r["INDEX"] == index],
                "SUPPORT", SUPPORT, "COUNTY_PERCENT",
                f"county_hls_observation_support.csv observation support for {county} {index}", total)
            if bins[SUPPORT[2]] < required:
                raise ValueError(f"{county} {index}: too few supported pixels for the reported coverage")
            low_support += total - bins[SUPPORT[2]]
        # Low support in either index suffices for code 3. Their overlap is unknown.
        if county_pixels[COVERAGE[2]] > low_support:
            raise ValueError(f"{county}: insufficient-observation coverage exceeds both low-support counts")
    for key, n in totals.items():
        if n != regional[key]:
            raise ValueError(f"County coverage for {key}: {n} pixels, regional total {regional[key]}")
    return counts[-1]


def utc_time(value, field):
    try:
        stamp = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field}: expected a UTC timestamp") from error
    if stamp.utcoffset() != timedelta(0):
        raise ValueError(f"{field}: expected a UTC timestamp")
    return stamp


def check_history(rows, manifest, selection, modeled, input_path):
    if len(rows) != 1 or selection != manifest["historical_selection"]:
        raise ValueError("Historical selection records disagree")
    row = rows[0]
    name = "historical_occurrence_summary.csv"
    if (row["INCIDENT_TYPE"] != "WF" or row["COMPONENT_ID"] != "HISTORICAL_FIRE_LIKELIHOOD"
            or selection["event_definition"] != "recorded wildfire ignition; IncidentTypeCategory=WF"):
        raise ValueError(f"{name}: expected the wildfire component and INCIDENT_TYPE WF")
    start = utc_time(selection["start_utc_inclusive"], "start_utc_inclusive")
    end = utc_time(selection["end_utc_exclusive"], "end_utc_exclusive")
    first = utc_time(selection["first_selected_discovery_utc"], "first_selected_discovery_utc")
    last = utc_time(selection["last_selected_discovery_utc"], "last_selected_discovery_utc")
    if (utc_time(row["START_UTC"], "START_UTC") != start
            or utc_time(row["END_UTC_EXCLUSIVE"], "END_UTC_EXCLUSIVE") != end
            or not start <= first <= last < end):
        raise ValueError(f"{name}: dates disagree with the inclusive start or exclusive end of the selection")

    types = {k: count(v, f"source_incident_types {k}") for k, v in selection["source_incident_types"].items()}
    source = count(selection["source_records"], "source_records")
    other = count(selection["excluded_non_wildfire_records"], "excluded_non_wildfire_records")
    excluded = sum(count(selection[k], k) for k in (
        "wildfire_records_with_missing_dates", "wildfire_records_outside_period",
        "wildfire_records_in_period_with_invalid_geometry", "eligible_records_outside_rectangle"))
    rectangle = count(selection["selected_rectangle_records"], "selected_rectangle_records")
    inside = count(selection["selected_inside_counties"], "selected_inside_counties")
    outside = count(selection["selected_outside_counties"], "selected_outside_counties")
    if (sum(types.values()) != source or types.get("WF") != source - other
            or other + excluded + rectangle != source):
        raise ValueError(f"{name}: source records, incident types and wildfire exclusions disagree")
    if not rectangle or inside + outside != rectangle:
        raise ValueError(f"{name}: inside and outside county counts do not match the rectangle")
    for key, expected in (("OCCURRENCE_RECORDS", rectangle), ("COUNTY_OCCURRENCE_RECORDS", inside),
                          ("PERIMETER_RECORDS", count(manifest["mtbs_perimeters_used"], "mtbs_perimeters_used"))):
        if count(row[key], key) != expected:
            raise ValueError(f"{name} {key}: got {row[key]}, expected {expected}")

    for key in ("FILE_EXISTS", "GRID_VALID", "STRUCTURE_VALID", "VALID"):
        if row[key] != "True":
            raise ValueError(f"{name}: expected {key} to be True")
    for key in ("PRIMARY_OUTPUT", "PATH"):
        if row[key].removeprefix("<WORKSPACE>/") != input_path:
            raise ValueError(f"{name} {key} differs from the historical HPC input")
    valid = count(row["VALID_PIXELS"], "VALID_PIXELS")
    if (not modeled <= valid <= count(manifest["study_mask"]["study_pixels"], "study_pixels")
            or count(row["VALID_OUTSIDE_STUDY_AREA"], "VALID_OUTSIDE_STUDY_AREA")):
        raise ValueError(f"{name}: invalid raster pixel counts for the study mask")
    low, mean, high = (float(row[k]) for k in ("MINIMUM", "MEAN", "MAXIMUM"))
    # Match the float32 tolerance in the notebook's normalized raster check.
    if not -1e-6 <= low <= mean <= high <= 1 + 1e-6:
        raise ValueError(f"{name}: inconsistent normalized raster MINIMUM, MEAN or MAXIMUM")


def check_weights(weights, scenario):
    if set(weights) != COMPONENTS:
        raise ValueError(f"{scenario}: expected six hazard component weights")
    for key, value in weights.items():
        if type(value) not in (int, float) or not 0 <= value <= 1:
            raise ValueError(f"{scenario} {key}: invalid weight {value!r}")
    match(math.fsum(weights.values()), 1, f"{scenario} weight sum")


def check_sensitivity(rows, scenarios, baseline, modeled):
    half = baseline.copy()
    half["historical_fire_likelihood"] *= 0.5
    total = math.fsum(half.values())
    expected = {
        "Baseline": baseline,
        "Equal weights": dict.fromkeys(COMPONENTS, 1 / len(COMPONENTS)),
        "Half history influence, renormalized": {key: value / total for key, value in half.items()},
    }
    if (set(scenarios) != set(expected) or len(rows) != len(expected)
            or {r["SCENARIO"] for r in rows} != set(expected)):
        raise ValueError("Sensitivity scenarios disagree with the three notebook scenarios")
    sample = count(rows[0]["SAMPLE_PIXELS"], "SAMPLE_PIXELS")
    if not 100 <= sample <= min(150_000, modeled):
        raise ValueError(f"weight_sensitivity.csv: invalid SAMPLE_PIXELS {sample} for {modeled} modeled pixels")
    for row in rows:
        scenario = row["SCENARIO"]
        label = f"weight_sensitivity.csv {scenario}"
        check_weights(scenarios[scenario], scenario)
        for component, weight in expected[scenario].items():
            match(scenarios[scenario][component], weight, f"{scenario} {component} weight")
        if count(row["SAMPLE_PIXELS"], f"{label} SAMPLE_PIXELS") != sample:
            raise ValueError(f"{label}: inconsistent SAMPLE_PIXELS across scenarios")
        if float(row["MEAN_ABSOLUTE_SCORE_CHANGE"]) > 1 + 2e-6:
            raise ValueError(f"{label}: MEAN_ABSOLUTE_SCORE_CHANGE exceeds the normalized score range")
        if not 0 <= float(row["TOP_QUINTILE_JACCARD"]) <= 1:
            raise ValueError(f"{label}: TOP_QUINTILE_JACCARD must be between 0 and 1")
        if scenario == "Baseline":
            for key, value in (("MEAN_ABSOLUTE_SCORE_CHANGE", 0), ("CLASS_AGREEMENT_PERCENT", 100),
                               ("TOP_QUINTILE_JACCARD", 1)):
                match(row[key], value, f"{label} {key}")


def check_tables(tables, evidence):
    manifest = evidence["run_manifest"]
    hpc = evidence["hpc_result"]
    check_processing(manifest, hpc)
    counties = check_exposure(tables["county_exposure"])
    check_facilities(tables["facility_proximity"], manifest)
    modeled = check_coverage(tables, counties, manifest, hpc)
    check_history(tables["historical_occurrence_summary"], manifest, evidence["historical_occurrence_selection"],
                  modeled, hpc["current_inputs"]["historical_fire_likelihood"]["path"])
    check_weights(manifest["weights"], "Run manifest")
    if "weight_sensitivity" in tables:
        check_sensitivity(tables["weight_sensitivity"], evidence["sensitivity_weights"],
                          manifest["weights"], modeled)


def release_summary(manifest, tables, classification):
    mode = manifest["data_mode"]
    counties = tables["county_exposure"]
    coverage = tables["hazard_coverage"]
    sensitivity = tables.get("weight_sensitivity", [])
    label = {
        "accepted": "Accepted snapshot run",
        "reproduction": "Snapshot reproduction pending review",
        "verification": "Verification rebuild pending review",
        "candidate": "Candidate refresh pending review" if mode == "refresh" else "Candidate rebuild pending review",
    }[classification]
    lines = [
        f"{label}: **{manifest['run_id']}**, completed **{manifest['completed_utc'][:10]} UTC**.",
        ("This summary is synchronized from exported tables; new execution results appear later in the notebook."
         if classification == "accepted" else
         "These proposed results require review. The saved notebook outputs and reference map belong to the accepted run."),
        "", "| County | Estimated residents in mapped WUI | Estimated housing units | Share of county population |",
        "|---|---:|---:|---:|",
    ]
    for row in counties:
        lines.append(
            f"| {row['COUNTY_NAME'].removesuffix(' County')} | {float(row['EST_ACS_POP_EXPOSED']):,.0f} "
            f"| {float(row['EST_ACS_HOUSING_EXPOSED']):,.0f} | {float(row['PERCENT_ACS_POP_EXPOSED']):.2f}% |"
        )
    largest = max(counties, key=lambda r: float(r["EST_ACS_POP_EXPOSED"]))["COUNTY_NAME"]
    share = max(counties, key=lambda r: float(r["PERCENT_ACS_POP_EXPOSED"]))["COUNTY_NAME"]
    lead = f"{largest} has the largest estimated exposed population"
    if largest == share:
        lead += " and the highest share of county residents within mapped WUI."
    else:
        lead += f". {share} has the highest county population share."
    lines.extend([
        "", lead + " These area-weighted estimates describe mapped WUI overlap, not population within a modeled hazard class.",
        "", f"The study footprint totals **{sum(float(r['AREA_KM2']) for r in coverage):,.2f} km²**.",
        "", "| Coverage category | Study area (%) |", "|---|---:|",
    ])
    for row in coverage:
        lines.append(f"| {row['CATEGORY']} | {float(row['STUDY_AREA_PERCENT']):.2f} |")
    lines.extend(["", "County panels are polygon-masked. Nonburnable land and missing observations have separate exclusion categories."])
    if sensitivity:
        sample = count(sensitivity[0]["SAMPLE_PIXELS"], "SAMPLE_PIXELS")
        lines.extend(["", f"Sensitivity uses **{sample:,}** modeled sample pixels.", ""])
        for row in sensitivity:
            if row["SCENARIO"] != "Baseline":
                lines.append(
                    f"- {row['SCENARIO']}: **{float(row['CLASS_AGREEMENT_PERCENT']):.2f}%** class agreement; "
                    f"top-quintile Jaccard **{float(row['TOP_QUINTILE_JACCARD']):.3f}**."
                )
        lines.extend(["", "These comparisons assess stability under assumed weights."])
    history = manifest["historical_selection"]
    inventory = "snapshot" if mode == "snapshot" else "source"
    lines.extend([
        "", f"Historical selection retained **{history['selected_rectangle_records']:,} recorded wildfires** "
        f"in the density rectangle, including **{history['selected_inside_counties']:,} inside the county polygons**. "
        "Prescribed fires are excluded.",
        "", f"This complete {mode} run took **{manifest['elapsed_seconds']/60:.1f} minutes**, measured from "
        f"configuration through input verification, processing, and {inventory}-inventory finalization. "
        "This single functional-validation timing is separate from the retained composite benchmark.",
    ])
    return "\n".join(lines) + "\n"


def summaries(repository, manifest, summary, classification):
    raw = read_file(repository, "README.md").decode("utf-8")
    if raw.count(START) != 1 or raw.count(END) != 1 or raw.index(START) > raw.index(END):
        raise ValueError("README requires one ordered release-summary marker pair")
    prefix, suffix = raw.split(START)[0], raw.split(END)[1]
    newline = "\r\n" if "\r\n" in raw else "\n"
    body = ("\n" + summary + "\n").replace("\n", newline)
    readme = prefix + START + body + END + suffix

    # Inspect original cell IDs before any notebook library can repair duplicates.
    original = read_file(repository, NOTEBOOK)
    notebook = json.loads(original)
    cells = [c for c in notebook["cells"] if c["id"] == "release-summary"]
    if notebook["nbformat"] != 4 or len(cells) != 1 or cells[0]["cell_type"] != "markdown":
        raise ValueError("Expected one release-summary markdown cell in the v4 notebook")
    metadata = notebook["metadata"]["portfolio"]
    if metadata["accepted_run"] != provenance.ACCEPTED_RUN:
        raise ValueError("The notebook must retain the reviewed v3 accepted_run")
    source = ('<a id="release-results"></a>\n## Results at a glance\n\n' + summary
              + "\n![County exposure estimates](../images/county_exposure.png)\n")
    if classification == "accepted":
        if "".join(cells[0]["source"]) != source or readme != raw:
            raise ValueError("Historical summaries differ from the reviewed v3 results")
    else:
        cells[0]["source"] = source.splitlines(keepends=True)
        metadata["proposed_run"] = manifest["run_id"]
        metadata["review_classification"] = classification
        metadata["status"] = "Proposed summary only. Saved execution outputs require independent review."
        original = (json.dumps(notebook, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode()
    return {"README.md": readme.encode(), NOTEBOOK: original}


def prepare(repository, workspace, run):
    """Preflight inputs and render an explicit allowlist, entirely in memory."""
    raw, manifest = _run_manifest(run)
    classification, identity = _identity(repository, run, raw, manifest)
    dashboard = _check_run_dashboard(run, manifest)
    artifacts = {}
    sensitivity = (run / "weight_sensitivity.csv").exists()
    if sensitivity != (run / "sensitivity_weights.json").exists():
        raise ValueError("Sensitivity table and weights must be supplied together")
    names = ["run_manifest", "hpc_result", "historical_occurrence_selection"]
    if sensitivity:
        names.append("sensitivity_weights")
    files, tables, evidence = {}, {}, {}
    for name in names:
        content = read_file(run, name + ".json")
        if name != "run_manifest":
            artifacts[name + ".json"] = content
        evidence[name] = json.loads(content, object_pairs_hook=_unique_fields, parse_constant=_invalid_number)
        files[f"evidence/current_{name}.json"] = content
    if files["evidence/current_run_manifest.json"] != raw:
        raise ValueError("Run manifest changed during preflight")
    for name in COLUMNS:
        if name == "weight_sensitivity" and not sensitivity:
            continue
        artifacts[name + ".csv"] = read_file(run, name + ".csv")
        content = artifacts[name + ".csv"].decode("utf-8-sig").replace("\r\n", "\n")
        content = portable(content, workspace)
        if identity is None:
            # Historical CSVs are pinned in their portable, published form.
            artifacts[name + ".csv"] = content.encode()
        tables[name] = parse_table(name, content)
        files[f"outputs/tables/{name}.csv"] = content.encode()
    check_tables(tables, evidence)
    for name in FIGURES:
        data = read_file(run, name + ".png")
        artifacts[name + ".png"] = data
        check_png(data, name)
        files[f"images/{name}.png"] = data

    provenance.check_outputs(identity, artifacts)
    summary = release_summary(manifest, tables, classification)
    files.update(summaries(repository, manifest, summary, classification))
    inventory = json.loads(read_file(repository, INVENTORY))
    site = reviewed_site(repository, inventory=inventory)
    changed = []
    for path, data in files.items():
        prior = read_file(repository, path)
        if path.endswith((".json", ".csv", ".md", ".ipynb")):
            # Compare text as tracked by Git even on a CRLF checkout.
            prior, data = (value.replace(b"\r\n", b"\n") for value in (prior, data))
        if prior != data:
            changed.append(path)
    entry = site["docs/index.html"]
    review = {
        "status": "Review only. Publication and browser validation pending.",
        "run_id": run.name, "data_mode": manifest["data_mode"], "engine": manifest["engine"],
        "classification": classification, "accepted_run": provenance.ACCEPTED_RUN,
        "sensitivity_included": sensitivity,
        "manual_review": [
            "Check the README headline, county shares, facility counts and date outside the markers.",
            "Reconcile the saved notebook outputs and the separate map layers with this run.",
            "Keep existing validation evidence until replacement checks pass.",
        ],
        "standalone_dashboard": {"version": manifest["portfolio_version"], **dashboard},
        "reference_site": {"version": "split-assets", "path": "docs/index.html",
                           "bytes": len(entry), "sha256": digest(entry), "files": len(site)},
    }
    if identity is not None:
        # Never stage the local inventories, paths or a user-supplied approval flag.
        review["analysis"] = {key: identity[key] for key in (
            "analytical_version", "model_version", "recipe_sha256", "stage_settings_sha256",
            "vector_method", "vector_helper_sha256", "rebuild_derived", "study_mask_sha256",
            "starting_inventory_sha256", "completed_inventory_sha256",
        )}
        for name in names:
            files[f"evidence/proposed_{name}.json"] = files.pop(f"evidence/current_{name}.json")
    # Keep new analytical runs reviewable without certifying a previous map as current.
    differences = sorted(set(changed) & {"outputs/tables/" + name for name in TABLES})
    if identity is not None or differences or inventory["run_id"] != run.name:
        review["status"] = "Review only. Dashboard reconciliation required before publication."
        review["dashboard_reconciliation"] = {
            "required": True, "reference_run_id": inventory["run_id"], "changed_tables": differences,
        }
    if identity is not None:
        changed = [path.replace("evidence/current_", "evidence/proposed_") for path in changed]
    review["changed"] = sorted(changed)
    files.update(site)
    files["review.json"] = (json.dumps(review, indent=2, allow_nan=False) + "\n").encode()
    return files, review
