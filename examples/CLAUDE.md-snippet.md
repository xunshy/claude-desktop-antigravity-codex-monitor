# Optional CLAUDE.md snippet

Paste into a project's `CLAUDE.md` (or `~/.claude/CLAUDE.md`) to make Claude delegate mechanical work to
Codex and keep an eye on Antigravity by default.

```markdown
## Working with other agents

- Mechanical, well-scoped implementation (scripts, refactors, unit tests, bulk edits) goes to Codex via the
  agent-monitor `dispatch_codex` tool (see the `codex-worker` skill). Plan the task, dispatch it, loop
  `wait_for_dispatch`, then review the diff and run the checks yourself before reporting.
- When I mention Antigravity's work, use `monitor_overview` / `get_session` to read what it did instead of
  asking me to paste it. Use `watch_session` to follow it until it finishes.
- Never merge a Codex worktree, commit on my branch or push without asking.
```
