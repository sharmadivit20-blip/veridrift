import hashlib
import json
import unittest
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError

from veridrift.detection import daily_score, diagnose_group, empirical_cutoff, evaluate_daily
from veridrift.monitor import fetch, run
from veridrift.storage import Store, changes, hash_bytes

DAY = date(2026, 3, 10)
NOW = datetime(2026, 3, 12, tzinfo=timezone.utc)
RULE = {"field": "views", "time_path": "date", "format": "%Y-%m-%d", "threshold": 6.464391678271397}


def daily_data(observed=100):
    return {DAY - timedelta(days=i): observed if i == 0 else (100 if i % 7 == 0 else 150)
            for i in range(70)}


def rows(series):
    return {json.dumps(str(day)): {"date": str(day), "views": value} for day, value in series.items()}


class DetectorTests(unittest.TestCase):
    def test_same_weekday_and_future_exclusion(self):
        series = daily_data(100)
        score = daily_score(series, DAY)
        self.assertAlmostEqual(score["expected"], 100)
        self.assertEqual(score["score"], 0)
        self.assertEqual(len(score["reference"]), 8)
        series[DAY + timedelta(days=7)] = 100_000
        self.assertEqual(daily_score(series, DAY), score)
        self.assertNotEqual(daily_score(series, DAY, method="rolling_mad")["score"], score["score"])

    def test_threshold_and_insufficient_history(self):
        d = daily_data(5)
        result = evaluate_daily(RULE, rows(d))
        self.assertEqual(result["status"], "suspicious")
        self.assertEqual(result["direction"], "below")
        del d[DAY - timedelta(days=56)]
        self.assertEqual(evaluate_daily(RULE, rows(d))["status"], "inconclusive")

    def test_score_scale_floor_and_quantile(self):
        self.assertEqual(daily_score(daily_data(), DAY)["scale"], 0.01)
        self.assertEqual(empirical_cutoff(list(range(100)), 0.05), 95)
        with self.assertRaises(ValueError):
            empirical_cutoff([1, 2], 0.05)

    def test_invalid_signal_values(self):
        with self.assertRaises(ValueError):
            daily_score(daily_data(-5), DAY)
        with self.assertRaises(ValueError):
            evaluate_daily({**RULE, "threshold": -2}, rows(daily_data()))

    def test_contract_pass_is_distinct_from_anomaly(self):
        source = {"name": "daily", "url": "https://example.org", "key": "date",
                  "fields": {"date": "string", "views": "integer"}, "adaptive": RULE}
        body = json.dumps(list(rows(daily_data(10)).values())).encode()
        store = Store(":memory:")
        try:
            report = run({"sources": [source]}, store, now=NOW,
                         fetcher=lambda url, limit: (body, {"sha256": hash_bytes(body)}))
            item = report["sources"][0]
            self.assertEqual(item["status"], "pass")
            self.assertEqual(item["adaptive"]["status"], "suspicious")
            self.assertIsNotNone(item["version"])
            self.assertEqual(item["adaptive"]["observation_date"], str(DAY))
            bad = run({"sources": [source]}, store, now=NOW,
                      fetcher=lambda u, l: (b"invalid json", {}))
            self.assertEqual(bad["sources"][0]["adaptive"]["status"], "inconclusive")
            self.assertEqual(store.previous("daily", item["contract"])[0], item["version"])
        finally:
            store.close()

    def test_attribution_never_blames_component(self):
        rule = {"total": "all", "components": ["part"]}
        scores = {"all": {"status": "clear", "observation_date": str(DAY)},
                  "part": {"status": "suspicious", "observation_date": str(DAY)}}
        self.assertEqual(diagnose_group(rule, {"status": "pass"}, scores)["category"], "statistical_suspicion")
        self.assertEqual(diagnose_group(rule, {"status": "violation"}, scores)["category"], "identity_mismatch")
        self.assertEqual(diagnose_group(rule, {"status": "pass"}, {})["category"], "inconclusive")

    def test_retry_only_transient(self):
        attempts = []
        def transient(url, limit):
            attempts.append(url)
            if len(attempts) < 3:
                raise URLError("temporary")
            return b"{}", {}
        delays = []
        self.assertEqual(fetch("https://example.org", 20, attempt=transient, sleep=delays.append)[1]["attempts"], 3)
        self.assertEqual(delays, [.5, 1.0])
        def permanent(url, limit):
            raise HTTPError(url, 404, "not found", None, None)
        with self.assertRaises(HTTPError) as e:
            fetch("https://example.org", 20, attempt=permanent, sleep=self.fail)
        self.assertEqual(e.exception.attempts, 1)

    def test_last_pass_retained_during_outage(self):
        store = Store(":memory:")
        base = {"source": "feed", "contract": "same", "retrieved_at_utc": NOW.isoformat()}
        try:
            good = store.commit_run({**base, "status": "pass"}, {'"a"': {"value": 1}})
            for _ in range(5):
                store.commit_run({**base, "status": "unavailable"})
            store.prune(2)
            self.assertEqual(store.previous("feed", "same")[0], good["version"])
            self.assertEqual(store.db.execute("SELECT count(*) FROM runs").fetchone()[0], 3)
        finally:
            store.close()

    def test_revision_before_after(self):
        diff = changes({'"a"': {"x": 1}}, {'"a"': {"x": 2, "y": None}})
        vals = diff["revised_sample"][0]["values"]
        self.assertEqual(vals[0]["before"]["value"], 1)
        self.assertEqual(vals[0]["after"]["value"], 2)
        self.assertFalse(vals[1]["before"]["present"])
        self.assertIsNone(vals[1]["after"]["value"])

    def test_calibrated_threshold_matches_config(self):
        root = Path(__file__).resolve().parents[1]
        config = json.loads((root / "examples/public-feeds.json").read_text())
        reference = json.loads((root / "experiments/results/holdout.json").read_text())
        for source in config["sources"]:
            if "adaptive" in source:
                self.assertEqual(source["adaptive"]["threshold"], reference["thresholds"]["weekday_mad"])

    def test_reproduce_offline_holdout(self):
        from experiments.holdout import DATASET, evaluate, load_csv
        reference = json.loads((DATASET.parent.parent / "results/holdout.json").read_text())
        self.assertEqual(hashlib.sha256(DATASET.read_bytes()).hexdigest(), reference["dataset_sha256"])
        actual = evaluate(load_csv(DATASET))
        for name in ("calibration", "holdout", "thresholds", "controlled_scenarios"):
            self.assertEqual(actual[name], reference[name])

if __name__ == "__main__":
    unittest.main()
