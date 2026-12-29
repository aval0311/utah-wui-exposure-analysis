"""Prepare review copies of the v3 analytical outputs without modifying the checkout."""

import csv
import io
import json
import math
import re
from datetime import datetime, timedelta

from .publication_site import check_png, digest, read_file, reviewed_site
from .runtime import portable

NOTEBOOK = "notebooks/utah_wui_exposure_analysis.ipynb"
DASHBOARD = "Utah_WUI_Exposure_Composite_Fire_Hazard_Dashboard"
START = "<!-- RELEASE_RESULTS_START -->"
END = "<!-- RELEASE_RESULTS_END -->"
FIGURES = ("county_exposure", "facility_proximity", "hazard_overview", "county_coverage_diagnostics")
COLUMNS = {
    "county_exposure": "COUNTY_NAME EST_ACS_POP_EXPOSED EST_ACS_HOUSING_EXPOSED PERCENT_ACS_POP_EXPOSED",
    "county_hazard_coverage": "COUNTY CATEGORY PIXELS AREA_KM2 COUNTY_PERCENT",
    "county_hls_observation_support": "COUNTY INDEX SUPPORT PIXELS AREA_KM2 COUNTY_PERCENT",
    "facility_proximity": "FACILITY_TYPE",
    "hazard_coverage": "CATEGORY PIXELS AREA_KM2 STUDY_AREA_PERCENT",
    "historical_occurrence_summary": "OCCURRENCE_RECORDS COUNTY_OCCURRENCE_RECORDS",
    "weight_sensitivity": "SCENARIO SAMPLE_PIXELS CLASS_AGREEMENT_PERCENT TOP_QUINTILE_JACCARD",
}


def select_run(workspace, explicit=None):
    parent = workspace / "outputs/publication"
    if parent.resolve() != parent or not parent.is_dir():
        raise ValueError(f"Expected a local run directory at {parent}")
    if explicit is not None:
        run = explicit.resolve(strict=True)
        if run.parent != parent or explicit.is_symlink() or explicit.is_junction():
            raise ValueError("Select a run directly under this workspace's outputs/publication")
        return run
    for run in sorted(parent.iterdir(), reverse=True):
        if run.is_symlink() or run.is_junction() or not (run / "run_manifest.json").is_file():
            continue
        info = json.loads(read_file(run, "run_manifest.json"))
        if info.get("analytical_qa_passed") is True:
            return run
    raise ValueError("No run passed analytical QA")


def validate_run(run, manifest):
    if manifest["analytical_qa_passed"] is not True or manifest["coverage_mask_validation_passed"] is not True:
        raise ValueError("Run must pass analytical QA and coverage validation")
    if manifest["run_id"] != run.name or not re.fullmatch(r"\d{8}T\d{6}Z_[0-9a-f]{8}", run.name):
        raise ValueError("Manifest run_id must match the notebook run directory")
    if manifest["data_mode"] not in ("snapshot", "refresh") or manifest["engine"] not in ("dask", "rasterio"):
        raise ValueError("Invalid data mode or engine")
    if manifest["portfolio_version"] != "wui_portfolio_publication_v3" or manifest["execution_scope"] != "full_pipeline":
        raise ValueError("Expected a completed v3 pipeline run")
    elapsed = manifest["elapsed_seconds"]
    completed = datetime.fromisoformat(manifest["completed_utc"])
    if (completed.utcoffset() != timedelta(0) or type(elapsed) not in (float, int)
            or not math.isfinite(elapsed) or elapsed <= 0):
        raise ValueError("Invalid completion time or elapsed seconds")

    # This is the original run artifact, never the source for docs/index.html.
    name = f"dashboard/{DASHBOARD}.html"
    data = read_file(run, name)
    path = f"outputs/publication/{run.name}/{name}"
    records = [item for item in manifest["files"] if item["path"] == path]
    if (len(records) != 1 or len(data) != records[0]["bytes"] or digest(data) != records[0]["sha256"]
            or b"</html>" not in data.lower()):
        raise ValueError("Standalone dashboard does not match the run inventory")
    return {"path": path, "bytes": len(data), "sha256": records[0]["sha256"]}


