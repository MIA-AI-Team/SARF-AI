"""Loads the repo's .env (same file the backend uses) into os.environ without overriding real env vars.

Looks in the repo root first, then dashboard/. Missing file is fine. Uses python-dotenv if installed,
otherwise a minimal KEY=VALUE parser.
"""
import os
from pathlib import Path

_HERE = Path(__file__).resolve().parent


def _parse(path):
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        v = v.split(" #", 1)[0].strip().strip("'\"")
        yield k.strip(), v


def load():
    for path in (_HERE.parent / ".env", _HERE / ".env"):
        if path.is_file():
            for k, v in _parse(path):
                os.environ.setdefault(k, v)


def flag(name, default=False):
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    return raw.strip().lower() in ("1", "true", "yes", "on")


load()
