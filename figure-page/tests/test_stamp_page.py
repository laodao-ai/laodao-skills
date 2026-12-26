"""stamp-page.py 的行为。只经命令行测。"""
import json
import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import NOTE_ID, OTHER_ID, PAGE, RepoCase, notes_text, run_script  # noqa: E402

DOC = "方案=docs/plan.md"


class InjectTest(RepoCase):
    def test_first_line_and_data_block(self):
        r = self.stamp("--doc", DOC, "--annotate")
        self.assertEqual(r.stdout.splitlines()[0], "页面：%s" % self.page)
        data = self.data()
        self.assertEqual(data["page"], "docs/page.html")
        self.assertEqual(data["notes_path"], "docs/page.review-notes.md")
        self.assertEqual(data["title"], "小样例")
        self.assertEqual([(d["label"], d["path"], d["rev"]) for d in data["docs"]], [("方案", "docs/plan.md", 1)])

    def test_rerun_replaces_and_remove_restores_bytes(self):
        self.stamp("--doc", DOC, "--annotate")
        self.stamp()
        text = self.page.read_text(encoding="utf-8")
        for marker in ("<!-- figure-page:start", "<!-- figure-page:end", 'id="fpa-data"', 'id="fpa-annotate-js"'):
            self.assertEqual(text.count(marker), 1, marker)
        self.stamp("--remove")
        self.assertEqual(self.page.read_bytes(), PAGE.encode("utf-8"))

    def test_remove_restores_odd_pages(self):
        pages = {
            "CRLF 和 BOM": "\ufeff" + PAGE.replace("\n", "\r\n"),
            "没有 body 结束标签": "<!DOCTYPE html><title>x</title><p>正文",
            "body 结束标签有缩进": "<html><body><p>a</p>\n  </body></html>",
            "脚本里有 body 结束标签": "<body><script>var s = '</body>';</script><p>a</p></body>",
        }
        for name, source in pages.items():
            with self.subTest(name):
                self.page.write_bytes(source.encode("utf-8"))
                self.stamp("--annotate")
                self.assertNotEqual(self.page.read_bytes(), source.encode("utf-8"))
                self.stamp("--remove")
                self.assertEqual(self.page.read_bytes(), source.encode("utf-8"))

    def test_block_goes_before_the_real_body_end(self):
        self.page.write_text("<body><script>var s = '</body>';</script><p>a</p></body>", encoding="utf-8")
        self.stamp()
        text = self.page.read_text(encoding="utf-8")
        self.assertTrue(text.startswith("<body><script>var s = '</body>';</script><p>a</p><!-- figure-page:start"))
        self.assertTrue(text.endswith("<!-- figure-page:end -->\n</body>"))

    def test_remove_without_block_leaves_page_alone(self):
        r = self.stamp("--remove")
        self.assertIn("未改动", r.stdout)
        self.assertEqual(self.page.read_bytes(), PAGE.encode("utf-8"))

    def test_script_end_and_comment_in_content_do_not_break_page(self):
        nasty = "</script><script>alert(1)</script><!-- {{DATA}} {{FOOTER}}"
        self.notes.write_text(notes_text().replace("意见 1", nasty), encoding="utf-8")
        self.stamp("--annotate", "--title", nasty, "--event", nasty)
        text = self.page.read_text(encoding="utf-8")
        self.assertNotIn("<script>alert(1)", text)
        self.assertEqual(self.data()["saved_notes"][0]["comment"], nasty)
        self.assertEqual(self.data()["title"], nasty)
        self.stamp("--remove")
        self.assertEqual(self.page.read_bytes(), PAGE.encode("utf-8"))

    def test_assets_can_be_inlined(self):
        assets = Path(__file__).resolve().parents[1] / "assets"
        for path in assets.glob("*.js"):
            text = path.read_text(encoding="utf-8").lower()
            self.assertNotIn("</script", text, path.name)
            self.assertNotIn("<!--", text, path.name)
        for path in assets.glob("*.css"):
            self.assertNotIn("</style", path.read_text(encoding="utf-8").lower(), path.name)

    def test_page_outside_git_uses_absolute_paths(self):
        plain = self.tmp / "plain"
        plain.mkdir()
        page = plain / "a.html"
        page.write_text(PAGE, encoding="utf-8")
        r = run_script("stamp-page.py", page, "--annotate")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('"page":"%s"' % page, page.read_text(encoding="utf-8"))

    def test_saved_notes_and_dispositions_are_embedded(self):
        self.notes.write_text(notes_text(ids=(NOTE_ID, OTHER_ID)) + notes_text(page="docs/别的页.html", ids=("0" * 16,)),
                              encoding="utf-8")
        payload = {"page": "page.html", "dispositions": [{"id": NOTE_ID, "action": "采纳", "detail": "改了"}]}
        r = run_script("record-disposition.py", "--stdin", cwd=self.repo,
                       stdin="docs/page.review-notes.md\n" + json.dumps(payload))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.stamp("--annotate")
        data = self.data()
        self.assertEqual([n["id"] for n in data["saved_notes"]], [NOTE_ID, OTHER_ID])
        self.assertEqual(data["saved_notes"][0]["src"], "plan.md#一")
        self.assertEqual(data["dispositions"][NOTE_ID]["detail"], "改了")


