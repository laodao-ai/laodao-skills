#!/usr/bin/env python3
"""stamp-page.py — 登记页面和源文件的版本，把版本信息注入页面；可选加上批注能力。

用法：
  stamp-page.py <page.html> [--doc "<标签>=<源文件路径>" ...] [--event "<这次为什么出页>"]
                [--annotate | --no-annotate] [--pdf | --no-pdf] [--notes <意见文件路径>] [--title <标题>]
  stamp-page.py <page.html> --begin
  stamp-page.py <page.html> --remove

登记版本（总是做）：页面内容、源文件内容、已落盘意见数、处置数，任一样和上一条记录不同，
就往页面同目录的 <页名>.revisions.json 追加一条。都没变就不追加，只刷新注入段。
记用量：--begin 只把开始时间记进 <页名>.revisions.json，不登记，不改页面；页面可以还没写。
下次追加记录时算出用时和 token，写进那条记录的 work，并清掉开始时间。token 只在 Claude Code 里取得到。
加批注：缺省就有。--no-annotate 关掉，之后不带开关则沿用上次的选择。
导出 PDF：缺省就有，--no-pdf 关掉，选择同样会沿用。登记完用本机的 Chrome、Edge 或 Chromium
写出页面同目录的 <页名>.pdf。没有浏览器、页面样式里没有 @page、导出失败时提示一句，登记照样成功。
同名的 PDF 不是上次导出的那份时不覆盖。环境变量 REVIEW_PAGE_CHROME 可以指定浏览器程序的路径。

注入的内容放在页面 </body> 之前，用一对标记注释包住，全部内联。再跑一次是替换。
不带 --doc / --notes / --title / --annotate / --pdf 时沿用上次的参数。参数记在注入的数据块里；
整页重写后数据块没了，就用 <页名>.revisions.json 里留的那份。
--remove 删掉注入段，页面回到注入前的字节。修改日志保留，记住的参数清掉。

意见文件缺省是页面同目录的 <页名>.review-notes.md，处置也记在里面。
附属文件是意见文件、修改日志和 PDF。
--notes 指定的文件必须在页面同目录，且以 .review-notes.md 结尾，否则粘回时过不了 check-notes-path.py。

stdout 第一行：页面：<绝对路径>
退出码：0 成功 | 2 页面或源文件缺失、附属文件读不了、写入失败 | 64 用法错误（含页面带 CSP meta）
"""
import argparse
import glob
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime, timezone
from html.parser import HTMLParser
from pathlib import Path

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROG = "stamp-page.py"
EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 2, 64
ASSET_DIR = Path(__file__).resolve().parent.parent / "assets"
NOTES_SUFFIX = ".review-notes.md"
REVISIONS_SUFFIX = ".revisions.json"
PDF_SUFFIX = ".pdf"
PDF_TIMEOUT = 60
PAGE_SUFFIXES = (".html", ".htm")

# 这个 Skill 原名 figure-page。注入标记和数据里的 tool 值沿用旧名，改了就认不出已有的页面和修改日志。
START_MARK = "figure-page:start"
END_MARK = "figure-page:end"
DATA_ID = "fpa-data"
DATA_V = 1
LOG_V = 1

# 末尾的换行属于注入内容，--remove 时一起删，页面才能回到原来的字节。
BLOCK_TEMPLATE = """<!-- figure-page:start 由 stamp-page.py 生成，不要手改 -->
<style id="fpa-style">
{{CSS}}</style>
{{FOOTER}}
<script type="application/json" id="fpa-data">{{DATA}}</script>
{{SCRIPTS}}<!-- figure-page:end -->
"""
PLACEHOLDER_RE = re.compile(r"\{\{([A-Z]+)\}\}")


class Failure(Exception):
    def __init__(self, code, problem, fix):
        super().__init__(problem)
        self.code, self.problem, self.fix = code, problem, fix


def one_line(text):
    return " ".join(str(text).split())


def emit(problem, fix, prog=PROG):
    print("%s: 错误：%s。处理：%s" % (prog, one_line(problem), one_line(fix)), file=sys.stderr)


def warn(problem, fix, prog=PROG):
    print("%s: 注意：%s。处理：%s" % (prog, one_line(problem), one_line(fix)), file=sys.stderr)


class Parser(argparse.ArgumentParser):
    """argparse 默认的用法错误退出码是 2，和「页面缺失」冲突，改为 64。"""

    def error(self, message):
        raise Failure(EXIT_USAGE, "参数不对：%s" % message, "按 --help 修正")


# ── 路径 ────────────────────────────────────────────────────────────────────

