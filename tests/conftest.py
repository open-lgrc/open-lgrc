from __future__ import annotations

import datetime as dt
import json
import shutil
from pathlib import Path

import pytest
import yaml

from open_lgrc.compiler import compile_workspace
from open_lgrc.constants import Layout

ROOT = Path(__file__).resolve().parent.parent
_GRAPH_PATH = ROOT / Layout.DIST_GRAPH
REF_DATE = (
    dt.date.fromisoformat(json.loads(_GRAPH_PATH.read_text(encoding="utf-8"))["reference_date"]) if _GRAPH_PATH.is_file() else dt.date(2026, 12, 20)
)


def read_yaml(path: Path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def write_yaml(path: Path, doc) -> None:
    path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True), encoding="utf-8")


@pytest.fixture(scope="session")
def baseline():
    graph, errors = compile_workspace(ROOT, REF_DATE, deterministic=True)
    assert not errors, errors
    return graph


@pytest.fixture
def workspace(tmp_path: Path) -> Path:
    """An isolated copy of the workspace that a test may mutate freely."""
    for name in Layout.WORKSPACE_DIRS:
        shutil.copytree(ROOT / name, tmp_path / name, ignore=shutil.ignore_patterns(".DS_Store"))
    return tmp_path


def compile_errors(ws: Path) -> list[str]:
    _, errors = compile_workspace(ws, REF_DATE, deterministic=True)
    return errors


def assert_fails_with(ws: Path, substring: str) -> None:
    errors = compile_errors(ws)
    assert errors, f"expected a failure containing {substring!r}, but compilation succeeded"
    assert any(substring in e for e in errors), f"expected {substring!r} in errors, got:\n  " + "\n  ".join(errors)
