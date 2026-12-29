# Utah wildfire occurrence modeling

Adam Valentino · Hosted case study based on ML v1.0.0 · October 16, 2026

This portfolio case study compares Random Forest and XGBoost for annual recorded wildfire occurrence within county-clipped cells in Salt Lake, Utah and Washington counties. Development uses 2001–2021; the annual maps cover 2013–2021. Conservative XGBoost is the probability recommendation, with raw XGBoost retained as the ranking reference.

**[Read the hosted case study](https://aval0311.github.io/utah-wui-exposure-analysis/ml/)** to explore the annual maps and follow the links to the dashboard, historical timeline and forecasting study.

For offline viewing, download the standalone package from the [original ML v1.0.0 release](https://github.com/aval0311/utah-wui-exposure-analysis/releases/tag/ml-v1.0.0), extract the entire folder and open `index.html`. The maps, descriptions and tables work without Python or an internet connection.

## Read and explore

- [Portfolio narrative](narrative.md)
- [Map atlas with searchable descriptions](wui_ml_v1_atlas.pdf)
- [Executed snapshot notebook](wui_ml_v1_snapshot.ipynb)
- The [frozen model decision](decision.md) refers to `decision.json`. This release records the feature order, model parameters and calibration rule in [data/frozen_specification.json](data/frozen_specification.json).
- [Area-audit findings](AREA_AUDIT.md) and [all map captions](map_captions.md)
- [Sources and vintages](SOURCES.md), [reproducibility](REPRODUCIBILITY.md), [release validation](RELEASE_VALIDATION.md)
- [License and attribution](DATA_LICENSE.md), [citation](CITATION.cff), [publication handoff](PUBLISHING.md)

These years informed model selection, so the comparison is development evidence rather than an independent final evaluation. The roughly 1% relative improvement in mean Brier score over past-rate references is modest. Recorded occurrence depends on reporting and cell area; the maps do not estimate property loss, daily fire danger or hazard per unit area.

## Verify or rebuild

From the repository root, check the hosted files with `python -I -S docs/ml/viewer.py --verify`. To rebuild either edition in a new folder, use Python 3.12 or later and the standard library.

```sh
python -I -S scripts/build_ml_presentation.py --target offline --stage ../ml-offline-review
python -I -S scripts/build_ml_presentation.py --target hosted --stage ../ml-hosted-review
```

The standalone entry point is `../ml-offline-review/index.html`. The hosted entry point is `../ml-hosted-review/ml/index.html`. The [reproduction guide](REPRODUCIBILITY.md) explains how to verify each copy and serve the complete site locally.

The package contains saved development evidence and presentation code. It contains no fitted model objects, raw incident archive, climate rasters or 2024–2025 observations. Full training reproduction is a separate scope described in the reproduction guide. The verified descriptive baseline remains available at the [existing portfolio](https://aval0311.github.io/utah-wui-exposure-analysis/).
