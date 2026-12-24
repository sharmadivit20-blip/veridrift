"""Synthetic local SQLite scale test; not network latency or a production SLO."""
from __future__ import annotations

import argparse
import json
import platform
import statistics
import tempfile
import time
from pathlib import Path

from veridrift.storage import Store, changes


def timed(operation):
    start = time.perf_counter()
    result = operation()
    return result, time.perf_counter() - start


def workload(size, snapshots=8):
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "versions.sqlite"
        store = Store(path)
        persists, compares = [], []
        previous = None
        versions = []
        try:
            for version in range(snapshots):
                rows = {str(i): {"id": i, "value": i + version if i % 100 == 0 else i} for i in range(size)}
                if previous is not None:
                    diff, elapsed = timed(lambda: changes(previous, rows))
                    assert diff["revised_count"] == (size + 99) // 100
                    compares.append(elapsed)
                result, elapsed = timed(lambda: store.commit_run(
                    {"source": "synthetic", "contract": "fixed", "status": "pass",
                     "retrieved_at_utc": f"2026-01-{version+1:02d}T00:00:00+00:00"}, rows))
                persists.append(elapsed)
                versions.append(result["version"])
                previous = rows
            reconstructed, read_seconds = timed(lambda: store.records("synthetic", versions[-1]))
            assert reconstructed == previous
            before = {table: store.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                      for table in ("versions", "members", "record_bodies", "runs")}
            bytes_before = path.stat().st_size
            _, prune_seconds = timed(lambda: store.prune(4))
            after = {table: store.db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
                     for table in before}
            assert after["versions"] == 4 and after["members"] == size * 4
            assert store.records("synthetic", versions[-1]) == previous
            assert store.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
            return {"records_per_snapshot": size, "snapshots": snapshots, "revision_fraction": 0.01,
                    "median_ingest_ms": round(1000 * statistics.median(persists), 3),
                    "median_diff_ms": round(1000 * statistics.median(compares), 3),
                    "reconstruct_ms": round(1000 * read_seconds, 3),
                    "prune_ms": round(1000 * prune_seconds, 3),
                    "database_bytes_before_prune": bytes_before,
                    "database_bytes_after_prune": path.stat().st_size,
                    "rows_before": before, "rows_after": after, "reconstruction_verified": True}
        finally:
            store.close()


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path, default=Path("experiments/cache/storage-scale.json"))
    args = p.parse_args()
    result = {"workload": "8 versions; change 1% of records per transition; keep last four",
              "python": platform.python_version(), "platform": platform.platform(),
              "measurements": [workload(n) for n in (100, 1000, 10000)]}
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps(result, indent=2))

if __name__ == "__main__":
    main()