def repo_root(directory):
    """directory 所在 git 仓的根（真实路径）；不在仓内返回 None。

    从页面所在目录取，不从当前目录取：脚本可能在别的目录里被调用。
    """
    try:
        r = subprocess.run(["git", "-C", str(directory), "rev-parse", "--show-toplevel"],
                           capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    top = r.stdout.strip()
    return Path(os.path.realpath(top)) if r.returncode == 0 and top else None


def real_location(path):
    """目录取真实路径，文件名保留原样。macOS 的 /var 是链接，不取真实路径就对不上 git 给的仓根。"""
    absolute = Path(os.path.abspath(path))
    return Path(os.path.realpath(absolute.parent)) / absolute.name


def portable_path(path, root):
    """仓内写仓库相对路径，仓外写绝对路径。"""
    located = real_location(path)
    if root is not None:
        try:
            return located.relative_to(root).as_posix()
        except ValueError:
            pass
    return located.as_posix()


def resolve_portable(stored, root):
    """portable_path 的反向。没有仓根时相对路径无从解析，返回 None。"""
    if os.path.isabs(stored):
        return Path(stored)
    return None if root is None else root / stored


# ── 读页面 ──────────────────────────────────────────────────────────────────

class PageScanner(HTMLParser):
    """用解析器找位置，不用正则：脚本字符串和注释里也可能出现 </body>。"""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.has_csp = False
        self.title = None
        self.data_text = None
        self.body_end = None
        self.html_end = None
        self.starts = []
        self.ends = []
        self._svg_depth = 0
        self._capture = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "svg":
            self._svg_depth += 1
        elif tag == "meta":
            if (attrs.get("http-equiv") or "").strip().lower() == "content-security-policy":
                self.has_csp = True
        elif tag == "title" and self.title is None and self._svg_depth == 0:
            # SVG 里也有 <title>，那是图的说明，不是页面标题。
            self.title = ""
            self._capture = "title"
        elif tag == "script" and attrs.get("id") == DATA_ID:
            self.data_text = ""
            self._capture = "data"

    def handle_endtag(self, tag):
        if tag == "svg":
            self._svg_depth = max(0, self._svg_depth - 1)
        elif tag in ("title", "script"):
            self._capture = None
        elif tag == "body":
            self.body_end = self.getpos()
        elif tag == "html":
            self.html_end = self.getpos()

    def handle_data(self, data):
        if self._capture == "title":
            self.title += data
        elif self._capture == "data":
            self.data_text += data

    def handle_comment(self, data):
        text = data.strip()
        if text.startswith(START_MARK):
            self.starts.append(self.getpos())
        elif text.startswith(END_MARK):
            self.ends.append(self.getpos())


def offset_of(text, position):
    """HTMLParser 的（行号, 列）换成字符偏移。它只按 \\n 计行，这里也只按 \\n。"""
    line, column = position
    start = 0
    for _ in range(line - 1):
        start = text.index("\n", start) + 1
    return start + column


def scan(text):
    scanner = PageScanner()
    scanner.feed(text)
    scanner.close()
    return scanner


def split_block(text):
    """返回（去掉注入段的页面, 数据块文本或 None, 有没有注入段）。"""
    scanner = scan(text)
    if not scanner.starts and not scanner.ends:
        return text, None, False
    if len(scanner.starts) != 1 or len(scanner.ends) != 1:
        raise Failure(EXIT_FAIL, "页面里的注入标记不成对", "手工删掉 %s 和 %s 之间的残留后重跑" % (START_MARK, END_MARK))
    start = offset_of(text, scanner.starts[0])
    end_comment = offset_of(text, scanner.ends[0])
    if end_comment < start:
        raise Failure(EXIT_FAIL, "页面里的注入标记顺序颠倒", "手工删掉残留的标记后重跑")
    end = text.index("-->", end_comment) + len("-->")
    if text.startswith("\n", end):
        end += 1
    return text[:start] + text[end:], scanner.data_text, True


def read_page(path):
    """按原始字节解码：换行符和 BOM 都要原样保留。"""
    try:
        return Path(path).read_bytes().decode("utf-8")
    except FileNotFoundError:
        raise Failure(EXIT_FAIL, "页面不存在：%s" % path, "确认路径，或先写好页面")
    except UnicodeDecodeError:
        raise Failure(EXIT_FAIL, "页面不是 UTF-8 编码：%s" % path, "把页面转成 UTF-8 后重跑")
    except OSError as exc:
        raise Failure(EXIT_FAIL, "页面读不了：%s（%s）" % (path, exc), "检查路径和权限")


def parse_page_data(data_text):
    """数据块文本 → dict；没有、不是合法 JSON 或不是本工具写的，返回 None。"""
    if data_text is None:
        return None
    try:
        data = json.loads(data_text)
    except (ValueError, RecursionError):
        return None
    if not isinstance(data, dict) or data.get("tool") != "figure-page":
        return None
    docs = data.get("docs")
    if not isinstance(data.get("args"), dict) or not isinstance(docs, list):
        return None
    if not all(isinstance(d, dict) and all(isinstance(d.get(k), str) for k in ("label", "path", "sha256")) for d in docs):
        return None
    return data


# ── 已落盘的意见和处置 ──────────────────────────────────────────────────────

ACTIONS = ("采纳", "部分采纳", "不采纳", "转 issue")
TRANSFER = "转 issue"
FENCE_OPEN_RE = re.compile(r"(`{3,})json")
ID_RE = re.compile(r"[0-9a-f]{16}")
SURROGATE_RE = re.compile("[\ud800-\udfff]")
NOTE_TEXT_FIELDS = ("id", "heading", "anchor", "src", "before", "after")


def clean_text(value):
    """孤立代理项换成 U+FFFD，否则写文件时编码会失败。"""
    return SURROGATE_RE.sub("\ufffd", value)


def clean_note(raw, copied_at):
    """规整一条意见；不合格返回 None。缺字段按空处理，字段类型不对算不合格。"""
    if not isinstance(raw, dict):
        return None
    if not isinstance(raw.get("quote"), str) or not isinstance(raw.get("comment"), str):
        return None
    note = {}
    for key in NOTE_TEXT_FIELDS:
        value = raw.get(key, "")
        if not isinstance(value, str):
            return None
        note[key] = clean_text(value)
    number = raw.get("n", 0)
    if isinstance(number, bool) or not isinstance(number, int):
        return None
    in_figure = raw.get("inFigure", False)
    if not isinstance(in_figure, bool):
        return None
    note["n"] = number
    note["inFigure"] = in_figure
    note["quote"] = clean_text(raw["quote"])
    note["comment"] = clean_text(raw["comment"])
    note["copied_at"] = copied_at
    if not ID_RE.fullmatch(note["id"]):
        note["id"] = ""
    return note


def clean_disposition(raw, at):
    """读取侧只丢弃用不了的条目；严格校验在 record-disposition.py 写入时做。"""
    if not isinstance(raw, dict):
        return None
    ident, action = raw.get("id"), raw.get("action")
    if not isinstance(ident, str) or not ID_RE.fullmatch(ident) or action not in ACTIONS:
        return None
    item = {"action": action, "at": at}
    for key in ("detail", "issue"):
        value = raw.get(key, "")
        if not isinstance(value, str):
            return None
        item[key] = clean_text(value)
    return ident, item


def iter_json_blocks(text):
    """依次给出（开围栏行号, JSON 文本）。

    只认三行形态：```json、一行以 { 开头的 JSON、同样长度的闭围栏。复制文本和处置都写成这个形态。
    """
    lines = [line[:-1] if line.endswith("\r") else line for line in text.split("\n")]
    i = 0
    while i < len(lines):
        m = FENCE_OPEN_RE.fullmatch(lines[i])
        if m and i + 2 < len(lines) and lines[i + 1].startswith("{") and lines[i + 2] == m.group(1):
            yield i + 1, lines[i + 1]
            i += 3
        else:
            i += 1


def read_saved_blocks(notes_path, page_name):
    """读意见文件，返回（意见列表, {意见 id: 处置}），只含 page_name 这一页的。

    同一个 id 出现多次时取最后一次，位置按首次出现。文件不存在返回空。
    读不了就报错：当成 0 条会往修改日志里记一条假的变化。
    """
    try:
        # utf-8-sig：去掉开头的 BOM，否则第一个块的开围栏行匹配不上。
        text = Path(notes_path).read_bytes().decode("utf-8-sig")
    except FileNotFoundError:
        return [], {}
    except (OSError, UnicodeDecodeError) as exc:
        raise Failure(EXIT_FAIL, "意见文件读不了：%s（%s）" % (notes_path, exc), "检查权限和编码（要是 UTF-8）")

    notes, dispositions, bad_lines = {}, {}, set()
    for line, payload in iter_json_blocks(text):
        try:
            data = json.loads(payload)
        except (ValueError, RecursionError):
            bad_lines.add(line)
            continue
        if not isinstance(data, dict) or not isinstance(data.get("page"), str):
            bad_lines.add(line)
            continue
        is_notes = isinstance(data.get("notes"), list)
        is_dispositions = data.get("kind") == "disposition" and isinstance(data.get("dispositions"), list)
        if not is_notes and not is_dispositions:
            bad_lines.add(line)
            continue
        if data["page"].rsplit("/", 1)[-1] != page_name:
            continue
        stamp = data.get("copied_at" if is_notes else "at", "")
        stamp = clean_text(stamp) if isinstance(stamp, str) else ""
        if is_notes:
            for raw in data["notes"]:
                note = clean_note(raw, stamp)
                if note is None:
                    bad_lines.add(line)
                    continue
                # 没有 id 的意见用内容当键，免得重复追加时出现两条。
                notes[note["id"] or (note["quote"], note["comment"])] = note
        else:
            for raw in data["dispositions"]:
                cleaned = clean_disposition(raw, stamp)
                if cleaned is None:
                    bad_lines.add(line)
                    continue
                dispositions[cleaned[0]] = cleaned[1]

    if bad_lines:
        warn("意见文件里有 %d 个 JSON 块读不出来（第 %s 行）" % (len(bad_lines), "、".join(map(str, sorted(bad_lines)))),
             "对照页面「复制意见」的原文修正，或忽略")
    matched = {ident: item for ident, item in dispositions.items() if ident in notes}
    if len(matched) < len(dispositions):
        warn("有 %d 条处置对不上任何意见，已忽略" % (len(dispositions) - len(matched)),
             "核对意见文件里处置块的 page 和 id")
    return list(notes.values()), matched


# ── 修改日志 ────────────────────────────────────────────────────────────────

def revisions_path(page):
    return page.parent / (page.stem + REVISIONS_SUFFIX)


def valid_record(record):
    return (isinstance(record, dict)
            and isinstance(record.get("n"), int)
            and isinstance(record.get("at"), str)
            and isinstance(record.get("page_sha256"), str)
            and isinstance(record.get("docs"), list)
            and all(isinstance(d, dict) and isinstance(d.get("rev"), int)
                    and all(isinstance(d.get(k), str) for k in ("label", "path", "sha256", "mtime"))
                    for d in record["docs"]))


def load_log(page):
    """读修改日志，不存在返回 None。损坏时报错停下：自动重建会把版本号悄悄归零。"""
    path = revisions_path(page)
    try:
        data = json.loads(path.read_bytes().decode("utf-8"))
    except FileNotFoundError:
        return None
    except (OSError, ValueError, RecursionError) as exc:
        raise Failure(EXIT_FAIL, "修改日志读不了：%s（%s）" % (path, exc), "修好这个文件；确定不要历史就移走它再重跑")
    if not (isinstance(data, dict) and isinstance(data.get("revisions"), list)
            and all(valid_record(r) for r in data["revisions"])):
        raise Failure(EXIT_FAIL, "修改日志的格式不对：%s" % path, "修好这个文件；确定不要历史就移走它再重跑")
    return data


def last_record(log):
    return log["revisions"][-1] if log and log["revisions"] else None


def match_doc(records, doc):
    """在一份源文件清单里找同一个文件：先认路径，再认标签（文件挪了位置但标签没换）。"""
    for key in ("path", "label"):
        for record in records:
            if record[key] == doc[key]:
                return record
    return None


def number_docs(docs, log):
    """给每个源文件补上 rev 和 mtime。哈希没变就沿用上次的 rev 和时间：同一版只该有一个时间。"""
    numbered = []
    revisions = log["revisions"] if log else []
    for doc in docs:
        # 从最近一条往前找：某一版漏带了这个源文件，再加回来时版本号接着算。
        previous = next((m for m in (match_doc(r["docs"], doc) for r in reversed(revisions)) if m), None)
        doc = dict(doc)
        if previous is None:
            doc["rev"] = 1
        elif previous["sha256"] != doc["sha256"]:
            doc["rev"] = previous["rev"] + 1
        else:
            doc["rev"], doc["mtime"] = previous["rev"], previous["mtime"]
        numbered.append(doc)
    return numbered


def describe_changes(last, page_sha256, docs, note_count, disposition_count):
    """相对上一条记录变了什么。没有上一条时返回空，由调用方按首次登记处理。"""
    if last is None:
        return []
    changed = []
    if last["page_sha256"] != page_sha256:
        changed.append("页面")
    for doc in docs:
        previous = match_doc(last["docs"], doc)
        if previous is None:
            changed.append("源文件：%s（新增）" % doc["label"])
        elif previous["sha256"] != doc["sha256"]:
            changed.append("源文件：%s" % doc["label"])
    for previous in last["docs"]:
        if match_doc(docs, previous) is None:
            changed.append("源文件：%s（移除）" % previous["label"])
    if last.get("notes", 0) != note_count:
        changed.append("意见")
    if last.get("dispositions", 0) != disposition_count:
        changed.append("处置")
    return changed


def minute(stamp):
    """ISO 8601 → 2026-12-26 12:04。"""
    return stamp[:16].replace("T", " ")


def version_texts(record, docs):
    """页尾、data-fp-version 和复制文本用的是同一句话，只在这里拼。"""
    page_text = "页面第 %d 版 · %s" % (record["n"], minute(record["at"]))
    docs_text = "；".join("%s 第 %d 版 · %s（%s）" % (d["label"], d["rev"], minute(d["mtime"]), d["path"].rsplit("/", 1)[-1])
                         for d in docs)
    if not docs_text:
        return {"page": page_text, "docs": "原文：没有登记", "all": page_text}
    return {"page": page_text, "docs": "原文：" + docs_text, "all": page_text + "\u3000原文：" + docs_text}


# ── 用时和 token ────────────────────────────────────────────────────────────

# 记录里的字段名 → 会话记录里 message.usage 的字段名。
TOKEN_FIELDS = {"output": "output_tokens", "cache_read": "cache_read_input_tokens",
                "cache_write": "cache_creation_input_tokens", "input": "input_tokens"}


class NoTokens(Exception):
    """取不到 token，内容是写进 tokens_note 的原因。"""


def parse_moment(stamp):
    """ISO 8601 → 带时区的时间。Python 3.9 的 fromisoformat 不认结尾的 Z。"""
    return datetime.fromisoformat(re.sub(r"Z$", "+00:00", stamp)).astimezone()


def transcript_files():
    """当前 Claude Code 会话的记录文件：主会话在前，后面是子代理的。"""
    session = os.environ.get("CLAUDE_CODE_SESSION_ID")
    if not session:
        raise NoTokens("不在 Claude Code 里运行")
    config = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
    # 会话号可能出现在不止一个项目目录下，项目目录用 * 匹配。
    base = os.path.join(glob.escape(config), "projects", "*", glob.escape(session))
    main_files = glob.glob(base + ".jsonl")
    if not main_files:
        # 只有子代理的记录时也算找不到：加出来的数会偏小，又看不出来。
        raise NoTokens("找不到会话记录")
    return main_files + glob.glob(os.path.join(base, "subagents", "*.jsonl"))


def request_usage(line, start, end):
    """会话记录的一行 → （请求 id, 各项 token）。不是这段时间内的模型请求就返回 None。"""
    try:
        row = json.loads(line)
        if row["type"] != "assistant" or not start <= parse_moment(row["timestamp"]) <= end:
            return None
        message = row["message"]
        if message.get("model") == "<synthetic>":
            # Claude Code 自己写的占位消息（如报错提示），没有请求模型。
            return None
        usage = message["usage"]
        return message["id"], {name: int(usage.get(field) or 0) for name, field in TOKEN_FIELDS.items()}
    except (ValueError, TypeError, KeyError, AttributeError, OverflowError, RecursionError):
        # 坏行跳过。会话还在进行，最后一行可能只写了一半。
        return None


def count_tokens(start, end):
    """返回（各项 token 之和, 请求数）。只取数字，不留会话里的文字。"""
    requests = {}
    for path in transcript_files():
        with open(path, "rb") as fh:
            for line in fh:
                found = request_usage(line, start, end)
                if found:
                    # 同一次请求拆成多行，每行带同样的用量，按 id 只留一份。
                    requests[found[0]] = found[1]
    return {name: sum(usage[name] for usage in requests.values()) for name in TOKEN_FIELDS}, len(requests)


def measure_work(started_at, end):
    """这一版的用时和 token。没记开始时间，或记的时间读不出来，返回 None。"""
    try:
        start = parse_moment(started_at)
    except (TypeError, ValueError, OverflowError):
        return None
    work = {"started_at": started_at, "elapsed_seconds": max(0, int((end - start).total_seconds())),
            "tokens": None, "requests": None}
    try:
        work["tokens"], work["requests"] = count_tokens(start, end)
    except NoTokens as reason:
        work["tokens_note"] = str(reason)
    except Exception as exc:
        # 用量只是附带信息，出什么错都不能挡住登记。
        work["tokens_note"] = "读会话记录出错：%s" % type(exc).__name__
    return work


def number_text(number):
    """一万以上写成 6.3 万，整万不带 .0。"""
    if number < 10000:
        return str(number)
    return re.sub(r"\.0$", "", "%.1f" % (number / 10000)) + " 万"


def duration_text(seconds):
    hours, minutes = seconds // 3600, seconds // 60 % 60
    text = "%d 小时 " % hours if hours else ""
    if seconds >= 60:
        text += "%d 分 " % minutes
    return text + "%d 秒" % (seconds % 60)


def work_text(work):
    """stdout 和页尾用同一句话。"""
    text = "用时 " + duration_text(work["elapsed_seconds"])
    tokens = work["tokens"]
    if tokens is None:
        return "%s，没取到 token：%s" % (text, work["tokens_note"])
    return "%s，输出 %s token，读入 %s token（%d 次请求）" % (
        text, number_text(tokens["output"]),
        number_text(tokens["cache_read"] + tokens["cache_write"] + tokens["input"]), work["requests"])


# ── 拼注入段 ────────────────────────────────────────────────────────────────

def json_for_script(value):
    """< > & 和 U+2028/2029 都写成 \\u 转义，内容里有 </script> 或 <!-- 也不会破坏页面。"""
    raw = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    for ch in ("<", ">", "&", "\u2028", "\u2029"):
        raw = raw.replace(ch, "\\u%04x" % ord(ch))
    return raw


def read_asset(name):
    path = ASSET_DIR / name
    try:
        return path.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise Failure(EXIT_FAIL, "Skill 自带的文件读不了：%s（%s）" % (path, exc), "重新安装 review-page")


def footer_html(text, revisions):
    """页尾版本信息。直接写成 HTML，禁用脚本时也看得到。"""
    items = []
    for record in reversed(revisions):
        head = "第 %d 版 · %s" % (record["n"], minute(record["at"]))
        if record.get("event"):
            head += " · " + str(record["event"])
        if record["n"] == 1 or not record.get("changed"):
            detail = "首次登记"
        else:
            detail = "变了：" + "、".join(str(c) for c in record["changed"])
        lines = [head, detail]
        if record.get("work"):
            lines.append(work_text(record["work"]))
        items.append("<li>%s</li>" % "<br>".join(html.escape(line) for line in lines))
    return ('<div class="fpa-version" id="fpa-version" data-no-annotate>\n'
            '<p class="fpa-version-line">%s</p>\n'
            '<details class="fpa-log"><summary>修改日志</summary>\n<ul>\n%s\n</ul></details>\n</div>'
            % (html.escape(text), "\n".join(items)))


def build_block(data, footer):
    assets = ["version"] + (["annotate"] if data["args"]["annotate"] else [])
    values = {
        "CSS": "".join(read_asset(name + ".css") for name in assets),
        "FOOTER": footer,
        "DATA": json_for_script(data),
        "SCRIPTS": "".join('<script id="fpa-%s-js">\n%s</script>\n' % (name, read_asset(name + ".js")) for name in assets),
    }
    # 单趟替换：替换进去的内容不会被再扫一遍，意见里写了 {{DATA}} 也不受影响。
    return PLACEHOLDER_RE.sub(lambda m: values[m.group(1)], BLOCK_TEMPLATE)


def insert_block(text, scanner, block):
    """插到 </body> 前；省略了 </body> 就插到 </html> 前，再没有就接在末尾。"""
    position = scanner.body_end or scanner.html_end
    at = len(text) if position is None else offset_of(text, position)
    return text[:at] + block + text[at:]


def iso_text(moment):
    return moment.astimezone().isoformat(timespec="seconds")


def now_text():
    return iso_text(datetime.now())


def write_atomic(path, data):
    """先写同目录临时文件再改名，失败不留半截文件。已有文件的权限位照搬。"""
    # 可能是符号链接：写到它指向的文件，不把链接替换掉。
    target = os.path.realpath(path)
    tmp = None
    try:
        # mkstemp 建的文件只有自己能读，所以新文件明确给 0644。
        mode = os.stat(target).st_mode & 0o777 if os.path.exists(target) else 0o644
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(target), prefix=".review-page-", suffix=".tmp")
        with os.fdopen(fd, "wb") as fh:
            fh.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, target)
        tmp = None
    except OSError as exc:
        raise Failure(EXIT_FAIL, "写不了 %s（%s）" % (path, exc), "检查目录权限和磁盘空间")
    finally:
        if tmp is not None:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def encode(text):
    try:
        return text.encode("utf-8")
    except UnicodeEncodeError as exc:
        raise Failure(EXIT_USAGE, "参数里有无法编码成 UTF-8 的字符（%s）" % exc, "检查 --title、--event 和 --doc")


