# 改自 sdflow 评审页的批注测试。
"""record-disposition.py 的行为。只经命令行测。"""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import NOTE_ID, OTHER_ID, RepoCase, notes_text, run_script  # noqa: E402

PATH = "docs/page.review-notes.md"


class RecordDispositionTest(RepoCase):
    def setUp(self):
        super().setUp()
        # 末尾故意不留换行，检验追加时会补。
        self.original = notes_text(ids=(NOTE_ID, OTHER_ID)).rstrip("\n")
        self.notes.write_text(self.original, encoding="utf-8")

    def record(self, items, page="page.html", path=PATH):
        payload = json.dumps({"page": page, "dispositions": items}, ensure_ascii=False)
        return run_script("record-disposition.py", "--stdin", cwd=self.repo, stdin=path + "\n" + payload + "\n")

    def assert_rejected(self, r, cause):
        self.assertEqual((r.returncode, r.stdout), (1, ""), r.stderr)
        self.assertIn(cause, r.stderr)
        self.assertEqual(self.notes.read_text(encoding="utf-8"), self.original)

    def test_appends_one_block(self):
        r = self.record([{"id": NOTE_ID, "action": "部分采纳", "detail": "只改了 ``` 前半句"},
                         {"id": OTHER_ID, "action": "转 issue", "detail": "以后做", "issue": "12"}])
        self.assertEqual(r.returncode, 0, r.stderr)
        text = self.notes.read_text(encoding="utf-8")
        self.assertTrue(text.startswith(self.original + "\n```json\n"))
        block = json.loads(text.splitlines()[-2])
        self.assertEqual((block["tool"], block["kind"], block["page"]), ("figure-page", "disposition", "page.html"))
        self.assertEqual(block["dispositions"][1]["issue"], "12")

    def test_unknown_id_rejects_whole_batch_and_lists_legal_ids(self):
        r = self.record([{"id": NOTE_ID, "action": "采纳", "detail": "改了"},
                         {"id": "0" * 16, "action": "采纳", "detail": "改了"}])
        self.assert_rejected(r, "不是该页已落盘的意见")
        self.assertIn(NOTE_ID, r.stderr.split("合法 id")[1])
        self.assert_rejected(self.record([{"id": NOTE_ID, "action": "采纳", "detail": "x"}], page="other.html"), "没有")

    def test_bad_items(self):
        good = {"id": NOTE_ID, "action": "采纳", "detail": "改了"}
        cases = [
            ([dict(good, action="同意")], "action"), ([dict(good, detail=" ")], "说明"),
            ([dict(good, issue="1")], "不能带 issue"), ([dict(good, action="转 issue")], "没有 issue 编号"),
            ([good, good], "重复"), ([dict(good, extra=1)], "不认识的字段"), (["x"], "不是对象"), ([], "非空数组"),
        ]
        for items, cause in cases:
            with self.subTest(cause):
                self.assert_rejected(self.record(items), cause)

    def test_bad_input_shape(self):
        for stdin in ("", PATH, PATH + "\n{", PATH + "\n[]", PATH + '\n{"dispositions":[]}'):
            r = run_script("record-disposition.py", "--stdin", cwd=self.repo, stdin=stdin)
            self.assert_rejected(r, "输入格式不对")

    def test_path_rules_and_missing_file(self):
        item = [{"id": NOTE_ID, "action": "采纳", "detail": "改了"}]
        self.assert_rejected(self.record(item, path="../page.review-notes.md"), "..")
        self.notes.unlink()
        r = self.record(item)
        self.assertEqual(r.returncode, 1)
        self.assertIn("意见文件不存在", r.stderr)

    def test_usage(self):
        self.assertEqual(run_script("record-disposition.py", cwd=self.repo).returncode, 64)
        self.assertEqual(run_script("record-disposition.py", "--stdin", "x", cwd=self.repo).returncode, 64)


if __name__ == "__main__":
    unittest.main()
