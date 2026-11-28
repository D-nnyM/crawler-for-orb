"""Tracks when the next review of newly crawled sites is due, and prepares the batch.

A review means: a person or a model reads the stored page text (title, description, a text sample) of sites the
automatic rules could not place, and records a category (``data/master/reviews.csv``) and, for creators, a
sub-genre (``data/master/genres.csv``). Nothing is fetched.

    python review_queue.py                 # how many pages since the last review, and whether one is due
    python review_queue.py --notice        # same, formatted for GitHub Actions (::notice:: line)
    python review_queue.py --export DIR    # write the batch to DIR as JSON chunks for reviewers
    python review_queue.py --mark-done     # record that a review was done now

A review is due every ``REVIEW_EVERY`` pages (visited sites) added to the master since the last one.
"""

import argparse
import csv
import json
import os
import sys
from urllib.parse import urlparse

import categories as cat

MASTER_DIR = os.path.join("data", "master")
MASTER = os.path.join(MASTER_DIR, "sites.csv")
REVIEWS = os.path.join(MASTER_DIR, "reviews.csv")
GENRES = os.path.join(MASTER_DIR, "genres.csv")
STATE = os.path.join(MASTER_DIR, "review_state.json")
REVIEW_EVERY = 500
CHUNK = 60


def host_of(url):
    h = urlparse(url).netloc.lower()
    return h[4:] if h.startswith("www.") else h


def read_csv(path):
    if not os.path.isfile(path):
        return []
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


def pages_in_master(path=MASTER):
    """Sites visited so far (one per host), not counting unreadable ones."""
    return len(
        {host_of(r["url"]) for r in read_csv(path) if r.get("kind") == "seed-site" and r.get("label") != "seed-error"}
    )


def reviewed_pages(path=STATE):
    try:
        with open(path, encoding="utf-8") as f:
            return int(json.load(f).get("pages", 0))
    except (OSError, ValueError):
        return 0


def status(master=MASTER, state=STATE, every=REVIEW_EVERY):
    pages, done = pages_in_master(master), reviewed_pages(state)
    return {"pages": pages, "reviewed_at": done, "new": pages - done, "every": every, "due": pages - done >= every}


def batch(master=MASTER, reviews=REVIEWS, genres=GENRES):
    """Sites needing a category review (automatic category 'unclassified', no review yet) and creators with no sub-genre."""
    rev = {r["host"].lower(): r["category"] for r in read_csv(reviews)}
    gen = {r["host"].lower() for r in read_csv(genres)}
    need_cat, need_genre, seen = [], [], set()
    for r in read_csv(master):
        if r.get("kind") != "seed-site" or r.get("label") == "seed-error" or not r.get("url"):
            continue
        h = host_of(r["url"])
        if h in seen:
            continue
        seen.add(h)
        item = {
            "host": h,
            "name": r.get("title", ""),
            "desc": (r.get("description") or r.get("text_sample") or "")[:260],
            "fields": r.get("fields", ""),
        }
        auto = cat.categorize(r.get("label", ""), r["url"])
        final = rev.get(h) or auto
        if h not in rev and auto == "unclassified":
            need_cat.append(item)
        elif final == "creator" and h not in gen:
            need_genre.append(item)
    return need_cat, need_genre


def export(directory, **paths):
    need_cat, need_genre = batch(**paths)
    os.makedirs(directory, exist_ok=True)
    written = []
    for kind, items in (("review", need_cat), ("genre", need_genre)):
        for n in range(0, len(items), CHUNK):
            p = os.path.join(directory, f"{kind}_{n // CHUNK}.json")
            with open(p, "w", encoding="utf-8") as f:
                json.dump(items[n : n + CHUNK], f, ensure_ascii=False)
            written.append(p)
    return len(need_cat), len(need_genre), written


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--notice", action="store_true", help="print a GitHub Actions notice when a review is due")
    ap.add_argument("--export", metavar="DIR", help="write the sites to review into DIR")
    ap.add_argument(
        "--limit-check", metavar="CONFIG", help="print open=true/false: is the site limit in CONFIG still open?"
    )
    ap.add_argument("--mark-done", action="store_true", help="record that a review was just done")
    args = ap.parse_args(argv)
    if args.limit_check:
        cap = 0
        try:
            with open(args.limit_check, encoding="utf-8") as f:
                cap = int(json.load(f).get("max_total_sites") or 0)
        except (OSError, ValueError):
            pass
        print("open=" + ("true" if not cap or pages_in_master() < cap else "false"))
        return 0
    s = status()
    if args.mark_done:
        os.makedirs(MASTER_DIR, exist_ok=True)
        with open(STATE, "w", encoding="utf-8") as f:
            json.dump({"pages": s["pages"]}, f)
        print(f"recorded: reviewed at {s['pages']} pages")
        return 0
    if args.export:
        a, b, files = export(args.export)
        print(f"{a} sites need a category, {b} creators need a sub-genre -> {len(files)} files in {args.export}")
        return 0
    msg = f"{s['pages']} pages collected, {s['new']} since the last review (a review is due every {s['every']})."
    if args.notice and s["due"]:
        print(f"::notice title=Review due::{msg} Ask Claude to run the review.")
    else:
        print(msg + (" Review due." if s["due"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
