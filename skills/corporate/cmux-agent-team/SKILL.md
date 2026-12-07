---
name: cmux-agent-team
description: "Run several features or experiments at once as a team of agent sessions in cmux, each in its own git worktree and branch, visible side by side as split panes. Use when the user asks to do several things in parallel or concurrently, in separate worktrees, with cmux tabs or panes, with one agent per stream or task, with a manager agent per stream, or to plan in one model and run in another. Covers agreeing the plan, creating and sharing worktrees, writing each manager's brief, launching the sessions, watching them and cleaning up."
metadata:
  version: 1.4.0
---

# cmux agent team

You are the lead: you agree the plan, prepare one worktree and brief per stream, launch one
manager per stream, and watch. The managers do the work.

This skill holds only the team decisions. For the commands, use:

- `cmux-workspace` (and its `references/commands.md`): caller anchors, no focus stealing,
  `--command` at spawn, `--focus false`, `cmux agent message`, `read-screen`.
- `cmux` (and its `references/panes-surfaces.md`): `new-split`, `split-off`, `move-surface`,
  `close-workspace`.

`cmux` and `cmux-workspace` are required; `/cmux-agent-team setup` installs audited copies
of them, and setup itself requires the `security-scan-skill` skill in a folder beside this
one (see "Setup"). These are optional, and used when present:

- A planning-interview skill (such as `mattpocock-skills:grilling`) to settle the plan.
  Without one, interview the user yourself: one question at a time, each with your
  recommended answer, until every decision in Principle 1 is made.
- A pre-commit review (such as `check-commit`) before any commit. Without one, read the
  whole staged diff yourself, run the project's tests, and check for secrets, stray
  intermediate files and unrelated changes before committing.
- The user's own Git rules for branch names, rebasing and merging, wherever they keep them.
  Without any, name branches `<type>/<short-name>` and never land anything yourself.

## Principles

1. **Settle everything before launch.** A manager runs unattended and cannot ask. Split the
   request into streams that do not edit the same files. Look facts up yourself (background
   subagents for slow lookups); put only decisions to the user. Write the answers into a
   dated decision record in the repository so every branch carries them.
2. **One stream, one branch, one worktree,** all from the same base commit, at the
   project's worktree location or `.claude/worktrees/<stream>` (confirm it is ignored).
   When you create them, write the base branch and each stream's branch and worktree path
   to `agents-workspace/team-<YYYY-MM-DD>-<short name>.txt` in the main checkout. Clearing
   up names branches from that file only, never from memory or from `git branch`. Beside
   it, start the Pane record `team-<YYYY-MM-DD>-<short name>.panes.json` with `layout.py
   init` from your own terminal; every pane the team opens is recorded there by its cmux
   UUID, never by a short ref, which renumbers.
3. **Share ignored state, do not copy it.** A new worktree has no `.env`, data or caches.
   Link `.env` from the main checkout, and point every worktree at one data folder by
   absolute path (a `<APP>_DATA_DIR` setting with the old default). Any shared code change
   is the identical first commit on every branch. Local-only ignores go in
   `.git/info/exclude`; confirm `agents-workspace/` is ignored, there or in `.gitignore`.
   Run the fast tests in each worktree before launching.
4. **The brief is the whole context.** `agents-workspace/brief.md` in the worktree, never
   committed, with: who and where (absolute path, run unattended, note what needs the user
   and carry on); what to read first; the question in the user's words; what is settled,
   with numbers (models, data, sample sizes, thresholds, budget and how spend is tracked);
   numbered work steps; the rules (commit only if the user approved it for this stream;
   stay in the worktree and only add to the shared data; no secrets; honest numbers); and
   the finish (deliverable, then a final message with verdict, link, spend, what the user
   must do, and the commit count).
5. **All sessions visible at one glance, yours read best.** Managers open as split panes
   in your own workspace: not new workspaces, and not tabs behind your tab. You stay
   top-left with half the width, and the full height until a Manager has to go under you;
   then the top half, never less. Up to 4 panes across come before a third row, on any
   window: Managers fill the right half in quarter-width columns 2 high, then go under
   you, and only the 7th and 8th make a third row. Open each with `layout.py open`; see
   "Layout".
6. **Watch, do not type; close what is done.** Read panes to check progress; message
   managers with `cmux agent message`. Report a table of stream, pane, branch, worktree,
   status and anything waiting on the user. Close a manager's pane yourself as soon as it
   is Absolutely done, without waiting for landing, and never ask the user to close panes.
   A pane stays open only while its stream waits on something the user must answer there.
   See "Closing panes" below.
