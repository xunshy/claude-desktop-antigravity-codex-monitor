---
description: Delegate a scoped task to the Codex CLI and supervise it live
argument-hint: "<what Codex should do>"
---

Use the `codex-worker` skill to delegate this task to Codex: $ARGUMENTS

Work out the target project directory from the current workspace, write a tight self-contained prompt
(scope, allowed files, verification command, terse summary), call `dispatch_codex`, then loop
`wait_for_dispatch` until it finishes. Review the resulting diff and run the verification yourself
before reporting. Do not merge a worktree or push without asking.
