"""Claude Code sessions (CLI, Claude Desktop "Code" tab, IDE extensions).

Reads ``$CLAUDE_CONFIG_DIR/projects/<project>/<session>.jsonl`` transcripts and the live-process
registry ``$CLAUDE_CONFIG_DIR/sessions/<pid>.json`` (busy / idle). Only ``<digits>.json`` files are
read from that registry; the neighbouring ``*.key`` files hold peer tokens and are never opened.
"""

from __future__ import annotations

import json
import pathlib
import re
import time

from ..common import (
    RUNNING,
    add_file,
    added_diff,
    claude_home,
    clip,
    finish_turns,
    iter_jsonl,
    make_diff,
    new_session,
    new_turn,
    one_line,
    pid_alive,
    project_name,
    read_json,
    stat_sig,
    to_ms,
)
from ._cache import ParseCache

AGENT = "claude"
ACTIVE_WINDOW_S = 40
MAX_TRANSCRIPT_BYTES = 6 * 1024 * 1024
SHELL_TOOLS = {"Bash", "PowerShell", "BashOutput"}
_cache = ParseCache()
_watched: set[str] = set()

_STRIP_RE = re.compile(r"<(system-reminder|command-message|local-command-caveat)>.*?</\1>", re.S)
_CMD_NAME_RE = re.compile(r"<command-name>(.*?)</command-name>", re.S)
_CMD_ARGS_RE = re.compile(r"<command-args>(.*?)</command-args>", re.S)


def _clean_prompt(text: str) -> str:
    name = _CMD_NAME_RE.search(text)
    if name:
        args = _CMD_ARGS_RE.search(text)
        return f"{name.group(1).strip()} {args.group(1).strip() if args else ''}".strip()
    if "<local-command-stdout>" in text:
        return ""
    return _STRIP_RE.sub("", text).strip()


def _blocks(message: dict) -> list:
    content = message.get("content")
    if isinstance(content, str):
        return [{"type": "text", "text": content}]
    return content if isinstance(content, list) else []


def _result_text(block: dict) -> str:
    content = block.get("content")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(c.get("text", "") for c in content if isinstance(c, dict) and c.get("type") == "text")
    return ""


def _tool_event(name: str, inp: dict, ms: int | None, turn: dict) -> dict:
    inp = inp if isinstance(inp, dict) else {}
    if name in SHELL_TOOLS:
        turn["cmd_count"] += 1
        return {"kind": "command", "ts": ms, "cmd": clip(inp.get("command") or inp.get("bash_id") or "", 2000),
                "description": one_line(inp.get("description") or "", 120), "exit_code": None,
                "duration_s": None, "output": "", "status": RUNNING}
    if name in ("Edit", "MultiEdit", "Write"):
        path = str(inp.get("file_path") or "")
        if name == "Write":
            kind, diff = "add", added_diff(str(inp.get("content") or ""))
        elif name == "MultiEdit":
            kind = "update"
            diff = "\n".join(make_diff(str(e.get("old_string", "")), str(e.get("new_string", "")), path)
                             for e in inp.get("edits") or [] if isinstance(e, dict))
        else:
            kind, diff = "update", make_diff(str(inp.get("old_string") or ""), str(inp.get("new_string") or ""), path)
        if path:
            add_file(turn, path, kind)
        return {"kind": "file_change", "ts": ms, "changes": [{"path": path, "kind": kind, "diff": clip(diff, 10000)}],
                "status": RUNNING}
    turn["tool_count"] += 1
    if name in ("Agent", "Task"):
        name = f"subagent:{inp.get('subagent_type') or 'general'}"
    summary = inp.get("description") or inp.get("file_path") or inp.get("pattern") or inp.get("url") or ""
    return {"kind": "tool", "ts": ms, "name": name, "summary": one_line(summary, 120),
            "input": clip(json.dumps(inp, ensure_ascii=False), 1500), "output": "", "is_error": False,
            "status": RUNNING}


