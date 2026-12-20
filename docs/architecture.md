# Architecture

Open LGRC turns legal obligations into versioned, testable records that people, tools and AI agents can evaluate the same way every time. It has four layers.

```mermaid
flowchart TB
  subgraph CORE["Public knowledge core (library/, taxonomy/)"]
    RESU["RESU: sources\nofficial texts, anchors, status, watch feeds"]
    PRINCI["Princi: principles\nrules, applicability, controls, floors"]
    CONF["_conflicts: conflicts\nprioritized resolution paths"]
    TAX["Taxonomies\ntriggers, jurisdictions, metrics"]
    PRINCI -->|grounded_in| RESU
    CONF -->|principles_in_tension| PRINCI
    TAX -.->|vocabulary| PRINCI
    TAX -.->|vocabulary| CONF
  end
  CORE -->|lgrc build| GRAPH[("dist/lgrc-graph.json\ncontent-derived UUIDv5 identities")]
  OVL["Private overlay (per organization)\njurisdictions, systems, appetite, exceptions"] --> ENGINE
  GRAPH --> ENGINE["Engine: evaluate(context)"]
  ENGINE --> CLI["lgrc CLI"]
  ENGINE --> MCP["MCP tools for AI agents"]
  ENGINE --> EVALS["Golden evals (CI)"]
  HOOKS["Policy hooks\nOPA Rego, Semgrep"] -.->|rule hashes fold into identities| GRAPH
```

1. **Knowledge core.** Public YAML records: sources, principles and conflicts, plus shared vocabularies. Each record type has a JSON Schema in [`schemas/`](../schemas/).
2. **Compilation.** `lgrc build` validates everything and writes a single compiled graph. Validation fails closed: anything it cannot verify is an error, never a silent skip.
3. **Overlays.** Each organization keeps a private overlay that states where it operates, which systems it runs, how much risk it accepts per domain, and which waivable controls it has formally excepted.
4. **Runtime.** A pure evaluation engine answers "what applies to this context?" for the CLI, the golden evals and the MCP tools. Policy hooks connect principles to code and infrastructure checks.

The component names Princi, RESU and `_conflicts` come from the project's original design blueprint.

## Sources (RESU)

A source card describes one official legal text. Sources are grouped in five tiers:

| Tier | `type` | `authority_level` | Examples |
|---|---|---|---|
| 1. Primary legislation | `legislation` | `binding` | GDPR, EU AI Act, Israel's Protection of Privacy Law |
| 2. Binding regulations and orders | `regulation` | `binding` | Implementing regulations, sector rules |
| 3. Case law | `case-law` | `binding` or `persuasive` | Court judgments, identified by ECLI where available |
| 4. Regulatory guidance | `guidance` | `persuasive` | Supervisory authority guidelines and FAQs |
| 5. Standards and best practices | `standard` | `standard` or `best_practice` | NIST frameworks |

Each card records the issuer, jurisdiction, canonical URL, which language versions are authoritative, the dates it took effect, its status (`proposed`, `enacted`, `in_force`, `amended`, `repealed`, `superseded`, `current`), and **anchors**: the specific articles or sections principles cite, each with its own effective and last-amended dates.

`current` marks the current version of a guidance document or a standard, which has no force of law of its own. The compiler accepts it only on a card of type `guidance` or `standard`. The engine treats `in_force`, `amended` and `current` as in force. A `superseded` card must name its successor in `superseded_by`, and the compiler checks that the successor exists.

A **watch feed** says how to detect that the official text changed: a hash of a page section, a PDF, an Atom or RSS feed, an API, or `manual`. `verification` records who is accountable for the card and how it was checked (`ai_assisted_draft`, `maintainer_review`, `qualified_review`).

## Principles (Princi)

A principle states one obligation, prohibition, permission or right (`rule.deontic`) and everything needed to decide when it applies and what to do about it. Every principle belongs to one of six domains, and its id starts with the domain's prefix:

