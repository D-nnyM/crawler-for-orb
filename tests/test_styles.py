import unittest

from styles import load_styles


class LoadStylesTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.styles = load_styles()
        cls.by_name = {s.name: s for s in cls.styles}

    def owners(self, alias):
        return [s.name for s in self.styles if alias in s.aliases]

    def test_loads_all_styles_minus_merged(self):
        self.assertEqual(len(self.styles), 192)  # 193 rows; Film Noir is merged into Noir
        self.assertNotIn("Film Noir", self.by_name)
        self.assertIn("cine negro", self.by_name["Noir"].aliases)

    def test_alias_prefixes_and_notes_removed(self):
        for s in self.styles:
            for a in s.aliases:
                self.assertFalse(a.startswith(("german:", "french:", "japanese:")), (s.name, a))
                self.assertNotIn("(", a, (s.name, a))
        art_nouveau = self.by_name["Art Nouveau"].aliases
        self.assertIn("jugendstil", art_nouveau)
        self.assertIn("アール・ヌーヴォー", art_nouveau)

    def test_collisions_resolved(self):
        self.assertEqual(self.owners("gótico"), ["Gothic"])
        self.assertEqual(self.owners("modernismo"), ["Modernist"])
        self.assertEqual(self.owners("moderne"), ["Modernist"])
        self.assertEqual(self.owners("anti-fashion"), ["Normcore"])
        self.assertEqual(self.owners("playful"), ["Playful"])
        self.assertEqual(self.owners("rabisco"), [])  # claimed by Doodle and Scribble: dropped from both
        seen = {}
        for s in self.styles:
            for a in s.aliases:
                self.assertNotIn(a, seen, f"{a!r} in {seen.get(a)} and {s.name}")
                seen[a] = s.name

    def test_renamed(self):
        self.assertIn("Medievalism", self.by_name)
        self.assertNotIn("Arts-and-Crafts Medievalism", self.by_name)

    def test_moods(self):
        moods = {s.name for s in self.styles if s.mood}
        self.assertEqual(moods, {"Whimsical", "Witchy", "Earthy", "Moody", "Dreamy", "Nostalgic", "Playful"})

    def test_weak_words(self):
        self.assertIn("folk", self.by_name["Folk Art"].weak)
        self.assertIn("pop", self.by_name["Pop Art"].weak)
        self.assertIn("vintage", self.by_name["Vintage"].weak)
        self.assertIn("retro", self.by_name["Retro"].weak)
        self.assertIn("western", self.by_name["Western"].weak)
        self.assertIn("industrial", self.by_name["Industrial"].weak)
        self.assertIn("rustic", self.by_name["Rustic"].weak)
        self.assertIn("minimal", self.by_name["Minimalist"].weak)
        self.assertNotIn("jugendstil", self.by_name["Art Nouveau"].weak)
        for s in self.styles:
            self.assertTrue(s.weak <= set(s.aliases))
            for a in s.aliases:
                if a.isascii() and len(a) <= 3:
                    self.assertIn(a, s.weak, (s.name, a))


if __name__ == "__main__":
    unittest.main()
