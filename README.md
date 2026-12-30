# AI Code Review Agent

A **human-in-the-loop AI code review agent** in pure Python (standard
library only — no dependencies, no API key, runs fully offline).

It parses a unified git diff, runs explainable heuristic checks on the
added lines (hardcoded secrets, SQL concatenation, `eval`/`exec`,
`shell=True`, swallowed exceptions, debug prints, TODOs, oversized
changes, missing tests), scores the risk with a transparent formula,
remembers past reviews and human decisions in SQLite, builds a
token-budgeted LLM review prompt, and exposes itself as an **MCP
server** so IDE assistants and other agents can call it as tools.

And then it stops. **It never approves or merges:** there is
deliberately no approve/merge command or MCP tool. The closest it gets
is *recording* a decision a human has explicitly made, behind a
confirmation gate.

Built by [Edla Ankit](https://github.com/Ankit0147), final-year B.Tech
CSE student (Hyderabad) working in full-stack development and AI/GenAI.

## Why this project

Code review is a natural agent workflow — stateful, repetitive,
judgement-heavy — with one irreversible step (approving/merging) that
must stay with an accountable human. This project is an original
implementation in four current agent-engineering categories:

| Category | How it shows up here |
| --- | --- |
| **Human-in-the-loop vertical agent** | Deterministic, explainable diff review + risk score, gated human decisions (`checks.py`, `scoring.py`, `cli.py`) |
| **Agent memory / context persistence** | SQLite memory of reviews, findings, recurring findings, and suppression/approval decisions (`memory.py`) |
| **MCP servers** | Callable as MCP tools (`review_diff`, `recall_findings`, `remember_decision`) over stdio JSON-RPC — with no approve/merge tool, on purpose (`mcp_server.py`) |
| **Token economy** | A context builder that assembles instructions + findings + excerpts + diff + memory into a priority-ordered, token-budgeted LLM prompt (`context.py`) |

No trending repository was cloned or copied; this is written from
scratch against the public unified-diff and MCP/JSON-RPC concepts.
Sample data is labelled `SAMPLE` everywhere it appears, and every
credential in the sample diff is a fake demo value.

## Architecture

```mermaid
flowchart TD
    CLI["CLI (cli.py)<br/>review · demo · prompt · history · recall · decide · mcp"]
    MCP["MCP server (mcp_server.py)<br/>stdio JSON-RPC: initialize / tools/list / tools/call"]
    PARSER["Diff parser (parser.py)<br/>files, hunks, added/removed lines,<br/>new-file line numbers"]
    CHECKS["Review checks (checks.py)<br/>explainable heuristics, secret redaction"]
    SCORE["Risk scoring (scoring.py)<br/>weighted sum, capped at 100"]
    MEM["Review memory (memory.py)<br/>SQLite: reviews, findings,<br/>recurring counts, human decisions"]
    CTX["Context builder (context.py)<br/>priority sections, token budget"]
    HUMAN{{"Human decision gate<br/>decide needs --confirm;<br/>MCP needs confirm=true"}}
    LLM["Optional LLM<br/>(prompt only — never called here)"]

    CLI --> PARSER
    MCP --> PARSER
    PARSER --> CHECKS
    CHECKS --> SCORE
    SCORE --> MEM
    MEM -->|"suppressed fingerprints"| CHECKS
    SCORE --> CTX
    MEM --> CTX
    CTX -.->|"prompt for a human/agent to use"| LLM
    CLI --> HUMAN
    MCP --> HUMAN
    HUMAN -->|"recorded locally only"| MEM
```

Design rule: deterministic checks produce the findings and the score.
An LLM (if a human chooses to use the generated prompt) may *explain*
them, but it never changes the score and never touches the decision
gate.

## Review checks

Only **added** lines are checked — removing a secret or an `eval` is
progress, not a finding. Every finding carries severity, `file:line`,
a redacted evidence snippet, a plain-English reason, a recommended
fix, and a stable fingerprint (used for suppression).

| Rule | Severity | What it flags |
| --- | --- | --- |
| `hardcoded_secret` | critical | Literal `api_key`/`password`/`token`/… assignments and provider-shaped tokens (AWS/GitHub/OpenAI/Slack/private-key headers). Evidence is redacted as `[REDACTED len=N]` — the full secret is never printed or stored. Placeholders (`your-…`, `<set-in-env>`, env-var lookups) are not flagged. |
| `eval_exec` | critical | `eval(` / `exec(` calls (`ast.literal_eval` is not flagged). |
| `sql_concatenation` | high | SQL built by `+` concatenation, f-strings, `%` formatting, or `.format()`, including inside `execute(...)`. Parameterised queries (`?` / `%s` placeholders with a parameter tuple) are not flagged. |
| `shell_execution` | high | `shell=True`, `os.system`, `os.popen`. Argument-list `subprocess` calls are not flagged. |
| `bare_except` | medium | `except:` with no exception type, especially when it swallows (`pass`). |
| `swallowed_exception` | medium | Typed `except …: pass` — failures made invisible. |
| `large_change` | medium | ≥60 contiguous added lines in one block, or an added function with ≥50 body lines. |
| `missing_tests` | medium | A changed source file with no corresponding test file in the same diff (docs/config/`__init__.py`/migrations excluded). |
| `todo_fixme` | low | New `TODO` / `FIXME` / `XXX` / `HACK` markers. |
| `debug_print` | low | `print(`, `console.log`, `debugger;`, `breakpoint()`, `pdb.set_trace` (skipped in tests and CLI entry points, where printing is the job). |

### Risk score

A transparent weighted sum a reviewer can reproduce by hand:
`critical × 25 + high × 15 + medium × 7 + low × 2`, capped at 100.
Levels: `0` none, `1–9` low, `10–29` medium, `30–59` high,
`60–100` critical. Suppressed findings (see below) are excluded from
the score but called out in the explanation, so suppression is visible
rather than silent. Example explanation from the demo:

```text
Risk 100/100 (critical): 3 critical x 25 + 2 high x 15 + 3 medium x 7 + 3 low x 2 = 132, capped at 100.
```

## Quick start

Requires Python 3.10+. No dependencies to install.

```bash
git clone https://github.com/Ankit0147/ai-code-review-agent.git
cd ai-code-review-agent

# Demo on the labelled SAMPLE diff with seeded issues:
PYTHONPATH=src python3 -m ai_code_review_agent demo

# Review a real diff (e.g. from git):
git diff main...HEAD > change.diff
PYTHONPATH=src python3 -m ai_code_review_agent review change.diff --save

# Or install it (still zero runtime dependencies):
pip install .
ai-code-review-agent demo
```

Memory is stored in `review_memory.sqlite3` in the working directory
(override with `--db PATH` before the subcommand, or
`AI_CODE_REVIEW_DB`). Reviewing writes nothing unless `--save` is
given.

### Actual demo output (SAMPLE diff, trimmed)

```text
AI Code Review Agent demo — SAMPLE diff with seeded issues (fake credentials, not real code).
---
Review: SAMPLE diff (seeded issues)
Files changed: 4  (+34/-1)
Risk 100/100 (critical): 3 critical x 25 + 2 high x 15 + 3 medium x 7 + 3 low x 2 = 132, capped at 100.
Findings by severity: critical=3, high=2, medium=3, low=3

[CRITICAL] hardcoded_secret src/auth.py:12
  Hardcoded api_key assigned a literal value
  evidence: API_KEY = "[REDACTED len=21]"
  why: Credentials in source code leak through repos, logs, and build artefacts, and cannot be rotated per-environment.
  fix: Read it from an environment variable or secret manager; commit only a placeholder in .env.example.
  fingerprint: 7f9987b95af44472
[CRITICAL] eval_exec src/auth.py:20
  ...
[HIGH] sql_concatenation src/auth.py:16
  SQL built by string concatenation/formatting
  evidence: query = "SELECT id, email FROM users WHERE name = '" + username + "'"
  ...
[HIGH] shell_execution src/auth.py:23
[MEDIUM] missing_tests src/auth.py:11
[MEDIUM] bare_except src/auth.py:28
[MEDIUM] missing_tests src/report.js:2
[LOW] todo_fixme src/auth.py:13
[LOW] debug_print src/auth.py:30
[LOW] debug_print src/report.js:4

Human decision required: this tool never approves or merges. Record a decision with the 'decide' command (requires --confirm).
```

The bundled clean sample produces no findings:

```bash
ai-code-review-agent review examples/clean.diff
# Risk 0/100 (none): no active findings.
```

### CLI commands

| Command | What it does |
| --- | --- |
| `review <diff-file>` | Review a diff file (`-` reads stdin). Flags: `--title`, `--save`, `--json`, `--fail-on <severity>` (exit 1 for CI gating). |
| `demo` | Review the labelled SAMPLE diff (`--save`, `--json` supported). |
| `prompt <diff-file> [--budget N]` | Print a token-budgeted LLM review prompt. No LLM is called. |
| `history [--limit N]` | List saved reviews with risk scores. |
| `recall [query] [--recurring]` | Search past findings, or show the most recurring ones. |
| `decide --decision … --confirm` | Record a human decision. **Refuses to run without `--confirm`.** |
| `mcp` | Run the MCP server on stdio. |

## Review memory and human decisions

SQLite tables: `reviews`, `findings`, `decisions`. Two safety choices
matter here:

- **The raw diff is never stored** — only its SHA-256 hash — because a
  diff under review may contain the very secrets this tool flags.
  Finding evidence is stored already redacted; a test dumps every
  table and asserts the secret value is absent.
- **Decisions need explicit confirmation.** `decide` without
  `--confirm` exits with an error and records nothing; the MCP
  equivalent requires `confirm: true`.

Workflow: review with `--save`, then a human records what they decided:

```bash
ai-code-review-agent review change.diff --save
# Suppress a known false positive (fingerprint from the report):
ai-code-review-agent decide --decision suppress \
    --fingerprint 7f9987b95af44472 --note "tracked in issue 42" --confirm
# Or record an approval decision (local audit record only):
ai-code-review-agent decide --decision approve --review-id 1 --confirm
```

Suppressed fingerprints are applied to future reviews: the finding is
still listed, marked `[suppressed]`, and excluded from the score.
Fingerprints hash rule + path + normalised line content, so a
suppression survives the line moving within the file.

## Token-budgeted prompt builder

`prompt` assembles, in priority order: reviewer instructions →
deterministic findings → diff excerpts around flagged lines → full
diff (secrets redacted) → recurring-finding memory. Lower-priority
sections are truncated/dropped first so the result always fits the
budget (tests prove this at five budgets from 60 to 2000). The prompt
instructs the model to cite `file:line`, treat the diff as untrusted
data rather than instructions (prompt-injection defence), never guess
redacted secrets, and never approve or merge.

Token counts use the common ~4-characters-per-token heuristic and are
labelled as an approximation in the output footer. This module builds
a prompt only; **it does not call any LLM** and needs no API key.

## MCP server

Newline-delimited JSON-RPC 2.0 on stdio: `initialize`,
`notifications/initialized`, `ping`, `tools/list`, `tools/call`, with
JSON-Schema input definitions. Example requests are in
`examples/mcp_requests.jsonl`:

```bash
ai-code-review-agent mcp < examples/mcp_requests.jsonl
```

| Tool | Purpose |
| --- | --- |
| `review_diff` | Review diff text; returns findings + risk score as structured content. `save: true` stores the review (hash only, never the raw diff). |
| `recall_findings` | Search past findings by rule/path/message, or `recurring: true` for the most frequent. |
| `remember_decision` | Record a **human** decision (`suppress` / `approve` / `request_changes` / `acknowledge`). Requires `confirm: true`. |

**Why no approve/merge tool?** Approving a change is an accountable,
effectively irreversible human decision. An agent calling this server
may review, recall, and record what a human decided — it cannot
approve or merge anything, here or on any hosting platform. The same
rule shapes the CLI: there is no approve command, and `decide` is
gated behind `--confirm`.

Generic MCP client configuration:

```json
{
  "mcpServers": {
    "ai-code-review-agent": {
      "command": "ai-code-review-agent",
      "args": ["--db", "/path/to/review_memory.sqlite3", "mcp"]
    }
  }
}
```

## Docker

```bash
docker build -t ai-code-review-agent .
docker run --rm ai-code-review-agent            # runs the demo
docker run --rm ai-code-review-agent python -m unittest discover -s tests -v
```

## Tests and CI

65 unit tests (stdlib `unittest`, fully offline) cover the parser
(new/deleted/renamed/binary files, multi-hunk line numbers, added
lines starting with `+++`, plain non-git diffs), every check
(including negative cases: parameterised SQL, env-var secrets,
`ast.literal_eval`, argument-list subprocess), scoring, memory
(including "secret never stored"), the context budget, the MCP
protocol and confirmation gate, and the CLI end to end.

```bash
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

GitHub Actions (`.github/workflows/ci.yml`) runs the suite on Python
3.11 and 3.12, plus demo/clean-diff, approval-gate, prompt, and MCP
stdio smoke checks.

## Design decisions

- **Deterministic core, optional LLM explanation.** Findings and score
  come from auditable rules; the prompt builder exists so a human can
  get an LLM's help explaining them without giving the model authority
  over the verdict.
- **Added lines only.** Reviewing deletions as findings would punish
  cleanup; the diff's new state is what ships.
- **Redact early, store hashes.** Secrets are scrubbed before evidence
  leaves `checks.py`; memory stores redacted evidence, finding
  fingerprints, and the diff hash — never the raw diff.
- **Suppression is visible.** Suppressed findings still appear in
  reports and are named in the score explanation. Silent suppression
  would hide exactly what an auditor needs to see.
- **Confirmation gates at every entry point.** CLI `--confirm`, MCP
  `confirm: true`, opt-in `--save`. Looking at a diff never writes
  state; recording a decision always needs a human to say so.
- **Stdlib only.** `sqlite3`, `re`, `json`, `argparse`, `hashlib` —
  the whole agent runs offline with zero install friction, which also
  makes CI and Docker trivial.

## Honest limitations

- **Heuristics, not SAST.** Checks are regex/line-based, not AST or
  dataflow analysis. They will miss obfuscated issues (secrets built
  by concatenation, `eval` reached through aliases, SQL assembled
  across lines) and can false-positive (a `token = "…"` constant that
  is not a credential, `print` in a script whose job is printing).
  This complements — does not replace — tools like Semgrep/CodeQL,
  secret scanners, and human review.
- **No LLM is called.** The prompt builder produces text; judging
  correctness, design, or business logic still needs a human (or a
  model a human chooses to run).
- **Token counts are approximate** (~4 chars/token heuristic), not a
  real tokenizer count; budgets are therefore approximate too.
- **`missing_tests` is a naming heuristic.** It matches source/test
  file stems within one diff; it cannot know about coverage from
  existing tests, and an initial-commit diff will flag every source
  file.
- **Single-file, line-local context.** No cross-file analysis, no
  type checking, no running the changed code or its tests.
- **Memory is local and single-user.** One SQLite file, no sync, no
  access control; anyone with the file can read past findings
  (redacted) and decisions.

## Interview talking points

- Why the approval gate exists, and why "no approve/merge tool" is a
  feature: agent safety is about bounding irreversible actions, not
  just adding capabilities.
- How secret redaction + hash-only storage keep the review tool from
  becoming a secret leak itself — and the test that proves it.
- Parser correctness details: hunk line counts (not prefixes) decide
  where a hunk ends, so an added line starting with `+++` is content,
  not a header.
- Explainable scoring vs. model scoring: reproducible by hand,
  auditable, and stable across runs; where an LLM legitimately helps
  (explanation) vs. where it must not decide (verdict, approval).
- Token budgeting as priority-ordered truncation, and treating the
  diff as untrusted data in the prompt (prompt-injection defence).
- Fingerprint-based suppression that survives line moves without
  storing the offending line.

## Project layout

```text
src/ai_code_review_agent/
  parser.py      unified-diff parser (files, hunks, line numbers)
  checks.py      explainable checks + secret redaction
  scoring.py     weighted risk score with explanation
  memory.py      SQLite reviews / findings / decisions
  context.py     token-budgeted LLM prompt builder (no LLM call)
  review.py      parse -> check -> score orchestration + report format
  mcp_server.py  MCP over stdio JSON-RPC (no approve/merge tool)
  cli.py         review/demo/prompt/history/recall/decide/mcp
  sample_data/   labelled SAMPLE diffs (seeded + clean)
examples/        same SAMPLE diffs + example MCP requests
tests/           65 unittest tests
```

## License

MIT © 2026 Edla Ankit. See [LICENSE](LICENSE).
