import time
import unittest

from style_match import PageText, StyleMatcher
from styles import Style, load_styles


def style(name, aliases, weak=(), mood=False, not_when=()):
    return Style(name, "", mood, tuple(a.lower() for a in aliases), frozenset(w.lower() for w in weak), tuple(not_when), "")


GOTHIC = style("Gothic", ["gothic", "gotico", "ゴシック"], not_when=["gothic novel"])
FOLK = style("Folk Art", ["folk art", "folk"], weak=["folk"])
LOLITA = style("Lolita", ["lolita fashion", "lolita dress"])
WHIMSY = style("Whimsical", ["whimsical"], mood=True, weak=["whimsical"])
MOODY = style("Moody", ["moody"], mood=True, weak=["moody"])
M = StyleMatcher([GOTHIC, FOLK, LOLITA, WHIMSY, MOODY, style("Pop Art", ["pop art", "pop"], weak=["pop"]),
                  style("Noir", ["noir"]), style("Goth", ["goth"])])


def page(title="", description="", headings=(), body=""):
    return PageText(title, description, tuple(headings), body)


class MatchTests(unittest.TestCase):
    def test_title_match_counts(self):
        hits = M.match(page(title="Gothic ceramics"))
        self.assertEqual([h.name for h in hits], ["Gothic"])
        self.assertEqual(hits[0].matched, ("gothic",))

    def test_body_needs_two_mentions(self):
        self.assertEqual(M.match(page(body="a gothic bowl")), [])
        self.assertEqual([h.name for h in M.match(page(body="a gothic bowl, very gothic"))], ["Gothic"])

    def test_weak_alias_needs_two_signals(self):
        self.assertEqual(M.match(page(headings=["Folk"])), [])  # one mention in one place is not enough
        self.assertEqual([h.name for h in M.match(page(title="Folk", headings=["Folk"]))], ["Folk Art"])
        self.assertEqual(M.match(page(body="folk folk folk")), [])

    def test_weak_alias_joined_by_hyphen_is_ignored(self):
        self.assertEqual(M.match(page(title="Pop-up shop", description="K-pop pop-up")), [])
        self.assertEqual([h.name for h in M.match(page(title="Pop", description="pop"))], ["Pop Art"])

    def test_weak_body_counts_with_second_alias(self):
        self.assertEqual([h.name for h in M.match(page(body="some folk songs and folk art"))], ["Folk Art"])

    def test_lolita_bare_word_never_tags(self):
        lol = StyleMatcher([style("Lolita", ["lolita", "lolita fashion"], weak=["lolita"])])
        self.assertEqual(lol.match(page(title="Lolita - a book review", body="Lolita Lolita")), [])
        self.assertEqual([h.name for h in lol.match(page(title="Lolita fashion"))], ["Lolita"])

    def test_real_list_bare_words_are_weak(self):
        real = StyleMatcher(load_styles())
        self.assertEqual(real.match(page(title="Lolita - Nabokov", body="Lolita Lolita")), [])
        self.assertEqual(real.match(page(body="Vase en céramique noir. Tasse noir mat.", title="Boutique")), [])
        self.assertEqual(real.match(page(title="The Leach Pottery", description="a pop-up pottery museum")), [])

    def test_lolita_needs_fashion(self):
        self.assertEqual(M.match(page(body="Lolita Lolita Lolita")), [])
        self.assertEqual([h.name for h in M.match(page(body="lolita fashion and a lolita dress"))], ["Lolita"])

    def test_cjk_substring(self):
        hits = M.match(page(title="ゴシックなアクセサリー"))
        self.assertEqual([h.name for h in hits], ["Gothic"])

    def test_case_insensitive_and_unicode_boundary(self):
        self.assertEqual([h.name for h in M.match(page(title="GOTHIC"))], ["Gothic"])
        self.assertEqual(M.match(page(title="gothicness")), [])

    def test_not_when_suppresses_body(self):
        body = "a gothic novel, truly gothic"
        self.assertEqual(M.match(page(body=body)), [])
        self.assertEqual([h.name for h in M.match(page(title="Gothic", body=body))], ["Gothic"])

    def test_max_three_styles_two_moods(self):
        many = StyleMatcher([style(f"S{i}", [f"word{i}"]) for i in range(6)] +
                            [style(f"M{i}", [f"mood{i}"], mood=True) for i in range(4)])
        title = " ".join(f"word{i}" for i in range(6)) + " " + " ".join(f"mood{i}" for i in range(4))
        hits = many.match(page(title=title))
        self.assertEqual(len([h for h in hits if not h.mood]), 3)
        self.assertEqual(len([h for h in hits if h.mood]), 2)
        self.assertEqual([h.mood for h in hits], [False, False, False, True, True])

    def test_strongest_first(self):
        hits = M.match(page(title="goth", description="noir", body="noir noir noir"))
        self.assertEqual([h.name for h in hits], ["Noir", "Goth"])
        self.assertGreater(hits[0].score, hits[1].score)

    def test_empty_page(self):
        self.assertEqual(M.match(page()), [])

    def test_full_list_is_fast(self):
        matcher = StyleMatcher(load_styles())
        body = ("a quiet studio making plain bowls and cups " * 5000)[:200_000]
        started = time.time()
        matcher.match(page(title="Clay studio", body=body))
        self.assertLess(time.time() - started, 1.0)


if __name__ == "__main__":
    unittest.main()
