"""Record private execution evidence and derive review status independently of QA."""

import hashlib
import json
import re

from . import coordinates, snapshot
from .publication_site import read_file

# The original execution predates local identity records. Pin both the manifest
# and the reviewed tables, evidence and figures, allowing Git text conversion.
ACCEPTED_RUN = "20261012T180540Z_eb3fdcb7"
ACCEPTED_MANIFEST = "b6cec01a490cca35c7c3ef541ea62adc41c223b43f64cf1bd78e4a74894def7b"
ACCEPTED_OUTPUTS = "3d26141ed5cfce9ca3b30d9716e02e7f46f70cb36636146b8d716cd74e8ea66d"
MASK = "data/snapshots/publication/study_area_mask.tif"
IDENTITY = "run_identity.json"
START = "starting_snapshot_manifest.json"
FINAL = "working_snapshot_manifest.json"
PREFLIGHT = "coordinate_preflight.json"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def text_digest(data):
    return digest(data.replace(b"\r\n", b"\n"))


def fingerprint(value):
    return digest(json.dumps(value, sort_keys=True, allow_nan=False).encode())


def _load(raw):
    value = json.loads(raw, object_pairs_hook=snapshot._unique_object)
    if not isinstance(value, dict):
        raise ValueError("Expected a JSON object in run evidence")
    return value


def _version(working, reference, model_version):
    original = (working["recipe_sha256"] == reference["recipe_sha256"]
                and working["stage_settings"] == reference["stage_settings"]
                and model_version == "1.3")
    return "v3" if original else "revised"


def _method(working, reference):
    # The standalone explicit helper has not been integrated into the notebook.
    # A startup probe cannot establish the operations inside an edited recipe.
    return "automatic" if working["recipe_sha256"] == reference["recipe_sha256"] else "unverified"


