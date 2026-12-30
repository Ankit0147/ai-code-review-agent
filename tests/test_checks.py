import unittest

from ai_code_review_agent.checks import run_checks, scrub_secrets
from ai_code_review_agent.parser import parse_unified_diff
from ai_code_review_agent.review import review_diff_text


def make_diff(added, path="src/app.py", removed=(), with_test=True):
    """Build a valid one-hunk diff; by default add a matching test file
    so the missing_tests check stays silent unless it is under test."""
    lines = [" ctx"] + [f"-{line}" for line in removed] \
        + [f"+{line}" for line in added]
    old_count = 1 + len(removed)
    new_count = 1 + len(added)
    diff = (f"diff --git a/{path} b/{path}\n--- a/{path}\n+++ b/{path}\n"
            f"@@ -1,{old_count} +1,{new_count} @@\n" + "\n".join(lines) + "\n")
    if with_test:
        stem = path.rsplit("/", 1)[-1].rsplit(".", 1)[0]
        test_path = f"tests/test_{stem}.py"
        diff += (f"diff --git a/{test_path} b/{test_path}\n"
                 f"--- a/{test_path}\n+++ b/{test_path}\n"
                 "@@ -1,1 +1,2 @@\n ctx\n+def test_placeholder(): pass\n")
    return diff


def rules_for(added, **kwargs):
    result = review_diff_text(make_diff(added, **kwargs))
    return result, [f.rule for f in result.findings]


class SecretCheckTests(unittest.TestCase):
    def test_hardcoded_password_flagged_and_redacted(self):
        secret = "correct-horse-99"
        result, rules = rules_for([f'password = "{secret}"'])
        self.assertIn("hardcoded_secret", rules)
        finding = result.findings[0]
        self.assertEqual(finding.severity, "critical")
        self.assertEqual(finding.location, "src/app.py:2")
        self.assertNotIn(secret, finding.evidence)
        self.assertIn("[REDACTED len=", finding.evidence)

    def test_provider_shaped_token_flagged(self):
        # Built dynamically so this repo never contains a literal
        # provider-shaped credential for secret scanners to trip on.
        token = "AKIA" + "1234567890ABCDEF"
        result, rules = rules_for([f'key = "{token}"'])
        self.assertIn("hardcoded_secret", rules)
        self.assertNotIn(token, result.findings[0].evidence)

    def test_placeholder_and_env_var_not_flagged(self):
        _, rules = rules_for([
            'api_key = "your-api-key-here"',
            'token = os.environ["API_TOKEN"]',
            'password = "<set-in-env>"',
        ])
        self.assertNotIn("hardcoded_secret", rules)

    def test_removed_secret_line_not_flagged(self):
        result = review_diff_text(make_diff(
            ["x = 1"], removed=['password = "correct-horse-99"']))
        self.assertNotIn("hardcoded_secret",
                         [f.rule for f in result.findings])

    def test_scrub_secrets(self):
        scrubbed = scrub_secrets('api_key = "abcdefgh12345678"  # note')
        self.assertNotIn("abcdefgh12345678", scrubbed)
        self.assertIn("[REDACTED len=16]", scrubbed)


class InjectionCheckTests(unittest.TestCase):
    def test_sql_concatenation_and_fstring_flagged(self):
        _, rules = rules_for([
            """q = "SELECT id FROM users WHERE name = '" + name + "'" """,
            'q2 = f"DELETE FROM users WHERE id = {uid}"',
        ])
        self.assertEqual(rules.count("sql_concatenation"), 2)

    def test_parameterised_sql_not_flagged(self):
        _, rules = rules_for([
            'conn.execute("SELECT id FROM users WHERE id = ?", (uid,))',
            'conn.execute("SELECT id FROM users WHERE id = %s", (uid,))',
        ])
        self.assertNotIn("sql_concatenation", rules)

    def test_eval_exec_flagged_but_literal_eval_not(self):
        _, rules = rules_for(["value = eval(user_input)"])
        self.assertIn("eval_exec", rules)
        _, rules = rules_for(["value = ast.literal_eval(user_input)"])
        self.assertNotIn("eval_exec", rules)

    def test_shell_true_and_os_system_flagged(self):
        _, rules = rules_for([
            'subprocess.run("ls " + path, shell=True)',
            'os.system("ls " + path)',
        ])
        self.assertEqual(rules.count("shell_execution"), 2)

    def test_subprocess_argument_list_not_flagged(self):
        _, rules = rules_for(['subprocess.run(["ls", path], check=True)'])
        self.assertNotIn("shell_execution", rules)


class HygieneCheckTests(unittest.TestCase):
    def test_bare_except_and_swallowed_exception(self):
        _, rules = rules_for(["try:", "    risky()", "except:", "    pass"])
        self.assertIn("bare_except", rules)
        _, rules = rules_for(
            ["try:", "    risky()", "except ValueError:", "    pass"])
        self.assertIn("swallowed_exception", rules)

    def test_specific_except_with_logging_not_flagged(self):
        _, rules = rules_for([
            "try:", "    risky()", "except ValueError as exc:",
            "    logger.warning('failed: %s', exc)",
        ])
        self.assertNotIn("bare_except", rules)
        self.assertNotIn("swallowed_exception", rules)

    def test_todo_and_debug_prints(self):
        _, rules = rules_for(["# TODO: handle retries", 'print("debug")'])
        self.assertIn("todo_fixme", rules)
        self.assertIn("debug_print", rules)
        _, rules = rules_for(['console.log("debug")'], path="src/app.js")
        self.assertIn("debug_print", rules)

    def test_print_allowed_in_cli_and_tests(self):
        _, rules = rules_for(['print("hello")'], path="src/cli.py")
        self.assertNotIn("debug_print", rules)
        result = review_diff_text(make_diff(
            ['print("hello")'], path="tests/test_app.py", with_test=False))
        self.assertNotIn("debug_print", [f.rule for f in result.findings])


class StructuralCheckTests(unittest.TestCase):
    def test_large_added_block(self):
        added = [f"value_{i} = {i}" for i in range(60)]
        _, rules = rules_for(added)
        self.assertIn("large_change", rules)

    def test_large_added_function(self):
        added = ["def big():" ] + [f"    step_{i}()" for i in range(50)]
        result, rules = rules_for(added)
        self.assertIn("large_change", rules)
        messages = [f.message for f in result.findings
                    if f.rule == "large_change"]
        self.assertTrue(any("big" in m for m in messages))

    def test_small_change_not_flagged_as_large(self):
        _, rules = rules_for(["def small():", "    return 1"])
        self.assertNotIn("large_change", rules)

    def test_missing_tests_flagged_without_test_file(self):
        result = review_diff_text(make_diff(["x = 1"], with_test=False))
        self.assertIn("missing_tests", [f.rule for f in result.findings])

    def test_missing_tests_silent_with_corresponding_test(self):
        _, rules = rules_for(["x = 1"])  # helper adds tests/test_app.py
        self.assertNotIn("missing_tests", rules)

    def test_docs_change_needs_no_test(self):
        result = review_diff_text(make_diff(
            ["Some documentation."], path="README.md", with_test=False))
        self.assertEqual(result.findings, [])

    def test_suppressed_fingerprint_marks_finding(self):
        diff = make_diff(["# TODO: later"])
        parsed = parse_unified_diff(diff)
        first = run_checks(parsed)
        fingerprint = first[0].fingerprint
        second = run_checks(parsed, suppressed_fingerprints={fingerprint})
        self.assertTrue(second[0].suppressed)


if __name__ == "__main__":
    unittest.main()
