"""oss_upload.py 的测试。用一个假的 ossutil（Python 脚本）代替真实命令。

假 ossutil 的行为由 FAKE_OSSUTIL_RULES 指向的 JSON 文件决定：
  [{"cmd": "api", "contains": "a.zip", "seq": [{"rc": 2, "out": "..."}, ...]}, ...]
按顺序找第一条 cmd 相等、且（若有 contains）参数里含该子串的规则；
规则有 seq 时每次调用消耗一项，没有 seq 时用规则自身的 rc/out/err。
没有匹配规则时返回 0 和空输出。每次调用的参数追加写进 FAKE_OSSUTIL_LOG。
"""

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "scripts" / "oss_upload.py"

FAKE_OSSUTIL = '''#!{python}
import json, os, sys
args = sys.argv[1:]
with open(os.environ["FAKE_OSSUTIL_LOG"], "a", encoding="utf-8") as f:
    f.write(json.dumps(args) + "\\n")
rules_path = os.environ["FAKE_OSSUTIL_RULES"]
with open(rules_path, encoding="utf-8") as f:
    rules = json.load(f)
joined = " ".join(args)
resp = {{"rc": 0, "out": "", "err": ""}}
for rule in rules:
    if rule["cmd"] != args[0]:
        continue
    if "contains" in rule and rule["contains"] not in joined:
        continue
    if "seq" in rule:
        if rule["seq"]:
            resp = rule["seq"].pop(0)
            with open(rules_path, "w", encoding="utf-8") as f:
                json.dump(rules, f)
    else:
        resp = rule
    break
sys.stdout.write(resp.get("out", ""))
sys.stderr.write(resp.get("err", ""))
sys.exit(resp.get("rc", 0))
'''

NOT_FOUND = {
    "rc": 2,
    "err": "Error: operation error HeadObject: Error returned by Service.\n"
    "Http Status Code: 404.\nError Code: NoSuchKey.\n",
}
NO_BUCKET = {
    "rc": 2,
    "err": "Http Status Code: 404.\nError Code: NoSuchBucket.\n",
}


def stat_ok(size, crc=None):
    """模拟 `ossutil api head-object --output-format json` 的成功输出（按 2.4.1 实测格式）。"""
    header = {"Content-Length": [str(size)], "Content-Type": ["application/octet-stream"]}
    if crc is not None:
        header["X-Oss-Hash-Crc64ecma"] = [str(crc)]
    out = json.dumps({"Header": header}, indent=2) + "\n\n0.091417(s) elapsed\n"
    return {"rc": 0, "out": out}


