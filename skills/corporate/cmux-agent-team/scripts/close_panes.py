from __future__ import annotations

import argparse
import datetime
import glob
import json
import os
import re
import shlex
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))
import pane_record as R

USAGE = """Close the panes of Managers that are Absolutely done.

  close_panes.py check --record <pane record> [--stream <s> ...]
  close_panes.py close --record <pane record> --stream <s> [--stream <s> ...]

check changes nothing. It prints one line per pane:
  CLOSE    the pane may be closed now
  KEEP     it stays open; the reason follows
  CLOSED   the record already has it closed
  REFUSED  the stream is not in the record
close runs the same checks again, then for each pane that passes: saves the Manager's
final message beside the record, records the command that reopens its session, forces
the close with the workspace named, confirms the surface is gone, and marks it closed.
It then runs layout.py rebalance when that script sits beside this one.

Exit codes: 0 every named pane is (or would be) closed, 1 at least one was kept,
refused or failed, 2 bad arguments, an unreadable record, or no cmux."""

WORKING = "esc to interrupt"
ACTIVITY = re.compile(r"^\s*[^\w\s]\s+\S+…\s*\(\d")
PROMPT_SIGNS = ("do you want to", "would you like to", "esc to cancel", "press enter to confirm",
                "enter to select", "enter to confirm")
CODEX_PLACEHOLDERS = (
    "ask codex to do anything", "explain this codebase", "summarize recent commits",
    "implement {feature}", "find and fix a bug in @filename", "write tests for @filename",
    "improve documentation in @filename", "run /review on my current changes",
    "use /skills to list available skills",
)
KEPT_FLAGS = {
    "claude": ("--model", "--effort", "--permission-mode", "-n", "--name", "--add-dir"),
    "codex": ("-m", "--model", "-c", "--config", "-s", "--sandbox", "-a", "--ask-for-approval",
              "--add-dir"),
}
NAME_FLAGS = ("-n", "--name")
TAIL = 20
CONFIRM_TRIES = 6
RECHECK_SECONDS = 2
BUSY = ("running", "needsInput")


class Refused(Exception):
    pass


def now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def require_uuid(value, what):
    if not isinstance(value, str) or not R.UUID.fullmatch(value):
        raise Refused("%s %r is not a cmux UUID; nothing is sent to cmux" % (what, value))
    return value


def cmux(*args, timeout=30):
    env = dict(os.environ, CMUX_QUIET="1")
    try:
        proc = subprocess.run(["cmux"] + list(args), stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              stdin=subprocess.DEVNULL, env=env, timeout=timeout)
    except FileNotFoundError:
        raise Refused("cmux is not on PATH")
    except subprocess.TimeoutExpired:
        return 124, "", "cmux %s timed out" % args[0]
    return proc.returncode, proc.stdout.decode("utf-8", "replace"), proc.stderr.decode("utf-8", "replace")


def cmux_json(*args):
    code, out, err = cmux("--json", *args)
    if code != 0:
        raise Refused("cmux %s failed: %s" % (" ".join(args[:1]), (err or out).strip()))
    try:
        return json.loads(out)
    except ValueError:
        raise Refused("cmux %s printed no JSON" % args[0])


def same(a, b):
    return bool(a) and bool(b) and a.lower() == b.lower()


def same_folder(a, b):
    if not a or not b:
        return False
    return os.path.realpath(a.rstrip("/") or "/") == os.path.realpath(b.rstrip("/") or "/")


def layout_now(workspace):
    code, out, err = cmux("--json", "--id-format", "both", "tree", "--workspace", require_uuid(workspace, "workspace"))
    if code != 0:
        said = (err or out).strip()
        if "not_found" in said:
            return False, {}
        raise Refused("cmux tree failed: %s" % said)
    try:
        tree = json.loads(out)
    except ValueError:
        raise Refused("cmux tree printed no JSON")
    places = {}
    for window in tree.get("windows") or []:
        for ws in window.get("workspaces") or []:
            if not same(ws.get("id"), workspace):
                continue
            for pane in ws.get("panes") or []:
                for surface in pane.get("surfaces") or []:
                    places[(surface.get("id") or "").lower()] = {
                        "workspace": ws.get("id") or "",
                        "pane": pane.get("id") or "",
                        "tabs": len(pane.get("surfaces") or []),
                        "id": surface.get("id") or "",
                    }
    return True, places


