#!/usr/bin/env python3
# figure-page 新写的检查脚本。版本和数据块的读法复用 stamp-page.py，
# 后者改自 sdflow 评审页的批注实现。
"""check-page.py — 单文件 HTML 页面的静态检查，只读，不起浏览器。

用法：
  python3 scripts/check-page.py <page.html> [--json]

算问题：缺 DOCTYPE / charset / viewport；加载外部资源；id 重复；页内链接找不到目标；
        源文件在登记版本后改过；页面改过但没重新登记版本；修改日志读不了。
算提示：引用了本地文件；没登记版本；登记的源文件找不到。
输出：默认是中文清单，每条带行号；--json 输出 {page, problems, hints, scope}。

退出码：0 查完没有问题 | 1 查完有问题 | 2 页面读不了 | 64 用法错误
"""
import argparse
import hashlib
import importlib.util
import json
import re
import sys
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

# 不在 Skill 目录里留 __pycache__。
sys.dont_write_bytecode = True

for _stream in (sys.stdout, sys.stderr):
    try:
        _stream.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

PROG = "check-page.py"
EXIT_OK, EXIT_PROBLEMS, EXIT_FAIL, EXIT_USAGE = 0, 1, 2, 64

CHECKED = ["DOCTYPE、charset、viewport", "外部资源", "本地文件引用", "id 重复", "页内链接",
           "页面和源文件的登记版本"]
NOT_CHECKED = ["没有渲染页面，不知道有没有横向溢出、图看不看得清", "没有运行脚本，不知道脚本会不会再去加载资源"]

# 会让浏览器去取东西的 link。canonical、alternate 之类只是声明，不算。
LOADING_RELS = {"stylesheet", "preload", "modulepreload", "prefetch", "preconnect", "dns-prefetch", "manifest",
                "icon", "apple-touch-icon", "apple-touch-icon-precomposed", "mask-icon"}
# 标签 → 会加载资源的属性。
LOADING_ATTRS = {
    "script": ("src",), "img": ("src", "srcset"), "source": ("src", "srcset"), "video": ("src", "poster"),
    "audio": ("src",), "iframe": ("src",), "embed": ("src",), "track": ("src",), "input": ("src",),
    "object": ("data",), "image": ("href", "xlink:href"), "use": ("href", "xlink:href"), "base": ("href",),
}
CSS_COMMENT_RE = re.compile(r"/\*.*?\*/", re.S)
CSS_REF_RE = re.compile(r"""@import\s+(?:url\(\s*)?["']?([^"')\s;]+)|url\(\s*(?:"([^"]*)"|'([^']*)'|([^"')\s]*))\s*\)""", re.I)
SCHEME_RE = re.compile(r"[a-zA-Z][a-zA-Z0-9+.\-]*:")


def load_stamp():
    path = Path(__file__).resolve().parent / "stamp-page.py"
    spec = importlib.util.spec_from_file_location("figure_page_stamp", str(path))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


stamp = load_stamp()


def css_references(css):
    """返回 [(在 css 里的偏移, 地址)]。注释换成等长空白，偏移才对得上行号。"""
    blanked = CSS_COMMENT_RE.sub(lambda m: re.sub(r"[^\n]", " ", m.group(0)), css)
    return [(m.start(), next(g for g in m.groups() if g is not None)) for m in CSS_REF_RE.finditer(blanked)
            if any(g is not None for g in m.groups())]


def srcset_urls(value):
    """srcset 是逗号分隔的「地址 描述」。data: 地址自己带逗号，按「逗号加空白」切。"""
    return [part.split()[0] for part in re.split(r",\s+", value) if part.split()]


