# Initial validation — 2026-10-05

- The offline integration tests passed, including synthetic secrets in the index,
  cleaned working copies, redaction, untracked/ignored files, merge conflicts,
  binary/oversized coverage gaps, symlink handling, unusual filenames, read-only
  behavior, changing inventory, and a disabled-detector mutation guard.
- Two agent scenarios each ran with and without the skill: staged credential
  after working-copy cleanup, and a clean greeting change with documented tests.
  Both variants passed 10/10 report/snapshot assertions. These cases establish
  expected behavior, not superiority over baseline or broad agent reliability.
- Credential redaction and original file/index preservation were independently
  checked. Agent execution claims were graded from reports; full transcripts,
  timing, and token measurements were unavailable.
- Skill frontmatter validated.

The saved agent reports and assertion results are kept outside the skill. Rerun
`scripts/run_evals.py` to verify the scanner, and use `scripts/grade_evals.py` to
recheck saved agent reports and fixture snapshots.