def flag_value(args, flags):
    found = None
    for i, arg in enumerate(args):
        for flag in flags:
            if arg == flag and i + 1 < len(args):
                found = args[i + 1]
            elif arg.startswith(flag + "=") and flag.startswith("--"):
                found = arg[len(flag) + 1:]
    return found


def session_for(workspace, surface):
    require_uuid(workspace, "workspace")
    require_uuid(surface, "surface")
    data = cmux_json("sessions", "list", "--workspace", workspace, "--surface", surface)
    found = [s for s in data.get("sessions") or [] if same(s.get("surface_id"), surface)
             and (not s.get("workspace_id") or same(s.get("workspace_id"), workspace))]
    if not found:
        return None
    found.sort(key=lambda s: (bool(s.get("active_for_surface")), s.get("updated_at_unix") or 0))
    best = found[-1]
    args = [str(a) for a in best.get("launch_arguments") or []]
    return {
        "agent": best.get("agent") or "",
        "session_id": best.get("session_id") or "",
        "folder": best.get("launch_working_directory") or best.get("cwd") or "",
        "name": flag_value(args, NAME_FLAGS),
        "lifecycle": best.get("agent_lifecycle") or "",
        "transcript": best.get("transcript_path") or best.get("codex_transcript_path") or "",
        "arguments": args,
    }


def identity_problem(pane, session):
    if session is None:
        return "no agent session is recorded for this pane in cmux"
    if session["agent"] != pane["agent"]:
        return "the pane runs %s, the record says %s" % (session["agent"] or "no agent", pane["agent"])
    if not same_folder(session["folder"], pane["worktree"]):
        return "its session runs in %s, the record says %s" % (session["folder"] or "an unknown folder",
                                                               pane["worktree"])
    if session["name"] is not None and session["name"] != pane["session_name"]:
        return "its session is named %r, the record says %r" % (session["name"], pane["session_name"])
    if session["name"] is None and pane["agent"] == "claude":
        return "its session has no name, the record says %r" % pane["session_name"]
    return None


def is_rule(line):
    s = line.strip()
    return s.startswith("──") and s.count("─") >= 10


def claude_box(lines):
    rules = [i for i, line in enumerate(lines) if is_rule(line)]
    if len(rules) < 2:
        return None
    top, bottom = rules[-2], rules[-1]
    inside = lines[top + 1:bottom]
    scrolled = "↑" in lines[top]
    if not inside or not (inside[0].lstrip().startswith("❯") or scrolled):
        return None
    first = inside[0].lstrip()
    parts = [first[1:] if first.startswith("❯") else first] + inside[1:]
    draft = " ".join(part.strip() for part in parts).strip()
    if scrolled and not draft:
        draft = "(more lines above, scrolled out of view)"
    above = [line for line in lines[:top] if line.strip()][-3:]
    return draft, above, lines[bottom + 1:]


def codex_box(lines):
    for i in range(len(lines) - 1, -1, -1):
        s = lines[i].lstrip()
        if s.startswith("›") and not s[1:].strip()[:1].isdigit():
            j = i + 1
            while j < len(lines) and lines[j].strip():
                j += 1
            draft = " ".join(part.strip() for part in [s[1:]] + lines[i + 1:j]).strip()
            if draft.lower() in CODEX_PLACEHOLDERS:
                draft = ""
            above = [line for line in lines[:i] if line.strip()][-3:]
            return draft, above, above + lines[j:]
    return None


