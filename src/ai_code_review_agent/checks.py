"""Explainable, heuristic review checks over the added lines of a diff.

These are regex/line heuristics, not an AST or SAST engine — see the
README's limitations section. Every check therefore carries a plain
reason and a recommendation, and severities are tuned so a human can
quickly confirm or dismiss each finding. Only *added* lines are checked:
removing a secret or an ``eval`` is progress, not a finding.

Secret handling: evidence snippets are scrubbed before they leave this
module. A finding never echoes a full secret value, and memory stores
only a SHA-256 fingerprint of the offending line, never the line itself.
"""

from __future__ import annotations

import hashlib
import re

from .models import DiffFile, Finding, ParsedDiff, SEVERITY_RANK

# --------------------------------------------------------------------------
# Secret detection + redaction
# --------------------------------------------------------------------------

_SECRET_ASSIGN_RE = re.compile(
    r"(?i)\b(api[_-]?key|secret(?:[_-]?key)?|client[_-]?secret|password|"
    r"passwd|pwd|access[_-]?token|auth[_-]?token|token|private[_-]?key)\b"
    r"\s*[:=]\s*(['\"])((?:(?!\2).){8,})\2"
)
_PROVIDER_SECRET_RES = [
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                      # AWS access key id
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b"),            # GitHub token
    re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"),          # GitHub fine-grained PAT
    re.compile(r"\bsk-[A-Za-z0-9]{20,}\b"),                   # OpenAI-style key
    re.compile(r"\bxox[baprs]-[A-Za-z0-9-]{10,}\b"),          # Slack token
    re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----"),
]
# Values that are obviously placeholders, not real credentials.
_PLACEHOLDER_MARKERS = (
    "example", "sample", "fake", "placeholder", "changeme", "change-me",
    "your-", "your_", "xxx", "redacted", "<", "${", "{{", "os.environ",
    "getenv", "none", "null", "todo",
)


def _is_placeholder(value: str) -> bool:
    lowered = value.lower()
    if any(marker in lowered for marker in _PLACEHOLDER_MARKERS):
        return True
    return len(set(value)) <= 2  # "aaaaaaaa", "12121212", ...


def scrub_secrets(text: str) -> str:
    """Replace secret values in a snippet with ``[REDACTED len=N]``."""
    def _assign_repl(match: re.Match) -> str:
        value = match.group(3)
        if _is_placeholder(value):
            return match.group(0)
        return match.group(0).replace(value, f"[REDACTED len={len(value)}]")

    scrubbed = _SECRET_ASSIGN_RE.sub(_assign_repl, text)
    for pattern in _PROVIDER_SECRET_RES:
        scrubbed = pattern.sub(
            lambda m: f"[REDACTED len={len(m.group(0))}]", scrubbed
        )
    return scrubbed


def _evidence(content: str) -> str:
    snippet = scrub_secrets(content.strip())
    return snippet[:117] + "..." if len(snippet) > 120 else snippet


def _fingerprint(rule: str, path: str, content: str) -> str:
    """Stable id for a finding: hash only, so suppressions survive line
    moves without storing the (possibly secret-bearing) line itself."""
    normalised = " ".join(content.strip().split())
    return hashlib.sha256(f"{rule}|{path}|{normalised}".encode()).hexdigest()[:16]


def _finding(rule, severity, diff_file, line_no, content, message, reason,
             recommendation) -> Finding:
    return Finding(
        rule=rule,
        severity=severity,
        path=diff_file.path,
        line=line_no,
        message=message,
        reason=reason,
        recommendation=recommendation,
        evidence=_evidence(content),
        fingerprint=_fingerprint(rule, diff_file.path, content),
    )


# --------------------------------------------------------------------------
# Individual line checks: (rule, severity, pattern, message, reason, fix)
# --------------------------------------------------------------------------

