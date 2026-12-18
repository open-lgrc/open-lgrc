"""Command-line interface: ``lgrc``.

lgrc validate              validate the workspace, write nothing
lgrc build                 validate and write dist/lgrc-graph.json
lgrc check                 fail if dist/lgrc-graph.json is out of date (CI)
lgrc evaluate --context f  evaluate a context file against the compiled graph
lgrc diff BASE HEAD        jurisdictions affected between two commits
lgrc freshness             list records whose review is overdue
lgrc new ...               scaffold a principle, source, conflict or eval
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

from . import __version__
from .compiler import compile_workspace
from .constants import Layout
from .engine import ContextError, Graph, evaluate
from .io import load_json, load_yaml


def _today() -> dt.date:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        return dt.datetime.fromtimestamp(int(epoch), tz=dt.timezone.utc).date()
    return dt.date.today()


def _parse_date(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def _committed_reference_date(root: Path) -> dt.date | None:
    graph_path = root / Layout.DIST_GRAPH
    if not graph_path.is_file():
        return None
    try:
        return dt.date.fromisoformat(load_json(graph_path)["reference_date"])
    except (KeyError, ValueError):
        return None


def render_graph(compiled: dict[str, Any]) -> str:
    return json.dumps(compiled, indent=2, sort_keys=False, ensure_ascii=False) + "\n"


def _print_errors(errors: list[str]) -> None:
    print(f"FAILED with {len(errors)} error(s):")
    for error in errors:
        print(f"  - {error}")


def cmd_validate(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    reference = _parse_date(args.reference_date) or _committed_reference_date(root) or _today()
    compiled, errors = compile_workspace(root, reference, deterministic=True)
    if errors:
        _print_errors(errors)
        return 1
    counts = compiled["counts"]
    print(
        f"OK (schema {compiled['schema_version']}, reference date {reference}): {counts['sources']} sources, "
        f"{counts['principles']} principles, {counts['conflicts']} conflicts, {counts['overlays']} overlays, "
        f"{counts['evals']} evals."
    )
    return 0


def cmd_build(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    reference = _parse_date(args.reference_date) or _today()
    compiled, errors = compile_workspace(root, reference, deterministic=True)
    if errors:
        _print_errors(errors)
        return 1
    out = Path(args.output) if args.output else root / Layout.DIST_GRAPH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(render_graph(compiled), encoding="utf-8")
    for pid, principle in sorted(compiled["principles"].items()):
        print(f"  {pid} -> {principle['uuid']}")
    print(f"Compiled graph written to {out} (reference date {reference}).")
    return 0


def cmd_check(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    out = root / Layout.DIST_GRAPH
    reference = _parse_date(args.reference_date) or _committed_reference_date(root)
    if not out.is_file() or reference is None:
        print(f"FAILED: {out} is missing or has no reference_date. Run `lgrc build --reference-date YYYY-MM-DD`.")
        return 1
    compiled, errors = compile_workspace(root, reference, deterministic=True)
    if errors:
        _print_errors(errors)
        return 1
    if out.read_text(encoding="utf-8") != render_graph(compiled):
        print(f"FAILED: {out} is out of date. Run `lgrc build --reference-date {reference}` and commit the result.")
        return 1
    print(f"OK: {out} is byte-for-byte up to date (reference date {reference}).")
    return 0


def load_graph(path: Path) -> Graph:
    raw = path.read_bytes()
    compiled = json.loads(raw)
    return Graph.from_compiled(compiled, digest=f"sha256:{hashlib.sha256(raw).hexdigest()}")


def cmd_evaluate(args: argparse.Namespace) -> int:
    graph = load_graph(Path(args.graph))
    context_doc = load_yaml(Path(args.context))
    context = context_doc.get("system_context", context_doc) if isinstance(context_doc, dict) else None
    if not isinstance(context, dict):
        print("FAILED: the context file must be a mapping (or an eval file with system_context)", file=sys.stderr)
        return 2
    overlay = load_yaml(Path(args.overlay)) if args.overlay else None
    try:
        result = evaluate(graph, context, overlay=overlay, system_id=args.system_id)
    except ContextError as exc:
        print(json.dumps({"error": "invalid_context", "problems": exc.problems}, indent=2), file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


def cmd_diff(args: argparse.Namespace) -> int:
    from .diff import RevisionError, impacted_between

    root = Path(args.root).resolve()
    reference = _parse_date(args.reference_date) or _committed_reference_date(root) or _today()
    try:
        report, head_errors = impacted_between(root, args.base, args.head, reference)
    except RevisionError as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 2
    if head_errors:
        _print_errors(head_errors)
        return 1
    print(json.dumps(report))
    return 0


def cmd_freshness(args: argparse.Namespace) -> int:
    root = Path(args.root).resolve()
    as_of = _parse_date(args.as_of) or _today()
    compiled, errors = compile_workspace(root, as_of, deterministic=True)
    if errors:
        _print_errors(errors)
        return 1
    overdue = []
    for kind in ("sources", "principles", "conflicts"):
        for rid, record in sorted(compiled[kind].items()):
            if record.get("_compiled", {}).get("ttl_status") == "overdue":
                overdue.append(f"{kind[:-1]} {rid}")
    if overdue:
        print(f"{len(overdue)} record(s) overdue for review as of {as_of}:")
        for item in overdue:
            print(f"  - {item}")
        return 1
    print(f"OK: no record is overdue for review as of {as_of}.")
    return 0


def cmd_new(args: argparse.Namespace) -> int:
    from . import scaffold

    root = Path(args.root).resolve()
    if args.kind == "principle":
        out = scaffold.scaffold_principle(root, args.id, args.jurisdiction, args.maintainer, args.domain, args.force)
    elif args.kind == "source":
        out = scaffold.scaffold_source(root, args.id, args.jurisdiction, args.type, args.maintainer, args.force)
    elif args.kind == "conflict":
        principles = [p.strip() for p in args.principles.split(",") if p.strip()]
        out = scaffold.scaffold_conflict(root, args.id, principles, args.maintainer, args.force)
    else:
        out = scaffold.scaffold_eval(root, args.id, args.jurisdiction, args.force)
    print(f"Created {out}. Replace every TODO, then run `lgrc validate`.")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="lgrc", description="Open LGRC reference implementation")
    parser.add_argument("--version", action="version", version=f"open-lgrc {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def with_root(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--root", default=".", help="workspace root (default: current directory)")
        return p

    p = with_root(sub.add_parser("validate", help="validate the workspace without writing anything"))
    p.add_argument("--reference-date", help="YYYY-MM-DD; defaults to the committed graph's date, then today")
    p.set_defaults(func=cmd_validate)

    p = with_root(sub.add_parser("build", help="validate and write the compiled graph"))
    p.add_argument("--reference-date", help="YYYY-MM-DD used for review deadlines and expiries (default: today)")
    p.add_argument("--output", help=f"output path (default: {Layout.DIST_GRAPH})")
    p.set_defaults(func=cmd_build)

    p = with_root(sub.add_parser("check", help="fail if the committed compiled graph is out of date"))
    p.add_argument("--reference-date", help="YYYY-MM-DD; defaults to the committed graph's date")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("evaluate", help="evaluate a context against a compiled graph")
    p.add_argument("--context", required=True, help="YAML/JSON context file (or an eval file)")
    p.add_argument("--graph", default=Layout.DIST_GRAPH, help=f"compiled graph (default: {Layout.DIST_GRAPH})")
    p.add_argument("--overlay", help="optional organization overlay YAML")
    p.add_argument("--system-id", help="optional system id inside the overlay")
    p.set_defaults(func=cmd_evaluate)

    p = with_root(sub.add_parser("diff", help="jurisdictions whose outcome may change between two commits"))
    p.add_argument("base")
    p.add_argument("head")
    p.add_argument("--reference-date")
    p.set_defaults(func=cmd_diff)

    p = with_root(sub.add_parser("freshness", help="list sources, principles and conflicts overdue for review"))
    p.add_argument("--as-of", help="YYYY-MM-DD (default: today)")
    p.set_defaults(func=cmd_freshness)

    p_new = sub.add_parser("new", help="scaffold a new record")
    new_sub = p_new.add_subparsers(dest="kind", required=True)
    q = with_root(new_sub.add_parser("principle"))
    q.add_argument("--id", required=True)
    q.add_argument("--domain")
    q.add_argument("--jurisdiction", default="EEA")
    q.add_argument("--maintainer", required=True, help="your GitHub handle, e.g. @octocat")
    q.add_argument("--force", action="store_true")
    q = with_root(new_sub.add_parser("source"))
    q.add_argument("--id", required=True)
    q.add_argument("--jurisdiction", default="EEA")
    q.add_argument("--type", default="legislation", choices=["legislation", "regulation", "case-law", "guidance", "standard"])
    q.add_argument("--maintainer", required=True)
    q.add_argument("--force", action="store_true")
    q = with_root(new_sub.add_parser("conflict"))
    q.add_argument("--id", required=True)
    q.add_argument("--principles", required=True, help="comma-separated principle ids (at least two)")
    q.add_argument("--maintainer", required=True)
    q.add_argument("--force", action="store_true")
    q = with_root(new_sub.add_parser("eval"))
    q.add_argument("--id", required=True)
    q.add_argument("--jurisdiction", default="DE")
    q.add_argument("--force", action="store_true")
    p_new.set_defaults(func=cmd_new)

    # Extensions register their own sub-commands; optional dependencies are imported lazily inside them.
    from . import export, mcp_server, watch

    for extension in (mcp_server, watch, export):
        extension.register_cli(sub)

    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except (FileExistsError, ValueError) as exc:
        print(f"FAILED: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
