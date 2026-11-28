#!/usr/bin/env python3
"""
shop_finder.py - experiment: discover small independent creators across creative fields.

DISCOVERY finds creator sites without you supplying them:
    --mastodon-tags      hashtag timelines + the website links people put in bios/posts/profile fields
    --osm                OpenStreetMap shops (e.g. shop=tattoo, shop=clothes) that list a website, by country
    --marginalia-query   topic search on Marginalia (small-web search engine)
    --feeds              a list of small-web sites/feeds (OPML or one URL per line)
    plus your own seeds file, if you have one (a seed can also be a "roundup" article, see --roundups).

CRAWL visits each discovered site (breadth first) and records, for each one:
    - what it is about (title, description, preview image, text sample, creative fields),
    - whether it looks like an independent creator vs a platform / institution / publication / app,
    - rough independence signals (trackers, ads, affiliate links, About page, first-person voice),
    - shop status: active / empty (shop set up, nothing in it yet) / marketplace / none,
    - Instagram / TikTok handles the site links to (the open-web side of those platforms),
    - with --expand-depth, finds more creators through blogroll/friends links, studio "artists/team"
      pages, and (with --roundups) the outbound links of "best X brands / artists to follow" articles.

Shop status is an attribute for filtering later, never a requirement for a site to be kept.
All labels and scores are heuristics with hand-set weights, not verdicts.

Usage:
    pip install requests beautifulsoup4
    python shop_finder.py --mastodon-tags ceramics,pottery --fields all --expand-depth 1 \\
        --contact you@example.com --out results
"""

import argparse
import csv
import json
import os
import random
import re
import sys
import threading
import time
import urllib.robotparser as robotparser
import warnings
from collections import Counter, defaultdict, deque
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from html import unescape
from urllib.parse import ParseResult, quote, urldefrag
from urllib.parse import urljoin as _urljoin
from urllib.parse import urlparse as _urlparse

import requests
from bs4 import BeautifulSoup

from freshness import newest_signal, page_language
from page_images import candidate_images
from style_match import PageText, StyleMatcher
from styles import load_styles
from textfix import decode_body, redact_emails

try:  # bio text that merely looks like a URL is harmless; the warning only confuses
    from bs4 import MarkupResemblesLocatorWarning

    warnings.filterwarnings("ignore", category=MarkupResemblesLocatorWarning)
except ImportError:  # older bs4 has no such warning
    pass



def urljoin(base, href):
    """urllib's urljoin, but a malformed link (e.g. "http://[x") gives "" instead of crashing the crawl."""
    try:
        return _urljoin(base, href)
    except ValueError:
        return ""


def urlparse(url, *args, **kwargs):
    """urllib's urlparse, but a malformed address gives an empty result instead of crashing the crawl."""
    try:
        return _urlparse(url, *args, **kwargs)
    except ValueError:
        return ParseResult("", "", "", "", "", "")


__version__ = "0.6.1.2"  # keep in step with pyproject.toml and CHANGELOG.md; the last number goes up per iteration
UA_TEMPLATE = "ShopFinderExperiment/" + __version__ + " (personal research script; contact: {contact})"
DEFAULT_CONTACT = "you@example.com"
UA = UA_TEMPLATE.format(contact=DEFAULT_CONTACT)  # replaced at runtime by --contact
TIMEOUT = 15
MAX_BYTES = 2_000_000
SHOPIFY_PROBE_LIMIT = 60
MARGINALIA_BASE = "https://api.marginalia.nu/public/search"  # unverified; override with --marginalia-base
OVERPASS_BASE = "https://overpass-api.de/api/interpreter"  # public OpenStreetMap query service
# Other public Overpass servers, tried when the main one is busy (addresses from memory, unverified).
OVERPASS_MIRRORS = ["https://overpass.kumi.systems/api/interpreter", "https://overpass.private.coffee/api/interpreter"]

# ---------------------------------------------------------------- site lists
# _TLD makes these match the brand's own domain (amazon.com, www.amazon.co.uk) but not a small
# shop on a platform subdomain that happens to share the name (apple.myshopify.com).
_TLD = r"\.(?:[a-z]{2,3}|(?:co|com|org|net)\.[a-z]{2})$"
# Marketplaces are deliberately not crawled: their terms restrict scraping, and the shops on
# them are better reached through the sellers' own sites.
MARKETPLACE = re.compile(
    r"(?:^|\.)(?:amazon|ebay|etsy|redbubble|teepublic|society6|zazzle|spreadshirt|teespring|aliexpress|temu)" + _TLD
)
BIGBRAND = re.compile(
    r"(?:^|\.)(?:walmart|target|nike|adidas|bestbuy|apple|shein|bhphotovideo|adorama|guess|guessfactory|reitmans|"
    r"gap|gapcanada|oldnavy|bananarepublic|athleta|hm|zara|uniqlo|forever21|dangerfield|gorman|gormanshop)" + _TLD
)
SOCIAL = re.compile(
    r"(?:^|\.)(?:instagram|facebook|twitter|youtube|tiktok|linkedin|pinterest|threads)"
    + _TLD
    + r"|(?:^|\.)(?:x\.com|youtu\.be)$"
)
# Never useful as "independent creator site" discoveries (big platforms, tip jars, profile-path hosts).
EXPAND_SKIP = re.compile(
    r"(?:^|\.)(?:wikipedia|wikimedia|github|gitlab|google|microsoft|medium|paypal|patreon|"
    r"ko-fi|buymeacoffee|spotify|soundcloud|vimeo|flickr|500px|behance|dribbble)"
    + _TLD
    + r"|(?:^|\.)(?:goo\.gl|archive\.org)$"
)
# Platform homepages (exact host, optional www.). People link to these from bios, but they are
# services, not creators. Their *subdomains* (someone.bandcamp.com) are still kept.
PLATFORM_APEX = {
    "bsky.app",
    "t.me",
    "note.com",
    "fed.brid.gy",
    "pixelfed.social",
    "pixelfed.de",
    "zonerama.com",
    "eu.zonerama.com",
    "mastodon.social",
    "mastodon.online",
    "mastodon.art",
    "mstdn.social",
    "mas.to",
    "hachyderm.io",
    "fosstodon.org",
    "wordpress.com",
    "blogspot.com",
    "tumblr.com",
    "substack.com",
    "bandcamp.com",
    "smugmug.com",
    "reddit.com",
    "discord.com",
    "discord.gg",
    "twitch.tv",
    "threads.net",
    "linktr.ee",
    "carrd.co",
    "itch.io",
    "neocities.org",
    "github.io",
    "notion.so",
    "notion.site",
    "wixsite.com",
    "squarespace.com",
    "webflow.io",
    "kickstarter.com",
    "gumroad.com",
    "bigcartel.com",
    "storenvy.com",
    "myshopify.com",
    "shopify.com",
}
# Universities, governments and similar: not small independent creators.
INSTITUTION = re.compile(r"\.(?:edu|gov|mil|int)$|\.(?:ac|edu|gov)\.[a-z]{2}$")
# Suffix -> hosting platform name. Informational only; small platform sites are often genuinely indie.
HOSTING = [
    ("blogspot.com", "blogspot"),
    ("wordpress.com", "wordpress.com"),
    ("tumblr.com", "tumblr"),
    ("substack.com", "substack"),
    ("bandcamp.com", "bandcamp"),
    ("neocities.org", "neocities"),
    ("github.io", "github-pages"),
    ("carrd.co", "carrd"),
    ("itch.io", "itch.io"),
    ("notion.site", "notion"),
    ("myportfolio.com", "adobe-portfolio"),
    ("format.com", "format"),
    ("pixieset.com", "pixieset"),
    ("smugmug.com", "smugmug"),
    ("squarespace.com", "squarespace"),
    ("wixsite.com", "wix"),
    ("webflow.io", "webflow"),
    ("ghost.io", "ghost"),
    ("pixelfed.de", "pixelfed"),
    ("myshopify.com", "shopify"),
    ("bigcartel.com", "bigcartel"),
    ("storenvy.com", "storenvy"),
    ("gumroad.com", "gumroad"),
]
# These hosts inject ad scripts into free blogs, so an ad script there says nothing about the author.
AD_INJECTING_HOSTS = {"blogspot", "wordpress.com", "tumblr"}
PLATFORM_HOSTS = ("myshopify.com", "bigcartel.com", "storenvy.com", "gumroad.com", "bandcamp.com")
# Link-in-bio pages: a page that is just a list of someone's links.
LINKHUBS = ("linktr.ee", "beacons.ai", "bio.link", "lnk.bio", "linkin.bio", "campsite.bio")

# ------------------------------------------------------------------ patterns
SHOP_TEXT = re.compile(
    r"^(?:the\s+|my\s+|our\s+|online\s+)?(?:shop|store|merch(?:andise)?|prints?(?:\s+shop)?|buy|"
    r"books?|zines?|goods|wares|apparel|clothing|tees?|t-?shirts?)\b",
    re.I,
)
STRONG_SHOP_TEXT = re.compile(r"^(?:the\s+|my\s+|our\s+|online\s+)?(?:shop|store|merch(?:andise)?)\b", re.I)
SHOP_PATH = re.compile(r"^/(?:shop|store|merch|products?|collections|prints)(?:/|$)", re.I)
ABOUT_TEXT = re.compile(r"^(?:about(?:\s+us|\s+me)?|our\s+story|story|who\s+we\s+are|the\s+makers?)$", re.I)
CART = re.compile(
    r"add[\s_-]*to[\s_-]*(?:cart|bag|basket)|sqs-add-to-cart|buy[\s_-]*now|data-product-id|product-form",
    re.I,
)
PRICE = re.compile(r"(?:[$€£]|USD|EUR|GBP)\s?\d{1,4}(?:[.,]\d{2})?")
MANY_PRICES = 5  # on a link the creator labels "Shop", this many price strings means it is a working shop
EMPTY_SHOP = re.compile(
    r"no products? (?:found|yet|available)|coming soon|nothing here yet|check back soon|no items|"
    r"currently (?:no|nothing)|shop (?:is )?(?:closed|opening)",
    re.I,
)
STRICT_COMMERCE = {"shopify", "bigcartel", "storenvy", "gumroad", "woocommerce", "bigcommerce"}
# Section names that usually hold links to other creators.
CONTEXT = re.compile(
    r"blogroll|links|friends|webring|collab|credits|partners|recommend|elsewhere|following|"
    r"favou?rites|inspir|community|people",
    re.I,
)
# Link text that leads to a studio's page listing its artists/team (who often have their own sites).
TEAM_TEXT = re.compile(
    r"^(?:our\s+|the\s+|meet\s+(?:the\s+|our\s+)?)?(?:artists?|team|resident artists?|guest artists?|crew|"
    r"people|staff|tattooers?|members?|makers?|designers?)$",
    re.I,
)
# An article that is a list of other people's work ("Best indie clothing brands", "artists to follow").
ROUNDUP_TITLE = re.compile(
    r"\b(?:best|top|favou?rite|brands?|artists? to (?:follow|watch|know)|directory|list of|roundup|round-up|"
    r"guide to|where to (?:buy|find)|makers?)\b",
    re.I,
)

