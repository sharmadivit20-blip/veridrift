"""Small reversible snapshot store for the two live JSON integrations."""
import hashlib
import json
import sqlite3


from experiments.collect import CACHE, sha256
from experiments.prototype import usgs_records, verify_capture, wiki_series

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS versions(
    source TEXT NOT NULL, digest TEXT NOT NULL,
    PRIMARY KEY(source,digest)
);
CREATE TABLE IF NOT EXISTS records(
    digest TEXT PRIMARY KEY, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS membership(
    source TEXT NOT NULL, version TEXT NOT NULL, key TEXT NOT NULL,
    record TEXT NOT NULL REFERENCES records(digest),
    PRIMARY KEY(source,version,key),
    FOREIGN KEY(source,version) REFERENCES versions(source,digest)
);
CREATE TABLE IF NOT EXISTS captures(
    source TEXT NOT NULL, observed TEXT NOT NULL, url TEXT NOT NULL,
    raw_digest TEXT NOT NULL, version TEXT NOT NULL,
    PRIMARY KEY(source,observed,url),
    FOREIGN KEY(source,version) REFERENCES versions(source,digest)
);
"""


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def normalize(source, payload):
    if source == "usgs":
        usgs_records(payload)  # validate counts, IDs and required timestamps
        return {row["id"]: row for row in json.loads(payload)["features"]}
    if source == "wikimedia":
        wiki_series(payload)  # validate date uniqueness and counts
        return {row["timestamp"]: row for row in json.loads(payload)["items"]}
    raise ValueError(f"unknown source: {source}")


class SnapshotStore:
    def __init__(self, filename):
        self.db = sqlite3.connect(filename)
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def ingest(self, source, observed, url, payload):
        records = normalize(source, payload)
        hashes = {key: digest(body) for key, body in records.items()}
        version, raw = digest(hashes), sha256(payload)
        with self.db:
            existing = self.db.execute(
                "SELECT raw_digest,version FROM captures WHERE source=? AND observed=? AND url=?",
                (source, observed, url),
            ).fetchone()
            if existing is not None:
                if existing != (raw, version):
                    raise ValueError("capture identity reused with different content")
                return version
            self.db.execute("INSERT OR IGNORE INTO versions VALUES (?,?)", (source, version))
            self.db.executemany("INSERT OR IGNORE INTO records VALUES (?,?)",
                                [(hashes[k], canonical(v)) for k, v in records.items()])
            self.db.executemany("INSERT OR IGNORE INTO membership VALUES (?,?,?,?)",
                                [(source, version, k, h) for k, h in hashes.items()])
            self.db.execute("INSERT INTO captures VALUES (?,?,?,?,?)",
                            (source, observed, url, raw, version))
        return version

    def members(self, source, version):
        if not self.db.execute("SELECT 1 FROM versions WHERE source=? AND digest=?", (source, version)).fetchone():
            raise KeyError("unknown version")
        return dict(self.db.execute("SELECT key,record FROM membership WHERE source=? AND version=?",
                                    (source, version)))

    def reconstruct(self, source, version):
        self.members(source, version)  # reject unknown version explicitly
        rows = self.db.execute(
            "SELECT m.key,r.body FROM membership m JOIN records r ON m.record=r.digest WHERE m.source=? AND m.version=?",
            (source, version),
        )
        return {key: json.loads(body) for key, body in rows}

    def compare(self, source, previous, current):
        before, after = self.members(source, previous), self.members(source, current)
        return {
            "appended": sorted(after.keys() - before.keys()),
            "no_longer_present": sorted(before.keys() - after.keys()),
            "revised": sorted(k for k in before.keys() & after.keys() if before[k] != after[k]),
            "unchanged": sum(before[k] == after[k] for k in before.keys() & after.keys()),
            "semantic_change": previous != current,
        }


def main():
    manifest = json.loads((CACHE / "capture_manifest.json").read_text())
    store = SnapshotStore(CACHE / "versions.sqlite")
    result = {}
    try:
        for source, prefix in (("usgs", "usgs_live"), ("wikimedia", "wiki_live")):
            versions = []
            for label in ("a", "b"):
                name = f"{prefix}_{label}"
                meta = manifest[name]
                payload = verify_capture(manifest, name)
                version = store.ingest(source, meta["retrieved_at_utc"], meta["url"], payload)
                assert store.ingest(source, meta["retrieved_at_utc"], meta["url"], payload) == version
                assert store.reconstruct(source, version) == normalize(source, payload)
                versions.append(version)
            result[source] = store.compare(source, *versions)
            result[source]["raw_changed"] = manifest[f"{prefix}_a"]["sha256"] != manifest[f"{prefix}_b"]["sha256"]
            result[source]["versions"] = versions
        result["stored_captures"] = store.db.execute("SELECT count(*) FROM captures").fetchone()[0]
        result["stored_versions"] = store.db.execute("SELECT count(*) FROM versions").fetchone()[0]
        result["distinct_record_bodies"] = store.db.execute("SELECT count(*) FROM records").fetchone()[0]
    finally:
        store.close()
    print(json.dumps(result, indent=2))
    (CACHE / "snapshot_results.json").write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()
