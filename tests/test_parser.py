import unittest

from ai_code_review_agent.parser import parse_unified_diff


def git_diff(path, hunks, extra_headers=""):
    return (f"diff --git a/{path} b/{path}\n{extra_headers}"
            f"--- a/{path}\n+++ b/{path}\n" + hunks)


class ParserTests(unittest.TestCase):
    def test_basic_file_hunk_and_line_numbers(self):
        diff = git_diff("src/app.py",
                        "@@ -10,3 +10,4 @@ def main():\n"
                        " context\n"
                        "-old line\n"
                        "+new line\n"
                        "+another\n"
                        " tail\n")
        parsed = parse_unified_diff(diff)
        self.assertEqual(len(parsed.files), 1)
        f = parsed.files[0]
        self.assertEqual(f.path, "src/app.py")
        self.assertEqual((f.additions, f.deletions), (2, 1))
        added = f.added_lines
        self.assertEqual([line.new_lineno for line in added], [11, 12])
        self.assertEqual(f.removed_lines[0].old_lineno, 11)
        self.assertEqual(f.hunks[0].section, "def main():")

    def test_multiple_files_and_hunks(self):
        diff = (git_diff("a.py", "@@ -1,1 +1,2 @@\n ctx\n+x = 1\n"
                                 "@@ -20,1 +21,2 @@\n ctx\n+y = 2\n")
                + git_diff("b.py", "@@ -1,1 +1,2 @@\n ctx\n+z = 3\n"))
        parsed = parse_unified_diff(diff)
        self.assertEqual([f.path for f in parsed.files], ["a.py", "b.py"])
        self.assertEqual(len(parsed.files[0].hunks), 2)
        self.assertEqual(parsed.files[0].added_lines[1].new_lineno, 22)
        self.assertEqual((parsed.additions, parsed.deletions), (3, 0))

    def test_new_and_deleted_files(self):
        diff = ("diff --git a/new.py b/new.py\n"
                "new file mode 100644\n--- /dev/null\n+++ b/new.py\n"
                "@@ -0,0 +1,1 @@\n+x = 1\n"
                "diff --git a/old.py b/old.py\n"
                "deleted file mode 100644\n--- a/old.py\n+++ /dev/null\n"
                "@@ -1,1 +0,0 @@\n-y = 2\n")
        parsed = parse_unified_diff(diff)
        self.assertTrue(parsed.files[0].is_new)
        self.assertEqual(parsed.files[0].path, "new.py")
        self.assertTrue(parsed.files[1].is_deleted)
        self.assertEqual(parsed.files[1].path, "old.py")

    def test_rename_and_binary(self):
        diff = ("diff --git a/before.py b/after.py\n"
                "similarity index 90%\nrename from before.py\n"
                "rename to after.py\n"
                "diff --git a/logo.png b/logo.png\n"
                "Binary files a/logo.png and b/logo.png differ\n")
        parsed = parse_unified_diff(diff)
        self.assertTrue(parsed.files[0].is_rename)
        self.assertEqual(parsed.files[0].path, "after.py")
        self.assertTrue(parsed.files[1].is_binary)

    def test_added_line_starting_with_plus_plus_is_not_a_header(self):
        # Hunk counts, not prefixes, decide where a hunk ends.
        diff = git_diff("notes.md",
                        "@@ -1,1 +1,3 @@\n ctx\n+++ not a header\n"
                        "+-- also content\n")
        parsed = parse_unified_diff(diff)
        self.assertEqual(len(parsed.files), 1)
        contents = [line.content for line in parsed.files[0].added_lines]
        self.assertEqual(contents, ["++ not a header", "-- also content"])

    def test_plain_unified_diff_without_git_headers(self):
        diff = ("--- a/src/app.py\n+++ b/src/app.py\n"
                "@@ -1,1 +1,2 @@\n ctx\n+x = 1\n"
                "--- a/src/other.py\n+++ b/src/other.py\n"
                "@@ -1,1 +1,2 @@\n ctx\n+y = 2\n")
        parsed = parse_unified_diff(diff)
        self.assertEqual([f.path for f in parsed.files],
                         ["src/app.py", "src/other.py"])

    def test_no_newline_marker_and_garbage_are_ignored(self):
        diff = ("commit abc123\nSome commit message\n"
                + git_diff("a.py", "@@ -1,1 +1,1 @@\n-old\n"
                                   "\\ No newline at end of file\n"
                                   "+new\n"
                                   "\\ No newline at end of file\n"))
        parsed = parse_unified_diff(diff)
        self.assertEqual(len(parsed.files), 1)
        self.assertEqual(parsed.additions, 1)
        self.assertEqual(parsed.deletions, 1)

    def test_empty_and_unrelated_input(self):
        self.assertEqual(parse_unified_diff("").files, [])
        self.assertEqual(parse_unified_diff("hello\nworld\n").files, [])


if __name__ == "__main__":
    unittest.main()
