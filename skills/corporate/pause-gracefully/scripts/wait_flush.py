import argparse
import glob
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _common as c

MAX_WAIT = 60.0


class Agent:
    def __init__(self, label, path, kind):
        self.label = label
        self.path = path
        self.kind = kind
        self.offset = 0
        self.delivered = None
        self.ended = None
        self.ended_any = None
        self.last = None
        self.done = False
        self.finished_before = False


def meta_of(jsonl):
    d = c.read_json(jsonl[: -len(".jsonl")] + ".meta.json")
    return d if isinstance(d, dict) else {}


def resolve(name, projects, sessions_dir, session_id):
    if os.path.isfile(name):
        return os.path.realpath(name), "file"
    aid = name[len("agent-"):] if name.startswith("agent-") else name
    scoped = []
    if session_id:
        scoped = glob.glob(os.path.join(projects, "*", session_id, "subagents", "agent-*.jsonl"))
    exact = [p for p in scoped if os.path.basename(p) == "agent-%s.jsonl" % aid]
    if not exact:
        exact = glob.glob(os.path.join(projects, "*", "*", "subagents", "agent-%s.jsonl" % aid))
    if exact:
        return max(exact, key=os.path.getmtime), "agent"
    if len(aid) >= 6:
        pref = [p for p in scoped if os.path.basename(p).startswith("agent-%s" % aid)]
        if len(pref) == 1:
            return pref[0], "agent"
    low = name.lower()
    named = [p for p in scoped if (meta_of(p).get("description") or "").lower() == low]
    if len(named) == 1:
        return named[0], "agent"
    if len(named) > 1:
        return max(named, key=os.path.getmtime), "agent"
    for s in c.load_sessions(sessions_dir):
        if (s.get("name") or "").lower() == low or s.get("sessionId") == name:
            t = c.find_transcript(projects, s.get("sessionId", ""))
            if t:
                return t, "teammate"
    t = c.find_transcript(projects, name)
    if t:
        return t, "teammate"
    return None, None


def scan(agent, since):
    entries, agent.offset = c.read_new(agent.path, agent.offset)
    for e in entries:
        ts = c.parse_ts(e.get("timestamp"))
        if ts is None or ts < since:
            continue
        agent.last = ts
        if c.is_pause_message(c.delivery_text(e)):
            if agent.delivered is None:
                agent.delivered = ts
            agent.ended = None
        elif c.is_turn_end(e):
            agent.ended_any = ts
            if agent.delivered is not None:
                agent.ended = ts
        elif e.get("type") == "assistant":
            if agent.delivered is not None:
                agent.ended = None
    if agent.delivered is not None and agent.ended is not None:
        agent.done = True


def check_finished(agent):
    if agent.kind != "agent" or agent.done:
        return
    if meta_of(agent.path).get("finished") is not True:
        return
    if agent.last is None:
        agent.finished_before = True
        agent.done = True
    elif agent.delivered is not None:
        agent.ended = agent.ended or agent.last
        agent.done = True


def describe(agent, since):
    if agent.finished_before:
        return "not running: finished before the message, nothing to flush"
    if agent.done:
        return "acted on the message, turn ended at %s (+%ds)" % (c.fmt_clock(agent.ended), int(agent.ended - since))
    if agent.delivered is not None:
        return "message received at %s, still working, turn not ended" % c.fmt_clock(agent.delivered)
    if agent.ended_any is not None:
        return "turn ended at %s but the message is not in its transcript yet" % c.fmt_clock(agent.ended_any)
    if agent.last is not None:
        return "still working, message not in its transcript yet"
    return "no activity since START_EPOCH, message not in its transcript yet"


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Wait until each named agent has acted on the flush message and ended its turn (60 s at most).")
    ap.add_argument("--since", type=float, required=True, help="START_EPOCH printed by inventory.py")
    ap.add_argument("agents", nargs="+", help="agent id, agent description, teammate session name, or transcript path")
    ap.add_argument("--timeout", type=float, default=MAX_WAIT, help="seconds to wait, at most 60 (default 60)")
    ap.add_argument("--interval", type=float, default=1.0)
    ap.add_argument("--projects", default=c.default_projects_dir())
    ap.add_argument("--sessions-dir", default=c.default_sessions_dir())
    ap.add_argument("--session-id", default=os.environ.get("CLAUDE_CODE_SESSION_ID"))
    args = ap.parse_args(argv)

    timeout = max(0.0, min(args.timeout, MAX_WAIT))
    t0 = time.time()
    agents = []
    missing = []
    for name in args.agents:
        path, kind = resolve(name, args.projects, args.sessions_dir, args.session_id)
        if path:
            agents.append(Agent(name, path, kind))
            print("watching %s: %s" % (name, path))
        else:
            missing.append(name)
            print("UNKNOWN %s: no transcript found, cannot confirm" % name)
    sys.stdout.flush()

    reported = set()
    while True:
        for a in agents:
            if a.done:
                continue
            scan(a, args.since)
            check_finished(a)
            if a.done and a.label not in reported:
                reported.add(a.label)
                print("DONE    %s: %s" % (a.label, describe(a, args.since)))
                sys.stdout.flush()
        if all(a.done for a in agents):
            break
        if time.time() - t0 >= timeout:
            break
        time.sleep(min(args.interval, max(0.05, timeout - (time.time() - t0))))

    waited = time.time() - t0
    pending = [a for a in agents if not a.done]
    for a in pending:
        print("WAITING %s: %s" % (a.label, describe(a, args.since)))
    if not pending and not missing:
        before = sum(1 for a in agents if a.finished_before)
        if before:
            print("All %d agent(s) confirmed: %d acted on the message and ended its turn, %d had already finished. Waited %.0f s." % (
                len(agents), len(agents) - before, before, waited))
        else:
            print("All %d agent(s) acted on the message, turn ended. Waited %.0f s." % (len(agents), waited))
        return 0
    if pending:
        print("TIMEOUT after %.0f s: %d of %d not confirmed. TaskStop them anyway." % (
            waited, len(pending) + len(missing), len(agents) + len(missing)))
    else:
        print("%d of %d confirmed; %d unknown. Waited %.0f s." % (
            len(agents), len(agents) + len(missing), len(missing), waited))
    return 0


if __name__ == "__main__":
    sys.exit(main())
