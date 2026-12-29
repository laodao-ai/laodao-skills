# review-page 新写的测试。
"""check-page.py 的行为。只经命令行测。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import FIXTURES, PAGE, RepoCase, run_script  # noqa: E402


class CheckPageTest(RepoCase):
    def check(self, code):
        r = run_script("check-page.py", self.page, "--json", cwd=self.repo)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return json.loads(r.stdout)

    def body(self, html):
        self.page.write_text(PAGE.replace("<p>第一句话。</p>", html), encoding="utf-8")

    def found(self, items):
        return [(i["check"], i["line"]) for i in items]

    def test_stamped_page_is_clean(self):
        self.stamp("--doc", "方案=docs/plan.md", "--annotate")
        report = self.check(0)
        self.assertEqual((report["problems"], report["hints"]), ([], []))
        self.assertTrue(report["scope"]["checked"] and report["scope"]["not_checked"])

    def test_sample_page_is_clean(self):
        self.page.write_bytes((FIXTURES / "garden.html").read_bytes())
        self.stamp()
        self.check(0)

    def test_text_output(self):
        self.body('<img src="https://x.example/a.png"><img src="a.png">')
        r = run_script("check-page.py", self.page)
        self.assertEqual(r.returncode, 1)
        self.assertIn("问题 1 条", r.stdout)
        self.assertIn("第 9 行  外部资源", r.stdout)
        self.assertIn("本地文件", r.stdout)
        self.assertIn("没有渲染页面，不知道有没有横向溢出、图看不看得清", r.stdout.splitlines()[-1])

    def test_missing_head_parts(self):
        self.page.write_text("<html><body>x</body></html>", encoding="utf-8")
        self.assertEqual({c for c, _ in self.found(self.check(1)["problems"])}, {"doctype", "charset", "viewport"})
        self.page.write_text(PAGE.replace('"utf-8"', '"gbk"'), encoding="utf-8")
        self.assertEqual(self.found(self.check(1)["problems"]), [("charset", 4)])

    def test_external_resources(self):
        for html in ('<script src="//x.example/a.js"></script>', '<link rel="icon" href="http://x.example/i.png">',
                     '<link rel="preload stylesheet" href="https://x.example/a.css">', '<iframe src="https://x.example"></iframe>',
                     '<img srcset="data:image/png;base64,AA== 1x, https://x.example/b.png 2x">',
                     '<video><source src="https://x.example/v.mp4"></video>', '<style>@import "https://x.example/a.css";</style>',
                     "<style>p { background: url( 'https://x.example/b.png' ) }</style>",
                     '<p style="background:url(//x.example/c.png)">x</p>',
                     '<svg><image href="https://x.example/d.png"/></svg>'):
            with self.subTest(html):
                self.body(html)
                self.assertEqual(self.found(self.check(1)["problems"]), [("external", 9)])

    def test_harmless_references(self):
        self.body('<a href="https://x.example">跳转</a><img src="data:image/png;base64,AA==">'
                  '<link rel="canonical" href="https://x.example"><style>/* url(https://x.example/a.png) */ p { fill: url(#top) }</style>')
        report = self.check(0)
        self.assertEqual(self.found(report["hints"]), [("revisions", None)])

    def test_css_line_number_and_local_files(self):
        self.body('<style>\np { color: red }\np { background: url(img/a.png) }\n</style>\n<script src="a.js"></script>')
        report = self.check(0)
        self.assertEqual(self.found(report["hints"]), [("revisions", None), ("local-file", 11), ("local-file", 13)])

    def test_ids_and_anchors(self):
        self.body('<a href="#">空</a>\n<a href="#top">有</a><a href="#%E4%B8%AD">有</a><p id="中">x</p>\n'
                  '<a href="#none">无</a><i id="d"></i>\n<i id="d"></i>')
        report = self.check(1)
        self.assertEqual(self.found(report["problems"]), [("broken-anchor", 11), ("duplicate-id", 12)])

    def test_source_changed(self):
        self.stamp("--doc", "方案=docs/plan.md")
        self.source.write_text("改了", encoding="utf-8")
        problem, = self.check(1)["problems"]
        self.assertEqual(problem["check"], "source-changed")
        self.assertIn("源文件已改，页面可能过期", problem["message"])
        self.assertIn("登记的是第 1 版，页面是第 1 版", problem["message"])
        self.source.unlink()
        self.assertEqual(self.found(self.check(0)["hints"]), [("source-missing", None)])

    def test_page_changed_without_stamp(self):
        self.stamp("--doc", "方案=docs/plan.md")
        text = self.page.read_text(encoding="utf-8")
        self.page.write_text(text.replace("第一句话", "改过的话"), encoding="utf-8")
        problem, = self.check(1)["problems"]
        self.assertIn("页面改过但没重新登记版本：最后登记的是第 1 版", problem["message"])

    def test_rewritten_page_still_checks_sources_from_log(self):
        self.stamp("--doc", "方案=docs/plan.md")
        self.page.write_text(PAGE, encoding="utf-8")
        self.source.write_text("改了", encoding="utf-8")
        self.assertEqual(self.found(self.check(1)["problems"]), [("source-changed", None)])

    def test_no_log_is_a_hint_and_bad_log_a_problem(self):
        hint, = self.check(0)["hints"]
        self.assertIn("没登记版本", hint["message"])
        self.log.write_text("[]", encoding="utf-8")
        self.assertEqual(self.found(self.check(1)["problems"]), [("revisions", None)])

    def test_unreadable_page_and_usage(self):
        self.assertEqual(run_script("check-page.py", self.docs / "nope.html").returncode, 2)
        self.page.write_bytes(b"\xff\xfe")
        self.assertEqual(run_script("check-page.py", self.page).returncode, 2)
        self.assertEqual(run_script("check-page.py").returncode, 64)
        self.assertEqual(run_script("check-page.py", self.page, "--what").returncode, 64)


if __name__ == "__main__":
    unittest.main()
