"""Deterministic identities for compiled principles and conflicts.

A principle's UUIDv5 is computed over its normative content only: applicability, rule, grounding,
controls and policy checks. It also folds in

* the SHA-256 of every policy-hook rule file the principle references, and
* the content hash of every source anchor the principle *mandates*.

So editing a hook rule, or a change in the cited legal text, rotates the UUID. Organizations pin
exceptions to that UUID, which makes a silent change of the underlying rule visible as drift.
Set-like lists are sorted first, so reordering them never changes the identity. That includes the
alternative groups of ``applicability.any_of_groups`` and the thresholds inside each group.
"""

from __future__ import annotations

import copy
import json
import uuid
from typing import Any

from .constants import OPEN_LGRC_NAMESPACE


def canonicalize_condition_block(block: dict[str, Any]) -> dict[str, Any]:
    return {key: sorted(block[key]) for key in ("all_of", "any_of", "none_of") if key in block}


def canonicalize_thresholds(thresholds: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Threshold rules in a fixed order, so reordering them never changes an identity."""
    return sorted(thresholds, key=lambda t: (t["metric"], t["op"], t["value"]))


def canonicalize_condition_group(group: dict[str, Any]) -> dict[str, Any]:
    """An alternative group of ``any_of_groups``: its trigger lists and its own thresholds, each sorted."""
    canonical = canonicalize_condition_block(group)
    if "thresholds" in group:
        canonical["thresholds"] = canonicalize_thresholds(group["thresholds"])
    return canonical


def canonicalize_principle(
    doc: dict[str, Any],
    rule_hashes: dict[str, str],
    mandated_anchor_hashes: dict[str, str],
) -> dict[str, Any]:
    app = copy.deepcopy(doc["applicability"])
    for key in ("jurisdictions", "required_nexus", "actor_roles", "sectors", "ai_risk_tiers"):
        if key in app:
            app[key] = sorted(app[key])
    app["conditions"] = canonicalize_condition_block(app["conditions"])
    if "any_of_groups" in app:
        groups = [canonicalize_condition_group(g) for g in app["any_of_groups"]]
        app["any_of_groups"] = sorted(groups, key=lambda g: json.dumps(g, sort_keys=True))
    if "thresholds" in app:
        app["thresholds"] = canonicalize_thresholds(app["thresholds"])

    grounded = []
    for entry in doc["grounded_in"]:
        entry_copy = copy.deepcopy(entry)
        if "anchor_ids" in entry_copy:
            entry_copy["anchor_ids"] = sorted(entry_copy["anchor_ids"])
        grounded.append(entry_copy)
    grounded.sort(key=lambda g: (g["source_id"], g["relation"], g.get("ref", "")))

    counsel = copy.deepcopy(doc["counsel"])
    for bucket in ("technological", "organizational", "legal_contractual"):
        if bucket in counsel:
            for item in counsel[bucket]:
                if "roles" in item:
                    item["roles"] = sorted(item["roles"])
                # No default for `waivable`: the schema requires it, and a missing flag must never
                # read as "waivable".
            counsel[bucket].sort(key=lambda c: c["control_id"])

    checks = []
    for check in doc.get("policy_checks", []):
        check_copy = copy.deepcopy(check)
        check_copy["rule_sha256"] = rule_hashes.get(check["rule_path"], "")
        checks.append(check_copy)
    checks.sort(key=lambda c: (c["engine"], c["rule_path"], c["severity"]))

    return {
        "id": doc["id"],
        "domain": doc["domain"],
        "status": doc.get("status", "active"),
        "applicability": app,
        "rule": doc["rule"],
        "grounded_in": grounded,
        "mandated_anchor_hashes": dict(sorted(mandated_anchor_hashes.items())),
        "counsel": counsel,
        "policy_checks": checks,
    }


def canonicalize_conflict(doc: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": doc["id"],
        "principles_in_tension": sorted(doc["principles_in_tension"]),
        "when_triggers": canonicalize_condition_block(doc["when_triggers"]) if doc.get("when_triggers") else None,
        "grounded_in": doc.get("grounded_in", []),
        "tension": doc["tension"],
        "precedence_logic": doc["precedence_logic"],
        "evaluation_strategy": doc.get("evaluation_strategy", "first_match"),
        "resolution_paths": doc["resolution_paths"],
        "escalation_trigger": doc["escalation_trigger"],
    }


def compute_uuidv5(kind: str, normative_payload: dict[str, Any]) -> str:
    canonical = json.dumps({"kind": kind, "payload": normative_payload}, sort_keys=True, separators=(",", ":"))
    return str(uuid.uuid5(OPEN_LGRC_NAMESPACE, canonical))
