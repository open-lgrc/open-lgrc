"""MCP server exposing the Open LGRC engine to AI agents."""

from __future__ import annotations

import argparse


def register_cli(sub: argparse._SubParsersAction) -> None:
    p = sub.add_parser("mcp", help="serve the compiled graph to AI agents over MCP (not implemented yet)")
    p.set_defaults(func=lambda args: _not_implemented())


def _not_implemented() -> int:
    raise NotImplementedError("mcp is not implemented yet")
