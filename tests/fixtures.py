"""Builds throw-away CODEX_HOME / ANTIGRAVITY_HOME / CLAUDE_CONFIG_DIR trees for the tests."""

from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import sys
import time
from datetime import datetime, timedelta, timezone

NOW = datetime.now(timezone.utc)


def iso(delta_s: float = 0) -> str:
    return (NOW + timedelta(seconds=delta_s)).isoformat().replace("+00:00", "Z")


def write_jsonl(path: pathlib.Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(json.dumps(r, ensure_ascii=False) for r in rows) + "\n", encoding="utf-8")


def make_codex(home: pathlib.Path, *, running: bool = False, session_id: str = "019a-test-codex",
               cwd: str = "/work/demo") -> pathlib.Path:
    day = datetime.now()
    rollout = home / "sessions" / f"{day:%Y}" / f"{day:%m}" / f"{day:%d}" / f"rollout-x-{session_id}.jsonl"
    rows = [
        {"type": "session_meta", "timestamp": iso(-120), "payload": {"id": session_id, "source": "exec", "cwd": cwd}},
        {"type": "turn_context", "timestamp": iso(-119), "payload": {"turn_id": "t1", "model": "gpt-test", "effort": "medium", "cwd": cwd}},
        {"type": "event_msg", "timestamp": iso(-119), "payload": {"type": "task_started", "turn_id": "t1"}},
        {"type": "event_msg", "timestamp": iso(-118), "payload": {"type": "item_completed", "turn_id": "t1", "item": {
            "type": "UserMessage", "content": [{"type": "text", "text": "Fix the bug\n[EXECUTION DISCIPLINE] be terse"}]}}},
        {"type": "event_msg", "timestamp": iso(-110), "payload": {"type": "item_completed", "turn_id": "t1", "item": {
            "type": "CommandExecution", "command": ["bash", "-c", "pytest -q"], "exit_code": 1,
            "duration": {"secs": 2, "nanos": 500000000}, "aggregated_output": "1 failed"}}},
        {"type": "event_msg", "timestamp": iso(-100), "payload": {"type": "item_completed", "turn_id": "t1", "item": {
            "type": "FileChange", "changes": {f"{cwd}/app.py": {"type": "update", "unified_diff": "@@ -1 +1 @@\n-a\n+b"}}}}},
        {"type": "event_msg", "timestamp": iso(-95), "payload": {"type": "item_completed", "turn_id": "t1", "item": {
            "type": "McpToolCall", "server": "docs", "tool": "search", "arguments": {"q": "x"}, "result": {"ok": True}}}},
        {"type": "event_msg", "timestamp": iso(-90), "payload": {"type": "token_count", "info": {"total_token_usage": {
            "input_tokens": 1000, "cached_input_tokens": 800, "output_tokens": 50, "total_tokens": 1050}}}},
    ]
    if not running:
        rows.append({"type": "event_msg", "timestamp": iso(-60), "payload": {
            "type": "task_complete", "turn_id": "t1", "last_agent_message": "Fixed app.py; tests pass."}})
    write_jsonl(rollout, rows)
    return rollout


def make_codex_db(home: pathlib.Path, rollout: pathlib.Path, session_id: str, cwd: str) -> None:
    con = sqlite3.connect(home / "state_5.sqlite")
    con.execute("CREATE TABLE threads (id TEXT, rollout_path TEXT, cwd TEXT, created_at INT, updated_at INT, "
                "source TEXT, model TEXT, reasoning_effort TEXT, tokens_used INT, title TEXT, "
                "first_user_message TEXT, archived INT)")
    con.execute("INSERT INTO threads VALUES (?,?,?,?,?,?,?,?,?,?,?,0)",
                (session_id, "\\\\?\\" + str(rollout) if os.name == "nt" else str(rollout), cwd, int(time.time()) - 120,
                 int(time.time()), "exec", "gpt-test", "high", 1050, "DB title", "Fix the bug"))
    con.commit()
    con.close()


