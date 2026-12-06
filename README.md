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

## How skills get here

Every skill is written and used privately first. Before a version is published, it is
scanned for private details (names, paths, project names), leftover working files, network
calls, telemetry and prompt injection, then read in full by an independent reviewer.
Changes land on `develop` and reach `main` through a pull request.

## Licence

MIT
