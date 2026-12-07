import argparse
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import _common as c

SNAPSHOT_MARK = "/shell-snapshots/snapshot-"
BG_RE = re.compile(r"(?:running in background with ID: |manually backgrounded by user with ID: |moved to the background \(ID: )([A-Za-z0-9_-]+)")
BG_NEEDLES = ("running in background with ID: %s", "backgrounded by user with ID: %s", "moved to the background (ID: %s)")
BG_MARKS = (b"run_in_background", b"running in background", b"moved to the background", b"backgrounded by user", b'"Bash"')
EVAL_RE = re.compile(r"&& eval '(.*)'(?: < /dev/null)? && pwd -P >\| \S+\s*$", re.S)
OLD_EVAL_RE = re.compile(r"eval '(.*)' < /dev/null", re.S)
PASS_THROUGH = {"sh", "bash", "zsh", "dash", "time", "timeout", "gtimeout", "nohup", "env", "nice", "caffeinate"}
WRAPPERS = {"time", "nohup", "nice", "exec", "command", "builtin", "env", "caffeinate"}
PYTHON_RE = re.compile(r"python[0-9.]*$")
SEPARATORS = {";", "&&", "||", "|", "&", "(", ")", "\n"}
REDIRECTS = {">", ">>", "<", "<<", ">&", "&>", "<&", ">|"}
OUT_RE = re.compile(r"Output is being written to: (\S+?\.output)")
NOTE_RE = re.compile(r"<task-id>([A-Za-z0-9_-]+)</task-id>.*?<status>([a-z_]+)</status>", re.S)
DONE_STATES = ("completed", "killed", "failed", "stopped")
TAIL_BYTES = 65536
SELF_PATH = os.path.realpath(os.path.abspath(__file__))
SELF_NAME = os.path.basename(SELF_PATH)
SELF_SUFFIX = "/pause-gracefully/scripts/" + SELF_NAME
GIT = ["git", "--no-optional-locks"]


def run(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
        return p.stdout.decode("utf-8", "replace")
    except (OSError, subprocess.TimeoutExpired):
        return ""


def run_ok(cmd, timeout=5):
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=timeout)
    except (OSError, subprocess.TimeoutExpired):
        return "", False
    return p.stdout.decode("utf-8", "replace"), p.returncode == 0


def start(cmd):
    try:
        return subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    except OSError:
        return None


def finish(proc, timeout=5):
    if proc is None:
        return ""
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        out, _ = proc.communicate()
    return out.decode("utf-8", "replace")


def finish_ok(proc, timeout=5):
    if proc is None:
        return "", False
    try:
        out, _ = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        return "", False
    text = out.decode("utf-8", "replace")
    return text, proc.returncode == 0 or bool(text.strip())


def process_table():
    uid = os.getuid()
    procs = {}
    out, ok = run_ok(["ps", "-axo", "pid=,ppid=,pgid=,uid=,tty=,etime=,command="])
    for line in out.splitlines():
        parts = line.split(None, 6)
        if len(parts) < 7:
            continue
        try:
            pid, ppid, pgid, puid = int(parts[0]), int(parts[1]), int(parts[2]), int(parts[3])
        except ValueError:
            continue
        if puid != uid:
            continue
        procs[pid] = {"pid": pid, "ppid": ppid, "pgid": pgid, "tty": parts[4], "etime": parts[5], "cmd": parts[6]}
    return procs, ok and os.getpid() in procs


def parse_lsof(out):
    res = {}
    pid = None
    fd = None
    for line in out.splitlines():
        if not line:
            continue
        tag, val = line[0], line[1:]
        if tag == "p":
            pid = int(val)
            fd = None
        elif tag == "f":
            fd = val
        elif tag == "n" and pid is not None:
            res.setdefault(pid, {})[fd] = val
    return res


def ancestors(pid, procs):
    seen = []
    while pid in procs and pid not in seen:
        seen.append(pid)
        pid = procs[pid]["ppid"]
        if pid <= 1:
            break
    return seen