class Collector(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.doctype = False
        self.charset = None      # (行号, 编码名)
        self.viewport = False
        self.references = []     # (行号, 写法, 地址)
        self.ids = {}            # id → [行号]
        self.names = set()       # <a name>，也是页内链接的合法目标
        self.fragments = []      # (行号, 片段)
        self._style = None       # 正在读的 <style>：(起始行, [文字])

    def handle_decl(self, decl):
        if re.match(r"doctype\s+html\b", decl, re.I):
            self.doctype = True

    def handle_starttag(self, tag, attrs):
        line = self.getpos()[0]
        # 同名属性浏览器只认第一个，倒着建字典。
        attrs = {key: value or "" for key, value in reversed(attrs)}
        if attrs.get("id"):
            self.ids.setdefault(attrs["id"], []).append(line)
        if tag == "a" and attrs.get("name"):
            self.names.add(attrs["name"])
        if tag == "meta":
            self.read_meta(attrs, line)
        if tag == "style":
            self._style = (line, [])

        if tag == "link" and set(attrs.get("rel", "").lower().split()) & LOADING_RELS:
            self.references.append((line, "<link rel=%s>" % attrs["rel"], attrs.get("href", "")))
        for name in LOADING_ATTRS.get(tag, ()):
            if name in attrs:
                urls = srcset_urls(attrs[name]) if name == "srcset" else [attrs[name]]
                self.references += [(line, "<%s %s>" % (tag, name), url) for url in urls]
        for _, url in css_references(attrs.get("style", "")):
            self.references.append((line, "style 属性", url))
        for name in ("href", "xlink:href"):
            value = attrs.get(name, "").strip()
            if value.startswith("#") and len(value) > 1:
                self.fragments.append((line, value[1:]))

    def read_meta(self, attrs, line):
        if "charset" in attrs:
            self.charset = self.charset or (line, attrs["charset"].strip())
        elif attrs.get("http-equiv", "").strip().lower() == "content-type":
            m = re.search(r"charset\s*=\s*([\w\-]+)", attrs.get("content", ""), re.I)
            if m:
                self.charset = self.charset or (line, m.group(1))
        if attrs.get("name", "").strip().lower() == "viewport":
            self.viewport = True

    def handle_data(self, data):
        if self._style is not None:
            self._style[1].append(data)

    def handle_endtag(self, tag):
        if tag == "style" and self._style is not None:
            line, parts = self._style
            css = "".join(parts)
            for offset, url in css_references(css):
                # <style> 标签自己跨行的情况很少见，按标签所在行起算。
                self.references.append((line + css.count("\n", 0, offset), "CSS", url))
            self._style = None


class Report:
    def __init__(self, page):
        self.page, self.problems, self.hints = page, [], []

    def problem(self, check, line, message):
        self.problems.append({"check": check, "line": line, "message": message})

    def hint(self, check, line, message):
        self.hints.append({"check": check, "line": line, "message": message})


def check_head(found, report):
    if not found.doctype:
        report.problem("doctype", 1, "缺少 <!DOCTYPE html>")
    if found.charset is None:
        report.problem("charset", None, "缺少 <meta charset=\"utf-8\">，中文可能乱码")
    elif found.charset[1].lower().replace("-", "") != "utf8":
        report.problem("charset", found.charset[0], "声明的编码是 %s，文件实际是 UTF-8，中文会乱码" % found.charset[1])
    if not found.viewport:
        report.problem("viewport", None, "缺少 viewport meta，手机上会缩成一小片")


def check_references(found, report):
    for line, where, raw in found.references:
        url = raw.strip()
        lowered = url.lower()
        if not url or url.startswith("#"):
            continue
        if lowered.startswith(("http://", "https://", "//")):
            report.problem("external", line, "外部资源：%s 指向 %s" % (where, url))
        elif not SCHEME_RE.match(url) or lowered.startswith("file:"):
            # data:、blob:、about: 不会另取文件，不列。
            report.hint("local-file", line, "本地文件：%s 引用 %s，单独发送页面时会缺" % (where, url))


def check_ids(found, report):
    for ident, lines in found.ids.items():
        if len(lines) > 1:
            report.problem("duplicate-id", lines[1], "id 重复：%s，出现在第 %s 行" % (ident, "、".join(map(str, lines))))
    targets = set(found.ids) | found.names
    for line, fragment in found.fragments:
        if fragment not in targets and unquote(fragment) not in targets:
            report.problem("broken-anchor", line, "页内链接 #%s 找不到对应的 id" % fragment)


def check_version(page, base, data, report):
    """源文件清单先看页面数据块，页面整个重写过就看修改日志的最后一条。"""
    try:
        log = stamp.load_log(page)
    except stamp.Failure as failure:
        report.problem("revisions", None, failure.problem)
        log = None
    else:
        if stamp.last_record(log) is None:
            report.hint("revisions", None, "没登记版本：没有 %s" % stamp.revisions_path(page).name)
    last = stamp.last_record(log)
    if last is not None and hashlib.sha256(base.encode("utf-8")).hexdigest() != last["page_sha256"]:
        report.problem("page-changed", None, "页面改过但没重新登记版本：最后登记的是第 %d 版（%s）"
                       % (last["n"], stamp.minute(last["at"])))

    docs = data["docs"] if data is not None else (last["docs"] if last else [])
    number = last["n"] if last else ((data or {}).get("revision") or {}).get("n")
    page_text = "第 %s 版" % number if number else "版本不明"
    root = stamp.repo_root(page.parent)
    for doc in docs:
        path = stamp.resolve_portable(doc["path"], root)
        try:
            digest = hashlib.sha256(path.read_bytes()).hexdigest() if path is not None else None
        except OSError:
            digest = None
        rev = "第 %s 版" % doc["rev"] if doc.get("rev") else "版本不明"
        if digest is None:
            report.hint("source-missing", None, "源文件找不到：%s（%s），没法核对" % (doc["label"], doc["path"]))
        elif digest != doc["sha256"]:
            report.problem("source-changed", None, "源文件已改，页面可能过期：%s（%s）登记的是%s，页面是%s"
                           % (doc["label"], doc["path"], rev, page_text))


def print_text(report):
    def show(title, items):
        print("%s %d 条%s" % (title, len(items), "：" if items else "。"))
        for item in items:
            print("  %s  %s" % ("第 %d 行" % item["line"] if item["line"] else "整页", item["message"]))

    print("页面：%s" % report.page)
    show("问题", report.problems)
    show("提示", report.hints)
    print("查了：%s。" % "；".join(CHECKED))
    print("没查：%s。" % "；".join(NOT_CHECKED))


class Parser(argparse.ArgumentParser):
    """argparse 默认的用法错误退出码是 2，和「页面读不了」冲突，改为 64。"""

    def error(self, message):
        raise stamp.Failure(EXIT_USAGE, "参数不对：%s" % message, "按 --help 修正")


def run(argv):
    parser = Parser(prog=PROG, allow_abbrev=False, description="单文件 HTML 页面的静态检查")
    parser.add_argument("page", help="页面路径")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)
    page = stamp.real_location(args.page)
    text = stamp.read_page(page)
    base, data_text, _ = stamp.split_block(text)

    found = Collector()
    found.feed(text)
    found.close()
    report = Report(page)
    check_head(found, report)
    check_references(found, report)
    check_ids(found, report)
    data = stamp.parse_page_data(data_text)
    if data_text is not None and data is None:
        report.problem("data-block", None, "页面里的数据块读不出来，重跑 stamp-page.py")
    check_version(page, base, data, report)
    for items in (report.problems, report.hints):
        items.sort(key=lambda item: item["line"] or 0)

    if args.json:
        print(json.dumps({"page": str(page), "problems": report.problems, "hints": report.hints,
                          "scope": {"checked": CHECKED, "not_checked": NOT_CHECKED}}, ensure_ascii=False, indent=2))
    else:
        print_text(report)
    return EXIT_PROBLEMS if report.problems else EXIT_OK


def main(argv=None):
    try:
        return run(sys.argv[1:] if argv is None else argv)
    except stamp.Failure as failure:
        stamp.emit(failure.problem, failure.fix, prog=PROG)
        return failure.code


if __name__ == "__main__":
    sys.exit(main())
