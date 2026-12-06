# skills

Agent skills for Claude Code and Codex, in two plugins:

| Plugin | For |
|---|---|
| [`corporate`](skills/corporate) | Skills held to the higher bar: fit for corporate, higher-risk work, where code quality matters most |
| [`personal`](skills/personal) | Skills for personal, lower-risk use |

Retired skills move to [`skills/deprecated`](skills/deprecated) and leave both plugins.

## Install

Each plugin is one install. Pick one or both.

### Claude Code

```bash
claude plugin marketplace add ollayf/skills
claude plugin install corporate@ollayf
claude plugin install personal@ollayf
```

Skills are then called `/corporate:<skill>` and `/personal:<skill>`.

### Codex

```bash
codex plugin marketplace add ollayf/skills
codex plugin add corporate@ollayf
codex plugin add personal@ollayf
```

Skills are then called `$corporate:<skill>` and `$personal:<skill>`.

## What else to install

Some skills call tools or other skills that these plugins do not include. Install what the
skills you use need:

| Skill | Plugin | Needs |
|---|---|---|
| `check-commit` | corporate | Git, Python 3.10 or newer |
| `cmux-agent-team` | corporate | The cmux app, and its `cmux` and `cmux-workspace` skills from [manaflow-ai/cmux](https://github.com/manaflow-ai/cmux): `cmux-agent-team setup` installs scanned, pinned copies and needs `security-scan-skill` (corporate). Optional: `check-commit` (corporate) and a planning-interview skill, such as `grilling` from the [`mattpocock-skills`](https://github.com/mattpocock/skills) plugin. Codex only for streams that run in it |
| `explain-simply` | corporate | Nothing |
| `new-github-repo` | corporate | Git, Python 3.9 or newer, the GitHub CLI (`gh`) logged in with the repo scope. Optional: `check-commit` (corporate) |
| `pause-gracefully` | corporate | Claude Code, Python 3 |
| `security-scan-skill` | corporate | Git, Python 3.9 or newer. Network only to fetch what it scans and to look up package versions in OSV, PyPI and npm (`--offline` turns the lookups off) |
| `self-update-skill` | corporate | Claude Code (it reads the session's transcript), Python 3 |
| `archive-general` | personal | Python 3. rclone or a Google OAuth client for Google Drive targets; macOS for iCloud Drive targets |
| `google-drive-authoring` | personal | A Google Drive connector that can create and read files, and a browser tool (such as Claude in Chrome) for the visual check |

Settings that belong to one machine (a default owner, folders to scan, a Drive account)
live in optional files under `~/.config/<skill>/`, never in the skills. Each skill's
`SKILL.md` says what its file may hold; `security-scan-skill init` and `archive-general`'s
`setup` write a starting file for you.

The `mattpocock-skills` plugin:

```bash
claude plugin marketplace add mattpocock/skills
claude plugin install mattpocock-skills@mattpocock
```

```bash
codex plugin marketplace add mattpocock/skills
codex plugin add mattpocock-skills@mattpocock
```

## How skills get here

Every skill is written and used privately first. Before a version is published, it is
scanned for private details (names, paths, project names), leftover working files, network
calls, telemetry and prompt injection, then read in full by an independent reviewer.
Changes land on `develop` and reach `main` through a pull request.

## Licence

MIT
