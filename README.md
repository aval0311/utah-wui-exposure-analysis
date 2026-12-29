# Utah Wildfire Exposure Analysis

**[Explore the interactive map](https://aval0311.github.io/utah-wui-exposure-analysis/)** · [Read the analysis notebook](notebooks/utah_wui_exposure_analysis.ipynb) · [See the forecasting results](https://aval0311.github.io/utah-wui-exposure-analysis/forecasting/)

I built a Python pipeline to estimate how many people and homes fall within Utah’s mapped high-risk wildland–urban interface (WUI), where development meets or mixes with wildland vegetation.

Across Salt Lake, Utah and Washington counties, I estimated **19,192 residents and 6,933 housing units** within the mapped WUI. Washington County had the highest estimated share of residents in the WUI at **4.16%**, compared with 0.92% in Utah County and 0.38% in Salt Lake County.

![Washington County leads the three counties in estimated residents, housing units and share of residents within the mapped WUI.](images/county_exposure.png)

*I allocated population and housing estimates by the share of each Census block group that overlaps the WUI. This assumes an even distribution within each block group. The method cannot locate individual homes.* [View the county estimates](outputs/tables/county_exposure.csv)

## What the map shows

- **Community exposure.** Select a block group to see the percentage of its area within the WUI and the estimated number of residents and housing units in that overlap.
- **Critical facilities.** Of 1,823 [facility records](outputs/tables/facility_proximity.csv), 27 fell inside the WUI and another 178 were within one mile. Distances are straight-line measurements to mapped WUI within the study area.
- **Relative wildfire hazard.** I combined fuels, vegetation dryness, slope, aspect, historical wildfire occurrence and human activity on a 30 m grid. This [screening index](images/hazard_overview.png) is separate from the mapped WUI boundaries. It does not estimate a property’s probability of burning.

The map opens on Salt Lake and Utah counties. To explore Washington County, use the folded-map icon and select **Washington County**.

## Can past records help predict wildfire occurrence?

I tested two questions using historical records from 2001–2021. For each of 997 county-clipped grid cells, I estimated the annual probability of at least one **recorded wildfire discovery**. The cells include land outside the WUI.

| Question | Result from 2013–2021 |
| --- | --- |
| [How well did the models generalize to held-out areas?](https://aval0311.github.io/utah-wui-exposure-analysis/ml/) | Calibrated XGBoost reduced mean annual probability error (Brier score) by about 1% relative to the past training rate. Raw XGBoost captured slightly more positives in the highest-ranked 10% of cells. |
| [Could terrain and climate beat a location’s own fire history?](https://aval0311.github.io/utah-wui-exposure-analysis/forecasting/) | Smoothed cell history beat the primary calibrated logistic model in **all nine years**. The model’s mean annual Brier score was 4.91% higher, so I retained the historical baseline. |

The [interactive timeline](https://aval0311.github.io/utah-wui-exposure-analysis/history/) compares predictions with recorded fires. Across the three counties, calibrated XGBoost overpredicted in eight years. In 2020 the model expected about 74 cells with a recorded fire. The observed count was 112. Changes in reporting and missing labels complicate that comparison.

These retrospective studies used different validation designs. Cell size affects rankings, and the exact climate data available at each historical forecast date are unverified. See the [area analysis](docs/ml/AREA_AUDIT.md) and [predictor availability review](forecasting_code/specification/predictor_availability_audit.md).

## How I built and tested the pipeline

I used **GeoPandas and Shapely** to combine overlapping WUI polygons before estimating exposure, **Rasterio and rioxarray** to align raster inputs, and **Dask** to parallelize the final composite. The [dashboard](docs/) uses Folium and Leaflet to display the results and load optional layers on demand.

In a [matched local benchmark](evidence/step4_report.txt), four Dask workers reduced median raster computation and export time from **38.71 to 17.67 seconds** (a 2.19× speedup), using 1.86× the peak memory. All 96 output comparisons passed. The benchmark covers this processing stage only and predates the latest wildfire filter.

[Raster implementation](src/wui/hpc.py) · [Grid and export tests](scripts/verify_hpc.py) · [Forecasting code](forecasting_code/) · [Coverage diagnostics](outputs/tables/hazard_coverage.csv)

## Review and reproduce

The map, [saved ML results](docs/ml/README.md) and executed notebook are available without installing software. From the repository root, run this check with Python 3.10 or later and the standard library.

```bash
python -I -S forecasting_code/review.py
```

It verifies the forecast package and recalculates the headline comparison from annual scores. The [12 synthetic tests](forecasting_code/VALIDATION.md) require the [numerical dependencies](forecasting_code/requirements.txt).

To reproduce the exposure estimates, follow the [environment and data setup guide](data/README.md#environment-setup). The separate 27 GB snapshot is pending public release. The [ML viewer](docs/ml/REPRODUCIBILITY.md) displays saved evidence without the original training pipeline. The [forecasting package](forecasting_code/REPRODUCIBILITY.md) includes model code but requires separately preserved inputs for retraining.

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
