"""Experimental revision-aware monitoring and held-out fault injection.

No external numerical libraries are required. All scores are suspicion scores,
not classifications of ground-truth incidents.
"""
from __future__ import annotations

import json
import math
import random
import re
import statistics
import time
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from xml.etree import ElementTree as ET
from zipfile import ZipFile

from experiments.collect import CACHE, sha256

NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
METHODS = ("any_revision", "global_max", "calendar_max", "age_max", "age_calendar", "neighbor_contrast", "age_neighbor_contrast")
ALPHA = 0.05
FLOOR_BP = 0.5


def month_index(year, month):
    if not 1 <= month <= 12:
        raise ValueError("invalid month")
    return 12 * year + month - 1


def month_label(index):
    return f"{index // 12:04d}-{index % 12 + 1:02d}"


def read_vintages(path):
    """Read only the known EMPLOY worksheet, retaining monthly vintages since 1999.

    The original xlsx has a date-only core metadata value rejected by openpyxl
    in the tested environment. Stream the worksheet's shared-string and numeric
    cells directly, without modifying the downloaded workbook.
    """
    snapshots = {}
    with ZipFile(path) as archive:
        for filename in ("xl/sharedStrings.xml", "xl/worksheets/sheet1.xml"):
            if archive.getinfo(filename).file_size > 150_000_000:
                raise ValueError("unexpectedly large workbook entry")
        shared = ["".join(s.itertext()) for s in ET.fromstring(archive.read("xl/sharedStrings.xml"))]
        columns = {}
        with archive.open("xl/worksheets/sheet1.xml") as stream:
            for _, row in ET.iterparse(stream, events=("end",)):
                if row.tag != NS + "row":
                    continue
                def value(cell):
                    raw = cell.findtext(NS + "v")
                    return shared[int(raw)] if cell.get("t") == "s" and raw is not None else raw
                cells = row.findall(NS + "c")
                if row.get("r") == "1":
                    if not cells or value(cells[0]) != "DATE":
                        raise ValueError("unexpected workbook header")
                    for cell in cells[1:]:
                        match = re.fullmatch(r"EMPLOY(\d{2})M(\d{1,2})", value(cell) or "")
                        if not match:
                            raise ValueError(f"unexpected vintage {value(cell)}")
                        year = int(match[1]) + (1900 if int(match[1]) >= 64 else 2000)
                        vintage = month_index(year, int(match[2]))
                        if vintage >= month_index(1999, 1):
                            column = re.match(r"[A-Z]+", cell.get("r"))[0]
                            if vintage in snapshots:
                                raise ValueError("duplicate vintage")
                            columns[column] = vintage
                            snapshots[vintage] = {}
                elif cells:
                    label = value(cells[0])
                    match = re.fullmatch(r"(\d{4}):(\d{2})", label or "")
                    if not match:
                        raise ValueError(f"unexpected observation {label}")
                    observed = month_index(int(match[1]), int(match[2]))
                    if observed >= month_index(1994, 1):
                        for cell in cells[1:]:
                            col = re.match(r"[A-Z]+", cell.get("r"))[0]
                            if col not in columns:
                                continue
                            vintage = columns[col]
                            raw = value(cell)
                            if raw in (None, "#N/A", ""):
                                continue
                            amount = float(raw)
                            if not math.isfinite(amount) or amount <= 0 or observed >= vintage:
                                raise ValueError("invalid or future payroll observation")
                            if observed in snapshots[vintage]:
                                raise ValueError("duplicate observation")
                            snapshots[vintage][observed] = amount
                row.clear()
    if not snapshots:
        raise ValueError("no snapshots")
    return snapshots


def age_group(age):
    if age <= 3:
        return "2-3"
    if age <= 12:
        return "4-12"
    if age <= 24:
        return "13-24"
    return "25-60"


def context(vintage):
    # BLS typically incorporates its annual benchmark in the February release.
    # This is a calendar covariate, not a guarantee of a legitimate revision.
    return "february" if vintage % 12 == 1 else "other"


