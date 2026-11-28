# Crawler guide (`shop_finder.py`)

How to run the crawler, what each option does, and what the output columns mean. For the project overview, setup and
versioning see the [README](../README.md). Commands assume you run them from the repository root.

## Running it by hand

The scheduled crawl (`run_incremental.py`, see the README) is the normal way. To run the crawler yourself, for example on
one field, paste as ONE line, replacing `YOU@EXAMPLE.COM`:

    python shop_finder.py --contact YOU@EXAMPLE.COM --osm shop=tattoo,shop=clothes --osm-country US,GB,CA,AU --osm-limit 40 --roundup-seeds seeds/roundup_seeds.txt --fields tattoo,indie-clothing,textiles --max-start 120 --max-pages 300 --expand-depth 1 --probe-shopify --out results

- `--osm` asks the free OpenStreetMap Overpass service for shops tagged `shop=tattoo` / `shop=clothes` that list a
  website, per country (2-letter codes). If a country times out or errors, the script says so and carries on; try
  fewer countries, or `--osm-base` with another Overpass server.
- `seeds/roundup_seeds.txt` lists "best indie brands" / "tattoo artists to follow" articles. The articles are not kept; the sites
  they link to are.
- Keep `--max-pages` clearly above `--max-start`; the script warns if there is no room. Ctrl+C is safe: it saves what it has.
- Add `--known data/master/sites.csv` to skip sites the project already has. A hand-run result can be merged into the master
  by appending its rows to `data/master/sites.csv` (same columns; new columns are fine).

## Incremental crawling

`--known FILE` skips every site already listed in an earlier results CSV (its `seed-site` rows), and `--frontier FILE`
keeps sites that were found but not visited (because `--max-pages` ran out) so the next run starts with them.
`run_incremental.py` wraps both: it rotates through the tags and countries in `data/crawl_config.json`, appends each run
to `data/master/sites.csv` (old rows are never rewritten), and writes `data/sites.json`. See the README for the daily
GitHub Actions run.

Links the crawler decides not to visit (social profiles, marketplaces, chains, big platforms) are written to
`<out>_skipped.csv` with the reason, and sites it visits but does not think are independent creators keep a `label`
that the globe turns into a category. Nothing is deleted.

## Options

| option | meaning |
|---|---|
| `--mastodon-tags a,b` `--mastodon-pages N` `--mastodon-instances x,y` | read hashtag timelines (N pages of 40 posts per tag) |
| `--osm shop=tattoo,shop=clothes` `--osm-country US,GB` `--osm-limit N` `--osm-base URL` | OpenStreetMap shops with a website |
| `--roundup-seeds FILE` | article URLs that are lists of creators; their outbound links become starting sites |
| `--roundups` | also treat discovered "best X / artists to follow" articles as link sources |
| `--handles-sort mentions\|field` | order of the handles file: most-listed first (default), or grouped by field |
| `--feeds FILE_OR_URL` `--feeds-sample N` `--marginalia-query "..."` | other discovery sources (Marginalia unverified) |
| `--fields all` or `ceramics,textiles,...` | discovered sites must match; names: design, interactive-art, ceramics, textiles, indie-clothing, music, photography, painting, tattoo, illustration, zines |
| `--expand-depth N` `--max-expand N` `--expand-mode context\|all` | follow blogroll/friends links, studio team pages and roundup links N hops |
| `--max-start N` `--max-pages N` | how many starting sites to keep (random, fair across sources) / total sites to visit |
| `--probe-shopify` `--per-seed N` `--delay S` `--out NAME` `--contact EMAIL` | as before |

## The columns

