"""Merge all raw trending-video JSON files into one flat table.

Each raw file is one YouTube API ``videos.list(chart="mostPopular")`` response
for one country on one day, saved by ``src/collection/trending.py`` as
``assets/meta/trending/trending_videos_<CC>_<YYYYMMDD>.json``.

Output: one row per (video, country, snapshot), with the country and snapshot
date taken from the filename (or from ``region`` / ``fetched_at`` in the
payload when present). Rows are streamed to disk in batches, so the full
dataset never has to fit in memory.

Usage (from the repo root):
    python src/processing/merge_trending.py --output db/ods/trending_merged.parquet
    python src/processing/merge_trending.py --output /tmp/sample.csv --limit 50
    python src/processing/merge_trending.py --output out.parquet --countries US GB --since 2025-06-01

The output format follows the file extension: .parquet (needs pyarrow), .csv or .jsonl.
"""

import argparse
import csv
import glob
import json
import logging
import os
import re
from datetime import date, datetime, timezone
from typing import Iterable, Iterator, List, Optional

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("merge_trending")

REPO_ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "../.."))
DEFAULT_CONFIG = os.path.join(REPO_ROOT, "config.json")

# trending_videos_AR_20250322.json, plus the "_US__20250322" and "_US_20250322T120000Z" variants
FILENAME_RE = re.compile(r"_(?P<country>[A-Z]{2})_+(?P<date>\d{8})(?:T(?P<time>\d{6})Z)?\.json$")

# Output schema, in column order. Types are used for the Parquet schema.
SCHEMA = [
    ("snapshot_date", "date"),
    ("fetched_at", "timestamp"),
    ("country_code", "string"),
    ("trending_rank", "int"),
    ("video_id", "string"),
    ("published_at", "timestamp"),
    ("age_hours", "float"),
    ("channel_id", "string"),
    ("channel_title", "string"),
    ("title", "string"),
    ("description", "string"),
    ("tags", "string"),  # JSON-encoded list, so it survives CSV
    ("category_id", "string"),
    ("default_language", "string"),
    ("default_audio_language", "string"),
    ("live_broadcast_content", "string"),
    ("view_count", "int"),
    ("like_count", "int"),     # null when likes are hidden
    ("comment_count", "int"),  # null when comments are disabled
    ("thumbnail_url", "string"),
    ("source_file", "string"),
]
COLUMNS = [name for name, _ in SCHEMA]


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


def _to_int(value) -> Optional[int]:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _to_ts(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00")).astimezone(timezone.utc)


def parse_file(path: str) -> Iterator[dict]:
    """Yield one flat row per video in a raw trending file."""
    name = os.path.basename(path)
    m = FILENAME_RE.search(name)
    with open(path, "r", encoding="utf-8") as f:
        payload = json.load(f)

    country = payload.get("region") or m["country"]
    fetched_at = _to_ts(payload.get("fetched_at"))
    if fetched_at is None:  # current files have no fetch time: use the filename date/time
        stamp = m["date"] + (m["time"] or "000000")
        fetched_at = datetime.strptime(stamp, "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)

    seen = set()
    for position, item in enumerate(payload.get("items", []), start=1):
        video_id = item.get("id")
        if not video_id or video_id in seen:
            continue
        seen.add(video_id)

        snippet = item.get("snippet", {})
        stats = item.get("statistics", {})
        thumbs = snippet.get("thumbnails", {})
        published_at = _to_ts(snippet.get("publishedAt"))

        yield {
            "snapshot_date": fetched_at.date(),
            "fetched_at": fetched_at,
            "country_code": country,
            "trending_rank": item.get("_meta", {}).get("rank", position),
            "video_id": video_id,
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
            "view_count": _to_int(stats.get("viewCount")),
            "like_count": _to_int(stats.get("likeCount")),
            "comment_count": _to_int(stats.get("commentCount")),
            "thumbnail_url": (thumbs.get("high") or thumbs.get("default") or {}).get("url"),
            "source_file": name,
        }


def iter_rows(files: Iterable[str], stats: dict) -> Iterator[dict]:
    for i, path in enumerate(files, start=1):
        try:
            rows = list(parse_file(path))
        except Exception as e:  # a bad file should not stop a 6 GB run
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
    def __init__(self, path: str):
        import pyarrow as pa
        import pyarrow.parquet as pq

        types = {
            "string": pa.string(), "int": pa.int64(), "float": pa.float64(),
            "date": pa.date32(), "timestamp": pa.timestamp("s", tz="UTC"),
        }
        self.pa = pa
        self.schema = pa.schema([(n, types[t]) for n, t in SCHEMA])
        self.writer = pq.ParquetWriter(path, self.schema, compression="zstd")

    def write(self, batch: List[dict]) -> None:
        self.writer.write_table(self.pa.Table.from_pylist(batch, schema=self.schema))

    def close(self) -> None:
        self.writer.close()


class CsvSink:
    def __init__(self, path: str):
        self.f = open(path, "w", encoding="utf-8", newline="")
        self.writer = csv.DictWriter(self.f, fieldnames=COLUMNS)
        self.writer.writeheader()

    def write(self, batch: List[dict]) -> None:
        self.writer.writerows(batch)

    def close(self) -> None:
        self.f.close()


class JsonlSink:
    def __init__(self, path: str):
        self.f = open(path, "w", encoding="utf-8")

    def write(self, batch: List[dict]) -> None:
        for row in batch:
            self.f.write(json.dumps(row, ensure_ascii=False, default=str) + "\n")

    def close(self) -> None:
        self.f.close()


SINKS = {".parquet": ParquetSink, ".csv": CsvSink, ".jsonl": JsonlSink}


# ---------- run ----------
def run(input_dir: str, output: str, countries=None, since=None, until=None,
        limit=None, batch_size: int = 20_000) -> dict:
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
    sink = SINKS[ext](tmp_path)
    try:
        for batch in batched(iter_rows(files, stats), batch_size):
            sink.write(batch)
    finally:
        sink.close()
    os.replace(tmp_path, output)

    log.info("Done: %d files, %d rows, %d failed -> %s",
             stats["files"], stats["rows"], len(stats["failed"]), output)
    return stats


def parse_args() -> argparse.Namespace:
    with open(DEFAULT_CONFIG, "r", encoding="utf-8") as f:
        config = json.load(f)
    default_input = os.path.join(REPO_ROOT, config["TRENDING_METADATA_LOC"])
    default_output = os.path.join(REPO_ROOT, config["TRENDING_ODS_DIR"], "trending_merged.parquet")

    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--input-dir", default=default_input, help="Folder of raw trending JSON files")
    p.add_argument("--output", default=default_output, help="Output file: .parquet, .csv or .jsonl")
    p.add_argument("--countries", nargs="+", help="Only these country codes, e.g. US GB")
    p.add_argument("--since", type=date.fromisoformat, help="First snapshot date, YYYY-MM-DD")
    p.add_argument("--until", type=date.fromisoformat, help="Last snapshot date, YYYY-MM-DD")
    p.add_argument("--limit", type=int, help="Only the first N files (for a quick test)")
    p.add_argument("--batch-size", type=int, default=20_000, help="Rows per write")
    return p.parse_args()


if __name__ == "__main__":
    args = parse_args()
    run(args.input_dir, args.output, args.countries, args.since, args.until, args.limit, args.batch_size)