| Domain | Prefix |
|---|---|
| Privacy | `priv.` |
| AI governance | `ai.` |
| Intellectual property | `ip.` |
| Commercial | `comm.` |
| Corporate | `corp.` |
| Ethics, trade and sanctions | `ets.` |

**Applicability** combines:

- `jurisdictions`, expanded through the hierarchy in `taxonomy/jurisdictions.yaml`: DE belongs to the EU and the EEA, and every ISO 3166-2 subdivision belongs to its country, so DE-BY belongs to DE, the EU and the EEA, and US-CA belongs to the US;
- `required_nexus`: which connection to the jurisdiction triggers the rule (corporate establishment, customer markets, compute regions, or any);
- `transfer_scope` for rules that apply only to outbound data flows;
- `actor_roles` (controller, processor, AI provider, exporter and others);
- `conditions` over activity triggers (`all_of`, `any_of`, `none_of`);
- optional alternative groups (`any_of_groups`): when present, at least one group must hold as well, and each group has its own trigger lists and, optionally, its own thresholds;
- numeric `thresholds` over metrics such as headcount, authorized users or sanctioned ownership;
- AI risk tiers, for AI-specific rules.

**Grounding.** `grounded_in` cites sources and anchors with a relation: `mandates`, `interprets`, `implements` or `recommends`. Every non-global jurisdiction a principle claims must be covered by a binding or persuasive source; a voluntary standard alone cannot establish what a country's law requires. In an evaluation, only the entries relevant to the jurisdictions that matched decide whether the principle is in force, and only they are cited (see [Evaluation semantics](#evaluation-semantics)).

**Counsel** lists controls in three layers: technological, organizational and legal/contractual. Each control has an id, an owner role, effort, maturity-tiered guidance (startup, growth, enterprise) and the evidence an auditor would inspect. `waivable: false` marks statutory floors that no organization can except.

**Escalation.** `rule.escalate_when_applicable: true` marks a principle that needs a person to decide whenever it applies, for example a confirmed sanctions match.

**Interpretations.** Where the law is unsettled (`consensus: evolving` or `contested`), a principle gives conservative and balanced readings, and optionally a pragmatic one. Settled rules need none: the compiler copies the summary to every appetite. If an unsettled rule gives no pragmatic reading, the compiler marks it `pragmatic_capped_at_balanced`, and consumers must use the balanced reading for a pragmatic appetite.

## Conflicts (`_conflicts`)

Some principles pull in opposite directions, for example data minimization under the GDPR and the bias-detection permission in Article 4a of the EU AI Act. A conflict record names the principles in tension, an optional trigger guard, the legal reasoning (`precedence_logic`), and ordered **resolution paths**. Each path has a priority, the jurisdictions and risk appetites it covers, a resolution mode (override, synthesized carve-out, geographic partition, conditional hold with escalation, concurrent bounded compliance), and the safeguards it requires.

## Overlays

An overlay is an organization's private profile, in the spirit of an OSCAL profile. It lists active jurisdictions and nexus, directed data flows, systems with their own roles and AI risk tier, the default risk appetite and per-domain overrides, mappings from library controls to internal implementations, and approved exceptions.

An exception can waive only a `waivable: true` control. It is pinned to the UUID of the principle version that was approved, and it expires. When the principle or the law it cites changes, the UUID changes and the exception no longer applies until someone re-approves it.

## Evaluation semantics

`evaluate(graph, context, overlay, system_id)` is deterministic: the same inputs always give the same output. When the engine cannot tell what a context means, it refuses to answer rather than guess.

