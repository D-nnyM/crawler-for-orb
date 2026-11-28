"""Signs of life in a page: its newest date and its language (used by the crawler at every visit)."""

from __future__ import annotations

import re
from datetime import date, datetime, timedelta

EARLIEST = date(1995, 1, 1)
COPY_RE = re.compile(r"(?:©|&copy;|&#169;|&#xa9;|copyright)\s*(?:\(c\)\s*)?[^\d<]{0,30}((?:199\d|20[0-3]\d))"
                     r"(?:\s*(?:-|–|—|&ndash;|to)\s*((?:199\d|20[0-3]\d)))?", re.I)
META_DATE_RE = re.compile(r"(?:article:(?:modified|published)_time|og:updated_time|datePublished|dateModified|"
                          r"uploadDate)[\"'\s:=,>content]{1,12}(\d{4}-\d{2}-\d{2})", re.I)
TIME_RE = re.compile(r"<time[^>]+datetime=[\"'](\d{4}-\d{2}-\d{2})", re.I)
LANG_RE = re.compile(r"<html[^>]*\blang\s*=\s*[\"']?([A-Za-z]{2,3})", re.I)


def _valid_date(text: str, today: date) -> date | None:
    try:
        d = datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None
    return d if EARLIEST <= d <= today + timedelta(days=2) else None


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
        if EARLIEST.year <= year <= today.year:
            consider(date(year, 6, 30), "copyright")
    if last_modified:
        try:
            lm = datetime.strptime(last_modified[:25], "%a, %d %b %Y %H:%M:%S").date()
            if EARLIEST <= lm < today - timedelta(days=2):  # a Last-Modified of "now" is usually a dynamic page
                consider(lm, "last-modified")
        except ValueError:
            pass
    return (best[0], best[1]) if best else (None, "")


def page_language(html: str) -> str:
    """The primary language subtag from <html lang="...">, lowercase, or '' when the page does not say."""
    m = LANG_RE.search(html[:5000])
    return m.group(1).lower() if m else ""
