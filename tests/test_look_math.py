import unittest

import numpy as np

import look_math as lm


class LookMathTests(unittest.TestCase):
    def test_site_vector_mean_is_unit_length(self):
        v = lm.site_vector(np.array([[1.0, 0], [0, 1.0]]), [True, True])
        self.assertAlmostEqual(float(np.linalg.norm(v)), 1.0, places=6)

    def test_site_vector_none_when_all_dropped(self):
        self.assertIsNone(lm.site_vector(np.array([[1.0, 0]]), [False]))

    def test_site_vector_ignores_dropped_rows(self):
        v = lm.site_vector(np.array([[1.0, 0], [0, 1.0]]), [True, False])
        np.testing.assert_allclose(v, [1.0, 0.0])

    def test_cluster_is_deterministic_and_separates_blobs(self):
        rng = np.random.default_rng(0)
        a = rng.normal([5, 0], 0.1, (30, 2))
        b = rng.normal([0, 5], 0.1, (30, 2))
        V = np.vstack([a, b])
        l1, l2 = lm.cluster(V, k=2), lm.cluster(V, k=2)
        np.testing.assert_array_equal(l1, l2)
        self.assertEqual(len(set(l1[:30])), 1)
        self.assertNotEqual(l1[0], l1[-1])

    def test_cluster_small_inputs(self):
        np.testing.assert_array_equal(lm.cluster(np.ones((1, 3))), [0])
        self.assertEqual(len(lm.cluster(np.random.default_rng(1).normal(size=(5, 3)), k=40)), 5)

    def test_name_group_needs_probability_and_lead(self):
        names = ["Goth", "Pixel", "Zine"]
        self.assertEqual(lm.name_group(np.array([0.35, 0.20, 0.10]), names), "Goth")
        self.assertIsNone(lm.name_group(np.array([0.35, 0.30, 0.10]), names))
        self.assertIsNone(lm.name_group(np.array([0.25, 0.05, 0.01]), names))

    def test_members_agree_needs_the_same_name_and_a_share(self):
        self.assertTrue(lm.members_agree("Zine", ["Zine", "Zine", "Pixel", "Gothic"]))
        self.assertFalse(lm.members_agree("Zine", ["Pixel", "Pixel", "Zine", "Gothic"]))  # members prefer another style
        self.assertFalse(lm.members_agree("Zine", ["Zine", "A", "B", "C", "D", "E", "F"]))  # under 30% of members
        self.assertFalse(lm.members_agree(None, ["Zine"]))

    def test_softmax_scores_sum_to_one(self):
        p = lm.softmax_scores(np.array([1.0, 0]), np.array([[1.0, 0], [0, 1.0], [0.7, 0.7]]))
        self.assertAlmostEqual(float(p.sum()), 1.0, places=6)
        self.assertEqual(int(p.argmax()), 0)
