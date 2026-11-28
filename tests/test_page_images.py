import unittest

from bs4 import BeautifulSoup

from page_images import candidate_images


def pick(html, base="https://sam.example/x/", **kw):
    return candidate_images(BeautifulSoup(html, "html.parser"), base, **kw)


class CandidateImageTests(unittest.TestCase):
    def test_social_images_come_first(self):
        html = ('<head><meta name="twitter:image" content="https://sam.example/t.jpg">'
                '<meta property="og:image" content="https://sam.example/o.jpg"></head>'
                '<body><img src="/p.jpg"></body>')
        self.assertEqual(pick(html), ["https://sam.example/o.jpg", "https://sam.example/t.jpg", "https://sam.example/p.jpg"])

    def test_relative_and_protocol_relative_urls_resolved(self):
        html = '<img src="/a.jpg"><img src="//cdn.example/b.jpg"><img src="c.jpg">'
        self.assertEqual(pick(html), ["https://sam.example/a.jpg", "https://cdn.example/b.jpg", "https://sam.example/x/c.jpg"])

    def test_lazy_and_srcset_images(self):
        html = ('<img src="data:image/gif;base64,AAAA" data-src="/lazy.jpg">'
                '<img srcset="/s1.jpg 1x, /s2.jpg 2x">')
        self.assertEqual(pick(html), ["https://sam.example/lazy.jpg", "https://sam.example/s1.jpg"])

    def test_skips_by_format_and_size(self):
        html = ('<img src="/a.svg"><img src="/b.ico"><img src="/c.gif"><img src="data:image/png;base64,AA">'
                '<img src="/d.jpg" width="64"><img src="/e.jpg" height="50"><img src="/ok.jpg" width="800">')
        self.assertEqual(pick(html), ["https://sam.example/ok.jpg"])

    def test_skips_logo_like_images(self):
        html = ('<img src="/site-logo.png"><img src="/x.png" alt="Sam icon"><img src="/y.png" class="avatar">'
                '<img src="/fine.png" alt="a painted bowl">')
        self.assertEqual(pick(html), ["https://sam.example/fine.png"])

    def test_distinct_and_capped(self):
        html = "".join(f'<img src="/{i}.jpg">' for i in [1, 1, 2, 3, 4, 5, 6])
        out = pick(html)
        self.assertEqual(len(out), 4)
        self.assertEqual(len(set(out)), 4)

    def test_malformed_values_do_not_raise(self):
        html = '<img src="http://[bad"><img src=""><img srcset=" "><img src="/ok.jpg">'
        self.assertEqual(pick(html), ["https://sam.example/ok.jpg"])

    def test_no_images(self):
        self.assertEqual(pick("<p>hello</p>"), [])
