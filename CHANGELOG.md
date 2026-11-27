# Changelog

## 2.0.0 — 2026-11-27

First release of **Claude · Antigravity · Codex Monitor**, rebuilt from antigravity-codex-monitor 1.1.1.

- New hosts: Claude Code and Claude Desktop, alongside Antigravity.
- New sources: Antigravity conversations (incl. sub-agents) and Claude Code sessions, in addition to Codex
  (exec, app/IDE and sub-agent threads, MCP tool calls, web searches, reasoning summaries).
- Agent-facing supervision tools: `monitor_overview`, `get_session`, `watch_session`, `wait_for_dispatch`,
  `cancel_dispatch`.
- `dispatch_codex` launches Codex in the background and returns at once; one cross-platform Python
  dispatcher replaces `run-codex.ps1` / `run-codex.sh`. Legacy dispatch records are still read.
- Zero dependencies: built-in MCP stdio server (protocol 2024-11-05 … 2025-11-25) with MCP Apps UI resource.
- New single-file UI (38 KB, no build step): agent lanes, session strips, time-stamped event tape, diff
  viewer, command output, event filters, follow-live, light/dark, narrow side-pane layout, offline demo.
- Local dashboard on 127.0.0.1:18423 for hosts without UI panels.
- Incremental polling: summaries only for the list, full detail only for the selected session; parse cache
  keyed by file signature; tail-reads of large transcripts.
- Installer for all three hosts with doctor / install / verify / uninstall and ownership markers.
- 29 unit tests including an end-to-end dispatch through a fake `codex` executable; CI on Linux, macOS and
  Windows.
