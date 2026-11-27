# Changelog

## 2.1.0 — 2026-11-27

- Chinese UI. Every label, status, relative time and duration is translated; a 中文 / EN switch in the header
  is remembered per browser. The default follows `?lang=`, then the host locale, then the browser language.
  Demo data (`?demo=1`) is bilingual too.
- Redesigned dashboard in a four-colour, soft-shape style: tonal panels with large radii instead of outlined
  boxes, pill chips and segmented filters. Green = Codex, blue = Antigravity, yellow = Claude, red = failures.
  "Running" is shown by motion (breathing dot, sliding bar), not a colour of its own.
- New summary row: running, active today (with a per-agent mix bar), failed or stalled, and Codex dispatches.
- Session list is grouped into "running" and "recent"; file edits show `+added −removed` counts.
- Motion: taps ripple and press in, selection and filter changes fade, new cards and events rise in, switching
  sessions dims then slides the new tape in, follow-live scrolls smoothly, details expand softly, theme and
  language switches cross-fade, and narrow panes slide between list and detail. Polling now morphs the DOM in
  place instead of replacing it, so running animations no longer restart every second. Honours reduced motion.
- Installer: when a running host holds its plugin folder open, empty it and copy in place instead of
  failing half-way and leaving an empty folder; an empty leftover folder is taken over on the next run.
- CJK-friendly font stacks (Microsoft YaHei UI / PingFang SC / Noto Sans SC fallbacks), still no external requests.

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
