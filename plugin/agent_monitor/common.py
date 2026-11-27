"""Shared helpers: locations, time handling, safe file reading and text trimming."""

from __future__ import annotations

import json
import os
import pathlib
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone
from typing import Any, Iterable, Iterator

AGENTS = ("codex", "antigravity", "claude")
RUNNING = "running"


# ---------------------------------------------------------------- locations --
def _home_env(name: str, default: str) -> pathlib.Path:
    return pathlib.Path(os.path.abspath(os.path.expanduser(os.environ.get(name) or default)))


def codex_home() -> pathlib.Path:
    return _home_env("CODEX_HOME", "~/.codex")


def antigravity_home() -> pathlib.Path:
    return _home_env("ANTIGRAVITY_HOME", "~/.gemini/antigravity")


def claude_home() -> pathlib.Path:
    return _home_env("CLAUDE_CONFIG_DIR", "~/.claude")


def monitor_home() -> pathlib.Path:
    return _home_env("AGENT_MONITOR_HOME", "~/.agent-monitor")


def enabled_agents() -> tuple[str, ...]:
    raw = os.environ.get("AGENT_MONITOR_SOURCES", "")
    if not raw.strip():
        return AGENTS
    wanted = {x.strip().lower() for x in raw.split(",") if x.strip()}
    return tuple(a for a in AGENTS if a in wanted)


# --------------------------------------------------------------------- time --
def parse_dt(value: Any) -> datetime | None:
    if value in (None, "", 0):
        return None
    try:
        if isinstance(value, (int, float)):
            v = float(value)
            if v > 1e12:
                v /= 1000.0
            return datetime.fromtimestamp(v, tz=timezone.utc)
        text = str(value).strip().replace("Z", "+00:00")
        if text.startswith("0001-"):
            return None
        # Go writes up to 9 fractional digits; Python accepts at most 6.
        if "." in text:
            head, _, rest = text.partition(".")
            digits = ""
            while rest and rest[0].isdigit():
                digits, rest = digits + rest[0], rest[1:]
            text = f"{head}.{digits[:6]}{rest}" if digits else head + rest
        dt = datetime.fromisoformat(text.replace(" ", "T", 1) if "T" not in text else text)
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, OverflowError, OSError):
        return None


def to_ms(value: Any) -> int | None:
    dt = parse_dt(value)
    return int(dt.timestamp() * 1000) if dt else None


def now_ms() -> int:
    return int(time.time() * 1000)


def iso_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# -------------------------------------------------------------------- paths --
def clean_path(p: Any) -> str:
    if not p:
        return ""
    s = str(p)
    if s.startswith("\\\\?\\"):
        s = s[4:]
    return s


def path_key(p: Any) -> str:
    value = os.path.normpath(clean_path(p)) if p else ""
    return value.lower() if os.name == "nt" else value


def file_uri_to_path(uri: str) -> str:
    from urllib.parse import unquote, urlparse

    if not uri:
        return ""
    if not uri.startswith("file:"):
        return uri
    parsed = urlparse(uri)
    path = unquote(parsed.path)
    if os.name == "nt" or (len(path) > 2 and path[0] == "/" and path[2] == ":"):
        path = path.lstrip("/")
        if len(path) >= 2 and path[1] == ":":
            path = path[0].upper() + path[1:]
        path = path.replace("/", "\\") if os.name == "nt" else path
    return path


def project_name(cwd: str) -> str:
    cwd = clean_path(cwd).rstrip("\\/")
    if not cwd:
        return ""
    return pathlib.PurePath(cwd).name or cwd


# -------------------------------------------------------------------- files --
def stat_sig(path: pathlib.Path) -> tuple[int, int] | None:
    try:
        st = path.stat()
        return (st.st_mtime_ns, st.st_size)
    except OSError:
        return None


