# RFC 0001: Add `cyber-product-security` as a 7th Domain (EU CRA & NIS2)

- **Status:** Draft (public comment required per [GOVERNANCE.md](../../GOVERNANCE.md) — minimum 7 days before merge)
- **Target specification version:** `0.2` (aligned with [ROADMAP.md](../../ROADMAP.md) milestone 0.4.0)
- **Date:** 2026-12-20

## 1. Motivation

Specification `0.1` defines six domains (`privacy`, `ai-governance`, `ip`, `commercial`, `corporate`, `ethics-trade-sanctions`). Product-security and cybersecurity statutes—most urgently the **EU Cyber Resilience Act** (Regulation (EU) 2024/2847, already verified and recorded in [`library/sources/eu.cra.2024.yaml`](../../library/sources/eu.cra.2024.yaml), whose Art. 14 vulnerability-reporting obligations apply from **11 September 2026** and main obligations from **11 December 2027**) and **NIS2** (Directive (EU) 2022/2555)—do not belong cleanly under `privacy` or `ai-governance`:

- A product with digital elements (a desktop app, mobile app, SDK, container image, IoT device, or a cloud backend qualifying as a **remote data processing solution** under CRA Art. 3(2)) triggers CRA obligations **even when it processes zero personal data and uses no AI**.
- Filing CRA obligations under `commercial` or `privacy` would distort per-domain risk appetite overrides (`domain_overrides`), mislead callers filtering by `domain`, and force unrelated controls together.

## 2. Proposed Change

1. **Add a 7th domain** to `DOMAINS` / `DOMAIN_PREFIXES` (`src/open_lgrc/constants.py`) and every schema enum (`schemas/principle.schema.json`, `schemas/overlay.schema.json`, `schemas/eval.schema.json`, `schemas/taxonomy.schema.json`, `schemas/mcp-query.schema.json`):
   - Domain id: `cyber-product-security` (alternative shorter candidate for comment: `security` or `cybersecurity`)
   - Principle id prefix: `cyber.` (pattern: `^cyber\.[a-z0-9-]+$`)
2. **Add product-security actor roles** (if needed alongside existing `manufacturer` / `importer` / `distributor` / `software_publisher` — check overlap with current `actorRole` enum):
   - Specifically review whether `manufacturer`, `importer`, `distributor`, and `open_source_steward` (CRA Art. 3(13)–(16), Art. 24) should be added to `actorRole`.
3. **Add CRA/NIS2 triggers in `taxonomy/triggers.yaml`**, capturing the decisive architectural boundary:
   - `shipped_product_with_digital_elements` (software/hardware placed on the EU market: desktop/mobile apps, SDKs, containers, firmware, on-prem releases)
   - `remote_data_processing_for_pde` (cloud backend whose absence prevents a shipped product with digital elements from performing one of its functions — CRA Art. 3(2); explicitly excludes standalone browser/API SaaS unless covered by NIS2)
   - `actively_exploited_vulnerability_detected`
   - `severe_security_incident_affecting_product`
4. **Add initial `cyber.*` principles grounded in `eu.cra.2024.yaml`:**
   - `cyber.eu-cra-vulnerability-reporting` (Art. 14 — 24h early warning / 72h vulnerability notification / 14d final report to CSIRT & ENISA; applies `2026-09-11`)
   - `cyber.eu-cra-essential-requirements-and-sbom` (Arts. 13, 18, Annex I — security by design, vulnerability handling, machine-readable SBOM, 5-year / expected-lifetime support period; applies `2027-12-11`)
   - `cyber.eu-cra-open-source-steward-policy` (Art. 24 — lightweight cybersecurity policy and vulnerability reporting for open-source software stewards; applies `2027-12-11`)

## 3. Backwards Compatibility

Adding a domain enum value is a **specification-level vocabulary change** affecting `schemas/principle.schema.json`, `schemas/overlay.schema.json`, `schemas/eval.schema.json`, `schemas/taxonomy.schema.json`, `schemas/mcp-query.schema.json`, and `effective_appetites` keys in every evaluation result.

- Existing `0.1` records remain structurally valid.
- Downstream consumers that validate `effective_appetites` against a fixed 6-key map will see a 7th key. Per [ADR 2](../adr/0002-public-specification-starts-at-0-1.md) and [GOVERNANCE.md](../../GOVERNANCE.md), this change should ship in a minor spec bump (`0.2`) after at least 7 days of public comment.

## 4. Open Questions for Reviewers

1. **Domain name:** Do contributors prefer `cyber-product-security` (prefix `cyber.`), `cybersecurity` (prefix `cyber.`), or `security` (prefix `sec.`)?
2. **Actor roles:** Should `open_source_steward` be modeled as a distinct `actor_role` or via a trigger on `software_publisher`?
3. **Standalone SaaS boundary:** Should `standalone_cloud_saas` be an explicit `none_of` exclusion trigger on CRA principles, or is the absence of `shipped_product_with_digital_elements` / `remote_data_processing_for_pde` cleaner and less error-prone?
