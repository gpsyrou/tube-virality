"""
One-off backfill for trending files saved before trending.py fetched the full parts.

Until December 2026 the trending collector requested only ``snippet,statistics`` and
did not record when it ran. This script brings those raw files up to the current
format, so the merged trending table has the same columns as the non-trending one:

1. Fetch time. The trending collector runs seconds before the non-trending sampler
   in the same daily job, and every non-trending file stores ``fetched_at``. The
   earliest non-trending ``fetched_at`` of the same day is used as the trending fetch
   time, and the file is marked ``fetched_at_estimated: true``. If a day has no
   non-trending file, no fetch time is set and the merge keeps using the filename date.
2. contentDetails and status. Every unique video id is re-fetched once with
   ``videos.list(part="contentDetails,status", id=...)`` in batches of 50 (1 quota unit
   per batch). These fields rarely change after publishing (duration, definition,
   captions, made-for-kids), but they reflect the day of the backfill, so each item gets
   ``_meta.details_fetched_at``. Statistics are NOT re-fetched: the stored view, like
   and comment counts stay as they were on the trending day. Videos that were deleted
   or made private since are marked ``_meta.details_missing: true``.
3. Each item gets the same ``_meta`` block the collector writes now (cohort, rank,
   region, fetched_at), and the file gets top-level ``fetched_at``, ``region`` and
   ``cohort``.

Files that already have contentDetails on their items are skipped, so the script is
safe to run again. Nothing is written unless every batch was fetched: if the quota
runs out midway, the script exits with an error and the files stay as they were.

Usage (from the repo root):
    python src/collection/backfill_trending.py --dry-run   # counts only, no API calls
    python src/collection/backfill_trending.py             # needs YOUTUBE_API_KEY
"""

import argparse
import glob
import json
import logging
import os
import re
import sys
import time
from datetime import datetime, timezone
from typing import Dict, List, Optional

from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("backfill_trending")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
CONFIG_PATH = os.path.join(REPO_ROOT, "config.json")
FILENAME_RE = re.compile(r"_(?P<country>[A-Z]{2})_+(?P<date>\d{8})\.json$")
DETAIL_PARTS = "contentDetails,status"


def needs_backfill(payload: dict) -> bool:
    items = payload.get("items", [])
    return bool(items) and not any("contentDetails" in item for item in items)


def earliest_non_trending_fetch(non_trending_dir: str) -> Dict[str, str]:
    """{YYYYMMDD: earliest fetched_at among that day's non-trending files}."""
    earliest: Dict[str, str] = {}
    for path in glob.glob(os.path.join(non_trending_dir, "*.json")):
        m = FILENAME_RE.search(os.path.basename(path))
        if not m:
            continue
        with open(path, "r", encoding="utf-8") as f:
            fetched_at = json.load(f).get("fetched_at")
        if not fetched_at:
            continue
        ts = datetime.fromisoformat(fetched_at).astimezone(timezone.utc)
        current = earliest.get(m["date"])
        if current is None or ts < datetime.fromisoformat(current):
            earliest[m["date"]] = ts.isoformat()
    return earliest


def fetch_details(api_key: str, video_ids: List[str]) -> Dict[str, dict]:
    """{video_id: item with contentDetails and status}. Raises if any batch fails."""
    from googleapiclient.discovery import build
    from googleapiclient.errors import HttpError

    youtube = build("youtube", "v3", developerKey=api_key, cache_discovery=False)
    found: Dict[str, dict] = {}
    batches = range(0, len(video_ids), 50)
    for n, i in enumerate(batches, start=1):
        request = youtube.videos().list(part=DETAIL_PARTS, id=",".join(video_ids[i:i + 50]), maxResults=50)
        for attempt in range(3):
            try:
                resp = request.execute()
                break
            except HttpError as e:
                if e.resp.status >= 500 and attempt < 2:
                    time.sleep(2 ** attempt)
                    continue
                raise
        for item in resp.get("items", []):
            found[item["id"]] = item
        if n % 100 == 0:
            log.info("Fetched %d of %d batches", n, len(batches))
    return found


def backfill_payload(payload: dict, country: str, fetched_at: Optional[str],
                     details: Dict[str, dict], details_fetched_at: str) -> int:
    """Updates one raw trending payload in place. Returns the number of items without details."""
    missing = 0
    for rank, item in enumerate(payload.get("items", []), start=1):
        meta = {"cohort": "trending", "rank": rank, "region": country, "fetched_at": fetched_at}
        found = details.get(item.get("id"))
        if found:
            item["contentDetails"] = found.get("contentDetails", {})
            item["status"] = found.get("status", {})
            meta["details_fetched_at"] = details_fetched_at
        else:
            meta["details_missing"] = True
            missing += 1
        item["_meta"] = {**meta, **item.get("_meta", {})}
    header = {"fetched_at": fetched_at, "fetched_at_estimated": True, "region": country, "cohort": "trending"}
    if fetched_at is None:
        del header["fetched_at"]
    rest = {k: v for k, v in payload.items() if k not in header}
    payload.clear()
    payload.update({**header, **rest})
    return missing


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--dry-run", action="store_true", help="Report what would change, without API calls or writes")
    p.add_argument("--limit", type=int, help="Only the first N files that need a backfill (for a quick test)")
    args = p.parse_args()

    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        config = json.load(f)
    trending_dir = os.path.join(REPO_ROOT, config["TRENDING_METADATA_LOC"])
    non_trending_dir = os.path.join(REPO_ROOT, config["NON_TRENDING_METADATA_LOC"])

    todo = []
    for path in sorted(glob.glob(os.path.join(trending_dir, "*.json"))):
        m = FILENAME_RE.search(os.path.basename(path))
        if not m:
            log.warning("Skipping file with unexpected name: %s", os.path.basename(path))
            continue
        with open(path, "r", encoding="utf-8") as f:
            payload = json.load(f)
        if needs_backfill(payload):
            todo.append((path, m["country"], m["date"], payload))
    if args.limit:
        todo = todo[:args.limit]

    video_ids = sorted({item["id"] for *_, payload in todo for item in payload["items"] if item.get("id")})
    fetch_times = earliest_non_trending_fetch(non_trending_dir)
    no_time = sorted({d for _, _, d, _ in todo if d not in fetch_times})
    log.info("%d files need a backfill: %d unique videos, %d API calls (%d quota units)",
             len(todo), len(video_ids), -(-len(video_ids) // 50), -(-len(video_ids) // 50))
    if no_time:
        log.warning("No non-trending fetch time for %d days, fetched_at left unset: %s", len(no_time), no_time)
    if args.dry_run or not todo:
        return

    api_key = os.getenv("YOUTUBE_API_KEY")
    if not api_key:
        log.error("YOUTUBE_API_KEY environment variable not set.")
        sys.exit(1)

    details_fetched_at = datetime.now(timezone.utc).isoformat()
    details = fetch_details(api_key, video_ids)  # raises before any file is written
    log.info("Got details for %d of %d videos", len(details), len(video_ids))

    missing = 0
    for path, country, date_str, payload in todo:
        missing += backfill_payload(payload, country, fetch_times.get(date_str), details, details_fetched_at)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=4)
    log.info("Backfilled %d files; %d trending rows have no details (video deleted or private)", len(todo), missing)


if __name__ == "__main__":
    main()
