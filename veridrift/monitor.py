"""Bounded HTTP polling, validation and report construction."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .contracts import reconcile, url_for, validate
from .storage import changes, hash_bytes, hash_json

AGENT = "Veridrift/0.1 (https://github.com/sharmadivit20-blip/veridrift)"


def fetch(url, max_bytes):
    if urlsplit(url).scheme not in ("http", "https"):
        raise ValueError("only HTTP(S) sources are supported")
    request = Request(url, headers={"User-Agent": AGENT, "Accept": "application/json,text/csv,*/*"})
    started = time.monotonic()
    with urlopen(request, timeout=25) as response:
        body = response.read(max_bytes + 1)
        if len(body) > max_bytes:
            raise ValueError(f"response exceeds {max_bytes} bytes")
        metadata = {"http_status": response.status, "size_bytes": len(body), "sha256": hash_bytes(body),
                    "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
                    "etag": response.headers.get("ETag"), "last_modified": response.headers.get("Last-Modified")}
        return body, metadata


def run(config, store, *, fetcher=fetch, now=None, pause=0):
    """Process sources independently, without advancing trusted snapshots on failure."""
    fixed_time = now is not None
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        raise ValueError("run timestamp must include a timezone")
    sources = config["sources"]
    names = [s["name"] for s in sources]
    if not names or len(names) != len(set(names)):
        raise ValueError("source names must be nonempty and unique")
    outcomes = []
    available = {}
    for source in sources:
        name = source["name"]
        if not name:
            raise ValueError("empty source name")
        url = url_for(source, now)
        retrieved = now if fixed_time else datetime.now(timezone.utc)
        evidence = {"source": name, "url": url, "retrieved_at_utc": retrieved.isoformat(),
                    "contract": hash_json(source), "status": "pass", "checks": []}
        previous = store.previous(name, evidence["contract"])
        evidence["previous_success_utc"] = previous[1] if previous else None
        records = None
        try:
            body, metadata = fetcher(url, source.get("max_bytes", 2_000_000))
            evidence.update(metadata)
        except (HTTPError, URLError, OSError, ValueError) as exc:
            evidence["status"] = "unavailable"
            evidence["checks"].append({"rule": "fetch", "detail": str(exc)})
            if isinstance(exc, HTTPError):
                evidence["http_status"] = exc.code
        else:
            try:
                records, problems, latest = validate(source, body, now)
                evidence["record_count"] = len(records)
                evidence["latest_data_utc"] = latest
                evidence["checks"].extend(problems)
                if problems:
                    evidence["status"] = "violation"
                else:
                    if previous:
                        before = store.records(name, previous[0])
                        evidence["changes"] = changes(before, records)
                    else:
                        evidence["changes"] = None
                    available[name] = records
            except (ValueError, KeyError, OverflowError, TypeError, OSError) as exc:
                evidence["status"] = "violation"
                evidence["checks"].append({"rule": "parse_or_identity", "detail": str(exc)})
        outcomes.append(store.commit_run(evidence, records))
        if pause:
            time.sleep(pause)
    reconciliation = [reconcile(rule, available) for rule in config.get("reconciliation", [])]
    store.prune(config.get("retain_runs", 120))
    return {"generated_at_utc": now.isoformat(), "sources": outcomes, "reconciliation": reconciliation}
