"""Count firsthand reports in reviewed samples. No network or file writes."""

import argparse
import html
import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path
from urllib.parse import urlsplit


# One URL per discussion. A specific reply or comment goes in locator.
SITES = {
    "B站": ("bilibili.com", r"/video/(BV[A-Za-z0-9]+)"),
    "V2EX": ("v2ex.com", r"/t/([0-9]+)"),
    "抖音": ("douyin.com", r"/(?:video|note)/([0-9]+)"),
    "小红书": ("xiaohongshu.com", r"/(?:explore|search_result)/([A-Za-z0-9]+)"),
    "知乎": ("zhihu.com", r"/question/([0-9]+)(?:/answer/[0-9]+)?"),
    "掘金": ("juejin.cn", r"/post/([0-9]+)"),
}
KINDS = {
    "experience": "亲历", "work": "同行作品", "lead": "线索待核",
    "advice": "建议", "echo": "附和", "repost": "转载",
}


def string(value, field):
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} 应为非空字符串")
    return value.strip()


def day(value, field):
    try:
        parsed = date.fromisoformat(string(value, field))
        if parsed.isoformat() == value:
            return parsed
    except ValueError:
        pass
    raise ValueError(f"{field} 需要有效日期 YYYY-MM-DD")


def discussion(site, url):
    host, pattern = SITES[site]
    parsed = urlsplit(url)
    match = re.fullmatch(pattern + "/?", parsed.path)
    if (not match or parsed.netloc not in (host, "www." + host)
            or url != "https://" + parsed.netloc + parsed.path):
        raise ValueError("url 需要对应平台的原文 HTTPS 地址，移除参数、锚点和凭据")
    return site, match.group(1)


def cell(value):
    value = html.escape(" ".join(value.split()), quote=False)
    return re.sub(r"([\\|\[\]*_~\x60])", r"\\\1", value)


def review(row, coverage, start, end, index):
    if not isinstance(row, dict):
        raise ValueError("应为对象")
    site = string(row.get("site"), "site")
    if site not in coverage:
        raise ValueError("site 未在 coverage 中声明")
    kind = string(row.get("kind"), "kind")
    if kind not in KINDS:
        raise ValueError("未知 kind")
    problem = string(row.get("problem"), "problem")
    url = string(row.get("url"), "url")
    thread = discussion(site, url)
    where = string(row.get("locator"), "locator")
    summary = string(row.get("summary"), "summary")
    published = day(row.get("date"), "date") if "date" in row or kind == "experience" else None
    author = string(row.get("author"), "author")
    identity = string(row.get("person"), "person") if "person" in row else None
    included = kind == "experience" and start <= published <= end
    reason = KINDS[kind]
    if published and not start <= published <= end:
        reason += "（窗口外）"
    label = f"R{index:02d}"
    source = f"[{site} · {cell(where)}]({url})"
    detail = (f"| {label} | {published or '待核'} | {source} | {cell(author)} | "
              f"{cell(problem)} | {cell(summary)} | {reason} |")
    return problem, thread, (site, author), identity, included, label, detail


def render(data):
    if not isinstance(data, dict):
        raise ValueError("输入应为 JSON 对象")
    start, end = (day(data.get(key), key) for key in ("start", "end"))
    if start > end:
        raise ValueError("start 晚于 end")
    coverage, records = data.get("coverage"), data.get("records")
    if not isinstance(coverage, dict) or not coverage:
        raise ValueError("coverage 需要逐站记录读取范围")
    for site, note in coverage.items():
        if site not in SITES:
            raise ValueError(f"coverage 未知平台 {site}")
        string(note, f"coverage.{site}")
    if not isinstance(records, list):
        raise ValueError("records 应为数组")

    groups = defaultdict(list)
    people = {}
    details = []
    for index, row in enumerate(records, 1):
        try:
            problem, thread, account, identity, included, label, detail = review(
                row, coverage, start, end, index)
            if identity and people.setdefault(account, identity) != identity:
                raise ValueError("同一账号对应多个 person")
        except ValueError as exc:
            raise ValueError(f"第 {index} 条记录 {exc}") from exc
        details.append(detail)
        if included:
            groups[problem].append((account, thread, label))

    ranking = []
    for problem, rows in groups.items():
        authors = {people.get(account, account) for account, _, _ in rows}
        sites = {thread[0] for _, thread, _ in rows}
        threads = {thread for _, thread, _ in rows}
        labels = "、".join(label for _, _, label in rows)
        ranking.append((len(authors), len(sites), len(threads), problem, labels))
    ranking.sort(key=lambda item: (-item[0], -item[1], -item[2], item[3]))

    lines = [
        "# 样本统计", "", f"统计日期从 {start} 到 {end}，含首尾两天。",
        "", "## 各站读取范围", "", "| 平台 | 入口、检索词与限制 |", "|---|---|",
    ]
    lines.extend(f"| {site} | {cell(note)} |" for site, note in coverage.items())
    lines.extend([
        "", "## 问题排序", "",
        "只计算窗口内的亲历。同一问题按作者去重，未确认跨站身份时各站分计。"
        "人数相同再看平台数和讨论数，三项相同按问题名排列。编号保留同一作者的补充。", "",
    ])
    if ranking:
        lines.extend(["| 问题 | 作者 | 平台 | 讨论 | 亲历记录 |", "|---|---:|---:|---:|---|"])
        for authors, sites, threads, problem, labels in ranking:
            lines.append(f"| {cell(problem)} | {authors} | {sites} | {threads} | {labels} |")
    else:
        lines.append("没有可计数的亲历记录，无法排序。")
    lines.extend([
        "", "## 原文与判断", "",
        "| 编号 | 发布日 | 原文与位置 | 作者代号 | 问题 | 摘要 | 分类 |",
        "|---|---|---|---|---|---|---|",
        *details,
    ])
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("sample", type=Path)
    args = parser.parse_args()
    try:
        report = render(json.loads(args.sample.read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    print(report)


if __name__ == "__main__":
    main()
