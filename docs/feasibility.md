# Feasibility report — 2026-12-23

This records the initial feasibility experiments; the subsequent working CLI and deployment are described in [Monitoring CLI](monitoring.md).

## Problem and scope

A downstream consumer may silently receive a changed external dataset: a delayed publication, retrospective revision, missing partition, schema change, or altered units. A legitimate change in the underlying world is not necessarily a data failure. The initial target users are analysts, research groups and smaller data engineering teams consuming versioned public or commercial feeds; user demand is a hypothesis, not validated adoption.

**Differentiation:** explicit record identity, observation time versus retrieval/vintage time, versioned evidence, and optional source-specific reconciliation. Statistical suspicion and contract violations must be labelled separately. We do not claim discovery of a novel anomaly detector or complete diagnosis of upstream causes.

## Existing systems

- [Great Expectations](https://docs.greatexpectations.io/docs/reference/learn/data_quality_use_cases/schema/) validates data using expectations, check results and histories. Excellent for known requirements; snapshot provenance and external release semantics are our initial focus instead of recreating its rules engine.
- [Soda](https://docs.soda.io/) supports checks, contracts, anomalies and orchestration. Veridrift should complement rather than replicate its broad data-quality capabilities.
- [Monte Carlo](https://docs.getmontecarlo.com/docs/pipeline-observability) automatically monitors table freshness, volume and schema in data pipelines; competing on enterprise platform breadth is unrealistic.
- [OpenMetadata](https://docs.open-metadata.org/v2.1.x/how-to-guides/data-quality-observability/quality) has metadata, tests and observability; [Evidently](https://docs.evidentlyai.com/introduction) has drift and data evaluation. Neither absence of a feature nor superiority is implied by this narrow documentation review.
- [AVH (Tu et al., KDD 2023)](https://arxiv.org/abs/2306.02421) directly addresses automated validation using history and stronger formal methods than this prototype. [Rabanser et al., NeurIPS 2019](https://proceedings.neurips.cc/paper/2019/hash/846c260d715e5b854ffad5f70a516c88-Abstract.html) benchmarks shift methods. Historical context, two-sample testing, robust statistics, content hashing and temporal storage are established ideas.

Project name: Veridrift. Verify package availability before publication.

## Actual inputs

1. [Philadelphia Fed real-time data archive](https://www.philadelphiafed.org/surveys-and-data/real-time-data-research/real-time-data-set-for-macroeconomists): EMPLOY monthly vintage workbook, retrieved via manifest URL. BLS payroll revisions are expected, including [annual benchmark adjustments](https://www.bls.gov/web/empsit/cesbmart.htm). Archive includes real past vintages; a vintage is not necessarily a certified incident-free source.
2. [Wikimedia pageview API](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/reference/page-views.html): four English Wikipedia daily series in 2025 and two recent all-access captures. The public pageview data is made available under CC0 according to [Wikimedia's access policy](https://wikitech.wikimedia.org/wiki/Analytics/Data_Lake/Traffic/Pageviews).
3. [USGS earthquake GeoJSON feeds](https://earthquake.usgs.gov/earthquakes/feed/v1.0/geojson.php): two real requests about two minutes apart to the magnitude 2.5+ daily rolling feed. Records may legitimately expire from rolling windows.

All requests succeeded at the recorded times. Raw payloads stay local; redistribution rights for the Fed workbook have not been cleared. The manifest records URL, UTC retrieval time, HTTP status, size and hash. The archive may be revised upstream; exact old bytes are not shipped. No verified upstream incident labels were collected.

## Experiment 1: Payroll vintage revisions

Compare previous and current vintages by month, only observations within the last 60 months. Delta in basis points = 10,000 × (current - previous) / previous. Missing matched historical records trigger a separate check. Use 192 training releases (2000–2015), 48 calibration releases (2016–2019), 72 evaluation releases (2020–2025). Scales use the 90th percentile of historical per-release maxima within age/calendar groups, floored at 0.5 bp. Set thresholds on calibration release maxima using corrected empirical upper quantiles (nominal alpha 0.05; no guarantee under dependence or regime shift).

Evaluation: 72 unchanged historical releases, plus 3,456 injected variants (four fault types, three magnitudes at 2/10/50 bp, four seeded draws per combination and release). Positive samples are controlled perturbations, not real incidents. Variants from the same release are dependent.

| Detector | Reference alerts / 72 | Injected alerts / 3456 | Newly alerted / originally clear injections |
|---|---:|---:|---:|
| Any revision | 71 | 3456 | 48/48 |
| Global maximum | 9 | 1527 | 1109/3024 |
| Calendar maximum | 23 | 2503 | 1444/2352 |
| Age maximum | 6 | 1077 | 792/3168 |
| Age + calendar | 28 | 3182 | 1865/2112 |
| Neighbor contrast (exploratory) | 28 | 2212 | 902/2112 |
| Age + neighbor contrast (exploratory) | 6 | 1350 | 1063/3168 |

Neighbor contrast subtracts the median of nearby historical observation-month revisions within the same release. It was added after inspecting initial evaluation results, so its reported result is exploratory, not independent confirmation. The combined age/calendar method increases both detection and alert burden; do not claim improvement at comparable false-alarm rates. Age + neighbor contrast merits a fresh evaluation; matched alert-rate comparisons and independent incidents are needed. Threshold floor sensitivity is recorded in JSON.

71 of 72 releases contained genuine revisions, and 2020–2024 February releases had changes in all 59 matched observations. These are observed changes, not known failures.

## Experiment 2: Aggregate reconciliation

2025 daily pageviews: total = desktop + mobile app + mobile web exactly on all 365 days. A weekday-matched rolling median/MAD on log1p counts, aggregated across four series by max, is the statistical baseline. The first 56 days warm up, 126 calibrate, 183 evaluate. The historical relationship was discovered on this dataset; it is not an independently established universal law.

| Scenario | Statistical alerts / 183 | Reconciliation alerts / 183 |
|---|---:|---:|
| Unmodified reference | 10 | 0 |
| 1% desktop-only loss | 10 | 183 |
| 5% desktop-only loss | 10 | 183 |
| 20% desktop-only loss | 89 | 183 |
| 1% coherent shift | 10 | 0 |
| 5% coherent shift | 28 | 0 |
| 20% coherent shift | 181 | 0 |

The reconciliation check catches single-partition perturbations by construction; it cannot detect consistent errors affecting all partitions. Coherent synthetic shifts are ambiguous rather than labelled real-world changes. Streams share an upstream provider, so this is not independent corroboration. In production, synchronize release timestamps and validate partition definitions.

## Experiment 3: Version storage

SQLite stores capture provenance separately from normalized snapshots. Canonical JSON record hashes and sorted key-to-hash mappings identify a semantic version independent of response row order and outer metadata. Captures reference versions; version memberships reference deduplicated record bodies. Each ingest is transactional and a replay with the same identity is idempotent; conflicting content is rejected. Reconstructing normalized records does not reconstruct the original raw HTTP envelope.

Actual live captures: USGS had 51 matched records, one revised, no new or removed IDs; Wikimedia had 14 unchanged records. Four captures produced three semantic versions and 66 distinct record bodies. These are observations, not incident classifications. The prototype verifies reconstructed JSON against source-normalized records.

## Architecture decision and next steps

A batch CLI + SQLite is preferable initially over microservices, a queue, a managed warehouse or an always-on API. It makes capture, diff, scoring and evidence storage directly testable; local scheduling can run without a cloud account. SQLite currently materializes memberships for each version, so growth is O(records × versions) even when record bodies deduplicate. Assess delta/checkpoint strategies only once measured.

A public demo can eventually use scheduled GitHub Actions standard Linux runners (free for public repositories per [billing docs](https://docs.github.com/en/actions/concepts/billing-and-usage)) and static GitHub Pages ([limits](https://docs.github.com/en/pages/getting-started-with-github-pages/github-pages-limits): 1 GB site and soft 100 GB/month bandwidth). No paid runners/artifacts, server or billing account planned. Scheduling is best effort; design for missed runs and health timestamps. No scheduled monitoring or demo is deployed yet.

Priority: build structured source contracts and a generic adapter; atomic evidence capture with failure states; bounded retention; static incident report with previous/current values, rule rationale, timestamps and identifiers; realistic fault model and independently observed incident catalogue. Benchmark a fixed alert budget across additional datasets, compare simple robust thresholds and change-point methods; only introduce multivariate drift if needed. Track sensitivity, false-alert burden, latency (polling interval plus processing), resource consumption, and recovery. Current results measure alert behavior and a single runtime, not scalability, availability, detection latency or confirmed accuracy.

Development assistance was used for the prototype; maintainers should reproduce results, review the code and defend decisions before presenting it as independent work.
