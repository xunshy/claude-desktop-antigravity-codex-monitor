"""OpenAI Codex CLI / app sessions: ``$CODEX_HOME/state_*.sqlite`` + ``sessions/**/rollout-*.jsonl``."""

from __future__ import annotations

import json
import pathlib
import sqlite3
import time
from datetime import datetime, timedelta

from ..common import (
    RUNNING,
    add_file,
    added_diff,
    clean_path,
    clip,
    codex_home,
    finish_turns,
    iter_jsonl,
    new_session,
    new_turn,
    project_name,
    sqlite_ro,
    stat_sig,
    to_ms,
)
from ._cache import ParseCache

AGENT = "codex"
STALE_S = 15 * 60
_cache = ParseCache()
_watched: set[str] = set()  # rollouts shown recently; their changes bump the fingerprint


def _state_db() -> pathlib.Path | None:
    dbs = list(codex_home().glob("state_*.sqlite"))
    return max(dbs, key=lambda p: p.stat().st_mtime) if dbs else None


def _source_label(raw: str) -> str:
    raw = raw or ""
    if raw.startswith("{"):
        return "subagent"
    return {"exec": "exec", "vscode": "app", "cli": "cli", "tui": "cli"}.get(raw, raw or "")


def strip_footer(text: str) -> str:
    for marker in ("[EXECUTION DISCIPLINE]", "<!-- agent-monitor -->"):
        idx = text.find(marker)
        if idx != -1:
            text = text[:idx]
    return text.strip()


def _read_header(path: pathlib.Path) -> dict | None:
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            line = fh.readline()
        obj = json.loads(line) if line else None
    except (OSError, ValueError):
        return None
    if not isinstance(obj, dict) or obj.get("type") != "session_meta":
        return None
    pl = obj.get("payload") or {}
    return {
        "id": pl.get("id") or pl.get("session_id") or "",
        "source": pl.get("source") if isinstance(pl.get("source"), str) else json.dumps(pl.get("source") or ""),
        "cwd": clean_path(pl.get("cwd") or ""),
        "created": obj.get("timestamp") or pl.get("timestamp"),
    }


def _threads(limit: int, include_ids: set[str]) -> dict[str, dict]:
    found: dict[str, dict] = {}
    db = _state_db()
    if db and db.is_file():
        try:
            with sqlite_ro(db) as con:
                cols = {r[1] for r in con.execute("PRAGMA table_info(threads)")}
                want = [c for c in ("id", "rollout_path", "cwd", "created_at", "updated_at", "model",
                                    "reasoning_effort", "tokens_used", "source", "title",
                                    "first_user_message", "archived") if c in cols]
                where = "WHERE COALESCE(archived, 0) = 0" if "archived" in cols else ""
                sql = f"SELECT {', '.join(want)} FROM threads {where}"
                rows = con.execute(sql + " ORDER BY updated_at DESC LIMIT ?", (limit,)).fetchall()
                if include_ids:
                    marks = ",".join("?" for _ in include_ids)
                    joiner = "AND" if where else "WHERE"
                    rows += con.execute(sql + f" {joiner} id IN ({marks})", tuple(include_ids)).fetchall()
            for row in rows:
                r = dict(zip(want, row))
                found[r["id"]] = {
                    "id": r["id"],
                    "rollout": clean_path(r.get("rollout_path")),
                    "cwd": clean_path(r.get("cwd")),
                    "created": r.get("created_at"),
                    "model": r.get("model") or "",
                    "effort": r.get("reasoning_effort") or "",
                    "tokens_used": r.get("tokens_used") or 0,
                    "source": r.get("source") or "",
                    "title": (r.get("title") or r.get("first_user_message") or "").strip(),
                }
        except sqlite3.Error:
            pass

    sessions_dir = codex_home() / "sessions"
    if db:
        today = datetime.now()
        day_dirs = [sessions_dir / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.day:02d}"
                    for d in (today - timedelta(days=n) for n in range(3))]
    else:
        day_dirs = [p for p in sessions_dir.glob("*/*/*") if p.is_dir()]
    for day in day_dirs:
        if not day.is_dir():
            continue
        for fp in day.glob("rollout-*.jsonl"):
            hdr = None
            if not any(str(fp) == t["rollout"] for t in found.values()):
                hdr = _read_header(fp)
            if not hdr or not hdr["id"] or hdr["id"] in found:
                continue
            found[hdr["id"]] = {"id": hdr["id"], "rollout": str(fp), "cwd": hdr["cwd"], "created": hdr["created"],
                                "model": "", "effort": "", "tokens_used": 0, "source": hdr["source"], "title": ""}
    for th in found.values():
        sig = stat_sig(pathlib.Path(th["rollout"])) if th["rollout"] else None
        th["mtime_ms"] = sig[0] // 1_000_000 if sig else (to_ms(th["created"]) or 0)
    return found


