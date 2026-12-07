import argparse
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _common as c

LIMIT_S = 180
MAX_TRIGGER_CHARS = 300
TRIGGERS = [
    r"^\s*(?:(?:can|could)\s+(?:we|you)\s+|please\s+|let'?s\s+|ok(?:ay)?[,.]?\s+)?pause\b",
    r"\bpause\s+(?:this|it|everything|all|work|now)\b",
    r"\bpause\w*\s+(?:\w+\s+)?grace",
    r"\bpause\s+for\s+now\b",
    r"\bto\s+be\s+continued\s+later\b",
    r"\bcontinue\s+(?:this\s+|it\s+)?later\b",
    r"\bmove\s+locations?\b",
    r"\bheading\s+out\b",
    r"\bwrap\s+up\s+so\s+i\s+can\s+leave\b",
    r"\bstop\s+everything\s+so\s+we\s+can\s+pick\s+it\s+up\s+later\b",
    r"/pause-gracefully\b",
]
TRIGGER_RE = re.compile("|".join("(?:%s)" % t for t in TRIGGERS), re.I)
NOT_TRIGGER_RE = re.compile(r"\bpause\s+(?:failures?|button|menu|screen|the\s+(?:video|music|audio|song))\b|why\s+was\s+the\s+last\s+pause", re.I)
WORK_RE = re.compile(r"\b(?:pytest|unittest|npm\s+(?:run\s+)?test|cargo\s+test|go\s+test|make\s+test)\b")
SLEEP_RE = re.compile(r"(?:^|[;&|\s])sleep\s+(\d+(?:\.\d+)?)")


def trigger_of(entry):
    text = c.user_text(entry)
    if text is None:
        return None
    if c.origin_kind(entry) not in (None, "human"):
        return None
    if entry.get("isMeta"):
        return None
    stripped = re.sub(r"<system-reminder>.*?</system-reminder>", "", text, flags=re.S).strip()
    if "<command-name>" in stripped:
        m = re.search(r"<command-name>/?([^<]+)</command-name>", stripped)
        return "/" + m.group(1).strip() if m and m.group(1).strip() == "pause-gracefully" else None
    if not stripped or len(stripped) > MAX_TRIGGER_CHARS:
        return None
    if NOT_TRIGGER_RE.search(stripped):
        return None
    return stripped if TRIGGER_RE.search(stripped) else None


def tool_uses(entry):
    content = c.message(entry).get("content")
    if not isinstance(content, list):
        return []
    return [x for x in content if isinstance(x, dict) and x.get("type") == "tool_use"]


def final_text(entry):
    content = c.message(entry).get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(x["text"] for x in content if isinstance(x, dict) and x.get("type") == "text" and isinstance(x.get("text"), str))
    return ""


def new_pause(path, entry, trigger, ts):
    return {
        "format": c.FORMAT,
        "skill_version": c.skill_version(),
        "transcript": path,
        "session_id": entry.get("sessionId"),
        "cwd": entry.get("cwd"),
        "git_branch": entry.get("gitBranch"),
        "trigger": trigger,
        "started_at": entry.get("timestamp"),
        "_start": ts,
        "_ids": [],
        "tools": {},
        "sleep_s": 0.0,
        "work_commands": [],
        "used_skill": False,
        "user_interjections": 0,
    }


def close_pause(p, entry, ts, how):
    p["ended_at"] = entry.get("timestamp") if entry else None
    p["end"] = how
    p["duration_s"] = int(round(ts - p["_start"])) if ts else None
    p["turns"] = len(p["_ids"])
    p["report_first_line"] = ""
    if entry is not None:
        lines = [l.strip() for l in final_text(entry).splitlines() if l.strip()]
        p["report_first_line"] = lines[0][:200] if lines else ""
    reasons = []
    if p["duration_s"] is not None and p["duration_s"] > LIMIT_S:
        reasons.append("over %d s" % LIMIT_S)
    if p["work_commands"]:
        reasons.append("started new work")
    if p["sleep_s"] > 60:
        reasons.append("slept %d s" % p["sleep_s"])
    p["failure"] = bool(reasons)
    p["reasons"] = reasons
    p["work_commands"] = p["work_commands"][:5]
    p.pop("_start")
    p.pop("_ids")
    return p


def mine_file(path):
    found = []
    cur = None
    last_ts = None
    last_assistant = None
    for e in c.iter_entries(path):
        ts = c.parse_ts(e.get("timestamp"))
        t = e.get("type")
        if t == "user":
            trig = trigger_of(e)
            if trig and ts:
                if cur:
                    found.append(close_pause(cur, last_assistant, last_ts, "interrupted by a new pause request"))
                cur = new_pause(path, e, trig, ts)
                last_ts = ts
                last_assistant = None
                continue
            if cur and c.user_text(e) is not None and c.origin_kind(e) in (None, "human") and not e.get("isMeta"):
                cur["user_interjections"] += 1
        if cur is None:
            continue
        if ts:
            last_ts = ts
        if t == "assistant":
            last_assistant = e
            mid = c.message(e).get("id")
            if mid and mid not in cur["_ids"]:
                cur["_ids"].append(mid)
            for u in tool_uses(e):
                name = u.get("name") if isinstance(u.get("name"), str) else "?"
                cur["tools"][name] = cur["tools"].get(name, 0) + 1
                inp = u.get("input") if isinstance(u.get("input"), dict) else {}
                if name == "Skill" and "pause-gracefully" in str(inp.get("skill", "")):
                    cur["used_skill"] = True
                cmd = inp.get("command") if isinstance(inp.get("command"), str) else ""
                if "pause-gracefully/scripts/" in cmd:
                    cur["used_skill"] = True
                for s in SLEEP_RE.findall(cmd):
                    cur["sleep_s"] += float(s)
                if WORK_RE.search(cmd):
                    cur["work_commands"].append(" ".join(cmd.split())[:120])
            if c.is_turn_end(e):
                found.append(close_pause(cur, e, ts, "end_turn"))
                cur = None
    if cur:
        found.append(close_pause(cur, last_assistant, last_ts, "transcript ended"))
    return found


def transcripts(root):
    root = os.path.expanduser(root)
    if os.path.isfile(root):
        return [root]
    return sorted(glob.glob(os.path.join(root, "*", "*.jsonl")))


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find past pauses in Claude Code session transcripts; write one JSON line each.")
    ap.add_argument("projects", help="~/.claude/projects, or one transcript file")
    ap.add_argument("out", help="output .jsonl file")
    args = ap.parse_args(argv)
    files = transcripts(args.projects)
    if not files:
        print("no transcripts found under %s" % args.projects, file=sys.stderr)
        return 2
    pauses = []
    for f in files:
        try:
            pauses.extend(mine_file(f))
        except (TypeError, AttributeError, KeyError, ValueError) as err:
            print("skipped %s: %s" % (f, err), file=sys.stderr)
    pauses.sort(key=lambda p: p.get("started_at") or "")
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    with open(args.out, "w", encoding="utf-8") as f:
        for p in pauses:
            f.write(json.dumps(p, ensure_ascii=False) + "\n")
    fails = sum(1 for p in pauses if p["failure"])
    print("Scanned %d transcript(s). Found %d past pause(s), %d failure(s). Wrote %s" % (
        len(files), len(pauses), fails, args.out))
    for p in pauses:
        print("  %s  %ss  %s turn(s)  %s  %s" % (
            p.get("started_at"), p.get("duration_s"), p.get("turns"),
            "FAIL " + ",".join(p["reasons"]) if p["failure"] else "ok", p["trigger"][:60].replace("\n", " ")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
