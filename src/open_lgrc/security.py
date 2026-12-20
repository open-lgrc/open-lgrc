"""Supply-chain guards for the repository and its policy hooks.

Policy hooks are executable rules contributed by the community (OPA Rego, Semgrep, JSON Schema).
These checks keep them declarative and side-effect free: no network calls, no host introspection,
no code-rewriting autofixes, no catastrophic-backtracking regexes, no symlink escapes.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from .constants import (
    ALLOWED_SEMGREP_RULE_KEYS,
    BANNED_REGO_PATTERNS,
    FORBIDDEN_SEMGREP_KEYS,
    PROMPT_INJECTION_PATTERNS,
    REDOS_NESTED_QUANTIFIER_RE,
)
from .io import load_json, safe_load_document

# Bidirectional overrides/marks (Trojan Source, CVE-2021-42574), invisible token splitters,
# and deprecated Unicode Tag characters used to hide prompt payloads.
# Zero-width joiners (U+200C/U+200D) are intentionally allowed for legitimate multilingual scripts.
_FORBIDDEN_CODEPOINTS = frozenset(
    {
        0x061C,  # ARABIC LETTER MARK
        0x200B,  # ZERO WIDTH SPACE
        0x200E,  # LEFT-TO-RIGHT MARK
        0x200F,  # RIGHT-TO-LEFT MARK
        0x2060,  # WORD JOINER
        0xFEFF,  # ZERO WIDTH NO-BREAK SPACE / BOM
    }
    | set(range(0x202A, 0x202F))  # LRE, RLE, PDF, LRO, RLO
    | set(range(0x2066, 0x206A))  # LRI, RLI, FSI, PDI
)


def _is_forbidden_control_char(char: str) -> bool:
    code = ord(char)
    if code in _FORBIDDEN_CODEPOINTS:
        return True
    if 0xE0000 <= code <= 0xE007F:
        return True
    if code < 0x20 and char not in ("\n", "\r", "\t"):
        return True
    return 0x7F <= code <= 0x9F


def _describe_forbidden_char(char: str) -> str:
    code = ord(char)
    if code in range(0x202A, 0x202F) or code in range(0x2066, 0x206A) or code in (0x061C, 0x200E, 0x200F):
        kind = "hidden bidirectional control"
    elif 0xE0000 <= code <= 0xE007F:
        kind = "invisible Unicode tag character"
    elif code in (0x200B, 0x2060, 0xFEFF):
        kind = "invisible format character"
    else:
        kind = "non-printable control character"
    return f"{kind} U+{code:04X}"


def _scan_text_safety(text: str, label: str, location: str, errors: list[str]) -> None:
    seen_codes: set[int] = set()
    for char in text:
        if _is_forbidden_control_char(char):
            code = ord(char)
            if code not in seen_codes:
                seen_codes.add(code)
                errors.append(f"[{label}] Content-safety violation at {location}: {_describe_forbidden_char(char)} is forbidden in Open LGRC records")
    for pattern, reason in PROMPT_INJECTION_PATTERNS:
        match = pattern.search(text)
        if match:
            snippet = match.group(0).strip().replace("\n", " ")
            errors.append(f"[{label}] Content-safety violation at {location}: possible {reason} ({snippet!r})")


def scan_raw_file_controls(path: Path, label: str, errors: list[str]) -> None:
    """Scan raw file text (including comments) for forbidden Unicode bidi, tag, or control chars."""
    try:
        raw = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return
    seen_codes: set[int] = set()
    for lineno, line in enumerate(raw.splitlines(), start=1):
        for char in line:
            if _is_forbidden_control_char(char):
                code = ord(char)
                if code not in seen_codes:
                    seen_codes.add(code)
                    errors.append(
                        f"[{label}] Content-safety violation at line {lineno}: {_describe_forbidden_char(char)} is forbidden in Open LGRC files"
                    )


def scan_content_safety(doc: Any, label: str, errors: list[str]) -> None:
    """Walk a parsed YAML/JSON document and reject hidden control chars or prompt-injection payloads."""

    def walk(node: Any, path: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                key_str = str(key)
                next_path = f"{path}.{key_str}" if path else key_str
                if isinstance(key, str):
                    _scan_text_safety(key, label, next_path, errors)
                walk(value, next_path)
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, f"{path}[{idx}]" if path else f"[{idx}]")
        elif isinstance(node, str):
            _scan_text_safety(node, label, path or "<root>", errors)

    walk(doc, "")


def check_no_symlinks(base_root: Path, errors: list[str], directories: tuple[str, ...]) -> None:
    """Reject symlinks in every directory the compiler reads (content, schemas, hooks, output)."""
    for name in directories:
        top = base_root / name
        if top.is_symlink():
            errors.append(f"[SECURITY] Symlink forbidden in an Open LGRC workspace: {name}")
            continue
        if not top.is_dir():
            continue
        for path in sorted(top.rglob("*")):
            if path.is_symlink():
                errors.append(f"[SECURITY] Symlink forbidden in an Open LGRC workspace: {path.relative_to(base_root)}")


def load_opa_capabilities(cap_path: Path, errors: list[str]) -> set[str]:
    """Load the allowlist of OPA builtins and refuse network or host builtins."""
    allowed: set[str] = set()
    if not cap_path.is_file():
        errors.append("[runtime/hooks/opa-capabilities.json] Missing OPA capabilities sandbox profile")
        return allowed
    try:
        cap_doc = load_json(cap_path)
    except ValueError as exc:
        errors.append(f"[runtime/hooks/opa-capabilities.json] Invalid JSON: {exc}")
        return allowed
    for builtin in cap_doc.get("builtins", []):
        name = builtin.get("name", "")
        if name.startswith(("http.", "net.")) or name == "opa.runtime":
            errors.append(f"[opa-capabilities.json] Forbidden network/host builtin present: {name}")
        allowed.add(name)
    return allowed


def scan_semgrep_rule(rule_path: Path, label: str, errors: list[str]) -> None:
    """Walk a Semgrep rule file and reject keys or regexes outside the allowlist."""
    scan_raw_file_controls(rule_path, label, errors)
    errors_before = len(errors)
    doc = safe_load_document(rule_path, label, errors)
    if doc is None:
        if len(errors) == errors_before:
            errors.append(f"[{label}] Empty Semgrep rule file")
        return
    if not isinstance(doc, dict) or not isinstance(doc.get("rules"), list) or not doc["rules"]:
        errors.append(f"[{label}] Semgrep file must declare a non-empty top-level 'rules' list")
        return
    scan_content_safety(doc, label, errors)

    def walk(node: Any, ctx: str) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in FORBIDDEN_SEMGREP_KEYS or str(key).startswith("r2c-internal"):
                    errors.append(f"[{label}] Security violation at {ctx}.{key}: '{key}' is forbidden in Open LGRC Semgrep rules")
                if key in ("pattern-regex", "regex") and isinstance(value, str):
                    try:
                        re.compile(value)
                    except re.error as rex:
                        errors.append(f"[{label}] Invalid regex at {ctx}.{key}: {rex}")
                    if REDOS_NESTED_QUANTIFIER_RE.search(value):
                        errors.append(f"[{label}] Potential ReDoS nested quantifier at {ctx}.{key}: {value!r}")
                walk(value, f"{ctx}.{key}")
        elif isinstance(node, list):
            for idx, item in enumerate(node):
                walk(item, f"{ctx}[{idx}]")

    for idx, rule in enumerate(doc["rules"]):
        if not isinstance(rule, dict):
            errors.append(f"[{label}] rules[{idx}] must be an object")
            continue
        unknown = set(rule) - ALLOWED_SEMGREP_RULE_KEYS - FORBIDDEN_SEMGREP_KEYS
        if unknown:
            errors.append(f"[{label}] Unallowlisted Semgrep rule keys at rules[{idx}]: {sorted(unknown)}")
        paths_cfg = rule.get("paths")
        if isinstance(paths_cfg, dict):
            for excl in paths_cfg.get("exclude", []) or []:
                if excl in ("*", "**", "**/*"):
                    errors.append(f"[{label}] Blanket path exclusion '{excl}' forbidden in Semgrep rule")
        walk(rule, f"rules[{idx}]")


def scan_opa_rule(rule_path: Path, label: str, allowed_builtins: set[str], errors: list[str]) -> None:
    """Static scan of a Rego file: package header, banned builtins, allowlisted dotted builtins."""
    text = rule_path.read_text(encoding="utf-8")
    _scan_text_safety(text, label, "<file>", errors)
    if not re.search(r"^\s*package\s+[a-zA-Z0-9_.]+\s*$", text, flags=re.MULTILINE):
        errors.append(f"[{label}] OPA Rego rule must declare a valid 'package <name>' header")
    for pattern, message in BANNED_REGO_PATTERNS:
        if pattern.search(text):
            errors.append(f"[{label}] Security violation: {message}")
    for match in re.finditer(r"\b([a-z][a-z0-9_]*\.[a-z][a-z0-9_.]*)\s*\(", text):
        fn_name = match.group(1)
        if fn_name.startswith(("input.", "data.")):
            continue
        if fn_name not in allowed_builtins:
            errors.append(f"[{label}] OPA dotted builtin '{fn_name}' is not allowlisted in runtime/hooks/opa-capabilities.json")
