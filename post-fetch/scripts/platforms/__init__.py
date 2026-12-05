"""平台图文笔记下载器接口。每个平台一个模块，由 fetch.py 的 PLATFORMS 列表登记。

模块必须提供：

    NAME: str
        平台名，用于默认输出目录 `<NAME>-<笔记ID>/` 和 meta.json 的 platform 字段。

    match(url: str) -> bool
        只看链接本身（域名、路径），不联网。

    resolve(url: str) -> tuple[str, str]
        返回 (笔记ID, 规范链接)。不支持的链接形态抛 FetchError。

    fetch(url: str, note_id: str, outdir: Path, opts) -> dict
        下载到 outdir。必须写出：
          outdir/images/NN.<ext>   原图，按顺序两位编号；实况图的视频存 images/NN.mp4
          outdir/raw/              平台原始数据
        返回 {"title", "author", "author_id", "published", "published_at", "updated_at",
              "ip_location", "description", "tags", "images", "stats", "comments"}：
          published     发布日期 YYYY-MM-DD（东八区），拿不到为 None
          published_at / updated_at  ISO8601，带 +08:00，拿不到为 None
          images        [{"file", "width", "height", "source": "original"|"fallback", "live_video": 文件名|None}]
          stats         由 make_stats() 生成，拿不到的项一律 None，不能写 0
          comments      [{"author", "content", "likes", "time", "ip_location", "replies": [...]}]
        笔记类型不对（如视频笔记）、数据取不到，一律抛 FetchError，message 写清问题、原因、处理办法；
        fetch.py 统一以退出码 1 退出。

平台模块顶层不得 import 重依赖，保证单元测试不装任何包也能导入。
"""
from datetime import datetime, timedelta, timezone

# 时间统一按东八区换算：作者与观众都在国内，同一个时刻在不同平台不会因时区差一天
CST = timezone(timedelta(hours=8))


class FetchError(Exception):
    pass


def date_from_ms(ms):
    """Unix 毫秒转东八区日期 YYYY-MM-DD。None、非数字返回 None。纯函数，不联网。"""
    if not isinstance(ms, (int, float)) or isinstance(ms, bool):
        return None
    return datetime.fromtimestamp(ms / 1000, CST).strftime("%Y-%m-%d")


def iso_from_ms(ms):
    """Unix 毫秒转带 +08:00 的 ISO8601，精确到秒。None、非数字返回 None。"""
    if not isinstance(ms, (int, float)) or isinstance(ms, bool):
        return None
    return datetime.fromtimestamp(ms / 1000, CST).isoformat(timespec="seconds")


def make_stats(views=None, likes=None, comments=None, favorites=None, shares=None, approximate=(), extra=None):
    """生成统一结构的 stats 字典（与 video-fetch 同形状）。"""
    return {
        "views": views,
        "likes": likes,
        "comments": comments,
        "favorites": favorites,
        "shares": shares,
        "approximate": list(approximate),
        "extra": dict(extra) if extra else {},
    }
