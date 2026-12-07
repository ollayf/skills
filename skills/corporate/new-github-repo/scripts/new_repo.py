#!/usr/bin/env python3
import argparse
import datetime
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys

VERSION = "2.0.1"
SETTINGS_NAME = "new-github-repo/settings.json"
STATE_NAME = "new-github-repo.json"
PR_TEMPLATE_PATH = ".github/pull_request_template.md"
NAME_RE = re.compile(r"^[A-Za-z0-9_.][A-Za-z0-9_.-]{0,99}$")
OWNER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}$")
LICENSE_RE = re.compile(r"^[a-z0-9][a-z0-9.-]{0,39}$")
IDENTITY_VARS = ("GIT_AUTHOR_NAME", "GIT_AUTHOR_EMAIL", "GIT_COMMITTER_NAME", "GIT_COMMITTER_EMAIL")
UNPROTECTED_NOTE = ("main is not protected on GitHub: no ruleset is added to a private repository "
                    "(GitHub Free refuses it).")
EXIT_REFUSED = 2
EXIT_FAILED = 1

GITIGNORE = """\
.env
.env.*
!.env.example
.DS_Store
"""

PR_TEMPLATE = """\
## What changed


## Why


## How it was checked

"""


class Refused(Exception):
    pass


class StepFailed(Exception):
    pass


def command_env():
    env = {k: v for k, v in os.environ.items() if k not in IDENTITY_VARS}
    env.update(GH_PROMPT_DISABLED="1", GH_NO_UPDATE_NOTIFIER="1", GIT_TERMINAL_PROMPT="0")
    return env


def run(cmd, stdin=None):
    try:
        return subprocess.run(cmd, input=stdin, capture_output=True, text=True, env=command_env())
    except FileNotFoundError:
        raise Refused(f"`{cmd[0]}` is not installed or not on PATH")


def tail(result):
    text = (result.stderr or result.stdout or "").strip()
    return " | ".join(text.splitlines()[-3:]) or f"exit code {result.returncode}"


def checked(cmd, stdin=None):
    result = run(cmd, stdin)
    if result.returncode != 0:
        raise StepFailed(f"`{shlex.join(cmd)}` failed: {tail(result)}")
    return result


def parent_folder(value):
    parent = Path(value).expanduser()
    if not parent.is_absolute():
        raise Refused(f"--into needs an absolute path or one starting with ~ (got {value!r})")
    if not parent.is_dir():
        raise Refused(f"--into {parent} is not an existing folder")
    return parent.resolve()


def validate_name(name):
    if not NAME_RE.match(name) or name in (".", "..") or name.lower().endswith(".git"):
        raise Refused(
            f"invalid repository name {name!r}: use 1-100 letters, digits, '.', '_' or '-', "
            "not starting with '-', not '.' or '..', not ending in '.git'")


def validate_owner(owner):
    if not OWNER_RE.match(owner):
        raise Refused(f"invalid owner {owner!r}: a GitHub user or organisation name")


def validate_branch(branch):
    if branch.startswith("-") or run(["git", "check-ref-format", "--branch", branch]).returncode != 0:
        raise Refused(f"invalid branch name {branch!r}")


def validate_description(text):
    if any(ord(ch) < 32 for ch in text):
        raise Refused("the description must be one line without control characters")


def settings_file():
    base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base).expanduser() / SETTINGS_NAME


def load_settings():
    path = settings_file()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text())
    except ValueError as e:
        raise Refused(f"{path} is not valid JSON: {e}")
    if not isinstance(data, dict) or set(data) - {"owner", "gitignore"}:
        raise Refused(f"{path} may hold only \"owner\" (a string) and \"gitignore\" (a list of lines)")
    owner = data.get("owner")
    lines = data.get("gitignore", [])
    if owner is not None and not isinstance(owner, str):
        raise Refused(f"{path}: \"owner\" must be a string")
    if not isinstance(lines, list) or not all(isinstance(l, str) and l.strip() and "\n" not in l for l in lines):
        raise Refused(f"{path}: \"gitignore\" must be a list of one-line entries")
    return {"owner": owner, "gitignore": [l.strip() for l in lines]}