@unittest.skipIf(sys.platform == "win32", "假 ossutil 用 shebang，Windows 上不跑")
class OssUploadTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        root = Path(self._tmp.name).resolve()
        self.bin = root / "bin"
        self.bin.mkdir()
        self.repo = root / "repo"
        (self.repo / "sub" / "deeper").mkdir(parents=True)
        self.log = root / "calls.log"
        self.rules = root / "rules.json"
        self.ossutil_config = root / "ossutilconfig"
        fake = self.bin / "ossutil"
        fake.write_text(FAKE_OSSUTIL.format(python=sys.executable), encoding="utf-8")
        fake.chmod(0o755)
        self.set_rules([])
        self.write_project("myproject", "oss://bkt/firmware/myproject/")
        self.ossutil_config.write_text(
            "[default]\nregion = cn-hangzhou\n\n[profile myproject]\n"
            "accessKeyID = SECRET_ID_SHOULD_NOT_APPEAR\naccessKeySecret = SECRET_VALUE\n",
            encoding="utf-8",
        )

    # --- 辅助 ---

    def set_rules(self, rules):
        self.rules.write_text(json.dumps(rules), encoding="utf-8")

    def write_project(self, profile, dest, public_url=None):
        text = f"[oss-upload]\nprofile = {profile}\ndest = {dest}\n"
        if public_url:
            text += f"public_url = {public_url}\n"
        (self.repo / ".oss-upload.ini").write_text(text, encoding="utf-8")

    def start_http(self, length):
        """本机 HTTP 服务：任何 HEAD 都返回 200 和指定的 Content-Length，记录请求路径。"""
        seen = self.http_paths = []

        class Handler(http.server.BaseHTTPRequestHandler):
            def do_HEAD(self):
                seen.append(self.path)
                self.send_response(200)
                self.send_header("Content-Length", str(length))
                self.end_headers()

            def log_message(self, *args):
                pass

        server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return f"http://127.0.0.1:{server.server_address[1]}"

    def make_file(self, name, content=b"hello\n"):
        path = self.repo / name
        path.write_bytes(content)
        return path

    def run_script(self, *args, cwd=None):
        env = dict(os.environ)
        env["PATH"] = str(self.bin) + os.pathsep + env.get("PATH", "")
        env["FAKE_OSSUTIL_LOG"] = str(self.log)
        env["FAKE_OSSUTIL_RULES"] = str(self.rules)
        env["OSSUTIL_CONFIG_FILE"] = str(self.ossutil_config)
        # 测试里的公开链接指向本机服务，不能走代理。
        env["NO_PROXY"] = env["no_proxy"] = "127.0.0.1,localhost"
        return subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            cwd=cwd or self.repo,
            env=env,
            capture_output=True,
            text=True,
        )

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def calls_of(self, cmd):
        return [c for c in self.calls() if c[0] == cmd]

    # --- 公开链接 ---

    def test_public_url_printed_after_verify(self):
        base = self.start_http(6)
        self.write_project("myproject", "oss://bkt/firmware/myproject/", base + "/myproject")
        f = self.make_file("a.bin")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]}])
        r = self.run_script("put", str(f))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(
            r.stdout.splitlines(),
            ["oss://bkt/firmware/myproject/a.bin", base + "/myproject/a.bin"],
        )
        self.assertEqual(self.http_paths, ["/myproject/a.bin"])

    def test_public_url_size_mismatch_fails(self):
        base = self.start_http(999)
        self.write_project("myproject", "oss://bkt/firmware/myproject/", base + "/myproject/")
        f = self.make_file("a.bin")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]}])
        r = self.run_script("put", str(f))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("公开链接的大小是 999", r.stderr)

    def test_public_url_must_be_http(self):
        self.write_project("myproject", "oss://bkt/x/", "ftp://example/x/")
        f = self.make_file("a.bin")
        r = self.run_script("put", str(f))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("public_url", r.stderr)
        self.assertEqual(self.calls(), [])

    # --- 目标路径 ---

    def test_target_joins_dest_subdir_and_filename(self):
        f = self.make_file("a.zip")
        self.set_rules([
            {"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]},
        ])
        r = self.run_script("put", str(f), "--subdir", "v3.2.1")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "oss://bkt/firmware/myproject/v3.2.1/a.zip")
        cp = self.calls_of("cp")[0]
        self.assertEqual(cp[2], "oss://bkt/firmware/myproject/v3.2.1/a.zip")
        self.assertIn("-f", cp)
        self.assertIn("--no-progress", cp)

    def test_dest_without_trailing_slash_gets_one(self):
        self.write_project("myproject", "oss://bkt/firmware/myproject")
        f = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]}])
        r = self.run_script("put", str(f))
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "oss://bkt/firmware/myproject/a.zip")

    def test_subdir_slashes_are_normalized(self):
        f = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]}])
        r = self.run_script("put", str(f), "--subdir", "/v1/x/")
        self.assertEqual(r.stdout.strip(), "oss://bkt/firmware/myproject/v1/x/a.zip")

    def test_project_config_found_from_subdirectory(self):
        f = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]}])
        r = self.run_script("put", str(f), cwd=self.repo / "sub" / "deeper")
        self.assertEqual(r.returncode, 0, r.stderr)

    def test_dest_must_start_with_oss(self):
        self.write_project("myproject", "https://bkt/x/")
        f = self.make_file("a.zip")
        r = self.run_script("put", str(f))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("oss://", r.stderr)
        self.assertEqual(self.calls(), [])

    # --- 已存在 / 覆盖 ---

    def test_existing_object_rejected_and_nothing_uploaded(self):
        a = self.make_file("a.zip")
        b = self.make_file("b.zip")
        # a 不存在，b 已存在：两个文件都不能上传。
        self.set_rules([
            {"cmd": "api", "contains": "a.zip", "seq": [NOT_FOUND]},
            {"cmd": "api", "contains": "b.zip", "seq": [stat_ok(6)]},
        ])
        r = self.run_script("put", str(a), str(b))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("b.zip", r.stderr)
        self.assertIn("--overwrite", r.stderr)
        self.assertEqual(self.calls_of("cp"), [])

    def test_overwrite_uploads_existing(self):
        a = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [stat_ok(99), stat_ok(6)]}])
        r = self.run_script("put", str(a), "--overwrite")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(len(self.calls_of("cp")), 1)

    def test_nosuchbucket_is_error_not_missing(self):
        a = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NO_BUCKET]}])
        r = self.run_script("put", str(a))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("NoSuchBucket", r.stderr)
        self.assertEqual(self.calls_of("cp"), [])

    def test_stat_other_error_stops(self):
        a = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [{"rc": 3, "err": "dial tcp: timeout"}]}])
        r = self.run_script("put", str(a))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("dial tcp: timeout", r.stderr)
        self.assertEqual(self.calls_of("cp"), [])

    # --- 核对 ---

    def test_size_mismatch_reported(self):
        a = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(5)]}])
        r = self.run_script("put", str(a))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("大小不一致", r.stderr)
        self.assertEqual(r.stdout, "")

    def test_crc64_mismatch_reported(self):
        a = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6, 12345)]}])
        r = self.run_script("put", str(a))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("CRC64 不一致", r.stderr)

    def test_crc64_match_passes(self):
        # `ossutil hash crc64` 对 "hello\n" 的实测值，同时校验纯 Python 实现。
        a = self.make_file("a.zip")
        self.set_rules([{"cmd": "api", "seq": [NOT_FOUND, stat_ok(6, 16212385353172476069)]}])
        r = self.run_script("put", str(a))
        self.assertEqual(r.returncode, 0, r.stderr)

    # --- 退出码 ---

    def test_cp_exit_codes_are_translated(self):
        a = self.make_file("a.zip")
        cases = {
            1: "参数错误",
            2: "服务端",
            3: "SDK",
            4: "部分失败",
            5: "中断",
            9: "未知退出码",
        }
        for code, word in cases.items():
            with self.subTest(code=code):
                self.set_rules([
                    {"cmd": "api", "seq": [NOT_FOUND]},
                    {"cmd": "cp", "rc": code, "err": f"RAW-ERR-{code}\n"},
                ])
                r = self.run_script("put", str(a))
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(f"退出码 {code}", r.stderr)
                self.assertIn(word, r.stderr)
                self.assertIn(f"RAW-ERR-{code}", r.stderr)  # 原样转发

    # --- presign ---

    def test_presign_prints_only_url(self):
        url = "https://bkt.oss-cn-hangzhou.aliyuncs.com/firmware/myproject/a.zip?x-oss-signature=abc"
        self.set_rules([{"cmd": "presign", "rc": 0, "out": url + "\n\n0.001(s) elapsed\n"}])
        r = self.run_script("presign", "a.zip", "--expires", "3d")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), url)
        call = self.calls_of("presign")[0]
        self.assertEqual(call[1], "oss://bkt/firmware/myproject/a.zip")
        self.assertEqual(call[call.index("--expires-duration") + 1], "3d")

    def test_presign_accepts_full_oss_path(self):
        self.set_rules([{"cmd": "presign", "rc": 0, "out": "https://x/y\n"}])
        r = self.run_script("presign", "oss://other/k.zip")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(self.calls_of("presign")[0][1], "oss://other/k.zip")

    # --- 缺配置 ---

    def test_missing_project_config(self):
        (self.repo / ".oss-upload.ini").unlink()
        f = self.make_file("a.zip")
        r = self.run_script("put", str(f))
        self.assertNotEqual(r.returncode, 0)
        self.assertIn(".oss-upload.ini", r.stderr)
        self.assertEqual(self.calls(), [])

    def test_check_fails_when_profile_missing(self):
        self.write_project("nope", "oss://bkt/x/")
        self.set_rules([{"cmd": "version", "rc": 0, "out": "2.4.1\n"}])
        r = self.run_script("check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FAIL profile", r.stdout)
        self.assertIn("ossutil config --profile", r.stdout)
        self.assertEqual(self.calls_of("ls"), [])

    def test_check_all_ok(self):
        self.set_rules([
            {"cmd": "version", "rc": 0, "out": "2.4.1\n"},
            {"cmd": "ls", "rc": 0, "out": "Object Number is: 0\n"},
        ])
        r = self.run_script("check")
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual(r.stdout.count("OK  "), 5)
        ls = self.calls_of("ls")[0]
        self.assertEqual(ls[1], "oss://bkt/firmware/myproject/")
        self.assertEqual(ls[ls.index("--limited-num") + 1], "1")

    def test_check_rejects_old_major_version(self):
        self.set_rules([{"cmd": "version", "rc": 0, "out": "1.7.19\n"}])
        r = self.run_script("check")
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FAIL ossutil 版本", r.stdout)

    def test_check_reports_missing_ossutil(self):
        env = dict(os.environ)
        env["PATH"] = str(self.repo)  # 没有 ossutil 的目录
        env["OSSUTIL_CONFIG_FILE"] = str(self.ossutil_config)
        r = subprocess.run(
            [sys.executable, str(SCRIPT), "check"],
            cwd=self.repo, env=env, capture_output=True, text=True,
        )
        self.assertNotEqual(r.returncode, 0)
        self.assertIn("FAIL ossutil 在 PATH 上", r.stdout)

    def test_check_never_prints_config_file_content(self):
        self.set_rules([
            {"cmd": "version", "rc": 0, "out": "2.4.1\n"},
            {"cmd": "ls", "rc": 0},
        ])
        r = self.run_script("check")
        self.assertNotIn("SECRET_ID_SHOULD_NOT_APPEAR", r.stdout + r.stderr)
        self.assertNotIn("SECRET_VALUE", r.stdout + r.stderr)

    # --- 命令行安全 ---

    def test_profile_always_passed_and_secrets_never(self):
        a = self.make_file("a.zip")
        self.set_rules([
            {"cmd": "version", "rc": 0, "out": "2.4.1\n"},
            {"cmd": "api", "seq": [NOT_FOUND, stat_ok(6)]},
            {"cmd": "presign", "rc": 0, "out": "https://x/y\n"},
        ])
        self.run_script("check")
        self.run_script("put", str(a))
        self.run_script("presign", "a.zip")
        calls = self.calls()
        self.assertGreaterEqual(len(calls), 5)
        for call in calls:
            with self.subTest(call=call):
                self.assertNotIn("-i", call)
                self.assertNotIn("-k", call)
                self.assertNotIn("--access-key-id", call)
                self.assertNotIn("--access-key-secret", call)
                if call[0] != "version":
                    self.assertEqual(call[call.index("--profile") + 1], "myproject")


if __name__ == "__main__":
    unittest.main()
