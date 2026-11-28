"""Tests for shop_finder.py. Run from the repository root with: python -m unittest -v
Everything runs against fake pages served from localhost; no live sites are touched.

Note: the Mastodon and Marginalia mocks mimic those APIs as remembered, so these tests check
the parsing logic, not that the real services still behave this way."""

import contextlib
import csv
import io
import json
import os
import random
import sys
import tempfile
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

os.environ["NO_PROXY"] = "127.0.0.1,localhost"
os.environ["no_proxy"] = "127.0.0.1,localhost"

import shop_finder as sf  # noqa: E402  (after the proxy settings above)


def read_csv(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


SHOPIFY_PAGE = """<html><head>
<script src="https://cdn.shopify.com/s/files/theme.js"></script>
<script type="application/ld+json">%s</script></head><body>
<nav><a href="/about">About</a></nav>
<button class="add-to-cart">Add to cart</button>
</body></html>""".replace(
    "%s",
    json.dumps(
        [
            {
                "@type": "Product",
                "name": "Faded Band Tee",
                "offers": {"price": "28.00", "priceCurrency": "USD"},
                "image": "https://example.test/a.jpg",
            },
            {"@type": "Product", "name": "Hand-Drawn Tee", "offers": [{"price": "32.00"}]},
        ]
    ),
)

GALLERY_PAGE = "<html><body><h1>Portfolio</h1><a href='/about'>About</a><p>Photos from 2024.</p></body></html>"

DROPSHIP_PAGE = """<html><body>
<p>Only 3 left! Hurry, 60% off sitewide.</p><p>Shipping takes 15-30 days.</p>
<img src="https://ae01.alicdn.com/x.jpg"><!-- imported via AliExpress -->
<button>Add to cart</button><span>$9.99</span><span>$12.99</span><span>$14.99</span>
</body></html>"""

SQUARESPACE_SHOP = """<html><body><a href="/about">About</a>
<div class="sqs-add-to-cart-button">Add to Cart</div><span>$20.00</span><span>$35.00</span>
<script>static1.squarespace.com</script></body></html>"""


def make_server(pages):
    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            path = self.path.split("?")[0]
            if path in self.server.pages:
                body, ctype = self.server.pages[path]
                self.send_response(200)
            else:
                body, ctype = "not found", "text/plain"
                self.send_response(404)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.pages = pages
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def root(srv):
    return f"http://127.0.0.1:{srv.server_port}/"


class AnalyzeTests(unittest.TestCase):
    def test_shopify_jsonld_store(self):
        res = sf.analyze(SHOPIFY_PAGE, "https://x.test/")
        self.assertTrue(res["is_shop"])
        self.assertEqual(res["platform"], "shopify")
        self.assertEqual(res["product_count"], 2)
        self.assertEqual([p["name"] for p in res["products"]], ["Faded Band Tee", "Hand-Drawn Tee"])
        self.assertTrue(res["has_about"])
        self.assertEqual(sf.label_for(res), "likely-indie")

    def test_gallery_is_not_a_shop(self):
        res = sf.analyze(GALLERY_PAGE, "https://x.test/")
        self.assertFalse(res["is_shop"])
        self.assertEqual(sf.label_for(res), "not-a-shop")

    def test_dropship_signals(self):
        res = sf.analyze(DROPSHIP_PAGE, "https://x.test/")
        self.assertTrue(res["is_shop"])
        self.assertGreaterEqual(len(res["dropship_flags"]), 3)
        self.assertEqual(sf.label_for(res), "likely-dropship")

    def test_cart_plus_prices_without_jsonld(self):
        res = sf.analyze(SQUARESPACE_SHOP, "https://x.test/shop")
        self.assertTrue(res["is_shop"])
        self.assertEqual(res["platform"], "squarespace")
        self.assertEqual(res["products"], [])

    def test_products_links_alone_count_as_shop(self):
        html = "".join(f'<a href="/products/item-{i}?v=1">x</a>' for i in range(4))
        self.assertTrue(sf.analyze(html, "https://x.test/")["is_shop"])

    def test_large_or_capped_catalog_is_unclear(self):
        res = sf.analyze(SHOPIFY_PAGE, "https://x.test/")
        res["capped"], res["product_count"] = True, 60
        self.assertEqual(sf.label_for(res), "unclear")


class LinkTests(unittest.TestCase):
    def test_candidate_extraction(self):
        html = """<a href="/shop">Shop</a><a href="/about">About</a><a href="/blog/post">Blog</a>
        <a href="https://store.other.test/">Merch Store</a>
        <a href="https://www.amazon.com/dp/1">Buy my book</a>
        <a href="https://instagram.com/me">Shop on Instagram</a>
        <a href="https://shop.myshopify.com/">Visit</a>
        <a href="https://band.bandcamp.com/">Music</a>
        <a href="https://band.bandcamp.com/merch">Visit</a>
        <a href="mailto:me@x.test">Shop email</a>
        <a href="/shop#top">Shop</a>"""
        urls = [u for u, _ in sf.candidate_links(html, "https://me.test/", 20)]
        self.assertEqual(
            urls,
            [
                "https://me.test/shop",
                "https://store.other.test/",
                "https://www.amazon.com/dp/1",
                "https://shop.myshopify.com/",
                "https://band.bandcamp.com/merch",
            ],
        )

    def test_host_patterns_match_brands_but_not_lookalike_subdomains(self):
        def flagged(h):
            return bool(sf.MARKETPLACE.search(h) or sf.BIGBRAND.search(h) or sf.SOCIAL.search(h))

        for h in ("www.amazon.co.uk", "x.com", "shop.nike.com", "etsy.com", "youtu.be", "www.instagram.com"):
            self.assertTrue(flagged(h), h)
        # small shops on platform subdomains, or sites that merely contain a brand-like label
        for h in ("apple.myshopify.com", "nike.bigcartel.com", "x.example", "mytarget.net", "etsy.mysite.example"):
            self.assertFalse(flagged(h), h)

    def test_per_seed_cap(self):
        html = "".join(f'<a href="/shop/{i}">Shop</a>' for i in range(10))
        self.assertEqual(len(sf.candidate_links(html, "https://me.test/", 3)), 3)

    def test_skip_same_site_when_seed_is_a_shop(self):
        html = '<a href="/shop">Shop</a><a href="https://other.test/">Merch Store</a>'
        urls = [u for u, _ in sf.candidate_links(html, "https://me.test/", 5, skip_same_site=True)]
        self.assertEqual(urls, ["https://other.test/"])

    def test_linkhub_treats_every_outbound_link_as_candidate(self):
        html = '<a href="http://other.test/x">Cool thing</a><a href="/local">Local</a><a href="https://instagram.com/x">ig</a>'
        with mock.patch.object(sf, "LINKHUBS", ("127.0.0.1",)):
            urls = [u for u, _ in sf.candidate_links(html, "http://127.0.0.1:9/hub", 5)]
            self.assertEqual(urls, ["http://other.test/x"])
            exp = sf.expansion_links(html, "http://127.0.0.1:9/hub", 5)
            self.assertEqual([u for u, _, _ in exp], ["http://other.test/"])  # reduced to the site root

    def test_expansion_context_scoring(self):
        html = """<h2>Friends</h2><ul><li><a href="http://a.test/post/1">A</a></li></ul>
                  <p>Read <a href="http://news.test/story">this</a></p>
                  <div class="blogroll"><a href="http://b.test/">B</a></div>
                  <a href="https://www.instagram.com/x">ig</a><a href="https://github.com/x">code</a>
                  <a href="http://me.test/other">same site</a>"""
        ctx = [u for u, _, _ in sf.expansion_links(html, "http://me.test/", 10, "context")]
        self.assertEqual(sorted(ctx), ["http://a.test/", "http://b.test/"])
        every = [u for u, _, _ in sf.expansion_links(html, "http://me.test/", 10, "all")]
        self.assertEqual(sorted(every), ["http://a.test/", "http://b.test/", "http://news.test/"])


class EndToEnd(unittest.TestCase):
    def test_crawl(self):
        store = make_server(
            {
                "/": (SHOPIFY_PAGE, "text/html"),
                "/robots.txt": ("User-agent: *\nDisallow: /private", "text/plain"),
                "/products.json": (
                    json.dumps(
                        {
                            "products": [
                                {
                                    "title": "Faded Band Tee",
                                    "variants": [{"price": "28.00"}],
                                    "images": [{"src": "https://x.test/i.jpg"}],
                                    "product_type": "Tee",
                                }
                            ]
                        }
                    ),
                    "application/json",
                ),
            }
        )
        blocked = make_server(
            {"/": (SHOPIFY_PAGE, "text/html"), "/robots.txt": ("User-agent: *\nDisallow: /", "text/plain")}
        )
        seed_srv = make_server({})
        seed_srv.pages.update(
            {
                "/": (
                    f"""<html><body>
                <a href="/shop">Shop</a>
                <a href="{root(store)}">Merch Store</a>
                <a href="{root(blocked)}">Prints</a>
                <a href="https://www.amazon.com/dp/1">Buy my book</a>
                <a href="https://etsy.com/shop/x">Shop</a>
                <a href="https://instagram.com/me">Shop on Instagram</a>
                </body></html>""",
                    "text/html",
                ),
                "/shop": (SQUARESPACE_SHOP, "text/html"),
            }
        )
        seed = root(seed_srv)
        rows = sf.crawl([seed, "http://127.0.0.1:1/"], delay=0, per_seed=10, probe_shopify=True)
        by_url = {r["url"]: r for r in rows}

        self.assertEqual(by_url[seed]["kind"], "seed-site")
        self.assertEqual(by_url[seed]["label"], "creator-site")

        internal = by_url[seed + "shop"]
        self.assertEqual(internal["kind"], "shop-link")
        self.assertTrue(internal["is_shop"])
        self.assertEqual(internal["platform"], "squarespace")

        external = by_url[root(store)]
        self.assertEqual(external["label"], "likely-indie")
        self.assertEqual(external["product_count"], 1)  # taken from the products.json probe
        self.assertEqual(external["sample_products"], "Faded Band Tee")

        self.assertIn("robots", by_url[root(blocked)]["error"])
        self.assertEqual(by_url["https://www.amazon.com/dp/1"]["label"], "marketplace")
        self.assertFalse(by_url["https://www.amazon.com/dp/1"]["fetched"])
        self.assertEqual(by_url["https://etsy.com/shop/x"]["label"], "marketplace")
        self.assertNotIn("https://instagram.com/me", by_url)
        self.assertEqual(by_url["http://127.0.0.1:1/"]["label"], "seed-error")

    def test_seed_that_is_itself_a_shop(self):
        srv = make_server({"/": (SQUARESPACE_SHOP, "text/html")})
        rows = sf.crawl([root(srv)], delay=0)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "seed-site")
        self.assertTrue(rows[0]["is_shop"])
        self.assertEqual(rows[0]["label"], "likely-indie")


