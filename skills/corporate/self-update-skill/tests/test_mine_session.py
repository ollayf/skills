import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "mine_session.py"
sys.path.insert(0, str(SCRIPT.parent))
import mine_session


class SettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.old = os.environ.get("XDG_CONFIG_HOME")
        os.environ["XDG_CONFIG_HOME"] = self.tmp.name
        self.addCleanup(self.restore)

    def restore(self):
        if self.old is None:
            os.environ.pop("XDG_CONFIG_HOME", None)
        else:
            os.environ["XDG_CONFIG_HOME"] = self.old

    def write(self, data):
        path = Path(self.tmp.name) / "self-update-skill" / "settings.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(data if isinstance(data, str) else json.dumps(data))

    def test_defaults_without_a_settings_file(self):
        self.assertEqual(mine_session.transient_skills(), set())

    def test_settings_add_skill_names(self):
        self.write({"transient_skills": ["quick-look"]})
        self.assertEqual(mine_session.transient_skills(), {"quick-look"})

    def test_bad_settings_stop_the_script(self):
        for bad in ("not json", {"transient_skills": "x"}, [1]):
            with self.subTest(bad=bad):
                self.write(bad)
                with self.assertRaises(SystemExit):
                    mine_session.transient_skills()


class FallbackTest(unittest.TestCase):
    def test_newest_transcript_is_named_when_the_session_is_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            cwd = Path(tmp) / "proj"
            cwd.mkdir()
            config = Path(tmp) / "config"
            pdir = config / "projects" / mine_session.project_slug(cwd.resolve())
            pdir.mkdir(parents=True)
            (pdir / "older.jsonl").write_text("")
            (pdir / "newest.jsonl").write_text("")
            os.utime(pdir / "older.jsonl", (1, 1))
            env = dict(os.environ, CLAUDE_CONFIG_DIR=str(config), XDG_CONFIG_HOME=str(Path(tmp) / "xdg"))
            env.pop("CLAUDE_CODE_SESSION_ID", None)
            r = subprocess.run([sys.executable, str(SCRIPT), "--cwd", str(cwd)], capture_output=True, text=True, env=env)
            self.assertIn("using the newest one, newest", r.stderr)


if __name__ == "__main__":
    unittest.main()
