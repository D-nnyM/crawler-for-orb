# crawler-for-orb

The data side of the **scrying orb**, a project that lets people browse the web as a rotatable globe of clusters to find small,
independent creators (artists, makers, musicians, designers, writers and more). This repository finds the sites, checks that
they are alive, and keeps the shared data. The globe itself is built elsewhere from this data.

Current version: **0.6.1.2**

## What runs here (GitHub Actions)

| Workflow | What it does |
|---|---|
| Backfill | Twice a day until done: revisits earlier sites once to fill their style, mood, language, last-active and image columns. |
| Look groups | Weekly: reads up to 4 pictures per site, drops logos, groups sites whose pictures look alike and names a group only where the model agrees. Keeps vectors and names in `data/looks/`, never the images. |
| Crawl | Six times a day finds sites not seen before (Mastodon hashtags, OpenStreetMap, roundups, feeds) and adds them to `data/master/`. |

Needs one repository secret, `CRAWLER_CONTACT` (an email address or website). It is shown to the sites visited, in the
User-Agent, so their owners can reach the operator. It is never written to the data.

## Principles

- Public pages only. robots.txt is always honoured, requests are spaced per host, and Instagram/TikTok are never scraped.
- E-mail addresses found in page text are replaced with `[email]` before anything is stored.
- Social handles are recorded only when a creator links them from their own site.
- Dead sites are never published; stale sites are marked, not deleted.
- Free to run: no paid APIs.

## Files

| File | Purpose |
|---|---|
| `shop_finder.py` | The crawler: discovery, fetching, page analysis |
| `run_incremental.py` | One scheduled crawl run, with a rotating mix of sources (`data/crawl_config.json`) |
| `review_queue.py`, `categories.py` | Category and sub-genre review bookkeeping |
| `styles.py`, `style_match.py`, `data/styles.csv` | The style vocabulary and the matcher that tags a page with styles and moods |
| `freshness.py` | Last-active date and language of a page |
| `backfill_profiles.py` | Revisits earlier sites once to fill the new columns |
| `page_images.py` | Picks up to 4 content images per page (never downloads) |
| `look_math.py` | Vectors, clustering and naming rules for look groups |
| `looks_job.py` | The look-groups job (CLIP, run in Actions); `--rebuild` regroups from saved vectors |
| `textfix.py` | Reads pages in the right character set; redacts e-mail addresses |
| `data/master/` | Crawled sites, reviews, genres, handles, skipped links, queue |

Details of the crawler are in `docs/crawler.md`. Run the tests with `python -m unittest`.

## Credits

Map data from OpenStreetMap contributors (ODbL) where used.