def github_login():
    result = run(["gh", "api", "user"])
    if result.returncode != 0:
        raise Refused(f"could not read the GitHub login through gh (run `gh auth login`): {tail(result)}")
    try:
        data = json.loads(result.stdout)
        return str(data["login"]), int(data["id"])
    except (ValueError, KeyError, TypeError):
        raise Refused("`gh api user` did not return a login and an id")


def ensure_repo_absent(owner, name):
    result = run(["gh", "api", f"repos/{owner}/{name}"])
    if result.returncode == 0:
        raise Refused(f"the GitHub repository {owner}/{name} already exists")
    if "HTTP 404" not in (result.stderr + result.stdout):
        raise Refused(f"could not check whether {owner}/{name} exists: {tail(result)}")


def fetch_license(key, holder):
    if not LICENSE_RE.match(key):
        raise Refused(f"invalid licence key {key!r}: use GitHub's key, such as mit or apache-2.0")
    result = run(["gh", "api", f"licenses/{key}"])
    if result.returncode != 0:
        raise Refused(f"GitHub does not know the licence {key!r}: {tail(result)}")
    try:
        data = json.loads(result.stdout)
        body, spdx = data["body"], data.get("spdx_id") or key
    except (ValueError, KeyError, TypeError):
        raise Refused(f"`gh api licenses/{key}` did not return a licence text")
    year = str(datetime.date.today().year)
    return spdx, body.replace("[year]", year).replace("[fullname]", holder)


def ruleset_payload():
    return {
        "name": "main: pull request only",
        "target": "branch",
        "enforcement": "active",
        "bypass_actors": [],
        "conditions": {"ref_name": {"include": ["refs/heads/main"], "exclude": []}},
        "rules": [
            {"type": "pull_request", "parameters": {
                "required_approving_review_count": 0,
                "dismiss_stale_reviews_on_push": False,
                "require_code_owner_review": False,
                "require_last_push_approval": False,
                "required_review_thread_resolution": False,
                "allowed_merge_methods": ["merge", "squash", "rebase"],
            }},
            {"type": "non_fast_forward"},
            {"type": "deletion"},
        ],
    }


def settings_payload(default_branch):
    return {
        "default_branch": default_branch,
        "allow_merge_commit": True,
        "allow_squash_merge": True,
        "allow_rebase_merge": True,
        "delete_branch_on_merge": True,
    }


def file_contents(plan):
    readme = f"# {plan['name']}\n"
    if plan["description"]:
        readme += f"\n{plan['description']}\n"
    gitignore = GITIGNORE + "".join(f"{line}\n" for line in plan.get("gitignore_extra", []))
    files = {"README.md": readme, ".gitignore": gitignore, PR_TEMPLATE_PATH: PR_TEMPLATE}
    if plan.get("license_text"):
        files["LICENSE"] = plan["license_text"]
    return files


def state_path(folder):
    return Path(folder) / ".git" / STATE_NAME


def save_state(plan):
    state_path(plan["folder"]).write_text(json.dumps(plan, indent=2) + "\n")


def load_state(folder):
    path = state_path(folder)
    if not path.is_file():
        raise Refused(f"{folder} was not prepared by this script (no .git/{STATE_NAME})")
    try:
        return json.loads(path.read_text())
    except ValueError:
        raise Refused(f"{path} is not valid JSON")


def extra_branches(plan):
    return [b for b in ("main", plan["default_branch"]) if b != "develop"]


def unique(items):
    return list(dict.fromkeys(items))


class Step:
    def __init__(self, key, label, commands, action, payload=None):
        self.key, self.label, self.commands, self.action = key, label, commands, action
        self.payload = payload


