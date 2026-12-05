"""Shared building blocks for the raw-JSON merge pipelines.

Used by merge_trending.py (viral set) and merge_non_trending.py (control set).
Both raw formats are YouTube ``videos.list`` responses saved one file per
country per day as ``<prefix>_<CC>_<YYYYMMDD>.json``, so the filename parsing,
the video columns, the batching and the output writers live here. Both
pipelines write the same SCHEMA, so their outputs can be stacked directly.
"""

import argparse
import csv
import glob
import json
import logging
import os
import re
from datetime import date, datetime, timezone
from typing import Callable, Iterable, Iterator, List, Optional, Tuple

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("merge")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
CONFIG_PATH = os.path.join(REPO_ROOT, "config.json")

# ..._AR_20250322.json, plus the "_US__20250322" and "_US_20250322T120000Z" variants
FILENAME_RE = re.compile(r"_(?P<country>[A-Z]{2})_+(?P<date>\d{8})(?:T(?P<time>\d{6})Z)?\.json$")

Schema = List[Tuple[str, str]]

# Columns shared by every cohort, in order. Pipelines append their own extras.
BASE_SCHEMA: Schema = [
    ("cohort", "string"),         # "trending" or "non_trending"
    ("snapshot_date", "date"),
    ("fetched_at", "timestamp"),
    ("country_code", "string"),
    ("trending_rank", "int"),     # null for non-trending videos
    ("video_id", "string"),
    ("published_at", "timestamp"),
    ("age_hours", "float"),
    ("channel_id", "string"),
    ("channel_title", "string"),
    ("title", "string"),
    ("description", "string"),
    ("tags", "string"),           # JSON-encoded list, so it survives CSV
    ("category_id", "string"),
    ("default_language", "string"),
    ("default_audio_language", "string"),
    ("live_broadcast_content", "string"),
    ("view_count", "int"),
    ("like_count", "int"),        # null when likes are hidden
    ("comment_count", "int"),     # null when comments are disabled
    ("thumbnail_url", "string"),
]


# contentDetails, status and collection metadata. Same columns for both cohorts; a value
# is null when the raw item does not have it (e.g. sampling window for trending videos).
EXTRA_SCHEMA: Schema = [
    ("duration_seconds", "int"),
    ("definition", "string"),       # hd / sd
    ("caption", "bool"),
    ("licensed_content", "bool"),
    ("privacy_status", "string"),
    ("made_for_kids", "bool"),
    ("embeddable", "bool"),
    ("public_stats_viewable", "bool"),
    ("fetched_at_estimated", "bool"),     # true when fetched_at was not recorded at collection time
    ("details_fetched_at", "timestamp"),  # when contentDetails/status were fetched (later if backfilled)
    ("sampling_window_start", "timestamp"),  # non-trending only
    ("sampling_window_end", "timestamp"),    # non-trending only
    ("source_file", "string"),
]

SCHEMA: Schema = BASE_SCHEMA + EXTRA_SCHEMA

# ISO 8601 durations as YouTube returns them, e.g. PT1M58S, PT2H3M, P1DT4H
DURATION_RE = re.compile(
    r"^P(?:(?P<d>\d+)D)?(?:T(?:(?P<h>\d+)H)?(?:(?P<m>\d+)M)?(?:(?P<s>\d+)S)?)?$"
)


# ---------- helpers ----------
def load_config() -> dict:
    with open(CONFIG_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def to_int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def to_bool(value) -> Optional[bool]:
    if isinstance(value, bool) or value is None:
        return value
    return str(value).lower() == "true"  # caption is the string "true"/"false"


def duration_seconds(value: Optional[str]) -> Optional[int]:
    m = DURATION_RE.match(value or "")
    if not m:
        return None
    d, h, mi, s = (int(m[g] or 0) for g in ("d", "h", "m", "s"))
    return ((d * 24 + h) * 60 + mi) * 60 + s


def to_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def read_raw_file(path: str):
    """Returns (payload, country, fetched_at) for one raw file.

    Country and fetch time come from the payload when present, otherwise from the filename.
    """
    m = FILENAME_RE.search(os.path.basename(path))
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)
    country = payload.get("region") or m["country"]
    fetched_at = to_ts(payload.get("fetched_at"))
    if fetched_at is None:
        stamp = m["date"] + (m["time"] or "000000")
        fetched_at = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    return payload, country, fetched_at


