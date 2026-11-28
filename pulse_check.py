"""Pulse check: is a listed site still alive, and when did anyone last touch it?

For each site in the Curlie catalogue this makes one polite request to the home page (robots.txt is honoured) and
records:
  state  alive    loads and still looks like the listed site
         blocked  reachable, but robots.txt or a bot filter keeps us from reading it (kept, freshness unknown)
         failing  could not be reached or is parked / moved away; one failure is not enough to call it dead
         dead     failing on two checks at least three days apart (never shown on the globe)
  last_active   the newest sign of life found on the page (a copyright year, a dated post, Last-Modified)
  similarity    how much the page still resembles Curlie's description, 0-100 (low = the domain may have changed hands)

Results are written as small append-only shards (data/curlie/pulse/*.tsv.gz) so the repository does not grow by
a full copy on every run; the newest row for a site wins.
"""

from __future__ import annotations

import argparse
import gzip
import random
import re
import socket
import sys
import time
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

import requests

import shop_finder
from curlie_import import read_catalogue, registered_domain
from textfix import decode_body

__version__ = "0.1.0"

COLUMNS = ("url", "state", "reason", "status", "last_active", "signal", "similarity", "flags", "fails", "first_fail",
           "checked")
MIN_FAIL_GAP_DAYS = 3
READ_BYTES = 200_000
PARKED = re.compile(
    r"(domain\s+(?:name\s+)?(?:is\s+)?(?:for\s+sale|may\s+be\s+for\s+sale|has\s+expired|is\s+parked)|"
    r"buy\s+this\s+domain|this\s+domain\s+is\s+available|sedoparking|hugedomains|dan\.com/|afternic|"
    r"parkingcrew|bodis\.com|domain\s+parking|account\s+suspended|coming\s+soon\s+page\s+by|"
    r"future\s+home\s+of|under\s+construction\s+by\s+godaddy)", re.I)
COPY_RE = re.compile(r"(?:©|&copy;|&#169;|&#xa9;|copyright)\s*(?:\(c\)\s*)?[^\d<]{0,30}((?:199\d|20[0-3]\d))"
                     r"(?:\s*(?:-|–|—|&ndash;|to)\s*((?:199\d|20[0-3]\d)))?", re.I)
META_DATE_RE = re.compile(r"(?:article:(?:modified|published)_time|og:updated_time|datePublished|dateModified|"
                          r"uploadDate)[\"'\s:=,>content]{1,12}(\d{4}-\d{2}-\d{2})", re.I)
TIME_RE = re.compile(r"<time[^>]+datetime=[\"'](\d{4}-\d{2}-\d{2})", re.I)
TITLE_RE = re.compile(r"<title[^>]*>(.*?)</title>", re.I | re.S)
DESC_RE = re.compile(r"<meta[^>]+name=[\"'](?:description|og:description)[\"'][^>]*content=[\"']([^\"']*)", re.I)
HEAD_RE = re.compile(r"<h[12][^>]*>(.*?)</h[12]>", re.I | re.S)
TAG_RE = re.compile(r"<[^>]+>")
FLAG_PATTERNS = {
    "flash": re.compile(r"\.swf\b|shockwave-flash", re.I),
    "marquee": re.compile(r"<marquee\b", re.I),
    "no-viewport": None,  # set from the head below
}
STOP = {"with", "that", "this", "from", "your", "have", "site", "website", "page", "home", "welcome", "about",
        "contact", "official", "links", "information", "and", "the", "for"}


def tokens(text: str) -> set[str]:
    return {w for w in re.findall(r"[^\W\d_]{4,}", text.lower()) if w not in STOP}


def similarity(listed: str, page: str) -> int:
    """0-100: share of the smaller word set that appears in both."""
    a, b = tokens(listed), tokens(page)
    if not a or not b:
        return 0
    return round(100 * len(a & b) / min(len(a), len(b)))


def _valid_date(text: str, today: date) -> date | None:
    try:
        d = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
    return d if date(1993, 1, 1) <= d <= today + timedelta(days=2) else None


def newest_signal(html: str, last_modified: str | None, today: date) -> tuple[date | None, str]:
    """The newest sign of life in a page and where it came from."""
    best: tuple[date, str] | None = None

    def consider(d: date | None, label: str):
        nonlocal best
        if d and (best is None or d > best[0]):
            best = (d, label)

    for m in TIME_RE.finditer(html):
        consider(_valid_date(m.group(1), today), "time")
    for m in META_DATE_RE.finditer(html):
        consider(_valid_date(m.group(1), today), "meta")
    for m in COPY_RE.finditer(html):
        year = int(m.group(2) or m.group(1))
        if 1993 <= year <= today.year:
            consider(date(year, 6, 30), "copyright")
    if last_modified:
        try:
            lm = datetime.strptime(last_modified[:25], "%a, %d %b %Y %H:%M:%S").date()
            if lm < today - timedelta(days=2):  # a Last-Modified of "now" is usually a dynamic page, not a sign
                consider(lm, "last-modified")
        except ValueError:
            pass
    return (best[0], best[1]) if best else (None, "")


