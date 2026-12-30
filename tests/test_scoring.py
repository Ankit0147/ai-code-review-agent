import unittest

from ai_code_review_agent.models import Finding
from ai_code_review_agent.scoring import risk_level, score_findings


def finding(severity, suppressed=False):
    return Finding(rule="r", severity=severity, path="a.py", line=1,
                   message="m", reason="why", recommendation="fix",
                   suppressed=suppressed)


class ScoringTests(unittest.TestCase):
    def test_no_findings_scores_zero(self):
        score, level, explanation = score_findings([])
        self.assertEqual((score, level), (0, "none"))
        self.assertIn("no active findings", explanation)

    def test_weighted_sum_and_explanation(self):
        score, level, explanation = score_findings(
            [finding("critical"), finding("high"), finding("low")])
        self.assertEqual(score, 25 + 15 + 2)
        self.assertEqual(level, "high")
        self.assertIn("1 critical x 25", explanation)
        self.assertIn("1 high x 15", explanation)

    def test_score_capped_at_100(self):
        score, level, explanation = score_findings(
            [finding("critical")] * 10)
        self.assertEqual(score, 100)
        self.assertEqual(level, "critical")
        self.assertIn("capped at 100", explanation)

    def test_suppressed_findings_excluded_but_reported(self):
        score, _, explanation = score_findings(
            [finding("critical", suppressed=True), finding("low")])
        self.assertEqual(score, 2)
        self.assertIn("1 suppressed", explanation)

    def test_risk_level_thresholds(self):
        self.assertEqual(risk_level(0), "none")
        self.assertEqual(risk_level(9), "low")
        self.assertEqual(risk_level(10), "medium")
        self.assertEqual(risk_level(24), "medium")
        self.assertEqual(risk_level(25), "high")
        self.assertEqual(risk_level(50), "critical")


if __name__ == "__main__":
    unittest.main()
