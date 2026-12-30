# Utah Wildfire Exposure Analysis

[![WUI validation on main](https://github.com/aval0311/utah-wui-exposure-analysis/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/aval0311/utah-wui-exposure-analysis/actions/workflows/ci.yml?query=branch%3Amain)

**[Explore the interactive map](https://aval0311.github.io/utah-wui-exposure-analysis/)** · [Read the analysis notebook](notebooks/utah_wui_exposure_analysis.ipynb) · [See the forecasting results](https://aval0311.github.io/utah-wui-exposure-analysis/forecasting/)

I built a Python pipeline to estimate wildfire exposure across three Utah counties. An estimated **19,192 residents and 6,933 housing units** fall within the mapped high-risk wildland–urban interface (WUI), where development meets or mixes with wildland vegetation.

In Washington County, an estimated **8,176 residents** lived in the mapped WUI. That represents **4.16%** of the county’s population, compared with 0.92% in Utah County and 0.38% in Salt Lake County.

![Estimated population, housing units and share of residents in the mapped WUI by county. Washington County leads all three measures.](images/county_exposure.png)

*I used 2024 American Community Survey five-year estimates and 2020 Census block group boundaries. I allocated residents and housing units in proportion to the area inside the WUI. This assumes an even distribution within each block group and cannot locate individual homes.* [View the county estimates](outputs/tables/county_exposure.csv)

## What the map shows

The map opens on Salt Lake and Utah counties. Use the folded-map icon to switch to **Washington County**.

- **Community exposure.** Select a block group to see the share of its area inside the WUI and the estimated number of residents and housing units in that overlap.
- **Critical facilities.** Of 1,823 [facility records](outputs/tables/facility_proximity.csv), 27 fell inside the WUI and another 178 were within one mile. Distances are straight-line measurements to mapped WUI within the study area.
- **Relative wildfire hazard.** I combined fuels, vegetation dryness, slope, aspect, historical wildfire occurrence and human activity on a 30 m grid. This [screening index](images/hazard_overview.png) is separate from the mapped WUI boundaries. It does not estimate a property’s probability of burning.

## Can past records help predict wildfire occurrence?

Using records from 2001–2021, I estimated the annual probability of at least one **recorded wildfire discovery** in a grid cell. Both studies evaluated 8,588 eligible cell-years from 2013 to 2021 across 997 county-clipped cells, including land outside the WUI.

**[How well did predictions transfer to held-out locations?](https://aval0311.github.io/utah-wui-exposure-analysis/ml/)**

Calibrated XGBoost reduced mean annual probability error (Brier score) by about 1% compared with using the historical fire rate in the training data. Raw XGBoost captured slightly more cells with recorded fires in its highest-ranked 10%. I used these years to help select the model.

**[Did terrain and climate improve next-year forecasts at familiar locations?](https://aval0311.github.io/utah-wui-exposure-analysis/forecasting/)**

A baseline using each cell’s smoothed fire history beat the primary calibrated logistic regression model in **all nine years**. The regression model’s mean annual Brier score was **4.91% higher**, so I retained the baseline.

Calibrated XGBoost overestimated the number of cells with recorded fires in eight of nine years. The [interactive timeline](https://aval0311.github.io/utah-wui-exposure-analysis/history/) shows the exception. In 2020, **112 of 874 eligible cells** had a recorded fire, compared with about 74 expected.

Changes in reporting and missing labels complicate that comparison. [Cell size affects rankings](docs/ml/AREA_AUDIT.md), and I could not verify [which climate data were available on each forecast date](forecasting_code/specification/predictor_availability_audit.md).

## How I built and tested the pipeline

I used **GeoPandas and Shapely** to combine overlapping WUI polygons before estimating exposure, **Rasterio and rioxarray** to align raster inputs, and **Dask** to parallelize the final composite. I built the dashboard with Folium and Leaflet so optional layers load on demand. [View the dashboard source](docs/)

In a [matched local benchmark](evidence/step4_report.txt), four Dask workers reduced median raster computation and export time from **38.71 to 17.67 seconds** (a 2.19× speedup), using 1.86× the peak memory. All 96 output comparisons passed. The benchmark covers this processing stage only and predates the latest wildfire filter.

[Raster implementation](src/wui/hpc.py) · [Grid and export tests](scripts/verify_hpc.py) · [Forecasting implementation](forecasting_code/reference/experiment.py) · [Coverage diagnostics](outputs/tables/hazard_coverage.csv)

## Review and reproduce

You can explore the map, [saved ML results](docs/ml/README.md) and executed notebook without installing software.

**Verify the forecasting result.** From the repository root, run this command with Python 3.10 or later. It uses only the standard library.

```bash
python -I -S forecasting_code/review.py
```

This verifies the [forecasting package](forecasting_code/) and recalculates the comparison from saved annual scores without retraining models. The [12 synthetic tests](forecasting_code/VALIDATION.md) require the [numerical dependencies](forecasting_code/requirements.txt).

**Check the publication workflow.** The [fresh checkout instructions](RELEASE_HANDOFF.md#check-a-fresh-checkout) cover the [publication tests](tests/test_publication.py) and serial comparison checks. They run with Python 3.12 or later without the analytical snapshot or a network connection.

**Reproduction limits.** Reproducing the exposure estimates requires the 27.34 GB v3 snapshot, which is pending public release. See the [setup guide](data/README.md#environment-setup). The [ML viewer](docs/ml/REPRODUCIBILITY.md) displays saved results. The [forecasting package](forecasting_code/REPRODUCIBILITY.md) includes model code and requires separately preserved inputs for retraining.

<details>
<summary>Preview the dashboard locally</summary>

From the repository root, run the following command and open [the local map](http://127.0.0.1:8000/).

```bash
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

Keep `docs/index.html` and `docs/assets/` together. The local server delivers the map layers over HTTP. Esri basemap tiles require internet access. See the [release guide](RELEASE_HANDOFF.md) to verify the site or stage a new run for review.

</details>

<details>
<summary>October 2026 exposure results, coverage and sensitivity checks</summary>

<!-- RELEASE_RESULTS_START -->
Accepted snapshot run: **20261012T180540Z_eb3fdcb7**, completed **2026-10-12 UTC**.
This summary is synchronized from exported tables; new execution results appear later in the notebook.

| County | Estimated residents in mapped WUI | Estimated housing units | Share of county population |
|---|---:|---:|---:|
| Salt Lake | 4,552 | 1,523 | 0.38% |
| Utah | 6,464 | 1,640 | 0.92% |
| Washington | 8,176 | 3,770 | 4.16% |

Washington County has the largest estimated exposed population and the highest share of county residents within mapped WUI. These area-weighted estimates describe mapped WUI overlap, not population within a modeled hazard class.

The study footprint totals **13,927.71 km²**.

| Coverage category | Study area (%) |
|---|---:|
| Confirmed nonburnable (excluded by policy) | 17.10 |
| Missing or unrecognized FBFM40 class | 0.00 |
| Burnable: insufficient NDVI or NDMI observations | 2.59 |
| Burnable: missing another required component | 0.16 |
| Valid modeled burnable land | 80.15 |

County panels are polygon-masked. Nonburnable land and missing observations have separate exclusion categories.

Sensitivity uses **13,591** modeled sample pixels.

- Equal weights: **85.27%** class agreement; top-quintile Jaccard **0.631**.
- Half history influence, renormalized: **88.14%** class agreement; top-quintile Jaccard **0.867**.

These comparisons assess stability under assumed weights.

Historical selection retained **20,853 recorded wildfires** in the density rectangle, including **4,689 inside the county polygons**. Prescribed fires are excluded.

This complete snapshot run took **24.1 minutes**, measured from configuration through input verification, processing, and snapshot-inventory finalization. This single functional-validation timing is separate from the retained composite benchmark.

<!-- RELEASE_RESULTS_END -->

</details>

## Sources and attribution

[Exposure data sources](data/README.md#retained-inputs) · [Wildfire and climate sources](docs/ml/SOURCES.md) · [Data attribution](docs/ml/DATA_LICENSE.md)

**Adam Valentino** · Original code and documentation are available under the [MIT License](LICENSE). Third-party data retain their providers’ terms.
