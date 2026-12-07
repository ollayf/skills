import base64
import hashlib
import io
import json
import os
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SKILL = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SKILL / "scripts"))
sys.dont_write_bytecode = True

import fetch as F

HOST = "api.widgets" + ".zz"
SOURCE = "test/widgets"
OPENER = "url" + "lib.request"


class ConfigResolutionTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="security-scan-config-")
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.home = self.root / "home" / "tester"
        self.home.mkdir(parents=True)
        self.xdg = self.root / "xdg"
        self.gitconfig = self.root / "gitconfig"
        self.gitconfig.write_text("[user]\n\tname = Test Runner\n\temail = runner@example.com\n")

    def install(self, layout, git=True):
        base = self.root / layout
        scripts = base / "skills" / "security-scan-skill" / "scripts"
        shutil.copytree(SKILL / "scripts", scripts, ignore=shutil.ignore_patterns("__pycache__"))
        if git:
            subprocess.run(["git", "init", "-q", str(base)], check=True, env=self.env())
        return base, scripts / "scan.py"

    def env(self, xdg=True):
        env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "PYTHONDONTWRITEBYTECODE": "1", "HOME": str(self.home), "GIT_CONFIG_GLOBAL": str(self.gitconfig),
               "GIT_CONFIG_NOSYSTEM": "1", "GIT_CEILING_DIRECTORIES": str(self.root)}
        if xdg:
            env["XDG_CONFIG_HOME"] = str(self.xdg)
        return env

    def test_a_repository_further_up_is_not_used(self):
        base = self.root / "outer"
        scripts = base / "plugins" / "cache" / "skills" / "security-scan-skill" / "scripts"
        shutil.copytree(SKILL / "scripts", scripts, ignore=shutil.ignore_patterns("__pycache__"))
        subprocess.run(["git", "init", "-q", str(base)], check=True, env=self.env())
        self.terms(base / "config" / "privacy.json", "Unrelatedterm")
        d = self.skill("Mentions Unrelatedterm here.\n")
        out = self.root / "outer-report.json"
        r = subprocess.run([sys.executable, "-I", str(scripts / "scan.py"), "outgoing", str(d), "--name", "tidy-notes",
                            "--report", str(out), "--offline", "--no-machine-names"], capture_output=True, text=True, env=self.env(), timeout=120)
        self.assertIn(r.returncode, (0, 1), r.stderr)
        rep = json.loads(out.read_text())
        self.assertNotIn("PRIV-TERM", {f["code"] for f in rep["findings"]})

    def terms(self, path, term):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"private": {"terms": [term]}, "allowed": []}))
        return path

    def skill(self, text="Tidy the notes.\n"):
        d = self.root / "src" / "tidy-notes"
        d.mkdir(parents=True, exist_ok=True)
        (d / "SKILL.md").write_text("---\nname: tidy-notes\ndescription: Tidy a notes file. Use when asked to tidy notes.\n---\n\n# Tidy notes\n\n" + text)
        return d

    def outgoing(self, script, target, *extra, xdg=True):
        report = self.root / "out.json"
        if report.exists():
            report.unlink()
        args = [sys.executable, "-I", str(script), "outgoing", str(target), "--name", "tidy-notes", "--report", str(report),
                "--home", str(self.home), "--no-machine-names", "--offline", *extra]
        r = subprocess.run(args, capture_output=True, text=True, env=self.env(xdg), timeout=120)
        rep = json.loads(report.read_text()) if report.exists() and r.returncode in (0, 1) else None
        return r, rep

    def incoming(self, script, target, *extra):
        report = self.root / "in.json"
        if report.exists():
            report.unlink()
        args = [sys.executable, "-I", str(script), "scan", str(target), "--json-out", str(report), "--offline", *extra]
        r = subprocess.run(args, capture_output=True, text=True, env=self.env(), timeout=120)
        rep = json.loads(report.read_text()) if report.exists() and r.returncode in (0, 1) else None
        return r, rep, report

    def privacy_terms_hit(self, rep):
        return {f["code"] for f in rep["findings"] if f["group"] == "privacy"}

    def flagged(self, rep, target):
        lines = (target / "SKILL.md").read_text().splitlines()
        return {lines[f["line"] - 1].split()[-1] for f in rep["findings"] if f["code"] == "PRIV-TERM"}

    def test_flag_then_repository_then_user_then_none(self):
        target = self.skill("Uses flagword\nUses repoword\nUses userword\n")
        base, script = self.install("withrepo")
        self.terms(base / "config" / "privacy.json", "repoword")
        self.terms(self.xdg / "security-scan-skill" / "privacy.json", "userword")
        flag = self.terms(self.root / "flag.json", "flagword")

        r, rep = self.outgoing(script, target, "--terms", str(flag))
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(rep["config"]["terms_from"], "flag")
        self.assertEqual(self.flagged(rep, target), {"flagword"})

        r, rep = self.outgoing(script, target)
        self.assertEqual(rep["config"]["terms_from"], "repository")
        self.assertEqual(self.flagged(rep, target), {"repoword"})
        self.assertTrue(rep["config"]["terms_file"].endswith("withrepo/config/privacy.json"))
        self.assertIn("Config   terms", r.stdout)

        plain, script2 = self.install("plainfolder", git=False)
        self.terms(plain / "config" / "privacy.json", "repoword")
        r, rep = self.outgoing(script2, target)
        self.assertEqual(rep["config"]["terms_from"], "user", "a folder that is not a Git repository is not used")
        self.assertEqual(self.flagged(rep, target), {"userword"})
        self.assertTrue(rep["config"]["terms_file"].endswith("security-scan-skill/privacy.json"))

        _, script3 = self.install("emptyrepo")
        r, rep = self.outgoing(script3, target)
        self.assertEqual(rep["config"]["terms_from"], "user", "a Git repository without the file falls through")

        (self.xdg / "security-scan-skill" / "privacy.json").unlink()
        r, rep = self.outgoing(script3, target)
        self.assertEqual(rep["config"]["terms_from"], "none")
        self.assertEqual(self.flagged(rep, target), set())

    def test_user_folder_falls_back_to_home_config_without_xdg(self):
        target = self.skill()
        _, script = self.install("nogit", git=False)
        self.terms(self.home / ".config" / "security-scan-skill" / "privacy.json", "userword")
        r, rep = self.outgoing(script, target, xdg=False)
        self.assertEqual(rep["config"]["terms_from"], "user")
        self.assertEqual(rep["config"]["terms_file"], "~/.config/security-scan-skill/privacy.json")
        r, rep = self.outgoing(script, target)
        self.assertEqual(rep["config"]["terms_from"], "none", "XDG_CONFIG_HOME replaces ~/.config")

    def test_outgoing_runs_without_a_terms_file_and_says_so(self):
        target = self.skill("Written by Test Runner.\n")
        _, script = self.install("bare", git=False)
        r, rep = self.outgoing(script, target)
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertIsNone(rep["privacy"]["terms_file"])
        self.assertEqual(rep["config"], {"terms_file": None, "terms_from": "none", "clearances_file": None, "clearances_from": "none"})
        self.assertIn("PRIV-NAME", self.privacy_terms_hit(rep))
        self.assertIn("terms file none (built-in checks only", r.stdout)
        self.assertTrue(any(u.startswith("no privacy terms file was used") for u in rep["could_not_verify"]))
        self.assertNotIn("Test Runner", r.stdout + json.dumps(rep))
        r, _ = self.outgoing(script, target, "--terms", str(self.root / "missing.json"))
        self.assertEqual(r.returncode, 2, "a terms file named on the command line must exist")

    def test_incoming_scan_applies_the_default_clearances(self):
        _, script = self.install("incoming", git=False)
        target = self.root / "pkg"
        (target / "scripts").mkdir(parents=True)
        (target / "SKILL.md").write_text(f"---\nname: widgets\ndescription: Fetch widgets. Use when asked for widgets.\n---\n\n# Widgets\n\nCalls {HOST}.\n")
        (target / "scripts" / "get.py").write_text(f"import {OPENER}\n\n{OPENER}.url" + f"open('https://{HOST}/v1')\n")
        r, rep, report = self.incoming(script, target, "--source", SOURCE, "--version", "1")
        self.assertEqual(r.returncode, 1, r.stdout + r.stderr)
        self.assertEqual(rep["config"], {"clearances_file": None, "clearances_from": "none"})
        user_file = self.xdg / "security-scan-skill" / "clearances.json"
        init = subprocess.run([sys.executable, "-I", str(script), "init"], capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(init.returncode, 0, init.stderr)
        clear = subprocess.run([sys.executable, "-I", str(script), "clear", "--clearances", str(user_file), "--report", str(report),
                                "--host", HOST, "--reason", "test"], capture_output=True, text=True, env=self.env(), timeout=60)
        self.assertEqual(clear.returncode, 0, clear.stdout + clear.stderr)
        r, rep, _ = self.incoming(script, target, "--source", SOURCE, "--version", "1")
        self.assertEqual(rep["config"]["clearances_from"], "user")
        self.assertTrue(rep["clearances_applied"])
        self.assertFalse([f for f in rep["findings"] if HOST in (f.get("excerpt") or "") and not f.get("cleared_by") and f["severity"] in ("critical", "high")])
        self.assertIn("Config   clearances", r.stdout)
        empty = self.root / "empty.json"
        empty.write_text(json.dumps({"clearances": []}))
        r, rep, _ = self.incoming(script, target, "--source", SOURCE, "--version", "1", "--clearances", str(empty))
        self.assertEqual(rep["config"]["clearances_from"], "flag")
        self.assertFalse(rep["clearances_applied"])
        r, _, _ = self.incoming(script, target, "--reader-json", str(self.root / "reader.json"))
        blind = json.loads((self.root / "reader.json").read_text())
        self.assertIsNone(blind["config"]["clearances_file"])

    def test_init_writes_empty_templates_once(self):
        _, script = self.install("init", git=False)
        run = lambda: subprocess.run([sys.executable, "-I", str(script), "init"], capture_output=True, text=True, env=self.env(), timeout=60)
        r = run()
        self.assertEqual(r.returncode, 0, r.stderr)
        folder = self.xdg / "security-scan-skill"
        for name in ("privacy.json", "clearances.json"):
            p = folder / name
            self.assertTrue(p.is_file())
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
        terms = json.loads((folder / "privacy.json").read_text())
        self.assertEqual(set(terms["private"]), {"names", "emails", "repositories", "projects", "machines", "home_folders", "terms"})
        self.assertEqual(json.loads((folder / "clearances.json").read_text())["clearances"], [])
        (folder / "privacy.json").write_text(json.dumps({"private": {"terms": ["keepme"]}, "allowed": []}))
        r = run()
        self.assertIn("kept", r.stdout)
        self.assertIn("keepme", (folder / "privacy.json").read_text())
        r, rep = self.outgoing(script, self.skill())
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertEqual((rep["config"]["terms_from"], rep["config"]["clearances_from"]), ("user", "user"))


class NpmDigestTests(unittest.TestCase):
    def npm_record(self, dist):
        tmp = tempfile.TemporaryDirectory(prefix="security-scan-npm-")
        self.addCleanup(tmp.cleanup)
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tf:
            body = b"module.exports = 1;\n"
            info = tarfile.TarInfo("package/index.js")
            info.size = len(body)
            tf.addfile(info, io.BytesIO(body))
        data = buf.getvalue()
        meta = {"dist": {"tarball": "https://registry.example.com/w/-/w-1.0.0.tgz", **dist(data)}}
        with mock.patch.object(F.deps, "http_json", return_value=meta), mock.patch.object(F, "download", return_value=data), \
                mock.patch("sys.stderr"):
            return F.fetch_npm("w@1.0.0", Path(tmp.name) / "out")

    def test_sha1_only_is_recorded_as_a_weak_digest(self):
        rec = self.npm_record(lambda d: {"shasum": hashlib.sha1(d).hexdigest()})
        self.assertEqual(rec["integrity_algorithm"], "sha1")
        self.assertIn("weak digest", rec["digest_warning"])
        rec = self.npm_record(lambda d: {"integrity": "sha512-" + base64.b64encode(hashlib.sha512(d).digest()).decode()})
        self.assertEqual(rec["integrity_algorithm"], "sha512")
        self.assertNotIn("digest_warning", rec)


if __name__ == "__main__":
    unittest.main()
