"""Merge all raw trending-video ("viral") JSON files into one flat table.

Each raw file is one YouTube API ``videos.list(chart="mostPopular")`` response
for one country on one day, saved by ``src/collection/trending.py`` as
``assets/meta/trending/trending_videos_<CC>_<YYYYMMDD>.json``.

Output: one row per (video, country, snapshot), with the country and snapshot
date taken from the filename (or from ``region`` / ``fetched_at`` in the
payload when present). Rows are streamed to disk in batches, so the full
dataset never has to fit in memory. Columns are the same as
merge_non_trending.py (``merge_common.SCHEMA``), so the two outputs can be
stacked. Files saved before the collector stored contentDetails, status and
the fetch time get those from ``src/collection/backfill_trending.py``.

Usage (from the repo root):
    python src/processing/merge_trending.py --output db/ods/trending_merged.parquet
    python src/processing/merge_trending.py --output /tmp/sample.csv --limit 50
    python src/processing/merge_trending.py --output out.parquet --countries US GB --since 2025-06-01

The output format follows the file extension: .parquet (needs pyarrow), .csv or .jsonl.
"""

import os
import sys
from typing import Iterator

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_common import (REPO_ROOT, SCHEMA, base_row, extra_row, load_config,  # noqa: E402
                          main, read_raw_file, unique_items)


def parse_file(path: str) -> Iterator[dict]:
    """Yield one flat row per video in a raw trending file."""
    payload, country, fetched_at = read_raw_file(path)
    for position, item in unique_items(payload):
        rank = item.get("_meta", {}).get("rank", position)
        row = base_row(item, "trending", country, fetched_at, rank)
        row.update(extra_row(item, payload, fetched_at, path))
        yield row


if __name__ == "__main__":
    config = load_config()
    main(
        parse_file, SCHEMA, __doc__,
        default_input=os.path.join(REPO_ROOT, config["TRENDING_METADATA_LOC"]),
        default_output=os.path.join(REPO_ROOT, config["TRENDING_ODS_DIR"], "trending_merged.parquet"),
    )
