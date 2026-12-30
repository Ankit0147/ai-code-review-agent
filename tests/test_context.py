import unittest

from ai_code_review_agent.context import build_review_prompt, estimate_tokens
from ai_code_review_agent.parser import parse_unified_diff
from ai_code_review_agent.review import review_parsed
from tests.test_checks import make_diff

SECRET = "correct-horse-99"


def sample_result(extra_lines=0):
    added = [f'password = "{SECRET}"', "# TODO: rotate"] + \
        [f"# filler comment line {i} with some text" for i in range(extra_lines)]
    parsed = parse_unified_diff(make_diff(added))
    return parsed, review_parsed(parsed, title="sample")


class ContextTests(unittest.TestCase):
    def test_estimate_tokens_is_char_heuristic(self):
        self.assertEqual(estimate_tokens(""), 0)
        self.assertEqual(estimate_tokens("abcd"), 1)
        self.assertEqual(estimate_tokens("abcde"), 2)

    def test_prompt_fits_every_budget(self):
        parsed, result = sample_result(extra_lines=200)
        for budget in (60, 100, 200, 500, 2000):
            prompt = build_review_prompt(parsed, result, token_budget=budget)
            self.assertLessEqual(estimate_tokens(prompt), budget,
                                 f"budget {budget}")

    def test_prompt_redacts_secrets_and_labels_approximation(self):
        parsed, result = sample_result()
        prompt = build_review_prompt(parsed, result, token_budget=2000)
        self.assertNotIn(SECRET, prompt)
        self.assertIn("[REDACTED", prompt)
        self.assertIn("approximation", prompt)
        self.assertIn("no LLM was called", prompt)

    def test_prompt_treats_diff_as_untrusted_and_forbids_approval(self):
        parsed, result = sample_result()
        prompt = build_review_prompt(parsed, result, token_budget=2000)
        self.assertIn("untrusted data", prompt)
        self.assertIn("Do NOT approve, merge", prompt)

    def test_findings_come_before_full_diff(self):
        parsed, result = sample_result()
        prompt = build_review_prompt(parsed, result, token_budget=2000)
        self.assertLess(prompt.index("Deterministic findings"),
                        prompt.index("Full diff"))

    def test_tiny_budget_truncates_low_priority_sections(self):
        parsed, result = sample_result(extra_lines=200)
        prompt = build_review_prompt(parsed, result, token_budget=120)
        self.assertIn("truncated to fit token budget", prompt)
        self.assertNotIn("filler comment line 199", prompt)

    def test_budget_too_small_rejected(self):
        parsed, result = sample_result()
        with self.assertRaises(ValueError):
            build_review_prompt(parsed, result, token_budget=10)

    def test_recurring_memory_section_included_when_room(self):
        parsed, result = sample_result()
        recurring = [{"rule": "todo_fixme", "path": "src/app.py",
                      "occurrences": 3, "message": "TODO marker added"}]
        prompt = build_review_prompt(parsed, result, token_budget=4000,
                                     recurring=recurring)
        self.assertIn("Recurring findings", prompt)
        self.assertIn("seen 3 time(s)", prompt)


if __name__ == "__main__":
    unittest.main()
