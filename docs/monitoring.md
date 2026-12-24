# Monitoring CLI

Veridrift runs one independent monitoring cycle per invocation. It captures HTTP metadata and a raw-response hash, validates declared source contracts, and writes a semantic dataset version into SQLite only when that source's checks pass. A failed response is recorded without replacing the last trusted version.

## Run with the bundled public feeds

```sh
python -m veridrift --config examples/public-feeds.json
```

Run again later with the same database to compare versions. Inspect `reports/index.html` and `reports/latest.json`. Add `--strict` to return a nonzero exit code when any check fails, is inconclusive or raises statistical suspicion. By default the program returns a report even if an upstream source is unavailable.

## Configure a source

```json
{
  "sources": [
    {
      "name": "example",
      "url": "https://example.org/data.json",
      "format": "json",
      "records_path": "items",
      "key": "id",
      "fields": {"id": "string", "amount": "number"},
      "nonnegative_fields": ["amount"],
      "min_rows": 1,
      "max_bytes": 2000000
    }
  ]
}
```

Only use URLs you trust. Configurations are operator-authored, not accepted from untrusted web users. JSON fields use dotted object paths (literal dots in keys are not supported); CSV uses a header row and declared integer/number/boolean fields are converted before validation. Supported field requirements: string, integer, number, boolean, object, array. Null is not accepted for required fields. Keys must be unique nonempty strings or integers; use stable keys.

Optional source checks:

- `expected_rows` and `min_rows`: counts.
- `count_path`: compare the envelope's declared count with actual records.
- `freshness`: timestamp path, format (`iso`, `unix_ms` or a Python strptime format), `max_age_seconds`, and optional `scope: "envelope"`. Record scope uses maximum record timestamp. ISO timestamps require an explicit offset.
- `window_days`, `lag_days`: substitute `{start}` and `{end}` with YYYYMMDD00 UTC date strings; optionally use `daily_coverage` (path and format) to verify exact expected dates.
- `reconciliation` (top level): named sum of numeric components against a total, matched by identical keys. A missing or unsuccessful source is inconclusive, not a passing check. All components should have consistent time windows and definitions.

- `adaptive`: optional statistical suspicion for a nonnegative daily measurement, using `field`, `time_path`, `format` and a positive calibrated `threshold`. Use at least 57 consecutive daily observations. The eight same weekdays preceding the latest observation supply the reference. Do not reuse the Wikimedia threshold on unrelated data without calibration.

Changing a source contract starts a new comparison sequence; the contract digest is retained in evidence. The same content can share a version. A record removed from a rolling feed is not automatically missing or erroneous; records added and removed are reported separately from actual contract violations. Reconciliation checks are batch-level evidence and do not retroactively mark an individually valid snapshot invalid.

## Storage and security

Normalized records and version membership are stored with SHA-256 identity and reconstruction possible through `Store.records()`. Envelope-only changes and row ordering do not create semantic versions. A raw SHA-256 is stored, not raw bytes. Failed captures retain error details. The retention policy keeps the latest 120 runs per source by default plus the last contract-passing run if older; versions no longer referenced are garbage-collected. SQLite retains allocated pages for reuse; physical file size need not shrink after deletion. Do not share the database or evidence if your custom source contains private information or credentials.

This is an early single-operator monitor: run one cycle at a time against one database. Transient transport errors (timeouts, HTTP 408/429/5xx) get up to two retries with short bounded backoff. Permanent HTTP errors are recorded immediately. No service-level or delivery guarantee, distributed locking, query API, security-hardened multi-tenant service, or validated learned classifier is included. A local scheduler can invoke the CLI periodically. Statistical alerts do not prove upstream faults.

## Hosted demonstration

The public workflow uses standard GitHub Actions runners and deploys only the generated HTML and JSON to GitHub Pages. It runs daily at 14:17 UTC, on changes to the monitoring code or configuration, or manually. A separate `monitor-state` branch retains the SQLite state; the database is public, so this workflow must only be used for appropriate public data. USGS snapshots project only selected factual IDs, timestamps, magnitudes and coordinates; the full response is hashed but not committed. Wikimedia Analytics API data is [CC0](https://doc.wikimedia.org/generated-data-platform/aqs/analytics-api/documentation/access-policy.html). Credit USGS for [its data](https://www.usgs.gov/faqs/are-usgs-reportspublications-copyrighted). Never put private sources or credentials in this public workflow.

The optional `store_fields` projection uses dotted paths and must contain the primary key; rules run against the complete response first. Semantic versions cover projected records if configured. The SQLite database limits retained runs, but Git history of the public state branch grows over time. GitHub schedules can be delayed or disabled after prolonged inactivity; the page shows the recorded run timestamp. There is no guaranteed uptime. The published report is a read-only demonstration, not a general-purpose hosted service.

The checked-in `docs/demo/` report is a fixed example from an actual run, not the scheduled status. The live Pages view updates only on successful deployment.