def children_map(procs):
    kids = {}
    for p in procs.values():
        kids.setdefault(p["ppid"], []).append(p["pid"])
    return kids


def descendants(pid, kids):
    out = []
    stack = list(kids.get(pid, []))
    while stack:
        q = stack.pop()
        if q in out:
            continue
        out.append(q)
        stack.extend(kids.get(q, []))
    return out


def eval_body(cmd):
    m = EVAL_RE.search(cmd) or OLD_EVAL_RE.search(cmd)
    return m.group(1).replace("'\"'\"'", "'") if m else None


def norm(text):
    return " ".join(text.split())


def ps_visible(text):
    return re.sub(r"[\x00-\x1f\x7f]", lambda m: "\\%03o" % ord(m.group(0)), text)


def own_call(procs):
    for a in ancestors(os.getpid(), procs)[1:]:
        cmd = procs[a]["cmd"]
        if SNAPSHOT_MARK in cmd:
            body = eval_body(run(["ps", "-ww", "-o", "command=", "-p", str(a)]) or cmd)
            return norm(body) if body else None
        prog = os.path.basename(cmd.split(None, 1)[0] if cmd.split() else "").lstrip("-")
        if prog not in PASS_THROUGH:
            return None
    return None


def job_command(cmd):
    body = eval_body(cmd)
    text = body if body is not None else cmd
    text = " ".join(text.split())
    return text if len(text) <= 110 else text[:107] + "..."


def short(cmd, n=110):
    cmd = " ".join(cmd.split())
    return cmd if len(cmd) <= n else cmd[: n - 3] + "..."


def find_session(args, procs, sessions):
    pid = args.session_pid or os.environ.get("CLAUDE_PID")
    sid = args.session_id or os.environ.get("CLAUDE_CODE_SESSION_ID")
    by_pid = {int(s["pid"]): s for s in sessions}
    if pid:
        pid = int(pid)
    else:
        for a in ancestors(os.getpid(), procs):
            if a in by_pid:
                pid = a
                break
    name = None
    if pid and pid in by_pid:
        sid = sid or by_pid[pid].get("sessionId")
        name = by_pid[pid].get("name")
    if not name and sid:
        for s in sessions:
            if s.get("sessionId") == sid:
                name = s.get("name")
    return pid, sid, name


def tasks_dirs(args, sid, output_paths=()):
    if args.tasks_dir:
        return [args.tasks_dir]
    dirs = []
    notes = os.environ.get("CLAUDE_CODE_CHILD_NOTES_DIR")
    if notes:
        dirs.append(os.path.join(os.path.dirname(notes.rstrip("/")), "tasks"))
    for path in output_paths:
        if path and path.endswith(".output") and os.path.basename(os.path.dirname(path)) == "tasks":
            dirs.append(os.path.dirname(path))
    if sid:
        uid = os.getuid()
        for base in ("/private/tmp", "/tmp"):
            dirs.extend(glob.glob(os.path.join(base, "claude-%d" % uid, "*", sid, "tasks")))
    out = []
    for d in dirs:
        r = os.path.realpath(d)
        if os.path.isdir(r) and r not in out:
            out.append(r)
    return out


