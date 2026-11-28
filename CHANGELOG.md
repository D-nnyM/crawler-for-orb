# Changelog

## 0.6.1.2

- Fix: a page whose download was cut off midway crashed the whole crawl run; it now counts as a failed visit.

## 0.6.1.0

- New **Look groups**: up to 4 content images per site are recorded (`images`, `images_on` columns, filled for earlier sites by the backfill). `looks_job.py` embeds them with CLIP ViT-B/16, drops logos and text graphics, averages one vector per site, clusters sites into about 40 groups and names a group only when the model's best style also wins among the group's own sites.
- Output in `data/looks/`: `looks.json` (groups and names), `vectors.npz` (one vector per site) and `images.npz` (per-image vectors, so groups can be re-tuned with `--rebuild` without downloading anything). Images are never stored.
- First run: 69% of sites have a look, 7 of 40 groups named. The naming thresholds are lower than the design's (0.15 and 0.05 instead of 0.30 and 0.10) because no style reaches 0.30 among 192 choices.

## 0.6.0.23

- Every visited site is now tagged with its visual styles and moods (from a vocabulary of 192 styles, matched in the page's title, description, headings and text), its language and its last-active date.
- `backfill_profiles.py` and a Backfill workflow revisit the sites crawled earlier to fill the same columns.
- New columns in `data/master/sites.csv`: `styles`, `moods`, `style_evidence`, `lang`, `last_active`, `profiled_on`.

## 0.6.0.22

- Retired the Curlie import and the pulse check (kept on the `curlie-archive` branch); the crawl runs six times a day.
