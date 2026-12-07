import io
import os
import threading
import time
import unittest
from contextlib import redirect_stdout
from unittest import mock

from helpers import TempCase, entry_assistant, entry_delivery, entry_user, iso, write_json, write_jsonl

import wait_flush

SID = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"
FLUSH = "PAUSE NOW. Write every result you hold to disk."


class WaitFlushTest(TempCase):
    def setUp(self):
        super().setUp()
        self.projects = os.path.join(self.env["CLAUDE_CONFIG_DIR"], "projects")
        self.sessions = os.path.join(self.env["CLAUDE_CONFIG_DIR"], "sessions")
        self.sub = os.path.join(self.projects, "-repo", SID, "subagents")
        write_jsonl(os.path.join(self.projects, "-repo", SID + ".jsonl"), [])

    def agent(self, aid, entries, meta=None):
        path = os.path.join(self.sub, "agent-%s.jsonl" % aid)
        write_jsonl(path, entries)
        write_json(path[: -len(".jsonl")] + ".meta.json", meta or {"description": "Agent %s" % aid})
        return path

    def run_wait(self, since, *agents, timeout="10"):
        return self.script("wait_flush.py", "--since", str(since), *agents, "--timeout", timeout, "--interval", "0.1",
                           "--projects", self.projects, "--sessions-dir", self.sessions, "--session-id", SID)

    def later(self, delay, path, entries):
        def go():
            time.sleep(delay)
            write_jsonl(path, entries, mode="a")
        t = threading.Thread(target=go)
        t.start()
        return t

    def test_returns_early_when_turn_ends_after_message(self):
        now = time.time()
        path = self.agent("a1", [entry_assistant(now - 30, mid="old")])
        since = now - 1
        t = self.later(0.8, path, [
            entry_delivery(FLUSH, time.time() + 0.8),
            entry_assistant(time.time() + 0.9, mid="w"),
            entry_assistant(time.time() + 1.0, stop="end_turn", mid="r", text="a1: stopped at x, saved to y"),
        ])
        code, out, err, took = self.run_wait(since, "a1")
        t.join()
        self.assertEqual(code, 0, out + err)
        self.assertLess(took, 6)
        self.assertRegex(out, r"DONE    a1: acted on the message, turn ended at \d\d:\d\d:\d\d")
        self.assertIn("All 1 agent(s) acted on the message, turn ended.", out)

    def test_stops_at_time_limit_when_no_turn_end(self):
        now = time.time()
        self.agent("a2", [entry_assistant(now - 30)])
        code, out, err, took = self.run_wait(now, "a2", timeout="1.5")
        self.assertEqual(code, 0)
        self.assertGreaterEqual(took, 1.4)
        self.assertLess(took, 5)
        self.assertIn("WAITING a2: no activity since START_EPOCH, message not in its transcript yet", out)
        self.assertIn("TIMEOUT after 2 s: 1 of 1 not confirmed. TaskStop them anyway.", out)

    def test_entries_before_since_do_not_count(self):
        now = time.time()
        self.agent("a3", [entry_delivery(FLUSH, now - 20), entry_assistant(now - 19, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 10, "a3", timeout="1")
        self.assertEqual(code, 0)
        self.assertIn("WAITING a3", out)

    def test_turn_end_without_message_is_not_confirmed(self):
        now = time.time()
        self.agent("a4", [entry_assistant(now - 1, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 5, "a4", timeout="1")
        self.assertEqual(code, 0)
        self.assertIn("turn ended at", out)
        self.assertIn("but the message is not in its transcript yet", out)

    def test_message_received_still_working(self):
        now = time.time()
        self.agent("a5", [entry_delivery(FLUSH, now - 1), entry_assistant(now - 0.5)])
        code, out, err, _ = self.run_wait(now - 5, "a5", timeout="1")
        self.assertEqual(code, 0)
        self.assertIn("message received at", out)
        self.assertIn("still working, turn not ended", out)

    def test_resumed_with_user_message_counts(self):
        now = time.time()
        self.agent("a6", [entry_assistant(now - 3, stop="end_turn"), entry_user(FLUSH, now - 2, origin=None),
                          entry_assistant(now - 1, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 4, "a6", timeout="2")
        self.assertEqual(code, 0, out)

    def test_many_agents_by_id_prefix_description_and_teammate(self):
        now = time.time()
        done = [entry_delivery(FLUSH, now - 2), entry_assistant(now - 1, stop="end_turn")]
        self.agent("abcdef123456", done)
        self.agent("a7", done, meta={"description": "Index the photos"})
        mate = "99999999-0000-0000-0000-000000000000"
        write_jsonl(os.path.join(self.projects, "-other", mate + ".jsonl"),
                    [entry_user(FLUSH, now - 2, origin="peer"), entry_assistant(now - 1, stop="end_turn")])
        write_json(os.path.join(self.sessions, "4242.json"), {"pid": 4242, "sessionId": mate, "name": "mate-x"})
        code, out, err, _ = self.run_wait(now - 5, "agent-abcdef", "index the photos", "mate-x", timeout="3")
        self.assertEqual(code, 0, out + err)
        self.assertEqual(out.count("acted on the message, turn ended"), 4, out)

    def test_unknown_agent_reported_and_exit_1(self):
        now = time.time()
        self.agent("a8", [entry_delivery(FLUSH, now - 2), entry_assistant(now - 1, stop="end_turn")])
        code, out, err, took = self.run_wait(now - 5, "a8", "nobody", timeout="3")
        self.assertEqual(code, 0)
        self.assertLess(took, 3)
        self.assertIn("UNKNOWN nobody: no transcript found, cannot confirm", out)
        self.assertIn("1 of 2 confirmed; 1 unknown.", out)

    def test_finished_agent_with_no_activity_is_done(self):
        now = time.time()
        self.agent("a9", [entry_assistant(now - 50)], meta={"description": "x", "finished": True})
        code, out, err, _ = self.run_wait(now - 5, "a9", timeout="3")
        self.assertEqual(code, 0)
        self.assertIn("not running: finished before the message, nothing to flush", out)

    def test_handback_after_message_counts_as_turn_end(self):
        now = time.time()
        hb = entry_assistant(now - 1, mid="h", tools=[("SubagentHandback", {"message": "a13: stopped at 2, saved to /x"})])
        self.agent("a13", [entry_delivery(FLUSH, now - 3), entry_assistant(now - 2, mid="w"), hb])
        code, out, err, took = self.run_wait(now - 5, "a13", timeout="3")
        self.assertEqual(code, 0, out)
        self.assertLess(took, 2.5)
        self.assertIn("DONE    a13: acted on the message, turn ended", out)

    def test_finished_flag_after_message_counts(self):
        now = time.time()
        self.agent("a14", [entry_delivery(FLUSH, now - 3), entry_assistant(now - 2, mid="w")],
                   meta={"description": "x", "finished": True})
        code, out, err, _ = self.run_wait(now - 5, "a14", timeout="3")
        self.assertEqual(code, 0, out)
        self.assertIn("acted on the message, turn ended", out)

    def test_handback_before_message_is_not_confirmed(self):
        now = time.time()
        hb = entry_assistant(now - 2, mid="h", tools=[("SubagentHandback", {"message": "done"})])
        self.agent("a15", [hb])
        code, out, err, _ = self.run_wait(now - 5, "a15", timeout="1")
        self.assertEqual(code, 0)
        self.assertIn("but the message is not in its transcript yet", out)

    def test_text_reply_with_stop_sequence_counts(self):
        now = time.time()
        reply = entry_assistant(now - 1, stop="stop_sequence", mid="r", text="a16: stopped at 3, saved to /x")
        self.agent("a16", [entry_delivery(FLUSH, now - 3), reply])
        code, out, err, _ = self.run_wait(now - 5, "a16", timeout="2")
        self.assertEqual(code, 0)
        self.assertIn("DONE    a16: acted on the message, turn ended", out)

    def test_interrupt_marker_is_not_a_delivery(self):
        now = time.time()
        self.agent("a17", [entry_user("[Request interrupted by user for tool use]", now - 2, origin=None),
                           entry_assistant(now - 1, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 5, "a17", timeout="1")
        self.assertIn("but the message is not in its transcript yet", out)

    def test_only_the_pause_message_counts_as_delivery(self):
        now = time.time()
        note = {"type": "attachment", "timestamp": iso(now - 4), "attachment": {
            "type": "queued_command", "commandMode": "task-notification", "origin": {"kind": "task-notification"},
            "prompt": "<task-notification><task-id>b1</task-id><status>completed</status></task-notification>"}}
        hb = entry_assistant(now - 1, mid="h", tools=[("SubagentHandback", {"message": "all done"})])
        self.agent("a18", [note, entry_user("Base directory for this skill: /x/skills/foo", now - 3, origin=None),
                           entry_user("[Image: source /tmp/a.png]", now - 2, origin=None), hb])
        code, out, err, _ = self.run_wait(now - 5, "a18", timeout="1")
        self.assertEqual(code, 0)
        self.assertNotIn("DONE    a18", out)
        self.assertIn("but the message is not in its transcript yet", out)

    def test_wrapped_pause_message_counts(self):
        now = time.time()
        wrapped = entry_user("The coordinator sent a message while you were working:\n" + FLUSH, now - 2, origin="coordinator")
        self.agent("a19", [wrapped, entry_assistant(now - 1, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 5, "a19", timeout="2")
        self.assertIn("DONE    a19: acted on the message, turn ended", out)

    def test_pause_message_variants_are_recognised(self):
        now = time.time()
        msg = "PAUSE NOW. Write every result you hold to disk. Then reply in one line:\n`<name>: stopped at <where>, saved to <path>`. Then stop."
        quoted = "\n".join("> " + l for l in msg.splitlines())
        variants = {
            "b1": quoted,
            "b2": "agent2: " + msg,
            "b3": "The user is leaving. " + msg,
            "b4": "**" + msg.replace("PAUSE NOW.", "PAUSE NOW.**", 1),
            "b5": msg.replace("PAUSE NOW", "Pause now"),
            "b6": '<cross-session-message from="lead">' + msg + "</cross-session-message>",
            "b7": 'Another Claude session sent a message while you were working:\n<agent-message from="a1">\n' + msg + "\n</agent-message>",
        }
        for aid, text in variants.items():
            self.agent(aid, [entry_delivery(text, now - 3), entry_assistant(now - 2, mid="w"), entry_assistant(now - 1, stop="end_turn", mid="e")])
        code, out, err, took = self.run_wait(now - 5, *sorted(variants), timeout="3")
        self.assertEqual(code, 0)
        for aid in variants:
            self.assertIn("DONE    %s: acted on the message, turn ended" % aid, out)
        self.assertLess(took, 2.5)

    def test_flush_with_a_closing_or_in_quotes_is_recognised(self):
        now = time.time()
        msg = "PAUSE NOW. Write every result you hold to disk. Then reply in one line:\n`<name>: stopped at <where>, saved to <path>`. Then stop."
        texts = {
            "e1": msg + "\nThanks, we will carry on tomorrow.",
            "e2": msg + "\nI will resume you later; until then stay stopped.",
            "e3": msg + "\nFor now, keep your notes short.",
            "e4": msg + "\nYou can keep going after I restart you.",
            "e5": '"' + msg + '"',
            "e6": 'Lead says: "' + msg + '"',
            "e7": "\u201c" + msg + "\u201d",
        }
        for aid, text in texts.items():
            self.agent(aid, [entry_delivery(text, now - 3), entry_assistant(now - 1, stop="end_turn", mid="e")])
        code, out, err, took = self.run_wait(now - 5, *sorted(texts), timeout="3")
        self.assertEqual(code, 0)
        for aid in texts:
            self.assertIn("DONE    %s: acted on the message, turn ended" % aid, out)
        self.assertLess(took, 2.5)

    def test_unrelated_message_is_not_the_flush(self):
        now = time.time()
        texts = {
            "u1": "PAUSE NOW is the phrase the lead uses; nothing to do yet.",
            "u2": "Please write every result into one table when you finish.",
            "u3": "<task-notification><task-id>b1</task-id><status>completed</status></task-notification>",
        }
        for aid, text in texts.items():
            self.agent(aid, [entry_delivery(text, now - 3), entry_assistant(now - 1, stop="end_turn", mid="e")])
        code, out, err, _ = self.run_wait(now - 5, *sorted(texts), timeout="1")
        self.assertEqual(code, 0)
        self.assertNotIn("DONE", out)
        self.assertEqual(out.count("but the message is not in its transcript yet"), 3, out)

    def test_closing_line_for_agent_that_finished_before_the_message(self):
        now = time.time()
        self.agent("a20", [entry_assistant(now - 50)], meta={"description": "x", "finished": True})
        self.agent("a21", [entry_delivery(FLUSH, now - 2), entry_assistant(now - 1, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 5, "a20", "a21", timeout="3")
        self.assertEqual(code, 0)
        self.assertNotIn("All 2 agent(s) acted on the message", out)
        self.assertIn("All 2 agent(s) confirmed: 1 acted on the message and ended its turn, 1 had already finished.", out)
        code, out, err, _ = self.run_wait(now - 5, "a20", timeout="3")
        self.assertIn("All 1 agent(s) confirmed: 0 acted on the message and ended its turn, 1 had already finished.", out)

    def test_transcript_path_accepted(self):
        now = time.time()
        p = self.agent("a10", [entry_delivery(FLUSH, now - 2), entry_assistant(now - 1, stop="end_turn")])
        code, out, err, _ = self.run_wait(now - 5, p, timeout="2")
        self.assertEqual(code, 0)

    def test_partial_line_is_not_read_until_complete(self):
        now = time.time()
        p = self.agent("a11", [entry_delivery(FLUSH, now - 2)])
        with open(p, "a") as f:
            f.write('{"type": "assistant", "timestamp": "2099')
        code, out, err, _ = self.run_wait(now - 5, "a11", timeout="1")
        self.assertEqual(code, 0)

    def test_missing_since_is_usage_error(self):
        code, out, err, _ = self.script("wait_flush.py", "a1")
        self.assertEqual(code, 2)
        self.assertIn("--since", err)

    def test_wait_never_exceeds_60_seconds(self):
        now = time.time()
        self.agent("a12", [entry_assistant(now - 30)])
        clock = [1000.0]

        def fake_time():
            return clock[0]

        def fake_sleep(s):
            clock[0] += s

        buf = io.StringIO()
        with mock.patch.object(wait_flush.time, "time", fake_time), \
                mock.patch.object(wait_flush.time, "sleep", fake_sleep), redirect_stdout(buf):
            code = wait_flush.main(["--since", str(now), "a12", "--timeout", "999", "--interval", "5",
                                    "--projects", self.projects, "--sessions-dir", self.sessions, "--session-id", SID])
        self.assertEqual(code, 0)
        self.assertEqual(clock[0] - 1000.0, 60.0)
        self.assertIn("TIMEOUT after 60 s", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
