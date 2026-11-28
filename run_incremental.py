"""One incremental crawl: find sites not seen before, add them to the master files, rebuild the globe data.

    python run_incremental.py --contact you@example.com            # uses data/crawl_config.json
    python run_incremental.py --contact you@example.com --dry-run   # show the crawler command only

Everything the crawler has ever collected lives in ``data/master/``:

- ``sites.csv``     append-only: one row per site visited (plus its shop-looking links), never rewritten except to add columns
- ``skipped.csv``   links the crawler chose not to visit, and why (so nothing is lost silently)
- ``handles.csv``   Instagram/TikTok accounts named by roundup articles and creator sites (private research list)
- ``frontier.jsonl`` sites found but not yet visited; the next run starts with them

Each run takes a different slice of the configured tags and countries (rotating by date), so repeated runs
reach different corners instead of re-reading the same hashtag timelines.
"""

import argparse
import csv
import datetime as dt
import json
import os
import sys
import tempfile

import review_queue as rq
import shop_finder as sf

DATA = "data"
MASTER_DIR = os.path.join(DATA, "master")
MASTER = os.path.join(MASTER_DIR, "sites.csv")
SKIPPED = os.path.join(MASTER_DIR, "skipped.csv")
HANDLES = os.path.join(MASTER_DIR, "handles.csv")
FRONTIER = os.path.join(MASTER_DIR, "frontier.jsonl")
CONFIG = os.path.join(DATA, "crawl_config.json")

DEFAULT_CONFIG = {
    "mastodon_tags": ["ceramics", "textiles", "illustration", "zines", "tattoo", "indiemusic", "typography"],
    "tags_per_run": 10,
    "mastodon_pages": 2,
    "mastodon_instances": ["mastodon.social"],
    "instances_per_run": 3,  # instances read per run, rotating
    "osm": ["shop=tattoo", "shop=clothes"],
    "osm_tags_per_run": 3,  # OpenStreetMap tags queried per run, rotating
    "marginalia_queries": [],
    "marginalia_per_run": 4,
    "osm_countries": ["US", "GB", "CA", "AU", "DE", "FR", "NL", "NZ"],
    "countries_per_run": 2,
    "osm_limit": 40,
    "osm_budget_seconds": 300,  # OpenStreetMap lookups stop after this long, whatever they have found
    "max_start": 60,
    "max_pages": 150,
    "workers": 1,  # sites fetched at once
    "expand_depth": 1,
    "fields": "all",
    "max_total_sites": 2000,  # stop crawling once the master holds this many readable sites (0 = no limit)
}


def read_rows(path):
    if not os.path.isfile(path):
        return [], []
    with open(path, encoding="utf-8", newline="") as f:
        r = csv.DictReader(f)
        return list(r), list(r.fieldnames or [])


def append_rows(path, new_rows, new_cols, key=None):
    """Append rows to a CSV, widening the header when the new rows have extra columns.

    ``key(row)`` (optional) skips rows whose key is already in the file. Returns how many rows were added.
    Existing rows are never changed or dropped.
    """
    old, cols = read_rows(path)
    merged_cols = cols + [c for c in new_cols if c not in cols]
    seen = {key(r) for r in old} if key else set()
    fresh = []
    for r in new_rows:
        k = key(r) if key else None
        if key and k in seen:
            continue
        seen.add(k)
        fresh.append(r)
    if not fresh and merged_cols == cols:
        return 0
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    if merged_cols != cols:  # header grew: rewrite once with the wider header (old rows keep their values)
        with open(path, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, merged_cols, restval="", extrasaction="ignore")
            w.writeheader()
            w.writerows(old)
            w.writerows(fresh)
    else:
        with open(path, "a", encoding="utf-8", newline="") as f:
            csv.DictWriter(f, merged_cols, restval="", extrasaction="ignore").writerows(fresh)
    return len(fresh)


def site_row_key(r):
    url = r.get("url") or ""
    return (r.get("kind", ""), sf.site_key(url) if r.get("kind") == "seed-site" else url)


def handle_key(r):
    return (r.get("platform", ""), (r.get("handle") or "").lower())


def merge_handles(path):
    rows, cols = read_rows(path)
    return append_rows(HANDLES, rows, cols, key=handle_key)


def pick(items, n, day):
    """n items from a list, rotating with the day number so consecutive runs differ and all get a turn."""
    if not items or n >= len(items):
        return list(items)
    start = (day * n) % len(items)
    return [items[(start + i) % len(items)] for i in range(n)]


def load_config(path=CONFIG):
    cfg = dict(DEFAULT_CONFIG)
    if os.path.isfile(path):
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    return cfg


def sites_left(cfg):
    """How many more sites may be collected, or None when there is no limit."""
    cap = int(cfg.get("max_total_sites") or 0)
    return cap - rq.pages_in_master(MASTER) if cap else None


