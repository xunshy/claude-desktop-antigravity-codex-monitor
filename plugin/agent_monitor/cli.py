"""Command line: ``python -m agent_monitor <command>`` (or the ``bin/agent-monitor`` shim)."""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import shutil
import subprocess
import sys
import webbrowser

from . import DISPLAY_NAME, __version__, api, dispatch
from .common import antigravity_home, claude_home, codex_home, enabled_agents, monitor_home


def _print(text: str) -> None:
    try:
        print(text, flush=True)
    except UnicodeEncodeError:
        sys.stdout.buffer.write((text + "\n").encode("utf-8", "replace"))
        sys.stdout.flush()


def cmd_status(a) -> int:
    text, st = api.overview(agents=a.agent, limit=a.limit)
    _print(json.dumps(st, ensure_ascii=False, indent=1, default=str) if a.json else text)
    return 0


def cmd_show(a) -> int:
    text, summary = api.session_info(a.key, max_events=a.events)
    _print(text)
    return 0 if summary else 1


def cmd_watch(a) -> int:
    text, info = api.watch(a.key, timeout_s=a.timeout, until=a.until)
    _print(text)
    return 1 if info.get("reason") == "not_found" else 0


def cmd_dispatch(a) -> int:
    prompt = a.prompt or ""
    if a.prompt_file:
        prompt = pathlib.Path(a.prompt_file).read_text(encoding="utf-8-sig")
    if not prompt.strip() and not sys.stdin.isatty():
        prompt = sys.stdin.read()
    try:
        entry = dispatch.start(background=a.background, prompt=prompt, target_path=a.target_path or "",
                               mode=a.mode, effort=a.effort, model=a.model or "", sandbox=a.sandbox or "",
                               resume_session_id=a.resume or "", in_place=a.in_place, dispatch_id=a.dispatch_id or "",
                               host=a.host or os.environ.get("AGENT_MONITOR_HOST", "") or "cli", title=a.title or "")
    except dispatch.DispatchError as exc:
        _print(f"error: {exc}")
        return 2
    if a.background:
        _print(f"DISPATCH_ID: {entry['dispatch_id']}\nWORKDIR: {entry['workdir']}\nSTATUS: queued (background)\n"
               f"Follow with: python -m agent_monitor wait {entry['dispatch_id']}")
        return 0
    return dispatch.run_worker(entry["dispatch_id"], echo=True)


def cmd_wait(a) -> int:
    text, info = api.wait_dispatch(a.dispatch_id, timeout_s=a.timeout)
    _print(text)
    if info.get("reason") == "not_found":
        return 2
    return 0 if info.get("finished") else 3


def cmd_cancel(a) -> int:
    try:
        entry = dispatch.cancel(a.dispatch_id)
    except dispatch.DispatchError as exc:
        _print(str(exc))
        return 2
    _print(f"{entry['dispatch_id']}: {entry.get('status')}")
    return 0


def cmd_worker(a) -> int:
    return dispatch.run_worker(a.dispatch_id)


def cmd_serve(a) -> int:
    from . import http_server

    port = a.port or int(os.environ.get("AGENT_MONITOR_PORT") or http_server.DEFAULT_PORT)
    if a.open:
        webbrowser.open(f"http://127.0.0.1:{port}/")
    http_server.serve_forever(port)
    return 0


def cmd_mcp(a) -> int:
    from . import mcp_server

    return mcp_server.main()


def doctor_report() -> dict:
    codex = dispatch.find_codex()
    version = None
    if codex:
        try:
            out = subprocess.run([codex, "--version"], capture_output=True, text=True, timeout=20,
                                 stdin=subprocess.DEVNULL)
            version = (out.stdout or out.stderr).strip() or None
        except (OSError, subprocess.SubprocessError):
            pass
    return {
        "version": __version__,
        "python": sys.executable,
        "python_version": sys.version.split()[0],
        "enabled_sources": list(enabled_agents()),
        "codex_cli": codex,
        "codex_version": version,
        "git": shutil.which("git"),
        "claude_cli": shutil.which("claude"),
        "data": {
            "codex_home": {"path": str(codex_home()), "exists": codex_home().is_dir()},
            "antigravity_home": {"path": str(antigravity_home()), "exists": antigravity_home().is_dir()},
            "claude_home": {"path": str(claude_home()), "exists": claude_home().is_dir()},
            "monitor_home": {"path": str(monitor_home())},
        },
    }


