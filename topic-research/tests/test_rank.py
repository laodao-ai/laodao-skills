import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "rank.py"


def entry(**changes):
    row = dict(site="V2EX", author="a", date="2026-01-01", kind="experience",
               problem="无法启动", url="https://www.v2ex.com/t/123456",
               locator="正文", summary="测试后重开失败")
    return {**row, **changes}


class RankingTest(unittest.TestCase):
    def invoke(self, rows, **changes):
        sample = dict(start="2026-01-01", end="2026-01-30", records=rows,
                      coverage={"V2EX": "原文", "知乎": "回答", "抖音": "仅搜索页"})
        sample.update(changes)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "样本.json"
            path.write_text(json.dumps(sample, ensure_ascii=False), encoding="utf-8")
            return subprocess.run([sys.executable, str(SCRIPT), str(path)],
                                  text=True, capture_output=True)

    def report(self, rows, **changes):
        result = self.invoke(rows, **changes)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout

    def test_window_and_repeat_author(self):
        rows = [entry(), entry(locator="第 2 楼"), entry(author="b", date="2026-01-30"),
                entry(author="c", date="2025-12-31"), entry(author="d", date="2026-02-01")]
        out = self.report(rows)
        self.assertIn("| 无法启动 | 2 | 1 | 1 | R01、R02、R03 |", out)
        self.assertEqual(out.count("窗口外"), 2)
        self.assertIn("| 抖音 | 仅搜索页 |", out)

    def test_non_experiences(self):
        rows = [entry(kind=k) for k in ("work", "echo", "repost", "lead", "advice")]
        del rows[3]["date"]
        out = self.report(rows)
        self.assertIn("无法排序", out)
        self.assertIn("线索待核", out)
        self.assertIn("同行作品", out)
        self.assertIn("无法排序", self.report([]))

    def test_user_identity_and_question_grouping(self):
        question = "https://www.zhihu.com/question/123/answer/"
        rows = [entry(), entry(site="知乎", url=question + "1"),
                entry(site="知乎", author="b", url=question + "2")]
        self.assertIn("| 无法启动 | 3 | 2 | 2 |", self.report(rows))
        rows[0]["person"] = rows[2]["person"] = "p1"
        rows.append(entry(locator="楼主补充"))
        self.assertIn("| 无法启动 | 2 | 2 | 2 |", self.report(rows))

    def test_order_and_reproducibility(self):
        rows = [entry(problem="A"), entry(problem="B"), entry(problem="C"),
                entry(problem="B", url="https://v2ex.com/t/123457"),
                entry(problem="C", person="p"), entry(problem="C", person="p",
                      site="知乎", url="https://www.zhihu.com/question/1"),
                entry(), entry(author="b")]
        out = self.report(rows)
        self.assertEqual(out, self.report(rows))
        self.assertLess(out.index("| 无法启动 |"), out.index("| C |"))
        self.assertLess(out.index("| C |"), out.index("| B |"))
        self.assertLess(out.index("| B |"), out.index("| A |"))

    def test_no_partial_output(self):
        for invalid in (dict(date="2026-02-29"), dict(author=" "), dict(kind="guess"),
                        dict(date=None), dict(site="未知"), dict(locator=""),
                        dict(url="https://v2ex.com.evil.invalid/t/1"),
                        dict(url="https://v2ex.com/t/1?xsec_token=test"),
                        dict(url="https://example@v2ex.com/t/1")):
            with self.subTest(invalid=invalid):
                result = self.invoke([entry(), entry(**invalid)])
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, "")
                self.assertIn("第 2 条", result.stderr)

    def test_invalid_window_and_aliases(self):
        self.assertNotEqual(self.invoke([], start="2026-02-01").returncode, 0)
        result = self.invoke([entry(person="p"), entry(person="q")])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("person", result.stderr)

    def test_other_platforms_and_table_escaping(self):
        links = {"B站": "https://www.bilibili.com/video/BV1Aa/",
                 "抖音": "https://www.douyin.com/video/123",
                 "小红书": "https://www.xiaohongshu.com/explore/abcde",
                 "掘金": "https://juejin.cn/post/456"}
        rows = [entry(site=s, url=u, summary="a|b\n<tab>[link](url)") for s, u in links.items()]
        out = self.report(rows, coverage={site: "原文" for site in links})
        self.assertIn("| 无法启动 | 4 | 4 | 4 |", out)
        self.assertIn(r"a\|b &lt;tab&gt;\[link\](url)", out)


if __name__ == "__main__":
    unittest.main()
