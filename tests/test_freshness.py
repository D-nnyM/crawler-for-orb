import unittest
from datetime import date

from freshness import newest_signal, page_language

TODAY = date(2026, 11, 28)


class NewestSignalTests(unittest.TestCase):
    def test_copyright_range_takes_the_later_year(self):
        d, label = newest_signal("<footer>© 2015-2023 Mia Pottery</footer>", None, TODAY)
        self.assertEqual((d.year, label), (2023, "copyright"))

    def test_dated_post_beats_older_copyright(self):
        html = '<footer>&copy; 2012</footer><time datetime="2025-03-02">March</time>'
        d, label = newest_signal(html, None, TODAY)
        self.assertEqual((d.isoformat(), label), ("2025-03-02", "time"))

    def test_future_dates_are_ignored(self):
        d, _ = newest_signal('<time datetime="2031-01-01"></time>', None, TODAY)
        self.assertIsNone(d)

    def test_future_copyright_year_ignored(self):
        self.assertEqual(newest_signal("<footer>© 2031 Someone</footer>", None, TODAY), (None, ""))

    def test_year_before_1995_ignored(self):
        self.assertEqual(newest_signal("<footer>© 1994 Someone</footer>", None, TODAY), (None, ""))
        self.assertEqual(newest_signal('<time datetime="1994-05-01"></time>', None, TODAY), (None, ""))

    def test_no_signal_is_unknown(self):
        self.assertEqual(newest_signal("<p>hello</p>", None, TODAY), (None, ""))

    def test_last_modified_header(self):
        d, label = newest_signal("", "Tue, 03 May 2022 10:00:00 GMT", TODAY)
        self.assertEqual((d.year, label), (2022, "last-modified"))


class PageLanguageTests(unittest.TestCase):
    def test_primary_subtag_lowercased(self):
        self.assertEqual(page_language('<html lang="de-AT"><head>'), "de")
        self.assertEqual(page_language("<HTML LANG='EN'>"), "en")

    def test_missing(self):
        self.assertEqual(page_language("<html><body>hi</body></html>"), "")


if __name__ == "__main__":
    unittest.main()
