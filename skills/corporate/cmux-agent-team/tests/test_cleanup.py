import contextlib
import io
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import cleanup
import pane_record


class CleanupCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="team-cleanup-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.old_env = dict(os.environ)
        self.addCleanup(self.restore_env)
        os.environ["GIT_CONFIG_GLOBAL"] = os.devnull
        os.environ["GIT_CONFIG_SYSTEM"] = os.devnull
        for key in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"):
            os.environ.pop(key, None)
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.git(self.repo, "init", "-q", "-b", "main")
        self.git(self.repo, "config", "user.name", "Test")
        self.git(self.repo, "config", "user.email", "test@example.invalid")
        (self.repo / ".gitignore").write_text("agents-workspace/\n")
        (self.repo / "README.md").write_text("base\n")
        self.commit(self.repo, "chore: base")

    def restore_env(self):
        os.environ.clear()
        os.environ.update(self.old_env)

    def git(self, cwd, *args):
        proc = subprocess.run(["git", "-C", str(cwd)] + list(args), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)
        self.assertEqual(proc.returncode, 0, proc.stderr.decode())
        return proc.stdout.decode()

    def commit(self, cwd, message):
        self.git(cwd, "add", "-A")
        self.git(cwd, "commit", "-q", "-m", message)

    def stream(self, name, commit=True):
        path = self.root / ("repo-" + name)
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/" + name, "main")
        if commit:
            (path / (name + ".txt")).write_text(name + "\n")
            self.commit(path, "feat: " + name)
        return path

    def land(self, name):
        self.git(self.root / ("repo-" + name), "rebase", "-q", "main")
        self.git(self.repo, "merge", "-q", "--ff-only", "feat/" + name)

    def run_cleanup(self, *args):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cleanup.main(["--repo", str(self.repo), "--base", "main"] + list(args))
            except SystemExit as stop:
                code = stop.code
        return code, out.getvalue(), err.getvalue()

    def branches(self):
        return self.git(self.repo, "branch", "--format=%(refname:short)").split()

    def test_merged_clean_stream_is_cleared(self):
        path = self.stream("one")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("CLEARED  feat/one", out)
        self.assertFalse(path.exists())
        self.assertNotIn("feat/one", self.branches())
        self.assertIn("result: 0 to ask about", out)

    def test_plan_changes_nothing(self):
        path = self.stream("one")
        self.land("one")
        code, out, _ = self.run_cleanup("feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("CLEAR    feat/one", out)
        self.assertIn("plan only, nothing changed", out)
        self.assertTrue(path.exists())
        self.assertIn("feat/one", self.branches())

    def test_unmerged_stream_is_asked_and_kept(self):
        path = self.stream("two")
        code, out, _ = self.run_cleanup("--apply", "feat/two")
        self.assertEqual(code, 1, out)
        self.assertIn("ASK      feat/two", out)
        self.assertIn("1 commit(s) are not in main", out)
        self.assertTrue(path.exists())
        self.assertIn("feat/two", self.branches())

    def test_uncommitted_change_is_asked_and_kept(self):
        path = self.stream("three")
        self.land("three")
        (path / "three.txt").write_text("edited\n")
        code, out, _ = self.run_cleanup("--apply", "feat/three")
        self.assertEqual(code, 1, out)
        self.assertIn("1 uncommitted or untracked path(s)", out)
        self.assertIn("three.txt", out)
        self.assertTrue(path.exists())
        self.assertIn("feat/three", self.branches())

    def test_untracked_file_is_asked_and_kept(self):
        path = self.stream("four")
        self.land("four")
        (path / "notes.txt").write_text("keep me\n")
        code, out, _ = self.run_cleanup("--apply", "feat/four")
        self.assertEqual(code, 1, out)
        self.assertIn("notes.txt", out)
        self.assertTrue((path / "notes.txt").exists())

    def test_agents_workspace_is_moved_aside_not_deleted(self):
        path = self.stream("five")
        self.land("five")
        (path / "agents-workspace" / "trial").mkdir(parents=True)
        (path / "agents-workspace" / "REPORT.md").write_text("report\n")
        (path / "agents-workspace" / "trial" / "out.txt").write_text("out\n")
        code, out, _ = self.run_cleanup("--apply", "feat/five")
        self.assertEqual(code, 0, out)
        kept = self.repo / "agents-workspace" / "cleared" / "feat-five" / "agents-workspace"
        self.assertIn("kept, moved to %s" % kept.parent, out)
        self.assertEqual((kept / "REPORT.md").read_text(), "report\n")
        self.assertEqual((kept / "trial" / "out.txt").read_text(), "out\n")
        self.assertFalse(path.exists())
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")

    def test_second_stream_of_the_same_name_gets_its_own_kept_folder(self):
        for _ in range(2):
            path = self.stream("five")
            self.land("five")
            (path / "agents-workspace").mkdir()
            (path / "agents-workspace" / "REPORT.md").write_text("report\n")
            code, out, _ = self.run_cleanup("--apply", "feat/five")
            self.assertEqual(code, 0, out)
            self.git(self.repo, "rm", "-q", "five.txt")
            self.git(self.repo, "commit", "-q", "-m", "chore: drop five")
        cleared = sorted(entry.name for entry in (self.repo / "agents-workspace" / "cleared").iterdir())
        self.assertEqual(cleared, ["feat-five", "feat-five-2"])

    def test_plan_names_what_is_kept_and_moves_nothing(self):
        path = self.stream("five")
        self.land("five")
        (path / "agents-workspace").mkdir()
        (path / "agents-workspace" / "REPORT.md").write_text("report\n")
        code, out, _ = self.run_cleanup("feat/five")
        self.assertEqual(code, 0, out)
        self.assertIn("kept, moved to", out)
        self.assertTrue((path / "agents-workspace" / "REPORT.md").exists())
        self.assertFalse((self.repo / "agents-workspace").exists())

    def test_known_caches_and_links_go_with_the_worktree(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\nnode_modules/\n__pycache__/\n.env\n")
        self.commit(self.repo, "chore: ignore")
        path = self.stream("six")
        self.land("six")
        (path / "node_modules" / "pkg").mkdir(parents=True)
        (path / "node_modules" / "pkg" / "index.js").write_text("x\n")
        (path / "__pycache__").mkdir()
        (path / "__pycache__" / "a.pyc").write_text("x\n")
        secret = self.root / "shared.env"
        secret.write_text("KEY=value\n")
        os.symlink(str(secret), str(path / ".env"))
        code, out, _ = self.run_cleanup("--apply", "feat/six")
        self.assertEqual(code, 0, out)
        self.assertIn("deleted with the worktree, dependencies or virtual environments (1): node_modules/", out)
        self.assertIn("deleted with the worktree, tool caches (1): __pycache__/", out)
        self.assertIn("deleted with the worktree, links (only the link; what it points to stays) (1)", out)
        self.assertFalse(path.exists())
        self.assertEqual(secret.read_text(), "KEY=value\n")

    def test_plan_names_each_kind_it_deletes(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\ndist/\ntarget/\n.idea/\n.vscode/\n"
                                              ".claude/settings.local.json\n")
        self.commit(self.repo, "chore: ignore")
        path = self.stream("kinds")
        self.land("kinds")
        for folder in ("dist", "target", ".idea", ".vscode"):
            (path / folder).mkdir()
            (path / folder / "x").write_text("x\n")
        (path / ".claude").mkdir()
        (path / ".claude" / "settings.local.json").write_text("{}\n")
        code, out, _ = self.run_cleanup("feat/kinds")
        self.assertEqual(code, 0, out)
        self.assertIn("deleted with the worktree, build or test output (2): dist/, target/", out)
        self.assertIn("deleted with the worktree, editor settings (2): .idea/, .vscode/", out)
        self.assertIn("deleted with the worktree, local agent settings (.claude/settings.local.json) (1): .claude/", out)
        self.assertNotIn("cache path(s)", out)
        self.assertTrue((path / "dist" / "x").exists())

    def test_other_ignored_content_is_asked(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\nresults/\n.env\n")
        self.commit(self.repo, "chore: ignore")
        path = self.stream("seven")
        self.land("seven")
        (path / "results").mkdir()
        (path / "results" / "final.csv").write_text("only copy\n")
        (path / ".env").write_text("KEY=local\n")
        (path / "agents-workspace").mkdir()
        (path / "agents-workspace" / "brief.md").write_text("brief\n")
        code, out, _ = self.run_cleanup("--apply", "feat/seven")
        self.assertEqual(code, 1, out)
        self.assertIn("2 ignored path(s) in its worktree are not a known cache", out)
        self.assertIn(".env", out)
        self.assertIn("results/", out)
        self.assertTrue((path / "results" / "final.csv").exists())
        self.assertTrue((path / "agents-workspace" / "brief.md").exists())
        self.assertFalse((self.repo / "agents-workspace").exists())
    def test_never_started_stream_is_asked(self):
        path = self.stream("six", commit=False)
        code, out, _ = self.run_cleanup("--apply", "feat/six")
        self.assertEqual(code, 1, out)
        self.assertIn("nothing was ever committed on it (not started?)", out)
        self.assertTrue(path.exists())
        self.assertIn("feat/six", self.branches())
    def test_only_named_streams_are_touched(self):
        one = self.stream("one")
        other = self.stream("other")
        self.land("one")
        self.land("other")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(one.exists())
        self.assertTrue(other.exists())
        self.assertIn("feat/other", self.branches())
        self.assertNotIn("feat/other", out)

    def test_mixed_run_clears_the_ready_and_asks_the_rest(self):
        ready = self.stream("ready")
        self.land("ready")
        waiting = self.stream("waiting")
        code, out, _ = self.run_cleanup("--apply", "feat/ready", "feat/waiting")
        self.assertEqual(code, 1, out)
        self.assertIn("CLEARED  feat/ready", out)
        self.assertIn("ASK      feat/waiting", out)
        self.assertFalse(ready.exists())
        self.assertTrue(waiting.exists())
        self.assertIn("result: 1 to ask about", out)

    def test_base_branch_is_refused(self):
        code, out, _ = self.run_cleanup("--apply", "main")
        self.assertEqual(code, 1, out)
        self.assertIn("it is the base branch", out)
        self.assertIn("main", self.branches())
        self.assertTrue(self.repo.exists())

    def test_branch_in_the_main_checkout_is_refused(self):
        self.git(self.repo, "checkout", "-q", "-b", "feat/here")
        (self.repo / "here.txt").write_text("here\n")
        self.commit(self.repo, "feat: here")
        self.git(self.repo, "branch", "-f", "main", "feat/here")
        code, out, _ = self.run_cleanup("--apply", "feat/here")
        self.assertEqual(code, 1, out)
        self.assertIn("it is checked out in the main checkout", out)
        self.assertIn("feat/here", self.branches())

    def test_locked_worktree_is_asked(self):
        path = self.stream("locked")
        self.land("locked")
        self.git(self.repo, "worktree", "lock", str(path))
        code, out, _ = self.run_cleanup("--apply", "feat/locked")
        self.assertEqual(code, 1, out)
        self.assertIn("its worktree is locked", out)
        self.assertTrue(path.exists())

    def test_merged_branch_without_worktree_is_deleted(self):
        path = self.stream("bare")
        self.land("bare")
        self.git(self.repo, "worktree", "remove", str(path))
        code, out, _ = self.run_cleanup("--apply", "feat/bare")
        self.assertEqual(code, 0, out)
        self.assertIn("CLEARED  feat/bare  no worktree", out)
        self.assertNotIn("feat/bare", self.branches())

    def test_second_run_reports_absent(self):
        self.stream("one")
        self.land("one")
        self.run_cleanup("--apply", "feat/one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("ABSENT   feat/one  no local branch of that name", out)

    def test_mistyped_name_is_absent_and_touches_nothing(self):
        path = self.stream("one")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/oen")
        self.assertIn("ABSENT   feat/oen", out)
        self.assertTrue(path.exists())
        self.assertIn("feat/one", self.branches())

    def test_wrong_letter_case_never_deletes_the_real_branch(self):
        path = self.stream("one")
        self.land("one")
        (path / "wip.txt").write_text("precious\n")
        for name in ("MAIN", "Feat/One"):
            code, out, _ = self.run_cleanup("--apply", name)
            self.assertEqual(code, 1, out)
            self.assertIn("no branch is spelt exactly like that; did you mean", out)
        self.assertIn("main", self.branches())
        self.assertIn("feat/one", self.branches())
        self.assertTrue((path / "wip.txt").exists())
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")

    def test_worktree_nested_inside_is_asked(self):
        path = self.stream("one")
        self.land("one")
        (path / ".gitignore").write_text("agents-workspace/\n.claude/\n")
        self.commit(path, "chore: ignore")
        self.land("one")
        inner = path / ".claude" / "worktrees" / "sub"
        self.git(self.repo, "worktree", "add", "-q", str(inner), "-b", "feat/sub", "main")
        (inner / "wip.txt").write_text("wip\n")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("another worktree lies inside it", out)
        self.assertTrue((inner / "wip.txt").exists())
        self.assertIn("feat/one", self.branches())

    def test_commits_reset_away_are_asked(self):
        path = self.stream("one")
        lost = self.git(path, "rev-parse", "HEAD").strip()
        self.git(path, "reset", "-q", "--hard", "main")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("1 commit(s) were dropped from it and are in no branch: " + lost[:7], out)
        self.assertTrue(path.exists())
        self.assertIn(lost, self.git(self.repo, "reflog", "show", "--format=%H", "feat/one"))

    def test_commit_reset_away_before_other_work_landed_is_asked(self):
        path = self.stream("one")
        lost = self.git(path, "rev-parse", "HEAD").strip()
        self.git(path, "reset", "-q", "--hard", "HEAD~1")
        (path / "small.txt").write_text("small\n")
        self.commit(path, "feat: small")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("were dropped from it and are in no branch: " + lost[:7], out)
        self.assertTrue(path.exists())

    def test_soft_reset_and_recommit_of_the_same_change_clears(self):
        path = self.stream("one")
        self.git(path, "reset", "-q", "--soft", "HEAD~1")
        self.git(path, "commit", "-q", "-m", "feat: one, reworded")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())
    def test_stream_with_only_the_shared_first_commit_loses_nothing(self):
        one = self.root / "repo-one"
        two = self.root / "repo-two"
        for path, name in ((one, "one"), (two, "two")):
            self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/" + name, "main")
            (path / "settings.txt").write_text("DATA_DIR=/shared\n")
            self.commit(path, "chore: shared data dir")
        (one / "one.txt").write_text("one\n")
        self.commit(one, "feat: one")
        self.land("one")
        (two / "agents-workspace").mkdir()
        (two / "agents-workspace" / "report.md").write_text("findings\n")
        self.git(two, "rebase", "-q", "main")
        code, out, _ = self.run_cleanup("--apply", "feat/two")
        self.assertEqual(code, 0, out)
        kept = self.repo / "agents-workspace" / "cleared" / "feat-two" / "agents-workspace"
        self.assertEqual((kept / "report.md").read_text(), "findings\n")

    def test_rebase_with_a_neighbouring_change_in_base_clears(self):
        (self.repo / "f.txt").write_text("1\n2\n3\n4\n5\n6\n7\n")
        self.commit(self.repo, "chore: f")
        path = self.root / "repo-near"
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/near", "main")
        (path / "f.txt").write_text("1\n2\n3\n4\n5\n6\nSEVEN\n")
        self.commit(path, "feat: stream edit")
        (self.repo / "f.txt").write_text("1\n2\n3\n4\nFIVE\n6\n7\n")
        self.commit(self.repo, "chore: main edit")
        self.land("near")
        code, out, _ = self.run_cleanup("--apply", "feat/near")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())

    def test_work_merged_in_from_a_helper_branch_clears(self):
        path = self.root / "repo-help"
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/help", "main")
        self.git(path, "checkout", "-q", "-b", "feat/help-part")
        (path / "p.txt").write_text("p\n")
        self.commit(path, "feat: part")
        self.git(path, "checkout", "-q", "feat/help")
        self.git(path, "merge", "-q", "feat/help-part")
        self.land("help")
        code, out, _ = self.run_cleanup("--apply", "feat/help")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())
        self.assertIn("feat/help-part", self.branches())

    def test_operation_in_progress_is_asked(self):
        path = self.stream("one")
        self.land("one")
        (self.repo / "one.txt").write_text("main side\n")
        self.commit(self.repo, "chore: main side")
        self.git(self.repo, "branch", "side", "HEAD~1")
        proc = subprocess.run(["git", "-C", str(path), "merge", "main"], stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE)
        self.git(path, "reset", "-q", "--hard", "HEAD")
        self.git(path, "merge", "-q", "--ff-only", "main")
        (Path(self.git(path, "rev-parse", "--absolute-git-dir").strip()) / "MERGE_HEAD").write_text(
            self.git(self.repo, "rev-parse", "side"))
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("an operation is in progress in its worktree (MERGE_HEAD)", out)
        self.assertTrue(path.exists())
    def test_never_started_stream_fast_forwarded_loses_nothing(self):
        self.stream("one")
        waiting = self.stream("two", commit=False)
        (waiting / "agents-workspace").mkdir()
        (waiting / "agents-workspace" / "report.md").write_text("findings\n")
        self.land("one")
        self.git(waiting, "merge", "-q", "--ff-only", "main")
        code, out, _ = self.run_cleanup("--apply", "feat/two")
        self.assertEqual(code, 0, out)
        kept = self.repo / "agents-workspace" / "cleared" / "feat-two" / "agents-workspace"
        self.assertEqual((kept / "report.md").read_text(), "findings\n")
    def test_amended_commit_clears(self):
        path = self.stream("one")
        (path / "one.txt").write_text("one, second thoughts\n")
        self.git(path, "add", "-A")
        self.git(path, "commit", "-q", "--amend", "-m", "feat: one again")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())
    def test_branch_without_reflog_clears(self):
        self.git(self.repo, "config", "core.logAllRefUpdates", "false")
        path = self.stream("one")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())
    def test_skip_worktree_and_assume_unchanged_edits_are_asked(self):
        for flag in ("--skip-worktree", "--assume-unchanged"):
            name = "hid" + flag.strip("-")[:4]
            path = self.stream(name)
            self.land(name)
            self.git(path, "update-index", flag, name + ".txt")
            (path / (name + ".txt")).write_text("local edit\n")
            code, out, _ = self.run_cleanup("--apply", "feat/" + name)
            self.assertEqual(code, 1, out)
            self.assertIn("marked skip-worktree or assume-unchanged", out)
            self.assertTrue(path.exists())

    def test_repository_inside_agents_workspace_is_kept_whole(self):
        path = self.stream("one")
        self.land("one")
        inner = path / "agents-workspace" / "exp"
        inner.mkdir(parents=True)
        self.git(inner, "init", "-q", "-b", "main")
        (inner / "e.txt").write_text("e\n")
        self.git(inner, "add", "-A")
        self.git(inner, "-c", "user.name=t", "-c", "user.email=t@example.invalid", "commit", "-q", "-m", "feat: e")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        kept = self.repo / "agents-workspace" / "cleared" / "feat-one" / "agents-workspace" / "exp"
        self.assertIn("feat: e", self.git(kept, "log", "--oneline"))
        self.assertFalse(path.exists())
    def test_branch_with_stale_upstream_is_cleared_whole(self):
        remote = self.root / "remote.git"
        self.git(self.root, "init", "-q", "--bare", str(remote))
        self.git(self.repo, "remote", "add", "origin", str(remote))
        self.git(self.repo, "push", "-q", "-u", "origin", "main")
        path = self.root / "repo-up"
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/up", "origin/main")
        (path / "up.txt").write_text("up\n")
        self.commit(path, "feat: up")
        self.git(self.repo, "merge", "-q", "--ff-only", "feat/up")
        code, out, _ = self.run_cleanup("--apply", "feat/up")
        self.assertEqual(code, 0, out)
        self.assertIn("CLEARED  feat/up", out)
        self.assertFalse(path.exists())
        self.assertNotIn("feat/up", self.branches())
        self.assertEqual(self.git(self.repo, "config", "--get-regexp", "^branch\\.main\\.").count("\n"), 2)

    def test_main_checkout_on_another_branch_still_clears(self):
        path = self.stream("one")
        self.land("one")
        self.git(self.repo, "checkout", "-q", "-b", "chore/elsewhere", "HEAD~1")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())
        self.assertNotIn("feat/one", self.branches())

    def test_detached_stream_worktree_is_asked(self):
        path = self.stream("one")
        self.land("one")
        self.git(path, "checkout", "-q", "--detach")
        (path / "dirty.txt").write_text("dirty\n")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("left this branch and is detached", out)
        self.assertIn("feat/one", self.branches())
        self.assertTrue(path.exists())

    def test_bisect_in_the_stream_worktree_is_asked(self):
        path = self.stream("one")
        for name in ("b", "c"):
            (path / (name + ".txt")).write_text(name + "\n")
            self.commit(path, "feat: " + name)
        self.land("one")
        self.git(path, "bisect", "start")
        self.git(path, "bisect", "bad")
        self.git(path, "bisect", "good", "HEAD~2")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("left this branch and is detached", out)
        self.assertIn("feat/one", self.branches())
        self.git(path, "bisect", "reset")

    def test_unrelated_detached_worktree_does_not_block(self):
        path = self.stream("one")
        self.land("one")
        review = self.root / "review"
        self.git(self.repo, "worktree", "add", "-q", "--detach", str(review), "main")
        (review / "extra.txt").write_text("extra\n")
        self.commit(review, "chore: extra")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())
        self.assertTrue(review.exists())
    def test_commits_only_in_remote_base_name_the_stale_base(self):
        remote = self.root / "remote.git"
        self.git(self.root, "init", "-q", "--bare", str(remote))
        self.git(self.repo, "remote", "add", "origin", str(remote))
        self.git(self.repo, "push", "-q", "-u", "origin", "main")
        path = self.stream("one")
        self.git(path, "push", "-q", "origin", "feat/one")
        self.git(remote, "update-ref", "refs/heads/main", self.git(self.repo, "rev-parse", "feat/one").strip())
        self.git(self.repo, "fetch", "-q")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("are in origin/main but not in the local main", out)
        self.assertTrue(path.exists())

    def test_repo_pointed_at_the_streams_own_worktree_is_asked(self):
        path = self.stream("one")
        self.land("one")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cleanup.main(["--repo", str(path), "--base", "main", "--apply", "feat/one"])
        self.assertEqual(code, 1, out.getvalue())
        self.assertIn("--repo points at this stream's own worktree", out.getvalue())
        self.assertTrue(path.exists())

    def test_plan_leaves_every_index_file_untouched(self):
        self.stream("one")
        self.land("one")
        indexes = list((self.repo / ".git").rglob("index"))
        before = {str(path): path.stat().st_mtime_ns for path in indexes}
        self.run_cleanup("feat/one")
        after = {str(path): path.stat().st_mtime_ns for path in indexes}
        self.assertEqual(before, after)

    def test_rebased_then_landed_stream_is_cleared(self):
        path = self.stream("rebased")
        (self.repo / "main-moved.txt").write_text("moved\n")
        self.commit(self.repo, "chore: main moved")
        self.git(path, "rebase", "-q", "main")
        self.land("rebased")
        code, out, _ = self.run_cleanup("--apply", "feat/rebased")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())

    def test_squash_landed_stream_is_asked(self):
        path = self.stream("squashed")
        self.git(self.repo, "merge", "-q", "--squash", "feat/squashed")
        self.git(self.repo, "commit", "-q", "-m", "feat: squashed into one commit")
        code, out, _ = self.run_cleanup("--apply", "feat/squashed")
        self.assertEqual(code, 1, out)
        self.assertIn("commit(s) are not in main", out)
        self.assertTrue(path.exists())

    def test_remote_copy_is_named_and_left(self):
        remote = self.root / "remote.git"
        self.git(self.root, "init", "-q", "--bare", str(remote))
        self.git(self.repo, "remote", "add", "origin", str(remote))
        self.stream("pushed")
        self.git(self.repo, "push", "-q", "origin", "feat/pushed")
        self.land("pushed")
        code, out, _ = self.run_cleanup("--apply", "feat/pushed")
        self.assertEqual(code, 0, out)
        self.assertIn("remote copy origin/feat/pushed is left in place", out)
        self.assertIn("feat/pushed", self.git(remote, "branch", "--format=%(refname:short)"))

    def test_not_a_repository_exits_2(self):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cleanup.main(["--repo", str(self.root), "--base", "main", "feat/x"])
        self.assertEqual(code, 2)
        self.assertIn("not a Git checkout", err.getvalue())

    def test_unknown_base_exits_2(self):
        out = io.StringIO()
        err = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            code = cleanup.main(["--repo", str(self.repo), "--base", "nope", "feat/x"])
        self.assertEqual(code, 2)
        self.assertIn("no base branch named nope", err.getvalue())

    def test_missing_arguments_exit_2(self):
        code, _, err = self.run_cleanup()
        self.assertEqual(code, 2)

    def test_ignored_file_in_a_tracked_folder_named_like_a_cache_is_asked(self):
        (self.repo / "build").mkdir()
        (self.repo / "build" / "build.sh").write_text("echo build\n")
        (self.repo / ".gitignore").write_text("agents-workspace/\n*.keystore\n.env*\n")
        self.commit(self.repo, "chore: build scripts")
        path = self.stream("one")
        self.land("one")
        (path / "build" / "release.keystore").write_text("only copy\n")
        (path / "build" / ".env.local").write_text("TOKEN=abc\n")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("2 ignored path(s) in its worktree are not a known cache", out)
        self.assertTrue((path / "build" / "release.keystore").exists())

    def test_folder_holding_only_caches_goes_with_the_worktree(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\n__pycache__/\n.claude/\n")
        (self.repo / "old").mkdir()
        (self.repo / "old" / "mod.py").write_text("x = 1\n")
        self.commit(self.repo, "chore: old")
        path = self.root / "repo-old"
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/old", "main")
        (path / "old" / "__pycache__").mkdir()
        (path / "old" / "__pycache__" / "mod.cpython-39.pyc").write_text("bytecode\n")
        (path / ".claude").mkdir()
        (path / ".claude" / "settings.local.json").write_text("{}\n")
        self.git(path, "rm", "-q", "-r", "old")
        self.git(path, "commit", "-q", "-m", "feat: remove old")
        self.land("old")
        code, out, _ = self.run_cleanup("--apply", "feat/old")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())

    def test_repository_inside_a_cache_folder_is_asked(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\nbuild/\n")
        self.commit(self.repo, "chore: ignore build")
        path = self.stream("one")
        self.land("one")
        inner = path / "build" / "clone"
        inner.mkdir(parents=True)
        self.git(inner, "init", "-q", "-b", "main")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("1 cache folder(s) in its worktree hold a Git repository: build/", out)
        self.assertTrue(inner.exists())

    def test_commit_dropped_with_switch_is_asked(self):
        path = self.stream("one")
        self.land("one")
        (path / "big.txt").write_text("a lot of work\n")
        self.commit(path, "feat: big")
        lost = self.git(path, "rev-parse", "HEAD").strip()
        self.git(path, "switch", "-q", "-C", "feat/one", "main")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("1 commit(s) were dropped from it and are in no branch: " + lost[:7], out)
        self.assertTrue(path.exists())

    def test_squash_by_soft_reset_clears(self):
        path = self.root / "repo-sq"
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/sq", "main")
        for name in ("a", "b"):
            (path / (name + ".txt")).write_text(name + "\n")
            self.commit(path, "feat: " + name)
        self.git(path, "reset", "-q", "--soft", "main")
        self.git(path, "commit", "-q", "-m", "feat: a and b")
        self.land("sq")
        code, out, _ = self.run_cleanup("--apply", "feat/sq")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())

    def test_reset_fix_and_recommit_of_the_same_file_clears(self):
        path = self.stream("one")
        self.git(path, "reset", "-q", "HEAD~1")
        (path / "one.txt").write_text("one, fixed\n")
        self.commit(path, "feat: one, fixed")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertFalse(path.exists())

    def test_worktree_detached_twice_is_asked(self):
        path = self.stream("one")
        (path / "two.txt").write_text("two\n")
        self.commit(path, "feat: two")
        self.land("one")
        self.git(path, "checkout", "-q", "--detach")
        self.git(path, "checkout", "-q", "HEAD~1")
        (path / "left.txt").write_text("left\n")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("left this branch and is detached", out)
        self.assertIn("feat/one", self.branches())

    def test_kept_folder_goes_to_the_main_checkout_whatever_repo_points_at(self):
        path = self.stream("one")
        other = self.stream("two")
        self.land("one")
        (path / "agents-workspace").mkdir()
        (path / "agents-workspace" / "REPORT.md").write_text("report\n")
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            code = cleanup.main(["--repo", str(other), "--base", "main", "--apply", "feat/one"])
        self.assertEqual(code, 0, out.getvalue())
        self.assertTrue((self.repo / "agents-workspace" / "cleared" / "feat-one"
                         / "agents-workspace" / "REPORT.md").exists())
        self.assertFalse((other / "agents-workspace").exists())

    def test_failed_move_asks_and_leaves_no_empty_folder(self):
        path = self.stream("one")
        self.land("one")
        (path / "agents-workspace").mkdir()
        (path / "agents-workspace" / "REPORT.md").write_text("report\n")
        with mock.patch.object(cleanup.os, "rename", side_effect=OSError(18, "Cross-device link")):
            code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("could not move agents-workspace aside: Cross-device link", out)
        self.assertTrue((path / "agents-workspace" / "REPORT.md").exists())
        self.assertFalse((self.repo / "agents-workspace").exists())
        self.assertIn("feat/one", self.branches())
    def test_repository_deep_inside_a_stale_folder_cache_is_asked(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\nbuild/\n")
        (self.repo / "old").mkdir()
        (self.repo / "old" / "mod.py").write_text("x = 1\n")
        self.commit(self.repo, "chore: old")
        path = self.root / "repo-deep"
        self.git(self.repo, "worktree", "add", "-q", str(path), "-b", "feat/deep", "main")
        inner = path / "old" / "build" / "a" / "b" / "tool"
        inner.mkdir(parents=True)
        self.git(inner, "init", "-q", "-b", "main")
        self.git(path, "rm", "-q", "-r", "old")
        self.git(path, "commit", "-q", "-m", "feat: remove old")
        self.land("deep")
        code, out, _ = self.run_cleanup("--apply", "feat/deep")
        self.assertEqual(code, 1, out)
        self.assertTrue(inner.exists())

    def test_dropped_commit_is_not_excused_by_another_streams_edit(self):
        (self.repo / "shared.md").write_text("shared\n")
        self.commit(self.repo, "chore: shared")
        one = self.root / "repo-one"
        two = self.root / "repo-two"
        self.git(self.repo, "worktree", "add", "-q", str(one), "-b", "feat/one", "main")
        self.git(self.repo, "worktree", "add", "-q", str(two), "-b", "feat/two", "main")
        (one / "shared.md").write_text("".join("%d\n" % n for n in range(200)))
        self.commit(one, "feat: big work in shared")
        lost = self.git(one, "rev-parse", "HEAD").strip()
        self.git(one, "reset", "-q", "--hard", "HEAD~1")
        (two / "shared.md").write_text("shared\nline from two\n")
        self.commit(two, "feat: two edits shared")
        self.land("two")
        self.git(one, "merge", "-q", "--ff-only", "main")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("1 commit(s) were dropped from it and are in no branch: " + lost[:7], out)
        self.assertTrue(one.exists())

    def test_dropped_commit_reworked_by_the_stream_clears_with_a_note(self):
        path = self.stream("one")
        dropped = self.git(path, "rev-parse", "HEAD").strip()
        self.git(path, "reset", "-q", "--hard", "HEAD~1")
        (path / "one.txt").write_text("a different take\n")
        self.commit(path, "feat: one, another way")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("1 commit(s) were dropped and their files changed again later; "
                      "they stay in no branch: " + dropped[:7], out)

    def test_dropped_commit_parked_on_another_branch_clears(self):
        path = self.stream("one")
        (path / "later.txt").write_text("later\n")
        self.commit(path, "feat: later")
        self.git(path, "branch", "feat/later")
        self.git(path, "reset", "-q", "--hard", "HEAD~1")
        self.land("one")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("feat/later", self.branches())

    def test_ignored_file_named_like_a_cache_is_asked(self):
        (self.repo / "config").mkdir()
        (self.repo / "config" / "app.json").write_text("{}\n")
        (self.repo / ".gitignore").write_text("agents-workspace/\n*.local.json\ndist\n")
        self.commit(self.repo, "chore: config")
        path = self.stream("one")
        self.land("one")
        (path / "config" / "settings.local.json").write_text('{"db": "only copy"}\n')
        (path / "dist").write_text("release checklist\n")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("2 ignored path(s) in its worktree are not a known cache", out)
        self.assertTrue((path / "config" / "settings.local.json").exists())
        self.assertTrue((path / "dist").exists())

    def test_folder_git_cannot_delete_is_reported_as_partly(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\nnode_modules/\n")
        self.commit(self.repo, "chore: ignore")
        path = self.stream("one")
        self.land("one")
        locked = path / "node_modules" / "ro"
        locked.mkdir(parents=True)
        (locked / "f.js").write_text("x\n")
        (path / "agents-workspace").mkdir()
        (path / "agents-workspace" / "REPORT.md").write_text("report\n")
        os.chmod(str(locked), 0o555)
        try:
            code, out, _ = self.run_cleanup("--apply", "feat/one")
        finally:
            os.chmod(str(locked), 0o755)
        self.assertEqual(code, 1, out)
        self.assertIn("PARTLY   feat/one", out)
        self.assertIn("Git no longer lists its worktree, but part of its folder is left", out)
        self.assertIn("feat/one", self.branches())
        self.assertTrue((self.repo / "agents-workspace" / "cleared" / "feat-one"
                         / "agents-workspace" / "REPORT.md").exists())

    def test_unreadable_ignored_folder_is_asked(self):
        (self.repo / ".gitignore").write_text("agents-workspace/\nscratchdata/\n")
        self.commit(self.repo, "chore: ignore")
        path = self.stream("one")
        self.land("one")
        hidden = path / "scratchdata" / "inner"
        hidden.mkdir(parents=True)
        (hidden / "real.txt").write_text("real\n")
        os.chmod(str(hidden), 0o000)
        try:
            code, out, _ = self.run_cleanup("--apply", "feat/one")
        finally:
            os.chmod(str(hidden), 0o755)
        self.assertEqual(code, 1, out)
        self.assertIn("ASK      feat/one", out)
        self.assertIn("of its worktree cannot be read", out)
        self.assertTrue((hidden / "real.txt").exists())
        self.assertIn("feat/one", self.branches())

    def test_failed_nested_move_leaves_no_empty_folders(self):
        path = self.stream("one")
        self.land("one")
        for folder in ("agents-workspace", "sub/agents-workspace"):
            (path / folder).mkdir(parents=True)
            (path / folder / "REPORT.md").write_text("report\n")
        (path / "sub" / "kept.txt").write_text("tracked\n")
        self.commit(path, "feat: sub")
        self.land("one")
        real = os.rename
        calls = []

        def second_fails(source, target):
            calls.append(source)
            if len(calls) == 2:
                raise OSError(18, "Cross-device link")
            return real(source, target)

        with mock.patch.object(cleanup.os, "rename", side_effect=second_fails):
            code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertTrue((path / "agents-workspace" / "REPORT.md").exists())
        self.assertTrue((path / "sub" / "agents-workspace" / "REPORT.md").exists())
        self.assertFalse((self.repo / "agents-workspace").exists())
    def test_worktree_moved_to_a_new_branch_is_named_and_left(self):
        path = self.stream("one")
        self.land("one")
        self.git(path, "checkout", "-q", "-b", "feat/one-v2")
        (path / "wip.md").write_text("wip\n")
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("CLEARED  feat/one  no worktree", out)
        self.assertIn("moved from this branch to feat/one-v2 and is left in place", out)
        self.assertTrue((path / "wip.md").exists())
        self.assertNotIn("feat/one", self.branches())
        self.assertIn("feat/one-v2", self.branches())
    def test_partly_tracked_agents_workspace_keeps_only_what_is_not_in_git(self):
        (self.repo / ".gitignore").write_text("node_modules/\n")
        (self.repo / "agents-workspace" / "sample-tool").mkdir(parents=True)
        (self.repo / "agents-workspace" / "sample-tool" / "run.py").write_text("print(1)\n")
        self.commit(self.repo, "chore: a tracked file under agents-workspace")
        exclude = Path(self.git(self.repo, "rev-parse", "--git-common-dir").strip())
        if not exclude.is_absolute():
            exclude = self.repo / exclude
        with open(str(exclude / "info" / "exclude"), "a") as handle:
            handle.write("agents-workspace/\n")
        path = self.stream("one")
        self.land("one")
        (path / "agents-workspace" / "REPORT.md").write_text("report\n")
        (path / "agents-workspace" / "trial").mkdir()
        (path / "agents-workspace" / "trial" / "out.txt").write_text("out\n")
        code, out, _ = self.run_cleanup("feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("agents-workspace/REPORT.md", out)
        code, out, _ = self.run_cleanup("--apply", "feat/one")
        self.assertEqual(code, 0, out)
        self.assertIn("CLEARED  feat/one", out)
        kept = self.repo / "agents-workspace" / "cleared" / "feat-one" / "agents-workspace"
        self.assertEqual((kept / "REPORT.md").read_text(), "report\n")
        self.assertEqual((kept / "trial" / "out.txt").read_text(), "out\n")
        self.assertFalse((kept / "sample-tool").exists())
        self.assertFalse(path.exists())
        self.assertNotIn("feat/one", self.branches())
        self.assertEqual(self.git(self.repo, "status", "--porcelain"), "")

    def pane_record_for(self, *panes):
        data = pane_record.new("demo", "00000000-0000-4000-8000-00000000000A",
                               "00000000-0000-4000-8000-00000000000C")
        for number, (name, state) in enumerate(panes):
            pane_record.add_pane(data, stream=name, branch="feat/" + name,
                                 worktree=str(self.root / ("repo-" + name)),
                                 surface_id="11111111-2222-3333-4444-%012d" % number,
                                 session_name=name, agent="claude", opened_at="2026-12-06T10:00:00Z")
            if state == "closed":
                pane_record.mark_closed(data, name, closed_at="2026-12-06T11:00:00Z")
        path = self.repo / "agents-workspace" / "team-2026-12-06-demo.panes.json"
        pane_record.save(path, data)
        return str(path)

    def test_stream_with_an_open_pane_is_asked_and_kept(self):
        path = self.stream("one")
        self.land("one")
        record = self.pane_record_for(("one", "open"))
        code, out, _ = self.run_cleanup("--panes", record, "--apply", "feat/one")
        self.assertEqual(code, 1, out)
        self.assertIn("ASK      feat/one", out)
        self.assertIn("its Manager's pane is still recorded as open (stream one", out)
        self.assertIn("close it with close_panes.py", out)
        self.assertTrue(path.exists())
        self.assertIn("feat/one", self.branches())

    def test_stream_with_a_closed_pane_is_cleared(self):
        path = self.stream("one")
        self.land("one")
        other = self.stream("two")
        self.land("two")
        record = self.pane_record_for(("one", "closed"), ("two", "open"))
        code, out, _ = self.run_cleanup("--panes", record, "--apply", "feat/one", "feat/two")
        self.assertEqual(code, 1, out)
        self.assertIn("CLEARED  feat/one", out)
        self.assertIn("ASK      feat/two", out)
        self.assertFalse(path.exists())
        self.assertTrue(other.exists())

    def test_gone_branch_with_an_open_pane_is_asked(self):
        record = self.pane_record_for(("gone", "open"))
        code, out, _ = self.run_cleanup("--panes", record, "feat/gone")
        self.assertEqual(code, 1, out)
        self.assertIn("ASK      feat/gone", out)
        self.assertNotIn("ABSENT", out)

    def test_unreadable_pane_record_exits_2(self):
        self.stream("one")
        self.land("one")
        bad = self.root / "bad.panes.json"
        bad.write_text("{")
        code, out, err = self.run_cleanup("--panes", str(bad), "--apply", "feat/one")
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)
        self.assertIn("feat/one", self.branches())


if __name__ == "__main__":
    unittest.main()
