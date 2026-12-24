"""Run a monitoring cycle and emit JSON/HTML evidence."""
from __future__ import annotations

import argparse
import json
import os
from urllib.parse import quote
from pathlib import Path

from .monitor import run
from .report import html_report
from .storage import Store


def atomic_write(path, content):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(content, encoding="utf-8")
    temp.replace(path)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, required=True)
    parser.add_argument("--db", type=Path, default=Path("veridrift.sqlite"))
    parser.add_argument("--json", type=Path, default=Path("reports/latest.json"))
    parser.add_argument("--html", type=Path, default=Path("reports/index.html"))
    parser.add_argument("--pause", type=float, default=1)
    parser.add_argument("--strict", action="store_true", help="exit 1 for any non-passing check")
    args = parser.parse_args()
    if args.pause < 0:
        parser.error("--pause must be nonnegative")
    config = json.loads(args.config.read_text(encoding="utf-8"))
    args.db.parent.mkdir(parents=True, exist_ok=True)
    store = Store(args.db)
    try:
        result = run(config, store, pause=args.pause)
    finally:
        store.close()
    atomic_write(args.json, json.dumps(result, indent=2, ensure_ascii=False) + "\n")
    atomic_write(args.html, html_report(result, quote(os.path.relpath(args.json.resolve(), args.html.resolve().parent))))
    for outcome in result["sources"]:
        print(f'{outcome["source"]}: {outcome["status"]}, records={outcome.get("record_count", "n/a")}, adaptive={outcome.get("adaptive", {}).get("status", "not configured")}')
    for outcome in result["reconciliation"]:
        print(f'{outcome["name"]}: {outcome["status"]}')
    if args.strict and (
        any(item["status"] != "pass" for item in result["sources"] + result["reconciliation"])
        or any(item.get("adaptive", {}).get("status", "clear") != "clear" for item in result["sources"])
    ):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
