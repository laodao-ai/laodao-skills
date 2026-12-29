import importlib.util
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "scripts" / "upgrade.py"
SPEC = importlib.util.spec_from_file_location("laodao_upgrade", SCRIPT)
upgrade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upgrade)


PUBLIC = "https://github.com/laodao-ai/laodao-skills.git"
DEV = "https://github.com/laodao-ai/laodao-skills-dev.git"
READ_ORIGIN = ("git", "config", "--get", "--default", "", "remote.origin.url")


class Result:
    def __init__(self, stdout="", returncode=0):
        self.stdout = stdout
        self.returncode = returncode


class FakeRunner:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, command, cwd, capture=False, check=True):
        key = tuple(command)
        self.calls.append((key, Path(cwd), capture, check))
        response = self.responses.get(key, Result())
        if check and response.returncode != 0:
            raise upgrade.CommandError(command, response.returncode)
        return response


def make_checkout(path):
    """在 path 建一个能被认出的 laodao-skills checkout。"""
    (path / ".git").mkdir(parents=True)
    (path / "setup.sh").write_text("#!/usr/bin/env bash\n", encoding="utf-8")
    (path / "laodao-upgrade").mkdir()
    (path / "laodao-upgrade" / "SKILL.md").write_text("x\n", encoding="utf-8")
    return path


