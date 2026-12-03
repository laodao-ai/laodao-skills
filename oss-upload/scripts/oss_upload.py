#!/usr/bin/env python3
"""把本地文件上传到阿里云 OSS（通过 ossutil 2.x），并生成签名链接。

子命令：
  check                          检查 ossutil、项目配置、profile、dest 是否可用
  put <文件...> [--subdir X] [--overwrite]
                                 上传文件；同名对象已存在时默认拒绝
  presign <路径> [--expires 7d]  生成签名链接，只输出 URL

约定：
  - 项目配置 `.oss-upload.ini` 在使用方仓库根，从当前目录向上找第一个。
  - 所有 ossutil 调用（version 除外）都带 --profile，从不在命令行传 -i / -k。
  - 只用标准库，macOS / Linux / Windows 通用。
"""

from __future__ import annotations

import argparse
import configparser
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path
from typing import List, NamedTuple, Optional

CONFIG_NAME = ".oss-upload.ini"
CONFIG_SECTION = "oss-upload"
MIN_MAJOR_VERSION = 2

# ossutil 2.x 文档给出的退出码。
EXIT_CODE_MEANING = {
    1: "参数错误（命令行参数不对，或配置缺项，例如没有设置 region）",
    2: "服务端返回了非 2xx 响应（权限不足、bucket 不存在、对象不存在等，见上面的错误信息）",
    3: "非服务端的 SDK 错误（网络不通、凭证无法加载、本地文件无法读取等）",
    4: "批量操作部分失败",
    5: "操作被中断",
}

CONFIG_HINT = (
    "凭证或 profile 可能没配好。请自己运行 `! ossutil config --profile <名字>`，"
    "或设置 OSS_ACCESS_KEY_ID、OSS_ACCESS_KEY_SECRET、OSS_REGION 等环境变量。"
    "本 skill 不会替你配置凭证。"
)


class OssUploadError(RuntimeError):
    """无法继续时抛出，消息直接显示给用户。"""


class ProjectConfig(NamedTuple):
    path: Path
    profile: str
    dest: str
    # 可选：dest 对应的公开下载地址前缀（如绑定的自定义域名），没配为 None。
    public_url: Optional[str] = None


# ─── 项目配置 ─────────────────────────────────────────────


def normalize_dest(dest: str) -> str:
    dest = dest.strip()
    if not dest.startswith("oss://"):
        raise OssUploadError(f"dest 必须以 oss:// 开头，当前是：{dest!r}")
    if len(dest) <= len("oss://"):
        raise OssUploadError("dest 里没有写 bucket 名")
    if not dest.endswith("/"):
        dest += "/"
    return dest


def find_project_config(start: Path) -> Optional[Path]:
    current = start.resolve()
    for directory in [current, *current.parents]:
        candidate = directory / CONFIG_NAME
        if candidate.is_file():
            return candidate
    return None


def load_project_config(start: Optional[Path] = None) -> ProjectConfig:
    path = find_project_config(start or Path.cwd())
    if path is None:
        raise OssUploadError(
            f"从当前目录向上没有找到 {CONFIG_NAME}。请在仓库根新建，内容示例：\n"
            f"[{CONFIG_SECTION}]\nprofile = myproject\ndest = oss://<bucket>/path/"
        )
    parser = configparser.ConfigParser()
    try:
        parser.read(path, encoding="utf-8")
    except configparser.Error as exc:
        raise OssUploadError(f"{path} 无法解析：{exc}") from exc
    if not parser.has_section(CONFIG_SECTION):
        raise OssUploadError(f"{path} 缺少 [{CONFIG_SECTION}] 节")
    section = parser[CONFIG_SECTION]
    profile = section.get("profile", "").strip()
    dest = section.get("dest", "").strip()
    if not profile:
        raise OssUploadError(f"{path} 缺少 profile")
    if not dest:
        raise OssUploadError(f"{path} 缺少 dest")
    try:
        dest = normalize_dest(dest)
    except OssUploadError as exc:
        raise OssUploadError(f"{path}：{exc}") from exc
    public_url = section.get("public_url", "").strip() or None
    if public_url is not None:
        if not public_url.startswith(("https://", "http://")):
            raise OssUploadError(f"{path}：public_url 必须以 https:// 或 http:// 开头，当前是：{public_url!r}")
        if not public_url.endswith("/"):
            public_url += "/"
    return ProjectConfig(path=path, profile=profile, dest=dest, public_url=public_url)


