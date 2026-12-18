"""Contributor scaffolding: ``lgrc new principle|source|conflict|eval``.

Scaffolds are deliberately incomplete. Every placeholder starts with ``TODO`` and the compiler
refuses any library file that still contains one, so an unfinished skeleton can never be
published as if it were reviewed content.
"""

from __future__ import annotations

import datetime as dt
from pathlib import Path

from .constants import DOMAIN_PREFIXES, Layout

PREFIX_TO_DOMAIN = {prefix: domain for domain, prefix in DOMAIN_PREFIXES.items()}

DEFAULT_ROLE_AND_TRIGGER = {
    "privacy": ("controller", "personal_data_collection"),
    "ai-governance": ("ai_provider", "high_risk_ai_deployment"),
    "ip": ("licensee", "oss_copyleft_ingestion"),
    "commercial": ("vendor_supplier", "enterprise_dpa_negotiation"),
    "corporate": ("board_fiduciary", "board_material_risk_oversight"),
    "ethics-trade-sanctions": ("exporter", "counterparty_onboarding"),
}


def infer_domain(principle_id: str, explicit_domain: str | None = None) -> str:
    prefix = principle_id.split(".", 1)[0]
    inferred = PREFIX_TO_DOMAIN.get(prefix)
    if not inferred:
        raise ValueError(f"Principle id '{principle_id}' must start with one of: {sorted(PREFIX_TO_DOMAIN)}")
    if explicit_domain and explicit_domain != inferred:
        raise ValueError(f"Id prefix '{prefix}.' maps to domain '{inferred}', not '{explicit_domain}'")
    return inferred


def _write(target: Path, content: str, force: bool) -> Path:
    if target.exists() and not force:
        raise FileExistsError(f"{target} already exists (use --force to overwrite)")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")
    return target


def scaffold_principle(
    root: Path, pid: str, jurisdiction: str, maintainer: str, domain: str | None = None, force: bool = False, today: dt.date | None = None
) -> Path:
    domain = infer_domain(pid, domain)
    role, trigger = DEFAULT_ROLE_AND_TRIGGER[domain]
    day = (today or dt.date.today()).isoformat()
    content = f'''id: "{pid}"
schema_version: "0.1"
domain: "{domain}"
title: "TODO: short imperative title"
version: "0.1.0"
status: "draft"
maturity: "community"
consensus: "settled"

applicability:
  jurisdictions: ["{jurisdiction}"]
  required_nexus: ["corporate_establishment", "customer_markets"]
  actor_roles: ["{role}"]
  conditions:
    all_of: ["{trigger}"]

rule:
  deontic: "obligation"
  summary: "TODO: a clear, testable statement of what the law requires."
  non_negotiables:
    - "TODO: the floor that no risk appetite can lower."

grounded_in:
  - source_id: "todo.replace-with-a-source-id"
    anchor_ids: ["todo-anchor"]
    relation: "mandates"

counsel:
  technological:
    - control_id: "{pid}.todo-control"
      control: "TODO: a concrete control."
      waivable: false
      roles: ["engineer"]
      effort: "medium"
      evidence:
        - "TODO: the artifact an auditor would inspect"

risk_profile:
  severity: "medium"
  enforcement_priority: "baseline"

provenance:
  ai_assisted: false
  changelog_summary: "TODO: what changed and why."

lifecycle:
  volatility: "medium"
  last_verified: "{day}"
  maintainers: ["{maintainer}"]
'''
    return _write(root / Layout.PRINCIPLES / f"{pid}.yaml", content, force)


def scaffold_source(
    root: Path, sid: str, jurisdiction: str, source_type: str, maintainer: str, force: bool = False, today: dt.date | None = None
) -> Path:
    day = (today or dt.date.today()).isoformat()
    content = f'''id: "{sid}"
schema_version: "0.1"
type: "{source_type}"
authority_level: "binding"
issuer: "TODO: official issuer"
jurisdiction: "{jurisdiction}"
title: "TODO: official title"
canonical_url: "https://example.org/TODO-official-url"
canonical_uri_scheme: "OFFICIAL_URL"
languages:
  - code: "en"
    is_authoritative: true
    url: "https://example.org/TODO-official-url"
effective_from: "{day}"
anchors:
  - anchor_id: "art-1"
    ref: "TODO: Art. 1"
    summary: "TODO: a faithful one-sentence summary of the provision."
    effective_date: "{day}"
status: "in_force"
watch_feed:
  feed_type: "manual"
  check_cadence_days: 90
  last_checked: "{day}"
  watch_status: "ok"
verification:
  verified_by: "{maintainer}"
  verified_at: "{day}"
  method: "TODO"
'''
    return _write(root / Layout.SOURCES / f"{sid}.yaml", content, force)


def scaffold_conflict(root: Path, cid: str, principles: list[str], maintainer: str, force: bool = False, today: dt.date | None = None) -> Path:
    if len(principles) < 2:
        raise ValueError("A conflict needs at least two principle ids")
    day = (today or dt.date.today()).isoformat()
    listed = "\n".join(f'  - "{p}"' for p in principles)
    content = f'''id: "{cid}"
schema_version: "0.1"
principles_in_tension:
{listed}

tension: "TODO: the concrete legal or operational tension between the principles."

precedence_logic:
  - "TODO: lex specialis, proportionality or hierarchy reasoning."

evaluation_strategy: "first_match"

resolution_paths:
  - path_id: "default-hold"
    priority: 1
    condition: "TODO: when this path applies."
    resolution_mode: "conditional_hold_with_escalation"
    prevailing_principles: ["{principles[0]}"]
    recommended_approach: "TODO: what to do."
    required_safeguards:
      - safeguard_id: "{cid}.todo-safeguard"
        safeguard: "TODO: mandatory safeguard."
        evidence:
          - "TODO: audit evidence"

escalation_trigger: "TODO: when a human lawyer must decide."

lifecycle:
  volatility: "medium"
  last_verified: "{day}"
  maintainers: ["{maintainer}"]
'''
    return _write(root / Layout.CONFLICTS / f"{cid}.yaml", content, force)


def scaffold_eval(root: Path, eid: str, jurisdiction: str, force: bool = False, today: dt.date | None = None) -> Path:
    day = (today or dt.date.today()).isoformat()
    content = f'''id: "{eid}"
schema_version: "0.1"
title: "TODO: short scenario title"
scenario_prompt: "TODO: a realistic product or engineering situation, in plain words."

system_context:
  as_of_date: "{day}"
  jurisdictions: ["{jurisdiction}"]
  jurisdiction_nexus:
    customer_markets: ["{jurisdiction}"]
  actor_roles: ["controller"]
  triggers:
    - "personal_data_collection"
  risk_appetite: "balanced"

assertions:
  allow_additional_matches: false
  expected_principles: []
  max_source_drift_allowed: "clean_only"
'''
    return _write(root / Layout.EVALS / f"{eid}.yaml", content, force)