def encode_log(log):
    return encode(json.dumps(log, ensure_ascii=False, indent=2) + "\n")


# ── 导出 PDF ────────────────────────────────────────────────────────────────

def find_browser():
    """本机能导出 PDF 的浏览器程序，找不到返回 None。指定了 REVIEW_PAGE_CHROME 就只认它。"""
    chosen = os.environ.get("REVIEW_PAGE_CHROME")
    if chosen:
        return chosen if os.path.isfile(chosen) else None
    paths = []
    if sys.platform == "darwin":
        for name in ("Google Chrome", "Microsoft Edge", "Chromium"):
            for folder in ("/Applications", os.path.expanduser("~/Applications")):
                paths.append("%s/%s.app/Contents/MacOS/%s" % (folder, name, name))
    elif os.name == "nt":
        for tail in (r"Google\Chrome\Application\chrome.exe", r"Microsoft\Edge\Application\msedge.exe"):
            for variable in ("ProgramFiles", "ProgramFiles(x86)", "LocalAppData"):
                if os.environ.get(variable):
                    paths.append(os.path.join(os.environ[variable], tail))
    for path in paths:
        if os.path.isfile(path):
            return path
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge"):
        found = shutil.which(name)
        if found:
            return found
    return None


def make_pdf(page, browser):
    """用浏览器把页面打印成 PDF，返回文件内容。"""
    # 用单独的用户目录：和作者正开着的浏览器互不影响，也不带进扩展。
    work_dir = tempfile.mkdtemp(prefix="review-page-pdf-")
    out = Path(work_dir) / "out.pdf"
    fix = "在浏览器里打开页面，点「导出 PDF」"
    try:
        done = subprocess.run(
            [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
             "--user-data-dir=" + os.path.join(work_dir, "profile"), "--no-pdf-header-footer",
             "--generate-pdf-document-outline", "--print-to-pdf=" + str(out), page.as_uri()],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=PDF_TIMEOUT)
        data = out.read_bytes() if out.exists() else b""
    except subprocess.TimeoutExpired:
        raise Failure(EXIT_FAIL, "浏览器 %d 秒没导出完 PDF" % PDF_TIMEOUT, fix)
    except OSError as exc:
        raise Failure(EXIT_FAIL, "浏览器跑不起来：%s（%s）" % (browser, exc), fix)
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)
    if done.returncode != 0 or not data.startswith(b"%PDF-"):
        raise Failure(EXIT_FAIL, "浏览器没导出 PDF（退出码 %d）" % done.returncode, fix)
    return data


