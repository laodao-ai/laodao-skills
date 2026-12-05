---
name: post-fetch
description: 当用户给出小红书图文笔记链接（含 App 复制的整段分享文本），要求下载笔记的图片、正文、标签、点赞收藏等互动数据或评论时使用。视频笔记用 video-fetch。
---

# 下载图文笔记

一个链接产出原图、正文、标签、互动数据和首屏评论。目前只支持小红书；平台各一个下载器，结构留给以后加抖音图文。

## 依赖

只需要 `uv`。脚本只用 Python 标准库，不登录、不用浏览器。

## 执行

1. 定存放位置：
   - 用户说了目录，就用它。
   - 用户没说目录：下载前先问一句「放到 `~/Downloads/post-fetch/` 下吗？」，用户同意就用它，也可以另报一个目录。不问就开跑，文件会落进当前工作目录，在代码仓里会混进 `git status`。
   - 一次给了多个链接：只问一次，所有笔记放在同一个目录下。
2. 运行（`<skill-dir>` 换成本 `SKILL.md` 所在目录的绝对路径）。先进入存放目录，不传 `--output`，脚本会在里面为每篇笔记建 `<平台>-<笔记ID>/`：

   ```bash
   mkdir -p <存放目录> && cd <存放目录> && uv run <skill-dir>/scripts/fetch.py '<链接或整段分享文本>'
   ```

   用户指定了这篇笔记的完整目录（而不是存放目录）时，改用 `--output <目录>`。
   多个链接一个一个跑，不要并行，并行容易触发平台风控。
3. 看退出码和输出的最后几行：`0` 完成；`1` 失败，按报错处理，不能报成功：
   - 输出目录已存在且不为空：这篇已经下载过，告诉用户位置；报错里带「失败留下的部分文件」时，把目录列给用户，确认后再清理并重跑。
   - 报没有 `xsec_token`，或笔记内容取不到：让用户用「分享 → 复制链接」重新拿完整链接。
   - 报是视频笔记：改用 video-fetch。
   - 下载中途失败：报错会列出已留下的文件；重跑前先清理该目录。
   - 其他报错读 `references/xiaohongshu.md`。
4. 读 `meta.json`，向用户报告：标题、作者、图片数（有几张退回了预览图、几张是实况图）、互动数据、各文件路径。互动数据里 `stats.approximate` 列出的是约数，值为 `null` 的项平台不公开（小红书不公开浏览量），都要标明。

## 输出

| 文件 | 内容 |
|---|---|
| `images/NN.<扩展名>` | 原图，按笔记顺序两位编号，扩展名按服务器返回类型定（实测为 png）。实况图另存 `images/NN.mp4` |
| `meta.json` | `platform`、`id`、`url`、`type`（`image`）、标题、作者、`author_id`、发布日期 `published`（YYYY-MM-DD）、`published_at` 与 `updated_at`（ISO8601，+08:00）、`ip_location`、正文 `description`（话题还原成 `#xxx`）、`tags`、`images`（每张的 file、width、height、source、live_video）、`stats`、`comments`、`fetched_at` |
| `post.md` | 人读版本：标题、作者、日期、正文、标签、数据表、按顺序嵌入的图片、首屏评论 |
| `raw/note_state.json` | 页面数据里的 `noteData` 子树，原样保存 |

- `images[].source` 为 `fallback` 的那张，原图下载失败，存的是宽 1080 的预览图。
- `stats` 与 video-fetch 同形状：`views` 为 `null`，约数字段名列在 `approximate`，页面原字符串在 `extra.raw`。互动数据是下载时的快照。
- `comments` 只有页面首屏的几条及其回复，不是全部评论。

## 平台

| 平台 | 支持的链接 | 下载方式 | 细节 |
|---|---|---|---|
| 小红书 | `xiaohongshu.com/explore/…`、`/discovery/item/…`，必须带 `xsec_token`；`xhslink` 短链暂不支持 | 手机 UA 请求笔记页，读页面数据，再下载原图 | `references/xiaohongshu.md` |

视频笔记用 video-fetch。抖音图文暂不支持。

## 加一个平台

1. 新建 `scripts/platforms/<平台>.py`，实现 `match(url)`、`resolve(url)`、`fetch(...)`，接口以 `scripts/platforms/__init__.py` 的说明为准。
2. 在 `scripts/fetch.py` 的 `PLATFORMS` 列表登记。
3. 新建 `references/<平台>.md`，在上面的平台表加一行，在 `tests/` 补用例。
