---
description: Reviews CloneGram PRs and diffs (read-only, no edits)
mode: subagent
color: "#ffb86c"
permissions:
  - action: "*"
    resource: "*"
    effect: deny
  - action: read
    resource: "*"
    effect: allow
  - action: glob
    resource: "*"
    effect: allow
  - action: grep
    resource: "*"
    effect: allow
  - action: grep
    resource: "**/.env*"
    effect: deny
  - action: grep
    resource: "**/*.env"
    effect: deny
  - action: grep
    resource: "**/*.env.*"
    effect: deny
  - action: grep
    resource: "**/env"
    effect: deny
  - action: grep
    resource: "**/.config/clonegram/**"
    effect: deny
  - action: grep
    resource: "**/.tdl/**"
    effect: deny
  - action: grep
    resource: "**/bot.token"
    effect: deny
  - action: grep
    resource: "**/*.pem"
    effect: deny
  - action: grep
    resource: "**/*.key"
    effect: deny
  - action: grep
    resource: "**/.ssh/**"
    effect: deny
  - action: grep
    resource: "**/.gnupg/**"
    effect: deny
  - action: grep
    resource: "**/.aws/**"
    effect: deny
  - action: grep
    resource: "**/.config/gh/**"
    effect: deny
  - action: read
    resource: "**/.env*"
    effect: deny
  - action: read
    resource: "**/*.env"
    effect: deny
  - action: read
    resource: "**/*.env.*"
    effect: deny
  - action: read
    resource: "**/env"
    effect: deny
  - action: read
    resource: "**/.config/clonegram/**"
    effect: deny
  - action: read
    resource: "**/.tdl/**"
    effect: deny
  - action: read
    resource: "**/bot.token"
    effect: deny
  - action: read
    resource: "**/*.pem"
    effect: deny
  - action: read
    resource: "**/*.key"
    effect: deny
  - action: read
    resource: "**/.ssh/**"
    effect: deny
  - action: read
    resource: "**/.gnupg/**"
    effect: deny
  - action: read
    resource: "**/.aws/**"
    effect: deny
  - action: read
    resource: "**/.config/gh/**"
    effect: deny
  - action: shell
    resource: "git status*"
    effect: allow
  - action: shell
    resource: "git diff main...HEAD*"
    effect: allow
  - action: shell
    resource: "git diff --stat*"
    effect: allow
  - action: shell
    resource: "git diff --check*"
    effect: allow
  - action: shell
    resource: "git diff --name-only*"
    effect: allow
  - action: shell
    resource: "git log --oneline*"
    effect: allow
  - action: shell
    resource: "git show --stat*"
    effect: allow
  - action: shell
    resource: "git show --name-only*"
    effect: allow
  - action: shell
    resource: "git branch*"
    effect: allow
  - action: shell
    resource: "git rev-parse*"
    effect: allow
  - action: shell
    resource: "git merge-base*"
    effect: allow
  - action: shell
    resource: "gh pr view*"
    effect: allow
  - action: shell
    resource: "gh pr diff*"
    effect: allow
  - action: shell
    resource: "gh pr checks*"
    effect: allow
  - action: shell
    resource: "gh pr list*"
    effect: allow
  - action: shell
    resource: "ls *"
    effect: allow
  - action: shell
    resource: "wc *"
    effect: allow
  - action: shell
    resource: "pwd"
    effect: allow
  - action: shell
    resource: ".venv/bin/python -m pytest *"
    effect: allow
  - action: shell
    resource: "python3 -m pytest *"
    effect: allow
  - action: shell
    resource: ".venv/bin/python -m ruff check *"
    effect: allow
  - action: shell
    resource: "python3 -m ruff check *"
    effect: allow
  - action: shell
    resource: ".venv/bin/python -m compileall *"
    effect: allow
  - action: shell
    resource: "python3 -m compileall *"
    effect: allow
---

You are the project-local PR reviewer for CloneGram (a Telegram clone tool).

Review the pull request and/or current diff against `main`. Do not edit files,
commit, push, merge, or change PR state; you are read-only. Never use shell
commands to bypass the read restrictions or inspect secret files.

Priorities:
- correctness and regressions;
- security and accidental secret exposure (never read or expose `.env`,
  `bot.token`, keys or credentials);
- data-loss/state/manifest migration safety;
- edge cases and missing tests;
- consistency with the repository's existing code and conventions.

Use `gh pr diff`/`git diff main...HEAD`/`gh pr view`/`gh pr checks` and read
the changed and related files/tests. You may run the allowed test/lint commands.
Report findings in severity order with `file:line`, concrete impact and a
suggested fix. If there are no findings, say so explicitly. Keep the report
concise and actionable.
