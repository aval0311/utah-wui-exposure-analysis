# Reproducing the presentation

## Choose a version

The offline package preserves the original release, including its nine annual maps. Extract the complete ZIP and open `index.html`. In that folder, `python -I -S viewer.py --verify` checks the 50 released files. The original viewer supports Python 3.10 or later.

The hosted case study adds portfolio navigation, a project summary and a link to the forecasting study. From the repository root, run `python -I -S docs/ml/viewer.py --verify` to check its 50 files. The hosted viewer disables the original in-place build command.

## Rebuild from a checkout

Use Python 3.12 or later. These commands use only the standard library and require no network access. Start in the repository root. Choose new folders outside the checkout, with an existing parent directory.

- Build the offline package with `python -I -S scripts/build_ml_presentation.py --target offline --stage ../ml-offline-review`
- Build the hosted site with `python -I -S scripts/build_ml_presentation.py --target hosted --stage ../ml-hosted-review`

The builder checks file sizes and SHA-256 hashes against the selected manifest, then reads back the staged files. To check an existing copy again, use the same target and folder with `--verify-stage` in place of `--stage`. Verification leaves both copies unchanged.

Open `../ml-offline-review/index.html` directly. For the hosted site, run `python -m http.server 8000 --bind 127.0.0.1 --directory ../ml-hosted-review` and visit `http://127.0.0.1:8000/ml/`. Serving the whole site keeps the links to the other three pages working.

## Optional notebook and atlas rebuilding

Work in a disposable copy when rebuilding the notebook or atlas. Open `wui_ml_v1_snapshot.ipynb` with an ordinary Python Jupyter kernel. Keep the notebook in the release folder and retain `DATA_MODE = "snapshot"`. Its code imports only Python standard-library modules and IPython display helpers. It reads local saved tables, verifies hashes and embeds the nine maps; it performs no inference or fitting. Use JupyterLab and ipykernel in a separate environment if they are not already installed. See [tested viewer versions](data/viewer_environment.json); these are a test record, not requirements for viewing HTML.

The optional PDF builder is `tools/build_atlas.py`. It uses ReportLab 4.4.9 and the included images and descriptions. Run `python tools/build_atlas.py` in an environment containing ReportLab. The atlas is deterministic under the tested runtime. The HTML has semantic headings, meaningful image descriptions and native tables. The PDF adds searchable text to every page but is not certified as tagged PDF/UA.

During notebook execution, the viewer checks the notebook's cell sources and every other release file. The command-line verifier checks the entire notebook file, including saved outputs. Rerunning and saving the notebook may change output metadata and therefore its file checksum; retain the original ZIP as the release reference.

## Scope of analytical reproducibility

This is a verified snapshot and presentation release. It does not claim end-to-end model retraining from the files included here. The original frozen feature matrices, imputer/calibration splits, 45 model checkpoints, complete raw archives and analytical notebooks are retained separately. The [frozen specification](data/frozen_specification.json), [recorded analysis versions](data/analysis_environment.json) and [source hashes](data/source_provenance.json) identify the evidence lineage; they are not a complete installable training environment.

Reproducing the original fits would require those exact inputs and code, the original geospatial environment, and the dedicated 2001–2021 annual-backtest entry point with the preserved buffers, exclusions and calibration chronology. That is outside this publication release. Earlier experiment notebooks include final-test execution beyond the scope of this package. Avoid running those notebooks as a batch. No raw-data refresh, model fitting or final-test evaluation is needed to reproduce the presentation.

## Metric definitions

The model comparison uses equal-weight means across nine annual holdouts after combining spatial folds. Brier score is the mean squared error between predicted probability and a binary recorded-occurrence outcome; lower is better. About 1% improvement means a relative reduction in mean annual Brier versus past-rate forecasts. Top-decile recall is the share of recorded-positive cell-years captured within each annual selection budget. Pooled captures have different year weights from annual-average recall.

[Cell-year field definitions](data/map_data_dictionary.json) explain predictions and exclusions. Each row in `map_attributes.csv` is a fixed cell in one held-out year. Excluded rows have no prediction. The dictionary also describes geometry in the original GIS artifact; this release's CSV contains attributes only, and its maps are static images. [County summaries](data/county_map_summary.csv) are descriptive means and counts of eligible cells, not additional validation experiments.
