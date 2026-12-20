# Changelog

All notable changes to the specification, the library and the reference implementation are listed here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/). Specification versions follow [ADR 2](docs/adr/0002-public-specification-starts-at-0-1.md).

## [Unreleased] — 0.1.0, first public draft

### Specification

- Schemas for sources, principles, conflicts, overlays, golden evals, taxonomies, the evaluation tool contract and decision records. Ids are `urn:open-lgrc:schema:<name>:0.1`.
- Review provenance: `verification.method` on sources and an optional `review` block on principles (`ai_assisted_draft`, `maintainer_review`, `qualified_review`). `stable` requires a qualified legal review.
- Evaluation results carry the graph digest, principle identities, citations with URLs, the sources used, and the overlay exceptions that were not applied.
- A principle whose required nexus kinds the context did not supply is reported as undetermined (`unknown_nexus_principles`) instead of being dropped. `needs_more_information` flags any undetermined principle, and a conflict with undetermined members is listed in `potential_conflicts`.
- Evaluation results add `effective_appetites`, `jurisdiction_notices`, `review_warnings` and `principle_review`.
- The jurisdiction taxonomy gains `aliases` (`UK` → `GB`, `EL` → `GR`). Library records must use the ISO 3166 code; contexts may use an alias and get a notice.
- Every control must state `waivable`; there is no default.
- Golden evals can assert `expected_unknown_nexus_principles`.
- Upcoming obligations: evaluation results add `upcoming_principles` (with `applies_from` and `needs_more_information`) and `upcoming_conflicts` for rules that apply only after the evaluation date. Golden evals can assert them.
- Only grounding relevant to the jurisdictions that matched decides whether a principle is in force, and only it is cited. Voluntary frameworks are always relevant. Without a relevant entry, all entries are used and `jurisdiction_notices` says so.
- `applicability.any_of_groups` must hold in addition to `conditions` (it used to replace them), and each group can carry its own `thresholds`. Applicability uses three-valued logic, and `missing_metrics` lists exactly the metrics that left a principle undetermined.
- New source status `current` for the current version of guidance or a standard. Every ISO 3166-2 subdivision rolls up to its country and that country's blocs.
- `rule.escalate_when_applicable` marks a principle that needs a person whenever it applies. Results add `escalation_reasons`, one line per cause.
- Threshold values must be finite, and source URLs may use only RFC 3986 characters.
- `mcp-query.schema.json`: `request` lists each tool's own arguments, and other keys are rejected. `request.context` accepts `data_flows`, `domain_overrides`, `company_maturity_tier` and `risk_appetite`, as eval contexts do.

### Library

