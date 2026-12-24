"""Content-addressed normalized snapshots and run evidence in SQLite."""
from __future__ import annotations

import hashlib
import json
import sqlite3

from .contracts import canonical


def hash_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def hash_json(value):
    return hash_bytes(canonical(value).encode("utf-8"))


SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS versions(
    source TEXT NOT NULL, digest TEXT NOT NULL, PRIMARY KEY(source,digest)
);
CREATE TABLE IF NOT EXISTS record_bodies(
    digest TEXT PRIMARY KEY, body TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS members(
    source TEXT NOT NULL, version TEXT NOT NULL, key TEXT NOT NULL,
    record TEXT NOT NULL REFERENCES record_bodies(digest),
    PRIMARY KEY(source,version,key),
    FOREIGN KEY(source,version) REFERENCES versions(source,digest)
);
CREATE TABLE IF NOT EXISTS runs(
    id INTEGER PRIMARY KEY, source TEXT NOT NULL, observed TEXT NOT NULL,
    contract TEXT NOT NULL, status TEXT NOT NULL, version TEXT, evidence TEXT NOT NULL,
    FOREIGN KEY(source,version) REFERENCES versions(source,digest)
);
CREATE INDEX IF NOT EXISTS runs_source ON runs(source,contract,id DESC);
"""


class Store:
    def __init__(self, filename):
        self.db = sqlite3.connect(filename, timeout=30)
        self.db.executescript(SCHEMA)

    def close(self):
        self.db.close()

    def records(self, source, version):
        if not self.db.execute("SELECT 1 FROM versions WHERE source=? AND digest=?", (source, version)).fetchone():
            raise KeyError("unknown version")
        return {key: json.loads(body) for key, body in self.db.execute(
            "SELECT m.key,r.body FROM members m JOIN record_bodies r ON m.record=r.digest "
            "WHERE m.source=? AND m.version=?", (source, version))}

    def previous(self, source, contract):
        return self.db.execute(
            "SELECT version,observed FROM runs WHERE source=? AND contract=? AND status='pass' "
            "ORDER BY id DESC LIMIT 1", (source, contract)).fetchone()

    def commit_run(self, evidence, records=None):
        """Atomically persist evidence and, only on passing contracts, a semantic version."""
        version = None
        with self.db:
            if records is not None and evidence["status"] == "pass":
                hashes = {key: hash_json(row) for key, row in records.items()}
                version = hash_json(hashes)
                self.db.execute("INSERT OR IGNORE INTO versions VALUES (?,?)", (evidence["source"], version))
                self.db.executemany("INSERT OR IGNORE INTO record_bodies VALUES (?,?)",
                                    [(hashes[key], canonical(row)) for key, row in records.items()])
                self.db.executemany("INSERT OR IGNORE INTO members VALUES (?,?,?,?)",
                                    [(evidence["source"], version, key, digest) for key, digest in hashes.items()])
            evidence["version"] = version
            self.db.execute(
                "INSERT INTO runs(source,observed,contract,status,version,evidence) VALUES (?,?,?,?,?,?)",
                (evidence["source"], evidence["retrieved_at_utc"], evidence["contract"], evidence["status"],
                 version, canonical(evidence)))
        return evidence

    def prune(self, retain=120):
        """Keep recent runs and one last passing run per source, then collect unused versions."""
        if retain < 2:
            raise ValueError("retain at least two runs")
        with self.db:
            self.db.execute(
                "DELETE FROM runs WHERE id IN (SELECT id FROM "
                "(SELECT id,row_number() OVER(PARTITION BY source ORDER BY id DESC) rank FROM runs) WHERE rank>?) "
                "AND id NOT IN (SELECT max(id) FROM runs WHERE status='pass' GROUP BY source)",
                (retain,))
            self.db.execute("DELETE FROM members WHERE NOT EXISTS "
                            "(SELECT 1 FROM runs WHERE runs.source=members.source AND runs.version=members.version)")
            self.db.execute("DELETE FROM versions WHERE NOT EXISTS "
                            "(SELECT 1 FROM runs WHERE runs.source=versions.source AND runs.version=versions.digest)")
            self.db.execute("DELETE FROM record_bodies WHERE NOT EXISTS "
                            "(SELECT 1 FROM members WHERE members.record=record_bodies.digest)")


def _preview(row, field):
    if field not in row:
        return {"present": False}
    value = row[field]
    if len(canonical(value)) > 300:
        return {"present": True, "sha256": hash_json(value), "truncated": True}
    return {"present": True, "value": value}


def changes(before, after):
    previous, current = set(before), set(after)
    revised = [key for key in sorted(previous & current) if hash_json(before[key]) != hash_json(after[key])]
    examples = []
    for key in revised[:5]:
        fields = sorted(field for field in before[key].keys() | after[key].keys()
                        if field not in before[key] or field not in after[key] or canonical(before[key][field]) != canonical(after[key][field]))
        examples.append({"key": json.loads(key), "fields": fields[:10], "field_count": len(fields),
                         "values": [{"field": field, "before": _preview(before[key], field),
                                     "after": _preview(after[key], field)} for field in fields[:10]]})
    return {"appended_count": len(current - previous), "removed_count": len(previous - current),
            "revised_count": len(revised), "unchanged_count": len(previous & current) - len(revised),
            "appended_sample": [json.loads(k) for k in sorted(current - previous)[:5]],
            "removed_sample": [json.loads(k) for k in sorted(previous - current)[:5]],
            "revised_sample": examples}
