"""AI Code Review Agent — human-in-the-loop, offline, stdlib only.

Parses unified git diffs, runs explainable heuristic review checks with
severity scoring, remembers past reviews/findings/human decisions in
SQLite, builds token-budgeted LLM review prompts (without calling any
LLM), and exposes itself as an MCP server. It never approves or merges.
"""

from .checks import run_checks, scrub_secrets
from .context import build_review_prompt, estimate_tokens
from .memory import ReviewMemory
from .models import Finding, ParsedDiff, ReviewResult
from .parser import parse_unified_diff
from .review import format_review, review_diff_text, review_parsed
from .scoring import score_findings

__version__ = "0.1.0"

__all__ = [
    "Finding",
    "ParsedDiff",
    "ReviewMemory",
    "ReviewResult",
    "build_review_prompt",
    "estimate_tokens",
    "format_review",
    "parse_unified_diff",
    "review_diff_text",
    "review_parsed",
    "run_checks",
    "score_findings",
    "scrub_secrets",
    "__version__",
]
