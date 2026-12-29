"""登记版本时记的用时和 token。只经命令行测，会话记录是造的。"""
import json
import sys
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from helpers import PAGE, RepoCase, run_script  # noqa: E402

ISO_RE = r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$"
SESSION = "11111111-2222-3333-4444-555555555555"
OLD = "2020-01-01T00:00:00+08:00"


class WorkCase(RepoCase):
    def read_log(self):
        return json.loads(self.log.read_text(encoding="utf-8"))

    def set_started_at(self, value):
        """改开始时间，不用真的等。"""
        log = self.read_log()
        log["started_at"] = value
        self.log.write_text(json.dumps(log), encoding="utf-8")

    def usage_line(self, r):
        line, = [line for line in r.stdout.splitlines() if line.startswith("用量：")]
        return line


class BeginTest(WorkCase):
    def test_new_page_records_start_and_can_be_stamped(self):
        out = self.docs / "new.html"
        self.assertEqual(run_script("new-page.py", out, "--title", "新页").returncode, 0)
        path = self.docs / "new.revisions.json"
        log = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(log["revisions"], [])
        self.assertRegex(log["started_at"], ISO_RE)
        r = run_script("stamp-page.py", out)
        self.assertEqual(r.returncode, 0, r.stderr)
        log = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual([record["n"] for record in log["revisions"]], [1])
        self.assertIn("work", log["revisions"][0])

    def test_new_page_survives_a_corrupt_log(self):
        (self.docs / "new.revisions.json").write_text("{坏了", encoding="utf-8")
        r = run_script("new-page.py", self.docs / "new.html", "--title", "新页")
        self.assertEqual(r.returncode, 0)
        self.assertIn("没记下开始时间", r.stderr)
        self.assertTrue((self.docs / "new.html").exists())

    def test_begin_without_log(self):
        self.stamp("--begin")
        self.assertEqual(self.read_log()["revisions"], [])
        self.assertRegex(self.read_log()["started_at"], ISO_RE)
        self.assertEqual(self.page.read_bytes(), PAGE.encode("utf-8"))

    def test_begin_before_the_page_is_written(self):
        self.page.unlink()
        self.stamp("--begin")
        self.assertFalse(self.page.exists())
        self.assertRegex(self.read_log()["started_at"], ISO_RE)

    def test_begin_with_log_but_no_start(self):
        self.stamp("--doc", "方案=docs/plan.md", "--annotate")
        before, page = self.read_log(), self.page.read_bytes()
        self.stamp("--begin")
        after = self.read_log()
        self.assertRegex(after.pop("started_at"), ISO_RE)
        self.assertEqual(after, before)
        self.assertEqual(self.page.read_bytes(), page)

    def test_begin_overwrites_old_start(self):
        self.stamp("--begin")
        self.set_started_at(OLD)
        self.stamp("--begin")
        self.assertNotEqual(self.read_log()["started_at"], OLD)

    def test_begin_takes_no_other_options(self):
        for extra in ("--remove", "--annotate", "--event=x", "--doc=方案=docs/plan.md"):
            with self.subTest(extra):
                self.stamp("--begin", extra, code=64)
        self.assertFalse(self.log.exists())


class WorkTest(WorkCase):
    def test_stamp_writes_work_and_clears_start(self):
        self.stamp("--begin")
        started_at = self.read_log()["started_at"]
        self.stamp()
        log = self.read_log()
        self.assertNotIn("started_at", log)
        work = log["revisions"][0]["work"]
        self.assertEqual(work["started_at"], started_at)
        self.assertIs(type(work["elapsed_seconds"]), int)
        self.assertGreaterEqual(work["elapsed_seconds"], 0)

    def test_start_in_the_future_gives_zero(self):
        self.stamp("--begin")
        self.set_started_at("2999-01-01T00:00:00+08:00")
        self.stamp()
        self.assertEqual(self.revisions()[0]["work"]["elapsed_seconds"], 0)

    def test_start_is_kept_when_nothing_is_appended(self):
        self.stamp()
        self.stamp("--begin")
        self.set_started_at(OLD)
        self.assertIn("留到下次", self.usage_line(self.stamp()))
        self.assertEqual(self.read_log()["started_at"], OLD)
        self.assertEqual(len(self.revisions()), 1)
        self.source.write_text("改", encoding="utf-8")
        self.stamp("--doc", "方案=docs/plan.md")
        self.assertEqual(self.revisions()[1]["work"]["started_at"], OLD)
        self.assertNotIn("started_at", self.read_log())

    def test_no_start_means_no_work(self):
        self.assertEqual(self.usage_line(self.stamp()), "用量：没记开始时间")
        self.assertNotIn("work", self.revisions()[0])

    def test_unreadable_start_does_not_block_stamping(self):
        for value in ("昨天", 5):
            with self.subTest(value):
                self.stamp("--begin")
                self.set_started_at(value)
                self.page.write_text(PAGE + str(value), encoding="utf-8")
                self.assertEqual(self.usage_line(self.stamp()), "用量：没记开始时间")
                self.assertNotIn("work", self.revisions()[-1])