_SQL = r"(?:SELECT\b.*\bFROM|INSERT\s+INTO|DELETE\s+FROM|DROP\s+TABLE|UPDATE\s+\w+\s+SET)"
# (["'])(?:(?!\1).)* matches a quoted string while allowing the *other*
# quote character inside it, e.g. "... WHERE name = '" + username.
_QUOTED_SQL = rf"""(?i)(["'])(?:(?!\1).)*{_SQL}(?:(?!\1).)*\1"""
_SQL_PATTERNS = [
    re.compile(rf"""(?i)\bf(["'])(?:(?!\1).)*{_SQL}(?:(?!\1).)*\{{"""),  # f-string SQL
    re.compile(_QUOTED_SQL + r"\s*\+"),                                  # "SELECT ..." + x
    re.compile(rf"(?i)\+\s*['\"][^'\"]*{_SQL}"),                         # x + "SELECT ..."
    re.compile(_QUOTED_SQL + r"\s*%\s*[\(\w]"),                          # "SELECT ..." % x
    re.compile(_QUOTED_SQL + r"\s*\.format\s*\("),                       # "SELECT ...".format(
    re.compile(r"(?i)\b(?:execute|executemany|executescript)\s*\([^)]*"
               r"(?:\+|\.format\s*\(|\bf['\"])"),                       # execute("..." + x)
]

_LINE_CHECKS = [
    (
        "eval_exec", "critical",
        re.compile(r"(?<![\w.])(?:eval|exec)\s*\("),
        "Use of eval/exec on added line",
        "eval/exec executes arbitrary code; if any part of the input is "
        "user-controlled this is remote code execution.",
        "Replace with a safe parser (json.loads, ast.literal_eval) or an "
        "explicit dispatch table.",
    ),
    (
        "shell_execution", "high",
        re.compile(r"\bshell\s*=\s*True\b|\bos\.system\s*\(|\bos\.popen\s*\("
                   r"|\bcommands\.getoutput\s*\("),
        "Shell command execution (shell=True / os.system)",
        "Running through a shell makes argument quoting the caller's "
        "problem and enables command injection from untrusted input.",
        "Use subprocess with an argument list and shell=False, and "
        "validate any user-supplied arguments.",
    ),
    (
        "todo_fixme", "low",
        re.compile(r"\b(?:TODO|FIXME|XXX|HACK)\b"),
        "TODO/FIXME marker added",
        "New TODO/FIXME markers tend to become permanent; reviewers "
        "should confirm this one is tracked somewhere.",
        "Link an issue/ticket in the comment, or finish the work in "
        "this change.",
    ),
]

_DEBUG_RE = re.compile(
    r"(?<![\w.])print\s*\(|\bconsole\.(?:log|debug)\s*\(|\bdebugger\s*;"
    r"|\bpdb\.set_trace\s*\(|(?<![\w.])breakpoint\s*\("
)
_BARE_EXCEPT_RE = re.compile(r"^\s*except\s*:")
_EXCEPT_RE = re.compile(r"^\s*except\b[^:]*:\s*(pass\s*)?$")


def _is_test_path(path: str) -> bool:
    lowered = path.lower()
    name = lowered.rsplit("/", 1)[-1]
    return (
        "/tests/" in f"/{lowered}" or "/test/" in f"/{lowered}"
        or name.startswith("test_") or name.endswith("_test.py")
        or ".test." in name or ".spec." in name or name == "conftest.py"
    )


def _check_secret(diff_file: DiffFile, line) -> Finding | None:
    for pattern in _PROVIDER_SECRET_RES:
        if pattern.search(line.content):
            return _finding(
                "hardcoded_secret", "critical", diff_file, line.new_lineno,
                line.content,
                "Possible provider credential committed in code",
                "A token/key-shaped string was added. Anything committed "
                "to git history must be treated as compromised, even if "
                "later removed.",
                "Revoke/rotate the credential, load it from an environment "
                "variable or secret manager, and purge it from history.",
            )
    match = _SECRET_ASSIGN_RE.search(line.content)
    if match and not _is_placeholder(match.group(3)):
        return _finding(
            "hardcoded_secret", "critical", diff_file, line.new_lineno,
            line.content,
            f"Hardcoded {match.group(1).lower()} assigned a literal value",
            "Credentials in source code leak through repos, logs, and "
            "build artefacts, and cannot be rotated per-environment.",
            "Read it from an environment variable or secret manager; "
            "commit only a placeholder in .env.example.",
        )
    return None


