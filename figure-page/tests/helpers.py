# figure-page 测试的公用部分：在系统临时目录里建仓、跑脚本。
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SKILL = Path(__file__).resolve().parents[1]
SCRIPTS = SKILL / "scripts"
FIXTURES = Path(__file__).resolve().parent / "fixtures"
NOTE_ID = "00112233445566aa"
OTHER_ID = "ffeeddccbbaa9988"
NO_BROWSER = str(Path(__file__).resolve().parent / "no-such-browser")

PAGE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width">
<title>小样例</title>
</head>
<body>
<main><h1 id="top">小样例</h1><p>第一句话。</p></main>
</body>
</html>
"""


def run_script(name, *args, cwd=None, stdin=None, env=None):
    """跑一个脚本。按字节传 stdin，换行不被改写。env 是要加上的环境变量。"""
    # 去掉会话号，测试才不会去读跑测试的人自己的会话记录。
    full_env = {k: v for k, v in os.environ.items() if k not in ("CLAUDE_CODE_SESSION_ID", "CLAUDE_CONFIG_DIR")}
    # 指向不存在的浏览器，登记时就不会真的去导出 PDF。要测导出的用例自己覆盖这一项。
    full_env["FIGURE_PAGE_CHROME"] = NO_BROWSER
    full_env.update(env or {})
    r = subprocess.run([sys.executable, str(SCRIPTS / name), *map(str, args)], cwd=str(cwd) if cwd else None,
                       input=(stdin or "").encode("utf-8"), env=full_env, capture_output=True, timeout=60)
    return subprocess.CompletedProcess(r.args, r.returncode, r.stdout.decode("utf-8"), r.stderr.decode("utf-8"))


def notes_text(page="docs/page.html", ids=(NOTE_ID,)):
    """意见文件里的一轮意见，形态和复制文本末尾的 JSON 块相同。"""
    notes = [{"n": i + 1, "id": ident, "heading": "小样例", "anchor": "top", "src": "plan.md#一", "quote": "第一句话",
              "before": "小样例", "after": "。", "comment": "意见 %d" % (i + 1), "inFigure": False}
             for i, ident in enumerate(ids)]
    block = {"v": 1, "tool": "figure-page", "page": page, "copied_at": "2026-01-02 03:04:05", "notes": notes}
    return "# 评审意见\n\n```json\n%s\n```\n" % json.dumps(block, ensure_ascii=False)


class RepoCase(unittest.TestCase):
    """每个用例一个临时 git 仓：docs/page.html 和 docs/plan.md。"""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="figure-page-test-")).resolve()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.repo = self.tmp / "repo"
        self.docs = self.repo / "docs"
        self.docs.mkdir(parents=True)
        subprocess.run(["git", "init", "-q", str(self.repo)], check=True)
        self.page = self.docs / "page.html"
        self.page.write_bytes(PAGE.encode("utf-8"))
        self.source = self.docs / "plan.md"
        self.source.write_text("# 方案\n", encoding="utf-8")
        self.notes = self.docs / "page.review-notes.md"
        self.log = self.docs / "page.revisions.json"

    def stamp(self, *args, code=0, env=None):
        r = run_script("stamp-page.py", self.page, *args, cwd=self.repo, env=env)
        self.assertEqual(r.returncode, code, r.stdout + r.stderr)
        return r

    def revisions(self):
        return json.loads(self.log.read_text(encoding="utf-8"))["revisions"]

    def data(self):
        """页面里的数据块。"""
        text = self.page.read_text(encoding="utf-8")
        return json.loads(text.split('id="fpa-data">', 1)[1].split("</script>", 1)[0])
