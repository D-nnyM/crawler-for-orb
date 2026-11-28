import csv
import tempfile
import unittest
from datetime import date
from pathlib import Path

import backfill_profiles as bp

TODAY = date(2026, 11, 28)
PAGE = """<html lang="fr"><head><title>Gothic ceramics</title></head><body><footer>&copy; 2024 Sam</footer>
<p>I make mugs and bowls by hand in a small studio, then fire them in a gas kiln every month.</p></body></html>"""


def row(url, **kw):
    base = {"kind": "seed-site", "url": url, "fetched": "True", "error": "", "profiled_on": "", "images": "", "images_on": "", "host": url.split("/")[2],
            "styles": "", "moods": "", "style_evidence": "", "lang": "", "last_active": ""}
    base.update(kw)
    return base


class StubFetcher:
    def __init__(self, pages):
        self.pages, self.calls = pages, []

    def get(self, url, **_):
        self.calls.append(url)
        page = self.pages.get(url)
        return (200, page, None) if page else (None, None, "request failed: ConnectionError")


class BackfillTests(unittest.TestCase):
    def test_pick_skips_profiled_rows(self):
        rows = [row("https://a.example/"), row("https://b.example/", profiled_on="2026-11-01", images_on="2026-11-01"),
                row("https://c.example/", error="HTTP 404", fetched="False"), row("https://d.example/", kind="shop-link")]
        self.assertEqual([r["url"] for r in bp.pick_unprofiled(rows, 10)], ["https://a.example/"])

    def test_pick_limits_per_host(self):
        rows = [row(f"https://same.example/{i}") for i in range(8)] + [row("https://other.example/")]
        picked = bp.pick_unprofiled(rows, 100, per_host=3)
        self.assertEqual(len([r for r in picked if "same" in r["url"]]), 3)
        self.assertEqual(picked[1]["url"], "https://other.example/")  # hosts are interleaved

    def test_run_fills_columns_and_marks_profiled(self):
        rows = [row("https://a.example/")]
        bp.run(rows, StubFetcher({"https://a.example/": PAGE}), limit=10, workers=2, budget_s=30, today=TODAY)
        self.assertEqual(rows[0]["styles"], "Gothic")
        self.assertEqual(rows[0]["lang"], "fr")
        self.assertTrue(rows[0]["last_active"].startswith("2024"))
        self.assertEqual(rows[0]["profiled_on"], "2026-11-28")

    def test_failed_visit_sets_error_and_profiled_on(self):
        rows = [row("https://gone.example/")]
        bp.run(rows, StubFetcher({}), limit=10, workers=2, budget_s=30, today=TODAY)
        self.assertIn("request failed", rows[0]["error"])
        self.assertEqual(rows[0]["profiled_on"], "2026-11-28")

    def test_second_run_visits_nothing(self):
        rows = [row("https://a.example/")]
        bp.run(rows, StubFetcher({"https://a.example/": PAGE}), limit=10, workers=2, budget_s=30, today=TODAY)
        again = StubFetcher({"https://a.example/": PAGE})
        bp.run(rows, again, limit=10, workers=2, budget_s=30, today=TODAY)
        self.assertEqual(again.calls, [])

    def test_refusals_are_not_marked_dead(self):
        class Refuses(StubFetcher):
            def get(self, url, **_):
                return 429, None, "HTTP 429"
        rows = [row("https://a.example/")]
        bp.run(rows, Refuses({}), limit=10, workers=1, budget_s=30, today=TODAY)
        self.assertEqual(rows[0]["error"], "")  # rate limited or forbidden: alive, just not readable now
        self.assertEqual(rows[0]["profiled_on"], "2026-11-28")

    def test_robots_block_is_not_marked_dead(self):
        class Blocked(StubFetcher):
            def get(self, url, **_):
                return None, None, "blocked by robots.txt (or robots.txt unreachable)"
        rows = [row("https://a.example/")]
        bp.run(rows, Blocked({}), limit=10, workers=1, budget_s=30, today=TODAY)
        self.assertEqual(rows[0]["error"], "")
        self.assertEqual(rows[0]["profiled_on"], "2026-11-28")

    def test_file_round_trip_adds_columns(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sites.csv"
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["kind", "url", "fetched", "error", "host"])
                w.writeheader()
                w.writerow({"kind": "seed-site", "url": "https://a.example/", "fetched": "True", "error": "", "host": "a.example"})
            rows, cols = bp.read_sites(path)
            bp.run(rows, StubFetcher({"https://a.example/": PAGE}), limit=10, workers=1, budget_s=30, today=TODAY)
            bp.write_sites(path, rows, cols)
            with open(path, encoding="utf-8") as f:
                out = list(csv.DictReader(f))
            self.assertEqual(out[0]["styles"], "Gothic")
            self.assertIn("profiled_on", out[0])

    def test_pick_includes_rows_missing_images(self):
        rows = [row("https://a.example/", profiled_on="2026-11-01")]
        self.assertEqual([r["url"] for r in bp.pick_unprofiled(rows, 10)], ["https://a.example/"])

    def test_run_fills_images(self):
        page = PAGE.replace("<body>", '<body><img src="/pot.jpg">')
        rows = [row("https://a.example/")]
        bp.run(rows, StubFetcher({"https://a.example/": page}), limit=10, workers=1, budget_s=30, today=TODAY)
        self.assertEqual(rows[0]["images"], "https://a.example/pot.jpg")
        self.assertEqual(rows[0]["images_on"], "2026-11-28")

    def test_refusal_still_marks_images_on(self):
        class Blocked(StubFetcher):
            def get(self, url, **_):
                return None, None, "blocked by robots.txt (or robots.txt unreachable)"
        rows = [row("https://a.example/")]
        bp.run(rows, Blocked({}), limit=10, workers=1, budget_s=30, today=TODAY)
        self.assertEqual(rows[0]["images_on"], "2026-11-28")
        self.assertEqual(bp.pick_unprofiled(rows, 10), [])

    def test_file_round_trip_adds_image_columns(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "sites.csv"
            with open(path, "w", newline="", encoding="utf-8") as f:
                w = csv.DictWriter(f, fieldnames=["kind", "url", "fetched", "error", "host"])
                w.writeheader()
                w.writerow({"kind": "seed-site", "url": "https://a.example/", "fetched": "True", "error": "", "host": "a.example"})
            rows, cols = bp.read_sites(path)
            self.assertIn("images_on", cols)
            self.assertEqual(rows[0]["images"], "")


if __name__ == "__main__":
    unittest.main()
