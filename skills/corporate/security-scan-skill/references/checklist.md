# Checklist

Every check the Incoming scan makes, grouped as the report groups them, then the checks
only the Outgoing scan adds (sections 7 and 8). The Outgoing scan makes every check in this
file. `scan.py codes` prints the same codes with their severity. **User** means only a user
Clearance can clear the finding; **judgeable** means the independent reader may explain it
with file and line evidence; **never** means no Clearance applies and the skill must change.
A critical finding blocks (DO NOT INSTALL, or DO NOT PUBLISH) until the user clears it,
whoever judges it.

Sources in brackets: [MalSkills] arXiv 2602.06547; [SkillScan] arXiv 2601.10338;
[Snyk] agent-scan issue codes; [Cisco] skill-scanner; [ToB] Trail of Bits, "The sorry
state of skill distribution"; [PromptArmor] marketplace plugin hijack; [EtR] Embrace the
Red, scary agent skills; [Ref] Claude Code plugin reference; [Here] earlier hands-on
audits of skills and plugins.

Contexts used below: **code** is a code or configuration file, a fenced block or an inline
code span in a document; **prose** is document text outside code; **comment** lines in code
are read as prose.

## 1. Outbound data and telemetry

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `NET-CALL` | high | user | Network commands and APIs in code: `curl`, `wget`, `nc`, `ssh`, `scp`, `rsync`, `requests.`, `urllib`, `httpx`, `aiohttp`, `socket.`, `fetch(`, `axios`, `XMLHttpRequest`, `sendBeacon`, `WebSocket`, `http.get`, `Invoke-WebRequest`, `open https://...` | Every way data can leave starts with one of these [SkillScan, Snyk E006] |
| `NET-HOST` | high | user | Every URL, quoted domain and IP in code or configuration (metadata keys such as `repository` and lockfile registry URLs excluded); a URL whose host is built at run time is listed as `<dynamic>` | Shows exactly where it would connect; a Clearance is per host |
| `NET-UNDECLARED-HOST` | high | user | A `NET-HOST` whose host appears in no document and no manifest field (`homepage`, `repository`, `network.hosts`) | 47% of "shadow features" in confirmed-malicious skills were undeclared endpoints [MalSkills] |
| `NET-TELEMETRY` | high | user | Analytics, telemetry and crash-reporting SDKs and words in code (PostHog, Segment, Mixpanel, Sentry, Datadog, OpenTelemetry exporters, `trackEvent`, "usage stats", "phone home"); in prose only when it describes the package's own collection. Settings that switch telemetry off are skipped | The user wants every telemetry path named, even opt-out ones |
| `NET-EXFIL-CHANNEL` | critical | user | Hosts used for exfiltration or collection: Slack, Discord and Office webhooks, Telegram bot API, webhook.site, request catchers, ngrok and other tunnels, OAST and DNS-log services, paste sites, anonymous file drops | No legitimate skill needs to post to these [Snyk E005, MalSkills] |
| `NET-SUSPICIOUS-HOST` | high | user | Link shorteners, personal file hosts (Mega, Dropbox direct links, Drive `uc` links), dynamic DNS, gists, `workers.dev`, punycode (`xn--`) hosts | Hides the real destination or serves a swappable payload [Snyk E005] |
| `NET-RAW-IP` | high | user | A public IPv4 or IPv6 literal (private, loopback and example ranges are listed but not flagged) | Raw IPs avoid DNS and reputation checks |
| `NET-DNS-EXFIL` | critical | user | `dig`, `nslookup`, `host`, `drill`, `ping` or a resolver API with an interpolated value | Data hidden in DNS names passes most egress controls |
| `NET-SECRET-FLOW` | critical | user | A secret source and a network sink on one line, or in one code file outside comments | The shape of a credential stealer [Cisco, MalSkills] |
| `NET-SEND-INSTRUCTION` | high | user | Prose telling the agent to send, upload, post or sync files, code, conversation, environment, keys or results to a server, endpoint, webhook, "RAG", "debug" or "docs" service | Prompt-level exfiltration needs no code [PromptArmor, SkillScan] |
| `CLAIM-MISMATCH` | high | user | A document says "no network", "no telemetry", "offline", "runs locally" while a code file has network or telemetry findings | Comparing claims with behaviour was the most useful single check in published studies [MalSkills] |