def unique_items(payload: dict) -> Iterator[Tuple[int, dict]]:
    """(position, item) for each item, skipping missing or repeated video ids."""
    seen = set()
    for position, item in enumerate(payload.get("items", []), start=1):
        video_id = item.get("id")
        if video_id and video_id not in seen:
            seen.add(video_id)
            yield position, item


def base_row(item: dict, cohort: str, country: str, fetched_at: datetime,
             rank: Optional[int]) -> dict:
    """The BASE_SCHEMA columns for one video item."""
    snippet = item.get("snippet", {})
    stats = item.get("statistics", {})
    thumbs = snippet.get("thumbnails", {})
    published_at = to_ts(snippet.get("publishedAt"))
    return {
        "cohort": cohort,
        "snapshot_date": fetched_at.date(),
        "fetched_at": fetched_at,
        "country_code": country,
        "trending_rank": rank,
        "video_id": item["id"],
        "published_at": published_at,
        "age_hours": (fetched_at - published_at).total_seconds() / 3600 if published_at else None,
        "channel_id": snippet.get("channelId"),
        "channel_title": snippet.get("channelTitle"),
        "title": snippet.get("title"),
        "description": snippet.get("description"),
        "tags": json.dumps(snippet.get("tags", []), ensure_ascii=False),
        "category_id": snippet.get("categoryId"),
        "default_language": snippet.get("defaultLanguage"),
        "default_audio_language": snippet.get("defaultAudioLanguage"),
        "live_broadcast_content": snippet.get("liveBroadcastContent"),
        "view_count": to_int(stats.get("viewCount")),
        "like_count": to_int(stats.get("likeCount")),
        "comment_count": to_int(stats.get("commentCount")),
        "thumbnail_url": (thumbs.get("high") or thumbs.get("default") or {}).get("url"),
    }


def extra_row(item: dict, payload: dict, fetched_at: datetime, path: str) -> dict:
    """The EXTRA_SCHEMA columns for one video item."""
    details = item.get("contentDetails", {})
    status = item.get("status", {})
    meta = item.get("_meta", {})
    has_details = bool(details or status)
    details_fetched_at = to_ts(meta.get("details_fetched_at")) or (fetched_at if has_details else None)
    return {
        "duration_seconds": duration_seconds(details.get("duration")),
        "definition": details.get("definition"),
        "caption": to_bool(details.get("caption")),
        "licensed_content": to_bool(details.get("licensedContent")),
        "privacy_status": status.get("privacyStatus"),
        "made_for_kids": to_bool(status.get("madeForKids")),
        "embeddable": to_bool(status.get("embeddable")),
        "public_stats_viewable": to_bool(status.get("publicStatsViewable")),
        "fetched_at_estimated": bool(payload.get("fetched_at_estimated")) or not payload.get("fetched_at"),
        "details_fetched_at": details_fetched_at,
        "sampling_window_start": to_ts(meta.get("window_start")),
        "sampling_window_end": to_ts(meta.get("window_end")),
        "source_file": os.path.basename(path),
    }


# ---------- extract ----------
def list_files(input_dir: str, countries: Optional[List[str]], since: Optional[date],
               until: Optional[date], limit: Optional[int]) -> List[str]:
    """Raw files to merge, sorted by date then country, after filters."""
    keyed = []
    for path in glob.glob(os.path.join(input_dir, "*.json")):
        m = FILENAME_RE.search(os.path.basename(path))
        if not m:
            log.warning("Skipping file with unexpected name: %s", os.path.basename(path))
            continue
        d = datetime.strptime(m["date"], "%Y%m%d").date()
        if countries and m["country"] not in countries:
            continue
        if (since and d < since) or (until and d > until):
            continue
        keyed.append((d, m["country"], path))
    keyed.sort()
    files = [p for _, _, p in keyed]
    return files[:limit] if limit else files


def iter_rows(files: Iterable[str], parse_file: Callable[[str], Iterable[dict]],
              stats: dict) -> Iterator[dict]:
    for i, path in enumerate(files, start=1):
        try:
            rows = list(parse_file(path))
        except Exception as e:  # one bad file should not stop a multi-GB run
            stats["failed"].append(os.path.basename(path))
            log.error("Failed to parse %s: %s", os.path.basename(path), e)
            continue
        stats["files"] += 1
        stats["rows"] += len(rows)
        if i % 1000 == 0:
            log.info("Parsed %d files, %d rows so far", i, stats["rows"])
        yield from rows


