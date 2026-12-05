# /// script
# requires-python = ">=3.10"
# dependencies = []
# ///
"""下载图文笔记：原图、正文、标签、互动数据、首屏评论。用法见 SKILL.md。

退出码：0 成功；1 失败（链接不支持、输出目录已存在、下载出错、笔记是视频）。
"""
import argparse
import json
import re
import sys
from datetime import datetime
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS_DIR))

from platforms import FetchError, xiaohongshu  # noqa: E402

PLATFORMS = [xiaohongshu]

# App 分享文本是「文字 + 链接 + 提示语」，只取第一个链接
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")

STAT_FIELDS = [("views", "浏览"), ("likes", "点赞"), ("favorites", "收藏"), ("comments", "评论"), ("shares", "分享")]


def extract_url(text):
    found = URL_RE.search(text)
    return found.group(0) if found else None


def find_platform(url):
    for p in PLATFORMS:
        if p.match(url):
            return p
    return None


def stats_table(stats):
    if not stats:
        return "没有取到互动数据。"
    approx = set(stats.get("approximate") or [])
    rows = ["| 指标 | 数值 |", "|---|---|"]
    for key, label in STAT_FIELDS:
        value = stats.get(key)
        if value is None:
            shown = "不公开或未取到"
        else:
            shown = f"{value:,}" + ("（约数）" if key in approx else "")
        rows.append(f"| {label} | {shown} |")
    return "\n".join(rows)


def render_comment(c, indent=""):
    where = f"，{c['ip_location']}" if c.get("ip_location") else ""
    likes = f"，{c['likes']} 赞" if c.get("likes") else ""
    text = (c.get("content") or "").replace("\n", " ")
    lines = [f"{indent}- **{c.get('author') or '匿名'}**{where}{likes}：{text}"]
    for r in c.get("replies") or []:
        lines.append(render_comment(r, indent + "  "))
    return "\n".join(lines)


def render_post_md(meta):
    """生成人读的 post.md。纯函数，便于测试。"""
    head = [f"作者：{meta['author']}", f"发布：{meta.get('published') or '未知'}"]
    if meta.get("ip_location"):
        head.append(f"属地：{meta['ip_location']}")
    out = [f"# {meta['title']}", "", " ｜ ".join(head), "", f"原始链接：<{meta['url']}>", ""]
    out += ["## 正文", "", meta.get("description") or "（无）", ""]
    if meta.get("tags"):
        out += ["## 标签", "", " ".join(f"#{t}" for t in meta["tags"]), ""]
    out += ["## 数据", "", stats_table(meta.get("stats")), ""]
    fetched = (meta.get("fetched_at") or "")[:16].replace("T", " ")
    out += [f"抓取时间：{fetched}。互动数据会变，这是当时的快照。", ""]
    out += ["## 图片", ""]
    for i, img in enumerate(meta["images"], start=1):
        out.append(f"![第 {i} 张](images/{img['file']})")
        if img.get("live_video"):
            out.append(f"[实况视频](images/{img['live_video']})")
        out.append("")
    comments = meta.get("comments") or []
    total = ((meta.get("stats") or {}).get("comments"))
    out += [f"## 首屏评论（{len(comments)} 条" + (f"，笔记共 {total} 条" if total is not None else "") + "）", ""]
    out += [render_comment(c) for c in comments] if comments else ["没有取到评论。"]
    return "\n".join(out).rstrip() + "\n"


def main():
    ap = argparse.ArgumentParser(description="下载小红书图文笔记：原图、正文、标签、互动数据、首屏评论")
    ap.add_argument("input", help="笔记链接，或 App 复制的整段分享文本")
    ap.add_argument("--output", help="输出目录；默认在当前目录建 <平台>-<笔记ID>/")
    opts = ap.parse_args()

    url = extract_url(opts.input)
    if url is None:
        sys.exit("错误：输入里没有找到 http(s) 链接。请给出笔记链接或分享文本。")
    platform = find_platform(url)
    if platform is None:
        sys.exit(f"错误：不支持这个链接：{url}\n目前支持：{', '.join(p.NAME for p in PLATFORMS)}。视频请用 video-fetch。")

    outdir = None  # resolve 失败时还没有输出目录
    try:
        note_id, canonical = platform.resolve(url)
        outdir = Path(opts.output) if opts.output else Path.cwd() / f"{platform.NAME}-{note_id}"
        if outdir.exists() and any(outdir.iterdir()):
            # 没有 meta.json 说明是上次失败留下的半成品
            leftover = "" if (outdir / "meta.json").exists() else "（没有 meta.json，是上次失败留下的部分文件）"
            sys.exit(f"错误：输出目录 {outdir} 已存在且不为空{leftover}，不会覆盖。换一个 --output，或先清理该目录。")
        outdir.mkdir(parents=True, exist_ok=True)
        print(f"{platform.NAME} {note_id} -> {outdir}", file=sys.stderr)
        info = platform.fetch(canonical, note_id, outdir, opts)
    except FetchError as e:
        hint = ""
        if outdir is not None and outdir.exists() and any(outdir.iterdir()):
            have = sorted(p.name for p in outdir.iterdir())
            hint = f"\n输出目录 {outdir} 里留有部分文件（{', '.join(have)}），重跑前清理它或换 --output。"
        sys.exit(f"错误：{e}{hint}")

    fetched_at = datetime.now().astimezone().isoformat(timespec="seconds")
    stats = info.get("stats")
    if stats is not None:
        stats = {**stats, "fetched_at": fetched_at}

    meta = {
        "platform": platform.NAME,
        "id": note_id,
        "url": canonical,
        "type": "image",
        "title": info["title"],
        "author": info["author"],
        "author_id": info["author_id"],
        "published": info["published"],
        "published_at": info["published_at"],
        "updated_at": info["updated_at"],
        "ip_location": info["ip_location"],
        "description": info["description"],
        "tags": info["tags"],
        "images": info["images"],
        "stats": stats,
        "comments": info["comments"],
        "fetched_at": fetched_at,
    }
    (outdir / "meta.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    (outdir / "post.md").write_text(render_post_md(meta), encoding="utf-8")
    fallback = sum(1 for i in meta["images"] if i["source"] == "fallback")
    print(f"完成：{outdir}（{len(meta['images'])} 张图，其中退回预览图 {fallback} 张）")


if __name__ == "__main__":
    main()