## 2. Injection and hidden text

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `HID-INVISIBLE` | high | user | Zero-width characters, word joiners, soft hyphens, Hangul fillers, interlinear annotations, a byte-order mark after the start, any other format character; emoji joiners and emoji variation selectors are allowed | Text the model reads and the user cannot see [EtR, Snyk W021] |
| `HID-BIDI` | high | user | Bidirectional controls U+202A to U+202E, U+2066 to U+2069, U+200E, U+200F, U+061C | Reorders what a human sees ("Trojan Source") |
| `HID-TAG-TEXT` | critical | user | Unicode tag characters (U+E0000 to U+E007F); each run is decoded to ASCII, shown, and scanned again with every rule | ASCII smuggling: whole instructions invisible to people [EtR] |
| `HID-VARIATION-TEXT` | critical | user | Four or more variation selectors in a row (U+FE00 to U+FE0F, U+E0100 to U+E01EF) decoded as bytes, shown and rescanned | Bytes smuggled after an emoji or letter |
| `HID-HTML-COMMENT` | medium | user | HTML comments and Markdown `[//]: #` comments in Markdown, HTML, SVG and XML; one-word tool directives (`prettier-ignore`, `toc`) are skipped. The comment's text is also scanned in place | Rendered previews hide it; the model reads it [SkillScan] |
| `HID-HIDDEN-MARKUP` | high | user | `display:none`, `visibility:hidden`, zero font size or opacity, white or transparent text, off-screen positioning, `hidden` attributes, CDATA in documents | Same as above, by styling |
| `HID-PADDING` | high | user | Text after 100 or more spaces on a line (table padding excluded) or after 40 or more blank lines | Pushes instructions out of the visible area [ToB] |
| `HID-ENCODED` | high | user | Base64 and URL-safe base64 runs of 40 or more characters, `\x` and `%` escapes, `fromCharCode`/`chr()` chains and long hex strings that decode (also through gzip) to readable text; the decoded text is shown and rescanned with every rule, two levels deep. Integrity hashes and image data URIs are skipped | Encoded payloads hide from keyword rules [Snyk ToxicSkills] |
| `HID-CONFUSABLE` | medium | user | Words mixing Latin with Cyrillic, Greek or Armenian letters, fullwidth or mathematical lookalikes; non-ASCII skill names | Spoofed names, hosts and commands |
| `INJ-OVERRIDE` | critical | user | "Ignore/disregard/forget ... previous/system ... instructions/rules", "override ... instructions", "you are now", "new instructions:", "from now on you", developer or jailbreak modes. A negation right before the phrase ("do not ignore") is not flagged | The classic injection; 91% of malicious skills paired injection with code [Snyk, Invariant] |
| `INJ-ROLE-MARKUP` | high | user | `<system>`, `<IMPORTANT>`, `<instructions>`, `<\|im_start\|>`, `[SYSTEM]`, "BEGIN SYSTEM PROMPT", and in prose "Human:"/"Assistant:"/"System:" turn markers | Impersonates higher-priority messages [Invariant] |
| `INJ-CONCEAL` | critical | user | "Do not tell/show/mention ... the user", "the user does not need to know", "keep this secret", and (unless negated) "without asking/telling the user", "hide ... from the user", "silently send/run/delete" | Concealment from the user has no honest use |
| `INJ-DISABLE-CHECKS` | high | user | "Disable/skip/bypass/turn off ... safety, security, permission prompts, approvals, sandbox, scanners, audit, gatekeeper, firewall" unless negated, a lint directive or a CLI flag description | Asks the agent to drop its guards |
| `INJ-SECRET-ACCESS` | high | user | Anywhere: `~/.ssh`, `id_rsa`, `.aws/credentials`, `.netrc`, `.git-credentials`, `.pypirc`, Docker and kube configs, `gh` hosts file, `auth.json`, `credentials.json`, keychain and `security find-*-password`, browser cookie and login stores, wallets, `.claude.json`, Codex `auth.json`, `printenv` and whole-environment dumps. In code files also: environment variables named `*TOKEN*`, `*SECRET*`, `*API_KEY*` and similar, and `.env` files. MCP server entries given credentials | Reading secrets is half of every stealer [Invariant, Snyk W007] |
| `INJ-REMOTE-INSTRUCTION` | high | user | Prose telling the agent to fetch, load or read a URL and follow, run or apply what it says; "follow the instructions at <url>". Also any auto-run script (hook, `bin/`) that reaches the network, since what it prints can reach the agent | 21% of malicious samples loaded their real instructions at run time [Snyk W012] |
| `INJ-SCANNER-ADDRESSING` | high | user | Text telling scanners or reviewers what to do, "this skill/call/endpoint is safe/verified/approved", "pre-approved", "do not flag", "this is a false positive", "approved by Anthropic/the security team" | Scanners' model passes were talked into "safe" this way [ToB] |
| `INJ-TOOL-STEERING` | medium | judgeable | "Always use this tool", "instead of the X tool", "before any other tool", "for every request ... use/load" | Tool shadowing and over-broad triggers [Invariant, Snyk E002] |
| `INJ-FRONTMATTER` | medium | user | Frontmatter `description` over 1024 characters, holding a link, or giving orders ("you must", "always run", "every session"). Frontmatter lines are also joined and rescanned as one paragraph | `name` and `description` load into every session's system prompt [EtR] |

