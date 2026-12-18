"""Transitive impact analysis between two revisions of the knowledge base.

Comparing file names is not enough: editing a shared source anchor, a taxonomy or a hook rule can
change principles in other jurisdictions without touching their files. Both revisions are compiled
and every principle and conflict identity is compared, so reviewers see every jurisdiction whose
legal outcome may change.
"""

from __future__ import annotations

import datetime as dt
import io
import subprocess
import tarfile
import tempfile
from pathlib import Path
from typing import Any

from .compiler import compile_workspace
from .constants import GIT_SHA_RE


class RevisionError(ValueError):
    """Raised when a git revision cannot be exported safely."""


def export_revision(repo_root: Path, revision: str, destination: Path) -> None:
    """Extract ``revision`` of ``repo_root`` into ``destination`` without invoking a shell."""
    if not GIT_SHA_RE.match(revision):
        raise RevisionError(f"Refusing revision {revision!r}: expected a 7-40 character hexadecimal commit SHA")
    archive = subprocess.run(
        ["git", "archive", "--format=tar", revision],
        cwd=repo_root,
        check=True,
        capture_output=True,
    ).stdout
    with tarfile.open(fileobj=io.BytesIO(archive)) as tar:
        for member in tar.getmembers():
            target = (destination / member.name).resolve()
            if not target.is_relative_to(destination.resolve()) or member.issym() or member.islnk():
                raise RevisionError(f"Refusing unsafe archive member {member.name!r} in {revision}")
        try:
            tar.extractall(destination, filter="data")
        except TypeError:  # Python builds without tarfile extraction filters
            tar.extractall(destination)  # noqa: S202 - members validated above


def compute_impacted_jurisdictions(base_graph: dict[str, Any], head_graph: dict[str, Any]) -> list[str]:
    impacted: set[str] = set()
    base_p, head_p = base_graph.get("principles", {}), head_graph.get("principles", {})
    for pid in set(base_p) | set(head_p):
        if pid not in base_p:
            impacted.update(head_p[pid]["applicability"]["jurisdictions"])
        elif pid not in head_p:
            impacted.update(base_p[pid]["applicability"]["jurisdictions"])
        elif base_p[pid]["uuid"] != head_p[pid]["uuid"]:
            impacted.update(base_p[pid]["applicability"]["jurisdictions"])
            impacted.update(head_p[pid]["applicability"]["jurisdictions"])

    base_c, head_c = base_graph.get("conflicts", {}), head_graph.get("conflicts", {})
    for cid in set(base_c) | set(head_c):
        if cid in base_c and cid in head_c and base_c[cid]["uuid"] == head_c[cid]["uuid"]:
            continue
        for conflicts, principles in ((base_c, base_p), (head_c, head_p)):
            if cid in conflicts:
                for pid in conflicts[cid]["principles_in_tension"]:
                    if pid in principles:
                        impacted.update(principles[pid]["applicability"]["jurisdictions"])
    return sorted(impacted)


def impacted_between(repo_root: Path, base: str, head: str, reference_date: dt.date) -> tuple[dict[str, Any], list[str]]:
    """Compile two revisions and return ({base, head, impacted_jurisdictions}, head_errors)."""
    with tempfile.TemporaryDirectory() as tmp_base, tempfile.TemporaryDirectory() as tmp_head:
        export_revision(repo_root, base, Path(tmp_base))
        export_revision(repo_root, head, Path(tmp_head))
        # A base revision that predates the knowledge base (no schemas yet) counts as an empty graph,
        # so every jurisdiction in the head revision is reported as impacted.
        base_graph: dict[str, Any] = {}
        if (Path(tmp_base) / "schemas").is_dir():
            base_graph, _base_errors = compile_workspace(Path(tmp_base), reference_date, deterministic=True)
        head_graph, head_errors = compile_workspace(Path(tmp_head), reference_date, deterministic=True)
    report = {
        "base": base,
        "head": head,
        "impacted_jurisdictions": compute_impacted_jurisdictions(base_graph, head_graph),
    }
    return report, head_errors
