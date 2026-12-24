# Monitoring CLI

Veridrift runs one independent monitoring cycle per invocation. It captures HTTP metadata and a raw-response hash, validates declared source contracts, and writes a semantic dataset version into SQLite only when that source's checks pass. A failed response is recorded without replacing the last trusted version.

## Run with the bundled public feeds

```sh
python -m veridrift --config examples/public-feeds.json
```

Run again later with the same database to compare versions. Inspect `reports/index.html` and `reports/latest.json`. Add `--strict` to return a nonzero exit code when any check fails or is inconclusive. By default the program returns a report even if an upstream source is unavailable.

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

Changing a source contract starts a new comparison sequence; the contract digest is retained in evidence. The same content can share a version. A record removed from a rolling feed is not automatically missing or erroneous; records added and removed are reported separately from actual contract violations. Reconciliation checks are batch-level evidence and do not retroactively mark an individually valid snapshot invalid.

## Storage and security

Normalized records and version membership are stored with SHA-256 identity and reconstruction possible through `Store.records()`. Envelope-only changes and row ordering do not create semantic versions. A raw SHA-256 is stored, not raw bytes. Failed captures retain error details. The retention policy keeps the latest 120 runs per source by default; versions no longer referenced are garbage-collected. SQLite retains allocated pages for reuse; physical file size need not shrink after deletion. Do not share the database or evidence if your custom source contains private information or credentials.

This is an early single-operator monitor: run one cycle at a time against one database. No service-level or delivery guarantee, distributed locking, query API, automatic retry, security-hardened multi-tenant service, or validated learned classifier is included. A local scheduler can invoke the CLI periodically. The included research benchmarks explore statistical suspicion separately, and alerts do not prove upstream faults.
