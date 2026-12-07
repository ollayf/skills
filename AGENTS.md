# skills

A public plugin marketplace: two plugins, `corporate` and `personal`, each listing its
skills in `skills/<section>/.claude-plugin/plugin.json`.

- Skills are not edited here. They are published from a private source by the
  `publish-skill` workflow, which runs an outgoing privacy and security scan and an
  independent read first. A change made here directly would be overwritten.
- Each skill added or updated is one commit on its own branch (`feat/<skill>`,
  `fix/<skill>`, `chore/<skill>`), landed on `develop` by rebase then fast-forward.
  `main` changes only through a pull request from `develop`, merged by the owner.
- Every change to a plugin's skills bumps that plugin's `version`, so installed copies
  update.
- Commits use the public identity `ollayf <62301945+ollayf@users.noreply.github.com>`.
- Intermediate files go in `agents-workspace/`, which is ignored.
