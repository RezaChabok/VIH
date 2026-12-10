import unittest

from vih_rag.resources import GIB, resolve_resource_profile, select_profile_name


class ResourceProfileTests(unittest.TestCase):
    def test_auto_selects_compact_for_unknown_or_constrained_hardware(self):
        cases = (
            (None, 8),
            (512 * 1024 * 1024, 4),
            (4 * GIB, 2),
        )
        for available_memory, cpus in cases:
            with self.subTest(available_memory=available_memory, cpus=cpus):
                self.assertEqual(select_profile_name(available_memory, cpus), "compact")

    def test_auto_selects_balanced_and_performance_for_larger_budgets(self):
        self.assertEqual(select_profile_name(3 * GIB, 4), "balanced")
        self.assertEqual(select_profile_name(16 * GIB, 8), "performance")

    def test_explicit_profile_override_is_respected(self):
        self.assertEqual(resolve_resource_profile("compact").name, "compact")
        self.assertEqual(resolve_resource_profile("balanced").name, "balanced")
        self.assertEqual(resolve_resource_profile("performance").name, "performance")

    def test_profiles_increase_cache_search_and_input_budgets_monotonically(self):
        compact = resolve_resource_profile("compact")
        balanced = resolve_resource_profile("balanced")
        performance = resolve_resource_profile("performance")

        self.assertLess(compact.sqlite_cache_kib, balanced.sqlite_cache_kib)
        self.assertLess(balanced.sqlite_cache_kib, performance.sqlite_cache_kib)
        self.assertLess(compact.max_article_bytes, balanced.max_article_bytes)
        self.assertLessEqual(balanced.max_article_bytes, performance.max_article_bytes)
        self.assertLess(compact.max_search_results, balanced.max_search_results)
        self.assertLess(balanced.max_search_results, performance.max_search_results)

    def test_unknown_profile_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "Unknown resource profile"):
            resolve_resource_profile("turbo")


if __name__ == "__main__":
    unittest.main()
