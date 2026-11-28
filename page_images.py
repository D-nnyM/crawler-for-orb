"""Pick the few images on a page that best show what a site looks like (never downloads anything)."""

from __future__ import annotations

from urllib.parse import urljoin as _urljoin

from bs4 import BeautifulSoup

SKIP_WORDS = ("logo", "icon", "avatar", "sprite", "favicon", "badge", "button", "banner")
SKIP_SUFFIXES = (".svg", ".ico", ".gif")
MIN_SIDE = 100


def urljoin(base: str, href: str) -> str:
    try:
        return _urljoin(base, href)
    except ValueError:
        return ""


def _side_too_small(value) -> bool:
    try:
        return int(str(value).strip().rstrip("px")) < MIN_SIDE
    except ValueError:
        return False


def _raw_src(img) -> str:
    src = (img.get("src") or "").strip()
    if not src or src.startswith("data:"):
        src = (img.get("data-src") or img.get("data-lazy-src") or "").strip() or src
    if not src or src.startswith("data:"):
        first = (img.get("srcset") or img.get("data-srcset") or "").strip().split(",")[0].strip().split()
        src = first[0] if first else ""
    return src


def _usable(url: str) -> bool:
    if not url.startswith(("http://", "https://")):
        return False
    return not url.lower().split("?")[0].endswith(SKIP_SUFFIXES)


def candidate_images(soup: BeautifulSoup, base_url: str, max_n: int = 4) -> list[str]:
    """Absolute http(s) image URLs: og:image, twitter:image, then content images in page order."""
    out: list[str] = []

    def add(raw: str) -> None:
        url = urljoin(base_url, raw) if raw else ""
        if url and _usable(url) and url not in out:
            out.append(url)

    for key in ("og:image", "twitter:image"):
        tag = soup.find("meta", attrs={"property": key}) or soup.find("meta", attrs={"name": key})
        if tag and tag.get("content"):
            add(tag["content"].strip())
    for img in soup.find_all("img"):
        if len(out) >= max_n:
            break
        if _side_too_small(img.get("width", "999")) or _side_too_small(img.get("height", "999")):
            continue
        raw = _raw_src(img)
        label = " ".join([raw.rsplit("/", 1)[-1], img.get("alt") or "", " ".join(img.get("class") or [])]).lower()
        if any(w in label for w in SKIP_WORDS):
            continue
        add(raw)
    return out[:max_n]
