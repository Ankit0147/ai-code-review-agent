import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path

from ai_code_review_agent.cli import main
from tests.test_checks import make_diff

ROOT = Path(__file__).resolve().parent.parent


class CliTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = str(Path(self.tmp.name) / "memory.sqlite3")

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args):
        stdout, stderr = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(stdout), \
                contextlib.redirect_stderr(stderr):
            code = main(["--db", self.db, *args])
        return code, stdout.getvalue(), stderr.getvalue()

    def write_diff(self, text, name="change.diff"):
        path = Path(self.tmp.name) / name
        path.write_text(text, encoding="utf-8")
        return str(path)

    def test_demo_shows_sample_findings_redacted(self):
        code, out, _ = self.run_cli("demo")
        self.assertEqual(code, 0)
        self.assertIn("SAMPLE", out)
        self.assertIn("hardcoded_secret", out)
        self.assertIn("[REDACTED", out)
        self.assertNotIn("demo-key-9f8e7d6c5b4a", out)
        self.assertNotIn("demo-token-abcdef123456", out)
        self.assertIn("never approves or merges", out)

    def test_review_clean_sample_diff_has_no_findings(self):
        code, out, _ = self.run_cli(
            "review", str(ROOT / "examples" / "clean.diff"))
        self.assertEqual(code, 0)
        self.assertIn("Risk 0/100", out)
        self.assertIn("No findings", out)

    def test_review_json_and_fail_on(self):
        path = self.write_diff(make_diff(['password = "correct-horse-99"']))
        code, out, _ = self.run_cli("review", path, "--json")
        self.assertEqual(code, 0)
        payload = json.loads(out)
        self.assertEqual(payload["counts_by_severity"]["critical"], 1)
        code, _, _ = self.run_cli("review", path, "--fail-on", "high")
        self.assertEqual(code, 1)
        clean = self.write_diff(make_diff(["x = 1"]), "clean.diff")
        code, _, _ = self.run_cli("review", clean, "--fail-on", "low")
        self.assertEqual(code, 0)

    def test_review_missing_file_errors(self):
        code, _, err = self.run_cli("review", "/no/such/file.diff")
        self.assertEqual(code, 2)
        self.assertIn("cannot read diff file", err)

    def test_save_history_and_recall_flow(self):
        code, out, _ = self.run_cli("demo", "--save")
        self.assertEqual(code, 0)
        self.assertIn("Saved to review memory as review #1", out)
        code, out, _ = self.run_cli("history")
        self.assertIn("#1", out)
        self.assertIn("SAMPLE", out)
        code, out, _ = self.run_cli("recall", "hardcoded_secret")
        self.assertIn("src/auth.py", out)
        code, out, _ = self.run_cli("recall", "--recurring")
        self.assertIn("x1", out)

    def test_decide_requires_confirm_flag(self):
        code, _, err = self.run_cli(
            "decide", "--decision", "approve", "--review-id", "1")
        self.assertEqual(code, 2)
        self.assertIn("--confirm", err)
        code, out, _ = self.run_cli(
            "decide", "--decision", "approve", "--review-id", "1",
            "--confirm", "--note", "checked by human")
        self.assertEqual(code, 0)
        self.assertIn("Recorded human decision", out)
        self.assertIn("nothing was approved or merged", out)

    def test_prompt_command_respects_budget(self):
        path = self.write_diff(make_diff(['password = "correct-horse-99"']))
        code, out, _ = self.run_cli("prompt", path, "--budget", "300")
        self.assertEqual(code, 0)
        self.assertIn("approximation", out)
        self.assertNotIn("correct-horse-99", out)
        self.assertLessEqual(len(out) // 4 + 1, 300)

    def test_packaged_samples_match_examples(self):
        for name in ("sample.diff", "clean.diff"):
            packaged = (ROOT / "src" / "ai_code_review_agent"
                        / "sample_data" / name).read_text(encoding="utf-8")
            example = (ROOT / "examples" / name).read_text(encoding="utf-8")
            self.assertEqual(packaged, example)
            self.assertIn("SAMPLE", example)


if __name__ == "__main__":
    unittest.main()