def background_bash_ids(transcript, notes=None, outputs=None):
    ids = {}
    if not transcript:
        return ids
    commands = {}
    try:
        f = open(transcript, "rb")
    except OSError:
        return ids
    with f:
        for raw in f:
            if notes is not None and b"<task-notification>" in raw and b"<status>" in raw:
                e = c.parse_line(raw) or {}
                ts = c.parse_ts(e.get("timestamp"))
                for tid, status in NOTE_RE.findall(raw.decode("utf-8", "replace")):
                    if ts and (tid not in notes or notes[tid][0] <= ts):
                        notes[tid] = (ts, status)
            if not any(k in raw for k in BG_MARKS):
                continue
            e = c.parse_line(raw)
            if e is None or e.get("type") not in ("assistant", "user"):
                continue
            content = c.message(e).get("content")
            if not isinstance(content, list):
                continue
            for x in content:
                if not isinstance(x, dict):
                    continue
                if x.get("type") == "tool_use" and isinstance(x.get("input"), dict):
                    cmd = x["input"].get("command")
                    commands[x.get("id")] = cmd if isinstance(cmd, str) else ""
                if x.get("type") == "tool_result":
                    body = x.get("content")
                    if isinstance(body, list):
                        body = " ".join(b.get("text") for b in body if isinstance(b, dict) and isinstance(b.get("text"), str))
                    if not isinstance(body, str):
                        continue
                    m = BG_RE.search(body)
                    if m:
                        ids[m.group(1)] = commands.get(x.get("tool_use_id"), "")
                        o = OUT_RE.search(body or "")
                        if o and outputs is not None:
                            outputs.append(o.group(1))
    return ids


def started_by_subagent(task, sub):
    if not sub or not os.path.isdir(sub):
        return None
    needles = [(n % task).encode() for n in BG_NEEDLES]
    for jp in glob.glob(os.path.join(sub, "agent-*.jsonl")):
        try:
            with open(jp, "rb") as f:
                data = f.read()
                if any(n in data for n in needles):
                    return os.path.basename(jp)[len("agent-"): -len(".jsonl")]
        except OSError:
            continue
    return None


def last_line(path):
    try:
        size = os.path.getsize(path)
        with open(path, "rb") as f:
            f.seek(max(0, size - 4096))
            data = f.read().decode("utf-8", "replace")
    except OSError:
        return None, 0
    lines = [l for l in data.splitlines() if l.strip()]
    return (lines[-1].strip()[:100] if lines else ""), size


def tail_entries(path):
    try:
        size = os.path.getsize(path)
        f = open(path, "rb")
    except OSError:
        return []
    with f:
        window = TAIL_BYTES
        while True:
            start = max(0, size - window)
            f.seek(start)
            lines = f.read().splitlines()
            if start > 0 and lines:
                lines = lines[1:]
            entries = [e for e in (c.parse_line(raw) for raw in lines) if e is not None]
            if start == 0 or any(e.get("type") == "assistant" or c.is_interrupt(e) for e in entries):
                return entries
            window *= 4


def shell_tokens(cmd):
    try:
        lex = shlex.shlex(cmd.replace("\n", " ; "), posix=True, punctuation_chars=True)
        lex.whitespace_split = True
        lex.commenters = ""
        return list(lex)
    except ValueError:
        return cmd.split()


def simple_commands(tokens):
    cur = []
    skip = False
    for t in tokens:
        if skip:
            skip = False
            continue
        if t in SEPARATORS:
            if cur:
                yield cur
            cur = []
        elif t in REDIRECTS:
            skip = True
        else:
            cur.append(t)
    if cur:
        yield cur


def expand(token, env):
    token = re.sub(r"\$\{(\w+)\}|\$(\w+)", lambda m: env.get(m.group(1) or m.group(2), m.group(0)), token)
    return os.path.expanduser(token)


def script_of(words):
    i = 0
    while i < len(words) and (os.path.basename(words[i]) in WRAPPERS or os.path.basename(words[i]) in ("timeout", "gtimeout")):
        timed = os.path.basename(words[i]) in ("timeout", "gtimeout")
        i += 1
        while i < len(words) and words[i].startswith("-"):
            i += 1
        if timed:
            i += 1
        while i < len(words) and re.match(r"^\w+=", words[i]):
            i += 1
    if i >= len(words):
        return None
    if not PYTHON_RE.match(os.path.basename(words[i])):
        return words[i]
    i += 1
    while i < len(words) and words[i].startswith("-"):
        if words[i][:2] in ("-m", "-c"):
            return None
        i += 2 if words[i] in ("-W", "-X") else 1
    return words[i] if i < len(words) else None


