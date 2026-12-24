# Veridrift

Veridrift is an early-stage open-source project investigating reliability monitoring for evolving external datasets. Its focus is on reconstructing what changed, separating routine revisions from suspicious changes, and producing evidence a data consumer can inspect.

**Status:** early working monitoring CLI and feasibility research, not a production service. The project has no generative AI runtime or paid API dependencies.

[View the live monitoring demonstration](https://sharmadivit20-blip.github.io/veridrift/) · [Monitoring workflow runs](https://github.com/sharmadivit20-blip/veridrift/actions/workflows/monitor-public.yml)

The public demonstration checks five live feeds daily and publishes an evidence report. The schedule is best-effort; the report displays its last execution timestamp.

## Monitor live sources

Requires Python 3.11+; no third-party runtime dependencies.

```sh
python -m veridrift --config examples/public-feeds.json
```

Run again later against the same database. Open `reports/index.html` for the status report; `reports/latest.json` contains machine-readable evidence. The [monitoring guide](docs/monitoring.md) describes custom JSON/CSV feeds, checks, configuration and limitations.

## What works today

- Monitors configurable JSON/CSV feeds, validates keys, schema, coverage and freshness, and cross-checks aligned aggregate partitions.
- Fetches bounded HTTP responses from real public data sources with provenance and SHA-256 hashes.
- Compares keyed records across snapshots, distinguishing appends, revisions and records no longer present.
- Stores normalized JSON record versions in SQLite and reconstructs them.
- Replays monthly US payroll vintages and compares seven revision detectors with a chronological split and seeded fault injection.
- Examines a Wikimedia aggregate/partition consistency relationship and compares it against a robust seasonal statistical baseline.

See the [feasibility notes](docs/feasibility.md), [capture manifest](experiments/results/capture_manifest.json), [benchmark output](experiments/results/benchmark.json) and [snapshot test](experiments/results/snapshot_results.json). These are experiments, not evidence of production accuracy.

## Run the experiments

Requires Python 3.11 or newer; tested with Python 3.12. No third-party dependencies.

```sh
python -m unittest discover -s tests -v
python -m experiments.collect --archive --history --live --label a
# Capture again later to observe actual changes.
python -m experiments.collect --live --label b
python -m experiments.prototype
python -m experiments.version_store
```

The scripts write local data and replay results to `experiments/cache/` (ignored by Git). Committed results describe the original captures. The upstream archive can change and live responses will change; exact bitwise reproduction requires the originally captured input bytes, which are not redistributed here. Verify archive hashes against the reference manifest before comparing runs.

## Next development priorities

Compare statistical detectors at a fixed alert budget, strengthen process recovery and measure storage growth. Improve autonomous monitoring recovery and validate real incidents independently before making production claims.

This project is in active exploration. Contributions to reproducible datasets, baseline comparisons, fault models and tests are welcome; open an issue before making major architectural changes.

Code is licensed under Apache-2.0. Source data retains its own terms; this repository does not license third-party data.
