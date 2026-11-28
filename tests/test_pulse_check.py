import tempfile
import unittest
from datetime import date
from pathlib import Path

import pulse_check as pc

TODAY = date(2026, 11, 28)


class SignalTests(unittest.TestCase):
    def test_copyright_range_takes_the_later_year(self):
        d, label = pc.newest_signal("<footer>© 2015-2023 Mia Pottery</footer>", None, TODAY)
        self.assertEqual((d.year, label), (2023, "copyright"))

    def test_dated_post_beats_older_copyright(self):
        html = '<footer>&copy; 2012</footer><time datetime="2025-03-02">March</time>'
        d, label = pc.newest_signal(html, None, TODAY)
        self.assertEqual((d.isoformat(), label), ("2025-03-02", "time"))

    def test_future_dates_are_ignored(self):
        d, _ = pc.newest_signal('<time datetime="2031-01-01"></time>', None, TODAY)
        self.assertIsNone(d)

    def test_no_signal_is_unknown(self):
        self.assertEqual(pc.newest_signal("<p>hello</p>", None, TODAY), (None, ""))

    def test_last_modified_header(self):
        d, label = pc.newest_signal("", "Tue, 03 May 2022 10:00:00 GMT", TODAY)
        self.assertEqual((d.year, label), (2022, "last-modified"))


class AnalyzeTests(unittest.TestCase):
    def page(self, body, **kw):
        args = dict(html=body, headers={}, final_url="https://mia.example/", original_url="http://mia.example/",
                    listed_text="Mia Pottery handmade ceramics studio", today=TODAY)
        args.update(kw)
        return pc.analyze(**args)

    def test_alive_and_similar(self):
        r = self.page("<title>Mia Pottery</title><meta name='description' content='Handmade ceramics'>"
                      "<footer>© 2025</footer>")
        self.assertEqual(r["state"], "alive")
        self.assertGreater(r["similarity"], 50)
        self.assertEqual(r["last_active"][:4], "2025")

    def test_parked_page_fails(self):
        r = self.page("<h1>This domain is for sale</h1>")
        self.assertEqual((r["state"], r["reason"]), ("failing", "parked"))

    def test_moved_to_unrelated_domain_with_no_overlap_fails(self):
        r = self.page("<title>Best Cheap Pills</title>" + "<p>" + "welcome visit our shop and read the latest news " * 3 + "</p>", final_url="https://spam.example/")
        self.assertEqual((r["state"], r["reason"]), ("failing", "moved"))

    def test_moved_but_still_the_same_site_is_alive(self):
        r = self.page("<title>Mia Pottery studio</title>" + "<p>" + "welcome visit our shop and read the latest news " * 3 + "</p>", final_url="https://miapottery.example/")
        self.assertEqual(r["state"], "alive")

    def test_old_web_flags(self):
        r = self.page("<marquee>hi</marquee><embed src=a.swf>")
        self.assertIn("marquee", r["flags"])
        self.assertIn("flash", r["flags"])


class SettleTests(unittest.TestCase):
    def test_one_failure_is_not_dead(self):
        r = pc.settle({"state": "failing", "reason": "x"}, None, TODAY)
        self.assertEqual((r["state"], r["fails"]), ("failing", 1))

    def test_two_failures_a_few_days_apart_is_dead(self):
        prev = {"fails": "1", "first_fail": "2026-11-20"}
        self.assertEqual(pc.settle({"state": "failing"}, prev, TODAY)["state"], "dead")

    def test_two_failures_on_the_same_day_is_not_dead(self):
        prev = {"fails": "1", "first_fail": TODAY.isoformat()}
        self.assertEqual(pc.settle({"state": "failing"}, prev, TODAY)["state"], "failing")

    def test_recovery_clears_history(self):
        prev = {"fails": "1", "first_fail": "2026-11-20"}
        r = pc.settle({"state": "alive"}, prev, TODAY)
        self.assertEqual((r["fails"], r["first_fail"]), (0, ""))


class BatchAndShardTests(unittest.TestCase):
    def rows(self):
        return [{"url": f"http://{h}/p{i}", "kind": k, "title": "t", "desc": "d"}
                for h, k in (("a.example", "i"), ("b.example", "i"), ("big.example", "i"), ("org.example", "o"))
                for i in range(4)]

    def test_per_host_cap_and_priority(self):
        batch = pc.pick_batch(self.rows(), {}, TODAY, limit=100, per_host=2)
        hosts = [r["url"].split("/")[2] for r in batch]
        self.assertTrue(all(hosts.count(h) <= 2 for h in set(hosts)))
        self.assertEqual({hosts[0], hosts[1], hosts[2]}, {"a.example", "b.example", "big.example"})  # independent first
        self.assertEqual(hosts[-1], "org.example")

    def test_kinds_filter(self):
        batch = pc.pick_batch(self.rows(), {}, TODAY, limit=100, per_host=9, kinds="o")
        self.assertTrue(batch and all(r["kind"] == "o" for r in batch))

    def test_dead_and_fresh_checks_are_skipped(self):
        rows = self.rows()
        pulse = {rows[0]["url"]: {"state": "dead", "checked": "2026-10-01"},
                 rows[1]["url"]: {"state": "alive", "checked": TODAY.isoformat()}}
        urls = {r["url"] for r in pc.pick_batch(rows, pulse, TODAY, limit=100, per_host=9)}
        self.assertNotIn(rows[0]["url"], urls)
        self.assertNotIn(rows[1]["url"], urls)

    def test_shard_round_trip_newest_wins(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            pc.write_shard(folder, [{"url": "http://a/", "state": "failing", "fails": 1}], date(2026, 11, 1))
            pc.write_shard(folder, [{"url": "http://a/", "state": "alive", "fails": 0}], date(2026, 11, 20))
            self.assertEqual(pc.read_pulse(folder)["http://a/"]["state"], "alive")


if __name__ == "__main__":
    unittest.main()