def parse_table(name, content):
    reader = csv.DictReader(io.StringIO(content, newline=""), strict=True)
    header = reader.fieldnames or []
    rows = list(reader)
    if (not rows or len(header) != len(set(header)) or set(COLUMNS[name].split()) - set(header)
            or any(None in r or not all(r.values()) for r in rows)):
        raise ValueError(f"Invalid or empty table {name}.csv")
    if name == "facility_proximity":
        required = {"FACILITY_TYPE", "Inside High-Risk WUI", "Within 1 Mile of WUI",
                    "More Than 1 Mile and Within 5 Miles", "More Than 5 Miles from WUI"}
        if set(header) != required or len({r["FACILITY_TYPE"] for r in rows}) != 5 or len(rows) != 5:
            raise ValueError("Expected five facility groups and four proximity classes")
    for row in rows:
        for key, value in row.items():
            if key in ("COUNTY", "COUNTY_NAME", "CATEGORY", "SCENARIO", "INDEX", "SUPPORT", "FACILITY_TYPE"):
                if any(c in value for c in "\r\n|<>"):
                    raise ValueError(f"Unexpected label in {name}.csv")
            elif name != "historical_occurrence_summary":
                number = float(value)
                if not math.isfinite(number) or number < 0 or ("PERCENT" in key and number > 100):
                    raise ValueError(f"Invalid {key} in {name}.csv")
    return rows


def check_tables(tables, evidence):
    manifest = evidence["run_manifest"]
    hpc = evidence["hpc_result"]
    if hpc["status"] != "passed" or hpc["engine"] != manifest["engine"]:
        raise ValueError("HPC result and run manifest disagree")
    outputs = hpc["outputs"]
    if (set(outputs) != {"normalized_hazard", "continuous_index_1_10", "hazard_class", "coverage_reason"}
            or any(not p.startswith(f"outputs/publication/{manifest['run_id']}/") for p in outputs.values())):
        raise ValueError("HPC output paths belong to a different run")
    counties = [r["COUNTY_NAME"] for r in tables["county_exposure"]]
    if sorted(counties) != ["Salt Lake County", "Utah County", "Washington County"]:
        raise ValueError("Expected one exposure row per study county")
    coverage = tables["hazard_coverage"]
    names = [name.removesuffix(" County") for name in counties]
    categories = [(r["COUNTY"], r["CATEGORY"]) for r in tables["county_hazard_coverage"]]
    if sorted(categories) != sorted((c, r["CATEGORY"]) for c in names for r in coverage):
        raise ValueError("Incomplete county coverage breakdown")
    support = [(r["COUNTY"], r["INDEX"], r["SUPPORT"]) for r in tables["county_hls_observation_support"]]
    bins = ("No valid observations", "1–2 observations", "At least 3 observations")
    if sorted(support) != sorted((c, i, b) for c in names for i in ("NDVI", "NDMI") for b in bins):
        raise ValueError("Incomplete county observation support")
    if [int(r["PIXELS"]) for r in coverage] != hpc["coverage_counts"][1:]:
        raise ValueError("Coverage counts differ from the completed run")
    for row, record in zip(coverage, manifest["coverage_categories"], strict=True):
        if row["CATEGORY"] != record["CATEGORY"] or not all(
                math.isclose(float(row[k]), record[k]) for k in ("PIXELS", "AREA_KM2", "STUDY_AREA_PERCENT")):
            raise ValueError("Coverage table differs from the run manifest")
    selection = manifest["historical_selection"]
    history = tables["historical_occurrence_summary"]
    if (selection != evidence["historical_occurrence_selection"] or len(history) != 1
            or int(history[0]["OCCURRENCE_RECORDS"]) != selection["selected_rectangle_records"]
            or int(history[0]["COUNTY_OCCURRENCE_RECORDS"]) != selection["selected_inside_counties"]):
        raise ValueError("Historical selection records disagree")
    if "weight_sensitivity" in tables:
        scenarios = [r["SCENARIO"] for r in tables["weight_sensitivity"]]
        if (sorted(scenarios) != sorted(evidence["sensitivity_weights"])
                or evidence["sensitivity_weights"].get("Baseline") != manifest["weights"]):
            raise ValueError("Sensitivity scenarios disagree")


