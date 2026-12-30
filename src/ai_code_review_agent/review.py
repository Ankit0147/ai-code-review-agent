"""Review orchestration: parse -> check -> score -> (optionally) remember.

Saving to memory is opt-in (``save=True`` / CLI ``--save`` / MCP
``"save": true``) so merely looking at a diff never writes state.
"""

from __future__ import annotations

from .checks import run_checks
from .memory import ReviewMemory
from .models import ParsedDiff, ReviewResult
from .parser import parse_unified_diff
from .scoring import score_findings


def review_parsed(
    parsed: ParsedDiff,
    title: str = "untitled diff",
    suppressed_fingerprints: set[str] | None = None,
) -> ReviewResult:
    findings = run_checks(parsed, suppressed_fingerprints)
    score, level, explanation = score_findings(findings)
    return ReviewResult(
        title=title,
        files_changed=len(parsed.files),
        additions=parsed.additions,
        deletions=parsed.deletions,
        findings=findings,
        risk_score=score,
        risk_level=level,
        score_explanation=explanation,
        diff_hash=parsed.diff_hash,
    )


def review_diff_text(
    diff_text: str,
    title: str = "untitled diff",
    memory: ReviewMemory | None = None,
    save: bool = False,
) -> ReviewResult:
    parsed = parse_unified_diff(diff_text)
    suppressed = memory.suppressed_fingerprints() if memory else set()
    result = review_parsed(parsed, title=title,
                           suppressed_fingerprints=suppressed)
    if save:
        if memory is None:
            raise ValueError("save=True requires a ReviewMemory instance")
        memory.save_review(result)
    return result


def format_review(result: ReviewResult) -> str:
    """Human-readable report used by the CLI demo/review commands."""
    counts = result.counts_by_severity()
    lines = [
        f"Review: {result.title}",
        f"Files changed: {result.files_changed}  "
        f"(+{result.additions}/-{result.deletions})",
        result.score_explanation,
        "Findings by severity: "
        + ", ".join(f"{name}={counts[name]}" for name in counts),
    ]
    if result.review_id is not None:
        lines.append(f"Saved to review memory as review #{result.review_id}.")
    if not result.findings:
        lines.append("No findings. (Heuristic checks only — a clean "
                     "result is not proof the change is correct.)")
        return "\n".join(lines)
    lines.append("")
    for finding in result.findings:
        tag = " [suppressed]" if finding.suppressed else ""
        lines.append(
            f"[{finding.severity.upper()}] {finding.rule} "
            f"{finding.location}{tag}")
        lines.append(f"  {finding.message}")
        if finding.evidence:
            lines.append(f"  evidence: {finding.evidence}")
        lines.append(f"  why: {finding.reason}")
        lines.append(f"  fix: {finding.recommendation}")
        lines.append(f"  fingerprint: {finding.fingerprint}")
    lines.append("")
    lines.append("Human decision required: this tool never approves or "
                 "merges. Record a decision with the 'decide' command "
                 "(requires --confirm).")
    return "\n".join(lines)
