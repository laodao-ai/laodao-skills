# 六个平台怎么查

先看已安装的 Skill 和命令。可直接在已授权的浏览器里读公开内容。复算已有样本时不必打开浏览器。使用 Firecrawl 前查看可用额度和当前授权。使用 OpenCLI 时先确认适配器和连接，按本机版本的 `--help` 调整参数。下列命令给出读取方式，运行前替换示例中的主题、ID 与链接。

```sh
opencli --version
opencli list --site v2ex
opencli doctor
firecrawl search 'site:v2ex.com/t/ AI 编程 测试 环境' --tbs qdr:m --limit 5 --json
firecrawl search 'site:juejin.cn/post AI SQL 列名 表结构 踩坑' --tbs qdr:m --limit 5 --json
firecrawl scrape 'https://www.v2ex.com/t/主题ID' --only-main-content
```

`doctor` 顶层成功仅说明命令执行成功。对需扩展的站，另看 `extensionConnected` 和 `connectivity.ok`。未连通时用站内可见页面或公开原文。只用读取命令。不要自行安装扩展、切换用户、导出浏览器凭据或绕过验证。搜索引擎的时间过滤只用来找候选。

## V2EX

按故障描述搜主题，也看 [程序员节点](https://www.v2ex.com/go/programmer)。正文和回复分别取。核对主题作者、追加内容、楼层、回复总数和日期，先找楼主补充及有操作细节的回复。有人提供解决方案时查楼主有没有实测反馈。

```sh
opencli v2ex topic '主题ID' -f json
opencli v2ex replies '主题ID' --limit 20 -f json
```

如果命令缺少回复日期，用主题页或公开的 `https://www.v2ex.com/api/replies/show.json?topic_id=主题ID` 对照作者与内容核实 `created`。按统一时区转换 Unix 秒。检查是否缺楼，不能按返回顺序猜楼层。

## 掘金

用站内搜索、站点限定检索找故障复盘。热榜只补近期同行作品。打开文章验证作者是否描述了自己的故障，区分文中的例子和真实记录。再看评论里的补充条件、反例和同类经历。

```sh
opencli juejin hot --category ai --limit 5 -f json
```

## B 站

可用 `bilibili-research` 看同题作品。综合排序和最新发布各查一次，按 BV 号去重。看视频描述、置顶、热门与新评论，追有细节的楼中楼。记录读到哪层。播放量只能说明这条视频的传播情况。

```sh
opencli bilibili search 'AI SQL' --page 1
opencli bilibili comments 'BV号' --limit 20
opencli bilibili comments 'BV号' --parent '评论ID' --limit 20
```

## 抖音

站内搜口语化症状，例如「AI 写完测试全绿 上线报错」。切到视频结果，核对作品页上的作者、发布时间和评论。`huashu-douyin-kit` 可辅助整理作品。`douyin-open-cli` 与 `opencli douyin` 是不同工具，自己的作品和收藏无法代表全站搜索。搜索页的智能回答、推荐词与混排文案只作线索。

```sh
opencli douyin search 'AI 写 SQL' --limit 10
opencli douyin detail '作品ID'
```

## 小红书

站内按「最新」和综合排序查实际操作，核对笔记文字、图片、置顶和评论日期。先看评论区有没有作者补充的条件。`post-fetch` 适合已有完整笔记链接的场景，首屏评论不能当作全部。需要签名才能重开的链接只留无参数地址、标题和站内检索词。不要把签名写进报告。

```sh
opencli xiaohongshu search 'AI 写 SQL' --sort latest --limit 10
opencli xiaohongshu note '笔记ID'
opencli xiaohongshu comments '笔记ID' --limit 10
```

## 知乎

可用 `zhihu-research` 寻找问题与长回答。按问题归组，追到回答和评论，分别查日期。旧问题里的新经历可以计入。看见有人讨论一个概念时，确认对方是否讲了实际发生的事情。

```sh
opencli zhihu search 'AI SQL' --type question --limit 10
opencli zhihu question '问题ID' --sort created
opencli zhihu answer-comments '回答ID' --order latest
```

## 覆盖记录

逐站记录查询词、读取方式、可见层级、时间和中断位置。没有读到内容的渠道也列出来。若某题只出现在一个讨论里，优先换站查原话和近义词。查不到时保留「单帖」判断。不同平台的赞、播放、收藏、回答和评论不要相加。
