---
description: Open the Agent Monitor and summarise what Codex, Antigravity and Claude Code are doing
argument-hint: "[codex|antigravity|claude|<session key>]"
---

Call the `open_monitor` tool of the agent-monitor MCP server. If `$ARGUMENTS` names an agent, pass it
in `agents`; if it looks like a session key or dispatch id, pass it as `focus`.

Then give a short status report: which sessions are running, on which project, and the latest
notable activity for each (failed commands, files being edited, completion). Mention the local
dashboard URL from the tool result so the user can keep it open.
