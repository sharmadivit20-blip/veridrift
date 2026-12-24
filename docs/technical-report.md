# Reliability evidence for evolving external feeds

## Problem and scope

A downstream analyst needs to determine whether a changed number is plausible, incomplete, inconsistent or simply unavailable. Schema validation alone misses valid-format corruptions; anomaly scores can flag real-world events as well as faults. Veridrift combines explicit contracts, keyed snapshot revisions and a causal statistical score with domain-defined identities. The contribution is the evidence integration and reproducible evaluation, not a new statistical estimator or a claim to infer ground truth.

The CLI accepts operator-configured JSON and CSV endpoints, runs one monitoring cycle, persists evidence to SQLite and emits JSON/HTML. The public example is a daily, best-effort GitHub Actions job with a read-only Pages report. It intentionally avoids a persistent web server, hosted database and generative AI. See [operator guide](monitoring.md) and [prior feasibility work](feasibility.md).

## Architecture and assumptions

1. Fetch each endpoint with a bounded response size and retry transient transport errors at most twice.
2. Validate the declared keys, types, counts, date coverage and freshness. Keep the previous contract-passing version if a source fails.
3. Normalize and hash keyed records. Store only distinct record bodies and membership for each semantic snapshot. Report additions, revisions, absent keys and bounded before/after examples.
4. For a configured daily nonnegative series, score its latest observation independently of contract status. A statistical suspicion does not invalidate a contract-passing version.
5. Compare aligned totals and components. A missing component makes reconciliation inconclusive. Evidence distinguishes identity mismatch, statistical suspicion while the identity holds, incomplete evidence and no signal. It cannot prove which source is wrong.
6. Retain recent runs plus the last passing run; publish only public-source evidence. The public state branch retains Git history, which is not bounded by SQLite deletion.

## Statistical method

For a date t, let x_t be the observed count and z_t = log(1 + x_t). From the eight preceding matching weekdays, compute m = median(z_{t-7k}) for k = 1,...,8 and s = max(1.4826 median(|z_{t-7k} - m|), 0.01). The score is |z_t - m| / s. The scale floor avoids division by zero; log transformation makes changes approximately relative at large counts. The report includes the reference dates and raw counts, estimate exp(m)-1, signed residual, scale, score and cutoff. Missing history yields inconclusive evidence.

Two alternatives use the previous 56 daily observations with median/MAD, or the absolute log difference from the previous week. We compare the maximum score over four series as one daily alert opportunity. For each method the threshold is order statistic ceil((n+1)(1-alpha)), n=309, alpha=0.05, evaluated with strict exceedance. This is empirical calibration, not an exchangeability or time-series coverage guarantee. Each method produced 14 alerts on the calibration set. The weekday cutoff is 6.464391678271397 and is fixed in the demo configuration; the historical reference adapts but the cutoff does not.

## Temporal holdout

Four Wikimedia English Wikipedia pageview series (all access, desktop, mobile app, mobile web) cover 2025-01-01 to 2026-11-30. Calibration: 2025-02-26 to 2025-12-31 after warm-up. Holdout: 2026-01-01 to 2026-11-30, 334 days. Cutoffs were defined from 2025 before assessing the additional year. The history for each day is strictly earlier. The archive was captured retrospectively and may include backfills; this is temporal holdout on one provider, not independent labelled incident validation.

| Method | Alerts on 334 unmodified holdout days |
| --- | ---: |
| Previous-week difference | 24 (7.2%) |
| Rolling median/MAD | 27 (8.1%) |
| Weekday median/MAD | 21 (6.3%) |
| Exact aggregate identity | 0 |
| Weekday + identity | 21 (6.3%) |

These are observed alert rates, not measured false positives. No day has been assigned a normal/fault label.

### Controlled faults

