"""MCP server over stdio (newline-delimited JSON-RPC 2.0).

Implements ``initialize``, ``notifications/initialized``, ``ping``,
``tools/list`` and ``tools/call`` so IDE assistants and other agents can
use the reviewer as tools.

Deliberate omission: there is **no approve/merge tool**. Approving a
change is an irreversible, accountable human decision; an agent calling
this server may review a diff, recall past findings, and *record* a
decision a human has made (``remember_decision``, which requires
``confirm: true``) — but it cannot approve or merge anything, here or
on any hosting platform. The same rule shapes the CLI's ``--confirm``
gate.
"""

from __future__ import annotations

import json
import sys
from typing import TextIO

from . import __version__
from .memory import DECISIONS, ReviewMemory
from .review import review_diff_text

PROTOCOL_VERSION = "2024-11-05"

TOOLS = [
    {
        "name": "review_diff",
        "description": (
            "Review a unified git diff with deterministic, explainable "
            "checks (secrets, SQL concatenation, eval/exec, shell "
            "execution, swallowed exceptions, debug prints, TODOs, large "
            "changes, missing tests). Returns findings with file:line "
            "references and a risk score. Secret values are redacted. "
            "Set save=true to store the review in memory; the raw diff "
            "is never stored, only its hash."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "diff": {"type": "string",
                         "description": "Unified diff text to review."},
                "title": {"type": "string",
                          "description": "Human-readable review title."},
                "save": {"type": "boolean", "default": False,
                         "description": "Store this review in memory."},
            },
            "required": ["diff"],
            "additionalProperties": False,
        },
    },
    {
        "name": "recall_findings",
        "description": (
            "Recall past findings from review memory, optionally filtered "
            "by a query matched against rule, path, and message. With "
            "recurring=true, returns the most frequently recurring "
            "findings instead."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "default": ""},
                "limit": {"type": "integer", "default": 20,
                          "minimum": 1, "maximum": 200},
                "recurring": {"type": "boolean", "default": False},
            },
            "additionalProperties": False,
        },
    },
    {
        "name": "remember_decision",
        "description": (
            "Record a HUMAN decision (suppress / approve / "
            "request_changes / acknowledge) in local review memory. "
            "Requires confirm=true, passed only after the human has "
            "explicitly decided. This records the decision locally for "
            "audit and future suppression; it does not approve or merge "
            "anything on any platform — there is intentionally no such "
            "tool."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "decision": {"type": "string", "enum": list(DECISIONS)},
                "fingerprint": {"type": "string",
                                "description": "Finding fingerprint "
                                               "(required for suppress)."},
                "review_id": {"type": "integer",
                              "description": "Saved review id the "
                                             "decision applies to."},
                "note": {"type": "string", "default": ""},
                "confirm": {"type": "boolean",
                            "description": "Must be true: explicit human "
                                           "confirmation of the decision."},
            },
            "required": ["decision", "confirm"],
            "additionalProperties": False,
        },
    },
]


def _result(request_id, result: dict) -> dict:
    return {"jsonrpc": "2.0", "id": request_id, "result": result}


def _error(request_id, code: int, message: str) -> dict:
    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": code, "message": message}}


def _tool_result(payload: dict, is_error: bool = False) -> dict:
    return {
        "content": [{"type": "text",
                     "text": json.dumps(payload, indent=2)}],
        "structuredContent": payload,
        "isError": is_error,
    }


def _call_tool(name: str, arguments: dict, memory: ReviewMemory) -> dict:
    if not isinstance(arguments, dict):
        return _tool_result({"error": "arguments must be an object"}, True)
    known = {tool["name"]: set(tool["inputSchema"]["properties"])
             for tool in TOOLS}
    if name not in known:
        return _tool_result({"error": f"unknown tool: {name}"}, True)
    unknown_args = set(arguments) - known[name]
    if unknown_args:
        return _tool_result(
            {"error": f"unknown argument(s): {', '.join(sorted(unknown_args))}"},
            True)

    try:
        if name == "review_diff":
            diff = arguments.get("diff")
            if not isinstance(diff, str) or not diff.strip():
                return _tool_result(
                    {"error": "diff (non-empty string) is required"}, True)
            result = review_diff_text(
                diff,
                title=str(arguments.get("title") or "MCP review"),
                memory=memory,
                save=bool(arguments.get("save", False)),
            )
            return _tool_result(result.to_dict())

        if name == "recall_findings":
            limit = int(arguments.get("limit", 20))
            if arguments.get("recurring"):
                rows = memory.recurring_findings(limit=limit)
            else:
                rows = memory.recall_findings(
                    query=str(arguments.get("query", "")), limit=limit)
            return _tool_result({"findings": rows, "count": len(rows)})

        if name == "remember_decision":
            if arguments.get("confirm") is not True:
                return _tool_result(
                    {"error": "refused: remember_decision requires "
                              "confirm=true from an explicit human "
                              "decision; nothing was recorded"}, True)
            decision_id = memory.record_decision(
                decision=str(arguments.get("decision", "")),
                fingerprint=arguments.get("fingerprint"),
                review_id=arguments.get("review_id"),
                note=str(arguments.get("note", "")),
            )
            return _tool_result({
                "decision_id": decision_id,
                "decision": arguments.get("decision"),
                "recorded": True,
                "note": "Recorded in local review memory only; nothing "
                        "was approved or merged on any platform.",
            })
    except (ValueError, TypeError) as exc:
        return _tool_result({"error": str(exc)}, True)
    return _tool_result({"error": f"unhandled tool: {name}"}, True)


def handle_request(request: dict, memory: ReviewMemory) -> dict | None:
    """Handle one JSON-RPC request; returns None for notifications."""
    if not isinstance(request, dict) or request.get("jsonrpc") != "2.0":
        return _error(None, -32600, "Invalid Request: expected JSON-RPC 2.0")
    method = request.get("method", "")
    request_id = request.get("id")
    params = request.get("params") or {}

    if method.startswith("notifications/"):
        return None
    if method == "initialize":
        return _result(request_id, {
            "protocolVersion": PROTOCOL_VERSION,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "ai-code-review-agent",
                           "version": __version__},
            "instructions": (
                "Deterministic, explainable code review over a unified "
                "diff. There is deliberately no approve/merge tool: "
                "recording a human decision (remember_decision) is the "
                "closest this server gets to approval, and it requires "
                "confirm=true."
            ),
        })
    if method == "ping":
        return _result(request_id, {})
    if method == "tools/list":
        return _result(request_id, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name", "")
        return _result(request_id,
                       _call_tool(name, params.get("arguments") or {},
                                  memory))
    return _error(request_id, -32601, f"Method not found: {method}")


def serve_stdio(memory: ReviewMemory,
                stdin: TextIO | None = None,
                stdout: TextIO | None = None) -> int:
    """Read newline-delimited JSON-RPC requests until EOF."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError:
            response = _error(None, -32700, "Parse error: invalid JSON")
        else:
            response = handle_request(request, memory)
        if response is not None:
            stdout.write(json.dumps(response) + "\n")
            stdout.flush()
    return 0
