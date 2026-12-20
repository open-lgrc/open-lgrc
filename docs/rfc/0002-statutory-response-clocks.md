# RFC 0002: Structured Statutory Response Clocks & `lgrc triage`

- **Status:** Draft (public comment required per [GOVERNANCE.md](../../GOVERNANCE.md) — minimum 7 days before merge)
- **Target specification version:** `0.2`
- **Date:** 2026-12-20

## 1. Motivation

Many legal obligations across privacy, cybersecurity, AI governance, and trade sanctions impose **hard statutory response clocks** counted from discovery, awareness, or an operational event—often with different starting triggers and different units (hours, calendar days, business days):

| Regime (verified source) | Anchor | Clock | Trigger event |
|---|---|---|---|
| **EU Cyber Resilience Act** (`eu.cra.2024`) | Art. 14(2)(a)–(c) | **24 hours** (early warning), **72 hours** (notification), **14 days** (final report after corrective measure) | Awareness of actively exploited vulnerability |
| **EU / UK GDPR** (`eu.gdpr.2016`, `uk.uk-gdpr.2018`) | Art. 33(1) | **72 hours** without undue delay | Becoming aware of personal data breach |
| **South Korea Amended PIPA** (`kr.pipc-pipa-amendment.2026`) | PIPC 2026-09-11 amendment | **72 hours** | Becoming aware of a *potential* personal data leak (not only confirmed breach) |
| **China Network Data Security Regs** (`cn.network-data-security.2024`) | Art. 10 | **24 hours** (harming national security/public interest) | Discovering security flaw or vulnerability |
| **US OFAC Regulations** (`us.ofac-regulations.31cfr`) | 31 CFR § 501.603 / § 501.604 | **10 business days** | Blocking or rejecting a transaction |
| **Israel Data Security Regulations** (`il.data-security-regs.2017`) | Reg. 11(d) | **Immediately** | Severe security incident in a medium/high-security database |

In Schema `0.1`, statutory deadlines live only inside prose (`rule.summary` or `counsel`). Engineering and SecOps incident-response teams cannot compute exact UTC deadlines automatically from the compiled graph.

## 2. Proposed Schema Addition

Add an optional `response_clocks` array inside `principle.rule` (`schemas/principle.schema.json`):

```yaml
rule:
  deontic: "obligation"
  summary: "..."
  response_clocks:
    - clock_id: "kr-pipa-potential-leak-72h"
      recipient: "affected_individuals_and_authority"
      trigger_event: "awareness_of_potential_personal_data_leak"
      deadline_kind: "hours" # "immediate" | "hours" | "calendar_days" | "business_days"
      value: 72              # omitted when deadline_kind == "immediate"
      jurisdiction_calendar: "KR" # required when deadline_kind == "business_days"
      anchor_ref: "kr.pipc-pipa-amendment.2026#potential-breach-notice"
      notes: "Applies even before breach confirmation where a leak is reasonably suspected."
```

Compiler invariants (fail-closed):
- Every `anchor_ref` must resolve to an anchor already cited in the principle's `grounded_in` list (so no ungrounded clock can be invented).
- `deadline_kind == "immediate"` forbids `value`; numeric kinds require a positive integer `value`.
- `deadline_kind == "business_days"` requires `jurisdiction_calendar` and fails closed (with a notice) if holiday tables for that jurisdiction/year are not loaded.

## 3. Proposed Runtime Helper: `lgrc triage`

Add a deterministic CLI subcommand (and optional MCP tool `lgrc_triage_incident`):

```bash
lgrc triage \
  --graph dist/lgrc-graph.json \
  --context incident-context.yaml \
  --discovered-at "2026-12-20T09:00:00Z" \
  [--format json|markdown]
```

Behavior:
1. Runs `evaluate()` on the context (preserving every fail-closed check, `needs_more_information`, `escalation_required`, and `graph_digest`).
2. Collects every `response_clocks` entry from matched principles whose `anchor_ref` belongs to the citations relevant to the matched jurisdictions.
3. Computes exact UTC deadline timestamps (sorted earliest first: `immediate` -> `24h` -> `72h` -> `10 business days` -> `14d`) and emits explicit warnings when a matched obligation uses `business_days` or relies on an unverified (`beta`) principle.

## 4. Backwards Compatibility

- `rule.response_clocks` is **optional**: existing `0.1` principles remain valid without modification.
- If `rule.response_clocks` is included in principle UUIDv5 canonicalization (`identity.py`), adding a clock to an existing principle will intentionally rotate its UUID so stale exceptions are re-reviewed.

## 5. Open Questions for Reviewers

1. **Business-day calendars:** Should `lgrc triage` compute Mon–Fri weekday approximations with an explicit public-holiday disclaimer, or require a pinned holiday calendar file before computing `business_days` deadlines?
2. **Urgency semantics:** Should `immediate` / "without undue delay" always set `escalation_required: true` in `lgrc triage`?
3. **Interoperability:** Should `response_clocks` align its event/time naming with OASIS LegalRuleML temporal parameters or OCSF Compliance Finding fields?
