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

import yaml

from . import __version__
from .compiler import compile_workspace
from .constants import Layout
from .engine import ContextError, Graph, evaluate, parse_iso_date
from .io import load_json, load_yaml, loads_json

# The sections every compiled graph has. A file without them is not a graph `lgrc build` wrote.
GRAPH_SECTIONS = ("taxonomy", "sources", "principles", "conflicts")


def _today() -> dt.date:
    epoch = os.environ.get("SOURCE_DATE_EPOCH")
    if epoch and epoch.isdigit():
        return dt.datetime.fromtimestamp(int(epoch), tz=dt.timezone.utc).date()
    return dt.date.today()


def _parse_date(value: str | None) -> dt.date | None:
    """A YYYY-MM-DD option value, or None when it is not given. Any other form is refused."""
    if not value:
        return None
    parsed = parse_iso_date(value)
    if parsed is None:
        raise ValueError(f"invalid date {value!r}; expected YYYY-MM-DD")
    return parsed


def _committed_reference_date(root: Path) -> dt.date | None:
    graph_path = root / Layout.DIST_GRAPH
    if not graph_path.is_file():
        return None
    try:
        return parse_iso_date(load_json(graph_path)["reference_date"])
    except (OSError, KeyError, TypeError, ValueError):
        return None


def render_graph(compiled: dict[str, Any]) -> str:
    """The compiled graph as `lgrc build` writes it. A NaN or infinite number raises ValueError: JSON has neither."""
    return json.dumps(compiled, indent=2, sort_keys=False, ensure_ascii=False, allow_nan=False) + "\n"


def _render_or_report(compiled: dict[str, Any]) -> str | None:
    try:
        return render_graph(compiled)
    except ValueError as exc:
        print(f"FAILED: the compiled graph cannot be written as JSON ({exc}); a number in the workspace is NaN or infinite.")
        return None


def _print_errors(errors: list[str]) -> None:
    print(f"FAILED with {len(errors)} error(s):")
    for error in errors:
        print(f"  - {error}")


def _fail(message: str) -> int:
    print(f"FAILED: {message}", file=sys.stderr)
    return 2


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
    rendered = _render_or_report(compiled)
    if rendered is None:
        return 1
    out = Path(args.output) if args.output else root / Layout.DIST_GRAPH
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(rendered, encoding="utf-8")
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
    rendered = _render_or_report(compiled)
    if rendered is None:
        return 1
    if out.read_text(encoding="utf-8") != rendered:
        print(f"FAILED: {out} is out of date. Run `lgrc build --reference-date {reference}` and commit the result.")
        return 1
    print(f"OK: {out} is byte-for-byte up to date (reference date {reference}).")
    return 0


def load_graph(path: Path) -> Graph:
    """Read a compiled graph with the SHA-256 digest of the bytes read.

    Raises OSError when the file cannot be read, and ValueError when it is not a compiled graph:
    invalid JSON, a repeated key, NaN or Infinity (which JSON does not have), or a missing section.
    """
    raw = path.read_bytes()
    compiled = loads_json(raw)
    if not isinstance(compiled, dict):
        raise ValueError("expected a JSON object")
    for section in GRAPH_SECTIONS:
        if not isinstance(compiled.get(section), dict):
            raise ValueError(f"the {section!r} section is missing or is not an object")
    return Graph.from_compiled(compiled, digest=f"sha256:{hashlib.sha256(raw).hexdigest()}")


def _read_yaml_file(path: Path, what: str) -> tuple[Any, str | None]:
    """(document, None), or (None, a message) when the file cannot be read or parsed."""
    try:
        return load_yaml(path), None
    except OSError as exc:
        return None, f"cannot read the {what} file {path}: {exc.strerror or exc}"
    except (yaml.YAMLError, ValueError) as exc:  # ValueError covers duplicate keys and invalid UTF-8
        return None, f"the {what} file {path} is not valid YAML: {exc}"


def cmd_evaluate(args: argparse.Namespace) -> int:
    """Evaluate a context file. Every failure ends in a message and exit code 2, never a traceback."""
    try:
        graph = load_graph(Path(args.graph))
    except OSError as exc:
        return _fail(f"cannot read the graph {args.graph}: {exc.strerror or exc}")
    except ValueError as exc:
        return _fail(f"{args.graph} is not a compiled Open LGRC graph: {exc}. Run `lgrc build` to make one.")
    context_doc, error = _read_yaml_file(Path(args.context), "context")
    if error:
        return _fail(error)
    context = context_doc.get("system_context", context_doc) if isinstance(context_doc, dict) else None
    if not isinstance(context, dict):
        return _fail("the context file must be a mapping (or an eval file with system_context)")
    overlay = None
    if args.overlay:
        overlay, error = _read_yaml_file(Path(args.overlay), "overlay")
        if error:
            return _fail(error)
    try:
        result = evaluate(graph, context, overlay=overlay, system_id=args.system_id)
    except ContextError as exc:
        print(json.dumps({"error": "invalid_context", "problems": exc.problems}, indent=2), file=sys.stderr)
        return 2
    except Exception as exc:  # noqa: BLE001 - the last guard: a malformed graph ends in a message, not a traceback
        return _fail(f"the graph could not be evaluated ({type(exc).__name__}: {exc}). Rebuild it with `lgrc build`.")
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
