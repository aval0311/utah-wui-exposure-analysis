# Validation evidence

Current release checks are summarized in **release_validation.json** and **release_validation.md**.
They identify the accepted run and the scope of each check.

- current_run_manifest.json: accepted execution, inputs, coverage, runtime, and acquisition activity.
- current_historical_occurrence_selection.json: reconciling event-type, date, and spatial selection.
- current_serial_dask_equivalence.json: independent serial comparison against the accepted Dask products.
- static_publication_checks.json: executed notebook, syntax, links, warnings, and path checks.
- browser_v3/: current local dashboard interaction report and screenshots.
- publication_revision_review.md: changes made in response to the publication audit.
- reference/serial_reference.json: retained independent serial implementation used for current comparison.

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

## Retained evidence

benchmark_summary.json, benchmark_runs/, benchmark_comparisons/, step4_report.txt,
matched_performance.png, historical_correctness.json, and historical_evidence_provenance.json
belong to the original matched composite experiment. They establish the reported historical
timing and memory tradeoff. They are not a new v3 benchmark.

history/v2/ contains the earlier release's execution, clean-environment, equivalence, and
browser reports. The current release's report separately describes reuse of that independently
created environment for a new execution. Historical browser and fullscreen checks do not by
themselves establish current public-deployment behavior.

environment-win-64-explicit.txt records the retained tested environment. The root environment.yml
is the portable environment specification; exact availability on another platform may differ.