def _format_cmd(item: dict) -> str:
    parsed = item.get("parsed_cmd")
    if isinstance(parsed, list):
        parts = [p.get("cmd", "") for p in parsed if isinstance(p, dict) and p.get("cmd")]
        if parts:
            return " && ".join(parts)
    cmd = item.get("command")
    if isinstance(cmd, list):
        if len(cmd) >= 3 and str(cmd[1]).lower() in ("-command", "-c", "/c"):
            return str(cmd[2])
        return " ".join(str(x) for x in cmd)
    return str(cmd or "")


def _texts(content) -> str:
    out = []
    for c in content or []:
        if isinstance(c, dict):
            out.append(c.get("text") or c.get("Text") or "")
        elif isinstance(c, str):
            out.append(c)
    return "\n".join(x for x in out if x).strip()


def parse_rollout(path: pathlib.Path) -> list[dict]:
    turns: list[dict] = []
    cur: dict | None = None
    model = effort = cwd = ""

    def ensure(turn_id, ts):
        nonlocal cur
        if cur is None or (turn_id and cur["turn_id"] != turn_id):
            cur = new_turn(turn_id or f"turn-{len(turns) + 1}", ts, model=model, effort=effort, cwd=cwd)
            turns.append(cur)
        return cur

    for obj in iter_jsonl(path):
        t, ts, pl = obj.get("type"), obj.get("timestamp"), obj.get("payload") or {}
        if t == "turn_context":
            model = pl.get("model") or model
            effort = pl.get("effort") or pl.get("reasoning_effort") or effort
            cwd = clean_path(pl.get("cwd") or cwd)
            tr = ensure(pl.get("turn_id"), ts)
            tr.update(model=model, effort=effort, cwd=cwd)
            continue
        if t != "event_msg":
            continue
        sub = pl.get("type")
        if sub == "task_started":
            tid = (pl.get("turn_attribution") or {}).get("turn_id") or pl.get("turn_id")
            ensure(tid, ts)["started_ms"] = to_ms(ts)
        elif sub == "thread_settings_applied":
            model = (pl.get("thread_settings") or {}).get("model") or model
            if cur:
                cur["model"] = model
        elif sub == "item_completed":
            tr = ensure(pl.get("turn_id"), ts)
            item = pl.get("item") or {}
            kind = item.get("type")
            ms = to_ms(ts)
            if kind == "UserMessage":
                text = _texts(item.get("content"))
                if text and not tr["prompt"]:
                    tr["prompt"] = clip(strip_footer(text), 8000)
            elif kind == "AgentMessage":
                text = _texts(item.get("content"))
                if text:
                    if item.get("phase") == "commentary":
                        tr["events"].append({"kind": "message", "ts": ms, "text": clip(text, 6000)})
                    else:
                        tr["final_message"] = clip(text, 12000)
            elif kind == "Reasoning":
                summary = _texts(item.get("summary_text") or [])
                if summary:
                    tr["events"].append({"kind": "thinking", "ts": ms, "text": clip(summary, 3000)})
            elif kind == "CommandExecution":
                dur = item.get("duration") or {}
                dur_s = round(dur.get("secs", 0) + dur.get("nanos", 0) / 1e9, 2) if isinstance(dur, dict) and "secs" in dur else None
                tr["cmd_count"] += 1
                tr["events"].append({"kind": "command", "ts": ms, "cmd": clip(_format_cmd(item), 2000),
                                     "exit_code": item.get("exit_code"), "duration_s": dur_s,
                                     "output": clip(item.get("aggregated_output") or "", 4000)})
            elif kind == "FileChange":
                changes = []
                for fpath, meta in (item.get("changes") or {}).items():
                    p = clean_path(fpath)
                    meta = meta if isinstance(meta, dict) else {}
                    fkind = meta.get("type", "update")
                    diff = meta.get("unified_diff") or (added_diff(str(meta["content"])) if meta.get("content") else "")
                    changes.append({"path": p, "kind": fkind, "diff": clip(diff, 10000)})
                    add_file(tr, p, fkind)
                if changes:
                    tr["events"].append({"kind": "file_change", "ts": ms, "changes": changes})
            elif kind == "McpToolCall":
                tr["tool_count"] += 1
                result = item.get("result")
                tr["events"].append({"kind": "tool", "ts": ms,
                                     "name": f"{item.get('server', 'mcp')}.{item.get('tool', '?')}",
                                     "input": clip(json.dumps(item.get("arguments") or {}, ensure_ascii=False), 1500),
                                     "output": clip(json.dumps(result, ensure_ascii=False) if result is not None else "", 2000),
                                     "is_error": bool(item.get("error"))})
            elif kind == "Extension":
                tr["tool_count"] += 1
                tr["events"].append({"kind": "tool", "ts": ms, "name": item.get("kind") or "extension",
                                     "input": clip(item.get("query") or "", 500), "output": "", "is_error": False})
        elif sub == "token_count":
            info = pl.get("info") or {}
            usage = info.get("total_token_usage") or info.get("last_token_usage") or {}
            if cur and usage:
                cur["tokens"] = {
                    "input": usage.get("input_tokens", 0) or 0,
                    "cached": usage.get("cached_input_tokens", 0) or 0,
                    "output": usage.get("output_tokens", 0) or 0,
                    "reasoning": usage.get("reasoning_output_tokens", 0) or 0,
                    "total": usage.get("total_tokens", 0) or 0,
                }
        elif sub in ("task_complete", "turn_aborted"):
            tid = (pl.get("turn_attribution") or {}).get("turn_id") or pl.get("turn_id")
            tr = ensure(tid, ts)
            tr["ended_ms"] = to_ms(ts)
            if sub == "turn_aborted" or pl.get("status") == "aborted":
                tr["status"] = "aborted"
            elif pl.get("error") or pl.get("status") in ("error", "failed"):
                tr["status"] = "failed"
            elif tr["status"] == RUNNING:
                tr["status"] = "completed"
            if pl.get("last_agent_message"):
                tr["final_message"] = clip(pl["last_agent_message"], 12000)
    finish_turns(turns)
    return turns


