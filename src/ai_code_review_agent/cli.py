"""Command-line interface.

Approval gate: reviewing never writes state unless ``--save`` is given,
and recording a human decision (``decide``) refuses to run without the
explicit ``--confirm`` flag. There is no approve/merge command — this
tool advises, the human decides.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from importlib import resources
from pathlib import Path

from .context import build_review_prompt
from .mcp_server import serve_stdio
from .memory import DECISIONS, ReviewMemory
from .models import SEVERITIES, SEVERITY_RANK
from .parser import parse_unified_diff
from .review import format_review, review_diff_text, review_parsed

DEFAULT_DB = os.environ.get("AI_CODE_REVIEW_DB", "review_memory.sqlite3")


def _sample_diff(name: str = "sample.diff") -> str:
    return (resources.files("ai_code_review_agent")
            .joinpath("sample_data", name).read_text(encoding="utf-8"))


def _read_diff(path: str) -> str:
    if path == "-":
        return sys.stdin.read()
    return Path(path).read_text(encoding="utf-8", errors="replace")


def _emit_review(result, as_json: bool) -> None:
    if as_json:
        print(json.dumps(result.to_dict(), indent=2))
    else:
        print(format_review(result))


def _fail_on_exit(result, fail_on: str | None) -> int:
    if not fail_on:
        return 0
    threshold = SEVERITY_RANK[fail_on]
    worst = [f for f in result.active_findings
             if SEVERITY_RANK[f.severity] <= threshold]
    return 1 if worst else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="ai-code-review-agent",
        description="Human-in-the-loop AI code review agent: explainable "
                    "diff checks, SQLite review memory, token-budgeted "
                    "LLM prompt builder, MCP server. Offline, stdlib "
                    "only, no API key. Never approves or merges.")
    parser.add_argument("--db", default=DEFAULT_DB,
                        help="SQLite memory path (default: %(default)s, "
                             "or $AI_CODE_REVIEW_DB)")
    sub = parser.add_subparsers(dest="command", required=True)

    review = sub.add_parser("review", help="Review a unified diff file "
                                           "('-' reads stdin)")
    review.add_argument("diff_file")
    review.add_argument("--title", default=None)
    review.add_argument("--save", action="store_true",
                        help="Store this review in memory")
    review.add_argument("--json", action="store_true")
    review.add_argument("--fail-on", choices=SEVERITIES, default=None,
                        help="Exit 1 if an active finding is at least "
                             "this severe (for CI)")

    demo = sub.add_parser("demo", help="Review the labelled SAMPLE diff "
                                       "with seeded issues")
    demo.add_argument("--save", action="store_true")
    demo.add_argument("--json", action="store_true")

    prompt = sub.add_parser("prompt", help="Build a token-budgeted LLM "
                                           "review prompt (no LLM call)")
    prompt.add_argument("diff_file")
    prompt.add_argument("--budget", type=int, default=2000,
                        help="Approximate token budget (default 2000)")

    history = sub.add_parser("history", help="List past saved reviews")
    history.add_argument("--limit", type=int, default=20)

    recall = sub.add_parser("recall", help="Recall past findings, or "
                                           "recurring findings")
    recall.add_argument("query", nargs="?", default="")
    recall.add_argument("--limit", type=int, default=20)
    recall.add_argument("--recurring", action="store_true",
                        help="Show most frequently recurring findings")

    decide = sub.add_parser(
        "decide", help="Record a human decision (requires --confirm)")
    decide.add_argument("--decision", choices=DECISIONS, required=True)
    decide.add_argument("--fingerprint", default=None,
                        help="Finding fingerprint (required to suppress)")
    decide.add_argument("--review-id", type=int, default=None)
    decide.add_argument("--note", default="")
    decide.add_argument("--confirm", action="store_true",
                        help="Explicit confirmation that a human made "
                             "this decision; without it nothing is "
                             "recorded")

    sub.add_parser("mcp", help="Run the MCP server on stdio")
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    memory = ReviewMemory(args.db)
    try:
        if args.command == "review":
            try:
                diff_text = _read_diff(args.diff_file)
            except OSError as exc:
                print(f"error: cannot read diff file: {exc}",
                      file=sys.stderr)
                return 2
            result = review_diff_text(
                diff_text,
                title=args.title or f"Review of {args.diff_file}",
                memory=memory, save=args.save)
            _emit_review(result, args.json)
            return _fail_on_exit(result, args.fail_on)

        if args.command == "demo":
            if not args.json:
                print("AI Code Review Agent demo — SAMPLE diff with "
                      "seeded issues (fake credentials, not real code).")
                print("---")
            result = review_diff_text(
                _sample_diff(),
                title="SAMPLE diff (seeded issues)",
                memory=memory, save=args.save)
            _emit_review(result, args.json)
            return 0

        if args.command == "prompt":
            try:
                diff_text = _read_diff(args.diff_file)
            except OSError as exc:
                print(f"error: cannot read diff file: {exc}",
                      file=sys.stderr)
                return 2
            parsed = parse_unified_diff(diff_text)
            result = review_parsed(
                parsed, title=f"Review of {args.diff_file}",
                suppressed_fingerprints=memory.suppressed_fingerprints())
            try:
                print(build_review_prompt(
                    parsed, result, token_budget=args.budget,
                    recurring=memory.recurring_findings(limit=5)))
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            return 0

        if args.command == "history":
            rows = memory.history(limit=args.limit)
            if not rows:
                print("No saved reviews yet. Run 'demo --save' or "
                      "'review <diff> --save'.")
            for row in rows:
                print(f"#{row['id']} {row['created_at']} "
                      f"risk={row['risk_score']}/100 ({row['risk_level']}) "
                      f"findings={row['finding_count']} "
                      f"+{row['additions']}/-{row['deletions']} "
                      f"{row['title']}")
            return 0

        if args.command == "recall":
            if args.recurring:
                rows = memory.recurring_findings(limit=args.limit)
                if not rows:
                    print("No findings in memory yet.")
                for row in rows:
                    print(f"x{row['occurrences']} [{row['severity']}] "
                          f"{row['rule']} {row['path']} — {row['message']} "
                          f"(fingerprint {row['fingerprint']})")
            else:
                rows = memory.recall_findings(query=args.query,
                                              limit=args.limit)
                if not rows:
                    print("No matching findings in memory.")
                for row in rows:
                    location = row["path"] + (
                        f":{row['line']}" if row["line"] else "")
                    print(f"review #{row['review_id']} "
                          f"[{row['severity']}] {row['rule']} {location} "
                          f"— {row['message']}")
            return 0

        if args.command == "decide":
            if not args.confirm:
                print("refused: recording a decision requires the "
                      "explicit --confirm flag (a human must confirm "
                      "this decision). Nothing was recorded.",
                      file=sys.stderr)
                return 2
            try:
                decision_id = memory.record_decision(
                    decision=args.decision,
                    fingerprint=args.fingerprint,
                    review_id=args.review_id,
                    note=args.note)
            except ValueError as exc:
                print(f"error: {exc}", file=sys.stderr)
                return 2
            print(f"Recorded human decision #{decision_id}: "
                  f"{args.decision}"
                  + (f" fingerprint={args.fingerprint}"
                     if args.fingerprint else "")
                  + (f" review=#{args.review_id}"
                     if args.review_id else "")
                  + ". Local audit record only — nothing was approved "
                    "or merged on any platform.")
            return 0

        if args.command == "mcp":
            return serve_stdio(memory)

        return 2  # unreachable: argparse enforces subcommands
    finally:
        memory.close()


if __name__ == "__main__":
    raise SystemExit(main())