def prepare_steps(plan):
    folder = plan["folder"]
    files = file_contents(plan)

    def make_folder():
        Path(folder).mkdir(parents=True)

    def write_files():
        for rel, text in files.items():
            path = Path(folder) / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text)

    def set_identity():
        checked(["git", "-C", folder, "config", "user.name", plan["login"]])
        checked(["git", "-C", folder, "config", "user.email", plan["noreply_email"]])

    steps = [
        Step("folder", f"create the folder {folder}", [["mkdir", "-p", folder]], make_folder),
        Step("init", "start a Git repository on develop",
             [["git", "-C", folder, "init", "-q", "-b", "develop"]],
             lambda: checked(["git", "-C", folder, "init", "-q", "-b", "develop"])),
        Step("files", "write " + ", ".join(files), [], write_files),
    ]
    if plan["visibility"] == "public":
        steps.append(Step("identity",
                          f"set this repository's commit identity to {plan['login']} <{plan['noreply_email']}>",
                          [["git", "-C", folder, "config", "user.name", plan["login"]],
                           ["git", "-C", folder, "config", "user.email", plan["noreply_email"]]],
                          set_identity))
    steps.append(Step("state", f"record the plan in .git/{STATE_NAME}", [], lambda: save_state(plan)))
    return steps


def publish_steps(plan):
    folder, repo = plan["folder"], f"{plan['owner']}/{plan['name']}"
    files = plan["files"]
    message = f"chore: start {plan['name']}"
    create = ["gh", "repo", "create", repo, f"--{plan['visibility']}"]
    if plan["description"]:
        create.append(f"--description={plan['description']}")
    create += [f"--source={folder}", "--remote=origin"]
    settings = ["gh", "api", "--method", "PATCH", f"repos/{repo}", "--input", "-"]
    ruleset = ["gh", "api", "--method", "POST", f"repos/{repo}/rulesets", "--input", "-"]

    def commit():
        checked(["git", "-C", folder, "add", "--", *files])
        checked(["git", "-C", folder, "commit", "-q", "-m", message])
        if plan["visibility"] == "public":
            expected = f"{plan['login']} <{plan['noreply_email']}>"
            made = checked(["git", "-C", folder, "log", "-1", "--format=%an <%ae>%n%cn <%ce>"]).stdout.split("\n")
            if made[:2] != [expected, expected]:
                raise StepFailed(f"the first commit was not made as {expected}; nothing was pushed. "
                                 "Undo it with `git update-ref -d HEAD` in the folder after checking why")

    steps = [
        Step("commit", f"make the first commit on develop: {message}",
             [["git", "-C", folder, "add", "--", *files], ["git", "-C", folder, "commit", "-q", "-m", message]],
             commit),
        Step("create", f"create the {plan['visibility']} GitHub repository {repo} and add it as origin",
             [create], lambda: checked(create)),
        Step("push-develop", "push develop",
             [["git", "-C", folder, "push", "-q", "-u", "origin", "develop"]],
             lambda: checked(["git", "-C", folder, "push", "-q", "-u", "origin", "develop"])),
    ]
    for branch in unique(extra_branches(plan)):
        cmd = ["git", "-C", folder, "push", "-q", "origin", f"develop:refs/heads/{branch}"]
        steps.append(Step(f"push-{branch}", f"push {branch} at the same commit", [cmd],
                          lambda cmd=cmd: checked(cmd)))
    steps.append(Step("settings",
                      f"set default branch {plan['default_branch']}, allow merge, squash and rebase, "
                      "delete branches after merge",
                      [settings], lambda: checked(settings, json.dumps(settings_payload(plan["default_branch"]))),
                      settings_payload(plan["default_branch"])))
    if plan["visibility"] == "public":
        steps.append(Step("ruleset",
                          "add the main ruleset: pull request required (0 approvals), no force-push, no deletion",
                          [ruleset], lambda: checked(ruleset, json.dumps(ruleset_payload())), ruleset_payload()))
    return steps


def print_plan(title, steps):
    print(title)
    for number, step in enumerate(steps, 1):
        print(f"  {number}. {step.label}")
        for cmd in step.commands:
            print(f"       $ {shlex.join(cmd)}")
        if step.payload is not None:
            print(f"       with: {json.dumps(step.payload, separators=(',', ':'))}")