class TokenTest(WorkCase):
    def setUp(self):
        super().setUp()
        self.config = self.tmp / "config"
        self.project = self.config / "projects" / "-some-project"
        self.main_file = self.project / (SESSION + ".jsonl")
        self.agent_file = self.project / SESSION / "subagents" / "agent-a.jsonl"
        self.agent_file.parent.mkdir(parents=True)
        self.env = {"CLAUDE_CONFIG_DIR": str(self.config), "CLAUDE_CODE_SESSION_ID": SESSION}
        # 开始于 571 秒前，即 9 分 31 秒。
        self.start = datetime.now(timezone.utc).replace(microsecond=0) - timedelta(seconds=571)
        self.stamp("--begin")
        self.set_started_at(self.start.astimezone().isoformat(timespec="seconds"))

    def row(self, ident, offset, output=0, read=0, write=0, plain=0, **changes):
        """一行 assistant 记录，时间是开始后 offset 秒。"""
        at = (self.start + timedelta(seconds=offset)).strftime("%Y-%m-%dT%H:%M:%S.500Z")
        usage = {"output_tokens": output, "cache_read_input_tokens": read,
                 "cache_creation_input_tokens": write, "input_tokens": plain}
        row = {"type": "assistant", "timestamp": at,
               "message": {"id": ident, "model": "m", "content": [{"type": "text", "text": "会话里的话"}], "usage": usage}}
        row.update(changes)
        return json.dumps(row, ensure_ascii=False) + "\n"

    def stamped_work(self):
        self.result = self.stamp(env=self.env)
        return self.revisions()[-1]["work"]

    def test_main_and_subagents_are_summed_once_per_request(self):
        self.main_file.write_text(
            self.row("a", 10, 60000, 2000000, 700000, 5) + self.row("a", 11, 60000, 2000000, 700000, 5)
            + self.row("b", 20, 1, 2, 3, 4), encoding="utf-8")
        # 子代理的记录里可能抄有主会话的同一次请求。
        self.agent_file.write_text(self.row("a", 10, 60000, 2000000, 700000, 5) + self.row("c", 30, 3000, 30000),
                                   encoding="utf-8")
        work = self.stamped_work()
        self.assertEqual(work["tokens"], {"output": 63001, "cache_read": 2030002, "cache_write": 700003, "input": 9})
        self.assertEqual(work["requests"], 3)
        self.assertNotIn("tokens_note", work)
        self.assertRegex(self.usage_line(self.result),
                         r"^用量：用时 9 分 3\d 秒，输出 6\.3 万 token，读入 273 万 token（3 次请求）$")
        footer = self.usage_line(self.result)[len("用量："):]
        self.assertIn("<br>%s</li>" % footer, self.page.read_text(encoding="utf-8"))
        self.assertNotIn("会话里的话", self.log.read_text(encoding="utf-8"))

    def test_requests_outside_the_window_are_ignored(self):
        self.main_file.write_text(self.row("early", -5, 100) + self.row("in", 0, 7) + self.row("late", 5000, 100),
                                  encoding="utf-8")
        work = self.stamped_work()
        self.assertEqual((work["tokens"]["output"], work["requests"]), (7, 1))

    def test_bad_and_irrelevant_lines_are_skipped(self):
        good = self.row("a", 10, 7)
        bad = ["{坏了\n", "\n", "[]\n", "5\n", self.row("x", 1, 100, type="user"), self.row("x", 1, 100, timestamp="昨天"),
               self.row("x", 1, 100, timestamp=None), self.row("x", 1, 100, message=None), self.row("x", 1, 100, message={"id": "x"}),
               self.row("x", 1, message={"id": "x", "model": "<synthetic>", "usage": {"output_tokens": 0}})]
        self.main_file.write_bytes("".join(bad).encode("utf-8") + b"\xff\xfe\n" + good.encode("utf-8") + good[:40].encode("utf-8"))
        work = self.stamped_work()
        self.assertEqual((work["tokens"]["output"], work["requests"]), (7, 1))

    def assert_no_tokens(self, note):
        work = self.stamped_work()
        self.assertIsNone(work["tokens"])
        self.assertIsNone(work["requests"])
        self.assertIn(note, work["tokens_note"])
        self.assertRegex(self.usage_line(self.result), r"^用量：用时 9 分 3\d 秒，没取到 token：" + note)
        self.assertIn("没取到 token：" + note, self.page.read_text(encoding="utf-8"))

    def test_outside_claude_code(self):
        self.env = {}
        self.assert_no_tokens("不在 Claude Code 里运行")

    def test_transcript_not_found(self):
        self.assert_no_tokens("找不到会话记录")

    def test_unreadable_transcript_does_not_block_stamping(self):
        # 目录当文件读一定出错，不依赖权限位。
        self.main_file.mkdir()
        self.assert_no_tokens("读会话记录出错")


if __name__ == "__main__":
    unittest.main()
