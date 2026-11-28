import gzip
import json
import tempfile
import unittest
from pathlib import Path

import curlie_import as ci


class ClassifyTests(unittest.TestCase):
    def test_arts_paths_in_scope(self):
        for path in ("Arts/Music/Bands_and_Artists", "Shopping/Clothing/Handmade", "Business/Arts_and_Entertainment",
                     "Regional/Europe/France/Arts_and_Entertainment/Galleries", "Kids_and_Teens/Arts/Crafts",
                     "World/Deutsch/Kultur/Musik/Bands", "World/Japanese/アート/絵画", "World/Russian/Искусство",
                     "Games/Video_Games/Adventure", "World/Japanese/ゲーム/アクション",
                     "Computers/Internet/Web_Design_and_Development/Designers/Freelance",
                     "Shopping/Entertainment/Recordings", "Business/Business_Services/Design/Graphic_Design"):
            self.assertIsNotNone(ci.classify_category(path), path)

    def test_commercial_services_out_of_scope(self):
        for path in ("Business/Accounting/Firms", "Business/Financial_Services", "Computers/Software",
                     "Adult/Arts", "Arts/Music/Legal_Issues", "Business/Business_Services/Web_Hosting", "Computers/Internet/Web_Design_and_Development/Designers/Full_Service", "Sports/Martial_Arts", "Games/Gambling/Casinos",
                     "Business/Textiles_and_Nonwovens/Fabrics"):
            self.assertIsNone(ci.classify_category(path), path)

    def test_language_and_shop_flags(self):
        path, lang, shop = ci.classify_category("World/Deutsch/Online-Shops/Kunst")
        self.assertEqual((lang, shop), ("de", True))
        self.assertEqual(ci.classify_category("Arts/Crafts/Knitting")[1:], ("en", False))
        self.assertEqual(ci.classify_category("Shopping/Jewelry")[2], True)

    def test_whole_words_not_substrings(self):
        self.assertFalse(ci.is_art_segment("Smart_Cards"))
        self.assertFalse(ci.is_art_segment("Particle_Physics"))


class KindTests(unittest.TestCase):
    def test_kinds(self):
        self.assertEqual(ci.entry_kind("http://jane.tripod.com/art/", "Jane's Art", "Arts / Painting"), "i")
        self.assertEqual(ci.entry_kind("https://en.wikipedia.org/wiki/X", "X", "Arts"), "p")
        self.assertEqual(ci.entry_kind("https://art.ucla.edu/", "Art Dept", "Arts"), "o")
        self.assertEqual(ci.entry_kind("https://x.org/", "City Art Museum", "Arts"), "o")
        self.assertEqual(ci.entry_kind("https://loudrecords.com/", "Loud Records Inc", "Arts / Music"), "b")
        self.assertEqual(ci.entry_kind("https://mia-pottery.com/", "Mia Pottery", "Arts / Crafts"), "i")

    def test_normalize_url(self):
        self.assertEqual(ci.normalize_url("HTTP://www.Example.com/a/"), "example.com/a")
        self.assertIsNone(ci.normalize_url("ftp://example.com"))
        self.assertIsNone(ci.normalize_url("http://localhost/"))


class ImportTests(unittest.TestCase):
    def test_import_filters_dedupes_and_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, out = Path(tmp, "src"), Path(tmp, "out")
            src.mkdir()
            (src / "rdf-Arts-s.tsv").write_text(
                "1\tArts\t10\t\t\t\n2\tArts/Music\t5\t\t\t\n3\tBusiness/Accounting\t3\t\t\t\n"
                "4\tShopping/Clothing\t2\t\t\t\n", encoding="utf-8")
            (src / "rdf-Arts-c.tsv").write_text(
                "http://a.example/\tA Band\tLoud songs.\t2\n"
                "http://www.a.example\tA Band again\tdup less specific\t1\n"
                "http://tax.example/\tTaxes\tNo.\t3\n"
                "http://shop.example/\tHand Knits\tSweaters.\t4\n"
                "ftp://bad.example/\tBad\tx\t2\n", encoding="utf-8")
            stats = ci.import_dump(src, out)
            self.assertEqual(stats["kept"], 2)
            self.assertEqual(stats["shops"], 1)
            rows = list(ci.read_catalogue(out / "catalogue.tsv.gz"))
            self.assertEqual({r["title"] for r in rows}, {"A Band", "Hand Knits"})
            self.assertIn("curlie.org", json.loads((out / "stats.json").read_text())["attribution"])
            with gzip.open(out / "catalogue.tsv.gz", "rt", encoding="utf-8") as handle:
                self.assertEqual(handle.readline().strip().split("\t"), list(ci.COLUMNS))


if __name__ == "__main__":
    unittest.main()
