"""Upload the merged trending and non-trending Parquet files to a Hugging Face dataset repo.

Both files go up in one commit, so the dataset never shows one cohort updated and the
other stale. The dataset repo is created on the first run if it does not exist yet, and
a starter dataset card (README.md) is added once; after that the card is left alone so
it can be edited on the Hub.

Authentication uses the HF_TOKEN environment variable (a token with write access).

Usage (from the repo root):
    python src/processing/publish_to_hf.py --repo-id <user>/<dataset> \\
        --trending db/ods/trending_merged.parquet \\
        --non-trending db/ods/non_trending_merged.parquet
"""

import argparse
import logging
import os
from datetime import datetime, timezone

from huggingface_hub import CommitOperationAdd, HfApi

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("publish_to_hf")

TRENDING_PATH = "data/trending.parquet"
NON_TRENDING_PATH = "data/non_trending.parquet"

DATASET_CARD = f"""---
license: other
pretty_name: Tube Virality
configs:
- config_name: trending
  data_files: {TRENDING_PATH}
  default: true
- config_name: non_trending
  data_files: {NON_TRENDING_PATH}
---

# Tube Virality

Daily snapshots of YouTube videos across 30 countries, collected with the YouTube Data API
by [gpsyrou/tube-virality](https://github.com/gpsyrou/tube-virality).

- `trending`: the "most popular" chart for each country, one row per (video, country, snapshot).
- `non_trending`: a control group of recently published videos that were not trending on the
  sampling day, with the same leading columns plus content details and sampling-window info.

Both files are rebuilt from the raw JSON and replaced every day after collection finishes.

```python
from datasets import load_dataset

trending = load_dataset("{{repo_id}}", "trending", split="train")
non_trending = load_dataset("{{repo_id}}", "non_trending", split="train")
```
"""


def parse_args() -> argparse.Namespace:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--repo-id", default=os.environ.get("HF_DATASET_REPO"),
                   help="Dataset repo, e.g. user/tube-virality (default: $HF_DATASET_REPO)")
    p.add_argument("--trending", required=True, help="Merged trending Parquet file")
    p.add_argument("--non-trending", required=True, help="Merged non-trending Parquet file")
    p.add_argument("--public", action="store_true",
                   help="Create the repo as public if it does not exist (default: private)")
    return p.parse_args()


def main() -> None:
    args = parse_args()
    if not args.repo_id:
        raise SystemExit("No dataset repo given. Pass --repo-id or set HF_DATASET_REPO.")
    if not os.environ.get("HF_TOKEN"):
        raise SystemExit("HF_TOKEN is not set.")
    for path in (args.trending, args.non_trending):
        if not os.path.isfile(path):
            raise SystemExit(f"Missing file: {path}")

    api = HfApi()
    api.create_repo(args.repo_id, repo_type="dataset", private=not args.public, exist_ok=True)

    operations = [
        CommitOperationAdd(path_in_repo=TRENDING_PATH, path_or_fileobj=args.trending),
        CommitOperationAdd(path_in_repo=NON_TRENDING_PATH, path_or_fileobj=args.non_trending),
    ]
    if not api.file_exists(args.repo_id, "README.md", repo_type="dataset"):
        card = DATASET_CARD.replace("{repo_id}", args.repo_id).encode("utf-8")
        operations.append(CommitOperationAdd(path_in_repo="README.md", path_or_fileobj=card))

    today = datetime.now(timezone.utc).date().isoformat()
    commit = api.create_commit(
        repo_id=args.repo_id, repo_type="dataset", operations=operations,
        commit_message=f"Daily update [{today}]",
    )
    log.info("Published to %s", commit.commit_url)


if __name__ == "__main__":
    main()