def crawler_args(cfg, contact, out, day, seeds_file=None):
    """The shop_finder command line for today's slice."""
    tags = pick(cfg["mastodon_tags"], cfg["tags_per_run"], day)
    args = ["--contact", contact, "--out", out, "--known", MASTER, "--frontier", FRONTIER, "--probe-shopify"]
    if tags:
        insts = pick(cfg["mastodon_instances"], cfg["instances_per_run"], day)
        args += ["--mastodon-tags", ",".join(tags), "--mastodon-pages", str(cfg["mastodon_pages"])]
        if insts:
            args += ["--mastodon-instances", ",".join(insts)]
    if cfg.get("osm"):
        countries = pick(cfg["osm_countries"], cfg["countries_per_run"], day)
        args += [
            "--osm",
            ",".join(pick(cfg["osm"], cfg["osm_tags_per_run"], day)),
            "--osm-country",
            ",".join(countries),
            "--osm-limit",
            str(cfg["osm_limit"]),
            "--osm-budget",
            str(cfg["osm_budget_seconds"]),
        ]
    for q in pick(cfg["marginalia_queries"], cfg["marginalia_per_run"], day):
        args += ["--marginalia-query", q]
    if seeds_file and os.path.isfile(seeds_file):
        args += ["--roundup-seeds", seeds_file, "--roundups"]
    args += [
        "--fields", cfg["fields"],
        "--max-start", str(cfg["max_start"]),
        "--max-pages", str(cfg["max_pages"]),
        "--workers", str(cfg["workers"]),
        "--expand-depth", str(cfg["expand_depth"]),
        "--rng-seed", str(day),
    ]  # fmt: skip
    return args


def fold_in(run_out):
    """Add one crawler run's files to the master files. Returns counts."""
    counts = {"sites": 0, "skipped": 0, "handles": 0}
    rows, cols = read_rows(run_out + ".csv")
    counts["sites"] = sum(1 for r in rows if r.get("kind") == "seed-site")
    append_rows(MASTER, rows, cols, key=site_row_key)
    srows, scols = read_rows(run_out + "_skipped.csv")
    counts["skipped"] = append_rows(SKIPPED, srows, scols, key=lambda r: sf.site_key(r["url"]))
    if os.path.isfile(run_out + "_handles.csv"):
        counts["handles"] = merge_handles(run_out + "_handles.csv")
    return counts


def rebuild_globe():
    try:
        import build_globe_data as bg
    except ImportError:
        print("numpy / scikit-learn not installed: master files updated, globe data not rebuilt")
        return False
    sys.argv = [
        "build_globe_data.py",
        MASTER,
        "--out",
        os.path.join(DATA, "sites.json"),
        "--page",
        os.path.join("web", "globe_template.html"),
        "--page-out",
        os.path.join("web", "globe_demo.html"),
    ]
    bg.main()
    return True


def main(argv=None):
    ap = argparse.ArgumentParser(description="Run one incremental crawl and update the master files.")
    ap.add_argument(
        "--contact", default=os.environ.get("CRAWLER_CONTACT", ""), help="email or site shown to the sites crawled"
    )
    ap.add_argument("--config", default=CONFIG)
    ap.add_argument("--day", type=int, default=None, help="rotation number (default: days since 2020-01-01)")
    ap.add_argument("--seeds", default="seeds/roundup_seeds.txt")
    ap.add_argument("--dry-run", action="store_true", help="print the crawler arguments and stop")
    ap.add_argument("--no-build", action="store_true", help="do not rebuild data/sites.json afterwards")
    args = ap.parse_args(argv)
    if not args.contact:
        ap.error("--contact (or the CRAWLER_CONTACT environment variable) is required: sites see it in their logs")
    day = args.day if args.day is not None else (dt.date.today() - dt.date(2020, 1, 1)).days
    cfg = load_config(args.config)
    left = sites_left(cfg)
    if left is not None:
        if left <= 0:
            print(
                f"limit reached: {rq.pages_in_master(MASTER)} sites collected (max_total_sites = {cfg['max_total_sites']}); nothing to do"
            )
            return 0
        cfg["max_pages"] = min(
            cfg["max_pages"], left
        )  # a visit adds at most one site, so the total cannot pass the limit
        cfg["max_start"] = min(cfg["max_start"], left)

    with tempfile.TemporaryDirectory() as tmp:
        out = os.path.join(tmp, "run")
        cargs = crawler_args(cfg, args.contact, out, day, args.seeds)
        if args.dry_run:
            print("shop_finder.py " + " ".join(cargs))
            return 0
        code = sf.main(cargs)
        if code not in (None, 0):
            return code
        counts = fold_in(out)
    print(
        f"added to master: {counts['sites']} sites visited, {counts['skipped']} skipped links, {counts['handles']} handles"
    )
    if not args.no_build:
        rebuild_globe()
    return 0


if __name__ == "__main__":
    sys.exit(main())
