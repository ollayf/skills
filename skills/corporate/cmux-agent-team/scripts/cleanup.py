from __future__ import annotations

import argparse
import os
import subprocess
import sys

sys.dont_write_bytecode = True
import pane_record

USAGE = """Clear the worktrees and branches of streams that have landed.

  cleanup.py --repo <main checkout> --base <branch> [--panes <pane record>] [--apply]
             <stream branch> ...

Without --apply it only prints the plan and changes nothing. Name every stream branch this
team created, spelt exactly, and no other branch. A stream is cleared only when all of
these hold:
  - its branch points at a commit that is in the base branch, and no commit was dropped
  - its worktree has no uncommitted, untracked or hidden (skip-worktree, assume-unchanged)
    changes, no operation in progress, is not locked and holds no other worktree
  - every ignored path in it is a symlink, a known cache, or an agents-workspace folder
  - it is not the base branch, not in the main checkout, and in one worktree at most
  - with --panes, no pane of the stream is recorded as still open (close panes first)
Anything else is printed as ASK with the reason and left untouched.

Each agents-workspace folder is moved to <main checkout>/agents-workspace/cleared/<stream>/
before its worktree goes. These ignored paths go with the worktree, and the plan names each
one by kind: dependency folders and virtual environments (node_modules, .venv, venv, .tox),
build and test output (dist, build, target, coverage), editor settings (.idea, .vscode),
tool caches (__pycache__, .pytest_cache, .cache, .next, .gradle, *.egg-info, *.pyc,
.DS_Store and similar), the local agent settings file .claude/settings.local.json, and
links (only the link). Any other ignored path is an ASK.
A worktree goes with `git worktree remove`, never forced. A branch is deleted only at the
exact commit the script checked. Remote copies of a branch are left in place and named.

Lines printed: CLEAR (plan), CLEARED, ASK, ABSENT (no local branch of that name),
PARTLY (something was changed but the stream is not fully cleared; the lines say what).
Exit codes: 0 nothing to ask about, 1 at least one ASK or PARTLY, 2 bad arguments or not
a Git checkout."""

KEEP = "agents-workspace"
DEPENDENCY_FOLDERS = {"node_modules", ".venv", "venv", ".tox"}
BUILD_FOLDERS = {"dist", "build", "target", "coverage"}
EDITOR_FOLDERS = {".idea", ".vscode"}
TOOL_CACHE_FOLDERS = {
    "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", ".next", ".turbo",
    ".parcel-cache", ".gradle",
}
CACHE_FOLDERS = DEPENDENCY_FOLDERS | BUILD_FOLDERS | EDITOR_FOLDERS | TOOL_CACHE_FOLDERS
KINDS = (
    ("dependencies", "dependencies or virtual environments"),
    ("build", "build or test output"),
    ("editor", "editor settings"),
    ("tool", "tool caches"),
    ("agent", "local agent settings (.claude/settings.local.json)"),
    ("link", "links (only the link; what it points to stays)"),
    ("mixed", "folders holding only the kinds above"),
)
CACHE_FOLDER_ENDINGS = (".egg-info",)
CACHE_FILES = {".DS_Store", ".coverage"}
CACHE_FILE_ENDINGS = (".pyc", ".pyo")
AGENT_SETTINGS = (".claude", "settings.local.json")
MADE_HERE = ("commit", "cherry-pick", "revert", "am")
REPLACED_ON_PURPOSE = ("commit (amend)", "rebase", "pull")
REPOSITORY_DEPTH = 4
IN_PROGRESS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD",
               "REVERT_HEAD", "BISECT_START")
SHOWN = 6


def git(repo, *args):
    return subprocess.run(["git", "--no-optional-locks", "-C", repo] + list(args),
                          stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          stdin=subprocess.DEVNULL)


def text(proc):
    return proc.stdout.decode("utf-8", "replace")