def is_our_script(path, cwd):
    if "$" in path:
        return path.endswith("/scripts/" + SELF_NAME)
    if path.replace(os.sep, "/").endswith(SELF_SUFFIX):
        return True
    if not os.path.isabs(path):
        if not isinstance(cwd, str):
            return False
        path = os.path.join(cwd, path)
    return os.path.realpath(path) == SELF_PATH


def runs_self(cmd, cwd=None):
    if SELF_NAME not in cmd:
        return False
    env = {}
    for words in simple_commands(shell_tokens(cmd)):
        if all(re.match(r"^\w+=", w) for w in words):
            for w in words:
                k, _, v = w.partition("=")
                env[k] = expand(v, env)
            continue
        words = [expand(w, env) for w in words]
        if words[0] == "cd":
            target = words[1] if len(words) > 1 else os.path.expanduser("~")
            cwd = target if os.path.isabs(target) else (os.path.join(cwd, target) if isinstance(cwd, str) else None)
            continue
        script = script_of(words)
        if script and os.path.basename(script) == SELF_NAME and is_our_script(script, cwd):
            return True
    return False


def agent_state(jsonl, note=None, caller=None):
    meta_path = jsonl[: -len(".jsonl")] + ".meta.json"
    meta = c.read_json(meta_path)
    if not isinstance(meta, dict):
        meta = {}
    last_stop = None
    last_ts = None
    pending_input = False
    pending_cmds = []
    for e in tail_entries(jsonl):
        ts = c.parse_ts(e.get("timestamp"))
        if ts:
            last_ts = ts
        if e.get("type") == "assistant":
            last_stop = "end_turn" if c.is_turn_end(e) else c.message(e).get("stop_reason")
            pending_input = False
            for x in c.message(e).get("content") or []:
                if isinstance(x, dict) and x.get("type") == "tool_use" and isinstance(x.get("input"), dict):
                    pending_cmds.append((str(x["input"].get("command", "")), e.get("cwd")))
        elif c.is_interrupt(e):
            last_stop = "interrupted"
            pending_input = False
            pending_cmds = []
        elif c.is_delivery(e):
            pending_input = True
            pending_cmds = []
        elif c.user_text(e) is None and e.get("type") == "user":
            pending_cmds = []
    if meta.get("finished") is True:
        status = "finished"
    elif note and note[1] in DONE_STATES and (last_ts is None or note[0] >= last_ts - 1):
        status = "finished"
    elif last_stop == "interrupted":
        status = "finished"
    elif last_stop == "end_turn" and not pending_input:
        status = "idle"
    else:
        status = "running"
    if status == "running":
        if caller is not None:
            mine = any(norm(ps_visible(cmd)) == caller for cmd, _ in pending_cmds)
        else:
            mine = any(runs_self(cmd, cwd) for cmd, cwd in pending_cmds)
        if mine:
            status = "self"
    return status, meta, last_ts


def teams_for(teams_dir, sid, name):
    rows = []
    for cfg in glob.glob(os.path.join(teams_dir, "*", "config.json")):
        try:
            with open(cfg, encoding="utf-8") as f:
                text = f.read()
            d = json.loads(text)
        except (OSError, ValueError):
            continue
        if sid not in text and not (name and name in text):
            continue
        members = d.get("members") if isinstance(d, dict) else None
        for m in members or []:
            if isinstance(m, dict):
                rows.append((os.path.basename(os.path.dirname(cfg)), m))
    return rows


