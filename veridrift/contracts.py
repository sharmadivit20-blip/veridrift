"""Decode source responses and evaluate explicit, deterministic contracts."""
from __future__ import annotations

import csv
import io
import json
import math
from datetime import datetime, timedelta, timezone


def lookup(value, path):
    """Read a dotted object path; missing keys are distinct from nulls."""
    for part in path.split(".") if path else ():
        if not isinstance(value, dict) or part not in value:
            raise KeyError(path)
        value = value[part]
    return value


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def timestamp(value, fmt):
    if fmt == "unix_ms":
        if type(value) not in (int, float):
            raise ValueError("expected numeric milliseconds")
        return datetime.fromtimestamp(value / 1000, tz=timezone.utc)
    if not isinstance(value, str):
        raise ValueError("expected a timestamp string")
    if fmt == "iso":
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            raise ValueError("ISO timestamp has no timezone")
        return parsed.astimezone(timezone.utc)
    return datetime.strptime(value, fmt).replace(tzinfo=timezone.utc)


def url_for(source, now):
    if source.get("window_days") is None:
        return source["url"]
    end = now.date() - timedelta(days=source.get("lag_days", 2))
    start = end - timedelta(days=source["window_days"] - 1)
    return source["url"].format(start=start.strftime("%Y%m%d00"), end=end.strftime("%Y%m%d00"))


def type_ok(value, kind):
    if kind == "string":
        return isinstance(value, str)
    if kind == "integer":
        return type(value) is int
    if kind == "number":
        return type(value) in (int, float) and math.isfinite(value)
    if kind == "boolean":
        return type(value) is bool
    if kind == "object":
        return isinstance(value, dict)
    if kind == "array":
        return isinstance(value, list)
    raise ValueError(f"unknown field type: {kind}")


def parse_csv(body, fields):
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline=""))
    if reader.fieldnames is None or len(set(reader.fieldnames)) != len(reader.fieldnames):
        raise ValueError("missing or duplicate CSV header")
    rows = []
    for row in reader:
        if None in row or any(value is None for value in row.values()):
            raise ValueError("CSV row width does not match header")
        for path, kind in fields.items():
            if path not in row:
                continue
            if kind == "integer":
                row[path] = int(row[path])
            elif kind == "number":
                row[path] = float(row[path])
            elif kind == "boolean":
                if row[path].lower() not in ("true", "false"):
                    raise ValueError(f"invalid boolean in {path}")
                row[path] = row[path].lower() == "true"
        rows.append(row)
    return rows


