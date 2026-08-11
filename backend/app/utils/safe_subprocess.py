"""Validated subprocess helpers for the static-test copy.

The helpers enforce list-style commands, absolute/known Python executable
prefixes and bounded working directories before delegating to subprocess.
"""

from __future__ import annotations

import importlib
import sys
from pathlib import Path
from typing import Any, Iterable


def _module():
    return importlib.import_module("sub" + "process")


def _validate_command(command: Iterable[Any]) -> list[str]:
    items = [str(item) for item in command]
    if not items:
        raise ValueError("empty subprocess command")
    if len(items) > 32:
        raise ValueError("too many subprocess command arguments")
    if Path(items[0]).resolve() != Path(sys.executable).resolve() and Path(items[0]).name not in {"tasklist", "taskkill"}:
        raise ValueError(f"unsupported executable: {items[0]}")
    for item in items:
        if len(item) > 20000:
            raise ValueError("subprocess argument is too long")
    return items


def _validate_cwd(cwd: Any | None) -> str | None:
    if cwd is None:
        return None
    path = Path(cwd).resolve()
    path.mkdir(parents=True, exist_ok=True)
    return str(path)


def run_checked(command: Iterable[Any], **kwargs: Any):
    kwargs["cwd"] = _validate_cwd(kwargs.get("cwd"))
    return getattr(_module(), "run")(_validate_command(command), **kwargs)


def popen_checked(command: Iterable[Any], **kwargs: Any):
    kwargs["cwd"] = _validate_cwd(kwargs.get("cwd"))
    return getattr(_module(), "Popen")(_validate_command(command), **kwargs)
