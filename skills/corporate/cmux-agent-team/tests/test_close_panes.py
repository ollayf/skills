import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))
import close_panes as C
import pane_record as R

WORKSPACE = "00000000-0000-4000-8000-00000000000A"
OTHER_WORKSPACE = "00000000-0000-4000-8000-00000000000B"
LEAD = "00000000-0000-4000-8000-00000000000C"
A = "11111111-2222-3333-4444-555555555555"
B = "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"
NEW = "99999999-8888-7777-6666-555555555555"
NEW2 = "77777777-8888-7777-6666-555555555555"
SESSION_A = "0c0ffee0-1111-4222-8333-944445555666"
SESSION_B = "0dec0de0-2222-4333-8444-955556666777"

IDLE = """ ▝▝   ▝▝   ~/work/alpha
❯ Earlier prompt that was sent
⏺ All done. Final report follows.
✻ Worked for 3m · done 12:36 AM
──────────────────────────────────────────────────────────────── alpha ─
❯
────────────────────────────────────────────────────────────────────────
  Opus · effort high  │  context █░░░░░░░░░ 61k/1.0M tokens 12%
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
WORKING = IDLE.replace("(shift+tab to cycle)", "(shift+tab to cycle) · esc to interrupt")
DRAFT = IDLE.replace("\n❯\n", "\n❯ please also check the\n  second thing\n")
PERMISSION = """❯ Use the Write tool
⏺ Write(hello.txt)
────────────────────────────────────────────────────────────────────────
 Create file
 Do you want to create hello.txt?
 ❯ 1. Yes
   2. Yes, and switch to accept edits
   3. No
 Esc to cancel · Tab to amend
"""
QUOTED = IDLE.replace("All done. Final report follows.", "The footer said esc to interrupt. Do you want to merge?")
CODEX_IDLE = """  >_ OpenAI Codex (v0.172.0)
› Reply with the single word: ready
• ready
  Worked for 2s • 12:37 AM
› Ask Codex to do anything

  GPT-5.6-Luna xhigh · ~/work/beta
  ← for agents · ? for shortcuts
"""
CODEX_DRAFT = CODEX_IDLE.replace("› Ask Codex to do anything", "› fix the other bug too")
CODEX_WORKING = CODEX_IDLE.replace("  Worked for 2s • 12:37 AM", "• Working (5s • esc to interrupt)")
SHELL = "user@host alpha % sleep 3000\n"
LIVE_IDLE = """  The report is in agents-workspace/REPORT.md.
✻ Worked for 4m 2s · done 9:41 AM
──────────────────────────────────────────────────────────────── demo-stream ─
❯
──────────────────────────────────────────────────────────────────────────────
  Opus · effort high  │  context █████░░░░░ 250k/1.0M tokens 50%
  5-hour ██░░░░░░░░  20% resets 10:00  │  weekly █████░░░░░  50% resets Mon…
  ⏵⏵ auto mode on (shift+tab to cycle)
"""
LIVE_IDLE_LATER = LIVE_IDLE.replace("250k/1.0M tokens 50%", "251k/1.0M tokens 50%")
SHORT_PANE_WORKING = """⏺ Bash(python3 -c "import time; time.sleep(30)")
  Sleeping 30 seconds in foreground · 12s
  ⎿  $ python3 -c "import time; time.sleep(30)" (12s)
     (ctrl+b to run in background)
✽ Thinking… (14s · ↓ 120 tokens)
──────────────────────────────────────────────────────────────── demo-stream ─
❯
──────────────────────────────────────────────────────────────────────────────
  Haiku · effort low  │  context ██░░░░░░░░ 50k/1.0M tokens 10%
"""
SCROLLED_DRAFT = """❯ Reply with the single word: ready
⏺ ready
✻ Worked for 1s · done 9:45 AM
─── ↑ 1 more ─────────────────────────────────────────────────────── demo-stream ─
  run the slow check in the foreground: python3 -c "import time; time.sleep(30)"
  then reply done
──────────────────────────────────────────────────────────────────────────────
  Haiku · effort low  │  context █░░░░░░░░░ 40k/1.0M tokens 4%
