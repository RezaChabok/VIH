import unittest
from pathlib import Path

WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "daily_security_feed.yml"


class FeedWorkflowTests(unittest.TestCase):
    def test_partial_run_state_is_cached_with_an_explicit_status(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("id: feed", workflow)
        self.assertIn("continue-on-error: true", workflow)
        self.assertIn(".vih-feed-state.json", workflow)
        complete_step = workflow.index("- name: Save complete feed cursor")
        partial_step = workflow.index("- name: Save partial feed cursor")
        self.assertLess(complete_step, partial_step)
        self.assertIn(
            "if: always() && (steps.feed.outputs.status == 'complete' || steps.feed.outputs.status == 'limited') && steps.feed.outcome == 'success'",
            workflow[complete_step:partial_step],
        )
        self.assertIn(
            "if: always() && steps.feed.outputs.status == 'partial' && steps.feed.outcome == 'failure'",
            workflow[partial_step:],
        )
        self.assertIn("- name: Fail job unless feed completed", workflow)

    def test_sqlite_snapshots_are_limited_to_complete_or_explicitly_partial_runs(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertEqual(workflow.count("uses: actions/cache/save@0057852bfaa89a56745cba8c7296529d2fc39830"), 6)

        complete_snapshot = workflow.index("- name: Save complete SQLite fallback snapshot")
        partial_snapshot = workflow.index("- name: Save partial SQLite fallback checkpoint")
        fail_step = workflow.index("- name: Fail job unless feed completed")
        self.assertLess(complete_snapshot, partial_snapshot)
        self.assertIn(
            "if: always() && steps.db_mode.outputs.mode == 'sqlite-cache' && (steps.feed.outputs.status == 'complete' || steps.feed.outputs.status == 'limited') && steps.feed.outcome == 'success'",
            workflow[complete_snapshot:partial_snapshot],
        )
        self.assertIn(
            "if: always() && steps.db_mode.outputs.mode == 'sqlite-cache' && steps.feed.outputs.status == 'partial' && steps.feed.outcome == 'failure'",
            workflow[partial_snapshot:fail_step],
        )
        self.assertIn(
            "if: always() && steps.feed.outputs.status != 'partial' && (steps.feed.outputs.status != 'complete' && steps.feed.outputs.status != 'limited' || steps.feed.outcome != 'success')",
            workflow[fail_step:],
        )

    def test_partial_feed_is_reported_and_valid_records_can_sync(self):
        workflow = WORKFLOW.read_text(encoding="utf-8")
        sync_step = workflow.index("- name: Sync VIH corpus to TAPRepo")
        sync_state_step = workflow.index("- name: Save TAPRepo RAG sync state")
        self.assertIn(
            "if: ((steps.feed.outputs.status == 'complete' || steps.feed.outputs.status == 'limited') && steps.feed.outcome == 'success' || steps.feed.outputs.status == 'partial' && steps.feed.outcome == 'failure') && steps.rag_export.outcome == 'success'",
            workflow[sync_step:sync_state_step],
        )
        report_step = workflow.index("- name: Report partial feed")
        fail_step = workflow.index("- name: Fail job unless feed completed")
        self.assertLess(report_step, fail_step)
        self.assertIn(
            "if: always() && steps.feed.outputs.status == 'partial' && steps.feed.outcome == 'failure'",
            workflow[report_step:fail_step],
        )


if __name__ == "__main__":
    unittest.main()