class FindRepoTests(unittest.TestCase):
    def test_finds_canonical_dot_skills_checkout(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            repo = make_checkout(home / ".skills" / "laodao-skills")

            found = upgrade.find_repo(home=home)

            self.assertEqual(found, repo.resolve())

    def test_explicit_other_project_is_refused(self):
        with tempfile.TemporaryDirectory() as raw:
            other = make_checkout(Path(raw) / "other")
            shutil.rmtree(other / "laodao-upgrade")

            with self.assertRaisesRegex(upgrade.UpgradeError, "不是有效的 laodao-skills 仓库"):
                upgrade.find_repo(explicit_repo=other, home=Path(raw))

            runner = FakeRunner({})
            with self.assertRaisesRegex(upgrade.UpgradeError, "不是有效的 laodao-skills 仓库"):
                upgrade.upgrade_repo(other, runner=runner, bash_path="bash")
            self.assertEqual(runner.calls, [])

    def test_explicit_path_must_be_a_checkout(self):
        with tempfile.TemporaryDirectory() as raw:
            invalid = Path(raw) / "not-a-repo"
            invalid.mkdir()

            with self.assertRaisesRegex(upgrade.UpgradeError, "不是有效的 laodao-skills 仓库"):
                upgrade.find_repo(explicit_repo=invalid, home=Path(raw))


class UpgradeRepoTests(unittest.TestCase):
    def make_repo(self, root):
        return make_checkout(Path(root) / "laodao-skills")

    def test_wrong_origin_stops_before_any_other_command(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = self.make_repo(raw)
            for origin in (DEV, "https://github.com/someone/other.git", ""):
                with self.subTest(origin):
                    runner = FakeRunner({READ_ORIGIN: Result(origin + "\n")})

                    with self.assertRaisesRegex(upgrade.UpgradeError, "laodao-ai/laodao-skills"):
                        upgrade.upgrade_repo(repo, runner=runner, bash_path="bash")

                    self.assertEqual([call[0] for call in runner.calls], [READ_ORIGIN])

    def test_dirty_worktree_stops_before_network_or_setup(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = self.make_repo(raw)
            runner = FakeRunner({
                READ_ORIGIN: Result(PUBLIC + "\n"),
                ("git", "status", "--porcelain"): Result(" M README.md\n"),
            })

            with self.assertRaisesRegex(upgrade.UpgradeError, "未提交改动"):
                upgrade.upgrade_repo(repo, runner=runner, bash_path="bash")

            self.assertEqual(
                [call[0] for call in runner.calls],
                [READ_ORIGIN, ("git", "status", "--porcelain")],
            )

    def test_fast_forwards_then_configures_both_clients(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = self.make_repo(raw)
            runner = FakeRunner({
                READ_ORIGIN: Result(PUBLIC + "\n"),
                ("git", "status", "--porcelain"): Result(""),
                ("git", "branch", "--show-current"): Result("main\n"),
                ("git", "rev-parse", "HEAD"): Result("old\n"),
                ("git", "rev-parse", "origin/main"): Result("new\n"),
                ("git", "merge-base", "--is-ancestor", "HEAD", "origin/main"): Result(returncode=0),
            })

            result = upgrade.upgrade_repo(repo, runner=runner, bash_path="bash")

            commands = [call[0] for call in runner.calls]
            self.assertIn(("git", "fetch", "origin", "main", "--tags"), commands)
            self.assertIn(("git", "merge", "--ff-only", "origin/main"), commands)
            self.assertEqual(commands[-1], ("bash", str((repo / "setup.sh").resolve())))
            self.assertEqual(result.before, "old")
            self.assertEqual(result.after, "new")
            self.assertTrue(result.updated)

    def test_fetch_failure_explains_tag_conflict(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = self.make_repo(raw)
            fetch = ("git", "fetch", "origin", "main", "--tags")
            runner = FakeRunner({
                READ_ORIGIN: Result(PUBLIC + "\n"),
                ("git", "branch", "--show-current"): Result("main\n"),
                fetch: Result(returncode=1),
            })

            with self.assertRaisesRegex(upgrade.UpgradeError, "would clobber existing tag") as caught:
                upgrade.upgrade_repo(repo, runner=runner, bash_path="bash")

            self.assertIn("tag -d", str(caught.exception))
            self.assertEqual(runner.calls[-1][0], fetch)

    def test_diverged_history_stops_before_setup(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = self.make_repo(raw)
            runner = FakeRunner({
                READ_ORIGIN: Result(PUBLIC + "\n"),
                ("git", "status", "--porcelain"): Result(""),
                ("git", "branch", "--show-current"): Result("main\n"),
                ("git", "rev-parse", "HEAD"): Result("local\n"),
                ("git", "rev-parse", "origin/main"): Result("remote\n"),
                ("git", "merge-base", "--is-ancestor", "HEAD", "origin/main"): Result(returncode=1),
            })

            with self.assertRaisesRegex(upgrade.UpgradeError, "无法快进"):
                upgrade.upgrade_repo(repo, runner=runner, bash_path="bash")

            self.assertNotIn(
                ("bash", str((repo / "setup.sh").resolve())),
                [call[0] for call in runner.calls],
            )


class EndToEndTests(unittest.TestCase):
    """真 git、临时 HOME、假 setup.sh。远端地址由 insteadOf 改写到本地裸仓，不联网。"""

    def setUp(self):
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.home = self.root / "user"
        self.home.mkdir()
        self.fixed = self.home / ".skills" / "laodao-skills"
        self.elsewhere = self.root / "elsewhere" / "checkout"
        self.setup_log = self.home / "setup.log"
        self.origins = []

        self.bare = self.root / "public.git"
        self.source = self.root / "source"
        self.git(self.root, "init", "-q", "--bare", str(self.bare))
        # 裸仓 HEAD 默认指向 init.defaultBranch（可能是 master），clone 会检出空分支
        self.git(self.bare, "symbolic-ref", "HEAD", "refs/heads/main")
        self.git(self.root, "init", "-q", "-b", "main", str(self.source))
        # 假 setup.sh 只记下自己在哪个仓里被执行
        (self.source / "setup.sh").write_text(
            '#!/usr/bin/env bash\n(cd "$(dirname "$0")" && pwd -P) >> "$HOME/setup.log"\n',
            encoding="utf-8",
        )
        skill = self.source / "laodao-upgrade"
        (skill / "scripts").mkdir(parents=True)
        (skill / "SKILL.md").write_text("x\n", encoding="utf-8")
        shutil.copy(SCRIPT, skill / "scripts" / "upgrade.py")
        self.release("v2.0.0")

    def env(self):
        env = {key: value for key, value in os.environ.items() if not key.startswith("GIT_")}
        env.pop("XDG_CONFIG_HOME", None)
        env.update(
            HOME=str(self.home),
            USERPROFILE=str(self.home),
            GIT_CONFIG_NOSYSTEM="1",
            GIT_AUTHOR_NAME="Test",
            GIT_AUTHOR_EMAIL="test@example.com",
            GIT_COMMITTER_NAME="Test",
            GIT_COMMITTER_EMAIL="test@example.com",
            GIT_CONFIG_COUNT=str(len(self.origins)),
        )
        # 被拒的地址也改写过去：脚本真去 fetch 的话会成功，测试才抓得到
        for index, origin in enumerate(self.origins):
            env[f"GIT_CONFIG_KEY_{index}"] = f"url.{self.bare}.insteadOf"
            env[f"GIT_CONFIG_VALUE_{index}"] = origin
        return env

    def git(self, cwd, *args):
        done = subprocess.run(
            ["git", *args], cwd=str(cwd), env=self.env(), check=True, capture_output=True, text=True
        )
        return done.stdout.strip()

    def release(self, tag):
        (self.source / "version.txt").write_text(tag + "\n", encoding="utf-8")
        self.git(self.source, "add", "-A")
        self.git(self.source, "commit", "-q", "-m", tag)
        self.git(self.source, "tag", "-a", tag, "-m", tag)
        self.git(self.source, "push", "-q", str(self.bare), "main", f"refs/tags/{tag}")

    def clone(self, path, origin=PUBLIC):
        self.git(self.root, "clone", "-q", str(self.bare), str(path))
        self.set_origin(path, origin)
        return path

    def set_origin(self, path, origin):
        self.git(path, "config", "remote.origin.url", origin)
        self.origins.append(origin)

    def run_script(self, checkout, *args, cwd=None):
        script = checkout / "laodao-upgrade" / "scripts" / "upgrade.py"
        return subprocess.run(
            [sys.executable, "-B", str(script), *map(str, args)],
            cwd=str(cwd or self.root),
            env=self.env(),
            capture_output=True,
            text=True,
            encoding="utf-8",
        )

    def setup_runs(self):
        return self.setup_log.read_text(encoding="utf-8").splitlines() if self.setup_log.exists() else []

    def assert_upgraded(self, done, repo):
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f"源码仓库：{repo}", done.stdout)
        self.assertEqual(self.setup_runs(), [str(repo)])
        self.assertEqual(self.git(repo, "rev-parse", "HEAD"), self.git(self.source, "rev-parse", "HEAD"))

    def assert_refused(self, done, *repos):
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual(self.setup_runs(), [])
        for repo in repos:
            self.assertFalse((repo / ".git" / "FETCH_HEAD").exists(), f"{repo} 被 fetch 过")
        self.assertNotRegex(done.stdout + done.stderr, r"删|\brm\b")

    # ── 选哪个仓 ──

    def test_fast_forwards_and_brings_new_release_tag(self):
        self.clone(self.fixed)
        self.release("v2.0.1")

        done = self.run_script(self.fixed)

        self.assert_upgraded(done, self.fixed)
        self.assertIn("已更新（v2.0.1）", done.stdout)

    def test_fixed_directory_comes_before_the_scripts_own_checkout(self):
        self.clone(self.fixed)
        self.clone(self.elsewhere)

        self.assert_upgraded(self.run_script(self.elsewhere), self.fixed)

    @unittest.skipIf(os.name == "nt", "Windows 上 setup.sh 用拷贝，没有软链")
    def test_uses_the_scripts_own_checkout_through_the_installed_link(self):
        self.clone(self.elsewhere)
        installed = self.home / ".claude" / "skills"
        installed.mkdir(parents=True)
        (installed / "laodao-upgrade").symlink_to(self.elsewhere / "laodao-upgrade")

        self.assert_upgraded(self.run_script(installed), self.elsewhere)

    def test_fixed_directory_without_own_skill_is_skipped(self):
        self.clone(self.fixed)
        shutil.rmtree(self.fixed / "laodao-upgrade")
        self.clone(self.elsewhere)

        self.assert_upgraded(self.run_script(self.elsewhere), self.elsewhere)

    def test_current_directory_is_never_a_candidate(self):
        self.clone(self.fixed)
        dev = self.clone(self.root / "dev", DEV)
        other = self.clone(self.root / "other", "https://github.com/someone/other.git")
        shutil.rmtree(other / "laodao-upgrade")
        for cwd in (dev, dev / "laodao-upgrade", other):
            with self.subTest(cwd=cwd):
                self.setup_log.unlink(missing_ok=True)

                self.assert_upgraded(self.run_script(self.fixed, cwd=cwd), self.fixed)

                self.assertFalse((cwd / ".git" / "FETCH_HEAD").exists())

    def test_old_readme_location_is_found_when_the_skill_was_copied(self):
        """Windows 上装的是拷贝，从脚本位置推不出仓库。README 写明旧位置不用搬。"""
        old = self.clone(self.home / ".claude" / "skills" / "laodao-skills")
        shutil.copytree(old / "laodao-upgrade", self.home / ".claude" / "skills" / "laodao-upgrade")

        self.assert_upgraded(self.run_script(self.home / ".claude" / "skills"), old)

    def test_nothing_found_tells_how_to_install(self):
        copied = self.root / "copied"
        shutil.copytree(self.source / "laodao-upgrade", copied / "laodao-upgrade")
        # 站在一个合格的公开仓里也不用它
        cwd = self.clone(self.root / "cwd")

        done = self.run_script(copied, cwd=cwd)

        self.assert_refused(done, cwd)
        self.assertIn("--repo", done.stderr)
        self.assertIn(f"git clone {PUBLIC} ~/.skills/laodao-skills", done.stderr)

    # ── 核对远端 ──

    def test_refuses_any_origin_but_the_public_repo(self):
        self.clone(self.fixed)
        self.release("v2.0.1")
        for origin in (
            DEV,
            "git@github.com:laodao-ai/laodao-skills-dev.git",
            "https://github.com/laodao-ai/laodao-skills-dev/",
            "https://github.com/someone/other.git",
            "https://github.com/not-laodao-ai/laodao-skills.git",
            "https://github.com/laodao-ai/laodao-skills.git/more",
        ):
            with self.subTest(origin):
                self.set_origin(self.fixed, origin)

                done = self.run_script(self.fixed)

                self.assert_refused(done, self.fixed)
                self.assertIn(origin, done.stderr)
                self.assertEqual("这是开发仓" in done.stderr, "laodao-skills-dev" in origin)
                self.assertIn("移到别处", done.stderr)
                self.assertIn(f"git clone {PUBLIC} ~/.skills/laodao-skills", done.stderr)

    def test_refuses_a_checkout_without_origin(self):
        self.clone(self.fixed)
        self.git(self.fixed, "remote", "remove", "origin")

        done = self.run_script(self.fixed)

        self.assert_refused(done, self.fixed)
        self.assertIn("没有 origin", done.stderr)

    def test_refusal_does_not_fall_back_to_the_next_candidate(self):
        self.clone(self.fixed, DEV)
        self.clone(self.elsewhere)

        self.assert_refused(self.run_script(self.elsewhere), self.fixed, self.elsewhere)

    def test_explicit_dev_repo_is_refused(self):
        self.clone(self.fixed)
        dev = self.clone(self.root / "dev", DEV)

        done = self.run_script(self.fixed, "--repo", dev)

        self.assert_refused(done, dev, self.fixed)
        self.assertIn("这是开发仓", done.stderr)
        self.assertNotIn("移到别处", done.stderr)

    def test_accepts_every_form_of_the_public_address(self):
        self.clone(self.fixed)
        for base in ("https://github.com/laodao-ai/laodao-skills", "git@github.com:laodao-ai/laodao-skills"):
            for tail in ("", ".git", "/", ".git/"):
                with self.subTest(base + tail):
                    self.setup_log.unlink(missing_ok=True)
                    self.set_origin(self.fixed, base + tail)

                    self.assert_upgraded(self.run_script(self.fixed), self.fixed)

    def test_refusal_hides_credentials_in_the_address(self):
        self.clone(self.fixed, "https://user:FAKE@github.com/someone/other.git")

        done = self.run_script(self.fixed)

        self.assert_refused(done, self.fixed)
        self.assertNotIn("FAKE", done.stdout + done.stderr)


class ReadVersionTests(unittest.TestCase):
    def _run_git(self, repo, *args):
        subprocess.run(
            ["git", "-C", str(repo), *args],
            check=True,
            capture_output=True,
            text=True,
        )

    def test_tag_form_has_no_vv(self):
        with tempfile.TemporaryDirectory() as raw:
            repo = Path(raw)
            self._run_git(repo, "init", "-q")
            self._run_git(repo, "config", "user.email", "test@example.com")
            self._run_git(repo, "config", "user.name", "Test")
            (repo / "f.txt").write_text("x", encoding="utf-8")
            self._run_git(repo, "add", "f.txt")
            self._run_git(repo, "commit", "-q", "-m", "init")
            self._run_git(repo, "tag", "v2.0.0")

            version = upgrade._read_version(repo)

            self.assertEqual(version, "v2.0.0")
            self.assertNotIn("vv", version)

    def test_describe_failure_returns_unknown(self):
        with tempfile.TemporaryDirectory() as raw:
            # Not a git repository at all → `git describe` exits non-zero.
            repo = Path(raw)

            version = upgrade._read_version(repo)

            self.assertEqual(version, "unknown")

    def test_git_not_on_path_returns_unknown(self):
        original_run = upgrade.subprocess.run

        def fake_run(*args, **kwargs):
            raise OSError(2, "No such file or directory: git")

        upgrade.subprocess.run = fake_run
        try:
            version = upgrade._read_version(Path("/does/not/matter"))
        finally:
            upgrade.subprocess.run = original_run

        self.assertEqual(version, "unknown")


class CwdGuardTests(unittest.TestCase):
    def test_detects_cwd_under_claude_skills(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            skill = home / ".claude" / "skills" / "laodao-upgrade" / "scripts"
            skill.mkdir(parents=True)

            locked = upgrade._cwd_under_skill_install_roots(cwd=skill, home=home)

            self.assertEqual(locked, (home / ".claude" / "skills").resolve())

    def test_detects_cwd_under_agents_skills(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            skill = home / ".agents" / "skills" / "laodao-upgrade"
            skill.mkdir(parents=True)

            locked = upgrade._cwd_under_skill_install_roots(cwd=skill, home=home)

            self.assertEqual(locked, (home / ".agents" / "skills").resolve())

    def test_allows_cwd_outside_install_roots(self):
        with tempfile.TemporaryDirectory() as raw:
            home = Path(raw)
            elsewhere = home / "work"
            elsewhere.mkdir()

            self.assertIsNone(
                upgrade._cwd_under_skill_install_roots(cwd=elsewhere, home=home)
            )


if __name__ == "__main__":
    unittest.main()
