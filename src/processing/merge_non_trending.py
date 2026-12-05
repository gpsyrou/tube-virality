"""Merge all raw non-trending ("non-viral" control group) JSON files into one flat table.

Each raw file is saved by ``src/collection/non_trending.py`` as
``assets/meta/non_trending/non_trending_videos_<CC>_<YYYYMMDD>.json``. It holds
``fetched_at``, ``region``, ``cohort``, a ``sampling`` summary, and an ``items``
list of ``videos.list`` results (snippet, statistics, contentDetails, status)
where every item carries a ``_meta`` block with its sampling window.

Output: one row per (video, country, snapshot). The first columns are the same
as merge_trending.py (with ``cohort = "non_trending"`` and an empty
``trending_rank``), so the two outputs can be stacked into one viral vs.
non-viral dataset. Extra columns cover contentDetails, status and the sampling
window. Rows are streamed to disk in batches.

Usage (from the repo root):
    python src/processing/merge_non_trending.py --output db/ods/non_trending_merged.parquet
    python src/processing/merge_non_trending.py --output /tmp/sample.csv --limit 20

The output format follows the file extension: .parquet (needs pyarrow), .csv or .jsonl.
"""

import os
import re
import sys
from typing import Iterator, Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from merge_common import (BASE_SCHEMA, REPO_ROOT, base_row, load_config, main,  # noqa: E402
                          read_raw_file, to_ts, unique_items)

SCHEMA = BASE_SCHEMA + [
    ("duration_seconds", "int"),
    ("definition", "string"),       # hd / sd
    ("caption", "bool"),
    ("licensed_content", "bool"),
    ("privacy_status", "string"),
    ("made_for_kids", "bool"),
    ("embeddable", "bool"),
    ("public_stats_viewable", "bool"),
    ("sampling_window_start", "timestamp"),
    ("sampling_window_end", "timestamp"),
    ("source_file", "string"),
]

# ISO 8601 durations as YouTube returns them, e.g. PT1M58S, PT2H3M, P1DT4H
DURATION_RE = re.compile(
    r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?)?$"
)


def duration_seconds(value: Optional[str]) -> Optional[int]:
    m = DURATION_RE.match(value or "")
    if not m:
        return None
    d, h, mi, s = (int(m[g] or 0) for g in ("d", "h", "m", "s"))
    return ((d * 24 + h) * 60 + mi) * 60 + s


def to_bool(value) -> Optional[bool]:
    if isinstance(value, bool) or value is None:
        return value
    return str(value).lower() == "true"  # caption is the string "true"/"false"


def parse_file(path: str) -> Iterator[dict]:
    """Yield one flat row per video in a raw non-trending file."""
    payload, country, fetched_at = read_raw_file(path)
    for _, item in unique_items(payload):
        details = item.get("contentDetails", {})
        status = item.get("status", {})
        meta = item.get("_meta", {})

        row = base_row(item, "non_trending", meta.get("region") or country, fetched_at, rank=None)
        row.update({
            "duration_seconds": duration_seconds(details.get("duration")),
            "definition": details.get("definition"),
            "caption": to_bool(details.get("caption")),
            "licensed_content": to_bool(details.get("licensedContent")),
            "privacy_status": status.get("privacyStatus"),
            "made_for_kids": to_bool(status.get("madeForKids")),
            "embeddable": to_bool(status.get("embeddable")),
            "public_stats_viewable": to_bool(status.get("publicStatsViewable")),
            "sampling_window_start": to_ts(meta.get("window_start")),
            "sampling_window_end": to_ts(meta.get("window_end")),
            "source_file": os.path.basename(path),
        })
        yield row


if __name__ == "__main__":
    config = load_config()
    main(
        parse_file, SCHEMA, __doc__,
        default_input=os.path.join(REPO_ROOT, config["NON_TRENDING_METADATA_LOC"]),
        default_output=os.path.join(REPO_ROOT, config["TRENDING_ODS_DIR"], "non_trending_merged.parquet"),
    )
