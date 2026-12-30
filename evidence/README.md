# Validation evidence

[Release validation](release_validation.md) and its [machine-readable record](release_validation.json)
describe the accepted October 2026 execution. The [release guide](../RELEASE_HANDOFF.md)
explains how to check the current checkout and stage a candidate for review.
The original browser reports describe the standalone export. The hosted site
now bundles Leaflet and loads its layers over HTTP.

- current_run_manifest.json: accepted execution, inputs, coverage, runtime, and acquisition activity.
- current_historical_occurrence_selection.json: reconciling event-type, date, and spatial selection.
- current_serial_dask_equivalence.json: independent serial comparison against the accepted Dask products.
- static_publication_checks.json: executed notebook, syntax, links, warnings, and path checks.
- browser_v3/: retained local dashboard interaction report and screenshots.
- publication_revision_review.md: changes made in response to the publication audit.
- reference/serial_reference.json: retained independent serial implementation used for current comparison.

## Geographic checks

The [dashboard inventory](dashboard_inventory.json) links the displayed layers
to the accepted run, county totals and facility proximity table. The
[geography check](../scripts/verify_dashboard_geography.py) tests polygon
validity, county placement, positive-area WUI intersections and facility joins.

In the reviewed layers, 13 WUI features and 48 Census block groups extend
slightly beyond the independently maintained county outlines. The largest
shares outside the assigned outline were 0.00097% and 0.466%, respectively,
measured in the contiguous US Albers equal-area projection (EPSG:5070).
Each polygon part had an interior point in the assigned county or counties.
The check preserves the original boundaries. These differences are separate
from the raster mask comparison in the notebook.

Facility totals describe 1,823 source records at 1,682 distinct positions.
The 117 shared positions include facilities that may serve different functions.
A repeated name and location warrants source review before changing any counts.

## Coordinate controls

The [startup check](../src/wui/coordinates.py) tests the WGS 84 to NAD83
conversion used for the three-county vector analysis. It expects the inverse
of NAD83 to WGS 84 (1), EPSG operation 1188, followed by UTM zone 12N.
It also checks the reverse path through pyproj and GeoPandas.

The [executed notebook](../notebooks/utah_wui_exposure_analysis.ipynb)
shows five Census geometry starts and the first five facility points in
projected meters (original cells 49 and 91). Their geographic coordinates
come from October 15 source copies checked against the published features.
These copies differ from the v3 file hashes. The check allows 0.0005 m per
axis for the notebook's three decimal places. A separate Washington County
boundary vertex extends coverage to the third county. Its projected value
was derived with operation (1).

The [accepted run](current_run_manifest.json) uses the frozen 15,475,232-cell
study mask. With the verified county geometry, operation (1) reproduced the
15,475,218-cell reconstruction and all 208 differing cells. Operation (50)
with the Utah grid reproduced the frozen mask exactly. These comparisons
support the operation choices. The original execution did not record the
operation IDs. The vector check neither regenerates the mask nor requires
the grid.

The historical grid comparison used `us_noaa_uthpgn.tif` (7,715 bytes,
SHA-256 `bcfa3dcb9f0e09093c3040ba5d0ea6f46d97b9eff105fdb4d7545044b27da774`).
The grid is excluded from this repository.

## Notebook revisions

The notebook hash in [static checks](static_publication_checks.json) and
[release validation](release_validation.json) refers to the CRLF copy of
[revision a1cf95e](https://github.com/aval0311/utah-wui-exposure-analysis/commit/a1cf95e17beab2e09c7c3d4bcf9a661b5bf88814).
The October 16 inventory records a later revision with updated introductory text.
The [current notebook](../notebooks/utah_wui_exposure_analysis.ipynb) revises
the setup, dashboard, limitations and publication notes. Its 158 code cells,
execution counts and saved results are preserved.

| Notebook version | SHA-256 |
| --- | --- |
| Original execution record, CRLF | `f4f10033db754cf410ebd8502757cc7340507ea02a4c01450e2feeff4a00086f` |
| October 16 inventory, Git bytes | `45716fd6d03455f23d0413fb3ed855b768053e69313e1aa791a1875a3195a570` |
| Documentation revision, Git bytes | `bba51a38075bc536647c6b40730ae99ec784cf6d4cda126a19c4581f0684f2ae` |

## File checksums

To verify a package, use its manifest from the same commit. Resolve each path relative
to the manifest's directory and compare the SHA-256 hash of the file as stored in Git.

- [ML case study](../docs/ml/release_manifest.json)
- [Historical occurrence timeline](../docs/history/manifest.json)
- [Forecasting website](../docs/forecasting/manifest.json)
- [Forecasting code and source evidence](../forecasting_code/manifest.json)
- [Dashboard libraries and assets](../docs/assets/vendor/SOURCES.json)

The forecasting website uses LF line endings for its three CSVs. The original CSVs
in the [code ZIP](../docs/forecasting/downloads/forecasting_code_v1.zip) use CRLF.
The website manifest checks the published copies. The `source_sha256` values in
[provenance.json](../docs/forecasting/data/provenance.json) identify the source files
in the ZIP. The ZIP stores `verification.json` as `evidence/original_verification.json`
under `forecasting_code/`.

The [October 16, 2026 repository manifest](history/2026-10-16-4977792/release_file_checksums.json)
lists 225 files from [commit `4977792`](https://github.com/aval0311/utah-wui-exposure-analysis/commit/4977792a9873713b0f6bab386716e5c4ad889e34).
It excludes itself. Its paths are relative to the repository root at that commit.
Use this manifest only for that snapshot.

## Historical release documents

Two files from the root of [commit `4977792`](https://github.com/aval0311/utah-wui-exposure-analysis/commit/4977792a9873713b0f6bab386716e5c4ad889e34)
are preserved unchanged alongside the October 16, 2026 manifest. To verify
their Git contents, use the original root filenames in that manifest.

- [RELEASE_NOTES.md](history/2026-10-16-4977792/RELEASE_NOTES.md) describes
  the v3 exposure analysis. Wildfire occurrence modeling was still planned
  at that stage. The [project overview](../README.md#can-past-records-help-predict-wildfire-occurrence)
  covers the subsequent ML and forecasting studies.
- [replacement_manifest.json](history/2026-10-16-4977792/replacement_manifest.json)
  records a completed replacement of four screenshots with analytical figures.
  No further removal is needed.

## Retained evidence

benchmark_summary.json, benchmark_runs/, benchmark_comparisons/, step4_report.txt,
matched_performance.png, historical_correctness.json, and historical_evidence_provenance.json
belong to the original matched composite experiment. They establish the reported historical
timing and memory tradeoff. They are not a new v3 benchmark.

history/v2/ contains the earlier release's execution, clean-environment, equivalence, and
browser reports. The current release's report separately describes reuse of that independently
created environment for a new execution. Historical browser and fullscreen checks do not by
themselves establish current public-deployment behavior.

The archived [v2 browser report](history/v2/browser_v2/validation_report.html)
retains a handoff link relative to the original package. In this repository,
use the [current release handoff](../RELEASE_HANDOFF.md).

environment-win-64-explicit.txt records the retained tested environment. The root environment.yml
is the portable environment specification; exact availability on another platform may differ.
