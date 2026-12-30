"""Unified-diff parser (``git diff`` and plain ``diff -u`` output).

The parser is deliberately small and dependency-free, but it handles the
cases that break naive line-splitting:

- new / deleted / renamed / binary files
- multiple hunks per file, with correct new-file line numbers
- added lines whose content itself starts with ``++`` or ``--`` (hunk
  line counts, not prefixes alone, decide when a hunk ends)
- ``\\ No newline at end of file`` markers
- plain unified diffs without ``diff --git`` headers
- malformed or unrelated lines, which are ignored rather than fatal
"""

from __future__ import annotations

import re

from .models import DiffFile, DiffLine, Hunk, ParsedDiff

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")
_GIT_HEADER_RE = re.compile(r"^diff --git a/(.+?) b/(.+)$")


def _clean_path(raw: str) -> str | None:
    """Normalise a ``---``/``+++`` path; ``/dev/null`` means absent."""
    path = raw.strip().split("\t")[0].strip()
    if path == "/dev/null":
        return None
    if len(path) >= 2 and path[0] == '"' and path[-1] == '"':
        path = path[1:-1]
    for prefix in ("a/", "b/"):
        if path.startswith(prefix):
            return path[len(prefix):]
    return path


def parse_unified_diff(text: str) -> ParsedDiff:
    """Parse unified-diff text into files, hunks, and numbered lines."""
    parsed = ParsedDiff(raw=text)
    current: DiffFile | None = None
    hunk: Hunk | None = None
    old_left = new_left = 0  # lines still expected in the current hunk
    old_lineno = new_lineno = 0

    def start_file(old_path: str | None, new_path: str | None) -> DiffFile:
        nonlocal current, hunk
        current = DiffFile(old_path=old_path, new_path=new_path)
        parsed.files.append(current)
        hunk = None
        return current

    for raw_line in text.splitlines():
        # Inside a hunk, consume lines by count first: an added line may
        # legitimately start with "+++" and must not be read as a header.
        if hunk is not None and (old_left > 0 or new_left > 0):
            if raw_line.startswith("\\"):
                continue  # "\ No newline at end of file"
            if raw_line.startswith("+"):
                hunk.lines.append(
                    DiffLine("added", raw_line[1:], new_lineno=new_lineno)
                )
                new_lineno += 1
                new_left -= 1
                continue
            if raw_line.startswith("-"):
                hunk.lines.append(
                    DiffLine("removed", raw_line[1:], old_lineno=old_lineno)
                )
                old_lineno += 1
                old_left -= 1
                continue
            # Context line (" " prefix, or a bare empty line from tools
            # that strip trailing whitespace).
            content = raw_line[1:] if raw_line.startswith(" ") else raw_line
            hunk.lines.append(
                DiffLine("context", content, old_lineno, new_lineno)
            )
            old_lineno += 1
            new_lineno += 1
            old_left -= 1
            new_left -= 1
            continue

        hunk = None
        git_match = _GIT_HEADER_RE.match(raw_line)
        if git_match:
            start_file(git_match.group(1), git_match.group(2))
            continue
        if raw_line.startswith("--- "):
            old_path = _clean_path(raw_line[4:])
            # Plain unified diff: a --- header after a completed file
            # starts a new file. Inside a git diff it refines the file
            # created by the "diff --git" header.
            if current is None or current.hunks or current.is_binary:
                start_file(old_path, None)
            else:
                current.old_path = old_path
                if old_path is None:
                    current.is_new = True
            continue
        if raw_line.startswith("+++ "):
            new_path = _clean_path(raw_line[4:])
            if current is None:
                start_file(None, new_path)
            else:
                current.new_path = new_path
                if new_path is None:
                    current.is_deleted = True
            continue
        if current is None:
            continue  # preamble / commit message / junk before first file
        if raw_line.startswith("new file mode"):
            current.is_new = True
        elif raw_line.startswith("deleted file mode"):
            current.is_deleted = True
        elif raw_line.startswith("rename from "):
            current.old_path = raw_line[len("rename from "):].strip()
            current.is_rename = True
        elif raw_line.startswith("rename to "):
            current.new_path = raw_line[len("rename to "):].strip()
            current.is_rename = True
        elif raw_line.startswith("Binary files") or raw_line.startswith(
            "GIT binary patch"
        ):
            current.is_binary = True
        else:
            hunk_match = _HUNK_RE.match(raw_line)
            if hunk_match:
                old_start = int(hunk_match.group(1))
                old_count = int(hunk_match.group(2) or 1)
                new_start = int(hunk_match.group(3))
                new_count = int(hunk_match.group(4) or 1)
                hunk = Hunk(
                    old_start=old_start,
                    old_count=old_count,
                    new_start=new_start,
                    new_count=new_count,
                    section=hunk_match.group(5).strip(),
                )
                current.hunks.append(hunk)
                old_left, new_left = old_count, new_count
                old_lineno, new_lineno = old_start, new_start
            # Anything else (index lines, mode changes, signatures) is
            # metadata we do not need; ignore it.

    # Drop phantom files created by stray headers with no content at all.
    parsed.files = [
        f for f in parsed.files if f.hunks or f.is_binary or f.is_rename
        or f.old_path or f.new_path
    ]
    return parsed