PLATFORMS = [
    ("shopify", ["cdn.shopify.com", "shopify.theme", "myshopify.com"]),
    ("bigcartel", ["bigcartel.com", "big cartel"]),
    ("storenvy", ["storenvy.com"]),
    ("gumroad", ["gumroad.com"]),
    ("woocommerce", ["woocommerce"]),
    ("bigcommerce", ["bigcommerce.com"]),
    ("wix", ["wixstores", "wixapps"]),
    ("squarespace", ["squarespace.com", "sqs-"]),
]

DROPSHIP = {
    "supplier-refs": re.compile(r"aliexpress|oberlo|dsers|cjdropshipping|spocket|zendrop|autods|dropship", re.I),
    "fake-urgency": re.compile(
        r"only \d+ left|\d+ people (?:are )?(?:viewing|looking)|hurry|limited time|countdown|sold out soon", re.I
    ),
    "slow-shipping": re.compile(r"(?:10|12|15|20|25)\s*(?:-|–|to)\s*(?:20|25|30|45)\s*(?:business )?days", re.I),
    "sitewide-sale": re.compile(r"\b[5-9]0\s?% off|\bup to \d{2}% off", re.I),
}

# ---------------------------------------------------- creative fields
# Terms are regex fragments (no capturing groups). A field counts for a page when its weighted hits
# reach 3: a hit in the title/description weighs 3, a hit in the body text weighs 1. So one stray
# mention of "clothing" in a nav menu is not enough, but "Ceramics by Sam" in the title is.
# English only for now: sites in other languages are often missed (embeddings should replace this).
FIELD_TERMS = {
    "design": [
        "designers?",
        "design studio",
        "graphic design",
        "product design",
        "industrial design",
        "web design",
        "type design",
        "typefaces?",
        "typography",
        "branding",
        "interior design",
        "ux design",
        "ui design",
        "fashion design",
        "visual identity",
    ],
    "interactive-art": [
        "creative cod\\w+",
        "generative",
        "interactive (?:art|installation)s?",
        "new media",
        "touchdesigner",
        "p5\\.?js",
        "openframeworks",
        "glsl",
        "shaders?",
        "glitch art",
        "physical computing",
        "projection mapping",
        "audiovisual",
        "art installations?",
        "tech art\\w*",
        "immersive",
    ],
    "ceramics": [
        "ceramics?",
        "ceramicists?",
        "pottery",
        "potters?",
        "stoneware",
        "porcelain",
        "earthenware",
        "kilns?",
        "glazes?",
        "wheel[- ]thrown",
        "hand[- ]built",
    ],
    "textiles": [
        "textiles?",
        "weav\\w+",
        "knit\\w*",
        "crochet\\w*",
        "embroider\\w+",
        "quilt\\w*",
        "looms?",
        "fib(?:er|re) art\\w*",
        "natural dye\\w*",
        "dyeing",
        "tapestr(?:y|ies)",
        "sewing",
        "macram\\w+",
    ],
    "indie-clothing": [
        "clothing",
        "apparel",
        "garments?",
        "streetwear",
        "slow fashion",
        "fashion label",
        "handmade clothes",
        "t-?shirts?",
        "tees?",
        "hoodies?",
        "made[- ]to[- ]order",
        "capsule collection",
        "small[- ]batch",
    ],
    # "bandcamp" is deliberately not a term here: it made every Bandcamp-hosted page count as music.
    "music": [
        "music",
        "musicians?",
        "bands?",
        "albums?",
        "songwriters?",
        "composers?",
        "discography",
        "synthesi[sz]ers?",
        "modular synth\\w*",
        "gigs?",
    ],
    "photography": ["photo(?:s|graph\\w*)?", "darkroom", "35mm", "medium format", "lightroom"],
    "painting": [
        "paint(?:er|ers|ing|ings)",
        "oil paint\\w*",
        "acrylics?",
        "watercolou?rs?",
        "gouache",
        "canvas(?:es)?",
        "plein air",
    ],
    "tattoo": ["tattoo\\w*", "flash sheets?", "linework", "dotwork", "blackwork"],
    "illustration": [
        "illustrat\\w+",
        "comics?",
        "cartoon\\w*",
        "sketchbooks?",
        "character design",
        "drawings?",
        "concept art\\w*",
        "storyboard\\w*",
    ],
    "zines": [
        "zines?",
        "risograph",
        "riso",
        "minicomics?",
        "mini[- ]comics?",
        "self[- ]published",
        "small press",
        "chapbooks?",
    ],
}
FIELD_RX = {name: re.compile(r"\b(?:" + "|".join(terms) + r")\b", re.I) for name, terms in FIELD_TERMS.items()}

# ------------------------------------------------- independence signals
AD_SCRIPTS = re.compile(
    r"doubleclick\.net|googlesyndication|adsbygoogle|taboola|outbrain|criteo|amazon-adsystem|mgid\.com|"
    r"adsterra|ezoic|mediavine|adthrive|revcontent",
    re.I,
)
TRACKERS = {
    "google-analytics": re.compile(r"google-analytics\.com|googletagmanager\.com|gtag\(", re.I),
    "facebook-pixel": re.compile(r"connect\.facebook\.net|fbq\(", re.I),
    "hotjar": re.compile(r"hotjar", re.I),
    "clarity": re.compile(r"clarity\.ms", re.I),
    "segment": re.compile(r"cdn\.segment\.com|segment\.io", re.I),
    "mixpanel": re.compile(r"mixpanel", re.I),
    "tiktok-pixel": re.compile(r"analytics\.tiktok\.com", re.I),
}
AFFILIATE = re.compile(
    r"amzn\.to|amazon\.[a-z.]+/[^\"' ]*[?&]tag=|shareasale\.com|awin1\.com|skimresources|rstyle\.me|"
    r"liketk\.it|linksynergy|anrdoezrs|jdoqocy|tkqlhce|kqzyfj",
    re.I,
)
LISTICLE = re.compile(r"\b(?:top|best)\s+\d+\b|\b\d+\s+(?:best|top)\b|^\s*(?:the\s+)?best\s|buyer'?s guide", re.I)
APP_RX = [
    re.compile(p)
    for p in (
        r"sign ?up",
        r"log ?in",
        r"pricing",
        r"free trial",
        r"get started",
        r"app store|google play",
        r"create (?:an )?account",
    )
]
FIRST_PERSON = {"i", "i'm", "i've", "i'll", "my", "me", "we", "we're", "we've", "our"}
# Instagram paths that are not account handles.
IG_RESERVED = {
    "p",
    "reel",
    "reels",
    "explore",
    "accounts",
    "about",
    "stories",
    "tv",
    "direct",
    "legal",
    "developer",
    "web",
    "challenge",
    "directory",
}

_SECOND_LEVEL = {"co", "com", "org", "net", "ac", "gov", "edu", "or", "ne"}


def host_matches(host, domains):
    host = (host or "").lower()
    return any(host == d or host.endswith("." + d) for d in domains)


def is_linkhub(host):
    return host_matches(host, LINKHUBS)


def is_platform_apex(host):
    host = (host or "").lower()
    if host.startswith("www."):
        host = host[4:]
    return host in PLATFORM_APEX


def hosting_of(host):
    for suffix, name in HOSTING:
        if host_matches(host, [suffix]):
            return name
    return "own-domain"


def registrable_domain(host):
    """Rough 'example.co.uk' / 'example.com' for a hostname (no public-suffix list, so approximate)."""
    labels = (host or "").lower().split(".")
    if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in _SECOND_LEVEL:
        return ".".join(labels[-3:])
    return ".".join(labels[-2:])


def same_org(netloc_a, netloc_b):
    """Do two hosts belong to the same site/organization (docs.example.com vs events.example.com)?
    Subdomains of a hosting platform (alice.bandcamp.com vs bob.bandcamp.com) are different people."""
    a, b = netloc_a.lower(), netloc_b.lower()
    if a == b:
        return True
    ha, hb = a.split(":")[0], b.split(":")[0]
    if re.fullmatch(r"[\d.]+", ha) or re.fullmatch(r"[\d.]+", hb):
        return False
    if hosting_of(ha) != "own-domain" or hosting_of(hb) != "own-domain":
        return False
    return registrable_domain(ha) == registrable_domain(hb)


def site_key(url):
    """Identity of a site for de-duplication (link-in-bio pages are identified by path too)."""
    p = urlparse(url)
    host = (p.hostname or "").lower()
    if host.startswith("www."):
        host = host[4:]
    key = host + (f":{p.port}" if p.port else "")
    if is_linkhub(host):
        key += p.path.rstrip("/").lower()
    return key


def to_site_url(url):
    """Reduce a deep link to the site's root, so we land on the creator, not one post."""
    url = url.strip()
    p = urlparse(url)
    if is_linkhub(p.hostname):
        return urldefrag(url)[0]
    return f"{p.scheme}://{p.netloc}/"


# Why a discovered link was not turned into a site to visit. Only the first group is worth recording: those are
# real sites a person might still want to see (a chain's page, a marketplace); the rest are noise (broken links).
SKIP_REASONS_KEPT = {
    "social profile": "an Instagram/Facebook/YouTube/TikTok... page (handles are kept separately)",
    "marketplace": "an Etsy/Amazon/eBay... page (never fetched)",
    "big brand or chain": "a large retailer or chain",
    "big platform or tool": "GitHub, Google, Patreon, Spotify... (a platform, not a site of someone's own)",
    "bluesky profile": "a Bluesky profile",
    "store locator": "a chain's store-locator page",
    "platform page": "a hosting platform's homepage or a profile on it",
}


def discovery_check(href, exclude_netloc=None):
    """(site_url, reason). site_url is a candidate creator-site URL or None; reason says why it is None
    ('' for broken or irrelevant links, otherwise a key of SKIP_REASONS_KEPT)."""
    if not href:
        return None, ""
    p = urlparse(href.strip())
    if p.scheme not in ("http", "https") or not p.netloc:
        return None, ""
    host = (p.hostname or "").lower()
    if not re.fullmatch(r"(?:[\w-]+\.)+[\w-]{2,}|\d{1,3}(?:\.\d{1,3}){3}", host):
        return None, ""  # malformed (e.g. "instahttps://..."), not a real hostname
    if SOCIAL.search(host):
        return None, "social profile"
    if MARKETPLACE.search(host):
        return None, "marketplace"
    if BIGBRAND.search(host):
        return None, "big brand or chain"
    if EXPAND_SKIP.search(host):
        return None, "big platform or tool"
    if host_matches(host, ["bsky.social"]):
        return None, "bluesky profile"
    if re.match(r"^(?:stores?|locations?|store-?locator|find-?a-?store)\.", host):
        return None, "store locator"
    if is_platform_apex(host) and not (is_linkhub(host) and (p.path or "/") != "/"):
        return None, "platform page"
    if exclude_netloc and p.netloc.lower() == exclude_netloc.lower():
        return None, ""
    if re.match(r"^/(?:@|users/|web/)", p.path or ""):
        return None, ""  # fediverse profile links, not websites
    return to_site_url(href), ""


