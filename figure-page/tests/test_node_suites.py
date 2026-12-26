# 改自 sdflow 评审页的测试包装。
"""把两组 node 测试接进 unittest，一条命令跑全。缺 node 或 Playwright 时跳过并说明。"""
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

TESTS = Path(__file__).resolve().parent
NODE = shutil.which("node")


@unittest.skipIf(NODE is None, "没有 node，JS 测试没有跑")
class NodeSuites(unittest.TestCase):
    def run_node(self, path):
        env = dict(os.environ, FIGURE_PAGE_PYTHON=sys.executable)
        r = subprocess.run([NODE, "--test", str(path)], capture_output=True, text=True, encoding="utf-8",
                           errors="replace", timeout=600, env=env)
        self.assertEqual(r.returncode, 0, r.stdout[-6000:] + r.stderr[-2000:])

    def test_pure_functions(self):
        self.run_node(TESTS / "annotate_pure.test.js")

    def test_real_browser(self):
        dom = TESTS / "dom"
        # 真起一次浏览器：装了 Playwright 但没装 Chromium 时，node 那边会全部跳过，这里不能算通过。
        probe = subprocess.run([NODE, "-e", "require('playwright').chromium.launch().then(b => b.close())"],
                               cwd=str(dom), capture_output=True, timeout=120)
        if probe.returncode != 0:
            self.skipTest("Playwright 或它的 Chromium 不可用，真浏览器测试没有跑。装法见 tests/dom/package.json，或设 NODE_PATH")
        self.run_node(dom / "figure_page_dom.test.js")


if __name__ == "__main__":
    unittest.main()