def screen_problem(text, agent):
    lines = [line.rstrip() for line in text.splitlines()]
    while lines and not lines[-1].strip():
        lines.pop()
    box = claude_box(lines) if agent == "claude" else codex_box(lines)
    if box is None:
        tail = "\n".join(lines[-TAIL:]).lower()
        if WORKING in tail:
            return "still working (%r on screen)" % WORKING
        busy = activity(lines[-TAIL:])
        if busy:
            return "still working (%r on screen)" % busy
        if any(sign in tail for sign in PROMPT_SIGNS):
            return "a permission or question prompt is on screen"
        return "no idle agent input box on screen"
    draft, above, footer = box
    if WORKING in "\n".join(footer).lower():
        return "still working (%r on screen)" % WORKING
    busy = activity(above)
    if busy:
        return "still working (%r on screen)" % busy
    if any(sign in "\n".join(footer).lower() for sign in PROMPT_SIGNS):
        return "a permission or question prompt is on screen"
    if draft:
        shown = draft if len(draft) <= 40 else draft[:37] + "..."
        return "text is waiting in its input box: %r" % shown
    return None


def activity(lines):
    for line in lines:
        if ACTIVITY.search(line):
            return line.strip()[:60]
    return None


def cmux_says(state):
    if state == "needsInput":
        return "cmux reports it needs input"
    return "cmux reports it running"


def locate(record, pane, exists, places, caller):
    workspace = record["workspace_id"]
    lead = {record["lead_surface_id"].lower()}
    if caller:
        lead.add(caller.lower())
    if not exists:
        return None, None, "not found: the recorded workspace %s is not open; ask the user" % workspace
    surface = pane["surface_id"]
    if surface.lower() in lead:
        return None, None, "it is the Lead's own surface"
    place = places.get(surface.lower())
    if place is not None:
        session = session_for(workspace, surface)
        problem = identity_problem(pane, session)
        if problem:
            return None, None, "its id matches but %s; ask the user" % problem
        return place, session, None
    matches = []
    for key, other in places.items():
        if not same(other["workspace"], workspace) or key in lead:
            continue
        if not R.UUID.fullmatch(other["id"]):
            continue
        session = session_for(workspace, other["id"])
        if identity_problem(pane, session) is None:
            matches.append((other, session))
    if not matches:
        return None, None, ("not found: its recorded id is not in the recorded workspace (closed, or moved "
                            "to another workspace) and no pane there runs %r in %s; ask the user"
                            % (pane["session_name"], pane["worktree"]))
    if len(matches) > 1:
        return None, None, ("more than one match: its recorded id is gone and %d panes run %r in %s; "
                            "ask the user" % (len(matches), pane["session_name"], pane["worktree"]))
    place, session = matches[0]
    place = dict(place, stale=True)
    return place, session, None


def decide(record, pane, caller):
    try:
        return assess(record, pane, caller)
    except Refused as error:
        return None, None, str(error), []


def screen_of(record, place):
    code, out, err = cmux("read-screen", "--workspace", require_uuid(record["workspace_id"], "workspace"),
                          "--surface", require_uuid(place["id"], "surface"))
    if code != 0:
        raise Refused("its screen could not be read: %s" % (err or out).strip())
    return out


def assess(record, pane, caller):
    exists, places = layout_now(record["workspace_id"])
    place, session, problem = locate(record, pane, exists, places, caller)
    if problem:
        return None, None, problem, []
    screen = screen_of(record, place)
    problem = screen_problem(screen, pane["agent"])
    if problem:
        return place, session, problem, []
    state = session["lifecycle"]
    turn = turn_state(session)
    if turn == "unfinished":
        if state in BUSY:
            return place, session, ("still working: %s and its session record ends mid-turn; both outweigh an "
                                    "idle-looking screen" % cmux_says(state)), []
        return place, session, ("its session record ends mid-turn (interrupted or failed), so it has given no "
                                "final reply; ask the user"), []
    if state not in BUSY:
        return place, session, None, []
    if turn != "finished":
        return place, session, ("%s; the screen looks idle, but there is no session record to settle it, so "
                                "cmux is believed" % cmux_says(state)), []
    time.sleep(RECHECK_SECONDS)
    again = screen_of(record, place)
    if again != screen or screen_problem(again, pane["agent"]):
        return place, session, ("%s and the screen changed within %ds; cmux is believed"
                                % (cmux_says(state), RECHECK_SECONDS)), []
    return place, session, None, [
        "%s, but the screen shows an idle, empty input box with no activity in two reads %ds apart and its "
        "session record ends with a finished reply; believed the screen and the record (cmux missed the end "
        "of the turn)" % (cmux_says(state), RECHECK_SECONDS)]


