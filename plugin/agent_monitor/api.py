"""Operations shared by the MCP server, the HTTP dashboard and the CLI."""

from __future__ import annotations

import time
from typing import Any

from . import dispatch, registry, state
from .common import AGENTS, RUNNING, now_ms

WAIT_MAX_S = 600


def _agents(value: Any) -> tuple[str, ...] | None:
    if not value:
        return None
    if isinstance(value, str):
        value = [v for v in value.replace(" ", ",").split(",") if v]
    picked = tuple(a for a in AGENTS if a in {str(v).lower() for v in value})
    return picked or None


def resolve_focus(focus: str) -> str:
    """Turn a dispatch id or bare id into an ``agent:id`` key when possible."""
    focus = (focus or "").strip()
    if not focus or (":" in focus and focus.split(":", 1)[0] in AGENTS):
        return focus
    d = registry.get(focus)
    if d:
        return f"codex:{d.get('session_id') or focus}"
    return focus


def poll(fingerprint: str = "", focus: str = "", limit: int = state.DEFAULT_LIMIT, agents: Any = None,
         max_bytes: int = state.MAX_DETAIL_BYTES) -> dict:
    limit = max(1, min(int(limit or state.DEFAULT_LIMIT), 100))
    focus = resolve_focus(focus)
    fp = state.fingerprint([limit, focus, _agents(agents)])
    if fingerprint and fingerprint == fp:
        return {"changed": False, "fingerprint": fp, "server_ms": now_ms()}
    st = state.build_state(limit=limit, agents=_agents(agents), focus=focus)
    # Building the state registers the files it read; fingerprint again so the next poll compares like with like.
    fp = state.fingerprint([limit, focus, _agents(agents)])
    payload: dict = {"changed": True, "fingerprint": fp, "server_ms": now_ms(), "state": st, "focus": focus,
                     "detail": None}
    key = focus if focus and ":" in focus else (st["sessions"][0]["key"] if st["sessions"] else "")
    if key:
        s = state.find_session(key)
        if s:
            payload["detail"] = state.detail(s, max_bytes=max_bytes)
    return payload


def overview(agents: Any = None, limit: int = 12) -> tuple[str, dict]:
    st = state.build_state(limit=max(1, min(int(limit or 12), 50)), agents=_agents(agents))
    return state.overview_text(st, max_sessions=limit), st


def session_info(key: str, max_events: int = 15) -> tuple[str, dict | None]:
    s = state.find_session(key)
    if not s:
        return f"No session found for {key!r}. Use monitor_overview to list keys (agent:id).", None
    return state.session_digest(s, max_events=max_events), state.summary(s)


def _snapshot(key: str) -> tuple[dict | None, tuple]:
    s = state.find_session(key)
    if not s:
        return None, ()
    turn = s["turns"][-1] if s["turns"] else {}
    marker = (s["status"], len(s["turns"]), len(turn.get("events", [])), turn.get("status"),
              len(turn.get("final_message") or ""))
    return s, marker


def watch(key: str, timeout_s: float = 60, until: str = "change", interval_s: float = 1.5) -> tuple[str, dict]:
    """Block until the session changes (``until='change'``) or stops running (``until='done'``)."""
    timeout_s = max(1.0, min(float(timeout_s or 60), WAIT_MAX_S))
    started = now_ms()
    deadline = time.monotonic() + timeout_s
    s, first = _snapshot(key)
    reason = "timeout"
    while time.monotonic() < deadline:
        if s is None:
            reason = "not_found"
            break
        if until == "done" and s["status"] != RUNNING:
            reason = "done"
            break
        time.sleep(interval_s)
        s, marker = _snapshot(key)
        if s is not None and until == "change" and marker != first:
            reason = "changed"
            break
        if s is not None and until == "done" and s["status"] != RUNNING:
            reason = "done"
            break
    if s is None:
        return f"No session found for {key!r} (it may not have started yet).", {"reason": "not_found"}
    waited = round((now_ms() - started) / 1000, 1)
    header = {"done": "Finished", "changed": "New activity", "timeout": "Still running (timeout reached)"}.get(reason, reason)
    if reason == "timeout" and s["status"] != RUNNING:
        header = "Not running"
    text = f"{header} after {waited}s.\n" + state.session_digest(s, since_ms=None if reason == "done" else started - 1)
    return text, {"reason": reason, "waited_s": waited, "status": s["status"], "key": s["key"],
                  "summary": state.summary(s)}


def wait_dispatch(dispatch_id: str, timeout_s: float = 120) -> tuple[str, dict]:
    timeout_s = max(1.0, min(float(timeout_s or 120), WAIT_MAX_S))
    deadline = time.monotonic() + timeout_s
    entry = registry.get(dispatch_id)
    if not entry:
        return f"Unknown dispatch {dispatch_id!r}.", {"reason": "not_found"}
    while time.monotonic() < deadline:
        entry = dispatch.refresh(registry.get(dispatch_id) or entry)
        if entry.get("status") not in ("queued", RUNNING):
            break
        time.sleep(1.5)
    finished = entry.get("status") not in ("queued", RUNNING)
    key = f"codex:{entry['session_id']}" if entry.get("session_id") else dispatch_id
    s = state.find_session(key)
    lines = [f"Dispatch {dispatch_id}: {str(entry.get('status')).upper()}"
             + (f" (exit {entry.get('exit_code')})" if entry.get("exit_code") is not None else "")
             + ("" if finished else f" — still running after {int(timeout_s)}s; call wait_for_dispatch again.")]
    lines.append(f"  workdir: {entry.get('workdir')}  mode: {entry.get('mode')} / {entry.get('sandbox')}"
                 + ("  (git worktree)" if entry.get("use_worktree") else ""))
    if entry.get("error"):
        lines.append(f"  error: {entry['error']}")
    if s:
        lines.append(state.session_digest(s, max_events=15))
    else:
        tail = dispatch.tail_log(dispatch_id, 15)
        if tail:
            lines.append("  log tail:\n    " + "\n    ".join(t[:300] for t in tail))
        if entry.get("last_message"):
            lines.append("  Final message:\n    " + entry["last_message"].replace("\n", "\n    "))
    if finished and entry.get("use_worktree"):
        lines.append("Note: changes were made in a Codex-managed git worktree. Review the diff there and ask the "
                     "user before merging, applying or pushing.")
    return "\n".join(lines), {"finished": finished, "dispatch": entry, "key": s["key"] if s else ""}
