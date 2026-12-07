---
name: new-github-repo
description: Create a brand-new GitHub repository for a new project with new-repo defaults (private, owned by the gh login or a configured owner, default branch develop, develop and main at the first commit, README, .gitignore and PR template, main protected by a ruleset when public), created in a folder the user names. Use only when the user asks for a new GitHub repository or a new project on GitHub, such as "create a repo for X", "make a new GitHub repo", "start a new project called X on GitHub". Not for putting an existing local folder on GitHub, and never to try something out.
compatibility: Requires Git, Python 3.9 or newer, and gh logged in with the repo scope.
metadata:
  version: 2.0.0
---

# New GitHub repository

Create a repository only when the user asked for one in this conversation. Their request
is the approval for everything below, including the first commit. A gh login usually
cannot delete repositories (that needs the `delete_repo` scope), so a repository created by
mistake stays: never create one to test this skill or anything else.

Brand-new projects only. If the user wants an existing folder or project put on GitHub,
say this skill does not cover that and stop.

## What to ask

The repository name and the folder to create it in (`--into <folder>`; the repository
goes in `<folder>/<name>`), if the request left either out. Never assume the folder: it has
no default. Everything else has a default; take an override only when the request states
it:

| Request says | Option |
|---|---|
| "public" | `--public` (otherwise private) |
| an organisation | `--owner <org>` (otherwise the settings file's owner, else the gh login) |
| a default branch | `--default-branch <branch>` (otherwise `develop`) |
| a licence | `--license <key>`, GitHub's key such as `mit` or `apache-2.0` |
| what the project is | `--description "<one line>"` |

The script holds every default and the exact GitHub calls. Do not add files, settings or
branches it does not make.

## Steps

The script is `<skill-directory>/scripts/new_repo.py`. Pass every value as its own
argument; write a name that starts with `-` as `prepare -- <name>`.

1. Dry run. It checks the name, the `gh` login, that `<folder>` exists, that neither the
   GitHub repository nor `<folder>/<name>` exists, and prints every step. It changes
   nothing.

   ```sh
   python3 <skill-directory>/scripts/new_repo.py prepare <name> --into <folder> [options] --dry-run
   ```

   On `REFUSED` (exit 2), report the reason and stop.
2. Prepare: the same command without `--dry-run`. It builds `<folder>/<name>` with the
   first commit's files but commits nothing and creates nothing on GitHub.
3. Review the folder before the first commit: run `check-commit` on `<folder>/<name>` if it
   is installed, otherwise review the files by hand. Continue only when it is ready.
   Otherwise stop and report; nothing exists on GitHub yet.
4. Publish. It makes the first commit on `develop`, creates the repository, pushes
   `develop` and `main` and sets the repository settings. A public repository also gets the
   `main` ruleset. A private one gets none: GitHub Free refuses rulesets there, so the
   script never tries, and `main` is not protected on GitHub.

   ```sh
   python3 <skill-directory>/scripts/new_repo.py publish <folder>/<name>
   ```

A public repository's first commit is made as the gh login with its GitHub no-reply email
(set in that repository's own Git config only), so no personal email is published. A
private one uses your normal Git identity.

## Optional settings

`~/.config/new-github-repo/settings.json` (under `$XDG_CONFIG_HOME` when set) may hold:

```json
{"owner": "my-org", "gitignore": ["scratch/"]}
```

`owner` replaces the gh login as the default owner; `gitignore` adds lines to the new
repository's `.gitignore`. Both are optional, and the file may be missing.

## Report

On success, give the user the script's closing summary: the GitHub URL, the local folder,
the defaults applied and any overrides. For a private repository, tell the user `main` is not
protected on GitHub; the summary says so.

On `FAILED` (exit 1), report the failed step, the error, and the script's Done and Not done
lists. Never call a repository finished while anything is in Not done. If the repository
was created on GitHub, say so. After the cause is fixed, the same `publish` command
continues from the failed step.

## Test this skill

```sh
python3 -m unittest discover -s <skill-directory>/tests
```

The tests use a stand-in `gh`, a temporary home and a local bare remote. They never reach
GitHub.
