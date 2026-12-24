"""Causal, weekday-conditioned robust scoring of nonnegative daily measurements.

An alert is statistical suspicion, not an assertion that the data is wrong.
"""
from __future__ import annotations

import math
from datetime import timedelta
from statistics import median

from .contracts import lookup, timestamp, type_ok

WEEKS = 8
SCALE_FLOOR = 0.01
METHODS = ("weekday_mad", "rolling_mad", "previous_week")


def daily_score(series, day, *, method="weekday_mad"):
    """Score a day using only preceding days. Return the actual reference dates."""
    if method not in METHODS:
        raise ValueError(f"unknown method {method}")
    if method == "weekday_mad":
        lags = [7 * i for i in range(WEEKS, 0, -1)]
    elif method == "rolling_mad":
        lags = list(range(7 * WEEKS, 0, -1))
    else:
        lags = [7]
    dates = [day - timedelta(days=lag) for lag in lags]
    if day not in series or any(d not in series for d in dates):
        return None
    observed = series[day]
    history = [series[d] for d in dates]
    if any(not type_ok(v, "number") or v < 0 for v in [observed, *history]):
        raise ValueError("daily values must be finite and nonnegative")
    logs = [math.log1p(x) for x in history]
    center = median(logs)
    residual = math.log1p(observed) - center
    mad = median(abs(x - center) for x in logs)
    scale = 1.0 if method == "previous_week" else max(1.4826 * mad, SCALE_FLOOR)
    return {
        "method": method, "observation_date": str(day), "observed": observed,
        "expected": math.expm1(center), "log_residual": residual,
        "scale": scale, "score": abs(residual) / scale,
        "direction": "above" if residual > 0 else "below" if residual < 0 else "equal",
        "reference": [{"date": str(d), "value": v} for d, v in zip(dates, history)],
    }


def empirical_cutoff(scores, alpha=0.05):
    """Corrected upper empirical quantile; not a coverage guarantee for time series."""
    if not 0 < alpha < 1 or not scores or any(not math.isfinite(x) or x < 0 for x in scores):
        raise ValueError("invalid calibration scores")
    rank = math.ceil((len(scores) + 1) * (1 - alpha))
    if rank > len(scores):
        raise ValueError("insufficient calibration observations")
    return sorted(scores)[rank - 1]


def evaluate_daily(rule, records):
    """Evaluate only the latest observation in a contract-passing rolling window."""
    cutoff = rule["threshold"]
    if not type_ok(cutoff, "number") or cutoff <= 0:
        raise ValueError("adaptive threshold must be positive and finite")
    series = {}
    for row in records.values():
        day = timestamp(lookup(row, rule["time_path"]), rule["format"]).date()
        if day in series:
            raise ValueError("adaptive scoring requires one observation per UTC date")
        series[day] = lookup(row, rule["field"])
    if not series:
        return {"status": "inconclusive", "reason": "no daily observations"}
    day = max(series)
    evidence = daily_score(series, day)
    if evidence is None:
        return {"status": "inconclusive", "observation_date": str(day),
                "reason": "eight matching prior weekdays required"}
    return {**evidence, "status": "suspicious" if evidence["score"] > cutoff else "clear",
            "threshold": cutoff, "field": rule["field"]}


def diagnose_group(rule, result, scores):
    """Combine identity evidence and independent statistical suspicion without blame."""
    names = [rule["total"], *rule["components"]]
    available = [scores.get(name, {}) for name in names]
    dates = {item.get("observation_date") for item in available}
    aligned = len(dates) == 1 and None not in dates
    suspects = [name for name, item in zip(names, available) if item.get("status") == "suspicious"]
    if result["status"] == "violation":
        category = "identity_mismatch"
        interpretation = "The reported total differs from its components on matched keys; investigate definitions or capture timing. No component is proven at fault."
    elif result["status"] == "inconclusive" or not aligned or any(
        item.get("status") not in ("clear", "suspicious") for item in available
    ):
        category = "inconclusive"
        interpretation = "Identity or comparable statistical evidence is incomplete."
    elif suspects:
        category = "statistical_suspicion"
        interpretation = "The identity holds but observations depart from their recent weekday history; both genuine changes and coherent data faults remain possible."
    else:
        category = "no_signal"
        interpretation = "The identity and configured statistical tests raised no signal; this does not establish correctness."
    return {"category": category, "statistical_sources": suspects if aligned else [],
            "observation_date": next(iter(dates)) if aligned else None, "interpretation": interpretation}