def clean_discovered(href, exclude_netloc=None):
    """Turn a link found during discovery into a candidate creator-site URL, or None."""
    return discovery_check(href, exclude_netloc)[0]


def note_skip(skipped, href, reason, via):
    """Record a discovered link that was set aside, so nothing is silently lost (written to <out>_skipped.csv)."""
    if skipped is None or not reason:
        return
    p = urlparse(href.strip())
    key = (p.hostname or "").lower() if reason == "social profile" else href.strip()
    if reason == "social profile":
        return  # handles are kept in the handles file; the profile link itself is not a site
    skipped.setdefault(key, {"url": href.strip(), "reason": reason, "via": via})


def social_handles(hrefs):
    """Instagram and TikTok account handles linked from a page: (instagram_list, tiktok_list)."""
    ig, tt = [], []
    for href in hrefs:
        p = urlparse(href.strip())
        host = (p.hostname or "").lower()
        parts = [x for x in (p.path or "").split("/") if x]
        if not parts:
            continue
        if host_matches(host, ["instagram.com"]):
            h = parts[0]
            if h.lower() not in IG_RESERVED and re.fullmatch(r"[A-Za-z0-9._]{1,30}", h):
                ig.append(h.lower())
        elif host_matches(host, ["tiktok.com"]) and parts[0].startswith("@"):
            h = parts[0][1:]
            if re.fullmatch(r"[A-Za-z0-9._]{1,24}", h):
                tt.append(h.lower())
    return list(dict.fromkeys(ig)), list(dict.fromkeys(tt))


