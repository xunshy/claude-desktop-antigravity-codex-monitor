"""Aggregate every source into one state, plus compact text digests for agents."""

from __future__ import annotations

import hashlib
import json
import time
from typing import Any

from . import dispatch, registry
from .common import AGENTS, RUNNING, clip, enabled_agents, new_session, new_turn, now_ms, one_line, path_key, project_name, stat_sig
from .sources import SOURCES

DEFAULT_LIMIT = 15
MAX_DETAIL_BYTES = 700_000
ACTIVE = (RUNNING, "queued")


# ------------------------------------------------------------- dispatches --
def _pending_session(d: dict) -> dict:
    status = d.get("status") or "queued"
    started = d.get("started_ms")
    turn = new_turn("pending-" + d["dispatch_id"], started, status=RUNNING if status in ACTIVE else status,
                    prompt=d.get("prompt_preview") or "", model=d.get("model") or "")
    turn["ended_ms"] = d.get("ended_ms")
    turn["duration_s"] = round((d["ended_ms"] - started) / 1000, 1) if d.get("ended_ms") and started else None
    if status in ACTIVE:
        turn["events"].append({"kind": "message", "ts": started,
                               "text": "Dispatched — waiting for Codex to start and write its event stream…"})
    if d.get("error"):
        turn["events"].append({"kind": "error", "ts": d.get("ended_ms"), "text": d["error"]})
    turn["final_message"] = d.get("last_message") or ""
    sid = d.get("session_id") or d["dispatch_id"]
    return new_session("codex", sid, title=d.get("title") or one_line(d.get("prompt_preview"), 120),
                       cwd=d.get("workdir") or d.get("target_root") or "",
                       project=project_name(d.get("workdir") or d.get("target_root") or ""),
                       model=d.get("model") or "", effort=d.get("effort") or "",
                       status=RUNNING if status in ACTIVE else status, source="exec",
                       started_ms=started, updated_ms=d.get("ended_ms") or started, tokens=d.get("tokens"),
                       turns=[turn])


def _attach_dispatches(sessions: list[dict], dispatches: list[dict]) -> list[dict]:
    codex = {s["id"]: s for s in sessions if s["agent"] == "codex"}
    extra = []
    for d in dispatches:
        if d.get("agent", "codex") != "codex":
            continue
        info = {"dispatch_id": d["dispatch_id"], "host": d.get("host") or "", "status": d.get("status"),
                "mode": d.get("mode"), "sandbox": d.get("sandbox"), "started_ms": d.get("started_ms")}
        session = codex.get(d.get("session_id") or "")
        if session is None:
            if d.get("status") in ACTIVE or d.get("status") == "failed":
                session = _pending_session(d)
                codex[session["id"]] = session
                extra.append(session)
            else:
                continue
        if d["dispatch_id"] not in session["dispatch_ids"]:
            session["dispatch_ids"].append(d["dispatch_id"])
        session.setdefault("dispatches", []).append(info)
        session["dispatched_by"] = session.get("dispatched_by") or info["host"]
        if d.get("status") in ACTIVE:
            session["status"] = RUNNING
        elif d.get("status") == "failed" and session["status"] not in (RUNNING,):
            session["status"] = "failed"
    return sessions + extra


# ------------------------------------------------------------------ build --
def collect(limit: int = DEFAULT_LIMIT, agents: tuple[str, ...] | None = None,
            include: dict[str, set[str]] | None = None) -> tuple[list[dict], list[dict]]:
    agents = tuple(a for a in (agents or enabled_agents()) if a in enabled_agents())
    include = {k: set(v) for k, v in (include or {}).items()}
    dispatches = dispatch.list_dispatches(60) if "codex" in agents else []
    # Keep recent / active dispatched Codex sessions visible even when they fall outside ``limit``.
    for d in dispatches[:10]:
        if d.get("session_id"):
            include.setdefault("codex", set()).add(d["session_id"])
    sessions: list[dict] = []
    for agent in agents:
        try:
            sessions += SOURCES[agent].list_sessions(limit=limit, include_ids=include.get(agent))
        except Exception as exc:  # one broken source must not take the monitor down
            sessions.append(new_session(agent, "_error", title=f"{agent} source error: {type(exc).__name__}: {exc}",
                                        status="failed"))
    sessions = _attach_dispatches(sessions, dispatches)
    sessions.sort(key=lambda s: (s["status"] == RUNNING, s.get("updated_ms") or 0), reverse=True)
    return sessions, dispatches


def _last_activity(s: dict) -> str:
    for t in reversed(s["turns"]):
        for ev in reversed(t["events"]):
            line = describe_event(ev)
            if line:
                return line
        if t.get("prompt"):
            return "› " + one_line(t["prompt"], 140)
    return ""


