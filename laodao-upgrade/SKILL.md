---
name: laodao-upgrade
description: Use when 用户要求升级、更新或重新安装 laodao-skills，或需要把仓库中的 skills 同步配置到 Claude Code 与 Codex。
---

# Laodao Upgrade

## Overview

使用 `scripts/upgrade.py` 执行可重复的安全升级。脚本负责定位源码仓库、保护本地改动、快进到 `origin/main`，并调用仓库的 `setup.sh` 同步 Claude Code 与 Codex。

## Workflow

1. 告知用户该操作会访问 Git 远端，并写入 Claude Code / Codex / Cursor 的用户级 skills 目录。若运行环境要求批准，直接为升级命令申请批准。
2. **用绝对路径运行**（MUST NOT 先 `cd` 进 skill 目录——Windows 上原生进程的工作目录会锁住该目录，导致 `setup.sh` 无法替换）：

   ```bash
   python3 ~/.claude/skills/laodao-upgrade/scripts/upgrade.py
   ```

   Codex / Cursor 侧若装在 `~/.agents/skills`：

   ```bash
   python3 ~/.agents/skills/laodao-upgrade/scripts/upgrade.py
   ```

   解释器命令是 `python` 时把上面的 `python3` 换成 `python`。
3. 默认定位失败时，让用户提供源码仓库路径，随后执行：

   ```bash
   python3 ~/.claude/skills/laodao-upgrade/scripts/upgrade.py --repo <laodao-skills-repo>
   ```

4. 保留并向用户展示脚本及 `setup.sh` 的输出。成功时报告版本、是否拉到新提交，以及 skills 同步结果。

## 定位源码仓库

按下面的顺序取第一个成立的，不看当前目录：

1. `~/.skills/laodao-skills`
2. 脚本自身所在的仓库（软链解析后的位置）
3. `~/.claude/skills/laodao-skills`（旧版 README 的安装位置）

核对三项：

- 有 `.git` 和 `setup.sh`。
- 有 `laodao-upgrade/SKILL.md`。
- `origin` 是公开仓 `laodao-ai/laodao-skills`。

前两项不符就看下一个位置。`origin` 不符就停下，不再看别的位置。
`--repo` 指定的仓库也要过这三项。开发仓会被拒绝，升级只针对公开仓。

## Safety Contract

- 仓库有未提交或未跟踪改动时停止。报告 `git status --short` 结果；不要自动 stash、reset、clean、commit 或覆盖。
- 仅允许 `main` 快进到 `origin/main`。分支错误、detached HEAD、历史分叉或命令失败时停止并报告。
- `origin` 不是公开仓时停止，不 fetch，也不执行 `setup.sh`。不要替用户改远端地址或移动目录。
- 找不到源码仓库时停止并请求 `--repo`；不要自行选择位置 clone。
- 安装只调用仓库自带 `setup.sh`。不要绕过其受管标记和同名目录保护逻辑。
- 不删除仓库外目录；孤儿 skill 的清理由 `setup.sh` 自己处理。

## Failure Handling

| 情况 | 处理 |
|---|---|
| 未提交改动 | 停止，列出改动，等待用户处理 |
| 非 `main` 或历史分叉 | 停止，给出当前状态，不自动切分支或改历史 |
| `origin` 不是公开仓 | 停止，把脚本给出的 clone 命令转告用户。原目录可能是用户的工作仓，不要删 |
| 网络或权限失败 | 保留原错误；按运行环境申请权限后重试同一命令 |
| 找不到 Bash | 提示 Windows 安装 Git for Windows，其他平台确保 `bash` 在 PATH |
| 同名 skill 未受 laodao 管理 | 尊重 `setup.sh` 的 skipped 结果，不覆盖 |