def iter_jsonl(path: pathlib.Path, max_bytes: int | None = None) -> Iterator[dict]:
    """Yield JSON objects from a JSONL file. When ``max_bytes`` is set only the tail is read."""
    try:
        size = path.stat().st_size
        with path.open("rb") as fh:
            skip_partial = False
            if max_bytes and size > max_bytes:
                fh.seek(size - max_bytes)
                skip_partial = True
            data = fh.read()
    except OSError:
        return
    lines = data.split(b"\n")
    if skip_partial and lines:
        lines = lines[1:]
    for raw in lines:
        raw = raw.strip()
        if not raw:
            continue
        try:
            obj = json.loads(raw.decode("utf-8", errors="replace"))
        except ValueError:
            continue
        if isinstance(obj, dict):
            yield obj


def read_json(path: pathlib.Path, default: Any = None) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return default


def sqlite_ro(path: pathlib.Path):
    uri = path.as_uri()
    if uri.startswith("file://") and not uri.startswith("file:///"):
        uri = "file:////" + uri.removeprefix("file://")  # UNC paths
    return closing(sqlite3.connect(f"{uri}?mode=ro", uri=True, timeout=2))


def pid_alive(pid: Any) -> bool:
    """True when a process with this pid exists. Never sends a signal on Windows."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes

        kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
        handle = kernel32.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not handle:
            return False
        try:
            code = ctypes.c_ulong()
            ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(code))
            return bool(ok) and code.value == 259  # STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


# --------------------------------------------------------------------- text --
def clip(text: Any, limit: int, marker: str = "\n… (truncated)") -> str:
    s = "" if text is None else str(text)
    return s if len(s) <= limit else s[:limit] + marker


def one_line(text: Any, limit: int = 160) -> str:
    s = " ".join(str(text or "").split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


def maybe_json(value: Any) -> Any:
    """Antigravity stores tool args as JSON-encoded strings; decode them when possible."""
    if isinstance(value, str) and value[:1] in ('"', "{", "[") :
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def first(items: Iterable[Any], default: Any = None) -> Any:
    for item in items:
        if item:
            return item
    return default


def new_session(agent: str, session_id: str, **kw: Any) -> dict:
    base = {
        "agent": agent,
        "id": session_id,
        "key": f"{agent}:{session_id}",
        "title": "",
        "cwd": "",
        "project": "",
        "model": "",
        "effort": "",
        "status": "idle",
        "source": "",
        "parent_id": "",
        "started_ms": None,
        "updated_ms": None,
        "tokens": None,
        "dispatch_ids": [],
        "turns": [],
    }
    base.update(kw)
    return base


def new_turn(turn_id: str, started: Any = None, **kw: Any) -> dict:
    base = {
        "turn_id": turn_id,
        "started_ms": to_ms(started),
        "ended_ms": None,
        "status": RUNNING,
        "model": "",
        "prompt": "",
        "final_message": "",
        "events": [],
        "files": [],
        "cmd_count": 0,
        "tool_count": 0,
        "tokens": None,
    }
    base.update(kw)
    return base


def add_file(turn: dict, path: str, kind: str) -> None:
    key = path_key(path)
    for item in turn["files"]:
        if path_key(item["path"]) == key:
            if kind == "delete" or item["kind"] != "add":
                item["kind"] = kind
            return
    turn["files"].append({"path": path, "kind": kind})


def finish_turns(turns: list[dict]) -> None:
    for t in turns:
        if t.get("started_ms") and t.get("ended_ms"):
            t["duration_s"] = round((t["ended_ms"] - t["started_ms"]) / 1000.0, 1)
        else:
            t["duration_s"] = None


def make_diff(old: str, new: str, path: str = "", context: int = 2, limit: int = 12000) -> str:
    import difflib

    lines = difflib.unified_diff(
        (old or "").splitlines(), (new or "").splitlines(), fromfile=path, tofile=path, lineterm="", n=context
    )
    out = "\n".join(list(lines)[2:])  # drop ---/+++ headers; the UI shows the path itself
    return clip(out, limit)


def added_diff(content: str, max_lines: int = 200) -> str:
    rows = (content or "").splitlines()
    out = "\n".join("+" + r for r in rows[:max_lines])
    if len(rows) > max_lines:
        out += f"\n… (+{len(rows) - max_lines} more lines)"
    return out
