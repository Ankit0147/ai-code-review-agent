"""Deterministic, explainable risk scoring for a set of findings.

The score is a transparent weighted sum — no model, no hidden factors —
so a reviewer can reproduce it by hand from the findings list. An LLM
prompt built from this result may *explain* the score; it never changes
it (see ``context.py``).
"""

from __future__ import annotations

from .models import SEVERITIES, Finding

WEIGHTS = {"critical": 25, "high": 15, "medium": 7, "low": 2}


def risk_level(score: int) -> str:
    if score <= 0:
        return "none"
    if score < 10:
        return "low"
    if score < 25:
        return "medium"
    if score < 50:
        return "high"
    return "critical"


def score_findings(findings: list[Finding]) -> tuple[int, str, str]:
    """Return ``(score 0-100, level, human-readable explanation)``.

    Suppressed findings (a human recorded a suppression decision in
    memory) are excluded from the score but called out in the
    explanation, so suppression is visible rather than silent.
    """
    active = [f for f in findings if not f.suppressed]
    suppressed_count = len(findings) - len(active)
    counts = {name: 0 for name in SEVERITIES}
    for finding in active:
        counts[finding.severity] += 1

    raw = sum(counts[name] * WEIGHTS[name] for name in SEVERITIES)
    score = min(100, raw)
    level = risk_level(score)

    if not active:
        explanation = "Risk 0/100 (none): no active findings."
    else:
        parts = [
            f"{counts[name]} {name} x {WEIGHTS[name]}"
            for name in SEVERITIES if counts[name]
        ]
        explanation = (
            f"Risk {score}/100 ({level}): " + " + ".join(parts)
            + f" = {raw}" + (", capped at 100." if raw > 100 else ".")
        )
    if suppressed_count:
        explanation += (
            f" {suppressed_count} suppressed finding(s) excluded by a "
            "recorded human decision."
        )
    return score, level, explanation
