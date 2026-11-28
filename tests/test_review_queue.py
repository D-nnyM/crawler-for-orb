"""Tests for review_queue.py: when a review is due and which sites go into the batch."""

import csv
import json
import os
import tempfile
import unittest

import review_queue as rq

COLS = ["kind", "label", "url", "title", "description", "text_sample", "fields"]


def write(path, cols, rows):
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, cols, restval="")
        w.writeheader()
        w.writerows(rows)


def site(url, label="creator-site", **kw):
    return {"kind": "seed-site", "label": label, "url": url, **kw}


class QueueTests(unittest.TestCase):
    def test_due_after_the_threshold_and_not_counting_errors_or_duplicates(self):
        with tempfile.TemporaryDirectory() as d:
            m, st = os.path.join(d, "m.csv"), os.path.join(d, "state.json")
            rows = [site(f"https://s{i}.example/") for i in range(5)]
            rows += [site("https://www.s0.example/x"), site("https://bad.example/", label="seed-error")]
            write(m, COLS, rows)
            self.assertEqual(
                rq.status(m, st, every=5), {"pages": 5, "reviewed_at": 0, "new": 5, "every": 5, "due": True}
            )
            with open(st, "w", encoding="utf-8") as f:
                json.dump({"pages": 3}, f)
            self.assertFalse(rq.status(m, st, every=5)["due"])

    def test_batch_has_unclassified_sites_and_creators_without_a_genre(self):
        with tempfile.TemporaryDirectory() as d:
            m, rv, gn = (os.path.join(d, n) for n in ("m.csv", "r.csv", "g.csv"))
            write(
                m,
                COLS,
                [
                    site("https://thin.example/", label="thin-page", title="T"),
                    site("https://done.example/", label="thin-page"),
                    site("https://maker.example/"),
                    site("https://labelled.example/"),
                ],
            )
            write(rv, ["host", "category"], [{"host": "done.example", "category": "service"}])
            write(gn, ["host", "genre"], [{"host": "labelled.example", "genre": "painting"}])
            need_cat, need_genre = rq.batch(m, rv, gn)
        self.assertEqual([x["host"] for x in need_cat], ["thin.example"])
        self.assertEqual([x["host"] for x in need_genre], ["maker.example"])

    def test_export_writes_chunks(self):
        with tempfile.TemporaryDirectory() as d:
            m = os.path.join(d, "m.csv")
            write(m, COLS, [site(f"https://t{i}.example/", label="thin-page") for i in range(rq.CHUNK + 1)])
            a, b, files = rq.export(
                os.path.join(d, "out"),
                master=m,
                reviews=os.path.join(d, "none.csv"),
                genres=os.path.join(d, "none2.csv"),
            )
        self.assertEqual((a, b, len(files)), (rq.CHUNK + 1, 0, 2))


if __name__ == "__main__":
    unittest.main()
