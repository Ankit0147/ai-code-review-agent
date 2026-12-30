import io
import json
import unittest

from ai_code_review_agent.mcp_server import handle_request, serve_stdio
from ai_code_review_agent.memory import ReviewMemory
from tests.test_checks import make_diff


def rpc(method, params=None, request_id=1):
    request = {"jsonrpc": "2.0", "id": request_id, "method": method}
    if params is not None:
        request["params"] = params
    return request


def call_tool(memory, name, arguments):
    response = handle_request(
        rpc("tools/call", {"name": name, "arguments": arguments}), memory)
    return response["result"]


class McpTests(unittest.TestCase):
    def setUp(self):
        self.memory = ReviewMemory(":memory:")

    def tearDown(self):
        self.memory.close()

    def test_initialize_and_ping(self):
        response = handle_request(rpc("initialize", {}), self.memory)
        result = response["result"]
        self.assertEqual(result["serverInfo"]["name"],
                         "ai-code-review-agent")
        self.assertIn("no approve/merge tool", result["instructions"])
        self.assertEqual(handle_request(rpc("ping"), self.memory)["result"],
                         {})

    def test_tools_list_has_no_approve_or_merge_tool(self):
        response = handle_request(rpc("tools/list"), self.memory)
        names = [tool["name"] for tool in response["result"]["tools"]]
        self.assertEqual(names, ["review_diff", "recall_findings",
                                 "remember_decision"])
        for name in names:
            self.assertNotIn("approve", name)
            self.assertNotIn("merge", name)
        for tool in response["result"]["tools"]:
            self.assertEqual(tool["inputSchema"]["type"], "object")

    def test_review_diff_tool(self):
        diff = make_diff(['password = "correct-horse-99"'])
        result = call_tool(self.memory, "review_diff",
                           {"diff": diff, "title": "auth", "save": True})
        self.assertFalse(result["isError"])
        payload = result["structuredContent"]
        self.assertEqual(payload["title"], "auth")
        self.assertIsNotNone(payload["review_id"])
        rules = [f["rule"] for f in payload["findings"]]
        self.assertIn("hardcoded_secret", rules)
        self.assertNotIn("correct-horse-99", result["content"][0]["text"])

    def test_recall_findings_tool(self):
        call_tool(self.memory, "review_diff",
                  {"diff": make_diff(["# TODO: later"]), "save": True})
        result = call_tool(self.memory, "recall_findings",
                           {"query": "todo"})
        self.assertEqual(result["structuredContent"]["count"], 1)
        recurring = call_tool(self.memory, "recall_findings",
                              {"recurring": True})
        self.assertEqual(recurring["structuredContent"]["count"], 1)

    def test_remember_decision_requires_confirm(self):
        refused = call_tool(self.memory, "remember_decision",
                            {"decision": "approve", "review_id": 1})
        self.assertTrue(refused["isError"])
        self.assertIn("confirm=true", refused["content"][0]["text"])
        self.assertEqual(self.memory.decisions(), [])
        accepted = call_tool(self.memory, "remember_decision",
                             {"decision": "approve", "review_id": 1,
                              "confirm": True, "note": "human checked"})
        self.assertFalse(accepted["isError"])
        self.assertEqual(len(self.memory.decisions()), 1)
        self.assertIn("nothing was approved or merged",
                      accepted["content"][0]["text"])

    def test_suppression_via_mcp_affects_next_review(self):
        diff = make_diff(["# TODO: later"])
        first = call_tool(self.memory, "review_diff", {"diff": diff})
        fingerprint = first["structuredContent"]["findings"][0]["fingerprint"]
        call_tool(self.memory, "remember_decision",
                  {"decision": "suppress", "fingerprint": fingerprint,
                   "confirm": True})
        second = call_tool(self.memory, "review_diff", {"diff": diff})
        finding = second["structuredContent"]["findings"][0]
        self.assertTrue(finding["suppressed"])
        self.assertEqual(second["structuredContent"]["risk_score"], 0)

    def test_unknown_tool_method_and_arguments(self):
        self.assertTrue(call_tool(self.memory, "merge_pr", {})["isError"])
        self.assertTrue(call_tool(
            self.memory, "review_diff", {"diff": "x", "bogus": 1})["isError"])
        response = handle_request(rpc("no/such/method"), self.memory)
        self.assertEqual(response["error"]["code"], -32601)
        response = handle_request({"not": "jsonrpc"}, self.memory)
        self.assertEqual(response["error"]["code"], -32600)

    def test_notification_gets_no_response(self):
        request = {"jsonrpc": "2.0", "method": "notifications/initialized"}
        self.assertIsNone(handle_request(request, self.memory))

    def test_stdio_round_trip_and_parse_error(self):
        stdin = io.StringIO(
            json.dumps(rpc("initialize", {}, 1)) + "\n"
            + "this is not json\n"
            + json.dumps(rpc("tools/list", None, 2)) + "\n")
        stdout = io.StringIO()
        self.assertEqual(serve_stdio(self.memory, stdin, stdout), 0)
        lines = [json.loads(line) for line in stdout.getvalue().splitlines()]
        self.assertEqual(len(lines), 3)
        self.assertEqual(lines[1]["error"]["code"], -32700)
        self.assertEqual(lines[2]["id"], 2)


if __name__ == "__main__":
    unittest.main()