"""

STAND_IN = r'''#!/usr/bin/env python3
import json, os, sys
state_path = os.environ["STAND_IN_STATE"]
with open(os.environ["STAND_IN_LOG"], "a") as log:
    log.write(json.dumps(sys.argv[1:]) + "\n")
state = json.load(open(state_path))
args = sys.argv[1:]
while args and args[0] in ("--json", "--id-format"):
    args = args[2:] if args[0] == "--id-format" else args[1:]
def opt(name):
    return args[args.index(name) + 1] if name in args else None
def where(surface):
    for ws, panes in state["workspaces"].items():
        for pane in panes:
            if surface in pane["surfaces"]:
                return ws, pane
    return None, None
cmd = args[:2] if args[:1] == ["sessions"] else args[:1]
if cmd == ["tree"]:
    ws = opt("--workspace")
    if ws not in state["workspaces"]:
        print("Error: not_found: Workspace not found", file=sys.stderr); sys.exit(1)
    panes = state["workspaces"][ws]
    out = {"windows": [{"workspaces": [
        {"id": ws, "panes": [{"id": p["id"], "surfaces": [{"id": s, "title": "t"} for s in p["surfaces"]]}
                             for p in panes]}]}]}
    print(json.dumps(out)); sys.exit(0)
if cmd == ["sessions", "list"]:
    found = [x for x in state["sessions"].get(opt("--surface"), []) if x.get("workspace_id") == opt("--workspace")]
    print(json.dumps({"sessions": found})); sys.exit(0)
if cmd == ["read-screen"]:
    ws, pane = where(opt("--surface"))
    if ws != opt("--workspace"):
        print("Error: invalid_params: Surface is not a terminal", file=sys.stderr); sys.exit(1)
    screen = state["screens"].get(opt("--surface"), "")
    if isinstance(screen, list):
        if len(screen) > 1 and "--lines" not in args:
            state["screens"][opt("--surface")] = screen[1:]
            json.dump(state, open(state_path, "w"))
        screen = screen[0]
    sys.stdout.write(screen); sys.exit(0)
if cmd == ["close-surface"]:
    surface = opt("--surface")
    ws, pane = where(surface)
    if not surface or ws != opt("--workspace"):
        print("Error: Surface not found: %s" % surface, file=sys.stderr); sys.exit(1)
    mode = state.get("close", {}).get(surface, "ok")
    if mode == "refuse":
        print("Error: permission_denied: closing is disabled", file=sys.stderr); sys.exit(1)
    if "--force" not in args:
        print("Error: confirmation_required: Surface has a running process; retry with force=true", file=sys.stderr); sys.exit(1)
    if mode != "stays":
        pane["surfaces"].remove(surface)
        json.dump(state, open(state_path, "w"))
    print("OK surface:1 workspace:1"); sys.exit(0)
print("unexpected command: %s" % " ".join(sys.argv[1:]), file=sys.stderr)
sys.exit(9)
'''


class ClosePanesCase(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="close-panes-")).resolve()
        self.addCleanup(shutil.rmtree, str(self.root), True)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        (self.bin / "cmux").write_text(STAND_IN)
        (self.bin / "cmux").chmod(0o755)
        self.scripts = self.root / "scripts"
        self.scripts.mkdir()
        for name in ("close_panes.py", "pane_record.py"):
            shutil.copy(str(SCRIPTS / name), str(self.scripts / name))
        self.home = self.root / "home"
        self.home.mkdir()
        self.state_path = self.root / "state.json"
        self.log_path = self.root / "cmux.log"
        self.log_path.write_text("")
        self.main = self.root / "main"
        self.record_path = R.path_for(self.main, "2026-12-06", "demo")
        self.record = R.new("demo", WORKSPACE, LEAD)
        self.state = {"workspaces": {WORKSPACE: [{"id": "P-LEAD", "surfaces": [LEAD]}]},
                      "sessions": {}, "screens": {}, "close": {}}
        self.caller = LEAD

    def tree(self, name):
        path = self.root / name
        path.mkdir(exist_ok=True)
        return str(path)

    def transcript(self, session_id, lines):
        folder = self.home / ".claude" / "projects" / "-work"
        folder.mkdir(parents=True, exist_ok=True)
        path = folder / (session_id + ".jsonl")
        path.write_text("".join(json.dumps(item) + "\n" for item in lines))
        return str(path)

    def add(self, stream, surface, screen=IDLE, agent="claude", lifecycle="idle", name=None, folder=None,
            session_id=SESSION_A, workspace=WORKSPACE, transcript=None, extra_args=None, live=True):
        worktree = self.tree("wt-" + stream)
        R.add_pane(self.record, stream=stream, branch="feat/" + stream, worktree=worktree, surface_id=surface,
                   session_name=stream, agent=agent, opened_at="2026-12-06T10:00:00Z")
        if live:
            self.place(surface, screen, agent=agent, lifecycle=lifecycle, name=stream if name is None else name,
                       folder=folder or worktree, session_id=session_id, workspace=workspace,
                       transcript=transcript, extra_args=extra_args)
        return worktree

    def place(self, surface, screen, agent="claude", lifecycle="idle", name="alpha", folder="/nowhere",
              session_id=SESSION_A, workspace=WORKSPACE, transcript=None, extra_args=None):
        runtime = "idle"
        self.state["workspaces"].setdefault(workspace, []).append({"id": "P-" + surface[:4], "surfaces": [surface]})
        self.state["screens"][surface] = screen
        args = ["/opt/example/bin/" + agent] + (extra_args or ["--model", "opus"])
        if agent == "claude" and name:
            args += ["-n", name]
        self.state["sessions"][surface] = [{
            "agent": agent, "session_id": session_id, "surface_id": surface, "workspace_id": workspace,
            "launch_working_directory": folder, "cwd": folder, "launch_arguments": args,
            "agent_lifecycle": lifecycle, "runtime_status": runtime, "active_prompt_turn_id": None,
            "active_for_surface": True, "updated_at_unix": 1,
            "transcript_path": transcript or ""}]

    def run_script(self, *args, layout=None):
        R.save(self.record_path, self.record)
        self.state_path.write_text(json.dumps(self.state))
        if layout is not None:
            (self.scripts / "layout.py").write_text(layout)
        env = dict(os.environ, PATH="%s:%s" % (self.bin, os.environ.get("PATH", "")), HOME=str(self.home),
                   STAND_IN_STATE=str(self.state_path), STAND_IN_LOG=str(self.log_path),
                   PYTHONDONTWRITEBYTECODE="1")
        for key in ("CMUX_SURFACE_ID", "CLAUDE_CONFIG_DIR", "CODEX_HOME"):
            env.pop(key, None)
        if self.caller:
            env["CMUX_SURFACE_ID"] = self.caller
        argv = [sys.executable, str(self.scripts / "close_panes.py")] + list(args)
        if "--record" not in args:
            argv += ["--record", str(self.record_path)]
        proc = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env)
        self.state = json.loads(self.state_path.read_text())
        self.record = R.load(self.record_path)
        return proc.returncode, proc.stdout.decode(), proc.stderr.decode()

    def calls(self):
        return [json.loads(line) for line in self.log_path.read_text().splitlines() if line]

    def closes(self):
        return [c for c in self.calls() if "close-surface" in c]

    def tearDown(self):
        for call in self.calls():
            for verb in ("send", "send-key", "paste", "send-panel", "send-key-panel", "focus-pane",
                         "focus-panel", "select-workspace"):
                self.assertNotIn(verb, call)
        for call in self.calls():
            self.assertIn("--workspace", call)
            self.assertTrue(R.UUID.fullmatch(call[call.index("--workspace") + 1]))
        for call in self.closes():
            self.assertTrue(R.UUID.fullmatch(call[call.index("--surface") + 1]))


class CheckTests(ClosePanesCase):
    def test_idle_pane_is_close_and_nothing_changes(self):
        self.add("alpha", A)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("CLOSE    alpha  " + A, out)
        self.assertIn("close_panes.py close --record", out)
        self.assertEqual(self.closes(), [])
        self.assertEqual(R.find(self.record, "alpha")["state"], "open")

    def test_still_working_on_screen_is_kept(self):
        self.add("alpha", A, screen=WORKING)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 1)
        self.assertIn("KEEP     alpha", out)
        self.assertIn("still working", out)

    def test_running_without_a_session_record_believes_cmux(self):
        self.add("alpha", A, lifecycle="running")
        _, out, _ = self.run_script("check")
        self.assertIn("KEEP", out)
        self.assertIn("cmux reports it running; the screen looks idle, but there is no session record", out)
        self.assertIn("cmux is believed", out)

    def test_text_in_the_input_box_is_kept(self):
        self.add("alpha", A, screen=DRAFT)
        _, out, _ = self.run_script("check")
        self.assertIn("KEEP", out)
        self.assertIn("text is waiting in its input box: 'please also check the second thing'", out)

    def test_permission_prompt_on_screen_is_kept(self):
        self.add("alpha", A, screen=PERMISSION)
        _, out, _ = self.run_script("check")
        self.assertIn("KEEP", out)
        self.assertIn("a permission or question prompt is on screen", out)

    def test_needs_input_without_a_session_record_is_kept(self):
        self.add("alpha", A, lifecycle="needsInput")
        _, out, _ = self.run_script("check")
        self.assertIn("KEEP", out)
        self.assertIn("cmux reports it needs input", out)

    def test_words_quoted_in_the_transcript_do_not_keep_an_idle_pane(self):
        self.add("alpha", A, screen=QUOTED)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("CLOSE", out)

    def test_plain_shell_without_an_agent_is_kept(self):
        self.add("alpha", A, screen=SHELL)
        del self.state["sessions"][A]
        _, out, _ = self.run_script("check")
        self.assertIn("no agent session is recorded for this pane", out)

    def test_no_input_box_is_kept(self):
        self.add("alpha", A, screen=SHELL)
        _, out, _ = self.run_script("check")
        self.assertIn("no idle agent input box on screen", out)

    def test_folder_mismatch_is_asked(self):
        self.add("alpha", A, folder="/somewhere/else")
        _, out, _ = self.run_script("check")
        self.assertIn("its session runs in /somewhere/else", out)
        self.assertIn("ask the user", out)

    def test_name_mismatch_is_asked(self):
        self.add("alpha", A, name="beta")
        _, out, _ = self.run_script("check")
        self.assertIn("its session is named 'beta'", out)

    def test_not_found_when_id_is_gone_and_nothing_matches(self):
        self.add("alpha", A, live=False)
        self.place(NEW, IDLE, name="other", folder="/elsewhere")
        _, out, _ = self.run_script("check")
        self.assertIn("not found: its recorded id is not in the recorded workspace", out)

    def test_stale_id_with_one_match_is_close(self):
        worktree = self.add("alpha", A, live=False)
        self.place(NEW, IDLE, name="alpha", folder=worktree)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("CLOSE    alpha  " + NEW, out)
        self.assertIn("found by session name and folder", out)

    def test_stale_id_with_two_matches_is_kept(self):
        worktree = self.add("alpha", A, live=False)
        self.place(NEW, IDLE, name="alpha", folder=worktree)
        self.place(NEW2, IDLE, name="alpha", folder=worktree)
        _, out, _ = self.run_script("check")
        self.assertIn("more than one match", out)

    def test_stale_id_never_matches_the_leads_surface(self):
        worktree = self.add("alpha", A, live=False)
        self.state["sessions"][LEAD] = [{
            "agent": "claude", "session_id": SESSION_A, "surface_id": LEAD, "workspace_id": WORKSPACE,
            "launch_working_directory": worktree, "launch_arguments": ["claude", "-n", "alpha"],
            "agent_lifecycle": "idle", "active_for_surface": True}]
        self.state["screens"][LEAD] = IDLE
        _, out, _ = self.run_script("check")
        self.assertIn("not found", out)
        self.assertNotIn(LEAD, [c[-1] for c in self.calls() if "read-screen" in c])

    def test_an_empty_surface_id_never_reaches_cmux(self):
        worktree = self.add("alpha", A, live=False)
        self.place("", IDLE, name="alpha", folder=worktree)
        _, out, _ = self.run_script("check")
        self.assertIn("not found", out)
        for call in self.calls():
            if "--surface" in call:
                self.assertTrue(call[call.index("--surface") + 1])
        with self.assertRaises(C.Refused):
            C.require_uuid("", "surface")

    def test_the_callers_own_surface_is_refused(self):
        self.add("alpha", A)
        self.caller = A
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 1)
        self.assertIn("it is the Lead's own surface", out)

    def test_pane_in_another_workspace_is_kept(self):
        self.add("alpha", A, workspace=OTHER_WORKSPACE)
        _, out, _ = self.run_script("check")
        self.assertIn("not in the recorded workspace (closed, or moved to another workspace)", out)
        self.assertNotIn(OTHER_WORKSPACE, json.dumps(self.calls()))

    def test_recorded_workspace_gone_is_kept(self):
        self.add("alpha", A)
        self.state["workspaces"] = {OTHER_WORKSPACE: self.state["workspaces"].pop(WORKSPACE)}
        _, out, _ = self.run_script("check")
        self.assertIn("recorded workspace %s is not open" % WORKSPACE, out)

    def test_stream_not_in_the_record_is_refused(self):
        self.add("alpha", A)
        code, out, _ = self.run_script("check", "--stream", "ghost")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED  ghost", out)

    def test_codex_placeholder_counts_as_empty_and_draft_is_kept(self):
        self.add("beta", B, agent="codex", screen=CODEX_IDLE, session_id=SESSION_B)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("session name not checked", out)
        self.state["screens"][B] = CODEX_DRAFT
        _, out, _ = self.run_script("check")
        self.assertIn("text is waiting in its input box: 'fix the other bug too'", out)
        self.state["screens"][B] = CODEX_WORKING
        _, out, _ = self.run_script("check")
        self.assertIn("still working", out)

    def test_bad_record_exits_2(self):
        self.record_path.parent.mkdir(parents=True, exist_ok=True)
        bad = self.record_path.parent / "bad.panes.json"
        bad.write_text("{")
        code, _, err = self.run_script("check", "--record", str(bad))
        self.assertEqual(code, 2)
        self.assertIn("not valid JSON", err)


class CloseTests(ClosePanesCase):
    def claude_transcript(self):
        return self.transcript(SESSION_A, [
            {"type": "user", "message": {"role": "user", "content": "go"}},
            {"type": "assistant", "isSidechain": False, "message": {"id": "m1", "content": [
                {"type": "text", "text": "Working on it."}]}},
            {"type": "assistant", "isSidechain": True, "message": {"id": "s1", "content": [
                {"type": "text", "text": "subagent chatter"}]}},
            {"type": "assistant", "isSidechain": False, "message": {"id": "m2", "content": [
                {"type": "text", "text": "Verdict: ready."}]}},
            {"type": "assistant", "isSidechain": False, "message": {"id": "m2", "content": [
                {"type": "tool_use", "name": "Bash"}]}},
            {"type": "assistant", "isSidechain": False, "message": {"id": "m2", "content": [
                {"type": "text", "text": "Commits: 1."}]}},
            {"type": "custom-title", "customTitle": "alpha"},
        ])

    def test_forced_close_saves_message_and_reopen_command(self):
        worktree = self.add("alpha", A, transcript=self.claude_transcript(),
                            extra_args=["--model", "opus", "--effort", "high", "--permission-mode", "auto",
                                        "--session-id", SESSION_A, "--settings", "/x.json", "the prompt"])
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 0, out)
        self.assertIn("CLOSED   alpha", out)
        self.assertEqual(self.closes(), [["close-surface", "--workspace", WORKSPACE, "--surface", A, "--force"]])
        pane = R.find(self.record, "alpha")
        self.assertEqual(pane["state"], "closed")
        self.assertEqual(pane["resume"], "cd -- %s && claude --resume %s --model opus --effort high "
                                         "--permission-mode auto -n alpha" % (worktree, SESSION_A))
        saved = Path(pane["final_message"])
        self.assertEqual(saved.parent, self.record_path.parent / "team-2026-12-06-demo.final")
        text = saved.read_text()
        self.assertIn("Verdict: ready.\n\nCommits: 1.", text)
        self.assertNotIn("Working on it.", text)
        self.assertNotIn("subagent chatter", text)
        self.assertIn("taken from: session record", text)
        self.assertIn("rebalance: skipped", out)

    def test_close_checks_again_and_keeps_a_busy_pane(self):
        self.add("alpha", A, screen=WORKING)
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 1)
        self.assertIn("KEEP", out)
        self.assertEqual(self.closes(), [])
        self.assertEqual(R.find(self.record, "alpha")["state"], "open")

    def test_close_keeps_a_pane_with_a_draft_while_closing_another(self):
        self.add("alpha", A, transcript=self.claude_transcript())
        self.add("beta", B, screen=DRAFT, session_id=SESSION_B)
        code, out, _ = self.run_script("close", "--stream", "alpha", "--stream", "beta")
        self.assertEqual(code, 1)
        self.assertEqual([c[4] for c in self.closes()], [A])
        self.assertEqual(R.find(self.record, "beta")["state"], "open")

    def test_close_needs_a_stream(self):
        self.add("alpha", A)
        code, _, err = self.run_script("close")
        self.assertEqual(code, 2)
        self.assertIn("needs at least one --stream", err)

    def test_close_refuses_a_stream_not_in_the_record(self):
        self.add("alpha", A)
        code, out, _ = self.run_script("close", "--stream", "ghost")
        self.assertEqual(code, 1)
        self.assertIn("REFUSED  ghost", out)
        self.assertEqual(self.closes(), [])

    def test_close_refuses_the_callers_surface(self):
        self.add("alpha", A)
        self.caller = A
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 1)
        self.assertIn("Lead's own surface", out)
        self.assertEqual(self.closes(), [])

    def test_refused_by_cmux_prints_the_command_and_keeps_the_record_open(self):
        self.add("alpha", A, transcript=self.claude_transcript())
        self.state["close"][A] = "refuse"
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 1)
        self.assertIn("FAILED", out)
        self.assertIn("cmux close-surface --workspace %s --surface %s --force" % (WORKSPACE, A), out)
        self.assertEqual(R.find(self.record, "alpha")["state"], "open")

    def test_surface_still_there_after_ok_is_a_failure(self):
        self.add("alpha", A, transcript=self.claude_transcript())
        self.state["close"][A] = "stays"
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 1)
        self.assertIn("still there", out)
        self.assertEqual(R.find(self.record, "alpha")["state"], "open")

    def test_stale_id_close_targets_the_one_match(self):
        worktree = self.add("alpha", A, live=False)
        self.place(NEW, IDLE, name="alpha", folder=worktree, transcript=self.claude_transcript())
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 0, out)
        self.assertEqual([c[4] for c in self.closes()], [NEW])
        self.assertEqual(R.find(self.record, "alpha")["surface_id"], NEW)

    def test_final_message_falls_back_to_the_screen(self):
        self.add("alpha", A)
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 0, out)
        text = Path(R.find(self.record, "alpha")["final_message"]).read_text()
        self.assertIn("the pane's screen", text)
        self.assertIn("All done. Final report follows.", text)

    def test_codex_close_records_its_final_message_and_resume(self):
        folder = self.home / ".codex" / "sessions" / "2026" / "12" / "06"
        folder.mkdir(parents=True)
        rollout = folder / ("rollout-2026-12-06T00-37-38-%s.jsonl" % SESSION_B)
        rollout.write_text("\n".join(json.dumps(x) for x in [
            {"type": "session_meta", "payload": {"id": SESSION_B}},
            {"type": "response_item", "payload": {"type": "message", "role": "assistant",
                                                  "content": [{"type": "output_text", "text": "draft answer"}]}},
            {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "Codex verdict."}},
        ]) + "\n")
        worktree = self.add("beta", B, agent="codex", screen=CODEX_IDLE, session_id=SESSION_B,
                            extra_args=["-m", "gpt-x", "-s", "workspace-write", "-a", "never"])
        code, out, _ = self.run_script("close", "--stream", "beta")
        self.assertEqual(code, 0, out)
        pane = R.find(self.record, "beta")
        self.assertIn("Codex verdict.", Path(pane["final_message"]).read_text())
        self.assertEqual(pane["resume"], "cd -- %s && codex resume %s -c check_for_update_on_startup=false "
                                         "-m gpt-x -s workspace-write -a never" % (worktree, SESSION_B))

    def test_already_closed_is_not_closed_again(self):
        self.add("alpha", A, transcript=self.claude_transcript())
        self.run_script("close", "--stream", "alpha")
        self.log_path.write_text("")
        code, out, _ = self.run_script("close", "--stream", "alpha")
        self.assertEqual(code, 0)
        self.assertIn("already closed", out)
        self.assertEqual(self.closes(), [])
        _, out, _ = self.run_script("check")
        self.assertIn("CLOSED   alpha", out)
        self.assertIn("reopen: cd -- ", out)

    def test_rebalance_runs_when_layout_is_present(self):
        self.add("alpha", A, transcript=self.claude_transcript())
        seen = self.root / "rebalance.txt"
        layout = "import sys\nopen(%r, 'w').write(' '.join(sys.argv[1:]))\n" % str(seen)
        code, out, _ = self.run_script("close", "--stream", "alpha", layout=layout)
        self.assertEqual(code, 0, out)
        self.assertIn("rebalance: done", out)
        self.assertEqual(seen.read_text(), "rebalance --record %s" % self.record_path)

    def test_failed_rebalance_is_reported_and_the_close_stands(self):
        self.add("alpha", A, transcript=self.claude_transcript())
        layout = "import sys\nprint('cannot read layout', file=sys.stderr)\nsys.exit(3)\n"
        code, out, _ = self.run_script("close", "--stream", "alpha", layout=layout)
        self.assertEqual(code, 1)
        self.assertIn("REBALANCE failed (exit 3): cannot read layout; the closes stand", out)
        self.assertEqual(R.find(self.record, "alpha")["state"], "closed")

    def test_no_rebalance_when_nothing_closed(self):
        self.add("alpha", A, screen=WORKING)
        seen = self.root / "rebalance.txt"
        layout = "open(%r, 'w').write('ran')\n" % str(seen)
        self.run_script("close", "--stream", "alpha", layout=layout)
        self.assertFalse(seen.exists())


def assistant(*kinds):
    content = [{"type": "text", "text": "Done. Verdict: ready."} if k == "text" else {"type": "tool_use", "name": "Bash"}
               for k in kinds]
    return {"type": "assistant", "isSidechain": False, "message": {"id": "m-" + "-".join(kinds), "content": content}}


TOOL_RESULT = {"type": "user", "isSidechain": False, "message": {"content": [{"type": "tool_result"}]}}
TURN_END = [{"type": "system", "subtype": "stop_hook_summary"}, {"type": "system", "subtype": "turn_duration"},
            {"type": "system", "subtype": "away_summary"}]
FINISHED = [TOOL_RESULT, assistant("tool_use"), TOOL_RESULT, assistant("text")] + TURN_END
MID_TURN = [TOOL_RESULT, assistant("text"), assistant("tool_use")]
INTERRUPTED = [assistant("text"), {"type": "user", "isSidechain": False,
                                   "message": {"content": [{"type": "text", "text": "[Request interrupted by user]"}]}}]


class StaleLifecycleTests(ClosePanesCase):
    def manager(self, lifecycle, screen, turn):
        self.add("demo-stream", A, lifecycle=lifecycle, screen=screen,
                 transcript=self.transcript(SESSION_A, turn) if turn is not None else None)

    def screen_reads(self):
        return [c for c in self.calls() if "read-screen" in c and "--lines" not in c]

    def test_idle_resumed_manager_that_cmux_still_calls_running_is_closed(self):
        self.manager("running", LIVE_IDLE, FINISHED)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("CLOSE    demo-stream", out)
        self.assertIn("cmux reports it running, but the screen shows an idle, empty input box", out)
        self.assertIn("believed the screen and the record", out)
        self.assertEqual(len(self.screen_reads()), 2)
        code, out, _ = self.run_script("close", "--stream", "demo-stream")
        self.assertEqual(code, 0, out)
        self.assertIn("CLOSED   demo-stream", out)
        self.assertIn("believed the screen and the record", out)
        self.assertEqual(R.find(self.record, "demo-stream")["state"], "closed")

    def test_running_with_a_record_ending_mid_turn_is_kept(self):
        self.manager("running", LIVE_IDLE, MID_TURN)
        code, out, _ = self.run_script("close", "--stream", "demo-stream")
        self.assertEqual(code, 1)
        self.assertIn("still working: cmux reports it running and its session record ends mid-turn", out)
        self.assertEqual(self.closes(), [])

    def test_running_and_the_screen_changes_between_reads_is_kept(self):
        self.manager("running", [LIVE_IDLE, LIVE_IDLE_LATER], FINISHED)
        _, out, _ = self.run_script("check")
        self.assertIn("KEEP", out)
        self.assertIn("the screen changed within", out)

    def test_running_and_the_second_read_shows_work_is_kept(self):
        self.manager("running", [LIVE_IDLE, SHORT_PANE_WORKING], FINISHED)
        _, out, _ = self.run_script("check")
        self.assertIn("KEEP", out)
        self.assertIn("cmux is believed", out)

    def test_activity_line_keeps_a_short_pane_whose_footer_is_cut_off(self):
        self.manager("idle", SHORT_PANE_WORKING, FINISHED)
        code, out, _ = self.run_script("close", "--stream", "demo-stream")
        self.assertEqual(code, 1)
        self.assertIn("still working ('✽ Thinking… (14s · ↓ 120 tokens)' on screen)", out)
        self.assertEqual(self.closes(), [])

    def test_activity_line_keeps_it_when_cmux_agrees(self):
        self.manager("running", SHORT_PANE_WORKING, MID_TURN)
        _, out, _ = self.run_script("check")
        self.assertIn("still working ('✽ Thinking…", out)

    def test_stale_needs_input_with_a_finished_reply_is_closed(self):
        self.manager("needsInput", LIVE_IDLE, FINISHED)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("cmux reports it needs input, but the screen shows an idle", out)

    def test_waiting_permission_prompt_is_kept(self):
        self.manager("needsInput", PERMISSION, MID_TURN)
        _, out, _ = self.run_script("check")
        self.assertIn("a permission or question prompt is on screen", out)

    def test_idle_but_record_ends_mid_turn_is_kept(self):
        self.manager("idle", LIVE_IDLE, INTERRUPTED)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 1)
        self.assertIn("its session record ends mid-turn (interrupted or failed)", out)

    def test_scrolled_draft_is_kept(self):
        self.manager("idle", SCROLLED_DRAFT, FINISHED)
        _, out, _ = self.run_script("check")
        self.assertIn("text is waiting in its input box: 'run the slow check in the foreground:...'", out)

    def test_codex_running_with_a_completed_task_is_closed_and_mid_task_kept(self):
        folder = self.home / ".codex" / "sessions" / "2026" / "12" / "06"
        folder.mkdir(parents=True)
        rollout = folder / ("rollout-2026-12-06T00-37-38-%s.jsonl" % SESSION_B)
        events = [{"type": "event_msg", "payload": {"type": "task_started"}},
                  {"type": "event_msg", "payload": {"type": "task_complete", "last_agent_message": "ok"}}]
        rollout.write_text("".join(json.dumps(e) + "\n" for e in events))
        self.add("beta", B, agent="codex", lifecycle="running", screen=CODEX_IDLE, session_id=SESSION_B)
        code, out, _ = self.run_script("check")
        self.assertEqual(code, 0, out)
        self.assertIn("believed the screen and the record", out)
        rollout.write_text("".join(json.dumps(e) + "\n" for e in events + [events[0]]))
        _, out, _ = self.run_script("check")
        self.assertIn("still working: cmux reports it running and its session record ends mid-turn", out)


if __name__ == "__main__":
    unittest.main()
