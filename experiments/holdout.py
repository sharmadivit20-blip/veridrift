"""Predeclared 2026 temporal holdout for the deployed daily scoring algorithm.

Calibrate on 2025 only; evaluate Jan–Nov 2026. One alert opportunity per day
across the four feeds. Isolated perturbations use an unchanged prior history.
No actual incident label is assumed.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import time
from datetime import date, timedelta
from pathlib import Path

from experiments.collect import CACHE, WIKI_BASE, capture
from experiments.prototype import verify_capture, wiki_series
from veridrift.detection import METHODS, daily_score, empirical_cutoff

NAMES = ("all-access", "desktop", "mobile-app", "mobile-web")
CAL_START = date(2025, 2, 26)
CAL_END = date(2025, 12, 31)
TEST_START = date(2026, 1, 1)
TEST_END = date(2026, 11, 30)
ALPHA = 0.05
MAGNITUDES = (0.01, 0.05, 0.20)
DATASET = Path(__file__).parent / "data" / "wikimedia_daily_2025_2026.csv"


def dates(start, end):
    return [start + timedelta(days=i) for i in range((end - start).days + 1)]


def load_inputs(manifest):
    combined = {}
    for name in NAMES:
        first = wiki_series(verify_capture(manifest, f"wiki_2025_{name}"))
        second = wiki_series(verify_capture(manifest, f"wiki_2026_{name}"))
        if set(first) != set(dates(date(2025, 1, 1), CAL_END)) or set(second) != set(dates(TEST_START, TEST_END)):
            raise ValueError(f"unexpected daily coverage for {name}")
        combined[name] = first | second
    return combined


def load_csv(path):
    combined = {n: {} for n in NAMES}
    with path.open(newline="") as f:
        reader = csv.DictReader(f)
        if reader.fieldnames != ["date", *NAMES]:
            raise ValueError("unexpected CSV columns")
        for row in reader:
            day = date.fromisoformat(row["date"])
            if day in combined[NAMES[0]]:
                raise ValueError("duplicate observation date")
            for n in NAMES:
                val = int(row[n])
                if val < 0:
                    raise ValueError("negative views")
                combined[n][day] = val
    if set(combined[NAMES[0]]) != set(dates(date(2025, 1, 1), TEST_END)):
        raise ValueError("unexpected CSV date coverage")
    return combined


def vector_scores(series, day, values=None):
    answer = {}
    for method in METHODS:
        scores = []
        for name in NAMES:
            if values is None:
                evidence = daily_score(series[name], day, method=method)
            else:
                # No test perturbation is allowed into model history.
                history = series[name].copy()
                history[day] = values[name]
                evidence = daily_score(history, day, method=method)
            if evidence is None:
                raise ValueError(f"missing reference for {day}")
            scores.append(evidence["score"])
        answer[method] = max(scores)
    return answer


def counts(series, day):
    return {n: series[n][day] for n in NAMES}


def mismatch(values):
    return values[NAMES[0]] != sum(values[n] for n in NAMES[1:])


def evaluate(series):
    calibration = dates(CAL_START, CAL_END)
    testing = dates(TEST_START, TEST_END)
    cal_scores = [vector_scores(series, d) for d in calibration]
    thresholds = {m: empirical_cutoff([v[m] for v in cal_scores], ALPHA) for m in METHODS}
    reference = {m: 0 for m in (*METHODS, "identity", "combined")}
    calibration_alerts = {m: sum(v[m] > thresholds[m] for v in cal_scores) for m in METHODS}
    scenarios = {}
    examples = []
    for d in testing:
        original = counts(series, d)
        scores = vector_scores(series, d)
        flags = {m: scores[m] > thresholds[m] for m in METHODS}
        flags["identity"] = mismatch(original)
        flags["combined"] = flags["identity"] or flags["weekday_mad"]
        for m, flag in flags.items():
            reference[m] += flag
        if flags["weekday_mad"] and len(examples) < 5:
            examples.append({"date": str(d), "score": scores["weekday_mad"], "identity_mismatch": flags["identity"]})
        for magnitude in MAGNITUDES:
            perturbations = []
            for n in NAMES[1:]:
                modified = dict(original)
                modified[n] = round(original[n] * (1 - magnitude))
                perturbations.append(("partition_loss", modified))
            modified = dict(original)
            modified[NAMES[0]] = round(original[NAMES[0]] * (1 + magnitude))
            perturbations.append(("total_spike", modified))
            modified = {n: round(original[n] * (1 - magnitude)) for n in NAMES[1:]}
            modified[NAMES[0]] = sum(modified.values()) + (original[NAMES[0]] - sum(original[n] for n in NAMES[1:]))
            perturbations.append(("coherent_drop", modified))
            for label, variant in perturbations:
                name = f"{label}:{magnitude:.0%}"
                s = vector_scores(series, d, variant)
                alert = {m: s[m] > thresholds[m] for m in METHODS}
                alert["identity"] = mismatch(variant)
                alert["combined"] = alert["identity"] or alert["weekday_mad"]
                stats = scenarios.setdefault(name, {"n": 0, "alerted": dict.fromkeys(alert, 0),
                                                     "new_alerts": dict.fromkeys(alert, 0),
                                                     "reference_clear": dict.fromkeys(alert, 0)})
                stats["n"] += 1
                for m, flag in alert.items():
                    stats["alerted"][m] += flag
                    stats["new_alerts"][m] += bool(flag and not flags[m])
                    stats["reference_clear"][m] += not flags[m]
    return {"calibration": {"start": str(CAL_START), "end": str(CAL_END), "days": len(calibration),
                            "nominal_alert_budget": ALPHA, "alerts": calibration_alerts},
            "holdout": {"start": str(TEST_START), "end": str(TEST_END), "days": len(testing),
                        "unmodified_reference_alerts": reference,
                        "example_reference_alerts": examples},
            "thresholds": thresholds, "controlled_scenarios": scenarios}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--download", action="store_true", help="Fetch both historical years directly from Wikimedia")
    parser.add_argument("--dataset", type=Path, default=DATASET, help="Offline CC0-derived daily counts")
    parser.add_argument("--output", type=Path, default=CACHE / "holdout.json")
    args = parser.parse_args()
    if args.download:
        manifest_path = CACHE / "capture_manifest.json"
        manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
        for year, start, end in ((2025, "2025010100", "2025123100"), (2026, "2026010100", "2026113000")):
            for n in NAMES:
                key = f"wiki_{year}_{n}"
                url = f"{WIKI_BASE}/{n}/user/daily/{start}/{end}"
                manifest[key] = capture(key, url, max_bytes=1_000_000)
                manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
                print(f"{key}: HTTP {manifest[key]['http_status']}", flush=True)
                time.sleep(1)
        series = load_inputs(manifest)
    else:
        series = load_csv(args.dataset)
    start = time.perf_counter()
    result = evaluate(series)
    result["runtime_seconds"] = round(time.perf_counter() - start, 3)
    if args.download:
        result["inputs"] = {k: v for k, v in manifest.items() if k.startswith(("wiki_2025_", "wiki_2026_"))}
    else:
        result["dataset_sha256"] = hashlib.sha256(args.dataset.read_bytes()).hexdigest()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(json.dumps({k: result[k] for k in ("calibration", "holdout", "thresholds", "runtime_seconds")}, indent=2))


if __name__ == "__main__":
    main()
