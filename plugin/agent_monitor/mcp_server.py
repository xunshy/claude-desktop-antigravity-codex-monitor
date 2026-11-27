"""Dependency-free MCP server (stdio, JSON-RPC 2.0) with an MCP Apps UI resource.

Works in Claude Code, Claude Desktop and Antigravity. No ``pip install`` is needed.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
import threading
import traceback
from typing import Any, Callable

from . import DISPLAY_NAME, __version__, api, dispatch, http_server

PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
UI_URI = "ui://agent-monitor/app.html"
UI_MIME = "text/html;profile=mcp-app"
APP_HTML = pathlib.Path(__file__).resolve().parent.parent / "ui" / "app.html"

PANE_META = {
    "ui": {"resourceUri": UI_URI},
    "ui/resourceUri": UI_URI,
    "com.google.antigravity/ui": {
        "entrypoints": [
            {"type": "aux_pane", "title": "Agent Monitor"},
            {"type": "global", "title": "Agent Monitor"},
        ]
    },
}
APP_ONLY = {"ui": {"visibility": ["app"]}}
RO = {"readOnlyHint": True, "openWorldHint": False}

INSTRUCTIONS = """Agent Monitor watches local Codex, Antigravity and Claude Code sessions (read-only) and can
hand scoped coding tasks to the official Codex CLI.
- Show the live panel: open_monitor (pass focus=<dispatch_id or agent:id> to lock onto one task).
- Check what other agents are doing: monitor_overview, then get_session / watch_session with a key.
- Delegate to Codex: dispatch_codex -> returns a dispatch_id immediately; follow with wait_for_dispatch
  (repeat until finished), then review the diff yourself before reporting. Never merge a worktree or push
  without the user's approval."""


def _schema(props: dict, required: list[str] | None = None) -> dict:
    return {"type": "object", "properties": props, "required": required or [], "additionalProperties": False}


FOCUS = {"type": "string", "description": "Session key 'agent:id' (e.g. codex:019…, antigravity:…, claude:…) or a dispatch_id."}
AGENTS_P = {"type": "array", "items": {"type": "string", "enum": ["codex", "antigravity", "claude"]},
            "description": "Limit to these agents (default: all enabled)."}

