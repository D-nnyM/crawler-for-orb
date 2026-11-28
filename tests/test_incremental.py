"""Tests for the 'categorize, don't discard' and 'remember earlier runs' features of shop_finder.py."""

import contextlib
import io
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import shop_finder as sf

from .test_shop_finder import make_server, read_csv, root

PAGE = "<html><head><title>{t}</title></head><body><p>I make pottery by hand.</p></body></html>"


def run(argv):
    out, err = io.StringIO(), io.StringIO()
    with mock.patch.object(sys, "argv", ["shop_finder.py"] + argv):
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            sf.main()
    return out.getvalue(), err.getvalue()


class SkippedLinkTests(unittest.TestCase):
    def test_reasons_for_set_aside_links(self):
        cases = {
            "https://www.etsy.com/shop/x": "marketplace",
            "https://www.walmart.com/": "big brand or chain",
            "https://stores.somechain.com/": "store locator",
            "https://github.com/x": "big platform or tool",
            "https://someone.bsky.social/": "bluesky profile",
            "https://www.instagram.com/rae/": "social profile",
        }
        for url, reason in cases.items():
            self.assertEqual(sf.discovery_check(url), (None, reason), url)
        self.assertEqual(sf.discovery_check("http://not a url"), (None, ""))  # broken links are not worth recording
        site, why = sf.discovery_check("https://small-studio.example/about")
        self.assertEqual((site, why), ("https://small-studio.example/", ""))

    def test_clean_discovered_still_returns_none_or_site(self):
        self.assertIsNone(sf.clean_discovered("https://www.etsy.com/shop/x"))
        self.assertEqual(sf.clean_discovered("https://small-studio.example/a"), "https://small-studio.example/")

    def test_note_skip_records_once_and_ignores_handles_and_blanks(self):
        skipped = {}
        sf.note_skip(skipped, "https://www.etsy.com/shop/x", "marketplace", "feeds")
        sf.note_skip(skipped, "https://www.etsy.com/shop/x", "marketplace", "mastodon:a#b")
        sf.note_skip(skipped, "https://instagram.com/rae", "social profile", "feeds")
        sf.note_skip(skipped, "http://broken", "", "feeds")
        sf.note_skip(None, "https://www.etsy.com/shop/y", "marketplace", "feeds")  # no collector: fine
        self.assertEqual(
            list(skipped.values()), [{"url": "https://www.etsy.com/shop/x", "reason": "marketplace", "via": "feeds"}]
        )

    def test_skipped_file_is_written_and_summarised(self):
        site = make_server({"/": (PAGE.format(t="Pots"), "text/html")})
        with tempfile.TemporaryDirectory() as d:
            feed, prefix = os.path.join(d, "f.txt"), os.path.join(d, "res")
            Path(feed).write_text(
                f"{root(site)}\nhttps://www.etsy.com/shop/x\nhttps://www.walmart.com/\n", encoding="utf-8"
            )
            out, _ = run(["--feeds", feed, "--fields", "all", "--delay", "0", "--contact", "a@b.test", "--out", prefix])
            rows = read_csv(prefix + "_skipped.csv")
        self.assertEqual({r["reason"] for r in rows}, {"marketplace", "big brand or chain"})
        self.assertIn("2 discovered links were not visited", out)

    def test_osm_chains_are_remembered_not_lost(self):
        srv = make_server({})
        data = {"elements": [{"tags": {"website": "http://chain.example/", "brand": "Chain"}}]}
        from .test_shop_finder import make_dynamic_server

        srv = make_dynamic_server(lambda p, h: (200, json.dumps(data), "application/json"))
        skipped = {}
        out = sf.discover_osm(sf.Fetcher(0), ["shop=clothes"], ["US"], base=root(srv), skipped=skipped)
        self.assertEqual(out, [])
        (entry,) = skipped.values()
        self.assertEqual((entry["url"], entry["reason"]), ("http://chain.example/", "big brand or chain"))


