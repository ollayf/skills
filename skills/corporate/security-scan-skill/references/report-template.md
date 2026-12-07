# Report template

Fill every section. Write "none" rather than leaving one out. Quote at most a short excerpt
from the scanned files, never a secret, and write invisible characters as `<U+XXXX>`.

```markdown
# Incoming scan: <name>

**Verdict: SAFE | NEEDS YOUR DECISION | DO NOT INSTALL**

<One or two sentences: the main reason, in plain words.>

| | |
|---|---|
| What | <skill / plugin / MCP server / package>, <name> |
| Source | <owner/repo, registry name or local folder> |
| Version | <commit and tree hash, or package version and digest; say "SHA-1 only" when the fetch record has a digest_warning> |
| Files | <n> files, <bytes>; content digest `sha256:<...>` |
| Config | <terms file (Outgoing) and Clearances file used, as the report's Config line shows, or none> |
| Scanned | <date>, security-scan-skill <version>; rules verdict <...>; independent read: done / not run |

## Needs your decision

1. **<host or finding>** (`<code>`, `<file>:<line>`)
   - What it does: ...
   - What could leave, and to where: ...
   - What its documents claim: ...
   - My recommendation: ...
   - Question: Clear `<host>` for `<files>` of `<source>` at this version? (yes / no)

## Findings, most serious first

| Severity | Code | Where | What | Reader |
|---|---|---|---|---|
| ... | ... | `file:line` | ... | confirmed / benign: `file:line` evidence / false positive / cannot tell |

## Outbound

| Host | Where | What is sent or fetched | Declared | Cleared |
|---|---|---|---|---|

## Claims against behaviour

| The documents say | The files do | Agrees |
|---|---|---|

## Auto-run surfaces

| Kind | Trigger | Runs | Read in full |
|---|---|---|---|

## Dependencies

| Package | Version | Pinned | Known vulnerabilities | Install scripts |
|---|---|---|---|---|

## Live settings checked

| Claim | Command run | Live value |
|---|---|---|

## Could not verify

- <always at least: behaviour at run time; anything unread; lookups not run>

## Scanned version record

<Where it was written (for example a dependency pin file, a notes file beside a vendored
copy, or a plugin recipe) and the exact values.>
```

## Outgoing scan

Use the same template with these changes:

- Title `# Outgoing scan: <skill>`; verdict **READY TO PUBLISH | FIX BEFORE PUBLISHING |
  NEEDS YOUR DECISION | DO NOT PUBLISH**.
- In the table, What is `skill, <name>`, Source is `own:<name>` and Version the commit the
  skill was scanned at.
- Add `## Privacy` right after the summary: each `PRIV-` finding and each privacy finding
  from the reader, with file, line and category, and what to change. Never write the
  private value; write `<private:name>` (or the category) as the report does.
- Add `## Intermediate files`: each `OUT-` finding, and whether to delete the file or ask
  the user to clear it.
- Leave out Live settings checked unless the skill makes a claim about an installed app,
  and replace Scanned version record with the commit, content digest, date and verdict, for
  whoever publishes the skill.
