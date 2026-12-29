"""Verify the published v3 inputs against the release, independently of the workspace."""

import ast
import hashlib
import json
from pathlib import Path, PureWindowsPath
import re
import sys

# Original inventory recorded by both the accepted v3 run and snapshot packaging.
RELEASE_SHA256 = "c454de51f3c9572ab33432ca505d7196de32b959f2c75ff069277acdf92b97ea"
RECIPE_PYTHON = (3, 14, 7)
REQUIRED_TABULAR_VECTOR_SOURCES = (
    'data/processed/utah_three_county_acs5_2024_block_groups_processed.csv',
    'data/raw/fire_hazard/historical_fire/inform_fodr_utah_fire_occurrences_through_2026.geojson',
)


def sha256(path):
    h = hashlib.sha256()
    with Path(path).open('rb') as f:
        for block in iter(lambda: f.read(8 * 1024 * 1024), b''):
            h.update(block)
    return h.hexdigest()


def recipe_hash(repository):
    nb = json.loads((Path(repository)/'notebooks/utah_wui_exposure_analysis.ipynb').read_text(encoding='utf-8'))
    parts = [ast.dump(ast.parse(''.join(c['source'])), include_attributes=False)
             for c in nb['cells'] if c['cell_type']=='code'
             and 15 <= c.get('metadata',{}).get('original_cell',-1) <= 308
             and not 110 <= c['metadata']['original_cell'] <= 122]
    for name in ['history.py', 'diagnostics.py']:
        helper = Path(repository)/'src/wui'/name
        if helper.is_file():
            parts.append(name + '\n' + ast.dump(ast.parse(helper.read_text(encoding='utf-8')), include_attributes=False))
    return hashlib.sha256('\n'.join(parts).encode()).hexdigest()


def _unique_object(pairs):
    obj = dict(pairs)
    if len(pairs) != len(obj):
        raise ValueError("Duplicate field in snapshot manifest")
    return obj


def _manifest(path):
    if path.is_symlink() or path.is_junction():
        raise ValueError(f"Expected a local snapshot manifest at {path}")
    content = path.read_bytes()
    value = json.loads(content, object_pairs_hook=_unique_object)
    if not isinstance(value, dict):
        raise ValueError(f"Expected a snapshot manifest object at {path}")
    return value, hashlib.sha256(content).hexdigest()


def release_manifest(repository):
    """The checkout supplies the expected file list, never the input directory."""
    reference, digest = _manifest(Path(repository) / "data/snapshot_manifest.json")
    if digest != RELEASE_SHA256:
        raise ValueError("The repository snapshot inventory differs from the reviewed v3 release")
    return reference


def _index(records):
    if not isinstance(records, list) or not records:
        raise ValueError("Expected a nonempty snapshot inventory")
    index = {}
    for record in records:
        if not isinstance(record, dict):
            raise ValueError("Invalid snapshot inventory record")
        name = record.get("path")
        if (not isinstance(name, str) or not name.startswith("data/")
                or "\\" in name or ":" in name or any(p in ("", ".", "..") for p in name.split("/"))):
            raise ValueError(f"Invalid snapshot input path: {name!r}")
        if name in index:
            raise ValueError(f"Duplicate snapshot input: {name}")
        if (record.get("role") not in ("source", "derived")
                or type(record.get("bytes")) is not int or record["bytes"] < 0
                or not isinstance(record.get("sha256"), str)
                or not re.fullmatch("[a-f0-9]{64}", record["sha256"])):
            raise ValueError(f"Invalid snapshot record: {name}")
        index[name] = record
    return index


def _compare(expected, actual, *, rebuild=False):
    missing = expected.keys() - actual.keys()
    extra = actual.keys() - expected.keys()
    if missing or extra:
        raise ValueError(f"Snapshot inventory differs ({len(missing)} missing, {len(extra)} unexpected). "
                         f"First difference: {min(missing | extra)}")
    for name, record in expected.items():
        row = actual[name]
        if row["role"] != record["role"]:
            raise ValueError(f"Snapshot input role changed: {name}")
        if rebuild and record["role"] == "derived":
            continue
        for key in ("bytes", "sha256"):
            if record[key] != row[key]:
                raise ValueError(f"Snapshot {key} differs from release: {name}")


