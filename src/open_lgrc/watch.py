"""Source-change watcher."""

from __future__ import annotations

import argparse


def register_cli(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("watch", help="check official sources for changes (not implemented yet)")
    p.set_defaults(func=lambda args: _not_implemented())


def _not_implemented() -> int:
    raise NotImplementedError("watch is not implemented yet")
