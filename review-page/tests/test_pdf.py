"""stamp-page.py 登记时导出 PDF。大部分用例用一个假浏览器，最后一个用本机的真浏览器。"""
import importlib.util
import json
import os
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import NO_BROWSER, PAGE, SCRIPTS, RepoCase, run_script  # noqa: E402

PRINTABLE = PAGE.replace("</head>", "<style>@page { size: A4; }</style>\n</head>")

# 把收到的参数记下来，按 --print-to-pdf 写一个文件。MODE 决定它怎么出错。
FAKE = """#!%s
import json, os, sys
with open(os.environ["FAKE_CALLS"], "a", encoding="utf-8") as fh:
    fh.write(json.dumps(sys.argv[1:]) + "\\n")
out = [a.split("=", 1)[1] for a in sys.argv if a.startswith("--print-to-pdf=")][0]
mode = os.environ.get("FAKE_MODE", "ok")
if mode == "ok":
    with open(out, "wb") as fh:
        fh.write(b"%%PDF-1.4 call " + str(sum(1 for _ in open(os.environ["FAKE_CALLS"]))).encode())
elif mode == "junk":
    open(out, "wb").close()
sys.exit(3 if mode == "crash" else 0)
"""


def load_stamp():
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("review_page_stamp", str(SCRIPTS / "stamp-page.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@unittest.skipIf(os.name == "nt", "假浏览器靠 shebang 运行，Windows 上没有跑")
class ExportTest(RepoCase):
    def setUp(self):
        super().setUp()
        self.page.write_text(PRINTABLE, encoding="utf-8")
        self.pdf = self.docs / "page.pdf"
        self.calls = self.tmp / "calls"
        self.browser = self.tmp / "fake browser"
        self.browser.write_text(FAKE % sys.executable, encoding="utf-8")
        self.browser.chmod(0o755)

    def export(self, *args, mode="ok"):
        return self.stamp(*args, env={"REVIEW_PAGE_CHROME": str(self.browser), "FAKE_CALLS": str(self.calls), "FAKE_MODE": mode})

    def call_count(self):
        return len(self.calls.read_text(encoding="utf-8").splitlines()) if self.calls.exists() else 0

    def test_writes_pdf_next_to_page(self):
        r = self.export()
        self.assertEqual(r.stdout.splitlines()[0], "页面：%s" % self.page)
        self.assertIn("PDF：%s" % self.pdf, r.stdout.splitlines())
        self.assertTrue(self.pdf.read_bytes().startswith(b"%PDF-"))
        self.assertEqual(json.loads(self.calls.read_text(encoding="utf-8"))[-1], self.page.as_uri())
        # 临时文件都清掉了。
        self.assertEqual(sorted(p.name for p in self.docs.iterdir()), ["page.html", "page.pdf", "page.revisions.json", "plan.md"])

    def linked(self):
        text = self.page.read_text(encoding="utf-8")
        return json.loads(re.search(r'id="fpa-data"[^>]*>(.*?)</script>', text, re.S).group(1)).get("pdf")

    def test_page_links_only_to_the_pdf_of_this_version(self):
        self.export()
        self.assertEqual(self.linked(), "page.pdf")
        # 这次没导出成，旁边那份是旧的，页面不能再指过去。
        self.export(mode="crash")
        self.assertIsNone(self.linked())
        self.export()
        self.assertEqual(self.linked(), "page.pdf")
        self.export("--no-pdf")
        self.assertIsNone(self.linked())

    def test_restamp_replaces_own_pdf(self):
        self.export()
        first = self.pdf.read_bytes()
        self.export("--event", "再来一次")
        self.assertNotEqual(self.pdf.read_bytes(), first)
        # 原文和页面都没变，导出 PDF 不算一次改动。
        self.assertEqual(len(self.revisions()), 1)

    def test_own_pdf_is_still_known_after_begin_and_remove(self):
        self.export()
        self.stamp("--begin")
        self.stamp("--remove")
        self.assertIn("PDF：%s" % self.pdf, self.export().stdout.splitlines())
        self.assertEqual(self.call_count(), 2)

    def test_does_not_overwrite_a_foreign_pdf(self):
        self.pdf.write_bytes(b"%PDF-1.4 mine")
        r = self.export()
        self.assertEqual(self.pdf.read_bytes(), b"%PDF-1.4 mine")
        self.assertIn("PDF：没生成", r.stdout.splitlines())
        self.assertIn("不是上次导出的", r.stderr)
        self.assertEqual(self.call_count(), 0)

    def test_edited_pdf_is_kept(self):
        self.export()
        self.pdf.write_bytes(self.pdf.read_bytes() + b" with my marks")
        self.export()
        self.assertTrue(self.pdf.read_bytes().endswith(b" with my marks"))

    def test_choice_is_remembered(self):
        r = self.export("--no-pdf")
        self.assertIn("PDF：不生成（--no-pdf）", r.stdout.splitlines())
        self.export()
        self.assertFalse(self.pdf.exists())
        self.export("--pdf")
        self.export()
        self.assertEqual(self.call_count(), 2)

    def test_browser_failure_does_not_fail_the_stamp(self):
        self.export()
        old = self.pdf.read_bytes()
        for mode in ("crash", "junk", "nothing"):
            with self.subTest(mode):
                r = self.export(mode=mode)
                self.assertIn("PDF：没生成", r.stdout.splitlines())
                self.assertIn("还是以前导出的", r.stderr)
                self.assertEqual(self.pdf.read_bytes(), old)

    def test_page_without_print_layout_is_skipped(self):
        self.page.write_text(PAGE, encoding="utf-8")
        r = self.export()
        self.assertIn("PDF：没生成", r.stdout.splitlines())
        self.assertIn("没有打印版式", r.stderr)
        self.assertEqual(self.call_count(), 0)

    def test_usage(self):
        self.stamp("--pdf", "--no-pdf", code=64)
        self.stamp("--remove", "--no-pdf", code=64)


class NoBrowserTest(RepoCase):
    def test_missing_browser_is_only_a_notice(self):
        self.page.write_text(PRINTABLE, encoding="utf-8")
        r = self.stamp(env={"REVIEW_PAGE_CHROME": NO_BROWSER})
        self.assertIn("PDF：没生成", r.stdout.splitlines())
        self.assertIn("没找到", r.stderr)
        self.assertEqual(len(self.revisions()), 1)


class RealBrowserTest(RepoCase):
    def test_template_page_with_spaces_and_chinese_in_path(self):
        browser = load_stamp().find_browser()
        if browser is None:
            self.skipTest("本机没有 Chrome、Edge 或 Chromium，真的导出没有跑")
        folder = self.docs / "评审 一"
        folder.mkdir()
        page = folder / "方案 图示.html"
        run_script("new-page.py", page, "--title", "新页")
        text = page.read_text(encoding="utf-8")
        page.write_text(text.replace("</main>", "<header><h1>甲</h1></header><section><h2>乙</h2></section></main>"), encoding="utf-8")
        r = run_script("stamp-page.py", page, env={"REVIEW_PAGE_CHROME": browser})
        self.assertIn("PDF：%s" % (folder / "方案 图示.pdf"), r.stdout.splitlines(), r.stderr)
        self.assertTrue((folder / "方案 图示.pdf").read_bytes().startswith(b"%PDF-"))


if __name__ == "__main__":
    unittest.main()