def _role(name):
    """Return the same classification for discovery, verification and finalization."""
    parts = set(name.split("/"))
    derived_dirs = {"aligned_scene_indices", "processed_fmask", "scaled_reflectance",
                    "scene_vegetation_indices", "temporal_composites", "vegetation_dryness_component",
                    "fuel_hazard_component"}
    suffix = Path(name).suffix.lower()
    immutable_json = suffix == ".json" and parts & {"portfolio_http_v1", "stac_items", "publication"}
    if (suffix not in {".tif", ".tiff", ".gpkg", ".zip", ".img", ".shp", ".shx", ".dbf", ".prj", ".geojson"}
            and not immutable_json and name not in REQUIRED_TABULAR_VECTOR_SOURCES):
        return None
    if "usgs_3dep_1arcsec_dem_tiles" in parts:
        return "source"
    if parts & derived_dirs or name.startswith(("data/interim/", "data/processed/fire_hazard/")):
        return "derived"
    return "source"


def _managed_files(root):
    def fail(error):
        raise error

    data = root / "data"
    if data.is_symlink() or data.is_junction() or not data.is_dir():
        raise ValueError("Expected a local data directory in the snapshot workspace")
    managed = {}
    for parent, dirs, files in data.walk(on_error=fail):
        for part in dirs + files:
            path = parent / part
            if path.is_symlink() or path.is_junction():
                raise ValueError(f"Unexpected link in snapshot data: {path}")
        for part in files:
            path = parent / part
            name = path.relative_to(root).as_posix()
            if _role(name):
                if not path.is_file():
                    raise ValueError(f"Expected a regular snapshot input: {name}")
                managed[name] = path
    return managed


def snapshot_inputs(root):
    """Collect the working inventory after a refresh or a completed run."""
    return [{"path": name, "bytes": path.stat().st_size, "role": _role(name), "sha256": sha256(path)}
            for name, path in sorted(_managed_files(Path(root)).items())]


def check_inventory(reference, manifest):
    """Check the retained starting manifest, independently of the mutable workspace."""
    for field in ("schema_version", "snapshot_version", "recipe_sha256", "stage_settings"):
        if type(manifest.get(field)) is not type(reference[field]) or manifest[field] != reference[field]:
            raise ValueError(f"Unexpected snapshot manifest field: {field}")
    aliases = manifest.get("path_aliases", [])
    if not isinstance(aliases, list) or any(
            not isinstance(alias, str) or not (Path(alias).is_absolute() or PureWindowsPath(alias).is_absolute())
            or not PureWindowsPath(alias).name for alias in aliases):
        raise ValueError("Invalid snapshot path_aliases")
    expected = _index(reference["cache_inputs"])
    _compare(expected, _index(manifest.get("cache_inputs")))
    return expected


def verify_snapshot(repository, root, *, rebuild=False):
    """Check inventory identity, actual file coverage and bytes before any workspace writes."""
    if sys.version_info[:3] != RECIPE_PYTHON:
        required = ".".join(map(str, RECIPE_PYTHON))
        raise ValueError(f"Snapshot recipe verification requires Python {required} from environment.yml. "
                         f"Found {sys.version.split()[0]}. Activate the pinned environment and retry.")
    if type(rebuild) is not bool:
        raise ValueError("REBUILD_DERIVED must be a boolean")
    reference = release_manifest(repository)
    manifest, digest = _manifest(root / "snapshot_manifest.json")
    expected = check_inventory(reference, manifest)
    recipe = recipe_hash(repository)
    if recipe != reference["recipe_sha256"] and not rebuild:
        raise ValueError("Analytical recipe changed. Review the code before rebuilding derived inputs.")

    # No paths from an untrusted manifest are opened. Require the complete inventory
    # even for a rebuild, which may only regenerate products identified by the release.
    paths = _managed_files(root)
    extra = paths.keys() - expected.keys()
    if extra:
        raise ValueError(f"Unexpected managed snapshot input: {min(extra)}")
    required = {name: row for name, row in expected.items() if not rebuild or row["role"] == "source"}
    for name, record in required.items():
        if name not in paths:
            raise ValueError(f"Missing snapshot input: {name}")
        if paths[name].stat().st_size != record["bytes"]:
            raise ValueError(f"Snapshot input size changed: {name}")
    for name, record in required.items():
        if sha256(paths[name]) != record["sha256"]:
            raise ValueError(f"Snapshot input SHA-256 changed: {name}")
    return manifest, digest, recipe


def check_completed_inputs(reference, records, rebuild):
    """Recheck all sources and require the full output set after regeneration."""
    _compare(_index(reference["cache_inputs"]), _index(records), rebuild=rebuild)