def public_url_for(config: ProjectConfig, target: str) -> str:
    """oss://bucket/<dest 前缀>/<相对路径> → <public_url>/<相对路径>。"""
    return config.public_url + target[len(config.dest):]


def verify_public_url(url: str, expected_size: int) -> None:
    """对公开链接发 HEAD，要求 200 且 Content-Length 等于本地大小。"""
    request = urllib.request.Request(url, method="HEAD")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            status = response.status
            length = response.headers.get("Content-Length")
    except urllib.error.HTTPError as exc:
        raise OssUploadError(f"上传成功，但公开链接返回 HTTP {exc.code}：{url}")
    except (urllib.error.URLError, OSError) as exc:
        raise OssUploadError(f"上传成功，但公开链接访问失败：{url}（{exc}）")
    if status != 200:
        raise OssUploadError(f"上传成功，但公开链接返回 HTTP {status}：{url}")
    if length is None or int(length) != expected_size:
        # 覆盖已有对象时，CDN 可能还在返回旧文件。
        raise OssUploadError(
            f"上传成功，但公开链接的大小是 {length}，本地是 {expected_size}：{url}。"
            "如果域名走 CDN，可能是缓存了旧文件，需要刷新 CDN 缓存。"
        )


# ─── ossutil 凭证配置文件：只读节名行 ─────────────────────

SECTION_RE = re.compile(r"^\s*\[([^\]]+)\]\s*$")


def ossutil_config_path() -> Path:
    env = os.environ.get("OSSUTIL_CONFIG_FILE")
    if env:
        return Path(env).expanduser()
    return Path.home() / ".ossutilconfig"


def profile_exists(profile: str, config_path: Optional[Path] = None) -> bool:
    """只检查节名行。其它行（含密钥）读到后立即丢弃，不保存、不打印。"""
    path = config_path or ossutil_config_path()
    if not path.is_file():
        return False
    with open(path, encoding="utf-8", errors="replace") as handle:
        for line in handle:
            match = SECTION_RE.match(line)
            if not match:
                continue
            name = match.group(1).strip()
            if profile == "default" and name == "default":
                return True
            if name == f"profile {profile}":
                return True
    return False


# ─── 调用 ossutil ────────────────────────────────────────


def find_ossutil() -> str:
    exe = shutil.which("ossutil")
    if not exe:
        raise OssUploadError(
            "PATH 上找不到 ossutil。请按 SKILL.md 的「安装 ossutil」一节安装后重试。"
        )
    return exe


class Result(NamedTuple):
    code: int
    stdout: str
    stderr: str

    @property
    def text(self) -> str:
        return self.stdout + self.stderr


