"""Google Antigravity conversations.

Reads ``$ANTIGRAVITY_HOME/conversation_summaries.db`` (titles, workspaces, run status, sub-agents)
and ``brain/<id>/.system_generated/logs/transcript.jsonl`` (the step-by-step transcript).
Read-only: nothing is sent to the Antigravity language server.
"""

from __future__ import annotations

import json
import pathlib
import re
import sqlite3
import time

from ..common import (
    RUNNING,
    add_file,
    added_diff,
    antigravity_home,
    clip,
    file_uri_to_path,
    finish_turns,
    iter_jsonl,
    make_diff,
    maybe_json,
    new_session,
    new_turn,
    one_line,
    project_name,
    sqlite_ro,
    stat_sig,
    to_ms,
)
from ._cache import ParseCache

AGENT = "antigravity"
ACTIVE_WINDOW_S = 25
MAX_TRANSCRIPT_BYTES = 6 * 1024 * 1024
_cache = ParseCache()
_watched: set[str] = set()

_REQ_RE = re.compile(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", re.S)
_TAG_BLOCK_RE = re.compile(r"<(ADDITIONAL_METADATA|EPHEMERAL_MESSAGE|USER_SETTINGS_CHANGE)>.*?</\1>", re.S)
_HEADER_RE = re.compile(r"^(?:(?:Created|Completed) At: [^\n]*\n)+")


def _transcript(conv_id: str) -> pathlib.Path:
    return antigravity_home() / "brain" / conv_id / ".system_generated" / "logs" / "transcript.jsonl"


def _clean_prompt(text: str) -> str:
    m = _REQ_RE.search(text or "")
    if m:
        return m.group(1).strip()
    return _TAG_BLOCK_RE.sub("", text or "").strip()


def _clean_output(text: str) -> str:
    return _HEADER_RE.sub("", text or "", count=1).strip()


def _args(tc: dict) -> dict:
    raw = tc.get("args") or {}
    return {k: maybe_json(v) for k, v in raw.items()} if isinstance(raw, dict) else {}


def _tool_event(name: str, args: dict, ms: int | None, turn: dict) -> dict:
    if name == "run_command":
        turn["cmd_count"] += 1
        return {"kind": "command", "ts": ms, "cmd": clip(args.get("CommandLine") or "", 2000),
                "cwd": args.get("Cwd") or "", "exit_code": None, "duration_s": None, "output": "",
                "status": RUNNING}
    if name in ("edit_file", "write_file", "replace_file_content", "multi_replace_file_content"):
        path = str(args.get("Path") or args.get("TargetFile") or args.get("AbsolutePath") or "")
        if name == "write_file" or "Content" in args or "CodeContent" in args:
            kind, diff = "add", added_diff(str(args.get("Content") or args.get("CodeContent") or ""))
        else:
            kind = "update"
            chunks = args.get("ReplacementChunks")
            if isinstance(chunks, list):
                diff = "\n".join(make_diff(str(c.get("TargetContent", "")), str(c.get("ReplacementContent", "")), path)
                                 for c in chunks if isinstance(c, dict))
            else:
                diff = make_diff(str(args.get("Target") or args.get("TargetContent") or ""),
                                 str(args.get("Replacement") or args.get("ReplacementContent") or ""), path)
        if path:
            add_file(turn, path, kind)
        return {"kind": "file_change", "ts": ms, "changes": [{"path": path, "kind": kind, "diff": clip(diff, 10000)}],
                "status": RUNNING}
    turn["tool_count"] += 1
    summary = args.get("toolSummary") or ""
    shown = {k: v for k, v in args.items() if k not in ("toolSummary", "ArtifactMetadata", "WaitMsBeforeAsync")}
    if name == "call_mcp_tool":
        name = f"{args.get('ServerName', 'mcp')}.{args.get('ToolName', '?')}"
        shown = maybe_json(args.get("Arguments")) or {}
    elif name == "invoke_subagent":
        name = f"subagent:{args.get('TypeName') or args.get('Role') or 'agent'}"
        shown = {"role": args.get("Role"), "model": args.get("Model"), "prompt": args.get("Prompt")}
    text = shown if isinstance(shown, str) else json.dumps(shown, ensure_ascii=False)
    return {"kind": "tool", "ts": ms, "name": name, "summary": one_line(summary, 120),
            "input": clip(text, 1500), "output": "", "is_error": False, "status": RUNNING}


def parse_transcript(path: pathlib.Path) -> dict:
    turns: list[dict] = []
    cur: dict | None = None
    pending: list[dict] = []
    model = ""
    totals = {"input": 0, "cached": 0, "output": 0, "total": 0}

    def ensure(ts):
        nonlocal cur
        if cur is None:
            cur = new_turn(f"turn-{len(turns) + 1}", ts, model=model)
            turns.append(cur)
        return cur

    for step in iter_jsonl(path, MAX_TRANSCRIPT_BYTES):
        typ, status = step.get("type"), step.get("status")
        ms = to_ms(step.get("created_at"))
        if typ == "USER_INPUT":
            if cur is not None and cur["status"] == RUNNING:
                cur["status"] = "completed"
                cur["ended_ms"] = cur["ended_ms"] or ms
            cur = new_turn(f"step-{step.get('step_index', len(turns))}", step.get("created_at"), model=model)
            cur["prompt"] = clip(_clean_prompt(step.get("content") or ""), 8000)
            turns.append(cur)
            pending = []
        elif typ == "PLANNER_RESPONSE":
            tr = ensure(step.get("created_at"))
            model = step.get("model") or model
            tr["model"] = model or tr["model"]
            # input_tokens excludes cache hits; normalise to "prompt tokens incl. cache" like the other sources.
            cached = step.get("cache_read_tokens") or 0
            inp = (step.get("input_tokens") or 0) + cached
            out = step.get("output_tokens") or 0
            for tok in (tr["tokens"] or {"input": 0, "cached": 0, "output": 0, "total": 0}, totals):
                tok.update(input=tok["input"] + inp, cached=tok["cached"] + cached, output=tok["output"] + out)
                tok["total"] = tok["input"] + tok["output"]
                if tok is not totals:
                    tr["tokens"] = tok
            if step.get("thinking"):
                tr["events"].append({"kind": "thinking", "ts": ms, "text": clip(step["thinking"], 3000)})
            if step.get("content"):
                tr["events"].append({"kind": "message", "ts": ms, "text": clip(step["content"], 8000)})
                if not step.get("tool_calls"):
                    tr["final_message"] = clip(step["content"], 12000)
            for tc in step.get("tool_calls") or []:
                ev = _tool_event(tc.get("name") or "tool", _args(tc), ms, tr)
                tr["events"].append(ev)
                pending.append(ev)
            tr["ended_ms"] = ms
        elif typ == "GENERIC":
            tr = ensure(step.get("created_at"))
            ev = pending.pop(0) if pending else None
            body = _clean_output(step.get("content") or "")
            err = step.get("error")
            if ev is None:
                continue
            ev["status"] = {"DONE": "completed", "RUNNING": RUNNING, "ERROR": "failed"}.get(status, "completed")
            if ev["kind"] == "command":
                ev["output"] = clip(body or (err or ""), 4000)
                m = re.search(r"(?:exit code|Exit code)[:\s]+(-?\d+)", body)
                if m:
                    ev["exit_code"] = int(m.group(1))
                elif status == "ERROR":
                    ev["exit_code"] = 1
                elif status == "DONE" and ev["exit_code"] is None:
                    ev["exit_code"] = 0
            elif ev["kind"] == "tool":
                ev["output"] = clip(body or (err or ""), 2000)
                ev["is_error"] = status == "ERROR"
            elif ev["kind"] == "file_change" and status == "ERROR":
                ev["error"] = one_line(err or body, 300)
            tr["ended_ms"] = ms
        elif typ == "ERROR_MESSAGE":
            tr = ensure(step.get("created_at"))
            tr["events"].append({"kind": "error", "ts": ms, "text": clip(step.get("error") or "", 1500)})
    finish_turns(turns)
    return {"turns": turns, "model": model, "tokens": totals if totals["input"] or totals["output"] else None}


def _rows(limit: int, include_ids: set[str]) -> dict[str, dict]:
    db = antigravity_home() / "conversation_summaries.db"
    found: dict[str, dict] = {}
    if db.is_file():
        try:
            with sqlite_ro(db) as con:
                cols = {r[1] for r in con.execute("PRAGMA table_info(conversation_summaries)")}
                want = [c for c in ("conversation_id", "title", "preview", "step_count", "last_modified_time",
                                    "workspace_uris", "status", "agent_name", "parent_conversation_id",
                                    "not_fully_idle", "killed", "last_user_input_time") if c in cols]
                sql = f"SELECT {', '.join(want)} FROM conversation_summaries"
                rows = con.execute(sql + " ORDER BY last_modified_time DESC LIMIT ?", (limit,)).fetchall()
                if include_ids:
                    marks = ",".join("?" for _ in include_ids)
                    rows += con.execute(sql + f" WHERE conversation_id IN ({marks})", tuple(include_ids)).fetchall()
            for row in rows:
                r = dict(zip(want, row))
                found[r["conversation_id"]] = r
        except sqlite3.Error:
            pass
    brain = antigravity_home() / "brain"
    if brain.is_dir():
        # Conversations that the summary DB has not caught up with yet (or no DB at all).
        recent = sorted((p for p in brain.iterdir() if p.is_dir()), key=lambda p: _mtime(p), reverse=True)
        for p in recent[: max(limit, 1) * 2]:
            if p.name not in found and _transcript(p.name).is_file():
                found[p.name] = {"conversation_id": p.name}
    return found


def _mtime(p: pathlib.Path) -> float:
    try:
        return p.stat().st_mtime
    except OSError:
        return 0.0


def _annotation_title(conv_id: str) -> str:
    try:
        text = (antigravity_home() / "annotations" / f"{conv_id}.pbtxt").read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    m = re.search(r'title:"((?:[^"\\]|\\.)*)"', text)
    if not m:
        return ""
    try:
        return json.loads(f'"{m.group(1)}"')
    except ValueError:
        return m.group(1)


def _build(row: dict, parsed: dict | None, mtime_ms: int | None) -> dict:
    conv_id = row["conversation_id"]
    turns = (parsed or {}).get("turns") or []
    uris = maybe_json(row.get("workspace_uris") or "") or []
    cwd = file_uri_to_path(uris[0]) if isinstance(uris, list) and uris else ""
    db_status = str(row.get("status") or "")
    recent = mtime_ms is not None and time.time() * 1000 - mtime_ms < ACTIVE_WINDOW_S * 1000
    running = (db_status and "IDLE" not in db_status and "UNSPECIFIED" not in db_status) or bool(row.get("not_fully_idle")) or recent
    if row.get("killed"):
        running = False
    if turns:
        last = turns[-1]
        if running:
            last["status"] = RUNNING
        elif last["status"] == RUNNING:
            last["status"] = "completed"
    agent_name = row.get("agent_name") or ""
    title = row.get("title") or _annotation_title(conv_id) or next((t["prompt"] for t in turns if t["prompt"]), "") \
        or (f"{agent_name} sub-agent" if agent_name else "")
    updated = max(filter(None, [to_ms(row.get("last_modified_time")), mtime_ms]), default=None)
    return new_session(
        AGENT,
        conv_id,
        title=" ".join(str(title).split())[:160],
        cwd=cwd,
        project=project_name(cwd) if cwd else "",
        model=(parsed or {}).get("model") or "",
        status=RUNNING if running else ("stopped" if row.get("killed") else "idle"),
        source=f"subagent:{agent_name}" if agent_name else "agent",
        parent_id=row.get("parent_conversation_id") or "",
        started_ms=turns[0]["started_ms"] if turns else None,
        updated_ms=updated,
        tokens=(parsed or {}).get("tokens"),
        step_count=row.get("step_count"),
        turns=turns,
    )


def list_sessions(limit: int = 20, include_ids: set[str] | None = None) -> list[dict]:
    include_ids = set(include_ids or ())
    rows = _rows(limit, include_ids)
    entries = []
    for conv_id, row in rows.items():
        path = _transcript(conv_id)
        sig = stat_sig(path)
        mtime_ms = sig[0] // 1_000_000 if sig else None
        db_ms = to_ms(row.get("last_modified_time"))
        entries.append((max(filter(None, [mtime_ms, db_ms]), default=0), conv_id, row, path, sig, mtime_ms))
    entries.sort(key=lambda e: e[0], reverse=True)
    chosen = entries[:limit] + [e for e in entries[limit:] if e[1] in include_ids]
    if len(_watched) > 300:
        _watched.clear()
    out = []
    for _, conv_id, row, path, sig, mtime_ms in chosen:
        parsed = _cache.get(path, parse_transcript) if sig else None
        if sig:
            _watched.add(str(path))
        if not parsed and not row.get("title") and conv_id not in include_ids:
            continue
        out.append(_build(row, parsed, mtime_ms))
    return out


def load_session(session_id: str) -> dict | None:
    for s in list_sessions(limit=0, include_ids={session_id}):
        if s["id"] == session_id:
            return s
    return None


def fingerprint() -> str:
    home = antigravity_home()
    parts = [f"db:{stat_sig(home / 'conversation_summaries.db')}"]
    brain = home / "brain"
    if brain.is_dir():
        parts.append(f"brain:{stat_sig(brain)}")
    for p in sorted(_watched):
        parts.append(f"{p}:{stat_sig(pathlib.Path(p))}")
    return "|".join(parts)