def parse_transcript(path: pathlib.Path) -> dict:
    turns: list[dict] = []
    cur: dict | None = None
    by_tool_id: dict[str, dict] = {}
    seen_msgs: set[str] = set()
    meta = {"cwd": "", "title": "", "name": "", "model": "", "branch": "", "last_stop": ""}

    def ensure(ts):
        nonlocal cur
        if cur is None:
            cur = new_turn(f"turn-{len(turns) + 1}", ts)
            turns.append(cur)
        return cur

    for obj in iter_jsonl(path, MAX_TRANSCRIPT_BYTES):
        typ = obj.get("type")
        if typ == "custom-title":
            meta["title"] = obj.get("customTitle") or meta["title"]
            continue
        if typ == "agent-name":
            meta["name"] = obj.get("agentName") or meta["name"]
            continue
        if typ not in ("user", "assistant") or obj.get("isSidechain"):
            continue
        meta["cwd"] = obj.get("cwd") or meta["cwd"]
        meta["branch"] = obj.get("gitBranch") or meta["branch"]
        ts = obj.get("timestamp")
        ms = to_ms(ts)
        msg = obj.get("message") or {}
        blocks = _blocks(msg)
        if typ == "user":
            results = [b for b in blocks if isinstance(b, dict) and b.get("type") == "tool_result"]
            for b in results:
                ev = by_tool_id.pop(b.get("tool_use_id"), None)
                if not ev:
                    continue
                text = _result_text(b)
                err = bool(b.get("is_error"))
                ev["status"] = "failed" if err else "completed"
                if ev["kind"] == "command":
                    ev["output"] = clip(text, 4000)
                    ev["exit_code"] = 1 if err else 0
                    m = re.search(r"[Ee]xit code[:\s]+(-?\d+)", text[:400])
                    if m:
                        ev["exit_code"] = int(m.group(1))
                elif ev["kind"] == "tool":
                    ev["output"] = clip(text, 2000)
                    ev["is_error"] = err
                elif err:
                    ev["error"] = one_line(text, 300)
                if cur:
                    cur["ended_ms"] = ms
            if results or obj.get("isMeta") or obj.get("toolUseResult") is not None:
                continue
            text = "\n".join(b.get("text", "") for b in blocks if isinstance(b, dict) and b.get("type") == "text")
            prompt = _clean_prompt(text)
            if not prompt:
                continue
            if cur is not None and cur["status"] == RUNNING:
                cur["status"] = "completed"
            cur = new_turn(obj.get("uuid") or f"turn-{len(turns) + 1}", ts, prompt=clip(prompt, 8000))
            turns.append(cur)
            continue
        # assistant
        tr = ensure(ts)
        meta["model"] = msg.get("model") or meta["model"]
        if msg.get("model") and not str(msg["model"]).startswith("<"):
            tr["model"] = msg["model"]
        mid = msg.get("id") or ""
        usage = msg.get("usage") or {}
        if mid and mid not in seen_msgs and usage:
            seen_msgs.add(mid)
            tok = tr["tokens"] or {"input": 0, "cached": 0, "output": 0, "total": 0}
            fresh = (usage.get("input_tokens") or 0) + (usage.get("cache_creation_input_tokens") or 0)
            cached = usage.get("cache_read_input_tokens") or 0
            tok["input"] += fresh + cached
            tok["cached"] += cached
            tok["output"] += usage.get("output_tokens") or 0
            tok["total"] = tok["input"] + tok["output"]
            tr["tokens"] = tok
        meta["last_stop"] = msg.get("stop_reason") or meta["last_stop"]
        for b in blocks:
            if not isinstance(b, dict):
                continue
            bt = b.get("type")
            if bt == "text" and b.get("text", "").strip():
                tr["events"].append({"kind": "message", "ts": ms, "text": clip(b["text"], 8000)})
                tr["final_message"] = clip(b["text"], 12000)
            elif bt == "thinking" and (b.get("thinking") or "").strip():
                tr["events"].append({"kind": "thinking", "ts": ms, "text": clip(b["thinking"], 3000)})
            elif bt == "tool_use":
                ev = _tool_event(b.get("name") or "tool", b.get("input") or {}, ms, tr)
                tr["events"].append(ev)
                if b.get("id"):
                    by_tool_id[b["id"]] = ev
        tr["ended_ms"] = ms
    finish_turns(turns)
    return {"turns": turns, **meta}