def git_info(repo):
    lines = []
    top = run(GIT + ["-C", repo, "rev-parse", "--show-toplevel"]).strip()
    if not top:
        return ["not a git repository"], [], 0
    st = start(GIT + ["-C", repo, "status", "--porcelain=v1", "-b"])
    wt = start(GIT + ["-C", repo, "worktree", "list", "--porcelain"])
    status = finish(st).splitlines()
    head = status[0][3:] if status and status[0].startswith("## ") else "?"
    changed = [l for l in status[1:] if l.strip()]
    lines.append("branch %s, %d uncommitted path(s)%s" % (head, len(changed), "" if changed else " (clean)"))
    worktrees = []
    cur = {}
    for l in finish(wt).splitlines() + [""]:
        if not l.strip():
            if cur:
                worktrees.append(cur)
            cur = {}
        elif l.startswith("worktree "):
            cur["path"] = l[9:]
        elif l.startswith("branch "):
            cur["branch"] = l[7:].replace("refs/heads/", "")
        elif l == "detached":
            cur["branch"] = "(detached)"
    procs = []
    others = [w for w in worktrees if os.path.realpath(w.get("path", "")) != os.path.realpath(top)][:20]
    for w in others:
        procs.append((w, start(GIT + ["-C", w["path"], "status", "--porcelain=v1"])))
    for w, p in procs:
        n = len([l for l in finish(p).splitlines() if l.strip()])
        lines.append("worktree %s [%s] %d uncommitted path(s)" % (w.get("path"), w.get("branch", "?"), n))
    return lines, [w.get("path") for w in worktrees if w.get("path")], len(changed)


