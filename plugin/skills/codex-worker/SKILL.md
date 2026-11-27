---
name: codex-worker
description: >-
  Delegate a well-scoped coding, refactoring, test-writing or read-only review task to the local
  official OpenAI Codex CLI (codex exec) and supervise it live with the Agent Monitor. Use when the
  user asks to "let Codex do it", wants a second agent to implement while you plan or review, or
  when a mechanical multi-file change is better run in an isolated git worktree.
---

# Codex worker — you plan and review, Codex executes

Works the same from Claude (Code or Desktop) and from Antigravity. Prefer the `agent-monitor` MCP
tools; the CLI fallback is at the end.

## Loop

1. **Scope the task.** Write a self-contained prompt for Codex:
   - goal and the exact files/directories it may touch,
   - the verification command to run (e.g. `npm test -- upload`),
   - "do not write docs or extra prose; reply with changed files, commands run and pass/fail".
2. **Tell the user** in one or two lines what you are delegating, where, and in which mode.
3. **Dispatch**: call `dispatch_codex` with `prompt`, `target_path` (the repo/project root; omit for a
   throwaway scratch folder), `mode` (`write` or `read-only`), `effort`, and a short `title`.
   It returns a `dispatch_id` immediately and the monitor panel locks onto it.
4. **Supervise**: call `wait_for_dispatch(dispatch_id, timeout_s=120)` repeatedly until it reports
   finished. Between waits you may keep working on something else. If it goes off the rails, use
   `cancel_dispatch`.
5. **Verify yourself**: read the diff (in the worktree path Codex reports, or `git diff`), run the
   verification command independently, then report to the user.
6. **Follow-up round (max one)**: `dispatch_codex` again with `resume_session_id=<SESSION_ID from the
   first run>`, the same `target_path`, and only the corrections.

## Guardrails

- `read-only` mode always uses the `read-only` sandbox. Write tasks default to `workspace-write`.
- Inside a git repo, write tasks run in a Codex-managed **git worktree** by default, so the user's
  working tree stays untouched. Use `in_place=true` only when the user asks for it.
- `sandbox="full-access"` only when the user explicitly opts in (it disables Codex's sandbox).
- Never merge or apply the worktree, commit on the user's branch, or `git push` without the user's
  explicit approval.
- Effort: `low` mechanical edits · `medium` default (scripts, tests, single-module fixes, reviews) ·
  `high` multi-file features / tricky bugs · `xhigh` only for security- or concurrency-critical code.

## CLI fallback (no MCP tools available)

`<plugin-dir>` is this plugin's folder (the installer also puts an `agent-monitor` launcher in
`~/.agent-monitor/bin`). Write the prompt to a temp file first to avoid shell-quoting problems.

```bash
# foreground: streams Codex's JSON events, ends with EXIT_CODE / SESSION_ID
~/.agent-monitor/bin/agent-monitor dispatch codex --target-path "<REPO>" --mode write \
    --effort medium --title "<short label>" --prompt-file "<PROMPT_FILE>" --host antigravity

# background + wait
~/.agent-monitor/bin/agent-monitor dispatch codex --background --prompt-file "<PROMPT_FILE>"
~/.agent-monitor/bin/agent-monitor wait <DISPATCH_ID> --timeout 600
```

On Windows use `%USERPROFILE%\.agent-monitor\bin\agent-monitor.cmd` with the same arguments.