def export_pdf(page, base, log):
    """在页面旁边写出 PDF，返回它的路径。修改日志里记下内容的哈希，下次据此认出是不是自己写的。"""
    target = page.parent / (page.stem + PDF_SUFFIX)
    try:
        current = hashlib.sha256(target.read_bytes()).hexdigest() if target.exists() else None
    except OSError as exc:
        raise Failure(EXIT_FAIL, "读不了 %s（%s）" % (target, exc), "移走它再重跑")
    if current and current != log.get("pdf_sha256"):
        raise Failure(EXIT_FAIL, "已有的 %s 不是上次导出的那份，没有覆盖" % target,
                      "改名或移走它再重跑；不要 PDF 就加 --no-pdf")
    stale = "。已有的 %s 还是以前导出的" % target.name if current else ""
    if not re.search(r"@page\s*\{", base):
        raise Failure(EXIT_FAIL, "页面样式里没有打印版式（@page），没有导出 PDF" + stale,
                      "把 assets/template.css 和 template.js 换进页面；不要 PDF 就加 --no-pdf")
    browser = find_browser()
    if browser is None:
        raise Failure(EXIT_FAIL, "没找到 Chrome、Edge 或 Chromium，没有导出 PDF" + stale,
                      "用 REVIEW_PAGE_CHROME 指定浏览器程序，或在页面上点「导出 PDF」")
    try:
        data = make_pdf(page, browser)
    except Failure as failure:
        raise Failure(failure.code, failure.problem + stale, failure.fix)
    write_atomic(target, data)
    write_atomic(revisions_path(page), encode_log(dict(log, pdf_sha256=hashlib.sha256(data).hexdigest())))
    return target


