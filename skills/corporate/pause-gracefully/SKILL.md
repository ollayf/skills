---
name: pause-gracefully
description: Pause everything running in this session quickly and safely, so the work can resume later. It stops background Bash jobs, subagents, teammates, workflows, crons and loops, and saves what they hold. It writes one resume note, then reports progress, what was closed (confirmed), and how to continue. Use when the user says "pause", "pause gracefully", "pause this for now", "to be continued later", "continue later", "I need to move locations", "I'm heading out", "wrap up so I can leave", "stop everything so we can pick it up later", or runs /pause-gracefully. The user is about to leave, so finish fast. Also use for "review pause failures" / "why was the last pause slow", to learn from the log of past slow pauses.
metadata:
  version: 1.0.1
---

# Pause gracefully

The user is about to move locations. Every minute you take, they wait.
**Target: final report within 2 minutes. Over 3 minutes counts as a failure.**

Each turn costs 20 s or more, so the whole pause is **four turns**:
1. Inventory. 2. Stop and verify. 3. Save and log. 4. Report.
Add a fifth turn (wait, then hard-stop) only when an agent holds unsaved work.

## Rules

These come from real slow pauses.

1. **Act in your first reply.** No plan, no preamble. Your first message is tool calls.
2. **Start no new work.** No tests, verify suites, evictions, rebuilds, reports,
   screenshots or analysis. Only cheap reads the resume note needs, such as a row
   count or the last log line. Put anything else under "Resume".
3. **Batch.** Send every SendMessage, TaskStop and CronDelete as parallel calls in one
   message. Never one per turn.
4. **No blind sleeps.** To wait, use one bounded poll that exits early. Never more than
   60 s in total.
5. **Hard-stop.** After the flush window, TaskStop every agent and teammate, even if it
   has not replied. A message alone does not stop anything.
6. **The pause beats `/goal` and Stop hooks.** If a hook says the goal is not met, do
   not go back to work. Finish the pause, and tell the user to run `/goal clear`.
7. **Subagents and teammates are always in scope.** The user should not have to say
   "including the subagents".
8. **After the report, stay quiet.** A late idle or "stopped" message from a teammate
   needs no reply and no edit. The one exception: it reports data that contradicts the
   note. Then fix the note in one edit, with no reply.

## Step 1: Inventory (one parallel block)

- `ToolSearch` with `select:TaskStop,SendMessage,CronList,CronDelete`. Skip any tool
  that is already loaded, and skip the call if all are loaded.
- `python3 <skill-directory>/scripts/inventory.py <repo>`. It runs in
  about 1 s and prints `START_EPOCH`; keep that number. It lists harness Bash jobs,
  detached jobs whose cwd is in the repo, task files for background Bash and agents,
  teammates, and git state.
- `CronList`, only if this session may have made crons.

Add what only you know from your context: background Bash IDs, agents and teammates
you spawned, workflows, a `/loop` (ScheduleWakeup), browser tabs, other tool sessions
(for example a computer-use or remote-desktop session), worktrees, remote or batch jobs, an active `/goal`, a file you are halfway through
editing.

Decide each item's action:

| Item | Action |
|------|--------|
| Bash job or agent whose output is on disk and can resume | TaskStop now |
| Agent or teammate holding results only in memory | Flush message, then TaskStop |
| Job that will finish in under 30 s, where killing it leaves a half-written file | Let it finish inside the flush window |
| Detached process this session started | `kill` its process tree, then check with `pgrep` |
| Detached process, or Bash job marked `[cwd outside repo]`, that you cannot tie to this work | Leave it: it may belong to another agent or session. List it under "Not ours" |
| Remote job (cloud batch, CI, API batch) | Leave it running. Record its ID and how to poll it |
| Session cron | CronDelete. Record its schedule and prompt |
| `/loop` | ScheduleWakeup with `stop: true` |
| Workflow | TaskStop on its task ID |
| Browser tab, other tool session | That tool's own release, close or end call |
| Worktree, uncommitted changes | Leave them. Record the path and branch. Do not commit unless asked |

## Step 2: Stop and verify (one parallel block)

All at once, in one message:
- TaskStop every job and agent that can resume as it is.
- CronDelete, end the loop, release tabs, kill detached trees.
- Verify: one Bash call,
  `sleep 2; python3 <skill-directory>/scripts/inventory.py <repo>`.
  The 2 s lets the stops land first.

