import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pane_record as R

WORKSPACE = "00000000-0000-4000-8000-00000000000A"
LEAD = "00000000-0000-4000-8000-00000000000C"
SURFACE_A = "11111111-2222-3333-4444-555555555555"
SURFACE_B = "AAAAAAAA-BBBB-CCCC-DDDD-EEEEEEEEEEEE"


def pane(stream="alpha", surface=SURFACE_A):
    return dict(stream=stream, branch=f"feat/{stream}", worktree=f"/tmp/{stream}", surface_id=surface,
                session_name=stream, agent="claude", opened_at="2026-12-06T10:00:00Z")


class PaneRecordTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="pane-record-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.data = R.new("demo", WORKSPACE, LEAD)

    def test_path_sits_beside_the_team_file(self):
        self.assertEqual(R.path_for("/repo", "2026-12-06", "demo"),
                         Path("/repo/agents-workspace/team-2026-12-06-demo.panes.json"))

    def test_round_trip(self):
        R.add_pane(self.data, **pane())
        path = self.root / "agents-workspace" / "team.panes.json"
        R.save(path, self.data)
        self.assertEqual(R.load(path), self.data)
        self.assertEqual(json.loads(path.read_text())["format"], R.FORMAT)
        self.assertEqual([p.name for p in path.parent.iterdir()], ["team.panes.json"])

    def test_refuses_the_leads_own_surface(self):
        with self.assertRaises(R.RecordError):
            R.add_pane(self.data, **pane(surface=LEAD.lower()))
        self.assertEqual(self.data["panes"], [])

    def test_refuses_a_ref_in_place_of_a_uuid(self):
        with self.assertRaises(R.RecordError):
            R.add_pane(self.data, **pane(surface="surface:1000050015"))
        with self.assertRaises(R.RecordError):
            R.new("demo", "workspace:2", LEAD)

    def test_refuses_duplicate_stream_and_duplicate_open_surface(self):
        R.add_pane(self.data, **pane())
        with self.assertRaises(R.RecordError):
            R.add_pane(self.data, **pane())
        with self.assertRaises(R.RecordError):
            R.add_pane(self.data, **pane(stream="beta"))
        self.assertEqual(len(self.data["panes"]), 1)

    def test_refuses_relative_worktree_and_unknown_agent(self):
        bad = pane()
        bad["worktree"] = "relative/path"
        with self.assertRaises(R.RecordError):
            R.add_pane(self.data, **bad)
        bad = pane()
        bad["agent"] = "other"
        with self.assertRaises(R.RecordError):
            R.add_pane(self.data, **bad)

    def test_mark_closed_then_reopen(self):
        R.add_pane(self.data, **pane())
        R.add_pane(self.data, **pane(stream="beta", surface=SURFACE_B))
        closed = R.mark_closed(self.data, "alpha", closed_at="2026-12-06T11:00:00Z", resume="claude --resume alpha",
                               final_message="/tmp/alpha/final.md")
        self.assertEqual(closed["state"], "closed")
        self.assertEqual(closed["resume"], "claude --resume alpha")
        self.assertEqual([p["stream"] for p in R.open_panes(self.data)], ["beta"])
        with self.assertRaises(R.RecordError):
            R.mark_closed(self.data, "alpha", closed_at="2026-12-06T11:05:00Z")
        with self.assertRaises(R.RecordError):
            R.reopen(self.data, "alpha", surface_id=SURFACE_B, opened_at="2026-12-06T12:00:00Z")
        self.assertEqual(R.find(self.data, "alpha")["state"], "closed")
        reopened = R.reopen(self.data, "alpha", surface_id="99999999-2222-3333-4444-555555555555",
                            opened_at="2026-12-06T12:00:00Z")
        self.assertEqual(reopened["state"], "open")
        self.assertNotIn("closed_at", reopened)
        self.assertEqual(reopened["resume"], "claude --resume alpha")

    def test_a_closed_surface_id_may_be_reused(self):
        R.add_pane(self.data, **pane())
        R.mark_closed(self.data, "alpha", closed_at="2026-12-06T11:00:00Z")
        R.add_pane(self.data, **pane(stream="beta"))
        self.assertEqual(len(self.data["panes"]), 2)

    def test_load_rejects_missing_wrong_format_and_bad_json(self):
        with self.assertRaises(R.RecordError):
            R.load(self.root / "absent.json")
        wrong = self.root / "wrong.json"
        wrong.write_text(json.dumps({**self.data, "format": 99}))
        with self.assertRaises(R.RecordError):
            R.load(wrong)
        broken = self.root / "broken.json"
        broken.write_text("{")
        with self.assertRaises(R.RecordError):
            R.load(broken)

    def test_unknown_keys_and_unknown_stream_are_errors(self):
        R.add_pane(self.data, **pane())
        self.data["panes"][0]["extra"] = 1
        with self.assertRaises(R.RecordError):
            R.validate(self.data)
        del self.data["panes"][0]["extra"]
        with self.assertRaises(R.RecordError):
            R.find(self.data, "nope")


if __name__ == "__main__":
    unittest.main()