def print_private_note(plan):
    if plan["visibility"] == "private":
        print(UNPROTECTED_NOTE)


def execute(steps, done, on_done):
    total = len(steps)
    for number, step in enumerate(steps, 1):
        if step.key in done:
            print(f"[{number}/{total}] already done: {step.label}")
            continue
        print(f"[{number}/{total}] {step.label}")
        try:
            step.action()
        except (StepFailed, OSError, Refused) as error:
            return number, error
        done.append(step.key)
        on_done()
    return None, None


def report_failure(steps, done, number, error, repo_created, repo, folder, phase):
    print(f"\nFAILED at step {number}/{len(steps)} ({steps[number - 1].label}):\n  {error}")
    print("Done:")
    for step in steps:
        if step.key in done:
            print(f"  - {step.label}")
    if not any(step.key in done for step in steps):
        print("  - nothing")
    print("Not done:")
    for step in steps:
        if step.key not in done:
            print(f"  - {step.label}")
    if repo_created:
        print(f"The GitHub repository {repo} exists. Deleting it needs the delete_repo scope, so finish it rather than start over.")
    else:
        print("Nothing was created on GitHub.")
    if phase == "prepare":
        print(f"The repository is not finished. Remove {folder} by hand before preparing again.")
    else:
        print("The repository is not finished. Fix the cause, then run the same publish command again: "
              "it continues from the failed step.")


def summary(plan, head):
    repo = f"{plan['owner']}/{plan['name']}"
    branches = unique(["develop", *extra_branches(plan)])
    print(f"\nCreated {repo} ({plan['visibility']})")
    print(f"  GitHub: https://github.com/{repo}")
    print(f"  Local:  {plan['folder']}")
    print("Defaults applied:")
    print(f"  - default branch {plan['default_branch']}; {' and '.join(branches)} at the first commit {head}")
    print("  - merge, squash and rebase merges allowed; branches deleted after merge")
    print(f"  - first commit: {', '.join(plan['files'])}; no CLAUDE.md, AGENTS.md or Claude settings")
    if plan["visibility"] == "public":
        print("  - main ruleset: pull request required (0 approvals), force-push and deletion blocked, "
              "no bypass list")
    else:
        print(f"  - main ruleset: none. {UNPROTECTED_NOTE}")
    if plan["visibility"] == "public":
        print(f"  - commit identity in this repository: {plan['login']} <{plan['noreply_email']}>")
    else:
        print("  - commit identity: your global Git identity (private repository)")
    overrides = []
    if plan["default_branch"] != "develop":
        overrides.append(f"default branch {plan['default_branch']}")
    if plan.get("license"):
        overrides.append(f"licence {plan['license']}")
    if plan["owner"] != plan["login"]:
        overrides.append(f"owner {plan['owner']}")
    if plan["visibility"] == "public":
        overrides.append("public")
    print(f"Overrides: {', '.join(overrides) if overrides else 'none'}")


def cmd_prepare(args):
    validate_name(args.name)
    settings = load_settings()
    if args.owner is not None:
        validate_owner(args.owner)
    validate_branch(args.default_branch)
    validate_description(args.description)
    visibility = "public" if args.public else "private"
    folder = parent_folder(args.into) / args.name
    if os.path.lexists(folder):
        raise Refused(f"the local folder {folder} already exists")
    login, account_id = github_login()
    owner = args.owner or settings.get("owner") or login
    validate_owner(owner)
    ensure_repo_absent(owner, args.name)
    plan = {
        "written_by": f"new-github-repo {VERSION}",
        "name": args.name,
        "owner": owner,
        "visibility": visibility,
        "default_branch": args.default_branch,
        "description": args.description,
        "folder": str(folder),
        "login": login,
        "gitignore_extra": settings.get("gitignore", []),
        "noreply_email": f"{account_id}+{login}@users.noreply.github.com",
        "license": None,
        "license_text": None,
        "done": [],
    }
    if args.license:
        plan["license"], plan["license_text"] = fetch_license(args.license, owner)
    plan["files"] = list(file_contents(plan))
    steps = prepare_steps(plan)
    if args.dry_run:
        print_plan("Dry run. Nothing will be changed.\nPhase 1, prepare:", steps)
        print("Then review the folder (check-commit, if installed).")
        print_plan("Phase 2, publish:", publish_steps(plan))
        print_private_note(plan)
        return 0
    done = []
    number, error = execute(steps, done, lambda: None)
    if error:
        report_failure(steps, done, number, error, False, f"{owner}/{args.name}", folder, "prepare")
        return EXIT_FAILED
    script = shlex.quote(str(Path(__file__).resolve()))
    print(f"\nPrepared {folder}. Nothing is committed and nothing exists on GitHub yet.")
    print("Next: review that folder (check-commit, if installed). When it is ready, publish it:")
    print(f"  python3 {script} publish {shlex.quote(str(folder))}")
    return 0