def revision_evidence(vintage, previous, current):
    """Matched-record revisions; appends and missing records are separate."""
    known = {k for k in previous if 1 <= vintage - k <= 60}
    common = sorted(known & current.keys())
    missing = sorted(known - current.keys())
    appended = sorted(k for k in current.keys() - previous.keys() if 1 <= vintage - k <= 60)
    revisions = []
    for k in common:
        before, after = previous[k], current[k]
        if not math.isfinite(after) or not math.isfinite(before) or before <= 0 or after <= 0:
            raise ValueError("invalid matched value")
        delta_bp = 10_000 * (after - before) / before
        revisions.append({"key": k, "age": vintage - k, "before": before, "after": after, "delta_bp": delta_bp})
    return {"vintage": vintage, "missing": missing, "appended": appended, "revisions": revisions}


def quantile_upper(values, p):
    if not values or not 0 < p <= 1:
        raise ValueError("invalid quantile")
    ranked = sorted(values)
    return ranked[math.ceil(p * len(ranked)) - 1]


def group_maxima(evidence, use_age, contrast=False):
    buckets = defaultdict(float)
    rows = evidence["revisions"]
    for i, row in enumerate(rows):
        key = age_group(row["age"]) if use_age else "all"
        value = row["delta_bp"]
        if contrast:
            # Only actual nearby months, not arbitrary adjacent rows.
            neighbors = [r["delta_bp"] for j, r in enumerate(rows[max(0, i-3):i+4], max(0, i-3))
                         if j != i and abs(r["key"] - row["key"]) <= 3]
            if len(neighbors) < 2:
                continue
            value -= statistics.median(neighbors)
        buckets[key] = max(buckets[key], abs(value))
    return dict(buckets)


def fit_scales(training, method, floor=FLOOR_BP):
    use_age = method in ("age_max", "age_calendar", "age_neighbor_contrast")
    use_calendar = method in ("calendar_max", "age_calendar")
    values = defaultdict(list)
    for event in training:
        season = context(event["vintage"]) if use_calendar else "all"
        for age, maximum in group_maxima(event, use_age, "contrast" in method).items():
            values[(season, age)].append(maximum)
    return {key: max(floor, quantile_upper(samples, 0.9)) for key, samples in values.items()}


def score(evidence, method, scales):
    if not evidence["revisions"]:
        return 0.0
    if method == "any_revision":
        return float(any(row["delta_bp"] != 0 for row in evidence["revisions"]))
    if method == "global_max":
        return max(abs(row["delta_bp"]) for row in evidence["revisions"])
    use_age = method in ("age_max", "age_calendar", "age_neighbor_contrast")
    season = context(evidence["vintage"]) if method in ("calendar_max", "age_calendar") else "all"
    return max((value / scales[(season, age)] for age, value in group_maxima(evidence, use_age, "contrast" in method).items()), default=0.0)


def calibration_cutoff(scores, alpha=ALPHA):
    """Release-level empirical cutoff with an upper-order-statistic correction.

    No finite-sample guarantee is asserted for dependent, nonstationary releases.
    """
    rank = math.ceil((len(scores) + 1) * (1 - alpha))
    if rank > len(scores):
        raise ValueError("insufficient calibration history")
    return sorted(scores)[rank - 1]


def alert(evidence, method, scales, threshold):
    return bool(evidence["missing"]) or score(evidence, method, scales) > threshold


def transitions(snapshots, start, end):
    for vintage in range(start, end + 1):
        if vintage not in snapshots or vintage - 1 not in snapshots:
            continue
        previous, current = snapshots[vintage - 1], snapshots[vintage]
        evidence = revision_evidence(vintage, previous, current)
        if len(evidence["revisions"]) < 48:
            continue
        yield vintage, previous, current, evidence