# ── 参数 ────────────────────────────────────────────────────────────────────

def parse_doc_args(raw_docs):
    """返回 [(标签, 路径)]。以第一个 = 切分，路径里可以有 =。"""
    docs, seen = [], set()
    for raw in raw_docs:
        label, sep, path = raw.partition("=")
        if not sep or not label or not path:
            raise Failure(EXIT_USAGE, "--doc 要写成 标签=路径：%s" % raw, "按 --help 修正")
        if label in seen:
            raise Failure(EXIT_USAGE, "--doc 的标签重复：%s" % label, "每个源文件用不同的标签")
        seen.add(label)
        docs.append((label, Path(path)))
    return docs


def previous_state(data, log):
    """上次的参数和源文件清单，返回（args, docs）。

    优先取页面里的数据块。整页重写后数据块没了，退回修改日志里留的那份，否则源文件清单会悄悄丢掉。
    """
    if data is not None:
        return data.get("args") or {}, data.get("docs") or []
    if log and log.get("args"):
        last = last_record(log)
        return log["args"], last["docs"] if last else []
    return {}, []


def resolve_docs(raw_docs, remembered, root):
    """本次用的源文件清单 [(标签, 路径)]。给了 --doc 就用它，否则用上次的。"""
    if raw_docs:
        return parse_doc_args(raw_docs)
    docs = []
    for item in remembered:
        path = resolve_portable(item["path"], root)
        if path is None:
            raise Failure(EXIT_FAIL, "源文件路径 %s 是仓库相对路径，但页面不在 git 仓里" % item["path"],
                          "用 --doc 重新给出源文件")
        docs.append((item["label"], path))
    return docs


