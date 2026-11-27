"""Tiny parse cache keyed by file signature so 1-second polling stays cheap."""

from __future__ import annotations

import copy
import pathlib
import threading
from collections import OrderedDict
from typing import Any, Callable

from ..common import stat_sig


class ParseCache:
    def __init__(self, size: int = 96) -> None:
        self._size = size
        self._data: "OrderedDict[str, tuple[Any, Any]]" = OrderedDict()
        self._lock = threading.Lock()

    def get(self, path: pathlib.Path, parse: Callable[[pathlib.Path], Any], extra: Any = None) -> Any:
        sig = (stat_sig(path), extra)
        key = str(path)
        with self._lock:
            hit = self._data.get(key)
            if hit and hit[0] == sig:
                self._data.move_to_end(key)
                return copy.deepcopy(hit[1])
        value = parse(path)
        with self._lock:
            self._data[key] = (sig, value)
            self._data.move_to_end(key)
            while len(self._data) > self._size:
                self._data.popitem(last=False)
        return copy.deepcopy(value)

    def clear(self) -> None:
        with self._lock:
            self._data.clear()
