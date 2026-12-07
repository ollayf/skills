---
name: archive-general
description: Archive named project files to a registered SSD, external disk, local folder, iCloud Drive folder or Google Drive folder/API; read, restore, verify, import and upgrade them through one checked engine. Use for archiving, freeing project space, restoring archived files, selecting a storage drive, investigating interrupted archives, importing old archives, or upgrading their format and parked-folder layout. Supports older ICLOUD indexes. Cloud upload and eviction capabilities depend on the selected provider.
metadata:
  version: 3.7.0
---

# Archive General

Use the one engine for all capabilities. Never move archive data, edit records, or clean up an archive by hand. Preserve the recorded target and agreed project-relative folder hierarchy; ask before acting if a destination or layout choice is unclear.

`<skill-directory>` is the folder holding this `SKILL.md`.

```sh
S=<skill-directory>/archive.py
python3 "$S" setup [--apply]               # what is configured and missing; optional settings
python3 "$S" target list
python3 "$S" target doctor                 # validates the current target
python3 "$S" --target NAME sync PATH...
python3 "$S" status [PATH...] [--deep]
python3 "$S" read PATH [--head N | --full]
python3 "$S" restore PATH... [--into DIR]   # --into: restore to DIR/<path> instead of the project (moves)
python3 "$S" retarget NAME --plan           # whole emptied Drive project -> registered SSD, same paths
python3 "$S" list [PATH...]
python3 "$S" verify [--fix]
python3 "$S" tidy [PATH...] [--plan]
python3 "$S" registry [--scan [DIR...]]   # no DIR: the saved registry_scan_folders
python3 "$S" upgrade [PATH... | --all] [--plan]
python3 "$S" import FOLDER --kind mirror|split [--manifest CSV] [--plan]
python3 "$S" upload-status
python3 "$S" evict
python3 "$S" version
python3 "$S" scope add FOLDER --to TARGET [--plan]   # this folder archives to another target
python3 "$S" scope list
python3 "$S" scope remove FOLDER [--plan]   # retire an emptied scope
```

Global `--target NAME` and `--repo DIR` go **before** the command. Paths belong to the current directory or may be absolute. Check the printed `repo:` and target before acting. Root discovery uses the nearest ancestor holding a nested-scope marker (`ARCHIVE.scope.json`), else the highest ancestor with `ARCHIVE.md`/its manifest or older `ICLOUD` maps, then Git's root, then the highest ancestor with `CLAUDE.md`.

## First-time setup

Run `setup` once on a new machine, and whenever a command says something is missing. It prints the registered targets and the default for new projects, then the optional settings file and the changes it would make; nothing is written without `--apply`. Targets are registered with the `target` commands (`setup` points to them). The settings file is `settings.json` beside the target configuration (`~/.config/archive-general/`, or the folder of `$ARCHIVE_GENERAL_CONFIG`). Every key is optional:

- `registry_scan_folders`: folders `registry --scan` scans when given none (`--registry-scan-folder DIR`, repeatable). With none saved, `registry --scan` needs folder arguments.
- `lock_dir`: where the engine keeps its lock files (`--lock-dir DIR`; default `~/.claude/locks`; `ARCHIVE_GENERAL_LOCK_DIR` overrides it). Change it only while no archive command runs.
- `google_drive`: the approved Google Drive destination (`--drive-destination`, `--drive-folder-id`, `--drive-target`, `--drive-account`, `--drive-credential-remote`, `--drive-readonly-remote`, `--drive-approval`). See below.

`--clear KEY` removes a setting. Show the plan, and apply only what the user asked for. A settings file the engine cannot read stops archive work until it is fixed; `setup` still shows it.

## Select a drive