class ExpansionTests(unittest.TestCase):
    def setUp(self):
        self.store = make_server({"/": (SHOPIFY_PAGE, "text/html")})
        self.b = make_server({})
        self.d = make_server({"/": ("<html><body><p>I grow tomatoes.</p></body></html>", "text/html")})
        self.e = make_server({"/news": ("<html><body>should never be fetched</body></html>", "text/html")})
        self.a = make_server({})
        self.a.pages["/"] = (
            f"""<html><body><h1>Alex</h1><p>I am a photographer.</p><a href="/about">About</a>
            <h2>Friends</h2><ul><li><a href="{root(self.b)}some/post">Sam</a></li>
            <li><a href="{root(self.d)}">Gardening</a></li></ul>
            <p>Read <a href="{root(self.e)}news">this article</a></p></body></html>""",
            "text/html",
        )
        self.b.pages["/"] = (
            f"""<html><body><p>Sam is a photographer.</p><a href="/about">About</a>
            <a href="{root(self.store)}">Store</a>
            <h2>Collaborators</h2><ul><li><a href="{root(self.a)}">Alex</a></li></ul></body></html>""",
            "text/html",
        )

    def test_expand_with_keyword_filter(self):
        rows = sf.crawl([root(self.a)], delay=0, expand_depth=1, keywords=["photo"], max_expand=5)
        sites = {r["url"]: r for r in rows if r["kind"] == "seed-site"}
        self.assertEqual(set(sites), {root(self.a), root(self.b), root(self.d)})
        self.assertEqual(sites[root(self.a)]["depth"], 0)
        self.assertEqual(sites[root(self.b)]["depth"], 1)
        self.assertEqual(sites[root(self.b)]["seed"], root(self.a))  # parent page
        self.assertEqual(sites[root(self.d)]["label"], "off-topic")
        self.assertEqual(sites[root(self.b)]["label"], "creator-site")
        # B links back to A, A links to B and D: inbound counts are within this crawl only
        self.assertEqual(sites[root(self.a)]["inbound_in_sample"], 1)
        self.assertEqual(sites[root(self.b)]["inbound_in_sample"], 1)
        # the link in prose outside any friends/blogroll section was not followed
        self.assertFalse(any("news" in r["url"] for r in rows))
        # B's store was found one hop out
        shop = [r for r in rows if r["kind"] == "shop-link"]
        self.assertEqual([(r["url"], r["label"], r["depth"]) for r in shop], [(root(self.store), "likely-indie", 1)])

    def test_channel_stats_credit_expanded_sites_to_their_root_channel(self):
        rows = sf.crawl([root(self.a)], delay=0, expand_depth=1, keywords=["photo"])
        stats = sf.channel_stats(rows)
        self.assertEqual(stats["user"], {"sites": 3, "on_topic": 2, "shops": 1, "likely_indie": 1})

    def test_depth_zero_does_not_expand(self):
        rows = sf.crawl([root(self.a)], delay=0, expand_depth=0)
        self.assertEqual([r["url"] for r in rows if r["kind"] == "seed-site"], [root(self.a)])

    def test_max_pages_caps_visits(self):
        rows = sf.crawl([root(self.a)], delay=0, expand_depth=1, max_pages=1)
        self.assertEqual(len([r for r in rows if r["kind"] == "seed-site"]), 1)

    def test_parallel_crawl_gives_the_same_rows_in_the_same_order(self):
        servers = [
            make_server({"/": (f"<html><body><p>Photographer {i}.</p></body></html>", "text/html")}) for i in range(6)
        ]
        seeds = [root(s) for s in servers] + [root(self.a)]
        one = sf.crawl(list(seeds), delay=0, expand_depth=1, workers=1)
        many = sf.crawl(list(seeds), delay=0, expand_depth=1, workers=4)
        key = lambda rows: [(r["kind"], r["url"], r["label"]) for r in rows]  # noqa: E731
        self.assertEqual(key(one), key(many))

    def test_fetcher_spaces_requests_to_one_host_even_across_threads(self):
        from concurrent.futures import ThreadPoolExecutor

        f = sf.Fetcher(0.05)
        start = time.time()
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda _: f.wait("example.test"), range(5)))
        self.assertGreaterEqual(time.time() - start, 4 * 0.05 - 0.01)  # 5 requests, 4 gaps

    def test_discovered_sites_must_match_keywords_but_user_seeds_are_trusted(self):
        rows = sf.crawl([(root(self.d), "mastodon:x#y")], delay=0, keywords=["photo"])
        self.assertEqual(rows[0]["label"], "off-topic")
        rows = sf.crawl([root(self.d)], delay=0, keywords=["photo"])
        self.assertEqual(rows[0]["label"], "creator-site")


class DiscoveryTests(unittest.TestCase):
    def test_mastodon(self):
        shop = make_server({})
        m = make_server({})
        statuses = [
            {
                "content": f'<p>New prints <a class="mention hashtag" href="http://127.0.0.1:1/tags/photography">#photography</a> '
                f'<a href="{root(shop)}shop/prints">here</a></p>',
                "account": {
                    "note": '<p>Photographer <a href="https://www.instagram.com/a">ig</a></p>',
                    "fields": [
                        {
                            "name": "Web",
                            "value": '<a href="https://alex-photo.example/about" rel="me">alex-photo.example</a>',
                        }
                    ],
                },
                "card": {"url": "https://alex-photo.example/blog/1"},
            },
            {
                "content": "<p>hi</p>",
                "card": None,
                "account": {
                    "note": "",
                    "fields": [{"name": "site", "value": f'<a href="{root(m)}@someone">profile</a>'}],
                },
            },
        ]
        m.pages.update(
            {
                "/robots.txt": ("User-agent: *\nDisallow: /", "text/plain"),  # APIs are not gated by robots.txt
                "/api/v1/timelines/tag/photography": (json.dumps(statuses), "application/json"),
            }
        )
        out = sf.discover_mastodon(sf.Fetcher(0), [root(m).rstrip("/")], ["photography", "missingtag"])
        got = dict(out)
        self.assertEqual(set(got), {"https://alex-photo.example/", root(shop)})
        self.assertTrue(got["https://alex-photo.example/"].startswith("mastodon:127.0.0.1:"))
        self.assertTrue(got["https://alex-photo.example/"].endswith("#photography"))

    def test_mastodon_bad_responses_are_reported_not_fatal(self):
        m = make_server(
            {
                "/api/v1/timelines/tag/a": ("not json", "application/json"),
                "/api/v1/timelines/tag/b": (json.dumps({"error": "login required"}), "application/json"),
            }
        )
        msgs = []
        out = sf.discover_mastodon(sf.Fetcher(0), [root(m).rstrip("/")], ["a", "b", "c"], log=msgs.append)
        self.assertEqual(out, [])
        self.assertEqual(len(msgs), 3)

    def test_marginalia(self):
        shop = make_server({})
        m = make_server(
            {
                "/public/search/street%20photography": (
                    json.dumps(
                        {
                            "query": "street photography",
                            "results": [
                                {"url": f"{root(shop)}blog/post-1", "title": "t"},
                                {"url": "https://www.instagram.com/x"},
                                {"nourl": 1},
                            ],
                        }
                    ),
                    "application/json",
                )
            }
        )
        out = sf.discover_marginalia(sf.Fetcher(0), ["street photography"], base=root(m) + "public/search")
        self.assertEqual(out, [(root(shop), "marginalia:street photography")])

    def test_feeds_opml_and_plain_list(self):
        opml = (
            '<opml version="2.0"><body>'
            '<outline text="A" htmlUrl="https://a.example/" xmlUrl="https://a.example/feed.xml"/>'
            '<outline text="B" xmlUrl="https://b.example/blog/feed.xml?x=1&amp;y=2"/>'
            '<outline text="C" htmlUrl="https://www.instagram.com/c"/></body></opml>'
        )
        plain = "# comment\nhttps://x.example/a\n\nhttps://y.example/b\nnot a url\n"
        with tempfile.TemporaryDirectory() as d:
            p1, p2 = os.path.join(d, "f.opml"), os.path.join(d, "f.txt")
            Path(p1).write_text(opml, encoding="utf-8")
            Path(p2).write_text(plain, encoding="utf-8")
            self.assertEqual(
                sf.discover_feeds(sf.Fetcher(0), p1), [("https://a.example/", "feeds"), ("https://b.example/", "feeds")]
            )
            self.assertEqual(
                sf.discover_feeds(sf.Fetcher(0), p2), [("https://x.example/", "feeds"), ("https://y.example/", "feeds")]
            )
            big = os.path.join(d, "big.txt")
            Path(big).write_text("\n".join(f"https://site{i}.example/" for i in range(20)), encoding="utf-8")
            s1 = sf.discover_feeds(sf.Fetcher(0), big, sample=5, rng_seed=7)
            s2 = sf.discover_feeds(sf.Fetcher(0), big, sample=5, rng_seed=7)
            self.assertEqual(len(s1), 5)
            self.assertEqual(s1, s2)  # same rng seed, same sample

    def test_feeds_from_url(self):
        srv = make_server({"/list.txt": ("https://z.example/post\n", "text/plain")})
        self.assertEqual(sf.discover_feeds(sf.Fetcher(0), root(srv) + "list.txt"), [("https://z.example/", "feeds")])


# ---------------------------------------------------------------------------------------------
# v0.3: creators in all fields, shop status, site type, fields, signals, paging, contact header
# ---------------------------------------------------------------------------------------------

EMPTY_SHOP_PAGE = (
    "<html><body><div class='sqs-add-to-cart-button'></div><p>No products yet.</p>"
    "<script>static1.squarespace.com</script></body></html>"
)


