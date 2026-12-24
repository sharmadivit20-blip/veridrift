# Veridrift

Veridrift monitors evolving external datasets. It records what changed between successive snapshots, checks declared reliability contracts, and combines statistical evidence with relationships between related feeds. It reports suspicious changes without pretending to know whether the underlying world or the data pipeline changed.

[Live monitoring report](https://sharmadivit20-blip.github.io/veridrift/) · [Workflow history](https://github.com/sharmadivit20-blip/veridrift/actions/workflows/monitor-public.yml) · [Technical report](docs/technical-report.md)

**Version 0.2.0** is a single-operator research and monitoring tool, not a managed enterprise service. The public demo polls five live feeds daily: four Wikimedia pageview series and the USGS earthquake feed. It uses Python's standard library and SQLite, without AI APIs, paid services or third-party runtime dependencies.

## Try it locally

Requires Python 3.11+.

```sh
git clone https://github.com/sharmadivit20-blip/veridrift.git
cd veridrift
python -m veridrift --config examples/public-feeds.json
```

Open `reports/index.html` or inspect `reports/latest.json`. Run again against the same SQLite database to observe changes. Add `--strict` for an exit code of 1 when any check fails, is inconclusive or raises statistical suspicion. See the [monitoring guide](docs/monitoring.md) to configure additional JSON or CSV sources.

## Reliability model

- Validate required fields, unique keys, counts, date coverage, freshness and declared aggregate identities.
- Preserve semantic versions of keyed records, with response hashes, before/after revision evidence and recovery from temporary fetch failures.
- Score the latest daily observation using median and median absolute deviation of the preceding eight matching weekdays.
- Check independent evidence layers: an inconsistent aggregate is separate from a statistical surprise; an unreachable source is separate from both. No attribution is inferred from a score alone.
- Publish JSON and a standalone HTML report; retain the last contract-passing snapshot across outages.

## Reproduce the evaluation

```sh
python -m unittest discover -s tests -v
python -m experiments.holdout
python -m experiments.storage_benchmark
```

The committed [Wikimedia dataset](experiments/data/wikimedia_daily_2025_2026.csv) contains 699 days of four daily series. The threshold is calibrated on 309 days in 2025 and evaluated on 334 later days and 5,010 controlled variants. The offline benchmark reproduces the committed [results](experiments/results/holdout.json), except measured runtime. The archive is retrospective, not a collection of contemporaneous failures. The [technical report](docs/technical-report.md) includes baseline comparisons, genuine documented incident context, and limitations.

Earlier [feasibility research](docs/feasibility.md) includes US payroll vintage replay, an initial Wikimedia experiment and snapshot versioning. To recollect the inputs, run `python -m experiments.collect --archive --history --live --label a`, capture again later with `--live --label b`, then run `python -m experiments.prototype` and `python -m experiments.version_store`. Original input hashes are in the capture manifest; live or retrospectively revised data may differ.

## Project structure

- `veridrift/`: polling, contracts, version storage, detection and reports.
- `examples/`: live feed configuration.
- `experiments/`: reproducible benchmarks, datasets and recorded results.
- `tests/`: offline tests, including exact holdout metric reproduction.
- `docs/`: methodology, operator guide and a fixed captured demo.
- `.github/workflows/`: offline CI and scheduled monitoring.

See [CONTRIBUTING.md](CONTRIBUTING.md) to propose a change. Code is Apache-2.0 licensed. The included daily counts are derived from Wikimedia's [CC0 API data](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html); other sources retain their own terms.
