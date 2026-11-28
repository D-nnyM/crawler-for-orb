"""Tests for run_incremental.py: appending to the master files without losing or duplicating anything."""

import csv
import os
import tempfile
import unittest
from unittest import mock

import run_incremental as ri


def write(path, cols, rows):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols, restval="")
        w.writeheader()
        w.writerows(rows)


def read(path):
    with open(path, encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f))


class AppendTests(unittest.TestCase):
    def test_append_skips_known_keys_and_keeps_old_rows(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.csv")
            write(p, ["url", "label"], [{"url": "https://a.example/", "label": "creator-site"}])
            n = ri.append_rows(
                p,
                [{"url": "https://a.example/x", "label": "changed"}, {"url": "https://b.example/", "label": "new"}],
                ["url", "label"],
                key=lambda r: ri.sf.site_key(r["url"]),
            )
            rows = read(p)
        self.assertEqual(n, 1)
        self.assertEqual([r["label"] for r in rows], ["creator-site", "new"])

    def test_header_grows_without_losing_old_values(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "m.csv")
            write(p, ["url"], [{"url": "https://a.example/"}])
            ri.append_rows(p, [{"url": "https://b.example/", "extra": "1"}], ["url", "extra"])
            rows = read(p)
        self.assertEqual([r["url"] for r in rows], ["https://a.example/", "https://b.example/"])
        self.assertEqual([r["extra"] for r in rows], ["", "1"])


class RotationTests(unittest.TestCase):
    def test_pick_rotates_and_eventually_covers_everything(self):
        items = list("abcdef")
        seen = set()
        for day in range(3):
            chunk = ri.pick(items, 2, day)
            self.assertEqual(len(chunk), 2)
            seen |= set(chunk)
        self.assertEqual(seen, set(items))
        self.assertNotEqual(ri.pick(items, 2, 0), ri.pick(items, 2, 1))

    def test_pick_returns_all_when_n_is_large(self):
        self.assertEqual(ri.pick(["a", "b"], 5, 7), ["a", "b"])

    def test_wider_discovery_rotates_instances_tags_and_queries(self):
        cfg = dict(ri.DEFAULT_CONFIG, mastodon_instances=["a.example", "b.example", "c.example"], instances_per_run=2,
                   osm=["shop=tattoo", "craft=pottery", "shop=art"], osm_tags_per_run=1,
                   marginalia_queries=["x", "y", "z"], marginalia_per_run=2)  # fmt: skip
        one, two = ri.crawler_args(cfg, "me@example.com", "out", 0), ri.crawler_args(cfg, "me@example.com", "out", 1)
        self.assertEqual(one[one.index("--mastodon-instances") + 1], "a.example,b.example")
        self.assertNotEqual(one[one.index("--osm") + 1], two[two.index("--osm") + 1])
        self.assertEqual(one.count("--marginalia-query"), 2)

    def test_crawler_args_use_known_and_frontier(self):
        a = ri.crawler_args(ri.DEFAULT_CONFIG, "me@example.com", "out", 3)
        self.assertEqual(a[a.index("--known") + 1], ri.MASTER)
        self.assertEqual(a[a.index("--frontier") + 1], ri.FRONTIER)
        self.assertEqual(a[a.index("--contact") + 1], "me@example.com")


class FoldInTests(unittest.TestCase):
    def test_fold_in_adds_new_sites_skipped_links_and_handles_once(self):
        with tempfile.TemporaryDirectory() as d:
            paths = {
                "MASTER": os.path.join(d, "m", "sites.csv"),
                "SKIPPED": os.path.join(d, "m", "skipped.csv"),
                "HANDLES": os.path.join(d, "m", "handles.csv"),
            }
            out = os.path.join(d, "run")
            write(
                out + ".csv",
                ["kind", "url", "label"],
                [{"kind": "seed-site", "url": "https://a.example/", "label": "creator-site"}],
            )
            write(
                out + "_skipped.csv",
                ["url", "reason", "via"],
                [{"url": "https://etsy.com/x", "reason": "marketplace", "via": "t"}],
            )
            write(out + "_handles.csv", ["platform", "handle"], [{"platform": "instagram", "handle": "Abc"}])
            with mock.patch.multiple(ri, **paths):
                first = ri.fold_in(out)
                second = ri.fold_in(out)
                sites, skipped, handles = read(paths["MASTER"]), read(paths["SKIPPED"]), read(paths["HANDLES"])
        self.assertEqual(first, {"sites": 1, "skipped": 1, "handles": 1})
        self.assertEqual(second["skipped"] + second["handles"], 0)
        self.assertEqual((len(sites), len(skipped), len(handles)), (1, 1, 1))


class LimitTests(unittest.TestCase):
    def test_sites_left_counts_readable_sites_against_the_cap(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m", "sites.csv")
            write(
                m,
                ["kind", "url", "label"],
                [{"kind": "seed-site", "url": f"https://s{i}.example/", "label": "creator-site"} for i in range(3)]
                + [{"kind": "seed-site", "url": "https://bad.example/", "label": "seed-error"}],
            )
            with mock.patch.object(ri, "MASTER", m), mock.patch.object(ri.rq, "MASTER", m):
                self.assertEqual(ri.sites_left({"max_total_sites": 10}), 7)
                self.assertIsNone(ri.sites_left({"max_total_sites": 0}))

    def test_main_does_nothing_once_the_limit_is_reached_and_caps_the_run_otherwise(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m", "sites.csv")
            write(
                m,
                ["kind", "url", "label"],
                [{"kind": "seed-site", "url": f"https://s{i}.example/", "label": "creator-site"} for i in range(5)],
            )
            cfg = os.path.join(d, "cfg.json")
            with open(cfg, "w", encoding="utf-8") as f:
                f.write('{"max_total_sites": 5}')
            with (
                mock.patch.object(ri, "MASTER", m),
                mock.patch.object(ri.rq, "MASTER", m),
                mock.patch.object(ri.sf, "main") as crawler,
            ):
                self.assertEqual(ri.main(["--contact", "me@example.com", "--config", cfg, "--no-build"]), 0)
                crawler.assert_not_called()
                with open(cfg, "w", encoding="utf-8") as f:
                    f.write('{"max_total_sites": 8, "max_pages": 250, "max_start": 120}')
                crawler.side_effect = lambda argv: 0
                with mock.patch.object(ri, "fold_in", return_value={"sites": 0, "skipped": 0, "handles": 0}):
                    ri.main(["--contact", "me@example.com", "--config", cfg, "--no-build"])
                argv = crawler.call_args.args[0]
                self.assertEqual(argv[argv.index("--max-pages") + 1], "3")  # only 3 more sites fit under the cap

    def test_limit_check_prints_open_or_closed(self):
        import contextlib
        import io

        outs = []
        with tempfile.TemporaryDirectory() as d, mock.patch.object(ri.rq, "pages_in_master", lambda *a: 1):
            cfg = os.path.join(d, "cfg.json")
            for cap in (1, 2):
                with open(cfg, "w", encoding="utf-8") as f:
                    f.write(f'{{"max_total_sites": {cap}}}')
                buf = io.StringIO()
                with contextlib.redirect_stdout(buf):
                    ri.rq.main(["--limit-check", cfg])
                outs.append(buf.getvalue().strip())
        self.assertEqual(outs, ["open=false", "open=true"])


class MainTests(unittest.TestCase):
    def test_main_runs_the_crawler_with_known_memory_and_folds_the_result_in(self):
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            self.addCleanup(os.chdir, cwd)

            def fake_crawler(argv):
                out = argv[argv.index("--out") + 1]
                write(
                    out + ".csv",
                    ["kind", "url", "label"],
                    [{"kind": "seed-site", "url": "https://n.example/", "label": "creator-site"}],
                )
                return 0

            with mock.patch.object(ri.sf, "main", side_effect=fake_crawler) as m:
                self.assertEqual(ri.main(["--contact", "me@example.com", "--no-build", "--day", "1"]), 0)
            self.assertIn("--known", m.call_args.args[0])
            self.assertEqual(len(read(ri.MASTER)), 1)

    def test_main_requires_a_contact(self):
        with mock.patch.dict(os.environ, {}, clear=True), self.assertRaises(SystemExit):
            ri.main(["--no-build"])


if __name__ == "__main__":
    unittest.main()