7. **Leave landing to the user, then clear up without asking.** Each stream ends on its own
   branch; do not land it on `main`. Once a stream's branch is merged into the base branch
   and nothing in that stream still waits on the user, close its pane if still open, then
   remove its worktree and delete its branch. Panes always go before worktrees. This needs
   no question. See "Clearing up" below.

## Closing panes

```bash
python3 <this skill>/scripts/close_panes.py check --record <pane record> [--stream <s> ...]
python3 <this skill>/scripts/close_panes.py close --record <pane record> --stream <s> ...
```

The Pane record is `agents-workspace/team-<date>-<short name>.panes.json` in the main
checkout. Close team panes only this way: no hand-typed `close-surface`, and nothing typed
into a manager's pane to make it exit.

- `check` changes nothing. `CLOSE`: run the `to close:` command it prints. `KEEP`: leave
  the pane and give the reason in the status table; put the reasons that end in "ask the
  user" to the user. `CLOSED`: closed before, with its reopen command. `REFUSED`: not a
  recorded pane, never closed by the script.
- Idle means the screen shows an empty input box and no activity line, and the session
  record does not end mid-turn. cmux's own state can miss the end of a turn: when cmux
  still says running or needs input but the screen is idle, the script believes the screen
  only if the session record ends with a finished reply and a second read agrees, and the
  `CLOSE` line says so.
- `close` checks again at that moment, saves the final message and the reopen command, then
  closes and rebalances. Pass the saved file and the reopen command on in the status table.
- If Claude Code's permission check blocks the command, or a line says `FAILED`, give the
  user the exact command to run with `!` and name the panes still open.
- To reopen a closed manager, run its recorded command in a new pane. Once its worktree is
  gone, `claude --resume <session id>` (or `codex resume <session id>`) from any folder
  still shows the history.

## Clearing up

Do this after each landing, and whenever the user says the streams are merged. It needs no
question to the user unless the script prints `ASK` or `PARTLY`.

```bash
python3 <this skill>/scripts/cleanup.py --repo <main checkout> --base <base branch> --panes <pane record> <stream branch> ...
python3 <this skill>/scripts/cleanup.py --repo <main checkout> --base <base branch> --panes <pane record> --apply <stream branch> ...
```

Always pass the team's Pane record with `--panes`; leave it out only for a team that
opened no panes. A stream whose pane is still recorded as open is an `ASK`: close the pane
first (see "Closing panes"), then run the plan again.

1. **Name the streams.** Take the branch names from the team file
   (`agents-workspace/team-<date>-<short name>.txt`), spelt exactly, and no other branch.
   No team file: ask the user which branches are the team's. Leave out a stream whose
   manager is still working, and one that still has an open decision for the user.
2. **Plan first.** The first command changes nothing. Read every line it prints. Under a
   `CLEAR` line, each `deleted with the worktree, <kind> (<count>):` line names one kind of
   ignored path and the paths of that kind. When a stream's result was written into one (`dist/`, `build/`,
   `target/`, `coverage/`), copy it out first; when the user wants a stream's editor or
   agent settings kept, copy those out too.
3. **Apply.** The second command clears what the plan marked `CLEAR`.
4. **Report** by the line printed for each stream:
   - `CLEARED`: the branch is gone, and so is its worktree unless a line under it says a
     worktree was left in place. Say so in the status table, with the folder its
     `agents-workspace/` was moved to; do not ask.
   - `ASK`: nothing of that stream was touched, and the reason is printed. Put only these
     to the user, each with its reason.
   - `PARTLY`: something was changed but the stream is not fully cleared. Say exactly what
     the lines say.
   - `ABSENT`: there is no local branch of that name. It was cleared before, or the name is
     wrong: check it against the team file.

What the script does, so you can explain a line:

