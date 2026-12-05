# 🚀 Tube Virality: what makes a YouTube video trend?

![Python](https://img.shields.io/badge/-Python-000?&logo=Python)
![YouTube API](https://img.shields.io/badge/-YouTube_API-FF0000?&logo=youtube&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/-GitHub_Actions-2088FF?&logo=github-actions&logoColor=white)
![Hugging Face](https://img.shields.io/badge/-Hugging_Face-FFD21E?&logo=huggingface&logoColor=black)

**Tube Virality** collects YouTube video data every day across 30 countries and compares videos that make it onto YouTube's most popular (trending) chart with recent videos that do not. The goal is to understand **what separates a trending video from an ordinary popular one**, and later to **predict a video's chance of going viral** early in its life.

> **In one sentence:** a daily, automated dataset of *trending* vs *non-trending* YouTube videos, built so we can study and model virality.

---

## 📌 Table of contents

- [Why this project](#-why-this-project)
- [Where the project is today](#-where-the-project-is-today)
- [How it works](#️-how-it-works)
- [The data](#-the-data)
- [Defining video virality](#-defining-video-virality)
- [Known caveats](#️-known-caveats)
- [Early findings](#-early-findings)
- [Roadmap](#️-roadmap)
- [Getting started](#-getting-started)
- [Repository layout](#-repository-layout)
- [Technologies](#-technologies-utilized)

---

## 🎯 Why this project

Most YouTube datasets only contain videos that already trended. With only winners in the data, you cannot ask *why* they won. This project therefore collects two groups of videos on the same day, in the same countries:

| Cohort | What it is | Role |
|---|---|---|
| **Trending** | The top 50 videos of YouTube's `mostPopular` chart in each country | The "viral" group |
| **Non-trending** | Videos published in the last 48 hours in the same country that are **not** on any country's trending chart that day | The control group |

Comparing the two lets us look for the characteristics (category, engagement, metadata, timing, country) that correlate with trending, and later train a model on them.

### Key objectives

- ✅ **Collect data via the YouTube API:** trending videos, a control group of non-trending videos, and their statistics *(running daily)*
- ✅ **Build a historical database:** daily snapshots for both cohorts across 30 countries, published as a Hugging Face dataset *(running daily)*
- 🔄 **Identify virality patterns:** analyse which characteristics correlate with trending *(first exploratory analysis done)*
- ⏳ **Develop predictive models:** ML models that estimate a video's virality potential *(not started)*
- ⏳ **Provide actionable insights:** help content creators understand what drives virality *(not started)*

---

## 📍 Where the project is today

| Stage | Status |
|---|---|
| Daily collection of trending + non-trending videos (30 countries) | ✅ Running every day at 11:00 UTC via GitHub Actions |
| Merging raw JSON into two Parquet tables | ✅ `src/processing/merge_*.py` |
| Daily publish of both tables to Hugging Face | ✅ `.github/workflows/publish_hf_dataset.yml` |
| Exploratory data analysis | ✅ First pass in [`analysis/initial_eda.ipynb`](analysis/initial_eda.ipynb) |
| Viral / non-viral labels, feature engineering, models | ⏳ Next steps (see [Roadmap](#️-roadmap)) |

**Production data starts on 2026-10-10**, the first day both cohorts were collected. Older trending-only data (2025-03-22 to 2026-10-09) is kept in [`assets/historical/`](assets/historical) for reference but is not used downstream.

---

## 🛠️ How it works

```mermaid
graph TD;
    A["trending.py<br/>Top 50 mostPopular per country"] -->|"assets/meta/trending/*.json"| C["merge_trending.py"];
    A -->|"Today's trending IDs = exclusion set"| B["non_trending.py<br/>Sample recent non-trending videos"];
    B -->|"assets/meta/non_trending/*.json"| D["merge_non_trending.py"];
    C -->|"trending.parquet"| E["publish_to_hf.py<br/>Hugging Face dataset"];
    D -->|"non_trending.parquet"| E;
    C --> F["analysis/ notebooks"];
    D --> F;
    F -.->|"next"| G["Labels, features, model"];
```

### 1. Fetching trending videos ([`src/collection/trending.py`](src/collection/trending.py))

- For every country in `TRENDING_COUNTRY_CODES` (`config.json`, 30 countries), calls `videos.list(chart="mostPopular", maxResults=50)` with the `snippet`, `statistics`, `contentDetails` and `status` parts, the same parts the non-trending sampler uses.
- Saves one JSON file per country per day, e.g. `assets/meta/trending/trending_videos_AR_20261010.json`, with a top-level `fetched_at`, `region` and `cohort`, and a `_meta` block per item holding its chart rank.
- Files saved before December 2026 only had `snippet` and `statistics` and no fetch time. [`backfill_trending.py`](src/collection/backfill_trending.py) adds `contentDetails` and `status` to them (re-fetched later, so marked with `_meta.details_fetched_at`; view, like and comment counts are left as they were on the trending day) and an estimated fetch time taken from the same day's non-trending run, which starts seconds after the trending one (`fetched_at_estimated: true`).

### 2. Sampling non-trending videos ([`src/collection/non_trending.py`](src/collection/non_trending.py))

- Runs right after the trending collector, so both cohorts share the same day.
- Builds an exclusion set from **every** country's trending file for that day. A video trending anywhere is not a clean negative.
- For each country, draws random short publish-time windows within the last 48 hours and collects recently published videos with `search.list(regionCode=...)`, so the controls have a similar age to trending videos.
- Fetches `snippet`, `statistics`, `contentDetails` and `status` for the remaining videos and saves one JSON file per country per day, e.g. `non_trending_videos_AR_20261010.json`. Each item carries a `_meta` block (cohort, region, fetch time, sampling window).
- No label is stored at collection time. "Non-trending" only means *not trending on the sampling day*. A video may enter the chart later, so labels are assigned downstream, after a maturity window (see [Defining video virality](#-defining-video-virality)).
- Sampling is configurable in `config.json`: `NON_TRENDING_WINDOWS_PER_COUNTRY` (currently 2), `NON_TRENDING_WINDOW_MINUTES` (10) and `NON_TRENDING_HOURS_BACK` (48).

### 3. Daily automation ([`.github/workflows/tube_data_collection_pipeline.yml`](.github/workflows/tube_data_collection_pipeline.yml))

- A scheduled workflow runs `trending.py` and then `non_trending.py` every day at 11:00 UTC (it can also be started by hand).
- Each script's output is committed to `main` in its own step, so a failure in the non-trending run never loses the trending data.

### 4. Merging and publishing to Hugging Face ([`.github/workflows/publish_hf_dataset.yml`](.github/workflows/publish_hf_dataset.yml))

- When the daily collection finishes, a second workflow rebuilds `trending.parquet` and `non_trending.parquet` from all raw JSON in the production folders with `merge_trending.py` and `merge_non_trending.py`.
- `publish_to_hf.py` then uploads both files to a Hugging Face dataset in a single commit (`data/trending.parquet`, `data/non_trending.parquet`), so the two cohorts are always in sync. On the first run it creates the dataset and a starter dataset card.
- The Parquet files use content-defined chunking, so Hugging Face's Xet storage only stores the rows that changed each day.

### 5. API quota

- The YouTube Data API free tier allows 10,000 units per day per project. With 30 countries the daily run uses roughly 6,100 units, almost all of it from `search.list` (100 units per call, 2 calls per country) in the non-trending sampler.
- The remaining quota is reserved for future work, such as re-polling video statistics over time.

---

## 📊 The data

### Raw layer (in this repository)

| Folder | Content | Period |
|---|---|---|
| [`assets/meta/trending/`](assets/meta/trending) | Raw `videos.list` responses, one file per country per day | 2026-10-10 onwards |
| [`assets/meta/non_trending/`](assets/meta/non_trending) | Raw sampled control videos with `_meta` and a `sampling` summary | 2026-10-10 onwards |
| [`assets/historical/trending/`](assets/historical) | Archived trending-only files, **not used downstream** | 2025-03-22 to 2026-10-09 |

The raw JSON is never overwritten, only added to (the one-off trending backfill adds fields but keeps every original value), because YouTube does not serve past charts and the data cannot be collected again.

### Merged layer (Parquet, published to Hugging Face)

Both tables have **one row per (video, country, snapshot date)** and the same 34 columns, so they can be stacked into one dataset:

| Group | Columns |
|---|---|
| Cohort & snapshot | `cohort` (`trending` / `non_trending`), `snapshot_date`, `fetched_at`, `country_code`, `trending_rank` (null for non-trending) |
| Video | `video_id`, `published_at`, `age_hours`, `channel_id`, `channel_title`, `title`, `description`, `tags` (JSON list), `category_id`, `default_language`, `default_audio_language`, `live_broadcast_content`, `thumbnail_url` |
| Engagement | `view_count`, `like_count` (null when likes are hidden), `comment_count` (null when comments are disabled) |
| Content & status | `duration_seconds`, `definition`, `caption`, `licensed_content`, `privacy_status`, `made_for_kids`, `embeddable`, `public_stats_viewable` |
| Collection | `fetched_at_estimated` (true for trending files saved before the fetch time was recorded), `details_fetched_at` (when content & status were fetched; later than `fetched_at` for backfilled trending rows), `sampling_window_start`, `sampling_window_end` (null for trending), `source_file` |

Counts are nullable integers, because hidden likes or disabled comments are missing values, not zeros.

Loading the published dataset:

```python
from datasets import load_dataset

trending = load_dataset("<hf-username>/<dataset>", "trending", split="train")
non_trending = load_dataset("<hf-username>/<dataset>", "non_trending", split="train")
```

---

## 📈 Defining video virality

Virality isn't simply measured by raw view count. Our analysis considers multiple factors, for example:

- A YouTuber with **1M subscribers** getting **20M views** is, potentially, expected.
- A YouTuber with **10K subscribers** getting **2M views** is **extraordinary**.

Our models will classify videos as **"success" (viral)** or **"non-success"**, based on the metrics retrieved, but the success/non-success definition is up to us to decide. The current working definition uses the trending chart.

### Viral vs. non-viral labels (planned)

Trending is an event with a time, not a fixed property, so labels will be assigned only after a maturity window of *X* days (for example 7):

- **Viral (1):** the video appears in any trending list within *X* days of publishing.
- **Non-viral (0):** the video is older than *X* days and never appeared in a trending list.
- **Pending:** the video is younger than *X* days. It is excluded from training until it matures.

A control video sampled on day 0 can still become trending later, so labels are always derived from the collected trending history and never from the sampling step itself.

### 🔎 Candidate virality metrics

| **Metric** | **Description** | **Importance** | **Available today?** |
|---|---|---|---|
| **Engagement Rate** | Likes and comments relative to views | High | ✅ |
| **Growth Velocity** | How quickly a video gains views in the first hours/days | Critical | ⏳ needs repeated snapshots |
| **Audience Reach** | Views relative to channel subscriber count | High | ⏳ needs channel data |
| **Subscriber Growth** | New subscribers gained after video publication | Medium | ⏳ needs channel data |
| **Trending Duration** | How long a video remains on trending lists | Medium | ✅ (trending cohort) |

---

## ⚠️ Known caveats

- **Trending `age_hours` is off.** The raw trending files have no fetch timestamp, so the merge assumes midnight UTC of the file date, while the collector actually runs at 11:00 UTC or later. Trending ages are understated by 11 hours or more, and some come out negative. The EDA works around this by using the non-trending fetch time of the same day. The fix is to store `fetched_at` in the trending collector.
- **The trending chart changed in mid-2025.** YouTube retired its public Trending page in July 2025 in favour of category charts. The API's `mostPopular` chart is still served, but it may no longer match what the old Trending page showed. In our data it is about 77% Music and Gaming in every country. This is another reason the pre-October 2026 data is archived rather than mixed in.
- **The control group is "popular but not trending", not random uploads.** `search.list` seems to favour videos that already have traction, and busy windows only return the 50 newest uploads, so publish times bunch at the end of each window.
- **`regionCode` means "viewable in", not "uploaded in"**, so the non-trending mix looks almost the same in every country.
- **Trending has no `contentDetails` yet**, so duration and the status flags exist only for the non-trending cohort.
- **One snapshot per day.** Each video is observed at one point per day, so growth velocity can't be measured yet.
- **Gaps:** no data for 2026-10-24 to 2026-10-31 and for 2026-12-01.

---

## 🔬 Early findings

From the [initial EDA](analysis/initial_eda.ipynb) (2026-10-10 to 2026-12-04, videos under 48 hours old, first day on the chart). Re-check them as more data arrives.

- **Category is the biggest difference.** Newly trending videos are about 52% Gaming and 25% Music, against 8% and 2% in the control group.
- **Median views are about the same** (about 187k), but trending wins in the upper tail and in the first 24 hours.
- **Comments separate the cohorts best:** about 4x the count and the rate. The like rate is about 1.35x higher.
- **The trending bar is local.** In small markets videos can enter the chart with fewer views than a typical control video, so views should be normalised per country.

---

## 🗺️ Roadmap

1️⃣ **Fix data gaps in the collector:** store `fetched_at` and `contentDetails` for trending videos.
2️⃣ **Labeling:** build the stacked viral vs non-viral table and assign labels after the maturity window, dropping controls that trend later.
3️⃣ **Feature Engineering:** engagement rates, category, metadata (tags, title, language), timing and per-country normalised views, using only information available at prediction time to avoid leakage.
4️⃣ **Model Development:** train and compare ML models for virality prediction.
5️⃣ **Evaluation & Interpretation:** because the control sample is not the real-world distribution, report metrics such as ROC-AUC and PR-AUC together with the base rate.

Possible extensions:

- **Snapshots over time:** re-poll the statistics of sampled videos for a few days to measure growth velocity (uses the spare API quota).
- **Channel metadata:** subscriber count and upload frequency, to measure reach relative to channel size.
- **Category-matched control group:** sample more Gaming and Music in the non-trending cohort.

---

## 🧑‍💻 Getting started

### Configure the GitHub repository

| Kind | Name | Used by | Purpose |
|---|---|---|---|
| Secret | `YOUTUBE_API_KEY` | Daily collection | YouTube Data API v3 key |
| Secret | `HF_TOKEN` | Hugging Face publish | Hugging Face token with write access |
| Variable | `HF_DATASET_REPO` | Hugging Face publish | Target dataset, e.g. `<hf-username>/tube-virality` |
| Variable | `HF_DATASET_PUBLIC` *(optional)* | Hugging Face publish | `true` to create the dataset as public (only on first creation) |

Without `HF_TOKEN` or `HF_DATASET_REPO`, the publish workflow skips the upload.

### Run locally

Requires Python 3.10. All commands run from the repository root.

```bash
# Collection
pip install -r src/requirements.txt
echo "YOUTUBE_API_KEY=<your-key>" > .env      # or export it in your shell
python src/collection/trending.py
python src/collection/non_trending.py        # needs today's trending files first

# Merging (writes to db/ods/ by default; .parquet, .csv or .jsonl)
pip install -r src/processing/requirements.txt
python src/processing/merge_trending.py --output db/ods/trending_merged.parquet
python src/processing/merge_non_trending.py --output db/ods/non_trending_merged.parquet
# Quick test: --limit 50, or filter with --countries US GB --since 2026-11-01

# Publishing (optional)
HF_TOKEN=<token> python src/processing/publish_to_hf.py --repo-id <hf-username>/<dataset> \
    --trending db/ods/trending_merged.parquet --non-trending db/ods/non_trending_merged.parquet
```

Note that running the collectors locally uses your own API quota and writes files into `assets/meta/`.

---

## 📁 Repository layout

```
├── .github/workflows/
│   ├── tube_data_collection_pipeline.yml   # Daily collection at 11:00 UTC
│   ├── publish_hf_dataset.yml              # Merge + upload to Hugging Face after collection
│   └── python-app.yml                      # Lint (flake8) and unit tests on push / PR
├── analysis/
│   ├── README.md
│   └── initial_eda.ipynb                   # Trending vs non-trending EDA
├── assets/
│   ├── meta/trending/                      # Raw trending JSON (production)
│   ├── meta/non_trending/                  # Raw non-trending JSON (production)
│   └── historical/trending/                # Archived trending-only JSON (not used)
├── src/
│   ├── collection/
│   │   ├── trending.py
│   │   └── non_trending.py
│   ├── processing/
│   │   ├── merge_common.py                 # Shared schema, parsing and writers
│   │   ├── merge_trending.py
│   │   ├── merge_non_trending.py
│   │   └── publish_to_hf.py
│   └── requirements.txt                    # Collection dependencies
└── config.json                             # Countries, folders and sampling settings
```

---

## 🔨 Technologies utilized

🔹 **Python 3.10** – Data collection, processing and analysis.<br/>
🔹 **YouTube Data API v3** – Source of all video data (free tier).<br/>
🔹 **GitHub Actions** – Daily collection and publishing.<br/>
🔹 **PyArrow & Parquet** – Merged, columnar storage of both cohorts.<br/>
🔹 **Hugging Face Datasets** – Home of the merged, published data.<br/>
🔹 **Pandas & seaborn** – Exploratory analysis.<br/>
🔹 **ML models** – Virality prediction. (future iteration)

---

## 📄 License

MIT, see [LICENSE](LICENSE).