def perturb(vintage, previous, current, fault, amplitude, rng):
    data = current.copy()
    recent = sorted(k for k in previous.keys() & current.keys() if 1 <= vintage - k <= 3)
    old = sorted(k for k in previous.keys() & current.keys() if 25 <= vintage - k <= 60)
    all_keys = sorted(k for k in previous.keys() & current.keys() if 1 <= vintage - k <= 60)
    if fault == "older_spike":
        targets = [rng.choice(old)]
    elif fault == "recent_spike":
        targets = [rng.choice(recent)]
    elif fault == "older_block":
        start = rng.randrange(len(old) - 5)
        targets = old[start : start + 6]
    elif fault == "uniform_revision":
        targets = all_keys
    else:
        raise ValueError(fault)
    sign = rng.choice((-1, 1))
    for key in targets:
        data[key] = round(data[key] * (1 + sign * amplitude / 10_000))
    return data, targets


def payroll_benchmark(snapshots, floor=FLOOR_BP):
    train = list(transitions(snapshots, month_index(2000, 1), month_index(2015, 12)))
    calibration = list(transitions(snapshots, month_index(2016, 1), month_index(2019, 12)))
    test = list(transitions(snapshots, month_index(2020, 1), month_index(2025, 12)))
    if min(len(train), len(calibration), len(test)) < 40:
        raise ValueError("insufficient vintage coverage")
    if any(item[3]["missing"] for item in train + calibration):
        raise ValueError("unexpected missing matched rows in training; inspect separately")
    scales = {m: fit_scales([x[3] for x in train], m, floor) for m in METHODS}
    thresholds = {
        m: 0.0 if m == "any_revision" else calibration_cutoff([score(x[3], m, scales[m]) for x in calibration])
        for m in METHODS
    }
    reference = {m: 0 for m in METHODS}
    reference_months = {m: [] for m in METHODS}
    aggregates = {m: defaultdict(lambda: {"n": 0, "detected": 0, "reference_clear": 0, "new_alert": 0}) for m in METHODS}
    evidence_example = None
    rng = random.Random(1729)
    for vintage, previous, current, event in test:
        clean_alert = {m: alert(event, m, scales[m], thresholds[m]) for m in METHODS}
        for m, flagged in clean_alert.items():
            reference[m] += flagged
            if flagged:
                reference_months[m].append(month_label(vintage))
        for fault in ("older_spike", "recent_spike", "older_block", "uniform_revision"):
            for magnitude in (2, 10, 50):
                for _ in range(4):
                    perturbed, targets = perturb(vintage, previous, current, fault, magnitude, rng)
                    modified = revision_evidence(vintage, previous, perturbed)
                    for m in METHODS:
                        flagged = alert(modified, m, scales[m], thresholds[m])
                        for key in ("all", f"{fault}:{magnitude}bp", fault, f"{magnitude}bp"):
                            stats = aggregates[m][key]
                            stats["n"] += 1
                            stats["detected"] += flagged
                            stats["reference_clear"] += not clean_alert[m]
                            stats["new_alert"] += bool(flagged and not clean_alert[m])
                    if (evidence_example is None and fault == "older_spike" and magnitude == 10
                            and not clean_alert["age_calendar"]
                            and alert(modified, "age_calendar", scales["age_calendar"], thresholds["age_calendar"])
                            and not alert(modified, "global_max", scales["global_max"], thresholds["global_max"])):
                        row = next(r for r in modified["revisions"] if r["key"] == targets[0])
                        evidence_example = {"vintage": month_label(vintage), "event_month": month_label(row["key"]),
                                            "age_months": row["age"], "injected_magnitude_bp": magnitude,
                                            "matched_delta_bp": round(row["delta_bp"], 3),
                                            "global_score": round(score(modified, "global_max", scales["global_max"]), 5),
                                            "contextual_score": round(score(modified, "age_calendar", scales["age_calendar"]), 5)}
    return {
        "train_releases": len(train), "calibration_releases": len(calibration), "test_releases": len(test),
        "train_range": [month_label(train[0][0]), month_label(train[-1][0])],
        "calibration_range": [month_label(calibration[0][0]), month_label(calibration[-1][0])],
        "test_range": [month_label(test[0][0]), month_label(test[-1][0])],
        "alpha": ALPHA, "floor_bp": floor, "thresholds": thresholds,
        "scales": {m: {"|".join(k): v for k, v in s.items()} for m, s in scales.items()},
        "reference_alerts": reference, "reference_alert_months": reference_months,
        "injections": {m: dict(v) for m, v in aggregates.items()},
        "example": evidence_example,
        "reference_revision_releases": sum(any(r["delta_bp"] != 0 for r in x[3]["revisions"]) for x in test),
        "reference_missing_releases": sum(bool(x[3]["missing"]) for x in test),
        "reference_most_revised": [
            {"vintage": month_label(v), "changed_records": sum(r["delta_bp"] != 0 for r in e["revisions"]),
             "matched_records": len(e["revisions"])}
            for v, _, _, e in sorted(test, key=lambda x: sum(r["delta_bp"] != 0 for r in x[3]["revisions"]), reverse=True)[:5]
        ],
    }


