"""Tests for categories.py: every crawler label maps to a category, nothing is discarded."""

import unittest

import categories as cat


class CategoryTests(unittest.TestCase):
    def test_default_visible_is_creators_only_and_known(self):
        keys = [k for k, _, _ in cat.CATEGORIES]
        self.assertEqual(cat.DEFAULT_VISIBLE, ["creator"])
        self.assertTrue(set(cat.DEFAULT_VISIBLE) <= set(keys))

    def test_every_mapping_points_at_a_real_category(self):
        keys = {k for k, _, _ in cat.CATEGORIES}
        for table in (cat.LABEL_TO_CATEGORY, cat.REASON_TO_CATEGORY, cat.HOST_OVERRIDES):
            self.assertTrue(set(table.values()) <= keys)

    def test_labels_map_as_documented(self):
        self.assertEqual(cat.categorize("creator-site"), "creator")
        self.assertEqual(cat.categorize("likely-dropship"), "dropship")
        self.assertEqual(cat.categorize("platform"), "platform")
        self.assertEqual(cat.categorize("thin-page"), "unclassified")

    def test_host_override_beats_label_and_unknown_label_is_unclassified(self):
        host = next(iter(cat.HOST_OVERRIDES))
        self.assertEqual(cat.categorize("creator-site", f"https://{host}/"), cat.HOST_OVERRIDES[host])
        self.assertEqual(cat.categorize("something-new"), "unclassified")


if __name__ == "__main__":
    unittest.main()
