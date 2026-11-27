"""Hand work to the official Codex CLI (``codex exec``) and track it.

``start()`` validates the request, records it in the registry and launches a detached worker
(``python -m agent_monitor worker <id>``) so MCP calls return at once. ``run_worker()`` streams
``codex exec --json`` output into ``dispatches/<id>.log`` and keeps the registry entry current.
``wait()`` blocks until the dispatch finishes or a timeout passes and returns a progress digest.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import shutil
import signal
import subprocess
import sys
import time
import uuid
from datetime import datetime

from . import registry
from .common import RUNNING, clip, iso_now, monitor_home, now_ms, one_line, pid_alive

MODES = ("write", "read-only")
EFFORTS = ("low", "medium", "high", "xhigh")
SANDBOXES = ("read-only", "workspace-write", "full-access")
_ID_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
PACKAGE_PARENT = pathlib.Path(__file__).resolve().parent.parent


class DispatchError(ValueError):
    pass


# ----------------------------------------------------------------- helpers --
def new_dispatch_id() -> str:
    return datetime.now().strftime("dispatch-%Y%m%d-%H%M%S-") + uuid.uuid4().hex[:4]


def find_codex() -> str | None:
    override = os.environ.get("AGENT_MONITOR_CODEX")
    if override:
        return override if pathlib.Path(override).is_file() else shutil.which(override)
    found = shutil.which("codex")
    if found:
        return found
    home = pathlib.Path.home()
    candidates = [
        pathlib.Path(os.environ.get("APPDATA", "")) / "npm" / "codex.cmd",
        pathlib.Path(os.environ.get("LOCALAPPDATA", "")) / "Programs" / "OpenAI" / "Codex" / "bin" / "codex.exe",
        home / ".local" / "bin" / "codex",
        home / ".local" / "bin" / "codex.exe",
        pathlib.Path("/opt/homebrew/bin/codex"),
        pathlib.Path("/usr/local/bin/codex"),
    ]
    return next((str(c) for c in candidates if c.is_file()), None)


def _git_root(path: pathlib.Path) -> str | None:
    git = shutil.which("git")
    if not git:
        return None
    try:
        out = subprocess.run([git, "-C", str(path), "rev-parse", "--show-toplevel"], capture_output=True,
                             text=True, timeout=10, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    root = out.stdout.strip()
    return str(pathlib.Path(root)) if out.returncode == 0 and root else None


def scratch_root() -> pathlib.Path:
    return pathlib.Path(os.path.expanduser(os.environ.get("AGENT_MONITOR_SCRATCH_DIR") or monitor_home() / "tasks"))


def build_command(codex: str, spec: dict) -> list[str]:
    args = [codex, "exec"]
    if not spec.get("resume_session_id"):
        args += ["-C", spec["workdir"]]
    if spec["sandbox"] == "full-access":
        args.append("--dangerously-bypass-approvals-and-sandbox")
    else:
        args += ["-s", spec["sandbox"]]
    args += ["-c", f"model_reasoning_effort={spec['effort']}"]
    if not spec.get("is_git"):
        args.append("--skip-git-repo-check")
    if spec.get("use_worktree"):
        args.append("--worktree")
    if spec.get("model"):
        args += ["-m", spec["model"]]
    if spec.get("resume_session_id"):
        args += ["resume", spec["resume_session_id"]]
    args += ["--json", "-"]
    return args


# ------------------------------------------------------------------- start --
def prepare(prompt: str, target_path: str = "", mode: str = "write", effort: str = "medium", model: str = "",
            sandbox: str = "", resume_session_id: str = "", in_place: bool = False, dispatch_id: str = "",
            host: str = "", title: str = "") -> dict:
    if not (prompt or "").strip():
        raise DispatchError("prompt is empty")
    if mode not in MODES:
        raise DispatchError(f"mode must be one of {MODES}")
    if effort not in EFFORTS:
        raise DispatchError(f"effort must be one of {EFFORTS}")
    sandbox = sandbox or ("workspace-write" if mode == "write" else "read-only")
    if sandbox not in SANDBOXES:
        raise DispatchError(f"sandbox must be one of {SANDBOXES}")
    if mode == "read-only" and sandbox != "read-only":
        raise DispatchError("read-only mode requires the read-only sandbox")
    dispatch_id = dispatch_id or new_dispatch_id()
    if not _ID_RE.match(dispatch_id):
        raise DispatchError("dispatch_id may only contain letters, digits and . _ : - (max 128)")
    if registry.get(dispatch_id):
        raise DispatchError(f"dispatch_id {dispatch_id} already exists")
    if resume_session_id and not _ID_RE.match(resume_session_id):
        raise DispatchError("invalid resume_session_id")

    scratch = False
    if target_path:
        target = pathlib.Path(os.path.expanduser(target_path)).resolve()
        if not target.is_dir():
            raise DispatchError(f"target_path is not a directory: {target}")
    else:
        scratch = True
        target = scratch_root() / f"task-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        target.mkdir(parents=True, exist_ok=True)
    git_root = None if scratch else _git_root(target)
    workdir = git_root or str(target)
    return {
        "dispatch_id": dispatch_id,
        "agent": "codex",
        "host": host or os.environ.get("AGENT_MONITOR_HOST", "") or "cli",
        "direction": f"{host or 'cli'}_to_codex",
        "title": one_line(title or prompt, 120),
        "prompt": prompt,
        "prompt_preview": clip(prompt, 4000, ""),
        "workdir": workdir,
        "target_root": workdir,
        "scratch": scratch,
        "is_git": bool(git_root),
        "use_worktree": bool(git_root) and mode == "write" and not in_place and not resume_session_id,
        "mode": mode,
        "sandbox": sandbox,
        "effort": effort,
        "model": model,
        "resume_session_id": resume_session_id,
        "session_id": resume_session_id,
    }


def _spawn_detached(cmd: list[str], log_path: pathlib.Path) -> int:
    log = open(log_path.with_suffix(".worker.log"), "ab")
    kwargs: dict = {"stdin": subprocess.DEVNULL, "stdout": log, "stderr": subprocess.STDOUT,
                    "cwd": str(PACKAGE_PARENT), "close_fds": True}
    env = dict(os.environ)
    env["PYTHONPATH"] = str(PACKAGE_PARENT) + os.pathsep + env.get("PYTHONPATH", "")
    env["PYTHONIOENCODING"] = "utf-8"
    kwargs["env"] = env
    if os.name == "nt":
        flags = subprocess.CREATE_NEW_PROCESS_GROUP | subprocess.CREATE_NO_WINDOW
        try:
            proc = subprocess.Popen(cmd, creationflags=flags | 0x01000000, **kwargs)  # CREATE_BREAKAWAY_FROM_JOB
        except OSError:
            proc = subprocess.Popen(cmd, creationflags=flags, **kwargs)
    else:
        proc = subprocess.Popen(cmd, start_new_session=True, **kwargs)
    log.close()
    return proc.pid


def start(background: bool = True, **request) -> dict:
    """Validate, register and launch a dispatch. Returns the registry entry."""
    spec = prepare(**request)
    codex = find_codex()
    if not codex:
        raise DispatchError("codex CLI not found on PATH. Install it (npm i -g @openai/codex) and run `codex login`.")
    folder = registry.dispatch_dir()
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{spec['dispatch_id']}.prompt.txt").write_text(spec["prompt"], encoding="utf-8")
    entry = {k: v for k, v in spec.items() if k != "prompt"}
    entry.update(status="queued", started_at=iso_now(), started_ms=now_ms(), codex=codex,
                 log_path=str(folder / f"{spec['dispatch_id']}.log"))
    registry.update(spec["dispatch_id"], entry)
    if background:
        pid = _spawn_detached([sys.executable, "-m", "agent_monitor", "worker", spec["dispatch_id"]],
                              folder / f"{spec['dispatch_id']}.log")
        entry = registry.update(spec["dispatch_id"], {"worker_pid": pid})
    return entry


# ------------------------------------------------------------------ worker --
def _summarise_event(obj: dict, entry: dict) -> None:
    t = obj.get("type", "")
    item = obj.get("item") if isinstance(obj.get("item"), dict) else {}
    itype = item.get("type") or item.get("item_type") or ""
    if t == "thread.started" and obj.get("thread_id"):
        entry["session_id"] = obj["thread_id"]
    elif t == "item.completed" and itype in ("agent_message", "assistant_message"):
        entry["last_message"] = clip(item.get("text") or "", 6000)
    elif t == "item.completed" and itype == "command_execution":
        entry["commands"] = entry.get("commands", 0) + 1
        entry["last_command"] = one_line(item.get("command") or "", 200)
    elif t == "item.completed" and itype == "file_change":
        files = entry.setdefault("files", [])
        for ch in item.get("changes") or []:
            p = ch.get("path") if isinstance(ch, dict) else None
            if p and p not in files:
                files.append(p)
        entry["files"] = files[-100:]
    elif t == "turn.completed" and isinstance(obj.get("usage"), dict):
        u = obj["usage"]
        entry["tokens"] = {"input": u.get("input_tokens", 0), "cached": u.get("cached_input_tokens", 0),
                           "output": u.get("output_tokens", 0),
                           "total": (u.get("input_tokens", 0) or 0) + (u.get("output_tokens", 0) or 0)}
    elif t in ("turn.failed", "error"):
        err = obj.get("error") if isinstance(obj.get("error"), dict) else {}
        entry["error"] = one_line(err.get("message") or obj.get("message") or "codex reported an error", 500)


def run_worker(dispatch_id: str, echo: bool = False) -> int:
    entry = registry.get(dispatch_id)
    if not entry:
        print(f"unknown dispatch {dispatch_id}", file=sys.stderr)
        return 2
    folder = registry.dispatch_dir()
    prompt = (folder / f"{dispatch_id}.prompt.txt").read_text(encoding="utf-8")
    codex = entry.get("codex") or find_codex()
    cmd = build_command(codex, entry)
    live = {"session_id": entry.get("session_id") or ""}
    registry.update(dispatch_id, {"status": RUNNING, "worker_pid": os.getpid(), "running_at": iso_now()})
    log_path = pathlib.Path(entry.get("log_path") or folder / f"{dispatch_id}.log")
    if echo:
        print(f"DISPATCH_ID: {dispatch_id}\nWORKDIR: {entry['workdir']}\nMODE: {entry['mode']} "
              f"({entry['sandbox']})\nEFFORT: {entry['effort']}\nMODEL: {entry.get('model') or 'config default'}",
              flush=True)
    last_flush = 0.0
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                cwd=entry["workdir"] if not entry.get("resume_session_id") else None)
    except OSError as exc:
        registry.update(dispatch_id, {"status": "failed", "error": f"could not start codex: {exc}",
                                      "ended_at": iso_now(), "ended_ms": now_ms(), "exit_code": -1})
        return 1
    registry.update(dispatch_id, {"codex_pid": proc.pid})
    try:
        proc.stdin.write(prompt.encode("utf-8"))
        proc.stdin.close()
    except OSError:
        pass
    with open(log_path, "ab") as log:
        for raw in proc.stdout:
            log.write(raw)
            log.flush()
            line = raw.decode("utf-8", errors="replace").strip()
            if echo:
                print(line, flush=True)
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except ValueError:
                continue
            before = live.get("session_id")
            _summarise_event(obj, live)
            if live.get("session_id") != before or time.monotonic() - last_flush > 2:
                last_flush = time.monotonic()
                registry.update(dispatch_id, dict(live))
    proc.stdout.close()
    code = proc.wait()
    entry = registry.get(dispatch_id) or {}
    status = "cancelled" if entry.get("status") == "cancelled" else ("completed" if code == 0 else "failed")
    final = registry.update(dispatch_id, {**live, "status": status, "exit_code": code, "ended_at": iso_now(),
                                          "ended_ms": now_ms()})
    if echo:
        print(f"DISPATCH_ID: {dispatch_id}\nSESSION_ID: {final.get('session_id', '')}\nEXIT_CODE: {code}\n"
              f"STATUS: {status}", flush=True)
    return code


# ------------------------------------------------------------------ status --
def refresh(entry: dict) -> dict:
    """Mark dispatches whose worker vanished as failed so nothing stays 'running' forever."""
    if entry.get("status") in ("queued", RUNNING) and not entry.get("legacy"):
        pid = entry.get("worker_pid")
        started = entry.get("started_ms") or 0
        if pid and not pid_alive(pid) and now_ms() - started > 15000:
            entry = registry.update(entry["dispatch_id"], {"status": "failed", "error": "worker exited unexpectedly",
                                                            "ended_ms": now_ms(), "ended_at": iso_now()})
    return entry


def list_dispatches(limit: int = 50) -> list[dict]:
    items = sorted(registry.load_all(), key=lambda d: d.get("started_ms") or 0, reverse=True)[:limit]
    return [refresh(d) for d in items]


def cancel(dispatch_id: str) -> dict:
    entry = registry.get(dispatch_id)
    if not entry:
        raise DispatchError(f"unknown dispatch {dispatch_id}")
    if entry.get("status") not in ("queued", RUNNING):
        return entry
    registry.update(dispatch_id, {"status": "cancelled"})
    for key in ("codex_pid", "worker_pid"):
        pid = entry.get(key)
        if not pid or not pid_alive(pid):
            continue
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15)
            else:
                try:
                    os.killpg(os.getpgid(pid), signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    os.kill(pid, signal.SIGTERM)
        except (OSError, subprocess.SubprocessError):
            pass
    return registry.update(dispatch_id, {"status": "cancelled", "ended_ms": now_ms(), "ended_at": iso_now()})


def tail_log(dispatch_id: str, max_lines: int = 40) -> list[str]:
    path = registry.dispatch_dir() / f"{dispatch_id}.log"
    try:
        data = path.read_bytes()[-200_000:]
    except OSError:
        return []
    return data.decode("utf-8", errors="replace").splitlines()[-max_lines:]
