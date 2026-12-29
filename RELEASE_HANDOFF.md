# Review a WUI publication

The notebook exports a standalone dashboard for one analytical run. The hosted
dashboard uses a separate HTML page, JavaScript, CSS, a hazard raster and ten
map layers. A new run does not rebuild those layers. Never copy its HTML over
[the hosted dashboard](docs/index.html).

## Check a fresh checkout

Run these commands from the repository root with Python 3.12 or later. The
publication checks use the standard library. They need neither the analytical
snapshot nor a network connection.

```sh
python -B -m unittest discover -s tests -p test_publication.py -v
python -m http.server 8000 --bind 127.0.0.1 --directory docs
```

The tests use public tables, figures and metadata with a small stand-in for the
standalone HTML. Visit [the local dashboard](http://127.0.0.1:8000/) over HTTP.
Opening the HTML file directly can prevent layers from loading. The browser needs
internet access for the basemap.

## Stage a completed run

Use a separate data workspace. The exporter reads the notebook's completed v3
outputs from `WORKSPACE/outputs/publication/RUN_ID/`. Replace the example paths
below. Choose a **new** review folder outside both the repository and the workspace.
Its parent must already exist.

```sh
python scripts/export_publication.py ../workspace --dry-run
python scripts/export_publication.py ../workspace --run ../workspace/outputs/publication/RUN_ID --stage ../wui-review
python scripts/export_publication.py ../workspace --run ../workspace/outputs/publication/RUN_ID --verify-stage ../wui-review
```

With no action the exporter runs a dry run. With no `--run` it chooses the latest
passing run by directory name. Pin the run for repeatable comparisons. Once a
run is selected, a failed check stops the export. An invalid manifest encountered
during discovery also stops the search.

The exporter validates the run, the README markers, the notebook summary cell
and the reviewed site before writing. It reads back every file in a temporary
directory before renaming that directory to the requested path. Verification
rebuilds the proposal in memory and detects missing, unexpected or changed files.
There is no in-place update or deployment command.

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