- **What is kept and what goes.** Each `agents-workspace/` folder (briefs, reports, trial
  data) is moved to `<main checkout>/agents-workspace/cleared/<stream>/` before the
  worktree goes. These wholly ignored paths are deleted with the worktree, and the plan
  names each one by kind:
  - dependency folders and virtual environments: `node_modules`, `.venv`, `venv`, `.tox`;
  - build and test output: `dist`, `build`, `target`, `coverage`;
  - editor settings: `.idea`, `.vscode`;
  - tool caches: `__pycache__`, `.pytest_cache`, `.mypy_cache`, `.ruff_cache`, `.cache`,
    `.next`, `.turbo`, `.parcel-cache`, `.gradle`, `*.egg-info`, `*.pyc`, `*.pyo`,
    `.DS_Store`, `.coverage`;
  - the local agent settings file `.claude/settings.local.json`;
  - links (only the link; what it points to stays);
  - an ignored folder holding only the kinds above, named by what it holds.

  Any other ignored file is an `ASK`, and so is an ignored file inside a tracked folder,
  whatever the folder is called.
  A commit the stream dropped and then redid differently is named in a note: pass the
  note on.
- **It asks** when the stream's pane is still recorded as open, when commits are not in
  the base branch (a squash merge looks like this too), when the local base is behind its
  remote copy, when a commit was dropped from the branch and is in no branch, when the
  worktree has uncommitted, untracked or hidden
  changes or an operation in progress, when the worktree is locked, detached, partly
  unreadable or holds another worktree, when a cache folder holds a Git repository, when
  nothing was ever committed on the branch, and when a name is not spelt exactly like a
  branch.
- **It never forces.** A worktree goes with a plain `git worktree remove`, a branch is
  deleted only at the commit the script checked, and a remote copy of a branch is left in
  place and named so you can pass that on.

After the user decides on an `ASK` for a named stream, do what they decided for that stream
only. To remove it by hand: move every `agents-workspace/` folder in it to the same
`cleared/` folder first, then a plain `git worktree remove <path>`, then
`git branch -D <branch>`. Add `--force` to the removal only when the user has said to
discard the files Git names.

## Manager model and effort

Decide each manager's agent, model and effort in the plan, and name any choice that
differs from the default along with why.

- **Default:** Claude Code, latest Opus, high effort:
  `claude --model opus --effort high --permission-mode auto -n <stream> "<prompt>"`.
- **Codex,** only when the user or the plan picks it: latest Sol, xhigh effort, unattended:
  `codex -m <model> -c model_reasoning_effort=xhigh -s workspace-write -a never --add-dir
  <shared data folder> -c sandbox_workspace_write.network_access=true "<prompt>"`.
  Drop `--add-dir` when there is no shared data folder, and the network setting when the
  stream needs no network.
  - Take the model from `codex debug models`, the live list for this login, never from
    `~/.codex/config.toml`: the highest-numbered `*-sol` slug, or, when none is listed,
    the first model with `"visibility":"list"`. Sol needs a paid ChatGPT plan; a free
    login gets a list without it, and asking for Sol anyway fails with "not supported when
    using Codex with a ChatGPT account". Say in the plan when Sol was unavailable.
  - Before launching, check the choice with a one-line `codex exec -m <model>` call.