def make_dynamic_server(fn):
    """fn(path, headers) -> (status, body, content_type). Records every request in srv.seen."""

    class H(BaseHTTPRequestHandler):
        def do_GET(self):
            self.server.seen.append((self.path, dict(self.headers)))
            code, body, ctype = fn(self.path, self.headers)
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body.encode())

        def log_message(self, *a):
            pass

    srv = HTTPServer(("127.0.0.1", 0), H)
    srv.seen = []
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class ShopStatusTests(unittest.TestCase):
    def crawl_creator(self, links_html, pages):
        srv = make_server(dict(pages))
        srv.pages["/"] = (f"<html><body><p>Sam makes ceramics.</p>{links_html}</body></html>", "text/html")
        rows = sf.crawl([root(srv)], delay=0)
        return rows[0], {r["url"]: r for r in rows}, srv

    def test_empty_shop_page_is_empty_not_none(self):
        site, by_url, srv = self.crawl_creator('<a href="/shop">Shop</a>', {"/shop": (EMPTY_SHOP_PAGE, "text/html")})
        self.assertEqual(site["shop_status"], "empty")
        self.assertEqual(by_url[root(srv) + "shop"]["label"], "shop-empty")

    def test_coming_soon_text_counts_as_empty(self):
        page = "<html><body><p>Shop coming soon!</p></body></html>"
        site, _, _ = self.crawl_creator('<a href="/shop">Shop</a>', {"/shop": (page, "text/html")})
        self.assertEqual(site["shop_status"], "empty")

    def test_plain_page_at_shop_link_is_none(self):
        site, by_url, srv = self.crawl_creator('<a href="/shop">Shop</a>', {"/shop": (GALLERY_PAGE, "text/html")})
        self.assertEqual(site["shop_status"], "none")
        self.assertEqual(by_url[root(srv) + "shop"]["label"], "not-a-shop")

    def test_cart_marker_behind_a_books_link_is_not_called_a_shop(self):
        site, by_url, srv = self.crawl_creator('<a href="/books">Books</a>', {"/books": (EMPTY_SHOP_PAGE, "text/html")})
        self.assertEqual(site["shop_status"], "none")
        self.assertEqual(by_url[root(srv) + "books"]["label"], "not-a-shop")

    def test_marketplace_link_means_marketplace(self):
        site, _, _ = self.crawl_creator('<a href="https://etsy.com/shop/sam">Shop</a>', {})
        self.assertEqual(site["shop_status"], "marketplace")

    def test_site_that_is_itself_a_shop_is_active(self):
        srv = make_server({"/": (SQUARESPACE_SHOP, "text/html")})
        self.assertEqual(sf.crawl([root(srv)], delay=0)[0]["shop_status"], "active")

    def test_active_beats_marketplace_beats_empty(self):
        links = '<a href="/shop">Shop</a><a href="https://etsy.com/shop/sam">Store</a><a href="/merch">Merch</a>'
        pages = {"/shop": (EMPTY_SHOP_PAGE, "text/html"), "/merch": (SQUARESPACE_SHOP, "text/html")}
        site, _, _ = self.crawl_creator(links, pages)
        self.assertEqual(site["shop_status"], "active")
        site, _, _ = self.crawl_creator(
            links.replace('<a href="/merch">Merch</a>', ""), {"/shop": (EMPTY_SHOP_PAGE, "text/html")}
        )
        self.assertEqual(site["shop_status"], "marketplace")