def verify_capture(manifest, name):
    item = manifest[name]
    raw = (CACHE / item["cache_file"]).read_bytes()
    if sha256(raw) != item["sha256"]:
        raise ValueError(f"hash mismatch: {name}")
    return raw


def wiki_series(payload):
    records = json.loads(payload)["items"]
    data = {}
    for row in records:
        date = datetime.strptime(row["timestamp"], "%Y%m%d%H").date()
        count = row["views"]
        if date in data or type(count) is not int or count < 0:
            raise ValueError("duplicate or invalid Wikimedia record")
        data[date] = count
    if not data:
        raise ValueError("empty Wikimedia series")
    return data


def usgs_records(payload):
    obj = json.loads(payload)
    records = obj["features"]
    if obj["type"] != "FeatureCollection" or obj["metadata"]["count"] != len(records):
        raise ValueError("USGS count/format mismatch")
    result = {}
    for row in records:
        props = row["properties"]
        if row["id"] in result:
            raise ValueError("duplicate USGS ID")
        if type(props["time"]) is not int or type(props["updated"]) is not int:
            raise ValueError("invalid USGS timestamp")
        result[row["id"]] = props
    return obj["metadata"], result


def live_summary(manifest):
    output = {}
    for label in ("a", "b"):
        u = f"usgs_live_{label}"
        w = f"wiki_live_{label}"
        if u in manifest:
            meta, records = usgs_records(verify_capture(manifest, u))
            output[u] = {"records": len(records), "unique_ids": len(records), "generated_utc": datetime.fromtimestamp(meta["generated"] / 1000, tz=timezone.utc).isoformat()}
        if w in manifest:
            data = wiki_series(verify_capture(manifest, w))
            output[w] = {"records": len(data), "first": str(min(data)), "last": str(max(data)),
                         "missing_dates": (max(data) - min(data)).days + 1 - len(data)}
    if "usgs_live_b" in manifest and "usgs_live_a" in manifest:
        _, a = usgs_records(verify_capture(manifest, "usgs_live_a"))
        _, b = usgs_records(verify_capture(manifest, "usgs_live_b"))
        common = a.keys() & b.keys()
        changed = [k for k in common if a[k] != b[k]]
        output["usgs_difference"] = {"appended_ids": len(b.keys()-a.keys()), "no_longer_present_ids": len(a.keys()-b.keys()),
                                     "matched_ids": len(common), "changed_properties": len(changed),
                                     "same_payload": manifest["usgs_live_a"]["sha256"] == manifest["usgs_live_b"]["sha256"]}
    if "wiki_live_b" in manifest and "wiki_live_a" in manifest:
        a = wiki_series(verify_capture(manifest, "wiki_live_a"))
        b = wiki_series(verify_capture(manifest, "wiki_live_b"))
        output["wiki_difference"] = {"matched_dates": len(a.keys() & b.keys()),
                                     "revised_dates": sum(a[k] != b[k] for k in a.keys() & b.keys()),
                                     "appended_dates": len(b.keys()-a.keys()),
                                     "no_longer_present_dates": len(a.keys()-b.keys())}
    return output


