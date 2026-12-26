# figure-page 新写的测试。
"""new-page.py 的行为，以及用它起头的 assets/sample.html。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import SKILL, RepoCase, run_script  # noqa: E402

ASSETS = SKILL / "assets"


class NewPageTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.out = self.docs / "new.html"

    def problems(self, page, code=0):
        r = run_script("check-page.py", page, "--json")
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)["problems"]

    def test_creates_clean_page(self):
        r = run_script("new-page.py", self.out, "--title", "甲 <乙> & 丙")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines()[0], "页面：%s" % self.out)
        text = self.out.read_text(encoding="utf-8")
        self.assertIn("<title>甲 &lt;乙&gt; &amp; 丙</title>", text)
        self.assertIn((ASSETS / "template.css").read_text(encoding="utf-8"), text)
        self.assertIn((ASSETS / "template.js").read_text(encoding="utf-8"), text)
        self.assertEqual(self.problems(self.out), [])

    def test_new_page_can_be_stamped(self):
        run_script("new-page.py", self.out, "--title", "新页")
        r = run_script("stamp-page.py", self.out, "--doc", "方案=docs/plan.md", "--annotate", cwd=self.repo)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.problems(self.out), [])

    def test_refuses_to_overwrite(self):
        before = self.page.read_bytes()
        r = run_script("new-page.py", self.page, "--title", "新页")
        self.assertEqual(r.returncode, 2)
        self.assertIn("文件已存在", r.stderr)
        self.assertEqual(self.page.read_bytes(), before)

    def test_missing_directory(self):
        self.assertEqual(run_script("new-page.py", self.docs / "none" / "a.html", "--title", "新页").returncode, 2)

    def test_usage_errors(self):
        for args in ((), (self.out,), ("--title", "新页"), (self.out, "--title", " "), (self.out, "--title", "新页", "--what"),
                     (self.docs / "new.md", "--title", "新页")):
            with self.subTest(args):
                self.assertEqual(run_script("new-page.py", *args).returncode, 64)
        self.assertFalse(self.out.exists())

    def test_sample_is_clean_and_self_contained(self):
        sample = ASSETS / "sample.html"
        r = run_script("check-page.py", sample, "--json")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        report = json.loads(r.stdout)
        self.assertEqual(report["problems"], [])
        # 引用本地文件只算提示，样例里也不该有。
        self.assertNotIn("local-file", [hint["check"] for hint in report["hints"]])

    def test_sample_uses_current_assets(self):
        # 样例里内联了一份样式和脚本。改了 template.* 却没更新样例，这里会失败。
        text = (ASSETS / "sample.html").read_text(encoding="utf-8")
        for name in ("template.css", "template.js"):
            with self.subTest(name):
                self.assertTrue((ASSETS / name).read_text(encoding="utf-8") in text, "sample.html 里的 %s 不是最新的" % name)


if __name__ == "__main__":
    unittest.main()
