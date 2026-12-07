import os
import re
import subprocess
import sys
import time
import unittest

from helpers import SCRIPTS, TempCase, entry_assistant, entry_delivery, entry_tool_result, entry_user, iso, write_json, write_jsonl, write_text

SID = "11111111-2222-3333-4444-555555555555"
INVENTORY = os.path.join(SCRIPTS, "inventory.py")


def read_bytes(path):
    with open(path, "rb") as f:
        return f.read()


class InventoryTest(TempCase):
    def projects(self):
        return os.path.join(self.env["CLAUDE_CONFIG_DIR"], "projects")

    def sessions(self):
        return os.path.join(self.env["CLAUDE_CONFIG_DIR"], "sessions")

    def fake_session(self, bg_ids=()):
        tdir = self.path("tasks")
        os.makedirs(tdir, exist_ok=True)
        now = time.time()
        entries = []
        for i, b in enumerate(bg_ids):
            entries.append(entry_assistant(now - 50, mid="m%d" % i, tools=[("Bash", {"command": "job %s" % b, "run_in_background": True})]))
            entries[-1]["message"]["content"][0]["id"] = "tu%d" % i
            entries.append(entry_tool_result("Command running in background with ID: %s. Output is being written to: x" % b, now - 49, "tu%d" % i))
        write_jsonl(os.path.join(self.projects(), "-fake", SID + ".jsonl"), entries)
        return tdir

    def fake_job(self, task_id, cwd, tdir, seconds=60):
        cmd = "true /x/shell-snapshots/snapshot-zsh-test.sh && eval 'sleep %d' < /dev/null && true" % seconds
        out = open(os.path.join(tdir, task_id + ".output"), "w")
        p = self.spawn(["/bin/sh", "-c", cmd], cwd, stdout=out, stderr=out)
        out.close()
        return p

    def inventory(self, repo, *extra):
        return self.script("inventory.py", repo, "--projects", self.projects(), "--sessions-dir", self.sessions(), *extra)

    def wait_cwd(self, pid, cwd):
        for _ in range(50):
            out = subprocess.run(["lsof", "-a", "-p", str(pid), "-d", "cwd", "-Fn"], stdout=subprocess.PIPE).stdout.decode()
            if ("n" + cwd) in out:
                return
            time.sleep(0.05)

    def test_start_epoch_first_line_and_speed(self):
        repo = self.make_repo()
        before = int(time.time())
        code, out, err, took = self.inventory(repo)
        after = int(time.time())
        self.assertEqual(code, 0, err)
        first = out.splitlines()[0]
        m = re.fullmatch(r"START_EPOCH=(\d+)", first)
        self.assertIsNotNone(m, first)
        self.assertTrue(before <= int(m.group(1)) <= after)
        self.assertLess(took, 3.0)
        self.assertRegex(out, r"inventory took \d+\.\d s")

    def test_missing_repo_exits_2(self):
        code, out, err, _ = self.inventory(self.path("nope"))
        self.assertEqual(code, 2)
        self.assertTrue(out.startswith("START_EPOCH="))
        self.assertIn("is not a folder", err)

    def test_detached_inside_listed_outside_left_out_then_gone(self):
        repo = self.make_repo()
        outside = self.path("elsewhere")
        os.makedirs(outside)
        inside = self.spawn(["sleep", "60"], repo)
        other = self.spawn(["sleep", "61"], outside)
        self.wait_cwd(inside.pid, repo)
        self.wait_cwd(other.pid, outside)
        code, out, err, _ = self.inventory(repo)
        self.assertEqual(code, 0, err)
        section = out.split("== Detached jobs with cwd in repo")[1].split("==")[0]
        self.assertRegex(section, r"ALIVE  pid %d .*sleep 60" % inside.pid)
        self.assertNotIn("pid %d " % other.pid, out)
        self.assertIn("DETACHED ALIVE in repo: 1", out)

        inside.kill()
        inside.wait()
        code, out, err, _ = self.inventory(repo)
        section = out.split("== Detached jobs with cwd in repo")[1].split("==")[0]
        self.assertNotIn("pid %d " % inside.pid, out)
        self.assertIn("none", section)
        self.assertNotIn("DETACHED ALIVE", out)

    def test_harness_jobs_inside_and_outside_repo(self):
        repo = self.make_repo()
        outside = self.path("elsewhere")
        os.makedirs(outside)
        tdir = self.fake_session(["bin00001", "bout0002"])
        job_in = self.fake_job("bin00001", repo, tdir)
        job_out = self.fake_job("bout0002", outside, tdir)
        self.wait_cwd(job_in.pid, repo)
        self.wait_cwd(job_out.pid, outside)
        args = ("--session-pid", str(os.getpid()), "--session-id", SID, "--tasks-dir", tdir)
        code, out, err, _ = self.inventory(repo, *args)
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        line_in = [l for l in lines if "task bin00001" in l]
        line_out = [l for l in lines if "task bout0002" in l]
        self.assertEqual(len(line_in), 1, out)
        self.assertEqual(len(line_out), 1, out)
        self.assertTrue(line_in[0].startswith("ALIVE"))
        self.assertNotIn("[cwd outside repo]", line_in[0])
        self.assertIn("pid %d" % job_in.pid, line_in[0])
        self.assertTrue(line_out[0].startswith("ALIVE"))
        self.assertIn("[cwd outside repo]", line_out[0])
        self.assertIn("ALIVE  bash bin00001", out)
        self.assertIn("STILL ALIVE from this session: 2 (background Bash 2, agents running 0)", out)
        self.assertNotIn("pid %d " % job_in.pid, out.split("== Detached jobs with cwd in repo")[1])

        for p in (job_in, job_out):
            os.killpg(p.pid, 9)
            p.wait()
        code, out, err, _ = self.inventory(repo, *args)
        self.assertIn("NOTHING ALIVE from this session", out)
        self.assertIn("ended  bash bin00001", out)
        self.assertIn("ended  bash bout0002", out)
        self.assertIn("cmd: job bin00001", out)
        self.assertNotRegex(out, r"(?m)^ALIVE")

    def test_task_folder_under_other_session_id_found_from_transcript_and_live_job(self):
        repo = self.make_repo()
        other = self.path("tmpbase", "-proj", "c58eb8e2-other-session", "tasks")
        os.makedirs(other)
        write_text(os.path.join(other, "bold0001.output"), "first\nlast line of old job\n")
        now = time.time()
        live = self.path("tmpbase", "-proj", "d00d-live-session", "tasks")
        os.makedirs(live)
        main = os.path.join(self.projects(), "-fake", SID + ".jsonl")
        write_jsonl(main, [
            entry_tool_result("Command running in background with ID: bold0001. Output is being written to: %s/bold0001.output. You will be notified" % other, now - 30),
            entry_tool_result("Command running in background with ID: blive002. Output is being written to elsewhere", now - 20),
        ])
        job = self.fake_job("blive002", repo, live)
        self.wait_cwd(job.pid, repo)
        code, out, err, _ = self.inventory(repo, "--session-pid", str(os.getpid()), "--session-id", SID)
        self.assertEqual(code, 0, err)
        tasks = out.split("== Task files (this session)")[1].split("==")[0]
        self.assertNotIn("no task folder found", tasks)
        self.assertIn("ended  bash bold0001", tasks)
        self.assertIn("last: last line of old job", tasks)
        self.assertIn("ALIVE  bash blive002", tasks)

    def test_agents_running_idle_finished(self):
        repo = self.make_repo()
        self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        now = time.time()
        write_jsonl(os.path.join(sub, "agent-arun.jsonl"), [entry_assistant(now - 5)])
        write_json(os.path.join(sub, "agent-arun.meta.json"), {"description": "Runner"})
        write_jsonl(os.path.join(sub, "agent-aidle.jsonl"), [entry_assistant(now - 5, stop="end_turn")])
        write_json(os.path.join(sub, "agent-aidle.meta.json"), {"description": "Idler"})
        write_jsonl(os.path.join(sub, "agent-awoke.jsonl"), [entry_assistant(now - 9, stop="end_turn"), entry_delivery("PAUSE NOW", now - 2)])
        write_jsonl(os.path.join(sub, "agent-ahand.jsonl"), [entry_assistant(now - 5, tools=[("SubagentHandback", {"message": "r"})])])
        write_jsonl(os.path.join(sub, "agent-adone.jsonl"), [entry_assistant(now - 5, stop="tool_use")])
        write_json(os.path.join(sub, "agent-adone.meta.json"), {"description": "Done", "finished": True})
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r'ALIVE  agent arun  "Runner"  running')
        self.assertRegex(out, r'ALIVE  agent awoke')
        self.assertRegex(out, r'idle   agent aidle  "Idler"  turn ended')
        self.assertNotIn("adone", out)
        self.assertIn("(1 finished agent(s) not shown)", out)
        self.assertIn("agents running 2", out)
        self.assertRegex(out, r"idle   agent ahand  .*turn ended")
        self.assertIn("idle agents (turn ended, can be stopped): 2", out)

    def test_agent_stopped_by_taskstop_is_not_alive(self):
        repo = self.make_repo()
        self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        now = time.time()
        write_jsonl(os.path.join(sub, "agent-akill.jsonl"), [
            entry_assistant(now - 4, mid="k", tools=[("Bash", {"command": "sleep 4"})]),
            entry_tool_result("The user doesn't want to proceed with this tool use.", now - 2),
            entry_user("[Request interrupted by user for tool use]", now - 2, origin=None)])
        write_json(os.path.join(sub, "agent-akill.meta.json"), {"description": "Killed"})
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertNotIn("ALIVE  agent akill", out)
        self.assertIn("NOTHING ALIVE from this session", out)

    def test_killed_notification_in_main_transcript_ends_agent(self):
        repo = self.make_repo()
        self.fake_session()
        now = time.time()
        main = os.path.join(self.projects(), "-fake", SID + ".jsonl")
        note = {"type": "queue-operation", "operation": "enqueue", "timestamp": iso(now - 1),
                "content": "<task-notification>\n<task-id>anote</task-id>\n<status>killed</status>\n</task-notification>"}
        write_jsonl(main, [note], mode="a")
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        write_jsonl(os.path.join(sub, "agent-anote.jsonl"), [entry_assistant(now - 3, tools=[("Bash", {"command": "x"})])])
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertNotIn("ALIVE  agent anote", out)
        self.assertIn("(1 finished agent(s) not shown)", out)

    def test_background_job_started_by_subagent_is_counted(self):
        repo = self.make_repo()
        tdir = self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        write_jsonl(os.path.join(sub, "agent-abg.jsonl"), [
            entry_assistant(time.time() - 5, stop="end_turn"),
            entry_tool_result("Command running in background with ID: bsub0001. Output is being written to: x", time.time() - 6)])
        job = self.fake_job("bsub0001", repo, tdir)
        self.wait_cwd(job.pid, repo)
        args = ("--session-pid", str(os.getpid()), "--session-id", SID, "--tasks-dir", tdir)
        code, out, err, _ = self.inventory(repo, *args)
        self.assertRegex(out, r"ALIVE  task bsub0001 .*background, started by agent abg")
        self.assertIn("ALIVE  bash bsub0001", out)
        self.assertIn("STILL ALIVE from this session: 1 (background Bash 1", out)

    def test_calling_agent_is_marked_self_not_alive(self):
        repo = self.make_repo()
        self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        now = time.time()
        call = entry_assistant(now - 1, mid="c", tools=[("Bash", {"command": "python3 %s /r" % INVENTORY})])
        write_jsonl(os.path.join(sub, "agent-aself.jsonl"), [entry_assistant(now - 3, mid="b"), call])
        write_jsonl(os.path.join(sub, "agent-ainst.jsonl"), [entry_assistant(now - 1, mid="i", tools=[
            ("Bash", {"command": "cd /r && python3 ~/.claude/skills/pause-gracefully/scripts/inventory.py ."})])])
        done = entry_assistant(now - 4, mid="d", tools=[("Bash", {"command": "python3 %s /r" % INVENTORY})])
        write_jsonl(os.path.join(sub, "agent-aold.jsonl"), [done, entry_tool_result("START_EPOCH=1", now - 3),
                                                            entry_assistant(now - 2, mid="e", tools=[("Bash", {"command": "make"})])])
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertEqual(code, 0, err)
        self.assertIn('self   agent aself', out)
        self.assertIn('self   agent ainst', out)
        self.assertRegex(out, r"ALIVE  agent aold ")
        self.assertIn("agents running 1", out)

    def test_other_sessions_on_repo_are_marked_not_ours(self):
        repo = self.make_repo()
        holder = self.spawn(["sleep", "60"], self.tmp)
        write_json(os.path.join(self.sessions(), "%d.json" % holder.pid), {"pid": holder.pid, "sessionId": "other-sid", "cwd": os.path.join(repo), "name": "mate-1", "status": "busy"})
        write_json(os.path.join(self.sessions(), "999999.json"), {"pid": 999999, "sessionId": "dead", "cwd": repo, "name": "ghost"})
        code, out, err, _ = self.inventory(repo)
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"other  session mate-1  pid %d  busy  cwd .*\[not ours unless you started it\]" % holder.pid)
        self.assertNotIn("ghost", out)
        self.assertIn("other sessions / teammates on this repo: 1", out)

    def test_team_members_listed(self):
        repo = self.make_repo()
        teams = self.path("teams")
        os.makedirs(os.path.join(teams, "alpha"))
        write_json(os.path.join(teams, "alpha", "config.json"), {"leadSessionId": SID, "members": [{"name": "lead"}, {"name": "worker-a", "agentId": "w1"}]})
        os.makedirs(os.path.join(teams, "beta"))
        write_json(os.path.join(teams, "beta", "config.json"), {"leadSessionId": "someone-else", "members": [{"name": "stranger"}]})
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--teams-dir", teams)
        self.assertIn("team alpha  member worker-a  agentId=w1", out)
        self.assertNotIn("stranger", out)

    def test_git_state(self):
        repo = self.make_repo()
        write_text(os.path.join(repo, "a.txt"), "x")
        code, out, err, _ = self.inventory(repo)
        git = out.split("== Git")[1].split("==")[0]
        self.assertRegex(git, r"branch .+, 1 uncommitted path\(s\)")

    def test_call_moved_to_background_after_timeout_is_alive_then_ended(self):
        repo = self.make_repo()
        tdir = self.path("tasks")
        os.makedirs(tdir)
        now = time.time()
        call = entry_assistant(now - 200, mid="m1", tools=[("Bash", {"command": "npm run build"})])
        call["message"]["content"][0]["id"] = "tu1"
        moved = entry_tool_result(
            "Command did not complete within its 120s timeout and was moved to the background (ID: bto00001). "
            "Output is being written to: %s/bto00001.output. You will be notified when it completes." % tdir, now - 80, "tu1")
        write_jsonl(os.path.join(self.projects(), "-fake", SID + ".jsonl"), [call, moved])
        job = self.fake_job("bto00001", repo, tdir)
        self.wait_cwd(job.pid, repo)
        args = ("--session-pid", str(os.getpid()), "--session-id", SID, "--tasks-dir", tdir)
        code, out, err, _ = self.inventory(repo, *args)
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"ALIVE  task bto00001 .*  background  ")
        self.assertIn("ALIVE  bash bto00001", out)
        self.assertIn("STILL ALIVE from this session: 1 (background Bash 1, agents running 0)", out)
        os.killpg(job.pid, 9)
        job.wait()
        code, out, err, _ = self.inventory(repo, *args)
        self.assertIn("ended  bash bto00001", out)
        self.assertIn("cmd: npm run build", out)
        self.assertIn("NOTHING ALIVE from this session", out)

    def test_all_five_background_wordings_are_counted(self):
        repo = self.make_repo()
        tdir = self.path("tasks")
        os.makedirs(tdir)
        now = time.time()
        wordings = {
            "bexplic1": "Command running in background with ID: %s. Output is being written to: %s.",
            "btimeou2": "Command did not complete within its 120s timeout and was moved to the background (ID: %s). Output is being written to: %s.",
            "bafter03": "Command was moved to the background (ID: %s) after running for 45s. Output is being written to: %s.",
            "bdelivr4": "Command was moved to the background (ID: %s) so that a message that arrived while it was running can reach you; it was not interrupted. Output is being written to: %s.",
            "bctrlb05": "Command was manually backgrounded by user with ID: %s. Output is being written to: %s.",
        }
        entries = []
        for i, (tid, text) in enumerate(sorted(wordings.items())):
            call = entry_assistant(now - 60 + i, mid="m%d" % i, tools=[("Bash", {"command": "work %s" % tid})])
            call["message"]["content"][0]["id"] = "tu%d" % i
            entries += [call, entry_tool_result(text % (tid, os.path.join(tdir, tid + ".output")), now - 50 + i, "tu%d" % i)]
        write_jsonl(os.path.join(self.projects(), "-fake", SID + ".jsonl"), entries)
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        write_jsonl(os.path.join(sub, "agent-actrlb.jsonl"), [
            entry_tool_result(wordings["bctrlb05"] % ("bsubctl6", os.path.join(tdir, "bsubctl6.output")), now - 40),
            entry_assistant(now - 39, mid="s", stop="end_turn")])
        jobs = [self.fake_job(tid, repo, tdir) for tid in list(wordings) + ["bsubctl6"]]
        for j in jobs:
            self.wait_cwd(j.pid, repo)
        code, out, err, _ = self.inventory(repo, "--session-pid", str(os.getpid()), "--session-id", SID, "--tasks-dir", tdir)
        self.assertEqual(code, 0, err)
        self.assertNotIn("foreground call", out)
        for tid in wordings:
            self.assertRegex(out, r"ALIVE  task %s .*  background  " % tid)
            self.assertIn("ALIVE  bash %s" % tid, out)
        self.assertRegex(out, r"ALIVE  task bsubctl6 .*background, started by agent actrlb")
        self.assertIn("STILL ALIVE from this session: 6 (background Bash 6, agents running 0)", out)

    def test_git_status_does_not_rewrite_index_of_repo_or_worktrees(self):
        repo = self.make_repo()
        git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-C", repo]
        write_text(os.path.join(repo, "a.txt"), "same\n")
        subprocess.run(git + ["add", "a.txt"], check=True)
        subprocess.run(git + ["commit", "-q", "-m", "init"], check=True)
        wt = self.path("wt")
        subprocess.run(git + ["worktree", "add", "-q", wt, "-b", "side"], check=True)
        later = time.time() + 5
        for base in (repo, wt):
            os.utime(os.path.join(base, "a.txt"), (later, later))
        indexes = [os.path.join(repo, ".git", "index"), os.path.join(repo, ".git", "worktrees", "wt", "index")]
        before = [read_bytes(p) for p in indexes]
        code, out, err, _ = self.inventory(repo)
        self.assertEqual(code, 0, err)
        self.assertIn("worktree %s [side] 0 uncommitted path(s)" % wt, out)
        after = [read_bytes(p) for p in indexes]
        self.assertEqual(before[0], after[0], "repo index rewritten")
        self.assertEqual(before[1], after[1], "worktree index rewritten")

    def test_pending_command_that_only_mentions_inventory_test_is_running(self):
        repo = self.make_repo()
        self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        now = time.time()
        write_jsonl(os.path.join(sub, "agent-apytest.jsonl"), [
            entry_assistant(now - 2, mid="p", tools=[("Bash", {"command": "python3 -m pytest tests/test_inventory.py -x"})])])
        write_jsonl(os.path.join(sub, "agent-aother.jsonl"), [
            entry_assistant(now - 2, mid="q", tools=[("Bash", {"command": "python3 /elsewhere/tools/inventory.py --all"})])])
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"ALIVE  agent apytest ")
        self.assertRegex(out, r"ALIVE  agent aother ")
        self.assertNotIn("self   agent", out)
        self.assertIn("agents running 2", out)

    def test_without_harness_job_only_an_interpreter_running_the_script_is_self(self):
        repo = self.make_repo()
        self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        now = time.time()
        pending = {
            "acat": "cat %s" % INVENTORY,
            "agitdiff": "git diff -- skills/pause-gracefully/scripts/inventory.py",
            "agrep": "grep -n SELF %s | head" % INVENTORY,
            "aredir": "python3 %s>%s" % (INVENTORY, self.path("out.txt")),
            "avar": "S=%s; /usr/bin/python3 $S/inventory.py ." % SCRIPTS,
            "acd": "cd %s && python3 -u inventory.py . 2>&1 | tail -5" % SCRIPTS,
            "atimed": "/usr/bin/time -p python3 skills/pause-gracefully/scripts/inventory.py .",
        }
        for i, (aid, cmd) in enumerate(sorted(pending.items())):
            write_jsonl(os.path.join(sub, "agent-%s.jsonl" % aid), [
                entry_assistant(now - 2, mid="p%d" % i, tools=[("Bash", {"command": cmd})])])
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertEqual(code, 0, err)
        for aid in ("acat", "agitdiff", "agrep"):
            self.assertRegex(out, r"ALIVE  agent %s " % aid)
        for aid in ("aredir", "avar", "acd", "atimed"):
            self.assertIn("self   agent %s" % aid, out)
        self.assertIn("agents running 3", out)

    def test_calling_agent_found_by_its_exact_command_under_a_harness_job(self):
        repo = self.make_repo()
        tdir = self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        forms = {
            "plain": "true /x/shell-snapshots/snapshot-zsh-test.sh && eval '%s' < /dev/null && pwd -P >| " + self.path("cwd1"),
            "heredoc": "true /x/shell-snapshots/snapshot-zsh-test.sh && eval '%s' && pwd -P >| " + self.path("cwd2"),
        }
        for form, template in forms.items():
            out_file = self.path("inv-out-%s.txt" % form)
            cmd = 'cd %s && S=. &&\n\t"%s" "$S"/inventory.py %s --session-id %s --projects %s --sessions-dir %s --tasks-dir %s >"%s"' % (
                SCRIPTS, sys.executable, repo, SID, self.projects(), self.sessions(), tdir, out_file)
            now = time.time()
            write_jsonl(os.path.join(sub, "agent-acaller.jsonl"), [entry_assistant(now - 2, mid="c", tools=[("Bash", {"command": cmd})])])
            write_jsonl(os.path.join(sub, "agent-aother.jsonl"), [
                entry_assistant(now - 2, mid="o", tools=[("Bash", {"command": "python3 %s /r" % INVENTORY})])])
            write_jsonl(os.path.join(sub, "agent-acat.jsonl"), [entry_assistant(now - 2, mid="k", tools=[("Bash", {"command": "cat %s" % INVENTORY})])])
            job = self.spawn(["/bin/sh", "-c", template % cmd.replace("'", "'\"'\"'")], self.tmp, env=self.env)
            self.assertEqual(job.wait(timeout=60), 0, form)
            with open(out_file, encoding="utf-8") as f:
                out = f.read()
            self.assertIn("self   agent acaller", out, form)
            self.assertRegex(out, r"ALIVE  agent aother ")
            self.assertRegex(out, r"ALIVE  agent acat ")
            self.assertIn("agents running 2", out, form)

    def test_idle_agent_with_huge_line_after_turn_end_stays_idle(self):
        repo = self.make_repo()
        self.fake_session()
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        now = time.time()
        big = {"type": "attachment", "timestamp": iso(now - 59), "attachment": {"type": "skill_listing", "content": "x" * 200000}}
        write_jsonl(os.path.join(sub, "agent-abig.jsonl"), [
            entry_assistant(now - 70, mid="w", tools=[("Bash", {"command": "make"})]),
            entry_tool_result("ok", now - 65),
            entry_assistant(now - 60, stop="end_turn", mid="e", text="done"), big])
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", self.path("tasks"))
        self.assertEqual(code, 0, err)
        self.assertRegex(out, r"idle   agent abig ")
        self.assertIn("NOTHING ALIVE from this session", out)

    def test_non_object_and_odd_lines_do_not_crash(self):
        repo = self.make_repo()
        tdir = self.fake_session(["bodd0001"])
        main = os.path.join(self.projects(), "-fake", SID + ".jsonl")
        with open(main, "a") as f:
            f.write('[1,2]\nnull\n"text"\n{"type": "user", "origin": "human", "message": {"content": [{"type": "text", "text": null}]}}\n')
        sub = os.path.join(self.projects(), "-fake", SID, "subagents")
        os.makedirs(sub)
        with open(os.path.join(sub, "agent-aodd.jsonl"), "w") as f:
            f.write('[1,2]\nnull\n{"type": "user", "message": {"content": [{"type": "text", "text": null}]}}\n')
            f.write('{"type": "assistant", "message": "plain", "timestamp": 5}\n')
        code, out, err, _ = self.inventory(repo, "--session-id", SID, "--tasks-dir", tdir)
        self.assertEqual(code, 0, err)
        self.assertIn("== Summary", out)

    def broken_tool(self, name):
        bindir = self.path("fakebin")
        os.makedirs(bindir, exist_ok=True)
        tool = os.path.join(bindir, name)
        write_text(tool, "#!/bin/sh\necho broken >&2\nexit 1\n")
        os.chmod(tool, 0o755)
        env = dict(self.env)
        env["PATH"] = bindir + os.pathsep + env.get("PATH", "")
        return env

    def test_failing_ps_is_reported_not_shown_as_nothing(self):
        repo = self.make_repo()
        tdir = self.fake_session(["bps00001"])
        write_text(os.path.join(tdir, "bps00001.output"), "line\n")
        code, out, err, _ = self.script("inventory.py", repo, "--projects", self.projects(), "--sessions-dir", self.sessions(),
                                        "--session-pid", str(os.getpid()), "--session-id", SID, "--tasks-dir", tdir, env=self.broken_tool("ps"))
        self.assertEqual(code, 0, err)
        jobs = out.split("== Harness Bash jobs (this session)")[1].split("==")[0]
        self.assertNotIn("none", jobs)
        self.assertIn("UNKNOWN: could not read the process table (ps failed)", jobs)
        self.assertNotIn("ended  bash bps00001", out)
        self.assertIn("UNKNOWN bash bps00001", out)
        detached = out.split("== Detached jobs with cwd in repo")[1].split("==")[0]
        self.assertNotIn("none", detached)
        summary = out.split("== Summary")[1]
        self.assertNotIn("NOTHING ALIVE", out)
        self.assertIn("UNKNOWN whether anything is alive", summary)
        self.assertIn("process table could not be read (ps failed)", summary)

    def test_failing_lsof_is_reported_not_shown_as_nothing(self):
        repo = self.make_repo()
        inside = self.spawn(["sleep", "60"], repo)
        code, out, err, _ = self.script("inventory.py", repo, "--projects", self.projects(), "--sessions-dir", self.sessions(),
                                        env=self.broken_tool("lsof"))
        self.assertEqual(code, 0, err)
        detached = out.split("== Detached jobs with cwd in repo")[1].split("==")[0]
        self.assertNotIn("none", detached)
        self.assertIn("UNKNOWN: could not read working directories (lsof failed)", detached)
        summary = out.split("== Summary")[1]
        self.assertNotIn("NOTHING ALIVE", out)
        self.assertIn("working directories could not be read (lsof failed)", summary)
        inside.kill()
        inside.wait()

    def test_not_a_git_repo(self):
        plain = self.path("plain")
        os.makedirs(plain)
        code, out, err, _ = self.inventory(plain)
        self.assertEqual(code, 0, err)
        self.assertIn("not a git repository", out)


if __name__ == "__main__":
    unittest.main()
