"""Fail-closed file loading.

PyYAML's default safe loader silently keeps the last value when a mapping repeats a key.
In a legal knowledge base that is a fail-open bug: a second ``waivable: true`` line would
quietly override ``waivable: false``. The loader below rejects duplicate keys instead.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml
from yaml.constructor import ConstructorError
from yaml.nodes import MappingNode


class DuplicateKeyError(ValueError):
    """Raised when a YAML mapping repeats a key."""


class _StrictSafeLoader(yaml.SafeLoader):
    """SafeLoader that refuses duplicate mapping keys."""

    def construct_mapping(self, node: MappingNode, deep: bool = False) -> dict[Any, Any]:
        if not isinstance(node, MappingNode):
            raise ConstructorError(None, None, f"expected a mapping node, but found {node.id}", node.start_mark)
        seen: dict[Any, Any] = {}
        for key_node, _value_node in node.value:
            key = self.construct_object(key_node, deep=deep)
            if key in seen:
                mark = key_node.start_mark
                raise DuplicateKeyError(f"duplicate key {key!r} at line {mark.line + 1}, column {mark.column + 1}")
            seen[key] = True
        return super().construct_mapping(node, deep=deep)


def load_yaml_text(text: str) -> Any:
    """Parse one YAML document from text, rejecting duplicate keys."""
    return yaml.load(text, Loader=_StrictSafeLoader)  # noqa: S506 - strict SafeLoader subclass


def load_yaml(path: Path) -> Any:
    """Load one YAML document, rejecting duplicate keys."""
    return load_yaml_text(path.read_text(encoding="utf-8"))


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise DuplicateKeyError(f"duplicate JSON key {key!r}")
        out[key] = value
    return out


def _no_constants(name: str) -> Any:
    raise ValueError(f"{name} is not a JSON number; JSON (RFC 8259) has no NaN or infinity")


def loads_json(text: str | bytes) -> Any:
    """Parse JSON, rejecting duplicate object keys and the non-standard constants NaN and Infinity.

    Python's json module accepts both by default. A repeated key would silently keep the last value
    (see :func:`load_yaml`), and a NaN threshold compares false with everything.
    """
    return json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constants)


def load_json(path: Path) -> Any:
    """Load JSON with :func:`loads_json`."""
    return loads_json(path.read_text(encoding="utf-8"))


def list_content_files(directory: Path, errors: list[str], label: str) -> list[Path]:
    """Return the ``*.yaml`` files of a content directory, sorted.

    Any other visible file (``.yml``, ``.json``, a stray draft) is reported as an error instead of
    being skipped, so content can never be silently left out of the compiled graph.
    """
    if not directory.is_dir():
        return []
    files: list[Path] = []
    for path in sorted(directory.iterdir()):
        if path.name.startswith("."):
            continue
        if path.is_dir():
            errors.append(f"[{label}/{path.name}] Unexpected sub-directory in a content directory")
            continue
        if path.suffix != ".yaml":
            errors.append(f"[{label}/{path.name}] Unsupported file type; content files must use the .yaml extension")
            continue
        files.append(path)
    return files


def safe_load_document(path: Path, label: str, errors: list[str]) -> Any:
    """Load a YAML document and turn parser failures into structured errors."""
    try:
        return load_yaml(path)
    except DuplicateKeyError as exc:
        errors.append(f"[{label}] Duplicate key rejected: {exc}")
    except yaml.YAMLError as exc:
        errors.append(f"[{label}] Invalid YAML: {exc}")
    except UnicodeDecodeError as exc:
        errors.append(f"[{label}] File is not valid UTF-8: {exc}")
    return None