def turn_state(session):
    path = find_transcript(session)
    if not path:
        return None
    return claude_turn(path) if session.get("agent") == "claude" else codex_turn(path)


def claude_turn(path):
    last = None
    for item in records(path):
        if item.get("isSidechain") or item.get("isMeta"):
            continue
        if item.get("type") == "user":
            last = "unfinished"
        elif item.get("type") == "assistant":
            kinds = {c.get("type") for c in (item.get("message") or {}).get("content") or [] if isinstance(c, dict)}
            if "tool_use" in kinds:
                last = "unfinished"
            elif "text" in kinds:
                last = "finished"
    return last


def codex_turn(path):
    last = None
    for item in records(path):
        if item.get("type") != "event_msg":
            continue
        kind = (item.get("payload") or {}).get("type")
        if kind in ("task_started", "turn_aborted"):
            last = "unfinished"
        elif kind == "task_complete":
            last = "finished"
    return last


def reopen_command(pane, session):
    kept = KEPT_FLAGS[pane["agent"]]
    args = session["arguments"][1:]
    extra = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in kept and i + 1 < len(args):
            extra += [arg, args[i + 1]]
            i += 2
            continue
        if any(arg.startswith(flag + "=") for flag in kept if flag.startswith("--")):
            extra.append(arg)
        i += 1
    if flag_value(extra, NAME_FLAGS) is None and pane["agent"] == "claude":
        extra += ["-n", pane["session_name"]]
    if pane["agent"] == "claude":
        argv = ["claude", "--resume", session["session_id"]] + extra
    else:
        argv = ["codex", "resume", session["session_id"], "-c", "check_for_update_on_startup=false"] + extra
    return "cd -- %s && %s" % (shlex.quote(pane["worktree"]), " ".join(shlex.quote(a) for a in argv))


def find_transcript(session):
    path = session.get("transcript") or ""
    if path and os.path.isfile(path):
        return path
    sid = session.get("session_id") or ""
    if not R.UUID.fullmatch(sid):
        return None
    home = os.path.expanduser("~")
    claude_home = os.environ.get("CLAUDE_CONFIG_DIR") or os.path.join(home, ".claude")
    codex_home = os.environ.get("CODEX_HOME") or os.path.join(home, ".codex")
    if session.get("agent") == "claude":
        found = glob.glob(os.path.join(claude_home, "projects", "*", sid + ".jsonl"))
    else:
        found = glob.glob(os.path.join(codex_home, "sessions", "**", "*%s.jsonl" % sid), recursive=True)
    return found[0] if len(found) == 1 else None


def records(path):
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for line in handle:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                yield item


def claude_final(path):
    last_id, texts = None, []
    for item in records(path):
        if item.get("type") != "assistant" or item.get("isSidechain"):
            continue
        message = item.get("message") or {}
        parts = [c.get("text") for c in message.get("content") or []
                 if isinstance(c, dict) and c.get("type") == "text" and (c.get("text") or "").strip()]
        if not parts:
            continue
        if message.get("id") != last_id or last_id is None:
            last_id, texts = message.get("id"), []
        texts.extend(parts)
    return "\n\n".join(texts).strip() or None


def codex_final(path):
    last = None
    for item in records(path):
        payload = item.get("payload") or {}
        if item.get("type") == "event_msg" and payload.get("type") == "task_complete":
            last = payload.get("last_agent_message") or last
        elif item.get("type") == "response_item" and payload.get("role") == "assistant":
            text = "\n".join(c.get("text") or "" for c in payload.get("content") or []
                             if isinstance(c, dict) and c.get("type") == "output_text").strip()
            last = text or last
    return (last or "").strip() or None


