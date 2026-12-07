import json
import os
import re
import time
import unittest

from helpers import TempCase, write_text


class LogPauseTest(TempCase):
    def log_path(self):
        return self.env["PAUSE_GRACEFULLY_LOG"]

    def log(self, ago, issues="none", lesson="", *extra):
        args = ["--start", str(int(time.time()) - ago), "--repo", self.tmp, "--note", "/r/claude/paused/n.md",
                "--stopped", "3", "--left", "1", "--issues", issues]
        if lesson:
            args += ["--lesson", lesson]
        return self.script("log_pause.py", *(args + list(extra)))

    def records(self, path=None):
        with open(path or self.log_path(), encoding="utf-8") as f:
            return [json.loads(l) for l in f if l.strip()]

    def test_prints_duration_and_logs_success(self):
        code, out, err, _ = self.log(42)
        self.assertEqual(code, 0, err)
        m = re.search(r"^Pause took (\d+) s\.$", out, re.M)
        self.assertIsNotNone(m, out)
        self.assertIn(int(m.group(1)), (42, 43))
        self.assertIn("Logged: %s" % self.log_path(), out)
        r = self.records()[0]
        self.assertFalse(r["failure"])
        self.assertEqual(r["reasons"], [])
        self.assertEqual(r["stopped"], 3)
        self.assertEqual(r["left"], 1)
        self.assertEqual(r["note"], "/r/claude/paused/n.md")
        self.assertEqual(r["repo"], self.tmp)
        self.assertEqual(r["skill_version"], "1.0.1")
        self.assertEqual(r["format"], 1)

    def test_over_180_seconds_is_failure(self):
        code, out, err, _ = self.log(200)
        self.assertEqual(code, 0, err)
        self.assertIn("Kept as a failure example (over 180 s)", out)
        r = self.records()[0]
        self.assertTrue(r["failure"])
        self.assertEqual(r["reasons"], ["over 180 s"])

    def test_170_seconds_is_not_failure(self):
        self.log(170)
        self.assertFalse(self.records()[0]["failure"])

    def test_issues_make_failure(self):
        code, out, err, _ = self.log(30, "TaskStop refused for agent x", "Send the flush first")
        self.assertIn("Kept as a failure example (issues)", out)
        r = self.records()[0]
        self.assertTrue(r["failure"])
        self.assertEqual(r["issues"], "TaskStop refused for agent x")
        self.assertEqual(r["lesson"], "Send the flush first")

    def test_none_variants_are_not_issues(self):
        for word in ("none", "None", "NONE.", "", "no", "n/a", "-"):
            self.log(10, word)
        self.assertEqual([r["failure"] for r in self.records()], [False] * 7)

    def test_slow_and_issues(self):
        self.log(400, "slept too long")
        self.assertEqual(self.records()[0]["reasons"], ["over 180 s", "issues"])

    def test_review_lists_only_failures(self):
        self.log(20)
        self.log(250, "none", "Batch the stops")
        self.log(30, "wait_flush timed out")
        code, out, err, _ = self.script("log_pause.py", "--review")
        self.assertEqual(code, 0, err)
        self.assertIn("3 pause(s) logged, 2 failure(s)", out)
        self.assertIn("[over 180 s]", out)
        self.assertIn("lesson: Batch the stops", out)
        self.assertIn("issues: wait_flush timed out", out)
        self.assertEqual(len(re.findall(r"(?m)^\d+\. ", out)), 2)

    def test_review_empty_and_no_failures(self):
        code, out, err, _ = self.script("log_pause.py", "--review")
        self.assertEqual(code, 0)
        self.assertIn("No pauses logged yet.", out)
        self.log(10)
        code, out, err, _ = self.script("log_pause.py", "--review")
        self.assertIn("No failed pauses.", out)

    def test_review_skips_bad_lines_and_reads_records_without_failure_field(self):
        os.makedirs(os.path.dirname(self.log_path()))
        write_text(self.log_path(), 'not json\n{"duration_s": 300, "issues": "none", "repo": "/old"}\n')
        code, out, err, _ = self.script("log_pause.py", "--review")
        self.assertEqual(code, 0)
        self.assertIn("1 unreadable line(s) skipped.", out)
        self.assertIn("repo: /old", out)
        self.assertIn("[over 180 s]", out)

    def test_review_survives_wrong_typed_fields(self):
        os.makedirs(os.path.dirname(self.log_path()), exist_ok=True)
        write_text(self.log_path(), "\n".join([
            '{"duration_s": null, "issues": "x", "failure": true, "reasons": ["issues"]}',
            '{"duration_s": "200", "issues": "x"}',
            '{"duration_s": "slow", "issues": 5, "reasons": "x", "failure": true}',
            '{"duration_s": 30, "issues": "none"}',
        ]) + "\n")
        code, out, err, _ = self.script("log_pause.py", "--review")
        self.assertEqual(code, 0, err)
        self.assertIn("4 pause(s) logged", out)
        self.assertNotIn("Traceback", err)

    def test_truncated_last_line_does_not_swallow_next_record(self):
        os.makedirs(os.path.dirname(self.log_path()), exist_ok=True)
        write_text(self.log_path(), '{"duration_s": 10, "issues": "none"}\n{"duration_s": 2')
        code, out, err, _ = self.log(30, "agent a1 did not reply")
        self.assertEqual(code, 0, err)
        with open(self.log_path(), encoding="utf-8") as f:
            lines = f.read().splitlines()
        self.assertEqual(lines[1], '{"duration_s": 2')
        self.assertEqual(json.loads(lines[2])["issues"], "agent a1 did not reply")
        code, out, err, _ = self.script("log_pause.py", "--review")
        self.assertIn("2 pause(s) logged, 1 failure(s)", out)
        self.assertIn("1 unreadable line(s) skipped.", out)

    def test_no_issues_phrasings_are_not_failures(self):
        for text in ("no issues", "No issues.", "none, all clean", "no problems", "all clean", "None - all good"):
            code, out, err, _ = self.log(10, text)
            self.assertIn("Logged:", out, text)
        for text in ("none, except agent x timed out", "issues", "no reply from agent a1"):
            code, out, err, _ = self.log(10, text)
            self.assertIn("Kept as a failure example (issues)", out, text)

    def test_log_flag_overrides_env(self):
        other = self.path("elsewhere", "log.jsonl")
        self.log(10, "none", "", "--log", other)
        self.assertEqual(len(self.records(other)), 1)
        self.assertFalse(os.path.exists(self.log_path()))
        code, out, err, _ = self.script("log_pause.py", "--review", "--log", other)
        self.assertIn("log: %s" % other, out)

    def test_default_location_uses_xdg_state_home(self):
        env = dict(self.env)
        env.pop("PAUSE_GRACEFULLY_LOG")
        env["XDG_STATE_HOME"] = self.path("xdg")
        code, out, err, _ = self.script("log_pause.py", "--review", env=env)
        self.assertIn("log: %s" % self.path("xdg", "pause-gracefully", "pauses.jsonl"), out)

    def test_missing_arguments_exit_2(self):
        code, out, err, _ = self.script("log_pause.py", "--start", "1")
        self.assertEqual(code, 2)
        self.assertIn("missing --repo, --note, --stopped, --left, --issues", err)

    def test_future_start_exit_2(self):
        code, out, err, _ = self.script("log_pause.py", "--start", str(time.time() + 500), "--repo", ".", "--note", "n",
                                        "--stopped", "0", "--left", "0", "--issues", "none")
        self.assertEqual(code, 2)

    def test_unwritable_log_exit_1_but_prints_duration(self):
        write_text(self.path("blocker"), "x")
        code, out, err, _ = self.log(5, "none", "", "--log", self.path("blocker", "log.jsonl"))
        self.assertEqual(code, 1)
        self.assertIn("Pause took", out)
        self.assertIn("could not write the log", err)


if __name__ == "__main__":
    unittest.main()