**Input checks.** A context is rejected, with every problem listed, if it names an unknown trigger, actor role, metric, nexus kind, domain, risk appetite or AI risk tier (the error lists the valid or closest names), gives a metric that is not a finite number (a boolean, a string, NaN, an infinity or an integer beyond the floating-point range) or falls below the metric's minimum, has an `as_of_date` that is not a `YYYY-MM-DD` string with a valid date, or uses a jurisdiction code that is neither an ISO 3166 code nor a bloc defined in `taxonomy/jurisdictions.yaml`. A field of the wrong type is rejected too, for example `domain_overrides` that is not a mapping or `triggers` that is not a list of strings. An optional field given as null counts as not given. The overlay fields the engine reads (systems, data flows, exceptions, appetites) are checked the same way. Each of these problems raises `ContextError`; the engine raises no other exception for a context or an overlay. Known aliases are accepted and reported in `jurisdiction_notices`: `UK` becomes `GB` and `EL` becomes `GR`, also as the country of a subdivision (`UK-SCT` becomes `GB-SCT`). A `system_id` must name a system in the overlay; that system's roles, nexus and AI risk tier then replace the context's.

**Jurisdictions.** A context code falls under a principle's jurisdictions when the principle is scoped to the code itself, to the code's country if the code is an ISO 3166-2 subdivision (DE-BY to DE, US-CA to US), to a bloc that contains either (DE-BY to the EU and the EEA), or to GLOBAL. This holds for every country. A country code does not fall under a principle scoped only to one of its subdivisions: US does not match a principle scoped to US-CA.

**Risk appetite.** For each domain, the effective appetite is the most conservative of what the context states and what the overlay declares. A context can make an answer stricter than the organization's policy, never looser. When neither states an appetite, it is conservative. The result reports the appetite used for every domain in `effective_appetites`.

**Three-valued logic.** Applicability conditions are true, false or unknown. AND is false if any part is false, else unknown if any part is unknown, else true. OR is true if any part is true, else unknown if any part is unknown, else false.

For each active principle, in id order:

1. **Jurisdiction and nexus.** With `required_nexus: [any]`, the principle is a candidate if any context jurisdiction or nexus code falls under its jurisdictions. With specific nexus kinds, only codes supplied under those kinds count. If those kinds were not supplied at all, but the context touches the principle's jurisdictions, the principle is kept as undetermined and listed in `unknown_nexus_principles` with the missing kinds. It is not dropped. The codes that made the principle a candidate are its **matched codes**: with `[any]`, every context jurisdiction or nexus code that falls under its jurisdictions; with specific nexus kinds, the supplied codes of those kinds that fall under them; when the nexus is undetermined, every context jurisdiction or nexus code that falls under them.
2. **Transfer scope.** If the principle is limited to outbound transfers, at least one data flow must leave one of its jurisdictions. Without flows in the context, the overlay's flows are used.
3. **Roles and AI tier.** If the principle lists actor roles, at least one context role must be among them; the AI risk tier must match if the principle names tiers.
4. **Conditions and thresholds.** The principle needs its `conditions` AND, when `any_of_groups` is present, at least one group (OR) AND every top-level threshold. A group holds when its trigger lists hold and its own thresholds hold. A threshold is unknown when the context does not supply its metric. False excludes the principle. Unknown puts it in `unknown_threshold_principles` with exactly the metrics whose absence kept it unknown, sorted. Metrics of parts that were already decided are not listed: if one group holds on its triggers alone, a metric that only another group needs is not missing. A threshold whose value is not a finite number, which the compiler refuses, counts as unknown, never as false.
5. **In force.** Only the grounding entries relevant to the matched codes count. An entry is relevant when its source's jurisdiction is GLOBAL, or is one of the matched codes, its country or a bloc that contains them, or when the entry `implements` or `recommends` a source whose authority is `standard` or `best_practice`: a voluntary framework is relevant whatever its country. The check uses the relevant entries with the relation `mandates`; if there are none, the relevant entries of any relation. If no entry is relevant, every entry counts as relevant, under the same rule, and `jurisdiction_notices` says that none of the principle's sources is scoped to the matched codes. An entry is in force on `as_of_date` when its source's status is `in_force`, `amended` or `current`, the date is on or after the later of the source's `effective_from` and the `effective_date` of every anchor the entry cites (an anchor without one uses `effective_from`), and the date is not after the source's `sunset_date`. At least one entry must be in force.

