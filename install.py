#!/usr/bin/env python3
"""Install Agent Monitor into Claude Code, Claude Desktop and/or Antigravity.

    python install.py doctor            # what is installed / detected
    python install.py install           # auto-detect hosts and install everywhere
    python install.py install --claude-code --antigravity
    python install.py verify            # real MCP stdio handshake against the installed copy
    python install.py uninstall         # remove everything this installer created

Only owned files are touched: every directory it creates carries an ``.agent-monitor-owned`` marker,
and host configs are edited in place (with a ``.bak`` copy) to add/remove the single
``agent-monitor`` entry. Codex / Antigravity / Claude history is never modified.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import queue
import shutil
import subprocess
import sys
import tempfile
import threading
import time

ROOT = pathlib.Path(__file__).resolve().parent
SRC = ROOT / "plugin"
NAME = "agent-monitor"
MARKER = ".agent-monitor-owned"
HOME = pathlib.Path.home()
APP_DIR = pathlib.Path(os.path.expanduser(os.environ.get("AGENT_MONITOR_HOME") or HOME / ".agent-monitor")) / "app"
BIN_DIR = APP_DIR.parent / "bin"
AG_PLUGIN = HOME / ".gemini" / "config" / "plugins" / NAME
CLAUDE_SKILLS = pathlib.Path(os.path.expanduser(os.environ.get("CLAUDE_CONFIG_DIR") or HOME / ".claude")) / "skills"
SKILLS = ("codex-worker", "agent-watch")
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".pytest_cache")


# ------------------------------------------------------------------ detect --
def python_ok(cmd: list[str]) -> str | None:
    try:
        out = subprocess.run(cmd + ["-c", "import sys,sqlite3;assert sys.version_info>=(3,10);print(sys.executable)"],
                             capture_output=True, text=True, timeout=15, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return None
    path = out.stdout.strip().splitlines()[-1] if out.returncode == 0 and out.stdout.strip() else ""
    return os.path.abspath(path) if path and pathlib.Path(path).is_file() else None


def find_python(explicit: str | None) -> str:
    if explicit:
        found = python_ok([explicit])
        if not found:
            raise SystemExit(f"--python {explicit} is not a working Python 3.10+")
        return found
    # The interpreter running this script is the best bet; WindowsApps stubs are skipped.
    if "WindowsApps" not in sys.executable:
        return os.path.abspath(sys.executable)
    for name in ("python3", "python", "py"):
        exe = shutil.which(name)
        if exe and "WindowsApps" not in exe:
            found = python_ok([exe])
            if found:
                return found
    return os.path.abspath(sys.executable)


def claude_desktop_configs() -> list[pathlib.Path]:
    dirs: list[pathlib.Path] = []
    if sys.platform == "win32":
        appdata = pathlib.Path(os.environ.get("APPDATA", HOME / "AppData" / "Roaming"))
        dirs.append(appdata / "Claude")
        pkgs = pathlib.Path(os.environ.get("LOCALAPPDATA", HOME / "AppData" / "Local")) / "Packages"
        if pkgs.is_dir():
            dirs += [p / "LocalCache" / "Roaming" / "Claude" for p in pkgs.glob("Claude_*")]
    elif sys.platform == "darwin":
        dirs.append(HOME / "Library" / "Application Support" / "Claude")
    else:
        dirs.append(pathlib.Path(os.environ.get("XDG_CONFIG_HOME", HOME / ".config")) / "Claude")
    return [d / "claude_desktop_config.json" for d in dirs if d.is_dir()]


def detect() -> dict:
    return {
        "claude_code": bool(shutil.which("claude")),
        "claude_desktop": bool(claude_desktop_configs()),
        "antigravity": (HOME / ".gemini" / "antigravity").is_dir() or (HOME / ".gemini" / "config").is_dir(),
        "codex": bool(shutil.which("codex")),
    }


# ------------------------------------------------------------------ helpers --
def owned(path: pathlib.Path) -> bool:
    return (path / MARKER).is_file()


def _retry(action, fallback, attempts: int = 8) -> None:
    for i in range(attempts):
        try:
            action()
            return
        except PermissionError:
            time.sleep(0.25 * (i + 1))
    fallback()


def _clear_dir(path: pathlib.Path) -> None:
    for child in path.iterdir():
        if child.is_dir() and not child.is_symlink():
            shutil.rmtree(child)
        else:
            child.unlink()


def replace_dir(src: pathlib.Path, dest: pathlib.Path) -> None:
    # An empty folder holds nothing to lose (e.g. left behind when a running host kept it open).
    if dest.exists() and not owned(dest) and any(dest.iterdir()):
        raise SystemExit(f"Refusing to overwrite {dest}: it was not created by this installer.")
    dest.parent.mkdir(parents=True, exist_ok=True)
    staging = pathlib.Path(tempfile.mkdtemp(prefix=f".{dest.name}-", dir=dest.parent))
    try:
        target = staging / "x"
        shutil.copytree(src, target, ignore=IGNORE)
        (target / MARKER).write_text(f"installed {time.strftime('%Y-%m-%d %H:%M:%S')}\n", encoding="utf-8")
        # A running host (e.g. Antigravity watching its plugins folder) can hold the folder itself open on
        # Windows, so neither rename nor rmdir works on it: empty it and copy the new files in place.
        if dest.exists():
            _retry(lambda: dest.rename(staging / "old"), fallback=lambda: _clear_dir(dest))
        if dest.exists():
            shutil.copytree(target, dest, dirs_exist_ok=True)
        else:
            _retry(lambda: target.rename(dest), fallback=lambda: shutil.copytree(target, dest, dirs_exist_ok=True))
    finally:
        shutil.rmtree(staging, ignore_errors=True)


def remove_dir(dest: pathlib.Path) -> bool:
    if dest.exists() and owned(dest):
        shutil.rmtree(dest)
        return True
    return False


def edit_json(path: pathlib.Path, change) -> None:
    data = {}
    if path.is_file():
        text = path.read_text(encoding="utf-8-sig")
        data = json.loads(text) if text.strip() else {}
        backup = path.with_name(path.name + ".bak")
        if not backup.exists():  # keep the pre-install original across re-installs
            shutil.copy2(path, backup)
    change(data)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def server_entry(python: str, server: str, host: str) -> dict:
    return {"command": python, "args": [server], "env": {"AGENT_MONITOR_HOST": host}}


def write_shims(python: str) -> None:
    BIN_DIR.mkdir(parents=True, exist_ok=True)
    server = APP_DIR / "server.py"
    (BIN_DIR / "agent-monitor.cmd").write_text(f'@echo off\r\n"{python}" "{server}" %*\r\n', encoding="utf-8")
    sh = BIN_DIR / "agent-monitor"
    sh.write_text(f'#!/bin/sh\nexec "{python}" "{server}" "$@"\n', encoding="utf-8")
    if os.name != "nt":
        sh.chmod(0o755)


# ---------------------------------------------------------------- per host --
def install_core(python: str) -> dict:
    replace_dir(SRC, APP_DIR)
    write_shims(python)
    return {"app": str(APP_DIR), "cli": str(BIN_DIR / ("agent-monitor.cmd" if os.name == "nt" else "agent-monitor"))}


def install_claude_code(python: str) -> dict:
    claude = shutil.which("claude")
    entry = server_entry(python, str(APP_DIR / "server.py"), "claude")
    result: dict = {"skills": []}
    if claude:
        subprocess.run([claude, "mcp", "remove", NAME, "--scope", "user"], capture_output=True, timeout=60,
                       stdin=subprocess.DEVNULL)
        out = subprocess.run([claude, "mcp", "add-json", NAME, json.dumps(entry), "--scope", "user"],
                             capture_output=True, text=True, timeout=60, stdin=subprocess.DEVNULL)
        result["mcp"] = "registered (user scope)" if out.returncode == 0 else f"failed: {(out.stderr or out.stdout).strip()}"
    else:
        result["mcp"] = "claude CLI not found - run: claude mcp add-json agent-monitor '" + json.dumps(entry) + "' --scope user"
    for skill in SKILLS:
        dest = CLAUDE_SKILLS / skill
        if dest.exists() and not owned(dest):
            result["skills"].append(f"{skill}: skipped (an existing skill with this name is not ours)")
            continue
        replace_dir(SRC / "skills" / skill, dest)
        result["skills"].append(skill)
    return result


def install_claude_desktop(python: str) -> dict:
    paths = claude_desktop_configs()
    entry = server_entry(python, str(APP_DIR / "server.py"), "claude")

    def add(data):
        data.setdefault("mcpServers", {})[NAME] = entry

    for p in paths:
        edit_json(p, add)
    return {"configs": [str(p) for p in paths], "note": "Restart Claude Desktop to load the server."}


def install_antigravity(python: str) -> dict:
    replace_dir(SRC, AG_PLUGIN)
    for junk in (".claude-plugin", ".mcp.json", "commands"):
        p = AG_PLUGIN / junk
        if p.is_dir():
            shutil.rmtree(p)
        elif p.exists():
            p.unlink()
    config = {"mcpServers": {"monitor": {"command": python, "args": ["${PLUGIN_ROOT}/server.py"],
                                         "env": {"AGENT_MONITOR_HOST": "antigravity"}}}}
    (AG_PLUGIN / "mcp_config.json").write_text(json.dumps(config, indent=2) + "\n", encoding="utf-8")
    return {"plugin": str(AG_PLUGIN), "note": "Reload Antigravity; the monitor appears in the side pane menu."}


# ---------------------------------------------------------------- commands --
def _read_config(path: pathlib.Path) -> dict:
    try:
        text = path.read_text(encoding="utf-8-sig")
        data = json.loads(text) if text.strip() else {}
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def cmd_doctor(a) -> dict:
    return {
        "python": find_python(a.python),
        "detected_hosts": detect(),
        "installed": {
            "core": owned(APP_DIR),
            "claude_skills": [s for s in SKILLS if owned(CLAUDE_SKILLS / s)],
            "claude_desktop": [str(p) for p in claude_desktop_configs() if NAME in (_read_config(p).get("mcpServers") or {})],
            "antigravity": owned(AG_PLUGIN),
        },
    }


def _targets(a) -> list[str]:
    chosen = [t for t in ("claude_code", "claude_desktop", "antigravity") if getattr(a, t)]
    if a.all:
        chosen = ["claude_code", "claude_desktop", "antigravity"]
    if not chosen:
        found = detect()
        chosen = [t for t in ("claude_code", "claude_desktop", "antigravity") if found[t]]
    return chosen


def cmd_install(a) -> dict:
    python = find_python(a.python)
    out = {"python": python, "core": install_core(python)}
    for t in _targets(a):
        out[t] = {"claude_code": install_claude_code, "claude_desktop": install_claude_desktop,
                  "antigravity": install_antigravity}[t](python)
    if not shutil.which("codex"):
        out["warning"] = "codex CLI not found: monitoring works, dispatching needs `npm i -g @openai/codex` + `codex login`."
    return out


def cmd_uninstall(a) -> dict:
    out: dict = {"core": remove_dir(APP_DIR), "antigravity": remove_dir(AG_PLUGIN)}
    for shim in ("agent-monitor", "agent-monitor.cmd"):
        (BIN_DIR / shim).unlink(missing_ok=True)
    out["claude_skills"] = [s for s in SKILLS if remove_dir(CLAUDE_SKILLS / s)]
    claude = shutil.which("claude")
    if claude:
        r = subprocess.run([claude, "mcp", "remove", NAME, "--scope", "user"], capture_output=True, text=True,
                           timeout=60, stdin=subprocess.DEVNULL)
        out["claude_code_mcp"] = "removed" if r.returncode == 0 else "not registered"

    def drop(data):
        (data.get("mcpServers") or {}).pop(NAME, None)

    out["claude_desktop"] = []
    for p in claude_desktop_configs():
        if p.is_file():
            edit_json(p, drop)
            out["claude_desktop"].append(str(p))
    out["kept"] = "Dispatch history in ~/.agent-monitor/dispatches* is kept; delete it by hand if you want."
    return out


def mcp_handshake(cmd: list[str], env: dict | None = None) -> dict:
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            env={**os.environ, "AGENT_MONITOR_HTTP": "0", **(env or {})})
    replies: queue.Queue = queue.Queue()

    def reader():
        for line in proc.stdout:
            try:
                replies.put(json.loads(line))
            except ValueError:
                pass
        replies.put(None)

    threading.Thread(target=reader, daemon=True).start()

    def request(i, method, params):
        proc.stdin.write((json.dumps({"jsonrpc": "2.0", "id": i, "method": method, "params": params}) + "\n").encode())
        proc.stdin.flush()
        while True:
            msg = replies.get(timeout=30)
            if msg is None:
                raise RuntimeError(f"server exited during {method}")
            if msg.get("id") == i:
                if "error" in msg:
                    raise RuntimeError(f"{method}: {msg['error']}")
                return msg["result"]

    try:
        init = request(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                         "clientInfo": {"name": "agent-monitor-verify", "version": "1"}})
        tools = {t["name"] for t in request(2, "tools/list", {})["tools"]}
        html = request(3, "resources/read", {"uri": "ui://agent-monitor/app.html"})["contents"][0]["text"]
        overview = request(4, "tools/call", {"name": "monitor_overview", "arguments": {"limit": 3}})
        return {"server": init["serverInfo"], "tools": sorted(tools), "ui_bytes": len(html.encode()),
                "overview_ok": not overview.get("isError")}
    finally:
        proc.kill()
        proc.wait(timeout=10)


def cmd_verify(a) -> dict:
    python = find_python(a.python)
    results = {}
    if (APP_DIR / "server.py").is_file():
        results["core"] = mcp_handshake([python, str(APP_DIR / "server.py")])
    if (AG_PLUGIN / "mcp_config.json").is_file():
        cfg = json.loads((AG_PLUGIN / "mcp_config.json").read_text(encoding="utf-8"))["mcpServers"]["monitor"]
        args = [x.replace("${PLUGIN_ROOT}", str(AG_PLUGIN)) for x in cfg["args"]]
        results["antigravity"] = mcp_handshake([cfg["command"], *args])
    if not results:
        results["source"] = mcp_handshake([python, str(SRC / "server.py")])
    need = {"open_monitor", "monitor_poll", "dispatch_codex", "wait_for_dispatch"}
    for name, r in results.items():
        if not need <= set(r["tools"]) or not r["overview_ok"]:
            raise SystemExit(f"verify failed for {name}: {r}")
    return {"verified": True, **results}


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description="Agent Monitor installer")
    sub = p.add_subparsers(dest="cmd", required=True)
    for name in ("doctor", "install", "verify", "uninstall"):
        s = sub.add_parser(name)
        s.add_argument("--python", help="Python interpreter to run the MCP server with")
        s.add_argument("--json", action="store_true", help="compact JSON output")
        if name == "install":
            s.add_argument("--claude-code", dest="claude_code", action="store_true")
            s.add_argument("--claude-desktop", dest="claude_desktop", action="store_true")
            s.add_argument("--antigravity", action="store_true")
            s.add_argument("--all", action="store_true")
    a = p.parse_args(argv)
    result = {"doctor": cmd_doctor, "install": cmd_install, "verify": cmd_verify, "uninstall": cmd_uninstall}[a.cmd](a)
    print(json.dumps(result, ensure_ascii=False, indent=None if a.json else 2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