def check_pending_files(plan):
    folder = plan["folder"]
    missing = [rel for rel in plan["files"] if not (Path(folder) / rel).is_file()]
    if missing:
        raise Refused(f"prepared files are missing: {', '.join(missing)}")
    result = run(["git", "-C", folder, "status", "--porcelain", "-z", "--untracked-files=all"])
    if result.returncode != 0:
        raise Refused(f"could not read the status of {folder}: {tail(result)}")
    entries = [e for e in result.stdout.split("\0") if e]
    unexpected = [e[3:] for e in entries if not (e.startswith("?? ") and e[3:] in plan["files"])]
    if unexpected:
        raise Refused(f"{folder} holds changes outside the first commit: {', '.join(unexpected)}")


def cmd_publish(args):
    folder = Path(args.folder).expanduser().resolve()
    plan = load_state(folder)
    plan["folder"] = str(folder)
    repo = f"{plan['owner']}/{plan['name']}"
    login, _ = github_login()
    if login != plan["login"]:
        raise Refused(f"gh is logged in as {login}, but {folder} was prepared for {plan['login']}")
    done = list(plan.get("done", []))
    if "commit" not in done:
        check_pending_files(plan)
    if "create" not in done:
        ensure_repo_absent(plan["owner"], plan["name"])
    steps = publish_steps(plan)
    if args.dry_run:
        print_plan("Dry run. Nothing will be changed.\nPublish:", [s for s in steps if s.key not in done])
        print_private_note(plan)
        return 0

    def persist():
        plan["done"] = list(done)
        save_state(plan)

    number, error = execute(steps, done, persist)
    if error:
        report_failure(steps, done, number, error, "create" in done, repo, folder, "publish")
        return EXIT_FAILED
    head = run(["git", "-C", str(folder), "rev-parse", "--short", "HEAD"]).stdout.strip()
    summary(plan, head)
    return 0


def parser():
    top = argparse.ArgumentParser(description="Create a brand-new GitHub repository with the new-repo defaults.")
    sub = top.add_subparsers(dest="phase", required=True)
    prep = sub.add_parser("prepare", help="check everything and build the local folder; no commit, nothing on GitHub")
    prep.add_argument("name")
    prep.add_argument("--into", required=True, help="existing folder the repository's folder is created in")
    prep.add_argument("--owner", default=None, help="account or organisation (default: owner in the settings file, else the gh login)")
    prep.add_argument("--public", action="store_true")
    prep.add_argument("--default-branch", default="develop")
    prep.add_argument("--license", default=None, help="GitHub licence key, such as mit")
    prep.add_argument("--description", default="")
    prep.add_argument("--dry-run", action="store_true")
    pub = sub.add_parser("publish", help="make the first commit and create the GitHub repository")
    pub.add_argument("folder")
    pub.add_argument("--dry-run", action="store_true")
    return top


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        return cmd_prepare(args) if args.phase == "prepare" else cmd_publish(args)
    except (Refused, StepFailed) as error:
        print(f"REFUSED: {error}. Nothing was changed.", file=sys.stderr)
        return EXIT_REFUSED


if __name__ == "__main__":
    sys.exit(main())
