"""Bounded HTTP polling, validation and report construction."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

from .contracts import reconcile, url_for, validate
from .storage import changes, hash_bytes, hash_json
from .detection import diagnose_group, evaluate_daily

AGENT = "Veridrift/0.2 (https://github.com/sharmadivit20-blip/veridrift)"


def fetch_once(url, max_bytes):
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


def fetch(url, max_bytes, *, attempt=fetch_once, sleep=time.sleep):
    """Retry transient transport errors at most twice; never retry invalid content."""
    for index in range(3):
        try:
            body, metadata = attempt(url, max_bytes)
            return body, {**metadata, "attempts": index + 1}
        except (URLError, OSError) as exc:
            if isinstance(exc, HTTPError):
                retryable = exc.code in (408, 429) or 500 <= exc.code < 600
                exc.close()
            else:
                retryable = True
            if not retryable or index == 2:
                exc.attempts = index + 1
                raise
            sleep(0.5 * (2 ** index))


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
            evidence["attempts"] = getattr(exc, "attempts", 1)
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
        if source.get("adaptive"):
            if evidence["status"] != "pass":
                evidence["adaptive"] = {"status": "inconclusive", "reason": "source contract did not pass"}
            else:
                try:
                    evidence["adaptive"] = evaluate_daily(source["adaptive"], records)
                except (ValueError, KeyError, OverflowError, TypeError, OSError) as exc:
                    evidence["adaptive"] = {"status": "inconclusive", "reason": str(exc)}
        outcomes.append(store.commit_run(evidence, records))
        if pause:
            time.sleep(pause)
    reconciliation = []
    scores = {item["source"]: item.get("adaptive", {}) for item in outcomes}
    for rule in config.get("reconciliation", []):
        result = reconcile(rule, available)
        if any(scores.get(name) for name in [rule["total"], *rule["components"]]):
            result["diagnosis"] = diagnose_group(rule, result, scores)
        reconciliation.append(result)
    store.prune(config.get("retain_runs", 120))
    return {"generated_at_utc": now.isoformat(), "sources": outcomes, "reconciliation": reconciliation}
