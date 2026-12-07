import datetime
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import textwrap
import unittest

SKILL = Path(__file__).resolve().parents[1]
SCRIPT = SKILL / "scripts/new_repo.py"
ACCOUNT_ID = 4242
NOREPLY = "@".join((f"{ACCOUNT_ID}+test-user", "users.noreply.github.com"))

FAKE_GH = textwrap.dedent("""\
    import json, os, subprocess, sys
    args = sys.argv[1:]
    stdin = sys.stdin.read() if "--input" in args else None
    with open(os.environ["FAKE_GH_LOG"], "a") as log:
        log.write(json.dumps({"args": args, "stdin": stdin}) + "\\n")
    joined = " ".join(args)
    def fail(message, code=1):
        sys.stderr.write(message + "\\n")
        sys.exit(code)
    if os.environ.get("FAKE_GH_LOGGED_OUT"):
        fail("To get started with GitHub CLI, please run:  gh auth login", 4)
    if os.environ.get("FAKE_GH_FAIL") and os.environ["FAKE_GH_FAIL"] in joined:
        fail("gh: Server Error (HTTP 500)")
    if args == ["api", "user"]:
        print(json.dumps({"login": "test-user", "id": %d}))
    elif args[:1] == ["api"] and len(args) == 2 and args[1].startswith("licenses/"):
        if args[1] != "licenses/mit":
            fail("gh: Not Found (HTTP 404)")
        print(json.dumps({"key": "mit", "spdx_id": "MIT",
                          "body": "MIT License\\n\\nCopyright (c) [year] [fullname]\\n"}))
    elif args[:1] == ["api"] and len(args) == 2 and args[1].startswith("repos/"):
        if args[1][len("repos/"):] in os.environ.get("FAKE_GH_EXISTS", "").split():
            print("{}")
        else:
            fail("gh: Not Found (HTTP 404)")
    elif args[:2] == ["repo", "create"]:
        source = next(a.split("=", 1)[1] for a in args if a.startswith("--source="))
        subprocess.run(["git", "-C", source, "remote", "add", "origin", os.environ["FAKE_GH_REMOTE"]], check=True)
        print("https://github.com/" + args[2])
    elif args[:3] == ["api", "--method", "PATCH"]:
        print("{}")
    elif args[:3] == ["api", "--method", "POST"] and args[3].endswith("/rulesets"):
        print("{}")
    else:
        fail("stand-in gh: unexpected call " + joined)
""" % ACCOUNT_ID)


class NewRepoTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="new-github-repo-test-")
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.home = self.base / "home"
        self.home.mkdir()
        self.projects = self.home / "projects"
        self.projects.mkdir()
        (self.home / ".gitconfig").write_text("[user]\n\tname = Test Person\n\temail = test@example.invalid\n")
        bindir = self.base / "bin"
        bindir.mkdir()
        gh = bindir / "gh"
        gh.write_text(f"#!{sys.executable}\n" + FAKE_GH)
        gh.chmod(0o755)
        self.log = self.base / "gh.log"
        self.remote = self.base / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        self.env = {
            "HOME": str(self.home),
            "XDG_CONFIG_HOME": str(self.home / ".config"),
            "PATH": f"{bindir}{os.pathsep}{os.environ['PATH']}",
            "GIT_CONFIG_NOSYSTEM": "1",
            "FAKE_GH_LOG": str(self.log),
            "FAKE_GH_REMOTE": str(self.remote),
        }

    def run_script(self, *args, **extra):
        env = dict(self.env, **extra)
        if args and args[0] == "prepare":
            args = ("prepare", "--into", str(self.projects), *args[1:])
        return subprocess.run([sys.executable, str(SCRIPT), *args], env=env, capture_output=True, text=True)

    def calls(self):
        if not self.log.exists():
            return []
        return [json.loads(line) for line in self.log.read_text().splitlines()]

    def call_args(self):
        return [c["args"] for c in self.calls()]

    def folder(self, name):
        return self.projects / name

    def git(self, repo, *args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True, text=True,
                              env=dict(os.environ, HOME=str(self.home), GIT_CONFIG_NOSYSTEM="1"))

    def create(self, name, *options, **extra):
        prepared = self.run_script("prepare", name, *options, **extra)
        self.assertEqual(prepared.returncode, 0, prepared.stdout + prepared.stderr)
        published = self.run_script("publish", str(self.folder(name)), **extra)
        return prepared, published

    def remote_branches(self):
        out = self.git(self.remote, "for-each-ref", "--format=%(refname:short) %(objectname)").stdout
        return dict(line.split() for line in out.splitlines())

    def test_private_repository_calls_and_result(self):
        prepared = self.run_script("prepare", "my-app")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        folder = self.folder("my-app")
        self.assertNotEqual(self.git(folder, "rev-parse", "--verify", "HEAD").returncode, 0)
        self.assertIn("check-commit", prepared.stdout)
        self.assertEqual(self.call_args(), [["api", "user"], ["api", "repos/test-user/my-app"]])
        self.log.unlink()

        published = self.run_script("publish", str(folder))
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        self.assertEqual(self.call_args(), [
            ["api", "user"],
            ["api", "repos/test-user/my-app"],
            ["repo", "create", "test-user/my-app", "--private", f"--source={folder}", "--remote=origin"],
            ["api", "--method", "PATCH", "repos/test-user/my-app", "--input", "-"],
        ])
        settings = json.loads(self.calls()[3]["stdin"])
        self.assertEqual(settings, {"default_branch": "develop", "allow_merge_commit": True,
                                    "allow_squash_merge": True, "allow_rebase_merge": True,
                                    "delete_branch_on_merge": True})
        branches = self.remote_branches()
        self.assertEqual(sorted(branches), ["develop", "main"])
        self.assertEqual(branches["develop"], branches["main"])
        files = self.git(self.remote, "ls-tree", "-r", "--name-only", "develop").stdout.split()
        self.assertEqual(sorted(files), [".github/pull_request_template.md", ".gitignore", "README.md"])
        self.assertEqual(self.git(folder, "log", "--format=%an <%ae>|%s").stdout.strip(),
                         "Test Person <test@example.invalid>|chore: start my-app")
        self.assertEqual(self.git(folder, "config", "--local", "user.email").returncode, 1)
        self.assertEqual(self.git(folder, "branch", "--show-current").stdout.strip(), "develop")
        template = (folder / ".github/pull_request_template.md").read_text()
        self.assertEqual([l for l in template.splitlines() if l.startswith("## ")],
                         ["## What changed", "## Why", "## How it was checked"])
        ignore = (folder / ".gitignore").read_text().splitlines()
        for entry in (".env", ".env.*", ".DS_Store"):
            self.assertIn(entry, ignore)
        self.assertNotIn("agents-workspace/", ignore)
        for absent in ("CLAUDE.md", "AGENTS.md", ".claude", "LICENSE"):
            self.assertFalse((folder / absent).exists(), absent)
        self.assertIn("main ruleset: none. main is not protected on GitHub", published.stdout)
        self.assertIn("Created test-user/my-app (private)", published.stdout)
        self.assertIn("Overrides: none", published.stdout)

    def test_public_repository_gets_ruleset_and_noreply_identity(self):
        _, published = self.create("open-thing", "--public")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        folder = self.folder("open-thing")
        self.assertEqual(self.call_args(), [
            ["api", "user"],
            ["api", "repos/test-user/open-thing"],
            ["api", "user"],
            ["api", "repos/test-user/open-thing"],
            ["repo", "create", "test-user/open-thing", "--public", f"--source={folder}", "--remote=origin"],
            ["api", "--method", "PATCH", "repos/test-user/open-thing", "--input", "-"],
            ["api", "--method", "POST", "repos/test-user/open-thing/rulesets", "--input", "-"],
        ])
        ruleset = json.loads(self.calls()[-1]["stdin"])
        self.assertEqual(self.calls()[-1]["args"][3], "repos/test-user/open-thing/rulesets")
        self.assertEqual(ruleset["enforcement"], "active")
        self.assertEqual(ruleset["bypass_actors"], [])
        self.assertEqual(ruleset["conditions"]["ref_name"]["include"], ["refs/heads/main"])
        rules = {r["type"]: r.get("parameters") for r in ruleset["rules"]}
        self.assertEqual(sorted(rules), ["deletion", "non_fast_forward", "pull_request"])
        self.assertEqual(rules["pull_request"]["required_approving_review_count"], 0)
        self.assertEqual(self.git(folder, "config", "--local", "user.name").stdout.strip(), "test-user")
        self.assertEqual(self.git(folder, "config", "--local", "user.email").stdout.strip(), NOREPLY)
        self.assertEqual(self.git(folder, "log", "--format=%an <%ae>|%cn <%ce>").stdout.strip(),
                         f"test-user <{NOREPLY}>|test-user <{NOREPLY}>")
        tree = self.git(self.remote, "log", "--all", "--format=%ae %ce").stdout
        self.assertNotIn("test@example.invalid", tree)
        self.assertIn("pull request required", published.stdout)
        self.assertIn("Overrides: public", published.stdout)

    def test_public_identity_ignores_identity_environment(self):
        _, published = self.create("env-thing", "--public", GIT_AUTHOR_EMAIL="real@example.invalid",
                                   GIT_COMMITTER_EMAIL="real@example.invalid", GIT_AUTHOR_NAME="Real Name")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        log = self.git(self.remote, "log", "--all", "--format=%an <%ae>|%cn <%ce>").stdout.strip()
        self.assertEqual(log, f"test-user <{NOREPLY}>|test-user <{NOREPLY}>")

    def test_description_starting_with_a_dash_stays_a_value(self):
        _, published = self.create("dashy", "--description=-rf is not a flag")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        create = next(a for a in self.call_args() if a[:2] == ["repo", "create"])
        self.assertIn("--description=-rf is not a flag", create)

    def test_public_ruleset_refusal_is_a_failure(self):
        prepared = self.run_script("prepare", "open-thing", "--public")
        self.assertEqual(prepared.returncode, 0)
        published = self.run_script("publish", str(self.folder("open-thing")), FAKE_GH_FAIL="rulesets")
        self.assertEqual(published.returncode, 1)
        self.assertIn("FAILED at step 6/6", published.stdout)

    def test_overrides_license_default_branch_owner_description(self):
        _, published = self.create("tool", "--license", "mit", "--default-branch", "main",
                                   "--owner", "some-org", "--description", "Does a thing")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        folder = self.folder("tool")
        self.assertIn(["api", "licenses/mit"], self.call_args())
        self.assertIn(["repo", "create", "some-org/tool", "--private", "--description=Does a thing",
                       f"--source={folder}", "--remote=origin"], self.call_args())
        patch = next(c for c in self.calls() if c["args"][:3] == ["api", "--method", "PATCH"])
        self.assertEqual(patch["args"][3], "repos/some-org/tool")
        self.assertEqual(json.loads(patch["stdin"])["default_branch"], "main")
        license_text = (folder / "LICENSE").read_text()
        self.assertIn(f"Copyright (c) {datetime.date.today().year} some-org", license_text)
        self.assertEqual((folder / "README.md").read_text(), "# tool\n\nDoes a thing\n")
        self.assertEqual(sorted(self.remote_branches()), ["develop", "main"])
        files = self.git(self.remote, "ls-tree", "-r", "--name-only", "main").stdout.split()
        self.assertIn("LICENSE", files)
        self.assertIn("Overrides: default branch main, licence MIT, owner some-org", published.stdout)

    def test_other_default_branch_is_a_third_branch_at_the_same_commit(self):
        _, published = self.create("trunky", "--default-branch", "trunk")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        branches = self.remote_branches()
        self.assertEqual(sorted(branches), ["develop", "main", "trunk"])
        self.assertEqual(len(set(branches.values())), 1)

    def assert_refused(self, result, name=None):
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        self.assertIn("REFUSED", result.stderr)
        if name:
            self.assertFalse(os.path.lexists(self.folder(name)))
        writes = [a for a in self.call_args() if a[:2] in (["repo", "create"], ["api", "--method"])]
        self.assertEqual(writes, [])

    def test_invalid_names_are_refused(self):
        for name in ("bad name", "-rf", ".", "..", "x.git", "a/b", "café", "", "a" * 101, "semi;colon"):
            with self.subTest(name=name):
                result = self.run_script("prepare", "--", name)
                self.assert_refused(result)
                self.assertIn("invalid repository name", result.stderr)
                self.assertEqual(list(self.projects.iterdir()), [])
        self.assertEqual(self.calls(), [])

    def test_odd_but_valid_name_is_accepted(self):
        result = self.run_script("prepare", "My.Odd_name-2")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(self.folder("My.Odd_name-2").is_dir())

    def test_invalid_owner_branch_description_license_are_refused(self):
        cases = [
            ("--owner", "-bad"), ("--owner", "two--dashes"), ("--owner", "a/b"),
            ("--default-branch", "has space"), ("--default-branch", "-x"), ("--default-branch", "a..b"),
            ("--description", "two\nlines"), ("--license", "not-a-licence"), ("--license", "../x"),
        ]
        for flag, value in cases:
            with self.subTest(flag=flag, value=value):
                result = self.run_script("prepare", f"{flag}={value}", "ok-name")
                self.assert_refused(result, "ok-name")
                self.assertIn("Nothing was changed", result.stderr)

    def test_existing_github_repository_is_refused(self):
        result = self.run_script("prepare", "taken", FAKE_GH_EXISTS="test-user/taken")
        self.assert_refused(result, "taken")
        self.assertIn("already exists", result.stderr)

    def test_existing_local_folder_is_refused(self):
        self.folder("here").mkdir(parents=True)
        (self.folder("here") / "keep.txt").write_text("mine")
        result = self.run_script("prepare", "here")
        self.assert_refused(result)
        self.assertEqual((self.folder("here") / "keep.txt").read_text(), "mine")
        self.assertEqual(self.calls(), [])

    def write_settings(self, data):
        path = self.home / ".config" / "new-github-repo" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(data) if not isinstance(data, str) else data)

    def test_settings_add_ignore_lines_and_choose_the_owner(self):
        self.write_settings({"owner": "some-org", "gitignore": ["agents-workspace/", "scratch/"]})
        prepared = self.run_script("prepare", "configured", "--dry-run")
        self.assertEqual(prepared.returncode, 0, prepared.stderr)
        self.assertEqual(self.call_args(), [["api", "user"], ["api", "repos/some-org/configured"]])
        self.write_settings({"gitignore": ["agents-workspace/"]})
        _, published = self.create("ignored")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        ignore = (self.folder("ignored") / ".gitignore").read_text().splitlines()
        self.assertIn("agents-workspace/", ignore)
        self.assertIn("Overrides: none", published.stdout)

    def test_bad_settings_are_refused(self):
        for bad in ("not json", {"owner": 5}, {"gitignore": "x"}, {"other": 1}, {"gitignore": ["a\nb"]}):
            with self.subTest(settings=bad):
                self.write_settings(bad)
                self.assert_refused(self.run_script("prepare", "fresh"), "fresh")

    def test_folder_must_be_given_and_exist(self):
        missing = subprocess.run([sys.executable, str(SCRIPT), "prepare", "fresh"], env=self.env, capture_output=True, text=True)
        self.assertEqual(missing.returncode, 2)
        self.assertIn("--into", missing.stderr)
        for value in (str(self.home / "nowhere"), "relative/path"):
            with self.subTest(into=value):
                result = subprocess.run([sys.executable, str(SCRIPT), "prepare", "--into", value, "fresh"],
                                        env=self.env, capture_output=True, text=True)
                self.assert_refused(result)
                self.assertIn("--into", result.stderr)
        self.assertEqual(self.calls(), [])

    def test_logged_out_gh_is_refused(self):
        result = self.run_script("prepare", "fresh", FAKE_GH_LOGGED_OUT="1")
        self.assert_refused(result, "fresh")
        self.assertIn("gh auth login", result.stderr)

    def test_unreadable_existence_check_is_refused(self):
        result = self.run_script("prepare", "fresh", FAKE_GH_FAIL="repos/test-user/fresh")
        self.assert_refused(result, "fresh")

    def test_dry_run_changes_nothing_and_lists_every_step(self):
        result = self.run_script("prepare", "dry", "--public", "--license", "mit", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(list(self.projects.iterdir()), [])
        self.assertEqual(self.call_args(), [["api", "user"], ["api", "repos/test-user/dry"], ["api", "licenses/mit"]])
        for text in ("git -C", "init -q -b develop", "user.email " + NOREPLY, "gh repo create test-user/dry --public",
                     "push -q -u origin develop", "develop:refs/heads/main", "--method PATCH",
                     "rulesets", '"required_approving_review_count":0', "LICENSE"):
            self.assertIn(text, result.stdout)

    def test_private_dry_run_says_main_is_not_protected(self):
        result = self.run_script("prepare", "quiet", "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn("rulesets", result.stdout)
        self.assertIn("main is not protected on GitHub", result.stdout)

    def test_private_repository_never_attempts_a_ruleset(self):
        _, published = self.create("closed", "--license", "mit", "--default-branch", "trunk")
        self.assertEqual(published.returncode, 0, published.stdout + published.stderr)
        self.assertFalse(any("rulesets" in " ".join(a) for a in self.call_args()))

    def test_publish_dry_run_changes_nothing(self):
        self.run_script("prepare", "later")
        self.log.unlink()
        result = self.run_script("publish", str(self.folder("later")), "--dry-run")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(self.call_args(), [["api", "user"], ["api", "repos/test-user/later"]])
        self.assertNotEqual(self.git(self.folder("later"), "rev-parse", "--verify", "HEAD").returncode, 0)
        self.assertEqual(self.remote_branches(), {})
        self.assertIn("main is not protected on GitHub", result.stdout)

    def test_failure_part_way_reports_and_resumes(self):
        self.run_script("prepare", "half")
        folder = str(self.folder("half"))
        failed = self.run_script("publish", folder, FAKE_GH_FAIL="--method PATCH")
        self.assertEqual(failed.returncode, 1, failed.stdout + failed.stderr)
        out = failed.stdout
        self.assertIn("FAILED at step 5/5", out)
        done, not_done = out.split("Done:")[1].split("Not done:")
        self.assertIn("push main", done)
        self.assertIn("set default branch", not_done)
        self.assertIn("exists. Deleting it needs the delete_repo scope", out)
        self.assertNotIn("Created test-user/half", out)
        self.log.unlink()

        resumed = self.run_script("publish", folder)
        self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
        self.assertEqual(self.call_args(), [
            ["api", "user"],
            ["api", "--method", "PATCH", "repos/test-user/half", "--input", "-"],
        ])
        self.assertIn("Created test-user/half", resumed.stdout)

    def test_failure_before_github_says_nothing_was_created(self):
        self.run_script("prepare", "early")
        failed = self.run_script("publish", str(self.folder("early")), FAKE_GH_FAIL="repo create")
        self.assertEqual(failed.returncode, 1)
        self.assertIn("FAILED at step 2/5", failed.stdout)
        self.assertIn("Nothing was created on GitHub", failed.stdout)
        self.assertEqual(self.remote_branches(), {})

    def test_failed_push_stops_before_settings(self):
        self.run_script("prepare", "nopush")
        self.env["FAKE_GH_REMOTE"] = str(self.base / "missing.git")
        failed = self.run_script("publish", str(self.folder("nopush")))
        self.assertEqual(failed.returncode, 1)
        self.assertIn("FAILED at step 3/5 (push develop)", failed.stdout)
        self.assertFalse(any(a[:2] == ["api", "--method"] for a in self.call_args()))

    def test_publish_refuses_unexpected_files_and_unprepared_folders(self):
        self.run_script("prepare", "messy")
        (self.folder("messy") / "notes.txt").write_text("stray")
        result = self.run_script("publish", str(self.folder("messy")))
        self.assert_refused(result)
        self.assertIn("notes.txt", result.stderr)
        plain = self.base / "plain"
        plain.mkdir()
        self.assert_refused(self.run_script("publish", str(plain)))

    def test_publish_refuses_when_the_repository_appeared_meanwhile(self):
        self.run_script("prepare", "race")
        result = self.run_script("publish", str(self.folder("race")), FAKE_GH_EXISTS="test-user/race")
        self.assert_refused(result)
        self.assertNotEqual(self.git(self.folder("race"), "rev-parse", "--verify", "HEAD").returncode, 0)


if __name__ == "__main__":
    unittest.main()
