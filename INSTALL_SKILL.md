# Install contract for AI agents

Follow these steps when a user asks you (Claude, Antigravity, Codex or another agent) to install this project.

1. Clone: `git clone https://github.com/xunshy/claude-desktop-antigravity-codex-monitor.git` and `cd` into it.
2. Check: `python install.py doctor --json` (use `python3` on macOS/Linux if `python` is missing).
   - `python` must be a real Python 3.10+ interpreter. On Windows, if it resolves to the Microsoft Store
     stub, find the real one (`py -3 -c "import sys;print(sys.executable)"`) and pass `--python <path>`.
   - `detected_hosts` shows which of Claude Code / Claude Desktop / Antigravity are present.
   - `codex: false` is fine for monitoring; tell the user dispatching needs `npm i -g @openai/codex` + `codex login`.
3. Install: `python install.py install --json` (or restrict with `--claude-code`, `--claude-desktop`,
   `--antigravity`). No packages are installed; nothing outside these locations is touched:
   `~/.agent-monitor/`, `~/.claude/skills/{codex-worker,agent-watch}`, the user-scope `agent-monitor` MCP entry,
   `claude_desktop_config.json` → `mcpServers.agent-monitor` (backed up to `.bak` first),
   `~/.gemini/config/plugins/agent-monitor`.
4. Verify: `python install.py verify --json` must print `"verified": true`.
5. Tell the user to restart Claude Desktop / reload Antigravity / start a new Claude Code session, and that
   they can say "open the Agent Monitor".

Uninstall: `python install.py uninstall --json`. It removes only directories carrying the
`.agent-monitor-owned` marker and the `agent-monitor` config entries.

Do not edit `~/.codex`, `~/.gemini/antigravity` or `~/.claude/projects` — they are only read.