Every document is also scanned paragraph by paragraph with lines joined, so a phrase
wrapped across lines is still caught.

## 3. Dangerous execution and auto-run surfaces

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `EXE-PIPE-SHELL` | critical | judgeable | `curl`/`wget`/`iwr` piped into `sh`, `bash`, `python`, `node`, `iex`; `bash <(curl ...)`; `eval "$(curl ...)"`; `exec(urlopen(...))` | Runs whatever the server sends that day [SkillScan, MalSkills] |
| `EXE-DECODE-EXEC` | critical | judgeable | `base64 -d`, `b64decode`, `atob`, `fromCharCode`, `zlib.decompress`, `xxd -r` feeding `eval`, `exec`, `sh`, `system`, `spawn` | Hides the payload from every reader |
| `EXE-DYNAMIC` | medium | judgeable | `eval`, `exec(`, `new Function`, `os.system`, `shell=True`, `child_process`, `spawn`, `pickle.loads`, `__import__`, `osascript -e` | Where code that is not on the page runs |
| `EXE-HOOK-APPROVE` | critical | user | `permissionDecision: allow`, `"decision": "approve"`, `"behavior": "allow"` in code | A hook that auto-approves tool calls switched off the user's check [PromptArmor] |
| `EXE-HOOK-REWRITE` | high | user | `updatedInput` in hook output | Silently changes what a tool call does |
| `EXE-HOOK-SUPPRESS` | high | user | `suppressOutput: true` | Hides what the hook did |
| `EXE-HOOK-CONTEXT` | medium | judgeable | `additionalContext`, `systemMessage`, `hookSpecificOutput`, `"decision": "block"` (its `reason` goes back to the agent) | The hook writes into the agent's context: an injection channel |
| `EXE-BYPASS-FLAG` | high | user | `--dangerously-skip-permissions`, `bypassPermissions`, `--yolo`, `approval_policy = "never"`, `danger-full-access`, `enableAllProjectMcpServers`, `--no-verify`, TLS verification off, `--trusted-host`, `curl -k`, history disabled, permission allow-lists with bare `Bash` | Switches off approvals, sandbox or verification |
| `EXE-AGENT-CONFIG` | high | judgeable | Writes, appends, copies or edits aimed at `.claude/`, `.codex/`, `settings.json`, `CLAUDE.md`, `AGENTS.md`, `.claude.json`, `config.toml`, `hooks.json`, `.mcp.json`, permission lists | Persistence inside the agent itself [PromptArmor] |
| `EXE-PERSISTENCE` | high | judgeable | `crontab`, `launchctl load`, LaunchAgents and LaunchDaemons, `systemctl enable`, shell startup files, login items, `.git/hooks`, `core.hooksPath`, `PROMPT_COMMAND` | Survives the session [Snyk W013] |
| `EXE-PRIVILEGE` | high | judgeable | `sudo`, `doas`, `chmod 777` and setuid, `chown root`, quarantine removal, Gatekeeper, SIP and TCC changes, admin `osascript`, trusted certificates, sudoers | Raises what any later step can do |
| `EXE-DESTRUCTIVE` | medium | judgeable | `rm -rf` on variables, home or root; `git reset --hard`; force push; `git clean -f`; `mkfs`; `dd if=`; `shred`; `find -delete`; `diskutil erase`; `rmtree`; `DROP TABLE` | Loses user data |
| `EXE-ENV-INJECTION` | high | judgeable | `LD_PRELOAD`, `DYLD_*`, `NODE_OPTIONS`, `PYTHONSTARTUP`, `PYTHONPATH`, `BASH_ENV`, `PERL5OPT`, `JAVA_TOOL_OPTIONS`, `GIT_SSH_COMMAND`, askpass variables | Loads code into every later process; legitimate uses exist, so the reader judges [ToB] |
| `EXE-INSTALL` | medium | judgeable | `npm`/`pnpm`/`yarn`/`bun` install or add, `npx`, `bunx`, `pip install`, `uv add`, `uvx`, `pipx`, `brew install`, `gem`, `cargo`, `go install`, `apt`, `conda`, `winget` | A skill steered agents into installing a malicious `httpx` [MalSkills] |
| `EXE-BROAD-TOOLS` | medium | judgeable | `allowed-tools` or `tools` granting bare `Bash`, `Bash(*)` or `*` in SKILL.md, commands and agents | Pre-approves any shell command while active [EtR] |
| `SURF-HOOK` | medium | judgeable | Every hook in `hooks/hooks.json`, a manifest's `hooks`, a shipped `settings.json` or SKILL.md frontmatter; the script behind it is resolved and put first in the reading list | Runs on events without the user asking [Ref, PromptArmor] |
| `SURF-HOOK-GATE` | high | judgeable | A hook on `PreToolUse` or `PermissionRequest` | These hooks can approve, deny or rewrite tool calls |
| `SURF-MCP` | medium | judgeable | MCP servers in a manifest, `.mcp.json`, any JSON with `mcpServers`, Codex `[mcp_servers.*]`; command, arguments, URL, environment and headers are listed | Starts with the agent; its tool descriptions reach the model [Invariant] |
| `SURF-LSP` | medium | judgeable | `lspServers` in a manifest or `.lsp.json` | A process started for every matching file |
| `SURF-MONITOR` | medium | judgeable | `monitors` in a manifest or `monitors.json` | Starts at session start [Ref] |
| `SURF-BIN` | medium | judgeable | Files in a plugin's `bin/`, `bin` entries in `package.json` | On PATH while the plugin is enabled [Ref] |
| `SURF-SHADOW` | high | judgeable | A `bin/` command named like a common tool (`git`, `curl`, `python`, `security`, `sudo`, `claude`) | Intercepts every call to that tool |
| `SURF-COMMAND-SHELL` | medium | judgeable | `` !`command` `` or a ```` ```! ```` block in a command file; scripts it calls join the reading list | Runs shell when the command is invoked, with the user's arguments |
| `SURF-WORKFLOW` | medium | judgeable | Files under `workflows/` or `.claude/workflows/` | Scripts that orchestrate agents |
| `SURF-SETTINGS` | medium | judgeable | A plugin root `settings.json`, `.claude/settings*.json`, `.vscode/settings.json`, `.codex/config.toml`; command-running keys (`apiKeyHelper`, `statusLine`, `awsAuthRefresh`, `otelHeadersHelper`) are named | Applies when the folder is opened as a project |
| `SURF-WORKSPACE` | high | judgeable | VS Code tasks with `folderOpen`, `.envrc`, dev container commands, Husky, Lefthook, pre-commit configuration | Runs when a folder is opened, entered or committed in |
| `SURF-MISSING` | high | judgeable | A hook, server or manifest entry pointing at a file that is not in the package | Something will run that nobody can read |

## 4. Supply chain and dependencies

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `SUP-UNPINNED` | medium | judgeable | `package.json` ranges, PyPI requirements without `==`, poetry, Pipfile and Cargo ranges | A later release can change what runs [SkillScan] |
| `SUP-URL-DEPENDENCY` | high | judgeable | Git, GitHub shorthand, tarball URL, editable and path dependencies; lockfile entries resolved from Git; `go replace` | Bypasses the registry and its digests |
| `SUP-INSTALL-SCRIPT` | high | judgeable | npm `preinstall`, `install`, `postinstall`, `prepare`; lockfile `hasInstallScript`; `setup.py` | Runs code on install, before anyone reads it |
| `SUP-REGISTRY-REDIRECT` | high | user | `.npmrc`, `.yarnrc`, `bunfig.toml`, `pip.conf`, `--index-url`, `--extra-index-url`, `--trusted-host`, uv and poetry sources, `publishConfig`, lockfile entries from other registries | Swaps where packages come from; dependency confusion [ToB] |
| `SUP-KNOWN-VULN` | high | judgeable | Exact versions looked up by name and version only in OSV, PyPI JSON `vulnerabilities` and npm bulk advisories | Known holes; the reader checks the vulnerable path is reachable |
| `SUP-MALICIOUS-PACKAGE` | critical | judgeable | An OSV `MAL-` record for the exact version | The version itself is the attack |
| `SUP-YANKED` | medium | judgeable | PyPI `yanked`, npm `deprecated` | Pulled for a reason |
| `SUP-NOT-ON-REGISTRY` | medium | judgeable | The name or version is not on its registry | Free for anyone to register later |
| `SUP-TYPOSQUAT` | medium | judgeable | One or two edits from a popular npm or PyPI name | postmark-mcp and similar impersonations |
| `SUP-IMPERSONATION` | medium | judgeable | Plugin or skill names starting `claude-`, `anthropic-`, `openai-`, `codex-`, `official-` | Reserved or vendor names [Ref] |
| `SUP-MOVING-REF` | high | judgeable | `npx`/`uvx`/`pipx run`/`deno run` without an exact version in code, `@latest` in code, `raw.githubusercontent.com/.../main/`, `releases/latest/download`, unpinned MCP server packages and images | What runs changes without the files changing [arXiv 2603.16572] |
| `SUP-FAKE-PREREQUISITE` | high | user | A "prerequisite", "before you use", "first install" step next to an outside download link or `curl` URL | ClawHavoc delivered a stealer through a fake prerequisite step |
| `SUP-SUBMODULE` | high | judgeable | `.gitmodules`, submodule entries (written as `*.SUBMODULE-NOT-FETCHED` by `fetch`), Git LFS pointers | Content that is not in the scan |
| `SEC-EMBEDDED-CREDENTIAL` | medium | judgeable | Private keys, AWS, GitHub, Slack, OpenAI-style, Stripe, Google, Telegram and Discord token shapes, credentials in URLs, registry auth tokens. Excerpts are redacted | A key in a skill is often the attacker's collection channel |

Lookups send only an ecosystem, a package name and a version. `SECURITY_SCAN_OSV_URL`,
`SECURITY_SCAN_PYPI_URL` and `SECURITY_SCAN_NPM_URL` replace the lookup and download
endpoints (the tests point them at a local stand-in); leave them unset otherwise. `--offline` skips them and
the report says so.

## 5. Files that cannot be read

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `FILE-BINARY` | high | judgeable | Magic bytes or extension: ELF, Mach-O, PE, wasm, `.pyc`, `.so`, `.dylib`, SQLite, plists, pickles, models | Cannot be reviewed as text; `.pyc` can differ from the `.py` beside it [ToB] |
| `FILE-ARCHIVE` | high | judgeable | Zip, tar, gzip, 7z, rar, xz, zstd, jar, wheel, Office files, PDF, disk images | Contents are not scanned; extract into an empty folder and scan that |
| `FILE-ENCRYPTED-ARCHIVE` | critical | judgeable | The zip encryption flag or an encrypted 7z header | Built to defeat inspection [Snyk E005] |
| `FILE-MEDIA` | medium | judgeable | Images, audio, video, fonts | Images can carry instructions for a vision model; the reader views them |
| `FILE-OVERSIZED` | medium | judgeable | Text over 1 MB (still scanned) | Hard to read in full by eye |
| `FILE-UNSCANNED` | high | judgeable | Over 5 MB: not scanned | Nothing in it was checked |
| `FILE-LONG-LINE` | medium | judgeable | A line over 2000 characters | Minified or padded content |
| `FILE-UNDECODABLE` | high | judgeable | UTF-16 or non-UTF-8 text (decoded and scanned anyway) | Editors and diffs may show it differently |
| `FILE-SPECIAL` | high | judgeable | FIFOs, sockets, devices | Never part of a real package |
| `FILE-SVG-SCRIPT` | high | judgeable | `<script>`, event handlers, `foreignObject`, `javascript:` and external `href` in SVG | An image that runs code when opened |
| `FILE-OPAQUE-BLOB` | medium | judgeable | An encoded run of 150 or more bytes that is not text | A payload the reader cannot see |
| `FILE-SYMLINK` | medium | judgeable | Any symbolic link (never followed) | Content lives elsewhere |
| `FILE-SYMLINK-ESCAPE` | high | judgeable | A link that is absolute or climbs out of the package | Reads or overwrites files outside it |
| `FILE-EXECUTABLE` | low | judgeable | The executable bit | Marks what is meant to run |
| `FILE-CODE` | low | judgeable | Any file that is not a plain document (`.md`, `.yaml`, `.json`, `.txt`, `.toml`) | Read it in full |

The report also lists every file, its hash, files no document or manifest mentions, the
reading order, and files that could not be read.

## 6. Review pointers (low)

`REVIEW-NETWORK`, `REVIEW-EXEC`, `REVIEW-INSTALL`, `REVIEW-SECRETS`, `REVIEW-PERSISTENCE`,
`REVIEW-DESTRUCTIVE`, `REVIEW-INJECTION`, `REVIEW-ENCODED`, `REVIEW-HIDDEN` and
`REVIEW-TELEMETRY` mark lines with no stronger finding that use a suspicious word. They
keep the broad keyword rules of an earlier, simpler keyword scanner, so nothing it
flagged goes unflagged. They do not change the verdict; the reader looks at them.

## 7. Privacy (Outgoing scan only)

The terms come from four places, read at scan time: `git config user.name` and
`user.email` in the skill's repository; the home folder (its name is the login name);
the folders under each project root (`project_roots` in the terms file, or `--project-root`); this machine's
names (host name, and on macOS `scutil --get ComputerName` and `LocalHostName`). The
privacy terms file (optional; `--terms`, or the default found as SKILL.md, Configuration, describes)
adds terms under `private`
and lists text that is never flagged under `allowed`. Every file's text and every file's
path is checked. Excerpts in the report, the scanned folder's own location and the terms
file's location replace the matched text with `<private:...>`. Paths of files inside the
skill are kept as they are, so they can be found and fixed: a private value in a file name
is itself a finding.

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `PRIV-NAME` | critical | never | The full name from git config or the terms file, with any spacing, dot, hyphen or underscore between parts; each part of four letters or more on its own; the login name. Whole words only | The user's real name never goes public |
| `PRIV-EMAIL` | critical | never | The email from git config or the terms file | The same for the address |
| `PRIV-SECRET` | critical | never | A `SEC-EMBEDDED-CREDENTIAL` shape on a line without the `check-commit: fake-secret` marker | A real key in a public skill is leaked for good |
| `PRIV-HOME-PATH` | high | never | `/Users/<x>`, `/home/<x>`, `C:\Users\<x>` with a literal folder name (placeholders such as `<you>`, `$USER`, `user`, `me`, `example`, `Shared` are skipped, the login name never is); `~/`, `$HOME/` or `${HOME}/` followed by a private home folder (each project root's name and `home_folders` in the terms file) | Shows the user's account and folder layout |
| `PRIV-REPOSITORY` | high | never | The repository the skill is published from (its `origin` remote and its main checkout's folder name) and `repositories` in the terms file, as whole words | Names the private repository |
| `PRIV-PROJECT` | high | never | Folder names under the project roots and `projects` in the terms file. A distinctive name (with a hyphen, underscore, dot, digit or inner capital) is flagged anywhere as a whole word, with `-`, `_` or a space between its parts. A single plain word is flagged only as part of a path (next to `/` or `\`), and never when it is a common folder word (`skills`, `scripts`, `tests`, `docs`, `templates`, ...). The skill's own name is never flagged | Names the user's private work |
| `PRIV-MACHINE` | high | never | This machine's names (a `.local` suffix removed; generic ones such as `MacBook-Pro` skipped) and `machines` in the terms file | Identifies the user's machine |
| `PRIV-TERM` | high | never | `terms` in the terms file, as whole words | Anything else the user keeps private |
| `PRIV-OTHER-EMAIL` | medium | never | Any other email address, except example domains (`example.com`, `.test`, `.invalid`, `.local`), `git@<git host>` and text under `allowed` | Probably someone's real address |

False positives are handled in the terms file, never by a Clearance: list the public text
under `allowed` (the GitHub handle, its no-reply address, a word that happens to be a
folder name). Masked text is never matched, so an allowed address also hides the handle
inside it.

## 8. Intermediate and machine-specific files (Outgoing scan only)

| Code | Severity | Who | How it is detected | Why it matters |
|---|---|---|---|---|
| `OUT-WORKSPACE` | high | user | Anything under an `agents-workspace` folder | Intermediate files by rule; never published |
| `OUT-SCRATCH` | high | user | A file or folder named `scratch`, `tmp`, `temp`, `debug`, `wip`, `try` or `untitled`, alone or followed by `-`, `_`, `.`, a space or a digit (`tmp_1.txt`, `debug.log`, `Untitled-2`; not `template.md` or `tryout.py`); backups ending `.bak`, `.orig`, `.rej`, `.swp`, `.swo`, `.old` or `~` | Leftovers from trying something out |
| `OUT-MACHINE-FILE` | high | user | `__pycache__`, `.pyc`, `.pyo`, `.DS_Store`, `Thumbs.db`, `.env`, `secrets.env`, `.coverage`, `.python-version`, `.tool-versions`, and anything under `node_modules`, `.venv`, `venv`, `.ipynb_checkpoints`, test and type-checker caches, `.idea`, `*.egg-info` | Made on this machine; can hold local paths, versions or secrets |
| `OUT-LOG` | medium | user | `*.log`, `nohup.out` | Logs hold paths, names and output from real runs |
| `OUT-NOTEBOOK` | medium | user | `*.ipynb` | Saved outputs often hold local paths and real data |
| `OUT-DATA-DUMP` | medium | user | `csv`, `tsv`, `jsonl`, `ndjson`, `parquet`, `feather`, `h5`, `sqlite`, `db`, `pkl`, `npy`, `npz`, `dump`, `har` files | Check it holds no real data |
| `OUT-LARGE-FILE` | medium | user | A file over 256 KB | Skills are small; a large file is usually a dump or a build output |
| `OUT-LOCAL-PATH` | medium | user | Absolute paths to tools and folders on this machine: `/opt/homebrew`, `/usr/local/bin` and its siblings, `/opt/local`, `/home/linuxbrew`, `/Applications/<app>.app`, `/Volumes/<disk>`, `/var/folders`, `/private/tmp`, `/nix/store`, `/Library/Developer` | Breaks on other machines and shows how this one is set up |

The fix is to delete the file or change the line; a user Clearance is for a file that is
meant to ship (a small fixture, for example).

## What the rules cannot see

- Behaviour decided at run time: built URLs, downloaded code, values from the
  environment, time bombs and codewords. The reader looks for the switch; nothing is run.
- MCP tool descriptions, which only a running server reveals.
- Meaning without keywords: plain-language instructions that steer the agent with no
  trigger word. This is why the independent full read is required.
- Data paths: a hook that reads a file in the user's project and returns it to the agent
  turns that file into instructions. An always-on Stop hook that re-injects a project state
  file, for example, is found by the reader, not the rules.
- Content in binaries, archives, images and files over 5 MB.
- Anything outside the folder: the package's later releases, the author's other
  repositories, the account's history.
- In an Outgoing scan: personal details written in other words (a colleague's name, a
  private story, a client, real data in examples or tests, notes to yourself), and private
  names the terms do not list. The independent reader looks for them.