class RememberedArgsTest(RepoCase):
    def test_annotate_is_on_by_default_and_choice_is_remembered(self):
        # 页面是给作者审的，不给开关也带批注。
        self.stamp()
        self.assertIn("fpa-annotate-js", self.page.read_text(encoding="utf-8"))
        self.assertIn("fpa-version-js", self.page.read_text(encoding="utf-8"))
        self.stamp("--no-annotate")
        self.stamp()
        self.assertNotIn("fpa-annotate-js", self.page.read_text(encoding="utf-8"))
        self.stamp("--annotate")
        self.stamp()
        self.assertIn("fpa-annotate-js", self.page.read_text(encoding="utf-8"))

    def test_docs_title_notes_are_remembered(self):
        self.stamp("--doc", DOC, "--title", "自定标题", "--notes", self.docs / "round.review-notes.md")
        self.stamp()
        data = self.data()
        self.assertEqual(data["title"], "自定标题")
        self.assertEqual(data["notes_path"], "docs/round.review-notes.md")
        self.assertEqual(data["docs"][0]["path"], "docs/plan.md")

    def test_args_survive_a_full_page_rewrite(self):
        self.stamp("--doc", DOC, "--annotate")
        self.page.write_text(PAGE.replace("第一句话", "重写过的话"), encoding="utf-8")
        self.stamp()
        self.assertTrue(self.data()["args"]["annotate"])
        self.assertEqual(self.data()["docs"][0]["label"], "方案")
        self.assertEqual(self.revisions()[-1]["changed"], ["页面"])

    def test_remove_forgets_args_but_keeps_history(self):
        self.stamp("--doc", DOC, "--no-annotate")
        self.stamp("--remove")
        self.assertEqual(len(self.revisions()), 1)
        self.stamp()
        # 关掉批注的选择也被忘掉，回到缺省。
        self.assertTrue(self.data()["args"]["annotate"])
        self.assertEqual(self.data()["docs"], [])