For example, a principle scoped to the EEA and GB, grounded in an EEA law and a GB law, is checked against the EEA law for a German context and against the GB law for a British one, and each context cites only that law. If the GB law is repealed, the principle no longer applies to a British context, although the EEA law is still in force.

An undetermined principle is not reported as matched and adds no controls. `needs_more_information` is then true, so the caller knows the answer is incomplete and what to supply.

**Upcoming principles.** A principle that passes every check except the in-force check, because its relevant grounding takes effect after `as_of_date`, is listed in `upcoming_principles` with `applies_from`. Over the entries the in-force check uses, each entry whose source status is `in_force`, `amended`, `current` or `enacted` (not `proposed`, `repealed` or `superseded`), and whose source's `sunset_date`, if any, is not before the entry's date, takes effect on the same date the in-force check uses: the later of the source's `effective_from` and the `effective_date` of every anchor the entry cites. `applies_from` is the earliest of these dates after `as_of_date`. A principle whose thresholds or nexus are unknown can be upcoming; its own `needs_more_information` is then true. An upcoming principle is not matched, adds no controls, never affects escalation and does not set the top-level `needs_more_information`. The list is sorted by principle id.

For each matched principle, its controls are required, except controls the overlay validly waived. The overlay can waive a control only if it is `waivable`, the exception was approved for the principle's current UUID, and the exception has not expired on `as_of_date`. Every exception that does not apply is listed in `exception_warnings` with the reason.

Then, for each conflict whose trigger guard holds:

- if some of its principles are undetermined and the rest matched, the conflict is listed in `potential_conflicts` and is not resolved;
- if some of its principles are upcoming and the rest matched, the conflict is listed in `upcoming_conflicts` with `applies_from`, the latest `applies_from` among its upcoming principles. It is not resolved, adds no safeguards and never affects escalation. A conflict with both undetermined and upcoming principles is listed in neither;
- if all of its principles matched, the **effective appetite** is the most conservative appetite among the domains involved;
- resolution paths are tried in priority order; with `first_match`, the first matching path wins;
- the selected paths' safeguards become required controls;
- **escalation is required** when no path matches, when a `conditional_hold_with_escalation` path is selected, or when the effective appetite is conservative. An unresolved conflict always goes to a person.

Escalation is also required whenever a matched principle sets `escalate_when_applicable`. `escalation_reasons` lists one line for each cause, and `escalation_required` is true exactly when that list is not empty.

The result lists matched principles with their UUIDs and review status, undetermined principles with what is missing, upcoming principles and conflicts with the date they apply from, matched and potential conflicts with the selected paths, the effective appetites, required and waived controls, exceptions that were not applied and why, citations with URLs, and whether escalation is required. `citations` lists, for each matched principle, its grounding entries that are relevant to its matched codes (all of its entries, with a notice, when none is relevant). `sources_used` lists the sources of those citations and the sources the matched conflicts cite. The result carries the digest of the graph it came from and these notices:

- `jurisdiction_notices`: aliases that were normalized; every context jurisdiction that no principle or conflict resolution path is scoped to, directly, through its country or through a bloc (GLOBAL does not count); and every principle none of whose sources is scoped to its matched codes. An empty result for an uncovered jurisdiction does not mean there are no obligations there; it means the library has nothing on it yet. A subdivision is covered through its country and that country's blocs, the same way it matches: DE-BY is covered by an EU principle and gets no such notice.
- `translation_notices`: sources in `sources_used` that list an unofficial translation, which is not legally binding.
- `source_drift_warnings`: sources in `sources_used` whose watch reported a change (`drift`) or a failed check (`watch_error`).
- `review_warnings`: principles in `principle_review` and matched conflicts whose `next_review_due` date, and sources in `sources_used` whose next watch check, fell before the evaluation date.
- `principle_review`: for each matched, undetermined or upcoming principle, its maturity, review method and whether it was drafted with AI assistance. `verified` is true only for a `stable` principle with a qualified legal review.

## Identity and drift

