"""THROWAWAY spike: read the home page text of a sample of independent English-language Curlie sites.

Question being tested: do clusters built from what the pages say look more coherent than groups built from Curlie's
category paths? Writes data/spike/content_sample.tsv.gz (url, title, desc, path, state, last_active, text).
One polite request per site, robots.txt honoured, same fetcher as the pulse check.
"""
from __future__ import annotations

import argparse
import gzip
import random
import socket
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit

import requests

import pulse_check as pc
import shop_finder
from curlie_import import read_catalogue
from textfix import decode_body, redact_emails


def sample(catalogue: Path, n: int, per_leaf: int, seed: int) -> list[dict]:
    rows = [r for r in read_catalogue(catalogue) if r.get("lang") == "en" and r.get("kind") == "i"]
    random.Random(seed).shuffle(rows)
    seen_host, per, out = set(), defaultdict(int), []
    for r in rows:
        host = urlsplit(r["url"]).hostname or ""
        if host in seen_host or per[r["path"]] >= per_leaf:
            continue
        seen_host.add(host)
        per[r["path"]] += 1
        out.append(r)
        if len(out) >= n:
            break
    return out


def probe(fetcher, row: dict, today: date) -> dict:
    url = row["url"]
    base = {"url": url, "title": row["title"], "desc": row["desc"], "path": row["path"], "state": "", "last_active": "", "text": ""}
    try:
        socket.getaddrinfo(urlsplit(url).hostname or "", None)
    except OSError:
        return {**base, "state": "dead"}
    if not fetcher.allowed(url):
        return {**base, "state": "blocked"}
    fetcher.wait(urlsplit(url).netloc)
    try:
        r = fetcher.session.get(url, timeout=12, stream=True, allow_redirects=True)
    except requests.RequestException:
        return {**base, "state": "dead"}
    try:
        if r.status_code >= 400 or "html" not in r.headers.get("Content-Type", "").lower():
            return {**base, "state": "dead" if r.status_code >= 400 else "blocked"}
        html = decode_body(r.raw.read(pc.READ_BYTES, decode_content=True), r.headers.get("Content-Type", ""))
        info = pc.analyze(html, r.headers, r.url, url, f"{row['title']} {row['desc']}", today)
        text = redact_emails(pc.page_summary(html)).replace("\t", " ").replace("\n", " ")
        state = "alive" if info["state"] == "alive" else "dead"
        return {**base, "state": state, "last_active": info["last_active"], "text": " ".join(text.split())[:2500]}
    except (requests.RequestException, OSError):
        return {**base, "state": "dead"}
    finally:
        r.close()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--catalogue", type=Path, default=Path("data/curlie/catalogue.tsv.gz"))
    ap.add_argument("--out", type=Path, default=Path("data/spike/content_sample.tsv.gz"))
    ap.add_argument("--contact", required=True)
    ap.add_argument("--n", type=int, default=1000)
    ap.add_argument("--per-leaf", type=int, default=6)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--budget", type=int, default=900)
    a = ap.parse_args(argv)
    shop_finder.UA = shop_finder.UA_TEMPLATE.format(contact=a.contact)
    fetcher = shop_finder.Fetcher(1.0, ua=shop_finder.UA)
    rows = sample(a.catalogue, a.n, a.per_leaf, a.seed)
    deadline, today = time.time() + a.budget, date.today()
    with ThreadPoolExecutor(max_workers=48) as pool:
        res = [r for r in pool.map(lambda r: probe(fetcher, r, today) if time.time() < deadline else None, rows) if r]
    a.out.parent.mkdir(parents=True, exist_ok=True)
    cols = ["url", "title", "desc", "path", "state", "last_active", "text"]
    with gzip.open(a.out, "wt", encoding="utf-8") as h:
        h.write("\t".join(cols) + "\n")
        for r in res:
            h.write("\t".join(str(r[c]).replace("\t", " ").replace("\n", " ") for c in cols) + "\n")
    counts = defaultdict(int)
    for r in res:
        counts[r["state"]] += 1
    print({"planned": len(rows), "done": len(res), **counts})
    return 0


if __name__ == "__main__":
    sys.exit(main())
