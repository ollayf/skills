import glob
import json
import os
import re
from datetime import datetime, timezone

SKILL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FORMAT = 1
HANDBACK = "SubagentHandback"
INTERRUPTED = "[Request interrupted by user"
PAUSE_RE = re.compile(r"pause\s+now\W{0,12}write\s+every\s+result", re.I)


def skill_version():
    path = os.path.join(SKILL_DIR, "SKILL.md")
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except OSError:
        return "unknown"
    head = text.split("\n---", 1)[0]
    m = re.search(r"^metadata:\s*\n(?:[ \t]+.*\n)*?[ \t]+version:\s*([^\s]+)", head + "\n", re.M)
    if m:
        return m.group(1).strip("'\"")
    m = re.search(r"^version:\s*([^\s]+)", head, re.M)
    return m.group(1).strip("'\"") if m else "unknown"


def claude_home():
    return os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")


def default_projects_dir():
    return os.path.join(claude_home(), "projects")


def default_sessions_dir():
    return os.path.join(claude_home(), "sessions")


def parse_ts(value):
    if not value or not isinstance(value, str):
        return None
    try:
        v = value.replace("Z", "+00:00")
        return datetime.fromisoformat(v).timestamp()
    except ValueError:
        return None


def fmt_clock(epoch):
    return datetime.fromtimestamp(epoch).strftime("%H:%M:%S")


def fmt_iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iter_entries(path, start=0):
    try:
        f = open(path, "rb")
    except OSError:
        return
    with f:
        f.seek(start)
        for raw in f:
            if not raw.endswith(b"\n"):
                break
            e = parse_line(raw)
            if e is not None:
                yield e


def read_new(path, offset):
    entries = []
    try:
        with open(path, "rb") as f:
            f.seek(offset)
            data = f.read()
    except OSError:
        return entries, offset
    end = data.rfind(b"\n")
    if end < 0:
        return entries, offset
    for raw in data[: end + 1].splitlines():
        e = parse_line(raw)
        if e is not None:
            entries.append(e)
    return entries, offset + end + 1


def parse_line(raw):
    try:
        e = json.loads(raw)
    except ValueError:
        return None
    return e if isinstance(e, dict) else None


def origin_kind(entry):
    o = entry.get("origin")
    if isinstance(o, dict):
        k = o.get("kind")
        return k if isinstance(k, str) else None
    return o if isinstance(o, str) else None


def is_pause_message(text):
    if not isinstance(text, str):
        return False
    t = re.sub(r"<[^<>\n]*>", " ", text).replace("*", "").replace("`", "")
    return PAUSE_RE.search(t) is not None


def delivery_text(entry):
    if entry.get("type") == "attachment":
        a = entry.get("attachment")
        if isinstance(a, dict) and a.get("type") == "queued_command":
            p = a.get("prompt")
            return p if isinstance(p, str) else ""
        return None
    if user_text(entry) is not None and not is_interrupt(entry):
        return user_text(entry)
    return None


def message(entry):
    m = entry.get("message")
    return m if isinstance(m, dict) else {}


def is_turn_end(entry):
    if entry.get("type") != "assistant":
        return False
    m = message(entry)
    if m.get("stop_reason") == "end_turn":
        return True
    content = m.get("content")
    if not isinstance(content, list):
        return False
    uses = [x for x in content if isinstance(x, dict) and x.get("type") == "tool_use"]
    if any(x.get("name") == HANDBACK for x in uses):
        return True
    texts = [x for x in content if isinstance(x, dict) and x.get("type") == "text"]
    return not uses and bool(texts) and m.get("stop_reason") in (None, "stop_sequence")


def is_interrupt(entry):
    text = user_text(entry)
    return text is not None and text.strip().startswith(INTERRUPTED)


def user_text(entry):
    if entry.get("type") != "user":
        return None
    c = message(entry).get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        parts = [x.get("text") if isinstance(x.get("text"), str) else "" for x in c if isinstance(x, dict) and x.get("type") == "text"]
        if parts and not any(isinstance(x, dict) and x.get("type") == "tool_result" for x in c):
            return "\n".join(parts)
    return None


def is_delivery(entry):
    return delivery_text(entry) is not None


def read_json(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except (OSError, ValueError):
        return None


def load_sessions(sessions_dir):
    out = []
    for p in glob.glob(os.path.join(sessions_dir, "*.json")):
        d = read_json(p)
        if isinstance(d, dict) and d.get("pid"):
            out.append(d)
    return out


def pid_alive(pid):
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except (ValueError, TypeError, OSError):
        return False
    return True


def find_transcript(projects_dir, session_id):
    hits = glob.glob(os.path.join(projects_dir, "*", session_id + ".jsonl"))
    if not hits:
        return None
    return max(hits, key=lambda p: os.path.getmtime(p))


def subagents_dir(projects_dir, session_id):
    t = find_transcript(projects_dir, session_id)
    if t:
        return os.path.join(t[: -len(".jsonl")], "subagents")
    hits = glob.glob(os.path.join(projects_dir, "*", session_id, "subagents"))
    return hits[0] if hits else None


def in_dir(path, root):
    if not path or not root:
        return False
    path = os.path.realpath(path)
    root = os.path.realpath(root)
    return path == root or path.startswith(root.rstrip(os.sep) + os.sep)