def describe_docs(docs, root):
    """逐个算 sha256 和修改时间。缺了的收集后一起报。"""
    records, missing = [], []
    for label, path in docs:
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest()
            modified = iso_text(datetime.fromtimestamp(path.stat().st_mtime))
        except OSError:
            missing.append(str(path))
            continue
        records.append({"label": label, "path": portable_path(path, root), "sha256": digest, "mtime": modified})
    if missing:
        raise Failure(EXIT_FAIL, "源文件不存在或读不了：%s" % "、".join(missing),
                      "核对路径；源文件改了位置就用 --doc 重新给出全部源文件")
    return records


def choose_notes_path(notes_arg, remembered, page):
    """返回（意见文件绝对路径, 要记住的文件名或 None）。"""
    if notes_arg is not None:
        notes = real_location(notes_arg)
        if notes.parent != page.parent or not notes.name.endswith(NOTES_SUFFIX) or notes.name == NOTES_SUFFIX:
            raise Failure(EXIT_USAGE, "--notes 必须是页面同目录下以 %s 结尾的文件：%s" % (NOTES_SUFFIX, notes_arg),
                          "改文件名或位置，或去掉 --notes 用缺省的 %s%s" % (page.stem, NOTES_SUFFIX))
        return notes, notes.name
    if remembered:
        return page.parent / remembered, remembered
    # 缺省文件名每次按当前页名算：页面改名或复制后不会还指着旧页的意见文件。
    return page.parent / (page.stem + NOTES_SUFFIX), None


