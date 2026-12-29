# Reviewing an ML presentation release

The [hosted case study](https://aval0311.github.io/utah-wui-exposure-analysis/ml/) and the [standalone release](https://github.com/aval0311/utah-wui-exposure-analysis/releases/tag/ml-v1.0.0) share the same saved analysis. Each has its own HTML page and file inventory.

## Prepare a review

1. Use the [reproduction guide](REPRODUCIBILITY.md) to build both targets outside the checkout. Keep the versioned ZIP, tag and historical checksums unchanged.
2. Run `python -B -m unittest discover -s tests -p "test*publication*.py" -v` from the repository root. The tests include missing or altered inputs, incorrect targets and repeated builds.
3. Verify each stage with `--verify-stage`. Inspect all nine maps, captions, tables, downloads and keyboard navigation. On the hosted copy, check the project summary, release reference and navigation to the dashboard, timeline and forecasting study.
4. Review the proposed source and output differences on a branch. A failed checksum needs investigation. The builder has no option to rewrite its reference manifests. Any intentional hosted change requires a separate review of the affected files and their recorded sizes and hashes.
5. Keep the review folders outside Git. After approval, publish only the reviewed changes through the repository's normal review process. Check the deployed site separately.

## Build inputs

The repository builder uses the shared renderer in `scripts/ml_presentation/render.py`. For the offline target it combines shared evidence with the original text files preserved in `evidence/history/ml-v1.0.0/`. The resulting package includes the original viewer and verification manifest. For the hosted target it uses this folder's documentation and the header template in `scripts/ml_presentation/`.

The [original release checks](RELEASE_VALIDATION.md) describe the historical package. Rebuilding the presentation does not retrain a model, generate predictions or establish new analytical performance.
