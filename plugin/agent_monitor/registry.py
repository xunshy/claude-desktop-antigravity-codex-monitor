"""Dispatch registry: ``$AGENT_MONITOR_HOME/dispatches.json`` guarded by an exclusive lock file.

The legacy ``$CODEX_HOME/codex-worker-dispatches.json`` written by antigravity-codex-monitor 1.x
is read too, so old dispatches keep showing up after an upgrade.
"""

from __future__ import annotations

import json
import os
import pathlib
import time
import uuid
from contextlib import contextmanager
from typing import Any, Callable

from .common import codex_home, monitor_home, read_json

MAX_ENTRIES = 300


def registry_path() -> pathlib.Path:
    return monitor_home() / "dispatches.json"


def legacy_path() -> pathlib.Path:
    return codex_home() / "codex-worker-dispatches.json"


def dispatch_dir() -> pathlib.Path:
    return monitor_home() / "dispatches"


@contextmanager
def _locked(path: pathlib.Path, timeout: float = 10.0):
    path.parent.mkdir(parents=True, exist_ok=True)
    lock = path.with_name(path.name + ".lock")
    deadline = time.monotonic() + timeout
    fd = None
    while fd is None:
        try:
            fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        except FileExistsError:
            try:  # break locks abandoned by a crashed writer
                if time.time() - lock.stat().st_mtime > 30:
                    lock.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() > deadline:
                raise TimeoutError(f"Timed out waiting for {lock}")
            time.sleep(0.02)
    try:
        yield
    finally:
        os.close(fd)
        try:
            lock.unlink()
        except OSError:
            pass


def _write_atomic(path: pathlib.Path, data: Any) -> None:
    tmp = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    for attempt in range(40):
        try:
            os.replace(tmp, path)
            return
        except PermissionError:  # Windows: a reader holds the file open for a moment
            if attempt == 39:
                tmp.unlink(missing_ok=True)
                raise
            time.sleep(0.025)


def load_all() -> list[dict]:
    items = read_json(registry_path(), [])
    items = [d for d in items if isinstance(d, dict)] if isinstance(items, list) else []
    known = {d.get("dispatch_id") for d in items}
    legacy = read_json(legacy_path(), [])
    if isinstance(legacy, list):
        for d in legacy:
            if isinstance(d, dict) and d.get("dispatch_id") not in known:
                items.append({**d, "agent": "codex", "host": "antigravity", "legacy": True})
    return items


def get(dispatch_id: str) -> dict | None:
    for d in load_all():
        if d.get("dispatch_id") == dispatch_id:
            return d
    return None


def update(dispatch_id: str, change: dict | Callable[[dict], None]) -> dict:
    path = registry_path()
    with _locked(path):
        items = read_json(path, [])
        items = [d for d in items if isinstance(d, dict)] if isinstance(items, list) else []
        entry = next((d for d in items if d.get("dispatch_id") == dispatch_id), None)
        if entry is None:
            entry = {"dispatch_id": dispatch_id}
            items.append(entry)
        if callable(change):
            change(entry)
        else:
            entry.update(change)
        entry["updated_at"] = time.time()
        items = items[-MAX_ENTRIES:]
        _write_atomic(path, items)
        return dict(entry)