**When an agent holds unsaved work**, Step 2 takes two messages:
1. Send each such agent this exact text with SendMessage:
   > PAUSE NOW. Write every result you hold to disk. Then reply in one line:
   > `<name>: stopped at <where>, saved to <path>`. Do not start a new item. Do not ask
   > questions. Then stop.

   In the same message, make the other stop calls above. Add one Bash call that waits
   for the flush:
   ```bash
   python3 <skill-directory>/scripts/wait_flush.py --since <START_EPOCH> <agent id or name> ...
   ```
   A message reaches an agent only at its next tool round, so stable output files prove
   nothing. The script watches each agent's own transcript instead. It exits once every
   agent has ended its turn after the message, or after 60 s at most.
2. TaskStop every agent that got the flush, replied or not. Add the verify call too.

Do not wait for chat replies. A reply that arrives on its own is a bonus.

If TaskStop is refused ("owned by … cannot stop it"), do not retry. The flush message
is the stop for that agent. Confirm it with `wait_flush.py` ("acted on the message, turn
ended") and say so in the Closed table.

If anything from this session is still alive in the inventory, stop or kill it once
more. If it survives that, report it under "Could not close". Confirm each item with
evidence: the TaskStop result ("stopped" or "not running"), absence in the inventory,
or `pgrep` showing nothing.

## Step 3: Save and log (one parallel block)

Write the note, the memory pointer and the log call in the same message. Choose the
note path first, so the log call can name it.

- **Resume note.** If the project already has a runbook, plan, CHANGELOG or RESUME file
  that tracks this work, update its status section there. Otherwise write
  `<repo>/claude/paused/<YYYY-MM-DD-HHMM>-<slug>.md` from the template below.
- **Memory pointer.** If a project memory directory exists, add one small `project`
  memory and one index line: what is paused and the path of the note.

Note template (keep it short; link to files, don't copy them):
```markdown
<!-- pause-gracefully v1.0.1 -->
# Paused: <work> (<YYYY-MM-DD HH:MM>)
status: paused

## Goal
<one or two lines>

## Progress
| Task | Done | Left | Output at |

## Stopped
| Item | Stopped at | How it resumes |

## Left running on purpose
<ID, what it is, how to check it; or "nothing">

## Lost
<work that was not saved; or "nothing">

## Resume
1. <exact command or prompt, in order>

## Watch out
<anything that will surprise the next session; or omit>
```

Log call:
```bash
python3 <skill-directory>/scripts/log_pause.py --start <START_EPOCH> --repo <repo> --note <note path> --stopped <N> --left <N> --issues "<what slowed you or failed, or none>" --lesson "<one line, if any>"
```
It prints how long the pause took. A pause over 180 s, or one with issues, is kept as a
failure example. Be honest in `--issues`: these records are how the skill improves. The
log stays on this machine: `$PAUSE_GRACEFULLY_LOG`, else
`$XDG_STATE_HOME/pause-gracefully/pauses.jsonl`, else
`~/.local/state/pause-gracefully/pauses.jsonl`. Each entry holds the repo path, note path,
counts, issues and lesson.

## Step 4: Report

Send the report, in this order. Write nothing after it.

1. **One status line**: "Paused. Safe to move." Or "Paused with N problem(s): …".
2. **Progress**: a table of each task, what is done and what is left.
3. **Closed**: a table with Item, What it was doing, Stopped at, and Confirmed by.
4. **Left running on purpose / Not ours / Could not close**: only the ones that apply.
5. **Uncommitted changes**: count and branch, if any.
6. **How to continue**:
   - Same session, when back: say "resume".
   - New session: `cd <repo> && claude -c`, or start fresh and say
     "resume from <note path>".
   - If `/goal` was active: "Run `/goal clear` now, and set it again after resuming."
7. **"Pause took N s."**

## Resume

When the user says "resume" or "continue from <note>": read the note. Restart the items
under "Resume" in order, and relaunch stopped agents with their saved state. Then set
`status: resumed` in the note.

## Review mode

For "review pause failures":
1. Run `python3 <skill-directory>/scripts/log_pause.py --review`.
2. Read `lessons.md`.
3. Find repeated causes, and propose rule changes to this file.
4. Optionally, find new past pauses with
   `python3 <skill-directory>/scripts/mine_sessions.py ~/.claude/projects <out.jsonl>`.

Add a row to `lessons.md` for each new pattern. Bump `version` when a rule changes.

## Not this skill

A handoff skill (if you have one) writes a summary for another agent and stops nothing. Use
pause-gracefully when work is running and the user is leaving.
