import json
import unittest

from experiments.prototype import (
    calibration_cutoff, month_index, month_label, revision_evidence,
    score, wiki_series, usgs_records, age_group,
)
from experiments.version_store import SnapshotStore


def feature(key, value=1):
    return {"id": key, "type": "Feature", "properties": {"time": 1, "updated": 2, "mag": value},
            "geometry": {"type": "Point", "coordinates": [0, 0, 1]}}


def feed(rows, generated=1):
    return json.dumps({"type": "FeatureCollection", "metadata": {"count": len(rows), "generated": generated},
                       "features": rows}).encode()


class RevisionTests(unittest.TestCase):
    def test_matched_revision_and_append_are_distinct(self):
        v = month_index(2025, 3)
        event = revision_evidence(v, {v-2: 100, v-3: 200}, {v-2: 101, v-1: 300})
        self.assertEqual(event["missing"], [v-3])
        self.assertEqual(event["appended"], [v-1])
        self.assertEqual(event["revisions"][0]["delta_bp"], 100)
        self.assertEqual(score(event, "global_max", {}), 100)

    def test_age_and_month(self):
        self.assertEqual(month_label(month_index(2025, 12)), "2025-12")
        self.assertEqual([age_group(n) for n in (3, 4, 12, 13, 24, 25)], ["2-3", "4-12", "4-12", "13-24", "13-24", "25-60"])

    def test_calibration(self):
        self.assertEqual(calibration_cutoff(list(range(1, 21))), 20)
        with self.assertRaises(ValueError):
            calibration_cutoff([1, 2])

    def test_wiki_duplicate_and_negative(self):
        row = {"timestamp": "2025010100", "views": 22}
        with self.assertRaises(ValueError):
            wiki_series(json.dumps({"items": [row, row]}))
        with self.assertRaises(ValueError):
            wiki_series(json.dumps({"items": [{**row, "views": -1}]}))

    def test_usgs_duplicate(self):
        with self.assertRaises(ValueError):
            usgs_records(feed([feature("a"), feature("a")]))


class StoreTests(unittest.TestCase):
    def setUp(self):
        self.store = SnapshotStore(":memory:")

    def tearDown(self):
        self.store.close()

    def put(self, observed, rows, generated=1):
        return self.store.ingest("usgs", observed, "https://example.test/feed", feed(rows, generated))

    def test_envelope_and_order_do_not_create_version(self):
        a = self.put("t1", [feature("a"), feature("b")])
        b = self.put("t2", [feature("b"), feature("a")], 2)
        self.assertEqual(a, b)
        self.assertEqual(self.store.compare("usgs", a, b)["unchanged"], 2)
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM captures").fetchone()[0], 2)

    def test_diff_and_reconstruction(self):
        a = self.put("t1", [feature("a"), feature("b"), feature("d")])
        b = self.put("t2", [feature("a", 2), feature("c"), feature("d")])
        diff = self.store.compare("usgs", a, b)
        self.assertEqual((diff["revised"], diff["appended"], diff["no_longer_present"], diff["unchanged"]),
                         (["a"], ["c"], ["b"], 1))
        self.assertEqual(self.store.reconstruct("usgs", a)["a"], feature("a"))
        self.assertEqual(self.store.reconstruct("usgs", b)["a"], feature("a", 2))

    def test_replay_idempotent_and_conflicting_capture_rejected(self):
        a = self.put("t1", [feature("a")])
        self.assertEqual(self.put("t1", [feature("a")]), a)
        with self.assertRaises(ValueError):
            self.put("t1", [feature("a", 3)])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM captures").fetchone()[0], 1)

    def test_invalid_payload_does_not_mutate_store(self):
        with self.assertRaises(ValueError):
            self.put("t1", [feature("a"), feature("a")])
        self.assertEqual(self.store.db.execute("SELECT count(*) FROM captures").fetchone()[0], 0)

    def test_unknown_version(self):
        with self.assertRaises(KeyError):
            self.store.reconstruct("usgs", "unknown")


if __name__ == "__main__":
    unittest.main()