- You may pick another model or effort for a stream when its work calls for it.
- Models the user names override all of this ("plan in Fable, run with Opus 5.5 as the
  manager": plan here, launch managers on Opus 5.5).

The prompt is always: `Read agents-workspace/brief.md in this worktree and carry it out
from start to finish.`

Launch each manager through `layout.py open` with one of the commands above as
`--command`; it starts the command at spawn, in the stream's worktree. cmux types that
command into the new shell, which drops everything past 1,022 bytes and leaves a
half-typed line, so `open` refuses one over 1,000 bytes. A long task goes in a file (the
brief), and the launch prompt only points at it.

## Layout

```bash
L="python3 <this skill>/scripts/layout.py"
$L init --record <main checkout>/agents-workspace/team-<date>-<short name>.panes.json --team <short name>
$L plan --managers <n>
$L open --record <record> --stream <s> --branch <b> --worktree <path> --agent <claude|codex> --command "<launch command>"
$L rebalance --record <record>
```

Run every command from your own terminal, so it acts on your workspace only. `plan`
changes nothing: show its picture to the user with the launch plan. Open the managers one
at a time; each one is one split, never takes focus, and is recorded before it is resized.
After a pane closes, `rebalance` (the close script runs it for you) moves a Manager out from
under you only when that gives you your full height back, otherwise it evens the panes out.
Running it twice changes nothing.

| Managers | Where the new pane goes |
|---|---|
| 1–2 | the right half: one pane, then two rows |
| 3 | beside M2, a quarter wide |
| 4 | beside M1, a quarter wide |
| 5–6 | under you: one half-width pane, then two quarter panes |
| 7 | under M3: the right half becomes 3 rows, M2 spanning two of them |
| 8 | under M2: 3 rows of 2 |

Report what the lines say:

- `OVER CAPACITY`: first close every Manager that is Absolutely done. If the team is still
  over, the extra Manager is a hidden tab in the last Manager pane: name it in the status
  table.
- `CONSTRAINED`: your workspace holds panes the team did not open. The team builds inside
  your own pane and never moves, resizes or closes them; tell the user.
- `MISSING`: a recorded pane is gone from the workspace; it is left out.
- `NO SIZE`: the workspace has never been shown, so a `--min-quarter` could not be
  checked; the columns are used anyway. Pass `--cols` to check it.
- `STOPPED` or `ERROR`: cmux refused a step, or the record names another workspace. Report
  it; never focus a pane or workspace to get round it.

`--min-quarter <columns>` sets a minimum quarter width; default 0. On a window where a
quarter is narrower, the right half stays one column wide: 3 goes under you, 4 makes a
third row, and more open as tabs.

## Setup (`/cmux-agent-team setup`)

Installs audited, pinned local copies of the cmux skills this one depends on, `cmux` and
`cmux-workspace` from manaflow-ai/cmux on github.com. Of this skill's own scripts, only
`setup.py status` and `fetch` use the network (a Git fetch from there); the audit's scan
looks packages up online unless run with `--offline`, and the agent sessions you launch use
the network as their agents do. The pins (commit, folder tree hash, last audit and the local
changes the audit requires) are in `deps.json`. Run the helper with
`TMPDIR=<stage>/tmp python3 -I <this skill>/scripts/setup.py`, with `<stage>` a folder
in the scratchpad or `agents-workspace/`, never in a skills folder. Create `<stage>/tmp`
first; Python silently falls back to the system temp folder when it is missing.

1. **Status:** `setup.py status [--skills-dir <dir>]` shows, per dependency, whether it is
   installed at the pin and whether upstream changed since. Default folder: the global
   skills folder `~/.agents/skills`.
2. **Fetch:** `setup.py fetch <name> --out <stage>/<name>` downloads the pinned commit and
   refuses if the folder's tree hash differs from the pin. Use `--latest` only when status
   shows an upstream change and the user wants it.
3. **Audit:** this step needs the `security-scan-skill` skill, in a folder beside this one;
   setup cannot be done without it. Follow its workflow on `<stage>/<name>`; it owns the
   rules and this skill keeps no copy of them. `setup.py scan <stage>/<name> --name <name>`
   runs its script (`scripts/scan.py` in the `security-scan-skill` folder) with the pin as
   source and version, and returns its exit code: 0 nothing at medium or above, 1
   findings, 2 failed. It passes `--clearances <file>` on only when you give it one;
   otherwise the scanner finds its own Clearances file, or uses none. If the script is
   missing, setup stops; nothing is installed unscanned. Each scan writes a scan record,
   `<stage>/<name>.scan.json` beside the folder, holding the folder's content digest, the
   scanner's exit code and the report path (`<stage>/<name>.scan-report.json` unless
   `--json-out` names another). Then have a fresh subagent read every staged file as that
   skill describes, and give its verdict. Then apply `local_changes` from `deps.json` to
   the staged copy (removing a section means from its heading to the next heading of the
   same level), and run `setup.py scan` on it again, so the record matches what is
   installed. A finding on content the installed copy already has was accepted before
   only if it is recorded as a Clearance; for `--latest`, diff against the installed copy
   and audit the diff as well. Anything that runs code, reaches the network or steers the
   agent and is not cleared is the user's call: report it with file and line, and stop
   before installing. Links to other cmux skills (`../cmux-browser` and similar) are not
   dependencies; leave them.
4. **Install:** `setup.py install <name> --from <stage>/<name> --to <skills dir> --commit
   <sha> --tree <hash> --audit "<date>: <result>"`. It refuses unless the folder's scan
   record matches its current content and the scan finished (exit 0 or 1); `--audit`
   carries your verdict, which the scan cannot give. It adds `metadata.version` and writes
   `UPSTREAM.md` with the scanner result and the audit. It refuses to overwrite an
   existing copy unless `--replace` is passed, which you use only after reviewing the
   difference. If your skills folder is kept in Git, install into it the way its project
   says changes are made, and commit the new `deps.json` pin with it.
5. **Report:** rerun `status` to confirm, then give per dependency the commit, the tree
   hash, the audit verdict with any flags you accepted and why, and where it was installed.
