"""Categories for crawled sites. Nothing is thrown away: every site that could be read gets a category, and the
person browsing the globe chooses which categories to see (by default only independent creators).

Pure Python (no numpy or scikit-learn), so the crawler and the scheduled job can use it too.
"""

# (key, label shown to the person browsing, what it means). The order is the order shown in the globe.
CATEGORIES = [
    ("creator", "Independent creators", "Sites that look like one person's or a small studio's own work"),
    ("dropship", "Likely dropshipping stores", "Shops that look like resellers of mass-produced goods"),
    (
        "business",
        "Chains, big brands & other businesses",
        "Retailers, chains and businesses that are not creative work",
    ),
    ("established", "Established artists & labels", "Well-known acts and labels rather than small creators"),
    ("publication", "Publications & blogs", "Magazines, news and blogs about a field rather than work in it"),
    ("institution", "Institutions & events", "Museums, universities, festivals, community radio"),
    ("service", "Services, tools & software", "Agencies, software, ticketing and tools for creators"),
    ("platform", "Platforms & marketplaces", "Hosting platforms, marketplaces and social sites"),
    ("list", "Lists & directories", "Roundup articles and directories that point to creators"),
    ("unclassified", "Too little to judge", "Pages with too little text, or not matching the fields searched"),
]
CATEGORY_KEYS = [c[0] for c in CATEGORIES]
DEFAULT_VISIBLE = ["creator"]

# The crawler's `label` column -> category. 'seed-error' (blocked or unreachable) has no readable content, so it
# is not shown on the globe; it stays in the raw results.
LABEL_TO_CATEGORY = {
    "creator-site": "creator",
    "likely-indie": "creator",
    "unclear": "creator",
    "likely-dropship": "dropship",
    "publication": "publication",
    "institution": "institution",
    "service": "service",
    "platform": "platform",
    "roundup-source": "list",
    "thin-page": "unclassified",
    "off-topic": "unclassified",
}

# Why a discovered link was set aside (shop_finder.discovery_check) -> category, for older results that contain
# such sites.
REASON_TO_CATEGORY = {
    "big brand or chain": "business",
    "store locator": "business",
    "marketplace": "platform",
    "social profile": "platform",
    "big platform or tool": "platform",
    "bluesky profile": "platform",
    "platform page": "platform",
}

# Judgments made by eye on the first runs, for sites the rules cannot tell apart from small creators. Matched on
# the host without "www.". These change a site's category; they never remove it.
HOST_OVERRIDES = {
    # chains, resale, supply shops and other businesses
    "celebrityink.com": "business",
    "freakys.com": "business",
    "thriftstore.ca": "business",
    "oncemoreluxury.com": "business",
    "cicutoacupuncture.com": "business",
    "poliinternational.com": "business",
    "florrielondon.com": "business",
    "jam.coop": "business",
    # established acts
    "phoebebridgers.bandcamp.com": "established",
    "tysegall.bandcamp.com": "established",
    "bluepillsband.bandcamp.com": "established",
    # magazines, news, blogs, wikis
    "smithsonianmag.com": "publication",
    "lucire.net": "publication",
    "analog.cafe": "publication",
    "indie50.wordpress.com": "publication",
    "merchant.band": "publication",
    "thevinylfactory.com": "publication",
    "cornercomics.net": "publication",
    "wiki.wordsoftype.com": "publication",
    "aardvarchaeology.wordpress.com": "publication",
    "weandthecolor.gumroad.com": "publication",
    "rbfirehose.com": "publication",
    # institutions and events
    "smithsonianstore.com": "institution",
    "3cr.org.au": "institution",
    "oa.letterformarchive.org": "institution",
    "quilts.com": "institution",
    # services, tools, software, agencies, ticketing
    "rankmarket.org": "service",
    "getmusic.fm": "service",
    "musiccloud.io": "service",
    "1aceweb.com": "service",
    "perframe.app": "service",
    "the.fotoapp.co": "service",
    "wegottickets.com": "service",
    "clients.wegottickets.com": "service",
    "eventbrite.com": "service",
    "eventbrite.ie": "service",
    "silex.me": "service",
    "docs.silex.me": "service",
    "events.silex.me": "service",
    "cdfinder.de": "service",
    "abemeda.de": "service",
    "vvvv.org": "service",
    "wpzoom.com": "service",
    "thoughtbot.com": "service",
    "bidlogik.com": "service",
    "criticalbusinessschool.com": "service",
    "submithub.com": "service",
    "agenda.bibittes.net": "service",
    # platforms and marketplaces
    "weloveus.shop": "platform",
    "open.substack.com": "platform",
    "jammin.chat": "platform",
    "makertube.net": "platform",
    "vgen.co": "platform",
    "folksy.com": "platform",
    "fiverr.com": "platform",
    # directories
    "fedidevs.com": "list",
}


def host_of(url):
    from urllib.parse import urlparse

    return (urlparse(url).hostname or "").lower().removeprefix("www.")


def categorize(label, url="", reason=""):
    """Category key for a crawled site: a hand judgment by host wins, then the crawler's label, then the reason a
    link was set aside. Unknown labels fall back to 'unclassified' so nothing is lost."""
    host = host_of(url)
    if host in HOST_OVERRIDES:
        return HOST_OVERRIDES[host]
    if reason in REASON_TO_CATEGORY:
        return REASON_TO_CATEGORY[reason]
    return LABEL_TO_CATEGORY.get(label, "unclassified")
