"""小红书图文笔记下载器：手机 UA 请求笔记页，读 __INITIAL_STATE__，再下载原图。

细节见 references/xiaohongshu.md。只用标准库。
"""
import json
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import FetchError, date_from_ms, iso_from_ms, make_stats

NAME = "xiaohongshu"

MOBILE_UA = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1"
REFERER = "https://www.xiaohongshu.com/"
ORIGINAL_URL = "https://ci.xiaohongshu.com/{file_id}"
STATE_MARKER = "window.__INITIAL_STATE__"

# 数字 + 可选单位 + 可选 +；逗号已先去掉
COUNT_RE = re.compile(r"^(\d+(?:\.\d+)?)\s*([KkMmWw万亿]?)(\+?)$")
UNIT_FACTORS = {"": 1, "k": 1_000, "m": 1_000_000, "w": 10_000, "万": 10_000, "亿": 100_000_000}
# 笔记 ID 是 24 位十六进制；/explore/ 与 /discovery/item/ 是同一篇笔记的两种地址
NOTE_RE = re.compile(r"/(?:explore|discovery/item)/([0-9a-f]{24})")
TOPIC_RE = re.compile(r"#([^#\[\]\s]+)\[话题\]#")

CONTENT_TYPE_EXT = {
    "image/png": "png", "image/jpeg": "jpg", "image/webp": "webp",
    "image/avif": "avif", "image/heic": "heic", "image/gif": "gif",
}
STREAM_CODECS = ("h264", "h265", "av1", "h266")  # 实况图视频流的取用顺序，h264 兼容性最好
DOWNLOAD_ATTEMPTS = 2
IMAGE_INTERVAL = 0.3  # 秒；串行下载，图之间留一点间隔


def match(url):
    host = urllib.parse.urlparse(url).hostname or ""
    return host == "xiaohongshu.com" or host.endswith(".xiaohongshu.com")


def resolve(url):
    parsed = urllib.parse.urlparse(url)
    found = NOTE_RE.search(parsed.path)
    if found is None:
        raise FetchError(f"没有从链接里找到笔记 ID：{url}。目前只支持 xiaohongshu.com/explore/<ID> 与 /discovery/item/<ID>。")
    note_id = found.group(1)
    query = urllib.parse.parse_qs(parsed.query)
    # 不带 xsec_token 时页面不给笔记数据
    token = query.get("xsec_token", [None])[0]
    if not token:
        raise FetchError("链接里没有 xsec_token，拿不到笔记。请用小红书 App 或网页「分享 → 复制链接」得到的完整链接。")
    keep = {"xsec_token": token, "xsec_source": query.get("xsec_source", ["app_share"])[0]}
    return note_id, f"https://www.xiaohongshu.com/explore/{note_id}?{urllib.parse.urlencode(keep)}"


# ---------- 纯函数：解析 ----------

def replace_undefined(text):
    """把 JSON 字符串外面的 JS 值 undefined 换成 null；字符串内容里的同名单词不动。纯函数。"""
    out = []
    in_string = False
    i = 0
    while i < len(text):
        ch = text[i]
        if in_string:
            out.append(ch)
            if ch == "\\" and i + 1 < len(text):
                out.append(text[i + 1])
                i += 1
            elif ch == '"':
                in_string = False
        elif ch == '"':
            in_string = True
            out.append(ch)
        elif text.startswith("undefined", i):
            out.append("null")
            i += len("undefined") - 1
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def state_from_html(html):
    """从笔记页 HTML 取 window.__INITIAL_STATE__ 并解析成 dict。找不到或解析失败抛 FetchError。纯函数。"""
    start = html.find(STATE_MARKER)
    if start < 0:
        raise FetchError("页面里没有 __INITIAL_STATE__。可能被跳到登录页或风控页，稍后重试，或重新复制分享链接。")
    start = html.find("=", start) + 1
    end = html.find("</script>", start)
    if end < 0:
        end = len(html)
    text = replace_undefined(html[start:end]).strip().rstrip(";")
    try:
        return json.loads(text)
    except ValueError as e:
        raise FetchError(f"__INITIAL_STATE__ 不是合法 JSON：{e}。页面结构可能变了，读 references/xiaohongshu.md。")


