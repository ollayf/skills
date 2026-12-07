import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone

SKILL = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SCRIPTS = os.path.join(SKILL, "scripts")
sys.path.insert(0, SCRIPTS)

STRIP_ENV = (
    "CLAUDE_PID",
    "CLAUDE_CODE_SESSION_ID",
    "CLAUDE_CODE_CHILD_NOTES_DIR",
    "CLAUDE_CONFIG_DIR",
    "PAUSE_GRACEFULLY_LOG",
    "XDG_STATE_HOME",
)


def iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.") + "%03dZ" % int((epoch % 1) * 1000)


def entry_user(text, ts, origin="human", sid="s"):
    e = {"type": "user", "timestamp": iso(ts), "sessionId": sid, "cwd": "/w",
         "message": {"role": "user", "content": text}}
    if origin:
        e["origin"] = {"kind": origin}
    return e


def entry_tool_result(text, ts, tool_use_id="t1"):
    return {"type": "user", "timestamp": iso(ts),
            "message": {"role": "user", "content": [{"type": "tool_result", "tool_use_id": tool_use_id, "content": text}]}}


def entry_assistant(ts, stop="tool_use", mid="m1", tools=None, text=None):
    content = []
    if text:
        content.append({"type": "text", "text": text})
    for i, (name, inp) in enumerate(tools or []):
        content.append({"type": "tool_use", "id": "%s-%d" % (mid, i), "name": name, "input": inp})
    return {"type": "assistant", "timestamp": iso(ts),
            "message": {"id": mid, "role": "assistant", "stop_reason": stop, "content": content}}


def entry_delivery(text, ts):
    return {"type": "attachment", "timestamp": iso(ts), "isSidechain": True,
            "attachment": {"type": "queued_command", "prompt": text, "origin": {"kind": "coordinator"}}}


def entry_blob(mid, tools):
    return {"type": "api-request-blob",
            "message": {"id": mid, "content": [{"type": "tool_use", "id": "x", "name": n, "input": i} for n, i in tools]}}


def write_jsonl(path, entries, mode="w"):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, mode, encoding="utf-8") as f:
        for e in entries:
            f.write(json.dumps(e) + "\n")


class TempCase(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(tempfile.mkdtemp(prefix="pg-test-"))
        self.procs = []
        self.env = {k: v for k, v in os.environ.items() if k not in STRIP_ENV}
        self.env["CLAUDE_CONFIG_DIR"] = os.path.join(self.tmp, "claude-home")
        self.env["PAUSE_GRACEFULLY_LOG"] = os.path.join(self.tmp, "state", "pauses.jsonl")
        os.makedirs(os.path.join(self.env["CLAUDE_CONFIG_DIR"], "projects"))
        os.makedirs(os.path.join(self.env["CLAUDE_CONFIG_DIR"], "sessions"))

    def tearDown(self):
        for p in self.procs:
            if p.poll() is None:
                p.kill()
            p.wait()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def path(self, *parts):
        return os.path.join(self.tmp, *parts)

    def script(self, name, *args, timeout=90, env=None):
        t0 = time.time()
        p = subprocess.run([sys.executable, os.path.join(SCRIPTS, name)] + list(args),
                           stdout=subprocess.PIPE, stderr=subprocess.PIPE, env=env or self.env,
                           timeout=timeout, cwd=self.tmp)
        return p.returncode, p.stdout.decode(), p.stderr.decode(), time.time() - t0

    def make_repo(self, name="repo"):
        repo = self.path(name)
        os.makedirs(repo)
        subprocess.run(["git", "init", "-q", repo], check=True)
        return repo

    def spawn(self, args, cwd, **kw):
        p = subprocess.Popen(args, cwd=cwd, stdin=subprocess.DEVNULL, start_new_session=True, **kw)
        self.procs.append(p)
        return p


def write_json(path, obj):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f)


def write_text(path, text):
    with open(path, "w", encoding="utf-8") as f:
        f.write(text)
