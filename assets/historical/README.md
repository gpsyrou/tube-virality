# Historical (deprecated) raw data

Raw files kept for reference only. **Nothing downstream reads this folder**: the merge scripts,
the Hugging Face publish workflow and the analysis notebooks all read the production folders under
`assets/meta/`.

| Folder | Contents | Period |
|---|---|---|
| `trending/` | Daily trending JSON files (`trending_videos_<CC>_<YYYYMMDD>.json`) collected before the non-trending control group existed | 2025-03-22 to 2026-10-09 |

Why they are archived rather than deleted: YouTube does not serve past trending charts, so this data
cannot be collected again. It is still useful for trending-only questions (for example, long-run
category trends).

The production period, where both cohorts exist, starts on **2026-10-10** (first non-trending snapshot).

To merge the historical files anyway, point a merge script at this folder explicitly:

```bash
python src/processing/merge_trending.py --input-dir assets/historical/trending --output /tmp/trending_historical.parquet
```