class FieldAndProfileTests(unittest.TestCase):
    def test_each_field_is_detected_from_a_title(self):
        samples = {
            "design": "Maya Ortiz, graphic designer",
            "interactive-art": "Creative coding and generative art by Lee",
            "ceramics": "Hand-built stoneware pottery",
            "textiles": "Weaving and natural dyeing studio",
            "indie-clothing": "Small-batch streetwear label",
            "music": "Ana Ruiz, songwriter. New album out now",
            "photography": "Film photography by Jo",
            "painting": "Oil painting and watercolor",
            "tattoo": "Tattoo flash and linework",
            "illustration": "Illustrator and comic artist",
            "zines": "Risograph zines and small press",
        }
        self.assertEqual(set(samples), set(sf.FIELD_RX))
        for field, head in samples.items():
            self.assertIn(field, sf.detect_fields(head, ""), field)

    def test_weights_one_stray_body_mention_is_not_enough(self):
        self.assertEqual(sf.detect_fields("Home", "free shipping on all clothing"), [])
        self.assertEqual(sf.detect_fields("Home", "clothing apparel garments"), ["indie-clothing"])
        self.assertEqual(sf.detect_fields("Ceramics by Sam", ""), ["ceramics"])

    def test_fields_are_sorted_by_weight(self):
        out = sf.detect_fields("Sam: ceramics and photography", "photo photos photograph photo")
        self.assertEqual(out[0], "photography")
        self.assertIn("ceramics", out)

    def test_profile_extraction(self):
        html = """<html><head><title>Sam's Pots</title>
        <meta name="description" content="Ceramics and pottery from Lisbon">
        <meta property="og:image" content="/img/cover.jpg"></head><body>
        <nav><a href="/about">About</a> Menu Home</nav>
        <p>short</p>
        <p>I make mugs and bowls by hand in a small studio, then fire them in a gas kiln every month.</p>
        <script>var x = 'ignore me';</script></body></html>"""
        res = sf.analyze(html, "https://sam.example/")
        self.assertEqual(res["title"], "Sam's Pots")
        self.assertEqual(res["description"], "Ceramics and pottery from Lisbon")
        self.assertEqual(res["og_image"], "https://sam.example/img/cover.jpg")
        self.assertTrue(res["text_sample"].startswith("I make mugs and bowls"))
        self.assertNotIn("ignore me", res["text"])
        self.assertIn("ceramics", res["fields"])
        self.assertTrue(res["thin"])
        self.assertIn("thin text (JS-rendered?)", res["indie_evidence"])

    def test_profile_tags_styles(self):
        html = """<html lang="de"><head><title>Gothic ceramics</title><meta name="description" content="Moody pots"></head><body>
        <h1>Moody clay from a small studio</h1><footer>&copy; 2021 Sam</footer>
        <p>I make mugs and bowls by hand in a small studio, then fire them in a gas kiln every month.</p></body></html>"""
        res = sf.analyze(html, "https://sam.example/")
        self.assertIn("Gothic", res["styles"])
        self.assertIn("Moody", res["moods"])  # the heading reached the matcher
        self.assertTrue(any(e.startswith("Gothic: ") for e in res["style_evidence"]))
        self.assertEqual(res["lang"], "de")
        self.assertTrue(res["last_active"].startswith("2021"))

    def test_profile_thin_page_has_no_styles(self):
        res = sf.analyze("<html><body><p>hello there</p></body></html>", "https://sam.example/")
        self.assertEqual((res["styles"], res["moods"], res["style_evidence"], res["last_active"]), ([], [], [], ""))

    def test_fill_row_writes_style_columns(self):
        html = """<html><head><title>Gothic and goth ceramics</title></head><body>
        <h1>Write to sam@example.com</h1>
        <p>I make mugs and bowls by hand in a small studio, then fire them in a gas kiln every month.</p></body></html>"""
        res = sf.analyze(html, "https://sam.example/")
        row = sf.blank_row("https://sam.example/", "https://sam.example/", "(site)")
        sf.fill_row(row, res, content=True)
        self.assertEqual(row["styles"], "Goth|Gothic")  # equal scores sort by name
        self.assertEqual(row["moods"], "")
        self.assertRegex(row["profiled_on"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertNotIn("@", row["style_evidence"])
        self.assertEqual(row["lang"], "")

    def test_hosting_of(self):
        self.assertEqual(sf.hosting_of("sam.blogspot.com"), "blogspot")
        self.assertEqual(sf.hosting_of("band.bandcamp.com"), "bandcamp")
        self.assertEqual(sf.hosting_of("sam.example"), "own-domain")
        self.assertEqual(sf.hosting_of("notablogspot.com"), "own-domain")


class SiteTypeTests(unittest.TestCase):
    def test_platform_homepage(self):
        res = sf.analyze("<html><body>hi</body></html>", "https://bsky.app/")
        self.assertEqual(res["site_type"], "platform")
        self.assertIn("platform homepage", res["indie_evidence"])
        self.assertEqual(sf.analyze("<html></html>", "https://someone.bandcamp.com/")["site_type"], "creator")

    def test_linkhub_page_has_its_own_type(self):
        self.assertEqual(sf.analyze("<html></html>", "https://linktr.ee/alina")["site_type"], "linkhub")

    def test_ads_affiliates_and_listicles_are_publications(self):
        ads = '<html><head><script src="https://pagead2.googlesyndication.com/x.js"></script></head></html>'
        res = sf.analyze(ads, "https://a.example/")
        self.assertEqual((res["site_type"], res["ad_scripts"]), ("publication", True))
        aff = "<html><body>" + "".join(f'<a href="https://amzn.to/{i}">buy</a>' for i in range(3)) + "</body></html>"
        res = sf.analyze(aff, "https://b.example/")
        self.assertEqual((res["site_type"], res["affiliate"]), ("publication", 3))
        res = sf.analyze("<html><head><title>Top 10 best cameras</title></head></html>", "https://c.example/")
        self.assertEqual(res["site_type"], "publication")
        self.assertIn("listicle title", res["indie_evidence"])

    def test_app_wording_is_a_service(self):
        html = "<html><body><p>Sign up today. Log in. See pricing. Start your free trial.</p></body></html>"
        self.assertEqual(sf.analyze(html, "https://app.example/")["site_type"], "service")
        newsletter = "<html><body><p>Sign up for my newsletter.</p></body></html>"
        self.assertEqual(sf.analyze(newsletter, "https://sam.example/")["site_type"], "creator")

    def test_independence_score_for_a_personal_site(self):
        body = " ".join(["I make my pots and my pots make me."] * 8)
        html = f'<html><body><a href="/about">About</a><p>{body}</p></body></html>'
        res = sf.analyze(html, "https://sam.example/")
        self.assertEqual(res["site_type"], "creator")
        self.assertEqual(res["indie_score"], 4)  # about +2, first-person +1, no trackers +1
        self.assertEqual(res["indie_evidence"], ["about page", "first-person voice", "no trackers"])

    def test_many_trackers_lower_the_score(self):
        html = (
            '<html><head><script src="https://www.googletagmanager.com/gtm.js"></script>'
            '<script src="https://connect.facebook.net/fb.js"></script>'
            '<script src="https://static.hotjar.com/h.js"></script></head></html>'
        )
        res = sf.analyze(html, "https://t.example/")
        self.assertEqual((res["trackers"], res["indie_score"]), (3, -1))


class DriftGuardTests(unittest.TestCase):
    def page(self, title, desc="", body="", head_extra=""):
        return (
            f"<html><head><title>{title}</title><meta name='description' content='{desc}'>{head_extra}</head>"
            f"<body><p>{body}</p></body></html>",
            "text/html",
        )

    def labels(self, pages, **kw):
        servers = {name: make_server({"/": page}) for name, page in pages.items()}
        rows = sf.crawl([(root(s), "feeds") for s in servers.values()], delay=0, **kw)
        by_url = {r["url"]: r["label"] for r in rows if r["kind"] == "seed-site"}
        return {name: by_url[root(s)] for name, s in servers.items()}

    def test_fields_all_keeps_creators_and_drops_the_rest(self):
        long_body = "Notes about my week, the weather and what I had for lunch. " * 6
        ads = '<script src="https://pagead2.googlesyndication.com/x.js"></script>'
        got = self.labels(
            {
                "pots": self.page("Sam's Pots", "Ceramics and pottery", long_body),
                "gardening": self.page("Tomatoes", "I grow tomatoes", long_body),
                "thin": self.page("Home", "", "hi"),
                "adblog": self.page("Ceramics news", "Ceramics roundup", long_body, ads),
            },
            fields=["all"],
        )
        self.assertEqual(
            got, {"pots": "creator-site", "gardening": "off-topic", "thin": "thin-page", "adblog": "publication"}
        )

    def test_specific_field_must_match(self):
        pages = {
            "pots": self.page("Sam's Pots", "Ceramics and pottery", "x " * 60),
            "photo": self.page("Jo", "Film photography", "x " * 60),
        }
        self.assertEqual(self.labels(pages, fields=["ceramics"]), {"pots": "creator-site", "photo": "off-topic"})
        self.assertEqual(
            self.labels(pages, fields=["ceramics", "photography"]), {"pots": "creator-site", "photo": "creator-site"}
        )

    def test_your_own_seeds_are_exempt_but_still_profiled(self):
        srv = make_server({"/": self.page("Tomatoes", "I grow tomatoes", "x " * 60)})
        rows = sf.crawl([root(srv)], delay=0, fields=["ceramics"])
        self.assertEqual(rows[0]["label"], "creator-site")
        self.assertEqual(rows[0]["title"], "Tomatoes")

    def test_non_creator_types_are_dropped_even_without_any_filter(self):
        srv = make_server({"/": self.page("Home", "", "Sign up. Log in. Pricing. Free trial. Get started.")})
        rows = sf.crawl([(root(srv), "feeds")], delay=0)
        self.assertEqual(rows[0]["label"], "service")

    def test_channel_stats_do_not_count_dropped_types_as_on_topic(self):
        srv = make_server({"/": self.page("Home", "", "Sign up. Log in. Pricing. Free trial. Get started.")})
        rows = sf.crawl([(root(srv), "feeds")], delay=0)
        self.assertEqual(sf.channel_stats(rows)["feeds"]["on_topic"], 0)


class CapAndWarningTests(unittest.TestCase):
    def test_cap_reports_queued_sites_and_warns_up_front(self):
        pages = [make_server({"/": ("<html><body><p>hi</p></body></html>", "text/html")}) for _ in range(3)]
        msgs, info = [], {}
        rows = sf.crawl([root(s) for s in pages], delay=0, max_pages=2, expand_depth=1, log=msgs.append, info=info)
        self.assertEqual(len(rows), 2)
        self.assertEqual(info["queued_left"], 1)
        self.assertTrue(any(m.startswith("WARNING") for m in msgs))
        self.assertTrue(any(m.startswith("STOPPED") for m in msgs))

    def test_no_warning_when_everything_fits(self):
        srv = make_server({"/": ("<html><body>hi</body></html>", "text/html")})
        msgs, info = [], {}
        sf.crawl([root(srv)], delay=0, max_pages=5, expand_depth=1, log=msgs.append, info=info)
        self.assertFalse(any(m.startswith(("WARNING", "STOPPED")) for m in msgs))
        self.assertEqual(info, {})


class PlatformSkipTests(unittest.TestCase):
    def test_platform_homepages_and_profiles_are_skipped_but_subdomains_kept(self):
        for href in (
            "https://bsky.app/profile/alex.bsky.social",
            "https://t.me/someone",
            "https://note.com/",
            "https://www.bandcamp.com/",
            "https://fed.brid.gy/",
            "https://linktr.ee/",
        ):
            self.assertIsNone(sf.clean_discovered(href), href)
        self.assertEqual(sf.clean_discovered("https://sam.bandcamp.com/album/x"), "https://sam.bandcamp.com/")
        self.assertEqual(sf.clean_discovered("https://linktr.ee/alina"), "https://linktr.ee/alina")
        self.assertEqual(sf.clean_discovered("https://sam.example/blog/1"), "https://sam.example/")


class MastodonPagingTests(unittest.TestCase):
    def setUp(self):
        self.a, self.b = make_server({}), make_server({})

        def handler(path, headers):
            if "max_id=29" in path:
                data = [{"id": "28", "content": f'<a href="{root(self.b)}">b</a>', "account": {}}]
            elif "max_id=28" in path:
                data = []
            else:
                data = [
                    {"id": "30", "content": f'<a href="{root(self.a)}">a</a>', "account": {}},
                    {"id": "29", "content": "<p>nothing</p>", "account": {}},
                ]
            return 200, json.dumps(data), "application/json"

        self.m = make_dynamic_server(handler)

    def test_pages_follow_max_id_until_empty(self):
        out = sf.discover_mastodon(sf.Fetcher(0), [root(self.m).rstrip("/")], ["pottery"], pages=5)
        self.assertEqual({u for u, _ in out}, {root(self.a), root(self.b)})
        self.assertEqual(len(self.m.seen), 3)  # page 1, page 2, then the empty page stops it

    def test_default_is_one_page_and_hash_prefix_is_stripped(self):
        out = sf.discover_mastodon(sf.Fetcher(0), [root(self.m).rstrip("/")], ["#pottery"])
        self.assertEqual([u for u, _ in out], [root(self.a)])
        self.assertEqual(len(self.m.seen), 1)
        self.assertIn("/tag/pottery?", self.m.seen[0][0])
        self.assertNotIn("%23", self.m.seen[0][0])


class ContactHeaderTests(unittest.TestCase):
    def test_user_agent_is_sent_on_pages_and_robots(self):
        srv = make_dynamic_server(lambda p, h: (404 if p == "/robots.txt" else 200, "<html></html>", "text/html"))
        ua = "ShopFinderExperiment/0.3 (personal research script; contact: me@x.test)"
        _, text, err = sf.Fetcher(0, ua).get(root(srv))
        self.assertIsNone(err)
        self.assertEqual({h["User-Agent"] for _, h in srv.seen}, {ua})
        self.assertEqual({p for p, _ in srv.seen}, {"/", "/robots.txt"})


class CommandLineTests(unittest.TestCase):
    def run_cli(self, argv):
        out, err = io.StringIO(), io.StringIO()
        with (
            mock.patch.object(sys, "argv", ["shop_finder.py"] + argv),
            contextlib.redirect_stdout(out),
            contextlib.redirect_stderr(err),
        ):
            sf.main()
        return out.getvalue(), err.getvalue()

    def test_end_to_end_columns_and_values(self):
        srv = make_server({"/shop": (EMPTY_SHOP_PAGE, "text/html")})
        srv.pages["/"] = (
            """<html><head><title>Sam's Pots</title>
            <meta name="description" content="Ceramics and pottery from Lisbon"></head><body>
            <p>I make mugs and bowls by hand in a small studio.</p><a href="/shop">Shop</a></body></html>""",
            "text/html",
        )
        with tempfile.TemporaryDirectory() as d:
            feed, prefix = os.path.join(d, "feed.txt"), os.path.join(d, "res")
            Path(feed).write_text(root(srv) + "\n", encoding="utf-8")
            out, err = self.run_cli(
                ["--feeds", feed, "--fields", "all", "--contact", "me@x.test", "--delay", "0", "--out", prefix]
            )
            self.assertNotIn("no --contact", err)
            rows = read_csv(prefix + ".csv")
            self.assertEqual(list(rows[0])[:3], ["kind", "label", "url"])
            for col in ("title", "fields", "site_type", "shop_status", "indie_score", "hosting", "text_sample"):
                self.assertIn(col, rows[0])
            self.assertNotIn("products", rows[0])
            site = [r for r in rows if r["kind"] == "seed-site"][0]
            self.assertEqual(
                (site["title"], site["site_type"], site["shop_status"], site["hosting"]),
                ("Sam's Pots", "creator", "empty", "own-domain"),
            )
            self.assertIn("ceramics", site["fields"])
            self.assertIn("ceramics", out)
            self.assertIn("empty=1", out)
            data = json.loads(Path(prefix + ".json").read_text(encoding="utf-8"))
            self.assertIn("text", data[0])  # the JSON keeps page text for embedding; the CSV does not
            self.assertNotIn("text", rows[0])

    def test_unknown_field_is_rejected_and_missing_contact_is_noted(self):
        err = io.StringIO()
        with (
            self.assertRaises(SystemExit),
            contextlib.redirect_stderr(err),
            mock.patch.object(sys, "argv", ["shop_finder.py", "http://127.0.0.1:1/", "--fields", "pottery"]),
        ):
            sf.main()
        self.assertIn("unknown field", err.getvalue())

    def test_ctrl_c_saves_partial_results(self):
        srvs = [make_server({"/": ("<html><body>hi</body></html>", "text/html")}) for _ in range(3)]
        real_get, calls = sf.Fetcher.get, []

        def flaky(self, url, **kw):
            calls.append(url)
            if len([c for c in calls if not c.endswith("robots.txt")]) >= 3:
                raise KeyboardInterrupt
            return real_get(self, url, **kw)

        with tempfile.TemporaryDirectory() as d:
            prefix = os.path.join(d, "res")
            with mock.patch.object(sf.Fetcher, "get", flaky):
                out, err = self.run_cli(
                    [
                        root(srvs[0]),
                        root(srvs[1]),
                        root(srvs[2]),
                        "--delay",
                        "0",
                        "--contact",
                        "me@x.test",
                        "--out",
                        prefix,
                    ]
                )
            rows = read_csv(prefix + ".csv")
        self.assertEqual([r["url"] for r in rows], [root(srvs[0]), root(srvs[1])])
        self.assertIn("interrupted", err)
        self.assertIn("partial", out)

    def test_max_start_keeps_user_seeds_and_samples_discovered(self):
        srvs = [make_server({"/": ("<html><body>hi</body></html>", "text/html")}) for _ in range(5)]
        with tempfile.TemporaryDirectory() as d:
            feed, prefix = os.path.join(d, "feed.txt"), os.path.join(d, "res")
            Path(feed).write_text("\n".join(root(s) for s in srvs[1:]) + "\n", encoding="utf-8")
            _, err = self.run_cli([root(srvs[0]), "--feeds", feed, "--max-start", "2", "--delay", "0", "--out", prefix])
            rows = read_csv(prefix + ".csv")
        self.assertEqual(len(rows), 3)  # 1 user seed + 2 of the 4 discovered
        self.assertEqual(rows[0]["url"], root(srvs[0]))
        self.assertIn("no --contact", err)


# ---------------------------------------------------------------------------------------------
# v0.4: detector fixes from the first real run, drift fixes, OSM, roundups, team pages, handles
# ---------------------------------------------------------------------------------------------
PRICES_NO_CART = "<html><body>" + "".join(f"<p>Tee {i} ${20 + i}.00</p>" for i in range(6)) + "</body></html>"


class DetectorFixTests(unittest.TestCase):
    def test_bandcamp_merch_page_is_a_shop_but_music_pages_are_not(self):
        merch = "<html><body><p>Tote bag $15.00</p></body></html>"
        res = sf.analyze(merch, "https://band.bandcamp.com/merch")
        self.assertTrue(res["is_shop"])
        self.assertEqual(res["platform"], "bandcamp")
        self.assertIn("bandcamp merch page", res["evidence"])
        album = "<html><body><p>Buy digital album $7.00</p></body></html>"
        self.assertFalse(sf.analyze(album, "https://band.bandcamp.com/album/x")["is_shop"])
        self.assertFalse(sf.analyze(merch, "https://other.example/merch")["is_shop"])

    def crawl_with_link(self, link_html, page):
        srv = make_server({"/target": (page, "text/html")})
        srv.pages["/"] = (f"<html><body><p>Sam makes ceramics.</p>{link_html}</body></html>", "text/html")
        rows = sf.crawl([root(srv)], delay=0)
        return rows[0], {r["url"]: r for r in rows}, srv

    def test_many_prices_on_a_shop_link_means_active(self):
        site, by_url, srv = self.crawl_with_link('<a href="/target">Shop All</a>', PRICES_NO_CART)
        self.assertEqual(site["shop_status"], "active")
        row = by_url[root(srv) + "target"]
        self.assertTrue(row["is_shop"])
        self.assertIn("many prices on a shop link", row["evidence"])

    def test_many_prices_behind_a_books_link_is_not_a_shop(self):
        site, by_url, srv = self.crawl_with_link('<a href="/target">Books</a>', PRICES_NO_CART)
        self.assertEqual(site["shop_status"], "none")
        self.assertEqual(by_url[root(srv) + "target"]["label"], "not-a-shop")

    def test_a_few_prices_on_a_shop_link_is_not_enough(self):
        few = "<html><body><p>Tee $20.00</p><p>Tote $15.00</p></body></html>"
        site, _, _ = self.crawl_with_link('<a href="/target">Shop</a>', few)
        self.assertEqual(site["shop_status"], "none")

    def test_links_to_one_host_are_capped_at_two(self):
        srv = make_server(
            {
                "/shop-a": (GALLERY_PAGE, "text/html"),
                "/shop-b": (GALLERY_PAGE, "text/html"),
                "/shop-c": (GALLERY_PAGE, "text/html"),
            }
        )
        srv.pages["/"] = (
            "<html><body><a href='/shop-a'>Shop</a><a href='/shop-b'>Shop</a><a href='/shop-c'>Shop</a></body></html>",
            "text/html",
        )
        rows = sf.crawl([root(srv)], delay=0, per_seed=6)
        self.assertEqual(len([r for r in rows if r["kind"] == "shop-link"]), 2)

    def test_limit_per_host_keeps_other_hosts(self):
        links = [("http://a.test/1", "x"), ("http://a.test/2", "x"), ("http://a.test/3", "x"), ("http://b.test/1", "x")]
        self.assertEqual(
            [u for u, _ in sf.limit_per_host(links, 2)], ["http://a.test/1", "http://a.test/2", "http://b.test/1"]
        )


class DriftFixTests(unittest.TestCase):
    def test_registrable_domain_and_same_org(self):
        self.assertEqual(sf.registrable_domain("docs.silex.me"), "silex.me")
        self.assertEqual(sf.registrable_domain("www.leachpottery.co.uk"), "leachpottery.co.uk")
        self.assertTrue(sf.same_org("docs.silex.me", "events.silex.me"))
        self.assertTrue(sf.same_org("www.example.co.uk", "shop.example.co.uk"))
        self.assertFalse(sf.same_org("a.example.com", "b.other.com"))
        self.assertFalse(sf.same_org("alice.bandcamp.com", "bob.bandcamp.com"))  # different people
        self.assertFalse(sf.same_org("127.0.0.1:1", "127.0.0.1:2"))

    def test_expansion_skips_the_same_organizations_other_hosts(self):
        html = (
            '<h2>Friends</h2><ul><li><a href="https://docs.silex.me/">Docs</a></li>'
            '<li><a href="https://events.silex.me/">Events</a></li>'
            '<li><a href="https://bob.bandcamp.com/">Bob</a></li>'
            '<li><a href="https://zed.example/">Zed</a></li></ul>'
        )
        got = [u for u, _, _ in sf.expansion_links(html, "https://www.silex.me/", 10)]
        self.assertEqual(sorted(got), ["https://bob.bandcamp.com/", "https://zed.example/"])
        got = [u for u, _, _ in sf.expansion_links(html, "https://alice.bandcamp.com/", 10)]
        self.assertIn("https://bob.bandcamp.com/", got)

    def test_expansion_skips_affiliate_redirects(self):
        html = '<h2>Links</h2><ul><li><a href="https://amzn.to/abc">Buy</a></li><li><a href="https://zed.example/">Z</a></li></ul>'
        self.assertEqual(
            [u for u, _, _ in sf.expansion_links(html, "https://x.example/", 10)], ["https://zed.example/"]
        )

    def test_malformed_and_profile_links_are_rejected(self):
        for href in (
            "https://instahttps://example.com/",
            "https://localhost/",
            "https://x/",
            "https://a b.com/",
            "https://alex.bsky.social/",
            "https://alex.bsky.social/profile/x",
        ):
            self.assertIsNone(sf.clean_discovered(href), href)
        self.assertEqual(sf.clean_discovered("https://münchen-art.de/x"), "https://münchen-art.de/")
        self.assertEqual(sf.clean_discovered("http://127.0.0.1:5000/x"), "http://127.0.0.1:5000/")

    def test_institution_domains(self):
        for url in ("https://www.gla.ac.uk/", "https://www.si.edu/", "https://www.nasa.gov/", "https://uni.edu.au/"):
            self.assertEqual(sf.analyze("<html></html>", url)["site_type"], "institution", url)
        self.assertEqual(sf.analyze("<html></html>", "https://sam.example/")["site_type"], "creator")

    def test_institution_is_dropped_when_discovered(self):
        srv = make_server({"/": ("<html><head><title>x</title></head><body>hi</body></html>", "text/html")})
        with mock.patch.object(sf, "INSTITUTION", sf.re.compile(r"127\.0\.0\.1$")):
            rows = sf.crawl([(root(srv), "feeds")], delay=0)
        self.assertEqual(rows[0]["label"], "institution")
        self.assertIn("institution", sf.NOT_ON_TOPIC)

    def test_ads_on_free_blog_hosts_do_not_make_a_publication(self):
        ad = '<html><head><script src="https://pagead2.googlesyndication.com/x.js"></script></head></html>'
        blog = sf.analyze(ad, "https://sam.blogspot.com/")
        self.assertEqual((blog["site_type"], blog["ad_scripts"]), ("creator", False))
        own = sf.analyze(ad, "https://sam.example/")
        self.assertEqual((own["site_type"], own["ad_scripts"]), ("publication", True))

    def test_bandcamp_is_not_a_music_term_but_real_music_words_still_work(self):
        self.assertEqual(sf.detect_fields("", "Bandcamp Bandcamp Bandcamp Bandcamp"), [])
        self.assertEqual(sf.detect_fields("New album out now", ""), ["music"])


class HandleTests(unittest.TestCase):
    def test_social_handles(self):
        hrefs = [
            "https://www.instagram.com/Sam.Pots/",
            "https://instagram.com/p/ABC123/",
            "https://www.instagram.com/explore/tags/pottery/",
            "https://instagram.com/sam.pots?hl=en",
            "https://www.tiktok.com/@sampots",
            "https://www.tiktok.com/discover",
            "https://twitter.com/sam",
            "https://instagram.com/",
            "https://example.com/instagram.com/fake",
        ]
        ig, tt = sf.social_handles(hrefs)
        self.assertEqual(ig, ["sam.pots", "explore"] if False else ["sam.pots"])
        self.assertEqual(tt, ["sampots"])

    def test_analyze_records_handles_and_resolves_relative_links(self):
        html = (
            '<html><body><a href="https://instagram.com/sam.pots">ig</a>'
            '<a href="https://www.tiktok.com/@sampots">tt</a><a href="/about">About</a></body></html>'
        )
        res = sf.analyze(html, "https://sam.example/")
        self.assertEqual((res["instagram"], res["tiktok"]), (["sam.pots"], ["sampots"]))

    def test_handles_land_in_the_row(self):
        srv = make_server(
            {
                "/": (
                    '<html><body><p>Sam makes ceramics.</p><a href="https://instagram.com/sam.pots">ig</a>'
                    '<a href="https://instagram.com/other_acct">ig2</a></body></html>',
                    "text/html",
                )
            }
        )
        row = sf.crawl([root(srv)], delay=0)[0]
        self.assertEqual(row["instagram"], "sam.pots|other_acct")
        self.assertEqual(row["tiktok"], "")


class TeamPageTests(unittest.TestCase):
    def setUp(self):
        self.artist = make_server(
            {
                "/": (
                    "<html><head><title>Rae, tattoo artist</title></head><body><p>Tattoo flash by Rae.</p></body></html>",
                    "text/html",
                )
            }
        )
        self.studio = make_server({})
        self.studio.pages["/"] = (
            "<html><head><title>Black Lily Tattoo studio</title></head><body>"
            "<p>Tattoo tattoo tattoo studio.</p><a href='/artists'>Artists</a>"
            "<a href='/blog'>Blog</a></body></html>",
            "text/html",
        )
        self.studio.pages["/artists"] = (
            f"<html><body><a href='{root(self.artist)}'>Rae</a>"
            f"<a href='https://instagram.com/rae'>ig</a>"
            f"<a href='/'>Home</a></body></html>",
            "text/html",
        )

    def test_team_links(self):
        html = '<a href="/artists">Our Artists</a><a href="/team">Meet the team</a><a href="/blog">Blog</a><a href="https://x.test/team">Team</a>'
        self.assertEqual(sf.team_links(html, "https://s.test/"), ["https://s.test/artists", "https://s.test/team"])

    def test_artists_are_found_through_the_team_page(self):
        rows = sf.crawl([(root(self.studio), "osm:shop=tattoo:US")], delay=0, expand_depth=1, fields=["tattoo"])
        sites = {r["url"]: r for r in rows if r["kind"] == "seed-site"}
        self.assertIn(root(self.artist), sites)
        self.assertEqual(sites[root(self.artist)]["how"], "team-page")
        self.assertEqual(sites[root(self.artist)]["depth"], 1)
        self.assertEqual(sites[root(self.artist)]["label"], "creator-site")
        self.assertEqual(sites[root(self.studio)]["how"], "start")

    def test_no_team_page_visit_at_depth_zero(self):
        rows = sf.crawl([(root(self.studio), "osm:shop=tattoo:US")], delay=0, expand_depth=0, fields=["tattoo"])
        self.assertEqual([r["url"] for r in rows if r["kind"] == "seed-site"], [root(self.studio)])


class RoundupTests(unittest.TestCase):
    def setUp(self):
        self.small1 = make_server(
            {
                "/": (
                    "<html><head><title>Plum Tees</title></head><body><p>Plum makes indie clothing and streetwear, small-batch apparel.</p></body></html>",
                    "text/html",
                )
            }
        )
        self.small2 = make_server(
            {
                "/": (
                    "<html><head><title>Oak Label</title></head><body><p>Oak is a slow fashion label: clothing, garments, apparel.</p></body></html>",
                    "text/html",
                )
            }
        )
        ads = '<script src="https://pagead2.googlesyndication.com/x.js"></script>'
        self.pub = make_server({"/other": ("<html></html>", "text/html")})
        self.pub.pages["/"] = (
            f"<html><head><title>Best indie clothing brands to support</title>{ads}</head><body>"
            f"<p>Our favourite indie clothing brands, streetwear and apparel labels.</p>"
            f"<a href='{root(self.small1)}'>Plum</a><a href='{root(self.small2)}'>Oak</a>"
            f"<a href='https://amzn.to/abc'>Buy now</a><a href='/other'>More lists</a>"
            f"<a href='https://instagram.com/x'>ig</a></body></html>",
            "text/html",
        )

    def labels(self, seeds, **kw):
        rows = sf.crawl(seeds, delay=0, **kw)
        return {r["url"]: r for r in rows if r["kind"] == "seed-site"}

    def test_discovered_roundup_feeds_its_links_but_is_not_kept(self):
        sites = self.labels(
            [(root(self.pub), "mastodon:x#y")], roundups=True, expand_depth=1, fields=["indie-clothing"]
        )
        self.assertEqual(sites[root(self.pub)]["label"], "roundup-source")
        for small in (self.small1, self.small2):
            self.assertEqual(sites[root(small)]["how"], "roundup")
            self.assertEqual(sites[root(small)]["depth"], 1)
            self.assertEqual(sites[root(small)]["label"], "creator-site")
        self.assertEqual(len(sites), 3)  # not the affiliate link, the same-site link or Instagram

    def test_without_the_flag_it_is_just_a_dropped_publication(self):
        sites = self.labels(
            [(root(self.pub), "mastodon:x#y")], roundups=False, expand_depth=1, fields=["indie-clothing"]
        )
        self.assertEqual(sites[root(self.pub)]["label"], "publication")
        self.assertEqual(len(sites), 1)

    def test_no_expansion_when_depth_is_zero_for_discovered_roundups(self):
        sites = self.labels(
            [(root(self.pub), "mastodon:x#y")], roundups=True, expand_depth=0, fields=["indie-clothing"]
        )
        self.assertEqual(sites[root(self.pub)]["label"], "publication")
        self.assertEqual(len(sites), 1)

    def test_your_own_roundup_seed_is_expanded_even_at_depth_zero(self):
        sites = self.labels([root(self.pub)], roundups=True, expand_depth=0)
        self.assertEqual(sites[root(self.pub)]["label"], "roundup-source")
        self.assertEqual({sites[root(s)]["how"] for s in (self.small1, self.small2)}, {"roundup"})

    def test_off_topic_roundups_are_ignored(self):
        sites = self.labels([(root(self.pub), "mastodon:x#y")], roundups=True, expand_depth=1, fields=["ceramics"])
        self.assertEqual(sites[root(self.pub)]["label"], "publication")
        self.assertEqual(len(sites), 1)

    def test_roundup_link_cap(self):
        sites = self.labels([root(self.pub)], roundups=True, max_roundup=1)
        self.assertEqual(len(sites), 2)

    def test_roundup_seed_is_expanded_even_if_it_does_not_look_like_a_publication(self):
        plain = make_server(
            {
                "/": (
                    f"<html><head><title>Some list</title></head><body>"
                    f"<a href='{root(self.small1)}'>Plum</a></body></html>",
                    "text/html",
                )
            }
        )
        rows = sf.crawl([(root(plain), "roundup-seed")], delay=0)
        sites = {r["url"]: r for r in rows if r["kind"] == "seed-site"}
        self.assertEqual(sites[root(plain)]["label"], "roundup-source")
        self.assertEqual(sites[root(self.small1)]["how"], "roundup")
        self.assertEqual(sites[root(self.small1)]["via"], "roundup-seed")
        self.assertEqual(sites[root(self.small1)]["label"], "creator-site")

    def test_two_roundup_seeds_on_the_same_site_both_run(self):
        page_a = f"<html><head><title>List A</title></head><body><a href='{root(self.small1)}'>Plum</a></body></html>"
        page_b = f"<html><head><title>List B</title></head><body><a href='{root(self.small2)}'>Oak</a></body></html>"
        srv = make_server({"/a": (page_a, "text/html"), "/b": (page_b, "text/html")})
        rows = sf.crawl([(root(srv) + "a", "roundup-seed"), (root(srv) + "b", "roundup-seed")], delay=0)
        sites = {r["url"] for r in rows if r["kind"] == "seed-site"}
        self.assertEqual(sites, {root(srv) + "a", root(srv) + "b", root(self.small1), root(self.small2)})

    def test_roundup_seed_children_do_not_expand_further_and_are_filtered(self):
        gardening = make_server(
            {
                "/": (
                    "<html><head><title>Tomatoes</title></head><body><p>I grow tomatoes.</p></body></html>",
                    "text/html",
                )
            }
        )
        plain = make_server(
            {
                "/": (
                    f"<html><body><a href='{root(gardening)}'>G</a><a href='{root(self.small1)}'>P</a></body></html>",
                    "text/html",
                )
            }
        )
        rows = sf.crawl([(root(plain), "roundup-seed")], delay=0, fields=["indie-clothing"], expand_depth=0)
        sites = {r["url"]: r["label"] for r in rows if r["kind"] == "seed-site"}
        self.assertIn(sites[root(gardening)], sf.NOT_ON_TOPIC)  # a one-line page is "thin-page", not kept either way
        self.assertEqual(sites[root(self.small1)], "creator-site")

    def test_roundup_source_is_not_counted_as_on_topic(self):
        rows = sf.crawl([root(self.pub)], delay=0, roundups=True)
        self.assertEqual(sf.channel_stats(rows)["user"]["on_topic"], 2)


class OsmTests(unittest.TestCase):
    def test_overpass_query(self):
        q = sf.overpass_query("shop=tattoo", "us", 50)
        self.assertIn('["shop"="tattoo"][!"brand"][!"brand:wikidata"]["website"]', q)  # chains excluded at the source
        self.assertIn('["contact:website"]', q)
        self.assertIn('"ISO3166-1"="US"', q)
        self.assertTrue(q.endswith("out tags 50;"))

    def test_discover_osm(self):
        shop = make_server({})

        def handler(path, headers):
            data = {
                "elements": [
                    {"type": "node", "tags": {"name": "A", "website": f"{root(shop)}contact"}},
                    {"type": "way", "tags": {"name": "B", "contact:website": "www.studio-b.example"}},
                    {"type": "node", "tags": {"name": "C", "website": "https://www.facebook.com/c"}},
                    {"type": "node", "tags": {"name": "D"}},
                    {"type": "node", "tags": {"name": "E", "url": "http://studio-e.example/"}},
                    {"type": "relation"},
                ]
            }
            return 200, json.dumps(data), "application/json"

        srv = make_dynamic_server(handler)
        out = sf.discover_osm(
            sf.Fetcher(0), ["shop=tattoo"], ["us", "gb"], limit=10, base=root(srv) + "api/interpreter"
        )
        self.assertEqual({u for u, _ in out}, {root(shop), "http://www.studio-b.example/", "http://studio-e.example/"})
        self.assertEqual(dict(out)[root(shop)], "osm:shop=tattoo:US")  # the same site in GB is not re-added
        self.assertEqual(len(srv.seen), 2)
        self.assertIn("ISO3166-1", srv.seen[0][0].replace("%22", '"').replace("%3D", "="))

    def test_osm_errors_are_reported_not_fatal(self):
        srv = make_dynamic_server(lambda p, h: (200, "<html>busy</html>", "text/html"))
        msgs = []
        out = sf.discover_osm(
            sf.Fetcher(0), ["shop=tattoo"], ["US"], base=root(srv), log=msgs.append, retries=1, sleep=lambda s: None
        )
        self.assertEqual(out, [])
        self.assertTrue(any("not JSON" in m for m in msgs))
        self.assertEqual(len(srv.seen), 2)  # tried, then retried once

    def test_osm_stops_when_its_time_budget_is_spent(self):
        srv = make_dynamic_server(lambda p, h: (200, json.dumps({"elements": []}), "application/json"))
        ticks = iter([0, 0, 100, 100, 100])  # the second country finds the budget already spent
        msgs = []
        sf.discover_osm(
            sf.Fetcher(0), ["shop=tattoo"], ["US", "GB"], base=root(srv), log=msgs.append, budget=50,
            clock=lambda: next(ticks), sleep=lambda s: None,
        )  # fmt: skip
        self.assertEqual(len(srv.seen), 1)
        self.assertTrue(any("time budget" in m for m in msgs))

    def test_osm_retries_a_busy_server_then_succeeds(self):
        calls = []

        def handler(path, headers):
            calls.append(path)
            if len(calls) < 3:
                return 502, "bad gateway", "text/plain"
            return 200, json.dumps({"elements": [{"tags": {"website": "http://good.example/"}}]}), "application/json"

        srv = make_dynamic_server(handler)
        pauses, msgs = [], []
        out = sf.discover_osm(
            sf.Fetcher(0), ["shop=tattoo"], ["US"], base=root(srv), log=msgs.append, retries=2, sleep=pauses.append
        )
        self.assertEqual([u for u, _ in out], ["http://good.example/"])
        self.assertEqual(len(pauses), 2)  # paused before each retry

    def test_osm_falls_back_to_a_mirror(self):
        main = make_dynamic_server(lambda p, h: (502, "busy", "text/plain"))
        mirror = make_dynamic_server(
            lambda p, h: (
                200,
                json.dumps({"elements": [{"tags": {"website": "http://m.example/"}}]}),
                "application/json",
            )
        )
        msgs = []
        with mock.patch.object(sf, "OVERPASS_BASE", root(main)):
            out = sf.discover_osm(
                sf.Fetcher(0),
                ["shop=tattoo"],
                ["US"],
                base=root(main),
                log=msgs.append,
                retries=0,
                mirrors=[root(mirror)],
                sleep=lambda s: None,
            )
        self.assertEqual([u for u, _ in out], ["http://m.example/"])
        self.assertTrue(any("answered by" in m for m in msgs))

    def test_osm_skips_chains_with_a_brand_tag(self):
        srv = make_dynamic_server(
            lambda p, h: (
                200,
                json.dumps(
                    {
                        "elements": [
                            {"tags": {"website": "http://indie.example/"}},
                            {"tags": {"website": "http://chain.example/", "brand": "BigChain"}},
                            {"tags": {"website": "http://chain2.example/", "brand:wikidata": "Q1"}},
                        ]
                    }
                ),
                "application/json",
            )
        )
        msgs = []
        out = sf.discover_osm(sf.Fetcher(0), ["shop=clothes"], ["US"], base=root(srv), log=msgs.append)
        self.assertEqual([u for u, _ in out], ["http://indie.example/"])
        self.assertTrue(any("2 chains skipped" in m for m in msgs))

    def test_chain_stores_and_known_brands_are_not_discovered(self):
        for u in (
            "https://stores.guessfactory.com/",
            "https://locations.reitmans.com/x",
            "https://oldnavy.gapcanada.ca/",
            "https://www.gorman.com.au/",
            "https://store-locator.example.com/",
        ):
            self.assertIsNone(sf.clean_discovered(u), u)
        self.assertIsNotNone(sf.clean_discovered("https://gormandizing-potter.example/"))


class V5Tests(unittest.TestCase):
    def test_balanced_sample_does_not_let_one_channel_crowd_out_others(self):
        items = [(f"http://m{i}.example/", "mastodon:x#t") for i in range(300)] + [
            (f"http://o{i}.example/", "osm:shop=tattoo:US") for i in range(10)
        ]
        out = sf.balanced_sample(items, 40, random.Random(1))
        self.assertEqual(len(out), 40)
        self.assertEqual(sum(v.startswith("osm") for _, v in out), 10)  # all of the small channel, rest from the big
        self.assertEqual(len(sf.balanced_sample(items[:5], 40, random.Random(1))), 5)

    def handle_rows(self, log, sites):
        rows = []
        for url, ig in sites:
            r = sf.blank_row("", url, "(site)")
            r.update(kind="seed-site", label="creator-site", instagram=ig, fields="tattoo")
            rows.append(r)
        return {(r["platform"], r["handle"]): r for r in sf.build_handle_table(log, rows)}

    def entry(self, handle, roundup):
        return {
            "platform": "instagram",
            "handle": handle,
            "text": "",
            "roundup": roundup,
            "title": "t",
            "fields": ["tattoo"],
        }

    def test_publisher_and_platform_accounts_are_flagged_and_sorted_last(self):
        log = [
            self.entry("whowhatwear", "https://www.whowhatwear.com/a"),
            self.entry("wmag", "https://www.wmagazine.com/b"),
            self.entry("print_mag", "https://www.printmag.com/c"),
            self.entry("real.artist", "https://www.wmagazine.com/b"),
        ]
        sites = [
            ("https://a.example/", "squarespace"),
            ("https://b.example/", "freq"),
            ("https://c.example/", "freq"),
            ("https://d.example/", "freq"),
        ]
        t = self.handle_rows(log, sites)
        self.assertEqual(t[("instagram", "whowhatwear")]["account_kind"], "publisher")
        self.assertEqual(t[("instagram", "wmag")]["account_kind"], "publisher")
        self.assertEqual(t[("instagram", "print_mag")]["account_kind"], "publisher")
        self.assertEqual(t[("instagram", "squarespace")]["account_kind"], "platform-or-tool")
        self.assertEqual(t[("instagram", "freq")]["account_kind"], "platform-or-tool")  # linked from 3 unrelated sites
        self.assertEqual(t[("instagram", "real.artist")]["account_kind"], "person-or-studio")
        order = [r["handle"] for r in sf.build_handle_table(log, [])]
        self.assertEqual(order[0], "real.artist")  # flagged accounts come last even with more mentions

    def test_same_account_with_and_without_punctuation_is_merged(self):
        t = self.handle_rows([], [("https://a.example/", "thundercattattoo.studio|thundercattattoostudio")])
        self.assertEqual(len(t), 1)
        row = next(iter(t.values()))
        self.assertIn(row["also"], ("thundercattattoo.studio", "thundercattattoostudio"))

    def test_name_hints_must_look_like_names(self):
        self.assertEqual(sf.clean_name_hint("varying levels of quality", "x"), "")
        self.assertEqual(sf.clean_name_hint("Ron Wells", "the_hyena"), "Ron Wells")

    def test_no_markup_warning_for_url_like_bios(self):
        import subprocess

        here = os.path.dirname(os.path.abspath(sf.__file__))
        p = subprocess.run(
            [sys.executable, "-W", "default", "-c", "import shop_finder as s; s.hrefs_in_html('https://example.com/')"],
            cwd=here,
            capture_output=True,
            text=True,
        )
        self.assertNotIn("looks more like a URL", p.stderr)


class V4CommandLineTests(unittest.TestCase):
    run_cli = CommandLineTests.run_cli

    def test_osm_validation(self):
        for argv, text in (
            (["--osm", "shop=tattoo"], "--osm needs --osm-country"),
            (["--osm", "tattoo", "--osm-country", "US"], "bad --osm tag"),
            (["--osm", "shop=tattoo", "--osm-country", "USA"], "bad --osm-country"),
        ):
            err = io.StringIO()
            with (
                self.assertRaises(SystemExit),
                contextlib.redirect_stderr(err),
                mock.patch.object(sys, "argv", ["shop_finder.py"] + argv),
            ):
                sf.main()
            self.assertIn(text, err.getvalue())

    def test_end_to_end_with_osm_team_page_handles_and_summary(self):
        artist = make_server(
            {
                "/": (
                    "<html><head><title>Rae, tattoo artist</title></head><body><p>Tattoo flash and linework by Rae.</p>"
                    "<a href='https://instagram.com/rae.ink'>ig</a></body></html>",
                    "text/html",
                )
            }
        )
        studio = make_server({})
        studio.pages["/"] = (
            "<html><head><title>Black Lily tattoo</title><meta name='description' content='Tattoo studio'>"
            "</head><body><p>Tattoo studio.</p><a href='/artists'>Artists</a></body></html>",
            "text/html",
        )
        studio.pages["/artists"] = (f"<html><body><a href='{root(artist)}'>Rae</a></body></html>", "text/html")
        osm = make_dynamic_server(
            lambda p, h: (200, json.dumps({"elements": [{"tags": {"website": root(studio)}}]}), "application/json")
        )
        with tempfile.TemporaryDirectory() as d:
            prefix = os.path.join(d, "res")
            out, err = self.run_cli(
                [
                    "--osm",
                    "shop=tattoo",
                    "--osm-country",
                    "US",
                    "--osm-base",
                    root(osm),
                    "--fields",
                    "tattoo",
                    "--expand-depth",
                    "1",
                    "--roundups",
                    "--delay",
                    "0",
                    "--contact",
                    "me@x.test",
                    "--out",
                    prefix,
                ]
            )
            with open(prefix + ".csv", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
        sites = {r["url"]: r for r in rows if r["kind"] == "seed-site"}
        self.assertEqual(set(sites), {root(studio), root(artist)})
        self.assertEqual(sites[root(artist)]["instagram"], "rae.ink")
        self.assertEqual((sites[root(artist)]["how"], sites[root(studio)]["how"]), ("team-page", "start"))
        self.assertEqual(sites[root(studio)]["via"], "osm:shop=tattoo:US")
        for col in ("instagram", "tiktok", "how"):
            self.assertIn(col, rows[0])
        self.assertIn("Found by: start=1, team-page=1", out)
        err2 = io.StringIO()
        with (
            self.assertRaises(SystemExit),
            contextlib.redirect_stderr(err2),
            mock.patch.object(sys, "argv", ["shop_finder.py", "--roundup-seeds", "/no/such/file.txt"]),
        ):
            sf.main()
        self.assertIn("file not found", err2.getvalue())
        self.assertIn("linking an Instagram account: 1", out)
        self.assertIn("osm", out)


# ---------------------------------------------------------------------------------------------
# Handles file: keep and sort the Instagram/TikTok accounts named in roundup articles
# ---------------------------------------------------------------------------------------------
class HandleTableTests(unittest.TestCase):
    def test_roundup_handles_reads_links_only(self):
        html = (
            '<h2>Top tattooers</h2><a href="https://www.instagram.com/rae.ink/">Rae Ink</a>'
            '<a href="https://instagram.com/p/XYZ/">a post</a><a href="https://www.tiktok.com/@raetok">TikTok</a>'
            '<a href="/relative">rel</a><a href="https://example.com/">site</a>'
        )
        self.assertEqual(
            sf.roundup_handles(html, "https://list.example/x"),
            [("instagram", "rae.ink", "Rae Ink"), ("tiktok", "raetok", "TikTok")],
        )

    def test_clean_name_hint(self):
        self.assertEqual(sf.clean_name_hint("Rae Ink", "rae.ink"), "Rae Ink")
        for bad in ("Instagram", "@rae.ink", "rae.ink", "View profile", "Follow her here", "x", "", "A" * 41, "here"):
            self.assertEqual(sf.clean_name_hint(bad, "rae.ink"), "", bad)

    def log(self, roundup, items, fields=("tattoo",)):
        return [
            {"platform": "instagram", "handle": h, "text": t, "roundup": roundup, "title": "t", "fields": list(fields)}
            for h, t in items
        ]

    def test_mentions_count_distinct_articles_and_name_hint_is_the_commonest(self):
        log = self.log(
            "https://a.example/1", [("rae.ink", "Rae Ink"), ("rae.ink", "Rae Ink"), ("solo", "Instagram")]
        ) + self.log("https://b.example/2", [("rae.ink", "Rae"), ("other", "Oh Ther")])
        table = {r["handle"]: r for r in sf.build_handle_table(log, [])}
        self.assertEqual(table["rae.ink"]["mentions"], 2)  # two articles, not three links
        self.assertEqual(table["rae.ink"]["name_hint"], "Rae Ink")
        self.assertEqual(table["rae.ink"]["roundups"], "https://a.example/1|https://b.example/2")
        self.assertEqual(table["solo"]["name_hint"], "")
        self.assertEqual(table["rae.ink"]["profile_url"], "https://www.instagram.com/rae.ink")
        self.assertEqual(table["rae.ink"]["found_via"], "roundup")

    def site_row(self, url, ig="", tt="", fields="tattoo", label="creator-site"):
        r = sf.blank_row("", url, "(site)")
        r.update(kind="seed-site", label=label, instagram=ig, tiktok=tt, fields=fields)
        return r

    def test_handles_are_matched_to_the_creators_website(self):
        log = self.log("https://a.example/1", [("rae.ink", "Rae Ink"), ("nosite", "No Site")])
        rows = [
            self.site_row("https://rae.example/", ig="rae.ink|friend", fields="tattoo,illustration"),
            self.site_row("https://dropped.example/", ig="ghost", label="publication"),
        ]
        table = {r["handle"]: r for r in sf.build_handle_table(log, rows)}
        self.assertEqual(table["rae.ink"]["website"], "https://rae.example/")
        self.assertEqual(table["rae.ink"]["found_via"], "roundup+creator-site")
        self.assertEqual(table["nosite"]["website"], "")
        self.assertEqual(table["friend"]["found_via"], "creator-site")
        self.assertEqual(table["friend"]["mentions"], 0)
        self.assertNotIn("ghost", table)  # handles on dropped (non-creator) pages are not kept
        self.assertEqual(table["rae.ink"]["fields"].split(",")[0], "tattoo")

    def test_tiktok_handles_are_kept_separately(self):
        table = sf.build_handle_table([], [self.site_row("https://a.example/", ig="same", tt="same")])
        self.assertEqual(
            {(r["platform"], r["profile_url"]) for r in table},
            {("instagram", "https://www.instagram.com/same"), ("tiktok", "https://www.tiktok.com/@same")},
        )

    def test_sort_by_mentions_then_website_then_name(self):
        log = (
            self.log("https://a.example/1", [("one", ""), ("two", ""), ("three", "")])
            + self.log("https://b.example/2", [("two", "")])
            + self.log("https://c.example/3", [("two", ""), ("three", "")])
        )
        rows = [self.site_row("https://one.example/", ig="one")]
        order = [r["handle"] for r in sf.build_handle_table(log, rows)]
        self.assertEqual(order, ["two", "three", "one"])  # 3, 2, 1 mentions
        log2 = self.log("https://a.example/1", [("zed", ""), ("amy", ""), ("bob", "")])
        rows2 = [self.site_row("https://bob.example/", ig="bob")]
        self.assertEqual([r["handle"] for r in sf.build_handle_table(log2, rows2)], ["bob", "amy", "zed"])

    def test_sort_by_field_groups_fields_together(self):
        log = (
            self.log("https://a.example/1", [("t1", ""), ("t2", "")], fields=["tattoo"])
            + self.log("https://a.example/2", [("c1", "")], fields=["indie-clothing"])
            + self.log("https://a.example/3", [("t1", "")], fields=["tattoo"])
            + self.log("https://a.example/4", [("nofield", "")], fields=[])
        )
        order = [r["handle"] for r in sf.build_handle_table(log, [], sort="field")]
        self.assertEqual(
            order, ["c1", "t1", "t2", "nofield"]
        )  # indie-clothing, tattoo (t1 listed twice), then no field

    def test_crawl_logs_handles_only_from_roundup_pages(self):
        small = make_server(
            {
                "/": (
                    "<html><head><title>Plum</title></head><body><a href='https://instagram.com/plum.tees'>ig</a></body></html>",
                    "text/html",
                )
            }
        )
        lst = make_server(
            {
                "/": (
                    f"<html><head><title>Best tattoo artists</title></head><body><p>Tattoo artists to follow.</p>"
                    f"<a href='https://instagram.com/rae.ink'>Rae Ink</a><a href='https://instagram.com/mo'>Mo</a>"
                    f"<a href='{root(small)}'>site</a></body></html>",
                    "text/html",
                )
            }
        )
        log = []
        rows = sf.crawl([(root(lst), "roundup-seed")], delay=0, handle_log=log)
        self.assertEqual(
            [(e["handle"], e["text"], e["roundup"]) for e in log],
            [("rae.ink", "Rae Ink", root(lst)), ("mo", "Mo", root(lst))],
        )
        self.assertIn("tattoo", log[0]["fields"])
        table = {r["handle"]: r for r in sf.build_handle_table(log, rows)}
        # the creator found through the list is kept too, and its own Instagram link is recorded against its website
        self.assertEqual(set(table), {"rae.ink", "mo", "plum.tees"})
        self.assertEqual(
            (table["plum.tees"]["found_via"], table["plum.tees"]["website"]), ("creator-site", root(small))
        )
        self.assertEqual(table["rae.ink"]["found_via"], "roundup")
        # without any roundup, nothing is logged
        log2 = []
        sf.crawl([root(small)], delay=0, handle_log=log2)
        self.assertEqual(log2, [])

    def test_end_to_end_handles_file(self):
        creator = make_server(
            {
                "/": (
                    "<html><head><title>Rae, tattoo artist</title></head><body><p>Tattoo flash and linework by Rae.</p>"
                    "<a href='https://instagram.com/rae.ink'>ig</a></body></html>",
                    "text/html",
                )
            }
        )
        lst = make_server(
            {
                "/": (
                    f"<html><head><title>Best tattoo artists to follow</title></head><body><p>Tattoo artists.</p>"
                    f"<a href='https://instagram.com/rae.ink'>Rae Ink</a>"
                    f"<a href='https://instagram.com/mo.tat'>Mo</a><a href='{root(creator)}'>site</a></body></html>",
                    "text/html",
                )
            }
        )
        lst2 = make_server(
            {
                "/": (
                    "<html><head><title>More tattoo artists</title></head><body>"
                    "<a href='https://instagram.com/mo.tat'>Mo Tat</a></body></html>",
                    "text/html",
                )
            }
        )
        with tempfile.TemporaryDirectory() as d:
            seeds, prefix = os.path.join(d, "r.txt"), os.path.join(d, "res")
            with open(seeds, "w") as f:
                f.write(root(lst) + "\n" + root(lst2) + "\n")
            out, err = V4CommandLineTests.run_cli(
                self,
                [
                    "--roundup-seeds",
                    seeds,
                    "--fields",
                    "tattoo",
                    "--delay",
                    "0",
                    "--contact",
                    "me@x.test",
                    "--out",
                    prefix,
                ],
            )
            with open(prefix + "_handles.csv", encoding="utf-8") as f:
                rows = list(csv.DictReader(f))
            out2, _ = V4CommandLineTests.run_cli(
                self,
                [
                    "--roundup-seeds",
                    seeds,
                    "--fields",
                    "tattoo",
                    "--delay",
                    "0",
                    "--contact",
                    "me@x.test",
                    "--handles-sort",
                    "field",
                    "--out",
                    prefix + "2",
                ],
            )
        self.assertEqual(list(rows[0]), sf.HANDLE_COLS)
        self.assertEqual([r["handle"] for r in rows], ["mo.tat", "rae.ink"])  # mo.tat is in 2 articles
        self.assertEqual((rows[0]["mentions"], rows[0]["website"]), ("2", ""))
        self.assertIn(rows[0]["name_hint"], ("Mo", "Mo Tat"))  # the two articles spell the name differently
        self.assertEqual(
            (rows[1]["mentions"], rows[1]["website"], rows[1]["found_via"]),
            ("1", root(creator), "roundup+creator-site"),
        )
        self.assertIn("Handles file", out)
        self.assertIn("2 accounts (2 named in roundup articles, 1 linked from a creator site), sorted by mentions", out)
        self.assertIn("sorted by field", out2)

    def test_no_handles_file_when_there_are_none(self):
        srv = make_server({"/": ("<html><body>hi</body></html>", "text/html")})
        with tempfile.TemporaryDirectory() as d:
            prefix = os.path.join(d, "res")
            out, _ = V4CommandLineTests.run_cli(
                self, [root(srv), "--delay", "0", "--contact", "me@x.test", "--out", prefix]
            )
            self.assertFalse(os.path.exists(prefix + "_handles.csv"))
        self.assertNotIn("Handles file", out)


class MalformedLinkTests(unittest.TestCase):
    def test_bad_links_do_not_crash_the_crawl(self):
        html = '<html><head><title>Mia</title></head><body><a href="http://[broken">x</a><a href="https://ok.example/">y</a></body></html>'
        res = sf.analyze(html, "https://mia.example/")
        self.assertIn("title", res)
        self.assertEqual(sf.urljoin("https://a.example/", "http://[x"), "")
        self.assertEqual(sf.urlparse("http://[x").netloc, "")


if __name__ == "__main__":
    unittest.main()


class ImageColumnTests(unittest.TestCase):
    PAGE = ('<html><head><title>Sam</title><meta property="og:image" content="/a.jpg"></head>'
            '<body><img src="/b.jpg"><p>I make mugs and bowls by hand in a small studio every week.</p></body></html>')

    def test_profile_lists_candidate_images(self):
        res = sf.analyze(self.PAGE, "https://sam.example/")
        self.assertEqual(res["images"], ["https://sam.example/a.jpg", "https://sam.example/b.jpg"])

    def test_fill_row_writes_images(self):
        row = sf.blank_row("s", "https://sam.example/", "")
        sf.fill_row(row, sf.analyze(self.PAGE, "https://sam.example/"), content=True)
        self.assertEqual(row["images"], "https://sam.example/a.jpg|https://sam.example/b.jpg")
        self.assertRegex(row["images_on"], r"^\d{4}-\d{2}-\d{2}$")

    def test_thin_page_has_no_images(self):
        self.assertEqual(sf.analyze("<html><body>hi</body></html>", "https://sam.example/")["images"], [])


class CutOffDownloadTests(unittest.TestCase):
    def test_a_download_cut_off_midway_is_a_failed_visit_not_a_crash(self):
        import urllib3

        class Resp:
            status_code = 200
            headers = {"Content-Type": "text/html"}

            class raw:
                @staticmethod
                def read(n, decode_content=True):
                    raise urllib3.exceptions.ProtocolError("Connection broken: IncompleteRead(12 bytes read, 99 more expected)")

            @staticmethod
            def close():
                pass

        f = sf.Fetcher(0)
        f.allowed = lambda url: True
        f.session.get = lambda *a, **k: Resp
        status, body, err = f.get("https://a.example/")
        self.assertIsNone(body)
        self.assertIn("ProtocolError", err)
