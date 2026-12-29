# Snapshot data and reproducibility

You can [explore the map](https://aval0311.github.io/utah-wui-exposure-analysis/)
and read the [executed notebook](../notebooks/utah_wui_exposure_analysis.ipynb)
without installing software or downloading the analytical inputs.

**The v3 snapshot is pending public release.** Exact reproduction requires
`wui-snapshot-publication-v3.zip` (27.34 GB). The [archive record](snapshot_download.json)
lists its size and SHA-256 checksum. Earlier archives and refreshed inputs can
produce different results.

## Environment setup

Use Git to get the code, then use Conda to create the [analytical environment](../environment.yml)
and register its Jupyter kernel.

```sh
git clone https://github.com/aval0311/utah-wui-exposure-analysis.git
cd utah-wui-exposure-analysis
conda env create -f environment.yml
conda activate wui-professional-314
python -m ipykernel install --user --name wui-professional-314
```

Skip the first two commands if you are already at the repository root.
Snapshot verification requires Python 3.14.7 because the analytical recipe
uses Python's syntax tree representation. The [publication checks](../RELEASE_HANDOFF.md)
can run separately with Python 3.12 or later.

## Coordinate checks

From the repository root, test the activated analytical environment without
downloading the snapshot or creating a run.

```sh
python -B scripts/check_snapshot.py --coordinates-only
```

The full snapshot check and the notebook repeat this test in their own
processes. Before writing to the workspace, the notebook checks the forward
and reverse transformations between WGS 84 (EPSG:4326) and NAD83 / UTM zone 12N
(EPSG:26912). Snapshot, rebuild and refresh runs all use these checks.

The check turns off PROJ grid downloads for this process and its future workers.
Refresh can still request source data. A local grid or a cached transformer
can change the operation even with downloads disabled. If the check fails,
activate a clean copy of the pinned environment, check its PROJ search paths
and restart the kernel. Avoid changing shared GIS installations or deleting
grids. A passing check covers the [vector controls](../evidence/README.md#coordinate-controls)
at startup. Full input verification and the saved study mask remain separate.

## Verify and execute

1. Compare the downloaded archive's size and SHA-256 with the archive record.
   Preserve the original ZIP. Extract `data/` and `snapshot_manifest.json`
   together into a writable workspace outside the repository. Allow additional
   space for the extracted data, intermediate products and run outputs.
2. Replace `../workspace` with that directory and run the following commands
   from the repository root in the activated environment. Start Jupyter only
   after verification passes.

   ```sh
   python -B scripts/check_snapshot.py ../workspace
   jupyter lab notebooks/utah_wui_exposure_analysis.ipynb
   ```

3. Select the `wui-professional-314` kernel. Set `PROJECT_ROOT_OVERRIDE` in
   the configuration cell to the absolute workspace path, or set the
   `WUI_PROJECT_ROOT` environment variable before starting Jupyter.
   Keep `DATA_MODE = "snapshot"` and `REBUILD_DERIVED = False` for the
   published analysis. Restart the kernel and run all cells.

The checker and notebook compare the analytical recipe, settings and complete
managed input list against the [reviewed v3 inventory](snapshot_manifest.json).
The 1,067 entries cover 526 source files and 541 derived files. Verification
checks paths, roles, sizes and SHA-256 hashes. The ZIP also includes supporting
files such as localizable metadata. The snapshot kernel blocks external Python
socket connections during analysis and permits local Jupyter and Dask traffic.
This safeguard applies to the kernel and does not configure a system firewall.

Each completed snapshot run preserves the starting manifest and records a
separate `working_snapshot_manifest.json` in `outputs/publication/<run_id>/`.
Keep that record local because it can contain workspace paths. Use the
[release guide](../RELEASE_HANDOFF.md#stage-a-completed-run) to stage results for review.

## Preview the dashboard

From the repository root, run the following command and visit
[the local map](http://127.0.0.1:8000/).

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

The hosted dashboard loads separate geographic layers over HTTP. Leaflet,
its marker clustering plugin and the map data ship with the site. Esri
basemap tiles require internet access. Each analytical run also creates a
standalone Folium HTML file in its own `dashboard/` directory. That file
embeds the analytical layers and may request external libraries and tiles.

## Retained inputs

| Source | Retained material | Role |
|---|---|---|
| Census and ACS | 2020 block-group GeoPackage; 2024 ACS numerical CSV and responses | Demographic exposure |
| Utah counties and WUI | Frozen service responses | Study area and WUI overlap |
| Facilities | Candidate inventories, requested IDs, and source responses | Facility proximity |
| HLS 2.0 | 2025 STAC records, retained bands, masks, indices, counts, and derivatives | Vegetation condition |
| LANDFIRE LF2025 | Source fuel/canopy products and aligned derivatives | Fuel proxy and nonburnable policy |
| USGS 3DEP | Frozen 148-record catalog, DEM tiles, and aligned terrain | Slope and aspect |
| InFORM | Immutable occurrence GeoJSON, including source event categories | Wildfire-only analytical selection |
| TIGER roads and Annual NLCD | Retained vector/raster sources | Human-activity proxies |
| Canonical study mask | Versioned binary footprint | Stable coverage denominator |

Prescribed-fire records remain in the unmodified source archive for provenance. The
analytical selection retains only WF records within the explicit discovery-date period
and density rectangle. The exported selection ledger reconciles exclusions and reports
actual county counts separately.

## Refresh and rebuild

- **Refresh** uses `DATA_MODE = "refresh"` in a separate workspace to acquire
  new inputs. Supply the Census API key through `CENSUS_API_KEY` or the hidden
  prompt. A refresh creates a candidate inventory. Review source vintages,
  observation periods and any changed results before accepting a new release.
  Matching filenames alone cannot establish that the data are the same.
- **Rebuild** uses `REBUILD_DERIVED = True` in snapshot mode to regenerate
  intermediates without live downloads. All original sources must still match
  the trusted inventory. Derived files can change or be missing at startup.
  The full managed set must be present when the run finishes. Review changes
  to the recipe and results separately.

Each completed run retains its [local identity records](../RELEASE_HANDOFF.md#identify-the-run).
Keep these files together for review. The working inventory can contain
machine-specific paths. A refresh writes the new inventory to the workspace
and keeps a separate copy in the run directory.

The terrain catalog accepts only a maximum 0.00001-degree variation per recomputed query
bound. Larger extent changes require a new source catalog. Grid and coverage checks remain
mandatory. The canonical boundary discrepancy is disclosed in the notebook limitations.

## Distribution

Keep this large archive outside ordinary Git history. Upload it to a suitable data host,
retain the exact filename and checksum, and place the direct URL in snapshot_download.json
and this guide. Replace the pending-download notice only after verifying public access.
Provider terms and attribution requirements remain attached to their data.
