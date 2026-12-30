"""Data model for parsed diffs, findings, and review results.

Everything here is a plain dataclass so results serialise cleanly to JSON
for the CLI ``--json`` flag and for MCP tool responses.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

SEVERITIES = ("critical", "high", "medium", "low")
SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}


@dataclass
class DiffLine:
    """One line inside a hunk.

    ``kind`` is ``"added"``, ``"removed"`` or ``"context"``. Line numbers
    refer to the old file for removed/context lines and to the new file
    for added/context lines; the irrelevant side is ``None``.
    """

    kind: str
    content: str
    old_lineno: int | None = None
    new_lineno: int | None = None


@dataclass
class Hunk:
    old_start: int
    old_count: int
    new_start: int
    new_count: int
    section: str = ""
    lines: list[DiffLine] = field(default_factory=list)

    @property
    def added_lines(self) -> list[DiffLine]:
        return [line for line in self.lines if line.kind == "added"]


@dataclass
class DiffFile:
    """One file touched by a diff."""

    old_path: str | None
    new_path: str | None
    hunks: list[Hunk] = field(default_factory=list)
    is_new: bool = False
    is_deleted: bool = False
    is_binary: bool = False
    is_rename: bool = False

    @property
    def path(self) -> str:
        """Best display path: the new path unless the file was deleted."""
        return self.new_path or self.old_path or "<unknown>"

    @property
    def added_lines(self) -> list[DiffLine]:
        return [line for hunk in self.hunks for line in hunk.added_lines]

    @property
    def removed_lines(self) -> list[DiffLine]:
        return [
            line
            for hunk in self.hunks
            for line in hunk.lines
            if line.kind == "removed"
        ]

    @property
    def additions(self) -> int:
        return len(self.added_lines)

    @property
    def deletions(self) -> int:
        return len(self.removed_lines)


@dataclass
class ParsedDiff:
    files: list[DiffFile] = field(default_factory=list)
    raw: str = ""

    @property
    def additions(self) -> int:
        return sum(f.additions for f in self.files)

    @property
    def deletions(self) -> int:
        return sum(f.deletions for f in self.files)

    @property
    def diff_hash(self) -> str:
        """SHA-256 of the raw diff.

        Memory stores this hash, never the raw diff itself, because a diff
        under review may contain the very secrets this tool flags.
        """
        return hashlib.sha256(self.raw.encode("utf-8")).hexdigest()


@dataclass
class Finding:
    rule: str
    severity: str
    path: str
    line: int | None
    message: str
    reason: str
    recommendation: str
    evidence: str = ""  # redacted snippet; never contains a full secret
    fingerprint: str = ""
    suppressed: bool = False

    @property
    def location(self) -> str:
        return f"{self.path}:{self.line}" if self.line else self.path

    def to_dict(self) -> dict:
        return {
            "rule": self.rule,
            "severity": self.severity,
            "path": self.path,
            "line": self.line,
            "location": self.location,
            "message": self.message,
            "reason": self.reason,
            "recommendation": self.recommendation,
            "evidence": self.evidence,
            "fingerprint": self.fingerprint,
            "suppressed": self.suppressed,
        }


@dataclass
class ReviewResult:
    title: str
    files_changed: int
    additions: int
    deletions: int
    findings: list[Finding] = field(default_factory=list)
    risk_score: int = 0
    risk_level: str = "none"
    score_explanation: str = ""
    diff_hash: str = ""
    review_id: int | None = None

    @property
    def active_findings(self) -> list[Finding]:
        return [f for f in self.findings if not f.suppressed]

    @property
    def suppressed_findings(self) -> list[Finding]:
        return [f for f in self.findings if f.suppressed]

    def counts_by_severity(self) -> dict[str, int]:
        counts = {name: 0 for name in SEVERITIES}
        for finding in self.active_findings:
            counts[finding.severity] += 1
        return counts

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "review_id": self.review_id,
            "diff_hash": self.diff_hash,
            "files_changed": self.files_changed,
            "additions": self.additions,
            "deletions": self.deletions,
            "risk_score": self.risk_score,
            "risk_level": self.risk_level,
            "score_explanation": self.score_explanation,
            "counts_by_severity": self.counts_by_severity(),
            "findings": [f.to_dict() for f in self.findings],
        }