def note_from_state(state):
    """取 noteData.data.noteData。取不到抛 FetchError。视频笔记抛 FetchError 提示改用 video-fetch。"""
    try:
        note = state["noteData"]["data"]["noteData"]
    except (KeyError, TypeError):
        note = None
    if not isinstance(note, dict) or not note.get("noteId"):
        raise FetchError("页面数据里没有笔记内容。多半是 xsec_token 已失效或笔记已删除，请重新「分享 → 复制链接」。")
    if note.get("type") == "video":
        raise FetchError("这是视频笔记，post-fetch 只下载图文。请改用 video-fetch。")
    if note.get("type") != "normal":
        raise FetchError(f"未知的笔记类型 {note.get('type')!r}，只支持图文（normal）。")
    return note


def comments_from_state(state):
    try:
        data = state["noteData"]["data"]["commentData"]
    except (KeyError, TypeError):
        return []
    return [comment_info(c, with_replies=True) for c in (data or {}).get("comments") or []]


def parse_count(text):
    """把页面上的计数字符串转成 (整数, 是否约数)。

    "262"->(262, False)；"4,404"->(4404, False)；"20.2K"->(20200, True)；
    "1.2万"->(12000, True)；"10万+"->(100000, True)；空或无法解析->(None, False)。
    """
    if isinstance(text, bool):
        return None, False
    if isinstance(text, int):
        return text, False
    if not isinstance(text, str):
        return None, False
    found = COUNT_RE.match(text.strip().replace(",", ""))
    if found is None:
        return None, False
    number, unit, plus = found.groups()
    value = int(round(float(number) * UNIT_FACTORS[unit.lower()]))
    return value, bool(unit or plus)


def stats_from_note(note):
    """从笔记的 interactInfo 取互动数据。没有 interactInfo 返回 None。纯函数。"""
    info = note.get("interactInfo")
    if not isinstance(info, dict):
        return None
    raw = {key: info.get(key) for key in ("likedCount", "collectedCount", "commentCount", "shareCount")}
    likes, likes_approx = parse_count(raw["likedCount"])
    favorites, favorites_approx = parse_count(raw["collectedCount"])
    comments, comments_approx = parse_count(raw["commentCount"])
    shares, shares_approx = parse_count(raw["shareCount"])
    approximate = [
        name for name, flag in (
            ("likes", likes_approx), ("favorites", favorites_approx),
            ("comments", comments_approx), ("shares", shares_approx),
        ) if flag
    ]
    # 小红书不公开浏览量，views 写 None
    return make_stats(
        views=None, likes=likes, comments=comments, favorites=favorites, shares=shares,
        approximate=approximate, extra={"raw": raw},
    )


def restore_topics(desc):
    """正文里的话题写成 `#SQL[话题]#`，还原成 `#SQL`。纯函数。"""
    return TOPIC_RE.sub(r"#\1", desc or "").strip()


def tag_names(note):
    return [t["name"] for t in note.get("tagList") or [] if isinstance(t, dict) and t.get("name")]


def comment_info(raw, with_replies):
    likes, _ = parse_count(raw.get("likeCount"))
    info = {
        "author": (raw.get("userInfo") or raw.get("user") or {}).get("nickname"),
        "content": raw.get("content") or "",
        "likes": likes,
        "time": iso_from_ms(raw.get("time")),
        "ip_location": raw.get("ipLocation"),
    }
    if with_replies:
        info["replies"] = [comment_info(r, with_replies=False) for r in raw.get("subComments") or []]
    return info


def live_video_url(image):
    """实况图的视频流地址：按编码顺序取第一个 masterUrl。不是实况图或拿不到返回 None。纯函数。"""
    if not image.get("livePhoto"):
        return None
    stream = image.get("stream")
    if not isinstance(stream, dict):
        return None
    for codec in [*STREAM_CODECS, *[k for k in stream if k not in STREAM_CODECS]]:
        for item in stream.get(codec) or []:
            if isinstance(item, dict) and item.get("masterUrl"):
                return item["masterUrl"]
    return None


def fallback_url(image):
    """H5_DTL（1080 宽 jpg）地址；没有时取 image.url。"""
    for item in image.get("infoList") or []:
        if item.get("imageScene") == "H5_DTL" and item.get("url"):
            return item["url"]
    return image.get("url")


