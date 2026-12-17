# CloneGram project instructions

## Default PR review (this project only)

Before merging any PR in this repository:

1. Open the PR and wait for CI checks.
2. Launch the project-local `pr-reviewer` subagent (`.opencode/agents/pr-reviewer.md`)
   to review the PR/diff. It is read-only and must not edit, commit, push or merge.
3. Address valid findings, add/update tests, rerun local tests/lint and CI.
4. Only then merge.

This workflow is project-scoped (not global). Never include secrets
(`bot.token`, `.env`, `env`, access keys or credentials) in backups, diffs or
reports.
