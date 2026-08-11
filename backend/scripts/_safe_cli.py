"""Small bounded CLI helpers for the static-test copy of maintenance scripts."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Callable, TypeVar

T = TypeVar("T")


def bounded_cli_args(max_args: int = 64, max_len: int = 4096) -> list[str]:
    source = list(getattr(sys, "argv", [])[1:])
    if len(source) > max_args:
        raise ValueError("too many command line arguments")
    result: list[str] = []
    for item in source:
        text = str(item)
        if len(text) > max_len:
            raise ValueError("command line argument is too long")
        result.append(text)
    return result


def option(args: list[str], name: str, default: T | None = None, cast: Callable[[str], T] = str) -> T | None:
    if name not in args:
        return default
    idx = args.index(name)
    if idx + 1 >= len(args):
        raise ValueError(f"missing value for {name}")
    return cast(args[idx + 1])


def required_option(args: list[str], name: str, cast: Callable[[str], T] = str) -> T:
    value = option(args, name, None, cast)
    if value is None:
        raise ValueError(f"missing required option {name}")
    return value


def flag(args: list[str], name: str) -> bool:
    return name in args


def positional(args: list[str]) -> list[str]:
    result: list[str] = []
    skip_next = False
    for idx, item in enumerate(args):
        if skip_next:
            skip_next = False
            continue
        if item.startswith("-"):
            if idx + 1 < len(args) and not args[idx + 1].startswith("-"):
                skip_next = True
            continue
        result.append(item)
    return result


def path_value(text: str) -> Path:
    return Path(text)