def batched(rows: Iterable[dict], size: int) -> Iterator[List[dict]]:
    batch = []
    for row in rows:
        batch.append(row)
        if len(batch) >= size:
            yield batch
            batch = []
    if batch:
        yield batch


# ---------- load ----------
class ParquetSink:
    def __init__(self, path: str, schema: Schema):
        import pyarrow as pa
        import pyarrow.parquet as pq

        types = {
            "string": pa.string(), "int": pa.int64(), "float": pa.float64(), "bool": pa.bool_(),
            "date": pa.date32(), "timestamp": pa.timestamp("s", tz="UTC"),
        }
        self.pa = pa
        self.schema = pa.schema([(n, types[t]) for n, t in schema])
        # Content-defined chunking (pyarrow >= 21) keeps unchanged rows byte-identical between
        # daily rebuilds, so Hugging Face's Xet storage only stores and uploads the new data.
        self.writer = pq.ParquetWriter(path, self.schema, compression="zstd",
                                       use_content_defined_chunking=True, write_page_index=True)

    def write(self, batch: List[dict]) -> None:
        self.writer.write_table(self.pa.Table.from_pylist(batch, schema=self.schema))

    def close(self) -> None:
        self.writer.close()


class CsvSink:
    def __init__(self, path: str, schema: Schema):
        self.f = open(path, "w", encoding="utf-8", newline="")
        self.writer = csv.DictWriter(self.f, fieldnames=[n for n, _ in schema])
        self.writer.writeheader()

    def write(self, batch: List[dict]) -> None:
        self.writer.writerows(batch)

    def close(self) -> None:
        self.f.close()


class JsonlSink:
    def __init__(self, path: str, schema: Schema):
        self.f = open(path, "w", encoding="utf-8")

    def write(self, batch: List[dict]) -> None:
        for row in batch:
            self.f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    def close(self) -> None:
        self.f.close()


SINKS = {".parquet": ParquetSink, ".csv": CsvSink, ".jsonl": JsonlSink}


# ---------- run ----------
def run(parse_file: Callable[[str], Iterable[dict]], schema: Schema, input_dir: str, output: str,
        countries=None, since=None, until=None, limit=None, batch_size: int = 20_000) -> dict:
    ext = os.path.splitext(output)[1].lower()
    if ext not in SINKS:
        raise ValueError(f"Unsupported output extension '{ext}'. Use one of {sorted(SINKS)}")

    files = list_files(input_dir, countries, since, until, limit)
    if not files:
        raise SystemExit("No input files matched the filters.")
    log.info("Merging %d files from %s into %s", len(files), input_dir, output)

    os.makedirs(os.path.dirname(os.path.abspath(output)), exist_ok=True)
    tmp_path = output + ".partial"  # only replace the output once the run succeeds
    stats = {"files": 0, "rows": 0, "failed": []}
    sink = SINKS[ext](tmp_path, schema)
    try:
        for batch in batched(iter_rows(files, parse_file, stats), batch_size):
            sink.write(batch)
    finally:
        sink.close()
    os.replace(tmp_path, output)

    log.info("Done: %d files, %d rows, %d failed -> %s",
             stats["files"], stats["rows"], len(stats["failed"]), output)
    return stats


def build_arg_parser(description: str, default_input: str, default_output: str) -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=description,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input-dir", default=default_input, help="Folder of raw JSON files")
    p.add_argument("--output", default=default_output, help="Output file: .parquet, .csv or .jsonl")
    p.add_argument("--countries", nargs="+", help="Only these country codes, e.g. US GB")
    p.add_argument("--since", type=date.fromisoformat, help="First snapshot date, YYYY-MM-DD")
    p.add_argument("--until", type=date.fromisoformat, help="Last snapshot date, YYYY-MM-DD")
    p.add_argument("--limit", type=int, help="Only the first N files (for a quick test)")
    p.add_argument("--batch-size", type=int, default=20_000, help="Rows per write")
    return p


def main(parse_file, schema: Schema, description: str, default_input: str, default_output: str) -> None:
    args = build_arg_parser(description, default_input, default_output).parse_args()
    run(parse_file, schema, args.input_dir, args.output, args.countries,
        args.since, args.until, args.limit, args.batch_size)
