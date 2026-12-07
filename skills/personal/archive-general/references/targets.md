# Storage targets

Filesystem targets use a mounted/local path. Direct Google Drive API targets use a pinned account, folder ID and remote marker; see [google-drive-api.md](google-drive-api.md). The two Google modes have different guarantees and never migrate implicitly.

```sh
S=<skill-directory>/archive.py
python3 "$S" target add my-ssd --root "/Volumes/<SSD name>/Archives" --kind local --removable --default
python3 "$S" target add icloud --root "$HOME/Library/Mobile Documents/com~apple~CloudDocs/GeneralArchives" --kind icloud
python3 "$S" target add google --root "/actual/mounted/Google Drive/folder/GeneralArchives" --kind google-drive
python3 "$S" target list
python3 "$S" target doctor my-ssd
python3 "$S" target use my-ssd
python3 "$S" --target my-ssd --repo /path/to/project sync data/old/
```

Use an existing provider mount, and choose a new empty archive subfolder. The command refuses an unmarked nonempty directory, a symlink root, a home/volume/filesystem root, an existing name bound to another directory, or a different existing marker. A native iCloud target must be in the actual iCloud Drive directory.

Machine-local configuration is `~/.config/archive-general/targets.json` (or `$ARCHIVE_GENERAL_CONFIG`); `setup` shows what it holds. The archive root contains `.archive-general-target.json`. The target descriptor is saved in each new project's manifest and mirrored with its records. A disconnected drive must not cause creation of a lookalike folder on the internal disk. The marker and, for external disks on macOS, mounted volume UUID are validated repeatedly. Losing/replacing the marker is a refusal; do not generate a replacement over existing archive data.

Changing the default affects new projects only. A bound project selects its recorded target even if another target is the new default. An explicit conflicting target is refused. Moving a drive to a differently named mount or relocating an archive to a different target requires deliberate reconciliation; the tool does not guess or migrate on a default change.

To send part of a project to another target, make that folder a nested scope: `scope add FOLDER --to TARGET` (3.3+). The folder gets its own index bound to TARGET; the project's index and its existing records stay where they are. A scope is never created over files the parent already archived, and the binding of either index never changes afterwards. Its emptied folders park in the project's `_archive/<scope path>/` (3.4+), so parked structure stays in one tree.

Local targets have no automatic raw-file size limit. Explicit `--pack` uses split zstd parts; FAT32 targets have a conservative filesystem file-size bound. iCloud targets retain the conservative 49,000,000,000-byte raw limit from the prior engine. `ARCHIVE_GENERAL_FILE_LIMIT` and `ARCHIVE_GENERAL_PART_SIZE` can configure limits; use small values only in isolated tests.

ExFAT may synthesize permissions, round timestamps, and store metadata in paired AppleDouble files. The manifest keeps original file metadata independently. The tool checks file bytes, not the fiction that an ExFAT archive copy enforces POSIX read-only permissions. For filesystems without exclusive atomic rename, publication uses O_EXCL/mkdir, streaming copy, hash checks, fsync and a recovery receipt. Interrupted nonempty directory publications with uncertain contents remain for inspection rather than being recursively erased.

For iCloud, macOS upload status and eviction use the included Swift helper. For Google Drive, upload state remains unknown and eviction is refused/unsupported. A Google Drive folder can hold a verified filesystem copy before the Drive app completes remote synchronization. Report this difference, and never promise off-device durability from local copy success.

`ARCHIVE_GENERAL_CONFIG`, `ARCHIVE_GENERAL_ROOT`, and the other `ARCHIVE_GENERAL_*` environment overrides are useful for isolated tests. Old `ICLOUD_ARCHIVE_*` overrides remain compatible. Do not use a test override to bypass a real target's identity checks.

The fault-injection variables (`ARCHIVE_GENERAL_FAULT`, `ARCHIVE_GENERAL_RACE_FILE`, `ARCHIVE_GENERAL_BREAK`, `ARCHIVE_GENERAL_FAKE_PENDING` and their `ICLOUD_ARCHIVE_*` names) are test hooks for the engine's own test suite. They stop the engine mid-operation or fake a state on purpose, and the engine ignores them unless `ARCHIVE_GENERAL_TEST_HOOKS=1` is also set, which only the test suite does. Never set either on a real archive.

## Machine-local settings

`settings.json`, beside the target configuration, holds optional preferences for this machine. `archive.py setup` shows it with the changes it would make and writes it only with `--apply`; it keeps keys it does not change. Format 1, every key optional:

```json
{
  "format": 1,
  "registry_scan_folders": ["~/projects"],
  "lock_dir": "~/.claude/locks",
  "google_drive": {"destination": "...", "folder_id": "...", "target": "...", "account": "...", "credential_remote": "...", "readonly_remote": "...", "approved": "YYYY-MM-DD", "approval": "..."}
}
```

- `registry_scan_folders`: folders `registry --scan` walks when given none (`setup --registry-scan-folder DIR`). With none saved, `registry --scan` refuses without folder arguments.
- `lock_dir`: folder for the per-project lock files. Default `~/.claude/locks`; the `ARCHIVE_GENERAL_LOCK_DIR` environment variable overrides the setting. Every process archiving the same project must use the same folder, so change it only while no archive command runs.
- `google_drive`: the approved direct-Drive destination; see [google-drive-api.md](google-drive-api.md#saved-default-destination).

The file is private (mode 600). A file the engine cannot read, or a malformed value, stops archive commands until it is fixed; `setup` still reports it.

Literal ._ path components and files with an ordinary ._ sibling stay local. This avoids macOS/ExFAT metadata aliasing; rename such user files deliberately before archiving rather than bypassing the guard.
