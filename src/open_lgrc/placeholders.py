"""Guard against publishing unfinished scaffolds."""

from __future__ import annotations

from typing import Any


def find_placeholders(node: Any, path: str = "") -> list[str]:
    """Return the locations of unfinished scaffold placeholders (strings containing 'TODO')."""
    found: list[str] = []
    if isinstance(node, dict):
        for key, value in node.items():
            found.extend(find_placeholders(value, f"{path}.{key}" if path else str(key)))
    elif isinstance(node, list):
        for idx, item in enumerate(node):
            found.extend(find_placeholders(item, f"{path}[{idx}]"))
    elif isinstance(node, str) and "TODO" in node:
        found.append(path or "<root>")
    return found


def reject_placeholders(doc: Any, label: str, errors: list[str]) -> None:
    for location in find_placeholders(doc):
        errors.append(f"[{label}] Unfinished placeholder (TODO) at {location}")