def error_text(proc):
    lines = [line.strip() for line in proc.stderr.decode("utf-8", "replace").splitlines()
             if line.strip() and not line.lstrip().startswith("hint:")]
    return " ".join(lines) or "git exited with %d" % proc.returncode


def worktrees(repo):
    found = []
    current = None
    for line in text(git(repo, "worktree", "list", "--porcelain")).splitlines():
        if line.startswith("worktree "):
            current = {"path": line[len("worktree "):], "branch": None, "head": None,
                       "detached": False, "locked": False, "bare": False, "main": not found}
            found.append(current)
        elif current is None:
            continue
        elif line.startswith("HEAD "):
            current["head"] = line[len("HEAD "):]
        elif line.startswith("branch refs/heads/"):
            current["branch"] = line[len("branch refs/heads/"):]
        elif line == "detached":
            current["detached"] = True
        elif line == "bare":
            current["bare"] = True
        elif line.startswith("locked"):
            current["locked"] = True
    return found


def local_branches(repo):
    proc = git(repo, "for-each-ref", "--format=%(refname)", "refs/heads")
    return [name[len("refs/heads/"):] for name in text(proc).splitlines() if name]


def remote_refs(repo, branch):
    proc = git(repo, "for-each-ref", "--format=%(refname)", "refs/remotes")
    found = []
    for name in text(proc).splitlines():
        parts = name[len("refs/remotes/"):].split("/", 1)
        if len(parts) == 2 and parts[1] == branch:
            found.append(name[len("refs/remotes/"):])
    return found


def resolve(repo, ref):
    proc = git(repo, "rev-parse", "--verify", "-q", ref + "^{commit}")
    return text(proc).strip() if proc.returncode == 0 else None


def is_ancestor(repo, older, newer):
    return git(repo, "merge-base", "--is-ancestor", older, newer).returncode == 0


def in_base(repo, sha, base_sha):
    if resolve(repo, sha) is None:
        return True
    if is_ancestor(repo, sha, base_sha):
        return True
    lines = [line for line in text(git(repo, "cherry", base_sha, sha)).splitlines() if line]
    return bool(lines) and all(line.startswith("- ") for line in lines)


def branch_log(repo, branch):
    proc = git(repo, "reflog", "show", "--format=%H%x09%gs", "refs/heads/" + branch)
    entries = [line.split("\t", 1) for line in text(proc).splitlines() if "\t" in line]
    entries.reverse()
    return entries


def changed_paths(repo, older, newer):
    proc = git(repo, "diff", "--name-only", "-z", older, newer)
    return {name for name in text(proc).split("\0") if name}


def paths_of(repo, sha):
    proc = git(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "-z", "--root", sha)
    return {name for name in text(proc).split("\0") if name}


def resolve_tree(repo, sha):
    proc = git(repo, "rev-parse", "--verify", "-q", sha + "^{tree}")
    return text(proc).strip() if proc.returncode == 0 else None


def held_elsewhere(repo, sha):
    proc = git(repo, "for-each-ref", "--contains", sha, "--format=%(refname)",
               "refs/heads", "refs/remotes", "refs/tags")
    return bool(text(proc).strip())


def redone(repo, dropped, target, later):
    tree = resolve_tree(repo, dropped)
    if tree is not None and any(resolve_tree(repo, sha) == tree for sha, _ in later):
        return "same"
    gone = changed_paths(repo, target, dropped)
    if not gone:
        return "same"
    again = set()
    for sha, message in later:
        if message.startswith(MADE_HERE):
            again |= paths_of(repo, sha)
    return "differently" if gone <= again else None


def dropped_commits(repo, branch, base_sha):
    entries = branch_log(repo, branch)
    lost, reworked = [], []
    for index, (sha, message) in enumerate(entries):
        if not index or message.startswith(REPLACED_ON_PURPOSE):
            continue
        before = entries[index - 1][0]
        if before == sha or before in lost or before in reworked:
            continue
        if resolve(repo, before) is None or resolve(repo, sha) is None:
            continue
        if is_ancestor(repo, before, sha) or in_base(repo, before, base_sha):
            continue
        if held_elsewhere(repo, before):
            continue
        outcome = redone(repo, before, sha, entries[index:])
        if outcome is None:
            lost.append(before)
        elif outcome == "differently":
            reworked.append(before)
    return entries, lost, reworked