class RevisionTest(RepoCase):
    def test_first_record(self):
        self.stamp("--doc", DOC, "--event", "第一次出页")
        record, = self.revisions()
        self.assertEqual((record["n"], record["event"], record["changed"]), (1, "第一次出页", []))
        self.assertRegex(record["at"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertRegex(record["docs"][0]["mtime"], r"[+-]\d\d:\d\d$")
        self.assertEqual(record["docs"][0]["rev"], 1)

    def test_unchanged_does_not_append(self):
        self.stamp("--doc", DOC)
        before = self.log.read_bytes()
        r = self.stamp("--event", "什么都没变")
        self.assertIn("未追加", r.stdout)
        self.assertEqual(self.log.read_bytes(), before)

    def test_touching_source_without_edit_changes_nothing(self):
        self.stamp("--doc", DOC)
        before = self.data()["docs"]
        os.utime(self.source, (1, 1))
        self.stamp()
        self.assertEqual(len(self.revisions()), 1)
        self.assertEqual(self.data()["docs"], before)

    def test_each_of_the_four_changes_appends_one(self):
        self.stamp("--doc", DOC)

        text = self.page.read_text(encoding="utf-8")
        self.page.write_text(text.replace("第一句话", "改过的话"), encoding="utf-8")
        self.stamp()
        self.assertEqual((self.revisions()[-1]["n"], self.revisions()[-1]["changed"]), (2, ["页面"]))

        self.source.write_text("# 方案改\n", encoding="utf-8")
        self.stamp()
        self.assertEqual((self.revisions()[-1]["n"], self.revisions()[-1]["changed"]), (3, ["源文件：方案"]))

        self.notes.write_text(notes_text(), encoding="utf-8")
        self.stamp()
        self.assertEqual((self.revisions()[-1]["n"], self.revisions()[-1]["changed"]), (4, ["意见"]))

        payload = {"page": "page.html", "dispositions": [{"id": NOTE_ID, "action": "不采纳", "detail": "理由"}]}
        run_script("record-disposition.py", "--stdin", cwd=self.repo,
                   stdin="docs/page.review-notes.md\n" + json.dumps(payload))
        self.stamp()
        self.assertEqual((self.revisions()[-1]["n"], self.revisions()[-1]["changed"]), (5, ["处置"]))
        # 五版里源文件只改过一次。
        self.assertEqual([r["docs"][0]["rev"] for r in self.revisions()], [1, 1, 2, 2, 2])

    def test_source_rev_continues_after_being_left_out(self):
        other = self.docs / "b.md"
        other.write_text("b", encoding="utf-8")
        self.stamp("--doc", DOC, "--doc", "乙=docs/b.md")
        self.stamp("--doc", "乙=docs/b.md")
        self.assertEqual(self.revisions()[-1]["changed"], ["源文件：方案（移除）"])
        self.source.write_text("改", encoding="utf-8")
        self.stamp("--doc", DOC, "--doc", "乙=docs/b.md")
        self.assertEqual(self.revisions()[-1]["changed"], ["源文件：方案（新增）"])
        self.assertEqual([d["rev"] for d in self.revisions()[-1]["docs"]], [2, 1])

    def test_footer_lists_version_and_history(self):
        self.stamp("--doc", DOC, "--event", "首版 <b>")
        self.source.write_text("改", encoding="utf-8")
        self.stamp()
        text = self.page.read_text(encoding="utf-8")
        self.assertRegex(text, r'<p class="fpa-version-line">页面第 2 版 · [\d-]+ [\d:]+\u3000原文：方案 第 2 版 · [\d-]+ [\d:]+（plan.md）</p>')
        self.assertIn("首版 &lt;b&gt;", text)
        self.assertIn("变了：源文件：方案", text)
        self.assertIn('<details class="fpa-log"><summary>', text)

    def test_at_most_two_side_files(self):
        self.stamp("--doc", DOC, "--annotate")
        self.notes.write_text(notes_text(), encoding="utf-8")
        self.stamp()
        self.stamp()
        self.assertEqual(sorted(p.name for p in self.docs.iterdir()),
                         ["page.html", "page.review-notes.md", "page.revisions.json", "plan.md"])


class FailureTest(RepoCase):
    def assert_untouched(self, *args, code, cause):
        before = self.page.read_bytes()
        r = self.stamp(*args, code=code)
        self.assertIn(cause, r.stderr)
        self.assertEqual(r.stdout, "")
        self.assertEqual(self.page.read_bytes(), before)
        self.assertFalse(self.log.exists() and cause != "修改日志")

    def test_missing_page_is_2(self):
        self.assertEqual(run_script("stamp-page.py", self.docs / "nope.html").returncode, 2)

    def test_missing_source_is_2(self):
        self.assert_untouched("--doc", "无=docs/none.md", code=2, cause="源文件不存在")

    def test_unreadable_notes_file_is_2(self):
        self.notes.write_bytes(b"\xff\xfe\x00")
        self.assert_untouched("--annotate", code=2, cause="意见文件读不了")

    def test_corrupt_log_is_2(self):
        self.log.write_text("{坏了", encoding="utf-8")
        self.assert_untouched(code=2, cause="修改日志")
        self.assertEqual(self.log.read_text(encoding="utf-8"), "{坏了")

    @unittest.skipIf(os.name != "posix" or os.geteuid() == 0, "要靠目录权限制造写入失败")
    def test_write_failure_is_2_and_leaves_no_temp_file(self):
        os.chmod(self.docs, 0o555)
        self.addCleanup(os.chmod, self.docs, 0o755)
        self.assert_untouched(code=2, cause="写不了")
        self.assertEqual(sorted(p.name for p in self.docs.iterdir()), ["page.html", "plan.md"])

    def test_csp_is_64(self):
        self.page.write_text(PAGE.replace("<title>", '<meta http-equiv="Content-Security-Policy" content="x"><title>'),
                             encoding="utf-8")
        self.assert_untouched("--annotate", code=64, cause="Content-Security-Policy")

    def test_usage_errors_are_64(self):
        cases = [
            ["--doc", "没有等号"], ["--doc", "a=docs/plan.md", "--doc", "a=docs/plan.md"], ["--what"],
            ["--annotate", "--no-annotate"], ["--remove", "--annotate"],
            ["--notes", "docs/别的名字.md"], ["--notes", "page.review-notes.md"],
        ]
        for args in cases:
            with self.subTest(args):
                self.assert_untouched(*args, code=64, cause="错误")
        self.assertEqual(run_script("stamp-page.py").returncode, 64)
        self.assertEqual(run_script("stamp-page.py", self.source).returncode, 64)

    def test_file_mode_is_kept(self):
        os.chmod(self.page, 0o640)
        self.stamp()
        self.assertEqual(self.page.stat().st_mode & 0o777, 0o640)

    def test_copied_page_gets_its_own_notes_file(self):
        self.stamp("--annotate")
        copy = self.docs / "copy.html"
        shutil.copy(self.page, copy)
        self.assertEqual(run_script("stamp-page.py", copy).returncode, 0)
        self.assertIn('"notes_path":"docs/copy.review-notes.md"', copy.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
