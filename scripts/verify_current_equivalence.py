"""Compare the retained serial algorithm with one full-pipeline Dask run."""

import argparse
from contextlib import ExitStack
import gc
import json
from pathlib import Path
import sys
import time

REPOSITORY = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPOSITORY / "src"))

from wui import coordinates, publication
from wui.publication_site import digest, read_file
from wui.runtime import portable
from wui.snapshot import sha256


def verify_files(workspace, run, manifest, hpc, source):
    """Check the actual rasters, including shared inputs a later run could replace."""
    if manifest["engine"] != "dask":
        raise ValueError("Select a full-pipeline Dask run.")
    publication.check_processing(manifest, hpc)
    inventory = {item["path"]: item for item in manifest["files"]}
    inputs = [item["path"] for item in hpc["current_inputs"].values()]
    inputs.extend(source["supporting_inputs"].values())
    for name in inputs + list(hpc["outputs"].values()):
        path = workspace / name
        if (path.resolve(strict=True) != path or not path.is_relative_to(workspace)
                or name not in inventory or not path.is_file()):
            raise ValueError(f"Expected a local raster from the run inventory: {name}")
        if name in inputs and not name.startswith("data/"):
            raise ValueError(f"Expected a workspace data input: {name}")
        if path.stat().st_size != inventory[name]["bytes"] or sha256(path) != inventory[name]["sha256"]:
            raise ValueError(f"Raster differs from the selected run: {name}")
    # The Dask copy has different encoding from the canonical source mask.
    mask = run / "study_area_mask.tif"
    if mask.resolve(strict=True) != mask or sha256(mask) != hpc["study_mask_sha256"]:
        raise ValueError("Run mask differs from the HPC result.")


def replay(workspace, run, manifest, hpc, source, reference):
    coordinates._configure_process()
    import numpy as np
    import rasterio
    from wui.validation import hpc_compare_output

    actual = {key: workspace / name for key, name in hpc["outputs"].items()}
    paths = {key: reference / path.name for key, path in actual.items()}
    inputs = {key: workspace / name for key, name in source["supporting_inputs"].items()}
    with rasterio.open(run / "study_area_mask.tif") as src:
        study = src.read(1).astype(bool)
        transform = src.transform
    with rasterio.open(actual["normalized_hazard"]) as src:
        profile = src.profile.copy()
        profile["predictor"] = int(src.tags(ns="IMAGE_STRUCTURE").get("PREDICTOR", "1"))
        tags = src.tags()
    namespace = dict(
        Path=Path, np=np, rasterio=rasterio, gc=gc, time=time, ExitStack=ExitStack,
        HPC_ENGINE="rasterio", HPC_SETUP_STAGES={},
        fire_hazard_alignment_study_area_mask=study,
        fire_hazard_alignment_width=study.shape[1], fire_hazard_alignment_height=study.shape[0],
        fire_hazard_alignment_transform=transform, fire_hazard_target_crs="EPSG:26912",
        fire_hazard_nodata_value=-9999.0, fire_hazard_component_profile=profile,
        fire_hazard_model_name=tags["MODEL_NAME"], fire_hazard_model_version=tags["MODEL_VERSION"],
        final_weight_sum=1.0,
        fire_hazard_final_component_paths={k: workspace / v["path"] for k, v in hpc["current_inputs"].items()},
        fire_hazard_final_component_weights=manifest["weights"],
        fire_hazard_final_normalized_path=paths["normalized_hazard"],
        fire_hazard_final_index_path=paths["continuous_index_1_10"],
        fire_hazard_final_class_path=paths["hazard_class"], final_coverage_path=paths["coverage_reason"],
        final_fbfm40_path=inputs["aligned_fbfm40"],
        fire_hazard_hls_ndvi_observation_count_path=inputs["ndvi_observation_count"],
        fire_hazard_hls_ndmi_observation_count_path=inputs["ndmi_observation_count"],
        fire_hazard_hls_composite_minimum_observations=3,
        final_burnable_codes=tuple(source["analytical_rules"]["burnable_codes"]),
        CONFIRMED_NONBURNABLE_CODES=tuple(source["analytical_rules"]["confirmed_nonburnable_codes"]),
        final_coverage_counts=np.zeros(6, dtype=np.int64),
    )
    with rasterio.open(actual["coverage_reason"]) as src:
        namespace["COVERAGE_LABELS"] = {
            int(k.split("_")[1]): v for k, v in src.tags().items() if k.startswith("CODE_")
        }
    cells = source["cells"]
    exec(compile(cells["313"], "<retained serial helpers>", "exec"), namespace)
    started = time.perf_counter()
    exec(compile(cells["322"], "<retained serial composite>", "exec"), namespace)
    exec(compile(cells["324"], "<retained serial derived products>", "exec"), namespace)
    comparisons = {k: hpc_compare_output(actual[k], paths[k], 0.0) for k in actual}
    return comparisons, time.perf_counter() - started


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", type=Path)
    parser.add_argument("--run", type=Path)
    args = parser.parse_args(argv)
    workspace = args.workspace.resolve(strict=True)
    run = publication.select_run(workspace, args.run, report=print)
    raw, manifest = publication._run_manifest(run)
    hpc_raw = read_file(run, "hpc_result.json")
    hpc = json.loads(hpc_raw, object_pairs_hook=publication._unique_fields)
    source = json.loads(read_file(REPOSITORY, "evidence/reference/serial_reference.json"))
    verify_files(workspace, run, manifest, hpc, source)

    reference = run / "serial_equivalence"
    reference.mkdir(exist_ok=False)
    record = {
        "status": "failed",
        "scope": "Serial and Dask agreement on this run's full-pipeline inputs.",
        "run_id": run.name,
        "run_manifest_sha256": digest(raw),
        "hpc_result_sha256": digest(hpc_raw),
    }
    target = reference / "result.json"
    try:
        comparisons, seconds = replay(workspace, run, manifest, hpc, source, reference)
        if read_file(run, "run_manifest.json") != raw or read_file(run, "hpc_result.json") != hpc_raw:
            raise ValueError("Run evidence changed during comparison.")
        passed = set(comparisons) == set(hpc["outputs"]) and all(
            v["passed"] and v["bitwise_differing_valid_pixels"] == 0 for v in comparisons.values()
        )
        record.update(status="passed" if passed else "failed", serial_seconds=seconds, comparisons=comparisons)
    except Exception as error:
        record["error_type"] = type(error).__name__
        raise
    finally:
        data = json.dumps(portable(record, workspace), indent=2, allow_nan=False)
        with target.open("x", encoding="utf-8") as output:
            output.write(data + "\n")
    print(f"Serial/Dask comparison {record['status']}. See {target}")
    if not passed:
        raise AssertionError("Current serial/Dask outputs differ.")


if __name__ == "__main__":
    main()