- Seed library ported from the internal design package: 6 sources (EU GDPR, UK GDPR, EU AI Act, Israel's Protection of Privacy Law, the OFAC 50 Percent Rule, the NIST Privacy Framework), 4 principles, 1 conflict, 1 example overlay and 2 golden evals.
- All seed content is marked `beta` and `ai_assisted_draft` until a qualified legal review.
- Removed content hashes and CSS selectors that could not be reproduced ([ADR 5](docs/adr/0005-content-hashes-must-be-reproducible.md)).
- The United Kingdom is coded `GB` throughout, as ISO 3166-1 requires.
- New golden eval: a German controller that gives no nexus data gets data minimization as undetermined, not as absent.
- Corrected the seed library against primary sources checked on 2026-12-18 (AI-assisted; no qualified review yet). It now has 10 sources, 7 principles, 1 conflict, 1 example overlay and 3 golden evals, all evaluated as of 2026-12-18.
- EU AI Act: recorded its amendment by Regulation (EU) 2026/1744, now a source of its own, and scoped the Act to the EU, not the EEA. Article 10(5) was deleted, so `ai.bias-monitoring` is replaced by `ai.special-category-bias-detection` (the Article 4a permission, in force since 2026-07-27) and `ai.high-risk-bias-examination` (the Article 10(2)(f)-(g) duty, which applies from 2027-12-02 to Annex III systems and from 2028-08-02 to Annex I systems). The privacy conflict now applies the GDPR and Article 4a together, with paths for Article 4a(1) and 4a(2).
- Israel: corrected the Knesset record, the Amendment No. 13 citation and the commencement dates, and added the Data Security Regulations 5777-2017. `priv.il-sensitive-minimization` is replaced by three principles: purpose limitation and notice, which apply whatever the number of users; the high security level (more than 100 authorized users or 100,000 persons or more); and the duty to appoint a data protection officer under s.17B1(a).
- GDPR, UK GDPR and NIST: data minimization uses the statutory test ("limited to what is necessary") and adds storage limitation; the UK GDPR records the Data (Use and Access) Act 2025 amendments and starts on 2020-12-31; NIST Privacy Framework 1.0 is superseded by 1.1, cited for CT.DM-P and CT.DM-P9.
- OFAC: the 2014 50 percent guidance is persuasive guidance, and the screening principle is now grounded in the binding 31 CFR chapter V regulations, with corrected penalties, a U.S.-establishment nexus, OFAC reporting duties and escalation whenever it applies.
- Taxonomy: new triggers for the Israeli rules, and `copyleft_distribution` in place of the `copyleft_distribution_users` metric; corrected metric descriptions; `eu_mau` moved to the commercial domain. Figures and consent rules without a statutory source are labelled as Open LGRC policy choices.
- Issue #8 primary-source pass (checked 2026-12-20): verified EU AI Act Art. 4a/Art. 50/Reg. (EU) 2026/1744 via EU Publications Office CELLAR REST & SPARQL; fixed `eu_mau` business-user wording (`10,000 yearly active business users`, DMA Art. 3(2)(b)); added UK GDPR DUAA 2025 Art. 5(3), Art. 8A, Annex 1 and Annex 2 anchors commenced 2026-02-05 by S.I. 2026/82; verified US OFAC 91 FR 60821 (`2026-19678`) and 31 CFR § 505.401(a)(2)–(3); recorded live reproducible `lgrc-canon-v1` watch baselines on 15 of 16 sources (EU CELLAR SPARQL, UK legislation.gov.uk Atom, Israel Knesset OData, NIST CSRC/PDF, US OFAC PDF & eCFR API, plus section-scoped HTML hashes for South Korea, Viet Nam and China; only `il.data-security-regs.2017` remains `manual` per ADR 5).
- Global GRC content pack (checked 2026-12-20, updated 2026-12-21): added 6 verified sources (`eu.cra.2024`, `kr.ai-basic-act.2025`, `kr.pipc-pipa-amendment.2026`, `vn.ai-law.2025`, `cn.ai-content-labeling.2025`, `cn.network-data-security.2024`), 10 principles covering EU AI Act Art. 50 transparency & synthetic-content marking, South Korea AI Basic Act & Amended PIPA 72-hour potential-leak notice, Viet Nam AI Law No. 134/2025/QH15 classification/marking & Art. 29(2) commercial deployer reimbursement (first `commercial` domain principle), and China CAC AI Synthetic Content Labeling & State Council Decree No. 790 (baseline Arts. 10-12 vulnerability/incident/3-year entrustment logging plus Art. 28 >=10M personal-data governance), plus 12 additive triggers and 3 new golden evals. The library now holds 16 sources, 17 principles, 1 conflict, 1 overlay and 6 golden evals.

### Reference implementation

- Installable package with the `lgrc` command: `validate`, `build`, `check`, `evaluate`, `diff`, `freshness`, `new`.
- Pure evaluation engine shared by golden evals and the CLI. Eval results and UUIDv5 identities are identical to the design package's implementation.
- New guards: duplicate YAML keys, unexpected file extensions, unfinished `TODO` scaffolds, file names that do not match record ids, voluntary global standards used to ground a specific jurisdiction, non-hexadecimal git revisions, and runtime validation of overlay exceptions (statutory floor, version drift, expiry).
- The engine fails closed where the design package failed open. It rejects contexts with unknown vocabulary, non-finite or out-of-range metrics and unknown jurisdiction codes; a context can no longer loosen the overlay's risk appetite; the appetite defaults to conservative; and a conflict evaluated under a conservative appetite always escalates.
- The compiler rejects jurisdiction aliases and unknown blocs in library records, safeguards defined differently in two resolution paths, and control or safeguard ids that reuse a principle or conflict id.
- `lgrc mcp`: a stdio MCP server with six read-only tools and an `lgrc://about` resource. It checks every argument itself, so an unknown or misspelled argument is refused with a suggestion instead of being dropped. Every answer and refusal carries the package version, the graph digest and the disclaimer.
- `lgrc watch`: checks each source's watch feed for changes in the official text, using the `lgrc-canon-v1` canonical form. It refuses non-HTTPS and internal hosts, bounds every fetch by size and time, prints the length and an excerpt of the canonical text it hashed, and records `drift` or `watch_error` without moving the recorded hash; only `--accept` does that.
- `lgrc export oscal-catalog`: writes the library as an OSCAL 1.2.3 catalog that validates against the official schema, with applicability and escalation rules stated as the engine applies them and the CC BY 4.0 license in its metadata.
- `evaluate()` raises only `ContextError` for malformed input, and `lgrc evaluate` never prints a traceback. `lgrc mcp` refuses JSON-RPC messages and JSON-text arguments that repeat a key, and every answer states the content license and attribution. `lgrc watch` output cannot fail on the console encoding, and `--timeout` bounds every read.
- CI on Python 3.10 to 3.13, a REUSE license check, a pull-request job listing affected jurisdictions, and a weekly review-freshness job.
- Static content-safety lint (`scan_content_safety` in `src/open_lgrc/security.py`) wired into the compiler, eval runner and policy-hook scanners to reject hidden bidirectional controls (Trojan Source), invisible Unicode tag/format characters, non-printable control characters and high-precision prompt-injection payloads, backed by red-team tests.
- `lgrc evaluate --format {json,markdown}` (defaulting strictly to `json`) to emit concise PR/ticket-ready Markdown compliance briefs with citations, review status, upcoming deadlines, undetermined gaps, `graph_digest` and disclaimer.
- OpenSSF Scorecard workflow (`.github/workflows/scorecard.yml`, commit-SHA pinned, `permissions: {}`).

### Project

- Code and schemas are Apache-2.0; principles, conflicts, evals and the compiled graph are CC BY 4.0; source records, taxonomies and examples are CC0 1.0 ([ADR 6](docs/adr/0006-separate-licenses-for-code-and-content.md)). `REUSE.toml` gives the license of every file.
- Governance adds participation in a personal capacity, conflict-of-interest disclosure, a ban on confidential information, appeals, and the rule that a `stable` record is reviewed by someone other than its author. CONTRIBUTING adds rules for AI assistance and third-party material.
- New documents: [landscape and positioning](docs/landscape.md) and the [roadmap](ROADMAP.md).
- Security & adoption documents: [threat model](docs/threat-model.md) (Issue #6), [OSPS Baseline Level 1 self-assessment](docs/security/osps-baseline-l1.md) (Issue #7), [Open LGRC Agent Skill](skills/open-lgrc/SKILL.md), drop-in PR, Jira intake, CI gate, and vendor flow-down templates (`examples/templates/`), draft specification RFCs (`docs/rfc/0001-cyber-product-security-domain.md`, `docs/rfc/0002-statutory-response-clocks.md`), and primary-source content proposals (`docs/content-proposals/india-dpdp-and-vn-pdpl.md`).
- The repository moved to the `open-lgrc` GitHub organization.
