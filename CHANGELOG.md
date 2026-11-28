# Changelog

## 0.6.0.23

- Every visited site is now tagged with its visual styles and moods (from a vocabulary of 192 styles, matched in the page's title, description, headings and text), its language and its last-active date.
- `backfill_profiles.py` and a Backfill workflow revisit the sites crawled earlier to fill the same columns.
- New columns in `data/master/sites.csv`: `styles`, `moods`, `style_evidence`, `lang`, `last_active`, `profiled_on`.

## 0.6.0.22

- Retired the Curlie import and the pulse check (kept on the `curlie-archive` branch); the crawl runs six times a day.