def summary(s: dict) -> dict:
    turns = s["turns"]
    last = turns[-1] if turns else {}
    files = {path_key(f["path"]) for t in turns for f in t["files"]}
    keep = ("agent", "id", "key", "title", "cwd", "project", "model", "effort", "status", "source", "parent_id",
            "started_ms", "updated_ms", "tokens", "dispatch_ids", "dispatched_by", "branch", "step_count")
    out = {k: s.get(k) for k in keep if k in s}
    out.update(
        turn_count=len(turns),
        cmd_count=sum(t["cmd_count"] for t in turns),
        tool_count=sum(t.get("tool_count", 0) for t in turns),
        file_count=len(files),
        last_activity=_last_activity(s),
        last_prompt=one_line(last.get("prompt", ""), 200),
        dispatches=s.get("dispatches", []),
    )
    return out


def fingerprint(extra: Any = None) -> str:
    parts = [SOURCES[a].fingerprint() for a in enabled_agents()]
    parts.append(str(stat_sig(registry.registry_path())))
    parts.append(str(stat_sig(registry.legacy_path())))
    # Running/idle decisions depend on wall-clock recency; re-evaluate every 10s.
    parts.append(str(int(time.time() // 10)))
    parts.append(json.dumps(extra, sort_keys=True, default=str))
    return hashlib.sha256("\n".join(parts).encode("utf-8", "replace")).hexdigest()[:24]


def build_state(limit: int = DEFAULT_LIMIT, agents: tuple[str, ...] | None = None, focus: str = "") -> dict:
    include: dict[str, set[str]] = {}
    if focus and ":" in focus:
        agent, sid = focus.split(":", 1)
        include[agent] = {sid}
    sessions, dispatches = collect(limit, agents, include)
    counts = {a: {"enabled": a in enabled_agents(), "sessions": 0, "running": 0} for a in AGENTS}
    for s in sessions:
        c = counts[s["agent"]]
        c["sessions"] += 1
        c["running"] += s["status"] == RUNNING
    return {
        "generated_ms": now_ms(),
        "agents": counts,
        "sessions": [summary(s) for s in sessions],
        "dispatches": [{k: d.get(k) for k in ("dispatch_id", "host", "status", "title", "session_id", "workdir",
                                              "mode", "sandbox", "effort", "model", "started_ms", "ended_ms",
                                              "exit_code", "error", "files", "commands")}
                       for d in dispatches[:20]],
    }


def find_session(key: str) -> dict | None:
    """Look up by ``agent:id``, a bare session id, or a dispatch id."""
    key = (key or "").strip()
    if not key:
        return None
    if ":" in key and key.split(":", 1)[0] in AGENTS:
        agent, sid = key.split(":", 1)
        sessions, _ = collect(DEFAULT_LIMIT, (agent,), {agent: {sid}})
        return next((s for s in sessions if s["id"] == sid or sid in s["dispatch_ids"]), None)
    d = registry.get(key)
    if d:
        sid = d.get("session_id") or key
        sessions, _ = collect(DEFAULT_LIMIT, ("codex",), {"codex": {sid}} if d.get("session_id") else {})
        return next((s for s in sessions if s["id"] == sid or key in s["dispatch_ids"]), None)
    for agent in enabled_agents():
        s = SOURCES[agent].load_session(key)
        if s:
            return s
    return None


def detail(s: dict, max_turns: int = 30, max_events: int = 400, max_bytes: int = MAX_DETAIL_BYTES) -> dict:
    out = dict(s)
    out["summary"] = summary(s)
    turns = s["turns"][-max_turns:]
    out["hidden_turns"] = len(s["turns"]) - len(turns)
    trimmed = []
    for t in turns:
        t = dict(t)
        evs = t["events"]
        t["hidden_events"] = max(0, len(evs) - max_events)
        t["events"] = evs[-max_events:]
        trimmed.append(t)
    out["turns"] = trimmed
    size = len(json.dumps(out, ensure_ascii=False, default=str).encode("utf-8"))
    budget = 3000
    while size > max_bytes and budget >= 200:
        for t in out["turns"]:
            for ev in t["events"]:
                for k in ("output", "text", "input"):
                    if isinstance(ev.get(k), str) and len(ev[k]) > budget:
                        ev[k] = ev[k][:budget] + "\n… (trimmed)"
                for ch in ev.get("changes") or []:
                    if len(ch.get("diff", "")) > budget * 2:
                        ch["diff"] = ch["diff"][: budget * 2] + "\n… (trimmed)"
        size = len(json.dumps(out, ensure_ascii=False, default=str).encode("utf-8"))
        budget //= 2
    while size > max_bytes and len(out["turns"]) > 1:
        out["turns"].pop(0)
        out["hidden_turns"] += 1
        size = len(json.dumps(out, ensure_ascii=False, default=str).encode("utf-8"))
    return out


# ---------------------------------------------------------------- digests --
def describe_event(ev: dict) -> str:
    k = ev.get("kind")
    if k == "command":
        code = ev.get("exit_code")
        tail = "running" if ev.get("status") == RUNNING and code is None else f"exit {code}" if code is not None else ""
        dur = f", {ev['duration_s']}s" if ev.get("duration_s") else ""
        return f"$ {one_line(ev.get('cmd'), 140)}" + (f"  → {tail}{dur}" if tail else "")
    if k == "file_change":
        return "✎ " + ", ".join(f"{c.get('kind', 'edit')} {c.get('path')}" for c in ev.get("changes", [])[:4])
    if k == "tool":
        flag = " ✗" if ev.get("is_error") else ""
        hint = ev.get("summary") or one_line(ev.get("input"), 80)
        return f"⚙ {ev.get('name')}{flag}" + (f" — {hint}" if hint else "")
    if k == "message":
        return "💬 " + one_line(ev.get("text"), 160)
    if k == "error":
        return "⚠ " + one_line(ev.get("text"), 160)
    return ""


def _ago(ms: int | None) -> str:
    if not ms:
        return "-"
    s = max(0, (now_ms() - ms) // 1000)
    if s < 60:
        return f"{s}s ago"
    if s < 3600:
        return f"{s // 60}m ago"
    if s < 86400:
        return f"{s // 3600}h ago"
    return f"{s // 86400}d ago"


def _tokens(t: dict | None) -> str:
    if not t:
        return ""
    def k(n):
        return f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.1f}k" if n >= 1e3 else str(n)
    return f"tokens in {k(t.get('input', 0))} (cached {k(t.get('cached', 0))}) / out {k(t.get('output', 0))}"


def session_line(s: dict) -> str:
    bits = [f"[{s['agent']}] {s['key']}", s.get("status", "").upper(), s.get("project") or "-",
            s.get("model") or "-", _ago(s.get("updated_ms"))]
    return " · ".join(bits) + (f"\n    {one_line(s.get('title'), 120)}" if s.get("title") else "")


def session_digest(s: dict, max_events: int = 12, since_ms: int | None = None) -> str:
    lines = [session_line(s)]
    if s.get("cwd"):
        lines.append(f"    cwd: {s['cwd']}")
    if s.get("dispatch_ids"):
        lines.append(f"    dispatches: {', '.join(s['dispatch_ids'][-3:])}")
    tok = _tokens(s.get("tokens"))
    if tok:
        lines.append(f"    {tok}")
    turn = s["turns"][-1] if s["turns"] else None
    if turn:
        lines.append(f"Latest turn ({turn['status']}, {len(s['turns'])} turn(s) total):")
        if turn.get("prompt"):
            lines.append("  Prompt: " + one_line(turn["prompt"], 300))
        evs = [e for e in turn["events"] if since_ms is None or (e.get("ts") or 0) > since_ms]
        described = [d for d in (describe_event(e) for e in evs) if d]
        if len(described) > max_events:
            lines.append(f"  … {len(described) - max_events} earlier event(s)")
        lines += ["  " + d for d in described[-max_events:]]
        if turn["files"]:
            lines.append("  Files touched: " + ", ".join(f"{f['path']} ({f['kind']})" for f in turn["files"][:12]))
        if turn.get("final_message") and turn["status"] != RUNNING:
            lines.append("  Final message:\n    " + clip(turn["final_message"], 2500).replace("\n", "\n    "))
    return "\n".join(lines)


def overview_text(state: dict, max_sessions: int = 12) -> str:
    a = state["agents"]
    head = " | ".join(f"{k}: {v['running']} running / {v['sessions']} shown" + ("" if v["enabled"] else " (disabled)")
                      for k, v in a.items())
    lines = [head]
    for s in state["sessions"][:max_sessions]:
        lines.append(f"- {s['key']} [{s['status']}] {s.get('project') or '-'} · {s.get('model') or '-'} · "
                     f"{_ago(s.get('updated_ms'))} — {one_line(s.get('title'), 90)}")
        if s.get("last_activity"):
            lines.append(f"    {one_line(s['last_activity'], 150)}")
    if not state["sessions"]:
        lines.append("(no sessions found)")
    return "\n".join(lines)
