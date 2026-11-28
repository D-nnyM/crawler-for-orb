"""Revisit already-crawled sites once to fill the style, mood, language and last-active columns.

    python backfill_profiles.py --contact you@example.com [--limit 3000] [--budget 1500]

One polite request per site (robots.txt honoured by the Fetcher). Sites that cannot be read now get an error and leave
the globe; sites that only block robots keep their data. Rows already marked in ``profiled_on`` and ``images_on`` are never visited
again, so a stopped run can simply be started again.
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
import tempfile
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path

import shop_finder as sf
from textfix import redact_emails

SITES = Path("data/master/sites.csv")
NEW_COLUMNS = ["styles", "moods", "style_evidence", "lang", "last_active", "profiled_on", "images", "images_on"]


def pick_unprofiled(rows: list[dict], limit: int, per_host: int = 5) -> list[dict]:
    """Site rows that were read once and have not been profiled yet: at most per_host per host, hosts interleaved."""
    by_host: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("kind") != "seed-site" or r.get("fetched") not in (True, "True") or r.get("error") or (r.get("profiled_on") and r.get("images_on")):
            continue
        if len(by_host[r.get("host", "")]) < per_host:
            by_host[r.get("host", "")].append(r)
    queues = list(by_host.values())
    picked: list[dict] = []
    while queues and len(picked) < limit:
        for q in list(queues):
            picked.append(q.pop(0))
            if not q:
                queues.remove(q)
            if len(picked) >= limit:
                break
    return picked


def profile_row(row: dict, fetcher, today: date) -> None:
    _, html, err = fetcher.get(row["url"])
    row["profiled_on"] = row["images_on"] = today.isoformat()
    if err:
        refused = err.startswith("blocked by robots") or err in ("HTTP 401", "HTTP 403", "HTTP 429")
        if not refused:  # a robots block or a refusal is the owner's choice or a rate limit, not a dead site
            row["error"] = err
        return
    res = sf.analyze(html, row["url"], today)
    row.update(styles="|".join(res["styles"]), moods="|".join(res["moods"]),
               style_evidence=redact_emails(" | ".join(res["style_evidence"])), lang=res["lang"], last_active=res["last_active"],
               images="|".join(res["images"]))


def run(rows: list[dict], fetcher, limit: int, workers: int, budget_s: int, today: date | None = None) -> int:
    today = today or date.today()
    deadline = time.time() + budget_s
    batch = pick_unprofiled(rows, limit)

    def work(r):
        if time.time() < deadline:
            profile_row(r, fetcher, today)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        list(pool.map(work, batch))
    return len(batch)


def read_sites(path: Path) -> tuple[list[dict], list[str]]:
    with open(path, encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)
        cols = list(reader.fieldnames or [])
    cols += [c for c in NEW_COLUMNS if c not in cols]
    for r in rows:
        for c in NEW_COLUMNS:
            r.setdefault(c, "")
    return rows, cols


def write_sites(path: Path, rows: list[dict], cols: list[str]) -> None:
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    with os.fdopen(fd, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    os.replace(tmp, path)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--contact", required=True)
    ap.add_argument("--limit", type=int, default=3000)
    ap.add_argument("--budget", type=int, default=1500, help="seconds before no new visits are started")
    ap.add_argument("--sites", type=Path, default=SITES)
    a = ap.parse_args(argv)
    sf.UA = sf.UA_TEMPLATE.format(contact=a.contact)
    rows, cols = read_sites(a.sites)
    fetcher = sf.Fetcher(1.0, sf.UA)
    n = run(rows, fetcher, a.limit, 32, a.budget)
    write_sites(a.sites, rows, cols)
    left = len(pick_unprofiled(rows, 10**9, per_host=10**9))
    print({"visited": n, "left": left})
    return 0


if __name__ == "__main__":
    sys.exit(main())
