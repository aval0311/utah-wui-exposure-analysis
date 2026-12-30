# Review a WUI publication

Use this guide to check the published Utah wildfire exposure analysis or
review a new notebook run before publication. You can run the first checks
with Python alone. Reproducing the analysis requires the [v3 data snapshot](data/README.md),
which is pending public release.

| Task | Where to start |
| --- | --- |
| Run the tests or preview the site locally | [Check a fresh checkout](#check-a-fresh-checkout) |
| Check the analytical environment and inputs | [Verify a v3 snapshot](#verify-a-v3-snapshot) |
| Determine how a run compares with the accepted results | [Identify the run](#identify-the-run) |
| Compare the parallel and serial raster outputs | [Check serial and Dask agreement](#check-serial-and-dask-agreement) |
| Prepare a review copy outside the repository | [Stage a completed run](#stage-a-completed-run) |
| Test the map layers and browser controls | [Verify the dashboard](#verify-the-dashboard) |
| Review the proposed changes before merging | [Review the proposal](#review-the-proposal) |

The [live dashboard](https://aval0311.github.io/utah-wui-exposure-analysis/)
loads ten map layers and a hazard raster using separate HTML, JavaScript and
CSS files. The notebook exports a standalone dashboard for one run. It does
not rebuild the hosted layers. **Never overwrite the [hosted HTML source](docs/index.html)
with the notebook export.**

## Check a fresh checkout

Run both test suites from the repository root with Python 3.12 or later.
They use the standard library, public tables, figures, metadata and a small
stand-in for the standalone HTML. They run offline without the analytical snapshot.

```sh
python -B -m unittest discover -s tests -p "test*publication*.py" -v
python -B -m unittest discover -s tests -p test_serial_equivalence.py -v
```

### Optional local preview

Start a local server from the repository root after the tests finish.

```sh
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

Open the [local dashboard](http://127.0.0.1:8000/) in your browser.
Opening the HTML file directly can prevent layers from loading. The basemap
requires internet access. Press **Ctrl+C** in the terminal to stop the server.

## Verify a v3 snapshot

Use Python 3.14.7 from [environment.yml](environment.yml) for the scientific
checks. The recipe fingerprint depends on Python's syntax tree representation.
The publication checks above are independent of the scientific environment.

```sh
python -B scripts/check_snapshot.py --coordinates-only
python -B -m unittest discover -s tests -p test_coordinate_preflight.py -v
python -B -m unittest discover -s tests -p test_snapshot_integrity.py -v
python -B scripts/verify_snapshot_policy.py
```

The [coordinate check](data/README.md#coordinate-checks) runs without the
archive. Confirm the ten historical controls and separate Washington check pass.
The notebook repeats the check before workspace writes. On a successful start,
the new run folder contains `coordinate_preflight.json` with the observed
operations, library versions and control counts. Keep this local record with
the run. It describes startup conditions and cannot certify later layer results.

The tests also check the repository inventory and exercise failures with small
fixtures. To verify the actual data, use the [snapshot guide](data/README.md)
and run `python -B scripts/check_snapshot.py ../workspace` on the extracted
v3 archive. The checker and notebook compare the workspace to the reviewed
[release inventory](data/snapshot_manifest.json), including 526 source files
and 541 derived files. Keep the archive intact and work in a separate copy.

A normal snapshot run checks the complete file list, sizes, hashes and recipe.
With `REBUILD_DERIVED=True`, source checks remain mandatory. Missing or changed
derived products must be regenerated before the run can finish. A rebuild can
use an edited recipe and requires independent review. Snapshot execution
preserves the starting manifest and writes `working_snapshot_manifest.json`
inside the new run directory. This local record can contain workspace paths.
Keep it outside the public package. A refresh creates a candidate inventory
for review in its own workspace. It cannot redefine the published v3 baseline.

## Identify the run

The [exporter](scripts/export_publication.py) checks the selected execution
against the [reviewed v3 inventory](data/snapshot_manifest.json). Passing
analytical QA makes a run eligible for review. Only the original run
`20261012T180540Z_eb3fdcb7` can reproduce the accepted summary. It predates
run identity records. The exporter checks its original manifest, tables,
figures and evidence, allowing for Git line endings and portable CSV paths.

| Classification | Evidence | Review action |
|---|---|---|
| Accepted | Historical run ID and matching reviewed evidence | Retain the original summary |
| Reproduction | New snapshot run with the v3 recipe, settings, model and full inventory | Compare results with v3 |
| Verification | Rebuilt derivatives using the v3 method and verified sources | Check regenerated results for equivalence |
| Candidate | Refreshed data or a rebuild with a revised method | Review inputs, methods and results separately |

Keep `run_identity.json`, `coordinate_preflight.json`,
`working_snapshot_manifest.json` and any `starting_snapshot_manifest.json`
in the run directory. These private records distinguish the inputs at startup
from the completed inventory. For a refresh the starting inventory may be
absent or describe a previous acquisition. A changed recipe cannot establish
which transformations ran from the startup check alone. Its vector method
is recorded as unverified. The standalone vector helper is not active in v3.

Missing or inconsistent records stop review. Earlier experimental runs
without these records stay outside the release process. Do not retrofit
an identity or reuse the historical run ID. Use a fresh execution if needed.

## Check serial and Dask agreement

Use the analytical environment and select a completed Dask run with its
original inputs and rasters still available.

```sh
python -B scripts/verify_current_equivalence.py ../workspace --run ../workspace/outputs/publication/RUN_ID
```

After input validation the comparison creates `serial_equivalence/` under
the selected run. Check `result.json` there for the run ID, evidence hashes
and comparison status. A mismatch returns an error and preserves the local
failure record. The command refuses to overwrite an existing comparison.
The [published comparison](evidence/current_serial_dask_equivalence.json)
remains tied to the historical run.

## Stage a completed run

Use a separate data workspace. The exporter reads completed notebook runs
from `WORKSPACE/outputs/publication/RUN_ID/`. Replace the example paths and
use the **same run ID in all three commands** so the dry run checks the exact
run you stage and verify. Choose a **new** review folder outside both the
repository and the workspace. Its parent must already exist.

```sh
python scripts/export_publication.py ../workspace --run ../workspace/outputs/publication/RUN_ID --dry-run
python scripts/export_publication.py ../workspace --run ../workspace/outputs/publication/RUN_ID --stage ../wui-review
python scripts/export_publication.py ../workspace --run ../workspace/outputs/publication/RUN_ID --verify-stage ../wui-review
```

The exporter defaults to a dry run. If you omit `--run`, it searches newest
first and selects the first run that passes analytical QA. It reports each
run it skips because QA failed.
A missing manifest in a run directory, an invalid record or a failed check
on the selected run stops the export. The ML viewer, builder and site exporter
also check the hosted release metadata and the 50 expected ML files.

For a new run, inspect the classification in `review.json`, the proposed
summary and `evidence/proposed_*.json`. The notebook keeps its original
`accepted_run` and adds `proposed_run` to the review copy. The saved outputs
remain those of the original notebook. Every new run requires dashboard
reconciliation, even if its totals match. Never copy a proposal over the
accepted release.

The exporter validates the run, the README markers, the notebook summary cell
and the reviewed site before writing. It reads back every file in a temporary
directory before renaming that directory to the requested path. Verification
rebuilds the proposal in memory and detects missing, unexpected or changed files.
There is no in-place update or deployment command.

## Verify the dashboard

The publication exporter and hosted ML build check the reviewed site in the
checkout. The [dashboard inventory](evidence/dashboard_inventory.json) ties the
entry page, loader, stylesheet, hazard image and ten JSON files to a reviewed
run. Web assets must match byte for byte. The two CSV checksums normalize
Windows line endings to LF. The offline ML build stays independent of the site.

The standard checks also validate layer controls, coordinate order, polygon
rings, IDs, exposure classes and marker details. Block group results must agree
with county totals. The area comparison allows 0.005 km² per rounded exposed
block group and another 0.005 km² for the county total. Facility counts must
agree in every proximity band for each type. Displayed distances are rounded.

If the proposed run ID or either source table changes, the exporter marks
`dashboard_reconciliation.required` in `review.json`. The proposal remains
available for comparison. Both checks below stop on a flagged review copy.
Compare the new analysis with the reference map and rebuild affected layers
separately. Review the new site, counts, colors, overlay and table hashes
together before updating the inventory on a branch. Repeating the checks with
an updated inventory alone cannot establish that the map represents a new run.

After verifying a stage, run both independent checks against the same copy.
Omit `--site ../wui-review/docs` to test the checkout instead.

```sh
python -B scripts/verify_dashboard_geography.py --site ../wui-review/docs
python -B -m unittest discover -s tests -p test_dashboard_geography.py -v
node scripts/verify_dashboard_browser.cjs --site ../wui-review/docs
```

- The geography check uses Shapely 2 from the analytical environment. It checks
  topology, county placement, positive-area WUI intersections and each
  facility's county, block group and WUI status. It reports boundary differences
  when a polygon extends over an outline but each part's interior sample falls
  within the stated county or counties. Review shared locations against source
  records before changing counts. This check does not recompute distances.
  The [GitHub Actions workflow](.github/workflows/ci.yml) requires at least
  four geography tests with no skips, then checks the layers in `docs/`.
  Its [pinned wheels](.github/requirements-geography.txt) target Python 3.12
  on Linux x86-64. Use the project environment for local verification.
- The browser check uses Node.js and Playwright. To match CI, use Node.js
  24.24.0 and run the following setup once from the repository root before
  running the browser command above. Repeat after a lockfile change.

  ```sh
  cd scripts
  npm ci --ignore-scripts
  npx --no-install playwright install chromium
  cd ..
  ```

  On Linux, add `--with-deps` to the install command if system libraries are
  missing. Set `CHROME_PATH` to use an installed Chrome executable instead.
  Set `WUI_BROWSER_ARTIFACT_DIR` to save a screenshot of a failing viewport.
  GitHub Actions retains failure screenshots for seven days.

  The check serves the dashboard on localhost under its GitHub Pages path.
  It checks six window sizes, exposure help text, rendered colors, counts,
  popups, controls and hazard image decoding. It also tests a failed request,
  retry and a layer switched off while loading. External basemap requests are
  deliberately blocked to check the outage message. Check live tiles after
  deployment.

## Review the proposal

The review folder contains selected files for comparison, not a full checkout.
Start with `review.json`. It lists proposed changes, the run mode and engine,
and separate byte counts and SHA-256 hashes for the two dashboard versions.

| Version | What the recorded size covers |
| --- | --- |
| Original v3 run `20261012T180540Z_eb3fdcb7` | The [historical CSV](outputs/dashboard/Utah_WUI_Exposure_Composite_Fire_Hazard_Dashboard_Summary.csv) records 23,187,907 bytes for the standalone HTML. Its original path and hash are in the [run inventory](evidence/current_run_manifest.json). The CSV's dashboard path predates the split site. |
| Split site | `reference_site.bytes` measures only the staged `docs/index.html`. The asset files are separate. The reference copy preserves the reviewed dashboard, ML case study, timeline and forecasting pages. |

1. Compare each proposed file with its counterpart on a review branch. For
   example, `git diff --no-index -- README.md ../wui-review/README.md` returns
   exit code 1 when the files differ. Keep the review folder outside Git.
2. Check the README headline totals, percentages, facility counts and date
   outside the summary markers. Reconcile the notebook's saved execution outputs
   and map layers with the proposed run. If sensitivity was omitted, review the
   prior table and weights together. The exporter never deletes them.
3. Review new files for local paths and private data. Validate the figures,
   tables and run evidence independently. The stage omits existing validation
   reports and never certifies a new execution. Preserve prior evidence until
   the corresponding checks have been repeated.
4. Bring only individually approved changes onto the review branch. Keep any
   site rebuild separate. Check the [package manifests](evidence/README.md#file-checksums)
   and repeat the tests. Review the complete diff in a pull request before merging.
5. After an approved deployment, verify all four pages, county toggles, layer
   loading, opacity, popups, reset, mobile controls and fullscreen on the live site.
   A local review cannot establish that a deployment succeeded.
