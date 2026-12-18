"""Exports of the compiled graph to other formats.

lgrc export oscal-catalog   write the graph as an OSCAL catalog in JSON (docs/interop/oscal.md)
"""

from __future__ import annotations

import argparse

from . import oscal


def register_cli(sub: argparse._SubParsersAction) -> None:
    """Register ``lgrc export`` and one sub-command per export format."""
    parser = sub.add_parser("export", help="export the compiled graph to other formats")
    formats = parser.add_subparsers(dest="format", metavar="FORMAT", required=True)
    oscal.register_cli(formats)