def roundup_handles(html, base_url):
    """Every Instagram/TikTok account linked from an article: (platform, handle, link_text).
    Nothing is fetched from those platforms; this only reads the links in the article."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        ig, tt = social_handles([urljoin(base_url, a["href"].strip())])
        text = " ".join(a.get_text(" ", strip=True).split())
        out += [("instagram", h, text) for h in ig] + [("tiktok", h, text) for h in tt]
    return out


_GENERIC_LINK_TEXT = {
    "instagram",
    "ig",
    "insta",
    "follow",
    "here",
    "link",
    "source",
    "photo",
    "image",
    "website",
    "visit",
    "view",
    "see",
    "read more",
    "more",
}


def clean_name_hint(text, handle):
    """The link text if it looks like a person's/studio's name; '' for 'Instagram', '@handle', 'View profile'..."""
    t = " ".join((text or "").split()).strip(" -–—:|")
    if not (2 <= len(t) <= 40) or len(t.split()) > 5 or not (t[0].isupper() or t[0].isdigit()):
        return ""  # names are short and capitalised; "varying levels of quality" is a phrase, not a name
    low = t.lower()
    if low in _GENERIC_LINK_TEXT or low.startswith(("view ", "see ", "follow ", "visit ", "@")) or low == handle:
        return ""
    return t


HANDLE_COLS = [
    "platform",
    "handle",
    "profile_url",
    "name_hint",
    "account_kind",
    "fields",
    "mentions",
    "roundups",
    "website",
    "found_via",
    "also",
]

# Accounts that website builders, marketplaces and tools put in footers; never creators themselves.
NOT_CREATOR_HANDLES = {
    "squarespace",
    "wix",
    "shopify",
    "wordpress",
    "weebly",
    "godaddy",
    "redbubble",
    "etsy",
    "eventbrite",
    "fiverr",
    "wpzoom",
    "canva",
    "bigcartel",
    "bandcamp",
    "linktree",
    "mailchimp",
    "ticketmaster",
    "folksyhq",
    "spitfireaudio",
}


def _norm_handle(h):
    return re.sub(r"[._]+", "", h.lower())


def _host_label(url):
    parts = (urlparse(url).hostname or "").lower().split(".")
    parts = [p for p in parts if p not in ("www", "com", "co", "org", "net", "uk", "au", "ca", "us", "de")]
    return _norm_handle(parts[-1]) if parts else ""


def build_handle_table(handle_log, rows, sort="mentions"):
    """One row per Instagram/TikTok handle seen in roundup articles (handle_log) or linked from a kept
    creator site (rows). `mentions` = how many different roundup articles list it; `website` = a crawled
    creator site that links the same handle. sort: 'mentions' (most-listed first, matched-to-a-website
    next) or 'field' (grouped by the handle's strongest field)."""
    table = {}

    def get(plat, h):
        return table.setdefault((plat, h), {"names": Counter(), "fields": Counter(), "roundups": [], "websites": []})

    for e in handle_log:
        t = get(e["platform"], e["handle"])
        if e["roundup"] not in t["roundups"]:
            t["roundups"].append(e["roundup"])
        hint = clean_name_hint(e["text"], e["handle"])
        if hint:
            t["names"][hint] += 1
        for f in e["fields"]:
            t["fields"][f] += 1
    for r in rows:
        if r["kind"] != "seed-site" or r["label"] in NOT_ON_TOPIC:
            continue
        for plat in ("instagram", "tiktok"):
            for h in filter(None, str(r[plat]).split("|")):
                t = get(plat, h)
                if r["url"] not in t["websites"]:
                    t["websites"].append(r["url"])
                for f in filter(None, str(r["fields"]).split(",")):
                    t["fields"][f] += 1
    sites_per_handle = {
        k: {registrable_domain(urlparse(u).hostname or "") for u in t["websites"]} for k, t in table.items()
    }
    out = []
    for (plat, h), t in table.items():
        via = "+".join(x for x, present in (("roundup", t["roundups"]), ("creator-site", t["websites"])) if present)
        base = "https://www.instagram.com/" if plat == "instagram" else "https://www.tiktok.com/@"
        n = _norm_handle(h)
        kind = "person-or-studio"
        if n in NOT_CREATOR_HANDLES or len(sites_per_handle[(plat, h)]) >= 3:
            kind = "platform-or-tool"  # listed in footers of many unrelated sites
        elif len(n) >= 3 and any(
            n and (n in lab or lab in n) and len(lab) >= 3 for lab in {_host_label(u) for u in t["roundups"]}
        ):
            kind = "publisher"  # the article's own account
        out.append(
            {
                "platform": plat,
                "handle": h,
                "profile_url": base + h,
                "name_hint": t["names"].most_common(1)[0][0] if t["names"] else "",
                "account_kind": kind,
                "fields": ",".join(f for f, _ in t["fields"].most_common(3)),
                "mentions": len(t["roundups"]),
                "roundups": "|".join(t["roundups"]),
                "website": t["websites"][0] if t["websites"] else "",
                "found_via": via,
                "also": "",
            }
        )
    # one row per account: 'thundercattattoo.studio' and 'thundercattattoostudio' are the same account
    merged = {}
    for r in out:
        k = (r["platform"], _norm_handle(r["handle"]))
        if k not in merged:
            merged[k] = r
            continue
        keep = merged[k]
        extra = r["handle"]
        if (r["mentions"], bool(r["website"])) > (keep["mentions"], bool(keep["website"])):
            r["also"] = "|".join(x for x in (keep["handle"], keep["also"]) if x)
            merged[k] = keep = r
        else:
            keep["also"] = "|".join(x for x in (keep["also"], extra) if x)
    out = list(merged.values())
    flagged = lambda r: 0 if r["account_kind"] == "person-or-studio" else 1  # noqa: E731
    if sort == "field":
        out.sort(key=lambda r: (flagged(r), r["fields"].split(",")[0] or "~", -r["mentions"], r["handle"]))
    else:
        out.sort(key=lambda r: (flagged(r), -r["mentions"], 0 if r["website"] else 1, r["handle"]))
    return out


# ------------------------------------------------------------------- fetching
class Fetcher:
    """Polite fetcher: honours robots.txt for web pages, waits between requests to the same host.

    Safe to use from several threads: each host's next request time is reserved under a lock, so two threads
    asking for the same host are spaced by the delay, while different hosts proceed in parallel."""

    def __init__(self, delay, ua=None):
        self.delay = delay
        self.ua = ua or UA
        self.last = {}
        self.robots = {}
        self.robots_unreachable = set()  # hosts whose robots.txt could not be fetched at all (connection failed)
        self._lock = threading.Lock()
        self._robots_locks = defaultdict(threading.Lock)
        self._local = threading.local()

    @property
    def session(self):  # one requests.Session per thread (a Session is not guaranteed thread-safe)
        s = getattr(self._local, "session", None)
        if s is None:
            s = self._local.session = requests.Session()
            s.headers["User-Agent"] = self.ua
        return s

    def wait(self, netloc):
        with self._lock:
            now = time.time()
            t = self.last.get(netloc)
            slot = now if t is None else max(now, t + self.delay)
            self.last[netloc] = slot
        remaining = slot - time.time()
        if remaining > 0:
            time.sleep(remaining)

    def allowed(self, url):
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        with self._lock:
            host_lock = self._robots_locks[base]
        with host_lock:  # one thread reads a host's robots.txt; the others reuse it
            if base not in self.robots:
                self.robots[base] = self._read_robots(base, p.netloc)
        return self.robots[base].can_fetch(self.ua, url)

    def _read_robots(self, base, netloc):
        rp = robotparser.RobotFileParser()
        try:
            self.wait(netloc)
            r = self.session.get(base + "/robots.txt", timeout=TIMEOUT)
            if r.status_code == 200:
                rp.parse(r.text.splitlines())
            elif r.status_code in (401, 403):
                rp.disallow_all = True
            elif 400 <= r.status_code < 500:
                rp.allow_all = True
            else:
                rp.disallow_all = True
        except requests.RequestException:
            self.robots_unreachable.add(base)
            rp.disallow_all = True  # can't confirm it's allowed, so don't
        return rp

    def get(self, url, accept_any=False, api=False, timeout=None):
        """Returns (status, text, error). Exactly one of text/error is set.

        accept_any: accept non-HTML content types (JSON, OPML, plain text).
        api:        documented public API call; robots.txt is not consulted (the API's own
                    terms and rate limits apply), but the per-host delay still is.
        timeout:    seconds; defaults to TIMEOUT (some APIs, like Overpass, need longer).
        """
        if not api and not self.allowed(url):
            return None, None, "blocked by robots.txt (or robots.txt unreachable)"
        self.wait(urlparse(url).netloc)
        try:
            r = self.session.get(url, timeout=timeout or TIMEOUT, stream=True)
        except requests.RequestException as e:
            return None, None, f"request failed: {type(e).__name__}"
        try:
            if r.status_code >= 400:
                return r.status_code, None, f"HTTP {r.status_code}"
            ctype = r.headers.get("Content-Type", "")
            if not accept_any and "html" not in ctype.lower():
                return r.status_code, None, f"not html ({ctype.lower() or 'unknown'})"
            try:
                body = r.raw.read(MAX_BYTES, decode_content=True)
            except Exception as e:  # noqa: BLE001  (a download cut off midway is a failed visit, never a crashed run)
                return r.status_code, None, f"read failed: {type(e).__name__}"
            return r.status_code, decode_body(body, ctype), None
        finally:
            r.close()


# ---------------------------------------------------------- link extraction
def candidate_links(html, base_url, max_n, skip_same_site=False):
    """Links on a page that look like they lead to a shop."""
    soup = BeautifulSoup(html, "html.parser")
    base_netloc = urlparse(base_url).netloc.lower()
    linkhub = is_linkhub(urlparse(base_url).hostname)
    seen, out = set(), []
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")):
            continue
        url = urldefrag(urljoin(base_url, href))[0]
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.netloc:
            continue
        if SOCIAL.search(p.hostname or ""):
            continue
        text = " ".join(a.get_text(" ", strip=True).split())
        text_hit = len(text) <= 30 and bool(SHOP_TEXT.search(text))
        path_hit = bool(SHOP_PATH.match(p.path or "/"))
        platform_hit = host_matches(p.hostname, PLATFORM_HOSTS)
        if (p.hostname or "").endswith("bandcamp.com") and "/merch" not in (p.path or ""):
            platform_hit = False  # a Bandcamp link is usually music, not merch
        same_site = p.netloc.lower() == base_netloc
        if same_site:
            if skip_same_site or not (text_hit or path_hit):
                continue
        elif not (text_hit or platform_hit or linkhub):
            continue  # on a link-in-bio page every outbound link is a candidate
        if url in seen or url == base_url:
            continue
        seen.add(url)
        out.append((url, text or "(no text)"))
        if len(out) >= max_n:
            break
    return out


def limit_per_host(links, n=2):
    """Keep at most n links per host, so one catalog's twenty product links don't crowd out other shops."""
    counts, out = defaultdict(int), []
    for url, text in links:
        host = urlparse(url).netloc.lower()
        if counts[host] >= n:
            continue
        counts[host] += 1
        out.append((url, text))
    return out


def is_shop_link(url, text):
    """A link the creator themselves labels as their shop (as opposed to e.g. 'Books' or 'Prints')."""
    p = urlparse(url)
    return bool(
        STRONG_SHOP_TEXT.match(text or "")
        or SHOP_PATH.match(p.path or "/")
        or host_matches(p.hostname, ("myshopify.com", "bigcartel.com", "storenvy.com"))
    )


def team_links(html, base_url, max_n=2):
    """Same-site links to a studio's 'artists / team' page."""
    soup = BeautifulSoup(html, "html.parser")
    netloc = urlparse(base_url).netloc.lower()
    out = []
    for a in soup.find_all("a", href=True):
        text = " ".join(a.get_text(" ", strip=True).split())
        if not TEAM_TEXT.match(text):
            continue
        url = urldefrag(urljoin(base_url, a["href"].strip()))[0]
        p = urlparse(url)
        if p.scheme in ("http", "https") and p.netloc.lower() == netloc and url != base_url and url not in out:
            out.append(url)
        if len(out) >= max_n:
            break
    return out


def _context_score(a):
    """Does this link sit in a section that usually lists other creators (blogroll, friends...)?"""
    score = 0
    for anc in list(a.parents)[:6]:
        attrs = " ".join([str(anc.get("id") or ""), " ".join(anc.get("class") or [])])
        if CONTEXT.search(attrs):
            score += 2
            break
    h = a.find_previous(re.compile(r"^h[1-6]$"))
    if h is not None and CONTEXT.search(h.get_text(" ", strip=True)):
        sib = h.find_next_sibling()  # only the block right after the heading counts
        if sib is not None and (sib is a or any(p is sib for p in a.parents)):
            score += 2
    return score


def expansion_links(html, base_url, max_n, mode="context"):
    """Outbound links to other creator sites: (site_url, link_text, context_score).
    Skips the same organization's other hosts and affiliate redirects."""
    soup = BeautifulSoup(html, "html.parser")
    base_netloc = urlparse(base_url).netloc
    hub = is_linkhub(urlparse(base_url).hostname)
    scored = {}
    for a in soup.find_all("a", href=True):
        href = a["href"].strip()
        if href.startswith(("mailto:", "tel:", "javascript:", "#")) or AFFILIATE.search(href):
            continue
        url = urldefrag(urljoin(base_url, href))[0]
        site = clean_discovered(url)
        if not site or same_org(urlparse(site).netloc, base_netloc):
            continue
        if hub and is_linkhub(urlparse(site).hostname):
            continue  # the hub's own navigation, not another creator
        score = 3 if hub else _context_score(a)
        if mode == "context" and score <= 0:
            continue
        text = " ".join(a.get_text(" ", strip=True).split()) or "(no text)"
        if site not in scored or score > scored[site][1]:
            scored[site] = (text, score)
    ranked = sorted(scored.items(), key=lambda kv: -kv[1][1])[:max_n]
    return [(u, t, s) for u, (t, s) in ranked]


# ------------------------------------------------------------------ analysis
def _summarize_product(node):
    offers = node.get("offers")
    if isinstance(offers, list):
        offers = offers[0] if offers else {}
    if not isinstance(offers, dict):
        offers = {}
    img = node.get("image")
    if isinstance(img, list):
        img = img[0] if img else None
    if isinstance(img, dict):
        img = img.get("url")
    return {
        "name": str(node.get("name") or "")[:120],
        "price": offers.get("price") or offers.get("lowPrice"),
        "currency": offers.get("priceCurrency"),
        "image": img,
    }


def jsonld_products(soup):
    products = []
    for tag in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(tag.string or tag.get_text() or "")
        except ValueError:
            continue
        stack = [data]
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack.extend(reversed(node))  # reversed so products come out in page order
            elif isinstance(node, dict):
                t = node.get("@type")
                if "Product" in (t if isinstance(t, list) else [t]):
                    products.append(_summarize_product(node))
                stack.extend(reversed([v for v in node.values() if isinstance(v, (list, dict))]))
    return products


def _meta(soup, *names):
    for n in names:
        tag = soup.find("meta", attrs={"name": n}) or soup.find("meta", attrs={"property": n})
        if tag and tag.get("content"):
            return " ".join(tag["content"].split())
    return ""


def first_person_rate(text):
    """First-person words per 1000 words, and the word count. Rate is None for very short pages."""
    words = re.findall(r"[a-z']+", text.lower())
    if len(words) < 50:
        return None, len(words)
    return 1000.0 * sum(1 for w in words if w in FIRST_PERSON) / len(words), len(words)


def detect_fields(head, body):
    """Creative fields a page is about. head = title + description (weight 3), body = page text (weight 1)."""
    out = []
    for name, rx in FIELD_RX.items():
        weight = 3 * len(rx.findall(head)) + len(rx.findall(body))
        if weight >= 3:
            out.append((name, weight))
    out.sort(key=lambda x: -x[1])
    return [n for n, _ in out]


def classify_site(url, sig):
    """Rough guess at what kind of site this is: creator, platform, institution, linkhub, service or publication."""
    p = urlparse(url)
    host, path = (p.hostname or "").lower(), p.path or "/"
    if is_linkhub(host) and path != "/":
        return "linkhub", []
    if is_platform_apex(host):
        return "platform", ["platform homepage"]
    if INSTITUTION.search(host):
        return "institution", ["institution domain"]
    if sig["app_phrases"] >= 3:
        return "service", [f"app/service wording x{sig['app_phrases']}"]
    why = []
    if sig["ad_scripts"]:
        why.append("ad scripts")
    if sig["affiliate"] >= 3:
        why.append(f"affiliate links x{sig['affiliate']}")
    if sig["listicle"]:
        why.append("listicle title")
    if why:
        return "publication", why
    return "creator", []


def independence_score(sig, site_type, has_about):
    """Hand-set, unvalidated weights. Higher = more like a small independent site."""
    score, ev = 0, []
    if has_about:
        score += 2
        ev.append("about page")
    fp = sig["first_person"]
    if fp is not None and fp >= 10:
        score += 1
        ev.append("first-person voice")
    if sig["trackers"] == 0:
        score += 1
        ev.append("no trackers")
    elif sig["trackers"] >= 3:
        score -= 1
        ev.append(f"trackers x{sig['trackers']}")
    if sig["ad_scripts"]:
        score -= 2
        ev.append("ads")
    if sig["affiliate"] >= 3:
        score -= 2
        ev.append(f"affiliate links x{sig['affiliate']}")
    if sig["app_phrases"] >= 3:
        score -= 2
        ev.append("app/service wording")
    if sig["listicle"]:
        score -= 1
        ev.append("listicle title")
    if site_type == "platform":
        score -= 3
        ev.append("platform homepage")
    if site_type == "institution":
        score -= 2
    return score, ev


_MATCHER = None


def get_matcher():
    """The style matcher, built once from data/styles.csv."""
    global _MATCHER
    if _MATCHER is None:
        _MATCHER = StyleMatcher(load_styles())
    return _MATCHER


def analyze(html, url, today=None):
    """Decide whether a page is a storefront, and profile it (content, fields, signals, site type)."""
    soup = BeautifulSoup(html, "html.parser")
    low = html.lower()
    parsed = urlparse(url)
    host = parsed.hostname or ""
    platform = next((name for name, marks in PLATFORMS if any(m in low for m in marks)), None)
    on_bandcamp = host_matches(host, ["bandcamp.com"])
    if on_bandcamp:
        platform = platform or "bandcamp"

    # --- commerce
    products = jsonld_products(soup)
    product_links = {a["href"].split("?")[0] for a in soup.select('a[href*="/products/"]')}
    has_cart = bool(CART.search(html))
    n_prices = len(PRICE.findall(html))
    evidence = []
    if products:
        evidence.append(f"json-ld Product x{len(products)}")
    if len(product_links) >= 3:
        evidence.append(f"/products/ links x{len(product_links)}")
    if has_cart:
        evidence.append("cart marker")
    if n_prices:
        evidence.append(f"price strings x{n_prices}")
    if platform:
        evidence.append(f"platform:{platform}")
    is_shop = bool(products) or len(product_links) >= 3 or (has_cart and n_prices >= 2)
    if on_bandcamp and "/merch" in (parsed.path or "") and n_prices >= 1:
        is_shop = True  # a Bandcamp merch page is a working shop even without a cart marker
        evidence.append("bandcamp merch page")
    count = len(products) or len(product_links) or None
    anchors = soup.find_all("a", href=True)
    hrefs = [a["href"] for a in anchors]
    has_about = any(
        ABOUT_TEXT.match(a.get_text(" ", strip=True)) or a["href"].rstrip("/").lower().endswith("/about")
        for a in anchors
    )
    flags = [name for name, rx in DROPSHIP.items() if rx.search(html)]
    affiliate = sum(1 for h in hrefs if AFFILIATE.search(h))
    ig, tt = social_handles([urljoin(url, h) for h in hrefs])

    # --- profile (done last: it strips scripts/styles from the soup)
    title = " ".join(soup.title.get_text(" ", strip=True).split()) if soup.title else ""
    title = title or _meta(soup, "og:title")
    description = _meta(soup, "description", "og:description")
    image = _meta(soup, "og:image", "twitter:image")
    if image:
        image = urljoin(url, image)
    headings = tuple(" ".join(h.get_text(" ", strip=True).split()) for h in soup.find_all(["h1", "h2", "h3"])[:12])
    images = candidate_images(soup, url)
    for t in soup(["script", "style", "noscript", "svg"]):
        t.decompose()
    paras = [" ".join(p.get_text(" ", strip=True).split()) for p in soup.find_all("p")]
    paras = [p for p in paras if len(p) >= 30]
    text = " ".join(soup.get_text(" ", strip=True).split())[:20000]
    sample = (" ".join(paras) if paras else text)[:400]
    empty_phrase = bool(EMPTY_SHOP.search(text))

    rate, nwords = first_person_rate(text)
    hits = get_matcher().match(PageText(title, description, headings, text))
    active, _ = newest_signal(html, None, today or date.today())
    hosting = hosting_of(host)
    sig = {
        "affiliate": affiliate,
        "ad_scripts": bool(AD_SCRIPTS.search(html)) and hosting not in AD_INJECTING_HOSTS,
        "trackers": sum(1 for rx in TRACKERS.values() if rx.search(html)),
        "app_phrases": sum(1 for rx in APP_RX if rx.search(text.lower())),
        "listicle": bool(LISTICLE.search(title)),
        "first_person": rate,
    }
    site_type, type_why = classify_site(url, sig)
    score, score_ev = independence_score(sig, site_type, has_about)
    if nwords < 30:
        score_ev.append("thin text (JS-rendered?)")

    return {
        "is_shop": is_shop,
        "shop_setup": (not is_shop) and (platform in STRICT_COMMERCE or has_cart or empty_phrase),
        "platform": platform or "",
        "products": products,
        "product_count": count,
        "capped": False,
        "n_prices": n_prices,
        "has_about": has_about,
        "dropship_flags": flags,
        "evidence": evidence,
        "images": images,
        "title": title,
        "description": description,
        "og_image": image,
        "text": text,
        "text_sample": sample,
        "words": nwords,
        "thin": nwords < 30,
        "styles": [h.name for h in hits if not h.mood],
        "moods": [h.name for h in hits if h.mood],
        "style_evidence": [f"{h.name}: {', '.join(h.matched)}" for h in hits],
        "lang": page_language(html),
        "last_active": active.isoformat() if active else "",
        "fields": detect_fields(title + " " + description, text),
        "hosting": hosting,
        "site_type": site_type,
        "indie_score": score,
        "indie_evidence": type_why + score_ev,
        "trackers": sig["trackers"],
        "ad_scripts": sig["ad_scripts"],
        "affiliate": affiliate,
        "instagram": ig[:3],
        "tiktok": tt[:3],
    }


def probe_shopify_products(fetcher, url):
    """Many Shopify stores publish a product feed; stores can disable it."""
    p = urlparse(url)
    status, body, err = fetcher.get(
        f"{p.scheme}://{p.netloc}/products.json?limit={SHOPIFY_PROBE_LIMIT}", accept_any=True
    )
    if err or not body:
        return None
    try:
        items = json.loads(body).get("products")
    except (ValueError, AttributeError):
        return None
    if not isinstance(items, list):
        return None
    out = []
    for x in items:
        variants = x.get("variants") or [{}]
        images = x.get("images") or [{}]
        out.append(
            {
                "name": str(x.get("title", ""))[:120],
                "price": variants[0].get("price"),
                "image": images[0].get("src") if images else None,
                "type": x.get("product_type"),
            }
        )
    return out


def label_for(res):
    if not res["is_shop"]:
        return "not-a-shop"
    if len(res["dropship_flags"]) >= 2:
        return "likely-dropship"
    n = res["product_count"]
    small = n is None or (not res["capped"] and n <= 200)
    if small and res["has_about"]:
        return "likely-indie"
    return "unclear"


# ----------------------------------------------------------------- discovery
def hrefs_in_html(fragment):
    """Links in an HTML fragment, minus hashtag and @mention links."""
    soup = BeautifulSoup(fragment or "", "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        cls = " ".join(a.get("class") or [])
        if "hashtag" in cls or "mention" in cls:
            continue
        out.append(a["href"])
    return out


def discover_mastodon(fetcher, instances, tags, limit=40, pages=1, log=lambda m: None, skipped=None):
    """Creators who post under a hashtag, via the sites linked in their profile fields, bio and posts.

    Uses the public hashtag timeline API (GET /api/v1/timelines/tag/:tag), `pages` pages of `limit`
    posts per tag. Some instances require login for it; those are reported and skipped.
    """
    found = {}
    for inst in instances:
        base = inst if "://" in inst else "https://" + inst
        netloc = urlparse(base).netloc
        for tag in tags:
            tag = tag.lstrip("#")
            n_before, n_posts, max_id = len(found), 0, None
            for _ in range(max(1, pages)):
                url = f"{base.rstrip('/')}/api/v1/timelines/tag/{quote(tag)}?limit={limit}"
                if max_id:
                    url += f"&max_id={quote(str(max_id))}"
                _, body, err = fetcher.get(url, accept_any=True, api=True)
                if err:
                    log(f"  mastodon {netloc} #{tag}: {err}")
                    break
                try:
                    statuses = json.loads(body)
                except ValueError:
                    log(f"  mastodon {netloc} #{tag}: response was not JSON")
                    break
                if not isinstance(statuses, list):
                    log(f"  mastodon {netloc} #{tag}: unexpected response shape")
                    break
                if not statuses:
                    break
                n_posts += len(statuses)
                for s in statuses:
                    if not isinstance(s, dict):
                        continue
                    acct = s.get("account") or {}
                    links = []
                    for fld in acct.get("fields") or []:
                        links += hrefs_in_html(fld.get("value"))
                    links += hrefs_in_html(acct.get("note"))
                    links += hrefs_in_html(s.get("content"))
                    card = s.get("card")
                    if isinstance(card, dict) and card.get("url"):
                        links.append(card["url"])
                    for href in links:
                        site, why = discovery_check(href, exclude_netloc=netloc)
                        if site:
                            found.setdefault(site, f"mastodon:{netloc}#{tag}")
                        else:
                            note_skip(skipped, href, why, f"mastodon:{netloc}#{tag}")
                last = statuses[-1]
                new_max = last.get("id") if isinstance(last, dict) else None
                if not new_max or new_max == max_id:
                    break
                max_id = new_max
            if n_posts:
                log(f"  mastodon {netloc} #{tag}: {n_posts} posts, {len(found) - n_before} new sites")
    return list(found.items())


OSM_TAG = re.compile(r"^[a-z_:]+=[a-z_]+$")
COUNTRY = re.compile(r"^[A-Za-z]{2}$")


def overpass_query(tag, country, limit):
    """Overpass QL: every node/way/relation with this tag and a website, in one country.
    Shops carrying a `brand` tag (chains) are left out at the source."""
    key, value = tag.split("=")
    sel = f'["{key}"="{value}"][!"brand"][!"brand:wikidata"]'
    return (
        f'[out:json][timeout:60];area["ISO3166-1"="{country.upper()}"][admin_level=2]->.a;'
        f'(nwr{sel}["website"](area.a);nwr{sel}["contact:website"](area.a););'
        f"out tags {int(limit)};"
    )


def _retryable(err):
    return bool(re.search(r"HTTP (?:429|5\d\d)|Timeout|timed out|Connection|not JSON", err or ""))


def discover_osm(
    fetcher,
    tags,
    countries,
    limit=100,
    base=OVERPASS_BASE,
    log=lambda m: None,
    retries=2,
    backoff=8,
    mirrors=None,
    sleep=time.sleep,
    skipped=None,
    budget=None,
    clock=time.monotonic,
):
    """Shops listed on OpenStreetMap (e.g. shop=tattoo, shop=clothes) that have a website, per country.

    Uses the public Overpass API. It is often busy (HTTP 502, timeouts), so a failed request is retried
    `retries` times after a pause, then on other public servers (only when the default server is used).
    Chains (shops with a brand tag) are skipped. Coverage is uneven and favors physical shops.
    A request that times out is too heavy for the service (a big country, a common tag): it is not retried, since
    retrying and trying mirrors only burns minutes. `budget` (seconds) stops the whole lookup once spent.
    OpenStreetMap data is under the ODbL licence: keep the attribution if you publish a derived list.
    """
    started = clock()
    if mirrors is None:
        mirrors = OVERPASS_MIRRORS if base == OVERPASS_BASE else []
    bases = [base] + list(mirrors)
    found = {}
    for tag in tags:
        for cc in countries:
            if budget is not None and clock() - started > budget:
                log(f"  osm {tag} {cc.upper()}: skipped, the {budget}s time budget is spent")
                continue
            data, last_err, too_heavy = None, "", False
            for bi, b in enumerate(bases):
                if too_heavy:
                    break
                for attempt in range(retries + 1):
                    if attempt or bi:
                        sleep(backoff * (attempt + 1))
                    _, body, err = fetcher.get(
                        f"{b}?data={quote(overpass_query(tag, cc, limit))}", accept_any=True, api=True, timeout=90
                    )
                    if not err:
                        try:
                            data = json.loads(body)
                            break
                        except ValueError:
                            err = "response was not JSON (the service may be busy)"
                    last_err = err
                    if "Timeout" in err:
                        too_heavy = True
                        break
                    if not _retryable(err):
                        break
                if data is not None:
                    if bi:
                        log(f"  osm {tag} {cc.upper()}: answered by {urlparse(b).netloc}")
                    break
            if data is None:
                log(f"  osm {tag} {cc.upper()}: {last_err} (gave up after retries; try fewer countries or --osm-base)")
                continue
            n_before, n_chain = len(found), 0
            for el in (data.get("elements") if isinstance(data, dict) else None) or []:
                tags_ = el.get("tags") if isinstance(el, dict) else None
                if not isinstance(tags_, dict):
                    continue
                is_chain = bool(tags_.get("brand") or tags_.get("brand:wikidata"))
                if is_chain:
                    n_chain += 1
                for key in ("website", "contact:website", "url"):
                    val = str(tags_.get(key) or "").strip()
                    if not val:
                        continue
                    if "://" not in val:
                        val = "http://" + val
                    site, why = discovery_check(val)
                    if is_chain:  # set aside, but remembered
                        note_skip(skipped, site or val, "big brand or chain", f"osm:{tag}:{cc.upper()}")
                        break
                    if site:
                        found.setdefault(site, f"osm:{tag}:{cc.upper()}")
                        break
                    note_skip(skipped, val, why, f"osm:{tag}:{cc.upper()}")
            log(
                f"  osm {tag} {cc.upper()}: {len(found) - n_before} new sites"
                + (f" ({n_chain} chains skipped)" if n_chain else "")
            )
    return list(found.items())


def discover_marginalia(fetcher, queries, base=MARGINALIA_BASE, count=20, log=lambda m: None, skipped=None):
    """Topic search on Marginalia. The endpoint and response shape are from memory; adjust with
    --marginalia-base if the API has moved. Parsing is tolerant: it just looks for results[].url."""
    found = {}
    for q in queries:
        url = f"{base.rstrip('/')}/{quote(q)}?count={count}"
        _, body, err = fetcher.get(url, accept_any=True, api=True)
        if err:
            log(f"  marginalia '{q}': {err}")
            continue
        try:
            data = json.loads(body)
        except ValueError:
            log(f"  marginalia '{q}': response was not JSON")
            continue
        results = data.get("results") if isinstance(data, dict) else None
        n_before = len(found)
        for r in results or []:
            url = r.get("url") if isinstance(r, dict) else None
            site, why = discovery_check(url)
            if site:
                found.setdefault(site, f"marginalia:{q}")
            else:
                note_skip(skipped, url or "", why, f"marginalia:{q}")
        log(f"  marginalia '{q}': {len(found) - n_before} new sites")
    return list(found.items())


def parse_feed_list(text):
    """URLs from an OPML file (htmlUrl preferred, else xmlUrl) or a plain list, one URL per line."""
    urls = []
    if "<opml" in text.lower():
        for m in re.finditer(r"<outline\b[^>]*>", text, re.I):
            tag = m.group(0)
            h = re.search(r'htmlUrl\s*=\s*"([^"]+)"', tag, re.I) or re.search(r'xmlUrl\s*=\s*"([^"]+)"', tag, re.I)
            if h:
                urls.append(unescape(h.group(1)))
    else:
        urls = [ln.strip() for ln in text.splitlines() if ln.strip().startswith("http")]
    return urls


def discover_feeds(fetcher, source, sample=0, rng_seed=1, log=lambda m: None, skipped=None):
    """Sites from a small-web list: a local file or a URL to an OPML / plain-text list."""
    if os.path.isfile(source):
        with open(source, encoding="utf-8", errors="replace") as f:
            text = f.read()
    else:
        _, text, err = fetcher.get(source, accept_any=True)
        if err:
            log(f"  feeds {source}: {err}")
            return []
    sites = []
    for u in parse_feed_list(text):
        s, why = discovery_check(u)
        if s and s not in sites:
            sites.append(s)
        elif not s:
            note_skip(skipped, u, why, "feeds")
    if sample and len(sites) > sample:
        sites = random.Random(rng_seed).sample(sites, sample)
    log(f"  feeds: {len(sites)} sites")
    return [(s, "feeds") for s in sites]


# --------------------------------------------------------------------- crawl
SHOP_RANK = {"none": 0, "empty": 1, "marketplace": 2, "active": 3}
NOT_ON_TOPIC = {
    "off-topic",
    "seed-error",
    "platform",
    "service",
    "publication",
    "institution",
    "thin-page",
    "roundup-source",
}


def blank_row(seed, url, text):
    return {
        "kind": "",
        "label": "",
        "url": url,
        "title": "",
        "fields": "",
        "site_type": "",
        "shop_status": "",
        "indie_score": "",
        "indie_evidence": "",
        "hosting": "",
        "instagram": "",
        "tiktok": "",
        "how": "",
        "description": "",
        "text_sample": "",
        "og_image": "",
        "styles": "",
        "moods": "",
        "style_evidence": "",
        "lang": "",
        "last_active": "",
        "profiled_on": "",
        "images": "",
        "images_on": "",
        "seed": seed,
        "link_text": text,
        "host": urlparse(url).netloc,
        "depth": 0,
        "via": "",
        "inbound_in_sample": "",
        "trackers": "",
        "ad_scripts": "",
        "affiliate_links": "",
        "words": "",
        "fetched": False,
        "is_shop": "",
        "platform": "",
        "product_count": "",
        "sample_products": "",
        "has_about": "",
        "dropship_flags": "",
        "evidence": "",
        "error": "",
        "products": [],
        "text": "",
    }


def fill_row(row, res, content=False):
    row["fetched"] = True
    row["is_shop"] = res["is_shop"]
    row["platform"] = res["platform"]
    n = res["product_count"]
    row["product_count"] = "" if n is None else (f"{n}+" if res["capped"] else n)
    row["sample_products"] = redact_emails("; ".join(p["name"] for p in res["products"][:3] if p.get("name")))
    row["has_about"] = res["has_about"]
    row["dropship_flags"] = "|".join(res["dropship_flags"])
    row["label"] = label_for(res)
    row["evidence"] = redact_emails(" | ".join(res["evidence"]))
    row["products"] = res["products"]
    if content:
        row.update(
            title=redact_emails(res["title"]),
            description=redact_emails(res["description"][:300]),
            og_image=res["og_image"],
            text_sample=redact_emails(res["text_sample"]),
            text=redact_emails(res["text"][:2000]),
            hosting=res["hosting"],
            site_type=res["site_type"],
            fields=",".join(res["fields"]),
            styles="|".join(res["styles"]),
            moods="|".join(res["moods"]),
            style_evidence=redact_emails(" | ".join(res["style_evidence"])),
            lang=res["lang"],
            last_active=res["last_active"],
            profiled_on=date.today().isoformat(),
            images="|".join(res["images"]),
            images_on=date.today().isoformat(),
            indie_score=res["indie_score"],
            indie_evidence=redact_emails(" | ".join(res["indie_evidence"])),
            trackers=res["trackers"],
            ad_scripts=int(res["ad_scripts"]),
            affiliate_links=res["affiliate"],
            words=res["words"],
            instagram="|".join(res["instagram"]),
            tiktok="|".join(res["tiktok"]),
        )


def _check_shop(fetcher, url, cache, probe_shopify):
    """Fetch and analyze a candidate shop page once; returns (analysis, error)."""
    if url not in cache:
        _, page, err = fetcher.get(url)
        if err:
            cache[url] = (None, err)
        else:
            res = analyze(page, url)
            if probe_shopify and res["platform"] == "shopify":
                prods = probe_shopify_products(fetcher, url)
                if prods:
                    res["products"] = prods
                    res["product_count"] = len(prods)
                    res["capped"] = len(prods) >= SHOPIFY_PROBE_LIMIT
            cache[url] = (res, None)
    return cache[url]


def _off_topic(res, fields, keywords):
    """'off-topic' / 'thin-page' if the page doesn't match the requested fields/keywords, else None."""
    if fields is not None:
        wanted = set(res["fields"]) if "all" in fields else set(res["fields"]) & set(fields)
        if not wanted:
            return "thin-page" if res["thin"] and not res["fields"] else "off-topic"
    elif keywords:
        hay = " ".join([res["title"], res["description"], res["text"]]).lower()
        if not any(k in hay for k in keywords):
            return "off-topic"
    return None


def _verdict(res, fields, keywords):
    """Why a discovered (untrusted) site should not be followed, or None to keep it."""
    if res["site_type"] in ("platform", "service", "publication", "institution"):
        return res["site_type"]
    return _off_topic(res, fields, keywords)


def crawl(
    seeds,
    delay=2.0,
    per_seed=6,
    probe_shopify=False,
    expand_depth=0,
    expand_mode="context",
    max_expand=8,
    max_pages=100,
    keywords=None,
    fields=None,
    log=lambda m: None,
    fetcher=None,
    info=None,
    rows=None,
    roundups=False,
    max_roundup=25,
    handle_log=None,
    known=None,
    workers=1,
):
    """Breadth-first crawl. seeds: URLs, (url, via) or (url, via, how) tuples. Returns one row per site visited
    (kind 'seed-site') and one per shop-looking link followed (kind 'shop-link').

    Discovered sites (anything not given by you at depth 0) are only followed if they look like an
    independent creator and match `fields` (names from FIELD_TERMS, or ['all']) or, failing that,
    one of `keywords`. `info`, if given, receives {'queued_left': n} when max_pages cuts the run short.
    `known`, if given, is a set of site_key()s already collected in earlier runs: they are never visited again.
    When max_pages cuts the run short, `info['leftover']` lists the sites still queued as dicts with
    url / via / how, so a later run can pick up where this one stopped.
    `rows`, if given, is the list the results are appended to, so a caller still has them if the crawl
    is interrupted. With `roundups`, an on-topic "best X / artists to follow" article is not kept but its
    outbound links are queued as new sites (your own seeds that are roundups are expanded even at depth 0).
    The 'how' column records what found each site: user, start, blogroll, team-page or roundup.
    `workers` > 1 fetches that many sites at once (each host still gets its own delay between requests).
    """
    fetcher = fetcher or Fetcher(delay)
    keywords = [k.lower() for k in (keywords or []) if k]
    queue, queued, parents = deque(), set(known or ()), defaultdict(set)

    def enqueue(eurl, depth, via, parent, how):
        parents[site_key(eurl)].add(site_key(parent))
        if site_key(eurl) not in queued:
            queued.add(site_key(eurl))
            queue.append((eurl, depth, via, parent, how))

    for s in seeds:
        if isinstance(s, str):
            url, via, how = s, "user", "user"
        else:
            url, via = s[0], s[1]
            how = s[2] if len(s) > 2 else ("user" if via in ("user", "roundup-seed") else "start")
        # roundup seeds are whole articles, so two on the same site must not collide on the host
        key = "roundup:" + url if via == "roundup-seed" else site_key(url)
        if key not in queued:
            queued.add(key)
            queue.append((url, 0, via, "", how))
    if expand_depth > 0 and len(queue) >= max_pages:
        log(
            f"WARNING: {len(queue)} starting sites but --max-pages is {max_pages}: no room for expansion. "
            f"Raise --max-pages or lower --max-start."
        )

    rows = [] if rows is None else rows
    cache, visited = {}, 0

    def visit(url, depth, via, parent, how):
        """Fetch and analyse one site. Touches no shared state except the shop-page cache, so several can run at
        once; the main loop merges the results in order. Returns the site row, its shop-link rows, the links to
        queue (kind, url), the links that only count as inbound, and any Instagram/TikTok handles a roundup names."""
        out = {"row": None, "srows": [], "enq": [], "inbound": [], "handles": []}
        row = blank_row(parent, url, "(site)")
        row.update(kind="seed-site", depth=depth, via=via, how=how)
        out["row"] = row
        _, html, err = fetcher.get(url)
        if err:
            row["error"], row["label"] = err, "seed-error"
            return out
        res = analyze(html, url)
        fill_row(row, res, content=True)
        trusted = via == "user" and depth == 0  # your own seeds are trusted; everything found is not
        forced_roundup = via == "roundup-seed" and depth == 0  # you said this URL is a roundup article

        # A roundup article ("best indie brands", "artists to follow"): not a creator itself, but a list of them.
        auto_roundup = (
            roundups
            and res["site_type"] == "publication"
            and ROUNDUP_TITLE.search(res["title"])
            and _off_topic(res, fields, keywords) is None
            and (trusted or depth < expand_depth)
        )
        if forced_roundup or auto_roundup:
            row["label"] = "roundup-source"
            if handle_log is not None:  # keep the Instagram/TikTok accounts the list names
                for plat, handle, text in roundup_handles(html, url):
                    out["handles"].append(
                        {
                            "platform": plat,
                            "handle": handle,
                            "text": text,
                            "roundup": url,
                            "title": res["title"],
                            "fields": res["fields"],
                        }
                    )
            for eurl, _, _ in expansion_links(html, url, max_roundup, "all"):
                out["enq"].append(("roundup", eurl))
            return out

        verdict = None if trusted else _verdict(res, fields, keywords)
        if verdict:
            row["label"] = verdict
            return out
        if not res["is_shop"]:
            row["label"] = "creator-site"

        status = "active" if res["is_shop"] else "none"
        links = limit_per_host(candidate_links(html, url, per_seed * 3, skip_same_site=res["is_shop"]), 2)[:per_seed]
        for curl, text in links:
            srow = blank_row(url, curl, text)
            srow.update(kind="shop-link", depth=depth, via=via, how=how)
            host = urlparse(curl).hostname or ""
            if MARKETPLACE.search(host):
                srow["label"] = "marketplace"
                if SHOP_RANK["marketplace"] > SHOP_RANK[status]:
                    status = "marketplace"
            elif BIGBRAND.search(host):
                srow["label"] = "mainstream"
            else:
                sres, serr = _check_shop(fetcher, curl, cache, probe_shopify)
                if serr:
                    srow["error"], srow["label"] = serr, "fetch-error"
                else:
                    strong = is_shop_link(curl, text)
                    eff = sres
                    if not sres["is_shop"] and strong and sres["n_prices"] >= MANY_PRICES:
                        eff = dict(sres, is_shop=True, evidence=sres["evidence"] + ["many prices on a shop link"])
                    fill_row(srow, eff)
                    if eff["is_shop"]:
                        status = "active"
                    elif sres["shop_setup"] and strong:
                        srow["label"] = "shop-empty"
                        if SHOP_RANK["empty"] > SHOP_RANK[status]:
                            status = "empty"
            out["srows"].append(srow)
        row["shop_status"] = status

        # Studio "artists / team" pages often link to the artists' own sites.
        if depth < expand_depth:
            for turl in team_links(html, url):
                _, thtml, terr = fetcher.get(turl)
                if terr:
                    continue
                for eurl, _, _ in expansion_links(thtml, turl, max_expand, "all"):
                    out["enq"].append(("team-page", eurl))

        # Scan every kept page for creator links, so the inbound count is complete for the sites we
        # visited; only enqueue them when we're still inside the expansion depth.
        for eurl, _, _ in expansion_links(html, url, max_expand, expand_mode):
            if depth < expand_depth:
                out["enq"].append(("blogroll", eurl))
            else:
                out["inbound"].append(eurl)
        return out

    workers = max(1, int(workers))
    pool = ThreadPoolExecutor(max_workers=workers) if workers > 1 else None
    try:
        while queue and visited < max_pages:
            # take a wave of sites (up to `workers`), fetch them at the same time, then merge in the order taken,
            # so the output is the same as a one-at-a-time crawl would give
            wave = []
            while queue and visited < max_pages and len(wave) < workers:
                item = queue.popleft()
                visited += 1
                log(f"[{visited}] {item[0]} (depth {item[1]}, via {item[2]}, {item[4]})")
                wave.append(item)
            results = list(pool.map(lambda it: visit(it[0], it[1], it[2], it[3], it[4]), wave)) if pool else None
            for n, (url, depth, via, parent, how) in enumerate(wave):
                out = results[n] if results is not None else visit(url, depth, via, parent, how)
                rows.append(out["row"])
                rows.extend(out["srows"])
                if handle_log is not None:
                    handle_log.extend(out["handles"])
                for kind, eurl in out["enq"]:
                    enqueue(eurl, depth + 1, via, url, kind)
                for eurl in out["inbound"]:
                    parents[site_key(eurl)].add(site_key(url))
    finally:
        if pool:
            pool.shutdown(wait=False, cancel_futures=True)

    if queue:
        log(f"STOPPED at --max-pages {max_pages} with {len(queue)} sites still queued")
        if info is not None:
            info["queued_left"] = len(queue)
            info["leftover"] = [{"url": u, "via": v, "how": h} for u, _, v, _, h in queue]
    for r in rows:
        if r["kind"] == "seed-site":
            r["inbound_in_sample"] = len(parents.get(site_key(r["url"]), ()))
    return rows


def balanced_sample(items, n, rng):
    """Up to n (url, via) items, taken round-robin across discovery channels (the part of `via` before ':'),
    so a channel that found thousands of sites cannot crowd out one that found a hundred."""
    groups = defaultdict(list)
    for it in items:
        groups[(it[1] or "?").split(":")[0]].append(it)
    for g in groups.values():
        rng.shuffle(g)
    out = []
    while len(out) < n and any(groups.values()):
        for g in list(groups.values()):
            if g and len(out) < n:
                out.append(g.pop())
    return out


def channel_stats(rows):
    """Per discovery channel: how many sites it produced, how many were on-topic, how many shops."""
    stats = defaultdict(lambda: {"sites": 0, "on_topic": 0, "shops": set(), "indie": set()})
    for r in rows:
        d = stats[(r["via"] or "?").split(":")[0]]
        if r["kind"] == "seed-site":
            d["sites"] += 1
            if r["label"] not in NOT_ON_TOPIC:
                d["on_topic"] += 1
        if r["is_shop"] is True:
            d["shops"].add(r["url"])
            if r["label"] == "likely-indie":
                d["indie"].add(r["url"])
    return {
        k: {"sites": v["sites"], "on_topic": v["on_topic"], "shops": len(v["shops"]), "likely_indie": len(v["indie"])}
        for k, v in stats.items()
    }


def read_known(path):
    """site_key()s of every site already collected: the seed-site rows of an earlier results CSV."""
    if not os.path.isfile(path):
        return set()
    with open(path, encoding="utf-8", newline="") as f:
        return {site_key(r["url"]) for r in csv.DictReader(f) if r.get("kind") == "seed-site" and r.get("url")}


MAX_FRONTIER = 3000


def read_frontier(path):
    """(url, via, how) for each site left queued by an earlier run; unreadable lines are skipped."""
    out = []
    if not os.path.isfile(path):
        return out
    with open(path, encoding="utf-8") as f:
        for line in f:
            try:
                d = json.loads(line)
                out.append((d["url"], d.get("via", "frontier"), d.get("how", "start")))
            except (ValueError, KeyError, TypeError):
                continue
    return out


def write_frontier(path, leftover, known):
    """Rewrite the frontier file with the sites still waiting (not known, no duplicates, newest last, capped)."""
    seen, keep = set(known), []
    for d in leftover:
        k = site_key(d["url"])
        if k not in seen:
            seen.add(k)
            keep.append(d)
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for d in keep[-MAX_FRONTIER:]:
            f.write(json.dumps(d) + "\n")


def read_seeds(args):
    seeds = []
    for a in args:
        lines = open(a, encoding="utf-8").read().splitlines() if os.path.isfile(a) else [a]
        for line in lines:
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            seeds.append(line if "://" in line else "https://" + line)
    return seeds


def split_csv(s):
    return [x.strip().lstrip("#") for x in s.split(",") if x.strip()]


def main(argv=None):
    ap = argparse.ArgumentParser(description="Discover small independent creators across creative fields.")
    ap.add_argument("--version", action="version", version=f"shop_finder {__version__}")
    ap.add_argument("seeds", nargs="*", help="optional: a seeds file (one URL per line) and/or URLs")
    ap.add_argument("--contact", default="", help="your email or website, sent to sites in the User-Agent")
    ap.add_argument(
        "--roundup-seeds",
        default="",
        help="file of article URLs that are lists of other people's work (one per line); "
        "their outbound links become starting sites",
    )
    g = ap.add_argument_group("discovery (no seeds needed)")
    g.add_argument("--mastodon-tags", default="", help="comma list of hashtags, e.g. ceramics,pottery")
    g.add_argument("--mastodon-instances", default="mastodon.social", help="comma list of instances to read")
    g.add_argument("--mastodon-pages", type=int, default=1, help="pages of 40 posts to read per tag per instance")
    g.add_argument("--osm", default="", help="comma list of OpenStreetMap tags, e.g. shop=tattoo,shop=clothes")
    g.add_argument("--osm-country", default="", help="comma list of 2-letter country codes, e.g. US,GB,CA")
    g.add_argument(
        "--osm-budget", type=int, default=0, help="stop the OpenStreetMap lookup after this many seconds (0 = no limit)"
    )
    g.add_argument("--osm-limit", type=int, default=100, help="max shops per tag per country")
    g.add_argument("--osm-base", default=OVERPASS_BASE, help="Overpass API endpoint (use another if it is busy)")
    g.add_argument("--marginalia-query", action="append", default=[], help="topic query (repeatable)")
    g.add_argument("--marginalia-base", default=MARGINALIA_BASE)
    g.add_argument("--feeds", default="", help="OPML or URL-list file/URL of small-web sites")
    g.add_argument("--feeds-sample", type=int, default=0, help="only use a random sample of this many feed sites")
    g.add_argument(
        "--max-start",
        type=int,
        default=0,
        help="randomly keep only this many discovered starting sites (fair across sources)",
    )
    g.add_argument("--rng-seed", type=int, default=1)
    c = ap.add_argument_group("crawl")
    c.add_argument(
        "--fields",
        default="",
        help="'all' or a comma list of: " + ", ".join(FIELD_RX) + ". Discovered sites must match one.",
    )
    c.add_argument("--keywords", default="", help="older alternative to --fields: discovered pages must contain one")
    c.add_argument(
        "--expand-depth", type=int, default=0, help="hops of blogroll / studio-team-page / roundup links to follow"
    )
    c.add_argument(
        "--expand-mode",
        choices=["context", "all"],
        default="context",
        help="context: only links in blogroll/friends-like sections; all: every outbound link",
    )
    c.add_argument("--max-expand", type=int, default=8, help="max links to expand per page")
    c.add_argument(
        "--roundups",
        action="store_true",
        help="treat 'best X brands / artists to follow' articles as link sources, not results",
    )
    c.add_argument("--max-roundup", type=int, default=25, help="max links to take from each roundup article")
    c.add_argument(
        "--handles-sort",
        choices=["mentions", "field"],
        default="mentions",
        help="order of the <out>_handles.csv file: most-listed first, or grouped by field",
    )
    c.add_argument("--max-pages", type=int, default=100, help="max creator sites to visit")
    c.add_argument(
        "--workers", type=int, default=1, help="fetch this many sites at once (each host stays rate-limited)"
    )
    c.add_argument("--per-seed", type=int, default=6, help="max shop-looking links to follow per site")
    c.add_argument("--delay", type=float, default=2.0, help="seconds between requests to the same host")
    c.add_argument("--probe-shopify", action="store_true", help="read /products.json on Shopify stores")
    c.add_argument("--out", default="results", help="output file prefix")
    m = ap.add_argument_group("remembering earlier runs (incremental crawling)")
    m.add_argument(
        "--known",
        default="",
        help="CSV of earlier results (a file with kind and url columns): sites already in it are not visited again",
    )
    m.add_argument(
        "--frontier",
        default="",
        help="file of sites that were queued but not reached last time (JSON lines). They are visited first, "
        "and the file is rewritten with whatever is still left",
    )
    args = ap.parse_args(argv)

    fields = None
    if args.fields:
        fields = split_csv(args.fields)
        bad = [f for f in fields if f != "all" and f not in FIELD_RX]
        if bad:
            ap.error(f"unknown field(s): {', '.join(bad)}. Choose from: all, {', '.join(FIELD_RX)}")
    osm_tags = split_csv(args.osm)
    osm_countries = split_csv(args.osm_country)
    if osm_tags:
        bad = [t for t in osm_tags if not OSM_TAG.match(t)]
        if bad:
            ap.error(f"bad --osm tag(s): {', '.join(bad)}. Use key=value, e.g. shop=tattoo")
        if not osm_countries:
            ap.error("--osm needs --osm-country, e.g. --osm-country US,GB")
        bad = [c_ for c_ in osm_countries if not COUNTRY.match(c_)]
        if bad:
            ap.error(f"bad --osm-country code(s): {', '.join(bad)}. Use 2-letter codes like US,GB")

    log = lambda m: print(m, file=sys.stderr)  # noqa: E731
    if not args.contact:
        log("note: no --contact given; sites will see the placeholder address. Use --contact you@example.com")
    fetcher = Fetcher(args.delay, UA_TEMPLATE.format(contact=args.contact or DEFAULT_CONTACT))

    seeds = [(u, "user") for u in read_seeds(args.seeds)]
    if args.roundup_seeds:
        if not os.path.isfile(args.roundup_seeds):
            ap.error(f"--roundup-seeds file not found: {args.roundup_seeds}")
        seeds += [(u, "roundup-seed") for u in read_seeds([args.roundup_seeds])]
    known = read_known(args.known) if args.known else set()
    not_picked = []
    if known:
        log(f"{len(known)} sites already known from earlier runs will not be visited again")
    frontier = read_frontier(args.frontier) if args.frontier else []
    if frontier:
        log(f"{len(frontier)} sites carried over from the last run (--frontier)")
    skipped = {}
    discovered = []
    if args.mastodon_tags:
        log("discovery: mastodon")
        discovered += discover_mastodon(
            fetcher,
            split_csv(args.mastodon_instances),
            split_csv(args.mastodon_tags),
            pages=args.mastodon_pages,
            log=log,
            skipped=skipped,
        )
    if osm_tags:
        log("discovery: openstreetmap")
        discovered += discover_osm(
            fetcher,
            osm_tags,
            osm_countries,
            limit=args.osm_limit,
            base=args.osm_base,
            log=log,
            skipped=skipped,
            budget=args.osm_budget or None,
        )
    if args.marginalia_query:
        log("discovery: marginalia")
        discovered += discover_marginalia(
            fetcher, args.marginalia_query, base=args.marginalia_base, log=log, skipped=skipped
        )
    if args.feeds:
        log("discovery: feeds")
        discovered += discover_feeds(fetcher, args.feeds, args.feeds_sample, args.rng_seed, log=log, skipped=skipped)
    seen = {site_key(u) for u, v in seeds if v == "user"} | known
    n_new_before = len(discovered)
    discovered = [(u, v) for u, v in discovered if site_key(u) not in seen]
    if known:
        log(
            f"{n_new_before - len(discovered)} of {n_new_before} discovered sites were already known; {len(discovered)} are new"
        )
    rng = random.Random(args.rng_seed)
    rng.shuffle(discovered)
    if args.max_start and len(discovered) > args.max_start:
        per = Counter(v.split(":")[0] for _, v in discovered)
        log(
            f"keeping {args.max_start} of {len(discovered)} discovered sites (--max-start), balanced across "
            f"channels; found: " + ", ".join(f"{k}={n}" for k, n in per.items())
        )
        picked = balanced_sample(discovered, args.max_start, rng)
        chosen = {site_key(item[0]) for item in picked}
        # the ones not picked this run wait in the frontier for the next one, instead of being thrown away
        not_picked = [
            {"url": item[0], "via": item[1], "how": "start"} for item in discovered if site_key(item[0]) not in chosen
        ]
        discovered = picked
    seeds = [(u, v, h) for u, v, h in frontier if site_key(u) not in known] + seeds + discovered
    if not seeds:
        ap.error("nothing to crawl: give a seeds file, or use --mastodon-tags / --osm / --marginalia-query / --feeds")

    log(f"{len(seeds)} starting sites")
    info, rows, handle_log = {}, [], []
    try:
        crawl(
            seeds,
            per_seed=args.per_seed,
            probe_shopify=args.probe_shopify,
            expand_depth=args.expand_depth,
            expand_mode=args.expand_mode,
            max_expand=args.max_expand,
            max_pages=args.max_pages,
            keywords=split_csv(args.keywords),
            fields=fields,
            log=log,
            fetcher=fetcher,
            info=info,
            rows=rows,
            roundups=args.roundups,
            max_roundup=args.max_roundup,
            handle_log=handle_log,
            known=known,
            workers=args.workers,
        )
    except KeyboardInterrupt:
        log("\ninterrupted: saving what was collected so far")
        info["interrupted"] = True

    cols = [c for c in blank_row("", "", "") if c not in ("products", "text")]
    with open(args.out + ".csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    with open(args.out + ".json", "w", encoding="utf-8") as f:
        json.dump(rows, f, indent=2, default=str)

    if skipped:
        with open(args.out + "_skipped.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=["url", "reason", "via"])
            w.writeheader()
            w.writerows(skipped.values())
    if args.frontier:
        write_frontier(args.frontier, not_picked + info.get("leftover", []), known)

    handle_rows = build_handle_table(handle_log, rows, sort=args.handles_sort)
    if handle_rows:
        with open(args.out + "_handles.csv", "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=HANDLE_COLS)
            w.writeheader()
            w.writerows(handle_rows)

    sites = [r for r in rows if r["kind"] == "seed-site"]
    links = [r for r in rows if r["kind"] == "shop-link"]
    print(f"\n{len(sites)} sites visited, {len(links)} shop-looking links checked -> {args.out}.csv / .json")
    counts = defaultdict(int)
    for r in rows:
        counts[(r["kind"], r["label"] or "unlabelled")] += 1
    for (kind, label), n in sorted(counts.items(), key=lambda kv: (kv[0][0], -kv[1])):
        print(f"  {kind:10s} {label:16s} {n}")
    kept = [r for r in sites if r["label"] not in NOT_ON_TOPIC]
    by_field, by_shop, by_how = defaultdict(int), defaultdict(int), defaultdict(int)
    for r in kept:
        for fld in filter(None, str(r["fields"]).split(",")):
            by_field[fld] += 1
        by_shop[r["shop_status"] or "none"] += 1
        by_how[r["how"] or "?"] += 1
    print(
        f"\n{len(kept)} sites look like creators (the other {len(sites) - len(kept)} are set aside in other categories)."
    )
    set_aside = Counter(r["label"] for r in sites if r["label"] in NOT_ON_TOPIC)
    if set_aside:
        print("Set aside, not deleted: " + ", ".join(f"{k}={v}" for k, v in set_aside.most_common()))
    if skipped:
        why = Counter(v["reason"] for v in skipped.values())
        print(
            f"{len(skipped)} discovered links were not visited ({', '.join(f'{k}={v}' for k, v in why.most_common())}) "
            f"-> {args.out}_skipped.csv"
        )
    print("By field (a site can have several):")
    for fld, n in sorted(by_field.items(), key=lambda kv: -kv[1]):
        print(f"  {fld:16s} {n}")
    print("Shop status of kept sites: " + ", ".join(f"{k}={v}" for k, v in sorted(by_shop.items())))
    print("Found by: " + ", ".join(f"{k}={v}" for k, v in sorted(by_how.items())))
    n_roundups = sum(1 for r in sites if r["label"] == "roundup-source")
    n_ig = sum(1 for r in kept if r["instagram"])
    n_tt = sum(1 for r in kept if r["tiktok"])
    print(
        f"Roundup articles used as link sources: {n_roundups}. "
        f"Kept sites linking an Instagram account: {n_ig}, a TikTok account: {n_tt}."
    )
    if handle_rows:
        n_listed = sum(1 for h in handle_rows if h["mentions"])
        n_site = sum(1 for h in handle_rows if h["website"])
        print(
            f"Handles file {args.out}_handles.csv: {len(handle_rows)} accounts "
            f"({n_listed} named in roundup articles, {n_site} linked from a creator site), "
            f"sorted by {args.handles_sort}."
        )
    print("\nyield by discovery channel:")
    for ch, s in sorted(channel_stats(rows).items()):
        print(
            f"  {ch:12s} sites={s['sites']:3d} on_topic={s['on_topic']:3d} shops={s['shops']:3d} likely_indie={s['likely_indie']:3d}"
        )
    if info.get("interrupted"):
        print("\nNOTE: the run was interrupted, so these results are partial.")
    if info.get("queued_left"):
        print(
            f"\nNOTE: stopped at --max-pages {args.max_pages} with {info['queued_left']} sites still queued. "
            f"Raise --max-pages to reach them."
        )


if __name__ == "__main__":
    main()