def _live() -> dict[str, dict]:
    out = {}
    folder = claude_home() / "sessions"
    if not folder.is_dir():
        return out
    for p in folder.glob("*.json"):
        if not p.stem.isdigit():
            continue
        data = read_json(p)
        if isinstance(data, dict) and data.get("sessionId") and pid_alive(data.get("pid")):
            out[data["sessionId"]] = data
    return out


def _files(limit: int, include_ids: set[str]) -> list[pathlib.Path]:
    projects = claude_home() / "projects"
    if not projects.is_dir():
        return []
    files = []
    for proj in projects.iterdir():
        if proj.is_dir():
            files.extend(proj.glob("*.jsonl"))
    keyed = []
    for f in files:
        sig = stat_sig(f)
        if sig:
            keyed.append((sig[0], f))
    keyed.sort(key=lambda x: x[0], reverse=True)
    chosen = [f for _, f in keyed[:limit]]
    if include_ids:
        chosen += [f for _, f in keyed[limit:] if f.stem in include_ids]
    return chosen


def _build(path: pathlib.Path, parsed: dict, live: dict | None) -> dict:
    turns = parsed["turns"]
    sig = stat_sig(path)
    mtime_ms = sig[0] // 1_000_000 if sig else None
    if live:
        running = live.get("status") == "busy"
    else:
        running = mtime_ms is not None and time.time() * 1000 - mtime_ms < ACTIVE_WINDOW_S * 1000 \
            and parsed.get("last_stop") != "end_turn"
    if turns:
        last = turns[-1]
        if running:
            last["status"] = RUNNING
        elif last["status"] == RUNNING:
            last["status"] = "completed"
    tokens = None
    for t in turns:
        if t.get("tokens"):
            tokens = tokens or {"input": 0, "cached": 0, "output": 0, "total": 0}
            for k in tokens:
                tokens[k] += t["tokens"].get(k, 0)
    title = (live or {}).get("name") or parsed.get("title") or parsed.get("name") \
        or next((t["prompt"] for t in turns if t["prompt"]), "")
    cwd = parsed.get("cwd") or (live or {}).get("cwd") or ""
    return new_session(
        AGENT,
        path.stem,
        title=" ".join(str(title).split())[:160],
        cwd=cwd,
        project=project_name(cwd),
        model=parsed.get("model") or "",
        status=RUNNING if running else "idle",
        source=(live or {}).get("entrypoint") or ("live" if live else ""),
        branch=parsed.get("branch") or "",
        started_ms=turns[0]["started_ms"] if turns else None,
        updated_ms=mtime_ms,
        tokens=tokens,
        turns=turns,
    )


def list_sessions(limit: int = 20, include_ids: set[str] | None = None) -> list[dict]:
    include_ids = set(include_ids or ())
    live = _live()
    if len(_watched) > 300:
        _watched.clear()
    out = []
    for f in _files(limit, include_ids):
        _watched.add(str(f))
        parsed = _cache.get(f, parse_transcript)
        if not parsed["turns"] and f.stem not in include_ids:
            continue
        out.append(_build(f, parsed, live.get(f.stem)))
    return out


def load_session(session_id: str) -> dict | None:
    for s in list_sessions(limit=0, include_ids={session_id}):
        if s["id"] == session_id:
            return s
    return None


def fingerprint() -> str:
    home = claude_home()
    parts = []
    projects = home / "projects"
    if projects.is_dir():
        parts.append(f"projects:{stat_sig(projects)}")
        for proj in projects.iterdir():
            parts.append(f"{proj.name}:{stat_sig(proj)}")
    sessions = home / "sessions"
    if sessions.is_dir():
        for p in sorted(sessions.glob("*.json")):
            parts.append(f"{p.name}:{stat_sig(p)}")
    for p in sorted(_watched):
        parts.append(f"{p}:{stat_sig(pathlib.Path(p))}")
    return "|".join(parts)