def main(argv=None):
    ap = argparse.ArgumentParser(description="List what is running for a pause, and print START_EPOCH.")
    ap.add_argument("repo")
    ap.add_argument("--session-pid", type=int)
    ap.add_argument("--session-id")
    ap.add_argument("--projects", default=c.default_projects_dir())
    ap.add_argument("--sessions-dir", default=c.default_sessions_dir())
    ap.add_argument("--tasks-dir")
    ap.add_argument("--teams-dir", default=os.path.join(c.claude_home(), "teams"))
    args = ap.parse_args(argv)

    t0 = time.time()
    print("START_EPOCH=%d" % int(t0))
    sys.stdout.flush()

    repo = os.path.realpath(os.path.expanduser(args.repo))
    if not os.path.isdir(repo):
        print("error: repo %s is not a folder" % args.repo, file=sys.stderr)
        return 2

    uid = os.getuid()
    lsof_cwd = start(["lsof", "-a", "-d", "cwd", "-u", str(uid), "-Fpn", "-w"])
    git_lines, worktree_paths, _ = git_info(repo)
    procs, ps_ok = process_table()
    sessions = c.load_sessions(args.sessions_dir)
    pid, sid, name = find_session(args, procs, sessions)
    lsof_out, lsof_ok = finish_ok(lsof_cwd)
    cwd_of = {p: v.get("cwd") for p, v in parse_lsof(lsof_out).items()}
    lsof_ok = lsof_ok and bool(cwd_of)
    unknown = []
    if not ps_ok:
        unknown.append("process table could not be read (ps failed)")
    if not lsof_ok:
        unknown.append("working directories could not be read (lsof failed)")
    kids = children_map(procs)
    own = set(ancestors(os.getpid(), procs))
    own.update(descendants(os.getpid(), kids))
    caller = own_call(procs)

    print("repo: %s" % repo)
    print("session: %s (pid %s, name %s)" % (sid or "unknown", pid or "unknown", name or "-"))

    jobs = []
    job_pids = set()
    if pid:
        for k in kids.get(pid, []):
            p = procs[k]
            if SNAPSHOT_MARK not in p["cmd"] or k in own:
                continue
            tree = descendants(k, kids)
            job_pids.add(k)
            job_pids.update(tree)
            jobs.append((p, tree))
    out_of = {}
    if jobs:
        fds = run(["lsof", "-a", "-p", ",".join(str(p["pid"]) for p, _ in jobs), "-d", "1", "-Fpn", "-w"])
        out_of = {p: v.get("1") for p, v in parse_lsof(fds).items()}

    transcript = c.find_transcript(args.projects, sid) if sid else None
    notes = {}
    recorded = []
    bg_ids = background_bash_ids(transcript, notes, recorded)
    tdirs = tasks_dirs(args, sid, recorded + [v for v in out_of.values() if v])
    sub = c.subagents_dir(args.projects, sid) if sid else None
    by_agent = {}

    alive_jobs = 0
    live_task_ids = set()
    print("")
    print("== Harness Bash jobs (this session)")
    if not ps_ok:
        print("UNKNOWN: could not read the process table (ps failed); live jobs cannot be listed")
    elif not jobs:
        print("none")
    for p, tree in jobs:
        out = out_of.get(p["pid"]) or ""
        task = os.path.basename(out)[: -len(".output")] if out.endswith(".output") else "?"
        live_task_ids.add(task)
        cwds = [cwd_of.get(q) for q in [p["pid"]] + tree]
        inside = any(c.in_dir(x, repo) for x in cwds if x)
        mark = "" if inside else (" [cwd unknown]" if not lsof_ok else " [cwd outside repo]")
        if task not in bg_ids and task != "?":
            owner = started_by_subagent(task, sub)
            if owner:
                bg_ids[task] = ""
                by_agent[task] = owner
        fg = task not in bg_ids and task != "?"
        kind = "foreground call" if fg else ("background, started by agent %s" % by_agent[task] if task in by_agent else "background")
        if not fg:
            alive_jobs += 1
        print("ALIVE  task %s  pid %d (+%d child)  %s  cwd %s%s" % (task, p["pid"], len(tree), kind, cwd_of.get(p["pid"]) or "?", mark))
        print("       cmd: %s" % job_command(p["cmd"]))
        if out:
            print("       output: %s" % out)

    print("")
    print("== Task files (this session)")
    if not tdirs:
        print("no task folder found")
    bash_files = []
    agent_files = []
    for d in tdirs:
        for f in sorted(os.listdir(d)):
            if not f.endswith(".output"):
                continue
            full = os.path.join(d, f)
            if os.path.islink(full):
                agent_files.append(full)
            else:
                bash_files.append(full)
    ended = 0
    for full in bash_files:
        tid = os.path.basename(full)[: -len(".output")]
        if tid not in bg_ids:
            continue
        line, size = last_line(full)
        if not ps_ok:
            print("UNKNOWN bash %s  %d bytes  last: %s  (alive or ended: unknown, process table unreadable)" % (tid, size, line))
        elif tid in live_task_ids:
            print("ALIVE  bash %s  %d bytes  last: %s" % (tid, size, line))
        else:
            ended += 1
            print("ended  bash %s  %d bytes  last: %s" % (tid, size, line))
            print("       cmd: %s" % short(bg_ids.get(tid) or "?"))
    if tdirs and not bg_ids:
        print("no background Bash in this session")

    alive_agents = 0
    idle_agents = 0
    finished_agents = 0
    agent_paths = sorted(glob.glob(os.path.join(sub, "agent-*.jsonl"))) if sub else []
    for link in agent_files:
        target = os.path.realpath(link)
        if target.endswith(".jsonl") and target not in agent_paths and os.path.exists(target):
            agent_paths.append(target)
    now = time.time()
    for jp in agent_paths:
        aid = os.path.basename(jp)[len("agent-"): -len(".jsonl")]
        status, meta, last_ts = agent_state(jp, notes.get(aid), caller)
        age = "%ds ago" % int(now - last_ts) if last_ts else "?"
        desc = meta.get("description") or "-"
        if status == "finished":
            finished_agents += 1
            continue
        if status == "self":
            print("self   agent %s  \"%s\"  the agent running this inventory" % (aid, desc))
            continue
        if status == "idle":
            idle_agents += 1
            print("idle   agent %s  \"%s\"  turn ended, last entry %s" % (aid, desc, age))
        else:
            alive_agents += 1
            print("ALIVE  agent %s  \"%s\"  running, last entry %s  transcript %s" % (aid, desc, age, jp))
    if finished_agents:
        print("(%d finished agent(s) not shown)" % finished_agents)
    if not agent_paths:
        print("no agents in this session")

    print("")
    print("== Teammates and other sessions on this repo")
    team_rows = teams_for(args.teams_dir, sid or "", name)
    mates = 0
    for team, m in team_rows:
        mname = m.get("name") or m.get("agentId") or "?"
        if mname == name:
            continue
        mates += 1
        print("team %s  member %s  %s" % (team, mname, " ".join("%s=%s" % (k, m[k]) for k in ("agentId", "status") if k in m)))
    roots = [repo] + [w for w in worktree_paths if w]
    peers = 0
    for s in sorted(sessions, key=lambda s: s.get("name") or ""):
        if s.get("sessionId") == sid or int(s.get("pid", 0)) == pid:
            continue
        if not any(c.in_dir(s.get("cwd"), r) for r in roots):
            continue
        if not c.pid_alive(s.get("pid")):
            continue
        peers += 1
        print("other  session %s  pid %s  %s  cwd %s  [not ours unless you started it]" % (
            s.get("name") or "-", s.get("pid"), s.get("status") or "?", s.get("cwd")))
    if not team_rows and not peers:
        print("none")

    claude_pids = {int(s["pid"]): s for s in sessions}
    detached = []
    foreign = []
    for q, cwd in cwd_of.items():
        if q not in procs or q in own or q in job_pids or q in claude_pids:
            continue
        if not c.in_dir(cwd, repo):
            continue
        p = procs[q]
        if p["tty"] not in ("??", "?", "-"):
            continue
        chain = ancestors(q, procs)[1:]
        if pid and pid in chain:
            continue
        owner = next((claude_pids[a] for a in chain if a in claude_pids), None)
        if owner:
            foreign.append((p, owner))
        else:
            detached.append(p)
    print("")
    print("== Detached jobs with cwd in repo")
    if not ps_ok:
        print("UNKNOWN: could not read the process table (ps failed); detached jobs not checked")
    elif not lsof_ok:
        print("UNKNOWN: could not read working directories (lsof failed); detached jobs not checked")
    elif not detached:
        print("none")
    for p in sorted(detached, key=lambda p: p["pid"]):
        parent = "ppid 1" if p["ppid"] == 1 else "ppid %d %s" % (p["ppid"], short(procs.get(p["ppid"], {}).get("cmd", "?"), 40))
        print("ALIVE  pid %d  pgid %d  up %s  %s  cmd: %s" % (p["pid"], p["pgid"], p["etime"], parent, short(p["cmd"])))
    if foreign:
        print("other Claude sessions' jobs in repo (not ours):")
        for p, owner in sorted(foreign, key=lambda x: x[0]["pid"]):
            print("       pid %d  session %s  cmd: %s" % (p["pid"], owner.get("name") or owner.get("pid"), short(p["cmd"], 80)))

    print("")
    print("== Git")
    for l in git_lines:
        print(l)

    print("")
    print("== Summary")
    ours = alive_jobs + alive_agents
    if ours:
        print("STILL ALIVE from this session: %d (background Bash %d, agents running %d)" % (ours, alive_jobs, alive_agents))
        if unknown:
            print("UNKNOWN: %s; more may be alive" % "; ".join(unknown))
    elif unknown:
        print("UNKNOWN whether anything is alive from this session (agents running 0): %s. Do not report nothing alive." % "; ".join(unknown))
    else:
        print("NOTHING ALIVE from this session (background Bash 0, agents running 0)")
    if idle_agents:
        print("idle agents (turn ended, can be stopped): %d" % idle_agents)
    if detached:
        print("DETACHED ALIVE in repo: %d (kill only the ones this session started)" % len(detached))
    if peers or mates:
        print("other sessions / teammates on this repo: %d" % (peers + mates))
    if ended:
        print("background Bash ended: %d" % ended)
    print("inventory took %.1f s" % (time.time() - t0))
    return 0


if __name__ == "__main__":
    sys.exit(main())
