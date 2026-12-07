import json
import os
import unittest

from helpers import SKILL, TempCase

import mine_sessions

FIXTURES = os.path.join(SKILL, "tests", "fixtures", "projects")


class MineSessionsTest(TempCase):
    def mine(self, src=FIXTURES):
        out = self.path("out", "pauses.jsonl")
        code, stdout, err, _ = self.script("mine_sessions.py", src, out)
        rows = []
        if os.path.exists(out):
            with open(out, encoding="utf-8") as f:
                rows = [json.loads(l) for l in f]
        return code, stdout, err, rows

    def test_finds_each_past_pause_in_fixture(self):
        code, out, err, rows = self.mine()
        self.assertEqual(code, 0, err)
        self.assertIn("Scanned 1 transcript(s). Found 4 past pause(s), 2 failure(s).", out)
        self.assertEqual([r["trigger"] for r in rows], [
            "could you pause evrything gracefullly, back tomorow",
            "/pause-gracefully",
            "heading out soon, please stop the jobs",
            "pause",
        ])

    def test_first_pause_measured_from_trigger_to_end_turn(self):
        rows = self.mine()[3]
        r = rows[0]
        self.assertEqual(r["duration_s"], 50)
        self.assertEqual(r["turns"], 4)
        self.assertEqual(r["tools"], {"Bash": 2, "Write": 1})
        self.assertEqual(r["sleep_s"], 2.0)
        self.assertFalse(r["used_skill"])
        self.assertEqual(r["end"], "end_turn")
        self.assertEqual(r["report_first_line"], "Stopped the warm-up loop and wrote the note.")
        self.assertTrue(r["failure"])
        self.assertEqual(r["reasons"], ["started new work"])
        self.assertEqual(len(r["work_commands"]), 1)
        self.assertEqual(r["cwd"], "/Users/me/proj")
        self.assertEqual(r["git_branch"], "feat/x")
        self.assertEqual(r["format"], 1)
        self.assertEqual(r["skill_version"], "1.0.1")

    def test_skill_pause_is_clean(self):
        r = self.mine()[3][1]
        self.assertEqual(r["duration_s"], 30)
        self.assertEqual(r["turns"], 4)
        self.assertTrue(r["used_skill"])
        self.assertFalse(r["failure"])
        self.assertEqual(r["tools"]["TaskStop"], 1)
        self.assertEqual(r["report_first_line"], "All jobs stopped, note saved.")

    def test_slow_pause_with_sleeps(self):
        r = self.mine()[3][2]
        self.assertEqual(r["duration_s"], 230)
        self.assertEqual(r["user_interjections"], 1)
        self.assertEqual(r["sleep_s"], 75.0)
        self.assertEqual(r["reasons"], ["over 180 s", "slept 75 s"])
        self.assertEqual(r["tools"]["SendMessage"], 1)

    def test_unfinished_pause_at_end_of_transcript(self):
        r = self.mine()[3][3]
        self.assertEqual(r["end"], "transcript ended")
        self.assertEqual(r["duration_s"], 11)
        self.assertEqual(r["turns"], 1)

    def test_not_triggers(self):
        for text in ("the timer pauses between laps sometimes", "review pause failures",
                     "why was the last pause slow", "add a pause button to the timer"):
            self.assertIsNone(mine_sessions.trigger_of({"type": "user", "message": {"content": text}}), text)
        for text in ("pause", "Pause gracefully", "can you pause everything", "I need to move locations",
                     "stop everything so we can pick it up later", "let's continue later"):
            self.assertIsNotNone(mine_sessions.trigger_of({"type": "user", "message": {"content": text}}), text)
        self.assertIsNone(mine_sessions.trigger_of({"type": "user", "origin": {"kind": "peer"}, "message": {"content": "pause"}}))
        self.assertIsNone(mine_sessions.trigger_of({"type": "user", "message": {"content": "pause " + "x" * 400}}))

    def test_single_file_input(self):
        f = os.path.join(FIXTURES, "users-me-proj", "f1x7a3e0-0000-4000-8000-000000000001.jsonl")
        code, out, err, rows = self.mine(f)
        self.assertEqual(code, 0)
        self.assertEqual(len(rows), 4)

    def test_empty_folder_exit_2(self):
        os.makedirs(self.path("empty"))
        code, out, err, rows = self.mine(self.path("empty"))
        self.assertEqual(code, 2)
        self.assertIn("no transcripts found", err)

    def test_non_object_lines_and_odd_field_types_are_skipped(self):
        d = self.path("p", "-odd")
        os.makedirs(d)
        with open(os.path.join(d, "a-odd.jsonl"), "w") as f:
            for line in ('[1,2]', 'null', '"just text"', '42',
                         '{"type": "user", "origin": "human", "timestamp": "2026-01-01T00:00:00.000Z", "message": {"content": "pause"}}',
                         '{"type": "user", "timestamp": "2026-01-01T00:00:01.000Z", "message": {"content": [{"type": "text", "text": null}]}}',
                         '{"type": "user", "timestamp": "2026-01-01T00:00:02.000Z", "message": "plain"}',
                         '{"type": "assistant", "timestamp": "2026-01-01T00:00:03.000Z", "message": {"id": "x", "stop_reason": "end_turn", "content": [{"type": "text", "text": null}, {"type": "tool_use", "name": {"bad": 1}, "input": "s"}]}}'):
                f.write(line + "\n")
        with open(os.path.join(d, "b-good.jsonl"), "w") as f:
            f.write(json.dumps({"type": "user", "timestamp": "2026-01-02T00:00:00.000Z", "message": {"content": "pause everything"}}) + "\n")
            f.write(json.dumps({"type": "assistant", "timestamp": "2026-01-02T00:00:20.000Z",
                                "message": {"id": "y", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Stopped."}]}}) + "\n")
        code, out, err, rows = self.mine(self.path("p"))
        self.assertEqual(code, 0, err)
        self.assertIn("pause everything", [r["trigger"] for r in rows])
        good = [r for r in rows if r["trigger"] == "pause everything"][0]
        self.assertEqual(good["duration_s"], 20)

    def test_second_pause_request_without_reply_has_no_negative_duration(self):
        d = self.path("p", "-twice")
        os.makedirs(d)
        rows_in = [
            {"type": "user", "timestamp": "2026-01-01T00:00:00.000Z", "message": {"content": "hello"}},
            {"type": "assistant", "timestamp": "2026-01-01T00:00:05.000Z", "message": {"id": "a", "stop_reason": "end_turn", "content": [{"type": "text", "text": "hi"}]}},
            {"type": "user", "timestamp": "2026-01-01T00:01:40.000Z", "message": {"content": "pause"}},
            {"type": "user", "timestamp": "2026-01-01T00:02:10.000Z", "message": {"content": "pause now"}},
            {"type": "assistant", "timestamp": "2026-01-01T00:02:20.000Z", "message": {"id": "b", "stop_reason": "end_turn", "content": [{"type": "text", "text": "Stopped."}]}},
        ]
        with open(os.path.join(d, "s.jsonl"), "w") as f:
            for r in rows_in:
                f.write(json.dumps(r) + "\n")
        code, out, err, rows = self.mine(self.path("p"))
        self.assertEqual(code, 0, err)
        self.assertEqual([r["trigger"] for r in rows], ["pause", "pause now"])
        self.assertEqual(rows[0]["end"], "interrupted by a new pause request")
        self.assertGreaterEqual(rows[0]["duration_s"], 0)
        self.assertEqual(rows[1]["duration_s"], 10)

    def test_no_pauses_writes_empty_file(self):
        d = self.path("p", "-x")
        os.makedirs(d)
        with open(os.path.join(d, "s.jsonl"), "w") as f:
            f.write(json.dumps({"type": "user", "timestamp": "2026-01-01T00:00:00.000Z", "message": {"content": "hello"}}) + "\n")
            f.write("not json\n")
        code, out, err, rows = self.mine(self.path("p"))
        self.assertEqual(code, 0)
        self.assertEqual(rows, [])
        self.assertIn("Found 0 past pause(s)", out)


if __name__ == "__main__":
    unittest.main()
