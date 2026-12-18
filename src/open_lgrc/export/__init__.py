"""Exports of the compiled graph to other formats."""

from __future__ import annotations

import argparse


def register_cli(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("export", help="export the compiled graph to other formats (not implemented yet)")
    p.set_defaults(func=lambda args: _not_implemented())


def _not_implemented() -> int:
    raise NotImplementedError("export is not implemented yet")
