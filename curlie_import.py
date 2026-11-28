"""Filter the Curlie directory dump down to the arts, in every language, and vet it with simple rules.

Curlie (https://curlie.org) is a human-edited web directory whose data is released under CC BY 3.0, so any use of
it must credit Curlie. The download is a tar.gz of tab-separated files: `*-c.tsv` (url, title, description,
category id) and `*-s.tsv` (category id, full path, entries, description, geo). This module reads those, keeps
the entries filed under an arts-related category (music, visual art, crafts, fashion, film, writing, ...), drops
clearly commercial services (law, accounting, finance, ...), labels each entry and writes one compact catalogue.

Every kept entry gets:
  kind  i = independent-looking, o = organization or institution, b = company or brand, p = big platform
  shop  1 when it sits under a shopping category (shops are an attribute, never a requirement)
  lang  the language of the directory branch it was filed in ("en" outside the World branches)
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from textfix import redact_emails

__version__ = "0.1.0"

ATTRIBUTION = 'Directory data from <a href="https://curlie.org">Curlie.org</a>, the human-edited web directory (CC BY 3.0).'

# Whole words (accent-folded, lower case) that mark a category as art in some form.
ART_WORDS = {
    "art", "arts", "arte", "artes", "kunst", "kunsten", "film", "films", "kino", "mode", "moda", "dance", "danza",
    "tanz", "danse", "theatre", "theater", "teatro", "music", "musik", "musique", "musica", "muziek", "poetry",
    "poesie", "poesia", "fashion", "clothing", "jewelry", "jewellery", "crafts", "craft", "design", "comics",
    "bands", "ballet", "opera", "radio", "games", "game", "gaming", "spiele", "jeux", "giochi", "juegos", "gry",
}
# Word prefixes (at least five letters) for the same purpose.
ART_STEMS = (
    "photograph", "fotograf", "fotografi", "handicraft", "handwerk", "artisan", "artigian", "artesan", "ceram",
    "keram", "pottery", "sculpt", "skulptur", "scultur", "escultur", "painting", "malerei", "pittura", "pintura",
    "peintur", "illustr", "animat", "cartoon", "literat", "letteratur", "writer", "architect", "architekt",
    "arquitect", "architett", "theatr", "teatr", "perform", "cinema", "movie", "televis", "gallery",
    "galeri", "galerie", "muzyk", "muzik", "weaving", "knitting", "quilt", "sewing", "embroider", "craftsm",
    "jewel", "schmuck", "bijou", "gioiell", "joyer", "vetement", "kleidung", "abbigliament", "ropa", "tattoo",
    "tatouage", "tatuaj", "tatuagg", "woodwork", "calligraph", "typograph", "origami",
    "puppet", "circus", "comedy", "storytell", "novel", "fiction", "poem", "lyric", "songwrit",
    "composer", "orchestra", "choir", "chorus", "singer", "guitar", "piano", "hiphop", "ambient",
    # Cyrillic
    "искусств", "музык", "фотограф", "кино", "театр", "дизайн", "литератур", "мода", "одежд", "рукодел", "танц",
    "живопис", "скульптур", "ремесл",
)
# Words from scripts that have no spaces: matched anywhere inside a segment.
ART_CJK = (
    "アート", "芸術", "藝術", "艺术", "美術", "美术", "音楽", "音乐", "音樂", "写真", "摄影", "映画", "电影", "電影",
    "演劇", "演剧", "デザイン", "设计", "設計", "ファッション", "时尚", "時尚", "工芸", "手芸", "文学", "文學", "漫画",
    "漫畫", "アニメ", "舞踊", "ダンス", "劇", "ゲーム", "游戏", "遊戲",
)
# A category with one of these words anywhere in its path is not art (commercial services and the like).
EXCLUDE_WORDS = {
    "adult", "accounting", "law", "lawyers", "legal", "insurance", "banking", "bank", "finance", "financial",
    "investing", "mortgage", "mortgages", "estate", "consulting", "consultants", "staffing", "recruitment",
    "software", "hardware", "programming", "security", "pharmacy", "pharmaceuticals", "dentistry", "dental",
    "automotive", "telecommunications", "chemicals", "construction", "industrial", "gambling", "casinos",
    "escort", "escorts", "erotic", "sex", "fetish", "nudism", "weapons", "tobacco", "bookkeeping", "tax",
    "taxes", "management", "web", "website", "websites", "webdesign", "internet", "martial", "lottery", "bingo", "poker", "betting", "nonwovens", "sports", "sport", "logistics", "shipping", "freight", "plumbing", "roofing", "hvac", "cleaning", "pest",
}
SHOP_WORDS = {
    "shopping", "shop", "shops", "store", "stores", "retail", "boutique", "boutiques", "onlineshops", "onlineshop",
    "einkaufen", "achats", "acquisti", "compras", "オンラインショップ", "ショッピング", "marketplace", "marketplaces",
}
ORG_PATH_WORDS = {
    "organizations", "organisations", "associations", "societies", "education", "schools", "colleges",
    "universities", "museums", "libraries", "archives", "festivals", "government", "foundations", "institutes",
    "orchestras", "ensembles", "unions", "awards", "conferences", "organisationen", "verbande", "verbaende",
    "vereine", "associazioni", "asociaciones", "museen", "musees", "musei", "museos",
}
BRAND_PATH_WORDS = {
    "companies", "company", "record", "labels", "studios", "publishers", "manufacturers", "producers",
    "distributors", "networks", "channels", "unternehmen", "firmen", "entreprises", "aziende", "empresas",
    "agencies", "agentur",
}
ORG_TITLE = re.compile(
    r"\b(association|society|university|college|museum|foundation|institute|council|federation|school|academy|"
    r"library|archive|festival|orchestra|ministry|department|conservatory|conservatoire|verein|stiftung)\b", re.I)
BRAND_TITLE = re.compile(r"\b(inc|ltd|llc|gmbh|corp|corporation|co\.|s\.a\.|plc|records|studios|entertainment|"
                         r"productions|publishing|publishers|group|network|magazine|news)\b\.?", re.I)
PLATFORM_DOMAINS = {
    "wikipedia.org", "imdb.com", "amazon.com", "amazon.co.uk", "amazon.de", "ebay.com", "facebook.com", "youtube.com",
    "twitter.com", "x.com", "instagram.com", "spotify.com", "last.fm", "allmusic.com", "discogs.com", "myspace.com",
    "flickr.com", "deviantart.com", "pinterest.com", "tumblr.com", "bandcamp.com", "soundcloud.com", "etsy.com",
    "walmart.com", "target.com", "barnesandnoble.com", "rottentomatoes.com", "goodreads.com", "wikia.com",
    "fandom.com", "blogspot.com", "wordpress.com", "tripod.com", "geocities.com", "angelfire.com",
}
# Hosts that hand every person a page; the page itself is independent, the host is not a brand.
PERSONAL_HOSTS = {"blogspot.com", "wordpress.com", "tripod.com", "geocities.com", "angelfire.com", "bandcamp.com",
                  "etsy.com", "tumblr.com", "deviantart.com", "myspace.com", "soundcloud.com"}
# Excluded wherever they appear inside a CJK path segment.
EXCLUDE_CJK = ("网站", "網站", "ウェブ", "ホームページ", "コンピュータ", "電腦", "计算机", "武道")
# English category paths that are creative work even though their branch is otherwise left out: web and graphic
# designers who work for themselves, type and design studios, architects, and shops for art-adjacent goods.
_WEB = "Computers/Internet/Web_Design_and_Development/Designers/"
INCLUDE_PREFIXES = (
    _WEB + "Freelance", _WEB + "Dynamic_and_Multimedia", _WEB + "Arts_and_Entertainment", "Computers/Graphics/Fonts",
    "Business/Business_Services/Design", "Business/Construction_and_Maintenance/Design/Architects",
    "Business/Construction_and_Maintenance/Design/Interior_Designers",
    "Business/Construction_and_Maintenance/Design/Illustration_and_Rendering",
    "Shopping/Entertainment/Recordings", "Shopping/Entertainment/Performing_Arts",
    "Shopping/Entertainment/Television_and_Movies", "Shopping/Publications/Books", "Shopping/Gifts/Stationery",
    "Shopping/Gifts/Personalized", "Shopping/Home_and_Garden/Decor_and_Design", "Shopping/Ethnic_and_Regional",
)
ORG_TLDS = {"edu", "gov", "mil", "int"}

LANG_CODES = {
    "Deutsch": "de", "Français": "fr", "Italiano": "it", "Español": "es", "Japanese": "ja", "Russian": "ru",
    "Nederlands": "nl", "Polski": "pl", "Türkçe": "tr", "Português": "pt", "Svenska": "sv", "Dansk": "da",
    "Norsk": "no", "Suomi": "fi", "Česky": "cs", "Català": "ca", "Chinese_Simplified": "zh",
    "Chinese_Traditional": "zh-Hant", "Magyar": "hu", "Română": "ro", "Ukrainian": "uk", "Greek": "el",
    "Hebrew": "he", "Bulgarian": "bg", "Slovensky": "sk", "Lietuvių": "lt", "Korean": "ko", "Arabic": "ar",
    "Persian": "fa", "Thai": "th", "Indonesian": "id", "Hindi": "hi", "Hrvatski": "hr", "Srpski": "sr",
    "Slovenščina": "sl", "Eesti": "et", "Latviešu": "lv", "Íslenska": "is", "Vietnamese": "vi",
}
DESC_MAX = 220
COLUMNS = ("url", "title", "desc", "path", "lang", "kind", "shop")


def words(text: str) -> list[str]:
    """Accent-folded lower-case words of a path segment or title; CJK text is kept as is."""
    folded = unicodedata.normalize("NFKD", text.replace("_", " ").replace("-", " "))
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch)).lower()
    return re.findall(r"[^\W_]+", folded)


def is_art_segment(segment: str) -> bool:
    if any(token in segment for token in ART_CJK):
        return True
    for word in words(segment):
        if word in ART_WORDS or (len(word) >= 5 and word.startswith(ART_STEMS)):
            return True
    return False


def classify_category(path: str) -> tuple[str, str, bool] | None:
    """(clean path, language, shop) for an in-scope category path, else None."""
    segments = path.split("/")
    lang = "en"
    if segments[0] == "World" and len(segments) > 1:
        lang = LANG_CODES.get(segments[1], segments[1].lower())
    clean = "/".join(segments)
    if segments[0] == "Adult":
        return None
    if clean.startswith(INCLUDE_PREFIXES):  # creative parts of otherwise excluded branches
        shop = int(segments[0] == "Shopping")
        return " / ".join(seg.replace("_", " ") for seg in segments), lang, bool(shop)
    if segments[0] in {"Computers", "Health", "Science", "News", "Top"}:
        return None
    found = [w for seg in segments for w in words(seg)]
    if any(w in EXCLUDE_WORDS for w in found) or any(c in seg for seg in segments for c in EXCLUDE_CJK):
        return None
    body = segments[2:] if segments[0] == "World" else segments
    if not any(is_art_segment(seg) for seg in body):
        return None
    shop = int(segments[0] == "Shopping" or any(w in SHOP_WORDS for w in found))
    return " / ".join(seg.replace("_", " ") for seg in body), lang, bool(shop)


def registered_domain(host: str) -> str:
    parts = host.lower().removeprefix("www.").split(".")
    if len(parts) >= 3 and (parts[-2] in {"co", "com", "org", "net", "ac", "gov", "edu"} and len(parts[-1]) == 2):
        return ".".join(parts[-3:])
    return ".".join(parts[-2:]) if len(parts) >= 2 else host


def normalize_url(url: str) -> str | None:
    """A comparable form of the url for de-duplication, or None when it is not a usable web address."""
    try:
        parts = urlsplit(url.strip())
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or "." not in (parts.hostname or ""):
        return None
    host = parts.hostname.removeprefix("www.")
    return host + (parts.path.rstrip("/") or "") + (f"?{parts.query}" if parts.query else "")


def entry_kind(url: str, title: str, path: str) -> str:
    """i independent-looking, o organization or institution, b company or brand, p big platform."""
    host = (urlsplit(url).hostname or "").lower().removeprefix("www.")
    domain = registered_domain(host)
    if domain in PERSONAL_HOSTS or host in PERSONAL_HOSTS:
        return "i"
    if domain in PLATFORM_DOMAINS:
        return "p"
    if host.rsplit(".", 1)[-1] in ORG_TLDS or ".ac." in host or ".edu." in host or ".gov." in host:
        return "o"
    path_words = {w for seg in path.split(" / ") for w in words(seg)}
    if ORG_TITLE.search(title) or path_words & ORG_PATH_WORDS:
        return "o"
    if BRAND_TITLE.search(title) or path_words & BRAND_PATH_WORDS:
        return "b"
    return "i"


def tidy(text: str, limit: int) -> str:
    text = redact_emails(re.sub(r"\s+", " ", text).strip())
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def read_categories(src: Path) -> dict[str, tuple[str, str, bool]]:
    """Category id -> (clean path, language, shop) for every in-scope category."""
    scope: dict[str, tuple[str, str, bool]] = {}
    for name in sorted(src.glob("*-s.tsv")):
        with open(name, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fields = line.rstrip("\n").split("\t")
                if len(fields) < 2:
                    continue
                hit = classify_category(fields[1])
                if hit:
                    scope[fields[0]] = hit
    return scope


def import_dump(src: Path, out: Path) -> dict:
    """Write out/catalogue.tsv.gz and out/stats.json from the unpacked dump in src; returns the statistics."""
    scope = read_categories(src)
    best: dict[str, tuple] = {}
    seen = 0
    for name in sorted(src.glob("*-c.tsv")):
        with open(name, encoding="utf-8", errors="replace") as handle:
            for line in handle:
                fields = line.rstrip("\n").split("\t")
                if len(fields) < 4:
                    continue
                seen += 1
                hit = scope.get(fields[-1])
                if not hit:
                    continue
                key = normalize_url(fields[0])
                if not key:
                    continue
                path, lang, shop = hit
                current = best.get(key)
                if current is None or path.count("/") > current[3].count("/"):  # the more specific category wins
                    title = tidy(fields[1], 120) or key
                    best[key] = (fields[0].strip(), title, tidy(" ".join(fields[2:-1]), DESC_MAX), path, lang,
                                 entry_kind(fields[0], title, path), int(shop))
    out.mkdir(parents=True, exist_ok=True)
    with gzip.open(out / "catalogue.tsv.gz", "wt", encoding="utf-8", compresslevel=9, newline="") as handle:
        handle.write("\t".join(COLUMNS) + "\n")
        for row in sorted(best.values(), key=lambda r: (r[4], r[3], r[0])):
            handle.write("\t".join(str(v).replace("\t", " ") for v in row) + "\n")
    stats = {
        "source_rows": seen, "kept": len(best), "categories": len(scope),
        "by_lang": dict(Counter(r[4] for r in best.values()).most_common(40)),
        "by_kind": dict(Counter(r[5] for r in best.values())),
        "shops": sum(r[6] for r in best.values()),
        "attribution": ATTRIBUTION,
    }
    (out / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return stats


def read_catalogue(path: Path):
    """Yield the catalogue rows as dicts."""
    with gzip.open(path, "rt", encoding="utf-8", newline="") as handle:
        header = handle.readline().rstrip("\n").split("\t")
        for line in handle:
            yield dict(zip(header, line.rstrip("\n").split("\t"), strict=False))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("src", type=Path, help="folder with the unpacked Curlie *-c.tsv and *-s.tsv files")
    parser.add_argument("out", type=Path, help="folder to write catalogue.tsv.gz and stats.json into")
    args = parser.parse_args(argv)
    stats = import_dump(args.src, args.out)
    print(json.dumps({k: v for k, v in stats.items() if k != "attribution"}, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
