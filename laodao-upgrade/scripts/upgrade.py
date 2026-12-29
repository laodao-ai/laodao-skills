#!/usr/bin/env python3
"""Safely upgrade laodao-skills and install it for Claude Code and Codex."""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable, NamedTuple, Sequence


NAME = "laodao-skills"
OWNER = "laodao-ai"


class UpgradeError(RuntimeError):
    """Raised when an upgrade cannot continue without risking local state."""


class CommandError(UpgradeError):
    def __init__(self, command: Sequence[str], returncode: int, detail: str = ""):
        rendered = " ".join(str(part) for part in command)
        message = f"命令失败（exit {returncode}）：{rendered}"
        if detail.strip():
            message += f"\n{detail.strip()}"
        super().__init__(message)


class UpgradeResult(NamedTuple):
    before: str
    after: str
    updated: bool


Runner = Callable[[Sequence[str], Path, bool, bool], subprocess.CompletedProcess]


def _is_checkout(path: Path) -> bool:
    """有 .git 和 setup.sh 的项目很多，所以再认本 skill 自己的目录，和 setup.sh 的判据一致。

    认错会对别的项目跑 fetch、merge 和它的 setup.sh。
    """
    return (
        (path / ".git").exists()
        and (path / "setup.sh").is_file()
        and (path / "laodao-upgrade" / "SKILL.md").is_file()
    )


def _fixed_checkout(home: Path | None = None) -> Path:
    return (home or Path.home()).resolve() / ".skills" / NAME


def find_repo(explicit_repo: Path | str | None = None, *, home: Path | None = None) -> Path:
    """只按固定位置和脚本自身的位置找仓库，不看当前目录：用户常在别的项目里运行升级。

    这里只定位，远端由 upgrade_repo 核对。
    """
    if explicit_repo is not None:
        candidate = Path(explicit_repo).expanduser().resolve()
        if not _is_checkout(candidate):
            raise UpgradeError(f"不是有效的 laodao-skills 仓库：{candidate}")
        return candidate

    user_home = (home or Path.home()).resolve()
    candidates = (
        _fixed_checkout(home),
        Path(__file__).resolve().parents[2],
        # 旧版 README 让人装在这里，现在的 README 写明不用搬。
        # Windows 上装的是拷贝，从脚本位置推不出仓库，所以单独列出。
        user_home / ".claude" / "skills" / NAME,
    )
    for candidate in candidates:
        if _is_checkout(candidate):
            return candidate.resolve()

    raise UpgradeError(
        "找不到 laodao-skills 源码仓库。装在别处就用 --repo 指定。\n" + _clone_hint()
    )


def _clone_hint(rejected: Path | None = None) -> str:
    """给出 clone 命令。固定目录被占用时 clone 会失败，要先说明移走。"""
    fixed = _fixed_checkout()
    hint = (
        "还没有公开仓的 clone，就先装：\n"
        f"  git clone https://github.com/{OWNER}/{NAME}.git ~/.skills/{NAME}\n"
        f"  bash ~/.skills/{NAME}/setup.sh"
    )
    if fixed.exists() and (fixed.resolve() == rejected or not _is_checkout(fixed)):
        hint = f"固定目录 ~/.skills/{NAME} 已被占用，先把它移到别处。\n" + hint
    return hint


def _origin_is(url: str, name: str) -> bool:
    # 公开仓名是开发仓名的前缀，所以锚在串尾，不能只看是否包含。
    return re.search(rf"[/:]{OWNER}/{re.escape(name)}(\.git)?/?$", url) is not None


def _check_origin(repo: Path, runner: Runner) -> None:
    """origin 不是公开仓就停下，避免对开发仓或别的项目执行 fetch 和 setup.sh。"""
    # 不用 git remote get-url：它会套用用户的 insteadOf 改写，读不到原值。
    # 没有 origin 时 --default 返回空串，不当成命令失败。
    url = _capture(
        runner, ("git", "config", "--get", "--default", "", "remote.origin.url"), repo
    )
    if _origin_is(url, NAME):
        return
    if _origin_is(url, f"{NAME}-dev"):
        reason = f"这是开发仓，升级只针对公开仓 {OWNER}/{NAME}"
    else:
        reason = f"origin 不是公开仓 {OWNER}/{NAME}"
    # 地址里可能带用户名和令牌，不打印出来。
    shown = re.sub(r"//[^/]*@", "//", url) or "没有 origin"
    raise UpgradeError(f"{reason}，已停止：{repo}\n远端地址：{shown}\n{_clone_hint(repo)}")


def run_command(
    command: Sequence[str],
    cwd: Path,
    capture: bool = False,
    check: bool = True,
) -> subprocess.CompletedProcess:
    completed = subprocess.run(
        [str(part) for part in command],
        cwd=str(cwd),
        text=True,
        encoding="utf-8",
        errors="replace",
        stdout=subprocess.PIPE if capture else None,
        stderr=subprocess.PIPE if capture else None,
        check=False,
    )
    if check and completed.returncode != 0:
        detail = completed.stderr or completed.stdout or ""
        raise CommandError(command, completed.returncode, detail)
    return completed


def _capture(runner: Runner, command: Sequence[str], repo: Path) -> str:
    return runner(command, repo, True, True).stdout.strip()


