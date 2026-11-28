import csv
import io
import json
import os
import tempfile
import unittest
from datetime import date
from pathlib import Path

import numpy as np
from PIL import Image

import looks_job as lj

TODAY = date(2026, 11, 28)
NAMES = ["Gothic", "Pixel art", "Zine"]


def site(url, *images):
    return {"url": url, "name": url, "host": url.split("/")[2], "images": list(images)}


class StubModel:
    """Image 'pixels' are the vector itself; logo probability is the 3rd component."""

    def embed_images(self, imgs):
        arr = np.array(imgs, dtype="float32")
        return arr[:, :2] / np.linalg.norm(arr[:, :2], axis=1, keepdims=True), arr[:, 2]

    def embed_text(self, prompts):
        return np.array([[1.0, 0.0], [0.0, 1.0], [-0.7071, -0.7071]], dtype="float32")[: len(prompts)]


def fetch_from(table):
    def fetch(url):
        return (table[url], "ok") if url in table else (None, "http-404")
    return fetch


def build(sites, table, **kw):
    return lj.build_looks(sites, fetch_from(table), StubModel(), NAMES, TODAY, k=kw.pop("k", 2), **kw)


def many(n, tag, vec, logo=0.0):
    return {f"https://{tag}{i}.example/p.jpg": [vec[0], vec[1], logo] for i in range(n)}


class BuildLooksTests(unittest.TestCase):
    def blobs(self):
        table, sites = {}, []
        for tag, vec in (("g", [1.0, 0.02]), ("p", [0.02, 1.0])):
            for i in range(12):
                u = f"https://{tag}{i}.example/p.jpg"
                table[u] = [vec[0], vec[1] + i * 0.001, 0.0]
                sites.append(site(f"https://{tag}{i}.example/", u))
        return sites, table

    def test_site_with_only_logo_images_has_no_look(self):
        sites, table = self.blobs()
        sites.append(site("https://logo.example/", "https://logo.example/l.png"))
        table["https://logo.example/l.png"] = [1.0, 0.0, 0.9]
        out = build(sites, table)
        self.assertNotIn("https://logo.example/", out["sites"])

    def test_site_vector_ignores_logo_images(self):
        sites, table = self.blobs()
        sites.append(site("https://mix.example/", "https://mix.example/a.png", "https://mix.example/b.png"))
        table["https://mix.example/a.png"] = [1.0, 0.0, 0.0]
        table["https://mix.example/b.png"] = [0.0, 1.0, 0.9]
        out = build(sites, table)
        self.assertEqual(out["sites"]["https://mix.example/"]["n_images"], 1)

    def test_shared_image_url_is_ignored(self):
        sites, table = self.blobs()
        shared = "https://cdn.example/default.jpg"
        table[shared] = [1.0, 0.0, 0.0]
        sites += [site(f"https://s{i}.example/", shared) for i in range(3)]
        out = build(sites, table)
        for i in range(3):
            self.assertNotIn(f"https://s{i}.example/", out["sites"])

    def test_site_without_images_or_with_failed_images_is_absent(self):
        sites, table = self.blobs()
        sites += [site("https://none.example/"), site("https://dead.example/", "https://dead.example/x.jpg")]
        out = build(sites, table)
        self.assertNotIn("https://none.example/", out["sites"])
        self.assertNotIn("https://dead.example/", out["sites"])

    def test_group_named_only_when_confident(self):
        sites, table = self.blobs()
        out = build(sites, table)
        named = {g["name"] for g in out["groups"]}
        self.assertIn("Gothic", named)
        self.assertIn("Pixel art", named)
        # a diagonal blob is equally close to two styles: no confident name, so it stays "Look group N"
        table2 = {f"https://d{i}.example/p.jpg": [1.0, 1.0, 0.0] for i in range(12)}
        sites2 = [site(f"https://d{i}.example/", f"https://d{i}.example/p.jpg") for i in range(12)]
        out2 = build(sites2, table2, k=1)
        self.assertEqual([g["name"] for g in out2["groups"]], [None])

    def test_stats_coverage(self):
        sites, table = self.blobs()
        sites.append(site("https://none.example/"))
        out = build(sites, table)
        st = out["stats"]
        self.assertEqual(st["sites"], 25)
        self.assertEqual(st["with_look"], 24)
        self.assertAlmostEqual(st["coverage"], 24 / 25, places=3)

    def test_deterministic(self):
        sites, table = self.blobs()
        a, b = build(sites, table), build(sites, table)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))