def release_summary(manifest, tables):
    mode = manifest["data_mode"]
    counties = tables["county_exposure"]
    coverage = tables["hazard_coverage"]
    sensitivity = tables.get("weight_sensitivity", [])
    lines = [
        f"Accepted {mode} run: **{manifest['run_id']}**, completed **{manifest['completed_utc'][:10]} UTC**.",
        "This summary is synchronized from exported tables; new execution results appear later in the notebook.",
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
        lines.extend(["", f"Sensitivity uses **{int(sensitivity[0]['SAMPLE_PIXELS']):,}** modeled sample pixels.", ""])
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


def summaries(repository, manifest, summary):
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
    previous = metadata["accepted_run"]
    source = ('<a id="release-results"></a>\n## Results at a glance\n\n' + summary
              + "\n![County exposure estimates](../images/county_exposure.png)\n")
    if previous != manifest["run_id"] or "".join(cells[0]["source"]) != source:
        cells[0]["source"] = source.splitlines(keepends=True)
        metadata["accepted_run"] = manifest["run_id"]
        metadata["status"] = "Proposed summary only. Saved execution outputs require independent review."
        original = (json.dumps(notebook, indent=1, ensure_ascii=False, allow_nan=False) + "\n").encode()
    return {"README.md": readme.encode(), NOTEBOOK: original}


def prepare(repository, workspace, run):
    """Preflight inputs and render an explicit allowlist, entirely in memory."""
    manifest = json.loads(read_file(run, "run_manifest.json"))
    dashboard = validate_run(run, manifest)
    sensitivity = (run / "weight_sensitivity.csv").exists()
    if sensitivity != (run / "sensitivity_weights.json").exists():
        raise ValueError("Sensitivity table and weights must be supplied together")
    names = ["run_manifest", "hpc_result", "historical_occurrence_selection"]
    if sensitivity:
        names.append("sensitivity_weights")
    files, tables, evidence = {}, {}, {}
    for name in names:
        content = read_file(run, name + ".json")
        evidence[name] = json.loads(content)
        files[f"evidence/current_{name}.json"] = content
    if evidence["run_manifest"] != manifest:
        raise ValueError("Run manifest changed during preflight")
    for name in COLUMNS:
        if name == "weight_sensitivity" and not sensitivity:
            continue
        content = read_file(run, name + ".csv").decode("utf-8-sig").replace("\r\n", "\n")
        content = portable(content, workspace)
        tables[name] = parse_table(name, content)
        files[f"outputs/tables/{name}.csv"] = content.encode()
    check_tables(tables, evidence)
    for name in FIGURES:
        data = read_file(run, name + ".png")
        check_png(data, name)
        files[f"images/{name}.png"] = data

    summary = release_summary(manifest, tables)
    files.update(summaries(repository, manifest, summary))
    site = reviewed_site(repository)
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
        "changed": sorted(changed), "sensitivity_included": sensitivity,
        "manual_review": [
            "Check the README headline, county shares, facility counts and date outside the markers.",
            "Reconcile the saved notebook outputs and the separate map layers with this run.",
            "Keep existing validation evidence until replacement checks pass.",
        ],
        "standalone_dashboard": {"version": manifest["portfolio_version"], **dashboard},
        "reference_site": {"version": "split-assets", "path": "docs/index.html",
                           "bytes": len(entry), "sha256": digest(entry), "files": len(site)},
    }
    files.update(site)
    files["review.json"] = (json.dumps(review, indent=2, allow_nan=False) + "\n").encode()
    return files, review
