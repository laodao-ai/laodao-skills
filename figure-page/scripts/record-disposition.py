#!/usr/bin/env python3
# 改自 sdflow 评审页的批注实现。
"""record-disposition.py — 把一批意见的处置追加进意见文件。

用法（路径和处置都来自粘贴或模型，经 stdin 传入，不进命令行）：
  python3 scripts/record-disposition.py --stdin <<'FIGURE_PAGE_DISPOSITION'
  docs/plan.review-notes.md
  {"page":"plan.html","dispositions":[{"id":"9f2c4e1a0b7d3c55","action":"采纳","detail":"已改第二节"}]}
  FIGURE_PAGE_DISPOSITION

第 1 行是意见文件路径，写法和判定同 check-notes-path.py。其余行是一个 JSON 对象：
  page          页面文件名
  dispositions  [{id, action, detail[, issue]}]
                action 取 采纳 / 部分采纳 / 不采纳 / 转 issue。只有 转 issue 带 issue，且必须带。
每个 id 都要是该页意见文件里已有的意见，同一批里不能重复。有一条不对就整批不写。
通过后在意见文件末尾追加一个 JSON 代码块：{"v":1,"tool":"figure-page","kind":"disposition",...}

退出码：0 已写入 | 1 校验不通过或写入失败，stderr 说明并列出合法 id | 64 用法错误
"""
import contextlib
import importlib.util
import io
import json
import sys
from pathlib import Path

# 不在 Skill 目录里留 __pycache__。
sys.dont_write_bytecode = True

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROG = "record-disposition.py"
EXIT_OK, EXIT_REJECT, EXIT_USAGE = 0, 1, 64
HERE = Path(__file__).resolve().parent
ITEM_KEYS = {"id", "action", "detail", "issue"}


def load_sibling(filename, name):
    spec = importlib.util.spec_from_file_location(name, str(HERE / filename))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


checker = load_sibling("check-notes-path.py", "figure_page_check_notes_path")
stamp = checker.stamp


def fail(problem, fix, code=EXIT_REJECT):
    stamp.emit(problem, fix, prog=PROG)
    return code


def parse_payload(raw):
    """返回（路径, 载荷, 错误原因）。"""
    first, _, rest = raw.partition("\n")
    path = first[:-1] if first.endswith("\r") else first
    if not path.strip():
        return None, None, "第 1 行（意见文件路径）是空的"
    try:
        payload = json.loads(rest)
    except (ValueError, RecursionError) as exc:
        return None, None, "第 2 行起不是合法 JSON（%s）" % exc
    if not isinstance(payload, dict):
        return None, None, "JSON 顶层要是对象"
    if not isinstance(payload.get("page"), str) or not payload["page"]:
        return None, None, "缺少 page（页面文件名）"
    if not isinstance(payload.get("dispositions"), list) or not payload["dispositions"]:
        return None, None, "dispositions 要是非空数组"
    return path, payload, None


def check_items(items, legal_ids):
    """返回（整理后的处置, 问题列表）。问题一次报全，免得改一条跑一次。"""
    clean, problems, seen = [], [], set()
    for position, item in enumerate(items, 1):
        label = "第 %d 条" % position
        if not isinstance(item, dict):
            problems.append("%s不是对象" % label)
            continue
        extra = sorted(set(item) - ITEM_KEYS)
        if extra:
            problems.append("%s有不认识的字段 %s" % (label, "、".join(extra)))
        ident, action, detail = item.get("id"), item.get("action"), item.get("detail")
        if not isinstance(ident, str):
            problems.append("%s缺少 id" % label)
        elif ident in seen:
            problems.append("%s的 id %s 在同一批里重复" % (label, ident))
        elif ident not in legal_ids:
            problems.append("%s的 id %s 不是该页已落盘的意见" % (label, ident))
        if isinstance(ident, str):
            seen.add(ident)
        if action not in stamp.ACTIONS:
            problems.append("%s的 action %r 不在 %s 里" % (label, action, " / ".join(stamp.ACTIONS)))
        if not isinstance(detail, str) or not detail.strip():
            problems.append("%s缺少一句说明（detail）" % label)
        entry = {"id": ident, "action": action, "detail": detail}
        if action == stamp.TRANSFER:
            entry["issue"] = item.get("issue")
            if not isinstance(entry["issue"], str) or not entry["issue"].strip():
                problems.append("%s是「转 issue」，但没有 issue 编号" % label)
        elif "issue" in item:
            problems.append("%s不是「转 issue」，不能带 issue" % label)
        clean.append(entry)
    return clean, problems


def run(argv):
    if argv != ["--stdin"]:
        return fail("参数不对，只接受 --stdin", "内容从 stdin 传入：%s --stdin <<'FIGURE_PAGE_DISPOSITION'" % PROG,
                    EXIT_USAGE)
    raw = sys.stdin.buffer.read().decode("utf-8", errors="replace")
    path, payload, error = parse_payload(raw)
    if error:
        return fail("输入格式不对：%s" % error,
                    "第 1 行写意见文件路径，第 2 行起写 {\"page\":…,\"dispositions\":[…]}")

    # check() 不通过时已经自己说明了原因。
    code, target = checker.check(path)
    if code != EXIT_OK:
        return EXIT_REJECT
    target = Path(target)
    try:
        original = target.read_bytes()
        original.decode("utf-8-sig")
    except FileNotFoundError:
        return fail("意见文件不存在：%s" % path, "先把粘回的意见追加进去，再记处置")
    except (OSError, UnicodeDecodeError) as exc:
        return fail("意见文件读不了：%s（%s）" % (path, exc), "检查权限和编码（要是 UTF-8）")

    page_name = payload["page"].rsplit("/", 1)[-1]
    # 坏块之类的提示属于刷新页面时的事，这里只要合法 id。
    with contextlib.redirect_stderr(io.StringIO()):
        notes, _ = stamp.read_saved_blocks(target, page_name)
    legal_ids = {note["id"] for note in notes if note["id"]}
    clean, problems = check_items(payload["dispositions"], legal_ids)
    if problems:
        legal = "、".join(sorted(legal_ids)) or "（没有）"
        return fail("处置没有写入：%s" % "；".join(problems), "改正后重跑。%s 的合法 id：%s" % (page_name, legal))

    block = {"v": 1, "tool": "figure-page", "kind": "disposition", "page": payload["page"], "at": stamp.now_text(),
             "dispositions": clean}
    # JSON 是单行，不会和围栏行相同，说明里有反引号也不会提前闭合。
    text = "```json\n%s\n```\n" % json.dumps(block, ensure_ascii=False, separators=(",", ":"))
    separator = b"" if not original or original.endswith(b"\n") else b"\n"
    try:
        stamp.write_atomic(target, original + separator + stamp.clean_text(text).encode("utf-8"))
    except stamp.Failure as failure:
        return fail(failure.problem, failure.fix)
    print("已记录 %d 条处置：%s" % (len(clean), target))
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(run(sys.argv[1:]))