For every holdout day, individually decrease each of the three components by 1%, 5% and 20%; separately increase only the total by the same percentages; and decrease all components coherently, adjusting the total. Integer rounding is applied. Each variant changes only the current day; reference history is unchanged. The 5,010 variants reuse 334 dates; they are not independent incidents.

The exact identity detects all 4,008 partition-loss and total-only-spike variants by construction. None of the 1,002 coherent-drop variants break the identity, so statistical evidence matters in that setting.

| Coherent decrease | Variants | Weekday + identity | Rolling MAD | Previous week |
| --- | ---: | ---: | ---: | ---: |
| 1% | 334 | 23 | 34 | 26 |
| 5% | 334 | 83 | 52 | 52 |
| 20% | 334 | 308 | 322 | 334 |

Among 313 reference-clear days for the weekday detector, 6, 66 and 287 become newly alerted at each respective drop size. Results show a sensitivity/alert-burden trade-off, not universal superiority. They measure detection on isolated perturbations at the observation being evaluated, not real-world end-to-end detection latency. The hosted job can flag a failure only when it next runs and the affected data is included.

Run `python -m experiments.holdout` using the committed daily counts to reproduce scores, thresholds and all metrics. [Results and capture evidence](../experiments/results/holdout.json) include source URLs, raw hashes and the derived CSV hash. The file contains CC0 Wikimedia aggregates; raw source responses are not redistributed. Use `--download` for a fresh capture, which may differ.

## Documented incidents and limits of retrospective evidence

A [Wikimedia incident report T435038](https://phabricator.wikimedia.org/T435038) documents August 2026 pageview publication failures affecting the top-page API and dumps; HTTP 404 was reported for several complete dates. Another [report T427171](https://phabricator.wikimedia.org/T427171) documents a May 2026 per-article freshness failure. These are genuine reported upstream issues, but not contemporaneous captures of the four aggregate endpoints used here. The retrospective aggregate archive is complete; it cannot establish whether the live monitor would have detected those incidents. The offline transport and coverage tests verify recovery behavior for the reported failure classes, without claiming actual historical detection.

## Storage and computational cost

A synthetic benchmark changes 1% of records per version over eight versions and retains the final four. Python 3.12.16, Linux x86-64; timings from one execution, not service guarantees.

| Records/version | Median ingestion | Median diff | Reconstruction | Prune | DB bytes before/after |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 100 | 1.44 ms | 0.92 ms | 0.70 ms | 2.83 ms | 266,240 |
| 1,000 | 13.36 ms | 6.62 ms | 4.02 ms | 75.29 ms | 2,256,896 |
| 10,000 | 118.18 ms | 70.70 ms | 27.91 ms | 8,193.88 ms | 22,396,928 |

All reconstructed snapshots matched and SQLite integrity passed. At 10,000 records, 80,000 version-membership rows and 10,700 distinct bodies fell to 40,000 and 10,300 after retention; SQLite reuses pages rather than shrinking the file. The slow pruning at the largest size is a measured limitation. Timing and sizes may differ by environment. Run `python -m experiments.storage_benchmark`; see [recorded measurements](../experiments/results/storage-scale.json).

## Remaining limitations

- Contract and identity checks require domain knowledge: independently captured feeds can legitimately disagree; an identity-preserving fault can escape detection.
- The weekday baseline has eight reference points and can be contaminated by upstream revisions, sustained changes or holiday effects. There is no calibrated causal attribution, multivariate drift model, or labelled false-positive estimate.
- No contemporaneous incident corpus or independent provider holdout is available. Additional real incidents, longer monitoring and multiple providers are needed before stronger empirical claims.
- Runs are sequential, best-effort and single-operator. GitHub schedules can be delayed or stopped. Reports show the last execution timestamp; there is no business-critical service guarantee, dedicated notification delivery or multi-tenant API.
- The storage benchmark establishes behavior at small scales only. Long-running Git history and pruning cost deserve monitoring.

The next substantive research step is collecting retained real incidents in operation, not adding enterprise infrastructure.
