"""MCP entry point used by Claude Code, Claude Desktop and Antigravity.

    python server.py            -> MCP server on stdio
    python server.py <command>  -> same as `python -m agent_monitor <command>` (status, serve, dispatch, ...)
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from agent_monitor import cli, mcp_server  # noqa: E402

if __name__ == "__main__":
    if len(sys.argv) > 1:
        sys.exit(cli.main(sys.argv[1:]))
    sys.exit(mcp_server.main())