def find_bash() -> str:
    found = shutil.which("bash")
    if found:
        return found

    roots = [
        os.environ.get("ProgramFiles"),
        os.environ.get("ProgramFiles(x86)"),
        os.environ.get("LocalAppData"),
    ]
    suffixes = [Path("Git/bin/bash.exe"), Path("Programs/Git/bin/bash.exe")]
    for root in roots:
        if not root:
            continue
        for suffix in suffixes:
            candidate = Path(root) / suffix
            if candidate.is_file():
                return str(candidate)

    raise UpgradeError("找不到 bash。Windows 请先安装 Git for Windows，并确保 Git Bash 可用。")


def upgrade_repo(
    repo: Path | str,
    *,
    runner: Runner = run_command,
    bash_path: str | None = None,
) -> UpgradeResult:
    repo_path = Path(repo).resolve()
    if not _is_checkout(repo_path):
        raise UpgradeError(f"不是有效的 laodao-skills 仓库：{repo_path}")
    _check_origin(repo_path, runner)

    dirty = _capture(runner, ("git", "status", "--porcelain"), repo_path)
    if dirty:
        raise UpgradeError(
            "仓库存在未提交改动，已停止升级；请先提交或自行处理这些改动。\n" + dirty
        )

    branch = _capture(runner, ("git", "branch", "--show-current"), repo_path)
    if branch != "main":
        raise UpgradeError(f"当前分支是 {branch or 'detached HEAD'}，仅支持从 main 安全升级。")

    # --tags 必需：指名分支的 fetch 不会带回新发布的版本 tag，
    # 升级后 git describe 会停在上一版（如 v2.0.0-1-gxxxx 而非 v2.0.1）。
    try:
        runner(("git", "fetch", "origin", "main", "--tags"), repo_path, False, True)
    except CommandError as exc:
        raise UpgradeError(
            f"{exc}\n"
            "若上面的 git 输出里有 would clobber existing tag，说明本地有同名 tag 和远端指向不同。"
            f"确认本地那个不需要后删掉再重跑：git -C {repo_path} tag -d <tag 名>"
        ) from exc
    before = _capture(runner, ("git", "rev-parse", "HEAD"), repo_path)
    remote = _capture(runner, ("git", "rev-parse", "origin/main"), repo_path)

    updated = before != remote
    if updated:
        ancestor = runner(
            ("git", "merge-base", "--is-ancestor", "HEAD", "origin/main"),
            repo_path,
            False,
            False,
        )
        if ancestor.returncode != 0:
            raise UpgradeError("本地 main 与 origin/main 已分叉，无法快进；请先手动处理。")
        runner(("git", "merge", "--ff-only", "origin/main"), repo_path, False, True)

    bash = bash_path or find_bash()
    runner((bash, str((repo_path / "setup.sh").resolve())), repo_path, False, True)
    return UpgradeResult(before=before, after=remote, updated=updated)


def _read_version(repo: Path) -> str:
    """Return `git describe --tags --always --dirty` for repo, or "unknown".

    Called outside main()'s try/except, so it MUST swallow every
    failure itself: non-zero exit, and OSError when git is not on PATH.
    """
    try:
        completed = subprocess.run(
            ["git", "-C", str(repo), "describe", "--tags", "--always", "--dirty"],
            check=False,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
    except OSError:
        return "unknown"
    if completed.returncode != 0:
        return "unknown"
    version = completed.stdout.strip()
    return version if version else "unknown"


def _cwd_under_skill_install_roots(cwd: Path | None = None, *, home: Path | None = None) -> Path | None:
    """If cwd is under a user-level skills install root, return that root.

    Running upgrade while cwd is inside an installed skill directory locks the
    directory on Windows (native process handle), so setup cannot replace it.
    """
    user_home = (home or Path.home()).resolve()
    working = (cwd or Path.cwd()).resolve()
    roots = (
        user_home / ".claude" / "skills",
        user_home / ".agents" / "skills",
        user_home / ".codex" / "skills",  # legacy install root
    )
    for root in roots:
        try:
            working.relative_to(root)
        except ValueError:
            continue
        return root
    return None


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="升级 laodao-skills，并同步配置到 Claude Code 与 Codex。"
    )
    parser.add_argument("--repo", type=Path, help="laodao-skills 源码仓库路径")
    args = parser.parse_args(argv)

    try:
        locked_root = _cwd_under_skill_install_roots()
        if locked_root is not None:
            raise UpgradeError(
                "当前工作目录在 skills 安装目录内（"
                f"{locked_root}），Windows 上会导致目录被占用、setup 无法替换。"
                "请先 cd 到其他目录，再用绝对路径重跑，例如：\n"
                "  python3 ~/.claude/skills/laodao-upgrade/scripts/upgrade.py\n"
                "  python3 ~/.agents/skills/laodao-upgrade/scripts/upgrade.py"
            )
        repo = find_repo(args.repo)
        print(f"源码仓库：{repo}")
        result = upgrade_repo(repo)
    except UpgradeError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1

    state = "已更新" if result.updated else "已是最新版本"
    print(f"完成：laodao-skills {state}（{_read_version(repo)}）")
    print("已运行 setup.sh，同步配置到 Claude Code 与 Codex。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
