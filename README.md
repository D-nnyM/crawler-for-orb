# crawler-for-orb

The data side of the **scrying orb**, a project that lets people browse the web as a rotatable globe of clusters to find small,
independent creators (artists, makers, musicians, designers, writers and more). This repository finds the sites, checks that
they are alive, and keeps the shared data. The globe itself is built elsewhere from this data.

Current version: **0.6.0.19**

## What runs here (GitHub Actions)

| Workflow | What it does |
|---|---|
| Crawl | Twice a day finds sites not seen before (Mastodon hashtags, OpenStreetMap, roundups, feeds) and adds them to `data/master/`. |
| Curlie import | Monthly: filters the [Curlie](https://curlie.org) directory dump to the arts in every language and writes `data/curlie/catalogue.tsv.gz`. |
| Pulse check | Four times a day: checks each catalogue site's home page (alive, blocked, failing, dead; when it was last active) and writes small shards to `data/curlie/pulse/`. |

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
| `curlie_import.py` | Curlie dump to arts catalogue |
| `pulse_check.py` | Liveness and freshness checks |
| `textfix.py` | Reads pages in the right character set; redacts e-mail addresses |
| `data/master/` | Crawled sites, reviews, genres, handles, skipped links, queue |
| `data/curlie/` | The Curlie catalogue and the pulse-check shards |

Details of the crawler are in `docs/crawler.md`. Run the tests with `python -m unittest`.

## Credits

Directory data from [Curlie.org](https://curlie.org), the human-edited web directory, used under CC BY 3.0.
Map data from OpenStreetMap contributors (ODbL) where used.