def wiki_benchmark(manifest):
    names = ("all-access", "desktop", "mobile-app", "mobile-web")
    series = {name: wiki_series(verify_capture(manifest, f"wiki_2025_{name}")) for name in names}
    dates = sorted(set.intersection(*(set(s) for s in series.values())))
    if len(dates) != 365 or (dates[-1] - dates[0]).days != 364:
        raise ValueError("unexpected historical Wikimedia coverage")
    def gap(values):
        return abs(values[0] - sum(values[1:])) / max(values[0], 1)
    def deviations(date, values):
        result = []
        for name, value in zip(names, values):
            historical = [series[name][date - timedelta(days=7*i)] for i in range(1, 9)]
            logs = [math.log1p(x) for x in historical]
            median = statistics.median(logs)
            mad = statistics.median(abs(x - median) for x in logs)
            result.append(abs(math.log1p(value) - median) / max(1.4826 * mad, 0.01))
        return max(result)
    def vals(date):
        return [series[name][date] for name in names]
    calibration = dates[56:182]
    test = dates[182:]
    threshold = calibration_cutoff([deviations(d, vals(d)) for d in calibration])
    tolerance = calibration_cutoff([gap(vals(d)) for d in calibration])
    reference = {"statistical": 0, "consistency": 0}
    outcomes = defaultdict(lambda: {"n": 0, "statistical": 0, "consistency": 0})
    for date in test:
        v = vals(date)
        reference["statistical"] += deviations(date, v) > threshold
        reference["consistency"] += gap(v) > tolerance
        for magnitude in (0.01, 0.05, 0.20):
            # A coherent shift is ambiguous, not a confirmed legitimate event.
            for scenario in ("single_partition_loss", "coherent_shift"):
                changed = v.copy()
                if scenario == "single_partition_loss":
                    changed[1] = round(changed[1] * (1-magnitude))
                else:
                    changed[1:] = [round(x*(1-magnitude)) for x in changed[1:]]
                    changed[0] = sum(changed[1:]) + (v[0] - sum(v[1:]))
                stats = outcomes[f"{scenario}:{magnitude:.0%}"]
                stats["n"] += 1
                stats["statistical"] += deviations(date, changed) > threshold
                stats["consistency"] += gap(changed) > tolerance
    return {"days": len(dates), "calibration_days": len(calibration), "test_days": len(test),
            "historical_exact_identity_days": sum(gap(vals(d)) == 0 for d in dates),
            "historical_max_relative_gap": max(gap(vals(d)) for d in dates),
            "statistical_cutoff": threshold, "consistency_tolerance": tolerance,
            "reference_alerts": reference, "controlled_scenarios": dict(outcomes)}


def main():
    manifest = json.loads((CACHE / "capture_manifest.json").read_text())
    start = time.perf_counter()
    verify_capture(manifest, "employ")
    snapshots = read_vintages(CACHE / manifest["employ"]["cache_file"])
    result = {"payroll": payroll_benchmark(snapshots), "wikimedia": wiki_benchmark(manifest),
              "live": live_summary(manifest)}
    result["floor_sensitivity"] = {}
    for floor in (0.25, 1.0):
        alternate = payroll_benchmark(snapshots, floor)
        result["floor_sensitivity"][str(floor)] = {
            "alert_counts": alternate["reference_alerts"],
            "injections": {m: alternate["injections"][m]["all"] for m in METHODS},
        }
    result["runtime_seconds"] = round(time.perf_counter() - start, 3)
    (CACHE / "benchmark.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({"live": result["live"], "payroll_reference_alerts": result["payroll"]["reference_alerts"],
                      "payroll_injected": {m: result["payroll"]["injections"][m]["all"] for m in METHODS},
                      "wiki": result["wikimedia"], "runtime_seconds": result["runtime_seconds"]}, indent=2))


if __name__ == "__main__":
    main()