def page_summary(html: str) -> str:
    title = TITLE_RE.search(html)
    desc = DESC_RE.search(html)
    heads = " ".join(TAG_RE.sub(" ", h) for h in HEAD_RE.findall(html)[:6])
    body = TAG_RE.sub(" ", re.sub(r"(?is)<(script|style)[^>]*>.*?</\1>", " ", html[:60_000]))
    return " ".join([TAG_RE.sub(" ", title.group(1)) if title else "", desc.group(1) if desc else "", heads,
                     body[:2000]])


def analyze(html: str, headers: dict, final_url: str, original_url: str, listed_text: str, today: date) -> dict:
    """The verdict for a page that loaded."""
    lowered = html[:30_000]
    flags = []
    if FLAG_PATTERNS["flash"].search(html):
        flags.append("flash")
    if FLAG_PATTERNS["marquee"].search(html):
        flags.append("marquee")
    if "viewport" not in html[:20_000].lower():
        flags.append("no-viewport")
    if urlsplit(final_url).scheme != "https":
        flags.append("http")
    moved = registered_domain(urlsplit(final_url).hostname or "") != registered_domain(urlsplit(original_url).hostname or "")
    parked = bool(PARKED.search(lowered)) or (len(TAG_RE.sub("", html).strip()) < 80 and moved)
    sim = similarity(listed_text, page_summary(html))
    last, signal = newest_signal(html, headers.get("Last-Modified"), today)
    out = {"similarity": sim, "flags": ",".join(flags), "last_active": last.isoformat() if last else "",
           "signal": signal, "state": "alive", "reason": ""}
    if parked:
        out.update(state="failing", reason="parked")
    elif moved and sim == 0:
        out.update(state="failing", reason="moved")
    return out


def check_site(fetcher: shop_finder.Fetcher, url: str, listed_text: str, today: date) -> dict:
    """One polite request to a site's home page."""
    base = {"url": url, "status": "", "last_active": "", "signal": "", "similarity": "", "flags": ""}
    host = urlsplit(url).hostname or ""
    try:
        socket.getaddrinfo(host, None)
    except OSError:
        return {**base, "state": "failing", "reason": "no-dns"}
    if not fetcher.allowed(url):
        netloc = f"{urlsplit(url).scheme}://{urlsplit(url).netloc}"
        if netloc in fetcher.robots_unreachable:
            return {**base, "state": "failing", "reason": "unreachable"}
        return {**base, "state": "blocked", "reason": "robots"}
    fetcher.wait(urlsplit(url).netloc)
    try:
        r = fetcher.session.get(url, timeout=12, stream=True, allow_redirects=True)
    except requests.RequestException as err:
        return {**base, "state": "failing", "reason": type(err).__name__}
    try:
        base["status"] = r.status_code
        if r.status_code in (401, 403, 429):
            return {**base, "state": "blocked", "reason": f"http-{r.status_code}"}
        if r.status_code >= 400:
            return {**base, "state": "failing", "reason": f"http-{r.status_code}"}
        ctype = r.headers.get("Content-Type", "")
        if "html" not in ctype.lower():
            return {**base, "state": "alive", "reason": "not-html"}
        html = decode_body(r.raw.read(READ_BYTES, decode_content=True), ctype)
        return {**base, **analyze(html, r.headers, r.url, url, listed_text, today)}
    except (requests.RequestException, OSError) as err:
        return {**base, "state": "failing", "reason": type(err).__name__}
    finally:
        r.close()


def settle(result: dict, previous: dict | None, today: date) -> dict:
    """Apply the two-failures-three-days-apart rule and carry the failure history forward."""
    prev_fails = int(previous["fails"]) if previous and previous.get("fails") else 0
    first = previous.get("first_fail", "") if previous else ""
    if result["state"] == "failing":
        fails = prev_fails + 1
        first = first or today.isoformat()
        gap = (today - date.fromisoformat(first)).days if first else 0
        if fails >= 2 and gap >= MIN_FAIL_GAP_DAYS:
            result["state"] = "dead"
        return {**result, "fails": fails, "first_fail": first, "checked": today.isoformat()}
    return {**result, "fails": 0, "first_fail": "", "checked": today.isoformat()}


