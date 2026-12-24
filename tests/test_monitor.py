import json
import unittest
from datetime import datetime, timezone
from urllib.error import URLError

from veridrift.contracts import validate
from veridrift.monitor import run
from veridrift.report import html_report
from veridrift.storage import Store, changes, hash_bytes

NOW = datetime(2026, 1, 10, tzinfo=timezone.utc)
SOURCE = {"name": "feed", "url": "https://example.test/feed", "key": "id",
          "fields": {"id": "string", "value": "number"}, "nonnegative_fields": ["value"]}


def payload(*rows):
    return json.dumps(rows).encode()


def fake(body):
    def fetcher(url, limit):
        return body, {"http_status": 200, "sha256": hash_bytes(body), "size_bytes": len(body)}
    return fetcher


class MonitorTests(unittest.TestCase):
    def setUp(self):
        self.store = Store(":memory:")

    def tearDown(self):
        self.store.close()

    def cycle(self, body, source=SOURCE):
        return run({"sources": [source]}, self.store, fetcher=fake(body), now=NOW)["sources"][0]

    def test_invalid_does_not_advance_previous_success(self):
        a = self.cycle(payload({"id": "a", "value": 1}))
        bad = self.cycle(payload({"id": "a", "value": -1}))
        self.assertEqual(bad["status"], "violation")
        self.assertIsNone(bad["version"])
        b = self.cycle(payload({"id": "a", "value": 2}, {"id": "b", "value": 1}))
        self.assertEqual(b["changes"]["revised_count"], 1)
        self.assertEqual(b["changes"]["appended_count"], 1)
        self.assertEqual(self.store.records("feed", a["version"])['"a"']["value"], 1)

    def test_key_order_not_version_order(self):
        a = self.cycle(payload({"id": "a", "value": 1}, {"id": "b", "value": 2}))
        b = self.cycle(payload({"value": 2, "id": "b"}, {"value": 1, "id": "a"}))
        self.assertEqual(a["version"], b["version"])
        self.assertEqual(b["changes"]["unchanged_count"], 2)

    def test_envelope_count_and_duplicate_identity(self):
        source = {**SOURCE, "records_path": "rows", "count_path": "metadata.count"}
        a = self.cycle(json.dumps({"metadata": {"count": 2}, "rows": [{"id": "a", "value": 1}]}).encode(), source)
        self.assertEqual(a["status"], "violation")
        self.assertEqual(a["checks"][0]["rule"], "declared_count")
        b = self.cycle(payload({"id": "a", "value": 1}, {"id": "a", "value": 2}))
        self.assertEqual(b["status"], "violation")
        self.assertIn("duplicate record", b["checks"][0]["detail"])

    def test_csv_types(self):
        source = {**SOURCE, "format": "csv"}
        a = self.cycle(b"id,value\na,1.25\n", source)
        self.assertEqual(a["status"], "pass")
        self.assertEqual(self.store.records("feed", a["version"])['"a"']["value"], 1.25)

    def test_network_error_does_not_block_other_sources(self):
        config = {"sources": [SOURCE, {**SOURCE, "name": "other", "url": "https://example.test/other"}]}
        def fetcher(url, limit):
            if url.endswith("feed"):
                raise URLError("offline")
            return fake(payload({"id": "a", "value": 2}))(url, limit)
        result = run(config, self.store, now=NOW, fetcher=fetcher)
        self.assertEqual([x["status"] for x in result["sources"]], ["unavailable", "pass"])

    def test_freshness_and_daily_coverage(self):
        source = {**SOURCE, "window_days": 2, "lag_days": 2,
                  "daily_coverage": {"path": "id", "format": "%Y%m%d%H"},
                  "freshness": {"path": "id", "format": "%Y%m%d%H", "max_age_seconds": 86400}}
        a = self.cycle(payload({"id": "2026010700", "value": 1}), source)
        self.assertEqual({c["rule"] for c in a["checks"]}, {"daily_coverage", "freshness"})

    def test_reconciliation_incomplete_and_violation(self):
        sources = [{**SOURCE, "name": name, "url": f"https://example.test/{name}"} for name in ("total", "part1", "part2")]
        config = {"sources": sources, "reconciliation": [
            {"name": "partition sum", "total": "total", "components": ["part1", "part2"], "field": "value"}]}
        def fetcher(url, limit):
            n = 8 if url.endswith("total") else 3
            return fake(payload({"id": "a", "value": n}))(url, limit)
        r = run(config, self.store, now=NOW, fetcher=fetcher)
        self.assertEqual(r["reconciliation"][0]["status"], "violation")
        self.assertEqual(r["reconciliation"][0]["evidence"][0]["difference"], 2)
        def unavailable(url, limit):
            if url.endswith("part1"):
                raise URLError("offline")
            return fetcher(url, limit)
        r = run(config, self.store, now=NOW, fetcher=unavailable)
        self.assertEqual(r["reconciliation"][0]["status"], "inconclusive")

    def test_retention_removes_unreferenced_versions(self):
        versions = [self.cycle(payload({"id": "a", "value": i}))["version"] for i in range(4)]
        self.store.prune(2)
        with self.assertRaises(KeyError):
            self.store.records("feed", versions[0])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM runs").fetchone()[0], 2)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM record_bodies").fetchone()[0], 2)

    def test_json_duplicate_field_and_nonfinite_rejected(self):
        for body in (b'[{"id":"a","value":1,"value":2}]', b'[{"id":"a","value":1,"extra":1e999}]'):
            self.assertEqual(self.cycle(body)["status"], "violation")

    def test_html_evidence_escaped(self):
        result = {"generated_at_utc": "now", "sources": [{"source": "<script>x</script>", "status": "pass"}], "reconciliation": []}
        report = html_report(result)
        self.assertNotIn("<script>", report)
        self.assertIn("&lt;script&gt;", report)

    def test_public_projection_omits_unnecessary_fields(self):
        source = {**SOURCE, "store_fields": ["id", "value"]}
        result = self.cycle(payload({"id": "a", "value": 1, "extra": "not retained"}), source)
        self.assertEqual(self.store.records("feed", result["version"])['"a"'], {"id": "a", "value": 1})

    def test_numeric_type_change_is_semantic(self):
        a = {'"a"': {"x": 1}}
        b = {'"a"': {"x": 1.0}}
        self.assertEqual(changes(a, b)["revised_count"], 1)

if __name__ == "__main__":
    unittest.main()