# ---------- 联网 ----------

def http_get(url, timeout=30):
    """返回 (bytes, content_type)。失败抛 OSError（含 HTTPError）。"""
    req = urllib.request.Request(url, headers={"User-Agent": MOBILE_UA, "Referer": REFERER})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read(), (resp.headers.get_content_type() or "").lower()


def http_get_retry(url):
    last = None
    for attempt in range(DOWNLOAD_ATTEMPTS):
        try:
            return http_get(url)
        except OSError as e:
            last = e
            time.sleep(1)
    raise last


def fetch_page(url):
    req = urllib.request.Request(url, headers={"User-Agent": MOBILE_UA})
    try:
        with urllib.request.urlopen(req, timeout=20) as resp:
            return resp.read().decode("utf-8", errors="replace")
    except OSError as e:
        raise FetchError(f"请求笔记页失败：{e}。检查网络，稍后重试。")


def download_image(image, index, images_dir):
    """下载第 index 张（从 1 起）。先原图，失败退回 H5_DTL。返回 meta.json 里的图片记录。"""
    file_id = image.get("fileId")
    result = None
    if file_id:
        try:
            data, ctype = http_get_retry(ORIGINAL_URL.format(file_id=file_id))
            if ctype in CONTENT_TYPE_EXT:
                result = (data, ctype, "original")
        except OSError:
            pass
    if result is None:
        url = fallback_url(image)
        if not url:
            raise FetchError(f"第 {index} 张图原图失败，且没有备用地址。")
        print(f"警告：第 {index} 张原图失败，退回 H5_DTL 预览图（宽 1080）。", file=sys.stderr)
        try:
            data, ctype = http_get_retry(url)
        except OSError as e:
            raise FetchError(f"第 {index} 张图下载失败（原图和备用地址都不通）：{e}。")
        if ctype not in CONTENT_TYPE_EXT:
            raise FetchError(f"第 {index} 张图返回了非图片内容（{ctype}）。")
        result = (data, ctype, "fallback")
    data, ctype, source = result
    name = f"{index:02d}.{CONTENT_TYPE_EXT[ctype]}"
    (images_dir / name).write_bytes(data)

    live_name = None
    video_url = live_video_url(image)
    if image.get("livePhoto") and video_url is None:
        print(f"警告：第 {index} 张是实况图，但没找到视频流，live_video 记 null。", file=sys.stderr)
    elif video_url:
        try:
            video, _ = http_get_retry(video_url)
            live_name = f"{index:02d}.mp4"
            (images_dir / live_name).write_bytes(video)
        except OSError as e:
            print(f"警告：第 {index} 张实况视频下载失败（{e}），live_video 记 null。", file=sys.stderr)
    return {
        "file": name, "width": image.get("width"), "height": image.get("height"),
        "source": source, "live_video": live_name,
    }


def fetch(url, note_id, outdir, opts):
    html = fetch_page(url)
    state = state_from_html(html)
    note = note_from_state(state)
    if note.get("noteId") != note_id:
        raise FetchError(f"页面返回的笔记 ID（{note.get('noteId')}）与链接里的（{note_id}）不一致。重新复制分享链接。")

    (outdir / "raw").mkdir(parents=True, exist_ok=True)
    (outdir / "raw" / "note_state.json").write_text(
        json.dumps(state.get("noteData"), ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    images_dir = outdir / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    images = []
    for i, image in enumerate(note.get("imageList") or [], start=1):
        if i > 1:
            time.sleep(IMAGE_INTERVAL)
        print(f"图片 {i}/{len(note['imageList'])}", file=sys.stderr)
        images.append(download_image(image, i, images_dir))
    if not images:
        raise FetchError("笔记里没有图片。")

    user = note.get("user") or {}
    return {
        "title": note.get("title") or "",
        "author": user.get("nickName") or user.get("userId") or "",
        "author_id": user.get("userId"),
        "published": date_from_ms(note.get("time")),
        "published_at": iso_from_ms(note.get("time")),
        "updated_at": iso_from_ms(note.get("lastUpdateTime")),
        "ip_location": note.get("ipLocation"),
        "description": restore_topics(note.get("desc")),
        "tags": tag_names(note),
        "images": images,
        "stats": stats_from_note(note),
        "comments": comments_from_state(state),
    }