def read_pulse(folder: Path) -> dict[str, dict]:
    """The newest row for every site across all shards (shards are read oldest first)."""
    latest: dict[str, dict] = {}
    for shard in sorted(folder.glob("*.tsv.gz")):
        with gzip.open(shard, "rt", encoding="utf-8", newline="") as handle:
            header = handle.readline().rstrip("\n").split("\t")
            for line in handle:
                row = dict(zip(header, line.rstrip("\n").split("\t"), strict=False))
                latest[row["url"]] = row
    return latest


def write_shard(folder: Path, rows: list[dict], today: date) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    n = len(list(folder.glob(f"{today.isoformat()}-*.tsv.gz"))) + 1
    path = folder / f"{today.isoformat()}-{n:02d}.tsv.gz"
    with gzip.open(path, "wt", encoding="utf-8", compresslevel=9, newline="") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in rows:
            handle.write("\t".join(str(row.get(c, "")).replace("\t", " ") for c in COLUMNS) + "\n")
    return path


def pick_batch(catalogue: list[dict], pulse: dict[str, dict], today: date, limit: int, per_host: int,
               recheck_days: int = 30, kinds: str = "") -> list[dict]:
    """Unchecked sites first (independent-looking ones before the rest), then failing ones, then the oldest checks;
    at most per_host sites from one host and interleaved by host so no host is hit in a burst."""
    def due(row):
        p = pulse.get(row["url"])
        if p is None:
            return 0 if row["kind"] == "i" else 1
        if p["state"] == "dead":
            return None
        if p["state"] == "failing":
            return 2 if (today - date.fromisoformat(p["checked"])).days >= MIN_FAIL_GAP_DAYS else None
        return 3 if (today - date.fromisoformat(p["checked"])).days >= recheck_days else None

    rng = random.Random(today.toordinal())
    buckets: dict[tuple, list[dict]] = defaultdict(list)
    for row in catalogue:
        if kinds and row["kind"] not in kinds:
            continue
        rank = due(row)
        if rank is not None:
            buckets[(rank, urlsplit(row["url"]).netloc.lower())].append(row)
    ordered: list[dict] = []
    by_rank: dict[int, list[list[dict]]] = defaultdict(list)
    for (rank, _host), rows in buckets.items():
        rng.shuffle(rows)
        by_rank[rank].append(rows[:per_host])
    for rank in sorted(by_rank):
        groups = by_rank[rank]
        rng.shuffle(groups)
        depth = 0
        while groups and len(ordered) < limit:
            for g in groups:
                if depth < len(g) and len(ordered) < limit:
                    ordered.append(g[depth])
            depth += 1
            groups = [g for g in groups if depth < len(g)]
        if len(ordered) >= limit:
            break
    return ordered


def run(catalogue_path: Path, folder: Path, contact: str, limit: int, workers: int, budget_s: int,
        per_host: int = 5, today: date | None = None, kinds: str = "") -> dict:
    today = today or date.today()
    shop_finder.UA = shop_finder.UA_TEMPLATE.format(contact=contact)
    catalogue = list(read_catalogue(catalogue_path))
    pulse = read_pulse(folder)
    batch = pick_batch(catalogue, pulse, today, limit, per_host, kinds=kinds)
    fetcher = shop_finder.Fetcher(1.0, ua=shop_finder.UA)
    deadline = time.time() + budget_s
    results: list[dict] = []

    def work(row):
        if time.time() > deadline:
            return None
        res = check_site(fetcher, row["url"], f"{row['title']} {row['desc']}", today)
        return settle(res, pulse.get(row["url"]), today)

    with ThreadPoolExecutor(max_workers=workers) as pool:
        for res in pool.map(work, batch):
            if res:
                results.append(res)
    if results:
        write_shard(folder, results, today)
    states = defaultdict(int)
    for r in results:
        states[r["state"]] += 1
    return {"checked": len(results), "planned": len(batch), "states": dict(states), "known_before": len(pulse),
            "catalogue": len(catalogue)}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--catalogue", type=Path, default=Path("data/curlie/catalogue.tsv.gz"))
    parser.add_argument("--out", type=Path, default=Path("data/curlie/pulse"))
    parser.add_argument("--contact", required=True, help="email or website shown to the sites in the User-Agent")
    parser.add_argument("--limit", type=int, default=20000)
    parser.add_argument("--workers", type=int, default=64)
    parser.add_argument("--kinds", default="", help="only check entries of these kinds, e.g. 'obp' (default: all)")
    parser.add_argument("--budget", type=int, default=1500, help="seconds before the run stops starting new checks")
    args = parser.parse_args(argv)
    print(run(args.catalogue, args.out, args.contact, args.limit, args.workers, args.budget, kinds=args.kinds))
    return 0


if __name__ == "__main__":
    sys.exit(main())