TOOLS: list[dict] = [
    {
        "name": "open_monitor",
        "title": "Open Agent Monitor",
        "description": "Open (or refresh) the live Agent Monitor panel showing Codex, Antigravity and Claude Code "
                       "sessions: commands, diffs, tool calls and token usage in real time. Returns a text overview "
                       "and a local dashboard URL as well, for hosts without UI panels.",
        "inputSchema": _schema({"focus": FOCUS, "agents": AGENTS_P}),
        "annotations": RO,
        "_meta": PANE_META,
    },
    {
        "name": "monitor_poll",
        "title": "Poll monitor state",
        "description": "App-only polling endpoint used by the monitor UI.",
        "inputSchema": _schema({"fingerprint": {"type": "string"}, "focus": {"type": "string"},
                                "limit": {"type": "integer", "minimum": 1, "maximum": 100}, "agents": AGENTS_P}),
        "annotations": RO,
        "_meta": APP_ONLY,
    },
    {
        "name": "monitor_overview",
        "title": "Agent overview",
        "description": "List recent Codex / Antigravity / Claude Code sessions with status (running/idle/failed), "
                       "project, model and latest activity. Use the returned keys with get_session or watch_session.",
        "inputSchema": _schema({"agents": AGENTS_P, "limit": {"type": "integer", "minimum": 1, "maximum": 50}}),
        "annotations": RO,
    },
    {
        "name": "get_session",
        "title": "Session details",
        "description": "Digest of one session: latest prompt, recent commands / file edits / tool calls, files "
                       "touched, final answer and token usage.",
        "inputSchema": _schema({"key": FOCUS, "max_events": {"type": "integer", "minimum": 1, "maximum": 80}}, ["key"]),
        "annotations": RO,
    },
    {
        "name": "watch_session",
        "title": "Watch a session",
        "description": "Block until a session shows new activity (until='change') or stops running (until='done'), "
                       "or the timeout passes; returns what happened meanwhile. Use it to supervise another agent.",
        "inputSchema": _schema({"key": FOCUS,
                                "until": {"type": "string", "enum": ["change", "done"], "default": "change"},
                                "timeout_s": {"type": "number", "minimum": 1, "maximum": 600, "default": 60}},
                               ["key"]),
        "annotations": RO,
    },
    {
        "name": "dispatch_codex",
        "title": "Dispatch task to Codex",
        "description": "Hand a well-scoped task to the local official Codex CLI (codex exec) in the background and "
                       "return a dispatch_id at once. Write tasks in a git repo run in an isolated git worktree by "
                       "default; read-only reviews use the read-only sandbox. Follow up with wait_for_dispatch.",
        "inputSchema": _schema({
            "prompt": {"type": "string", "description": "Self-contained instructions: scope, files allowed, verification command, expected terse summary."},
            "target_path": {"type": "string", "description": "Project directory. Omit for a fresh scratch directory."},
            "mode": {"type": "string", "enum": list(dispatch.MODES), "default": "write"},
            "effort": {"type": "string", "enum": list(dispatch.EFFORTS), "default": "medium"},
            "model": {"type": "string", "description": "Codex model override (default: Codex config)."},
            "sandbox": {"type": "string", "enum": list(dispatch.SANDBOXES),
                        "description": "Default: workspace-write for write, read-only for read-only. full-access only when the user explicitly opts in."},
            "resume_session_id": {"type": "string", "description": "Continue an earlier Codex session (follow-up round)."},
            "in_place": {"type": "boolean", "description": "Edit the working tree directly instead of a git worktree."},
            "dispatch_id": {"type": "string", "description": "Optional custom id (letters, digits, . _ : -)."},
            "title": {"type": "string", "description": "Short label shown in the monitor."},
        }, ["prompt"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": False, "openWorldHint": False},
        "_meta": PANE_META,
    },
    {
        "name": "wait_for_dispatch",
        "title": "Wait for Codex dispatch",
        "description": "Wait (up to timeout_s) for a Codex dispatch to finish and return its status, commands run, "
                       "files changed and final message. Call again if it is still running.",
        "inputSchema": _schema({"dispatch_id": {"type": "string"},
                                "timeout_s": {"type": "number", "minimum": 1, "maximum": 600, "default": 120}},
                               ["dispatch_id"]),
        "annotations": RO,
    },
    {
        "name": "cancel_dispatch",
        "title": "Cancel Codex dispatch",
        "description": "Stop a running Codex dispatch (kills the codex process tree).",
        "inputSchema": _schema({"dispatch_id": {"type": "string"}}, ["dispatch_id"]),
        "annotations": {"readOnlyHint": False, "destructiveHint": True, "openWorldHint": False},
    },
]


def _text_result(text: str, structured: Any = None, is_error: bool = False) -> dict:
    out: dict = {"content": [{"type": "text", "text": text}], "isError": is_error}
    if structured is not None:
        out["structuredContent"] = structured
    return out


def _dashboard_url() -> str:
    if os.environ.get("AGENT_MONITOR_HTTP", "1") == "0":
        return ""
    return http_server.ensure_background()


def tool_open_monitor(args: dict) -> dict:
    payload = api.poll(focus=args.get("focus", ""), agents=args.get("agents"))
    text, _ = api.overview(agents=args.get("agents"))
    url = _dashboard_url()
    payload["dashboard_url"] = url
    tail = f"\nLive dashboard: {url}" + (f"?focus={payload['focus']}" if payload.get("focus") else "") if url else ""
    return _text_result("Agent Monitor is open.\n" + text + tail, payload)


def tool_monitor_poll(args: dict) -> dict:
    payload = api.poll(fingerprint=args.get("fingerprint", ""), focus=args.get("focus", ""),
                       limit=args.get("limit") or 15, agents=args.get("agents"))
    return _text_result("updated" if payload["changed"] else "unchanged", payload)


def tool_overview(args: dict) -> dict:
    text, st = api.overview(agents=args.get("agents"), limit=args.get("limit") or 12)
    return _text_result(text, {"agents": st["agents"], "sessions": st["sessions"], "dispatches": st["dispatches"]})


def tool_get_session(args: dict) -> dict:
    text, summary = api.session_info(args["key"], max_events=args.get("max_events") or 15)
    return _text_result(text, {"session": summary} if summary else None, is_error=summary is None)


def tool_watch(args: dict) -> dict:
    text, info = api.watch(args["key"], timeout_s=args.get("timeout_s") or 60, until=args.get("until") or "change")
    return _text_result(text, info, is_error=info.get("reason") == "not_found")


def tool_dispatch(args: dict) -> dict:
    keys = ("prompt", "target_path", "mode", "effort", "model", "sandbox", "resume_session_id", "in_place",
            "dispatch_id", "title")
    request = {k: args[k] for k in keys if k in args and args[k] not in (None, "")}
    request.setdefault("host", os.environ.get("AGENT_MONITOR_HOST") or _CLIENT.get("host", ""))
    try:
        entry = dispatch.start(**request)
    except (dispatch.DispatchError, OSError, TimeoutError) as exc:
        return _text_result(f"Dispatch failed: {exc}", {"error": str(exc)}, is_error=True)
    url = _dashboard_url()
    text = (f"Dispatched to Codex.\nDISPATCH_ID: {entry['dispatch_id']}\nWORKDIR: {entry['workdir']}\n"
            f"MODE: {entry['mode']} ({entry['sandbox']}){' in a git worktree' if entry.get('use_worktree') else ''}\n"
            f"EFFORT: {entry['effort']}  MODEL: {entry.get('model') or 'config default'}\n"
            f"Next: call wait_for_dispatch(dispatch_id='{entry['dispatch_id']}') until it finishes, then review the diff."
            + (f"\nLive view: {url}?focus={entry['dispatch_id']}" if url else ""))
    payload = api.poll(focus=entry["dispatch_id"])
    payload["dispatch"] = entry
    payload["dashboard_url"] = url
    return _text_result(text, payload)


def tool_wait_dispatch(args: dict) -> dict:
    text, info = api.wait_dispatch(args["dispatch_id"], timeout_s=args.get("timeout_s") or 120)
    return _text_result(text, info, is_error=info.get("reason") == "not_found")


def tool_cancel(args: dict) -> dict:
    try:
        entry = dispatch.cancel(args["dispatch_id"])
    except dispatch.DispatchError as exc:
        return _text_result(str(exc), None, is_error=True)
    return _text_result(f"Dispatch {entry['dispatch_id']} is now {entry.get('status')}.", {"dispatch": entry})


HANDLERS: dict[str, Callable[[dict], dict]] = {
    "open_monitor": tool_open_monitor,
    "monitor_poll": tool_monitor_poll,
    "monitor_overview": tool_overview,
    "get_session": tool_get_session,
    "watch_session": tool_watch,
    "dispatch_codex": tool_dispatch,
    "wait_for_dispatch": tool_wait_dispatch,
    "cancel_dispatch": tool_cancel,
}

_CLIENT: dict[str, str] = {}


class Server:
    def __init__(self, stdin=None, stdout=None) -> None:
        self.stdin = stdin or sys.stdin.buffer
        self.stdout = stdout or sys.stdout.buffer
        self.lock = threading.Lock()
        self.version = PROTOCOL_VERSIONS[0]

    def send(self, message: dict) -> None:
        data = (json.dumps(message, ensure_ascii=False, default=str) + "\n").encode("utf-8")
        with self.lock:
            self.stdout.write(data)
            self.stdout.flush()

    def reply(self, msg_id: Any, result: Any = None, error: dict | None = None) -> None:
        out: dict = {"jsonrpc": "2.0", "id": msg_id}
        if error is not None:
            out["error"] = error
        else:
            out["result"] = result
        self.send(out)

    # ---------------------------------------------------------------- methods
    def initialize(self, params: dict) -> dict:
        requested = params.get("protocolVersion")
        self.version = requested if requested in PROTOCOL_VERSIONS else PROTOCOL_VERSIONS[0]
        info = params.get("clientInfo") or {}
        name = str(info.get("name", "")).lower()
        _CLIENT["name"] = name
        _CLIENT["host"] = ("antigravity" if "antigravity" in name or "gemini" in name or "jetski" in name
                           else "claude" if "claude" in name else name[:40])
        return {
            "protocolVersion": self.version,
            "capabilities": {"tools": {"listChanged": False}, "resources": {"listChanged": False}},
            "serverInfo": {"name": "agent-monitor", "title": DISPLAY_NAME, "version": __version__},
            "instructions": INSTRUCTIONS,
        }

    def resources_read(self, params: dict) -> dict:
        if params.get("uri") != UI_URI:
            raise LookupError(f"Unknown resource {params.get('uri')}")
        html = APP_HTML.read_text(encoding="utf-8")
        return {"contents": [{"uri": UI_URI, "mimeType": UI_MIME, "text": html,
                              "_meta": {"ui": {"prefersBorder": False}}}]}

    def call_tool(self, params: dict) -> dict:
        name = params.get("name")
        handler = HANDLERS.get(name)
        if handler is None:
            raise LookupError(f"Unknown tool {name}")
        args = params.get("arguments") or {}
        try:
            return handler(args)
        except KeyError as exc:
            return _text_result(f"Missing argument: {exc}", None, is_error=True)
        except Exception as exc:  # report, never crash the server
            traceback.print_exc(file=sys.stderr)
            return _text_result(f"{name} failed: {type(exc).__name__}: {exc}", None, is_error=True)

    def handle(self, msg: dict) -> None:
        method, msg_id, params = msg.get("method"), msg.get("id"), msg.get("params") or {}
        if method is None:
            return  # a response to something we never send
        is_request = "id" in msg
        try:
            if method == "initialize":
                result = self.initialize(params)
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": TOOLS}
            elif method == "tools/call":
                if is_request:  # long waits run on their own thread so pings still get answers
                    threading.Thread(target=self._call_async, args=(msg_id, params), daemon=True).start()
                return
            elif method == "resources/list":
                result = {"resources": [{"uri": UI_URI, "name": "agent-monitor-ui", "title": "Agent Monitor UI",
                                         "mimeType": UI_MIME, "_meta": {"ui": {"prefersBorder": False}}}]}
            elif method == "resources/templates/list":
                result = {"resourceTemplates": []}
            elif method == "resources/read":
                result = self.resources_read(params)
            elif method == "prompts/list":
                result = {"prompts": []}
            elif method == "logging/setLevel":
                result = {}
            elif method.startswith("notifications/"):
                return
            else:
                if is_request:
                    self.reply(msg_id, error={"code": -32601, "message": f"Method not found: {method}"})
                return
        except LookupError as exc:
            if is_request:
                self.reply(msg_id, error={"code": -32602, "message": str(exc)})
            return
        except Exception as exc:
            traceback.print_exc(file=sys.stderr)
            if is_request:
                self.reply(msg_id, error={"code": -32603, "message": f"{type(exc).__name__}: {exc}"})
            return
        if is_request:
            self.reply(msg_id, result)

    def _call_async(self, msg_id: Any, params: dict) -> None:
        try:
            self.reply(msg_id, self.call_tool(params))
        except LookupError as exc:
            self.reply(msg_id, error={"code": -32602, "message": str(exc)})

    def serve(self) -> None:
        for raw in self.stdin:
            raw = raw.strip()
            if not raw:
                continue
            try:
                msg = json.loads(raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw)
            except ValueError:
                self.send({"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}})
                continue
            for item in msg if isinstance(msg, list) else [msg]:
                if isinstance(item, dict):
                    self.handle(item)


def main() -> int:
    if os.environ.get("AGENT_MONITOR_HTTP_EAGER") == "1":
        http_server.ensure_background()
    Server().serve()
    return 0