# ── 入口 ────────────────────────────────────────────────────────────────────

def build_parser():
    p = Parser(prog=PROG, allow_abbrev=False, description="登记页面和源文件的版本，把版本信息注入页面；可选加批注")
    p.add_argument("page", help="页面路径（.html）")
    p.add_argument("--doc", action="append", default=[], metavar="标签=路径",
                   help="页面对应的源文件，可重复；给了就替换上次的整份清单")
    p.add_argument("--event", help="这次为什么出页，写进修改日志")
    p.add_argument("--annotate", dest="annotate", action="store_true", default=None, help="加批注（缺省），之后沿用")
    p.add_argument("--no-annotate", dest="annotate", action="store_false", default=None, help="关掉批注，之后沿用")
    p.add_argument("--pdf", dest="pdf", action="store_true", default=None, help="登记完导出 PDF（缺省），之后沿用")
    p.add_argument("--no-pdf", dest="pdf", action="store_false", default=None, help="不导出 PDF，之后沿用")
    p.add_argument("--notes", help="意见文件路径，须在页面同目录、以 .review-notes.md 结尾")
    p.add_argument("--title", help="意见文本里用的标题，缺省取页面的 <title>")
    p.add_argument("--begin", action="store_true", help="只记开始时间，不登记，不改页面")
    p.add_argument("--remove", action="store_true", help="移除注入段")
    return p


def begin(page):
    """把现在记成这一版的开始时间，返回这个时间。还没有修改日志就建一份没有版本的。"""
    log = load_log(page) or {"v": LOG_V, "tool": "figure-page", "page": page.name, "args": None, "revisions": []}
    started_at = now_text()
    write_atomic(revisions_path(page), encode_log(dict(log, started_at=started_at)))
    return started_at


def remove(page, text):
    base, _, had_block = split_block(text)
    if had_block:
        write_atomic(page, encode(base))
        try:
            log = load_log(page)
            if log and log.get("args"):
                # 移除是明确不要了，下次登记不该再带出旧参数。
                write_atomic(revisions_path(page), encode_log(dict(log, args=None)))
        except Failure as failure:
            warn(failure.problem, failure.fix)
    print("页面：%s" % page)
    print("注入段：已移除" if had_block else "注入段：页面里没有，未改动")
    return EXIT_OK


