import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
WORKFLOW_PATH = REPO_ROOT / ".github/workflows/rag_smoke.yml"


class RAGWorkflowTests(unittest.TestCase):
    def test_manual_rag_smoke_workflow_is_offline_and_not_scheduled(self):
        self.assertTrue(WORKFLOW_PATH.is_file(), "manual RAG smoke workflow is missing")
        workflow = WORKFLOW_PATH.read_text(encoding="utf-8")

        self.assertIn("on:\n  workflow_dispatch:", workflow)
        self.assertNotIn("schedule:", workflow)
        self.assertNotIn("push:", workflow)
        self.assertIn("permissions:\n  contents: read", workflow)
        self.assertIn("actions/checkout@11d5960a326750d5838078e36cf38b85af677262", workflow)
        self.assertIn("actions/setup-python@a26af69be951a213d495a4c3e4e4022e16d87065", workflow)
        self.assertIn(
            "python -m unittest tests.test_rag_cli tests.test_rag_store tests.test_rag_resources tests.test_rag_analyzer_bridge tests.test_rag_retrieval_quality -v",
            workflow,
        )
        self.assertNotIn("main.py", workflow)
        self.assertNotIn("RAPIDAPI", workflow)
        self.assertNotIn("TELEGRAM", workflow)
        self.assertNotIn("secrets.", workflow)


if __name__ == "__main__":
    unittest.main()