def run_ossutil(args: List[str], profile: Optional[str]) -> Result:
    """运行 ossutil。profile 为 None 只用于 version。"""
    cmd = [find_ossutil(), *args]
    if profile is not None:
        cmd += ["--profile", profile]
    proc = subprocess.run(
        cmd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    return Result(proc.returncode, proc.stdout, proc.stderr)


def explain_failure(action: str, result: Result) -> OssUploadError:
    """把 ossutil 的原始输出原样转给用户，再加一句中文解释。"""
    meaning = EXIT_CODE_MEANING.get(result.code, "未知退出码")
    lines = [f"{action}失败，ossutil 退出码 {result.code}：{meaning}。"]
    if result.stderr.strip():
        lines.append("ossutil 标准错误输出（原样）：\n" + result.stderr.rstrip())
    if result.stdout.strip():
        lines.append("ossutil 标准输出（原样）：\n" + result.stdout.rstrip())
    if re.search(r"region must be set|credential|AccessKey|profile", result.text, re.I):
        lines.append(CONFIG_HINT)
    return OssUploadError("\n".join(lines))


# ─── 目标路径 ────────────────────────────────────────────


def clean_subdir(subdir: Optional[str]) -> str:
    if not subdir:
        return ""
    parts = [p for p in subdir.replace("\\", "/").split("/") if p]
    if any(p in (".", "..") for p in parts):
        raise OssUploadError(f"--subdir 不能含 . 或 ..：{subdir!r}")
    return "/".join(parts) + "/" if parts else ""


def build_target(dest: str, subdir: Optional[str], filename: str) -> str:
    return dest + clean_subdir(subdir) + filename


def resolve_oss_path(dest: str, path: str) -> str:
    """oss:// 开头原样使用；否则当作相对 dest 的路径。"""
    if path.startswith("oss://"):
        return path
    return dest + path.replace("\\", "/").lstrip("/")


# ─── stat / CRC64 ────────────────────────────────────────

class ObjectInfo(NamedTuple):
    size: int
    crc64: Optional[int]


def split_oss_path(target: str) -> tuple:
    """oss://bucket/key → (bucket, key)。"""
    bucket, _, key = target[len("oss://"):].partition("/")
    return bucket, key


def parse_head(text: str) -> ObjectInfo:
    """解析 `ossutil api head-object --output-format json` 的输出。

    实测（2.4.1）格式：{"Header": {"Content-Length": ["12"], "X-Oss-Hash-Crc64ecma": ["123"], ...}}，
    JSON 后面还跟一行耗时，所以只取第一个 `{` 到最后一个 `}` 之间的内容。
    """
    try:
        body = text[text.index("{"): text.rindex("}") + 1]
        header = json.loads(body)["Header"]
        size = int(header["Content-Length"][0])
    except (ValueError, KeyError, IndexError, TypeError):
        raise OssUploadError(
            "无法从 ossutil api head-object 的输出里解析对象大小。输出原文：\n" + text.rstrip()
        )
    crc_values = header.get("X-Oss-Hash-Crc64ecma") or []
    return ObjectInfo(size=size, crc64=int(crc_values[0]) if crc_values else None)


def stat_object(target: str, profile: str) -> Optional[ObjectInfo]:
    """对象存在返回信息；确认不存在返回 None；其它情况抛错。

    用 `api head-object` 而不用 `ossutil stat`：stat 还会读对象 ACL，
    需要额外的 oss:GetObjectAcl 权限；head-object 只要 oss:GetObject。
    """
    bucket, key = split_oss_path(target)
    result = run_ossutil(
        ["api", "head-object", "--bucket", bucket, "--key", key, "--output-format", "json"],
        profile,
    )
    if result.code == 0:
        return parse_head(result.stdout)
    text = result.text
    # NoSuchBucket 也是 404，但表示 bucket 写错了，不能当成「对象不存在」。
    if (
        result.code == 2
        and "NoSuchBucket" not in text
        and ("NoSuchKey" in text or "404" in text)
    ):
        return None
    raise explain_failure(f"查询 {target}", result)


_CRC64_POLY = 0xC96C5795D7870F42  # CRC-64/ECMA-182 反射形式，与 OSS 的 crc64ecma 一致
_CRC64_TABLE: List[int] = []


def crc64_file(path: Path) -> int:
    if not _CRC64_TABLE:
        for i in range(256):
            value = i
            for _ in range(8):
                value = (value >> 1) ^ _CRC64_POLY if value & 1 else value >> 1
            _CRC64_TABLE.append(value)
    crc = 0xFFFFFFFFFFFFFFFF
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(1024 * 1024)
            if not chunk:
                break
            for byte in chunk:
                crc = _CRC64_TABLE[(crc ^ byte) & 0xFF] ^ (crc >> 8)
    return crc ^ 0xFFFFFFFFFFFFFFFF


# ─── 子命令 ──────────────────────────────────────────────


def log(message: str) -> None:
    print(message, file=sys.stderr)


def cmd_check(_args: argparse.Namespace) -> int:
    failed = False

    def report(ok: bool, name: str, reason: str) -> None:
        nonlocal failed
        if not ok:
            failed = True
        print(f"{'OK  ' if ok else 'FAIL'} {name}：{reason}")

    skipped = "前置项失败，未检查"

    exe = shutil.which("ossutil")
    report(bool(exe), "ossutil 在 PATH 上", exe or "找不到，请按 SKILL.md 安装")

    version_ok = False
    if exe:
        result = run_ossutil(["version"], None)
        match = re.search(r"(\d+)\.(\d+)\.(\d+)", result.stdout)
        if result.code == 0 and match:
            major = int(match.group(1))
            version_ok = major >= MIN_MAJOR_VERSION
            report(version_ok, "ossutil 版本", f"{match.group(0)}"
                   + ("" if version_ok else f"，需要主版本 >= {MIN_MAJOR_VERSION}"))
        else:
            report(False, "ossutil 版本", "`ossutil version` 没有输出可识别的版本号")
    else:
        report(False, "ossutil 版本", skipped)

    config: Optional[ProjectConfig] = None
    try:
        config = load_project_config()
        public = f"，public_url={config.public_url}" if config.public_url else ""
        report(True, "项目配置", f"{config.path}（profile={config.profile}，dest={config.dest}{public}）")
    except OssUploadError as exc:
        report(False, "项目配置", str(exc))

    profile_ok = False
    if config:
        profile_ok = profile_exists(config.profile)
        report(
            profile_ok,
            "profile",
            f"{ossutil_config_path()} 里有 profile {config.profile}"
            if profile_ok
            else f"{ossutil_config_path()} 里没有 profile {config.profile}。{CONFIG_HINT}",
        )
    else:
        report(False, "profile", skipped)

    if exe and version_ok and config and profile_ok:
        result = run_ossutil(["ls", config.dest, "--limited-num", "1"], config.profile)
        if result.code == 0:
            report(True, "访问 dest", f"可以列出 {config.dest}")
        else:
            report(False, "访问 dest", str(explain_failure("访问 dest", result)))
    else:
        report(False, "访问 dest", skipped)

    return 1 if failed else 0


def cmd_put(args: argparse.Namespace) -> int:
    config = load_project_config()
    find_ossutil()

    files: List[Path] = []
    names = set()
    for raw in args.files:
        path = Path(raw)
        if not path.is_file():
            raise OssUploadError(f"不是文件或不存在：{raw}")
        if path.name in names:
            raise OssUploadError(f"有两个同名文件：{path.name}，上传后会互相覆盖")
        names.add(path.name)
        files.append(path)

    targets = [build_target(config.dest, args.subdir, p.name) for p in files]

    # 先对所有文件做完存在性检查再开始上传：已存在且没加 --overwrite，一个都不传。
    existing = []
    for target in targets:
        if stat_object(target, config.profile) is not None:
            existing.append(target)
    if existing and not args.overwrite:
        listing = "\n".join(f"  {t}" for t in existing)
        raise OssUploadError(
            "下列对象已存在，本次所有文件都没有上传。确认要覆盖时加 --overwrite：\n" + listing
        )

    for path, target in zip(files, targets):
        local_size = path.stat().st_size
        local_crc = crc64_file(path)
        log(f"上传 {path} -> {target}")
        # -f：不询问；--no-progress：关掉进度条，输出才能被日志读到。
        result = run_ossutil(["cp", str(path), target, "-f", "--no-progress"], config.profile)
        if result.code != 0:
            raise explain_failure(f"上传 {path}", result)

        info = stat_object(target, config.profile)
        if info is None:
            raise OssUploadError(f"上传后查不到 {target}，请重试")
        if info.size != local_size:
            raise OssUploadError(
                f"{target} 大小不一致：本地 {local_size} 字节，OSS 上 {info.size} 字节"
            )
        if info.crc64 is not None and info.crc64 != local_crc:
            raise OssUploadError(
                f"{target} CRC64 不一致：本地 {local_crc}，OSS 上 {info.crc64}"
            )
        if info.crc64 is None:
            log(f"注意：head-object 输出里没有 CRC64，{target} 只核对了大小")

    # 配了 public_url 时，每个对象输出两行：oss 路径、验证过的公开下载链接。
    for path, target in zip(files, targets):
        print(target)
        if config.public_url:
            url = public_url_for(config, target)
            verify_public_url(url, path.stat().st_size)
            print(url)
    return 0


def cmd_presign(args: argparse.Namespace) -> int:
    config = load_project_config()
    target = resolve_oss_path(config.dest, args.path)
    result = run_ossutil(["presign", target, "--expires-duration", args.expires], config.profile)
    if result.code != 0:
        raise explain_failure("生成签名链接", result)
    for line in result.stdout.splitlines():
        line = line.strip()
        if line.startswith(("http://", "https://")):
            print(line)
            return 0
    raise OssUploadError("ossutil presign 成功但输出里没有 URL。输出原文：\n" + result.stdout)


# ─── 入口 ────────────────────────────────────────────────


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="把本地文件上传到阿里云 OSS")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("check", help="检查 ossutil、项目配置、profile、dest").set_defaults(func=cmd_check)

    put = sub.add_parser("put", help="上传文件")
    put.add_argument("files", nargs="+", help="本地文件")
    put.add_argument("--subdir", help="dest 下的子目录，例如 v3.2.1")
    put.add_argument("--overwrite", action="store_true", help="允许覆盖已存在的同名对象")
    put.set_defaults(func=cmd_put)

    presign = sub.add_parser("presign", help="生成签名链接")
    presign.add_argument("path", help="oss:// 完整路径，或相对 dest 的路径")
    presign.add_argument("--expires", default="7d", help="有效期，默认 7d（最长 7d）")
    presign.set_defaults(func=cmd_presign)
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except OssUploadError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