class FakeSession:
    def __init__(self, body, status=200):
        self.body, self.status = body, status

    def get(self, url, timeout=None, stream=False):
        body, status = self.body, self.status

        class R:
            status_code = status

            class raw:
                @staticmethod
                def read(n, decode_content=True):
                    return body[:n]

            @staticmethod
            def close():
                pass

        return R


class FakeFetcher:
    def __init__(self, body, allowed=True, status=200):
        self.session, self._allowed = FakeSession(body, status), allowed

    def allowed(self, url):
        return self._allowed

    def wait(self, netloc):
        pass


def png(w, h):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), "white").save(buf, "PNG")
    return buf.getvalue()


class FetchImageTests(unittest.TestCase):
    def test_ok_image_is_shrunk(self):
        im, why = lj.fetch_image(FakeFetcher(png(1200, 900)), "https://a.example/x.png")
        self.assertEqual(why, "ok")
        self.assertLessEqual(max(im.size), lj.MAX_SIDE)

    def test_rejects_non_images(self):
        im, why = lj.fetch_image(FakeFetcher(b"<html>nope</html>"), "https://a.example/x.png")
        self.assertIsNone(im)
        self.assertEqual(why, "UnidentifiedImageError")

    def test_rejects_huge_images(self):
        im, why = lj.fetch_image(FakeFetcher(png(8000, 6000)), "https://a.example/x.png")
        self.assertEqual((im, why), (None, "too-big"))

    def test_rejects_tiny_and_http_errors(self):
        self.assertEqual(lj.fetch_image(FakeFetcher(png(40, 40)), "https://a.example/x.png")[1], "tiny")
        self.assertEqual(lj.fetch_image(FakeFetcher(b"", status=404), "https://a.example/x.png")[1], "http-404")

    def test_honours_robots(self):
        self.assertEqual(lj.fetch_image(FakeFetcher(png(500, 500), allowed=False), "https://a.example/x.png"), (None, "robots"))


class MainTests(unittest.TestCase):
    def test_fake_run_writes_files(self):
        cwd = os.getcwd()
        with tempfile.TemporaryDirectory() as d:
            os.chdir(d)
            try:
                Path("data/master").mkdir(parents=True)
                with open("data/master/sites.csv", "w", newline="", encoding="utf-8") as f:
                    w = csv.DictWriter(f, fieldnames=["kind", "url", "title", "host", "fetched", "error", "images"])
                    w.writeheader()
                    for i in range(60):
                        w.writerow({"kind": "seed-site", "url": f"https://s{i}.example/", "title": f"S{i}", "host": f"s{i}.example",
                                    "fetched": "True", "error": "", "images": f"https://s{i}.example/a.jpg|https://s{i}.example/b.jpg"})
                    w.writerow({"kind": "seed-site", "url": "https://bare.example/", "title": "B", "host": "bare.example",
                                "fetched": "True", "error": "", "images": ""})
                self.assertEqual(lj.main(["--contact", "x@y.z", "--fake"]), 0)
                data = json.loads(Path("data/looks/looks.json").read_text(encoding="utf-8"))
                self.assertEqual(data["stats"]["sites"], 61)
                self.assertEqual(data["stats"]["with_look"], 60)
                self.assertTrue(Path("data/looks/vectors.npz").exists())
                self.assertTrue(Path("data/looks/images.npz").exists())
                before = Path("data/looks/looks.json").read_text(encoding="utf-8")
                self.assertEqual(lj.main(["--contact", "x@y.z", "--rebuild"]), 0)  # no network, no model
                after = json.loads(Path("data/looks/looks.json").read_text(encoding="utf-8"))
                self.assertEqual(after["stats"]["with_look"], 60)
                self.assertEqual(json.loads(before)["groups"], after["groups"])
            finally:
                os.chdir(cwd)


if __name__ == "__main__":
    unittest.main()