def validate(source, body, now):
    """Return normalized records and evidence. Invalid identity never advances a snapshot."""
    fmt = source.get("format", "json")
    fields = source.get("fields", {})
    if fmt == "csv":
        obj = parse_csv(body, fields)
    elif fmt == "json":
        def reject_constant(value):
            raise ValueError(f"non-finite JSON number: {value}")
        def reject_duplicate_keys(pairs):
            result = {}
            for key, value in pairs:
                if key in result:
                    raise ValueError(f"duplicate JSON field: {key}")
                result[key] = value
            return result
        obj = json.loads(body, parse_constant=reject_constant, object_pairs_hook=reject_duplicate_keys)
    else:
        raise ValueError(f"unknown format: {fmt}")
    rows = lookup(obj, source.get("records_path", ""))
    if not isinstance(rows, list):
        raise ValueError("record path is not an array")
    records, problems = {}, []

    def issue(rule, detail):
        problems.append({"rule": rule, "detail": detail})

    if len(rows) < source.get("min_rows", 1):
        issue("minimum_rows", {"expected": source.get("min_rows", 1), "actual": len(rows)})
    if "expected_rows" in source and len(rows) != source["expected_rows"]:
        issue("expected_rows", {"expected": source["expected_rows"], "actual": len(rows)})
    if source.get("count_path"):
        declared = lookup(obj, source["count_path"])
        if type(declared) is not int or declared != len(rows):
            issue("declared_count", {"declared": declared, "actual": len(rows)})

    invalid_fields = {}
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError("each record must be an object")
        key_value = lookup(row, source["key"])
        if type(key_value) not in (str, int) or key_value == "":
            raise ValueError("key must be a nonempty string or integer")
        key = canonical(key_value)
        if key in records:
            raise ValueError(f"duplicate record key: {key}")
        canonical(row)  # reject non-finite values even outside declared fields
        records[key] = row
        for path, kind in fields.items():
            try:
                value = lookup(row, path)
                valid = type_ok(value, kind)
            except KeyError:
                valid = False
            if not valid:
                info = invalid_fields.setdefault(path, {"expected": kind, "count": 0, "sample_keys": []})
                info["count"] += 1
                if len(info["sample_keys"]) < 5:
                    info["sample_keys"].append(key_value)
    for path, info in invalid_fields.items():
        issue("field_type", {"path": path, **info})

    for path in source.get("nonnegative_fields", []):
        invalid = []
        for key, row in records.items():
            try:
                value = lookup(row, path)
                if not type_ok(value, "number") or value < 0:
                    invalid.append(json.loads(key))
            except KeyError:
                invalid.append(json.loads(key))
        if invalid:
            issue("nonnegative", {"path": path, "count": len(invalid), "sample_keys": invalid[:5]})

    coverage = source.get("daily_coverage")
    if coverage:
        end = now.date() - timedelta(days=source.get("lag_days", 2))
        start = end - timedelta(days=source["window_days"] - 1)
        expected = {start + timedelta(days=i) for i in range(source["window_days"])}
        actual = [timestamp(lookup(row, coverage["path"]), coverage["format"]).date() for row in rows]
        gap = sorted(expected - set(actual))
        extra = sorted(set(actual) - expected)
        if gap or extra or len(set(actual)) != len(actual):
            issue("daily_coverage", {"missing": list(map(str, gap)), "unexpected": list(map(str, extra)),
                                     "duplicate_days": len(actual) - len(set(actual))})

    freshness = source.get("freshness")
    latest = None
    if freshness:
        candidates = [lookup(obj, freshness["path"])] if freshness.get("scope") == "envelope" else [
            lookup(row, freshness["path"]) for row in rows]
        if candidates:
            latest = max(timestamp(value, freshness["format"]) for value in candidates)
            age = (now - latest).total_seconds()
            if age > freshness["max_age_seconds"] or age < -300:
                issue("freshness", {"observed_utc": latest.isoformat(), "age_seconds": round(age),
                                    "max_age_seconds": freshness["max_age_seconds"]})
        else:
            issue("freshness", {"reason": "no timestamps"})
    projection = source.get("store_fields")
    if projection is not None:
        if source["key"] not in projection:
            raise ValueError("store_fields must contain the primary key")
        projected = {}
        for key, row in records.items():
            kept = {}
            for path in projection:
                parts = path.split(".")
                destination = kept
                for part in parts[:-1]:
                    destination = destination.setdefault(part, {})
                    if not isinstance(destination, dict):
                        raise ValueError("overlapping projection paths")
                if parts[-1] in destination:
                    raise ValueError("overlapping projection paths")
                destination[parts[-1]] = lookup(row, path)
            projected[key] = kept
        records = projected
    return records, problems, latest.isoformat() if latest else None


def reconcile(rule, available):
    """Check aggregate identity on exactly aligned keys; skip unavailable batches."""
    sources = [rule["total"], *rule["components"]]
    if any(source not in available for source in sources):
        return {"name": rule["name"], "status": "inconclusive", "reason": "source unsuccessful"}
    total = available[sources[0]]
    if any(set(available[source]) != set(total) for source in sources[1:]):
        return {"name": rule["name"], "status": "inconclusive", "reason": "different key coverage"}
    if not total:
        return {"name": rule["name"], "status": "inconclusive", "reason": "no matched records"}
    count = 0
    samples = []
    for key, row in sorted(total.items()):
        try:
            actual = lookup(row, rule["field"])
            parts = [lookup(available[source][key], rule["field"]) for source in sources[1:]]
        except KeyError:
            return {"name": rule["name"], "status": "inconclusive", "reason": "missing numeric field"}
        if not all(type_ok(number, "number") for number in [actual, *parts]):
            return {"name": rule["name"], "status": "inconclusive", "reason": "nonnumeric values"}
        expected = sum(parts)
        if abs(actual - expected) > rule.get("absolute_tolerance", 0):
            count += 1
            if len(samples) < 10:
                samples.append({"key": json.loads(key), "total": actual, "sum_components": expected,
                                "difference": actual - expected})
    return {"name": rule["name"], "status": "violation" if count else "pass",
            "matched_records": len(total), "violations": count, "evidence": samples}
