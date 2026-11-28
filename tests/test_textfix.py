"""Tests for reading pages in the right character set."""

import unittest

from textfix import decode_body, fix_mojibake


class DecodeTests(unittest.TestCase):
    def test_utf8_page_without_a_charset_is_not_read_as_latin1(self):
        self.assertEqual(decode_body("Nimaël".encode(), "text/html"), "Nimaël")

    def test_a_header_that_says_latin1_over_utf8_bytes_is_treated_as_a_mislabel(self):
        self.assertEqual(decode_body("café".encode(), "text/html; charset=ISO-8859-1"), "café")

    def test_declared_charset_in_the_header_or_the_page_is_used(self):
        self.assertEqual(decode_body("café".encode("latin-1"), "text/html; charset=windows-1252"), "café")
        page = b'<html><head><meta charset="windows-1251"></head><body>' + "Привет".encode("cp1251")
        self.assertIn("Привет", decode_body(page, "text/html"))

    def test_undeclared_non_utf8_bytes_fall_back_to_windows_1252(self):
        self.assertEqual(decode_body("café".encode("cp1252"), "text/html"), "café")

    def test_bom_and_unknown_charset_names_are_handled(self):
        self.assertEqual(decode_body(b"\xef\xbb\xbfhi", ""), "hi")
        self.assertEqual(decode_body(b"ok", "text/html; charset=nonsense"), "ok")


class MojibakeTests(unittest.TestCase):
    def test_repairs_utf8_read_as_windows_1252(self):
        self.assertEqual(fix_mojibake("NimaÃ«l"), "Nimaël")
        self.assertEqual(fix_mojibake("itâ€™s"), "it\u2019s")

    def test_leaves_good_text_alone(self):
        for s in ("Nimaël", "plain", "", "Ã is a letter on its own"):
            self.assertEqual(fix_mojibake(s), s)



class RedactTests(unittest.TestCase):
    def test_emails_are_redacted(self):
        from textfix import redact_emails

        self.assertEqual(redact_emails("write to jane.doe+art@mail.example.com now"), "write to [email] now")
        self.assertEqual(redact_emails("no address here"), "no address here")
        self.assertEqual(redact_emails("find me @jane on a feed"), "find me @jane on a feed")


if __name__ == "__main__":
    unittest.main()
