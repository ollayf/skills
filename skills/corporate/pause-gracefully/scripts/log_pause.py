import argparse
import json
import os
import re
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _common as c

LIMIT_S = 180
CLEAN = r"(?:all\s+)?(?:clean|good|fine|ok|okay)"
NO_ISSUES_RE = re.compile(
    r"(?:(?:none|no|nothing|n/?a|-)(?:\s+(?:issues?|problems?))?|%s)(?:\s*[,.;:-]?\s*%s)?[.!]?" % (CLEAN, CLEAN))
ENV_LOG = "PAUSE_GRACEFULLY_LOG"


def default_log():
    if os.environ.get(ENV_LOG):
        return os.path.expanduser(os.environ[ENV_LOG])
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return os.path.join(state, "pause-gracefully", "pauses.jsonl")


def has_issues(text):
    t = " ".join(str(text if text is not None else "").lower().split())
    return bool(t) and not NO_ISSUES_RE.fullmatch(t)


def num(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return value
    if isinstance(value, str):
        try:
            return float(value)
        except ValueError:
            return None
    return None


def secs(value):
    n = num(value)
    return "%d s" % n if n is not None else "? s"


def reason_list(value):
    if isinstance(value, list):
        return [str(x) for x in value]
    return [str(value)] if value else []


def read_log(path):
    records = []
    bad = 0
    try:
        f = open(path, encoding="utf-8")
    except OSError:
        return records, bad
    with f:
        for line in f:
            if not line.strip():
                continue
            try:
                d = json.loads(line)
            except ValueError:
                bad += 1
                continue
            if isinstance(d, dict):
                records.append(upgrade(d))
            else:
                bad += 1
    return records, bad


def upgrade(d):
    d.setdefault("format", 1)
    if "failure" not in d:
        reasons = []
        if (num(d.get("duration_s")) or 0) > LIMIT_S:
            reasons.append("over %d s" % LIMIT_S)
        if has_issues(d.get("issues")):
            reasons.append("issues")
        d["failure"] = bool(reasons)
        d["reasons"] = reasons
    return d


def review(path):
    records, bad = read_log(path)
    fails = [r for r in records if r.get("failure")]
    print("log: %s" % path)
    if not records:
        print("No pauses logged yet.")
        return 0
    durations = sorted(n for n in (num(r.get("duration_s")) for r in records) if n is not None)
    if durations:
        print("%d pause(s) logged, %d failure(s), median %d s, slowest %d s." % (
            len(records), len(fails), durations[len(durations) // 2], durations[-1]))
    else:
        print("%d pause(s) logged, %d failure(s), no readable durations." % (len(records), len(fails)))
    if bad:
        print("%d unreadable line(s) skipped." % bad)
    if not fails:
        print("No failed pauses.")
        return 0
    for i, r in enumerate(fails, 1):
        print("")
        print("%d. %s  %s  [%s]" % (i, r.get("ended_at", "?"), secs(r.get("duration_s")), ", ".join(reason_list(r.get("reasons")))))
        print("   repo: %s" % r.get("repo", "?"))
        print("   note: %s" % r.get("note", "?"))
        print("   stopped %s, left %s" % (r.get("stopped", "?"), r.get("left", "?")))
        print("   issues: %s" % (r.get("issues") or "none"))
        if r.get("lesson"):
            print("   lesson: %s" % r["lesson"])
        print("   skill %s, format %s" % (r.get("skill_version", "?"), r.get("format", "?")))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Log a finished pause and print how long it took, or review past failures.")
    ap.add_argument("--start", type=float, help="START_EPOCH printed by inventory.py")
    ap.add_argument("--repo")
    ap.add_argument("--note")
    ap.add_argument("--stopped", type=int)
    ap.add_argument("--left", type=int)
    ap.add_argument("--issues")
    ap.add_argument("--lesson", default="")
    ap.add_argument("--review", action="store_true", help="print past failed pauses")
    ap.add_argument("--log", default=None, help="log file (default $%s or ~/.local/state/pause-gracefully/pauses.jsonl)" % ENV_LOG)
    args = ap.parse_args(argv)
    path = os.path.expanduser(args.log) if args.log else default_log()

    if args.review:
        return review(path)

    need = [n for n in ("start", "repo", "note", "stopped", "left", "issues") if getattr(args, n) is None]
    if need:
        ap.error("missing " + ", ".join("--" + n for n in need))

    now = time.time()
    duration = int(round(now - args.start))
    if duration < 0:
        ap.error("--start is in the future")
    reasons = []
    if duration > LIMIT_S:
        reasons.append("over %d s" % LIMIT_S)
    if has_issues(args.issues):
        reasons.append("issues")
    record = {
        "format": c.FORMAT,
        "skill_version": c.skill_version(),
        "started_at": c.fmt_iso(args.start),
        "ended_at": c.fmt_iso(now),
        "duration_s": duration,
        "repo": os.path.realpath(os.path.expanduser(args.repo)),
        "note": args.note,
        "stopped": args.stopped,
        "left": args.left,
        "issues": args.issues.strip(),
        "lesson": args.lesson.strip(),
        "failure": bool(reasons),
        "reasons": reasons,
    }
    print("Pause took %d s." % duration)
    try:
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        with open(path, "a+b") as f:
            f.seek(0, os.SEEK_END)
            if f.tell() > 0:
                f.seek(-1, os.SEEK_END)
                if f.read(1) != b"\n":
                    f.write(b"\n")
            f.write((json.dumps(record, ensure_ascii=False) + "\n").encode("utf-8"))
    except OSError as e:
        print("could not write the log %s: %s" % (path, e), file=sys.stderr)
        return 1
    if reasons:
        print("Kept as a failure example (%s): %s" % (", ".join(reasons), path))
    else:
        print("Logged: %s" % path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