def make_antigravity(home: pathlib.Path, conv_id: str = "ag-conv-1", running_db: bool = False) -> pathlib.Path:
    t = home / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"
    rows = [
        {"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE", "created_at": iso(-300),
         "content": "<USER_REQUEST>\nBuild the login page\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\ntime\n</ADDITIONAL_METADATA>"},
        {"step_index": 1, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": iso(-290),
         "model": "gemini-test", "input_tokens": 100, "cache_read_tokens": 400, "output_tokens": 20,
         "thinking": "plan it", "tool_calls": [
             {"name": "run_command", "args": {"CommandLine": json.dumps("npm test"), "toolSummary": json.dumps("run tests")}},
             {"name": "edit_file", "args": {"Path": json.dumps("/w/login.tsx"), "Target": json.dumps("old line"),
                                             "Replacement": json.dumps("new line")}},
             {"name": "call_mcp_tool", "args": {"ServerName": json.dumps("chrome"), "ToolName": json.dumps("open"),
                                                "Arguments": json.dumps({"url": "http://x"})}}]},
        {"step_index": 2, "source": "MODEL", "type": "GENERIC", "status": "DONE", "created_at": iso(-280),
         "content": "Created At: x\nCompleted At: y\nExit code: 0\nall good"},
        {"step_index": 3, "source": "MODEL", "type": "GENERIC", "status": "DONE", "created_at": iso(-279), "content": "edited"},
        {"step_index": 4, "source": "MODEL", "type": "GENERIC", "status": "ERROR", "created_at": iso(-278),
         "content": "boom", "error": "tool failed"},
        {"step_index": 5, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE", "created_at": iso(-270),
         "model": "gemini-test", "input_tokens": 50, "cache_read_tokens": 0, "output_tokens": 10,
         "content": "Login page done."},
    ]
    write_jsonl(t, rows)
    con = sqlite3.connect(home / "conversation_summaries.db")
    con.execute("CREATE TABLE conversation_summaries (conversation_id TEXT, title TEXT, preview TEXT, step_count INT, "
                "last_modified_time TEXT, workspace_uris TEXT, status TEXT, agent_name TEXT, "
                "parent_conversation_id TEXT, not_fully_idle INT, killed INT, last_user_input_time TEXT)")
    uri = "file:///c%3A/w" if os.name == "nt" else "file:///w"
    con.execute("INSERT INTO conversation_summaries VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                (conv_id, "Login page", "", 6, (NOW - timedelta(seconds=270)).strftime("%Y-%m-%d %H:%M:%S.%f+00:00"),
                 json.dumps([uri]), "CASCADE_RUN_STATUS_RUNNING" if running_db else "CASCADE_RUN_STATUS_IDLE",
                 "", "", 0, 0, ""))
    con.commit()
    con.close()
    old = time.time() - 600
    os.utime(t, (old, old))
    return t


def make_claude(home: pathlib.Path, session_id: str = "cl-sess-1", live_status: str | None = None) -> pathlib.Path:
    f = home / "projects" / "C--work" / f"{session_id}.jsonl"
    rows = [
        {"type": "custom-title", "customTitle": "Refactor parser", "sessionId": session_id},
        {"type": "user", "cwd": "/work/p", "sessionId": session_id, "timestamp": iso(-200), "uuid": "u1",
         "message": {"role": "user", "content": "<system-reminder>ignore</system-reminder>Refactor the parser"}},
        {"type": "assistant", "cwd": "/work/p", "timestamp": iso(-190), "message": {
            "id": "m1", "model": "claude-test", "stop_reason": "tool_use",
            "usage": {"input_tokens": 10, "cache_read_input_tokens": 90, "cache_creation_input_tokens": 0, "output_tokens": 5},
            "content": [{"type": "text", "text": "Running tests."},
                        {"type": "tool_use", "id": "tu1", "name": "Bash", "input": {"command": "pytest", "description": "tests"}},
                        {"type": "tool_use", "id": "tu2", "name": "Edit", "input": {"file_path": "/work/p/a.py",
                                                                                    "old_string": "x = 1", "new_string": "x = 2"}}]}},
        {"type": "user", "timestamp": iso(-180), "toolUseResult": {}, "message": {"role": "user", "content": [
            {"type": "tool_result", "tool_use_id": "tu1", "content": "Exit code 1\nFAILED", "is_error": True},
            {"type": "tool_result", "tool_use_id": "tu2", "content": "ok"}]}},
        {"type": "assistant", "timestamp": iso(-170), "message": {
            "id": "m2", "model": "claude-test", "stop_reason": "end_turn",
            "usage": {"input_tokens": 5, "output_tokens": 7}, "content": [{"type": "text", "text": "Done refactoring."}]}},
        {"type": "assistant", "isSidechain": True, "timestamp": iso(-165), "message": {"content": [{"type": "text", "text": "side"}]}},
    ]
    write_jsonl(f, rows)
    old = time.time() - 600
    os.utime(f, (old, old))
    if live_status:
        (home / "sessions").mkdir(parents=True, exist_ok=True)
        (home / "sessions" / f"{os.getpid()}.json").write_text(json.dumps(
            {"pid": os.getpid(), "sessionId": session_id, "status": live_status, "name": "Live name",
             "entrypoint": "claude-desktop"}), encoding="utf-8")
        (home / "sessions" / f"{os.getpid()}.secret.key").write_text("{\"peerToken\": \"SECRET\"}", encoding="utf-8")
    return f


FAKE_CODEX = r'''
import json, sys, time
args = sys.argv[1:]
prompt = sys.stdin.read()
print(json.dumps({"type": "thread.started", "thread_id": "fake-thread-1"}), flush=True)
print("plain stderr-ish line", flush=True)
print(json.dumps({"type": "item.completed", "item": {"type": "command_execution", "command": "echo hi"}}), flush=True)
if "SLOW" in prompt:
    time.sleep(30)
print(json.dumps({"type": "item.completed", "item": {"type": "agent_message", "text": "done: " + " ".join(args)}}), flush=True)
print(json.dumps({"type": "turn.completed", "usage": {"input_tokens": 10, "cached_input_tokens": 4, "output_tokens": 3}}), flush=True)
sys.exit(3 if "FAIL" in prompt else 0)
'''


def make_fake_codex(folder: pathlib.Path) -> str:
    folder.mkdir(parents=True, exist_ok=True)
    script = folder / "fake_codex.py"
    script.write_text(FAKE_CODEX, encoding="utf-8")
    if os.name == "nt":
        shim = folder / "codex.cmd"
        shim.write_text(f'@echo off\r\n"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        shim = folder / "codex"
        shim.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n', encoding="utf-8")
        shim.chmod(0o755)
    return str(shim)
