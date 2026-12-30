"""SQLite review memory: past reviews, findings, and human decisions.

Design choices that matter for a code-review tool:

- The raw diff is **never stored** — only its SHA-256 hash — because a
  diff under review may contain the secrets this tool exists to flag.
- Finding evidence is stored already redacted (see ``checks.scrub_secrets``).
- Decisions (suppress / approve / request_changes / acknowledge) are
  recorded only through explicit human action: the CLI requires
  ``--confirm`` and the MCP tool requires ``confirm: true``. Recording an
  "approve" decision here is a local audit record; it does not approve
  or merge anything on any hosting platform.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .models import ReviewResult

DECISIONS = ("suppress", "approve", "request_changes", "acknowledge")

_SCHEMA = """
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    title TEXT NOT NULL,
    diff_hash TEXT NOT NULL,
    files_changed INTEGER NOT NULL,
    additions INTEGER NOT NULL,
    deletions INTEGER NOT NULL,
    risk_score INTEGER NOT NULL,
    risk_level TEXT NOT NULL,
    finding_count INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS findings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_id INTEGER NOT NULL REFERENCES reviews(id),
    fingerprint TEXT NOT NULL,
    rule TEXT NOT NULL,
    severity TEXT NOT NULL,
    path TEXT NOT NULL,
    line INTEGER,
    message TEXT NOT NULL,
    evidence TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_findings_fingerprint ON findings(fingerprint);
CREATE INDEX IF NOT EXISTS idx_findings_rule ON findings(rule);
CREATE TABLE IF NOT EXISTS decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    review_id INTEGER REFERENCES reviews(id),
    fingerprint TEXT,
    decision TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    decided_by TEXT NOT NULL DEFAULT 'human'
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ReviewMemory:
    """Small repository layer over a single SQLite file (or ``:memory:``)."""

    def __init__(self, db_path: str | Path = "review_memory.sqlite3"):
        self.db_path = str(db_path)
        self._conn = sqlite3.connect(self.db_path)
        self._conn.row_factory = sqlite3.Row
        self._conn.executescript(_SCHEMA)
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "ReviewMemory":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    # -- writes -----------------------------------------------------------

    def save_review(self, result: ReviewResult) -> int:
        cursor = self._conn.execute(
            "INSERT INTO reviews (created_at, title, diff_hash,"
            " files_changed, additions, deletions, risk_score, risk_level,"
            " finding_count) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (_now(), result.title, result.diff_hash, result.files_changed,
             result.additions, result.deletions, result.risk_score,
             result.risk_level, len(result.findings)),
        )
        review_id = int(cursor.lastrowid)
        self._conn.executemany(
            "INSERT INTO findings (review_id, fingerprint, rule, severity,"
            " path, line, message, evidence) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [(review_id, f.fingerprint, f.rule, f.severity, f.path, f.line,
              f.message, f.evidence) for f in result.findings],
        )
        self._conn.commit()
        result.review_id = review_id
        return review_id

    def record_decision(self, decision: str, fingerprint: str | None = None,
                        review_id: int | None = None, note: str = "") -> int:
        """Record a human decision. Callers must gate this behind an
        explicit confirmation (CLI ``--confirm`` / MCP ``confirm: true``);
        this method validates the decision value and target."""
        if decision not in DECISIONS:
            raise ValueError(
                f"decision must be one of {', '.join(DECISIONS)}")
        if decision == "suppress" and not fingerprint:
            raise ValueError("suppress requires a finding fingerprint")
        if decision in ("approve", "request_changes") and review_id is None \
                and not fingerprint:
            raise ValueError(
                f"{decision} requires a review_id or a fingerprint")
        cursor = self._conn.execute(
            "INSERT INTO decisions (created_at, review_id, fingerprint,"
            " decision, note) VALUES (?, ?, ?, ?, ?)",
            (_now(), review_id, fingerprint, decision, note),
        )
        self._conn.commit()
        return int(cursor.lastrowid)

    # -- reads ------------------------------------------------------------

    def suppressed_fingerprints(self) -> set[str]:
        rows = self._conn.execute(
            "SELECT DISTINCT fingerprint FROM decisions"
            " WHERE decision = 'suppress' AND fingerprint IS NOT NULL"
        ).fetchall()
        return {row["fingerprint"] for row in rows}

    def history(self, limit: int = 20) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM reviews ORDER BY id DESC LIMIT ?",
            (max(1, limit),),
        ).fetchall()
        return [dict(row) for row in rows]

    def recall_findings(self, query: str = "", limit: int = 20) -> list[dict]:
        """Search past findings by rule, path, or message text."""
        if query:
            like = f"%{query}%"
            rows = self._conn.execute(
                "SELECT f.*, r.title AS review_title, r.created_at"
                " FROM findings f JOIN reviews r ON r.id = f.review_id"
                " WHERE f.rule LIKE ? OR f.path LIKE ? OR f.message LIKE ?"
                " ORDER BY f.id DESC LIMIT ?",
                (like, like, like, max(1, limit)),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT f.*, r.title AS review_title, r.created_at"
                " FROM findings f JOIN reviews r ON r.id = f.review_id"
                " ORDER BY f.id DESC LIMIT ?",
                (max(1, limit),),
            ).fetchall()
        return [dict(row) for row in rows]

    def recurring_findings(self, limit: int = 10) -> list[dict]:
        """Findings seen most often, grouped by fingerprint.

        A finding that keeps coming back is either a habit worth fixing
        or a false positive worth suppressing — either way the human
        should see it.
        """
        rows = self._conn.execute(
            "SELECT fingerprint, rule, severity, path, message,"
            " COUNT(*) AS occurrences, MAX(review_id) AS last_review_id"
            " FROM findings GROUP BY fingerprint"
            " ORDER BY occurrences DESC, fingerprint LIMIT ?",
            (max(1, limit),),
        ).fetchall()
        return [dict(row) for row in rows]

    def decisions(self, limit: int = 20) -> list[dict]:
        rows = self._conn.execute(
            "SELECT * FROM decisions ORDER BY id DESC LIMIT ?",
            (max(1, limit),),
        ).fetchall()
        return [dict(row) for row in rows]