def _session(th: dict, turns: list[dict]) -> dict:
    last = turns[-1] if turns else None
    status = last["status"] if last else "idle"
    if status == RUNNING and time.time() * 1000 - (th.get("mtime_ms") or 0) > STALE_S * 1000:
        status = "stalled"
        last["status"] = "stalled"
    if status in ("completed",):
        status = "idle"
    tokens = None
    for t in reversed(turns):
        if t.get("tokens"):
            tokens = dict(t["tokens"])
            break
    title = th.get("title") or next((t["prompt"] for t in turns if t["prompt"]), "")
    return new_session(
        AGENT,
        th["id"],
        title=" ".join(title.split())[:160],
        cwd=th["cwd"],
        project=project_name(th["cwd"]),
        model=th.get("model") or next((t["model"] for t in reversed(turns) if t.get("model")), ""),
        effort=th.get("effort") or next((t.get("effort", "") for t in reversed(turns) if t.get("effort")), ""),
        status=status,
        source=_source_label(th.get("source", "")),
        started_ms=to_ms(th.get("created")) or (turns[0]["started_ms"] if turns else None),
        updated_ms=th.get("mtime_ms"),
        tokens=tokens,
        turns=turns,
    )


def list_sessions(limit: int = 20, include_ids: set[str] | None = None) -> list[dict]:
    include_ids = set(include_ids or ())
    threads = _threads(limit, include_ids)
    ordered = sorted(threads.values(), key=lambda x: x["mtime_ms"] or 0, reverse=True)
    chosen = ordered[:limit] + [t for t in ordered[limit:] if t["id"] in include_ids]
    if len(_watched) > 300:
        _watched.clear()
    out = []
    for th in chosen:
        path = pathlib.Path(th["rollout"]) if th["rollout"] else None
        if path:
            _watched.add(str(path))
        turns = _cache.get(path, parse_rollout) if path and path.is_file() else []
        if not turns and th["id"] not in include_ids:
            continue
        out.append(_session(th, turns))
    return out


def load_session(session_id: str) -> dict | None:
    for s in list_sessions(limit=0, include_ids={session_id}):
        if s["id"] == session_id:
            return s
    return None


def fingerprint() -> str:
    parts = []
    db = _state_db()
    if db:
        for p in (db, db.with_name(db.name + "-wal")):
            parts.append(f"{p.name}:{stat_sig(p)}")
    sessions_dir = codex_home() / "sessions"
    today = datetime.now()
    for d in (today - timedelta(days=n) for n in range(2)):
        day = sessions_dir / f"{d.year:04d}" / f"{d.month:02d}" / f"{d.day:02d}"
        if day.is_dir():
            for fp in sorted(day.glob("rollout-*.jsonl")):
                parts.append(f"{fp.name}:{stat_sig(fp)}")
    for p in sorted(_watched):
        parts.append(f"{p}:{stat_sig(pathlib.Path(p))}")
    return "|".join(parts)
