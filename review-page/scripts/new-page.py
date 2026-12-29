#!/usr/bin/env python3
"""new-page.py — 生成一个单文件的空页面，内联建议的样式和脚本。

用法：
  python3 scripts/new-page.py <out.html> --title "<标题>"

样式取自 assets/template.css，脚本取自 assets/template.js。正文写在 <main> 里，目录由脚本生成。
同时把开始时间记进页面同目录的 <页名>.revisions.json，登记版本时用它算用时和 token。

stdout 第一行：页面：<绝对路径>
退出码：0 成功 | 2 目标文件已存在、写不了 | 64 用法错误
"""
import argparse
import html
import importlib.util
import sys
from pathlib import Path

# 不在 Skill 目录里留 __pycache__。
sys.dont_write_bytecode = True

PROG = "new-page.py"
EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 2, 64

TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>%(title)s</title>
<style>
%(css)s</style>
</head>
<body>
<main>
<!-- 从这里开始写。首屏用 <header class="hero">，下面每一节用 <section id="…">。左侧目录按各节的标题和节里的 <h3> 内容小标题自动生成。 -->
</main>
<script>
%(js)s</script>
</body>
</html>
"""


def load_stamp():
    path = Path(__file__).resolve().parent / "stamp-page.py"
    spec = importlib.util.spec_from_file_location("review_page_stamp", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stamp = load_stamp()


class Parser(argparse.ArgumentParser):
    """argparse 默认的用法错误退出码是 2，和「目标已存在」冲突，改为 64。"""

    def error(self, message):
        raise stamp.Failure(EXIT_USAGE, "参数不对：%s" % message, "按 --help 修正")


def read_asset(name):
    try:
        return (stamp.ASSET_DIR / name).read_text(encoding="utf-8")
    except OSError as exc:
        raise stamp.Failure(EXIT_FAIL, "读不了 %s（%s）" % (name, exc), "重新安装 review-page")


def run(argv):
    parser = Parser(prog=PROG, allow_abbrev=False, description="生成一个单文件的空页面")
    parser.add_argument("out", help="要生成的页面路径")
    parser.add_argument("--title", required=True, help="页面标题")
    args = parser.parse_args(argv)
    if not args.title.strip():
        raise stamp.Failure(EXIT_USAGE, "--title 是空的", "给一个标题")
    out = stamp.real_location(args.out)
    # 登记版本的脚本只认这两种后缀，生成时就拦住。
    if out.suffix.lower() not in stamp.PAGE_SUFFIXES:
        raise stamp.Failure(EXIT_USAGE, "页面要是 .html 文件：%s" % args.out, "核对路径")

    page = TEMPLATE % {"title": html.escape(args.title.strip(), quote=False),
                       "css": read_asset("template.css"), "js": read_asset("template.js")}
    try:
        # x 模式：文件已存在就报错，检查和创建之间没有空隙。
        with open(out, "x", encoding="utf-8", newline="\n") as fh:
            fh.write(page)
    except FileExistsError:
        raise stamp.Failure(EXIT_FAIL, "文件已存在：%s" % out, "换一个文件名，或者直接改这个文件")
    except OSError as exc:
        raise stamp.Failure(EXIT_FAIL, "写不了 %s（%s）" % (out, exc), "检查目录在不在、有没有权限")
    try:
        stamp.begin(out)
    except stamp.Failure as failure:
        # 页面已经建好，只是缺用量，不算失败。
        stamp.warn("没记下开始时间：%s" % failure.problem, failure.fix, prog=PROG)
    print("页面：%s" % out)
    return EXIT_OK


def main(argv=None):
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except stamp.Failure as failure:
        stamp.emit(failure.problem, failure.fix, prog=PROG)
        return failure.code


if __name__ == "__main__":
    sys.exit(main())
