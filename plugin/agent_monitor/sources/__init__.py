"""Session sources. Each module exposes ``list_sessions``, ``load_session`` and ``fingerprint``."""

from . import antigravity, claude, codex

SOURCES = {"codex": codex, "antigravity": antigravity, "claude": claude}
