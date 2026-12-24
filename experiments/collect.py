"""Bounded, reproducible captures of public sources. No API keys."""
from __future__ import annotations

import argparse
import hashlib
import json
import time
from datetime import datetime, timezone, timedelta
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
CACHE = ROOT / "cache"
RESULTS = ROOT / "results"
AGENT = "DataSentinel-feasibility/0.1 (https://github.com/sharmadivit20-blip)"
EMPLOY_URL = (
    "https://www.philadelphiafed.org/-/media/FRBP/Assets/Surveys-And-Data/"
    "real-time-data/data-files/xlsx/employMvMd.xlsx"
    "?hash=A6D136FEA6973CAB4E1B80A58725AFC1&sc_lang=en"
)
WIKI_BASE = "https://wikimedia.org/api/rest_v1/metrics/pageviews/aggregate/en.wikipedia"
USGS_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/2.5_day.geojson"


def utc_now():
    return datetime.now(timezone.utc).isoformat()


def sha256(payload):
    return hashlib.sha256(payload).hexdigest()


def capture(name, url, *, max_bytes=4_000_000, suffix="json"):
    CACHE.mkdir(exist_ok=True)
    started = time.monotonic()
    retrieved_at = utc_now()
    request = Request(url, headers={"User-Agent": AGENT, "Accept": "*/*"})
    with urlopen(request, timeout=30) as response:
        payload = response.read(max_bytes + 1)
        if len(payload) > max_bytes:
            raise ValueError(f"{name}: response exceeds {max_bytes} bytes")
        metadata = {
            "source": name,
            "url": url,
            "retrieved_at_utc": retrieved_at,
            "http_status": response.status,
            "content_type": response.headers.get("Content-Type"),
            "etag": response.headers.get("ETag"),
            "last_modified": response.headers.get("Last-Modified"),
            "size_bytes": len(payload),
            "elapsed_ms": round((time.monotonic() - started) * 1000, 1),
            "sha256": sha256(payload),
        }
    filepath = CACHE / f"{name}.{suffix}"
    filepath.write_bytes(payload)
    metadata["cache_file"] = filepath.name
    return metadata


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", action="store_true", help="Download the payroll vintage workbook")
    parser.add_argument("--history", action="store_true", help="Download four Wikimedia 2025 series")
    parser.add_argument("--live", action="store_true", help="Fetch two current sources")
    parser.add_argument("--label", default="a", choices=("a", "b"))
    args = parser.parse_args()
    if not (args.archive or args.history or args.live):
        parser.error("choose --archive, --history, or --live")
    requests = []
    if args.archive:
        requests.append(("employ", EMPLOY_URL, "xlsx", 15_000_000))
    if args.history:
        for access in ("all-access", "desktop", "mobile-app", "mobile-web"):
            requests.append((f"wiki_2025_{access}", f"{WIKI_BASE}/{access}/user/daily/2025010100/2025123100", "json", 1_000_000))
    if args.live:
        yesterday = datetime.now(timezone.utc).date() - timedelta(days=2)
        start = yesterday - timedelta(days=13)
        date_format = "%Y%m%d00"
        requests.extend([
            (f"usgs_live_{args.label}", USGS_URL, "json", 2_000_000),
            (f"wiki_live_{args.label}", f"{WIKI_BASE}/all-access/user/daily/{start.strftime(date_format)}/{yesterday.strftime(date_format)}", "json", 1_000_000),
        ])
    CACHE.mkdir(exist_ok=True)
    manifest_path = CACHE / "capture_manifest.json"
    manifest = json.loads(manifest_path.read_text()) if manifest_path.exists() else {}
    failures = []
    for name, url, suffix, limit in requests:
        try:
            result = capture(name, url, suffix=suffix, max_bytes=limit)
            manifest[name] = result
            print(f"{name}: HTTP {result['http_status']}, {result['size_bytes']} bytes", flush=True)
        except (OSError, ValueError) as exc:
            failures.append(name)
            print(f"{name}: {type(exc).__name__}: {exc}", flush=True)
        time.sleep(1.5)
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
    if failures:
        raise SystemExit(f"Unsuccessful captures: {', '.join(failures)}")


if __name__ == "__main__":
    main()
