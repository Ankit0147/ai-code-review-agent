import sqlite3
import tempfile
import unittest
from pathlib import Path

from ai_code_review_agent.memory import ReviewMemory
from ai_code_review_agent.review import review_diff_text
from tests.test_checks import make_diff

SECRET = "correct-horse-99"


class MemoryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "memory.sqlite3")
        self.memory = ReviewMemory(self.db)

    def tearDown(self):
        self.memory.close()
        self.tmp.cleanup()

    def _save_secret_review(self, title="review"):
        diff = make_diff([f'password = "{SECRET}"', "# TODO: rotate"])
        return review_diff_text(diff, title=title, memory=self.memory,
                                save=True)

    def test_save_history_and_recall(self):
        result = self._save_secret_review("auth change")
        self.assertIsNotNone(result.review_id)
        history = self.memory.history()
        self.assertEqual(len(history), 1)
        self.assertEqual(history[0]["title"], "auth change")
        self.assertEqual(history[0]["finding_count"], len(result.findings))
        recalled = self.memory.recall_findings("hardcoded_secret")
        self.assertEqual(len(recalled), 1)
        self.assertEqual(recalled[0]["path"], "src/app.py")
        self.assertEqual(self.memory.recall_findings("no-such-thing"), [])

    def test_raw_diff_and_secret_never_stored(self):
        self._save_secret_review()
        conn = sqlite3.connect(self.db)
        dump = "\n".join(
            str(row)
            for table in ("reviews", "findings", "decisions")
            for row in conn.execute(f"SELECT * FROM {table}"))
        conn.close()
        self.assertNotIn(SECRET, dump)
        self.assertIn("[REDACTED", dump)

    def test_recurring_findings_counts(self):
        self._save_secret_review("one")
        self._save_secret_review("two")
        recurring = self.memory.recurring_findings()
        self.assertTrue(recurring)
        self.assertTrue(all(row["occurrences"] == 2 for row in recurring))
        rules = {row["rule"] for row in recurring}
        self.assertEqual(rules, {"hardcoded_secret", "todo_fixme"})

    def test_suppression_decision_applies_to_future_reviews(self):
        result = self._save_secret_review()
        todo = next(f for f in result.findings if f.rule == "todo_fixme")
        self.memory.record_decision("suppress",
                                    fingerprint=todo.fingerprint,
                                    note="tracked in issue 42")
        diff = make_diff([f'password = "{SECRET}"', "# TODO: rotate"])
        again = review_diff_text(diff, memory=self.memory)
        suppressed = [f for f in again.findings if f.suppressed]
        self.assertEqual([f.rule for f in suppressed], ["todo_fixme"])
        self.assertIn("suppressed", again.score_explanation)

    def test_decision_validation(self):
        with self.assertRaises(ValueError):
            self.memory.record_decision("merge")  # not a decision at all
        with self.assertRaises(ValueError):
            self.memory.record_decision("suppress")  # needs fingerprint
        with self.assertRaises(ValueError):
            self.memory.record_decision("approve")  # needs a target
        decision_id = self.memory.record_decision(
            "approve", review_id=1, note="looks good")
        self.assertGreater(decision_id, 0)
        self.assertEqual(self.memory.decisions()[0]["decision"], "approve")

    def test_review_without_save_writes_nothing(self):
        review_diff_text(make_diff(["# TODO: x"]), memory=self.memory,
                         save=False)
        self.assertEqual(self.memory.history(), [])


if __name__ == "__main__":
    unittest.main()
