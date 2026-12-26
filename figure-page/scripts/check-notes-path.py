#!/usr/bin/env python3
# 改自 sdflow 评审页的批注实现。
"""check-notes-path.py — 判定粘回文本里的意见文件路径能不能写。

用法：
  python3 scripts/check-notes-path.py --stdin <<'FIGURE_PAGE_NOTES_PATH'
  <P>
  FIGURE_PAGE_NOTES_PATH

P 是粘回文本第一行第一个反引号里的内容。它来自粘贴，不可信，所以只从 stdin 读，不进命令行。

P 有两种写法，都由 stamp-page.py 写进页面：
  仓库相对路径   页面在 git 仓里。仓根取当前目录的 git rev-parse --show-toplevel。
  绝对路径       页面不在 git 仓里。
通过的条件：文件名以 .review-notes.md 结尾；路径里没有反斜杠、..、. 和空段；
同目录有对应的页面；所在目录的真实路径没有越出 git 仓；目标不是符号链接，也不是目录。
对应的页面指 <页名>.html，或数据块里写明用这个意见文件的页面（stamp-page.py --notes）。

退出码：0 通过，stdout 是绝对路径 | 1 不通过，stderr 说明原因 | 64 用法错误
只读，不建文件。
"""
import importlib.util
import os
import sys
from pathlib import Path

# 不在 Skill 目录里留 __pycache__。
sys.dont_write_bytecode = True

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROG = "check-notes-path.py"
EXIT_OK, EXIT_REJECT, EXIT_USAGE = 0, 1, 64
HERE = Path(__file__).resolve().parent


def load_stamp():
    spec = importlib.util.spec_from_file_location("figure_page_stamp", str(HERE / "stamp-page.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stamp = load_stamp()


def reject(cause):
    stamp.emit("这个路径不能写入：%s" % cause, "给出正确路径，或回复「不落盘，直接处理」", prog=PROG)
    return EXIT_REJECT, None


def uses_notes_file(page, notes_name):
    """页面的数据块是否写明用这个意见文件。读不了的页面当作没有。"""
    try:
        data = stamp.parse_page_data(stamp.scan(stamp.read_page(page)).data_text)
    except stamp.Failure:
        return False
    stored = (data or {}).get("notes_path")
    return isinstance(stored, str) and stored.rsplit("/", 1)[-1] == notes_name


def find_page(directory, notes_name):
    """同目录里用这个意见文件的页面；没有返回 None。"""
    stem = notes_name[:-len(stamp.NOTES_SUFFIX)]
    for suffix in stamp.PAGE_SUFFIXES:
        page = directory / (stem + suffix)
        if page.is_file():
            return page
    for page in sorted(directory.iterdir()):
        if page.suffix.lower() in stamp.PAGE_SUFFIXES and page.is_file() and uses_notes_file(page, notes_name):
            return page
    return None


def check(p):
    """返回（退出码, 可写入的绝对路径或 None）；不通过时已向 stderr 说明。"""
    if not p.strip():
        return reject("路径是空的")
    if "\\" in p or "\0" in p:
        return reject("路径含反斜杠或空字符")
    absolute = os.path.isabs(p)
    segments = p.lstrip("/").split("/")
    if any(s in ("", ".", "..") for s in segments):
        return reject("路径含 ..、. 或空段")
    name = segments[-1]
    if not name.endswith(stamp.NOTES_SUFFIX) or name == stamp.NOTES_SUFFIX:
        return reject("文件名不是 <页名>%s" % stamp.NOTES_SUFFIX)

    if absolute:
        target = Path(p)
        root = None
    else:
        root = stamp.repo_root(os.getcwd())
        if root is None:
            return reject("这是仓库相对路径，但当前目录不在 git 仓里")
        target = root.joinpath(*segments)
    parent = target.parent
    if not parent.is_dir():
        return reject("所在目录不存在（意见可能来自别的仓）")
    real_parent = Path(os.path.realpath(parent))
    # 绝对路径不用再比：意见文件和页面同目录，目标又不许是符号链接，写不到页面所在目录之外。
    if root is not None and real_parent != root and root not in real_parent.parents:
        return reject("所在目录的真实路径越出了 git 仓")
    if target.is_symlink():
        return reject("目标是符号链接")
    if target.is_dir():
        return reject("目标是目录")
    try:
        page = find_page(parent, name)
    except OSError as exc:
        return reject("所在目录读不了（%s）" % exc)
    if page is None:
        return reject("同目录没有对应的页面")
    return EXIT_OK, str(target)


def main(argv):
    if argv != ["--stdin"]:
        stamp.emit("参数不对，只接受 --stdin", "路径从 stdin 传入：%s --stdin <<'FIGURE_PAGE_NOTES_PATH'" % PROG,
                      prog=PROG)
        return EXIT_USAGE
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    first = raw.split("\n", 1)[0]
    code, target = check(first[:-1] if first.endswith("\r") else first)
    if code == EXIT_OK:
        print(target)
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