def final_message(record, pane, place, session):
    path = find_transcript(session)
    if path:
        text = claude_final(path) if pane["agent"] == "claude" else codex_final(path)
        if text:
            return text, "session record %s" % path
    code, out, err = cmux("read-screen", "--workspace", require_uuid(record["workspace_id"], "workspace"),
                          "--surface", require_uuid(place["id"], "surface"), "--lines", "200")
    if code == 0 and out.strip():
        return out.rstrip(), "the pane's screen (no final message in a session record)"
    return None, "nothing: no session record and the screen could not be read"


def free_path(path):
    if not os.path.lexists(path):
        return path
    stem, ext = os.path.splitext(path)
    number = 2
    while os.path.lexists("%s-%d%s" % (stem, number, ext)):
        number += 1
    return "%s-%d%s" % (stem, number, ext)


def save_final(record_path, pane, session, text, source):
    name = os.path.basename(record_path)
    stem = name[:-len(".panes.json")] if name.endswith(".panes.json") else os.path.splitext(name)[0]
    folder = os.path.join(os.path.dirname(os.path.abspath(record_path)), stem + ".final")
    os.makedirs(folder, exist_ok=True)
    target = free_path(os.path.join(folder, pane["stream"].replace("/", "-") + ".md"))
    header = ["# Final message: %s" % pane["stream"], "",
              "- branch: %s" % pane["branch"],
              "- worktree: %s" % pane["worktree"],
              "- agent: %s, session %s" % (pane["agent"], session.get("session_id") or "unknown"),
              "- taken from: %s" % source,
              "- saved at: %s" % now(), "", "---", ""]
    with open(target, "w", encoding="utf-8") as handle:
        handle.write("\n".join(header) + text + "\n")
    return target


def surface_gone(workspace, surface):
    for _ in range(CONFIRM_TRIES):
        try:
            _, places = layout_now(workspace)
        except Refused:
            places = {surface.lower(): None}
        if surface.lower() not in places:
            return True
        time.sleep(0.5)
    return False


def own_command(record_path, streams):
    script = os.path.abspath(__file__)
    parts = ["python3", script, "close", "--record", os.path.abspath(record_path)]
    for stream in streams:
        parts += ["--stream", stream]
    return " ".join(shlex.quote(p) for p in parts)


def line(state, stream, surface, reasons):
    print("%-8s %s  %s" % (state, stream, surface or "-"))
    for reason in reasons:
        print("         - %s" % reason)


def wanted_panes(record, streams):
    if not streams:
        return [(p["stream"], p) for p in record["panes"]]
    picked = []
    for stream in dict.fromkeys(streams):
        try:
            picked.append((stream, R.find(record, stream)))
        except R.RecordError:
            picked.append((stream, None))
    return picked


def run_check(record_path, record, streams, caller):
    trouble = 0
    for stream, pane in wanted_panes(record, streams):
        if pane is None:
            trouble += 1
            line("REFUSED", stream, None, ["not in the pane record; this script closes only recorded panes"])
            continue
        if pane["state"] == "closed":
            line("CLOSED", stream, pane["surface_id"], ["closed at %s" % pane.get("closed_at"),
                                                        "reopen: %s" % pane.get("resume", "not recorded")])
            continue
        place, session, problem, believed = decide(record, pane, caller)
        if problem:
            trouble += 1
            line("KEEP", stream, pane["surface_id"], [problem])
            continue
        notes = ["idle, input box empty, session %r in %s" % (pane["session_name"], pane["worktree"])] + believed
        if session["name"] is None:
            notes.append("session name not checked: this %s session carries none; matched by folder"
                         % pane["agent"])
        if place.get("stale"):
            notes.append("recorded id is gone; found by session name and folder as %s" % place["id"])
        if place["tabs"] > 1:
            notes.append("its pane holds %d other tab(s), which stay" % (place["tabs"] - 1))
        notes.append("to close: %s" % own_command(record_path, [stream]))
        line("CLOSE", stream, place["id"], notes)
    return 1 if trouble else 0