def git_dir(path):
    proc = git(path, "rev-parse", "--absolute-git-dir")
    return text(proc).strip() if proc.returncode == 0 else None


def read_first_line(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            return handle.readline().strip()
    except OSError:
        return ""


def left_branch(tree, branch, branches):
    folder = git_dir(tree["path"])
    if folder is None:
        return False
    for name in ("rebase-merge/head-name", "rebase-apply/head-name"):
        if read_first_line(os.path.join(folder, name)) == "refs/heads/" + branch:
            return True
    if read_first_line(os.path.join(folder, "BISECT_START")) == branch:
        return True
    proc = git(tree["path"], "reflog", "show", "--format=%gs", "HEAD")
    for message in text(proc).splitlines():
        if message.startswith("checkout: moving from "):
            origin = message[len("checkout: moving from "):].split(" to ", 1)[0]
            if origin in branches:
                return origin == branch
    return False


def status_lines(path):
    proc = git(path, "status", "--porcelain", "--untracked-files=all")
    if proc.returncode != 0:
        return None
    return [line for line in text(proc).splitlines() if line]


def ignored_paths(path):
    proc = git(path, "status", "--porcelain", "-z", "--ignored", "--untracked-files=normal")
    unread = [line.strip() for line in proc.stderr.decode("utf-8", "replace").splitlines()
              if "could not open directory" in line or "ermission denied" in line]
    return [entry[3:] for entry in text(proc).split("\0") if entry.startswith("!! ")], unread


def hidden_changes(path):
    proc = git(path, "ls-files", "-v")
    return [line[2:] for line in text(proc).splitlines()
            if line[:1] == "S" or line[:1].islower()]


def is_cache_folder(name):
    return name in CACHE_FOLDERS or name.endswith(CACHE_FOLDER_ENDINGS)


def is_cache_file(name, folder):
    if name in CACHE_FILES or name.endswith(CACHE_FILE_ENDINGS):
        return True
    return (os.path.basename(folder), name) == AGENT_SETTINGS


def kind_of(full):
    name = os.path.basename(full)
    if os.path.islink(full):
        return "link"
    if os.path.isdir(full):
        if name in DEPENDENCY_FOLDERS:
            return "dependencies"
        if name in BUILD_FOLDERS:
            return "build"
        if name in EDITOR_FOLDERS:
            return "editor"
        return "tool" if is_cache_folder(name) else None
    if (os.path.basename(os.path.dirname(full)), name) == AGENT_SETTINGS:
        return "agent"
    return "tool"


def cache_kind(root, relative):
    full = os.path.join(root, relative.rstrip("/"))
    kind = kind_of(full)
    if kind:
        return kind
    inside_kinds = set()
    for current, dirs, files in os.walk(full):
        inner = []
        for name in dirs:
            found = kind_of(os.path.join(current, name))
            if found:
                inside_kinds.add(found)
            else:
                inner.append(name)
        dirs[:] = inner
        inside_kinds.update(kind_of(os.path.join(current, name)) for name in files)
    return inside_kinds.pop() if len(inside_kinds) == 1 else "mixed"


def holds_repository(folder):
    base_depth = folder.rstrip(os.sep).count(os.sep)
    for current, dirs, files in os.walk(folder):
        if ".git" in dirs or ".git" in files:
            return True
        if current.count(os.sep) - base_depth >= REPOSITORY_DEPTH:
            dirs[:] = []
    return False


def only_caches(folder):
    unreadable = []
    for current, dirs, files in os.walk(folder, onerror=unreadable.append):
        if unreadable:
            return False
        inner = []
        for name in dirs:
            full = os.path.join(current, name)
            if os.path.islink(full):
                continue
            if is_cache_folder(name):
                if holds_repository(full):
                    return False
                continue
            inner.append(name)
        dirs[:] = inner
        for name in files:
            if not os.path.islink(os.path.join(current, name)) and not is_cache_file(name, current):
                return False
    return not unreadable


def sort_ignored(root, ignored):
    keep, caches, other, repositories = [], [], [], []
    for relative in ignored:
        clean = relative.rstrip("/")
        parts = clean.split("/")
        full = os.path.join(root, clean)
        if os.path.islink(full):
            caches.append(relative)
        elif KEEP in parts:
            keep.append(clean)
        elif os.path.isdir(full):
            if is_cache_folder(parts[-1]):
                if holds_repository(full):
                    repositories.append(relative)
                else:
                    caches.append(relative)
            elif only_caches(full):
                caches.append(relative)
            else:
                other.append(relative)
        elif is_cache_file(parts[-1], os.path.dirname(full)):
            caches.append(relative)
        else:
            other.append(relative)
    return keep, caches, other, repositories


def shown(items):
    more = len(items) - SHOWN
    return ", ".join(items[:SHOWN]) + (" (+%d more)" % more if more > 0 else "")


def inside(child, parent):
    return os.path.realpath(child).startswith(os.path.realpath(parent) + os.sep)


def check_worktree(tree, trees, item):
    path = tree["path"]
    if tree["locked"]:
        item["ask"].append("its worktree is locked")
    if not os.path.isdir(path):
        item["ask"].append("its worktree folder is missing")
        return
    pending = status_lines(path)
    if pending is None:
        item["ask"].append("its worktree could not be read")
        return
    if pending:
        item["ask"].append("%d uncommitted or untracked path(s) in its worktree, first: %s"
                           % (len(pending), pending[0][3:]))
    hidden = hidden_changes(path)
    if hidden:
        item["ask"].append("%d file(s) are marked skip-worktree or assume-unchanged, so "
                           "edits to them cannot be seen, first: %s" % (len(hidden), hidden[0]))
    folder = git_dir(path)
    busy = [name for name in IN_PROGRESS if folder and os.path.exists(os.path.join(folder, name))]
    if busy:
        item["ask"].append("an operation is in progress in its worktree (%s)" % shown(busy))
    for other in trees:
        if other is not tree and inside(other["path"], path):
            item["ask"].append("another worktree lies inside it: %s" % other["path"])
    ignored, unread = ignored_paths(path)
    if unread:
        item["ask"].append("%d part(s) of its worktree cannot be read, first: %s"
                           % (len(unread), unread[0]))
    keep, caches, other, repositories = sort_ignored(path, ignored)
    if repositories:
        item["ask"].append("%d cache folder(s) in its worktree hold a Git repository: %s"
                           % (len(repositories), shown(repositories)))
    if other:
        item["ask"].append("%d ignored path(s) in its worktree are not a known cache and "
                           "would be deleted: %s" % (len(other), shown(other)))
    item["keep"] = keep
    if keep:
        item["notes"].append("kept, moved to %s: %s" % (item["holding"], shown(keep)))
    by_kind = {}
    for relative in caches:
        by_kind.setdefault(cache_kind(path, relative), []).append(relative)
    for kind, label in KINDS:
        if kind in by_kind:
            item["notes"].append("deleted with the worktree, %s (%d): %s"
                                 % (label, len(by_kind[kind]), shown(by_kind[kind])))


def free_folder(wanted):
    folder = wanted
    number = 1
    while os.path.lexists(folder):
        number += 1
        folder = "%s-%d" % (wanted, number)
    return folder


def inspect(repo, top, keep_root, base, base_sha, branch, trees, branches):
    item = {"branch": branch, "worktree": None, "tip": None, "ask": [], "notes": [],
            "absent": False, "keep": [],
            "holding": free_folder(os.path.join(keep_root, KEEP, "cleared",
                                                branch.replace("/", "-")))}
    for name in remote_refs(repo, branch):
        item["notes"].append("remote copy %s is left in place" % name)
    if branch not in branches:
        close = [name for name in branches if name.lower() == branch.lower()]
        if close:
            item["ask"].append("no branch is spelt exactly like that; did you mean %s?"
                               % shown(close))
        else:
            item["absent"] = True
        return item
    tip = resolve(repo, "refs/heads/" + branch)
    item["tip"] = tip
    mine = [tree for tree in trees if tree["branch"] == branch]
    if mine:
        item["worktree"] = mine[0]["path"]
    if branch == base:
        item["ask"].append("it is the base branch")
        return item
    if len(mine) > 1:
        item["ask"].append("it is checked out in %d worktrees" % len(mine))
        return item
    tree = mine[0] if mine else None
    if tree is not None and tree["main"]:
        item["ask"].append("it is checked out in the main checkout")
        return item
    if tree is not None and os.path.realpath(tree["path"]) == top:
        item["ask"].append("--repo points at this stream's own worktree; "
                           "point it at the main checkout")
        return item

    if not is_ancestor(repo, tip, base_sha):
        ahead = text(git(repo, "rev-list", "--count", "%s..%s" % (base_sha, tip))).strip() or "?"
        newer = [name for name in remote_refs(repo, base)
                 if is_ancestor(repo, tip, "refs/remotes/" + name)]
        if newer:
            item["ask"].append("%s commit(s) are in %s but not in the local %s: bring %s up "
                               "to date, then run this again" % (ahead, newer[0], base, base))
        else:
            item["ask"].append("%s commit(s) are not in %s" % (ahead, base))
    else:
        entries, lost, reworked = dropped_commits(repo, branch, base_sha)
        if entries and all(message.startswith("branch: Created") for _, message in entries):
            item["ask"].append("nothing was ever committed on it (not started?)")
        if lost:
            item["ask"].append("%d commit(s) were dropped from it and are in no branch: %s"
                               % (len(lost), shown([sha[:7] for sha in lost])))
        if reworked:
            item["notes"].append("%d commit(s) were dropped and their files changed again "
                                 "later; they stay in no branch: %s"
                                 % (len(reworked), shown([sha[:7] for sha in reworked])))

    if tree is not None:
        check_worktree(tree, trees, item)
    for other in trees:
        if other["branch"] == branch or not left_branch(other, branch, branches):
            continue
        if other["detached"]:
            item["ask"].append("the worktree at %s left this branch and is detached "
                               "(a checkout, bisect or rebase)" % other["path"])
        elif not other["main"]:
            item["notes"].append("the worktree at %s moved from this branch to %s and is "
                                 "left in place" % (other["path"], other["branch"]))
    return item


def put_back(moved, holding):
    left = []
    for source, target in reversed(moved):
        try:
            os.rename(target, source)
        except OSError:
            left.append(target)
    for current, _, _ in os.walk(holding, topdown=False):
        try:
            os.rmdir(current)
        except OSError:
            pass
    try:
        os.removedirs(os.path.dirname(holding))
    except OSError:
        pass
    return left


def set_aside(item):
    moved = []
    holding = free_folder(item["holding"])
    for relative in item["keep"]:
        source = os.path.join(item["worktree"], relative)
        target = os.path.join(holding, relative)
        try:
            os.makedirs(os.path.dirname(target), exist_ok=True)
            os.rename(source, target)
        except OSError as error:
            failure = "could not move %s aside: %s" % (relative, error.strerror or error)
            left = put_back(moved, holding)
            if left:
                failure += "; already moved and not put back: %s" % shown(left)
            return holding, left, failure
        moved.append((source, target))
    return holding, moved, None


def clear(repo, item):
    branch = item["branch"]
    lines = []
    if item["worktree"] is not None:
        holding, moved, failure = set_aside(item)
        if failure:
            return ("PARTLY" if moved else "ASK"), [failure]
        if moved:
            lines.append("kept, moved to %s: %s" % (holding, shown(item["keep"])))
        proc = git(repo, "worktree", "remove", item["worktree"])
        if proc.returncode != 0:
            failure = "worktree not removed: " + error_text(proc)
            listed = any(os.path.realpath(tree["path"]) == os.path.realpath(item["worktree"])
                         for tree in worktrees(repo))
            if not listed or not os.path.isdir(item["worktree"]):
                return "PARTLY", lines + ["Git no longer lists its worktree, but part of its "
                                          "folder is left; its branch is kept", failure]
            if put_back(moved, holding):
                return "PARTLY", lines + [failure]
            return "ASK", [failure]
    if any(tree["branch"] == branch for tree in worktrees(repo)):
        return "PARTLY", lines + ["its worktree is removed, its branch is kept: "
                                  "the branch is still checked out in a worktree"]
    proc = git(repo, "update-ref", "-d", "refs/heads/" + branch, item["tip"])
    if proc.returncode != 0:
        return "PARTLY", lines + ["its worktree is removed, its branch is kept: "
                                  + error_text(proc)]
    git(repo, "config", "--remove-section", "branch." + branch)
    return "CLEARED", lines


def report(state, item, reasons):
    print("%-8s %s  %s" % (state, item["branch"], item["worktree"] or "no worktree"))
    for reason in reasons:
        print("         - %s" % reason)


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cleanup.py", usage=USAGE, add_help=True)
    parser.add_argument("--repo", required=True)
    parser.add_argument("--base", required=True)
    parser.add_argument("--apply", action="store_true")
    parser.add_argument("--panes")
    parser.add_argument("branches", nargs="+")
    args = parser.parse_args(argv)

    repo = os.path.abspath(os.path.expanduser(args.repo))
    top_proc = git(repo, "rev-parse", "--show-toplevel")
    if top_proc.returncode != 0:
        print("cleanup: not a Git checkout: %s" % repo, file=sys.stderr)
        return 2
    top = os.path.realpath(text(top_proc).strip())
    branches = local_branches(repo)
    if args.base not in branches:
        print("cleanup: no base branch named %s" % args.base, file=sys.stderr)
        return 2
    base_sha = resolve(repo, "refs/heads/" + args.base)
    open_panes = []
    if args.panes:
        try:
            open_panes = pane_record.open_panes(pane_record.load(args.panes))
        except pane_record.RecordError as error:
            print("cleanup: %s" % error, file=sys.stderr)
            return 2

    asked = 0
    for branch in dict.fromkeys(args.branches):
        trees = worktrees(repo)
        keep_root = top if not trees or trees[0]["bare"] else os.path.realpath(trees[0]["path"])
        item = inspect(repo, top, keep_root, args.base, base_sha, branch, trees, branches)
        for pane in open_panes:
            if pane["branch"] == branch:
                item["ask"].insert(0, "its Manager's pane is still recorded as open (stream %s, "
                                      "surface %s); close it with close_panes.py before clearing up"
                                   % (pane["stream"], pane["surface_id"]))
        if item["absent"] and not item["ask"]:
            print("%-8s %s  no local branch of that name (already cleared, or never existed)"
                  % ("ABSENT", branch))
            for note in item["notes"]:
                print("         - %s" % note)
            continue
        if item["ask"]:
            asked += 1
            report("ASK", item, item["ask"])
            continue
        if not args.apply:
            report("CLEAR", item, item["notes"])
            continue
        state, lines = clear(repo, item)
        if state != "CLEARED":
            asked += 1
            report(state, item, lines)
            continue
        report(state, item, lines + [note for note in item["notes"]
                                     if not note.startswith("kept, moved to")])
    print("result: %d to ask about%s" % (asked, "" if args.apply else " (plan only, nothing changed)"))
    return 1 if asked else 0


if __name__ == "__main__":
    sys.exit(main())
