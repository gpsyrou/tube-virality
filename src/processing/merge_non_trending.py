"""Merge all raw non-trending ("non-viral" control group) JSON files into one flat table.

Each raw file is saved by ``src/collection/non_trending.py`` as
``assets/meta/non_trending/non_trending_videos_<CC>_<YYYYMMDD>.json``. It holds
``fetched_at``, ``region``, ``cohort``, a ``sampling`` summary, and an ``items``
list of ``videos.list`` results (snippet, statistics, contentDetails, status)
where every item carries a ``_meta`` block with its sampling window.

Output: one row per (video, country, snapshot), with the same columns as
merge_trending.py (``merge_common.SCHEMA``; ``cohort = "non_trending"`` and an
empty ``trending_rank``), so the two outputs can be stacked into one viral vs.
non-viral dataset. Rows are streamed to disk in batches.

Usage (from the repo root):
    python src/processing/merge_non_trending.py --output db/ods/non_trending_merged.parquet
    python src/processing/merge_non_trending.py --output /tmp/sample.csv --limit 20

The output format follows the file extension: .parquet (needs pyarrow), .csv or .jsonl.
"""

import os
import sys
from typing import Iterator

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_common import (REPO_ROOT, SCHEMA, base_row, extra_row, load_config,  # noqa: E402
                          main, read_raw_file, unique_items)


def parse_file(path: str) -> Iterator[dict]:
    """Yield one flat row per video in a raw non-trending file."""
    payload, country, fetched_at = read_raw_file(path)
    for _, item in unique_items(payload):
        meta = item.get("_meta", {})
        row = base_row(item, "non_trending", meta.get("region") or country, fetched_at, rank=None)
        row.update(extra_row(item, payload, fetched_at, path))
        yield row


if __name__ == "__main__":
    config = load_config()
    main(
        parse_file, SCHEMA, __doc__,
        default_input=os.path.join(REPO_ROOT, config["NON_TRENDING_METADATA_LOC"]),
        default_output=os.path.join(REPO_ROOT, config["TRENDING_ODS_DIR"], "non_trending_merged.parquet"),
    )
