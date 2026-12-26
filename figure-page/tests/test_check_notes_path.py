# 改自 sdflow 评审页的批注测试。
"""check-notes-path.py 的行为。只经命令行测。"""
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import PAGE, RepoCase, run_script  # noqa: E402

GOOD = "docs/page.review-notes.md"


class CheckNotesPathTest(RepoCase):
    def check(self, path, cwd=None):
        return run_script("check-notes-path.py", "--stdin", cwd=cwd or self.repo, stdin=path)

    def assert_rejected(self, path, cause, cwd=None):
        r = self.check(path, cwd)
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        self.assertIn(cause, r.stderr)

    def test_good_path(self):
        for stdin in (GOOD, GOOD + "\n", GOOD + "\r\n", GOOD + "\n$(touch pwned)\n"):
            r = self.check(stdin)
            self.assertEqual((r.returncode, r.stdout), (0, "%s\n" % self.notes), r.stderr)
        self.assertEqual(self.check(GOOD, cwd=self.docs).returncode, 0)
        self.assertFalse(self.notes.exists())

    def test_absolute_path_outside_git(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        (plain / "a.html").write_text(PAGE, encoding="utf-8")
        target = str(plain / "a.review-notes.md")
        self.assertEqual(self.check(target, cwd=plain).stdout, target + "\n")
        self.assert_rejected("a.review-notes.md", "不在 git 仓", cwd=plain)
        self.assert_rejected(str(plain / "b.review-notes.md"), "没有对应的页面")

    def test_custom_notes_file_named_in_page(self):
        custom = "docs/round.review-notes.md"
        self.assert_rejected(custom, "没有对应的页面")
        self.stamp("--annotate", "--notes", self.repo / custom)
        self.assertEqual(self.check(custom).returncode, 0)

    def test_bad_paths(self):
        cases = [
            ("", "空的"), ("docs/notes.md", "文件名"), ("docs/.review-notes.md", "文件名"),
            ("docs/../docs/page.review-notes.md", ".."), ("../x/page.review-notes.md", ".."),
            ("docs//page.review-notes.md", "空段"), ("docs\\page.review-notes.md", "反斜杠"),
            ("nope/page.review-notes.md", "不存在"), ("docs/other.review-notes.md", "没有对应的页面"),
            ("docs/$(touch pwned).review-notes.md", "没有对应的页面"),
        ]
        for path, cause in cases:
            with self.subTest(path):
                self.assert_rejected(path, cause)
        self.assertFalse((self.repo / "pwned").exists())

    def test_symlinks_and_directory(self):
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "page.html").write_text(PAGE, encoding="utf-8")
        os.symlink(outside, self.repo / "link")
        self.assert_rejected("link/page.review-notes.md", "越出")
        os.symlink(outside / "v.md", self.notes)
        self.assert_rejected(GOOD, "符号链接")
        self.notes.unlink()
        self.notes.mkdir()
        self.assert_rejected(GOOD, "目录")

    def test_usage(self):
        for args in ([], [GOOD], ["--stdin", GOOD]):
            self.assertEqual(run_script("check-notes-path.py", *args, cwd=self.repo).returncode, 64)


if __name__ == "__main__":
    unittest.main()