def cmd_doctor(a) -> int:
    rep = doctor_report()
    if a.json:
        _print(json.dumps(rep, indent=1))
        return 0
    ok = lambda b: "✓" if b else "✗"  # noqa: E731
    _print(f"{DISPLAY_NAME} {rep['version']}  (Python {rep['python_version']})")
    _print(f"  {ok(rep['codex_cli'])} codex CLI     {rep['codex_cli'] or 'not found (needed only for dispatch)'} {rep['codex_version'] or ''}")
    _print(f"  {ok(rep['git'])} git           {rep['git'] or 'not found (worktree isolation disabled)'}")
    for name, info in rep["data"].items():
        if name == "monitor_home":
            continue
        _print(f"  {ok(info['exists'])} {name:<15} {info['path']}")
    _print(f"  sources enabled: {', '.join(rep['enabled_sources'])}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="agent-monitor", description=f"{DISPLAY_NAME} {__version__}")
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("status", help="overview of recent sessions for every agent")
    s.add_argument("--agent", action="append", choices=["codex", "antigravity", "claude"])
    s.add_argument("--limit", type=int, default=12)
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_status)

    s = sub.add_parser("show", help="digest of one session (key = agent:id or dispatch id)")
    s.add_argument("key")
    s.add_argument("--events", type=int, default=20)
    s.set_defaults(fn=cmd_show)

    s = sub.add_parser("watch", help="block until a session changes or finishes")
    s.add_argument("key")
    s.add_argument("--until", choices=["change", "done"], default="change")
    s.add_argument("--timeout", type=float, default=60)
    s.set_defaults(fn=cmd_watch)

    s = sub.add_parser("dispatch", help="run a task with the Codex CLI (foreground by default)")
    s.add_argument("agent", nargs="?", default="codex", choices=["codex"])
    s.add_argument("--prompt")
    s.add_argument("--prompt-file")
    s.add_argument("--target-path", "--target")
    s.add_argument("--mode", choices=list(dispatch.MODES), default="write")
    s.add_argument("--effort", choices=list(dispatch.EFFORTS), default="medium")
    s.add_argument("--model")
    s.add_argument("--sandbox", choices=list(dispatch.SANDBOXES))
    s.add_argument("--resume", help="Codex session id to continue")
    s.add_argument("--in-place", action="store_true")
    s.add_argument("--dispatch-id")
    s.add_argument("--title")
    s.add_argument("--host", help="who is dispatching (claude / antigravity / cli)")
    s.add_argument("--background", action="store_true", help="return immediately; follow with `wait`")
    s.set_defaults(fn=cmd_dispatch)

    s = sub.add_parser("wait", help="wait for a dispatch to finish")
    s.add_argument("dispatch_id")
    s.add_argument("--timeout", type=float, default=600)
    s.set_defaults(fn=cmd_wait)

    s = sub.add_parser("cancel", help="cancel a running dispatch")
    s.add_argument("dispatch_id")
    s.set_defaults(fn=cmd_cancel)

    s = sub.add_parser("serve", help="run the web dashboard (http://127.0.0.1:18423)")
    s.add_argument("--port", type=int)
    s.add_argument("--open", action="store_true", help="open it in the default browser")
    s.set_defaults(fn=cmd_serve)

    s = sub.add_parser("mcp", help="run the MCP server on stdio")
    s.set_defaults(fn=cmd_mcp)

    s = sub.add_parser("doctor", help="check the environment")
    s.add_argument("--json", action="store_true")
    s.set_defaults(fn=cmd_doctor)

    s = sub.add_parser("worker", help=argparse.SUPPRESS)
    s.add_argument("dispatch_id")
    s.set_defaults(fn=cmd_worker)
    return p


def main(argv: list[str] | None = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except (OSError, ValueError):
            pass
    args = build_parser().parse_args(argv)
    return args.fn(args)
