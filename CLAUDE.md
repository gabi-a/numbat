# NuMBAT – notes for Claude

## Git: keep every repo up to date

Always keep git current after making changes, in every repo touched, not just this one:

- `/home/gabi/NuMBAT` (origin: gabi-a/numbat)
- `drivers/SynthNVProDriver` (origin: gabi-a/SynthNVProDriver)
- `drivers/sync_board` (origin: kmpape/sync_board, shared with a colleague; our work goes on branch `numbat`; pull before working)
- `drivers/korad_kwr` (local only, no remote yet: commit, nothing to push)

Rules:

- Commit when a change is complete and working, in logical, self-contained commits with clear messages. Don't leave finished work uncommitted at the end of a task.
- Commit only what you changed; don't sweep in unrelated uncommitted work. Mention any unrelated changes still in the tree.
- Sync regularly: `git pull --rebase` before starting work in a repo, `git push` after committing.
- When a driver repo changes, check whether NuMBAT needs a matching commit (README, scripts, `uv.lock`).
- Never commit secrets, large raw data dumps or `temp/` scratch files.
