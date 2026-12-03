---
name: oss-upload
description: 把本地文件（如发布包、固件 zip）上传到阿里云 OSS，或为 OSS 对象生成有时效的签名链接。通过 ossutil 2.x 完成，目标位置由使用方仓库根的 .oss-upload.ini 指定。当用户说"上传到 OSS"、"发布包传 OSS"、"传到阿里云"、"生成 OSS 签名链接"、"OSS 预签名"，或使用 /oss-upload 时触发。
---

# OSS Upload

`scripts/oss_upload.py` 调用 ossutil，把本地文件传到项目配置里指定的 OSS 位置。只做上传和签名链接，不做 bucket 管理、下载、删除、目录同步。

## 项目配置

在使用方仓库根放 `.oss-upload.ini`，可以提交进库。只写位置，不写密钥：

```ini
[oss-upload]
profile = myproject
dest = oss://<bucket>/firmware/myproject/
public_url = https://<自定义域名>/firmware/myproject/
```

- `profile`：ossutil 配置文件里的 `[profile myproject]`。
- `dest`：必须以 `oss://` 开头，结尾缺 `/` 时脚本自动补。
- `public_url`：可选。`dest` 对应的公开下载地址前缀，通常是 bucket 绑定的自定义域名加同一前缀。只在 bucket 或该前缀公开读时配。
- 脚本从当前目录向上找，用找到的第一个。

## 用法

在使用方仓库里执行。`<skill>` 是本 skill 的安装目录（`~/.claude/skills/oss-upload` 或 `~/.agents/skills/oss-upload`）。`python` 不存在时用 `python3`。

```bash
python <skill>/scripts/oss_upload.py check
python <skill>/scripts/oss_upload.py put <文件...> [--subdir v3.2.1] [--overwrite]
python <skill>/scripts/oss_upload.py presign <oss 路径或相对 dest 的路径> [--expires 7d]
```

- `check`：检查 ossutil 在 PATH 上、主版本 >= 2、项目配置合法、profile 存在、能列出 dest。每项输出 OK 或 FAIL，有 FAIL 时退出码非 0。
- `put`：目标是 `dest + subdir/ + 文件名`。
  - 先对所有文件查一遍是否已存在。已存在且没加 `--overwrite`，本次所有文件都不上传。
  - 上传后再查一次，核对大小；OSS 返回 CRC64 时也核对。
  - 最后每行输出一个完整 oss 路径。
  - 配了 `public_url` 时，每个 oss 路径后面多一行公开下载链接。输出前先对链接发 HEAD 请求，要求返回 200、大小与本地一致，否则报错。覆盖已有对象后大小不一致，多半是 CDN 缓存了旧文件。
  - 把下载链接告诉用户时用这一行，不要自己拼 `*.aliyuncs.com` 地址，也不要用签名链接代替。
- `presign`：只输出 URL。有效期默认 7d，最长 7d。

先跑 `check`，通过后再 `put`。同名对象已存在时，除非用户明确说要覆盖，否则不要加 `--overwrite`。

不要绕过脚本直接运行 `ossutil cp`。目标已存在且没加 `-f` 时，`cp` 会问是否覆盖；没有输入就当作「不覆盖」，什么都不传，退出码却是 0。

## Agent 红线

- 不替人运行 `ossutil config`。缺 profile 或凭证时，让人自己运行 `! ossutil config --profile <名字>`，或设置 `OSS_ACCESS_KEY_ID`、`OSS_ACCESS_KEY_SECRET`、`OSS_REGION` 等环境变量。
- 不读 `~/.ossutilconfig`（或 `OSSUTIL_CONFIG_FILE` 指向的文件）的内容。脚本只读其中的节名行，不打印其它内容。
- 不在命令行传密钥，不用 `-i`、`-k`。
- 不把密钥写进 `.oss-upload.ini`。

## 安装 ossutil

本 skill 不提供 install 子命令。装一次即可，需要 ossutil 2.x（最新 2.4.1）。

1. 在官方页 <https://help.aliyun.com/zh/oss/install-ossutil2> 找到本平台的下载地址和 SHA256。地址格式：
   `https://gosspublic.alicdn.com/ossutil/v2/<版本>/ossutil-<版本>-<平台>.zip`
   平台有 `mac-arm64`、`mac-amd64`、`linux-amd64`、`linux-arm64`、`windows-amd64` 等。
2. 下载后核对 SHA256，和官方页不一致就不要用：
   - macOS / Linux：`shasum -a 256 <zip>`
   - Windows：`certutil -hashfile <zip> SHA256`

   2.4.1 的 `mac-arm64` 包应为 `8ef710374d051817fe4483a34bf9fcdc26c1decb62dd69573f5e40d1485b45c1`。
3. 解压，把可执行文件放进 PATH 上的目录：
   - macOS / Linux：放进 `~/.local/bin`，`chmod 755 ~/.local/bin/ossutil`，不需要 sudo。
   - Windows：放进 Path 里的某个目录，文件名 `ossutil.exe`。
4. 运行 `ossutil version`，应输出 `2.x.y`。

## 配置凭证（人自己做）

每个账户、每台机器各自运行一次，一个项目一个 profile：

```bash
ossutil config --profile myproject
```

按提示填 AccessKey ID、AccessKey Secret、region。配置写入 `~/.ossutilconfig`，Windows 是 `C:\Users\<用户>\.ossutilconfig`。要换位置时设环境变量 `OSSUTIL_CONFIG_FILE`。该变量指向的文件不存在时，ossutil 会直接报错。

- 第一个提示问的是配置文件路径，直接回车用默认值。在这里输入 profile 名，会在当前目录生成一个以它为名的凭证文件。
- region 填 bucket 实际所在地域。填错时 OSS 返回 403，信息是 `must be addressed using the specified endpoint`。匿名请求 `https://<bucket>.oss-cn-hangzhou.aliyuncs.com/`，返回的 `<Endpoint>` 就是实际地域。
- 配完运行 `check`。报 profile 不存在时，让人检查配置文件的节名是不是 `[profile <名字>]`。

## AccessKey 权限

用 RAM 子账号的 AccessKey，只授权 dest 前缀。脚本需要三个权限：

| 权限 | 用途 |
|---|---|
| `oss:PutObject` | 上传 |
| `oss:GetObject` | 上传前查是否已存在、上传后核对；签名链接下载 |
| `oss:ListObjects` | `check` 列 dest |

脚本用 `ossutil api head-object` 查对象。`ossutil stat` 还会读对象 ACL，需要额外的 `oss:GetObjectAcl`，所以不用它。

## 多账户机器

同一台机器有多个系统账户时：

1. 只在一个主账户里安装 ossutil。
2. 其它账户在自己的 `~/.local/bin` 里建软链指向它：

   ```bash
   mkdir -p ~/.local/bin
   ln -s <主账户的 ossutil 路径> ~/.local/bin/ossutil
   ```

   主账户的安装目录要对其它账户可读、可执行。
3. 每个账户各自运行 `ossutil config --profile <名字>` 配自己的凭证。不共享凭证文件。

## 失败处理

| 情况 | 处理 |
|---|---|
| `check` 报 profile 不存在 | 让人自己运行 `! ossutil config --profile <名字>`，不要代配 |
| 报目标已存在 | 把列出的对象告诉用户，问是否覆盖；同意后才加 `--overwrite` |
| 大小或 CRC64 不一致 | 报告两边的值，停止，不要自动重传 |
| ossutil 退出码非 0 | 脚本已原样转出 ossutil 的错误信息并附中文解释；照实报告，不猜原因 |