class IncrementalTests(unittest.TestCase):
    def test_known_sites_are_not_visited_again(self):
        a, b = (
            make_server({"/": (PAGE.format(t="A"), "text/html")}),
            make_server({"/": (PAGE.format(t="B"), "text/html")}),
        )
        with tempfile.TemporaryDirectory() as d:
            feed, known, p1, p2 = (os.path.join(d, n) for n in ("f.txt", "k.csv", "r1", "r2"))
            Path(feed).write_text(f"{root(a)}\n", encoding="utf-8")
            run(["--feeds", feed, "--fields", "all", "--delay", "0", "--out", p1])
            Path(known).write_text(Path(p1 + ".csv").read_text(encoding="utf-8"), encoding="utf-8")
            Path(feed).write_text(f"{root(a)}\n{root(b)}\n", encoding="utf-8")
            _, err = run(["--feeds", feed, "--known", known, "--fields", "all", "--delay", "0", "--out", p2])
            rows = read_csv(p2 + ".csv")
        self.assertEqual([r["url"] for r in rows if r["kind"] == "seed-site"], [root(b)])
        self.assertIn("1 of 2 discovered sites were already known", err)

    def test_sites_dropped_by_max_start_wait_in_the_frontier(self):
        srvs = [make_server({"/": (PAGE.format(t=str(i)), "text/html")}) for i in range(4)]
        with tempfile.TemporaryDirectory() as d:
            feed, front, p1 = (os.path.join(d, n) for n in ("f.txt", "front.jsonl", "r1"))
            Path(feed).write_text("".join(f"{root(s)}\n" for s in srvs), encoding="utf-8")
            run(["--feeds", feed, "--fields", "all", "--delay", "0", "--max-start", "2", "--workers", "2",
                 "--frontier", front, "--out", p1])  # fmt: skip
            visited = {r["url"] for r in read_csv(p1 + ".csv") if r["kind"] == "seed-site"}
            waiting = {json.loads(line)["url"] for line in Path(front).read_text(encoding="utf-8").splitlines()}
        self.assertEqual(len(visited), 2)
        self.assertEqual(visited | waiting, {root(s) for s in srvs})
        self.assertFalse(visited & waiting)

    def test_read_known_uses_only_visited_sites_and_tolerates_a_missing_file(self):
        self.assertEqual(sf.read_known("/no/such/file.csv"), set())
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "k.csv")
            Path(p).write_text(
                "kind,url\nseed-site,https://a.example/x\nshop-link,https://shop.example/\n", encoding="utf-8"
            )
            self.assertEqual(sf.read_known(p), {sf.site_key("https://a.example/")})

    def test_frontier_round_trip_and_leftover_from_a_capped_run(self):
        pages = [make_server({"/": (PAGE.format(t=f"S{i}"), "text/html")}) for i in range(4)]
        with tempfile.TemporaryDirectory() as d:
            feed, front, p1, p2 = (os.path.join(d, n) for n in ("f.txt", "front.jsonl", "r1", "r2"))
            Path(feed).write_text("\n".join(root(s) for s in pages) + "\n", encoding="utf-8")
            run(
                [
                    "--feeds",
                    feed,
                    "--max-pages",
                    "2",
                    "--fields",
                    "all",
                    "--delay",
                    "0",
                    "--frontier",
                    front,
                    "--out",
                    p1,
                ]
            )
            left = [json.loads(line) for line in Path(front).read_text(encoding="utf-8").splitlines()]
            self.assertEqual(len(left), 2)  # 4 queued, 2 visited
            first = {r["url"] for r in read_csv(p1 + ".csv")}
            self.assertFalse(first & {d_["url"] for d_ in left})
            # the next run starts from the frontier alone, visits the rest and empties the file
            _, err = run(["--frontier", front, "--max-pages", "5", "--fields", "all", "--delay", "0", "--out", p2])
            second = {r["url"] for r in read_csv(p2 + ".csv") if r["kind"] == "seed-site"}
            self.assertEqual(second, {d_["url"] for d_ in left})
            self.assertEqual(Path(front).read_text(encoding="utf-8"), "")
        self.assertIn("2 sites carried over", err)

    def test_frontier_drops_known_and_duplicate_sites_and_bad_lines(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "front.jsonl")
            sf.write_frontier(
                p,
                [
                    {"url": "https://a.example/", "via": "v", "how": "blogroll"},
                    {"url": "https://a.example/x", "via": "v", "how": "x"},
                    {"url": "https://known.example/", "via": "v", "how": "x"},
                ],
                {sf.site_key("https://known.example/")},
            )
            with open(p, "a", encoding="utf-8") as f:
                f.write("not json\n")
            self.assertEqual(sf.read_frontier(p), [("https://a.example/", "v", "blogroll")])


if __name__ == "__main__":
    unittest.main()