def stamp(page, text, args):
    base, data_text, had_block = split_block(text)
    scanner = scan(base)
    if scanner.has_csp:
        raise Failure(EXIT_USAGE, "页面有 Content-Security-Policy 的 meta，注入的内联脚本会被拦，页面未改动",
                      "去掉这个 meta 后重跑")
    log = load_log(page)
    remembered, remembered_docs = previous_state(parse_page_data(data_text), log)

    root = repo_root(page.parent)
    docs = number_docs(describe_docs(resolve_docs(args.doc, remembered_docs, root), root), log)
    notes_path, notes_name = choose_notes_path(args.notes, remembered.get("notes"), page)
    title_arg = args.title or remembered.get("title")
    # 页面是给作者审的，缺省带批注。显式给过开关就照开关，之后沿用。
    if args.annotate is not None:
        annotate = args.annotate
    elif remembered.get("annotate") is not None:
        annotate = bool(remembered["annotate"])
    else:
        annotate = True
    # 以前登记的页面没记过这一项，按缺省导出。
    pdf = args.pdf if args.pdf is not None else remembered.get("pdf") is not False
    # 只记显式给过的参数；缺省值每次重新算。
    kept_args = {"annotate": annotate, "pdf": pdf, "title": title_arg, "notes": notes_name}

    page_ref, notes_ref = portable_path(page, root), portable_path(notes_path, root)
    if re.search(r"[`\r\n]", page_ref + notes_ref):
        # 复制文本第一行用反引号包路径，处理时按反引号取出来。
        raise Failure(EXIT_USAGE, "页面路径里有反引号或换行，粘回时取不出路径", "给页面或目录改名后重跑")

    # 不管加没加批注都读意见文件：关掉批注不等于意见没了，数目要照实记。
    notes, dispositions = read_saved_blocks(notes_path, page.name)
    page_sha256 = hashlib.sha256(encode(base)).hexdigest()
    last = last_record(log)
    changed = describe_changes(last, page_sha256, docs, len(notes), len(dispositions))
    appended = last is None or bool(changed)
    started_at = log.get("started_at") if log else None
    work = None
    revisions = list(log["revisions"]) if log else []
    if appended:
        now = datetime.now(timezone.utc)
        work = measure_work(started_at, now)
        revisions.append({"n": last["n"] + 1 if last else 1, "at": iso_text(now), "event": one_line(args.event or ""),
                          "page_sha256": page_sha256, "docs": docs,
                          "notes": len(notes), "dispositions": len(dispositions), "changed": changed})
        if work:
            revisions[-1]["work"] = work
    record = revisions[-1]
    texts = version_texts(record, docs)

    data = {
        "v": DATA_V,
        "tool": "figure-page",
        "page": page_ref,
        "notes_path": notes_ref,
        "title": title_arg or one_line(scanner.title or "") or page.stem,
        "stamped_at": now_text(),
        "args": kept_args,
        "revision": {"n": record["n"], "at": record["at"]},
        "docs": docs,
        "version_text": texts,
        "saved_notes": notes if annotate else [],
        "dispositions": dispositions if annotate else {},
    }

    def render(page_data):
        return encode(insert_block(base, scanner, build_block(page_data, footer_html(texts["all"], revisions))))

    output = render(data)
    new_log = {"v": LOG_V, "tool": "figure-page", "page": page.name, "args": kept_args, "revisions": revisions}
    if started_at and not appended:
        # 这一版还没登记成，开始时间留给下一次。
        new_log["started_at"] = started_at
    if log and log.get("pdf_sha256"):
        new_log["pdf_sha256"] = log["pdf_sha256"]
    # 先日志后页面：日志写失败时页面不动；页面写失败时重跑不会多出一条记录。
    if new_log != log:
        write_atomic(revisions_path(page), encode_log(new_log))
    write_atomic(page, output)

    print("页面：%s" % page)
    print("版本：%s" % texts["all"])
    if appended:
        print("修改日志：%s（已追加第 %d 版%s）" % (revisions_path(page), record["n"],
                                            "，变了：" + "、".join(changed) if changed else ""))
    else:
        print("修改日志：%s（内容没变，未追加%s）" % (revisions_path(page), "，--event 没有记入" if args.event else ""))
    if work:
        print("用量：%s" % work_text(work))
    elif started_at and not appended:
        print("用量：这次没追加记录，开始时间 %s 留到下次" % started_at)
    else:
        print("用量：没记开始时间")
    if annotate:
        print("批注：有。意见文件：%s（%d 条意见，%d 条处置）" % (notes_path, len(notes), len(dispositions)))
    else:
        print("批注：没有")
    if not pdf:
        print("PDF：不生成（--no-pdf）")
        return EXIT_OK
    try:
        target = export_pdf(page, base, new_log)
        # 导出成了才写进页面：页面上的按钮打开这个文件，不能指向旧的或不存在的。
        write_atomic(page, render(dict(data, pdf=target.name)))
        print("PDF：%s" % target)
    except Failure as failure:
        # 页面和版本已经登记好，只是缺 PDF，不算失败。
        print("PDF：没生成")
        warn(failure.problem, failure.fix)
    return EXIT_OK


def run(argv):
    args = build_parser().parse_args(argv)
    page = real_location(args.page)
    if page.suffix.lower() not in PAGE_SUFFIXES:
        raise Failure(EXIT_USAGE, "页面要是 .html 文件：%s" % args.page, "核对路径")
    others = [args.event, args.annotate, args.pdf, args.notes, args.title]
    for name, given, other in (("--remove", args.remove, args.begin), ("--begin", args.begin, args.remove)):
        if given and (other or args.doc or any(value is not None for value in others)):
            raise Failure(EXIT_USAGE, "%s 不能和其他参数一起用" % name, "去掉其他参数")
    for name in ("annotate", "pdf"):
        if "--" + name in argv and "--no-" + name in argv:
            raise Failure(EXIT_USAGE, "--%s 和 --no-%s 只能给一个" % (name, name), "去掉其中一个")
    if args.begin:
        # 不读页面：动手前就该记开始时间，那时页面可能还没写。
        started_at = begin(page)
        print("页面：%s" % page)
        print("开始时间：%s（记在 %s）" % (started_at, revisions_path(page)))
        return EXIT_OK
    text = read_page(page)
    return remove(page, text) if args.remove else stamp(page, text, args)


def main(argv=None):
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except Failure as failure:
        emit(failure.problem, failure.fix)
        return failure.code


if __name__ == "__main__":
    sys.exit(main())
