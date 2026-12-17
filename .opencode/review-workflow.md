# CloneGram — PR review workflow (this project only)

**Scope: this project/repository only.** This is not a global OpenCode rule and
does not apply to other projects or worktrees outside CloneGram. The workflow is
loaded via `.opencode/opencode.jsonc` (`instructions`), not `AGENTS.md`.

Before merging any PR in this repository:

1. Open the PR and wait for CI checks.
2. Launch the project-local `pr-reviewer` subagent (`.opencode/agents/pr-reviewer.md`)
   to review the PR/diff. It is read-only and must not edit, commit, push or merge.
3. Address valid findings, add/update tests, rerun local tests/lint and CI.
4. Only then merge.

Never include secrets (`bot.token`, `.env`, `env`, access keys or credentials) in
backups, diffs or reports. The reviewer must never read or expose them.