def _check_sql(diff_file: DiffFile, line) -> Finding | None:
    if any(pattern.search(line.content) for pattern in _SQL_PATTERNS):
        return _finding(
            "sql_concatenation", "high", diff_file, line.new_lineno,
            line.content,
            "SQL built by string concatenation/formatting",
            "Interpolating values into SQL text is the classic SQL "
            "injection vector; quoting by hand is easy to get wrong.",
            "Use parameterised queries (placeholders + a parameter "
            "tuple) so values never become SQL syntax.",
        )
    return None


# --------------------------------------------------------------------------
# Structural checks: large blocks/functions, missing tests
# --------------------------------------------------------------------------

_SOURCE_EXTS = (".py", ".js", ".ts", ".jsx", ".tsx", ".java", ".go",
                ".rb", ".php", ".cs", ".c", ".cpp")
_NON_SOURCE_NAMES = {"__init__.py", "conftest.py", "setup.py", "manage.py"}


def _check_large_changes(diff_file, block_threshold, function_threshold):
    findings = []
    for hunk in diff_file.hunks:
        run: list = []
        runs = []
        for line in hunk.lines:
            if line.kind == "added":
                run.append(line)
            else:
                if run:
                    runs.append(run)
                run = []
        if run:
            runs.append(run)
        for block in runs:
            if len(block) >= block_threshold:
                first = block[0]
                findings.append(_finding(
                    "large_change", "medium", diff_file, first.new_lineno,
                    first.content,
                    f"Very large added block ({len(block)} contiguous lines)",
                    "Large unbroken additions are hard to review carefully "
                    "and often mix several changes into one.",
                    "Split into smaller, separately reviewable commits or "
                    "extract helpers/data into their own modules.",
                ))
    # Large added functions: a def whose added body runs long.
    added = diff_file.added_lines
    for index, line in enumerate(added):
        match = re.match(r"^(\s*)(?:async\s+)?def\s+(\w+)\s*\(", line.content)
        if not match:
            continue
        indent = len(match.group(1))
        body = 0
        for following in added[index + 1:]:
            if not following.content.strip():
                continue
            following_indent = len(following.content) - len(
                following.content.lstrip())
            if following_indent <= indent:
                break
            body += 1
        if body >= function_threshold:
            findings.append(_finding(
                "large_change", "medium", diff_file, line.new_lineno,
                line.content,
                f"Large added function '{match.group(2)}' ({body} body lines)",
                "Long functions accumulate responsibilities and are hard "
                "to test in isolation.",
                "Extract cohesive steps into named helper functions with "
                "their own tests.",
            ))
    return findings


