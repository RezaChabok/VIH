import unittest
from pathlib import Path

WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "daily_security_feed.yml"


class FeedWorkflowTests(unittest.TestCase):
    def test_partial_run_state_is_cached_with_an_explicit_status(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("id: feed", workflow)
        self.assertIn("continue-on-error: true", workflow)
        self.assertIn(".vih-feed-state.json", workflow)
        complete_step = workflow.index("- name: Save complete database snapshot")
        partial_step = workflow.index("- name: Save explicitly partial database checkpoint")
        self.assertLess(complete_step, partial_step)
        self.assertIn(
            "if: always() && steps.feed.outputs.status == 'complete' && steps.feed.outcome == 'success'",
            workflow[complete_step:partial_step],
        )
        self.assertIn(
            "if: always() && steps.feed.outputs.status == 'partial' && steps.feed.outcome == 'failure'",
            workflow[partial_step:],
        )
        self.assertIn("- name: Fail job unless feed completed", workflow)


    def test_failed_run_does_not_save_any_database_snapshot(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(workflow.count("uses: actions/cache/save@v4"), 2)
        self.assertIn(
            "if: always() && steps.feed.outputs.status == 'complete' && steps.feed.outcome == 'success'",
            workflow,
        )
        self.assertIn(
            "if: always() && steps.feed.outputs.status == 'partial' && steps.feed.outcome == 'failure'",
            workflow,
        )
        self.assertIn(
            "if: always() && (steps.feed.outputs.status != 'complete' || steps.feed.outcome != 'success')",
            workflow,
        )


if __name__ == "__main__":
    unittest.main()