def record(state, working, final_bytes):
    """Write only inside this run. Neither inventory is safe for public export."""
    run = state["output"]
    reference = snapshot.release_manifest(state["repository"])
    preflight = read_file(run, PREFLIGHT)
    if digest(preflight) != state["preflight_sha256"]:
        raise ValueError("Coordinate preflight changed during execution")
    if state["initial_digest"] is not None:
        initial = read_file(state["root"], "snapshot_manifest.json")
        if digest(initial) != state["initial_digest"]:
            raise ValueError("Starting inventory changed during execution")
        (run / START).write_bytes(initial)
    (run / FINAL).write_bytes(final_bytes)
    # The notebook writes run_manifest.json immediately after finish_contracts.
    # Bind the already completed outputs without putting workspace paths in review.json.
    outputs = {
        path.name: digest(read_file(run, path.name))
        for path in run.iterdir()
        if path.suffix in {".png", ".json", ".csv"}
        and path.name not in {IDENTITY, START, FINAL, PREFLIGHT, "run_manifest.json"}
    }
    identity = {
        "schema_version": 1, "run_id": run.name, "review_status": "pending",
        "data_mode": state["mode"], "rebuild_derived": state["rebuild"],
        "engine": state["engine"], "model_version": state["model_version"],
        "recipe_sha256": state["recipe"],
        "analytical_version": _version(working, reference, state["model_version"]),
        "stage_settings_sha256": fingerprint(working["stage_settings"]),
        "vector_method": _method(working, reference), "vector_helper_sha256": None,
        "preflight_sha256": digest(preflight),
        "starting_inventory_sha256": state["initial_digest"],
        "completed_inventory_sha256": digest(final_bytes),
        "study_mask_sha256": next((v["sha256"] for v in working["cache_inputs"]
                                   if v["path"] == MASK), None),
        "outputs": outputs,
    }
    (run / IDENTITY).write_text(json.dumps(identity, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _bound(run, name, expected):
    data = read_file(run, name)
    if digest(data) != expected:
        raise ValueError(f"{name} differs from the run identity")
    return data


def identify(repository, run, raw, manifest):
    """Return a review classification and the local record, never a release approval."""
    reference = snapshot.release_manifest(repository)
    if run.name == ACCEPTED_RUN:
        if (text_digest(raw) != ACCEPTED_MANIFEST or (run / IDENTITY).exists()
                or manifest["snapshot_manifest_sha256"] != snapshot.RELEASE_SHA256):
            raise ValueError("Historical run ID requires the original accepted evidence")
        return "accepted", None

    identity = _load(read_file(run, IDENTITY))
    if (type(identity.get("schema_version")) is not int or identity["schema_version"] != 1
            or identity["review_status"] != "pending" or type(identity["rebuild_derived"]) is not bool
            or not isinstance(identity["outputs"], dict)):
        raise ValueError("Invalid run identity or review status")
    for key in ("run_id", "data_mode", "rebuild_derived", "engine", "model_version"):
        if identity[key] != manifest[key]:
            raise ValueError(f"{key} differs from the run identity")

    initial = identity["starting_inventory_sha256"]
    if manifest["snapshot_manifest_sha256"] != initial:
        raise ValueError("snapshot_manifest_sha256 differs from the starting inventory")
    if initial is not None:
        start = _bound(run, START, initial)
    elif (run / START).exists() or manifest["data_mode"] == "snapshot":
        raise ValueError("Missing or inconsistent starting inventory identity")
    final = _load(_bound(run, FINAL, identity["completed_inventory_sha256"]))
    probe = _load(_bound(run, PREFLIGHT, identity["preflight_sha256"]))
    if (probe.get("proj_network") is not False or probe.get("washington_check_passed") is not True
            or probe.get("historical_controls_passed") != len(coordinates.HISTORICAL)
            or probe.get("source_crs") != "EPSG:4326" or probe.get("target_crs") != "EPSG:26912"
            or any("NAD83 to WGS 84 (1)" not in probe[key] for key in ("forward", "reverse"))):
        raise ValueError("Unexpected coordinate preflight result")
    version = _version(final, reference, manifest["model_version"])
    if (not re.fullmatch(r"[a-f0-9]{64}", final["recipe_sha256"])
            or final["recipe_sha256"] != identity["recipe_sha256"]
            or version != identity["analytical_version"]
            or fingerprint(final["stage_settings"]) != identity["stage_settings_sha256"]
            or final["snapshot_version"] != reference["snapshot_version"]
            or final["schema_version"] != reference["schema_version"]
            or identity["vector_method"] != _method(final, reference)
            or identity["vector_helper_sha256"] is not None):
        raise ValueError("Recipe, settings or transformation differ from the run identity")
    records = snapshot._index(final["cache_inputs"])
    for row in manifest.get("files", []):
        entry = records.get(row["path"])
        if entry and (entry["bytes"] != row["bytes"] or entry["sha256"] != row["sha256"]):
            raise ValueError(f"Run and completed inventory disagree on {row['path']}")
    mask = records[MASK]["sha256"]
    if identity["study_mask_sha256"] != mask or manifest["study_mask"]["sha256"] != mask:
        raise ValueError("Study mask differs from the completed inventory")

    if manifest["data_mode"] == "refresh":
        return "candidate", identity
    # A repackaged workspace can use different aliases and line endings. Check
    # its release fields and all records, not just a user-supplied checksum.
    snapshot.check_inventory(reference, _load(start))
    rebuild = manifest["rebuild_derived"]
    if final["release_manifest_sha256"] != snapshot.RELEASE_SHA256:
        raise ValueError("Unexpected working inventory release")
    snapshot.check_completed_inputs(reference, final["cache_inputs"], rebuild)
    changed = version != "v3"
    if changed and not rebuild:
        raise ValueError("A snapshot replay requires the reviewed v3 recipe, model and settings")
    if changed:
        return "candidate", identity
    return ("verification" if rebuild else "reproduction"), identity


def check_outputs(identity, outputs):
    """Compare the exact artifacts consumed by the exporter, before path cleanup."""
    if identity is None:
        records = {name: (text_digest(data) if name.endswith((".json", ".csv")) else digest(data))
                   for name, data in outputs.items()}
        if fingerprint(records) != ACCEPTED_OUTPUTS:
            raise ValueError("Historical run ID requires the reviewed outputs")
    else:
        for name in ("weight_sensitivity.csv", "sensitivity_weights.json"):
            if (name in identity["outputs"]) != (name in outputs):
                raise ValueError(f"{name} availability differs from the completed run")
        for name, data in outputs.items():
            if identity["outputs"].get(name) != digest(data):
                raise ValueError(f"{name} differs from the completed run")