| column | meaning |
|---|---|
| `kind` | `seed-site` = a creator site visited; `shop-link` = a shop-looking link found on one |
| `label` | `creator-site` (kept), or why it was dropped: `off-topic`, `thin-page` (too little text to judge, often JavaScript sites), `platform`, `service`, `publication`, `institution`, `roundup-source` (a list article used for its links), `seed-error` |
| `title`, `description`, `og_image`, `text_sample` | what the site says about itself; the raw material for clustering. The JSON also has more page text |
| `fields` | which of the eleven fields the page seems to be about, strongest first (English keywords only) |
| `site_type` | `creator`, `platform`, `institution`, `service`, `publication`, `linkhub` |
| `indie_score`, `indie_evidence` | rough independence score and what drove it |
| `shop_status` | `active`, `empty` (a shop is set up but has nothing in it yet), `marketplace` (links to Etsy etc.), `none` |
| `instagram`, `tiktok` | account handles the site links to (up to 3, `|`-separated). The open-web side of those platforms; nothing is fetched from them |
| `how` | what found the site: `user` (you gave it), `start` (a discovery source), `blogroll`, `team-page`, `roundup` |
| `hosting` | `own-domain`, or the platform it is hosted on. Informational only |
| `inbound_in_sample` | how many other visited sites link to this one (only counts this run) |
| `depth`, `via`, `seed` | 0 = starting site, 1+ = found by expansion; which channel found it; which page linked to it |

## The handles file

Whenever roundup articles are used (`--roundup-seeds` or `--roundups`), a second file, `<out>_handles.csv`, is written
with every Instagram and TikTok account those articles name, plus the accounts linked from the creator sites that were kept.
Nothing is fetched from Instagram or TikTok: the script only reads the links already in the articles and sites.

| column | meaning |
|---|---|
| `platform`, `handle`, `profile_url` | the account; `profile_url` is just a link for you to click |
| `name_hint` | the commonest link text used for it in the articles (blank if it was only "Instagram" or "@handle"; can be wrong) |
| `fields` | the strongest fields (up to 3) of the articles or sites that mention it |
| `mentions` | how many different roundup articles list it. 0 means it only came from a creator site's own links |
| `roundups` | those articles, `\|`-separated |
| `website` | a crawled creator site that links the same handle, if any. This is the handle-to-website match |
| `found_via` | `roundup`, `creator-site`, or `roundup+creator-site` |
| `account_kind` | `person-or-studio`, `publisher` (the article's own account) or `platform-or-tool` (footer credits such as Squarespace). Flagged rows sort last |
| `also` | other spellings of the same account that were merged into this row |

Sorting: the default is most-listed first, with matched-to-a-website next; `--handles-sort field` groups by field
(then most-listed). You can also re-sort in a spreadsheet. Handles with a `website` are the ones the crawler can place on
the map; the rest are a list of accounts to find websites for by other routes (an opt-in form, for example).
Accounts with `found_via` containing `creator-site` were linked by the creator's own website, and those are shown on the
globe. Accounts with `found_via` = `roundup` were named only in a third-party article; they are not shown on the globe.

## Honest limits

- **All scores are hand-set guesses.** The field detector, independence score and site-type split use simple word
  and signal counts with weights I chose. They have only been checked against your first run by eye.
- **Field detection is English-only keywords.** Creators writing in other languages, or with very little text, are
  missed (the first run lost sites like a German textile artist and a German shirt label this way). Embeddings, the
  next step, should fix this better than adding words.
- **The URL rules cannot tell a big organization from a small creator.** Replayed on the first run's results, the new
  rules would have dropped only 4 of the ~17 non-creator sites (a Bluesky profile, two Silex subdomains and a ticketing
  subdomain). Institutions on `.com` domains (e.g. a museum store), software projects, agencies and magazines still
  get through; judging those needs page content.
- **Mastodon skews toward certain people.** OpenStreetMap favors physical shops; many tattoo studios' artists only
  link to Instagram, which is not followed. A creator with no website, no inbound links and no listing is invisible.
- Sites rendered entirely by JavaScript look nearly empty (`thin-page`).
- `empty` shop status is a heuristic: a page the creator links as "Shop" that has a cart/store marker or words like
  "coming soon" but no products. Prices alone on a "Shop" link now mean active.
- OpenStreetMap data is under the ODbL licence: keep the attribution if you ever publish a list derived from it.
- Marketplaces (Etsy etc.) are never fetched, only noted. Web pages are fetched politely (robots.txt respected,
  2 seconds between requests to the same host; an unreadable robots.txt means "don't fetch"). Linktree blocks crawlers.
  Mastodon, OpenStreetMap and Marginalia are public APIs, so robots.txt is not consulted there.
- Tested offline against fake local sites (see `tests/`). The Mastodon, OpenStreetMap and Marginalia tests use mock
  servers written from memory of those APIs, so the first live OpenStreetMap run is the real test of that channel.