**Saved Google Drive destination.** The user's approved default Drive destination and expected account are machine-local settings, kept outside this skill: the `google_drive` entry of `settings.json` in the engine's configuration folder (`~/.config/archive-general/settings.json`, or beside `$ARCHIVE_GENERAL_CONFIG` when that is set). It names the `destination` folder, its `folder_id`, the registered `target` (direct API), the expected `account` and the `credential_remote` profile; `setup --drive-...` writes it once the user has approved the destination. When the entry exists, reuse that destination for future Google Drive archive requests rather than asking for its name or location again; report it as the target used. Preserve existing project bindings and the machine's default target; this preference does not authorize migrations. With no entry, ask the user for the destination and account. See [the saved destination](references/google-drive-api.md#saved-default-destination).

Read [references/targets.md](references/targets.md) when registering, choosing or diagnosing storage.

For Google Drive access checks, first read [references/google-drive-api.md](references/google-drive-api.md#local-rclone-access). The engine uses the local rclone authorization (the saved `credential_remote`) even when no Drive connector is exposed, so every agent on this machine (for example Claude Code, and Codex if you also use it) can use it. Verify the live account before any writes; it must equal the saved `account`.

- A target has a name, kind, root and identity marker. External volumes also have a pinned volume UUID. Target validation happens before archive operations and repairs. An offline drive, wrong UUID or missing/mismatching marker is a refusal, never permission to create a fallback directory or drop records.
- `target use NAME` changes the default for **new** projects. Existing projects stay bound to the target in their manifest. A conflicting explicit target is refused; changing a default does not migrate data.
- Each index lives on one target. Do not split one index across drives. Existing iCloud archives remain where recorded.
- **Different targets inside one project: nested scopes (3.3+).** `scope add FOLDER --to TARGET` marks a folder of the project (writes `FOLDER/ARCHIVE.scope.json`); that folder then keeps its own `ARCHIVE.md`/manifest bound to TARGET while the rest of the project stays on its recorded target (e.g. most of a project on Google Drive, `p3/` on the SSD). Run commands from the project root as usual: paths inside the folder are routed to its scope (`scope:` line on stderr); one command may not name paths in two scopes. The parent's sync, tidy, status and verify never enter a nested scope, and never park a folder that holds one. Emptied folders of a scope park in the **project's** park at `_archive/<scope path>/…` (3.4+; recorded as `park_root` in the marker), so the project keeps one parked tree; the parent never moves, counts or removes that part. `_archive/<scope path>/x` (or `../_archive/<scope>/x` from inside the scope) is routed to the scope like its real path. Scopes made by 3.3.x keep parking inside themselves. `scope add` refuses a folder whose files the parent has already archived (restore first), a parent that still keeps folders in place (run its `upgrade --plan` first), and checks the new target is online. Never create, edit or delete the marker by hand; pre-3.3 runtimes do not see nested scopes, so use 3.3+ on such projects.
- **Local / SSD:** a verified destination and durable record precede local removal. These targets make no network calls, so no cloud upload or eviction applies. Report actual disk-free change; space reclaimed can differ from nominal file size.
- **iCloud:** check `upload-status` and request `evict` only after upload is reported complete. This Mac may hold the only bytes until upload finishes. Check at bounded intervals for about ten minutes; if still pending, report and stop.
- **Direct Google Drive API:** read [references/google-drive-api.md](references/google-drive-api.md) for setup, account identity and recovery. Use a separate `google-drive-api` target and format-3 receipts. Upload resumably, verify cloud size/SHA-256 (download-and-hash if absent), durably save local and verified cloud maps, then recheck and remove the original. Retain the agreed `repos/`, `files/`, `.big/`, `.versions/` and parked-folder hierarchy. Direct mode needs no mounted-folder eviction. Existing filesystem targets never migrate implicitly.
- **Google Drive folder (`google-drive`):** operates through a mounted/synced filesystem folder. File copy/read/restore and hashes work there. Remote upload confirmation and automatic eviction are **unsupported**; report upload as unknown and direct the user to Drive's sync status. Never claim cloud durability or reclaimed cache space from a successful filesystem copy.
- ExFAT does not enforce normal Unix permissions or retain nanosecond times in the archive. Original file mode and mtime are stored in records and reapplied on restore where the destination supports them. APFS-compressed files copy to such targets without macOS's compression flag, which only describes how the Mac stored the bytes. Genuine paired AppleDouble `._` files are filesystem metadata; ordinary similarly named user files and their conflicting siblings stay local with a reserved-name refusal/skip, because macOS/ExFAT can otherwise consume them.

## Archive and sync

1. Act on paths the user named. For “clean up this repo”, inspect and ask which paths; do not invent an archive scope.
2. Read project instructions. On a matching no-delete refusal, quote the rule. Use `--allow-protected` only after an explicit user override. Existing authorization for the same scope is sufficient; do not ask repeatedly.
3. Run `status` if the scope is already archived. Use `sync` for new files. Files changed since the archived version remain local unless the user approves `--update`; show the changed list first. Updated old copies are retained in `.versions/`.
4. Report skipped live files and kept folders. Never lower `--min-age` to bypass a running job. Recent mtime, known open handles, busy markers and database sidecars can skip a file.
5. Relay the SUMMARY and any refusals or post-check problems. Report the target/path, copy verification, provider-specific upload state and actual space result.
6. A `REFUSED` line does not mean nothing moved. Files verified before the refusal are already archived and their originals removed. Check `status` and `ARCHIVE.md` before reporting what happened. Keep each run's output in its own log file; never overwrite an earlier run's log with a retry.
7. A directory the engine cannot read (macOS privacy-protected folders such as `~/Movies/TV` or a Photos library) can stop the run after files were copied, and `--exclude` does not avoid that scan. Ask the user to grant Full Disk Access to their terminal app and restart it, then rerun `status` and finish with `tidy`.
8. Finish every `sync` and `restore` with the tidy step under **Folders**.

Large runs hold the project lock in batches of about 10 seconds, reusing the loaded maps inside a batch and pausing briefly between batches so other agents can get in. Any error rereads the maps from disk. The engine copies through temporary outputs, checks hashes, writes and fsyncs each record, then removes the working file. On filesystems without atomic no-replace rename, an exclusive verified copy and publication journal preserve recoverable state. A failed or interrupted copy can leave known partials for `verify`; do not delete them manually.

## Move an archive to a new place or target (3.5+)

Moving archived files (a new folder layout, or another target such as Google Drive → SSD) never goes through the project and never edits maps by hand. Read [references/recovery-and-upgrade.md](references/recovery-and-upgrade.md#move) and show the plan first. In short: `restore PATHS --into STAGING` on the destination drive (each file is verified, then its old archive copy and record are consumed; empty parked folders of those paths are retired), then `import STAGING --kind mirror --manifest MOVE.csv` from the new location, where the CSV maps each staged file to its new path and carries its original `sha256`, `mode` and `mtime_ns` from the old index. Finish with `scope remove` for emptied scopes, `verify` and `status` on both sides.

For a whole direct-Drive project that keeps the same project root and relative paths, empty it with `restore --into`, run `retarget NAME --plan`, then `retarget NAME` before importing. This changes only an empty binding and preserves the default and cloud history. A pending operation normally refuses the change. `--cancel-unstarted` may retire an explicitly identified upload intent only if no cloud objects were allocated and its original still exists locally; it never archives or removes that original. An interrupted retarget resumes through the engine before the next non-plan command. Formats 2 and 3 and their layouts are unchanged.

For large direct-Drive moves, `restore PATHS --into STAGING --batch-size 16 --jobs 4` checks independent staging copies in parallel, commits their local/cloud maps together, then retires only the committed cloud objects with the existing identity and checksum checks. Per-file journals make the same `restore` command resumable; retain its staging path and pass only still-recorded or pending-restore paths on a retry. A failed batch keeps its unconsumed cloud copies. Ordinary restores retain their sequential default.

## Read and restore

- A missing project file may be archived. Check the owning project's `ARCHIVE.md`/manifest, older `ICLOUD` maps, registry and any older cleanup manifest before saying it is gone.
- `read` normally prints the archived raw file's location; open that path to read it. This does **not** restore it.
- For compressed files use `read --head N` for a sample. Part-hash checks can download/cache compressed parts. A full decompression above 10,000,000,000 original bytes requires `--full` and enough local space. A cached full-read temp copy is reused by size; it is not a fresh audit.
- Restore only when requested. A folder restores the archived entries below it; one file leaves its archived siblings alone. A v1 directory must be restored as the whole entry. Existing local destinations are refused.
- A successful restore verifies bytes, restores recorded file metadata, removes the active archive copy/record, saves the maps, then repairs parked folder structure. Direct Drive moves consumed cloud objects to Trash only after the returned file and maps are verified. It is not a copy-only operation.

## Folders

Eligible emptied folders are parked at `_archive/<same path>` inside the project. This holds structure and Finder metadata, not the archived file bytes. Read/restore/list/status accept the equivalent path under the park prefix.

**Tidy step.** After any `sync` or `restore`, and always after a refused or interrupted run, run `status`. Each `[unparked]` line is a folder the run did not park or bring back. Run `tidy --plan`, show the plan, then run `tidy` within the scope the user already authorized, and recheck `status` until no `[unparked]` line remains. Tidy moves only folder structure, never file bytes. Report folders it kept in place and why.

- A `.keep` file pins a folder and is never archived. Files still in use, recent/external folder changes, inbound symlinks and exclusions can keep folders in place.
- The mover uses mkdir/rmdir and never sweeps normal files into the parked tree. A file arriving during a move prevents rmdir.
- If the project already uses `_archive/` for real files, report the reason; do not take it over. A planned upgrade can choose another plain `--park-dir` name.
- Old checkouts keep folders in place until the upgrade's park step. Use `tidy --plan` for a checkout that is already configured for parking. Never create, move or delete parked folders by hand.

## Verify, recover, upgrade and import

Read [references/recovery-and-upgrade.md](references/recovery-and-upgrade.md) for these less frequent operations.

- After interruption, run `verify`, explain the findings, then use supported `verify --fix` repairs. It can remove verified duplicate/temporary output, repair publication receipts, drop stale records when the local file survives, rewrite maps and finish a half-upgrade. It does not choose between differing/unknown copies.
- A target-identity or offline refusal must be resolved by reconnecting the correct drive. Do not “repair” a disconnected archive as missing data.
- For upgrade/import show `--plan` before changes and honor any explicit approval already given for that scope. With no such authorization, show the plan and ask.
- Never alter a foreign CSV's MD5 to make import pass. A named `--accept-mismatch PATH` requires approval of that particular current file and records both MD5s.
- `read|restore --via-history PATH` runs the frozen release that wrote the record, after checking its files against that release's SHA256SUMS. Missing old releases cannot be fabricated. Format-2 and format-3 records carry the version that actually wrote them.

## Maps, versions and tests

New projects use `ARCHIVE.md` and `ARCHIVE.manifest.jsonl`; legacy projects retain their `ICLOUD` filenames. The archive mirrors the manifest; `registry/` lists archives on the selected target. Do not hand-edit these files. Human prose above the first index table is preserved; leave the Root and park-setting lines intact.

Locks coordinate participating writers on one Mac, not independent Macs or arbitrary file editors; every writer must use the same lock folder (`lock_dir`). Hashes detect changes against a trusted record; they do not encrypt files or authenticate an attacker-rewritten manifest. See [references/safety.md](references/safety.md) for boundaries and checks, and for what the engine records about this machine and uploads.

Ideas discussed but not built (such as zip mode for folders with many files) are in [references/future-ideas.md](references/future-ideas.md); they are not current behaviour.

After engine changes, test against disposable targets before relying on it. Released snapshots, where kept, are frozen with SHA256SUMS and never rewritten.
