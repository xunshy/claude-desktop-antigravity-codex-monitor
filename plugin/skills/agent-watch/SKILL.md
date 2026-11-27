---
name: agent-watch
description: >-
  See what other local coding agents are doing — Antigravity conversations, Codex sessions (CLI,
  app or dispatched) and Claude Code sessions — and supervise them. Use when the user asks "what is
  Antigravity/Codex doing", wants you to keep an eye on another agent until it finishes, to
  summarise or review another agent's work, or to open the Agent Monitor panel.
---

# Agent watch — read-only supervision of other agents

All data is read from local files (`~/.codex`, `~/.gemini/antigravity`, `~/.claude`). Nothing is
sent anywhere and other agents are never controlled — you only observe.

## Tools (agent-monitor MCP server)

| Need | Tool |
| --- | --- |
| Show the live panel to the user | `open_monitor` (optionally `focus="antigravity:<id>"`) |
| Who is running, on which project | `monitor_overview` (`agents=["antigravity"]` to narrow) |
| What one session did | `get_session(key)` — prompt, commands, edits, tool calls, final answer |
| Wait for the next thing to happen | `watch_session(key, until="change", timeout_s=60)` |
| Wait until it is finished | `watch_session(key, until="done", timeout_s=300)` (repeat if needed) |

Keys look like `codex:<id>`, `antigravity:<conversation-id>`, `claude:<session-id>`; a Codex
`dispatch_id` works too.

## How to supervise well

1. `monitor_overview` → pick the session (match project folder and recency, confirm with the user if
   ambiguous).
2. `open_monitor(focus=key)` so the user sees the same thing you do.
3. Loop `watch_session` and report only meaningful changes: a failing command, files being edited
   outside the expected scope, an error, a question the agent is stuck on, or completion.
4. When it finishes, summarise: what changed (files), what was verified (commands + exit codes), and
   anything that looks wrong. Suggest next steps; do not edit the other agent's files unless asked.

## CLI equivalent

```bash
~/.agent-monitor/bin/agent-monitor status --agent antigravity
~/.agent-monitor/bin/agent-monitor show antigravity:<id>
~/.agent-monitor/bin/agent-monitor watch antigravity:<id> --until done --timeout 600
```

(Windows: `%USERPROFILE%\.agent-monitor\bin\agent-monitor.cmd`.)