Each compiled principle gets a UUIDv5 computed over its normative content: applicability, rule, grounding, controls and policy checks. The SHA-256 of every referenced hook rule and the content hash of every mandated anchor are folded in, and set-like lists are sorted first, so reordering a list does not change the identity but changing a rule, a hook or the cited law does. The alternative groups of `any_of_groups`, and the thresholds inside each group, are sorted the same way. Nothing is given a default before hashing: a control's `waivable` flag counts only as written.

## Golden evals

An eval is a realistic scenario with the exact expected outcome. Evals run on every build, so a change that alters a legal outcome fails CI until the expected outcome is updated on purpose. An eval can also pin `expected_upcoming_principles` and `expected_upcoming_conflicts`, each a list of ids with `applies_from`. When given, they are compared exactly, or as a subset when `allow_additional_matches` is true.

## Interfaces

- **CLI.** `lgrc validate`, `build`, `check`, `evaluate` (JSON by default, or `--format markdown` for PR/ticket briefs), `diff`, `freshness` and `new`. `lgrc evaluate` never prints a traceback: a problem with the context or the overlay exits with code 2 and lists every problem as JSON on standard error, and a file it cannot read, or a graph that is not a compiled graph, exits with code 2 and a one-line message.
- **MCP server** (`lgrc mcp`, optional `mcp` extra). Read-only tools that let AI agents evaluate a context and look up principles, sources and conflicts. Every answer carries the graph digest and the review status of what it cites. See [mcp.md](mcp.md).
- **Source watch** (`lgrc watch`, optional `watch` extra). Fetches each source's watch feed, canonicalizes it and compares the hash with the recorded one, so a change in the official text is flagged for review. See [watch-canonicalization.md](spec/watch-canonicalization.md).
- **OSCAL export** (`lgrc export oscal-catalog`). Writes the library as an OSCAL catalog so GRC tools that read OSCAL can import it. See [oscal.md](interop/oscal.md).

## Supply-chain guards

The compiler rejects symlinks, duplicate YAML keys, files with unexpected extensions, file names that differ from record ids, unfinished `TODO` scaffolds, hidden Unicode bidirectional/control/tag characters and prompt-injection payloads in library text or hooks (`scan_content_safety`; see [threat model](threat-model.md)), hook rules that use network or host builtins, Semgrep autofix directives, and regular expressions prone to catastrophic backtracking. Jurisdiction codes in library records must be canonical: an alias such as `UK`, an alias as the country of a subdivision such as `UK-SCT`, or a bloc missing from the taxonomy is an error. A safeguard defined differently in two resolution paths, and a control or safeguard id that reuses a principle or conflict id, are errors too. Threshold values, in groups and at the top level, and metric minimums must be finite numbers; `lgrc build` never writes NaN or an infinity, which JSON does not have, and `lgrc evaluate` refuses a graph file that contains them. A source with the status `current` must be guidance or a standard. Source URLs must be HTTPS and cannot be IP literals or `localhost`. After the host they may use only the characters RFC 3986 allows in a URI (unreserved, reserved and percent-encoded), so spaces, line breaks, non-ASCII characters and characters such as `|`, `"`, `<`, `>`, `{`, `}`, `^`, `` ` `` and `\` must be percent-encoded. CI compiles both sides of a pull request and lists every jurisdiction whose outcome may change.

## Repository layout

```text
schemas/            JSON Schemas (Draft 2020-12) for every record type and the MCP and audit contracts
taxonomy/           triggers, jurisdiction hierarchy, metrics
library/sources/    source cards (RESU)
library/principles/ principles (Princi)
library/conflicts/  conflicts (_conflicts)
examples/overlays/  example organization overlay
evals/              golden scenarios
runtime/hooks/      policy-hook rules and the OPA capability allowlist
src/open_lgrc/      reference implementation and the lgrc CLI
tests/              red-team guards and unit tests
dist/               the committed compiled graph
docs/               architecture, specification notes, decision records
```

## Lineage

Specification version 0.1 is the first public draft. It derives from internal design iteration 3.2, which defined the RESU, Princi and `_conflicts` model, the fail-closed validator and the golden-eval approach.