def _check_missing_tests(parsed: ParsedDiff) -> list[Finding]:
    test_paths = [f.path for f in parsed.files if _is_test_path(f.path)]
    findings = []
    for diff_file in parsed.files:
        path = diff_file.path
        name = path.rsplit("/", 1)[-1]
        if (
            diff_file.is_deleted or diff_file.is_binary
            or diff_file.additions == 0
            or not path.lower().endswith(_SOURCE_EXTS)
            or _is_test_path(path) or name in _NON_SOURCE_NAMES
            or "/migrations/" in f"/{path}"
        ):
            continue
        stem = name.rsplit(".", 1)[0].lower()
        has_test = any(
            stem == re.sub(r"^(test_|.*/)", "",
                           tp.rsplit("/", 1)[-1].lower()).split(".")[0]
            .removesuffix("_test")
            or stem in tp.lower()
            for tp in test_paths
        )
        if not has_test:
            first = next(
                (line for line in diff_file.added_lines
                 if line.content.strip()),
                diff_file.added_lines[0])
            findings.append(_finding(
                "missing_tests", "medium", diff_file, first.new_lineno,
                first.content,
                f"Source file changed without a corresponding test file "
                f"in this diff ({path})",
                "Behaviour changes without test changes are where "
                "regressions slip through review unnoticed.",
                f"Add or update tests for '{stem}' in the same change, "
                "or note in the PR why existing coverage already covers it.",
            ))
    return findings


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def run_checks(
    parsed: ParsedDiff,
    suppressed_fingerprints: set[str] | None = None,
    large_block_threshold: int = 60,
    large_function_threshold: int = 50,
) -> list[Finding]:
    """Run every check; findings sorted by severity, then location."""
    suppressed = suppressed_fingerprints or set()
    findings: list[Finding] = []

    for diff_file in parsed.files:
        if diff_file.is_deleted or diff_file.is_binary:
            continue
        for hunk in diff_file.hunks:
            for position, line in enumerate(hunk.lines):
                if line.kind != "added":
                    continue
                content = line.content
                for check in (_check_secret, _check_sql):
                    finding = check(diff_file, line)
                    if finding:
                        findings.append(finding)
                for rule, severity, pattern, message, reason, fix in _LINE_CHECKS:
                    if pattern.search(content):
                        findings.append(_finding(
                            rule, severity, diff_file, line.new_lineno,
                            content, message, reason, fix))
                # Debug output: skip tests (prints are normal there) and
                # CLI entry points (printing is their job).
                name = diff_file.path.rsplit("/", 1)[-1]
                if (
                    _DEBUG_RE.search(content)
                    and not _is_test_path(diff_file.path)
                    and name not in ("cli.py", "__main__.py")
                ):
                    findings.append(_finding(
                        "debug_print", "low", diff_file, line.new_lineno,
                        content,
                        "Debug print / breakpoint left in added code",
                        "Leftover debug output pollutes logs and can leak "
                        "internal values in production.",
                        "Remove it, or convert it to structured logging at "
                        "an appropriate level.",
                    ))
                # Exception handling: bare except, and swallowed errors.
                next_content = ""
                if position + 1 < len(hunk.lines):
                    next_content = hunk.lines[position + 1].content.strip()
                except_match = _EXCEPT_RE.match(content)
                if _BARE_EXCEPT_RE.match(content):
                    swallowed = bool(except_match and except_match.group(1)) \
                        or next_content == "pass"
                    findings.append(_finding(
                        "bare_except", "medium", diff_file, line.new_lineno,
                        content,
                        "Bare 'except:' catches every exception"
                        + (" and swallows it" if swallowed else ""),
                        "A bare except also catches KeyboardInterrupt/"
                        "SystemExit and hides programming errors; "
                        "swallowing it makes failures invisible.",
                        "Catch the specific exception type, and log or "
                        "re-raise instead of passing silently.",
                    ))
                elif except_match and (except_match.group(1)
                                       or next_content == "pass"):
                    findings.append(_finding(
                        "swallowed_exception", "medium", diff_file,
                        line.new_lineno, content,
                        "Exception caught and silently swallowed (pass)",
                        "Silently ignoring an exception turns a visible "
                        "failure into corrupt state or a mystery bug later.",
                        "Log the exception with context, handle the "
                        "specific case, or let it propagate.",
                    ))
        findings.extend(_check_large_changes(
            diff_file, large_block_threshold, large_function_threshold))

    findings.extend(_check_missing_tests(parsed))

    for finding in findings:
        finding.suppressed = finding.fingerprint in suppressed
    findings.sort(key=lambda f: (SEVERITY_RANK[f.severity], f.path,
                                 f.line or 0, f.rule))
    return findings
