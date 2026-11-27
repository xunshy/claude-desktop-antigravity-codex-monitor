# Claude · Antigravity · Codex Monitor

[简体中文](./README.md) · **English**

[![tests](https://github.com/xunshy/claude-desktop-antigravity-codex-monitor/actions/workflows/tests.yml/badge.svg)](https://github.com/xunshy/claude-desktop-antigravity-codex-monitor/actions/workflows/tests.yml)
![Version](https://img.shields.io/badge/version-2.1.0-34a853)
![Python](https://img.shields.io/badge/python-3.10%2B-3776AB)
![Deps](https://img.shields.io/badge/dependencies-0-2f9e5a)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

Let one coding agent see what another one is doing.

- **Claude watches Codex.** From Claude Code or Claude Desktop, hand a task to the official Codex CLI in one
  call. The panel streams Codex's commands, diffs and token use, and Claude itself follows progress with
  `wait_for_dispatch` and reviews the result.
- **Antigravity watches Codex.** The same panel opens in Antigravity's side pane with the same dispatch →
  supervise → review loop (old `antigravity-codex-monitor` dispatch records still show up).
- **Claude watches Antigravity.** Claude reads Antigravity conversations read-only: which files it edits,
  which commands it runs, where it is stuck, what it concluded. `watch_session` follows it until it is done.
- And Antigravity can see Claude Code sessions too. Three agents, one panel.

A rewrite and extension of [Lyl101010/antigravity-codex-monitor](https://github.com/Lyl101010/antigravity-codex-monitor).

![English UI](assets/preview-en.png)

<details><summary>Chinese UI, light and dark</summary>

![Chinese UI, light](assets/preview-light.png)

![Chinese UI, dark](assets/preview-dark.png)

</details>

## The panel

- **Summary row:** what is running, sessions active today (with a per-agent mix bar), failed or stalled
  sessions, and Codex dispatches.
- **Session list:** grouped into "running" and "recent". Green is Codex, blue is Antigravity, yellow is
  Claude, and red is reserved for failures. Running sessions get a breathing dot and a sliding bar.
- **Timeline:** every command shows its exit code and duration, and failed output opens by itself. File
  edits show `+added −removed` line counts with a coloured diff, plus tool calls, reasoning summaries and
  the final result.
- **Filters and follow-live:** narrow the timeline to commands, edits, tools or messages; follow-live
  scrolls smoothly to the newest action.
- **中文 / EN:** switch in the header and the browser remembers it. The default follows `?lang=`, then the
  host locale, then the browser language. Light and dark follow the host and can be switched by hand.
- **Narrow panes:** in Antigravity's side pane it becomes a list ⇄ detail pair that slides between views.
- **Quiet motion:** polling updates the page in place so animations don't restart every second, and reduced
  motion is honoured.

Try it without installing: `python plugin/server.py serve --open`, then open
`http://127.0.0.1:18423/?demo=1` (add `&theme=dark` or `&lang=zh`).

## Install

Requires **Python 3.10+**. Monitoring needs nothing else; dispatching needs the official Codex CLI (`codex login`).

```bash
git clone https://github.com/xunshy/claude-desktop-antigravity-codex-monitor.git
cd claude-desktop-antigravity-codex-monitor
python install.py install     # detects Claude Code / Claude Desktop / Antigravity and installs into each
python install.py verify      # real MCP stdio handshake
```

Pick hosts with `--claude-code`, `--claude-desktop`, `--antigravity` or `--all`. Restart Claude Desktop /
reload Antigravity afterwards, then say "open the Agent Monitor".

- **Upgrade:** `git pull`, then run `python install.py install` again; it replaces the old version in place.
- **Uninstall:** `python install.py uninstall` removes only what the installer created.
- If Antigravity is running and holds its plugin folder open, the installer copies files in place instead
  of failing, and the first `.bak` of your Claude Desktop config is kept across re-installs.

Claude Code plugin marketplace alternative:

```text
/plugin marketplace add xunshy/claude-desktop-antigravity-codex-monitor
/plugin install agent-monitor@agent-monitor
```

(The plugin starts the server with `python`; if that resolves to the Windows Store stub, use `install.py`.)

## Use

Just ask: "open the Agent Monitor", "have Codex implement the retry logic in src/upload and review it when
it's done", "what is Antigravity doing on the login page? tell me when it finishes".

| Tool | What it does |
| --- | --- |
| `open_monitor` | Live panel (Antigravity side pane / inline MCP App in Claude) + text overview + local dashboard URL |
| `monitor_overview` | Recent sessions of all three agents with status, project, model, latest action |
| `get_session` | Digest of one session: prompt, commands + exit codes, edited files, tool calls, final answer, tokens |
| `watch_session` | Block until a session changes (`until=change`) or stops (`until=done`) and report what happened |
| `dispatch_codex` | Start `codex exec` in the background, return a `dispatch_id` immediately |
| `wait_for_dispatch` | Wait for a dispatch to finish; returns commands, changes and the final message |
| `cancel_dispatch` | Kill a running dispatch |

Session keys look like `codex:<id>`, `antigravity:<id>`, `claude:<id>`; a Codex `dispatch_id` works as well.

**Safe defaults:** read-only reviews always use the read-only sandbox; write tasks use `workspace-write` and,
inside a git repo, an isolated Codex-managed git worktree (`in_place=true` to opt out). `full-access` only on
explicit request. The skills tell agents never to merge, commit on your branch or push without asking.

CLI: `agent-monitor status | show <key> | watch <key> | dispatch codex … | wait <id> | cancel <id> | serve --open | doctor`
(installed to `~/.agent-monitor/bin/`; from source use `python plugin/server.py <command>`).

## How it works

A zero-dependency MCP server (stdlib only) reads, read-only:

- Codex: `~/.codex/state_*.sqlite` + `sessions/**/rollout-*.jsonl`
- Antigravity: `~/.gemini/antigravity/conversation_summaries.db` + `brain/<id>/.system_generated/logs/transcript.jsonl`
- Claude Code: `~/.claude/projects/*/*.jsonl` + the live process registry `~/.claude/sessions/<pid>.json`

The UI is one ~57 KB HTML file with no build step and no external requests that speaks the MCP Apps postMessage protocol inside Claude/Antigravity and
plain HTTP at `http://127.0.0.1:18423` elsewhere. Polling sends only a fingerprint when nothing changed;
parsing is cached by file signature and large transcripts are tail-read.

## Privacy

Local and read-only, no telemetry, dashboard bound to 127.0.0.1 with a Host-header check. Never reads
`auth.json`, tokens or cookies; from Claude's process registry only `<pid>.json` is read, the neighbouring
`*.key` files are never opened (covered by a test). Antigravity and Claude are only observed; the only thing
that runs is a Codex dispatch you asked for, through the official CLI and its sandbox.

## Configuration

`AGENT_MONITOR_SOURCES` (e.g. `codex,claude`), `AGENT_MONITOR_PORT` (18423), `AGENT_MONITOR_HTTP=0` (no local
dashboard), `AGENT_MONITOR_HOME` (~/.agent-monitor), `AGENT_MONITOR_CODEX` (codex binary), plus `CODEX_HOME`,
`ANTIGRAVITY_HOME`, `CLAUDE_CONFIG_DIR` for non-default data locations.

## Develop

```bash
python -m unittest discover -s tests -v
python plugin/server.py serve --open      # demo data: http://127.0.0.1:18423/?demo=1&theme=dark&lang=en
```

See [CHANGELOG.md](./CHANGELOG.md) for what changed in each version.

## License

[MIT](./LICENSE)