def run_close(record_path, record, streams, caller):
    trouble = 0
    closed = 0
    for stream, pane in wanted_panes(record, streams):
        if pane is None:
            trouble += 1
            line("REFUSED", stream, None, ["not in the pane record; this script closes only recorded panes"])
            continue
        if pane["state"] == "closed":
            line("CLOSED", stream, pane["surface_id"], ["already closed at %s" % pane.get("closed_at")])
            continue
        place, session, problem, believed = decide(record, pane, caller)
        if problem:
            trouble += 1
            line("KEEP", stream, pane["surface_id"], [problem])
            continue
        workspace = require_uuid(record["workspace_id"], "workspace")
        surface = require_uuid(place["id"], "surface")
        text, source = final_message(record, pane, place, session)
        if text is None:
            trouble += 1
            line("KEEP", stream, surface, ["its final message could not be saved: %s" % source])
            continue
        saved = save_final(record_path, pane, session, text, source)
        resume = reopen_command(pane, session)
        code, out, err = cmux("close-surface", "--workspace", workspace, "--surface", surface, "--force")
        if code != 0:
            trouble += 1
            line("FAILED", stream, surface, [
                "cmux refused the close: %s" % (err or out).strip(),
                "final message saved to %s" % saved,
                "the record still has it open; give the user this command to run: "
                "cmux close-surface --workspace %s --surface %s --force" % (workspace, surface)])
            continue
        if not surface_gone(workspace, surface):
            trouble += 1
            line("FAILED", stream, surface, ["cmux said %s but the surface is still there" % out.strip(),
                                             "final message saved to %s" % saved,
                                             "the record still has it open"])
            continue
        pane["surface_id"] = surface
        R.mark_closed(record, stream, closed_at=now(), resume=resume, final_message=saved)
        R.save(record_path, record)
        closed += 1
        notes = believed + ["final message: %s" % saved, "reopen: %s" % resume]
        if place.get("stale"):
            notes.append("recorded id was gone; closed the one pane matching its name and folder")
        line("CLOSED", stream, surface, notes)
    if closed:
        trouble += rebalance(record_path)
    return 1 if trouble else 0


def rebalance(record_path):
    layout = os.path.join(os.path.dirname(os.path.abspath(__file__)), "layout.py")
    if not os.path.isfile(layout):
        print("rebalance: skipped, layout.py is not beside this script")
        return 0
    try:
        proc = subprocess.run([sys.executable, layout, "rebalance", "--record", os.path.abspath(record_path)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, stdin=subprocess.DEVNULL,
                              timeout=120)
    except subprocess.TimeoutExpired:
        print("REBALANCE failed: layout.py rebalance timed out; the closes stand")
        return 1
    if proc.returncode != 0:
        said = (proc.stderr or proc.stdout).decode("utf-8", "replace").strip().splitlines()
        print("REBALANCE failed (exit %d): %s; the closes stand"
              % (proc.returncode, said[-1] if said else "no output"))
        return 1
    print("rebalance: done")
    return 0


def main(argv=None):
    parser = argparse.ArgumentParser(prog="close_panes.py", usage=USAGE)
    parser.add_argument("action", choices=("check", "close"))
    parser.add_argument("--record", required=True)
    parser.add_argument("--stream", action="append", default=[])
    args = parser.parse_args(argv)
    if args.action == "close" and not args.stream:
        print("close_panes: close needs at least one --stream", file=sys.stderr)
        return 2
    try:
        record = R.load(args.record)
    except R.RecordError as error:
        print("close_panes: %s" % error, file=sys.stderr)
        return 2
    caller = os.environ.get("CMUX_SURFACE_ID", "")
    try:
        if args.action == "check":
            return run_check(args.record, record, args.stream, caller)
        return run_close(args.record, record, args.stream, caller)
    except Refused as error:
        print("close_panes: %s" % error, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
