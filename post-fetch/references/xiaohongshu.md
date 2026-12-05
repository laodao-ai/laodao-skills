# 小红书图文笔记

实测日期：2026-12-05。一篇 17 张图的笔记，不登录。

## 取数据

- 用手机 UA（`iPhone … Mobile/15E148 Safari/604.1`）请求规范链接，服务端渲染的 HTML 里有 `window.__INITIAL_STATE__ = {...}`，到后面第一个 `</script>` 为止。
- 状态里有 JS 的 `undefined`，不是合法 JSON。脚本把字符串外面的 `undefined` 换成 `null` 再 `json.loads`；字符串内容里的同名单词不动。
- 链接必须带 `xsec_token`，缺了页面不给笔记内容。脚本在规范链接里保留 `xsec_token` 和 `xsec_source`。`/explore/<ID>` 与 `/discovery/item/<ID>` 是同一篇笔记，ID 是 24 位十六进制。
- `xhslink.com`、`xhslink.cn` 短链还没测过，暂不支持。

## 字段

笔记在 `noteData.data.noteData`：

| 字段 | 说明 |
|---|---|
| `title`、`desc` | 标题与正文。话题在正文里写成 `#SQL[话题]#`，脚本还原成 `#SQL` |
| `tagList` | `[{id, name, type: "topic"}]`，`tags` 取其中的 `name` |
| `time`、`lastUpdateTime` | 毫秒时间戳，发布与最后更新 |
| `type` | 图文是 `normal`，视频是 `video`（报错提示改用 video-fetch） |
| `user` | `userId`、`nickName` |
| `interactInfo` | `likedCount`、`collectedCount`、`commentCount`、`shareCount`，字符串，大数是约数（`1.2万`） |
| `imageList` | 每项有 `fileId`、`width`、`height`、`infoList`、`livePhoto`、`stream` |
| `ipLocation` | 可能缺，缺时 `ip_location` 写 `null` |

评论在 `noteData.data.commentData.comments`，只有首屏几条：`content`、`user.nickname`、`likeCount`、`time`、`ipLocation`、`subComments`（回复，字段同上）。`commentData.hasMore` 为真时还有更多，脚本不翻页。

小红书不公开浏览量，`views` 写 `null`。

## 图片

- 原图：`https://ci.xiaohongshu.com/<fileId>`，请求头带 `Referer: https://www.xiaohongshu.com/`。实测返回 200 `image/png`，2484×3312，约 1.7 MB 一张；17 张共约 32 MB。扩展名按 Content-Type 定。
- 原图失败（连接错误、非 2xx、返回类型不是图片）时，退回 `infoList` 里 `H5_DTL` 的地址（宽 1080 的 jpg），`meta.json` 里该张 `source` 记 `fallback`。两个地址都失败则整体报错退出。
- 实况图（`livePhoto: true`）的视频流在 `stream` 下按编码分组（`h264`、`h265` 等），脚本取 h264 优先的第一个 `masterUrl`，存 `images/NN.mp4`。拿不到或下载失败只警告，`live_video` 记 `null`。本次实测的笔记没有实况图，这条路径只用夹具测过。
- 图片串行下载，每张最多试两次，图与图之间停 0.3 秒。

## 已知失败

| 报错 | 可能原因 | 处理 |
|---|---|---|
| 链接里没有 xsec_token | 链接被去掉了参数 | 让用户重新「分享 → 复制链接」 |
| 页面数据里没有笔记内容 | `xsec_token` 失效，或笔记已删除 | 重新复制分享链接；仍失败则笔记可能已不可见 |
| 页面里没有 `__INITIAL_STATE__` | 被跳到登录页或风控页 | 稍后重试；连续出现说明页面结构变了，先用 `curl -A <手机UA>` 看返回内容 |
| 这是视频笔记 | `type` 为 `video` | 改用 video-fetch |
| 第 N 张图下载失败 | 原图与预览地址都不通 | 目录里留有已下载的部分，清理后重跑 |
